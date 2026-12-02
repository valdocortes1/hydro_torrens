# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Tipografía Matemática HTML5 Nativa para Informes HydroTorrens
 Archivo: core/report_math.py
 Autor: Edison Osvaldo Olaya Cortes (HydroTorrens — PyQGIS 4 / Qt6)

 Convierte expresiones, variables y parámetros hidrológicos/morfométricos
 (S_TS, L_i/√S_i, Z_media²/A, S = ks·A^(-θ), t_c,Pe, tL, Tc, Tr, P24h, etc.)
 en tipografía matemática HTML5 limpia (<i>, <sub>, <sup>, entidades Unicode)
 100 % offline sin dependencias externas (sin MathJax ni KaTeX) y sin alterar
 el texto técnico en español.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

from html import escape
import re


MATH_CSS = """
.math-expr {
  font-family: "Cambria Math", "STIX Two Text", "Times New Roman", Georgia, serif;
  white-space: nowrap;
}

.math-block {
  font-family: "Cambria Math", "STIX Two Text", "Times New Roman", Georgia, serif;
  font-size: 0.96rem;
  letter-spacing: 0.01em;
}

sub, sup {
  font-size: 0.74em;
  line-height: 0;
  position: relative;
  vertical-align: baseline;
}

sup {
  top: -0.42em;
}

sub {
  bottom: -0.22em;
}
"""


