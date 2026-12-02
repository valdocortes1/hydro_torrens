# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Precipitación Areal Máxima (24 h), Isoyetas y FRA: HydroTorrens
 Archivo: core/areal_rainfall.py

 Calcula precipitación máxima areal de diseño sobre una cuenca delimitada
 (100 % sobre GDAL/OGR, NumPy y SciPy incluidos en OSGeo4W, sin GeoPandas):
   - Factor de Reducción de Área (FRA / ARF, USWB / WMO-168 / Leclerc & Schaake)
     para evitar sobrestimar crecientes al espacializar cuantiles puntuales.
   - Interpolación de Isoyetas de P24h(Tr) mediante IDW (p=2) o Thin-Plate
     Spline (scipy.interpolate.RBFInterpolator), recortada exactamente al
     polígono de la cuenca con gdal.RasterizeLayer.
   - Exportación de ráster GeoTIFF (.tif) y curvas de contorno vectoriales
     (.gpkg vía gdal.ContourGenerate) con cálculo de media zonal exacta.
   - Construcción de serie diaria areal concurrente (Enfoque A) ponderada por
     Thiessen para extraer directamente la AMS_24h areal de la cuenca.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Optional

_LOGGER = logging.getLogger(__name__)

import numpy as np
import pandas as pd
from osgeo import gdal, ogr, osr
from scipy.interpolate import RBFInterpolator

from .series_gateway import StationTimeSeries
from .spatial_selection import StationSpatialSelector


# =====================================================================
# 1. FACTOR DE REDUCCIÓN DE ÁREA (FRA / ARF - WMO-168 / LECLERC-SCHAAKE)
# =====================================================================
def compute_areal_reduction_factor(
    area_km2: float,
    duration_hours: float = 24.0,
    *,
    apply_threshold_km2: float = 25.0,
    enabled: bool = True,
) -> float:
    """
    Calcula el Factor de Reducción de Área (FRA en [0.5, 1.0]) mediante la
    formulación clásica USWB / Leclerc & Schaake (1972) referenciada en WMO-168:
        ARF = 1 - exp(-1.1 * d^0.25) + exp(-1.1 * d^0.25 - 0.01 * A_mi2)
    Para cuencas pequeñas (A <= apply_threshold_km2) retorna 1.0.
    """
    if not enabled or area_km2 <= float(apply_threshold_km2):
        return 1.0
    area_mi2 = float(area_km2) * 0.3861021585
    d = max(0.25, float(duration_hours))
    k_d = 1.1 * (d ** 0.25)
    arf = 1.0 - math.exp(-k_d) + math.exp(-k_d - 0.01 * area_mi2)
    return float(max(0.50, min(1.0, arf)))


# =====================================================================
# 2. INTERPOLACIÓN DE ISOYETAS (IDW / RBF-TPS) + RÁSTER + CONTORNOS
# =====================================================================
def _choose_contour_interval(z_min: float, z_max: float) -> float:
    span = max(0.0, float(z_max) - float(z_min))
    if span <= 1e-6:
        return 5.0
    raw = span / 8.0
    for step in (1.0, 2.0, 5.0, 10.0, 20.0, 25.0, 50.0, 100.0):
        if raw <= step:
            return step
    return round(raw / 50.0) * 50.0


