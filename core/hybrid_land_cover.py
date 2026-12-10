# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Cobertura de la Tierra Híbrida de Alta Resolución -> CLC Colombia + CN TR-55
 Archivo: core/hybrid_land_cover.py

 Segunda opción para la Pestaña 4 (especialmente diseñada para microcuencas
 < 10 km², donde CLC IDEAM 1:100 000 con unidad mínima de 25 ha es demasiado
 gruesa):
   1. Lee por streaming remoto (GDAL /vsicurl/ COG) únicamente la ventana de
      la cuenca de ESA WorldCover 2021 v200 (resolución nativa 10 m).
   2. Extrae opcionalmente huellas de edificios, vías (con buffer por jerarquía
      vial), parques, canteras y cuerpos de agua desde OpenStreetMap (Overpass).
   3. Aplica fusión topológica jerárquica (sin solapamientos ni huecos, suma
      exacta = 100 % del área de la cuenca) y homologa todas las coberturas a
      la leyenda oficial CORINE Land Cover adaptada para Colombia (Nivel 1–3).
   4. Calcula opcionalmente el Número de Curva (CN) ponderado por área bajo
      USDA-NRCS TR-55 / NEH Part 630 Cap. 9 (HSG A/B/C/D, AMC-I/II/III, S e Ia).
