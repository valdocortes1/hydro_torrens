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

import os

from qgis.PyQt.QtCore import QSize, Qt, pyqtSignal
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core.i18n import (
    get_language,
    lang_button_label,
    set_language,
    set_localized_text,
    tr_text,
)
from .map_style_dialog import MapStyleDialog, format_map_style_button_label


class BasinBar(QWidget):
    basin_selected = pyqtSignal(str)
    new_basin_requested = pyqtSignal()
    open_study_requested = pyqtSignal()
    step_jump_requested = pyqtSignal(int)
    export_reports_requested = pyqtSignal()
    map_style_changed = pyqtSignal(dict)
    language_changed = pyqtSignal(str)
    tutorial_requested = pyqtSignal()

    _STEP_LABELS_ES: tuple[str, ...] = (
        "1. Red",
        "2. Cuenca",
        "3. Cobertura",
        "4. Morfometría",
        "5. Hidrología",
        "6. Caudales",
        "7. Calibración",
    )
    _STEP_LABELS_EN: tuple[str, ...] = (
        "1. Network",
        "2. Basin",
        "3. Cover",
        "4. Morphometry",
        "5. Hydrology",
        "6. Floods",
        "7. Calibration",
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(0, 0, 0, 2)
        root_lay.setSpacing(3)

        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)

        self.lbl_study = QLabel(self)
        self.lbl_study.setStyleSheet("color: #334155; font-size: 9.5pt;")
        self.lbl_study.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_study.setMinimumWidth(60)
        layout.addWidget(self.lbl_study, stretch=1)

        self.btn_open_study = QPushButton("Abrir estudio…", self)
        self.btn_open_study.setToolTip(
            "Seleccionar una carpeta con un estudio previo de HydroTorrens (estudio.json) "
            "para retomar exactamente en el paso donde quedó."
        )
        self.btn_open_study.clicked.connect(self.open_study_requested.emit)
        layout.addWidget(self.btn_open_study)

        self.btn_language = QPushButton(lang_button_label(), self)
        self.btn_language.setProperty("_ht_skip_i18n", True)
        self.btn_language.setToolTip(
            "Cambiar el idioma de la interfaz y de los informes HTML entre Español (ES) e Inglés (EN). / "
            "Switch UI and HTML reports language between Spanish (ES) and English (EN)."
        )
        self.btn_language.clicked.connect(self._on_toggle_language)
        layout.addWidget(self.btn_language)

        self.btn_tutorial = QPushButton("? Tutorial", self)
        self.btn_tutorial.setToolTip(
            "Abrir el manual interactivo paso a paso de HydroTorrens en el navegador (en el idioma y paso activos)."
        )
        self.btn_tutorial.clicked.connect(self.tutorial_requested.emit)
        layout.addWidget(self.btn_tutorial)

        self.btn_map_style = QPushButton(format_map_style_button_label(), self)
        self.btn_map_style.setToolTip(
            "Configurar el estilo cartográfico (Consultoría Moderna / Académico Q1 / "
            "Normativo IGAC-ANLA) y la exportación adicional de láminas a 400 DPI (PNG + PDF)."
        )
        self.btn_map_style.clicked.connect(self._on_open_map_style)
        layout.addWidget(self.btn_map_style)

        layout.addWidget(QLabel("Cuenca:", self))
        self.cbo_basin = QComboBox(self)
        self.cbo_basin.setProperty("_ht_skip_i18n", True)
        self.cbo_basin.setMinimumWidth(135)
        self.cbo_basin.setMaximumWidth(240)
        layout.addWidget(self.cbo_basin)

        self.btn_new = QPushButton("＋ Nueva", self)
        self.btn_new.setToolTip("Crear y delimitar una nueva cuenca dentro del estudio activo.")
        layout.addWidget(self.btn_new)
        root_lay.addLayout(layout)

        # Fila compacta de progreso de los 6 pasos + Paso 7 opcional + CTA protagónico de Informes HTML
        step_row = QHBoxLayout()
        step_row.setContentsMargins(0, 0, 0, 0)
        step_row.setSpacing(4)
        self._step_buttons: list[QPushButton] = []
        self._last_progress: dict | None = None
        for idx in range(7):
            btn = QPushButton(self._STEP_LABELS_ES[idx], self)
            btn.setProperty("_ht_skip_i18n", True)
            btn.setFixedHeight(21)
            if idx == 6:
                btn.setToolTip("Paso opcional: calibrar y validar los caudales del Paso 6 frente a una estación hidrométrica observada.")
            btn.clicked.connect(lambda _chk=False, tab_i=idx: self.step_jump_requested.emit(tab_i))
            step_row.addWidget(btn)
            self._step_buttons.append(btn)
        self.lbl_progress_note = QLabel(self)
        self.lbl_progress_note.setStyleSheet("color: #0f5c7a; font-size: 10px; font-weight: 500; padding-left: 6px;")
        self.lbl_progress_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        step_row.addWidget(self.lbl_progress_note, stretch=1)

        self.btn_export_reports = QPushButton("Generar Informes HTML…", self)
        self.btn_export_reports.setProperty("_ht_skip_i18n", True)
        self.btn_export_reports.setMinimumHeight(28)
        self.btn_export_reports.setEnabled(False)
        svg_rep = os.path.join(os.path.dirname(__file__), "report_doc.svg")
        if os.path.isfile(svg_rep):
            self.btn_export_reports.setIcon(QIcon(svg_rep))
            self.btn_export_reports.setIconSize(QSize(15, 15))
        self.btn_export_reports.setToolTip(
            "Entregable documental principal: selecciona y genera en bloque los informes HTML5 autocontenidos "
            "(Pasos 3–7) junto con sus láminas cartográficas QgsPrintLayout a 400 DPI (PNG + PDF)."
        )
        self.btn_export_reports.setStyleSheet(
            "QPushButton { background-color: #15803d; color: #ffffff; border: 1.5px solid #166534; "
            "border-radius: 6px; padding: 3px 14px; font-size: 9.2pt; font-weight: 700; }"
            "QPushButton:hover:enabled { background-color: #166534; border-color: #14532d; }"
            "QPushButton:pressed:enabled { background-color: #14532d; }"
            "QPushButton:disabled { background-color: #e2e8f0; color: #94a3b8; border: 1px solid #cbd5e1; font-weight: 600; }"
        )
        self.btn_export_reports.clicked.connect(self.export_reports_requested.emit)
        step_row.addWidget(self.btn_export_reports)
        root_lay.addLayout(step_row)

        self._updating = False
        self.cbo_basin.currentIndexChanged.connect(self._on_index_changed)
        self.btn_new.clicked.connect(self.new_basin_requested.emit)

        self.set_study_text(None)
        self.set_basins([], None)
        self.set_progress(None)

    def _on_toggle_language(self):
        new_lang = "en" if get_language() == "es" else "es"
        set_language(new_lang)
        self.sync_language_button(new_lang)
        self.language_changed.emit(new_lang)

    def sync_language_button(self, lang=None):
        self.btn_language.setText(lang_button_label(lang))
        if self.cbo_basin.count() == 1 and not self.cbo_basin.itemData(0):
            self.cbo_basin.setItemText(0, tr_text("(sin cuencas todavía)", lang))
        self.btn_map_style.setText(format_map_style_button_label())
        self.set_progress(self._last_progress, lang=lang)

    def set_progress(self, progress: dict | None, lang: str | None = None):
        """Actualiza las 6 píldoras visuales de avance (completado / siguiente / pendiente)."""
        self._last_progress = progress
        cur_lang = lang or get_language()
        labels = self._STEP_LABELS_EN if cur_lang == "en" else self._STEP_LABELS_ES
        steps = (progress or {}).get("steps") or {}
        raw_stale = (progress or {}).get("stale_steps") or {}
        stale_steps = {int(k): v for k, v in raw_stale.items() if str(k).isdigit()}
        next_step = int((progress or {}).get("next_step") or 1)
        step5_partial = bool((progress or {}).get("step5_partial", False))

        css_done = (
            "QPushButton { background-color: #dcfce7; color: #166534; "
            "border: 1px solid #86efac; border-radius: 9px; padding: 1px 8px; "
            "font-size: 9.5px; font-weight: 600; }"
            "QPushButton:hover { background-color: #bbf7d0; }"
        )
        css_stale = (
            "QPushButton { background-color: #fef3c7; color: #92400e; "
            "border: 1.5px solid #d97706; border-radius: 9px; padding: 1px 8px; "
            "font-size: 9.5px; font-weight: 700; }"
            "QPushButton:hover { background-color: #fde68a; }"
        )
        css_next = (
            "QPushButton { background-color: #dbeafe; color: #1d4ed8; "
            "border: 1px solid #93c5fd; border-radius: 9px; padding: 1px 8px; "
            "font-size: 9.5px; font-weight: 600; }"
            "QPushButton:hover { background-color: #bfdbfe; }"
        )
        css_pend = (
            "QPushButton { background-color: #f1f5f9; color: #64748b; "
            "border: 1px solid #cbd5e1; border-radius: 9px; padding: 1px 8px; "
            "font-size: 9.5px; }"
            "QPushButton:hover { background-color: #e2e8f0; color: #0f172a; }"
        )

        css_opt = (
            "QPushButton { background-color: #f8fafc; color: #64748b; "
            "border: 1px dashed #94a3b8; border-radius: 9px; padding: 1px 8px; "
            "font-size: 9.5px; }"
            "QPushButton:hover { background-color: #e0f2fe; color: #0c4a6e; border-color: #0284c7; }"
        )

        for idx, btn in enumerate(self._step_buttons):
            step_num = idx + 1
            is_done = bool(steps.get(step_num, False))
            stale_info = stale_steps.get(step_num) if is_done else None
            if stale_info is not None:
                by_s = stale_info.get("by_step", "")
                btn.setText(f"⚠ {labels[idx]}")
                btn.setStyleSheet(css_stale)
                if cur_lang == "en":
                    btn.setToolTip(
                        f"Outdated after re-running Step {by_s}. Click to jump and recalculate before exporting reports."
                    )
                else:
                    btn.setToolTip(
                        f"Desactualizado tras modificar el Paso {by_s}. Haz clic para recalcular antes de exportar informes."
                    )
            elif is_done:
                btn.setText(f"✓ {labels[idx]}")
                btn.setStyleSheet(css_done)
                btn.setToolTip(
                    f"Step {step_num} completed — click to inspect."
                    if cur_lang == "en"
                    else f"Paso {step_num} completado — clic para consultar."
                )
            elif step_num == 7:
                btn.setText(f"{labels[idx]} (opc.)" if cur_lang != "en" else f"{labels[idx]} (opt.)")
                btn.setStyleSheet(css_opt)
                btn.setToolTip(
                    "Optional step: calibrate and validate Step 6 floods against observed discharge data."
                    if cur_lang == "en"
                    else "Paso opcional: calibrar y validar los caudales del Paso 6 frente a una estación hidrométrica observada."
                )
            elif progress and (step_num == next_step or (step_num == 5 and step5_partial)):
                btn.setText(f"● {labels[idx]}")
                btn.setStyleSheet(css_next)
                btn.setToolTip("")
            else:
                btn.setText(labels[idx])
                btn.setStyleSheet(css_pend)
                btn.setToolTip("")

        # Habilitar botón protagónico de informes HTML según pasos 3–6 realmente disponibles
        n_rep = sum(1 for k in (3, 4, 6) if bool(steps.get(k, False))) + (
            1 if (bool(steps.get(5, False)) or step5_partial) else 0
        )
        self.btn_export_reports.setEnabled(n_rep > 0)
        if cur_lang == "en":
            self.btn_export_reports.setText(
                f"Generate HTML Reports ({n_rep} ready)" if n_rep > 0 else "Generate HTML Reports…"
            )
        else:
            self.btn_export_reports.setText(
                f"Generar Informes HTML ({n_rep} {'listo' if n_rep == 1 else 'listos'})"
                if n_rep > 0
                else "Generar Informes HTML…"
            )

        if not progress or not progress.get("completed_steps"):
            self.lbl_progress_note.setText("")
        elif stale_steps:
            st_nums = ", ".join(str(k) for k in sorted(stale_steps))
            self.lbl_progress_note.setStyleSheet("color: #b45309; font-size: 10px; font-weight: 700; padding-left: 6px;")
            if cur_lang == "en":
                self.lbl_progress_note.setText(f"⚠ Re-run Step {st_nums} before exporting HTML reports")
            else:
                self.lbl_progress_note.setText(f"⚠ Recalcula Paso {st_nums} antes de generar informes HTML")
        elif n_rep > 0:
            self.lbl_progress_note.setStyleSheet("color: #0f5c7a; font-size: 10px; font-weight: 500; padding-left: 6px;")
            if cur_lang == "en":
                self.lbl_progress_note.setText(f"✓ {n_rep} report(s) ready — export HTML + 400 DPI maps →")
            else:
                self.lbl_progress_note.setText(f"✓ {n_rep} informe(s) listo(s) — exporta tus entregables HTML + 400 DPI →")
        else:
            self.lbl_progress_note.setStyleSheet("color: #0f5c7a; font-size: 10px; font-weight: 500; padding-left: 6px;")
            note = tr_text(str(progress.get("summary_label") or ""), cur_lang)
            self.lbl_progress_note.setText(note)

    def _on_open_map_style(self):
        dlg = MapStyleDialog(self)
        if dlg.exec():
            prefs = dlg.selected_prefs()
            self.btn_map_style.setProperty("_ht_src_text", None)
            self.btn_map_style.setText(format_map_style_button_label(prefs))
            self.map_style_changed.emit(prefs)

    def set_study_text(self, text, tooltip=""):
        if text:
            set_localized_text(self.lbl_study, text)
            self.lbl_study.setToolTip(tooltip)
        else:
            set_localized_text(
                self.lbl_study,
                "Estudio: ninguno — ejecuta la Red Hídrica, o elige en «Carpeta de Salida» "
                "una carpeta con un estudio previo.",
            )
            self.lbl_study.setToolTip("")

    def set_basins(self, items, active_slug):
        """items: lista de (slug, nombre)."""
        self._updating = True
        try:
            self.cbo_basin.clear()
            if not items:
                self.cbo_basin.addItem(tr_text("(sin cuencas todavía)"), "")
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