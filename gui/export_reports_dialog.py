# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Diálogo Unificado de Exportación de Informes HTML5 (Qt6)
 Archivo: gui/export_reports_dialog.py

 Permite seleccionar en un solo lugar qué informes HTML generar según el avance
 real de la cuenca activa (Pasos 3, 4, 5 y 6), elegir carpeta de salida y
 configurar el estilo cartográfico y la exportación de láminas a 400 DPI.
 Ideal tanto para estudios completos en Colombia (Pasos 1–6) como para estudios
 internacionales basados en MDE y cobertura (Pasos 1–4).
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import os
from typing import Any

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.i18n import get_language, translate_widget_tree
from ..core.report_maps import (
    MAP_STYLE_ORDER,
    MAP_STYLE_SPECS,
    get_saved_map_prefs,
    save_map_prefs,
)
from .theme import apply_hydro_theme, fit_dialog_to_screen, wrap_in_scroll_area


REPORT_SPECS: tuple[dict[str, Any], ...] = (
    {
        "key": "land_cover",
        "step": 3,
        "filename": "reporte_cobertura_clc.html",
        "title_es": "Paso 3 — Cobertura de la Tierra, CN, C(Tr) y Rugosidad 2D",
        "title_en": "Step 3 — Land Cover, Curve Number (CN), C(Tr) & 2D Roughness",
        "desc_es": "Distribución CLC / Híbrido 10 m, SCS-CN, Suárez C(Tr), Manning n y Mapas 2A–2D.",
        "desc_en": "CLC / Hybrid 10 m distribution, SCS-CN, Suárez C(Tr), Manning n & Maps 2A–2D.",
    },
    {
        "key": "morphometrics",
        "step": 4,
        "filename": "reporte_morfometrico.html",
        "title_es": "Paso 4 — Análisis Morfométrico, Curva S–A y Tiempos de Concentración",
        "title_en": "Step 4 — Morphometric Analysis, S–A Curve & Time of Concentration",
        "desc_es": "55 parámetros, hipsometría, perfil de cauce, función de ancho, Tc y Mapas 1A–1B.",
        "desc_en": "55 parameters, hypsometry, channel profile, width function, Tc & Maps 1A–1B.",
    },
    {
        "key": "hydrology",
        "step": 5,
        "filename": "reporte_hidrologico_ideam.html",
        "title_es": "Paso 5 — Hidrología, QA/QC, Frecuencias P24h e IDF",
        "title_en": "Step 5 — Hydrology, QA/QC, Extreme Rainfall Frequency & IDF Curves",
        "desc_es": "Estaciones, Thiessen post-QC, 11 distribuciones, isoyetas, IDF dual y Mapas 3A–3B.",
        "desc_en": "Stations, post-QC Thiessen, 11 distributions, isohyets, dual IDF & Maps 3A–3B.",
    },
    {
        "key": "rational",
        "step": 6,
        "filename": "reporte_caudales_diseno.html",
        "title_es": "Paso 6 — Caudales de Diseño, Hidrogramas Unitarios y Semi-distribuido",
        "title_en": "Step 6 — Design Floods, Unit Hydrographs & Semi-Distributed Model",
        "desc_es": "Racional, HU (SCS/Snyder/Clark), diagnóstico subdivisión, subcuencas y Mapas 4A–4B.",
        "desc_en": "Rational, UHs (SCS/Snyder/Clark), subdivision diagnostic, subbasins & Maps 4A–4B.",
    },
)


