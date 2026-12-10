# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Pestaña 6: Caudales de Diseño — Métodos Directos e Hidrogramas Unitarios (Qt6)
 Archivo: gui/rational_tab.py

 Integra en un flujo unificado:
   - Métodos directos: Racional (Suárez, 2001), Bürkli-Ziegler y Empírico.
   - Modelos lluvia–escorrentía con Hidrogramas Unitarios Sintéticos:
       * Hietograma Bloques Alternos + pérdidas SCS-CN (CN heredado del Paso 3)
       * HU SCS / NRCS con Factor de Tasa Pico PRF adaptativo (600 / 484 / 284)
       * HU Sintético de Snyder (USACE) usando Lc y Lca del Paso 4
       * HU Instantáneo de Clark (HEC-HMS) usando histograma distancia–área real
         del MDE (con fallback a curva sintética HEC-HMS)
   - Motor determinista de recomendación morfológica automática.
   - Exportación de CSV de caudales pico Qp(Tr), CSV de hidrogramas Q(t) para
     HEC-RAS / Iber / Delft3D e Informe HTML autocontenido a 300 DPI.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import csv

from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

try:
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
except ImportError:
    from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure

from ..core.frequency_analysis import RETURN_PERIODS
from ..core.rational_report import RationalReportBuilder
from ..core.report_maps import ReportMapGenerator, get_saved_map_prefs
from ..core.unit_hydrographs import AMC_OPTIONS, PRF_PRESETS, recommend_runoff_methods


