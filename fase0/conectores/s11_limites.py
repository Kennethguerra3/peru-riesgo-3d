"""S11 · Límites político-administrativos y ubigeo oficiales (Plataforma Nacional de Datos Abiertos)."""
from __future__ import annotations

import struct
import zipfile

from conectores import dkan
from conectores.base import Contexto, campos_http, nombre_archivo_seguro
from conectores.s3_catalogo_igp import analizar_csv
from http_util import crear_cliente, pedir
from models import ResultadoFuente

PATRON_BUSQUEDA = r"l[ií]mite|ubigeo|cartograf"
PATRONES_CLAVE = {
    "limites": r"^limites-departamentales$",
    "ubigeo_inei": r"^ubigeos-c[oó]digos.*inei",
}
MAX_ZIP_BYTES = 30_000_000


def leer_dbf_cabecera(datos: bytes) -> dict:
    """Número de registros y campos de un .dbf (cabecera dBase III)."""
    n_reg = struct.unpack("<I", datos[4:8])[0]
    long_cab = struct.unpack("<H", datos[8:10])[0]
    campos = []
    pos = 32
    while pos + 32 <= long_cab and datos[pos] != 0x0D:
        nombre = datos[pos:pos + 11].split(b"\x00", 1)[0].decode("latin-1")
        tipo = chr(datos[pos + 11])
        longitud = datos[pos + 16]
        campos.append({"nombre": nombre, "tipo_dbf": tipo, "longitud": longitud})
        pos += 32
    return {"n_registros": n_reg, "campos": campos}


def inspeccionar_zip(ruta) -> dict:
    with zipfile.ZipFile(ruta) as z:
        nombres = z.namelist()
        info = {"archivos": nombres}
        prj = [n for n in nombres if n.lower().endswith(".prj")]
        dbf = [n for n in nombres if n.lower().endswith(".dbf")]
        info["tiene_shp"] = any(n.lower().endswith(".shp") for n in nombres)
        if prj:
            info["prj"] = z.read(prj[0]).decode("latin-1")[:400]
        if dbf:
            info["dbf"] = leer_dbf_cabecera(z.read(dbf[0])[:4096])
        csvs = [n for n in nombres if n.lower().endswith(".csv")]
        if csvs:
            an = analizar_csv(z.read(csvs[0]))
            info["csv"] = {k: an[k] for k in ("codificacion", "separador", "encabezados", "n_filas",
                                                 "filas_con_columnas_distintas", "filas_con_primera_columna_vacia",
                                                 "primeras_filas", "ultimas_filas")}
    return info


