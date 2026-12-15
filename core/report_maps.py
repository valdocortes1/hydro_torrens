# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Motor Cartográfico Nativo para Informes HTML y Láminas 400 DPI (PyQGIS 4 / Qt6)
 Archivo: core/report_maps.py

 Genera mapas cartográficos profesionales mediante QgsPrintLayout y
 QgsLayoutExporter sobre un QgsProject() aislado (sin alterar el lienzo ni el
 árbol de capas activo del usuario). Soporta 3 estilos seleccionables:
   - "consultoria": Consultoría Técnica Moderna (paleta HydroTorrens)
   - "academico":   Académico / Tesis Q1 (UNAL / AGU / Elsevier)
   - "normativo":   Plancha Normativa Colombiana (IGAC / ANLA)

 Estrategia de resolución y portabilidad:
   - HTML autocontenido: PNG embebido en Base64 a 300 DPI (portátil y ágil).
   - Láminas independientes (opcional): PNG a 400 DPI + PDF vectorial en
     subcarpeta mapas/ listos para Word, LaTeX o anexos cartográficos.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import base64
from datetime import datetime
import logging
import math
import os
import tempfile
from typing import Any, Callable, Optional

from .i18n import is_english, tr_text

_LOGGER = logging.getLogger(__name__)

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QFont, QFontDatabase
from qgis.core import (
    Qgis,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsDataSourceUri,
    QgsFeature,
    QgsField,
    QgsFillSymbol,
    QgsGeometry,
    QgsGraduatedSymbolRenderer,
    QgsLayoutExporter,
    QgsLayoutItemLabel,
    QgsLayoutItemLegend,
    QgsLayoutItemMap,
    QgsLayoutItemMapGrid,
    QgsLayoutItemPage,
    QgsLayoutItemPicture,
    QgsLayoutItemScaleBar,
    QgsLayoutItemShape,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsLegendStyle,
    QgsLineSymbol,
    QgsMarkerSymbol,
    QgsPalLayerSettings,
    QgsPointXY,
    QgsPrintLayout,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsRendererCategory,
    QgsRendererRange,
    QgsSettings,
    QgsSingleSymbolRenderer,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
    QgsVectorTileLayer,
)

from .clc_colors import normalize_clc_code
from .hybrid_land_cover import lookup_clc_cn
from .report_math import MAP_LIGHTBOX_HTML, MAP_PLATE_CSS, render_map_plate_html
from .symbology import HydrologySymbology


# ---------------------------------------------------------------------------
# CONSTANTES DE ESTILO Y PREFERENCIAS PERSISTENTES (QgsSettings)
# ---------------------------------------------------------------------------

MAP_STYLE_CONSULTORIA = "consultoria"
MAP_STYLE_ACADEMICO = "academico"
MAP_STYLE_NORMATIVO = "normativo"

MAP_STYLE_ORDER: tuple[str, ...] = (
    MAP_STYLE_CONSULTORIA,
    MAP_STYLE_ACADEMICO,
    MAP_STYLE_NORMATIVO,
)

MAP_STYLE_SPECS: dict[str, dict[str, Any]] = {
    MAP_STYLE_CONSULTORIA: {
        "id": MAP_STYLE_CONSULTORIA,
        "name": "Consultoría Técnica Moderna",
        "short_name": "Consultoría Moderna",
        "badge": "Recomendado",
        "description": (
            "Paleta institucional azul marino (#0E2841 / #156082), panel lateral "
            "limpio, grilla métrica sutil y encabezado técnico compacto. Ideal para "
            "informes de consultoría, interventoría y entregables a clientes."
        ),
        "primary": "#0e2841",
        "accent": "#156082",
        "panel_bg": "#f8fafc",
        "border": "#cbd5e1",
        "text": "#0f172a",
        "muted": "#475569",
        "grid_color": "#64748b",
        "frame_color": "#334155",
    },
    MAP_STYLE_ACADEMICO: {
        "id": MAP_STYLE_ACADEMICO,
        "name": "Académico / Tesis Q1 (UNAL · AGU)",
        "short_name": "Académico Q1",
        "badge": "Tesis / Artículo",
        "description": (
            "Composición minimalista de revista científica: marco negro fino "
            "(0.30 mm), marcas exteriores de coordenadas sin grilla invasiva y "
            "leyenda sobria sin mancheta comercial (para pies de figura APA 7)."
        ),
        "primary": "#111827",
        "accent": "#1f2937",
        "panel_bg": "#ffffff",
        "border": "#111827",
        "text": "#111827",
        "muted": "#4b5563",
        "grid_color": "#9ca3af",
        "frame_color": "#111827",
    },
    MAP_STYLE_NORMATIVO: {
        "id": MAP_STYLE_NORMATIVO,
        "name": "Plancha Normativa Colombiana (IGAC / ANLA)",
        "short_name": "Normativo IGAC/ANLA",
        "badge": "EIA / Permisos",
        "description": (
            "Doble marco perimetral, marco de coordenadas tipo cebra, cuadrícula "
            "completa rotulada, bloque de especificaciones geodésicas y mancheta "
            "técnica estructurada para trámites ambientales y cartografía oficial."
        ),
        "primary": "#0f2942",
        "accent": "#1b4965",
        "panel_bg": "#ffffff",
        "border": "#0f2942",
        "text": "#0f172a",
        "muted": "#334155",
        "grid_color": "#94a3b8",
        "frame_color": "#0f2942",
    },
}

_SETTINGS_PREFIX = "HydroTorrens/report_maps"
_CACHED_FONT_FAMILY: Optional[str] = None

# Geometría canónica de lámina (mm) — relación 279.4 x 180 mm (ancho Carta,
# proporción panorámica 1.55 ideal tanto para HTML 300 DPI como plancha 400 DPI)
PAGE_W_MM = 279.4
PAGE_H_MM = 180.0
HTML_MAP_DPI = 280
PLATE_HIGH_DPI = 400

VERSATILES_MUTED_STYLE_URL = "https://tiles.versatiles.org/assets/styles/muted/style.json"
VERSATILES_OSM_VECTOR_URL = "https://tiles.versatiles.org/tiles/osm-vector/{z}/{x}/{y}"


def get_saved_map_prefs() -> dict[str, Any]:
    """Lee preferencias persistentes de mapas para reportes desde QgsSettings."""
    settings = QgsSettings()
    style = str(
        settings.value(f"{_SETTINGS_PREFIX}/style", MAP_STYLE_CONSULTORIA)
        or MAP_STYLE_CONSULTORIA
    ).strip().lower()
    if style not in MAP_STYLE_SPECS:
        style = MAP_STYLE_CONSULTORIA

    def _as_bool(raw: Any, default: bool) -> bool:
        if raw is None:
            return default
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("1", "true", "yes", "si", "sí")

    return {
        "style": style,
        "include_maps": _as_bool(
            settings.value(f"{_SETTINGS_PREFIX}/include_maps", True), True
        ),
        "export_400dpi": _as_bool(
            settings.value(f"{_SETTINGS_PREFIX}/export_400dpi", True), True
        ),
    }


def save_map_prefs(
    style: str,
    export_400dpi: bool = True,
    include_maps: bool = True,
) -> dict[str, Any]:
    """Guarda preferencias de estilo y resolución de mapas en QgsSettings."""
    clean_style = style if style in MAP_STYLE_SPECS else MAP_STYLE_CONSULTORIA
    settings = QgsSettings()
    settings.setValue(f"{_SETTINGS_PREFIX}/style", clean_style)
    settings.setValue(f"{_SETTINGS_PREFIX}/export_400dpi", bool(export_400dpi))
    settings.setValue(f"{_SETTINGS_PREFIX}/include_maps", bool(include_maps))
    return {
        "style": clean_style,
        "include_maps": bool(include_maps),
        "export_400dpi": bool(export_400dpi),
    }


# ---------------------------------------------------------------------------
# UTILIDADES INTERNAS (FUENTES, RECURSO SVG, GRILLA, ESCALA)
# ---------------------------------------------------------------------------

def _pick_font_family() -> str:
    """Selecciona la fuente sans-serif más limpia disponible en el equipo."""
    global _CACHED_FONT_FAMILY
    if _CACHED_FONT_FAMILY:
        return _CACHED_FONT_FAMILY
    try:
        available = set(QFontDatabase.families())
        for candidate in (
            "Segoe UI",
            "Calibri",
            "Arial",
            "Liberation Sans",
            "DejaVu Sans",
            "Helvetica",
        ):
            if candidate in available:
                _CACHED_FONT_FAMILY = candidate
                return candidate
    except Exception as exc:
        _LOGGER.debug("No se pudo consultar QFontDatabase: %s", exc)
    _CACHED_FONT_FAMILY = "Sans Serif"
    return _CACHED_FONT_FAMILY


def _north_arrow_svg_path() -> Optional[str]:
    """Devuelve la ruta al SVG autocontenido de la flecha de norte del plugin."""
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    svg = os.path.join(base_dir, "resources", "north_arrow.svg")
    return svg if os.path.isfile(svg) else None


def _make_text_format(
    size_pt: float,
    color_hex: str,
    bold: bool = False,
    italic: bool = False,
    family: Optional[str] = None,
) -> QgsTextFormat:
    """Construye un QgsTextFormat limpio compatible con QGIS 4 / Qt6."""
    font = QFont(family or _pick_font_family())
    font.setPointSizeF(float(size_pt))
    font.setWeight(QFont.Weight.Bold if bold else QFont.Weight.Normal)
    font.setItalic(bool(italic))
    tf = QgsTextFormat()
    tf.setFont(font)
    tf.setSize(float(size_pt))
    tf.setColor(QColor(color_hex))
    return tf


def _nice_step(span: float, target_divs: float = 4.8) -> float:
    """Calcula un paso limpio en la serie [1, 2, 2.5, 5] * 10^n."""
    if span <= 0 or not math.isfinite(span):
        return 100.0
    raw = span / max(target_divs, 2.0)
    exp = math.floor(math.log10(raw))
    base = 10.0 ** exp
    frac = raw / base
    for m in (1.0, 2.0, 2.5, 5.0, 10.0):
        if frac <= m * 1.12:
            return m * base
    return 10.0 * base


def _expand_extent_to_aspect(
    extent: QgsRectangle,
    map_w_mm: float,
    map_h_mm: float,
    pad_frac: float = 0.11,
) -> QgsRectangle:
    """Expande un QgsRectangle con margen y lo ajusta a la proporción del mapa."""
    w = max(extent.width(), 1e-6)
    h = max(extent.height(), 1e-6)
    cx = extent.center().x()
    cy = extent.center().y()

    w_pad = w * (1.0 + 2.0 * pad_frac)
    h_pad = h * (1.0 + 2.0 * pad_frac)

    target_ratio = map_w_mm / max(map_h_mm, 1.0)
    cur_ratio = w_pad / max(h_pad, 1e-9)

    if cur_ratio < target_ratio:
        w_pad = h_pad * target_ratio
    else:
        h_pad = w_pad / target_ratio

    return QgsRectangle(
        cx - w_pad / 2.0,
        cy - h_pad / 2.0,
        cx + w_pad / 2.0,
        cy + h_pad / 2.0,
    )


def _format_scale_den(scale_val: float) -> str:
    """Formatea la escala cartográfica como '1:25 000' o '1:5 000'."""
    if not scale_val or not math.isfinite(scale_val) or scale_val <= 0:
        return "1:N/D"
    if scale_val >= 10000:
        rounded = int(round(scale_val / 500.0) * 500)
    elif scale_val >= 1000:
        rounded = int(round(scale_val / 100.0) * 100)
    else:
        rounded = max(1, int(round(scale_val / 10.0) * 10))
    return f"1:{rounded:,}".replace(",", " ")


def _crs_summary(crs: QgsCoordinateReferenceSystem) -> tuple[str, str]:
    """Devuelve (authid_str, description_str) seguros para rótulo geodésico."""
    if not crs or not crs.isValid():
        return ("CRS local", "Sin proyección definida")
    auth = crs.authid() or "CRS personalizado"
    desc = crs.description() or auth
    return (auth, desc)


def _set_shape_rect(
    layout: QgsPrintLayout,
    x: float,
    y: float,
    w: float,
    h: float,
    fill_hex: str,
    stroke_hex: Optional[str] = None,
    stroke_mm: float = 0.25,
    fill_opacity: float = 1.0,
) -> QgsLayoutItemShape:
    """Agrega un rectángulo estilizado al layout en milímetros."""
    shape = QgsLayoutItemShape(layout)
    shape.setShapeType(QgsLayoutItemShape.Shape.Rectangle)
    shape.attemptMove(QgsLayoutPoint(x, y, Qgis.LayoutUnit.Millimeters))
    shape.attemptResize(QgsLayoutSize(w, h, Qgis.LayoutUnit.Millimeters))

    props: dict[str, str] = {
        "color": fill_hex if fill_hex != "transparent" else "255,255,255,0",
        "outline_style": "solid" if stroke_hex else "no",
    }
    if stroke_hex:
        props["outline_color"] = stroke_hex
        props["outline_width"] = f"{stroke_mm:.2f}"
        props["outline_width_unit"] = "MM"
    sym = QgsFillSymbol.createSimple(props)
    if fill_opacity < 1.0 and fill_hex != "transparent":
        sym.setOpacity(fill_opacity)
    shape.setSymbol(sym)
    shape.setFrameEnabled(False)
    shape.setBackgroundEnabled(False)
    layout.addLayoutItem(shape)
    return shape


def _add_label(
    layout: QgsPrintLayout,
    text: str,
    x: float,
    y: float,
    w: float,
    h: float,
    size_pt: float,
    color_hex: str,
    bold: bool = False,
    italic: bool = False,
    h_align: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft,
    v_align: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignTop,
    margin_x: float = 0.6,
    margin_y: float = 0.4,
) -> QgsLayoutItemLabel:
    """Agrega una etiqueta de texto con QgsTextFormat en milímetros."""
    lbl = QgsLayoutItemLabel(layout)
    lbl.setText(text)
    lbl.setTextFormat(_make_text_format(size_pt, color_hex, bold=bold, italic=italic))
    lbl.setHAlign(h_align)
    lbl.setVAlign(v_align)
    lbl.setMarginX(margin_x)
    lbl.setMarginY(margin_y)
    lbl.attemptMove(QgsLayoutPoint(x, y, Qgis.LayoutUnit.Millimeters))
    lbl.attemptResize(QgsLayoutSize(w, h, Qgis.LayoutUnit.Millimeters))
    lbl.setFrameEnabled(False)
    lbl.setBackgroundEnabled(False)
    layout.addLayoutItem(lbl)
    return lbl


# ---------------------------------------------------------------------------
# SIMBOLOGÍA ESPECIALIZADA PARA MAPAS DE REPORTE (CN, MULTI-TR, ESTACIONES)
# ---------------------------------------------------------------------------

