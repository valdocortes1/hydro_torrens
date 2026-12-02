# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Pasarela Híbrida de Series Hidrometeorológicas IDEAM: HydroTorrens
 Archivo: core/series_gateway.py

 Provee adquisición y normalización unificada de series temporales desde dos
 canales complementarios (100 % Python puro, sin dependencias de GUI/tkinter):
   1. Conector DHIME (archivos oficiales CSV / XLSX descargados de
      dhime.ideam.gov.co): repara codificación corrupta típica del IDEAM,
      detecta automáticamente separador, variable, unidad, tipo de análisis y
      separa archivos multi-estación en series individuales.
   2. Conector API SODA (datos.gov.co): consulta sensores automáticos vía HTTP
      GET con paginación controlada, agregación diaria y etiquetado obligatorio
      'DATO_CRUDO_AUTOMATICO' para preservar la trazabilidad científica.
   3. Caché reproducible en disco por cuenca (hidrologia/series/).
-------------------------------------------------------------------------------
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Callable, Iterable, Optional

import numpy as np
import pandas as pd
import requests

from .station_catalog import normalize_ascii_upper, normalize_station_code


SOURCE_DHIME = "DHIME_VALIDADO"
SOURCE_API_RAW = "DATO_CRUDO_AUTOMATICO"

# Datasets oficiales del IDEAM en Datos Abiertos Colombia (API SODA)
SOCRATA_BASE_URL = "https://www.datos.gov.co/resource"
SOCRATA_DATASETS: dict[str, dict[str, str]] = {
    "precipitacion": {
        "dataset_id": "s54a-sgyg",
        "label": "Precipitación (sensores automáticos - s54a-sgyg)",
        "variable": "Precipitación",
        "unit": "mm",
        "daily_agg": "sum",
        "code_field": "codigoestacion",
        "name_field": "nombreestacion",
        "date_field": "fechaobservacion",
        "value_field": "valorobservado",
    },
    "temperatura": {
        "dataset_id": "sbwg-7ju4",
        "label": "Temperatura / Crudos automáticos (sbwg-7ju4)",
        "variable": "Temperatura",
        "unit": "°C",
        "daily_agg": "mean",
        "code_field": "codigoestacion",
        "name_field": "nombreestacion",
        "date_field": "fechaobservacion",
        "value_field": "valorobservado",
    },
    "humedad": {
        "dataset_id": "uext-mhny",
        "label": "Humedad del aire (uext-mhny)",
        "variable": "Humedad",
        "unit": "%",
        "daily_agg": "mean",
        "code_field": "codigoestacion",
        "name_field": "nombreestacion",
        "date_field": "fechaobservacion",
        "value_field": "valorobservado",
    },
    "caudal_medio_diario": {
        "dataset_id": "jxnq-r3i9",
        "label": "Caudales medios diarios (jxnq-r3i9)",
        "variable": "Caudal",
        "unit": "m³/s",
        "daily_agg": "mean",
        "code_field": "codigoestacion",
        "name_field": "nombreestacion",
        "date_field": "fechaobservacion",
        "value_field": "valorobservado",
    },
}

_ENCODING_FIXES: tuple[tuple[str, str], ...] = (
    ("mÃ¡ximo", "máximo"),
    ("mÃ¡ximos", "máximos"),
    ("mÃ¡x", "máx"),
    ("mÃ­nimo", "mínimo"),
    ("mÃ­nimos", "mínimos"),
    ("mÃ­n", "mín"),
    ("precipitaciÃ³n", "precipitación"),
    ("estaciÃ³n", "estación"),
    ("Ã¡", "á"),
    ("Ã©", "é"),
    ("Ã­", "í"),
    ("Ã³", "ó"),
    ("Ãº", "ú"),
    ("Ã±", "ñ"),
    ("Â°", "°"),
    ("Â", ""),
)


def fix_ideam_mojibake(text: object) -> str:
    """Repara cadenas UTF-8 decodificadas erróneamente como Latin-1 por DHIME."""
    if text is None:
        return ""
    out = str(text)
    for bad, good in _ENCODING_FIXES:
        if bad in out:
            out = out.replace(bad, good)
    return out.strip()


