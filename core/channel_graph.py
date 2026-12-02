# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Grafo de Red de Drenaje y Cauce Principal: HydroTorrens
 Archivo: core/channel_graph.py

 Reconstruye la topología de la Red de Drenaje (que SAGA entrega como
 tramos independientes entre confluencias, sin garantía de orientación
 consistente) como un grafo NO dirigido -- válido porque una red D8 sin
 canales trenzados es un árbol, sin ciclos -- y encuentra el Cauce
 Principal como el camino más largo (por longitud acumulada) desde el
 punto de drenaje (la salida/outlet) hasta la cabecera más distante.

 Para emparejar los extremos de los segmentos sin comparar cada uno
 contra todos los demás (O(n²)), los extremos se indexan en una grilla
 hash por coordenadas redondeadas a una tolerancia de snapping.
-------------------------------------------------------------------------------
"""

import os
import math
import shutil
import tempfile
from collections import defaultdict
from osgeo import gdal, ogr, osr


CHANNEL_SMOOTH_LEVELS = [
    (1, "Suave (1 iteración)"),
    (2, "Moderado (2 iteraciones — Recomendado)"),
    (3, "Alto (3 iteraciones)"),
]


def _closest_point_on_polyline(px: float, py: float, poly: list[tuple[float, float]]) -> tuple[float, float, float]:
    """Retorna (cx, cy, dist) del punto más cercano sobre una polilínea 2D."""
    best_x, best_y = poly[0]
    best_d2 = (px - best_x) ** 2 + (py - best_y) ** 2
    for i in range(len(poly) - 1):
        ax, ay = poly[i]
        bx, by = poly[i + 1]
        vx, vy = bx - ax, by - ay
        seg_len2 = vx * vx + vy * vy
        if seg_len2 <= 1e-18:
            cx, cy = ax, ay
        else:
            t = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / seg_len2))
            cx = ax + t * vx
            cy = ay + t * vy
        d2 = (px - cx) ** 2 + (py - cy) ** 2
        if d2 < best_d2:
            best_d2 = d2
            best_x, best_y = cx, cy
    return best_x, best_y, math.sqrt(best_d2)


def smooth_polyline_chaikin_anchored(
    coords: list[tuple[float, float]],
    iterations: int = 2,
    max_offset: float | None = None,
) -> list[tuple[float, float]]:
    """
    Suavizado cartográfico Chaikin con anclaje estricto de los nodos extremos
    (cabeceras y confluencias permanecen 100 % fijos) y tope opcional de
    desplazamiento máximo respecto a la traza original (evita desviar el cauce
    hacia las laderas del MDE).
    """
    orig = [(float(p[0]), float(p[1])) for p in coords]
    if len(orig) <= 2 or iterations <= 0:
        return orig

    pts = list(orig)
    for _ in range(int(iterations)):
        n = len(pts)
        if n <= 2:
            break
        nxt: list[tuple[float, float]] = [pts[0]]
        for i in range(n - 1):
            ax, ay = pts[i]
            bx, by = pts[i + 1]
            qx, qy = 0.75 * ax + 0.25 * bx, 0.75 * ay + 0.25 * by
            rx, ry = 0.25 * ax + 0.75 * bx, 0.25 * ay + 0.75 * by
            if i == 0:
                nxt.append((rx, ry))
            elif i == n - 2:
                nxt.append((qx, qy))
            else:
                nxt.append((qx, qy))
                nxt.append((rx, ry))
        nxt.append(pts[-1])
        pts = nxt

    if max_offset is not None and max_offset > 0.0 and len(pts) > 2:
        clamped: list[tuple[float, float]] = [pts[0]]
        lim = float(max_offset)
        for px, py in pts[1:-1]:
            cx, cy, dist = _closest_point_on_polyline(px, py, orig)
            if dist > lim and dist > 1e-12:
                ratio = lim / dist
                clamped.append((cx + (px - cx) * ratio, cy + (py - cy) * ratio))
            else:
                clamped.append((px, py))
        clamped.append(pts[-1])
        pts = clamped

    return pts


def _polyline_length(pts: list[tuple[float, float]]) -> float:
    return sum(
        math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
        for i in range(len(pts) - 1)
    )


def smooth_channel_network_shapefile(
    input_shp_path: str,
    output_shp_path: str | None = None,
    *,
    iterations: int = 2,
    max_offset: float | None = None,
    dem_path: str | None = None,
    log_callback=None,
) -> dict:
    """
    Suaviza las geometrías de una Red de Drenaje (.shp) preservando intactos
    los nodos extremos de cada tramo (confluencias/cabeceras) y todos los campos
    de atributos. Si `output_shp_path` es None o coincide con `input_shp_path`,
    actualiza el shapefile de forma atómica en sitio.
    """
    if not os.path.isfile(input_shp_path):
        raise FileNotFoundError(f"No se encontró la Red de Drenaje a suavizar: {input_shp_path}")

    if max_offset is None and dem_path and os.path.isfile(dem_path):
        dem_ds = gdal.Open(dem_path)
        if dem_ds is not None:
            gt = dem_ds.GetGeoTransform()
            px = 0.5 * (abs(float(gt[1])) + abs(float(gt[5])))
            if px > 0.0:
                max_offset = 0.75 * px
            dem_ds = None

    in_place = output_shp_path is None or (
        os.path.abspath(output_shp_path) == os.path.abspath(input_shp_path)
    )
    tmp_dir = tempfile.mkdtemp(prefix="ht_smooth_") if in_place else None
    target_path = (
        os.path.join(tmp_dir, os.path.basename(input_shp_path))
        if in_place
        else output_shp_path
    )

    in_ds = ogr.Open(input_shp_path, 0)
    if in_ds is None:
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        raise RuntimeError(f"No se pudo abrir la Red de Drenaje para suavizar: {input_shp_path}")

    try:
        in_lyr = in_ds.GetLayer(0)
        srs = in_lyr.GetSpatialRef()
        geom_type = in_lyr.GetGeomType()
        in_defn = in_lyr.GetLayerDefn()

        shp_drv = ogr.GetDriverByName("ESRI Shapefile")
        if os.path.exists(target_path):
            shp_drv.DeleteDataSource(target_path)
        os.makedirs(os.path.dirname(target_path) or ".", exist_ok=True)
        out_ds = shp_drv.CreateDataSource(target_path)
        out_lyr = out_ds.CreateLayer(in_lyr.GetName(), srs=srs, geom_type=geom_type)

        for idx in range(in_defn.GetFieldCount()):
            out_lyr.CreateField(in_defn.GetFieldDefn(idx))
        out_defn = out_lyr.GetLayerDefn()

        len_before = 0.0
        len_after = 0.0
        smoothed_count = 0

        def _smooth_single_line(g_line) -> ogr.Geometry:
            nonlocal len_before, len_after, smoothed_count
            pts_in = [(g_line.GetX(i), g_line.GetY(i)) for i in range(g_line.GetPointCount())]
            len_before += _polyline_length(pts_in)
            pts_out = smooth_polyline_chaikin_anchored(
                pts_in, iterations=iterations, max_offset=max_offset
            )
            len_after += _polyline_length(pts_out)
            if len(pts_in) > 2:
                smoothed_count += 1
            new_g = ogr.Geometry(ogr.wkbLineString)
            for x, y in pts_out:
                new_g.AddPoint_2D(x, y)
            return new_g

        for feat in in_lyr:
            new_feat = ogr.Feature(out_defn)
            for idx in range(in_defn.GetFieldCount()):
                new_feat.SetField(idx, feat.GetField(idx))
            geom = feat.GetGeometryRef()
            if geom is not None:
                flat = ogr.GT_Flatten(geom.GetGeometryType())
                if flat == ogr.wkbLineString:
                    new_feat.SetGeometry(_smooth_single_line(geom))
                elif flat == ogr.wkbMultiLineString:
                    ml = ogr.Geometry(ogr.wkbMultiLineString)
                    for g_i in range(geom.GetGeometryCount()):
                        ml.AddGeometry(_smooth_single_line(geom.GetGeometryRef(g_i)))
                    new_feat.SetGeometry(ml)
                else:
                    new_feat.SetGeometry(geom.Clone())
            out_lyr.CreateFeature(new_feat)
            new_feat = None

        out_ds = None
        in_ds = None

        if in_place:
            src_base = os.path.splitext(target_path)[0]
            dst_base = os.path.splitext(input_shp_path)[0]
            for ext in (".shp", ".shx", ".dbf", ".prj", ".cpg", ".qpj"):
                sf = src_base + ext
                df = dst_base + ext
                if os.path.exists(sf):
                    shutil.move(sf, df)
            final_path = input_shp_path
        else:
            final_path = target_path
    finally:
        in_ds = None
        if tmp_dir and os.path.isdir(tmp_dir):
            shutil.rmtree(tmp_dir, ignore_errors=True)

    result = {
        "output_path": final_path,
        "features_smoothed": smoothed_count,
        "iterations": int(iterations),
        "max_offset": round(float(max_offset), 3) if max_offset is not None else None,
        "length_before_km": round(len_before / 1000.0, 4),
        "length_after_km": round(len_after / 1000.0, 4),
    }
    if log_callback:
        off_txt = f", tope Δ ≤ {result['max_offset']:.2f} m" if result["max_offset"] else ""
        log_callback(
            f"✨ Red de Drenaje suavizada ({smoothed_count} tramos, Chaikin {iterations} iter.{off_txt}; "
            f"confluencias preservadas; Lt {result['length_before_km']:.2f} → {result['length_after_km']:.2f} km).",
            88,
        )
    return result


class ChannelGraph:
    """Grafo no dirigido de la Red de Drenaje, para hallar el Cauce Principal."""

    def __init__(self, snap_tolerance: float = 0.01):
        """
        :param snap_tolerance: distancia máxima (en unidades del CRS de la
            red) para considerar que dos extremos de segmentos distintos
            son el mismo nodo (confluencia). Los tramos de SAGA comparten
            vértice exacto en las confluencias, así que un valor pequeño
            basta; se deja configurable por si la red viene de otra fuente
            con vértices ligeramente desalineados.
        """
        self.snap_tolerance = snap_tolerance
        self._grid_size = max(snap_tolerance, 1e-9) * 4  # celda de la grilla hash
        self._node_coords = {}                 # node_id -> (x, y)
        self._grid_index = defaultdict(list)   # (cell_x, cell_y) -> [node_id, ...]
        self._adjacency = defaultdict(list)    # node_id -> [(neighbor_id, length, order, geom_wkt, is_reversed), ...]
        self._next_node_id = 0

    # -------------------------------------------------------------------
    # CONSTRUCCIÓN DEL GRAFO
    # -------------------------------------------------------------------
    def _cell_key(self, x: float, y: float):
        return (math.floor(x / self._grid_size), math.floor(y / self._grid_size))

    def _get_or_create_node(self, x: float, y: float) -> int:
        """Empareja (x, y) con un nodo existente dentro de la tolerancia, o crea uno nuevo."""
        cx, cy = self._cell_key(x, y)
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for node_id in self._grid_index.get((gx, gy), []):
                    nx, ny = self._node_coords[node_id]
                    if math.hypot(nx - x, ny - y) <= self.snap_tolerance:
                        return node_id

        node_id = self._next_node_id
        self._next_node_id += 1
        self._node_coords[node_id] = (x, y)
        self._grid_index[(cx, cy)].append(node_id)
        return node_id

    def build_from_shapefile(self, network_shp_path: str, order_field: str = None,
                              log_callback=None):
        """Carga los segmentos de la Red de Drenaje (ya recortada a la cuenca) y arma el grafo."""
        ds = ogr.Open(network_shp_path)
        if ds is None:
            raise FileNotFoundError(f"No se pudo abrir la Red de Drenaje: {network_shp_path}")
        layer = ds.GetLayer(0)

        if order_field is None:
            order_field = self._detect_order_field(layer)

        segment_count = 0
        for feature in layer:
            geom = feature.GetGeometryRef()
            if geom is None or geom.GetPointCount() < 2:
                continue

            start = geom.GetPoint(0)
            end = geom.GetPoint(geom.GetPointCount() - 1)

            start_node = self._get_or_create_node(start[0], start[1])
            end_node = self._get_or_create_node(end[0], end[1])

            if start_node == end_node:
                continue  # segmento degenerado (bucle de longitud ~0)

            length = geom.Length()
            order_value = feature.GetField(order_field) if order_field else None
            geom_wkt = geom.ExportToWkt()

            # Se registra la arista en ambos sentidos. is_reversed indica,
            # para ESE sentido de recorrido, si hay que invertir el orden
            # nativo de los vértices de la geometría (start->end tal como
            # fue digitalizada) para que coincida con la dirección en la
            # que se está recorriendo el grafo.
            self._adjacency[start_node].append((end_node, length, order_value, geom_wkt, False))
            self._adjacency[end_node].append((start_node, length, order_value, geom_wkt, True))
            segment_count += 1

        ds = None

        if segment_count == 0:
            raise ValueError("La Red de Drenaje no tiene tramos válidos para construir el grafo.")

        if log_callback:
            log_callback(
                f"🕸️ Grafo de la Red de Drenaje: {segment_count} tramos, "
                f"{len(self._node_coords)} nodos (confluencias/cabeceras)."
            )

    @staticmethod
    def _detect_order_field(layer) -> str:
        layer_defn = layer.GetLayerDefn()
        for i in range(layer_defn.GetFieldCount()):
            name = layer_defn.GetFieldDefn(i).GetName().upper()
            if "ORDER" in name or "STRAHLER" in name:
                return layer_defn.GetFieldDefn(i).GetName()
        return None

    # -------------------------------------------------------------------
    # BÚSQUEDA DEL NODO DE SALIDA Y DEL CAUCE PRINCIPAL
    # -------------------------------------------------------------------
    def find_nearest_node(self, x: float, y: float) -> int:
        """Nodo del grafo más cercano a una coordenada (para ubicar la salida/outlet)."""
        best_node = None
        best_dist = float("inf")
        for node_id, (nx, ny) in self._node_coords.items():
            dist = math.hypot(nx - x, ny - y)
            if dist < best_dist:
                best_dist = dist
                best_node = node_id
        return best_node

    def find_main_channel(self, pour_x: float, pour_y: float, log_callback=None) -> dict:
        """
        Encuentra el Cauce Principal como el camino más largo (por longitud
        acumulada de tramos) desde el nodo de salida (más cercano al punto
        de drenaje) hasta la cabecera más distante, recorriendo el árbol
        de la red con una búsqueda en profundidad (DFS, pila explícita
        para no depender del límite de recursión de Python) sin repetir
        nodos -- válido porque la red D8 no tiene ciclos.

        :return: dict con 'length' (longitud total, unidades del CRS de la
            red), 'path_nodes' (node_id en orden salida->cabecera),
            'geometries_wkt' (lista de (wkt, is_reversed) por tramo
            recorrido, en orden salida->cabecera), 'outlet_node',
            'headwater_node' y sus coordenadas.
        """
        outlet_node = self.find_nearest_node(pour_x, pour_y)
        if outlet_node is None:
            raise ValueError(
                "No se encontró ningún nodo de la Red de Drenaje cerca del punto de "
                "drenaje. Verifique que el punto esté sobre la Red de Drenaje recortada."
            )

        best = {"length": -1.0, "path_nodes": [outlet_node], "geometries_wkt": []}

        stack = [(outlet_node, 0.0, [outlet_node], [], frozenset({outlet_node}))]
        while stack:
            node, acc_length, path_nodes, path_geoms, visited = stack.pop()

            neighbors = [n for n in self._adjacency.get(node, []) if n[0] not in visited]

            if not neighbors:
                # Nodo hoja (cabecera): candidato a Cauce Principal si es
                # el camino más largo encontrado hasta ahora.
                if acc_length > best["length"]:
                    best = {
                        "length": acc_length,
                        "path_nodes": path_nodes,
                        "geometries_wkt": path_geoms,
                    }
                continue

            for neighbor_id, seg_length, order_value, geom_wkt, is_reversed in neighbors:
                stack.append((
                    neighbor_id,
                    acc_length + seg_length,
                    path_nodes + [neighbor_id],
                    path_geoms + [(geom_wkt, is_reversed)],
                    visited | {neighbor_id},
                ))

        if best["length"] < 0:
            raise ValueError("No se pudo trazar un Cauce Principal desde el punto de drenaje.")

        headwater_node = best["path_nodes"][-1]

        if log_callback:
            log_callback(
                f"🏞️ Cauce Principal encontrado: {best['length']:.1f} m "
                f"({len(best['geometries_wkt'])} tramos), desde la salida hasta la cabecera."
            )

        return {
            "length": best["length"],
            "path_nodes": best["path_nodes"],
            "geometries_wkt": best["geometries_wkt"],
            "outlet_node": outlet_node,
            "headwater_node": headwater_node,
            "outlet_coords": self._node_coords[outlet_node],
            "headwater_coords": self._node_coords[headwater_node],
        }

    def main_channel_ordered_points(self, main_channel_result: dict) -> list:
        """
        Convierte el resultado de find_main_channel() en una lista de
        coordenadas (x, y) ordenadas de CABECERA a SALIDA -- el orden
        convencional para perfiles longitudinales (se lee de aguas arriba
        hacia aguas abajo) -- concatenando los tramos y corrigiendo la
        orientación de cada uno según cómo se recorrió en el DFS.
        """
        points = []
        # geometries_wkt está en orden salida->cabecera (así se acumuló
        # en el DFS); se recorre al revés para entregar cabecera->salida.
        for geom_wkt, is_reversed in reversed(main_channel_result["geometries_wkt"]):
            geom = ogr.CreateGeometryFromWkt(geom_wkt)
            coords = [geom.GetPoint(i)[:2] for i in range(geom.GetPointCount())]

            # is_reversed==True significa que, en el sentido salida->cabecera
            # del DFS, el orden nativo de la geometría (start->end tal como
            # fue digitalizada) YA iba cabecera->salida; por lo tanto, para
            # el sentido cabecera->salida que se arma acá, NO hay que
            # invertirlo. Y viceversa cuando is_reversed==False.
            if not is_reversed:
                coords = list(reversed(coords))

            if points:
                last_x, last_y = points[-1]
                first_x, first_y = coords[0]
                if math.hypot(last_x - first_x, last_y - first_y) <= self.snap_tolerance:
                    coords = coords[1:]  # evita duplicar el vértice de unión

            points.extend(coords)
        return points

    def save_main_channel_shapefile(self, main_channel_result: dict, srs_wkt: str,
                                     output_shp_path: str, log_callback=None) -> str:
        """
        Exporta el Cauce Principal (resultado de find_main_channel) como
        un único LineString en un Shapefile, ordenado de cabecera a
        salida -- para poder cargarlo en QGIS y resaltarlo visualmente
        sobre la Red de Drenaje completa.
        """
        ordered_points = self.main_channel_ordered_points(main_channel_result)
        if len(ordered_points) < 2:
            raise ValueError("El Cauce Principal no tiene suficientes vértices para exportarse.")

        srs = osr.SpatialReference()
        if srs_wkt:
            srs.ImportFromWkt(srs_wkt)

        line = ogr.Geometry(ogr.wkbLineString)
        for x, y in ordered_points:
            line.AddPoint(x, y)

        shp_driver = ogr.GetDriverByName("ESRI Shapefile")
        if os.path.exists(output_shp_path):
            shp_driver.DeleteDataSource(output_shp_path)
        out_ds = shp_driver.CreateDataSource(output_shp_path)
        out_layer = out_ds.CreateLayer(
            "cauce_principal", srs=srs if srs_wkt else None, geom_type=ogr.wkbLineString
        )
        out_layer.CreateField(ogr.FieldDefn("length_km", ogr.OFTReal))

        feature = ogr.Feature(out_layer.GetLayerDefn())
        feature.SetGeometry(line)
        feature.SetField("length_km", main_channel_result["length"] / 1000.0)
        out_layer.CreateFeature(feature)

        feature = None
        out_ds = None

        if not os.path.exists(output_shp_path):
            raise FileNotFoundError(f"No se pudo escribir el Cauce Principal en: {output_shp_path}")

        if log_callback:
            log_callback("🏞️ Cauce Principal exportado como capa vectorial.")

        return output_shp_path