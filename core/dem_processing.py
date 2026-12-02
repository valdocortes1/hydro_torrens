# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Módulo de Procesamiento de MDE: hydro_torrens.core.dem_processing
 Ejecuta corrección de depresiones (Fill Sinks), Dirección de Flujo,
 Acumulación de Flujo, Red de Drenaje y Orden de Strahler.
-------------------------------------------------------------------------------
"""

import processing
from qgis.core import (
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
    QgsProcessingFeatureSourceDefinition
)
from .symbology import HydrologySymbology
from .saga_wrapper import SAGAHydrologyWrapper


class DEMProcessor:
    """Procesador hidrológico principal para Modelos Digitales de Elevación."""

    def __init__(self, dem_layer: QgsRasterLayer):
        """
        Inicializa el procesador con la capa MDE/DEM.

        :param dem_layer: Capa ráster del MDE original cargada en QGIS.
        """
        if not dem_layer or not dem_layer.isValid():
            raise ValueError("La capa DEM proporcionada no es válida.")
        
        self.dem_layer = dem_layer
        self.saga = SAGAHydrologyWrapper()
        self.project = QgsProject.instance()

    def process_full_flow(self, threshold_cells: int = 500) -> dict:
        """
        Ejecuta la cadena completa del Paso 1:
        1. Fill Sinks (Wang & Liu 2006).
        2. Flow Direction & Accumulation.
        3. Network Extraction (Vectorial).
        4. Strahler Order.

        :param threshold_cells: Umbral mínimo de celdas acumuladas para formar un cauce.
        :return: Diccionario con referencias a las capas generadas y cargadas en QGIS.
        """
        results = {}

        # ---------------------------------------------------------------------
        # PASO 1.1: Corrección del DEM (Fill Sinks - Wang & Liu)
        # ---------------------------------------------------------------------
        # Usamos el algoritmo de SAGA 'wangliu2006' o la alternativa nativa/GRASS r.fill.dir
        fill_params = {
            'ELEV': self.dem_layer,
            'MINSLOPE': 0.01,
            'FILLED': 'TEMPORARY_OUTPUT',
            'FDIR': 'TEMPORARY_OUTPUT',
            'WDIR': 'TEMPORARY_OUTPUT'
        }
        
        # Ejecución del algoritmo SAGA vía processing
        fill_res = processing.run("saga:wangliu2006", fill_params)
        filled_dem_layer = QgsRasterLayer(fill_res['FILLED'], f"{self.dem_layer.name()}_Corregido", "gdal")

        # Aplicar simbología topográfica realista al DEM corregido
        HydrologySymbology.apply_realistic_dem_style(filled_dem_layer)
        self.project.addMapLayer(filled_dem_layer)
        results['filled_dem'] = filled_dem_layer

        # ---------------------------------------------------------------------
        # PASO 1.2: Dirección y Acumulación de Flujo (Top-Down Processing)
        # ---------------------------------------------------------------------
        accum_params = {
            'ELEVATION': filled_dem_layer,
            'METHOD': 0, # Determinístico 8 (D8)
            'FLOW': 'TEMPORARY_OUTPUT',
            'VAL_INPUT': None,
            'ACCU_THRESHOLD': 0
        }
        
        accum_res = processing.run("saga:catchmentarea", accum_params)
        accum_layer = QgsRasterLayer(accum_res['FLOW'], "Acumulacion_de_Flujo", "gdal")
        self.project.addMapLayer(accum_layer)
        results['flow_accumulation'] = accum_layer

        # ---------------------------------------------------------------------
        # PASO 1.3: Extracción de Red de Drenaje (Vectorial) y Orden de Strahler
        # ---------------------------------------------------------------------
        network_params = {
            'ELEVATION': filled_dem_layer,
            'THRESHOLD': threshold_cells,
            'CHANNELS': 'TEMPORARY_OUTPUT',
            'DIRECTION': 'TEMPORARY_OUTPUT'
        }
        
        channel_res = processing.run("saga:channelnetwork", network_params)
        
        # La salida vectorial de la red de canales
        stream_layer = QgsVectorLayer(channel_res['CHANNELS'], "Red_de_Drenaje_Strahler", "ogr")
        
        # Aplicar estilo vectorial graduado según el Orden de Strahler
        HydrologySymbology.apply_strahler_vector_style(stream_layer, strahler_field='ORDER')
        self.project.addMapLayer(stream_layer)
        results['stream_network'] = stream_layer

        return results