def _interpolate_grid(
    pts_xy: np.ndarray,
    vals: np.ndarray,
    grid_x: np.ndarray,
    grid_y: np.ndarray,
    method: str = "idw",
    idw_power: float = 2.0,
) -> np.ndarray:
    """Evalúa campo interpolado (IDW o Thin-Plate Spline) sobre una grilla 2D."""
    n_pts = len(vals)
    if n_pts == 1:
        return np.full_like(grid_x, float(vals[0]), dtype=np.float64)

    query = np.column_stack([grid_x.ravel(), grid_y.ravel()])

    if method == "tps" and n_pts >= 3:
        try:
            rbf = RBFInterpolator(pts_xy, vals, kernel="thin_plate_spline", smoothing=1e-2)
            out = rbf(query).reshape(grid_x.shape)
            # Evitar extrapolaciones físicas negativas en bordes
            return np.clip(out, max(0.0, float(np.min(vals)) * 0.5), float(np.max(vals)) * 1.35)
        except Exception as exc:
            _LOGGER.debug("Fallback RBF -> IDW por geometría colineal o singular: %s", exc)

    # IDW vectorizado (estable para cualquier número de estaciones >= 2)
    dx = query[:, 0:1] - pts_xy[:, 0][None, :]
    dy = query[:, 1:2] - pts_xy[:, 1][None, :]
    dist = np.hypot(dx, dy)
    zero_mask = dist < 1e-6
    weights = np.where(zero_mask, 0.0, 1.0 / np.power(np.maximum(dist, 1e-6), idw_power))
    w_sum = np.sum(weights, axis=1)
    pred = np.sum(weights * vals[None, :], axis=1) / np.where(w_sum > 0.0, w_sum, 1.0)

    # Coincidencia exacta en nodos de estación
    if np.any(zero_mask):
        hit_rows, hit_cols = np.where(zero_mask)
        pred[hit_rows] = vals[hit_cols]

    return pred.reshape(grid_x.shape)


def _resolve_isohyet_cell_size(
    width_m: float,
    height_m: float,
    *,
    reference_dem_path: Optional[str | Path] = None,
    pixel_size_m: Optional[float] = None,
    grid_cells: Optional[int] = None,
    max_grid_dim: int = 600,
) -> tuple[float, str]:
    """
    Determina un tamaño de píxel fino y consistente con el MDE o el tamaño de
    la cuenca para que las isoyetas se ajusten fielmente al contorno poligonal.
    """
    max_span = max(width_m, height_m, 100.0)
    min_cell_for_cap = max_span / float(max(50, int(max_grid_dim)))

    if pixel_size_m is not None and float(pixel_size_m) > 0.0:
        px = max(float(pixel_size_m), min_cell_for_cap)
        return px, f"manual ({px:.1f} m)"

    if reference_dem_path is not None:
        dem_p = Path(reference_dem_path)
        if dem_p.is_file():
            ds = gdal.Open(str(dem_p))
            if ds is not None:
                try:
                    gt = ds.GetGeoTransform()
                    dem_px = max(abs(float(gt[1])), abs(float(gt[5])))
                    if dem_px > 0.5:
                        if max_span / dem_px <= float(max_grid_dim):
                            return dem_px, f"MDE exacto ({dem_px:.1f} m)"
                        return (
                            min_cell_for_cap,
                            f"MDE reescalado ({dem_px:.1f} m → {min_cell_for_cap:.1f} m, máx. {max_grid_dim} px)",
                        )
                finally:
                    ds = None

    if grid_cells is not None and int(grid_cells) >= 20:
        px = max_span / float(int(grid_cells))
        return px, f"grilla ({int(grid_cells)} celdas, {px:.1f} m)"

    # Defecto adaptativo de alta definición respecto al tamaño de la cuenca
    target_cells = min(int(max_grid_dim), 360)
    px = max_span / float(target_cells)
    return px, f"adaptativo cuenca ({px:.1f} m)"


