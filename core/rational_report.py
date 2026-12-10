# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Generador de Informe HTML de Caudales por el Método Racional: HydroTorrens
 Archivo: core/rational_report.py

 Construye un informe técnico-científico HTML5 autocontenido (Modo Read,
 gráficos 300 DPI en base64, paleta Okabe-Ito accesible, tokens exclusivos
 en :root, tabular-nums, impresión @media print, 0 FAIL en auditoría static):
   1. Resumen ejecutivo (KPIs + dictamen de validez física INVIAS/Chow).
   2. Coeficiente de escorrentía C(Tr) (Suárez, 2001) y cruce CLC × Pendiente.
   3. Tiempo de concentración (criterio de diseño) e intensidades IDF.
   4. Caudales pico Q(Tr), comparativo dual IDF, sensibilidad a Tc e
      hidrogramas triangulares racionales.
   5. Interpretación hidrológica y recomendaciones de diseño (INVIAS / RAS).
   6. Referencias bibliográficas verificadas.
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

from .report_math import (
    MAP_LIGHTBOX_HTML,
    MAP_PLATE_CSS,
    MATH_CSS,
    format_math_html,
    render_map_plate_html,
)
from .i18n import localize_matplotlib_figure, localize_report_html
from .runoff_coefficient import SUAREZ_BASE_TRS
from .unit_hydrographs import select_design_discharge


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


def _plot_runoff_c_b64(result: dict) -> Optional[str]:
    c_map = result.get("c_by_tr") or {}
    if not c_map:
        return None
    trs = sorted(int(k) for k in c_map)
    cs = [float(c_map[str(t)]) for t in trs]
    tab_x = [t for t in trs if t in SUAREZ_BASE_TRS]
    tab_y = [float(c_map[str(t)]) for t in tab_x]
    int_x = [t for t in trs if t not in SUAREZ_BASE_TRS]
    int_y = [float(c_map[str(t)]) for t in int_x]

    rc = result.get("runoff_c_summary") or {}
    breakdown = (rc.get("breakdown") or [])[:8]

    fig = Figure(figsize=(9.2, 3.5) if breakdown else (6.6, 3.3), tight_layout=True)
    ax1 = fig.add_subplot(121 if breakdown else 111)
    ax1.plot(trs, cs, "-", color="#0072b2", linewidth=1.8, label="C ponderado cuenca")
    if tab_x:
        ax1.scatter(tab_x, tab_y, s=36, color="#0072b2", edgecolor="#0f172a", zorder=5, label="Tabulados (Suárez, 2001)")
    if int_x:
        ax1.scatter(int_x, int_y, s=36, marker="s", color="#e69f00", edgecolor="#0f172a", zorder=5, label="Interpolados ln(Tr)")
    for tx, ty in zip(trs, cs):
        if tx in (2, 10, 50, 100, 500):
            ax1.annotate(f"{ty:.2f}", (tx, ty), xytext=(0, 6), textcoords="offset points", ha="center", fontsize=7.1, color="#0f172a")
    ax1.set_xscale("log")
    ax1.set_xlabel("Periodo de retorno Tr (años)", fontsize=8.3)
    ax1.set_ylabel("Coeficiente de escorrentía C", fontsize=8.3)
    ax1.set_title("Variación de C compuesto con el periodo de retorno", fontsize=9.0)
    ax1.set_ylim(max(0.0, min(cs) - 0.08), min(1.05, max(cs) + 0.10))
    ax1.tick_params(labelsize=7.8)
    ax1.grid(True, which="both", linestyle="--", alpha=0.30)
    ax1.legend(loc="lower right", fontsize=7.0)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    if breakdown:
        ax2 = fig.add_subplot(122)
        lbls = [
            f"{b['code']} ({b['slope_class']})" if len(str(b.get("name", ""))) > 18
            else f"{b['code']} {b['name'][:16]} ({b['slope_class']})"
            for b in breakdown
        ][::-1]
        c10s = [float((b.get("c_by_tr") or {}).get("10", 0.0)) for b in breakdown][::-1]
        pcts = [float(b.get("percent", 0.0)) for b in breakdown][::-1]
        bars = ax2.barh(lbls, c10s, color="#009e73", edgecolor="#0f172a", linewidth=0.4, alpha=0.86)
        for bar, cv, pv in zip(bars, c10s, pcts):
            ax2.text(
                bar.get_width() + 0.015,
                bar.get_y() + bar.get_height() / 2.0,
                f"C={cv:.2f} ({pv:.1f}%)",
                va="center",
                fontsize=7.2,
                color="#0f172a",
            )
        ax2.set_xlim(0.0, min(1.25, max(c10s) * 1.32 if c10s else 1.0))
        ax2.set_xlabel("Coeficiente C (Tr = 10 años)", fontsize=8.3)
        ax2.set_title("C por unidad Cobertura CLC × Pendiente", fontsize=9.0)
        ax2.tick_params(labelsize=7.3)
        ax2.grid(axis="x", linestyle="--", alpha=0.30)
        ax2.spines["top"].set_visible(False)
        ax2.spines["right"].set_visible(False)

    return _fig_to_b64(fig)


def _plot_discharge_curve_b64(result: dict) -> Optional[str]:
    p_rows = result.get("primary_rows") or []
    if not p_rows:
        return None
    s_rows = result.get("secondary_rows") or []

    trs = [r["tr"] for r in p_rows]
    qp = [r["q_m3s"] for r in p_rows]
    bz_pts = [(r["tr"], r["q_bz_m3s"]) for r in p_rows if r.get("q_bz_m3s") is not None]
    emp_pts = [(r["tr"], r["q_emp_m3s"]) for r in p_rows if r.get("q_emp_m3s") is not None]

    fig = Figure(figsize=(7.2, 3.7), tight_layout=True)
    ax = fig.add_subplot(111)
    ax.plot(trs, qp, "o-", color="#0072b2", linewidth=2.0, markersize=4.5, label=f"Racional ({result['primary_method_label']})")
    for t_v, q_v in zip(trs, qp):
        if t_v in (2, 10, 25, 50, 100, 500):
            ax.annotate(f"{q_v:.2f}", (t_v, q_v), xytext=(0, 6), textcoords="offset points", ha="center", fontsize=7.2, color="#0072b2", fontweight="bold")

    if s_rows:
        ax.plot(
            [r["tr"] for r in s_rows],
            [r["q_m3s"] for r in s_rows],
            "s--",
            color="#d55e00",
            linewidth=1.6,
            markersize=3.8,
            label=f"Racional comp. ({result['secondary_method_label']})",
        )
    if bz_pts and float(result.get("area_km2", 0.0)) <= 10.0:
        ax.plot(
            [p[0] for p in bz_pts],
            [p[1] for p in bz_pts],
            "^-.",
            color="#009e73",
            linewidth=1.6,
            markersize=3.8,
            label=f"Bürkli-Ziegler (S={result.get('mean_slope_pct', 0):.1f}%)",
        )
    uh = result.get("unit_hydrographs") or {}
    if uh.get("enabled") and uh.get("peak_rows"):
        pr = uh["peak_rows"]
        tu = [r["tr"] for r in pr]
        ax.plot(tu, [r["q_clark_m3s"] for r in pr], "s-", color="#0e2841", linewidth=2.2, markersize=4.4, label="HU Clark (HEC-HMS)")
        ax.plot(tu, [r["q_snyder_m3s"] for r in pr], "^--", color="#009e73", linewidth=1.8, markersize=4.0, label="HU Snyder (USACE)")
        prf_u = ((uh.get("unit_hydrographs") or {}).get("scs_uh") or {}).get("prf", 484)
        ax.plot(tu, [r["q_scs_m3s"] for r in pr], "P-.", color="#e69f00", linewidth=1.8, markersize=4.2, label=f"HU SCS (PRF={prf_u})")
    if emp_pts and not (uh.get("enabled") and float(result.get("area_km2", 0.0)) > 25.0):
        ax.plot(
            [p[0] for p in emp_pts],
            [p[1] for p in emp_pts],
            "D:",
            color="#cc79a7",
            linewidth=1.5,
            markersize=3.4,
            label=f"Empírico orden mag. (P10={result.get('p10_24h_mm', 0):.1f} mm)",
        )

    ax.set_xscale("log")
    ax.set_xlabel("Periodo de retorno Tr (años)", fontsize=8.4)
    ax.set_ylabel("Caudal pico de diseño Q (m³/s)", fontsize=8.4)
    ttl_m = "Comparativo Multimétodo de Caudales Pico" if uh.get("enabled") else "Comparativo de Caudales Pico — Racional, Bürkli-Ziegler y Empírico"
    ax.set_title(f"{ttl_m} (A = {result['area_km2']:.3f} km², Tc = {result['tc_min']:.1f} min)", fontsize=8.8)
    ax.tick_params(labelsize=7.9)
    ax.grid(True, which="both", linestyle="--", alpha=0.32)
    ax.legend(loc="upper left", fontsize=7.0)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


def _plot_tc_sensitivity_b64(result: dict) -> Optional[str]:
    sens = result.get("tc_sensitivity_q100") or []
    if not sens:
        return None
    ordered = sorted(sens, key=lambda x: x["q100_m3s"])
    names = [f"{s['method']} ({s['tc_min']:.1f} m)" for s in ordered]
    vals = [float(s["q100_m3s"]) for s in ordered]
    in_dom = [bool(s.get("in_domain", True)) for s in ordered]
    q100_user = (result.get("q_by_tr_primary") or {}).get("100")

    fig = Figure(figsize=(6.8, max(2.8, 0.34 * len(ordered) + 1.0)), tight_layout=True)
    ax = fig.add_subplot(111)
    colors = ["#0072b2" if ok else "#94a3b8" for ok in in_dom]
    bars = ax.barh(names, vals, color=colors, edgecolor="#0f172a", linewidth=0.4, alpha=0.88)
    for bar, ok in zip(bars, in_dom):
        if not ok:
            bar.set_hatch("//")
    max_v = max(vals + ([float(q100_user)] if q100_user else [])) or 1.0
    for bar, val in zip(bars, vals):
        ax.text(bar.get_width() + max_v * 0.015, bar.get_y() + bar.get_height() / 2.0, f"{val:.2f} m³/s", va="center", fontsize=7.4, color="#0f172a")
    if q100_user is not None:
        ax.axvline(float(q100_user), color="#d55e00", linestyle="--", linewidth=1.5, label=f"Diseño elegido (Tc={result['tc_min']:.1f} min → {float(q100_user):.2f} m³/s)")
        ax.legend(loc="lower right", fontsize=7.3)
    ax.set_xlim(0.0, max_v * 1.25)
    ax.set_xlabel("Caudal pico Q100 (m³/s) — (* rayado = método Tc fuera de dominio)", fontsize=8.1)
    ax.set_title("Sensibilidad de Q(Tr = 100 años) frente a la selección de Tc", fontsize=9.1)
    ax.tick_params(labelsize=7.6)
    ax.grid(axis="x", linestyle="--", alpha=0.30)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


