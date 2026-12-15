# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Diálogo Principal de Interfaz Gráfica (Soporte Qt6 / QGIS 4.2)
 Archivo: gui/main_dialog.py
 Autor: Edison Osvaldo Olaya Cortes
 Email: edison.olaya.ing@gmail.com

 Organizado en pestañas, cada flujo de trabajo con su propio botón de
 ejecución (al estilo de un asistente por pasos, ya que la Delimitación
 de Cuenca depende de haber generado antes la Red Hídrica: el usuario
 necesita ver los cauces en el mapa para ubicar con sentido el punto de
 drenaje):
   1. Red Hídrica          -> botón "Ejecutar Red Hídrica"
   2. Delimitación de Cuenca -> botón "Delimitar Cuenca" (se habilita
      solo después de una Red Hídrica exitosa)
   3. Parámetros Morfométricos -> se habilita tras delimitar la cuenca
   4. Cobertura de la Tierra   -> se habilita tras delimitar la cuenca
   5. Registro              -> consola compartida por todos los flujos
-------------------------------------------------------------------------------
"""

from qgis.PyQt.QtCore import Qt, QCoreApplication, pyqtSignal
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QGroupBox,
    QComboBox, QDoubleSpinBox, QSpinBox, QPushButton, QLabel, QTabWidget,
    QTextBrowser, QPlainTextEdit, QProgressBar, QWidget, QTableWidget,
    QTableWidgetItem, QHeaderView, QFileDialog, QMessageBox, QCheckBox,
    QLineEdit, QStackedWidget, QStyledItemDelegate
)
from qgis.gui import QgsMapLayerComboBox, QgsFileWidget
from qgis.core import QgsMapLayerProxyModel, Qgis, QgsMessageLog

from ..core.saga_wrapper import FLOW_ACCUMULATION_METHODS, UPSLOPE_AREA_METHODS
from ..core.channel_graph import CHANNEL_SMOOTH_LEVELS
from ..core.morphometrics import MorphometricInterpreter, MorphometricsEngine
from ..core.morphometrics_report import MorphometricsReportBuilder
from ..core.urban_network import (
    SECTION_TYPES,
    URBAN_MATERIALS,
    generate_urban_template_xlsx,
)
from ..core.land_cover_fetcher import LandCoverFetcher
from ..core.hybrid_land_cover import HSG_OPTIONS
from ..core.land_cover_report import LandCoverReportBuilder
from ..core.roughness import (
    HydraulicRoughnessEngine,
    MANNING_N_MAX_BOUND,
    MANNING_N_MIN_BOUND,
    clamp_manning_n,
)
from ..core.report_maps import ReportMapGenerator, get_saved_map_prefs
from .calibration_tab import CalibrationTab
from .hydrology_tab import HydrologyTab
from .rational_tab import RationalTab
from .theme import (
    apply_hydro_theme,
    fit_dialog_to_screen,
    save_dialog_geometry,
    wrap_in_scroll_area,
)

try:
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
except ImportError:
    from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure


class _ManningSpinDelegate(QStyledItemDelegate):
    """Editor numérico QDoubleSpinBox para la columna editable n (Manning)."""

    def createEditor(self, parent, option, index):
        spin = QDoubleSpinBox(parent)
        spin.setRange(MANNING_N_MIN_BOUND, MANNING_N_MAX_BOUND)
        spin.setDecimals(3)
        spin.setSingleStep(0.005)
        spin.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return spin

    def setEditorData(self, editor, index):
        raw = str(index.data() or "").replace(",", ".").strip()
        try:
            val = clamp_manning_n(float(raw))
        except ValueError:
            val = 0.050
        editor.setValue(val)

    def setModelData(self, editor, model, index):
        editor.interpretText()
        val = clamp_manning_n(editor.value())
        model.setData(index, f"{val:.3f}", Qt.ItemDataRole.EditRole)


class HydroTorrensDialog(QDialog):
    """Diálogo con pestañas Red Hídrica / Delimitación de Cuenca /
    Parámetros Morfométricos / Cobertura / Estaciones e Hidrología / Registro."""

    # Emitida cuando el usuario pide seleccionar el punto de drenaje en el
    # lienzo de QGIS; el controlador principal (hydro_torrens_main.py) es
    # quien tiene acceso a iface/mapCanvas y responde a esta señal.
    pick_point_requested = pyqtSignal()
    pick_discharge_point_requested = pyqtSignal()
    roughness_overrides_changed = pyqtSignal(dict)
    export_roughness_shp_requested = pyqtSignal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("HydroTorrens — Análisis Hidrológico Integral (QGIS 4)")
        apply_hydro_theme(self)
        fit_dialog_to_screen(
            self,
            1140,
            740,
            min_w=760,
            min_h=520,
            allow_minmax=True,
            settings_key="main_dialog",
        )

        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(10, 8, 10, 10)
        root_layout.setSpacing(6)

        # =====================================================================
        # PESTAÑAS: RED HÍDRICA / DELIMITACIÓN DE CUENCA / MORFOMETRÍA /
        #           COBERTURA DE LA TIERRA / REGISTRO
        # =====================================================================
        self.tabs = QTabWidget(self)
        self.tab_network = QWidget()
        self.tab_watershed = QWidget()
        self.tab_morphometrics = QWidget()
        self.tab_land_cover = QWidget()
        self.tab_hydrology = HydrologyTab(self)
        self.tab_rational = RationalTab(self)
        self.tab_calibration = CalibrationTab(self)
        self.tab_log = QWidget()
        self.tabs.addTab(self.tab_network, "1. Red Hídrica")
        self.tabs.addTab(self.tab_watershed, "2. Delimitación de Cuenca")
        self.tabs.addTab(self.tab_land_cover, "3. Cobertura de la Tierra")
        self.tabs.addTab(self.tab_morphometrics, "4. Parámetros Morfométricos")
        self.tabs.addTab(self.tab_hydrology, "5. Estaciones e Hidrología")
        self.tabs.addTab(self.tab_rational, "6. Caudales de Diseño")
        self.tabs.addTab(self.tab_calibration, "7. Calibración (Opc.)")
        self.tabs.addTab(self.tab_log, "Registro")
        root_layout.addWidget(self.tabs, stretch=1)

        self._build_network_tab()
        self._build_watershed_tab()
        self._build_morphometrics_tab()
        self._build_land_cover_tab()
        self._build_log_tab()

        # La delimitación de cuenca reutiliza el MDE corregido de la Red
        # Hídrica; hasta que esta no corra con éxito, no tiene un insumo
        # válido con el cual trabajar. Los parámetros morfométricos, la
        # Cobertura de la Tierra y las Estaciones IDEAM necesitan la Cuenca
        # Delimitada ya generada.
        self._is_running = False
        self._watershed_ready = False
        self._morphometrics_ready = False
        self._land_cover_ready = False
        self._hydrology_ready = False
        self.set_watershed_ready(False)
        self.set_morphometrics_ready(False)
        self.set_land_cover_ready(False)
        self.set_hydrology_ready(False)

        # =====================================================================
        # BARRA DE PROGRESO Y CIERRE (fijos, fuera de las pestañas;
        # compartidos por ambos flujos, que nunca corren al mismo tiempo)
        # =====================================================================
        self.progress_bar = QProgressBar(self)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setMaximumHeight(20)
        root_layout.addWidget(self.progress_bar)

        buttons_layout = QHBoxLayout()
        buttons_layout.setContentsMargins(0, 2, 0, 2)
        self.btn_close = QPushButton("Cerrar", self)
        self.btn_close.setObjectName("btnClose")
        self.btn_close.setMinimumHeight(28)
        self.btn_close.setMinimumWidth(84)
        buttons_layout.addStretch()
        buttons_layout.addWidget(self.btn_close)
        root_layout.addLayout(buttons_layout)

        self.btn_close.clicked.connect(self.close)

        # Restaurar idioma persistido si el usuario eligió inglés en una sesión previa
        from ..core.i18n import get_language
        if get_language() == "en":
            self.apply_language("en")

    def closeEvent(self, event):
        save_dialog_geometry(self, "main_dialog")
        super().closeEvent(event)

    def apply_language(self, lang: str = None):
        """Aplica el idioma seleccionado ('es' o 'en') a toda la interfaz y gráficas activas."""
        from ..core.i18n import (
            get_language,
            localize_matplotlib_figure,
            set_language,
            translate_widget_tree,
        )

        target = set_language(lang) if lang is not None else get_language()
        translate_widget_tree(self, target)

        # Redibujar tabla y gráficas visibles si ya existen resultados cargados
        if getattr(self, "_last_morphometrics_results", None):
            self.display_morphometrics(self._last_morphometrics_results)
        if hasattr(self, "tab_rational") and self.tab_rational is not None and getattr(self.tab_rational, "_last_result", None):
            self.tab_rational._redraw_chart()
            localize_matplotlib_figure(self.tab_rational.fig_q, target)
            self.tab_rational.canvas_q.draw()

    # -------------------------------------------------------------------
    # PESTAÑA 1: RED HÍDRICA
    # -------------------------------------------------------------------
    def _build_network_tab(self):
        outer = QVBoxLayout(self.tab_network)
        outer.setContentsMargins(0, 0, 0, 0)
        inner = QWidget(self.tab_network)
        outer.addWidget(wrap_in_scroll_area(inner, self.tab_network))
        layout = QHBoxLayout(inner)

        left_col = QVBoxLayout()

        group_layer = QGroupBox("1. Capa de Entrada (DEM / MDE)")
        form_layer = QFormLayout(group_layer)
        self.cbo_dem = QgsMapLayerComboBox(self)
        self.cbo_dem.setFilters(QgsMapLayerProxyModel.Filter.RasterLayer)
        form_layer.addRow(QLabel("Capa MDE:"), self.cbo_dem)
        left_col.addWidget(group_layer)

        group_fill = QGroupBox("2. Corrección de Depresiones (Fill Sinks)")
        form_fill = QFormLayout(group_fill)

        self.chk_apply_fill_sinks = QCheckBox(
            "Aplicar Fill Sinks (desactivar si el MDE ya está corregido)", self
        )
        self.chk_apply_fill_sinks.setChecked(True)
        self.chk_apply_fill_sinks.setToolTip(
            "Desmarca esta casilla únicamente si el MDE de entrada ya pasó por "
            "Fill Sinks (Wang & Liu / ArcGIS) o Breach Depressions (Whitebox)."
        )
        form_fill.addRow(self.chk_apply_fill_sinks)

        self.cbo_method = QComboBox(self)
        self.cbo_method.addItems([
            "Wang & Liu (Mínima pendiente conservada)",
            "Planchon & Darboux (Inundación iterativa)",
            "GRASS r.fill.dir (Dirección de flujo)"
        ])
        form_fill.addRow(QLabel("Método de Fill:"), self.cbo_method)

        self.spn_slope = QDoubleSpinBox(self)
        self.spn_slope.setRange(0.0001, 10.0)
        self.spn_slope.setValue(0.01)
        self.spn_slope.setSingleStep(0.01)
        self.spn_slope.setSuffix(" °")
        form_fill.addRow(QLabel("Pendiente Mínima:"), self.spn_slope)

        self.lbl_fill_skip_note = QLabel(
            "Fill Sinks desactivado: se usará el MDE de entrada directamente como MDE corregido."
        )
        self.lbl_fill_skip_note.setWordWrap(True)
        self.lbl_fill_skip_note.setStyleSheet("color: #475569; font-size: 11px;")
        self.lbl_fill_skip_note.setVisible(False)
        form_fill.addRow(self.lbl_fill_skip_note)

        left_col.addWidget(group_fill)

        group_relief = QGroupBox("3. Estilo de Relieve (Capa Única RGB)")
        form_relief = QFormLayout(group_relief)

        self.spn_hillshade = QDoubleSpinBox(self)
        self.spn_hillshade.setRange(0.0, 1.0)
        self.spn_hillshade.setSingleStep(0.05)
        self.spn_hillshade.setValue(0.7)
        form_relief.addRow(QLabel("Intensidad de Sombreado:"), self.spn_hillshade)

        left_col.addWidget(group_relief)

        group_network = QGroupBox("4. Red Hidrológica (SAGA)")
        form_network = QFormLayout(group_network)

        self.cbo_flow_method = QComboBox(self)
        for _method_idx, _method_label in FLOW_ACCUMULATION_METHODS:
            self.cbo_flow_method.addItem(_method_label, _method_idx)
        form_network.addRow(QLabel("Método de Acumulación:"), self.cbo_flow_method)

        self.spn_strahler_threshold = QSpinBox(self)
        self.spn_strahler_threshold.setRange(1, 20)
        self.spn_strahler_threshold.setValue(4)
        self.lbl_strahler_hint = QLabel("")
        self.lbl_strahler_hint.setWordWrap(True)
        self.lbl_strahler_hint.setStyleSheet("color: #475569; font-size: 10.5px;")
        form_network.addRow(QLabel("Umbral Orden de Strahler:"), self.spn_strahler_threshold)
        form_network.addRow(self.lbl_strahler_hint)
        self.cbo_dem.layerChanged.connect(self._on_dem_layer_changed)
        self._on_dem_layer_changed(self.cbo_dem.currentLayer())

        self.chk_smooth_channels = QCheckBox(
            "Suavizar geometría de cauces (preservando confluencias)", self
        )
        self.chk_smooth_channels.setChecked(True)
        self.chk_smooth_channels.setToolTip(
            "Aplica suavizado Chaikin con anclaje estricto de cabeceras y confluencias "
            "(desviación acotada ≤ 0.75 píxeles) para eliminar el zigzag rígido D8."
        )
        form_network.addRow(self.chk_smooth_channels)

        self.cbo_smooth_level = QComboBox(self)
        for _iter_val, _iter_lbl in CHANNEL_SMOOTH_LEVELS:
            self.cbo_smooth_level.addItem(_iter_lbl, _iter_val)
        self.cbo_smooth_level.setCurrentIndex(1)  # Moderado (2 iteraciones)
        form_network.addRow(QLabel("Nivel de Suavizado:"), self.cbo_smooth_level)

        self.chk_apply_fill_sinks.toggled.connect(self._sync_network_controls)
        self.chk_smooth_channels.toggled.connect(self._sync_network_controls)

        self.file_output_dir = QgsFileWidget(self)
        self.file_output_dir.setStorageMode(QgsFileWidget.StorageMode.GetDirectory)
        self.file_output_dir.setDialogTitle("Carpeta para guardar las capas de salida")
        form_network.addRow(QLabel("Carpeta de Salida\n(vacío = temporal):"), self.file_output_dir)

        left_col.addWidget(group_network)
        left_col.addStretch()

        self.btn_run_network = QPushButton("Ejecutar Red Hídrica y Pendientes", self)
        self.btn_run_network.setObjectName("btnRun")
        left_col.addWidget(self.btn_run_network)

        layout.addLayout(left_col, stretch=3)

        # Panel de ayuda a la derecha
        group_help = QGroupBox("Guía Técnica")
        layout_help = QVBoxLayout(group_help)
        self.txt_help_network = QTextBrowser(self)
        _net_html = self._get_network_help_html()
        self.txt_help_network.setProperty("_ht_src_html", _net_html)
        self.txt_help_network.setHtml(_net_html)
        layout_help.addWidget(self.txt_help_network)
        layout.addWidget(group_help, stretch=2)

    # -------------------------------------------------------------------
    # PESTAÑA 2: DELIMITACIÓN DE CUENCA
    # -------------------------------------------------------------------
    def _build_watershed_tab(self):
        outer = QVBoxLayout(self.tab_watershed)
        outer.setContentsMargins(0, 0, 0, 0)
        inner = QWidget(self.tab_watershed)
        outer.addWidget(wrap_in_scroll_area(inner, self.tab_watershed))
        layout = QHBoxLayout(inner)

        left_col = QVBoxLayout()

        self.lbl_watershed_prereq = QLabel()
        self.lbl_watershed_prereq.setWordWrap(True)
        self.lbl_watershed_prereq.setStyleSheet(
            "background-color: #fff3cd; color: #664d03; padding: 6px; border-radius: 4px;"
        )
        left_col.addWidget(self.lbl_watershed_prereq)

        group_watershed = QGroupBox("Punto de Drenaje y Método (Upslope Area)")
        form_watershed = QFormLayout(group_watershed)

        self.cbo_upslope_method = QComboBox(self)
        for _method_idx, _method_label in UPSLOPE_AREA_METHODS:
            self.cbo_upslope_method.addItem(_method_label, _method_idx)
        form_watershed.addRow(QLabel("Método:"), self.cbo_upslope_method)

        point_row = QHBoxLayout()
        self.spn_pour_x = QDoubleSpinBox(self)
        self.spn_pour_x.setRange(-1_000_000_000.0, 1_000_000_000.0)
        self.spn_pour_x.setDecimals(4)
        self.spn_pour_y = QDoubleSpinBox(self)
        self.spn_pour_y.setRange(-1_000_000_000.0, 1_000_000_000.0)
        self.spn_pour_y.setDecimals(4)
        point_row.addWidget(QLabel("X:"))
        point_row.addWidget(self.spn_pour_x)
        point_row.addWidget(QLabel("Y:"))
        point_row.addWidget(self.spn_pour_y)
        form_watershed.addRow(QLabel("Punto de Drenaje:"), point_row)

        self.btn_pick_point = QPushButton("Seleccionar en el Mapa", self)
        self.lbl_pour_point_status = QLabel("Sin punto seleccionado.")
        self.lbl_pour_point_status.setStyleSheet("color: #475569; font-size: 10px;")
        form_watershed.addRow(self.btn_pick_point, self.lbl_pour_point_status)

        # Escudo hidrológico anti-confluencia (snap guiado al cauce + orientación aguas arriba)
        snap_row = QHBoxLayout()
        self.chk_guided_snap = QCheckBox("Snap guiado al cauce (anti-confluencia)", self)
        self.chk_guided_snap.setChecked(True)
        self.chk_guided_snap.setToolTip(
            "Engancha el clic al tramo exacto de red_drenaje.shp, identifica aguas arriba "
            "por cota del MDE corregido y evita absorber cauces aledaños de orden mayor."
        )
        self.spn_snap_safety_px = QDoubleSpinBox(self)
        self.spn_snap_safety_px.setRange(0.5, 5.0)
        self.spn_snap_safety_px.setDecimals(1)
        self.spn_snap_safety_px.setSingleStep(0.5)
        self.spn_snap_safety_px.setValue(1.5)
        self.spn_snap_safety_px.setSuffix(" px")
        self.spn_snap_safety_px.setToolTip("Margen mínimo aguas arriba desde una confluencia (en píxeles del MDE).")
        self.chk_guided_snap.toggled.connect(self.spn_snap_safety_px.setEnabled)
        snap_row.addWidget(self.chk_guided_snap)
        snap_row.addWidget(QLabel("Margen:"))
        snap_row.addWidget(self.spn_snap_safety_px)
        snap_row.addStretch()
        form_watershed.addRow(QLabel("Seguridad:"), snap_row)

        self.lbl_pour_point_diag = QLabel("Haz clic sobre un cauce para ver orden Strahler, cota y área estimada.")
        self.lbl_pour_point_diag.setWordWrap(True)
        self.lbl_pour_point_diag.setStyleSheet(
            "background-color: #f1f5f9; color: #334155; padding: 6px; border-radius: 4px; font-size: 10.5px;"
        )
        form_watershed.addRow(QLabel("Diagnóstico:"), self.lbl_pour_point_diag)

        self.btn_pick_point.clicked.connect(self.pick_point_requested.emit)
        self._pour_point_set = False
        self.spn_pour_x.valueChanged.connect(self._on_pour_point_edited_manually)
        self.spn_pour_y.valueChanged.connect(self._on_pour_point_edited_manually)

        left_col.addWidget(group_watershed)
        left_col.addStretch()

        self.btn_run_watershed = QPushButton("Delimitar Cuenca y Recortar Pendientes", self)
        self.btn_run_watershed.setObjectName("btnRun")
        left_col.addWidget(self.btn_run_watershed)

        layout.addLayout(left_col, stretch=3)

        group_help = QGroupBox("Guía Técnica")
        layout_help = QVBoxLayout(group_help)
        self.txt_help_watershed = QTextBrowser(self)
        _ws_html = self._get_watershed_help_html()
        self.txt_help_watershed.setProperty("_ht_src_html", _ws_html)
        self.txt_help_watershed.setHtml(_ws_html)
        layout_help.addWidget(self.txt_help_watershed)
        layout.addWidget(group_help, stretch=2)

    # -------------------------------------------------------------------
    # PESTAÑA 3: PARÁMETROS MORFOMÉTRICOS
    # -------------------------------------------------------------------
    def _build_morphometrics_tab(self):
        outer = QVBoxLayout(self.tab_morphometrics)
        outer.setContentsMargins(0, 0, 0, 0)
        inner = QWidget(self.tab_morphometrics)
        outer.addWidget(wrap_in_scroll_area(inner, self.tab_morphometrics))
        layout = QHBoxLayout(inner)

        left_col = QVBoxLayout()

        self.lbl_morphometrics_prereq = QLabel()
        self.lbl_morphometrics_prereq.setWordWrap(True)
        self.lbl_morphometrics_prereq.setStyleSheet(
            "background-color: #fff3cd; color: #664d03; padding: 6px; border-radius: 4px;"
        )
        left_col.addWidget(self.lbl_morphometrics_prereq)

        # Opción de Número de Curva (CN) para USDA-SCS (se hereda automáticamente del Paso 3)
        cn_row = QHBoxLayout()
        self.chk_use_cn = QCheckBox("Incluir Tc USDA-NRCS Lag con Número de Curva (CN):", self)
        self.chk_use_cn.setChecked(False)
        self.spn_cn = QDoubleSpinBox(self)
        self.spn_cn.setRange(30.0, 98.0)
        self.spn_cn.setDecimals(2)
        self.spn_cn.setSingleStep(1.0)
        self.spn_cn.setValue(75.0)
        self.spn_cn.setEnabled(False)
        self.chk_use_cn.toggled.connect(self.spn_cn.setEnabled)
        self.lbl_cn_inherited = QLabel("Opcional (se hereda automáticamente del Paso 3 si calculas CN)")
        self.lbl_cn_inherited.setStyleSheet("color: #475569; font-size: 10.5px;")
        cn_row.addWidget(self.chk_use_cn)
        cn_row.addWidget(self.spn_cn)
        cn_row.addWidget(self.lbl_cn_inherited, stretch=1)
        left_col.addLayout(cn_row)

        # Régimen de cuenca: Natural (D8 automático) vs. Urbana (Nivel 1 rápido / Nivel 2 Excel-CSV)
        regime_row = QHBoxLayout()
        regime_row.addWidget(QLabel("Régimen de cuenca:"))
        self.cbo_basin_regime = QComboBox(self)
        self.cbo_basin_regime.addItem("Natural — Cauce principal D8 automático (por defecto)", "natural")
        self.cbo_basin_regime.addItem("Urbana — Nivel 1: Estimación rápida (sección, cotas y pozos)", "urban_level1")
        self.cbo_basin_regime.addItem("Urbana — Nivel 2: Red pluvial por tramos (Excel .xlsx / CSV)", "urban_level2")
        self.cbo_basin_regime.setToolTip(
            "Natural: usa el cauce principal D8 del MDE.\n"
            "Urbana Nivel 1: estima Tc = te + tránsito (Manning + pérdidas menores HEC-22) sin catastro.\n"
            "Urbana Nivel 2: lee red ramificada desde Excel/CSV y halla la ruta hidráulica crítica (máximo Tc)."
        )
        regime_row.addWidget(self.cbo_basin_regime, stretch=1)
        left_col.addLayout(regime_row)

        self.group_urban_cfg = QGroupBox("Parámetros de Drenaje Urbano (RAS Res. 0330/2017 · FHWA HEC-22)", self)
        urb_outer = QVBoxLayout(self.group_urban_cfg)
        urb_outer.setContentsMargins(8, 6, 8, 6)
        urb_outer.setSpacing(4)
        self.stack_urban = QStackedWidget(self.group_urban_cfg)

        # --- Página 0: Nivel 1 (Estimación rápida sin catastro) ---
        page_l1 = QWidget(self.stack_urban)
        l1_lay = QVBoxLayout(page_l1)
        l1_lay.setContentsMargins(0, 0, 0, 0)
        l1_lay.setSpacing(4)

        l1_r1 = QHBoxLayout()
        self.spn_urb_te = QDoubleSpinBox(page_l1)
        self.spn_urb_te.setRange(0.0, 60.0)
        self.spn_urb_te.setDecimals(1)
        self.spn_urb_te.setValue(10.0)
        self.spn_urb_te.setSuffix(" min")
        self.spn_urb_te.setToolTip("Tiempo de entrada superficial hasta el primer sumidero (RAS: 5–15 min).")

        self.spn_urb_yd = QDoubleSpinBox(page_l1)
        self.spn_urb_yd.setRange(0.10, 0.99)
        self.spn_urb_yd.setDecimals(2)
        self.spn_urb_yd.setSingleStep(0.05)
        self.spn_urb_yd.setValue(0.80)
        self.spn_urb_yd.setToolTip("Relación de llenado de diseño y/D (RAS Art. 141: 0.80–0.85).")

        self.spn_urb_manholes = QSpinBox(page_l1)
        self.spn_urb_manholes.setRange(0, 200)
        self.spn_urb_manholes.setValue(0)
        self.spn_urb_manholes.setToolTip("Número estimado de pozos de inspección sobre el eje principal.")

        self.spn_urb_km = QDoubleSpinBox(page_l1)
        self.spn_urb_km.setRange(0.0, 2.0)
        self.spn_urb_km.setDecimals(2)
        self.spn_urb_km.setSingleStep(0.10)
        self.spn_urb_km.setValue(0.50)
        self.spn_urb_km.setToolTip("Coeficiente promedio K_m de pérdida menor por pozo (HEC-22: 0.15 recto a 1.00 en 90°).")

        l1_r1.addWidget(QLabel("te:"))
        l1_r1.addWidget(self.spn_urb_te)
        l1_r1.addWidget(QLabel("y/D:"))
        l1_r1.addWidget(self.spn_urb_yd)
        l1_r1.addWidget(QLabel("Pozos:"))
        l1_r1.addWidget(self.spn_urb_manholes)
        l1_r1.addWidget(QLabel("Km:"))
        l1_r1.addWidget(self.spn_urb_km)
        l1_lay.addLayout(l1_r1)

        l1_r2 = QHBoxLayout()
        self.cbo_urb_section = QComboBox(page_l1)
        for skey, slbl in SECTION_TYPES:
            self.cbo_urb_section.addItem(slbl, skey)
        self.spn_urb_diam = QDoubleSpinBox(page_l1)
        self.spn_urb_diam.setRange(0.10, 25.0)
        self.spn_urb_diam.setDecimals(2)
        self.spn_urb_diam.setSingleStep(0.10)
        self.spn_urb_diam.setValue(0.60)
        self.spn_urb_diam.setSuffix(" m")
        self.spn_urb_height = QDoubleSpinBox(page_l1)
        self.spn_urb_height.setRange(0.10, 15.0)
        self.spn_urb_height.setDecimals(2)
        self.spn_urb_height.setSingleStep(0.10)
        self.spn_urb_height.setValue(0.60)
        self.spn_urb_height.setSuffix(" m")
        self.spn_urb_height.setEnabled(False)

        self.cbo_urb_material = QComboBox(page_l1)
        for mkey, mspec in URBAN_MATERIALS.items():
            self.cbo_urb_material.addItem(str(mspec["label"]), mkey)
        self.cbo_urb_material.setCurrentIndex(1)  # Concreto n=0.013
        self.spn_urb_n = QDoubleSpinBox(page_l1)
        self.spn_urb_n.setRange(0.008, 0.080)
        self.spn_urb_n.setDecimals(3)
        self.spn_urb_n.setSingleStep(0.001)
        self.spn_urb_n.setValue(0.013)

        l1_r2.addWidget(self.cbo_urb_section, stretch=2)
        l1_r2.addWidget(QLabel("D/B:"))
        l1_r2.addWidget(self.spn_urb_diam)
        l1_r2.addWidget(QLabel("H:"))
        l1_r2.addWidget(self.spn_urb_height)
        l1_r2.addWidget(self.cbo_urb_material, stretch=2)
        l1_r2.addWidget(QLabel("n:"))
        l1_r2.addWidget(self.spn_urb_n)
        l1_lay.addLayout(l1_r2)

        l1_r3 = QHBoxLayout()
        self.cbo_urb_line_source = QComboBox(page_l1)
        self.cbo_urb_line_source.addItem("Cauce D8 automático", "d8")
        self.cbo_urb_line_source.addItem("Capa de línea QGIS (trazada)", "qgis_line")
        self.cbo_urb_line_source.addItem("Longitud manual (m)", "manual")
        self.cbo_urb_line_source.setToolTip(
            "Elige cómo definir el eje del colector principal en Nivel 1:\n"
            "• Cauce D8 automático: usa el cauce extraído del MDE.\n"
            "• Capa de línea QGIS: usa una polilínea trazada por las calles y estima\n"
            "  cotas reales de batea sobre el MDE (Z_batea = Z_MDE − Prof. batea).\n"
            "• Longitud manual: ingresa directamente la longitud en metros."
        )

        self.spn_urb_len_m = QDoubleSpinBox(page_l1)
        self.spn_urb_len_m.setRange(10.0, 50000.0)
        self.spn_urb_len_m.setDecimals(1)
        self.spn_urb_len_m.setValue(500.0)
        self.spn_urb_len_m.setSuffix(" m")
        self.spn_urb_len_m.setVisible(False)

        self.cbo_urb_line_layer = QgsMapLayerComboBox(page_l1)
        self.cbo_urb_line_layer.setFilters(QgsMapLayerProxyModel.Filter.LineLayer)
        self.cbo_urb_line_layer.setAllowEmptyLayer(True)
        self.cbo_urb_line_layer.setToolTip("Capa vectorial de línea (trazado del colector pluvial en QGIS).")
        self.cbo_urb_line_layer.setVisible(False)

        self.lbl_urb_invert_depth = QLabel("Prof. batea:", page_l1)
        self.lbl_urb_invert_depth.setVisible(False)
        self.spn_urb_invert_depth = QDoubleSpinBox(page_l1)
        self.spn_urb_invert_depth.setRange(0.0, 15.0)
        self.spn_urb_invert_depth.setDecimals(2)
        self.spn_urb_invert_depth.setSingleStep(0.10)
        self.spn_urb_invert_depth.setValue(1.50)
        self.spn_urb_invert_depth.setSuffix(" m")
        self.spn_urb_invert_depth.setToolTip(
            "Profundidad media de batea bajo rasante (m).\n"
            "Se descuenta de las cotas del MDE a lo largo de la línea trazada: "
            "Z_batea = Z_MDE − Prof. batea (típico 1.20–2.50 m)."
        )
        self.spn_urb_invert_depth.setVisible(False)

        l1_r3.addWidget(QLabel("Eje colector:"))
        l1_r3.addWidget(self.cbo_urb_line_source)
        l1_r3.addWidget(self.cbo_urb_line_layer, stretch=1)
        l1_r3.addWidget(self.lbl_urb_invert_depth)
        l1_r3.addWidget(self.spn_urb_invert_depth)
        l1_r3.addWidget(self.spn_urb_len_m)
        l1_lay.addLayout(l1_r3)

        l1_r4 = QHBoxLayout()
        self.chk_urb_custom_z = QCheckBox("Cotas batea manuales:", page_l1)
        self.chk_urb_custom_z.setToolTip("Desmarcado = usa cotas del MDE (o Z_MDE − Prof. batea si hay capa de línea).")
        self.spn_urb_z_ini = QDoubleSpinBox(page_l1)
        self.spn_urb_z_ini.setRange(-100.0, 6000.0)
        self.spn_urb_z_ini.setDecimals(2)
        self.spn_urb_z_ini.setValue(2150.0)
        self.spn_urb_z_ini.setSuffix(" m")
        self.spn_urb_z_ini.setEnabled(False)
        self.spn_urb_z_fin = QDoubleSpinBox(page_l1)
        self.spn_urb_z_fin.setRange(-100.0, 6000.0)
        self.spn_urb_z_fin.setDecimals(2)
        self.spn_urb_z_fin.setValue(2120.0)
        self.spn_urb_z_fin.setSuffix(" m")
        self.spn_urb_z_fin.setEnabled(False)
        l1_r4.addWidget(self.chk_urb_custom_z)
        l1_r4.addWidget(QLabel("Zini:"))
        l1_r4.addWidget(self.spn_urb_z_ini)
        l1_r4.addWidget(QLabel("Zfin:"))
        l1_r4.addWidget(self.spn_urb_z_fin)
        l1_r4.addStretch(1)
        l1_lay.addLayout(l1_r4)
        self.stack_urban.addWidget(page_l1)

        # --- Página 1: Nivel 2 (Red pluvial detallada Excel / CSV / EPA SWMM .inp) ---
        page_l2 = QWidget(self.stack_urban)
        l2_lay = QVBoxLayout(page_l2)
        l2_lay.setContentsMargins(0, 0, 0, 0)
        l2_lay.setSpacing(4)

        l2_r1 = QHBoxLayout()
        self.txt_urb_file = QLineEdit(page_l2)
        self.txt_urb_file.setReadOnly(True)
        self.txt_urb_file.setPlaceholderText("Selecciona Excel (.xlsx), CSV (.csv) o modelo EPA SWMM (.inp)...")
        self.btn_urb_browse = QPushButton("Cargar Excel / CSV / SWMM…", page_l2)
        self.btn_urb_template = QPushButton("Descargar plantilla .xlsx", page_l2)
        l2_r1.addWidget(self.txt_urb_file, stretch=1)
        l2_r1.addWidget(self.btn_urb_browse)
        l2_r1.addWidget(self.btn_urb_template)
        l2_lay.addLayout(l2_r1)

        l2_r2 = QHBoxLayout()
        self.spn_urb_l2_te = QDoubleSpinBox(page_l2)
        self.spn_urb_l2_te.setRange(0.0, 60.0)
        self.spn_urb_l2_te.setDecimals(1)
        self.spn_urb_l2_te.setValue(10.0)
        self.spn_urb_l2_te.setSuffix(" min")
        self.spn_urb_l2_te.setToolTip("Tiempo de entrada aplicado a nodos cabecera que no indiquen te_min en la red.")
        self.txt_urb_outlet = QLineEdit(page_l2)
        self.txt_urb_outlet.setPlaceholderText("Automático (nodo descarga final)")
        self.txt_urb_outlet.setMaximumWidth(200)
        l2_r2.addWidget(QLabel("te defecto cabeceras:"))
        l2_r2.addWidget(self.spn_urb_l2_te)
        l2_r2.addWidget(QLabel("Nodo salida:"))
        l2_r2.addWidget(self.txt_urb_outlet)
        l2_r2.addStretch(1)
        l2_lay.addLayout(l2_r2)

        l2_hint = QLabel(
            "Resuelve redes ramificadas (.xlsx, .csv o EPA SWMM .inp) por Manning + pérdidas en pozos (HEC-22), "
            "halla la ruta hidráulica crítica (máximo Tc) y verifica límites de velocidad RAS Art. 142.",
            page_l2,
        )
        l2_hint.setWordWrap(True)
        l2_hint.setStyleSheet("color: #475569; font-size: 10px;")
        l2_lay.addWidget(l2_hint)
        self.stack_urban.addWidget(page_l2)

        urb_outer.addWidget(self.stack_urban)

        # --- Bloque compartido (Nivel 1 y Nivel 2): Punto de descarga sobre cauce D8 (Cuenca Mixta/Combinada) ---
        self._discharge_point_set = False
        self.chk_urb_combined = QCheckBox(
            "Cuenca mixta / combinada: ubicar punto de descarga pluvial sobre cauce D8",
            self.group_urban_cfg,
        )
        self.chk_urb_combined.setToolTip(
            "Divide el cauce principal D8 en el punto donde descarga la red pluvial.\n"
            "Estima el tiempo de tránsito Δt en el tramo de cauce abierto (Kirpich ≤ 1.5 km / Témez > 1.5 km / Manning)\n"
            "y habilita el Hidrograma Compuesto Mixto (Q_natural + Q_urbano) en el Paso 6."
        )
        urb_outer.addWidget(self.chk_urb_combined)

        self.w_urb_combined = QWidget(self.group_urban_cfg)
        comb_lay = QVBoxLayout(self.w_urb_combined)
        comb_lay.setContentsMargins(12, 2, 0, 2)
        comb_lay.setSpacing(4)

        comb_r1 = QHBoxLayout()
        self.cbo_urb_comb_mode = QComboBox(self.w_urb_combined)
        self.cbo_urb_comb_mode.addItem("Red pluvial → descarga a cauce D8 aguas abajo", "urban_to_channel")
        self.cbo_urb_comb_mode.addItem("Cauce D8 aguas arriba → entra a colector aguas abajo", "channel_to_urban")
        self.cbo_urb_ch_method = QComboBox(self.w_urb_combined)
        self.cbo_urb_ch_method.addItem("Tránsito cauce: Auto (Kirpich ≤ 1.5 km / Témez)", "auto")
        self.cbo_urb_ch_method.addItem("Tránsito cauce: Manning canal abierto", "manning")
        comb_r1.addWidget(self.cbo_urb_comb_mode, stretch=1)
        comb_r1.addWidget(self.cbo_urb_ch_method, stretch=1)
        comb_lay.addLayout(comb_r1)

        comb_r2 = QHBoxLayout()
        self.btn_pick_discharge = QPushButton("📍 Punto descarga en mapa", self.w_urb_combined)
        self.btn_pick_discharge.setToolTip("Haz clic en el lienzo de QGIS donde el colector pluvial descarga al cauce natural.")
        self.spn_urb_dx = QDoubleSpinBox(self.w_urb_combined)
        self.spn_urb_dx.setRange(-1e9, 1e9)
        self.spn_urb_dx.setDecimals(2)
        self.spn_urb_dx.setValue(0.0)
        self.spn_urb_dy = QDoubleSpinBox(self.w_urb_combined)
        self.spn_urb_dy.setRange(-1e9, 1e9)
        self.spn_urb_dy.setDecimals(2)
        self.spn_urb_dy.setValue(0.0)
        comb_r2.addWidget(self.btn_pick_discharge)
        comb_r2.addWidget(QLabel("X:"))
        comb_r2.addWidget(self.spn_urb_dx)
        comb_r2.addWidget(QLabel("Y:"))
        comb_r2.addWidget(self.spn_urb_dy)
        comb_lay.addLayout(comb_r2)

        self.w_urb_combined.setVisible(False)
        urb_outer.addWidget(self.w_urb_combined)

        self.group_urban_cfg.setVisible(False)
        left_col.addWidget(self.group_urban_cfg)

        self.cbo_basin_regime.currentIndexChanged.connect(self._sync_urban_controls)
        self.cbo_urb_section.currentIndexChanged.connect(self._sync_urban_controls)
        self.cbo_urb_material.currentIndexChanged.connect(self._on_urban_material_changed)
        self.cbo_urb_line_source.currentIndexChanged.connect(self._sync_urban_controls)
        self.chk_urb_custom_z.toggled.connect(self._sync_urban_controls)
        self.chk_urb_combined.toggled.connect(self._sync_urban_controls)
        self.spn_urb_dx.valueChanged.connect(self._on_discharge_coord_edited)
        self.spn_urb_dy.valueChanged.connect(self._on_discharge_coord_edited)
        self.btn_pick_discharge.clicked.connect(self.pick_discharge_point_requested.emit)
        self.btn_urb_browse.clicked.connect(self._on_urban_browse_clicked)
        self.btn_urb_template.clicked.connect(self._on_urban_template_clicked)

        self.table_morphometrics = QTableWidget(self)
        self.table_morphometrics.setColumnCount(4)
        self.table_morphometrics.setHorizontalHeaderLabels(["Parámetro", "Valor", "Unidad", "Interpretación"])
        hdr_m = self.table_morphometrics.horizontalHeader()
        hdr_m.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hdr_m.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr_m.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr_m.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table_morphometrics.setColumnWidth(0, 225)
        self.table_morphometrics.setWordWrap(True)
        self.table_morphometrics.verticalHeader().setVisible(False)
        self.table_morphometrics.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        left_col.addWidget(self.table_morphometrics, stretch=1)

        buttons_row = QHBoxLayout()
        self.btn_run_morphometrics = QPushButton("Calcular Parámetros Morfométricos", self)
        self.btn_run_morphometrics.setObjectName("btnRun")
        self.btn_export_csv = QPushButton("Exportar CSV", self)
        self.btn_export_csv.setEnabled(False)
        self.btn_export_html = QPushButton("Exportar Informe Morfométrico (HTML)", self)
        self.btn_export_html.setEnabled(False)
        self.btn_export_html.setVisible(False)
        buttons_row.addWidget(self.btn_run_morphometrics)
        buttons_row.addWidget(self.btn_export_csv)
        buttons_row.addWidget(self.btn_export_html)
        left_col.addLayout(buttons_row)

        layout.addLayout(left_col, stretch=3)

        # Columna derecha: sub-pestañas para los 4 gráficos morfométricos legibles a tamaño completo
        right_col = QVBoxLayout()
        self.morpho_plot_tabs = QTabWidget(self)

        w_hyps = QWidget(self)
        l_hyps = QVBoxLayout(w_hyps)
        self.fig_hypsometric = Figure(figsize=(4.4, 3.4), tight_layout=True)
        self.canvas_hypsometric = FigureCanvas(self.fig_hypsometric)
        l_hyps.addWidget(self.canvas_hypsometric)
        self.morpho_plot_tabs.addTab(w_hyps, "Hipsométrica")

        w_prof = QWidget(self)
        l_prof = QVBoxLayout(w_prof)
        self.fig_profile = Figure(figsize=(4.4, 3.4), tight_layout=True)
        self.canvas_profile = FigureCanvas(self.fig_profile)
        l_prof.addWidget(self.canvas_profile)
        self.morpho_plot_tabs.addTab(w_prof, "Perfil Cauce")

        w_width = QWidget(self)
        l_width = QVBoxLayout(w_width)
        self.fig_width_function = Figure(figsize=(4.4, 3.4), tight_layout=True)
        self.canvas_width_function = FigureCanvas(self.fig_width_function)
        l_width.addWidget(self.canvas_width_function)
        self.morpho_plot_tabs.addTab(w_width, "Ancho")

        w_sa = QWidget(self)
        l_sa = QVBoxLayout(w_sa)
        self.fig_threshold_area = Figure(figsize=(4.4, 3.4), tight_layout=True)
        self.canvas_threshold_area = FigureCanvas(self.fig_threshold_area)
        l_sa.addWidget(self.canvas_threshold_area)
        self.morpho_plot_tabs.addTab(w_sa, "Área Umbral S–A")

        right_col.addWidget(self.morpho_plot_tabs, stretch=1)
        layout.addLayout(right_col, stretch=2)

        self.btn_export_csv.clicked.connect(self._on_export_csv_clicked)
        self.btn_export_html.clicked.connect(self._on_export_html_clicked)
        self._last_morphometrics_results = None

    def _sync_urban_controls(self):
        mode = self.cbo_basin_regime.currentData() or "natural"
        if mode == "urban_level1":
            self.group_urban_cfg.setVisible(True)
            self.stack_urban.setCurrentIndex(0)
        elif mode == "urban_level2":
            self.group_urban_cfg.setVisible(True)
            self.stack_urban.setCurrentIndex(1)
        else:
            self.group_urban_cfg.setVisible(False)

        sec = self.cbo_urb_section.currentData() or "circular"
        self.spn_urb_height.setEnabled(sec in ("rectangular", "trapezoidal"))

        line_src = str(self.cbo_urb_line_source.currentData() or "d8")
        is_line = (line_src == "qgis_line")
        is_manual = (line_src == "manual")
        self.cbo_urb_line_layer.setVisible(is_line)
        self.lbl_urb_invert_depth.setVisible(is_line)
        self.spn_urb_invert_depth.setVisible(is_line)
        self.spn_urb_len_m.setVisible(is_manual)

        use_z = self.chk_urb_custom_z.isChecked()
        self.spn_urb_z_ini.setEnabled(use_z)
        self.spn_urb_z_fin.setEnabled(use_z)

        self.w_urb_combined.setVisible(self.chk_urb_combined.isChecked())

    def _on_discharge_coord_edited(self):
        if self.spn_urb_dx.value() != 0.0 or self.spn_urb_dy.value() != 0.0:
            self._discharge_point_set = True

    def set_discharge_point(self, x: float, y: float):
        """Establece el punto de descarga pluvial sobre el cauce D8 desde el lienzo de QGIS."""
        self.chk_urb_combined.setChecked(True)
        self.spn_urb_dx.blockSignals(True)
        self.spn_urb_dy.blockSignals(True)
        self.spn_urb_dx.setValue(float(x))
        self.spn_urb_dy.setValue(float(y))
        self.spn_urb_dx.blockSignals(False)
        self.spn_urb_dy.blockSignals(False)
        self._discharge_point_set = True
        self._sync_urban_controls()

    def _on_urban_material_changed(self):
        mkey = self.cbo_urb_material.currentData()
        spec = URBAN_MATERIALS.get(str(mkey or ""), {})
        if "manning_n" in spec:
            self.spn_urb_n.setValue(float(spec["manning_n"]))

    def _on_urban_browse_clicked(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Seleccionar Red Pluvial Urbana (Excel / CSV / EPA SWMM)",
            "",
            "Red Pluvial (*.xlsx *.csv *.inp);;Todos (*.*)",
        )
        if path:
            self.txt_urb_file.setText(path)

    def _on_urban_template_clicked(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Guardar Plantilla de Red Pluvial Urbana",
            "plantilla_red_pluvial_hydrotorrens.xlsx",
            "Excel (*.xlsx);;CSV (*.csv)",
        )
        if not path:
            return
        try:
            saved = generate_urban_template_xlsx(path)
            self.txt_urb_file.setText(saved)
            QMessageBox.information(
                self,
                "HydroTorrens",
                f"Plantilla de red pluvial creada y cargada:\n{saved}\n\n"
                "Edita la hoja «Red_Pluvial» con tus tramos reales y presiona "
                "«Calcular Parámetros Morfométricos».",
            )
        except Exception as err:
            QMessageBox.warning(self, "HydroTorrens", f"No se pudo crear la plantilla:\n{err}")

    def get_morphometrics_inputs(self) -> dict:
        mode = self.cbo_basin_regime.currentData() or "natural"
        urban_cfg = None
        if mode == "urban_level1":
            sec = str(self.cbo_urb_section.currentData() or "circular")
            dim1 = float(self.spn_urb_diam.value())
            dim2 = float(self.spn_urb_height.value())
            line_src = str(self.cbo_urb_line_source.currentData() or "d8")
            line_lyr = self.cbo_urb_line_layer.currentLayer() if line_src == "qgis_line" else None
            urban_cfg = {
                "mode": "urban_level1",
                "t_entry_min": float(self.spn_urb_te.value()),
                "fill_ratio": float(self.spn_urb_yd.value()),
                "n_manholes": int(self.spn_urb_manholes.value()),
                "k_manhole_avg": float(self.spn_urb_km.value()),
                "section_type": sec,
                "diameter_m": dim1 if sec == "circular" else None,
                "width_m": dim1 if sec != "circular" else None,
                "height_m": dim2 if sec != "circular" else None,
                "material": str(self.cbo_urb_material.currentData() or "concreto"),
                "manning_n": float(self.spn_urb_n.value()),
                "line_source": line_src,
                "line_layer": line_lyr,
                "line_layer_name": line_lyr.name() if line_lyr is not None else "",
                "invert_depth_m": float(self.spn_urb_invert_depth.value()),
                "use_custom_length": (line_src == "manual"),
                "length_m": float(self.spn_urb_len_m.value()) if line_src == "manual" else None,
                "use_custom_elevations": bool(self.chk_urb_custom_z.isChecked()),
                "z_start_m": float(self.spn_urb_z_ini.value()) if self.chk_urb_custom_z.isChecked() else None,
                "z_end_m": float(self.spn_urb_z_fin.value()) if self.chk_urb_custom_z.isChecked() else None,
            }
        elif mode == "urban_level2":
            urban_cfg = {
                "mode": "urban_level2",
                "network_file": self.txt_urb_file.text().strip(),
                "t_entry_min": float(self.spn_urb_l2_te.value()),
                "outlet_node": self.txt_urb_outlet.text().strip() or None,
            }

        if urban_cfg is not None and self.chk_urb_combined.isChecked():
            has_pt = bool(
                self._discharge_point_set
                or self.spn_urb_dx.value() != 0.0
                or self.spn_urb_dy.value() != 0.0
            )
            urban_cfg["combined_enabled"] = has_pt
            urban_cfg["combined_mode"] = str(self.cbo_urb_comb_mode.currentData() or "urban_to_channel")
            urban_cfg["channel_method"] = str(self.cbo_urb_ch_method.currentData() or "auto")
            urban_cfg["discharge_x"] = float(self.spn_urb_dx.value()) if has_pt else None
            urban_cfg["discharge_y"] = float(self.spn_urb_dy.value()) if has_pt else None

        return {
            "curve_number": float(self.spn_cn.value()) if self.chk_use_cn.isChecked() else None,
            "urban_config": urban_cfg,
        }

    def _on_export_csv_clicked(self):
        if not self._last_morphometrics_results:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar Parámetros Morfométricos", "parametros_morfometricos.csv",
            "CSV (*.csv)"
        )
        if not path:
            return
        try:
            self._write_morphometrics_csv(path, self._last_morphometrics_results)
            QMessageBox.information(self, "HydroTorrens", f"Parámetros exportados a:\n{path}")
        except Exception as err:
            QMessageBox.warning(self, "HydroTorrens", f"No se pudo exportar el CSV:\n{err}")

    @staticmethod
    def _write_morphometrics_csv(path: str, results: dict):
        import csv
        with open(path, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(["Categoría", "Parámetro", "Valor", "Unidad", "Interpretación"])
            for category, label, value, unit, interpretation in HydroTorrensDialog._flatten_morphometrics(results):
                writer.writerow([category, label, value, unit, interpretation])

    def _on_export_html_clicked(self):
        if not self._last_morphometrics_results:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar Reporte Gráfico", "reporte_morfometrico.html",
            "HTML (*.html)"
        )
        if not path:
            return
        try:
            maps_gen = self._write_morphometrics_html(path, self._last_morphometrics_results)
            extra = ""
            if maps_gen and any(m.get("png_400") for m in maps_gen.values()):
                import os
                extra = f"\n\nLáminas 400 DPI (PNG/PDF) guardadas en:\n{os.path.join(os.path.dirname(path), 'mapas')}"
            QMessageBox.information(self, "HydroTorrens", f"Reporte exportado a:\n{path}{extra}")
        except Exception as err:
            QMessageBox.warning(self, "HydroTorrens", f"No se pudo exportar el HTML:\n{err}")

    def _fig_to_base64(self, fig) -> str:
        import io
        import base64
        buf = io.BytesIO()
        fig.savefig(buf, format='png', dpi=140, bbox_inches='tight')
        buf.seek(0)
        return base64.b64encode(buf.read()).decode('ascii')

    @staticmethod
    def _fmt_num(value, spec: str = "{:.3f}", default: str = "—") -> str:
        if value is None:
            return default
        try:
            return spec.format(value)
        except (ValueError, TypeError):
            return str(value)

    def _write_morphometrics_html(self, path: str, results: dict):
        """Delega la generación del informe morfométrico HTML completo (con mapas QgsPrintLayout)."""
        import os

        map_figures = None
        subbasins_summary = None
        provider = getattr(self, "_map_context_provider", None)
        if callable(provider):
            ctx = provider()
            prefs = get_saved_map_prefs()
            if ctx:
                subbasins_summary = ctx.get("subbasins_summary")
                if prefs.get("include_maps", True):
                    plates_dir = os.path.join(os.path.dirname(path), "mapas") if prefs.get("export_400dpi", True) else None
                    map_figures = ReportMapGenerator.build_morphometrics_maps(
                        ctx,
                        results,
                        style_key=prefs["style"],
                        plates_dir=plates_dir,
                        export_400dpi=prefs.get("export_400dpi", True),
                        log_callback=self.log_message,
                    )
        MorphometricsReportBuilder.write_report(
            path,
            results,
            map_figures=map_figures,
            subbasins_summary=subbasins_summary,
        )
        return map_figures

    def set_map_context_provider(self, provider) -> None:
        """Registra el proveedor de rutas de capas del estudio activo para mapas de reporte."""
        self._map_context_provider = provider
        if hasattr(self, "tab_rational") and self.tab_rational is not None:
            self.tab_rational.set_map_context_provider(provider, log_callback=self.log_message)

    def display_morphometrics(self, results: dict):
        """Puebla la tabla y los gráficos con el resultado de MorphometricsEngine.compute_all()."""
        from ..core.i18n import localize_matplotlib_figure, tr_text

        self._last_morphometrics_results = results
        self.btn_export_csv.setEnabled(True)
        self.btn_export_html.setEnabled(True)

        rows = self._flatten_morphometrics(results)
        self.table_morphometrics.setRowCount(0)
        current_category = None
        for category, label, value, unit, interpretation in rows:
            cat_disp = tr_text(category)
            lbl_disp = tr_text(label)
            unit_disp = tr_text(unit)
            interp_disp = tr_text(interpretation)
            if category != current_category:
                current_category = category
                header_row = self.table_morphometrics.rowCount()
                self.table_morphometrics.insertRow(header_row)
                header_item = QTableWidgetItem(cat_disp)
                header_item.setBackground(Qt.GlobalColor.lightGray)
                header_item.setForeground(Qt.GlobalColor.black)
                font = header_item.font()
                font.setBold(True)
                header_item.setFont(font)
                self.table_morphometrics.setItem(header_row, 0, header_item)
                self.table_morphometrics.setSpan(header_row, 0, 1, 4)

            row = self.table_morphometrics.rowCount()
            self.table_morphometrics.insertRow(row)
            self.table_morphometrics.setItem(row, 0, QTableWidgetItem(f"  {lbl_disp}"))
            self.table_morphometrics.setItem(row, 1, QTableWidgetItem(str(value)))
            self.table_morphometrics.setItem(row, 2, QTableWidgetItem(unit_disp))
            interp_item = QTableWidgetItem(interp_disp)
            if interp_disp:
                interp_item.setToolTip(interp_disp)
                interp_item.setForeground(Qt.GlobalColor.darkBlue)
                font = interp_item.font()
                font.setItalic(True)
                interp_item.setFont(font)
            self.table_morphometrics.setItem(row, 3, interp_item)

        self.table_morphometrics.resizeRowsToContents()

        self._plot_hypsometric_curve(
            results.get('relief', {}).get('hypsometric_curve', []),
            hi=results.get('relief', {}).get('hypsometric_integral'),
        )
        self._plot_longitudinal_profile(
            results.get('main_channel', {}).get('longitudinal_profile', []),
            main_channel=results.get('main_channel', {}),
        )
        self._plot_width_function(
            results.get('width_function', []),
            width_spatial_map=results.get('width_spatial_map'),
        )
        self._plot_threshold_area_curve(results.get('threshold_area', {}))
        for fig, canvas in (
            (self.fig_hypsometric, self.canvas_hypsometric),
            (self.fig_profile, self.canvas_profile),
            (self.fig_width_function, self.canvas_width_function),
            (self.fig_threshold_area, self.canvas_threshold_area),
        ):
            localize_matplotlib_figure(fig)
            canvas.draw()

    def _plot_hypsometric_curve(self, curve: list, hi=None):
        self.fig_hypsometric.clear()
        ax = self.fig_hypsometric.add_subplot(111)
        refs = MorphometricsEngine.hypsometric_reference_curves()
        ax.plot([p[0] for p in refs["young"]], [p[1] for p in refs["young"]], "--", color="#e69f00", linewidth=1.1, label="Joven (HI>0.60)")
        ax.plot([p[0] for p in refs["mature"]], [p[1] for p in refs["mature"]], "-.", color="#64748b", linewidth=1.1, label="Madura (HI=0.50)")
        ax.plot([p[0] for p in refs["old"]], [p[1] for p in refs["old"]], ":", color="#009e73", linewidth=1.2, label="Vieja (HI<0.35)")
        if curve:
            x = [p['relative_area'] for p in curve]
            y = [p['relative_elevation'] for p in curve]
            lbl = f"Cuenca (HI={hi:.3f})" if hi is not None else "Cuenca"
            ax.plot(x, y, color="#0072b2", linewidth=2.0, label=lbl)
            ax.fill_between(x, y, alpha=0.14, color="#56b4e9")
        if hi is not None:
            stage = MorphometricInterpreter.interpret_hi(hi).split("(")[0].strip()
            ax.set_title(f"{stage} · HI = {hi:.3f}", fontsize=8.8)
        ax.set_xlabel("Área relativa (a/A)", fontsize=8)
        ax.set_ylabel("Elevación relativa (h/H)", fontsize=8)
        ax.tick_params(labelsize=7.5)
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
        ax.legend(fontsize=6.8, loc="lower left")
        ax.grid(alpha=0.3)
        self.canvas_hypsometric.draw()

    def _plot_longitudinal_profile(self, profile: list, main_channel: dict = None):
        import numpy as np

        self.fig_profile.clear()
        ax = self.fig_profile.add_subplot(111)
        if profile:
            x = np.array([p[0] / 1000.0 for p in profile], dtype=float)
            y = np.array([p[1] for p in profile], dtype=float)
            ax.plot(x, y, color="#009e73", linewidth=1.9, label="Perfil cauce")
            ax.fill_between(x, y, float(np.min(y)), alpha=0.10, color="#009e73")
            if len(x) >= 2:
                coef = np.polyfit(x, y, 1)
                s_rl = (main_channel or {}).get("slope_lr_pct")
                rl_lbl = f"RL ({s_rl:.2f}%)" if s_rl is not None else "Compensada RL"
                ax.plot(x, coef[0] * x + coef[1], "--", color="#d55e00", linewidth=1.2, label=rl_lbl)
            s_ts = (main_channel or {}).get("slope_ts_pct")
            if s_ts is not None:
                ax.set_title(f"Perfil Longitudinal · S_TS = {s_ts:.2f}%", fontsize=8.8)
            ax.legend(fontsize=7.0, loc="upper right")
        ax.set_xlabel("Distancia desde la cabecera (km)", fontsize=8)
        ax.set_ylabel("Elevación (m)", fontsize=8)
        ax.tick_params(labelsize=7.5)
        ax.grid(alpha=0.3)
        self.canvas_profile.draw()

    def _plot_width_function(self, stations: list, width_spatial_map: dict = None):
        import numpy as np
        from matplotlib.colors import LinearSegmentedColormap

        self.fig_width_function.clear()
        wsm = width_spatial_map or {}
        if wsm.get("available") and wsm.get("dist_q") and wsm.get("bins_x_km"):
            cmap_iso = LinearSegmentedColormap.from_list(
                "hydro_isodist",
                ["#0c4a6e", "#0284c7", "#38bdf8", "#a7f3d0", "#fde68a", "#f59e0b", "#c2410c"],
            )
            dist_q = np.asarray(wsm["dist_q"], dtype=float)
            max_d_km = max(float(wsm.get("max_distance_km") or 1.0), 1e-4)
            dist_grid = np.where(dist_q >= 0.0, (dist_q / 1000.0) * max_d_km, np.nan)
            extent = [float(v) for v in wsm["extent"]]

            ax_m = self.fig_width_function.add_subplot(211)
            ax_m.imshow(dist_grid, extent=extent, origin="upper", cmap=cmap_iso, vmin=0.0, vmax=max_d_km, interpolation="bilinear")
            for ln in (wsm.get("main_channel_lines") or []):
                if len(ln) >= 2:
                    ax_m.plot([p[0] for p in ln], [p[1] for p in ln], color="#ffffff", linewidth=1.8, alpha=0.85)
                    ax_m.plot([p[0] for p in ln], [p[1] for p in ln], color="#0072b2", linewidth=1.1)
            for ring in (wsm.get("basin_rings") or []):
                if len(ring) >= 3:
                    ax_m.plot([p[0] for p in ring], [p[1] for p in ring], color="#0e2841", linewidth=1.1)
            pour_xy = wsm.get("pour_xy")
            if pour_xy and len(pour_xy) == 2:
                ax_m.scatter([float(pour_xy[0])], [float(pour_xy[1])], s=28, color="#dc2626", edgecolor="#ffffff", linewidth=0.9, zorder=8)
            ax_m.set_aspect("equal")
            ax_m.set_title("Isodistancias (x) y Función de Ancho W(x)", fontsize=8.3)
            ax_m.set_xticks([])
            ax_m.set_yticks([])
            for sp in ("top", "right", "bottom", "left"):
                ax_m.spines[sp].set_visible(False)

            ax_c = self.fig_width_function.add_subplot(212)
            bx = np.asarray(wsm["bins_x_km"], dtype=float)
            bw = np.asarray(wsm["bins_w_km"], dtype=float)
            bin_w = float(wsm.get("bin_width_km") or (bx[1] - bx[0] if bx.size > 1 else 0.1))
            bar_cols = [cmap_iso(float(np.clip(v / max_d_km, 0.0, 1.0))) for v in bx]
            ax_c.bar(bx, bw, width=bin_w * 0.9, color=bar_cols, alpha=0.78, edgecolor="#ffffff", linewidth=0.3)
            ax_c.plot(bx, bw, "-", color="#0e2841", linewidth=1.5)
            pk_d = float(wsm.get("peak_distance_km") or bx[int(np.argmax(bw))])
            ax_c.axvline(pk_d, color="#d55e00", linestyle="--", linewidth=1.0)
            ax_c.set_xlabel("Distancia hidráulica al cierre x (km)", fontsize=7.6)
            ax_c.set_ylabel("W(x) = dA/dx (km)", fontsize=7.6)
            ax_c.tick_params(labelsize=7.0)
            ax_c.grid(alpha=0.28)
            ax_c.spines["top"].set_visible(False)
            ax_c.spines["right"].set_visible(False)
            self.canvas_width_function.draw()
            return

        ax = self.fig_width_function.add_subplot(111)
        if stations:
            x = [s['distance_km'] for s in stations]
            y = [s['width_km'] for s in stations]
            ax.plot(x, y, color="#0e2841", linewidth=1.8)
            ax.fill_between(x, y, alpha=0.16, color="#0284c7")
        ax.set_xlabel("Distancia desde la salida (km)", fontsize=8)
        ax.set_ylabel("Ancho equivalente W(x) (km)", fontsize=8)
        ax.tick_params(labelsize=7.5)
        ax.grid(alpha=0.3)
        self.canvas_width_function.draw()

    def _plot_threshold_area_curve(self, sa: dict):
        import numpy as np

        self.fig_threshold_area.clear()
        if not sa or not sa.get("available") or not sa.get("bins"):
            ax = self.fig_threshold_area.add_subplot(111)
            ax.text(0.5, 0.5, "Sin curva S–A disponible\n(requiere Acumulación de Flujo)", ha="center", va="center", fontsize=8.2, color="#64748b")
            ax.axis("off")
            self.canvas_threshold_area.draw()
            return

        bins = sa["bins"]
        sens = sa.get("sensitivity_curve") or []
        ax1 = self.fig_threshold_area.add_subplot(211 if sens else 111)
        ax_vals = [b["area_km2"] for b in bins]
        sy_vals = [b["slope_mm"] for b in bins]
        sm_vals = [b.get("slope_smooth_mm", b["slope_mm"]) for b in bins]
        ax1.scatter(ax_vals, sy_vals, s=12, color="#64748b", alpha=0.6, label="Mediana bin")
        ax1.plot(ax_vals, sm_vals, "-", color="#0072b2", linewidth=1.6, label="S(A) suavizada")
        au_km2 = sa.get("threshold_area_km2")
        theta = sa.get("flint_theta")
        ks = sa.get("flint_ks")
        flint_ok = bool(sa.get("flint_resolved", True))
        sec_pk = sa.get("secondary_fluvial_peak") or None
        au_ha_val = float(sa.get("threshold_area_ha", 0.0) or 0.0)
        au_lbl = f"{au_ha_val:.4f}" if au_ha_val < 0.1 else f"{au_ha_val:.2f}"
        if flint_ok and au_km2:
            if ks and theta:
                fluv_cap = float(sec_pk["area_km2"]) * 0.7 if sec_pk else float(au_km2) * (10.0 ** 1.8)
                fluv_x = np.array([a for a in ax_vals if float(au_km2) <= a <= fluv_cap], dtype=float)
                if fluv_x.size >= 2:
                    ax1.plot(fluv_x, ks * (fluv_x ** (-theta)), "--", color="#009e73" if sec_pk else "#d55e00", linewidth=1.2, label=f"θ={theta:.2f}")
            ax1.axvline(au_km2, color="#009e73", linestyle=":", linewidth=1.4, label=f"1.º pico={au_lbl} ha" if sec_pk else f"Au={au_lbl} ha")
            if sec_pk and sec_pk.get("area_km2"):
                ax1.axvline(float(sec_pk["area_km2"]), color="#d55e00", linestyle="--", linewidth=1.3, label=f"2.º pico={float(sec_pk['area_ha']):.2f} ha")
        ax1.set_xscale("log")
        ax1.set_yscale("log")
        ax1.set_ylabel("Pendiente S (m/m)", fontsize=7.5)
        if flint_ok and sec_pk:
            ax1.set_title(f"S–A Doble Escala · {au_lbl} / {float(sec_pk['area_ha']):.2f} ha", fontsize=8.1)
        elif flint_ok and theta is not None:
            ax1.set_title(f"Curva S–A · Au={au_lbl} ha · θ={float(theta):.2f}", fontsize=8.3)
        else:
            ax1.set_title("Curva S–A (ver codo Dd abajo)", fontsize=8.3)
        ax1.tick_params(labelsize=7.0)
        ax1.legend(fontsize=6.2, loc="lower left")
        ax1.grid(True, which="both", alpha=0.25)

        if sens:
            ax2 = self.fig_threshold_area.add_subplot(212)
            ax2.plot([p["threshold_ha"] for p in sens], [p["drainage_density_km_km2"] for p in sens], "o-", color="#156082", markersize=2.6, linewidth=1.3)
            dd_elb = sa.get("dd_elbow_ha") or sa.get("threshold_area_ha")
            if dd_elb:
                ax2.axvline(float(dd_elb), color="#009e73", linestyle=":", linewidth=1.3)
            ax2.set_xscale("log")
            ax2.set_xlabel("Área umbral Au (ha)", fontsize=7.5)
            ax2.set_ylabel("Dd (km/km²)", fontsize=7.5)
            ax2.tick_params(labelsize=7.0)
            ax2.grid(True, which="both", alpha=0.25)
        self.canvas_threshold_area.draw()

    @staticmethod
    def _flatten_morphometrics(results: dict) -> list:
        """Delega en MorphometricsReportBuilder para mantener 100 % consistencia entre GUI, CSV y HTML."""
        return MorphometricsReportBuilder.build_parameter_rows(results)

    def set_morphometrics_ready(self, is_ready: bool):
        """
        Habilita/deshabilita el cálculo de Parámetros Morfométricos. El
        controlador llama a esto con True justo después de una
        Delimitación de Cuenca exitosa.
        """
        from ..core.i18n import set_localized_text

        self._morphometrics_ready = is_ready
        self.btn_run_morphometrics.setEnabled(is_ready and not self._is_running)
        if is_ready:
            set_localized_text(
                self.lbl_morphometrics_prereq,
                "Cuenca Delimitada lista. Presiona \"Calcular Parámetros "
                "Morfométricos\" para obtener los 7 grupos (55 parámetros), "
                "la curva de Área Umbral S–A y Tiempos de Concentración en minutos.",
            )
        else:
            set_localized_text(
                self.lbl_morphometrics_prereq,
                "⚠️ Primero completa la pestaña \"2. Delimitación de Cuenca\" "
                "— estos parámetros se calculan sobre la Cuenca Delimitada y "
                "su Red de Drenaje recortada.",
            )

    # -------------------------------------------------------------------
    # PESTAÑA 4: COBERTURA DE LA TIERRA (IDEAM WFS / HÍBRIDO 10 m + OSM)
    # -------------------------------------------------------------------
    def _build_land_cover_tab(self):
        outer = QVBoxLayout(self.tab_land_cover)
        outer.setContentsMargins(0, 0, 0, 0)
        inner = QWidget(self.tab_land_cover)
        outer.addWidget(wrap_in_scroll_area(inner, self.tab_land_cover))
        layout = QHBoxLayout(inner)

        left_col = QVBoxLayout()

        self.lbl_land_cover_prereq = QLabel()
        self.lbl_land_cover_prereq.setWordWrap(True)
        self.lbl_land_cover_prereq.setStyleSheet(
            "background-color: #fff3cd; color: #664d03; padding: 6px; border-radius: 4px;"
        )
        left_col.addWidget(self.lbl_land_cover_prereq)

        group_land_cover = QGroupBox("Fuente de Cobertura (CORINE Land Cover Colombia) y CN")
        form_land_cover = QFormLayout(group_land_cover)

        self.cbo_land_cover_source = QComboBox(self)
        self.cbo_land_cover_source.addItem("Híbrido Alta Resolución (ESA WorldCover 10 m + OSM → CLC)", "hybrid_10m")
        self.cbo_land_cover_source.addItem("IDEAM WFS (CLC 1:100 000 — cuencas medianas/grandes)", "ideam_wfs")
        self.cbo_land_cover_source.addItem("Capa vectorial propia / editada (CLC local)", "custom_vector")
        form_land_cover.addRow(QLabel("Fuente:"), self.cbo_land_cover_source)

        self.cbo_land_cover_field = QComboBox(self)
        for _field_name, _field_label in LandCoverFetcher.CLASSIFICATION_FIELDS:
            self.cbo_land_cover_field.addItem(_field_label, _field_name)
        self.cbo_land_cover_field.setCurrentIndex(2)  # Nivel 3, por defecto
        self.lbl_lc_ideam_level = QLabel("Nivel IDEAM:")
        form_land_cover.addRow(self.lbl_lc_ideam_level, self.cbo_land_cover_field)

        hybrid_row = QHBoxLayout()
        self.cbo_lc_hybrid_level = QComboBox(self)
        self.cbo_lc_hybrid_level.addItem("Nivel 1 (5 macro-grupos)", 1)
        self.cbo_lc_hybrid_level.addItem("Nivel 2 (grupos)", 2)
        self.cbo_lc_hybrid_level.addItem("Nivel 3 (detallado — recomendado)", 3)
        self.cbo_lc_hybrid_level.setCurrentIndex(2)
        self.chk_lc_osm = QCheckBox("Incluir edificios y vías OSM (urbano/rural)", self)
        self.chk_lc_osm.setChecked(True)
        hybrid_row.addWidget(self.cbo_lc_hybrid_level)
        hybrid_row.addWidget(self.chk_lc_osm)
        self.lbl_lc_hybrid_opts = QLabel("Nivel Híbrido:")
        form_land_cover.addRow(self.lbl_lc_hybrid_opts, hybrid_row)

        self.chk_lc_smooth = QCheckBox(
            "Suavizar contornos ráster (eliminar recuadros 10 m, sin huecos en bordes)", self
        )
        self.chk_lc_smooth.setChecked(True)
        form_land_cover.addRow(QLabel(""), self.chk_lc_smooth)

        custom_row = QHBoxLayout()
        self.cbo_lc_custom_layer = QgsMapLayerComboBox(self)
        self.cbo_lc_custom_layer.setFilters(QgsMapLayerProxyModel.Filter.PolygonLayer)
        self.cbo_lc_custom_field = QComboBox(self)
        self.cbo_lc_custom_field.setToolTip("Campo con código CLC (ej. COD_CLC, codigo, CATEGORIA)")
        custom_row.addWidget(self.cbo_lc_custom_layer, stretch=2)
        custom_row.addWidget(QLabel("Campo CLC:"))
        custom_row.addWidget(self.cbo_lc_custom_field, stretch=1)
        self.lbl_lc_custom_opts = QLabel("Capa Propia:")
        form_land_cover.addRow(self.lbl_lc_custom_opts, custom_row)

        cn_row = QHBoxLayout()
        self.chk_lc_compute_cn = QCheckBox("Calcular CN automático (USDA-NRCS TR-55 — para Pasos 4 y 6)", self)
        self.chk_lc_compute_cn.setChecked(True)
        self.cbo_lc_hsg = QComboBox(self)
        for h_code, h_label in HSG_OPTIONS:
            self.cbo_lc_hsg.addItem(h_label, h_code)
        self.cbo_lc_hsg.setCurrentIndex(1)  # HSG B por defecto
        self.cbo_lc_hsg.setEnabled(True)
        cn_row.addWidget(self.chk_lc_compute_cn)
        cn_row.addWidget(self.cbo_lc_hsg, stretch=1)
        form_land_cover.addRow(QLabel("Número de Curva:"), cn_row)

        self.chk_lc_compute_c = QCheckBox(
            "Calcular Coeficiente de Escorrentía C (Suárez, 2001 — cruce con pendientes, para Paso 6)",
            self,
        )
        self.chk_lc_compute_c.setChecked(True)
        form_land_cover.addRow(QLabel("Escorrentía C:"), self.chk_lc_compute_c)

        rough_row = QHBoxLayout()
        self.chk_lc_compute_roughness = QCheckBox(
            "Calcular Rugosidad Hidráulica 2D (Manning n editable — SHP HEC-RAS / Iber)",
            self,
        )
        self.chk_lc_compute_roughness.setChecked(True)
        self.cbo_lc_roughness_alt = QComboBox(self)
        self.cbo_lc_roughness_alt.addItem("Strickler Ks = 1/n (TELEMAC)", "strickler")
        self.cbo_lc_roughness_alt.addItem("Nikuradse ks (Delft3D)", "nikuradse")
        self.cbo_lc_roughness_alt.addItem("Solo Manning n (HEC-RAS / Iber)", "none")
        rough_row.addWidget(self.chk_lc_compute_roughness)
        rough_row.addWidget(self.cbo_lc_roughness_alt, stretch=1)
        form_land_cover.addRow(QLabel("Rugosidad 2D:"), rough_row)

        self.cbo_land_cover_source.currentIndexChanged.connect(self._sync_land_cover_controls)
        self.cbo_lc_custom_layer.layerChanged.connect(self._populate_custom_lc_fields)
        self.chk_lc_compute_cn.toggled.connect(self._sync_land_cover_controls)
        self.chk_lc_compute_roughness.toggled.connect(self._sync_land_cover_controls)
        self.cbo_lc_roughness_alt.currentIndexChanged.connect(self._on_roughness_alt_changed)
        self._populate_custom_lc_fields(self.cbo_lc_custom_layer.currentLayer())
        self._sync_land_cover_controls()

        left_col.addWidget(group_land_cover)

        # Banner de resumen CN + botón de salto directo a Paso 4 (Morfometría)
        cn_bar = QHBoxLayout()
        self.lbl_lc_cn_summary = QLabel("CN automático activo: al finalizar se hereda automáticamente a Paso 4 (Tc USDA-NRCS) y Paso 6 (Hidrogramas Unitarios).")
        self.lbl_lc_cn_summary.setWordWrap(True)
        self.lbl_lc_cn_summary.setStyleSheet(
            "background-color: #f1f5f9; color: #334155; padding: 5px 8px; border-radius: 4px; font-size: 10.5px;"
        )
        self.btn_apply_cn_to_tc = QPushButton("Continuar a Paso 4 (Tc USDA-NRCS)", self)
        self.btn_apply_cn_to_tc.setEnabled(False)
        self.btn_apply_cn_to_tc.clicked.connect(self._on_apply_cn_to_tc_clicked)
        cn_bar.addWidget(self.lbl_lc_cn_summary, stretch=1)
        cn_bar.addWidget(self.btn_apply_cn_to_tc)
        left_col.addLayout(cn_bar)

        self.table_land_cover = QTableWidget(self)
        self.table_land_cover.setColumnCount(4)
        self.table_land_cover.setHorizontalHeaderLabels(["Código", "Cobertura", "Área (km²)", "% de la Cuenca"])
        self.table_land_cover.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table_land_cover.verticalHeader().setVisible(False)
        self.table_land_cover.setEditTriggers(
            QTableWidget.EditTrigger.DoubleClicked
            | QTableWidget.EditTrigger.SelectedClicked
            | QTableWidget.EditTrigger.EditKeyPressed
        )
        self._manning_delegate = _ManningSpinDelegate(self.table_land_cover)
        self._lc_manning_col_idx = -1
        self._lc_table_updating = False
        self._lc_roughness_overrides = {}
        self.table_land_cover.itemChanged.connect(self._on_land_cover_item_changed)
        left_col.addWidget(self.table_land_cover, stretch=1)

        buttons_row = QHBoxLayout()
        self.btn_run_land_cover = QPushButton("Obtener Cobertura de la Tierra", self)
        self.btn_run_land_cover.setObjectName("btnRun")
        self.btn_export_land_cover_csv = QPushButton("Exportar CSV", self)
        self.btn_export_land_cover_csv.setEnabled(False)
        self.btn_export_land_cover_html = QPushButton("Exportar Informe HTML", self)
        self.btn_export_land_cover_html.setEnabled(False)
        self.btn_export_land_cover_html.setVisible(False)
        buttons_row.addWidget(self.btn_run_land_cover)
        buttons_row.addWidget(self.btn_export_land_cover_csv)
        buttons_row.addWidget(self.btn_export_land_cover_html)
        left_col.addLayout(buttons_row)

        rough_btns_row = QHBoxLayout()
        self.btn_export_roughness_shp = QPushButton(
            "Actualizar / Exportar SHP Rugosidad (HEC-RAS / Iber)", self
        )
        self.btn_export_roughness_shp.setEnabled(False)
        self.btn_reset_roughness = QPushButton("Restaurar n sugeridos", self)
        self.btn_reset_roughness.setEnabled(False)
        rough_btns_row.addWidget(self.btn_export_roughness_shp, stretch=2)
        rough_btns_row.addWidget(self.btn_reset_roughness, stretch=1)
        left_col.addLayout(rough_btns_row)

        layout.addLayout(left_col, stretch=3)

        right_col = QVBoxLayout()

        group_chart = QGroupBox("Distribución de Coberturas")
        layout_chart = QVBoxLayout(group_chart)
        self.fig_land_cover = Figure(figsize=(4.4, 4.2))
        self.canvas_land_cover = FigureCanvas(self.fig_land_cover)
        self.canvas_land_cover.setMinimumWidth(260)
        layout_chart.addWidget(self.canvas_land_cover)
        right_col.addWidget(group_chart, stretch=2)

        group_help = QGroupBox("Guía Técnica")
        layout_help = QVBoxLayout(group_help)
        txt_help = QTextBrowser(self)
        _lc_html = """
        <style>
            body { font-family: "Segoe UI", sans-serif; font-size: 11px; line-height: 1.4; color: #0f172a; background-color: #ffffff; }
            p, li { color: #0f172a; }
            h4 { color: #156082; margin-top: 8px; margin-bottom: 4px; }
            b { color: #0f172a; }
        </style>
        <h4>Cobertura de la Tierra (CLC Colombia)</h4>
        <ul>
            <li><b>IDEAM WFS (1:100 000):</b> cobertura oficial nacional CORINE Land Cover
            (unidad mínima 25 ha), ideal para cuencas medianas y grandes (&gt; 10 km²).</li>
            <li><b>Híbrido Alta Resolución (10 m + OSM):</b> recomendado para <b>microcuencas</b>
            (&lt; 10 km²). Combina ESA WorldCover (10 m) con suavizado subpíxel, sellado exacto
            de bordes y huellas de edificios y red vial urbana/rural (incl. <i>track</i>) de OpenStreetMap.</li>
            <li><b>Capa vectorial propia / editada (CLC local):</b> permite tomar el borrador híbrido
            corregido sobre ortofoto o una capa digitalizada propia, recortarla a la cuenca y recalcular
            áreas, CN ponderado (TR-55) e Informe HTML con un clic.</li>
            <li><b>CN automático (USDA-NRCS TR-55):</b> estima el Número de Curva ponderado
            según el Grupo Hidrológico de Suelo (HSG A–D) y se sincroniza automáticamente
            con el <b>Paso 4</b> (Tc USDA-NRCS Lag) y el <b>Paso 6</b> (Hidrogramas Unitarios).</li>
            <li><b>Rugosidad Hidráulica 2D (Manning <i>n</i>, Strickler <i>K</i><sub>s</sub> = 1/<i>n</i>,
            Nikuradse <i>k</i><sub>s</sub>):</b> sugiere coeficientes de rugosidad para flujo superficial y
            llanura de inundación (Chow, 1959; HEC-RAS 2D; Iber v3; Kalyanapu et al., 2009). Haz <b>doble clic</b>
            en cualquier celda de <i>n (Manning)</i> para editarla y pulsa <i>Actualizar / Exportar SHP Rugosidad</i>
            para generar <code>rugosidad_manning.shp</code>, <code>iber_usos_manning.txt</code> y
            <code>hecras_manning_table.csv</code>.</li>
        </ul>
        <p>La capa cargada es vectorial y editable en QGIS con simbología oficial CLC para
        refinamiento manual sobre ortofoto o satélite.</p>
        """
        txt_help.setProperty("_ht_src_html", _lc_html)
        txt_help.setHtml(_lc_html)
        layout_help.addWidget(txt_help)
        right_col.addWidget(group_help, stretch=1)

        layout.addLayout(right_col, stretch=2)

        self.btn_export_land_cover_csv.clicked.connect(self._on_export_land_cover_csv_clicked)
        self.btn_export_land_cover_html.clicked.connect(self._on_export_land_cover_html_clicked)
        self.btn_export_roughness_shp.clicked.connect(self._on_export_roughness_shp_clicked)
        self.btn_reset_roughness.clicked.connect(self._on_reset_roughness_clicked)
        self._last_land_cover_stats = None
        self._last_land_cover_meta = {}

    def _on_dem_layer_changed(self, layer):
        """Sugiere automáticamente el Umbral Orden de Strahler según la resolución del MDE."""
        if layer is None or not hasattr(layer, "rasterUnitsPerPixelX"):
            self.lbl_strahler_hint.setText("")
            return
        try:
            px = abs(float(layer.rasterUnitsPerPixelX()))
            py = abs(float(layer.rasterUnitsPerPixelY()))
            res = 0.5 * (px + py)
        except (TypeError, ValueError, AttributeError):
            self.lbl_strahler_hint.setText("")
            return
        if res <= 0:
            self.lbl_strahler_hint.setText("")
            return
        # Si está en grados geográficos (< 0.01), aproximar a metros en Colombia
        res_m = res * 111_000.0 if res < 0.01 else res
        if res_m <= 3.0:
            sug = 7
        elif res_m <= 8.0:
            sug = 6
        elif res_m <= 18.0:
            sug = 5
        else:
            sug = 4
        self.spn_strahler_threshold.setValue(sug)
        self.lbl_strahler_hint.setText(
            f"Resolución MDE ≈ {res_m:.1f} m → Strahler sugerido = {sug} "
            "(evita redes sobre-extraídas en MDEs finos)."
        )

    def _populate_custom_lc_fields(self, layer):
        """Puebla el selector de campo CLC a partir de la capa vectorial propia seleccionada."""
        self.cbo_lc_custom_field.clear()
        if layer is None or not hasattr(layer, "fields"):
            return
        names = [f.name() for f in layer.fields()]
        if not names:
            return
        for nm in names:
            self.cbo_lc_custom_field.addItem(nm, nm)
        preferred = ("COD_CLC", "CODIGO", "CLC", "CODE", "CATEGORIA", "LEYENDA", "COBERTURA")
        upper_idx = {nm.upper(): idx for idx, nm in enumerate(names)}
        for cand in preferred:
            if cand in upper_idx:
                self.cbo_lc_custom_field.setCurrentIndex(upper_idx[cand])
                break

    def _sync_land_cover_controls(self):
        mode = self.cbo_land_cover_source.currentData()
        is_ideam = (mode == "ideam_wfs")
        is_hybrid = (mode == "hybrid_10m")
        is_custom = (mode == "custom_vector")
        idle = not getattr(self, "_is_running", False)
        self.cbo_land_cover_field.setEnabled(idle and is_ideam)
        self.cbo_lc_hybrid_level.setEnabled(idle and (is_hybrid or is_custom))
        self.chk_lc_osm.setEnabled(idle and is_hybrid)
        self.chk_lc_smooth.setEnabled(idle and is_hybrid)
        self.cbo_lc_custom_layer.setEnabled(idle and is_custom)
        self.cbo_lc_custom_field.setEnabled(idle and is_custom)
        self.cbo_lc_hsg.setEnabled(idle and self.chk_lc_compute_cn.isChecked())
        self.cbo_lc_roughness_alt.setEnabled(idle and self.chk_lc_compute_roughness.isChecked())

    def _on_roughness_alt_changed(self):
        if self._last_land_cover_stats:
            self.display_land_cover(self._last_land_cover_stats, metadata=self._last_land_cover_meta)

    def _on_reset_roughness_clicked(self):
        if not self._last_land_cover_stats:
            return
        self._lc_roughness_overrides = {}
        rough_summary = HydraulicRoughnessEngine.compute_roughness_summary(
            self._last_land_cover_stats, custom_overrides={}
        )
        self._last_land_cover_meta["roughness_summary"] = rough_summary
        self.display_land_cover(self._last_land_cover_stats, metadata=self._last_land_cover_meta)
        self.roughness_overrides_changed.emit(dict(rough_summary))

    def _on_export_roughness_shp_clicked(self):
        rough_summary = (self._last_land_cover_meta or {}).get("roughness_summary") or {}
        if not rough_summary.get("enabled"):
            return
        self.export_roughness_shp_requested.emit(dict(rough_summary))

    def _on_land_cover_item_changed(self, item: QTableWidgetItem):
        if self._lc_table_updating or not self._last_land_cover_stats:
            return
        if self._lc_manning_col_idx < 0 or item.column() != self._lc_manning_col_idx:
            return
        row = item.row()
        if row < 0 or row >= len(self._last_land_cover_stats):
            return
        code_item = self.table_land_cover.item(row, 0)
        code_s = code_item.text().strip() if code_item else ""
        if not code_s or code_s == "TOTAL":
            return
        try:
            new_n = clamp_manning_n(float(str(item.text() or "").replace(",", ".").strip()))
        except ValueError:
            self.display_land_cover(self._last_land_cover_stats, metadata=self._last_land_cover_meta)
            return

        self._lc_roughness_overrides[code_s] = new_n
        rough_summary = HydraulicRoughnessEngine.compute_roughness_summary(
            self._last_land_cover_stats, custom_overrides=self._lc_roughness_overrides
        )
        self._lc_roughness_overrides = dict(rough_summary.get("custom_overrides") or {})
        self._last_land_cover_meta["roughness_summary"] = rough_summary
        self.display_land_cover(self._last_land_cover_stats, metadata=self._last_land_cover_meta)
        self.roughness_overrides_changed.emit(dict(rough_summary))

    def sync_cn_from_land_cover(self, cn_summary: dict):
        """Sincroniza automáticamente el CN compuesto del Paso 3 hacia el Paso 4 (Tc USDA-NRCS)."""
        cn_val = (cn_summary or {}).get("cn_amc2")
        if cn_summary and cn_summary.get("enabled") and cn_val is not None:
            hsg = cn_summary.get("hsg", "B")
            self.chk_use_cn.setChecked(True)
            self.spn_cn.setValue(float(cn_val))
            self.lbl_cn_inherited.setText(
                f"✓ CN = {float(cn_val):.2f} (HSG {hsg}) heredado automáticamente del Paso 3"
            )
            self.lbl_cn_inherited.setStyleSheet(
                "color: #166534; font-size: 10.5px; font-weight: 600;"
            )
        else:
            self.lbl_cn_inherited.setText(
                "Opcional (se hereda automáticamente del Paso 3 si calculas CN)"
            )
            self.lbl_cn_inherited.setStyleSheet("color: #475569; font-size: 10.5px;")

    def _on_apply_cn_to_tc_clicked(self):
        cn_s = (self._last_land_cover_meta or {}).get("cn_summary") or {}
        cn_val = cn_s.get("cn_amc2")
        if cn_val is None:
            return
        self.sync_cn_from_land_cover(cn_s)
        self.tabs.setCurrentWidget(self.tab_morphometrics)
        QMessageBox.information(
            self,
            "HydroTorrens",
            f"CN compuesto = {float(cn_val):.2f} (HSG {cn_s.get('hsg', 'B')}) sincronizado en el Paso 4.\n"
            "Presiona «Calcular Parámetros Morfométricos» para incluir Tc USDA-NRCS Lag en tablas y reportes.",
        )

    def display_land_cover(self, stats: list, metadata: dict = None):
        """
        Puebla la tabla, el banner CN y el gráfico de la pestaña 4.
        """
        self._last_land_cover_stats = stats
        self._last_land_cover_meta = dict(metadata or {})
        self.btn_export_land_cover_csv.setEnabled(bool(stats))
        self.btn_export_land_cover_html.setEnabled(bool(stats))

        cn_summary = self._last_land_cover_meta.get("cn_summary") or {}
        cn_active = bool(cn_summary.get("enabled") and cn_summary.get("cn_amc2") is not None)
        rc_summary = self._last_land_cover_meta.get("runoff_c_summary") or {}
        c_active = bool(rc_summary.get("enabled") and (rc_summary.get("weighted_c_by_tr") or {}))
        c_by_clc = rc_summary.get("c_by_clc_code") or {}

        rough_summary = self._last_land_cover_meta.get("roughness_summary")
        if stats and (not rough_summary) and self.chk_lc_compute_roughness.isChecked():
            rough_summary = HydraulicRoughnessEngine.compute_roughness_summary(
                stats, custom_overrides=self._lc_roughness_overrides
            )
            self._last_land_cover_meta["roughness_summary"] = rough_summary
        rough_summary = rough_summary or {}
        rough_active = bool(rough_summary.get("enabled") and rough_summary.get("weighted_n") is not None)
        rough_by_clc = rough_summary.get("by_clc_code") or {}
        if rough_active:
            self._lc_roughness_overrides = dict(rough_summary.get("custom_overrides") or {})
        self.btn_export_roughness_shp.setEnabled(bool(stats) and rough_active)
        self.btn_reset_roughness.setEnabled(
            bool(stats) and rough_active and int(rough_summary.get("customized_count", 0) or 0) > 0
        )

        osm_status = str(self._last_land_cover_meta.get("osm_status") or "")
        osm_counts = self._last_land_cover_meta.get("osm_counts") or {}
        osm_note = ""
        if osm_status.startswith("failed"):
            osm_note = " · ⚠️ OSM Overpass sin respuesta (solo ESA WorldCover 10 m)"
        elif osm_status == "empty":
            osm_note = " · ℹ️ Sin vías ni edificios registrados en OSM dentro de la cuenca"
        elif osm_status == "ok" and (osm_counts.get("buildings") or osm_counts.get("roads")):
            osm_note = f" · OSM: {osm_counts.get('buildings', 0)} edif., {osm_counts.get('roads', 0)} vías"

        c_note = ""
        if c_active:
            wc = rc_summary["weighted_c_by_tr"]
            c_note = (
                f" | C Suárez (2001): Tr2={wc.get('2', 0):.3f}, Tr10={wc.get('10', 0):.3f}, "
                f"Tr100={wc.get('100', 0):.3f}"
            )

        rough_note = ""
        if rough_active:
            cust_n = int(rough_summary.get("customized_count", 0) or 0)
            cust_tag = f" · {cust_n} edit." if cust_n > 0 else ""
            rough_note = (
                f" | Manning n̄={float(rough_summary['weighted_n']):.3f} "
                f"(Ks={float(rough_summary['weighted_ks']):.1f}{cust_tag})"
            )

        from ..core.frequency_analysis import RETURN_PERIODS
        trs_display = [str(t) for t in (rc_summary.get("return_periods") or RETURN_PERIODS)] if c_active else []
        rough_alt = str(self.cbo_lc_roughness_alt.currentData() or "strickler")

        headers = ["Código", "Cobertura", "Área (km²)", "% Cuenca"]
        if cn_active:
            headers.append(f"CN ({cn_summary.get('hsg', 'B')})")
        manning_col_idx = -1
        if rough_active:
            manning_col_idx = len(headers)
            headers.append("n (Manning) ✎")
            if rough_alt == "strickler":
                headers.append("Ks (Strickler)")
            elif rough_alt == "nikuradse":
                headers.append("ks (m)")
        if c_active:
            headers.extend(f"C({t})" for t in trs_display)

        self._lc_table_updating = True
        try:
            self._lc_manning_col_idx = manning_col_idx
            self.table_land_cover.setColumnCount(len(headers))
            self.table_land_cover.setHorizontalHeaderLabels(headers)
            for ci in range(len(headers)):
                self.table_land_cover.setItemDelegateForColumn(
                    ci, self._manning_delegate if ci == manning_col_idx else None
                )

            if cn_active:
                self.lbl_lc_cn_summary.setText(
                    f"CN compuesto (HSG {cn_summary.get('hsg', 'B')}, AMC-II) = {float(cn_summary['cn_amc2']):.2f} "
                    f"| AMC-I = {float(cn_summary['cn_amc1']):.1f} | AMC-III = {float(cn_summary['cn_amc3']):.1f} "
                    f"| S = {float(cn_summary['retention_s_mm']):.1f} mm | Ia = {float(cn_summary['initial_abstraction_ia_mm']):.1f} mm"
                    f"{c_note}{rough_note}{osm_note}"
                )
                self.lbl_lc_cn_summary.setStyleSheet(
                    "background-color: #dcfce7; color: #166534; padding: 5px 8px; border-radius: 4px; font-size: 10.5px;"
                )
                self.btn_apply_cn_to_tc.setEnabled(True)
                self.sync_cn_from_land_cover(cn_summary)
            else:
                base_txt = (
                    f"Coeficiente C Suárez (2001): Tr2={rc_summary['weighted_c_by_tr'].get('2', 0):.3f} · "
                    f"Tr10={rc_summary['weighted_c_by_tr'].get('10', 0):.3f} · "
                    f"Tr50={rc_summary['weighted_c_by_tr'].get('50', 0):.3f} · "
                    f"Tr100={rc_summary['weighted_c_by_tr'].get('100', 0):.3f} (listo para Paso 6){rough_note}{osm_note}"
                    if c_active
                    else (
                        f"Rugosidad 2D lista{rough_note}{osm_note}."
                        if rough_active
                        else f"CN automático desactivado (no se calcula ni se reporta){osm_note}."
                    )
                )
                self.lbl_lc_cn_summary.setText(base_txt)
                self.lbl_lc_cn_summary.setStyleSheet(
                    "background-color: #dcfce7; color: #166534; padding: 5px 8px; border-radius: 4px; font-size: 10.5px;"
                    if (c_active or rough_active)
                    else "background-color: #f1f5f9; color: #334155; padding: 5px 8px; border-radius: 4px; font-size: 10.5px;"
                )
                self.btn_apply_cn_to_tc.setEnabled(False)

            hdr_lc = self.table_land_cover.horizontalHeader()
            for ci in range(len(headers)):
                hdr_lc.setSectionResizeMode(ci, QHeaderView.ResizeMode.ResizeToContents)
            if not c_active and not rough_active:
                hdr_lc.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            else:
                hdr_lc.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
                self.table_land_cover.setColumnWidth(1, 200)

            readonly_flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
            editable_flags = readonly_flags | Qt.ItemFlag.ItemIsEditable
            bg_edit_sug = QColor("#fefce8")
            bg_edit_usr = QColor("#fef3c7")
            fg_edit_usr = QColor("#92400e")
            usr_font = QFont()
            usr_font.setBold(True)

            def _ro_item(txt: str) -> QTableWidgetItem:
                it = QTableWidgetItem(txt)
                it.setFlags(readonly_flags)
                return it

            self.table_land_cover.setRowCount(0)
            tot_area = 0.0
            for item in stats:
                row = self.table_land_cover.rowCount()
                self.table_land_cover.insertRow(row)
                code_s = str(item.get('code', ''))
                a_val = float(item.get('area_km2', 0.0) or 0.0)
                tot_area += a_val
                self.table_land_cover.setItem(row, 0, _ro_item(code_s))
                self.table_land_cover.setItem(row, 1, _ro_item(str(item.get('name', ''))))
                self.table_land_cover.setItem(row, 2, _ro_item(f"{a_val:.4f}"))
                self.table_land_cover.setItem(row, 3, _ro_item(f"{float(item.get('percent', 0.0) or 0.0):.2f}%"))
                col_idx = 4
                if cn_active:
                    cn_i = item.get("cn")
                    self.table_land_cover.setItem(row, col_idx, _ro_item(f"{float(cn_i):.1f}" if cn_i is not None else "—"))
                    col_idx += 1
                if rough_active:
                    r_info = rough_by_clc.get(code_s) or {}
                    n_v = r_info.get("manning_n")
                    it_n = QTableWidgetItem(f"{float(n_v):.3f}" if n_v is not None else "0.050")
                    it_n.setFlags(editable_flags)
                    it_n.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    is_usr = str(r_info.get("origin") or "") == "Usuario"
                    it_n.setBackground(bg_edit_usr if is_usr else bg_edit_sug)
                    if is_usr:
                        it_n.setForeground(fg_edit_usr)
                        it_n.setFont(usr_font)
                    it_n.setToolTip(
                        f"Sugerido: {float(r_info.get('n_suggested', 0.05)):.3f} | "
                        f"Rango: [{float(r_info.get('n_min', 0.02)):.3f} – {float(r_info.get('n_max', 0.15)):.3f}] | "
                        f"Ref: {r_info.get('reference', 'Chow (1959)')} | "
                        f"Origen: {r_info.get('origin', 'Sugerido')}\n"
                        "Doble clic para editar el coeficiente n de Manning (0.010 – 0.500)."
                    )
                    self.table_land_cover.setItem(row, col_idx, it_n)
                    col_idx += 1
                    if rough_alt == "strickler":
                        ks_v = r_info.get("strickler_ks")
                        it_alt = _ro_item(f"{float(ks_v):.2f}" if ks_v is not None else "—")
                        it_alt.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                        self.table_land_cover.setItem(row, col_idx, it_alt)
                        col_idx += 1
                    elif rough_alt == "nikuradse":
                        n_row_v = float(r_info.get("manning_n") or 0.0)
                        nik_v = r_info.get("nikuradse_ks_m")
                        txt_nik = "N/A (n>0.045)" if n_row_v > 0.045 else (f"{float(nik_v):.4f}" if nik_v is not None else "—")
                        it_alt = _ro_item(txt_nik)
                        it_alt.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                        self.table_land_cover.setItem(row, col_idx, it_alt)
                        col_idx += 1
                if c_active:
                    c_row_map = c_by_clc.get(code_s) or {}
                    for tr_s in trs_display:
                        cv = c_row_map.get(tr_s)
                        self.table_land_cover.setItem(row, col_idx, _ro_item(f"{float(cv):.3f}" if cv is not None else "—"))
                        col_idx += 1

            # Fila resumen TOTAL / PONDERADO CUENCA
            if stats:
                row_tot = self.table_land_cover.rowCount()
                self.table_land_cover.insertRow(row_tot)
                bold_font = QFont()
                bold_font.setBold(True)
                bg_tot = QColor("#e0f2fe")

                def _tot_item(txt: str) -> QTableWidgetItem:
                    it = QTableWidgetItem(txt)
                    it.setFont(bold_font)
                    it.setBackground(bg_tot)
                    it.setFlags(readonly_flags)
                    return it

                self.table_land_cover.setItem(row_tot, 0, _tot_item("TOTAL"))
                self.table_land_cover.setItem(row_tot, 1, _tot_item("TOTAL / PONDERADO CUENCA"))
                self.table_land_cover.setItem(row_tot, 2, _tot_item(f"{tot_area:.4f}"))
                self.table_land_cover.setItem(row_tot, 3, _tot_item("100.00%"))
                col_idx = 4
                if cn_active:
                    self.table_land_cover.setItem(row_tot, col_idx, _tot_item(f"{float(cn_summary['cn_amc2']):.2f}"))
                    col_idx += 1
                if rough_active:
                    self.table_land_cover.setItem(row_tot, col_idx, _tot_item(f"{float(rough_summary['weighted_n']):.3f}"))
                    col_idx += 1
                    if rough_alt == "strickler":
                        self.table_land_cover.setItem(row_tot, col_idx, _tot_item(f"{float(rough_summary['weighted_ks']):.2f}"))
                        col_idx += 1
                    elif rough_alt == "nikuradse":
                        wn_tot = float(rough_summary.get("weighted_n") or 0.0)
                        txt_wnik = "N/A (n̄>0.045)" if wn_tot > 0.045 else f"{float(rough_summary['weighted_nikuradse_m']):.4f}"
                        self.table_land_cover.setItem(row_tot, col_idx, _tot_item(txt_wnik))
                        col_idx += 1
                if c_active:
                    wc_map = rc_summary.get("weighted_c_by_tr") or {}
                    for tr_s in trs_display:
                        wv = wc_map.get(tr_s)
                        self.table_land_cover.setItem(row_tot, col_idx, _tot_item(f"{float(wv):.3f}" if wv is not None else "—"))
                        col_idx += 1
        finally:
            self._lc_table_updating = False

        self._plot_land_cover_chart(stats)

    def _plot_land_cover_chart(self, stats: list):
        from ..core.clc_colors import get_clc_color

        self.fig_land_cover.clear()
        ax = self.fig_land_cover.add_subplot(111)
        if stats:
            # Se grafica de menor a mayor para que la barra más grande
            # quede arriba (orden de lectura natural en un gráfico horizontal).
            # Etiquetas compactas + márgenes explícitos evitan que tight_layout aplaste las barras.
            top_stats = sorted(stats, key=lambda s: s.get('percent', 0), reverse=True)[:10]
            ordered = sorted(top_stats, key=lambda s: s.get('percent', 0))

            def _short_lbl(s: dict) -> str:
                code = str(s.get('code', '') or '').strip()
                raw = str(s.get('name', '') or '').strip()
                if code and raw.startswith(code):
                    raw = raw[len(code):].lstrip(". -")
                if len(raw) > 13:
                    raw = raw[:12].rstrip() + "…"
                return f"{code} {raw}".strip() if code else raw

            names = [_short_lbl(s) for s in ordered]
            percents = [float(s.get('percent', 0) or 0.0) for s in ordered]
            colors = [get_clc_color(s.get('code', '')) for s in ordered]

            bars = ax.barh(names, percents, color=colors, edgecolor='#4d4d4d', linewidth=0.45, height=0.62)
            max_p = max(percents) if percents else 1.0
            for bar, pct in zip(bars, percents):
                ax.text(
                    bar.get_width() + max_p * 0.025, bar.get_y() + bar.get_height() / 2,
                    f"{pct:.1f}%", va='center', fontsize=7.0, color='#0f172a'
                )
            ax.set_xlabel("% de la cuenca", fontsize=7.8)
            ax.tick_params(axis='y', labelsize=6.8)
            ax.tick_params(axis='x', labelsize=7.2)
            ax.set_xlim(0, max_p * 1.28)
            ax.grid(axis='x', linestyle='--', alpha=0.28)
            ax.spines['top'].set_visible(False)
            ax.spines['right'].set_visible(False)
            self.fig_land_cover.subplots_adjust(left=0.44, right=0.88, top=0.95, bottom=0.14)
        else:
            ax.text(0.5, 0.5, "Sin datos", ha='center', va='center', fontsize=9, color='#888888')
            ax.axis('off')
        self.canvas_land_cover.draw()

    def _on_export_land_cover_csv_clicked(self):
        if not self._last_land_cover_stats:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar Cobertura de la Tierra", "cobertura_cuenca.csv",
            "CSV (*.csv)"
        )
        if not path:
            return
        try:
            import csv
            from ..core.frequency_analysis import RETURN_PERIODS
            cn_summary = (self._last_land_cover_meta or {}).get("cn_summary") or {}
            cn_active = bool(cn_summary.get("enabled") and cn_summary.get("cn_amc2") is not None)
            rc_summary = (self._last_land_cover_meta or {}).get("runoff_c_summary") or {}
            c_active = bool(rc_summary.get("enabled") and (rc_summary.get("weighted_c_by_tr") or {}))
            c_by_clc = rc_summary.get("c_by_clc_code") or {}
            rough_summary = (self._last_land_cover_meta or {}).get("roughness_summary") or {}
            rough_active = bool(rough_summary.get("enabled") and rough_summary.get("weighted_n") is not None)
            rough_by_clc = rough_summary.get("by_clc_code") or {}
            trs_export = [str(t) for t in (rc_summary.get("return_periods") or RETURN_PERIODS)]
            with open(path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                hdr = ["Código", "Cobertura", "Área (km²)", "Área (ha)", "% de la Cuenca"]
                if cn_active:
                    hdr.append(f"CN (HSG {cn_summary.get('hsg', 'B')})")
                if rough_active:
                    hdr.extend(["Manning_n", "Strickler_Ks", "Nikuradse_ks_m", "Origen_n"])
                if c_active:
                    for tr_s in trs_export:
                        hdr.append(f"C_TR{tr_s}")
                writer.writerow(hdr)
                tot_km2 = 0.0
                tot_pct = 0.0
                for item in self._last_land_cover_stats:
                    code_s = str(item.get('code', ''))
                    a_km2 = float(item.get('area_km2', 0) or 0.0)
                    pct_v = float(item.get('percent', 0) or 0.0)
                    tot_km2 += a_km2
                    tot_pct += pct_v
                    row_v = [
                        code_s, item.get('name', ''),
                        f"{a_km2:.4f}", f"{a_km2 * 100.0:.2f}", f"{pct_v:.2f}"
                    ]
                    if cn_active:
                        cn_i = item.get("cn")
                        row_v.append(f"{float(cn_i):.1f}" if cn_i is not None else "")
                    if rough_active:
                        r_i = rough_by_clc.get(code_s) or {}
                        row_v.extend([
                            f"{float(r_i['manning_n']):.4f}" if r_i.get("manning_n") is not None else "",
                            f"{float(r_i['strickler_ks']):.2f}" if r_i.get("strickler_ks") is not None else "",
                            f"{float(r_i['nikuradse_ks_m']):.4f}" if r_i.get("nikuradse_ks_m") is not None else "",
                            str(r_i.get("origin") or ""),
                        ])
                    if c_active:
                        c_map = c_by_clc.get(code_s) or {}
                        for tr_s in trs_export:
                            cv = c_map.get(tr_s)
                            row_v.append(f"{float(cv):.4f}" if cv is not None else "")
                    writer.writerow(row_v)
                # Fila resumen ponderada de cuenca
                tot_row = [
                    "TOTAL",
                    "TOTAL / PONDERADO CUENCA",
                    f"{tot_km2:.4f}",
                    f"{tot_km2 * 100.0:.2f}",
                    f"{tot_pct:.2f}",
                ]
                if cn_active:
                    tot_row.append(f"{float(cn_summary['cn_amc2']):.2f}")
                if rough_active:
                    tot_row.extend([
                        f"{float(rough_summary['weighted_n']):.4f}",
                        f"{float(rough_summary['weighted_ks']):.2f}",
                        f"{float(rough_summary['weighted_nikuradse_m']):.4f}",
                        "Ponderado",
                    ])
                if c_active:
                    wc = rc_summary.get("weighted_c_by_tr") or {}
                    for tr_s in trs_export:
                        cv = wc.get(tr_s)
                        tot_row.append(f"{float(cv):.4f}" if cv is not None else "")
                writer.writerow(tot_row)
            QMessageBox.information(self, "HydroTorrens", f"Cobertura exportada a:\n{path}")
        except Exception as err:
            QMessageBox.warning(self, "HydroTorrens", f"No se pudo exportar el CSV:\n{err}")

    def _on_export_land_cover_html_clicked(self):
        if not self._last_land_cover_stats:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar Informe de Cobertura de la Tierra", "reporte_cobertura_clc.html",
            "HTML (*.html)"
        )
        if not path:
            return
        try:
            import os

            meta = self._last_land_cover_meta or {}
            map_figures = None
            subbasins_summary = None
            provider = getattr(self, "_map_context_provider", None)
            if callable(provider):
                ctx = provider()
                prefs = get_saved_map_prefs()
                if ctx:
                    subbasins_summary = ctx.get("subbasins_summary")
                    if prefs.get("include_maps", True):
                        plates_dir = os.path.join(os.path.dirname(path), "mapas") if prefs.get("export_400dpi", True) else None
                        map_figures = ReportMapGenerator.build_land_cover_maps(
                            ctx,
                            meta,
                            style_key=prefs["style"],
                            plates_dir=plates_dir,
                            export_400dpi=prefs.get("export_400dpi", True),
                            log_callback=self.log_message,
                        )
            LandCoverReportBuilder.write_report(
                path,
                basin_name=str(meta.get("basin_name") or "Cuenca Delimitada"),
                stats=self._last_land_cover_stats,
                source_label=str(meta.get("source_label") or "IDEAM WFS (CORINE Land Cover 1:100 000)"),
                clc_level_label=str(meta.get("clc_level_label") or "Nivel 3"),
                osm_counts=meta.get("osm_counts"),
                cn_summary=meta.get("cn_summary"),
                runoff_c_summary=meta.get("runoff_c_summary"),
                roughness_summary=meta.get("roughness_summary"),
                subbasins_summary=subbasins_summary,
                map_figures=map_figures,
            )
            extra = ""
            if map_figures and any(m.get("png_400") for m in map_figures.values()):
                extra = f"\n\nLáminas 400 DPI (PNG/PDF) guardadas en:\n{os.path.join(os.path.dirname(path), 'mapas')}"
            QMessageBox.information(self, "HydroTorrens", f"Informe HTML de cobertura exportado a:\n{path}{extra}")
        except Exception as err:
            QMessageBox.warning(self, "HydroTorrens", f"No se pudo exportar el informe HTML:\n{err}")

    def set_land_cover_ready(self, is_ready: bool):
        """
        Habilita/deshabilita la obtención de Cobertura de la Tierra. El
        controlador llama a esto con True justo después de una
        Delimitación de Cuenca exitosa.
        """
        from ..core.i18n import set_localized_text

        self._land_cover_ready = is_ready
        self.btn_run_land_cover.setEnabled(is_ready and not self._is_running)
        if is_ready:
            set_localized_text(
                self.lbl_land_cover_prereq,
                "Cuenca Delimitada lista. Elige IDEAM WFS (cuencas grandes) o Híbrido 10 m + OSM "
                "(microcuencas < 10 km²) y presiona «Obtener Cobertura de la Tierra».",
            )
        else:
            set_localized_text(
                self.lbl_land_cover_prereq,
                "Primero completa la pestaña \"2. Delimitación de Cuenca\" "
                "— la Cobertura de la Tierra se recorta a esa cuenca.",
            )

    def get_land_cover_inputs(self) -> dict:
        return {
            'source_mode': self.cbo_land_cover_source.currentData(),
            'dissolve_field': self.cbo_land_cover_field.currentData(),
            'hybrid_clc_level': int(self.cbo_lc_hybrid_level.currentData() or 3),
            'include_osm': bool(self.chk_lc_osm.isChecked()),
            'smooth_polygons': bool(self.chk_lc_smooth.isChecked()),
            'custom_layer': self.cbo_lc_custom_layer.currentLayer(),
            'custom_code_field': self.cbo_lc_custom_field.currentData(),
            'compute_cn': bool(self.chk_lc_compute_cn.isChecked()),
            'compute_runoff_c': bool(self.chk_lc_compute_c.isChecked()),
            'compute_roughness': bool(self.chk_lc_compute_roughness.isChecked()),
            'roughness_alt_mode': str(self.cbo_lc_roughness_alt.currentData() or "strickler"),
            'hsg': str(self.cbo_lc_hsg.currentData() or "B"),
        }

    # -------------------------------------------------------------------
    # PESTAÑA 5: REGISTRO (consola estilo panel de mensajes de QGIS)
    # -------------------------------------------------------------------
    def _build_log_tab(self):
        layout = QVBoxLayout(self.tab_log)

        bar = QHBoxLayout()
        lbl_info = QLabel(
            "Historial consolidado de todos los pasos (sin líneas repetitivas de % de SAGA)."
        )
        lbl_info.setStyleSheet("color: #334155; font-size: 11px;")
        self.btn_copy_log = QPushButton("Copiar registro", self)
        self.btn_clear_log = QPushButton("Limpiar", self)
        bar.addWidget(lbl_info, stretch=1)
        bar.addWidget(self.btn_copy_log)
        bar.addWidget(self.btn_clear_log)
        layout.addLayout(bar)

        self.txt_console = QPlainTextEdit(self)
        self.txt_console.setReadOnly(True)
        self.txt_console.setStyleSheet(
            "background-color: #1e1e1e; color: #e2e8f0; "
            "font-family: 'Consolas', 'Courier New', monospace; font-size: 11px; padding: 6px;"
        )
        layout.addWidget(self.txt_console, stretch=1)

        hint = QLabel(
            "El registro también queda disponible en "
            "<i>Ver → Paneles → Mensajes de Registro (pestaña HydroTorrens)</i>."
        )
        hint.setStyleSheet("color: #64748b; font-size: 10px;")
        layout.addWidget(hint)

        self.btn_clear_log.clicked.connect(self.txt_console.clear)
        self.btn_copy_log.clicked.connect(self._copy_log_to_clipboard)

    def _copy_log_to_clipboard(self):
        from qgis.PyQt.QtWidgets import QApplication
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self.txt_console.toPlainText())

    def log_message(self, message: str, percent: int = None):
        """
        Registra hitos con marca de tiempo en la pestaña Registro sin inundar la
        consola con porcentajes puros, actualiza la barra de progreso y replica
        en el panel de mensajes de QGIS.
        """
        import re
        from datetime import datetime

        raw = str(message or "").strip()
        if percent is not None:
            self.progress_bar.setValue(int(percent))

        # Ignorar líneas que son solo un porcentaje numérico (ej. "45%" o "[SAGA] 45%")
        if not raw or re.match(r"^(?:\[[^\]]+\]\s*)?\d{1,3}(?:\.\d+)?\s*%$", raw):
            QCoreApplication.processEvents()
            return

        ts = datetime.now().strftime("%H:%M:%S")
        self.txt_console.appendPlainText(f"[{ts}] {raw}")
        self.txt_console.ensureCursorVisible()

        QgsMessageLog.logMessage(raw, "HydroTorrens", Qgis.MessageLevel.Info)
        QCoreApplication.processEvents()

    def _on_pour_point_edited_manually(self, _value):
        self._pour_point_set = True
        self.lbl_pour_point_status.setText("Ingresado manualmente.")
        self.lbl_pour_point_diag.setText(
            "Coordenada editada manualmente. Si el Snap guiado está activo, se validará al delimitar."
        )
        self.lbl_pour_point_diag.setStyleSheet(
            "background-color: #f1f5f9; color: #334155; padding: 6px; border-radius: 4px; font-size: 10.5px;"
        )

    def set_pour_point(self, x: float, y: float, diagnostic: dict = None):
        """Llamado por el controlador principal tras un clic en el mapa."""
        self.spn_pour_x.blockSignals(True)
        self.spn_pour_y.blockSignals(True)
        self.spn_pour_x.setValue(x)
        self.spn_pour_y.setValue(y)
        self.spn_pour_x.blockSignals(False)
        self.spn_pour_y.blockSignals(False)
        self._pour_point_set = True
        self.lbl_pour_point_status.setText(f"Seleccionado en el mapa: ({x:.2f}, {y:.2f})")
        if diagnostic is not None:
            self.set_pour_point_diagnostic(diagnostic)

    def set_pour_point_diagnostic(self, diagnostic: dict = None):
        """Actualiza el banner de diagnóstico instantáneo del punto de drenaje."""
        if not diagnostic:
            self.lbl_pour_point_diag.setText(
                "Haz clic sobre un cauce para ver orden Strahler, cota y área estimada."
            )
            self.lbl_pour_point_diag.setStyleSheet(
                "background-color: #f1f5f9; color: #334155; padding: 6px; border-radius: 4px; font-size: 10.5px;"
            )
            return
        msg = str(diagnostic.get("diagnostic_summary") or "")
        if diagnostic.get("snapped_to_channel"):
            if diagnostic.get("confluence_avoided") or diagnostic.get("order_lock_adjusted"):
                style = "background-color: #e0f2fe; color: #0e2841; padding: 6px; border-radius: 4px; font-size: 10.5px;"
            else:
                style = "background-color: #dcfce7; color: #166534; padding: 6px; border-radius: 4px; font-size: 10.5px;"
        else:
            style = "background-color: #fef3c7; color: #92400e; padding: 6px; border-radius: 4px; font-size: 10.5px;"
        self.lbl_pour_point_diag.setText(msg)
        self.lbl_pour_point_diag.setStyleSheet(style)

    def set_watershed_ready(self, is_ready: bool):
        """
        Habilita/deshabilita la ejecución de la Delimitación de Cuenca.
        El controlador principal llama a esto con True justo después de
        que la Red Hídrica termina con éxito (y con False si aún no se
        ha ejecutado ninguna vez en esta sesión del diálogo).
        """
        from ..core.i18n import set_localized_text

        self._watershed_ready = is_ready
        self.btn_run_watershed.setEnabled(is_ready and not self._is_running)
        if is_ready:
            set_localized_text(
                self.lbl_watershed_prereq,
                "Red Hídrica lista. Selecciona un punto de drenaje sobre los "
                "cauces visibles en el mapa y presiona \"Delimitar Cuenca\".",
            )
        else:
            set_localized_text(
                self.lbl_watershed_prereq,
                "Primero ejecuta la pestaña \"1. Red Hídrica\" — la delimitación "
                "de cuenca reutiliza el MDE corregido que esa ejecución genera, y "
                "necesitas ver los cauces en el mapa para ubicar el punto de drenaje.",
            )

    def set_hydrology_ready(self, is_ready: bool):
        """Habilita/deshabilita la pestaña 5 (Estaciones e Hidrología IDEAM)."""
        self._hydrology_ready = is_ready
        self.tab_hydrology.set_ready(is_ready)

    def _sync_network_controls(self):
        """Sincroniza habilitación de controles dependientes en la Pestaña 1."""
        idle = not self._is_running
        fill_on = self.chk_apply_fill_sinks.isChecked()
        smooth_on = self.chk_smooth_channels.isChecked()
        self.cbo_method.setEnabled(idle and fill_on)
        self.spn_slope.setEnabled(idle and fill_on)
        self.lbl_fill_skip_note.setVisible(not fill_on)
        self.cbo_smooth_level.setEnabled(idle and smooth_on)

    def set_processing_state(self, is_running: bool):
        """
        Habilita o deshabilita los controles de la interfaz según el
        estado del proceso. Cubre ambos flujos (Red Hídrica y Cuenca),
        ya que no deben poder ejecutarse simultáneamente.
        """
        self._is_running = is_running

        self.btn_run_network.setEnabled(not is_running)
        self.cbo_dem.setEnabled(not is_running)
        self.chk_apply_fill_sinks.setEnabled(not is_running)
        self.spn_hillshade.setEnabled(not is_running)
        self.cbo_flow_method.setEnabled(not is_running)
        self.spn_strahler_threshold.setEnabled(not is_running)
        self.chk_smooth_channels.setEnabled(not is_running)
        self.file_output_dir.setEnabled(not is_running)
        self._sync_network_controls()

        self.cbo_upslope_method.setEnabled(not is_running)
        self.spn_pour_x.setEnabled(not is_running)
        self.spn_pour_y.setEnabled(not is_running)
        self.btn_pick_point.setEnabled(not is_running)
        self.chk_guided_snap.setEnabled(not is_running)
        self.spn_snap_safety_px.setEnabled((not is_running) and self.chk_guided_snap.isChecked())

        self.cbo_land_cover_source.setEnabled(not is_running)
        self.chk_lc_compute_cn.setEnabled(not is_running)
        self.chk_lc_compute_c.setEnabled(not is_running)
        self._sync_land_cover_controls()

        # Los botones de Delimitación de Cuenca, Morfometría y Cobertura
        # dependen de que su prerrequisito ya esté listo (ver set_*_ready).
        # Mientras corre cualquier proceso se deshabilitan los tres; al
        # terminar, cada uno se restaura según su propio estado recordado
        # -- así un flujo no deja deshabilitado el botón de otro.
        self.btn_run_watershed.setEnabled(self._watershed_ready and not is_running)
        self.btn_run_morphometrics.setEnabled(self._morphometrics_ready and not is_running)
        self.btn_run_land_cover.setEnabled(self._land_cover_ready and not is_running)
        self.tab_hydrology.set_running(is_running)
        self.tab_rational.set_running(is_running)
        self.tab_calibration.set_processing_state(is_running)

        if is_running:
            self.progress_bar.setValue(0)
            if self.txt_console.toPlainText().strip():
                self.txt_console.appendPlainText("─" * 76)

    def _get_network_help_html(self) -> str:
        return """
        <style>
            body { font-family: "Segoe UI", sans-serif; font-size: 11px; line-height: 1.4; color: #0f172a; background-color: #ffffff; }
            p, li { color: #0f172a; }
            h4 { color: #156082; margin-top: 8px; margin-bottom: 4px; }
            b { color: #0f172a; }
        </style>
        <h4>1. Corrección de Depresiones (Fill Sinks)</h4>
        <p>Elimina imperfecciones del MDE para garantizar la continuidad del flujo hidrológico.
        Si tu MDE ya fue rellenado (Wang &amp; Liu, ArcGIS Fill o Whitebox Breach Depressions),
        puedes desactivar la casilla <b>Aplicar Fill Sinks</b> para ahorrar tiempo y usarlo directamente.</p>
        <ul>
            <li><b>Wang &amp; Liu:</b> Rellena depresiones imponiendo un gradiente mínimo hacia el drenaje.</li>
            <li><b>Planchon &amp; Darboux:</b> Inundación iterativa desde los bordes del MDE.</li>
        </ul>
        <h4>2. Estilo de Relieve</h4>
        <p>Combina la rampa Terrain y un Hillshade horneados en una sola capa RGB.
        Una intensidad de sombreado más alta produce un relieve más marcado.</p>
        <h4>3. Red Hidrológica y Suavizado de Cauces</h4>
        <p>Genera Acumulación de Flujo, Dirección de Flujo, Orden de Strahler y
        Red de Drenaje (más Cuencas) a partir del MDE corregido, usando SAGA.</p>
        <ul>
            <li><b>Determinístico 8 (D8):</b> el más usado; cauces bien definidos.</li>
            <li><b>MFD / D-Infinity:</b> mejores para representar flujo difuso en laderas.</li>
            <li><b>Umbral de Strahler:</b> valores bajos (1-2) generan una red muy
            densa y detallada; valores altos (5+) sólo los cauces principales.</li>
            <li><b>Suavizar geometría de cauces:</b> aplica Chaikin preservando fijos
            todos los nodos de confluencia y cabecera (desviación ≤ 0.75 píxeles) para
            eliminar el zigzag rígido D8 sin salir del fondo del valle.</li>
            <li><b>Carpeta de salida:</b> si se deja vacía, las capas quedan en una
            carpeta temporal del sistema; si se especifica una carpeta, los
            archivos se guardan allí de forma permanente.</li>
        </ul>
        <h4>Siguiente paso</h4>
        <p>Una vez generada la Red Hídrica, ve a la pestaña
        "2. Delimitación de Cuenca" — ya vas a poder ver los cauces en
        el mapa para elegir el punto de drenaje con sentido.</p>
        """

    def _get_watershed_help_html(self) -> str:
        return """
        <style>
            body { font-family: "Segoe UI", sans-serif; font-size: 11px; line-height: 1.4; color: #0f172a; background-color: #ffffff; }
            p, li { color: #0f172a; }
            h4 { color: #156082; margin-top: 8px; margin-bottom: 4px; }
            b { color: #0f172a; }
        </style>
        <h4>Delimitación de Cuenca (Upslope Area)</h4>
        <p>Calcula el área que aporta flujo hacia un punto de drenaje que tú eliges
        sobre la Red de Drenaje ya generada, y la convierte en un polígono de cuenca.</p>
        <ul>
            <li><b>Requisito:</b> haber ejecutado antes la pestaña "1. Red Hídrica" —
            este paso reutiliza el MDE corregido de esa ejecución, no lo vuelve a calcular.</li>
            <li><b>Punto de drenaje:</b> usa "Seleccionar en el Mapa" y haz clic
            directamente sobre un cauce de la Red de Drenaje visible en el lienzo,
            o ingresa las coordenadas X/Y manualmente (en el mismo CRS del MDE).</li>
            <li><b>Snap guiado anti-confluencia:</b> identifica el tramo exacto de la Red de
            Drenaje bajo el clic, determina la dirección aguas arriba por cota del MDE corregido,
            evita absorber cauces aledaños de mayor orden y muestra el área aportante estimada
            antes de delimitar.</li>
            <li><b>D8 (recomendado):</b> 100 % consistente con la Red de Drenaje D8, sin fugas
            laterales hacia cuencas paralelas.</li>
            <li><b>MFD / D-Infinity:</b> bordes suaves con filtro automático de aporte ≥ 50%.</li>
        </ul>
        <p>El resultado son tres capas nuevas: Cuenca Delimitada, Punto de Drenaje y
        Pendientes de la Cuenca (%).</p>
        """

    # -------------------------------------------------------------------
    # ENTRADAS POR FLUJO DE TRABAJO
    # -------------------------------------------------------------------
    def get_network_inputs(self) -> dict:
        output_dir = self.file_output_dir.filePath().strip()
        return {
            'dem_layer': self.cbo_dem.currentLayer(),
            'apply_fill_sinks': self.chk_apply_fill_sinks.isChecked(),
            'fill_method': self.cbo_method.currentText(),
            'min_slope': self.spn_slope.value(),
            'hillshade_strength': self.spn_hillshade.value(),
            'flow_method': self.cbo_flow_method.currentData(),
            'strahler_threshold': self.spn_strahler_threshold.value(),
            'smooth_channels': self.chk_smooth_channels.isChecked(),
            'smooth_iterations': int(self.cbo_smooth_level.currentData() or 2),
            'output_dir': output_dir if output_dir else None,
        }

    def get_watershed_inputs(self) -> dict:
        return {
            'upslope_method': self.cbo_upslope_method.currentData(),
            'pour_x': self.spn_pour_x.value() if self._pour_point_set else None,
            'pour_y': self.spn_pour_y.value() if self._pour_point_set else None,
            'guided_snap': self.chk_guided_snap.isChecked(),
            'upstream_safety_pixels': float(self.spn_snap_safety_px.value()),
        }