def _style_watershed_print(layer: QgsVectorLayer, fill_rgba: str = "21,96,130,18") -> None:
    """Contorno nítido de divisoria de cuenca para lámina de alta resolución."""
    sym = QgsFillSymbol.createSimple({
        "color": fill_rgba,
        "outline_color": "#0e2841",
        "outline_width": "0.75",
        "outline_width_unit": "MM",
    })
    layer.setRenderer(QgsSingleSymbolRenderer(sym))
    layer.setLabelsEnabled(False)


def _style_drainage_subtle(layer: QgsVectorLayer) -> None:
    """Red hídrica sutil para fondos temáticos (pendiente, CLC, CN, C)."""
    sym = QgsLineSymbol.createSimple({
        "color": "21,96,130,145",
        "width": "0.24",
        "width_unit": "MM",
    })
    layer.setRenderer(QgsSingleSymbolRenderer(sym))
    layer.setLabelsEnabled(False)


def _style_main_channel_print(layer: QgsVectorLayer) -> None:
    """Cauce principal resaltado con doble trazo de alto contraste."""
    sym = QgsLineSymbol.createSimple({
        "color": "#0284c7",
        "width": "0.85",
        "width_unit": "MM",
        "capstyle": "round",
        "joinstyle": "round",
    })
    layer.setRenderer(QgsSingleSymbolRenderer(sym))
    layer.setLabelsEnabled(False)


def _style_pour_point_print(layer: QgsVectorLayer, label_text: Optional[str] = None) -> None:
    """Punto de salida/desfogue destacado con halo blanco."""
    sym = QgsMarkerSymbol.createSimple({
        "name": "circle",
        "color": "#dc2626",
        "outline_color": "#ffffff",
        "outline_width": "0.65",
        "size": "3.4",
    })
    layer.setRenderer(QgsSingleSymbolRenderer(sym))
    if label_text:
        pal = QgsPalLayerSettings()
        safe = label_text.replace("'", "''")
        pal.fieldName = f"'{safe}'"
        pal.isExpression = True
        pal.dist = 2.0
        tf = _make_text_format(7.8, "#0e2841", bold=True)
        buf = QgsTextBufferSettings()
        buf.setEnabled(True)
        buf.setSize(0.95)
        buf.setColor(QColor(255, 255, 255, 235))
        tf.setBuffer(buf)
        pal.setFormat(tf)
        layer.setLabeling(QgsVectorLayerSimpleLabeling(pal))
        layer.setLabelsEnabled(True)
    else:
        layer.setLabelsEnabled(False)


def _populate_cn_layer(clc_layer: QgsVectorLayer, hsg: str = "B") -> Optional[QgsVectorLayer]:
    """Crea y puebla una capa en memoria de CN (AMC-II) usando QMetaType.Type."""
    from qgis.PyQt.QtCore import QMetaType

    if not clc_layer or not clc_layer.isValid():
        return None
    crs = clc_layer.crs()
    uri = f"MultiPolygon?crs={crs.authid()}" if crs.authid() else "MultiPolygon"
    mem = QgsVectorLayer(uri, f"Número de Curva CN (HSG {hsg})", "memory")
    if not mem.isValid():
        return None
    if not crs.authid() and crs.isValid():
        mem.setCrs(crs)

    prov = mem.dataProvider()
    prov.addAttributes([
        QgsField("COD_CLC", QMetaType.Type.QString),
        QgsField("CN_MAP", QMetaType.Type.Double),
        QgsField("AREA_M2", QMetaType.Type.Double),
    ])
    mem.updateFields()

    field_names = {f.name().upper(): f.name() for f in clc_layer.fields()}
    cn_field = field_names.get("CN_VAL") or field_names.get("CN")
    code_field = (
        field_names.get("COD_CLC")
        or field_names.get("CODIGO")
        or field_names.get("CATEGORIA")
    )

    feats_out = []
    total_area_m2 = 0.0
    for f in clc_layer.getFeatures():
        geom = f.geometry()
        if not geom or geom.isEmpty():
            continue
        code_raw = str(f[code_field] or "") if code_field else ""
        code_norm = normalize_clc_code(code_raw) if code_raw else ""
        cn_val: Optional[float] = None
        if cn_field:
            try:
                raw_cn = f[cn_field]
                if raw_cn is not None and str(raw_cn).strip() != "":
                    cn_val = float(raw_cn)
            except (TypeError, ValueError):
                cn_val = None
        if cn_val is None and code_norm:
            cn_val = lookup_clc_cn(code_norm, hsg)
        if cn_val is None:
            continue
        area_m2 = float(geom.area())
        total_area_m2 += max(area_m2, 0.0)
        nf = QgsFeature(mem.fields())
        nf.setGeometry(geom)
        nf.setAttributes([code_norm, float(cn_val), area_m2])
        feats_out.append(nf)

    if not feats_out:
        return None

    prov.addFeatures(feats_out)
    mem.updateExtents()

    # Simbología secuencial perceptual de 5 clases de CN (AMC-II)
    cn_ranges = [
        (0.0, 55.0, "#1b7837", "< 55 (Alta infiltración)"),
        (55.0, 68.0, "#5aae61", "55 – 68 (Infiltración moderada)"),
        (68.0, 78.0, "#fee08b", "68 – 78 (Escorrentía moderada)"),
        (78.0, 86.0, "#f46d43", "78 – 86 (Escorrentía alta)"),
        (86.0, 100.1, "#b2182b", "> 86 (Impermeable / muy alta)"),
    ]
    ranges = []
    for lo, hi, col_hex, lbl in cn_ranges:
        sym = QgsFillSymbol.createSimple({
            "color": col_hex,
            "outline_color": "#475569",
            "outline_width": "0.14",
        })
        sym.setOpacity(0.82)
        ranges.append(QgsRendererRange(lo, hi, sym, lbl))
    mem.setRenderer(QgsGraduatedSymbolRenderer("CN_MAP", ranges))

    # Etiquetas filtradas por área mínima (>= 1.8 % de la cuenca) para cero solapes
    min_area_lbl = max(total_area_m2 * 0.018, 1.0)
    pal = QgsPalLayerSettings()
    pal.fieldName = (
        f"CASE WHEN \"AREA_M2\" >= {min_area_lbl:.1f} "
        f"THEN 'CN=' || format_number(\"CN_MAP\", 0) ELSE '' END"
    )
    pal.isExpression = True
    tf = _make_text_format(7.2, "#0f172a", bold=True)
    buf = QgsTextBufferSettings()
    buf.setEnabled(True)
    buf.setSize(0.85)
    buf.setColor(QColor(255, 255, 255, 225))
    tf.setBuffer(buf)
    pal.setFormat(tf)
    mem.setLabeling(QgsVectorLayerSimpleLabeling(pal))
    mem.setLabelsEnabled(True)
    return mem


def _style_runoff_c_multi_tr(layer: QgsVectorLayer) -> None:
    """
    Aplica simbología graduada sobre C_TR100 y etiquetas multi-Tr
    ('C2=.. | C10=..\nC100=..') filtradas por área mínima para cero solapes.
    """
    field_names = {f.name().upper(): f.name() for f in layer.fields()}
    f_c100 = field_names.get("C_TR100") or field_names.get("C_TR10")
    f_c10 = field_names.get("C_TR10")
    f_c2 = field_names.get("C_TR2")
    if not f_c100:
        HydrologySymbology.style_runoff_coefficient(layer)
        return

    HydrologySymbology.style_runoff_coefficient(layer, field_name=f_c100)

    total_area = sum(
        float(ft.geometry().area())
        for ft in layer.getFeatures()
        if ft.geometry() and not ft.geometry().isEmpty()
    )
    min_area = max(total_area * 0.024, 1.0)

    if f_c2 and f_c10 and f_c100:
        expr = (
            f"CASE WHEN $area >= {min_area:.1f} THEN "
            f"'C2=' || format_number(\"{f_c2}\", 2) || ' · C10=' || format_number(\"{f_c10}\", 2) "
            f"|| '\\nC100=' || format_number(\"{f_c100}\", 2) "
            f"ELSE '' END"
        )
    else:
        expr = (
            f"CASE WHEN $area >= {min_area:.1f} THEN "
            f"'C100=' || format_number(\"{f_c100}\", 2) ELSE '' END"
        )

    pal = QgsPalLayerSettings()
    pal.fieldName = expr
    pal.isExpression = True
    tf = _make_text_format(6.8, "#0f172a", bold=True)
    buf = QgsTextBufferSettings()
    buf.setEnabled(True)
    buf.setSize(0.85)
    buf.setColor(QColor(255, 255, 255, 230))
    tf.setBuffer(buf)
    pal.setFormat(tf)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(pal))
    layer.setLabelsEnabled(True)


def _build_distance_connector_layer(
    crs: QgsCoordinateReferenceSystem,
    pt_a: QgsPointXY,
    pt_b: QgsPointXY,
    dist_km: float,
) -> Optional[QgsVectorLayer]:
    """Crea una línea punteada de enlace entre centroide de cuenca y estación única."""
    from qgis.PyQt.QtCore import QMetaType

    uri = f"LineString?crs={crs.authid()}" if crs.authid() else "LineString"
    mem = QgsVectorLayer(uri, f"Distancia a estación ({dist_km:.2f} km)", "memory")
    if not mem.isValid():
        return None
    if not crs.authid() and crs.isValid():
        mem.setCrs(crs)

    prov = mem.dataProvider()
    prov.addAttributes([QgsField("LABEL", QMetaType.Type.QString)])
    mem.updateFields()

    feat = QgsFeature(mem.fields())
    feat.setGeometry(QgsGeometry.fromPolylineXY([pt_a, pt_b]))
    feat.setAttributes([f"d = {dist_km:.2f} km"])
    prov.addFeatures([feat])
    mem.updateExtents()

    sym = QgsLineSymbol.createSimple({
        "color": "#dc2626",
        "width": "0.55",
        "line_style": "dash",
        "width_unit": "MM",
    })
    mem.setRenderer(QgsSingleSymbolRenderer(sym))

    pal = QgsPalLayerSettings()
    pal.fieldName = "LABEL"
    pal.isExpression = False
    pal.placement = Qgis.LabelPlacement.Line
    pal.dist = 1.5
    tf = _make_text_format(7.8, "#991b1b", bold=True)
    buf = QgsTextBufferSettings()
    buf.setEnabled(True)
    buf.setSize(0.95)
    buf.setColor(QColor(255, 255, 255, 235))
    tf.setBuffer(buf)
    pal.setFormat(tf)
    mem.setLabeling(QgsVectorLayerSimpleLabeling(pal))
    mem.setLabelsEnabled(True)
    return mem


def _build_rejected_stations_layer(
    prelim_gpkg: str,
    rejected_codes: set[str],
    crs: QgsCoordinateReferenceSystem,
) -> Optional[QgsVectorLayer]:
    """Crea capa puntual en memoria de estaciones descartadas por QC (>15 % faltantes)."""
    from qgis.PyQt.QtCore import QMetaType

    if not prelim_gpkg or not os.path.isfile(prelim_gpkg) or not rejected_codes:
        return None
    src = QgsVectorLayer(prelim_gpkg, "tmp_prelim", "ogr")
    if not src.isValid():
        return None

    use_crs = src.crs() if src.crs().isValid() else crs
    uri = f"Point?crs={use_crs.authid()}" if use_crs.authid() else "Point"
    mem = QgsVectorLayer(uri, "Descartada por QC (>15% falt.)", "memory")
    if not mem.isValid():
        return None
    if not use_crs.authid() and use_crs.isValid():
        mem.setCrs(use_crs)

    prov = mem.dataProvider()
    prov.addAttributes([
        QgsField("codigo", QMetaType.Type.QString),
        QgsField("nombre", QMetaType.Type.QString),
    ])
    mem.updateFields()

    fields_upper = {f.name().lower(): f.name() for f in src.fields()}
    f_code = fields_upper.get("codigo")
    f_name = fields_upper.get("nombre")
    if not f_code:
        return None

    feats = []
    for ft in src.getFeatures():
        code = str(ft[f_code] or "").strip()
        if code in rejected_codes and ft.geometry() and not ft.geometry().isEmpty():
            nf = QgsFeature(mem.fields())
            nf.setGeometry(ft.geometry())
            name_val = str(ft[f_name] or "") if f_name else ""
            nf.setAttributes([code, name_val])
            feats.append(nf)
    if not feats:
        return None

    prov.addFeatures(feats)
    mem.updateExtents()

    sym = QgsMarkerSymbol.createSimple({
        "name": "cross2",
        "color": "#64748b",
        "outline_color": "#475569",
        "outline_width": "0.55",
        "size": "3.0",
    })
    mem.setRenderer(QgsSingleSymbolRenderer(sym))

    pal = QgsPalLayerSettings()
    pal.fieldName = (
        "CASE WHEN length(trim(coalesce(\"nombre\", ''))) > 0 "
        "THEN \"codigo\" || ' · ' || \"nombre\" || ' (QC✗)' "
        "ELSE \"codigo\" || ' (QC✗)' END"
    )
    pal.isExpression = True
    pal.dist = 1.6
    tf = _make_text_format(6.8, "#475569", italic=True)
    buf = QgsTextBufferSettings()
    buf.setEnabled(True)
    buf.setSize(0.85)
    buf.setColor(QColor(255, 255, 255, 235))
    tf.setBuffer(buf)
    pal.setFormat(tf)
    mem.setLabeling(QgsVectorLayerSimpleLabeling(pal))
    mem.setLabelsEnabled(True)
    return mem


def _style_ideam_stations_map3a(vector_layer: QgsVectorLayer) -> None:
    """
    Aplica simbología IDEAM a estaciones activas con etiquetas completas
    (código · nombre y peso de Thiessen %) y halo blanco legible sobre mapa base.
    """
    HydrologySymbology.style_ideam_stations(vector_layer)
    fields_lower = {f.name().lower(): f.name() for f in vector_layer.fields()}
    f_code = fields_lower.get("codigo")
    f_name = fields_lower.get("nombre")
    f_peso = fields_lower.get("peso_pct")
    if not f_code:
        return

    if f_name and f_peso:
        expr = (
            f"CASE WHEN \"{f_peso}\" > 0 THEN "
            f"\"{f_code}\" || CASE WHEN length(trim(coalesce(\"{f_name}\", ''))) > 0 "
            f"THEN ' · ' || \"{f_name}\" ELSE '' END "
            f"|| '\\n(' || format_number(\"{f_peso}\", 1) || '%)' "
            f"ELSE \"{f_code}\" || CASE WHEN length(trim(coalesce(\"{f_name}\", ''))) > 0 "
            f"THEN ' · ' || \"{f_name}\" ELSE '' END END"
        )
    elif f_name:
        expr = f"\"{f_code}\" || ' · ' || \"{f_name}\""
    else:
        expr = f"\"{f_code}\""

    pal = QgsPalLayerSettings()
    pal.fieldName = expr
    pal.isExpression = True
    pal.dist = 2.0
    tf = _make_text_format(7.5, "#0e2841", bold=True)
    buf = QgsTextBufferSettings()
    buf.setEnabled(True)
    buf.setSize(1.0)
    buf.setColor(QColor(255, 255, 255, 240))
    tf.setBuffer(buf)
    pal.setFormat(tf)
    vector_layer.setLabeling(QgsVectorLayerSimpleLabeling(pal))
    vector_layer.setLabelsEnabled(True)


