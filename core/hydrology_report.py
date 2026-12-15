# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Generador de Reporte Hidrológico HTML Autocontenido: HydroTorrens
 Archivo: core/hydrology_report.py

 Genera un reporte técnico-científico autocontenido en HTML5 (gráficos PNG a
 220 DPI embebidos en base64, paleta Okabe-Ito accesible para daltonismo,
 tokens CSS exclusivos en :root, numerales tabulares, navegación lateral
 sticky, sin dependencias externas ni scripts remotos).

 Incluye:
   - Resumen ejecutivo (KPIs) y red de estaciones IDEAM / Thiessen.
   - Control de calidad QA/QC (IDEAM / OMM-168 / MGBT / Pettitt / Doble Masa)
     con diagrama de Gantt de años realmente válidos.
   - Análisis de frecuencias de cuenca e Isoyetas por periodo de retorno Tr.
   - Ficha técnica individual por estación: metadatos, estadísticos y
     L-momentos, gráficos compactos previos a la tabla AMS 24 h, tabla AMS
     multi-columna y ranking comparativo de las 11 distribuciones evaluadas.
   - Curvas IDF duales (Campos 1978 + Bell 1969 sub-horario e INVIAS R1–R4).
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
from matplotlib.patches import Rectangle
import numpy as np

from .frequency_analysis import RETURN_PERIODS, l_moment_ratio_curves
from .i18n import localize_matplotlib_figure, localize_report_html
from .report_math import (
    MAP_LIGHTBOX_HTML,
    MAP_PLATE_CSS,
    MATH_CSS,
    format_math_html,
    render_map_plate_html,
)
from .station_catalog import NOMBRE_REGION_INVIAS, PARAMETROS_REGIONALES_INVIAS


# Paleta científica colorblind-safe (Okabe-Ito + identidad hidráulica)
_OKABE_ITO: tuple[str, ...] = (
    "#0072b2",  # azul
    "#009e73",  # verde azulado
    "#e69f00",  # ámbar
    "#d55e00",  # bermellón
    "#cc79a7",  # magenta
    "#56b4e9",  # celeste
)

_STATE_PLOT_COLORS: dict[str, str] = {
    "Activa": "#009e73",
    "En Mantenimiento": "#e69f00",
    "Suspendida": "#64748b",
}

_QC_PLOT_COLORS: dict[str, str] = {
    "APROBADO": "#009e73",
    "REVISION": "#e69f00",
    "RECHAZADO": "#d55e00",
}


def _fig_to_b64(fig: Figure, dpi: int = 300) -> str:
    localize_matplotlib_figure(fig)
    FigureCanvasAgg(fig)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight", facecolor="#ffffff")
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("ascii")


def _plot_thiessen_weights_b64(stations: list[dict]) -> Optional[str]:
    active = [s for s in stations if float(s.get("thiessen_weight_pct", 0.0)) > 0.0]
    if not active:
        return None
    ordered = sorted(active, key=lambda s: float(s.get("thiessen_weight_pct", 0.0)))
    labels = [f"{s.get('code', '')} ({s.get('region_idf') or '—'})" for s in ordered]
    values = [float(s.get("thiessen_weight_pct", 0.0)) for s in ordered]
    colors = [_STATE_PLOT_COLORS.get(str(s.get("state", "")), "#0072b2") for s in ordered]

    fig = Figure(figsize=(6.6, max(2.2, 0.34 * len(ordered) + 0.9)), tight_layout=True)
    ax = fig.add_subplot(111)
    bars = ax.barh(labels, values, color=colors, edgecolor="#1e293b", linewidth=0.45)
    max_v = max(values) if values else 1.0
    for bar, val in zip(bars, values):
        ax.text(
            bar.get_width() + max_v * 0.015,
            bar.get_y() + bar.get_height() / 2.0,
            f"{val:.2f}%",
            va="center",
            fontsize=8.0,
            color="#0f172a",
        )
    ax.set_xlabel("Peso areal de Polígonos de Thiessen (%)", fontsize=8.5)
    ax.set_title("Contribución espacial por estación IDEAM de influencia", fontsize=9.5)
    ax.tick_params(labelsize=8.0)
    ax.set_xlim(0.0, max_v * 1.18)
    ax.grid(axis="x", linestyle="--", alpha=0.35)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


def _plot_gantt_b64(qc_payload: Optional[dict]) -> Optional[str]:
    if not qc_payload or not qc_payload.get("summary_by_station"):
        return None
    summary_map = qc_payload["summary_by_station"]
    temporal = qc_payload.get("temporal_consistency") or {}
    codes = sorted(summary_map.keys())
    if not codes:
        return None

    fig = Figure(figsize=(6.6, max(2.3, 0.36 * len(codes) + 1.0)), tight_layout=True)
    ax = fig.add_subplot(111)
    y_labels: list[str] = []
    any_rej = False
    for idx, code in enumerate(codes):
        info = summary_map[code]
        s_yr = info.get("start_year")
        e_yr = info.get("end_year")
        st_flag = str(info.get("status", ""))
        is_rej = (st_flag == "RECHAZADO")
        if is_rej:
            any_rej = True
        y_labels.append(f"{code} [DESC.]" if is_rej else str(code))
        valid_yrs = sorted(int(y) for y in (info.get("valid_years") or []))
        if s_yr and e_yr:
            ax.barh(idx, (e_yr - s_yr + 1), left=s_yr, height=0.42, color="#e2e8f0", alpha=0.9)
            color = _QC_PLOT_COLORS.get(st_flag, "#0072b2")
            if valid_yrs:
                segs: list[tuple[int, int]] = []
                seg_start = valid_yrs[0]
                seg_prev = valid_yrs[0]
                for yr in valid_yrs[1:]:
                    if yr == seg_prev + 1:
                        seg_prev = yr
                    else:
                        segs.append((seg_start, seg_prev - seg_start + 1))
                        seg_start = yr
                        seg_prev = yr
                segs.append((seg_start, seg_prev - seg_start + 1))
                ax.broken_barh(
                    segs,
                    (idx - 0.26, 0.52),
                    facecolors=color,
                    alpha=0.45 if is_rej else 0.88,
                    hatch="///" if is_rej else None,
                    edgecolors="#991b1b" if is_rej else "none",
                )

    c_start = temporal.get("common_start_year")
    c_end = temporal.get("common_end_year")
    c_years = sorted(int(y) for y in (temporal.get("common_years") or []))
    c_cnt = int(temporal.get("common_years_count") or len(c_years))
    if c_start and c_end:
        span_yrs = int(c_end) - int(c_start) + 1
        gaps_n = max(0, span_yrs - c_cnt)
        scope_lbl = "activas" if any_rej else "comunes"
        lbl_win = (
            f"Años {scope_lbl} {c_start}–{c_end} ({c_cnt} efectivos, {gaps_n} con vacíos)"
            if gaps_n > 0
            else f"Ventana concurrente {scope_lbl} {c_start}–{c_end} ({c_cnt} años continuos)"
        )
        if c_years:
            # Sombrear únicamente los años realmente concurrentes en las estaciones activas
            c_segs: list[tuple[int, int]] = []
            cs0 = cp0 = c_years[0]
            for yr in c_years[1:]:
                if yr == cp0 + 1:
                    cp0 = yr
                else:
                    c_segs.append((cs0, cp0 + 1))
                    cs0 = cp0 = yr
            c_segs.append((cs0, cp0 + 1))
            for seg_i, (xs, xe) in enumerate(c_segs):
                ax.axvspan(xs, xe, color="#009e73", alpha=0.14, label=lbl_win if seg_i == 0 else None)
        else:
            ax.axvspan(c_start, c_end + 1, color="#009e73", alpha=0.14, label=lbl_win)
        ax.legend(loc="best", fontsize=7.4)

    ax.set_yticks(range(len(codes)))
    ax.set_yticklabels(y_labels, fontsize=7.9)
    ax.set_xlabel(
        "Año hidrológico (gris = incompleto; rayado rojo = descartada por QC IDEAM)"
        if any_rej
        else "Año hidrológico (gris = años incompletos/excluidos)",
        fontsize=8.0,
    )
    ax.set_title("Disponibilidad temporal de años válidos y ventana concurrente post-QC", fontsize=9.2)
    ax.tick_params(labelsize=8.0)
    ax.grid(axis="x", linestyle="--", alpha=0.35)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


def _plot_frequency_curve_b64(
    afh: Optional[dict],
    title_ref: str,
    *,
    figsize: tuple[float, float] = (6.6, 3.0),
) -> Optional[str]:
    if not afh or not afh.get("best_summary"):
        return None
    emp = afh["empirical"]
    bs = afh["best_summary"]
    trs_num = [float(t) for t in RETURN_PERIODS]
    qs = [float(bs["quantiles"][str(t)]) for t in RETURN_PERIODS]

    fig = Figure(figsize=figsize, tight_layout=True)
    ax = fig.add_subplot(111)
    ax.plot(trs_num, qs, "-", color="#0072b2", linewidth=1.8, label=f"Ganadora: {bs['distribution']}")
    ax.scatter(
        emp["return_periods"],
        emp["values_mm"],
        color="#0f172a",
        s=18,
        zorder=4,
        label="AMS 24 h (Weibull)",
    )
    ci_l = afh.get("ci_95_low") or {}
    ci_h = afh.get("ci_95_high") or {}
    ci_clipped = False
    if all(str(t) in ci_l and str(t) in ci_h for t in RETURN_PERIODS):
        low = [float(ci_l[str(t)]) for t in RETURN_PERIODS]
        high = [float(ci_h[str(t)]) for t in RETURN_PERIODS]
        q_max = max(qs) if qs else 1.0
        y_cap = max(q_max * 2.1, max(emp["values_mm"]) * 1.45 if emp.get("values_mm") else q_max * 2.1)
        if max(high) > y_cap * 1.05:
            ci_clipped = True
            high_plot = [min(v, y_cap) for v in high]
        else:
            high_plot = high
        ci_lbl = "IC 95% (sup. acotado en escala)" if ci_clipped else "IC 95%"
        ax.fill_between(trs_num, low, high_plot, color="#56b4e9", alpha=0.22, label=ci_lbl)
        if ci_clipped:
            y_min = min(min(low), min(emp["values_mm"]) if emp.get("values_mm") else min(low))
            ax.set_ylim(max(0.0, y_min * 0.85), y_cap * 1.04)

    ax.set_xscale("log")
    ax.set_xlabel("Periodo de retorno Tr (años)", fontsize=8.2)
    ax.set_ylabel("P24h máx. (mm)", fontsize=8.2)
    adr_s = f", AD_sup={bs['AD_right']:.3f}" if bs.get("AD_right") is not None else ""
    full_title = f"{title_ref} · Mejor ajuste: {bs['distribution']} (KS={bs['KS_stat']:.3f}, AD={bs['AD_stat']:.3f}{adr_s})"
    ax.set_title(full_title, fontsize=8.6)
    ax.tick_params(labelsize=7.8)
    ax.grid(True, which="both", linestyle="--", alpha=0.32)
    ax.legend(loc="lower right", fontsize=7.4)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


def _nearest_lmom_curve(tau3: float, tau4: float) -> tuple[str, float, float]:
    """Evalúa las curvas teóricas (Hosking & Wallis, 1997) en tau3 y retorna (nombre, tau4_teorico, |delta|)."""
    t3 = float(tau3)
    theo = {
        "GEV": (
            0.10701 + 0.11090 * t3 + 0.84838 * (t3 ** 2) - 0.06669 * (t3 ** 3)
            + 0.00567 * (t3 ** 4) - 0.04208 * (t3 ** 5) + 0.03763 * (t3 ** 6)
        ),
        "Log-Normal 3P": (
            0.12282 + 0.77518 * (t3 ** 2) + 0.12279 * (t3 ** 4)
            - 0.13638 * (t3 ** 6) + 0.11368 * (t3 ** 8)
        ),
        "Pearson III": (
            0.12240 + 0.30115 * (t3 ** 2) + 0.95812 * (t3 ** 4)
            - 0.57488 * (t3 ** 6) + 0.19383 * (t3 ** 8)
        ),
        "Pareto Generalizada": t3 * (1.0 + 5.0 * t3) / (5.0 + t3) if (5.0 + t3) != 0 else 0.0,
    }
    best_name, best_y, best_d = "GEV", theo["GEV"], abs(float(tau4) - theo["GEV"])
    for nm, ty in theo.items():
        d = abs(float(tau4) - ty)
        if d < best_d:
            best_name, best_y, best_d = nm, ty, d
    return best_name, float(best_y), float(best_d)


