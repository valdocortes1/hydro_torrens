# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Proveedor de Processing: HydroTorrens
 Archivo: core/processing_provider.py

 Registra el grupo "HydroTorrens" en la Caja de Herramientas de Procesos
 de QGIS y publica los algoritmos del plugin (ver processing_algorithm.py).
-------------------------------------------------------------------------------
"""

import os
from qgis.PyQt.QtGui import QIcon
from qgis.core import QgsProcessingProvider

from .processing_algorithm import (
    HydroTorrensReliefAlgorithm,
    HydroTorrensStationsAlgorithm,
    HydroTorrensWatershedAlgorithm,
)


class HydroTorrensProvider(QgsProcessingProvider):

    def id(self) -> str:
        return 'hydrotorrens'

    def name(self) -> str:
        return 'HydroTorrens'

    def icon(self):
        icon_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'icon.png')
        return QIcon(icon_path) if os.path.exists(icon_path) else QgsProcessingProvider.icon(self)

    def loadAlgorithms(self):
        self.addAlgorithm(HydroTorrensReliefAlgorithm())
        self.addAlgorithm(HydroTorrensWatershedAlgorithm())
        self.addAlgorithm(HydroTorrensStationsAlgorithm())