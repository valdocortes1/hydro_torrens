# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Generador de Informe Morfométrico HTML Autocontenido: HydroTorrens v3.0
 Archivo: core/morphometrics_report.py

 Construye un informe técnico-científico autocontenido en HTML5 para el
 análisis morfométrico integral de la cuenca (55 parámetros, Curva Hipsométrica
 con referencias Strahler 1952, Perfil Longitudinal con pendientes compensadas,
 Función de Ancho, Curva de Área Umbral S–A + Sensibilidad de Red Dd, análisis
 comparativo de Tiempos de Concentración en minutos, distribución IGAC de
 pendientes, interpretación automatizada basada exclusivamente en datos reales
 y bibliografía hidrológica verificada).

 Diseñado bajo el Modo 'Read' de diseno-frontend-ingenieria (tokens exclusivos
 en :root, paleta Okabe-Ito 220 DPI, tabular-nums, impresión limpia @media print,
 0 FAIL en auditar_frontend_static.py).
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import base64
from datetime import datetime
from html import escape
import io
import math
from pathlib import Path
from typing import Optional

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
import numpy as np

from .i18n import localize_matplotlib_figure, localize_report_html
from .morphometrics import MorphometricInterpreter, MorphometricsEngine
from .report_math import (
    MAP_LIGHTBOX_HTML,
    MAP_PLATE_CSS,
    MATH_CSS,
    format_math_html,
    render_map_plate_html,
)


def _fig_to_b64(fig: Figure, dpi: int = 300) -> str:
    localize_matplotlib_figure(fig)
    FigureCanvasAgg(fig)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight", facecolor="#ffffff")
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("ascii")


def _fmt(val, spec: str = "{:.3f}", default: str = "—") -> str:
    if val is None:
        return default
    try:
        f = float(val)
        if not math.isfinite(f):
            return default
        return spec.format(f)
    except (TypeError, ValueError):
        return escape(str(val))


def _plot_hypsometric_b64(relief: dict) -> Optional[str]:
    curve = relief.get("hypsometric_curve") or []
    if not curve:
        return None
    hi = relief.get("hypsometric_integral")
    refs = MorphometricsEngine.hypsometric_reference_curves()

    fig = Figure(figsize=(6.4, 3.2), tight_layout=True)
    ax = fig.add_subplot(111)

    ax.plot(
        [p[0] for p in refs["young"]],
        [p[1] for p in refs["young"]],
        linestyle="--",
        color="#e69f00",
        linewidth=1.2,
        label="Referencia Joven (HI > 0.60)",
    )
    ax.plot(
        [p[0] for p in refs["mature"]],
        [p[1] for p in refs["mature"]],
        linestyle="-.",
        color="#64748b",
        linewidth=1.2,
        label="Referencia Madura (HI = 0.50)",
    )
    ax.plot(
        [p[0] for p in refs["old"]],
        [p[1] for p in refs["old"]],
        linestyle=":",
        color="#009e73",
        linewidth=1.3,
        label="Referencia Vieja (HI < 0.35)",
    )

    x = [p["relative_area"] for p in curve]
    y = [p["relative_elevation"] for p in curve]
    hi_lbl = f"Cuenca en estudio (HI = {hi:.3f})" if hi is not None else "Cuenca en estudio"
    ax.plot(x, y, color="#0072b2", linewidth=2.2, label=hi_lbl)
    ax.fill_between(x, y, alpha=0.14, color="#56b4e9")

    stage = MorphometricInterpreter.interpret_hi(hi) if hi is not None else ""
    short_stage = stage.split("(")[0].strip() if stage else ""
    title = f"Curva Hipsométrica — {short_stage} (HI = {hi:.3f})" if hi is not None else "Curva Hipsométrica"
    ax.set_title(title, fontsize=9.4)
    ax.set_xlabel("Área relativa acumulada (a/A)", fontsize=8.4)
    ax.set_ylabel("Elevación relativa (h/H)", fontsize=8.4)
    ax.set_xlim(0.0, 1.0)
    ax.set_ylim(0.0, 1.0)
    ax.tick_params(labelsize=8.0)
    ax.grid(True, linestyle="--", alpha=0.32)
    ax.legend(loc="lower left", fontsize=7.5)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


def _plot_slope_classes_b64(relief: dict) -> Optional[str]:
    classes = relief.get("slope_classes_igac") or []
    if not classes:
        return None
    labels = [c["label"] for c in classes][::-1]
    pcts = [float(c["percent"]) for c in classes][::-1]
    colors = ["#b2182b", "#f46d43", "#fdae61", "#fee08b", "#abdda4", "#66c2a5", "#2b83ba"]

    fig = Figure(figsize=(6.4, 2.9), tight_layout=True)
    ax = fig.add_subplot(111)
    bars = ax.barh(labels, pcts, color=colors[: len(labels)], edgecolor="#1e293b", linewidth=0.4)
    max_p = max(pcts) if pcts else 1.0
    for bar, val in zip(bars, pcts):
        ax.text(
            bar.get_width() + max_p * 0.015,
            bar.get_y() + bar.get_height() / 2.0,
            f"{val:.1f}%",
            va="center",
            fontsize=7.8,
            color="#0f172a",
        )
    ax.set_xlabel("Área de la cuenca (%)", fontsize=8.4)
    ax.set_title("Distribución espacial de pendientes por clases IGAC (%)", fontsize=9.3)
    ax.set_xlim(0.0, max_p * 1.18)
    ax.tick_params(labelsize=7.8)
    ax.grid(axis="x", linestyle="--", alpha=0.32)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


def _plot_profile_b64(main_channel: dict) -> Optional[str]:
    profile = main_channel.get("longitudinal_profile") or []
    if not profile:
        return None
    x_km = np.array([p[0] / 1000.0 for p in profile], dtype=float)
    z_m = np.array([p[1] for p in profile], dtype=float)

    fig = Figure(figsize=(6.4, 3.0), tight_layout=True)
    ax = fig.add_subplot(111)
    ax.plot(x_km, z_m, color="#009e73", linewidth=2.0, label="Perfil real del cauce")
    ax.fill_between(x_km, z_m, float(np.min(z_m)), alpha=0.10, color="#009e73")

    # Recta de regresión lineal compensada (OLS) y referencia hidráulica Taylor–Schwarz
    if len(x_km) >= 2:
        coef = np.polyfit(x_km, z_m, 1)
        z_fit = coef[0] * x_km + coef[1]
        s_rl_pct = main_channel.get("slope_lr_pct")
        r2_rl = main_channel.get("slope_lr_r2")
        r2_s = f", R²={float(r2_rl):.2f}" if r2_rl is not None else ""
        rl_lbl = f"Compensada RL ({s_rl_pct:.2f}%{r2_s})" if s_rl_pct is not None else "Compensada RL"
        ax.plot(x_km, z_fit, "--", color="#d55e00", linewidth=1.35, label=rl_lbl)

        s_ts_mm = main_channel.get("slope_ts_mm")
        s_ts_pct = main_channel.get("slope_ts_pct")
        if s_ts_mm is not None and float(s_ts_mm) > 0:
            # Recta de pendiente equivalente Taylor–Schwarz anclada en la cota de salida
            z_ts = float(z_m[-1]) + float(s_ts_mm) * 1000.0 * (float(x_km[-1]) - x_km)
            ts_lbl = f"Taylor–Schwarz ({float(s_ts_pct):.2f}%)" if s_ts_pct is not None else "Taylor–Schwarz"
            ax.plot(x_km, z_ts, ":", color="#0072b2", linewidth=1.6, label=ts_lbl)

    s_ts_pct = main_channel.get("slope_ts_pct")
    sub_ts = f" · S_TS = {s_ts_pct:.2f}%" if s_ts_pct is not None else ""
    ax.set_title(f"Perfil Longitudinal del Cauce Principal{sub_ts}", fontsize=9.3)
    ax.set_xlabel("Distancia desde la cabecera (km)", fontsize=8.4)
    ax.set_ylabel("Elevación (m s. n. m.)", fontsize=8.4)
    ax.tick_params(labelsize=8.0)
    ax.grid(True, linestyle="--", alpha=0.32)
    ax.legend(loc="upper right", fontsize=7.6)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