def extract_station_code_from_text(text: object) -> str:
    """Extrae código IDEAM de 8 dígitos desde un nombre/etiqueta o texto libre."""
    if text is None:
        return ""
    raw = str(text).strip()
    if raw.isdigit() and len(raw) == 8:
        return raw
    match = re.search(r"\[(\d{7,9})\]", raw)
    if match:
        return match.group(1).zfill(8)
    match = re.search(r"\b(\d{8})\b", raw)
    if match:
        return match.group(1)
    return normalize_station_code(raw)


def identify_variable_and_unit(unit_raw: object, param_raw: object = "") -> tuple[str, str]:
    """Identifica variable hidrológica y unidad SI estándar a partir de metadatos IDEAM."""
    u = fix_ideam_mojibake(unit_raw).lower().strip()
    p = normalize_ascii_upper(fix_ideam_mojibake(param_raw))

    if "m³/s" in u or "m3/s" in u or "m^3/s" in u or "CAUDAL" in p:
        return "Caudal", "m³/s"
    if "mm" in u or "PRECIPITACION" in p or "LLUVIA" in p:
        return "Precipitación", "mm"
    if "°c" in u or "celsius" in u or "grados" in u or "TEMPERATURA" in p:
        return "Temperatura", "°C"
    if "%" in u or "HUMEDAD" in p:
        return "Humedad", "%"
    if (u == "m" or "cm" in u) or "NIVEL" in p:
        return "Nivel", "m"
    return "Desconocida", (u or "unidades")


def infer_analysis_type(param_raw: object, default: str = "max") -> str:
    """Detecta si el parámetro representa 'max', 'min' o 'medio'."""
    if param_raw is None:
        return default
    cleaned = normalize_ascii_upper(fix_ideam_mojibake(param_raw))
    if "MAXIM" in cleaned or "MAX " in cleaned or cleaned.endswith("MAX"):
        return "max"
    if "MINIM" in cleaned or "MIN " in cleaned or cleaned.endswith("MIN"):
        return "min"
    if "MEDIO" in cleaned or "PROMEDIO" in cleaned or "MEDIA" in cleaned:
        return "medio"
    return default


def _parse_numeric_series(series: pd.Series) -> pd.Series:
    """Convierte valores con coma o punto decimal a float64."""
    if pd.api.types.is_numeric_dtype(series):
        return pd.to_numeric(series, errors="coerce").astype(float)
    cleaned = series.astype(str).str.strip().str.replace(",", ".", regex=False)
    return pd.to_numeric(cleaned, errors="coerce").astype(float)


def _find_column(columns: Iterable[str], candidates: tuple[str, ...]) -> Optional[str]:
    norm_map = {normalize_ascii_upper(c): c for c in columns}
    for cand in candidates:
        cand_norm = normalize_ascii_upper(cand)
        if cand_norm in norm_map:
            return norm_map[cand_norm]
    for cand in candidates:
        cand_norm = normalize_ascii_upper(cand)
        for col_norm, orig in norm_map.items():
            if cand_norm in col_norm:
                return orig
    return None


@dataclass
class StationTimeSeries:
    """Serie temporal normalizada de una estación hidrometeorológica."""

    station_code: str
    station_name: str
    variable: str
    unit: str
    parameter_raw: str
    analysis_type: str
    source_origin: str
    source_ref: str
    df: pd.DataFrame
    warnings: list[str] = field(default_factory=list)

    def metadata_dict(self) -> dict:
        if self.df.empty:
            start_s, end_s = "", ""
        else:
            start_s = self.df["Fecha"].min().strftime("%Y-%m-%d")
            end_s = self.df["Fecha"].max().strftime("%Y-%m-%d")
        return {
            "station_code": self.station_code,
            "station_name": self.station_name,
            "variable": self.variable,
            "unit": self.unit,
            "parameter_raw": self.parameter_raw,
            "analysis_type": self.analysis_type,
            "source_origin": self.source_origin,
            "source_ref": self.source_ref,
            "n_records": int(len(self.df)),
            "start_date": start_s,
            "end_date": end_s,
            "warnings": list(self.warnings),
        }


