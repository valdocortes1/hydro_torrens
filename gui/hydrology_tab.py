# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Pestaña 5: Estaciones e Hidrología IDEAM (Soporte Qt6 / QGIS 4.2+)
 Archivo: gui/hydrology_tab.py

 Widget autocontenido montado en HydroTorrensDialog con 3 sub-pestañas
 enfocadas en estudios de PRECIPITACIÓN MÁXIMA EN 24 h (AMS_24h):
   - 5.1 Estaciones y Thiessen (Sprint 1)
   - 5.2 Series y Control de Calidad — AMS 24 h (Sprint 2)
   - 5.3 Isoyetas, Máximos (11 Distribuciones) e IDF Dual (Sprint 3)
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import csv
from typing import Optional

import numpy as np
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle

from ..core.frequency_analysis import RETURN_PERIODS, l_moment_ratio_curves
from ..core.series_gateway import SOCRATA_DATASETS, SOURCE_API_RAW
from ..core.station_catalog import (
    ALL_STATION_STATES,
    HYDROLOGICAL_CATEGORIES,
    PRECIPITATION_CATEGORIES,
    StationCatalog,
    short_entity_label,
)
from .theme import wrap_in_scroll_area


_NETWORK_PRESETS: list[tuple[str, Optional[tuple[str, ...]]]] = [
    ("Precipitación (Pluviométricas / Climatológicas)", PRECIPITATION_CATEGORIES),
    ("Hidrológicas (Limnimétricas / Limnigráficas)", HYDROLOGICAL_CATEGORIES),
    ("Todas las categorías del catálogo", None),
]

_STATE_PRESETS: list[tuple[str, tuple[str, ...]]] = [
    ("Solo estaciones Activas", ("Activa",)),
    ("Activas + En Mantenimiento", ("Activa", "En Mantenimiento")),
    ("Todas (incluye Suspendidas)", ALL_STATION_STATES),
]

_STATE_COLORS: dict[str, str] = {
    "Activa": "#10b981",
    "En Mantenimiento": "#f59e0b",
    "Suspendida": "#64748b",
}

_QC_STATUS_COLORS: dict[str, str] = {
    "APROBADO": "#10b981",
    "REVISION": "#f59e0b",
    "RECHAZADO": "#ef4444",
}