def _plot_width_b64(width_fn: list, width_spatial_map: Optional[dict] = None) -> Optional[str]:
    from matplotlib.colors import LinearSegmentedColormap

    cmap_iso = LinearSegmentedColormap.from_list(
        "hydro_isodist",
        ["#0c4a6e", "#0284c7", "#38bdf8", "#a7f3d0", "#fde68a", "#f59e0b", "#c2410c"],
    )

    wsm = width_spatial_map or {}
    if wsm.get("available") and wsm.get("dist_q") and wsm.get("bins_x_km"):
        dist_q = np.asarray(wsm["dist_q"], dtype=float)
        max_d_km = max(float(wsm.get("max_distance_km") or 1.0), 1e-4)
        dist_km_grid = np.where(dist_q >= 0.0, (dist_q / 1000.0) * max_d_km, np.nan)
        extent = [float(v) for v in wsm["extent"]]
        ny, nx = dist_km_grid.shape
        xs_grid = np.linspace(extent[0], extent[1], nx)
        ys_grid = np.linspace(extent[3], extent[2], ny)

        fig = Figure(figsize=(10.2, 4.15))
        gs = fig.add_gridspec(1, 2, width_ratios=[1.36, 1.0], wspace=0.28, left=0.08, right=0.98, top=0.89, bottom=0.14)
        ax_m = fig.add_subplot(gs[0, 0])
        ax_c = fig.add_subplot(gs[0, 1])

        if wsm.get("hillshade_q"):
            hs_q = np.asarray(wsm["hillshade_q"], dtype=float)
            hs_grid = np.where(hs_q >= 0.0, hs_q / 255.0, np.nan)
        else:
            hs_grid = None

        # Suavizar borde del ráster contra la divisoria vectorial (dilatación 2 px + clip exacto)
        def _dilate_nan(grid_arr: np.ndarray, iters: int = 2) -> np.ndarray:
            out = grid_arr.copy()
            for _ in range(iters):
                nan_m = ~np.isfinite(out)
                if not np.any(nan_m):
                    break
                pad = np.pad(out, 1, mode="edge")
                acc = np.zeros_like(out)
                cnt = np.zeros_like(out)
                for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)):
                    sl = pad[1 + dr:1 + dr + out.shape[0], 1 + dc:1 + dc + out.shape[1]]
                    fin = np.isfinite(sl)
                    acc = np.where(fin, acc + np.where(fin, sl, 0.0), acc)
                    cnt = np.where(fin, cnt + 1.0, cnt)
                fill_m = nan_m & (cnt > 0)
                out = np.where(fill_m, acc / np.maximum(cnt, 1.0), out)
            return out

        rings = [r for r in (wsm.get("basin_rings") or []) if len(r) >= 3]
        clip_patch = None
        if rings:
            from matplotlib.path import Path as MplPath
            from matplotlib.patches import PathPatch
            verts = []
            codes = []
            for ring in rings:
                pts_r = list(ring)
                if pts_r[0] != pts_r[-1]:
                    pts_r.append(pts_r[0])
                verts.extend(pts_r)
                codes.append(MplPath.MOVETO)
                codes.extend([MplPath.LINETO] * (len(pts_r) - 2))
                codes.append(MplPath.CLOSEPOLY)
            clip_patch = PathPatch(MplPath(verts, codes), facecolor="none", edgecolor="none", transform=ax_m.transData)
            ax_m.add_patch(clip_patch)

        if hs_grid is not None:
            hs_disp = _dilate_nan(hs_grid, iters=2) if clip_patch is not None else hs_grid
            im_hs = ax_m.imshow(hs_disp, extent=extent, origin="upper", cmap="gray", alpha=0.30, interpolation="bilinear")
            if clip_patch is not None:
                im_hs.set_clip_path(clip_patch)

        dist_disp = _dilate_nan(dist_km_grid, iters=2) if clip_patch is not None else dist_km_grid
        im = ax_m.imshow(
            dist_disp,
            extent=extent,
            origin="upper",
            cmap=cmap_iso,
            alpha=0.88,
            vmin=0.0,
            vmax=max_d_km,
            interpolation="bilinear",
        )
        if clip_patch is not None:
            im.set_clip_path(clip_patch)

        # Paso adaptativo de curvas de isodistancia (4–6 contornos limpios a cualquier escala)
        raw_step = max_d_km / 5.5
        mag = 10.0 ** math.floor(math.log10(max(raw_step, 1e-6)))
        nice_step = mag * min((1.0, 2.0, 2.5, 5.0, 10.0), key=lambda m: abs(raw_step / mag - m))
        levels = np.arange(nice_step, max_d_km * 0.98, nice_step)
        if levels.size >= 1:
            cs = ax_m.contour(
                xs_grid, ys_grid, dist_km_grid, levels=levels,
                colors="#0f172a", linewidths=0.72, alpha=0.55,
            )
            lbl_fmt = "%.2f km" if nice_step < 1.0 else "%.1f km"
            ax_m.clabel(cs, fmt=lbl_fmt, fontsize=6.5, inline=True, inline_spacing=3)

        for ln in (wsm.get("network_lines") or []):
            if len(ln) >= 2:
                ax_m.plot([p[0] for p in ln], [p[1] for p in ln], color="#0f172a", linewidth=0.50, alpha=0.42)
        for idx_mc, ln in enumerate(wsm.get("main_channel_lines") or []):
            if len(ln) >= 2:
                ax_m.plot([p[0] for p in ln], [p[1] for p in ln], color="#ffffff", linewidth=2.5, alpha=0.85)
                ax_m.plot(
                    [p[0] for p in ln], [p[1] for p in ln],
                    color="#0072b2", linewidth=1.5,
                    label="Cauce principal" if idx_mc == 0 else None,
                )
        for ring in (wsm.get("basin_rings") or []):
            if len(ring) >= 3:
                ax_m.plot([p[0] for p in ring], [p[1] for p in ring], color="#0e2841", linewidth=1.55)
        pour_xy = wsm.get("pour_xy")
        if pour_xy and len(pour_xy) == 2:
            ax_m.scatter(
                [float(pour_xy[0])], [float(pour_xy[1])],
                s=56, color="#dc2626", edgecolor="#ffffff", linewidth=1.3, zorder=8, label="Punto de cierre",
            )

        epsg_tag = f" · EPSG:{wsm['crs_epsg']}" if wsm.get("crs_epsg") else ""
        ax_m.set_aspect("equal")
        ax_m.set_title("A) Distribución Espacial de Isodistancias (x)", fontsize=8.8, fontweight="bold", pad=6)
        ax_m.set_xlabel(f"Este (m{epsg_tag})", fontsize=7.6)
        ax_m.set_ylabel(f"Norte (m{epsg_tag})", fontsize=7.6)
        ax_m.tick_params(labelsize=6.8)
        ax_m.ticklabel_format(style="plain", useOffset=False)
        ax_m.spines["top"].set_visible(False)
        ax_m.spines["right"].set_visible(False)
        ax_m.legend(loc="upper left", fontsize=6.6, framealpha=0.92)

        cb = fig.colorbar(im, ax=ax_m, fraction=0.042, pad=0.03)
        cb.set_label("x (km)", fontsize=7.3)
        cb.ax.tick_params(labelsize=6.7)

        # Panel B: Curva suave W(x) = dA/dx sincronizada en color con Panel A
        bx = np.asarray(wsm["bins_x_km"], dtype=float)
        bw = np.asarray(wsm["bins_w_km"], dtype=float)
        bin_w = float(wsm.get("bin_width_km") or (bx[1] - bx[0] if bx.size > 1 else 0.1))
        pk_d = float(wsm.get("peak_distance_km") or bx[int(np.argmax(bw))])
        pk_w = float(wsm.get("peak_width_km") or np.max(bw))
        mean_d = float(wsm.get("mean_distance_km") or np.mean(bx))

        bar_cols = [cmap_iso(float(np.clip(v / max_d_km, 0.0, 1.0))) for v in bx]
        ax_c.bar(bx, bw, width=bin_w * 0.92, color=bar_cols, alpha=0.74, edgecolor="#ffffff", linewidth=0.35)
        ax_c.plot(bx, bw, "-", color="#0e2841", linewidth=2.0, label="W(x) = dA/dx (MDE real)")
        ax_c.axvline(pk_d, color="#d55e00", linestyle="--", linewidth=1.25, label=f"Pico W = {pk_w:.2f} km en x = {pk_d:.2f} km")
        ax_c.axvline(mean_d, color="#0072b2", linestyle=":", linewidth=1.25, label=f"Distancia media = {mean_d:.2f} km")
        ax_c.set_title("B) Función de Ancho Hidrológica W(x) = dA/dx", fontsize=8.8, fontweight="bold", pad=6)
        ax_c.set_xlabel("Distancia hidráulica al punto de cierre x (km)", fontsize=7.6)
        ax_c.set_ylabel("Ancho equivalente W(x) = dA/dx (km)", fontsize=7.6)
        ax_c.set_xlim(0.0, max_d_km * 1.04)
        ax_c.set_ylim(0.0, max(pk_w * 1.32, 0.05))
        ax_c.tick_params(labelsize=7.0)
        ax_c.grid(True, linestyle="--", alpha=0.28)
        ax_c.legend(loc="upper left", fontsize=6.5, framealpha=0.92)
        ax_c.spines["top"].set_visible(False)
        ax_c.spines["right"].set_visible(False)
        return _fig_to_b64(fig)

    if not width_fn:
        return None
    x = [s["distance_km"] for s in width_fn]
    y = [s["width_km"] for s in width_fn]
    peak = max(width_fn, key=lambda s: s["width_km"])

    fig = Figure(figsize=(6.4, 2.85), tight_layout=True)
    ax = fig.add_subplot(111)
    ax.plot(x, y, color="#0e2841", linewidth=1.9, label="Función de ancho W(x)")
    ax.fill_between(x, y, alpha=0.16, color="#0284c7")
    ax.axvline(peak["distance_km"], color="#d55e00", linestyle="--", linewidth=1.1, label=f"Máx. {peak['width_km']:.2f} km a {peak['distance_km']:.2f} km")
    ax.set_title("Función de Ancho Hidrológica de la Cuenca", fontsize=9.3)
    ax.set_xlabel("Distancia desde el punto de salida (km)", fontsize=8.4)
    ax.set_ylabel("Ancho equivalente W(x) (km)", fontsize=8.4)
    ax.tick_params(labelsize=8.0)
    ax.grid(True, linestyle="--", alpha=0.32)
    ax.legend(loc="upper right", fontsize=7.5)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


def _plot_threshold_area_b64(sa: dict) -> Optional[str]:
    if not sa or not sa.get("available"):
        return None
    bins = sa.get("bins") or []
    if not bins:
        return None
    sens = sa.get("sensitivity_curve") or []

    fig = Figure(figsize=(9.4, 3.65) if sens else (6.8, 3.5), tight_layout=True)
    ax1 = fig.add_subplot(121 if sens else 111)

    samp = sa.get("scatter_sample") or []
    if samp:
        ax1.scatter(
            [p["area_km2"] for p in samp],
            [p["slope_mm"] for p in samp],
            s=6,
            color="#94a3b8",
            alpha=0.20,
            edgecolors="none",
            label="Píxeles MDE",
        )
    ax_vals = [b["area_km2"] for b in bins]
    sy_vals = [b["slope_mm"] for b in bins]
    sm_vals = [b.get("slope_smooth_mm", b["slope_mm"]) for b in bins]
    p25 = [b["slope_p25"] for b in bins]
    p75 = [b["slope_p75"] for b in bins]
    ax1.fill_between(ax_vals, p25, p75, color="#56b4e9", alpha=0.20, label="Banda P25–P75")
    ax1.scatter(ax_vals, sy_vals, s=16, color="#64748b", alpha=0.65, zorder=3, label="Mediana por bin")
    ax1.plot(ax_vals, sm_vals, "-", color="#0072b2", linewidth=2.0, zorder=4, label="Tendencia suavizada S(A)")

    au_km2 = sa.get("threshold_area_km2")
    theta = sa.get("flint_theta")
    ks = sa.get("flint_ks")
    m1 = sa.get("hillslope_slope_log")
    b1 = sa.get("hillslope_intercept_log")
    au_lbl = _fmt_au_ha(sa)
    flint_ok = bool(sa.get("flint_resolved", True))
    sec_pk = sa.get("secondary_fluvial_peak") or None

    if flint_ok and au_km2:
        au_f = float(au_km2)
        lx_all = np.log10(np.asarray(ax_vals, dtype=float))
        ly_all = np.log10(np.asarray(sm_vals, dtype=float))
        if ks and theta and float(theta) > 0:
            if m1 is not None and b1 is not None:
                hill_x = np.array([a for a in ax_vals if a <= au_f], dtype=float)
                if hill_x.size >= 2:
                    hill_y = (10.0 ** float(b1)) * (hill_x ** float(m1))
                    ax1.plot(hill_x, hill_y, "-.", color="#e69f00", linewidth=1.4, zorder=5, label=f"Tramo ladera (m1={float(m1):+.2f})")
            fluv_cap = (
                min(au_f * (10.0 ** 2.2), float(sec_pk["area_km2"]) * 0.7)
                if sec_pk
                else au_f * (10.0 ** 1.8)
            )
            fluv_x = np.array([a for a in ax_vals if au_f <= a <= fluv_cap], dtype=float)
            if fluv_x.size < 2:
                fluv_x = np.array([a for a in ax_vals if a >= au_f], dtype=float)[:4]
            if fluv_x.size >= 2:
                fluv_y = float(ks) * (fluv_x ** (-float(theta)))
                fluv_lbl = (
                    f"Descenso 1.º pico (θ₁={float(theta):.2f})"
                    if sec_pk
                    else f"Tramo fluvial Flint (θ={float(theta):.2f})"
                )
                ax1.plot(fluv_x, fluv_y, "--", color="#009e73" if sec_pk else "#d55e00", linewidth=1.55, zorder=5, label=fluv_lbl)
            au_y = float(10.0 ** float(np.interp(math.log10(au_f), lx_all, ly_all)))
            ax1.scatter([au_f], [au_y], marker="D", s=44, color="#009e73", edgecolor="#0f172a", zorder=6)

        if sec_pk:
            lbl_au = f"1.º pico (ladera→surco): {au_lbl} ha"
        elif sa.get("detection_regime") == "rollover_limite_resolucion":
            lbl_au = f"Rollover S–A: Au = {au_lbl} ha (límite MDE)"
        else:
            lbl_au = f"Cambio de sentido Au = {au_lbl} ha"
        ax1.axvline(au_f, color="#009e73", linestyle=":", linewidth=1.65, zorder=5, label=lbl_au)

        # 2.º pico fluvial en MDE fino (doble escala explícita — nunca en valle)
        if sec_pk and sec_pk.get("area_km2"):
            au2_f = float(sec_pk["area_km2"])
            au2_ha = float(sec_pk["area_ha"])
            au2_y = float(10.0 ** float(np.interp(math.log10(au2_f), lx_all, ly_all)))
            th2 = float(sec_pk.get("flint_theta") or 0.0)
            ks2 = float(sec_pk.get("flint_ks") or 0.0)
            end2 = float(sec_pk.get("limb_end_km2") or (au2_f * 10.0))
            fluv2_x = np.array([a for a in ax_vals if au2_f <= a <= end2 * 1.05], dtype=float)
            if fluv2_x.size >= 2 and ks2 > 0 and th2 > 0:
                ax1.plot(
                    fluv2_x, ks2 * (fluv2_x ** (-th2)), "--", color="#d55e00", linewidth=1.6, zorder=5,
                    label=f"Descenso fluvial (θ₂={th2:.2f})",
                )
            ax1.scatter([au2_f], [au2_y], marker="s", s=44, color="#d55e00", edgecolor="#0f172a", zorder=6)
            ax1.axvline(
                au2_f, color="#d55e00", linestyle="--", linewidth=1.4, zorder=5,
                label=f"2.º pico fluvial (cauce): {au2_ha:.2f} ha",
            )

    ax1.set_xscale("log")
    ax1.set_yscale("log")
    ax1.set_xlabel("Área acumulada A (km²)", fontsize=8.4)
    ax1.set_ylabel("Pendiente local S (m/m)", fontsize=8.4)
    if flint_ok and sec_pk:
        title_sa = "Curva S–A · Doble Escala en MDE Fino (1.º Pico + 2.º Pico Fluvial)"
    elif flint_ok:
        title_sa = "Curva de Área Umbral S–A (Ladera → Cambio de sentido → Cauce)"
    else:
        title_sa = "Curva S–A (sin rollover claro — ver codo Dd en panel derecho)"
    ax1.set_title(title_sa, fontsize=8.5)
    ax1.tick_params(labelsize=7.8)
    ax1.grid(True, which="both", linestyle="--", alpha=0.28)
    ax1.legend(loc="lower left", fontsize=6.3, framealpha=0.90)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    if sens:
        ax2 = fig.add_subplot(122)
        tx = [p["threshold_ha"] for p in sens]
        dd = [p["drainage_density_km_km2"] for p in sens]
        ax2.plot(tx, dd, "o-", color="#156082", markersize=3.2, linewidth=1.6, label="Dd(Au)")
        dd_elb = sa.get("dd_elbow_ha") or sa.get("threshold_area_ha")
        if dd_elb:
            ax2.axvline(float(dd_elb), color="#009e73", linestyle=":", linewidth=1.5, label=f"Codo operativo Dd ≈ {float(dd_elb):.2f} ha")
        if sec_pk and sec_pk.get("area_ha") and tx and (min(tx) <= float(sec_pk["area_ha"]) <= max(tx)):
            ax2.axvline(
                float(sec_pk["area_ha"]), color="#d55e00", linestyle="--", linewidth=1.35,
                label=f"2.º pico fluvial S–A = {float(sec_pk['area_ha']):.2f} ha",
            )
        ax2.set_xscale("log")
        ax2.set_xlabel("Área umbral Au (ha)", fontsize=8.4)
        ax2.set_ylabel("Densidad de drenaje Dd (km/km²)", fontsize=8.4)
        ax2.set_title("Sensibilidad de Red Hídrica (Dd vs Au)", fontsize=8.8)
        ax2.tick_params(labelsize=7.8)
        ax2.grid(True, which="both", linestyle="--", alpha=0.28)
        ax2.legend(loc="upper right", fontsize=6.8)
        ax2.spines["top"].set_visible(False)
        ax2.spines["right"].set_visible(False)

    return _fig_to_b64(fig)


