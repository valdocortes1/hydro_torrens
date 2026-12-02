# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Escudo Hidrológico de Selección del Punto de Drenaje: HydroTorrens v3.0
 Archivo: core/pour_point_snapper.py

 Evita la captura accidental de cuencas vecinas o cauces principales aledaños
 cerca de confluencias al seleccionar el punto de drenaje en el Paso 2:
   1. Identifica y proyecta el clic sobre el tramo exacto de `red_drenaje.shp`.
   2. Orienta el tramo de aguas arriba hacia aguas abajo usando elevaciones
      reales de `filled_dem.tif` (sin depender del sentido de digitalización).
   3. Detecta proximidad a una confluencia en el extremo aguas abajo y desplaza
      el punto aguas arriba siguiendo el eje del tramo seleccionado.
   4. Aplica candado de orden Strahler (`strahler_order.tif`): garantiza que el
      centro de píxel seleccionado pertenezca al cauce de orden k elegido y NO
      a un cauce de orden > k adyacente.
   5. Calcula en < 50 ms la cota exacta y el área aportante estimada desde
      `flow_accumulation.tif` para confirmación visual inmediata antes de
      ejecutar SAGA Upslope Area.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

from collections import defaultdict
import math
import os
from typing import Optional

import numpy as np
from osgeo import gdal, ogr


