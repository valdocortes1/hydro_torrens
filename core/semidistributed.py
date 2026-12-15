# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Motor Hidrológico Semi-distribuido (Estilo HEC-HMS Ligero) y Exportador .basin
 Archivo: core/semidistributed.py
 Autor: Edison Osvaldo Olaya Cortes (HydroTorrens — PyQGIS 4 / Qt6)

 Implementa modelación lluvia–escorrentía semi-distribuida en unidades SI con
 partición exacta de cuenca (suma de áreas = 100.0 %) y conservación de masa:
   1. Partición D8 nativa sobre el MDE recortado de la cuenca (`dem_cuenca.tif`):
        - Modo A (Automático guiado): detecta confluencias tributarias mayores
          y genera N subcuencas parsimoniosas (2–10, sugerido 3–7).
        - Modo B (Puntos de control en mapa): el usuario clica confluencias,
          puentes, embalses o descargas en QGIS y el motor particiona cada
          subcuenca incremental + tramos de tránsito (DAG acíclico).
   2. Parametrización automática por subcuenca y tramo:
        - A_i, Lc_i, ΔH_i, S_i, Tc_i (Kirpich / Témez), CN_i desde capa CLC,
          Manning n_i desde capa de rugosidad (Fase 1) y factor de lluvia
          local f_P,i desde polígonos de Thiessen (Paso 5).
        - Longitud L_r, pendiente S_r, rugosidad n_r y geometría trapecial
          inicial (Leopold & Maddock, 1953) para cada tramo de tránsito.
   3. Métodos de tránsito en cauces y almacenamiento:
        - Muskingum-Cunge (Ponce, 1989; USACE HEC-HMS TRM 2000) con sub-tramos
          automáticos para estabilidad numérica (C1, C2, C3 >= 0) y conservación
          exacta de volumen.
        - Lag / Traslación pura (onda cinemática simplificada para tramos
          cortos de alta pendiente).
        - Modified Puls (almacenamiento S-Q opcional en nodos con embalse/laguna).
   4. Exportador nativo compatible con HEC-HMS:
        - Archivo `.basin` (HEC-HMS 4.x: Subbasin, Reach, Junction)
        - Shapefiles `subcuencas_hechms.shp` y `tramos_hechms.shp`.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

from collections import deque
import logging
import math
from pathlib import Path
from typing import Callable, Optional

import numpy as np
from osgeo import gdal, ogr, osr

from .frequency_analysis import RETURN_PERIODS
from .roughness import _resolve_writable_shp_path
from .unit_hydrographs import (
    _detect_bimodal_peaks,
    _shift_hydrograph_volume_preserving,
    apply_scs_cn_losses,
    build_alternating_block_hyetograph,
    build_clark_unit_hydrograph,
    build_scs_unit_hydrograph,
    build_snyder_unit_hydrograph,
    choose_storm_timestep_and_duration,
    recommend_runoff_methods,
)

_LOGGER = logging.getLogger(__name__)

# 8 vecinos D8: (dr, dc, factor_distancia)
_D8_OFFSETS: tuple[tuple[int, int, float], ...] = (
    (-1, 0, 1.0),
    (-1, 1, math.sqrt(2.0)),
    (0, 1, 1.0),
    (1, 1, math.sqrt(2.0)),
    (1, 0, 1.0),
    (1, -1, math.sqrt(2.0)),
    (0, -1, 1.0),
    (-1, -1, math.sqrt(2.0)),
)


# ---------------------------------------------------------------------------
# 1. TRÁNSITO HIDROLÓGICO EN CAUCES Y EMBALSES (CONSERVACIÓN EXACTA DE MASA)
# ---------------------------------------------------------------------------

def solve_trapezoidal_normal_flow(
    q_m3s: float,
    bottom_width_m: float,
    side_slope_hv: float,
    slope_m_m: float,
    manning_n: float,
) -> dict:
    """
    Resuelve el tirante normal y0 [m] y la celeridad de onda cinemática c [m/s]
    en un canal trapecial mediante Manning (bisección robusta, sin divergencia).
    """
    q_target = max(1e-4, float(q_m3s))
    b = max(0.3, float(bottom_width_m))
    z = max(0.0, float(side_slope_hv))
    s = max(1e-4, float(slope_m_m))
    n = max(0.010, float(manning_n))
    sqrt_s_over_n = math.sqrt(s) / n

    def _q_of_y(y: float) -> float:
        area = (b + z * y) * y
        perim = b + 2.0 * y * math.sqrt(1.0 + z * z)
        rh = area / max(perim, 1e-9)
        return sqrt_s_over_n * area * (rh ** (2.0 / 3.0))

    lo, hi = 1e-4, 2.0
    while _q_of_y(hi) < q_target and hi < 100.0:
        hi *= 2.0

    for _ in range(55):
        mid = 0.5 * (lo + hi)
        if _q_of_y(mid) < q_target:
            lo = mid
        else:
            hi = mid

    y0 = 0.5 * (lo + hi)
    area0 = (b + z * y0) * y0
    top_w0 = b + 2.0 * z * y0
    perim0 = b + 2.0 * y0 * math.sqrt(1.0 + z * z)
    rh0 = area0 / max(perim0, 1e-9)
    v0 = q_target / max(area0, 1e-9)

    # Celeridad analítica c = dQ/dA para sección trapecial en flujo uniforme:
    # dQ/dA = (5/3)*v0 - (2/3)*v0*(A/P)*(dP/dy)/(dA/dy)
    dp_dy = 2.0 * math.sqrt(1.0 + z * z)
    da_dy = top_w0
    celerity = v0 * ((5.0 / 3.0) - (2.0 / 3.0) * rh0 * (dp_dy / max(da_dy, 1e-9)))
    celerity = max(v0 * 1.05, min(v0 * 1.67, celerity))

    return {
        "y_m": y0,
        "area_m2": area0,
        "top_width_m": top_w0,
        "rh_m": rh0,
        "velocity_ms": v0,
        "celerity_ms": celerity,
    }


def route_muskingum_cunge(
    inflow_m3s: np.ndarray,
    dt_min: float,
    length_m: float,
    slope_m_m: float,
    manning_n: float = 0.035,
    bottom_width_m: float = 4.0,
    side_slope_hv: float = 2.0,
) -> tuple[np.ndarray, dict]:
    """
    Tránsito en cauce por Muskingum-Cunge (Ponce, 1989; USACE HEC-HMS TRM 2000)
    con subdivisión espacial automática Δx = L / N_sub para garantizar estabilidad
    numérica (C1, C2, C3 >= 0, X en [0, 0.5]) y conservación exacta de volumen.
    """
    q_in = np.asarray(inflow_m3s, dtype=float)
    n_steps = len(q_in)
    if n_steps < 2 or length_m <= 1.0 or float(np.max(q_in)) <= 1e-9:
        return q_in.copy(), {
            "method": "muskingum_cunge",
            "n_subreaches": 0,
            "celerity_ms": 0.0,
            "K_min": 0.0,
            "X": 0.0,
            "travel_time_min": 0.0,
        }

    dt_s = max(1.0, float(dt_min) * 60.0)
    q_ref = max(0.05, 0.5 * float(np.max(q_in)))
    hyd = solve_trapezoidal_normal_flow(
        q_m3s=q_ref,
        bottom_width_m=bottom_width_m,
        side_slope_hv=side_slope_hv,
        slope_m_m=slope_m_m,
        manning_n=manning_n,
    )
    cel = max(0.15, float(hyd["celerity_ms"]))
    top_w = max(0.5, float(hyd["top_width_m"]))
    s_eff = max(1e-4, float(slope_m_m))

    # Paso espacial objetivo Δx ≈ c·Δt (Courant ≈ 1), asegurando X >= 0 cuando es posible
    # y C1, C2, C3 >= 0 (condición estricta de no-oscilación).
    dx_courant = cel * dt_s
    n_sub = max(1, min(80, int(round(float(length_m) / max(dx_courant, 10.0)))))
    dx = float(length_m) / float(n_sub)

    k_s = dx / cel
    x_raw = 0.5 * (1.0 - (q_ref / max(top_w * s_eff * cel * dx, 1e-9)))
    x_val = max(0.0, min(0.49, x_raw))

    # Ajustar n_sub si 2*K*X > dt_s (lo que volvería C1 < 0)
    while (2.0 * k_s * x_val > dt_s) and n_sub < 120:
        n_sub += 1
        dx = float(length_m) / float(n_sub)
        k_s = dx / cel
        x_raw = 0.5 * (1.0 - (q_ref / max(top_w * s_eff * cel * dx, 1e-9)))
        x_val = max(0.0, min(0.49, x_raw))

    denom = 2.0 * k_s * (1.0 - x_val) + dt_s
    c1 = (dt_s - 2.0 * k_s * x_val) / denom
    c2 = (dt_s + 2.0 * k_s * x_val) / denom
    c3 = (2.0 * k_s * (1.0 - x_val) - dt_s) / denom

    # Seguridad contra coeficiente negativo por pendiente extrema
    if c1 < 0.0 or c3 < 0.0:
        x_safe = min(x_val, max(0.0, 0.5 * dt_s / max(k_s, 1e-6)))
        denom = 2.0 * k_s * (1.0 - x_safe) + dt_s
        c1 = max(0.0, (dt_s - 2.0 * k_s * x_safe) / denom)
        c2 = max(0.0, (dt_s + 2.0 * k_s * x_safe) / denom)
        c3 = max(0.0, (2.0 * k_s * (1.0 - x_safe) - dt_s) / denom)
        csum = c1 + c2 + c3
        if csum > 1e-9:
            c1, c2, c3 = c1 / csum, c2 / csum, c3 / csum
        x_val = x_safe

    # Extender cola temporal internamente para no truncar volumen y luego recortar/preservar
    pad_steps = max(2, int(math.ceil((float(length_m) / cel) / dt_s)) + 6)
    cur = np.concatenate([q_in, np.zeros(pad_steps, dtype=float)])
    for _ in range(n_sub):
        nxt = np.zeros_like(cur)
        nxt[0] = cur[0]
        for t in range(1, len(cur)):
            val = c1 * cur[t] + c2 * cur[t - 1] + c3 * nxt[t - 1]
            nxt[t] = val if val > 0.0 else 0.0
        cur = nxt

    q_out = cur[:n_steps]
    return q_out, {
        "method": "muskingum_cunge",
        "n_subreaches": n_sub,
        "celerity_ms": round(cel, 3),
        "velocity_ms": round(float(hyd["velocity_ms"]), 3),
        "y_ref_m": round(float(hyd["y_m"]), 3),
        "K_min": round((float(length_m) / cel) / 60.0, 2),
        "X": round(x_val, 3),
        "travel_time_min": round((float(length_m) / cel) / 60.0, 2),
    }


def route_lag(
    inflow_m3s: np.ndarray,
    dt_min: float,
    length_m: float,
    slope_m_m: float,
    manning_n: float = 0.035,
    bottom_width_m: float = 4.0,
    side_slope_hv: float = 2.0,
    lag_min_override: Optional[float] = None,
) -> tuple[np.ndarray, dict]:
    """Tránsito por traslación pura (Lag / onda cinemática sin atenuación)."""
    q_in = np.asarray(inflow_m3s, dtype=float)
    if len(q_in) < 2 or float(np.max(q_in)) <= 1e-9:
        return q_in.copy(), {"method": "lag", "travel_time_min": 0.0, "celerity_ms": 0.0}

    if lag_min_override is not None and float(lag_min_override) >= 0.0:
        lag_min = float(lag_min_override)
        cel = (float(length_m) / max(lag_min * 60.0, 1.0)) if lag_min > 0 else 0.0
    else:
        q_ref = max(0.05, 0.5 * float(np.max(q_in)))
        hyd = solve_trapezoidal_normal_flow(
            q_m3s=q_ref,
            bottom_width_m=bottom_width_m,
            side_slope_hv=side_slope_hv,
            slope_m_m=slope_m_m,
            manning_n=manning_n,
        )
        cel = max(0.15, float(hyd["celerity_ms"]))
        lag_min = (float(length_m) / cel) / 60.0

    q_out = _shift_hydrograph_volume_preserving(q_in, lag_min, dt_min)
    return q_out, {
        "method": "lag",
        "celerity_ms": round(cel, 3),
        "travel_time_min": round(lag_min, 2),
    }


