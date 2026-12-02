# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Barra de Estudio / Cuenca
 Archivo: gui/basin_bar.py

 Widget que el controlador inserta en la parte superior del diálogo (no
 requiere modificar main_dialog.py). Muestra el estudio activo y permite
 elegir la cuenca sobre la que trabajan las pestañas 2, 3 y 4, o crear una
 nueva.
-------------------------------------------------------------------------------
"""

from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QWidget

from .map_style_dialog import MapStyleDialog, format_map_style_button_label


class BasinBar(QWidget):
    basin_selected = pyqtSignal(str)
    new_basin_requested = pyqtSignal()
    map_style_changed = pyqtSignal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.lbl_study = QLabel(self)
        self.lbl_study.setStyleSheet("color: #334155; font-size: 10px;")
        layout.addWidget(self.lbl_study, stretch=1)

        self.btn_map_style = QPushButton(format_map_style_button_label(), self)
        self.btn_map_style.setToolTip(
            "Configurar el estilo cartográfico (Consultoría Moderna / Académico Q1 / "
            "Normativo IGAC-ANLA) y la exportación adicional de láminas a 400 DPI (PNG + PDF)."
        )
        self.btn_map_style.clicked.connect(self._on_open_map_style)
        layout.addWidget(self.btn_map_style)

        layout.addWidget(QLabel("Cuenca:", self))
        self.cbo_basin = QComboBox(self)
        self.cbo_basin.setMinimumWidth(200)
        layout.addWidget(self.cbo_basin)

        self.btn_new = QPushButton("＋ Nueva cuenca", self)
        layout.addWidget(self.btn_new)

        self._updating = False
        self.cbo_basin.currentIndexChanged.connect(self._on_index_changed)
        self.btn_new.clicked.connect(self.new_basin_requested.emit)

        self.set_study_text(None)
        self.set_basins([], None)

    def _on_open_map_style(self):
        dlg = MapStyleDialog(self)
        if dlg.exec():
            prefs = dlg.selected_prefs()
            self.btn_map_style.setText(format_map_style_button_label(prefs))
            self.map_style_changed.emit(prefs)

    def set_study_text(self, text, tooltip=""):
        if text:
            self.lbl_study.setText(text)
            self.lbl_study.setToolTip(tooltip)
        else:
            self.lbl_study.setText(
                "Estudio: ninguno — ejecuta la Red Hídrica, o elige en «Carpeta de Salida» "
                "una carpeta con un estudio previo."
            )
            self.lbl_study.setToolTip("")

    def set_basins(self, items, active_slug):
        """items: lista de (slug, nombre)."""
        self._updating = True
        try:
            self.cbo_basin.clear()
            if not items:
                self.cbo_basin.addItem("(sin cuencas todavía)", "")
                self.cbo_basin.setEnabled(False)
            else:
                for slug, name in items:
                    self.cbo_basin.addItem(name, slug)
                idx = self.cbo_basin.findData(active_slug) if active_slug else 0
                self.cbo_basin.setCurrentIndex(max(idx, 0))
                self.cbo_basin.setEnabled(True)
        finally:
            self._updating = False

    def _on_index_changed(self, _index):
        if self._updating:
            return
        slug = self.cbo_basin.currentData()
        if slug:
            self.basin_selected.emit(str(slug))