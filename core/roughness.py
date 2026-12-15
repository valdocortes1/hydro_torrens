# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Motor de Rugosidad Hidráulica Espacial (Manning n, Strickler Ks, Nikuradse ks)
 Archivo: core/roughness.py
 Autor: Edison Osvaldo Olaya Cortes (HydroTorrens — PyQGIS 4 / Qt6)

 Asigna coeficientes de rugosidad hidráulica 2D (flujo superficial / llanura
 de inundación) homologados a la leyenda CORINE Land Cover Colombia (Nivel 1–3)
 y coberturas híbridas ESA WorldCover 10 m + OpenStreetMap, con soporte para:
   - Valores sugeridos con rango bibliográfico [n_min, n_tipico, n_max]
     (Chow, 1959; USACE HEC-RAS 2D User's Manual; Manual Iber v3;
      Kalyanapu et al., 2009).
   - Sobrescritura interactiva por el usuario desde la tabla del Paso 3
     (persistida en estudio.json).
   - Conversión física exacta a Strickler Ks = 1/n [m^(1/3)/s] (TELEMAC-2D) y
     altura equivalente de rugosidad de Nikuradse ks = (26·n)^6 [m]
     (relación de Manning–Strickler para flujo turbulento rugoso).
   - Exportación directa de shapefile vectorial 'rugosidad_manning.shp' listo
     para HEC-RAS 2D (RAS Mapper), Iber, TELEMAC-2D y Delft3D, más tablas
     auxiliares 'iber_usos_manning.txt' y 'hecras_manning_table.csv'.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import csv
import logging
import os
from pathlib import Path
from typing import Callable, Optional

from osgeo import ogr, osr

from .clc_colors import get_clc_name, normalize_clc_code

_LOGGER = logging.getLogger(__name__)

# Límites físicos válidos para edición interactiva de Manning n en flujo 2D
MANNING_N_MIN_BOUND = 0.010
MANNING_N_MAX_BOUND = 0.500