def _plot_triangular_hydrographs_b64(result: dict) -> Optional[str]:
    p_rows = result.get("primary_rows") or []
    tc = float(result.get("tc_min") or 0.0)
    if not p_rows or tc <= 0.0:
        return None
    sel_trs = (2, 10, 25, 50, 100)
    by_tr = {r["tr"]: r for r in p_rows}
    palette = ("#56b4e9", "#009e73", "#e69f00", "#0072b2", "#d55e00")

    fig = Figure(figsize=(6.8, 3.2), tight_layout=True)
    ax = fig.add_subplot(111)
    for tr, col in zip(sel_trs, palette):
        if tr in by_tr:
            qp = float(by_tr[tr]["q_m3s"])
            ax.plot([0.0, tc, 2.0 * tc], [0.0, qp, 0.0], linewidth=1.8, color=col, label=f"Tr={tr} años (Qp={qp:.2f} m³/s)")
            ax.fill_between([0.0, tc, 2.0 * tc], [0.0, qp, 0.0], alpha=0.06, color=col)
    ax.axvline(tc, color="#64748b", linestyle=":", linewidth=1.1, label=f"Tiempo al pico tp = Tc = {tc:.1f} min")
    ax.set_xlabel("Tiempo t (min)", fontsize=8.3)
    ax.set_ylabel("Caudal Q (m³/s)", fontsize=8.3)
    ax.set_title("Hidrogramas triangulares del Método Racional (base tb = 2·Tc)", fontsize=9.1)
    ax.set_xlim(0.0, 2.05 * tc)
    ax.set_ylim(bottom=0.0)
    ax.tick_params(labelsize=7.8)
    ax.grid(True, linestyle="--", alpha=0.30)
    ax.legend(loc="upper right", fontsize=7.3)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


def _plot_unit_hydrographs_b64(uh: Optional[dict]) -> Optional[str]:
    if not uh or not uh.get("enabled"):
        return None
    uhs = uh.get("unit_hydrographs") or {}
    if not uhs:
        return None
    fig = Figure(figsize=(7.2, 3.3), tight_layout=True)
    ax = fig.add_subplot(111)
    for key, col, ls in (("clark_uh", "#0072b2", "-"), ("snyder_uh", "#d55e00", "--"), ("scs_uh", "#009e73", "-.")):
        u = uhs.get(key)
        if u:
            ax.plot(
                [t / 60.0 for t in u["times_min"]],
                u["ordinates_m3s_per_mm"],
                ls,
                color=col,
                linewidth=2.0,
                label=f"{u['label']} (qp={u['qp_m3s_per_mm']:.3f} m³/s/mm, Tp={u['tp_min']/60.0:.2f} h)",
            )
    ax.set_xlabel("Tiempo (h)", fontsize=8.3)
    ax.set_ylabel("Caudal unitario U (m³/s por mm de Pe)", fontsize=8.3)
    ax.set_title(f"Hidrogramas Unitarios Sintéticos (1 mm · Δt = {uh.get('dt_min', 0):.0f} min)", fontsize=9.1)
    ax.set_ylim(bottom=0.0)
    ax.tick_params(labelsize=7.8)
    ax.grid(True, linestyle="--", alpha=0.30)
    ax.legend(loc="upper right", fontsize=7.0)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


def _plot_design_hyetograph_b64(uh: Optional[dict]) -> Optional[str]:
    """Gráfico dedicado de Hietograma de Diseño de la Cuenca (P total vs Pe SCS-CN y curva acumulada, 300 DPI)."""
    if not uh or not uh.get("enabled"):
        return None
    by_tr = uh.get("hydrographs_by_tr") or {}
    target_trs = [t for t in ("10", "50", "100") if t in by_tr]
    if not target_trs:
        target_trs = list(by_tr.keys())[:3]
    if not target_trs:
        return None

    n_cols = len(target_trs)
    fig = Figure(figsize=(9.8, 3.25))
    gs = fig.add_gridspec(1, n_cols, wspace=0.34, left=0.07, right=0.93, top=0.84, bottom=0.17)

    for col_i, tr_s in enumerate(target_trs):
        entry = by_tr[tr_s]
        hy = entry["hyetograph"]
        lo = entry["losses"]
        h_clk = entry["clark_uh"]
        dt_h = float(hy["dt_min"]) / 60.0
        t_mid = [(t - 0.5 * float(hy["dt_min"])) / 60.0 for t in hy["times_min"]]
        t_end = [t / 60.0 for t in hy["times_min"]]
        p_mm = list(hy["precip_mm"])
        pe_mm = list(lo["pe_mm"])
        w_b = max(0.03, dt_h * 0.86)

        ax = fig.add_subplot(gs[0, col_i])
        ax.bar(
            t_mid, p_mm, width=w_b, color="#bae6fd", edgecolor="#0284c7",
            linewidth=0.45, label="P total (mm)",
        )
        ax.bar(
            t_mid, pe_mm, width=w_b, color="#0072b2", edgecolor="#0e2841",
            linewidth=0.45, alpha=0.92, label="Pe efectiva (mm)",
        )
        tc_pe_h = float(h_clk.get("t_centroid_pe_min", 0.0)) / 60.0
        if tc_pe_h > 0:
            ax.axvline(tc_pe_h, color="#d55e00", linestyle=":", linewidth=1.1, label=f"Centroide ({tc_pe_h:.2f} h)")

        ax.set_title(
            f"Tr = {tr_s} a · P={lo['total_precip_mm']:.1f}, Pe={lo['total_pe_mm']:.1f} mm",
            fontsize=8.0,
        )
        ax.set_xlabel(f"Tiempo (h) · D={hy['duration_min']/60.0:.1f} h", fontsize=7.4)
        if col_i == 0:
            ax.set_ylabel("Lámina por bloque (mm)", fontsize=7.5)
        ax.tick_params(labelsize=6.9)
        ax.grid(axis="y", linestyle="--", alpha=0.28)
        ax.spines["top"].set_visible(False)

        ax2 = ax.twinx()
        p_cum = np.cumsum(p_mm)
        pe_cum = np.cumsum(pe_mm)
        ax2.plot(t_end, p_cum, "--", color="#475569", linewidth=1.1, label="P acum.")
        ax2.plot(t_end, pe_cum, "-", color="#009e73", linewidth=1.25, label="Pe acum.")
        if col_i == n_cols - 1:
            ax2.set_ylabel("Acumulada (mm)", fontsize=7.3, color="#334155")
        ax2.tick_params(labelsize=6.7)
        ax2.spines["top"].set_visible(False)

        if col_i == 0:
            h1, l1 = ax.get_legend_handles_labels()
            h2, l2 = ax2.get_legend_handles_labels()
            ax.legend(h1 + h2, l1 + l2, loc="upper left", fontsize=5.8, framealpha=0.88)

    fig.suptitle(
        f"Hietograma de Diseño de la Cuenca (Bloques Alternos + Pérdidas SCS-CN · CN={uh.get('cn_effective', 0):.1f}, Δt={uh.get('dt_min', 0):.0f} min)",
        fontsize=8.8,
        fontweight="bold",
        y=0.97,
    )
    return _fig_to_b64(fig)


def _plot_flood_hydrographs_panel_b64(uh: Optional[dict]) -> Optional[str]:
    """Panel compacto estilo HEC-HMS (2 filas × 3 Tr a 300 DPI): hietograma P(t)/Pe(t) invertido arriba y Q(t) abajo."""
    if not uh or not uh.get("enabled"):
        return None
    by_tr = uh.get("hydrographs_by_tr") or {}
    target_trs = [t for t in ("10", "50", "100") if t in by_tr]
    if not target_trs:
        target_trs = list(by_tr.keys())[:3]
    if not target_trs:
        return None

    n_cols = len(target_trs)
    fig = Figure(figsize=(9.8, 4.1))
    gs = fig.add_gridspec(2, n_cols, height_ratios=[1.0, 2.65], hspace=0.08, wspace=0.22, left=0.07, right=0.98, top=0.90, bottom=0.12)

    for col_i, tr_s in enumerate(target_trs):
        entry = by_tr[tr_s]
        h_clk = entry["clark_uh"]
        h_sny = entry["snyder_uh"]
        h_scs = entry["scs_uh"]
        hy = entry["hyetograph"]
        lo = entry["losses"]

        # Recortar el eje X donde todos los hidrogramas caen por debajo del 2 % del pico máximo
        max_q = max(h_clk["q_peak_m3s"], h_sny["q_peak_m3s"], h_scs["q_peak_m3s"], 1e-6)
        t_cut_h = max(hy["duration_min"] / 60.0 * 1.35, 2.0)
        for hh in (h_clk, h_sny, h_scs):
            qs_a = hh["q_m3s"]
            ts_a = hh["times_min"]
            pk_i = int(max(range(len(qs_a)), key=lambda i: qs_a[i])) if qs_a else 0
            for j in range(len(qs_a) - 1, pk_i, -1):
                if qs_a[j] >= 0.02 * max_q:
                    t_cut_h = max(t_cut_h, ts_a[j] / 60.0 * 1.08)
                    break

        ax_hy = fig.add_subplot(gs[0, col_i])
        ax_q = fig.add_subplot(gs[1, col_i], sharex=ax_hy)

        # Panel superior: barras bien visibles de P total (gris) y Pe efectiva (azul hidráulico)
        t_hy = [(t - 0.5 * float(hy["dt_min"])) / 60.0 for t in hy["times_min"]]
        w_b = max(0.08, float(hy["dt_min"]) / 60.0 * 0.88)
        ax_hy.bar(t_hy, hy["precip_mm"], width=w_b, color="#cbd5e1", edgecolor="#94a3b8", linewidth=0.35, label="P total")
        ax_hy.bar(t_hy, lo["pe_mm"], width=w_b, color="#0284c7", edgecolor="#0369a1", linewidth=0.4, alpha=0.92, label="Pe efectiva")
        ax_hy.invert_yaxis()
        ax_hy.set_title(f"Tr = {tr_s} años (P={lo['total_precip_mm']:.0f} · Pe={lo['total_pe_mm']:.1f} mm)", fontsize=8.1)
        if col_i == 0:
            ax_hy.set_ylabel("Lluvia (mm)", fontsize=7.4, color="#0369a1")
        ax_hy.tick_params(axis="x", labelbottom=False)
        ax_hy.tick_params(axis="y", labelsize=6.8)
        ax_hy.grid(axis="y", linestyle="--", alpha=0.25)
        ax_hy.spines["top"].set_visible(False)
        ax_hy.spines["right"].set_visible(False)
        if col_i == n_cols - 1:
            ax_hy.legend(loc="lower right", fontsize=6.0)

        tc_pe_h = float(h_clk.get("t_centroid_pe_min", 0.0)) / 60.0
        if tc_pe_h > 0:
            ax_hy.axvline(tc_pe_h, color="#0f172a", linestyle=":", linewidth=1.0)
            ax_q.axvline(tc_pe_h, color="#0f172a", linestyle=":", linewidth=1.0, label=f"Centroide Pe ({tc_pe_h:.1f} h)")

        # Panel inferior: hidrogramas de crecida Q(t)
        ax_q.plot([t / 60.0 for t in h_clk["times_min"]], h_clk["q_m3s"], "-", color="#0072b2", linewidth=1.9, label=f"Clark ({h_clk['q_peak_m3s']:.1f})")
        ax_q.plot([t / 60.0 for t in h_sny["times_min"]], h_sny["q_m3s"], "--", color="#d55e00", linewidth=1.6, label=f"Snyder ({h_sny['q_peak_m3s']:.1f})")
        ax_q.plot([t / 60.0 for t in h_scs["times_min"]], h_scs["q_m3s"], "-.", color="#009e73", linewidth=1.6, label=f"SCS ({h_scs['q_peak_m3s']:.1f})")
        ax_q.set_xlim(0.0, t_cut_h)
        ax_q.set_ylim(bottom=0.0)
        ax_q.set_xlabel("Tiempo (h)", fontsize=7.6)
        if col_i == 0:
            ax_q.set_ylabel("Caudal Q (m³/s)", fontsize=7.8)
        ax_q.tick_params(labelsize=7.0)
        ax_q.grid(True, linestyle="--", alpha=0.28)
        ax_q.legend(loc="upper right", fontsize=6.2)
        ax_q.spines["top"].set_visible(False)
        ax_q.spines["right"].set_visible(False)

    return _fig_to_b64(fig)


