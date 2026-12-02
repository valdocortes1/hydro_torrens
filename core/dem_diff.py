# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Analizador de Diferencias del MDE: HydroTorrens
 Archivo: core/dem_diff.py

 Calcula la diferencia (MDE corregido - MDE original) para visualizar en
 qué celdas actuó Fill Sinks y cuánto rellenó cada una. Fill Sinks solo
 SUBE la elevación de las celdas en depresiones (nunca la baja), así que
 el resultado siempre es >= 0 donde hubo cambio.

 El MDE original puede venir en una grilla/resolución levemente distinta
 al corregido (según cómo SAGA reprocese los bordes), así que se
 remuestrea al original a la grilla exacta del corregido con GDAL antes
 de restar celda a celda.
-------------------------------------------------------------------------------
"""

import os
import numpy as np
from osgeo import gdal


class DemDiffAnalyzer:
    """Compara el MDE original contra el corregido (Fill Sinks)."""

    @staticmethod
    def compute_fill_difference(original_dem_path: str, filled_dem_path: str,
                                 output_path: str, min_diff_threshold: float = 0.001,
                                 log_callback=None) -> str:
        """
        Genera un GeoTIFF de una sola banda con la diferencia (relleno,
        en metros) entre el MDE corregido y el original. Las celdas sin
        cambio significativo (diferencia menor a min_diff_threshold)
        quedan en NoData, para que la capa resultante solo muestre las
        zonas realmente modificadas.

        :return: ruta del GeoTIFF de diferencias generado.
        """
        if log_callback:
            log_callback("📉 Calculando diferencia entre MDE original y MDE corregido...", 32)

        original_ds = gdal.Open(original_dem_path)
        filled_ds = gdal.Open(filled_dem_path)
        if original_ds is None or filled_ds is None:
            raise FileNotFoundError("No se pudo abrir el MDE original o el corregido para comparar.")

        filled_gt = filled_ds.GetGeoTransform()
        filled_proj = filled_ds.GetProjection()
        x_size, y_size = filled_ds.RasterXSize, filled_ds.RasterYSize

        # Remuestreo del original a la grilla exacta del corregido, para
        # poder restar celda a celda aunque hayan quedado con extensión
        # o resolución levemente distintas.
        mem_driver = gdal.GetDriverByName("MEM")
        original_resampled = mem_driver.Create("", x_size, y_size, 1, gdal.GDT_Float32)
        original_resampled.SetGeoTransform(filled_gt)
        original_resampled.SetProjection(filled_proj)
        gdal.ReprojectImage(
            original_ds, original_resampled,
            original_ds.GetProjection(), filled_proj,
            gdal.GRA_Bilinear
        )

        original_band = original_resampled.GetRasterBand(1)
        filled_band = filled_ds.GetRasterBand(1)
        original_nodata = original_band.GetNoDataValue()
        filled_nodata = filled_band.GetNoDataValue()

        original_arr = original_band.ReadAsArray().astype(np.float64)
        filled_arr = filled_band.ReadAsArray().astype(np.float64)

        diff = filled_arr - original_arr

        invalid_mask = np.zeros_like(diff, dtype=bool)
        if original_nodata is not None:
            invalid_mask |= (original_arr == original_nodata)
        if filled_nodata is not None:
            invalid_mask |= (filled_arr == filled_nodata)
        invalid_mask |= (np.abs(diff) < min_diff_threshold)

        output_nodata = -9999.0
        diff[invalid_mask] = output_nodata

        driver = gdal.GetDriverByName("GTiff")
        out_ds = driver.Create(
            output_path, x_size, y_size, 1, gdal.GDT_Float32,
            options=["COMPRESS=DEFLATE"]
        )
        out_ds.SetGeoTransform(filled_gt)
        out_ds.SetProjection(filled_proj)
        out_band = out_ds.GetRasterBand(1)
        out_band.WriteArray(diff)
        out_band.SetNoDataValue(output_nodata)
        out_ds.FlushCache()

        modified_cells = int(np.count_nonzero(~invalid_mask))
        total_cells = diff.size
        pct = (100.0 * modified_cells / total_cells) if total_cells else 0.0

        out_ds = None
        original_resampled = None
        original_ds = None
        filled_ds = None

        if not os.path.exists(output_path):
            raise FileNotFoundError(f"No se pudo escribir el ráster de diferencias en: {output_path}")

        if log_callback:
            log_callback(
                f"✅ Zonas modificadas por Fill Sinks: {modified_cells} celdas "
                f"({pct:.2f}% del MDE) con relleno ≥ {min_diff_threshold} m.", 35
            )

        return output_path