# Tabla homologada CORINE Land Cover Colombia (Nivel 1–3) -> Manning n 2D
# Clave: código CLC normalizado -> (n_tipico, n_min, n_max, referencia_corta)
# Nota física: corresponde a rugosidad 2D de llanura/superficie (HEC-RAS 2D /
# Iber / TELEMAC), NO a n_sheet de escorrentía en lámina ultra-somera (Engman 1986).
CLC_MANNING_2D_TABLE: dict[str, tuple[float, float, float, str]] = {
    # 1. Territorios artificializados
    "1": (0.090, 0.040, 0.140, "HEC-RAS 2D / Chow (1959)"),
    "1.1": (0.100, 0.060, 0.150, "HEC-RAS 2D / Kalyanapu et al. (2009)"),
    "1.1.1": (0.120, 0.080, 0.150, "HEC-RAS 2D / Kalyanapu et al. (2009)"),
    "1.1.2": (0.080, 0.050, 0.120, "HEC-RAS 2D / Iber v3"),
    "1.2": (0.045, 0.016, 0.120, "HEC-RAS 2D / Chow (1959)"),
    "1.2.1": (0.100, 0.060, 0.150, "HEC-RAS 2D / Kalyanapu et al. (2009)"),
    "1.2.2": (0.016, 0.013, 0.022, "Chow (1959) / Iber v3"),
    "1.2.3": (0.030, 0.020, 0.050, "Chow (1959) / HEC-RAS 2D"),
    "1.2.4": (0.020, 0.015, 0.030, "Chow (1959) / Iber v3"),
    "1.2.5": (0.020, 0.014, 0.030, "Chow (1959)"),
    "1.3": (0.038, 0.025, 0.055, "Chow (1959) / HEC-RAS 2D"),
    "1.3.1": (0.035, 0.025, 0.050, "Chow (1959) / HEC-RAS 2D"),
    "1.3.2": (0.045, 0.030, 0.065, "HEC-RAS 2D / Iber v3"),
    "1.4": (0.038, 0.025, 0.055, "Chow (1959) / HEC-RAS 2D"),
    "1.4.1": (0.040, 0.030, 0.055, "Chow (1959) / HEC-RAS 2D"),
    "1.4.2": (0.035, 0.025, 0.050, "HEC-RAS 2D / Iber v3"),
    # 2. Territorios agrícolas
    "2": (0.048, 0.030, 0.075, "Chow (1959) / HEC-RAS 2D"),
    "2.1": (0.045, 0.035, 0.060, "Chow (1959) / HEC-RAS 2D"),
    "2.2": (0.060, 0.045, 0.085, "Chow (1959) / Iber v3"),
    "2.3": (0.042, 0.028, 0.065, "Chow (1959) / HEC-RAS 2D"),
    "2.3.1": (0.035, 0.025, 0.050, "Chow (1959) / HEC-RAS 2D / Iber v3"),
    "2.3.2": (0.055, 0.040, 0.075, "Chow (1959) / HEC-RAS 2D"),
    "2.3.3": (0.065, 0.045, 0.090, "Chow (1959) / Iber v3"),
    "2.4": (0.055, 0.040, 0.080, "HEC-RAS 2D / Kalyanapu et al. (2009)"),
    # 3. Bosques y áreas seminaturales
    "3": (0.090, 0.050, 0.140, "Chow (1959) / HEC-RAS 2D"),
    "3.1": (0.110, 0.080, 0.150, "Chow (1959) / HEC-RAS 2D"),
    "3.1.1": (0.120, 0.100, 0.160, "Chow (1959) / HEC-RAS 2D / Iber v3"),
    "3.1.2": (0.100, 0.075, 0.130, "Chow (1959) / HEC-RAS 2D"),
    "3.1.3": (0.095, 0.070, 0.125, "HEC-RAS 2D / Iber v3"),
    "3.1.4": (0.110, 0.080, 0.150, "Chow (1959) / HEC-RAS 2D"),
    "3.1.5": (0.100, 0.075, 0.130, "Chow (1959) / HEC-RAS 2D"),
    "3.2": (0.072, 0.045, 0.105, "Chow (1959) / HEC-RAS 2D"),
    "3.2.1": (0.050, 0.035, 0.070, "Chow (1959) / HEC-RAS 2D"),
    "3.2.2": (0.080, 0.060, 0.110, "Chow (1959) / HEC-RAS 2D / Iber v3"),
    "3.2.3": (0.085, 0.065, 0.115, "Chow (1959) / Iber v3"),
    "3.3": (0.030, 0.020, 0.045, "Chow (1959) / HEC-RAS 2D"),
    "3.3.1": (0.025, 0.020, 0.035, "Chow (1959)"),
    "3.3.2": (0.035, 0.025, 0.050, "Chow (1959) / Iber v3"),
    "3.3.3": (0.030, 0.022, 0.042, "Chow (1959) / HEC-RAS 2D"),
    "3.3.4": (0.032, 0.025, 0.045, "HEC-RAS 2D"),
    "3.3.5": (0.020, 0.015, 0.030, "Chow (1959)"),
    # 4. Áreas húmedas
    "4": (0.070, 0.045, 0.100, "Chow (1959) / HEC-RAS 2D"),
    "4.1": (0.070, 0.050, 0.100, "Chow (1959) / HEC-RAS 2D"),
    "4.2": (0.065, 0.045, 0.095, "HEC-RAS 2D"),
    # 5. Superficies de agua
    "5": (0.032, 0.022, 0.045, "Chow (1959) / HEC-RAS 2D"),
    "5.1": (0.032, 0.022, 0.045, "Chow (1959) / HEC-RAS 2D"),
    "5.1.1": (0.035, 0.025, 0.050, "Chow (1959) / HEC-RAS 2D / Iber v3"),
    "5.1.2": (0.028, 0.020, 0.040, "Chow (1959) / Iber v3"),
    "5.1.3": (0.028, 0.020, 0.040, "Chow (1959) / Iber v3"),
    "5.1.4": (0.028, 0.020, 0.040, "Chow (1959) / Iber v3"),
    "5.2": (0.025, 0.020, 0.035, "Chow (1959)"),
}

DEFAULT_ROUGHNESS_FALLBACK: tuple[float, float, float, str] = (
    0.050,
    0.035,
    0.080,
    "Valor genérico Chow (1959)",
)


def clamp_manning_n(val: float) -> float:
    """Restringe el coeficiente n de Manning al intervalo físico [0.010, 0.500]."""
    v = float(val)
    if v < MANNING_N_MIN_BOUND:
        return MANNING_N_MIN_BOUND
    if v > MANNING_N_MAX_BOUND:
        return MANNING_N_MAX_BOUND
    return round(v, 4)