def validar(ctx: Contexto) -> ResultadoFuente:
    peticiones, errores, detalles = [], [], {}
    with crear_cliente() as c:
        rl, nombres = dkan.package_list(c)
        if rl is not None:
            peticiones.append(rl.resumen())
        candidatos = dkan.filtrar(nombres, PATRON_BUSQUEDA)
        detalles["datasets_que_coinciden"] = candidatos
        detalles["datasets_limites_provinciales"] = [n for n in dkan.filtrar(nombres, r"provinc") if dkan.filtrar([n], r"l[ií]mite")]
        datasets = {}
        for clave, patron in PATRONES_CLAVE.items():
            elegido = next(iter(dkan.filtrar(candidatos, patron)), None)
            if not elegido:
                datasets[clave] = {"encontrado": False}
                continue
            rs, paquete, err = dkan.package_show(c, elegido)
            peticiones.append(rs.resumen())
            if paquete is None:
                datasets[clave] = {"encontrado": True, "nombre": elegido, "error": err}
                continue
            try:
                crudo = rs.json()["result"][0]
                grupos = [g.get("title") for g in crudo.get("groups", [])]
                etiquetas = [t.get("name") for t in crudo.get("tags", [])]
            except (ValueError, KeyError, IndexError, TypeError):
                grupos, etiquetas = [], []
            ds = {"encontrado": True, "nombre": paquete.name, "titulo": paquete.title, "grupos": grupos, "etiquetas": etiquetas,
                  "licencia": paquete.license_title, "metadata_modified": paquete.metadata_modified, "recursos": []}
            for rec in paquete.resources:
                rh = pedir(c, rec.url, metodo="HEAD")
                peticiones.append(rh.resumen())
                item = {"nombre": rec.name, "formato_declarado": rec.format, "tamano_declarado": rec.size, "url": rec.url,
                        "head_status": rh.status, "content_type": rh.content_type, "content_length": rh.content_length_header,
                        "error": rh.error}
                es_zip = rec.url.lower().endswith(".zip")
                es_csv = rec.url.lower().endswith(".csv")
                if rh.ok and (es_zip and rh.content_length_header is not None and rh.content_length_header <= MAX_ZIP_BYTES or es_csv):
                    destino = ctx.dir_descargas / "s11" / nombre_archivo_seguro(rec.url)
                    rd = pedir(c, rec.url, destino=destino)
                    peticiones.append(rd.resumen())
                    item["descarga_status"] = rd.status
                    item["bytes_descargados"] = rd.tamano_bytes
                    if rd.ok and es_zip:
                        try:
                            item["zip"] = inspeccionar_zip(destino)
                        except zipfile.BadZipFile as e:
                            item["zip_error"] = str(e)
                    elif rd.ok and es_csv:
                        an = analizar_csv(destino.read_bytes())
                        item["csv"] = {k: an[k] for k in ("codificacion", "separador", "encabezados", "n_filas", "primeras_filas")}
                ds["recursos"].append(item)
            datasets[clave] = ds
        detalles["datasets"] = datasets

    lim = datasets.get("limites", {})
    recursos_ok = [r for r in lim.get("recursos", []) if r.get("zip", {}).get("tiene_shp")]
    ub = datasets.get("ubigeo_inei", {})
    ub_csv = next((r for r in ub.get("recursos", []) if r.get("csv")), None)
    ub_zip_csv = next((r for r in ub.get("recursos", []) if r.get("zip", {}).get("csv")), None)
    principal = rl
    if len(recursos_ok) >= 1:
        veredicto = "APTA"
        motivo = (f"Dataset '{lim.get('titulo')}' (grupo: {', '.join(lim.get('grupos') or []) or 's/d'}) con "
                  f"{len(recursos_ok)} shapefile(s) verificados (descargados y abiertos): "
                  + "; ".join(f"{r['nombre']} ({r.get('zip', {}).get('dbf', {}).get('n_registros')} registros)" for r in recursos_ok)
                  + ".")
        hay_prov = bool(detalles["datasets_limites_provinciales"]) or any(
            "provinc" in (r.get("nombre") or "").lower() for r in lim.get("recursos", []))
        detalles["hay_limites_provinciales"] = hay_prov
        if not hay_prov:
            motivo += " No se encontró un recurso de límites provinciales en la plataforma."

        if ub_csv:
            formatos = ", ".join(f"{r['nombre']} ({r['formato_declarado']})" for r in ub.get("recursos", []))
            motivo += (f" Dataset de ubigeo del INEI: recursos [{formatos}]; el CSV '{ub_csv['nombre']}' tiene "
                       f"{ub_csv['csv']['n_filas']} filas.")
        if ub_zip_csv:
            motivo += (f" El ZIP '{ub_zip_csv['nombre']}' ({ub_zip_csv['url']}) contiene un CSV con "
                       f"{ub_zip_csv['zip']['csv']['n_filas']} filas no vacías, de las cuales "
                       f"{ub_zip_csv['zip']['csv']['filas_con_primera_columna_vacia']} no tienen código (notas al pie).")
    else:
        veredicto = "MANUAL"
        motivo = "No se pudo verificar una fuente oficial de límites descargable; cargar a mano."
    return ResultadoFuente(
        id="S11", nombre="Límites y ubigeo oficiales (datosabiertos.gob.pe)",
        url_principal=f"{dkan.API}/package_show?id=limites-departamentales", peticiones=peticiones,
        **(campos_http(principal) if principal else {}), n_registros=len(recursos_ok),
        veredicto=veredicto, motivo=motivo, detalles=detalles, errores=errores,
    )