def _fmt_au_ha(sa: dict) -> str:
    """Formatea el área umbral Au en hectáreas evitando redondeo a 0.00 ha en microcuencas."""
    au_ha = sa.get("threshold_area_ha")
    if au_ha is None:
        return "—"
    v = float(au_ha)
    if v < 0.1:
        return f"{v:.4f}"
    return f"{v:.2f}"


def _plot_tc_comparison_b64(tc: dict) -> Optional[str]:
    methods = tc.get("methods") or []
    if not methods:
        return None
    ordered = sorted(methods, key=lambda m: float(m["minutes"]))
    names = [m["method"] for m in ordered]
    vals = [float(m["minutes"]) for m in ordered]
    in_doms = [bool(m.get("in_domain", True)) for m in ordered]
    med = float((tc.get("summary") or {}).get("median_minutes", 0.0))

    fig = Figure(figsize=(6.6, max(2.8, 0.34 * len(ordered) + 1.0)), tight_layout=True)
    ax = fig.add_subplot(111)
    colors = ["#0072b2" if ok else "#94a3b8" for ok in in_doms]
    bars = ax.barh(names, vals, color=colors, edgecolor="#0f172a", linewidth=0.4, alpha=0.88)
    for bar, ok in zip(bars, in_doms):
        if not ok:
            bar.set_hatch("//")
    max_v = max(vals) if vals else 1.0
    for bar, val, ok in zip(bars, vals, in_doms):
        suffix = "" if ok else " *"
        ax.text(
            bar.get_width() + max_v * 0.015,
            bar.get_y() + bar.get_height() / 2.0,
            f"{val:.1f} min{suffix}",
            va="center",
            fontsize=7.6,
            color="#0f172a" if ok else "#475569",
        )
    if med > 0:
        ax.axvline(med, color="#d55e00", linestyle="--", linewidth=1.4, label=f"Mediana en dominio = {med:.1f} min")
        ax.legend(loc="lower right", fontsize=7.6)
    ax.set_xlabel("Tiempo de concentración Tc (min)  (* fuera de rango típico de calibración)", fontsize=8.0)
    ax.set_title("Comparativa de Tiempos de Concentración (unificados en minutos)", fontsize=9.3)
    ax.set_xlim(0.0, max_v * 1.26)
    ax.tick_params(labelsize=7.8)
    ax.grid(axis="x", linestyle="--", alpha=0.32)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