class RationalTab(QWidget):
    """Pestaña 6: Caudales de Diseño (Métodos Directos + Hidrogramas Unitarios)."""

    run_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._is_running = False
        self._ready = False
        self._basin_name = "Cuenca"
        self._last_result = None
        self._last_rec = None
        self._build_ui()

    def _build_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        left_col = QVBoxLayout()

        self.lbl_prereq = QLabel(
            "Para calcular Caudales de Diseño completa: Cuenca (Paso 2), "
            "Cobertura con CN y C (Paso 3), Morfometría (Paso 4) y Curvas IDF (Paso 5)."
        )
        self.lbl_prereq.setWordWrap(True)
        self.lbl_prereq.setStyleSheet(
            "background-color: #fff3cd; color: #664d03; padding: 6px; border-radius: 4px;"
        )
        left_col.addWidget(self.lbl_prereq)

        # Panel scrollable compacto para los dos grupos de parámetros (evita recortes en DPI altos)
        params_scroll = QScrollArea(self)
        params_scroll.setWidgetResizable(True)
        params_scroll.setMaximumHeight(325)
        params_container = QWidget(self)
        params_vbox = QVBoxLayout(params_container)
        params_vbox.setContentsMargins(2, 2, 4, 2)
        params_vbox.setSpacing(6)

        # --- Bloque 1: Parámetros generales y métodos directos ---
        group_params = QGroupBox("1. Parámetros Generales y Métodos Directos (Racional / Bürkli-Z. / Empírico)")
        form = QFormLayout(group_params)
        form.setVerticalSpacing(4)

        self.lbl_area_domain = QLabel("Área A: —")
        self.lbl_area_domain.setWordWrap(True)
        form.addRow(QLabel("Cuenca activa:"), self.lbl_area_domain)

        tc_row = QHBoxLayout()
        self.spn_tc_min = QDoubleSpinBox(self)
        self.spn_tc_min.setRange(0.5, 10000.0)
        self.spn_tc_min.setDecimals(2)
        self.spn_tc_min.setSingleStep(1.0)
        self.spn_tc_min.setValue(15.0)
        self.spn_tc_min.setSuffix(" min")
        self.spn_tc_min.setToolTip(
            "Ingresa el Tiempo de Concentración Tc (min) según tu criterio técnico de los métodos del Paso 4."
        )
        tc_row.addWidget(self.spn_tc_min)
        self.txt_tc_note = QLineEdit(self)
        self.txt_tc_note.setPlaceholderText("Criterio / justificación de Tc (opcional, se incluye en el HTML)")
        tc_row.addWidget(self.txt_tc_note, stretch=1)
        form.addRow(QLabel("Tc de diseño:"), tc_row)

        self.lbl_tc_reference = QLabel("Referencia Paso 4: ejecuta Morfometría para ver la mediana y rango de Tc.")
        self.lbl_tc_reference.setWordWrap(True)
        self.lbl_tc_reference.setStyleSheet("color: #475569; font-size: 10px;")
        form.addRow(QLabel(""), self.lbl_tc_reference)

        extra_row = QHBoxLayout()
        self.spn_slope_pct = QDoubleSpinBox(self)
        self.spn_slope_pct.setRange(0.01, 200.0)
        self.spn_slope_pct.setDecimals(2)
        self.spn_slope_pct.setSingleStep(0.5)
        self.spn_slope_pct.setValue(10.0)
        self.spn_slope_pct.setSuffix(" %")
        extra_row.addWidget(self.spn_slope_pct)
        self.lbl_p10_info = QLabel("P10 (24 h, Paso 5): —")
        self.lbl_p10_info.setStyleSheet("color: #475569; font-size: 10px;")
        extra_row.addWidget(self.lbl_p10_info, stretch=1)
        form.addRow(QLabel("Pendiente S:"), extra_row)

        c_row = QHBoxLayout()
        self.cbo_c_mode = QComboBox(self)
        self.cbo_c_mode.addItem("Paso 3 — Suárez (2001) dependiente de Tr (recomendado)", "suarez_step4")
        self.cbo_c_mode.addItem("Valor C constante manual", "manual_const")
        self.spn_c_manual = QDoubleSpinBox(self)
        self.spn_c_manual.setRange(0.05, 1.00)
        self.spn_c_manual.setDecimals(3)
        self.spn_c_manual.setSingleStep(0.02)
        self.spn_c_manual.setValue(0.45)
        self.spn_c_manual.setEnabled(False)
        c_row.addWidget(self.cbo_c_mode, stretch=1)
        c_row.addWidget(self.spn_c_manual)
        form.addRow(QLabel("Coeficiente C:"), c_row)

        self.lbl_c_summary = QLabel("Sin coeficientes C (Suárez, 2001) cargados desde el Paso 3.")
        self.lbl_c_summary.setWordWrap(True)
        self.lbl_c_summary.setStyleSheet("color: #475569; font-size: 10px;")
        form.addRow(QLabel(""), self.lbl_c_summary)

        self.cbo_idf_primary = QComboBox(self)
        self.cbo_idf_primary.addItem("Método 1: AFH 24 h + Campos (1978) / Bell (1969)", "campos_bell")
        self.cbo_idf_primary.addItem("Método 2: Simplificado Regional INVIAS", "invias")
        form.addRow(QLabel("Curva IDF:"), self.cbo_idf_primary)

        params_vbox.addWidget(group_params)

        # --- Bloque 2: Hidrogramas Unitarios Sintéticos (SCS-CN + SCS / Snyder / Clark) ---
        group_uh = QGroupBox("2. Hidrogramas Unitarios Sintéticos (Bloques Alternos + SCS-CN)")
        form_uh = QFormLayout(group_uh)
        form_uh.setVerticalSpacing(4)

        self.chk_enable_uh = QCheckBox(
            "Calcular Hidrogramas Unitarios (HU SCS PRF adaptativo + Snyder + Clark MDE)", self
        )
        self.chk_enable_uh.setChecked(True)
        form_uh.addRow(self.chk_enable_uh)

        cn_amc_row = QHBoxLayout()
        self.spn_uh_cn = QDoubleSpinBox(self)
        self.spn_uh_cn.setRange(30.0, 98.0)
        self.spn_uh_cn.setDecimals(2)
        self.spn_uh_cn.setSingleStep(1.0)
        self.spn_uh_cn.setValue(72.0)
        self.spn_uh_cn.setToolTip("CN (AMC-II) heredado automáticamente del Paso 3 (editable).")
        self.cbo_uh_amc = QComboBox(self)
        for amc_k, amc_lbl in AMC_OPTIONS:
            self.cbo_uh_amc.addItem(amc_lbl, amc_k)
        self.cbo_uh_amc.setCurrentIndex(1)  # AMC-II
        self.cbo_uh_ia = QComboBox(self)
        self.cbo_uh_ia.addItem("Ia = 0.20·S (NRCS clásico)", 0.20)
        self.cbo_uh_ia.addItem("Ia = 0.05·S (Woodward 2003)", 0.05)
        cn_amc_row.addWidget(QLabel("CN:"))
        cn_amc_row.addWidget(self.spn_uh_cn)
        cn_amc_row.addWidget(self.cbo_uh_amc, stretch=1)
        cn_amc_row.addWidget(self.cbo_uh_ia)
        form_uh.addRow(QLabel("Pérdidas SCS-CN:"), cn_amc_row)

        uh_p1 = QHBoxLayout()
        self.cbo_uh_prf = QComboBox(self)
        for prf_v, prf_lbl in PRF_PRESETS:
            self.cbo_uh_prf.addItem(prf_lbl, prf_v)
        self.cbo_uh_prf.setCurrentIndex(1)  # 484
        uh_p1.addWidget(self.cbo_uh_prf, stretch=1)
        form_uh.addRow(QLabel("HU SCS (PRF):"), uh_p1)

        uh_p2 = QHBoxLayout()
        self.spn_uh_ct = QDoubleSpinBox(self)
        self.spn_uh_ct.setRange(0.40, 3.50)
        self.spn_uh_ct.setDecimals(2)
        self.spn_uh_ct.setSingleStep(0.05)
        self.spn_uh_ct.setValue(1.65)
        self.spn_uh_cp = QDoubleSpinBox(self)
        self.spn_uh_cp.setRange(0.30, 0.90)
        self.spn_uh_cp.setDecimals(2)
        self.spn_uh_cp.setSingleStep(0.02)
        self.spn_uh_cp.setValue(0.62)
        uh_p2.addWidget(QLabel("Ct:"))
        uh_p2.addWidget(self.spn_uh_ct, stretch=1)
        uh_p2.addWidget(QLabel("Cp:"))
        uh_p2.addWidget(self.spn_uh_cp, stretch=1)
        form_uh.addRow(QLabel("HU Snyder:"), uh_p2)

        uh_p3 = QHBoxLayout()
        self.spn_uh_r = QDoubleSpinBox(self)
        self.spn_uh_r.setRange(0.0, 20000.0)
        self.spn_uh_r.setDecimals(1)
        self.spn_uh_r.setSingleStep(5.0)
        self.spn_uh_r.setValue(0.0)
        self.spn_uh_r.setSpecialValueText("Auto (morf.)")
        self.spn_uh_r.setSuffix(" min")
        self.spn_uh_r.setToolTip("Constante de almacenamiento R de Clark (min). 0 = automático según morfología.")
        uh_p3.addWidget(self.spn_uh_r, stretch=1)
        form_uh.addRow(QLabel("HU Clark (R):"), uh_p3)

        self.cbo_uh_duration = QComboBox(self)
        self.cbo_uh_duration.addItem("Automática NRCS (≥ 24 h / 2.5·Tc — recomendada SCS-CN)", None)
        self.cbo_uh_duration.addItem("3 h (180 min — tormenta convectiva urbana)", 180.0)
        self.cbo_uh_duration.addItem("6 h (360 min — tormenta corta)", 360.0)
        self.cbo_uh_duration.addItem("12 h (720 min — tormenta intermedia)", 720.0)
        self.cbo_uh_duration.addItem("24 h (1440 min — estándar diario)", 1440.0)
        self.cbo_uh_duration.addItem("48 h (2880 min — cuenca grande)", 2880.0)
        self.cbo_uh_duration.setToolTip(
            "Duración total de la tormenta de Bloques Alternos. Por defecto usa ≥ 24 h "
            "(calibración estándar SCS-CN / NRCS); puede elegirse 3–6 h para sensibilidad urbana."
        )
        form_uh.addRow(QLabel("Duración tormenta:"), self.cbo_uh_duration)

        # Hidrograma Compuesto Mixto (Urbano + Natural desagregado por CN y Tc)
        self.chk_mixed_composite = QCheckBox(
            "Hidrograma Compuesto Mixto (Urbano + Natural por CN y desfase Δt)", self
        )
        self.chk_mixed_composite.setChecked(False)
        self.chk_mixed_composite.setToolTip(
            "Modela por separado la subcuenca natural y la red pluvial urbana bajo la misma lluvia P(t):\n"
            "Q_total(t) = Q_natural(t) + Q_urbano(t − Δt_cauce) (NRCS NEH-630 Cap. 10).\n"
            "Se prellena automáticamente con los Pasos 3 (CLC urbano/natural) y 4 (Hidráulica Urbana)."
        )
        form_uh.addRow(QLabel("Cuenca mixta:"), self.chk_mixed_composite)

        self.w_mixed_cfg = QWidget(self)
        mix_lay = QVBoxLayout(self.w_mixed_cfg)
        mix_lay.setContentsMargins(0, 0, 0, 0)
        mix_lay.setSpacing(3)

        mix_r1 = QHBoxLayout()
        self.spn_mix_urb_pct = QDoubleSpinBox(self.w_mixed_cfg)
        self.spn_mix_urb_pct.setRange(1.0, 99.0)
        self.spn_mix_urb_pct.setDecimals(1)
        self.spn_mix_urb_pct.setValue(30.0)
        self.spn_mix_urb_pct.setSuffix(" %")
        self.spn_mix_cn_urb = QDoubleSpinBox(self.w_mixed_cfg)
        self.spn_mix_cn_urb.setRange(50.0, 99.0)
        self.spn_mix_cn_urb.setDecimals(1)
        self.spn_mix_cn_urb.setValue(90.0)
        self.spn_mix_cn_nat = QDoubleSpinBox(self.w_mixed_cfg)
        self.spn_mix_cn_nat.setRange(30.0, 98.0)
        self.spn_mix_cn_nat.setDecimals(1)
        self.spn_mix_cn_nat.setValue(70.0)
        mix_r1.addWidget(QLabel("% Urb:"))
        mix_r1.addWidget(self.spn_mix_urb_pct)
        mix_r1.addWidget(QLabel("CN urb:"))
        mix_r1.addWidget(self.spn_mix_cn_urb)
        mix_r1.addWidget(QLabel("CN nat:"))
        mix_r1.addWidget(self.spn_mix_cn_nat)
        mix_lay.addLayout(mix_r1)

        mix_r2 = QHBoxLayout()
        self.spn_mix_tc_urb = QDoubleSpinBox(self.w_mixed_cfg)
        self.spn_mix_tc_urb.setRange(1.0, 600.0)
        self.spn_mix_tc_urb.setDecimals(2)
        self.spn_mix_tc_urb.setValue(15.0)
        self.spn_mix_tc_urb.setSuffix(" min")
        self.spn_mix_lag_ch = QDoubleSpinBox(self.w_mixed_cfg)
        self.spn_mix_lag_ch.setRange(0.0, 600.0)
        self.spn_mix_lag_ch.setDecimals(2)
        self.spn_mix_lag_ch.setValue(0.0)
        self.spn_mix_lag_ch.setSuffix(" min")
        self.spn_mix_lag_ch.setToolTip(
            "Tiempo de tránsito Δt en el tramo de cauce D8 aguas abajo del punto de descarga pluvial."
        )
        mix_r2.addWidget(QLabel("Tc urb:"))
        mix_r2.addWidget(self.spn_mix_tc_urb)
        mix_r2.addWidget(QLabel("Δt cauce:"))
        mix_r2.addWidget(self.spn_mix_lag_ch)
        mix_r2.addStretch(1)
        mix_lay.addLayout(mix_r2)

        self.w_mixed_cfg.setVisible(False)
        form_uh.addRow(QLabel(""), self.w_mixed_cfg)

        self.lbl_uh_source_info = QLabel(
            "CN y curva tiempo–área MDE se heredan automáticamente de los Pasos 3 y 4."
        )
        self.lbl_uh_source_info.setWordWrap(True)
        self.lbl_uh_source_info.setStyleSheet("color: #475569; font-size: 10px;")
        form_uh.addRow(QLabel(""), self.lbl_uh_source_info)

        params_vbox.addWidget(group_uh)
        params_scroll.setWidget(params_container)
        left_col.addWidget(params_scroll)

        # Tabla unificada con encabezados legibles en 2 líneas (cero recortes)
        self.table_discharges = QTableWidget(self)
        self.table_discharges.setColumnCount(7)
        self.table_discharges.setHorizontalHeaderLabels([
            "Tr\n(años)", "C(Tr)", "i\n(mm/h)", "Q Racional\n(m³/s)",
            "Q Bürkli-Z.\n(m³/s)", "Q Empírico\n(m³/s)", "qs Rac.\n(m³/s/km²)"
        ])
        hdr = self.table_discharges.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hdr.setMinimumSectionSize(62)
        hdr.setDefaultAlignment(hdr.defaultAlignment())
        self.table_discharges.verticalHeader().setVisible(False)
        self.table_discharges.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table_discharges.setAlternatingRowColors(True)
        left_col.addWidget(self.table_discharges, stretch=1)

        btn_row = QHBoxLayout()
        self.btn_run_rational = QPushButton("Calcular Caudales de Diseño", self)
        self.btn_run_rational.setObjectName("btnRun")
        self.btn_run_rational.setEnabled(False)
        self.btn_export_csv = QPushButton("CSV Caudales", self)
        self.btn_export_csv.setEnabled(False)
        self.btn_export_hydro_csv = QPushButton("CSV Q(t) HEC-RAS/Iber", self)
        self.btn_export_hydro_csv.setEnabled(False)
        self.btn_export_html = QPushButton("Informe HTML", self)
        self.btn_export_html.setEnabled(False)
        btn_row.addWidget(self.btn_run_rational)
        btn_row.addWidget(self.btn_export_csv)
        btn_row.addWidget(self.btn_export_hydro_csv)
        btn_row.addWidget(self.btn_export_html)
        left_col.addLayout(btn_row)

        layout.addLayout(left_col, stretch=3)

        # Panel derecho: selector de gráficos + lienzo + dictamen/recomendación morfológica
        right_col = QVBoxLayout()
        group_chart = QGroupBox("Visualización de Caudales e Hidrogramas")
        l_chart = QVBoxLayout(group_chart)

        chart_ctrl = QHBoxLayout()
        self.cbo_chart_mode = QComboBox(self)
        self.cbo_chart_mode.addItem("Curva de Caudales Pico Qp(Tr)", "qp_curve")
        self.cbo_chart_mode.addItem("Hietograma de Diseño P(t) y Pe(t)", "hyetograph")
        self.cbo_chart_mode.addItem("Hidrogramas de Crecida Q(t) + Pe(t)", "flood_hydrograph")
        self.cbo_chart_mode.addItem("Hidrograma Compuesto Mixto (Q_nat + Q_urb)", "mixed_composite")
        self.cbo_chart_mode.addItem("Hidrogramas Unitarios (1 mm)", "unit_hydrographs")
        self.cbo_chart_tr = QComboBox(self)
        for tr_v in RETURN_PERIODS:
            self.cbo_chart_tr.addItem(f"Tr = {tr_v} a", int(tr_v))
        idx_100 = self.cbo_chart_tr.findData(100)
        if idx_100 >= 0:
            self.cbo_chart_tr.setCurrentIndex(idx_100)
        self.cbo_chart_tr.setEnabled(False)
        chart_ctrl.addWidget(self.cbo_chart_mode, stretch=1)
        chart_ctrl.addWidget(self.cbo_chart_tr)
        l_chart.addLayout(chart_ctrl)

        self.fig_q = Figure(figsize=(4.4, 3.6), tight_layout=True)
        self.canvas_q = FigureCanvas(self.fig_q)
        l_chart.addWidget(self.canvas_q, stretch=1)
        right_col.addWidget(group_chart, stretch=2)

        self.lbl_domain_box = QLabel(
            "Recomendación morfológica y dictamen de métodos aparecerán aquí al cargar la cuenca o ejecutar el cálculo."
        )
        self.lbl_domain_box.setWordWrap(True)
        self.lbl_domain_box.setStyleSheet(
            "background-color: #f1f5f9; color: #334155; padding: 8px; border-radius: 4px; font-size: 10.5px;"
        )
        right_col.addWidget(self.lbl_domain_box)

        layout.addLayout(right_col, stretch=2)

        self.cbo_c_mode.currentIndexChanged.connect(self._sync_controls)
        self.chk_enable_uh.toggled.connect(self._sync_controls)
        self.chk_mixed_composite.toggled.connect(self._sync_controls)
        self.cbo_chart_mode.currentIndexChanged.connect(self._on_chart_selector_changed)
        self.cbo_chart_tr.currentIndexChanged.connect(self._redraw_chart)
        self.btn_run_rational.clicked.connect(self.run_requested.emit)
        self.btn_export_csv.clicked.connect(self._on_export_csv)
        self.btn_export_hydro_csv.clicked.connect(self._on_export_hydrographs_csv)
        self.btn_export_html.clicked.connect(self._on_export_html)
        self._sync_controls()

    def _sync_controls(self):
        idle = not self._is_running
        is_manual = (self.cbo_c_mode.currentData() == "manual_const")
        uh_on = self.chk_enable_uh.isChecked()
        mix_on = uh_on and self.chk_mixed_composite.isChecked()
        self.spn_tc_min.setEnabled(idle)
        self.txt_tc_note.setEnabled(idle)
        self.spn_slope_pct.setEnabled(idle)
        self.cbo_c_mode.setEnabled(idle)
        self.spn_c_manual.setEnabled(idle and is_manual)
        self.cbo_idf_primary.setEnabled(idle)
        self.chk_enable_uh.setEnabled(idle)
        for w in (self.spn_uh_cn, self.cbo_uh_amc, self.cbo_uh_ia, self.cbo_uh_prf, self.spn_uh_ct, self.spn_uh_cp, self.spn_uh_r, self.cbo_uh_duration, self.chk_mixed_composite):
            w.setEnabled(idle and uh_on)
        self.w_mixed_cfg.setVisible(mix_on)
        for w in (self.spn_mix_urb_pct, self.spn_mix_cn_urb, self.spn_mix_cn_nat, self.spn_mix_tc_urb, self.spn_mix_lag_ch):
            w.setEnabled(idle and mix_on)
        self.btn_run_rational.setEnabled(self._ready and idle)

    def _on_chart_selector_changed(self):
        self.cbo_chart_tr.setEnabled(
            self.cbo_chart_mode.currentData() in ("flood_hydrograph", "hyetograph", "mixed_composite")
        )
        self._redraw_chart()

    def set_running(self, is_running: bool):
        self._is_running = bool(is_running)
        self._sync_controls()

    def set_context_summary(
        self,
        *,
        ready: bool,
        basin_name: str = "Cuenca",
        area_km2: float = None,
        morpho_payload: dict = None,
        runoff_c_payload: dict = None,
        cn_summary: dict = None,
        has_idf: bool = False,
        p10_24h_mm: float = None,
    ):
        """Actualiza indicadores de referencia, auto-sugerencia de parámetros HU y recomendación morfológica."""
        self._ready = bool(ready)
        self._basin_name = basin_name or "Cuenca"

        if area_km2 is not None and area_km2 > 0:
            self.lbl_area_domain.setText(f"{basin_name} — A = {area_km2:.4f} km² ({area_km2 * 100.0:.2f} ha)")
        else:
            self.lbl_area_domain.setText("Sin cuenca delimitada activa.")

        mean_slp = ((morpho_payload or {}).get("relief") or {}).get("mean_slope_percent")
        if mean_slp is not None and float(mean_slp) > 0 and self._last_result is None:
            self.spn_slope_pct.setValue(round(float(mean_slp), 2))
        if p10_24h_mm is not None and float(p10_24h_mm) > 0:
            self.lbl_p10_info.setText(f"P10 (24 h, Paso 5) = {float(p10_24h_mm):.2f} mm (Empírico)")
        else:
            self.lbl_p10_info.setText("P10 (24 h, Paso 5): —")

        tc_block = (morpho_payload or {}).get("time_of_concentration") or {}
        tc_summ = tc_block.get("summary") or {}
        urb_hyd = (morpho_payload or {}).get("urban_hydraulics") or {}
        comb_ch = urb_hyd.get("combined_channel") or {}
        if tc_summ.get("adopted_source") == "mixed_parallel" and tc_summ.get("median_minutes"):
            med = float(tc_summ["median_minutes"])
            urb = float(tc_summ.get("urban_tc_minutes") or med)
            lag_c = float(urb_hyd.get("lag_channel_min") or 0.0)
            self.lbl_tc_reference.setText(
                f"Referencia Paso 4 (Cuenca Mixta): Tc Natural = {med:.2f} min · "
                f"Tc Red Urbana = {urb:.2f} min · Δt cauce = {lag_c:.2f} min."
            )
            if self._last_result is None:
                self.spn_tc_min.setValue(round(med, 2))
        elif tc_summ.get("urban_tc_minutes"):
            urb = float(tc_summ["urban_tc_minutes"])
            med = float(tc_summ.get("median_minutes", urb))
            mn = float(tc_summ.get("min_minutes", med))
            mx = float(tc_summ.get("max_minutes", med))
            self.lbl_tc_reference.setText(
                f"Referencia Paso 4 (Cuenca Urbana): Tc Hidráulico = {urb:.2f} min · "
                f"Mediana empírica = {med:.2f} min (rango {mn:.1f}–{mx:.1f} min)."
            )
            if self._last_result is None:
                self.spn_tc_min.setValue(round(urb, 2))
        elif tc_summ.get("median_minutes"):
            med = float(tc_summ["median_minutes"])
            mn = float(tc_summ.get("min_minutes", med))
            mx = float(tc_summ.get("max_minutes", med))
            self.lbl_tc_reference.setText(
                f"Referencia Paso 4: Mediana = {med:.2f} min · Rango = {mn:.1f}–{mx:.1f} min. "
                "Ajusta Tc de diseño arriba según tu criterio."
            )
            if self._last_result is None:
                self.spn_tc_min.setValue(round(med, 2))
        else:
            self.lbl_tc_reference.setText("Referencia Paso 4: no calculada aún (puedes escribir Tc manualmente).")

        if runoff_c_payload and runoff_c_payload.get("enabled"):
            wc = runoff_c_payload.get("weighted_c_by_tr") or {}
            self.lbl_c_summary.setText(
                f"Paso 3 (Suárez, 2001): C(2)={wc.get('2', 0):.3f} · C(10)={wc.get('10', 0):.3f} · "
                f"C(50)={wc.get('50', 0):.3f} · C(100)={wc.get('100', 0):.3f}"
            )
        else:
            self.lbl_c_summary.setText(
                "Sin C de Suárez (2001) en Paso 3 (actívalo en Paso 3 o usa «Valor C constante manual»)."
            )

        # Heredar CN del Paso 3, desagregación Urbano/Natural y verificar histograma MDE para Clark
        has_cn = bool(cn_summary and cn_summary.get("enabled") and cn_summary.get("cn_amc2") is not None)
        if has_cn and self._last_result is None:
            self.spn_uh_cn.setValue(round(float(cn_summary["cn_amc2"]), 2))
            split = cn_summary.get("urban_natural_split") or {}
            if split.get("pct_urban") is not None and 1.0 <= float(split["pct_urban"]) <= 99.0:
                self.spn_mix_urb_pct.setValue(round(float(split["pct_urban"]), 1))
            if split.get("cn_urban_amc2") is not None:
                self.spn_mix_cn_urb.setValue(round(float(split["cn_urban_amc2"]), 1))
            if split.get("cn_natural_amc2") is not None:
                self.spn_mix_cn_nat.setValue(round(float(split["cn_natural_amc2"]), 1))
            if urb_hyd.get("enabled"):
                u_tc = float(urb_hyd.get("tc_network_only_min") or urb_hyd.get("tc_urban_min") or 15.0)
                self.spn_mix_tc_urb.setValue(round(u_tc, 2))
                self.spn_mix_lag_ch.setValue(round(float(urb_hyd.get("lag_channel_min") or 0.0), 2))
                if split.get("is_mixed") or comb_ch.get("topology") == "parallel_mixed":
                    self.chk_mixed_composite.setChecked(True)
        elif urb_hyd.get("enabled") and self._last_result is None:
            u_tc = float(urb_hyd.get("tc_network_only_min") or urb_hyd.get("tc_urban_min") or 15.0)
            self.spn_mix_tc_urb.setValue(round(u_tc, 2))
            self.spn_mix_lag_ch.setValue(round(float(urb_hyd.get("lag_channel_min") or 0.0), 2))
            if comb_ch.get("topology") == "parallel_mixed":
                self.chk_mixed_composite.setChecked(True)

        ta_hist = (morpho_payload or {}).get("time_area_histogram") or {}
        ta_txt = (
            f"Clark usará histograma distancia–área real del MDE ({ta_hist.get('n_cells', 0)} celdas)"
            if ta_hist.get("available")
            else "Clark usará curva tiempo–área sintética estándar HEC-HMS (ejecuta Paso 4 para usar MDE real)"
        )
        cn_txt = (
            f"CN={float(cn_summary['cn_amc2']):.2f} (HSG {cn_summary.get('hsg', 'B')}, Paso 3)"
            if has_cn
            else "CN manual (ejecuta Paso 3 con CN para heredar automáticamente)"
        )
        self.lbl_uh_source_info.setText(f"{cn_txt} · {ta_txt}.")

        # Recomendación morfológica automática + auto-sugerencia de PRF, Ct, Cp
        if area_km2 and float(area_km2) > 0:
            cn_for_rec = float(cn_summary["cn_amc2"]) if has_cn else float(self.spn_uh_cn.value())
            rec = recommend_runoff_methods(float(area_km2), morpho_payload, has_cn=True, cn_amc2=cn_for_rec)
            self._last_rec = rec
            sug = rec["suggested_params"]
            if self._last_result is None:
                idx_prf = self.cbo_uh_prf.findData(int(sug["prf"]))
                if idx_prf >= 0:
                    self.cbo_uh_prf.setCurrentIndex(idx_prf)
                self.spn_uh_ct.setValue(float(sug["ct"]))
                self.spn_uh_cp.setValue(float(sug["cp"]))
                self.lbl_domain_box.setStyleSheet(
                    "background-color: #e0f2fe; color: #0e2841; padding: 8px; border-radius: 4px; font-size: 10.5px;"
                )
                self.lbl_domain_box.setText(f"Recomendación morfológica automática:\n{rec['summary_text']}")

        if ready:
            self.lbl_prereq.setStyleSheet(
                "background-color: #dcfce7; color: #166534; padding: 6px; border-radius: 4px;"
            )
            self.lbl_prereq.setText(
                f"Listo para calcular Caudales de Diseño en «{basin_name}». "
                "Verifica Tc, C, CN y parámetros sugeridos de HU y ejecuta el cálculo."
            )
        else:
            missing = []
            if not area_km2:
                missing.append("Cuenca (Paso 2)")
            if not has_idf:
                missing.append("Curvas IDF (Paso 5.3)")
            self.lbl_prereq.setStyleSheet(
                "background-color: #fff3cd; color: #664d03; padding: 6px; border-radius: 4px;"
            )
            self.lbl_prereq.setText(
                "Prerrequisitos pendientes: " + (", ".join(missing) if missing else "Paso 2 y Paso 5.3") + "."
            )

        self._sync_controls()

    def get_inputs(self) -> dict:
        r_val = float(self.spn_uh_r.value())
        mixed_cfg = None
        if self.chk_enable_uh.isChecked() and self.chk_mixed_composite.isChecked():
            mixed_cfg = {
                "enabled": True,
                "urban_pct": float(self.spn_mix_urb_pct.value()),
                "cn_urban_amc2": float(self.spn_mix_cn_urb.value()),
                "cn_natural_amc2": float(self.spn_mix_cn_nat.value()),
                "tc_urban_min": float(self.spn_mix_tc_urb.value()),
                "tc_natural_min": float(self.spn_tc_min.value()),
                "lag_channel_min": float(self.spn_mix_lag_ch.value()),
            }
        return {
            "tc_min": float(self.spn_tc_min.value()),
            "tc_note": self.txt_tc_note.text().strip(),
            "mean_slope_pct": float(self.spn_slope_pct.value()),
            "c_mode": str(self.cbo_c_mode.currentData() or "suarez_step4"),
            "c_manual": float(self.spn_c_manual.value()),
            "primary_idf_method": str(self.cbo_idf_primary.currentData() or "campos_bell"),
            "enable_uh": bool(self.chk_enable_uh.isChecked()),
            "uh_cn": float(self.spn_uh_cn.value()),
            "uh_amc": str(self.cbo_uh_amc.currentData() or "AMC-II"),
            "uh_ia_ratio": float(self.cbo_uh_ia.currentData() or 0.20),
            "uh_prf": int(self.cbo_uh_prf.currentData() or 484),
            "uh_snyder_ct": float(self.spn_uh_ct.value()),
            "uh_snyder_cp": float(self.spn_uh_cp.value()),
            "uh_clark_r_min": r_val if r_val > 0.0 else None,
            "uh_storm_duration_min": self.cbo_uh_duration.currentData(),
            "mixed_config": mixed_cfg,
        }

    def clear_results(self):
        self._last_result = None
        self.table_discharges.setRowCount(0)
        self.btn_export_csv.setEnabled(False)
        self.btn_export_hydro_csv.setEnabled(False)
        self.btn_export_html.setEnabled(False)
        self.fig_q.clear()
        self.canvas_q.draw()
        self.lbl_domain_box.setText(
            "Ejecuta el cálculo para ver el dictamen morfológico y caudales de diseño."
        )

    def display_results(self, result: dict):
        self._last_result = result
        p_rows = result.get("primary_rows") or []
        s_rows = result.get("secondary_rows") or []
        s_by_tr = {r["tr"]: r for r in s_rows}
        has_sec = bool(s_rows)
        has_bz = any(r.get("q_bz_m3s") is not None for r in p_rows)
        has_emp = any(r.get("q_emp_m3s") is not None for r in p_rows)

        uh = result.get("unit_hydrographs") or {}
        has_uh = bool(uh.get("enabled") and uh.get("peak_rows"))
        uh_by_tr = {r["tr"]: r for r in (uh.get("peak_rows") or [])}
        mix = uh.get("mixed_composite") or {}
        has_mix = bool(mix.get("enabled") and mix.get("peak_rows"))
        mix_by_tr = {r["tr"]: r for r in (mix.get("peak_rows") or [])}

        headers = ["Tr\n(años)", "C(Tr)", "i\n(mm/h)", "Q Racional\n(m³/s)"]
        if has_uh:
            prf_lbl = (uh.get("unit_hydrographs") or {}).get("scs_uh", {}).get("prf", 484)
            headers += [f"HU SCS\nPRF={prf_lbl}", "HU Snyder\n(m³/s)", "HU Clark\n(m³/s)", "Vol.\n(hm³)"]
        if has_mix:
            headers.append("Q Mixto\n(m³/s)")
        if has_bz:
            headers.append("Bürkli-Z.\n(m³/s)")
        if has_emp:
            headers.append("Empírico\n(m³/s)")
        if has_sec:
            headers.append("Rac. Comp.\n(m³/s)")

        self.table_discharges.setColumnCount(len(headers))
        self.table_discharges.setHorizontalHeaderLabels(headers)
        self.table_discharges.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)

        self.table_discharges.setRowCount(0)
        for r in p_rows:
            row = self.table_discharges.rowCount()
            self.table_discharges.insertRow(row)
            vals = [
                str(r["tr"]),
                f"{r['c']:.3f}",
                f"{r['i_mm_h']:.2f}",
                f"{r['q_m3s']:.2f}",
            ]
            if has_uh:
                ur = uh_by_tr.get(r["tr"])
                if ur:
                    vals += [
                        f"{ur['q_scs_m3s']:.2f}",
                        f"{ur['q_snyder_m3s']:.2f}",
                        f"{ur['q_clark_m3s']:.2f}",
                        f"{ur['volume_hm3']:.3f}",
                    ]
                else:
                    vals += ["—", "—", "—", "—"]
            if has_mix:
                mr = mix_by_tr.get(r["tr"])
                vals.append(f"{mr['q_composite_m3s']:.2f}" if mr else "—")
            if has_bz:
                vals.append(f"{r['q_bz_m3s']:.2f}" if r.get("q_bz_m3s") is not None else "—")
            if has_emp:
                vals.append(f"{r['q_emp_m3s']:.2f}" if r.get("q_emp_m3s") is not None else "—")
            if has_sec:
                sr = s_by_tr.get(r["tr"])
                vals.append(f"{sr['q_m3s']:.2f}" if sr else "—")
            for col, text in enumerate(vals):
                self.table_discharges.setItem(row, col, QTableWidgetItem(text))

        # Dictamen morfológico unificado
        rec = uh.get("recommendation") or result.get("recommendation") or self._last_rec
        dom = result.get("domain_check") or {}
        if rec:
            clk_src = ((uh.get("unit_hydrographs") or {}).get("clark_uh") or {}).get("time_area_source", "")
            extra_clk = f"\nCurva tiempo–área Clark: {clk_src}." if clk_src else ""
            self.lbl_domain_box.setStyleSheet(
                "background-color: #dcfce7; color: #166534; padding: 8px; border-radius: 4px; font-size: 10.5px;"
            )
            self.lbl_domain_box.setText(f"{rec['summary_text']}{extra_clk}")
        else:
            st = str(dom.get("status", "OPTIMO")).upper()
            if st == "OPTIMO":
                css = "background-color: #dcfce7; color: #166534; padding: 8px; border-radius: 4px; font-size: 10.5px;"
            elif st == "CAUTELA":
                css = "background-color: #fef3c7; color: #92400e; padding: 8px; border-radius: 4px; font-size: 10.5px;"
            else:
                css = "background-color: #fee2e2; color: #991b1b; padding: 8px; border-radius: 4px; font-size: 10.5px;"
            self.lbl_domain_box.setStyleSheet(css)
            self.lbl_domain_box.setText(f"{dom.get('label', '')}\n{dom.get('message', '')}")

        self._redraw_chart()
        self.btn_export_csv.setEnabled(bool(p_rows))
        self.btn_export_hydro_csv.setEnabled(has_uh)
        self.btn_export_html.setEnabled(bool(p_rows))

    def _redraw_chart(self):
        self.fig_q.clear()
        if not self._last_result:
            self.canvas_q.draw()
            return
        mode = self.cbo_chart_mode.currentData() or "qp_curve"
        result = self._last_result
        uh = result.get("unit_hydrographs") or {}
        has_uh = bool(uh.get("enabled") and uh.get("peak_rows"))

        if mode == "hyetograph" and has_uh:
            tr_sel = str(self.cbo_chart_tr.currentData() or 100)
            entry = (uh.get("hydrographs_by_tr") or {}).get(tr_sel)
            if entry:
                hy = entry["hyetograph"]
                lo = entry["losses"]
                h_clk = entry["clark_uh"]
                dt_h = float(hy["dt_min"]) / 60.0
                t_mid = [(t - 0.5 * float(hy["dt_min"])) / 60.0 for t in hy["times_min"]]
                p_mm = list(hy["precip_mm"])
                pe_mm = list(lo["pe_mm"])
                w_bar = max(0.03, dt_h * 0.86)

                ax = self.fig_q.add_subplot(111)
                ax.bar(
                    t_mid, p_mm, width=w_bar, color="#bae6fd", edgecolor="#0284c7",
                    linewidth=0.45, label=f"P total ({lo['total_precip_mm']:.1f} mm)",
                )
                ax.bar(
                    t_mid, pe_mm, width=w_bar, color="#0072b2", edgecolor="#0e2841",
                    linewidth=0.45, alpha=0.92, label=f"Pe SCS-CN ({lo['total_pe_mm']:.1f} mm)",
                )
                tc_pe_h = float(h_clk.get("t_centroid_pe_min", 0.0)) / 60.0
                if tc_pe_h > 0:
                    ax.axvline(
                        tc_pe_h, color="#d55e00", linestyle=":", linewidth=1.2,
                        label=f"Centroide Pe ({tc_pe_h:.2f} h)",
                    )
                ax.set_xlabel(f"Tiempo (h) · D = {hy['duration_min']/60.0:.1f} h, Δt = {hy['dt_min']:.0f} min", fontsize=7.6)
                ax.set_ylabel("Lámina por bloque (mm)", fontsize=7.6)
                ax.set_title(
                    f"Hietograma de Diseño · Tr = {tr_sel} a (CN={lo['cn_effective']:.1f}, Ia={lo['ia_mm']:.1f} mm)",
                    fontsize=8.2,
                )
                ax.tick_params(labelsize=7.1)
                ax.grid(axis="y", linestyle="--", alpha=0.30)
                ax.spines["top"].set_visible(False)

                # Eje derecho: precipitación acumulada P_cum vs Pe_cum
                ax2 = ax.twinx()
                t_end = [t / 60.0 for t in hy["times_min"]]
                p_cum = []
                pe_cum = []
                acc_p = acc_pe = 0.0
                for pv, pev in zip(p_mm, pe_mm):
                    acc_p += pv
                    acc_pe += pev
                    p_cum.append(acc_p)
                    pe_cum.append(acc_pe)
                ax2.plot(t_end, p_cum, "--", color="#475569", linewidth=1.2, label="P acumulada")
                ax2.plot(t_end, pe_cum, "-", color="#009e73", linewidth=1.35, label="Pe acumulada")
                ax2.set_ylabel("Lámina acumulada (mm)", fontsize=7.4, color="#334155")
                ax2.tick_params(labelsize=6.8)
                ax2.spines["top"].set_visible(False)

                h1, l1 = ax.get_legend_handles_labels()
                h2, l2 = ax2.get_legend_handles_labels()
                ax.legend(h1 + h2, l1 + l2, fontsize=6.1, loc="upper left", framealpha=0.88)
                self.canvas_q.draw()
                return

        if mode == "flood_hydrograph" and has_uh:
            tr_sel = str(self.cbo_chart_tr.currentData() or 100)
            entry = (uh.get("hydrographs_by_tr") or {}).get(tr_sel)
            if entry:
                h_scs = entry["scs_uh"]
                h_sny = entry["snyder_uh"]
                h_clk = entry["clark_uh"]
                hy = entry["hyetograph"]
                lo = entry["losses"]

                # Recortar eje X donde los 3 hidrogramas caen < 2 % del pico máximo
                max_q = max(h_clk["q_peak_m3s"], h_sny["q_peak_m3s"], h_scs["q_peak_m3s"], 1e-6)
                t_cut_h = max(hy["duration_min"] / 60.0 * 1.4, 2.0)
                for hh in (h_clk, h_sny, h_scs):
                    qs_a = hh["q_m3s"]
                    ts_a = hh["times_min"]
                    pk_i = int(max(range(len(qs_a)), key=lambda i: qs_a[i])) if qs_a else 0
                    for j in range(len(qs_a) - 1, pk_i, -1):
                        if qs_a[j] >= 0.02 * max_q:
                            t_cut_h = max(t_cut_h, ts_a[j] / 60.0 * 1.08)
                            break

                gs = self.fig_q.add_gridspec(2, 1, height_ratios=[1.0, 2.7], hspace=0.06)
                ax_hy = self.fig_q.add_subplot(gs[0])
                ax = self.fig_q.add_subplot(gs[1], sharex=ax_hy)

                t_hy = [(t - 0.5 * float(hy["dt_min"])) / 60.0 for t in hy["times_min"]]
                w_bar = max(0.08, float(hy["dt_min"]) / 60.0 * 0.88)
                ax_hy.bar(t_hy, hy["precip_mm"], width=w_bar, color="#cbd5e1", edgecolor="#94a3b8", linewidth=0.35, label="P total")
                ax_hy.bar(t_hy, lo["pe_mm"], width=w_bar, color="#0284c7", edgecolor="#0369a1", linewidth=0.4, alpha=0.90, label=f"Pe ({lo['total_pe_mm']:.1f} mm)")
                ax_hy.invert_yaxis()
                ax_hy.set_ylabel("mm", fontsize=7.3, color="#0369a1")
                ax_hy.tick_params(axis="x", labelbottom=False)
                ax_hy.tick_params(axis="y", labelsize=6.8)
                ax_hy.set_title(f"Hidrogramas Q(t) + Hietograma Pe(t) · Tr = {tr_sel} años", fontsize=8.4)
                ax_hy.legend(fontsize=6.3, loc="lower right", ncol=2)
                ax_hy.spines["top"].set_visible(False)
                ax_hy.spines["right"].set_visible(False)

                tc_pe_h = float(h_clk.get("t_centroid_pe_min", 0.0)) / 60.0
                if tc_pe_h > 0:
                    ax_hy.axvline(tc_pe_h, color="#0f172a", linestyle=":", linewidth=1.0)
                    ax.axvline(tc_pe_h, color="#0f172a", linestyle=":", linewidth=1.0, label=f"Centroide Pe ({tc_pe_h:.1f} h)")

                ax.plot([t / 60.0 for t in h_clk["times_min"]], h_clk["q_m3s"], "-", color="#0072b2", linewidth=2.0, label=f"Clark (Qp={h_clk['q_peak_m3s']:.1f}, tL={h_clk.get('t_lag_sim_min',0)/60:.1f}h)")
                ax.plot([t / 60.0 for t in h_sny["times_min"]], h_sny["q_m3s"], "--", color="#d55e00", linewidth=1.7, label=f"Snyder (Qp={h_sny['q_peak_m3s']:.1f}, tL={h_sny.get('t_lag_sim_min',0)/60:.1f}h)")
                ax.plot([t / 60.0 for t in h_scs["times_min"]], h_scs["q_m3s"], "-.", color="#009e73", linewidth=1.7, label=f"SCS (Qp={h_scs['q_peak_m3s']:.1f}, tL={h_scs.get('t_lag_sim_min',0)/60:.1f}h)")
                ax.set_xlim(0.0, t_cut_h)
                ax.set_ylim(bottom=0.0)
                ax.set_xlabel("Tiempo (h)", fontsize=7.8)
                ax.set_ylabel("Caudal Q (m³/s)", fontsize=7.8)
                ax.tick_params(labelsize=7.2)
                ax.grid(True, linestyle="--", alpha=0.3)
                ax.legend(fontsize=6.2, loc="upper right")
                ax.spines["top"].set_visible(False)
                ax.spines["right"].set_visible(False)
                self.canvas_q.draw()
                return

        if mode == "mixed_composite" and has_uh:
            mix = uh.get("mixed_composite") or {}
            tr_sel = str(self.cbo_chart_tr.currentData() or 100)
            m_entry = (mix.get("hydrographs_by_tr") or {}).get(tr_sel)
            ax = self.fig_q.add_subplot(111)
            if mix.get("enabled") and m_entry:
                t_h = [t / 60.0 for t in m_entry["times_min"]]
                q_tot = m_entry["q_total_m3s"]
                q_nat = m_entry["q_natural_m3s"]
                q_urb = m_entry["q_urban_m3s"]
                max_q = max(m_entry["q_peak_total_m3s"], 1e-6)
                t_cut_h = max((mix.get("storm_duration_min", 180.0) / 60.0) * 1.35, 1.5)
                pk_i = int(max(range(len(q_tot)), key=lambda i: q_tot[i])) if q_tot else 0
                for j in range(len(q_tot) - 1, pk_i, -1):
                    if q_tot[j] >= 0.02 * max_q:
                        t_cut_h = max(t_cut_h, t_h[j] * 1.08)
                        break

                ax.plot(t_h, q_tot, "-", color="#0072b2", linewidth=2.2, label=f"Q total compuesto (Qp={m_entry['q_peak_total_m3s']:.2f} m³/s)")
                ax.fill_between(t_h, q_tot, alpha=0.08, color="#0072b2")
                ax.plot(t_h, q_nat, "--", color="#009e73", linewidth=1.7, label=f"Q natural ({mix['natural_pct']:.0f}%, CN={mix['cn_natural_amc2']:.0f}, Qp={m_entry['q_peak_natural_m3s']:.2f})")
                ax.plot(t_h, q_urb, "-.", color="#d55e00", linewidth=1.7, label=f"Q urbano ({mix['urban_pct']:.0f}%, CN={mix['cn_urban_amc2']:.0f}, Δt={mix['lag_channel_min']:.1f}m, Qp={m_entry['q_peak_urban_m3s']:.2f})")
                if m_entry.get("is_bimodal") and len(m_entry.get("peaks") or []) >= 2:
                    pks = m_entry["peaks"][:2]
                    ax.scatter([p["t_min"] / 60.0 for p in pks], [p["q_m3s"] for p in pks], s=32, color="#0f172a", zorder=5)
                    ax.set_title(f"Hidrograma Compuesto Mixto (Bimodal) · Tr = {tr_sel} a", fontsize=8.3)
                else:
                    ax.set_title(f"Hidrograma Compuesto Mixto · Tr = {tr_sel} a", fontsize=8.3)
                ax.set_xlim(0.0, t_cut_h)
                ax.set_ylim(bottom=0.0)
                ax.set_xlabel("Tiempo (h)", fontsize=7.8)
                ax.set_ylabel("Caudal Q (m³/s)", fontsize=7.8)
                ax.tick_params(labelsize=7.2)
                ax.grid(True, linestyle="--", alpha=0.3)
                ax.legend(fontsize=6.2, loc="upper right")
                ax.spines["top"].set_visible(False)
                ax.spines["right"].set_visible(False)
            else:
                ax.text(
                    0.5, 0.5,
                    "Activa «Hidrograma Compuesto Mixto»\nen los parámetros de HU y recalcula.",
                    ha="center", va="center", fontsize=8.2, color="#64748b",
                )
                ax.axis("off")
            self.canvas_q.draw()
            return

        if mode == "unit_hydrographs" and has_uh:
            uhs = uh.get("unit_hydrographs") or {}
            ax = self.fig_q.add_subplot(111)
            for key, col, ls in (("clark_uh", "#0072b2", "-"), ("snyder_uh", "#d55e00", "--"), ("scs_uh", "#009e73", "-.")):
                u = uhs.get(key)
                if u:
                    ax.plot(
                        [t / 60.0 for t in u["times_min"]],
                        u["ordinates_m3s_per_mm"],
                        ls, color=col, linewidth=1.8, label=u["label"],
                    )
            ax.set_xlabel("Tiempo (h)", fontsize=8.0)
            ax.set_ylabel("U (m³/s por mm)", fontsize=8.0)
            ax.set_title(f"Hidrogramas Unitarios (1 mm · Δt={uh.get('dt_min', 0):.0f} min)", fontsize=8.6)
            ax.tick_params(labelsize=7.5)
            ax.grid(True, linestyle="--", alpha=0.3)
            ax.legend(fontsize=6.8, loc="upper right")
            self.canvas_q.draw()
            return

        # Default: Curva de Caudales Pico Qp(Tr)
        p_rows = result.get("primary_rows") or []
        s_rows = result.get("secondary_rows") or []
        ax = self.fig_q.add_subplot(111)
        trs = [r["tr"] for r in p_rows]
        ax.plot(trs, [r["q_m3s"] for r in p_rows], "o-", color="#64748b", linewidth=1.4, markersize=3.2, label="Racional")
        if has_uh:
            pr = uh["peak_rows"]
            t_u = [r["tr"] for r in pr]
            ax.plot(t_u, [r["q_clark_m3s"] for r in pr], "s-", color="#0072b2", linewidth=2.0, markersize=4.2, label="HU Clark")
            ax.plot(t_u, [r["q_snyder_m3s"] for r in pr], "^--", color="#d55e00", linewidth=1.7, markersize=3.8, label="HU Snyder")
            ax.plot(t_u, [r["q_scs_m3s"] for r in pr], "D-.", color="#009e73", linewidth=1.7, markersize=3.6, label="HU SCS")
        elif s_rows:
            ax.plot([r["tr"] for r in s_rows], [r["q_m3s"] for r in s_rows], "s--", color="#d55e00", linewidth=1.3, markersize=3.2, label="Racional (IDF comp.)")
        bz_pts = [(r["tr"], r["q_bz_m3s"]) for r in p_rows if r.get("q_bz_m3s") is not None]
        if bz_pts and float(result.get("area_km2", 0)) <= 10.0:
            ax.plot([p[0] for p in bz_pts], [p[1] for p in bz_pts], "^:", color="#009e73", linewidth=1.2, markersize=3.0, label="Bürkli-Z.")
        ax.set_xscale("log")
        ax.set_xlabel("Tr (años)", fontsize=8.0)
        ax.set_ylabel("Q pico (m³/s)", fontsize=8.0)
        ax.set_title(f"Caudales Pico · Tc={result['tc_min']:.1f} min", fontsize=8.6)
        ax.tick_params(labelsize=7.5)
        ax.grid(True, which="both", linestyle="--", alpha=0.3)
        ax.legend(fontsize=6.8, loc="upper left")
        self.canvas_q.draw()

    def _on_export_csv(self):
        if not self._last_result:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar Caudales de Diseño", "caudales_diseno.csv", "CSV (*.csv)"
        )
        if not path:
            return
        p_rows = self._last_result.get("primary_rows") or []
        s_by_tr = {r["tr"]: r for r in (self._last_result.get("secondary_rows") or [])}
        uh = self._last_result.get("unit_hydrographs") or {}
        uh_by_tr = {r["tr"]: r for r in (uh.get("peak_rows") or [])}
        mix = uh.get("mixed_composite") or {}
        mix_by_tr = {r["tr"]: r for r in (mix.get("peak_rows") or [])}
        has_sec = bool(s_by_tr)
        has_uh = bool(uh_by_tr)
        has_mix = bool(mix.get("enabled") and mix_by_tr)
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                hdr = [
                    "Tr_anios", "C_Suarez", "i_mm_h", "Q_Racional_m3s", "Q_Racional_Ls",
                    "Q_BurkliZiegler_m3s", "Q_Empirico_m3s", "qs_m3s_km2",
                ]
                if has_uh:
                    hdr += ["P_tormenta_mm", "Pe_SCS_mm", "Q_HU_SCS_m3s", "Q_HU_Snyder_m3s", "Q_HU_Clark_m3s", "Volumen_hm3"]
                if has_mix:
                    hdr += ["Q_Mixto_Natural_m3s", "Q_Mixto_Urbano_m3s", "Q_Mixto_Compuesto_m3s"]
                if has_sec:
                    hdr += ["i_Comp_mm_h", "Q_Racional_Comp_m3s"]
                w.writerow(hdr)
                for r in p_rows:
                    row = [
                        r["tr"], f"{r['c']:.4f}", f"{r['i_mm_h']:.3f}",
                        f"{r['q_m3s']:.4f}", f"{r['q_ls']:.2f}",
                        f"{r['q_bz_m3s']:.4f}" if r.get("q_bz_m3s") is not None else "",
                        f"{r['q_emp_m3s']:.4f}" if r.get("q_emp_m3s") is not None else "",
                        f"{r['qs_m3s_km2']:.3f}",
                    ]
                    if has_uh:
                        ur = uh_by_tr.get(r["tr"])
                        if ur:
                            row += [
                                f"{ur['total_precip_mm']:.2f}", f"{ur['total_pe_mm']:.2f}",
                                f"{ur['q_scs_m3s']:.4f}", f"{ur['q_snyder_m3s']:.4f}",
                                f"{ur['q_clark_m3s']:.4f}", f"{ur['volume_hm3']:.4f}",
                            ]
                        else:
                            row += ["", "", "", "", "", ""]
                    if has_mix:
                        mr = mix_by_tr.get(r["tr"])
                        if mr:
                            row += [
                                f"{mr['q_natural_m3s']:.4f}",
                                f"{mr['q_urban_m3s']:.4f}",
                                f"{mr['q_composite_m3s']:.4f}",
                            ]
                        else:
                            row += ["", "", ""]
                    if has_sec:
                        sr = s_by_tr.get(r["tr"])
                        row += [f"{sr['i_mm_h']:.3f}", f"{sr['q_m3s']:.4f}"] if sr else ["", ""]
                    w.writerow(row)
            QMessageBox.information(self, "HydroTorrens", f"Caudales de diseño exportados a:\n{path}")
        except Exception as err:
            QMessageBox.warning(self, "HydroTorrens", f"No se pudo exportar el CSV:\n{err}")

    def _on_export_hydrographs_csv(self):
        """Exporta las series temporales completas Q(t) por Tr listas para HEC-RAS / Iber / Delft3D."""
        uh = (self._last_result or {}).get("unit_hydrographs") or {}
        by_tr = uh.get("hydrographs_by_tr") or {}
        if not by_tr:
            return
        tr_sel = str(self.cbo_chart_tr.currentData() or 100)
        entry = by_tr.get(tr_sel) or next(iter(by_tr.values()))
        mix = uh.get("mixed_composite") or {}
        m_entry = (mix.get("hydrographs_by_tr") or {}).get(str(entry["tr"])) if mix.get("enabled") else None
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Exportar Hidrograma Q(t) para HEC-RAS / Iber",
            f"hidrograma_Tr{entry['tr']}.csv",
            "CSV (*.csv)",
        )
        if not path:
            return
        try:
            import numpy as np
            h_scs = entry["scs_uh"]
            h_sny = entry["snyder_uh"]
            h_clk = entry["clark_uh"]
            dt_m = float(uh.get("dt_min", 10.0))
            n_max = max(len(h_scs["q_m3s"]), len(h_sny["q_m3s"]), len(h_clk["q_m3s"]))
            t_grid = [i * dt_m for i in range(n_max)]
            if m_entry:
                mt = np.asarray(m_entry["times_min"], dtype=float)
                mn = np.interp(t_grid, mt, m_entry["q_natural_m3s"], left=0.0, right=0.0)
                mu = np.interp(t_grid, mt, m_entry["q_urban_m3s"], left=0.0, right=0.0)
                mtot = np.interp(t_grid, mt, m_entry["q_total_m3s"], left=0.0, right=0.0)
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                hdr = ["Tiempo_min", "Tiempo_h", "Q_HU_Clark_m3s", "Q_HU_Snyder_m3s", "Q_HU_SCS_m3s"]
                if m_entry:
                    hdr += ["Q_Mixto_Natural_m3s", "Q_Mixto_Urbano_m3s", "Q_Mixto_Total_m3s"]
                w.writerow(hdr)
                for i, t_m in enumerate(t_grid):
                    row = [
                        f"{t_m:.2f}",
                        f"{t_m / 60.0:.4f}",
                        f"{h_clk['q_m3s'][i]:.4f}" if i < len(h_clk["q_m3s"]) else "0.0000",
                        f"{h_sny['q_m3s'][i]:.4f}" if i < len(h_sny["q_m3s"]) else "0.0000",
                        f"{h_scs['q_m3s'][i]:.4f}" if i < len(h_scs["q_m3s"]) else "0.0000",
                    ]
                    if m_entry:
                        row += [f"{float(mn[i]):.4f}", f"{float(mu[i]):.4f}", f"{float(mtot[i]):.4f}"]
                    w.writerow(row)
            QMessageBox.information(
                self, "HydroTorrens",
                f"Hidrograma Q(t) (Tr = {entry['tr']} años) exportado para HEC-RAS / Iber a:\n{path}"
            )
        except Exception as err:
            QMessageBox.warning(self, "HydroTorrens", f"No se pudo exportar el hidrograma CSV:\n{err}")

    def set_map_context_provider(self, provider, log_callback=None) -> None:
        self._map_context_provider = provider
        self._map_log_callback = log_callback

    def _on_export_html(self):
        if not self._last_result:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar Informe de Caudales de Diseño", "reporte_caudales_diseno.html", "HTML (*.html)"
        )
        if not path:
            return
        try:
            import os

            map_figures = None
            provider = getattr(self, "_map_context_provider", None)
            if callable(provider):
                ctx = provider()
                prefs = get_saved_map_prefs()
                if ctx and prefs.get("include_maps", True):
                    plates_dir = os.path.join(os.path.dirname(path), "mapas") if prefs.get("export_400dpi", True) else None
                    map_figures = ReportMapGenerator.build_rational_maps(
                        ctx,
                        self._last_result,
                        style_key=prefs["style"],
                        plates_dir=plates_dir,
                        export_400dpi=prefs.get("export_400dpi", True),
                        log_callback=getattr(self, "_map_log_callback", None),
                    )
            RationalReportBuilder.write_report(
                path,
                self._last_result,
                basin_name=self._basin_name,
                map_figures=map_figures,
            )
            extra = ""
            if map_figures and any(m.get("png_400") for m in map_figures.values()):
                extra = f"\n\nLáminas 400 DPI (PNG/PDF) guardadas en:\n{os.path.join(os.path.dirname(path), 'mapas')}"
            QMessageBox.information(self, "HydroTorrens", f"Informe HTML exportado a:\n{path}{extra}")
        except Exception as err:
            QMessageBox.warning(self, "HydroTorrens", f"No se pudo generar el informe HTML:\n{err}")