def route_modified_puls(
    inflow_m3s: np.ndarray,
    dt_min: float,
    storage_outflow_curve: list[tuple[float, float]],
) -> tuple[np.ndarray, dict]:
    """
    Tránsito en embalse / laguna de laminación por Modified Puls (Storage-Indication):
        (2·S_{j+1}/Δt + O_{j+1}) = (I_j + I_{j+1}) + (2·S_j/Δt - O_j)
    :param storage_outflow_curve: lista creciente de pares (S_m3, O_m3s).
    """
    q_in = np.asarray(inflow_m3s, dtype=float)
    if len(q_in) < 2 or not storage_outflow_curve or len(storage_outflow_curve) < 2:
        return q_in.copy(), {"method": "modified_puls", "attenuation_pct": 0.0, "max_storage_m3": 0.0}

    dt_s = max(1.0, float(dt_min) * 60.0)
    curve = sorted((max(0.0, float(s)), max(0.0, float(o))) for s, o in storage_outflow_curve)
    if curve[0][0] > 0.0 or curve[0][1] > 0.0:
        curve.insert(0, (0.0, 0.0))

    s_arr = np.asarray([p[0] for p in curve], dtype=float)
    o_arr = np.asarray([p[1] for p in curve], dtype=float)
    si_arr = (2.0 * s_arr / dt_s) + o_arr

    q_out = np.zeros_like(q_in)
    s_cur = 0.0
    o_cur = 0.0
    max_s = 0.0
    q_out[0] = o_cur

    for j in range(len(q_in) - 1):
        rhs = (q_in[j] + q_in[j + 1]) + ((2.0 * s_cur / dt_s) - o_cur)
        rhs = max(0.0, rhs)
        if rhs <= si_arr[-1]:
            o_nxt = float(np.interp(rhs, si_arr, o_arr))
            s_nxt = float(np.interp(rhs, si_arr, s_arr))
        else:
            # Extrapolación lineal conservadora sobre el último tramo de vertedero
            slope_o = (o_arr[-1] - o_arr[-2]) / max(si_arr[-1] - si_arr[-2], 1e-9)
            o_nxt = float(o_arr[-1] + slope_o * (rhs - si_arr[-1]))
            s_nxt = max(0.0, 0.5 * dt_s * (rhs - o_nxt))
        q_out[j + 1] = max(0.0, o_nxt)
        s_cur, o_cur = max(0.0, s_nxt), max(0.0, o_nxt)
        max_s = max(max_s, s_cur)

    q_in_pk = float(np.max(q_in))
    q_out_pk = float(np.max(q_out))
    atten = ((q_in_pk - q_out_pk) / q_in_pk * 100.0) if q_in_pk > 1e-9 else 0.0
    return q_out, {
        "method": "modified_puls",
        "attenuation_pct": round(max(0.0, atten), 2),
        "max_storage_m3": round(max_s, 1),
    }


# ---------------------------------------------------------------------------
# 2. PARTICIÓN D8 NATIVA DE SUBCUENCAS + EXTRACCIÓN DE GRAFO TOPOLÓGICO (DAG)
# ---------------------------------------------------------------------------

def _compute_d8_tree_on_basin_dem(
    dem_arr: np.ndarray,
    valid_mask: np.ndarray,
    dx_m: float,
    dy_m: float,
    outlet_rc: Optional[tuple[int, int]] = None,
) -> tuple[np.ndarray, np.ndarray, tuple[int, int]]:
    """
    Construye un árbol D8 estrictamente acíclico sobre el MDE recortado de la
    cuenca (resolviendo zonas planas por BFS desde la salida) y retorna:
      - down_idx: índice plano (r * ncols + c) de la celda receptora (-1 en la salida).
      - facc: acumulación de flujo en número de celdas (>= 1 en toda celda válida).
      - outlet_rc: (r_out, c_out) de la celda de salida de la cuenca.
    """
    nrows, ncols = dem_arr.shape
    n_cells = nrows * ncols
    cell_step = 0.5 * (abs(dx_m) + abs(dy_m))

    # 1. Identificar celda de salida (si no se dio, celda válida de menor cota en borde/cuenca)
    if outlet_rc is None or not valid_mask[outlet_rc[0], outlet_rc[1]]:
        valid_coords = np.argwhere(valid_mask)
        if len(valid_coords) == 0:
            raise ValueError("El MDE recortado de la cuenca no tiene celdas válidas.")
        elevs = dem_arr[valid_mask]
        min_idx = int(np.argmin(elevs))
        outlet_rc = (int(valid_coords[min_idx, 0]), int(valid_coords[min_idx, 1]))

    r_out, c_out = outlet_rc
    out_flat = r_out * ncols + c_out

    # 2. BFS de distancia topológica desde la salida (desempate garantizado sin ciclos en planos)
    dist_out = np.full((nrows, ncols), -1, dtype=np.int32)
    dist_out[r_out, c_out] = 0
    q: deque[tuple[int, int]] = deque([(r_out, c_out)])
    while q:
        r, c = q.popleft()
        d_next = dist_out[r, c] + 1
        for dr, dc, _ in _D8_OFFSETS:
            nr, nc = r + dr, c + dc
            if 0 <= nr < nrows and 0 <= nc < ncols and valid_mask[nr, nc] and dist_out[nr, nc] < 0:
                dist_out[nr, nc] = d_next
                q.append((nr, nc))

    # 3. Dirección D8 de máxima pendiente descendente (con desempate por menor dist_out)
    down_idx = np.full(n_cells, -1, dtype=np.int32)
    indegree = np.zeros(n_cells, dtype=np.int32)

    valid_rc = np.argwhere(valid_mask & (dist_out >= 0))
    for r, c in valid_rc:
        ri, ci = int(r), int(c)
        flat = ri * ncols + ci
        if flat == out_flat:
            continue
        z0 = float(dem_arr[ri, ci])
        d0 = int(dist_out[ri, ci])
        best_slope = -1.0
        best_flat = -1
        best_dist = 10**9

        for dr, dc, dfac in _D8_OFFSETS:
            nr, nc = ri + dr, ci + dc
            if 0 <= nr < nrows and 0 <= nc < ncols and valid_mask[nr, nc] and dist_out[nr, nc] >= 0:
                dz = z0 - float(dem_arr[nr, nc])
                slp = dz / (dfac * cell_step)
                nd = int(dist_out[nr, nc])
                if slp > 0.0:
                    if slp > best_slope + 1e-12 or (abs(slp - best_slope) <= 1e-12 and nd < best_dist):
                        best_slope = slp
                        best_flat = nr * ncols + nc
                        best_dist = nd
                elif best_slope <= 0.0 and nd < d0 and nd < best_dist:
                    # Zona plana o micro-depresión residual: drenar hacia vecino más cercano a salida
                    best_flat = nr * ncols + nc
                    best_dist = nd

        if best_flat >= 0:
            down_idx[flat] = best_flat
            indegree[best_flat] += 1

    # 4. Verificación y ruptura iterativa de ciclos residuales en micro-depresiones
    #    (p. ej. si un MDE no fue rellenado o se remuestreó): Kahn detecta toda celda
    #    en ciclo y la redirige estrictamente por menor dist_out hasta lograr visited == n_valid (DAG 100%).
    valid_cells_idx = np.flatnonzero(valid_mask.ravel() & (dist_out.ravel() >= 0))
    n_valid = len(valid_cells_idx)
    facc = np.where(valid_mask.ravel() & (dist_out.ravel() >= 0), 1, 0).astype(np.int32)
    indeg_work = indegree.copy()
    for _pass in range(8):
        facc = np.where(valid_mask.ravel() & (dist_out.ravel() >= 0), 1, 0).astype(np.int32)
        topo_q: deque[int] = deque(
            int(idx) for idx in np.flatnonzero((facc > 0) & (indeg_work == 0))
        )
        visited = 0
        while topo_q:
            u = topo_q.popleft()
            visited += 1
            v = int(down_idx[u])
            if v >= 0:
                facc[v] += facc[u]
                indeg_work[v] -= 1
                if indeg_work[v] == 0:
                    topo_q.append(v)
        if visited >= n_valid:
            break
        # Romper cualquier celda aún en ciclo redirigiendo estrictamente hacia menor dist_out
        for u_arr in valid_cells_idx:
            u = int(u_arr)
            if u == out_flat or indeg_work[u] <= 0:
                continue
            ri, ci = divmod(u, ncols)
            d0 = int(dist_out[ri, ci])
            best_f = -1
            best_d = d0
            for dr, dc, _ in _D8_OFFSETS:
                nr, nc = ri + dr, ci + dc
                if 0 <= nr < nrows and 0 <= nc < ncols and valid_mask[nr, nc]:
                    nd = int(dist_out[nr, nc])
                    if 0 <= nd < best_d:
                        best_d = nd
                        best_f = nr * ncols + nc
            if best_f >= 0:
                down_idx[u] = best_f
        indeg_work = np.zeros(n_cells, dtype=np.int32)
        for u_arr in valid_cells_idx:
            v = int(down_idx[int(u_arr)])
            if v >= 0:
                indeg_work[v] += 1

    return down_idx, facc.reshape((nrows, ncols)), outlet_rc


def _snap_xy_to_stream(
    x_m: float,
    y_m: float,
    gt: tuple[float, ...],
    facc: np.ndarray,
    valid_mask: np.ndarray,
    snap_radius_px: int = 8,
) -> Optional[tuple[int, int]]:
    """Ajusta un punto (x, y) a la celda válida de mayor acumulación dentro de la ventana."""
    nrows, ncols = facc.shape
    c0 = int(round((x_m - gt[0]) / gt[1] - 0.5))
    r0 = int(round((y_m - gt[3]) / gt[5] - 0.5))
    r_lo = max(0, r0 - snap_radius_px)
    r_hi = min(nrows, r0 + snap_radius_px + 1)
    c_lo = max(0, c0 - snap_radius_px)
    c_hi = min(ncols, c0 + snap_radius_px + 1)
    if r_lo >= r_hi or c_lo >= c_hi:
        return None
    sub_valid = valid_mask[r_lo:r_hi, c_lo:c_hi]
    if not np.any(sub_valid):
        return None
    sub_acc = np.where(sub_valid, facc[r_lo:r_hi, c_lo:c_hi], -1)
    best_flat = int(np.argmax(sub_acc))
    br, bc = divmod(best_flat, c_hi - c_lo)
    return (r_lo + br, c_lo + bc)


def _label_subbasins_fast(
    down_idx: np.ndarray,
    valid_flat: np.ndarray,
    node_flats: list[int],
) -> np.ndarray:
    """Etiqueta cada celda válida con el índice (1..len(node_flats)) del primer nodo aguas abajo."""
    flat_to_sid = {f: idx + 1 for idx, f in enumerate(node_flats)}
    outlet_sid = len(node_flats)
    label_flat = np.zeros(len(down_idx), dtype=np.int32)
    for idx_cell in valid_flat:
        u = int(idx_cell)
        if label_flat[u] > 0:
            continue
        path: list[int] = []
        path_set: set[int] = set()
        cur = u
        assigned = 0
        while cur >= 0:
            if cur in flat_to_sid:
                assigned = flat_to_sid[cur]
                path.append(cur)
                break
            if label_flat[cur] > 0:
                assigned = int(label_flat[cur])
                break
            if cur in path_set:
                break
            path.append(cur)
            path_set.add(cur)
            nxt = int(down_idx[cur])
            if nxt == cur:
                break
            cur = nxt
        if assigned == 0:
            assigned = outlet_sid
        for p_cell in path:
            label_flat[p_cell] = assigned
    return label_flat


