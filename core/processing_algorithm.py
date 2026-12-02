# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Algoritmo de Processing: HydroTorrens - Red Hidrológica Completa
 Archivo: core/processing_algorithm.py

 Expone el pipeline COMPLETO del diálogo principal como un
 QgsProcessingAlgorithm, para que aparezca en la Caja de Herramientas
 de Procesos de QGIS con todas sus funciones (no solo Fill Sinks +
 Relieve), y pueda usarse también desde el Modelador Gráfico y por
 línea de comandos (processing.run):

   1. Fill Sinks (Wang & Liu)
   2. Relieve realista horneado (Terrain + Hillshade en una capa RGBA)
   3. Acumulación de Flujo
   4. Dirección de Flujo + Orden de Strahler (rásteres)
   5. Red de Drenaje + Cuencas de Drenaje (vectores)

 Cada salida se estiliza igual que en el diálogo principal y el estilo
 se guarda como archivo .qml junto al dato (layer.saveDefaultStyle()),
 así QGIS lo aplica automáticamente al cargar la capa en el lienzo,
 sin depender de APIs internas de Processing para "post-procesar".
-------------------------------------------------------------------------------
"""

import os
import shutil
import tempfile

from qgis.PyQt.QtCore import QCoreApplication
from qgis.PyQt.QtGui import QIcon
from qgis.core import (
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterRasterLayer,
    QgsProcessingParameterVectorLayer,
    QgsProcessingParameterNumber,
    QgsProcessingParameterEnum,
    QgsProcessingParameterRasterDestination,
    QgsProcessingParameterVectorDestination,
    QgsProcessingException,
    QgsRasterLayer,
    QgsVectorLayer,
)

from .saga_wrapper import SAGAHydrologyWrapper, FLOW_ACCUMULATION_METHODS, UPSLOPE_AREA_METHODS
from .channel_graph import smooth_channel_network_shapefile
from .relief_composer import ReliefComposer
from .symbology import HydrologySymbology
from .watershed_delineator import WatershedDelineator
from .station_catalog import (
    ALL_STATION_STATES,
    HYDROLOGICAL_CATEGORIES,
    PRECIPITATION_CATEGORIES,
)
from .spatial_selection import StationSpatialSelector


def _style_and_persist(layer, style_callables, log_to_feedback):
    """
    Aplica una o más funciones de estilo sobre la capa y guarda el
    resultado como .qml junto al archivo (saveDefaultStyle), para que
    QGIS lo cargue automáticamente sin depender de APIs internas de
    "post-procesado" de Processing. Un fallo aquí es solo cosmético:
    no debe interrumpir el resultado ya generado por el algoritmo.
    Compartida entre HydroTorrensReliefAlgorithm y HydroTorrensWatershedAlgorithm.
    """
    if not layer or not layer.isValid():
        return
    try:
        for style_callable in style_callables:
            style_callable(layer, log_callback=log_to_feedback)
        layer.saveDefaultStyle()
    except Exception as exc:
        log_to_feedback(f"⚠️ No se pudo guardar el estilo automático: {exc}")


class HydroTorrensReliefAlgorithm(QgsProcessingAlgorithm):
    """Pipeline hidrológico completo: Fill Sinks, Relieve, Acumulación,
    Dirección, Orden de Strahler, Red de Drenaje y Cuencas."""

    INPUT = 'INPUT'
    APPLY_FILL_SINKS = 'APPLY_FILL_SINKS'
    MIN_SLOPE = 'MIN_SLOPE'
    HILLSHADE_STRENGTH = 'HILLSHADE_STRENGTH'
    FLOW_METHOD = 'FLOW_METHOD'
    STRAHLER_THRESHOLD = 'STRAHLER_THRESHOLD'
    SMOOTH_CHANNELS = 'SMOOTH_CHANNELS'
    SMOOTH_ITERATIONS = 'SMOOTH_ITERATIONS'

    OUTPUT = 'OUTPUT'                      # Relieve realista (RGBA)
    FLOW_ACCUMULATION = 'FLOW_ACCUMULATION'
    FLOW_DIRECTION = 'FLOW_DIRECTION'
    STRAHLER_ORDER = 'STRAHLER_ORDER'
    DRAINAGE_NETWORK = 'DRAINAGE_NETWORK'
    DRAINAGE_BASINS = 'DRAINAGE_BASINS'

    def createInstance(self):
        return HydroTorrensReliefAlgorithm()

    def tr(self, string):
        # QgsProcessingAlgorithm no es un QObject, así que no hereda tr()
        # automáticamente como sí lo hace QDialog; hay que definirlo aquí.
        return QCoreApplication.translate('HydroTorrensReliefAlgorithm', string)

    def name(self):
        return 'relieve_hidrologico_3d'

    def displayName(self):
        return self.tr('Red Hidrológica Completa (Fill Sinks + Relieve + Cauces)')

    def group(self):
        return self.tr('Hidrología de Superficie')

    def groupId(self):
        return 'hydrotorrens_hidrologia'

    def icon(self):
        icon_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'icon.png')
        return QIcon(icon_path) if os.path.exists(icon_path) else QgsProcessingAlgorithm.icon(self)

    def shortHelpString(self):
        return self.tr(
            "Ejecuta el flujo hidrológico completo sobre un MDE, vía SAGA GIS:\n\n"
            "1. Fill Sinks (Wang & Liu 2006) para corregir depresiones.\n"
            "2. Una capa única de relieve realista (color Terrain + Hillshade "
            "horneados en los mismos píxeles).\n"
            "3. Acumulación de Flujo (Flow Accumulation - Top-Down).\n"
            "4. Dirección de Flujo y Orden de Strahler (rásteres).\n"
            "5. Red de Drenaje y Cuencas de Drenaje (vectores), estilizados "
            "y etiquetados por Orden de Strahler.\n\n"
            "Requiere que SAGA GIS (saga_cmd) esté instalado en OSGeo4W."
        )

    def initAlgorithm(self, config=None):
        self.addParameter(
            QgsProcessingParameterRasterLayer(self.INPUT, self.tr('Capa MDE de entrada'))
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.APPLY_FILL_SINKS,
                self.tr('Aplicar Fill Sinks (desactivar si el MDE ya está corregido)'),
                defaultValue=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.MIN_SLOPE, self.tr('Pendiente mínima (Fill Sinks)'),
                type=QgsProcessingParameterNumber.Type.Double,
                defaultValue=0.01, minValue=0.0001, maxValue=10.0
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.HILLSHADE_STRENGTH, self.tr('Intensidad del sombreado (0-1)'),
                type=QgsProcessingParameterNumber.Type.Double,
                defaultValue=0.7, minValue=0.0, maxValue=1.0
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.FLOW_METHOD, self.tr('Método de Acumulación de Flujo'),
                options=[label for _idx, label in FLOW_ACCUMULATION_METHODS],
                defaultValue=0
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.STRAHLER_THRESHOLD, self.tr('Umbral Orden de Strahler (inicio de cauce)'),
                type=QgsProcessingParameterNumber.Type.Integer,
                defaultValue=3, minValue=1, maxValue=20
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.SMOOTH_CHANNELS,
                self.tr('Suavizar geometría de cauces (preservando confluencias)'),
                defaultValue=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.SMOOTH_ITERATIONS,
                self.tr('Iteraciones de suavizado Chaikin (1-3)'),
                type=QgsProcessingParameterNumber.Type.Integer,
                defaultValue=2, minValue=1, maxValue=3
            )
        )

        self.addParameter(
            QgsProcessingParameterRasterDestination(
                self.OUTPUT, self.tr('Relieve Realista (Terrain + Hillshade)')
            )
        )
        self.addParameter(
            QgsProcessingParameterRasterDestination(
                self.FLOW_ACCUMULATION, self.tr('Acumulación de Flujo')
            )
        )
        self.addParameter(
            QgsProcessingParameterRasterDestination(
                self.FLOW_DIRECTION, self.tr('Dirección de Flujo')
            )
        )
        self.addParameter(
            QgsProcessingParameterRasterDestination(
                self.STRAHLER_ORDER, self.tr('Orden de Strahler (ráster)')
            )
        )
        self.addParameter(
            QgsProcessingParameterVectorDestination(
                self.DRAINAGE_NETWORK, self.tr('Red de Drenaje (vector)')
            )
        )
        self.addParameter(
            QgsProcessingParameterVectorDestination(
                self.DRAINAGE_BASINS, self.tr('Cuencas de Drenaje (vector)')
            )
        )

    # -------------------------------------------------------------------
    # HELPERS: mover la salida de SAGA (nombre fijo en un work_dir) al
    # destino exacto que pide Processing (relevante en el Modelador y
    # cuando el usuario elige "Guardar en archivo...").
    # -------------------------------------------------------------------
    @staticmethod
    def _finalize_raster_output(src_path: str, dest_path: str) -> str:
        if os.path.abspath(src_path) == os.path.abspath(dest_path):
            return dest_path
        os.makedirs(os.path.dirname(dest_path) or '.', exist_ok=True)
        shutil.move(src_path, dest_path)
        return dest_path

    @staticmethod
    def _finalize_vector_output(src_shp: str, dest_path: str) -> str:
        if os.path.abspath(src_shp) == os.path.abspath(dest_path):
            return dest_path
        os.makedirs(os.path.dirname(dest_path) or '.', exist_ok=True)
        src_base = os.path.splitext(src_shp)[0]
        dest_base = os.path.splitext(dest_path)[0]
        for ext in ('.shp', '.shx', '.dbf', '.prj', '.cpg', '.qpj'):
            src_file = src_base + ext
            if os.path.exists(src_file):
                shutil.move(src_file, dest_base + ext)
        return dest_path

    def processAlgorithm(self, parameters, context, feedback):
        dem_layer = self.parameterAsRasterLayer(parameters, self.INPUT, context)
        apply_fill_sinks = self.parameterAsBool(parameters, self.APPLY_FILL_SINKS, context)
        min_slope = self.parameterAsDouble(parameters, self.MIN_SLOPE, context)
        hillshade_strength = self.parameterAsDouble(parameters, self.HILLSHADE_STRENGTH, context)
        flow_method_idx = self.parameterAsEnum(parameters, self.FLOW_METHOD, context)
        flow_method = FLOW_ACCUMULATION_METHODS[flow_method_idx][0]
        strahler_threshold = self.parameterAsInt(parameters, self.STRAHLER_THRESHOLD, context)
        smooth_channels = self.parameterAsBool(parameters, self.SMOOTH_CHANNELS, context)
        smooth_iterations = self.parameterAsInt(parameters, self.SMOOTH_ITERATIONS, context)

        relief_output = self.parameterAsOutputLayer(parameters, self.OUTPUT, context)
        flow_accum_output = self.parameterAsOutputLayer(parameters, self.FLOW_ACCUMULATION, context)
        direction_output = self.parameterAsOutputLayer(parameters, self.FLOW_DIRECTION, context)
        order_output = self.parameterAsOutputLayer(parameters, self.STRAHLER_ORDER, context)
        network_output = self.parameterAsOutputLayer(parameters, self.DRAINAGE_NETWORK, context)
        basins_output = self.parameterAsOutputLayer(parameters, self.DRAINAGE_BASINS, context)

        if dem_layer is None:
            raise QgsProcessingException(self.tr('Capa MDE de entrada no válida.'))

        def log_to_feedback(message: str, percent: int = None):
            feedback.pushInfo(str(message))
            if percent is not None:
                feedback.setProgress(percent)

        saga = SAGAHydrologyWrapper()
        if not saga.is_available():
            raise QgsProcessingException(
                self.tr('No se encontró saga_cmd.exe. Verifique la instalación de SAGA GIS en OSGeo4W.')
            )

        work_dir = tempfile.mkdtemp(prefix="hydrotorrens_proc_")

        # -----------------------------------------------------------
        # 1. Fill Sinks (opcional si el MDE ya está corregido)
        # -----------------------------------------------------------
        if feedback.isCanceled():
            return {}
        if apply_fill_sinks:
            filled_tif = saga.process_fill_sinks_wang_liu(
                input_dem_path=dem_layer.source(),
                min_slope=min_slope,
                output_dir=work_dir,
                log_callback=log_to_feedback
            )
        else:
            filled_tif = dem_layer.source()
            log_to_feedback("⏭️ Fill Sinks desactivado: se usa el MDE de entrada directamente.", 20)

        # -----------------------------------------------------------
        # 2. Relieve realista horneado (se escribe directo en el destino;
        #    ya viene coloreado en RGBA, no necesita estilo adicional)
        # -----------------------------------------------------------
        if feedback.isCanceled():
            return {}
        ReliefComposer.bake_single_layer(
            dem_path=filled_tif,
            output_path=relief_output,
            hillshade_strength=hillshade_strength,
            log_callback=log_to_feedback
        )
        feedback.setProgress(30)

        # -----------------------------------------------------------
        # 3. Acumulación de Flujo
        # -----------------------------------------------------------
        if feedback.isCanceled():
            return {}
        flow_tif = saga.process_flow_accumulation(
            filled_dem_path=filled_tif,
            method=flow_method,
            output_dir=work_dir,
            log_callback=log_to_feedback
        )
        self._finalize_raster_output(flow_tif, flow_accum_output)
        _style_and_persist(
            QgsRasterLayer(flow_accum_output, "Acumulacion_de_Flujo"),
            [HydrologySymbology.style_flow_accumulation],
            log_to_feedback
        )

        # -----------------------------------------------------------
        # 4-5. Dirección de Flujo + Orden de Strahler + Red de Drenaje + Cuencas
        # -----------------------------------------------------------
        if feedback.isCanceled():
            return {}
        network = saga.process_channel_network(
            filled_dem_path=filled_tif,
            strahler_threshold=strahler_threshold,
            output_dir=work_dir,
            log_callback=log_to_feedback
        )
        self._finalize_raster_output(network['direction'], direction_output)
        _style_and_persist(
            QgsRasterLayer(direction_output, "Direccion_de_Flujo"),
            [HydrologySymbology.style_flow_direction],
            log_to_feedback
        )

        self._finalize_raster_output(network['order'], order_output)
        _style_and_persist(
            QgsRasterLayer(order_output, "Orden_de_Strahler"),
            [HydrologySymbology.style_strahler_order],
            log_to_feedback
        )

        if smooth_channels:
            smooth_channel_network_shapefile(
                network['segments'],
                iterations=smooth_iterations,
                dem_path=filled_tif,
                log_callback=log_to_feedback,
            )

        self._finalize_vector_output(network['segments'], network_output)
        _style_and_persist(
            QgsVectorLayer(network_output, "Red_de_Drenaje", "ogr"),
            [HydrologySymbology.style_drainage_network_vector,
             HydrologySymbology.style_drainage_network_labels],
            log_to_feedback
        )

        results = {
            self.OUTPUT: relief_output,
            self.FLOW_ACCUMULATION: flow_accum_output,
            self.FLOW_DIRECTION: direction_output,
            self.STRAHLER_ORDER: order_output,
            self.DRAINAGE_NETWORK: network_output,
        }

        if network.get('basins'):
            self._finalize_vector_output(network['basins'], basins_output)
            _style_and_persist(
                QgsVectorLayer(basins_output, "Cuencas_de_Drenaje", "ogr"),
                [HydrologySymbology.style_drainage_basins_vector],
                log_to_feedback
            )
            results[self.DRAINAGE_BASINS] = basins_output

        feedback.pushInfo(self.tr(f'Proceso completado. Resultados en: {os.path.dirname(relief_output)}'))
        feedback.setProgress(100)
        return results


class HydroTorrensWatershedAlgorithm(QgsProcessingAlgorithm):
    """
    Delimita la cuenca hidrográfica aguas arriba de un punto de drenaje:
    Fill Sinks -> Upslope Area (SAGA) -> vectorización y disolución en un
    único polígono. Algoritmo independiente (no requiere haber corrido
    antes la Red Hidrológica Completa), para poder usarse solo con un DEM
    y un punto de drenaje.
    """

    INPUT = 'INPUT'
    MIN_SLOPE = 'MIN_SLOPE'
    POUR_X = 'POUR_X'
    POUR_Y = 'POUR_Y'
    METHOD = 'METHOD'
    CONVERGE = 'CONVERGE'

    OUTPUT = 'OUTPUT'            # Cuenca Delimitada (polígono)
    POUR_POINT = 'POUR_POINT'    # Punto de Drenaje (vector punto)

    def createInstance(self):
        return HydroTorrensWatershedAlgorithm()

    def tr(self, string):
        return QCoreApplication.translate('HydroTorrensWatershedAlgorithm', string)

    def name(self):
        return 'delimitacion_cuenca'

    def displayName(self):
        return self.tr('Delimitación de Cuenca (Upslope Area)')

    def group(self):
        return self.tr('Hidrología de Superficie')

    def groupId(self):
        return 'hydrotorrens_hidrologia'

    def icon(self):
        icon_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'icon.png')
        return QIcon(icon_path) if os.path.exists(icon_path) else QgsProcessingAlgorithm.icon(self)

    def shortHelpString(self):
        return self.tr(
            "Delimita la cuenca hidrográfica aguas arriba de un punto de drenaje:\n\n"
            "1. Fill Sinks (Wang & Liu 2006) sobre el MDE de entrada.\n"
            "2. Upslope Area (SAGA) desde el punto de drenaje especificado.\n"
            "3. Vectorización y disolución en un único polígono de cuenca.\n"
            "4. Una capa de punto que resalta el sitio de drenaje elegido.\n\n"
            "IMPORTANTE: las coordenadas X/Y deben estar en el mismo sistema "
            "de referencia que el MDE de entrada, no en el del lienzo si son "
            "distintos.\n\n"
            "Requiere que SAGA GIS (saga_cmd) esté instalado en OSGeo4W."
        )

    def initAlgorithm(self, config=None):
        self.addParameter(
            QgsProcessingParameterRasterLayer(self.INPUT, self.tr('Capa MDE de entrada'))
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.MIN_SLOPE, self.tr('Pendiente mínima (Fill Sinks)'),
                type=QgsProcessingParameterNumber.Type.Double,
                defaultValue=0.01, minValue=0.0001, maxValue=10.0
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.POUR_X, self.tr('Coordenada X del punto de drenaje (CRS del MDE)'),
                type=QgsProcessingParameterNumber.Type.Double, defaultValue=0.0
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.POUR_Y, self.tr('Coordenada Y del punto de drenaje (CRS del MDE)'),
                type=QgsProcessingParameterNumber.Type.Double, defaultValue=0.0
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.METHOD, self.tr('Método de Upslope Area'),
                options=[label for _idx, label in UPSLOPE_AREA_METHODS],
                defaultValue=0
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.CONVERGE, self.tr('Convergencia (solo método MFD)'),
                type=QgsProcessingParameterNumber.Type.Double,
                defaultValue=1.1, minValue=0.001, maxValue=10.0
            )
        )
        self.addParameter(
            QgsProcessingParameterVectorDestination(
                self.OUTPUT, self.tr('Cuenca Delimitada (polígono)')
            )
        )
        self.addParameter(
            QgsProcessingParameterVectorDestination(
                self.POUR_POINT, self.tr('Punto de Drenaje')
            )
        )

    def processAlgorithm(self, parameters, context, feedback):
        dem_layer = self.parameterAsRasterLayer(parameters, self.INPUT, context)
        min_slope = self.parameterAsDouble(parameters, self.MIN_SLOPE, context)
        pour_x = self.parameterAsDouble(parameters, self.POUR_X, context)
        pour_y = self.parameterAsDouble(parameters, self.POUR_Y, context)
        method_idx = self.parameterAsEnum(parameters, self.METHOD, context)
        method = UPSLOPE_AREA_METHODS[method_idx][0]
        converge = self.parameterAsDouble(parameters, self.CONVERGE, context)

        watershed_output = self.parameterAsOutputLayer(parameters, self.OUTPUT, context)
        pour_point_output = self.parameterAsOutputLayer(parameters, self.POUR_POINT, context)

        if dem_layer is None:
            raise QgsProcessingException(self.tr('Capa MDE de entrada no válida.'))

        def log_to_feedback(message: str, percent: int = None):
            feedback.pushInfo(str(message))
            if percent is not None:
                feedback.setProgress(percent)

        saga = SAGAHydrologyWrapper()
        if not saga.is_available():
            raise QgsProcessingException(
                self.tr('No se encontró saga_cmd.exe. Verifique la instalación de SAGA GIS en OSGeo4W.')
            )

        work_dir = tempfile.mkdtemp(prefix="hydrotorrens_cuenca_")

        # -----------------------------------------------------------
        # 1. Fill Sinks
        # -----------------------------------------------------------
        if feedback.isCanceled():
            return {}
        filled_tif = saga.process_fill_sinks_wang_liu(
            input_dem_path=dem_layer.source(),
            min_slope=min_slope,
            output_dir=work_dir,
            log_callback=log_to_feedback
        )

        # -----------------------------------------------------------
        # 2. Upslope Area
        # -----------------------------------------------------------
        if feedback.isCanceled():
            return {}
        area_tif = saga.process_upslope_area(
            filled_dem_path=filled_tif,
            pour_x=pour_x,
            pour_y=pour_y,
            method=method,
            converge=converge,
            output_dir=work_dir,
            log_callback=log_to_feedback
        )

        # -----------------------------------------------------------
        # 3. Vectorización + disolución -> polígono de cuenca
        # -----------------------------------------------------------
        if feedback.isCanceled():
            return {}
        WatershedDelineator.polygonize_and_dissolve(
            area_raster_path=area_tif,
            output_shp_path=watershed_output,
            pour_x=pour_x,
            pour_y=pour_y,
            log_callback=log_to_feedback
        )

        # -----------------------------------------------------------
        # 4. Capa de punto de drenaje
        # -----------------------------------------------------------
        WatershedDelineator.create_pour_point_layer(
            pour_x=pour_x,
            pour_y=pour_y,
            srs_wkt=dem_layer.crs().toWkt(),
            output_shp_path=pour_point_output,
            log_callback=log_to_feedback
        )

        _style_and_persist(
            QgsVectorLayer(watershed_output, "Cuenca_Delimitada", "ogr"),
            [HydrologySymbology.style_watershed_polygon],
            log_to_feedback
        )
        _style_and_persist(
            QgsVectorLayer(pour_point_output, "Punto_de_Drenaje", "ogr"),
            [HydrologySymbology.style_pour_point],
            log_to_feedback
        )

        feedback.pushInfo(self.tr(f'Proceso completado. Cuenca en: {watershed_output}'))
        feedback.setProgress(100)
        return {
            self.OUTPUT: watershed_output,
            self.POUR_POINT: pour_point_output,
        }


class HydroTorrensStationsAlgorithm(QgsProcessingAlgorithm):
    """Selección espacial de estaciones IDEAM de influencia y Polígonos de Thiessen."""

    BASIN = 'BASIN'
    DEM = 'DEM'
    NETWORK_TYPE = 'NETWORK_TYPE'
    STATES = 'STATES'
    BUFFER_KM = 'BUFFER_KM'
    MAX_DZ = 'MAX_DZ'
    ONLY_THIESSEN = 'ONLY_THIESSEN'
    OUTPUT_STATIONS = 'OUTPUT_STATIONS'
    OUTPUT_THIESSEN = 'OUTPUT_THIESSEN'

    def createInstance(self):
        return HydroTorrensStationsAlgorithm()

    def tr(self, string):
        return QCoreApplication.translate('HydroTorrensStationsAlgorithm', string)

    def name(self):
        return 'estaciones_ideam_thiessen'

    def displayName(self):
        return self.tr('Estaciones IDEAM de Influencia y Polígonos de Thiessen')

    def group(self):
        return self.tr('Hidrología de Superficie')

    def groupId(self):
        return 'hydrotorrens_hidrologia'

    def icon(self):
        icon_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'icon.png')
        return QIcon(icon_path) if os.path.exists(icon_path) else QgsProcessingAlgorithm.icon(self)

    def shortHelpString(self):
        return self.tr(
            "Identifica las estaciones hidrometeorológicas del Catálogo Nacional "
            "de Estaciones (CNE IDEAM) con influencia espacial sobre una cuenca "
            "delimitada y genera los Polígonos de Thiessen recortados con pesos exactos."
        )

    def initAlgorithm(self, config=None):
        self.addParameter(
            QgsProcessingParameterVectorLayer(
                self.BASIN,
                self.tr('Polígono de Cuenca Delimitada (CRS métrico)'),
                [QgsProcessing.SourceType.TypeVectorPolygon],
            )
        )
        self.addParameter(
            QgsProcessingParameterRasterLayer(
                self.DEM,
                self.tr('MDE Recortado de la Cuenca (opcional, para alerta altitudinal)'),
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.NETWORK_TYPE,
                self.tr('Tipo de red IDEAM'),
                options=[
                    'Precipitación (Pluviométricas / Climatológicas)',
                    'Hidrológicas (Limnimétricas / Limnigráficas)',
                    'Todas las categorías',
                ],
                defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.STATES,
                self.tr('Estado operativo'),
                options=[
                    'Solo Activas',
                    'Activas + En Mantenimiento',
                    'Todas (incluye Suspendidas)',
                ],
                defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.BUFFER_KM,
                self.tr('Radio de influencia en km (0 = automático max(15, 1.5*sqrt(A)))'),
                type=QgsProcessingParameterNumber.Type.Double,
                defaultValue=0.0,
                minValue=0.0,
                maxValue=150.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.MAX_DZ,
                self.tr('Umbral de alerta altitudinal ΔZ (m)'),
                type=QgsProcessingParameterNumber.Type.Double,
                defaultValue=500.0,
                minValue=50.0,
                maxValue=3000.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.ONLY_THIESSEN,
                self.tr('Conservar solo estaciones con peso Thiessen > 0'),
                defaultValue=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterVectorDestination(
                self.OUTPUT_STATIONS,
                self.tr('Estaciones IDEAM de Influencia'),
                type=QgsProcessing.SourceType.TypeVectorPoint,
            )
        )
        self.addParameter(
            QgsProcessingParameterVectorDestination(
                self.OUTPUT_THIESSEN,
                self.tr('Polígonos de Thiessen (Cuenca)'),
                type=QgsProcessing.SourceType.TypeVectorPolygon,
            )
        )

    def processAlgorithm(self, parameters, context, feedback):
        basin_layer = self.parameterAsVectorLayer(parameters, self.BASIN, context)
        if basin_layer is None or not basin_layer.isValid():
            raise QgsProcessingException(self.tr('Capa de cuenca no válida.'))

        dem_layer = self.parameterAsRasterLayer(parameters, self.DEM, context)
        net_idx = self.parameterAsEnum(parameters, self.NETWORK_TYPE, context)
        state_idx = self.parameterAsEnum(parameters, self.STATES, context)
        buffer_km = self.parameterAsDouble(parameters, self.BUFFER_KM, context)
        max_dz = self.parameterAsDouble(parameters, self.MAX_DZ, context)
        only_thiessen = self.parameterAsBool(parameters, self.ONLY_THIESSEN, context)

        out_stations = self.parameterAsOutputLayer(parameters, self.OUTPUT_STATIONS, context)
        out_thiessen = self.parameterAsOutputLayer(parameters, self.OUTPUT_THIESSEN, context)

        cat_options = (PRECIPITATION_CATEGORIES, HYDROLOGICAL_CATEGORIES, None)
        state_options = (("Activa",), ("Activa", "En Mantenimiento"), ALL_STATION_STATES)

        def log_to_feedback(msg, pct=None):
            feedback.pushInfo(str(msg))
            if pct is not None:
                feedback.setProgress(int(pct))

        if feedback.isCanceled():
            return {}

        basin_src = basin_layer.source().split('|')[0]
        dem_src = dem_layer.source().split('|')[0] if dem_layer and dem_layer.isValid() else None

        result = StationSpatialSelector.select_influence_stations(
            basin_shp_path=basin_src,
            dem_path=dem_src,
            categories=cat_options[net_idx],
            states=state_options[state_idx],
            buffer_km=buffer_km if buffer_km > 0.0 else None,
            max_altitude_diff_m=max_dz,
            only_thiessen_positive=only_thiessen,
            log_callback=log_to_feedback,
        )

        if feedback.isCanceled():
            return {}

        StationSpatialSelector.export_stations_gpkg(
            result["stations"], result["crs_wkt"], out_stations
        )
        StationSpatialSelector.export_thiessen_gpkg(
            result["stations"], result["cells_ogr"], result["crs_wkt"], out_thiessen
        )

        for out_path, lyr_name, style_fn in (
            (out_stations, "Estaciones_IDEAM", HydrologySymbology.style_ideam_stations),
            (out_thiessen, "Thiessen_Cuenca", HydrologySymbology.style_thiessen_polygons),
        ):
            tmp_lyr = QgsVectorLayer(out_path, lyr_name, "ogr")
            if tmp_lyr.isValid():
                style_fn(tmp_lyr, log_callback=log_to_feedback)
                qml_path = os.path.splitext(out_path)[0] + ".qml"
                tmp_lyr.saveNamedStyle(qml_path)
            del tmp_lyr

        feedback.setProgress(100)
        return {
            self.OUTPUT_STATIONS: out_stations,
            self.OUTPUT_THIESSEN: out_thiessen,
        }