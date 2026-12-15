# Trae los avisos meteorológicos de SENAMHI (S13) y el estado del comunicado ENFEN (S8, del PDF que
# enlaza SENAMHI) desde esta PC y los guarda en la base del tablero.
#
# Por qué existe: SENAMHI no responde a los servidores de GitHub Actions, pero sí a una conexión
# en el Perú. Este script corre el grupo `senamhi_pc` del ETL; lo lanza una tarea programada de
# Windows cada 6 horas (ver scripts/instalar-tarea-senamhi.ps1).
#
# Las credenciales no están en este archivo: se leen de las variables de usuario de Windows.
# Si existe PERU_RIESGO_PG_URL, se escribe en PostgreSQL (se pasa al ETL como DATABASE_URL);
# si no, en Cloudflare D1 con CLOUDFLARE_ACCOUNT_ID, D1_DATABASE_ID y CLOUDFLARE_API_TOKEN.

$ErrorActionPreference = 'Stop'
$raiz = Split-Path -Parent $PSScriptRoot
$python = Join-Path $raiz '.venv\Scripts\python.exe'
$carpetaRegistro = Join-Path $raiz 'etl\_registros'
$registro = Join-Path $carpetaRegistro 'senamhi-pc.log'

New-Item -ItemType Directory -Force -Path $carpetaRegistro | Out-Null
# Rota el registro al pasar de 1 MB, para que no crezca sin límite.
if ((Test-Path $registro) -and (Get-Item $registro).Length -gt 1MB) {
    Move-Item -Force $registro "$registro.1"
}

function Escribir-Registro([string]$texto) {
    Add-Content -Encoding utf8 -Path $registro -Value ("{0} {1}" -f (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'), $texto)
}

$urlPostgres = [Environment]::GetEnvironmentVariable('PERU_RIESGO_PG_URL', 'User')
if ($urlPostgres) {
    $env:DATABASE_URL = $urlPostgres
    $urlPostgres = $null
} else {
    foreach ($nombre in 'CLOUDFLARE_ACCOUNT_ID', 'D1_DATABASE_ID', 'CLOUDFLARE_API_TOKEN') {
        $valor = [Environment]::GetEnvironmentVariable($nombre, 'User')
        if (-not $valor) {
            Escribir-Registro "Falta la variable de usuario $nombre; no se corre."
            exit 2
        }
        Set-Item -Path "Env:$nombre" -Value $valor
    }
}

if (-not (Test-Path $python)) {
    Escribir-Registro "No existe $python; no se corre."
    exit 2
}

Set-Location $raiz
Escribir-Registro 'Inicio del grupo senamhi_pc.'
# Windows PowerShell 5.1 convierte cada línea de stderr en un error; con 'Stop' cortaría la corrida.
$ErrorActionPreference = 'Continue'
$salida = & $python -m etl.run --grupo senamhi_pc 2>&1
$codigo = $LASTEXITCODE
$salida | ForEach-Object { Escribir-Registro "$_" }
Escribir-Registro "Fin con código $codigo."
exit $codigo