def _build_versatiles_muted_basemap(
    log_callback: Optional[Callable[[str], None]] = None,
) -> Optional[QgsVectorTileLayer]:
    """
    Carga el mapa base vectorial VersaTiles Muted (OpenStreetMap + etiquetas
    nativas del estilo style.json) para contextualizar estaciones fuera del MDE.
    Devuelve None si no hay conexión a internet o el estilo no está disponible.
    """
    try:
        uri = QgsDataSourceUri()
        uri.setParam("type", "xyz")
        uri.setParam("url", VERSATILES_OSM_VECTOR_URL)
        uri.setParam("styleUrl", VERSATILES_MUTED_STYLE_URL)
        uri.setParam("zmin", "0")
        uri.setParam("zmax", "14")
        lyr = QgsVectorTileLayer(
            uri.encodedUri().data().decode("utf-8"),
            "Mapa base VersaTiles (OSM)",
        )
        if not lyr.isValid():
            return None
        _err_msg, ok = lyr.loadDefaultStyle()
        if not ok:
            if log_callback:
                log_callback(
                    f"⚠️ No se pudo cargar el estilo VersaTiles Muted ({_err_msg}); "
                    "se usará el relieve local como fondo."
                )
            return None
        try:
            lyr.setLabelsEnabled(True)
        except Exception as exc:
            _LOGGER.debug("Etiquetado vectorial no soportado en capa base: %s", exc)
        return lyr
    except Exception as err:
        if log_callback:
            log_callback(f"⚠️ Mapa base VersaTiles no disponible ({err}); se usa relieve local.")
        return None


# ---------------------------------------------------------------------------
# MOTOR PRINCIPAL DE RENDERIZACIÓN DE LÁMINAS (QgsPrintLayout)
# ---------------------------------------------------------------------------