class MorphometricsReportBuilder:
    """Genera el reporte técnico-científico HTML completo de análisis morfométrico."""

    @staticmethod
    def build_parameter_rows(results: dict) -> list[tuple[str, str, str, str, str]]:
        """Aplana los 7 grupos morfométricos (55 parámetros) para tabla GUI, CSV y HTML."""
        MI = MorphometricInterpreter
        basic = results.get("basic") or {}
        relief = results.get("relief") or {}
        shape = results.get("shape") or {}
        network = results.get("network") or {}
        mc = results.get("main_channel") or {}
        tc = results.get("time_of_concentration") or {}
        sa = results.get("threshold_area") or {}

        perim_note = (
            f"Suavizado topológico (contorno ráster crudo: {_fmt(basic.get('perimeter_raw_km'), '{:.4f}')} km)"
            if basic.get("perimeter_smoothed")
            else ""
        )
        co_adim = relief.get("orographic_coefficient")
        co_fournier = relief.get("orographic_coefficient_fournier_m2_km2")
        if co_fournier is None and co_adim is not None:
            co_fournier = float(co_adim) * 1_000_000.0
        co_rel_fournier = relief.get("orographic_coefficient_rel_fournier_m2_km2")
        if co_rel_fournier is None and relief.get("orographic_coefficient_relative") is not None:
            co_rel_fournier = float(relief["orographic_coefficient_relative"]) * 1_000_000.0
        co_interp = (
            f"Relieve acentuado / montañoso (Co ≥ 6 m²/km², Fournier 1960; adim. = {_fmt(co_adim, '{:.6f}')})"
            if (co_fournier is not None and float(co_fournier) >= 6.0)
            else (
                f"Relieve suave a moderado (Co < 6 m²/km², Fournier 1960; adim. = {_fmt(co_adim, '{:.6f}')})"
                if co_fournier is not None
                else ""
            )
        )
        nu_note = (
            f"Cauces continuos de Strahler (desde {network.get('raw_links_count')} enlaces GIS)"
            if network.get("raw_links_count") and network.get("raw_links_count") != network.get("total_segments_nu")
            else "Cauces continuos de Strahler"
        )

        rows: list[tuple[str, str, str, str, str]] = [
            # 1. Básicos
            ("1. Parámetros Básicos", "Área de la cuenca (A)", _fmt(basic.get("area_km2"), "{:.4f}"), "km²", MI.interpret_area(basic.get("area_km2"))),
            ("1. Parámetros Básicos", "Perímetro (P)", _fmt(basic.get("perimeter_km"), "{:.4f}"), "km", perim_note),
            ("1. Parámetros Básicos", "Longitud de la cuenca (Lb)", _fmt(basic.get("basin_length_km"), "{:.4f}"), "km", "Distancia axial salida–divisoria (Horton 1932)"),
            ("1. Parámetros Básicos", "Ancho medio de la cuenca (B)", _fmt(basic.get("basin_width_km") or shape.get("mean_width_km"), "{:.4f}"), "km", "B = A / Lb"),
            ("1. Parámetros Básicos", "Elevación máxima", _fmt(basic.get("elevation_max_m"), "{:.2f}"), "m", ""),
            ("1. Parámetros Básicos", "Elevación mínima", _fmt(basic.get("elevation_min_m"), "{:.2f}"), "m", ""),
            ("1. Parámetros Básicos", "Elevación media", _fmt(basic.get("elevation_mean_m"), "{:.2f}"), "m", ""),
            ("1. Parámetros Básicos", "Orden de cauce (Strahler)", _fmt(basic.get("basin_order"), "{:.0f}"), "—", ""),
            # 2. Relieve
            ("2. Relieve y Pendientes", "Relieve (H)", _fmt(relief.get("relief_h_m"), "{:.2f}"), "m", "Energía potencial disponible entre divisoria y punto de salida"),
            ("2. Relieve y Pendientes", "Pendiente media de la cuenca (porcentaje)", _fmt(relief.get("mean_slope_percent"), "{:.2f}"), "%", MI.interpret_slope_igac(relief.get("mean_slope_percent"))),
            ("2. Relieve y Pendientes", "Pendiente media de la cuenca (grados)", _fmt(relief.get("mean_slope_degrees"), "{:.2f}"), "°", ""),
            ("2. Relieve y Pendientes", "Integral hipsométrica (HI)", _fmt(relief.get("hypsometric_integral"), "{:.4f}"), "—", MI.interpret_hi(relief.get("hypsometric_integral"))),
            ("2. Relieve y Pendientes", "Número de rugosidad (Rn)", _fmt(relief.get("ruggedness_number_rn"), "{:.4f}"), "—", MI.interpret_ruggedness(relief.get("ruggedness_number_rn"))),
            ("2. Relieve y Pendientes", "Coeficiente de masividad (Km)", _fmt(relief.get("massiveness_coefficient_m_km2"), "{:.3f}"), "m/km²", "Martonne: grado de carácter montañoso por unidad de área"),
            ("2. Relieve y Pendientes", "Coeficiente orográfico (Co — Fournier 1960)", _fmt(co_fournier, "{:.2f}"), "m²/km²", co_interp),
            ("2. Relieve y Pendientes", "Coeficiente orográfico relativo (Co,rel)", _fmt(co_rel_fournier, "{:.2f}"), "m²/km²", "Fournier (1960): (Z_media − Z_min)² / A (m²/km²)"),
            ("2. Relieve y Pendientes", "Relación de relieve (Rh)", _fmt(relief.get("relief_ratio_m_per_km"), "{:.2f}"), "m/km", "Schumm (1956): gradiente global de energía del terreno"),
            # 3. Forma
            ("3. Forma y Asimetría", "Coeficiente de compacidad de Gravelius (Kc)", _fmt(shape.get("compactness_kc"), "{:.4f}"), "—", MI.interpret_kc(shape.get("compactness_kc"))),
            ("3. Forma y Asimetría", "Factor de forma (Ff) — Horton (1932)", _fmt(shape.get("form_factor_ff"), "{:.4f}"), "—", MI.interpret_ff(shape.get("form_factor_ff"))),
            ("3. Forma y Asimetría", "Relación de elongación (Re) — Schumm (1956)", _fmt(shape.get("elongation_ratio_re"), "{:.4f}"), "—", MI.interpret_re(shape.get("elongation_ratio_re"))),
            ("3. Forma y Asimetría", "Relación de circularidad (Rc) — Miller (1953)", _fmt(shape.get("circularity_ratio_rc"), "{:.4f}"), "—", MI.interpret_rc(shape.get("circularity_ratio_rc"))),
            ("3. Forma y Asimetría", "Factor de asimetría (Af)", _fmt(shape.get("asymmetry_factor_af"), "{:.2f}"), "%", MI.interpret_asymmetry(shape.get("asymmetry_factor_af"))),
            ("3. Forma y Asimetría", "Relación de ajuste / Fitness Ratio (Rf)", _fmt(shape.get("fitness_ratio_rf"), "{:.4f}"), "—", "Melton (1957): Rf = Lc / P (eficiencia longitudinal del colector)"),
            ("3. Forma y Asimetría", "Índice de alargamiento (Ia)", _fmt(shape.get("elongation_index_ia"), "{:.4f}"), "—", "Mayor Ia indica mayor alargamiento y respuesta escalonada"),
            ("3. Forma y Asimetría", "Rectángulo equivalente — lado mayor", _fmt(shape.get("equivalent_rectangle_l_max_km"), "{:.3f}"), "km", ""),
            ("3. Forma y Asimetría", "Rectángulo equivalente — lado menor", _fmt(shape.get("equivalent_rectangle_l_min_km"), "{:.3f}"), "km", ""),
            # 4. Red Hídrica
            ("4. Red Hídrica", "Número total de cauces (Nu)", _fmt(network.get("total_segments_nu"), "{:.0f}"), "cauces", nu_note),
            ("4. Red Hídrica", "Longitud total de cauces (Lt)", _fmt(network.get("total_length_km"), "{:.3f}"), "km", ""),
            ("4. Red Hídrica", "Longitud media de cauces (Lm)", _fmt(network.get("mean_stream_length_km"), "{:.4f}"), "km", "Strahler (1964)"),
            ("4. Red Hídrica", "Densidad de drenaje (Dd)", _fmt(network.get("drainage_density_km_km2"), "{:.4f}"), "km/km²", MI.interpret_drainage_density(network.get("drainage_density_km_km2"))),
            ("4. Red Hídrica", "Frecuencia de cauces (Fs)", _fmt(network.get("stream_frequency_per_km2"), "{:.4f}"), "cauces/km²", "Número de cauces continuos por km² (Horton 1945)"),
            ("4. Red Hídrica", "Textura de drenaje (Dt)", _fmt(network.get("drainage_texture_dt"), "{:.4f}"), "cauces/km", MI.interpret_drainage_texture(network.get("drainage_texture_dt"))),
            ("4. Red Hídrica", "Intensidad de drenaje (Id)", _fmt(network.get("drainage_intensity_id"), "{:.4f}"), "km⁻¹", "Faniran (1968): Id = Fs / Dd"),
            ("4. Red Hídrica", "Longitud del flujo superficial (Lo)", _fmt(network.get("overland_flow_length_km"), "{:.4f}"), "km", "Horton (1945): distancia media de ladera antes de encauzarse"),
            ("4. Red Hídrica", "Constante de mantenimiento del cauce (C)", _fmt(network.get("channel_maintenance_constant_km2_km"), "{:.4f}"), "km²/km", "Schumm (1956): área mínima requerida para sostener 1 km de cauce"),
            ("4. Red Hídrica", "Número de infiltración (If)", _fmt(network.get("infiltration_number_if"), "{:.4f}"), "km⁻³", "Faniran (1968): mayor If implica menor infiltración y mayor escorrentía"),
            ("4. Red Hídrica", "Relación de bifurcación media (Rb)", _fmt(network.get("mean_bifurcation_ratio"), "{:.4f}"), "—", MI.interpret_bifurcation_ratio(network.get("mean_bifurcation_ratio"))),
            ("4. Red Hídrica", "Coeficiente de almacenamiento de red (ρ, Horton)", _fmt(network.get("horton_storage_coef_rho"), "{:.4f}"), "—", MI.interpret_horton_rho(network.get("horton_storage_coef_rho"))),
            ("4. Red Hídrica", "Densidad de confluencias", _fmt(network.get("confluence_density_per_km2"), "{:.4f}"), "conf./km²", f"{network.get('confluence_count', 0)} confluencias topológicas reales"),
            ("4. Red Hídrica", "Sinuosidad media de la red", _fmt(network.get("mean_sinuosity"), "{:.4f}"), "—", MI.interpret_sinuosity(network.get("mean_sinuosity"))),
        ]
        for order_val, length_km in sorted((network.get("length_km_by_order") or {}).items()):
            cnt = (network.get("segment_count_by_order") or {}).get(order_val, 0)
            raw_cnt = (network.get("raw_links_by_order") or {}).get(order_val)
            ord_note = f"{raw_cnt} enlaces" if (raw_cnt and raw_cnt != cnt) else ""
            rows.append(("4. Red Hídrica", f"  Orden {order_val}: Nu / longitud", f"{cnt} / {_fmt(length_km, '{:.3f}')}", "cauces / km", ord_note))

        # 5. Cauce Principal
        rows += [
            ("5. Cauce Principal", "Longitud del cauce principal (Lc)", _fmt(mc.get("length_km"), "{:.4f}"), "km", "Trayectoria hidráulica más larga cabecera–salida"),
            ("5. Cauce Principal", "Longitud al centroide (Lca)", _fmt(mc.get("length_to_centroid_km"), "{:.4f}"), "km", MI.interpret_lca_ratio(mc.get("length_to_centroid_km"), mc.get("length_km"))),
            ("5. Cauce Principal", "Elevación inicial (cabecera)", _fmt(mc.get("elevation_headwater_m"), "{:.2f}"), "m", ""),
            ("5. Cauce Principal", "Elevación final (salida)", _fmt(mc.get("elevation_outlet_m"), "{:.2f}"), "m", ""),
            ("5. Cauce Principal", "Gradiente del cauce principal", _fmt(mc.get("gradient_m_per_km"), "{:.2f}"), "m/km", ""),
            ("5. Cauce Principal", "Sinuosidad del cauce principal", _fmt(mc.get("sinuosity"), "{:.4f}"), "—", MI.interpret_sinuosity(mc.get("sinuosity"), mc.get("length_km"), basic.get("basin_length_km"))),
            ("5. Cauce Principal", "Pendiente del cauce — extremos (S)", _fmt(mc.get("slope_simple_mm"), "{:.5f}"), "m/m", f"{_fmt(mc.get('slope_simple_pct'), '{:.2f}')}%"),
            ("5. Cauce Principal", "Pendiente media 10–85", _fmt(mc.get("slope_10_85_mm"), "{:.5f}"), "m/m", "Pendiente representativa sin extremos de cabecera/desembocadura"),
            ("5. Cauce Principal", "Pendiente compensada (Regresión lineal)", _fmt(mc.get("slope_lr_mm"), "{:.5f}"), "m/m", f"R² = {_fmt(mc.get('slope_lr_r2'), '{:.4f}')}"),
            ("5. Cauce Principal", "Pendiente compensada — RL (%)", _fmt(mc.get("slope_lr_pct"), "{:.3f}"), "%", ""),
            ("5. Cauce Principal", "Pendiente compensada (Taylor-Schwartz)", _fmt(mc.get("slope_ts_mm"), "{:.5f}"), "m/m", MI.interpret_channel_slope_contrast(relief.get("mean_slope_percent"), mc.get("slope_ts_pct"))),
            ("5. Cauce Principal", "Pendiente compensada — TS (%)", _fmt(mc.get("slope_ts_pct"), "{:.3f}"), "%", "Pendiente hidráulica equivalente usada en el cálculo de Tc"),
        ]

        # 5b. Hidráulica Urbana (cuando está activo Nivel 1 o Nivel 2)
        urb = results.get("urban_hydraulics") or {}
        if urb.get("enabled"):
            path_txt = " → ".join(urb.get("critical_path_nodes") or [])
            rows += [
                ("5b. Hidráulica Urbana (Ruta Crítica)", "Régimen adoptado", str(urb.get("mode_label", "Urbano")), "—", path_txt),
                ("5b. Hidráulica Urbana (Ruta Crítica)", "Longitud ruta hidráulica crítica", _fmt(urb.get("critical_length_m"), "{:.1f}"), "m", f"{_fmt(urb.get('critical_length_km'), '{:.4f}')} km ({urb.get('all_reaches_count', 1)} tramo(s) en red)"),
                ("5b. Hidráulica Urbana (Ruta Crítica)", "Tiempo de entrada superficial (te)", _fmt(urb.get("t_entry_min"), "{:.2f}"), "min", "Escorrentía hasta primer sumidero (RAS Art. 134)"),
                ("5b. Hidráulica Urbana (Ruta Crítica)", "Tiempo de tránsito en red/colector", _fmt(urb.get("t_travel_min"), "{:.2f}"), "min", f"Velocidad media efectiva V = {_fmt(urb.get('mean_velocity_ms'), '{:.2f}')} m/s"),
                ("5b. Hidráulica Urbana (Ruta Crítica)", "Tc Hidráulico Urbano adoptado", _fmt(urb.get("tc_urban_min"), "{:.2f}"), "min", "Tc = te + Σ(Li / 60·Vi) (Manning + HEC-22)"),
                ("5b. Hidráulica Urbana (Ruta Crítica)", "Pendiente geométrica / efectiva (S0 / Sf)", f"{_fmt(urb.get('slope_geom_pct'), '{:.2f}')} / {_fmt(urb.get('slope_eff_pct'), '{:.2f}')}", "%", f"Pérdida menor acumulada en pozos hm = {_fmt(urb.get('total_headloss_m'), '{:.3f}')} m"),
                ("5b. Hidráulica Urbana (Ruta Crítica)", "Capacidad a llenado de diseño en descarga", _fmt(urb.get("q_capacity_outlet_m3s"), "{:.3f}"), "m³/s", f"{len(urb.get('warnings') or [])} alerta(s) normativas RAS/HEC-22"),
            ]
            qline = urb.get("qgis_line_geometry") or {}
            if qline:
                rows.append((
                    "5b. Hidráulica Urbana (Ruta Crítica)",
                    "Profundidad media de batea (MDE → Batea)",
                    _fmt(qline.get("invert_depth_m"), "{:.2f}"),
                    "m",
                    f"Z_MDE ({_fmt(qline.get('z_surface_start_m'), '{:.2f}')} → {_fmt(qline.get('z_surface_end_m'), '{:.2f}')} m) "
                    f"→ Z_batea ({_fmt(qline.get('z_invert_start_m'), '{:.2f}')} → {_fmt(qline.get('z_invert_end_m'), '{:.2f}')} m)",
                ))
            comb = urb.get("combined_channel") or {}
            if comb:
                rows += [
                    (
                        "5b. Hidráulica Urbana (Ruta Crítica)",
                        "División cauce D8 (Aguas arriba / Aguas abajo)",
                        f"{_fmt(comb.get('length_upstream_m'), '{:.0f}')} / {_fmt(comb.get('length_downstream_m'), '{:.0f}')}",
                        "m",
                        f"Punto descarga proyectado a {_fmt(comb.get('snap_distance_m'), '{:.1f}')} m del eje D8 · Topología: {comb.get('topology', '')}",
                    ),
                    (
                        "5b. Hidráulica Urbana (Ruta Crítica)",
                        "Tránsito cauce receptor abierto (Δt)",
                        _fmt(comb.get("channel_travel_time_min"), "{:.2f}"),
                        "min",
                        f"Método: {comb.get('channel_method_label') or comb.get('channel_method_used', '')} (L_tramo = {_fmt(comb.get('active_channel_length_m'), '{:.0f}')} m, S = {_fmt(comb.get('active_channel_slope_pct'), '{:.2f}')}%)",
                    ),
                    (
                        "5b. Hidráulica Urbana (Ruta Crítica)",
                        "Tc combinado (Red + Tramo D8)",
                        _fmt(urb.get("tc_combined_min"), "{:.2f}"),
                        "min",
                        "Suma en serie o referencia de desfase para Hidrograma Compuesto Mixto en Paso 6",
                    ),
                ]

        # 6. Tiempos de Concentración (TODOS en min) y Almacenamiento
        for m in tc.get("methods") or []:
            hr_s = f"{_fmt(m.get('minutes') / 60.0 if m.get('minutes') else None, '{:.2f}')} h"
            d_note = m.get("domain_note") or ""
            interp_tc = f"{hr_s} · {d_note}" if d_note else hr_s
            rows.append(("6. Tiempos de Concentración (min)", m["method"], _fmt(m.get("minutes"), "{:.2f}"), "min", interp_tc))
        summary = tc.get("summary") or {}
        if summary:
            out_m = summary.get("out_of_domain_methods") or []
            dom_s = (
                f"Calculada sobre {summary.get('in_domain_count', 0)}/{summary.get('total_count', 0)} métodos en dominio"
                if out_m
                else ""
            )
            rows += [
                ("6. Tiempos de Concentración (min)", "Mediana de Tc (referencia)", _fmt(summary.get("median_minutes"), "{:.2f}"), "min", dom_s),
                ("6. Tiempos de Concentración (min)", "Promedio de Tc", _fmt(summary.get("mean_minutes"), "{:.2f}"), "min", dom_s),
                ("6. Tiempos de Concentración (min)", "Rango en dominio (Mínimo – Máximo)", f"{_fmt(summary.get('min_minutes'), '{:.1f}')} – {_fmt(summary.get('max_minutes'), '{:.1f}')}", "min", ""),
                ("6. Tiempos de Concentración (min)", "Coeficiente de almacenamiento (R, Clark)", _fmt(summary.get("storage_coefficient_clark_min"), "{:.2f}"), "min", "Preliminar R = 1.5·Tc_med (HEC-HMS; calibrar con caudal)"),
            ]

        # 7. Área Umbral S–A
        if sa.get("available"):
            au_ha_txt = _fmt_au_ha(sa)
            au_m2 = sa.get("threshold_area_m2")
            extra_m2 = f" ({au_m2:.0f} m²)" if (au_m2 is not None and float(sa.get("threshold_area_ha", 1.0)) < 0.1) else ""
            win = sa.get("search_window_ha") or []
            win_s = f" · ventana física [{win[0]:.2f}–{win[1]:.1f} ha]" if len(win) == 2 else ""
            reg_note = f" · {sa.get('regime_note')}" if sa.get("regime_note") else ""
            theta_val = sa.get("flint_theta")
            theta_txt = _fmt(theta_val, "{:.4f}") if theta_val is not None else "N/R"
            theta_interp = (
                f"R² tramo fluvial = {_fmt(sa.get('flint_r2'), '{:.3f}')}"
                if theta_val is not None
                else (
                    "No resuelto en MDE fino con knickpoints o drenaje urbano; Au adoptado desde codo Dd(Au)"
                    if sa.get("detection_regime") == "mde_fino_bimodal_dd"
                    else "No resuelto con MDE actual (inicio de cauces subpíxel o llanura; sin θ negativo)"
                )
            )
            ks_val = sa.get("flint_ks")
            sec_pk = sa.get("secondary_fluvial_peak") or None
            rows += [
                ("7. Área Umbral (S–A)", "Área umbral 1.º pico S–A (Au)" if sec_pk else "Área umbral de inicio de cauces (Au)", au_ha_txt, "ha", f"{_fmt(sa.get('threshold_area_km2'), '{:.6f}')} km²{extra_m2} (~{sa.get('threshold_cells', 0)} celdas MDE){win_s}{reg_note}"),
            ]
            if sec_pk:
                rows.append((
                    "7. Área Umbral (S–A)",
                    "Área umbral fluvial — 2.º pico (MDE fino)",
                    f"{float(sec_pk['area_ha']):.2f}",
                    "ha",
                    f"{float(sec_pk['area_km2']):.6f} km² ({float(sec_pk['area_m2']):.0f} m²) · θ₂ = {float(sec_pk.get('flint_theta', 0)):.3f} (inicio de incisión en cauce/quebrada)",
                ))
            rows += [
                ("7. Área Umbral (S–A)", "Índice de concavidad fluvial (θ, Flint)", theta_txt, "—", theta_interp),
                ("7. Área Umbral (S–A)", "Índice de inclinación fluvial (ks, Flint)", _fmt(ks_val, "{:.4f}") if ks_val is not None else "N/R", "—", "S = ks · A^(-θ) (Flint 1974)"),
            ]
        return rows

    @staticmethod
    def _build_interpretive_narratives(results: dict) -> dict[str, str]:
        """Genera interpretaciones técnicas verificables a partir exclusivamente de los valores calculados."""
        MI = MorphometricInterpreter
        basic = results.get("basic") or {}
        relief = results.get("relief") or {}
        shape = results.get("shape") or {}
        net = results.get("network") or {}
        mc = results.get("main_channel") or {}
        tc = results.get("time_of_concentration") or {}
        sa = results.get("threshold_area") or {}
        wf = results.get("width_function") or []

        # Narrativa de forma
        kc = shape.get("compactness_kc")
        ff = shape.get("form_factor_ff")
        re_v = shape.get("elongation_ratio_re")
        af = shape.get("asymmetry_factor_af")
        shape_txt = (
            f"La cuenca presenta un coeficiente de compacidad de Gravelius Kc = {_fmt(kc, '{:.3f}')} "
            f"({MI.interpret_kc(kc)}), factor de forma Ff = {_fmt(ff, '{:.3f}')} ({MI.interpret_ff(ff)}) "
            f"y relación de elongación Re = {_fmt(re_v, '{:.3f}')} ({MI.interpret_re(re_v)}). "
        )
        if af is not None:
            shape_txt += f"El factor de asimetría de Hare y Gardner es Af = {af:.1f}% ({MI.interpret_asymmetry(af)}). "
        if wf and mc.get("length_km"):
            peak = max(wf, key=lambda s: s["width_km"])
            rel_pos = peak["distance_km"] / float(mc["length_km"])
            pos_desc = (
                "cerca de la salida, favoreciendo concentración rápida del hidrograma"
                if rel_pos < 0.35
                else (
                    "en el tercio superior (cabecera), lo que tiende a laminar y distribuir el pico"
                    if rel_pos > 0.65
                    else "en la zona media de la cuenca, produciendo una respuesta equilibrada"
                )
            )
            shape_txt += (
                f"La función de ancho alcanza un máximo de {peak['width_km']:.2f} km a "
                f"{peak['distance_km']:.2f} km del punto de salida ({pos_desc})."
            )

        # Narrativa de relieve
        hi = relief.get("hypsometric_integral")
        sc = relief.get("mean_slope_percent")
        rn = relief.get("ruggedness_number_rn")
        relief_txt = (
            f"Con un desnivel topográfico H = {_fmt(relief.get('relief_h_m'), '{:.1f}')} m "
            f"(entre {_fmt(basic.get('elevation_min_m'), '{:.1f}')} m y {_fmt(basic.get('elevation_max_m'), '{:.1f}')} m s. n. m.) "
            f"y una pendiente media de {_fmt(sc, '{:.2f}')}% ({_fmt(relief.get('mean_slope_degrees'), '{:.2f}')}°), "
            f"el relieve se clasifica como {MI.interpret_slope_igac(sc)}. "
            f"La integral hipsométrica HI = {_fmt(hi, '{:.3f}')} sitúa la cuenca en estado de "
            f"{MI.interpret_hi(hi)}. El número de rugosidad de Melton-Strahler es Rn = {_fmt(rn, '{:.3f}')}."
        )

        # Narrativa de red y cauce principal
        dd = net.get("drainage_density_km_km2")
        dt = net.get("drainage_texture_dt")
        rb = net.get("mean_bifurcation_ratio")
        net_txt = (
            f"La red hídrica de orden {net.get('basin_order', '—')} (Strahler) suma "
            f"{net.get('total_segments_nu', 0)} tramos con longitud total Lt = {_fmt(net.get('total_length_km'), '{:.2f}')} km, "
            f"densidad de drenaje Dd = {_fmt(dd, '{:.3f}')} km/km² ({MI.interpret_drainage_density(dd)}), "
            f"textura Dt = {_fmt(dt, '{:.3f}')} cauces/km ({MI.interpret_drainage_texture(dt)}) y relación de bifurcación media "
            f"Rb = {_fmt(rb, '{:.2f}')} ({MI.interpret_bifurcation_ratio(rb)}). "
            f"El cauce principal (Lc = {_fmt(mc.get('length_km'), '{:.2f}')} km, sinuosidad = {_fmt(mc.get('sinuosity'), '{:.2f}')}, "
            f"{MI.interpret_sinuosity(mc.get('sinuosity'))}) registra una pendiente compensada de Taylor-Schwartz de "
            f"{_fmt(mc.get('slope_ts_pct'), '{:.2f}')}% y por regresión lineal de {_fmt(mc.get('slope_lr_pct'), '{:.2f}')}%."
        )
        if sa.get("available"):
            theta_v = sa.get("flint_theta")
            if theta_v is not None:
                net_txt += (
                    f" El análisis bi-logarítmico S–A identifica un área umbral de inicio de cauces "
                    f"Au ≈ {_fmt_au_ha(sa)} ha ({sa['threshold_area_km2']:.6f} km², ~{sa['threshold_cells']} celdas MDE) "
                    f"con concavidad fluvial θ = {float(theta_v):.3f} (Flint, 1974)."
                )
            elif sa.get("detection_regime") == "mde_fino_bimodal_dd":
                net_txt += (
                    f" En el MDE de alta resolución ({sa.get('cell_size_m', '—')} m) los picos secundarios "
                    f"(knickpoints o drenaje urbano) impiden un ajuste Flint único; por seguridad física se adopta "
                    f"Au ≈ {_fmt_au_ha(sa)} ha (~{sa['threshold_cells']} celdas) desde el codo de sensibilidad Dd(Au)."
                )
            else:
                net_txt += (
                    f" El análisis S–A no resuelve un rollover fluvial nítido a la escala del MDE "
                    f"({sa.get('cell_size_m', '—')} m); por seguridad física se estima Au ≈ {_fmt_au_ha(sa)} ha "
                    f"(~{sa['threshold_cells']} celdas) desde el codo de sensibilidad Dd(Au) sin forzar θ negativo."
                )

        # Narrativa de tiempos de concentración con cruce morfométrico automático
        summ = tc.get("summary") or {}
        med = summ.get("median_minutes")
        in_dom_n = summ.get("in_domain_count", len(tc.get("methods") or []))
        tot_n = summ.get("total_count", len(tc.get("methods") or []))
        out_names = summ.get("out_of_domain_methods") or []
        tc_txt = (
            f"Evaluados {tot_n} métodos empíricos unificados en minutos ({in_dom_n} dentro de dominio físico), "
            f"el tiempo de concentración de consenso presenta una mediana de {_fmt(med, '{:.1f}')} min "
            f"({_fmt(med / 60.0 if med else None, '{:.2f}')} h), promedio de {_fmt(summ.get('mean_minutes'), '{:.1f}')} min "
            f"y rango en dominio entre {_fmt(summ.get('min_minutes'), '{:.1f}')} y {_fmt(summ.get('max_minutes'), '{:.1f}')} min. "
        )
        if out_names:
            tc_txt += (
                f"Se excluyeron de la estadística de consenso {', '.join(out_names)} por encontrarse fuera "
                "de su rango empírico de calibración para esta cuenca. "
            )
        if med is not None:
            resp = (
                "respuesta hidrológica muy rápida (cuenca torrencial / propensa a crecientes súbitas)"
                if med < 60.0
                else (
                    "respuesta hidrológica moderadamente rápida"
                    if med < 240.0
                    else "respuesta hidrológica moderada a lenta con atenuación de onda"
                )
            )
            tc_txt += f"Este orden de magnitud indica una {resp}. "

            # Cruce físico automático: velocidad aparente + forma + sinuosidad + contraste ladera/cauce
            lc_km = mc.get("length_km")
            lb_km = basic.get("basin_length_km")
            lca_km = mc.get("length_to_centroid_km")
            sinu = mc.get("sinuosity")
            s_basin = relief.get("mean_slope_percent")
            s_ch = mc.get("slope_ts_pct") or mc.get("slope_simple_pct")

            cross_notes = []
            if lc_km and med > 0:
                v_app = (float(lc_km) * 1000.0) / (float(med) * 60.0)
                cross_notes.append(
                    f"velocidad media aparente v = Lc / Tc_med = {v_app:.2f} m/s"
                )
            if ff is not None and kc is not None:
                if float(ff) < 0.45 or float(kc) >= 1.50:
                    cross_notes.append(
                        f"forma alargada (Ff = {ff:.3f}, Kc = {kc:.2f}) que favorece llegada escalonada y atenúa el pico"
                    )
                else:
                    cross_notes.append(
                        f"forma compacta (Ff = {ff:.3f}, Kc = {kc:.2f}) que favorece concentración rápida en la salida"
                    )
            if lca_km and lc_km and float(lc_km) > 0:
                r_lca = float(lca_km) / float(lc_km)
                pos_lca = "tercio inferior" if r_lca < 0.35 else ("tercio superior" if r_lca > 0.65 else "tercio medio")
                cross_notes.append(f"centroide en el {pos_lca} (Lca/Lc = {r_lca:.2f})")
            if sinu is not None and float(sinu) >= 1.50:
                ratio_str = f", Lc/Lb = {float(lc_km) / float(lb_km):.2f}" if (lc_km and lb_km and float(lb_km) > 0) else ""
                cross_notes.append(
                    f"cauce principal meándrico (Si = {sinu:.2f}{ratio_str}) que alarga el recorrido y frena el tránsito en canal"
                )
            if s_basin and s_ch and float(s_ch) > 0:
                c_rat = float(s_basin) / float(s_ch)
                if c_rat >= 3.0:
                    cross_notes.append(
                        f"contraste de pendientes ladera/cauce de {c_rat:.1f}:1 ({s_basin:.1f}% vs {s_ch:.2f}%), "
                        "indicando aporte rápido en vertientes pero tránsito controlado por el colector principal"
                    )
            if cross_notes:
                tc_txt += "Cruce geomorfológico de validación: " + "; ".join(cross_notes) + ". "

            tc_txt += (
                f"Se estima un coeficiente de almacenamiento preliminar de Clark "
                f"R ≈ {_fmt(summ.get('storage_coefficient_clark_min'), '{:.1f}')} min "
                f"(R/(Tc+R) = 0.60; calibrar con hidrogramas observados para diseño definitivo)."
            )
        if summ.get("cn_used") is None:
            tc_txt += " Nota: el método USDA-SCS Lag no se calculó al no especificarse un Número de Curva (CN)."

        return {"shape": shape_txt, "relief": relief_txt, "network": net_txt, "tc": tc_txt}

    @classmethod
    def render_html(
        cls,
        results: dict,
        *,
        basin_name: Optional[str] = None,
        author: str = "Ing. Edison Osvaldo Olaya Cortés",
        map_figures: Optional[dict] = None,
        subbasins_summary: Optional[list[dict]] = None,
    ) -> str:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        b_name = basin_name or results.get("basin_name") or "Cuenca Delimitada"
        maps = map_figures or {}
        map_relief_html = render_map_plate_html(maps.get("relief_network"))
        map_slope_html = render_map_plate_html(maps.get("slope"))
        has_any_map = bool(map_relief_html or map_slope_html)
        lightbox_html = MAP_LIGHTBOX_HTML if has_any_map else ""
        basic = results.get("basic") or {}
        relief = results.get("relief") or {}
        shape = results.get("shape") or {}
        net = results.get("network") or {}
        mc = results.get("main_channel") or {}
        tc = results.get("time_of_concentration") or {}
        sa = results.get("threshold_area") or {}
        wf = results.get("width_function") or []
        wsm = results.get("width_spatial_map") or None

        narr = cls._build_interpretive_narratives(results)
        fig_hyps = _plot_hypsometric_b64(relief)
        fig_slope = _plot_slope_classes_b64(relief)
        fig_prof = _plot_profile_b64(mc)
        fig_width = _plot_width_b64(wf, width_spatial_map=wsm)
        fig_sa = _plot_threshold_area_b64(sa)
        fig_tc = _plot_tc_comparison_b64(tc)

        def _img(b64: Optional[str], alt: str, cap: str, wide: bool = False) -> str:
            if not b64:
                return ""
            cls_fig = "fig-block fig-wide" if wide else "fig-block"
            return (
                f'<figure class="{cls_fig}">'
                f'<img src="data:image/png;base64,{b64}" alt="{escape(alt)}">'
                f"<figcaption>{format_math_html(cap)}</figcaption></figure>"
            )

        # Tabla maestra agrupada
        rows = cls.build_parameter_rows(results)
        tr_html = []
        cur_cat = None
        for cat, lbl, val, unit, interp in rows:
            if cat != cur_cat:
                cur_cat = cat
                tr_html.append(f'<tr class="cat-row"><td colspan="4">{escape(cat)}</td></tr>')
            tr_html.append(
                f"<tr><td>{format_math_html(lbl)}</td><td class=\"num\">{escape(val)}</td>"
                f"<td>{escape(unit)}</td><td class=\"interp\">{format_math_html(interp)}</td></tr>"
            )

        # Tabla Tc específica
        tc_rows = "".join(
            f"<tr><td>{escape(m['method'])}</td>"
            f"<td class=\"num\">{m['minutes']:.2f}</td>"
            f"<td class=\"num\">{m['minutes'] / 60.0:.2f}</td>"
            f"<td class=\"interp\">{format_math_html(m.get('domain_note') or 'En dominio')}</td></tr>"
            for m in (tc.get("methods") or [])
        )
        tc_table_html = (
            "<div class=\"table-wrap\"><table><thead><tr>"
            "<th>Método empírico</th><th class=\"num\"><i>T</i><sub>c</sub> (min)</th><th class=\"num\">Equivalente (h)</th>"
            "<th>Validez física</th>"
            "</tr></thead><tbody>" + tc_rows + "</tbody></table></div>"
            if tc_rows
            else "<p class=\"empty-note\">No se pudieron calcular tiempos de concentración.</p>"
        )

        # Tabla clases de pendiente IGAC
        sc_rows = "".join(
            f"<tr><td>{escape(c['label'])}</td><td class=\"num\">{c['percent']:.2f}%</td></tr>"
            for c in (relief.get("slope_classes_igac") or [])
        )
        slope_tbl = (
            "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
            "<th>Clase de pendiente IGAC (%)</th><th class=\"num\">Área de la cuenca (%)</th>"
            "</tr></thead><tbody>" + sc_rows + "</tbody></table></div>"
            if sc_rows
            else ""
        )

        svg_icon = (
            '<svg class="brand-icon" width="24" height="24" viewBox="0 0 24 24" '
            'fill="none" stroke="currentColor" stroke-width="1.75" aria-hidden="true">'
            '<path d="M3 17l6-6 4 4 8-8"></path><path d="M14 7h7v7"></path></svg>'
        )

        tc_summ = tc.get("summary") or {}
        tc_med = tc_summ.get("median_minutes")
        tc_urb = tc_summ.get("urban_tc_minutes")
        tc_kpi_lbl = "<i>T</i><sub>c</sub> urbano" if tc_urb is not None else "<i>T</i><sub>c</sub> mediano"
        tc_kpi_val = tc_urb if tc_urb is not None else tc_med

        # Bloque opcional de Hidráulica Urbana (Nivel 1 / Nivel 2)
        urb = results.get("urban_hydraulics") or {}
        urban_section_html = ""
        urban_refs_html = ""
        if urb.get("enabled"):
            crit_reaches = urb.get("critical_reaches") or []
            u_rows_html = []
            for r in crit_reaches:
                u_rows_html.append(
                    "<tr>"
                    f"<td>{escape(str(r.get('reach_id', '')))}</td>"
                    f"<td>{escape(str(r.get('from_node', '')))} &rarr; {escape(str(r.get('to_node', '')))}</td>"
                    f"<td class=\"num\">{_fmt(r.get('length_m'), '{:.1f}')}</td>"
                    f"<td>{escape(str(r.get('section_label', '')))}</td>"
                    f"<td class=\"num\">{_fmt(r.get('manning_n'), '{:.3f}')}</td>"
                    f"<td class=\"num\">{_fmt(r.get('slope_geom_pct'), '{:.2f}')}</td>"
                    f"<td class=\"num\">{_fmt(r.get('slope_eff_pct'), '{:.2f}')}</td>"
                    f"<td class=\"num\">{_fmt(r.get('headloss_m'), '{:.3f}')}</td>"
                    f"<td class=\"num\">{_fmt(r.get('velocity_ms'), '{:.2f}')}</td>"
                    f"<td class=\"num\">{_fmt(r.get('q_capacity_m3s'), '{:.3f}')}</td>"
                    f"<td class=\"num\">{_fmt(r.get('travel_time_min'), '{:.2f}')}</td>"
                    f"<td class=\"num\">{_fmt(r.get('froude'), '{:.2f}')}</td>"
                    "</tr>"
                )
            u_warns = urb.get("warnings") or []
            u_warn_html = (
                "<p class=\"prose\"><strong>Alertas hidráulicas y normativas (RAS Art. 142 / HEC-22):</strong> "
                + " · ".join(escape(str(w)) for w in u_warns)
                + "</p>"
                if u_warns
                else "<p class=\"prose\">Todos los tramos de la ruta crítica cumplen los criterios de velocidad y pérdidas locales verificados.</p>"
            )
            path_str = " &rarr; ".join(escape(str(n)) for n in (urb.get("critical_path_nodes") or []))
            qline = urb.get("qgis_line_geometry") or {}
            qline_html = ""
            if qline:
                qline_html = (
                    f"<p class=\"prose\"><strong>Trazado sobre capa vectorial QGIS</strong> "
                    f"({escape(str(qline.get('layer_name') or 'Red pluvial'))}, "
                    f"{qline.get('n_segments', 1)} tramo(s)): profundidad media de batea aplicada = "
                    f"<strong>{_fmt(qline.get('invert_depth_m'), '{:.2f}')} m</strong> "
                    f"(<i>Z</i><sub>MDE</sub>: {_fmt(qline.get('z_surface_start_m'), '{:.2f}')} &rarr; {_fmt(qline.get('z_surface_end_m'), '{:.2f}')} m; "
                    f"<i>Z</i><sub>batea</sub> estimada: {_fmt(qline.get('z_invert_start_m'), '{:.2f}')} &rarr; {_fmt(qline.get('z_invert_end_m'), '{:.2f}')} m).</p>"
                )
            comb = urb.get("combined_channel") or {}
            comb_html = ""
            if comb:
                comb_html = (
                    f"<p class=\"prose\"><strong>Acoplamiento con cauce principal D8 (cuenca mixta/combinada):</strong> "
                    f"punto de descarga proyectado sobre el cauce D8 (desviación {_fmt(comb.get('snap_distance_m'), '{:.1f}')} m) "
                    f"dividiendo <i>L</i><sub>arriba</sub> = {_fmt(comb.get('length_upstream_m'), '{:.0f}')} m y "
                    f"<i>L</i><sub>abajo</sub> = {_fmt(comb.get('length_downstream_m'), '{:.0f}')} m | "
                    f"Tránsito en cauce receptor ({escape(str(comb.get('channel_method_label') or comb.get('channel_method_used', '')))}): "
                    f"<strong>&Delta;<i>t</i><sub>cauce</sub> = {_fmt(comb.get('channel_travel_time_min'), '{:.2f}')} min</strong> | "
                    f"Topología: <code>{escape(str(comb.get('topology', '')))}</code> | "
                    f"<i>T</i><sub>c,combinado</sub> = {_fmt(urb.get('tc_combined_min'), '{:.2f}')} min.</p>"
                )
            urban_section_html = (
                f"<h3>Hidráulica de drenaje urbano — {escape(str(urb.get('mode_label', '')))}</h3>"
                f"<p class=\"prose\">Ruta hidráulica crítica: <strong>{path_str}</strong> | "
                f"<i>L</i><sub>crítica</sub> = {_fmt(urb.get('critical_length_m'), '{:.1f}')} m | "
                f"<i>t</i><sub>e</sub> = {_fmt(urb.get('t_entry_min'), '{:.2f}')} min + "
                f"<i>t</i><sub>tránsito</sub> = {_fmt(urb.get('t_travel_min'), '{:.2f}')} min = "
                f"<strong><i>T</i><sub>c,urb</sub> = {_fmt(urb.get('tc_urban_min'), '{:.2f}')} min</strong> | "
                f"<i>V</i><sub>media</sub> = {_fmt(urb.get('mean_velocity_ms'), '{:.2f}')} m/s | "
                f"Pérdida en pozos &Sigma;<i>h</i><sub>m</sub> = {_fmt(urb.get('total_headloss_m'), '{:.3f}')} m.</p>"
                + qline_html
                + comb_html
                + "<div class=\"table-wrap\"><table><thead><tr>"
                "<th>Tramo</th><th>Nodos</th><th class=\"num\">L (m)</th><th>Sección</th>"
                "<th class=\"num\">n</th><th class=\"num\">S<sub>0</sub> (%)</th>"
                "<th class=\"num\">S<sub>f</sub> (%)</th><th class=\"num\">h<sub>m</sub> (m)</th>"
                "<th class=\"num\">V (m/s)</th><th class=\"num\">Q<sub>cap</sub> (m³/s)</th>"
                "<th class=\"num\">t<sub>tramo</sub> (min)</th><th class=\"num\">Fr</th>"
                "</tr></thead><tbody>"
                + "".join(u_rows_html)
                + "</tbody></table></div>"
                + u_warn_html
                + f"<p class=\"prose\"><em>Alcance:</em> {escape(str(urb.get('swmm_note', '')))}</p>"
            )
            urban_refs_html = (
                "<li>FHWA (2009). <em>Urban Drainage Design Manual — Hydraulic Engineering Circular No. 22 (HEC-22)</em>, 3rd ed. U.S. Department of Transportation.</li>"
                "<li>Ministerio de Vivienda, Ciudad y Territorio (2017). <em>Resolución 0330 de 2017 — Reglamento Técnico del Sector de Agua Potable y Saneamiento Básico (RAS)</em>, Arts. 134, 141 y 142.</li>"
            )

        return localize_report_html(f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Informe de Análisis Morfométrico — {escape(b_name)}</title>
<style>
:root {{
  --bg-canvas: #ffffff;
  --bg-surface: #f8fafc;
  --bg-header: #0e2841;
  --bg-table-head: #156082;
  --bg-table-stripe: #f1f5f9;
  --bg-cat: #e0f2fe;
  --text-primary: #0f172a;
  --text-secondary: #475569;
  --text-on-dark: #f8fafc;
  --accent-primary: #156082;
  --accent-hydraulic: #0091d5;
  --border-subtle: #dbe4ee;
  --color-ring: #0091d5;
  --font-sans: "Segoe UI", "IBM Plex Sans", system-ui, -apple-system, sans-serif;
  --font-mono: "Cascadia Code", "Consolas", ui-monospace, monospace;
  --radius-sm: 4px;
  --radius-md: 6px;
}}

*, *::before, *::after {{
  box-sizing: border-box;
}}

html, body {{
  margin: 0;
  padding: 0;
  overflow-x: clip;
  background-color: var(--bg-surface);
  color: var(--text-primary);
  font-family: var(--font-sans);
  font-size: 14.5px;
  line-height: 1.55;
  accent-color: var(--accent-primary);
}}

::selection {{
  background-color: var(--accent-hydraulic);
  color: var(--text-on-dark);
}}

a {{
  color: var(--accent-primary);
  text-underline-offset: 3px;
}}

a:focus-visible {{
  outline: 2px solid var(--color-ring);
  outline-offset: 2px;
}}

.report-header {{
  background-color: var(--bg-header);
  color: var(--text-on-dark);
  padding: 24px 32px;
  border-bottom: 3px solid var(--accent-hydraulic);
}}

.header-inner {{
  max-width: 1280px;
  margin: 0 auto;
}}

.brand-row {{
  display: flex;
  align-items: center;
  gap: 10px;
}}

.brand-icon {{
  color: var(--accent-hydraulic);
  flex-shrink: 0;
}}

.report-header h1 {{
  margin: 0;
  font-size: 1.48rem;
  font-weight: 700;
  line-height: 1.2;
  overflow-wrap: break-word;
}}

.header-meta {{
  margin: 6px 0 0 0;
  font-size: 0.88rem;
  color: var(--bg-cat);
}}

.layout-shell {{
  max-width: 1280px;
  margin: 0 auto;
  padding: 22px 24px 44px 24px;
  display: grid;
  grid-template-columns: 220px minmax(0, 1fr);
  gap: 24px;
  align-items: start;
}}

.toc-nav {{
  position: sticky;
  top: 20px;
  background-color: var(--bg-canvas);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  padding: 14px;
}}

.toc-title {{
  margin: 0 0 8px 0;
  font-size: 0.9rem;
  font-weight: 700;
  color: var(--accent-primary);
}}

.toc-nav ul {{
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 5px;
}}

.toc-nav a {{
  display: block;
  padding: 5px 8px;
  border-radius: var(--radius-sm);
  text-decoration: none;
  font-size: 0.84rem;
  color: var(--text-secondary);
  transition: opacity 160ms ease;
}}

.toc-nav a:hover {{
  background-color: var(--bg-table-stripe);
  color: var(--text-primary);
}}

.main-content {{
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 20px;
}}

.kpi-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
  gap: 12px;
}}