def _plot_mixed_composite_panel_b64(uh: Optional[dict]) -> Optional[str]:
    """Panel 300 DPI de Hidrograma Compuesto Mixto (Q_natural + Q_urbano = Q_total) para Tr = 10, 50 y 100 años."""
    mix = (uh or {}).get("mixed_composite") or {}
    if not mix.get("enabled"):
        return None
    by_tr = mix.get("hydrographs_by_tr") or {}
    target_trs = [t for t in ("10", "50", "100") if t in by_tr]
    if not target_trs:
        target_trs = list(by_tr.keys())[:3]
    if not target_trs:
        return None

    n_cols = len(target_trs)
    fig = Figure(figsize=(9.8, 3.2))
    gs = fig.add_gridspec(1, n_cols, wspace=0.24, left=0.07, right=0.98, top=0.82, bottom=0.17)

    for col_i, tr_s in enumerate(target_trs):
        ent = by_tr[tr_s]
        t_h = [t / 60.0 for t in ent["times_min"]]
        q_tot = ent["q_total_m3s"]
        q_nat = ent["q_natural_m3s"]
        q_urb = ent["q_urban_m3s"]
        max_q = max(float(ent.get("q_peak_total_m3s") or 0.0), 1e-6)
        t_cut_h = max(float(mix.get("storm_duration_min", 180.0)) / 60.0 * 1.35, 1.5)
        pk_i = int(max(range(len(q_tot)), key=lambda i: q_tot[i])) if q_tot else 0
        for j in range(len(q_tot) - 1, pk_i, -1):
            if q_tot[j] >= 0.02 * max_q:
                t_cut_h = max(t_cut_h, t_h[j] * 1.08)
                break

        ax = fig.add_subplot(gs[0, col_i])
        ax.plot(t_h, q_tot, "-", color="#0072b2", linewidth=2.0, label=f"Q total ({ent['q_peak_total_m3s']:.2f})")
        ax.fill_between(t_h, q_tot, alpha=0.08, color="#0072b2")
        ax.plot(t_h, q_nat, "--", color="#009e73", linewidth=1.55, label=f"Q natural ({ent['q_peak_natural_m3s']:.2f})")
        ax.plot(t_h, q_urb, "-.", color="#d55e00", linewidth=1.55, label=f"Q urbano ({ent['q_peak_urban_m3s']:.2f})")
        if ent.get("is_bimodal") and len(ent.get("peaks") or []) >= 2:
            pks = ent["peaks"][:2]
            ax.scatter([p["t_min"] / 60.0 for p in pks], [p["q_m3s"] for p in pks], s=26, color="#0f172a", zorder=5)
        bm_tag = " · Bimodal" if ent.get("is_bimodal") else ""
        ax.set_title(f"Tr = {tr_s} años{bm_tag}", fontsize=8.1)
        ax.set_xlim(0.0, t_cut_h)
        ax.set_ylim(bottom=0.0)
        ax.set_xlabel("Tiempo (h)", fontsize=7.5)
        if col_i == 0:
            ax.set_ylabel("Caudal Q (m³/s)", fontsize=7.6)
        ax.tick_params(labelsize=6.9)
        ax.grid(True, linestyle="--", alpha=0.28)
        ax.legend(loc="upper right", fontsize=6.0)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    fig.suptitle(
        f"Hidrograma Compuesto Mixto (Urbano {mix['urban_pct']:.1f}% CN={mix['cn_urban_amc2']:.0f} + "
        f"Natural {mix['natural_pct']:.1f}% CN={mix['cn_natural_amc2']:.0f} · Δt_cauce={mix['lag_channel_min']:.1f} min)",
        fontsize=8.6,
        fontweight="bold",
        y=0.96,
    )
    return _fig_to_b64(fig)


