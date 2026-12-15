# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Coeficiente de Escorrentía C (Suárez, 2001) — Cruce Espacial CLC × Pendiente
 Archivo: core/runoff_coefficient.py

 Implementa el cuadro de coeficientes de escorrentía C en función de la
 cobertura superficial, la pendiente del terreno (0–7 % y > 7 %) y el periodo
 de retorno Tr (años) según:
   Suárez, J. (2001). Control de erosión en zonas tropicales. Bucaramanga:
   Instituto de Investigaciones sobre Erosión y Deslizamientos e Ingeniería
   de Suelos Ltda. (basado en Chow, Maidment & Mays, 1988, Tabla 15.1.1).

 Aspectos técnicos destacados:
   - Corrección documentada de errata tipográfica en 'Bosque · Más del 7 % ·
     Tr = 25 años': 0.45 (Chow et al., 1988) en lugar de 0.40, garantizando
     monotonicidad física C(T1) <= C(T2).
   - Interpolación monótona en escala semilogarítmica ln(Tr) desde los 7
     periodos tabulados (2, 5, 10, 25, 50, 100, 500 años) hacia los 10
     periodos de retorno de HydroTorrens (2, 5, 10, 15, 20, 25, 50, 100,
     200, 500 años) o cualquier Tr en [2, 500].
   - Cruce espacial real entre los polígonos de Cobertura CLC (Paso 4) y el
     ráster de pendientes de la cuenca en % (Paso 2), generando la capa
     vectorial 'coeficiente_escorrentia_c.shp' con C_TR2..C_TR500.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

from collections import defaultdict
import math
import os
from typing import Optional

import numpy as np
from osgeo import gdal, ogr, osr

from .clc_colors import normalize_clc_code
from .frequency_analysis import RETURN_PERIODS


# Periodos tabulados originalmente en Suárez (2001) / Chow et al. (1988)
SUAREZ_BASE_TRS: tuple[int, ...] = (2, 5, 10, 25, 50, 100, 500)

# Etiquetas legibles de las 7 categorías superficiales de Suárez (2001)
SUAREZ_CATEGORY_LABELS: dict[str, str] = {
    "mezcla_asfaltica": "Mezcla asfáltica",
    "concretos_techos": "Concretos y techos",
    "pastos_lt50": "Pastos y parques (<50 % cobertura)",
    "pastos_50_75": "Pastos y parques (50–75 % cobertura)",
    "pastos_gt75": "Pastos y parques (>75 % cobertura)",
    "tierra_cultivada": "Tierra cultivada",
    "bosque": "Bosque",
}

SLOPE_CLASS_LOW = "0-7%"
SLOPE_CLASS_HIGH = ">7%"
SLOPE_CLASS_NA = "No aplica"