def manning_to_strickler(n: float) -> float:
    """Convierte n de Manning [s/m^(1/3)] a coeficiente de Strickler Ks = 1/n [m^(1/3)/s]."""
    nv = max(MANNING_N_MIN_BOUND, float(n))
    return round(1.0 / nv, 2)


def manning_to_nikuradse(n: float) -> float:
    """
    Estima la altura equivalente de rugosidad de Nikuradse ks [m] mediante
    la relación de Manning–Strickler (Ks = 26 / ks^(1/6) => ks = (26·n)^6).
    Físicamente representa rugosidad granular en lechos/canales (n <= 0.050)
    y longitud de arrastre hidrodinámico equivalente en vegetación densa.
    """
    nv = max(MANNING_N_MIN_BOUND, float(n))
    return round((26.0 * nv) ** 6, 4)


def lookup_manning_for_clc(clc_code: str) -> dict:
    """
    Busca la rugosidad de Manning 2D sugerida para un código CLC Colombia
    (con respaldo jerárquico Nivel 6 -> Nivel 3 -> Nivel 2 -> Nivel 1).
    """
    norm = normalize_clc_code(clc_code)
    if norm:
        parts = norm.split(".")
        for k in range(len(parts), 0, -1):
            prefix = ".".join(parts[:k])
            if prefix in CLC_MANNING_2D_TABLE:
                n_typ, n_lo, n_hi, ref = CLC_MANNING_2D_TABLE[prefix]
                return {
                    "clc_matched": prefix,
                    "n_suggested": n_typ,
                    "n_min": n_lo,
                    "n_max": n_hi,
                    "reference": ref,
                }
    n_typ, n_lo, n_hi, ref = DEFAULT_ROUGHNESS_FALLBACK
    return {
        "clc_matched": norm or "",
        "n_suggested": n_typ,
        "n_min": n_lo,
        "n_max": n_hi,
        "reference": ref,
    }


def _resolve_writable_shp_path(target_path: str | Path) -> Path:
    """
    Si el shapefile destino existe e intenta sobrescribirse pero está bloqueado
    (WinError 32 por QGIS abierto), genera un nombre versionado (_v2, _v3...).
    """
    base = Path(target_path)
    base.parent.mkdir(parents=True, exist_ok=True)
    driver = ogr.GetDriverByName("ESRI Shapefile")
    if not base.exists():
        return base

    # Intentar borrar limpio todos los sidecars (.shp, .dbf, .shx, .prj, .cpg)
    try:
        if driver is not None and driver.DeleteDataSource(str(base)) == 0:
            return base
    except (OSError, RuntimeError) as exc:
        _LOGGER.debug("No se pudo reemplazar shapefile existente %s: %s", base.name, exc)

    # Fallback versionado seguro si sigue bloqueado por handle abierto
    stem = base.stem
    for ver in range(2, 50):
        cand = base.with_name(f"{stem}_v{ver}{base.suffix}")
        if not cand.exists():
            return cand
        try:
            if driver is not None and driver.DeleteDataSource(str(cand)) == 0:
                return cand
        except (OSError, RuntimeError) as exc:
            _LOGGER.debug("Versión %s bloqueada, intentando siguiente: %s", cand.name, exc)
    return base


