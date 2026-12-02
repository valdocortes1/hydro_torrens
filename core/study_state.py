# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Estado Persistente del Estudio (manifiesto en disco)
 Archivo: core/study_state.py

 Reemplaza los atributos en memoria self._last_* del controlador. Todo lo que
 el plugin necesita recordar entre pasos y entre sesiones vive en disco:

   <carpeta_salida>/
     estudio.json                 <- manifiesto (MDE, CRS, parámetros, rutas)
     red/                         <- salidas de la Red Hídrica (compartidas)
     cuencas/<slug>/              <- una carpeta por cuenca delimitada
        cuenca_delimitada.shp, punto_drenaje.shp, recortes, cobertura...
        resultados.json          <- morfometría y cobertura (para reabrir)

 Las rutas del manifiesto son relativas a la carpeta del estudio, así que la
 carpeta se puede mover o abrir desde otro equipo/unidad.

 También sabe "adoptar" carpetas de estudios anteriores (diseño plano, sin
 estudio.json) para no perder el trabajo ya hecho.
-------------------------------------------------------------------------------
"""

import json
import logging
import os
import re
import unicodedata

from qgis.core import QgsCoordinateReferenceSystem, QgsRasterLayer, QgsVectorLayer

_LOGGER = logging.getLogger(__name__)

MANIFEST_NAME = "estudio.json"
RESULTS_NAME = "resultados.json"
SCHEMA_VERSION = 1

# Nombres que usaba el plugin antes de este manifiesto (carpeta plana).
_LEGACY_NETWORK = {
    "filled_dem": "dem_filled.tif",
    "flow_accum": "flow_accumulation.tif",
    "direction": "flow_direction.tif",
    "order": "strahler_order.tif",
    "segments": "red_drenaje.shp",
    "basins": "cuencas_drenaje.shp",
    "relief": "dem_relieve_realista.tif",
    "modified": "zonas_modificadas.tif",
    "slope_pct": "pendientes_pct.tif",
}


def slugify(text, fallback="cuenca"):
    """Nombre seguro para carpetas/capas (ASCII, minúsculas, guiones bajos)."""
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()
    return text or fallback


def same_path(a, b):
    if not a or not b:
        return False
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _json_default(obj):
    """Serializa tipos numpy y similares que no entiende json."""
    for attr in ("tolist", "item"):
        fn = getattr(obj, attr, None)
        if callable(fn):
            try:
                return fn()
            except Exception as exc:
                _LOGGER.debug("Conversión JSON auxiliar ignorada: %s", exc)
    return str(obj)


def _restore_int_keys(mapping):
    """JSON convierte las claves int en str; las devolvemos a int."""
    if not isinstance(mapping, dict):
        return mapping
    restored = {}
    for key, value in mapping.items():
        try:
            restored[int(key)] = value
        except (TypeError, ValueError):
            restored[key] = value
    return restored


class StudyState:
    def __init__(self, root):
        self.root = os.path.normpath(root)
        self.data = self._defaults()

    @staticmethod
    def _defaults():
        return {
            "version": SCHEMA_VERSION,
            "dem_name": "",
            "dem_source": "",
            "crs_wkt": "",
            "params": {},
            "network": {},
            "group_name": "",
            "basins": {},
            "active_basin": None,
        }

    # ------------------------------------------------------------------
    # CARGA / GUARDADO
    # ------------------------------------------------------------------
    @property
    def manifest_path(self):
        return os.path.join(self.root, MANIFEST_NAME)

    @classmethod
    def load(cls, root):
        """Devuelve el estudio de 'root', o None si no hay nada recuperable."""
        if not root or not os.path.isdir(root):
            return None
        mpath = os.path.join(os.path.normpath(root), MANIFEST_NAME)
        if os.path.isfile(mpath):
            try:
                with open(mpath, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                return None
            state = cls(root)
            state.data.update(data)
            if not isinstance(state.data.get("basins"), dict):
                state.data["basins"] = {}
            return state
        return cls.adopt_legacy(root)

    def save(self):
        os.makedirs(self.root, exist_ok=True)
        tmp = self.manifest_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2, ensure_ascii=False, default=_json_default)
        os.replace(tmp, self.manifest_path)

    @classmethod
    def adopt_legacy(cls, root):
        """
        Reconoce una carpeta de salida del diseño anterior (archivos planos:
        dem_filled.tif, red_drenaje.shp, cuenca_delimitada.shp...). No escribe
        nada en disco; el manifiesto se crea en el próximo guardado.
        """
        root = os.path.normpath(root)
        filled = os.path.join(root, _LEGACY_NETWORK["filled_dem"])
        segments = os.path.join(root, _LEGACY_NETWORK["segments"])
        if not (os.path.isfile(filled) and os.path.isfile(segments)):
            return None

        state = cls(root)
        state.data["dem_name"] = os.path.basename(root)
        state.data["legacy"] = True
        for key, fname in _LEGACY_NETWORK.items():
            if os.path.isfile(os.path.join(root, fname)):
                state.data["network"][key] = fname

        try:
            layer = QgsRasterLayer(filled, "tmp")
            if layer.isValid():
                state.data["crs_wkt"] = layer.crs().toWkt()
        except Exception as exc:
            _LOGGER.debug("No se pudo inferir CRS desde MDE corregido: %s", exc)

        ws = os.path.join(root, "cuenca_delimitada.shp")
        if os.path.isfile(ws):
            slug = "cuenca_1"
            basin = {
                "name": "Cuenca 1",
                "dir": ".",
                "pour_x": None,
                "pour_y": None,
                "upslope_method": None,
                "watershed_shp": "cuenca_delimitada.shp",
                "pour_shp": None,
            }
            pp = os.path.join(root, "punto_drenaje.shp")
            if os.path.isfile(pp):
                basin["pour_shp"] = "punto_drenaje.shp"
                try:
                    pl = QgsVectorLayer(pp, "tmp", "ogr")
                    if pl.isValid():
                        for feat in pl.getFeatures():
                            pt = feat.geometry().asPoint()
                            basin["pour_x"], basin["pour_y"] = pt.x(), pt.y()
                            break
                except Exception as exc:
                    _LOGGER.debug("No se pudo leer punto_drenaje heredado: %s", exc)
            state.data["basins"][slug] = basin
            state.data["active_basin"] = slug
        return state

    # ------------------------------------------------------------------
    # RUTAS
    # ------------------------------------------------------------------
    def rel(self, path):
        if not path:
            return None
        try:
            r = os.path.relpath(path, self.root)
        except ValueError:  # otra unidad
            return path.replace("\\", "/")
        return r.replace("\\", "/")

    def abs(self, rel):
        if not rel:
            return None
        return os.path.normpath(rel if os.path.isabs(rel) else os.path.join(self.root, rel))

    # ------------------------------------------------------------------
    # RED HÍDRICA (paso 1)
    # ------------------------------------------------------------------
    def set_dem(self, dem_layer, params):
        self.data["dem_name"] = dem_layer.name()
        self.data["dem_source"] = dem_layer.source()
        self.data["crs_wkt"] = dem_layer.crs().toWkt()
        self.data["params"] = dict(params)
        self.data.pop("legacy", None)

    def set_network(self, files):
        """files: dict clave -> ruta absoluta (o None)."""
        net = {}
        for key, path in files.items():
            if path:
                net[key] = self.rel(path)
        self.data["network"] = net

    def network_path(self, key):
        p = self.abs(self.data.get("network", {}).get(key))
        return p if p and os.path.exists(p) else None

    def network_ready(self):
        return bool(self.network_path("filled_dem") and self.network_path("segments"))

    def crs(self):
        wkt = self.data.get("crs_wkt")
        if not wkt:
            return None
        try:
            crs = QgsCoordinateReferenceSystem.fromWkt(wkt)
        except Exception:
            crs = QgsCoordinateReferenceSystem()
            crs.createFromWkt(wkt)
        return crs if crs.isValid() else None

    # ------------------------------------------------------------------
    # CUENCAS (pasos 2, 3 y 4)
    # ------------------------------------------------------------------
    def basins(self):
        return self.data["basins"]

    def basin(self, slug):
        return self.data["basins"].get(slug)

    def active_slug(self):
        slug = self.data.get("active_basin")
        return slug if slug in self.data["basins"] else None

    def set_active(self, slug):
        self.data["active_basin"] = slug if slug in self.data["basins"] else None

    def add_basin(self, name):
        base = slugify(name)
        slug, i = base, 2
        while slug in self.data["basins"] or os.path.exists(os.path.join(self.root, "cuencas", slug)):
            slug = f"{base}_{i}"
            i += 1
        self.data["basins"][slug] = {
            "name": name,
            "dir": f"cuencas/{slug}",
            "pour_x": None,
            "pour_y": None,
            "upslope_method": None,
            "watershed_shp": None,
            "pour_shp": None,
        }
        self.data["active_basin"] = slug
        return slug

    def update_basin(self, slug, **fields):
        self.data["basins"][slug].update(fields)

    def basin_dir(self, slug, create=False):
        path = self.abs(self.data["basins"][slug].get("dir") or f"cuencas/{slug}")
        if create:
            os.makedirs(path, exist_ok=True)
        return path

    def basin_path(self, slug, key):
        basin = self.data["basins"].get(slug) or {}
        p = self.abs(basin.get(key))
        return p if p and os.path.exists(p) else None

    def basin_ready(self, slug):
        return bool(slug and self.basin_path(slug, "watershed_shp"))

    # ------------------------------------------------------------------
    # RESULTADOS (tablas/gráficos de las pestañas 3 y 4)
    # ------------------------------------------------------------------
    def results_path(self, slug):
        return os.path.join(self.basin_dir(slug), RESULTS_NAME)

    def _read_results(self, slug):
        p = self.results_path(slug)
        if not os.path.isfile(p):
            return {}
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def save_results(self, slug, key, payload):
        data = self._read_results(slug)
        data[key] = payload
        os.makedirs(self.basin_dir(slug), exist_ok=True)
        with open(self.results_path(slug), "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, ensure_ascii=False, default=_json_default)

    def load_results(self, slug, key):
        payload = self._read_results(slug).get(key)
        if payload and key == "morphometrics":
            net = payload.get("network")
            if isinstance(net, dict):
                for k in ("length_km_by_order", "segment_count_by_order"):
                    if k in net:
                        net[k] = _restore_int_keys(net[k])
        return payload

    def clear_results(self, slug, key=None):
        p = self.results_path(slug)
        if not os.path.isfile(p):
            return
        if key is None:
            os.remove(p)
            return
        data = self._read_results(slug)
        if key in data:
            del data[key]
            with open(p, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1, ensure_ascii=False, default=_json_default)