class ExportReportsDialog(QDialog):
    """Selector centralizado de informes HTML5 autocontenidos según el avance de la cuenca."""

    def __init__(
        self,
        *,
        basin_name: str,
        availability: dict[str, bool],
        default_output_dir: str,
        parent=None,
    ):
        super().__init__(parent)
        self._lang = get_language()
        self._availability = dict(availability or {})
        self._checkboxes: dict[str, QCheckBox] = {}
        self._prefs = get_saved_map_prefs()

        is_en = self._lang == "en"
        self.setWindowTitle(
            f"Export HTML Reports — {basin_name}" if is_en else f"Exportar Informes HTML — {basin_name}"
        )
        apply_hydro_theme(self)
        fit_dialog_to_screen(self, 700, 590, min_w=540, min_h=420, allow_minmax=True)

        outer_lay = QVBoxLayout(self)
        outer_lay.setContentsMargins(12, 10, 12, 12)
        outer_lay.setSpacing(10)
        body_w = QWidget(self)
        outer_lay.addWidget(wrap_in_scroll_area(body_w, self), 1)
        lay = QVBoxLayout(body_w)
        lay.setContentsMargins(2, 2, 4, 2)
        lay.setSpacing(9)

        # Encabezado descriptivo + aviso si existen pasos desactualizados
        raw_stale = self._availability.get("stale_steps") or {}
        stale_map = {int(k): v for k, v in raw_stale.items() if str(k).isdigit()}
        n_avail = sum(1 for spec in REPORT_SPECS if self._availability.get(spec["key"]))
        hdr_lbl = QLabel(
            (
                f"<b>Watershed:</b> {basin_name} &nbsp;·&nbsp; "
                f"<b>{n_avail} of 4</b> reports ready according to completed steps."
            )
            if is_en
            else (
                f"<b>Cuenca activa:</b> {basin_name} &nbsp;·&nbsp; "
                f"<b>{n_avail} de 4</b> informes listos según los pasos completados."
            ),
            self,
        )
        hdr_lbl.setWordWrap(True)
        hdr_lbl.setStyleSheet(
            "background-color: #f1f5f9; color: #0e2841; padding: 8px 10px; "
            "border-radius: 5px; font-size: 11px;"
        )
        lay.addWidget(hdr_lbl)

        if stale_map:
            st_nums = ", ".join(str(k) for k in sorted(stale_map))
            warn_lbl = QLabel(
                (
                    f"<b>⚠ Outdated step(s) detected (Step {st_nums}):</b> an upstream step was re-run. "
                    "Affected reports are unchecked by default so you can recalculate first (or re-check if desired)."
                )
                if is_en
                else (
                    f"<b>⚠ Paso(s) desactualizado(s) detectado(s) (Paso {st_nums}):</b> se modificó un paso previo. "
                    "Los informes afectados aparecen desmarcados por defecto para evitar inconsistencias (recalcula primero o márcalos manualmente)."
                ),
                self,
            )
            warn_lbl.setWordWrap(True)
            warn_lbl.setStyleSheet(
                "background-color: #fef3c7; color: #92400e; border: 1px solid #f59e0b; "
                "padding: 7px 10px; border-radius: 5px; font-size: 10.5px;"
            )
            lay.addWidget(warn_lbl)

        # Lista de checkboxes de informes disponibles
        sec_lbl = QLabel(
            "<b>Select the HTML5 reports to generate:</b>"
            if is_en
            else "<b>Selecciona los informes HTML5 que deseas generar:</b>",
            self,
        )
        lay.addWidget(sec_lbl)

        for spec in REPORT_SPECS:
            key = spec["key"]
            step_n = int(spec["step"])
            ready = bool(self._availability.get(key, False))
            stale_info = stale_map.get(step_n) if ready else None
            if stale_info is None and ready and key == "rational" and self._availability.get("has_calibration"):
                stale_info = stale_map.get(7)
            is_stale = stale_info is not None

            card = QFrame(self)
            if ready and is_stale:
                card.setStyleSheet("QFrame { background-color: #fffbeb; border: 1.5px solid #f59e0b; border-radius: 5px; }")
            elif ready:
                card.setStyleSheet("QFrame { background-color: #ffffff; border: 1px solid #cbd5e1; border-radius: 5px; }")
            else:
                card.setStyleSheet("QFrame { background-color: #f8fafc; border: 1px solid #e2e8f0; border-radius: 5px; }")
            c_lay = QVBoxLayout(card)
            c_lay.setContentsMargins(10, 7, 10, 7)
            c_lay.setSpacing(2)

            top_row = QHBoxLayout()
            title_txt = spec["title_en"] if is_en else spec["title_es"]
            chk = QCheckBox(title_txt, card)
            chk.setEnabled(ready)
            chk.setChecked(ready and not is_stale)
            chk.setStyleSheet("font-weight: 600; color: #0e2841;" if ready else "color: #94a3b8;")
            chk.toggled.connect(self._sync_accept_button)
            top_row.addWidget(chk, stretch=1)

            if ready and is_stale:
                badge = QLabel("⚠ Recalculate" if is_en else "⚠ Recalcular", card)
                badge.setStyleSheet(
                    "background-color: #fef3c7; color: #92400e; border: 1px solid #f59e0b; "
                    "padding: 2px 8px; border-radius: 8px; font-size: 9.5px; font-weight: 700;"
                )
            elif ready:
                badge = QLabel("Ready" if is_en else "Listo", card)
                badge.setStyleSheet(
                    "background-color: #dcfce7; color: #166534; padding: 2px 8px; "
                    "border-radius: 8px; font-size: 9.5px; font-weight: 600;"
                )
            else:
                badge = QLabel("Pending" if is_en else "Pendiente", card)
                badge.setStyleSheet(
                    "background-color: #e2e8f0; color: #64748b; padding: 2px 8px; "
                    "border-radius: 8px; font-size: 9.5px;"
                )
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            top_row.addWidget(badge)
            c_lay.addLayout(top_row)

            desc_txt = spec["desc_en"] if is_en else spec["desc_es"]
            cal_tag = ""
            if key == "rational" and self._availability.get("has_calibration"):
                cal_tag = (
                    " · + Step 7 Hydrometric Calibration included"
                    if is_en
                    else " · + Paso 7 Calibración hidrométrica incluida"
                )
            desc = QLabel(f"{desc_txt}{cal_tag}  [{spec['filename']}]", card)
            desc.setWordWrap(True)
            desc.setStyleSheet("color: #475569; font-size: 10px; padding-left: 20px;")
            c_lay.addWidget(desc)

            if ready and is_stale:
                by_s = stale_info.get("by_step", "")
                st_lbl = QLabel(
                    (
                        f"⚠ Outdated due to changes in Step {by_s} — recommended to re-run before exporting."
                        if is_en
                        else f"⚠ Desactualizado por cambio en el Paso {by_s} — se recomienda recalcular antes de exportar."
                    ),
                    card,
                )
                st_lbl.setWordWrap(True)
                st_lbl.setStyleSheet("color: #b45309; font-size: 9.5px; font-weight: 600; padding-left: 20px;")
                c_lay.addWidget(st_lbl)

            lay.addWidget(card)
            self._checkboxes[key] = chk

        # Botones rápidos de selección
        sel_row = QHBoxLayout()
        btn_all = QPushButton("Select all ready" if is_en else "Marcar todos los listos", self)
        btn_none = QPushButton("Clear selection" if is_en else "Desmarcar todos", self)
        btn_all.clicked.connect(lambda: self._set_all_ready(True))
        btn_none.clicked.connect(lambda: self._set_all_ready(False))
        sel_row.addWidget(btn_all)
        sel_row.addWidget(btn_none)
        sel_row.addStretch(1)
        lay.addLayout(sel_row)

        # Carpeta de salida
        out_row = QHBoxLayout()
        out_row.addWidget(QLabel("Output folder:" if is_en else "Carpeta de salida:", self))
        self.txt_output_dir = QLineEdit(default_output_dir or "", self)
        btn_browse = QPushButton("Browse…" if is_en else "Examinar…", self)
        btn_browse.clicked.connect(self._on_browse)
        out_row.addWidget(self.txt_output_dir, stretch=1)
        out_row.addWidget(btn_browse)
        lay.addLayout(out_row)

        # Opciones cartográficas rápidas
        map_row = QHBoxLayout()
        self.chk_include_maps = QCheckBox(
            "Embed QgsPrintLayout maps" if is_en else "Embeber mapas QgsPrintLayout",
            self,
        )
        self.chk_include_maps.setChecked(bool(self._prefs.get("include_maps", True)))
        self.chk_export_400 = QCheckBox(
            "Also export 400 DPI PNG/PDF plates" if is_en else "Exportar láminas 400 DPI (PNG/PDF)",
            self,
        )
        self.chk_export_400.setChecked(bool(self._prefs.get("export_400dpi", True)))
        self.cbo_style = QComboBox(self)
        for st_key in MAP_STYLE_ORDER:
            sp = MAP_STYLE_SPECS[st_key]
            self.cbo_style.addItem(sp["name"], st_key)
        idx_st = self.cbo_style.findData(self._prefs.get("style"))
        if idx_st >= 0:
            self.cbo_style.setCurrentIndex(idx_st)
        self.chk_include_maps.toggled.connect(self._sync_map_opts)
        map_row.addWidget(self.chk_include_maps)
        map_row.addWidget(self.cbo_style, 1)
        lay.addLayout(map_row)
        lay.addWidget(self.chk_export_400)
        lay.addStretch(1)

        # Botones Aceptar / Cancelar (fijos al pie, fuera del scroll)
        btn_bar = QHBoxLayout()
        btn_bar.addStretch(1)
        btn_cancel = QPushButton("Cancel" if is_en else "Cancelar", self)
        self.btn_generate = QPushButton(
            "Generate selected reports" if is_en else "Generar informes seleccionados",
            self,
        )
        self.btn_generate.setObjectName("btnRun")
        btn_cancel.clicked.connect(self.reject)
        self.btn_generate.clicked.connect(self._on_accept)
        btn_bar.addWidget(btn_cancel)
        btn_bar.addWidget(self.btn_generate)
        outer_lay.addLayout(btn_bar)

        self._sync_map_opts()
        self._sync_accept_button()
        if is_en:
            translate_widget_tree(self, "en")

    def _set_all_ready(self, checked: bool):
        for key, chk in self._checkboxes.items():
            if self._availability.get(key):
                chk.setChecked(checked)

    def _sync_map_opts(self):
        on = self.chk_include_maps.isChecked()
        self.cbo_style.setEnabled(on)
        self.chk_export_400.setEnabled(on)

    def _sync_accept_button(self):
        any_sel = any(chk.isEnabled() and chk.isChecked() for chk in self._checkboxes.values())
        self.btn_generate.setEnabled(any_sel)

    def _on_browse(self):
        cur = self.txt_output_dir.text().strip() or os.path.expanduser("~")
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Select Output Folder" if self._lang == "en" else "Seleccionar Carpeta de Salida",
            cur,
        )
        if chosen:
            self.txt_output_dir.setText(chosen)

    def _on_accept(self):
        save_map_prefs(
            style=str(self.cbo_style.currentData() or self._prefs["style"]),
            export_400dpi=self.chk_export_400.isChecked(),
            include_maps=self.chk_include_maps.isChecked(),
        )
        self.accept()

    def selected_options(self) -> dict[str, Any]:
        return {
            "reports": [k for k, chk in self._checkboxes.items() if chk.isEnabled() and chk.isChecked()],
            "output_dir": self.txt_output_dir.text().strip(),
            "include_maps": self.chk_include_maps.isChecked(),
            "export_400dpi": self.chk_export_400.isChecked(),
            "style_key": str(self.cbo_style.currentData() or self._prefs["style"]),
        }