# Tabla oficial Suárez (2001) [corrigiendo errata Bosque >7% Tr=25: 0.40 -> 0.45, Chow et al. 1988]
# Clave: (categoria_suarez, clase_pendiente) -> dict[Tr_int, C_float]
SUAREZ_2001_TABLE: dict[tuple[str, str], dict[int, float]] = {
    ("mezcla_asfaltica", SLOPE_CLASS_NA): {
        2: 0.73, 5: 0.77, 10: 0.81, 25: 0.86, 50: 0.90, 100: 0.95, 500: 1.00,
    },
    ("concretos_techos", SLOPE_CLASS_NA): {
        2: 0.75, 5: 0.80, 10: 0.83, 25: 0.88, 50: 0.92, 100: 0.97, 500: 1.00,
    },
    ("pastos_lt50", SLOPE_CLASS_LOW): {
        2: 0.37, 5: 0.40, 10: 0.43, 25: 0.46, 50: 0.49, 100: 0.53, 500: 0.61,
    },
    ("pastos_lt50", SLOPE_CLASS_HIGH): {
        2: 0.40, 5: 0.43, 10: 0.45, 25: 0.49, 50: 0.52, 100: 0.55, 500: 0.62,
    },
    ("pastos_50_75", SLOPE_CLASS_LOW): {
        2: 0.33, 5: 0.36, 10: 0.38, 25: 0.42, 50: 0.45, 100: 0.49, 500: 0.58,
    },
    ("pastos_50_75", SLOPE_CLASS_HIGH): {
        2: 0.37, 5: 0.40, 10: 0.42, 25: 0.46, 50: 0.49, 100: 0.53, 500: 0.60,
    },
    ("pastos_gt75", SLOPE_CLASS_LOW): {
        2: 0.29, 5: 0.32, 10: 0.35, 25: 0.39, 50: 0.42, 100: 0.46, 500: 0.56,
    },
    ("pastos_gt75", SLOPE_CLASS_HIGH): {
        2: 0.34, 5: 0.37, 10: 0.40, 25: 0.44, 50: 0.47, 100: 0.51, 500: 0.58,
    },
    ("tierra_cultivada", SLOPE_CLASS_LOW): {
        2: 0.35, 5: 0.38, 10: 0.41, 25: 0.44, 50: 0.48, 100: 0.51, 500: 0.60,
    },
    ("tierra_cultivada", SLOPE_CLASS_HIGH): {
        2: 0.39, 5: 0.42, 10: 0.44, 25: 0.48, 50: 0.51, 100: 0.54, 500: 0.61,
    },
    ("bosque", SLOPE_CLASS_LOW): {
        2: 0.31, 5: 0.34, 10: 0.36, 25: 0.40, 50: 0.43, 100: 0.47, 500: 0.56,
    },
    ("bosque", SLOPE_CLASS_HIGH): {
        2: 0.35, 5: 0.39, 10: 0.41, 25: 0.45, 50: 0.48, 100: 0.52, 500: 0.58,
    },
}

# Homologación CORINE Land Cover Colombia (Nivel 1, 2 y 3) -> Categoría Suárez (2001)
CLC_TO_SUAREZ: dict[str, str] = {
    # 1. Territorios artificializados
    "1": "concretos_techos",
    "1.1": "concretos_techos",
    "1.1.1": "concretos_techos",
    "1.1.2": "concretos_techos",
    "1.2": "mezcla_asfaltica",
    "1.2.1": "concretos_techos",
    "1.2.2": "mezcla_asfaltica",   # Red vial, ferroviaria y terrenos asociados
    "1.2.3": "concretos_techos",
    "1.2.4": "mezcla_asfaltica",
    "1.2.5": "concretos_techos",
    "1.3": "pastos_lt50",          # Zonas de extracción minera / escombreras (suelo expuesto)
    "1.3.1": "pastos_lt50",
    "1.3.2": "pastos_lt50",
    "1.4": "pastos_gt75",          # Zonas verdes artificializadas / parques urbanos
    "1.4.1": "pastos_gt75",
    "1.4.2": "pastos_50_75",
    # 2. Territorios agrícolas
    "2": "tierra_cultivada",
    "2.1": "tierra_cultivada",
    "2.2": "tierra_cultivada",
    "2.3": "pastos_gt75",
    "2.3.1": "pastos_gt75",        # Pastos limpios
    "2.3.2": "pastos_gt75",        # Pastos arbolados
    "2.3.3": "pastos_50_75",       # Pastos enmalezados
    "2.4": "pastos_50_75",         # Áreas agrícolas heterogéneas / mosaicos
    # 3. Bosques y áreas seminaturales
    "3": "bosque",
    "3.1": "bosque",
    "3.2": "bosque",
    "3.2.1": "pastos_gt75",        # Herbazal / páramo denso
    "3.2.2": "bosque",             # Arbustal
    "3.2.3": "bosque",             # Vegetación secundaria
    "3.3": "pastos_lt50",          # Áreas abiertas sin o con poca vegetación
    "3.3.1": "pastos_lt50",
    "3.3.2": "pastos_lt50",
    "3.3.3": "pastos_lt50",
    "3.3.4": "pastos_lt50",
    "3.3.5": "concretos_techos",   # Glaciares / nieve (impermeable)
    # 4. Áreas húmedas y 5. Superficies de agua
    "4": "pastos_lt50",
    "4.1": "pastos_lt50",
    "4.2": "pastos_lt50",
    "5": "concretos_techos",       # Superficies de agua (escorrentía directa ~impermeable)
    "5.1": "concretos_techos",
    "5.2": "concretos_techos",
}


