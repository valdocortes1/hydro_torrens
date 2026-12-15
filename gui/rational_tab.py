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

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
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
    QSplitter,
    QTabWidget,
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
from .theme import apply_hydro_theme, fit_dialog_to_screen, wrap_in_scroll_area
from ..core.subdivision_diagnostic import SubdivisionDiagnosticEngine
from ..core.unit_hydrographs import AMC_OPTIONS, PRF_PRESETS, recommend_runoff_methods


class RationalTab(QWidget):
    """Pestaña 6: Caudales de Diseño (Métodos Directos + Hidrogramas Unitarios + Semi-distribuido)."""

    run_requested = pyqtSignal()
    delineate_subbasins_requested = pyqtSignal(dict)
    pick_subbasin_point_requested = pyqtSignal()
    export_hechms_requested = pyqtSignal()
    semidist_topology_edited = pyqtSignal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._is_running = False
        self._ready = False
        self._basin_name = "Cuenca"
        self._last_result = None
        self._last_rec = None
        self._last_subdiv_diag = None
        self._sd_user_points: list[tuple[float, float]] = []
        self._sd_topology: dict | None = None
        self._synced_morpho_sig: tuple | None = None
        self._synced_cn_sig: tuple | None = None
        self._force_sync_morpho: bool = False
        self._force_sync_cn: bool = False
        self._build_ui()

    def _build_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        h_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        h_splitter.setChildrenCollapsible(False)
        layout.addWidget(h_splitter)

        left_pane = QWidget(h_splitter)
        left_col = QVBoxLayout(left_pane)
        left_col.setContentsMargins(0, 0, 4, 0)

        self.lbl_prereq = QLabel(
            "Para calcular Caudales de Diseño completa: Cuenca (Paso 2), "
            "Cobertura con CN y C (Paso 3), Morfometría (Paso 4) y Curvas IDF (Paso 5)."
        )
        self.lbl_prereq.setWordWrap(True)
        self.lbl_prereq.setStyleSheet(
            "background-color: #fff3cd; color: #664d03; padding: 6px; border-radius: 4px;"
        )
        left_col.addWidget(self.lbl_prereq)

        # Divisor vertical arrastrable entre Parámetros (scrollable) y Pestañas de Resultados
        v_splitter = QSplitter(Qt.Orientation.Vertical, left_pane)
        v_splitter.setChildrenCollapsible(False)

        # Panel scrollable compacto para los grupos de parámetros (sin tope rígido en pantallas grandes)
        params_container = QWidget(v_splitter)
        params_vbox = QVBoxLayout(params_container)
        params_vbox.setContentsMargins(2, 2, 4, 2)
        params_vbox.setSpacing(6)

        # --- Bloque 1: Parámetros generales y métodos directos ---
        group_params = QGroupBox(
            "1. Parámetros Generales y Métodos Directos (Racional / Bürkli-Z. / Empírico)",
            params_container,
        )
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
        self.cbo_c_mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cbo_c_mode.setMinimumContentsLength(22)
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
        self.cbo_idf_primary.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cbo_idf_primary.setMinimumContentsLength(22)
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

        # --- Bloque 3: Modo Semi-distribuido (Estilo HEC-HMS Ligero — Opcional) ---
        group_sd = QGroupBox("3. Modo Semi-distribuido (Estilo HEC-HMS Ligero — Opcional)")
        form_sd = QFormLayout(group_sd)
        form_sd.setVerticalSpacing(4)

        self.chk_enable_semidist = QCheckBox(
            "Activar Modo Semi-distribuido (Subcuencas + Tránsito Muskingum-Cunge / Lag)",
            self,
        )
        self.chk_enable_semidist.setChecked(False)
        form_sd.addRow(self.chk_enable_semidist)

        self.w_semidist_cfg = QWidget(self)
        sd_lay = QVBoxLayout(self.w_semidist_cfg)
        sd_lay.setContentsMargins(0, 0, 0, 0)
        sd_lay.setSpacing(4)

        sd_r1 = QHBoxLayout()
        self.cbo_sd_mode = QComboBox(self.w_semidist_cfg)
        self.cbo_sd_mode.addItem("Automática por confluencias (D8)", "auto")
        self.cbo_sd_mode.addItem("Puntos de control clicados en mapa QGIS", "manual_points")
        self.spn_sd_target_n = QSpinBox(self.w_semidist_cfg)
        self.spn_sd_target_n.setRange(2, 10)
        self.spn_sd_target_n.setValue(4)
        self.spn_sd_target_n.setSuffix(" subc.")
        sd_r1.addWidget(QLabel("División:"))
        sd_r1.addWidget(self.cbo_sd_mode, stretch=1)
        sd_r1.addWidget(self.spn_sd_target_n)
        sd_lay.addLayout(sd_r1)

        self.w_sd_manual_pts = QWidget(self.w_semidist_cfg)
        sd_pts_lay = QHBoxLayout(self.w_sd_manual_pts)
        sd_pts_lay.setContentsMargins(0, 0, 0, 0)
        self.btn_sd_pick_point = QPushButton("+ Clicar punto en mapa", self.w_sd_manual_pts)
        self.btn_sd_clear_points = QPushButton("Limpiar", self.w_sd_manual_pts)
        self.lbl_sd_points = QLabel("0 puntos marcados")
        self.lbl_sd_points.setStyleSheet("color: #475569; font-size: 10px;")
        sd_pts_lay.addWidget(self.btn_sd_pick_point)
        sd_pts_lay.addWidget(self.btn_sd_clear_points)
        sd_pts_lay.addWidget(self.lbl_sd_points, stretch=1)
        self.w_sd_manual_pts.setVisible(False)
        sd_lay.addWidget(self.w_sd_manual_pts)

        sd_r2 = QHBoxLayout()
        self.cbo_sd_routing = QComboBox(self.w_semidist_cfg)
        self.cbo_sd_routing.addItem("Muskingum-Cunge (difusivo, Manning n)", "muskingum_cunge")
        self.cbo_sd_routing.addItem("Lag / Traslación pura", "lag")
        self.cbo_sd_uh_method = QComboBox(self.w_semidist_cfg)
        self.cbo_sd_uh_method.addItem("Adaptativo por subcuenca (Auto)", "auto")
        self.cbo_sd_uh_method.addItem("HU SCS (uniforme)", "scs")
        self.cbo_sd_uh_method.addItem("HU Clark (uniforme)", "clark")
        self.cbo_sd_uh_method.addItem("HU Snyder (uniforme)", "snyder")
        sd_r2.addWidget(QLabel("Tránsito:"))
        sd_r2.addWidget(self.cbo_sd_routing, stretch=1)
        sd_r2.addWidget(QLabel("HU:"))
        sd_r2.addWidget(self.cbo_sd_uh_method)
        sd_lay.addLayout(sd_r2)

        sd_r3 = QHBoxLayout()
        self.btn_sd_delineate = QPushButton("1. Delimitar Subcuencas", self.w_semidist_cfg)
        self.btn_sd_edit_params = QPushButton("Editar parámetros…", self.w_semidist_cfg)
        self.btn_sd_edit_params.setEnabled(False)
        self.btn_sd_export_hechms = QPushButton("Exportar HEC-HMS (.basin)", self.w_semidist_cfg)
        self.btn_sd_export_hechms.setEnabled(False)
        sd_r3.addWidget(self.btn_sd_delineate)
        sd_r3.addWidget(self.btn_sd_edit_params)
        sd_r3.addWidget(self.btn_sd_export_hechms)
        sd_lay.addLayout(sd_r3)

        self.lbl_sd_topology_info = QLabel(
            "Pulsa «1. Delimitar Subcuencas» para particionar la cuenca y luego «Calcular Caudales de Diseño»."
        )
        self.lbl_sd_topology_info.setWordWrap(True)
        self.lbl_sd_topology_info.setStyleSheet("color: #475569; font-size: 10px;")
        sd_lay.addWidget(self.lbl_sd_topology_info)

        self.w_semidist_cfg.setVisible(False)
        form_sd.addRow(self.w_semidist_cfg)
        params_vbox.addWidget(group_sd)

        params_scroll = wrap_in_scroll_area(params_container, v_splitter)
        params_scroll.setMinimumHeight(140)
        v_splitter.addWidget(params_scroll)

        # Pestañas de resultados: (1) Caudales en Cierre | (2) Subcuencas y Nodos (Semi-distribuido)
        self.results_tabs = QTabWidget(self)

        tab_outlet = QWidget(self.results_tabs)
        lay_outlet = QVBoxLayout(tab_outlet)
        lay_outlet.setContentsMargins(2, 4, 2, 2)
        lay_outlet.setSpacing(4)

        # Tabla unificada con encabezados legibles en 2 líneas (cero recortes)
        self.table_discharges = QTableWidget(tab_outlet)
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
        lay_outlet.addWidget(self.table_discharges, stretch=1)
        self.results_tabs.addTab(tab_outlet, "Caudales de diseño (Cierre)")

        tab_subs = QWidget(self.results_tabs)
        lay_subs = QVBoxLayout(tab_subs)
        lay_subs.setContentsMargins(4, 4, 4, 4)
        lay_subs.setSpacing(4)

        sd_hdr_row = QHBoxLayout()
        self.lbl_sd_results_summary = QLabel(
            "Activa el Modo Semi-distribuido, delimita subcuencas y pulsa «Calcular Caudales de Diseño» "
            "para ver aquí los parámetros locales, HU asignado, estaciones y caudales por subcuenca y nodo."
        )
        self.lbl_sd_results_summary.setWordWrap(True)
        self.lbl_sd_results_summary.setStyleSheet(
            "background-color: #f8fafc; color: #334155; padding: 5px 7px; border-radius: 4px; font-size: 10px;"
        )
        self.btn_export_sd_csv = QPushButton("CSV Subcuencas", tab_subs)
        self.btn_export_sd_csv.setEnabled(False)
        self.btn_export_sd_csv.clicked.connect(self._on_export_sd_csv)
        sd_hdr_row.addWidget(self.lbl_sd_results_summary, stretch=1)
        sd_hdr_row.addWidget(self.btn_export_sd_csv)
        lay_subs.addLayout(sd_hdr_row)

        self.table_sd_subbasins = QTableWidget(tab_subs)
        self.table_sd_subbasins.setColumnCount(13)
        self.table_sd_subbasins.setHorizontalHeaderLabels([
            "Sub.", "Salida", "Área\n(km²)", "%", "Pend.\n(%)", "Tc\n(min)",
            "CN", "HU / PRF", "Estaciones\n(pesos)", "f_P",
            "Q10\n(m³/s)", "Q100\n(m³/s)", "qs100\n(m³/s/km²)"
        ])
        self.table_sd_subbasins.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table_sd_subbasins.verticalHeader().setVisible(False)
        self.table_sd_subbasins.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table_sd_subbasins.setAlternatingRowColors(True)
        lay_subs.addWidget(self.table_sd_subbasins, stretch=3)

        lbl_j = QLabel("<b>Caudales transitados en confluencias y salida (DAG):</b>", tab_subs)
        lbl_j.setStyleSheet("font-size: 10.5px; color: #0e2841;")
        lay_subs.addWidget(lbl_j)

        self.table_sd_junctions = QTableWidget(tab_subs)
        self.table_sd_junctions.setColumnCount(7)
        self.table_sd_junctions.setHorizontalHeaderLabels([
            "Nodo", "Rol", "Q2\n(m³/s)", "Q10\n(m³/s)", "Q25\n(m³/s)", "Q50\n(m³/s)", "Q100\n(m³/s)"
        ])
        self.table_sd_junctions.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table_sd_junctions.verticalHeader().setVisible(False)
        self.table_sd_junctions.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table_sd_junctions.setAlternatingRowColors(True)
        lay_subs.addWidget(self.table_sd_junctions, stretch=2)

        self.results_tabs.addTab(tab_subs, "Subcuencas y Nodos")
        self.results_tabs.setMinimumHeight(150)
        v_splitter.addWidget(self.results_tabs)
        v_splitter.setSizes([270, 290])
        left_col.addWidget(v_splitter, stretch=1)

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
        self.btn_export_html.setVisible(False)
        btn_row.addWidget(self.btn_run_rational)
        btn_row.addWidget(self.btn_export_csv)
        btn_row.addWidget(self.btn_export_hydro_csv)
        btn_row.addWidget(self.btn_export_html)
        left_col.addLayout(btn_row)
        h_splitter.addWidget(left_pane)

        # Panel derecho: selector de gráficos + lienzo + dictamen/recomendación morfológica
        right_pane = QWidget(h_splitter)
        right_col = QVBoxLayout(right_pane)
        right_col.setContentsMargins(4, 0, 0, 0)
        group_chart = QGroupBox("Visualización de Caudales e Hidrogramas")
        l_chart = QVBoxLayout(group_chart)

        chart_ctrl = QHBoxLayout()
        self.cbo_chart_mode = QComboBox(self)
        self.cbo_chart_mode.addItem("Curva de Caudales Pico Qp(Tr)", "qp_curve")
        self.cbo_chart_mode.addItem("Hietograma de Diseño P(t) y Pe(t)", "hyetograph")
        self.cbo_chart_mode.addItem("Hidrogramas de Crecida Q(t) + Pe(t)", "flood_hydrograph")
        self.cbo_chart_mode.addItem("Hidrograma Compuesto Mixto (Q_nat + Q_urb)", "mixed_composite")
        self.cbo_chart_mode.addItem("Comparativa Agregado vs. Semi-distribuido Q(t)", "semi_distributed")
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

        subdiv_row = QHBoxLayout()
        subdiv_row.setSpacing(6)
        self.lbl_subdiv_banner = QLabel(
            "Diagnóstico de subdivisión (¿modelo agregado o semi-distribuido?): se evalúa automáticamente al cargar la cuenca."
        )
        self.lbl_subdiv_banner.setWordWrap(True)
        self.lbl_subdiv_banner.setStyleSheet(
            "background-color: #f1f5f9; color: #334155; padding: 7px 8px; border-radius: 4px; font-size: 10.5px;"
        )
        self.btn_subdiv_detail = QPushButton("Ver 6 criterios…", self)
        self.btn_subdiv_detail.setEnabled(False)
        self.btn_subdiv_detail.clicked.connect(self._on_show_subdivision_detail)
        subdiv_row.addWidget(self.lbl_subdiv_banner, stretch=1)
        subdiv_row.addWidget(self.btn_subdiv_detail)
        right_col.addLayout(subdiv_row)

        h_splitter.addWidget(right_pane)
        h_splitter.setSizes([640, 440])

        self.cbo_c_mode.currentIndexChanged.connect(self._sync_controls)
        self.chk_enable_uh.toggled.connect(self._sync_controls)
        self.chk_mixed_composite.toggled.connect(self._sync_controls)
        self.chk_enable_semidist.toggled.connect(self._sync_controls)
        self.cbo_sd_mode.currentIndexChanged.connect(self._sync_controls)
        self.cbo_sd_routing.currentIndexChanged.connect(self._on_sd_global_routing_changed)
        self.btn_sd_pick_point.clicked.connect(self.pick_subbasin_point_requested.emit)
        self.btn_sd_clear_points.clicked.connect(self._on_clear_sd_points)
        self.btn_sd_delineate.clicked.connect(self._on_delineate_subbasins_clicked)
        self.btn_sd_edit_params.clicked.connect(self._on_edit_sd_topology)
        self.btn_sd_export_hechms.clicked.connect(self.export_hechms_requested.emit)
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
        sd_on = self.chk_enable_semidist.isChecked()
        sd_manual = (self.cbo_sd_mode.currentData() == "manual_points")
        has_topo = bool(self._sd_topology and (self._sd_topology.get("subbasins") or []))
        self.chk_enable_semidist.setEnabled(idle)
        self.w_semidist_cfg.setVisible(sd_on)
        self.spn_sd_target_n.setVisible(not sd_manual)
        self.w_sd_manual_pts.setVisible(sd_manual)
        for w in (self.cbo_sd_mode, self.spn_sd_target_n, self.btn_sd_pick_point, self.btn_sd_clear_points, self.cbo_sd_routing, self.cbo_sd_uh_method, self.btn_sd_delineate):
            w.setEnabled(idle and sd_on and self._ready)
        self.btn_sd_edit_params.setEnabled(idle and sd_on and has_topo)
        self.btn_sd_export_hechms.setEnabled(idle and sd_on and has_topo)
        self.btn_run_rational.setEnabled(self._ready and idle)

    def _on_chart_selector_changed(self):
        self.cbo_chart_tr.setEnabled(
            self.cbo_chart_mode.currentData() in ("flood_hydrograph", "hyetograph", "mixed_composite", "semi_distributed")
        )
        self._redraw_chart()

    def add_subbasin_control_point(self, x_m: float, y_m: float):
        """Agrega un punto de control clicado en QGIS para delimitar subcuencas."""
        self._sd_user_points.append((float(x_m), float(y_m)))
        n = len(self._sd_user_points)
        self.lbl_sd_points.setText(f"{n} punto{'s' if n != 1 else ''} marcado{'s' if n != 1 else ''}")

    def _on_clear_sd_points(self):
        self._sd_user_points = []
        self.lbl_sd_points.setText("0 puntos marcados")

    def _on_sd_global_routing_changed(self):
        if not self._sd_topology:
            return
        meth = str(self.cbo_sd_routing.currentData() or "muskingum_cunge")
        for r in (self._sd_topology.get("reaches") or []):
            r["method"] = meth
        self.semidist_topology_edited.emit(dict(self._sd_topology))

    def _on_delineate_subbasins_clicked(self):
        mode = str(self.cbo_sd_mode.currentData() or "auto")
        if mode == "manual_points" and not self._sd_user_points:
            QMessageBox.information(
                self,
                "HydroTorrens",
                "Marca al menos 1 punto de control/confluencia en el mapa con «+ Clicar punto en mapa» "
                "antes de delimitar las subcuencas.",
            )
            return
        self.delineate_subbasins_requested.emit({
            "mode": mode,
            "target_subbasins": int(self.spn_sd_target_n.value()),
            "user_points_xy": list(self._sd_user_points),
            "routing_method": str(self.cbo_sd_routing.currentData() or "muskingum_cunge"),
        })

    def set_semidist_topology(self, topology: dict | None):
        """Carga/actualiza la topología semi-distribuida (subcuencas + tramos)."""
        self._sd_topology = topology if (topology and (topology.get("subbasins") or [])) else None
        if self._sd_topology:
            n_sub = len(self._sd_topology.get("subbasins") or [])
            n_rch = len(self._sd_topology.get("reaches") or [])
            tot_a = float(self._sd_topology.get("total_area_km2", 0.0))
            chain = " · ".join(
                f"{r['from_node']}→{r['to_node']} ({r['length_m']:.0f} m)"
                for r in (self._sd_topology.get("reaches") or [])[:4]
            )
            self.lbl_sd_topology_info.setStyleSheet("color: #166534; font-size: 10px; font-weight: 600;")
            self.lbl_sd_topology_info.setText(
                f"✓ Topología lista: {n_sub} subcuencas ({tot_a:.2f} km²), {n_rch} tramos. {chain}"
            )
        else:
            self.lbl_sd_topology_info.setStyleSheet("color: #475569; font-size: 10px;")
            self.lbl_sd_topology_info.setText(
                "Pulsa «1. Delimitar Subcuencas» para particionar la cuenca y luego «Calcular Caudales de Diseño»."
            )
        self._sync_controls()

    def _on_edit_sd_topology(self):
        """Diálogo limpio para editar Tc, CN, factor de lluvia por subcuenca y n, b, z por tramo."""
        if not self._sd_topology:
            return
        subs = self._sd_topology.get("subbasins") or []
        rchs = self._sd_topology.get("reaches") or []
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Parámetros Semi-distribuidos — {self._basin_name}")
        apply_hydro_theme(dlg)
        fit_dialog_to_screen(dlg, 1040, 560, min_w=700, min_h=420, allow_minmax=True)
        lay = QVBoxLayout(dlg)

        lay.addWidget(QLabel(
            "<b>Subcuencas</b> (edita Tc [min], CN [AMC-II], HU [scs / clark / snyder], "
            "PRF [284 / 484 / 600] y Factor de lluvia local):"
        ))
        t_sub = QTableWidget(len(subs), 11, dlg)
        t_sub.setHorizontalHeaderLabels([
            "ID", "Salida", "Área (km²)", "%", "Pend. (%)",
            "Tc (min) ✎", "CN ✎", "HU ✎", "PRF ✎",
            "Estaciones / Fuente", "Fac. Lluvia ✎",
        ])
        t_sub.verticalHeader().setVisible(False)
        ro = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        ed = ro | Qt.ItemFlag.ItemIsEditable
        bg_ed = QColor("#fefce8")
        for i, sb in enumerate(subs):
            st_info = f"{sb.get('stations_summary', 'Uniforme')} [{sb.get('rain_source', 'Uniforme')}]"
            vals = [
                (sb["id"], ro),
                (sb["outlet_node"], ro),
                (f"{float(sb['area_km2']):.4f}", ro),
                (f"{float(sb.get('area_pct', 0.0)):.1f}%", ro),
                (f"{float(sb.get('mean_slope_pct', 0.0)):.1f}%", ro),
                (f"{float(sb['tc_min']):.2f}", ed),
                (f"{float(sb['cn_amc2']):.1f}", ed),
                (str(sb.get("uh_method", "scs")), ed),
                (str(int(sb.get("uh_prf", 484))), ed),
                (st_info, ro),
                (f"{float(sb.get('rain_factor', 1.0)):.3f}", ed),
            ]
            for c, (txt, flg) in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setFlags(flg)
                if flg == ed:
                    it.setBackground(bg_ed)
                t_sub.setItem(i, c, it)
        t_sub.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        t_sub.horizontalHeader().setSectionResizeMode(9, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(t_sub, stretch=1)

        lay.addWidget(QLabel("<b>Tramos de Tránsito</b> (edita Manning n, Ancho b [m], Talud z [H:V] y Método [muskingum_cunge / lag]):"))
        t_rch = QTableWidget(len(rchs), 7, dlg)
        t_rch.setHorizontalHeaderLabels(["Tramo", "Conexión", "L (m)", "S (m/m)", "Manning n ✎", "Ancho b (m) ✎", "Talud z ✎"])
        t_rch.verticalHeader().setVisible(False)
        for i, r in enumerate(rchs):
            vals = [
                (r["id"], ro),
                (f"{r['from_node']} → {r['to_node']}", ro),
                (f"{float(r['length_m']):.1f}", ro),
                (f"{float(r['slope_m_m']):.5f}", ro),
                (f"{float(r.get('manning_n', 0.035)):.3f}", ed),
                (f"{float(r.get('bottom_width_m', 4.0)):.2f}", ed),
                (f"{float(r.get('side_slope_hv', 2.0)):.2f}", ed),
            ]
            for c, (txt, flg) in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setFlags(flg)
                if flg == ed:
                    it.setBackground(bg_ed)
                t_rch.setItem(i, c, it)
        t_rch.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        lay.addWidget(t_rch, stretch=1)

        btn_bar = QHBoxLayout()
        btn_ok = QPushButton("Guardar cambios", dlg)
        btn_cancel = QPushButton("Cancelar", dlg)
        btn_ok.clicked.connect(dlg.accept)
        btn_cancel.clicked.connect(dlg.reject)
        btn_bar.addStretch(1)
        btn_bar.addWidget(btn_cancel)
        btn_bar.addWidget(btn_ok)
        lay.addLayout(btn_bar)

        if dlg.exec() == QDialog.DialogCode.Accepted:
            for i, sb in enumerate(subs):
                try:
                    sb["tc_min"] = max(2.0, min(2400.0, float(t_sub.item(i, 5).text().replace(",", "."))))
                    sb["cn_amc2"] = max(30.0, min(98.0, float(t_sub.item(i, 6).text().replace(",", "."))))
                    uh_raw = str(t_sub.item(i, 7).text() or "scs").strip().lower()
                    if uh_raw in ("scs", "clark", "snyder"):
                        sb["uh_method"] = uh_raw
                    prf_new = int(round(max(200.0, min(650.0, float(t_sub.item(i, 8).text().replace(",", "."))))))
                    sb["uh_prf"] = prf_new
                    if sb["uh_method"] == "scs":
                        sb["uh_suggested_label"] = f"SCS (PRF={prf_new})"
                    elif sb["uh_method"] == "clark":
                        sb["uh_suggested_label"] = f"Clark (ρ={float(sb.get('uh_clark_r_ratio', 0.50)):.2f})"
                    else:
                        sb["uh_suggested_label"] = "Snyder"
                    old_rf = float(sb.get("rain_factor", 1.0) or 1.0)
                    new_rf = max(0.3, min(3.0, float(t_sub.item(i, 10).text().replace(",", "."))))
                    if abs(new_rf - old_rf) > 1e-4:
                        ratio_rf = new_rf / max(old_rf, 1e-6)
                        sb["rain_factor"] = round(new_rf, 4)
                        rf_map = sb.get("rain_factor_by_tr") or {}
                        if rf_map:
                            sb["rain_factor_by_tr"] = {
                                k: round(max(0.3, min(3.0, float(v) * ratio_rf)), 4)
                                for k, v in rf_map.items()
                            }
                        sb["rain_source"] = "Editado usuario"
                except (TypeError, ValueError):
                    pass
            for i, r in enumerate(rchs):
                try:
                    r["manning_n"] = max(0.012, min(0.250, float(t_rch.item(i, 4).text().replace(",", "."))))
                    r["bottom_width_m"] = max(0.3, min(500.0, float(t_rch.item(i, 5).text().replace(",", "."))))
                    r["side_slope_hv"] = max(0.0, min(15.0, float(t_rch.item(i, 6).text().replace(",", "."))))
                except (TypeError, ValueError):
                    pass
            self.set_semidist_topology(self._sd_topology)
            self.semidist_topology_edited.emit(dict(self._sd_topology))

    def set_running(self, is_running: bool):
        self._is_running = bool(is_running)
        self._sync_controls()

    def mark_upstream_dirty(self, *, morpho: bool = False, land_cover: bool = False) -> None:
        """Indica que Paso 3 o Paso 4 se re-ejecutaron para resincronizar inputs del Paso 6."""
        if morpho:
            self._force_sync_morpho = True
        if land_cover:
            self._force_sync_cn = True

    def set_context_summary(
        self,
        *,
        ready: bool,
        basin_name: str = "Cuenca",
        area_km2: float = None,
        morpho_payload: dict = None,
        runoff_c_payload: dict = None,
        cn_summary: dict = None,
        land_cover_payload: dict = None,
        freq_payload: dict = None,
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

        def _r3(val):
            try:
                return round(float(val), 3) if val is not None else None
            except (TypeError, ValueError):
                return None

        mean_slp = ((morpho_payload or {}).get("relief") or {}).get("mean_slope_percent")
        tc_block = (morpho_payload or {}).get("time_of_concentration") or {}
        tc_summ = tc_block.get("summary") or {}
        urb_hyd = (morpho_payload or {}).get("urban_hydraulics") or {}
        comb_ch = urb_hyd.get("combined_channel") or {}

        adopted_tc = None
        if tc_summ.get("adopted_source") == "mixed_parallel" and tc_summ.get("median_minutes"):
            adopted_tc = float(tc_summ["median_minutes"])
        elif tc_summ.get("urban_tc_minutes"):
            adopted_tc = float(tc_summ["urban_tc_minutes"])
        elif tc_summ.get("median_minutes"):
            adopted_tc = float(tc_summ["median_minutes"])

        urb_tc_ref = (
            float(urb_hyd.get("tc_network_only_min") or urb_hyd.get("tc_urban_min"))
            if urb_hyd.get("enabled") and (urb_hyd.get("tc_network_only_min") or urb_hyd.get("tc_urban_min"))
            else None
        )
        lag_ch_ref = float(urb_hyd.get("lag_channel_min") or 0.0) if urb_hyd.get("enabled") else None
        morpho_sig = (
            self._basin_name,
            _r3(adopted_tc),
            _r3(mean_slp),
            _r3(urb_tc_ref),
            _r3(lag_ch_ref),
        )
        has_morpho_data = any(v is not None for v in morpho_sig[1:])
        last_tc = (self._last_result or {}).get("tc_min")
        last_slp = (self._last_result or {}).get("mean_slope_pct")
        stale_morpho_vs_result = (
            self._synced_morpho_sig is None
            and has_morpho_data
            and (
                (adopted_tc is not None and (last_tc is None or abs(float(last_tc) - adopted_tc) > 0.05 or abs(float(self.spn_tc_min.value()) - 15.0) < 1e-6))
                or (mean_slp is not None and float(mean_slp) > 0 and (last_slp is None or abs(float(last_slp) - float(mean_slp)) > 0.05 or abs(float(self.spn_slope_pct.value()) - 10.0) < 1e-6))
            )
        )
        sync_morpho = (
            (self._last_result is None)
            or self._force_sync_morpho
            or stale_morpho_vs_result
            or (self._synced_morpho_sig is not None and has_morpho_data and morpho_sig != self._synced_morpho_sig)
        )

        if mean_slp is not None and float(mean_slp) > 0 and sync_morpho:
            self.spn_slope_pct.setValue(round(float(mean_slp), 2))
        if p10_24h_mm is not None and float(p10_24h_mm) > 0:
            self.lbl_p10_info.setText(f"P10 (24 h, Paso 5) = {float(p10_24h_mm):.2f} mm (Empírico)")
        else:
            self.lbl_p10_info.setText("P10 (24 h, Paso 5): —")

        if tc_summ.get("adopted_source") == "mixed_parallel" and tc_summ.get("median_minutes"):
            med = float(tc_summ["median_minutes"])
            urb = float(tc_summ.get("urban_tc_minutes") or med)
            lag_c = float(urb_hyd.get("lag_channel_min") or 0.0)
            self.lbl_tc_reference.setText(
                f"Referencia Paso 4 (Cuenca Mixta): Tc Natural = {med:.2f} min · "
                f"Tc Red Urbana = {urb:.2f} min · Δt cauce = {lag_c:.2f} min."
            )
            if sync_morpho:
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
            if sync_morpho:
                self.spn_tc_min.setValue(round(urb, 2))
        elif tc_summ.get("median_minutes"):
            med = float(tc_summ["median_minutes"])
            mn = float(tc_summ.get("min_minutes", med))
            mx = float(tc_summ.get("max_minutes", med))
            self.lbl_tc_reference.setText(
                f"Referencia Paso 4: Mediana = {med:.2f} min · Rango = {mn:.1f}–{mx:.1f} min. "
                "Ajusta Tc de diseño arriba según tu criterio."
            )
            if sync_morpho:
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
        split = (cn_summary.get("urban_natural_split") or {}) if has_cn else {}
        cn_sig = (
            self._basin_name,
            _r3(cn_summary.get("cn_amc2")) if has_cn else None,
            _r3(split.get("pct_urban")),
            _r3(split.get("cn_urban_amc2")),
            _r3(split.get("cn_natural_amc2")),
        )
        last_cn = ((self._last_result or {}).get("unit_hydrographs") or {}).get("cn_amc2")
        stale_cn_vs_result = (
            self._synced_cn_sig is None
            and has_cn
            and (
                last_cn is None
                or abs(float(last_cn) - float(cn_summary["cn_amc2"])) > 0.05
                or abs(float(self.spn_uh_cn.value()) - 72.0) < 1e-6
            )
        )
        sync_cn = (
            (self._last_result is None)
            or self._force_sync_cn
            or stale_cn_vs_result
            or (self._synced_cn_sig is not None and has_cn and cn_sig != self._synced_cn_sig)
        )

        if has_cn and sync_cn:
            self.spn_uh_cn.setValue(round(float(cn_summary["cn_amc2"]), 2))
            if split.get("pct_urban") is not None and 1.0 <= float(split["pct_urban"]) <= 99.0:
                self.spn_mix_urb_pct.setValue(round(float(split["pct_urban"]), 1))
            if split.get("cn_urban_amc2") is not None:
                self.spn_mix_cn_urb.setValue(round(float(split["cn_urban_amc2"]), 1))
            if split.get("cn_natural_amc2") is not None:
                self.spn_mix_cn_nat.setValue(round(float(split["cn_natural_amc2"]), 1))
        if urb_hyd.get("enabled") and (sync_morpho or sync_cn):
            u_tc = float(urb_hyd.get("tc_network_only_min") or urb_hyd.get("tc_urban_min") or 15.0)
            self.spn_mix_tc_urb.setValue(round(u_tc, 2))
            self.spn_mix_lag_ch.setValue(round(float(urb_hyd.get("lag_channel_min") or 0.0), 2))
            if split.get("is_mixed") or comb_ch.get("topology") == "parallel_mixed":
                self.chk_mixed_composite.setChecked(True)

        if has_morpho_data:
            self._synced_morpho_sig = morpho_sig
        if has_cn:
            self._synced_cn_sig = cn_sig
        self._force_sync_morpho = False
        self._force_sync_cn = False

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
            if sync_morpho:
                idx_prf = self.cbo_uh_prf.findData(int(sug["prf"]))
                if idx_prf >= 0:
                    self.cbo_uh_prf.setCurrentIndex(idx_prf)
                self.spn_uh_ct.setValue(float(sug["ct"]))
                self.spn_uh_cp.setValue(float(sug["cp"]))
                if self._last_result is None:
                    self.lbl_domain_box.setStyleSheet(
                        "background-color: #e0f2fe; color: #0e2841; padding: 8px; border-radius: 4px; font-size: 10.5px;"
                    )
                    self.lbl_domain_box.setText(f"Recomendación morfológica automática:\n{rec['summary_text']}")

            diag = SubdivisionDiagnosticEngine.evaluate(
                area_km2=float(area_km2),
                morpho_payload=morpho_payload,
                land_cover_payload=land_cover_payload,
                cn_summary=cn_summary,
                freq_payload=freq_payload,
                p10_24h_mm=p10_24h_mm,
            )
            self._apply_subdivision_diagnostic(diag)
        else:
            self._apply_subdivision_diagnostic(None)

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
            "enable_semidist": bool(self.chk_enable_semidist.isChecked()),
            "sd_uh_method": str(self.cbo_sd_uh_method.currentData() or "scs"),
            "sd_routing_method": str(self.cbo_sd_routing.currentData() or "muskingum_cunge"),
            "sd_topology": self._sd_topology,
        }

    def _apply_subdivision_diagnostic(self, diag: dict | None):
        """Actualiza el semáforo de discretización (agregado vs. subcuencas)."""
        self._last_subdiv_diag = diag if (diag and diag.get("enabled")) else None
        if not self._last_subdiv_diag:
            self.lbl_subdiv_banner.setStyleSheet(
                "background-color: #f1f5f9; color: #334155; padding: 7px 8px; border-radius: 4px; font-size: 10.5px;"
            )
            self.lbl_subdiv_banner.setText(
                "Diagnóstico de subdivisión: se evalúa automáticamente al cargar la cuenca."
            )
            self.btn_subdiv_detail.setEnabled(False)
            return

        code = str(diag.get("verdict_code") or "AGREGADO_ADECUADO")
        if code == "SUBDIVISION_FUERTE":
            style = "background-color: #fee2e2; color: #991b1b; padding: 7px 8px; border-radius: 4px; font-size: 10.5px;"
        elif code == "SUBDIVISION_RECOMENDADA":
            style = "background-color: #fef3c7; color: #92400e; padding: 7px 8px; border-radius: 4px; font-size: 10.5px;"
        else:
            style = "background-color: #dcfce7; color: #166534; padding: 7px 8px; border-radius: 4px; font-size: 10.5px;"

        self.lbl_subdiv_banner.setStyleSheet(style)
        cnts = diag.get("counts") or {}
        jb = (diag.get("jensen_metrics") or {}).get("jensen_bias_pct")
        j_txt = f" | Sesgo Jensen CN: +{float(jb):.1f}%" if jb is not None else ""
        self.lbl_subdiv_banner.setText(
            f"Diagnóstico de subdivisión ({diag.get('score', 0)}/{diag.get('max_score', 12)}): "
            f"{diag.get('verdict_label', '')} · Sugerencia: {diag.get('suggested_subbasins', '1 cuenca')} "
            f"({cnts.get('subdivide', 0)} críticos, {cnts.get('review', 0)} alerta{j_txt})."
        )
        self.btn_subdiv_detail.setEnabled(True)

    def _on_show_subdivision_detail(self):
        """Muestra el detalle completo de los 6 criterios cuantitativos y disparadores manuales."""
        diag = self._last_subdiv_diag
        if not diag:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Diagnóstico de Subdivisión de Cuenca — {self._basin_name}")
        apply_hydro_theme(dlg)
        fit_dialog_to_screen(dlg, 880, 500, min_w=620, min_h=380, allow_minmax=True)
        lay = QVBoxLayout(dlg)

        hdr = QLabel(
            f"<b>{diag.get('verdict_label', '')}</b> "
            f"(Puntaje: {diag.get('score', 0)}/{diag.get('max_score', 12)} · "
            f"Sugerencia parsimoniosa: {diag.get('suggested_subbasins', '')})<br>"
            f"{diag.get('summary_text', '')}"
        )
        hdr.setWordWrap(True)
        hdr.setStyleSheet(
            "background-color: #f8fafc; color: #0f172a; padding: 10px; "
            "border: 1px solid #cbd5e1; border-radius: 4px; font-size: 11px;"
        )
        lay.addWidget(hdr)

        criteria = diag.get("criteria") or []
        tbl = QTableWidget(len(criteria), 4, dlg)
        tbl.setHorizontalHeaderLabels(["Criterio hidrológico", "Estado", "Indicador medido", "Interpretación física y referencia"])
        tbl.verticalHeader().setVisible(False)
        tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        tbl.setWordWrap(True)

        bold_f = QFont()
        bold_f.setBold(True)
        st_colors = {
            "OK": (QColor("#dcfce7"), QColor("#166534")),
            "REVISAR": (QColor("#fef3c7"), QColor("#92400e")),
            "SUBDIVIDIR": (QColor("#fee2e2"), QColor("#991b1b")),
        }

        for r_idx, c in enumerate(criteria):
            st_val = str(c.get("status") or "OK")
            it_t = QTableWidgetItem(str(c.get("title", "")))
            it_s = QTableWidgetItem(st_val)
            it_s.setFont(bold_f)
            it_s.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            bg, fg = st_colors.get(st_val, (QColor("#f1f5f9"), QColor("#334155")))
            it_s.setBackground(bg)
            it_s.setForeground(fg)
            it_m = QTableWidgetItem(str(c.get("metric", "")))
            it_d = QTableWidgetItem(f"{c.get('detail', '')} [{c.get('reference', '')}]")
            tbl.setItem(r_idx, 0, it_t)
            tbl.setItem(r_idx, 1, it_s)
            tbl.setItem(r_idx, 2, it_m)
            tbl.setItem(r_idx, 3, it_d)

        tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        tbl.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        tbl.resizeRowsToContents()
        lay.addWidget(tbl, stretch=1)

        manual_lines = "".join(f"<li>{m}</li>" for m in (diag.get("manual_triggers") or []))
        foot = QLabel(
            "<b>Disparadores adicionales de criterio del especialista (siempre obligan a subdividir):</b>"
            f"<ul>{manual_lines}</ul>"
        )
        foot.setWordWrap(True)
        foot.setStyleSheet("color: #334155; font-size: 10.5px;")
        lay.addWidget(foot)

        btn_close = QPushButton("Cerrar", dlg)
        btn_close.clicked.connect(dlg.accept)
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)
        dlg.exec()

    def clear_results(self):
        self._last_result = None
        self._synced_morpho_sig = None
        self._synced_cn_sig = None
        self._force_sync_morpho = False
        self._force_sync_cn = False
        self.table_discharges.setRowCount(0)
        self.table_sd_subbasins.setRowCount(0)
        self.table_sd_junctions.setRowCount(0)
        self.results_tabs.setTabText(1, "Subcuencas y Nodos")
        self.lbl_sd_results_summary.setText(
            "Activa el Modo Semi-distribuido, delimita subcuencas y pulsa «Calcular Caudales de Diseño» "
            "para ver aquí los parámetros locales, HU asignado, estaciones y caudales por subcuenca y nodo."
        )
        self.btn_export_sd_csv.setEnabled(False)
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
        # Restaurar en los controles los parámetros usados en este resultado guardado
        # (evita que al reabrir un estudio aparezcan los valores de fábrica 15 min / 10 % / CN 72).
        if result.get("tc_min") is not None and float(result["tc_min"]) > 0:
            self.spn_tc_min.blockSignals(True)
            self.spn_tc_min.setValue(round(float(result["tc_min"]), 2))
            self.spn_tc_min.blockSignals(False)
        if result.get("tc_note"):
            self.txt_tc_note.setText(str(result["tc_note"]))
        if result.get("mean_slope_pct") is not None and float(result["mean_slope_pct"]) > 0:
            self.spn_slope_pct.blockSignals(True)
            self.spn_slope_pct.setValue(round(float(result["mean_slope_pct"]), 2))
            self.spn_slope_pct.blockSignals(False)
        uh_saved = result.get("unit_hydrographs") or {}
        if uh_saved.get("enabled"):
            if uh_saved.get("cn_amc2") is not None:
                self.spn_uh_cn.blockSignals(True)
                self.spn_uh_cn.setValue(round(float(uh_saved["cn_amc2"]), 2))
                self.spn_uh_cn.blockSignals(False)
            if uh_saved.get("amc"):
                idx_amc = self.cbo_uh_amc.findData(str(uh_saved["amc"]))
                if idx_amc >= 0:
                    self.cbo_uh_amc.setCurrentIndex(idx_amc)
            if uh_saved.get("ia_ratio") is not None:
                idx_ia = self.cbo_uh_ia.findData(float(uh_saved["ia_ratio"]))
                if idx_ia >= 0:
                    self.cbo_uh_ia.setCurrentIndex(idx_ia)
            u_sub = uh_saved.get("unit_hydrographs") or {}
            prf_val = (u_sub.get("scs_uh") or {}).get("prf")
            if prf_val is not None:
                idx_prf = self.cbo_uh_prf.findData(int(prf_val))
                if idx_prf >= 0:
                    self.cbo_uh_prf.setCurrentIndex(idx_prf)
            sny_sub = u_sub.get("snyder_uh") or {}
            if sny_sub.get("ct") is not None:
                self.spn_uh_ct.setValue(float(sny_sub["ct"]))
            if sny_sub.get("cp") is not None:
                self.spn_uh_cp.setValue(float(sny_sub["cp"]))
        if result.get("subdivision_diagnostic"):
            self._apply_subdivision_diagnostic(result["subdivision_diagnostic"])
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
        sd_res = result.get("semi_distributed") or {}
        has_sd = bool(sd_res.get("enabled") and sd_res.get("peak_rows"))
        sd_by_tr = {r["tr"]: r for r in (sd_res.get("peak_rows") or [])}
        if has_sd and sd_res.get("topology"):
            self.set_semidist_topology(sd_res["topology"])

        headers = ["Tr\n(años)", "C(Tr)", "i\n(mm/h)", "Q Racional\n(m³/s)"]
        if has_uh:
            prf_lbl = (uh.get("unit_hydrographs") or {}).get("scs_uh", {}).get("prf", 484)
            headers += [f"HU SCS\nPRF={prf_lbl}", "HU Snyder\n(m³/s)", "HU Clark\n(m³/s)", "Vol.\n(hm³)"]
        if has_mix:
            headers.append("Q Mixto\n(m³/s)")
        if has_sd:
            headers.append("Q Semi-dist.\n(m³/s)")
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
            if has_sd:
                sr_sd = sd_by_tr.get(r["tr"])
                vals.append(f"{sr_sd['q_semi_m3s']:.2f}" if sr_sd else "—")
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

        # Poblar pestaña 2: Resultados por Subcuenca y Nodos (Semi-distribuido)
        self._populate_semidist_results_tab(sd_res if has_sd else None)

        self._redraw_chart()
        self.btn_export_csv.setEnabled(bool(p_rows))
        self.btn_export_hydro_csv.setEnabled(has_uh)
        self.btn_export_html.setEnabled(bool(p_rows))

    def _populate_semidist_results_tab(self, sd_res: dict | None):
        """Rellena la pestaña dedicada de resultados por subcuenca y nodos transitados."""
        self.table_sd_subbasins.setRowCount(0)
        self.table_sd_junctions.setRowCount(0)
        if not sd_res or not sd_res.get("enabled"):
            self.results_tabs.setTabText(1, "Subcuencas y Nodos")
            self.lbl_sd_results_summary.setText(
                "Modo Semi-distribuido no ejecutado en esta corrida. Activa el bloque 3, "
                "delimita las subcuencas y ejecuta «Calcular Caudales de Diseño»."
            )
            self.lbl_sd_results_summary.setStyleSheet(
                "background-color: #f8fafc; color: #475569; padding: 5px 7px; border-radius: 4px; font-size: 10px;"
            )
            self.btn_export_sd_csv.setEnabled(False)
            return

        topo = sd_res.get("topology") or {}
        subs = topo.get("subbasins") or []
        juncs = topo.get("junctions") or []
        pk_by_tr = {int(r["tr"]): r for r in (sd_res.get("peak_rows") or [])}
        uh_used = sd_res.get("uh_used_by_sub") or {}
        sub_q10 = (pk_by_tr.get(10) or {}).get("subbasin_peaks_m3s") or {}
        sub_q100 = (pk_by_tr.get(100) or {}).get("subbasin_peaks_m3s") or {}
        sd100 = pk_by_tr.get(100) or {}

        n_s = len(subs)
        self.results_tabs.setTabText(1, f"Subcuencas y Nodos ({n_s})")
        uh_mode_lbl = (
            "HU Adaptativo por subcuenca"
            if str(sd_res.get("uh_method", "auto")).lower() == "auto"
            else f"HU {str(sd_res.get('uh_method', 'scs')).upper()} uniforme"
        )
        rain_srcs = sorted({str(sb.get("rain_source") or "Uniforme") for sb in subs})
        q100_v = sd100.get("q_semi_m3s")
        dp100 = sd100.get("delta_vs_lumped_pct")
        dp_txt = f" ({float(dp100):+.1f}% vs. agregado)" if dp100 is not None else ""
        q100_txt = f" · Q100 Cierre = {float(q100_v):.2f} m³/s{dp_txt}" if q100_v is not None else ""
        self.lbl_sd_results_summary.setText(
            f"✓ {n_s} subcuencas · {uh_mode_lbl} · Lluvia: {', '.join(rain_srcs)}{q100_txt}"
        )
        self.lbl_sd_results_summary.setStyleSheet(
            "background-color: #ecfdf5; color: #166534; padding: 5px 7px; border-radius: 4px; "
            "font-size: 10px; font-weight: 600;"
        )

        for sb in subs:
            row = self.table_sd_subbasins.rowCount()
            self.table_sd_subbasins.insertRow(row)
            sid = sb["id"]
            a_i = float(sb.get("area_km2", 0.0))
            q10_i = sub_q10.get(sid)
            q100_i = sub_q100.get(sid)
            qs100_i = (float(q100_i) / a_i) if (q100_i is not None and a_i > 1e-6) else None
            hu_txt = str(uh_used.get(sid) or sb.get("uh_suggested_label") or f"SCS (PRF={sb.get('uh_prf', 484)})")
            vals = [
                sid,
                str(sb.get("outlet_node", "")),
                f"{a_i:.4f}",
                f"{float(sb.get('area_pct', 0.0)):.1f}%",
                f"{float(sb.get('mean_slope_pct', 0.0)):.1f}%",
                f"{float(sb.get('tc_min', 0.0)):.1f}",
                f"{float(sb.get('cn_amc2', 0.0)):.1f}",
                hu_txt,
                str(sb.get("stations_summary") or sb.get("rain_source") or "Uniforme"),
                f"{float(sb.get('rain_factor', 1.0)):.3f}",
                f"{float(q10_i):.2f}" if q10_i is not None else "—",
                f"{float(q100_i):.2f}" if q100_i is not None else "—",
                f"{qs100_i:.2f}" if qs100_i is not None else "—",
            ]
            for c, txt in enumerate(vals):
                self.table_sd_subbasins.setItem(row, c, QTableWidgetItem(txt))

        j_trs = (2, 10, 25, 50, 100)
        for j in juncs:
            jid = j["id"]
            row = self.table_sd_junctions.rowCount()
            self.table_sd_junctions.insertRow(row)
            role_txt = "Salida (Cierre)" if j.get("is_outlet") else "Confluencia"
            vals = [jid, role_txt]
            for tr_v in j_trs:
                jp = ((pk_by_tr.get(tr_v) or {}).get("junction_peaks_m3s") or {}).get(jid)
                vals.append(f"{float(jp):.2f}" if jp is not None else "—")
            for c, txt in enumerate(vals):
                self.table_sd_junctions.setItem(row, c, QTableWidgetItem(txt))

        self.btn_export_sd_csv.setEnabled(bool(subs))

    def _on_export_sd_csv(self):
        """Exporta a CSV la tabla completa de subcuencas y caudales transitados en nodos."""
        if not self._last_result:
            return
        sd_res = self._last_result.get("semi_distributed") or {}
        if not sd_res.get("enabled"):
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Exportar Resultados por Subcuenca y Nodos",
            "caudales_subcuencas_nodos.csv",
            "CSV (*.csv)",
        )
        if not path:
            return
        try:
            topo = sd_res.get("topology") or {}
            subs = topo.get("subbasins") or []
            juncs = topo.get("junctions") or []
            pk_by_tr = {int(r["tr"]): r for r in (sd_res.get("peak_rows") or [])}
            uh_used = sd_res.get("uh_used_by_sub") or {}
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow([
                    "Tipo", "ID", "Nodo_Salida", "Area_km2", "Pct_Cuenca",
                    "Pendiente_pct", "Lc_km", "Tc_min", "CN_AMC2", "Manning_n",
                    "HU_Asignado", "Estaciones_Pesos", "Fuente_Lluvia", "Factor_fP",
                    "Q2_m3s", "Q10_m3s", "Q25_m3s", "Q50_m3s", "Q100_m3s",
                ])
                for sb in subs:
                    sid = sb["id"]
                    qs = [
                        f"{float(((pk_by_tr.get(t) or {}).get('subbasin_peaks_m3s') or {}).get(sid, 0.0)):.3f}"
                        if t in pk_by_tr
                        else ""
                        for t in (2, 10, 25, 50, 100)
                    ]
                    w.writerow([
                        "Subcuenca", sid, sb.get("outlet_node", ""),
                        f"{float(sb.get('area_km2', 0.0)):.4f}",
                        f"{float(sb.get('area_pct', 0.0)):.2f}",
                        f"{float(sb.get('mean_slope_pct', 0.0)):.2f}",
                        f"{float(sb.get('lc_km', 0.0)):.3f}",
                        f"{float(sb.get('tc_min', 0.0)):.2f}",
                        f"{float(sb.get('cn_amc2', 0.0)):.2f}",
                        f"{float(sb.get('manning_n_surface', 0.05)):.3f}",
                        uh_used.get(sid) or sb.get("uh_suggested_label", ""),
                        sb.get("stations_summary", ""),
                        sb.get("rain_source", ""),
                        f"{float(sb.get('rain_factor', 1.0)):.4f}",
                        *qs,
                    ])
                for j in juncs:
                    jid = j["id"]
                    qs = [
                        f"{float(((pk_by_tr.get(t) or {}).get('junction_peaks_m3s') or {}).get(jid, 0.0)):.3f}"
                        if t in pk_by_tr
                        else ""
                        for t in (2, 10, 25, 50, 100)
                    ]
                    w.writerow([
                        "Salida" if j.get("is_outlet") else "Confluencia",
                        jid, j.get("downstream_reach") or "OUT",
                        "", "", "", "", "", "", "", "", "", "", "", *qs,
                    ])
            QMessageBox.information(self, "HydroTorrens", f"Resultados de subcuencas y nodos exportados a:\n{path}")
        except Exception as err:
            QMessageBox.warning(self, "HydroTorrens", f"No se pudo exportar CSV de subcuencas:\n{err}")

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

        if mode == "semi_distributed":
            sd_res = result.get("semi_distributed") or {}
            tr_sel = str(self.cbo_chart_tr.currentData() or 100)
            sd_entry = (sd_res.get("hydrographs_by_tr") or {}).get(tr_sel)
            ax = self.fig_q.add_subplot(111)
            if sd_res.get("enabled") and sd_entry:
                t_h = [t / 60.0 for t in sd_entry["times_min"]]
                q_sd = sd_entry["q_outlet_m3s"]
                max_q = max(max(q_sd) if q_sd else 0.0, 1e-6)
                t_cut_h = max((sd_res.get("storm_duration_min", 180.0) / 60.0) * 1.35, 2.0)
                pk_i = int(max(range(len(q_sd)), key=lambda i: q_sd[i])) if q_sd else 0
                for j in range(len(q_sd) - 1, pk_i, -1):
                    if q_sd[j] >= 0.02 * max_q:
                        t_cut_h = max(t_cut_h, t_h[j] * 1.08)
                        break

                ax.plot(t_h, q_sd, "-", color="#0072b2", linewidth=2.2, label=f"Semi-distribuido Out (Qp={max(q_sd):.2f} m³/s)")
                ax.fill_between(t_h, q_sd, alpha=0.08, color="#0072b2")
                # Superponer modelo agregado de referencia (SCS o Clark) si existe
                uh_entry = (uh.get("hydrographs_by_tr") or {}).get(tr_sel) if has_uh else None
                if uh_entry and uh_entry.get("scs_uh"):
                    h_lump = uh_entry["scs_uh"]
                    ax.plot(
                        [t / 60.0 for t in h_lump["times_min"]],
                        h_lump["q_m3s"],
                        "--",
                        color="#d55e00",
                        linewidth=1.8,
                        label=f"Agregado SCS (Qp={h_lump['q_peak_m3s']:.2f} m³/s)",
                    )
                sub_colors = ("#009e73", "#cc79a7", "#e69f00", "#56b4e9", "#64748b", "#7c3aed")
                for idx_s, (sid, sq) in enumerate((sd_entry.get("subbasins_m3s") or {}).items()):
                    ax.plot(
                        t_h,
                        sq,
                        ":",
                        color=sub_colors[idx_s % len(sub_colors)],
                        linewidth=1.15,
                        label=f"{sid} (Qp={max(sq):.1f})",
                    )
                ax.set_xlim(0.0, t_cut_h)
                ax.set_ylim(bottom=0.0)
                ax.set_xlabel("Tiempo (h)", fontsize=7.8)
                ax.set_ylabel("Caudal Q (m³/s)", fontsize=7.8)
                ax.set_title(f"Agregado vs. Semi-distribuido ({sd_res.get('n_subbasins', 0)} subc.) · Tr = {tr_sel} a", fontsize=8.3)
                ax.tick_params(labelsize=7.2)
                ax.grid(True, linestyle="--", alpha=0.3)
                ax.legend(fontsize=6.0, loc="upper right")
                ax.spines["top"].set_visible(False)
                ax.spines["right"].set_visible(False)
            else:
                ax.text(
                    0.5, 0.5,
                    "Activa «Modo Semi-distribuido», delimita subcuencas\ny presiona «Calcular Caudales de Diseño».",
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
