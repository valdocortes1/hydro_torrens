# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Sistema de Tokens Visuales QSS + QPalette (Modo Operate): HydroTorrens Qt6
 Archivo: gui/theme.py

 Centraliza la identidad visual técnica moderna de HydroTorrens sobre PyQt6 /
 QGIS 4.2+:
   - Paleta clara explícita (WCAG AAA > 14:1) protegida contra el tema oscuro
     global de Windows 11 o QGIS 4.
   - Tipografía moderna del sistema ('Segoe UI Variable Text' en Windows 11,
     fallback a 'Segoe UI' / 'Inter' / Arial), jerarquía nítida y radios suaves.
   - Barras de desplazamiento delgadas (8 px), divisores QSplitter arrastrables
     con resaltado al pasar el cursor, y helpers de ajuste automático a la
     pantalla disponible (`fit_dialog_to_screen`, `wrap_in_scroll_area`) para
     portátiles y monitores de alta densidad.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import logging
import os

_LOGGER = logging.getLogger(__name__)


HYDRO_TOKENS: dict[str, str] = {
    "bg_canvas": "#f4f7fa",
    "bg_surface": "#ffffff",
    "bg_subtle": "#edf2f7",
    "bg_header": "#0b2540",
    "text_primary": "#0f172a",
    "text_secondary": "#334155",
    "text_muted": "#64748b",
    "accent_primary": "#0f5c7a",
    "accent_primary_hover": "#0c4a63",
    "accent_hydraulic": "#0284c7",
    "action_primary": "#15803d",
    "action_primary_hover": "#166534",
    "action_primary_disabled": "#94b89a",
    "border_subtle": "#dbe3ec",
    "border_control": "#cbd5e1",
    "border_strong": "#64748b",
    "border_focus": "#0284c7",
    "table_alt": "#f8fafc",
    "table_selected": "#e0f2fe",
    "console_bg": "#0f172a",
    "console_fg": "#e2e8f0",
}


def build_light_palette():
    """Construye una QPalette clara Qt6 que bloquea la herencia de texto blanco del tema oscuro."""
    from qgis.PyQt.QtGui import QColor, QPalette

    t = HYDRO_TOKENS
    pal = QPalette()

    ink = QColor(t["text_primary"])
    ink_disabled = QColor(t["text_muted"])
    canvas = QColor(t["bg_canvas"])
    surface = QColor(t["bg_surface"])
    subtle = QColor(t["bg_subtle"])
    alt = QColor(t["table_alt"])
    sel_bg = QColor(t["table_selected"])
    accent = QColor(t["accent_primary"])
    tip_bg = QColor(t["bg_header"])
    white = QColor("#ffffff")

    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
        pal.setColor(group, QPalette.ColorRole.Window, canvas)
        pal.setColor(group, QPalette.ColorRole.WindowText, ink)
        pal.setColor(group, QPalette.ColorRole.Base, surface)
        pal.setColor(group, QPalette.ColorRole.AlternateBase, alt)
        pal.setColor(group, QPalette.ColorRole.Text, ink)
        pal.setColor(group, QPalette.ColorRole.BrightText, ink)
        pal.setColor(group, QPalette.ColorRole.Button, surface)
        pal.setColor(group, QPalette.ColorRole.ButtonText, ink)
        pal.setColor(group, QPalette.ColorRole.Highlight, sel_bg)
        pal.setColor(group, QPalette.ColorRole.HighlightedText, ink)
        pal.setColor(group, QPalette.ColorRole.Link, accent)
        pal.setColor(group, QPalette.ColorRole.ToolTipBase, tip_bg)
        pal.setColor(group, QPalette.ColorRole.ToolTipText, white)
        if hasattr(QPalette.ColorRole, "PlaceholderText"):
            pal.setColor(group, QPalette.ColorRole.PlaceholderText, ink_disabled)

    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Window, canvas)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, ink_disabled)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Base, subtle)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, ink_disabled)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Button, subtle)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, ink_disabled)
    return pal


