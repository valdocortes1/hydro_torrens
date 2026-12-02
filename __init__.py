# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 HydroTorrens — QGIS 4 Plugin Entrypoint (classFactory)
 Author: Edison Osvaldo Olaya Cortes <edison.olaya.ing@gmail.com>
 License: GNU General Public License v2.0 or later (GPL-2.0-or-later)
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import traceback


def classFactory(iface):
    """
    QGIS plugin factory function invoked by the Plugin Manager.

    :param iface: Active QgisInterface instance.
    :return: Initialized HydroTorrens plugin controller.
    """
    from qgis.core import Qgis, QgsMessageLog

    try:
        from .hydro_torrens_main import HydroTorrens
    except Exception as err:
        tb = traceback.format_exc()
        QgsMessageLog.logMessage(
            f"HydroTorrens import error ({type(err).__name__}): {err}\n{tb}",
            "HydroTorrens",
            Qgis.MessageLevel.Critical,
        )
        raise

    return HydroTorrens(iface)
