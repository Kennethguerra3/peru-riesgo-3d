# Crea (o reemplaza) la tarea programada de Windows que corre scripts/senamhi-pc.ps1 cada 3 horas desde las 08:20.
# Corre con la sesión del usuario, sin pedir contraseña ni permisos de administrador. Si la PC estuvo
# apagada a la hora programada, la tarea se pone al día apenas la PC vuelve a estar disponible.

$ErrorActionPreference = 'Stop'
$script = Join-Path $PSScriptRoot 'senamhi-pc.ps1'
$nombre = 'peru-riesgo-3d SENAMHI'

$accion = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`"" `
    -WorkingDirectory (Split-Path -Parent $PSScriptRoot)
# Cada 3 horas desde las 08:20 hora local (08:20, 11:20, 14:20, 17:20 y 20:20): la PC se usa de 8:00 a 23:00.
$disparador = New-ScheduledTaskTrigger -Once -At ([datetime]::Today.AddHours(8).AddMinutes(20)) `
    -RepetitionInterval (New-TimeSpan -Hours 3)
$ajustes = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 15) -MultipleInstances IgnoreNew `
    -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 5)  # una corrida de prueba terminó con 0xC000013A sin causa clara
$usuario = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive

Register-ScheduledTask -TaskName $nombre -Action $accion -Trigger $disparador -Settings $ajustes `
    -Principal $usuario -Description 'Trae los avisos de SENAMHI (S13) y el comunicado ENFEN (S8) a la base PostgreSQL (proyecto peru-riesgo-3d).' -Force | Out-Null
Get-ScheduledTask -TaskName $nombre | Select-Object TaskName, State