def map_clc_to_suarez_category(clc_code: str) -> str:
    """Asocia un código CORINE Land Cover Colombia (Nivel 1–3) a su categoría Suárez (2001)."""
    norm = normalize_clc_code(clc_code)
    if not norm:
        return "pastos_50_75"
    parts = norm.split(".")
    for n in range(len(parts), 0, -1):
        prefix = ".".join(parts[:n])
        if prefix in CLC_TO_SUAREZ:
            return CLC_TO_SUAREZ[prefix]
    return "pastos_50_75"


def is_slope_dependent(category: str) -> bool:
    """Indica si la categoría de Suárez (2001) depende de la pendiente (0–7 % vs > 7 %)."""
    return category not in ("mezcla_asfaltica", "concretos_techos")


def interpolate_suarez_c(
    category: str,
    slope_class: str,
    return_period: float,
) -> float:
    """
    Obtiene el coeficiente de escorrentía C de Suárez (2001) para una categoría,
    clase de pendiente ('0-7%', '>7%' o 'No aplica') y periodo de retorno Tr.

    Para los 7 periodos base (2, 5, 10, 25, 50, 100, 500 años) retorna el valor
    tabulado exacto; para periodos intermedios (ej. 15, 20, 200 años) aplica
    interpolación lineal en escala semilogarítmica ln(Tr), preservando
    monotonicidad estricta y acotando a [0.05, 1.00].
    """
    cat = category if category in SUAREZ_CATEGORY_LABELS else "pastos_50_75"
    if not is_slope_dependent(cat):
        s_key = SLOPE_CLASS_NA
    else:
        s_key = SLOPE_CLASS_HIGH if slope_class == SLOPE_CLASS_HIGH else SLOPE_CLASS_LOW

    row = SUAREZ_2001_TABLE[(cat, s_key)]
    tr = max(2.0, min(500.0, float(return_period)))

    # Retorno exacto si coincide con un periodo tabulado
    tr_int = int(round(tr))
    if abs(tr - tr_int) < 1e-6 and tr_int in row:
        return round(float(row[tr_int]), 4)

    # Interpolación lineal en ln(Tr) entre los dos periodos vecinos
    xs = [math.log(float(t)) for t in SUAREZ_BASE_TRS]
    ys = [float(row[t]) for t in SUAREZ_BASE_TRS]
    val = float(np.interp(math.log(tr), xs, ys))
    return round(max(0.05, min(1.0, val)), 4)


def suarez_c_series(
    category: str,
    slope_class: str,
    return_periods: tuple[int, ...] = RETURN_PERIODS,
) -> dict[str, float]:
    """Retorna diccionario {'2': C2, '5': C5, ..., '500': C500} para una fila Suárez."""
    return {
        str(int(tr)): interpolate_suarez_c(category, slope_class, float(tr))
        for tr in return_periods
    }


def _extract_polygons(geom) -> list:
    if geom is None or geom.IsEmpty():
        return []
    gtype = ogr.GT_Flatten(geom.GetGeometryType())
    if gtype == ogr.wkbPolygon:
        return [geom.Clone()] if geom.GetArea() > 1e-3 else []
    if gtype in (ogr.wkbMultiPolygon, ogr.wkbGeometryCollection):
        out = []
        for i in range(geom.GetGeometryCount()):
            out.extend(_extract_polygons(geom.GetGeometryRef(i)))
        return out
    return []