.kpi-item {{
  background-color: var(--bg-canvas);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  padding: 12px 14px;
  min-width: 0;
}}

.kpi-label {{
  font-size: 0.8rem;
  color: var(--text-secondary);
  margin: 0 0 4px 0;
}}

.kpi-value {{
  font-size: 1.18rem;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  color: var(--text-primary);
  margin: 0;
}}

.section-panel {{
  background-color: var(--bg-canvas);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  padding: 20px 22px;
  min-width: 0;
}}

.section-panel h2 {{
  margin: 0 0 10px 0;
  font-size: 1.16rem;
  color: var(--accent-primary);
  padding-bottom: 6px;
  border-bottom: 1px solid var(--border-subtle);
}}

.prose {{
  max-width: 82ch;
  color: var(--text-primary);
  margin: 0 0 12px 0;
  font-size: 0.92rem;
  text-align: justify;
  hyphens: auto;
}}

.table-wrap {{
  width: 100%;
  overflow-x: auto;
  margin-top: 10px;
}}

table {{
  width: 100%;
  border-collapse: collapse;
  font-size: 0.84rem;
  font-variant-numeric: tabular-nums;
}}

table.compact-table {{
  font-size: 0.81rem;
}}

thead th {{
  background-color: var(--bg-table-head);
  color: var(--text-on-dark);
  font-weight: 600;
  text-align: left;
  padding: 7px 9px;
  white-space: nowrap;
}}