def _plot_lmoments_diagram_b64(station_afh_map: dict, areal_afh: Optional[dict] = None) -> Optional[str]:
    """Diagrama de Razones de L-Momentos (τ3 vs τ4, Hosking & Wallis 1997)."""
    pts: list[tuple[str, float, float]] = []
    for code, afh in sorted((station_afh_map or {}).items()):
        lm = afh.get("l_moments") or {}
        if lm.get("tau3") is not None and lm.get("tau4") is not None:
            pts.append((code, float(lm["tau3"]), float(lm["tau4"])))
    if areal_afh:
        lm_a = areal_afh.get("l_moments") or {}
        if lm_a.get("tau3") is not None and lm_a.get("tau4") is not None:
            pts.append(("Cuenca (Areal)", float(lm_a["tau3"]), float(lm_a["tau4"])))
    if not pts:
        return None

    xs_pts = [p[1] for p in pts]
    ys_pts = [p[2] for p in pts]
    x_lo = min(-0.10, min(xs_pts) - 0.08)
    x_hi = max(0.65, max(xs_pts) + 0.10)
    y_lo = min(-0.05, min(ys_pts) - 0.08)
    y_hi = max(0.45, max(ys_pts) + 0.08)

    curves = l_moment_ratio_curves(t3_min=max(-0.50, x_lo), t3_max=min(0.85, x_hi))
    t3_ax = curves["tau3"]
    fig = Figure(figsize=(6.8, 3.5), tight_layout=True)
    ax = fig.add_subplot(111)

    styles = [
        ("GEV", "#0072b2", "-"),
        ("Log-Normal 3P", "#009e73", "--"),
        ("Pearson III", "#e69f00", "-."),
        ("Pareto Generalizada", "#cc79a7", ":"),
    ]
    for name, col, ls in styles:
        ax.plot(t3_ax, curves[name], linestyle=ls, color=col, linewidth=1.5, label=name)
    for pname, (px, py) in curves["points"].items():
        ax.scatter([px], [py], marker="D", s=36, color="#334155", zorder=5)
        ax.annotate(pname, (px, py), xytext=(5, -10), textcoords="offset points", fontsize=7.3, color="#334155")

    for lbl, x_v, y_v in pts:
        near_name, near_y, near_d = _nearest_lmom_curve(x_v, y_v)
        ax.plot([x_v, x_v], [y_v, near_y], linestyle=":", color="#d55e00", linewidth=1.1, alpha=0.85, zorder=4)
        ax.scatter([x_v], [near_y], s=18, color="#ffffff", edgecolor="#d55e00", linewidth=1.1, zorder=5)
        ax.scatter([x_v], [y_v], s=48, color="#d55e00", edgecolor="#0f172a", zorder=6)
        ax.annotate(
            f"{lbl} (cerca de {near_name}, |Δτ4|={near_d:.3f})",
            (x_v, y_v),
            xytext=(6, 4),
            textcoords="offset points",
            fontsize=7.3,
            color="#0f172a",
        )

    ax.set_xlabel("L-Asimetría muestral (τ3)", fontsize=8.4)
    ax.set_ylabel("L-Curtosis muestral (τ4)", fontsize=8.4)
    ax.set_title("Diagrama de Razones de L-Momentos (Hosking & Wallis, 1997)", fontsize=9.2)
    ax.set_xlim(x_lo, x_hi)
    ax.set_ylim(y_lo, y_hi)
    ax.tick_params(labelsize=7.9)
    ax.grid(True, linestyle="--", alpha=0.32)
    ax.legend(loc="upper left", fontsize=7.4)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


