# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Módulo de Utilidades Auxiliares: hydro_torrens.utils.utils
 Autor: Edison Osvaldo Olaya Cortes
 Email: edison.olaya.ing@gmail.com

 Proporciona herramientas de verificación de capas, manejo de mensajes 
 y validaciones del sistema para evitar fallos de ejecución.
-------------------------------------------------------------------------------
"""

from qgis.core import QgsProject, QgsRasterLayer, QgsMessageLog, Qgis
from qgis.PyQt.QtWidgets import QMessageBox


class HydroUtils:
    """Clase con métodos estáticos auxiliares para el plugin HydroTorrens."""

    @staticmethod
    def log_message(message: str, level: Qgis.MessageLevel = Qgis.MessageLevel.Info):
        """Escribe mensajes en el panel de registros de QGIS (Pestaña HydroTorrens)."""
        QgsMessageLog.logMessage(message, 'HydroTorrens', level)

    @staticmethod
    def validate_raster_layer(layer) -> bool:
        """
        Verifica si la capa proporcionada es una capa Ráster válida y cargada.

        :param layer: Objeto QgsMapLayer a validar.
        :return: True si es una capa ráster válida, False en caso contrario.
        """
        if not layer or not isinstance(layer, QgsRasterLayer) or not layer.isValid():
            return False
        return True

    @staticmethod
    def show_warning(parent, title: str, message: str):
        """Despliega una ventana emergente de advertencia al usuario."""
        QMessageBox.warning(parent, title, message)