class IdeamSeriesGateway:
    """Conector híbrido para ingesta de series DHIME (local) y API SODA (datos.gov.co)."""

    @staticmethod
    def _read_tabular_file(file_path: Path) -> pd.DataFrame:
        suffix = file_path.suffix.lower()
        if suffix in (".xlsx", ".xls"):
            return pd.read_excel(file_path)

        last_err: Optional[Exception] = None
        for enc in ("utf-8-sig", "utf-8", "latin-1"):
            try:
                with open(file_path, "r", encoding=enc, errors="strict") as fh:
                    sample = fh.read(4096)
                sep = ";" if sample.count(";") > sample.count(",") else ","
                df = pd.read_csv(file_path, sep=sep, encoding=enc, low_memory=False)
                if len(df.columns) >= 2:
                    return df
            except Exception as exc:
                last_err = exc
                continue
        raise ValueError(
            f"No se pudo leer el archivo '{file_path.name}' con codificaciones estándar: {last_err}"
        )

    @classmethod
    def load_dhime_file(
        cls,
        file_path: str | Path,
        *,
        default_analysis_type: str = "max",
        fallback_station_code: Optional[str] = None,
    ) -> list[StationTimeSeries]:
        """
        Carga un archivo CSV o XLSX descargado de DHIME (1 o varias estaciones)
        y lo normaliza en objetos StationTimeSeries.
        """
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f"No se encontró el archivo DHIME: {path.as_posix()}")

        raw_df = cls._read_tabular_file(path)
        if raw_df.empty:
            raise ValueError(f"El archivo '{path.name}' está vacío.")

        col_fecha = _find_column(raw_df.columns, ("Fecha", "FechaObservacion", "Date", "Timestamp"))
        col_valor = _find_column(raw_df.columns, ("Valor", "ValorObservado", "Value", "Dato"))
        if not col_fecha or not col_valor:
            cols_upper = {normalize_ascii_upper(c) for c in raw_df.columns}
            if {"PESO_THIESSEN_W", "CODIGO"} <= cols_upper or "FECHA_INSTALACION" in cols_upper:
                raise ValueError(
                    f"'{path.name}' es el listado de estaciones exportado desde la pestaña 5.1 "
                    "(solo contiene metadatos y pesos de Thiessen, no registros diarios de lluvia). "
                    "Usa esos códigos para descargar las series diarias en "
                    "https://dhime.ideam.gov.co/atencionciudadano/ e importa aquí los CSV/XLSX de DHIME."
                )
            raise ValueError(
                f"El archivo '{path.name}' debe contener columnas de fecha y valor "
                f"(columnas encontradas: {', '.join(map(str, raw_df.columns))})."
            )

        col_code = _find_column(raw_df.columns, ("CodigoEstacion", "Codigo", "IdEstacion"))
        col_name = _find_column(raw_df.columns, ("NombreEstacion", "Estacion", "Nombre"))
        col_unit = _find_column(raw_df.columns, ("Unidad", "UnidadMedida"))
        col_param = _find_column(raw_df.columns, ("Parametro", "DescripcionSensor", "Variable"))

        # Compatibilidad directa con formato DHIME donde la columna índice 1 trae 'NOMBRE [CODIGO]'
        if col_name is None and col_code is None and len(raw_df.columns) > 1:
            cand = raw_df.columns[1]
            if cand not in (col_fecha, col_valor):
                col_name = cand

        work = raw_df.copy()
        work["_Fecha"] = pd.to_datetime(work[col_fecha], errors="coerce")
        invalid_dates = int(work["_Fecha"].isna().sum())
        work = work.dropna(subset=["_Fecha"])
        work["_Valor"] = _parse_numeric_series(work[col_valor])
        invalid_vals = int(work["_Valor"].isna().sum())
        work = work.dropna(subset=["_Valor"])

        if work.empty:
            raise ValueError(f"El archivo '{path.name}' no contiene registros fecha/valor válidos.")

        # Construir clave de agrupación por estación para soportar archivos multi-estación
        if col_code is not None:
            work["_code"] = work[col_code].apply(normalize_station_code)
        elif col_name is not None:
            work["_code"] = work[col_name].apply(extract_station_code_from_text)
        else:
            inferred = extract_station_code_from_text(path.stem) or (fallback_station_code or path.stem)
            work["_code"] = inferred

        if col_name is not None:
            work["_name"] = work[col_name].apply(fix_ideam_mojibake)
        else:
            work["_name"] = work["_code"]

        results: list[StationTimeSeries] = []
        for code_val, grp in work.groupby("_code", sort=True):
            code = normalize_station_code(code_val) or (fallback_station_code or path.stem)
            name_val = str(grp["_name"].dropna().iloc[0]) if not grp["_name"].dropna().empty else code

            unit_raw = (
                fix_ideam_mojibake(grp[col_unit].dropna().iloc[0])
                if col_unit and not grp[col_unit].dropna().empty
                else ""
            )
            param_raw = (
                fix_ideam_mojibake(grp[col_param].dropna().iloc[0])
                if col_param and not grp[col_param].dropna().empty
                else ""
            )
            variable, unit = identify_variable_and_unit(unit_raw, param_raw)
            analysis_type = infer_analysis_type(param_raw, default=default_analysis_type)

            clean_df = (
                grp[["_Fecha", "_Valor"]]
                .rename(columns={"_Fecha": "Fecha", "_Valor": "Valor"})
                .sort_values("Fecha")
                .drop_duplicates(subset=["Fecha"], keep="last")
                .reset_index(drop=True)
            )

            warns: list[str] = []
            if invalid_dates > 0:
                warns.append(f"Se descartaron {invalid_dates} filas con fecha inválida.")
            if invalid_vals > 0:
                warns.append(f"Se descartaron {invalid_vals} filas con valor no numérico.")

            results.append(
                StationTimeSeries(
                    station_code=code,
                    station_name=name_val,
                    variable=variable,
                    unit=unit,
                    parameter_raw=param_raw or f"{variable} ({analysis_type})",
                    analysis_type=analysis_type,
                    source_origin=SOURCE_DHIME,
                    source_ref=path.as_posix(),
                    df=clean_df,
                    warnings=warns,
                )
            )

        return results

    @classmethod
    def load_dhime_batch(
        cls,
        file_paths: Iterable[str | Path],
        *,
        default_analysis_type: str = "max",
        log_callback: Optional[Callable[[str], None]] = None,
    ) -> tuple[dict[str, StationTimeSeries], list[str]]:
        """
        Importa un lote de archivos DHIME, fusionando inteligentemente múltiples
        archivos que pertenezcan a la misma estación (ordenando y deduplicando).
        """
        merged: dict[str, StationTimeSeries] = {}
        errors: list[str] = []

        for fp in file_paths:
            try:
                loaded_list = cls.load_dhime_file(
                    fp, default_analysis_type=default_analysis_type
                )
                for ts in loaded_list:
                    if ts.station_code in merged:
                        prev = merged[ts.station_code]
                        comb = (
                            pd.concat([prev.df, ts.df], ignore_index=True)
                            .sort_values("Fecha")
                            .drop_duplicates(subset=["Fecha"], keep="last")
                            .reset_index(drop=True)
                        )
                        prev.df = comb
                        prev.warnings.extend(ts.warnings)
                    else:
                        merged[ts.station_code] = ts
                    if log_callback:
                        log_callback(
                            f"DHIME cargado: {ts.station_code} ({ts.station_name}) — "
                            f"{len(ts.df)} registros [{ts.variable}, {ts.unit}]"
                        )
            except Exception as err:
                msg = f"{Path(fp).name}: {err}"
                errors.append(msg)
                if log_callback:
                    log_callback(f"Error leyendo {msg}")

        return merged, errors

    @classmethod
    def fetch_socrata_station(
        cls,
        station_code: str,
        *,
        dataset_key: str = "precipitacion",
        start_year: int = 2015,
        end_year: Optional[int] = None,
        analysis_type: str = "max",
        app_token: Optional[str] = None,
        timeout_s: int = 30,
        max_rows: int = 100_000,
        page_size: int = 10_000,
        session: Optional[requests.Session] = None,
        log_callback: Optional[Callable[[str], None]] = None,
    ) -> Optional[StationTimeSeries]:
        """
        Descarga observaciones de una estación desde la API SODA de datos.gov.co,
        agrega a resolución diaria y etiqueta explícitamente DATO_CRUDO_AUTOMATICO.
        """
        if dataset_key not in SOCRATA_DATASETS:
            raise ValueError(
                f"Dataset Socrata desconocido '{dataset_key}'. "
                f"Opciones: {', '.join(SOCRATA_DATASETS.keys())}"
            )
        spec = SOCRATA_DATASETS[dataset_key]
        code_norm = normalize_station_code(station_code)
        url = f"{SOCRATA_BASE_URL}/{spec['dataset_id']}.json"

        # En datos.gov.co (s54a-sgyg y sensores automáticos) el IDEAM indexa
        # 'codigoestacion' con 10 dígitos y ceros iniciales ('0035025110').
        # Se consulta por igualdad exacta SIN $group ni $order (que saturan el
        # servidor SODA en tablas de >180M filas) y se ordena/agrega en local.
        candidate_codes: list[str] = []
        for cand in (code_norm.zfill(10), code_norm, code_norm.lstrip("0") or code_norm):
            if cand and cand not in candidate_codes:
                candidate_codes.append(cand)

        date_parts = [f"{spec['date_field']} >= '{int(start_year)}-01-01T00:00:00'"]
        if end_year is not None:
            date_parts.append(f"{spec['date_field']} <= '{int(end_year)}-12-31T23:59:59'")
        date_where = " AND ".join(date_parts)

        headers = {"Accept": "application/json", "User-Agent": "HydroTorrens-QGIS4/2.0"}
        if app_token:
            headers["X-App-Token"] = app_token

        http = session or requests.Session()
        select_cols = f"{spec['date_field']},{spec['value_field']},{spec['name_field']}"

        rows: list[dict] = []
        for cand_code in candidate_codes:
            cand_rows: list[dict] = []
            use_date_filter = True
            offset = 0
            while offset < max_rows:
                params = {
                    spec["code_field"]: cand_code,
                    "$select": select_cols,
                    "$limit": min(page_size, max_rows - offset),
                    "$offset": offset,
                }
                if use_date_filter:
                    params["$where"] = date_where
                try:
                    resp = http.get(url, params=params, headers=headers, timeout=timeout_s)
                    resp.raise_for_status()
                    batch = resp.json()
                except requests.exceptions.Timeout:
                    if use_date_filter and offset == 0:
                        # Si el filtro por fecha en SODA demora > timeout, reintentar solo por código
                        use_date_filter = False
                        continue
                    if log_callback:
                        log_callback(
                            f"API datos.gov.co ({spec['dataset_id']}): tiempo agotado para "
                            f"{code_norm} (offset={offset}); se conservan {len(cand_rows)} lecturas."
                        )
                    break
                if not isinstance(batch, list) or not batch:
                    break
                cand_rows.extend(batch)
                if len(batch) < page_size:
                    break
                offset += len(batch)

            if cand_rows:
                rows = cand_rows
                break

        if not rows:
            if log_callback:
                log_callback(
                    f"API datos.gov.co ({spec['dataset_id']}): sin registros para {code_norm} "
                    f"(consultado también como {code_norm.zfill(10)})."
                )
            return None

        raw_df = pd.DataFrame(rows)
        date_col = spec["date_field"]
        val_col = spec["value_field"]
        if date_col not in raw_df.columns or val_col not in raw_df.columns:
            return None

        raw_df["_dt"] = pd.to_datetime(raw_df[date_col], errors="coerce")
        raw_df["_val"] = _parse_numeric_series(raw_df[val_col])
        raw_df = raw_df.dropna(subset=["_dt", "_val"])
        raw_df = raw_df[raw_df["_dt"].dt.year >= int(start_year)]
        if end_year is not None:
            raw_df = raw_df[raw_df["_dt"].dt.year <= int(end_year)]
        if raw_df.empty:
            if log_callback:
                log_callback(
                    f"API datos.gov.co ({spec['dataset_id']}): estación {code_norm} tiene registros, "
                    f"pero ninguno en el rango >= {start_year}."
                )
            return None

        raw_df["Fecha"] = raw_df["_dt"].dt.normalize()
        agg_fn = spec["daily_agg"]
        if dataset_key == "temperatura":
            agg_fn = {"max": "max", "min": "min"}.get(analysis_type, "mean")

        daily_df = (
            raw_df.groupby("Fecha", as_index=False)["_val"]
            .agg(agg_fn)
            .rename(columns={"_val": "Valor"})
            .sort_values("Fecha")
            .reset_index(drop=True)
        )
        raw_count = len(rows)
        name_col = spec["name_field"]
        station_name = (
            fix_ideam_mojibake(raw_df[name_col].dropna().iloc[0])
            if name_col in raw_df.columns and not raw_df[name_col].dropna().empty
            else code_norm
        )

        warns = [
            "DATO_CRUDO_AUTOMATICO: serie descargada de sensores automáticos en datos.gov.co "
            "sin validación oficial IDEAM; para estudios definitivos se recomienda DHIME."
        ]
        if raw_count >= max_rows:
            warns.append(f"Se alcanzó el límite de paginación ({max_rows} registros crudos).")

        if log_callback:
            log_callback(
                f"API datos.gov.co: {code_norm} ({station_name}) -> {len(daily_df)} días "
                f"(desde {raw_count} lecturas crudas)."
            )

        return StationTimeSeries(
            station_code=code_norm,
            station_name=station_name,
            variable=spec["variable"],
            unit=spec["unit"],
            parameter_raw=spec["label"],
            analysis_type=analysis_type,
            source_origin=SOURCE_API_RAW,
            source_ref=f"{url}?{spec['code_field']}={code_norm.zfill(10)}",
            df=daily_df,
            warnings=warns,
        )

    @staticmethod
    def save_series_cache(
        series_map: dict[str, StationTimeSeries],
        cache_dir: str | Path,
    ) -> str:
        """Persiste series normalizadas y manifiesto JSON dentro de hidrologia/series/."""
        out_dir = Path(cache_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        manifest: dict[str, dict] = {}

        for code, ts in series_map.items():
            csv_name = f"serie_{code}.csv"
            csv_path = out_dir / csv_name
            out_df = ts.df.copy()
            out_df["Fecha"] = pd.to_datetime(out_df["Fecha"]).dt.strftime("%Y-%m-%d")
            out_df.to_csv(csv_path, index=False, encoding="utf-8")
            meta = ts.metadata_dict()
            meta["csv_file"] = csv_name
            manifest[code] = meta

        manifest_path = out_dir / "series_manifest.json"
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2, ensure_ascii=False)
        return manifest_path.as_posix()

    @staticmethod
    def load_series_cache(cache_dir: str | Path) -> dict[str, StationTimeSeries]:
        """Recupera series normalizadas previamente guardadas en hidrologia/series/."""
        in_dir = Path(cache_dir)
        manifest_path = in_dir / "series_manifest.json"
        if not manifest_path.is_file():
            return {}
        with open(manifest_path, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)

        loaded: dict[str, StationTimeSeries] = {}
        for code, meta in manifest.items():
            csv_path = in_dir / meta.get("csv_file", f"serie_{code}.csv")
            if not csv_path.is_file():
                continue
            df = pd.read_csv(csv_path, encoding="utf-8")
            df["Fecha"] = pd.to_datetime(df["Fecha"], errors="coerce")
            df["Valor"] = pd.to_numeric(df["Valor"], errors="coerce")
            df = df.dropna(subset=["Fecha", "Valor"]).sort_values("Fecha").reset_index(drop=True)
            loaded[code] = StationTimeSeries(
                station_code=str(meta.get("station_code", code)),
                station_name=str(meta.get("station_name", code)),
                variable=str(meta.get("variable", "Desconocida")),
                unit=str(meta.get("unit", "unidades")),
                parameter_raw=str(meta.get("parameter_raw", "")),
                analysis_type=str(meta.get("analysis_type", "max")),
                source_origin=str(meta.get("source_origin", SOURCE_DHIME)),
                source_ref=str(meta.get("source_ref", csv_path.as_posix())),
                df=df,
                warnings=list(meta.get("warnings") or []),
            )
        return loaded