def _auto_select_junction_nodes(
    down_idx: np.ndarray,
    facc: np.ndarray,
    outlet_rc: tuple[int, int],
    target_subbasins: int = 4,
) -> list[tuple[int, int]]:
    """
    Selección automática guiada en dos etapas para cumplir con exactitud el
    número objetivo de subcuencas (`target_subbasins`, 2–10):
      1. Confluencias tributarias jerárquicas con relajación progresiva del
         umbral de rama (evitando micro-subcuencas espurias).
      2. Completado iterativo sobre el cauce principal interno de la subcuenca
         incremental más grande cuando no existen suficientes confluencias
         tributarias (cuencas alargadas o con pocos afluentes mayores).
    """
    nrows, ncols = facc.shape
    facc_flat = facc.ravel()
    total_cells = int(facc[outlet_rc[0], outlet_rc[1]])
    target_n = max(2, min(10, int(target_subbasins)))
    if total_cells < 30:
        return []

    out_flat = outlet_rc[0] * ncols + outlet_rc[1]
    min_abs_cells = max(10, int(total_cells * 0.035))
    valid_flat = np.flatnonzero(facc_flat > 0)

    # Mapa completo de hijos D8 (para confluencias y recorrido aguas arriba)
    all_children: dict[int, list[int]] = {}
    for u in valid_flat:
        ui = int(u)
        v = int(down_idx[ui])
        if v >= 0:
            all_children.setdefault(v, []).append(ui)

    selected_flats: list[int] = []
    seen_flats: set[int] = {out_flat}

    # Longitud en pasos D8 del cauce principal para escalar la separacion minima entre nodos
    # (evita tramos degenerados pegados a Out en cuencas grandes, p. ej. 300 m en 87 km)
    main_steps = 0
    cur_m = out_flat
    while True:
        chs_m = all_children.get(cur_m)
        if not chs_m:
            break
        nxt_m = max(chs_m, key=lambda idx: int(facc_flat[idx]))
        if nxt_m == cur_m:
            break
        main_steps += 1
        cur_m = nxt_m
    min_sep_steps = max(4, min(40, int(round(main_steps * 0.05))))

    def _is_too_close(cand_flat: int) -> bool:
        # Evita nodos a < min_sep_steps aguas abajo de otro nodo (incluyendo la salida Out!)
        cur = cand_flat
        for _ in range(min_sep_steps):
            nxt = int(down_idx[cur])
            if nxt < 0:
                break
            if nxt in seen_flats:
                return True
            cur = nxt
        # Evita nodos a < min_sep_steps aguas arriba de otro nodo ya elegido
        for prev_f in selected_flats:
            cur = prev_f
            for _ in range(min_sep_steps):
                nxt = int(down_idx[cur])
                if nxt < 0:
                    break
                if nxt == cand_flat:
                    return True
                cur = nxt
        return False

    # Etapa 1: Confluencias tributarias con umbral relajado progresivamente
    # Mantener etiquetas y conteos actuales en caché para prefiltrar candidatos en O(1)
    # y evitar recalcular _label_subbasins_fast decenas de veces en MDEs grandes.
    cur_lbls = _label_subbasins_fast(down_idx, valid_flat, [out_flat])
    cur_counts = np.bincount(cur_lbls, minlength=2)
    base_frac = 1.0 / (target_n + 1.5)
    frac_schedule = sorted(
        {base_frac, min(base_frac, 0.12), 0.08, 0.055, 0.04},
        reverse=True,
    )
    for frac in frac_schedule:
        if len(selected_flats) >= target_n - 1:
            break
        min_branch = max(min_abs_cells, int(total_cells * frac))
        candidates: list[tuple[int, int]] = []
        for junc_flat, ch_list in all_children.items():
            big_ch = [c for c in ch_list if int(facc_flat[c]) >= min_branch]
            if len(big_ch) >= 2:
                big_ch.sort(key=lambda idx: int(facc_flat[idx]), reverse=True)
                for b_flat in big_ch:
                    if b_flat not in seen_flats:
                        candidates.append((int(facc_flat[b_flat]), b_flat))
        candidates.sort(key=lambda t: t[0], reverse=True)
        trials = 0
        for _, bflat in candidates:
            if len(selected_flats) >= target_n - 1 or trials >= 24:
                break
            if bflat in seen_flats or _is_too_close(bflat):
                continue
            # Prefiltro O(1): la subcuenca receptora actual debe tener al menos 2*min_abs_cells
            host_sid = int(cur_lbls[bflat])
            if host_sid <= 0 or int(cur_counts[host_sid]) < 2 * min_abs_cells:
                continue
            trials += 1
            trial_nodes = selected_flats + [bflat, out_flat]
            lbls = _label_subbasins_fast(down_idx, valid_flat, trial_nodes)
            counts = np.bincount(lbls, minlength=len(trial_nodes) + 1)[1:]
            if int(np.min(counts)) >= min_abs_cells:
                selected_flats.append(bflat)
                seen_flats.add(bflat)
                cur_lbls = lbls
                cur_counts = np.bincount(cur_lbls, minlength=len(trial_nodes) + 1)

    # Etapa 2: Completado iterativo dividiendo la subcuenca incremental más grande
    # a lo largo de su cauce principal interno hasta alcanzar target_n subcuencas
    max_iters = target_n * 3
    it_count = 0
    while len(selected_flats) < target_n - 1 and it_count < max_iters:
        it_count += 1
        cur_nodes = selected_flats + [out_flat]
        lbls = _label_subbasins_fast(down_idx, valid_flat, cur_nodes)
        counts = np.bincount(lbls, minlength=len(cur_nodes) + 1)

        # Elegir la subcuenca incremental más grande susceptible de partición
        ranked_sids = sorted(
            range(1, len(cur_nodes) + 1),
            key=lambda s: int(counts[s]),
            reverse=True,
        )
        added_this_round = False
        for sid in ranked_sids:
            if int(counts[sid]) < 2 * min_abs_cells:
                continue
            # Trazar cauce principal estrictamente dentro de la subcuenca `sid`
            start_flat = cur_nodes[sid - 1]
            sub_path: list[int] = [start_flat]
            cur = start_flat
            while True:
                chs = [c for c in all_children.get(cur, []) if int(lbls[c]) == sid]
                if not chs:
                    break
                nxt_up = max(chs, key=lambda idx: int(facc_flat[idx]))
                if nxt_up == cur:
                    break
                sub_path.append(nxt_up)
                cur = nxt_up
            if len(sub_path) < 5:
                continue

            # Conteo exacto O(|sid|) del área interna que drena a cada celda de `sid`
            # (ordenando por facc ascendente => orden topológico garantizado)
            sid_cells = np.flatnonzero(lbls == sid)
            order_sid = sid_cells[np.argsort(facc_flat[sid_cells])]
            sub_acc: dict[int, int] = {}
            for u_c in order_sid:
                ui = int(u_c)
                acc_u = sub_acc.get(ui, 0) + 1
                sub_acc[ui] = acc_u
                v_c = int(down_idx[ui])
                if v_c >= 0 and int(lbls[v_c]) == sid:
                    sub_acc[v_c] = sub_acc.get(v_c, 0) + acc_u

            # Buscar celda sobre el cauce interno cuya área incremental esté
            # más cerca del 50 % del área de esta subcuenca
            sub_total = int(counts[sid])
            target_half = sub_total * 0.50
            best_cand = None
            best_err = 1e18
            lo_idx = max(2, int(len(sub_path) * 0.15))
            hi_idx = min(len(sub_path) - 2, int(len(sub_path) * 0.85))
            if hi_idx <= lo_idx:
                lo_idx, hi_idx = 1, len(sub_path) - 1
            for pos in range(lo_idx, hi_idx + 1):
                c_flat = sub_path[pos]
                if c_flat in seen_flats or _is_too_close(c_flat):
                    continue
                new_sub_cnt = int(sub_acc.get(c_flat, 0))
                rem_sub_cnt = sub_total - new_sub_cnt
                if new_sub_cnt >= min_abs_cells and rem_sub_cnt >= min_abs_cells:
                    err = abs(new_sub_cnt - target_half)
                    if err < best_err:
                        best_err = err
                        best_cand = c_flat
            if best_cand is not None:
                selected_flats.append(best_cand)
                seen_flats.add(best_cand)
                added_this_round = True
                break
        if not added_this_round:
            break

    return [(f // ncols, f % ncols) for f in selected_flats]


def _extract_zonal_mean_from_vector(
    sub_geom: ogr.Geometry,
    vector_shp_path: Optional[str | Path],
    value_field: str,
    fallback_val: float,
) -> float:
    """Calcula el promedio ponderado por área de un campo numérico en un polígono."""
    if not vector_shp_path or not Path(vector_shp_path).is_file():
        return fallback_val
    ds = ogr.Open(str(vector_shp_path), 0)
    if ds is None:
        return fallback_val
    try:
        lyr = ds.GetLayer(0)
        defn = lyr.GetLayerDefn()
        fields_up = {defn.GetFieldDefn(i).GetName().upper(): defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())}
        real_field = fields_up.get(value_field.upper())
        if not real_field:
            return fallback_val
        lyr.SetSpatialFilter(sub_geom)
        num = 0.0
        den = 0.0
        for feat in lyr:
            g = feat.GetGeometryRef()
            val = feat.GetField(real_field)
            if g is None or g.IsEmpty() or val is None:
                continue
            try:
                fval = float(val)
            except (TypeError, ValueError):
                continue
            inter = sub_geom.Intersection(g)
            if inter is not None and not inter.IsEmpty():
                a = float(inter.GetArea())
                if a > 0.0:
                    num += a * fval
                    den += a
        return (num / den) if den > 1e-6 else fallback_val
    finally:
        ds = None


def _extract_zonal_cn_from_land_cover(
    sub_geom: ogr.Geometry,
    land_cover_shp_path: Optional[str | Path],
    cn_by_code: dict[str, float],
    fallback_cn: float,
) -> float:
    """Calcula CN ponderado por área dentro de una subcuenca usando la capa CLC."""
    if not land_cover_shp_path or not Path(land_cover_shp_path).is_file() or not cn_by_code:
        return fallback_cn
    ds = ogr.Open(str(land_cover_shp_path), 0)
    if ds is None:
        return fallback_cn
    try:
        lyr = ds.GetLayer(0)
        defn = lyr.GetLayerDefn()
        fields_up = {defn.GetFieldDefn(i).GetName().upper(): defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())}
        code_field = None
        for cand in ("COD_CLC", "CLC_COD", "CODIGO", "NIVEL_3", "CODE"):
            if cand in fields_up:
                code_field = fields_up[cand]
                break
        if not code_field:
            return fallback_cn
        lyr.SetSpatialFilter(sub_geom)
        num = 0.0
        den = 0.0
        for feat in lyr:
            g = feat.GetGeometryRef()
            code_raw = str(feat.GetField(code_field) or "").strip()
            if g is None or g.IsEmpty() or not code_raw:
                continue
            cn_val = cn_by_code.get(code_raw)
            if cn_val is None:
                continue
            inter = sub_geom.Intersection(g)
            if inter is not None and not inter.IsEmpty():
                a = float(inter.GetArea())
                if a > 0.0:
                    num += a * float(cn_val)
                    den += a
        return round(num / den, 2) if den > 1e-6 else fallback_cn
    finally:
        ds = None


def _estimate_subbasin_tc_min(
    length_km: float,
    delta_h_m: float,
    area_km2: float,
    mean_h_m: float,
    slope_ch_mm: Optional[float] = None,
) -> float:
    """
    Estima Tc [min] de la subcuenca con el mismo motor de dominio físico del Paso 4:
      - Usa la pendiente real del cauce principal S_10_85 (si está disponible) en lugar
        de ΔH_divisoria / Lc para evitar sesgos de ladera en cuencas medianas/grandes.
      - Filtra ecuaciones por dominio de área y pendiente:
          * Micro/pequeña (A <= 50 km²): Kirpich, Témez, Bransby-Williams (+ Giandotti si A >= 25)
          * Mediana/grande (A > 50 km²): Témez, Giandotti, Bransby-Williams (+ Johnstone-Cross si 65–4200 km²)
    """
    l_km = max(0.05, float(length_km))
    l_m = l_km * 1000.0
    dh_m = max(0.5, float(delta_h_m))
    if slope_ch_mm is not None and math.isfinite(float(slope_ch_mm)) and float(slope_ch_mm) > 0.0:
        s_m_m = max(0.00005, float(slope_ch_mm))
    else:
        s_m_m = max(0.00005, dh_m / l_m)
    a_km2 = max(0.01, float(area_km2))
    hm = max(1.0, float(mean_h_m))

    cands: list[float] = []
    # Témez (1978) — dominio amplio hasta 5000 km²
    cands.append(0.3 * ((l_km / (s_m_m ** 0.25)) ** 0.76) * 60.0)
    # Bransby-Williams (1922) — dominio amplio rural (L en km, A en km², S en m/m)
    s_pct = s_m_m * 100.0
    cands.append(14.6 * l_km * (a_km2 ** -0.1) * (s_pct ** -0.2))
    # Kirpich (1940) — solo cuencas pequeñas (A <= 50 km² y S >= 0.001)
    if a_km2 <= 50.0 and s_m_m >= 0.001:
        cands.append(0.0195 * (l_m ** 0.77) * (s_m_m ** -0.385))
    # Giandotti (1934) — cuencas medianas y grandes (A >= 25 km²)
    if a_km2 >= 25.0:
        cands.append(((4.0 * math.sqrt(a_km2) + 1.5 * l_km) / (0.8 * math.sqrt(hm))) * 60.0)
    # Johnstone-Cross (1949) — 65 a 4200 km²
    if 65.0 <= a_km2 <= 4200.0:
        cands.append(60.0 * 3.258 * math.sqrt(l_km / math.sqrt(s_m_m)))

    tc_med = float(np.median(cands))
    return round(max(5.0, min(9000.0, tc_med)), 2)


def _estimate_kirpich_tc_min(length_km: float, delta_h_m: float) -> float:
    """Estima Tc [min] por Kirpich (1940) acotado al rango físico [5.0, 2400.0] min."""
    l_m = max(50.0, float(length_km) * 1000.0)
    s_m_m = max(0.001, float(delta_h_m) / l_m)
    tc_min = 0.0195 * (l_m ** 0.77) * (s_m_m ** -0.385)
    return round(max(5.0, min(2400.0, tc_min)), 2)