def interpolate_isohyets(
    basin_shp_path: str | Path,
    station_points_values: list[tuple[str, float, float, float]],
    *,
    method: str = "idw",
    output_raster_path: Optional[str | Path] = None,
    output_contours_gpkg: Optional[str | Path] = None,
    grid_cells: Optional[int] = None,
    pixel_size_m: Optional[float] = None,
    reference_dem_path: Optional[str | Path] = None,
    max_grid_dim: int = 600,
    contour_interval_mm: Optional[float] = None,
) -> dict:
    """
    Genera la superficie de Isoyetas de P24h(Tr) recortada exactamente a la
    cuenca delimitada con resolución acoplada al MDE o al tamaño de la cuenca,
    calcula su media zonal exacta y opcionalmente exporta GeoTIFF (.tif) y
    contornos vectoriales (.gpkg).

    :param station_points_values: lista de (codigo, x_m, y_m, valor_mm) en el CRS métrico.
    :param method: 'idw' (Inverso de la Distancia p=2) o 'tps' (Thin-Plate Spline).
    """
    if not station_points_values:
        raise ValueError("Se requiere al menos una estación con valor para interpolar isoyetas.")

    basin_geom, crs_wkt, area_km2, _ = StationSpatialSelector.read_basin_geometry(basin_shp_path)
    minx, maxx, miny, maxy = basin_geom.GetEnvelope()
    width_m = max(maxx - minx, 100.0)
    height_m = max(maxy - miny, 100.0)
    cell_size, res_source = _resolve_isohyet_cell_size(
        width_m,
        height_m,
        reference_dem_path=reference_dem_path,
        pixel_size_m=pixel_size_m,
        grid_cells=grid_cells,
        max_grid_dim=max_grid_dim,
    )

    ncols = max(10, int(math.ceil(width_m / cell_size)))
    nrows = max(10, int(math.ceil(height_m / cell_size)))
    geotransform = (minx, cell_size, 0.0, maxy, 0.0, -cell_size)

    # Centros de píxel
    xs = minx + (np.arange(ncols) + 0.5) * cell_size
    ys = maxy - (np.arange(nrows) + 0.5) * cell_size
    grid_x, grid_y = np.meshgrid(xs, ys)

    pts_xy = np.array([[x, y] for _, x, y, _ in station_points_values], dtype=np.float64)
    vals = np.array([v for _, _, _, v in station_points_values], dtype=np.float64)

    surface = _interpolate_grid(pts_xy, vals, grid_x, grid_y, method=method)

    # Rasterizar máscara exacta del polígono de cuenca (por centro de píxel para contorno limpio)
    mem_vec_drv = ogr.GetDriverByName("Memory")
    mem_vec_ds = mem_vec_drv.CreateDataSource("basin_mask_vec")
    srs = osr.SpatialReference()
    srs.ImportFromWkt(crs_wkt)
    mem_layer = mem_vec_ds.CreateLayer("basin", srs, ogr.wkbPolygon)
    feat = ogr.Feature(mem_layer.GetLayerDefn())
    feat.SetGeometry(basin_geom.Clone())
    mem_layer.CreateFeature(feat)
    feat = None

    mem_ras_drv = gdal.GetDriverByName("MEM")
    mask_ds = mem_ras_drv.Create("", ncols, nrows, 1, gdal.GDT_Byte)
    mask_ds.SetGeoTransform(geotransform)
    mask_ds.SetProjection(crs_wkt)
    mask_ds.GetRasterBand(1).Fill(0)
    gdal.RasterizeLayer(mask_ds, [1], mem_layer, burn_values=[1])
    mask_arr = mask_ds.GetRasterBand(1).ReadAsArray().astype(bool)
    if not np.any(mask_arr):
        gdal.RasterizeLayer(mask_ds, [1], mem_layer, burn_values=[1], options=["ALL_TOUCHED=TRUE"])
        mask_arr = mask_ds.GetRasterBand(1).ReadAsArray().astype(bool)

    mask_ds = None
    mem_vec_ds = None

    nodata = -9999.0
    clipped = np.where(mask_arr, surface, nodata).astype(np.float32)
    valid_vals = surface[mask_arr]
    if valid_vals.size == 0:
        raise RuntimeError("La máscara de la cuenca no cubrió ninguna celda del ráster.")

    zonal_mean = float(np.mean(valid_vals))
    zonal_min = float(np.min(valid_vals))
    zonal_max = float(np.max(valid_vals))
    interval = (
        float(contour_interval_mm)
        if contour_interval_mm is not None and contour_interval_mm > 0
        else _choose_contour_interval(zonal_min, zonal_max)
    )

    raster_out_str: Optional[str] = None
    contours_out_str: Optional[str] = None

    # Crear ráster en disco (o MEM si solo se quiere calcular media zonal)
    if output_raster_path is not None:
        r_path = Path(output_raster_path)
        r_path.parent.mkdir(parents=True, exist_ok=True)
        if r_path.exists():
            try:
                r_path.unlink()
            except OSError:
                for idx in range(2, 100):
                    cand = r_path.with_name(f"{r_path.stem}_v{idx}{r_path.suffix}")
                    if not cand.exists():
                        r_path = cand
                        break
        gtiff = gdal.GetDriverByName("GTiff")
        out_ds = gtiff.Create(
            str(r_path), ncols, nrows, 1, gdal.GDT_Float32, options=["COMPRESS=LZW"]
        )
        raster_out_str = r_path.as_posix()
    else:
        out_ds = mem_ras_drv.Create("", ncols, nrows, 1, gdal.GDT_Float32)

    try:
        out_ds.SetGeoTransform(geotransform)
        out_ds.SetProjection(crs_wkt)
        band = out_ds.GetRasterBand(1)
        band.SetNoDataValue(nodata)
        band.WriteArray(clipped)
        band.FlushCache()

        if output_contours_gpkg is not None:
            from .spatial_selection import _resolve_writable_gpkg_path

            c_path = _resolve_writable_gpkg_path(output_contours_gpkg)
            gpkg_drv = ogr.GetDriverByName("GPKG")
            c_ds = gpkg_drv.CreateDataSource(str(c_path))
            try:
                c_layer = c_ds.CreateLayer("isoyetas", srs, ogr.wkbLineString)
                c_layer.CreateField(ogr.FieldDefn("ID", ogr.OFTInteger))
                c_layer.CreateField(ogr.FieldDefn("P_mm", ogr.OFTReal))
                gdal.ContourGenerate(
                    band,
                    interval,
                    0.0,
                    [],
                    1,
                    nodata,
                    c_layer,
                    0,
                    1,
                )
            finally:
                c_ds = None
            contours_out_str = c_path.as_posix()
    finally:
        out_ds = None

    return {
        "method": method,
        "area_km2": round(area_km2, 4),
        "zonal_mean_mm": round(zonal_mean, 3),
        "zonal_min_mm": round(zonal_min, 3),
        "zonal_max_mm": round(zonal_max, 3),
        "contour_interval_mm": round(interval, 2),
        "cell_size_m": round(cell_size, 2),
        "ncols": int(ncols),
        "nrows": int(nrows),
        "resolution_source": res_source,
        "raster_path": raster_out_str,
        "contours_path": contours_out_str,
    }