tbody td {{
  padding: 6px 9px;
  border-bottom: 1px solid var(--border-subtle);
}}

tbody tr:nth-child(even) {{
  background-color: var(--bg-table-stripe);
}}

tr.cat-row td {{
  background-color: var(--bg-cat);
  color: var(--accent-primary);
  font-weight: 700;
}}

th.num, td.num {{
  text-align: right;
  font-family: var(--font-mono);
  font-size: 0.81rem;
}}

td.interp {{
  color: var(--text-secondary);
  font-size: 0.82rem;
}}

.fig-block {{
  margin: 14px 0 6px 0;
  padding: 0;
}}

.fig-block img {{
  width: 100%;
  max-width: 720px;
  height: auto;
  display: block;
  margin: 0 auto;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
}}

.fig-block.fig-wide img {{
  max-width: 900px;
}}

.fig-block figcaption {{
  margin-top: 5px;
  text-align: center;
  font-size: 0.81rem;
  color: var(--text-secondary);
}}

.ref-list {{
  margin: 8px 0 0 0;
  padding-left: 20px;
  color: var(--text-secondary);
  font-size: 0.84rem;
  display: flex;
  flex-direction: column;
  gap: 5px;
}}

.empty-note {{
  color: var(--text-secondary);
  font-size: 0.88rem;
}}