# Sustituciones ordenadas de expresiones compuestas a símbolos individuales.
# Todas operan sobre texto ya escapado con html.escape().
_MATH_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # --- Fórmulas compuestas frecuentes ---
    (
        re.compile(r"\bS\s*=\s*k_?s\s*[·*]\s*A\^\([−-]θ\)"),
        '<span class="math-expr"><i>S</i> = <i>k</i><sub>s</sub> &middot; <i>A</i><sup>&minus;&theta;</sup></span>',
    ),
    (
        re.compile(r"\bL_?i\s*/\s*√S_?i\b"),
        '<span class="math-expr"><i>L</i><sub>i</sub>/&radic;<i>S</i><sub>i</sub></span>',
    ),
    (
        re.compile(r"\bZ_media²\s*/\s*A\b"),
        '<span class="math-expr"><i>Z</i><sub>media</sub><sup>2</sup>/<i>A</i></span>',
    ),
    (
        re.compile(r"\bCo\s*=\s*Z_media²/A\b"),
        '<span class="math-expr"><i>C</i><sub>o</sub> = <i>Z</i><sub>media</sub><sup>2</sup>/<i>A</i></span>',
    ),
    (
        re.compile(r"\bFf\s*=\s*A/Lb²\b"),
        '<span class="math-expr"><i>F</i><sub>f</sub> = <i>A</i>/<i>L</i><sub>b</sub><sup>2</sup></span>',
    ),
    (
        re.compile(r"\bAf\s*=\s*100\s*·\s*Ad/At\b"),
        '<span class="math-expr"><i>A</i><sub>f</sub> = 100 &middot; <i>A</i><sub>d</sub>/<i>A</i><sub>t</sub></span>',
    ),
    (
        re.compile(r"\bR\s*/\s*\(Tc\s*\+\s*R\)"),
        '<span class="math-expr"><i>R</i>/(<i>T</i><sub>c</sub> + <i>R</i>)</span>',
    ),
    (
        re.compile(r"\bt_c,Pe\b"),
        '<i>t</i><sub>c,<i>P</i><sub>e</sub></sub>',
    ),
    (
        re.compile(r"\bTc_med\b"),
        '<i>T</i><sub>c,med</sub>',
    ),
    (
        re.compile(r"\bS_TS\b"),
        '<i>S</i><sub>TS</sub>',
    ),
    (
        re.compile(r"\bS_LR\b"),
        '<i>S</i><sub>LR</sub>',
    ),
    (
        re.compile(r"\bS_cuenca\b"),
        '<i>S</i><sub>cuenca</sub>',
    ),
    (
        re.compile(r"\bS_cauce\b"),
        '<i>S</i><sub>cauce</sub>',
    ),
    (
        re.compile(r"\bS_ladera\b"),
        '<i>S</i><sub>ladera</sub>',
    ),
    (
        re.compile(r"\bS_i\b"),
        '<i>S</i><sub>i</sub>',
    ),
    (
        re.compile(r"\bL_i\b"),
        '<i>L</i><sub>i</sub>',
    ),
    (
        re.compile(r"\bZ_media\b"),
        '<i>Z</i><sub>media</sub>',
    ),
    (
        re.compile(r"\bAD_sup\b"),
        '<i>A</i><sub>R</sub><sup>2</sup>',
    ),
    (
        re.compile(r"\bA_R²\b"),
        '<i>A</i><sub>R</sub><sup>2</sup>',
    ),
    (
        re.compile(r"\bA_R\^2\b"),
        '<i>A</i><sub>R</sub><sup>2</sup>',
    ),
    # --- Relaciones y cocientes ---
    (
        re.compile(r"\bLca/Lc\b"),
        '<span class="math-expr"><i>L</i><sub>ca</sub>/<i>L</i><sub>c</sub></span>',
    ),
    (
        re.compile(r"\bLc/Lb\b"),
        '<span class="math-expr"><i>L</i><sub>c</sub>/<i>L</i><sub>b</sub></span>',
    ),
    (
        re.compile(r"\btL/Tc\b"),
        '<span class="math-expr"><i>t</i><sub>L</sub>/<i>T</i><sub>c</sub></span>',
    ),
    (
        re.compile(r"\bQ500/Q10\b"),
        '<span class="math-expr"><i>Q</i><sub>500</sub>/<i>Q</i><sub>10</sub></span>',
    ),
    (
        re.compile(r"\bQ\(t\)\b"),
        '<i>Q</i>(<i>t</i>)',
    ),
    (
        re.compile(r"\bPe\(t\)\b"),
        '<i>P</i><sub>e</sub>(<i>t</i>)',
    ),
    (
        re.compile(r"\bW\(x\)\b"),
        '<i>W</i>(<i>x</i>)',
    ),
    (
        re.compile(r"\bDd\(Au\)"),
        '<i>D</i><sub>d</sub>(<i>A</i><sub>u</sub>)',
    ),
    (
        re.compile(r"\bQ\(Tr\)"),
        '<i>Q</i>(<i>T</i><sub>r</sub>)',
    ),
    (
        re.compile(r"\bC\(Tr\)"),
        '<i>C</i>(<i>T</i><sub>r</sub>)',
    ),
    (
        re.compile(r"\bI\(d,\s*Tr\)"),
        '<i>I</i>(<i>d</i>, <i>T</i><sub>r</sub>)',
    ),
    (
        re.compile(r"\bi\(t,\s*Tr\)"),
        '<i>i</i>(<i>t</i>, <i>T</i><sub>r</sub>)',
    ),
    (
        re.compile(r"\bP\(t\)/P\(60\)"),
        '<i>P</i>(<i>t</i>)/<i>P</i>(60)',
    ),
    # --- Exponentes explícitos con ^ ---
    (
        re.compile(r"S\[mm/m\]\^\(1/4\)"),
        '<i>S</i><sub>[mm/m]</sub><sup>1/4</sup>',
    ),
    (
        re.compile(r"\bA\^\(3/4\)"),
        '<i>A</i><sup>3/4</sup>',
    ),
    (
        re.compile(r"\bA\^0\.75\b"),
        '<i>A</i><sup>0.75</sup>',
    ),
    (
        re.compile(r"\bT\^b\b"),
        '<i>T</i><sup><i>b</i></sup>',
    ),
    (
        re.compile(r"\bM\^d\b"),
        '<i>M</i><sup><i>d</i></sup>',
    ),
    (
        re.compile(r"\(t\s*/\s*60\)\^c"),
        '(<i>t</i>/60)<sup><i>c</i></sup>',
    ),
    (
        re.compile(r"\bT_?r\^m\b"),
        '<i>T</i><sub>r</sub><sup><i>m</i></sup>',
    ),
    (
        re.compile(r"\bT_?r\^([0-9.]+)\b"),
        r'<i>T</i><sub>r</sub><sup>\1</sup>',
    ),
    (
        re.compile(r"\bT\^([0-9.]+)\b"),
        r'<i>T</i><sup>\1</sup>',
    ),
    (
        re.compile(r"\bt\^([0-9.]+)\b"),
        r'<i>t</i><sup>\1</sup>',
    ),
    (
        re.compile(r"\bt\^n\b"),
        '<i>t</i><sup><i>n</i></sup>',
    ),
    # --- Símbolos hidrológicos y morfométricos con subíndice ---
    (re.compile(r"\bP24h\b"), "<i>P</i><sub>24h</sub>"),
    (re.compile(r"\bP_24h\b"), "<i>P</i><sub>24h</sub>"),
    (re.compile(r"\bP10\b"), "<i>P</i><sub>10</sub>"),
    (re.compile(r"\bP_10\b"), "<i>P</i><sub>10</sub>"),
    (re.compile(r"\bQ(2|5|10|15|20|25|50|100|200|500)\b"), r"<i>Q</i><sub>\1</sub>"),
    (re.compile(r"\bV(2|5|10|15|20|25|50|100|200|500)\b"), r"<i>V</i><sub>\1</sub>"),
    (re.compile(r"\bCN\s+II\b"), "<i>CN</i><sub>II</sub>"),
    (re.compile(r"\bCN_II\b"), "<i>CN</i><sub>II</sub>"),
    (re.compile(r"\bTc\b"), "<i>T</i><sub>c</sub>"),
    (re.compile(r"\bTr\b"), "<i>T</i><sub>r</sub>"),
    (re.compile(r"\btL\b"), "<i>t</i><sub>L</sub>"),
    (re.compile(r"\bT_c\b"), "<i>T</i><sub>c</sub>"),
    (re.compile(r"\bT_r\b"), "<i>T</i><sub>r</sub>"),
    (re.compile(r"\bt_L\b"), "<i>t</i><sub>L</sub>"),
    (re.compile(r"\bt_p\b"), "<i>t</i><sub>p</sub>"),
    (re.compile(r"\btp\b"), "<i>t</i><sub>p</sub>"),
    (re.compile(r"\bqp\b"), "<i>q</i><sub>p</sub>"),
    (re.compile(r"\bQp\b"), "<i>Q</i><sub>p</sub>"),
    (re.compile(r"\bPe\b"), "<i>P</i><sub>e</sub>"),
    (re.compile(r"\bIa\b"), "<i>I</i><sub>a</sub>"),
    (re.compile(r"\bKc\b"), "<i>K</i><sub>c</sub>"),
    (re.compile(r"\bFf\b"), "<i>F</i><sub>f</sub>"),
    (re.compile(r"\bRc\b"), "<i>R</i><sub>c</sub>"),
    (re.compile(r"\bAf\b"), "<i>A</i><sub>f</sub>"),
    (re.compile(r"\bRf\b"), "<i>R</i><sub>f</sub>"),
    (re.compile(r"\bNu\b"), "<i>N</i><sub>u</sub>"),
    (re.compile(r"\bLt\b"), "<i>L</i><sub>t</sub>"),
    (re.compile(r"\bLm\b"), "<i>L</i><sub>m</sub>"),
    (re.compile(r"\bDd\b"), "<i>D</i><sub>d</sub>"),
    (re.compile(r"\bFs\b"), "<i>F</i><sub>s</sub>"),
    (re.compile(r"\bDt\b"), "<i>D</i><sub>t</sub>"),
    (re.compile(r"\bRb\b"), "<i>R</i><sub>b</sub>"),
    (re.compile(r"\bLc\b"), "<i>L</i><sub>c</sub>"),
    (re.compile(r"\bLca\b"), "<i>L</i><sub>ca</sub>"),
    (re.compile(r"\bLb\b"), "<i>L</i><sub>b</sub>"),
    (re.compile(r"\bAu\b"), "<i>A</i><sub>u</sub>"),
    (re.compile(r"\bRn\b"), "<i>R</i><sub>n</sub>"),
    (re.compile(r"\bCo\b"), "<i>C</i><sub>o</sub>"),
    (re.compile(r"\bCt\b"), "<i>C</i><sub>t</sub>"),
    (re.compile(r"\bCp\b"), "<i>C</i><sub>p</sub>"),
    (re.compile(r"\bks\b"), "<i>k</i><sub>s</sub>"),
    (re.compile(r"\bHI\b"), "<i>HI</i>"),
    (re.compile(r"\bR²\b"), "<i>R</i><sup>2</sup>"),
    (re.compile(r"\bH&#x27;|\bH'"), "<i>H</i>&prime;"),
    # Símbolos que podrían coincidir con palabras en español: solo en contexto matemático explícito
    (re.compile(r"\(Re\)"), "(<i>R</i><sub>e</sub>)"),
    (re.compile(r"\bRe\s*="), "<i>R</i><sub>e</sub> ="),
    (re.compile(r"\(Lo\)"), "(<i>L</i><sub>o</sub>)"),
    (re.compile(r"\bLo\s*="), "<i>L</i><sub>o</sub> ="),
    (re.compile(r"\(Id\)"), "(<i>I</i><sub>d</sub>)"),
    (re.compile(r"\bId\s*="), "<i>I</i><sub>d</sub> ="),
    (re.compile(r"\(If\)"), "(<i>I</i><sub>f</sub>)"),
    (re.compile(r"\bIf\s*="), "<i>I</i><sub>f</sub> ="),
    (re.compile(r"\(Si\)"), "(<i>S</i><sub>i</sub>)"),
    (re.compile(r"\bSi\s*="), "<i>S</i><sub>i</sub> ="),
    (re.compile(r"\(h/H\)"), "(<i>h</i>/<i>H</i>)"),
    (re.compile(r"\(a/A\)"), "(<i>a</i>/<i>A</i>)"),
    (re.compile(r"\bH\s*="), "<i>H</i> ="),
    (re.compile(r"\bR\s*="), "<i>R</i> ="),
    (re.compile(r"\bR\s*≈"), "<i>R</i> &approx;"),
    (re.compile(r"\bS\s*="), "<i>S</i> ="),
    (re.compile(r"\bA\s*(&lt;=?|&gt;=?|≤|≥)\s*"), r"<i>A</i> \1 "),
    (re.compile(r"\bn\s*(&lt;=?|&gt;=?|≤|≥)\s*([0-9]+)"), r"<i>n</i> \1 \2"),
    (re.compile(r"\bp\s*(&lt;=?|&gt;=?|≤|≥)\s*(0\.[0-9]+)"), r"<i>p</i> \1 \2"),
    (re.compile(r"\bξ\s*(&lt;=?|&gt;=?|≤|≥)\s*"), r"<i>&xi;</i> \1 "),
    (re.compile(r"\bθ\s*(&lt;=?|&gt;=?|≤|≥|=)\s*"), r"<i>&theta;</i> \1 "),
    (re.compile(r"\bλ\s*=\s*"), "<i>&lambda;</i> = "),
)