def _union_geoms(geoms: list):
    """Unión rápida O(N log N) mediante GEOS UnionCascaded (evita cuelgues O(N²))."""
    mp = ogr.Geometry(ogr.wkbMultiPolygon)
    count = 0
    for g in geoms:
        if g is None or g.IsEmpty():
            continue
        gg = g if g.IsValid() else g.Buffer(0)
        if gg is None or gg.IsEmpty():
            continue
        gtype = ogr.GT_Flatten(gg.GetGeometryType())
        if gtype == ogr.wkbPolygon:
            mp.AddGeometry(gg)
            count += 1
        elif gtype in (ogr.wkbMultiPolygon, ogr.wkbGeometryCollection):
            for i in range(gg.GetGeometryCount()):
                sub = gg.GetGeometryRef(i)
                if sub is not None and not sub.IsEmpty() and ogr.GT_Flatten(sub.GetGeometryType()) == ogr.wkbPolygon:
                    mp.AddGeometry(sub)
                    count += 1
    if count == 0:
        return None
    if count == 1:
        return mp.GetGeometryRef(0).Clone()
    u = mp.UnionCascaded()
    if u is None or u.IsEmpty():
        return None
    return u if u.IsValid() else u.Buffer(0)


def _envelopes_overlap(e1: tuple, e2: tuple) -> bool:
    return not (e1[1] < e2[0] or e1[0] > e2[1] or e1[3] < e2[2] or e1[2] > e2[3])


