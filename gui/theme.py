# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Sistema de Tokens Visuales QSS + QPalette (Modo Operate): HydroTorrens Qt6
 Archivo: gui/theme.py

 Centraliza la identidad visual técnica de HydroTorrens sobre PyQt6 / QGIS 4.2+:
   - Aplica una QPalette clara explícita (WindowText/Text/ButtonText = #0F172A,
     Base/Window = #FFFFFF / #F8FAFC) JUNTO con QSS en todos los controles
     hijos (QLabel, QCheckBox, QRadioButton, QGroupBox, QTableWidget::item,
     QComboBox QAbstractItemView, QTextBrowser, QSpinBox, QToolButton) para
     garantizar contraste WCAG AAA (> 14:1) incluso cuando Windows 11 o QGIS 4
     operan con tema oscuro global.
   - Tipografía sobria en una sola familia sans del sistema ('Segoe UI').
   - Estados interactivos completos (default, hover, focus, pressed, disabled).
-------------------------------------------------------------------------------
"""

from __future__ import annotations


HYDRO_TOKENS: dict[str, str] = {
    "bg_canvas": "#f8fafc",
    "bg_surface": "#ffffff",
    "bg_subtle": "#eef2f6",
    "bg_header": "#0e2841",
    "text_primary": "#0f172a",
    "text_secondary": "#334155",
    "text_muted": "#64748b",
    "accent_primary": "#156082",
    "accent_hydraulic": "#0091d5",
    "action_primary": "#196b24",
    "action_primary_hover": "#14532d",
    "action_primary_disabled": "#94b89a",
    "border_subtle": "#cbd5e1",
    "border_strong": "#64748b",
    "border_focus": "#0091d5",
    "table_alt": "#f1f5f9",
    "table_selected": "#dbeafe",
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
    """Construye la hoja de estilos QSS unificada con contraste garantizado en Modo Oscuro/Claro."""
    t = HYDRO_TOKENS
    return f"""
QDialog {{
    background-color: {t['bg_canvas']};
    color: {t['text_primary']};
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 9.5pt;
}}

QDialog QWidget {{
    color: {t['text_primary']};
}}

QDialog QLabel {{
    color: {t['text_primary']};
    background-color: transparent;
}}

QDialog QCheckBox, QDialog QRadioButton {{
    color: {t['text_primary']};
    background-color: transparent;
    spacing: 6px;
}}

QDialog QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border: 1.5px solid {t['border_strong']};
    border-radius: 3px;
    background-color: {t['bg_surface']};
}}

QDialog QCheckBox::indicator:hover {{
    border-color: {t['accent_primary']};
}}

QDialog QCheckBox::indicator:checked {{
    background-color: {t['accent_primary']};
    border-color: {t['accent_primary']};
}}

QDialog QCheckBox::indicator:disabled {{
    background-color: {t['bg_subtle']};
    border-color: {t['border_subtle']};
}}

QTabWidget::pane {{
    border: 1px solid {t['border_subtle']};
    border-radius: 5px;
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
    padding: 7px 14px;
    margin-right: 2px;
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
    font-weight: 500;
}}

QTabBar::tab:hover:!selected {{
    background-color: #e2e8f0;
    color: {t['text_primary']};
}}

QTabBar::tab:selected {{
    background-color: {t['bg_surface']};
    color: {t['accent_primary']};
    font-weight: 700;
    border-bottom: 2px solid {t['accent_hydraulic']};
}}

QTabBar::tab:disabled {{
    color: #94a3b8;
}}

QGroupBox {{
    font-weight: 600;
    color: {t['text_primary']};
    background-color: {t['bg_surface']};
    border: 1px solid {t['border_subtle']};
    border-radius: 5px;
    margin-top: 10px;
    padding: 12px 10px 8px 10px;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 5px;
    background-color: {t['bg_surface']};
    color: {t['accent_primary']};
}}

QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QAbstractSpinBox {{
    background-color: {t['bg_surface']};
    color: {t['text_primary']};
    border: 1px solid {t['border_subtle']};
    border-radius: 4px;
    padding: 4px 8px;
    min-height: 22px;
}}

QComboBox QAbstractItemView, QListView, QTreeView {{
    background-color: {t['bg_surface']};
    color: {t['text_primary']};
    border: 1px solid {t['border_subtle']};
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

QTextBrowser, QScrollArea {{
    background-color: {t['bg_surface']};
    color: {t['text_primary']};
    border: 1px solid {t['border_subtle']};
    border-radius: 4px;
    padding: 6px;
}}

QPushButton, QToolButton {{
    background-color: {t['bg_surface']};
    color: {t['text_primary']};
    border: 1px solid {t['border_subtle']};
    border-radius: 4px;
    padding: 6px 13px;
    font-weight: 500;
}}

QPushButton:hover:enabled, QToolButton:hover:enabled {{
    background-color: {t['bg_subtle']};
    border-color: {t['accent_primary']};
    color: {t['text_primary']};
}}

QPushButton:focus, QToolButton:focus {{
    border: 1.5px solid {t['border_focus']};
}}

QPushButton:disabled, QToolButton:disabled {{
    background-color: {t['bg_subtle']};
    color: #94a3b8;
    border-color: #e2e8f0;
}}

QPushButton#btnRun {{
    background-color: {t['action_primary']};
    color: #ffffff;
    border: 1px solid {t['action_primary']};
    font-weight: 700;
    padding: 7px 18px;
    border-radius: 4px;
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
    border-radius: 4px;
    gridline-color: #e2e8f0;
    selection-background-color: {t['table_selected']};
    selection-color: {t['text_primary']};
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
    color: {t['text_primary']};
    font-weight: 600;
    padding: 5px 8px;
    border: none;
    border-right: 1px solid {t['border_subtle']};
    border-bottom: 1px solid {t['border_subtle']};
}}

QMenu {{
    background-color: {t['bg_surface']};
    color: {t['text_primary']};
    border: 1px solid {t['border_subtle']};
}}

QMenu::item:selected {{
    background-color: {t['table_selected']};
    color: {t['text_primary']};
}}

QProgressBar {{
    border: 1px solid {t['border_subtle']};
    border-radius: 4px;
    background-color: {t['bg_subtle']};
    text-align: center;
    height: 18px;
    font-weight: 600;
    color: {t['text_primary']};
}}

QProgressBar::chunk {{
    background-color: {t['accent_hydraulic']};
    border-radius: 3px;
}}

QToolTip {{
    background-color: {t['bg_header']};
    color: #ffffff;
    border: 1px solid {t['accent_hydraulic']};
    padding: 4px 8px;
}}
"""


def apply_hydro_theme(dialog) -> None:
    """Aplica la paleta clara Qt6 y la hoja QSS unificada a un diálogo HydroTorrens."""
    dialog.setPalette(build_light_palette())
    dialog.setStyleSheet(build_dialog_stylesheet())