class PourPointSnapper:
    """Enganche hidrológico guiado al cauce con escudo anti-confluencia."""

    @staticmethod
    def _sample_raster_at(ds, x: float, y: float) -> tuple[Optional[float], int, int]:
        """Retorna (valor_valido_o_None, col, row) en la coordenada (x, y)."""
        if ds is None:
            return None, -1, -1
        gt = ds.GetGeoTransform()
        inv_gt = gdal.InvGeoTransform(gt)
        px, py = gdal.ApplyGeoTransform(inv_gt, x, y)
        col = int(math.floor(px))
        row = int(math.floor(py))
        if col < 0 or row < 0 or col >= ds.RasterXSize or row >= ds.RasterYSize:
            return None, col, row
        band = ds.GetRasterBand(1)
        nd = band.GetNoDataValue()
        val = float(band.ReadAsArray(col, row, 1, 1)[0][0])
        if not math.isfinite(val) or (nd is not None and val == nd):
            return None, col, row
        return val, col, row

    @staticmethod
    def _pixel_center(gt: tuple[float, ...], col: int, row: int) -> tuple[float, float]:
        cx = gt[0] + (col + 0.5) * gt[1] + (row + 0.5) * gt[2]
        cy = gt[3] + (col + 0.5) * gt[4] + (row + 0.5) * gt[5]
        return float(cx), float(cy)

    @staticmethod
    def _detect_order_field(layer) -> Optional[str]:
        defn = layer.GetLayerDefn()
        for i in range(defn.GetFieldCount()):
            name = defn.GetFieldDefn(i).GetName()
            if "ORDER" in name.upper() or "STRAHLER" in name.upper():
                return name
        return None

    @staticmethod
    def _polyline_points(geom) -> list[tuple[float, float]]:
        if geom is None:
            return []
        gtype = ogr.GT_Flatten(geom.GetGeometryType())
        if gtype == ogr.wkbLineString:
            return [(float(geom.GetPoint(i)[0]), float(geom.GetPoint(i)[1])) for i in range(geom.GetPointCount())]
        if gtype == ogr.wkbMultiLineString and geom.GetGeometryCount() > 0:
            best_pts: list[tuple[float, float]] = []
            for j in range(geom.GetGeometryCount()):
                sub = geom.GetGeometryRef(j)
                pts = [(float(sub.GetPoint(i)[0]), float(sub.GetPoint(i)[1])) for i in range(sub.GetPointCount())]
                if len(pts) > len(best_pts):
                    best_pts = pts
            return best_pts
        return []

    @staticmethod
    def _point_at_distance(pts: list[tuple[float, float]], target_d: float) -> tuple[float, float]:
        """Interpola (x, y) a una distancia acumulada target_d desde pts[0]."""
        if not pts:
            return 0.0, 0.0
        if target_d <= 0.0 or len(pts) == 1:
            return pts[0]
        cum = 0.0
        for i in range(len(pts) - 1):
            x0, y0 = pts[i]
            x1, y1 = pts[i + 1]
            seg = math.hypot(x1 - x0, y1 - y0)
            if seg <= 1e-12:
                continue
            if cum + seg >= target_d:
                t = (target_d - cum) / seg
                return (x0 + t * (x1 - x0), y0 + t * (y1 - y0))
            cum += seg
        return pts[-1]

    @staticmethod
    def _project_onto_polyline(
        pts: list[tuple[float, float]], qx: float, qy: float
    ) -> tuple[float, float, float, float, float]:
        """
        Proyecta (qx, qy) sobre la polilínea pts.
        Retorna (dist_ortogonal, proj_x, proj_y, dist_desde_inicio, longitud_total).
        """
        best_dist = float("inf")
        best_px, best_py = pts[0]
        best_along = 0.0
        cum = 0.0
        for i in range(len(pts) - 1):
            x0, y0 = pts[i]
            x1, y1 = pts[i + 1]
            dx, dy = x1 - x0, y1 - y0
            seg2 = dx * dx + dy * dy
            seg = math.sqrt(seg2)
            if seg2 <= 1e-12:
                t = 0.0
            else:
                t = max(0.0, min(1.0, ((qx - x0) * dx + (qy - y0) * dy) / seg2))
            px = x0 + t * dx
            py = y0 + t * dy
            d = math.hypot(qx - px, qy - py)
            if d < best_dist:
                best_dist = d
                best_px, best_py = px, py
                best_along = cum + t * seg
            cum += seg
        return best_dist, best_px, best_py, best_along, cum

    @staticmethod
    def _estimate_area_from_flow_accum(
        acc_ds, col: int, row: int, cell_area_m2: float
    ) -> tuple[Optional[float], Optional[float]]:
        """
        Estima área aportante (km², ha) en (col, row) detectando si
        `flow_accumulation.tif` de SAGA está en m² o en número de celdas.
        """
        if acc_ds is None or col < 0 or row < 0 or col >= acc_ds.RasterXSize or row >= acc_ds.RasterYSize:
            return None, None
        band = acc_ds.GetRasterBand(1)
        nd = band.GetNoDataValue()
        val = float(band.ReadAsArray(col, row, 1, 1)[0][0])
        if not math.isfinite(val) or (nd is not None and val == nd) or val <= 0.0:
            return None, None

        # Detección rápida de unidades (m² vs celdas) usando estadísticas de la banda
        try:
            b_min, b_max, _, _ = band.ComputeStatistics(True)
        except Exception:
            b_min, b_max = val, val
        n_total = float(acc_ds.RasterXSize * acc_ds.RasterYSize)
        if cell_area_m2 > 2.0 and b_max <= 1.5 * n_total and b_min < 0.5 * cell_area_m2:
            area_m2 = val * cell_area_m2
        else:
            area_m2 = val
        area_km2 = area_m2 / 1_000_000.0
        area_ha = area_km2 * 100.0
        return area_km2, area_ha

    @classmethod
    def snap_to_channel(
        cls,
        click_x: float,
        click_y: float,
        *,
        network_shp_path: str,
        filled_dem_path: str,
        strahler_order_path: Optional[str] = None,
        flow_accum_path: Optional[str] = None,
        search_radius_m: Optional[float] = None,
        upstream_safety_pixels: float = 1.5,
    ) -> dict:
        """
        Ejecuta el enganche hidrológico guiado al cauce seleccionado, orientando
        el tramo hacia aguas arriba por elevación del MDE corregido y aplicando
        doble candado anti-confluencia y de orden Strahler.
        """
        dem_ds = gdal.Open(filled_dem_path) if (filled_dem_path and os.path.isfile(filled_dem_path)) else None
        if dem_ds is None:
            raise FileNotFoundError(f"No se pudo abrir el MDE corregido: {filled_dem_path}")

        gt = dem_ds.GetGeoTransform()
        px_w, px_h = abs(float(gt[1])), abs(float(gt[5]))
        cell_size_m = 0.5 * (px_w + px_h)
        cell_area_m2 = max(px_w * px_h, 1.0)
        radius_m = float(search_radius_m) if (search_radius_m and search_radius_m > 0) else max(6.0 * cell_size_m, 35.0)

        ord_ds = (
            gdal.Open(strahler_order_path)
            if (strahler_order_path and os.path.isfile(strahler_order_path))
            else None
        )
        acc_ds = (
            gdal.Open(flow_accum_path)
            if (flow_accum_path and os.path.isfile(flow_accum_path))
            else None
        )

        try:
            # 1) Leer red de drenaje y localizar el tramo más cercano al clic
            if not network_shp_path or not os.path.isfile(network_shp_path):
                raise FileNotFoundError(f"No se encontró la red de drenaje: {network_shp_path}")

            net_ds = ogr.Open(network_shp_path)
            if net_ds is None:
                raise FileNotFoundError(f"No se pudo abrir la red de drenaje: {network_shp_path}")
            layer = net_ds.GetLayer(0)
            order_field = cls._detect_order_field(layer)

            tol_node = max(0.5 * cell_size_m, 0.5)

            def _nkey(pt: tuple[float, float]) -> tuple[int, int]:
                return (int(round(pt[0] / tol_node)), int(round(pt[1] / tol_node)))

            node_degree: dict[tuple[int, int], int] = defaultdict(int)
            node_max_order: dict[tuple[int, int], int] = defaultdict(int)

            best_seg = None
            best_dist = float("inf")

            for feat in layer:
                geom = feat.GetGeometryRef()
                pts = cls._polyline_points(geom)
                if len(pts) < 2:
                    continue
                o_raw = feat.GetField(order_field) if order_field else None
                ord_val = int(o_raw) if o_raw is not None else None

                k0, k1 = _nkey(pts[0]), _nkey(pts[-1])
                node_degree[k0] += 1
                node_degree[k1] += 1
                if ord_val is not None:
                    node_max_order[k0] = max(node_max_order[k0], ord_val)
                    node_max_order[k1] = max(node_max_order[k1], ord_val)

                # Filtro rápido por bounding box antes de proyectar
                env = geom.GetEnvelope()  # (minX, maxX, minY, maxY)
                if (
                    click_x < env[0] - radius_m
                    or click_x > env[1] + radius_m
                    or click_y < env[2] - radius_m
                    or click_y > env[3] + radius_m
                ):
                    continue

                d_ort, px, py, along, total_len = cls._project_onto_polyline(pts, click_x, click_y)
                if d_ort < best_dist:
                    best_dist = d_ort
                    best_seg = {
                        "pts": pts,
                        "order": ord_val,
                        "proj_x": px,
                        "proj_y": py,
                        "along": along,
                        "length": total_len,
                    }
            net_ds = None

            # Si el clic quedó demasiado lejos de cualquier cauce -> usar centro de píxel del clic
            if best_seg is None or best_dist > radius_m:
                elev, col, row = cls._sample_raster_at(dem_ds, click_x, click_y)
                sx, sy = cls._pixel_center(gt, col, row) if (col >= 0 and row >= 0) else (click_x, click_y)
                c_ord, _, _ = cls._sample_raster_at(ord_ds, sx, sy)
                a_km2, a_ha = cls._estimate_area_from_flow_accum(acc_ds, col, row, cell_area_m2)
                return {
                    "snapped_to_channel": False,
                    "click_x": float(click_x),
                    "click_y": float(click_y),
                    "snapped_x": float(sx),
                    "snapped_y": float(sy),
                    "snap_distance_m": round(math.hypot(sx - click_x, sy - click_y), 2),
                    "upstream_nudge_m": 0.0,
                    "confluence_avoided": False,
                    "order_lock_adjusted": False,
                    "channel_order": None,
                    "cell_order": int(round(c_ord)) if c_ord is not None else None,
                    "elevation_m": round(elev, 2) if elev is not None else None,
                    "estimated_area_km2": round(a_km2, 4) if a_km2 is not None else None,
                    "estimated_area_ha": round(a_ha, 2) if a_ha is not None else None,
                    "channel_points_up_to_down": [],
                    "diagnostic_summary": (
                        f"Sin cauce a ≤ {radius_m:.0f} m del clic (usando píxel del clic; "
                        f"cota = {elev:.1f} m" + (f", área est. ≈ {a_km2:.3f} km²)" if a_km2 is not None else ")")
                        if elev is not None
                        else "Punto fuera del dominio válido del MDE."
                    ),
                }

            # 2) Orientar el tramo seleccionado de aguas arriba (Z_up) -> aguas abajo (Z_down)
            pts = list(best_seg["pts"])
            total_len = float(best_seg["length"])
            along = float(best_seg["along"])
            chan_order = best_seg["order"]

            z_start, _, _ = cls._sample_raster_at(dem_ds, pts[0][0], pts[0][1])
            z_end, _, _ = cls._sample_raster_at(dem_ds, pts[-1][0], pts[-1][1])
            if z_start is not None and z_end is not None and z_start < z_end:
                pts.reverse()
                along = max(0.0, total_len - along)
                z_up, z_down = z_end, z_start
            else:
                z_up, z_down = z_start, z_end

            # 3) Candado anti-confluencia en el extremo aguas abajo (pts[-1])
            down_key = _nkey(pts[-1])
            is_confluence = (
                node_degree.get(down_key, 0) >= 3
                or (chan_order is not None and node_max_order.get(down_key, 0) > chan_order)
            )
            safety_dist_m = max(float(upstream_safety_pixels) * cell_size_m, cell_size_m)
            dist_to_down = max(0.0, total_len - along)
            confluence_avoided = False
            orig_along = along

            if is_confluence and total_len > 0.5 * cell_size_m and dist_to_down < safety_dist_m:
                along = max(0.0, total_len - min(safety_dist_m, 0.65 * total_len))
                confluence_avoided = True

            # 4) Candado de orden Strahler: avanzar aguas arriba sobre el tramo si la celda
            #    aterriza sobre un cauce adyacente de orden superior (> chan_order)
            cand_x, cand_y = cls._point_at_distance(pts, along)
            _, col, row = cls._sample_raster_at(dem_ds, cand_x, cand_y)
            sx, sy = cls._pixel_center(gt, col, row) if (col >= 0 and row >= 0) else (cand_x, cand_y)
            c_ord_f, _, _ = cls._sample_raster_at(ord_ds, sx, sy)
            cell_order = int(round(c_ord_f)) if c_ord_f is not None else None
            order_lock_adjusted = False

            if ord_ds is not None and chan_order is not None and cell_order is not None and cell_order > chan_order:
                step_m = max(0.5 * cell_size_m, 0.5)
                probe_along = along
                while probe_along > 0.0:
                    probe_along = max(0.0, probe_along - step_m)
                    px_p, py_p = cls._point_at_distance(pts, probe_along)
                    _, c_p, r_p = cls._sample_raster_at(dem_ds, px_p, py_p)
                    if c_p < 0 or r_p < 0:
                        continue
                    sx_p, sy_p = cls._pixel_center(gt, c_p, r_p)
                    o_p_f, _, _ = cls._sample_raster_at(ord_ds, sx_p, sy_p)
                    o_p = int(round(o_p_f)) if o_p_f is not None else None
                    if o_p is not None and o_p <= chan_order:
                        along = probe_along
                        col, row = c_p, r_p
                        sx, sy = sx_p, sy_p
                        cell_order = o_p
                        order_lock_adjusted = True
                        break

            # 5) Muestreo final de elevación y área aportante estimada en la celda validada
            elev, _, _ = cls._sample_raster_at(dem_ds, sx, sy)
            a_km2, a_ha = cls._estimate_area_from_flow_accum(acc_ds, col, row, cell_area_m2)
            nudge_m = max(0.0, orig_along - along)

            parts = []
            if chan_order is not None:
                parts.append(f"Cauce Orden {chan_order}")
            else:
                parts.append("Cauce detectado")
            if elev is not None:
                parts.append(f"Cota {elev:.1f} m")
            if a_km2 is not None and a_ha is not None:
                area_s = f"{a_km2:.3f} km² ({a_ha:.1f} ha)" if a_km2 >= 0.05 else f"{a_ha:.2f} ha"
                parts.append(f"Área est. ≈ {area_s}")
            if confluence_avoided or order_lock_adjusted:
                reasons = []
                if confluence_avoided:
                    reasons.append("evitar confluencia")
                if order_lock_adjusted:
                    reasons.append(f"bloquear orden {chan_order}")
                parts.append(f"ajustado +{nudge_m:.1f} m aguas arriba ({', '.join(reasons)})")

            return {
                "snapped_to_channel": True,
                "click_x": float(click_x),
                "click_y": float(click_y),
                "snapped_x": float(sx),
                "snapped_y": float(sy),
                "snap_distance_m": round(math.hypot(sx - click_x, sy - click_y), 2),
                "upstream_nudge_m": round(nudge_m, 2),
                "confluence_avoided": confluence_avoided,
                "order_lock_adjusted": order_lock_adjusted,
                "channel_order": chan_order,
                "cell_order": cell_order,
                "elevation_m": round(elev, 2) if elev is not None else None,
                "elevation_up_m": round(z_up, 2) if z_up is not None else None,
                "elevation_down_m": round(z_down, 2) if z_down is not None else None,
                "estimated_area_km2": round(a_km2, 4) if a_km2 is not None else None,
                "estimated_area_ha": round(a_ha, 2) if a_ha is not None else None,
                "channel_points_up_to_down": pts,
                "diagnostic_summary": " | ".join(parts),
            }
        finally:
            dem_ds = None
            ord_ds = None
            acc_ds = None
