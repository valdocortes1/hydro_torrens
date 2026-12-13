# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Catálogo Nacional de Estaciones IDEAM (CNE): HydroTorrens
 Archivo: core/station_catalog.py

 Lee, sincroniza, valida y normaliza el Catálogo Nacional de Estaciones del
 IDEAM (CNE), manteniendo lógica Python pura desacoplada de Qt/GUI:
   - Sincronización en vivo desde Datos Abiertos Colombia (dataset oficial
     hp9r-jxuu: https://www.datos.gov.co/api/views/hp9r-jxuu/rows.csv) con
     respaldo SODA v2/v3 y caché comprimida en el perfil del usuario.
   - Respaldo offline automático embebido en stations/CNE_IDEAM.csv.gz.
   - Normalización de códigos IDEAM (retira ceros sobrantes preservando 8
     dígitos mínimos y códigos nuevos de 10 dígitos significativos).
   - Distinción entre estaciones propias del IDEAM y redes de terceras
     entidades / convenios (Cenicafé, CARs, EPM, CVC, SIATA, EAAB, etc.).
   - Parseo de LATITUD/LONGITUD con coma o punto decimal a WGS84 (EPSG:4326).
   - Filtrado y reporte de coordenadas anómalas fuera del dominio de Colombia.
   - Conversión de fechas DD/MM/YYYY a formato ISO YYYY-MM-DD.
   - Clasificación de región hidrológica IDF (R1-R4, método simplificado
     INVIAS / Vargas & Díaz-Granados) con normalización NFKD de tildes.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

from collections import Counter
import csv
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import gzip
import io
import json
import logging
from pathlib import Path
from typing import Callable, Iterable, Optional
import unicodedata

import requests

_LOGGER = logging.getLogger(__name__)


# Endpoints oficiales del Catálogo Nacional de Estaciones (Datos Abiertos Colombia)
CNE_DATASET_ID = "hp9r-jxuu"
CNE_PORTAL_URL = (
    "https://www.datos.gov.co/Ambiente-y-Desarrollo-Sostenible/"
    "Cat-logo-Nacional-de-Estaciones-del-IDEAM/hp9r-jxuu"
)
CNE_CSV_DOWNLOAD_URL = (
    f"https://www.datos.gov.co/api/views/{CNE_DATASET_ID}/rows.csv?accessType=DOWNLOAD"
)
CNE_SODA_V2_URL = f"https://www.datos.gov.co/resource/{CNE_DATASET_ID}.json"
CNE_SODA_V3_URL = f"https://www.datos.gov.co/api/v3/views/{CNE_DATASET_ID}/query.json"
CNE_METADATA_URL = f"https://www.datos.gov.co/api/views/{CNE_DATASET_ID}.json"

IDEAM_ENTITY_DEFAULT = "INSTITUTO DE HIDROLOGÍA METEOROLOGÍA Y ESTUDIOS AMBIENTALES"

# Categorías de estaciones del catálogo IDEAM según la variable de interés
PRECIPITATION_CATEGORIES: tuple[str, ...] = (
    "Pluviométrica",
    "Pluviográfica",
    "Climatológica Ordinaria",
    "Climatológica Principal",
    "Agrometeorológica",
    "Meteorológica Especial",
    "Sinóptica Principal",
    "Sinóptica Secundaria",
)

HYDROLOGICAL_CATEGORIES: tuple[str, ...] = (
    "Limnimétrica",
    "Limnigráfica",
)

ALL_STATION_STATES: tuple[str, ...] = (
    "Activa",
    "En Mantenimiento",
    "Suspendida",
)

# Dominio geográfico amplio de Colombia (incluyendo San Andrés y Providencia)
# (lon_min, lat_min, lon_max, lat_max) en grados decimales WGS84 (EPSG:4326).
COLOMBIA_BBOX_WGS84: tuple[float, float, float, float] = (-82.5, -4.5, -66.5, 13.8)

# Parámetros regionales del método simplificado IDF (INVIAS / Vargas & Díaz-Granados)
PARAMETROS_REGIONALES_INVIAS: dict[str, dict[str, float]] = {
    "R1": {"a": 0.94, "b": 0.18, "c": 0.66, "d": 0.83},   # Andina
    "R2": {"a": 24.85, "b": 0.22, "c": 0.50, "d": 0.10},  # Caribe
    "R3": {"a": 13.92, "b": 0.19, "c": 0.58, "d": 0.20},  # Pacífico
    "R4": {"a": 5.53, "b": 0.17, "c": 0.63, "d": 0.42},   # Orinoquía / Amazonía
}

NOMBRE_REGION_INVIAS: dict[str, str] = {
    "R1": "Andina",
    "R2": "Caribe",
    "R3": "Pacífico",
    "R4": "Orinoquía",
}

# Claves en ASCII mayúsculas sin tildes (normalizadas vía normalize_ascii_upper)
DEPARTAMENTO_REGION_INVIAS: dict[str, str] = {
    "ANTIOQUIA": "R1",
    "BOGOTA": "R1",
    "BOGOTA D.C.": "R1",
    "BOGOTA, D.C.": "R1",
    "BOYACA": "R1",
    "CALDAS": "R1",
    "CAQUETA": "R4",
    "CUNDINAMARCA": "R1",
    "HUILA": "R1",
    "NORTE DE SANTANDER": "R1",
    "QUINDIO": "R1",
    "RISARALDA": "R1",
    "SANTANDER": "R1",
    "TOLIMA": "R1",
    "VALLE DEL CAUCA": "R1",
    "ATLANTICO": "R2",
    "BOLIVAR": "R2",
    "CESAR": "R2",
    "CORDOBA": "R2",
    "LA GUAJIRA": "R2",
    "MAGDALENA": "R2",
    "SUCRE": "R2",
    "ARCHIPIELAGO DE SAN ANDRES, PROVIDENCIA Y SANTA CATALINA": "R2",
    "SAN ANDRES Y PROVIDENCIA": "R2",
    "SAN ANDRES": "R2",
    "CHOCO": "R3",
    "CAUCA": "R3",
    "NARINO": "R3",
    "ARAUCA": "R4",
    "CASANARE": "R4",
    "META": "R4",
    "VICHADA": "R4",
    "AMAZONAS": "R4",
    "GUAINIA": "R4",
    "GUAVIARE": "R4",
    "PUTUMAYO": "R4",
    "VAUPES": "R4",
}

# Abreviaturas legibles para mostrar la entidad en la tabla de la GUI
_ENTITY_SHORT_RULES: tuple[tuple[str, str], ...] = (
    ("INSTITUTO DE HIDROLOGIA", "IDEAM"),
    ("IDEAM", "IDEAM"),
    ("FEDERACION NACIONAL DE CAFETEROS", "Fedecafé"),
    ("CENTRO NACIONAL DE INVESTIGACIONES DE CAFE", "Cenicafé"),
    ("VALLE DE ABURRA", "AMVA/SIATA"),
    ("ACUEDUCTO Y ALCANTARILLADO DE BOGOTA", "EAAB"),
    ("EMPRESAS PUBLICAS DE MEDELLIN", "EPM"),
    ("REGIONAL DE CUNDINAMARCA", "CAR"),
    ("REGIONAL DEL VALLE DEL CAUCA", "CVC"),
    ("REGIONAL DE CALDAS", "Corpocaldas"),
    ("REGIONAL DE ANTIOQUIA", "Corantioquia"),
    ("REGIONAL DE RISARALDA", "Carder"),
    ("REGIONAL DEL QUINDIO", "CRQ"),
    ("REGIONAL DEL TOLIMA", "Cortolima"),
    ("REGIONAL DE BOYACA", "Corpoboyacá"),
    ("REGIONAL DE SANTANDER", "CAS"),
    ("REGIONAL DEL ALTO MAGDALENA", "CAM"),
    ("REGIONAL DE URABA", "Corpourabá"),
    ("ISAGEN", "Isagén"),
    ("ARROCEROS", "Fedearroz"),
    ("PARTICULARES", "Particular"),
)


def normalize_ascii_upper(text: object) -> str:
    """Elimina tildes/diacríticos (NFKD) y retorna cadena limpia en mayúsculas."""
    if text is None:
        return ""
    raw = unicodedata.normalize("NFKD", str(text).strip())
    ascii_only = raw.encode("ascii", "ignore").decode("ascii")
    return " ".join(ascii_only.upper().split())


def _canonical_col_key(header: object) -> str:
    """Normaliza encabezados de CSV/Excel unificando espacios y guiones bajos."""
    return normalize_ascii_upper(header).replace(" ", "_").replace("-", "_")


def is_ideam_entity(entity: object) -> bool:
    """Retorna True si la estación pertenece al IDEAM (o si la entidad viene vacía en catálogos antiguos)."""
    key = normalize_ascii_upper(entity)
    if not key:
        return True
    return ("IDEAM" in key) or ("INSTITUTO DE HIDROLOGIA" in key)


def short_entity_label(entity: object) -> str:
    """Devuelve una etiqueta corta y legible para la tabla de estaciones."""
    raw = str(entity or "").strip()
    if not raw:
        return "IDEAM"
    key = normalize_ascii_upper(raw)
    for token, label in _ENTITY_SHORT_RULES:
        if token in key:
            return label
    return raw[:18] + ("…" if len(raw) > 18 else "")


def normalize_station_code(raw_code: object) -> str:
    """
    Normaliza códigos del CNE / DHIME / datos.gov.co:
      - 11010010.0  -> '11010010'
      - '0035060220' -> '35060220' (retira ceros sobrantes manteniendo >= 8 dígitos)
      - '2401500052' -> '2401500052' (preserva códigos nuevos de 10 dígitos reales)
    """
    if raw_code is None:
        return ""
    if isinstance(raw_code, (int, float)):
        if raw_code != raw_code:  # NaN
            return ""
        return str(int(round(raw_code))).zfill(8)
    cleaned = str(raw_code).strip()
    if not cleaned:
        return ""
    if cleaned.endswith(".0"):
        cleaned = cleaned[:-2]
    if cleaned.isdigit():
        stripped = cleaned.lstrip("0") or "0"
        return stripped.zfill(8)
    return cleaned


def parse_decimal_coord(raw_val: object) -> Optional[float]:
    """Convierte coordenadas con coma o punto decimal a float; retorna None si falla."""
    if raw_val is None:
        return None
    if isinstance(raw_val, (int, float)):
        val = float(raw_val)
        return None if val != val else val
    text = str(raw_val).strip().replace(",", ".")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_ideam_date(raw_val: object, datemode: int = 0) -> str:
    """Convierte fecha IDEAM (DD/MM/YYYY o serial Excel) a ISO 'YYYY-MM-DD'."""
    if raw_val is None:
        return ""
    if isinstance(raw_val, (int, float)) and raw_val > 0:
        try:
            import xlrd
            y, m, d, *_ = xlrd.xldate_as_tuple(float(raw_val), datemode)
            return f"{y:04d}-{m:02d}-{d:02d}"
        except Exception:
            return ""
    text = str(raw_val).strip()
    if not text:
        return ""
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return text


def infer_idf_region(department: object) -> Optional[str]:
    """Determina la región IDF INVIAS ('R1'-'R4') a partir del departamento."""
    key = normalize_ascii_upper(department)
    if not key:
        return None
    if key in DEPARTAMENTO_REGION_INVIAS:
        return DEPARTAMENTO_REGION_INVIAS[key]
    for dep_key, region in DEPARTAMENTO_REGION_INVIAS.items():
        if dep_key in key or key in dep_key:
            return region
    return None


@dataclass(frozen=True)
class StationRecord:
    """Registro normalizado de una estación hidrometeorológica del CNE (IDEAM y convenios)."""

    code: str
    name: str
    category: str
    technology: str
    state: str
    install_date: str
    suspend_date: str
    altitude_m: Optional[float]
    lat: float
    lon: float
    department: str
    municipality: str
    hydro_area: str
    hydro_zone: str
    hydro_subzone: str
    stream: str
    region_idf: Optional[str]
    is_automatic: bool
    is_active: bool
    entity: str = IDEAM_ENTITY_DEFAULT
    is_ideam: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


class StationCatalog:
    """Cargador, sincronizador API y filtro con caché del Catálogo Nacional de Estaciones."""

    _cache: dict[tuple[str, float], tuple[list[StationRecord], dict]] = {}

    @staticmethod
    def bundled_catalog_path() -> Path:
        """Ruta al catálogo offline embebido en stations/CNE_IDEAM.csv.gz."""
        st_dir = Path(__file__).resolve().parent.parent / "stations"
        gz_path = st_dir / "CNE_IDEAM.csv.gz"
        if gz_path.is_file():
            return gz_path
        return st_dir / "CNE_IDEAM.xls"

    @staticmethod
    def user_cache_dir() -> Path:
        """Directorio escribible por usuario para el catálogo sincronizado en vivo."""
        try:
            from qgis.core import QgsApplication

            settings_dir = QgsApplication.qgisSettingsDirPath()
            if settings_dir:
                return Path(settings_dir) / "hydro_torrens"
        except Exception as exc:
            _LOGGER.debug("Modo standalone sin QgsApplication al resolver cache dir: %s", exc)
        return Path.home() / ".hydro_torrens"

    @classmethod
    def live_catalog_path(cls) -> Path:
        """Ruta al catálogo sincronizado vía API en el perfil del usuario."""
        return cls.user_cache_dir() / "CNE_IDEAM_live.csv.gz"

    @classmethod
    def live_meta_path(cls) -> Path:
        """Ruta a los metadatos de la última sincronización API."""
        return cls.user_cache_dir() / "CNE_IDEAM_live.meta.json"

    @classmethod
    def default_catalog_path(cls) -> Path:
        """
        Resuelve el catálogo activo: prioriza el catálogo sincronizado en vivo
        en el perfil del usuario si existe y no está vacío; en caso contrario
        usa el respaldo offline embebido en stations/CNE_IDEAM.csv.gz.
        """
        live_path = cls.live_catalog_path()
        try:
            if live_path.is_file() and live_path.stat().st_size > 1024:
                return live_path
        except OSError:
            pass
        return cls.bundled_catalog_path()

    @classmethod
    def clear_cache(cls) -> None:
        cls._cache.clear()

    @classmethod
    def catalog_info(cls) -> dict:
        """Resume la fuente activa del catálogo (en vivo vs. respaldo offline) para la GUI."""
        active_path = cls.default_catalog_path()
        live_path = cls.live_catalog_path()
        is_live = False
        try:
            is_live = live_path.is_file() and active_path.resolve() == live_path.resolve()
        except OSError:
            is_live = False

        meta: dict = {}
        if is_live and cls.live_meta_path().is_file():
            try:
                meta = json.loads(cls.live_meta_path().read_text(encoding="utf-8"))
            except Exception:
                meta = {}

        if not meta or (is_live and "duplicate_codes_removed" not in meta):
            try:
                _, audit = cls.load(active_path)
                meta = {
                    **meta,
                    "valid_records": audit.get("valid_records", 0),
                    "ideam_count": audit.get("ideam_count", 0),
                    "third_party_count": audit.get("third_party_count", 0),
                    "duplicate_codes_removed": audit.get("duplicate_codes_removed", 0),
                }
            except Exception:
                if not meta:
                    meta = {}

        updated_date = ""
        if meta.get("rows_updated_iso"):
            updated_date = str(meta["rows_updated_iso"])[:10]
        elif meta.get("downloaded_at"):
            updated_date = str(meta["downloaded_at"])[:10]
        elif active_path.is_file():
            try:
                mtime = active_path.stat().st_mtime
                updated_date = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d")
            except OSError:
                updated_date = ""

        return {
            "path": active_path.as_posix(),
            "is_live": is_live,
            "source_label": (
                f"API datos.gov.co ({CNE_DATASET_ID})"
                if is_live
                else "Respaldo local offline (CNE)"
            ),
            "updated_date": updated_date,
            "valid_records": int(meta.get("valid_records", 0) or 0),
            "ideam_count": int(meta.get("ideam_count", 0) or 0),
            "third_party_count": int(meta.get("third_party_count", 0) or 0),
        }

    @classmethod
    def _fetch_dataset_updated_iso(cls, timeout_s: int = 12) -> str:
        """Consulta best-effort de rowsUpdatedAt en api/views/hp9r-jxuu.json."""
        if not CNE_METADATA_URL.startswith("https://"):
            return ""
        try:
            resp = requests.get(
                CNE_METADATA_URL,
                headers={"User-Agent": "HydroTorrens-QGIS/1.0"},
                timeout=timeout_s,
            )
            resp.raise_for_status()
            data = resp.json()
            ts = data.get("rowsUpdatedAt")
            if isinstance(ts, (int, float)) and ts > 0:
                return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime(
                    "%Y-%m-%dT%H:%M:%SZ"
                )
        except Exception as exc:
            _LOGGER.debug("No se pudo consultar rowsUpdatedAt de %s: %s", CNE_DATASET_ID, exc)
        return ""

    @classmethod
    def _download_cne_csv_bytes(
        cls,
        *,
        timeout_s: int = 45,
        app_token: Optional[str] = None,
        log_callback: Optional[Callable[[str], None]] = None,
    ) -> tuple[bytes, str]:
        """
        Descarga el Catálogo Nacional de Estaciones (hp9r-jxuu) en formato CSV UTF-8.
        Canal 1: rows.csv?accessType=DOWNLOAD (1 sola petición, sin autenticación).
        Canal 2 (respaldo): API SODA v2 JSON paginado (o v3 si se suministra app_token).
        """
        log = log_callback or (lambda _m: None)
        headers = {"User-Agent": "HydroTorrens-QGIS/1.0"}
        if app_token:
            headers["X-App-Token"] = app_token

        # Canal 1: Descarga directa CSV completa (HTTPS estricto)
        if CNE_CSV_DOWNLOAD_URL.startswith("https://"):
            try:
                log("Conectando con Datos Abiertos Colombia (hp9r-jxuu — CSV oficial)...")
                resp = requests.get(CNE_CSV_DOWNLOAD_URL, headers=headers, timeout=timeout_s)
                resp.raise_for_status()
                raw_bytes = resp.content
                if len(raw_bytes) > 50_000:
                    return raw_bytes, CNE_CSV_DOWNLOAD_URL
            except Exception as csv_err:
                log(f"Aviso: canal CSV directo no respondió ({csv_err}); intentando API SODA v2 JSON...")

        # Canal 2: Respaldo SODA v2 JSON paginado (HTTPS estricto)
        if not CNE_SODA_V2_URL.startswith("https://"):
            raise ValueError(f"Esquema URL no permitido: {CNE_SODA_V2_URL}")
        page_size = 5000
        offset = 0
        all_rows: list[dict] = []
        while True:
            resp = requests.get(
                CNE_SODA_V2_URL,
                params={"$limit": page_size, "$offset": offset, "$order": ":id"},
                headers={**headers, "Accept": "application/json"},
                timeout=timeout_s,
            )
            resp.raise_for_status()
            batch = resp.json()
            if not batch:
                break
            all_rows.extend(batch)
            if len(batch) < page_size:
                break
            offset += page_size

        if not all_rows:
            raise RuntimeError("La API de datos.gov.co (hp9r-jxuu) devolvió 0 registros.")

        col_order = [
            ("codigo", "Codigo"),
            ("nombre", "Nombre"),
            ("categoria", "Categoria"),
            ("tecnologia", "Tecnologia"),
            ("estado", "Estado"),
            ("departamento", "Departamento"),
            ("municipio", "Municipio"),
            ("altitud", "Altitud"),
            ("longitud", "LONGITUD"),
            ("latitud", "LATITUD"),
            ("fecha_instalacion", "Fecha_instalacion"),
            ("fecha_suspension", "Fecha_suspension"),
            ("corriente", "Corriente"),
            ("area_hidrografica", "Area_Hidrografica"),
            ("zona_hidrografica", "Zona_Hidrografica"),
            ("subzona_hidrografica", "Subzona_Hidrografica"),
            ("entidad", "Entidad"),
        ]
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([label for _, label in col_order])
        for row in all_rows:
            writer.writerow([row.get(k, "") for k, _ in col_order])
        return buf.getvalue().encode("utf-8"), CNE_SODA_V2_URL

    @classmethod
    def sync_from_datos_gov(
        cls,
        *,
        target_path: Optional[str | Path] = None,
        timeout_s: int = 45,
        app_token: Optional[str] = None,
        log_callback: Optional[Callable[[str], None]] = None,
    ) -> dict:
        """
        Descarga el Catálogo Nacional de Estaciones (hp9r-jxuu) desde datos.gov.co,
        valida su integridad geográfica y lo guarda comprimido (.csv.gz) de forma atómica.

        :param target_path: Ruta destino (.csv.gz). Si es None, usa live_catalog_path().
        :return: Diccionario con auditoría y metadatos de la sincronización.
        """
        log = log_callback or (lambda _m: None)
        dest = Path(target_path) if target_path is not None else cls.live_catalog_path()
        dest.parent.mkdir(parents=True, exist_ok=True)

        raw_csv_bytes, used_url = cls._download_cne_csv_bytes(
            timeout_s=timeout_s,
            app_token=app_token,
            log_callback=log,
        )
        rows_updated_iso = cls._fetch_dataset_updated_iso(timeout_s=min(15, timeout_s))

        # Escritura atómica a temporal + validación real con StationCatalog.load()
        tmp_gz = dest.with_suffix(dest.suffix + ".tmp")
        gz_bytes = gzip.compress(raw_csv_bytes, compresslevel=9)
        tmp_gz.write_bytes(gz_bytes)
        try:
            records, audit = cls.load(tmp_gz, use_cache=False)
            if len(records) < 1000:
                raise ValueError(
                    f"El catálogo descargado solo contiene {len(records)} estaciones válidas "
                    "(se esperaban > 1000). Se conserva el catálogo anterior."
                )
            tmp_gz.replace(dest)
        except Exception:
            if tmp_gz.exists():
                try:
                    tmp_gz.unlink()
                except OSError:
                    pass
            raise

        cls.clear_cache()
        meta = {
            "dataset_id": CNE_DATASET_ID,
            "source_url": used_url,
            "portal_url": CNE_PORTAL_URL,
            "rows_updated_iso": rows_updated_iso,
            "downloaded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "catalog_path": dest.as_posix(),
            "total_rows": audit["total_rows"],
            "valid_records": audit["valid_records"],
            "invalid_geo_count": audit["invalid_geo_count"],
            "duplicate_codes_removed": audit.get("duplicate_codes_removed", 0),
            "ideam_count": audit["ideam_count"],
            "third_party_count": audit["third_party_count"],
            "size_kb": round(len(gz_bytes) / 1024.0, 1),
        }

        if target_path is None:
            try:
                cls.live_meta_path().write_text(
                    json.dumps(meta, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except OSError:
                pass

        dup_note = (
            f", {audit['duplicate_codes_removed']} duplicados consolidados"
            if audit.get("duplicate_codes_removed", 0) > 0
            else ""
        )
        log(
            f"Catálogo CNE actualizado desde datos.gov.co ({CNE_DATASET_ID}): "
            f"{audit['valid_records']} estaciones válidas "
            f"({audit['ideam_count']} IDEAM + {audit['third_party_count']} convenios/privadas"
            f"{dup_note}, {meta['size_kb']:.1f} KB)."
        )
        return meta

    @staticmethod
    def _read_raw_table(path: Path) -> tuple[list[str], list[list[object]], int]:
        """
        Lee filas crudas del catálogo desde .csv.gz / .csv (Python estándar,
        cero dependencias externas) o .xls legado (importación diferida de xlrd).
        """
        name_low = path.name.lower()
        if name_low.endswith(".csv.gz") or name_low.endswith(".csv") or name_low.endswith(".gz.tmp"):
            is_gz = name_low.endswith(".gz") or name_low.endswith(".gz.tmp")
            opener = (
                lambda p: gzip.open(p, "rt", encoding="utf-8-sig", newline="")
                if is_gz
                else open(p, "r", encoding="utf-8-sig", newline="")
            )
            with opener(path) as fh:
                reader = csv.reader(fh)
                all_rows = list(reader)
            if len(all_rows) < 2:
                raise ValueError(f"El catálogo IDEAM '{path.name}' no contiene registros.")
            headers = [_canonical_col_key(h) for h in all_rows[0]]
            return headers, all_rows[1:], 0

        try:
            import xlrd
        except ImportError as err:
            raise ImportError(
                f"Se requiere 'xlrd' para leer '{path.name}'. Usa el catálogo nativo CNE_IDEAM.csv.gz."
            ) from err
        workbook = xlrd.open_workbook(str(path))
        sheet = workbook.sheet_by_index(0)
        if sheet.nrows < 2:
            raise ValueError(f"El catálogo IDEAM '{path.name}' no contiene registros.")
        headers = [_canonical_col_key(sheet.cell_value(0, c)) for c in range(sheet.ncols)]
        data_rows = [
            [sheet.cell_value(r, c) for c in range(sheet.ncols)]
            for r in range(1, sheet.nrows)
        ]
        return headers, data_rows, workbook.datemode

    @classmethod
    def load(
        cls,
        xls_path: Optional[str | Path] = None,
        use_cache: bool = True,
    ) -> tuple[list[StationRecord], dict]:
        """
        Carga y sanitiza el catálogo nacional de estaciones (CNE_IDEAM.csv.gz, .csv o .xls).

        :param xls_path: Ruta al catálogo. Si es None, usa default_catalog_path().
        :param use_cache: Reutiliza el catálogo parseado si el archivo no ha cambiado.
        :return: (records, audit_summary)
        """
        path = Path(xls_path) if xls_path is not None else cls.default_catalog_path()
        if not path.is_file():
            raise FileNotFoundError(
                f"No se encontró el catálogo IDEAM en: {path.as_posix()}"
            )

        cache_key = (str(path.resolve()), path.stat().st_mtime)
        if use_cache and cache_key in cls._cache:
            records, summary = cls._cache[cache_key]
            return list(records), dict(summary)

        headers, data_rows, datemode = cls._read_raw_table(path)
        col_idx = {h: i for i, h in enumerate(headers)}

        required = ("CODIGO", "NOMBRE", "CATEGORIA", "ESTADO", "LATITUD", "LONGITUD")
        missing = [col for col in required if col not in col_idx]
        if missing:
            raise ValueError(
                f"Faltan columnas obligatorias en {path.name}: {', '.join(missing)}"
            )

        def cell(row_vals: list[object], *col_names: str) -> object:
            for cname in col_names:
                idx = col_idx.get(cname)
                if idx is not None and idx < len(row_vals):
                    return row_vals[idx]
            return ""

        def _record_priority(rec: StationRecord) -> tuple[int, int, int, str]:
            state_key = normalize_ascii_upper(rec.state)
            state_rank = (
                3 if state_key == "ACTIVA"
                else (2 if "MANTENIMIENTO" in state_key else 1)
            )
            completeness = (
                (1 if rec.altitude_m is not None else 0)
                + (1 if rec.install_date else 0)
                + (1 if rec.name else 0)
                + (1 if rec.department else 0)
                + (1 if rec.hydro_subzone else 0)
                + (1 if rec.stream else 0)
            )
            return (state_rank, 1 if rec.is_ideam else 0, completeness, rec.install_date or "")

        lon_min, lat_min, lon_max, lat_max = COLOMBIA_BBOX_WGS84
        records: list[StationRecord] = []
        code_to_idx: dict[str, int] = {}
        duplicate_codes_removed = 0
        invalid_geo: list[dict] = []

        for row_num, row_vals in enumerate(data_rows, start=2):
            code = normalize_station_code(cell(row_vals, "CODIGO"))
            name = str(cell(row_vals, "NOMBRE") or "").strip()
            lat = parse_decimal_coord(cell(row_vals, "LATITUD"))
            lon = parse_decimal_coord(cell(row_vals, "LONGITUD"))

            if (
                not code
                or lat is None
                or lon is None
                or not (lat_min <= lat <= lat_max and lon_min <= lon <= lon_max)
            ):
                invalid_geo.append(
                    {"row": row_num, "code": code, "name": name, "lat": lat, "lon": lon}
                )
                continue

            category = str(cell(row_vals, "CATEGORIA") or "").strip()
            technology = str(cell(row_vals, "TECNOLOGIA") or "").strip()
            state = str(cell(row_vals, "ESTADO") or "").strip()
            install_date = parse_ideam_date(cell(row_vals, "FECHA_INSTALACION"), datemode)
            suspend_date = parse_ideam_date(cell(row_vals, "FECHA_SUSPENSION"), datemode)
            alt_val = parse_decimal_coord(cell(row_vals, "ALTITUD"))
            department = str(cell(row_vals, "DEPARTAMENTO") or "").strip()
            municipality = str(cell(row_vals, "MUNICIPIO") or "").strip()
            hydro_area = str(cell(row_vals, "AREA_HIDROGRAFICA") or "").strip()
            hydro_zone = str(cell(row_vals, "ZONA_HIDROGRAFICA") or "").strip()
            hydro_subzone = str(cell(row_vals, "SUBZONA_HIDROGRAFICA") or "").strip()
            stream = str(cell(row_vals, "CORRIENTE") or "").strip()
            raw_entity = str(cell(row_vals, "ENTIDAD") or "").strip()
            entity = raw_entity or IDEAM_ENTITY_DEFAULT
            ent_is_ideam = is_ideam_entity(raw_entity)

            is_automatic = "AUTOMATICA" in normalize_ascii_upper(technology)
            is_active = normalize_ascii_upper(state) == "ACTIVA"

            rec = StationRecord(
                code=code,
                name=name,
                category=category,
                technology=technology,
                state=state,
                install_date=install_date,
                suspend_date=suspend_date,
                altitude_m=alt_val,
                lat=lat,
                lon=lon,
                department=department,
                municipality=municipality,
                hydro_area=hydro_area,
                hydro_zone=hydro_zone,
                hydro_subzone=hydro_subzone,
                stream=stream,
                region_idf=infer_idf_region(department),
                is_automatic=is_automatic,
                is_active=is_active,
                entity=entity,
                is_ideam=ent_is_ideam,
            )
            existing_idx = code_to_idx.get(code)
            if existing_idx is not None:
                duplicate_codes_removed += 1
                if _record_priority(rec) > _record_priority(records[existing_idx]):
                    records[existing_idx] = rec
            else:
                code_to_idx[code] = len(records)
                records.append(rec)

        state_counter: Counter[str] = Counter()
        category_counter: Counter[str] = Counter()
        automatic_count = 0
        ideam_count = 0
        third_party_count = 0
        for rec in records:
            state_counter[rec.state] += 1
            category_counter[rec.category] += 1
            if rec.is_automatic:
                automatic_count += 1
            if rec.is_ideam:
                ideam_count += 1
            else:
                third_party_count += 1

        summary = {
            "catalog_path": path.as_posix(),
            "total_rows": len(data_rows),
            "valid_records": len(records),
            "invalid_geo_count": len(invalid_geo),
            "invalid_geo_samples": invalid_geo[:10],
            "duplicate_codes_removed": duplicate_codes_removed,
            "by_state": dict(state_counter),
            "by_category": dict(category_counter),
            "automatic_count": automatic_count,
            "ideam_count": ideam_count,
            "third_party_count": third_party_count,
        }

        if use_cache:
            cls._cache[cache_key] = (list(records), dict(summary))

        return records, summary

    @staticmethod
    def filter_records(
        records: Iterable[StationRecord],
        *,
        categories: Optional[Iterable[str]] = None,
        states: Optional[Iterable[str]] = None,
        only_automatic: bool = False,
        only_ideam: bool = False,
        subzone: Optional[str] = None,
    ) -> list[StationRecord]:
        """Filtra una lista de StationRecord por categoría, estado, tecnología, entidad o subzona."""
        cat_set = {normalize_ascii_upper(c) for c in categories} if categories else None
        state_set = {normalize_ascii_upper(s) for s in states} if states else None
        subzone_key = normalize_ascii_upper(subzone) if subzone else None

        filtered: list[StationRecord] = []
        for rec in records:
            if only_ideam and not rec.is_ideam:
                continue
            if cat_set is not None and normalize_ascii_upper(rec.category) not in cat_set:
                continue
            if state_set is not None and normalize_ascii_upper(rec.state) not in state_set:
                continue
            if only_automatic and not rec.is_automatic:
                continue
            if subzone_key and subzone_key not in normalize_ascii_upper(rec.hydro_subzone):
                continue
            filtered.append(rec)
        return filtered