class RationalReportBuilder:
    """Genera el informe técnico-científico HTML autocontenido del Método Racional."""

    @classmethod
    def render_html(
        cls,
        result: dict,
        *,
        basin_name: str = "Cuenca Delimitada",
        author: str = "Ing. Edison Osvaldo Olaya Cortés",
        map_figures: Optional[dict] = None,
    ) -> str:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        maps = map_figures or {}
        map_synthesis_html = render_map_plate_html(maps.get("design_synthesis"))
        lightbox_html = MAP_LIGHTBOX_HTML if map_synthesis_html else ""
        p_rows = result.get("primary_rows") or []
        s_rows = result.get("secondary_rows") or []
        s_by_tr = {r["tr"]: r for r in s_rows}
        q_map = result.get("q_by_tr_primary") or {}
        c_map = result.get("c_by_tr") or {}
        dom = result.get("domain_check") or {}
        rc = result.get("runoff_c_summary") or {}

        fig_c = _plot_runoff_c_b64(result)
        fig_q = _plot_discharge_curve_b64(result)
        fig_sens = _plot_tc_sensitivity_b64(result)
        fig_hyd = _plot_triangular_hydrographs_b64(result)
        uh = result.get("unit_hydrographs") or {}
        has_uh = bool(uh.get("enabled") and uh.get("peak_rows"))
        fig_hyet = _plot_design_hyetograph_b64(uh) if has_uh else None
        fig_uh = _plot_unit_hydrographs_b64(uh) if has_uh else None
        fig_flood = _plot_flood_hydrographs_panel_b64(uh) if has_uh else None

        def _img(b64: Optional[str], alt: str, cap: str, wide: bool = False) -> str:
            if not b64:
                return ""
            c_cls = "fig-block fig-wide" if wide else "fig-block"
            return (
                f'<figure class="{c_cls}">'
                f'<img src="data:image/png;base64,{b64}" alt="{escape(alt)}">'
                f"<figcaption>{format_math_html(cap)}</figcaption></figure>"
            )

        area_km2 = float(result["area_km2"])
        sel = select_design_discharge(
            area_km2=area_km2,
            uh_result=uh if has_uh else None,
            rational_result=result,
        )
        use_uh_primary = (sel.get("domain_regime") == "CUENCA_MAYOR_HU")
        discarded_direct = bool(sel.get("discarded_direct_methods", False))

        dom_status = str(dom.get("status", "OPTIMO")).upper()
        badge_cls = "badge-ok" if dom_status == "OPTIMO" else ("badge-warn" if dom_status == "CAUTELA" else "badge-err")

        # Tabla C ponderado por Tr
        trs_c = sorted(int(k) for k in c_map)
        c_hdr = "".join(
            f'<th class="num"><i>T</i><sub>r</sub>={t}{"" if t in SUAREZ_BASE_TRS else "*"}</th>' for t in trs_c
        )
        c_vals = "".join(f'<td class="num">{float(c_map[str(t)]):.3f}</td>' for t in trs_c)
        c_tr_tbl = (
            "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
            f"<th>Parámetro</th>{c_hdr}</tr></thead>"
            f"<tbody><tr class=\"row-highlight\"><td><strong><i>C</i> ponderado cuenca</strong></td>{c_vals}</tr></tbody>"
            "</table></div>"
            "<p class=\"table-note\">* Periodos marcados con asterisco fueron interpolados en escala semilogarítmica "
            "ln(<i>T</i><sub>r</sub>) a partir de los 7 periodos base de Suárez (2001). En la fila "
            "«Bosque · &gt;7 % · <i>T</i><sub>r</sub> = 25 años» se aplicó la corrección documentada 0.45 "
            "(Chow et al., 1988, Tabla 15.1.1) frente a la errata 0.40 para preservar monotonicidad.</p>"
        )

        # Tabla detalle CLC × Pendiente
        breakdown = rc.get("breakdown") or []
        bd_rows = []
        for b in breakdown:
            cb = b.get("c_by_tr") or {}
            bd_rows.append(
                "<tr>"
                f"<td>{escape(str(b.get('code', '')))}</td>"
                f"<td>{escape(str(b.get('name', '')))}</td>"
                f"<td>{escape(str(b.get('suarez_label', '')))}</td>"
                f"<td>{escape(str(b.get('slope_class', '')))}</td>"
                f"<td class=\"num\">{_fmt(b.get('area_km2'), '{:.4f}')}</td>"
                f"<td class=\"num\">{_fmt(b.get('percent'), '{:.2f}')}%</td>"
                f"<td class=\"num\">{_fmt(cb.get('2'), '{:.3f}')}</td>"
                f"<td class=\"num\">{_fmt(cb.get('10'), '{:.3f}')}</td>"
                f"<td class=\"num\">{_fmt(cb.get('50'), '{:.3f}')}</td>"
                f"<td class=\"num\">{_fmt(cb.get('100'), '{:.3f}')}</td>"
                "</tr>"
            )
        bd_tbl = (
            "<h3>Desglose espacial Cobertura CLC × Pendiente (0–7 % vs. &gt; 7 %)</h3>"
            "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
            "<th>CLC</th><th>Cobertura</th><th>Categoría Suárez (2001)</th><th>Pendiente</th>"
            "<th class=\"num\">Área (km²)</th><th class=\"num\">% Cuenca</th>"
            "<th class=\"num\">C(2)</th><th class=\"num\">C(10)</th>"
            "<th class=\"num\">C(50)</th><th class=\"num\">C(100)</th>"
            "</tr></thead><tbody>" + "".join(bd_rows) + "</tbody></table></div>"
            if bd_rows
            else ""
        )

        # Tabla maestra de caudales (Racional + Bürkli-Ziegler + Empírico + comparativo dual IDF)
        has_sec = bool(s_rows)
        has_bz = any(r.get("q_bz_m3s") is not None for r in p_rows)
        has_emp = any(r.get("q_emp_m3s") is not None for r in p_rows)
        q_trs_html = []
        for r in p_rows:
            tr = r["tr"]
            r_cls = ' class="row-highlight"' if tr in (10, 50, 100) else ""
            bz_cell = f'<td class="num">{_fmt(r.get("q_bz_m3s"), "{:.3f}")}</td>' if has_bz else ""
            emp_cell = f'<td class="num">{_fmt(r.get("q_emp_m3s"), "{:.3f}")}</td>' if has_emp else ""
            sec_cells = ""
            if has_sec:
                sr = s_by_tr.get(tr)
                if sr and sr["q_m3s"] > 0:
                    diff_p = (r["q_m3s"] - sr["q_m3s"]) / sr["q_m3s"] * 100.0
                    sec_cells = (
                        f'<td class="num">{sr["q_m3s"]:.3f}</td>'
                        f'<td class="num">{diff_p:+.1f}%</td>'
                    )
                else:
                    sec_cells = '<td class="num">—</td><td class="num">—</td>'
            q_trs_html.append(
                f"<tr{r_cls}>"
                f"<td class=\"num\"><strong>{tr}</strong></td>"
                f"<td class=\"num\">{r['c']:.3f}</td>"
                f"<td class=\"num\">{r['i_mm_h']:.2f}</td>"
                f"<td class=\"num\"><strong>{r['q_m3s']:.3f}</strong></td>"
                f"<td class=\"num\">{r['q_ls']:.1f}</td>"
                f"{bz_cell}{emp_cell}"
                f"<td class=\"num\">{r['qs_m3s_km2']:.2f}</td>"
                f"<td class=\"num\">{r['volume_m3']:.0f}</td>"
                f"{sec_cells}"
                "</tr>"
            )

        bz_hdr = '<th class="num"><i>Q</i> Bürkli-Z. (m³/s)</th>' if has_bz else ""
        emp_hdr = '<th class="num"><i>Q</i> Empírico (m³/s)</th>' if has_emp else ""
        sec_hdr = (
            '<th class="num"><i>Q</i> Rac. Comp. (m³/s)</th><th class="num">&Delta;%</th>'
            if has_sec
            else ""
        )
        q_table_html = (
            "<div class=\"table-wrap\"><table><thead><tr>"
            "<th class=\"num\"><i>T</i><sub>r</sub> (años)</th><th class=\"num\"><i>C</i>(<i>T</i><sub>r</sub>)</th>"
            "<th class=\"num\"><i>i</i> (mm/h)</th><th class=\"num\"><i>Q</i> Racional (m³/s)</th>"
            f"<th class=\"num\"><i>Q</i> Rac. (L/s)</th>{bz_hdr}{emp_hdr}"
            "<th class=\"num\"><i>q</i><sub>s</sub> (m³/s/km²)</th><th class=\"num\">Vol. (m³)</th>"
            f"{sec_hdr}</tr></thead><tbody>{''.join(q_trs_html)}</tbody></table></div>"
        )

        # Narrativa hidrológica verificable y selección de caudal de diseño
        q10 = q_map.get("10")
        q50 = q_map.get("50")
        q100 = q_map.get("100")
        q_bz100 = (result.get("q_bz_by_tr") or {}).get("100")
        q_emp100 = (result.get("q_emp_by_tr") or {}).get("100")
        qs100 = (float(q100) / area_km2) if (q100 is not None and area_km2 > 0) else None
        comp_txt = ""
        if has_sec and 100 in s_by_tr and q100 is not None and s_by_tr[100]["q_m3s"] > 0:
            q100_s = float(s_by_tr[100]["q_m3s"])
            dp = (float(q100) - q100_s) / q100_s * 100.0
            comp_txt = (
                f" Al contrastar con el método IDF comparativo ({result['secondary_method_label']}), "
                f"para Tr = 100 años se obtiene Q100 = {q100_s:.3f} m³/s (diferencia relativa de {dp:+.1f}%)."
            )
        extra_m_txt = ""
        if q_bz100 is not None or q_emp100 is not None:
            parts_m = []
            if q_bz100 is not None:
                parts_m.append(f"Bürkli-Ziegler = {float(q_bz100):.3f} m³/s (pendiente media S = {result.get('mean_slope_pct', 0):.2f}%)")
            if q_emp100 is not None:
                parts_m.append(f"Método Empírico = {float(q_emp100):.3f} m³/s (referencia con P10 = {result.get('p10_24h_mm', 0):.1f} mm)")
            extra_m_txt = " Como verificación multimétodo en Tr = 100 años: " + "; ".join(parts_m) + "."

        tc_note_txt = (
            f" Criterio técnico registrado por el especialista: «{result['tc_note']}»."
            if result.get("tc_note")
            else ""
        )

        sel_rows = sel.get("selected_rows") or []
        sel_by_tr = {int(r["tr"]): r for r in sel_rows}
        sel_10 = sel_by_tr.get(10) or {}
        sel_50 = sel_by_tr.get(50) or {}
        sel_100 = sel_by_tr.get(100) or (sel_rows[-1] if sel_rows else {})

        # Bloques de decisión para la Sección 6 (Selección del Caudal de Diseño)
        criteria_tbl_html = ""
        final_selected_tbl_html = ""
        decision_paragraphs_html = ""

        if use_uh_primary:
            crit = sel.get("criteria_table") or []
            winner = crit[0] if crit else {}
            runner = crit[1] if len(crit) > 1 else None
            third = crit[2] if len(crit) > 2 else None
            crit_rows = []
            for idx_c, c_item in enumerate(crit, start=1):
                hl_c = ' class="row-highlight"' if idx_c == 1 else ""
                b_txt = "SELECCIONADO" if idx_c == 1 else ("VERIFICACIÓN" if idx_c == 2 else "COMPLEMENTARIO")
                b_cls_c = "badge-ok" if idx_c == 1 else "badge-warn"
                crit_rows.append(
                    f"<tr{hl_c}>"
                    f"<td><strong>{idx_c}. {escape(str(c_item['method_label']))}</strong></td>"
                    f"<td class=\"num\">{c_item['score_morph']:.1f} / 35</td>"
                    f"<td class=\"num\">{c_item['score_geom']:.1f} / 25</td>"
                    f"<td class=\"num\">{c_item['score_timing']:.1f} / 25</td>"
                    f"<td class=\"num\">{c_item['score_convergence']:.1f} / 15</td>"
                    f"<td class=\"num\"><strong>{c_item['total_score']:.1f}</strong></td>"
                    f"<td class=\"num\"><strong>{c_item['q100_m3s']:.2f}</strong></td>"
                    f"<td class=\"num\">{_fmt(c_item.get('t_lag_ratio_tc'), '{:.2f}')}</td>"
                    f"<td><span class=\"badge {b_cls_c}\">{b_txt}</span></td>"
                    "</tr>"
                )
            criteria_tbl_html = (
                "<h3>Evaluación multicriterio de Hidrogramas Unitarios (Clark, Snyder y SCS)</h3>"
                "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
                "<th>Hidrograma Unitario</th>"
                "<th class=\"num\">Morfología (35)</th>"
                "<th class=\"num\">Geometría (25)</th>"
                "<th class=\"num\">Rezago <i>t</i><sub>L</sub>/<i>T</i><sub>c</sub> (25)</th>"
                "<th class=\"num\">Convergencia (15)</th>"
                "<th class=\"num\">Puntaje / 100</th>"
                "<th class=\"num\"><i>Q</i><sub>100</sub> (m³/s)</th>"
                "<th class=\"num\"><i>t</i><sub>L</sub>/<i>T</i><sub>c</sub></th>"
                "<th>Rol de diseño</th>"
                f"</tr></thead><tbody>{''.join(crit_rows)}</tbody></table></div>"
            )

            fin_rows = []
            for sr in sel_rows:
                tr_i = int(sr["tr"])
                hl_f = ' class="row-highlight"' if tr_i in (10, 50, 100) else ""
                fin_rows.append(
                    f"<tr{hl_f}>"
                    f"<td class=\"num\"><strong>{tr_i}</strong></td>"
                    f"<td class=\"num\"><strong>{sr['q_selected_m3s']:.2f}</strong></td>"
                    f"<td class=\"num\">{sr['q_uh_max_m3s']:.2f}</td>"
                    f"<td class=\"num\">{_fmt(sr.get('t_peak_h'), '{:.2f}')}</td>"
                    f"<td class=\"num\">{_fmt(sr.get('volume_hm3'), '{:.3f}')}</td>"
                    f"<td>{escape(str(sr['recommended_works']))}</td>"
                    "</tr>"
                )
            final_selected_tbl_html = (
                f"<h3>Caudales de diseño seleccionados — {escape(str(sel['selected_method_label']))} (<i>T</i><sub>r</sub> = 2 a 500 años)</h3>"
                "<div class=\"table-wrap\"><table><thead><tr>"
                "<th class=\"num\"><i>T</i><sub>r</sub> (años)</th>"
                f"<th class=\"num\"><i>Q</i> seleccionado — {escape(str(sel['selected_short_label']))} (m³/s)</th>"
                "<th class=\"num\">Envolvente superior HU (m³/s)</th>"
                "<th class=\"num\">Tiempo al pico <i>t</i><sub>p</sub> (h)</th>"
                "<th class=\"num\">Volumen <i>V</i> (hm³)</th>"
                "<th>Aplicación hidráulica de referencia (INVIAS / RAS)</th>"
                f"</tr></thead><tbody>{''.join(fin_rows)}</tbody></table></div>"
            )

            p1 = (
                f"Para un área de drenaje de {area_km2:.2f} km² ({result['area_ha']:.1f} ha), la cuenca excede "
                f"ampliamente el umbral físico de aplicabilidad de los métodos directos (A ≤ 2.50 km²). "
                "A esta escala espacial la tormenta de diseño deja de ser uniforme en tiempo y espacio, mientras que "
                "el almacenamiento en cauces y llanuras de inundación atenúa de manera apreciable el hidrograma de "
                "crecida. En consecuencia, los métodos Racional, Bürkli-Ziegler y Empírico quedan descartados para el "
                "diseño hidráulico definitivo y se conservan exclusivamente como verificación de orden de magnitud; "
                "la determinación oficial de caudales se sustenta en la transformación lluvia–escorrentía mediante "
                "Hidrogramas Unitarios Sintéticos con balance de masa SCS-CN."
            )
            p2_parts = [
                f"Al evaluar las tres formulaciones de hidrograma unitario mediante la matriz multicriterio de cuatro ejes "
                f"(idoneidad morfológica, fidelidad geométrica, coherencia temporal tL/Tc y convergencia inter-método), "
                f"el método seleccionado es {winner.get('method_label', 'HU')} con un puntaje de "
                f"{winner.get('total_score', 0):.1f}/100 (Q100 = {winner.get('q100_m3s', 0):.2f} m³/s; "
                f"tL/Tc = {_fmt(winner.get('t_lag_ratio_tc'), '{:.2f}')}, {winner.get('timing_status', '')}). "
                f"Su ventaja física radica en incorporar {str(winner.get('geom_note', '')).lower()}."
            ]
            if runner:
                p2_parts.append(
                    f"En segundo lugar se ubica {runner['method_label']} ({runner['total_score']:.1f}/100; "
                    f"Q100 = {runner['q100_m3s']:.2f} m³/s; tL/Tc = {_fmt(runner.get('t_lag_ratio_tc'), '{:.2f}')}), "
                    "que actúa como respaldo independiente y define la envolvente conservadora superior."
                )
            if third:
                p2_parts.append(
                    f"El tercer método, {third['method_label']} ({third['total_score']:.1f}/100; "
                    f"Q100 = {third['q100_m3s']:.2f} m³/s), se mantiene como contraste paramétrico."
                )
            p2 = " ".join(p2_parts)
            q10_s = sel_10.get("q_selected_m3s")
            q50_s = sel_50.get("q_selected_m3s")
            q100_s = sel_100.get("q_selected_m3s")
            env100_s = sel_100.get("q_uh_max_m3s")
            v100_s = sel_100.get("volume_hm3")
            qs100_sel = (float(q100_s) / area_km2) if (q100_s is not None and area_km2 > 0) else None
            p3 = (
                f"Se adoptan como caudales de diseño los estimados por {sel['selected_method_label']}: "
                f"Q10 = {_fmt(q10_s, '{:.2f}')} m³/s, Q50 = {_fmt(q50_s, '{:.2f}')} m³/s y "
                f"Q100 = {_fmt(q100_s, '{:.2f}')} m³/s (caudal específico {_fmt(qs100_sel, '{:.2f}')} m³/s/km², "
                f"volumen total V100 = {_fmt(v100_s, '{:.3f}')} hm³). El hidrograma completo Q(t) debe emplearse "
                "como condición de frontera en la modelación hidráulica 1D/2D (HEC-RAS o Iber) para delimitación de "
                "llanuras de inundación y tránsito de crecientes. Para verificación de gálibo, estribos y socavación "
                f"en obras críticas sin calibración hidrométrica previa, se recomienda chequear adicionalmente la "
                f"envolvente superior de los hidrogramas unitarios (Q100 = {_fmt(env100_s, '{:.2f}')} m³/s).{tc_note_txt}"
            )
            decision_paragraphs_html = (
                f"<div class=\"analysis-box\"><strong>Dictamen de selección hidrológica:</strong> {format_math_html(sel['summary_reason'])}</div>"
                f"<p class=\"prose\">{format_math_html(p1)}</p>"
                f"<p class=\"prose\">{format_math_html(p2)}</p>"
                f"{criteria_tbl_html}"
                f"{final_selected_tbl_html}"
                f"<p class=\"prose\">{format_math_html(p3)}</p>"
            )
        elif discarded_direct:
            # A > 2.5 km² pero el usuario aún no ejecutó Hidrogramas Unitarios
            p_warn = (
                f"El área de la cuenca ({area_km2:.2f} km²) supera el dominio de validez de los métodos directos "
                f"(A ≤ 2.50 km²). Los valores tabulados de Racional (Q100 = {_fmt(q100, '{:.2f}')} m³/s), "
                f"Bürkli-Ziegler y Empírico tienen carácter estrictamente preliminar de orden de magnitud y no deben "
                "adoptarse para el diseño estructural definitivo. Ejecute el Paso 3 (Número de Curva CN) y active los "
                f"Hidrogramas Unitarios (Clark, Snyder y SCS) en la Pestaña 6 para emitir el caudal de diseño oficial.{tc_note_txt}"
            )
            decision_paragraphs_html = (
                f"<div class=\"analysis-box\"><strong>Advertencia de aplicabilidad:</strong> {format_math_html(sel['summary_reason'])}</div>"
                f"<p class=\"prose\">{format_math_html(p_warn)}</p>"
            )
        else:
            # Microcuenca A <= 2.5 km²: Método Racional válido y seleccionado
            design_narrative = (
                f"Para la microcuenca de {area_km2:.4f} km² ({result['area_ha']:.2f} ha) y tiempo de "
                f"concentración de diseño Tc = {result['tc_min']:.2f} min, el Método Racional se encuentra dentro de "
                f"su dominio físico de validez (A ≤ 2.50 km²) y se selecciona como método de diseño principal, con "
                f"caudales pico de Q10 = {_fmt(q10, '{:.3f}')} m³/s (cunetas y alcantarillas menores), "
                f"Q50 = {_fmt(q50, '{:.3f}')} m³/s (box-culverts y obras de cruce secundarias) y "
                f"Q100 = {_fmt(q100, '{:.3f}')} m³/s (puentes, pontones y protección de bancas), "
                f"equivalentes a un caudal específico de {_fmt(qs100, '{:.2f}')} m³/s/km²."
                f"{comp_txt}{extra_m_txt}{tc_note_txt}"
            )
            fin_rows = []
            for sr in sel_rows:
                tr_i = int(sr["tr"])
                hl_f = ' class="row-highlight"' if tr_i in (10, 50, 100) else ""
                uh_cells = (
                    f"<td class=\"num\">{_fmt(sr.get('q_clark_m3s'), '{:.3f}')}</td>"
                    f"<td class=\"num\">{_fmt(sr.get('q_scs_m3s'), '{:.3f}')}</td>"
                    if has_uh
                    else f"<td class=\"num\">{sr['q_uh_max_m3s']:.3f}</td>"
                )
                fin_rows.append(
                    f"<tr{hl_f}>"
                    f"<td class=\"num\"><strong>{tr_i}</strong></td>"
                    f"<td class=\"num\"><strong>{sr['q_selected_m3s']:.3f}</strong></td>"
                    f"{uh_cells}"
                    f"<td>{escape(str(sr['recommended_works']))}</td>"
                    "</tr>"
                )
            uh_hdr_micro = (
                "<th class=\"num\">Corroboración HU Clark (m³/s)</th>"
                "<th class=\"num\">Corroboración HU SCS (m³/s)</th>"
                if has_uh
                else "<th class=\"num\">Referencia máxima (m³/s)</th>"
            )
            final_selected_tbl_html = (
                "<h3>Caudales de diseño seleccionados — Método Racional (<i>T</i><sub>r</sub> = 2 a 500 años)</h3>"
                "<div class=\"table-wrap\"><table><thead><tr>"
                "<th class=\"num\"><i>T</i><sub>r</sub> (años)</th>"
                "<th class=\"num\"><i>Q</i> seleccionado — Racional (m³/s)</th>"
                f"{uh_hdr_micro}"
                "<th>Aplicación hidráulica de referencia (INVIAS / RAS)</th>"
                f"</tr></thead><tbody>{''.join(fin_rows)}</tbody></table></div>"
                if fin_rows
                else ""
            )
            decision_paragraphs_html = (
                f"<div class=\"analysis-box\"><strong>Síntesis técnica y selección:</strong> {format_math_html(design_narrative)}</div>"
                f"{final_selected_tbl_html}"
            )

        # Bloque de Hidrogramas Unitarios Sintéticos + Matriz de Recomendación Morfológica
        uh_section_html = ""
        uh_toc_item = ""
        uh_kpis_html = ""
        if has_uh:
            uh_toc_item = '<li><a href="#hidrogramas">5. Hidrogramas unitarios y recomendación</a></li>'
            rec = uh.get("recommendation") or {}
            uh_meta = uh.get("unit_hydrographs") or {}
            u_scs = uh_meta.get("scs_uh") or {}
            u_sny = uh_meta.get("snyder_uh") or {}
            u_clk = uh_meta.get("clark_uh") or {}
            pk100 = next((r for r in uh["peak_rows"] if r["tr"] == 100), {})
            uh_kpis_html = (
                f'<div class="kpi-item"><p class="kpi-label"><i>Q</i><sub>100</sub> HU Clark</p><p class="kpi-value">{_fmt(pk100.get("q_clark_m3s"), "{:.2f}")} m³/s</p></div>'
                f'<div class="kpi-item"><p class="kpi-label"><i>Q</i><sub>100</sub> HU Snyder</p><p class="kpi-value">{_fmt(pk100.get("q_snyder_m3s"), "{:.2f}")} m³/s</p></div>'
                f'<div class="kpi-item"><p class="kpi-label"><i>Q</i><sub>100</sub> HU SCS (PRF={u_scs.get("prf", 484)})</p><p class="kpi-value">{_fmt(pk100.get("q_scs_m3s"), "{:.2f}")} m³/s</p></div>'
            )

            # Matriz de recomendación morfológica
            rec_rows = []
            for _, m_info in sorted((rec.get("methods") or {}).items(), key=lambda kv: kv[1].get("priority", 9)):
                st_u = str(m_info.get("status", "")).upper()
                b_cls = "badge-ok" if st_u == "RECOMENDADO" else ("badge-warn" if st_u in ("APTO", "CAUTELA") else "badge-err")
                rec_rows.append(
                    "<tr>"
                    f"<td><strong>{escape(str(m_info.get('name', '')))}</strong></td>"
                    f"<td><span class=\"badge {b_cls}\">{escape(st_u)}</span></td>"
                    f"<td>{format_math_html(str(m_info.get('reason', '')))}</td>"
                    "</tr>"
                )
            rec_tbl = (
                "<h3>Matriz de idoneidad hidrológica según morfología de la cuenca</h3>"
                f"<div class=\"analysis-box\"><strong>Dictamen morfológico:</strong> {format_math_html(str(rec.get('summary_text', '')))}</div>"
                "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
                "<th>Método</th><th>Idoneidad</th><th>Justificación morfológica</th>"
                f"</tr></thead><tbody>{''.join(rec_rows)}</tbody></table></div>"
            )

            # Tabla resumen de hidrogramas unitarios por Tr
            uh_tr_rows = []
            for pr in uh["peak_rows"]:
                rc_hl = ' class="row-highlight"' if pr["tr"] in (10, 50, 100) else ""
                uh_tr_rows.append(
                    f"<tr{rc_hl}>"
                    f"<td class=\"num\"><strong>{pr['tr']}</strong></td>"
                    f"<td class=\"num\">{pr['total_precip_mm']:.1f}</td>"
                    f"<td class=\"num\">{pr['total_pe_mm']:.1f}</td>"
                    f"<td class=\"num\"><strong>{pr['q_clark_m3s']:.2f}</strong></td>"
                    f"<td class=\"num\">{pr['tp_clark_min'] / 60.0:.2f}</td>"
                    f"<td class=\"num\"><strong>{pr['q_snyder_m3s']:.2f}</strong></td>"
                    f"<td class=\"num\">{pr['tp_snyder_min'] / 60.0:.2f}</td>"
                    f"<td class=\"num\"><strong>{pr['q_scs_m3s']:.2f}</strong></td>"
                    f"<td class=\"num\">{pr['tp_scs_min'] / 60.0:.2f}</td>"
                    f"<td class=\"num\">{pr['volume_hm3']:.3f}</td>"
                    "</tr>"
                )
            uh_tbl = (
                "<h3>Caudales pico, tiempos al pico y volúmenes (Bloques Alternos + SCS-CN)</h3>"
                "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
                "<th class=\"num\"><i>T</i><sub>r</sub> (años)</th><th class=\"num\"><i>P</i> tot (mm)</th><th class=\"num\"><i>P</i><sub>e</sub> SCS (mm)</th>"
                "<th class=\"num\"><i>Q</i> Clark (m³/s)</th><th class=\"num\"><i>t</i><sub>p</sub> Clark (h)</th>"
                "<th class=\"num\"><i>Q</i> Snyder (m³/s)</th><th class=\"num\"><i>t</i><sub>p</sub> Sny. (h)</th>"
                f"<th class=\"num\"><i>Q</i> SCS PRF={u_scs.get('prf', 484)}</th><th class=\"num\"><i>t</i><sub>p</sub> SCS (h)</th>"
                "<th class=\"num\">Vol. (hm³)</th>"
                f"</tr></thead><tbody>{''.join(uh_tr_rows)}</tbody></table></div>"
            )

            # Tabla de verificación temporal física (tL = tp - t_centroide(Pe) vs 0.60·Tc)
            by_tr_uh = uh.get("hydrographs_by_tr") or {}
            ref_tr_k = "100" if "100" in by_tr_uh else (next(iter(by_tr_uh.keys())) if by_tr_uh else None)
            timing_tbl = ""
            if ref_tr_k:
                ref_e = by_tr_uh[ref_tr_k]
                tc_h_ref = float(uh.get("tc_min", result["tc_min"])) / 60.0
                tl_theo_h = 0.60 * tc_h_ref
                t_rows = []
                for mk, mlbl in (
                    ("clark_uh", f"HU Clark (R = {u_clk.get('r_min', 0):.0f} min)"),
                    ("snyder_uh", f"HU Snyder (Ct = {u_sny.get('ct', 0):.2f}, Cp = {u_sny.get('cp', 0):.2f})"),
                    ("scs_uh", f"HU SCS/NRCS (PRF = {u_scs.get('prf', 484)})"),
                ):
                    hm = ref_e.get(mk) or {}
                    tc_pe = float(hm.get("t_centroid_pe_min", 0.0)) / 60.0
                    tp_h = float(hm.get("t_peak_min", 0.0)) / 60.0
                    tl_h = float(hm.get("t_lag_sim_min", 0.0)) / 60.0
                    rat_v = hm.get("t_lag_ratio_tc")
                    st_t = str(hm.get("timing_status", "SIN_REF"))
                    tb_cls = "badge-ok" if st_t == "COHERENTE" else "badge-warn"
                    t_rows.append(
                        "<tr>"
                        f"<td><strong>{format_math_html(mlbl)}</strong></td>"
                        f"<td class=\"num\">{tc_pe:.2f}</td>"
                        f"<td class=\"num\">{tp_h:.2f}</td>"
                        f"<td class=\"num\"><strong>{tl_h:.2f}</strong></td>"
                        f"<td class=\"num\">{_fmt(rat_v, '{:.2f}')}</td>"
                        f"<td class=\"num\">{tl_h / 0.60:.2f}</td>"
                        f"<td><span class=\"badge {tb_cls}\">{escape(st_t)}</span></td>"
                        "</tr>"
                    )
                timing_tbl = (
                    f"<h3>Verificación física de respuesta temporal (<i>T</i><sub>r</sub> = {escape(ref_tr_k)} años)</h3>"
                    "<p class=\"prose\">"
                    "En hidrología de eventos, el intervalo entre el centroide temporal de la lluvia efectiva "
                    "(<i>t</i><sub>c,<i>P</i><sub>e</sub></sub>) y el caudal pico del hidrograma (<i>t</i><sub>p</sub>) define el "
                    "<strong>tiempo de rezago de la cuenca (<i>t</i><sub>L</sub>)</strong>. Por su parte, el tiempo de "
                    "concentración (<i>T</i><sub>c</sub>) representa el tiempo de viaje desde el punto hidráulicamente más "
                    "lejano hasta la salida, medido en un hidrograma desde el fin de la lluvia efectiva hasta el punto "
                    "de inflexión de la curva de recesión. Bajo la relación estándar USDA-NRCS (NEH-630, Cap. 15), ambas "
                    "escalas temporales se vinculan mediante <span class=\"math-expr\"><i>t</i><sub>L</sub> &approx; 0.60 &middot; <i>T</i><sub>c</sub></span> "
                    f"(para <i>T</i><sub>c</sub> = {tc_h_ref:.2f} h, <i>t</i><sub>L</sub> teórico &approx; {tl_theo_h:.2f} h; "
                    "banda coherente <span class=\"math-expr\"><i>t</i><sub>L</sub>/<i>T</i><sub>c</sub></span> entre 0.45 y 0.90; "
                    "centroide <i>t</i><sub>c,<i>P</i><sub>e</sub></sub> evaluado sobre el núcleo intenso de tormenta "
                    "<i>P</i><sub>e</sub> &ge; 20 % del máximo con <i>t</i> &le; <i>t</i><sub>p</sub> para evitar sesgo "
                    "de lluvia antecedente o posterior al pico). "
                    "Contrastar el rezago simulado entre los tres hidrogramas unitarios permite verificar la consistencia "
                    "del almacenamiento lineal y descartar subamortiguamiento o sobreamortiguamiento."
                    "</p>"
                    "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
                    "<th>Método HU</th><th class=\"num\">Centroide <i>P</i><sub>e</sub> (h)</th><th class=\"num\">Pico <i>t</i><sub>p</sub> (h)</th>"
                    "<th class=\"num\">Rezago <i>t</i><sub>L</sub> (h)</th><th class=\"num\">Razón <i>t</i><sub>L</sub>/<i>T</i><sub>c</sub></th>"
                    "<th class=\"num\"><i>T</i><sub>c</sub> implícito (h)</th><th>Consistencia</th>"
                    f"</tr></thead><tbody>{''.join(t_rows)}</tbody></table></div>"
                )

            uh_section_html = (
                "<section id=\"hidrogramas\" class=\"section-panel\">"
                "<h2>5. Hidrogramas unitarios sintéticos y recomendación morfológica</h2>"
                "<p class=\"prose\">"
                "Para modelar la transformación lluvia–escorrentía con conservación exacta de masa, se construye el "
                "hietograma de diseño por el método de Bloques Alternos (Chow et al., 1988) a partir de la curva IDF "
                "y se aplica la ecuación de pérdidas SCS-CN (USDA-NRCS NEH-630, Cap. 10), donde "
                "<span class=\"math-expr\"><i>S</i> = 25400/CN &minus; 254</span> mm representa la retención potencial máxima y "
                "<span class=\"math-expr\"><i>I</i><sub>a</sub> = <i>&lambda;</i> &middot; <i>S</i></span> las pérdidas iniciales. "
                "El hietograma efectivo <i>P</i><sub>e</sub>(<i>t</i>) se convoluciona con tres hidrogramas unitarios complementarios: "
                "(1) <strong>SCS/NRCS</strong>, cuya agudeza controla el Factor de Tasa Pico (PRF: 600 en cuencas empinadas/compactas, "
                "484 en relieves intermedios y 284 tipo Delmarva en cuencas planas o muy alargadas); (2) <strong>Snyder (1938)</strong>, "
                "que emplea la longitud del cauce (<i>L</i><sub>c</sub>) y la distancia al centroide (<i>L</i><sub>ca</sub>) junto con "
                "<i>C</i><sub>t</sub> (regula el tiempo al pico: valores bajos en montaña, altos en valle) y <i>C</i><sub>p</sub> "
                "(regula la magnitud del pico: valores bajos en cuencas con mayor laminación); y (3) <strong>Clark (1945 / HEC-HMS)</strong>, "
                "que separa la traslación (curva tiempo–área derivada del MDE o sintética) del almacenamiento lineal en cauces y planicies (<i>R</i>)."
                "</p>"
                f"{rec_tbl}"
                "<p class=\"equation-box\">"
                f"<strong>Parámetros lluvia–escorrentía:</strong> CN(AMC-II) = {uh.get('cn_amc2', 0):.2f} &rarr; "
                f"CN efectivo ({escape(str(uh.get('amc', 'AMC-II')))}) = <code>{uh.get('cn_effective', 0):.2f}</code> · "
                f"<i>&lambda;</i> = <i>I</i><sub>a</sub>/<i>S</i> = <code>{uh.get('ia_ratio', 0.20):.2f}</code> · &Delta;<i>t</i> = <code>{uh.get('dt_min', 0):.0f} min</code> · "
                f"Duración tormenta = <code>{uh.get('storm_duration_min', 0) / 60.0:.1f} h</code>.<br>"
                f"<strong>SCS/NRCS:</strong> PRF = <code>{u_scs.get('prf', 484)}</code> (Gamma <i>m</i> = {u_scs.get('gamma_m', 0):.2f}) · "
                f"<strong>Snyder:</strong> <i>L</i><sub>c</sub> = {uh.get('lc_km', 0):.2f} km, <i>L</i><sub>ca</sub> = {uh.get('lca_km', 0):.2f} km, "
                f"<i>C</i><sub>t</sub> = {u_sny.get('ct', 0):.2f}, <i>C</i><sub>p</sub> = {u_sny.get('cp', 0):.2f} · "
                f"<strong>Clark:</strong> <i>R</i> = {u_clk.get('r_min', 0):.1f} min (<span class=\"math-expr\"><i>R</i>/(<i>T</i><sub>c</sub> + <i>R</i>)</span> = {u_clk.get('r_ratio', 0):.2f}), "
                f"curva tiempo–área = <em>{escape(str(u_clk.get('time_area_source', 'HEC-HMS')))}</em>."
                "</p>"
                f"{uh_tbl}"
                f"{timing_tbl}"
                f"{_img(fig_hyet, 'Hietograma de diseño de la cuenca P(t) y lluvia efectiva Pe(t)', 'Figura 5. Hietograma de diseño de la cuenca (Bloques Alternos) mostrando precipitación total P(t), lluvia efectiva Pe(t) tras pérdidas SCS-CN, láminas acumuladas y centroide temporal para Tr = 10, 50 y 100 años.', wide=True)}"
                f"{_img(fig_uh, 'Hidrogramas unitarios sintéticos de 1 mm', 'Figura 6. Comparativa de Hidrogramas Unitarios (1 mm de lluvia efectiva) entre Clark, Snyder y SCS/NRCS.')}"
                f"{_img(fig_flood, 'Hidrogramas de crecida Q(t) y hietograma efectivo Pe(t)', 'Figura 7. Hietograma de tormenta P(t) y lluvia efectiva Pe(t) (panel superior) acoplado a los hidrogramas de crecida Q(t) (panel inferior) con línea de centroide Pe para Tr = 10, 50 y 100 años.', wide=True)}"
            )
            mix_block = uh.get("mixed_composite") or {}
            if mix_block.get("enabled") and mix_block.get("peak_rows"):
                fig_mix = _plot_mixed_composite_panel_b64(uh)
                m_rows_html = []
                for mr in mix_block["peak_rows"]:
                    tr_i = int(mr["tr"])
                    hl_m = ' class="row-highlight"' if tr_i in (10, 50, 100) else ""
                    bm_lbl = "Sí (2 picos)" if mr.get("is_bimodal") else "Unimodal"
                    m_rows_html.append(
                        f"<tr{hl_m}>"
                        f"<td class=\"num\"><strong>{tr_i}</strong></td>"
                        f"<td class=\"num\">{mr['pe_natural_mm']:.1f}</td>"
                        f"<td class=\"num\">{mr['pe_urban_mm']:.1f}</td>"
                        f"<td class=\"num\">{mr['q_natural_m3s']:.2f}</td>"
                        f"<td class=\"num\">{mr['q_urban_m3s']:.2f}</td>"
                        f"<td class=\"num\"><strong>{mr['q_composite_m3s']:.2f}</strong></td>"
                        f"<td class=\"num\">{mr['tp_composite_min'] / 60.0:.2f}</td>"
                        f"<td>{bm_lbl}</td>"
                        f"<td class=\"num\">{mr['volume_hm3']:.4f}</td>"
                        "</tr>"
                    )
                uh_section_html += (
                    "<h3>Hidrograma compuesto de cuenca mixta (Urbano + Natural desagregado por CN y &Delta;t)</h3>"
                    "<p class=\"equation-box\">"
                    "<strong>Superposición física (NRCS NEH-630 Cap. 10):</strong> "
                    "<span class=\"math-block\"><i>Q</i><sub>total</sub>(<i>t</i>) = <i>Q</i><sub>natural</sub>(<i>t</i>) + <i>Q</i><sub>urbano</sub>(<i>t</i> &minus; &Delta;<i>t</i><sub>cauce</sub>)</span><br>"
                    f"Fracción urbana: <code>{mix_block['urban_pct']:.1f}%</code> ({mix_block['area_urban_km2']:.4f} km², CN = {mix_block['cn_urban_amc2']:.1f}, <i>T</i><sub>c,urb</sub> = {mix_block['tc_urban_min']:.2f} min, PRF = {mix_block['prf_urban']}) · "
                    f"Fracción natural: <code>{mix_block['natural_pct']:.1f}%</code> ({mix_block['area_natural_km2']:.4f} km², CN = {mix_block['cn_natural_amc2']:.1f}, <i>T</i><sub>c,nat</sub> = {mix_block['tc_natural_min']:.2f} min, PRF = {mix_block['prf_natural']}) · "
                    f"Desfase en cauce receptor: <code>&Delta;t = {mix_block['lag_channel_min']:.2f} min</code>."
                    "</p>"
                    "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
                    "<th class=\"num\"><i>T</i><sub>r</sub> (años)</th>"
                    "<th class=\"num\"><i>P</i><sub>e,nat</sub> (mm)</th>"
                    "<th class=\"num\"><i>P</i><sub>e,urb</sub> (mm)</th>"
                    "<th class=\"num\"><i>Q</i><sub>p,nat</sub> (m³/s)</th>"
                    "<th class=\"num\"><i>Q</i><sub>p,urb</sub> (m³/s)</th>"
                    "<th class=\"num\"><i>Q</i><sub>p,total</sub> (m³/s)</th>"
                    "<th class=\"num\"><i>t</i><sub>p</sub> (h)</th>"
                    "<th>Forma</th>"
                    "<th class=\"num\">Vol. (hm³)</th>"
                    f"</tr></thead><tbody>{''.join(m_rows_html)}</tbody></table></div>"
                    f"{_img(fig_mix, 'Hidrograma compuesto mixto Q_natural + Q_urbano = Q_total', 'Figura 8. Hidrograma compuesto de cuenca mixta (desagregación SCS-CN urbano vs. natural con desfase hidráulico en cauce receptor) para Tr = 10, 50 y 100 años.', wide=True)}"
                )
            uh_section_html += "</section>"

        # KPIs del Resumen Ejecutivo adaptados al dominio físico de la cuenca
        if use_uh_primary:
            q10_s = sel_10.get("q_selected_m3s")
            q50_s = sel_50.get("q_selected_m3s")
            q100_s = sel_100.get("q_selected_m3s")
            env100_s = sel_100.get("q_uh_max_m3s")
            v100_s = sel_100.get("volume_hm3")
            tp100_s = sel_100.get("t_peak_h")
            qs100_sel = (float(q100_s) / area_km2) if (q100_s is not None and area_km2 > 0) else None
            kpi_cards_html = (
                f'<div class="kpi-item"><p class="kpi-label">Área de la cuenca (<i>A</i>)</p><p class="kpi-value">{area_km2:.4f} km²</p></div>'
                f'<div class="kpi-item"><p class="kpi-label"><i>T</i><sub>c</sub> de diseño adoptado</p><p class="kpi-value">{result["tc_min"]:.2f} min</p></div>'
                f'<div class="kpi-item"><p class="kpi-label">Método de diseño seleccionado</p><p class="kpi-value">{escape(str(sel["selected_short_label"]))}</p></div>'
                f'<div class="kpi-item"><p class="kpi-label"><i>Q</i><sub>100</sub> seleccionado ({escape(str(sel["selected_short_label"]))})</p><p class="kpi-value">{_fmt(q100_s, "{:.2f}")} m³/s</p></div>'
                f'<div class="kpi-item"><p class="kpi-label"><i>Q</i><sub>10</sub> / <i>Q</i><sub>50</sub> seleccionados</p><p class="kpi-value">{_fmt(q10_s, "{:.1f}")} / {_fmt(q50_s, "{:.1f}")} m³/s</p></div>'
                f'<div class="kpi-item"><p class="kpi-label">Envolvente superior HU (<i>T</i><sub>r</sub> = 100)</p><p class="kpi-value">{_fmt(env100_s, "{:.2f}")} m³/s</p></div>'
                f'<div class="kpi-item"><p class="kpi-label">Volumen <i>V</i><sub>100</sub> / Pico <i>t</i><sub>p</sub></p><p class="kpi-value">{_fmt(v100_s, "{:.2f}")} hm³ · {_fmt(tp100_s, "{:.1f}")} h</p></div>'
                f'<div class="kpi-item"><p class="kpi-label">Caudal específico <i>q</i><sub>s</sub>(100)</p><p class="kpi-value">{_fmt(qs100_sel, "{:.2f}")} m³/s/km²</p></div>'
            )
            exec_banner_html = (
                "<div class=\"analysis-box\">"
                f"<span class=\"badge badge-ok\">DISEÑO POR HIDROGRAMA UNITARIO ({escape(str(sel['selected_method_label']))})</span>"
                f"<p class=\"domain-msg\">{format_math_html(sel['summary_reason'])}</p>"
                "</div>"
            )
            header_h1 = "HydroTorrens — Informe de Caudales de Diseño (Hidrogramas Unitarios y Referencia Directa)"
            sec4_title = "4. Métodos directos — Referencia comparativa (no aplicables para diseño en <i>A</i> &gt; 2.5 km²)"
            sec4_intro = (
                "<p class=\"prose\">"
                f"Dado que el área de drenaje ({area_km2:.2f} km²) excede el límite físico de 2.50 km², los métodos "
                "directos (Racional, Bürkli-Ziegler y Empírico) se presentan únicamente como contraste de orden de "
                "magnitud y quedan descartados para la adopción del caudal de diseño definitivo, el cual se establece "
                "en las Secciones 5 y 6 mediante Hidrogramas Unitarios Sintéticos."
                "</p>"
            )
        else:
            kpi_cards_html = (
                f'<div class="kpi-item"><p class="kpi-label">Área de la cuenca (<i>A</i>)</p><p class="kpi-value">{area_km2:.4f} km²</p></div>'
                f'<div class="kpi-item"><p class="kpi-label"><i>T</i><sub>c</sub> de diseño elegido</p><p class="kpi-value">{result["tc_min"]:.2f} min</p></div>'
                f'<div class="kpi-item"><p class="kpi-label"><i>C</i> ponderado (<i>T</i><sub>r</sub> = 10 / 100)</p><p class="kpi-value">{_fmt(c_map.get("10"), "{:.3f}")} / {_fmt(c_map.get("100"), "{:.3f}")}</p></div>'
                f'<div class="kpi-item"><p class="kpi-label"><i>Q</i><sub>100</sub> Método Racional</p><p class="kpi-value">{_fmt(q100, "{:.3f}")} m³/s</p></div>'
                f'<div class="kpi-item"><p class="kpi-label"><i>Q</i><sub>100</sub> Bürkli-Ziegler</p><p class="kpi-value">{_fmt(q_bz100, "{:.3f}")} m³/s</p></div>'
                f'<div class="kpi-item"><p class="kpi-label"><i>Q</i><sub>100</sub> Método Empírico</p><p class="kpi-value">{_fmt(q_emp100, "{:.3f}")} m³/s</p></div>'
                f"{uh_kpis_html}"
                f'<div class="kpi-item"><p class="kpi-label"><i>Q</i><sub>10</sub> / <i>Q</i><sub>50</sub> Racional</p><p class="kpi-value">{_fmt(q10, "{:.2f}")} / {_fmt(q50, "{:.2f}")} m³/s</p></div>'
                f'<div class="kpi-item"><p class="kpi-label">Caudal específico <i>q</i><sub>s</sub>(100)</p><p class="kpi-value">{_fmt(qs100, "{:.2f}")} m³/s/km²</p></div>'
            )
            exec_banner_html = (
                "<div class=\"analysis-box\">"
                f"<span class=\"badge {badge_cls}\">{escape(str(dom.get('label', '')))}</span>"
                f"<p class=\"domain-msg\">{format_math_html(str(dom.get('message', '')))}</p>"
                "</div>"
            )
            header_h1 = "HydroTorrens — Informe de Caudales de Diseño (Racional, Bürkli-Ziegler y Empírico)"
            sec4_title = "4. Caudales pico de diseño, comparativo multimétodo y sensibilidad"
            sec4_intro = ""

        svg_wave = (
            '<svg class="brand-icon" width="24" height="24" viewBox="0 0 24 24" '
            'fill="none" stroke="currentColor" stroke-width="1.75" aria-hidden="true">'
            '<path d="M2 12c2-3 4-3 6 0s4 3 6 0 4-3 6 0"></path>'
            '<path d="M2 17c2-3 4-3 6 0s4 3 6 0 4-3 6 0"></path></svg>'
        )

        return localize_report_html(f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Informe Hidrológico — Caudales Método Racional ({escape(basin_name)})</title>
<style>
:root {{
  --bg-canvas: #ffffff;
  --bg-surface: #f8fafc;
  --bg-header: #0e2841;
  --bg-table-head: #156082;
  --bg-table-stripe: #f1f5f9;
  --bg-highlight: #e0f2fe;
  --text-primary: #0f172a;
  --text-secondary: #475569;
  --text-on-dark: #f8fafc;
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
*, *::before, *::after {{ box-sizing: border-box; }}
html, body {{
  margin: 0; padding: 0; overflow-x: clip;
  background-color: var(--bg-surface); color: var(--text-primary);
  font-family: var(--font-sans); font-size: 14.5px; line-height: 1.55;
  accent-color: var(--accent-primary);
}}
a {{ color: var(--accent-primary); text-underline-offset: 3px; }}
a:focus-visible {{ outline: 2px solid var(--color-ring); outline-offset: 2px; }}
.report-header {{
  background-color: var(--bg-header); color: var(--text-on-dark);
  padding: 24px 32px; border-bottom: 3px solid var(--accent-hydraulic);
}}
.header-inner {{ max-width: 1280px; margin: 0 auto; }}
.brand-row {{ display: flex; align-items: center; gap: 10px; }}
.brand-icon {{ color: var(--accent-hydraulic); flex-shrink: 0; }}
.report-header h1 {{ margin: 0; font-size: 1.46rem; font-weight: 700; line-height: 1.2; }}
.header-meta {{ margin: 6px 0 0 0; font-size: 0.88rem; color: var(--bg-highlight); }}
.layout-shell {{
  max-width: 1280px; margin: 0 auto; padding: 22px 24px 44px 24px;
  display: grid; grid-template-columns: 220px minmax(0, 1fr); gap: 24px; align-items: start;
}}
.toc-nav {{
  position: sticky; top: 20px; background-color: var(--bg-canvas);
  border: 1px solid var(--border-subtle); border-radius: var(--radius-md); padding: 14px;
}}
.toc-title {{ margin: 0 0 8px 0; font-size: 0.9rem; font-weight: 700; color: var(--accent-primary); }}
.toc-nav ul {{ list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 5px; }}
.toc-nav a {{
  display: block; padding: 5px 8px; border-radius: var(--radius-sm);
  text-decoration: none; font-size: 0.84rem; color: var(--text-secondary);
}}
.toc-nav a:hover {{ background-color: var(--bg-table-stripe); color: var(--text-primary); }}
.main-content {{ min-width: 0; display: flex; flex-direction: column; gap: 20px; }}
.section-panel {{
  background-color: var(--bg-canvas); border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md); padding: 20px 22px; min-width: 0;
}}
.section-panel h2 {{
  margin: 0 0 10px 0; font-size: 1.16rem; color: var(--accent-primary);
  padding-bottom: 6px; border-bottom: 1px solid var(--border-subtle);
}}
.section-panel h3 {{ margin: 16px 0 6px 0; font-size: 0.98rem; color: var(--text-primary); }}
.kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(168px, 1fr)); gap: 12px; margin-bottom: 12px; }}
.kpi-item {{
  background-color: var(--bg-surface); border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md); padding: 11px 13px; min-width: 0;
}}
.kpi-label {{ font-size: 0.78rem; color: var(--text-secondary); margin: 0 0 4px 0; }}
.kpi-value {{
  font-size: 1.16rem; font-weight: 700; font-variant-numeric: tabular-nums;
  color: var(--text-primary); margin: 0;
}}
.prose {{
  max-width: 82ch; color: var(--text-primary); margin: 0 0 12px 0; font-size: 0.92rem;
  text-align: justify; hyphens: auto;
}}
.analysis-box {{
  background-color: var(--bg-surface); border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm); padding: 10px 14px; margin: 10px 0;
  font-size: 0.89rem; max-width: 82ch; text-align: justify; hyphens: auto;
}}
.equation-box {{
  background-color: var(--bg-surface); border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm); padding: 9px 13px; font-size: 0.88rem; margin: 8px 0;
  text-align: justify;
}}
.equation-box code {{ font-family: var(--font-mono); font-weight: 600; color: var(--accent-primary); }}
.badge {{
  display: inline-block; padding: 3px 9px; border-radius: var(--radius-sm);
  font-size: 0.78rem; font-weight: 700; white-space: nowrap;
}}
.badge-ok {{ background-color: var(--status-ok-bg); color: var(--status-ok); }}
.badge-warn {{ background-color: var(--status-warn-bg); color: var(--status-warn); }}
.badge-err {{ background-color: var(--status-err-bg); color: var(--status-err); }}
.table-wrap {{ width: 100%; overflow-x: auto; margin-top: 8px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 0.84rem; font-variant-numeric: tabular-nums; }}
table.compact-table {{ font-size: 0.80rem; }}
thead th {{
  background-color: var(--bg-table-head); color: var(--text-on-dark);
  font-weight: 600; text-align: left; padding: 7px 9px; white-space: nowrap;
}}
tbody td {{ padding: 6px 9px; border-bottom: 1px solid var(--border-subtle); }}
tbody tr:nth-child(even) {{ background-color: var(--bg-table-stripe); }}
tbody tr.row-highlight {{ background-color: var(--bg-highlight); }}
th.num, td.num {{ text-align: right; font-family: var(--font-mono); font-size: 0.81rem; }}
.table-note {{ margin: 6px 0 0 0; font-size: 0.80rem; color: var(--text-secondary); }}
.domain-msg {{ margin: 6px 0 0 0; }}
.fig-block {{ margin: 14px 0 6px 0; padding: 0; }}
.fig-block img {{
  width: 100%; max-width: 720px; height: auto; display: block; margin: 0 auto;
  border: 1px solid var(--border-subtle); border-radius: var(--radius-sm);
}}
.fig-block.fig-wide img {{ max-width: 900px; }}
.fig-block figcaption {{ margin-top: 5px; text-align: center; font-size: 0.81rem; color: var(--text-secondary); }}
.ref-list {{ margin: 8px 0 0 0; padding-left: 20px; color: var(--text-secondary); font-size: 0.84rem; }}
.ref-list li {{ margin-bottom: 5px; }}
.report-footer {{ margin-top: 8px; text-align: center; font-size: 0.8rem; color: var(--text-secondary); }}
@media (max-width: 900px) {{
  .layout-shell {{ grid-template-columns: minmax(0, 1fr); padding: 16px 14px; }}
  .toc-nav {{ position: static; }}
}}
@media (prefers-reduced-motion: reduce) {{
  *, *::before, *::after {{ transition-duration: 0.01ms; animation-duration: 0.01ms; }}
}}
@media print {{
  .toc-nav {{ display: none; }}
  .layout-shell {{ grid-template-columns: minmax(0, 1fr); padding: 0; }}
  .section-panel {{ break-inside: avoid; }}
}}
{MATH_CSS}
{MAP_PLATE_CSS}
</style>
</head>
<body>
<header class="report-header">
  <div class="header-inner">
    <div class="brand-row">
      {svg_wave}
      <h1>{header_h1}</h1>
    </div>
    <p class="header-meta">Cuenca: <strong>{escape(basin_name)}</strong> | Autoría técnica: {escape(author)} | Generado: {now_str}</p>
  </div>