-------------------------------------------------------------------------------
"""

from __future__ import annotations

from collections import defaultdict
import json
import logging
import math
import os
import tempfile
from typing import Optional

import numpy as np
from osgeo import gdal, ogr, osr
import requests

from .clc_colors import get_clc_name, normalize_clc_code

_LOGGER = logging.getLogger(__name__)


# =====================================================================
# HOMOLOGACIÓN ESA WORLDCOVER 10 m -> CLC COLOMBIA (NIVEL 3)
# Fuente: Zanaga et al. (2022), ESA WorldCover 10 m 2021 v200; IDEAM (2010).
# =====================================================================
WORLDCOVER_TO_CLC3: dict[int, str] = {
    10: "3.1.1",  # Tree cover -> Bosque denso
    20: "3.2.2",  # Shrubland -> Arbustal
    30: "2.3.1",  # Grassland -> Pastos limpios (o 3.2.1 Herbazal si Z >= 3100 m)
    40: "2.1.1",  # Cropland -> Otros cultivos transitorios
    50: "1.1.2",  # Built-up -> Tejido urbano discontinuo
    60: "3.3.3",  # Bare / sparse vegetation -> Tierras desnudas y degradadas
    70: "3.3.5",  # Snow and ice -> Zonas glaciares y nivales
    80: "5.1.2",  # Permanent water bodies -> Lagunas, lagos y ciénagas naturales
    90: "4.1.1",  # Herbaceous wetland -> Zonas pantanosas
    95: "3.1.1",  # Mangroves -> Bosque denso
    100: "3.2.1",  # Moss and lichen -> Herbazal
}

# Nombres oficiales CLC Colombia Nivel 1 y Nivel 2 (IDEAM, 2010)
CLC_NAMES_NIVEL1_2: dict[str, str] = {
    "1": "Territorios artificializados",
    "1.1": "Zonas urbanizadas",
    "1.2": "Zonas industriales o comerciales y redes de comunicación",
    "1.3": "Zonas de extracción minera y escombreras",
    "1.4": "Zonas verdes artificializadas, no agrícolas",
    "2": "Territorios agrícolas",
    "2.1": "Cultivos transitorios",
    "2.2": "Cultivos permanentes",
    "2.3": "Pastos",
    "2.4": "Áreas agrícolas heterogéneas",
    "3": "Bosques y áreas seminaturales",
    "3.1": "Bosques",
    "3.2": "Áreas con vegetación herbácea y/o arbustiva",
    "3.3": "Áreas abiertas, sin o con poca vegetación",
    "4": "Áreas húmedas",
    "4.1": "Áreas húmedas continentales",
    "4.2": "Áreas húmedas costeras",
    "5": "Superficies de agua",
    "5.1": "Aguas continentales",
    "5.2": "Aguas marítimas",
}

# =====================================================================
# NÚMEROS DE CURVA (CN, AMC-II) POR CÓDIGO CLC Y GRUPO HIDROLÓGICO (HSG)
# Fuente: USDA-NRCS TR-55 (1986), NEH Part 630 Cap. 9; Chow et al. (1988).
# Formato: cod_clc -> (HSG_A, HSG_B, HSG_C, HSG_D)
# =====================================================================
CLC_CN_AMC2: dict[str, tuple[float, float, float, float]] = {
    # 1. Territorios artificializados
    "1": (81.0, 88.0, 91.0, 93.0),
    "1.1": (81.0, 88.0, 91.0, 93.0),
    "1.1.1": (89.0, 92.0, 94.0, 95.0),  # Tejido urbano continuo
    "1.1.2": (77.0, 85.0, 90.0, 92.0),  # Tejido urbano discontinuo / edificaciones
    "1.2": (89.0, 92.0, 94.0, 95.0),
    "1.2.1": (85.0, 90.0, 93.0, 94.0),  # Industrial / comercial
    "1.2.2": (94.0, 96.0, 97.0, 98.0),  # Red vial pavimentada / afirmada
    "1.2.3": (89.0, 92.0, 94.0, 95.0),
    "1.2.4": (89.0, 92.0, 94.0, 95.0),
    "1.2.5": (92.0, 95.0, 97.0, 98.0),
    "1.3": (77.0, 86.0, 91.0, 94.0),
    "1.3.1": (77.0, 86.0, 91.0, 94.0),  # Minería / canteras
    "1.3.2": (77.0, 86.0, 91.0, 94.0),  # Disposición de residuos
    "1.4": (39.0, 61.0, 74.0, 80.0),
    "1.4.1": (39.0, 61.0, 74.0, 80.0),  # Zonas verdes urbanas (open space good)
    "1.4.2": (49.0, 69.0, 79.0, 84.0),  # Instalaciones recreativas
    # 2. Territorios agrícolas
    "2": (55.0, 71.0, 80.0, 85.0),
    "2.1": (67.0, 78.0, 85.0, 89.0),
    "2.1.1": (67.0, 78.0, 85.0, 89.0),  # Cultivos transitorios (good)
    "2.1.2": (63.0, 75.0, 83.0, 87.0),
    "2.1.3": (67.0, 78.0, 85.0, 89.0),
    "2.1.4": (67.0, 78.0, 85.0, 89.0),
    "2.1.5": (67.0, 78.0, 85.0, 89.0),
    "2.2": (45.0, 66.0, 77.0, 83.0),    # Cultivos permanentes / frutales / café
    "2.3": (39.0, 61.0, 74.0, 80.0),
    "2.3.1": (39.0, 61.0, 74.0, 80.0),  # Pastos limpios (pasture good)
    "2.3.2": (35.0, 58.0, 72.0, 79.0),  # Pastos arbolados
    "2.3.3": (48.0, 67.0, 77.0, 83.0),  # Pastos enmalezados
    "2.4": (55.0, 71.0, 80.0, 85.0),    # Mosaicos agrícolas
    # 3. Bosques y áreas seminaturales
    "3": (36.0, 60.0, 73.0, 79.0),
    "3.1": (30.0, 55.0, 70.0, 77.0),
    "3.1.1": (30.0, 55.0, 70.0, 77.0),  # Bosque denso (woods good)
    "3.1.2": (36.0, 60.0, 73.0, 79.0),  # Bosque abierto
    "3.1.3": (36.0, 60.0, 73.0, 79.0),  # Bosque fragmentado
    "3.1.4": (30.0, 55.0, 70.0, 77.0),  # Bosque de galería / ripario
    "3.1.5": (34.0, 58.0, 71.0, 78.0),  # Plantación forestal
    "3.2": (38.0, 58.0, 72.0, 79.0),
    "3.2.1": (49.0, 69.0, 79.0, 84.0),  # Herbazal / páramo
    "3.2.2": (30.0, 48.0, 65.0, 73.0),  # Arbustal (brush good)
    "3.2.3": (35.0, 56.0, 70.0, 77.0),  # Vegetación secundaria
    "3.3": (77.0, 86.0, 91.0, 94.0),
    "3.3.1": (77.0, 86.0, 91.0, 94.0),
    "3.3.2": (77.0, 86.0, 91.0, 94.0),
    "3.3.3": (77.0, 86.0, 91.0, 94.0),  # Tierras desnudas y degradadas
    "3.3.4": (77.0, 86.0, 91.0, 94.0),
    "3.3.5": (95.0, 95.0, 95.0, 95.0),  # Zonas glaciares y nivales
    # 4. Áreas húmedas
    "4": (85.0, 85.0, 85.0, 85.0),
    "4.1": (85.0, 85.0, 85.0, 85.0),
    "4.2": (85.0, 85.0, 85.0, 85.0),
    # 5. Superficies de agua
    "5": (98.0, 98.0, 98.0, 98.0),
    "5.1": (98.0, 98.0, 98.0, 98.0),
    "5.2": (98.0, 98.0, 98.0, 98.0),
}

HSG_OPTIONS: list[tuple[str, str]] = [
    ("A", "HSG A — Suelos muy permeables (arenas/gravas profundas)"),
    ("B", "HSG B — Permeabilidad moderada (francos; típico andino)"),
    ("C", "HSG C — Permeabilidad lenta (franco-arcillosos)"),
    ("D", "HSG D — Muy baja permeabilidad (arcillas expansivas / roca)"),
]

# Medio ancho de buffer vial (m) según etiqueta OSM highway (incluye vías rurales/veredales)
OSM_ROAD_HALF_WIDTH_M: dict[str, float] = {
    "motorway": 7.0,
    "trunk": 6.0,
    "primary": 4.5,
    "secondary": 3.5,
    "tertiary": 3.0,
    "residential": 2.5,
    "living_street": 2.4,
    "unclassified": 2.2,
    "road": 2.2,
    "track": 2.0,
    "service": 1.8,
    "pedestrian": 1.8,
}

OVERPASS_ENDPOINTS: tuple[str, ...] = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
)


def truncate_clc_code(code: str, level: int) -> str:
    """Trunca un código CLC normalizado ('3.1.1') al nivel solicitado (1, 2 o 3)."""
    norm = normalize_clc_code(code)
    if not norm:
        return ""
    parts = norm.split(".")
    lvl = max(1, min(int(level), len(parts)))
    return ".".join(parts[:lvl])


def resolve_clc_label(code: str) -> str:
    """Retorna nombre oficial CLC Colombia para cualquier nivel (1, 2 o 3)."""
    norm = normalize_clc_code(code)
    if not norm:
        return "Sin clasificar"
    if norm in CLC_NAMES_NIVEL1_2:
        return CLC_NAMES_NIVEL1_2[norm]
    name = get_clc_name(norm)
    return name if name else f"Cobertura {norm}"


def lookup_clc_cn(code: str, hsg: str = "B") -> Optional[float]:
    """Busca el Número de Curva (AMC-II) de USDA-NRCS TR-55 para un código CLC y HSG."""
    hsg_u = str(hsg or "B").strip().upper()
    idx_map = {"A": 0, "B": 1, "C": 2, "D": 3}
    idx = idx_map.get(hsg_u, 1)

    norm = normalize_clc_code(code)
    if not norm:
        return None
    parts = norm.split(".")
    for n in range(len(parts), 0, -1):
        prefix = ".".join(parts[:n])
        if prefix in CLC_CN_AMC2:
            return float(CLC_CN_AMC2[prefix][idx])
    return None


def compute_weighted_cn(stats: list[dict], hsg: str = "B") -> dict:
    """
    Enriquece cada elemento de `stats` con su CN individual (AMC-II) y calcula
    el CN compuesto ponderado por área, AMC-I (seco), AMC-III (húmedo),
    retención potencial máxima S (mm), abstracción inicial Ia (mm) y % impermeable.
    """
    hsg_u = str(hsg or "B").strip().upper()
    if hsg_u not in ("A", "B", "C", "D"):
        hsg_u = "B"

    total_area = sum(float(s.get("area_km2", 0.0) or 0.0) for s in stats)
    weighted_sum = 0.0
    covered_area = 0.0
    impervious_area = 0.0
    urb_area = 0.0
    urb_cn_sum = 0.0
    nat_area = 0.0
    nat_cn_sum = 0.0

    for item in stats:
        code = str(item.get("code", ""))
        area = float(item.get("area_km2", 0.0) or 0.0)
        cn_val = lookup_clc_cn(code, hsg_u)
        item["cn"] = round(cn_val, 1) if cn_val is not None else None
        norm = normalize_clc_code(code)
        is_urb_clc = norm == "1" or norm.startswith("1.")
        if cn_val is not None and area > 0.0:
            weighted_sum += cn_val * area
            covered_area += area
            if is_urb_clc:
                urb_area += area
                urb_cn_sum += cn_val * area
            else:
                nat_area += area
                nat_cn_sum += cn_val * area
        if norm.startswith(("1.1", "1.2", "5.1")):
            impervious_area += area

    if covered_area <= 0.0:
        return {
            "enabled": True,
            "hsg": hsg_u,
            "cn_amc2": None,
            "cn_amc1": None,
            "cn_amc3": None,
            "retention_s_mm": None,
            "initial_abstraction_ia_mm": None,
            "impervious_pct": 0.0,
            "urban_natural_split": None,
        }

    cn2 = weighted_sum / covered_area
    # Conversiones estándar Chow et al. (1988) / Hawkins (1985)
    cn1 = (4.2 * cn2) / (10.0 - 0.058 * cn2)
    cn3 = (23.0 * cn2) / (10.0 + 0.13 * cn2)
    s_mm = (25400.0 / cn2) - 254.0 if cn2 > 0.0 else 0.0
    ia_mm = 0.2 * s_mm
    imp_pct = (impervious_area / total_area * 100.0) if total_area > 0.0 else 0.0

    pct_urb = (urb_area / covered_area) * 100.0 if covered_area > 0.0 else 0.0
    pct_nat = (nat_area / covered_area) * 100.0 if covered_area > 0.0 else 0.0
    cn_urb = (urb_cn_sum / urb_area) if urb_area > 0.0 else None
    cn_nat = (nat_cn_sum / nat_area) if nat_area > 0.0 else None

    return {
        "enabled": True,
        "hsg": hsg_u,
        "cn_amc2": round(cn2, 2),
        "cn_amc1": round(max(1.0, min(99.0, cn1)), 2),
        "cn_amc3": round(max(1.0, min(99.0, cn3)), 2),
        "retention_s_mm": round(max(0.0, s_mm), 2),
        "initial_abstraction_ia_mm": round(max(0.0, ia_mm), 2),
        "impervious_pct": round(imp_pct, 2),
        "urban_natural_split": {
            "available": True,
            "area_urban_km2": round(urb_area, 4),
            "area_natural_km2": round(nat_area, 4),
            "pct_urban": round(pct_urb, 2),
            "pct_natural": round(pct_nat, 2),
            "cn_urban_amc2": round(cn_urb, 2) if cn_urb is not None else None,
            "cn_natural_amc2": round(cn_nat, 2) if cn_nat is not None else None,
            "is_mixed": bool(5.0 <= pct_urb <= 90.0),
        },
    }


def worldcover_tiles_for_bbox(
    min_lon: float, min_lat: float, max_lon: float, max_lat: float
) -> list[tuple[str, str]]:
    """
    Calcula los identificadores de cuadrante 3°×3° de ESA WorldCover 2021 v200
    (esquina SO) y retorna pares (tile_id, url_cog_aws_s3).
    """
    lat_start = int(math.floor(min_lat / 3.0) * 3)
    lat_end = int(math.floor(max_lat / 3.0) * 3)
    lon_start = int(math.floor(min_lon / 3.0) * 3)
    lon_end = int(math.floor(max_lon / 3.0) * 3)

    tiles: list[tuple[str, str]] = []
    for lat in range(lat_start, lat_end + 1, 3):
        lat_hemi = "N" if lat >= 0 else "S"
        lat_str = f"{lat_hemi}{abs(lat):02d}"
        for lon in range(lon_start, lon_end + 1, 3):
            lon_hemi = "E" if lon >= 0 else "W"
            lon_str = f"{lon_hemi}{abs(lon):03d}"
            tile_id = f"{lat_str}{lon_str}"
            url = (
                "https://esa-worldcover.s3.eu-central-1.amazonaws.com/"
                f"v200/2021/map/ESA_WorldCover_10m_2021_v200_{tile_id}_Map.tif"
            )
            tiles.append((tile_id, url))
    return tiles


class HybridLandCoverFetcher:
    """
    Genera Cobertura de la Tierra de alta resolución (10 m + edificios/vías OSM)
    homologada a CORINE Land Cover Colombia (Nivel 1, 2 o 3) y calcula CN opcional.
    """

    @staticmethod
    def _extract_polygons(geom) -> list:
        if geom is None or geom.IsEmpty():
            return []
        gtype = ogr.GT_Flatten(geom.GetGeometryType())
        if gtype == ogr.wkbPolygon:
            return [geom.Clone()] if geom.GetArea() > 1e-3 else []
        if gtype in (ogr.wkbMultiPolygon, ogr.wkbGeometryCollection):
            out = []
            for i in range(geom.GetGeometryCount()):
                out.extend(HybridLandCoverFetcher._extract_polygons(geom.GetGeometryRef(i)))
            return out
        return []

    @staticmethod
    def _union_geoms(geoms: list):
        """Unión rápida O(N log N) vía GEOS UnionCascaded."""
        mp = ogr.Geometry(ogr.wkbMultiPolygon)
        count = 0
        for g in geoms:
            if g is None or g.IsEmpty():
                continue
            gg = g if g.IsValid() else g.Buffer(0)
            if gg is None or gg.IsEmpty():
                continue
            gtype = ogr.GT_Flatten(gg.GetGeometryType())
            if gtype == ogr.wkbPolygon:
                mp.AddGeometry(gg)
                count += 1
            elif gtype in (ogr.wkbMultiPolygon, ogr.wkbGeometryCollection):
                for i in range(gg.GetGeometryCount()):
                    sub = gg.GetGeometryRef(i)
                    if sub is not None and not sub.IsEmpty() and ogr.GT_Flatten(sub.GetGeometryType()) == ogr.wkbPolygon:
                        mp.AddGeometry(sub)
                        count += 1
        if count == 0:
            return None
        if count == 1:
            return mp.GetGeometryRef(0).Clone()
        u = mp.UnionCascaded()
        if u is None or u.IsEmpty():
            return None
        return u if u.IsValid() else u.Buffer(0)

    @staticmethod
    def _fetch_overpass_json(
        min_lat: float, min_lon: float, max_lat: float, max_lon: float,
        timeout_s: int = 25, log_callback=None,
    ) -> tuple[Optional[dict], str]:
        """Consulta edificios, vías (urbanas y rurales track), parques, canteras y agua en OSM vía Overpass."""
        # Margen mínimo de 0.0005° (~55 m) para capturar vías/edificios que cruzan el borde
        pad = 0.0005
        bbox = f"{min_lat - pad:.6f},{min_lon - pad:.6f},{max_lat + pad:.6f},{max_lon + pad:.6f}"
        query = (
            f"[out:json][timeout:{int(timeout_s)}];("
            f'way["building"]({bbox});'
            f'way["highway"~"^(motorway|trunk|primary|secondary|tertiary|residential|living_street|unclassified|road|track|service|pedestrian)$"]({bbox});'
            f'way["leisure"~"^(park|pitch|recreation_ground)$"]({bbox});'
            f'way["landuse"~"^(industrial|commercial|quarry|landfill|orchard|vineyard|greenhouse_horticulture)$"]({bbox});'
            f'way["natural"="water"]({bbox});'
            ");out body;>;out skel qt;"
        )
        headers = {"User-Agent": "HydroTorrens-QGIS4/3.1 (hydrology-research)"}
        req_timeout = int(timeout_s) + 5

        last_err = ""
        for ep in OVERPASS_ENDPOINTS:
            if not ep.startswith("https://"):
                continue
            try:
                if log_callback:
                    log_callback(f"Consultando OpenStreetMap (Overpass): {ep} ...")
                resp = requests.post(
                    ep,
                    data={"data": query},
                    headers=headers,
                    timeout=req_timeout,
                )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, dict) and "elements" in data:
                    return data, "ok"
            except Exception as exc:
                last_err = str(exc)
                if log_callback:
                    log_callback(f"Advertencia Overpass ({ep}): {exc}")
        return None, f"failed:{last_err[:120]}"

    @classmethod
    def _parse_osm_layers(
        cls, osm_json: dict, tx_wgs84_to_basin, basin_geom
    ) -> tuple[dict[str, list], dict[str, int]]:
        """
        Convierte los elementos Overpass en polígonos recortados al CRS de la cuenca,
        clasificados en 3 niveles de prioridad topológica:
          - tier1_buildings: edificios (1.2.1 industrial/comercial, 1.1.2 residencial)
          - tier2_roads:     vías bufferizadas (1.2.2)
          - tier3_special:   parques (1.4.1), canteras (1.3.1), agua (5.1.2), zonas ind. (1.2.1)
        """
        nodes: dict[int, tuple[float, float]] = {}
        ways: list[dict] = []
        for el in (osm_json or {}).get("elements") or []:
            etype = el.get("type")
            if etype == "node" and "lat" in el and "lon" in el:
                nodes[int(el["id"])] = (float(el["lon"]), float(el["lat"]))
            elif etype == "way" and el.get("nodes"):
                ways.append(el)

        tier_geoms: dict[str, list[tuple[str, str, object]]] = {
            "tier1_buildings": [],
            "tier2_roads": [],
            "tier3_special": [],
        }
        counts = {"buildings": 0, "roads": 0, "special": 0}

        for w in ways:
            tags = w.get("tags") or {}
            n_ids = w.get("nodes") or []
            pts_m = []
            for nid in n_ids:
                ll = nodes.get(int(nid))
                if ll is None:
                    continue
                x_m, y_m, _ = tx_wgs84_to_basin.TransformPoint(ll[0], ll[1])
                pts_m.append((float(x_m), float(y_m)))
            if len(pts_m) < 2:
                continue

            # Tier 1: Edificaciones
            if "building" in tags and len(pts_m) >= 3:
                if pts_m[0] != pts_m[-1]:
                    pts_m.append(pts_m[0])
                ring = ogr.Geometry(ogr.wkbLinearRing)
                for px, py in pts_m:
                    ring.AddPoint_2D(px, py)
                poly = ogr.Geometry(ogr.wkbPolygon)
                poly.AddGeometry(ring)
                if not poly.IsValid():
                    poly = poly.Buffer(0)
                clipped = poly.Intersection(basin_geom)
                polys = cls._extract_polygons(clipped)
                if polys:
                    b_val = str(tags.get("building", "")).lower()
                    clc3 = "1.2.1" if b_val in ("industrial", "commercial", "warehouse", "retail", "factory") else "1.1.2"
                    for p in polys:
                        tier_geoms["tier1_buildings"].append((clc3, "OSM_Edificios", p))
                    counts["buildings"] += 1
                continue

            # Tier 2: Red vial bufferizada
            if "highway" in tags:
                hw = str(tags.get("highway", "")).lower()
                half_w = OSM_ROAD_HALF_WIDTH_M.get(hw)
                if half_w is not None:
                    line = ogr.Geometry(ogr.wkbLineString)
                    for px, py in pts_m:
                        line.AddPoint_2D(px, py)
                    buf = line.Buffer(half_w, 4)
                    if buf is not None and not buf.IsEmpty():
                        clipped = buf.Intersection(basin_geom)
                        polys = cls._extract_polygons(clipped)
                        if polys:
                            for p in polys:
                                tier_geoms["tier2_roads"].append(("1.2.2", "OSM_Vias", p))
                            counts["roads"] += 1
                continue

            # Tier 3: Usos específicos cerrados (parques, canteras, invernaderos, frutales, agua, industrial)
            if len(pts_m) >= 3:
                lu = str(tags.get("landuse", "")).lower()
                le = str(tags.get("leisure", "")).lower()
                nat = str(tags.get("natural", "")).lower()
                clc3 = None
                if le in ("park", "pitch", "recreation_ground"):
                    clc3 = "1.4.1"
                elif lu in ("quarry", "landfill"):
                    clc3 = "1.3.1" if lu == "quarry" else "1.3.2"
                elif lu in ("industrial", "commercial"):
                    clc3 = "1.2.1"
                elif lu in ("orchard", "vineyard"):
                    clc3 = "2.2.2"
                elif lu == "greenhouse_horticulture":
                    clc3 = "2.1.1"
                elif nat == "water":
                    clc3 = "5.1.2"
                if clc3:
                    if pts_m[0] != pts_m[-1]:
                        pts_m.append(pts_m[0])
                    ring = ogr.Geometry(ogr.wkbLinearRing)
                    for px, py in pts_m:
                        ring.AddPoint_2D(px, py)
                    poly = ogr.Geometry(ogr.wkbPolygon)
                    poly.AddGeometry(ring)
                    if not poly.IsValid():
                        poly = poly.Buffer(0)
                    clipped = poly.Intersection(basin_geom)
                    polys = cls._extract_polygons(clipped)
                    if polys:
                        for p in polys:
                            tier_geoms["tier3_special"].append((clc3, "OSM_Usos", p))
                        counts["special"] += 1

        return tier_geoms, counts

    @staticmethod
    def _smooth_categorical_raster(
        wc_arr: np.ndarray, wc_gt: tuple[float, ...], scale: int = 4, sigma: float = 1.6
    ) -> tuple[np.ndarray, tuple[float, ...]]:
        """
        Suavizado categórico subpíxel libre de huecos y traslapes:
        sobremuestrea las probabilidades de cada clase presente a 10m/scale
        (p. ej. 2.5 m), aplica suavizado gaussiano y reasigna la clase ganadora
        por argmax. Elimina los bloques escalonados de 10 m conservando la
        partición exacta del plano (100 % sellada).
        """
        if scale <= 1:
            return wc_arr, wc_gt
        try:
            from scipy.ndimage import gaussian_filter, zoom
        except Exception:
            return wc_arr, wc_gt

        classes = [int(c) for c in np.unique(wc_arr) if int(c) != 0]
        if not classes:
            return wc_arr, wc_gt

        ny, nx = wc_arr.shape
        out_ny, out_nx = ny * scale, nx * scale
        best_score = np.full((out_ny, out_nx), -1.0, dtype=np.float32)
        out_arr = np.zeros((out_ny, out_nx), dtype=np.uint8)

        for cls_val in classes:
            mask_f = (wc_arr == cls_val).astype(np.float32)
            up = zoom(mask_f, scale, order=1)
            # Asegurar dimensiones exactas (por redondeo interno de zoom)
            up = up[:out_ny, :out_nx]
            sm = gaussian_filter(up, sigma=sigma)
            better = sm > best_score
            best_score[better] = sm[better]
            out_arr[better] = cls_val

        # Respetar zonas donde el ráster original era NoData (0) si existieran
        valid_up = zoom((wc_arr != 0).astype(np.float32), scale, order=0)[:out_ny, :out_nx] > 0.5
        out_arr[~valid_up] = 0

        new_gt = (
            wc_gt[0],
            wc_gt[1] / float(scale),
            wc_gt[2],
            wc_gt[3],
            wc_gt[4],
            wc_gt[5] / float(scale),
        )
        return out_arr, new_gt

    @classmethod
    def fetch_hybrid_clc(
        cls,
        *,
        basin_shp_path: str,
        output_shp_path: str,
        clc_level: int = 3,
        include_osm: bool = True,
        smooth_polygons: bool = True,
        compute_cn: bool = False,
        hsg: str = "B",
        dem_path: Optional[str] = None,
        local_worldcover_raster: Optional[str] = None,
        osm_override_json: Optional[dict] = None,
        log_callback=None,
    ) -> dict:
        """
        Ejecuta el flujo híbrido completo (ESA WorldCover 10 m + OSM -> CLC Colombia)
        y escribe el shapefile disuelto compatible con HydroTorrens.
        """
        # 1. Leer cuenca y CRS
        basin_ds = ogr.Open(basin_shp_path)
        if basin_ds is None:
            raise FileNotFoundError(f"No se pudo abrir el polígono de cuenca: {basin_shp_path}")
        basin_lyr = basin_ds.GetLayer(0)
        basin_feat = basin_lyr.GetNextFeature()
        if basin_feat is None:
            raise ValueError("El polígono de cuenca no contiene geometrías.")
        basin_geom = basin_feat.GetGeometryRef().Clone()
        if not basin_geom.IsValid():
            basin_geom = basin_geom.Buffer(0)
        basin_srs = basin_lyr.GetSpatialRef()
        basin_srs_wkt = basin_srs.ExportToWkt() if basin_srs else None
        basin_ds = None
        if not basin_srs_wkt:
            raise ValueError("El polígono de cuenca no tiene CRS definido.")

        srs_basin = osr.SpatialReference()
        srs_basin.ImportFromWkt(basin_srs_wkt)
        srs_basin.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        srs_wgs84 = osr.SpatialReference()
        srs_wgs84.ImportFromEPSG(4326)
        srs_wgs84.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        tx_to_wgs84 = osr.CoordinateTransformation(srs_basin, srs_wgs84)
        tx_to_basin = osr.CoordinateTransformation(srs_wgs84, srs_basin)

        env = basin_geom.GetEnvelope()  # (minX, maxX, minY, maxY)
        corners_ll = [
            tx_to_wgs84.TransformPoint(x, y)[:2]
            for x in (env[0], env[1])
            for y in (env[2], env[3])
        ]
        min_lon = min(c[0] for c in corners_ll)
        max_lon = max(c[0] for c in corners_ll)
        min_lat = min(c[1] for c in corners_ll)
        max_lat = max(c[1] for c in corners_ll)

        # 2. Obtener ventana expandida (+50 m) de ESA WorldCover 10 m SIN cutlineDSName
        #    para evitar el bug de píxeles en NoData sobre el borde de la cuenca.
        with tempfile.TemporaryDirectory(prefix="ht_worldcover_") as tmp_dir:
            wc_clipped_tif = os.path.join(tmp_dir, "worldcover_cuenca.tif")

            if local_worldcover_raster and os.path.isfile(local_worldcover_raster):
                src_inputs = [local_worldcover_raster]
                if log_callback:
                    log_callback("Leyendo ráster ESA WorldCover 10 m local...", 20)
            else:
                tiles = worldcover_tiles_for_bbox(min_lon, min_lat, max_lon, max_lat)
                src_inputs = [f"/vsicurl/{url}" for _, url in tiles]
                if log_callback:
                    t_names = ", ".join(tid for tid, _ in tiles)
                    log_callback(f"Descargando ventana COG de ESA WorldCover 2021 (10 m) [{t_names}]...", 20)

            gdal.SetConfigOption("GDAL_HTTP_TIMEOUT", "30")
            gdal.SetConfigOption("GDAL_HTTP_MAX_RETRY", "2")
            gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")

            pad_m = 50.0 if srs_basin.IsProjected() else 0.0005
            res_val = 10.0 if srs_basin.IsProjected() else 0.0001
            out_bounds = (env[0] - pad_m, env[2] - pad_m, env[1] + pad_m, env[3] + pad_m)
            warp_opts = gdal.WarpOptions(
                format="GTiff",
                dstSRS=basin_srs_wkt,
                outputBounds=out_bounds,
                xRes=res_val,
                yRes=res_val,
                resampleAlg="near",
                dstNodata=0,
            )
            w_ds = gdal.Warp(wc_clipped_tif, src_inputs, options=warp_opts)
            if w_ds is None:
                raise RuntimeError(
                    "No se pudo leer ESA WorldCover 10 m (verifique conexión a internet "
                    "o disponibilidad del servidor AWS S3 público)."
                )
            wc_arr = w_ds.GetRasterBand(1).ReadAsArray().astype(np.uint8)
            wc_gt = w_ds.GetGeoTransform()
            wc_nx, wc_ny = w_ds.RasterXSize, w_ds.RasterYSize

            # Regla ecológica auxiliar: Grassland (30) por encima de 3100 m s.n.m. -> Páramo/Herbazal (100 -> 3.2.1)
            if dem_path and os.path.isfile(dem_path):
                try:
                    bounds = (wc_gt[0], wc_gt[3] + wc_ny * wc_gt[5], wc_gt[0] + wc_nx * wc_gt[1], wc_gt[3])
                    dem_w = gdal.Warp(
                        "",
                        dem_path,
                        options=gdal.WarpOptions(
                            format="MEM",
                            outputBounds=bounds,
                            width=wc_nx,
                            height=wc_ny,
                            dstSRS=basin_srs_wkt,
                            resampleAlg="bilinear",
                            dstNodata=-9999.0,
                        ),
                    )
                    if dem_w is not None:
                        dem_arr = dem_w.GetRasterBand(1).ReadAsArray().astype(float)
                        paramo_mask = (wc_arr == 30) & np.isfinite(dem_arr) & (dem_arr >= 3100.0)
                        if np.any(paramo_mask):
                            wc_arr[paramo_mask] = 100  # mapea a 3.2.1 Herbazal
                        dem_w = None
                except Exception as exc:
                    _LOGGER.debug("No se pudo aplicar reclasificación de páramo por DEM: %s", exc)
            w_ds = None

            # Suavizado categórico subpíxel (elimina bloques cuadrados de 10 m sin crear huecos)
            poly_arr = wc_arr
            poly_gt = wc_gt
            applied_scale = 1
            if smooth_polygons:
                max_dim = max(wc_ny, wc_nx)
                scale = 4 if max_dim <= 600 else (2 if max_dim <= 1500 else 1)
                if scale > 1:
                    if log_callback:
                        log_callback(
                            f"Suavizando contornos categóricos subpíxel ({res_val / scale:.1f} m) "
                            "para eliminar recuadros escalonados...",
                            38,
                        )
                    poly_arr, poly_gt = cls._smooth_categorical_raster(
                        wc_arr, wc_gt, scale=scale, sigma=1.45 if scale == 4 else 1.1
                    )
                    applied_scale = scale

            # Crear ráster en memoria para vectorización limpia
            mem_rdrv = gdal.GetDriverByName("MEM")
            mem_rds = mem_rdrv.Create("", poly_arr.shape[1], poly_arr.shape[0], 1, gdal.GDT_Byte)
            mem_rds.SetGeoTransform(poly_gt)
            mem_rds.SetProjection(basin_srs_wkt)
            mem_band = mem_rds.GetRasterBand(1)
            mem_band.WriteArray(poly_arr)
            mem_band.SetNoDataValue(0)

            # Vectorizar WorldCover suavizado en memoria
            if log_callback:
                log_callback("Vectorizando cobertura y sellando bordes exactos contra la cuenca...", 48)
            mem_drv = ogr.GetDriverByName("MEM")
            poly_ds = mem_drv.CreateDataSource("mem_wc_poly")
            poly_lyr = poly_ds.CreateLayer("wc", srs=srs_basin, geom_type=ogr.wkbPolygon)
            poly_lyr.CreateField(ogr.FieldDefn("WC_CLASS", ogr.OFTInteger))
            gdal.Polygonize(mem_band, mem_band, poly_lyr, 0, [], callback=None)
            mem_rds = None

            wc_by_code: dict[str, list] = defaultdict(list)
            for feat in poly_lyr:
                wc_val = int(feat.GetField("WC_CLASS") or 0)
                if wc_val == 0:
                    continue
                clc3 = WORLDCOVER_TO_CLC3.get(wc_val, "3.3.3")
                g = feat.GetGeometryRef()
                if g is None or g.IsEmpty():
                    continue
                if not g.IsValid():
                    g = g.Buffer(0)
                clipped = g.Intersection(basin_geom)
                for p in cls._extract_polygons(clipped):
                    wc_by_code[clc3].append(p)
            poly_ds = None

        # 3. Extraer OpenStreetMap (edificios, vías urbanas + rurales track y usos específicos)
        osm_tiers: dict[str, list] = {"tier1_buildings": [], "tier2_roads": [], "tier3_special": []}
        osm_counts = {"buildings": 0, "roads": 0, "special": 0}
        osm_status = "disabled"
        if include_osm:
            if osm_override_json is not None:
                osm_json, osm_status = osm_override_json, "ok"
            else:
                osm_json, osm_status = cls._fetch_overpass_json(
                    min_lat, min_lon, max_lat, max_lon, log_callback=log_callback
                )
            if osm_json:
                if log_callback:
                    log_callback("Procesando edificios, red vial (urbana/rural) y usos de OpenStreetMap...", 65)
                osm_tiers, osm_counts = cls._parse_osm_layers(osm_json, tx_to_basin, basin_geom)
                if sum(osm_counts.values()) == 0:
                    osm_status = "empty"
                    if log_callback:
                        log_callback(
                            "Aviso OSM: Overpass respondió pero no existen edificios ni vías "
                            "cartografiadas en OpenStreetMap dentro de esta cuenca."
                        )
            elif log_callback:
                log_callback(
                    f"Aviso OSM: no fue posible consultar Overpass ({osm_status}); "
                    "se generó la cobertura únicamente con ESA WorldCover 10 m."
                )

        # 4. Fusión topológica jerárquica (sin solapamientos, suma exacta = 100 %)
        if log_callback:
            log_callback("Aplicando fusión jerárquica sin solapamientos y disolución CLC...", 80)

        occupied = None
        grouped_geoms: dict[str, list] = defaultdict(list)
        sources_by_code: dict[str, set[str]] = defaultdict(set)

        def _claim_tier(items: list[tuple[str, str, object]], update_occupied: bool = True) -> None:
            nonlocal occupied
            if not items:
                return
            by_key: dict[tuple[str, str], list] = defaultdict(list)
            for clc3, src_tag, g in items:
                by_key[(truncate_clc_code(clc3, clc_level), src_tag)].append(g)

            tier_claimed: list = []
            for (code_out, src_tag), glist in by_key.items():
                u_cls = cls._union_geoms(glist)
                if u_cls is None or u_cls.IsEmpty():
                    continue
                rem = u_cls.Difference(occupied) if occupied is not None else u_cls
                polys = cls._extract_polygons(rem)
                if not polys:
                    continue
                grouped_geoms[code_out].extend(polys)
                sources_by_code[code_out].add(src_tag)
                if update_occupied:
                    tier_claimed.extend(polys)

            if update_occupied and tier_claimed:
                if occupied is not None:
                    tier_claimed.append(occupied)
                occupied = cls._union_geoms(tier_claimed)

        _claim_tier(osm_tiers["tier1_buildings"], update_occupied=True)
        _claim_tier(osm_tiers["tier2_roads"], update_occupied=True)
        _claim_tier(osm_tiers["tier3_special"], update_occupied=True)

        # Base continua ESA WorldCover (ya disjunta entre clases): solo se resta el 'occupied' de OSM
        wc_items = []
        for clc3, plist in wc_by_code.items():
            for p in plist:
                wc_items.append((clc3, "ESA_WorldCover_10m", p))
        _claim_tier(wc_items, update_occupied=False)

        if not grouped_geoms:
            raise ValueError("No se encontraron polígonos de cobertura válidos dentro de la cuenca.")

        # 5. Escribir shapefile disuelto con esquema estándar HydroTorrens
        stats, total_area_km2, cn_summary = cls._write_clc_output(
            output_shp_path=output_shp_path,
            srs_basin=srs_basin,
            grouped_geoms=grouped_geoms,
            sources_by_code=sources_by_code,
            compute_cn=compute_cn,
            hsg=hsg,
        )

        smooth_tag = f" [contornos suavizados {res_val / applied_scale:.1f} m]" if applied_scale > 1 else ""
        src_label = (
            f"Híbrido Alta Resolución (ESA WorldCover 10 m + OpenStreetMap -> CLC Colombia){smooth_tag}"
            if include_osm
            else f"Alta Resolución (ESA WorldCover 10 m -> CLC Colombia){smooth_tag}"
        )
        if log_callback:
            msg = (
                f"Cobertura híbrida lista: {len(stats)} clase(s) CLC Nivel {clc_level} "
                f"(edificios OSM: {osm_counts['buildings']}, vías OSM: {osm_counts['roads']}, "
                f"usos OSM: {osm_counts['special']}; estado OSM: {osm_status})."
            )
            if cn_summary.get("enabled") and cn_summary.get("cn_amc2") is not None:
                msg += f" CN compuesto (HSG {hsg}) = {cn_summary['cn_amc2']:.1f}."
            log_callback(msg, 96)

        return {
            "shapefile": output_shp_path,
            "stats": stats,
            "total_area_km2": round(total_area_km2, 5),
            "clc_level": int(clc_level),
            "source_mode": "hybrid",
            "source_label": src_label,
            "include_osm": bool(include_osm),
            "smooth_polygons": bool(smooth_polygons),
            "osm_counts": osm_counts,
            "osm_status": osm_status,
            "cn_summary": cn_summary,
        }

    @classmethod
    def _write_clc_output(
        cls,
        *,
        output_shp_path: str,
        srs_basin,
        grouped_geoms: dict[str, list],
        sources_by_code: dict[str, set[str]],
        compute_cn: bool,
        hsg: str,
    ) -> tuple[list[dict], float, dict]:
        """Disuelve y escribe el shapefile estándar CLC + tabla de estadísticas y CN opcional."""
        shp_drv = ogr.GetDriverByName("ESRI Shapefile")
        if os.path.exists(output_shp_path):
            shp_drv.DeleteDataSource(output_shp_path)
        os.makedirs(os.path.dirname(os.path.abspath(output_shp_path)), exist_ok=True)

        out_ds = shp_drv.CreateDataSource(output_shp_path)
        out_lyr = out_ds.CreateLayer("cobertura_cuenca", srs=srs_basin, geom_type=ogr.wkbPolygon)
        out_lyr.CreateField(ogr.FieldDefn("CATEGORIA", ogr.OFTString))
        out_lyr.CreateField(ogr.FieldDefn("COD_CLC", ogr.OFTString))
        out_lyr.CreateField(ogr.FieldDefn("NOMBRE", ogr.OFTString))
        out_lyr.CreateField(ogr.FieldDefn("AREA_KM2", ogr.OFTReal))
        out_lyr.CreateField(ogr.FieldDefn("FUENTE", ogr.OFTString))
        if compute_cn:
            out_lyr.CreateField(ogr.FieldDefn("CN_VAL", ogr.OFTReal))

        stats: list[dict] = []
        total_area_km2 = 0.0
        for code_out, geoms in sorted(grouped_geoms.items()):
            u_geom = cls._union_geoms(geoms)
            if u_geom is None or u_geom.IsEmpty():
                continue
            area_km2 = float(u_geom.GetArea()) / 1_000_000.0
            if area_km2 <= 1e-8:
                continue
            name_clc = resolve_clc_label(code_out)
            cat_str = f"{code_out} {name_clc}"
            src_str = "+".join(sorted(sources_by_code[code_out]))
            cn_val = lookup_clc_cn(code_out, hsg) if compute_cn else None

            feat = ogr.Feature(out_lyr.GetLayerDefn())
            feat.SetGeometry(u_geom)
            feat.SetField("CATEGORIA", cat_str[:80])
            feat.SetField("COD_CLC", code_out)
            feat.SetField("NOMBRE", name_clc[:80])
            feat.SetField("AREA_KM2", area_km2)
            feat.SetField("FUENTE", src_str[:80])
            if compute_cn and cn_val is not None:
                feat.SetField("CN_VAL", cn_val)
            out_lyr.CreateFeature(feat)
            feat = None

            stats.append({
                "code": code_out,
                "name": name_clc,
                "area_km2": area_km2,
                "source": src_str,
            })
            total_area_km2 += area_km2

        out_ds = None

        for item in stats:
            item["percent"] = (item["area_km2"] / total_area_km2 * 100.0) if total_area_km2 > 0 else 0.0
        stats.sort(key=lambda s: s["area_km2"], reverse=True)

        cn_summary = compute_weighted_cn(stats, hsg=hsg) if compute_cn else {"enabled": False}
        return stats, total_area_km2, cn_summary

    @classmethod
    def analyze_custom_clc_layer(
        cls,
        *,
        custom_vector_path: str,
        basin_shp_path: str,
        output_shp_path: str,
        code_field: Optional[str] = None,
        clc_level: Optional[int] = None,
        compute_cn: bool = False,
        hsg: str = "B",
        layer_display_name: Optional[str] = None,
        log_callback=None,
    ) -> dict:
        """
        Analiza una capa vectorial propia o editada manualmente por el usuario
        (p. ej. borrador híbrido corregido sobre ortofoto o digitalización predial):
        reproyecta si difiere del CRS de la cuenca, recorta exactamente a la cuenca,
        extrae y normaliza códigos CLC, calcula áreas, CN opcional y escribe la
        capa normalizada para la tabla, simbología e Informe HTML.
        """
        basin_ds = ogr.Open(basin_shp_path)
        if basin_ds is None:
            raise FileNotFoundError(f"No se pudo abrir el polígono de cuenca: {basin_shp_path}")
        basin_lyr = basin_ds.GetLayer(0)
        basin_feat = basin_lyr.GetNextFeature()
        if basin_feat is None:
            raise ValueError("El polígono de cuenca no contiene geometrías.")
        basin_geom = basin_feat.GetGeometryRef().Clone()
        if not basin_geom.IsValid():
            basin_geom = basin_geom.Buffer(0)
        basin_srs = basin_lyr.GetSpatialRef()
        basin_srs_wkt = basin_srs.ExportToWkt() if basin_srs else None
        basin_ds = None
        if not basin_srs_wkt:
            raise ValueError("El polígono de cuenca no tiene CRS definido.")

        srs_basin = osr.SpatialReference()
        srs_basin.ImportFromWkt(basin_srs_wkt)
        srs_basin.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

        src_ds = ogr.Open(custom_vector_path)
        if src_ds is None:
            raise FileNotFoundError(f"No se pudo abrir la capa vectorial de coberturas: {custom_vector_path}")
        src_lyr = src_ds.GetLayer(0)
        src_defn = src_lyr.GetLayerDefn()
        field_names = [src_defn.GetFieldDefn(i).GetName() for i in range(src_defn.GetFieldCount())]

        # Detección automática del campo de código CLC si no se indicó
        chosen_field = code_field if (code_field and code_field in field_names) else None
        if chosen_field is None:
            preferred = ("COD_CLC", "CODIGO", "CLC", "CODE", "CATEGORIA", "LEYENDA", "COBERTURA")
            upper_map = {f.upper(): f for f in field_names}
            for cand in preferred:
                if cand in upper_map:
                    chosen_field = upper_map[cand]
                    break
            if chosen_field is None and field_names:
                chosen_field = field_names[0]
        if chosen_field is None:
            src_ds = None
            raise ValueError("La capa seleccionada no contiene campos de atributos para identificar la cobertura CLC.")

        src_srs = src_lyr.GetSpatialRef()
        tx_src_to_basin = None
        if src_srs is not None and not src_srs.IsSame(srs_basin):
            src_srs_c = src_srs.Clone()
            src_srs_c.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            tx_src_to_basin = osr.CoordinateTransformation(src_srs_c, srs_basin)

        if log_callback:
            log_callback(
                f"Recortando capa propia '{layer_display_name or os.path.basename(custom_vector_path)}' "
                f"(campo '{chosen_field}') contra la cuenca...",
                45,
            )

        grouped_geoms: dict[str, list] = defaultdict(list)
        sources_by_code: dict[str, set[str]] = defaultdict(set)
        src_tag = "Capa_Propia_CLC"

        for feat in src_lyr:
            geom = feat.GetGeometryRef()
            if geom is None or geom.IsEmpty():
                continue
            g = geom.Clone()
            if tx_src_to_basin is not None:
                g.Transform(tx_src_to_basin)
            if not g.IsValid():
                g = g.Buffer(0)
            clipped = g.Intersection(basin_geom)
            polys = cls._extract_polygons(clipped)
            if not polys:
                continue

            raw_val = str(feat.GetField(chosen_field) or "").strip()
            norm = normalize_clc_code(raw_val)
            if not norm:
                # Intentar extraer prefijo numérico tipo "3.1.1 Bosque..." o "311 Pastos"
                first_tok = raw_val.split()[0] if raw_val else ""
                norm = normalize_clc_code(first_tok)
            if not norm:
                norm = "3.3.3"
            code_out = truncate_clc_code(norm, clc_level) if clc_level else norm
            for p in polys:
                grouped_geoms[code_out].append(p)
                sources_by_code[code_out].add(src_tag)
        src_ds = None

        if not grouped_geoms:
            raise ValueError(
                "La capa vectorial seleccionada no intersecta la cuenca delimitada "
                "(verifique que ambos archivos estén en la misma zona y tengan CRS válido)."
            )

        stats, total_area_km2, cn_summary = cls._write_clc_output(
            output_shp_path=output_shp_path,
            srs_basin=srs_basin,
            grouped_geoms=grouped_geoms,
            sources_by_code=sources_by_code,
            compute_cn=compute_cn,
            hsg=hsg,
        )

        disp = layer_display_name or os.path.basename(custom_vector_path)
        src_label = f"Capa vectorial propia / editada ({disp}, campo {chosen_field})"
        if log_callback:
            msg = f"Cobertura propia analizada: {len(stats)} clase(s) CLC ({total_area_km2:.4f} km²)."
            if cn_summary.get("enabled") and cn_summary.get("cn_amc2") is not None:
                msg += f" CN compuesto (HSG {hsg}) = {cn_summary['cn_amc2']:.1f}."
            log_callback(msg, 96)

        return {
            "shapefile": output_shp_path,
            "stats": stats,
            "total_area_km2": round(total_area_km2, 5),
            "clc_level": int(clc_level) if clc_level else 3,
            "source_mode": "custom_vector",
            "source_label": src_label,
            "include_osm": False,
            "osm_counts": {"buildings": 0, "roads": 0, "special": 0},
            "osm_status": "disabled",
            "cn_summary": cn_summary,
        }