class HydrologyTab(QWidget):
    """Pestaña 5 de HydroTorrens: Estaciones IDEAM, QA/QC AMS 24 h, Isoyetas e IDF."""

    # Señales Sprint 1
    run_stations_requested = pyqtSignal()
    recompute_weights_requested = pyqtSignal(list)
    sync_catalog_requested = pyqtSignal()

    # Señales Sprint 2 (fijado a máximos de precipitación en 24 h)
    import_dhime_requested = pyqtSignal(list, str)
    fetch_api_requested = pyqtSignal(str, int, str)
    run_qc_requested = pyqtSignal(dict)

    # Señal Sprint 3 y 4
    run_frequency_idf_requested = pyqtSignal(dict)
    export_html_report_requested = pyqtSignal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._is_ready = False
        self._is_running = False
        self._updating_table = False
        self._last_payload: Optional[dict] = None
        self._last_series_meta: dict[str, dict] = {}
        self._last_qc_payload: Optional[dict] = None
        self._last_qc_reports: dict = {}
        self._last_freq_payload: Optional[dict] = None
        self._build_ui()
        self.set_ready(False)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)

        self.lbl_prereq = QLabel(self)
        self.lbl_prereq.setWordWrap(True)
        self.lbl_prereq.setStyleSheet(
            "background-color: #fff3cd; color: #664d03; padding: 6px; border-radius: 4px;"
        )
        outer.addWidget(self.lbl_prereq)

        self.subtabs = QTabWidget(self)
        self.subtab_spatial = QWidget(self)
        self.subtab_series_qc = QWidget(self)
        self.subtab_freq_idf = QWidget(self)
        self.subtabs.addTab(self.subtab_spatial, "5.1 Estaciones y Thiessen")
        self.subtabs.addTab(self.subtab_series_qc, "5.2 Depuración AMS 24 h (QA/QC)")
        self.subtabs.addTab(self.subtab_freq_idf, "5.3 Isoyetas, Máximos e IDF")
        outer.addWidget(self.subtabs, stretch=1)

        self._build_spatial_subtab()
        self._build_series_qc_subtab()
        self._build_freq_idf_subtab()

    # =====================================================================
    # SUB-PESTAÑA 5.1: ESTACIONES Y POLÍGONOS DE THIESSEN (SPRINT 1)
    # =====================================================================
    def _build_spatial_subtab(self) -> None:
        outer = QVBoxLayout(self.subtab_spatial)
        outer.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter(Qt.Orientation.Horizontal, self.subtab_spatial)
        splitter.setChildrenCollapsible(False)
        outer.addWidget(splitter)

        left_w = QWidget(splitter)
        left_col = QVBoxLayout(left_w)
        left_col.setContentsMargins(4, 4, 4, 4)

        group_params = QGroupBox("Criterios de Selección Espacial (CNE IDEAM)", self)
        form = QFormLayout(group_params)

        catalog_row = QHBoxLayout()
        self.lbl_catalog_status = QLabel("Catálogo CNE listo.", self)
        self.lbl_catalog_status.setStyleSheet("color: #334155; font-size: 10px;")
        self.lbl_catalog_status.setWordWrap(True)
        self.btn_sync_catalog = QPushButton("Actualizar Catálogo (API)", self)
        self.btn_sync_catalog.setToolTip(
            "Descarga el Catálogo Nacional de Estaciones actualizado desde "
            "Datos Abiertos Colombia (datos.gov.co, dataset hp9r-jxuu)."
        )
        catalog_row.addWidget(self.lbl_catalog_status, stretch=1)
        catalog_row.addWidget(self.btn_sync_catalog)
        form.addRow(QLabel("Catálogo CNE:"), catalog_row)

        self.cbo_entity_scope = QComboBox(self)
        self.cbo_entity_scope.addItem("Solo IDEAM (DHIME / API — Recomendado)", True)
        self.cbo_entity_scope.addItem("IDEAM + Convenios / Privadas (CAR, Cenicafé, EPM, CVC…)", False)
        self.cbo_entity_scope.setToolTip(
            "«Solo IDEAM» incluye únicamente estaciones operadas por el IDEAM (disponibles en DHIME).\n"
            "«IDEAM + Convenios / Privadas» añade redes asociadas; si alguna entidad no suministra datos "
            "al cargar CSV en 5.2, los polígonos de Thiessen se recalcularán automáticamente."
        )
        form.addRow(QLabel("Entidad:"), self.cbo_entity_scope)

        self.cbo_network = QComboBox(self)
        for label, cats in _NETWORK_PRESETS:
            self.cbo_network.addItem(label, cats)
        form.addRow(QLabel("Tipo de red:"), self.cbo_network)

        self.cbo_states = QComboBox(self)
        for label, states in _STATE_PRESETS:
            self.cbo_states.addItem(label, states)
        form.addRow(QLabel("Estado operativo:"), self.cbo_states)

        radius_row = QHBoxLayout()
        self.chk_auto_buffer = QCheckBox("Automático (max(15, 1.5·√A))", self)
        self.chk_auto_buffer.setChecked(True)
        self.spn_buffer_km = QDoubleSpinBox(self)
        self.spn_buffer_km.setRange(1.0, 150.0)
        self.spn_buffer_km.setSingleStep(5.0)
        self.spn_buffer_km.setValue(20.0)
        self.spn_buffer_km.setSuffix(" km")
        self.spn_buffer_km.setEnabled(False)
        self.chk_auto_buffer.toggled.connect(self._on_auto_buffer_toggled)
        radius_row.addWidget(self.chk_auto_buffer)
        radius_row.addWidget(self.spn_buffer_km)
        form.addRow(QLabel("Radio de influencia:"), radius_row)

        options_row = QHBoxLayout()
        self.spn_max_dz = QDoubleSpinBox(self)
        self.spn_max_dz.setRange(50.0, 3000.0)
        self.spn_max_dz.setSingleStep(50.0)
        self.spn_max_dz.setValue(500.0)
        self.spn_max_dz.setSuffix(" m")
        self.chk_only_thiessen = QCheckBox("Solo peso Thiessen > 0", self)
        self.chk_only_thiessen.setChecked(True)
        self.chk_only_automatic = QCheckBox("Solo automáticas (API)", self)
        self.chk_only_automatic.setChecked(False)
        options_row.addWidget(QLabel("Alerta ΔZ:"))
        options_row.addWidget(self.spn_max_dz)
        options_row.addWidget(self.chk_only_thiessen)
        options_row.addWidget(self.chk_only_automatic)
        form.addRow(QLabel("Filtros:"), options_row)

        left_col.addWidget(group_params)

        self.lbl_summary = QLabel("Sin evaluación de estaciones para esta cuenca.", self)
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setStyleSheet("color: #334155; font-size: 10px; padding: 2px 0;")
        left_col.addWidget(self.lbl_summary)

        self.table_stations = QTableWidget(self)
        self.table_stations.setColumnCount(11)
        self.table_stations.setHorizontalHeaderLabels([
            "Inc.", "Código", "Estación", "Entidad", "Categoría", "Estado",
            "Instalación", "Alt. (m)", "Dist. (km)", "Peso (%)", "Región / ΔZ",
        ])
        header = self.table_stations.horizontalHeader()
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table_stations.verticalHeader().setVisible(False)
        self.table_stations.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table_stations.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table_stations.setAlternatingRowColors(True)
        self.table_stations.setColumnWidth(0, 40)
        self.table_stations.setColumnWidth(1, 78)
        self.table_stations.setColumnWidth(3, 86)
        self.table_stations.setColumnWidth(5, 88)
        self.table_stations.setColumnWidth(6, 78)
        self.table_stations.setColumnWidth(7, 58)
        self.table_stations.setColumnWidth(8, 62)
        self.table_stations.setColumnWidth(9, 62)
        self.table_stations.setColumnWidth(10, 82)
        left_col.addWidget(self.table_stations, stretch=1)

        actions_row = QHBoxLayout()
        self.btn_detect = QPushButton("Detectar Estaciones y Thiessen", self)
        self.btn_detect.setObjectName("btnRun")
        self.btn_recompute = QPushButton("Recalcular Pesos", self)
        self.btn_recompute.setEnabled(False)
        self.btn_copy_codes = QPushButton("Copiar Códigos DHIME", self)
        self.btn_copy_codes.setEnabled(False)
        self.btn_export_csv = QPushButton("Exportar Catálogo CSV", self)
        self.btn_export_csv.setEnabled(False)
        actions_row.addWidget(self.btn_detect)
        actions_row.addWidget(self.btn_recompute)
        actions_row.addWidget(self.btn_copy_codes)
        actions_row.addWidget(self.btn_export_csv)
        left_col.addLayout(actions_row)

        splitter.addWidget(wrap_in_scroll_area(left_w, splitter))

        right_w = QWidget(splitter)
        right_col = QVBoxLayout(right_w)
        right_col.setContentsMargins(4, 4, 4, 4)
        group_chart = QGroupBox("Pesos de Polígonos de Thiessen (%)", self)
        chart_layout = QVBoxLayout(group_chart)
        self.fig_weights = Figure(figsize=(4.0, 3.6), tight_layout=True)
        self.canvas_weights = FigureCanvas(self.fig_weights)
        self.canvas_weights.setMinimumHeight(240)
        chart_layout.addWidget(self.canvas_weights)
        right_col.addWidget(group_chart, stretch=2)

        group_diag = QGroupBox("Diagnóstico y Advertencias", self)
        diag_layout = QVBoxLayout(group_diag)
        self.lbl_warnings = QLabel(
            "Ejecuta la detección espacial para auditar estaciones de influencia, "
            "pesos de Thiessen y consistencia altitudinal contra el MDE.",
            self,
        )
        self.lbl_warnings.setWordWrap(True)
        self.lbl_warnings.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.lbl_warnings.setStyleSheet("color: #334155; font-size: 11px;")
        diag_layout.addWidget(self.lbl_warnings)
        right_col.addWidget(group_diag, stretch=1)

        splitter.addWidget(wrap_in_scroll_area(right_w, splitter))
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        self.btn_sync_catalog.clicked.connect(self.sync_catalog_requested.emit)
        self.btn_detect.clicked.connect(self.run_stations_requested.emit)
        self.btn_recompute.clicked.connect(self._on_recompute_clicked)
        self.btn_copy_codes.clicked.connect(self._on_copy_codes_clicked)
        self.btn_export_csv.clicked.connect(self._on_export_csv_clicked)
        self.set_catalog_status()
        self._plot_weights([])

    # =====================================================================
    # SUB-PESTAÑA 5.2: DEPURACIÓN DE MÁXIMOS DE PRECIPITACIÓN 24 h (SPRINT 2)
    # =====================================================================
    def _build_series_qc_subtab(self) -> None:
        outer = QVBoxLayout(self.subtab_series_qc)
        outer.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter(Qt.Orientation.Horizontal, self.subtab_series_qc)
        splitter.setChildrenCollapsible(False)
        outer.addWidget(splitter)

        left_w = QWidget(splitter)
        left_col = QVBoxLayout(left_w)
        left_col.setContentsMargins(4, 4, 4, 4)

        group_ingest = QGroupBox("1. Ingesta de Precipitación Diaria — Máximos 24 h (AMS)", self)
        ingest_layout = QVBoxLayout(group_ingest)

        scope_lbl = QLabel(
            "Alcance activo: Precipitación máxima anual en 24 h (AMS_24h). "
            "Importa aquí los CSV/XLSX de series diarias descargados desde dhime.ideam.gov.co "
            "(con columnas Fecha y Valor; no el catálogo de estaciones de la pestaña 5.1).",
            self,
        )
        scope_lbl.setWordWrap(True)
        scope_lbl.setStyleSheet("color: #1a5fb4; font-size: 10px;")
        ingest_layout.addWidget(scope_lbl)

        dhime_row = QHBoxLayout()
        self.btn_import_dhime = QPushButton("Importar CSV / XLSX de Precipitación (DHIME)", self)
        dhime_row.addWidget(self.btn_import_dhime, stretch=1)
        ingest_layout.addLayout(dhime_row)

        api_row = QHBoxLayout()
        self.cbo_api_dataset = QComboBox(self)
        self.cbo_api_dataset.addItem(
            SOCRATA_DATASETS["precipitacion"]["label"], "precipitacion"
        )
        self.spn_api_year = QSpinBox(self)
        self.spn_api_year.setRange(1980, 2030)
        self.spn_api_year.setValue(2015)
        self.btn_fetch_api = QPushButton("Descargar API (Crudos)", self)
        api_row.addWidget(self.cbo_api_dataset, stretch=1)
        api_row.addWidget(QLabel("Desde:"))
        api_row.addWidget(self.spn_api_year)
        api_row.addWidget(self.btn_fetch_api)
        ingest_layout.addLayout(api_row)

        left_col.addWidget(group_ingest)

        group_qc = QGroupBox("2. Criterios IDEAM / OMM-168 / MGBT (Sin Tukey Mensual)", self)
        qc_form = QFormLayout(group_qc)

        row_thresholds = QHBoxLayout()
        self.spn_missing_pct = QDoubleSpinBox(self)
        self.spn_missing_pct.setRange(1.0, 50.0)
        self.spn_missing_pct.setValue(15.0)
        self.spn_missing_pct.setSuffix(" %")
        self.spn_max_days_miss = QSpinBox(self)
        self.spn_max_days_miss.setRange(1, 25)
        self.spn_max_days_miss.setValue(10)
        self.spn_max_days_miss.setSuffix(" d/mes")
        self.spn_max_months_miss = QSpinBox(self)
        self.spn_max_months_miss.setRange(0, 6)
        self.spn_max_months_miss.setValue(2)
        self.spn_max_months_miss.setSuffix(" m/año")
        row_thresholds.addWidget(QLabel("Faltantes ≤"))
        row_thresholds.addWidget(self.spn_missing_pct)
        row_thresholds.addWidget(self.spn_max_days_miss)
        row_thresholds.addWidget(self.spn_max_months_miss)
        qc_form.addRow(QLabel("Umbrales:"), row_thresholds)

        row_fill = QHBoxLayout()
        self.cbo_fill_method = QComboBox(self)
        self.cbo_fill_method.addItem("Regresión vecina (R² ≥ 0.70) + Mediana", "spatial_regression")
        self.cbo_fill_method.addItem("Solo Mediana mensual multianual", "median")
        self.spn_mgbt_alpha = QDoubleSpinBox(self)
        self.spn_mgbt_alpha.setRange(0.01, 0.25)
        self.spn_mgbt_alpha.setSingleStep(0.01)
        self.spn_mgbt_alpha.setValue(0.10)
        row_fill.addWidget(self.cbo_fill_method, stretch=1)
        row_fill.addWidget(QLabel("MGBT α:"))
        row_fill.addWidget(self.spn_mgbt_alpha)
        qc_form.addRow(QLabel("Relleno / B17C:"), row_fill)

        self.cbo_zero_mode = QComboBox(self)
        self.cbo_zero_mode.addItem("Auto DHIME (omite 0 mm en días secos)", "auto")
        self.cbo_zero_mode.addItem("Estricto diario (exigir ≤ N días ausentes/mes)", "strict")
        self.cbo_zero_mode.addItem("Asumir días sin fila = 0 mm (solo meses vacíos = NaN)", "allow_omitted_zeros")
        qc_form.addRow(QLabel("Días secos (0 mm):"), self.cbo_zero_mode)

        left_col.addWidget(group_qc)

        self.lbl_qc_summary = QLabel("Sin series temporales cargadas para esta cuenca.", self)
        self.lbl_qc_summary.setWordWrap(True)
        self.lbl_qc_summary.setStyleSheet("color: #334155; font-size: 10px; padding: 2px 0;")
        left_col.addWidget(self.lbl_qc_summary)

        self.table_qc = QTableWidget(self)
        self.table_qc.setColumnCount(10)
        self.table_qc.setHorizontalHeaderLabels([
            "Código", "Origen", "Periodo", "Años Vál.", "% Falt.",
            "Mes Inc.", "MGBT", "Pettitt p", "D. Masa R²", "Estado QC",
        ])
        qc_header = self.table_qc.horizontalHeader()
        qc_header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        qc_header.setMinimumSectionSize(52)
        self.table_qc.verticalHeader().setVisible(False)
        self.table_qc.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table_qc.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table_qc.setAlternatingRowColors(True)
        left_col.addWidget(self.table_qc, stretch=1)

        qc_actions = QHBoxLayout()
        self.btn_run_qc = QPushButton("Depurar Series y Generar AMS 24 h", self)
        self.btn_run_qc.setObjectName("btnRun")
        self.btn_run_qc.setEnabled(False)
        qc_actions.addWidget(self.btn_run_qc)
        left_col.addLayout(qc_actions)

        splitter.addWidget(wrap_in_scroll_area(left_w, splitter))

        right_w = QWidget(splitter)
        right_col = QVBoxLayout(right_w)
        right_col.setContentsMargins(4, 4, 4, 4)
        group_qc_plot = QGroupBox("Diagnóstico Gráfico QA/QC", self)
        plot_layout = QVBoxLayout(group_qc_plot)

        plot_ctrl = QHBoxLayout()
        self.cbo_qc_plot_type = QComboBox(self)
        self.cbo_qc_plot_type.addItem("Ventana Concurrente (Gantt)", "gantt")
        self.cbo_qc_plot_type.addItem("Curva de Doble Masa", "double_mass")
        self.cbo_qc_plot_type.addItem("Matriz Mensual (Celdas NaN)", "heatmap")
        self.cbo_qc_station_plot = QComboBox(self)
        plot_ctrl.addWidget(self.cbo_qc_plot_type, stretch=1)
        plot_ctrl.addWidget(self.cbo_qc_station_plot)
        plot_layout.addLayout(plot_ctrl)

        self.fig_qc = Figure(figsize=(4.2, 4.4), tight_layout=True)
        self.canvas_qc = FigureCanvas(self.fig_qc)
        self.canvas_qc.setMinimumHeight(260)
        plot_layout.addWidget(self.canvas_qc, stretch=1)
        right_col.addWidget(group_qc_plot, stretch=1)

        splitter.addWidget(wrap_in_scroll_area(right_w, splitter))
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        self.btn_import_dhime.clicked.connect(self._on_import_dhime_clicked)
        self.btn_fetch_api.clicked.connect(self._on_fetch_api_clicked)
        self.btn_run_qc.clicked.connect(self._on_run_qc_clicked)
        self.cbo_qc_plot_type.currentIndexChanged.connect(self._redraw_qc_plot)
        self.cbo_qc_station_plot.currentIndexChanged.connect(self._redraw_qc_plot)
        self._redraw_qc_plot()

    # =====================================================================
    # SUB-PESTAÑA 5.3: ISOYETAS, MÁXIMOS (11 DIST.) E IDF DUAL (SPRINT 3)
    # =====================================================================
    def _build_freq_idf_subtab(self) -> None:
        outer = QVBoxLayout(self.subtab_freq_idf)
        outer.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter(Qt.Orientation.Horizontal, self.subtab_freq_idf)
        splitter.setChildrenCollapsible(False)
        outer.addWidget(splitter)

        left_w = QWidget(splitter)
        left_col = QVBoxLayout(left_w)
        left_col.setContentsMargins(4, 4, 4, 4)

        group_cfg = QGroupBox("Configuración de Máximos de Lluvia (24 h), Isoyetas e IDF", self)
        form = QFormLayout(group_cfg)

        self.cbo_approach = QComboBox(self)
        self.cbo_approach.addItem(
            "Enfoque B: AFH por estación + Thiessen/Isoyetas + FRA (Recomendado)", "approach_b"
        )
        self.cbo_approach.addItem(
            "Enfoque A: Serie diaria areal concurrente → AFH de cuenca", "approach_a"
        )
        form.addRow(QLabel("Enfoque de cuenca:"), self.cbo_approach)

        spatial_row = QHBoxLayout()
        self.cbo_areal_method = QComboBox(self)
        self.cbo_areal_method.addItem("Polígonos de Thiessen", "thiessen")
        self.cbo_areal_method.addItem("Isoyetas (IDW p=2)", "isohyets_idw")
        self.cbo_areal_method.addItem("Isoyetas (Spline TPS)", "isohyets_tps")
        self.cbo_iso_tr = QComboBox(self)
        self.cbo_iso_tr.addItem("Todos los Tr (2–500 años)", "ALL")
        for tr_opt in RETURN_PERIODS:
            self.cbo_iso_tr.addItem(f"Solo Tr = {tr_opt} años", int(tr_opt))
        self.cbo_iso_tr.setCurrentIndex(0)  # Todos los Tr con subgrupos por defecto
        spatial_row.addWidget(self.cbo_areal_method, stretch=1)
        spatial_row.addWidget(QLabel("Capas Isoyetas:"))
        spatial_row.addWidget(self.cbo_iso_tr)
        form.addRow(QLabel("Espacialización:"), spatial_row)

        opts_row = QHBoxLayout()
        self.chk_apply_fra = QCheckBox("Aplicar FRA (WMO-168 si A > 25 km²)", self)
        self.chk_apply_fra.setChecked(True)
        self.chk_apply_fra_invias = QCheckBox("Aplicar FRA también a INVIAS", self)
        self.chk_apply_fra_invias.setChecked(False)
        self.chk_apply_fra_invias.setToolTip(
            "Desmarcado por defecto: respeta la ecuación puntual regional de INVIAS con salvedad explícita.\n"
            "Actívalo si deseas reducir también INVIAS por FRA (OMM-168) en cuencas > 25 km² para comparación areal."
        )
        self.chk_include_revision = QCheckBox("Incluir estaciones en REVISIÓN", self)
        self.chk_include_revision.setChecked(True)
        opts_row.addWidget(self.chk_apply_fra)
        opts_row.addWidget(self.chk_apply_fra_invias)
        opts_row.addWidget(self.chk_include_revision)
        form.addRow(QLabel("Opciones:"), opts_row)

        left_col.addWidget(group_cfg)

        self.lbl_freq_summary = QLabel(
            "Completa el paso 5.2 (AMS 24 h depuradas) para ejecutar análisis de frecuencias e IDF.",
            self,
        )
        self.lbl_freq_summary.setWordWrap(True)
        self.lbl_freq_summary.setStyleSheet("color: #334155; font-size: 10px; padding: 2px 0;")
        left_col.addWidget(self.lbl_freq_summary)

        table_switch = QHBoxLayout()
        table_switch.addWidget(QLabel("Tabla visible:"))
        self.cbo_freq_table_view = QComboBox(self)
        self.cbo_freq_table_view.addItem("Cuantiles P24h (mm) — Cuenca y Estaciones", "quantiles")
        self.cbo_freq_table_view.addItem("IDF Método 1 (AFH + Campos/Bell) [mm/h]", "idf_campos")
        self.cbo_freq_table_view.addItem("IDF Método 2 (INVIAS Regional) [mm/h]", "idf_invias")
        table_switch.addWidget(self.cbo_freq_table_view, stretch=1)
        left_col.addLayout(table_switch)

        self.table_freq = QTableWidget(self)
        self.table_freq.verticalHeader().setVisible(False)
        self.table_freq.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table_freq.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table_freq.setAlternatingRowColors(True)
        left_col.addWidget(self.table_freq, stretch=1)

        actions_row = QHBoxLayout()
        self.btn_run_freq = QPushButton("Ejecutar Frecuencias, Isoyetas e IDF", self)
        self.btn_run_freq.setObjectName("btnRun")
        self.btn_run_freq.setEnabled(False)
        self.btn_export_idf_csv = QPushButton("Exportar CSV", self)
        self.btn_export_idf_csv.setEnabled(False)
        self.btn_export_hydro_html = QPushButton("Exportar Reporte HTML", self)
        self.btn_export_hydro_html.setEnabled(False)
        self.btn_export_hydro_html.setVisible(False)
        actions_row.addWidget(self.btn_run_freq)
        actions_row.addWidget(self.btn_export_idf_csv)
        actions_row.addWidget(self.btn_export_hydro_html)
        left_col.addLayout(actions_row)

        splitter.addWidget(wrap_in_scroll_area(left_w, splitter))

        right_w = QWidget(splitter)
        right_col = QVBoxLayout(right_w)
        right_col.setContentsMargins(4, 4, 4, 4)
        group_plot = QGroupBox("Gráficos de Frecuencia de Máximos y Curvas IDF", self)
        plot_layout = QVBoxLayout(group_plot)

        pctrl = QHBoxLayout()
        self.cbo_freq_plot_type = QComboBox(self)
        self.cbo_freq_plot_type.addItem("Curvas IDF — Método 1 (AFH + Campos/Bell)", "idf_campos")
        self.cbo_freq_plot_type.addItem("Curvas IDF — Método 2 (INVIAS Regional)", "idf_invias")
        self.cbo_freq_plot_type.addItem("Frecuencia P24h(Tr) + Banda 95%", "freq_curve")
        self.cbo_freq_plot_type.addItem("Diagrama de L-Momentos (τ3 vs τ4)", "lmoments")
        self.cbo_freq_station_plot = QComboBox(self)
        pctrl.addWidget(self.cbo_freq_plot_type, stretch=1)
        pctrl.addWidget(self.cbo_freq_station_plot)
        plot_layout.addLayout(pctrl)

        self.fig_freq = Figure(figsize=(4.2, 4.4), tight_layout=True)
        self.canvas_freq = FigureCanvas(self.fig_freq)
        self.canvas_freq.setMinimumHeight(260)
        plot_layout.addWidget(self.canvas_freq, stretch=1)
        right_col.addWidget(group_plot, stretch=1)

        splitter.addWidget(wrap_in_scroll_area(right_w, splitter))
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        self.btn_run_freq.clicked.connect(self._on_run_freq_clicked)
        self.btn_export_idf_csv.clicked.connect(self._on_export_idf_csv_clicked)
        self.btn_export_hydro_html.clicked.connect(self._on_export_html_clicked)
        self.cbo_freq_table_view.currentIndexChanged.connect(self._refresh_freq_table)
        self.cbo_freq_plot_type.currentIndexChanged.connect(self._redraw_freq_plot)
        self.cbo_freq_station_plot.currentIndexChanged.connect(self._redraw_freq_plot)
        self._redraw_freq_plot()

    # =====================================================================
    # CONTROL DE ESTADO GENERAL
    # =====================================================================
    def _on_auto_buffer_toggled(self, checked: bool) -> None:
        self.spn_buffer_km.setEnabled((not checked) and (not self._is_running))

    def get_inputs(self) -> dict:
        only_ideam_val = self.cbo_entity_scope.currentData()
        return {
            "only_ideam": True if only_ideam_val is None else bool(only_ideam_val),
            "categories": self.cbo_network.currentData(),
            "states": self.cbo_states.currentData(),
            "buffer_km": None if self.chk_auto_buffer.isChecked() else self.spn_buffer_km.value(),
            "max_altitude_diff_m": self.spn_max_dz.value(),
            "only_thiessen_positive": self.chk_only_thiessen.isChecked(),
            "only_automatic": self.chk_only_automatic.isChecked(),
        }

    def set_catalog_status(self, info: Optional[dict] = None) -> None:
        """Actualiza el indicador de origen, fecha y conteo del catálogo CNE."""
        if info is None:
            try:
                info = StationCatalog.catalog_info()
            except Exception:
                info = {}
        source = str(info.get("source_label") or "Catálogo local CNE")
        n_valid = int(info.get("valid_records", 0) or 0)
        n_ideam = int(info.get("ideam_count", 0) or 0)
        n_third = int(info.get("third_party_count", 0) or 0)
        upd = str(info.get("updated_date") or "")
        upd_txt = f" · act. {upd}" if upd else ""
        if n_valid > 0:
            self.lbl_catalog_status.setText(
                f"{source}{upd_txt} ({n_valid:,} est.: {n_ideam:,} IDEAM + {n_third:,} convenios)"
            )
        else:
            self.lbl_catalog_status.setText(f"{source}{upd_txt}")
        if info.get("is_live"):
            self.lbl_catalog_status.setStyleSheet("color: #166534; font-size: 10px;")
        else:
            self.lbl_catalog_status.setStyleSheet("color: #334155; font-size: 10px;")

    def get_qc_inputs(self) -> dict:
        return {
            "umbral_faltantes": self.spn_missing_pct.value(),
            "max_missing_days_per_month": self.spn_max_days_miss.value(),
            "max_missing_months_per_year": self.spn_max_months_miss.value(),
            "fill_method": self.cbo_fill_method.currentData(),
            "mgbt_alpha": self.spn_mgbt_alpha.value(),
            "zero_omission_mode": self.cbo_zero_mode.currentData() or "auto",
        }

    def get_frequency_inputs(self) -> dict:
        iso_sel = self.cbo_iso_tr.currentData()
        return {
            "approach": self.cbo_approach.currentData(),
            "areal_method": self.cbo_areal_method.currentData(),
            "isohyets_tr": "ALL" if iso_sel in (None, "ALL") else int(iso_sel),
            "apply_fra": self.chk_apply_fra.isChecked(),
            "apply_fra_invias": self.chk_apply_fra_invias.isChecked(),
            "include_revision": self.chk_include_revision.isChecked(),
        }

    def set_ready(self, is_ready: bool) -> None:
        from ..core.i18n import set_localized_text

        self._is_ready = bool(is_ready)
        self._sync_buttons()
        if self._is_ready:
            set_localized_text(
                self.lbl_prereq,
                "Cuenca delimitada lista. Flujo de máximos de lluvia 24 h: "
                "5.1 Estaciones/Thiessen → 5.2 Depuración AMS 24 h → 5.3 Isoyetas, Frecuencias e IDF.",
            )
            self.lbl_prereq.setStyleSheet(
                "background-color: #e8f5e9; color: #1b5e20; padding: 6px; border-radius: 4px;"
            )
        else:
            set_localized_text(
                self.lbl_prereq,
                "Primero completa la pestaña \"2. Delimitación de Cuenca\" — todo el flujo "
                "de estaciones IDEAM y máximos de lluvia opera sobre la cuenca delimitada.",
            )
            self.lbl_prereq.setStyleSheet(
                "background-color: #fff3cd; color: #664d03; padding: 6px; border-radius: 4px;"
            )

    def set_running(self, is_running: bool) -> None:
        self._is_running = bool(is_running)
        enabled = not self._is_running
        for widget in (
            self.cbo_entity_scope, self.cbo_network, self.cbo_states, self.chk_auto_buffer,
            self.spn_max_dz, self.chk_only_thiessen, self.chk_only_automatic,
            self.cbo_api_dataset, self.spn_api_year, self.spn_missing_pct,
            self.spn_max_days_miss, self.spn_max_months_miss, self.cbo_fill_method,
            self.spn_mgbt_alpha, self.cbo_zero_mode, self.cbo_approach, self.cbo_areal_method,
            self.cbo_iso_tr, self.chk_apply_fra, self.chk_apply_fra_invias, self.chk_include_revision,
        ):
            widget.setEnabled(enabled)
        self.spn_buffer_km.setEnabled(enabled and not self.chk_auto_buffer.isChecked())
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        has_stations = bool(self._last_payload and self._last_payload.get("stations"))
        has_series = bool(self._last_series_meta)
        has_qc = bool(self._last_qc_payload and self._last_qc_payload.get("summary_by_station"))
        has_freq = bool(self._last_freq_payload and self._last_freq_payload.get("basin_quantiles_24h_mm"))

        # Detectar Modo Estación Única (N = 1): Thiessen e Isoyetas requieren >= 2 estaciones
        n_active_st = 0
        if has_qc:
            qc_sum = self._last_qc_payload.get("summary_by_station") or {}
            n_active_st = sum(1 for info in qc_sum.values() if info.get("status") != "RECHAZADO")
            if n_active_st == 0:
                n_active_st = len(qc_sum)
        elif has_stations:
            n_active_st = sum(1 for s in (self._last_payload.get("stations") or []) if s.get("included", True))
        single_mode = (n_active_st == 1)

        spatial_enabled = (not self._is_running) and (not single_mode)
        self.cbo_areal_method.setEnabled(spatial_enabled)
        self.cbo_iso_tr.setEnabled(spatial_enabled)
        if single_mode:
            tip = "Modo Estación Única (N = 1): Thiessen e Isoyetas requieren ≥ 2 estaciones. Se aplica análisis puntual × FRA."
            self.cbo_areal_method.setToolTip(tip)
            self.cbo_iso_tr.setToolTip(tip)
            self.cbo_approach.setCurrentIndex(0)
            self.cbo_approach.setEnabled(False)
            self.cbo_approach.setToolTip(tip)
        else:
            self.cbo_areal_method.setToolTip("")
            self.cbo_iso_tr.setToolTip("")
            self.cbo_approach.setEnabled(not self._is_running)
            self.cbo_approach.setToolTip("")

        self.btn_sync_catalog.setEnabled(not self._is_running)
        self.btn_detect.setEnabled(self._is_ready and not self._is_running)
        self.btn_recompute.setEnabled(self._is_ready and has_stations and (n_active_st != 1 or len(self._last_payload.get("stations") or []) > 1) and not self._is_running)
        self.btn_copy_codes.setEnabled(has_stations and not self._is_running)
        self.btn_export_csv.setEnabled(has_stations and not self._is_running)
        self.btn_import_dhime.setEnabled(self._is_ready and not self._is_running)
        self.btn_fetch_api.setEnabled(self._is_ready and has_stations and not self._is_running)
        self.btn_run_qc.setEnabled(self._is_ready and has_series and not self._is_running)
        self.btn_run_freq.setEnabled(self._is_ready and has_qc and not self._is_running)
        self.btn_export_idf_csv.setEnabled(has_freq and not self._is_running)
        self.btn_export_hydro_html.setEnabled((has_stations or has_qc or has_freq) and not self._is_running)

    def clear_results(self) -> None:
        self._last_payload = None
        self._last_series_meta = {}
        self._last_qc_payload = None
        self._last_qc_reports = {}
        self._last_freq_payload = None
        self.table_stations.setRowCount(0)
        self.table_qc.setRowCount(0)
        self.table_freq.setRowCount(0)
        self.cbo_qc_station_plot.clear()
        self.cbo_freq_station_plot.clear()
        self.lbl_summary.setText("Sin evaluación de estaciones para esta cuenca.")
        self.lbl_warnings.setText(
            "Ejecuta la detección espacial para auditar estaciones de influencia, "
            "pesos de Thiessen y consistencia altitudinal contra el MDE."
        )
        self.lbl_qc_summary.setText("Sin series temporales cargadas para esta cuenca.")
        self.lbl_freq_summary.setText(
            "Completa el paso 5.2 (AMS 24 h depuradas) para ejecutar análisis de frecuencias e IDF."
        )
        self._plot_weights([])
        self._redraw_qc_plot()
        self._redraw_freq_plot()
        self._sync_buttons()

    # =====================================================================
    # VISUALIZACIÓN SPRINT 1
    # =====================================================================
    def display_results(self, payload: dict) -> None:
        self._last_payload = payload
        stations = payload.get("stations") or []
        basin = payload.get("basin") or {}
        params = payload.get("parameters") or {}
        warnings = payload.get("warnings") or []

        self._updating_table = True
        try:
            self.table_stations.setRowCount(0)
            for st in stations:
                row = self.table_stations.rowCount()
                self.table_stations.insertRow(row)

                chk_item = QTableWidgetItem()
                chk_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                chk_item.setCheckState(
                    Qt.CheckState.Checked if st.get("included", True) else Qt.CheckState.Unchecked
                )
                chk_item.setData(Qt.ItemDataRole.UserRole, st.get("code", ""))
                self.table_stations.setItem(row, 0, chk_item)

                self.table_stations.setItem(row, 1, QTableWidgetItem(str(st.get("code", ""))))
                self.table_stations.setItem(row, 2, QTableWidgetItem(str(st.get("name", ""))))

                raw_ent = str(st.get("entity", "") or "IDEAM")
                ent_item = QTableWidgetItem(short_entity_label(raw_ent))
                ent_item.setToolTip(raw_ent)
                if not st.get("is_ideam", True):
                    ent_item.setForeground(QColor("#7c3aed"))
                self.table_stations.setItem(row, 3, ent_item)

                self.table_stations.setItem(row, 4, QTableWidgetItem(str(st.get("category", ""))))

                state_text = str(st.get("state", ""))
                state_item = QTableWidgetItem(state_text)
                state_item.setForeground(QColor(_STATE_COLORS.get(state_text, "#334155")))
                self.table_stations.setItem(row, 5, state_item)

                self.table_stations.setItem(
                    row, 6, QTableWidgetItem(str(st.get("install_date", "") or "—"))
                )
                alt = st.get("altitude_m")
                self.table_stations.setItem(
                    row, 7, QTableWidgetItem(f"{alt:.0f}" if alt is not None else "—")
                )
                self.table_stations.setItem(
                    row, 8, QTableWidgetItem(f"{float(st.get('distance_km', 0.0)):.2f}")
                )
                self.table_stations.setItem(
                    row, 9, QTableWidgetItem(f"{float(st.get('thiessen_weight_pct', 0.0)):.2f}")
                )

                region = st.get("region_idf") or "—"
                dz_flag = " [ΔZ!]" if st.get("altitude_alert") else ""
                reg_item = QTableWidgetItem(f"{region}{dz_flag}")
                if st.get("altitude_alert"):
                    reg_item.setForeground(QColor("#b91c1c"))
                self.table_stations.setItem(row, 10, reg_item)
        finally:
            self._updating_table = False

        inc_count = sum(1 for s in stations if s.get("included", True))
        int_count = sum(1 for s in stations if s.get("inside_basin"))
        auto_count = sum(1 for s in stations if s.get("is_automatic"))
        sum_pct = sum(float(s.get("thiessen_weight_pct", 0.0)) for s in stations if s.get("included", True))
        z_min = basin.get("z_min_m")
        z_max = basin.get("z_max_m")
        z_txt = f" | Z cuenca: {z_min:.0f}–{z_max:.0f} m" if z_min is not None and z_max is not None else ""

        single_st_msg = (
            " | MODO ESTACIÓN ÚNICA (100% representatividad puntual; Thiessen/Isoyetas requieren ≥ 2 estaciones)"
            if inc_count == 1
            else ""
        )
        self.lbl_summary.setText(
            f"Estaciones: {len(stations)} ({inc_count} activas en cálculo, {int_count} internas, "
            f"{auto_count} automáticas) | Radio: {float(params.get('buffer_km', 0.0)):.1f} km | "
            f"Suma Thiessen: {sum_pct:.2f}%{z_txt}{single_st_msg}"
        )

        if warnings:
            self.lbl_warnings.setText("\n• ".join(["Advertencias detectadas:"] + list(warnings)))
            self.lbl_warnings.setStyleSheet("color: #9a3412; font-size: 11px;")
        elif inc_count == 1:
            self.lbl_warnings.setText(
                "Modo Estación Única detectado (1 estación influyente = 100%). No se aplican "
                "Polígonos de Thiessen ni Isoyetas; continúa en 5.2 para depuración completa (Heatmap, Pettitt, MGBT) y 5.3 en modo puntual × FRA."
            )
            self.lbl_warnings.setStyleSheet("color: #156082; font-size: 11px;")
        else:
            self.lbl_warnings.setText(
                "Sin advertencias espaciales ni altitudinales. Las estaciones seleccionadas "
                "quedan listas para cargar series de precipitación diaria en la pestaña 5.2."
            )
            self.lbl_warnings.setStyleSheet("color: #166534; font-size: 11px;")

        self._plot_weights(stations)
        self._sync_buttons()

    def _plot_weights(self, stations: list[dict]) -> None:
        self.fig_weights.clear()
        ax = self.fig_weights.add_subplot(111)
        active = [s for s in stations if float(s.get("thiessen_weight_pct", 0.0)) > 0.0]
        if active:
            ordered = sorted(active, key=lambda s: float(s.get("thiessen_weight_pct", 0.0)))
            labels = [str(s.get("code", "")) for s in ordered]
            values = [float(s.get("thiessen_weight_pct", 0.0)) for s in ordered]
            colors = [_STATE_COLORS.get(str(s.get("state", "")), "#1a5fb4") for s in ordered]
            bars = ax.barh(labels, values, color=colors, edgecolor="#334155", linewidth=0.4)
            max_v = max(values) if values else 1.0
            for bar, val in zip(bars, values):
                ax.text(
                    bar.get_width() + max_v * 0.02,
                    bar.get_y() + bar.get_height() / 2.0,
                    f"{val:.1f}%",
                    va="center",
                    fontsize=7.5,
                )
            ax.set_xlabel("Peso Thiessen (%)", fontsize=8.5)
            ax.set_xlim(0.0, max_v * 1.20)
            ax.tick_params(labelsize=7.5)
            ax.grid(axis="x", alpha=0.3)
        else:
            ax.text(
                0.5, 0.5, "Sin polígonos de Thiessen",
                ha="center", va="center", fontsize=9, color="#64748b",
            )
            ax.axis("off")
        self.canvas_weights.draw()

    # =====================================================================
    # VISUALIZACIÓN SPRINT 2
    # =====================================================================
    def display_loaded_series(
        self,
        series_meta: dict[str, dict],
        reconciliation: Optional[dict] = None,
    ) -> None:
        self._last_series_meta = dict(series_meta or {})
        if not self._last_series_meta:
            self.lbl_qc_summary.setText("Sin series temporales cargadas para esta cuenca.")
            self._sync_buttons()
            return

        n_dhime = sum(1 for m in self._last_series_meta.values() if m.get("source_origin") != SOURCE_API_RAW)
        n_api = len(self._last_series_meta) - n_dhime
        rec_note = ""
        if reconciliation and reconciliation.get("adjusted"):
            excl = reconciliation.get("excluded_codes") or []
            act_n = len(reconciliation.get("active_codes") or [])
            if excl:
                rec_note = (
                    f" · Thiessen reajustado automáticamente a {act_n} estación(es) con datos "
                    f"(excluidas sin serie: {', '.join(excl)})."
                )
            else:
                rec_note = (
                    f" · Thiessen sincronizado con {act_n} estación(es) con serie cargada."
                )
        self.lbl_qc_summary.setText(
            f"Series listas en caché: {len(self._last_series_meta)} estación(es) "
            f"({n_dhime} DHIME/CSV, {n_api} API crudos){rec_note} "
            f"Presiona \"Depurar Series y Generar AMS 24 h\"."
        )
        self._sync_buttons()

    def display_qc_results(self, qc_payload: dict, reports_live: Optional[dict] = None) -> None:
        self._last_qc_payload = qc_payload
        self._last_qc_reports = dict(reports_live or {})

        summary_map = qc_payload.get("summary_by_station") or {}
        temporal = qc_payload.get("temporal_consistency") or {}

        self.table_qc.setRowCount(0)
        self.cbo_qc_station_plot.blockSignals(True)
        self.cbo_qc_station_plot.clear()
        for code, info in sorted(summary_map.items()):
            self.cbo_qc_station_plot.addItem(code, code)
            row = self.table_qc.rowCount()
            self.table_qc.insertRow(row)

            if info.get("source_origin") == SOURCE_API_RAW:
                origin_lbl = "API Crudo"
            elif info.get("omitted_zeros_detected"):
                origin_lbl = "DHIME (sin 0)"
            else:
                origin_lbl = "DHIME"
            s_yr = info.get("start_year")
            e_yr = info.get("end_year")
            period_txt = f"{s_yr}–{e_yr}" if s_yr and e_yr else "—"
            pet_p = info.get("pettitt", {}).get("p_value")
            dm_r2 = info.get("double_mass", {}).get("r2")
            status = str(info.get("status", "RECHAZADO"))

            self.table_qc.setItem(row, 0, QTableWidgetItem(str(code)))
            self.table_qc.setItem(row, 1, QTableWidgetItem(origin_lbl))
            self.table_qc.setItem(row, 2, QTableWidgetItem(period_txt))
            self.table_qc.setItem(row, 3, QTableWidgetItem(str(info.get("valid_years_count", 0))))
            self.table_qc.setItem(row, 4, QTableWidgetItem(f"{float(info.get('missing_global_pct', 0.0)):.1f}%"))
            self.table_qc.setItem(row, 5, QTableWidgetItem(str(info.get("incomplete_months_masked", 0))))
            self.table_qc.setItem(row, 6, QTableWidgetItem(str(len(info.get("mgbt_outlier_years") or []))))
            self.table_qc.setItem(row, 7, QTableWidgetItem(f"{pet_p:.3f}" if pet_p is not None else "—"))
            self.table_qc.setItem(row, 8, QTableWidgetItem(f"{dm_r2:.4f}" if dm_r2 is not None else "—"))

            st_item = QTableWidgetItem(status)
            st_item.setForeground(QColor(_QC_STATUS_COLORS.get(status, "#334155")))
            self.table_qc.setItem(row, 9, st_item)
        self.cbo_qc_station_plot.blockSignals(False)

        c_start = temporal.get("common_start_year")
        c_end = temporal.get("common_end_year")
        c_cnt = int(temporal.get("common_years_count", 0))
        t_status = temporal.get("status", "INSUFICIENTE")
        if len(summary_map) == 1 or temporal.get("single_station"):
            only_code = next(iter(summary_map.keys()))
            n_vy = int(summary_map[only_code].get("valid_years_count", 0))
            self.lbl_qc_summary.setText(
                f"Modo Estación Única ({only_code}, {n_vy} años válidos) | "
                f"Doble Masa y traslape multi-estación no aplican (requieren ≥ 2 estaciones) → Continúa en 5.3."
            )
            # Mostrar directamente la Matriz Mensual (Heatmap de faltantes/imputados)
            hm_idx = self.cbo_qc_plot_type.findData("heatmap")
            if hm_idx >= 0:
                self.cbo_qc_plot_type.blockSignals(True)
                self.cbo_qc_plot_type.setCurrentIndex(hm_idx)
                self.cbo_qc_plot_type.blockSignals(False)
        else:
            win_txt = f"{c_start}–{c_end} ({c_cnt} años)" if c_start and c_end else "Sin traslape común"
            rej_codes = list(temporal.get("rejected_codes") or [])
            act_cnt = len(summary_map) - len(rej_codes)
            rej_txt = (
                f" · {len(rej_codes)} descartada(s) por QC IDEAM → Thiessen recalculado"
                if rej_codes
                else ""
            )
            self.lbl_qc_summary.setText(
                f"AMS 24 h depuradas listas ({act_cnt} activas de {len(summary_map)}{rej_txt}) | "
                f"Ventana concurrente: {win_txt} [{t_status}] → Continúa en 5.3."
            )
        self._redraw_qc_plot()
        self._sync_buttons()

    def _redraw_qc_plot(self) -> None:
        self.fig_qc.clear()
        ax = self.fig_qc.add_subplot(111)
        if not self._last_qc_payload or not self._last_qc_payload.get("summary_by_station"):
            ax.text(
                0.5, 0.5, "Sin resultados QA/QC todavía",
                ha="center", va="center", fontsize=9, color="#64748b",
            )
            ax.axis("off")
            self.canvas_qc.draw()
            return

        plot_type = self.cbo_qc_plot_type.currentData() or "gantt"
        summary_map = self._last_qc_payload["summary_by_station"]
        temporal = self._last_qc_payload.get("temporal_consistency") or {}

        if plot_type == "gantt":
            codes = sorted(summary_map.keys())
            y_labels: list[str] = []
            for idx, code in enumerate(codes):
                info = summary_map[code]
                s_yr = info.get("start_year")
                e_yr = info.get("end_year")
                st_flag = str(info.get("status", ""))
                is_rej = (st_flag == "RECHAZADO")
                y_labels.append(f"{code} [DESC.]" if is_rej else str(code))
                valid_yrs = sorted(int(y) for y in (info.get("valid_years") or []))
                if s_yr and e_yr:
                    # Fondo gris tenue del rango total para evidenciar años faltantes
                    ax.barh(idx, (e_yr - s_yr + 1), left=s_yr, height=0.45, color="#e2e8f0", alpha=0.9)
                    color = _QC_STATUS_COLORS.get(st_flag, "#1a5fb4")
                    if valid_yrs:
                        # Agrupar años válidos consecutivos en segmentos (deja huecos visibles)
                        segs: list[tuple[int, int]] = []
                        seg_start = valid_yrs[0]
                        seg_prev = valid_yrs[0]
                        for yr in valid_yrs[1:]:
                            if yr == seg_prev + 1:
                                seg_prev = yr
                            else:
                                segs.append((seg_start, seg_prev - seg_start + 1))
                                seg_start = yr
                                seg_prev = yr
                        segs.append((seg_start, seg_prev - seg_start + 1))
                        ax.broken_barh(
                            segs,
                            (idx - 0.275, 0.55),
                            facecolors=color,
                            alpha=0.45 if is_rej else 0.88,
                            hatch="///" if is_rej else None,
                            edgecolors="#991b1b" if is_rej else "none",
                        )
            c_start = temporal.get("common_start_year")
            c_end = temporal.get("common_end_year")
            c_years = sorted(int(y) for y in (temporal.get("common_years") or []))
            if c_years:
                c_segs: list[tuple[int, int]] = []
                cs0 = c_years[0]
                cp0 = c_years[0]
                for yr in c_years[1:]:
                    if yr == cp0 + 1:
                        cp0 = yr
                    else:
                        c_segs.append((cs0, cp0 + 1))
                        cs0 = yr
                        cp0 = yr
                c_segs.append((cs0, cp0 + 1))
                for s_i, (x0, x1) in enumerate(c_segs):
                    ax.axvspan(
                        x0, x1, color="#10b981", alpha=0.14,
                        label=f"Común activas ({len(c_years)} a)" if s_i == 0 else None,
                    )
                ax.legend(fontsize=7.3, loc="best")
            elif c_start and c_end:
                ax.axvspan(c_start, c_end + 1, color="#10b981", alpha=0.14, label=f"Común {c_start}–{c_end}")
                ax.legend(fontsize=7.3, loc="best")
            ax.set_yticks(range(len(codes)))
            ax.set_yticklabels(y_labels, fontsize=7.4)
            ax.set_xlabel("Año (gris = incompleto; rayado rojo = descartada)", fontsize=7.6)
            ax.set_title("Ventana Concurrente (Años Válidos Post-QC)", fontsize=8.6)
            ax.grid(axis="x", alpha=0.3)

        elif plot_type == "double_mass":
            code = self.cbo_qc_station_plot.currentData()
            dm = (summary_map.get(code) or {}).get("double_mass") or {}
            cb = dm.get("cum_base") or []
            cs = dm.get("cum_station") or []
            if cb and cs:
                ax.plot(cb, cs, "o-", color="#1a5fb4", markersize=3.5, linewidth=1.5)
                r2 = dm.get("r2")
                ax.set_title(f"Doble Masa {code} (R² = {r2:.4f})" if r2 else f"Doble Masa {code}", fontsize=9.5)
                ax.set_xlabel("Acumulado estaciones vecinas (mm)", fontsize=8)
                ax.set_ylabel(f"Acumulado {code} (mm)", fontsize=8)
                ax.grid(alpha=0.3)
            else:
                ax.text(0.5, 0.5, dm.get("note", "Sin datos para Doble Masa"), ha="center", va="center", fontsize=8.5, color="#64748b")
                ax.axis("off")

        elif plot_type == "heatmap":
            code = self.cbo_qc_station_plot.currentData()
            rep = self._last_qc_reports.get(code)
            hm_saved = (summary_map.get(code) or {}).get("monthly_heatmap") or {}
            mat = None
            mask = None
            yrs = []
            if rep is not None and not rep.matriz_rellena.empty:
                mat = rep.matriz_rellena.to_numpy(dtype=float)
                mask = rep.mascara_nan.to_numpy(dtype=bool)
                yrs = list(rep.matriz_rellena.index)
            elif hm_saved.get("years") and hm_saved.get("values"):
                mat = np.array(
                    [[np.nan if v is None else float(v) for v in r] for r in hm_saved["values"]],
                    dtype=float,
                )
                mask = np.array(hm_saved.get("imputed_mask") or np.zeros_like(mat, dtype=bool), dtype=bool)
                yrs = list(hm_saved["years"])

            if mat is not None and mat.size > 0:
                ax.imshow(mat, aspect="auto", cmap="Blues", interpolation="nearest")
                n_r, n_c = mask.shape
                for r in range(n_r):
                    for c in range(n_c):
                        if mask[r, c]:
                            ax.add_patch(
                                Rectangle((c - 0.5, r - 0.5), 1, 1, fill=False, edgecolor="#d55e00", linewidth=1.2)
                            )
                ax.set_xticks(range(12))
                ax.set_xticklabels(["E", "F", "M", "A", "M", "J", "J", "A", "S", "O", "N", "D"], fontsize=7)
                step = max(1, len(yrs) // 10)
                ax.set_yticks(range(0, len(yrs), step))
                ax.set_yticklabels([str(yrs[i]) for i in range(0, len(yrs), step)], fontsize=7)
                ax.set_title(f"Máximos Mensuales {code} (naranja = faltante imputado)", fontsize=9.2)
            else:
                ax.text(
                    0.5, 0.5, "Sin matriz mensual disponible para esta estación",
                    ha="center", va="center", fontsize=8.5, color="#64748b",
                )
                ax.axis("off")

        self.canvas_qc.draw()

    # =====================================================================
    # VISUALIZACIÓN SPRINT 3 (ISOYETAS, MÁXIMOS E IDF DUAL)
    # =====================================================================
    def display_frequency_idf_results(self, freq_payload: dict) -> None:
        self._last_freq_payload = freq_payload

        self.cbo_freq_station_plot.blockSignals(True)
        self.cbo_freq_station_plot.clear()
        if freq_payload.get("areal_afh"):
            self.cbo_freq_station_plot.addItem("Cuenca (Serie Areal)", "__AREAL__")
        for code in sorted((freq_payload.get("station_afh") or {}).keys()):
            self.cbo_freq_station_plot.addItem(code, code)
        self.cbo_freq_station_plot.blockSignals(False)

        fra = float(freq_payload.get("fra_applied", 1.0))
        idf1 = freq_payload.get("idf_campos_bell") or {}
        pw1 = (idf1.get("power_law") or {}).get("equation", "—")
        r2_1 = (idf1.get("power_law") or {}).get("r2")
        r2_txt = f" (R² = {r2_1:.4f})" if r2_1 is not None else ""
        iso = freq_payload.get("isohyets_summary") or {}
        iso_by_tr = freq_payload.get("isohyets_by_tr") or {}
        if iso.get("zonal_mean_mm") is not None:
            px_s = f", píxel {iso.get('cell_size_m'):.1f} m" if iso.get("cell_size_m") else ""
            tr_cnt = f" ({len(iso_by_tr)} Tr)" if len(iso_by_tr) > 1 else ""
            iso_txt = f" | Isoyetas{tr_cnt} Tr={iso.get('tr')}a: media={iso.get('zonal_mean_mm'):.1f} mm{px_s}"
        else:
            iso_txt = ""

        self.lbl_freq_summary.setText(
            f"Enfoque: {freq_payload.get('approach_label', '—')} | FRA = {fra:.4f}{iso_txt}\n"
            f"IDF (Campos/Bell): {pw1}{r2_txt}"
        )

        self._refresh_freq_table()
        self._redraw_freq_plot()
        self._sync_buttons()

    def _refresh_freq_table(self) -> None:
        self.table_freq.setRowCount(0)
        if not self._last_freq_payload:
            return

        view = self.cbo_freq_table_view.currentData() or "quantiles"
        trs = [str(t) for t in RETURN_PERIODS]

        if view == "quantiles":
            cols = ["Serie / Estación", "Mejor Distribución", "KS", "AD", "AIC"] + [f"Tr={t}" for t in trs]
            self.table_freq.setColumnCount(len(cols))
            self.table_freq.setHorizontalHeaderLabels(cols)
            self.table_freq.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)

            # Fila principal: Cuenca Areal (con FRA si aplica)
            bq = self._last_freq_payload.get("basin_quantiles_24h_mm") or {}
            row = self.table_freq.rowCount()
            self.table_freq.insertRow(row)
            areal_afh = self._last_freq_payload.get("areal_afh")
            if areal_afh:
                bs = areal_afh["best_summary"]
                dist_lbl = bs["distribution"]
                ks_s, ad_s = f"{bs['KS_stat']:.4f}", f"{bs['AD_stat']:.4f}"
                aic_s = f"{bs['AIC']:.1f}" if bs.get("AIC") is not None else "—"
            else:
                dist_lbl = self._last_freq_payload.get("areal_method_label", "Espacializado")
                ks_s = ad_s = aic_s = "—"

            self.table_freq.setItem(row, 0, QTableWidgetItem("CUENCA (P24h diseño)"))
            self.table_freq.setItem(row, 1, QTableWidgetItem(dist_lbl))
            self.table_freq.setItem(row, 2, QTableWidgetItem(ks_s))
            self.table_freq.setItem(row, 3, QTableWidgetItem(ad_s))
            self.table_freq.setItem(row, 4, QTableWidgetItem(aic_s))
            for idx, tr in enumerate(trs):
                val = bq.get(tr)
                item = QTableWidgetItem(f"{float(val):.2f}" if val is not None else "—")
                item.setForeground(QColor("#0f2942"))
                self.table_freq.setItem(row, 5 + idx, item)

            # Filas por estación
            for code, afh in sorted((self._last_freq_payload.get("station_afh") or {}).items()):
                bs = afh["best_summary"]
                row = self.table_freq.rowCount()
                self.table_freq.insertRow(row)
                self.table_freq.setItem(row, 0, QTableWidgetItem(code))
                self.table_freq.setItem(row, 1, QTableWidgetItem(bs["distribution"]))
                self.table_freq.setItem(row, 2, QTableWidgetItem(f"{bs['KS_stat']:.4f}"))
                self.table_freq.setItem(row, 3, QTableWidgetItem(f"{bs['AD_stat']:.4f}"))
                self.table_freq.setItem(
                    row, 4, QTableWidgetItem(f"{bs['AIC']:.1f}" if bs.get("AIC") is not None else "—")
                )
                sq = bs.get("quantiles") or {}
                for idx, tr in enumerate(trs):
                    val = sq.get(tr)
                    self.table_freq.setItem(
                        row, 5 + idx, QTableWidgetItem(f"{float(val):.2f}" if val is not None else "—")
                    )

        else:
            idf_obj = (
                self._last_freq_payload.get("idf_campos_bell")
                if view == "idf_campos"
                else self._last_freq_payload.get("idf_invias")
            )
            if not idf_obj:
                return
            durs = idf_obj.get("durations_min") or []
            p_list = [str(p) for p in (idf_obj.get("return_periods") or RETURN_PERIODS)]
            cols = ["Duración (min)"] + [f"Tr={p}" for p in p_list]
            self.table_freq.setColumnCount(len(cols))
            self.table_freq.setHorizontalHeaderLabels(cols)
            imat = idf_obj.get("intensities_mm_h") or {}
            for d in durs:
                row = self.table_freq.rowCount()
                self.table_freq.insertRow(row)
                self.table_freq.setItem(row, 0, QTableWidgetItem(str(d)))
                d_row = imat.get(str(d)) or {}
                for idx, tr in enumerate(p_list):
                    val = d_row.get(tr)
                    self.table_freq.setItem(
                        row, 1 + idx, QTableWidgetItem(f"{float(val):.2f}" if val is not None else "—")
                    )

    def _redraw_freq_plot(self) -> None:
        self.fig_freq.clear()
        ax = self.fig_freq.add_subplot(111)
        if not self._last_freq_payload:
            ax.text(
                0.5, 0.5, "Sin resultados de frecuencias e IDF",
                ha="center", va="center", fontsize=9, color="#64748b",
            )
            ax.axis("off")
            self.canvas_freq.draw()
            return

        ptype = self.cbo_freq_plot_type.currentData() or "idf_campos"

        if ptype in ("idf_campos", "idf_invias"):
            idf_obj = (
                self._last_freq_payload.get("idf_campos_bell")
                if ptype == "idf_campos"
                else self._last_freq_payload.get("idf_invias")
            )
            if not idf_obj:
                ax.text(0.5, 0.5, "Método IDF no disponible para las estaciones", ha="center", va="center", fontsize=8.5)
                ax.axis("off")
                self.canvas_freq.draw()
                return
            durs = idf_obj["durations_min"]
            imat = idf_obj["intensities_mm_h"]
            plot_trs = [2, 5, 10, 25, 50, 100]
            colors = ["#0ea5e9", "#0284c7", "#1a5fb4", "#f59e0b", "#ea580c", "#b91c1c"]
            for tr, col in zip(plot_trs, colors):
                tr_s = str(tr)
                if tr_s in imat.get(str(durs[0]), {}):
                    ys = [float(imat[str(d)][tr_s]) for d in durs]
                    ax.plot(durs, ys, marker="o", markersize=2.8, linewidth=1.4, color=col, label=f"Tr={tr}")
            ax.set_xscale("log")
            ax.set_xlabel("Duración t (min)", fontsize=8.5)
            ax.set_ylabel("Intensidad i (mm/h)", fontsize=8.5)
            dist_tag = self._last_freq_payload.get("areal_method_label", "")
            if ptype == "idf_campos":
                title = f"Curvas IDF · Campos/Bell ({dist_tag})" if dist_tag else "Curvas IDF · AFH + Campos/Bell"
            else:
                title = "Curvas IDF · INVIAS Regional Ponderado"
            ax.set_title(title, fontsize=9.0)
            ax.legend(fontsize=7.2, ncol=2, loc="upper right")
            ax.grid(True, which="both", alpha=0.3)

        elif ptype == "freq_curve":
            key = self.cbo_freq_station_plot.currentData()
            afh = (
                self._last_freq_payload.get("areal_afh")
                if key == "__AREAL__"
                else (self._last_freq_payload.get("station_afh") or {}).get(key)
            )
            if not afh:
                ax.text(0.5, 0.5, "Sin ajuste AFH para mostrar", ha="center", va="center", fontsize=8.5)
                ax.axis("off")
                self.canvas_freq.draw()
                return
            emp = afh["empirical"]
            bs = afh["best_summary"]
            trs_num = [float(t) for t in RETURN_PERIODS]
            qs = [float(bs["quantiles"][str(t)]) for t in RETURN_PERIODS]
            ax.plot(trs_num, qs, "-", color="#0072b2", linewidth=1.8, label=bs["distribution"])
            ax.scatter(emp["return_periods"], emp["values_mm"], color="#0f172a", s=18, zorder=4, label="AMS empírica")
            ci_l = afh.get("ci_95_low") or {}
            ci_h = afh.get("ci_95_high") or {}
            if all(str(t) in ci_l and str(t) in ci_h for t in RETURN_PERIODS):
                low = [float(ci_l[str(t)]) for t in RETURN_PERIODS]
                high = [float(ci_h[str(t)]) for t in RETURN_PERIODS]
                ax.fill_between(trs_num, low, high, color="#56b4e9", alpha=0.22, label="IC 95%")
            ax.set_xscale("log")
            ax.set_xlabel("Periodo de retorno Tr (años)", fontsize=8.5)
            ax.set_ylabel("P24h máxima (mm)", fontsize=8.5)
            ref_lbl = "Cuenca (Areal)" if key == "__AREAL__" else f"Est. {key}"
            ax.set_title(
                f"Frecuencia P24h ({ref_lbl}) | Mejor: {bs['distribution']} (KS={bs['KS_stat']:.3f})",
                fontsize=8.6,
            )
            ax.legend(fontsize=7.3, loc="lower right")
            ax.grid(True, which="both", alpha=0.3)

        elif ptype == "lmoments":
            curves = l_moment_ratio_curves()
            t3_ax = curves["tau3"]
            styles = [
                ("GEV", "#0072b2", "-"),
                ("Log-Normal 3P", "#009e73", "--"),
                ("Pearson III", "#e69f00", "-."),
                ("Pareto Generalizada", "#cc79a7", ":"),
            ]
            for name, col, ls in styles:
                ax.plot(t3_ax, curves[name], linestyle=ls, color=col, linewidth=1.3, label=name)
            for pname, (px, py) in curves["points"].items():
                ax.scatter([px], [py], marker="D", s=34, color="#334155", zorder=5)
                ax.annotate(pname, (px, py), xytext=(4, -9), textcoords="offset points", fontsize=6.8, color="#334155")

            st_afh = self._last_freq_payload.get("station_afh") or {}
            for code, afh in sorted(st_afh.items()):
                lm = afh.get("l_moments") or {}
                t3_v, t4_v = lm.get("tau3"), lm.get("tau4")
                if t3_v is not None and t4_v is not None:
                    ax.scatter([t3_v], [t4_v], s=42, color="#d55e00", edgecolor="#0f172a", zorder=6)
                    ax.annotate(code, (t3_v, t4_v), xytext=(4, 4), textcoords="offset points", fontsize=7.0, color="#0f172a")

            ax.set_xlabel("L-Asimetría (τ3)", fontsize=8.5)
            ax.set_ylabel("L-Curtosis (τ4)", fontsize=8.5)
            ax.set_title("Diagrama de Razones de L-Momentos (Hosking & Wallis, 1997)", fontsize=8.8)
            ax.set_xlim(-0.10, 0.65)
            ax.set_ylim(-0.05, 0.45)
            ax.legend(fontsize=7.0, loc="upper left")
            ax.grid(True, alpha=0.3)

        self.canvas_freq.draw()

    # =====================================================================
    # HANDLERS DE BOTONES
    # =====================================================================
    def _on_recompute_clicked(self) -> None:
        if not self._last_payload:
            return
        included_codes: list[str] = []
        for row in range(self.table_stations.rowCount()):
            item = self.table_stations.item(row, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                code = item.data(Qt.ItemDataRole.UserRole)
                if code:
                    included_codes.append(str(code))
        if not included_codes:
            QMessageBox.warning(
                self, "HydroTorrens",
                "Debes mantener al menos una estación marcada para recalcular los pesos de Thiessen.",
            )
            return
        self.recompute_weights_requested.emit(included_codes)

    def _on_copy_codes_clicked(self) -> None:
        if not self._last_payload or not self._last_payload.get("stations"):
            return
        codes = [
            str(s.get("code", ""))
            for s in self._last_payload["stations"]
            if s.get("included", True) and s.get("code")
        ]
        if not codes:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(", ".join(codes))
        QMessageBox.information(
            self,
            "HydroTorrens",
            f"Códigos copiados al portapapeles ({len(codes)}):\n{', '.join(codes)}\n\n"
            "Pégalos en https://dhime.ideam.gov.co/atencionciudadano/ para descargar "
            "las series diarias de precipitación e importarlas en la pestaña 5.2.",
        )

    def _on_import_dhime_clicked(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Seleccionar archivos CSV / XLSX de Precipitación (DHIME)",
            "",
            "Series IDEAM (*.csv *.xlsx *.xls);;Todos (*.*)",
        )
        if not files:
            return
        self.import_dhime_requested.emit(files, "max")

    def _on_fetch_api_clicked(self) -> None:
        dataset_key = str(self.cbo_api_dataset.currentData() or "precipitacion")
        start_year = int(self.spn_api_year.value())
        self.fetch_api_requested.emit(dataset_key, start_year, "max")

    def _on_run_qc_clicked(self) -> None:
        self.run_qc_requested.emit(self.get_qc_inputs())

    def _on_run_freq_clicked(self) -> None:
        self.run_frequency_idf_requested.emit(self.get_frequency_inputs())

    def _on_export_html_clicked(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Exportar Reporte Hidrológico Autocontenido (HTML)",
            "reporte_hidrologico_ideam.html",
            "HTML (*.html)",
        )
        if path:
            self.export_html_report_requested.emit(path)

    def _on_export_csv_clicked(self) -> None:
        if not self._last_payload or not self._last_payload.get("stations"):
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar Estaciones de Influencia (CSV / DHIME)",
            "estaciones_influencia_ideam.csv", "CSV (*.csv)",
        )
        if not path:
            return
        try:
            stations = self._last_payload["stations"]
            with open(path, "w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow([
                    "Incluida", "Codigo", "Nombre", "Entidad", "Es_IDEAM",
                    "Categoria", "Tecnologia",
                    "Estado", "Fecha_Instalacion", "Fecha_Suspension", "Altitud_m",
                    "Latitud", "Longitud", "Departamento", "Municipio",
                    "Subzona_Hidrografica", "Region_IDF", "En_Cuenca",
                    "Distancia_km", "Area_Thiessen_km2", "Peso_Thiessen_w",
                    "Peso_Thiessen_pct", "Delta_Z_m", "Alerta_Altitudinal", "Motivo",
                ])
                for st in stations:
                    writer.writerow([
                        1 if st.get("included", True) else 0,
                        st.get("code", ""), st.get("name", ""),
                        st.get("entity", "IDEAM"), 1 if st.get("is_ideam", True) else 0,
                        st.get("category", ""),
                        st.get("technology", ""), st.get("state", ""),
                        st.get("install_date", ""), st.get("suspend_date", ""),
                        st.get("altitude_m", ""), st.get("lat", ""), st.get("lon", ""),
                        st.get("department", ""), st.get("municipality", ""),
                        st.get("hydro_subzone", ""), st.get("region_idf", ""),
                        1 if st.get("inside_basin") else 0,
                        f"{float(st.get('distance_km', 0.0)):.4f}",
                        f"{float(st.get('thiessen_area_km2', 0.0)):.4f}",
                        f"{float(st.get('thiessen_weight', 0.0)):.6f}",
                        f"{float(st.get('thiessen_weight_pct', 0.0)):.2f}",
                        "" if st.get("altitude_diff_m") is None else f"{float(st['altitude_diff_m']):.2f}",
                        1 if st.get("altitude_alert") else 0,
                        st.get("selection_reason", ""),
                    ])
            QMessageBox.information(self, "HydroTorrens", f"Estaciones exportadas a:\n{path}")
        except Exception as err:
            QMessageBox.warning(self, "HydroTorrens", f"No se pudo exportar el CSV:\n{err}")

    def _on_export_idf_csv_clicked(self) -> None:
        if not self._last_freq_payload:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar Cuantiles P24h e IDF (CSV)",
            "cuantiles_idf_cuenca.csv", "CSV (*.csv)",
        )
        if not path:
            return
        try:
            trs = [str(t) for t in RETURN_PERIODS]
            with open(path, "w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(["=== CUANTILES P24h DE DISEÑO (mm) ==="])
                writer.writerow(["Serie", "Distribucion", "KS", "AD", "AIC"] + [f"Tr_{t}" for t in trs])
                bq = self._last_freq_payload.get("basin_quantiles_24h_mm") or {}
                writer.writerow(
                    ["CUENCA_DISEÑO", self._last_freq_payload.get("areal_method_label", ""), "", "", ""]
                    + [bq.get(t, "") for t in trs]
                )
                for code, afh in sorted((self._last_freq_payload.get("station_afh") or {}).items()):
                    bs = afh["best_summary"]
                    writer.writerow(
                        [code, bs["distribution"], bs["KS_stat"], bs["AD_stat"], bs.get("AIC", "")]
                        + [bs["quantiles"].get(t, "") for t in trs]
                    )

                for label, key in (
                    ("=== IDF METODO 1: AFH + CAMPOS/BELL (mm/h) ===", "idf_campos_bell"),
                    ("=== IDF METODO 2: INVIAS REGIONAL PONDERADO (mm/h) ===", "idf_invias"),
                ):
                    idf_obj = self._last_freq_payload.get(key)
                    if not idf_obj:
                        continue
                    writer.writerow([])
                    writer.writerow([label])
                    pw = (idf_obj.get("power_law") or {}).get("equation", "")
                    if pw:
                        writer.writerow(["Ecuacion", pw])
                    writer.writerow(["Duracion_min"] + [f"Tr_{t}" for t in trs])
                    imat = idf_obj.get("intensities_mm_h") or {}
                    for d in idf_obj.get("durations_min") or []:
                        writer.writerow([d] + [imat.get(str(d), {}).get(t, "") for t in trs])
            QMessageBox.information(self, "HydroTorrens", f"Cuantiles e IDF exportados a:\n{path}")
        except Exception as err:
            QMessageBox.warning(self, "HydroTorrens", f"No se pudo exportar el CSV:\n{err}")