class ReportMapGenerator:
    """
    Ensambla láminas cartográficas nativas de QGIS 4 (QgsPrintLayout) para los
    4 informes HTML de HydroTorrens y exporta opcionalmente láminas de 400 DPI
    en PNG y PDF vectorial.
    """

    @staticmethod
    def _configure_grid(
        map_item: QgsLayoutItemMap,
        crs: QgsCoordinateReferenceSystem,
        style_key: str,
    ) -> None:
        """Configura la grilla de coordenadas limpias (4–6 divisiones, texto vertical)."""
        spec = MAP_STYLE_SPECS.get(style_key, MAP_STYLE_SPECS[MAP_STYLE_CONSULTORIA])
        ext = map_item.extent()
        span = max(ext.width(), ext.height())
        step = _nice_step(span, target_divs=4.6)

        grid = QgsLayoutItemMapGrid("Cuadrícula", map_item)
        grid.setEnabled(True)
        grid.setCrs(crs)
        grid.setIntervalX(step)
        grid.setIntervalY(step)

        if style_key == MAP_STYLE_ACADEMICO:
            grid.setStyle(QgsLayoutItemMapGrid.GridStyle.FrameAndAnnotationsOnly)
            grid.setFrameStyle(QgsLayoutItemMapGrid.FrameStyle.ExteriorTicks)
            grid.setFrameWidth(1.5)
            grid.setFramePenSize(0.30)
            grid.setFramePenColor(QColor(spec["frame_color"]))
        elif style_key == MAP_STYLE_NORMATIVO:
            grid.setStyle(QgsLayoutItemMapGrid.GridStyle.Lines)
            grid.setFrameStyle(QgsLayoutItemMapGrid.FrameStyle.Zebra)
            grid.setFrameWidth(1.8)
            grid.setFramePenSize(0.25)
            grid.setFramePenColor(QColor(spec["frame_color"]))
            grid.setFrameFillColor1(QColor(spec["primary"]))
            grid.setFrameFillColor2(QColor("#ffffff"))
            line_sym = QgsLineSymbol.createSimple({
                "color": "148,163,184,110",
                "width": "0.14",
                "width_unit": "MM",
            })
            grid.setLineSymbol(line_sym)
        else:
            # Consultoría Técnica Moderna
            grid.setStyle(QgsLayoutItemMapGrid.GridStyle.Lines)
            grid.setFrameStyle(QgsLayoutItemMapGrid.FrameStyle.LineBorder)
            grid.setFrameWidth(0.30)
            grid.setFramePenSize(0.28)
            grid.setFramePenColor(QColor(spec["frame_color"]))
            line_sym = QgsLineSymbol.createSimple({
                "color": "100,116,139,65",
                "width": "0.14",
                "width_unit": "MM",
            })
            grid.setLineSymbol(line_sym)

        grid.setAnnotationEnabled(True)
        is_geo = crs.isGeographic() if crs and crs.isValid() else False
        grid.setAnnotationPrecision(3 if is_geo else 0)
        grid.setAnnotationFrameDistance(1.2)
        grid.setAnnotationTextFormat(_make_text_format(6.5, spec["muted"], bold=False))

        grid.setAnnotationDisplay(
            QgsLayoutItemMapGrid.DisplayMode.ShowAll, QgsLayoutItemMapGrid.BorderSide.Left
        )
        grid.setAnnotationDisplay(
            QgsLayoutItemMapGrid.DisplayMode.ShowAll, QgsLayoutItemMapGrid.BorderSide.Bottom
        )
        grid.setAnnotationDisplay(
            QgsLayoutItemMapGrid.DisplayMode.ShowAll, QgsLayoutItemMapGrid.BorderSide.Top
        )
        grid.setAnnotationDisplay(
            QgsLayoutItemMapGrid.DisplayMode.ShowAll, QgsLayoutItemMapGrid.BorderSide.Right
        )

        grid.setAnnotationPosition(
            QgsLayoutItemMapGrid.AnnotationPosition.OutsideMapFrame,
            QgsLayoutItemMapGrid.BorderSide.Left,
        )
        grid.setAnnotationPosition(
            QgsLayoutItemMapGrid.AnnotationPosition.OutsideMapFrame,
            QgsLayoutItemMapGrid.BorderSide.Right,
        )
        grid.setAnnotationPosition(
            QgsLayoutItemMapGrid.AnnotationPosition.OutsideMapFrame,
            QgsLayoutItemMapGrid.BorderSide.Top,
        )
        grid.setAnnotationPosition(
            QgsLayoutItemMapGrid.AnnotationPosition.OutsideMapFrame,
            QgsLayoutItemMapGrid.BorderSide.Bottom,
        )

        grid.setAnnotationDirection(
            QgsLayoutItemMapGrid.AnnotationDirection.Vertical,
            QgsLayoutItemMapGrid.BorderSide.Left,
        )
        grid.setAnnotationDirection(
            QgsLayoutItemMapGrid.AnnotationDirection.VerticalDescending,
            QgsLayoutItemMapGrid.BorderSide.Right,
        )
        grid.setAnnotationDirection(
            QgsLayoutItemMapGrid.AnnotationDirection.Horizontal,
            QgsLayoutItemMapGrid.BorderSide.Top,
        )
        grid.setAnnotationDirection(
            QgsLayoutItemMapGrid.AnnotationDirection.Horizontal,
            QgsLayoutItemMapGrid.BorderSide.Bottom,
        )

        map_item.grids().addGrid(grid)

    @staticmethod
    def _configure_scalebar(
        layout: QgsPrintLayout,
        map_item: QgsLayoutItemMap,
        crs: QgsCoordinateReferenceSystem,
        x: float,
        y: float,
        max_w: float,
        style_key: str,
    ) -> QgsLayoutItemScaleBar:
        """Agrega barra de escala métrica adaptativa (m para microcuencas, km para grandes)."""
        spec = MAP_STYLE_SPECS.get(style_key, MAP_STYLE_SPECS[MAP_STYLE_CONSULTORIA])
        ext = map_item.extent()
        is_geo = crs.isGeographic() if crs and crs.isValid() else False
        width_m = ext.width() * 111320.0 if is_geo else ext.width()

        sb = QgsLayoutItemScaleBar(layout)
        sb.setLinkedMap(map_item)
        sb.setStyle("Single Box" if style_key != MAP_STYLE_ACADEMICO else "Line Ticks Up")
        sb.setSegmentSizeMode(Qgis.ScaleBarSegmentSizeMode.Fixed)

        if width_m < 4500.0:
            sb.setUnits(Qgis.DistanceUnit.Meters)
            sb.setUnitLabel("m")
            target_total = width_m * 0.24
            seg = _nice_step(target_total, target_divs=2.0)
        else:
            sb.setUnits(Qgis.DistanceUnit.Kilometers)
            sb.setUnitLabel("km")
            target_total_km = (width_m / 1000.0) * 0.24
            seg = _nice_step(target_total_km, target_divs=2.0)

        sb.setNumberOfSegmentsLeft(0)
        sb.setNumberOfSegments(2)

        # Garantizar matemáticamente que los 2 segmentos + etiqueta de unidad
        # nunca choquen con la flecha de Norte (dejar >= 8 mm de respiro)
        map_scale = max(float(map_item.scale() or 1.0), 1.0)
        unit_m = 1000.0 if width_m >= 4500.0 else 1.0
        allowed_bar_mm = max(22.0, float(max_w) - 8.5)
        nice_ladder = [0.01, 0.02, 0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000]
        bar_mm = (2.0 * float(seg) * unit_m / map_scale) * 1000.0
        if bar_mm > allowed_bar_mm:
            candidates = [v for v in nice_ladder if (2.0 * v * unit_m / map_scale) * 1000.0 <= allowed_bar_mm]
            if candidates:
                seg = float(candidates[-1])

        sb.setUnitsPerSegment(float(seg))
        sb.setHeight(2.2)
        sb.setLineSymbol(
            QgsLineSymbol.createSimple({
                "color": spec["frame_color"],
                "width": "0.25",
                "width_unit": "MM",
            })
        )
        sb.setBoxContentSpace(0.8)
        sb.setLabelBarSpace(1.0)
        sb.setTextFormat(_make_text_format(6.8, spec["text"], bold=False))
        sb.update()

        sb.attemptMove(QgsLayoutPoint(x, y, Qgis.LayoutUnit.Millimeters))
        sb.setFrameEnabled(False)
        sb.setBackgroundEnabled(False)
        layout.addLayoutItem(sb)
        return sb

    @staticmethod
    def _configure_legend(
        layout: QgsPrintLayout,
        map_item: QgsLayoutItemMap,
        legend_layers: list[Any],
        x: float,
        y: float,
        w: float,
        max_h: float,
        style_key: str,
        legend_title: str = "Convenciones",
    ) -> QgsLayoutItemLegend:
        """Configura leyenda filtrada exclusivamente a las capas indicadas."""
        spec = MAP_STYLE_SPECS.get(style_key, MAP_STYLE_SPECS[MAP_STYLE_CONSULTORIA])
        legend = QgsLayoutItemLegend(layout)
        legend.setLinkedMap(map_item)
        legend.setSyncMode(Qgis.LegendSyncMode.Manual)
        legend.setLegendFilterByMapEnabled(True)
        legend.setTitle(legend_title)

        root = legend.model().rootGroup()
        root.removeAllChildren()
        for lyr in legend_layers:
            if lyr is not None and lyr.isValid():
                root.addLayer(lyr)

        # Tipografía compacta y limpia (QGIS 4 QgsLegendStyle.setTextFormat)
        try:
            legend.rstyle(QgsLegendStyle.Style.Title).setTextFormat(
                _make_text_format(8.2, spec["primary"], bold=True)
            )
            legend.rstyle(QgsLegendStyle.Style.Subgroup).setTextFormat(
                _make_text_format(7.2, spec["text"], bold=True)
            )
            legend.rstyle(QgsLegendStyle.Style.SymbolLabel).setTextFormat(
                _make_text_format(6.6, spec["text"], bold=False)
            )
        except Exception as exc:
            _LOGGER.debug("Formato de leyenda principal opcional omitido: %s", exc)

        legend.setSymbolWidth(4.5)
        legend.setSymbolHeight(2.6)
        legend.setBoxSpace(0.8)
        legend.setColumnSpace(1.8)
        legend.setResizeToContents(False)
        legend.setWrapString(" / ")

        # Si hay muchas entradas (ej. CLC o Thiessen con >8 categorías), usar 2 columnas
        total_entries = 0
        for lyr in legend_layers:
            try:
                r = lyr.renderer()
                if hasattr(r, "categories"):
                    total_entries += len(r.categories())
                elif hasattr(r, "ranges"):
                    total_entries += len(r.ranges())
                else:
                    total_entries += 1
            except Exception:
                total_entries += 1
        if total_entries > 11 and w >= 66.0:
            legend.setColumnCount(2)
            legend.setSplitLayer(True)
            try:
                legend.rstyle(QgsLegendStyle.Style.SymbolLabel).setTextFormat(
                    _make_text_format(6.0, spec["text"], bold=False)
                )
            except Exception as exc:
                _LOGGER.debug("Formato compacto de leyenda opcional omitido: %s", exc)

        legend.attemptMove(QgsLayoutPoint(x, y, Qgis.LayoutUnit.Millimeters))
        legend.attemptResize(QgsLayoutSize(w, max_h, Qgis.LayoutUnit.Millimeters))
        legend.setFrameEnabled(False)
        legend.setBackgroundEnabled(False)
        layout.addLayoutItem(legend)
        return legend

    @staticmethod
    def render_map_plate(
        tmp_proj: QgsProject,
        map_layers: list[Any],
        legend_layers: list[Any],
        extent: QgsRectangle,
        crs: QgsCoordinateReferenceSystem,
        title: str,
        subtitle: str,
        basin_name: str,
        plate_code: str,
        style_key: str = MAP_STYLE_CONSULTORIA,
        extra_box_title: Optional[str] = None,
        extra_box_lines: Optional[list[str]] = None,
        inset_layers: Optional[list[Any]] = None,
        inset_extent: Optional[QgsRectangle] = None,
        inset_title: str = "Detalle cuenca",
        inset_avoid_points: Optional[list[QgsPointXY]] = None,
        plates_dir: Optional[str] = None,
        plate_filename_stem: Optional[str] = None,
        export_400dpi: bool = True,
        html_dpi: int = HTML_MAP_DPI,
    ) -> Optional[dict[str, Any]]:
        """
        Renderiza un QgsPrintLayout completo en un proyecto aislado y retorna:
          {
            "b64": str,          # PNG Base64 optimizado (html_dpi)
            "png_400": str|None, # Ruta PNG 400 DPI en disco (si export_400dpi)
            "pdf": str|None,     # Ruta PDF vectorial en disco (si export_400dpi)
            "scale": str,        # Escala numérica '1:N'
            "crs": str,          # Código EPSG
            "style": str,        # Estilo aplicado
          }
        """
        spec = MAP_STYLE_SPECS.get(style_key, MAP_STYLE_SPECS[MAP_STYLE_CONSULTORIA])
        en_mode = is_english()
        if en_mode:
            title = tr_text(title, "en")
            subtitle = tr_text(subtitle, "en")
            plate_code = tr_text(plate_code, "en")
            inset_title = tr_text(inset_title, "en")
            if extra_box_title:
                extra_box_title = tr_text(extra_box_title, "en")
            if extra_box_lines:
                extra_box_lines = [tr_text(str(ln), "en") for ln in extra_box_lines]
            for lyr in legend_layers:
                if lyr is not None and lyr.name():
                    lyr.setName(tr_text(lyr.name(), "en"))
        valid_layers = [lyr for lyr in map_layers if lyr is not None and lyr.isValid()]
        if not valid_layers or not extent or extent.isEmpty():
            return None

        tmp_proj.setCrs(crs)
        for lyr in valid_layers:
            if tmp_proj.mapLayer(lyr.id()) is None:
                tmp_proj.addMapLayer(lyr, False)
        if inset_layers:
            for lyr in inset_layers:
                if lyr is not None and lyr.isValid() and tmp_proj.mapLayer(lyr.id()) is None:
                    tmp_proj.addMapLayer(lyr, False)

        layout = QgsPrintLayout(tmp_proj)
        layout.initializeDefaults()
        page = layout.pageCollection().page(0)
        page.setPageSize(QgsLayoutSize(PAGE_W_MM, PAGE_H_MM, Qgis.LayoutUnit.Millimeters))

        # ------------------------------------------------------------------
        # Geometría de maquetación por estilo (en milímetros exactos)
        # ------------------------------------------------------------------
        outer_m = 6.0 if style_key != MAP_STYLE_NORMATIVO else 5.5
        panel_w = 72.0 if style_key != MAP_STYLE_ACADEMICO else 66.0
        grid_pad_l = 8.5
        grid_pad_r = 8.0
        grid_pad_t = 6.5
        grid_pad_b = 6.5

        if style_key == MAP_STYLE_NORMATIVO:
            # Doble marco normativo IGAC / ANLA
            _set_shape_rect(
                layout, outer_m, outer_m,
                PAGE_W_MM - 2 * outer_m, PAGE_H_MM - 2 * outer_m,
                "#ffffff", stroke_hex=spec["primary"], stroke_mm=0.55,
            )
            _set_shape_rect(
                layout, outer_m + 1.4, outer_m + 1.4,
                PAGE_W_MM - 2 * (outer_m + 1.4), PAGE_H_MM - 2 * (outer_m + 1.4),
                "transparent", stroke_hex=spec["primary"], stroke_mm=0.22,
            )
            inner_x = outer_m + 2.2
            inner_y = outer_m + 2.2
            inner_w = PAGE_W_MM - 2 * inner_x
            inner_h = PAGE_H_MM - 2 * inner_y
        elif style_key == MAP_STYLE_CONSULTORIA:
            _set_shape_rect(
                layout, 0.0, 0.0, PAGE_W_MM, PAGE_H_MM, "#ffffff", stroke_hex=None
            )
            inner_x = outer_m
            inner_y = outer_m
            inner_w = PAGE_W_MM - 2 * outer_m
            inner_h = PAGE_H_MM - 2 * outer_m
        else:
            # Académico Q1: hoja blanca limpia
            _set_shape_rect(
                layout, 0.0, 0.0, PAGE_W_MM, PAGE_H_MM, "#ffffff", stroke_hex=None
            )
            inner_x = outer_m
            inner_y = outer_m
            inner_w = PAGE_W_MM - 2 * outer_m
            inner_h = PAGE_H_MM - 2 * outer_m

        panel_x = inner_x + inner_w - panel_w
        map_box_x = inner_x + grid_pad_l
        map_box_y = inner_y + grid_pad_t
        map_box_w = (panel_x - inner_x) - grid_pad_l - grid_pad_r - 2.0
        map_box_h = inner_h - grid_pad_t - grid_pad_b

        # ------------------------------------------------------------------
        # Mapa principal
        # ------------------------------------------------------------------
        map_item = QgsLayoutItemMap(layout)
        map_item.attemptMove(QgsLayoutPoint(map_box_x, map_box_y, Qgis.LayoutUnit.Millimeters))
        map_item.attemptResize(QgsLayoutSize(map_box_w, map_box_h, Qgis.LayoutUnit.Millimeters))
        map_item.setCrs(crs)
        map_item.setLayers(valid_layers)
        map_item.setKeepLayerSet(True)
        map_item.setBackgroundEnabled(True)
        map_item.setBackgroundColor(QColor("#f8fafc" if style_key == MAP_STYLE_CONSULTORIA else "#ffffff"))
        map_item.setFrameEnabled(True)
        map_item.setFrameStrokeColor(QColor(spec["frame_color"]))
        map_item.setFrameStrokeWidth(
            QgsLayoutMeasurement_or_mm(0.30 if style_key != MAP_STYLE_NORMATIVO else 0.35)
        )

        fitted_ext = _expand_extent_to_aspect(extent, map_box_w, map_box_h, pad_frac=0.11)
        map_item.setExtent(fitted_ext)
        ReportMapGenerator._configure_grid(map_item, crs, style_key)
        layout.addLayoutItem(map_item)

        scale_str = _format_scale_den(map_item.scale())
        crs_auth, crs_desc = _crs_summary(crs)

        # ------------------------------------------------------------------
        # Recuadro de detalle (Inset Map) en la esquina más despejada del mapa
        # ------------------------------------------------------------------
        if inset_layers and inset_extent and not inset_extent.isEmpty():
            ins_w = 50.0
            ins_h = 38.0
            # Evaluar las 4 esquinas y elegir la más alejada de cuenca y estaciones
            corners = [
                ("br", map_box_x + map_box_w - ins_w - 3.0, map_box_y + map_box_h - ins_h - 3.0, 0.85, 0.15),
                ("tl", map_box_x + 3.0, map_box_y + 7.2, 0.15, 0.85),
                ("bl", map_box_x + 3.0, map_box_y + map_box_h - ins_h - 3.0, 0.15, 0.15),
                ("tr", map_box_x + map_box_w - ins_w - 3.0, map_box_y + 7.2, 0.85, 0.85),
            ]
            ins_x, ins_y = corners[0][1], corners[0][2]
            if inset_avoid_points:
                best_score = -1.0
                ex_w = max(fitted_ext.width(), 1e-6)
                ex_h = max(fitted_ext.height(), 1e-6)
                norm_pts = [
                    ((pt.x() - fitted_ext.xMinimum()) / ex_w, (pt.y() - fitted_ext.yMinimum()) / ex_h)
                    for pt in inset_avoid_points
                ]
                for _, cx_mm, cy_mm, u, v in corners:
                    min_d = min(math.hypot(u - pu, v - pv) for pu, pv in norm_pts)
                    if min_d > best_score:
                        best_score = min_d
                        ins_x, ins_y = cx_mm, cy_mm

            _set_shape_rect(
                layout, ins_x - 1.0, ins_y - 5.2, ins_w + 2.0, ins_h + 6.2,
                "#ffffff", stroke_hex=spec["primary"], stroke_mm=0.30, fill_opacity=0.95,
            )
            _add_label(
                layout, inset_title, ins_x, ins_y - 4.8, ins_w, 4.5,
                size_pt=6.8, color_hex=spec["primary"], bold=True,
                h_align=Qt.AlignmentFlag.AlignLeft, v_align=Qt.AlignmentFlag.AlignVCenter,
                margin_x=0.3, margin_y=0.0,
            )
            ins_map = QgsLayoutItemMap(layout)
            ins_map.attemptMove(QgsLayoutPoint(ins_x, ins_y, Qgis.LayoutUnit.Millimeters))
            ins_map.attemptResize(QgsLayoutSize(ins_w, ins_h, Qgis.LayoutUnit.Millimeters))
            ins_map.setCrs(crs)
            ins_valid = [lyr for lyr in inset_layers if lyr is not None and lyr.isValid()]
            ins_map.setLayers(ins_valid)
            ins_map.setKeepLayerSet(True)
            ins_map.setBackgroundEnabled(True)
            ins_map.setBackgroundColor(QColor("#ffffff"))
            ins_map.setFrameEnabled(True)
            ins_map.setFrameStrokeColor(QColor(spec["border"]))
            ins_map.setFrameStrokeWidth(QgsLayoutMeasurement_or_mm(0.20))
            ins_map.setExtent(_expand_extent_to_aspect(inset_extent, ins_w, ins_h, pad_frac=0.14))
            layout.addLayoutItem(ins_map)

        # ------------------------------------------------------------------
        # Panel lateral derecho (título, leyenda, recuadro técnico, escala, norte)
        # ------------------------------------------------------------------
        if style_key == MAP_STYLE_CONSULTORIA:
            _set_shape_rect(
                layout, panel_x, inner_y, panel_w, inner_h,
                spec["panel_bg"], stroke_hex=spec["border"], stroke_mm=0.25,
            )
            # Encabezado institucional limpio en azul marino
            hdr_h = 20.0
            _set_shape_rect(
                layout, panel_x, inner_y, panel_w, hdr_h,
                spec["primary"], stroke_hex=None,
            )
            _add_label(
                layout, f"{plate_code} · {basin_name}",
                panel_x + 2.4, inner_y + 1.8, panel_w - 4.8, 4.5,
                size_pt=6.6, color_hex="#bae6fd", bold=True,
            )
            _add_label(
                layout, title,
                panel_x + 2.4, inner_y + 6.2, panel_w - 4.8, 12.8,
                size_pt=9.2, color_hex="#ffffff", bold=True,
            )
            cur_y = inner_y + hdr_h + 2.0
            if subtitle:
                _add_label(
                    layout, subtitle,
                    panel_x + 2.4, cur_y, panel_w - 4.8, 7.5,
                    size_pt=6.8, color_hex=spec["muted"], italic=False,
                )
                cur_y += 7.8
            footer_h = 25.0
        elif style_key == MAP_STYLE_NORMATIVO:
            _set_shape_rect(
                layout, panel_x, inner_y, panel_w, inner_h,
                "#ffffff", stroke_hex=spec["primary"], stroke_mm=0.30,
            )
            # Encabezado de bloque normativo
            hdr_h = 19.0
            _set_shape_rect(
                layout, panel_x, inner_y, panel_w, hdr_h,
                "#f1f5f9", stroke_hex=spec["primary"], stroke_mm=0.25,
            )
            _add_label(
                layout,
                f"{'PLATE' if en_mode else 'PLANCHA'} {plate_code.upper()} · {basin_name.upper()}",
                panel_x + 2.0, inner_y + 1.6, panel_w - 4.0, 4.5,
                size_pt=6.5, color_hex=spec["accent"], bold=True,
                h_align=Qt.AlignmentFlag.AlignCenter,
            )
            _add_label(
                layout, title.upper(),
                panel_x + 2.0, inner_y + 6.0, panel_w - 4.0, 12.0,
                size_pt=8.4, color_hex=spec["primary"], bold=True,
                h_align=Qt.AlignmentFlag.AlignCenter,
            )
            cur_y = inner_y + hdr_h + 1.8
            footer_h = 37.0
        else:
            # Académico Q1: sin mancheta comercial, encabezado tipográfico mínimo
            _set_shape_rect(
                layout, panel_x, inner_y, panel_w, inner_h,
                "#ffffff", stroke_hex=None,
            )
            _add_label(
                layout, f"{plate_code} — {title}",
                panel_x + 1.5, inner_y + 1.5, panel_w - 3.0, 11.5,
                size_pt=8.4, color_hex=spec["primary"], bold=True,
            )
            cur_y = inner_y + 13.5
            if subtitle:
                _add_label(
                    layout, subtitle,
                    panel_x + 1.5, cur_y, panel_w - 3.0, 6.5,
                    size_pt=6.6, color_hex=spec["muted"], italic=True,
                )
                cur_y += 7.0
            footer_h = 22.0

        # Recuadro técnico auxiliar (tabla C(Tr), resumen CN o caudales Q10/Q50/Q100)
        extra_h = 0.0
        if extra_box_lines:
            extra_h = min(40.0, 6.5 + len(extra_box_lines) * 3.8)
            extra_y = inner_y + inner_h - footer_h - extra_h - 1.8
            _set_shape_rect(
                layout, panel_x + 2.0, extra_y, panel_w - 4.0, extra_h,
                "#ffffff" if style_key == MAP_STYLE_CONSULTORIA else "#f9fafb",
                stroke_hex=spec["border"], stroke_mm=0.22,
            )
            if extra_box_title:
                _add_label(
                    layout, extra_box_title,
                    panel_x + 3.0, extra_y + 1.0, panel_w - 6.0, 4.6,
                    size_pt=6.8, color_hex=spec["primary"], bold=True,
                )
            body_txt = "\n".join(extra_box_lines)
            _add_label(
                layout, body_txt,
                panel_x + 3.0, extra_y + 5.4, panel_w - 6.0, extra_h - 6.0,
                size_pt=6.1, color_hex=spec["text"], bold=False,
            )

        # Leyenda filtrada en el espacio disponible entre encabezado y bloque inferior
        legend_max_h = max(24.0, (inner_y + inner_h - footer_h - extra_h - 2.6) - cur_y)
        legend_title_txt = (
            ("LEGEND" if style_key == MAP_STYLE_NORMATIVO else "Legend")
            if en_mode
            else ("CONVENCIONES" if style_key == MAP_STYLE_NORMATIVO else "Leyenda")
        )
        ReportMapGenerator._configure_legend(
            layout=layout,
            map_item=map_item,
            legend_layers=legend_layers,
            x=panel_x + 1.8,
            y=cur_y,
            w=panel_w - 3.6,
            max_h=legend_max_h,
            style_key=style_key,
            legend_title=legend_title_txt,
        )

        # Bloque inferior del panel: barra de escala + flecha de Norte + metadatos
        foot_y = inner_y + inner_h - footer_h
        if style_key == MAP_STYLE_NORMATIVO:
            _set_shape_rect(
                layout, panel_x, foot_y, panel_w, footer_h,
                "#ffffff", stroke_hex=spec["primary"], stroke_mm=0.25,
            )
            ReportMapGenerator._configure_scalebar(
                layout, map_item, crs, panel_x + 2.5, foot_y + 1.5, panel_w - 19.5, style_key
            )
            svg_path = _north_arrow_svg_path()
            if svg_path:
                pic = QgsLayoutItemPicture(layout)
                pic.setPicturePath(svg_path)
                pic.setResizeMode(QgsLayoutItemPicture.ResizeMode.Zoom)
                pic.attemptMove(QgsLayoutPoint(panel_x + panel_w - 13.5, foot_y + 1.2, Qgis.LayoutUnit.Millimeters))
                pic.attemptResize(QgsLayoutSize(10.5, 13.0, Qgis.LayoutUnit.Millimeters))
                layout.addLayoutItem(pic)
            geo_y = foot_y + 15.0
            _set_shape_rect(
                layout, panel_x, geo_y, panel_w, footer_h - 15.0,
                "#f8fafc", stroke_hex=spec["primary"], stroke_mm=0.22,
            )
            fecha_str = datetime.now().strftime("%Y-%m-%d")
            if en_mode:
                geo_txt = (
                    f"GEODETIC SPECIFICATIONS & TITLE BLOCK\n"
                    f"CRS: {crs_auth} ({crs_desc[:44]})\n"
                    f"Numeric scale: {scale_str}  |  Date: {fecha_str}\n"
                    f"System: HydroTorrens · QGIS 4"
                )
            else:
                geo_txt = (
                    f"ESPECIFICACIONES GEODÉSICAS Y RÓTULO\n"
                    f"SRC: {crs_auth} ({crs_desc[:44]})\n"
                    f"Escala numérica: {scale_str}  |  Fecha: {fecha_str}\n"
                    f"Sistema: HydroTorrens · QGIS 4"
                )
            _add_label(
                layout, geo_txt,
                panel_x + 2.2, geo_y + 1.4, panel_w - 4.4, footer_h - 16.5,
                size_pt=5.8, color_hex=spec["text"], bold=False,
            )
        else:
            if style_key == MAP_STYLE_CONSULTORIA:
                _set_shape_rect(
                    layout, panel_x + 2.0, foot_y, panel_w - 4.0, 0.25,
                    spec["border"], stroke_hex=None,
                )
            ReportMapGenerator._configure_scalebar(
                layout, map_item, crs, panel_x + 2.2, foot_y + 1.8, panel_w - 19.0, style_key
            )
            svg_path = _north_arrow_svg_path()
            if svg_path:
                pic = QgsLayoutItemPicture(layout)
                pic.setPicturePath(svg_path)
                pic.setResizeMode(QgsLayoutItemPicture.ResizeMode.Zoom)
                pic.attemptMove(QgsLayoutPoint(panel_x + panel_w - 13.0, foot_y + 1.2, Qgis.LayoutUnit.Millimeters))
                pic.attemptResize(QgsLayoutSize(10.0, 12.2, Qgis.LayoutUnit.Millimeters))
                layout.addLayoutItem(pic)
            meta_txt = f"{'Scale' if en_mode else 'Escala'} {scale_str}  ·  {crs_auth}"
            if style_key == MAP_STYLE_CONSULTORIA:
                meta_txt += f"\n{crs_desc[:38]}  ·  {datetime.now().strftime('%Y-%m-%d')}"
            _add_label(
                layout, meta_txt,
                panel_x + 2.2, foot_y + 14.2, panel_w - 4.4, 9.5,
                size_pt=6.0, color_hex=spec["muted"], bold=False,
            )

        # ------------------------------------------------------------------
        # Exportación: PNG Base64 (HTML portátil) + PNG 400 DPI / PDF (disco)
        # ------------------------------------------------------------------
        exporter = QgsLayoutExporter(layout)
        b64_png = ""
        png_400_path: Optional[str] = None
        pdf_path: Optional[str] = None

        try:
            with tempfile.TemporaryDirectory(prefix="ht_map_") as tmpdir:
                html_png = os.path.join(tmpdir, "map_html.png")
                img_settings = QgsLayoutExporter.ImageExportSettings()
                img_settings.dpi = int(html_dpi)
                img_settings.cropToContents = False
                res = exporter.exportToImage(html_png, img_settings)
                if res == QgsLayoutExporter.ExportResult.Success and os.path.isfile(html_png):
                    with open(html_png, "rb") as fh:
                        b64_png = base64.b64encode(fh.read()).decode("ascii")

            if export_400dpi and plates_dir and plate_filename_stem:
                try:
                    os.makedirs(plates_dir, exist_ok=True)
                    p_png = os.path.join(plates_dir, f"{plate_filename_stem}_400dpi.png")
                    img_hi = QgsLayoutExporter.ImageExportSettings()
                    img_hi.dpi = int(PLATE_HIGH_DPI)
                    img_hi.cropToContents = False
                    if exporter.exportToImage(p_png, img_hi) == QgsLayoutExporter.ExportResult.Success:
                        png_400_path = p_png

                    p_pdf = os.path.join(plates_dir, f"{plate_filename_stem}.pdf")
                    pdf_cfg = QgsLayoutExporter.PdfExportSettings()
                    pdf_cfg.dpi = int(PLATE_HIGH_DPI)
                    pdf_cfg.forceVectorOutput = False
                    if exporter.exportToPdf(p_pdf, pdf_cfg) == QgsLayoutExporter.ExportResult.Success:
                        pdf_path = p_pdf
                except Exception as exc:
                    _LOGGER.debug("Exportación PDF opcional omitida: %s", exc)
        finally:
            try:
                layout.clear()
            except Exception as exc:
                _LOGGER.debug("Limpieza de QgsPrintLayout omitida: %s", exc)
            try:
                tmp_proj.clear()
            except Exception as exc:
                _LOGGER.debug("Limpieza de QgsProject temporal omitida: %s", exc)
            import gc
            gc.collect()

        if not b64_png:
            return None

        return {
            "b64": b64_png,
            "png_400": png_400_path,
            "pdf": pdf_path,
            "scale": scale_str,
            "crs": crs_auth,
            "style": style_key,
            "title": title,
            "plate_code": plate_code,
        }

    # -----------------------------------------------------------------------
    # GENERADORES POR INFORME
    # -----------------------------------------------------------------------

    @classmethod
    def build_morphometrics_maps(
        cls,
        context: dict[str, Any],
        results: dict[str, Any],
        style_key: Optional[str] = None,
        plates_dir: Optional[str] = None,
        export_400dpi: Optional[bool] = None,
        log_callback: Optional[Callable[[str], None]] = None,
    ) -> dict[str, dict[str, Any]]:
        """Genera Mapa 1A (Relieve, Red Strahler y Cauce) y Mapa 1B (Pendientes IGAC)."""
        prefs = get_saved_map_prefs()
        if not prefs.get("include_maps", True) and style_key is None:
            return {}
        style = style_key or prefs["style"]
        do_400 = prefs["export_400dpi"] if export_400dpi is None else bool(export_400dpi)

        watershed_shp = context.get("watershed_shp")
        if not watershed_shp or not os.path.isfile(watershed_shp):
            return {}

        basin_name = str(context.get("basin_name") or "Cuenca")
        slug = str(context.get("slug") or "cuenca")
        maps_out: dict[str, dict[str, Any]] = {}

        # --- MAPA 1A: Relieve, Red Hídrica (Strahler) y Cauce Principal ---
        try:
            tmp_proj = QgsProject()
            ws = QgsVectorLayer(watershed_shp, "Divisoria de cuenca", "ogr")
            if ws.isValid():
                crs = ws.crs()
                ext = ws.extent()
                _style_watershed_print(ws, fill_rgba="21,96,130,14")

                layers: list[Any] = []
                legend_layers: list[Any] = []

                pour_shp = context.get("pour_shp")
                if pour_shp and os.path.isfile(pour_shp):
                    pp = QgsVectorLayer(pour_shp, "Punto de cierre", "ogr")
                    if pp.isValid():
                        _style_pour_point_print(pp, label_text="Salida")
                        layers.append(pp)
                        legend_layers.append(pp)

                mc_shp = context.get("main_channel_shp")
                if mc_shp and os.path.isfile(mc_shp):
                    mc = QgsVectorLayer(mc_shp, "Cauce principal", "ogr")
                    if mc.isValid():
                        _style_main_channel_print(mc)
                        layers.append(mc)
                        legend_layers.append(mc)

                net_shp = context.get("drainage_clipped_shp") or context.get("drainage_shp")
                if net_shp and os.path.isfile(net_shp):
                    net = QgsVectorLayer(net_shp, "Red hídrica (Strahler)", "ogr")
                    if net.isValid():
                        HydrologySymbology.style_drainage_network_vector(net)
                        layers.append(net)
                        legend_layers.append(net)

                layers.append(ws)
                legend_layers.append(ws)

                relief_tif = context.get("relief_tif")
                if relief_tif and os.path.isfile(relief_tif):
                    rel = QgsRasterLayer(relief_tif, "Relieve topográfico")
                    if rel.isValid():
                        rel.renderer().setOpacity(0.82)
                        layers.append(rel)

                basic = results.get("basic") or {}
                relief_d = results.get("relief") or {}
                z_min_v = float(basic.get("elevation_min_m") or basic.get("z_min_m") or 0)
                z_max_v = float(basic.get("elevation_max_m") or basic.get("z_max_m") or 0)
                slp_v = float(relief_d.get("mean_slope_percent") or relief_d.get("mean_slope_pct") or 0)
                extra_lines = [
                    f"Área A = {float(basic.get('area_km2') or 0):.3f} km²",
                    f"Perímetro P = {float(basic.get('perimeter_km') or 0):.2f} km",
                    f"Cotas: {z_min_v:.0f} – {z_max_v:.0f} m s. n. m.",
                    f"Pendiente media S = {slp_v:.2f} %",
                ]

                plate = cls.render_map_plate(
                    tmp_proj=tmp_proj,
                    map_layers=layers,
                    legend_layers=legend_layers,
                    extent=ext,
                    crs=crs,
                    title="Relieve, Red Hídrica (Strahler) y Cauce Principal",
                    subtitle="Jerarquía fluvial, divisoria topográfica y punto de cierre",
                    basin_name=basin_name,
                    plate_code="Mapa 1A",
                    style_key=style,
                    extra_box_title="Síntesis morfométrica",
                    extra_box_lines=extra_lines,
                    plates_dir=plates_dir,
                    plate_filename_stem=f"{slug}_mapa_1A_relieve_red",
                    export_400dpi=do_400,
                )
                if plate:
                    plate["caption"] = (
                        f"Mapa 1A. Relieve topográfico, divisoria, red de drenaje jerarquizada por orden de "
                        f"Strahler y cauce principal de la cuenca {basin_name} (escala {plate['scale']}, {plate['crs']})."
                    )
                    maps_out["relief_network"] = plate
                    if log_callback:
                        log_callback(f"🗺️ Mapa 1A (Relieve y Red Hídrica) renderizado ({plate['scale']}).")
        except Exception as err:
            if log_callback:
                log_callback(f"⚠️ No se pudo generar Mapa 1A (Relieve y Red): {err}")

        # --- MAPA 1B: Pendientes de la Cuenca (Clases IGAC %) ---
        slope_tif = context.get("slope_clipped_tif") or context.get("slope_pct_tif")
        if slope_tif and os.path.isfile(slope_tif):
            try:
                tmp_proj = QgsProject()
                ws = QgsVectorLayer(watershed_shp, "Divisoria de cuenca", "ogr")
                slp = QgsRasterLayer(slope_tif, "Pendientes IGAC (%)")
                if ws.isValid() and slp.isValid():
                    crs = ws.crs()
                    ext = ws.extent()
                    _style_watershed_print(ws, fill_rgba="255,255,255,0")
                    HydrologySymbology.style_slope_percent(slp)

                    layers = []
                    legend_layers = []

                    pour_shp = context.get("pour_shp")
                    if pour_shp and os.path.isfile(pour_shp):
                        pp = QgsVectorLayer(pour_shp, "Punto de cierre", "ogr")
                        if pp.isValid():
                            _style_pour_point_print(pp, label_text="Salida")
                            layers.append(pp)
                            legend_layers.append(pp)

                    net_shp = context.get("drainage_clipped_shp") or context.get("drainage_shp")
                    if net_shp and os.path.isfile(net_shp):
                        net = QgsVectorLayer(net_shp, "Red hídrica", "ogr")
                        if net.isValid():
                            _style_drainage_subtle(net)
                            layers.append(net)

                    layers.append(ws)
                    layers.append(slp)
                    legend_layers.append(ws)
                    legend_layers.append(slp)

                    plate = cls.render_map_plate(
                        tmp_proj=tmp_proj,
                        map_layers=layers,
                        legend_layers=legend_layers,
                        extent=ext,
                        crs=crs,
                        title="Distribución Espacial de Pendientes (Clases IGAC %)",
                        subtitle="Clasificación geomorfológica estándar IGAC / FAO",
                        basin_name=basin_name,
                        plate_code="Mapa 1B",
                        style_key=style,
                        plates_dir=plates_dir,
                        plate_filename_stem=f"{slug}_mapa_1B_pendientes_igac",
                        export_400dpi=do_400,
                    )
                    if plate:
                        plate["caption"] = (
                            f"Mapa 1B. Mapa de pendientes del terreno en porcentaje clasificadas según rangos "
                            f"geomorfológicos IGAC / FAO para la cuenca {basin_name} (escala {plate['scale']}, {plate['crs']})."
                        )
                        maps_out["slope"] = plate
                        if log_callback:
                            log_callback(f"🗺️ Mapa 1B (Pendientes IGAC %) renderizado ({plate['scale']}).")
            except Exception as err:
                if log_callback:
                    log_callback(f"⚠️ No se pudo generar Mapa 1B (Pendientes): {err}")

        return maps_out

    @classmethod
    def build_land_cover_maps(
        cls,
        context: dict[str, Any],
        lc_metadata: dict[str, Any],
        style_key: Optional[str] = None,
        plates_dir: Optional[str] = None,
        export_400dpi: Optional[bool] = None,
        log_callback: Optional[Callable[[str], None]] = None,
    ) -> dict[str, dict[str, Any]]:
        """
        Genera hasta 3 mapas para reporte_cobertura_clc.html:
          - Mapa 2A: Coberturas de la Tierra (CORINE Land Cover Colombia)
          - Mapa 2B: Número de Curva CN (USDA-NRCS TR-55, AMC-II)
          - Mapa 2C: Coeficiente de Escorrentía C(Tr) multiperiodo (Suárez, 2001)
        """
        prefs = get_saved_map_prefs()
        if not prefs.get("include_maps", True) and style_key is None:
            return {}
        style = style_key or prefs["style"]
        do_400 = prefs["export_400dpi"] if export_400dpi is None else bool(export_400dpi)

        watershed_shp = context.get("watershed_shp")
        clc_shp = context.get("land_cover_shp")
        if not watershed_shp or not os.path.isfile(watershed_shp):
            return {}

        basin_name = str(context.get("basin_name") or "Cuenca")
        slug = str(context.get("slug") or "cuenca")
        maps_out: dict[str, dict[str, Any]] = {}

        # --- MAPA 2A: Coberturas de la Tierra (CORINE Land Cover) ---
        if clc_shp and os.path.isfile(clc_shp):
            try:
                tmp_proj = QgsProject()
                ws = QgsVectorLayer(watershed_shp, "Divisoria de cuenca", "ogr")
                clc = QgsVectorLayer(clc_shp, "Cobertura CLC Colombia", "ogr")
                if ws.isValid() and clc.isValid():
                    crs = ws.crs()
                    ext = ws.extent()
                    _style_watershed_print(ws, fill_rgba="255,255,255,0")
                    HydrologySymbology.style_land_cover(clc)
                    try:
                        clc.setOpacity(0.84)
                    except Exception as exc:
                        _LOGGER.debug("Opacidad de capa CLC opcional omitida: %s", exc)

                    layers: list[Any] = []
                    legend_layers: list[Any] = []

                    pour_shp = context.get("pour_shp")
                    if pour_shp and os.path.isfile(pour_shp):
                        pp = QgsVectorLayer(pour_shp, "Punto de cierre", "ogr")
                        if pp.isValid():
                            _style_pour_point_print(pp, label_text="Salida")
                            layers.append(pp)

                    net_shp = context.get("drainage_clipped_shp") or context.get("drainage_shp")
                    if net_shp and os.path.isfile(net_shp):
                        net = QgsVectorLayer(net_shp, "Red hídrica", "ogr")
                        if net.isValid():
                            _style_drainage_subtle(net)
                            layers.append(net)

                    layers.append(ws)
                    layers.append(clc)
                    legend_layers.append(clc)

                    relief_tif = context.get("relief_tif")
                    if relief_tif and os.path.isfile(relief_tif):
                        rel = QgsRasterLayer(relief_tif, "Relieve base")
                        if rel.isValid():
                            rel.renderer().setOpacity(0.35)
                            layers.append(rel)

                    plate = cls.render_map_plate(
                        tmp_proj=tmp_proj,
                        map_layers=layers,
                        legend_layers=legend_layers,
                        extent=ext,
                        crs=crs,
                        title="Coberturas de la Tierra (CORINE Land Cover)",
                        subtitle=str(lc_metadata.get("source_label") or "Paleta oficial CLC Colombia"),
                        basin_name=basin_name,
                        plate_code="Mapa 2A",
                        style_key=style,
                        plates_dir=plates_dir,
                        plate_filename_stem=f"{slug}_mapa_2A_cobertura_clc",
                        export_400dpi=do_400,
                    )
                    if plate:
                        plate["caption"] = (
                            f"Mapa 2A. Distribución espacial de coberturas de la tierra bajo la leyenda "
                            f"CORINE Land Cover Colombia en la cuenca {basin_name} (escala {plate['scale']}, {plate['crs']})."
                        )
                        maps_out["clc"] = plate
                        if log_callback:
                            log_callback(f"🗺️ Mapa 2A (Coberturas CLC) renderizado ({plate['scale']}).")
            except Exception as err:
                if log_callback:
                    log_callback(f"⚠️ No se pudo generar Mapa 2A (Coberturas CLC): {err}")

            # --- MAPA 2B: Número de Curva CN (USDA-NRCS TR-55) ---
            try:
                cn_sum = lc_metadata.get("cn_summary") or {}
                hsg = str(cn_sum.get("hsg") or "B")
                tmp_proj = QgsProject()
                ws = QgsVectorLayer(watershed_shp, "Divisoria de cuenca", "ogr")
                clc_src = QgsVectorLayer(clc_shp, "tmp_clc", "ogr")
                cn_lyr = _populate_cn_layer(clc_src, hsg=hsg) if clc_src.isValid() else None
                if ws.isValid() and cn_lyr is not None and cn_lyr.isValid():
                    crs = ws.crs()
                    ext = ws.extent()
                    _style_watershed_print(ws, fill_rgba="255,255,255,0")

                    layers = []
                    legend_layers = []

                    net_shp = context.get("drainage_clipped_shp") or context.get("drainage_shp")
                    if net_shp and os.path.isfile(net_shp):
                        net = QgsVectorLayer(net_shp, "Red hídrica", "ogr")
                        if net.isValid():
                            _style_drainage_subtle(net)
                            layers.append(net)

                    layers.append(ws)
                    layers.append(cn_lyr)
                    legend_layers.append(ws)
                    legend_layers.append(cn_lyr)

                    relief_tif = context.get("relief_tif")
                    if relief_tif and os.path.isfile(relief_tif):
                        rel = QgsRasterLayer(relief_tif, "Relieve base")
                        if rel.isValid():
                            rel.renderer().setOpacity(0.30)
                            layers.append(rel)

                    extra_cn: list[str] = []
                    if cn_sum.get("cn_amc2") is not None:
                        cn2 = float(cn_sum["cn_amc2"])
                        cn1 = float(cn_sum.get("cn_amc1") or 0.0)
                        cn3 = float(cn_sum.get("cn_amc3") or 0.0)
                        s_mm = float(
                            cn_sum.get("retention_s_mm")
                            or cn_sum.get("s_mm")
                            or ((25400.0 / cn2) - 254.0 if cn2 > 0 else 0.0)
                        )
                        extra_cn = [
                            f"Grupo Hidrológico: HSG {hsg}",
                            f"CN (AMC-II normal) = {cn2:.2f}",
                            f"CN (AMC-I seco) = {cn1:.1f}  |  AMC-III = {cn3:.1f}",
                            f"Retención S = {s_mm:.1f} mm  |  Ia = {0.2 * s_mm:.1f} mm",
                        ]

                    plate = cls.render_map_plate(
                        tmp_proj=tmp_proj,
                        map_layers=layers,
                        legend_layers=legend_layers,
                        extent=ext,
                        crs=crs,
                        title=f"Número de Curva CN (USDA-NRCS · HSG {hsg})",
                        subtitle="Distribución espacial en condición antecedente normal (AMC-II)",
                        basin_name=basin_name,
                        plate_code="Mapa 2B",
                        style_key=style,
                        extra_box_title="Parámetros SCS-CN compuestos",
                        extra_box_lines=extra_cn or None,
                        plates_dir=plates_dir,
                        plate_filename_stem=f"{slug}_mapa_2B_numero_curva_cn",
                        export_400dpi=do_400,
                    )
                    if plate:
                        plate["caption"] = (
                            f"Mapa 2B. Distribución espacial del Número de Curva (CN) en condición AMC-II para "
                            f"el Grupo Hidrológico de Suelo {hsg} (USDA-NRCS TR-55) en la cuenca {basin_name} "
                            f"(escala {plate['scale']}, {plate['crs']})."
                        )
                        maps_out["cn"] = plate
                        if log_callback:
                            log_callback(f"🗺️ Mapa 2B (Número de Curva CN) renderizado ({plate['scale']}).")
            except Exception as err:
                if log_callback:
                    log_callback(f"⚠️ No se pudo generar Mapa 2B (Número de Curva CN): {err}")

        # --- MAPA 2C: Coeficiente de Escorrentía C(Tr) multiperiodo ---
        runoff_c_shp = context.get("runoff_c_shp")
        if runoff_c_shp and os.path.isfile(runoff_c_shp):
            try:
                tmp_proj = QgsProject()
                ws = QgsVectorLayer(watershed_shp, "Divisoria de cuenca", "ogr")
                rc = QgsVectorLayer(runoff_c_shp, "Coeficiente C (Tr=100 años)", "ogr")
                if ws.isValid() and rc.isValid():
                    crs = ws.crs()
                    ext = ws.extent()
                    _style_watershed_print(ws, fill_rgba="255,255,255,0")
                    _style_runoff_c_multi_tr(rc)

                    layers = []
                    legend_layers = []

                    net_shp = context.get("drainage_clipped_shp") or context.get("drainage_shp")
                    if net_shp and os.path.isfile(net_shp):
                        net = QgsVectorLayer(net_shp, "Red hídrica", "ogr")
                        if net.isValid():
                            _style_drainage_subtle(net)
                            layers.append(net)

                    layers.append(ws)
                    layers.append(rc)
                    legend_layers.append(rc)

                    relief_tif = context.get("relief_tif")
                    if relief_tif and os.path.isfile(relief_tif):
                        rel = QgsRasterLayer(relief_tif, "Relieve base")
                        if rel.isValid():
                            rel.renderer().setOpacity(0.28)
                            layers.append(rel)

                    # Tabla-resumen multi-Tr en panel lateral
                    rc_sum = lc_metadata.get("runoff_c_summary") or {}
                    c_by_tr = rc_sum.get("weighted_c_by_tr") or rc_sum.get("c_by_tr") or {}
                    extra_c: list[str] = []
                    if c_by_tr:
                        extra_c.append(
                            f"Cuenca: C2={float(c_by_tr.get('2', 0)):.3f} · "
                            f"C10={float(c_by_tr.get('10', 0)):.3f}"
                        )
                        extra_c.append(
                            f"        C50={float(c_by_tr.get('50', 0)):.3f} · "
                            f"C100={float(c_by_tr.get('100', 0)):.3f}"
                        )
                    rows_c = (rc_sum.get("breakdown") or rc_sum.get("rows") or [])[:4]
                    for r_item in rows_c:
                        cat_lbl = str(r_item.get("suarez_label") or r_item.get("clc_name") or "")[:18]
                        slp_lbl = str(r_item.get("slope_class") or "")
                        c_map = r_item.get("c_by_tr") or {}
                        extra_c.append(
                            f"{cat_lbl} ({slp_lbl}): {float(c_map.get('2', 0)):.2f}/"
                            f"{float(c_map.get('10', 0)):.2f}/{float(c_map.get('100', 0)):.2f}"
                        )

                    plate = cls.render_map_plate(
                        tmp_proj=tmp_proj,
                        map_layers=layers,
                        legend_layers=legend_layers,
                        extent=ext,
                        crs=crs,
                        title="Coeficiente de Escorrentía C(Tr) — Suárez (2001)",
                        subtitle="Cruce espacial CLC × Pendiente (etiquetas C2 · C10 · C100)",
                        basin_name=basin_name,
                        plate_code="Mapa 2C",
                        style_key=style,
                        extra_box_title="Equivalencia C (Tr = 2 / 10 / 100 años)",
                        extra_box_lines=extra_c or None,
                        plates_dir=plates_dir,
                        plate_filename_stem=f"{slug}_mapa_2C_coeficiente_c",
                        export_400dpi=do_400,
                    )
                    if plate:
                        plate["caption"] = (
                            f"Mapa 2C. Distribución espacial del coeficiente de escorrentía C (Suárez, 2001) "
                            f"por cruce CLC × pendiente en la cuenca {basin_name}, simbolizado para Tr = 100 años "
                            f"con etiquetas multiperiodo C2, C10 y C100 (escala {plate['scale']}, {plate['crs']})."
                        )
                        maps_out["runoff_c"] = plate
                        if log_callback:
                            log_callback(f"🗺️ Mapa 2C (Coeficiente C multi-Tr) renderizado ({plate['scale']}).")
            except Exception as err:
                if log_callback:
                    log_callback(f"⚠️ No se pudo generar Mapa 2C (Coeficiente C): {err}")

        # --- Mapa 2D: Rugosidad Hidráulica 2D (Manning n / Strickler Ks) ---
        rough_shp = context.get("roughness_shp")
        rough_sum = lc_metadata.get("roughness_summary") or {}
        if not rough_shp and rough_sum.get("shapefile_path"):
            rough_shp = rough_sum.get("shapefile_path")
        if rough_shp and os.path.isfile(rough_shp):
            try:
                tmp_proj = QgsProject()
                ws = QgsVectorLayer(watershed_shp, "Divisoria de cuenca", "ogr")
                rn_lyr = QgsVectorLayer(rough_shp, "Rugosidad 2D (Manning n)", "ogr")
                if ws.isValid() and rn_lyr.isValid():
                    crs = ws.crs()
                    ext = ws.extent()
                    _style_watershed_print(ws, fill_rgba="255,255,255,0")
                    HydrologySymbology.style_manning_roughness(rn_lyr, field_name="MANNING_N")

                    layers = []
                    legend_layers = []

                    net_shp = context.get("drainage_clipped_shp") or context.get("drainage_shp")
                    if net_shp and os.path.isfile(net_shp):
                        net = QgsVectorLayer(net_shp, "Red hídrica", "ogr")
                        if net.isValid():
                            _style_drainage_subtle(net)
                            layers.append(net)

                    layers.append(ws)
                    layers.append(rn_lyr)
                    legend_layers.append(ws)
                    legend_layers.append(rn_lyr)
                    relief_tif = context.get("relief_tif")
                    if relief_tif and os.path.isfile(relief_tif):
                        rel = QgsRasterLayer(relief_tif, "Relieve base")
                        if rel.isValid():
                            rel.renderer().setOpacity(0.28)
                            layers.append(rel)

                    extra_rn: list[str] = []
                    if rough_sum.get("weighted_n") is not None:
                        extra_rn.append(
                            f"Manning n̄ = {float(rough_sum['weighted_n']):.3f} s/m^(1/3)"
                        )
                        extra_rn.append(
                            f"Strickler Ks = {float(rough_sum.get('weighted_ks', 0)):.1f} m^(1/3)/s"
                        )
                        extra_rn.append(
                            f"Rango: {float(rough_sum.get('n_min_basin', 0)):.3f} – "
                            f"{float(rough_sum.get('n_max_basin', 0)):.3f}"
                        )
                        cust_c = int(rough_sum.get("customized_count", 0) or 0)
                        if cust_c > 0:
                            extra_rn.append(f"Ajustes usuario: {cust_c} clase(s)")

                    plate = cls.render_map_plate(
                        tmp_proj=tmp_proj,
                        map_layers=layers,
                        legend_layers=legend_layers,
                        extent=ext,
                        crs=crs,
                        title="Rugosidad Hidráulica 2D (Manning n)",
                        subtitle="Distribución espacial para modelación 2D (HEC-RAS / Iber / TELEMAC)",
                        basin_name=basin_name,
                        plate_code="Mapa 2D",
                        style_key=style,
                        extra_box_title="Síntesis de rugosidad 2D",
                        extra_box_lines=extra_rn or None,
                        plates_dir=plates_dir,
                        plate_filename_stem=f"{slug}_mapa_2D_rugosidad_manning",
                        export_400dpi=do_400,
                    )
                    if plate:
                        plate["caption"] = (
                            f"Mapa 2D. Distribución espacial del coeficiente de rugosidad de Manning n (2D) "
                            f"en la cuenca {basin_name}, derivado de coberturas CLC / WorldCover + OSM "
                            f"(escala {plate['scale']}, {plate['crs']})."
                        )
                        maps_out["roughness"] = plate
                        if log_callback:
                            log_callback(f"🗺️ Mapa 2D (Rugosidad Hidráulica 2D) renderizado ({plate['scale']}).")
            except Exception as err:
                if log_callback:
                    log_callback(f"⚠️ No se pudo generar Mapa 2D (Rugosidad Hidráulica): {err}")

        return maps_out

    @classmethod
    def build_hydrology_maps(
        cls,
        context: dict[str, Any],
        stations_payload: Optional[dict[str, Any]],
        freq_payload: Optional[dict[str, Any]],
        style_key: Optional[str] = None,
        plates_dir: Optional[str] = None,
        export_400dpi: Optional[bool] = None,
        log_callback: Optional[Callable[[str], None]] = None,
    ) -> dict[str, dict[str, Any]]:
        """
        Genera mapas adaptativos para reporte_hidrologico_ideam.html:
          - Mapa 3A: Red de Estaciones IDEAM y Espacialización (adaptativo N=1, N=2, N>=3)
          - Mapa 3B: Isoyetas P24h (Tr=100 años) cuando N>=3 y existen capas
        """
        prefs = get_saved_map_prefs()
        if not prefs.get("include_maps", True) and style_key is None:
            return {}
        style = style_key or prefs["style"]
        do_400 = prefs["export_400dpi"] if export_400dpi is None else bool(export_400dpi)

        watershed_shp = context.get("watershed_shp")
        if not watershed_shp or not os.path.isfile(watershed_shp):
            return {}

        basin_name = str(context.get("basin_name") or "Cuenca")
        slug = str(context.get("slug") or "cuenca")
        maps_out: dict[str, dict[str, Any]] = {}

        st_list = (stations_payload or {}).get("stations") or []
        included_stations = [
            s for s in st_list
            if s.get("included", True) and float(s.get("thiessen_weight_pct") or 0.0) > 0.0
        ]
        n_active = len(included_stations)
        qc_dep = (stations_payload or {}).get("qc_depuration") or {}
        rejected_codes = {
            str(r.get("code") or "").strip()
            for r in (qc_dep.get("rejected_details") or [])
            if r.get("code")
        }

        stations_gpkg = context.get("stations_final_gpkg") or context.get("stations_gpkg")
        thiessen_gpkg = context.get("thiessen_final_gpkg") or context.get("thiessen_gpkg")
        prelim_gpkg = context.get("stations_gpkg")

        # --- MAPA 3A: Estaciones IDEAM + Espacialización (N=1, N=2, N>=3) ---
        if stations_gpkg and os.path.isfile(stations_gpkg):
            try:
                tmp_proj = QgsProject()
                ws = QgsVectorLayer(watershed_shp, "Divisoria de cuenca", "ogr")
                st_lyr = QgsVectorLayer(stations_gpkg, "Estaciones IDEAM activas", "ogr")
                if ws.isValid() and st_lyr.isValid():
                    crs = ws.crs()
                    ws_ext = ws.extent()
                    _style_ideam_stations_map3a(st_lyr)

                    # Mapa base VersaTiles Muted con etiquetas (siempre debajo del
                    # contorno de la cuenca y Thiessen); respaldo al relieve local
                    # si el equipo está sin conexión a internet.
                    basemap_lyr = _build_versatiles_muted_basemap(log_callback=log_callback)
                    used_versatiles = basemap_lyr is not None

                    layers: list[Any] = [st_lyr]
                    legend_layers: list[Any] = [st_lyr]

                    # Superponer estaciones descartadas por QC (>15 %) si existen
                    rej_lyr = None
                    if rejected_codes and prelim_gpkg and os.path.isfile(prelim_gpkg):
                        rej_lyr = _build_rejected_stations_layer(prelim_gpkg, rejected_codes, crs)
                        if rej_lyr is not None and rej_lyr.isValid():
                            layers.append(rej_lyr)
                            legend_layers.append(rej_lyr)

                    inset_layers: Optional[list[Any]] = None
                    inset_extent: Optional[QgsRectangle] = None
                    inset_title = "Detalle de la cuenca"

                    net_shp = context.get("drainage_clipped_shp") or context.get("drainage_shp")
                    net_lyr = None
                    if net_shp and os.path.isfile(net_shp):
                        net_lyr = QgsVectorLayer(net_shp, "Red hídrica", "ogr")
                        if net_lyr.isValid():
                            _style_drainage_subtle(net_lyr)

                    # Envolvente combinada de cuenca + estaciones activas
                    combined_ext = QgsRectangle(ws_ext)
                    st_pts: list[QgsPointXY] = []
                    for ft in st_lyr.getFeatures():
                        g = ft.geometry()
                        if g and not g.isEmpty():
                            pt = g.asPoint()
                            st_pts.append(pt)
                            combined_ext.combineExtentWith(QgsRectangle(pt, pt))
                    if rej_lyr is not None:
                        for ft in rej_lyr.getFeatures():
                            g = ft.geometry()
                            if g and not g.isEmpty():
                                pt = g.asPoint()
                                combined_ext.combineExtentWith(QgsRectangle(pt, pt))

                    basin_diam = max(math.hypot(ws_ext.width(), ws_ext.height()), 1.0)
                    extra_lines: list[str] = []

                    if n_active <= 1:
                        # --- MODO ESTACIÓN ÚNICA (N = 1) ---
                        _style_watershed_print(ws, fill_rgba="21,96,130,52")
                        ws_center = ws_ext.center()
                        dist_km = 0.0
                        if st_pts:
                            st_pt = st_pts[0]
                            dist_m = math.hypot(st_pt.x() - ws_center.x(), st_pt.y() - ws_center.y())
                            dist_km = (dist_m * 111.32) if crs.isGeographic() else (dist_m / 1000.0)
                            conn_lyr = _build_distance_connector_layer(crs, ws_center, st_pt, dist_km)
                            if conn_lyr is not None and conn_lyr.isValid():
                                layers.append(conn_lyr)
                                legend_layers.append(conn_lyr)

                            # Si la estación está lejos (>1.5× diámetro), activar inset de la cuenca
                            if dist_m > 1.5 * basin_diam:
                                ws_ins = QgsVectorLayer(watershed_shp, "ws_ins", "ogr")
                                _style_watershed_print(ws_ins, fill_rgba="21,96,130,40")
                                inset_layers = [ws_ins]
                                if net_lyr is not None:
                                    inset_layers.insert(0, net_lyr)
                                if basemap_lyr is not None:
                                    inset_layers.append(basemap_lyr)
                                inset_extent = ws_ext
                                inset_title = f"Detalle: {basin_name}"

                        if net_lyr is not None:
                            layers.append(net_lyr)
                        layers.append(ws)
                        legend_layers.append(ws)

                        st0 = included_stations[0] if included_stations else {}
                        title_3a = "Estación IDEAM Representativa (Modo Estación Única)"
                        sub_3a = "Peso areal uniforme 100 % sobre mapa base contextual"
                        extra_lines = [
                            f"Estación: {st0.get('code', 'N/D')} ({str(st0.get('name', ''))[:22]})",
                            f"Peso areal asignado: 100.0 %",
                            f"Distancia al centroide: {dist_km:.2f} km",
                        ]
                        use_ext = combined_ext
                    else:
                        # --- MODO MULTIESTACIÓN (N = 2 o N >= 3) ---
                        _style_watershed_print(ws, fill_rgba="255,255,255,0")
                        if net_lyr is not None:
                            layers.append(net_lyr)
                        layers.append(ws)
                        legend_layers.append(ws)

                        th_lyr = None
                        if thiessen_gpkg and os.path.isfile(thiessen_gpkg):
                            th_lyr = QgsVectorLayer(thiessen_gpkg, "Polígonos de Thiessen", "ogr")
                            if th_lyr.isValid():
                                HydrologySymbology.style_thiessen_polygons(th_lyr)
                                # Etiqueta limpia del sector Thiessen (peso %) para no duplicar
                                # el código+nombre que ya porta el marcador de la estación.
                                pal_th = QgsPalLayerSettings()
                                pal_th.fieldName = "'Peso: ' || format_number(\"peso_pct\", 1) || '%'"
                                pal_th.isExpression = True
                                tf_th = _make_text_format(7.4, "#1e3a5f", bold=True)
                                buf_th = QgsTextBufferSettings()
                                buf_th.setEnabled(True)
                                buf_th.setSize(0.85)
                                buf_th.setColor(QColor(255, 255, 255, 220))
                                tf_th.setBuffer(buf_th)
                                pal_th.setFormat(tf_th)
                                th_lyr.setLabeling(QgsVectorLayerSimpleLabeling(pal_th))
                                th_lyr.setLabelsEnabled(True)
                                layers.append(th_lyr)
                                legend_layers.append(th_lyr)

                        # Verificar si alguna estación lejana hace que la cuenca quede muy pequeña
                        ws_area_box = max(ws_ext.width() * ws_ext.height(), 1e-6)
                        comb_area_box = max(combined_ext.width() * combined_ext.height(), 1e-6)
                        if (ws_area_box / comb_area_box) < 0.12:
                            ws_ins = QgsVectorLayer(watershed_shp, "ws_ins", "ogr")
                            _style_watershed_print(ws_ins, fill_rgba="255,255,255,0")
                            inset_layers = [ws_ins]
                            if th_lyr is not None:
                                th_ins = QgsVectorLayer(thiessen_gpkg, "th_ins", "ogr")
                                HydrologySymbology.style_thiessen_polygons(th_ins)
                                inset_layers.append(th_ins)
                            if basemap_lyr is not None:
                                inset_layers.append(basemap_lyr)
                            inset_extent = ws_ext
                            inset_title = "Detalle Thiessen en cuenca"

                        title_3a = (
                            "Polígonos de Thiessen (2 Estaciones — Mediatriz)"
                            if n_active == 2
                            else f"Red de Estaciones IDEAM y Thiessen Post-QC ({n_active} Estaciones)"
                        )
                        sub_3a = (
                            "Partición por mediatriz bisectriz entre dos estaciones activas"
                            if n_active == 2
                            else "Pesos areales definitivos tras control de calidad IDEAM (< 15 % falt.)"
                        )
                        for s_item in sorted(
                            included_stations,
                            key=lambda d: float(d.get("thiessen_weight_pct") or 0.0),
                            reverse=True,
                        )[:5]:
                            extra_lines.append(
                                f"{s_item.get('code')}: {float(s_item.get('thiessen_weight_pct') or 0):.1f} % "
                                f"({str(s_item.get('name') or '')[:16]})"
                            )
                        if rejected_codes:
                            extra_lines.append(f"Descartadas QC: {', '.join(sorted(rejected_codes))}")
                        use_ext = combined_ext

                    # Margen adicional (6 %) para que las etiquetas de estaciones
                    # ubicadas en los bordes del encuadre jamás rocen el marco.
                    use_ext = QgsRectangle(use_ext)
                    use_ext.scale(1.12)

                    # Capa base debajo del contorno de cuenca y Thiessen:
                    # VersaTiles Muted (OSM + etiquetas) o respaldo al relieve local
                    if used_versatiles and basemap_lyr is not None:
                        layers.append(basemap_lyr)
                    else:
                        relief_tif = context.get("relief_tif")
                        if relief_tif and os.path.isfile(relief_tif):
                            rel = QgsRasterLayer(relief_tif, "Relieve base")
                            if rel.isValid():
                                rel.renderer().setOpacity(0.65)
                                layers.append(rel)

                    if used_versatiles:
                        extra_lines.append("Base: VersaTiles Muted (© OSM)")

                    plate = cls.render_map_plate(
                        tmp_proj=tmp_proj,
                        map_layers=layers,
                        legend_layers=legend_layers,
                        extent=use_ext,
                        crs=crs,
                        title=title_3a,
                        subtitle=sub_3a,
                        basin_name=basin_name,
                        plate_code="Mapa 3A",
                        style_key=style,
                        extra_box_title="Ponderación espacial post-QC",
                        extra_box_lines=extra_lines or None,
                        inset_layers=inset_layers,
                        inset_extent=inset_extent,
                        inset_title=inset_title,
                        inset_avoid_points=[ws_ext.center()] + st_pts,
                        plates_dir=plates_dir,
                        plate_filename_stem=f"{slug}_mapa_3A_estaciones_thiessen",
                        export_400dpi=do_400,
                    )
                    if plate:
                        plate["n_active"] = n_active
                        plate["basemap"] = "versatiles_muted" if used_versatiles else "relief_local"
                        bm_note = (
                            " sobre mapa base vectorial VersaTiles Muted (© OpenStreetMap)"
                            if used_versatiles
                            else ""
                        )
                        if n_active <= 1:
                            plate["caption"] = (
                                f"Mapa 3A. Ubicación de la estación pluviométrica representativa IDEAM respecto "
                                f"a la cuenca {basin_name} bajo modo de estación única (peso 100 %){bm_note} "
                                f"(escala {plate['scale']}, {plate['crs']})."
                            )
                        elif n_active == 2:
                            plate["caption"] = (
                                f"Mapa 3A. Partición de polígonos de Thiessen (mediatriz de 2 estaciones activas) "
                                f"y red pluviométrica IDEAM post-QC en la cuenca {basin_name}{bm_note} "
                                f"(escala {plate['scale']}, {plate['crs']})."
                            )
                        else:
                            plate["caption"] = (
                                f"Mapa 3A. Red de estaciones pluviométricas IDEAM depurada tras control de calidad "
                                f"y polígonos de Thiessen finales ({n_active} estaciones activas) en la cuenca "
                                f"{basin_name}{bm_note} (escala {plate['scale']}, {plate['crs']})."
                            )
                        maps_out["stations_thiessen"] = plate
                        if log_callback:
                            log_callback(
                                f"🗺️ Mapa 3A (Estaciones/Thiessen N={n_active}, "
                                f"{'VersaTiles Muted' if used_versatiles else 'Relieve local'}) "
                                f"renderizado ({plate['scale']})."
                            )
            except Exception as err:
                if log_callback:
                    log_callback(f"⚠️ No se pudo generar Mapa 3A (Estaciones/Thiessen): {err}")

        # --- MAPA 3B: Isoyetas P24h (Tr = 100 años) cuando N >= 3 ---
        iso_tif = context.get("isohyets_tr100_tif")
        iso_gpkg = context.get("isohyets_tr100_gpkg")
        if n_active >= 3 and iso_tif and os.path.isfile(iso_tif):
            try:
                tmp_proj = QgsProject()
                ws = QgsVectorLayer(watershed_shp, "Divisoria de cuenca", "ogr")
                ras = QgsRasterLayer(iso_tif, "Isoyetas P24h Tr=100 (mm)")
                if ws.isValid() and ras.isValid():
                    crs = ws.crs()
                    ext = ws.extent()
                    _style_watershed_print(ws, fill_rgba="255,255,255,0")
                    HydrologySymbology.style_isohyets_raster(ras)

                    layers = []
                    legend_layers = []

                    if stations_gpkg and os.path.isfile(stations_gpkg):
                        st_lyr = QgsVectorLayer(stations_gpkg, "Estaciones IDEAM", "ogr")
                        if st_lyr.isValid():
                            HydrologySymbology.style_ideam_stations(st_lyr)
                            layers.append(st_lyr)
                            legend_layers.append(st_lyr)

                    if iso_gpkg and os.path.isfile(iso_gpkg):
                        cnt = QgsVectorLayer(iso_gpkg, "Curvas isoyetas (mm)", "ogr")
                        if cnt.isValid():
                            HydrologySymbology.style_isohyets_contours(cnt)
                            layers.append(cnt)
                            legend_layers.append(cnt)

                    layers.append(ws)
                    layers.append(ras)
                    legend_layers.append(ws)
                    legend_layers.append(ras)

                    relief_tif = context.get("relief_tif")
                    if relief_tif and os.path.isfile(relief_tif):
                        rel = QgsRasterLayer(relief_tif, "Relieve base")
                        if rel.isValid():
                            rel.renderer().setOpacity(0.32)
                            layers.append(rel)

                    plate = cls.render_map_plate(
                        tmp_proj=tmp_proj,
                        map_layers=layers,
                        legend_layers=legend_layers,
                        extent=ext,
                        crs=crs,
                        title="Isoyetas de Precipitación Máxima P24h (Tr = 100 años)",
                        subtitle="Superficie interpolada y curvas de igual lámina diaria (mm)",
                        basin_name=basin_name,
                        plate_code="Mapa 3B",
                        style_key=style,
                        plates_dir=plates_dir,
                        plate_filename_stem=f"{slug}_mapa_3B_isoyetas_Tr100",
                        export_400dpi=do_400,
                    )
                    if plate:
                        plate["caption"] = (
                            f"Mapa 3B. Distribución espacial e isoyetas de precipitación máxima diaria P24h "
                            f"para periodo de retorno Tr = 100 años en la cuenca {basin_name} "
                            f"(escala {plate['scale']}, {plate['crs']})."
                        )
                        maps_out["isohyets"] = plate
                        if log_callback:
                            log_callback(f"🗺️ Mapa 3B (Isoyetas Tr=100) renderizado ({plate['scale']}).")
            except Exception as err:
                if log_callback:
                    log_callback(f"⚠️ No se pudo generar Mapa 3B (Isoyetas): {err}")

        return maps_out

    @classmethod
    def build_rational_maps(
        cls,
        context: dict[str, Any],
        rational_result: dict[str, Any],
        style_key: Optional[str] = None,
        plates_dir: Optional[str] = None,
        export_400dpi: Optional[bool] = None,
        log_callback: Optional[Callable[[str], None]] = None,
    ) -> dict[str, dict[str, Any]]:
        """Genera Mapa 4A (Síntesis de Cuenca y Caudales de Diseño en el Punto de Cierre)."""
        prefs = get_saved_map_prefs()
        if not prefs.get("include_maps", True) and style_key is None:
            return {}
        style = style_key or prefs["style"]
        do_400 = prefs["export_400dpi"] if export_400dpi is None else bool(export_400dpi)

        watershed_shp = context.get("watershed_shp")
        if not watershed_shp or not os.path.isfile(watershed_shp):
            return {}

        basin_name = str(context.get("basin_name") or "Cuenca")
        slug = str(context.get("slug") or "cuenca")
        maps_out: dict[str, dict[str, Any]] = {}

        try:
            tmp_proj = QgsProject()
            ws = QgsVectorLayer(watershed_shp, "Divisoria de cuenca", "ogr")
            if not ws.isValid():
                return {}
            crs = ws.crs()
            ext = ws.extent()
            _style_watershed_print(ws, fill_rgba="21,96,130,18")

            # Extraer caudales adoptados (respetando la selección hidrológica definitiva)
            uh = rational_result.get("unit_hydrographs") or {}
            sel = uh.get("selection") or {}
            q_sel = sel.get("selected_q_by_tr") or rational_result.get("q_by_tr_primary") or {}
            method_lbl = str(
                sel.get("recommended_method_short")
                or sel.get("recommended_method")
                or "Método Racional"
            )
            q10 = float(q_sel.get("10") or q_sel.get(10) or 0.0)
            q50 = float(q_sel.get("50") or q_sel.get(50) or 0.0)
            q100 = float(q_sel.get("100") or q_sel.get(100) or 0.0)
            area_km2 = float(rational_result.get("area_km2") or 0.0)
            tc_min = float(rational_result.get("tc_min") or 0.0)

            layers: list[Any] = []
            legend_layers: list[Any] = []

            out_shp = context.get("rational_outlet_shp") or context.get("pour_shp")
            if out_shp and os.path.isfile(out_shp):
                out_lyr = QgsVectorLayer(out_shp, "Punto de diseño (salida)", "ogr")
                if out_lyr.isValid():
                    _style_pour_point_print(
                        out_lyr,
                        label_text=f"Q100 = {q100:.2f} m³/s" if q100 > 0 else "Punto de cierre",
                    )
                    layers.append(out_lyr)
                    legend_layers.append(out_lyr)

            mc_shp = context.get("main_channel_shp")
            if mc_shp and os.path.isfile(mc_shp):
                mc = QgsVectorLayer(mc_shp, "Cauce principal", "ogr")
                if mc.isValid():
                    _style_main_channel_print(mc)
                    layers.append(mc)
                    legend_layers.append(mc)

            net_shp = context.get("drainage_clipped_shp") or context.get("drainage_shp")
            if net_shp and os.path.isfile(net_shp):
                net = QgsVectorLayer(net_shp, "Red hídrica", "ogr")
                if net.isValid():
                    HydrologySymbology.style_drainage_network_vector(net)
                    layers.append(net)
                    legend_layers.append(net)

            layers.append(ws)
            legend_layers.append(ws)

            relief_tif = context.get("relief_tif")
            if relief_tif and os.path.isfile(relief_tif):
                rel = QgsRasterLayer(relief_tif, "Relieve topográfico")
                if rel.isValid():
                    rel.renderer().setOpacity(0.80)
                    layers.append(rel)

            extra_lines = [
                f"Área A = {area_km2:.3f} km²  |  Tc = {tc_min:.1f} min",
                f"Método adoptado: {method_lbl[:28]}",
                f"Q(Tr=10 años)  = {q10:.2f} m³/s",
                f"Q(Tr=50 años)  = {q50:.2f} m³/s",
                f"Q(Tr=100 años) = {q100:.2f} m³/s",
            ]

            plate = cls.render_map_plate(
                tmp_proj=tmp_proj,
                map_layers=layers,
                legend_layers=legend_layers,
                extent=ext,
                crs=crs,
                title="Mapa Síntesis de Caudales de Diseño",
                subtitle="Cuenca aportante, cauce principal y descarga de diseño en el cierre",
                basin_name=basin_name,
                plate_code="Mapa 4A",
                style_key=style,
                extra_box_title="Caudales adoptados en cierre",
                extra_box_lines=extra_lines,
                plates_dir=plates_dir,
                plate_filename_stem=f"{slug}_mapa_4A_caudales_diseno",
                export_400dpi=do_400,
            )
            if plate:
                plate["caption"] = (
                    f"Mapa 4A. Mapa síntesis de la cuenca {basin_name}, red de drenaje, cauce principal y "
                    f"caudales de diseño adoptados ({method_lbl}) en el punto de cierre "
                    f"(escala {plate['scale']}, {plate['crs']})."
                )
                maps_out["design_synthesis"] = plate
                if log_callback:
                    log_callback(f"🗺️ Mapa 4A (Síntesis Caudales de Diseño) renderizado ({plate['scale']}).")
        except Exception as err:
            if log_callback:
                log_callback(f"⚠️ No se pudo generar Mapa 4A (Síntesis de Caudales): {err}")

        # --- Mapa 4B: Discretización Semi-distribuida (Subcuencas y Tramos HEC-HMS) ---
        sd_res = (rational_result or {}).get("semi_distributed") or {}
        sd_topo = sd_res.get("topology") or {}
        sub_shp = context.get("subbasins_shp") or sd_topo.get("subbasins_shp")
        rch_shp = context.get("reaches_shp") or sd_topo.get("reaches_shp")
        if sub_shp and os.path.isfile(sub_shp):
            try:
                tmp_proj = QgsProject()
                ws = QgsVectorLayer(watershed_shp, "Divisoria de cuenca", "ogr")
                sub_lyr = QgsVectorLayer(sub_shp, "Subcuencas Semi-distribuidas", "ogr")
                if ws.isValid() and sub_lyr.isValid():
                    crs = ws.crs()
                    ext = ws.extent()
                    _style_watershed_print(ws, fill_rgba="255,255,255,0")
                    HydrologySymbology.style_subbasins(sub_lyr)

                    layers = []
                    legend_layers = []
                    pour_shp = context.get("rational_outlet_shp") or context.get("pour_shp")
                    if pour_shp and os.path.isfile(pour_shp):
                        pt_out = QgsVectorLayer(pour_shp, "Punto de cierre (Out)", "ogr")
                        if pt_out.isValid():
                            _style_pour_point_print(pt_out, label_text="Salida")
                            layers.append(pt_out)
                            legend_layers.append(pt_out)

                    if rch_shp and os.path.isfile(rch_shp):
                        rch_lyr = QgsVectorLayer(rch_shp, "Tramos de tránsito (DAG)", "ogr")
                        if rch_lyr.isValid():
                            HydrologySymbology.style_routing_reaches(rch_lyr)
                            layers.append(rch_lyr)
                            legend_layers.append(rch_lyr)

                    # Capa en memoria de confluencias internas (J1, J2, ...) para lectura clara del DAG
                    juncs_internal = [
                        j for j in (sd_topo.get("junctions") or [])
                        if not j.get("is_outlet") and len(j.get("xy") or []) >= 2
                    ]
                    if juncs_internal:
                        from qgis.PyQt.QtCore import QMetaType
                        from qgis.core import QgsFeature, QgsField, QgsGeometry, QgsPointXY

                        j_uri = f"Point?crs={crs.authid()}" if crs.authid() else "Point"
                        j_lyr = QgsVectorLayer(j_uri, "Confluencias (Nodos J)", "memory")
                        j_pr = j_lyr.dataProvider()
                        j_pr.addAttributes([QgsField("NODO_ID", QMetaType.Type.QString)])
                        j_lyr.updateFields()
                        j_feats = []
                        for jc in juncs_internal:
                            ft = QgsFeature(j_lyr.fields())
                            ft.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(float(jc["xy"][0]), float(jc["xy"][1]))))
                            ft.setAttribute("NODO_ID", str(jc.get("id", "J")))
                            j_feats.append(ft)
                        j_pr.addFeatures(j_feats)
                        j_lyr.updateExtents()
                        if j_lyr.isValid():
                            j_sym = QgsMarkerSymbol.createSimple({
                                "name": "circle",
                                "color": "#f59e0b",
                                "outline_color": "#0e2841",
                                "outline_width": "0.65",
                                "size": "3.0",
                            })
                            j_lyr.setRenderer(QgsSingleSymbolRenderer(j_sym))
                            j_lbl = QgsPalLayerSettings()
                            j_lbl.fieldName = "NODO_ID"
                            j_lbl.dist = 1.6
                            j_tf = QgsTextFormat()
                            j_tf.setSize(8.0)
                            j_tf.setColor(QColor("#0e2841"))
                            j_buf = QgsTextBufferSettings()
                            j_buf.setEnabled(True)
                            j_buf.setSize(1.0)
                            j_buf.setColor(QColor(255, 255, 255, 240))
                            j_tf.setBuffer(j_buf)
                            j_lbl.setFormat(j_tf)
                            j_lyr.setLabeling(QgsVectorLayerSimpleLabeling(j_lbl))
                            j_lyr.setLabelsEnabled(True)
                            layers.insert(1 if layers else 0, j_lyr)
                            legend_layers.insert(1 if legend_layers else 0, j_lyr)

                    layers.extend([ws, sub_lyr])
                    legend_layers.extend([ws, sub_lyr])

                    relief_tif = context.get("relief_tif")
                    if relief_tif and os.path.isfile(relief_tif):
                        rel = QgsRasterLayer(relief_tif, "Relieve base")
                        if rel.isValid():
                            rel.renderer().setOpacity(0.35)
                            layers.append(rel)

                    extra_sd: list[str] = [
                        f"Subcuencas: {len(sd_topo.get('subbasins') or []) or sub_lyr.featureCount()} unidades",
                        f"Tramos DAG: {len(sd_topo.get('reaches') or [])} tramos",
                    ]
                    ref_lbl_sd = str(sd_res.get("lumped_ref_label") or "Agregado")
                    sd100 = next((r for r in (sd_res.get("peak_rows") or []) if r.get("tr") == 100), None)
                    if sd100:
                        extra_sd.append(f"Q100 Semi-dist. = {float(sd100['q_semi_m3s']):.2f} m³/s")
                        if sd100.get("q_lumped_m3s") is not None:
                            extra_sd.append(f"Q100 {ref_lbl_sd} = {float(sd100['q_lumped_m3s']):.2f} m³/s")
                        if sd100.get("delta_vs_lumped_pct") is not None:
                            extra_sd.append(f"Diferencia ΔQp = {float(sd100['delta_vs_lumped_pct']):+.1f}%")

                    plate = cls.render_map_plate(
                        tmp_proj=tmp_proj,
                        map_layers=layers,
                        legend_layers=legend_layers,
                        extent=ext,
                        crs=crs,
                        title="Discretización Semi-distribuida (Subcuencas y Tramos)",
                        subtitle="Partición D8 exacta, parámetros locales y red de tránsito (estilo HEC-HMS)",
                        basin_name=basin_name,
                        plate_code="Mapa 4B",
                        style_key=style,
                        extra_box_title="Síntesis semi-distribuida",
                        extra_box_lines=extra_sd,
                        plates_dir=plates_dir,
                        plate_filename_stem=f"{slug}_mapa_4B_subcuencas_hechms",
                        export_400dpi=do_400,
                    )
                    if plate:
                        plate["caption"] = (
                            f"Mapa 4B. Discretización semi-distribuida de la cuenca {basin_name} en subcuencas "
                            f"incrementales y tramos de tránsito hidráulico DAG (escala {plate['scale']}, {plate['crs']})."
                        )
                        maps_out["semidistributed"] = plate
                        if log_callback:
                            log_callback(f"🗺️ Mapa 4B (Subcuencas Semi-distribuidas) renderizado ({plate['scale']}).")
            except Exception as err:
                if log_callback:
                    log_callback(f"⚠️ No se pudo generar Mapa 4B (Subcuencas): {err}")

        return maps_out


def QgsLayoutMeasurement_or_mm(mm_val: float):
    """Devuelve QgsLayoutMeasurement en milímetros compatible con PyQGIS 4."""
    from qgis.core import QgsLayoutMeasurement

    return QgsLayoutMeasurement(float(mm_val), Qgis.LayoutUnit.Millimeters)


__all__ = [
    "MAP_STYLE_CONSULTORIA",
    "MAP_STYLE_ACADEMICO",
    "MAP_STYLE_NORMATIVO",
    "MAP_STYLE_ORDER",
    "MAP_STYLE_SPECS",
    "MAP_PLATE_CSS",
    "MAP_LIGHTBOX_HTML",
    "render_map_plate_html",
    "get_saved_map_prefs",
    "save_map_prefs",
    "ReportMapGenerator",
]

