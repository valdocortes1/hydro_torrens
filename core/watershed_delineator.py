# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Delimitador de Cuencas: HydroTorrens
 Archivo: core/watershed_delineator.py

 Convierte el ráster booleano de "Upslope Area" (SAGA ta_hydrology 4) en
 un polígono único de cuenca: vectoriza con GDAL (gdal.Polygonize) y
 disuelve manualmente con OGR (Geometry.Union) las celdas con valor 1,
 evitando depender de processing.run("gdal:polygonize"/"native:dissolve")
 por la misma razón que el resto del plugin: no atarse a IDs de algoritmo
 que pueden variar entre versiones de QGIS/GDAL.

 También genera el punto de drenaje como una capa vectorial propia, para
 resaltarlo en el mapa junto al polígono de cuenca resultante.
-------------------------------------------------------------------------------
"""

import os
import numpy as np
from osgeo import gdal, ogr, osr


class WatershedDelineator:
    """Vectoriza y disuelve el ráster de Upslope Area en un polígono de cuenca."""

    @staticmethod
    def _perimeter(geom) -> float:
        """Perímetro robusto para Polygon o MultiPolygon (suma de anillos)."""
        geom_type = geom.GetGeometryType()
        if geom_type in (ogr.wkbMultiPolygon, ogr.wkbMultiPolygon25D):
            return sum(
                WatershedDelineator._perimeter(geom.GetGeometryRef(i))
                for i in range(geom.GetGeometryCount())
            )
        total = 0.0
        for i in range(geom.GetGeometryCount()):
            ring = geom.GetGeometryRef(i)
            total += ring.Length()
        return total

    @staticmethod
    def polygonize_and_dissolve(area_raster_path: str, output_shp_path: str,
                                 pour_x: float = None, pour_y: float = None,
                                 min_contribution_pct: float = None,
                                 log_callback=None) -> str:
        """
        Vectoriza el ráster de Upslope Area y disuelve las celdas aportantes
        en un único polígono de cuenca, con área/perímetro calculados en las
        unidades del CRS del DEM.

        Cuando SAGA Upslope Area se ejecuta en modo continuo (MFD / D-Infinity),
        el ráster contiene porcentajes de aporte (0–100%). Si `min_contribution_pct`
        se indica (p. ej. 50.0 %), solo se incluyen las celdas con aporte >= umbral,
        evitando fugas difusas (1–5%) hacia subcuencas vecinas.
        """
        if log_callback:
            log_callback("🔷 Vectorizando área de cuenca (ráster → polígono)...", 92)

        src_ds = gdal.Open(area_raster_path)
        if src_ds is None:
            raise FileNotFoundError(f"No se pudo abrir el ráster de cuenca: {area_raster_path}")

        band = src_ds.GetRasterBand(1)
        srs_wkt = src_ds.GetProjection()
        srs = osr.SpatialReference()
        if srs_wkt:
            srs.ImportFromWkt(srs_wkt)

        # Binarización segura: si el ráster es continuo (0–100 % por MFD/D-Inf)
        # aplicar umbral min_contribution_pct para evitar capturar subcuencas aledañas.
        arr = band.ReadAsArray().astype(float)
        nodata = band.GetNoDataValue()
        valid = np.isfinite(arr)
        if nodata is not None:
            valid &= (arr != nodata)

        max_val = float(np.max(arr[valid])) if np.any(valid) else 0.0
        if min_contribution_pct is not None and max_val > 1.5:
            thr = float(min_contribution_pct)
            bin_arr = np.where(valid & (arr >= thr), 1, 0).astype(np.uint8)
            if log_callback:
                log_callback(
                    f"🛡️ Filtro anti-fuga MFD aplicado: solo celdas con aporte ≥ {thr:.0f}%.", 93
                )
        else:
            bin_arr = np.where(valid & (arr > 0.0), 1, 0).astype(np.uint8)

        mem_r_drv = gdal.GetDriverByName("MEM")
        bin_ds = mem_r_drv.Create("", src_ds.RasterXSize, src_ds.RasterYSize, 1, gdal.GDT_Byte)
        bin_ds.SetGeoTransform(src_ds.GetGeoTransform())
        if srs_wkt:
            bin_ds.SetProjection(srs_wkt)
        bin_band = bin_ds.GetRasterBand(1)
        bin_band.SetNoDataValue(0)
        bin_band.WriteArray(bin_arr)

        mem_driver = ogr.GetDriverByName("Memory")
        mem_ds = mem_driver.CreateDataSource("mem_polygonize")
        mem_layer = mem_ds.CreateLayer("area", srs=srs if srs_wkt else None)
        mem_layer.CreateField(ogr.FieldDefn("DN", ogr.OFTInteger))

        gdal.Polygonize(bin_band, bin_band, mem_layer, 0, [], callback=None)
        bin_ds = None

        if log_callback:
            log_callback("🔗 Disolviendo celdas de cuenca en un único polígono...", 95)

        union_geom = None
        for feat in mem_layer:
            dn_value = feat.GetField("DN")
            if dn_value:  # distinto de 0 y de None
                geom = feat.GetGeometryRef()
                if geom is None:
                    continue
                union_geom = geom.Clone() if union_geom is None else union_geom.Union(geom)

        if union_geom is None:
            raise ValueError(
                "No se generó ningún polígono de cuenca. Verifique que el punto de "
                "drenaje esté ubicado sobre la red hidrológica y dentro del área del DEM."
            )

        shp_driver = ogr.GetDriverByName("ESRI Shapefile")
        if os.path.exists(output_shp_path):
            shp_driver.DeleteDataSource(output_shp_path)
        out_ds = shp_driver.CreateDataSource(output_shp_path)
        out_layer = out_ds.CreateLayer("cuenca", srs=srs if srs_wkt else None, geom_type=ogr.wkbPolygon)

        out_layer.CreateField(ogr.FieldDefn("area_m2", ogr.OFTReal))
        out_layer.CreateField(ogr.FieldDefn("area_km2", ogr.OFTReal))
        out_layer.CreateField(ogr.FieldDefn("perim_m", ogr.OFTReal))
        out_layer.CreateField(ogr.FieldDefn("perim_km", ogr.OFTReal))
        out_layer.CreateField(ogr.FieldDefn("pour_x", ogr.OFTReal))
        out_layer.CreateField(ogr.FieldDefn("pour_y", ogr.OFTReal))

        area_m2 = union_geom.GetArea()
        perim_m = WatershedDelineator._perimeter(union_geom)

        feature = ogr.Feature(out_layer.GetLayerDefn())
        feature.SetGeometry(union_geom)
        feature.SetField("area_m2", area_m2)
        feature.SetField("area_km2", area_m2 / 1_000_000.0)
        feature.SetField("perim_m", perim_m)
        feature.SetField("perim_km", perim_m / 1000.0)
        if pour_x is not None:
            feature.SetField("pour_x", pour_x)
        if pour_y is not None:
            feature.SetField("pour_y", pour_y)
        out_layer.CreateFeature(feature)

        feature = None
        out_ds = None
        mem_ds = None
        src_ds = None

        if not os.path.exists(output_shp_path):
            raise FileNotFoundError(f"No se pudo escribir el polígono de cuenca en: {output_shp_path}")

        if log_callback:
            log_callback(f"✅ Cuenca delimitada: {area_m2 / 1_000_000.0:.2f} km²", 98)

        return output_shp_path

    @staticmethod
    def create_pour_point_layer(pour_x: float, pour_y: float, srs_wkt: str,
                                 output_shp_path: str, log_callback=None) -> str:
        """Genera una capa vectorial de punto único para resaltar el punto de drenaje."""
        srs = osr.SpatialReference()
        if srs_wkt:
            srs.ImportFromWkt(srs_wkt)

        shp_driver = ogr.GetDriverByName("ESRI Shapefile")
        if os.path.exists(output_shp_path):
            shp_driver.DeleteDataSource(output_shp_path)
        out_ds = shp_driver.CreateDataSource(output_shp_path)
        out_layer = out_ds.CreateLayer("punto_drenaje", srs=srs if srs_wkt else None, geom_type=ogr.wkbPoint)

        out_layer.CreateField(ogr.FieldDefn("coord_x", ogr.OFTReal))
        out_layer.CreateField(ogr.FieldDefn("coord_y", ogr.OFTReal))

        point = ogr.Geometry(ogr.wkbPoint)
        point.AddPoint(pour_x, pour_y)

        feature = ogr.Feature(out_layer.GetLayerDefn())
        feature.SetGeometry(point)
        feature.SetField("coord_x", pour_x)
        feature.SetField("coord_y", pour_y)
        out_layer.CreateFeature(feature)

        feature = None
        out_ds = None

        if log_callback:
            log_callback("📍 Punto de drenaje generado como capa vectorial.")

        return output_shp_path