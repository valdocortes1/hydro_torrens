# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Paquete de Interfaz Gráfica: hydro_torrens.gui
 Expone el diálogo HydroTorrensDialog para el controlador principal.
-------------------------------------------------------------------------------
"""

try:
    from .main_dialog import HydroTorrensDialog
    __all__ = ['HydroTorrensDialog']
except Exception as e:
    import logging
    logging.error(f"[HydroTorrens GUI Error] Fallo al importar main_dialog: {str(e)}")