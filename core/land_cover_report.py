# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Generador de Informe HTML de Cobertura de la Tierra y Número de Curva (CN)
 Archivo: core/land_cover_report.py

 Construye un informe técnico-científico HTML5 autocontenido (Modo Read,
 tokens CSS :root, tabular-nums, 0 hex literales fuera de :root, colores
 oficiales CORINE Land Cover Colombia + paleta Okabe-Ito) con:
   1. Resumen ejecutivo (KPIs de área, cobertura dominante, diversidad Shannon,
      impermeabilidad y CN compuesto opcional).
   2. Distribución detallada por cobertura CLC (tabla + gráfico de barras).
   3. Síntesis por macro-grupos CLC Nivel 1 (gráfico + tabla).
   4. Análisis hidrológico de Número de Curva SCS-CN (solo cuando se activa)
      con AMC-I / AMC-II / AMC-III, retención potencial S y abstracción Ia.
   5. Trazabilidad metodológica y referencias verificadas.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import base64
from collections import defaultdict
from datetime import datetime
from html import escape
import io
import math
from pathlib import Path
from typing import Optional

from matplotlib.figure import Figure

from .clc_colors import get_clc_color, normalize_clc_code
from .hybrid_land_cover import CLC_NAMES_NIVEL1_2
from .i18n import localize_matplotlib_figure, localize_report_html
from .report_math import (
    MAP_LIGHTBOX_HTML,
    MAP_PLATE_CSS,
    MATH_CSS,
    format_math_html,
    render_map_plate_html,
)
from .runoff_coefficient import SUAREZ_BASE_TRS


_LEVEL1_COLORS: dict[str, str] = {
    "1": "#cc0000",
    "2": "#e6a600",
    "3": "#478f00",
    "4": "#4d91ff",
    "5": "#0080ff",
}


def _fig_to_b64(fig: Figure, dpi: int = 300) -> str:
    localize_matplotlib_figure(fig)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight", facecolor="#ffffff")
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("ascii")


def _fmt(val, spec: str = "{:.2f}", default: str = "—") -> str:
    if val is None:
        return default
    try:
        f = float(val)
        if not math.isfinite(f):
            return default
        return spec.format(f)
    except (TypeError, ValueError):
        return escape(str(val))


def _group_level1(stats: list[dict]) -> list[dict]:
    """Agrupa las estadísticas de cualquier nivel CLC en los 5 macro-grupos Nivel 1."""
    buckets: dict[str, float] = defaultdict(float)
    total = 0.0
    for item in stats:
        norm = normalize_clc_code(str(item.get("code", "")))
        g1 = norm.split(".")[0] if norm else "0"
        area = float(item.get("area_km2", 0.0) or 0.0)
        buckets[g1] += area
        total += area
    out = []
    for g1, area in sorted(buckets.items(), key=lambda kv: kv[1], reverse=True):
        out.append({
            "code": g1,
            "name": CLC_NAMES_NIVEL1_2.get(g1, f"Grupo {g1}"),
            "area_km2": area,
            "area_ha": area * 100.0,
            "percent": (area / total * 100.0) if total > 0 else 0.0,
        })
    return out


def _shannon_diversity(stats: list[dict]) -> float:
    """Índice de diversidad paisajística de Shannon (H' = -Σ p_i ln p_i)."""
    h_val = 0.0
    for item in stats:
        p = float(item.get("percent", 0.0) or 0.0) / 100.0
        if p > 0.0:
            h_val -= p * math.log(p)
    return h_val


def _plot_detailed_bars_b64(stats: list[dict]) -> Optional[str]:
    if not stats:
        return None
    top = sorted(stats, key=lambda s: float(s.get("percent", 0.0)))[-16:]
    labels = [f"{s.get('code', '')} — {s.get('name', '')}"[:46] for s in top]
    pcts = [float(s.get("percent", 0.0)) for s in top]
    areas = [float(s.get("area_km2", 0.0)) for s in top]
    colors = [get_clc_color(str(s.get("code", ""))) for s in top]

    fig = Figure(figsize=(7.2, max(2.8, 0.34 * len(top) + 1.0)), tight_layout=True)
    ax = fig.add_subplot(111)
    bars = ax.barh(labels, pcts, color=colors, edgecolor="#1e293b", linewidth=0.45, alpha=0.92)
    max_p = max(pcts) if pcts else 1.0
    for bar, p, a in zip(bars, pcts, areas):
        ha_v = a * 100.0
        a_lbl = f"{a:.3f} km²" if a >= 0.05 else f"{ha_v:.2f} ha"
        ax.text(
            bar.get_width() + max_p * 0.015,
            bar.get_y() + bar.get_height() / 2.0,
            f"{p:.1f}% ({a_lbl})",
            va="center",
            fontsize=7.3,
            color="#0f172a",
        )
    ax.set_xlabel("Participación en el área de la cuenca (%)", fontsize=8.3)
    ax.set_title("Distribución de Coberturas de la Tierra (CORINE Land Cover Colombia)", fontsize=9.4)
    ax.set_xlim(0.0, max_p * 1.32)
    ax.tick_params(labelsize=7.5)
    ax.grid(axis="x", linestyle="--", alpha=0.30)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


def _plot_level1_macro_b64(l1_rows: list[dict]) -> Optional[str]:
    if not l1_rows:
        return None
    ordered = sorted(l1_rows, key=lambda r: r["percent"])
    names = [f"{r['code']}. {r['name']}" for r in ordered]
    pcts = [r["percent"] for r in ordered]
    colors = [_LEVEL1_COLORS.get(r["code"], "#64748b") for r in ordered]

    fig = Figure(figsize=(7.4, 3.0), tight_layout=True)
    ax1 = fig.add_subplot(121)
    bars = ax1.barh(names, pcts, color=colors, edgecolor="#1e293b", linewidth=0.45, alpha=0.9)
    max_p = max(pcts) if pcts else 1.0
    for b, p in zip(bars, pcts):
        ax1.text(b.get_width() + max_p * 0.02, b.get_y() + b.get_height() / 2.0, f"{p:.1f}%", va="center", fontsize=7.6)
    ax1.set_xlim(0.0, max_p * 1.24)
    ax1.set_xlabel("% de la cuenca", fontsize=8.0)
    ax1.set_title("Macro-grupos CLC Nivel 1", fontsize=8.9)
    ax1.tick_params(labelsize=7.3)
    ax1.grid(axis="x", linestyle="--", alpha=0.28)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    # Panel derecho: anillo (donut) proporcional sin etiquetas superpuestas
    ax2 = fig.add_subplot(122)
    nz = [r for r in l1_rows if r["percent"] >= 0.1]
    if nz:
        d_vals = [r["percent"] for r in nz]
        d_cols = [_LEVEL1_COLORS.get(r["code"], "#64748b") for r in nz]
        d_lbls = [f"{r['code']}. {r['name'][:22]} ({r['percent']:.1f}%)" for r in nz]
        wedges, _ = ax2.pie(
            d_vals,
            colors=d_cols,
            startangle=90,
            wedgeprops={"width": 0.42, "edgecolor": "#ffffff", "linewidth": 1.2},
        )
        ax2.legend(wedges, d_lbls, loc="center left", bbox_to_anchor=(0.95, 0.5), fontsize=7.1, frameon=False)
        ax2.set_title("Composición porcentual", fontsize=8.9)
    else:
        ax2.axis("off")

    return _fig_to_b64(fig)


