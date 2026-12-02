# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Coberturas de la Tierra (IDEAM WFS): HydroTorrens
 Archivo: core/land_cover_fetcher.py

 Conecta al servicio WFS de IDEAM (Cobertura de la Tierra, metodología
 CORINE Land Cover adaptada para Colombia), restringe la consulta al
 área de la Cuenca Delimitada (bounding box, transformado al CRS del
 WFS), recorta exacto a la cuenca y disuelve por el campo de
 clasificación elegido (Nivel 1 a 6, o Código de cobertura).

 Usa el proveedor WFS nativo de QGIS (QgsVectorLayer) para la conexión
 y la transformación de coordenadas -- no HTTP manual -- y OGR/GDAL para
 el recorte geométrico exacto y la disolución, siguiendo el mismo patrón
 ya usado en basin_clipper.py y watershed_delineator.py (incluido el
 manejo GT_Flatten de variantes Z/M/ZM, por si el WFS las entrega así).
-------------------------------------------------------------------------------
"""

import os
from collections import defaultdict

from qgis.core import (
    Qgis, QgsVectorLayer, QgsFeatureRequest, QgsRectangle,
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject, QgsGeometry
)
from osgeo import ogr, osr

from .clc_colors import extract_clc_code, normalize_clc_code, get_clc_name


class LandCoverFetcher:
    """Descarga, recorta y disuelve la Cobertura de la Tierra de IDEAM (WFS)."""

    WFS_URL = "https://visualizador.ideam.gov.co/gisserver/services/Estado_Cobertura_Tierra/MapServer/WFSServer"
    TYPENAME = "Estado_Cobertura_Tierra:Cobertura_de_la_tierra_100K_Periodo_2024_limite_administrativo"
    WFS_CRS_AUTHID = "EPSG:4686"

    # Campos de clasificación disponibles en el WFS de IDEAM, del más
    # general (Nivel 1) al más detallado (Nivel 6), más el código numérico.
    CLASSIFICATION_FIELDS = [
        ("Codigo_y_nombre_nivel_1", "Nivel 1 (general)"),
        ("Codigo_y_nombre_nivel_2", "Nivel 2"),
        ("Codigo_y_nombre_nivel_3", "Nivel 3"),
        ("Codigo_y_nombre_nivel_4", "Nivel 4"),
        ("Codigo_y_nombre_nivel_5", "Nivel 5"),
        ("Codigo_y_nombre_nivel_6", "Nivel 6 (más detallado)"),
        ("Codigo_cobertura", "Código de cobertura (numérico)"),
    ]

    @staticmethod
    def _build_wfs_uri() -> str:
        return (
            "forceInitialGetFeature='false' pagingEnabled='default' "
            "preferCoordinatesForWfsT11='false' restrictToRequestBBOX='1' "
            f"srsname='{LandCoverFetcher.WFS_CRS_AUTHID}' "
            f"typename='{LandCoverFetcher.TYPENAME}' "
            f"url='{LandCoverFetcher.WFS_URL}' version='auto'"
        )

    @staticmethod
    def fetch_clip_and_dissolve(basin_shp_path: str, dissolve_field: str,
                                 output_shp_path: str, log_callback=None) -> str:
        """
        Descarga la Cobertura de la Tierra dentro del área de la Cuenca
        Delimitada, la recorta exacto al polígono, y la disuelve por el
        campo de clasificación indicado (ver CLASSIFICATION_FIELDS).

        :return: ruta del Shapefile disuelto, con campos CATEGORIA
            (texto completo del campo elegido), COD_CLC (código
            numérico extraído) y AREA_KM2.
        """
        # -----------------------------------------------------------
        # 1. Leer el polígono de cuenca (OGR) y su CRS
        # -----------------------------------------------------------
        basin_ds = ogr.Open(basin_shp_path)
        if basin_ds is None:
            raise FileNotFoundError(f"No se pudo abrir el polígono de cuenca: {basin_shp_path}")
        basin_layer = basin_ds.GetLayer(0)
        basin_feature = basin_layer.GetNextFeature()
        if basin_feature is None:
            raise ValueError("El polígono de cuenca no tiene features.")
        basin_geom = basin_feature.GetGeometryRef().Clone()
        if not basin_geom.IsValid():
            basin_geom = basin_geom.Buffer(0)
        basin_srs = basin_layer.GetSpatialRef()
        basin_srs_wkt = basin_srs.ExportToWkt() if basin_srs else None
        basin_ds = None

        if not basin_srs_wkt:
            raise ValueError("El polígono de cuenca no tiene un CRS definido; no se puede transformar al WFS.")

        # -----------------------------------------------------------
        # 2. Transformaciones de coordenadas (CRS cuenca <-> CRS WFS)
        # -----------------------------------------------------------
        basin_crs = QgsCoordinateReferenceSystem()
        basin_crs.createFromWkt(basin_srs_wkt)
        wfs_crs = QgsCoordinateReferenceSystem(LandCoverFetcher.WFS_CRS_AUTHID)

        transform_to_wfs = QgsCoordinateTransform(basin_crs, wfs_crs, QgsProject.instance())
        transform_from_wfs = QgsCoordinateTransform(wfs_crs, basin_crs, QgsProject.instance())

        env = basin_geom.GetEnvelope()  # (minX, maxX, minY, maxY), CRS de la cuenca
        basin_rect = QgsRectangle(env[0], env[2], env[1], env[3])
        try:
            wfs_rect = transform_to_wfs.transformBoundingBox(basin_rect)
        except Exception as exc:
            raise RuntimeError(
                f"No se pudo transformar la extensión de la cuenca al CRS del WFS "
                f"({LandCoverFetcher.WFS_CRS_AUTHID}): {exc}"
            )

        if log_callback:
            log_callback(
                f"🔎 Diagnóstico — BBOX de la cuenca en {LandCoverFetcher.WFS_CRS_AUTHID}: "
                f"X[{wfs_rect.xMinimum():.5f}, {wfs_rect.xMaximum():.5f}] "
                f"Y[{wfs_rect.yMinimum():.5f}, {wfs_rect.yMaximum():.5f}]"
            )

        # -----------------------------------------------------------
        # 3. Conectar al WFS de IDEAM, restringido al bbox de la cuenca
        # -----------------------------------------------------------
        uri = LandCoverFetcher._build_wfs_uri()
        if log_callback:
            log_callback("🌐 Conectando al servicio WFS de IDEAM (Cobertura de la Tierra)...")
            log_callback(f"🔎 Diagnóstico — URI de conexión: {uri}")

        wfs_layer = QgsVectorLayer(uri, "ideam_coberturas_wfs", "WFS")
        if not wfs_layer.isValid():
            raise RuntimeError(
                "No se pudo conectar al servicio WFS de IDEAM (la capa resultó "
                "inválida). Verifique la conexión a internet, que el servicio "
                "esté disponible, y que el 'typename' siga siendo el mismo."
            )

        if dissolve_field not in [f.name() for f in wfs_layer.fields()]:
            available = ", ".join(f.name() for f in wfs_layer.fields())
            raise ValueError(
                f"El campo '{dissolve_field}' no existe en la capa WFS. "
                f"Campos disponibles: {available}"
            )

        if log_callback:
            log_callback(
                "🔎 Diagnóstico — Campos de la capa WFS: "
                + ", ".join(f.name() for f in wfs_layer.fields())
            )

        request = QgsFeatureRequest().setFilterRect(wfs_rect)

        if log_callback:
            log_callback("📥 Descargando y recortando polígonos de cobertura dentro de la cuenca...")

        # -----------------------------------------------------------
        # 4. Descargar, transformar al CRS de la cuenca, e intersectar
        #    exacto con el polígono (GT_Flatten-safe)
        # -----------------------------------------------------------
        mem_driver = ogr.GetDriverByName("Memory")
        mem_ds = mem_driver.CreateDataSource("mem_coberturas")
        mem_srs = osr.SpatialReference()
        mem_srs.ImportFromWkt(basin_srs_wkt)
        mem_layer = mem_ds.CreateLayer("coberturas", srs=mem_srs, geom_type=ogr.wkbPolygon)
        mem_layer.CreateField(ogr.FieldDefn("CATEGORIA", ogr.OFTString))
        mem_layer.CreateField(ogr.FieldDefn("COD_CLC", ogr.OFTString))

        # QGIS 4.0: QgsGeometry.transform() devuelve un enum
        # Qgis.GeometryOperationResult (no necesariamente igual al entero 0
        # como en QGIS 3.x); se acepta cualquiera de las dos formas de
        # "éxito" para no descartar TODAS las geometrías por una
        # comparación enum-vs-int que falla en silencio.
        try:
            transform_ok = Qgis.GeometryOperationResult.Success
        except AttributeError:
            transform_ok = 0

        downloaded_count = 0
        clipped_count = 0
        _seen_categories = set()

        for feature in wfs_layer.getFeatures(request):
            downloaded_count += 1
            qgs_geom = feature.geometry()
            if qgs_geom is None or qgs_geom.isEmpty():
                continue

            qgs_geom_local = QgsGeometry(qgs_geom)
            transform_result = qgs_geom_local.transform(transform_from_wfs)
            if transform_result != transform_ok and transform_result != 0:
                continue  # no se pudo transformar esta geometría, se omite

            ogr_geom = ogr.CreateGeometryFromWkt(qgs_geom_local.asWkt())
            if ogr_geom is None:
                continue

            clipped_geom = ogr_geom.Intersection(basin_geom)
            if clipped_geom is None or clipped_geom.IsEmpty():
                continue

            category_value = feature[dissolve_field]
            category_value = str(category_value) if category_value is not None else ""
            code_value = normalize_clc_code(extract_clc_code(category_value) or category_value)

            if log_callback and category_value not in _seen_categories and len(_seen_categories) < 8:
                _seen_categories.add(category_value)
                cod_cobertura = None
                try:
                    cod_cobertura = feature['Codigo_cobertura']
                except KeyError:
                    pass
                log_callback(
                    f"🔎 Diagnóstico — valor crudo de '{dissolve_field}': "
                    f"{category_value!r} -> código extraído: {code_value!r} | "
                    f"Codigo_cobertura: {cod_cobertura!r}"
                )

            parts = []
            geom_type = ogr.GT_Flatten(clipped_geom.GetGeometryType())
            if geom_type == ogr.wkbMultiPolygon:
                for j in range(clipped_geom.GetGeometryCount()):
                    parts.append(clipped_geom.GetGeometryRef(j))
            elif geom_type == ogr.wkbPolygon:
                parts.append(clipped_geom)
            elif geom_type == ogr.wkbGeometryCollection:
                for j in range(clipped_geom.GetGeometryCount()):
                    sub = clipped_geom.GetGeometryRef(j)
                    sub_type = ogr.GT_Flatten(sub.GetGeometryType())
                    if sub_type == ogr.wkbPolygon:
                        parts.append(sub)
                    elif sub_type == ogr.wkbMultiPolygon:
                        for k in range(sub.GetGeometryCount()):
                            parts.append(sub.GetGeometryRef(k))
            else:
                continue

            for part in parts:
                out_feature = ogr.Feature(mem_layer.GetLayerDefn())
                out_feature.SetGeometry(part)
                out_feature.SetField("CATEGORIA", category_value)
                out_feature.SetField("COD_CLC", code_value)
                mem_layer.CreateFeature(out_feature)
                out_feature = None
                clipped_count += 1

        if log_callback:
            log_callback(
                f"🔎 Diagnóstico — Features descargadas del WFS: {downloaded_count} | "
                f"Polígonos recortados a la cuenca: {clipped_count}"
            )

        if downloaded_count == 0:
            raise ValueError(
                "El servicio WFS no devolvió ninguna feature dentro del área de la "
                "cuenca. Verifique la conexión a internet, que el servicio esté "
                "disponible, y revise el BBOX transformado en el diagnóstico de arriba."
            )
        if clipped_count == 0:
            raise ValueError(
                "Se descargaron features del WFS, pero ninguna generó un polígono "
                "dentro de la cuenca tras el recorte exacto. Verifique que la "
                "transformación de coordenadas sea correcta."
            )

        # -----------------------------------------------------------
        # 5. Disolver por CATEGORIA (unión de geometrías por grupo)
        # -----------------------------------------------------------
        if log_callback:
            log_callback(f"🔗 Disolviendo por '{dissolve_field}'...")

        groups = defaultdict(list)
        mem_layer.ResetReading()
        for feature in mem_layer:
            category = feature.GetField("CATEGORIA")
            code = feature.GetField("COD_CLC")
            geom = feature.GetGeometryRef()
            if geom is None:
                continue
            groups[(category, code)].append(geom.Clone())

        shp_driver = ogr.GetDriverByName("ESRI Shapefile")
        if os.path.exists(output_shp_path):
            shp_driver.DeleteDataSource(output_shp_path)
        out_ds = shp_driver.CreateDataSource(output_shp_path)
        out_layer = out_ds.CreateLayer("cobertura_cuenca", srs=mem_srs, geom_type=ogr.wkbPolygon)
        out_layer.CreateField(ogr.FieldDefn("CATEGORIA", ogr.OFTString))
        out_layer.CreateField(ogr.FieldDefn("COD_CLC", ogr.OFTString))
        out_layer.CreateField(ogr.FieldDefn("NOMBRE", ogr.OFTString))
        out_layer.CreateField(ogr.FieldDefn("AREA_KM2", ogr.OFTReal))

        for (category, code), geoms in groups.items():
            union_geom = geoms[0]
            for g in geoms[1:]:
                union_geom = union_geom.Union(g)

            out_feature = ogr.Feature(out_layer.GetLayerDefn())
            out_feature.SetGeometry(union_geom)
            out_feature.SetField("CATEGORIA", category)
            out_feature.SetField("COD_CLC", code)
            out_feature.SetField("NOMBRE", get_clc_name(code))
            out_feature.SetField("AREA_KM2", union_geom.GetArea() / 1_000_000.0)
            out_layer.CreateFeature(out_feature)
            out_feature = None

        out_ds = None
        mem_ds = None

        if not os.path.exists(output_shp_path):
            raise FileNotFoundError(f"No se pudo escribir la capa de cobertura disuelta en: {output_shp_path}")

        if log_callback:
            log_callback(f"✅ Cobertura de la Tierra lista: {len(groups)} categoría(s) dentro de la cuenca.")

        return output_shp_path