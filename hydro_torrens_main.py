# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Controlador Principal HydroTorrens (Con Grupo 3D)
 Archivo: hydro_torrens_main.py

 Cuatro flujos de trabajo, cada uno con su propio botón en el diálogo
 (ver gui/main_dialog.py):
   - execute_network_processing(): Fill Sinks -> Relieve -> Acumulación de
     Flujo -> Dirección/Strahler/Red de Drenaje/Cuencas preliminares.
   - execute_watershed_processing(): Upslope Area -> Cuenca Delimitada,
     reutilizando el MDE corregido de la Red Hídrica.
   - execute_morphometrics_processing(): recorta MDE y red a la cuenca y
     calcula los 6 grupos de parámetros morfométricos.
   - execute_land_cover_processing(): Cobertura de la Tierra (IDEAM, WFS).

 PERSISTENCIA (novedad): el estado ya no vive en atributos self._last_* sino
 en disco (core/study_state.py -> estudio.json + cuencas/<slug>/...). Las
 pestañas se habilitan según los archivos que EXISTEN, así que se puede
 reabrir QGIS y continuar desde cualquier paso, y se pueden manejar varias
 cuencas por estudio (selector "Cuenca" en la parte superior del diálogo).
-------------------------------------------------------------------------------
"""

import gc
import logging
import os
import tempfile

_LOGGER = logging.getLogger(__name__)

from qgis.PyQt.QtCore import QCoreApplication, QUrl
from qgis.PyQt.QtGui import QAction, QColor, QDesktopServices, QIcon

from qgis.core import (
    Qgis, QgsMessageLog, QgsRasterLayer, QgsVectorLayer, QgsProject,
    QgsApplication, QgsCoordinateTransform, QgsLayerTreeGroup,
    QgsGeometry, QgsPointXY,
)
from qgis.gui import QgsMapToolEmitPoint, QgsRubberBand, QgsVertexMarker
from qgis.PyQt.QtWidgets import QMessageBox, QInputDialog, QFileDialog

from .core.saga_wrapper import SAGAHydrologyWrapper
from .core.symbology import HydrologySymbology
from .core.relief_composer import ReliefComposer
from .core.watershed_delineator import WatershedDelineator
from .core.channel_graph import smooth_channel_network_shapefile
from .core.pour_point_snapper import PourPointSnapper
from .core.dem_diff import DemDiffAnalyzer
from .core.land_cover_fetcher import LandCoverFetcher
from .core.hybrid_land_cover import HybridLandCoverFetcher, compute_weighted_cn
from .core.runoff_coefficient import RunoffCoefficientEngine
from .core.roughness import HydraulicRoughnessEngine
from .core.subdivision_diagnostic import SubdivisionDiagnosticEngine
from .core.flow_calibration import FlowCalibrationEngine
from .core.semidistributed import SemiDistributedEngine
from .core.rational_method import RationalMethodEngine
from .core.unit_hydrographs import UnitHydrographEngine
from .core.basin_clipper import BasinClipper
from .core.morphometrics import MorphometricsEngine
from .core.spatial_selection import SelectedStation, StationSpatialSelector
from .core.station_catalog import StationCatalog, normalize_station_code
from .core.series_gateway import IdeamSeriesGateway
from .core.quality_control import HydroQualityController, build_monthly_matrix, detect_low_outliers_mgbt, extract_ams
from .core.frequency_analysis import (
    RETURN_PERIODS,
    fit_ams_max_distributions,
    idf_from_quantiles_campos_bell,
    idf_invias_basin_weighted,
)
from .core.areal_rainfall import (
    build_areal_daily_series,
    compute_areal_reduction_factor,
    interpolate_isohyets,
)
from .core.hydrology_report import HydrologyReportBuilder
from .core.land_cover_report import LandCoverReportBuilder
from .core.morphometrics_report import MorphometricsReportBuilder
from .core.rational_report import RationalReportBuilder
from .core.report_maps import ReportMapGenerator, get_saved_map_prefs
from .core.processing_provider import HydroTorrensProvider
from .core.study_state import StudyState, slugify, same_path
from .gui import HydroTorrensDialog
from .gui.basin_bar import BasinBar
from .gui.export_reports_dialog import ExportReportsDialog, REPORT_SPECS

PROJECT_SCOPE = "HydroTorrens"
_YES = QMessageBox.StandardButton.Yes
_NO = QMessageBox.StandardButton.No


class HydroTorrens:
    def __init__(self, iface):
        self.iface = iface
        self.plugin_dir = os.path.dirname(__file__)
        self.actions = []
        self.menu_name = '&HydroTorrens'
        self.toolbar = None
        self.dlg = None
        self.bar = None
        self.provider = None
        self.map_tool = None
        self._previous_map_tool = None
        self._snap_rubber = None
        self._snap_marker_point = None
        self._snap_marker_up = None
        self._last_snapped_coords = None

        # Estado PERSISTENTE del estudio activo (reemplaza a los self._last_*).
        self.state = None
        self._applying = False  # evita bucles de señales al sincronizar la UI

        # Modo temporal: carpeta de salida vacía -> una carpeta temporal POR
        # MDE y por sesión (no una por paso). No se recuerda en el proyecto.
        self._temp_roots = {}

    def tr(self, message: str) -> str:
        return QCoreApplication.translate('HydroTorrens', message)

    # -------------------------------------------------------------------
    # CICLO DE VIDA DEL PLUGIN
    # -------------------------------------------------------------------
    def initGui(self):
        icon_path = os.path.join(self.plugin_dir, 'icon.png')
        icon = QIcon(icon_path) if os.path.exists(icon_path) else QIcon()

        self.action = QAction(
            icon,
            self.tr('HydroTorrens - Análisis Hidrológico'),
            self.iface.mainWindow()
        )
        self.action.setStatusTip(self.tr('Abre la herramienta de procesamiento e hidrología de superficie'))
        self.action.triggered.connect(self.run)

        self.iface.addPluginToMenu(self.menu_name, self.action)
        self.iface.addPluginToRasterMenu(self.menu_name, self.action)

        self.toolbar = self.iface.addToolBar('HydroTorrens Toolbar')
        self.toolbar.setObjectName('HydroTorrensToolbar')
        self.toolbar.addAction(self.action)

        self.actions.append(self.action)

        self.tutorial_action = QAction(
            icon,
            self.tr('HydroTorrens - Manual Interactivo (Tutorial)'),
            self.iface.mainWindow()
        )
        self.tutorial_action.setStatusTip(
            self.tr('Abre el manual interactivo paso a paso de HydroTorrens en el navegador')
        )
        self.tutorial_action.triggered.connect(self.open_tutorial)
        self.iface.addPluginToMenu(self.menu_name, self.tutorial_action)
        self.iface.addPluginToRasterMenu(self.menu_name, self.tutorial_action)
        self.actions.append(self.tutorial_action)

        # Registrar el algoritmo en la Caja de Herramientas de Procesos
        self.provider = HydroTorrensProvider()
        QgsApplication.processingRegistry().addProvider(self.provider)

        # Recuperar el estudio al abrir / cerrar proyectos
        project = QgsProject.instance()
        project.readProject.connect(self._on_project_read)
        project.cleared.connect(self._on_project_cleared)

    def unload(self):
        project = QgsProject.instance()
        for signal, slot in ((project.readProject, self._on_project_read),
                             (project.cleared, self._on_project_cleared)):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass

        for action in self.actions:
            self.iface.removePluginMenu(self.menu_name, action)
            self.iface.removePluginRasterMenu(self.menu_name, action)

        self._clear_snap_preview()

        if self.toolbar:
            del self.toolbar

        if self.provider:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None

    def run(self):
        if self.dlg is None:
            self.dlg = HydroTorrensDialog(self.iface.mainWindow())
            self.dlg.btn_run_network.clicked.connect(self.execute_network_processing)
            self.dlg.btn_run_watershed.clicked.connect(self.execute_watershed_processing)
            self.dlg.btn_run_morphometrics.clicked.connect(self.execute_morphometrics_processing)
            self.dlg.btn_run_land_cover.clicked.connect(self.execute_land_cover_processing)
            self.dlg.tab_hydrology.run_stations_requested.connect(self.execute_stations_processing)
            self.dlg.tab_hydrology.recompute_weights_requested.connect(self.execute_recompute_thiessen)
            self.dlg.tab_hydrology.sync_catalog_requested.connect(self.execute_sync_station_catalog)
            self.dlg.tab_hydrology.import_dhime_requested.connect(self.execute_import_dhime_series)
            self.dlg.tab_hydrology.fetch_api_requested.connect(self.execute_fetch_api_series)
            self.dlg.tab_hydrology.run_qc_requested.connect(self.execute_hydrology_qc)
            self.dlg.tab_hydrology.run_frequency_idf_requested.connect(self.execute_frequency_idf_processing)
            self.dlg.tab_hydrology.export_html_report_requested.connect(self.execute_export_hydrology_html)
            self.dlg.tab_rational.run_requested.connect(self.execute_rational_processing)
            self.dlg.tab_rational.delineate_subbasins_requested.connect(self.execute_delineate_subbasins)
            self.dlg.tab_rational.pick_subbasin_point_requested.connect(self.activate_subbasin_point_tool)
            self.dlg.tab_rational.export_hechms_requested.connect(self.execute_export_hechms)
            self.dlg.tab_rational.semidist_topology_edited.connect(self.on_semidist_topology_edited)
            self.dlg.tab_calibration.run_calibration_requested.connect(self.execute_flow_calibration)
            self.dlg.tab_calibration.apply_calibrated_params_requested.connect(self.on_apply_calibrated_params)
            self.dlg.tab_calibration.clear_calibration_requested.connect(self.on_clear_flow_calibration)
            self.dlg.tab_calibration.export_reports_requested.connect(self.on_export_reports_requested)
            self.dlg.pick_point_requested.connect(self.activate_pour_point_tool)
            self.dlg.pick_discharge_point_requested.connect(self.activate_discharge_point_tool)
            self.dlg.roughness_overrides_changed.connect(self.on_roughness_overrides_changed)
            self.dlg.export_roughness_shp_requested.connect(self.execute_export_roughness_shp)

            # Barra Estudio / Cuenca, insertada arriba de las pestañas sin
            # tocar main_dialog.py
            self.bar = BasinBar(self.dlg)
            self.dlg.layout().insertWidget(0, self.bar)
            self.bar.basin_selected.connect(self.on_basin_selected)
            self.bar.new_basin_requested.connect(self.on_new_basin_requested)
            self.bar.open_study_requested.connect(self.on_open_study_requested)
            self.bar.step_jump_requested.connect(self._on_step_pill_clicked)
            self.bar.export_reports_requested.connect(self.on_export_reports_requested)
            self.bar.language_changed.connect(self.on_language_changed)
            self.bar.tutorial_requested.connect(self.open_tutorial)
            self.dlg.file_output_dir.fileChanged.connect(self.on_output_dir_changed)
            self.dlg.cbo_dem.layerChanged.connect(self.on_dem_selected)
            self.dlg.set_map_context_provider(self._collect_map_context)

            recovered_via = None
            if self.state is None:
                recovered_via = self._load_state_from_project()
            self._apply_state_to_dialog(auto_jump=bool(self.state is not None), recovered_via=recovered_via)
            self.dlg.apply_language()
            self.bar.sync_language_button()

        self.dlg.show()
        self.dlg.raise_()
        self.dlg.activateWindow()

    def on_language_changed(self, lang: str):
        """Sincroniza en vivo el idioma (ES / EN) en el diálogo completo y la barra superior."""
        if self.dlg is not None:
            self.dlg.apply_language(lang)
        if self.bar is not None:
            self.bar.sync_language_button(lang)

    def open_tutorial(self):
        """Abre el manual interactivo en GitHub Pages sincronizado con el idioma y paso activos."""
        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtGui import QDesktopServices
        from .core.i18n import build_tutorial_url

        tab_idx = self.dlg.tabs.currentIndex() if self.dlg is not None else None
        url = build_tutorial_url(tab_index=tab_idx)
        QDesktopServices.openUrl(QUrl(url))

    # -------------------------------------------------------------------
    # PERSISTENCIA: cargar / guardar / sincronizar con la interfaz
    # -------------------------------------------------------------------
    def _log(self, message):
        if self.dlg is not None:
            self.dlg.log_message(message)
        else:
            QgsMessageLog.logMessage(message, "HydroTorrens", Qgis.MessageLevel.Info)

    def _is_temp(self, root):
        return any(same_path(root, t) for t in self._temp_roots.values())

    def _remember_in_project(self):
        # Una carpeta temporal no se recuerda en .qgz (desaparecerá con el sistema),
        # pero sí se conserva la última carpeta permanente en QgsSettings para "Abrir estudio…".
        if self.state is not None and not self._is_temp(self.state.root):
            QgsProject.instance().writeEntry(PROJECT_SCOPE, "study_root", self.state.root)
            try:
                from qgis.core import QgsSettings
                QgsSettings().setValue("hydro_torrens/last_study_root", self.state.root)
            except Exception as exc:
                _LOGGER.debug("No se pudo guardar last_study_root en QgsSettings: %s", exc)

    def _save_state(self):
        if self.state is None:
            return
        try:
            self.state.save()
        except OSError as err:
            self._log(f"⚠️ No se pudo escribir estudio.json: {err}")
        self._remember_in_project()

    def _discover_study_root(self):
        """
        Auto-descubrimiento en 3 niveles automáticos (cero pérdida tras reinstalar
        el plugin en caliente o al reabrir/mover un proyecto QGIS):
          1. Propiedad `study_root` del proyecto QGIS.
          2. Capas cargadas en el proyecto actual (priorizando capas etiquetadas
             por HydroTorrens o salidas conocidas: cuenca_delimitada, dem_filled,
             red_drenaje, estaciones_influencia, cobertura, rugosidad) subiendo
             hasta 3 directorios padre en busca de `estudio.json`.
          3. Carpeta del archivo `.qgz/.qgs` abierto (y subcarpetas inmediatas).
        """
        # Nivel 1: entrada explícita del proyecto QGIS
        root, ok = QgsProject.instance().readEntry(PROJECT_SCOPE, "study_root", "")
        if ok and root and os.path.isdir(root):
            st = StudyState.load(root)
            if st is not None:
                return st, "proyecto QGIS"

        # Nivel 2: capas actualmente cargadas en QGIS (resiste reinstalación, modo temporal y traslados)
        known_files = {
            "cuenca_delimitada.shp",
            "dem_filled.tif",
            "red_drenaje.shp",
            "punto_drenaje.shp",
            "cobertura_clc.shp",
            "cobertura_hibrida_10m.shp",
            "rugosidad_manning.shp",
            "estaciones_influencia.gpkg",
            "caudal_racional_salida.shp",
        }
        candidates = []
        for lyr in QgsProject.instance().mapLayers().values():
            src = (lyr.source() or "").split("|")[0].strip()
            if not src or not os.path.exists(src):
                continue
            has_tag = bool(lyr.customProperty("hydro_torrens/role"))
            is_known = os.path.basename(src).lower() in known_files
            prio = 0 if has_tag else (1 if is_known else 2)
            candidates.append((prio, src))
        candidates.sort(key=lambda t: t[0])

        checked_roots = set()
        for _, src in candidates:
            found = StudyState.find_manifest_upwards(src, max_levels=3)
            if not found:
                continue
            norm_f = os.path.normcase(os.path.normpath(found))
            if norm_f in checked_roots:
                continue
            checked_roots.add(norm_f)
            st = StudyState.load(found)
            if st is not None:
                return st, "capas activas de QGIS"

        # Nivel 3: carpeta del proyecto .qgz/.qgs y subcarpetas inmediatas
        proj_file = (QgsProject.instance().fileName() or "").strip()
        if proj_file and os.path.isfile(proj_file):
            proj_dir = os.path.dirname(proj_file)
            for cand_dir in [proj_dir] + [
                os.path.join(proj_dir, name)
                for name in sorted(os.listdir(proj_dir))
                if os.path.isdir(os.path.join(proj_dir, name))
            ]:
                st = StudyState.load(cand_dir)
                if st is not None:
                    return st, "carpeta del proyecto QGIS"

        return None, None

    def _load_state_from_project(self):
        st, via = self._discover_study_root()
        self.state = st
        if st is not None:
            # Si proviene de carpeta temporal aún viva tras reinstalar el plugin, re-asociarla
            tmp_base = os.path.normcase(os.path.normpath(tempfile.gettempdir()))
            st_norm = os.path.normcase(os.path.normpath(st.root))
            if st_norm.startswith(tmp_base) and st.data.get("dem_source"):
                self._temp_roots[st.data["dem_source"]] = st.root
        return via

    def _on_project_read(self, *_args):
        self.state = None
        via = self._load_state_from_project()
        if self.dlg is not None:
            self._apply_state_to_dialog(auto_jump=bool(self.state is not None), recovered_via=via)

    def _on_step_pill_clicked(self, tab_index: int):
        if self.dlg is not None and 0 <= tab_index < self.dlg.tabs.count():
            self.dlg.tabs.setCurrentIndex(tab_index)

    def on_open_study_requested(self):
        """Permite abrir cualquier carpeta con estudio previo (estudio.json o legado) en un clic."""
        if self.dlg is None:
            return
        start_dir = ""
        if self.state is not None and os.path.isdir(self.state.root):
            start_dir = self.state.root
        else:
            try:
                from qgis.core import QgsSettings
                saved = str(QgsSettings().value("hydro_torrens/last_study_root", "") or "")
                if saved and os.path.isdir(saved):
                    start_dir = saved
            except Exception as exc:
                _LOGGER.debug("No se pudo leer last_study_root: %s", exc)
        if not start_dir:
            pf = (QgsProject.instance().fileName() or "").strip()
            if pf and os.path.isfile(pf):
                start_dir = os.path.dirname(pf)

        chosen = QFileDialog.getExistingDirectory(
            self.dlg,
            "Abrir carpeta de estudio previo de HydroTorrens",
            start_dir,
        )
        if not chosen:
            return
        found_root = StudyState.find_manifest_upwards(chosen, max_levels=2) or chosen
        st = StudyState.load(found_root)
        if st is None:
            QMessageBox.information(
                self.dlg,
                "HydroTorrens",
                f"No se encontró un estudio previo (estudio.json ni red hídrica previa) en:\n{chosen}",
            )
            return
        self.state = st
        self._remember_in_project()
        self._apply_state_to_dialog(auto_jump=True, recovered_via="carpeta seleccionada")
        if self.state.network_ready():
            self._ensure_study_and_basin_layers_loaded(self.state.active_slug())

    def _on_project_cleared(self, *_args):
        self.state = None
        if self.dlg is not None:
            try:
                self._apply_state_to_dialog()
            except RuntimeError:
                pass  # el diálogo ya fue destruido (cierre de QGIS)

    def on_dem_selected(self, layer):
        """
        Cuando el usuario selecciona otro MDE en la Pestaña 1 dentro del mismo
        proyecto QGIS, desacopla la Carpeta de Salida del estudio anterior (si
        pertenecía a otro MDE) para evitar conflictos de sobrescritura o falsos
        reúsos, y restaura el estado de sesión si ese MDE ya tenía estudio.
        """
        if self._applying or self.dlg is None:
            return
        if layer is None or not isinstance(layer, QgsRasterLayer):
            return

        new_src = layer.source()
        cur_dir = (self.dlg.file_output_dir.filePath() or "").strip()

        # Si la carpeta de salida actual pertenece a otro MDE, limpiarla
        # para evitar bloquear o mezclar archivos entre MDEs en el mismo proyecto.
        if cur_dir and os.path.isdir(cur_dir):
            existing = StudyState.load(cur_dir)
            prev_src = existing.data.get("dem_source") if existing else None
            if existing is not None and prev_src and not same_path(prev_src, new_src):
                was = self._applying
                self._applying = True
                try:
                    self.dlg.file_output_dir.blockSignals(True)
                    self.dlg.file_output_dir.setFilePath("")
                    self.dlg.file_output_dir.blockSignals(False)
                    self.dlg.chk_apply_fill_sinks.setChecked(True)
                finally:
                    self._applying = was
                self._log(
                    f"ℹ️ Nuevo MDE seleccionado («{layer.name()}»): se limpió la Carpeta de Salida "
                    "del estudio anterior para evitar conflictos. Define una carpeta nueva o ejecuta en modo temporal."
                )

        # Si este MDE ya tiene un estudio temporal activo en esta sesión, retomarlo
        temp_root = self._temp_roots.get(new_src)
        if temp_root and os.path.isdir(temp_root):
            st_tmp = StudyState.load(temp_root)
            if st_tmp is not None and (self.state is None or not same_path(self.state.root, st_tmp.root)):
                self.state = st_tmp
                self._apply_state_to_dialog()
                self._ensure_study_and_basin_layers_loaded(self.state.active_slug())

    def on_output_dir_changed(self, path):
        """El usuario eligió otra carpeta: si contiene un estudio, lo carga y sincroniza capas."""
        if self._applying or self.dlg is None:
            return
        path = (path or "").strip()
        if not path:
            return
        if self.state is not None and same_path(path, self.state.root):
            return
        self.state = StudyState.load(path) if os.path.isdir(path) else None
        if self.state is not None:
            self._remember_in_project()
        self._apply_state_to_dialog(auto_jump=bool(self.state is not None), recovered_via="carpeta de salida")
        if self.state is not None and self.state.network_ready():
            self._ensure_study_and_basin_layers_loaded(self.state.active_slug())

    def on_basin_selected(self, slug):
        if self._applying or self.state is None or slug not in self.state.basins():
            return
        self.state.set_active(slug)
        self._save_state()
        self._apply_basin_to_dialog()
        self._refresh_ready_flags()
        self._ensure_study_and_basin_layers_loaded(slug)

    def on_new_basin_requested(self):
        if self.state is None or not self.state.network_ready():
            QMessageBox.warning(
                self.dlg, "HydroTorrens",
                "Primero ejecuta la pestaña \"1. Red Hídrica\" (o elige en «Carpeta de Salida» "
                "una carpeta con un estudio previo)."
            )
            return
        default = f"Cuenca {len(self.state.basins()) + 1}"
        name, ok = QInputDialog.getText(self.dlg, "HydroTorrens", "Nombre de la nueva cuenca:", text=default)
        if not ok or not name.strip():
            return
        self.state.add_basin(name.strip())
        self._save_state()
        self._sync_study_widgets()
        self._apply_basin_to_dialog()
        self._refresh_ready_flags()
        self.dlg.tabs.setCurrentWidget(self.dlg.tab_watershed)

    def _ensure_active_basin(self):
        """Devuelve el slug de la cuenca activa; si no hay, pide un nombre."""
        slug = self.state.active_slug()
        if slug:
            return slug
        default = f"Cuenca {len(self.state.basins()) + 1}"
        name, ok = QInputDialog.getText(self.dlg, "HydroTorrens", "Nombre de la cuenca a delimitar:", text=default)
        if not ok or not name.strip():
            return None
        slug = self.state.add_basin(name.strip())
        self._save_state()
        self._sync_study_widgets()
        return slug

    def _apply_state_to_dialog(self, *, auto_jump: bool = False, recovered_via: str = None):
        """Refleja todo el estado en disco en el diálogo (al abrir, cambiar de
        carpeta o de proyecto) y salta opcionalmente al siguiente paso pendiente."""
        if self.dlg is None or self.bar is None:
            return
        was = self._applying
        self._applying = True
        try:
            self._sync_study_widgets()
            if self.state is not None:
                self._restore_network_inputs(self.state)
            self._apply_basin_to_dialog()
        finally:
            self._applying = was
        self._refresh_ready_flags()

        if auto_jump and self.state is not None:
            prog = self.state.detect_progress()
            if prog.get("completed_count", 0) > 0:
                target_idx = int(prog.get("next_tab_index", 0))
                if 0 <= target_idx < self.dlg.tabs.count():
                    self.dlg.tabs.setCurrentIndex(target_idx)
                study_name = self.state.data.get("dem_name") or os.path.basename(self.state.root)
                via_txt = f" ({recovered_via})" if recovered_via else ""
                self._log(
                    f"📂 Estudio recuperado automáticamente{via_txt}: «{study_name}» — "
                    f"{prog['summary_label']}."
                )

    def _sync_study_widgets(self):
        """Carpeta de salida + barra de estudio/cuenca."""
        if self.dlg is None or self.bar is None:
            return
        was = self._applying
        self._applying = True
        try:
            st = self.state
            if st is None:
                self.bar.set_study_text(None)
                self.bar.set_basins([], None)
                return
            widget = self.dlg.file_output_dir
            temp = self._is_temp(st.root)
            widget.blockSignals(True)
            widget.setFilePath("" if temp else st.root)  # vacío = temporal
            widget.blockSignals(False)
            name = st.data.get("dem_name") or os.path.basename(st.root)
            if temp:
                self.bar.set_study_text(
                    f"Estudio TEMPORAL: {name}  ·  se pierde al cerrar QGIS (define una carpeta para conservarlo)",
                    st.root
                )
            else:
                self.bar.set_study_text(f"Estudio: {name}  ·  {st.root}", st.root)
            items = [(s, b.get("name", s)) for s, b in st.basins().items()]
            self.bar.set_basins(items, st.active_slug())
        finally:
            self._applying = was

    def _restore_network_inputs(self, st):
        d = self.dlg
        params = st.data.get("params") or {}
        try:
            if params.get("min_slope") is not None:
                d.spn_slope.setValue(float(params["min_slope"]))
            if params.get("hillshade_strength") is not None:
                d.spn_hillshade.setValue(float(params["hillshade_strength"]))
            if params.get("strahler_threshold") is not None:
                d.spn_strahler_threshold.setValue(int(params["strahler_threshold"]))
            if params.get("flow_method") is not None:
                idx = d.cbo_flow_method.findData(params["flow_method"])
                if idx >= 0:
                    d.cbo_flow_method.setCurrentIndex(idx)
        except (TypeError, ValueError):
            pass
        src = st.data.get("dem_source")
        if src:
            for layer in QgsProject.instance().mapLayers().values():
                if isinstance(layer, QgsRasterLayer) and same_path(layer.source(), src):
                    d.cbo_dem.setLayer(layer)
                    break

    def _apply_basin_to_dialog(self):
        """Punto de drenaje + tablas/gráficos de la cuenca activa."""
        if self.dlg is None:
            return
        d = self.dlg
        st = self.state
        slug = st.active_slug() if st else None
        self._clear_morphometrics_ui()
        self._clear_land_cover_ui()
        self._clear_hydrology_ui()
        if not slug:
            self._reset_pour_point_ui()
            return

        basin = st.basin(slug)
        px, py = basin.get("pour_x"), basin.get("pour_y")
        if px is not None and py is not None:
            d.set_pour_point(px, py)
            d.lbl_pour_point_status.setText(
                f"Guardado en la cuenca «{basin.get('name', slug)}»: ({px:.2f}, {py:.2f})"
            )
        else:
            self._reset_pour_point_ui()

        if basin.get("upslope_method") is not None:
            idx = d.cbo_upslope_method.findData(basin["upslope_method"])
            if idx >= 0:
                d.cbo_upslope_method.setCurrentIndex(idx)

        try:
            morph = st.load_results(slug, "morphometrics")
            if morph:
                d.display_morphometrics(morph)
        except Exception as err:
            self._log(f"⚠️ No se pudieron restaurar los resultados morfométricos: {err}")
        try:
            land = st.load_results(slug, "land_cover")
            if land and land.get("stats"):
                if land.get("source_mode"):
                    idx_s = d.cbo_land_cover_source.findData(land.get("source_mode"))
                    if idx_s >= 0:
                        d.cbo_land_cover_source.setCurrentIndex(idx_s)
                idx = d.cbo_land_cover_field.findData(land.get("field"))
                if idx >= 0:
                    d.cbo_land_cover_field.setCurrentIndex(idx)
                d.display_land_cover(land["stats"], metadata=land)
        except Exception as err:
            self._log(f"⚠️ No se pudo restaurar la cobertura de la tierra: {err}")
        try:
            stations_payload = st.load_results(slug, "stations_influence")
            if stations_payload and stations_payload.get("stations"):
                d.tab_hydrology.display_results(stations_payload)
        except Exception as err:
            self._log(f"Aviso: no se pudieron restaurar las estaciones IDEAM: {err}")
        try:
            series_dir = os.path.join(st.basin_dir(slug), "hidrologia", "series")
            cached_series = IdeamSeriesGateway.load_series_cache(series_dir)
            if cached_series:
                d.tab_hydrology.display_loaded_series(
                    {c: ts.metadata_dict() for c, ts in cached_series.items()}
                )
            qc_payload = st.load_results(slug, "hydrology_qc")
            if qc_payload and qc_payload.get("summary_by_station"):
                d.tab_hydrology.display_qc_results(qc_payload)
            freq_payload = st.load_results(slug, "hydrology_frequency_idf")
            if freq_payload and freq_payload.get("basin_quantiles_24h_mm"):
                d.tab_hydrology.display_frequency_idf_results(freq_payload)
        except Exception as err:
            self._log(f"Aviso: no se pudo restaurar el QA/QC hidrológico: {err}")
        try:
            rat_payload = st.load_results(slug, "rational_method")
            if rat_payload and rat_payload.get("primary_rows"):
                d.tab_rational.display_results(rat_payload)
                d.tab_calibration.set_step6_context(rat_payload)
            else:
                d.tab_rational.clear_results()
                d.tab_calibration.set_step6_context(None)
        except Exception as err:
            self._log(f"Aviso: no se pudo restaurar el Caudal Racional: {err}")

        try:
            cal_payload = st.load_results(slug, "flow_calibration")
            d.tab_calibration.display_results(cal_payload if (cal_payload and cal_payload.get("enabled")) else None)
        except Exception as err:
            self._log(f"Aviso: no se pudo restaurar la Calibración Hidrométrica: {err}")

    def _mark_step_and_notify(self, slug: str, step_num: int, reason: str) -> None:
        """Registra recálculo de step_num en el DAG y notifica si pasos posteriores quedaron en ámbar."""
        st = self.state
        if not (st and slug):
            return
        marked = st.mark_step_updated(slug, step_num, reason=reason)
        self._save_state()
        if marked and self.dlg is not None:
            m_txt = ", ".join(str(s) for s in marked)
            self.dlg.log_message(
                f"⚠️ Cambio en {reason}: Paso(s) {m_txt} marcados en ámbar (⚠) para recalcular antes de exportar informes."
            )

    def _refresh_ready_flags(self):
        """Habilita las pestañas según los archivos que EXISTEN en disco."""
        if self.dlg is None:
            return
        st = self.state
        net_ready = bool(st and st.network_ready())
        slug = st.active_slug() if st else None
        basin_ready = bool(net_ready and slug and st.basin_ready(slug))
        self.dlg.set_watershed_ready(net_ready)
        self.dlg.set_morphometrics_ready(basin_ready)
        self.dlg.set_land_cover_ready(basin_ready)
        if self.bar is not None:
            self.bar.set_progress(st.detect_progress(slug) if st is not None else None)
        self.dlg.set_hydrology_ready(basin_ready)
        self._refresh_rational_context()

    def _refresh_rational_context(self):
        """Actualiza prerrequisitos e indicadores de referencia en la Pestaña 6."""
        if self.dlg is None:
            return
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug and st.basin_ready(slug)):
            self.dlg.tab_rational.set_context_summary(ready=False)
            return

        basin = st.basin(slug) or {}
        basin_name = basin.get("name") or slug
        morph = st.load_results(slug, "morphometrics") or {}
        land = st.load_results(slug, "land_cover") or {}
        freq = st.load_results(slug, "hydrology_frequency_idf") or {}

        area_km2 = (morph.get("basic") or {}).get("area_km2") or freq.get("area_km2")
        if area_km2 is None:
            wshp = st.basin_path(slug, "watershed_shp")
            if wshp:
                vlyr = QgsVectorLayer(wshp, "tmp_area", "ogr")
                if vlyr.isValid():
                    area_m2 = sum(f.geometry().area() for f in vlyr.getFeatures() if f.hasGeometry())
                    if area_m2 > 0:
                        area_km2 = area_m2 / 1_000_000.0

        has_idf = bool(freq.get("idf_campos_bell") or freq.get("idf_invias") or freq.get("basin_quantiles_24h_mm"))
        p10_val = (freq.get("basin_quantiles_24h_mm") or {}).get("10")
        runoff_c_payload = land.get("runoff_c_summary")
        ready = bool(area_km2 and float(area_km2) > 0 and has_idf)
        self.dlg.tab_rational.set_context_summary(
            ready=ready,
            basin_name=basin_name,
            area_km2=float(area_km2) if area_km2 else None,
            morpho_payload=morph,
            runoff_c_payload=runoff_c_payload,
            cn_summary=land.get("cn_summary"),
            land_cover_payload=land,
            freq_payload=freq,
            has_idf=has_idf,
            p10_24h_mm=float(p10_val) if p10_val else None,
        )
        sd_topo = st.load_results(slug, "semidist_topology")
        self.dlg.tab_rational.set_semidist_topology(sd_topo)

    def _reset_pour_point_ui(self):
        d = self.dlg
        d.spn_pour_x.blockSignals(True)
        d.spn_pour_y.blockSignals(True)
        d.spn_pour_x.setValue(0.0)
        d.spn_pour_y.setValue(0.0)
        d.spn_pour_x.blockSignals(False)
        d.spn_pour_y.blockSignals(False)
        d._pour_point_set = False
        d.lbl_pour_point_status.setText("Sin punto seleccionado.")

    def _clear_morphometrics_ui(self):
        d = self.dlg
        d._last_morphometrics_results = None
        d.table_morphometrics.clearSpans()
        d.table_morphometrics.setRowCount(0)
        d.btn_export_csv.setEnabled(False)
        d.btn_export_html.setEnabled(False)
        d._plot_hypsometric_curve([])
        d._plot_longitudinal_profile([])
        d._plot_width_function([])

    def _clear_land_cover_ui(self):
        d = self.dlg
        d._last_land_cover_stats = None
        d._last_land_cover_meta = {}
        d._lc_roughness_overrides = {}
        d.table_land_cover.setRowCount(0)
        d.btn_export_land_cover_csv.setEnabled(False)
        d.btn_export_land_cover_html.setEnabled(False)
        d.btn_export_roughness_shp.setEnabled(False)
        d.btn_reset_roughness.setEnabled(False)
        d.btn_apply_cn_to_tc.setEnabled(False)
        d.sync_cn_from_land_cover(None)
        d._plot_land_cover_chart([])

    def _clear_hydrology_ui(self):
        if self.dlg is not None:
            self.dlg.tab_hydrology.clear_results()

    def _set_busy(self, busy):
        if self.bar is not None:
            self.bar.setEnabled(not busy)

    def _resolve_output_dir(self, output_dir, dem_layer):
        """Carpeta del estudio. Con carpeta explícita se guarda de forma
        permanente. Vacía = modo temporal: una sola carpeta temporal por MDE
        (reutilizada en toda la sesión), que no se recuerda en el proyecto."""
        if output_dir:
            return output_dir
        key = dem_layer.source()
        root = self._temp_roots.get(key)
        if root is None or not os.path.isdir(root):
            root = tempfile.mkdtemp(prefix=f"hydro_torrens_{slugify(dem_layer.name(), 'mde')}_")
            self._temp_roots[key] = root
        return root

    # -------------------------------------------------------------------
    # CAPAS: etiquetado, limpieza, visibilidad y sincronización con QGIS
    # -------------------------------------------------------------------
    @staticmethod
    def _same_study_prop(prop_val, target_root) -> bool:
        if not prop_val or not target_root:
            return False
        return same_path(str(prop_val), str(target_root))

    @staticmethod
    def _layer_source_file(layer) -> str:
        try:
            src = str(layer.source() or "")
            return src.split("|", 1)[0].strip()
        except Exception:
            return ""

    def _tag(self, layer, step, slug=None):
        layer.setCustomProperty("hydrotorrens/study", os.path.normpath(self.state.root))
        layer.setCustomProperty("hydrotorrens/step", step)
        if slug:
            layer.setCustomProperty("hydrotorrens/basin", slug)

    def _remove_tagged_layers(self, step, slug=None):
        """Quita del proyecto las capas de una corrida anterior usando same_path
        (evita duplicados y bloqueos de archivo al sobrescribir en Windows)."""
        import gc

        if self.state is None:
            return
        project = QgsProject.instance()
        ids = []
        for lid, lyr in project.mapLayers().items():
            if not self._same_study_prop(lyr.customProperty("hydrotorrens/study"), self.state.root):
                continue
            if lyr.customProperty("hydrotorrens/step") != step:
                continue
            if slug is not None and lyr.customProperty("hydrotorrens/basin") != slug:
                continue
            ids.append(lid)
        if ids:
            project.removeMapLayers(ids)
            QCoreApplication.processEvents()
            gc.collect()

    def _remove_layers_by_paths(self, paths):
        """Retira cualquier capa en el proyecto que apunte a archivos que se van a sobrescribir."""
        import gc

        clean_paths = [p for p in (paths or []) if p]
        if not clean_paths:
            return
        project = QgsProject.instance()
        ids = []
        for lid, lyr in project.mapLayers().items():
            src = self._layer_source_file(lyr)
            if src and any(same_path(src, target) for target in clean_paths):
                ids.append(lid)
        if ids:
            project.removeMapLayers(ids)
            QCoreApplication.processEvents()
            gc.collect()

    def _set_tagged_layers_visibility(self, step, slug=None, visible: bool = False):
        """Activa o desactiva la visibilidad en el panel de capas para un paso etiquetado."""
        if self.state is None:
            return
        project = QgsProject.instance()
        root = project.layerTreeRoot()
        for node in root.findLayers():
            lyr = node.layer()
            if lyr is None:
                continue
            if not self._same_study_prop(lyr.customProperty("hydrotorrens/study"), self.state.root):
                continue
            if lyr.customProperty("hydrotorrens/step") != step:
                continue
            if slug is not None and lyr.customProperty("hydrotorrens/basin") != slug:
                continue
            node.setItemVisibilityChecked(bool(visible))

    def _study_group(self):
        root = QgsProject.instance().layerTreeRoot()
        st = self.state
        norm_root = os.path.normpath(st.root)
        for child in root.children():
            if isinstance(child, QgsLayerTreeGroup) and self._same_study_prop(
                child.customProperty("hydrotorrens/study"), norm_root
            ):
                child.setItemVisibilityChecked(True)
                return child
        base = st.data.get("group_name") or f"🌊 {st.data.get('dem_name', 'MDE')} (Hidrología)"
        group = root.findGroup(base)
        if group is not None:
            prop = group.customProperty("hydrotorrens/study")
            if prop and not self._same_study_prop(prop, norm_root):
                # El nombre ya lo usa otro estudio del mismo proyecto
                name, i = f"{base} [{os.path.basename(norm_root)}]", 2
                while root.findGroup(name) is not None:
                    name = f"{base} [{os.path.basename(norm_root)}] {i}"
                    i += 1
                group = None
                base = name
        if group is None:
            # Insertar en la parte superior del Panel de Capas para que no quede
            # tapado debajo de estudios o rásteres anteriores del mismo proyecto.
            group = root.insertGroup(0, base)
        group.setCustomProperty("hydrotorrens/study", norm_root)
        group.setItemVisibilityChecked(True)
        return group

    def _basin_group(self, slug):
        study_group = self._study_group()
        study_group.setItemVisibilityChecked(True)
        for child in study_group.children():
            if isinstance(child, QgsLayerTreeGroup) and child.customProperty("hydrotorrens/basin") == slug:
                child.setItemVisibilityChecked(True)
                return child
        name = self.state.basin(slug).get("name", slug)
        group = study_group.insertGroup(0, f"📍 Cuenca: {name}")
        group.setCustomProperty("hydrotorrens/basin", slug)
        group.setItemVisibilityChecked(True)
        return group

    def _activate_study_visibility(self, active_slug=None):
        """
        Enciende el grupo del estudio activo (y de la cuenca activa, si aplica)
        y apaga los grupos de otros estudios / cuencas hermanas para evitar que
        capas anteriores tapen visualmente el MDE o cuenca recién cargada.
        """
        if self.state is None:
            return
        root = QgsProject.instance().layerTreeRoot()
        active_group = None
        for child in root.children():
            if not isinstance(child, QgsLayerTreeGroup):
                continue
            prop = child.customProperty("hydrotorrens/study")
            if not prop:
                continue
            is_active = self._same_study_prop(prop, self.state.root)
            child.setItemVisibilityChecked(is_active)
            child.setExpanded(is_active)
            if is_active:
                active_group = child

        if active_group is not None and active_slug:
            for sub in active_group.children():
                if not isinstance(sub, QgsLayerTreeGroup):
                    continue
                bprop = sub.customProperty("hydrotorrens/basin")
                if not bprop:
                    continue
                is_cur_basin = (str(bprop) == str(active_slug))
                sub.setItemVisibilityChecked(is_cur_basin)
                sub.setExpanded(is_cur_basin)

    def _zoom_to_layer(self, layer):
        """Encuadra y refresca el lienzo de QGIS sobre la capa indicada (con reyección segura)."""
        if layer is None or not layer.isValid() or not self.iface:
            return
        try:
            canvas = self.iface.mapCanvas()
            if canvas is None:
                return
            ext = layer.extent()
            if ext is None or ext.isEmpty():
                canvas.refreshAllLayers()
                return
            dst_crs = canvas.mapSettings().destinationCrs()
            if layer.crs().isValid() and dst_crs.isValid() and layer.crs() != dst_crs:
                tx = QgsCoordinateTransform(layer.crs(), dst_crs, QgsProject.instance())
                ext = tx.transformBoundingBox(ext)
            ext.scale(1.08)
            canvas.setExtent(ext)
            canvas.refreshAllLayers()
        except Exception as exc:
            _LOGGER.debug("Ajuste de extensión en lienzo omitido: %s", exc)

    def _find_loaded_layer_by_path(self, path):
        if not path:
            return None
        for lyr in QgsProject.instance().mapLayers().values():
            src = self._layer_source_file(lyr)
            if src and same_path(src, path):
                return lyr
        return None

    def _ensure_study_and_basin_layers_loaded(self, slug=None):
        """
        Verifica que las capas principales del estudio y de la cuenca activa
        estén cargadas y visibles en QGIS; si faltan (ej. al cambiar de cuenca,
        cambiar carpeta o reabrir proyecto), las recarga desde disco con su estilo.
        """
        st = self.state
        if st is None or not st.network_ready():
            return

        project = QgsProject.instance()
        study_group = self._study_group()
        zoom_target = None

        # 1. Asegurar capas núcleo de red (Relieve + Red de Drenaje)
        net_specs = [
            ("segments", "Red_de_Drenaje", "vector", (
                HydrologySymbology.style_drainage_network_vector,
                HydrologySymbology.style_drainage_network_labels,
            )),
            ("relief", f"{st.data.get('dem_name', 'MDE')}_Relieve3D", "raster", ()),
        ]
        for key, lname, kind, style_fns in net_specs:
            p = st.network_path(key)
            if not p:
                continue
            existing = self._find_loaded_layer_by_path(p)
            if existing is not None:
                if zoom_target is None:
                    zoom_target = existing
                continue
            lyr = QgsVectorLayer(p, lname, "ogr") if kind == "vector" else QgsRasterLayer(p, lname)
            if lyr.isValid():
                for fn in style_fns:
                    try:
                        fn(lyr)
                    except Exception as exc:
                        _LOGGER.debug("Simbología opcional de red omitida: %s", exc)
                project.addMapLayer(lyr, False)
                self._tag(lyr, "network")
                study_group.addLayer(lyr)
                if zoom_target is None:
                    zoom_target = lyr

        # 2. Asegurar capas clave de la cuenca activa si ya está delimitada
        if slug and st.basin_ready(slug):
            bdir = st.basin_dir(slug, create=False)
            basin_group = self._basin_group(slug)
            ws_layer_loaded = None

            basin_specs = [
                (st.basin_path(slug, "pour_shp"), f"Punto_de_Drenaje_{slug}", "vector", "watershed",
                 (HydrologySymbology.style_pour_point,)),
                (st.basin_path(slug, "watershed_shp"), f"Cuenca_Delimitada_{slug}", "vector", "watershed",
                 (HydrologySymbology.style_watershed_polygon,)),
                (os.path.join(bdir, "cauce_principal.shp"), f"Cauce_Principal_{slug}", "vector", "morphometrics",
                 (HydrologySymbology.style_main_channel,)),
                (os.path.join(bdir, "red_drenaje_cuenca.shp"), f"Red_de_Drenaje_Cuenca_{slug}", "vector", "morphometrics",
                 (HydrologySymbology.style_drainage_network_vector,)),
            ]
            for p, lname, kind, step_tag, style_fns in basin_specs:
                if not p or not os.path.isfile(p):
                    continue
                existing = self._find_loaded_layer_by_path(p)
                if existing is not None:
                    if step_tag == "watershed" and "Cuenca_Delimitada" in lname:
                        ws_layer_loaded = existing
                    continue
                lyr = QgsVectorLayer(p, lname, "ogr") if kind == "vector" else QgsRasterLayer(p, lname)
                if lyr.isValid():
                    for fn in style_fns:
                        try:
                            fn(lyr)
                        except Exception as exc:
                            _LOGGER.debug("Simbología opcional de cuenca omitida: %s", exc)
                    project.addMapLayer(lyr, False)
                    self._tag(lyr, step_tag, slug)
                    basin_group.addLayer(lyr)
                    if step_tag == "watershed" and "Cuenca_Delimitada" in lname:
                        ws_layer_loaded = lyr

            if ws_layer_loaded is not None:
                zoom_target = ws_layer_loaded

        self._activate_study_visibility(active_slug=slug)
        if zoom_target is not None:
            self._zoom_to_layer(zoom_target)

    # -------------------------------------------------------------------
    # PUNTO DE DRENAJE EN EL MAPA
    # -------------------------------------------------------------------
    def activate_pour_point_tool(self):
        """Activa una herramienta de clic en el lienzo para elegir el punto de drenaje."""
        canvas = self.iface.mapCanvas()
        self._previous_map_tool = canvas.mapTool()

        self.map_tool = QgsMapToolEmitPoint(canvas)
        self.map_tool.canvasClicked.connect(self.on_pour_point_picked)
        canvas.setMapTool(self.map_tool)

        self.iface.messageBar().pushInfo(
            "HydroTorrens", "Haz clic en el mapa, sobre la Red de Drenaje, para seleccionar el punto de drenaje."
        )

    def _clear_snap_preview(self):
        """Elimina la previsualización temporal del tramo enganchado en el lienzo."""
        canvas = self.iface.mapCanvas() if self.iface else None
        for attr in ("_snap_rubber", "_snap_marker_point", "_snap_marker_up"):
            item = getattr(self, attr, None)
            if item is not None:
                try:
                    if canvas is not None:
                        canvas.scene().removeItem(item)
                except Exception as exc:
                    _LOGGER.debug("Retiro de marcador de lienzo omitido: %s", exc)
                setattr(self, attr, None)

    def _show_snap_preview(self, diag: dict, target_crs):
        """Resalta temporalmente el cauce enganchado, su dirección aguas arriba y el punto ajustado."""
        self._clear_snap_preview()
        if not diag or not self.iface:
            return
        canvas = self.iface.mapCanvas()
        canvas_crs = canvas.mapSettings().destinationCrs()
        tx_back = (
            QgsCoordinateTransform(target_crs, canvas_crs, QgsProject.instance())
            if (target_crs and canvas_crs and target_crs != canvas_crs)
            else None
        )

        def _to_canvas(x_v: float, y_v: float) -> QgsPointXY:
            pt = QgsPointXY(float(x_v), float(y_v))
            return tx_back.transform(pt) if tx_back is not None else pt

        pts_raw = diag.get("channel_points_up_to_down") or []
        if len(pts_raw) >= 2:
            rb = QgsRubberBand(canvas, Qgis.GeometryType.Line)
            rb.setColor(QColor("#0091d5"))
            rb.setWidth(3.5)
            rb.setToGeometry(QgsGeometry.fromPolylineXY([_to_canvas(x, y) for x, y in pts_raw]), None)
            self._snap_rubber = rb

            # Marcador circular verde en el extremo aguas arriba del tramo
            m_up = QgsVertexMarker(canvas)
            m_up.setCenter(_to_canvas(pts_raw[0][0], pts_raw[0][1]))
            m_up.setColor(QColor("#16a34a"))
            m_up.setIconSize(9)
            m_up.setIconType(QgsVertexMarker.IconType.ICON_CIRCLE)
            m_up.setPenWidth(2)
            self._snap_marker_up = m_up

        # Marcador en cruz rojo-naranja en el punto de drenaje ajustado (centro de píxel)
        m_pt = QgsVertexMarker(canvas)
        m_pt.setCenter(_to_canvas(diag["snapped_x"], diag["snapped_y"]))
        m_pt.setColor(QColor("#d55e00"))
        m_pt.setIconSize(13)
        m_pt.setIconType(QgsVertexMarker.IconType.ICON_CROSS)
        m_pt.setPenWidth(3)
        self._snap_marker_point = m_pt
        canvas.refresh()

    def on_pour_point_picked(self, point, _button):
        """
        Transforma la coordenada del CRS del lienzo al CRS del MDE del
        estudio activo y aplica el Escudo Hidrológico (snap guiado al cauce
        de red_drenaje.shp con orientación aguas arriba y candado Strahler).
        """
        canvas = self.iface.mapCanvas()
        canvas_crs = canvas.mapSettings().destinationCrs()
        target_crs = self.state.crs() if self.state else None
        if target_crs is None and self.dlg is not None:
            dem = self.dlg.cbo_dem.currentLayer()
            target_crs = dem.crs() if dem else None
        target_crs = target_crs or canvas_crs

        if canvas_crs != target_crs:
            transform = QgsCoordinateTransform(canvas_crs, target_crs, QgsProject.instance())
            point = transform.transform(point)

        final_x, final_y = float(point.x()), float(point.y())
        diag = None
        guided = bool(self.dlg and self.dlg.chk_guided_snap.isChecked())
        safety_px = float(self.dlg.spn_snap_safety_px.value()) if self.dlg else 1.5

        if guided and self.state is not None and self.state.network_ready():
            try:
                diag = PourPointSnapper.snap_to_channel(
                    final_x,
                    final_y,
                    network_shp_path=self.state.network_path("segments"),
                    filled_dem_path=self.state.network_path("filled_dem"),
                    strahler_order_path=self.state.network_path("order"),
                    flow_accum_path=self.state.network_path("flow_accum"),
                    upstream_safety_pixels=safety_px,
                )
                final_x = float(diag["snapped_x"])
                final_y = float(diag["snapped_y"])
                self._last_snapped_coords = (final_x, final_y)
                self._show_snap_preview(diag, target_crs)
                self.iface.messageBar().pushInfo("HydroTorrens", diag["diagnostic_summary"])
            except Exception as snap_err:
                self._last_snapped_coords = None
                QgsMessageLog.logMessage(
                    f"Snap guiado no disponible ({snap_err}); usando coordenada directa.",
                    "HydroTorrens",
                    Qgis.MessageLevel.Warning,
                )
        else:
            self._last_snapped_coords = None
            self._clear_snap_preview()

        if self.dlg:
            self.dlg.set_pour_point(final_x, final_y, diagnostic=diag)

        canvas.setMapTool(self._previous_map_tool)
        self.map_tool = None

    def activate_subbasin_point_tool(self):
        """Activa el clic en el mapa para marcar puntos de control / confluencias de subcuencas."""
        canvas = self.iface.mapCanvas()
        self._previous_map_tool = canvas.mapTool()
        self.map_tool = QgsMapToolEmitPoint(canvas)
        self.map_tool.canvasClicked.connect(self.on_subbasin_point_picked)
        canvas.setMapTool(self.map_tool)
        self.iface.messageBar().pushInfo(
            "HydroTorrens",
            "Haz clic en el mapa sobre una confluencia o punto de control para cerrar una subcuenca.",
        )

    def on_subbasin_point_picked(self, point, _button):
        """Captura un punto de control de subcuenca en el CRS del MDE y lo registra en Paso 6."""
        canvas = self.iface.mapCanvas()
        canvas_crs = canvas.mapSettings().destinationCrs()
        target_crs = self.state.crs() if self.state else None
        if target_crs is None and self.dlg is not None:
            dem = self.dlg.cbo_dem.currentLayer()
            target_crs = dem.crs() if dem else None
        target_crs = target_crs or canvas_crs
        if canvas_crs != target_crs:
            transform = QgsCoordinateTransform(canvas_crs, target_crs, QgsProject.instance())
            point = transform.transform(point)

        px, py = float(point.x()), float(point.y())
        if self.dlg:
            self.dlg.tab_rational.add_subbasin_control_point(px, py)
            self.dlg.raise_()
            self.dlg.activateWindow()
        self.iface.messageBar().pushInfo(
            "HydroTorrens", f"Punto de control de subcuenca registrado: ({px:.2f}, {py:.2f})."
        )
        canvas.setMapTool(self._previous_map_tool)
        self.map_tool = None

    def activate_discharge_point_tool(self):
        """Activa el clic en lienzo para ubicar el punto de descarga pluvial sobre el cauce D8."""
        canvas = self.iface.mapCanvas()
        self._previous_map_tool = canvas.mapTool()
        self.map_tool = QgsMapToolEmitPoint(canvas)
        self.map_tool.canvasClicked.connect(self.on_discharge_point_picked)
        canvas.setMapTool(self.map_tool)
        self.iface.messageBar().pushInfo(
            "HydroTorrens",
            "Haz clic en el mapa sobre el cauce natural donde descarga la red pluvial urbana.",
        )

    def on_discharge_point_picked(self, point, _button):
        """Transforma el punto de descarga al CRS del MDE y actualiza la Pestaña 4."""
        canvas = self.iface.mapCanvas()
        canvas_crs = canvas.mapSettings().destinationCrs()
        target_crs = self.state.crs() if self.state else None
        if target_crs is None and self.dlg is not None:
            dem = self.dlg.cbo_dem.currentLayer()
            target_crs = dem.crs() if dem else None
        target_crs = target_crs or canvas_crs

        if canvas_crs != target_crs:
            transform = QgsCoordinateTransform(canvas_crs, target_crs, QgsProject.instance())
            point = transform.transform(point)

        dx, dy = float(point.x()), float(point.y())
        if self.dlg:
            self.dlg.set_discharge_point(dx, dy)
            self.dlg.raise_()
            self.dlg.activateWindow()
        self.iface.messageBar().pushInfo(
            "HydroTorrens", f"Punto de descarga pluvial capturado: ({dx:.2f}, {dy:.2f})."
        )
        canvas.setMapTool(self._previous_map_tool)
        self.map_tool = None

    def activate_subbasin_point_tool(self):
        """Activa el clic en el mapa para marcar puntos de control / confluencias de subcuencas."""
        canvas = self.iface.mapCanvas()
        self._previous_map_tool = canvas.mapTool()
        self.map_tool = QgsMapToolEmitPoint(canvas)
        self.map_tool.canvasClicked.connect(self.on_subbasin_point_picked)
        canvas.setMapTool(self.map_tool)
        self.iface.messageBar().pushInfo(
            "HydroTorrens",
            "Haz clic en el mapa sobre una confluencia o punto de control para cerrar una subcuenca.",
        )

    def on_subbasin_point_picked(self, point, _button):
        """Captura un punto de control de subcuenca en el CRS del MDE y lo registra en Paso 6."""
        canvas = self.iface.mapCanvas()
        canvas_crs = canvas.mapSettings().destinationCrs()
        target_crs = self.state.crs() if self.state else None
        if target_crs is None and self.dlg is not None:
            dem = self.dlg.cbo_dem.currentLayer()
            target_crs = dem.crs() if dem else None
        target_crs = target_crs or canvas_crs
        if canvas_crs != target_crs:
            transform = QgsCoordinateTransform(canvas_crs, target_crs, QgsProject.instance())
            point = transform.transform(point)

        px, py = float(point.x()), float(point.y())
        if self.dlg:
            self.dlg.tab_rational.add_subbasin_control_point(px, py)
            self.dlg.raise_()
            self.dlg.activateWindow()
        self.iface.messageBar().pushInfo(
            "HydroTorrens", f"Punto de control de subcuenca registrado: ({px:.2f}, {py:.2f})."
        )
        canvas.setMapTool(self._previous_map_tool)
        self.map_tool = None

    # -------------------------------------------------------------------
    # PENDIENTES GDAL (%) SOBRE MDE ORIGINAL
    # -------------------------------------------------------------------
    @staticmethod
    def _compute_gdal_slope_percent(input_dem_path: str, output_slope_path: str, log_callback=None) -> str:
        """
        Genera el ráster de pendientes en porcentaje (%) usando gdal:slope
        (QGIS Processing GDAL) con respaldo directo en gdal.DEMProcessing.
        """
        from osgeo import gdal

        if log_callback:
            log_callback("Calculando ráster de pendientes (%) sobre MDE original con GDAL Slope...", 24)
        os.makedirs(os.path.dirname(output_slope_path), exist_ok=True)
        if os.path.exists(output_slope_path):
            try:
                os.remove(output_slope_path)
            except OSError:
                pass

        try:
            import processing
            processing.run(
                "gdal:slope",
                {
                    "INPUT": input_dem_path,
                    "BAND": 1,
                    "SCALE": 1.0,
                    "AS_PERCENT": True,
                    "COMPUTE_EDGES": True,
                    "ZEVENBERGEN": False,
                    "OPTIONS": "COMPRESS=LZW",
                    "EXTRA": "",
                    "OUTPUT": output_slope_path,
                },
            )
            if os.path.isfile(output_slope_path):
                return output_slope_path
        except Exception as proc_err:
            if log_callback:
                log_callback(f"Fallback gdal.DEMProcessing para pendientes (%): {proc_err}")

        opts = gdal.DEMProcessingOptions(
            slopeFormat="percent",
            computeEdges=True,
            creationOptions=["COMPRESS=LZW"],
        )
        ds = gdal.DEMProcessing(output_slope_path, input_dem_path, "slope", options=opts)
        if ds is None:
            raise RuntimeError(f"GDAL Slope no pudo generar las pendientes desde: {input_dem_path}")
        ds = None
        return output_slope_path

    # -------------------------------------------------------------------
    # FLUJO 1: RED HÍDRICA
    # -------------------------------------------------------------------
    def execute_network_processing(self):
        inputs = self.dlg.get_network_inputs()
        dem_layer = inputs['dem_layer']
        apply_fill_sinks = inputs.get('apply_fill_sinks', True)
        min_slope = inputs['min_slope']
        hillshade_strength = inputs.get('hillshade_strength', 0.7)
        flow_method = inputs.get('flow_method', 0)
        strahler_threshold = inputs.get('strahler_threshold', 3)
        smooth_channels = inputs.get('smooth_channels', True)
        smooth_iterations = int(inputs.get('smooth_iterations', 2))

        if not dem_layer or not isinstance(dem_layer, QgsRasterLayer):
            QMessageBox.warning(self.dlg, "HydroTorrens", "Por favor, selecciona una capa MDE válida.")
            return

        root_dir = self._resolve_output_dir(inputs.get('output_dir'), dem_layer)
        if root_dir is None:
            return

        state = StudyState.load(root_dir) or StudyState(root_dir)
        prev_src = state.data.get("dem_source")
        if state.network_ready() and prev_src and not same_path(prev_src, dem_layer.source()):
            QMessageBox.warning(
                self.dlg, "HydroTorrens",
                "Esta carpeta ya contiene un estudio de otro MDE:\n"
                f"{prev_src}\n\nElige otra «Carpeta de Salida» para un MDE distinto."
            )
            return

        previous_state = self.state
        self.state = state
        net_dir = os.path.join(state.root, "red")
        success = False
        staged_layer_ids = []

        def _stage_net_layer(lyr):
            project.addMapLayer(lyr, False)
            self._tag(lyr, "network")
            staged_layer_ids.append(lyr.id())

        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            self.dlg.log_message(f"=== INICIANDO RED HÍDRICA: {dem_layer.name()} ===", 0)
            if self._is_temp(state.root):
                self.dlg.log_message(
                    "⚠️ Modo temporal (Carpeta de Salida vacía): los archivos se guardan en una carpeta "
                    f"temporal del sistema y se perderán al cerrar QGIS.\n   {state.root}"
                )
            else:
                self.dlg.log_message(f"📁 Carpeta del estudio: {state.root}")

            saga = SAGAHydrologyWrapper()

            if not saga.is_available():
                self.dlg.log_message("❌ Error: No se encontró saga_cmd.exe.")
                return

            project = QgsProject.instance()
            os.makedirs(net_dir, exist_ok=True)

            # Capas de una corrida anterior (por etiqueta Y por ruta física) se
            # retiran antes de sobrescribir archivos en Windows.
            self._remove_tagged_layers("network")
            self._remove_layers_by_paths([
                os.path.join(net_dir, fname) for fname in (
                    "dem_filled.tif", "zonas_modificadas.tif", "pendientes_pct.tif",
                    "dem_relieve_realista.tif", "flow_accumulation.tif",
                    "flow_direction.tif", "strahler_order.tif",
                    "red_drenaje.shp", "cuencas_drenaje.shp",
                )
            ])

            # -----------------------------------------------------------
            # 1. Fill Sinks (opcional si el MDE ya está corregido)
            # -----------------------------------------------------------
            corrected_layer = None
            modified_layer = None
            diff_tif = None
            if apply_fill_sinks:
                filled_dem_path = saga.process_fill_sinks_wang_liu(
                    input_dem_path=dem_layer.source(),
                    min_slope=min_slope,
                    output_dir=net_dir,
                    log_callback=self.dlg.log_message
                )

                # 1b. MDE corregido + Zonas Modificadas
                corrected_layer = QgsRasterLayer(filled_dem_path, f"{dem_layer.name()}_Corregido")
                if corrected_layer.isValid():
                    HydrologySymbology.apply_terrain_style(corrected_layer, log_callback=self.dlg.log_message)
                    _stage_net_layer(corrected_layer)
                else:
                    self.dlg.log_message("⚠️ La capa MDE_Corregido no es válida; se omite.")
                    corrected_layer = None

                diff_dir = os.path.dirname(filled_dem_path)
                diff_tif = os.path.join(diff_dir, "zonas_modificadas.tif")
                try:
                    DemDiffAnalyzer.compute_fill_difference(
                        original_dem_path=dem_layer.source(),
                        filled_dem_path=filled_dem_path,
                        output_path=diff_tif,
                        log_callback=self.dlg.log_message
                    )
                    modified_layer = QgsRasterLayer(diff_tif, "Zonas_Modificadas")
                    if modified_layer.isValid():
                        HydrologySymbology.style_fill_difference(modified_layer, log_callback=self.dlg.log_message)
                        _stage_net_layer(modified_layer)
                    else:
                        self.dlg.log_message("⚠️ La capa Zonas_Modificadas no es válida; se omite.")
                        modified_layer = None
                except Exception as diff_err:
                    self.dlg.log_message(f"⚠️ No se pudo generar Zonas Modificadas: {diff_err}")
            else:
                filled_dem_path = dem_layer.source()
                self.dlg.log_message(
                    "⏭️ Fill Sinks desactivado: se usa el MDE de entrada directamente como MDE corregido "
                    "(se omiten MDE_Corregido y Zonas_Modificadas).",
                    20,
                )

            # -----------------------------------------------------------
            # 1c. Pendientes (%) sobre MDE original vía GDAL Slope
            # -----------------------------------------------------------
            slope_tif = os.path.join(net_dir, "pendientes_pct.tif")
            slope_layer = None
            try:
                self._compute_gdal_slope_percent(
                    input_dem_path=dem_layer.source(),
                    output_slope_path=slope_tif,
                    log_callback=self.dlg.log_message,
                )
                slope_layer = QgsRasterLayer(slope_tif, "Pendientes_pct")
                if slope_layer.isValid():
                    HydrologySymbology.style_slope_percent(slope_layer, log_callback=self.dlg.log_message)
                    _stage_net_layer(slope_layer)
                else:
                    self.dlg.log_message("⚠️ La capa Pendientes_pct no es válida; se omite.")
                    slope_layer = None
                    slope_tif = None
            except Exception as slp_err:
                self.dlg.log_message(f"⚠️ No se pudo generar Pendientes (%) con GDAL: {slp_err}")
                slope_layer = None
                slope_tif = None

            # -----------------------------------------------------------
            # 2. Relieve realista horneado
            # -----------------------------------------------------------
            self.dlg.log_message("🔍 Generando capa de relieve realista...", 30)
            baked_tif = os.path.join(net_dir, "dem_relieve_realista.tif")

            ReliefComposer.bake_single_layer(
                dem_path=filled_dem_path,
                output_path=baked_tif,
                hillshade_strength=hillshade_strength,
                log_callback=self.dlg.log_message
            )

            relief_layer = QgsRasterLayer(baked_tif, f"{dem_layer.name()}_Relieve3D")
            if not relief_layer.isValid():
                self.dlg.log_message("❌ Error: la capa de relieve horneada no es válida.")
                return

            _stage_net_layer(relief_layer)

            # -----------------------------------------------------------
            # 3. Acumulación de Flujo
            # -----------------------------------------------------------
            flow_accum_path = saga.process_flow_accumulation(
                filled_dem_path=filled_dem_path,
                method=flow_method,
                output_dir=net_dir,
                log_callback=self.dlg.log_message
            )
            flow_accum_layer = QgsRasterLayer(flow_accum_path, "Acumulacion_de_Flujo")
            if flow_accum_layer.isValid():
                HydrologySymbology.style_flow_accumulation(flow_accum_layer, log_callback=self.dlg.log_message)
                _stage_net_layer(flow_accum_layer)
            else:
                self.dlg.log_message("⚠️ La capa de Acumulación de Flujo no es válida; se omite.")
                flow_accum_layer = None

            # -----------------------------------------------------------
            # 4. Dirección + Strahler + Red de Drenaje + Cuencas
            # -----------------------------------------------------------
            network = saga.process_channel_network(
                filled_dem_path=filled_dem_path,
                strahler_threshold=strahler_threshold,
                output_dir=net_dir,
                log_callback=self.dlg.log_message
            )

            direction_layer = QgsRasterLayer(network['direction'], "Direccion_de_Flujo")
            if direction_layer.isValid():
                HydrologySymbology.style_flow_direction(direction_layer, log_callback=self.dlg.log_message)
                _stage_net_layer(direction_layer)
            else:
                self.dlg.log_message("⚠️ La capa de Dirección de Flujo no es válida; se omite.")
                direction_layer = None

            order_layer = QgsRasterLayer(network['order'], "Orden_de_Strahler")
            if order_layer.isValid():
                HydrologySymbology.style_strahler_order(order_layer, log_callback=self.dlg.log_message)
                _stage_net_layer(order_layer)
            else:
                self.dlg.log_message("⚠️ La capa de Orden de Strahler no es válida; se omite.")
                order_layer = None

            if smooth_channels:
                try:
                    smooth_channel_network_shapefile(
                        network['segments'],
                        iterations=smooth_iterations,
                        dem_path=filled_dem_path,
                        log_callback=self.dlg.log_message,
                    )
                except Exception as sm_err:
                    self.dlg.log_message(f"⚠️ No se pudo suavizar la Red de Drenaje (se conserva D8): {sm_err}")

            drainage_layer = QgsVectorLayer(network['segments'], "Red_de_Drenaje", "ogr")
            if drainage_layer.isValid():
                HydrologySymbology.style_drainage_network_vector(drainage_layer, log_callback=self.dlg.log_message)
                HydrologySymbology.style_drainage_network_labels(drainage_layer, log_callback=self.dlg.log_message)
                _stage_net_layer(drainage_layer)
            else:
                self.dlg.log_message("⚠️ La capa de Red de Drenaje no es válida; se omite.")
                drainage_layer = None

            basins_layer = None
            if network.get('basins'):
                basins_layer = QgsVectorLayer(network['basins'], "Cuencas_de_Drenaje", "ogr")
                if basins_layer.isValid():
                    HydrologySymbology.style_drainage_basins_vector(basins_layer, log_callback=self.dlg.log_message)
                    _stage_net_layer(basins_layer)
                else:
                    basins_layer = None

            # -----------------------------------------------------------
            # 5. Persistir el estudio (manifiesto en disco)
            # -----------------------------------------------------------
            params = {
                'apply_fill_sinks': apply_fill_sinks,
                'min_slope': min_slope,
                'hillshade_strength': hillshade_strength,
                'flow_method': flow_method,
                'strahler_threshold': strahler_threshold,
                'smooth_channels': smooth_channels,
                'smooth_iterations': smooth_iterations,
            }
            had_basins = bool(state.basins())
            state.set_dem(dem_layer, params)
            state.data['group_name'] = f"🌊 {dem_layer.name()} (Hidrología)"
            state.set_network({
                'filled_dem': filled_dem_path,
                'relief': baked_tif,
                'flow_accum': flow_accum_path,
                'direction': network['direction'],
                'order': network['order'],
                'segments': network['segments'],
                'basins': network.get('basins'),
                'modified': diff_tif if (diff_tif and os.path.exists(diff_tif)) else None,
                'slope_pct': slope_tif if (slope_tif and os.path.exists(slope_tif)) else None,
            })
            self._save_state()

            # -----------------------------------------------------------
            # 6. Organizar todo en un grupo de la leyenda
            # -----------------------------------------------------------
            group = self._study_group()

            for layer in (drainage_layer, basins_layer, order_layer, direction_layer,
                          flow_accum_layer, slope_layer, relief_layer):
                if layer is not None:
                    group.addLayer(layer)

            if corrected_layer is not None or modified_layer is not None:
                correction_group = group.findGroup("🔧 MDE Corregido") or group.addGroup("🔧 MDE Corregido")
                for layer in (modified_layer, corrected_layer):
                    if layer is not None:
                        correction_group.addLayer(layer)
                correction_group.setExpanded(False)

            group.setExpanded(True)
            staged_layer_ids.clear()
            self._activate_study_visibility(active_slug=state.active_slug())
            self._zoom_to_layer(relief_layer or drainage_layer)
            self._sync_study_widgets()
            success = True

            self.dlg.log_message(f"✅ ¡Grupo '{group.name()}' cargado con la Red Hídrica completa!", 100)
            if had_basins:
                self.dlg.log_message(
                    "ℹ️ Este estudio ya tenía cuencas. Si cambiaste parámetros de la red, vuelve a "
                    "calcular la Morfometría de cada cuenca para que use la red nueva."
                )
            self.dlg.log_message(
                "➡️ Ve a la pestaña \"2. Delimitación de Cuenca\" para elegir el punto de drenaje sobre los cauces."
            )
            self.iface.messageBar().pushSuccess(
                "HydroTorrens", f"Grupo '{group.name()}' generado exitosamente."
            )

        except Exception as err:
            error_msg = f"❌ Excepción durante la Red Hídrica: {str(err)}"
            self.dlg.log_message(error_msg)
            QgsMessageLog.logMessage(error_msg, "HydroTorrens", Qgis.MessageLevel.Critical)
            QMessageBox.warning(self.dlg, "HydroTorrens — Error en Red Hídrica", str(err))

        finally:
            if staged_layer_ids:
                import gc
                try:
                    QgsProject.instance().removeMapLayers(staged_layer_ids)
                except Exception as exc:
                    _LOGGER.debug("Reversión de capas temporales omitida: %s", exc)
                QCoreApplication.processEvents()
                gc.collect()
            if not success and not state.network_ready():
                self.state = previous_state
            self._set_busy(False)
            self.dlg.set_processing_state(False)
            self._refresh_ready_flags()

    # -------------------------------------------------------------------
    # FLUJO 2: DELIMITACIÓN DE CUENCA
    # -------------------------------------------------------------------
    def execute_watershed_processing(self):
        st = self.state
        if st is None or not st.network_ready():
            QMessageBox.warning(
                self.dlg, "HydroTorrens",
                "Primero debes ejecutar la pestaña \"1. Red Hídrica\" (o elegir en «Carpeta de Salida» "
                "una carpeta con un estudio previo) para poder delimitar la cuenca."
            )
            return

        inputs = self.dlg.get_watershed_inputs()
        upslope_method = inputs.get('upslope_method', 0)
        pour_x = inputs.get('pour_x')
        pour_y = inputs.get('pour_y')
        guided_snap = bool(inputs.get('guided_snap', True))
        safety_px = float(inputs.get('upstream_safety_pixels', 1.5))

        if pour_x is None or pour_y is None:
            QMessageBox.warning(
                self.dlg, "HydroTorrens",
                "Selecciona un punto de drenaje (en el mapa o manualmente) antes de delimitar la cuenca."
            )
            return

        # Red de seguridad para coordenadas ingresadas manualmente cuando el snap guiado está activo
        already_snapped = (
            self._last_snapped_coords is not None
            and abs(pour_x - self._last_snapped_coords[0]) < 1e-3
            and abs(pour_y - self._last_snapped_coords[1]) < 1e-3
        )
        if guided_snap and not already_snapped:
            try:
                diag_man = PourPointSnapper.snap_to_channel(
                    pour_x,
                    pour_y,
                    network_shp_path=st.network_path("segments"),
                    filled_dem_path=st.network_path("filled_dem"),
                    strahler_order_path=st.network_path("order"),
                    flow_accum_path=st.network_path("flow_accum"),
                    upstream_safety_pixels=safety_px,
                )
                pour_x = float(diag_man["snapped_x"])
                pour_y = float(diag_man["snapped_y"])
                self._last_snapped_coords = (pour_x, pour_y)
                self.dlg.set_pour_point(pour_x, pour_y, diagnostic=diag_man)
            except Exception as exc:
                _LOGGER.debug("Enganche automático manual omitido: %s", exc)

        slug = self._ensure_active_basin()
        if slug is None:
            return
        basin = st.basin(slug)

        if st.basin_ready(slug):
            answer = QMessageBox.question(
                self.dlg, "HydroTorrens",
                f"La cuenca «{basin['name']}» ya está delimitada.\n"
                "¿Reemplazarla con este nuevo punto de drenaje? Se borrarán sus resultados de "
                "morfometría y cobertura.\n\n"
                "(Para conservarla y delimitar otra, cancela y usa «＋ Nueva cuenca».)",
                _YES | _NO, _NO
            )
            if answer != _YES:
                return

        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            self.dlg.log_message(
                f"=== DELIMITANDO CUENCA «{basin['name']}»: punto ({pour_x:.4f}, {pour_y:.4f}) ===", 0
            )

            saga = SAGAHydrologyWrapper()
            if not saga.is_available():
                self.dlg.log_message("❌ Error: No se encontró saga_cmd.exe.")
                return

            # Capas anteriores de esta cuenca (quedarían obsoletas o bloqueadas)
            for step in (
                "watershed", "morphometrics", "land_cover", "land_cover_roughness",
                "hydrology_stations", "hydrology_stations_final",
                "hydrology_isohyets", "rational", "semidist",
            ):
                self._remove_tagged_layers(step, slug)

            basin_dir = st.basin_dir(slug, create=True)
            self._remove_layers_by_paths([
                os.path.join(basin_dir, fname) for fname in (
                    "upslope_area.tif", "cuenca_delimitada.shp",
                    "punto_drenaje.shp", "pendientes_cuenca_pct.tif",
                )
            ])

            area_tif = saga.process_upslope_area(
                filled_dem_path=st.network_path("filled_dem"),
                pour_x=pour_x,
                pour_y=pour_y,
                method=upslope_method,
                output_dir=basin_dir,
                log_callback=self.dlg.log_message
            )

            watershed_shp = os.path.join(basin_dir, "cuenca_delimitada.shp")
            pour_point_shp = os.path.join(basin_dir, "punto_drenaje.shp")

            WatershedDelineator.polygonize_and_dissolve(
                area_raster_path=area_tif,
                output_shp_path=watershed_shp,
                pour_x=pour_x,
                pour_y=pour_y,
                min_contribution_pct=(50.0 if upslope_method != 0 else None),
                log_callback=self.dlg.log_message
            )
            self._clear_snap_preview()
            WatershedDelineator.create_pour_point_layer(
                pour_x=pour_x,
                pour_y=pour_y,
                srs_wkt=st.data.get("crs_wkt"),
                output_shp_path=pour_point_shp,
                log_callback=self.dlg.log_message
            )

            project = QgsProject.instance()

            watershed_layer = QgsVectorLayer(watershed_shp, f"Cuenca_Delimitada_{slug}", "ogr")
            if watershed_layer.isValid():
                HydrologySymbology.style_watershed_polygon(watershed_layer, log_callback=self.dlg.log_message)
                project.addMapLayer(watershed_layer, False)
                self._tag(watershed_layer, "watershed", slug)
            else:
                self.dlg.log_message("⚠️ La capa de Cuenca Delimitada no es válida; se omite.")
                watershed_layer = None

            pour_point_layer = QgsVectorLayer(pour_point_shp, f"Punto_de_Drenaje_{slug}", "ogr")
            if pour_point_layer.isValid():
                HydrologySymbology.style_pour_point(pour_point_layer, log_callback=self.dlg.log_message)
                project.addMapLayer(pour_point_layer, False)
                self._tag(pour_point_layer, "watershed", slug)
            else:
                self.dlg.log_message("⚠️ La capa de Punto de Drenaje no es válida; se omite.")
                pour_point_layer = None

            # Recortar también las Pendientes (%) al polígono de la cuenca delimitada
            slope_clipped_tif = None
            slope_clipped_layer = None
            net_slope = st.network_path("slope_pct")
            if not net_slope and st.data.get("dem_source") and os.path.isfile(st.data["dem_source"]):
                try:
                    fallback_slope = os.path.join(st.root, "red", "pendientes_pct.tif")
                    self._compute_gdal_slope_percent(
                        st.data["dem_source"], fallback_slope, log_callback=self.dlg.log_message
                    )
                    st.data.setdefault("network", {})["slope_pct"] = st.rel(fallback_slope)
                    net_slope = fallback_slope
                except Exception:
                    net_slope = None

            if net_slope:
                try:
                    slope_clipped_tif = os.path.join(basin_dir, "pendientes_cuenca_pct.tif")
                    BasinClipper.clip_raster_to_basin(
                        raster_path=net_slope,
                        basin_shp_path=watershed_shp,
                        output_path=slope_clipped_tif,
                        log_callback=self.dlg.log_message,
                    )
                    slope_clipped_layer = QgsRasterLayer(
                        slope_clipped_tif, f"Pendientes_Cuenca_pct_{slug}"
                    )
                    if slope_clipped_layer.isValid():
                        HydrologySymbology.style_slope_percent(
                            slope_clipped_layer, log_callback=self.dlg.log_message
                        )
                        project.addMapLayer(slope_clipped_layer, False)
                        self._tag(slope_clipped_layer, "watershed", slug)
                    else:
                        slope_clipped_layer = None
                except Exception as slp_clip_err:
                    self.dlg.log_message(f"⚠️ No se pudo recortar Pendientes (%) a la cuenca: {slp_clip_err}")
                    slope_clipped_tif = None
                    slope_clipped_layer = None

            # Estado persistente de la cuenca; sus resultados anteriores (Pasos 3–7) se reinician limpiamente
            st.reset_basin_downstream(slug)
            st.update_basin(
                slug,
                pour_x=pour_x, pour_y=pour_y, upslope_method=upslope_method,
                watershed_shp=st.rel(watershed_shp), pour_shp=st.rel(pour_point_shp),
                slope_clipped_tif=st.rel(slope_clipped_tif) if slope_clipped_tif else None,
            )
            self._save_state()
            self._clear_morphometrics_ui()
            self._clear_land_cover_ui()
            self._clear_hydrology_ui()
            self.dlg.tab_rational.clear_results()
            self.dlg.tab_rational.set_semidist_topology(None)
            self.dlg.tab_calibration.set_step6_context(None)
            self.dlg.tab_calibration.display_results(None)

            basin_group = self._basin_group(slug)
            for layer in (pour_point_layer, watershed_layer, slope_clipped_layer):
                if layer is not None:
                    basin_group.addLayer(layer)
            basin_group.setExpanded(True)
            self._study_group().setExpanded(True)
            self._activate_study_visibility(active_slug=slug)
            self._zoom_to_layer(watershed_layer or pour_point_layer)

            self.dlg.log_message(f"✅ ¡Cuenca «{basin['name']}» delimitada y agregada al proyecto!", 100)
            self.iface.messageBar().pushSuccess("HydroTorrens", "Cuenca delimitada exitosamente.")

        except Exception as err:
            error_msg = f"❌ Excepción durante la Delimitación de Cuenca: {str(err)}"
            self.dlg.log_message(error_msg)
            QgsMessageLog.logMessage(error_msg, "HydroTorrens", Qgis.MessageLevel.Critical)

        finally:
            self._set_busy(False)
            self.dlg.set_processing_state(False)
            self._refresh_ready_flags()

    # -------------------------------------------------------------------
    # FLUJO 3: PARÁMETROS MORFOMÉTRICOS
    # -------------------------------------------------------------------
    def execute_morphometrics_processing(self):
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug and st.network_ready() and st.basin_ready(slug)):
            QMessageBox.warning(
                self.dlg, "HydroTorrens",
                "Primero debes completar la pestaña \"2. Delimitación de Cuenca\" "
                "para la cuenca activa y así poder calcular los parámetros morfométricos."
            )
            return

        basin = st.basin(slug)
        pour_x, pour_y = basin.get("pour_x"), basin.get("pour_y")
        if pour_x is None or pour_y is None:
            QMessageBox.warning(
                self.dlg, "HydroTorrens",
                "La cuenca activa no tiene un punto de drenaje registrado. "
                "Vuelve a delimitarla en la pestaña 2."
            )
            return

        watershed_shp = st.basin_path(slug, "watershed_shp")
        filled_dem = st.network_path("filled_dem")
        network_shp = st.network_path("segments")

        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            self.dlg.log_message(f"=== CALCULANDO PARÁMETROS MORFOMÉTRICOS: «{basin['name']}» ===", 0)

            self._remove_tagged_layers("morphometrics", slug)

            clip_dir = st.basin_dir(slug, create=True)
            clipped_dem = os.path.join(clip_dir, "dem_cuenca.tif")
            clipped_network = os.path.join(clip_dir, "red_drenaje_cuenca.shp")
            clipped_slope = st.basin_path(slug, "slope_clipped_tif")
            clipped_flow_accum = None

            # 1. Recortar MDE, Red de Drenaje, Pendientes (%) y Acumulación de Flujo a la Cuenca
            BasinClipper.clip_raster_to_basin(
                raster_path=filled_dem,
                basin_shp_path=watershed_shp,
                output_path=clipped_dem,
                log_callback=self.dlg.log_message
            )
            BasinClipper.clip_drainage_network(
                network_shp_path=network_shp,
                basin_shp_path=watershed_shp,
                output_shp_path=clipped_network,
                log_callback=self.dlg.log_message
            )
            if not clipped_slope and st.network_path("slope_pct"):
                try:
                    clipped_slope = os.path.join(clip_dir, "pendientes_cuenca_pct.tif")
                    BasinClipper.clip_raster_to_basin(
                        raster_path=st.network_path("slope_pct"),
                        basin_shp_path=watershed_shp,
                        output_path=clipped_slope,
                        log_callback=self.dlg.log_message,
                    )
                    st.update_basin(slug, slope_clipped_tif=st.rel(clipped_slope))
                except Exception:
                    clipped_slope = None

            flow_accum_net = st.network_path("flow_accum")
            if flow_accum_net:
                try:
                    clipped_flow_accum = os.path.join(clip_dir, "acumulacion_cuenca.tif")
                    BasinClipper.clip_raster_to_basin(
                        raster_path=flow_accum_net,
                        basin_shp_path=watershed_shp,
                        output_path=clipped_flow_accum,
                        log_callback=self.dlg.log_message,
                    )
                except Exception as acc_err:
                    self.dlg.log_message(f"Advertencia recortando Acumulación de Flujo para Área Umbral: {acc_err}")
                    clipped_flow_accum = None

            morpho_inputs = self.dlg.get_morphometrics_inputs() if hasattr(self.dlg, "get_morphometrics_inputs") else {}
            cn_val = morpho_inputs.get("curve_number")
            urban_cfg = morpho_inputs.get("urban_config")

            if urban_cfg and isinstance(urban_cfg, dict):
                line_lyr = urban_cfg.pop("line_layer", None)
                if urban_cfg.get("line_source") == "qgis_line":
                    if line_lyr is None or not isinstance(line_lyr, QgsVectorLayer) or not line_lyr.isValid():
                        raise ValueError(
                            "Seleccionaste «Capa de línea QGIS (trazada)» en Nivel 1, pero no hay "
                            "ninguna capa vectorial de línea válida seleccionada."
                        )
                    target_crs = st.crs()
                    tx_line = (
                        QgsCoordinateTransform(line_lyr.crs(), target_crs, QgsProject.instance())
                        if (target_crs and line_lyr.crs().isValid() and line_lyr.crs() != target_crs)
                        else None
                    )
                    polylines: list[list[tuple[float, float]]] = []
                    feats = (
                        list(line_lyr.selectedFeatures())
                        if line_lyr.selectedFeatureCount() > 0
                        else list(line_lyr.getFeatures())
                    )
                    for feat in feats:
                        geom = feat.geometry()
                        if not geom or geom.isEmpty():
                            continue
                        g_copy = QgsGeometry(geom)
                        if tx_line is not None:
                            g_copy.transform(tx_line)
                        if g_copy.isMultipart():
                            for part in g_copy.asMultiPolyline():
                                if len(part) >= 2:
                                    polylines.append([(float(p.x()), float(p.y())) for p in part])
                        else:
                            part = g_copy.asPolyline()
                            if len(part) >= 2:
                                polylines.append([(float(p.x()), float(p.y())) for p in part])
                    if not polylines:
                        raise ValueError(
                            f"La capa de línea «{line_lyr.name()}» no contiene geometrías lineales válidas."
                        )
                    urban_cfg["line_polylines"] = polylines
                    self.dlg.log_message(
                        f"Red pluvial trazada desde capa «{line_lyr.name()}»: "
                        f"{len(polylines)} tramo(s), profundidad media de batea = "
                        f"{float(urban_cfg.get('invert_depth_m') or 1.50):.2f} m."
                    )

            # 2. Calcular los 7 grupos de parámetros morfométricos (55 parámetros + Área Umbral + Hidráulica Urbana opcional)
            engine = MorphometricsEngine(
                basin_shp_path=watershed_shp,
                network_shp_path=clipped_network,
                dem_path=clipped_dem,
                pour_x=pour_x,
                pour_y=pour_y,
                slope_raster_path=clipped_slope,
                flow_accum_raster_path=clipped_flow_accum,
                curve_number=cn_val,
                urban_config=urban_cfg,
                log_callback=self.dlg.log_message
            )
            results = engine.compute_all()
            results["basin_name"] = basin.get("name", slug)
            results["dem_name"] = st.data.get("dem_name", "")

            # 3. Mostrar en la tabla + gráficos de la pestaña 3, y guardar en disco
            self.dlg.display_morphometrics(results)
            try:
                st.save_results(slug, "morphometrics", results)
            except (OSError, TypeError, ValueError) as save_err:
                self.dlg.log_message(f"⚠️ No se pudieron guardar los resultados para reabrirlos: {save_err}")
            st.update_basin(slug, morphometrics_done=True)
            self._mark_step_and_notify(slug, 4, "Paso 4 (Morfometría / Tc)")
            self.dlg.tab_rational.mark_upstream_dirty(morpho=True)

            # 4. Cauce Principal + capas recortadas a la cuenca
            main_channel_shp = os.path.join(clip_dir, "cauce_principal.shp")
            engine.export_main_channel_shapefile(main_channel_shp, log_callback=self.dlg.log_message)

            project = QgsProject.instance()

            def add_raster(path, name, style_fn=None):
                layer = QgsRasterLayer(path, f"{name}_{slug}")
                if not layer.isValid():
                    self.dlg.log_message(f"⚠️ La capa {name} no es válida; se omite.")
                    return None
                if style_fn is not None:
                    style_fn(layer, log_callback=self.dlg.log_message)
                project.addMapLayer(layer, False)
                self._tag(layer, "morphometrics", slug)
                return layer

            def add_vector(path, name, *style_fns):
                layer = QgsVectorLayer(path, f"{name}_{slug}", "ogr")
                if not layer.isValid():
                    self.dlg.log_message(f"⚠️ La capa {name} no es válida; se omite.")
                    return None
                for fn in style_fns:
                    fn(layer, log_callback=self.dlg.log_message)
                project.addMapLayer(layer, False)
                self._tag(layer, "morphometrics", slug)
                return layer

            dem_cuenca_layer = add_raster(clipped_dem, "MDE_Cuenca", HydrologySymbology.apply_terrain_style)

            def clip_raster(src_key, out_name):
                src = st.network_path(src_key)
                if not src:
                    return None
                out = os.path.join(clip_dir, out_name)
                BasinClipper.clip_raster_to_basin(
                    raster_path=src, basin_shp_path=watershed_shp,
                    output_path=out, log_callback=self.dlg.log_message
                )
                return out

            relief_clip = clip_raster("relief", "relieve_cuenca.tif")
            relief_cuenca_layer = add_raster(relief_clip, "Relieve_Cuenca") if relief_clip else None

            network_cuenca_layer = add_vector(
                clipped_network, "Red_de_Drenaje_Cuenca",
                HydrologySymbology.style_drainage_network_vector,
                HydrologySymbology.style_drainage_network_labels
            )
            main_channel_layer = add_vector(
                main_channel_shp, "Cauce_Principal", HydrologySymbology.style_main_channel
            )

            accum_clip = clip_raster("flow_accum", "acumulacion_cuenca.tif")
            flow_accum_cuenca_layer = (
                add_raster(accum_clip, "Acumulacion_de_Flujo_Cuenca", HydrologySymbology.style_flow_accumulation)
                if accum_clip else None
            )
            direction_clip = clip_raster("direction", "direccion_cuenca.tif")
            direction_cuenca_layer = (
                add_raster(direction_clip, "Direccion_de_Flujo_Cuenca", HydrologySymbology.style_flow_direction)
                if direction_clip else None
            )
            order_clip = clip_raster("order", "orden_strahler_cuenca.tif")
            order_cuenca_layer = (
                add_raster(order_clip, "Orden_de_Strahler_Cuenca", HydrologySymbology.style_strahler_order)
                if order_clip else None
            )

            basins_cuenca_layer = None
            basins_src = st.network_path("basins")
            if basins_src:
                basins_clip_path = os.path.join(clip_dir, "cuencas_preliminares_cuenca.shp")
                try:
                    BasinClipper.clip_polygon_layer(
                        input_shp_path=basins_src,
                        basin_shp_path=watershed_shp,
                        output_shp_path=basins_clip_path,
                        log_callback=self.dlg.log_message
                    )
                    basins_cuenca_layer = add_vector(
                        basins_clip_path, "Cuencas_Preliminares_Cuenca",
                        HydrologySymbology.style_drainage_basins_vector
                    )
                except Exception as basins_err:
                    self.dlg.log_message(f"⚠️ No se pudo recortar Cuencas Preliminares: {basins_err}")

            basin_group = self._basin_group(slug)
            for layer in (main_channel_layer, network_cuenca_layer, basins_cuenca_layer,
                          order_cuenca_layer, direction_cuenca_layer, flow_accum_cuenca_layer,
                          relief_cuenca_layer, dem_cuenca_layer):
                if layer is not None:
                    basin_group.addLayer(layer)
            basin_group.setExpanded(True)
            self._activate_study_visibility(active_slug=slug)
            if self.iface and self.iface.mapCanvas():
                self.iface.mapCanvas().refreshAllLayers()

            self.dlg.log_message("✅ ¡Parámetros morfométricos calculados y capas de la cuenca cargadas!", 100)
            self.dlg.log_message(
                "➡️ Usa \"💾 Exportar CSV\" en la pestaña 3 para guardar el reporte completo."
            )
            self.iface.messageBar().pushSuccess(
                "HydroTorrens", "Parámetros morfométricos calculados exitosamente."
            )

        except Exception as err:
            error_msg = f"❌ Excepción durante el cálculo de Parámetros Morfométricos: {str(err)}"
            self.dlg.log_message(error_msg)
            QgsMessageLog.logMessage(error_msg, "HydroTorrens", Qgis.MessageLevel.Critical)

        finally:
            self._set_busy(False)
            self.dlg.set_processing_state(False)
            self._refresh_ready_flags()

    # -------------------------------------------------------------------
    # FLUJO 4: COBERTURA DE LA TIERRA (IDEAM WFS / HÍBRIDO 10 m + OSM)
    # -------------------------------------------------------------------
    def execute_land_cover_processing(self):
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug and st.basin_ready(slug)):
            QMessageBox.warning(
                self.dlg, "HydroTorrens",
                "Primero debes completar la pestaña \"2. Delimitación de Cuenca\" "
                "para poder obtener la Cobertura de la Tierra."
            )
            return

        basin = st.basin(slug)
        watershed_shp = st.basin_path(slug, "watershed_shp")
        inputs = self.dlg.get_land_cover_inputs()
        source_mode = inputs.get('source_mode', 'ideam_wfs')
        dissolve_field = inputs.get('dissolve_field', 'Codigo_y_nombre_nivel_3')
        hybrid_level = int(inputs.get('hybrid_clc_level', 3))
        include_osm = bool(inputs.get('include_osm', True))
        smooth_polygons = bool(inputs.get('smooth_polygons', True))
        custom_layer = inputs.get('custom_layer')
        custom_code_field = inputs.get('custom_code_field')
        compute_cn = bool(inputs.get('compute_cn', False))
        compute_runoff_c = bool(inputs.get('compute_runoff_c', True))
        compute_roughness = bool(inputs.get('compute_roughness', True))
        hsg = str(inputs.get('hsg', 'B'))

        custom_src_path = None
        if source_mode == "custom_vector":
            if custom_layer is None or not isinstance(custom_layer, QgsVectorLayer):
                QMessageBox.warning(
                    self.dlg, "HydroTorrens",
                    "Selecciona una capa vectorial de polígonos válida en «Capa Propia»."
                )
                return
            if custom_layer.isEditable():
                QMessageBox.warning(
                    self.dlg, "HydroTorrens",
                    f"La capa «{custom_layer.name()}» está en modo edición.\n"
                    "Guarda tus cambios y sal del modo edición antes de recalcular."
                )
                return
            custom_src_path = custom_layer.source().split("|")[0]
            if not os.path.isfile(custom_src_path):
                QMessageBox.warning(
                    self.dlg, "HydroTorrens",
                    f"La capa «{custom_layer.name()}» debe estar guardada en disco (.shp / .gpkg) "
                    "para poder analizarla."
                )
                return

        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            if source_mode == "hybrid_10m":
                mode_desc = f"Híbrido 10 m + OSM (Nivel {hybrid_level})"
            elif source_mode == "custom_vector":
                mode_desc = f"Capa propia «{custom_layer.name()}» (Nivel {hybrid_level})"
            else:
                mode_desc = f"IDEAM WFS ({dissolve_field})"
            self.dlg.log_message(
                f"=== OBTENIENDO COBERTURA DE LA TIERRA «{basin['name']}» [{mode_desc}] ===", 0
            )

            work_dir = st.basin_dir(slug, create=True)
            land_cover_shp = os.path.join(
                work_dir,
                "cobertura_propia_clc.shp" if source_mode == "custom_vector" else "cobertura_cuenca.shp",
            )
            # Evitar sobrescribir en vivo la misma capa que el usuario seleccionó como entrada
            if custom_src_path and same_path(custom_src_path, land_cover_shp):
                land_cover_shp = os.path.join(work_dir, "cobertura_editada_clc.shp")

            if source_mode != "custom_vector" or not same_path(custom_src_path, os.path.join(work_dir, "cobertura_cuenca.shp")):
                self._remove_tagged_layers("land_cover", slug)
            self._remove_tagged_layers("land_cover_roughness", slug)

            osm_status = "disabled"
            if source_mode == "hybrid_10m":
                dem_ref = st.basin_path(slug, "dem_clipped_tif") or st.network_path("filled_dem")
                hyb = HybridLandCoverFetcher.fetch_hybrid_clc(
                    basin_shp_path=watershed_shp,
                    output_shp_path=land_cover_shp,
                    clc_level=hybrid_level,
                    include_osm=include_osm,
                    smooth_polygons=smooth_polygons,
                    compute_cn=compute_cn,
                    hsg=hsg,
                    dem_path=dem_ref,
                    log_callback=self.dlg.log_message,
                )
                stats = hyb["stats"]
                cn_summary = hyb["cn_summary"]
                source_label = hyb["source_label"]
                clc_level_label = f"Nivel {hybrid_level}"
                osm_counts = hyb["osm_counts"]
                osm_status = hyb.get("osm_status", "ok")
                layer_title = f"Cobertura_Hibrida_CLC_{slug}"
            elif source_mode == "custom_vector":
                res_c = HybridLandCoverFetcher.analyze_custom_clc_layer(
                    custom_vector_path=custom_src_path,
                    basin_shp_path=watershed_shp,
                    output_shp_path=land_cover_shp,
                    code_field=custom_code_field,
                    clc_level=hybrid_level,
                    compute_cn=compute_cn,
                    hsg=hsg,
                    layer_display_name=custom_layer.name(),
                    log_callback=self.dlg.log_message,
                )
                stats = res_c["stats"]
                cn_summary = res_c["cn_summary"]
                source_label = res_c["source_label"]
                clc_level_label = f"Nivel {hybrid_level}"
                osm_counts = None
                osm_status = "disabled"
                layer_title = f"Cobertura_Propia_CLC_{slug}"
            else:
                LandCoverFetcher.fetch_clip_and_dissolve(
                    basin_shp_path=watershed_shp,
                    dissolve_field=dissolve_field,
                    output_shp_path=land_cover_shp,
                    log_callback=self.dlg.log_message
                )
                source_label = "IDEAM WFS (CORINE Land Cover 1:100 000)"
                clc_level_label = dissolve_field.replace("Codigo_y_nombre_", "").replace("_", " ").title()
                osm_counts = None
                layer_title = f"Cobertura_de_la_Tierra_{slug}"

            land_cover_layer = QgsVectorLayer(land_cover_shp, layer_title, "ogr")
            if not land_cover_layer.isValid():
                self.dlg.log_message("⚠️ La capa Cobertura_de_la_Tierra no es válida; se omite.")
                return

            HydrologySymbology.style_land_cover(land_cover_layer, log_callback=self.dlg.log_message)

            if source_mode == "ideam_wfs":
                stats = []
                total_area_km2 = 0.0
                for feat in land_cover_layer.getFeatures():
                    area_km2 = feat['AREA_KM2'] or 0.0
                    stats.append({
                        'code': feat['COD_CLC'],
                        'name': feat['NOMBRE'] or feat['CATEGORIA'],
                        'area_km2': area_km2,
                        'source': 'IDEAM_WFS_100K',
                    })
                    total_area_km2 += area_km2

                for item in stats:
                    item['percent'] = (item['area_km2'] / total_area_km2 * 100.0) if total_area_km2 else 0.0
                stats.sort(key=lambda s: s['area_km2'], reverse=True)
                cn_summary = compute_weighted_cn(stats, hsg=hsg) if compute_cn else {"enabled": False}

            # Coeficiente de escorrentía C (Suárez, 2001) cruzando CLC × Pendiente (%)
            runoff_c_summary = {"enabled": False}
            runoff_c_layer = None
            runoff_c_shp = os.path.join(work_dir, "coeficiente_escorrentia_c.shp")
            if compute_runoff_c:
                try:
                    slope_ref = st.basin_path(slug, "slope_clipped_tif") or st.network_path("slope_pct")
                    morph_prev = st.load_results(slug, "morphometrics") or {}
                    mean_slp = (morph_prev.get("relief") or {}).get("mean_slope_percent")
                    runoff_c_summary = RunoffCoefficientEngine.compute_runoff_coefficients(
                        land_cover_shp_path=land_cover_shp,
                        output_shp_path=runoff_c_shp,
                        slope_raster_path=slope_ref,
                        basin_shp_path=watershed_shp,
                        fallback_mean_slope_pct=mean_slp,
                        log_callback=self.dlg.log_message,
                    )
                    runoff_c_layer = QgsVectorLayer(runoff_c_shp, f"Coeficiente_Escorrentia_C_{slug}", "ogr")
                    if runoff_c_layer.isValid():
                        HydrologySymbology.style_runoff_coefficient(
                            runoff_c_layer, field_name="C_TR10", log_callback=self.dlg.log_message
                        )
                    else:
                        runoff_c_layer = None
                except Exception as rc_err:
                    self.dlg.log_message(f"⚠️ No se pudo calcular Coeficiente de Escorrentía C: {rc_err}")
                    runoff_c_summary = {"enabled": False}
                    runoff_c_layer = None

            # Rugosidad Hidráulica 2D (Manning n editable + Strickler Ks + Nikuradse ks)
            roughness_summary = {"enabled": False}
            roughness_layer = None
            roughness_shp = os.path.join(work_dir, "rugosidad_manning.shp")
            if compute_roughness and stats:
                try:
                    roughness_summary = HydraulicRoughnessEngine.compute_roughness_summary(stats)
                    if roughness_summary.get("enabled"):
                        roughness_shp = HydraulicRoughnessEngine.export_roughness_shapefile(
                            land_cover_shp_path=land_cover_shp,
                            output_shp_path=roughness_shp,
                            roughness_summary=roughness_summary,
                            log_callback=self.dlg.log_message,
                        )
                        aux_tables = HydraulicRoughnessEngine.export_auxiliary_tables(
                            roughness_summary, work_dir
                        )
                        roughness_summary["shapefile_path"] = roughness_shp
                        roughness_summary["auxiliary_tables"] = aux_tables
                        roughness_layer = QgsVectorLayer(
                            roughness_shp, f"Rugosidad_Manning_{slug}", "ogr"
                        )
                        if roughness_layer.isValid():
                            HydrologySymbology.style_manning_roughness(
                                roughness_layer,
                                field_name="MANNING_N",
                                log_callback=self.dlg.log_message,
                            )
                        else:
                            roughness_layer = None
                except Exception as rn_err:
                    self.dlg.log_message(f"⚠️ No se pudo generar capa de Rugosidad Hidráulica: {rn_err}")
                    roughness_summary = {"enabled": False}
                    roughness_layer = None

            lc_payload = {
                "basin_name": basin.get("name") or slug,
                "field": dissolve_field,
                "source_mode": source_mode,
                "source_label": source_label,
                "clc_level_label": clc_level_label,
                "osm_counts": osm_counts,
                "osm_status": osm_status,
                "cn_summary": cn_summary,
                "runoff_c_summary": runoff_c_summary,
                "roughness_summary": roughness_summary,
                "stats": stats,
            }
            self.dlg.display_land_cover(stats, metadata=lc_payload)
            try:
                st.save_results(slug, "land_cover", lc_payload)
            except (OSError, TypeError, ValueError) as save_err:
                self.dlg.log_message(f"⚠️ No se pudieron guardar los resultados para reabrirlos: {save_err}")
            st.update_basin(
                slug,
                land_cover_done=True,
                land_cover_field=dissolve_field,
                land_cover_shp=st.rel(land_cover_shp) if os.path.isfile(land_cover_shp) else None,
                runoff_c_shp=st.rel(runoff_c_shp) if runoff_c_summary.get("enabled") else None,
                roughness_shp=st.rel(roughness_shp) if roughness_summary.get("enabled") and os.path.isfile(roughness_shp) else None,
            )
            self._mark_step_and_notify(slug, 3, "Paso 3 (Coberturas / CN / Rugosidad)")
            self.dlg.tab_rational.mark_upstream_dirty(land_cover=True)
            # Resincronizar CN zonal y rugosidad en subcuencas semi-distribuidas ya delimitadas
            existing_sd = st.load_results(slug, "semidist_topology")
            if existing_sd and (existing_sd.get("subbasins") or []):
                cn_map_s3 = {
                    str(s.get("code")): float(s["cn"])
                    for s in (stats or [])
                    if s.get("code") and s.get("cn") is not None
                }
                def_cn_s3 = float((cn_summary or {}).get("cn_amc2") or 72.0)
                existing_sd, sd_changed = SemiDistributedEngine.refresh_topology_from_step3(
                    existing_sd,
                    land_cover_shp=land_cover_shp if os.path.isfile(land_cover_shp) else None,
                    cn_by_code=cn_map_s3,
                    default_cn=def_cn_s3,
                    roughness_shp=roughness_shp if os.path.isfile(roughness_shp) else None,
                    log_callback=self.dlg.log_message,
                )
                if sd_changed:
                    existing_sd.pop("user_edited_cn", None)
                    st.save_results(slug, "semidist_topology", existing_sd)
                    self._save_state()
                    self.dlg.tab_rational.set_semidist_topology(existing_sd)

            project = QgsProject.instance()
            project.addMapLayer(land_cover_layer, False)
            self._tag(land_cover_layer, "land_cover", slug)

            basin_group = self._basin_group(slug)
            land_cover_group = (
                basin_group.findGroup("🌱 Cobertura de la Tierra")
                or basin_group.addGroup("🌱 Cobertura de la Tierra")
            )
            land_cover_group.addLayer(land_cover_layer)
            if runoff_c_layer is not None:
                project.addMapLayer(runoff_c_layer, False)
                self._tag(runoff_c_layer, "land_cover", slug)
                land_cover_group.addLayer(runoff_c_layer)
            if roughness_layer is not None:
                project.addMapLayer(roughness_layer, False)
                self._tag(roughness_layer, "land_cover_roughness", slug)
                land_cover_group.addLayer(roughness_layer)
            land_cover_group.setItemVisibilityChecked(True)
            land_cover_group.setExpanded(True)
            self._activate_study_visibility(active_slug=slug)
            if self.iface and self.iface.mapCanvas():
                self.iface.mapCanvas().refreshAllLayers()

            self.dlg.log_message("✅ ¡Cobertura de la Tierra cargada y estilizada!", 100)
            self.iface.messageBar().pushSuccess(
                "HydroTorrens", "Cobertura de la Tierra obtenida exitosamente."
            )

        except Exception as err:
            error_msg = f"❌ Excepción durante la obtención de Cobertura de la Tierra: {str(err)}"
            self.dlg.log_message(error_msg)
            QgsMessageLog.logMessage(error_msg, "HydroTorrens", Qgis.MessageLevel.Critical)

        finally:
            self._set_busy(False)
            self.dlg.set_processing_state(False)
            self._refresh_ready_flags()

    def on_roughness_overrides_changed(self, roughness_summary: dict):
        """Persiste en estudio.json los coeficientes n de Manning editados por el usuario."""
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug):
            return
        try:
            payload = st.load_results(slug, "land_cover") or {}
            if payload:
                payload["roughness_summary"] = dict(roughness_summary)
                st.save_results(slug, "land_cover", payload)
                self._mark_step_and_notify(slug, 3, "Paso 3 (Rugosidad Manning editada)")
                self._refresh_ready_flags()
        except (OSError, TypeError, ValueError) as save_err:
            self.dlg.log_message(f"⚠️ No se pudo persistir la rugosidad editada: {save_err}")

    def execute_export_roughness_shp(self, roughness_summary: dict):
        """
        Regenera/exporta rugosidad_manning.shp (+ tablas Iber y HEC-RAS) con los
        coeficientes n actuales (incluidos ajustes del usuario) y actualiza la capa en QGIS.
        """
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug):
            return
        land_cover_shp = st.basin_path(slug, "land_cover_shp")
        work_dir = st.basin_dir(slug, create=True)
        if not (land_cover_shp and os.path.isfile(land_cover_shp)):
            QMessageBox.warning(
                self.dlg,
                "HydroTorrens",
                "No se encontró la capa vectorial base de Cobertura de la Tierra.\n"
                "Ejecuta primero «Obtener Cobertura de la Tierra».",
            )
            return

        default_shp = os.path.join(work_dir, "rugosidad_manning.shp")
        chosen_path, _ = QFileDialog.getSaveFileName(
            self.dlg,
            "Exportar Shapefile de Rugosidad Hidráulica (HEC-RAS / Iber / TELEMAC)",
            default_shp,
            "ESRI Shapefile (*.shp)",
        )
        if not chosen_path:
            return

        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            self._remove_tagged_layers("land_cover_roughness", slug)

            out_shp = HydraulicRoughnessEngine.export_roughness_shapefile(
                land_cover_shp_path=land_cover_shp,
                output_shp_path=chosen_path,
                roughness_summary=roughness_summary,
                log_callback=self.dlg.log_message,
            )
            out_dir = os.path.dirname(out_shp)
            aux_tables = HydraulicRoughnessEngine.export_auxiliary_tables(
                roughness_summary, out_dir
            )

            updated_summary = dict(roughness_summary)
            updated_summary["shapefile_path"] = out_shp
            updated_summary["auxiliary_tables"] = aux_tables

            payload = st.load_results(slug, "land_cover") or {}
            if payload:
                payload["roughness_summary"] = updated_summary
                st.save_results(slug, "land_cover", payload)
            self.dlg._last_land_cover_meta["roughness_summary"] = updated_summary

            st.update_basin(slug, roughness_shp=st.rel(out_shp))
            self._save_state()

            roughness_layer = QgsVectorLayer(out_shp, f"Rugosidad_Manning_{slug}", "ogr")
            if roughness_layer.isValid():
                HydrologySymbology.style_manning_roughness(
                    roughness_layer,
                    field_name="MANNING_N",
                    log_callback=self.dlg.log_message,
                )
                project = QgsProject.instance()
                project.addMapLayer(roughness_layer, False)
                self._tag(roughness_layer, "land_cover_roughness", slug)
                basin_group = self._basin_group(slug)
                land_cover_group = (
                    basin_group.findGroup("🌱 Cobertura de la Tierra")
                    or basin_group.addGroup("🌱 Cobertura de la Tierra")
                )
                land_cover_group.addLayer(roughness_layer)
                land_cover_group.setItemVisibilityChecked(True)
                land_cover_group.setExpanded(True)
                if self.iface and self.iface.mapCanvas():
                    self.iface.mapCanvas().refreshAllLayers()

            QMessageBox.information(
                self.dlg,
                "HydroTorrens",
                "Rugosidad Hidráulica 2D exportada y actualizada en QGIS:\n\n"
                f"• Shapefile (HEC-RAS / Iber / TELEMAC): {out_shp}\n"
                f"• Tabla Iber: {aux_tables['iber_txt']}\n"
                f"• Tabla HEC-RAS CSV: {aux_tables['hecras_csv']}",
            )
        except Exception as err:
            error_msg = f"❌ No se pudo exportar el shapefile de rugosidad: {err}"
            self.dlg.log_message(error_msg)
            QMessageBox.warning(self.dlg, "HydroTorrens", error_msg)
        finally:
            self._set_busy(False)
            self.dlg.set_processing_state(False)
            self._refresh_ready_flags()

    # -------------------------------------------------------------------
    # FLUJO 5: ESTACIONES DE INFLUENCIA IDEAM Y POLÍGONOS DE THIESSEN
    # -------------------------------------------------------------------
    def _load_hydrology_layers(
        self,
        slug: str,
        stations_gpkg: str,
        thiessen_gpkg: str = None,
        *,
        tag: str = "hydrology_stations",
        final_post_qc: bool = False,
    ):
        """Carga y estiliza las capas de estaciones IDEAM y (si N >= 2) Thiessen en QGIS."""
        project = QgsProject.instance()
        st_name = f"Estaciones_IDEAM_Final_{slug}" if final_post_qc else f"Estaciones_IDEAM_{slug}"
        th_name = f"Thiessen_Final_{slug}" if final_post_qc else f"Thiessen_Cuenca_{slug}"

        stations_layer = QgsVectorLayer(stations_gpkg, st_name, "ogr")
        if stations_layer.isValid():
            HydrologySymbology.style_ideam_stations(stations_layer, log_callback=self.dlg.log_message)
            project.addMapLayer(stations_layer, False)
            self._tag(stations_layer, tag, slug)
        else:
            stations_layer = None

        thiessen_layer = None
        if thiessen_gpkg and os.path.isfile(thiessen_gpkg):
            thiessen_layer = QgsVectorLayer(thiessen_gpkg, th_name, "ogr")
            if thiessen_layer.isValid():
                HydrologySymbology.style_thiessen_polygons(thiessen_layer, log_callback=self.dlg.log_message)
                project.addMapLayer(thiessen_layer, False)
                self._tag(thiessen_layer, tag, slug)
            else:
                thiessen_layer = None

        basin_group = self._basin_group(slug)
        hydro_group = (
            basin_group.findGroup("Hidrometeorología IDEAM")
            or basin_group.insertGroup(0, "Hidrometeorología IDEAM")
        )
        if final_post_qc:
            # Colocar las capas finales depuradas en la parte superior del grupo
            for lyr in (thiessen_layer, stations_layer):
                if lyr is not None:
                    hydro_group.insertLayer(0, lyr)
        else:
            for lyr in (stations_layer, thiessen_layer):
                if lyr is not None:
                    hydro_group.addLayer(lyr)
        hydro_group.setExpanded(True)
        basin_group.setExpanded(True)

    def execute_sync_station_catalog(self):
        """Sincroniza el Catálogo Nacional de Estaciones (hp9r-jxuu) desde datos.gov.co."""
        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            self.dlg.log_message(
                "=== SINCRONIZANDO CATÁLOGO NACIONAL DE ESTACIONES (datos.gov.co · hp9r-jxuu) ===",
                15,
            )
            meta = StationCatalog.sync_from_datos_gov(log_callback=self.dlg.log_message)
            self.dlg.tab_hydrology.set_catalog_status(StationCatalog.catalog_info())
            self.dlg.log_message(
                f"Catálogo actualizado: {meta['valid_records']:,} estaciones "
                f"({meta['ideam_count']:,} IDEAM + {meta['third_party_count']:,} convenios/privadas).",
                100,
            )
            self.iface.messageBar().pushSuccess(
                "HydroTorrens",
                f"Catálogo CNE actualizado desde datos.gov.co ({meta['valid_records']:,} estaciones).",
            )
        except Exception as err:
            error_msg = f"No se pudo actualizar el catálogo desde datos.gov.co: {err}"
            self.dlg.log_message(error_msg)
            QgsMessageLog.logMessage(error_msg, "HydroTorrens", Qgis.MessageLevel.Warning)
            QMessageBox.warning(
                self.dlg,
                "HydroTorrens",
                f"{error_msg}\n\nSe mantendrá activo el catálogo local de respaldo.",
            )
        finally:
            self._set_busy(False)
            self.dlg.set_processing_state(False)
            self._refresh_ready_flags()

    def execute_stations_processing(self):
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug and st.basin_ready(slug)):
            QMessageBox.warning(
                self.dlg, "HydroTorrens",
                "Primero debes completar la pestaña \"2. Delimitación de Cuenca\" "
                "para detectar las estaciones IDEAM de influencia."
            )
            return

        basin = st.basin(slug)
        watershed_shp = st.basin_path(slug, "watershed_shp")
        clip_dir = st.basin_dir(slug, create=True)
        dem_cuenca = os.path.join(clip_dir, "dem_cuenca.tif")
        dem_path = dem_cuenca if os.path.isfile(dem_cuenca) else st.network_path("filled_dem")
        inputs = self.dlg.tab_hydrology.get_inputs()

        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            self.dlg.log_message(
                f"=== ESTACIONES DE INFLUENCIA IDEAM Y THIESSEN: «{basin['name']}» ===", 0
            )
            self._remove_tagged_layers("hydrology_stations", slug)
            self._remove_tagged_layers("hydrology_stations_final", slug)

            result = StationSpatialSelector.select_influence_stations(
                basin_shp_path=watershed_shp,
                dem_path=dem_path,
                categories=inputs.get("categories"),
                states=inputs.get("states"),
                only_automatic=bool(inputs.get("only_automatic", False)),
                only_ideam=bool(inputs.get("only_ideam", True)),
                buffer_km=inputs.get("buffer_km"),
                max_altitude_diff_m=float(inputs.get("max_altitude_diff_m", 500.0)),
                only_thiessen_positive=bool(inputs.get("only_thiessen_positive", True)),
                log_callback=self.dlg.log_message,
            )

            hydro_dir = os.path.join(clip_dir, "hidrologia")
            os.makedirs(hydro_dir, exist_ok=True)
            stations_gpkg = os.path.join(hydro_dir, "estaciones_influencia.gpkg")
            thiessen_gpkg = os.path.join(hydro_dir, "thiessen_cuenca.gpkg")

            stations_gpkg = StationSpatialSelector.export_stations_gpkg(
                result["stations"], result["crs_wkt"], stations_gpkg
            )
            inc_count = sum(1 for s in result["stations"] if s.included)
            if inc_count >= 2:
                thiessen_gpkg = StationSpatialSelector.export_thiessen_gpkg(
                    result["stations"], result["cells_ogr"], result["crs_wkt"], thiessen_gpkg
                )
            else:
                thiessen_gpkg = None
                self.dlg.log_message(
                    "Modo Estación Única (N = 1, peso 100%): se omite capa de Polígonos de Thiessen (requiere ≥ 2 estaciones)."
                )

            serializable_payload = {
                "basin": result["basin"],
                "catalog_audit": result["catalog_audit"],
                "parameters": result["parameters"],
                "warnings": result["warnings"],
                "single_station_mode": (inc_count == 1),
                "stations": [s.to_dict() for s in result["stations"]],
            }

            self.dlg.tab_hydrology.display_results(serializable_payload)
            try:
                st.save_results(slug, "stations_influence", serializable_payload)
            except (OSError, TypeError, ValueError) as save_err:
                self.dlg.log_message(f"Aviso: no se pudo guardar stations_influence: {save_err}")
            st.update_basin(
                slug,
                hydrology_stations_done=True,
                stations_gpkg=st.rel(stations_gpkg),
                thiessen_gpkg=st.rel(thiessen_gpkg) if thiessen_gpkg else None,
            )
            self._save_state()

            self._load_hydrology_layers(slug, stations_gpkg, thiessen_gpkg)
            self.dlg.tabs.setCurrentWidget(self.dlg.tab_hydrology)
            self.dlg.log_message(
                f"Estaciones IDEAM ({len(result['stations'])}) cargadas"
                + (" (Modo Estación Única)." if inc_count == 1 else " junto con Polígonos de Thiessen."),
                100,
            )
            self.iface.messageBar().pushSuccess(
                "HydroTorrens",
                f"Se detectaron {len(result['stations'])} estaciones IDEAM de influencia."
            )

        except Exception as err:
            error_msg = f"Error al detectar estaciones IDEAM: {err}"
            self.dlg.log_message(error_msg)
            QgsMessageLog.logMessage(error_msg, "HydroTorrens", Qgis.MessageLevel.Critical)
            QMessageBox.warning(self.dlg, "HydroTorrens", error_msg)

        finally:
            self._set_busy(False)
            self.dlg.set_processing_state(False)
            self._refresh_ready_flags()

    def execute_recompute_thiessen(self, included_codes: list):
        """Recalcula los polígonos y pesos de Thiessen para el subconjunto marcado."""
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug and st.basin_ready(slug)):
            return

        payload = st.load_results(slug, "stations_influence")
        if not payload or not payload.get("stations"):
            return

        watershed_shp = st.basin_path(slug, "watershed_shp")
        clip_dir = st.basin_dir(slug, create=True)
        hydro_dir = os.path.join(clip_dir, "hidrologia")

        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            self._remove_tagged_layers("hydrology_stations", slug)
            self._remove_tagged_layers("hydrology_stations_final", slug)

            station_objs = [SelectedStation(**item) for item in payload["stations"]]
            updated_stations, cells_ogr, crs_wkt = StationSpatialSelector.recompute_weights_for_subset(
                watershed_shp, station_objs, set(included_codes)
            )
            active_stations = [s for s in updated_stations if s.included]
            prev_excl = {
                str(e.get("code", "")).strip(): dict(e)
                for e in (payload.get("user_excluded_stations") or [])
                if isinstance(e, dict) and e.get("code")
            }
            for s in updated_stations:
                if not s.included:
                    prev_excl[str(s.code).strip()] = {"code": str(s.code), "name": str(s.name)}
                else:
                    prev_excl.pop(str(s.code).strip(), None)

            stations_gpkg = os.path.join(hydro_dir, "estaciones_influencia.gpkg")
            thiessen_gpkg = os.path.join(hydro_dir, "thiessen_cuenca.gpkg")
            stations_gpkg = StationSpatialSelector.export_stations_gpkg(
                active_stations, crs_wkt, stations_gpkg
            )
            inc_count = len(active_stations)
            if inc_count >= 2:
                thiessen_gpkg = StationSpatialSelector.export_thiessen_gpkg(
                    active_stations, cells_ogr, crs_wkt, thiessen_gpkg
                )
            else:
                thiessen_gpkg = None
                self.dlg.log_message(
                    "Modo Estación Única (1 estación marcada): se omite capa de Polígonos de Thiessen."
                )
            st.update_basin(
                slug,
                stations_gpkg=st.rel(stations_gpkg),
                thiessen_gpkg=st.rel(thiessen_gpkg) if thiessen_gpkg else None,
            )

            payload["single_station_mode"] = (inc_count == 1)
            payload["stations"] = [s.to_dict() for s in active_stations]
            payload["user_excluded_stations"] = [prev_excl[k] for k in sorted(prev_excl)]
            self.dlg.tab_hydrology.display_results(payload)
            st.save_results(slug, "stations_influence", payload)
            self._mark_step_and_notify(slug, 5, "Paso 5 (Estaciones / Thiessen)")

            self._load_hydrology_layers(slug, stations_gpkg, thiessen_gpkg)
            self.dlg.tabs.setCurrentWidget(self.dlg.tab_hydrology)
            excl_note = (
                f" ({len(prev_excl)} excluida(s) manualmente del análisis y Mapa 3A)"
                if prev_excl
                else ""
            )
            self.dlg.log_message(
                f"Pesos de Thiessen recalculados para {inc_count} estación(es) activa(s){excl_note}.", 100
            )
        except Exception as err:
            error_msg = f"Error al recalcular pesos de Thiessen: {err}"
            self.dlg.log_message(error_msg)
            QgsMessageLog.logMessage(error_msg, "HydroTorrens", Qgis.MessageLevel.Critical)
        finally:
            self._set_busy(False)
            self.dlg.set_processing_state(False)
            self._refresh_ready_flags()

    # -------------------------------------------------------------------
    # FLUJO 5.2: SERIES HÍBRIDAS (DHIME / API) Y CONTROL DE CALIDAD QA/QC
    # -------------------------------------------------------------------
    def _series_cache_dir(self, slug: str) -> str:
        return os.path.join(self.state.basin_dir(slug, create=True), "hidrologia", "series")

    def _reconcile_thiessen_with_loaded_series(self, slug: str, loaded_series: dict) -> dict:
        """
        Ajusta automáticamente los Polígonos de Thiessen y actualiza la tabla 5.1
        cuando las series cargadas (CSV/DHIME o API) cubren solo un subconjunto de
        las estaciones seleccionadas inicialmente (p. ej. si alguna entidad privada
        o estación no suministró datos).
        """
        st = self.state
        if not (st and slug and loaded_series):
            return {"adjusted": False}

        payload = st.load_results(slug, "stations_influence")
        stations_raw = (payload or {}).get("stations") or []
        watershed_shp = st.basin_path(slug, "watershed_shp")
        if not stations_raw or not watershed_shp or not os.path.isfile(watershed_shp):
            return {"adjusted": False}

        loaded_norm = {
            normalize_station_code(c) for c in loaded_series.keys() if c
        }
        if not loaded_norm:
            return {"adjusted": False}

        prev_included_norm = {
            normalize_station_code(s.get("code"))
            for s in stations_raw
            if s.get("included", True) and s.get("code")
        }
        matched_codes = [
            str(s["code"])
            for s in stations_raw
            if s.get("code") and normalize_station_code(s["code"]) in loaded_norm
        ]
        if not matched_codes:
            self.dlg.log_message(
                "Aviso: los códigos de las series cargadas no coinciden con las estaciones "
                "detectadas en 5.1; se conservan los polígonos de Thiessen actuales."
            )
            return {
                "adjusted": False,
                "active_codes": [],
                "excluded_codes": sorted(prev_included_norm),
            }

        matched_norm = {normalize_station_code(c) for c in matched_codes}
        excluded_codes = sorted(c for c in prev_included_norm if c not in matched_norm)
        reactivated_codes = sorted(c for c in matched_norm if c not in prev_included_norm)

        has_duplicate_rows = len(stations_raw) != len(
            {normalize_station_code(s.get("code", "")) for s in stations_raw}
        )
        if matched_norm == prev_included_norm and not has_duplicate_rows:
            return {
                "adjusted": False,
                "active_codes": matched_codes,
                "excluded_codes": [],
                "reactivated_codes": [],
            }

        station_objs = [SelectedStation(**item) for item in stations_raw]
        updated_stations, cells_ogr, crs_wkt = StationSpatialSelector.recompute_weights_for_subset(
            watershed_shp, station_objs, set(matched_codes)
        )

        hydro_dir = os.path.join(st.basin_dir(slug, create=True), "hidrologia")
        os.makedirs(hydro_dir, exist_ok=True)
        stations_gpkg = os.path.join(hydro_dir, "estaciones_influencia.gpkg")
        thiessen_gpkg = os.path.join(hydro_dir, "thiessen_cuenca.gpkg")

        self._remove_tagged_layers("hydrology_stations", slug)
        self._remove_tagged_layers("hydrology_stations_final", slug)

        stations_gpkg = StationSpatialSelector.export_stations_gpkg(
            updated_stations, crs_wkt, stations_gpkg
        )
        if sum(1 for s in updated_stations if s.included) >= 2:
            thiessen_gpkg = StationSpatialSelector.export_thiessen_gpkg(
                updated_stations, cells_ogr, crs_wkt, thiessen_gpkg
            )
        else:
            thiessen_gpkg = None

        # Actualizar advertencias sin duplicar notas de reconciliaciones previas
        rec_prefix = "Ajuste automático por disponibilidad de datos (5.2):"
        warnings_list = [
            w for w in (payload.get("warnings") or [])
            if not str(w).startswith(rec_prefix)
        ]
        if excluded_codes:
            warnings_list.append(
                f"{rec_prefix} se desactivaron {len(excluded_codes)} estación(es) sin serie "
                f"suministrada ({', '.join(excluded_codes)}) y se recalcularon los pesos de "
                f"Thiessen al 100 % con las {len(matched_codes)} estación(es) con datos."
            )
        elif reactivated_codes:
            warnings_list.append(
                f"{rec_prefix} se reactivaron {len(reactivated_codes)} estación(es) con nueva "
                f"serie suministrada ({', '.join(reactivated_codes)}) y se recalcularon los "
                f"pesos de Thiessen al 100 % ({len(matched_codes)} estación(es))."
            )

        payload["stations"] = [s.to_dict() for s in updated_stations]
        payload["single_station_mode"] = (len(matched_codes) == 1)
        payload["warnings"] = warnings_list
        payload.pop("stations_before_qc", None)
        payload["data_reconciliation"] = {
            "adjusted": True,
            "active_codes": matched_codes,
            "excluded_codes": excluded_codes,
            "reactivated_codes": reactivated_codes,
        }

        st.update_basin(
            slug,
            stations_gpkg=st.rel(stations_gpkg),
            thiessen_gpkg=st.rel(thiessen_gpkg) if thiessen_gpkg else None,
        )
        st.save_results(slug, "stations_influence", payload)
        self._save_state()

        # Refrescar inmediatamente la tabla/gráfico de 5.1 y las capas en QGIS
        self.dlg.tab_hydrology.display_results(payload)
        self._load_hydrology_layers(slug, stations_gpkg, thiessen_gpkg)

        self.dlg.log_message(
            f"Thiessen reajustado automáticamente según datos cargados: "
            f"{len(matched_codes)} estación(es) activa(s) (∑w = 100.00%)"
            + (f"; sin datos excluidas: {', '.join(excluded_codes)}" if excluded_codes else "")
            + (f"; reactivadas: {', '.join(reactivated_codes)}" if reactivated_codes else "")
            + "."
        )
        return payload["data_reconciliation"]

    def execute_import_dhime_series(self, file_paths: list, analysis_type: str):
        """Importa archivos CSV/XLSX oficiales de DHIME y actualiza el caché local."""
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug and st.basin_ready(slug)):
            return

        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            self.dlg.log_message(
                f"=== IMPORTANDO SERIES DHIME ({len(file_paths)} archivo(s)) ===", 10
            )
            cache_dir = self._series_cache_dir(slug)
            existing = IdeamSeriesGateway.load_series_cache(cache_dir)
            imported, errors = IdeamSeriesGateway.load_dhime_batch(
                file_paths,
                default_analysis_type=analysis_type,
                log_callback=self.dlg.log_message,
            )
            existing.update(imported)
            reconciliation = None
            if existing:
                IdeamSeriesGateway.save_series_cache(existing, cache_dir)
                reconciliation = self._reconcile_thiessen_with_loaded_series(slug, existing)
                self.dlg.tab_hydrology.display_loaded_series(
                    {c: ts.metadata_dict() for c, ts in existing.items()},
                    reconciliation=reconciliation,
                )
            self.dlg.tabs.setCurrentWidget(self.dlg.tab_hydrology)
            self.dlg.tab_hydrology.subtabs.setCurrentWidget(self.dlg.tab_hydrology.subtab_series_qc)
            if errors:
                QMessageBox.warning(
                    self.dlg, "HydroTorrens",
                    "Algunos archivos no se pudieron importar:\n• " + "\n• ".join(errors[:8])
                )
            self.dlg.log_message(
                f"Series disponibles en caché local: {len(existing)} estación(es).", 100
            )
        except Exception as err:
            error_msg = f"Error importando series DHIME: {err}"
            self.dlg.log_message(error_msg)
            QgsMessageLog.logMessage(error_msg, "HydroTorrens", Qgis.MessageLevel.Critical)
        finally:
            self._set_busy(False)
            self.dlg.set_processing_state(False)
            self._refresh_ready_flags()

    def execute_fetch_api_series(self, dataset_key: str, start_year: int, analysis_type: str):
        """Descarga series crudas desde API SODA (datos.gov.co) para estaciones incluidas."""
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug and st.basin_ready(slug)):
            return

        payload = st.load_results(slug, "stations_influence")
        stations = (payload or {}).get("stations") or []
        included_stations = [s for s in stations if s.get("included", True)]
        target_codes = [s["code"] for s in included_stations]
        if not target_codes:
            QMessageBox.warning(
                self.dlg, "HydroTorrens",
                "Primero detecta estaciones de influencia en la pestaña 5.1."
            )
            return

        auto_codes = [s["code"] for s in included_stations if s.get("is_automatic")]
        conv_count = len(included_stations) - len(auto_codes)

        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            self.dlg.log_message(
                f"=== DESCARGANDO API datos.gov.co ({dataset_key}, desde {start_year}) ===", 5
            )
            self.dlg.log_message(
                f"Estaciones incluidas: {len(included_stations)} total "
                f"({len(auto_codes)} automáticas publicables en API, {conv_count} convencionales exclusivas de DHIME)."
            )
            cache_dir = self._series_cache_dir(slug)
            existing = IdeamSeriesGateway.load_series_cache(cache_dir)
            fetched_count = 0

            for idx, code in enumerate(target_codes, start=1):
                pct = int(10 + 85 * idx / max(1, len(target_codes)))
                try:
                    ts = IdeamSeriesGateway.fetch_socrata_station(
                        code,
                        dataset_key=dataset_key,
                        start_year=start_year,
                        analysis_type=analysis_type,
                        log_callback=self.dlg.log_message,
                    )
                    if ts is not None:
                        existing[ts.station_code] = ts
                        fetched_count += 1
                except Exception as st_err:
                    self.dlg.log_message(f"Error API en estación {code}: {st_err}")
                self.dlg.progress_bar.setValue(pct)

            reconciliation = None
            if existing:
                IdeamSeriesGateway.save_series_cache(existing, cache_dir)
                reconciliation = self._reconcile_thiessen_with_loaded_series(slug, existing)
                self.dlg.tab_hydrology.display_loaded_series(
                    {c: ts.metadata_dict() for c, ts in existing.items()},
                    reconciliation=reconciliation,
                )
            self.dlg.tabs.setCurrentWidget(self.dlg.tab_hydrology)
            self.dlg.tab_hydrology.subtabs.setCurrentWidget(self.dlg.tab_hydrology.subtab_series_qc)
            self.dlg.log_message(
                f"Descarga API finalizada: {fetched_count} estación(es) con datos crudos.", 100
            )
            if fetched_count == 0:
                QMessageBox.information(
                    self.dlg, "HydroTorrens",
                    "La API de datos.gov.co no devolvió registros para las estaciones seleccionadas "
                    "(la mayoría de estaciones convencionales solo están disponibles en DHIME)."
                )
        except Exception as err:
            error_msg = f"Error conectando con API datos.gov.co: {err}"
            self.dlg.log_message(error_msg)
            QgsMessageLog.logMessage(error_msg, "HydroTorrens", Qgis.MessageLevel.Critical)
        finally:
            self._set_busy(False)
            self.dlg.set_processing_state(False)
            self._refresh_ready_flags()

    def execute_hydrology_qc(self, qc_inputs: dict):
        """Ejecuta el pipeline QA/QC IDEAM/OMM/MGBT sobre las series cargadas."""
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug and st.basin_ready(slug)):
            return

        cache_dir = self._series_cache_dir(slug)
        series_map = IdeamSeriesGateway.load_series_cache(cache_dir)
        if not series_map:
            QMessageBox.warning(
                self.dlg, "HydroTorrens",
                "No hay series temporales cargadas. Importa archivos de DHIME o descarga vía API primero."
            )
            return

        stations_payload = st.load_results(slug, "stations_influence") or {}
        weights = {
            s["code"]: float(s.get("thiessen_weight", 0.0))
            for s in stations_payload.get("stations") or []
            if s.get("included", True)
        }

        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            self.dlg.log_message(
                f"=== CONTROL DE CALIDAD IDEAM/OMM ({len(series_map)} estación(es)) ===", 10
            )

            qc_result = HydroQualityController.run_qc_suite(
                series_map,
                thiessen_weights=weights or None,
                umbral_faltantes=float(qc_inputs.get("umbral_faltantes", 15.0)),
                max_missing_days_per_month=int(qc_inputs.get("max_missing_days_per_month", 10)),
                max_missing_months_per_year=int(qc_inputs.get("max_missing_months_per_year", 2)),
                fill_method=str(qc_inputs.get("fill_method", "spatial_regression")),
                mgbt_alpha=float(qc_inputs.get("mgbt_alpha", 0.10)),
                zero_omission_mode=str(qc_inputs.get("zero_omission_mode", "auto")),
            )

            # Trazabilidad en Registro para estaciones donde DHIME omite días secos (0 mm)
            for code, info in sorted(qc_result["summary_by_station"].items()):
                if info.get("omitted_zeros_detected"):
                    self.dlg.log_message(
                        f"DHIME sin ceros explícitos detectado en {code}: "
                        f"mediana {info.get('median_days_per_month', 0):.1f} filas/mes "
                        f"({info.get('zero_ratio_pct', 0):.1f}% ceros) → solo meses sin "
                        f"registros se marcan como faltantes (AMS 24 h preservada)."
                    )

            serializable_qc = {
                "parameters": qc_result["parameters"],
                "temporal_consistency": qc_result["temporal_consistency"],
                "summary_by_station": qc_result["summary_by_station"],
            }

            # Depuración automática post-QC: descartar estaciones RECHAZADAS (p. ej. > 15%
            # faltantes IDEAM), recalcular Polígonos de Thiessen y cargar capas finales en QGIS.
            rejected_codes = [
                c for c, info in sorted(qc_result["summary_by_station"].items())
                if info.get("status") == "RECHAZADO"
            ]
            tc = qc_result["temporal_consistency"]
            qc_depuration_info = {
                "applied": False,
                "rejected_codes": list(rejected_codes),
                "rejected_details": list(tc.get("rejected_details") or []),
                "weights_before": {},
                "weights_after": {},
                "temporal_before_qc": tc.get("temporal_before_qc"),
                "temporal_after_qc": {
                    "common_start_year": tc.get("common_start_year"),
                    "common_end_year": tc.get("common_end_year"),
                    "common_years_count": int(tc.get("common_years_count", 0)),
                    "status": tc.get("status"),
                },
            }

            watershed_shp = st.basin_path(slug, "watershed_shp")
            if rejected_codes and stations_payload.get("stations") and watershed_shp and os.path.isfile(watershed_shp):
                base_station_dicts = (
                    stations_payload.get("stations_before_qc")
                    or stations_payload["stations"]
                )
                if not stations_payload.get("stations_before_qc"):
                    stations_payload["stations_before_qc"] = [dict(s) for s in base_station_dicts]

                weights_before = {
                    s["code"]: round(float(s.get("thiessen_weight", 0.0)), 4)
                    for s in base_station_dicts
                }
                rejected_set = set(rejected_codes)
                surviving_codes = [
                    s["code"] for s in base_station_dicts
                    if s.get("included", True) and s["code"] not in rejected_set
                ]

                if surviving_codes:
                    station_objs = [SelectedStation(**item) for item in base_station_dicts]
                    updated_stations, cells_ogr, crs_wkt = StationSpatialSelector.recompute_weights_for_subset(
                        watershed_shp, station_objs, set(surviving_codes)
                    )
                    final_active_stations = [s for s in updated_stations if s.included]

                    hydro_dir = os.path.join(st.basin_dir(slug, create=True), "hidrologia")
                    os.makedirs(hydro_dir, exist_ok=True)
                    stations_final_gpkg = os.path.join(hydro_dir, "estaciones_influencia_final.gpkg")
                    thiessen_final_gpkg = os.path.join(hydro_dir, "thiessen_cuenca_final.gpkg")

                    self._remove_tagged_layers("hydrology_stations_final", slug)
                    stations_final_gpkg = StationSpatialSelector.export_stations_gpkg(
                        final_active_stations, crs_wkt, stations_final_gpkg
                    )
                    if len(final_active_stations) >= 2:
                        thiessen_final_gpkg = StationSpatialSelector.export_thiessen_gpkg(
                            updated_stations, cells_ogr, crs_wkt, thiessen_final_gpkg
                        )
                    else:
                        thiessen_final_gpkg = None

                    # Apagar capas preliminares y cargar las capas finales depuradas visibles
                    self._set_tagged_layers_visibility("hydrology_stations", slug, False)
                    self._load_hydrology_layers(
                        slug,
                        stations_final_gpkg,
                        thiessen_final_gpkg,
                        tag="hydrology_stations_final",
                        final_post_qc=True,
                    )

                    weights_after = {
                        s.code: round(float(s.thiessen_weight), 4)
                        for s in updated_stations
                    }
                    qc_depuration_info.update({
                        "applied": True,
                        "surviving_codes": list(surviving_codes),
                        "weights_before": weights_before,
                        "weights_after": weights_after,
                        "stations_final_gpkg": st.rel(stations_final_gpkg),
                        "thiessen_final_gpkg": st.rel(thiessen_final_gpkg) if thiessen_final_gpkg else None,
                    })

                    stations_payload["single_station_mode"] = (len(surviving_codes) == 1)
                    stations_payload["stations"] = [s.to_dict() for s in updated_stations]
                    stations_payload["qc_depuration"] = qc_depuration_info
                    st.save_results(slug, "stations_influence", stations_payload)
                    st.update_basin(
                        slug,
                        stations_final_gpkg=st.rel(stations_final_gpkg),
                        thiessen_final_gpkg=st.rel(thiessen_final_gpkg) if thiessen_final_gpkg else None,
                    )
                    self.dlg.tab_hydrology.display_results(stations_payload)

                    for det in qc_depuration_info["rejected_details"]:
                        self.dlg.log_message(
                            f"Estación descartada por QC IDEAM: {det['code']} ({det.get('station_name', '')}) — "
                            f"{det.get('reason', 'No cumple umbral')}."
                        )
                    tb = qc_depuration_info.get("temporal_before_qc") or {}
                    self.dlg.log_message(
                        f"Red depurada post-QC: {len(surviving_codes)} estaciones activas | "
                        f"Pesos Thiessen recalculados (100.00%) y capas finales cargadas en QGIS "
                        f"(Estaciones_IDEAM_Final_{slug}"
                        + (f" y Thiessen_Final_{slug}" if thiessen_final_gpkg else "")
                        + f") | Ventana común: {tb.get('common_years_count', 0)} → "
                        f"{tc.get('common_years_count', 0)} años."
                    )
                else:
                    self.dlg.log_message(
                        "Aviso QC: todas las estaciones de influencia quedaron RECHAZADAS; "
                        "no es posible recalcular Thiessen automáticamente."
                    )
            elif stations_payload.get("qc_depuration", {}).get("applied"):
                # Ya no hay estaciones rechazadas: limpiar bandera previa
                stations_payload["qc_depuration"] = qc_depuration_info
                st.save_results(slug, "stations_influence", stations_payload)

            serializable_qc["qc_depuration"] = qc_depuration_info

            # Guardar las series AMS 24 h depuradas (post-MGBT) en hidrologia/ams/
            ams_dir = os.path.join(st.basin_dir(slug, create=True), "hidrologia", "ams")
            os.makedirs(ams_dir, exist_ok=True)
            for code, rep in qc_result["reports"].items():
                ams_csv = os.path.join(ams_dir, f"ams_24h_{code}.csv")
                rep.ams_clean.to_csv(ams_csv, index=False, encoding="utf-8")

            self.dlg.tab_hydrology.display_qc_results(
                serializable_qc, reports_live=qc_result["reports"]
            )
            st.save_results(slug, "hydrology_qc", serializable_qc)
            st.update_basin(slug, hydrology_qc_done=True)
            self._save_state()

            self.dlg.tabs.setCurrentWidget(self.dlg.tab_hydrology)
            self.dlg.tab_hydrology.subtabs.setCurrentWidget(self.dlg.tab_hydrology.subtab_series_qc)
            self.dlg.log_message(
                f"AMS 24 h depuradas guardadas en {ams_dir} | Ventana común: "
                f"{tc.get('common_start_year')}–{tc.get('common_end_year')} "
                f"({tc.get('common_years_count')} años, {tc.get('status')}).",
                100,
            )
            self.iface.messageBar().pushSuccess(
                "HydroTorrens", "Depuración de AMS 24 h completada."
            )
        except Exception as err:
            error_msg = f"Error en Control de Calidad QA/QC: {err}"
            self.dlg.log_message(error_msg)
            QgsMessageLog.logMessage(error_msg, "HydroTorrens", Qgis.MessageLevel.Critical)
            QMessageBox.warning(self.dlg, "HydroTorrens", error_msg)
        finally:
            self._set_busy(False)
            self.dlg.set_processing_state(False)
            self._refresh_ready_flags()

    # -------------------------------------------------------------------
    # FLUJO 5.3: ISOYETAS, MÁXIMOS DE LLUVIA (11 DIST.) E IDF DUAL
    # -------------------------------------------------------------------
    def _load_isohyets_group(self, slug: str, isohyets_by_tr: dict[str, dict], active_tr: int = 100):
        """
        Organiza las capas de Isoyetas dentro de un grupo 'Isoyetas P24h (mm)'
        con un subgrupo independiente por cada periodo de retorno Tr.
        Deja visible por defecto solo el subgrupo de referencia (Tr = 100 años
        o el único Tr generado) para mantener el lienzo limpio.
        """
        project = QgsProject.instance()
        basin_group = self._basin_group(slug)
        hydro_group = (
            basin_group.findGroup("Hidrometeorología IDEAM")
            or basin_group.insertGroup(0, "Hidrometeorología IDEAM")
        )

        # Limpiar grupo previo de Isoyetas si quedó vacío tras remover capas
        old_iso_grp = hydro_group.findGroup("Isoyetas P24h (mm)")
        if old_iso_grp is not None:
            hydro_group.removeChildNode(old_iso_grp)

        iso_root = hydro_group.insertGroup(0, "Isoyetas P24h (mm)")
        sorted_trs = sorted(isohyets_by_tr.keys(), key=lambda k: int(k))
        if not sorted_trs:
            return
        visible_tr_key = str(active_tr) if str(active_tr) in isohyets_by_tr else sorted_trs[-1]

        for tr_s in sorted_trs:
            info = isohyets_by_tr[tr_s]
            raster_path = info.get("raster_path")
            contours_path = info.get("contours_path")
            if not (raster_path and contours_path):
                continue

            sub_grp = iso_root.addGroup(f"Tr = {tr_s} años")
            ras = QgsRasterLayer(raster_path, f"Isoyetas_P24h_Tr{tr_s}_{slug}")
            if ras.isValid():
                HydrologySymbology.style_isohyets_raster(ras, log_callback=None)
                project.addMapLayer(ras, False)
                self._tag(ras, "hydrology_isohyets", slug)
            else:
                ras = None

            vec = QgsVectorLayer(contours_path, f"Curvas_Isoyetas_Tr{tr_s}_{slug}", "ogr")
            if vec.isValid():
                HydrologySymbology.style_isohyets_contours(vec, log_callback=None)
                project.addMapLayer(vec, False)
                self._tag(vec, "hydrology_isohyets", slug)
            else:
                vec = None

            for lyr in (vec, ras):
                if lyr is not None:
                    sub_grp.addLayer(lyr)

            is_visible = (tr_s == visible_tr_key)
            sub_grp.setItemVisibilityChecked(is_visible)
            sub_grp.setExpanded(is_visible)

        iso_root.setExpanded(True)
        hydro_group.setExpanded(True)

    def execute_frequency_idf_processing(self, freq_inputs: dict):
        """
        Ejecuta el análisis de frecuencia de máximos de lluvia en 24 h,
        espacialización (Thiessen / Isoyetas + FRA) y curvas IDF duales.
        """
        import pandas as pd

        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug and st.basin_ready(slug)):
            return

        qc_payload = st.load_results(slug, "hydrology_qc")
        if not qc_payload or not qc_payload.get("summary_by_station"):
            QMessageBox.warning(
                self.dlg, "HydroTorrens",
                "Primero ejecuta el paso 5.2 (Depuración AMS 24 h)."
            )
            return

        stations_payload = st.load_results(slug, "stations_influence") or {}
        basin_info = stations_payload.get("basin") or {}
        area_km2 = float(basin_info.get("area_km2", 0.0))
        st_meta_map = {s["code"]: s for s in (stations_payload.get("stations") or [])}

        watershed_shp = st.basin_path(slug, "watershed_shp")
        ref_dem_path = st.network_path("filled_dem") or st.data.get("dem_source")
        hydro_dir = os.path.join(st.basin_dir(slug, create=True), "hidrologia")
        ams_dir = os.path.join(hydro_dir, "ams")
        iso_dir = os.path.join(hydro_dir, "isoyetas")

        approach = freq_inputs.get("approach", "approach_b")
        areal_method = freq_inputs.get("areal_method", "thiessen")
        iso_tr_raw = freq_inputs.get("isohyets_tr", "ALL")
        generate_all_trs = (iso_tr_raw == "ALL")
        target_trs = list(RETURN_PERIODS) if generate_all_trs else [int(iso_tr_raw)]
        ref_iso_tr = 100 if 100 in target_trs else target_trs[-1]
        apply_fra = bool(freq_inputs.get("apply_fra", True))
        include_rev = bool(freq_inputs.get("include_revision", True))
        allowed_status = {"APROBADO", "REVISION"} if include_rev else {"APROBADO"}

        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            self.dlg.log_message("=== 5.3 ANÁLISIS DE MÁXIMOS DE LLUVIA 24 h, ISOYETAS E IDF ===", 5)
            self.dlg.log_message(
                f"Parámetros: Enfoque={'A (Serie Areal)' if approach == 'approach_a' else 'B (AFH Puntual + Espacialización)'} | "
                f"Espacialización={areal_method} | Capas Isoyetas={'Todos los Tr (2–500 años)' if generate_all_trs else f'Tr={ref_iso_tr} años'} | "
                f"FRA={'Activo' if apply_fra else 'Desactivado'} (A={area_km2:.2f} km²) | "
                f"Incluir REVISIÓN={'Sí' if include_rev else 'No'}."
            )
            if ref_dem_path:
                self.dlg.log_message(f"MDE de referencia para resolución de Isoyetas: {ref_dem_path}")
            self._remove_tagged_layers("hydrology_isohyets", slug)

            summary_map = qc_payload["summary_by_station"]
            eligible_codes = []
            excluded_notes = []
            for c, info in sorted(summary_map.items()):
                stt = info.get("status", "RECHAZADO")
                n_ams = int(info.get("ams_clean_count", 0))
                if stt in allowed_status and n_ams >= 5:
                    eligible_codes.append(c)
                else:
                    excluded_notes.append(f"{c} ({stt}, n={n_ams})")

            if excluded_notes:
                self.dlg.log_message(f"Estaciones excluidas por QC/muestra: {', '.join(excluded_notes)}")
            if not eligible_codes:
                raise ValueError(
                    "Ninguna estación cumple el criterio QC y mínimo de 5 años válidos en AMS 24 h."
                )

            # 1. Ajuste AFH de 11 distribuciones por estación sobre AMS 24 h depurada
            self.dlg.log_message(
                f"--- Paso 1/3: Ajuste de 11 distribuciones de máximos (bootstrap IC 95%) en {len(eligible_codes)} estación(es) ---",
                10,
            )
            station_afh: dict[str, dict] = {}
            for idx, code in enumerate(eligible_codes, start=1):
                ams_csv = os.path.join(ams_dir, f"ams_24h_{code}.csv")
                if not os.path.isfile(ams_csv):
                    continue
                df_ams = pd.read_csv(ams_csv)
                vals = df_ams["Valor_Anual"].dropna().to_numpy(dtype=float)
                if len(vals) < 5:
                    continue
                afh = fit_ams_max_distributions(vals, bootstrap_n=150)
                station_afh[code] = afh
                bs = afh["best_summary"]
                qs = bs["quantiles"]
                top3 = ", ".join(
                    f"#{rk + 1} {row['distribution']} (KS={row['KS_stat']:.3f}, AD={row['AD_stat']:.3f})"
                    for rk, row in enumerate((afh.get("all_distributions") or [])[:3])
                )
                self.dlg.log_message(
                    f"  • {code} (n={afh['n_years']} a, media={afh['mean_24h_mm']:.1f} mm, "
                    f"DE={afh['std_24h_mm']:.1f} mm, máx={afh['max_24h_mm']:.1f} mm): "
                    f"Ganadora = {afh['best_distribution']} | Top 3: [{top3}] | "
                    f"P24h [mm]: Tr2={qs['2']:.1f}, Tr10={qs['10']:.1f}, Tr25={qs['25']:.1f}, "
                    f"Tr50={qs['50']:.1f}, Tr100={qs['100']:.1f}, Tr500={qs['500']:.1f}",
                    int(10 + 38 * idx / max(1, len(eligible_codes))),
                )

            if not station_afh:
                raise ValueError("No se pudo ajustar ninguna estación con las AMS 24 h guardadas.")

            # Pesos normalizados de las estaciones con AFH válido
            raw_weights = {
                c: float((st_meta_map.get(c) or {}).get("thiessen_weight", 0.0))
                for c in station_afh
            }
            if sum(raw_weights.values()) <= 0.0:
                raw_weights = {c: 1.0 / len(station_afh) for c in station_afh}
            tot_w = sum(raw_weights.values())
            norm_weights = {c: w / tot_w for c, w in raw_weights.items()}
            w_desc = ", ".join(
                f"{c}={norm_weights[c] * 100.0:.2f}%"
                for c in sorted(norm_weights, key=lambda k: norm_weights[k], reverse=True)
            )
            self.dlg.log_message(f"Pesos Thiessen normalizados ({len(norm_weights)} estaciones): {w_desc}")

            areal_afh = None
            isohyets_summary = None
            isohyets_by_tr: dict[str, dict] = {}
            fra = 1.0
            single_station_mode = (len(station_afh) == 1)
            iso_interp_method = "tps" if areal_method == "isohyets_tps" else "idw"
            can_interpolate = (not single_station_mode) and all(c in st_meta_map for c in station_afh)

            # 2. Espacialización + Generación de Isoyetas por Periodo de Retorno (solo si N >= 2)
            self.dlg.log_message("--- Paso 2/3: Espacialización areal, FRA e Isoyetas por Periodo de Retorno ---", 52)
            if single_station_mode:
                only_code = next(iter(station_afh.keys()))
                only_afh = station_afh[only_code]
                only_dist = only_afh["best_distribution"]
                fra = compute_areal_reduction_factor(area_km2, duration_hours=24.0, enabled=apply_fra)
                basin_quantiles = {
                    str(tr): round(float(only_afh["best_summary"]["quantiles"][str(tr)]) * fra, 3)
                    for tr in RETURN_PERIODS
                }
                approach_label = f"Estación única representativa ({only_code}, 100%) × FRA"
                areal_method_label = f"{only_dist} (Estación única {only_code}) × FRA"
                self.dlg.log_message(
                    f"Modo Estación Única ({only_code}): Thiessen e Isoyetas omitidos (requieren ≥ 2 estaciones). "
                    f"Cuantiles tomados de {only_dist} × FRA ({fra:.4f})."
                )
            elif approach == "approach_a":
                series_map = IdeamSeriesGateway.load_series_cache(self._series_cache_dir(slug))
                sub_series = {c: series_map[c] for c in station_afh if c in series_map}
                areal_daily = build_areal_daily_series(sub_series, norm_weights)
                mat_a, _ = build_monthly_matrix(areal_daily, mode="max", max_missing_days_per_month=10)
                valid_yrs = [int(yr) for yr, n_m in mat_a.isna().sum(axis=1).items() if int(n_m) <= 2]
                ams_a = extract_ams(mat_a.fillna(mat_a.median()), mode="max", valid_years=valid_yrs)
                mgbt_a = detect_low_outliers_mgbt(ams_a, alpha=0.10)
                areal_afh = fit_ams_max_distributions(
                    mgbt_a["ams_clean"]["Valor_Anual"].to_numpy(dtype=float), bootstrap_n=150
                )
                basin_quantiles = dict(areal_afh["best_summary"]["quantiles"])
                approach_label = "Enfoque A (Serie diaria areal concurrente)"
                areal_method_label = areal_afh["best_distribution"]
                self.dlg.log_message(
                    f"Enfoque A: AMS areal ({areal_afh['n_years']} años) → Ganadora = {areal_afh['best_distribution']} "
                    f"(KS={areal_afh['best_summary']['KS_stat']:.4f}, AD={areal_afh['best_summary']['AD_stat']:.4f})."
                )
            else:
                fra = compute_areal_reduction_factor(area_km2, duration_hours=24.0, enabled=apply_fra)
                self.dlg.log_message(
                    f"Factor de Reducción de Área (FRA WMO-168 / Leclerc-Schaake): FRA = {fra:.4f} "
                    f"(área cuenca = {area_km2:.2f} km²)."
                )
                basin_quantiles = {}

                if areal_method in ("isohyets_idw", "isohyets_tps") and can_interpolate:
                    for idx_tr, tr in enumerate(RETURN_PERIODS, start=1):
                        tr_s = str(tr)
                        pts_vals = [
                            (c, float(st_meta_map[c]["x_m"]), float(st_meta_map[c]["y_m"]),
                             float(station_afh[c]["best_summary"]["quantiles"][tr_s]))
                            for c in station_afh
                        ]
                        export_this = (tr in target_trs)
                        tr_dir = os.path.join(iso_dir, f"Tr_{tr}")
                        r_out = os.path.join(tr_dir, f"isoyetas_P24h_Tr{tr}.tif") if export_this else None
                        c_out = os.path.join(tr_dir, f"isoyetas_P24h_Tr{tr}.gpkg") if export_this else None
                        iso_res = interpolate_isohyets(
                            watershed_shp,
                            pts_vals,
                            method=iso_interp_method,
                            output_raster_path=r_out,
                            output_contours_gpkg=c_out,
                            reference_dem_path=ref_dem_path,
                        )
                        iso_res["tr"] = tr
                        p_design = round(iso_res["zonal_mean_mm"] * fra, 3)
                        basin_quantiles[tr_s] = p_design
                        if export_this:
                            isohyets_by_tr[tr_s] = iso_res
                        if tr == ref_iso_tr:
                            isohyets_summary = iso_res
                        self.dlg.log_message(
                            f"  • Isoyetas Tr={tr:3d} años ({iso_interp_method.upper()}): "
                            f"píxel={iso_res['cell_size_m']:.1f} m [{iso_res['ncols']}×{iso_res['nrows']} px, {iso_res['resolution_source']}] | "
                            f"min={iso_res['zonal_min_mm']:.1f}, media={iso_res['zonal_mean_mm']:.1f}, máx={iso_res['zonal_max_mm']:.1f} mm | "
                            f"Δcurvas={iso_res['contour_interval_mm']:.1f} mm | P24h×FRA={p_design:.2f} mm",
                            int(54 + 28 * idx_tr / len(RETURN_PERIODS)),
                        )
                    areal_method_label = f"Isoyetas ({iso_interp_method.upper()}) × FRA"
                else:
                    for tr in RETURN_PERIODS:
                        tr_s = str(tr)
                        p_thiessen = sum(
                            norm_weights[c] * float(station_afh[c]["best_summary"]["quantiles"][tr_s])
                            for c in station_afh
                        )
                        basin_quantiles[tr_s] = round(p_thiessen * fra, 3)
                    areal_method_label = "Thiessen × FRA"
                approach_label = "Enfoque B (AFH puntual + Espacialización + FRA)"

            # Generar capas cartográficas de Isoyetas por Tr también cuando se elige Thiessen o Enfoque A
            if not isohyets_by_tr and can_interpolate:
                for idx_tr, tr in enumerate(target_trs, start=1):
                    tr_s = str(tr)
                    pts_vals = [
                        (c, float(st_meta_map[c]["x_m"]), float(st_meta_map[c]["y_m"]),
                         float(station_afh[c]["best_summary"]["quantiles"][tr_s]))
                        for c in station_afh
                    ]
                    tr_dir = os.path.join(iso_dir, f"Tr_{tr}")
                    r_out = os.path.join(tr_dir, f"isoyetas_P24h_Tr{tr}.tif")
                    c_out = os.path.join(tr_dir, f"isoyetas_P24h_Tr{tr}.gpkg")
                    iso_res = interpolate_isohyets(
                        watershed_shp,
                        pts_vals,
                        method=iso_interp_method,
                        output_raster_path=r_out,
                        output_contours_gpkg=c_out,
                        reference_dem_path=ref_dem_path,
                    )
                    iso_res["tr"] = tr
                    isohyets_by_tr[tr_s] = iso_res
                    if tr == ref_iso_tr:
                        isohyets_summary = iso_res
                    self.dlg.log_message(
                        f"  • Capa Isoyetas Tr={tr:3d} años ({iso_interp_method.upper()}): "
                        f"píxel={iso_res['cell_size_m']:.1f} m [{iso_res['ncols']}×{iso_res['nrows']} px, {iso_res['resolution_source']}] | "
                        f"rango={iso_res['zonal_min_mm']:.1f}–{iso_res['zonal_max_mm']:.1f} mm, media={iso_res['zonal_mean_mm']:.1f} mm, "
                        f"Δcurvas={iso_res['contour_interval_mm']:.1f} mm",
                        int(58 + 24 * idx_tr / max(1, len(target_trs))),
                    )

            # 3. Generación Dual de Curvas IDF de la Cuenca
            self.dlg.log_message("--- Paso 3/3: Cuantiles P24h de diseño y Curvas IDF Duales ---", 86)
            q_line = ", ".join(f"Tr{tr}={basin_quantiles.get(str(tr), 0.0):.2f}" for tr in RETURN_PERIODS)
            self.dlg.log_message(f"Cuantiles P24h de cuenca [mm]: {q_line}")

            idf_campos_bell = idf_from_quantiles_campos_bell(basin_quantiles)
            invias_specs = [
                {
                    "code": c,
                    "name": (st_meta_map.get(c) or {}).get("name", ""),
                    "department": (st_meta_map.get(c) or {}).get("department", ""),
                    "mean_24h_mm": station_afh[c]["mean_24h_mm"],
                    "region_idf": (st_meta_map.get(c) or {}).get("region_idf"),
                    "weight": norm_weights[c],
                }
                for c in station_afh
            ]
            apply_fra_invias = bool(freq_inputs.get("apply_fra_invias", False))
            idf_invias = idf_invias_basin_weighted(
                invias_specs,
                area_km2=area_km2,
                apply_fra=apply_fra_invias,
            )

            pw1 = idf_campos_bell.get("power_law") or {}
            im1 = idf_campos_bell.get("intensities_mm_h") or {}
            if pw1.get("equation"):
                self.dlg.log_message(
                    f"IDF Método 1 (AFH + Campos 1978 / Bell 1969): {pw1['equation']} "
                    f"(R²={pw1.get('r2', 0.0):.5f}, RMSE={pw1.get('rmse_mm_h', 0.0):.2f} mm/h) | "
                    f"i(15m,Tr100)={im1.get('15', {}).get('100', 0.0):.1f} mm/h, "
                    f"i(60m,Tr100)={im1.get('60', {}).get('100', 0.0):.1f} mm/h, "
                    f"i(24h,Tr100)={im1.get('1440', {}).get('100', 0.0):.2f} mm/h"
                )
            if idf_invias and (idf_invias.get("power_law") or {}).get("equation"):
                pw2 = idf_invias["power_law"]
                im2 = idf_invias.get("intensities_mm_h") or {}
                regs = ", ".join(sorted({str(s.get("region_idf") or "—") for s in invias_specs}))
                self.dlg.log_message(
                    f"IDF Método 2 (INVIAS Regional [{regs}]): {pw2['equation']} "
                    f"(R²={pw2.get('r2', 0.0):.5f}, RMSE={pw2.get('rmse_mm_h', 0.0):.2f} mm/h) | "
                    f"i(15m,Tr100)={im2.get('15', {}).get('100', 0.0):.1f} mm/h, "
                    f"i(60m,Tr100)={im2.get('60', {}).get('100', 0.0):.1f} mm/h"
                )

            freq_payload = {
                "parameters": freq_inputs,
                "single_station_mode": single_station_mode,
                "approach_label": approach_label,
                "areal_method_label": areal_method_label,
                "area_km2": area_km2,
                "fra_applied": round(fra, 5),
                "weights_used": norm_weights,
                "basin_quantiles_24h_mm": basin_quantiles,
                "areal_afh": areal_afh,
                "station_afh": station_afh,
                "isohyets_summary": isohyets_summary,
                "isohyets_by_tr": isohyets_by_tr,
                "idf_campos_bell": idf_campos_bell,
                "idf_invias": idf_invias,
            }

            self.dlg.tab_hydrology.display_frequency_idf_results(freq_payload)
            st.save_results(slug, "hydrology_frequency_idf", freq_payload)
            st.update_basin(slug, hydrology_freq_idf_done=True)
            self._mark_step_and_notify(slug, 5, "Paso 5 (Frecuencias P24h / IDF)")

            if isohyets_by_tr:
                self._load_isohyets_group(slug, isohyets_by_tr, active_tr=ref_iso_tr)
                self.dlg.log_message(
                    f"Capas cartográficas cargadas en grupo 'Hidrometeorología IDEAM → Isoyetas P24h (mm)' "
                    f"con {len(isohyets_by_tr)} subgrupo(s) por Tr (visible por defecto: Tr = {ref_iso_tr} años)."
                )

            self.dlg.tabs.setCurrentWidget(self.dlg.tab_hydrology)
            self.dlg.tab_hydrology.subtabs.setCurrentWidget(self.dlg.tab_hydrology.subtab_freq_idf)
            self.dlg.log_message(
                f"Análisis de máximos e IDF completado | P24h(Tr=100) cuenca = "
                f"{basin_quantiles.get('100', 0.0):.2f} mm (FRA={fra:.4f}).",
                100,
            )
            self.iface.messageBar().pushSuccess(
                "HydroTorrens", "Frecuencias de máximos, Isoyetas y Curvas IDF generadas."
            )
        except Exception as err:
            error_msg = f"Error en análisis de máximos e IDF: {err}"
            self.dlg.log_message(error_msg)
            QgsMessageLog.logMessage(error_msg, "HydroTorrens", Qgis.MessageLevel.Critical)
            QMessageBox.warning(self.dlg, "HydroTorrens", error_msg)
        finally:
            self._set_busy(False)
            self.dlg.set_processing_state(False)
            self._refresh_ready_flags()

    def _collect_map_context(self):
        """Reúne las rutas reales de capas del estudio activo para los mapas de reporte."""
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug and st.basin_ready(slug)):
            return None

        basin = st.basin(slug) or {}
        bdir = st.basin_dir(slug, create=False)

        def _first_existing(*candidates):
            for c in candidates:
                if c and os.path.isfile(c):
                    return c
            return None

        lc_shp = _first_existing(
            st.basin_path(slug, "land_cover_shp"),
            os.path.join(bdir, "cobertura_editada_clc.shp"),
            os.path.join(bdir, "cobertura_propia_clc.shp"),
            os.path.join(bdir, "cobertura_cuenca.shp"),
        )
        iso_dir = os.path.join(bdir, "hidrologia", "isoyetas")
        iso_tr100_tif = _first_existing(
            os.path.join(iso_dir, "Tr_100", "isoyetas_P24h_Tr100.tif"),
            os.path.join(iso_dir, "Tr100", "isoyetas_P24h_Tr100.tif"),
            os.path.join(iso_dir, "isoyetas_P24h_Tr100.tif"),
        )
        iso_tr100_gpkg = _first_existing(
            os.path.join(iso_dir, "Tr_100", "isoyetas_P24h_Tr100.gpkg"),
            os.path.join(iso_dir, "Tr100", "isoyetas_P24h_Tr100.gpkg"),
            os.path.join(iso_dir, "isoyetas_P24h_Tr100.gpkg"),
        )

        sd_topo = st.load_results(slug, "semidist_topology") or {}
        sd_dir = os.path.join(bdir, "semidistribuido")
        return {
            "basin_name": basin.get("name", slug),
            "slug": slug,
            "watershed_shp": st.basin_path(slug, "watershed_shp"),
            "pour_shp": st.basin_path(slug, "pour_shp"),
            "relief_tif": st.network_path("relief"),
            "filled_dem_tif": st.network_path("filled_dem"),
            "slope_clipped_tif": st.basin_path(slug, "slope_clipped_tif"),
            "slope_pct_tif": st.network_path("slope_pct"),
            "drainage_clipped_shp": _first_existing(os.path.join(bdir, "red_drenaje_cuenca.shp")),
            "drainage_shp": st.network_path("segments"),
            "main_channel_shp": _first_existing(os.path.join(bdir, "cauce_principal.shp")),
            "land_cover_shp": lc_shp,
            "runoff_c_shp": _first_existing(
                st.basin_path(slug, "runoff_c_shp"),
                os.path.join(bdir, "coeficiente_escorrentia_c.shp"),
            ),
            "roughness_shp": _first_existing(
                st.basin_path(slug, "roughness_shp"),
                os.path.join(bdir, "rugosidad_manning.shp"),
            ),
            "subbasins_shp": _first_existing(
                st.basin_path(slug, "subbasins_shp"),
                sd_topo.get("subbasins_shp"),
                os.path.join(sd_dir, "subcuencas_hechms.shp"),
            ),
            "reaches_shp": _first_existing(
                st.basin_path(slug, "reaches_shp"),
                sd_topo.get("reaches_shp"),
                os.path.join(sd_dir, "tramos_hechms.shp"),
            ),
            "subbasins_summary": sd_topo.get("subbasins") or None,
            "stations_final_gpkg": st.basin_path(slug, "stations_final_gpkg"),
            "stations_gpkg": st.basin_path(slug, "stations_gpkg"),
            "thiessen_final_gpkg": st.basin_path(slug, "thiessen_final_gpkg"),
            "thiessen_gpkg": st.basin_path(slug, "thiessen_gpkg"),
            "isohyets_tr100_tif": iso_tr100_tif,
            "isohyets_tr100_gpkg": iso_tr100_gpkg,
            "rational_outlet_shp": st.basin_path(slug, "rational_outlet_shp"),
        }

    def execute_export_hydrology_html(self, output_html_path: str):
        """Genera y guarda el reporte HTML técnico-científico autocontenido."""
        import pandas as pd

        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug):
            return

        basin = st.basin(slug) or {}
        basin_name = basin.get("name", slug)
        stations_payload = st.load_results(slug, "stations_influence")
        qc_payload = st.load_results(slug, "hydrology_qc")
        freq_payload = st.load_results(slug, "hydrology_frequency_idf")

        # Cargar series AMS 24 h por estación desde hidrologia/ams/ para tablas y gráficos individuales
        ams_by_station: dict[str, list[dict]] = {}
        ams_dir = os.path.join(st.basin_dir(slug, create=False), "hidrologia", "ams")
        if os.path.isdir(ams_dir):
            for fname in sorted(os.listdir(ams_dir)):
                if fname.startswith("ams_24h_") and fname.endswith(".csv"):
                    code = fname[len("ams_24h_") : -len(".csv")]
                    try:
                        df_a = pd.read_csv(os.path.join(ams_dir, fname))
                        if "Año" in df_a.columns and "Valor_Anual" in df_a.columns:
                            ams_by_station[code] = [
                                {"year": int(r["Año"]), "value_mm": round(float(r["Valor_Anual"]), 2)}
                                for _, r in df_a.dropna(subset=["Año", "Valor_Anual"]).sort_values("Año").iterrows()
                            ]
                    except Exception as exc:
                        _LOGGER.debug("Serie AMS anual omitida al construir reporte: %s", exc)
                        continue

        try:
            map_figures = None
            ctx = self._collect_map_context()
            prefs = get_saved_map_prefs()
            if ctx and prefs.get("include_maps", True):
                plates_dir = (
                    os.path.join(os.path.dirname(output_html_path), "mapas")
                    if prefs.get("export_400dpi", True)
                    else None
                )
                map_figures = ReportMapGenerator.build_hydrology_maps(
                    ctx,
                    stations_payload=stations_payload,
                    freq_payload=freq_payload,
                    style_key=prefs["style"],
                    plates_dir=plates_dir,
                    export_400dpi=prefs.get("export_400dpi", True),
                    log_callback=self.dlg.log_message,
                )

            sd_topo_h = st.load_results(slug, "semidist_topology") or {}
            saved = HydrologyReportBuilder.write_report(
                output_html_path,
                basin_name=basin_name,
                stations_payload=stations_payload,
                qc_payload=qc_payload,
                freq_payload=freq_payload,
                ams_by_station=ams_by_station or None,
                map_figures=map_figures,
                subbasins_summary=sd_topo_h.get("subbasins") or None,
            )
            extra = ""
            if map_figures and any(m.get("png_400") for m in map_figures.values()):
                extra = f"\n\nLáminas 400 DPI (PNG/PDF) guardadas en:\n{os.path.join(os.path.dirname(output_html_path), 'mapas')}"
            self.dlg.log_message(f"Reporte hidrológico HTML generado en: {saved}", 100)
            QMessageBox.information(
                self.dlg, "HydroTorrens", f"Reporte hidrológico HTML exportado a:\n{saved}{extra}"
            )
        except Exception as err:
            error_msg = f"No se pudo generar el reporte HTML: {err}"
            self.dlg.log_message(error_msg)
            QMessageBox.warning(self.dlg, "HydroTorrens", error_msg)

    def on_export_reports_requested(self):
        """Abre el selector unificado de informes HTML5 y genera en bloque los seleccionados."""
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug and st.basin_ready(slug)):
            QMessageBox.information(
                self.dlg,
                "HydroTorrens",
                "Primero delimita una cuenca y ejecuta al menos uno de los Pasos 3 a 6 para generar informes HTML.",
            )
            return

        basin = st.basin(slug) or {}
        basin_name = basin.get("name") or slug
        land = st.load_results(slug, "land_cover") or {}
        morph = st.load_results(slug, "morphometrics") or {}
        stations_p = st.load_results(slug, "stations_influence")
        qc_p = st.load_results(slug, "hydrology_qc")
        freq_p = st.load_results(slug, "hydrology_frequency_idf")
        rat_p = st.load_results(slug, "rational_method") or {}
        cal_p = st.load_results(slug, "flow_calibration") or {}

        prog_cur = st.detect_progress(slug)
        availability = {
            "land_cover": bool(land.get("stats")),
            "morphometrics": bool(morph.get("basic")),
            "hydrology": bool(stations_p or qc_p or freq_p),
            "rational": bool(rat_p.get("primary_rows")),
            "has_calibration": bool(cal_p.get("enabled") and cal_p.get("observed_quantiles_m3s")),
            "stale_steps": prog_cur.get("stale_steps") or {},
        }
        if not any(availability[k] for k in ("land_cover", "morphometrics", "hydrology", "rational")):
            QMessageBox.information(
                self.dlg,
                "HydroTorrens",
                "Aún no hay resultados listos para exportar (completa al menos el Paso 3 o el Paso 4).",
            )
            return

        default_out = st.basin_dir(slug, create=True)
        dlg = ExportReportsDialog(
            basin_name=basin_name,
            availability=availability,
            default_output_dir=default_out,
            parent=self.dlg,
        )
        if not dlg.exec():
            return

        opts = dlg.selected_options()
        selected_keys = opts["reports"]
        out_dir = opts["output_dir"] or default_out
        if not selected_keys:
            return

        os.makedirs(out_dir, exist_ok=True)
        # Sincronizar botón de estilo de mapas en BasinBar si el usuario lo cambió en el diálogo
        self.bar.sync_language_button()

        include_maps = bool(opts["include_maps"])
        export_400 = bool(opts["export_400dpi"])
        style_key = str(opts["style_key"])
        plates_dir = os.path.join(out_dir, "mapas") if (include_maps and export_400) else None

        ctx = self._collect_map_context()
        sd_topo = st.load_results(slug, "semidist_topology") or {}
        subbasins_summary = sd_topo.get("subbasins") or None
        spec_by_key = {s["key"]: s for s in REPORT_SPECS}

        generated: list[str] = []
        errors: list[str] = []
        total_sel = len(selected_keys)

        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            self.dlg.log_message(
                f"=== EXPORTACIÓN UNIFICADA DE INFORMES HTML ({total_sel} seleccionado(s)) ===", 5
            )

            for idx, rkey in enumerate(selected_keys, 1):
                fname = spec_by_key[rkey]["filename"]
                out_path = os.path.join(out_dir, fname)
                pct_base = int(10 + 85 * (idx - 1) / max(total_sel, 1))
                try:
                    if rkey == "land_cover":
                        self.dlg.log_message(f"[{idx}/{total_sel}] Generando {fname}…", pct_base)
                        maps_lc = (
                            ReportMapGenerator.build_land_cover_maps(
                                ctx,
                                land,
                                style_key=style_key,
                                plates_dir=plates_dir,
                                export_400dpi=export_400,
                                log_callback=self.dlg.log_message,
                            )
                            if (ctx and include_maps)
                            else None
                        )
                        LandCoverReportBuilder.write_report(
                            out_path,
                            basin_name=basin_name,
                            stats=land.get("stats") or [],
                            source_label=land.get("source_label") or "CORINE Land Cover",
                            clc_level_label=land.get("clc_level_label") or "Nivel 3",
                            osm_counts=land.get("osm_counts"),
                            cn_summary=land.get("cn_summary"),
                            runoff_c_summary=land.get("runoff_c_summary"),
                            roughness_summary=land.get("roughness_summary"),
                            subbasins_summary=subbasins_summary,
                            map_figures=maps_lc,
                        )
                        generated.append(out_path)

                    elif rkey == "morphometrics":
                        self.dlg.log_message(f"[{idx}/{total_sel}] Generando {fname}…", pct_base)
                        maps_mo = (
                            ReportMapGenerator.build_morphometrics_maps(
                                ctx,
                                morph,
                                style_key=style_key,
                                plates_dir=plates_dir,
                                export_400dpi=export_400,
                                log_callback=self.dlg.log_message,
                            )
                            if (ctx and include_maps)
                            else None
                        )
                        MorphometricsReportBuilder.write_report(
                            out_path,
                            morph,
                            basin_name=basin_name,
                            map_figures=maps_mo,
                            subbasins_summary=subbasins_summary,
                        )
                        generated.append(out_path)

                    elif rkey == "hydrology":
                        import pandas as pd

                        self.dlg.log_message(f"[{idx}/{total_sel}] Generando {fname}…", pct_base)
                        ams_by_station: dict[str, list[dict]] = {}
                        ams_dir = os.path.join(st.basin_dir(slug, create=False), "hidrologia", "ams")
                        if os.path.isdir(ams_dir):
                            for fn_a in sorted(os.listdir(ams_dir)):
                                if fn_a.startswith("ams_24h_") and fn_a.endswith(".csv"):
                                    code = fn_a[len("ams_24h_") : -len(".csv")]
                                    try:
                                        df_a = pd.read_csv(os.path.join(ams_dir, fn_a))
                                        if "Año" in df_a.columns and "Valor_Anual" in df_a.columns:
                                            ams_by_station[code] = [
                                                {"year": int(r["Año"]), "value_mm": round(float(r["Valor_Anual"]), 2)}
                                                for _, r in df_a.dropna(subset=["Año", "Valor_Anual"]).sort_values("Año").iterrows()
                                            ]
                                    except (OSError, ValueError, KeyError) as exc:
                                        _LOGGER.debug("Serie AMS omitida en exportacion por lotes: %s", exc)
                        maps_hy = (
                            ReportMapGenerator.build_hydrology_maps(
                                ctx,
                                stations_payload=stations_p,
                                freq_payload=freq_p,
                                style_key=style_key,
                                plates_dir=plates_dir,
                                export_400dpi=export_400,
                                log_callback=self.dlg.log_message,
                            )
                            if (ctx and include_maps)
                            else None
                        )
                        HydrologyReportBuilder.write_report(
                            out_path,
                            basin_name=basin_name,
                            stations_payload=stations_p,
                            qc_payload=qc_p,
                            freq_payload=freq_p,
                            ams_by_station=ams_by_station or None,
                            map_figures=maps_hy,
                            subbasins_summary=subbasins_summary,
                        )
                        generated.append(out_path)

                    elif rkey == "rational":
                        self.dlg.log_message(f"[{idx}/{total_sel}] Generando {fname}…", pct_base)
                        rat_for_report = dict(rat_p)
                        if cal_p.get("enabled") and cal_p.get("observed_quantiles_m3s"):
                            rat_for_report["flow_calibration"] = cal_p
                        maps_ra = (
                            ReportMapGenerator.build_rational_maps(
                                ctx,
                                rat_for_report,
                                style_key=style_key,
                                plates_dir=plates_dir,
                                export_400dpi=export_400,
                                log_callback=self.dlg.log_message,
                            )
                            if (ctx and include_maps)
                            else None
                        )
                        RationalReportBuilder.write_report(
                            out_path,
                            rat_for_report,
                            basin_name=basin_name,
                            map_figures=maps_ra,
                        )
                        generated.append(out_path)
                except Exception as err_r:
                    errors.append(f"{fname}: {err_r}")
                    self.dlg.log_message(f"⚠️ Error al generar {fname}: {err_r}")

            self.dlg.log_message(
                f"✅ Exportación finalizada: {len(generated)} informe(s) en {out_dir}.", 100
            )
            summary_lines = [f"• {os.path.basename(p)}" for p in generated]
            if plates_dir and os.path.isdir(plates_dir):
                summary_lines.append(f"\nLáminas 400 DPI (PNG/PDF): {plates_dir}")
            if errors:
                summary_lines.append("\nErrores:\n" + "\n".join(f"• {e}" for e in errors))

            msg = (
                f"Se generaron {len(generated)} informe(s) HTML5 en:\n{out_dir}\n\n"
                + "\n".join(summary_lines)
                + "\n\n¿Deseas abrir la carpeta de salida ahora?"
            )
            ans = QMessageBox.question(self.dlg, "HydroTorrens", msg, _YES | _NO, _YES)
            if ans == _YES:
                QDesktopServices.openUrl(QUrl.fromLocalFile(out_dir))
        finally:
            self._set_busy(False)
            self.dlg.set_processing_state(False)

    # -------------------------------------------------------------------
    # FLUJO 6: CAUDAL PICO POR EL MÉTODO RACIONAL
    # -------------------------------------------------------------------
    def execute_rational_processing(self):
        """Calcula Q(Tr) = C(Tr)·i(Tc,Tr)·A / 3.6, carga capa puntual en QGIS y actualiza Pestaña 6."""
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug and st.basin_ready(slug)):
            QMessageBox.warning(
                self.dlg, "HydroTorrens",
                "Primero debes delimitar una cuenca en el Paso 2 y calcular sus curvas IDF en el Paso 5."
            )
            return

        basin = st.basin(slug) or {}
        basin_name = basin.get("name") or slug
        morph = st.load_results(slug, "morphometrics") or {}
        land = st.load_results(slug, "land_cover") or {}
        freq = st.load_results(slug, "hydrology_frequency_idf") or {}

        if not (freq.get("idf_campos_bell") or freq.get("idf_invias") or freq.get("basin_quantiles_24h_mm")):
            QMessageBox.warning(
                self.dlg, "HydroTorrens",
                "No se encontraron curvas IDF para esta cuenca.\n"
                "Completa el Paso 5.3 (Análisis de Frecuencias e IDF) antes de ejecutar el Paso 6."
            )
            return

        area_km2 = (morph.get("basic") or {}).get("area_km2") or freq.get("area_km2")
        if not area_km2:
            wshp = st.basin_path(slug, "watershed_shp")
            vlyr = QgsVectorLayer(wshp, "tmp_area", "ogr")
            if vlyr.isValid():
                area_m2 = sum(f.geometry().area() for f in vlyr.getFeatures() if f.hasGeometry())
                area_km2 = area_m2 / 1_000_000.0
        if not area_km2 or float(area_km2) <= 0.0:
            QMessageBox.warning(self.dlg, "HydroTorrens", "No se pudo determinar el área de la cuenca.")
            return

        inputs = self.dlg.tab_rational.get_inputs()
        tc_min = float(inputs["tc_min"])
        tc_note = inputs.get("tc_note", "")
        mean_slope_pct = float(inputs.get("mean_slope_pct") or 0.0) or None
        c_mode = inputs.get("c_mode", "suarez_step4")
        c_manual = float(inputs.get("c_manual", 0.45))
        primary_idf = inputs.get("primary_idf_method", "campos_bell")

        runoff_c_payload = land.get("runoff_c_summary") or {}
        if c_mode == "suarez_step4":
            if not (runoff_c_payload.get("enabled") and runoff_c_payload.get("weighted_c_by_tr")):
                QMessageBox.warning(
                    self.dlg, "HydroTorrens",
                    "No hay coeficientes de escorrentía C (Suárez, 2001) calculados en el Paso 4.\n"
                    "Ejecuta el Paso 4 con la casilla «Calcular Coeficiente de Escorrentía C» activa, "
                    "o cambia el selector a «Valor C constante manual»."
                )
                return
            c_by_tr = dict(runoff_c_payload["weighted_c_by_tr"])
            c_source_label = runoff_c_payload.get("method", "Suárez (2001) — cruce CLC × Pendiente")
        else:
            c_by_tr = {str(int(tr)): round(c_manual, 4) for tr in RETURN_PERIODS}
            c_source_label = f"Valor C constante manual ({c_manual:.3f})"
            runoff_c_payload = None

        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            self.dlg.log_message(
                f"=== CALCULANDO CAUDAL RACIONAL «{basin_name}» (A={float(area_km2):.4f} km², Tc={tc_min:.2f} min) ===",
                10,
            )

            result = RationalMethodEngine.compute(
                area_km2=float(area_km2),
                tc_min=tc_min,
                tc_note=tc_note,
                c_by_tr=c_by_tr,
                c_source_label=c_source_label,
                freq_payload=freq,
                primary_idf_method=primary_idf,
                mean_slope_pct=mean_slope_pct,
                morpho_payload=morph,
                runoff_c_payload=runoff_c_payload,
            )

            # Hidrogramas Unitarios Sintéticos (Bloques Alternos + SCS-CN + SCS / Snyder / Clark)
            if inputs.get("enable_uh", True):
                idf_for_uh = (
                    freq.get("idf_invias")
                    if (primary_idf == "invias" and freq.get("idf_invias"))
                    else (freq.get("idf_campos_bell") or freq.get("idf_invias"))
                )
                if idf_for_uh:
                    self.dlg.log_message(
                        f"Calculando Hidrogramas Unitarios Sintéticos (SCS PRF={inputs.get('uh_prf', 484)}, "
                        f"Snyder, Clark; CN={inputs.get('uh_cn', 72):.1f}, {inputs.get('uh_amc', 'AMC-II')})...",
                        55,
                    )
                    uh_res = UnitHydrographEngine.compute_suite(
                        area_km2=float(area_km2),
                        tc_min=tc_min,
                        cn_amc2=float(inputs.get("uh_cn", 72.0)),
                        idf_curve=idf_for_uh,
                        morpho_payload=morph,
                        amc=str(inputs.get("uh_amc", "AMC-II")),
                        ia_ratio=float(inputs.get("uh_ia_ratio", 0.20)),
                        prf=int(inputs.get("uh_prf", 484)),
                        snyder_ct=float(inputs.get("uh_snyder_ct", 1.65)),
                        snyder_cp=float(inputs.get("uh_snyder_cp", 0.62)),
                        clark_r_min=inputs.get("uh_clark_r_min"),
                        storm_duration_min=inputs.get("uh_storm_duration_min"),
                        mixed_config=inputs.get("mixed_config"),
                    )
                    result["unit_hydrographs"] = uh_res
                    result["recommendation"] = uh_res.get("recommendation")
                    clk_src = ((uh_res.get("unit_hydrographs") or {}).get("clark_uh") or {}).get("time_area_source", "")
                    pk100 = next((r for r in uh_res["peak_rows"] if r["tr"] == 100), None)
                    if pk100:
                        mix_note = ""
                        mix_block = uh_res.get("mixed_composite") or {}
                        if mix_block.get("enabled"):
                            mpk100 = next((r for r in (mix_block.get("peak_rows") or []) if r["tr"] == 100), None)
                            if mpk100:
                                mix_note = (
                                    f" | Mixto Compuesto: {mpk100['q_composite_m3s']:.2f} m³/s"
                                    + (" (Bimodal)" if mpk100.get("is_bimodal") else "")
                                )
                        self.dlg.log_message(
                            f"Hidrogramas Unitarios Tr=100 a | Clark ({clk_src}): {pk100['q_clark_m3s']:.2f} m³/s | "
                            f"Snyder: {pk100['q_snyder_m3s']:.2f} m³/s | SCS: {pk100['q_scs_m3s']:.2f} m³/s | "
                            f"Vol={pk100['volume_hm3']:.3f} hm³{mix_note}",
                            80,
                        )

            # Diagnóstico cuantitativo de discretización / subdivisión de cuenca
            p10_diag = result.get("p10_24h_mm") or (freq.get("basin_quantiles_24h_mm") or {}).get("10")
            subdiv_diag = SubdivisionDiagnosticEngine.evaluate(
                area_km2=float(area_km2),
                morpho_payload=morph,
                land_cover_payload=land,
                cn_summary=land.get("cn_summary"),
                freq_payload=freq,
                p10_24h_mm=float(p10_diag) if p10_diag is not None else None,
            )
            result["subdivision_diagnostic"] = subdiv_diag
            if subdiv_diag.get("enabled"):
                self.dlg.log_message(
                    f"Diagnóstico de subdivisión ({subdiv_diag['score']}/{subdiv_diag['max_score']}): "
                    f"{subdiv_diag['verdict_label']} — {subdiv_diag['suggested_subbasins']}.",
                    82,
                )

            # Modo Semi-distribuido (Estilo HEC-HMS Ligero — si está activado y delimitado)
            if inputs.get("enable_semidist") and inputs.get("sd_topology"):
                idf_for_sd = (
                    (freq.get("idf_invias") or freq.get("idf_campos_bell"))
                    if primary_idf == "invias"
                    else (freq.get("idf_campos_bell") or freq.get("idf_invias"))
                )
                if idf_for_sd:
                    lumped_ref = {}
                    lumped_ref_label = "HU Agregado"
                    uh_block = result.get("unit_hydrographs") or {}
                    if uh_block.get("enabled"):
                        dsel = uh_block.get("design_selection") or {}
                        sel_rows = dsel.get("selected_rows") or []
                        if sel_rows:
                            lumped_ref_label = str(dsel.get("selected_short_label") or "HU Seleccionado")
                            for sr in sel_rows:
                                lumped_ref[str(sr["tr"])] = float(sr.get("q_selected_m3s") or 0.0)
                        else:
                            lumped_ref_label = "HU SCS"
                            for row_u in (uh_block.get("peak_rows") or []):
                                lumped_ref[str(row_u["tr"])] = float(row_u.get("q_scs_m3s") or row_u.get("q_clark_m3s") or 0.0)
                    sd_topo_run = inputs["sd_topology"]
                    # Salvaguarda automática: si Paso 3 cambió (HSG / condición hidrológica) respecto a la
                    # topología semi-distribuida guardada y el usuario no editó CN manualmente, resincronizar.
                    if sd_topo_run and (sd_topo_run.get("subbasins") or []) and not sd_topo_run.get("user_edited_cn"):
                        step3_cn = float(((land.get("cn_summary") or {}).get("cn_amc2")) or 0.0)
                        if step3_cn > 0.0:
                            sbs_chk = sd_topo_run["subbasins"]
                            a_tot_chk = max(1e-6, sum(float(s.get("area_km2") or 0.0) for s in sbs_chk))
                            cn_sd_avg = sum(float(s.get("area_km2") or 0.0) * float(s.get("cn_amc2") or 0.0) for s in sbs_chk) / a_tot_chk
                            if abs(cn_sd_avg - step3_cn) > 1.5:
                                cn_map_chk = {
                                    str(s.get("code")): float(s["cn"])
                                    for s in (land.get("stats") or [])
                                    if s.get("code") and s.get("cn") is not None
                                }
                                sd_topo_run, sd_refreshed = SemiDistributedEngine.refresh_topology_from_step3(
                                    sd_topo_run,
                                    land_cover_shp=st.basin_path(slug, "land_cover_shp"),
                                    cn_by_code=cn_map_chk,
                                    default_cn=step3_cn,
                                    roughness_shp=st.basin_path(slug, "roughness_shp"),
                                    log_callback=self.dlg.log_message,
                                )
                                if sd_refreshed:
                                    st.save_results(slug, "semidist_topology", sd_topo_run)
                                    self.dlg.tab_rational.set_semidist_topology(sd_topo_run)
                    self.dlg.log_message(
                        "Ejecutando simulación Semi-distribuida DAG (Muskingum-Cunge / Lag)...", 86
                    )
                    sd_res = SemiDistributedEngine.run_simulation(
                        topology=sd_topo_run,
                        idf_curve=idf_for_sd,
                        amc=str(inputs.get("uh_amc", "AMC-II")),
                        ia_ratio=float(inputs.get("uh_ia_ratio", 0.20)),
                        uh_method=str(inputs.get("sd_uh_method", "auto")),
                        prf=int(inputs.get("uh_prf", 484)),
                        snyder_ct=float(inputs.get("uh_snyder_ct", 1.65)),
                        snyder_cp=float(inputs.get("uh_snyder_cp", 0.62)),
                        storm_duration_min=inputs.get("uh_storm_duration_min"),
                        lumped_peaks_by_tr=lumped_ref,
                    )
                    sd_res["lumped_ref_label"] = lumped_ref_label
                    result["semi_distributed"] = sd_res
                    sd100 = next((r for r in (sd_res.get("peak_rows") or []) if r["tr"] == 100), None)
                    if sd100:
                        d_str = (
                            f" ({sd100['delta_vs_lumped_pct']:+.1f}% vs. agregado)"
                            if sd100.get("delta_vs_lumped_pct") is not None
                            else ""
                        )
                        self.dlg.log_message(
                            f"Semi-distribuido ({sd_res['n_subbasins']} subc.) Tr=100 a: "
                            f"Qp = {sd100['q_semi_m3s']:.2f} m³/s{d_str}, Vol = {sd100['volume_hm3']:.3f} hm³.",
                            90,
                        )
                    if sd_res.get("floodplain_warning"):
                        self.dlg.log_message(f"⚠️ Planicie / tránsito: {sd_res['floodplain_warning']}", 92)

            # Guardar resultados y actualizar interfaz ANTES de escribir la capa SHP puntual
            # (un bloqueo temporal de Windows/Google Drive sobre el .shp nunca debe descartar el cálculo).
            self.dlg.tab_rational.display_results(result)
            self.dlg.tab_calibration.set_step6_context(result)
            st.save_results(slug, "rational_method", result)

            # Capa puntual de caudales en el punto de salida de la cuenca
            pour_shp = st.basin_path(slug, "pour_shp")
            work_dir = st.basin_dir(slug, create=True)
            outlet_shp = os.path.join(work_dir, "caudal_racional_salida.shp")
            written_outlet_shp = outlet_shp
            self._remove_tagged_layers("rational", slug)
            gc.collect()

            if pour_shp and os.path.isfile(pour_shp):
                try:
                    written_outlet_shp = RationalMethodEngine.write_outlet_discharge_shapefile(
                        pour_point_shp_path=pour_shp,
                        output_shp_path=outlet_shp,
                        rational_result=result,
                        basin_name=basin_name,
                    )
                    outlet_layer = QgsVectorLayer(written_outlet_shp, f"Caudales_Punto_Salida_{slug}", "ogr")
                    if outlet_layer.isValid():
                        HydrologySymbology.style_rational_outlet(outlet_layer, log_callback=self.dlg.log_message)
                        project = QgsProject.instance()
                        project.addMapLayer(outlet_layer, False)
                        self._tag(outlet_layer, "rational", slug)
                        basin_group = self._basin_group(slug)
                        rat_group = (
                            basin_group.findGroup("💧 Caudal Racional")
                            or basin_group.addGroup("💧 Caudal Racional")
                        )
                        rat_group.addLayer(outlet_layer)
                        rat_group.setExpanded(True)
                except (OSError, RuntimeError, ValueError) as shp_err:
                    self.dlg.log_message(
                        f"⚠️ Resultados guardados, pero no se pudo actualizar la capa puntual '{os.path.basename(outlet_shp)}' "
                        f"(archivo bloqueado por Windows/Google Drive): {shp_err}"
                    )

            st.update_basin(
                slug,
                rational_done=True,
                rational_outlet_shp=st.rel(written_outlet_shp) if os.path.isfile(written_outlet_shp) else None,
            )
            self._mark_step_and_notify(slug, 6, "Paso 6 (Caudales de Diseño)")

            q10 = (result.get("q_by_tr_primary") or {}).get("10", 0.0)
            q100 = (result.get("q_by_tr_primary") or {}).get("100", 0.0)
            self.dlg.log_message(
                f"✅ Caudal Racional calculado | Q10 = {q10:.3f} m³/s | Q100 = {q100:.3f} m³/s "
                f"({result['domain_check']['label']}).",
                100,
            )
            self.iface.messageBar().pushSuccess(
                "HydroTorrens", f"Caudal Racional listo: Q100 = {q100:.3f} m³/s."
            )
        except Exception as err:
            error_msg = f"❌ Error al calcular Caudal Racional: {err}"
            self.dlg.log_message(error_msg)
            QgsMessageLog.logMessage(error_msg, "HydroTorrens", Qgis.MessageLevel.Critical)
            QMessageBox.warning(self.dlg, "HydroTorrens", error_msg)
        finally:
            self._set_busy(False)
            self.dlg.set_processing_state(False)
            self._refresh_ready_flags()

    def on_semidist_topology_edited(self, topology: dict):
        """Persiste en estudio.json los cambios manuales en subcuencas o tramos."""
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug):
            return
        try:
            topo_copy = dict(topology)
            topo_copy["user_edited_cn"] = True
            st.save_results(slug, "semidist_topology", topo_copy)
            self._save_state()
        except (OSError, TypeError, ValueError) as err:
            self.dlg.log_message(f"⚠️ No se pudo guardar topología semi-distribuida: {err}")

    def execute_delineate_subbasins(self, cfg: dict):
        """Particiona la cuenca en subcuencas + tramos (DAG) y carga las capas en QGIS."""
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug and st.basin_ready(slug)):
            return

        work_dir = st.basin_dir(slug, create=True)
        dem_cuenca = os.path.join(work_dir, "dem_cuenca.tif")
        if not os.path.isfile(dem_cuenca):
            QMessageBox.warning(
                self.dlg,
                "HydroTorrens",
                "No se encontró 'dem_cuenca.tif'. Ejecuta el Paso 2 (Delimitación de Cuenca) primero.",
            )
            return

        basin = st.basin(slug) or {}
        land = st.load_results(slug, "land_cover") or {}
        freq = st.load_results(slug, "hydrology_frequency_idf") or {}
        cn_s = land.get("cn_summary") or {}
        cn_by_code = {
            str(s.get("code")): float(s["cn"])
            for s in (land.get("stats") or [])
            if s.get("code") and s.get("cn") is not None
        }
        default_cn = float(cn_s.get("cn_amc2") or 72.0)

        outlet_xy = None
        if basin.get("pour_x") is not None and basin.get("pour_y") is not None:
            outlet_xy = (float(basin["pour_x"]), float(basin["pour_y"]))

        station_quantiles_by_tr = {}
        station_p10_map = {}
        for st_code, info in (freq.get("station_afh") or {}).items():
            bs = (info or {}).get("best_summary") or {}
            qmap = bs.get("quantiles") or (info or {}).get("quantiles_mm") or {}
            clean_q = {str(int(float(k))): float(v) for k, v in qmap.items() if v is not None}
            if clean_q:
                station_quantiles_by_tr[str(st_code).strip()] = clean_q
                if "10" in clean_q:
                    station_p10_map[str(st_code).strip()] = clean_q["10"]
        basin_quantiles_by_tr = {
            str(int(float(k))): float(v)
            for k, v in (freq.get("basin_quantiles_24h_mm") or {}).items()
            if v is not None
        }
        basin_p10 = basin_quantiles_by_tr.get("10")

        # Priorizar Thiessen depurado post-QC; recolectar rásters de isoyetas si existen (N >= 3)
        thiessen_gpkg = st.basin_path(slug, "thiessen_final_gpkg") or st.basin_path(slug, "thiessen_gpkg")
        isohyet_rasters_by_tr = {}
        for tr_k, iso_info in (freq.get("isohyets_by_tr") or {}).items():
            rp = (iso_info or {}).get("raster_path")
            if rp and os.path.isfile(rp):
                isohyet_rasters_by_tr[str(int(float(tr_k)))] = rp
        iso_dir_disk = os.path.join(work_dir, "hidrologia", "isoyetas")
        if os.path.isdir(iso_dir_disk):
            for tr_val in (2, 5, 10, 25, 50, 100, 200, 500):
                tr_k = str(tr_val)
                if tr_k not in isohyet_rasters_by_tr:
                    cand_tif = os.path.join(iso_dir_disk, f"Tr_{tr_val}", f"isoyetas_P24h_Tr{tr_val}.tif")
                    if os.path.isfile(cand_tif):
                        isohyet_rasters_by_tr[tr_k] = cand_tif

        sd_dir = os.path.join(work_dir, "semidistribuido")
        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            self._remove_tagged_layers("semidist", slug)

            topo = SemiDistributedEngine.delineate_subbasins(
                dem_basin_tif=dem_cuenca,
                output_dir=sd_dir,
                mode=str(cfg.get("mode") or "auto"),
                target_subbasins=int(cfg.get("target_subbasins") or 4),
                user_points_xy=cfg.get("user_points_xy"),
                outlet_xy=outlet_xy,
                land_cover_shp=st.basin_path(slug, "land_cover_shp"),
                cn_by_code=cn_by_code,
                default_cn=default_cn,
                roughness_shp=st.basin_path(slug, "roughness_shp"),
                thiessen_gpkg=thiessen_gpkg,
                station_p10_map=station_p10_map,
                basin_p10_mm=float(basin_p10) if basin_p10 is not None else None,
                station_quantiles_by_tr=station_quantiles_by_tr,
                basin_quantiles_by_tr=basin_quantiles_by_tr,
                isohyet_rasters_by_tr=isohyet_rasters_by_tr,
                log_callback=self.dlg.log_message,
            )
            for sb in (topo.get("subbasins") or []):
                self.dlg.log_message(
                    f"  • {sb['id']} → {sb['outlet_node']}: A={sb['area_km2']:.3f} km² ({sb['area_pct']:.1f}%) | "
                    f"S={sb.get('mean_slope_pct', 0):.1f}% | Tc={sb['tc_min']:.1f} min | CN={sb['cn_amc2']:.1f} | "
                    f"HU={sb.get('uh_suggested_label', 'SCS')} | f_P={sb['rain_factor']:.3f} "
                    f"[{sb.get('rain_source', 'Uniforme')}: {sb.get('stations_summary', '—')}]"
                )
            rmeth = str(cfg.get("routing_method") or "muskingum_cunge")
            for r in (topo.get("reaches") or []):
                r["method"] = rmeth

            st.save_results(slug, "semidist_topology", topo)
            st.update_basin(
                slug,
                subbasins_shp=st.rel(topo["subbasins_shp"]),
                reaches_shp=st.rel(topo["reaches_shp"]),
            )
            self._save_state()
            self.dlg.tab_rational.set_semidist_topology(topo)

            project = QgsProject.instance()
            basin_group = self._basin_group(slug)
            sd_group = (
                basin_group.findGroup("🔀 Modo Semi-distribuido (HEC-HMS)")
                or basin_group.addGroup("🔀 Modo Semi-distribuido (HEC-HMS)")
            )
            sub_lyr = QgsVectorLayer(topo["subbasins_shp"], f"Subcuencas_HECHMS_{slug}", "ogr")
            if sub_lyr.isValid():
                HydrologySymbology.style_subbasins(sub_lyr, log_callback=self.dlg.log_message)
                project.addMapLayer(sub_lyr, False)
                self._tag(sub_lyr, "semidist", slug)
                sd_group.addLayer(sub_lyr)
            rch_lyr = QgsVectorLayer(topo["reaches_shp"], f"Tramos_Transito_{slug}", "ogr")
            if rch_lyr.isValid():
                HydrologySymbology.style_routing_reaches(rch_lyr, log_callback=self.dlg.log_message)
                project.addMapLayer(rch_lyr, False)
                self._tag(rch_lyr, "semidist", slug)
                sd_group.addLayer(rch_lyr)
            sd_group.setItemVisibilityChecked(True)
            sd_group.setExpanded(True)
            if self.iface and self.iface.mapCanvas():
                self.iface.mapCanvas().refreshAllLayers()

            self.iface.messageBar().pushSuccess(
                "HydroTorrens",
                f"Subcuencas delimitadas: {len(topo['subbasins'])} subcuencas y {len(topo['reaches'])} tramos.",
            )
        except Exception as err:
            error_msg = f"❌ Error delimitando subcuencas: {err}"
            self.dlg.log_message(error_msg)
            QMessageBox.warning(self.dlg, "HydroTorrens", error_msg)
        finally:
            self._set_busy(False)
            self.dlg.set_processing_state(False)
            self._refresh_ready_flags()

    def execute_export_hechms(self):
        """Exporta archivo .basin compatible con HEC-HMS 4.x junto con shapefiles de subcuencas y tramos."""
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug):
            return
        topo = self.dlg.tab_rational._sd_topology or st.load_results(slug, "semidist_topology")
        if not topo:
            QMessageBox.warning(
                self.dlg,
                "HydroTorrens",
                "Primero delimita las subcuencas en «1. Delimitar Subcuencas».",
            )
            return

        basin = st.basin(slug) or {}
        b_name = (basin.get("name") or slug).replace(" ", "_")
        work_dir = st.basin_dir(slug, create=True)
        default_basin = os.path.join(work_dir, "semidistribuido", f"{b_name}.basin")
        chosen, _ = QFileDialog.getSaveFileName(
            self.dlg,
            "Exportar Modelo de Cuenca HEC-HMS (.basin)",
            default_basin,
            "HEC-HMS Basin (*.basin)",
        )
        if not chosen:
            return

        try:
            ia_ratio = float(self.dlg.tab_rational.cbo_uh_ia.currentData() or 0.20)
            out_basin = SemiDistributedEngine.export_hec_hms_basin(
                topo, chosen, basin_name=b_name, ia_ratio=ia_ratio
            )
            self.dlg.log_message(f"✅ Modelo HEC-HMS exportado: {out_basin}", 100)
            QMessageBox.information(
                self.dlg,
                "HydroTorrens",
                "Paquete HEC-HMS exportado exitosamente:\n\n"
                f"• Modelo de cuenca (.basin): {out_basin}\n"
                f"• Subcuencas SHP: {topo.get('subbasins_shp', '')}\n"
                f"• Tramos SHP: {topo.get('reaches_shp', '')}",
            )
        except Exception as err:
            QMessageBox.warning(self.dlg, "HydroTorrens", f"No se pudo exportar .basin:\n{err}")

    # =====================================================================
    # PASO 7 (OPCIONAL): CALIBRACIÓN Y VALIDACIÓN HIDROMÉTRICA
    # =====================================================================
    def execute_flow_calibration(self, cfg: dict):
        """Ejecuta QA/QC, AFH de caudales observados, métricas y calibración acotada."""
        st = self.state
        slug = st.active_slug() if st else None
        if not (st and slug and st.basin_ready(slug)):
            return

        rat = st.load_results(slug, "rational_method") or {}
        if not rat.get("primary_rows"):
            QMessageBox.warning(
                self.dlg,
                "HydroTorrens",
                "Primero ejecuta el Paso 6 (Caudales de Diseño) para comparar frente a caudales observados.",
            )
            return

        land = st.load_results(slug, "land_cover") or {}
        morph = st.load_results(slug, "morphometrics") or {}
        freq = st.load_results(slug, "hydrology_frequency_idf") or {}

        primary_idf_key = str(rat.get("primary_method_key") or rat.get("primary_idf_key") or "campos_bell")
        idf_curve = (
            (freq.get("idf_invias") or freq.get("idf_campos_bell"))
            if primary_idf_key == "invias"
            else (freq.get("idf_campos_bell") or freq.get("idf_invias"))
        )
        wf_raw = morph.get("width_function")
        ta_hist = (
            morph.get("time_area_histogram")
            or (wf_raw.get("time_area_histogram") if isinstance(wf_raw, dict) else None)
        )

        try:
            self.dlg.set_processing_state(True)
            self._set_busy(True)
            self.dlg.log_message("=== PASO 7: CALIBRACIÓN Y VALIDACIÓN HIDROMÉTRICA ===", 10)
            cal_res = FlowCalibrationEngine.run_calibration(
                station_data=cfg["station_data"],
                rational_result=rat,
                target_node=str(cfg.get("target_node") or "Out"),
                peak_factor_mode=str(cfg.get("peak_factor_mode") or "none"),
                manual_peak_factor=float(cfg.get("manual_peak_factor", 1.0)),
                min_months_per_year=int(cfg.get("min_months_per_year", 8)),
                exclude_low_outliers=bool(cfg.get("exclude_low_outliers", True)),
                land_cover_payload=land,
                morpho_payload=morph,
                freq_payload=freq,
                idf_curve=idf_curve,
                time_area_histogram=ta_hist,
            )
            st.save_results(slug, "flow_calibration", cal_res)
            self._mark_step_and_notify(slug, 7, "Paso 7 (Calibración Hidrométrica)")
            self.dlg.tab_calibration.display_results(cal_res)

            afh = cal_res.get("frequency_analysis") or {}
            best_c = (cal_res.get("model_comparisons") or [{}])[0]
            best_m = best_c.get("metrics") or {}
            q100_obs = (cal_res.get("observed_quantiles_m3s") or {}).get("100", 0.0)
            self.dlg.log_message(
                f"✅ Calibración lista ({cal_res['station'].get('station_code')}): "
                f"n={afh.get('n_years', 0)} a | {afh.get('best_distribution', '—')} | "
                f"Q100_obs={float(q100_obs):.1f} m³/s | Mejor modelo: {best_c.get('model_label', '—')} "
                f"(PBIAS={best_m.get('pbias_pct', 0):+.1f}%, KGE={best_m.get('kge', 0):.3f}). "
                "El capítulo de calibración se anexará automáticamente a reporte_caudales_diseno.html.",
                100,
            )
            self.iface.messageBar().pushSuccess(
                "HydroTorrens",
                f"Calibración lista: Q100 obs. = {float(q100_obs):.1f} m³/s "
                f"(PBIAS = {best_m.get('pbias_pct', 0):+.1f}%). Ya puedes generar tus informes HTML.",
            )
        except Exception as err:
            error_msg = f"❌ Error durante la calibración hidrométrica: {err}"
            self.dlg.log_message(error_msg)
            QMessageBox.warning(self.dlg, "HydroTorrens", error_msg)
        finally:
            self._set_busy(False)
            self.dlg.set_processing_state(False)
            self._refresh_ready_flags()

    def on_apply_calibrated_params(self, params: dict):
        """Aplica el CN y almacenamiento Clark R / PRF SCS sugeridos al Paso 6 y salta a dicha pestaña."""
        tr = self.dlg.tab_rational
        applied = []
        if params.get("cn_amc2") is not None and hasattr(tr, "spn_uh_cn"):
            tr.spn_uh_cn.setValue(float(params["cn_amc2"]))
            applied.append(f"CN(AMC-II) = {float(params['cn_amc2']):.2f}")
        if params.get("clark_r_min") is not None and hasattr(tr, "spn_uh_r"):
            r_min = float(params["clark_r_min"])
            if r_min > tr.spn_uh_r.maximum():
                tr.spn_uh_r.setMaximum(round(r_min * 1.25, 1))
            tr.spn_uh_r.setValue(r_min)
            rho_txt = f" (ρ = {float(params['clark_r_ratio']):.3f})" if params.get("clark_r_ratio") is not None else ""
            applied.append(f"Clark R = {r_min:.1f} min{rho_txt}")
        if params.get("scs_prf") is not None and hasattr(tr, "cbo_uh_prf"):
            prf_val = int(params["scs_prf"])
            idx_prf = tr.cbo_uh_prf.findData(prf_val)
            if idx_prf < 0:
                tr.cbo_uh_prf.addItem(f"Calibrado Paso 7 (PRF = {prf_val})", prf_val)
                idx_prf = tr.cbo_uh_prf.count() - 1
            tr.cbo_uh_prf.setCurrentIndex(idx_prf)
            applied.append(f"SCS PRF = {prf_val}")
        if applied:
            self.dlg.tabs.setCurrentWidget(self.dlg.tab_rational)
            self.dlg.log_message(
                f"Parámetros calibrados aplicados al Paso 6 ({', '.join(applied)}). "
                "Pulsa «Calcular Caudales de Diseño» para actualizar hidrogramas y reporte."
            )
            QMessageBox.information(
                self.dlg,
                "HydroTorrens — Calibración",
                "Parámetros calibrados cargados en el Paso 6:\n"
                + "\n".join(f"• {a}" for a in applied)
                + "\n\nPulsa «Calcular Caudales de Diseño» para recalcular con los parámetros calibrados.",
            )

    def on_clear_flow_calibration(self):
        """Elimina la calibración hidrométrica guardada de la cuenca activa."""
        st = self.state
        slug = st.active_slug() if st else None
        if st and slug:
            st.delete_results(slug, "flow_calibration")
            st.clear_step_stale(slug, 7)
            self._save_state()
            self._refresh_ready_flags()
            self.dlg.log_message("Calibración hidrométrica (Paso 7) limpiada de la cuenca activa.")
