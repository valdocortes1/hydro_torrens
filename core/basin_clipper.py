# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Recortador de Insumos a la Cuenca: HydroTorrens
 Archivo: core/basin_clipper.py

 Recorta el MDE corregido y la Red de Drenaje al polígono de la cuenca
 delimitada (Paso 2), para que los cálculos morfométricos (Paso 3) no
 tengan que procesar el DEM completo. Usa GDAL/OGR directamente:
   - DEM: gdal.Warp con cutline (recorte real por el contorno de la
     cuenca, no solo su bounding box).
   - Red de Drenaje: intersección geométrica por segmento con OGR,
     acelerada con el filtro espacial nativo de OGR (SetSpatialFilter,
     que usa el índice espacial .qix si existe) para descartar de
     entrada los segmentos cuyo bounding box no toca la cuenca, antes
     de calcular la intersección geométrica exacta (la operación cara).
-------------------------------------------------------------------------------
"""

import logging
import os
from osgeo import gdal, ogr

_LOGGER = logging.getLogger(__name__)


class BasinClipper:
    """Recorta rásteres y la Red de Drenaje al polígono de una cuenca."""

    @staticmethod
    def _ensure_spatial_index(shp_path: str, log_callback=None):
        """
        Crea un índice espacial (.qix) sobre un Shapefile si aún no lo
        tiene, para que SetSpatialFilter() en OGR pueda usarlo en vez de
        comparar cada segmento contra todos los demás. Es una optimización,
        no un requisito: si el driver no lo soporta, se continúa sin él.
        """
        qix_path = os.path.splitext(shp_path)[0] + ".qix"
        if os.path.exists(qix_path):
            return

        ds = ogr.Open(shp_path, update=1)
        if ds is None:
            return
        layer = ds.GetLayer(0)
        layer_name = layer.GetName()
        try:
            ds.ExecuteSQL(f'CREATE SPATIAL INDEX ON "{layer_name}"')
            if log_callback:
                log_callback(f"⚡ Índice espacial creado para {os.path.basename(shp_path)}.")
        except Exception as exc:
            _LOGGER.debug("Índice espacial opcional no creado en %s: %s", shp_path, exc)
        finally:
            ds = None

    @staticmethod
    def clip_raster_to_basin(raster_path: str, basin_shp_path: str,
                              output_path: str, log_callback=None) -> str:
        """
        Recorta un ráster (DEM, pendiente, Strahler, etc.) al polígono
        exacto de la cuenca usando gdal.Warp con cutline.
        """
        if log_callback:
            log_callback(f"✂️ Recortando {os.path.basename(raster_path)} a la cuenca...")

        warp_options = gdal.WarpOptions(
            cutlineDSName=basin_shp_path,
            cropToCutline=True,
            dstNodata=-9999,
            multithread=True,
        )
        result_ds = gdal.Warp(output_path, raster_path, options=warp_options)

        if result_ds is None:
            raise RuntimeError(f"gdal.Warp no pudo recortar el ráster: {raster_path}")
        result_ds = None

        if not os.path.exists(output_path):
            raise FileNotFoundError(f"No se generó el ráster recortado en: {output_path}")

        return output_path

    @staticmethod
    def clip_drainage_network(network_shp_path: str, basin_shp_path: str,
                               output_shp_path: str, log_callback=None) -> str:
        """
        Recorta la Red de Drenaje al polígono exacto de la cuenca
        (intersección geométrica, no solo bounding box), conservando
        todos los campos originales (incluido el de Orden de Strahler).
        """
        if log_callback:
            log_callback("✂️ Recortando Red de Drenaje a la cuenca (intersección exacta)...")

        BasinClipper._ensure_spatial_index(network_shp_path, log_callback)

        basin_ds = ogr.Open(basin_shp_path)
        if basin_ds is None:
            raise FileNotFoundError(f"No se pudo abrir el polígono de cuenca: {basin_shp_path}")
        basin_layer = basin_ds.GetLayer(0)
        basin_feature = basin_layer.GetNextFeature()
        if basin_feature is None:
            raise ValueError("El polígono de cuenca no tiene features.")
        basin_geom = basin_feature.GetGeometryRef().Clone()
        # Blindaje: el polígono de cuenca se construye disolviendo muchas
        # celdas vectorizadas (ver watershed_delineator.py); ese proceso
        # puede dejar auto-intersecciones menores que hacen fallar
        # Intersection() silenciosamente (devuelve vacío en vez de error).
        # Buffer(0) es el truco estándar de GEOS para reparar topología.
        if not basin_geom.IsValid():
            if log_callback:
                log_callback("🔧 El polígono de cuenca no era topológicamente válido; reparando con Buffer(0)...")
            basin_geom = basin_geom.Buffer(0)
        srs = basin_layer.GetSpatialRef()

        network_ds = ogr.Open(network_shp_path)
        if network_ds is None:
            raise FileNotFoundError(f"No se pudo abrir la Red de Drenaje: {network_shp_path}")
        network_layer = network_ds.GetLayer(0)

        # --- DIAGNÓSTICO: se registra ANTES de filtrar/intersectar, para
        # distinguir un desajuste de CRS/extensión (causa más probable de
        # 0 tramos) de un simple recorte sin tramos por casualidad. ---
        if log_callback:
            basin_env = basin_geom.GetEnvelope()  # (minX, maxX, minY, maxY)
            network_env = network_layer.GetExtent()  # (minX, maxX, minY, maxY)
            basin_srs = srs.GetAuthorityCode(None) if srs else None
            network_srs_obj = network_layer.GetSpatialRef()
            network_srs = network_srs_obj.GetAuthorityCode(None) if network_srs_obj else None
            log_callback(
                f"🔎 Diagnóstico — CRS Cuenca: {basin_srs or 'sin definir'} | "
                f"CRS Red de Drenaje: {network_srs or 'sin definir'}"
            )
            log_callback(
                f"🔎 Diagnóstico — Extensión Cuenca: "
                f"X[{basin_env[0]:.2f}, {basin_env[1]:.2f}] Y[{basin_env[2]:.2f}, {basin_env[3]:.2f}]"
            )
            log_callback(
                f"🔎 Diagnóstico — Extensión Red de Drenaje: "
                f"X[{network_env[0]:.2f}, {network_env[1]:.2f}] Y[{network_env[2]:.2f}, {network_env[3]:.2f}]"
            )
            no_overlap = (
                basin_env[1] < network_env[0] or basin_env[0] > network_env[1] or
                basin_env[3] < network_env[2] or basin_env[2] > network_env[3]
            )
            if no_overlap:
                log_callback(
                    "⚠️ Diagnóstico — Las extensiones NO se solapan en absoluto. Esto "
                    "apunta a un desajuste de CRS/coordenadas entre la Cuenca y la Red "
                    "de Drenaje (o a que corresponden a corridas distintas del MDE), "
                    "no a un simple recorte sin tramos."
                )

        # Filtro espacial nativo de OGR: usa el índice .qix si existe para
        # descartar de entrada los segmentos cuyo bbox no toca la cuenca.
        # Sigue siendo un filtro por bounding box, por eso cada feature
        # que pasa se interseca igual con la geometría exacta más abajo.
        network_layer.SetSpatialFilter(basin_geom)

        if log_callback:
            candidate_count = network_layer.GetFeatureCount()
            log_callback(f"🔎 Diagnóstico — Tramos candidatos tras el filtro bbox: {candidate_count}")
            network_layer.ResetReading()

        shp_driver = ogr.GetDriverByName("ESRI Shapefile")
        if os.path.exists(output_shp_path):
            shp_driver.DeleteDataSource(output_shp_path)
        out_ds = shp_driver.CreateDataSource(output_shp_path)
        out_layer = out_ds.CreateLayer(
            "red_drenaje_cuenca", srs=srs, geom_type=ogr.wkbLineString
        )

        in_layer_defn = network_layer.GetLayerDefn()
        for i in range(in_layer_defn.GetFieldCount()):
            out_layer.CreateField(in_layer_defn.GetFieldDefn(i))

        clipped_count = 0
        unexpected_geom_count = 0
        for feature in network_layer:
            geom = feature.GetGeometryRef()
            if geom is None:
                continue
            clipped_geom = geom.Intersection(basin_geom)
            if clipped_geom is None or clipped_geom.IsEmpty():
                continue

            # La intersección de una línea con un polígono puede devolver
            # LineString, MultiLineString, o -- si el tramo además TOCA el
            # borde de la cuenca en un punto, sin solo cruzarlo -- una
            # GeometryCollection que mezcla líneas y puntos.
            #
            # IMPORTANTE: los tramos de SAGA vienen como Shapefile
            # "PolyLineZ", que por especificación del formato ESRI
            # siempre reserva un arreglo M (measure) además del Z, aunque
            # no se use -- por eso OGR reporta el tipo como LineStringZM
            # (código ISO 3002), no como LineString simple. Sin
            # GT_Flatten(), esa variante no calza con ninguna comparación
            # de tipo y CADA tramo se descarta como "inesperado", aunque
            # sea una línea perfectamente válida. GT_Flatten() normaliza
            # cualquier variante (Z, M, ZM o la vieja 25D) al tipo base.
            parts = []
            geom_type = ogr.GT_Flatten(clipped_geom.GetGeometryType())
            if geom_type == ogr.wkbMultiLineString:
                for j in range(clipped_geom.GetGeometryCount()):
                    parts.append(clipped_geom.GetGeometryRef(j))
            elif geom_type == ogr.wkbLineString:
                parts.append(clipped_geom)
            elif geom_type == ogr.wkbGeometryCollection:
                for j in range(clipped_geom.GetGeometryCount()):
                    sub_geom = clipped_geom.GetGeometryRef(j)
                    sub_type = ogr.GT_Flatten(sub_geom.GetGeometryType())
                    if sub_type == ogr.wkbLineString:
                        parts.append(sub_geom)
                    elif sub_type == ogr.wkbMultiLineString:
                        for k in range(sub_geom.GetGeometryCount()):
                            parts.append(sub_geom.GetGeometryRef(k))
                    # los componentes de punto (tangencias) se ignoran
            else:
                unexpected_geom_count += 1
                # Se registran en detalle los primeros casos (no todos,
                # para no inundar el log) -- esto es lo que necesitamos
                # ver para saber qué tipo de geometría está devolviendo
                # realmente GEOS en este entorno, en vez de seguir
                # adivinando entre las variantes 2D/25D/ISO.
                if log_callback and unexpected_geom_count <= 5:
                    wkt_preview = clipped_geom.ExportToWkt()
                    if len(wkt_preview) > 200:
                        wkt_preview = wkt_preview[:200] + "..."
                    log_callback(
                        f"🔎 Diagnóstico detallado #{unexpected_geom_count} — "
                        f"geom. de entrada: {geom.GetGeometryName()} "
                        f"({geom.GetPointCount()} pts) | "
                        f"resultado de Intersection(): {clipped_geom.GetGeometryName()} "
                        f"(código {geom_type}, {clipped_geom.GetGeometryCount()} sub-geom., "
                        f"{clipped_geom.GetPointCount()} pts) | WKT: {wkt_preview}"
                    )
                continue  # geometría no reconocida, se descarta

            for part in parts:
                if part.GetPointCount() < 2:
                    continue
                out_feature = ogr.Feature(out_layer.GetLayerDefn())
                out_feature.SetGeometry(part)
                for i in range(in_layer_defn.GetFieldCount()):
                    field_name = in_layer_defn.GetFieldDefn(i).GetName()
                    out_feature.SetField(field_name, feature.GetField(field_name))
                out_layer.CreateFeature(out_feature)
                out_feature = None
                clipped_count += 1

        out_ds = None
        network_ds = None
        basin_ds = None

        if clipped_count == 0:
            raise ValueError(
                "El recorte de la Red de Drenaje no generó ningún tramo dentro de "
                f"la cuenca ({unexpected_geom_count} tramo(s) con geometría inesperada "
                "tras la intersección). Revise las líneas '🔎 Diagnóstico' justo arriba "
                "en el registro: si las extensiones (Cuenca vs. Red de Drenaje) no se "
                "solapan, es un desajuste de CRS o de corridas distintas del MDE; si sí "
                "se solapan pero el conteo de tramos candidatos fue 0 o muy bajo, es más "
                "probable que el punto de drenaje haya quedado fuera de la red visible o "
                "que la Cuenca Delimitada sea demasiado pequeña."
            )

        if log_callback:
            log_callback(f"✅ Red de Drenaje recortada: {clipped_count} tramos dentro de la cuenca.")
            if unexpected_geom_count:
                log_callback(
                    f"ℹ️ Diagnóstico — {unexpected_geom_count} tramo(s) descartado(s) por "
                    "geometría inesperada tras la intersección (probablemente solo tangencias)."
                )

        BasinClipper._ensure_spatial_index(output_shp_path, log_callback)

        return output_shp_path

    @staticmethod
    def clip_polygon_layer(input_shp_path: str, basin_shp_path: str,
                            output_shp_path: str, log_callback=None) -> str:
        """
        Recorta una capa de polígonos (p. ej. Cuencas de Drenaje
        preliminares) al polígono exacto de la Cuenca Delimitada. Misma
        lógica que clip_drainage_network (intersección exacta + GT_Flatten
        para manejar las variantes Z/M/ZM que SAGA suele generar), pero
        para geometrías de polígono en vez de línea.
        """
        if log_callback:
            log_callback(f"✂️ Recortando {os.path.basename(input_shp_path)} a la cuenca...")

        BasinClipper._ensure_spatial_index(input_shp_path, log_callback)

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
        srs = basin_layer.GetSpatialRef()

        input_ds = ogr.Open(input_shp_path)
        if input_ds is None:
            raise FileNotFoundError(f"No se pudo abrir la capa a recortar: {input_shp_path}")
        input_layer = input_ds.GetLayer(0)
        input_layer.SetSpatialFilter(basin_geom)

        shp_driver = ogr.GetDriverByName("ESRI Shapefile")
        if os.path.exists(output_shp_path):
            shp_driver.DeleteDataSource(output_shp_path)
        out_ds = shp_driver.CreateDataSource(output_shp_path)
        out_layer = out_ds.CreateLayer(
            "recorte_poligono", srs=srs if srs else None, geom_type=ogr.wkbPolygon
        )

        in_layer_defn = input_layer.GetLayerDefn()
        for i in range(in_layer_defn.GetFieldCount()):
            out_layer.CreateField(in_layer_defn.GetFieldDefn(i))

        clipped_count = 0
        for feature in input_layer:
            geom = feature.GetGeometryRef()
            if geom is None:
                continue
            clipped_geom = geom.Intersection(basin_geom)
            if clipped_geom is None or clipped_geom.IsEmpty():
                continue

            parts = []
            geom_type = ogr.GT_Flatten(clipped_geom.GetGeometryType())
            if geom_type == ogr.wkbMultiPolygon:
                for j in range(clipped_geom.GetGeometryCount()):
                    parts.append(clipped_geom.GetGeometryRef(j))
            elif geom_type == ogr.wkbPolygon:
                parts.append(clipped_geom)
            elif geom_type == ogr.wkbGeometryCollection:
                for j in range(clipped_geom.GetGeometryCount()):
                    sub_geom = clipped_geom.GetGeometryRef(j)
                    sub_type = ogr.GT_Flatten(sub_geom.GetGeometryType())
                    if sub_type == ogr.wkbPolygon:
                        parts.append(sub_geom)
                    elif sub_type == ogr.wkbMultiPolygon:
                        for k in range(sub_geom.GetGeometryCount()):
                            parts.append(sub_geom.GetGeometryRef(k))
                    # los componentes de línea/punto (tangencias) se ignoran
            else:
                continue  # geometría no reconocida, se descarta

            for part in parts:
                out_feature = ogr.Feature(out_layer.GetLayerDefn())
                out_feature.SetGeometry(part)
                for i in range(in_layer_defn.GetFieldCount()):
                    field_name = in_layer_defn.GetFieldDefn(i).GetName()
                    out_feature.SetField(field_name, feature.GetField(field_name))
                out_layer.CreateFeature(out_feature)
                out_feature = None
                clipped_count += 1

        out_ds = None
        input_ds = None
        basin_ds = None

        if clipped_count == 0:
            raise ValueError(
                f"El recorte de {os.path.basename(input_shp_path)} no generó ningún "
                "polígono dentro de la cuenca."
            )

        if log_callback:
            log_callback(
                f"✅ {os.path.basename(input_shp_path)} recortado: "
                f"{clipped_count} polígono(s) dentro de la cuenca."
            )

        return output_shp_path