def build_dialog_stylesheet() -> str:
    """Construye la hoja de estilos QSS moderna unificada con contraste WCAG AAA."""
    t = HYDRO_TOKENS
    check_svg = os.path.join(os.path.dirname(__file__), "check_white.svg").replace("\\", "/")
    return f"""
QDialog {{
    background-color: {t['bg_canvas']};
    color: {t['text_primary']};
    font-family: "Segoe UI Variable Text", "Segoe UI", "Inter", Arial, sans-serif;
    font-size: 9.5pt;
}}

QDialog QWidget {{
    color: {t['text_primary']};
    font-family: "Segoe UI Variable Text", "Segoe UI", "Inter", Arial, sans-serif;
}}

QDialog QLabel {{
    color: {t['text_primary']};
    background-color: transparent;
}}

QDialog QCheckBox, QDialog QRadioButton {{
    color: {t['text_primary']};
    background-color: transparent;
    spacing: 7px;
}}

QDialog QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border: 1.5px solid {t['border_strong']};
    border-radius: 4px;
    background-color: {t['bg_surface']};
}}

QDialog QCheckBox::indicator:hover {{
    border-color: {t['accent_hydraulic']};
}}

QDialog QCheckBox::indicator:checked {{
    background-color: {t['accent_primary']};
    border-color: {t['accent_primary']};
    image: url("{check_svg}");
}}

QDialog QCheckBox::indicator:disabled {{
    background-color: {t['bg_subtle']};
    border-color: {t['border_subtle']};
}}

QTabWidget::pane {{
    border: 1px solid {t['border_subtle']};
    border-radius: 7px;
    background-color: {t['bg_surface']};
    top: -1px;
}}

QTabWidget > QStackedWidget > QWidget {{
    background-color: {t['bg_surface']};
    color: {t['text_primary']};
}}

QTabBar::tab {{
    background-color: {t['bg_subtle']};
    color: {t['text_secondary']};
    border: 1px solid {t['border_subtle']};
    border-bottom: none;
    padding: 7px 13px;
    margin-right: 3px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: 500;
    font-size: 9.2pt;
}}

QTabBar::tab:hover:!selected {{
    background-color: #e2eaf3;
    color: {t['text_primary']};
}}

QTabBar::tab:selected {{
    background-color: {t['bg_surface']};
    color: {t['accent_primary']};
    font-weight: 700;
    border-bottom: 2.5px solid {t['accent_hydraulic']};
}}

QTabBar::tab:disabled {{
    color: #94a3b8;
}}

QGroupBox {{
    font-weight: 600;
    font-size: 9.3pt;
    color: {t['text_primary']};
    background-color: {t['bg_surface']};
    border: 1px solid {t['border_subtle']};
    border-radius: 7px;
    margin-top: 11px;
    padding: 12px 10px 9px 10px;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    background-color: {t['bg_surface']};
    color: {t['accent_primary']};
}}

QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QAbstractSpinBox {{
    background-color: {t['bg_surface']};
    color: {t['text_primary']};
    border: 1px solid {t['border_control']};
    border-radius: 5px;
    padding: 4px 8px;
    min-height: 22px;
}}

QComboBox:hover:enabled, QSpinBox:hover:enabled, QDoubleSpinBox:hover:enabled, QLineEdit:hover:enabled {{
    border-color: #94a3b8;
}}

QComboBox QAbstractItemView, QListView, QTreeView {{
    background-color: {t['bg_surface']};
    color: {t['text_primary']};
    border: 1px solid {t['border_control']};
    border-radius: 5px;
    selection-background-color: {t['table_selected']};
    selection-color: {t['text_primary']};
    outline: 0;
}}

QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {{
    border: 1.5px solid {t['border_focus']};
}}

QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled {{
    background-color: {t['bg_subtle']};
    color: {t['text_muted']};
}}

QTextBrowser {{
    background-color: {t['bg_surface']};
    color: {t['text_primary']};
    border: 1px solid {t['border_subtle']};
    border-radius: 6px;
    padding: 8px;
}}

QScrollArea {{
    background-color: transparent;
    color: {t['text_primary']};
    border: 1px solid {t['border_subtle']};
    border-radius: 6px;
}}

QScrollArea > QWidget > QWidget {{
    background-color: transparent;
}}

QScrollArea#tabScroll {{
    background-color: transparent;
    border: none;
    padding: 0px;
}}

QScrollArea#tabScroll > QWidget > QWidget {{
    background-color: transparent;
}}

QSplitter::handle {{
    background-color: {t['bg_subtle']};
    border-radius: 2px;
}}

QSplitter::handle:horizontal {{
    width: 6px;
    margin: 4px 1px;
}}

QSplitter::handle:vertical {{
    height: 6px;
    margin: 1px 4px;
}}

QSplitter::handle:hover {{
    background-color: {t['accent_hydraulic']};
}}

QScrollBar:vertical {{
    background: transparent;
    width: 9px;
    margin: 2px 1px 2px 1px;
}}

QScrollBar::handle:vertical {{
    background: #cbd5e1;
    min-height: 28px;
    border-radius: 4px;
}}

QScrollBar::handle:vertical:hover {{
    background: #94a3b8;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 9px;
    margin: 1px 2px 1px 2px;
}}

QScrollBar::handle:horizontal {{
    background: #cbd5e1;
    min-width: 28px;
    border-radius: 4px;
}}

QScrollBar::handle:horizontal:hover {{
    background: #94a3b8;
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}

QPushButton, QToolButton {{
    background-color: {t['bg_surface']};
    color: {t['text_primary']};
    border: 1px solid {t['border_control']};
    border-radius: 5px;
    padding: 5px 12px;
    font-weight: 500;
}}

QPushButton:hover:enabled, QToolButton:hover:enabled {{
    background-color: {t['bg_subtle']};
    border-color: {t['accent_primary']};
    color: {t['text_primary']};
}}

QPushButton:pressed:enabled, QToolButton:pressed:enabled {{
    background-color: #dce6f0;
}}

QPushButton:focus, QToolButton:focus {{
    border: 1.5px solid {t['border_focus']};
}}

QPushButton:disabled, QToolButton:disabled {{
    background-color: {t['bg_subtle']};
    color: #94a3b8;
    border-color: {t['border_subtle']};
}}

QPushButton#btnRun {{
    background-color: {t['action_primary']};
    color: #ffffff;
    border: 1px solid {t['action_primary']};
    font-weight: 700;
    padding: 7px 18px;
    border-radius: 6px;
}}

QPushButton#btnRun:hover:enabled {{
    background-color: {t['action_primary_hover']};
    border-color: {t['action_primary_hover']};
    color: #ffffff;
}}

QPushButton#btnRun:disabled {{
    background-color: {t['action_primary_disabled']};
    border-color: {t['action_primary_disabled']};
    color: #ffffff;
}}

QPushButton#btnClose {{
    padding: 6px 16px;
}}

QTableWidget, QTableView {{
    background-color: {t['bg_surface']};
    alternate-background-color: {t['table_alt']};
    color: {t['text_primary']};
    border: 1px solid {t['border_subtle']};
    border-radius: 6px;
    gridline-color: #e6ecf2;
    selection-background-color: {t['table_selected']};
    selection-color: {t['text_primary']};
    font-size: 9pt;
}}

QTableWidget::item, QTableView::item {{
    color: {t['text_primary']};
    padding: 3px 6px;
}}

QTableWidget::item:selected, QTableView::item:selected {{
    background-color: {t['table_selected']};
    color: {t['text_primary']};
}}

QHeaderView::section {{
    background-color: {t['bg_subtle']};
    color: {t['bg_header']};
    font-weight: 600;
    font-size: 8.8pt;
    padding: 5px 8px;
    border: none;
    border-right: 1px solid {t['border_subtle']};
    border-bottom: 1px solid {t['border_control']};
}}

QMenu {{
    background-color: {t['bg_surface']};
    color: {t['text_primary']};
    border: 1px solid {t['border_control']};
    border-radius: 6px;
    padding: 4px;
}}

QMenu::item:selected {{
    background-color: {t['table_selected']};
    color: {t['text_primary']};
    border-radius: 4px;
}}

QProgressBar {{
    border: 1px solid {t['border_subtle']};
    border-radius: 6px;
    background-color: {t['bg_subtle']};
    text-align: center;
    height: 18px;
    font-weight: 600;
    font-size: 8.8pt;
    color: {t['text_primary']};
}}

QProgressBar::chunk {{
    background-color: {t['accent_hydraulic']};
    border-radius: 5px;
}}

QToolTip {{
    background-color: {t['bg_header']};
    color: #ffffff;
    border: 1px solid {t['accent_hydraulic']};
    border-radius: 5px;
    padding: 5px 9px;
    font-size: 9pt;
}}
"""


