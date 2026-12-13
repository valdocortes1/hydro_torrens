# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Selección Espacial de Estaciones IDEAM y Polígonos de Thiessen: HydroTorrens
 Archivo: core/spatial_selection.py

 Determina las estaciones hidrometeorológicas de influencia sobre una cuenca
 delimitada, garantizando rigor geodésico y geométrico sin dependencias
 frágiles (opera 100 % sobre GDAL/OGR, NumPy y SciPy incluidos en OSGeo4W):
   - Valida que el CRS de la cuenca sea proyectado métrico (jamás calcula
     áreas o buffers en grados).
   - Transforma estaciones WGS84 (EPSG:4326) al CRS de la cuenca con orden
     tradicional (lon, lat -> X, Y) seguro para GDAL 3.x / PROJ 9+.
   - Combina 3 criterios de influencia:
       1. Radio de influencia adaptativo R = max(15 km, 1.5 * sqrt(A_km2))
          o distancia fija definida por el usuario, con fallback k-NN si
          no hay estaciones dentro del buffer.
       2. Polígonos de Voronoi / Thiessen con bounding box extendido
          4x(cuenca U estaciones) para incluir estaciones externas sin
          regiones infinitas ni recorte prematuro.
       3. Verificación orográfica contra [Z_min, Z_max] del MDE recortado
          (alerta si |Delta Z| supera el umbral configurable, ej. 500 m).
   - Exporta capas vectoriales limpias en GeoPackage (.gpkg) con atributos
     completos sin truncamiento de nombres de campo.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from pathlib import Path
from typing import Callable, Iterable, Optional

import numpy as np
from osgeo import gdal, ogr, osr
from scipy.spatial import Voronoi

from .station_catalog import (
    IDEAM_ENTITY_DEFAULT,
    PRECIPITATION_CATEGORIES,
    StationCatalog,
    StationRecord,
)


@dataclass
class SelectedStation:
    """Estación IDEAM evaluada espacialmente respecto a una cuenca delimitada."""

    code: str
    name: str
    category: str
    technology: str
    state: str
    install_date: str
    suspend_date: str
    altitude_m: Optional[float]
    lat: float
    lon: float
    department: str
    municipality: str
    hydro_subzone: str
    region_idf: Optional[str]
    is_automatic: bool
    is_active: bool
    x_m: float
    y_m: float
    inside_basin: bool
    distance_km: float
    thiessen_area_km2: float
    thiessen_weight: float
    thiessen_weight_pct: float
    altitude_diff_m: Optional[float]
    altitude_alert: bool
    selection_reason: str
    included: bool = True
    entity: str = IDEAM_ENTITY_DEFAULT
    is_ideam: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


def _create_wgs84_to_target_transform(target_wkt: str) -> osr.CoordinateTransformation:
    """Crea transformación WGS84 (lon, lat) -> CRS métrico de la cuenca."""
    src_srs = osr.SpatialReference()
    src_srs.ImportFromEPSG(4326)
    src_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

    dst_srs = osr.SpatialReference()
    dst_srs.ImportFromWkt(target_wkt)
    dst_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

    if dst_srs.IsGeographic():
        raise ValueError(
            "La capa de cuenca está en coordenadas geográficas (grados). "
            "Reproyéctala a un CRS métrico proyectado (p. ej. EPSG:9377) antes "
            "de calcular áreas de influencia y polígonos de Thiessen."
        )

    return osr.CoordinateTransformation(src_srs, dst_srs)


def _extract_dem_elevation_stats(
    dem_path: Optional[str | Path],
) -> tuple[Optional[float], Optional[float], Optional[float]]:
    """Extrae (z_min, z_max, z_mean) en metros del MDE recortado a la cuenca."""
    if not dem_path:
        return None, None, None
    path = Path(dem_path)
    if not path.is_file():
        return None, None, None

    ds = gdal.Open(str(path), gdal.GA_ReadOnly)
    if ds is None:
        return None, None, None
    try:
        band = ds.GetRasterBand(1)
        arr = band.ReadAsArray().astype(np.float64)
        nodata = band.GetNoDataValue()
        mask = np.isfinite(arr)
        if nodata is not None:
            mask &= arr != nodata
        valid = arr[mask]
        if valid.size == 0:
            return None, None, None
        return float(np.min(valid)), float(np.max(valid)), float(np.mean(valid))
    finally:
        ds = None


