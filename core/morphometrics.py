# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Motor de Parámetros Morfométricos e Hidromorfometría: HydroTorrens v3.0
 Archivo: core/morphometrics.py

 Calcula el conjunto integral de 55 parámetros morfométricos, curvas
 hipsométricas con referencias de Strahler (1952), perfil longitudinal con
 pendientes compensadas (Regresión Lineal y Taylor-Schwartz), función de ancho,
 11 métodos de Tiempo de Concentración unificados en MINUTOS (USDA-SCS opcional
 solo cuando el usuario especifica CN), y la Curva de Área Umbral S–A
 (Montgomery & Dietrich 1988/1992; Tarboton et al. 1991; Flint 1974) con su
 complemento de sensibilidad de red (Dd vs Área Umbral).
-------------------------------------------------------------------------------
"""

from __future__ import annotations

from collections import defaultdict
import logging
import math
import os
import tempfile
from typing import Optional

_LOGGER = logging.getLogger(__name__)

import numpy as np
from osgeo import gdal, ogr

from .channel_graph import ChannelGraph
from .urban_network import (
    compute_urban_level1,
    compute_urban_level2,
    extract_urban_line_geometry,
    load_urban_network_table,
    split_main_channel_at_point,
)


# Clases estándar de pendiente IGAC / FAO Colombia (%)
IGAC_SLOPE_CLASSES: tuple[tuple[str, float, float], ...] = (
    ("0–3% (Plano)", 0.0, 3.0),
    ("3–7% (Ligeramente inclinado)", 3.0, 7.0),
    ("7–12% (Moderadamente inclinado)", 7.0, 12.0),
    ("12–25% (Fuertemente inclinado)", 12.0, 25.0),
    ("25–50% (Ligeramente escarpado)", 25.0, 50.0),
    ("50–75% (Moderadamente escarpado)", 50.0, 75.0),
    ("> 75% (Fuertemente escarpado)", 75.0, 1e9),
)


class MorphometricsEngine:
    """Calcula los 7 grupos de parámetros morfométricos e hidromorfométricos."""

    KM_TO_MI = 0.621371
    KM_TO_FT = 3280.84
    M_TO_FT = 3.28084
    KM2_TO_MI2 = 0.386102

    def __init__(
        self,
        basin_shp_path: str,
        network_shp_path: str,
        dem_path: str,
        pour_x: float,
        pour_y: float,
        snap_tolerance: float = 0.01,
        log_callback=None,
        slope_raster_path: Optional[str] = None,
        flow_accum_raster_path: Optional[str] = None,
        curve_number: Optional[float] = None,
        urban_config: Optional[dict] = None,
    ):
        self.basin_shp_path = basin_shp_path
        self.network_shp_path = network_shp_path
        self.dem_path = dem_path
        self.slope_raster_path = slope_raster_path if (slope_raster_path and os.path.isfile(slope_raster_path)) else None
        self.flow_accum_raster_path = (
            flow_accum_raster_path
            if (flow_accum_raster_path and os.path.isfile(flow_accum_raster_path))
            else None
        )
        self.curve_number = float(curve_number) if (curve_number is not None and 1.0 <= float(curve_number) <= 100.0) else None
        self.urban_config = dict(urban_config) if urban_config else None
        self.pour_x = float(pour_x)
        self.pour_y = float(pour_y)
        self.snap_tolerance = float(snap_tolerance)
        self.log_callback = log_callback
        self._temp_dir = tempfile.mkdtemp(prefix="hydrotorrens_morpho_")
        self._channel_graph: Optional[ChannelGraph] = None
        self._main_channel_result: Optional[dict] = None
        self._ordered_main_points: list[tuple[float, float]] = []
        self._flow_dist_cache: Optional[dict] = None
        self._width_spatial_map: Optional[dict] = None

        basin_ds = ogr.Open(basin_shp_path)
        if basin_ds is None:
            raise FileNotFoundError(f"No se pudo abrir el polígono de cuenca: {basin_shp_path}")
        basin_layer = basin_ds.GetLayer(0)
        basin_feature = basin_layer.GetNextFeature()
        if basin_feature is None:
            raise ValueError("El polígono de cuenca no tiene features.")
        self.basin_geom = basin_feature.GetGeometryRef().Clone()
        layer_defn = basin_layer.GetLayerDefn()
        self._basin_fields = {
            layer_defn.GetFieldDefn(i).GetName(): basin_feature.GetField(i)
            for i in range(layer_defn.GetFieldCount())
        }
        basin_ds = None

    def _log(self, message: str, percent: int = None):
        if self.log_callback:
            self.log_callback(message, percent)

    @staticmethod
    def _detect_order_field(layer) -> Optional[str]:
        layer_defn = layer.GetLayerDefn()
        for i in range(layer_defn.GetFieldCount()):
            name = layer_defn.GetFieldDefn(i).GetName().upper()
            if "ORDER" in name or "STRAHLER" in name:
                return layer_defn.GetFieldDefn(i).GetName()
        return None

    # =====================================================================
    # 1. PARÁMETROS BÁSICOS
    # =====================================================================
    def _dem_stats(self) -> tuple[float, float, float]:
        ds = gdal.Open(self.dem_path)
        if ds is None:
            raise FileNotFoundError(f"No se pudo abrir el MDE recortado: {self.dem_path}")
        band = ds.GetRasterBand(1)
        nodata = band.GetNoDataValue()
        arr = band.ReadAsArray().astype(float)
        ds = None
        valid = arr[arr != nodata] if nodata is not None else arr.flatten()
        valid = valid[np.isfinite(valid)]
        if valid.size == 0:
            raise ValueError("El MDE recortado no contiene datos válidos dentro de la cuenca.")
        return float(valid.min()), float(valid.max()), float(valid.mean())

    def _compute_basin_axial_length_km(self) -> Optional[float]:
        """
        Longitud axial de la cuenca Lb (km): distancia en línea recta máxima
        desde el punto de salida (pour_x, pour_y) hasta el contorno exterior
        de la cuenca (Horton, 1932; Schumm, 1956).
        """
        max_dist_m = 0.0

        def _scan_geom(geom):
            nonlocal max_dist_m
            if geom is None:
                return
            g_count = geom.GetGeometryCount()
            if g_count > 0:
                for i in range(g_count):
                    _scan_geom(geom.GetGeometryRef(i))
            else:
                for i in range(geom.GetPointCount()):
                    px, py = geom.GetPoint(i)[:2]
                    d = math.hypot(px - self.pour_x, py - self.pour_y)
                    if d > max_dist_m:
                        max_dist_m = d

        _scan_geom(self.basin_geom)
        return (max_dist_m / 1000.0) if max_dist_m > 0.0 else None

    def _dem_pixel_size_m(self) -> float:
        """Retorna el tamaño medio de píxel (m) del MDE recortado."""
        ds = gdal.Open(self.dem_path)
        if ds is None:
            return 0.0
        gt = ds.GetGeoTransform()
        ds = None
        return 0.5 * (abs(float(gt[1])) + abs(float(gt[5])))

    def compute_basic(self) -> dict:
        self._log("Calculando parámetros básicos de la cuenca...", 70)
        zmin, zmax, zmean = self._dem_stats()
        centroid = self.basin_geom.Centroid()

        area_km2 = self._basin_fields.get("area_km2")
        if area_km2 is None:
            area_km2 = float(self.basin_geom.GetArea()) / 1_000_000.0

        # Perímetro crudo vs suavizado topológicamente (mitiga el efecto escalera
        # ortogonal 4/pi de polígonos vectorizados desde ráster SAGA sin alterar
        # polígonos vectoriales ya suaves).
        boundary_raw = self.basin_geom.Boundary()
        perim_raw_km = (
            float(boundary_raw.Length()) / 1000.0
            if boundary_raw is not None
            else self._basin_fields.get("perim_km")
        )
        px_m = self._dem_pixel_size_m()
        perim_km = perim_raw_km
        perim_smoothed = False
        if perim_raw_km is not None and px_m > 0.0:
            tol_m = 0.75 * px_m  # justo por encima de px/sqrt(2) = 0.707*px
            try:
                simp = self.basin_geom.SimplifyPreserveTopology(tol_m)
                if simp is not None and not simp.IsEmpty():
                    b_simp = simp.Boundary()
                    if b_simp is not None:
                        p_s = float(b_simp.Length()) / 1000.0
                        if 0.5 * perim_raw_km < p_s <= perim_raw_km:
                            perim_km = p_s
                            perim_smoothed = (p_s < perim_raw_km * 0.995)
            except Exception as exc:
                _LOGGER.debug("No se aplicó suavizado opcional de perímetro: %s", exc)

        lb_km = self._compute_basin_axial_length_km()
        width_b_km = (float(area_km2) / lb_km) if (area_km2 and lb_km and lb_km > 0) else None

        net_ds = ogr.Open(self.network_shp_path)
        net_layer = net_ds.GetLayer(0)
        order_field = self._detect_order_field(net_layer)
        max_order = None
        if order_field:
            values = [f.GetField(order_field) for f in net_layer if f.GetField(order_field) is not None]
            max_order = max(values) if values else None
        net_ds = None

        return {
            "area_km2": float(area_km2) if area_km2 is not None else None,
            "perimeter_km": float(perim_km) if perim_km is not None else None,
            "perimeter_raw_km": float(perim_raw_km) if perim_raw_km is not None else None,
            "perimeter_smoothed": perim_smoothed,
            "basin_length_km": lb_km,
            "basin_width_km": width_b_km,
            "elevation_min_m": zmin,
            "elevation_max_m": zmax,
            "elevation_mean_m": zmean,
            "centroid_x": centroid.GetX(),
            "centroid_y": centroid.GetY(),
            "basin_order": max_order,
        }

    # =====================================================================
    # 2. CAUCE PRINCIPAL Y PENDIENTES COMPENSADAS (RL Y TAYLOR-SCHWARTZ)
    # =====================================================================
    def _sample_dem_profile(self, ordered_points: list) -> list:
        """Perfil (distancia acumulada desde cabecera [m], elevación [m])."""
        if not ordered_points:
            return []
        ds = gdal.Open(self.dem_path)
        gt = ds.GetGeoTransform()
        band = ds.GetRasterBand(1)
        nodata = band.GetNoDataValue()
        inv_gt = gdal.InvGeoTransform(gt)

        profile = []
        cum_dist = 0.0
        prev = None
        for x, y in ordered_points:
            if prev is not None:
                cum_dist += math.hypot(x - prev[0], y - prev[1])
            px, py = gdal.ApplyGeoTransform(inv_gt, x, y)
            col = max(0, min(int(px), band.XSize - 1))
            row = max(0, min(int(py), band.YSize - 1))
            value = band.ReadAsArray(col, row, 1, 1)[0][0]
            elev = float(value) if (nodata is None or value != nodata) else None
            if elev is not None and math.isfinite(elev):
                profile.append((cum_dist, elev))
            prev = (x, y)
        ds = None
        return profile

    @staticmethod
    def _slope_10_85(profile: list, total_length: float) -> Optional[float]:
        """Pendiente 10–85 (m/m) medida entre el 10% y el 85% desde la salida."""
        if not profile or not total_length or total_length <= 0:
            return None
        from_outlet = sorted([(total_length - d, e) for d, e in profile], key=lambda p: p[0])

        def elevation_at(distance):
            for i in range(len(from_outlet) - 1):
                d0, e0 = from_outlet[i]
                d1, e1 = from_outlet[i + 1]
                if d0 <= distance <= d1 and d1 > d0:
                    t = (distance - d0) / (d1 - d0)
                    return e0 + t * (e1 - e0)
            return from_outlet[-1][1]

        elev_10 = elevation_at(0.10 * total_length)
        elev_85 = elevation_at(0.85 * total_length)
        if elev_10 is None or elev_85 is None:
            return None
        return abs(elev_85 - elev_10) / (0.75 * total_length)

    @staticmethod
    def _slope_linear_regression(profile: list) -> tuple[Optional[float], Optional[float]]:
        """
        Pendiente compensada del cauce por regresión lineal (OLS) sobre el
        perfil longitudinal (distancia desde cabecera [m], elevación [m]).
        Retorna (pendiente_mm, R2).
        """
        if not profile or len(profile) < 2:
            return None, None
        xs = np.array([p[0] for p in profile], dtype=float)
        zs = np.array([p[1] for p in profile], dtype=float)
        x_var = float(np.var(xs))
        if x_var <= 1e-12:
            return None, None
        xm = float(np.mean(xs))
        zm = float(np.mean(zs))
        slope_signed = float(np.sum((xs - xm) * (zs - zm)) / np.sum((xs - xm) ** 2))
        s_rl = abs(slope_signed)
        z_pred = zm + slope_signed * (xs - xm)
        ss_tot = float(np.sum((zs - zm) ** 2))
        ss_res = float(np.sum((zs - z_pred) ** 2))
        r2 = (1.0 - ss_res / ss_tot) if ss_tot > 1e-12 else 1.0
        return (s_rl if s_rl > 0.0 else None), max(0.0, min(1.0, r2))

    @staticmethod
    def _slope_taylor_schwartz(profile: list, n_reaches: int = 10) -> Optional[float]:
        """
        Pendiente compensada equivalente de Taylor & Schwarz (1952):
            S_TS = [ Sum(L_i) / Sum(L_i / sqrt(S_i)) ]^2
        Divide el perfil longitudinal en n_reaches subtramos de igual longitud
        garantizando descenso monótono mínimo (1e-5 m/m) en celdas planas.
        """
        if not profile or len(profile) < 2:
            return None
        xs = np.array([p[0] for p in profile], dtype=float)
        zs = np.array([p[1] for p in profile], dtype=float)
        order = np.argsort(xs)
        xs = xs[order]
        zs = zs[order]
        total_len = float(xs[-1] - xs[0])
        if total_len <= 1e-6:
            return None

        k = max(2, min(int(n_reaches), max(2, len(xs) - 1)))
        edges = np.linspace(float(xs[0]), float(xs[-1]), k + 1)
        z_edges = np.interp(edges, xs, zs)

        # Forzar perfil no creciente hacia la salida para evitar pendientes <= 0
        z_mono = np.minimum.accumulate(z_edges)
        total_drop = float(z_mono[0] - z_mono[-1])
        if total_drop <= 0.0:
            return None

        sum_l = 0.0
        sum_l_over_sqrt_s = 0.0
        min_s = max(1e-5, (total_drop / total_len) * 0.05)
        for i in range(k):
            li = float(edges[i + 1] - edges[i])
            if li <= 0.0:
                continue
            dz = max(0.0, float(z_mono[i] - z_mono[i + 1]))
            si = max(dz / li, min_s)
            sum_l += li
            sum_l_over_sqrt_s += li / math.sqrt(si)

        if sum_l_over_sqrt_s <= 0.0:
            return None
        return float((sum_l / sum_l_over_sqrt_s) ** 2)

    def _length_to_centroid_km(self, ordered_points: list, total_length: float) -> Optional[float]:
        if not ordered_points:
            return None
        centroid = self.basin_geom.Centroid()
        cx, cy = centroid.GetX(), centroid.GetY()

        best_dist_from_headwater = None
        best_perp_dist = float("inf")
        cum = 0.0
        prev = None
        for x, y in ordered_points:
            if prev is not None:
                cum += math.hypot(x - prev[0], y - prev[1])
            d = math.hypot(x - cx, y - cy)
            if d < best_perp_dist:
                best_perp_dist = d
                best_dist_from_headwater = cum
            prev = (x, y)

        if best_dist_from_headwater is None or not total_length:
            return None
        return (total_length - best_dist_from_headwater) / 1000.0

    def compute_main_channel(self) -> dict:
        self._log("Calculando parámetros del cauce principal y pendientes compensadas...", 76)
        graph = ChannelGraph(snap_tolerance=self.snap_tolerance)
        graph.build_from_shapefile(self.network_shp_path, log_callback=self._log)
        result = graph.find_main_channel(self.pour_x, self.pour_y, log_callback=self._log)
        ordered_points = graph.main_channel_ordered_points(result)

        self._channel_graph = graph
        self._main_channel_result = result
        self._ordered_main_points = ordered_points

        profile = self._sample_dem_profile(ordered_points)
        total_length = float(result["length"])
        length_km = total_length / 1000.0

        elev_headwater = profile[0][1] if profile else None
        elev_outlet = profile[-1][1] if profile else None
        relief_channel = (
            (elev_headwater - elev_outlet)
            if (elev_headwater is not None and elev_outlet is not None)
            else None
        )
        slope_simple = (relief_channel / total_length) if (relief_channel and total_length) else None
        gradient_m_km = (relief_channel / length_km) if (relief_channel and length_km > 0) else None
        slope_1085 = self._slope_10_85(profile, total_length)
        slope_lr, slope_lr_r2 = self._slope_linear_regression(profile)
        slope_ts = self._slope_taylor_schwartz(profile, n_reaches=10)

        straight = None
        sinuosity = None
        if len(ordered_points) >= 2:
            x0, y0 = ordered_points[0]
            x1, y1 = ordered_points[-1]
            straight = math.hypot(x1 - x0, y1 - y0)
            sinuosity = (total_length / straight) if straight else None

        return {
            "length_km": length_km,
            "length_m": total_length,
            "straight_distance_km": (straight / 1000.0) if straight else None,
            "elevation_headwater_m": elev_headwater,
            "elevation_outlet_m": elev_outlet,
            "relief_channel_m": relief_channel,
            "gradient_m_per_km": gradient_m_km,
            "slope_simple_mm": slope_simple,
            "slope_simple_pct": (slope_simple * 100.0) if slope_simple is not None else None,
            "slope_10_85_mm": slope_1085,
            "slope_lr_mm": slope_lr,
            "slope_lr_pct": (slope_lr * 100.0) if slope_lr is not None else None,
            "slope_lr_r2": slope_lr_r2,
            "slope_ts_mm": slope_ts,
            "slope_ts_pct": (slope_ts * 100.0) if slope_ts is not None else None,
            "sinuosity": sinuosity,
            "length_to_centroid_km": self._length_to_centroid_km(ordered_points, total_length),
            "longitudinal_profile": profile,
        }

    def export_main_channel_shapefile(self, output_shp_path: str, log_callback=None) -> str:
        if self._channel_graph is None or self._main_channel_result is None:
            raise RuntimeError(
                "Debe llamarse compute_main_channel() (o compute_all()) antes de "
                "exportar el Cauce Principal."
            )
        net_ds = ogr.Open(self.network_shp_path)
        net_srs = net_ds.GetLayer(0).GetSpatialRef()
        srs_wkt = net_srs.ExportToWkt() if net_srs else None
        net_ds = None

        return self._channel_graph.save_main_channel_shapefile(
            self._main_channel_result,
            srs_wkt,
            output_shp_path,
            log_callback=log_callback or self.log_callback,
        )

    def _compute_flow_distance_field(self) -> Optional[dict]:
        """
        Calcula una sola vez el campo espacial de distancias hidráulicas D8
        (Dijkstra sobre el MDE recortado, remuestreado a <= 180 px de lado)
        desde el punto de salida hacia toda la cuenca. Reutilizado tanto por
        compute_time_area_histogram() (Clark) como por compute_width_function()
        (mapa de isodistancias + función de ancho hidrológica W(x) = dA/dx).
        """
        if self._flow_dist_cache is not None:
            return self._flow_dist_cache if self._flow_dist_cache.get("available") else None

        if not self.dem_path or not os.path.isfile(self.dem_path):
            self._flow_dist_cache = {"available": False, "source": "none"}
            return None

        try:
            from scipy.sparse import csr_matrix
            from scipy.sparse.csgraph import dijkstra
        except Exception as exc:
            _LOGGER.debug("SciPy no disponible para campo de isodistancias: %s", exc)
            self._flow_dist_cache = {"available": False, "source": "no_scipy"}
            return None

        ds = gdal.Open(self.dem_path)
        if ds is None:
            self._flow_dist_cache = {"available": False, "source": "open_error"}
            return None
        gt = ds.GetGeoTransform()
        nx_raw, ny_raw = ds.RasterXSize, ds.RasterYSize
        proj_wkt = ds.GetProjection() or ""
        band = ds.GetRasterBand(1)
        nodata = band.GetNoDataValue()
        arr_raw = band.ReadAsArray().astype(float)
        ds = None

        crs_epsg = None
        if proj_wkt:
            try:
                from osgeo import osr
                sr = osr.SpatialReference()
                sr.ImportFromWkt(proj_wkt)
                sr.AutoIdentifyEPSG()
                auth_code = sr.GetAuthorityCode(None)
                if auth_code and str(auth_code).isdigit():
                    crs_epsg = int(auth_code)
            except Exception as exc:
                _LOGGER.debug("Identificación EPSG en MDE omitida: %s", exc)

        if nx_raw < 3 or ny_raw < 3:
            self._flow_dist_cache = {"available": False, "source": "too_small"}
            return None

        max_dim = max(nx_raw, ny_raw)
        stride = max(1, int(math.ceil(max_dim / 180.0)))
        arr = arr_raw[::stride, ::stride]
        ny, nx = arr.shape
        dx = abs(float(gt[1])) * stride
        dy = abs(float(gt[5])) * stride
        d_diag = math.hypot(dx, dy)

        valid = np.isfinite(arr)
        if nodata is not None:
            valid &= arr != nodata
        n_valid = int(np.count_nonzero(valid))
        if n_valid < 20:
            self._flow_dist_cache = {"available": False, "source": "too_few_cells"}
            return None

        # Localizar celda de salida: extremo aguas abajo del cauce principal, pour point o cota mínima
        outlet_rc = None
        ref_xy = None
        if self._ordered_main_points:
            ref_xy = self._ordered_main_points[-1]
        elif self.pour_x is not None and self.pour_y is not None:
            ref_xy = (float(self.pour_x), float(self.pour_y))
        if ref_xy is not None:
            ox, oy = ref_xy
            c_est = max(0, min(nx - 1, int(round((ox - gt[0]) / (gt[1] * stride)))))
            r_est = max(0, min(ny - 1, int(round((oy - gt[3]) / (gt[5] * stride)))))
            if valid[r_est, c_est]:
                outlet_rc = (r_est, c_est)
            else:
                vr, vc = np.nonzero(valid)
                d2 = (vr - r_est) ** 2 + (vc - c_est) ** 2
                idx_m = int(np.argmin(d2))
                outlet_rc = (int(vr[idx_m]), int(vc[idx_m]))
        if outlet_rc is None:
            vr, vc = np.nonzero(valid)
            idx_m = int(np.argmin(arr[vr, vc]))
            outlet_rc = (int(vr[idx_m]), int(vc[idx_m]))

        node_id = np.full((ny, nx), -1, dtype=np.int32)
        vr, vc = np.nonzero(valid)
        node_id[vr, vc] = np.arange(n_valid, dtype=np.int32)
        outlet_node = int(node_id[outlet_rc[0], outlet_rc[1]])

        offsets = [
            (-1, 0, dy), (1, 0, dy), (0, -1, dx), (0, 1, dx),
            (-1, -1, d_diag), (-1, 1, d_diag), (1, -1, d_diag), (1, 1, d_diag),
        ]
        rows_e: list[np.ndarray] = []
        cols_e: list[np.ndarray] = []
        weights_e: list[np.ndarray] = []
        for dr, dc, dist_m in offsets:
            r0_s, r0_e = max(0, -dr), min(ny, ny - dr)
            c0_s, c0_e = max(0, -dc), min(nx, nx - dc)
            r1_s, r1_e = r0_s + dr, r0_e + dr
            c1_s, c1_e = c0_s + dc, c0_e + dc

            u = node_id[r0_s:r0_e, c0_s:c0_e]
            v = node_id[r1_s:r1_e, c1_s:c1_e]
            both = (u >= 0) & (v >= 0)
            if not np.any(both):
                continue
            zu = arr[r0_s:r0_e, c0_s:c0_e][both]
            zv = arr[r1_s:r1_e, c1_s:c1_e][both]
            dz = zv - zu
            factor = np.where(dz >= -0.05, 1.0, 4.0)
            rows_e.append(u[both])
            cols_e.append(v[both])
            weights_e.append(dist_m * factor)

        if not rows_e:
            self._flow_dist_cache = {"available": False, "source": "no_edges"}
            return None

        graph = csr_matrix(
            (np.concatenate(weights_e), (np.concatenate(rows_e), np.concatenate(cols_e))),
            shape=(n_valid, n_valid),
        )
        dist_arr = dijkstra(graph, directed=True, indices=outlet_node)
        finite_mask = np.isfinite(dist_arr) & (dist_arr >= 0.0)
        finite_d = dist_arr[finite_mask]
        if finite_d.size < 20:
            self._flow_dist_cache = {"available": False, "source": "disconnected"}
            return None

        d_max = float(np.percentile(finite_d, 99.5))
        if d_max <= 0.0:
            self._flow_dist_cache = {"available": False, "source": "zero_distance"}
            return None

        dist_km_grid = np.full((ny, nx), np.nan, dtype=float)
        dist_km_grid[vr[finite_mask], vc[finite_mask]] = dist_arr[finite_mask] / 1000.0

        # Sombreado suave (hillshade) para textura de relieve del mapa de isodistancias
        z_fill = np.where(valid, arr, float(np.nanmedian(arr[valid])))
        gy, gx = np.gradient(z_fill, dy, dx)
        slope_r = np.arctan(np.hypot(gx, gy))
        aspect_r = np.arctan2(-gx, gy)
        hs = (
            math.sin(math.radians(45.0)) * np.cos(slope_r)
            + math.cos(math.radians(45.0)) * np.sin(slope_r) * np.cos(math.radians(315.0) - aspect_r)
        )
        hs_min, hs_max = float(np.nanmin(hs)), float(np.nanmax(hs))
        hs = np.clip((hs - hs_min) / max(hs_max - hs_min, 1e-6), 0.0, 1.0)

        extent = [
            float(gt[0]),
            float(gt[0] + nx * dx),
            float(gt[3] - ny * dy),
            float(gt[3]),
        ]
        self._flow_dist_cache = {
            "available": True,
            "dist_km_grid": dist_km_grid,
            "hillshade": hs,
            "valid": valid,
            "finite_d_m": finite_d,
            "d_max_m": d_max,
            "dx": dx,
            "dy": dy,
            "extent": extent,
            "crs_epsg": crs_epsg,
        }
        return self._flow_dist_cache

    def _extract_compact_spatial_vectors(self) -> tuple[list, list, list]:
        """Extrae polígono de cuenca, cauce principal y red hídrica simplificados para el mapa W(x)."""
        basin_rings: list[list[list[float]]] = []
        if self.basin_geom is not None:
            gtype = ogr.GT_Flatten(self.basin_geom.GetGeometryType())
            polys = (
                [self.basin_geom]
                if gtype == ogr.wkbPolygon
                else [self.basin_geom.GetGeometryRef(k) for k in range(self.basin_geom.GetGeometryCount())]
            )
            for poly in polys:
                if poly is None or poly.GetGeometryCount() < 1:
                    continue
                ring = poly.GetGeometryRef(0)
                n_pts = ring.GetPointCount()
                if n_pts < 4:
                    continue
                step = max(1, n_pts // 160)
                pts = [[round(float(ring.GetX(i)), 2), round(float(ring.GetY(i)), 2)] for i in range(0, n_pts, step)]
                if pts and pts[0] != pts[-1]:
                    pts.append(pts[0])
                basin_rings.append(pts)

        mc_lines: list[list[list[float]]] = []
        if self._ordered_main_points and len(self._ordered_main_points) >= 2:
            step_mc = max(1, len(self._ordered_main_points) // 120)
            pts_mc = [
                [round(float(x), 2), round(float(y), 2)]
                for x, y in self._ordered_main_points[::step_mc]
            ]
            last_p = [round(float(self._ordered_main_points[-1][0]), 2), round(float(self._ordered_main_points[-1][1]), 2)]
            if pts_mc[-1] != last_p:
                pts_mc.append(last_p)
            mc_lines.append(pts_mc)

        net_lines: list[list[list[float]]] = []
        if self.network_shp_path and os.path.isfile(self.network_shp_path):
            try:
                ds_v = ogr.Open(self.network_shp_path)
                if ds_v is not None:
                    lyr = ds_v.GetLayer(0)
                    for feat in lyr:
                        if len(net_lines) >= 250:
                            break
                        g = feat.GetGeometryRef()
                        if g is None:
                            continue
                        gt_v = ogr.GT_Flatten(g.GetGeometryType())
                        subs = (
                            [g]
                            if gt_v == ogr.wkbLineString
                            else [g.GetGeometryRef(k) for k in range(g.GetGeometryCount())]
                            if gt_v == ogr.wkbMultiLineString
                            else []
                        )
                        for sub in subs:
                            n_p = sub.GetPointCount()
                            if n_p < 2:
                                continue
                            st_n = max(1, n_p // 16)
                            pts_n = [[round(float(sub.GetX(i)), 2), round(float(sub.GetY(i)), 2)] for i in range(0, n_p, st_n)]
                            last_n = [round(float(sub.GetX(n_p - 1)), 2), round(float(sub.GetY(n_p - 1)), 2)]
                            if pts_n[-1] != last_n:
                                pts_n.append(last_n)
                            net_lines.append(pts_n)
                    ds_v = None
            except Exception as exc:
                _LOGGER.debug("Lectura de red para mapa de isodistancias omitida: %s", exc)

        return basin_rings, mc_lines, net_lines

    def compute_width_function(self, n_stations: int = 28) -> list:
        """
        Calcula la Función de Ancho Hidrológica W(x) = dA/dx (Mesa & Mifflin, 1986;
        Rinaldo et al., 1991) directamente sobre el campo de distancias hidráulicas
        de flujo D8 del MDE (conservando exactamente el área total ∫W(x)dx = A),
        eliminando los dientes de sierra de las perpendiculares locales al cauce.
        Además prepara el payload compacto self._width_spatial_map para la lámina
        compuesta (Mapa de Isodistancias + Curva W(x)) del Informe HTML.
        """
        field = self._compute_flow_distance_field()
        if field is not None:
            finite_d_km = field["finite_d_m"] / 1000.0
            max_d_km = float(field["d_max_m"] / 1000.0)
            d_clipped = np.clip(finite_d_km, 0.0, max_d_km)
            cell_area_km2 = (float(field["dx"]) * float(field["dy"])) / 1_000_000.0
            area_total_km2 = float(d_clipped.size * cell_area_km2)
            # Escalar al área vectorial exacta de la cuenca si está disponible
            if self.basin_geom is not None:
                vec_area_km2 = float(self.basin_geom.GetArea()) / 1_000_000.0
                if vec_area_km2 > 0:
                    area_total_km2 = vec_area_km2

            nb = max(16, min(36, int(n_stations)))
            edges_km = np.linspace(0.0, max_d_km, nb + 1)
            bin_centers = 0.5 * (edges_km[:-1] + edges_km[1:])
            bin_w_km = float(edges_km[1] - edges_km[0])
            counts, _ = np.histogram(d_clipped, bins=edges_km)
            w_raw = (counts.astype(float) / max(float(d_clipped.size), 1.0)) * area_total_km2 / max(bin_w_km, 1e-6)

            # Suavizado gaussiano ligero conservando integral exacta = área de la cuenca
            k_idx = np.arange(-3, 4)
            kern = np.exp(-0.5 * (k_idx / 1.0) ** 2)
            kern /= kern.sum()
            w_smooth = np.convolve(np.pad(w_raw, 3, mode="edge"), kern, mode="valid")
            w_int = float(np.sum(w_smooth) * bin_w_km)
            if w_int > 1e-9:
                w_smooth = w_smooth * (area_total_km2 / w_int)

            mean_d_km = float(np.mean(d_clipped))
            pk_i = int(np.argmax(w_smooth))
            pk_d_km = float(bin_centers[pk_i])
            pk_w_km = float(w_smooth[pk_i])

            # Cuantizar grilla espacial a <= 120 px de lado para JSON ligero (~35 KB) y render limpio
            d_grid = field["dist_km_grid"]
            hs_grid = field["hillshade"]
            ny, nx = d_grid.shape
            step_g = max(1, int(math.ceil(max(ny, nx) / 120.0)))
            dg_s = d_grid[::step_g, ::step_g]
            hs_s = hs_grid[::step_g, ::step_g]
            dist_q = [
                [
                    -1 if not math.isfinite(float(v)) else int(round(min(1.0, max(0.0, float(v) / max_d_km)) * 1000))
                    for v in row
                ]
                for row in dg_s
            ]
            hs_q = [
                [
                    -1 if not math.isfinite(float(dv)) else int(round(min(1.0, max(0.0, float(hv))) * 255))
                    for dv, hv in zip(d_row, h_row)
                ]
                for d_row, h_row in zip(dg_s, hs_s)
            ]
            basin_rings, mc_lines, net_lines = self._extract_compact_spatial_vectors()
            pour_xy = [round(float(self.pour_x), 2), round(float(self.pour_y), 2)]
            if self._ordered_main_points:
                pour_xy = [
                    round(float(self._ordered_main_points[-1][0]), 2),
                    round(float(self._ordered_main_points[-1][1]), 2),
                ]

            self._width_spatial_map = {
                "available": True,
                "method": "dem_dijkstra_isodistance",
                "rows": int(dg_s.shape[0]),
                "cols": int(dg_s.shape[1]),
                "extent": [round(float(v), 2) for v in field["extent"]],
                "crs_epsg": field.get("crs_epsg"),
                "max_distance_km": round(max_d_km, 4),
                "mean_distance_km": round(mean_d_km, 4),
                "peak_distance_km": round(pk_d_km, 4),
                "peak_width_km": round(pk_w_km, 4),
                "area_km2": round(area_total_km2, 4),
                "bin_width_km": round(bin_w_km, 5),
                "bins_x_km": [round(float(v), 4) for v in bin_centers],
                "bins_w_km": [round(float(v), 4) for v in w_smooth],
                "dist_q": dist_q,
                "hillshade_q": hs_q,
                "pour_xy": pour_xy,
                "basin_rings": basin_rings,
                "main_channel_lines": mc_lines,
                "network_lines": net_lines,
            }

            return [
                {"distance_km": round(float(xv), 4), "width_km": round(float(wv), 4)}
                for xv, wv in zip(bin_centers, w_smooth)
            ]

        # Respaldo geométrico clásico (solo si no existe MDE o SciPy)
        if self._channel_graph is None or self._main_channel_result is None:
            return []

        ordered_points = self._ordered_main_points or self._channel_graph.main_channel_ordered_points(
            self._main_channel_result
        )
        if len(ordered_points) < 2:
            return []

        cum_dist = [0.0]
        for i in range(1, len(ordered_points)):
            x0, y0 = ordered_points[i - 1]
            x1, y1 = ordered_points[i]
            cum_dist.append(cum_dist[-1] + math.hypot(x1 - x0, y1 - y0))
        total_length = cum_dist[-1]
        if total_length <= 0:
            return []

        env = self.basin_geom.GetEnvelope()
        diagonal = math.hypot(env[1] - env[0], env[3] - env[2]) * 1.5
        # Eje global estable cabecera -> salida (evita rotaciones abruptas por meandros)
        gx_axis = ordered_points[-1][0] - ordered_points[0][0]
        gy_axis = ordered_points[-1][1] - ordered_points[0][1]
        g_norm = math.hypot(gx_axis, gy_axis)
        if g_norm <= 1e-6:
            return []
        px, py = -gy_axis / g_norm, gx_axis / g_norm

        stations = []
        for i in range(n_stations + 1):
            frac = i / n_stations
            x = ordered_points[0][0] + frac * gx_axis
            y = ordered_points[0][1] + frac * gy_axis
            perp_line = ogr.Geometry(ogr.wkbLineString)
            perp_line.AddPoint(x - px * diagonal, y - py * diagonal)
            perp_line.AddPoint(x + px * diagonal, y + py * diagonal)
            clipped = perp_line.Intersection(self.basin_geom)
            width_m = 0.0
            if clipped and not clipped.IsEmpty():
                geom_type = ogr.GT_Flatten(clipped.GetGeometryType())
                if geom_type == ogr.wkbLineString:
                    width_m = clipped.Length()
                elif geom_type == ogr.wkbMultiLineString:
                    width_m = sum(clipped.GetGeometryRef(j).Length() for j in range(clipped.GetGeometryCount()))
            dist_from_outlet_km = ((1.0 - frac) * g_norm) / 1000.0
            stations.append({"distance_km": dist_from_outlet_km, "width_km": width_m / 1000.0})

        stations.sort(key=lambda s: s["distance_km"])
        return stations

    def compute_time_area_histogram(self, n_bins: int = 25) -> dict:
        """
        Calcula el histograma real distancia–área (curva tiempo–área normalizada)
        directamente desde el MDE recortado de la cuenca para el Hidrograma
        Unitario Instantáneo de Clark (1945), reutilizando el campo D8 en caché.
        """
        field = self._compute_flow_distance_field()
        if field is None:
            return dict(self._flow_dist_cache or {"available": False, "source": "none"})

        finite_d = field["finite_d_m"]
        d_max = float(field["d_max_m"])
        t_norm = np.clip(finite_d / d_max, 0.0, 1.0)

        nb = max(10, int(n_bins))
        edges = np.linspace(0.0, 1.0, nb + 1)
        counts, _ = np.histogram(t_norm, bins=edges)
        inc_frac = (counts.astype(float) / float(finite_d.size)).tolist()
        cum_frac = [0.0]
        acc = 0.0
        for f in inc_frac:
            acc += f
            cum_frac.append(min(1.0, acc))
        cum_frac[-1] = 1.0

        return {
            "available": True,
            "source": "dem_dijkstra",
            "n_cells": int(finite_d.size),
            "n_bins": nb,
            "max_flow_distance_km": round(d_max / 1000.0, 3),
            "t_frac": [round(float(x), 5) for x in edges],
            "cum_area_frac": [round(float(x), 6) for x in cum_frac],
            "inc_area_frac": [round(float(x), 6) for x in inc_frac],
        }

    # =====================================================================
    # 3. RELIEVE, PENDIENTES (IGAC % Y GRADOS) Y CURVA HIPSOMÉTRICA
    # =====================================================================
    def _slope_metrics(self) -> tuple[Optional[float], Optional[float], list[dict]]:
        """
        Obtiene pendiente media en porcentaje (%), pendiente media en grados (°)
        y distribución porcentual de área por clases de pendiente IGAC.
        Reutiliza pendientes_cuenca_pct.tif cuando está disponible.
        """
        slope_arr = None
        temp_slope = None
        try:
            if self.slope_raster_path and os.path.isfile(self.slope_raster_path):
                ds = gdal.Open(self.slope_raster_path)
            else:
                temp_slope = os.path.join(self._temp_dir, "slope_temp.tif")
                opts = gdal.DEMProcessingOptions(computeEdges=True, slopeFormat="percent")
                ds = gdal.DEMProcessing(temp_slope, self.dem_path, "slope", options=opts)
            if ds is None:
                return None, None, []
            band = ds.GetRasterBand(1)
            nodata = band.GetNoDataValue()
            arr = band.ReadAsArray().astype(float)
            ds = None
            mask = np.isfinite(arr)
            if nodata is not None:
                mask &= arr != nodata
            mask &= arr >= 0.0
            slope_arr = arr[mask]
        finally:
            if temp_slope and os.path.exists(temp_slope):
                try:
                    os.remove(temp_slope)
                except OSError:
                    pass

        if slope_arr is None or slope_arr.size == 0:
            return None, None, []

        mean_pct = float(np.mean(slope_arr))
        deg_arr = np.degrees(np.arctan(slope_arr / 100.0))
        mean_deg = float(np.mean(deg_arr))

        n_tot = float(slope_arr.size)
        classes = []
        for idx, (label, lo, hi) in enumerate(IGAC_SLOPE_CLASSES):
            if idx == 0:
                cnt = int(np.count_nonzero((slope_arr >= lo) & (slope_arr <= hi)))
            else:
                cnt = int(np.count_nonzero((slope_arr > lo) & (slope_arr <= hi)))
            classes.append({
                "label": label,
                "min_pct": lo,
                "max_pct": None if hi >= 1e8 else hi,
                "percent": round(cnt / n_tot * 100.0, 2),
            })

        return mean_pct, mean_deg, classes

    def _hypsometric_curve(self, zmin: float, zmax: float, n_points: int = 25) -> list:
        if zmax is None or zmin is None or zmax <= zmin:
            return []
        ds = gdal.Open(self.dem_path)
        band = ds.GetRasterBand(1)
        nodata = band.GetNoDataValue()
        arr = band.ReadAsArray().astype(float)
        ds = None
        valid = arr[arr != nodata] if nodata is not None else arr.flatten()
        valid = valid[np.isfinite(valid)]
        if valid.size == 0:
            return []

        total_cells = valid.size
        curve = []
        for i in range(n_points):
            h_rel = 1.0 - (i / (n_points - 1))
            elev_threshold = zmin + h_rel * (zmax - zmin)
            area_above = int(np.count_nonzero(valid >= elev_threshold))
            curve.append({"relative_area": area_above / total_cells, "relative_elevation": h_rel})
        return curve

    @staticmethod
    def hypsometric_reference_curves(n_points: int = 41) -> dict[str, list[tuple[float, float]]]:
        """
        Curvas hipsométricas teóricas de referencia según el ciclo geomorfológico
        de Strahler (1952):
          - young  (HI = 0.75): fase juvenil / desequilibrio erosivo (convexa)
          - mature (HI = 0.50): fase de equilibrio / madurez (sigmoidal)
          - old    (HI = 0.25): fase senil / peneplanicie (cóncava)
        """
        xs = np.linspace(0.0, 1.0, int(n_points))
        young = [(float(x), float(1.0 - (x ** 3.0))) for x in xs]
        mature = [(float(x), float(0.5 * (1.0 + math.cos(math.pi * x)))) for x in xs]
        old = [(float(x), float((1.0 - x) ** 3.0)) for x in xs]
        return {"young": young, "mature": mature, "old": old}

    def compute_relief(self, basic: dict, main_channel: dict, network: Optional[dict] = None) -> dict:
        self._log("Calculando parámetros de relieve y pendientes...", 82)
        H = basic["elevation_max_m"] - basic["elevation_min_m"]
        slope_pct, slope_deg, slope_classes = self._slope_metrics()
        HI = ((basic["elevation_mean_m"] - basic["elevation_min_m"]) / H) if H else None
        A = basic.get("area_km2")
        Km = (basic["elevation_mean_m"] / A) if A else None
        # Coeficiente orográfico de Fournier (1960):
        #   - Forma clásica (m²/km²): Co_fournier = Z_media(m)² / A(km²)  [umbral Fournier: >= 6]
        #   - Forma adimensional:     Co          = Z_media(km)² / A(km²) [= Co_fournier * 1e-6]
        z_mean_m = float(basic["elevation_mean_m"])
        h_mean_rel_m = float(basic["elevation_mean_m"] - basic["elevation_min_m"])
        z_mean_km = z_mean_m / 1000.0
        h_mean_rel_km = h_mean_rel_m / 1000.0
        Co = ((z_mean_km ** 2) / A) if A else None
        Co_rel = ((h_mean_rel_km ** 2) / A) if A else None
        Co_fournier = ((z_mean_m ** 2) / A) if A else None
        Co_rel_fournier = ((h_mean_rel_m ** 2) / A) if A else None
        L_ref = basic.get("basin_length_km") or main_channel.get("length_km")
        Rh = (H / L_ref) if (L_ref and L_ref > 0) else None
        Dd = (network or {}).get("drainage_density_km_km2")
        Rn = ((H * Dd) / 1000.0) if (H is not None and Dd is not None) else None
        mnr = (H / (1000.0 * math.sqrt(A))) if (H is not None and A and A > 0) else None

        return {
            "relief_h_m": H,
            "mean_slope_percent": slope_pct,
            "mean_slope_degrees": slope_deg,
            "slope_classes_igac": slope_classes,
            "hypsometric_integral": HI,
            "massiveness_coefficient_m_km2": Km,
            "orographic_coefficient": Co,
            "orographic_coefficient_relative": Co_rel,
            "orographic_coefficient_fournier_m2_km2": Co_fournier,
            "orographic_coefficient_rel_fournier_m2_km2": Co_rel_fournier,
            "relief_ratio_m_per_km": Rh,
            "ruggedness_number_rn": Rn,
            "melton_ruggedness_mnr": mnr,
            "hypsometric_curve": self._hypsometric_curve(basic["elevation_min_m"], basic["elevation_max_m"]),
        }

    # =====================================================================
    # 4. FORMA Y FACTOR DE ASIMETRÍA (HARE & GARDNER, 1985)
    # =====================================================================
    def _compute_asymmetry_factor_af(self) -> Optional[float]:
        """
        Factor de Asimetría Af = 100 * (Ad / At) (Hare & Gardner, 1985).
        Evalúa cada píxel válido del MDE recortado frente al segmento más
        cercano del cauce principal (orientado de cabecera a salida) para
        determinar qué fracción del área cae a la margen derecha mirando
        aguas abajo (producto cruz 2D negativo).
        """
        pts = self._ordered_main_points
        if not pts or len(pts) < 2:
            return None

        ds = gdal.Open(self.dem_path)
        if ds is None:
            return None
        gt = ds.GetGeoTransform()
        band = ds.GetRasterBand(1)
        nodata = band.GetNoDataValue()
        arr = band.ReadAsArray().astype(float)
        ds = None

        valid_mask = np.isfinite(arr)
        if nodata is not None:
            valid_mask &= arr != nodata
        rows, cols = np.nonzero(valid_mask)
        if rows.size < 10:
            return None

        # Submuestreo uniforme si el ráster es muy grande (> 60 000 celdas)
        if rows.size > 60_000:
            step = max(1, rows.size // 60_000)
            rows = rows[::step]
            cols = cols[::step]

        px = gt[0] + (cols + 0.5) * gt[1]
        py = gt[3] + (rows + 0.5) * gt[5]

        # Simplificar polilínea del cauce principal a máx. 120 segmentos
        if len(pts) > 121:
            idx_sub = np.linspace(0, len(pts) - 1, 121).astype(int)
            ch_pts = np.array([pts[i] for i in idx_sub], dtype=float)
        else:
            ch_pts = np.array(pts, dtype=float)

        seg_a = ch_pts[:-1]  # (M, 2)
        seg_b = ch_pts[1:]   # (M, 2)
        seg_v = seg_b - seg_a
        seg_len2 = np.sum(seg_v ** 2, axis=1)
        valid_seg = seg_len2 > 1e-12
        seg_a = seg_a[valid_seg]
        seg_v = seg_v[valid_seg]
        seg_len2 = seg_len2[valid_seg]
        if seg_a.shape[0] == 0:
            return None

        # Procesar por bloques para controlar consumo de RAM
        right_count = 0
        total_count = px.size
        chunk = 4000
        for start in range(0, total_count, chunk):
            end = min(total_count, start + chunk)
            qx = px[start:end, None]  # (B, 1)
            qy = py[start:end, None]
            dx = qx - seg_a[:, 0][None, :]
            dy = qy - seg_a[:, 1][None, :]
            t = np.clip((dx * seg_v[:, 0][None, :] + dy * seg_v[:, 1][None, :]) / seg_len2[None, :], 0.0, 1.0)
            proj_x = seg_a[:, 0][None, :] + t * seg_v[:, 0][None, :]
            proj_y = seg_a[:, 1][None, :] + t * seg_v[:, 1][None, :]
            dist2 = (qx - proj_x) ** 2 + (qy - proj_y) ** 2
            best_j = np.argmin(dist2, axis=1)

            # Producto cruz v x (p - a): mirando en dirección v (cabecera -> salida),
            # lado derecho tiene cruz < 0 en coordenadas cartesianas estándar (X este, Y norte)
            bx = px[start:end] - seg_a[best_j, 0]
            by = py[start:end] - seg_a[best_j, 1]
            cross = seg_v[best_j, 0] * by - seg_v[best_j, 1] * bx
            right_count += int(np.count_nonzero(cross < 0.0))

        return round((right_count / float(total_count)) * 100.0, 2)

    def compute_shape(self, basic: dict, main_channel: dict) -> dict:
        self._log("Calculando parámetros de forma y asimetría...", 86)
        A = basic.get("area_km2")
        P = basic.get("perimeter_km")
        Lb = basic.get("basin_length_km") or main_channel.get("length_km")
        Lc = main_channel.get("length_km")

        # Constante exacta de Gravelius: 1 / (2 * sqrt(pi)) = 0.28209479
        Kc = (P / (2.0 * math.sqrt(math.pi * A))) if (A and P) else None
        Ff = (A / (Lb ** 2)) if (A and Lb) else None
        Re = ((2.0 / Lb) * math.sqrt(A / math.pi)) if (A and Lb) else None
        Rc = ((4.0 * math.pi * A) / (P ** 2)) if (A and P) else None
        W = (A / Lb) if (A and Lb) else None
        Ia = (Lb / W) if (Lb and W) else None
        Rf = (Lc / P) if (Lc and P) else None
        Af = self._compute_asymmetry_factor_af()

        l_max = l_min = None
        if A and P:
            half_p = P / 2.0
            discriminant = (half_p / 2.0) ** 2 - A
            if discriminant >= 0:
                root = math.sqrt(discriminant)
                l_max = half_p / 2.0 + root
                l_min = half_p / 2.0 - root

        return {
            "compactness_kc": Kc,
            "form_factor_ff": Ff,
            "elongation_ratio_re": Re,
            "circularity_ratio_rc": Rc,
            "mean_width_km": W,
            "elongation_index_ia": Ia,
            "asymmetry_factor_af": Af,
            "fitness_ratio_rf": Rf,
            "equivalent_rectangle_l_max_km": l_max,
            "equivalent_rectangle_l_min_km": l_min,
        }

    # =====================================================================
    # 5. RED HÍDRICA (CONTEO TOPOLÓGICO REAL DE CAUCES STRAHLER + HORTON)
    # =====================================================================
    @staticmethod
    def _count_strahler_streams(
        edges_info: list[tuple[int, tuple[float, float], tuple[float, float]]],
        snap_tol: float,
    ) -> dict[int, int]:
        """
        Reconstruye el conteo real de cauces continuos de Strahler (Nu) a partir
        de enlaces/segmentos elementales (p. ej. salida de SAGA Channel Network).

        Regla topológica exacta de Strahler (1952, 1964):
          Dos enlaces del mismo orden u que concurren en un nodo v pertenecen al
          MISMO cauce continuo de orden u si y solo si:
            1) exactamenete 2 enlaces de orden u inciden en v (unión con un
               tributario de orden menor < u), y
            2) NO existe ningún enlace incidente de orden > u en v (lo que
               indicaría que los dos cauces de orden u terminaron en v para dar
               origen a un cauce de orden u+1).
        """
        if not edges_info:
            return {}
        tol = max(float(snap_tol), 0.25)

        def _node_key(pt: tuple[float, float]) -> tuple[int, int]:
            return (int(round(pt[0] / tol)), int(round(pt[1] / tol)))

        orders_at_node: dict[tuple[int, int], set[int]] = defaultdict(set)
        edges_by_order: dict[int, list[int]] = defaultdict(list)
        edges_at_node_order: dict[tuple[int, tuple[int, int]], list[int]] = defaultdict(list)

        for idx, (ord_val, p0, p1) in enumerate(edges_info):
            k0 = _node_key(p0)
            k1 = _node_key(p1)
            orders_at_node[k0].add(ord_val)
            orders_at_node[k1].add(ord_val)
            edges_by_order[ord_val].append(idx)
            edges_at_node_order[(ord_val, k0)].append(idx)
            if k1 != k0:
                edges_at_node_order[(ord_val, k1)].append(idx)

        parent = {i: i for i in range(len(edges_info))}

        def _find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def _union(a: int, b: int) -> None:
            ra, rb = _find(a), _find(b)
            if ra != rb:
                parent[rb] = ra

        for (ord_val, node_k), incident in edges_at_node_order.items():
            if len(incident) == 2 and not any(o > ord_val for o in orders_at_node[node_k]):
                _union(incident[0], incident[1])

        counts: dict[int, int] = {}
        for ord_val, idxs in edges_by_order.items():
            roots = {_find(i) for i in idxs}
            counts[ord_val] = len(roots)
        return counts

    def compute_network(self, basic: dict) -> dict:
        self._log("Calculando parámetros de la red hídrica (topología Strahler)...", 89)
        ds = ogr.Open(self.network_shp_path)
        layer = ds.GetLayer(0)
        order_field = self._detect_order_field(layer)

        lengths_by_order = defaultdict(float)
        raw_links_by_order = defaultdict(int)
        edges_info: list[tuple[int, tuple[float, float], tuple[float, float]]] = []
        total_length_m = 0.0
        total_links = 0
        sinuosity_values = []

        for feature in layer:
            geom = feature.GetGeometryRef()
            if geom is None or geom.GetPointCount() < 2:
                continue
            length = geom.Length()
            total_length_m += length
            total_links += 1

            p0 = geom.GetPoint(0)
            p1 = geom.GetPoint(geom.GetPointCount() - 1)
            order_val = feature.GetField(order_field) if order_field else None
            if order_val is not None:
                o_int = int(order_val)
                lengths_by_order[o_int] += length
                raw_links_by_order[o_int] += 1
                edges_info.append((o_int, (float(p0[0]), float(p0[1])), (float(p1[0]), float(p1[1]))))

            straight = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
            if straight > 0:
                sinuosity_values.append(length / straight)

        ds = None

        counts_by_order = self._count_strahler_streams(edges_info, self.snap_tolerance)

        A = basic.get("area_km2")
        P = basic.get("perimeter_km")
        Lt_km = total_length_m / 1000.0
        Nu_total = sum(counts_by_order.values()) if counts_by_order else total_links
        Dd = (Lt_km / A) if A else None
        Fs = (Nu_total / A) if A else None
        Dt = (Nu_total / P) if P else None
        Id = (Fs / Dd) if (Fs is not None and Dd and Dd > 0) else None
        Lo = (1.0 / (2.0 * Dd)) if (Dd and Dd > 0) else None
        C = (1.0 / Dd) if (Dd and Dd > 0) else None
        If = (Dd * Fs) if (Dd is not None and Fs is not None) else None
        Lm = (Lt_km / Nu_total) if Nu_total > 0 else None

        # Densidad de confluencias desde la topología real del grafo (nodos grado >= 3)
        confluence_count = 0
        if self._channel_graph is not None:
            confluence_count = sum(
                1 for nbrs in self._channel_graph._adjacency.values() if len(nbrs) >= 3
            )
        confluence_density = (confluence_count / A) if (A and A > 0) else None

        orders_sorted = sorted(lengths_by_order.keys())
        Rb_values, RL_values = [], []
        mean_length_by_order = {}
        for o in orders_sorted:
            if counts_by_order.get(o, 0) > 0:
                mean_length_by_order[o] = (lengths_by_order[o] / 1000.0) / counts_by_order[o]
        for i in range(len(orders_sorted) - 1):
            o_lo, o_hi = orders_sorted[i], orders_sorted[i + 1]
            n_lo, n_hi = counts_by_order.get(o_lo, 0), counts_by_order.get(o_hi, 0)
            l_lo, l_hi = mean_length_by_order.get(o_lo), mean_length_by_order.get(o_hi)
            if n_hi:
                Rb_values.append(n_lo / n_hi)
            if l_lo and l_hi:
                RL_values.append(l_hi / l_lo)

        mean_rb = (sum(Rb_values) / len(Rb_values)) if Rb_values else None
        mean_rl = (sum(RL_values) / len(RL_values)) if RL_values else None
        # Coeficiente de almacenamiento morfométrico de Horton (1945): rho = RL / Rb
        horton_rho = (mean_rl / mean_rb) if (mean_rl is not None and mean_rb and mean_rb > 0) else None

        return {
            "basin_order": max(orders_sorted) if orders_sorted else None,
            "total_segments_nu": int(Nu_total),
            "raw_links_count": int(total_links),
            "segment_count_by_order": dict(counts_by_order),
            "raw_links_by_order": dict(raw_links_by_order),
            "length_km_by_order": {k: v / 1000.0 for k, v in lengths_by_order.items()},
            "mean_length_km_by_order": mean_length_by_order,
            "mean_stream_length_km": Lm,
            "total_length_km": Lt_km,
            "drainage_density_km_km2": Dd,
            "stream_frequency_per_km2": Fs,
            "drainage_texture_dt": Dt,
            "drainage_intensity_id": Id,
            "overland_flow_length_km": Lo,
            "channel_maintenance_constant_km2_km": C,
            "infiltration_number_if": If,
            "confluence_count": int(confluence_count),
            "confluence_density_per_km2": confluence_density,
            "bifurcation_ratios": Rb_values,
            "mean_bifurcation_ratio": mean_rb,
            "length_ratios": RL_values,
            "mean_length_ratio": mean_rl,
            "horton_storage_coef_rho": horton_rho,
            "mean_sinuosity": (sum(sinuosity_values) / len(sinuosity_values)) if sinuosity_values else None,
        }

    # =====================================================================
    # 6. TIEMPOS DE CONCENTRACIÓN (TODOS EN MINUTOS) + ALMACENAMIENTO CLARK
    # =====================================================================
    def _tc_kirpich_min(self, L_km, S_mm) -> Optional[float]:
        """Kirpich (1940) en MINUTOS: tc = 0.0078 * L_ft^0.77 * S^-0.385."""
        if not L_km or not S_mm or S_mm <= 0:
            return None
        L_ft = L_km * self.KM_TO_FT
        return 0.0078 * (L_ft ** 0.77) * (S_mm ** -0.385)

    def _tc_california_culverts_min(self, L_km, H_m) -> Optional[float]:
        """California Culverts Practice (1942) en MINUTOS: 60 * (11.9 * L_mi^3 / H_ft)^0.385."""
        if not L_km or not H_m or H_m <= 0:
            return None
        L_mi = L_km * self.KM_TO_MI
        H_ft = H_m * self.M_TO_FT
        return 60.0 * ((11.9 * (L_mi ** 3) / H_ft) ** 0.385)

    def _tc_temez_min(self, L_km, S_mm) -> Optional[float]:
        """Témez (1978, Instrucción 5.2-IC) convertido a MINUTOS: 60 * 0.3 * (L / S^0.25)^0.76."""
        if not L_km or not S_mm or S_mm <= 0:
            return None
        return 60.0 * 0.3 * ((L_km / (S_mm ** 0.25)) ** 0.76)

    def _tc_giandotti_min(self, A_km2, L_km, H_m) -> Optional[float]:
        """Giandotti (1934) convertido a MINUTOS: 60 * (4*sqrt(A) + 1.5*L) / (0.8*sqrt(H))."""
        if not A_km2 or not L_km or not H_m or H_m <= 0:
            return None
        return 60.0 * (4.0 * math.sqrt(A_km2) + 1.5 * L_km) / (0.8 * math.sqrt(H_m))

    def _tc_passini_min(self, A_km2, L_km, S_mm) -> Optional[float]:
        """Passini convertido a MINUTOS: 60 * 0.108 * (A*L)^(1/3) / sqrt(S)."""
        if not A_km2 or not L_km or not S_mm or S_mm <= 0:
            return None
        return 60.0 * 0.108 * ((A_km2 * L_km) ** (1.0 / 3.0)) / math.sqrt(S_mm)

    def _tc_bransby_williams_min(self, A_km2, L_km, S_mm) -> Optional[float]:
        """Bransby-Williams (1922) en MINUTOS: 21.3 * L_mi / (A_mi2^0.1 * S^0.2)."""
        if not A_km2 or not L_km or not S_mm or S_mm <= 0:
            return None
        L_mi = L_km * self.KM_TO_MI
        A_mi2 = A_km2 * self.KM2_TO_MI2
        return 21.3 * L_mi / ((A_mi2 ** 0.1) * (S_mm ** 0.2))

    def _tc_kerby_min(self, L_km, S_mm, retardance_coef: float = 0.4) -> Optional[float]:
        """Kerby (1959) en MINUTOS: 0.83 * (L_ft * n / sqrt(S))^0.467."""
        if not L_km or not S_mm or S_mm <= 0:
            return None
        L_ft = L_km * self.KM_TO_FT
        return 0.83 * ((L_ft * retardance_coef / math.sqrt(S_mm)) ** 0.467)

    def _tc_ventura_heras_min(self, A_km2, S_mm) -> Optional[float]:
        """
        Ventura-Heras (variante estándar de área sin calibración local,
        Ventura 1905 / Heras 1976; Vélez & Botero 2011) convertido a MINUTOS:
            Tc (h) = 0.1272 * sqrt(A_km2 / S_mm) -> Tc (min) = 7.632 * sqrt(A / S)
        """
        if not A_km2 or not S_mm or S_mm <= 0:
            return None
        return 60.0 * 0.1272 * (math.sqrt(A_km2) / math.sqrt(S_mm))

    def _tc_johnstone_cross_min(self, L_km, S_mm) -> Optional[float]:
        """
        Johnstone & Cross (1949, Elements of Applied Hydrology) convertido a MINUTOS:
            Tc (h) = 5.0 * (L_mi / sqrt(S_ft_per_mi))^0.5
        """
        if not L_km or not S_mm or S_mm <= 0:
            return None
        L_mi = L_km * self.KM_TO_MI
        S_ft_mi = S_mm * 5280.0
        return 60.0 * 5.0 * ((L_mi / math.sqrt(S_ft_mi)) ** 0.5)

    def _tc_clark_min(self, A_km2, S_mm) -> Optional[float]:
        """
        Clark (1945; Vélez & Botero 2011) convertido a MINUTOS:
            Tc (h) = 0.335 * (A_km2 / sqrt(S_mm))^0.593
        """
        if not A_km2 or not S_mm or S_mm <= 0:
            return None
        return 60.0 * 0.335 * ((A_km2 / math.sqrt(S_mm)) ** 0.593)

    def _tc_usda_scs_min(self, L_km, Y_pct, cn: float) -> Optional[float]:
        """
        USDA-SCS / NRCS Lag Method (Mockus, NEH Part 630 Cap. 15) convertido a MINUTOS:
            S_ret = 1000 / CN - 10 (pulgadas)
            t_L (h) = (L_ft^0.8 * (S_ret + 1)^0.7) / (1900 * Y_pct^0.5)
            Tc (min) = 60 * (t_L / 0.6)
        Solo se invoca cuando el usuario especifica explícitamente CN.
        """
        if not L_km or not Y_pct or Y_pct <= 0 or not cn or cn <= 0 or cn > 100:
            return None
        L_ft = L_km * self.KM_TO_FT
        S_ret = (1000.0 / float(cn)) - 10.0
        t_lag_hr = ((L_ft ** 0.8) * ((S_ret + 1.0) ** 0.7)) / (1900.0 * (Y_pct ** 0.5))
        return 60.0 * (t_lag_hr / 0.6)

    def compute_urban_hydraulics(self, main_channel: dict) -> Optional[dict]:
        """
        Ejecuta el análisis hidráulico urbano (Nivel 1 rápido o Nivel 2 red
        pluvial Excel/CSV/SWMM .inp) cuando el usuario selecciona régimen urbano
        en Paso 4. Si está activo el modo mixto/combinado sobre cauce D8, divide
        el cauce principal en el punto de descarga y estima el tiempo de tránsito
        en cauce abierto (Kirpich <= 1.5 km / Témez > 1.5 km / Manning).
        """
        cfg = self.urban_config or {}
        mode = str(cfg.get("mode") or "natural")
        if mode not in ("urban_level1", "urban_level2"):
            return None

        def _opt_float(key: str, default: Optional[float]) -> Optional[float]:
            v = cfg.get(key)
            if v is None:
                return default
            return float(v)

        def _opt_int(key: str, default: int) -> int:
            v = cfg.get(key)
            if v is None:
                return default
            return int(v)

        if mode == "urban_level1":
            self._log("Calculando hidráulica urbana — Nivel 1 (Manning + HEC-22)...", 80)
            line_source = str(cfg.get("line_source") or "").strip().lower()
            if not line_source:
                line_source = "manual" if bool(cfg.get("use_custom_length", False)) else "d8"

            line_geom = None
            use_custom_z = bool(cfg.get("use_custom_elevations", False))
            if line_source == "qgis_line":
                polylines = cfg.get("line_polylines") or []
                invert_depth_m = float(
                    _opt_float("invert_depth_m", 1.50)
                    if cfg.get("invert_depth_m") is not None
                    else 1.50
                )
                target_xy = (
                    (float(cfg["discharge_x"]), float(cfg["discharge_y"]))
                    if (
                        cfg.get("combined_enabled")
                        and cfg.get("discharge_x") is not None
                        and cfg.get("discharge_y") is not None
                    )
                    else (float(self.pour_x), float(self.pour_y))
                )
                line_geom = extract_urban_line_geometry(
                    polylines,
                    self.dem_path,
                    invert_depth_m=invert_depth_m,
                    target_xy=target_xy,
                )
                length_m = float(line_geom["length_m"])
                ch_src = "capa_linea_qgis"
                if use_custom_z and cfg.get("z_start_m") is not None and cfg.get("z_end_m") is not None:
                    z_start = float(cfg["z_start_m"])
                    z_end = float(cfg["z_end_m"])
                    slope_pct = cfg.get("slope_pct")
                else:
                    z_start = float(line_geom["z_invert_start_m"])
                    z_end = float(line_geom["z_invert_end_m"])
                    slope_pct = float(line_geom["slope_pct"])
            else:
                raw_len = cfg.get("length_m")
                if line_source == "manual" and raw_len is not None and float(raw_len) > 0.0:
                    length_m = float(raw_len)
                    ch_src = "longitud_manual"
                else:
                    length_m = float(main_channel.get("length_m") or 0.0)
                    ch_src = "cauce_d8"

                if use_custom_z and cfg.get("z_start_m") is not None and cfg.get("z_end_m") is not None:
                    z_start = float(cfg["z_start_m"])
                    z_end = float(cfg["z_end_m"])
                else:
                    z_start = main_channel.get("elevation_headwater_m")
                    z_end = main_channel.get("elevation_outlet_m")

                slope_pct = cfg.get("slope_pct")
                if slope_pct is None and main_channel.get("slope_ts_pct"):
                    slope_pct = float(main_channel["slope_ts_pct"])

            sec_type = str(cfg.get("section_type") or "circular")
            res = compute_urban_level1(
                length_m=length_m,
                z_start_m=z_start,
                z_end_m=z_end,
                slope_pct=slope_pct,
                section_type=sec_type,
                diameter_m=_opt_float("diameter_m", 0.60 if sec_type == "circular" else None),
                width_m=_opt_float("width_m", None),
                height_m=_opt_float("height_m", None),
                side_slope_z=float(_opt_float("side_slope_z", 1.0) or 1.0),
                manning_n=float(_opt_float("manning_n", 0.013) or 0.013),
                material=str(cfg.get("material") or "concreto"),
                fill_ratio=float(_opt_float("fill_ratio", 0.80) or 0.80),
                t_entry_min=float(_opt_float("t_entry_min", 10.0) if cfg.get("t_entry_min") is not None else 10.0),
                n_manholes=_opt_int("n_manholes", 0),
                k_manhole_avg=float(_opt_float("k_manhole_avg", 0.50) if cfg.get("k_manhole_avg") is not None else 0.50),
                channel_source=ch_src,
            )
            if line_geom is not None:
                res["qgis_line_geometry"] = {
                    "layer_name": str(cfg.get("line_layer_name") or ""),
                    "invert_depth_m": line_geom["invert_depth_m"],
                    "z_surface_start_m": line_geom["z_surface_start_m"],
                    "z_surface_end_m": line_geom["z_surface_end_m"],
                    "z_invert_start_m": line_geom["z_invert_start_m"],
                    "z_invert_end_m": line_geom["z_invert_end_m"],
                    "n_segments": line_geom["n_segments"],
                }
        else:
            # Nivel 2: red pluvial detallada desde Excel (.xlsx) / CSV (.csv) / EPA SWMM (.inp)
            self._log("Calculando hidráulica urbana — Nivel 2 (red pluvial por tramos)...", 80)
            reaches_in = cfg.get("reaches")
            file_path = str(cfg.get("network_file") or "").strip()
            if not reaches_in:
                if not file_path:
                    raise ValueError(
                        "Modo Urbano Nivel 2 requiere cargar un archivo Excel (.xlsx), CSV (.csv) "
                        "o modelo EPA SWMM (.inp) con la red pluvial."
                    )
                reaches_in = load_urban_network_table(file_path)

            res = compute_urban_level2(
                reaches_in,
                default_t_entry_min=float(_opt_float("t_entry_min", 10.0) if cfg.get("t_entry_min") is not None else 10.0),
                outlet_node=cfg.get("outlet_node") or None,
                source_file=file_path,
            )

        # Acoplamiento combinado / mixto con el cauce principal D8 (si el usuario ubicó punto de descarga)
        if (
            bool(cfg.get("combined_enabled", False))
            and cfg.get("discharge_x") is not None
            and cfg.get("discharge_y") is not None
        ):
            ordered_pts = self._ordered_main_points or []
            if len(ordered_pts) >= 2:
                self._log("Dividiendo cauce principal D8 en el punto de descarga pluvial...", 84)
                split_res = split_main_channel_at_point(
                    ordered_pts,
                    main_channel.get("longitudinal_profile") or [],
                    (float(cfg["discharge_x"]), float(cfg["discharge_y"])),
                    combined_mode=str(cfg.get("combined_mode") or "urban_to_channel"),
                    channel_method=str(cfg.get("channel_method") or "auto"),
                    channel_n=float(_opt_float("channel_n", 0.035) or 0.035),
                    channel_width_m=float(_opt_float("channel_width_m", 3.0) or 3.0),
                    channel_depth_m=float(_opt_float("channel_depth_m", 0.80) or 0.80),
                    urban_length_m=float(res.get("total_length_m") or 0.0),
                )
                tc_net = float(res["tc_urban_min"])
                t_ch = float(split_res["channel_travel_time_min"])
                tc_comb = round(tc_net + t_ch, 2)
                res["combined_channel"] = split_res
                res["tc_network_only_min"] = round(tc_net, 2)
                res["channel_travel_time_min"] = round(t_ch, 2)
                res["tc_combined_min"] = tc_comb
                res["lag_channel_min"] = round(t_ch, 2)
                if split_res.get("topology") == "series_urban":
                    res["tc_urban_min"] = tc_comb
                if split_res.get("warnings"):
                    res.setdefault("warnings", []).extend(split_res["warnings"])

        return res

    def compute_time_of_concentration(
        self,
        basic: dict,
        main_channel: dict,
        relief: Optional[dict] = None,
        urban_hydraulics: Optional[dict] = None,
    ) -> dict:
        self._log("Calculando tiempos de concentración (en minutos)...", 92)

        A = basic.get("area_km2")
        L = main_channel.get("length_km")
        S = (
            main_channel.get("slope_ts_mm")
            or main_channel.get("slope_10_85_mm")
            or main_channel.get("slope_simple_mm")
        )
        Y_pct = (relief or {}).get("mean_slope_percent") or (S * 100.0 if S else None)
        H_channel = main_channel.get("relief_channel_m")
        z_outlet = main_channel.get("elevation_outlet_m") or basic.get("elevation_min_m")
        z_mean = basic.get("elevation_mean_m")
        H_giandotti = (z_mean - z_outlet) if (z_mean is not None and z_outlet is not None) else None

        # Validación física de dominio por escala (A, L) y pendiente de cauce (S)
        # Evita que fórmulas de microcuenca (Kirpich/SCS) o sensibles a S^-0.5 (Passini/Ventura/Clark)
        # contaminen la mediana/media en macrocuencas o ríos de llanura (S < 0.003 m/m).
        a_val = float(A) if A is not None else 0.0
        s_val = float(S) if S is not None else 0.0

        kirpich_ok = bool(A is not None and a_val <= 50.0 and (S is None or s_val >= 0.001))
        calif_ok = bool(A is not None and a_val <= 50.0 and (S is None or s_val >= 0.002))
        temez_ok = bool(A is not None and a_val <= 5000.0)
        giandotti_ok = bool(A is not None and a_val >= 25.0)
        passini_ok = bool(A is not None and a_val <= 500.0 and s_val >= 0.003)
        bw_ok = bool(A is not None and a_val <= 5000.0)
        kerby_ok = bool(L is not None and L <= 0.365)
        vh_ok = bool(A is not None and a_val <= 250.0 and s_val >= 0.003)
        jc_ok = bool(A is not None and 65.0 <= a_val <= 4200.0)
        clark_ok = bool(A is not None and a_val <= 500.0 and s_val >= 0.003)
        scs_ok = bool(A is not None and a_val <= 25.0)

        raw = [
            (
                "Kirpich (1940)",
                self._tc_kirpich_min(L, S),
                kirpich_ok,
                "" if kirpich_ok else "Fuera de dominio (cuencas pequeñas A ≤ 50 km² y S ≥ 0.1 %)",
            ),
            (
                "California Culverts Practice (1942)",
                self._tc_california_culverts_min(L, H_channel),
                calif_ok,
                "" if calif_ok else "Fuera de dominio (cuencas pequeñas de montaña A ≤ 50 km², S ≥ 0.2 %)",
            ),
            (
                "Témez (1978)",
                self._tc_temez_min(L, S),
                temez_ok,
                "" if temez_ok else "Fuera de dominio (A > 5000 km²)",
            ),
            (
                "Giandotti (1934)",
                self._tc_giandotti_min(A, L, H_giandotti),
                giandotti_ok,
                "" if giandotti_ok else "Fuera de dominio (cuencas medianas/grandes A ≥ 25 km²)",
            ),
            (
                "Passini",
                self._tc_passini_min(A, L, S),
                passini_ok,
                "" if passini_ok else "Fuera de dominio (requiere A ≤ 500 km² y S ≥ 0.3 %; diverge en llanuras)",
            ),
            (
                "Bransby-Williams (1922)",
                self._tc_bransby_williams_min(A, L, S),
                bw_ok,
                "" if bw_ok else "Fuera de dominio (A > 5000 km²)",
            ),
            (
                "Kerby (1959)",
                self._tc_kerby_min(L, S),
                kerby_ok,
                "" if kerby_ok else "Fuera de dominio (flujo superficial L ≤ 0.365 km)",
            ),
            (
                "Ventura-Heras (Área)",
                self._tc_ventura_heras_min(A, S),
                vh_ok,
                "" if vh_ok else "Fuera de dominio (requiere A ≤ 250 km² y S ≥ 0.3 %; diverge en llanuras)",
            ),
            (
                "Johnstone-Cross (1949)",
                self._tc_johnstone_cross_min(L, S),
                jc_ok,
                "" if jc_ok else "Fuera de dominio (calibrado para 65–4200 km²)",
            ),
            (
                "Clark (1945)",
                self._tc_clark_min(A, S),
                clark_ok,
                "" if clark_ok else "Fuera de dominio (requiere A ≤ 500 km² y S ≥ 0.3 %; diverge en llanuras)",
            ),
        ]

        # USDA-SCS solo se calcula y reporta si el usuario suministró CN
        if self.curve_number is not None:
            raw.append(
                (
                    f"USDA-SCS Lag (CN={self.curve_number:.0f})",
                    self._tc_usda_scs_min(L, Y_pct, self.curve_number),
                    scs_ok,
                    "" if scs_ok else "Fuera de dominio (NRCS NEH-630 Cap. 15: cuencas rurales A ≤ 25 km²)",
                )
            )

        methods = []
        for name, minutes, in_dom, dom_note in raw:
            if minutes is None or not math.isfinite(minutes) or minutes <= 0.0:
                continue
            methods.append({
                "method": name,
                "value": round(float(minutes), 2),
                "unit": "min",
                "minutes": float(minutes),
                "in_domain": bool(in_dom),
                "domain_note": dom_note,
            })

        # Calcular mediana y promedio empíricos de referencia (antes de anteponer el método urbano)
        empirical_ref_vals = sorted(m["minutes"] for m in methods if m.get("in_domain", True))
        if not empirical_ref_vals and methods:
            empirical_ref_vals = sorted(m["minutes"] for m in methods)

        urban_tc_min: Optional[float] = None
        is_parallel_mixed = False
        if urban_hydraulics and urban_hydraulics.get("enabled") and urban_hydraulics.get("tc_urban_min"):
            urban_tc_min = float(urban_hydraulics["tc_urban_min"])
            comb = urban_hydraulics.get("combined_channel") or {}
            is_parallel_mixed = (comb.get("topology") == "parallel_mixed")
            lvl_tag = (
                "Hidráulica Urbana — Nivel 2 (Red Pluvial Crítica)"
                if urban_hydraulics.get("mode") == "urban_level2"
                else "Hidráulica Urbana — Nivel 1 (Manning + HEC-22)"
            )
            if is_parallel_mixed:
                note_u = (
                    f"Rama urbana en paralelo (te={urban_hydraulics['t_entry_min']:.1f} + "
                    f"red={urban_hydraulics['t_travel_min']:.2f} min; desfase cauce Δt={comb.get('channel_travel_time_min', 0.0):.2f} min → "
                    f"usar Hidrograma Compuesto Mixto en Paso 6)"
                )
            elif comb.get("topology") == "series_urban":
                note_u = (
                    f"Adoptado en serie (red={urban_hydraulics.get('tc_network_only_min', urban_tc_min):.2f} + "
                    f"cauce={comb.get('channel_travel_time_min', 0.0):.2f} min; V_red={urban_hydraulics['mean_velocity_ms']:.2f} m/s)"
                )
            else:
                note_u = (
                    f"Adoptado (te={urban_hydraulics['t_entry_min']:.1f} min + "
                    f"tránsito={urban_hydraulics['t_travel_min']:.2f} min; "
                    f"V={urban_hydraulics['mean_velocity_ms']:.2f} m/s)"
                )
            methods.insert(0, {
                "method": lvl_tag,
                "value": round(urban_tc_min, 2),
                "unit": "min",
                "minutes": urban_tc_min,
                "in_domain": True,
                "is_urban_adopted": not is_parallel_mixed,
                "domain_note": note_u,
            })

        summary = None
        storage_coef_min = None
        if empirical_ref_vals or urban_tc_min is not None:
            ref_vals = empirical_ref_vals if empirical_ref_vals else [urban_tc_min]
            n_ref = len(ref_vals)
            median_min = (
                ref_vals[n_ref // 2]
                if n_ref % 2 == 1
                else 0.5 * (ref_vals[n_ref // 2 - 1] + ref_vals[n_ref // 2])
            )
            if is_parallel_mixed:
                adopted_tc = median_min
                adopted_src = "mixed_parallel"
            elif urban_tc_min is not None:
                adopted_tc = urban_tc_min
                adopted_src = str(urban_hydraulics.get("mode"))
            else:
                adopted_tc = median_min
                adopted_src = "empirical_median"
            # Coeficiente de almacenamiento preliminar de Clark (R/(Tc+R)=0.60 -> R=1.5*Tc)
            storage_coef_min = 1.5 * adopted_tc
            out_dom_names = [m["method"] for m in methods if not m.get("in_domain", True)]
            summary = {
                "mean_minutes": sum(ref_vals) / n_ref,
                "median_minutes": median_min,
                "urban_tc_minutes": urban_tc_min,
                "adopted_tc_minutes": adopted_tc,
                "adopted_source": adopted_src,
                "min_minutes": ref_vals[0],
                "max_minutes": ref_vals[-1],
                "in_domain_count": len(empirical_ref_vals),
                "total_count": len(methods),
                "out_of_domain_methods": out_dom_names,
                "storage_coefficient_clark_min": storage_coef_min,
                "cn_used": self.curve_number,
            }

        return {
            "methods": methods,
            "summary": summary,
            "storage_coefficient_clark_min": storage_coef_min,
        }

    # =====================================================================
    # 7. CURVA DE ÁREA UMBRAL (S–A) Y SENSIBILIDAD DE RED (Dd vs Au)
    # =====================================================================
    def compute_threshold_area_curve(self, basic: dict, n_bins: Optional[int] = None) -> dict:
        """
        Calcula la Curva de Área Umbral Pendiente–Área Acumulada (S–A log–log)
        según Montgomery & Dietrich (1988, 1992), Tarboton et al. (1991) y
        Flint (1974), más el complemento de sensibilidad de red Dd(Au).

        Motor de seguridad adaptativo a escala y resolución del MDE:
          1. Número de intervalos y conteo mínimo por bin ajustados al rango
             logarítmico efectivo (descartando la cola extrema > 70 % A).
          2. Ventana física acotada por tamaño de píxel y área de cuenca:
             [max(10 celdas, 0.05 ha), min(15 % A, max(50 ha, 600 celdas))]
             evitando que MDEs gruesos o terrazas desplacen Au a miles de ha.
          3. Suavizado gaussiano reforzado anti-multipico + candado físico de
             concavidad de Flint (θ > 0 obligatorio). Si el MDE no resuelve el
             rollover (inicio de cauce subpíxel), usa el codo de sensibilidad
             Dd(Au) y nunca reporta θ negativo.
        """
        if not self.flow_accum_raster_path or not os.path.isfile(self.flow_accum_raster_path):
            return {"available": False, "note": "Sin ráster de acumulación de flujo recortado."}

        self._log("Calculando curva de área umbral (S–A) y sensibilidad de red (Dd)...", 95)
        temp_slope = None
        try:
            ref_ds = gdal.Open(self.dem_path)
            if ref_ds is None:
                return {"available": False, "note": "No se pudo abrir el MDE de referencia."}
            gt = ref_ds.GetGeoTransform()
            nx, ny = ref_ds.RasterXSize, ref_ds.RasterYSize
            wkt = ref_ds.GetProjection()
            px_w, px_h = abs(float(gt[1])), abs(float(gt[5]))
            cell_area_m2 = max(px_w * px_h, 1.0)
            mean_step_m = 0.5 * (px_w + px_h) * 1.12  # corrección D8 pasos ortogonales/diagonales
            bounds = (gt[0], gt[3] + ny * gt[5], gt[0] + nx * gt[1], gt[3])
            ref_ds = None

            def _read_aligned(path: str) -> tuple[np.ndarray, Optional[float]]:
                ds_in = gdal.Open(path)
                if ds_in is None:
                    raise FileNotFoundError(f"No se pudo abrir {path}")
                if ds_in.RasterXSize == nx and ds_in.RasterYSize == ny:
                    b = ds_in.GetRasterBand(1)
                    nd = b.GetNoDataValue()
                    a = b.ReadAsArray().astype(float)
                    ds_in = None
                    return a, nd
                ds_in = None
                w_opts = gdal.WarpOptions(
                    format="MEM",
                    outputBounds=bounds,
                    width=nx,
                    height=ny,
                    dstSRS=wkt,
                    resampleAlg="bilinear",
                    dstNodata=-9999.0,
                )
                w_ds = gdal.Warp("", path, options=w_opts)
                b = w_ds.GetRasterBand(1)
                nd = b.GetNoDataValue()
                a = b.ReadAsArray().astype(float)
                w_ds = None
                return a, nd

            acc_arr, acc_nd = _read_aligned(self.flow_accum_raster_path)

            slope_path = self.slope_raster_path
            if not slope_path or not os.path.isfile(slope_path):
                temp_slope = os.path.join(self._temp_dir, "slope_sa_temp.tif")
                opts = gdal.DEMProcessingOptions(computeEdges=True, slopeFormat="percent")
                sds = gdal.DEMProcessing(temp_slope, self.dem_path, "slope", options=opts)
                sds = None
                slope_path = temp_slope
            slp_arr, slp_nd = _read_aligned(slope_path)
        finally:
            if temp_slope and os.path.exists(temp_slope):
                try:
                    os.remove(temp_slope)
                except OSError:
                    pass

        mask = np.isfinite(acc_arr) & np.isfinite(slp_arr)
        if acc_nd is not None:
            mask &= acc_arr != acc_nd
        if slp_nd is not None:
            mask &= slp_arr != slp_nd
        mask &= (acc_arr > 0.0) & (slp_arr >= 0.0)

        a_raw = acc_arr[mask]
        s_pct = slp_arr[mask]
        if a_raw.size < 30:
            return {"available": False, "note": "Muy pocas celdas válidas para construir la curva S–A."}

        # Detectar si acumulación de SAGA viene en m² o en número de celdas
        basin_area_km2 = float(basic.get("area_km2") or (a_raw.size * cell_area_m2 / 1e6))
        a_max_raw = float(np.max(a_raw))
        a_p05_raw = float(np.percentile(a_raw, 5))
        if cell_area_m2 > 2.0 and a_max_raw <= 1.5 * a_raw.size and a_p05_raw < 0.5 * cell_area_m2:
            a_m2 = a_raw * cell_area_m2
        else:
            a_m2 = a_raw

        a_km2 = a_m2 / 1_000_000.0
        s_mm = np.maximum(s_pct / 100.0, 1e-4)

        log_a = np.log10(a_km2)
        log_s = np.log10(s_mm)

        # 1) Log-binning adaptativo con poda de cola extrema (> 70 % A en cuencas grandes)
        lo_a = float(np.min(log_a))
        hi_a_raw = float(np.max(log_a))
        hi_a = float(np.percentile(log_a, 99.95)) if a_km2.size > 500 else hi_a_raw
        if hi_a - lo_a < 0.3:
            hi_a = hi_a_raw
        if hi_a - lo_a < 0.3:
            return {"available": False, "note": "Rango insuficiente de área acumulada para curva S–A."}

        eff_bins = (
            int(n_bins)
            if n_bins is not None
            else max(12, min(26, int(round(6.5 * (hi_a - lo_a)))))
        )
        edges = np.linspace(lo_a, hi_a, eff_bins + 1)
        min_bin_cnt = max(8, min(40, int(a_raw.size * 0.001)))
        tail_relax_x = hi_a - 1.35
        bins_data = []
        bx_list, by_list, bn_list = [], [], []
        for i in range(len(edges) - 1):
            if i == len(edges) - 2:
                m_bin = (log_a >= edges[i]) & (log_a <= edges[i + 1])
            else:
                m_bin = (log_a >= edges[i]) & (log_a < edges[i + 1])
            cnt = int(np.count_nonzero(m_bin))
            req_cnt = 5 if edges[i] >= tail_relax_x else min_bin_cnt
            if cnt < req_cnt:
                continue
            la_mean = float(np.mean(log_a[m_bin]))
            ls_med = float(np.median(log_s[m_bin]))
            p25 = float(np.percentile(s_mm[m_bin], 25))
            p75 = float(np.percentile(s_mm[m_bin], 75))
            a_val_km2 = 10.0 ** la_mean
            bins_data.append({
                "area_km2": round(a_val_km2, 6),
                "area_ha": round(a_val_km2 * 100.0, 4),
                "slope_mm": round(10.0 ** ls_med, 5),
                "slope_p25": round(p25, 5),
                "slope_p75": round(p75, 5),
                "pixel_count": cnt,
            })
            bx_list.append(la_mean)
            by_list.append(ls_med)
            bn_list.append(cnt)

        # Relajar mínimo si quedaron pocos bins (cuencas muy pequeñas)
        if len(bx_list) < 6 and min_bin_cnt > 5:
            bins_data, bx_list, by_list, bn_list = [], [], [], []
            for i in range(len(edges) - 1):
                m_bin = (
                    (log_a >= edges[i]) & (log_a <= edges[i + 1])
                    if i == len(edges) - 2
                    else (log_a >= edges[i]) & (log_a < edges[i + 1])
                )
                cnt = int(np.count_nonzero(m_bin))
                if cnt < 5:
                    continue
                la_mean = float(np.mean(log_a[m_bin]))
                ls_med = float(np.median(log_s[m_bin]))
                p25 = float(np.percentile(s_mm[m_bin], 25))
                p75 = float(np.percentile(s_mm[m_bin], 75))
                a_val_km2 = 10.0 ** la_mean
                bins_data.append({
                    "area_km2": round(a_val_km2, 6),
                    "area_ha": round(a_val_km2 * 100.0, 4),
                    "slope_mm": round(10.0 ** ls_med, 5),
                    "slope_p25": round(p25, 5),
                    "slope_p75": round(p75, 5),
                    "pixel_count": cnt,
                })
                bx_list.append(la_mean)
                by_list.append(ls_med)
                bn_list.append(cnt)

        if len(bx_list) < 6:
            return {"available": False, "note": "Insuficientes intervalos logarítmicos poblados."}

        bx = np.array(bx_list, dtype=float)
        by = np.array(by_list, dtype=float)
        bn = np.array(bn_list, dtype=float)

        # 2) Suavizado gaussiano reforzado anti-multipico en espacio log-A
        dx_med = float(np.median(np.diff(bx))) if len(bx) > 1 else 0.15
        sigma_x = max(1.50 * dx_med, 0.16)
        w_sample = np.log1p(bn)
        by_smooth = np.empty_like(by)
        for i in range(len(bx)):
            kern = np.exp(-0.5 * ((bx - bx[i]) / sigma_x) ** 2) * w_sample
            by_smooth[i] = float(np.sum(kern * by) / np.sum(kern))
        for i, item in enumerate(bins_data):
            item["slope_smooth_mm"] = round(float(10.0 ** by_smooth[i]), 5)

        # 3) Ventana física acotada por escala de cuenca y tamaño de píxel del MDE:
        #    Prioridad 1: >= 10 celdas (evita ruido de divisoria en MDEs finos).
        #    Prioridad 2 (solo si no existe quiebre >= 10 celdas en MDE grueso >= 20 m):
        #    inspeccionar picos locales desde 3 celdas con descenso fluvial local verificado.
        cell_side_m = 0.5 * (px_w + px_h)
        min_cells_split = 10
        min_area_split_km2 = max((min_cells_split * cell_area_m2) / 1_000_000.0, 0.0005)
        cap_by_res_km2 = max(0.50, (600.0 * cell_area_m2) / 1_000_000.0)
        max_area_split_km2 = min(basin_area_km2 * 0.15, cap_by_res_km2)
        if max_area_split_km2 < min_area_split_km2 * 3.0:
            max_area_split_km2 = min(basin_area_km2 * 0.35, min_area_split_km2 * 3.0)
        if max_area_split_km2 <= min_area_split_km2:
            max_area_split_km2 = max(min_area_split_km2 * 2.0, basin_area_km2 * 0.20)
        min_log_a_split = math.log10(min_area_split_km2)
        max_log_a_split = math.log10(max_area_split_km2)

        # Limitar el ajuste fluvial a bins por debajo del 70 % de A (evita cola plana extrema)
        tail_cap_log = math.log10(max(basin_area_km2 * 0.70, max_area_split_km2 * 2.0))
        fit_mask = bx <= tail_cap_log
        if int(np.count_nonzero(fit_mask)) < 6:
            fit_mask = np.ones_like(bx, dtype=bool)
        bx_fit = bx[fit_mask]
        by_fit = by_smooth[fit_mask]
        bn_fit = bn[fit_mask]

        valid_k = [
            k for k in range(1, len(bx_fit) - 2)
            if min_log_a_split <= bx_fit[k] <= max_log_a_split
        ]
        if not valid_k:
            mid_log = 0.5 * (min_log_a_split + max_log_a_split)
            cands = [k for k in range(1, len(bx_fit) - 2) if bx_fit[k] >= min_log_a_split]
            if cands:
                valid_k = [min(cands, key=lambda idx: abs(float(bx_fit[idx]) - mid_log))]
            else:
                valid_k = [max(1, len(bx_fit) // 3)]

        # 4) Regresión segmentada continua con candado estricto de concavidad Flint (θ > 0)
        #    Evaluación LOCAL de la rama fluvial (1.8 décadas tras el quiebre) para que
        #    planicies aluviales extensas aguas abajo no anulen el descenso real de cabecera.
        w_fit = np.sqrt(bn_fit)
        sw = np.sqrt(w_fit)

        def _search_segmented(require_rollover: bool, cand_indices: list[int], local_decades: float = 1.8):
            best_k = None
            best_wrss = float("inf")
            best_p = None
            total_span = float(bx_fit[-1] - bx_fit[0]) if len(bx_fit) >= 2 else 0.0
            min_right_decades = 0.65 if total_span >= 1.8 else 0.30
            for k in cand_indices:
                xk = bx_fit[k]
                # Exigir suficientes bins y recorrido mínimo aguas abajo para evitar
                # anclarse en knickpoints/escarpes urbanos en los últimos 2–3 puntos.
                right_all = bx_fit >= xk
                if int(np.count_nonzero(right_all)) < 4:
                    continue
                if float(bx_fit[-1] - xk) < min_right_decades:
                    continue
                # Si antes de k ya existe un descenso fluvial limpio y prolongado
                # seguido de un repunte local (knickpoint urbano en MDE fino),
                # no tomar ese segundo pico tardío como inicio de cauces.
                if k >= 3:
                    prev_m = bx_fit <= xk
                    if int(np.count_nonzero(prev_m)) >= 4 and float(xk - bx_fit[0]) >= 1.0:
                        xp = bx_fit[prev_m]
                        yp = by_fit[prev_m]
                        pk_prev = int(np.argmax(yp))
                        if pk_prev < len(yp) - 2 and float(xk - xp[pk_prev]) >= 0.70:
                            # Si el pico anterior es claramente más alto y hubo valle antes de k
                            if float(yp[pk_prev]) > float(by_fit[k]) + 0.06 and float(np.min(yp[pk_prev:])) < float(by_fit[k]) - 0.015:
                                continue

                loc_mask = bx_fit <= (xk + local_decades)
                if int(np.count_nonzero(loc_mask & (bx_fit >= xk))) < 4:
                    loc_mask = np.ones_like(bx_fit, dtype=bool)
                xl = bx_fit[loc_mask]
                yl = by_fit[loc_mask]
                wl = w_fit[loc_mask]
                swl = sw[loc_mask]
                u1 = np.minimum(xl - xk, 0.0)
                u2 = np.maximum(xl - xk, 0.0)
                X = np.column_stack([np.ones_like(xl), u1, u2])
                Xw = X * swl[:, None]
                yw = yl * swl
                coef, _, _, _ = np.linalg.lstsq(Xw, yw, rcond=None)
                c0, m1, m2 = float(coef[0]), float(coef[1]), float(coef[2])
                theta_cand = -m2
                if require_rollover:
                    if m1 < -0.02 or not (0.18 <= theta_cand <= 1.25):
                        continue
                else:
                    if not (0.22 <= theta_cand <= 1.35) or m2 >= (m1 - 0.08):
                        continue
                pred = X @ coef
                fluv_m = xl >= xk
                y_fluv = yl[fluv_m]
                p_fluv = pred[fluv_m]
                ss_tot = float(np.sum((y_fluv - np.mean(y_fluv)) ** 2))
                ss_res = float(np.sum((y_fluv - p_fluv) ** 2))
                r2_f = (1.0 - ss_res / ss_tot) if ss_tot > 1e-12 else 0.0
                if not require_rollover and r2_f < 0.45:
                    continue
                wrss = float(np.sum(wl * ((yl - pred) ** 2))) / max(float(np.sum(wl)), 1e-9)
                if wrss < best_wrss:
                    best_wrss = wrss
                    best_k = k
                    b2 = c0 - m2 * xk
                    b1 = c0 - m1 * xk
                    best_p = (m1, b1, m2, b2, max(0.0, min(1.0, r2_f)))
            return best_k, best_p

        # 5) Curva de Sensibilidad de Red (Dd vs Au) acotada al dominio de inicio de cauces
        sens_lo = max(float(np.min(a_km2)), min_area_split_km2)
        sens_hi = max(sens_lo * 8.0, min(basin_area_km2 * 0.20, max_area_split_km2 * 3.0))
        thresholds_km2 = np.geomspace(sens_lo, sens_hi, 24)
        sensitivity_curve = []
        for thr in thresholds_km2:
            n_ch = int(np.count_nonzero(a_km2 >= thr))
            len_km = (n_ch * mean_step_m) / 1000.0
            dd_val = len_km / basin_area_km2 if basin_area_km2 > 0 else 0.0
            sensitivity_curve.append({
                "threshold_km2": round(float(thr), 6),
                "threshold_ha": round(float(thr * 100.0), 4),
                "threshold_cells": int(round((float(thr) * 1e6) / cell_area_m2)),
                "channel_length_km": round(len_km, 3),
                "drainage_density_km_km2": round(dd_val, 3),
            })

        detection_regime = "rollover_clasico"
        regime_note = "Transición ladera→cauce resuelta (rollover clásico de Montgomery & Dietrich)."
        best_split, best_params = _search_segmented(require_rollover=True, cand_indices=valid_k)
        if best_split is None:
            detection_regime = "quiebre_flint"
            regime_note = "Quiebre de concavidad fluvial (Flint) detectado dentro de la ventana física."
            best_split, best_params = _search_segmented(require_rollover=False, cand_indices=valid_k)

        # Paso 4b: En MDEs gruesos (>= 20 m) donde el pico real ocurre entre 2 y 9 píxeles
        # (ej. piedemonte andino a 30 m), detectar el máximo local real de S(A) seguido de
        # descenso fluvial local, evitando caer en un valle.
        coarse_rollover = False
        if best_split is None and cell_side_m >= 20.0:
            min_coarse_km2 = (2.0 * cell_area_m2) / 1_000_000.0
            coarse_k = [
                k for k in range(1, len(bx_fit) - 3)
                if math.log10(min_coarse_km2) <= bx_fit[k] <= max_log_a_split
                and by_fit[k] >= by_fit[k - 1]
                and by_fit[k] > by_fit[k + 1]
            ]
            if coarse_k:
                # Elegir el pico con mayor descenso fluvial local (1.8 décadas tras el pico)
                best_split_c, best_params_c = _search_segmented(
                    require_rollover=True, cand_indices=coarse_k, local_decades=1.6
                )
                if best_split_c is None:
                    # Evaluar descenso directo tras el máximo local más prominente
                    k_pk = max(coarse_k, key=lambda idx: float(by_fit[idx]))
                    loc_f = np.where((bx_fit >= bx_fit[k_pk]) & (bx_fit <= bx_fit[k_pk] + 1.6))[0]
                    if loc_f.size >= 3:
                        m2_c, b2_c = np.polyfit(bx_fit[loc_f], by_fit[loc_f], 1)
                        if float(m2_c) <= -0.06:
                            m1_c = (
                                float((by_fit[k_pk] - by_fit[0]) / max(bx_fit[k_pk] - bx_fit[0], 1e-6))
                                if k_pk >= 1 else 0.0
                            )
                            b1_c = float(by_fit[k_pk] - m1_c * bx_fit[k_pk])
                            y_f = by_fit[loc_f]
                            p_f = m2_c * bx_fit[loc_f] + b2_c
                            ss_t = float(np.sum((y_f - np.mean(y_f)) ** 2))
                            ss_r = float(np.sum((y_f - p_f) ** 2))
                            r2_c = max(0.0, min(1.0, (1.0 - ss_r / ss_t) if ss_t > 1e-12 else 0.0))
                            best_split_c = k_pk
                            best_params_c = (m1_c, b1_c, float(m2_c), float(b2_c), r2_c)
                if best_split_c is not None:
                    best_split, best_params = best_split_c, best_params_c
                    coarse_rollover = True
                    detection_regime = "rollover_limite_resolucion"
                    regime_note = (
                        f"Rollover detectado en el pico local de S(A) cerca del límite de resolución "
                        f"del MDE ({cell_side_m:.0f} m); rama fluvial evaluada localmente antes de la planicie."
                    )

        # Paso 4c: En MDEs finos (<= 5 m, ej. LiDAR / fotogrametría 1–5 m), buscar la
        # doble escala geomorfológica real sobre la curva S(A) desde 2 píxeles sin
        # dejar que el piso rígido de 500 m² oculte el primer pico (Montgomery & Dietrich 1992;
        # Clubb et al. 2014):
        #   - 1.º pico real: transición micro-divisoria / ladera → surco inicial (descenso sostenido).
        #   - 2.º pico fluvial (opcional): inicio de incisión en quebrada/cauce concentrado (0.05–15% A).
        fine_rollover = False
        secondary_peak: Optional[dict] = None
        if best_split is None and cell_side_m <= 5.0:
            min_fine_log = math.log10((2.0 * cell_area_m2) / 1_000_000.0)
            fine_peaks = [
                k for k in range(1, len(bx_fit) - 2)
                if min_fine_log <= bx_fit[k] <= max_log_a_split
                and by_fit[k] >= by_fit[k - 1]
                and by_fit[k] > by_fit[k + 1]
            ]

            def _fit_descending_limb(k_pk: int, min_theta: float = 0.05):
                # Seguir la rama descendente local hasta el primer valle relevante o +2.0 décadas
                end_k = k_pk + 1
                min_y = float(by_fit[k_pk])
                while end_k < len(bx_fit) and (bx_fit[end_k] - bx_fit[k_pk]) <= 2.2:
                    if float(by_fit[end_k]) <= min_y + 0.008:
                        min_y = min(min_y, float(by_fit[end_k]))
                        end_k += 1
                    else:
                        break
                loc_f = np.arange(k_pk, end_k, dtype=int)
                if loc_f.size < 3:
                    return None
                m2_c, b2_c = np.polyfit(bx_fit[loc_f], by_fit[loc_f], 1)
                theta_c = float(-m2_c)
                if theta_c < min_theta:
                    return None
                m1_c = (
                    float((by_fit[k_pk] - by_fit[0]) / max(bx_fit[k_pk] - bx_fit[0], 1e-6))
                    if k_pk >= 1 else 0.0
                )
                b1_c = float(by_fit[k_pk] - m1_c * bx_fit[k_pk])
                y_f = by_fit[loc_f]
                p_f = float(m2_c) * bx_fit[loc_f] + float(b2_c)
                ss_t = float(np.sum((y_f - np.mean(y_f)) ** 2))
                ss_r = float(np.sum((y_f - p_f) ** 2))
                r2_c = max(0.0, min(1.0, (1.0 - ss_r / ss_t) if ss_t > 1e-12 else 0.0))
                return (m1_c, b1_c, float(m2_c), float(b2_c), r2_c, float(bx_fit[loc_f[-1]]))

            pk1_k = None
            pk1_fit = None
            for cand_k in fine_peaks:
                fit_res = _fit_descending_limb(cand_k, min_theta=0.05)
                if fit_res is not None:
                    pk1_k = cand_k
                    pk1_fit = fit_res
                    break

            if pk1_k is not None and pk1_fit is not None:
                best_split = pk1_k
                best_params = pk1_fit[:5]
                fine_rollover = True

                # Buscar segundo pico fluvial mesoescalar (escala de inicio de cauce/quebrada)
                pk2_candidates = [
                    k for k in fine_peaks
                    if k > pk1_k
                    and (bx_fit[k] - bx_fit[pk1_k]) >= 0.80
                    and (10.0 ** float(bx_fit[k])) >= 0.0005  # >= 0.05 ha (500 m²)
                ]
                for cand_k2 in pk2_candidates:
                    fit2 = _fit_descending_limb(cand_k2, min_theta=0.08)
                    if fit2 is not None:
                        au2_km2 = float(10.0 ** bx_fit[cand_k2])
                        secondary_peak = {
                            "area_km2": round(au2_km2, 6),
                            "area_ha": round(au2_km2 * 100.0, 4),
                            "area_m2": round(au2_km2 * 1_000_000.0, 1),
                            "flint_theta": round(float(-fit2[2]), 4),
                            "flint_ks": round(float(10.0 ** fit2[3]), 4),
                            "flint_r2": round(float(fit2[4]), 4),
                            "limb_end_km2": round(float(10.0 ** fit2[5]), 6),
                        }
                        break

                au1_ha_tmp = (10.0 ** float(bx_fit[pk1_k])) * 100.0
                au1_m2_tmp = au1_ha_tmp * 10_000.0
                if secondary_peak is not None:
                    detection_regime = "mde_fino_doble_escala"
                    regime_note = (
                        f"MDE de alta resolución ({cell_side_m:.1f} m) con doble escala física en S–A: "
                        f"1.º pico en {au1_ha_tmp:.4f} ha ({au1_m2_tmp:.0f} m², transición ladera → surco inicial, "
                        f"θ₁ = {float(-pk1_fit[2]):.2f}) y 2.º pico fluvial en {secondary_peak['area_ha']:.2f} ha "
                        f"({secondary_peak['area_m2']:.0f} m², inicio de incisión en cauce/quebrada, "
                        f"θ₂ = {secondary_peak['flint_theta']:.2f})."
                    )
                else:
                    detection_regime = "rollover_mde_fino"
                    regime_note = (
                        f"Rollover S–A resuelto en el 1.º pico real sobre MDE fino ({cell_side_m:.1f} m): "
                        f"Au = {au1_ha_tmp:.4f} ha ({au1_m2_tmp:.0f} m², θ = {float(-pk1_fit[2]):.2f})."
                    )

        # Calcular siempre el codo geométrico de sensibilidad Dd(Au) como referencia operativa
        in_win = [
            p for p in sensitivity_curve
            if min_area_split_km2 <= p["threshold_km2"] <= max_area_split_km2
            and p["drainage_density_km_km2"] > 0
        ]
        if len(in_win) >= 3:
            lx = np.log10(np.array([p["threshold_km2"] for p in in_win], dtype=float))
            ly = np.log10(np.array([p["drainage_density_km_km2"] for p in in_win], dtype=float))
            nx_s = (lx - lx[0]) / max(lx[-1] - lx[0], 1e-9)
            ny_s = (ly - ly[-1]) / max(ly[0] - ly[-1], 1e-9)
            dists = np.abs((1.0 - nx_s) - ny_s) / math.sqrt(2.0)
            dd_elbow_km2 = float(in_win[int(np.argmax(dists))]["threshold_km2"])
        else:
            dd_elbow_km2 = float(math.sqrt(min_area_split_km2 * max_area_split_km2))
        dd_elbow_ha = round(dd_elbow_km2 * 100.0, 4)

        flint_resolved = best_split is not None
        if flint_resolved:
            m1, b1, m2, b2, r2_fluvial = best_params
            au_km2 = float(10.0 ** bx_fit[best_split])
            theta = float(-m2)
            ks = float(10.0 ** b2)
        else:
            detection_regime = "sin_rollover_resuelto_mde"
            regime_note = (
                "Sin rollover fluvial claro en la curva S–A con la resolución actual del MDE; "
                "se reporta como referencia operativa el codo de sensibilidad Dd(Au) únicamente en el panel derecho "
                "(sin colocar marcas artificiales sobre valles de S–A ni forzar θ negativo)."
            )
            au_km2 = max(min_area_split_km2, min(max_area_split_km2, dd_elbow_km2))
            m1, b1, r2_fluvial = None, None, 0.0
            theta, ks = None, None

        au_m2 = au_km2 * 1_000_000.0
        au_ha = au_km2 * 100.0
        min_cell_floor = 2 if (coarse_rollover or fine_rollover) else min_cells_split
        au_cells = max(min_cell_floor, int(round(au_m2 / cell_area_m2)))

        # Submuestra ligera (500 puntos) para nube de fondo en gráficos
        rng = np.random.default_rng(42)
        n_samp = min(500, a_km2.size)
        idx_s = rng.choice(a_km2.size, size=n_samp, replace=False)
        scatter_sample = [
            {"area_km2": round(float(a_km2[i]), 6), "slope_mm": round(float(s_mm[i]), 5)}
            for i in idx_s
        ]

        return {
            "available": True,
            "threshold_area_km2": round(au_km2, 6),
            "threshold_area_ha": round(au_ha, 4),
            "threshold_area_m2": round(au_m2, 1),
            "threshold_cells": au_cells,
            "dd_elbow_ha": dd_elbow_ha,
            "secondary_fluvial_peak": secondary_peak,
            "flint_theta": round(theta, 4) if theta is not None else None,
            "flint_ks": round(ks, 4) if ks is not None else None,
            "flint_r2": round(r2_fluvial, 4),
            "flint_resolved": bool(flint_resolved),
            "hillslope_slope_log": round(m1, 4) if m1 is not None else None,
            "hillslope_intercept_log": round(b1, 4) if b1 is not None else None,
            "detection_regime": detection_regime,
            "regime_note": regime_note,
            "search_window_ha": [round(min_area_split_km2 * 100.0, 4), round(max_area_split_km2 * 100.0, 4)],
            "n_bins_used": eff_bins,
            "cell_size_m": round(cell_side_m, 2),
            "bins": bins_data,
            "sensitivity_curve": sensitivity_curve,
            "scatter_sample": scatter_sample,
        }

    # =====================================================================
    # ORQUESTADOR
    # =====================================================================
    def compute_all(self) -> dict:
        basic = self.compute_basic()
        main_channel = self.compute_main_channel()
        urban_hydraulics = self.compute_urban_hydraulics(main_channel)
        network = self.compute_network(basic)
        relief = self.compute_relief(basic, main_channel, network=network)
        shape = self.compute_shape(basic, main_channel)
        tc = self.compute_time_of_concentration(
            basic, main_channel, relief=relief, urban_hydraulics=urban_hydraulics
        )
        width_function = self.compute_width_function()
        time_area_histogram = self.compute_time_area_histogram()
        threshold_area = self.compute_threshold_area_curve(basic)

        self._log("Parámetros morfométricos e hidromorfométricos completados.", 98)

        return {
            "basic": basic,
            "relief": relief,
            "shape": shape,
            "network": network,
            "main_channel": main_channel,
            "urban_hydraulics": urban_hydraulics,
            "time_of_concentration": tc,
            "width_function": width_function,
            "width_spatial_map": self._width_spatial_map,
            "time_area_histogram": time_area_histogram,
            "threshold_area": threshold_area,
        }


class MorphometricInterpreter:
    """
    Interpretaciones hidro-geomorfológicas detalladas (clasificación + efecto
    físico sobre el hidrograma y el caudal pico), respaldadas en literatura
    verificable (Horton, Schumm, Strahler, Miller, Smith, Hare & Gardner, IGAC).
    """

    @staticmethod
    def interpret_area(area_km2):
        if area_km2 is None:
            return ""
        a = float(area_km2)
        if a < 1.0:
            return "Microcuenca (< 1 km²): respuesta muy sensible a tormentas convectivas cortas e intensas"
        if a < 10.0:
            return "Microcuenca (1–10 km²): respuesta rápida dominada por la intensidad de lluvia y la pendiente"
        if a < 100.0:
            return "Cuenca pequeña (10–100 km²): interacción equilibrada entre lluvia areal y tránsito en cauces"
        return "Cuenca mediana a grande (> 100 km²): mayor laminación de onda y efecto de reducción areal (FRA)"

    @staticmethod
    def interpret_kc(kc):
        if kc is None:
            return ""
        if kc < 1.25:
            return "Clase I (redonda a oval redonda): aportes simultáneos a la salida; hidrograma agudo con picos altos"
        elif kc < 1.50:
            return "Clase II (oval redonda a oval oblonga): susceptibilidad intermedia a crecidas concentradas"
        return "Clase III (oval a rectangular oblonga): retarda y lamina el pico por llegada escalonada de aportes"

    @staticmethod
    def interpret_hi(hi):
        if hi is None:
            return ""
        if hi > 0.60:
            return "Cuenca joven (Strahler 1952): gran masa elevada, erosión activa y respuesta torrencial energética"
        elif hi >= 0.35:
            return "Cuenca madura (Strahler 1952): equilibrio dinámico; respuesta hidrológica intermedia sin extremos"
        return "Cuenca vieja (Strahler 1952): relieve denudado/peneplanicie; tránsito lento con fuerte laminación"

    @staticmethod
    def interpret_ff(ff):
        if ff is None:
            return ""
        if ff < 0.35:
            return "Cuenca muy alargada (Horton 1932): hidrograma ancho y pico atenuado; baja probabilidad de lluvia simultánea total"
        if ff < 0.60:
            return "Cuenca moderadamente alargada (Horton 1932): atenuación moderada del pico de crecida"
        if ff < 1.0:
            return "Cuenca oval a ensanchada (Horton 1932): concentración relativamente rápida hacia el colector"
        return "Cuenca ensanchada (Horton 1932): alta tendencia a crecidas concentradas y picos súbitos"

    @staticmethod
    def interpret_rc(rc):
        if rc is None:
            return ""
        if rc >= 0.70:
            return "Forma circular (Miller 1953): tiempos de viaje similares desde toda la divisoria; pico pronunciado"
        elif rc >= 0.40:
            return "Forma intermedia (Miller 1953): respuesta equilibrada entre concentración y laminación"
        return "Forma alargada (Miller 1953): retrasa el pico y distribuye el volumen de escorrentía en el tiempo"

    @staticmethod
    def interpret_re(re_value):
        if re_value is None:
            return ""
        if re_value >= 0.90:
            return "Cuenca circular (Schumm 1956): máxima eficiencia de evacuación y picos de crecida elevados"
        elif re_value >= 0.70:
            return "Cuenca oval (Schumm 1956): eficiencia de drenaje moderada a alta"
        elif re_value >= 0.50:
            return "Cuenca oval alargada (Schumm 1956): flujo escalonado con menor concentración instantánea"
        return "Cuenca muy alargada (Schumm 1956): fuerte laminación de crecidas y mayor tiempo al pico"

    @staticmethod
    def interpret_asymmetry(af):
        if af is None:
            return ""
        dev = abs(float(af) - 50.0)
        if dev <= 5.0:
            return "Cuenca simétrica (Hare & Gardner 1985): aportes laterales balanceados desde ambas márgenes"
        side = "margen derecha" if float(af) > 50.0 else "margen izquierda"
        if dev <= 15.0:
            return f"Asimetría moderada hacia {side} (Hare & Gardner 1985): tributarios más largos en esa vertiente"
        return (
            f"Asimetría fuerte hacia {side} (Hare & Gardner 1985): aporte lateral escalonado desde una sola margen, "
            "evitando coincidencia simultánea de ambos flancos (posible control estructural)"
        )

    @staticmethod
    def interpret_lca_ratio(lca_km, lc_km):
        if not lca_km or not lc_km or lc_km <= 0:
            return ""
        r = float(lca_km) / float(lc_km)
        if r < 0.35:
            return f"Lca/Lc = {r:.2f} (centroide cercano a la salida): acelera la rama ascendente y eleva el caudal pico"
        if r > 0.65:
            return f"Lca/Lc = {r:.2f} (centroide en cabecera): retrasa el tiempo al pico y favorece laminación en canal"
        return f"Lca/Lc = {r:.2f} (centroide en tercio medio): distribución de masa equilibrada sobre el hidrograma"

    @staticmethod
    def interpret_drainage_density(dd):
        if dd is None:
            return ""
        v = float(dd)
        if v < 0.5:
            return "Drenaje pobre (Villela & Mattos 1992): alta infiltración y flujo lento en laderas; hidrograma aplanado"
        if v <= 3.5:
            return "Drenaje moderado (Villela & Mattos 1992): balance adecuado entre infiltración y evacuación rápida"
        if v > 15.0:
            return (
                "Drenaje extremadamente denso (Villela & Mattos 1992): sugiere evacuación muy rápida, "
                "pero valores > 15 km/km² suelen reflejar umbral bajo de extracción de red en MDE fino"
            )
        return "Drenaje muy denso (Villela & Mattos 1992): terreno poco permeable y rápida incorporación al cauce"

    @staticmethod
    def interpret_drainage_texture(dt):
        if dt is None:
            return ""
        if dt < 2.0:
            return "Textura muy gruesa (Smith 1950): baja disección, mayor retención superficial"
        if dt < 4.0:
            return "Textura gruesa (Smith 1950): suelos permeables y respuesta moderada"
        if dt < 6.0:
            return "Textura moderada (Smith 1950): disección intermedia"
        if dt < 8.0:
            return "Textura fina (Smith 1950): alta disección y rápida transferencia ladera–cauce"
        return "Textura muy fina (Smith 1950): terreno altamente disectado con rápida respuesta superficial"

    @staticmethod
    def interpret_bifurcation_ratio(rb):
        if rb is None:
            return ""
        if rb < 3.0:
            return "Bifurcación baja: red poco ramificada; hidrograma tiende a un pico más concentrado"
        elif rb <= 5.0:
            return "Rango natural típico (Strahler 1964): sin control estructural fuerte; aportes jerárquicos escalonados"
        return "Bifurcación alta: fuerte control estructural/geológico; tiende a hidrogramas alargados y picos bajos"

    @staticmethod
    def interpret_sinuosity(s, lc_km=None, lb_km=None):
        if s is None:
            return ""
        extra = ""
        if lc_km and lb_km and lb_km > 0:
            ratio = float(lc_km) / float(lb_km)
            extra = f" (Lc/Lb = {ratio:.2f})"
        if s < 1.25:
            return f"Cauce recto (Schumm 1963){extra}: mínima pérdida por curvatura; tránsito rápido hacia la salida"
        elif s < 1.50:
            return f"Cauce sinuoso (Schumm 1963){extra}: retardo moderado y almacenamiento temporal en curvas"
        return (
            f"Cauce meándrico (Schumm 1963){extra}: alarga el recorrido hidráulico, introduce pérdidas locales "
            "en curvas y frena el tránsito de la onda de crecida"
        )

    @staticmethod
    def interpret_slope_igac(slope_pct):
        if slope_pct is None:
            return ""
        s = float(slope_pct)
        effect = (
            "escorrentía superficial lenta con alta infiltración"
            if s <= 7.0
            else (
                "escorrentía moderada a rápida en laderas"
                if s <= 25.0
                else "escorrentía ladera muy rápida con alto potencial erosivo y torrencial"
            )
        )
        for label, lo, hi in IGAC_SLOPE_CLASSES:
            if s <= hi:
                return f"Relieve {label} (IGAC): {effect}"
        return f"Relieve > 75% (Fuertemente escarpado, IGAC): {effect}"

    @staticmethod
    def interpret_ruggedness(rn):
        if rn is None:
            return ""
        v = float(rn)
        if v < 0.3:
            return "Rugosidad baja (Melton/Strahler): baja energía potencial para crecidas torrenciales"
        if v <= 1.0:
            return "Rugosidad moderada a alta (Melton/Strahler): combinación significativa de relieve y disección"
        return "Rugosidad muy alta (Melton/Strahler): alta susceptibilidad a crecidas rápidas y transporte de sedimentos"

    @staticmethod
    def interpret_horton_rho(rho):
        if rho is None:
            return ""
        v = float(rho)
        if v < 0.4:
            return "Horton (1945) ρ = RL/Rb: baja capacidad de almacenamiento temporal en la red de drenaje"
        if v <= 0.7:
            return "Horton (1945) ρ = RL/Rb: capacidad intermedia de almacenamiento y atenuación en cauces"
        return "Horton (1945) ρ = RL/Rb: alta capacidad de almacenamiento fluvial durante eventos de crecida"

    @staticmethod
    def interpret_channel_slope_contrast(basin_slope_pct, channel_slope_pct):
        if not basin_slope_pct or not channel_slope_pct or channel_slope_pct <= 0:
            return "Taylor & Schwarz (1952)"
        ratio = float(basin_slope_pct) / float(channel_slope_pct)
        if ratio >= 3.0:
            return (
                f"Taylor & Schwarz (1952): contraste ladera/cauce = {ratio:.1f}:1 "
                "(laderas rápidas, pero el tránsito en el cauce principal frena y controla el Tc)"
            )
        return (
            f"Taylor & Schwarz (1952): contraste ladera/cauce = {ratio:.1f}:1 "
            "(pendientes de vertiente y cauce acopladas; transferencia continua)"
        )