def _plot_cn_analysis_b64(stats: list[dict], cn_summary: dict) -> Optional[str]:
    if not cn_summary or not cn_summary.get("enabled") or cn_summary.get("cn_amc2") is None:
        return None
    valid = [s for s in stats if s.get("cn") is not None and float(s.get("percent", 0.0)) > 0.0]
    if not valid:
        return None

    fig = Figure(figsize=(7.6, 3.1), tight_layout=True)

    # Panel 1: CN individual por cobertura (top 8 por área)
    ax1 = fig.add_subplot(121)
    top = sorted(valid, key=lambda s: float(s.get("percent", 0.0)))[-8:]
    lbls = [f"{s.get('code', '')} ({float(s.get('percent', 0)):.0f}%)" for s in top]
    cns = [float(s["cn"]) for s in top]
    cols = [get_clc_color(str(s.get("code", ""))) for s in top]
    bars = ax1.barh(lbls, cns, color=cols, edgecolor="#1e293b", linewidth=0.45)
    for b, c in zip(bars, cns):
        ax1.text(b.get_width() + 1.2, b.get_y() + b.get_height() / 2.0, f"{c:.0f}", va="center", fontsize=7.4)
    ax1.axvline(float(cn_summary["cn_amc2"]), color="#d55e00", linestyle="--", linewidth=1.4, label=f"CN II = {cn_summary['cn_amc2']:.1f}")
    ax1.set_xlim(0.0, 108.0)
    ax1.set_xlabel("Número de Curva (AMC-II)", fontsize=8.0)
    ax1.set_title(f"CN por cobertura (HSG {cn_summary.get('hsg', 'B')})", fontsize=8.8)
    ax1.tick_params(labelsize=7.3)
    ax1.legend(loc="lower right", fontsize=7.2)
    ax1.grid(axis="x", linestyle="--", alpha=0.28)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    # Panel 2: Sensibilidad a Humedad Antecedente (AMC-I, AMC-II, AMC-III)
    ax2 = fig.add_subplot(122)
    amc_labels = ["AMC-I\n(Seco)", "AMC-II\n(Normal)", "AMC-III\n(Húmedo)"]
    amc_vals = [
        float(cn_summary["cn_amc1"]),
        float(cn_summary["cn_amc2"]),
        float(cn_summary["cn_amc3"]),
    ]
    amc_cols = ["#56b4e9", "#0072b2", "#d55e00"]
    b2 = ax2.bar(amc_labels, amc_vals, color=amc_cols, width=0.52, edgecolor="#1e293b", linewidth=0.5)
    for b, v in zip(b2, amc_vals):
        ax2.text(b.get_x() + b.get_width() / 2.0, v + 1.5, f"{v:.1f}", ha="center", va="bottom", fontsize=7.8, fontweight="bold")
    ax2.set_ylim(0.0, 110.0)
    ax2.set_ylabel("CN compuesto", fontsize=8.0)
    ax2.set_title("Sensibilidad a Humedad Antecedente (AMC)", fontsize=8.8)
    ax2.tick_params(labelsize=7.6)
    ax2.grid(axis="y", linestyle="--", alpha=0.28)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)

    return _fig_to_b64(fig)


def _plot_runoff_c_summary_b64(runoff_c_summary: dict) -> Optional[str]:
    """Gráfico dual (300 DPI): evolución de C(Tr) ponderado de la cuenca y desglose por Cobertura × Pendiente."""
    wc = (runoff_c_summary or {}).get("weighted_c_by_tr") or {}
    if not wc:
        return None
    trs = sorted(int(k) for k in wc.keys())
    vals = [float(wc[str(t)]) for t in trs]
    bd = (runoff_c_summary or {}).get("breakdown") or []

    if bd:
        fig = Figure(figsize=(8.6, 3.2), tight_layout=True)
        ax1 = fig.add_subplot(121)
        ax2 = fig.add_subplot(122)
    else:
        fig = Figure(figsize=(5.6, 3.0), tight_layout=True)
        ax1 = fig.add_subplot(111)
        ax2 = None

    ax1.plot(trs, vals, "o-", color="#0072b2", linewidth=2.0, markersize=4.5, label="C ponderado cuenca")
    for t_lbl in (2, 10, 50, 100, 500):
        if str(t_lbl) in wc:
            ax1.annotate(
                f"{float(wc[str(t_lbl)]):.3f}",
                (t_lbl, float(wc[str(t_lbl)])),
                textcoords="offset points",
                xytext=(0, 6),
                ha="center",
                fontsize=6.8,
                color="#0e2841",
            )
    ax1.set_xscale("log")
    ax1.set_xlabel("Periodo de retorno Tr (años)", fontsize=7.9)
    ax1.set_ylabel("Coeficiente de escorrentía C", fontsize=7.9)
    ax1.set_title("C ponderado de la cuenca vs. Tr (Suárez, 2001)", fontsize=8.6)
    ax1.set_ylim(max(0.0, min(vals) - 0.08), min(1.05, max(vals) + 0.12))
    ax1.tick_params(labelsize=7.3)
    ax1.grid(True, which="both", linestyle="--", alpha=0.28)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    if ax2 is not None and bd:
        top = sorted(bd, key=lambda r: float(r.get("percent", 0.0)), reverse=True)[:8]
        top = list(reversed(top))
        lbls = [
            f"{r.get('code', '')} ({r.get('slope_class', '')}, {float(r.get('percent', 0.0)):.1f}%)"
            for r in top
        ]
        c10 = [float((r.get("c_by_tr") or {}).get("10", 0.0)) for r in top]
        c100 = [float((r.get("c_by_tr") or {}).get("100", 0.0)) for r in top]
        y_pos = list(range(len(top)))
        ax2.barh([y - 0.18 for y in y_pos], c10, height=0.34, color="#56b4e9", edgecolor="#0369a1", linewidth=0.4, label="C(Tr=10)")
        ax2.barh([y + 0.18 for y in y_pos], c100, height=0.34, color="#d55e00", edgecolor="#7c2d12", linewidth=0.4, label="C(Tr=100)")
        ax2.set_yticks(y_pos)
        ax2.set_yticklabels(lbls, fontsize=6.8)
        ax2.set_xlim(0.0, 1.08)
        ax2.set_xlabel("Coeficiente C", fontsize=7.8)
        ax2.set_title("Desglose CLC × Pendiente (Tr=10 vs. 100)", fontsize=8.6)
        ax2.tick_params(axis="x", labelsize=7.2)
        ax2.grid(axis="x", linestyle="--", alpha=0.28)
        ax2.legend(fontsize=6.8, loc="lower right")
        ax2.spines["top"].set_visible(False)
        ax2.spines["right"].set_visible(False)

    return _fig_to_b64(fig)