def _build_ogr_polygon(coords: list[tuple[float, float]]) -> ogr.Geometry:
    """Construye un polígono OGR cerrado y válido desde vértices (x, y)."""
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in coords:
        ring.AddPoint_2D(float(x), float(y))
    if coords and coords[0] != coords[-1]:
        ring.AddPoint_2D(float(coords[0][0]), float(coords[0][1]))
    poly = ogr.Geometry(ogr.wkbPolygon)
    poly.AddGeometry(ring)
    if not poly.IsValid():
        poly = poly.Buffer(0)
    return poly


def _resolve_writable_gpkg_path(output_gpkg_path: str | Path) -> Path:
    """
    Devuelve una ruta .gpkg escribible en Windows aun si QGIS mantiene abierto
    un handle SQLite en el archivo original (evita WinError 32 al recalcular).
    """
    out_path = Path(output_gpkg_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if not out_path.exists():
        return out_path

    # Intentar eliminar el GPKG previo limpiamente
    try:
        drv = ogr.GetDriverByName("GPKG")
        if drv is not None:
            drv.DeleteDataSource(str(out_path))
        if out_path.exists():
            out_path.unlink()
        for sidecar in (out_path.with_name(out_path.name + "-wal"), out_path.with_name(out_path.name + "-shm")):
            if sidecar.exists():
                sidecar.unlink()
        return out_path
    except OSError:
        # El archivo sigue bloqueado por el pool SQLite/OGR de QGIS: versionar
        stem = out_path.stem
        suffix = out_path.suffix or ".gpkg"
        for idx in range(2, 100):
            cand = out_path.with_name(f"{stem}_v{idx}{suffix}")
            if not cand.exists():
                return cand
            try:
                cand.unlink()
                return cand
            except OSError:
                continue
        raise PermissionError(
            f"No se pudo sobrescribir '{out_path.name}' ni crear una versión alterna porque QGIS bloquea los archivos."
        )


def _extract_polygonal_geometry(geom: Optional[ogr.Geometry]) -> Optional[ogr.Geometry]:
    """Conserva únicamente componentes poligonales (descarta líneas/puntos residuales)."""
    if geom is None or geom.IsEmpty():
        return None
    flat_type = ogr.GT_Flatten(geom.GetGeometryType())
    if flat_type in (ogr.wkbPolygon, ogr.wkbMultiPolygon):
        return geom
    if flat_type == ogr.wkbGeometryCollection:
        multi = ogr.Geometry(ogr.wkbMultiPolygon)
        for i in range(geom.GetGeometryCount()):
            sub = geom.GetGeometryRef(i)
            sub_type = ogr.GT_Flatten(sub.GetGeometryType())
            if sub_type == ogr.wkbPolygon:
                multi.AddGeometry(sub.Clone())
            elif sub_type == ogr.wkbMultiPolygon:
                for j in range(sub.GetGeometryCount()):
                    multi.AddGeometry(sub.GetGeometryRef(j).Clone())
        return None if multi.IsEmpty() else multi
    return None


class StationSpatialSelector:
    """Motor espacial para estaciones IDEAM de influencia y polígonos de Thiessen."""

    @staticmethod
    def adaptive_buffer_km(
        area_km2: float,
        min_km: float = 15.0,
        max_km: float = 60.0,
        factor: float = 1.5,
    ) -> float:
        """Radio de búsqueda adaptativo R = clip(factor * sqrt(A), min_km, max_km)."""
        if area_km2 <= 0:
            return float(min_km)
        radius = max(float(min_km), float(factor) * math.sqrt(float(area_km2)))
        return min(radius, float(max_km))

    @staticmethod
    def read_basin_geometry(
        basin_shp_path: str | Path,
        dem_path: Optional[str | Path] = None,
    ) -> tuple[ogr.Geometry, str, float, tuple[Optional[float], Optional[float], Optional[float]]]:
        """
        Lee el polígono de la cuenca delimitada, valida CRS proyectado métrico,
        calcula su área (km²) y opcionalmente extrae cotas [Zmin, Zmax, Zmed] del MDE.
        """
        path = Path(basin_shp_path)
        if not path.is_file():
            raise FileNotFoundError(f"No se encontró la capa de cuenca: {path.as_posix()}")

        ds = ogr.Open(str(path), 0)
        if ds is None:
            raise RuntimeError(f"OGR no pudo abrir la capa de cuenca: {path.as_posix()}")

        try:
            layer = ds.GetLayer(0)
            srs = layer.GetSpatialRef()
            if srs is None:
                raise ValueError(
                    "La capa de cuenca no tiene CRS definido (.prj). "
                    "Define un CRS métrico antes de analizar estaciones."
                )
            if srs.IsGeographic():
                raise ValueError(
                    "La capa de cuenca está en coordenadas geográficas (grados). "
                    "Reproyéctala a un CRS métrico proyectado (p. ej. EPSG:9377)."
                )
            crs_wkt = srs.ExportToWkt()

            union_geom: Optional[ogr.Geometry] = None
            for feat in layer:
                geom = feat.GetGeometryRef()
                if geom is None or geom.IsEmpty():
                    continue
                cloned = geom.Clone()
                cloned.FlattenTo2D()
                if not cloned.IsValid():
                    cloned = cloned.Buffer(0)
                union_geom = cloned if union_geom is None else union_geom.Union(cloned)

            if union_geom is None or union_geom.IsEmpty():
                raise ValueError("La capa de cuenca no contiene geometrías poligonales válidas.")

            area_km2 = float(union_geom.GetArea()) / 1_000_000.0
            if area_km2 <= 0.0:
                raise ValueError("El área de la cuenca es nula o inválida.")

            z_stats = _extract_dem_elevation_stats(dem_path)
            return union_geom, crs_wkt, area_km2, z_stats
        finally:
            ds = None

    @staticmethod
    def compute_thiessen_polygons(
        points_xy: list[tuple[str, float, float]],
        basin_geom: ogr.Geometry,
    ) -> tuple[dict[str, float], dict[str, float], dict[str, ogr.Geometry]]:
        """
        Calcula polígonos de Voronoi / Thiessen exactos recortados al polígono
        de la cuenca, garantizando suma de pesos igual a 1.0 y manejo seguro de
        estaciones externas (1, 2, 3 o N estaciones).

        :param points_xy: lista de (codigo, x_m, y_m) en el CRS métrico de la cuenca.
        :param basin_geom: geometría poligonal OGR de la cuenca.
        :return: (weights_dict, areas_km2_dict, clipped_cells_ogr_dict)
        """
        if not points_xy:
            return {}, {}, {}

        # Deduplicar por código de estación antes de construir Voronoi:
        # evita que un mismo código duplicado (p. ej. catálogo externo con filas
        # repetidas) parta su propia celda y sobrescriba cells[code] dejando
        # media cuenca sin cobertura y sumas > 100 %.
        unique_pts: list[tuple[str, float, float]] = []
        seen_codes: set[str] = set()
        for code, x, y in points_xy:
            code_key = str(code).strip()
            if not code_key or code_key in seen_codes:
                continue
            seen_codes.add(code_key)
            unique_pts.append((code_key, float(x), float(y)))

        if not unique_pts:
            return {}, {}, {}

        work_basin = basin_geom.Clone()
        work_basin.FlattenTo2D()
        if not work_basin.IsValid():
            work_basin = work_basin.Buffer(0)

        basin_area_m2 = float(work_basin.GetArea())
        if basin_area_m2 <= 0.0:
            raise ValueError("La geometría de la cuenca tiene área cero.")

        # Caso especial: 1 sola estación única domina el 100 % de la cuenca
        if len(unique_pts) == 1:
            code = unique_pts[0][0]
            return (
                {code: 1.0},
                {code: basin_area_m2 / 1_000_000.0},
                {code: work_basin},
            )

        # Deduplicar coordenadas idénticas entre estaciones DISTINTAS (perturbación
        # sub-milimétrica para que Voronoi no degenere cuando dos estaciones con
        # códigos diferentes comparten torre/coordenadas)
        codes: list[str] = []
        coords_list: list[list[float]] = []
        seen_xy: set[tuple[float, float]] = set()
        for idx, (code, x, y) in enumerate(unique_pts):
            key = (round(x, 3), round(y, 3))
            px, py = x, y
            if key in seen_xy:
                px += 1e-3 * (idx + 1)
                py += 1e-3 * (idx + 1)
            seen_xy.add((round(px, 3), round(py, 3)))
            codes.append(code)
            coords_list.append([px, py])

        pts = np.asarray(coords_list, dtype=np.float64)

        # Bounding box combinado (cuenca U estaciones) expandido 4x para evitar
        # regiones infinitas incluso con estaciones lejanas fuera de la cuenca.
        b_minx, b_maxx, b_miny, b_maxy = work_basin.GetEnvelope()
        minx = min(b_minx, float(np.min(pts[:, 0])))
        maxx = max(b_maxx, float(np.max(pts[:, 0])))
        miny = min(b_miny, float(np.min(pts[:, 1])))
        maxy = max(b_maxy, float(np.max(pts[:, 1])))
        span = max(maxx - minx, maxy - miny, 10_000.0)
        pad = 4.0 * span

        aux_pts = np.array(
            [
                [minx - pad, miny - pad],
                [maxx + pad, miny - pad],
                [maxx + pad, maxy + pad],
                [minx - pad, maxy + pad],
                [0.5 * (minx + maxx), miny - pad],
                [0.5 * (minx + maxx), maxy + pad],
                [minx - pad, 0.5 * (miny + maxy)],
                [maxx + pad, 0.5 * (miny + maxy)],
            ],
            dtype=np.float64,
        )

        all_pts = np.vstack([pts, aux_pts])
        vor = Voronoi(all_pts)

        areas_m2: dict[str, float] = {}
        cells: dict[str, ogr.Geometry] = {}

        for i, code in enumerate(codes):
            region_idx = vor.point_region[i]
            vertex_indices = vor.regions[region_idx]
            if not vertex_indices or -1 in vertex_indices:
                # Fallback geométrico de seguridad (no debería ocurrir con 8 auxiliares)
                areas_m2[code] = 0.0
                continue

            ring_coords = [
                (float(vor.vertices[v_idx][0]), float(vor.vertices[v_idx][1]))
                for v_idx in vertex_indices
            ]
            vor_poly = _build_ogr_polygon(ring_coords)
            clipped = _extract_polygonal_geometry(vor_poly.Intersection(work_basin))
            if clipped is None or clipped.IsEmpty():
                areas_m2[code] = 0.0
                continue

            area_val = float(clipped.GetArea())
            if area_val > 1e-6:
                areas_m2[code] = area_val
                cells[code] = clipped
            else:
                areas_m2[code] = 0.0

        total_assigned = sum(areas_m2.values())
        weights: dict[str, float] = {}
        areas_km2: dict[str, float] = {}
        for code in codes:
            a_m2 = areas_m2.get(code, 0.0)
            areas_km2[code] = a_m2 / 1_000_000.0
            weights[code] = (a_m2 / total_assigned) if total_assigned > 0.0 else 0.0

        return weights, areas_km2, cells

    @classmethod
    def select_influence_stations(
        cls,
        basin_shp_path: str | Path,
        *,
        catalog_path: Optional[str | Path] = None,
        dem_path: Optional[str | Path] = None,
        categories: Optional[Iterable[str]] = PRECIPITATION_CATEGORIES,
        states: Optional[Iterable[str]] = ("Activa",),
        only_automatic: bool = False,
        only_ideam: bool = True,
        buffer_km: Optional[float] = None,
        max_altitude_diff_m: float = 500.0,
        min_fallback_k: int = 3,
        only_thiessen_positive: bool = True,
        log_callback: Optional[Callable[[str], None]] = None,
    ) -> dict:
        """
        Ejecuta el flujo completo de selección espacial de estaciones de
        influencia y cálculo de polígonos de Thiessen sobre una cuenca.

        :return: dict con 'basin', 'catalog_audit', 'parameters', 'warnings',
                 'stations' (lista de SelectedStation), 'cells_ogr' (dict
                 codigo -> ogr.Geometry) y 'crs_wkt'.
        """
        def log(msg: str) -> None:
            if log_callback:
                log_callback(msg)

        basin_geom, crs_wkt, area_km2, (z_min, z_max, z_mean) = cls.read_basin_geometry(
            basin_shp_path, dem_path=dem_path
        )
        eff_buffer_km = (
            float(buffer_km)
            if buffer_km is not None and buffer_km > 0
            else cls.adaptive_buffer_km(area_km2)
        )
        log(
            f"Cuenca cargada: área = {area_km2:.2f} km² | radio de búsqueda = {eff_buffer_km:.1f} km"
        )

        records, audit = StationCatalog.load(catalog_path)
        if audit["invalid_geo_count"] > 0 or audit.get("duplicate_codes_removed", 0) > 0:
            dup_removed = int(audit.get("duplicate_codes_removed", 0))
            dup_msg = (
                f", {dup_removed} registros duplicados consolidados"
                if dup_removed > 0
                else ""
            )
            log(
                f"Catálogo CNE_IDEAM: {audit['valid_records']} estaciones válidas "
                f"({audit['invalid_geo_count']} descartadas por coordenada fuera de Colombia"
                f"{dup_msg})."
            )

        filtered = StationCatalog.filter_records(
            records,
            categories=categories,
            states=states,
            only_automatic=only_automatic,
            only_ideam=only_ideam,
        )
        if not filtered:
            raise ValueError(
                "Ninguna estación del catálogo cumple los filtros seleccionados "
                "(categoría / estado / tecnología / entidad)."
            )

        transform = _create_wgs84_to_target_transform(crs_wkt)
        buffer_m = eff_buffer_km * 1000.0

        projected_all: list[tuple[StationRecord, float, float, bool, float]] = []
        candidates: list[tuple[StationRecord, float, float, bool, float]] = []

        for rec in filtered:
            x_m, y_m, _ = transform.TransformPoint(rec.lon, rec.lat)
            pt = ogr.Geometry(ogr.wkbPoint)
            pt.AddPoint_2D(x_m, y_m)
            inside = bool(basin_geom.Contains(pt) or basin_geom.Touches(pt))
            dist_m = 0.0 if inside else float(basin_geom.Distance(pt))
            entry = (rec, float(x_m), float(y_m), inside, dist_m / 1000.0)
            projected_all.append(entry)
            if inside or dist_m <= buffer_m:
                candidates.append(entry)

        warnings: list[str] = []
        used_fallback = False

        if not candidates:
            used_fallback = True
            projected_all.sort(key=lambda item: item[4])
            k = max(1, min(int(min_fallback_k), len(projected_all)))
            candidates = projected_all[:k]
            warnings.append(
                f"No se encontraron estaciones dentro del radio de {eff_buffer_km:.1f} km; "
                f"se activó respaldo k-NN con las {k} estaciones más cercanas "
                f"(distancia máxima {candidates[-1][4]:.1f} km)."
            )
            log(f"Aviso: {warnings[-1]}")

        # Garantizar códigos únicos en candidatos (blindaje ante catálogos externos)
        unique_candidates: list[tuple[StationRecord, float, float, bool, float]] = []
        seen_cand_codes: set[str] = set()
        for item in candidates:
            if item[0].code in seen_cand_codes:
                continue
            seen_cand_codes.add(item[0].code)
            unique_candidates.append(item)
        candidates = unique_candidates

        internal_count = sum(1 for item in candidates if item[3])
        if internal_count == 0 and not used_fallback:
            warnings.append(
                "No existen estaciones dentro del polígono de la cuenca; "
                "el análisis se basa exclusivamente en estaciones vecinas externas."
            )

        points_xy = [(rec.code, x_m, y_m) for rec, x_m, y_m, _, _ in candidates]
        weights, areas_km2, cells_ogr = cls.compute_thiessen_polygons(points_xy, basin_geom)

        selected_list: list[SelectedStation] = []
        for rec, x_m, y_m, inside, dist_km in candidates:
            w = weights.get(rec.code, 0.0)
            a_km2 = areas_km2.get(rec.code, 0.0)
            if only_thiessen_positive and not inside and w <= 0.0:
                continue

            alt_diff: Optional[float] = None
            alt_alert = False
            if rec.altitude_m is not None and z_min is not None and z_max is not None:
                if rec.altitude_m < z_min:
                    alt_diff = rec.altitude_m - z_min
                elif rec.altitude_m > z_max:
                    alt_diff = rec.altitude_m - z_max
                else:
                    alt_diff = 0.0
                alt_alert = abs(alt_diff) > float(max_altitude_diff_m)

            if inside:
                reason = "Interna"
            elif used_fallback:
                reason = "k-NN Respaldo"
            elif w > 0.0:
                reason = "Thiessen"
            else:
                reason = "Buffer (peso 0)"

            selected_list.append(
                SelectedStation(
                    code=rec.code,
                    name=rec.name,
                    category=rec.category,
                    technology=rec.technology,
                    state=rec.state,
                    install_date=rec.install_date,
                    suspend_date=rec.suspend_date,
                    altitude_m=rec.altitude_m,
                    lat=rec.lat,
                    lon=rec.lon,
                    department=rec.department,
                    municipality=rec.municipality,
                    hydro_subzone=rec.hydro_subzone,
                    region_idf=rec.region_idf,
                    is_automatic=rec.is_automatic,
                    is_active=rec.is_active,
                    x_m=x_m,
                    y_m=y_m,
                    inside_basin=inside,
                    distance_km=dist_km,
                    thiessen_area_km2=a_km2,
                    thiessen_weight=w,
                    thiessen_weight_pct=w * 100.0,
                    altitude_diff_m=alt_diff,
                    altitude_alert=alt_alert,
                    selection_reason=reason,
                    included=bool(inside or w > 0.0),
                    entity=rec.entity,
                    is_ideam=rec.is_ideam,
                )
            )

        selected_list.sort(key=lambda s: (-s.thiessen_weight, s.distance_km))
        active_cells = {
            st.code: cells_ogr[st.code]
            for st in selected_list
            if st.code in cells_ogr and st.thiessen_weight > 0.0
        }

        alt_alerts = sum(1 for st in selected_list if st.altitude_alert)
        if alt_alerts > 0:
            warnings.append(
                f"{alt_alerts} estación(es) superan la diferencia altitudinal de "
                f"{max_altitude_diff_m:.0f} m respecto al rango [{z_min:.0f}, {z_max:.0f}] m de la cuenca."
            )

        third_party_sel = sum(1 for st in selected_list if not st.is_ideam)
        if third_party_sel > 0:
            warnings.append(
                f"{third_party_sel} estación(es) pertenecen a terceras entidades / convenios "
                "(p. ej. Cenicafé, CAR, EPM, CVC, particulares). Si alguna no tiene serie al "
                "cargar CSV/API en 5.2, los polígonos de Thiessen se ajustarán automáticamente "
                "con las estaciones que sí aporten datos."
            )

        log(
            f"Selección completada: {len(selected_list)} estación(es) de influencia "
            f"({internal_count} internas, suma de pesos = {sum(s.thiessen_weight_pct for s in selected_list):.2f}%)."
        )

        return {
            "basin": {
                "area_km2": area_km2,
                "z_min_m": z_min,
                "z_max_m": z_max,
                "z_mean_m": z_mean,
            },
            "catalog_audit": audit,
            "parameters": {
                "buffer_km": eff_buffer_km,
                "auto_buffer": buffer_km is None or buffer_km <= 0,
                "categories": list(categories) if categories else [],
                "states": list(states) if states else [],
                "only_automatic": only_automatic,
                "only_ideam": bool(only_ideam),
                "max_altitude_diff_m": float(max_altitude_diff_m),
                "only_thiessen_positive": only_thiessen_positive,
            },
            "warnings": warnings,
            "stations": selected_list,
            "cells_ogr": active_cells,
            "crs_wkt": crs_wkt,
        }

    @classmethod
    def recompute_weights_for_subset(
        cls,
        basin_shp_path: str | Path,
        stations: list[SelectedStation],
        included_codes: set[str],
    ) -> tuple[list[SelectedStation], dict[str, ogr.Geometry], str]:
        """
        Recalcula los pesos de Thiessen cuando el usuario activa o desactiva
        manualmente estaciones en la tabla interactiva.
        """
        basin_geom, crs_wkt, _, _ = cls.read_basin_geometry(basin_shp_path)
        dedup_stations: list[SelectedStation] = []
        seen_st_codes: set[str] = set()
        for st in stations:
            if st.code in seen_st_codes:
                continue
            seen_st_codes.add(st.code)
            dedup_stations.append(st)

        active_pts = [
            (st.code, st.x_m, st.y_m)
            for st in dedup_stations
            if st.code in included_codes
        ]
        weights, areas_km2, cells_ogr = cls.compute_thiessen_polygons(active_pts, basin_geom)

        updated: list[SelectedStation] = []
        for st in dedup_stations:
            is_inc = st.code in included_codes
            w = weights.get(st.code, 0.0) if is_inc else 0.0
            a_km2 = areas_km2.get(st.code, 0.0) if is_inc else 0.0
            updated.append(
                SelectedStation(
                    **{
                        **st.to_dict(),
                        "included": is_inc,
                        "thiessen_weight": w,
                        "thiessen_weight_pct": w * 100.0,
                        "thiessen_area_km2": a_km2,
                    }
                )
            )
        updated.sort(key=lambda s: (not s.included, -s.thiessen_weight, s.distance_km))
        active_cells = {
            st.code: cells_ogr[st.code]
            for st in updated
            if st.included and st.code in cells_ogr and st.thiessen_weight > 0.0
        }
        return updated, active_cells, crs_wkt

    @staticmethod
    def export_stations_gpkg(
        stations: list[SelectedStation],
        crs_wkt: str,
        output_gpkg_path: str | Path,
    ) -> str:
        """Exporta las estaciones de influencia a GeoPackage (.gpkg)."""
        out_path = _resolve_writable_gpkg_path(output_gpkg_path)

        driver = ogr.GetDriverByName("GPKG")
        ds = driver.CreateDataSource(str(out_path))
        if ds is None:
            raise RuntimeError(f"No se pudo crear el GeoPackage: {out_path.as_posix()}")

        try:
            srs = osr.SpatialReference()
            srs.ImportFromWkt(crs_wkt)
            layer = ds.CreateLayer("estaciones_influencia", srs, ogr.wkbPoint)

            fields_spec = [
                ("codigo", ogr.OFTString, 16),
                ("nombre", ogr.OFTString, 120),
                ("entidad", ogr.OFTString, 90),
                ("es_ideam", ogr.OFTInteger, 0),
                ("categoria", ogr.OFTString, 50),
                ("tecnologia", ogr.OFTString, 60),
                ("estado", ogr.OFTString, 30),
                ("f_instal", ogr.OFTString, 16),
                ("f_susp", ogr.OFTString, 16),
                ("altitud_m", ogr.OFTReal, 0),
                ("latitud", ogr.OFTReal, 0),
                ("longitud", ogr.OFTReal, 0),
                ("depto", ogr.OFTString, 60),
                ("municipio", ogr.OFTString, 60),
                ("subzona", ogr.OFTString, 90),
                ("region_idf", ogr.OFTString, 8),
                ("en_cuenca", ogr.OFTInteger, 0),
                ("dist_km", ogr.OFTReal, 0),
                ("area_km2", ogr.OFTReal, 0),
                ("peso_w", ogr.OFTReal, 0),
                ("peso_pct", ogr.OFTReal, 0),
                ("delta_z_m", ogr.OFTReal, 0),
                ("alerta_z", ogr.OFTInteger, 0),
                ("motivo", ogr.OFTString, 30),
                ("incluida", ogr.OFTInteger, 0),
            ]
            for name, ftype, width in fields_spec:
                fdef = ogr.FieldDefn(name, ftype)
                if width > 0:
                    fdef.SetWidth(width)
                layer.CreateField(fdef)

            defn = layer.GetLayerDefn()
            for st in stations:
                feat = ogr.Feature(defn)
                pt = ogr.Geometry(ogr.wkbPoint)
                pt.AddPoint_2D(st.x_m, st.y_m)
                feat.SetGeometry(pt)
                feat.SetField("codigo", st.code)
                feat.SetField("nombre", st.name)
                feat.SetField("entidad", st.entity)
                feat.SetField("es_ideam", 1 if st.is_ideam else 0)
                feat.SetField("categoria", st.category)
                feat.SetField("tecnologia", st.technology)
                feat.SetField("estado", st.state)
                feat.SetField("f_instal", st.install_date)
                feat.SetField("f_susp", st.suspend_date)
                if st.altitude_m is not None:
                    feat.SetField("altitud_m", float(st.altitude_m))
                feat.SetField("latitud", float(st.lat))
                feat.SetField("longitud", float(st.lon))
                feat.SetField("depto", st.department)
                feat.SetField("municipio", st.municipality)
                feat.SetField("subzona", st.hydro_subzone)
                feat.SetField("region_idf", st.region_idf or "")
                feat.SetField("en_cuenca", 1 if st.inside_basin else 0)
                feat.SetField("dist_km", round(st.distance_km, 4))
                feat.SetField("area_km2", round(st.thiessen_area_km2, 4))
                feat.SetField("peso_w", round(st.thiessen_weight, 6))
                feat.SetField("peso_pct", round(st.thiessen_weight_pct, 2))
                if st.altitude_diff_m is not None:
                    feat.SetField("delta_z_m", round(st.altitude_diff_m, 2))
                feat.SetField("alerta_z", 1 if st.altitude_alert else 0)
                feat.SetField("motivo", st.selection_reason)
                feat.SetField("incluida", 1 if st.included else 0)
                layer.CreateFeature(feat)
                feat = None
        finally:
            ds = None

        return out_path.as_posix()

    @staticmethod
    def export_thiessen_gpkg(
        stations: list[SelectedStation],
        cells_ogr: dict[str, ogr.Geometry],
        crs_wkt: str,
        output_gpkg_path: str | Path,
    ) -> str:
        """Exporta los polígonos de Thiessen recortados a la cuenca (.gpkg)."""
        out_path = _resolve_writable_gpkg_path(output_gpkg_path)

        driver = ogr.GetDriverByName("GPKG")
        ds = driver.CreateDataSource(str(out_path))
        if ds is None:
            raise RuntimeError(f"No se pudo crear el GeoPackage: {out_path.as_posix()}")

        try:
            srs = osr.SpatialReference()
            srs.ImportFromWkt(crs_wkt)
            layer = ds.CreateLayer("thiessen_cuenca", srs, ogr.wkbMultiPolygon)

            fields_spec = [
                ("codigo", ogr.OFTString, 16),
                ("nombre", ogr.OFTString, 120),
                ("estado", ogr.OFTString, 30),
                ("categoria", ogr.OFTString, 50),
                ("region_idf", ogr.OFTString, 8),
                ("area_km2", ogr.OFTReal, 0),
                ("peso_w", ogr.OFTReal, 0),
                ("peso_pct", ogr.OFTReal, 0),
            ]
            for name, ftype, width in fields_spec:
                fdef = ogr.FieldDefn(name, ftype)
                if width > 0:
                    fdef.SetWidth(width)
                layer.CreateField(fdef)

            station_map = {st.code: st for st in stations}
            defn = layer.GetLayerDefn()

            for code, geom in cells_ogr.items():
                st = station_map.get(code)
                if st is None or geom is None or geom.IsEmpty():
                    continue
                poly_geom = _extract_polygonal_geometry(geom.Clone())
                if poly_geom is None:
                    continue
                if ogr.GT_Flatten(poly_geom.GetGeometryType()) == ogr.wkbPolygon:
                    multi = ogr.Geometry(ogr.wkbMultiPolygon)
                    multi.AddGeometry(poly_geom)
                    poly_geom = multi

                feat = ogr.Feature(defn)
                feat.SetGeometry(poly_geom)
                feat.SetField("codigo", st.code)
                feat.SetField("nombre", st.name)
                feat.SetField("estado", st.state)
                feat.SetField("categoria", st.category)
                feat.SetField("region_idf", st.region_idf or "")
                feat.SetField("area_km2", round(st.thiessen_area_km2, 4))
                feat.SetField("peso_w", round(st.thiessen_weight, 6))
                feat.SetField("peso_pct", round(st.thiessen_weight_pct, 2))
                layer.CreateFeature(feat)
                feat = None
        finally:
            ds = None

        return out_path.as_posix()