class HydraulicRoughnessEngine:
    """Motor de rugosidad hidráulica espacial basado en cobertura CLC / WorldCover + OSM."""

    @staticmethod
    def compute_roughness_summary(
        stats: list[dict],
        custom_overrides: Optional[dict[str, float]] = None,
    ) -> dict:
        """
        Calcula la tabla de rugosidad (Manning n, Strickler Ks y Nikuradse ks)
        por clase de cobertura y los estadísticos ponderados por área de la cuenca.

        :param stats: lista de coberturas del Paso 3 ([{code, name, area_km2, percent}, ...]).
        :param custom_overrides: diccionario opcional {codigo_clc: manning_n_usuario}.
        :return: diccionario serializable para GUI, study_state y reporte HTML.
        """
        overrides_norm: dict[str, float] = {}
        for k, v in (custom_overrides or {}).items():
            try:
                nv = clamp_manning_n(float(v))
            except (TypeError, ValueError):
                continue
            raw_k = str(k or "").strip()
            norm_k = normalize_clc_code(raw_k)
            if raw_k:
                overrides_norm[raw_k] = nv
            if norm_k:
                overrides_norm[norm_k] = nv

        total_area = sum(float(s.get("area_km2", 0.0) or 0.0) for s in (stats or []))
        if total_area <= 0.0:
            return {
                "enabled": False,
                "method": "Manning 2D por Cobertura (Chow, 1959 / HEC-RAS 2D / Iber v3)",
                "weighted_n": None,
                "weighted_ks": None,
                "weighted_nikuradse_m": None,
                "n_min_basin": None,
                "n_max_basin": None,
                "customized_count": 0,
                "custom_overrides": {},
                "by_clc_code": {},
                "rows": [],
            }

        rows: list[dict] = []
        by_clc_code: dict[str, dict] = {}
        active_overrides: dict[str, float] = {}
        w_n_acc = 0.0
        n_min_basin = 999.0
        n_max_basin = 0.0
        customized_count = 0

        for item in stats:
            code_raw = str(item.get("code", "") or "").strip()
            code_norm = normalize_clc_code(code_raw) or code_raw
            name = str(item.get("name") or get_clc_name(code_norm) or code_raw).strip()
            area_km2 = float(item.get("area_km2", 0.0) or 0.0)
            pct = float(item.get("percent", (area_km2 / total_area * 100.0)) or 0.0)

            ref_info = lookup_manning_for_clc(code_norm)
            n_sug = float(ref_info["n_suggested"])
            n_lo = float(ref_info["n_min"])
            n_hi = float(ref_info["n_max"])
            ref_txt = str(ref_info["reference"])

            override_val = overrides_norm.get(code_raw)
            if override_val is None and code_norm:
                override_val = overrides_norm.get(code_norm)

            if override_val is not None and abs(override_val - n_sug) > 1e-6:
                n_val = clamp_manning_n(override_val)
                origin = "Usuario"
                customized_count += 1
                active_overrides[code_raw or code_norm] = n_val
            else:
                n_val = n_sug
                origin = "Sugerido"

            ks_val = manning_to_strickler(n_val)
            nik_val = manning_to_nikuradse(n_val)

            w_n_acc += (area_km2 / total_area) * n_val
            if area_km2 > 0.0:
                n_min_basin = min(n_min_basin, n_val)
                n_max_basin = max(n_max_basin, n_val)

            row_entry = {
                "code": code_raw or code_norm,
                "code_norm": code_norm,
                "name": name,
                "area_km2": round(area_km2, 6),
                "percent": round(pct, 4),
                "manning_n": round(n_val, 4),
                "n_suggested": round(n_sug, 4),
                "n_min": round(n_lo, 4),
                "n_max": round(n_hi, 4),
                "strickler_ks": ks_val,
                "nikuradse_ks_m": nik_val,
                "origin": origin,
                "reference": ref_txt,
            }
            rows.append(row_entry)
            by_clc_code[row_entry["code"]] = row_entry
            if code_norm and code_norm not in by_clc_code:
                by_clc_code[code_norm] = row_entry

        weighted_n = round(w_n_acc, 4)
        weighted_ks = manning_to_strickler(weighted_n)
        weighted_nik = manning_to_nikuradse(weighted_n)

        return {
            "enabled": True,
            "method": "Manning 2D por Cobertura (Chow, 1959 / HEC-RAS 2D / Iber v3)",
            "weighted_n": weighted_n,
            "weighted_ks": weighted_ks,
            "weighted_nikuradse_m": weighted_nik,
            "n_min_basin": round(n_min_basin, 4) if n_min_basin < 999.0 else weighted_n,
            "n_max_basin": round(n_max_basin, 4) if n_max_basin > 0.0 else weighted_n,
            "customized_count": customized_count,
            "custom_overrides": active_overrides,
            "by_clc_code": by_clc_code,
            "rows": rows,
        }

    @staticmethod
    def export_roughness_shapefile(
        land_cover_shp_path: str | Path,
        output_shp_path: str | Path,
        roughness_summary: dict,
        log_callback: Optional[Callable[[str], None]] = None,
    ) -> str:
        """
        Genera el shapefile vectorial 'rugosidad_manning.shp' heredando las
        geometrías de la capa de cobertura del Paso 3 y escribiendo los campos
        listos para HEC-RAS 2D (RAS Mapper), Iber, TELEMAC-2D y Delft3D.
        """
        log = log_callback or (lambda _m: None)
        src_path = Path(land_cover_shp_path)
        if not src_path.is_file():
            raise FileNotFoundError(
                f"No se encontró la capa de cobertura base para rugosidad: {src_path.as_posix()}"
            )

        src_ds = ogr.Open(str(src_path), 0)
        if src_ds is None:
            raise RuntimeError(f"No se pudo abrir la capa de cobertura: {src_path.as_posix()}")

        out_path = _resolve_writable_shp_path(output_shp_path)
        drv = ogr.GetDriverByName("ESRI Shapefile")
        if drv is None:
            src_ds = None
            raise RuntimeError("Driver OGR 'ESRI Shapefile' no disponible.")

        by_code = (roughness_summary or {}).get("by_clc_code") or {}
        out_ds = None
        try:
            src_lyr = src_ds.GetLayer(0)
            src_srs = src_lyr.GetSpatialRef()
            out_srs = src_srs.Clone() if src_srs is not None else osr.SpatialReference()

            out_ds = drv.CreateDataSource(str(out_path))
            if out_ds is None:
                raise RuntimeError(f"No se pudo crear shapefile de rugosidad: {out_path.as_posix()}")

            out_lyr = out_ds.CreateLayer(
                out_path.stem, out_srs, ogr.wkbMultiPolygon, options=["ENCODING=UTF-8"]
            )
            fields_spec = [
                ("CLC_COD", ogr.OFTString, 16, 0),
                ("COBERTURA", ogr.OFTString, 120, 0),
                ("MANNING_N", ogr.OFTReal, 10, 4),
                ("STRICK_KS", ogr.OFTReal, 10, 2),
                ("NIKUR_KS", ogr.OFTReal, 12, 4),
                ("N_SUGERIDO", ogr.OFTReal, 10, 4),
                ("N_MIN", ogr.OFTReal, 10, 4),
                ("N_MAX", ogr.OFTReal, 10, 4),
                ("ORIGEN_N", ogr.OFTString, 16, 0),
                ("REF_N", ogr.OFTString, 60, 0),
                ("AREA_KM2", ogr.OFTReal, 14, 6),
                ("PCT_CUENCA", ogr.OFTReal, 10, 2),
            ]
            for fname, ftype, width, prec in fields_spec:
                fdef = ogr.FieldDefn(fname, ftype)
                if width > 0:
                    fdef.SetWidth(width)
                if prec > 0:
                    fdef.SetPrecision(prec)
                out_lyr.CreateField(fdef)

            src_defn = src_lyr.GetLayerDefn()
            src_fields = [src_defn.GetFieldDefn(i).GetName() for i in range(src_defn.GetFieldCount())]
            src_fields_up = {f.upper(): f for f in src_fields}

            def _pick_field(feat: ogr.Feature, candidates: tuple[str, ...]) -> str:
                for cand in candidates:
                    real_name = src_fields_up.get(cand.upper())
                    if real_name:
                        val = feat.GetField(real_name)
                        if val is not None and str(val).strip():
                            return str(val).strip()
                return ""

            # Área total desde geometrías para PCT_CUENCA consistente
            total_area_m2 = 0.0
            feat_cache: list[tuple[ogr.Geometry, str, str, float]] = []
            for feat in src_lyr:
                geom = feat.GetGeometryRef()
                if geom is None or geom.IsEmpty():
                    continue
                g_clone = geom.Clone()
                g_clone.FlattenTo2D()
                code_raw = _pick_field(feat, ("COD_CLC", "CLC_COD", "CODIGO", "NIVEL_3", "CODE"))
                name_raw = _pick_field(feat, ("NOMBRE", "CATEGORIA", "COBERTURA", "LEYENDA", "NAME"))
                a_m2 = float(g_clone.GetArea())
                total_area_m2 += a_m2
                feat_cache.append((g_clone, code_raw, name_raw, a_m2))

            out_defn = out_lyr.GetLayerDefn()
            written = 0
            for g_clone, code_raw, name_raw, a_m2 in feat_cache:
                code_norm = normalize_clc_code(code_raw) or code_raw
                entry = by_code.get(code_raw) or by_code.get(code_norm)
                if entry is None:
                    ref_info = lookup_manning_for_clc(code_norm)
                    n_val = float(ref_info["n_suggested"])
                    entry = {
                        "code": code_raw or code_norm,
                        "name": name_raw or get_clc_name(code_norm) or code_raw,
                        "manning_n": n_val,
                        "n_suggested": n_val,
                        "n_min": float(ref_info["n_min"]),
                        "n_max": float(ref_info["n_max"]),
                        "strickler_ks": manning_to_strickler(n_val),
                        "nikuradse_ks_m": manning_to_nikuradse(n_val),
                        "origin": "Sugerido",
                        "reference": str(ref_info["reference"]),
                    }

                geom_type = ogr.GT_Flatten(g_clone.GetGeometryType())
                if geom_type == ogr.wkbPolygon:
                    mp = ogr.Geometry(ogr.wkbMultiPolygon)
                    mp.AddGeometry(g_clone)
                    g_out = mp
                else:
                    g_out = g_clone

                out_feat = ogr.Feature(out_defn)
                out_feat.SetGeometry(g_out)
                out_feat.SetField("CLC_COD", str(entry["code"])[:16])
                out_feat.SetField("COBERTURA", str(name_raw or entry["name"])[:120])
                out_feat.SetField("MANNING_N", float(entry["manning_n"]))
                out_feat.SetField("STRICK_KS", float(entry["strickler_ks"]))
                out_feat.SetField("NIKUR_KS", float(entry["nikuradse_ks_m"]))
                out_feat.SetField("N_SUGERIDO", float(entry["n_suggested"]))
                out_feat.SetField("N_MIN", float(entry["n_min"]))
                out_feat.SetField("N_MAX", float(entry["n_max"]))
                out_feat.SetField("ORIGEN_N", str(entry["origin"])[:16])
                out_feat.SetField("REF_N", str(entry["reference"])[:60])
                out_feat.SetField("AREA_KM2", round(a_m2 / 1_000_000.0, 6))
                pct_val = (a_m2 / total_area_m2 * 100.0) if total_area_m2 > 0.0 else 0.0
                out_feat.SetField("PCT_CUENCA", round(pct_val, 2))
                out_lyr.CreateFeature(out_feat)
                out_feat = None
                written += 1

            log(
                f"Shapefile de rugosidad hidráulica generado ({written} polígonos, "
                f"n ponderado = {float(roughness_summary.get('weighted_n') or 0.0):.3f}): "
                f"{out_path.name}"
            )
        finally:
            out_ds = None
            src_ds = None

        return out_path.as_posix()

    @staticmethod
    def export_auxiliary_tables(
        roughness_summary: dict,
        output_dir: str | Path,
    ) -> dict[str, str]:
        """
        Exporta tablas auxiliares listas para importación directa en Iber
        (iber_usos_manning.txt) y HEC-RAS RAS Mapper (hecras_manning_table.csv).
        """
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        rows = (roughness_summary or {}).get("rows") or []

        # 1. Tabla Iber (delimitada por tabulación: Uso_CLC, Manning_n)
        iber_path = out_dir / "iber_usos_manning.txt"
        lines = [
            "# Tabla de Usos del Suelo y Rugosidad de Manning (Iber / TELEMAC-2D)",
            "# Generado por HydroTorrens — Unidades SI (n [s/m^(1/3)], Ks [m^(1/3)/s])",
            "CLC_COD\tCOBERTURA\tMANNING_N\tSTRICKLER_KS\tORIGEN",
        ]
        for r in rows:
            lines.append(
                f"{r['code']}\t{r['name']}\t{float(r['manning_n']):.4f}\t"
                f"{float(r['strickler_ks']):.2f}\t{r['origin']}"
            )
        iber_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        # 2. Tabla CSV HEC-RAS RAS Mapper (Land Cover / Manning's n)
        hecras_path = out_dir / "hecras_manning_table.csv"
        with open(hecras_path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow([
                "LandCover_Code",
                "LandCover_Name",
                "Manning_n",
                "Manning_n_Suggested",
                "Manning_n_Min",
                "Manning_n_Max",
                "Strickler_Ks",
                "Nikuradse_ks_m",
                "Area_km2",
                "Percent_Basin",
                "Origin",
                "Reference",
            ])
            for r in rows:
                writer.writerow([
                    r["code"],
                    r["name"],
                    f"{float(r['manning_n']):.4f}",
                    f"{float(r['n_suggested']):.4f}",
                    f"{float(r['n_min']):.4f}",
                    f"{float(r['n_max']):.4f}",
                    f"{float(r['strickler_ks']):.2f}",
                    f"{float(r['nikuradse_ks_m']):.4f}",
                    f"{float(r['area_km2']):.4f}",
                    f"{float(r['percent']):.2f}",
                    r["origin"],
                    r["reference"],
                ])

        return {
            "iber_txt": os.path.normpath(str(iber_path)).replace("\\", "/"),
            "hecras_csv": os.path.normpath(str(hecras_path)).replace("\\", "/"),
        }