def _plot_roughness_summary_b64(roughness_summary: dict) -> Optional[str]:
    """Gráfico horizontal de Manning n 2D por cobertura con rango bibliográfico [mín–máx]."""
    rows = (roughness_summary or {}).get("rows") or []
    w_n = (roughness_summary or {}).get("weighted_n")
    if not rows or w_n is None:
        return None

    top = rows[:10][::-1]
    lbls = [
        f"{r.get('code', '')} {(str(r.get('name', ''))[:22] + '…' if len(str(r.get('name', ''))) > 22 else r.get('name', ''))}"
        for r in top
    ]
    n_vals = [float(r.get("manning_n", 0.05)) for r in top]
    n_mins = [float(r.get("n_min", nv)) for r, nv in zip(top, n_vals)]
    n_maxs = [float(r.get("n_max", nv)) for r, nv in zip(top, n_vals)]
    colors = [
        "#d97706" if str(r.get("origin") or "") == "Usuario" else "#0e7490"
        for r in top
    ]

    fig = Figure(figsize=(7.6, max(2.8, 0.34 * len(top) + 1.15)), dpi=200)
    ax = fig.add_subplot(111)
    y_pos = list(range(len(top)))

    # Banda de rango bibliográfico [n_min, n_max] detrás de cada barra
    for y, lo, hi in zip(y_pos, n_mins, n_maxs):
        ax.plot([lo, hi], [y, y], color="#94a3b8", linewidth=4.5, alpha=0.45, solid_capstyle="round", zorder=2)

    bars = ax.barh(y_pos, n_vals, height=0.52, color=colors, edgecolor="#0f172a", linewidth=0.45, zorder=3)
    ax.axvline(float(w_n), color="#b91c1c", linestyle="--", linewidth=1.2, zorder=4, label=f"n̄ ponderado = {float(w_n):.3f}")

    max_x = max(max(n_vals), max(n_maxs), float(w_n), 0.14) * 1.18
    for bar, r, nv in zip(bars, top, n_vals):
        tag = " *" if str(r.get("origin") or "") == "Usuario" else ""
        ax.text(
            nv + max_x * 0.015,
            bar.get_y() + bar.get_height() / 2.0,
            f"{nv:.3f} (Ks={float(r.get('strickler_ks', 0)):.1f}){tag}",
            va="center",
            fontsize=6.8,
            color="#0f172a",
        )

    ax.set_yticks(y_pos)
    ax.set_yticklabels(lbls, fontsize=7.2)
    ax.set_xlim(0.0, max_x)
    ax.set_xlabel("Coeficiente de rugosidad de Manning n [s/m^(1/3)]", fontsize=8.0)
    ax.set_title("Rugosidad Hidráulica 2D por cobertura (barra = valor adoptado; trazo gris = rango bibliográfico)", fontsize=8.8)
    ax.tick_params(axis="x", labelsize=7.5)
    ax.grid(axis="x", linestyle="--", alpha=0.28)
    ax.legend(fontsize=7.2, loc="lower right")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return _fig_to_b64(fig)