class RunoffCoefficientEngine:
    """
    Cruza espacialmente la capa de Cobertura de la Tierra (CLC Colombia) con
    el mapa de pendientes de la cuenca (%) para asignar los coeficientes de
    escorrentía C(Tr) según Suárez (2001), escribir la capa vectorial
    'coeficiente_escorrentia_c.shp' y calcular el C compuesto ponderado de cuenca.
    """

    @classmethod
    def _build_slope_zone_polygons(
        cls,
        slope_raster_path: str,
        target_srs_wkt: str,
        basin_geom,
    ) -> tuple[list, list, str]:
        """
        Reclasifica el ráster de pendientes (%) recortado estrictamente al
        bounding box de la cuenca (máx. 256 px de lado) en 2 zonas limpias:
          - clase 1: 0–7 % (<= 7.0 %)
          - clase 2: > 7 % (> 7.0 %)
        Aplica SieveFilter para eliminar islas de ruido 6.9%/7.1% y retorna
        (polys_low, polys_high, dominant_slope_class) en < 0.2 s incluso con
        MDEs gigantes de alta resolución.
        """
        ds = gdal.Open(slope_raster_path)
        if ds is None:
            return [], [], SLOPE_CLASS_LOW

        # Determinar ventana exacta de la cuenca (evita leer un MDE completo fuera de la cuenca)
        warp_kwargs = {
            "format": "MEM",
            "resampleAlg": "average",
            "dstNodata": -9999.0,
        }
        if target_srs_wkt:
            warp_kwargs["dstSRS"] = target_srs_wkt

        if basin_geom is not None and not basin_geom.IsEmpty():
            env = basin_geom.GetEnvelope()  # (minX, maxX, minY, maxY)
            span_x = max(env[1] - env[0], 1e-6)
            span_y = max(env[3] - env[2], 1e-6)
            pad = max(span_x, span_y) * 0.03
            bx0, bx1 = env[0] - pad, env[1] + pad
            by0, by1 = env[2] - pad, env[3] + pad
            warp_kwargs["outputBounds"] = (bx0, by0, bx1, by1)

            # Limitar la grilla de zonificación a máx. 256 px de lado (suficiente para 0-7% vs >7%)
            gt_src = ds.GetGeoTransform()
            src_px = max(abs(float(gt_src[1])), abs(float(gt_src[5])), 1e-6)
            est_nx = max(1, int(round((bx1 - bx0) / src_px)))
            est_ny = max(1, int(round((by1 - by0) / src_px)))
            max_side = 256
            if max(est_nx, est_ny) > max_side:
                if est_nx >= est_ny:
                    warp_kwargs["width"] = max_side
                    warp_kwargs["height"] = max(16, int(round(max_side * (by1 - by0) / (bx1 - bx0))))
                else:
                    warp_kwargs["height"] = max_side
                    warp_kwargs["width"] = max(16, int(round(max_side * (bx1 - bx0) / (by1 - by0))))

        w_ds = gdal.Warp("", ds, options=gdal.WarpOptions(**warp_kwargs))
        ds = None
        if w_ds is None:
            return [], [], SLOPE_CLASS_LOW

        band = w_ds.GetRasterBand(1)
        nd = band.GetNoDataValue()
        arr = band.ReadAsArray().astype(float)
        gt = w_ds.GetGeoTransform()
        proj = w_ds.GetProjection() or target_srs_wkt
        w_ds = None

        valid = np.isfinite(arr)
        if nd is not None:
            valid &= arr != float(nd)
        valid &= arr >= 0.0
        n_valid = int(np.count_nonzero(valid))
        if n_valid == 0:
            return [], [], SLOPE_CLASS_LOW

        n_high = int(np.count_nonzero(valid & (arr > 7.0)))
        n_low = n_valid - n_high
        dom_cls = SLOPE_CLASS_HIGH if n_high >= n_low else SLOPE_CLASS_LOW
        dom_code = 2 if dom_cls == SLOPE_CLASS_HIGH else 1

        # Rellenar NoData perimetrales con la clase dominante para partición 100 % sellada
        cls_arr = np.full(arr.shape, dom_code, dtype=np.uint8)
        cls_arr[valid & (arr <= 7.0)] = 1
        cls_arr[valid & (arr > 7.0)] = 2

        mem_rdrv = gdal.GetDriverByName("MEM")
        rds = mem_rdrv.Create("", cls_arr.shape[1], cls_arr.shape[0], 1, gdal.GDT_Byte)
        rds.SetGeoTransform(gt)
        rds.SetProjection(proj)
        rband = rds.GetRasterBand(1)
        rband.WriteArray(cls_arr)

        # Eliminar islas de ruido diminutas (6.9% vs 7.1%) antes de poligonizar
        sieve_thr = max(4, min(20, n_valid // 300))
        if n_valid >= 400 and n_high > sieve_thr and n_low > sieve_thr:
            gdal.SieveFilter(rband, None, rband, sieve_thr, 4)

        srs_out = osr.SpatialReference()
        if proj:
            srs_out.ImportFromWkt(proj)
        srs_out.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

        mem_vdrv = ogr.GetDriverByName("MEM")
        vds = mem_vdrv.CreateDataSource("slope_zones")
        vlyr = vds.CreateLayer("zones", srs=srs_out, geom_type=ogr.wkbPolygon)
        vlyr.CreateField(ogr.FieldDefn("SLOPE_CLS", ogr.OFTInteger))
        gdal.Polygonize(rband, None, vlyr, 0, [], callback=None)
        rds = None

        polys_low: list = []
        polys_high: list = []
        for feat in vlyr:
            cval = int(feat.GetField("SLOPE_CLS") or 0)
            g = feat.GetGeometryRef()
            if g is None or g.IsEmpty():
                continue
            if not g.IsValid():
                g = g.Buffer(0)
            if basin_geom is not None:
                if not _envelopes_overlap(g.GetEnvelope(), basin_geom.GetEnvelope()):
                    continue
                g = g.Intersection(basin_geom)
            polys = _extract_polygons(g)
            if cval == 1:
                polys_low.extend(polys)
            elif cval == 2:
                polys_high.extend(polys)
        vds = None

        return polys_low, polys_high, dom_cls

    @classmethod
    def compute_runoff_coefficients(
        cls,
        *,
        land_cover_shp_path: str,
        output_shp_path: str,
        slope_raster_path: Optional[str] = None,
        basin_shp_path: Optional[str] = None,
        fallback_mean_slope_pct: Optional[float] = None,
        return_periods: tuple[int, ...] = RETURN_PERIODS,
        log_callback=None,
    ) -> dict:
        """
        Calcula la capa espacial de Coeficientes de Escorrentía C(Tr) (Suárez, 2001)
        cruzando Cobertura CLC × Pendiente (0–7 % vs > 7 %) y retorna:
          - shapefile: ruta de 'coeficiente_escorrentia_c.shp'
          - weighted_c_by_tr: {'2': C2, ..., '500': C500}
          - breakdown: lista de subunidades (code, name, suarez_category, suarez_label,
            slope_class, area_km2, percent, c_by_tr)
          - c_by_clc_code: C(Tr) ponderado por código CLC (para tabla de Pestaña 4)
          - slope_distribution_pct: {'0-7%': pct, '>7%': pct}
          - spatial_slope_used: bool
          - return_periods: lista de Tr evaluados
          - interpolated_trs: lista de Tr interpolados en ln(Tr)
        """
        if not os.path.isfile(land_cover_shp_path):
            raise FileNotFoundError(f"No se encontró la capa de cobertura: {land_cover_shp_path}")

        lc_ds = ogr.Open(land_cover_shp_path)
        if lc_ds is None:
            raise RuntimeError(f"No se pudo abrir la capa de cobertura: {land_cover_shp_path}")
        lc_lyr = lc_ds.GetLayer(0)
        lc_srs = lc_lyr.GetSpatialRef()
        lc_srs_wkt = lc_srs.ExportToWkt() if lc_srs else ""

        srs_out = osr.SpatialReference()
        if lc_srs_wkt:
            srs_out.ImportFromWkt(lc_srs_wkt)
        srs_out.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

        # Leer polígono de cuenca (para delimitar las zonas de pendiente)
        basin_geom = None
        if basin_shp_path and os.path.isfile(basin_shp_path):
            b_ds = ogr.Open(basin_shp_path)
            if b_ds is not None:
                b_feat = b_ds.GetLayer(0).GetNextFeature()
                if b_feat is not None and b_feat.GetGeometryRef() is not None:
                    basin_geom = b_feat.GetGeometryRef().Clone()
                    if not basin_geom.IsValid():
                        basin_geom = basin_geom.Buffer(0)
                b_ds = None

        # 1. Construir polígonos espaciales de pendiente (0–7 % y > 7 %) en < 0.2 s
        polys_low_z: list = []
        polys_high_z: list = []
        dom_slope_cls = (
            SLOPE_CLASS_HIGH
            if (fallback_mean_slope_pct is not None and float(fallback_mean_slope_pct) > 7.0)
            else SLOPE_CLASS_LOW
        )
        spatial_slope_used = False
        if slope_raster_path and os.path.isfile(slope_raster_path):
            if log_callback:
                log_callback("Cruzando Cobertura CLC con mapa de pendientes (0–7 % vs. > 7 % — Suárez, 2001)...", 88)
            polys_low_z, polys_high_z, dom_slope_cls = cls._build_slope_zone_polygons(
                slope_raster_path, lc_srs_wkt, basin_geom
            )
            spatial_slope_used = bool(polys_low_z or polys_high_z)

        # Precomputar envelopes para descarte instantáneo O(1) de polígonos disjuntos
        low_indexed = [(p.GetEnvelope(), p) for p in polys_low_z]
        high_indexed = [(p.GetEnvelope(), p) for p in polys_high_z]

        # 2. Cruzar cada polígono de cobertura con las dos zonas de pendiente
        # Clave de agrupación: (cod_clc, nombre, cat_suarez, slope_class)
        grouped: dict[tuple[str, str, str, str], list] = defaultdict(list)

        for feat in lc_lyr:
            geom = feat.GetGeometryRef()
            if geom is None or geom.IsEmpty():
                continue
            g = geom.Clone()
            if not g.IsValid():
                g = g.Buffer(0)

            cod_clc = normalize_clc_code(str(feat.GetField("COD_CLC") or ""))
            if not cod_clc:
                cod_clc = normalize_clc_code(str(feat.GetField("CATEGORIA") or "").split()[0])
            nombre = str(feat.GetField("NOMBRE") or feat.GetField("CATEGORIA") or cod_clc).strip()
            cat_suarez = map_clc_to_suarez_category(cod_clc)

            sub_polys = _extract_polygons(g)
            if not sub_polys:
                continue

            if not is_slope_dependent(cat_suarez):
                grouped[(cod_clc, nombre, cat_suarez, SLOPE_CLASS_NA)].extend(sub_polys)
                continue

            if not spatial_slope_used:
                grouped[(cod_clc, nombre, cat_suarez, dom_slope_cls)].extend(sub_polys)
                continue

            # Caso rápido: si toda la cuenca está en una sola clase de pendiente, no hace falta intersección
            if not low_indexed:
                grouped[(cod_clc, nombre, cat_suarez, SLOPE_CLASS_HIGH)].extend(sub_polys)
                continue
            if not high_indexed:
                grouped[(cod_clc, nombre, cat_suarez, SLOPE_CLASS_LOW)].extend(sub_polys)
                continue

            for sp in sub_polys:
                sp_env = sp.GetEnvelope()
                hit = False
                for z_env, z_poly in low_indexed:
                    if not _envelopes_overlap(sp_env, z_env):
                        continue
                    inter = sp.Intersection(z_poly)
                    ps = _extract_polygons(inter)
                    if ps:
                        grouped[(cod_clc, nombre, cat_suarez, SLOPE_CLASS_LOW)].extend(ps)
                        hit = True
                for z_env, z_poly in high_indexed:
                    if not _envelopes_overlap(sp_env, z_env):
                        continue
                    inter = sp.Intersection(z_poly)
                    ps = _extract_polygons(inter)
                    if ps:
                        grouped[(cod_clc, nombre, cat_suarez, SLOPE_CLASS_HIGH)].extend(ps)
                        hit = True
                if not hit:
                    grouped[(cod_clc, nombre, cat_suarez, dom_slope_cls)].append(sp)

        lc_ds = None

        if not grouped:
            raise ValueError("No se generaron polígonos válidos para el cálculo del Coeficiente de Escorrentía C.")

        # 3. Escribir shapefile espacial 'coeficiente_escorrentia_c.shp'
        shp_drv = ogr.GetDriverByName("ESRI Shapefile")
        if os.path.exists(output_shp_path):
            shp_drv.DeleteDataSource(output_shp_path)
        os.makedirs(os.path.dirname(os.path.abspath(output_shp_path)), exist_ok=True)

        out_ds = shp_drv.CreateDataSource(output_shp_path)
        out_lyr = out_ds.CreateLayer("coeficiente_escorrentia_c", srs=srs_out, geom_type=ogr.wkbPolygon)
        out_lyr.CreateField(ogr.FieldDefn("COD_CLC", ogr.OFTString))
        out_lyr.CreateField(ogr.FieldDefn("NOMBRE", ogr.OFTString))
        out_lyr.CreateField(ogr.FieldDefn("CAT_SUAREZ", ogr.OFTString))
        out_lyr.CreateField(ogr.FieldDefn("PEND_CLASE", ogr.OFTString))
        out_lyr.CreateField(ogr.FieldDefn("AREA_KM2", ogr.OFTReal))
        out_lyr.CreateField(ogr.FieldDefn("PORC", ogr.OFTReal))
        for tr in return_periods:
            out_lyr.CreateField(ogr.FieldDefn(f"C_TR{int(tr)}", ogr.OFTReal))

        records = []
        total_area_km2 = 0.0
        for (cod_clc, nombre, cat_suarez, slope_cls), plist in sorted(grouped.items()):
            u_geom = _union_geoms(plist)
            if u_geom is None or u_geom.IsEmpty():
                continue
            area_km2 = float(u_geom.GetArea()) / 1_000_000.0
            if area_km2 <= 1e-8:
                continue
            c_map = suarez_c_series(cat_suarez, slope_cls, return_periods=return_periods)
            records.append((cod_clc, nombre, cat_suarez, slope_cls, area_km2, c_map, u_geom))
            total_area_km2 += area_km2

        breakdown: list[dict] = []
        weighted_acc: dict[str, float] = {str(int(tr)): 0.0 for tr in return_periods}
        clc_area_acc: dict[str, float] = defaultdict(float)
        clc_c_acc: dict[str, dict[str, float]] = defaultdict(lambda: {str(int(tr)): 0.0 for tr in return_periods})
        slope_area_acc: dict[str, float] = {SLOPE_CLASS_LOW: 0.0, SLOPE_CLASS_HIGH: 0.0, SLOPE_CLASS_NA: 0.0}

        for cod_clc, nombre, cat_suarez, slope_cls, area_km2, c_map, u_geom in records:
            pct = (area_km2 / total_area_km2 * 100.0) if total_area_km2 > 0 else 0.0
            suarez_lbl = (
                "Superficies impermeables / cuerpos de agua (equiv. Suárez)"
                if (cat_suarez == "concretos_techos" and (str(cod_clc).startswith("5") or str(cod_clc) == "3.3.5"))
                else SUAREZ_CATEGORY_LABELS.get(cat_suarez, cat_suarez)
            )

            feat = ogr.Feature(out_lyr.GetLayerDefn())
            feat.SetGeometry(u_geom)
            feat.SetField("COD_CLC", cod_clc[:16])
            feat.SetField("NOMBRE", nombre[:80])
            feat.SetField("CAT_SUAREZ", suarez_lbl[:60])
            feat.SetField("PEND_CLASE", slope_cls[:16])
            feat.SetField("AREA_KM2", round(area_km2, 6))
            feat.SetField("PORC", round(pct, 3))
            for tr in return_periods:
                feat.SetField(f"C_TR{int(tr)}", c_map[str(int(tr))])
            out_lyr.CreateFeature(feat)
            feat = None

            for tr in return_periods:
                k = str(int(tr))
                weighted_acc[k] += c_map[k] * area_km2
                clc_c_acc[cod_clc][k] += c_map[k] * area_km2
            clc_area_acc[cod_clc] += area_km2
            slope_area_acc[slope_cls] = slope_area_acc.get(slope_cls, 0.0) + area_km2

            breakdown.append({
                "code": cod_clc,
                "name": nombre,
                "suarez_category": cat_suarez,
                "suarez_label": suarez_lbl,
                "slope_class": slope_cls,
                "area_km2": round(area_km2, 6),
                "percent": round(pct, 2),
                "c_by_tr": c_map,
            })

        out_ds = None
        breakdown.sort(key=lambda r: r["area_km2"], reverse=True)

        weighted_c_by_tr = {
            str(int(tr)): round(weighted_acc[str(int(tr))] / total_area_km2, 4)
            if total_area_km2 > 0
            else 0.0
            for tr in return_periods
        }

        c_by_clc_code = {}
        for code_k, a_k in clc_area_acc.items():
            if a_k > 0:
                c_by_clc_code[code_k] = {
                    str(int(tr)): round(clc_c_acc[code_k][str(int(tr))] / a_k, 4)
                    for tr in return_periods
                }

        slope_dist_pct = {
            k: round((v / total_area_km2 * 100.0) if total_area_km2 > 0 else 0.0, 2)
            for k, v in slope_area_acc.items()
            if v > 0
        }
        interp_trs = [int(tr) for tr in return_periods if int(tr) not in SUAREZ_BASE_TRS]

        if log_callback:
            log_callback(
                f"Coeficiente de Escorrentía C (Suárez, 2001): "
                f"C(Tr=2)={weighted_c_by_tr.get('2', 0):.3f} · C(Tr=10)={weighted_c_by_tr.get('10', 0):.3f} · "
                f"C(Tr=50)={weighted_c_by_tr.get('50', 0):.3f} · C(Tr=100)={weighted_c_by_tr.get('100', 0):.3f} "
                f"({'cruce espacial con mapa de pendientes' if spatial_slope_used else f'pendiente media ({dom_slope_cls})'}).",
                94,
            )

        return {
            "enabled": True,
            "method": "Suárez (2001) — Control de erosión en zonas tropicales (Chow et al., 1988)",
            "shapefile": output_shp_path,
            "total_area_km2": round(total_area_km2, 6),
            "spatial_slope_used": bool(spatial_slope_used),
            "return_periods": [int(t) for t in return_periods],
            "tabulated_trs": list(SUAREZ_BASE_TRS),
            "interpolated_trs": interp_trs,
            "bosque_tr25_corrected": True,
            "weighted_c_by_tr": weighted_c_by_tr,
            "c_by_clc_code": c_by_clc_code,
            "slope_distribution_pct": slope_dist_pct,
            "breakdown": breakdown,
        }