class SemiDistributedEngine:
    """
    Orquestador completo del Modo Semi-distribuido (Estilo HEC-HMS Ligero):
      1. `delineate_subbasins(...)`: partición D8 exacta + DAG + shapefiles.
      2. `run_simulation(...)`: convolución por subcuenca + tránsito DAG +
         comparativa Agregado vs. Semi-distribuido.
      3. `export_hec_hms_basin(...)`: generador nativo `.basin` compatible con HEC-HMS 4.x.
    """

    @staticmethod
    def delineate_subbasins(
        *,
        dem_basin_tif: str | Path,
        output_dir: str | Path,
        mode: str = "auto",
        target_subbasins: int = 4,
        user_points_xy: Optional[list[tuple[float, float]]] = None,
        outlet_xy: Optional[tuple[float, float]] = None,
        land_cover_shp: Optional[str | Path] = None,
        cn_by_code: Optional[dict[str, float]] = None,
        default_cn: float = 72.0,
        roughness_shp: Optional[str | Path] = None,
        default_reach_n: float = 0.035,
        thiessen_gpkg: Optional[str | Path] = None,
        station_p10_map: Optional[dict[str, float]] = None,
        basin_p10_mm: Optional[float] = None,
        station_quantiles_by_tr: Optional[dict[str, dict[str, float]]] = None,
        basin_quantiles_by_tr: Optional[dict[str, float]] = None,
        isohyet_rasters_by_tr: Optional[dict[str, str | Path]] = None,
        log_callback: Optional[Callable[[str], None]] = None,
    ) -> dict:
        """
        Particiona la cuenca en subcuencas incrementales exactas (modo 'auto' o
        'manual_points'), construye la topología DAG (Subcuencas, Tramos,
        Confluencias) y exporta `subcuencas_hechms.shp` y `tramos_hechms.shp`.
        """
        log = log_callback or (lambda _m: None)
        dem_path = Path(dem_basin_tif)
        if not dem_path.is_file():
            raise FileNotFoundError(f"No se encontró el MDE recortado de la cuenca: {dem_path.as_posix()}")

        ds = gdal.Open(str(dem_path), gdal.GA_ReadOnly)
        if ds is None:
            raise RuntimeError(f"No se pudo abrir el MDE de cuenca: {dem_path.as_posix()}")

        try:
            band = ds.GetRasterBand(1)
            dem_arr = band.ReadAsArray().astype(np.float64)
            nodata = band.GetNoDataValue()
            gt = ds.GetGeoTransform()
            srs_wkt = ds.GetProjection()
        finally:
            ds = None

        srs = osr.SpatialReference()
        if srs_wkt:
            srs.ImportFromWkt(srs_wkt)
        if srs.IsGeographic():
            raise ValueError(
                "El MDE de la cuenca está en coordenadas geográficas; "
                "se requiere un CRS métrico proyectado (p. ej. EPSG:9377)."
            )

        valid_mask = np.isfinite(dem_arr)
        if nodata is not None:
            valid_mask &= (dem_arr != nodata)

        dx_m = abs(float(gt[1]))
        dy_m = abs(float(gt[5]))
        cell_area_km2 = (dx_m * dy_m) / 1_000_000.0
        nrows, ncols = dem_arr.shape

        # Determinar salida en píxeles
        outlet_rc = None
        if outlet_xy is not None:
            c_o = int(round((outlet_xy[0] - gt[0]) / gt[1] - 0.5))
            r_o = int(round((outlet_xy[1] - gt[3]) / gt[5] - 0.5))
            # Buscar en vecindad 5x5 la celda válida de menor elevación
            r_lo, r_hi = max(0, r_o - 4), min(nrows, r_o + 5)
            c_lo, c_hi = max(0, c_o - 4), min(ncols, c_o + 5)
            sub_v = valid_mask[r_lo:r_hi, c_lo:c_hi]
            if np.any(sub_v):
                sub_z = np.where(sub_v, dem_arr[r_lo:r_hi, c_lo:c_hi], 1e18)
                br, bc = divmod(int(np.argmin(sub_z)), c_hi - c_lo)
                outlet_rc = (r_lo + br, c_lo + bc)

        down_idx, facc, outlet_rc = _compute_d8_tree_on_basin_dem(
            dem_arr, valid_mask, dx_m, dy_m, outlet_rc=outlet_rc
        )

        # Elegir nodos internos según modo ('auto' vs 'manual_points' vs 'hybrid')
        internal_rcs: list[tuple[int, int]] = []
        if mode in ("manual_points", "hybrid") and user_points_xy:
            for px, py in user_points_xy:
                snapped = _snap_xy_to_stream(px, py, gt, facc, valid_mask, snap_radius_px=4)
                if snapped is not None and snapped != outlet_rc and snapped not in internal_rcs:
                    internal_rcs.append(snapped)

        if mode == "auto" or (mode == "hybrid" and not internal_rcs):
            auto_rcs = _auto_select_junction_nodes(
                down_idx, facc, outlet_rc, target_subbasins=target_subbasins
            )
            for rc in auto_rcs:
                if rc != outlet_rc and rc not in internal_rcs:
                    internal_rcs.append(rc)

        # Asignar IDs de nodo: 1..M internos + (M+1) salida principal
        node_rcs = list(internal_rcs) + [outlet_rc]
        node_flats = [r * ncols + c for r, c in node_rcs]
        flat_to_subid = {f: idx + 1 for idx, f in enumerate(node_flats)}
        outlet_subid = len(node_flats)

        # Etiquetar CADA celda válida con el primer nodo encontrado aguas abajo (partición exacta 100%)
        label_flat = np.zeros(nrows * ncols, dtype=np.int32)
        for idx_cell in np.flatnonzero(valid_mask.ravel()):
            u = int(idx_cell)
            if label_flat[u] > 0:
                continue
            path: list[int] = []
            path_set: set[int] = set()
            cur = u
            assigned = 0
            while cur >= 0:
                if cur in flat_to_subid:
                    assigned = flat_to_subid[cur]
                    path.append(cur)
                    break
                if label_flat[cur] > 0:
                    assigned = int(label_flat[cur])
                    break
                if cur in path_set:
                    break
                path.append(cur)
                path_set.add(cur)
                nxt = int(down_idx[cur])
                if nxt == cur:
                    break
                cur = nxt
            if assigned == 0:
                assigned = outlet_subid
            for p_cell in path:
                label_flat[p_cell] = assigned

        label_grid = label_flat.reshape((nrows, ncols))

        # Eliminar nodos que quedaron con 0 celdas (caso degenerado)
        active_ids = sorted(int(v) for v in np.unique(label_grid) if v > 0)
        if not active_ids:
            raise ValueError("No se pudieron delimitar subcuencas válidas sobre el MDE.")

        # Vectorizar cada subcuenca con gdal.Polygonize (en memoria, sin dependencias externas)
        mem_r_drv = gdal.GetDriverByName("MEM")
        lbl_ds = mem_r_drv.Create("", ncols, nrows, 1, gdal.GDT_Int32)
        lbl_ds.SetGeoTransform(gt)
        if srs_wkt:
            lbl_ds.SetProjection(srs_wkt)
        lbl_band = lbl_ds.GetRasterBand(1)
        lbl_band.SetNoDataValue(0)
        lbl_band.WriteArray(label_grid)

        mem_v_drv = ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")
        mem_v_ds = mem_v_drv.CreateDataSource("mem_subbasins")
        mem_v_lyr = mem_v_ds.CreateLayer("subs", srs=srs if srs_wkt else None)
        mem_v_lyr.CreateField(ogr.FieldDefn("SUB_ID", ogr.OFTInteger))
        gdal.Polygonize(lbl_band, lbl_band, mem_v_lyr, 0, [], callback=None)
        lbl_ds = None

        sub_geoms: dict[int, ogr.Geometry] = {}
        for feat in mem_v_lyr:
            sid = int(feat.GetField("SUB_ID") or 0)
            g = feat.GetGeometryRef()
            if sid <= 0 or g is None or g.IsEmpty():
                continue
            gc = g.Clone()
            gc.FlattenTo2D()
            if not gc.IsValid():
                gc = gc.Buffer(0)
            sub_geoms[sid] = gc if sid not in sub_geoms else sub_geoms[sid].Union(gc)
        mem_v_ds = None

        def _rc_to_xy(rc: tuple[int, int]) -> tuple[float, float]:
            return (
                float(gt[0] + (rc[1] + 0.5) * gt[1]),
                float(gt[3] + (rc[0] + 0.5) * gt[5]),
            )

        # Fusión topológica de confluencias: si 2+ subcuencas hermanas drenan a la misma
        # celda de confluencia (a 1–2 píxeles D8 de distancia), comparten un único nodo J
        # y un único tramo aguas abajo (evita tramos paralelos duplicados en el mismo cauce).
        conf_groups: dict[int, list[int]] = {}
        sid_conf_flat: dict[int, int] = {}
        for sid in active_ids:
            if sid == outlet_subid:
                continue
            s_flat = node_flats[sid - 1]
            nxt1 = int(down_idx[s_flat])
            # Detectar si otro nodo interno comparte el mismo píxel aguas abajo (confluencia directa)
            anchor = nxt1 if (nxt1 >= 0 and nxt1 not in flat_to_subid) else s_flat
            conf_groups.setdefault(anchor, []).append(sid)

        sid_to_junc_id: dict[int, str] = {outlet_subid: "Out"}
        canon_junc_info: dict[str, dict] = {}
        for anchor, grp in sorted(conf_groups.items(), key=lambda kv: min(kv[1])):
            grp_sorted = sorted(grp)
            canon_sid = grp_sorted[0]
            j_name = f"J{canon_sid}"
            # Si hay 2+ tributarios confluyendo, ubicar el nodo compartido en la celda de unión
            j_flat = anchor if len(grp_sorted) >= 2 else node_flats[canon_sid - 1]
            for g_sid in grp_sorted:
                sid_to_junc_id[g_sid] = j_name
                sid_conf_flat[g_sid] = j_flat
            canon_junc_info[j_name] = {
                "canon_sid": canon_sid,
                "j_flat": j_flat,
                "j_rc": divmod(j_flat, ncols),
                "member_sids": grp_sorted,
            }

        # Extraer UN tramo de tránsito (Reach) por cada nodo interno canónico hacia el siguiente nodo
        reaches: list[dict] = []
        reach_geoms: dict[str, ogr.Geometry] = {}
        downstream_node_of: dict[str, Optional[str]] = {"Out": None}

        # Mapa de celda de parada -> j_name destino (incluye celdas de nodos y confluencias)
        stop_flat_to_jname: dict[int, str] = {node_flats[outlet_subid - 1]: "Out"}
        for sid in active_ids:
            if sid != outlet_subid:
                stop_flat_to_jname[node_flats[sid - 1]] = sid_to_junc_id[sid]
        for jn, jinfo in canon_junc_info.items():
            stop_flat_to_jname[jinfo["j_flat"]] = jn

        for j_name, jinfo in canon_junc_info.items():
            canon_sid = jinfo["canon_sid"]
            start_flat = jinfo["j_flat"]
            start_rc = jinfo["j_rc"]
            cur = int(down_idx[start_flat])
            coords_xy: list[tuple[float, float]] = [_rc_to_xy(start_rc)]
            length_m = 0.0
            prev_rc = start_rc
            target_jname = "Out"
            target_rc = outlet_rc

            steps = 0
            seen_reach: set[int] = {start_flat}
            while cur >= 0 and steps < nrows * ncols:
                if cur in seen_reach:
                    break
                seen_reach.add(cur)
                steps += 1
                cr, cc = divmod(cur, ncols)
                coords_xy.append(_rc_to_xy((cr, cc)))
                length_m += math.hypot((cc - prev_rc[1]) * dx_m, (cr - prev_rc[0]) * dy_m)
                prev_rc = (cr, cc)
                hit_jn = stop_flat_to_jname.get(cur)
                if hit_jn is not None and hit_jn != j_name:
                    target_jname = hit_jn
                    target_rc = (cr, cc)
                    break
                nxt = int(down_idx[cur])
                if nxt == cur:
                    break
                cur = nxt

            downstream_node_of[j_name] = target_jname
            r_up, c_up = start_rc
            r_dn, c_dn = target_rc
            z_up = float(dem_arr[r_up, c_up])
            z_dn = float(dem_arr[r_dn, c_dn])
            len_eff = max(dx_m, length_m)
            # Piso físico realista 0.00005 m/m (0.005%) para no acelerar artificialmente ríos de llanura
            slp_m_m = max(0.00005, (z_up - z_dn) / len_eff)

            line = ogr.Geometry(ogr.wkbLineString)
            for xv, yv in coords_xy:
                line.AddPoint_2D(xv, yv)

            up_area_km2 = float(facc[r_up, c_up]) * cell_area_km2
            b_est = round(max(1.5, 2.2 * (max(0.2, up_area_km2) ** 0.40)), 2)

            # Rugosidad del tramo: muestrear de rugosidad_manning.shp si existe (solo cauce/baja)
            n_reach = float(default_reach_n)
            if roughness_shp and Path(roughness_shp).is_file():
                n_sample = _extract_zonal_mean_from_vector(
                    line.Buffer(max(dx_m, 10.0)), roughness_shp, "MANNING_N", default_reach_n
                )
                # Acotar rugosidad de cauce activo a [0.025, 0.080] para no asignar n=0.14 de dosel al lecho
                n_reach = round(max(0.025, min(0.080, n_sample)), 3)

            rid = f"R{canon_sid}"
            reach_geoms[rid] = line
            reaches.append({
                "id": rid,
                "from_node": j_name,
                "to_node": target_jname,
                "from_sub_id": canon_sid,
                "to_sub_id": outlet_subid if target_jname == "Out" else canon_junc_info[target_jname]["canon_sid"],
                "length_m": round(len_eff, 1),
                "slope_m_m": round(slp_m_m, 5),
                "manning_n": n_reach,
                "bottom_width_m": b_est,
                "side_slope_hv": 2.0,
                "method": "muskingum_cunge",
                "lag_min": None,
            })

        # Construir ficha paramétrica de cada subcuenca incremental
        # Precalcular pendiente local (%) sobre el MDE válido para clasificar HU por subcuenca
        dem_filled_grad = np.where(valid_mask, dem_arr, np.nan)
        mean_z_global = float(np.nanmean(dem_filled_grad)) if np.any(valid_mask) else 0.0
        dem_for_grad = np.where(valid_mask, dem_arr, mean_z_global)
        gy, gx = np.gradient(dem_for_grad, dy_m, dx_m)
        slope_pct_grid = np.hypot(gx, gy) * 100.0

        # Normalizar diccionarios de cuantiles multi-Tr (retrocompatible con station_p10_map)
        st_q_by_tr: dict[str, dict[str, float]] = {}
        for st_c, qd in (station_quantiles_by_tr or {}).items():
            clean_q = {str(int(float(k))): float(v) for k, v in (qd or {}).items() if v is not None}
            if clean_q:
                st_q_by_tr[str(st_c).strip()] = clean_q
        if not st_q_by_tr and station_p10_map:
            for st_c, v10 in station_p10_map.items():
                if v10 is not None:
                    st_q_by_tr[str(st_c).strip()] = {"10": float(v10)}

        basin_q_map: dict[str, float] = {
            str(int(float(k))): float(v)
            for k, v in (basin_quantiles_by_tr or {}).items()
            if v is not None and float(v) > 0.0
        }
        if not basin_q_map and basin_p10_mm is not None and float(basin_p10_mm) > 0.0:
            basin_q_map["10"] = float(basin_p10_mm)

        iso_rasters = {
            str(int(float(k))): str(v)
            for k, v in (isohyet_rasters_by_tr or {}).items()
            if v and Path(str(v)).is_file()
        }

        subbasins: list[dict] = []
        cn_lookup = dict(cn_by_code or {})
        total_area_km2 = 0.0

        for sid in active_ids:
            mask_s = (label_grid == sid)
            n_px = int(np.sum(mask_s))
            geom = sub_geoms.get(sid)
            area_km2 = (float(geom.GetArea()) / 1_000_000.0) if (geom is not None and not geom.IsEmpty()) else (n_px * cell_area_km2)
            total_area_km2 += area_km2

            zs = dem_arr[mask_s]
            z_min = float(np.min(zs))
            z_max = float(np.max(zs))
            z_mean = float(np.mean(zs))
            dh_m = max(1.0, z_max - z_min)
            slp_vals = slope_pct_grid[mask_s]
            mean_slope_pct = round(float(np.nanmean(slp_vals)) if slp_vals.size > 0 else (dh_m / 1000.0), 2)
            pct_flat_lt7 = round(float(np.mean(slp_vals < 7.0) * 100.0) if slp_vals.size > 0 else 0.0, 1)
            hi_local = round(max(0.05, min(0.95, (z_mean - z_min) / max(dh_m, 1.0))), 3)

            # Longitud hidráulica REAL sobre el árbol D8 dentro de la subcuenca (captura meandros y sinuosidad)
            rc_node = node_rcs[sid - 1]
            node_xy = _rc_to_xy(rc_node)
            node_flat_s = rc_node[0] * ncols + rc_node[1]
            sid_cells = np.flatnonzero(label_flat == sid)
            # Procesar desde el nodo hacia arriba ordenando por facc descendente (O(|S|))
            facc_flat_s = facc.ravel()
            order_desc = sid_cells[np.argsort(facc_flat_s[sid_cells])[::-1]]
            d8_dist: dict[int, float] = {node_flat_s: 0.0}
            max_d8_m = 0.0
            far_flat = node_flat_s
            for u_c in order_desc:
                ui = int(u_c)
                if ui == node_flat_s:
                    continue
                v_c = int(down_idx[ui])
                if v_c in d8_dist:
                    ur, uc = divmod(ui, ncols)
                    vr, vc = divmod(v_c, ncols)
                    step_m = math.hypot((uc - vc) * dx_m, (ur - vr) * dy_m)
                    du = d8_dist[v_c] + step_m
                    d8_dist[ui] = du
                    if du > max_d8_m:
                        max_d8_m = du
                        far_flat = ui
            time_area_hist: Optional[dict] = None
            s_ch_mm: Optional[float] = None
            if max_d8_m > 10.0:
                lc_km = max(0.15, max_d8_m / 1000.0)
                fr, fc = divmod(far_flat, ncols)
                z_head = float(dem_arr[fr, fc])
                z_out_s = float(dem_arr[rc_node[0], rc_node[1]])
                dh_ch_m = max(0.5, z_head - z_out_s)

                # Trazar perfil longitudinal del cauce principal D8 de la subcuenca -> pendiente S_10_85 real
                ch_d_m: list[float] = []
                ch_z_m: list[float] = []
                cur_ch = far_flat
                guard = 0
                while cur_ch in d8_dist and guard <= len(d8_dist) + 2:
                    guard += 1
                    chr_r, chr_c = divmod(cur_ch, ncols)
                    ch_d_m.append(float(d8_dist[cur_ch]))
                    ch_z_m.append(float(dem_arr[chr_r, chr_c]))
                    if cur_ch == node_flat_s:
                        break
                    nxt_ch = int(down_idx[cur_ch])
                    if nxt_ch == cur_ch:
                        break
                    cur_ch = nxt_ch
                if len(ch_d_m) >= 6:
                    # Ordenar de salida (0) hacia cabecera (max_d8_m)
                    d_arr = np.asarray(ch_d_m[::-1], dtype=float)
                    z_arr = np.asarray(ch_z_m[::-1], dtype=float)
                    z10 = float(np.interp(0.10 * max_d8_m, d_arr, z_arr))
                    z85 = float(np.interp(0.85 * max_d8_m, d_arr, z_arr))
                    if z85 > z10 and (0.75 * max_d8_m) > 10.0:
                        s_ch_mm = max(0.00005, (z85 - z10) / (0.75 * max_d8_m))
                if s_ch_mm is None:
                    s_ch_mm = max(0.00005, dh_ch_m / max_d8_m)

                # Curva tiempo–área real del MDE para HU de Clark local (20 intervalos)
                if len(d8_dist) >= 20:
                    dist_vals = np.fromiter(d8_dist.values(), dtype=float) / max_d8_m
                    bins = np.linspace(0.0, 1.0, 21)
                    counts_h, _ = np.histogram(dist_vals, bins=bins)
                    cum_a = np.concatenate([[0.0], np.cumsum(counts_h) / max(1, len(dist_vals))])
                    cum_a[-1] = 1.0
                    time_area_hist = {
                        "available": True,
                        "t_frac": [round(float(x), 4) for x in bins],
                        "cum_area_frac": [round(float(y), 5) for y in cum_a],
                    }
            else:
                coords_s = np.argwhere(mask_s)
                dists_m = np.hypot(
                    (coords_s[:, 1] - rc_node[1]) * dx_m,
                    (coords_s[:, 0] - rc_node[0]) * dy_m,
                )
                lc_km = max(0.15, (float(np.max(dists_m)) * 1.25) / 1000.0)
                dh_ch_m = dh_m
                s_ch_mm = max(0.00005, dh_ch_m / (lc_km * 1000.0))
            hm_rel = max(1.0, z_mean - z_min)
            tc_min = _estimate_subbasin_tc_min(lc_km, dh_ch_m, area_km2, hm_rel, slope_ch_mm=s_ch_mm)
            s_ch_pct = round(max(0.005, float(s_ch_mm) * 100.0), 3)

            # Índices morfométricos locales y recomendación individual de HU / PRF
            ff_local = round(min(2.5, area_km2 / max(lc_km ** 2, 0.01)), 3)
            perim_km = 0.0
            if geom is not None and not geom.IsEmpty():
                bndry = geom.Boundary()
                if bndry is not None:
                    perim_km = float(bndry.Length()) / 1000.0
            kc_local = round((0.282 * perim_km / math.sqrt(max(area_km2, 1e-6))) if perim_km > 0.0 else 1.35, 3)

            cn_local = _extract_zonal_cn_from_land_cover(geom, land_cover_shp, cn_lookup, default_cn) if geom else default_cn
            n_local = _extract_zonal_mean_from_vector(geom, roughness_shp, "MANNING_N", 0.055) if geom else 0.055

            sub_morpho_payload = {
                "shape": {
                    "form_factor_ff": ff_local,
                    "compactness_kc": kc_local,
                    "elongation_ratio_re": round(min(1.5, 1.128 * math.sqrt(area_km2) / max(lc_km, 0.1)), 3),
                },
                "relief": {
                    "mean_slope_percent": mean_slope_pct,
                    "pct_flat_lt7": pct_flat_lt7,
                    "hypsometric_integral": hi_local,
                },
                "main_channel": {
                    "length_km": lc_km,
                    "slope_simple_pct": s_ch_pct,
                    "length_to_centroid_km": 0.5 * lc_km,
                },
                "time_of_concentration": {"summary": {"median_minutes": tc_min}},
            }
            rec_sub = recommend_runoff_methods(
                area_km2=area_km2,
                morpho_payload=sub_morpho_payload,
                has_cn=True,
                cn_amc2=cn_local,
            )
            sug_p = rec_sub.get("suggested_params") or {}
            sug_prf = int(sug_p.get("prf", 484))
            sug_r_ratio = round(float(sug_p.get("clark_r_ratio", 0.50)), 2)
            # En subcuencas medianas/grandes cuyo cauce principal es plano (S_10-85 <= 0.25 %),
            # el almacenamiento en vega/llanura controla la laminación aunque existan laderas medias.
            lowland_channel = bool(s_ch_pct <= 0.25 and area_km2 >= 50.0)
            if lowland_channel:
                sug_r_ratio = round(max(sug_r_ratio, 0.64 if s_ch_pct <= 0.10 else 0.58), 2)
            # Mapear método recomendado a clave de HU semi-distribuido ('scs', 'clark', 'snyder')
            prim_key = str(rec_sub.get("primary_method") or "scs_uh")
            if lowland_channel or (prim_key == "clark_uh" and (mean_slope_pct < 12.0 or pct_flat_lt7 >= 65.0)):
                sug_uh = "clark"
                uh_lbl = f"Clark (ρ={sug_r_ratio:.2f})"
            elif prim_key == "snyder_uh":
                sug_uh = "snyder"
                uh_lbl = f"Snyder (Ct={float(sug_p.get('ct', 1.65)):.2f})"
            else:
                sug_uh = "scs"
                uh_lbl = f"SCS (PRF={sug_prf})"
            uh_reason = (
                f"S={mean_slope_pct:.1f}%, S_ch={s_ch_pct:.2f}%, Ff={ff_local:.2f}, CN={cn_local:.0f} → "
                f"{'Llanura aluvial (cauce plano)' if lowland_channel else rec_sub.get('regime_label', '')}"
            )

            # Pesos Thiessen locales y factores de precipitación por Tr
            st_weights = _extract_subbasin_thiessen_weights(geom, thiessen_gpkg) if (geom and thiessen_gpkg) else {}
            if st_weights:
                st_sorted = sorted(
                    [(c, w) for c, w in st_weights.items() if float(w) >= 0.5],
                    key=lambda kv: kv[1],
                    reverse=True,
                ) or sorted(st_weights.items(), key=lambda kv: kv[1], reverse=True)[:1]
                stations_summary = " · ".join(f"{c} ({w:.0f}%)" for c, w in st_sorted[:3])
            else:
                stations_summary = "Uniforme"

            rain_factor_by_tr: dict[str, float] = {}
            rain_source = "Uniforme"
            if iso_rasters and geom and basin_q_map:
                for tr_k, r_path in iso_rasters.items():
                    b_val = basin_q_map.get(tr_k)
                    if b_val and b_val > 1.0:
                        z_val = _extract_zonal_raster_mean(geom, r_path)
                        if z_val is not None and z_val > 1.0:
                            rain_factor_by_tr[tr_k] = round(max(0.35, min(2.5, z_val / b_val)), 4)
                if rain_factor_by_tr:
                    rain_source = "Isoyetas IDW/RBF"

            if not rain_factor_by_tr and st_weights and st_q_by_tr and basin_q_map:
                matched_codes = [c for c in st_weights if c in st_q_by_tr]
                if len(st_q_by_tr) <= 1 and len(st_weights) <= 1:
                    rain_source = "Estación única (uniforme)"
                elif matched_codes:
                    for tr_k, b_val in basin_q_map.items():
                        if b_val <= 1.0:
                            continue
                        num_q = 0.0
                        den_w = 0.0
                        for c_code in matched_codes:
                            qv = st_q_by_tr[c_code].get(tr_k)
                            if qv is not None and qv > 0.0:
                                w_c = float(st_weights[c_code])
                                num_q += w_c * float(qv)
                                den_w += w_c
                        if den_w > 1e-6:
                            p_sub_tr = num_q / den_w
                            rain_factor_by_tr[tr_k] = round(max(0.35, min(2.5, p_sub_tr / b_val)), 4)
                    if rain_factor_by_tr:
                        rain_source = "Thiessen post-QC"

            if not rain_factor_by_tr and len(st_q_by_tr) == 1:
                rain_source = "Estación única (uniforme)"

            # Factor representativo (Tr=10 o media de los Tr calculados)
            if "10" in rain_factor_by_tr:
                rain_factor = float(rain_factor_by_tr["10"])
            elif rain_factor_by_tr:
                rain_factor = round(float(np.mean(list(rain_factor_by_tr.values()))), 4)
            else:
                rain_factor = 1.0

            node_name = sid_to_junc_id.get(sid, "Out" if sid == outlet_subid else f"J{sid}")
            subbasins.append({
                "id": f"Sub{sid}",
                "sub_id": sid,
                "outlet_node": node_name,
                "outlet_xy": [round(node_xy[0], 2), round(node_xy[1], 2)],
                "area_km2": round(area_km2, 4),
                "lc_km": round(lc_km, 3),
                "channel_slope_pct": s_ch_pct,
                "z_min_m": round(z_min, 1),
                "z_max_m": round(z_max, 1),
                "z_mean_m": round(z_mean, 1),
                "delta_h_m": round(dh_m, 1),
                "mean_slope_pct": mean_slope_pct,
                "form_factor_ff": ff_local,
                "compactness_kc": kc_local,
                "tc_min": tc_min,
                "time_area_histogram": time_area_hist,
                "cn_amc2": round(float(cn_local), 2),
                "manning_n_surface": round(float(n_local), 3),
                "uh_method": sug_uh,
                "uh_prf": sug_prf,
                "uh_clark_r_ratio": sug_r_ratio,
                "uh_suggested_label": uh_lbl,
                "uh_reason": uh_reason,
                "regime_label": str(rec_sub.get("regime_label", "")),
                "rain_factor": rain_factor,
                "rain_factor_by_tr": rain_factor_by_tr,
                "station_weights": st_weights,
                "stations_summary": stations_summary,
                "rain_source": rain_source,
            })

        for sb in subbasins:
            sb["area_pct"] = round((sb["area_km2"] / max(total_area_km2, 1e-9)) * 100.0, 2)

        # Normalización conservadora de masa de tormenta areal sobre la cuenca madre:
        # garantiza sum((A_i / A_tot) * f_{P,i}(Tr)) == 1.000 para cada Tr
        if total_area_km2 > 1e-9 and len(subbasins) >= 2:
            all_tr_keys = set()
            for sb in subbasins:
                all_tr_keys.update((sb.get("rain_factor_by_tr") or {}).keys())
            for tr_k in all_tr_keys:
                w_mean = sum(
                    (sb["area_km2"] / total_area_km2)
                    * float((sb.get("rain_factor_by_tr") or {}).get(tr_k, sb["rain_factor"]))
                    for sb in subbasins
                )
                if w_mean > 0.1:
                    for sb in subbasins:
                        if tr_k in (sb.get("rain_factor_by_tr") or {}):
                            sb["rain_factor_by_tr"][tr_k] = round(
                                float(sb["rain_factor_by_tr"][tr_k]) / w_mean, 4
                            )
            w_mean_rep = sum((sb["area_km2"] / total_area_km2) * float(sb["rain_factor"]) for sb in subbasins)
            if w_mean_rep > 0.1:
                for sb in subbasins:
                    if sb.get("rain_factor_by_tr"):
                        if "10" in sb["rain_factor_by_tr"]:
                            sb["rain_factor"] = float(sb["rain_factor_by_tr"]["10"])
                        else:
                            sb["rain_factor"] = round(
                                float(np.mean(list(sb["rain_factor_by_tr"].values()))), 4
                            )
                    else:
                        sb["rain_factor"] = round(float(sb["rain_factor"]) / w_mean_rep, 4)

        # Nodos de confluencia (Junctions) canónicos sin duplicados
        junctions = []
        for j_name, jinfo in canon_junc_info.items():
            n_xy = _rc_to_xy(jinfo["j_rc"])
            junctions.append({
                "id": j_name,
                "sub_id": jinfo["canon_sid"],
                "is_outlet": False,
                "xy": [round(n_xy[0], 2), round(n_xy[1], 2)],
                "downstream_reach": f"R{jinfo['canon_sid']}",
                "reservoir_curve": None,
            })
        out_xy_j = _rc_to_xy(outlet_rc)
        junctions.append({
            "id": "Out",
            "sub_id": outlet_subid,
            "is_outlet": True,
            "xy": [round(out_xy_j[0], 2), round(out_xy_j[1], 2)],
            "downstream_reach": None,
            "reservoir_curve": None,
        })

        # Exportar shapefiles de subcuencas y tramos
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        subs_shp = _write_subbasins_shapefile(
            out_dir / "subcuencas_hechms.shp", subbasins, sub_geoms, srs
        )
        reaches_shp = _write_reaches_shapefile(
            out_dir / "tramos_hechms.shp", reaches, reach_geoms, srs
        )

        log(
            f"Partición semi-distribuida lista ({mode}): {len(subbasins)} subcuencas, "
            f"{len(reaches)} tramos de tránsito, área total = {total_area_km2:.4f} km²."
        )

        return {
            "enabled": True,
            "mode": mode,
            "total_area_km2": round(total_area_km2, 4),
            "subbasins": subbasins,
            "reaches": reaches,
            "junctions": junctions,
            "subbasins_shp": subs_shp,
            "reaches_shp": reaches_shp,
        }

    @staticmethod
    def refresh_topology_from_step3(
        topology: dict,
        *,
        land_cover_shp: Optional[str | Path] = None,
        cn_by_code: Optional[dict[str, float]] = None,
        default_cn: float = 72.0,
        roughness_shp: Optional[str | Path] = None,
        log_callback: Optional[Callable[[str, int], None]] = None,
    ) -> tuple[dict, bool]:
        """
        Resincroniza en segundos el CN zonal y la rugosidad de Manning de las subcuencas
        ya delimitadas cuando el usuario vuelve al Paso 3 y cambia HSG, condición hidrológica
        o coberturas (evita mezclar CN viejo de subcuencas con CN nuevo del Paso 3).
        """
        if not topology or not (topology.get("subbasins") or []):
            return topology, False

        sub_shp = topology.get("subbasins_shp")
        geom_by_id: dict[str, ogr.Geometry] = {}
        if sub_shp and Path(str(sub_shp)).is_file():
            ds_s = ogr.Open(str(sub_shp), 0)
            if ds_s is not None:
                try:
                    lyr_s = ds_s.GetLayer(0)
                    for feat in lyr_s:
                        sid = str(feat.GetField("SUB_ID") or "").strip()
                        g = feat.GetGeometryRef()
                        if sid and g is not None and not g.IsEmpty():
                            geom_by_id[sid] = g.Clone()
                finally:
                    ds_s = None

        cn_lookup = {str(k).strip(): float(v) for k, v in (cn_by_code or {}).items()}
        changed = False
        for sb in topology["subbasins"]:
            sid = str(sb.get("id") or "")
            geom = geom_by_id.get(sid)
            if geom is not None and land_cover_shp and cn_lookup:
                new_cn = _extract_zonal_cn_from_land_cover(geom, land_cover_shp, cn_lookup, default_cn)
            else:
                new_cn = round(float(default_cn), 2)
            old_cn = float(sb.get("cn_amc2") or default_cn)
            if abs(new_cn - old_cn) >= 0.05:
                sb["cn_amc2"] = round(float(new_cn), 2)
                changed = True
            if geom is not None and roughness_shp and Path(str(roughness_shp)).is_file():
                new_n = _extract_zonal_mean_from_vector(geom, roughness_shp, "MANNING_N", float(sb.get("manning_n_surface") or 0.055))
                if abs(new_n - float(sb.get("manning_n_surface") or 0.055)) >= 0.002:
                    sb["manning_n_surface"] = round(float(new_n), 3)
                    changed = True

        topology["cn_step3_ref"] = round(float(default_cn), 2)
        if changed and log_callback:
            w_num = sum(float(s["area_km2"]) * float(s["cn_amc2"]) for s in topology["subbasins"])
            w_den = max(1e-6, sum(float(s["area_km2"]) for s in topology["subbasins"]))
            log_callback(
                f"🔄 Subcuencas semi-distribuidas resincronizadas con Paso 3 "
                f"(CN ponderado actualizado = {w_num / w_den:.2f}).",
                0,
            )
        return topology, changed

    @staticmethod
    def run_simulation(
        *,
        topology: dict,
        idf_curve: dict,
        return_periods: tuple[int, ...] = RETURN_PERIODS,
        amc: str = "AMC-II",
        ia_ratio: float = 0.20,
        uh_method: str = "auto",
        prf: int = 484,
        snyder_ct: float = 1.65,
        snyder_cp: float = 0.62,
        storm_duration_min: Optional[float] = None,
        lumped_peaks_by_tr: Optional[dict[str, float]] = None,
    ) -> dict:
        """
        Ejecuta la simulación semi-distribuida en orden topológico DAG para todos
        los periodos de retorno Tr y compara contra el modelo agregado (lumped).
        """
        subbasins = topology.get("subbasins") or []
        reaches = topology.get("reaches") or []
        junctions = topology.get("junctions") or []
        if not subbasins:
            raise ValueError("La topología semi-distribuida no contiene subcuencas.")

        # Determinar paso de tiempo Δt común fino y duración total de tormenta
        min_tc = min(max(5.0, float(s.get("tc_min", 15.0))) for s in subbasins)
        max_tc = max(max(5.0, float(s.get("tc_min", 15.0))) for s in subbasins)
        est_travel = sum(float(r.get("length_m", 0.0)) / 90.0 for r in reaches)  # ~1.5 m/s ref
        dt_min, _ = choose_storm_timestep_and_duration(min_tc, storm_duration_min=storm_duration_min)
        _, dur_min = choose_storm_timestep_and_duration(max_tc + 0.5 * est_travel, storm_duration_min=storm_duration_min)
        if storm_duration_min is not None:
            dur_min = max(60.0, float(storm_duration_min))
        n_storm = max(4, int(round(dur_min / dt_min)))
        dur_min = n_storm * dt_min

        # Construir orden topológico de nodos (cabeceras -> confluencias -> Out)
        node_ids = [j["id"] for j in junctions]
        in_reaches: dict[str, list[dict]] = {nid: [] for nid in node_ids}
        out_reach_of: dict[str, Optional[dict]] = {nid: None for nid in node_ids}
        indeg: dict[str, int] = {nid: 0 for nid in node_ids}
        for r in reaches:
            u_n, v_n = r["from_node"], r["to_node"]
            if u_n in out_reach_of and v_n in in_reaches:
                out_reach_of[u_n] = r
                in_reaches[v_n].append(r)
                indeg[v_n] += 1

        topo_nodes: list[str] = []
        q_kahn = deque(nid for nid in node_ids if indeg[nid] == 0)
        while q_kahn:
            nid = q_kahn.popleft()
            topo_nodes.append(nid)
            r_out = out_reach_of.get(nid)
            if r_out is not None:
                v_n = r_out["to_node"]
                indeg[v_n] -= 1
                if indeg[v_n] == 0:
                    q_kahn.append(v_n)
        for nid in node_ids:
            if nid not in topo_nodes:
                topo_nodes.append(nid)

        sub_by_node: dict[str, list[dict]] = {nid: [] for nid in node_ids}
        for sb in subbasins:
            sub_by_node.setdefault(sb["outlet_node"], []).append(sb)
        junc_by_id = {j["id"]: j for j in junctions}
        outlet_node = next((j["id"] for j in junctions if j.get("is_outlet")), topo_nodes[-1])

        # Preconstruir Hidrograma Unitario local para cada subcuenca
        # En modo 'auto' cada subcuenca usa su propio HU/PRF derivado de su morfometría local
        uh_mode = str(uh_method or "auto").strip().lower()
        uh_by_sub: dict[str, np.ndarray] = {}
        uh_used_by_sub: dict[str, str] = {}
        max_uh_len = 0
        for sb in subbasins:
            a_i = max(0.001, float(sb["area_km2"]))
            tc_i = max(5.0, float(sb["tc_min"]))
            lc_i = max(0.15, float(sb.get("lc_km", 1.0)))
            m_i = str(sb.get("uh_method") or "scs").strip().lower() if uh_mode == "auto" else uh_mode
            prf_i = int(sb.get("uh_prf") or prf)
            r_ratio_i = float(sb.get("uh_clark_r_ratio") or 0.50)

            if m_i == "snyder":
                uh_i = build_snyder_unit_hydrograph(
                    a_i, lc_i, 0.5 * lc_i, dt_min, ct=snyder_ct, cp=snyder_cp
                )["ordinates_m3s_per_mm"]
                uh_used_by_sub[sb["id"]] = f"Snyder (Ct={snyder_ct:.2f})"
            elif m_i == "clark":
                # r_ratio_i sigue la convención HEC-HMS: rho = R / (Tc + R)  =>  R = Tc * rho / (1 - rho)
                rho_i = max(0.20, min(0.75, r_ratio_i))
                r_min_i = max(3.0, tc_i * (rho_i / (1.0 - rho_i)))
                uh_i = build_clark_unit_hydrograph(
                    a_i,
                    tc_i,
                    r_min_i,
                    dt_min,
                    time_area_histogram=sb.get("time_area_histogram"),
                )["ordinates_m3s_per_mm"]
                uh_used_by_sub[sb["id"]] = f"Clark (ρ={rho_i:.2f})"
            else:
                uh_i = build_scs_unit_hydrograph(
                    a_i, tc_i, dt_min, prf=prf_i if uh_mode == "auto" else int(sb.get("uh_prf") or prf)
                )["ordinates_m3s_per_mm"]
                uh_used_by_sub[sb["id"]] = f"SCS (PRF={prf_i})"
            arr_u = np.asarray(uh_i, dtype=float)
            uh_by_sub[sb["id"]] = arr_u
            max_uh_len = max(max_uh_len, len(arr_u))

        extra_routing = max(10, int(math.ceil((est_travel * 1.6) / dt_min)))
        n_total = n_storm + max_uh_len + extra_routing
        times_min = [round(i * dt_min, 2) for i in range(n_total)]

        peak_rows: list[dict] = []
        hydrographs_by_tr: dict[str, dict] = {}
        reach_diagnostics_100: dict[str, dict] = {}
        lumped_map = {str(k): float(v) for k, v in (lumped_peaks_by_tr or {}).items() if v is not None}

        for tr in return_periods:
            hyet_base = build_alternating_block_hyetograph(idf_curve, int(tr), dur_min, dt_min)
            p_inc_base = np.asarray(hyet_base["precip_mm"], dtype=float)

            sub_q_map: dict[str, np.ndarray] = {}
            sub_peaks: dict[str, float] = {}
            for sb in subbasins:
                rf_map = sb.get("rain_factor_by_tr") or {}
                tr_k = str(int(tr))
                f_p = max(0.2, float(rf_map.get(tr_k, sb.get("rain_factor", 1.0))))
                p_inc_i = (p_inc_base * f_p).tolist()
                losses = apply_scs_cn_losses(
                    p_inc_i, float(sb.get("cn_amc2", 72.0)), amc=amc, ia_ratio=ia_ratio
                )
                pe_inc = np.asarray(losses["pe_mm"], dtype=float)
                q_conv = np.convolve(pe_inc, uh_by_sub[sb["id"]])
                q_pad = np.zeros(n_total, dtype=float)
                len_c = min(n_total, len(q_conv))
                q_pad[:len_c] = q_conv[:len_c]
                sub_q_map[sb["id"]] = q_pad
                sub_peaks[sb["id"]] = round(float(np.max(q_pad)), 3)

            # Recorrido topológico DAG: combinar subcuencas locales + tramos entrantes -> transitar saliente
            node_q_map: dict[str, np.ndarray] = {}
            routed_reach_q: dict[str, np.ndarray] = {}
            reach_meta_tr: dict[str, dict] = {}

            for nid in topo_nodes:
                q_j = np.zeros(n_total, dtype=float)
                for sb in sub_by_node.get(nid, []):
                    q_j += sub_q_map[sb["id"]]
                for r_in in in_reaches.get(nid, []):
                    if r_in["id"] in routed_reach_q:
                        q_j += routed_reach_q[r_in["id"]]

                # Embalse / laguna opcional en este nodo (Modified Puls)
                res_curve = (junc_by_id.get(nid) or {}).get("reservoir_curve")
                if res_curve and len(res_curve) >= 2:
                    q_j, _ = route_modified_puls(q_j, dt_min, res_curve)

                node_q_map[nid] = q_j

                r_out = out_reach_of.get(nid)
                if r_out is not None:
                    r_meth = str(r_out.get("method") or "muskingum_cunge").lower()
                    if r_meth == "lag":
                        q_rt, r_diag = route_lag(
                            q_j,
                            dt_min,
                            length_m=float(r_out["length_m"]),
                            slope_m_m=float(r_out["slope_m_m"]),
                            manning_n=float(r_out.get("manning_n", 0.035)),
                            bottom_width_m=float(r_out.get("bottom_width_m", 4.0)),
                            side_slope_hv=float(r_out.get("side_slope_hv", 2.0)),
                            lag_min_override=r_out.get("lag_min"),
                        )
                    else:
                        q_rt, r_diag = route_muskingum_cunge(
                            q_j,
                            dt_min,
                            length_m=float(r_out["length_m"]),
                            slope_m_m=float(r_out["slope_m_m"]),
                            manning_n=float(r_out.get("manning_n", 0.035)),
                            bottom_width_m=float(r_out.get("bottom_width_m", 4.0)),
                            side_slope_hv=float(r_out.get("side_slope_hv", 2.0)),
                        )
                    routed_reach_q[r_out["id"]] = q_rt
                    reach_meta_tr[r_out["id"]] = r_diag

            if int(tr) == 100:
                reach_diagnostics_100 = reach_meta_tr

            q_out_arr = node_q_map[outlet_node]
            idx_pk = int(np.argmax(q_out_arr))
            q_pk = float(q_out_arr[idx_pk])
            tp_min = float(times_min[idx_pk])
            vol_hm3 = float(np.sum(q_out_arr) * dt_min * 60.0) / 1_000_000.0
            is_bimodal, peaks_info = _detect_bimodal_peaks(times_min, q_out_arr, dt_min)

            q_lump = lumped_map.get(str(int(tr)))
            delta_pct = (
                round(((q_pk - q_lump) / q_lump) * 100.0, 2)
                if (q_lump is not None and q_lump > 1e-6)
                else None
            )

            peak_rows.append({
                "tr": int(tr),
                "q_semi_m3s": round(q_pk, 3),
                "tp_min": round(tp_min, 2),
                "volume_hm3": round(vol_hm3, 4),
                "q_lumped_m3s": round(q_lump, 3) if q_lump is not None else None,
                "delta_vs_lumped_pct": delta_pct,
                "is_bimodal": bool(is_bimodal),
                "n_peaks": len(peaks_info),
                "subbasin_peaks_m3s": sub_peaks,
                "junction_peaks_m3s": {nid: round(float(np.max(arr)), 3) for nid, arr in node_q_map.items()},
            })

            hydrographs_by_tr[str(int(tr))] = {
                "times_min": times_min,
                "q_outlet_m3s": [round(float(v), 4) for v in q_out_arr],
                "subbasins_m3s": {
                    sid: [round(float(v), 4) for v in arr]
                    for sid, arr in sub_q_map.items()
                },
                "junctions_m3s": {
                    nid: [round(float(v), 4) for v in arr]
                    for nid, arr in node_q_map.items()
                },
            }

        # Detectar confinamiento excesivo en cauce único (planicie inundable no representada en Muskingum-Cunge)
        deep_reaches = [
            f"{rid} (y_ref={float(rd.get('y_ref_m', 0)):.1f} m)"
            for rid, rd in (reach_diagnostics_100 or {}).items()
            if rd.get("method") == "muskingum_cunge" and float(rd.get("y_ref_m") or 0.0) > 5.0
        ]
        floodplain_warning = (
            f"Tramo(s) {', '.join(deep_reaches)} calculan tirantes > 5.0 m confinados en cauce trapezoidal simple "
            "(sin almacenamiento en llanura de inundación/vegas). En ríos de planicie esto tiende a sobrestimar "
            "el pico semi-distribuido; se recomienda exportar el modelo .basin a HEC-HMS con secciones transversales "
            "compuestas o tránsito Modified Puls."
            if deep_reaches
            else ""
        )

        return {
            "enabled": True,
            "uh_method": uh_mode,
            "uh_used_by_sub": uh_used_by_sub,
            "amc": amc,
            "ia_ratio": ia_ratio,
            "dt_min": dt_min,
            "storm_duration_min": dur_min,
            "outlet_node": outlet_node,
            "n_subbasins": len(subbasins),
            "n_reaches": len(reaches),
            "topology": topology,
            "reach_diagnostics_100": reach_diagnostics_100,
            "floodplain_warning": floodplain_warning,
            "peak_rows": peak_rows,
            "hydrographs_by_tr": hydrographs_by_tr,
        }

    @staticmethod
    def export_hec_hms_basin(
        topology: dict,
        output_basin_path: str | Path,
        *,
        basin_name: str = "HydroTorrens_Basin",
        ia_ratio: float = 0.20,
    ) -> str:
        """
        Exporta un archivo de modelo de cuenca `.basin` compatible con USACE
        HEC-HMS 4.x (unidades SI métricas: km², mm, min, m, m³/s) reflejando
        exactamente la topología Subbasin -> Junction -> Reach -> Out.
        """
        out_path = Path(output_basin_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        subbasins = topology.get("subbasins") or []
        reaches = topology.get("reaches") or []
        junctions = topology.get("junctions") or []

        lines = [
            f"Basin: {basin_name}",
            "     Description: Generated automatically by HydroTorrens (QGIS 4 / Qt6)",
            "     Version: 4.10",
            "     Filepath Separator: /",
            "     Unit System: Metric",
            "     Missing Flow To Zero: No",
            "     Enable Flow Ratio: No",
            "     Compute Local Flow At Junctions: No",
            "     Enable Sediment Routing: No",
            "     Enable Quality Routing: No",
            "End:",
            "",
        ]

        for sb in subbasins:
            cn = float(sb.get("cn_amc2", 72.0))
            s_mm = (25400.0 / max(20.0, min(99.5, cn))) - 254.0
            ia_mm = round(max(0.0, float(ia_ratio) * s_mm), 2)
            lag_min = round(0.6 * float(sb.get("tc_min", 15.0)), 2)
            xy = sb.get("outlet_xy") or [0.0, 0.0]
            m_sub = str(sb.get("uh_method") or "scs").strip().lower()
            prf_sub = int(sb.get("uh_prf") or 484)
            if m_sub == "clark":
                tc_hr = round(float(sb.get("tc_min", 15.0)) / 60.0, 3)
                rho_sub = max(0.20, min(0.75, float(sb.get("uh_clark_r_ratio", 0.50))))
                r_hr = round(tc_hr * (rho_sub / (1.0 - rho_sub)), 3)
                tf_lines = [
                    "     Transform: Clark",
                    f"     Time of Concentration: {tc_hr:.3f}",
                    f"     Storage Coefficient: {r_hr:.3f}",
                ]
            elif m_sub == "snyder":
                tl_hr = round(0.6 * float(sb.get("tc_min", 15.0)) / 60.0, 3)
                tf_lines = [
                    "     Transform: Snyder",
                    f"     Snyder Lag: {tl_hr:.3f}",
                    "     Snyder Peaking Coefficient: 0.62",
                ]
            else:
                gtype = "Delmarva" if prf_sub <= 320 else ("PRF 600" if prf_sub >= 560 else "Standard")
                tf_lines = [
                    "     Transform: SCS",
                    f"     Graph Type: {gtype}",
                    f"     Lag: {lag_min:.2f}",
                ]
            lines.extend([
                f"Subbasin: {sb['id']}",
                f"     Canvas X: {float(xy[0]):.2f}",
                f"     Canvas Y: {float(xy[1]):.2f}",
                f"     Area: {float(sb['area_km2']):.4f}",
                f"     Downstream: {sb['outlet_node']}",
                "     Canopy: None",
                "     Surface: None",
                "     LossRate: SCS",
                "     Percent Impervious Area: 0.0",
                f"     Curve Number: {cn:.2f}",
                f"     Initial Abstraction: {ia_mm:.2f}",
                *tf_lines,
                "     Baseflow: None",
                "End:",
                "",
            ])

        for r in reaches:
            r_meth = str(r.get("method") or "muskingum_cunge").lower()
            lines.extend([
                f"Reach: {r['id']}",
                f"     Downstream: {r['to_node']}",
            ])
            if r_meth == "lag":
                lag_v = r.get("lag_min")
                if lag_v is None:
                    lag_v = round(float(r["length_m"]) / 90.0, 2)
                lines.extend([
                    "     Route: Lag",
                    f"     Lag: {float(lag_v):.2f}",
                ])
            else:
                lines.extend([
                    "     Route: Muskingum Cunge",
                    "     Channel: Trapezoid",
                    f"     Length: {float(r['length_m']):.1f}",
                    f"     Energy Slope: {float(r['slope_m_m']):.5f}",
                    f"     Mannings n: {float(r.get('manning_n', 0.035)):.3f}",
                    f"     Bottom Width: {float(r.get('bottom_width_m', 4.0)):.2f}",
                    f"     Side Slope: {float(r.get('side_slope_hv', 2.0)):.2f}",
                ])
            lines.extend([
                "     Loss/Gain: None",
                "End:",
                "",
            ])

        for j in junctions:
            xy = j.get("xy") or [0.0, 0.0]
            lines.extend([
                f"Junction: {j['id']}",
                f"     Canvas X: {float(xy[0]):.2f}",
                f"     Canvas Y: {float(xy[1]):.2f}",
            ])
            if j.get("downstream_reach"):
                lines.append(f"     Downstream: {j['downstream_reach']}")
            lines.extend([
                "End:",
                "",
            ])

        out_path.write_text("\n".join(lines), encoding="utf-8")
        return out_path.as_posix()


def _extract_subbasin_thiessen_weights(
    sub_geom: ogr.Geometry,
    thiessen_gpkg: str | Path,
) -> dict[str, float]:
    """
    Calcula los pesos porcentuales de Thiessen (sumando 100 %) de las estaciones
    que intersectan la subcuenca dada.
    """
    if not thiessen_gpkg or not Path(thiessen_gpkg).is_file():
        return {}
    ds = ogr.Open(str(thiessen_gpkg), 0)
    if ds is None:
        return {}
    try:
        lyr = ds.GetLayer(0)
        defn = lyr.GetLayerDefn()
        fields_up = {
            defn.GetFieldDefn(i).GetName().upper(): defn.GetFieldDefn(i).GetName()
            for i in range(defn.GetFieldCount())
        }
        code_field = None
        for cand in ("CODIGO", "CODE", "COD_EST", "ESTACION"):
            if cand in fields_up:
                code_field = fields_up[cand]
                break
        if not code_field:
            return {}
        lyr.SetSpatialFilter(sub_geom)
        area_by_code: dict[str, float] = {}
        for feat in lyr:
            g = feat.GetGeometryRef()
            code = str(feat.GetField(code_field) or "").strip()
            if g is None or g.IsEmpty() or not code:
                continue
            inter = sub_geom.Intersection(g)
            if inter is not None and not inter.IsEmpty():
                a = float(inter.GetArea())
                if a > 0.0:
                    area_by_code[code] = area_by_code.get(code, 0.0) + a
        tot_a = sum(area_by_code.values())
        if tot_a <= 1e-6:
            return {}
        return {c: round((a / tot_a) * 100.0, 2) for c, a in area_by_code.items()}
    finally:
        ds = None


def _extract_zonal_raster_mean(
    sub_geom: ogr.Geometry,
    raster_path: str | Path,
) -> Optional[float]:
    """Calcula el valor medio de un ráster continuo (p. ej. isoyeta P24h) dentro de un polígono."""
    rp = Path(raster_path)
    if not rp.is_file():
        return None
    rds = gdal.Open(str(rp), gdal.GA_ReadOnly)
    if rds is None:
        return None
    try:
        gt = rds.GetGeoTransform()
        ncols = rds.RasterXSize
        nrows = rds.RasterYSize
        band = rds.GetRasterBand(1)
        nodata = band.GetNoDataValue()
        arr = band.ReadAsArray().astype(np.float64)

        # Rasterizar polígono en memoria sobre la misma grilla
        mem_r = gdal.GetDriverByName("MEM").Create("", ncols, nrows, 1, gdal.GDT_Byte)
        mem_r.SetGeoTransform(gt)
        mem_r.SetProjection(rds.GetProjection())
        mem_r.GetRasterBand(1).Fill(0)

        mem_v = (ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")).CreateDataSource("m")
        srs = osr.SpatialReference()
        if rds.GetProjection():
            srs.ImportFromWkt(rds.GetProjection())
        lyr = mem_v.CreateLayer("p", srs=srs if rds.GetProjection() else None)
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetGeometry(sub_geom.Clone())
        lyr.CreateFeature(f)
        f = None
        gdal.RasterizeLayer(mem_r, [1], lyr, burn_values=[1])
        mask = mem_r.GetRasterBand(1).ReadAsArray() == 1
        mem_v = None
        mem_r = None

        valid = mask & np.isfinite(arr)
        if nodata is not None:
            valid &= (arr != nodata)
        if not np.any(valid):
            return None
        return float(np.mean(arr[valid]))
    finally:
        rds = None


def _extract_zonal_rain_factor(
    sub_geom: ogr.Geometry,
    thiessen_gpkg: str | Path,
    station_p10_map: dict[str, float],
    fallback_p10: float,
) -> float:
    """Calcula P10 ponderado por área de los polígonos de Thiessen que cruzan la subcuenca."""
    if not Path(thiessen_gpkg).is_file():
        return fallback_p10
    ds = ogr.Open(str(thiessen_gpkg), 0)
    if ds is None:
        return fallback_p10
    try:
        lyr = ds.GetLayer(0)
        lyr.SetSpatialFilter(sub_geom)
        num = 0.0
        den = 0.0
        for feat in lyr:
            g = feat.GetGeometryRef()
            code = str(feat.GetField("codigo") or "").strip()
            p10 = station_p10_map.get(code)
            if g is None or g.IsEmpty() or p10 is None:
                continue
            inter = sub_geom.Intersection(g)
            if inter is not None and not inter.IsEmpty():
                a = float(inter.GetArea())
                if a > 0.0:
                    num += a * float(p10)
                    den += a
        return (num / den) if den > 1e-6 else fallback_p10
    finally:
        ds = None


def _write_subbasins_shapefile(
    output_path: Path,
    subbasins: list[dict],
    sub_geoms: dict[int, ogr.Geometry],
    srs: osr.SpatialReference,
) -> str:
    out_p = _resolve_writable_shp_path(output_path)
    drv = ogr.GetDriverByName("ESRI Shapefile")
    ds = drv.CreateDataSource(str(out_p))
    if ds is None:
        raise RuntimeError(f"No se pudo crear shapefile de subcuencas: {out_p.as_posix()}")
    try:
        lyr = ds.CreateLayer(out_p.stem, srs, ogr.wkbMultiPolygon, options=["ENCODING=UTF-8"])
        fields = [
            ("SUB_ID", ogr.OFTString, 16, 0),
            ("NODO_SAL", ogr.OFTString, 16, 0),
            ("AREA_KM2", ogr.OFTReal, 12, 4),
            ("PCT_CUENCA", ogr.OFTReal, 8, 2),
            ("LC_KM", ogr.OFTReal, 10, 3),
            ("TC_MIN", ogr.OFTReal, 10, 2),
            ("CN_AMC2", ogr.OFTReal, 8, 2),
            ("MANNING_N", ogr.OFTReal, 8, 3),
            ("FAC_LLUVIA", ogr.OFTReal, 8, 4),
            ("Z_MED_M", ogr.OFTReal, 10, 1),
            ("PEND_PCT", ogr.OFTReal, 8, 2),
            ("HU_SUG", ogr.OFTString, 24, 0),
        ]
        for fname, ftype, w, p in fields:
            fd = ogr.FieldDefn(fname, ftype)
            if w > 0:
                fd.SetWidth(w)
            if p > 0:
                fd.SetPrecision(p)
            lyr.CreateField(fd)

        defn = lyr.GetLayerDefn()
        for sb in subbasins:
            g = sub_geoms.get(sb["sub_id"])
            if g is None or g.IsEmpty():
                continue
            gc = g.Clone()
            if ogr.GT_Flatten(gc.GetGeometryType()) == ogr.wkbPolygon:
                mp = ogr.Geometry(ogr.wkbMultiPolygon)
                mp.AddGeometry(gc)
                gc = mp
            feat = ogr.Feature(defn)
            feat.SetGeometry(gc)
            feat.SetField("SUB_ID", sb["id"])
            feat.SetField("NODO_SAL", sb["outlet_node"])
            feat.SetField("AREA_KM2", float(sb["area_km2"]))
            feat.SetField("PCT_CUENCA", float(sb["area_pct"]))
            feat.SetField("LC_KM", float(sb["lc_km"]))
            feat.SetField("TC_MIN", float(sb["tc_min"]))
            feat.SetField("CN_AMC2", float(sb["cn_amc2"]))
            feat.SetField("MANNING_N", float(sb["manning_n_surface"]))
            feat.SetField("FAC_LLUVIA", float(sb["rain_factor"]))
            feat.SetField("Z_MED_M", float(sb["z_mean_m"]))
            feat.SetField("PEND_PCT", float(sb.get("mean_slope_pct", 0.0)))
            feat.SetField("HU_SUG", str(sb.get("uh_suggested_label", "SCS (PRF=484)"))[:24])
            lyr.CreateFeature(feat)
            feat = None
    finally:
        ds = None
    return out_p.as_posix()


def _write_reaches_shapefile(
    output_path: Path,
    reaches: list[dict],
    reach_geoms: dict[str, ogr.Geometry],
    srs: osr.SpatialReference,
) -> str:
    out_p = _resolve_writable_shp_path(output_path)
    drv = ogr.GetDriverByName("ESRI Shapefile")
    ds = drv.CreateDataSource(str(out_p))
    if ds is None:
        raise RuntimeError(f"No se pudo crear shapefile de tramos: {out_p.as_posix()}")
    try:
        lyr = ds.CreateLayer(out_p.stem, srs, ogr.wkbLineString, options=["ENCODING=UTF-8"])
        fields = [
            ("TRAMO_ID", ogr.OFTString, 16, 0),
            ("NODO_INI", ogr.OFTString, 16, 0),
            ("NODO_FIN", ogr.OFTString, 16, 0),
            ("LONG_M", ogr.OFTReal, 12, 1),
            ("PEND_M_M", ogr.OFTReal, 10, 5),
            ("MANNING_N", ogr.OFTReal, 8, 3),
            ("ANCHO_B_M", ogr.OFTReal, 8, 2),
            ("TALUD_Z", ogr.OFTReal, 8, 2),
            ("METODO", ogr.OFTString, 20, 0),
        ]
        for fname, ftype, w, p in fields:
            fd = ogr.FieldDefn(fname, ftype)
            if w > 0:
                fd.SetWidth(w)
            if p > 0:
                fd.SetPrecision(p)
            lyr.CreateField(fd)

        defn = lyr.GetLayerDefn()
        for r in reaches:
            g = reach_geoms.get(r["id"])
            if g is None or g.IsEmpty():
                continue
            feat = ogr.Feature(defn)
            feat.SetGeometry(g.Clone())
            feat.SetField("TRAMO_ID", r["id"])
            feat.SetField("NODO_INI", r["from_node"])
            feat.SetField("NODO_FIN", r["to_node"])
            feat.SetField("LONG_M", float(r["length_m"]))
            feat.SetField("PEND_M_M", float(r["slope_m_m"]))
            feat.SetField("MANNING_N", float(r["manning_n"]))
            feat.SetField("ANCHO_B_M", float(r["bottom_width_m"]))
            feat.SetField("TALUD_Z", float(r["side_slope_hv"]))
            feat.SetField("METODO", str(r["method"]))
            lyr.CreateFeature(feat)
            feat = None
    finally:
        ds = None
    return out_p.as_posix()