def _plot_station_heatmap_b64(code: str, hm_data: Optional[dict]) -> Optional[str]:
    """Mapa de calor Año × Mes de máximos mensuales en 24 h marcando celdas faltantes imputadas."""
    if not hm_data or not hm_data.get("years") or not hm_data.get("values"):
        return None
    yrs = list(hm_data["years"])
    mat = np.array(
        [[np.nan if v is None else float(v) for v in row] for row in hm_data["values"]],
        dtype=float,
    )
    mask = np.array(hm_data.get("imputed_mask") or np.zeros_like(mat, dtype=bool), dtype=bool)
    if mat.size == 0:
        return None

    fig = Figure(figsize=(5.8, max(2.4, min(4.2, 0.14 * len(yrs) + 1.1))), tight_layout=True)
    ax = fig.add_subplot(111)
    im = ax.imshow(mat, aspect="auto", cmap="Blues", interpolation="nearest")
    n_r, n_c = mask.shape
    for r in range(n_r):
        for c in range(n_c):
            if mask[r, c]:
                ax.add_patch(Rectangle((c - 0.5, r - 0.5), 1, 1, fill=False, edgecolor="#d55e00", linewidth=1.25))
    from .i18n import is_english
    ax.set_xticks(range(12))
    month_lbls = (
        ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        if is_english()
        else ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
    )
    ax.set_xticklabels(month_lbls, fontsize=7.2)
    step = max(1, len(yrs) // 10)
    ax.set_yticks(range(0, len(yrs), step))
    ax.set_yticklabels([str(yrs[i]) for i in range(0, len(yrs), step)], fontsize=7.2)
    ax.set_title(f"Matriz mensual de máximos 24 h — {code} (recuadro naranja = imputado)", fontsize=8.4)
    cbar = fig.colorbar(im, ax=ax, fraction=0.04, pad=0.03)
    cbar.set_label("mm", fontsize=7.4)
    cbar.ax.tick_params(labelsize=7.0)
    return _fig_to_b64(fig)


def _plot_station_ams_b64(code: str, ams_rows: list[dict]) -> Optional[str]:
    if not ams_rows:
        return None
    yrs = [int(r["year"]) for r in ams_rows]
    vals = [float(r["value_mm"]) for r in ams_rows]
    mean_v = sum(vals) / len(vals)
    max_v = max(vals)
    max_yr = yrs[vals.index(max_v)]

    fig = Figure(figsize=(5.2, 2.45), tight_layout=True)
    ax = fig.add_subplot(111)
    bar_colors = ["#d55e00" if v == max_v else "#0072b2" for v in vals]
    ax.bar(yrs, vals, color=bar_colors, width=0.72, alpha=0.88, edgecolor="#0f172a", linewidth=0.3)
    ax.axhline(mean_v, color="#009e73", linestyle="--", linewidth=1.2, label=f"Media = {mean_v:.1f} mm")
    ax.annotate(
        f"Máx {max_v:.1f} ({max_yr})",
        xy=(max_yr, max_v),
        xytext=(0, 4),
        textcoords="offset points",
        ha="center",
        fontsize=7.2,
        color="#d55e00",
    )
    ax.set_xlabel("Año", fontsize=8.0)
    ax.set_ylabel("P24h máx. (mm)", fontsize=8.0)
    ax.set_title(f"Serie anual AMS 24 h — Estación {code}", fontsize=8.8)
    ax.set_ylim(0.0, max_v * 1.18)
    ax.tick_params(labelsize=7.5)
    ax.grid(axis="y", linestyle="--", alpha=0.32)
    ax.legend(loc="upper left", fontsize=7.3)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


def _plot_idf_curves_b64(
    idf_obj: Optional[dict],
    title: str,
    *,
    show_bell_transition: bool = True,
) -> Optional[str]:
    if not idf_obj or not idf_obj.get("intensities_mm_h"):
        return None
    durs = idf_obj["durations_min"]
    imat = idf_obj["intensities_mm_h"]
    plot_trs = [2, 5, 10, 25, 50, 100]

    fig = Figure(figsize=(6.8, 3.3), tight_layout=True)
    ax = fig.add_subplot(111)
    markers = ("o", "s", "^", "D", "v", "P")
    for tr, col, mk in zip(plot_trs, _OKABE_ITO, markers):
        tr_s = str(tr)
        if tr_s in imat.get(str(durs[0]), {}):
            ys = [float(imat[str(d)][tr_s]) for d in durs]
            ax.plot(durs, ys, marker=mk, markersize=3.5, linewidth=1.6, color=col, label=f"Tr = {tr} años")

    if show_bell_transition:
        ax.axvline(60.0, color="#64748b", linestyle=":", linewidth=1.1, label="Transición Bell / Campos (60 min)")
    ax.set_xscale("log")
    ax.set_xlabel("Duración de tormenta t (min)", fontsize=8.4)
    ax.set_ylabel("Intensidad i (mm/h)", fontsize=8.4)
    ax.set_title(title, fontsize=9.2)
    ax.tick_params(labelsize=7.9)
    ax.grid(True, which="both", linestyle="--", alpha=0.35)
    ax.legend(loc="upper right", ncol=2, fontsize=7.5)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


def _status_badge_html(status: str) -> str:
    s = str(status or "").upper()
    if s in ("APROBADO", "ACTIVA", "OPTIMO", "ESTACION_UNICA"):
        cls = "badge badge-ok"
    elif s in ("REVISION", "EN MANTENIMIENTO", "ACEPTABLE"):
        cls = "badge badge-warn"
    else:
        cls = "badge badge-err"
    return f'<span class="{cls}">{escape(str(status))}</span>'


def _fmt_opt(val, spec: str = "{:.3f}") -> str:
    if val is None:
        return "—"
    try:
        f = float(val)
        if not math.isfinite(f):
            return "—"
        return spec.format(f)
    except (TypeError, ValueError):
        return escape(str(val))


def _build_compact_ams_table_html(ams_rows: list[dict], mgbt_years: list[int]) -> str:
    """Tabla AMS 24 h compacta en 4 pares (Año | P24h mm) por fila."""
    if not ams_rows:
        return "<p class=\"empty-note\">Serie AMS 24 h detallada no disponible en caché para esta estación.</p>"
    vals = [float(r["value_mm"]) for r in ams_rows]
    max_v = max(vals) if vals else None
    n_cols_pairs = 4
    n_rows = int(math.ceil(len(ams_rows) / n_cols_pairs))

    header_cells = "".join("<th class=\"num\">Año</th><th class=\"num\">P24h (mm)</th>" for _ in range(n_cols_pairs))
    body_rows = []
    for r_idx in range(n_rows):
        cells = []
        for c_idx in range(n_cols_pairs):
            flat_idx = r_idx + c_idx * n_rows
            if flat_idx < len(ams_rows):
                item = ams_rows[flat_idx]
                yr = int(item["year"])
                val = float(item["value_mm"])
                cls = "num cell-peak" if (max_v is not None and val == max_v) else "num"
                cells.append(f'<td class="num">{yr}</td><td class="{cls}">{val:.2f}</td>')
            else:
                cells.append("<td class=\"num\"></td><td class=\"num\"></td>")
        body_rows.append("<tr>" + "".join(cells) + "</tr>")

    mgbt_note = (
        f"<p class=\"station-note\">Años excluidos por MGBT (outliers bajos): {', '.join(map(str, mgbt_years))}.</p>"
        if mgbt_years
        else ""
    )
    return (
        f"<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>{header_cells}</tr></thead>"
        f"<tbody>{''.join(body_rows)}</tbody></table></div>{mgbt_note}"
    )


def _build_station_distributions_table_html(afh: Optional[dict]) -> str:
    if not afh or not afh.get("all_distributions"):
        return "<p class=\"empty-note\">No se ejecutó ajuste de distribuciones para esta estación.</p>"
    rows_html = []
    any_bounded = False
    for rank, row in enumerate(afh["all_distributions"], start=1):
        qs = row.get("quantiles") or {}
        row_cls = ' class="row-highlight"' if rank == 1 else ""
        is_bnd = bool(row.get("upper_tail_bounded_warning"))
        if is_bnd:
            any_bounded = True
        dist_nm = str(row.get("distribution", "")) + (" †" if is_bnd else "")
        rows_html.append(
            f"<tr{row_cls}>"
            f"<td class=\"num\">{rank}</td>"
            f"<td>{escape(dist_nm)}</td>"
            f"<td class=\"num\">{_fmt_opt(row.get('AD_right'), '{:.4f}')}</td>"
            f"<td class=\"num\">{_fmt_opt(row.get('AD_stat'), '{:.4f}')}</td>"
            f"<td class=\"num\">{_fmt_opt(row.get('KS_stat'), '{:.4f}')}</td>"
            f"<td class=\"num\">{_fmt_opt(row.get('KS_p'), '{:.3f}')}</td>"
            f"<td class=\"num\">{_fmt_opt(row.get('Chi2_stat'), '{:.2f}')}</td>"
            f"<td class=\"num\">{_fmt_opt(row.get('AIC'), '{:.1f}')}</td>"
            f"<td class=\"num\">{_fmt_opt(qs.get('10'), '{:.2f}')}</td>"
            f"<td class=\"num\">{_fmt_opt(qs.get('50'), '{:.2f}')}</td>"
            f"<td class=\"num\">{_fmt_opt(qs.get('100'), '{:.2f}')}</td>"
            "</tr>"
        )
    bnd_note = (
        "<p class=\"station-note\">† Penalizada en series cortas (<i>n</i> &lt; 30 años) por presentar cola superior "
        "acotada artificial (<span class=\"math-expr\"><i>Q</i><sub>500</sub>/<i>Q</i><sub>10</sub> &lt; 1.12</span> o GEV "
        "<i>&xi;</i> &lt; &minus;0.15), lo cual tiende a subestimar eventos extremos "
        "(Papalexiou &amp; Koutsoyiannis, 2013; Martins &amp; Stedinger, 2000).</p>"
        if any_bounded
        else ""
    )
    return (
        "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
        "<th class=\"num\">#</th><th>Distribución (11 evaluadas)</th>"
        "<th class=\"num\"><i>A</i><sub>R</sub><sup>2</sup> (sup.)</th><th class=\"num\">AD</th>"
        "<th class=\"num\">KS</th><th class=\"num\"><i>p</i>-KS</th>"
        "<th class=\"num\">&chi;<sup>2</sup></th><th class=\"num\">AIC</th>"
        "<th class=\"num\"><i>T</i><sub>r</sub>=10</th><th class=\"num\"><i>T</i><sub>r</sub>=50</th><th class=\"num\"><i>T</i><sub>r</sub>=100</th>"
        f"</tr></thead><tbody>{''.join(rows_html)}</tbody></table></div>{bnd_note}"
    )


def _plot_isohyets_range_b64(iso_by_tr: dict, bq: dict, fra: float) -> Optional[str]:
    """Gráfico compacto (300 DPI) del rango espacial de isoyetas (mín–media–máx) vs P24h de diseño."""
    if not iso_by_tr:
        return None
    trs_sorted = sorted(int(k) for k in iso_by_tr.keys())
    if len(trs_sorted) < 2:
        return None
    mins = [float(iso_by_tr[str(t)].get("zonal_min_mm", 0.0)) for t in trs_sorted]
    means = [float(iso_by_tr[str(t)].get("zonal_mean_mm", 0.0)) for t in trs_sorted]
    maxs = [float(iso_by_tr[str(t)].get("zonal_max_mm", 0.0)) for t in trs_sorted]
    design = [float(bq.get(str(t), means[i] * fra)) for i, t in enumerate(trs_sorted)]

    fig = Figure(figsize=(6.4, 2.75), tight_layout=True)
    ax = fig.add_subplot(111)
    ax.fill_between(trs_sorted, mins, maxs, color="#56b4e9", alpha=0.22, label="Rango espacial en cuenca (mín–máx)")
    ax.plot(trs_sorted, means, "o--", color="#0072b2", linewidth=1.5, markersize=3.5, label="Media zonal isoyetas (sin FRA)")
    ax.plot(trs_sorted, design, "s-", color="#d55e00", linewidth=1.8, markersize=3.8, label=f"P24h diseño areal (× FRA={fra:.3f})")
    ax.set_xscale("log")
    ax.set_xlabel("Periodo de retorno Tr (años)", fontsize=8.0)
    ax.set_ylabel("P24h (mm)", fontsize=8.0)
    ax.set_title("Variabilidad espacial de superficies de Isoyetas por Tr", fontsize=8.9)
    ax.tick_params(labelsize=7.6)
    ax.grid(True, which="both", linestyle="--", alpha=0.30)
    ax.legend(loc="upper left", fontsize=6.8)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


class HydrologyReportBuilder:
    """Construye el reporte técnico-científico HTML autocontenido de HydroTorrens."""

    @staticmethod
    def render_html(
        *,
        basin_name: str,
        stations_payload: Optional[dict] = None,
        qc_payload: Optional[dict] = None,
        freq_payload: Optional[dict] = None,
        ams_by_station: Optional[dict[str, list[dict]]] = None,
        author: str = "Ing. Edison Osvaldo Olaya Cortés",
        map_figures: Optional[dict] = None,
        subbasins_summary: Optional[list[dict]] = None,
    ) -> str:
        """Retorna el documento HTML5 completo, validado y autocontenido."""
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        maps = map_figures or {}
        map_stations_html = render_map_plate_html(maps.get("stations_thiessen"))
        map_isohyets_html = render_map_plate_html(maps.get("isohyets"))
        lightbox_html = MAP_LIGHTBOX_HTML if (map_stations_html or map_isohyets_html) else ""
        raw_stations = (stations_payload or {}).get("stations") or []
        qc_map = (qc_payload or {}).get("summary_by_station") or {}
        station_afh_map = (freq_payload or {}).get("station_afh") or {}
        # Filtrar estaciones excluidas manualmente por el usuario (sin serie/no incluidas):
        # desaparecen de Tabla 1, conteos y Mapa 3A, preservando trazabilidad en nota al pie.
        user_excl_map: dict[str, str] = {}
        for item in ((stations_payload or {}).get("user_excluded_stations") or []):
            if isinstance(item, dict) and item.get("code"):
                user_excl_map[str(item["code"]).strip()] = str(item.get("name") or "").strip()
            elif isinstance(item, str) and item.strip():
                user_excl_map[item.strip()] = ""
        stations = []
        for s in raw_stations:
            s_code = str(s.get("code", "")).strip()
            if s.get("included", True) or s_code in qc_map or s_code in station_afh_map:
                stations.append(s)
            elif s_code:
                user_excl_map.setdefault(s_code, str(s.get("name") or "").strip())
        st_by_code = {str(s.get("code", "")): s for s in stations}
        basin_info = (stations_payload or {}).get("basin") or {}
        area_km2 = float(basin_info.get("area_km2") or (freq_payload or {}).get("area_km2") or 0.0)
        temporal = (qc_payload or {}).get("temporal_consistency") or {}
        bq = (freq_payload or {}).get("basin_quantiles_24h_mm") or {}
        fra = float((freq_payload or {}).get("fra_applied", 1.0))
        n_inc = sum(1 for s in stations if s.get("included", True))

        single_mode = bool(
            (freq_payload or {}).get("single_station_mode")
            or (stations_payload or {}).get("single_station_mode")
            or temporal.get("single_station")
            or (n_inc == 1)
            or (len(stations) == 0 and len(qc_map) == 1 and len(station_afh_map) <= 1)
        )

        # Figuras globales compactas
        fig_thiessen = None if single_mode else _plot_thiessen_weights_b64(stations)
        fig_single_hm: Optional[str] = None
        if single_mode and qc_map:
            only_code = next(iter(sorted(qc_map.keys())))
            fig_single_hm = _plot_station_heatmap_b64(
                only_code, (qc_map.get(only_code) or {}).get("monthly_heatmap")
            )
        fig_gantt = None if (single_mode and fig_single_hm) else _plot_gantt_b64(qc_payload)

        afh_main = (freq_payload or {}).get("areal_afh")
        title_freq_main = "Curva de frecuencia de máximos — Serie areal de cuenca"
        if afh_main is None and freq_payload:
            if station_afh_map:
                w_used = freq_payload.get("weights_used") or {}
                top_code = max(station_afh_map.keys(), key=lambda c: float(w_used.get(c, 0.0)))
                afh_main = station_afh_map[top_code]
                title_freq_main = (
                    f"Curva de frecuencia de máximos — Estación única {top_code}"
                    if single_mode
                    else f"Curva de frecuencia de máximos — Estación principal {top_code}"
                )
        fig_freq = _plot_frequency_curve_b64(
            afh_main,
            title_freq_main,
            figsize=(6.6, 3.0) if single_mode else (5.4, 2.65),
        )
        fig_lmom = _plot_lmoments_diagram_b64(station_afh_map, (freq_payload or {}).get("areal_afh"))

        idf_campos = (freq_payload or {}).get("idf_campos_bell")
        idf_invias = (freq_payload or {}).get("idf_invias")
        best_dist_lbl = ""
        if afh_main and (afh_main.get("best_summary") or {}).get("distribution"):
            best_dist_lbl = f" [{afh_main['best_summary']['distribution']}]"
        areal_lbl = str((freq_payload or {}).get("areal_method_label") or "")
        idf1_title = f"Curvas IDF de cuenca — Método 1 (AFH{best_dist_lbl} + Campos 1978 / Bell 1969)"
        fig_idf_1 = _plot_idf_curves_b64(idf_campos, idf1_title, show_bell_transition=True)
        fig_idf_2 = _plot_idf_curves_b64(
            idf_invias,
            "Curvas IDF de cuenca — Método 2 (Simplificado Regional INVIAS)",
            show_bell_transition=False,
        )

        # KPI cards
        p100_txt = f"{float(bq['100']):.2f} mm" if "100" in bq else "—"
        if single_mode and qc_map:
            _qc0 = next(iter(qc_map.values()))
            _sy, _ey = _qc0.get("start_year"), _qc0.get("end_year")
            _vy = int(_qc0.get("valid_years_count", 0))
            win_txt = f"{_sy}–{_ey} ({_vy} a)" if (_sy and _ey) else "Estación única"
        elif temporal.get("common_start_year") and temporal.get("common_end_year"):
            _cs = int(temporal["common_start_year"])
            _ce = int(temporal["common_end_year"])
            _cc = int(temporal.get("common_years_count") or 0)
            _gaps = max(0, (_ce - _cs + 1) - _cc)
            win_txt = (
                f"{_cs}–{_ce} ({_cc} a comunes · {_gaps} huecos)"
                if _gaps > 0
                else f"{_cs}–{_ce} ({_cc} años continuos)"
            )
        else:
            win_txt = "—"
        win_label = "Periodo efectivo (estación única)" if single_mode else "Ventana concurrente"

        # Tabla 1: Estaciones de influencia
        st_rows = []
        for s in stations:
            alt = f"{float(s['altitude_m']):.0f}" if s.get("altitude_m") is not None else "—"
            dz = "Sí" if s.get("altitude_alert") else "No"
            st_rows.append(
                "<tr>"
                f"<td>{escape(str(s.get('code', '')))}</td>"
                f"<td>{escape(str(s.get('name', '')))}</td>"
                f"<td>{escape(str(s.get('category', '')))}</td>"
                f"<td>{_status_badge_html(str(s.get('state', '')))}</td>"
                f"<td class=\"num\">{alt}</td>"
                f"<td class=\"num\">{float(s.get('distance_km', 0.0)):.2f}</td>"
                f"<td class=\"num\">{float(s.get('thiessen_weight_pct', 0.0)):.2f}%</td>"
                f"<td>{escape(str(s.get('region_idf') or '—'))}</td>"
                f"<td>{dz}</td>"
                "</tr>"
            )
        w_col_hdr = "Peso areal" if single_mode else "Peso Thiessen"
        excl_footnote = ""
        if user_excl_map:
            excl_items = [
                f"{code} ({nm})" if nm else code
                for code, nm in sorted(user_excl_map.items())
            ]
            excl_footnote = (
                "<p class=\"table-note\">Nota de trazabilidad: estación(es) excluida(s) manualmente por el usuario "
                f"previo al análisis (no incluidas en tablas, pesos de Thiessen ni Mapa 3A): "
                f"<strong>{escape(', '.join(excl_items))}</strong>.</p>"
            )
        st_table_html = (
            "<div class=\"table-wrap\"><table><thead><tr>"
            "<th>Código</th><th>Estación</th><th>Categoría</th><th>Estado</th>"
            "<th class=\"num\">Altitud (m)</th><th class=\"num\">Dist. (km)</th>"
            f"<th class=\"num\">{w_col_hdr}</th><th>Región IDF</th><th>Alerta ΔZ</th>"
            "</tr></thead><tbody>" + "".join(st_rows) + "</tbody></table></div>"
            + excl_footnote
            if st_rows
            else "<p class=\"empty-note\">No se registraron estaciones de influencia en esta sesión.</p>"
        )

        def _st_name_of(st_code: str) -> str:
            m_st = st_by_code.get(str(st_code)) or {}
            m_qc = qc_map.get(str(st_code)) or {}
            return str(m_st.get("name") or m_qc.get("station_name") or "—")

        # Tabla 2: QA/QC AMS 24 h (incluye Nombre de Estación después del Código)
        qc_rows = []
        for code, info in sorted(qc_map.items()):
            s_yr, e_yr = info.get("start_year"), info.get("end_year")
            per = f"{s_yr}–{e_yr}" if s_yr and e_yr else "—"
            pet_p = info.get("pettitt", {}).get("p_value")
            dm_r2 = info.get("double_mass", {}).get("r2")
            if info.get("source_origin") == "DATO_CRUDO_AUTOMATICO":
                origin = "API Crudo"
            elif info.get("omitted_zeros_detected"):
                origin = "DHIME (sin 0)"
            else:
                origin = "DHIME"
            qc_rows.append(
                "<tr>"
                f"<td>{escape(str(code))}</td>"
                f"<td>{escape(_st_name_of(code))}</td>"
                f"<td>{origin}</td>"
                f"<td class=\"num\">{per}</td>"
                f"<td class=\"num\">{int(info.get('valid_years_count', 0))}</td>"
                f"<td class=\"num\">{float(info.get('missing_global_pct', 0.0)):.1f}%</td>"
                f"<td class=\"num\">{int(info.get('incomplete_months_masked', 0))}</td>"
                f"<td class=\"num\">{len(info.get('mgbt_outlier_years') or [])}</td>"
                f"<td class=\"num\">{f'{pet_p:.3f}' if pet_p is not None else '—'}</td>"
                f"<td class=\"num\">{f'{dm_r2:.4f}' if dm_r2 is not None else '—'}</td>"
                f"<td>{_status_badge_html(str(info.get('status', '')))}</td>"
                "</tr>"
            )
        qc_table_html = (
            "<div class=\"table-wrap\"><table><thead><tr>"
            "<th>Código</th><th>Estación</th><th>Fuente</th><th class=\"num\">Periodo</th>"
            "<th class=\"num\">Años válidos</th><th class=\"num\">Faltantes</th>"
            "<th class=\"num\">Meses incomp.</th><th class=\"num\">Outliers MGBT</th>"
            "<th class=\"num\">Pettitt <i>p</i></th><th class=\"num\">Doble Masa <i>R</i><sup>2</sup></th>"
            "<th>Dictamen QC</th></tr></thead><tbody>" + "".join(qc_rows) + "</tbody></table></div>"
            if qc_rows
            else "<p class=\"empty-note\">No se ha ejecutado la depuración QA/QC para esta cuenca.</p>"
        )

        # Trazabilidad de depuración automática post-QC (descarte > 15% IDEAM + recálculo Thiessen)
        dep_info = (
            (qc_payload or {}).get("qc_depuration")
            or (stations_payload or {}).get("qc_depuration")
            or {}
        )
        rej_details = list(
            dep_info.get("rejected_details")
            or temporal.get("rejected_details")
            or []
        )
        if not rej_details and qc_map:
            for c_k, q_i in sorted(qc_map.items()):
                if str(q_i.get("status", "")).upper() == "RECHAZADO":
                    rej_details.append({
                        "code": c_k,
                        "station_name": _st_name_of(c_k),
                        "missing_global_pct": float(q_i.get("missing_global_pct", 0.0)),
                        "valid_years_count": int(q_i.get("valid_years_count", 0)),
                        "reason": str(q_i.get("rejection_reason") or "Incumple criterio de completitud IDEAM"),
                    })

        qc_depuration_html = ""
        dep_sec2_note_html = ""
        if rej_details:
            w_before = dep_info.get("weights_before") or {}
            t_bef = dep_info.get("temporal_before_qc") or temporal.get("temporal_before_qc") or {}
            dep_rows = []
            for rd in rej_details:
                c_r = str(rd.get("code", ""))
                wb_pct = float(w_before[c_r]) * 100.0 if c_r in w_before else None
                dep_rows.append(
                    "<tr>"
                    f"<td>{escape(c_r)}</td>"
                    f"<td>{escape(str(rd.get('station_name') or _st_name_of(c_r)))}</td>"
                    f"<td class=\"num\">{float(rd.get('missing_global_pct', 0.0)):.1f}%</td>"
                    f"<td class=\"num\">{int(rd.get('valid_years_count', 0))}</td>"
                    f"<td class=\"num\">{f'{wb_pct:.2f}%' if wb_pct is not None else '—'}</td>"
                    f"<td>{escape(str(rd.get('reason') or 'Incumple criterio IDEAM'))}</td>"
                    "</tr>"
                )
            win_gain_txt = ""
            if t_bef.get("common_years_count") is not None and temporal.get("common_years_count") is not None:
                b_cnt = int(t_bef.get("common_years_count", 0))
                a_cnt = int(temporal.get("common_years_count", 0))
                b_span = (
                    f"{t_bef.get('common_start_year')}–{t_bef.get('common_end_year')} ({b_cnt} años)"
                    if t_bef.get("common_start_year") and t_bef.get("common_end_year")
                    else f"{b_cnt} años"
                )
                a_span = (
                    f"{temporal.get('common_start_year')}–{temporal.get('common_end_year')} ({a_cnt} años)"
                    if temporal.get("common_start_year") and temporal.get("common_end_year")
                    else f"{a_cnt} años"
                )
                win_gain_txt = (
                    f" Al retirar las series descartadas, la ventana temporal concurrente pasó de "
                    f"<strong>{escape(b_span)}</strong> a <strong>{escape(a_span)}</strong>."
                )
            recalc_txt = (
                " Los Polígonos de Thiessen y sus pesos areales (100.00 %) fueron recalculados automáticamente "
                "sobre las estaciones aprobadas y en revisión, generando las capas depuradas finales "
                "(<em>estaciones_influencia_final.gpkg</em> y <em>thiessen_cuenca_final.gpkg</em>)."
                if dep_info.get("applied")
                else " Las estaciones rechazadas quedan excluidas del análisis de frecuencias, curvas de doble masa y ventana concurrente."
            )
            qc_depuration_html = (
                "<h3>Depuración automática de red por criterio estricto IDEAM (&gt; 15 % faltantes)</h3>"
                f"<div class=\"analysis-box\"><strong>Trazabilidad post-QC:</strong> Se descartaron "
                f"{len(rej_details)} estación(es) por incumplir los umbrales de completitud del IDEAM.{recalc_txt}{win_gain_txt}</div>"
                "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
                "<th>Código</th><th>Estación descartada</th><th class=\"num\">Faltantes</th>"
                "<th class=\"num\">Años válidos</th><th class=\"num\">Peso previo</th><th>Causa de descarte</th>"
                f"</tr></thead><tbody>{''.join(dep_rows)}</tbody></table></div>"
            )
            if dep_info.get("applied"):
                dep_sec2_note_html = (
                    "<div class=\"analysis-box\"><strong>Actualización post-QC de Thiessen:</strong> "
                    f"Los pesos presentados corresponden a la red final depurada tras descartar "
                    f"{len(rej_details)} estación(es) que excedieron el umbral de datos faltantes del IDEAM "
                    "(ver Sección 3 para el detalle de trazabilidad).</div>"
                )

        # Tabla 3: Cuantiles P24h (incluye Nombre de Estación después del Código)
        trs = [str(t) for t in RETURN_PERIODS]
        q_rows = []
        if bq:
            q_cells = "".join(f'<td class="num">{float(bq[t]):.2f}</td>' if t in bq else '<td class="num">—</td>' for t in trs)
            q_rows.append(
                "<tr class=\"row-highlight\">"
                f"<td><strong>CUENCA</strong></td>"
                f"<td><strong>P24h areal de diseño</strong></td>"
                f"<td>{escape(areal_lbl or '—')}</td>"
                f"<td class=\"num\">—</td><td class=\"num\">—</td><td class=\"num\">—</td>{q_cells}</tr>"
            )
        for code, afh in sorted(station_afh_map.items()):
            bs = afh["best_summary"]
            sq = bs.get("quantiles") or {}
            q_cells = "".join(f'<td class="num">{float(sq[t]):.2f}</td>' if t in sq else '<td class="num">—</td>' for t in trs)
            aic_s = f"{bs['AIC']:.1f}" if bs.get("AIC") is not None else "—"
            q_rows.append(
                "<tr>"
                f"<td>{escape(str(code))}</td>"
                f"<td>{escape(_st_name_of(code))}</td>"
                f"<td>{escape(str(bs['distribution']))}</td>"
                f"<td class=\"num\">{_fmt_opt(bs.get('AD_right', bs.get('AD_stat')), '{:.4f}')}</td>"
                f"<td class=\"num\">{bs['AD_stat']:.4f}</td>"
                f"<td class=\"num\">{aic_s}</td>{q_cells}</tr>"
            )
        q_table_html = (
            "<div class=\"table-wrap\"><table><thead><tr>"
            "<th>Código</th><th>Estación</th><th>Distribución ganadora</th>"
            "<th class=\"num\"><i>A</i><sub>R</sub><sup>2</sup> (sup.)</th><th class=\"num\">AD</th><th class=\"num\">AIC</th>"
            + "".join(f'<th class="num"><i>T</i><sub>r</sub>={t}</th>' for t in trs)
            + "</tr></thead><tbody>" + "".join(q_rows) + "</tbody></table></div>"
            if q_rows
            else "<p class=\"empty-note\">No se han calculado cuantiles de frecuencia de máximos.</p>"
        )

        # Tabla 3B: Resumen de L-Momentos muestrales (Hosking, 1990)
        lm_rows = []
        for code, afh in sorted(station_afh_map.items()):
            lm_s = afh.get("l_moments") or {}
            if lm_s:
                lm_rows.append(
                    "<tr>"
                    f"<td>{escape(str(code))}</td>"
                    f"<td>{escape(_st_name_of(code))}</td>"
                    f"<td class=\"num\">{int(afh.get('n_years', 0))}</td>"
                    f"<td class=\"num\">{_fmt_opt(lm_s.get('lambda1', lm_s.get('L1')), '{:.2f}')}</td>"
                    f"<td class=\"num\">{_fmt_opt(lm_s.get('lambda2', lm_s.get('L2')), '{:.2f}')}</td>"
                    f"<td class=\"num\">{_fmt_opt(lm_s.get('tau2', lm_s.get('t_LCV')), '{:.4f}')}</td>"
                    f"<td class=\"num\">{_fmt_opt(lm_s.get('tau3', lm_s.get('t3_Lskew')), '{:.4f}')}</td>"
                    f"<td class=\"num\">{_fmt_opt(lm_s.get('tau4', lm_s.get('t4_Lkurt')), '{:.4f}')}</td>"
                    f"<td>{escape(str((afh.get('best_summary') or {}).get('distribution', '—')))}</td>"
                    "</tr>"
                )
        areal_afh_obj = (freq_payload or {}).get("areal_afh")
        if areal_afh_obj and areal_afh_obj.get("l_moments"):
            lm_a = areal_afh_obj["l_moments"]
            lm_rows.append(
                "<tr class=\"row-highlight\">"
                "<td><strong>CUENCA</strong></td>"
                "<td><strong>Serie areal de cuenca</strong></td>"
                f"<td class=\"num\">{int(areal_afh_obj.get('n_years', 0))}</td>"
                f"<td class=\"num\">{_fmt_opt(lm_a.get('lambda1', lm_a.get('L1')), '{:.2f}')}</td>"
                f"<td class=\"num\">{_fmt_opt(lm_a.get('lambda2', lm_a.get('L2')), '{:.2f}')}</td>"
                f"<td class=\"num\">{_fmt_opt(lm_a.get('tau2', lm_a.get('t_LCV')), '{:.4f}')}</td>"
                f"<td class=\"num\">{_fmt_opt(lm_a.get('tau3', lm_a.get('t3_Lskew')), '{:.4f}')}</td>"
                f"<td class=\"num\">{_fmt_opt(lm_a.get('tau4', lm_a.get('t4_Lkurt')), '{:.4f}')}</td>"
                f"<td>{escape(str((areal_afh_obj.get('best_summary') or {}).get('distribution', '—')))}</td>"
                "</tr>"
            )
        lm_table_html = (
            "<h3>Estadísticos de L-Momentos muestrales (Hosking, 1990)</h3>"
            "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
            "<th>Código</th><th>Estación</th><th class=\"num\">n (años)</th><th class=\"num\">λ1 (mm)</th>"
            "<th class=\"num\">λ2 (mm)</th><th class=\"num\">L-CV (τ2)</th>"
            "<th class=\"num\">L-Asim. (τ3)</th><th class=\"num\">L-Curt. (τ4)</th>"
            "<th>Distribución ganadora</th></tr></thead><tbody>"
            + "".join(lm_rows)
            + "</tbody></table></div>"
            if lm_rows
            else ""
        )

        # Resumen de Isoyetas por Tr (solo en modo multiestación N >= 2)
        iso_by_tr = {} if single_mode else ((freq_payload or {}).get("isohyets_by_tr") or {})
        if not single_mode and not iso_by_tr and (freq_payload or {}).get("isohyets_summary"):
            s_iso = freq_payload["isohyets_summary"]
            if s_iso.get("tr") is not None:
                iso_by_tr = {str(s_iso["tr"]): s_iso}
        iso_table_html = ""
        if iso_by_tr:
            iso_rows = []
            for tr_s in sorted(iso_by_tr.keys(), key=lambda k: int(k)):
                info = iso_by_tr[tr_s]
                grid_txt = (
                    f"{info.get('ncols')}×{info.get('nrows')}"
                    if info.get("ncols") and info.get("nrows")
                    else "—"
                )
                iso_rows.append(
                    "<tr>"
                    f"<td class=\"num\">Tr = {escape(tr_s)} años</td>"
                    f"<td>{escape(str(info.get('method', '')).upper())}</td>"
                    f"<td class=\"num\">{_fmt_opt(info.get('cell_size_m'), '{:.1f}')} m</td>"
                    f"<td class=\"num\">{grid_txt}</td>"
                    f"<td class=\"num\">{_fmt_opt(info.get('zonal_min_mm'), '{:.2f}')}</td>"
                    f"<td class=\"num\">{_fmt_opt(info.get('zonal_mean_mm'), '{:.2f}')}</td>"
                    f"<td class=\"num\">{_fmt_opt(info.get('zonal_max_mm'), '{:.2f}')}</td>"
                    f"<td class=\"num\">{_fmt_opt(info.get('contour_interval_mm'), '{:.1f}')}</td>"
                    "</tr>"
                )
            iso_fig_b64 = _plot_isohyets_range_b64(iso_by_tr, bq, fra)
            iso_fig_html = (
                "<figure class=\"fig-block\">"
                f'<img src="data:image/png;base64,{iso_fig_b64}" alt="Variabilidad espacial de isoyetas por Tr">'
                "<figcaption>Rango espacial (mínimo, media zonal y máximo) de las superficies de isoyetas frente a la lámina areal de diseño (× FRA).</figcaption></figure>"
                if iso_fig_b64
                else ""
            )
            iso_table_html = (
                "<h3>Resumen espacial de superficies de Isoyetas generadas</h3>"
                "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
                "<th class=\"num\">Periodo Tr</th><th>Método</th><th class=\"num\">Píxel</th>"
                "<th class=\"num\">Grilla</th><th class=\"num\">Mín. (mm)</th>"
                "<th class=\"num\">Media zonal (mm)</th><th class=\"num\">Máx. (mm)</th>"
                "<th class=\"num\">Δ Curvas (mm)</th></tr></thead><tbody>"
                + "".join(iso_rows)
                + "</tbody></table></div>"
                + iso_fig_html
            )

        # Sección 5: Ficha técnica, gráficos compactos, tabla AMS y 11 distribuciones por estación
        all_codes = sorted(
            set(qc_map.keys()) | set(station_afh_map.keys()) | set((ams_by_station or {}).keys()),
            key=lambda c: float((st_by_code.get(c) or {}).get("thiessen_weight_pct", 0.0)),
            reverse=True,
        )
        station_cards_html = []
        for code in all_codes:
            st_meta = st_by_code.get(code) or {}
            qc_info = qc_map.get(code) or {}
            afh = station_afh_map.get(code)
            ams_rows = (ams_by_station or {}).get(code) or []

            st_name = st_meta.get("name") or qc_info.get("station_name") or code
            st_w = float(st_meta.get("thiessen_weight_pct", 100.0 if single_mode else 0.0))
            st_alt = f"{float(st_meta['altitude_m']):.0f} m" if st_meta.get("altitude_m") is not None else "—"
            st_dist = f"{float(st_meta['distance_km']):.2f} km" if st_meta.get("distance_km") is not None else "—"
            st_reg = st_meta.get("region_idf") or "—"
            st_cat = st_meta.get("category") or "—"
            st_tech = st_meta.get("technology") or "—"
            qc_status = qc_info.get("status", "—")
            if qc_info.get("source_origin") == "DATO_CRUDO_AUTOMATICO":
                src_lbl = "API Crudo"
            elif qc_info.get("omitted_zeros_detected"):
                src_lbl = "DHIME (sin ceros secos)"
            else:
                src_lbl = "DHIME oficial"

            s_yr, e_yr = qc_info.get("start_year"), qc_info.get("end_year")
            per_txt = f"{s_yr}–{e_yr} ({int(qc_info.get('valid_years_count', 0))} años vál.)" if s_yr and e_yr else "—"
            pet = qc_info.get("pettitt") or {}
            dm = qc_info.get("double_mass") or {}
            lm = (afh or {}).get("l_moments") or {}

            mean_s = _fmt_opt((afh or {}).get("mean_24h_mm"), "{:.2f} mm")
            std_s = _fmt_opt((afh or {}).get("std_24h_mm"), "{:.2f} mm")
            max_s = _fmt_opt((afh or {}).get("max_24h_mm"), "{:.2f} mm")
            l1_v = lm.get("lambda1", lm.get("L1"))
            t2_v = lm.get("tau2", lm.get("t_LCV"))
            t3_v = lm.get("tau3", lm.get("t3_Lskew"))
            t4_v = lm.get("tau4", lm.get("t4_Lkurt"))
            lm_txt = (
                f"λ1={_fmt_opt(l1_v, '{:.1f}')} mm, L-CV={_fmt_opt(t2_v, '{:.3f}')}, "
                f"τ3={_fmt_opt(t3_v, '{:.3f}')}, τ4={_fmt_opt(t4_v, '{:.3f}')}"
                if (l1_v is not None or t3_v is not None)
                else "—"
            )

            # Gráficos por estación (300 DPI): compactos en 2 columnas cuando N >= 2 para agrupar mejor el informe
            b64_ams = _plot_station_ams_b64(code, ams_rows)
            b64_st_freq = _plot_frequency_curve_b64(
                afh,
                f"Ajuste AFH — Estación {code}",
                figsize=(6.2, 2.85) if single_mode else (5.1, 2.45),
            )
            b64_st_hm = (
                None
                if (single_mode and fig_single_hm)
                else _plot_station_heatmap_b64(code, qc_info.get("monthly_heatmap"))
            )
            ams_fig_html = (
                "<figure class=\"fig-block\">"
                f'<img src="data:image/png;base64,{b64_ams}" alt="Serie AMS 24 h estación {escape(code)}">'
                f"<figcaption>Serie cronológica de máximos anuales AMS 24 h ({escape(code)}).</figcaption></figure>"
                if b64_ams
                else ""
            )
            best_fit_items = []
            fig_cls_st = "fig-block" if single_mode else "mini-fig"
            if b64_st_freq:
                best_fit_items.append(
                    f"<figure class=\"{fig_cls_st}\">"
                    f'<img src="data:image/png;base64,{b64_st_freq}" alt="Curva de frecuencia estación {escape(code)}">'
                    f"<figcaption>Ajuste probabilístico ganador e IC 95% ({escape(code)}).</figcaption></figure>"
                )
            if b64_st_hm:
                best_fit_items.append(
                    f"<figure class=\"{fig_cls_st}\">"
                    f'<img src="data:image/png;base64,{b64_st_hm}" alt="Mapa de calor mensual estación {escape(code)}">'
                    f"<figcaption>Matriz Año × Mes de máximos 24 h e imputaciones ({escape(code)}).</figcaption></figure>"
                )
            if (not single_mode) and len(best_fit_items) == 2:
                best_fit_figs_html = '<div class="fig-pair-grid">' + "".join(best_fit_items) + "</div>"
            else:
                best_fit_figs_html = "".join(best_fit_items)

            ams_tbl_raw = _build_compact_ams_table_html(ams_rows, qc_info.get("mgbt_outlier_years") or [])
            dist_tbl_raw = _build_station_distributions_table_html(afh)
            if single_mode:
                ams_tbl = ams_tbl_raw
                dist_tbl = dist_tbl_raw
            else:
                ams_tbl = (
                    f"<details class=\"compact-details\" open><summary>Tabla de valores AMS 24 h ({len(ams_rows)} años)</summary>"
                    f"{ams_tbl_raw}</details>"
                    if ams_tbl_raw
                    else ""
                )
                dist_tbl = (
                    f"<details class=\"compact-details\" open><summary>Ranking completo de las 11 distribuciones ({escape(code)})</summary>"
                    f"{dist_tbl_raw}</details>"
                    if dist_tbl_raw
                    else ""
                )
            w_sub_lbl = "Peso areal: <strong>100.00% (Estación única)</strong>" if single_mode else f"Peso Thiessen: <strong>{st_w:.2f}%</strong>"
            st_reg_full = f"{st_reg} ({NOMBRE_REGION_INVIAS[st_reg]})" if st_reg in NOMBRE_REGION_INVIAS else str(st_reg)

            station_cards_html.append(
                f"<article class=\"station-card\" id=\"st-{escape(code)}\">"
                "<div class=\"station-head\">"
                f"<div><h3>{escape(code)} — {escape(str(st_name))}</h3>"
                f"<p class=\"station-sub\">{escape(str(st_cat))} · {escape(str(st_tech))} · "
                f"Región INVIAS {escape(st_reg_full)} · {w_sub_lbl}</p></div>"
                f"<div class=\"station-badges\">{_status_badge_html(str(qc_status))}</div>"
                "</div>"
                "<dl class=\"meta-grid\">"
                f"<div><dt>Altitud / Distancia</dt><dd>{escape(st_alt)} · {escape(st_dist)}</dd></div>"
                f"<div><dt>Fuente / Periodo</dt><dd>{escape(src_lbl)} · {escape(per_txt)}</dd></div>"
                f"<div><dt>Faltantes / Meses inc.</dt><dd>{float(qc_info.get('missing_global_pct', 0.0)):.1f}% · {int(qc_info.get('incomplete_months_masked', 0))} mes(es)</dd></div>"
                f"<div><dt>Pettitt / Doble Masa</dt><dd>p={_fmt_opt(pet.get('p_value'), '{:.3f}')} · R²={_fmt_opt(dm.get('r2'), '{:.4f}')}</dd></div>"
                f"<div><dt>AMS 24 h (Media / DE / Máx)</dt><dd>{mean_s} · {std_s} · {max_s}</dd></div>"
                f"<div><dt>L-Momentos (Hosking)</dt><dd>{lm_txt}</dd></div>"
                "</dl>"
                "<h4>Serie anual de precipitación máxima en 24 h (AMS 24 h depurada)</h4>"
                f"{ams_fig_html}"
                f"{ams_tbl}"
                "<h4>Evaluación comparativa de las 11 distribuciones de probabilidad</h4>"
                f"{dist_tbl}"
                "<h4>Resultado de la función de mejor ajuste e intervalo de confianza (95 %)</h4>"
                f"{best_fit_figs_html}"
                "</article>"
            )

        stations_detail_html = (
            "".join(station_cards_html)
            if station_cards_html
            else "<p class=\"empty-note\">Ejecuta las pestañas 5.2 y 5.3 para incluir fichas detalladas por estación.</p>"
        )

        # Narrativas interpretativas deterministas (estrictamente sobre valores calculados)
        if single_mode:
            net_narrative = (
                f"La cuenca de {area_km2:.2f} km² dispone de una sola estación pluviométrica activa "
                "(modo estación única, peso areal 100 %). En este régimen se omiten Polígonos de Thiessen "
                "e interpolación espacial de isoyetas (requieren N ≥ 2 estaciones), trasladando los cuantiles "
                f"puntuales a precipitación areal mediante el Factor de Reducción de Área FRA = {fra:.4f} (OMM-168)."
            )
        elif stations:
            alt_alerts = sum(1 for s in stations if s.get("altitude_alert"))
            top_st = max(stations, key=lambda s: float(s.get("thiessen_weight_pct", 0.0)))
            net_narrative = (
                f"Se evaluaron {len(stations)} estación(es) IDEAM ({n_inc} activas en cálculo) sobre la cuenca "
                f"de {area_km2:.2f} km². La estación con mayor influencia areal es {top_st.get('code', '—')} "
                f"({top_st.get('name', '—')}) con peso Thiessen de {float(top_st.get('thiessen_weight_pct', 0.0)):.2f}%. "
                + (
                    f"Se detectaron {alt_alerts} estación(es) con alerta de diferencia altitudinal (|ΔZ| > 500 m)."
                    if alt_alerts
                    else "Todas las estaciones se encuentran dentro del umbral altitudinal de referencia."
                )
            )
        else:
            net_narrative = ""

        qc_narrative = ""
        if qc_map:
            n_ap = sum(1 for v in qc_map.values() if str(v.get("status", "")).upper() == "APROBADO")
            n_rev = sum(1 for v in qc_map.values() if str(v.get("status", "")).upper() == "REVISION")
            n_rej = sum(1 for v in qc_map.values() if str(v.get("status", "")).upper() == "RECHAZADO")
            homog_ok = sum(
                1 for v in qc_map.values()
                if (v.get("pettitt") or {}).get("p_value") is not None
                and float(v["pettitt"]["p_value"]) >= 0.05
            )
            non_homog = []
            for c_p, v_p in sorted(qc_map.items()):
                pet_i = v_p.get("pettitt") or {}
                pv = pet_i.get("p_value")
                if pv is not None and float(pv) < 0.05:
                    ch_yr = pet_i.get("change_year")
                    yr_s = f" (año de quiebre {ch_yr})" if ch_yr else ""
                    non_homog.append(f"{c_p} {_st_name_of(c_p)} [p = {float(pv):.3f}{yr_s}]")
            pet_extra = (
                " Se detectó un posible punto de cambio estadísticamente significativo (no estacionariedad) en: "
                + "; ".join(non_homog)
                + ". Conviene verificar si corresponde a cambio instrumental, reubicación o tendencia climática "
                "al interpretar cuantiles de periodos de retorno altos."
                if non_homog
                else ""
            )
            qc_narrative = (
                f"Resumen de control de calidad sobre {len(qc_map)} estación(es): "
                f"{n_ap} aprobada(s), {n_rev} en revisión y {n_rej} rechazada(s). "
                f"En la prueba no paramétrica de Pettitt (α = 0.05), {homog_ok} serie(s) muestran "
                f"homogeneidad estadística sin puntos de cambio significativos.{pet_extra}"
            )

        freq_narrative = ""
        if afh_main and (afh_main.get("best_summary") or {}).get("distribution"):
            bs_m = afh_main["best_summary"]
            lm_m = afh_main.get("l_moments") or {}
            t3_m = lm_m.get("tau3")
            tail_txt = ""
            if t3_m is not None:
                if float(t3_m) > 0.25:
                    tail_txt = f" La L-asimetría muestral (τ3 = {float(t3_m):.3f}) indica sesgo positivo pronunciado y cola derecha pesada."
                elif float(t3_m) >= 0.10:
                    tail_txt = f" La L-asimetría muestral (τ3 = {float(t3_m):.3f}) corresponde a un sesgo positivo moderado típico de máximos diarios."
                else:
                    tail_txt = f" La L-asimetría muestral (τ3 = {float(t3_m):.3f}) refleja comportamiento cercano a la simetría."
            freq_narrative = (
                f"La distribución ganadora fue {bs_m['distribution']} "
                f"(KS = {float(bs_m['KS_stat']):.4f}, AD = {float(bs_m['AD_stat']):.4f}). "
                f"El cuantil de diseño P24h para Tr = 100 años asciende a {p100_txt} "
                f"(FRA aplicado = {fra:.4f}).{tail_txt}"
            )

        idf_narrative = ""
        if idf_campos and idf_invias:
            im1 = (idf_campos.get("intensities_mm_h") or {}).get("60", {}).get("100")
            im2 = (idf_invias.get("intensities_mm_h") or {}).get("60", {}).get("100")
            if im1 is not None and im2 is not None and float(im2) > 0:
                diff_pct = (float(im1) - float(im2)) / float(im2) * 100.0
                idf_narrative = (
                    f"Para una tormenta de referencia de t = 60 min y Tr = 100 años, el Método 1 "
                    f"(AFH + Campos/Bell) estima i = {float(im1):.2f} mm/h frente a i = {float(im2):.2f} mm/h "
                    f"del Método 2 (INVIAS Regional), con una diferencia relativa de {diff_pct:+.1f}%."
                )

        def _analysis_box(text: str) -> str:
            if not text:
                return ""
            return f'<div class="analysis-box"><strong>Síntesis técnica:</strong> {format_math_html(text)}</div>'

        # Tablas IDF
        def _build_idf_table(idf_obj: Optional[dict]) -> str:
            if not idf_obj or not idf_obj.get("intensities_mm_h"):
                return "<p class=\"empty-note\">Método IDF no disponible para este conjunto.</p>"
            durs = idf_obj["durations_min"]
            p_list = [str(p) for p in idf_obj["return_periods"]]
            imat = idf_obj["intensities_mm_h"]
            pw = idf_obj.get("power_law") or {}
            eq_html = ""
            if pw.get("equation"):
                eq_html = (
                    f"<p class=\"equation-box\">Ecuación ajustada: <span class=\"math-block\">{format_math_html(pw['equation'])}</span> "
                    f"(<i>R</i><sup>2</sup> = {pw.get('r2', 0.0):.5f}, RMSE = {pw.get('rmse_mm_h', 0.0):.3f} mm/h)</p>"
                )
            rows_h = []
            for d in durs:
                cells = "".join(
                    f'<td class="num">{float(imat[str(d)][tr]):.2f}</td>'
                    for tr in p_list
                )
                rows_h.append(f'<tr><td class="num">{d}</td>{cells}</tr>')
            return (
                eq_html
                + "<div class=\"table-wrap\"><table><thead><tr><th class=\"num\">Duración (min)</th>"
                + "".join(f'<th class="num"><i>T</i><sub>r</sub>={tr}</th>' for tr in p_list)
                + "</tr></thead><tbody>" + "".join(rows_h) + "</tbody></table></div>"
            )

        idf1_html = _build_idf_table(idf_campos)
        idf2_html = _build_idf_table(idf_invias)

        # Tabla comparativa de las 11 distribuciones para la serie principal (ANTES de la ganadora en Sec. 4)
        main_dist_table_html = ""
        if afh_main and afh_main.get("all_distributions"):
            main_series_lbl = (
                "serie areal de cuenca"
                if (freq_payload or {}).get("areal_afh") is afh_main
                else "estación principal / única"
            )
            main_dist_table_html = (
                f"<h3>Evaluación comparativa de las 11 distribuciones de probabilidad ({escape(main_series_lbl)})</h3>"
                + _build_station_distributions_table_html(afh_main)
            )

        # Nota didáctica del Diagrama de Razones de L-Momentos
        lm_interp_html = ""
        if afh_main and (afh_main.get("l_moments") or {}).get("tau3") is not None:
            lm_m = afh_main["l_moments"]
            t3_v = float(lm_m["tau3"])
            t4_v = float(lm_m["tau4"]) if lm_m.get("tau4") is not None else None
            if t4_v is not None:
                near_nm, near_y, near_d = _nearest_lmom_curve(t3_v, t4_v)
                n_yr = int(afh_main.get("n_years") or 0)
                lm_interp_html = (
                    "<div class=\"analysis-box\"><strong>Lectura del Diagrama de L-Momentos:</strong> "
                    "Las curvas continuas representan familias teóricas de 3 parámetros (GEV, Log-Normal 3P, "
                    "Pearson III y Pareto Generalizada) y los rombos representan distribuciones de 2 parámetros "
                    "(Gumbel y Exponencial) bajo tamaño de muestra infinito. En series finitas de una estación "
                    f"(n = {n_yr} años), la variabilidad muestral desplaza el punto (τ3 = {t3_v:.3f}, τ4 = {t4_v:.3f}) "
                    "fuera de las líneas exactas; el diagnóstico se lee por la menor distancia vertical |Δτ4| "
                    f"hasta cada curva teórica. Para la serie principal, la curva teórica más próxima es "
                    f"<strong>{escape(near_nm)}</strong> (τ4 teórico = {near_y:.3f}, |Δτ4| = {near_d:.3f}), "
                    "que actúa como diagnóstico geométrico complementario a las pruebas KS, AD y AIC.</div>"
                )

        # Bloque de trazabilidad regional y ecuación original INVIAS (Vargas & Díaz-Granados, 1998 / INVIAS 2009)
        invias_trace_html = ""
        if idf_invias and idf_invias.get("intensities_mm_h"):
            inv_stations = list(idf_invias.get("stations_used") or [])
            if not inv_stations and station_afh_map:
                w_used = (freq_payload or {}).get("weights_used") or {}
                tot_w_fb = sum(float(w_used.get(c, 1.0)) for c in station_afh_map) or 1.0
                for c, afh_s in sorted(station_afh_map.items()):
                    sm = st_by_code.get(c) or {}
                    reg_c = str(sm.get("region_idf") or "")
                    if reg_c in PARAMETROS_REGIONALES_INVIAS:
                        pr = PARAMETROS_REGIONALES_INVIAS[reg_c]
                        inv_stations.append({
                            "code": c,
                            "name": str(sm.get("name") or ""),
                            "department": str(sm.get("department") or ""),
                            "region_idf": reg_c,
                            "region_name": NOMBRE_REGION_INVIAS.get(reg_c, reg_c),
                            "mean_24h_mm": float(afh_s.get("mean_24h_mm", 0.0)),
                            "weight_pct": round(float(w_used.get(c, 1.0)) / tot_w_fb * 100.0, 2),
                            "a": pr["a"], "b": pr["b"], "c": pr["c"], "d": pr["d"],
                        })

            regs_dict = idf_invias.get("regions_weight_pct") or {}
            regs_summary = (
                ", ".join(f"<strong>{escape(k)}</strong> ({float(v):.1f}%)" for k, v in regs_dict.items())
                if regs_dict
                else "No especificada"
            )
            inv_eq_html = (
                "<p class=\"equation-box\">Ecuación original INVIAS (Manual de Drenaje, 2009; Vargas &amp; Díaz-Granados, 1998): "
                "<span class=\"math-block\"><i>i</i> = (<i>a</i> &middot; <i>T</i><sup><i>b</i></sup> &middot; <i>M</i><sup><i>d</i></sup>) / (<i>t</i>/60)<sup><i>c</i></sup></span> — donde <i>i</i> es intensidad (mm/h), "
                "<i>T</i> es periodo de retorno (años), <i>M</i> es la precipitación media máxima diaria anual en 24 h (mm) "
                "y <i>t</i> es la duración de la tormenta (min).</p>"
                f"<p class=\"prose\">Región(es) hidrológica(s) asignada(s) a la cuenca: {regs_summary}.</p>"
            )
            inv_rows = []
            for st_i in inv_stations:
                reg_lbl = f"{st_i.get('region_idf', '—')} ({st_i.get('region_name', '')})"
                st_nm = st_i.get("name") or (st_by_code.get(str(st_i.get("code", ""))) or {}).get("name") or "—"
                inv_rows.append(
                    "<tr>"
                    f"<td>{escape(str(st_i.get('code', '—')))}</td>"
                    f"<td>{escape(str(st_nm))}</td>"
                    f"<td><strong>{escape(reg_lbl)}</strong></td>"
                    f"<td class=\"num\">{_fmt_opt(st_i.get('mean_24h_mm'), '{:.2f}')}</td>"
                    f"<td class=\"num\">{_fmt_opt(st_i.get('weight_pct'), '{:.2f}')}%</td>"
                    f"<td class=\"num\">{_fmt_opt(st_i.get('a'), '{:.2f}')}</td>"
                    f"<td class=\"num\">{_fmt_opt(st_i.get('b'), '{:.2f}')}</td>"
                    f"<td class=\"num\">{_fmt_opt(st_i.get('c'), '{:.2f}')}</td>"
                    f"<td class=\"num\">{_fmt_opt(st_i.get('d'), '{:.2f}')}</td>"
                    "</tr>"
                )
            inv_tbl = (
                "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
                "<th>Código</th><th>Estación</th><th>Región INVIAS</th>"
                "<th class=\"num\">M (mm)</th><th class=\"num\">Peso areal</th>"
                "<th class=\"num\">a</th><th class=\"num\">b</th>"
                "<th class=\"num\">c</th><th class=\"num\">d</th>"
                "</tr></thead><tbody>" + "".join(inv_rows) + "</tbody></table></div>"
                if inv_rows
                else ""
            )
            inv_fra_note = str(idf_invias.get("fra_note") or "")
            inv_fra_html = (
                f"<div class=\"analysis-box\"><strong>Alcance areal (FRA) — Método 2 INVIAS:</strong> {escape(inv_fra_note)}</div>"
                if inv_fra_note
                else ""
            )
            invias_trace_html = inv_eq_html + inv_fra_html + inv_tbl

        def _img_block(b64_data: Optional[str], alt: str, caption: str, mini: bool = False) -> str:
            if not b64_data:
                return ""
            cls_fig = "mini-fig" if mini else "fig-block"
            return (
                f"<figure class=\"{cls_fig}\">"
                f'<img src="data:image/png;base64,{b64_data}" alt="{escape(alt)}">'
                f"<figcaption>{format_math_html(caption)}</figcaption></figure>"
            )

        if (not single_mode) and fig_freq and fig_lmom:
            freq_lmom_figs_html = (
                '<div class="fig-pair-grid">'
                + _img_block(fig_freq, "Curva de frecuencia de máximos en 24 horas", "Figura 3. Ajuste probabilístico ganador frente a Weibull e IC 95%.", mini=True)
                + _img_block(fig_lmom, "Diagrama de razones de L-momentos", "Figura 4. Diagrama de razones de L-momentos (τ3 vs τ4, Hosking & Wallis, 1997).", mini=True)
                + "</div>"
            )
        else:
            freq_lmom_figs_html = (
                _img_block(fig_freq, "Curva de frecuencia de máximos en 24 horas", "Figura 3. Ajuste probabilístico ganador frente a posiciones empíricas de Weibull e intervalo de confianza al 95%.")
                + _img_block(fig_lmom, "Diagrama de razones de L-momentos", "Figura 4. Diagrama de razones de L-momentos (τ3 vs τ4) comparando las series muestrales con curvas teóricas (Hosking & Wallis, 1997).")
            )

        if (not single_mode) and fig_idf_1 and fig_idf_2:
            idf_figs_pair_html = (
                '<div class="fig-pair-grid">'
                + _img_block(fig_idf_1, "Curvas IDF Método 1 AFH Campos Bell", "Figura 5. Curvas IDF Método 1 (AFH + Campos 1978 / Bell 1969).", mini=True)
                + _img_block(fig_idf_2, "Curvas IDF Método 2 INVIAS Regional", "Figura 6. Curvas IDF Método 2 (Simplificado Regional INVIAS).", mini=True)
                + "</div>"
            )
            idf1_fig_inline = ""
            idf2_fig_inline = idf_figs_pair_html
        else:
            idf1_fig_inline = _img_block(fig_idf_1, "Curvas IDF Método 1 AFH Campos Bell", "Figura 5. Curvas IDF de cuenca derivadas de cuantiles 24 h (Campos 1978 / Bell 1969).")
            idf2_fig_inline = _img_block(fig_idf_2, "Curvas IDF Método 2 INVIAS Regional", "Figura 6. Curvas IDF de cuenca por método simplificado regional INVIAS ponderado.")

        svg_drop = (
            '<svg class="brand-icon" width="24" height="24" viewBox="0 0 24 24" '
            'fill="none" stroke="currentColor" stroke-width="1.75" aria-hidden="true">'
            '<path d="M12 2.69l5.66 5.66a8 8 0 1 1-11.31 0z"></path></svg>'
        )

        sec2_toc = "2. Estación representativa" if single_mode else "2. Estaciones y Thiessen"
        sec2_title = (
            "2. Estación IDEAM representativa (Modo Estación Única)"
            if single_mode
            else "2. Red de estaciones IDEAM de influencia y Polígonos de Thiessen"
        )
        sec2_prose = (
            "Selección espacial a partir del Catálogo Nacional de Estaciones (CNE IDEAM) en el CRS "
            "métrico proyectado de la cuenca. Al existir una única estación activa (peso areal 100 %), "
            "no aplica la partición de Thiessen ni la interpolación espacial de isoyetas; la precipitación "
            "areal de cuenca se obtiene aplicando el Factor de Reducción de Área (FRA, OMM-168)."
            if single_mode
            else "Selección espacial a partir del Catálogo Nacional de Estaciones (CNE IDEAM) en el CRS "
            "métrico proyectado de la cuenca, combinando radio de influencia, intersección exacta de "
            "Polígonos de Voronoi/Thiessen y verificación altitudinal contra el MDE recortado."
        )
        sec3_fig_html = (
            _img_block(
                fig_single_hm,
                "Mapa de calor mensual de máximos 24 h e imputaciones",
                "Figura 2. Matriz mensual Año × Mes de máximos en 24 h; los recuadros naranja señalan celdas imputadas.",
            )
            if (single_mode and fig_single_hm)
            else _img_block(
                fig_gantt,
                "Diagrama de Gantt de años válidos y ventana concurrente",
                "Figura 2. Años válidos por estación (barras en color) y años excluidos/incompletos (gris).",
            )
        )
        sec4_toc = "4. Frecuencias y L-Momentos" if single_mode else "4. Frecuencias, L-Momentos e Isoyetas"
        sec4_title = (
            "4. Análisis de frecuencia de máximos (24 h) y L-Momentos"
            if single_mode
            else "4. Análisis de frecuencia de máximos (24 h), L-Momentos e Isoyetas"
        )
        sec5_prose = (
            "Desglose detallado de la estación IDEAM representativa: metadatos, diagnóstico QA/QC, "
            "gráficos de serie cronológica y ajuste de frecuencias, tabla completa de máximos anuales "
            "en 24 h (AMS) y evaluación comparativa de las 11 distribuciones de probabilidad."
            if single_mode
            else "Desglose individual de cada estación IDEAM ordenada por peso de Thiessen descendente: "
            "metadatos, diagnóstico QA/QC, gráficos compactos de serie cronológica, ajuste de frecuencias "
            "y mapa de calor mensual, tabla completa AMS 24 h y ranking de las 11 distribuciones evaluadas."
        )

        return localize_report_html(f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Reporte Hidrológico de Máximos 24 h e IDF — {escape(basin_name)}</title>
<style>
:root {{
  --bg-canvas: #ffffff;
  --bg-surface: #f8fafc;
  --bg-header: #0e2841;
  --bg-table-head: #156082;
  --bg-table-stripe: #f1f5f9;
  --bg-highlight: #e0f2fe;
  --bg-peak: #ffedd5;
  --text-primary: #0f172a;
  --text-secondary: #475569;
  --text-on-dark: #f8fafc;
  --text-peak: #9a3412;
  --accent-primary: #156082;
  --accent-hydraulic: #0091d5;
  --status-ok: #166534;
  --status-ok-bg: #dcfce7;
  --status-warn: #92400e;
  --status-warn-bg: #fef3c7;
  --status-err: #991b1b;
  --status-err-bg: #fee2e2;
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
  line-height: 1.5;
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

a:focus-visible, button:focus-visible {{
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
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-end;
  gap: 16px;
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
  color: var(--bg-highlight);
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
  font-size: 0.85rem;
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
  font-size: 1.2rem;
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
  margin: 0 0 8px 0;
  font-size: 1.18rem;
  color: var(--accent-primary);
  padding-bottom: 6px;
  border-bottom: 1px solid var(--border-subtle);
}}

.section-panel h3 {{
  margin: 16px 0 6px 0;
  font-size: 1.0rem;
  color: var(--text-primary);
}}

.section-panel h4 {{
  margin: 14px 0 6px 0;
  font-size: 0.9rem;
  color: var(--accent-primary);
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
  margin-top: 8px;
}}

table {{
  width: 100%;
  border-collapse: collapse;
  font-size: 0.84rem;
  font-variant-numeric: tabular-nums;
}}

table.compact-table {{
  font-size: 0.8rem;
}}

thead th {{
  background-color: var(--bg-table-head);
  color: var(--text-on-dark);
  font-weight: 600;
  text-align: left;
  padding: 7px 9px;
  white-space: nowrap;
}}

table.compact-table thead th {{
  padding: 5px 7px;
}}

tbody td {{
  padding: 6px 9px;
  border-bottom: 1px solid var(--border-subtle);
}}

table.compact-table tbody td {{
  padding: 4px 7px;
}}

tbody tr:nth-child(even) {{
  background-color: var(--bg-table-stripe);
}}

tbody tr.row-highlight {{
  background-color: var(--bg-highlight);
}}

td.cell-peak {{
  background-color: var(--bg-peak);
  color: var(--text-peak);
  font-weight: 700;
}}

th.num, td.num {{
  text-align: right;
  font-family: var(--font-mono);
  font-size: 0.81rem;
}}

.badge {{
  display: inline-block;
  padding: 2px 8px;
  border-radius: var(--radius-sm);
  font-size: 0.76rem;
  font-weight: 600;
  white-space: nowrap;
}}

.badge-ok {{
  background-color: var(--status-ok-bg);
  color: var(--status-ok);
}}

.badge-warn {{
  background-color: var(--status-warn-bg);
  color: var(--status-warn);
}}

.badge-err {{
  background-color: var(--status-err-bg);
  color: var(--status-err);
}}

.equation-box {{
  background-color: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 9px 13px;
  font-size: 0.88rem;
  margin: 8px 0;
}}

.equation-box code {{
  font-family: var(--font-mono);
  font-weight: 600;
  color: var(--accent-primary);
}}

.fig-block {{
  margin: 14px 0 4px 0;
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

.fig-block figcaption {{
  margin-top: 5px;
  text-align: center;
  font-size: 0.81rem;
  color: var(--text-secondary);
}}

.station-card {{
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  padding: 16px 18px;
  margin-top: 16px;
  background-color: var(--bg-surface);
}}

.station-head {{
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 10px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--border-subtle);
}}

.station-head h3 {{
  margin: 0;
  font-size: 1.02rem;
  color: var(--accent-primary);
}}

.station-sub {{
  margin: 3px 0 0 0;
  font-size: 0.83rem;
  color: var(--text-secondary);
}}

.meta-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 8px 14px;
  margin: 10px 0 12px 0;
}}

.meta-grid div {{
  background-color: var(--bg-canvas);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 7px 10px;
}}

.meta-grid dt {{
  font-size: 0.75rem;
  color: var(--text-secondary);
  margin: 0 0 2px 0;
}}

.meta-grid dd {{
  margin: 0;
  font-size: 0.83rem;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: var(--text-primary);
}}

.station-charts-grid,
.fig-pair-grid {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin: 10px 0 12px 0;
  align-items: start;
}}

.compact-details {{
  margin: 8px 0;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 6px 10px;
  background-color: var(--bg-canvas);
}}

.compact-details summary {{
  cursor: pointer;
  font-size: 0.84rem;
  font-weight: 600;
  color: var(--accent-primary);
  padding: 2px 0;
}}

.compact-details summary:focus-visible {{
  outline: 2px solid var(--color-ring);
  outline-offset: 2px;
}}

.mini-fig {{
  margin: 0;
  padding: 6px;
  background-color: var(--bg-canvas);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
}}

.mini-fig img {{
  width: 100%;
  max-width: 440px;
  height: auto;
  display: block;
  margin: 0 auto;
}}

.mini-fig figcaption {{
  margin-top: 4px;
  text-align: center;
  font-size: 0.77rem;
  color: var(--text-secondary);
}}

.station-note {{
  margin: 6px 0 0 0;
  font-size: 0.8rem;
  color: var(--status-warn);
}}

.analysis-box {{
  background-color: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 10px 14px;
  margin: 12px 0;
  font-size: 0.88rem;
  color: var(--text-primary);
  max-width: 82ch;
  text-align: justify;
  hyphens: auto;
}}

.ref-list {{
  margin: 8px 0 0 0;
  padding-left: 20px;
  color: var(--text-secondary);
  font-size: 0.84rem;
  line-height: 1.55;
  text-align: justify;
}}

.ref-list li {{
  margin-bottom: 5px;
}}

.empty-note {{
  color: var(--text-secondary);
  font-size: 0.88rem;
}}

.report-footer {{
  margin-top: 10px;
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
  .station-charts-grid,
  .fig-pair-grid {{
    grid-template-columns: minmax(0, 1fr);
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
  .station-card {{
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
    <div>
      <div class="brand-row">
        {svg_drop}
        <h1>HydroTorrens — Análisis de Máximos de Lluvia (24 h) y Curvas IDF</h1>
      </div>
      <p class="header-meta">Cuenca: <strong>{escape(basin_name)}</strong> | Autoría técnica: {escape(author)} | Generado: {now_str}</p>
    </div>
  </div>
</header>

<div class="layout-shell">
  <nav class="toc-nav" aria-label="Índice del reporte">
    <p class="toc-title">Contenido</p>
    <ul>
      <li><a href="#resumen">1. Resumen ejecutivo</a></li>
      <li><a href="#estaciones">{escape(sec2_toc)}</a></li>
      <li><a href="#qaqc">3. Depuración AMS 24 h</a></li>
      <li><a href="#frecuencias">{escape(sec4_toc)}</a></li>
      <li><a href="#detalle-estaciones">5. Fichas por estación y AMS</a></li>
      <li><a href="#idf">6. Curvas IDF duales</a></li>
      <li><a href="#referencias">7. Referencias técnicas</a></li>
    </ul>
  </nav>

  <main class="main-content">
    <section id="resumen" class="section-panel" aria-label="Resumen ejecutivo e indicadores principales">
      <h2>1. Resumen ejecutivo</h2>
      <div class="kpi-grid">
        <div class="kpi-item">
          <p class="kpi-label">Área de la cuenca</p>
          <p class="kpi-value">{area_km2:.2f} km²</p>
        </div>
        <div class="kpi-item">
          <p class="kpi-label">Estaciones activas en cálculo</p>
          <p class="kpi-value">{n_inc} / {len(stations)}</p>
        </div>
        <div class="kpi-item">
          <p class="kpi-label">{escape(win_label)}</p>
          <p class="kpi-value">{escape(win_txt)}</p>
        </div>
        <div class="kpi-item">
          <p class="kpi-label"><i>P</i><sub>24h</sub> de diseño (<i>T</i><sub>r</sub> = 100 años)</p>
          <p class="kpi-value">{p100_txt}</p>
        </div>
        <div class="kpi-item">
          <p class="kpi-label">Factor de reducción de área (FRA)</p>
          <p class="kpi-value">{fra:.4f}</p>
        </div>
      </div>
    </section>

    <section id="estaciones" class="section-panel">
      <h2>{escape(sec2_title)}</h2>
      <p class="prose">{escape(sec2_prose)}</p>
      {dep_sec2_note_html}
      {_analysis_box(net_narrative)}
      {map_stations_html}
      {st_table_html}
      {_img_block(fig_thiessen, "Pesos de Thiessen por estación", "Figura 1. Distribución porcentual de pesos de Polígonos de Thiessen por estación.")}
    </section>

    <section id="qaqc" class="section-panel">
      <h2>3. Depuración de series de precipitación máxima en 24 h (QA/QC)</h2>
      <p class="prose">
        El control de calidad (QA/QC) aplica de forma estricta los criterios del IDEAM (porcentaje global de datos
        faltantes &le; 15 %) y las guías OMM-168 y OMM-1203, detectando automáticamente si las descargas de DHIME
        omiten filas en días secos (0 mm) para evitar clasificar días sin lluvia como datos faltantes. Las estaciones
        que superan el 15 % de faltantes globales se descartan de la red definitiva, recalculando los Polígonos de
        Thiessen y la ventana temporal concurrente sobre las estaciones válidas. Las series de máximos anuales en 24 h
        (AMS 24 h) se depuran con la prueba múltiple de Grubbs-Beck (MGBT, USGS Bulletin 17C), que identifica valores
        anómalamente bajos capaces de sesgar la cola superior sin recortar los máximos genuinos. La homogeneidad
        estadística se evalúa mediante la prueba no paramétrica de Pettitt y la consistencia regional mediante curvas
        de Doble Masa (valores de <i>R</i><sup>2</sup> próximos a 1 indican consistencia). Cuando el periodo común
        contiene años discontinuos en alguna estación activa, la ventana concurrente reporta el número exacto de años
        válidos simultáneos junto con el total de huecos intermedios.
      </p>
      {_analysis_box(qc_narrative)}
      {qc_table_html}
      {qc_depuration_html}
      {sec3_fig_html}
    </section>

    <section id="frecuencias" class="section-panel">
      <h2>{escape(sec4_title)}</h2>
      <p class="prose">
        Cada serie AMS 24 h se ajustó a 11 distribuciones de probabilidad de valores extremos, incluyendo
        Log-Pearson Tipo III evaluada en escala original con jacobiano 1/<i>x</i> para preservar la comparabilidad exacta
        de la verosimilitud. Para priorizar la precisión en periodos de retorno altos (<i>T</i><sub>r</sub> &ge; 25 años), la selección
        de la función ganadora pondera la prueba de Anderson-Darling de cola superior (<i>A</i><sub>R</sub><sup>2</sup>, Sinclair et al., 1990;
        Laio, 2004) junto con Anderson-Darling global (AD), el criterio de información de Akaike (AIC) y
        Kolmogorov-Smirnov (KS). En series cortas (<i>n</i> &lt; 30 años), se aplica una salvaguarda geofísica que penaliza
        distribuciones con techo superior artificialmente acotado (GEV con <i>&xi;</i> &lt; &minus;0.15 o razón
        <span class="math-expr"><i>Q</i><sub>500</sub>/<i>Q</i><sub>10</sub> &lt; 1.12</span>),
        evitando subestimar tormentas extremas por sesgo muestral negativo (Martins &amp; Stedinger, 2000;
        Papalexiou &amp; Koutsoyiannis, 2013). El Factor de Reducción de Área (FRA, OMM-168) transforma la precipitación
        puntual en lámina media areal cuando el área de la cuenca supera 25 km², reflejando la menor probabilidad de
        ocurrencia simultánea de intensidades pico en toda la superficie.
      </p>
      {main_dist_table_html}
      <h3>Resultados de la distribución de mejor ajuste y cuantiles <i>P</i><sub>24h</sub>(<i>T</i><sub>r</sub>)</h3>
      {_analysis_box(freq_narrative)}
      {q_table_html}
      {lm_table_html}
      {freq_lmom_figs_html}
      {lm_interp_html}
      {map_isohyets_html}
      {iso_table_html}
    </section>

    <section id="detalle-estaciones" class="section-panel">
      <h2>5. Ficha técnica, serie AMS 24 h y análisis comparativo por estación</h2>
      <p class="prose">{escape(sec5_prose)}</p>
      {stations_detail_html}
    </section>

    <section id="idf" class="section-panel">
      <h2>6. Curvas Intensidad-Duración-Frecuencia (IDF) de cuenca</h2>
      {_analysis_box(idf_narrative)}
      <h3>Método 1: Cuantiles <i>P</i><sub>24h</sub> (AFH) + Campos (1978) y razón sub-horaria Bell (1969)</h3>
      <p class="prose">
        Como las estaciones pluviométricas convencionales del IDEAM registran lluvia acumulada en 24 h,
        los cuantiles <i>P</i><sub>24h</sub>(<i>T</i><sub>r</sub>) se desagregan a duraciones entre 60 y 1440 min mediante los factores
        empíricos <i>P</i>(<i>t</i>)/<i>P</i>(24 h) de Campos (1978) (con <i>f</i>(60 min) = 0.30). Para duraciones sub-horarias
        de 5 a 45 min, donde Campos (1978) no aplica, se acopla la razón sub-horaria de Bell (1969),
        <span class="math-expr"><i>P</i>(<i>t</i>)/<i>P</i>(60) = (0.54 &middot; <i>t</i><sup>0.25</sup> &minus; 0.50) / (0.54 &middot; 60<sup>0.25</sup> &minus; 0.50)</span>, garantizando continuidad
        física en <i>t</i> = 60 min y evitando sobrestimación artificial de intensidades cortas.
      </p>
      {idf1_html}
      {idf1_fig_inline}

      <h3>Método 2: Simplificado Regional INVIAS (intensidades ponderadas por estación)</h3>
      <p class="prose">
        Cálculo de intensidades por estación según su región hidrológica oficial INVIAS (R1 Andina,
        R2 Caribe, R3 Pacífico, R4 Orinoquía) y ponderación lineal de intensidades <i>i</i><sub>k</sub>(<i>t</i>, <i>T</i>) por peso
        areal de cada estación sin promediar exponentes no lineales.
      </p>
      {invias_trace_html}
      {idf2_html}
      {idf2_fig_inline}
      {HydrologyReportBuilder._render_subbasins_rain_html(subbasins_summary, freq_payload)}
    </section>

    <section id="referencias" class="section-panel">
      <h2>7. Referencias técnicas y metodológicas</h2>
      <ol class="ref-list">
        <li>Bell, F. C. (1969). Generalized rainfall-duration-frequency relationships. <em>Journal of the Hydraulics Division, ASCE</em>, 95(1), 311–327.</li>
        <li>Campos Aranda, D. F. (1978). <em>Procesos del Ciclo Hidrológico</em>. Universidad Autónoma de San Luis Potosí, México.</li>
        <li>Chow, V. T., Maidment, D. R., &amp; Mays, L. W. (1988). <em>Applied Hydrology</em>. McGraw-Hill, New York.</li>
        <li>England, J. F., Cohn, T. A., Faber, B. A., Stedinger, J. R., Thomas, W. O., Veilleux, A. G., Kiang, J. E., &amp; Mason, R. R. (2019). <em>Guidelines for Determining Flood Flow Frequency — Bulletin 17C</em>. U.S. Geological Survey Techniques and Methods, Book 4, Chap. B5.</li>
        <li>Hosking, J. R. M. (1990). L-moments: Analysis and estimation of distributions using linear combinations of order statistics. <em>Journal of the Royal Statistical Society, Series B</em>, 52(1), 105–124.</li>
        <li>Hosking, J. R. M., &amp; Wallis, J. R. (1997). <em>Regional Frequency Analysis: An Approach Based on L-Moments</em>. Cambridge University Press.</li>
        <li>INVIAS (2009). <em>Manual de Drenaje para Carreteras</em>. Instituto Nacional de Vías, República de Colombia.</li>
        <li>Laio, F. (2004). Cramer-von Mises and Anderson-Darling goodness of fit tests for extreme value distributions with unknown parameters. <em>Water Resources Research</em>, 40(9), W09308.</li>
        <li>Martins, E. S., &amp; Stedinger, J. R. (2000). Generalized maximum-likelihood generalized extreme-value quantile estimators for hydrologic data. <em>Water Resources Research</em>, 36(3), 737–744.</li>
        <li>OMM / WMO (2008). <em>Guide to Hydrological Practices, Vol. I: Hydrology — From Measurement to Hydrological Information</em> (WMO-No. 168, 6th ed.). World Meteorological Organization, Geneva.</li>
        <li>Papalexiou, S. M., &amp; Koutsoyiannis, D. (2013). Battle of extreme value distributions: A global survey on extreme daily rainfall. <em>Water Resources Research</em>, 49(1), 187–201.</li>
        <li>Pettitt, A. N. (1979). A non-parametric approach to the change-point problem. <em>Journal of the Royal Statistical Society, Series C</em>, 28(2), 126–135.</li>
        <li>Sinclair, C. D., Spurr, B. D., &amp; Ahmad, M. I. (1990). Modified Anderson Darling test. <em>Communications in Statistics — Theory and Methods</em>, 19(10), 3677–3686.</li>
        <li>Vargas, R., &amp; Díaz-Granados, M. (1998). Curvas sintéticas regionalizadas de intensidad-duración-frecuencia para Colombia. <em>XVIII Congreso Latinoamericano de Hidráulica</em>, Oaxaca, México.</li>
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
    def _render_subbasins_rain_html(
        subbasins_summary: Optional[list[dict]],
        freq_payload: Optional[dict],
    ) -> str:
        if not subbasins_summary:
            return ""
        bq = (freq_payload or {}).get("basin_quantiles_24h_mm") or {}
        p10 = float(bq.get("10") or 0.0)
        p100 = float(bq.get("100") or 0.0)
        srcs = sorted({str(sb.get("rain_source") or "Uniforme") for sb in subbasins_summary})
        rows = []
        for sb in subbasins_summary:
            rf_map = sb.get("rain_factor_by_tr") or {}
            fp_rep = float(sb.get("rain_factor", 1.0) or 1.0)
            fp10 = float(rf_map.get("10", fp_rep))
            fp100 = float(rf_map.get("100", fp_rep))
            p10_l = f"{p10 * fp10:.1f}" if p10 > 0 else "—"
            p100_l = f"{p100 * fp100:.1f}" if p100 > 0 else "—"
            rows.append(
                "<tr>"
                f"<td><strong>{escape(str(sb.get('id', '')))}</strong></td>"
                f'<td class="num">{float(sb.get("area_km2", 0.0)):.4f}</td>'
                f'<td class="num">{float(sb.get("area_pct", 0.0)):.1f}%</td>'
                f'<td class="num">{float(sb.get("z_mean_m", 0.0)):.0f}</td>'
                f"<td>{escape(str(sb.get('stations_summary') or 'Uniforme'))}</td>"
                f"<td>{escape(str(sb.get('rain_source') or 'Uniforme'))}</td>"
                f'<td class="num">{fp_rep:.3f}</td>'
                f'<td class="num">{p10_l}</td>'
                f'<td class="num">{p100_l}</td>'
                "</tr>"
            )
        return (
            "<h3>Distribución pluviométrica local por subcuenca (Modo Semi-distribuido)</h3>"
            '<p class="prose">Siguiendo el esquema de pesos pluviométricos por subcuenca (<em>Gage Weights / Gridded</em> '
            "de HEC-HMS), no se repite el QA/QC ni el ajuste de frecuencias de cada estación individual; en su lugar, "
            "se recalculan los pesos locales de los polígonos de Thiessen post-QC (o el promedio zonal sobre las isoyetas "
            "IDW/RBF cuando existen &ge; 3 estaciones) para cada subcuenca y periodo de retorno "
            f"(fuente aplicada: <strong>{escape(', '.join(srcs))}</strong>). Los factores locales <i>f</i><sub>P</sub> "
            "se normalizan por área para conservar exactamente la lámina areal de diseño de la cuenca madre "
            "(&Sigma; (<i>A</i><sub>i</sub>/<i>A</i><sub>tot</sub>)&middot;<i>f</i><sub>P,i</sub> = 1.000, respetando el FRA OMM-168).</p>"
            '<div class="table-wrap"><table class="compact-table"><thead><tr>'
            "<th>Subcuenca</th><th class=\"num\">Área (km²)</th><th class=\"num\">%</th>"
            "<th class=\"num\"><i>Z</i><sub>med</sub> (m)</th><th>Estaciones (pesos locales)</th>"
            "<th>Fuente lluvia</th><th class=\"num\">Factor <i>f</i><sub>P</sub></th>"
            "<th class=\"num\"><i>P</i><sub>24h</sub>(10) (mm)</th><th class=\"num\"><i>P</i><sub>24h</sub>(100) (mm)</th>"
            "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>"
        )

    @classmethod
    def write_report(
        cls,
        output_html_path: str | Path,
        *,
        basin_name: str,
        stations_payload: Optional[dict] = None,
        qc_payload: Optional[dict] = None,
        freq_payload: Optional[dict] = None,
        ams_by_station: Optional[dict[str, list[dict]]] = None,
        map_figures: Optional[dict] = None,
        subbasins_summary: Optional[list[dict]] = None,
    ) -> str:
        out = Path(output_html_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        html = cls.render_html(
            basin_name=basin_name,
            stations_payload=stations_payload,
            qc_payload=qc_payload,
            freq_payload=freq_payload,
            ams_by_station=ams_by_station,
            map_figures=map_figures,
            subbasins_summary=subbasins_summary,
        )
        out.write_text(html, encoding="utf-8")
        return out.as_posix()
