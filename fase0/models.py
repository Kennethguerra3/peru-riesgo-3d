"""Modelos pydantic v2 con el esquema ESPERADO de cada fuente (Fase 0).

Los modelos aceptan campos extra (extra="allow") para poder detectar y reportar
diferencias entre lo esperado y lo recibido, sin descartar información.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Veredicto = Literal["APTA", "APTA CON FALLBACK", "MANUAL", "DESCARTADA"]


# ---------------------------------------------------------------- S1 USGS
class UsgsProperties(BaseModel):
    model_config = ConfigDict(extra="allow")

    mag: float | None
    place: str | None
    time: int = Field(description="Epoch en milisegundos (UTC)")
    updated: int
    url: str
    detail: str
    status: str
    tsunami: int
    type: str
    magType: str | None
    ids: str
    net: str
    code: str


class UsgsGeometry(BaseModel):
    type: Literal["Point"]
    coordinates: list[float] = Field(description="[lon, lat, profundidad_km]")

    @field_validator("coordinates")
    @classmethod
    def _tres_coordenadas(cls, v: list[float]) -> list[float]:
        if len(v) != 3:
            raise ValueError(f"se esperaban 3 coordenadas [lon, lat, prof_km], llegaron {len(v)}")
        return v


class UsgsFeature(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["Feature"]
    properties: UsgsProperties
    geometry: UsgsGeometry
    id: str


class UsgsFeatureCollection(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["FeatureCollection"]
    metadata: dict[str, Any]
    features: list[UsgsFeature]


class UsgsConteo(BaseModel):
    model_config = ConfigDict(extra="allow")

    count: int
    maxAllowed: int | None = None


CAMPOS_USGS_PROPERTIES = [
    "mag", "place", "time", "updated", "url", "detail", "status",
    "tsunami", "type", "magType", "ids", "net", "code",
]


# ---------------------------------------------------------------- S2 IGP CENSIS
class IgpUltimoSismo(BaseModel):
    """Respuesta de /api/ultimo-sismo (descubierta en los bundles de la SPA)."""

    model_config = ConfigDict(extra="allow")

    id: int
    codigo: str
    numero: int
    fecha_hora: datetime
    magnitud: float
    referencia: str
    latitud: float
    longitud: float
    profundidad: float
    intensidades: str | None = None
    tipo_evento: str | None = None
    simulacro: int | None = None
    created_at: datetime | None = None
    mapa_sismico_url: str | None = None
    mapa_acelerometrico_url: str | None = None


class IgpSismoReportado(BaseModel):
    """Elemento de /api/ultimo-sismo/ajaxb/{anio}."""

    model_config = ConfigDict(extra="allow")

    codigo: str
    idlistasismos: int
    fecha_local: datetime
    hora_local: datetime
    fecha_utc: datetime
    hora_utc: datetime
    latitud: float
    longitud: float
    magnitud: float
    profundidad: float
    referencia: str
    numero_reporte: int | None = None
    intensidad: str | None = None
    tipomagnitud: str | None = None
    reporte_acelerometrico_pdf: str | None = None
    publicado: str | None = None
    createdAt: datetime | None = None
    updatedAt: datetime | None = None


class IgpEstadisticaAnual(BaseModel):
    """Respuesta de /api/ultimo-sismo/inicio."""

    numSismosPorMes: list[int]
    numSismosTotal: int
    anho: str


# ---------------------------------------------------------------- S6/S7 índices
class RegistroIndice(BaseModel):
    anio: int
    mes: int | None = Field(default=None, description="1-12 para series mensuales")
    temporada: str | None = Field(default=None, description="Trimestre móvil (DJF, JFM, ...) para RONI")
    valor: float


# ---------------------------------------------------------------- S4 ArcGIS REST
class ArcgisCampo(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    type: str
    alias: str | None = None
    length: int | None = None


class ArcgisLayerInfo(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: int
    name: str
    type: str
    geometryType: str | None = None
    capabilities: str | None = None
    maxRecordCount: int | None = None
    supportedQueryFormats: str | None = None
    extent: dict[str, Any] | None = None
    sourceSpatialReference: dict[str, Any] | None = None
    fields: list[ArcgisCampo] | None = None

    @property
    def soporta_query(self) -> bool:
        return "query" in (self.capabilities or "").lower()

    @property
    def soporta_geojson(self) -> bool:
        return "geojson" in (self.supportedQueryFormats or "").lower()

    @property
    def wkid(self) -> int | None:
        for sr in (self.sourceSpatialReference, (self.extent or {}).get("spatialReference")):
            if sr:
                return sr.get("latestWkid") or sr.get("wkid")
        return None


class ArcgisErrorDetalle(BaseModel):
    code: int
    message: str
    details: list[Any] = []


class ArcgisError(BaseModel):
    error: ArcgisErrorDetalle


# ---------------------------------------------------------------- CKAN / DKAN
class CkanRecurso(BaseModel):
    model_config = ConfigDict(extra="ignore")  # no se guardan datos personales de contacto

    id: str
    name: str | None = None
    format: str | None = None
    url: str
    size: str | None = None
    mimetype: str | None = None


class CkanPaquete(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    name: str
    title: str
    license_title: str | None = None
    metadata_modified: str | None = None
    resources: list[CkanRecurso] = []


# ---------------------------------------------------------------- Informe
class Esquema(BaseModel):
    esperado: list[str] = []
    detectado: list[str] = []
    faltantes: list[str] = []
    extra: list[str] = []
    tipos: dict[str, str] = {}
    errores_validacion: list[str] = []


class ResultadoFuente(BaseModel):
    id: str
    nombre: str
    url_principal: str
    peticiones: list[dict[str, Any]] = []
    status_http: int | None = None
    latencia_ms: float | None = None
    ssl_valido: bool | None = None
    content_type: str | None = None
    tamano_bytes: int | None = None
    n_registros: int | None = None
    esquema: Esquema = Esquema()
    registro_mas_reciente: str | None = None
    antiguedad_dias: float | None = None
    veredicto: Veredicto
    motivo: str
    detalles: dict[str, Any] = {}
    errores: list[str] = []
