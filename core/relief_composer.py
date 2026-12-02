# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Compositor de Relieve Realista en Capa Única: HydroTorrens
 Archivo: core/relief_composer.py

 Genera UNA sola capa GeoTIFF (RGBA) que combina la rampa de color Terrain
 con un sombreado (hillshade) horneado píxel a píxel, para poder cargar en
 QGIS una única capa "3D" sin necesidad de agrupar dos rásteres ni aplicar
 blend modes en el árbol de capas.

 Limitación a tener en cuenta: el resultado es una imagen RGB "quemada".
 Ya no es un ráster de elevación analizable (no sirve para reclasificar,
 perfiles de elevación, etc.). Si se necesita seguir analizando el DEM,
 conviene conservar también la capa de elevación original.
-------------------------------------------------------------------------------
"""

import os
import numpy as np
from osgeo import gdal


class ReliefComposer:
    """Genera un GeoTIFF RGBA con color de elevación + hillshade horneados."""

    # Misma paleta Terrain usada en HydrologySymbology, como (posición 0-1, R, G, B)
    DEFAULT_STOPS = [
        (0.00, 46, 117, 89),    # Valle Verde   #2e7559
        (0.25, 162, 182, 107),  # Verde claro   #a2b66b
        (0.50, 222, 214, 163),  # Amarillo/Arena #ded6a3
        (0.75, 159, 107, 72),   # Marrón        #9f6b48
        (1.00, 255, 255, 255),  # Blanco Cima   #ffffff
    ]

    @staticmethod
    def _compute_hillshade(elev: np.ndarray, px_size_x: float, px_size_y: float,
                            azimuth: float = 315.0, altitude: float = 45.0,
                            z_factor: float = 1.0) -> np.ndarray:
        """Hillshade clásico (algoritmo de Horn), devuelve valores 0-255."""
        az_rad = np.radians(360.0 - azimuth + 90.0)
        alt_rad = np.radians(altitude)

        dz_dy, dz_dx = np.gradient(elev, px_size_y, px_size_x)
        dz_dx *= z_factor
        dz_dy *= -z_factor  # el eje Y del raster crece hacia abajo

        slope = np.pi / 2.0 - np.arctan(np.sqrt(dz_dx ** 2 + dz_dy ** 2))
        aspect = np.arctan2(dz_dy, -dz_dx)

        hillshade = (
            np.sin(alt_rad) * np.sin(slope)
            + np.cos(alt_rad) * np.cos(slope) * np.cos(az_rad - aspect)
        )
        hillshade = np.clip(hillshade, 0, 1) * 255.0
        return hillshade

    @staticmethod
    def _colorize(elev: np.ndarray, min_val: float, max_val: float,
                   stops=None) -> np.ndarray:
        """Interpola la rampa Terrain sobre la elevación normalizada. Devuelve (H, W, 3) uint8."""
        stops = stops or ReliefComposer.DEFAULT_STOPS
        rng = max(max_val - min_val, 1e-6)
        t = np.clip((elev - min_val) / rng, 0.0, 1.0)

        positions = np.array([s[0] for s in stops])
        rgb = np.empty(t.shape + (3,), dtype=np.float64)
        for ch in range(3):
            values = np.array([s[ch + 1] for s in stops])
            rgb[..., ch] = np.interp(t, positions, values)
        return rgb

    @staticmethod
    def bake_single_layer(dem_path: str, output_path: str,
                           azimuth: float = 315.0, altitude: float = 45.0,
                           z_factor: float = 1.0, hillshade_strength: float = 0.7,
                           log_callback=None) -> str:
        """
        Combina color Terrain + Hillshade en un único GeoTIFF RGBA.

        :param dem_path: Ruta al DEM corregido (ej. salida de Fill Sinks).
        :param output_path: Ruta de salida del GeoTIFF RGBA resultante.
        :param hillshade_strength: 0 = sin sombreado, 1 = multiplicación completa.
        :return: Ruta del GeoTIFF generado.
        """
        if log_callback:
            log_callback("🎨 Horneando color Terrain + Hillshade en una sola capa...", 93)

        src_ds = gdal.Open(dem_path)
        if src_ds is None:
            raise FileNotFoundError(f"No se pudo abrir el DEM: {dem_path}")

        band = src_ds.GetRasterBand(1)
        nodata = band.GetNoDataValue()
        elev = band.ReadAsArray().astype(np.float64)

        gt = src_ds.GetGeoTransform()
        px_size_x = abs(gt[1])
        px_size_y = abs(gt[5])

        valid_mask = np.ones(elev.shape, dtype=bool)
        if nodata is not None:
            valid_mask = elev != nodata

        valid_values = elev[valid_mask]
        if valid_values.size == 0:
            raise ValueError("El DEM no contiene datos válidos (todo NoData).")

        min_val = float(valid_values.min())
        max_val = float(valid_values.max())

        if log_callback:
            log_callback(f"📊 Rango de elevación usado: Z_min={min_val:.2f} m, Z_max={max_val:.2f} m")

        elev_safe = np.where(valid_mask, elev, min_val)

        color_rgb = ReliefComposer._colorize(elev_safe, min_val, max_val)
        hillshade = ReliefComposer._compute_hillshade(
            elev_safe, px_size_x, px_size_y, azimuth, altitude, z_factor
        )

        # Mezcla tipo Multiply, atenuada por hillshade_strength para no oscurecer de más
        factor = 1.0 - hillshade_strength + hillshade_strength * (hillshade / 255.0)
        blended = np.clip(color_rgb * factor[..., None], 0, 255).astype(np.uint8)

        alpha = np.where(valid_mask, 255, 0).astype(np.uint8)

        if log_callback:
            log_callback("💾 Escribiendo GeoTIFF RGBA final...", 97)

        driver = gdal.GetDriverByName("GTiff")
        out_ds = driver.Create(
            output_path, src_ds.RasterXSize, src_ds.RasterYSize, 4,
            gdal.GDT_Byte, options=["COMPRESS=DEFLATE", "PHOTOMETRIC=RGB"]
        )
        out_ds.SetGeoTransform(gt)
        out_ds.SetProjection(src_ds.GetProjection())

        for i in range(3):
            out_band = out_ds.GetRasterBand(i + 1)
            out_band.WriteArray(blended[..., i])
            out_band.SetColorInterpretation(gdal.GCI_RedBand + i)

        alpha_band = out_ds.GetRasterBand(4)
        alpha_band.WriteArray(alpha)
        alpha_band.SetColorInterpretation(gdal.GCI_AlphaBand)

        out_ds.FlushCache()
        out_ds = None
        src_ds = None

        if not os.path.exists(output_path):
            raise FileNotFoundError(f"No se pudo escribir el GeoTIFF en: {output_path}")

        if log_callback:
            log_callback(f"✅ Capa única de relieve realista generada: {output_path}", 99)

        return output_path