def format_math_html(raw_text: str) -> str:
    """
    Escapa el texto HTML de forma segura y aplica tipografía matemática HTML5
    nativa (<i>, <sub>, <sup>) a variables, parámetros y ecuaciones hidrológicas.
    """
    if not raw_text:
        return ""
    out = escape(str(raw_text))
    for pattern, repl in _MATH_PATTERNS:
        out = pattern.sub(repl, out)
    return out


# ---------------------------------------------------------------------------
# COMPONENTE HTML AUTOCONTENIDO PARA LÁMINAS CARTOGRÁFICAS + VISOR LIGHTBOX
# (100 % Python estándar — sin importar QGIS en pruebas o renderizado puro)
# ---------------------------------------------------------------------------

MAP_STYLE_SHORT_LABELS: dict[str, str] = {
    "consultoria": "Consultoría Moderna",
    "academico": "Académico Q1",
    "normativo": "Normativo IGAC/ANLA",
}

MAP_PLATE_CSS = """
:root {
  --ht-map-surface: #ffffff;
  --ht-map-border: #cbd5e1;
  --ht-map-primary: #0e2841;
  --ht-map-muted: #475569;
  --ht-map-accent: #156082;
  --ht-lb-bg: rgba(15, 23, 42, 0.88);
  --ht-lb-cap: #f8fafc;
}
.map-plate-card {
  margin: 18px 0 22px 0;
  padding: 14px 16px 12px 16px;
  background: var(--surface, var(--ht-map-surface));
  border: 1px solid var(--border, var(--ht-map-border));
  border-radius: 10px;
}
.map-plate-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.map-plate-title {
  font-weight: 700;
  font-size: 0.96rem;
  color: var(--primary, var(--ht-map-primary));
}
.map-plate-meta {
  font-size: 0.78rem;
  color: var(--muted, var(--ht-map-muted));
  font-variant-numeric: tabular-nums;
}
.map-plate-img {
  display: block;
  width: 100%;
  height: auto;
  border: 1px solid var(--border, var(--ht-map-border));
  border-radius: 6px;
  cursor: zoom-in;
  background: var(--surface, var(--ht-map-surface));
}
.map-plate-caption {
  margin-top: 9px;
  font-size: 0.84rem;
  line-height: 1.5;
  color: var(--muted, var(--ht-map-muted));
  text-align: justify;
}
.map-plate-hint {
  display: inline-block;
  margin-left: 6px;
  font-size: 0.76rem;
  color: var(--accent, var(--ht-map-accent));
}
.ht-lightbox {
  display: none;
  position: fixed;
  inset: 0;
  z-index: 9999;
  background: var(--ht-lb-bg);
  padding: 20px;
  box-sizing: border-box;
  align-items: center;
  justify-content: center;
  flex-direction: column;
  cursor: zoom-out;
}
.ht-lightbox.open {
  display: flex;
}
.ht-lightbox img {
  max-width: 96vw;
  max-height: 88vh;
  border-radius: 6px;
  background: var(--ht-map-surface);
  box-shadow: 0 20px 60px rgba(0, 0, 0, 0.45);
}
.ht-lightbox-cap {
  margin-top: 10px;
  color: var(--ht-lb-cap);
  font-size: 0.86rem;
  max-width: 90vw;
  text-align: center;
}
@media print {
  .map-plate-card { break-inside: avoid; page-break-inside: avoid; }
  .map-plate-hint, .ht-lightbox { display: none !important; }
}
"""