class LandCoverReportBuilder:
    """Construye el informe técnico-científico HTML autocontenido de Cobertura de la Tierra y CN."""

    @staticmethod
    def _build_narratives(
        stats: list[dict],
        l1_rows: list[dict],
        total_area_km2: float,
        source_label: str,
        osm_counts: Optional[dict],
        cn_summary: Optional[dict],
    ) -> dict[str, str]:
        if not stats:
            return {"landscape": "", "hydrology": "", "cn": ""}

        dom = stats[0]
        h_shannon = _shannon_diversity(stats)
        l1_map = {r["code"]: r["percent"] for r in l1_rows}
        pct_art = l1_map.get("1", 0.0)
        pct_agr = l1_map.get("2", 0.0)
        pct_bos = l1_map.get("3", 0.0)
        pct_hum = l1_map.get("4", 0.0) + l1_map.get("5", 0.0)

        div_lbl = (
            "paisaje homogéneo dominado por pocas clases"
            if h_shannon < 0.8
            else ("heterogeneidad paisajística moderada" if h_shannon < 1.5 else "alta heterogeneidad de coberturas")
        )
        landscape_txt = (
            f"Sobre un área total delimitada de {total_area_km2:.4f} km² ({total_area_km2 * 100.0:.2f} ha), "
            f"obtenida mediante {source_label}, se identificaron {len(stats)} categoría(s) homologadas a "
            f"CORINE Land Cover Colombia. La cobertura predominante es {dom.get('code', '')} — {dom.get('name', '')} "
            f"con {float(dom.get('area_km2', 0.0)):.4f} km² ({float(dom.get('percent', 0.0)):.2f}%). "
            f"El índice de diversidad de Shannon es H' = {h_shannon:.3f} ({div_lbl})."
        )
        if osm_counts and (osm_counts.get("buildings") or osm_counts.get("roads")):
            landscape_txt += (
                f" La capa vectorial de detalle integró {int(osm_counts.get('buildings', 0))} edificaciones "
                f"y {int(osm_counts.get('roads', 0))} tramos viales de OpenStreetMap superpuestos sin solapamiento "
                "sobre la base satelital de 10 m."
            )

        hydro_parts = [
            f"Por macro-grupos Nivel 1, los bosques y áreas seminaturales cubren el {pct_bos:.1f}%",
            f"los territorios agrícolas el {pct_agr:.1f}%",
            f"y los territorios artificializados el {pct_art:.1f}%",
        ]
        if pct_hum > 0.05:
            hydro_parts.append(f"con {pct_hum:.1f}% en áreas húmedas y cuerpos de agua")
        hydro_txt = ", ".join(hydro_parts) + ". "

        if pct_art >= 25.0:
            hydro_txt += (
                "La fracción artificializada elevada incrementa la escorrentía directa superficial, "
                "reduce la infiltración efectiva y tiende a acortar el tiempo de concentración con picos más agudos."
            )
        elif pct_bos >= 50.0:
            hydro_txt += (
                "El predominio de coberturas boscosas y seminaturales favorece la intercepción del dosel, "
                "la infiltración y la regulación hídrica, amortiguando los caudales pico frente a tormentas moderadas."
            )
        elif pct_agr >= 50.0:
            hydro_txt += (
                "El predominio agropecuario (pastos y cultivos) otorga una capacidad de retención intermedia, "
                "sensible a la compactación del suelo y a la humedad antecedente previa a los eventos extremos."
            )
        else:
            hydro_txt += (
                "La distribución mixta de coberturas genera una respuesta lluvia–escorrentía heterogénea "
                "que conviene representar mediante parámetros ponderados o subcuencas semidistribuidas."
            )

        cn_txt = ""
        if cn_summary and cn_summary.get("enabled") and cn_summary.get("cn_amc2") is not None:
            cn2 = float(cn_summary["cn_amc2"])
            pot_lbl = (
                "potencial de escorrentía bajo a moderado (buena capacidad de infiltración)"
                if cn2 < 65.0
                else (
                    "potencial de escorrentía moderado a alto"
                    if cn2 < 80.0
                    else "potencial de escorrentía alto a muy alto (superficie con baja retención)"
                )
            )
            cn_txt = (
                f"Para el Grupo Hidrológico de Suelo HSG {cn_summary.get('hsg', 'B')} en condición normal "
                f"(AMC-II), se obtuvo un Número de Curva ponderado CN II = {cn2:.2f}, equivalente a una "
                f"retención potencial máxima S = {float(cn_summary['retention_s_mm']):.1f} mm y abstracción "
                f"inicial Ia = {float(cn_summary['initial_abstraction_ia_mm']):.1f} mm ({pot_lbl}). "
                f"En escenarios extremos de humedad antecedente el CN varía entre {float(cn_summary['cn_amc1']):.1f} "
                f"(AMC-I seco) y {float(cn_summary['cn_amc3']):.1f} (AMC-III húmedo/saturado). "
                "Nota técnica: este CN preliminar proviene de tablas USDA-NRCS TR-55 y debe validarse "
                "con cartografía edafológica local (IGAC) o calibración de caudales observados."
            )

        return {"landscape": landscape_txt, "hydrology": hydro_txt, "cn": cn_txt}

    @classmethod
    def render_html(
        cls,
        *,
        basin_name: str,
        stats: list[dict],
        source_label: str = "IDEAM WFS (CORINE Land Cover 1:100 000)",
        clc_level_label: str = "Nivel 3",
        osm_counts: Optional[dict] = None,
        cn_summary: Optional[dict] = None,
        runoff_c_summary: Optional[dict] = None,
        roughness_summary: Optional[dict] = None,
        subbasins_summary: Optional[list[dict]] = None,
        author: str = "Ing. Edison Osvaldo Olaya Cortés",
        map_figures: Optional[dict] = None,
    ) -> str:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        maps = map_figures or {}
        map_clc_html = render_map_plate_html(maps.get("clc"))
        map_cn_html = render_map_plate_html(maps.get("cn"))
        map_c_html = render_map_plate_html(maps.get("runoff_c"))
        map_rough_html = render_map_plate_html(maps.get("roughness"))
        lightbox_html = MAP_LIGHTBOX_HTML if (map_clc_html or map_cn_html or map_c_html or map_rough_html) else ""
        total_area_km2 = sum(float(s.get("area_km2", 0.0) or 0.0) for s in stats)
        total_area_ha = total_area_km2 * 100.0
        l1_rows = _group_level1(stats)
        h_shannon = _shannon_diversity(stats)
        cn_active = bool(cn_summary and cn_summary.get("enabled") and cn_summary.get("cn_amc2") is not None)
        c_active = bool(runoff_c_summary and runoff_c_summary.get("enabled") and (runoff_c_summary.get("weighted_c_by_tr") or {}))
        rough_active = bool(roughness_summary and roughness_summary.get("enabled") and roughness_summary.get("weighted_n") is not None)
        rough_by_clc = (roughness_summary or {}).get("by_clc_code") or {}
        has_source_col = any(bool(s.get("source")) for s in stats)

        narr = cls._build_narratives(stats, l1_rows, total_area_km2, source_label, osm_counts, cn_summary)
        fig_bars = _plot_detailed_bars_b64(stats)
        fig_l1 = _plot_level1_macro_b64(l1_rows)
        fig_cn = _plot_cn_analysis_b64(stats, cn_summary or {}) if cn_active else None
        fig_c = _plot_runoff_c_summary_b64(runoff_c_summary or {}) if c_active else None
        fig_rough = _plot_roughness_summary_b64(roughness_summary or {}) if rough_active else None

        dom_txt = f"{stats[0].get('code', '—')} ({float(stats[0].get('percent', 0.0)):.1f}%)" if stats else "—"
        imp_pct = (
            float(cn_summary["impervious_pct"])
            if cn_active and cn_summary.get("impervious_pct") is not None
            else sum(
                float(s.get("percent", 0.0))
                for s in stats
                if normalize_clc_code(str(s.get("code", ""))).startswith(("1.1", "1.2", "5.1"))
            )
        )

        # Tabla detallada de coberturas
        t_rows = []
        for s in stats:
            code_s = str(s.get("code", ""))
            a_km2 = float(s.get("area_km2", 0.0) or 0.0)
            pct = float(s.get("percent", 0.0) or 0.0)
            src_td = f"<td>{escape(str(s.get('source') or '—'))}</td>" if has_source_col else ""
            cn_td = f'<td class="num">{_fmt(s.get("cn"), "{:.1f}")}</td>' if cn_active else ""
            rn_td = (
                f'<td class="num">{_fmt((rough_by_clc.get(code_s) or {}).get("manning_n"), "{:.3f}")}</td>'
                if rough_active
                else ""
            )
            t_rows.append(
                "<tr>"
                f'<td class="num">{escape(code_s)}</td>'
                f"<td>{escape(str(s.get('name', '')))}</td>"
                f'<td class="num">{a_km2:.4f}</td>'
                f'<td class="num">{a_km2 * 100.0:.2f}</td>'
                f'<td class="num">{pct:.2f}%</td>'
                f"{src_td}{cn_td}{rn_td}</tr>"
            )
        src_th = "<th>Fuente</th>" if has_source_col else ""
        cn_th = f'<th class="num">CN (HSG {escape(str((cn_summary or {}).get("hsg", "B")))})</th>' if cn_active else ""
        rn_th = '<th class="num">Manning <i>n</i></th>' if rough_active else ""
        detail_table_html = (
            "<div class=\"table-wrap\"><table><thead><tr>"
            "<th class=\"num\">Código CLC</th><th>Cobertura oficial (CLC Colombia)</th>"
            "<th class=\"num\">Área (km²)</th><th class=\"num\">Área (ha)</th>"
            f"<th class=\"num\">% Cuenca</th>{src_th}{cn_th}{rn_th}</tr></thead><tbody>"
            + "".join(t_rows)
            + "</tbody></table></div>"
            if t_rows
            else "<p class=\"empty-note\">No se registraron coberturas en la cuenca.</p>"
        )

        # Tabla macro-grupos Nivel 1
        l1_tr = "".join(
            "<tr>"
            f'<td class="num">{escape(r["code"])}</td>'
            f"<td>{escape(r['name'])}</td>"
            f'<td class="num">{r["area_km2"]:.4f}</td>'
            f'<td class="num">{r["area_ha"]:.2f}</td>'
            f'<td class="num">{r["percent"]:.2f}%</td>'
            "</tr>"
            for r in l1_rows
        )
        l1_table_html = (
            "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
            "<th class=\"num\">Nivel 1</th><th>Macro-grupo CORINE Land Cover</th>"
            "<th class=\"num\">Área (km²)</th><th class=\"num\">Área (ha)</th>"
            "<th class=\"num\">% Cuenca</th></tr></thead><tbody>"
            + l1_tr
            + "</tbody></table></div>"
            if l1_tr
            else ""
        )

        # Sección CN (solo si el usuario activó el cálculo automático)
        cn_kpi_html = ""
        cn_toc_html = ""
        cn_section_html = ""
        if cn_active:
            cn_kpi_html = (
                f'<div class="kpi-item"><p class="kpi-label">CN compuesto (HSG {escape(str(cn_summary.get("hsg", "B")))}, AMC-II)</p>'
                f'<p class="kpi-value">{float(cn_summary["cn_amc2"]):.2f}</p></div>'
                f'<div class="kpi-item"><p class="kpi-label">Retención potencial (<i>S</i>)</p>'
                f'<p class="kpi-value">{float(cn_summary["retention_s_mm"]):.1f} mm</p></div>'
            )
            cn_toc_html = '<li><a href="#cn">4. Número de Curva (SCS-CN)</a></li>'
            cn_section_html = (
                "<section id=\"cn\" class=\"section-panel\">"
                f"<h2>4. Estimación de Número de Curva (USDA-NRCS TR-55 — HSG {escape(str(cn_summary.get('hsg', 'B')))})</h2>"
                f"<p class=\"prose\">{format_math_html(narr['cn'])}</p>"
                "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
                "<th>Parámetro hidrológico SCS-CN</th><th class=\"num\">Valor</th><th>Unidad / Condición</th>"
                "</tr></thead><tbody>"
                f"<tr><td>CN compuesto — Condición seca (AMC-I)</td><td class=\"num\">{float(cn_summary['cn_amc1']):.2f}</td><td>Adimensional</td></tr>"
                f"<tr class=\"row-highlight\"><td><strong>CN compuesto — Condición normal (AMC-II)</strong></td><td class=\"num\"><strong>{float(cn_summary['cn_amc2']):.2f}</strong></td><td>Adimensional (diseño estándar)</td></tr>"
                f"<tr><td>CN compuesto — Condición húmeda (AMC-III)</td><td class=\"num\">{float(cn_summary['cn_amc3']):.2f}</td><td>Adimensional</td></tr>"
                f"<tr><td>Retención potencial máxima (<span class=\"math-expr\"><i>S</i> = 25400/CN &minus; 254</span>)</td><td class=\"num\">{float(cn_summary['retention_s_mm']):.2f}</td><td>mm (AMC-II)</td></tr>"
                f"<tr><td>Abstracción inicial (<span class=\"math-expr\"><i>I</i><sub>a</sub> = 0.2 &middot; <i>S</i></span>)</td><td class=\"num\">{float(cn_summary['initial_abstraction_ia_mm']):.2f}</td><td>mm (AMC-II)</td></tr>"
                f"<tr><td>Fracción impermeable estimada (urbano/vial/agua)</td><td class=\"num\">{imp_pct:.2f}</td><td>% del área de cuenca</td></tr>"
                "</tbody></table></div>"
                + (
                    "<figure class=\"fig-block fig-wide\">"
                    f'<img src="data:image/png;base64,{fig_cn}" alt="Análisis de Número de Curva por cobertura y AMC">'
                    "<figcaption>Figura 3. Número de Curva individual por cobertura CLC y sensibilidad a la condición de humedad antecedente (AMC-I/II/III).</figcaption></figure>"
                    if fig_cn
                    else ""
                )
                + map_cn_html
                + "</section>"
            )

        # Sección Coeficiente de Escorrentía C(Tr) — Suárez (2001) (cuando se activa)
        c_kpi_html = ""
        c_toc_html = ""
        c_section_html = ""
        c_sec_num = 5 if cn_active else 4
        if c_active:
            wc = runoff_c_summary.get("weighted_c_by_tr") or {}
            trs_c = sorted(int(k) for k in wc.keys())
            c_kpi_html = (
                f'<div class="kpi-item"><p class="kpi-label"><i>C</i> Suárez (<i>T</i><sub>r</sub> = 10 / 100)</p>'
                f'<p class="kpi-value">{_fmt(wc.get("10"), "{:.3f}")} / {_fmt(wc.get("100"), "{:.3f}")}</p></div>'
            )
            c_toc_html = f'<li><a href="#coef-c">{c_sec_num}. Coeficiente <i>C</i>(<i>T</i><sub>r</sub>) (Suárez, 2001)</a></li>'

            c_hdr = "".join(
                f'<th class="num"><i>T</i><sub>r</sub>={t}{"" if t in SUAREZ_BASE_TRS else "*"}</th>' for t in trs_c
            )
            c_vals = "".join(f'<td class="num"><strong>{float(wc[str(t)]):.3f}</strong></td>' for t in trs_c)
            c_weighted_tbl = (
                "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
                f"<th>Parámetro ponderado</th>{c_hdr}</tr></thead>"
                f"<tbody><tr class=\"row-highlight\"><td><strong><i>C</i> compuesto cuenca</strong></td>{c_vals}</tr></tbody>"
                "</table></div>"
            )

            # Tabla completa por unidad Cobertura CLC × Pendiente para todos los Tr
            bd_list = runoff_c_summary.get("breakdown") or []
            bd_trs_show = [t for t in (2, 5, 10, 15, 20, 25, 50, 100, 200, 500) if str(t) in wc]
            bd_rows_h = []
            for b in bd_list:
                cb = b.get("c_by_tr") or {}
                c_tds = "".join(
                    f'<td class="num">{_fmt(cb.get(str(t)), "{:.3f}")}</td>' for t in bd_trs_show
                )
                bd_rows_h.append(
                    "<tr>"
                    f'<td class="num">{escape(str(b.get("code", "")))}</td>'
                    f"<td>{escape(str(b.get('suarez_label', '')))}</td>"
                    f"<td>{escape(str(b.get('slope_class', '')))}</td>"
                    f'<td class="num">{_fmt(b.get("percent"), "{:.2f}")}%</td>'
                    f"{c_tds}</tr>"
                )
            bd_tot_tds = "".join(
                f'<td class="num"><strong>{float(wc[str(t)]):.3f}</strong></td>' for t in bd_trs_show
            )
            bd_table_html = (
                "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
                "<th class=\"num\">CLC</th><th>Categoría Suárez (2001)</th><th>Pendiente</th><th class=\"num\">% Área</th>"
                + "".join(f'<th class="num"><i>C</i>({t})</th>' for t in bd_trs_show)
                + "</tr></thead><tbody>"
                + "".join(bd_rows_h)
                + f'<tr class="row-highlight"><td colspan="3"><strong>TOTAL / PONDERADO CUENCA</strong></td>'
                  f'<td class="num"><strong>100.00%</strong></td>{bd_tot_tds}</tr>'
                + "</tbody></table></div>"
                if bd_rows_h
                else ""
            )

            spatial_slope_used = bool(runoff_c_summary.get("spatial_slope_used", False))
            slope_mode_txt = (
                "cruce espacial directo entre el mapa vectorial de coberturas CLC y el ráster de pendientes de la cuenca "
                "reclasificado en las dos clases de Suárez (2001): terreno suave (0–7 %) y terreno inclinado (> 7 %)"
                if spatial_slope_used
                else "asignación homogénea según la pendiente media de la cuenca (clases 0–7 % y > 7 % de Suárez, 2001)"
            )
            c2_v = float(wc.get("2", 0.0))
            c10_v = float(wc.get("10", 0.0))
            c100_v = float(wc.get("100", 0.0))
            c500_v = float(wc.get("500", 0.0))
            delta_c_pct = ((c100_v - c2_v) / max(c2_v, 1e-6)) * 100.0
            c_prose_1 = (
                f"La determinación del coeficiente de escorrentía C(Tr) para cada periodo de retorno se realizó mediante "
                f"{slope_mode_txt}. Cada unidad homogénea Cobertura × Pendiente se homologó a las categorías hidrológicas "
                "de Suárez (2001) y Chow et al. (1988, Tabla 15.1.1), ponderando el valor compuesto de la cuenca por área "
                "aportante. Para los periodos de retorno intermedios no tabulados en la fuente original (Tr = 15, 20 y 200 años) "
                "se aplicó interpolación semilogarítmica respecto a ln(Tr), preservando la monotonicidad creciente de la "
                "respuesta superficial conforme aumenta la magnitud de la tormenta; en la fila «Bosque · > 7 % · Tr = 25 años» "
                "se aplicó la corrección documentada 0.45 frente a la errata 0.40."
            )
            c_prose_2 = (
                f"El coeficiente compuesto evoluciona desde C(2) = {c2_v:.3f} para eventos frecuentes hasta "
                f"C(10) = {c10_v:.3f}, C(100) = {c100_v:.3f} y C(500) = {c500_v:.3f} (incremento relativo de "
                f"{delta_c_pct:.1f}% entre Tr = 2 y Tr = 100 años), reflejando la reducción progresiva de las pérdidas por "
                "intercepción e infiltración durante tormentas extremas. Esta matriz C(Tr) se transfiere directamente al "
                "Paso 6 para el cálculo de caudales de diseño por los métodos Racional y Bürkli-Ziegler."
            )
            fig_c_num = 4 if cn_active else 3
            c_section_html = (
                f"<section id=\"coef-c\" class=\"section-panel\">"
                f"<h2>{c_sec_num}. Determinación del Coeficiente de Escorrentía <i>C</i>(<i>T</i><sub>r</sub>) — Suárez (2001)</h2>"
                f"<p class=\"prose\">{format_math_html(c_prose_1)}</p>"
                f"<div class=\"analysis-box\"><strong>Síntesis de escorrentía por <i>T</i><sub>r</sub>:</strong> {format_math_html(c_prose_2)}</div>"
                f"{c_weighted_tbl}"
                + (
                    "<figure class=\"fig-block fig-wide\">"
                    f'<img src="data:image/png;base64,{fig_c}" alt="Evolución del coeficiente de escorrentía C(Tr) y desglose CLC por pendiente">'
                    f"<figcaption>Figura {fig_c_num}. Evolución del coeficiente de escorrentía ponderado <i>C</i>(<i>T</i><sub>r</sub>) y desglose por unidad Cobertura CLC × Pendiente (<i>T</i><sub>r</sub> = 10 vs. 100 años).</figcaption></figure>"
                    if fig_c
                    else ""
                )
                + map_c_html
                + bd_table_html
                + "<p class=\"empty-note\">* Periodos interpolados en escala semilogarítmica ln(<i>T</i><sub>r</sub>) a partir de los 7 periodos base de Suárez (2001).</p>"
                + "</section>"
            )

        # Sección Rugosidad Hidráulica 2D (Manning n / Strickler Ks / Nikuradse ks)
        rough_kpi_html = ""
        rough_toc_html = ""
        rough_section_html = ""
        rough_sec_num = 4 + (1 if cn_active else 0) + (1 if c_active else 0)
        if rough_active:
            wn = float(roughness_summary.get("weighted_n", 0.05))
            wks = float(roughness_summary.get("weighted_ks", 20.0))
            wnik = float(roughness_summary.get("weighted_nikuradse_m", 0.0))
            cust_cnt = int(roughness_summary.get("customized_count", 0) or 0)
            rough_kpi_html = (
                f'<div class="kpi-item"><p class="kpi-label">Rugosidad 2D (Manning <i>n̄</i> / <i>K</i><sub>s</sub>)</p>'
                f'<p class="kpi-value">{wn:.3f} / {wks:.1f}</p></div>'
            )
            rough_toc_html = f'<li><a href="#rugosidad">{rough_sec_num}. Rugosidad Hidráulica 2D (Manning / Strickler)</a></li>'

            r_rows_h = []
            for r in (roughness_summary.get("rows") or []):
                is_usr = str(r.get("origin") or "") == "Usuario"
                tr_cls = ' class="row-highlight"' if is_usr else ""
                n_row = float(r.get("manning_n") or 0.0)
                nik_cell = (
                    _fmt(r.get("nikuradse_ks_m"), "{:.4f}")
                    if n_row <= 0.045
                    else '<span style="color:#64748b;font-size:8.5pt;">N/A (arrastre vegetativo)</span>'
                )
                r_rows_h.append(
                    f"<tr{tr_cls}>"
                    f'<td class="num">{escape(str(r.get("code", "")))}</td>'
                    f"<td>{escape(str(r.get('name', '')))}</td>"
                    f'<td class="num">{_fmt(r.get("percent"), "{:.2f}")}%</td>'
                    f'<td class="num"><strong>{_fmt(r.get("manning_n"), "{:.3f}")}</strong></td>'
                    f'<td class="num">{_fmt(r.get("n_min"), "{:.3f}")}–{_fmt(r.get("n_max"), "{:.3f}")}</td>'
                    f'<td class="num">{_fmt(r.get("strickler_ks"), "{:.2f}")}</td>'
                    f'<td class="num">{nik_cell}</td>'
                    f"<td>{escape(str(r.get('origin', 'Sugerido')))}</td>"
                    f"<td>{escape(str(r.get('reference', '')))}</td>"
                    "</tr>"
                )
            wnik_cell = (
                f"<strong>{wnik:.4f}</strong>"
                if wn <= 0.045
                else '<span style="color:#64748b;font-size:8.5pt;">N/A (n̄ &gt; 0.045)</span>'
            )
            rough_table_html = (
                "<div class=\"table-wrap\"><table class=\"compact-table\"><thead><tr>"
                "<th class=\"num\">CLC</th><th>Cobertura</th><th class=\"num\">% Área</th>"
                "<th class=\"num\">Manning <i>n</i></th><th class=\"num\">Rango [mín–máx]</th>"
                "<th class=\"num\">Strickler <i>K</i><sub>s</sub></th><th class=\"num\">Nikuradse <i>k</i><sub>s</sub> (m)</th>"
                "<th>Origen</th><th>Referencia</th>"
                "</tr></thead><tbody>"
                + "".join(r_rows_h)
                + f'<tr class="row-highlight"><td colspan="2"><strong>TOTAL / PONDERADO CUENCA</strong></td>'
                f'<td class="num"><strong>100.00%</strong></td>'
                f'<td class="num"><strong>{wn:.3f}</strong></td>'
                f'<td class="num">{_fmt(roughness_summary.get("n_min_basin"), "{:.3f}")}–{_fmt(roughness_summary.get("n_max_basin"), "{:.3f}")}</td>'
                f'<td class="num"><strong>{wks:.2f}</strong></td>'
                f'<td class="num">{wnik_cell}</td>'
                f'<td colspan="2">{cust_cnt} clase(s) ajustadas por usuario</td></tr>'
                + "</tbody></table></div>"
            )
            rough_prose = (
                "La asignación de rugosidad hidráulica superficial 2D se homologó por categoría CORINE Land Cover "
                "(y coberturas híbridas ESA WorldCover 10 m + OpenStreetMap) siguiendo los rangos de referencia para "
                "flujo superficial y llanuras de inundación de Chow (1959), USACE HEC-RAS 2D, Manual de Iber (Bladé et al., 2014) "
                "y Kalyanapu et al. (2009). A partir del coeficiente de Manning n [s/m^(1/3)] (editable en la interfaz por el "
                "ingeniero especialista) se derivan automáticamente el coeficiente de Strickler Ks = 1/n [m^(1/3)/s] para "
                "TELEMAC-2D y, exclusivamente en superficies granulares/suaves (n ≤ 0.045), la altura equivalente de rugosidad "
                "de Nikuradse ks = (26·n)^6 [m] (en coberturas vegetadas densas con n > 0.045 la ley granular de Strickler pierde "
                "validez física y se reporta N/A, recomendando emplear directamente Manning n o Strickler Ks). Nota física: estos "
                "valores corresponden a rugosidad 2D de llanura y superficie (no a escorrentía laminar ultra-somera de Engman, 1986); "
                "para cauces estrechos cubiertos por dosel forestal se recomienda sobreponer en el modelo 2D el polígono del cauce "
                "activo estimado en campo (p. ej. Cowan, 1956)."
            )
            fig_r_num = 3 + (1 if cn_active else 0) + (1 if c_active else 0)
            rough_section_html = (
                f"<section id=\"rugosidad\" class=\"section-panel\">"
                f"<h2>{rough_sec_num}. Rugosidad Hidráulica Espacial 2D (Manning <i>n</i>, Strickler <i>K</i><sub>s</sub> y Nikuradse <i>k</i><sub>s</sub>)</h2>"
                f"<p class=\"prose\">{format_math_html(rough_prose)}</p>"
                f"<div class=\"analysis-box\"><strong>Síntesis de rugosidad de cuenca:</strong> "
                f"Manning ponderado por área <i>n̄</i> = <strong>{wn:.3f}</strong> s/m<sup>1/3</sup> · "
                f"Strickler equivalente <i>K</i><sub>s</sub> = <strong>{wks:.2f}</strong> m<sup>1/3</sup>/s · "
                f"rango espacial [{_fmt(roughness_summary.get('n_min_basin'), '{:.3f}')}, "
                f"{_fmt(roughness_summary.get('n_max_basin'), '{:.3f}')}] ({cust_cnt} clase(s) editadas por el usuario). "
                "La capa vectorial <code>rugosidad_manning.shp</code> y las tablas auxiliares "
                "(<code>iber_usos_manning.txt</code>, <code>hecras_manning_table.csv</code>) quedan listas para "
                "importación directa en HEC-RAS 2D (RAS Mapper), Iber, TELEMAC-2D y Delft3D.</div>"
                + (
                    "<figure class=\"fig-block fig-wide\">"
                    f'<img src="data:image/png;base64,{fig_rough}" alt="Coeficiente de Manning n por cobertura y rango bibliográfico">'
                    f"<figcaption>Figura {fig_r_num}. Coeficiente de rugosidad de Manning <i>n</i> adoptado por clase CLC frente al rango bibliográfico de referencia (los valores personalizados por el usuario se resaltan en ámbar con *).</figcaption></figure>"
                    if fig_rough
                    else ""
                )
                + map_rough_html
                + rough_table_html
                + "</section>"
            )

        sub_lc_html = ""
        if subbasins_summary:
            s_rows = []
            cn_vals_s = [float(sb.get("cn_amc2", 0.0)) for sb in subbasins_summary]
            n_vals_s = [float(sb.get("manning_n_surface", 0.05) or 0.05) for sb in subbasins_summary]
            for sb in subbasins_summary:
                n_s = float(sb.get("manning_n_surface", 0.05) or 0.05)
                ks_s = (1.0 / n_s) if n_s > 1e-6 else 0.0
                s_rows.append(
                    "<tr>"
                    f"<td><strong>{escape(str(sb.get('id', '')))}</strong></td>"
                    f"<td>{escape(str(sb.get('outlet_node', '')))}</td>"
                    f'<td class="num">{float(sb.get("area_km2", 0.0)):.4f}</td>'
                    f'<td class="num">{float(sb.get("area_pct", 0.0)):.1f}%</td>'
                    f'<td class="num">{float(sb.get("cn_amc2", 0.0)):.1f}</td>'
                    f'<td class="num">{n_s:.3f}</td>'
                    f'<td class="num">{ks_s:.1f}</td>'
                    "</tr>"
                )
            sub_lc_html = (
                '<section id="subcuencas-clc" class="section-panel">'
                "<h2>Resumen de CN y Rugosidad Hidráulica por Subcuenca (Modo Semi-distribuido)</h2>"
                f'<p class="prose">Al discretizar la cuenca en <strong>{len(subbasins_summary)} subcuencas</strong>, '
                "los parámetros de cobertura y fricción superficial se extraen de forma zonal (ponderada por área) sobre cada unidad: "
                f"el Número de Curva local varía entre <strong>{min(cn_vals_s):.1f}</strong> y <strong>{max(cn_vals_s):.1f}</strong> "
                f"(AMC-II) y la rugosidad superficial de Manning <i>n</i> oscila entre <strong>{min(n_vals_s):.3f}</strong> y "
                f"<strong>{max(n_vals_s):.3f}</strong>. Evaluar las pérdidas SCS-CN de manera local evita el sesgo no lineal de "
                "promediar coberturas impermeables con zonas boscosas en un único CN agregado (desigualdad de Jensen).</p>"
                '<div class="table-wrap"><table class="compact-table"><thead><tr>'
                "<th>Subcuenca</th><th>Nodo salida</th><th class=\"num\">Área (km²)</th><th class=\"num\">% Cuenca</th>"
                "<th class=\"num\">CN local (AMC-II)</th><th class=\"num\">Manning <i>n</i></th><th class=\"num\">Strickler <i>K</i><sub>s</sub></th>"
                "</tr></thead><tbody>" + "".join(s_rows) + "</tbody></table></div></section>"
            )

        def _img(b64: Optional[str], alt: str, cap: str, wide: bool = False) -> str:
            if not b64:
                return ""
            cls_fig = "fig-block fig-wide" if wide else "fig-block"
            return (
                f'<figure class="{cls_fig}">'
                f'<img src="data:image/png;base64,{b64}" alt="{escape(alt)}">'
                f"<figcaption>{escape(cap)}</figcaption></figure>"
            )

        svg_leaf = (
            '<svg class="brand-icon" width="24" height="24" viewBox="0 0 24 24" '
            'fill="none" stroke="currentColor" stroke-width="1.75" aria-hidden="true">'
            '<path d="M11 20A7 7 0 0 1 9.8 6.1C15.5 5 17 4.48 19 2c1 2 2 4.18 2 8 0 5.5-4.78 10-10 10z"></path>'
            '<path d="M2 21c0-3 1.85-5.36 5.08-6C9.5 14.52 12 13 13 12"></path></svg>'
        )

        ref_num = str(4 + (1 if cn_active else 0) + (1 if c_active else 0) + (1 if rough_active else 0))

        return localize_report_html(f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Informe de Cobertura de la Tierra (CLC Colombia) — {escape(basin_name)}</title>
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

.analysis-box {{
  background-color: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 10px 14px;
  margin: 10px 0 14px 0;
  font-size: 0.88rem;
  color: var(--text-primary);
  max-width: 82ch;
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

tbody tr.row-highlight {{
  background-color: var(--bg-highlight);
}}

th.num, td.num {{
  text-align: right;
  font-family: var(--font-mono);
  font-size: 0.81rem;
}}

.fig-block {{
  margin: 14px 0 6px 0;
  padding: 0;
}}

.fig-block img {{
  width: 100%;
  max-width: 660px;
  height: auto;
  display: block;
  margin: 0 auto;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
}}

.fig-block.fig-wide img {{
  max-width: 780px;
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
      {svg_leaf}
      <h1>HydroTorrens — Informe de Cobertura de la Tierra (CLC Colombia)</h1>
    </div>
    <p class="header-meta">Cuenca: <strong>{escape(basin_name)}</strong> | Fuente: {escape(source_label)} ({escape(clc_level_label)}) | Autoría técnica: {escape(author)} | Generado: {now_str}</p>
  </div>
</header>

<div class="layout-shell">
  <nav class="toc-nav" aria-label="Índice del informe de cobertura">
    <p class="toc-title">Contenido</p>
    <ul>
      <li><a href="#resumen">1. Resumen ejecutivo</a></li>
      <li><a href="#detalle">2. Distribución detallada CLC</a></li>
      <li><a href="#macro">3. Macro-grupos Nivel 1</a></li>
      {cn_toc_html}
      {c_toc_html}
      {rough_toc_html}
      <li><a href="#referencias">{ref_num}. Referencias verificadas</a></li>
    </ul>
  </nav>

  <main class="main-content">
    <section id="resumen" class="kpi-grid" aria-label="Indicadores principales de cobertura">
      <div class="kpi-item"><p class="kpi-label">Área de la cuenca</p><p class="kpi-value">{total_area_km2:.4f} km²</p></div>
      <div class="kpi-item"><p class="kpi-label">Área en hectáreas</p><p class="kpi-value">{total_area_ha:.2f} ha</p></div>
      <div class="kpi-item"><p class="kpi-label">Cobertura dominante</p><p class="kpi-value">{escape(dom_txt)}</p></div>
      <div class="kpi-item"><p class="kpi-label">Clases CLC identificadas</p><p class="kpi-value">{len(stats)}</p></div>
      <div class="kpi-item"><p class="kpi-label">Diversidad Shannon (<i>H</i>&prime;)</p><p class="kpi-value">{h_shannon:.3f}</p></div>
      <div class="kpi-item"><p class="kpi-label">Fracción impermeable est.</p><p class="kpi-value">{imp_pct:.1f}%</p></div>
      {cn_kpi_html}
      {c_kpi_html}
      {rough_kpi_html}
    </section>

    <section id="detalle" class="section-panel">
      <h2>2. Distribución detallada de coberturas (CORINE Land Cover Colombia)</h2>
      <p class="prose">
        La clasificación de coberturas sigue la leyenda nacional CORINE Land Cover (CLC) adaptada para Colombia
        por el IDEAM (2010), estructurada jerárquicamente en tres niveles (desde 5 macro-grupos en Nivel 1 hasta
        unidades detalladas en Nivel 3). La diversidad paisajística se resume mediante el índice de entropía de
        Shannon (<i>H</i>&prime;), que crece conforme aumenta el número de coberturas y se equilibra su participación espacial.
      </p>
      <p class="prose">{format_math_html(narr['landscape'])}</p>
      {map_clc_html}
      {_img(fig_bars, "Distribución detallada de coberturas CLC Colombia", "Figura 1. Distribución de áreas y porcentajes por categoría oficial CORINE Land Cover Colombia.", wide=True)}
      {detail_table_html}
    </section>

    <section id="macro" class="section-panel">
      <h2>3. Síntesis por macro-grupos (Nivel 1 CLC) e interpretación hidrológica</h2>
      <div class="analysis-box"><strong>Interpretación hidrológica:</strong> {format_math_html(narr['hydrology'])}</div>
      {_img(fig_l1, "Síntesis por macro-grupos CLC Nivel 1", "Figura 2. Composición porcentual de la cuenca agrupada en los 5 macro-grupos CORINE Land Cover Nivel 1.", wide=True)}
      {l1_table_html}
    </section>

    {cn_section_html}
    {c_section_html}
    {rough_section_html}
    {sub_lc_html}

    <section id="referencias" class="section-panel">
      <h2>{ref_num}. Referencias metodológicas verificadas</h2>
      <ol class="ref-list">
        <li>Bladé, E., Cea, L., Corestein, G., Escolano, E., Puertas, J., Vázquez-Cendón, E., Dolz, J., &amp; Coll, A. (2014). Iber: herramienta de simulación numérica del flujo en ríos. <em>Revista Internacional de Métodos Numéricos para Cálculo y Diseño en Ingeniería</em>, 30(1), 1–10.</li>
        <li>Chow, V. T. (1959). <em>Open-Channel Hydraulics</em>. McGraw-Hill, New York.</li>
        <li>Chow, V. T., Maidment, D. R., &amp; Mays, L. W. (1988). <em>Applied Hydrology</em> (Tabla 15.1.1). McGraw-Hill, New York.</li>
        <li>IDEAM (2010). <em>Leyenda Nacional de Coberturas de la Tierra. Metodología CORINE Land Cover adaptada para Colombia Escala 1:100.000</em>. Instituto de Hidrología, Meteorología y Estudios Ambientales, Bogotá D.C.</li>
        <li>INVIAS (2009). <em>Manual de Drenaje para Carreteras</em>. Instituto Nacional de Vías, República de Colombia.</li>
        <li>Kalyanapu, A. J., Burian, S. J., &amp; McPherson, T. N. (2009). Effect of land use-based surface roughness on hydrologic model output. <em>Journal of Spatial Hydrology</em>, 9(2), 51–71.</li>
        <li>OpenStreetMap Contributors (2025). <em>OpenStreetMap Data (Overpass API)</em>. Licencia ODbL.</li>
        <li>Suárez, J. (2001). <em>Control de erosión en zonas tropicales</em>. Instituto de Investigaciones sobre Erosión y Deslizamientos e Ingeniería de Suelos Ltda., Bucaramanga, Colombia.</li>
        <li>USACE (2024). <em>HEC-RAS 2D Modeling User's Manual</em>. U.S. Army Corps of Engineers, Hydrologic Engineering Center (HEC).</li>
        <li>USDA-NRCS (1986). <em>Urban Hydrology for Small Watersheds — Technical Release 55 (TR-55)</em>. Soil Conservation Service, U.S. Department of Agriculture.</li>
        <li>USDA-NRCS (2004). <em>National Engineering Handbook, Part 630: Hydrology</em>, Chapter 9 (Hydrologic Soil-Cover Complexes).</li>
        <li>Zanaga, D., Van De Kerchove, R., Daems, D., De Keersmaecker, W., Brockmann, C., Kirches, G., Wevers, J., Cartus, O., Santoro, M., Fritz, S., Lesiv, M., Herold, M., Tsendbazar, N.-E., Xu, P., Ramoino, F., &amp; Arino, O. (2022). <em>ESA WorldCover 10 m 2021 v200</em>. Zenodo. https://doi.org/10.5281/zenodo.7254221</li>
      </ol>
    </section>

    <footer class="report-footer">
      Generado automáticamente por HydroTorrens v3.1 para QGIS 4.x (Qt6) — Uso técnico y académico.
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
        *,
        basin_name: str,
        stats: list[dict],
        source_label: str = "IDEAM WFS (CORINE Land Cover 1:100 000)",
        clc_level_label: str = "Nivel 3",
        osm_counts: Optional[dict] = None,
        cn_summary: Optional[dict] = None,
        runoff_c_summary: Optional[dict] = None,
        roughness_summary: Optional[dict] = None,
        subbasins_summary: Optional[list[dict]] = None,
        map_figures: Optional[dict] = None,
    ) -> str:
        out = Path(output_html_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        html = cls.render_html(
            basin_name=basin_name,
            stats=stats,
            source_label=source_label,
            clc_level_label=clc_level_label,
            osm_counts=osm_counts,
            cn_summary=cn_summary,
            runoff_c_summary=runoff_c_summary,
            roughness_summary=roughness_summary,
            subbasins_summary=subbasins_summary,
            map_figures=map_figures,
        )
        out.write_text(html, encoding="utf-8")
        return out.as_posix()