# =====================================================================
# 3. ENFOQUE A: SERIE DIARIA AREAL CONCURRENTE PONDERADA POR THIESSEN
# =====================================================================
def build_areal_daily_series(
    series_map: dict[str, StationTimeSeries],
    thiessen_weights: dict[str, float],
    *,
    min_weight_coverage: float = 0.80,
) -> pd.DataFrame:
    """
    Construye la serie diaria areal de la cuenca P_areal(t) = Sum(wi * Pi(t))
    sobre los días en los que las estaciones con dato cubren al menos
    min_weight_coverage del peso total de Thiessen (Enfoque A).
    """
    frames = []
    valid_weights: dict[str, float] = {}
    for code, ts in series_map.items():
        w = float(thiessen_weights.get(code, 0.0))
        if w <= 0.0 or ts.df.empty:
            continue
        valid_weights[code] = w
        s = ts.df.set_index("Fecha")["Valor"].astype(float).rename(code)
        frames.append(s)

    if not frames:
        raise ValueError("No hay series con peso de Thiessen positivo para construir la serie areal.")

    total_w = sum(valid_weights.values())
    norm_w = {c: w / total_w for c, w in valid_weights.items()}
    mat = pd.concat(frames, axis=1).sort_index()
    w_vec = np.array([norm_w[c] for c in mat.columns], dtype=float)

    obs_mask = mat.notna().to_numpy(dtype=float)
    day_coverage = obs_mask @ w_vec
    keep = day_coverage >= float(min_weight_coverage)

    if not np.any(keep):
        raise ValueError(
            "No existen días concurrentes que cubran el mínimo de peso areal requerido "
            f"({min_weight_coverage * 100:.0f}%)."
        )

    vals_filled = np.where(np.isnan(mat.to_numpy(dtype=float)), 0.0, mat.to_numpy(dtype=float))
    areal_vals = (vals_filled[keep] @ w_vec) / day_coverage[keep]

    return pd.DataFrame({
        "Fecha": mat.index[keep],
        "Valor": areal_vals.astype(float),
    }).reset_index(drop=True)