MAP_LIGHTBOX_HTML = """
<div id="ht-lightbox" class="ht-lightbox" onclick="this.classList.remove('open')">
  <img id="ht-lightbox-img" src="" alt="Vista ampliada de mapa cartográfico">
  <div id="ht-lightbox-cap" class="ht-lightbox-cap"></div>
</div>
<script>
(function(){
  var lb = document.getElementById('ht-lightbox');
  var lbImg = document.getElementById('ht-lightbox-img');
  var lbCap = document.getElementById('ht-lightbox-cap');
  if (!lb || !lbImg) return;
  document.addEventListener('click', function(ev){
    var el = ev.target;
    if (el && el.classList && el.classList.contains('map-plate-img')) {
      lbImg.src = el.src;
      lbCap.textContent = el.getAttribute('data-caption') || el.alt || '';
      lb.classList.add('open');
    }
  });
  document.addEventListener('keydown', function(ev){
    if (ev.key === 'Escape') lb.classList.remove('open');
  });
})();
</script>
"""


def render_map_plate_html(
    plate: dict | None,
    extra_note_html: str = "",
) -> str:
    """Construye el bloque HTML autocontenido de una lámina cartográfica ampliable."""
    if not plate or not plate.get("b64"):
        return ""
    title_html = format_math_html(str(plate.get("title") or "Mapa cartográfico"))
    code = escape(str(plate.get("plate_code") or "Mapa"))
    scale = escape(str(plate.get("scale") or ""))
    crs = escape(str(plate.get("crs") or ""))
    style_key = str(plate.get("style") or "consultoria")
    style_name = escape(MAP_STYLE_SHORT_LABELS.get(style_key, "Consultoría Moderna"))
    caption_raw = str(plate.get("caption") or f"{code}. {plate.get('title', '')}.")
    caption_attr = escape(caption_raw)
    caption_html = format_math_html(caption_raw)

    meta_parts = [p for p in (f"Escala {scale}" if scale else "", crs, style_name) if p]
    if plate.get("png_400"):
        meta_parts.append("Lámina 400 DPI + PDF en mapas/")
    meta_str = " · ".join(meta_parts)

    note_block = f'<p class="map-plate-caption">{extra_note_html}</p>' if extra_note_html else ""
    return (
        f'<figure class="map-plate-card">'
        f'<div class="map-plate-head">'
        f'<span class="map-plate-title">{code} — {title_html}</span>'
        f'<span class="map-plate-meta">{meta_str}</span>'
        f'</div>'
        f'<img class="map-plate-img" src="data:image/png;base64,{plate["b64"]}" '
        f'alt="{caption_attr}" data-caption="{caption_attr}" loading="lazy">'
        f'<figcaption class="map-plate-caption">{caption_html}'
        f'<span class="map-plate-hint">(clic para ampliar)</span></figcaption>'
        f'{note_block}'
        f'</figure>'
    )