</header>

<div class="layout-shell">
  <nav class="toc-nav" aria-label="Índice del informe de caudales">
    <p class="toc-title">Contenido</p>
    <ul>
      <li><a href="#resumen">1. Resumen ejecutivo</a></li>
      <li><a href="#escorrentia">2. Coeficiente <i>C</i> (Suárez, 2001)</a></li>
      <li><a href="#parametros">3. Ecuaciones, <i>T</i><sub>c</sub> e IDF</a></li>
      <li><a href="#caudales">4. {"Métodos directos (referencia)" if use_uh_primary else "Caudales pico y comparativo"}</a></li>
      {uh_toc_item}
      <li><a href="#diseno">{"6" if has_uh else "5"}. Selección del caudal de diseño</a></li>
      <li><a href="#referencias">{"7" if has_uh else "6"}. Referencias verificadas</a></li>
    </ul>
  </nav>

  <main class="main-content">
    <section id="resumen" class="section-panel">
      <h2>1. Resumen ejecutivo</h2>
      <div class="kpi-grid">
        {kpi_cards_html}
      </div>
      {exec_banner_html}
      {map_synthesis_html}
    </section>

    <section id="escorrentia" class="section-panel">
      <h2>2. Coeficiente de escorrentía <i>C</i>(<i>T</i><sub>r</sub>) — Suárez (2001)</h2>
      <p class="prose">
        Fuente de <i>C</i>: <strong>{escape(str(result.get('c_source_label', 'Suárez (2001)')))}</strong>.
        El coeficiente compuesto de la cuenca se calcula como promedio ponderado por área a partir del cruce
        espacial de las coberturas CORINE Land Cover Colombia con las clases de pendiente del terreno
        (0–7 % y &gt; 7 %), conservando la dependencia con el periodo de retorno <i>T</i><sub>r</sub>.
      </p>
      {c_tr_tbl}
      {_img(fig_c, "Coeficiente de escorrentía C por Tr y por cobertura", "Figura 1. Evolución del coeficiente de escorrentía C(Tr) ponderado de la cuenca y desglose por unidad Cobertura CLC × Pendiente.", wide=bool(breakdown))}
      {bd_tbl}
    </section>

    <section id="parametros" class="section-panel">
      <h2>3. Formulaciones hidrológicas, <i>T</i><sub>c</sub> de diseño e intensidades IDF</h2>
      <p class="equation-box">
        <strong>1) Método Racional (SI):</strong> <span class="math-block"><i>Q</i>(<i>T</i><sub>r</sub>) = [ <i>C</i>(<i>T</i><sub>r</sub>) &middot; <i>i</i>(<i>T</i><sub>c</sub>, <i>T</i><sub>r</sub>) &middot; <i>A</i> ] / 3.6</span> — con
        <i>Q</i> en m³/s, <i>C</i> adimensional, <i>i</i> en mm/h evaluada en duración <i>t</i> = <i>T</i><sub>c</sub> y <i>A</i> en km².
      </p>
      <p class="equation-box">
        <strong>2) Método de Bürkli-Ziegler (1880, SI consistente):</strong>
        <span class="math-block"><i>Q</i>(<i>T</i><sub>r</sub>) = 0.002778 &middot; <i>C</i>(<i>T</i><sub>r</sub>) &middot; <i>i</i>(<i>T</i><sub>c</sub>, <i>T</i><sub>r</sub>) &middot; <i>S</i><sub>[mm/m]</sub><sup>1/4</sup> &middot; <i>A</i><sub>[ha]</sub><sup>3/4</sup></span>
        (equivalente a <span class="math-expr">0.08784 &middot; <i>C</i> &middot; <i>i</i> &middot; <i>S</i><sub>[mm/m]</sub><sup>1/4</sup> &middot; <i>A</i><sub>[km²]</sub><sup>3/4</sup></span>). Pendiente media empleada:
        <i>S</i> = {_fmt(result.get('mean_slope_pct'), '{:.2f}')}% ({_fmt(result.get('mean_slope_mm_per_m'), '{:.1f}')} mm/m).
        <em>Nota de verificación dimensional:</em> la constante 27.78 de algunos textos corresponde
        a <i>Q</i> en L/s con <i>i</i> en cm/h y <i>A</i> en ha; en m³/s con <i>i</i> en mm/h y <i>A</i> en ha la constante exacta es 0.002778 (= 1/360).
      </p>
      <p class="equation-box">
        <strong>3) Método Empírico (orden de magnitud):</strong>
        <span class="math-block"><i>Q</i>(<i>T</i><sub>r</sub>) = 0.06 &middot; <i>P</i><sub>10</sub> &middot; log<sub>10</sub>(<i>T</i><sub>r</sub>) &middot; <i>A</i><sub>[km²]</sub><sup>0.75</sup></span> — con <i>P</i><sub>10</sub> = {_fmt(result.get('p10_24h_mm'), '{:.2f}')} mm
        (lluvia máxima 24 h para <i>T</i><sub>r</sub> = 10 años). Sirve únicamente como referencia de orden de magnitud.
      </p>
      <p class="prose">
        <strong>Tiempo de concentración adoptado:</strong> <i>T</i><sub>c</sub> = {result['tc_min']:.2f} min ({result['tc_min'] / 60.0:.3f} h).
        {format_math_html(result['tc_note']) if result.get('tc_note') else 'Definido por criterio técnico a partir de los parámetros morfométricos del Paso 4.'}
      </p>
      <p class="prose">
        <strong>Método IDF principal:</strong> {escape(str(result['primary_method_label']))} — evaluación: {escape(str(result['primary_eval_mode']))}.
        {f"<br><strong>Método IDF comparativo:</strong> {escape(str(result['secondary_method_label']))} ({escape(str(result['secondary_eval_mode']))})." if has_sec else ""}
      </p>
    </section>

    <section id="caudales" class="section-panel">
      <h2>{sec4_title}</h2>
      {sec4_intro}
      {q_table_html}
      {_img(fig_q, "Curva comparativa de caudales pico", "Figura 2. Comparativo de caudales pico Q(Tr) entre Método Racional, Bürkli-Ziegler y Método Empírico" + (" (incluyendo contraste dual de curvas IDF)." if has_sec else "."))}
      {_img(fig_sens, "Sensibilidad de Q100 frente a métodos de Tc", "Figura 3. Sensibilidad del caudal pico Q(Tr = 100 años) frente a las formulaciones empíricas de Tc respecto al Tc elegido.")}
      {_img(fig_hyd, "Hidrogramas triangulares racionales", "Figura 4. Hidrogramas triangulares del Método Racional (tp = Tc, tb = 2·Tc) para periodos de retorno característicos.")}
    </section>

    {uh_section_html}

    <section id="diseno" class="section-panel">
      <h2>{"6" if has_uh else "5"}. Selección del caudal de diseño y criterios hidráulicos (INVIAS / RAS)</h2>
      {decision_paragraphs_html}
      <p class="prose">
        Conforme al Manual de Drenaje para Carreteras del INVIAS (2009) y la Resolución 0330 de 2017 (RAS), las obras
        de drenaje menor (cunetas, zanjas de coronación y alcantarillas secundarias) se diseñan para periodos de
        retorno entre 10 y 25 años; los box-culverts y colectores principales, entre 25 y 50 años; y los puentes,
        pontones, jarillones y manchas de amenaza hidrológica, para 100 años (con verificación extraordinaria de
        socavación y gálibo para 200 y 500 años).
      </p>
    </section>

    <section id="referencias" class="section-panel">
      <h2>{"7" if has_uh else "6"}. Referencias bibliográficas verificadas</h2>
      <ol class="ref-list">
        <li>Bell, F. C. (1969). Generalized rainfall-duration-frequency relationships. <em>Journal of the Hydraulics Division, ASCE</em>, 95(1), 311–327.</li>
        <li>Bürkli-Ziegler, A. (1880). <em>Grösste Abflussmengen bei städtischen Abzugskanälen</em>. Orell Füssli, Zürich.</li>
        <li>Campos Aranda, D. F. (1978). <em>Procesos del Ciclo Hidrológico</em>. Universidad Autónoma de San Luis Potosí, México.</li>
        <li>Chow, V. T., Maidment, D. R., &amp; Mays, L. W. (1988). <em>Applied Hydrology</em> (Tabla 15.1.1, Cap. 7 y Cap. 14). McGraw-Hill, New York.</li>
        <li>Clark, C. O. (1945). Storage and the unit hydrograph. <em>Transactions of the ASCE</em>, 110, 1419–1446.</li>
        <li>INVIAS (2009). <em>Manual de Drenaje para Carreteras</em>. Instituto Nacional de Vías, República de Colombia.</li>
        <li>Ministerio de Vivienda, Ciudad y Territorio (2017). <em>Resolución 0330 de 2017 — Reglamento Técnico del Sector de Agua Potable y Saneamiento Básico (RAS)</em>. República de Colombia.</li>
        <li>Monsalve Sáenz, G. (1999). <em>Hidrología en la Ingeniería</em> (2.ª ed.). Escuela Colombiana de Ingeniería, Bogotá.</li>
        <li>Snyder, F. F. (1938). Synthetic unit-graphs. <em>Transactions, American Geophysical Union</em>, 19(1), 447–454.</li>
        <li>Suárez, J. (2001). <em>Control de erosión en zonas tropicales</em>. Instituto de Investigaciones sobre Erosión y Deslizamientos e Ingeniería de Suelos Ltda., Bucaramanga, Colombia.</li>
        <li>USACE Hydrologic Engineering Center (2000). <em>Hydrologic Modeling System HEC-HMS: Technical Reference Manual</em>. Davis, CA.</li>
        <li>USDA-NRCS (2007). <em>National Engineering Handbook, Part 630 Hydrology: Chapter 10 (Estimation of Direct Runoff) &amp; Chapter 16 (Hydrographs)</em>. Washington, D.C.</li>
        <li>Vargas, R., &amp; Díaz-Granados, M. (1998). Curvas sintéticas regionalizadas de intensidad-duración-frecuencia para Colombia. <em>XVIII Congreso Latinoamericano de Hidráulica</em>, Oaxaca, México.</li>
      </ol>
    </section>

    <footer class="report-footer">
      Generado automáticamente por HydroTorrens v3.2 para QGIS 4.x (Qt6) — Uso técnico y académico.
    </footer>
  </main>
</div>
{lightbox_html}
</body>
</html>
""")

    @classmethod
    def write_report(
        cls,
        output_html_path: str | Path,
        result: dict,
        *,
        basin_name: str = "Cuenca Delimitada",
        author: str = "Ing. Edison Osvaldo Olaya Cortés",
        map_figures: Optional[dict] = None,
    ) -> str:
        out = Path(output_html_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        html = cls.render_html(
            result, basin_name=basin_name, author=author, map_figures=map_figures
        )
        out.write_text(html, encoding="utf-8")
        return out.as_posix()
