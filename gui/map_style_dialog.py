# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Selector Visual de Estilo Cartográfico para Informes HTML (PyQt6 / QGIS 4)
 Archivo: gui/map_style_dialog.py

 Muestra 3 tarjetas esquemáticas dibujadas vectorialmente con QPainter (sin
 imágenes externas, 100 % portátil entre equipos) para que el usuario elija
 visualmente el estilo cartográfico de sus láminas y configure la exportación
 adicional a 400 DPI (PNG + PDF).
-------------------------------------------------------------------------------
"""

from __future__ import annotations

from typing import Optional

from qgis.PyQt.QtCore import QPointF, QRectF, Qt
from qgis.PyQt.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from ..core.i18n import is_english, tr_text, translate_widget_tree
from ..core.report_maps import (
    MAP_STYLE_ACADEMICO,
    MAP_STYLE_CONSULTORIA,
    MAP_STYLE_NORMATIVO,
    MAP_STYLE_ORDER,
    MAP_STYLE_SPECS,
    get_saved_map_prefs,
    save_map_prefs,
)
from .theme import apply_hydro_theme, fit_dialog_to_screen, wrap_in_scroll_area


def format_map_style_button_label(prefs: Optional[dict] = None) -> str:
    """Devuelve texto compacto para el botón selector de estilo de mapa."""
    p = prefs or get_saved_map_prefs()
    if not p.get("include_maps", True):
        return tr_text("Mapas: Desactivados")
    spec = MAP_STYLE_SPECS.get(p.get("style", MAP_STYLE_CONSULTORIA))
    short = spec["short_name"] if spec else "Consultoría Moderna"
    suffix = " · 400 DPI" if p.get("export_400dpi", True) else " · HTML"
    return tr_text(f"Mapa: {short}{suffix}")


def _render_style_preview_pixmap(style_key: str, width: int = 236, height: int = 152) -> QPixmap:
    """
    Dibuja un esquema fiel en miniatura del QgsPrintLayout para el estilo
    seleccionado (relieve, cuenca, cauces, grilla, panel lateral, leyenda y
    mancheta), garantizando portabilidad total sin archivos de imagen externos.
    """
    pm = QPixmap(width, height)
    pm.fill(QColor("#ffffff"))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    spec = MAP_STYLE_SPECS[style_key]
    W, H = float(width), float(height)

    # Fondo de hoja y marco exterior
    if style_key == MAP_STYLE_NORMATIVO:
        p.setPen(QPen(QColor(spec["primary"]), 1.6))
        p.setBrush(QBrush(QColor("#ffffff")))
        p.drawRect(QRectF(4, 4, W - 8, H - 8))
        p.setPen(QPen(QColor(spec["primary"]), 0.7))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(6.5, 6.5, W - 13, H - 13))
        ix, iy, iw, ih = 9.0, 9.0, W - 18.0, H - 18.0
    else:
        p.setPen(QPen(QColor("#cbd5e1"), 1.0))
        p.setBrush(QBrush(QColor("#ffffff")))
        p.drawRect(QRectF(1, 1, W - 2, H - 2))
        ix, iy, iw, ih = 7.0, 7.0, W - 14.0, H - 14.0

    panel_w = iw * (0.28 if style_key != MAP_STYLE_ACADEMICO else 0.25)
    panel_x = ix + iw - panel_w
    map_x = ix + 8.0
    map_y = iy + 7.0
    map_w = (panel_x - ix) - 15.0
    map_h = ih - 14.0

    # Fondo del mapa + relieve estilizado
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(QColor("#e8f1ea" if style_key != MAP_STYLE_ACADEMICO else "#f5f7f6")))
    p.drawRect(QRectF(map_x, map_y, map_w, map_h))

    # Silueta de cuenca + red hídrica estilizada
    basin = QPainterPath()
    basin.moveTo(map_x + map_w * 0.20, map_y + map_h * 0.25)
    basin.cubicTo(
        map_x + map_w * 0.45, map_y + map_h * 0.08,
        map_x + map_w * 0.85, map_y + map_h * 0.16,
        map_x + map_w * 0.82, map_y + map_h * 0.50,
    )
    basin.cubicTo(
        map_x + map_w * 0.78, map_y + map_h * 0.82,
        map_x + map_w * 0.44, map_y + map_h * 0.90,
        map_x + map_w * 0.22, map_y + map_h * 0.72,
    )
    basin.cubicTo(
        map_x + map_w * 0.10, map_y + map_h * 0.56,
        map_x + map_w * 0.10, map_y + map_h * 0.36,
        map_x + map_w * 0.20, map_y + map_h * 0.25,
    )
    p.setBrush(QBrush(QColor(21, 96, 130, 32)))
    p.setPen(QPen(QColor("#0e2841"), 1.5))
    p.drawPath(basin)

    # Red hídrica + cauce principal
    p.setPen(QPen(QColor("#38bdf8"), 0.8))
    p.drawLine(QPointF(map_x + map_w * 0.30, map_y + map_h * 0.34), QPointF(map_x + map_w * 0.50, map_y + map_h * 0.48))
    p.drawLine(QPointF(map_x + map_w * 0.68, map_y + map_h * 0.28), QPointF(map_x + map_w * 0.52, map_y + map_h * 0.52))
    p.setPen(QPen(QColor("#0284c7"), 1.6))
    p.drawLine(QPointF(map_x + map_w * 0.72, map_y + map_h * 0.26), QPointF(map_x + map_w * 0.50, map_y + map_h * 0.54))
    p.drawLine(QPointF(map_x + map_w * 0.50, map_y + map_h * 0.54), QPointF(map_x + map_w * 0.28, map_y + map_h * 0.74))

    # Punto de cierre
    p.setBrush(QBrush(QColor("#dc2626")))
    p.setPen(QPen(QColor("#ffffff"), 0.9))
    p.drawEllipse(QPointF(map_x + map_w * 0.28, map_y + map_h * 0.74), 2.8, 2.8)

    # Grilla según estilo
    if style_key == MAP_STYLE_CONSULTORIA:
        p.setPen(QPen(QColor(100, 116, 139, 75), 0.5))
        for k in (1, 2, 3):
            gx = map_x + map_w * (k / 4.0)
            gy = map_y + map_h * (k / 4.0)
            p.drawLine(QPointF(gx, map_y), QPointF(gx, map_y + map_h))
            p.drawLine(QPointF(map_x, gy), QPointF(map_x + map_w, gy))
        p.setPen(QPen(QColor("#334155"), 0.9))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(map_x, map_y, map_w, map_h))
    elif style_key == MAP_STYLE_ACADEMICO:
        # Marco negro fino + marcas exteriores (ticks) sin grilla interna
        p.setPen(QPen(QColor("#111827"), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(map_x, map_y, map_w, map_h))
        for k in (1, 2, 3):
            gx = map_x + map_w * (k / 4.0)
            gy = map_y + map_h * (k / 4.0)
            p.drawLine(QPointF(gx, map_y - 3.0), QPointF(gx, map_y))
            p.drawLine(QPointF(gx, map_y + map_h), QPointF(gx, map_y + map_h + 3.0))
            p.drawLine(QPointF(map_x - 3.0, gy), QPointF(map_x, gy))
            p.drawLine(QPointF(map_x + map_w, gy), QPointF(map_x + map_w + 3.0, gy))
    else:
        # Normativo IGAC/ANLA: marco cebra + grilla completa
        p.setPen(QPen(QColor(148, 163, 184, 120), 0.5))
        for k in (1, 2, 3):
            gx = map_x + map_w * (k / 4.0)
            gy = map_y + map_h * (k / 4.0)
            p.drawLine(QPointF(gx, map_y), QPointF(gx, map_y + map_h))
            p.drawLine(QPointF(map_x, gy), QPointF(map_x + map_w, gy))
        # Segmentos cebra
        for k in range(4):
            seg_w = map_w / 4.0
            seg_h = map_h / 4.0
            col = QColor(spec["primary"]) if k % 2 == 0 else QColor("#ffffff")
            p.setBrush(QBrush(col))
            p.setPen(QPen(QColor(spec["primary"]), 0.5))
            p.drawRect(QRectF(map_x + k * seg_w, map_y - 2.4, seg_w, 2.4))
            p.drawRect(QRectF(map_x + k * seg_w, map_y + map_h, seg_w, 2.4))
            p.drawRect(QRectF(map_x - 2.4, map_y + k * seg_h, 2.4, seg_h))
            p.drawRect(QRectF(map_x + map_w, map_y + k * seg_h, 2.4, seg_h))

    # Panel lateral derecho
    if style_key == MAP_STYLE_CONSULTORIA:
        p.setBrush(QBrush(QColor("#f8fafc")))
        p.setPen(QPen(QColor("#cbd5e1"), 0.8))
        p.drawRect(QRectF(panel_x, iy, panel_w, ih))
        # Encabezado azul marino
        p.setBrush(QBrush(QColor("#0e2841")))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRect(QRectF(panel_x, iy, panel_w, 19.0))
        p.setPen(QColor("#ffffff"))
        f = QFont()
        f.setPointSizeF(5.5)
        f.setWeight(QFont.Weight.Bold)
        p.setFont(f)
        p.drawText(QRectF(panel_x + 3, iy + 3, panel_w - 6, 13), Qt.AlignmentFlag.AlignLeft, "MAPA 1A\nRelieve y Red")
        ly = iy + 25.0
    elif style_key == MAP_STYLE_NORMATIVO:
        p.setBrush(QBrush(QColor("#ffffff")))
        p.setPen(QPen(QColor(spec["primary"]), 0.9))
        p.drawRect(QRectF(panel_x, iy, panel_w, ih))
        p.setBrush(QBrush(QColor("#f1f5f9")))
        p.drawRect(QRectF(panel_x, iy, panel_w, 18.0))
        p.setPen(QColor(spec["primary"]))
        f = QFont()
        f.setPointSizeF(5.2)
        f.setWeight(QFont.Weight.Bold)
        p.setFont(f)
        p.drawText(QRectF(panel_x + 2, iy + 3, panel_w - 4, 13), Qt.AlignmentFlag.AlignCenter, "PLANCHA IGAC\nCONVENCIONES")
        # Bloque mancheta inferior
        p.setBrush(QBrush(QColor("#f8fafc")))
        p.setPen(QPen(QColor(spec["primary"]), 0.7))
        p.drawRect(QRectF(panel_x, iy + ih - 24.0, panel_w, 24.0))
        p.setPen(QColor("#334155"))
        f2 = QFont()
        f2.setPointSizeF(4.6)
        p.setFont(f2)
        p.drawText(QRectF(panel_x + 3, iy + ih - 22, panel_w - 6, 20), Qt.AlignmentFlag.AlignLeft, "SRC: MAGNA\nEsc. 1:25 000\nRótulo oficial")
        ly = iy + 23.0
    else:
        # Académico Q1: sin caja ni mancheta comercial
        p.setPen(QColor("#111827"))
        f = QFont()
        f.setPointSizeF(5.6)
        f.setWeight(QFont.Weight.Bold)
        p.setFont(f)
        p.drawText(QRectF(panel_x + 2, iy + 3, panel_w - 4, 12), Qt.AlignmentFlag.AlignLeft, "Mapa 1A")
        ly = iy + 18.0

    # Miniaturas de leyenda en el panel lateral
    swatches = [("#0e2841", "Cuenca"), ("#0284c7", "Cauce"), ("#10b981", "Temático"), ("#dc2626", "Salida")]
    f_leg = QFont()
    f_leg.setPointSizeF(5.0)
    p.setFont(f_leg)
    for idx, (col_hex, lbl_txt) in enumerate(swatches):
        sy = ly + idx * 10.5
        p.setBrush(QBrush(QColor(col_hex)))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRect(QRectF(panel_x + 4, sy + 1, 7.5, 4.5))
        p.setPen(QColor("#334155"))
        p.drawText(QRectF(panel_x + 14, sy - 1, panel_w - 16, 9), Qt.AlignmentFlag.AlignLeft, lbl_txt)

    # Mini barra de escala + flecha de norte
    sb_y = iy + ih - (32.0 if style_key == MAP_STYLE_NORMATIVO else 14.0)
    p.setBrush(QBrush(QColor(spec["primary"])))
    p.setPen(QPen(QColor(spec["primary"]), 0.6))
    p.drawRect(QRectF(panel_x + 4, sb_y, 12, 3))
    p.setBrush(QBrush(QColor("#ffffff")))
    p.drawRect(QRectF(panel_x + 16, sb_y, 12, 3))

    # Mini flecha N
    nx = panel_x + panel_w - 10.0
    ny = sb_y - 3.0
    tri = QPainterPath()
    tri.moveTo(nx, ny)
    tri.lineTo(nx - 3.5, ny + 8.5)
    tri.lineTo(nx, ny + 6.5)
    tri.closeSubpath()
    p.setBrush(QBrush(QColor(spec["primary"])))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPath(tri)

    p.end()
    return pm


class _StyleCard(QFrame):
    """Tarjeta seleccionable con vista previa esquemática de un estilo de mapa."""

    def __init__(self, style_key: str, selected: bool, on_select, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.style_key = style_key
        self._on_select = on_select
        spec = MAP_STYLE_SPECS[style_key]

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("mapStyleCard")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)

        header = QHBoxLayout()
        self.radio = QRadioButton(spec["short_name"], self)
        self.radio.setChecked(selected)
        f_title = self.radio.font()
        f_title.setWeight(QFont.Weight.Bold)
        self.radio.setFont(f_title)
        self.radio.toggled.connect(self._handle_toggled)
        header.addWidget(self.radio, 1)

        badge = QLabel(spec["badge"], self)
        badge.setStyleSheet(
            "QLabel { background: #e0f2fe; color: #0e2841; border-radius: 4px; "
            "padding: 2px 6px; font-size: 10px; font-weight: 600; }"
        )
        header.addWidget(badge)
        layout.addLayout(header)

        preview_lbl = QLabel(self)
        preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_lbl.setPixmap(_render_style_preview_pixmap(style_key))
        layout.addWidget(preview_lbl)

        desc_lbl = QLabel(spec["description"], self)
        desc_lbl.setWordWrap(True)
        desc_lbl.setStyleSheet("QLabel { color: #475569; font-size: 11px; }")
        layout.addWidget(desc_lbl)

        self.set_selected_visual(selected)

    def _handle_toggled(self, checked: bool) -> None:
        if checked and self._on_select:
            self._on_select(self.style_key)

    def mousePressEvent(self, event) -> None:
        self.radio.setChecked(True)
        super().mousePressEvent(event)

    def set_selected_visual(self, selected: bool) -> None:
        if selected:
            self.setStyleSheet(
                "QFrame#mapStyleCard { background: #f0f9ff; border: 2px solid #156082; border-radius: 8px; }"
            )
        else:
            self.setStyleSheet(
                "QFrame#mapStyleCard { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 8px; }"
            )


class MapStyleDialog(QDialog):
    """Diálogo visual para configurar estilo de mapas y salida 400 DPI en reportes."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Estilo de Mapas y Resolución en Informes — HydroTorrens")
        apply_hydro_theme(self)
        fit_dialog_to_screen(self, 860, 560, min_w=640, min_h=420, allow_minmax=True)

        prefs = get_saved_map_prefs()
        self._selected_style: str = prefs["style"]
        self._cards: dict[str, _StyleCard] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(10)

        body_w = QWidget(self)
        root = QVBoxLayout(body_w)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(12)

        intro = QLabel(
            "<b>Selecciona el estilo cartográfico para las láminas embebidas en los informes HTML</b><br>"
            "<span style='color:#475569;'>Motor nativo PyQGIS 4 (QgsPrintLayout): funciona en cualquier equipo "
            "sin dependencias externas ni modificar el lienzo activo del proyecto.</span>",
            self,
        )
        intro.setWordWrap(True)
        root.addWidget(intro)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(10)
        for key in MAP_STYLE_ORDER:
            card = _StyleCard(
                style_key=key,
                selected=(key == self._selected_style),
                on_select=self._on_card_selected,
                parent=self,
            )
            self._cards[key] = card
            cards_row.addWidget(card, 1)
        root.addLayout(cards_row)

        opts_box = QFrame(self)
        opts_box.setStyleSheet(
            "QFrame { background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 6px; }"
        )
        opts_lay = QVBoxLayout(opts_box)
        opts_lay.setContentsMargins(12, 10, 12, 10)
        opts_lay.setSpacing(6)

        self.chk_include_maps = QCheckBox(
            "Incluir mapas cartográficos (280–300 DPI) embebidos en el informe HTML autocontenido",
            self,
        )
        self.chk_include_maps.setChecked(bool(prefs.get("include_maps", True)))
        opts_lay.addWidget(self.chk_include_maps)

        self.chk_export_400dpi = QCheckBox(
            "Exportar además láminas independientes a 400 DPI (PNG + PDF vectorial) en subcarpeta mapas/ "
            "(recomendado para Word, tesis y anexos)",
            self,
        )
        self.chk_export_400dpi.setChecked(bool(prefs.get("export_400dpi", True)))
        opts_lay.addWidget(self.chk_export_400dpi)

        self.chk_include_maps.toggled.connect(self._sync_enabled)
        self._sync_enabled(self.chk_include_maps.isChecked())
        root.addWidget(opts_box)
        root.addStretch(1)

        outer.addWidget(wrap_in_scroll_area(body_w, self), 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        if is_english():
            translate_widget_tree(self, "en")

    def _on_card_selected(self, style_key: str) -> None:
        self._selected_style = style_key
        for k, card in self._cards.items():
            if k != style_key and card.radio.isChecked():
                card.radio.blockSignals(True)
                card.radio.setChecked(False)
                card.radio.blockSignals(False)
            card.set_selected_visual(k == style_key)

    def _sync_enabled(self, include_maps: bool) -> None:
        for card in self._cards.values():
            card.setEnabled(include_maps)
        self.chk_export_400dpi.setEnabled(include_maps)

    def _on_accept(self) -> None:
        save_map_prefs(
            style=self._selected_style,
            export_400dpi=self.chk_export_400dpi.isChecked(),
            include_maps=self.chk_include_maps.isChecked(),
        )
        self.accept()

    def selected_prefs(self) -> dict:
        return {
            "style": self._selected_style,
            "include_maps": self.chk_include_maps.isChecked(),
            "export_400dpi": self.chk_export_400dpi.isChecked(),
        }