.report-footer {{
  margin-top: 8px;
  text-align: center;
  font-size: 0.8rem;
  color: var(--text-secondary);
}}

@media (max-width: 900px) {{
  .layout-shell {{
    grid-template-columns: minmax(0, 1fr);
    padding: 16px 14px;
  }}
  .toc-nav {{
    position: static;
  }}
}}

@media (prefers-reduced-motion: reduce) {{
  *, *::before, *::after {{
    transition-duration: 0.01ms;
    animation-duration: 0.01ms;
  }}
}}

@media print {{
  .toc-nav {{
    display: none;
  }}
  .layout-shell {{
    grid-template-columns: minmax(0, 1fr);
    padding: 0;
  }}
  .section-panel {{
    break-inside: avoid;
  }}
}}
{MATH_CSS}
{MAP_PLATE_CSS}
</style>
</head>
<body>
<header class="report-header">
  <div class="header-inner">
    <div class="brand-row">
      {svg_icon}
      <h1>HydroTorrens — Informe de Análisis Morfométrico de la Cuenca</h1>
    </div>
    <p class="header-meta">Cuenca: <strong>{escape(b_name)}</strong> | Autoría técnica: {escape(author)} | Generado: {now_str}</p>
  </div>
</header>

<div class="layout-shell">
  <nav class="toc-nav" aria-label="Índice del informe morfométrico">
    <p class="toc-title">Contenido</p>
    <ul>
      <li><a href="#resumen">1. Resumen ejecutivo</a></li>
      <li><a href="#forma">2. Forma y función de ancho</a></li>
      <li><a href="#relieve">3. Relieve e hipsometría</a></li>
      <li><a href="#red">4. Red hídrica y área umbral</a></li>
      <li><a href="#tc">5. Tiempos de concentración</a></li>
      <li><a href="#tabla">6. Tabla maestra de parámetros</a></li>
      <li><a href="#referencias">7. Referencias verificadas</a></li>
    </ul>
  </nav>

  <main class="main-content">
    <section id="resumen" class="section-panel" aria-label="Resumen ejecutivo e indicadores principales">
      <h2>1. Resumen ejecutivo</h2>
      <div class="kpi-grid">
        <div class="kpi-item"><p class="kpi-label">Área de la cuenca (<i>A</i>)</p><p class="kpi-value">{_fmt(basic.get('area_km2'), '{:.2f}')} km²</p></div>
        <div class="kpi-item"><p class="kpi-label">Perímetro (<i>P</i>)</p><p class="kpi-value">{_fmt(basic.get('perimeter_km'), '{:.2f}')} km</p></div>
        <div class="kpi-item"><p class="kpi-label">Orden de Strahler</p><p class="kpi-value">{_fmt(basic.get('basin_order'), '{:.0f}')}</p></div>
        <div class="kpi-item"><p class="kpi-label">Pendiente media</p><p class="kpi-value">{_fmt(relief.get('mean_slope_percent'), '{:.1f}')}%</p></div>
        <div class="kpi-item"><p class="kpi-label">Integral hipsométrica (<i>HI</i>)</p><p class="kpi-value">{_fmt(relief.get('hypsometric_integral'), '{:.3f}')}</p></div>
        <div class="kpi-item"><p class="kpi-label">Densidad de drenaje (<i>D</i><sub>d</sub>)</p><p class="kpi-value">{_fmt(net.get('drainage_density_km_km2'), '{:.2f}')} km/km²</p></div>
        <div class="kpi-item"><p class="kpi-label">{tc_kpi_lbl}</p><p class="kpi-value">{_fmt(tc_kpi_val, '{:.1f}')} min</p></div>
        <div class="kpi-item"><p class="kpi-label">Área umbral (<i>A</i><sub>u</sub>)</p><p class="kpi-value">{f"{_fmt_au_ha(sa)} ha" if sa.get('available') else '—'}</p></div>
      </div>
      {map_relief_html}
    </section>

    <section id="forma" class="section-panel">
      <h2>2. Análisis de forma, asimetría y función de ancho</h2>
      <p class="prose">
        Los índices de forma cuantifican la geometría planimétrica de la cuenca y su efecto sobre la concentración
        de la escorrentía: el coeficiente de compacidad de Gravelius (<i>K</i><sub>c</sub>) compara el perímetro de la cuenca con el de
        un círculo de igual área (valores próximos a 1 indican formas circulares y respuestas rápidas); el factor de
        forma de Horton (<span class="math-expr"><i>F</i><sub>f</sub> = <i>A</i>/<i>L</i><sub>b</sub><sup>2</sup></span>) y la relación de elongación de Schumm (<i>R</i><sub>e</sub>) disminuyen a medida que la cuenca se
        alarga y lamina la onda de crecida; el factor de asimetría (<span class="math-expr"><i>A</i><sub>f</sub> = 100 &middot; <i>A</i><sub>d</sub>/<i>A</i><sub>t</sub></span>) mide el equilibrio de área entre
        las márgenes derecha e izquierda respecto al cauce principal; y la función de ancho <i>W</i>(<i>x</i>) describe cómo se
        distribuye el área aportante a lo largo de la distancia al punto de salida.
      </p>
      <p class="prose">{format_math_html(narr['shape'])}</p>
      {_img(fig_width, "Distribución espacial de isodistancias y función de ancho W(x)", "Figura 1. Mapa espacial de isodistancias hidráulicas al punto de cierre (panel A) acoplado a la función de ancho hidrológica W(x) = dA/dx derivada del MDE (panel B)." if (wsm and wsm.get("available")) else "Figura 1. Distribución del ancho equivalente de la cuenca W(x) en función de la distancia al punto de salida.", wide=bool(wsm and wsm.get("available")))}
    </section>

    <section id="relieve" class="section-panel">
      <h2>3. Relieve, pendientes IGAC y ciclo geomorfológico (Curva Hipsométrica)</h2>
      <p class="prose">
        La curva hipsométrica relaciona la elevación relativa (<i>h</i>/<i>H</i>) con la fracción de área acumulada por encima de
        cada cota (<i>a</i>/<i>A</i>). Su área bajo la curva define la integral hipsométrica (<i>HI</i>, Strahler, 1952), que ubica la
        cuenca en fase juvenil (<i>HI</i> &gt; 0.60, erosión activa), madura (0.35–0.60, equilibrio dinámico) o senil/piedemonte
        (<i>HI</i> &lt; 0.35, dominio de sedimentación y tránsito lento). El coeficiente orográfico de Fournier (<span class="math-expr"><i>C</i><sub>o</sub> = <i>Z</i><sub>media</sub><sup>2</sup>/<i>A</i></span>,
        en m²/km²) evalúa el potencial erosivo del relieve (<i>C</i><sub>o</sub> &ge; 6 m²/km² corresponde a relieve acentuado), mientras
        que las clases IGAC agrupan las pendientes del terreno según su susceptibilidad a la escorrentía superficial.
      </p>
      <p class="prose">{format_math_html(narr['relief'])}</p>
      {_img(fig_hyps, "Curva hipsométrica con referencias de Strahler", "Figura 2. Curva hipsométrica de la cuenca frente a las referencias teóricas de Strahler (1952): joven, madura y vieja.")}
      {_img(fig_slope, "Distribución de pendientes IGAC", "Figura 3. Distribución porcentual de área por clases geomorfológicas de pendiente IGAC (%).")}
      {map_slope_html}
      {slope_tbl}
    </section>

    <section id="red" class="section-panel">
      <h2>4. Red hídrica, cauce principal y Curva de Área Umbral (<i>S</i>–<i>A</i>)</h2>
      <p class="prose">
        En el perfil longitudinal del cauce principal se contrastan dos pendientes equivalentes: la pendiente compensada
        por Regresión Lineal (RL, mínimos cuadrados ordinarios sobre distancia y elevación), cuyo coeficiente <i>R</i><sup>2</sup> indica
        qué tan uniforme es el descenso longitudinal, y la pendiente hidráulica equivalente de Taylor y Schwarz (<i>S</i><sub>TS</sub>),
        ponderada por tiempo de tránsito (<span class="math-expr"><i>L</i><sub>i</sub>/&radic;<i>S</i><sub>i</sub></span>) y adoptada para estimar el tiempo de concentración en cauces
        cóncavos o de piedemonte. La curva bi-logarítmica Pendiente–Área Acumulada (<i>S</i>–<i>A</i>) busca la transición física
        entre laderas difusivas y régimen fluvial descendente (ley de Flint, <span class="math-expr"><i>S</i> = <i>k</i><sub>s</sub> &middot; <i>A</i><sup>&minus;&theta;</sup></span>, con concavidad <i>&theta;</i> &gt; 0)
        para estimar el área umbral de inicio de cauces (<i>A</i><sub>u</sub>); cuando la resolución del MDE limita dicho quiebre, la
        curva <i>D</i><sub>d</sub>(<i>A</i><sub>u</sub>) aporta una referencia operativa de densidad de drenaje.
      </p>
      <p class="prose">{format_math_html(narr['network'])}</p>
      {_img(fig_prof, "Perfil longitudinal del cauce principal", "Figura 4. Perfil longitudinal del cauce principal, recta compensada por regresión lineal (RL) y pendiente hidráulica equivalente de Taylor-Schwarz (S_TS).")}
      {_img(fig_sa, "Curva de área umbral S-A y sensibilidad de red Dd", "Figura 5. Relación bi-logarítmica Pendiente–Área Acumulada (S–A, Tarboton et al., 1991; Montgomery & Dietrich, 1992) y curva complementaria de sensibilidad de densidad de drenaje Dd(Au).", wide=True)}
    </section>

    <section id="tc" class="section-panel">
      <h2>5. Análisis comparativo de Tiempos de Concentración (en minutos)</h2>
      <p class="prose">
        El tiempo de concentración (<i>T</i><sub>c</sub>) representa el tiempo requerido para que una gota de lluvia caída en el punto
        hidráulicamente más lejano alcance la salida de la cuenca. Al existir alta dispersión entre formulaciones
        empíricas calibradas en regiones y tamaños distintos, se unifican todos los resultados en minutos, se excluyen
        de la estadística de consenso las ecuaciones fuera de su rango físico de calibración y se reporta la mediana
        en dominio junto con la constante preliminar de almacenamiento lineal de Clark (<i>R</i>).
      </p>
      <p class="prose">{format_math_html(narr['tc'])}</p>
      {_img(fig_tc, "Comparativa de tiempos de concentración en minutos", "Figura 6. Comparativa de tiempos de concentración estimados por métodos empíricos (todos unificados en minutos).")}
      {tc_table_html}
      {urban_section_html}
    </section>

    <section id="tabla" class="section-panel">
      <h2>6. Tabla maestra de parámetros morfométricos</h2>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Parámetro</th><th class="num">Valor</th><th>Unidad</th><th>Interpretación / Referencia</th></tr></thead>
          <tbody>{''.join(tr_html)}</tbody>
        </table>
      </div>
      {cls._render_subbasins_morpho_html(subbasins_summary)}
    </section>

    <section id="referencias" class="section-panel">
      <h2>7. Referencias bibliográficas verificadas</h2>
      <ol class="ref-list">
        <li>Chow, V. T., Maidment, D. R., &amp; Mays, L. W. (1988). <em>Applied Hydrology</em>. McGraw-Hill.</li>
        <li>Clark, C. O. (1945). Storage and the unit hydrograph. <em>Transactions of the ASCE</em>, 110, 1419–1446.</li>
        <li>Faniran, A. (1968). The index of drainage intensity: a provisional new drainage factor. <em>Australian Journal of Science</em>, 31, 326–330.</li>
        <li>Flint, J. J. (1974). Stream gradient as a function of order, magnitude, and discharge. <em>Water Resources Research</em>, 10(5), 969–973.</li>
        <li>Giandotti, M. (1934). Previsione delle piene e delle magre dei corsi d'acqua. <em>Memorie e Studi Idrografici</em>, 8, 107–117.</li>
        <li>Hare, P. W., &amp; Gardner, T. W. (1985). Geomorphic indicators of vertical neotectonism along converging plate margins, Nicoya Peninsula, Costa Rica. <em>Tectonic Geomorphology</em>, 75–104.</li>
        <li>Horton, R. E. (1932, 1945). Drainage-basin characteristics / Erosional development of streams and their drainage basins. <em>Trans. AGU</em>, 13, 350–361; <em>GSA Bulletin</em>, 56(3), 275–370.</li>
        <li>Johnstone, D., &amp; Cross, W. P. (1949). <em>Elements of Applied Hydrology</em>. Ronald Press, New York.</li>
        {urban_refs_html}
        <li>Kirpich, Z. P. (1940). Time of concentration of small agricultural watersheds. <em>Civil Engineering</em>, 10(6), 362.</li>
        <li>Melton, M. A. (1957, 1965). An analysis of the relations among elements of climate, surface properties, and geomorphology / The geomorphic and paleoclimatic significance of alluvial deposits. <em>Journal of Geology</em>, 73(1), 1–38.</li>
        <li>Miller, V. C. (1953). A quantitative geomorphic study of drainage basin characteristics in the Clinch Mountain area. <em>Columbia University Tech. Report</em>, 3.</li>
        <li>Montgomery, D. R., &amp; Dietrich, W. E. (1988, 1992). Where do channels begin? / Channel initiation and the problem of landscape scale. <em>Nature</em>, 336, 232–234; <em>Science</em>, 255, 826–830.</li>
        <li>Schumm, S. A. (1956, 1963). Evolution of drainage systems and slopes in badlands / Sinuosity of alluvial rivers. <em>GSA Bulletin</em>, 67, 597–646; 74, 1089–1100.</li>
        <li>Smith, K. G. (1950). Standards for grading texture of erosional topography. <em>American Journal of Science</em>, 248(9), 655–668.</li>
        <li>Strahler, A. N. (1952, 1958, 1964). Hypsometric (area-altitude) analysis of erosional topography / Quantitative geomorphology of drainage basins. <em>GSA Bulletin</em>, 63(11), 1117–1142; <em>Handbook of Applied Hydrology</em>.</li>
        <li>Tarboton, D. G., Bras, R. L., &amp; Rodriguez-Iturbe, I. (1991). On the extraction of channel networks from digital elevation data. <em>Hydrological Processes</em>, 5(1), 81–100.</li>
        <li>Taylor, A. B., &amp; Schwarz, H. E. (1952). Unit-hydrograph lag and peak flow related to basin characteristics. <em>Trans. AGU</em>, 33(2), 235–246.</li>
        <li>Témez, J. R. (1978). <em>Cálculo hidrometeorológico de caudales máximos en pequeñas cuencas naturales</em>. MOPU, España (Instrucción 5.2-IC).</li>
        <li>USDA-NRCS (2010). <em>National Engineering Handbook, Part 630: Hydrology</em>, Chapter 15 (Time of Concentration).</li>
        <li>Vélez, J. J., &amp; Botero, B. A. (2011). Estimación del tiempo de concentración y tiempo de rezago en la cuenca experimental urbana de la quebrada San Luis, Manizales. <em>DYNA</em>, 78(165), 58–71.</li>
        <li>Villela, S. M., &amp; Mattos, A. (1992). <em>Hidrologia Aplicada</em>. McGraw-Hill.</li>
      </ol>
    </section>

    <footer class="report-footer">
      Generado automáticamente por HydroTorrens v3.0 para QGIS 4.x (Qt6) — Uso técnico y académico.
    </footer>
  </main>