def apply_hydro_theme(dialog) -> None:
    """Aplica la paleta clara Qt6, tipografía moderna y hoja QSS unificada a un diálogo."""
    from qgis.PyQt.QtGui import QFont, QFontDatabase

    dialog.setPalette(build_light_palette())
    families = set(QFontDatabase.families())
    if "Segoe UI Variable Text" in families:
        fam = "Segoe UI Variable Text"
    elif "Segoe UI" in families:
        fam = "Segoe UI"
    elif "Inter" in families:
        fam = "Inter"
    else:
        fam = dialog.font().family()
    f = QFont(fam, 9)
    f.setPointSizeF(9.5)
    dialog.setFont(f)
    dialog.setStyleSheet(build_dialog_stylesheet())


def wrap_in_scroll_area(content_widget, parent=None):
    """Envuelve un widget en un QScrollArea transparente sin bordes dobles para pantallas pequeñas."""
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtWidgets import QFrame, QScrollArea

    scroll = QScrollArea(parent)
    scroll.setObjectName("tabScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setWidget(content_widget)
    return scroll


def fit_dialog_to_screen(
    dialog,
    pref_w: int,
    pref_h: int,
    *,
    min_w: int = 720,
    min_h: int = 480,
    allow_minmax: bool = True,
    settings_key: str | None = None,
) -> None:
    """
    Ajusta un QDialog de forma responsiva al área útil del monitor actual
    (portátiles 1280×720 / 1366×768 o monitores 1080p/4K con escalado DPI),
    activa botones Minimizar/Maximizar + SizeGrip y restaura geometría previa.
    """
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtGui import QGuiApplication

    if allow_minmax:
        flags = (
            dialog.windowFlags()
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        dialog.setWindowFlags(flags)
    if hasattr(dialog, "setSizeGripEnabled"):
        dialog.setSizeGripEnabled(True)

    screen = dialog.screen() if hasattr(dialog, "screen") and dialog.screen() else QGuiApplication.primaryScreen()
    if screen is not None:
        avail = screen.availableGeometry()
        max_w = max(480, int(avail.width() * 0.94))
        max_h = max(360, int(avail.height() * 0.90))
        eff_min_w = min(min_w, max_w)
        eff_min_h = min(min_h, max_h)
        dialog.setMinimumSize(eff_min_w, eff_min_h)

        restored = False
        if settings_key:
            try:
                from qgis.core import QgsSettings

                s = QgsSettings()
                saved_w = s.value(f"HydroTorrens/ui/{settings_key}_w", None)
                saved_h = s.value(f"HydroTorrens/ui/{settings_key}_h", None)
                if saved_w is not None and saved_h is not None:
                    rw = max(eff_min_w, min(int(saved_w), max_w))
                    rh = max(eff_min_h, min(int(saved_h), max_h))
                    dialog.resize(rw, rh)
                    restored = True
            except (TypeError, ValueError, RuntimeError) as exc:
                _LOGGER.debug("No se pudo restaurar tamaño de diálogo %s: %s", settings_key, exc)

        if not restored:
            w = max(eff_min_w, min(int(pref_w), max_w))
            h = max(eff_min_h, min(int(pref_h), max_h))
            dialog.resize(w, h)

        # Centrar dentro del área útil (evita que quede detrás de la barra de tareas)
        fg = dialog.frameGeometry()
        fg.moveCenter(avail.center())
        nx = max(avail.left(), min(fg.left(), avail.right() - dialog.width()))
        ny = max(avail.top(), min(fg.top(), avail.bottom() - dialog.height()))
        dialog.move(nx, ny)
    else:
        dialog.setMinimumSize(min_w, min_h)
        dialog.resize(pref_w, pref_h)


def save_dialog_geometry(dialog, settings_key: str) -> None:
    """Persiste el tamaño actual del diálogo en QgsSettings (si no está maximizado)."""
    if not settings_key:
        return
    try:
        from qgis.core import QgsSettings

        if not dialog.isMaximized():
            s = QgsSettings()
            s.setValue(f"HydroTorrens/ui/{settings_key}_w", int(dialog.width()))
            s.setValue(f"HydroTorrens/ui/{settings_key}_h", int(dialog.height()))
    except (TypeError, ValueError, RuntimeError) as exc:
        _LOGGER.debug("No se pudo guardar tamaño de diálogo %s: %s", settings_key, exc)