</div>
{lightbox_html}
</body>
</html>
""")

    @staticmethod
    def _render_subbasins_morpho_html(subbasins_summary: Optional[list[dict]]) -> str:
        if not subbasins_summary:
            return ""
        slp_vals = [float(sb.get("mean_slope_pct", 0.0) or 0.0) for sb in subbasins_summary]
        tc_vals = [float(sb.get("tc_min", 0.0) or 0.0) for sb in subbasins_summary]
        rows = []
        for sb in subbasins_summary:
            hu_lbl = str(sb.get("uh_suggested_label") or f"SCS (PRF={sb.get('uh_prf', 484)})")
            rows.append(
                "<tr>"
                f"<td><strong>{escape(str(sb.get('id', '')))}</strong></td>"
                f"<td>{escape(str(sb.get('outlet_node', '')))}</td>"
                f'<td class="num">{float(sb.get("area_km2", 0.0)):.4f}</td>'
                f'<td class="num">{float(sb.get("area_pct", 0.0)):.1f}%</td>'
                f'<td class="num">{float(sb.get("mean_slope_pct", 0.0)):.1f}%</td>'
                f'<td class="num">{float(sb.get("lc_km", 0.0)):.3f}</td>'
                f'<td class="num">{float(sb.get("z_min_m", 0.0)):.0f}–{float(sb.get("z_max_m", 0.0)):.0f}</td>'
                f'<td class="num">{float(sb.get("delta_h_m", 0.0)):.0f}</td>'
                f'<td class="num">{float(sb.get("tc_min", 0.0)):.2f}</td>'
                f"<td>{escape(hu_lbl)}</td>"
                "</tr>"
            )
        return (
            "<h3>Desglose morfométrico y recomendación de HU por subcuenca (Modo Semi-distribuido)</h3>"
            f'<p class="prose">La discretización en <strong>{len(subbasins_summary)} subcuencas</strong> captura la '
            f"variabilidad topográfica interna del relieve (pendiente media local entre <strong>{min(slp_vals):.1f} %</strong> "
            f"y <strong>{max(slp_vals):.1f} %</strong>; tiempos de concentración locales entre "
            f"<strong>{min(tc_vals):.1f} min</strong> y <strong>{max(tc_vals):.1f} min</strong>). "
            "A partir de la pendiente media, la compacidad y el factor de forma de cada unidad, el motor sugiere "
            "automáticamente un Hidrograma Unitario adaptativo (PRF 600 en cabeceras empinadas, PRF 484 en relieve "
            "intermedio y PRF 284 o Clark en zonas bajas/alargadas) para el Paso 6.</p>"
            '<div class="table-wrap"><table class="compact-table"><thead><tr>'
            "<th>Subcuenca</th><th>Nodo</th><th class=\"num\">Área (km²)</th><th class=\"num\">%</th>"
            "<th class=\"num\">Pend. <i>S</i> (%)</th><th class=\"num\"><i>L</i><sub>c</sub> (km)</th>"
            "<th class=\"num\">Cotas (m)</th><th class=\"num\">&Delta;<i>H</i> (m)</th>"
            "<th class=\"num\"><i>T</i><sub>c</sub> (min)</th><th>HU sugerido</th>"
            "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>"
        )

    @classmethod
    def write_report(
        cls,
        output_html_path: str | Path,
        results: dict,
        *,
        basin_name: Optional[str] = None,
        map_figures: Optional[dict] = None,
        subbasins_summary: Optional[list[dict]] = None,
    ) -> str:
        out = Path(output_html_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        html = cls.render_html(
            results,
            basin_name=basin_name,
            map_figures=map_figures,
            subbasins_summary=subbasins_summary,
        )
        out.write_text(html, encoding="utf-8")
        return out.as_posix()
