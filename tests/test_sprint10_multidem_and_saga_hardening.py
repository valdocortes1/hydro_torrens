# -*- coding: utf-8 -*-
"""
Sprint 10 — Pruebas unitarias en QGIS 4.2.3 (Qt6) para blindaje de SAGA
(limpieza anti-obsoletos, rutas con acentos/ASCII, detección de fallos con
código 0) y sincronización de capas al cambiar de MDE o de cuenca dentro del
mismo proyecto QGIS.
"""

from __future__ import annotations

import gc
import os
import sys
import tempfile
import unittest

import numpy as np
from osgeo import gdal, ogr, osr

PLUGIN_PARENT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PLUGIN_PARENT not in sys.path:
    sys.path.insert(0, PLUGIN_PARENT)

from qgis.core import QgsApplication, QgsProject, QgsRasterLayer, QgsVectorLayer  # noqa: E402

_QGS_APP = None


def setUpModule():
    global _QGS_APP
    if QgsApplication.instance() is None:
        _QGS_APP = QgsApplication([], False)
        _QGS_APP.initQgis()


def tearDownModule():
    global _QGS_APP
    if _QGS_APP is not None:
        QgsProject.instance().clear()
        gc.collect()
        _QGS_APP.exitQgis()
        _QGS_APP = None


def _write_mini_dem(path: str, x0: float = 4880000.0, y0: float = 1995000.0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(9377)
    drv = gdal.GetDriverByName("GTiff")
    ds = drv.Create(path, 20, 20, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((x0, 30.0, 0, y0 + 600.0, 0, -30.0))
    ds.SetProjection(srs.ExportToWkt())
    yy, xx = np.mgrid[0:20, 0:20]
    ds.GetRasterBand(1).WriteArray((1000.0 + 5.0 * xx + 4.0 * yy).astype(np.float32))
    ds = None


def _write_mini_polygon_shp(path: str, x0: float = 4880000.0, y0: float = 1995000.0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(9377)
    drv = ogr.GetDriverByName("ESRI Shapefile")
    ds = drv.CreateDataSource(path)
    lyr = ds.CreateLayer("poly", srs, ogr.wkbPolygon)
    lyr.CreateField(ogr.FieldDefn("ID", ogr.OFTInteger))
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for px, py in [(x0, y0), (x0 + 300, y0), (x0 + 300, y0 + 300), (x0, y0 + 300), (x0, y0)]:
        ring.AddPoint(px, py)
    poly = ogr.Geometry(ogr.wkbPolygon)
    poly.AddGeometry(ring)
    ft = ogr.Feature(lyr.GetLayerDefn())
    ft.SetField("ID", 1)
    ft.SetGeometry(poly)
    lyr.CreateFeature(ft)
    ds = None


def _write_mini_line_shp(path: str, x0: float = 4880000.0, y0: float = 1995000.0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(9377)
    drv = ogr.GetDriverByName("ESRI Shapefile")
    ds = drv.CreateDataSource(path)
    lyr = ds.CreateLayer("line", srs, ogr.wkbLineString)
    lyr.CreateField(ogr.FieldDefn("ORDER", ogr.OFTInteger))
    ln = ogr.Geometry(ogr.wkbLineString)
    ln.AddPoint(x0 + 50, y0 + 50)
    ln.AddPoint(x0 + 250, y0 + 250)
    ft = ogr.Feature(lyr.GetLayerDefn())
    ft.SetField("ORDER", 2)
    ft.SetGeometry(ln)
    lyr.CreateFeature(ft)
    ds = None


class TestSprint10MultiDemAndSagaHardening(unittest.TestCase):
    def setUp(self):
        QgsProject.instance().clear()
        self._tmpdir = tempfile.TemporaryDirectory(prefix="ht_sprint10_")

    def tearDown(self):
        QgsProject.instance().clear()
        gc.collect()
        try:
            self._tmpdir.cleanup()
        except OSError:
            pass

    def test_01_saga_purge_outputs_and_non_ascii_staging(self):
        from hydro_torrens.core.saga_wrapper import SAGAHydrologyWrapper

        # 1. Purga completa de sidecars .sdat / .tif / .shp obsoletos
        work = os.path.join(self._tmpdir.name, "red")
        os.makedirs(work, exist_ok=True)
        stale_files = [
            os.path.join(work, "dem_filled.sdat"),
            os.path.join(work, "dem_filled.sgrd"),
            os.path.join(work, "dem_filled.mgrd"),
            os.path.join(work, "dem_filled.tif"),
            os.path.join(work, "red_drenaje.shp"),
            os.path.join(work, "red_drenaje.dbf"),
        ]
        for fp in stale_files:
            with open(fp, "w", encoding="utf-8") as fh:
                fh.write("stale")

        SAGAHydrologyWrapper._purge_outputs(
            os.path.join(work, "dem_filled.sdat"),
            os.path.join(work, "dem_filled.tif"),
            os.path.join(work, "red_drenaje.shp"),
        )
        for fp in stale_files:
            self.assertFalse(os.path.exists(fp), f"Archivo obsoleto no fue purgado: {fp}")

        # 2. Ruta con tildes/ñ -> materializa GeoTIFF ASCII seguro para SAGA
        accent_dir = os.path.join(self._tmpdir.name, "Hidráulica_Acacías_Diseño")
        accent_dem = os.path.join(accent_dir, "mde_pequeño.tif")
        _write_mini_dem(accent_dem)
        self.assertFalse(SAGAHydrologyWrapper._is_ascii_path(accent_dem))

        stage_dir = os.path.join(self._tmpdir.name, "ascii_stage")
        staged = SAGAHydrologyWrapper._stage_input_for_saga(accent_dem, stage_dir)
        self.assertTrue(SAGAHydrologyWrapper._is_ascii_path(staged))
        self.assertTrue(os.path.isfile(staged))
        self.assertGreater(os.path.getsize(staged), 0)

    def test_02_saga_detects_fatal_error_even_with_exit_code_zero(self):
        from hydro_torrens.core.saga_wrapper import SAGAHydrologyWrapper

        saga = SAGAHydrologyWrapper()
        # Simula herramienta que imprime 'Error: could not open' pero devuelve código 0
        cmd = [sys.executable, "-c", "print('Error: could not open input grid'); exit(0)"]
        with self.assertRaises(RuntimeError) as ctx_err:
            saga._run_saga_command(cmd)
        self.assertIn("could not open", str(ctx_err.exception).lower())

    def test_03_same_path_removal_zorder_and_basin_layer_reload(self):
        from hydro_torrens.core.study_state import StudyState
        from hydro_torrens.hydro_torrens_main import HydroTorrens

        plugin = HydroTorrens(iface=None)
        project = QgsProject.instance()

        # Estudio A (MDE 1) y Estudio B (MDE 2) en el mismo proyecto
        root_a = os.path.join(self._tmpdir.name, "estudio_A")
        root_b = os.path.join(self._tmpdir.name, "estudio_B")
        dem_a = os.path.join(root_a, "red", "dem_filled.tif")
        rel_a = os.path.join(root_a, "red", "dem_relieve_realista.tif")
        seg_a = os.path.join(root_a, "red", "red_drenaje.shp")
        ws_a1 = os.path.join(root_a, "cuencas", "cuenca_1", "cuenca_delimitada.shp")
        ws_a2 = os.path.join(root_a, "cuencas", "cuenca_2", "cuenca_delimitada.shp")

        _write_mini_dem(dem_a)
        _write_mini_dem(rel_a)
        _write_mini_line_shp(seg_a)
        _write_mini_polygon_shp(ws_a1, 4880000.0, 1995000.0)
        _write_mini_polygon_shp(ws_a2, 4880200.0, 1995200.0)

        st_a = StudyState(root_a)
        st_a.data["dem_name"] = "MDE_A"
        st_a.data["group_name"] = "🌊 MDE_A (Hidrología)"
        st_a.set_network({"filled_dem": dem_a, "relief": rel_a, "segments": seg_a})
        s1 = st_a.add_basin("Cuenca 1")
        st_a.update_basin(s1, watershed_shp=st_a.rel(ws_a1))
        s2 = st_a.add_basin("Cuenca 2")
        st_a.update_basin(s2, watershed_shp=st_a.rel(ws_a2))
        st_a.set_active(s1)
        st_a.save()

        # 1. Etiqueta con barras invertidas/directas mixtas -> _remove_tagged_layers DEBE encontrarla
        plugin.state = st_a
        lyr_mixed = QgsRasterLayer(rel_a, "Relieve_Viejo")
        self.assertTrue(lyr_mixed.isValid())
        project.addMapLayer(lyr_mixed, False)
        lyr_mixed.setCustomProperty("hydrotorrens/study", root_a.replace("\\", "/"))
        lyr_mixed.setCustomProperty("hydrotorrens/step", "network")
        plugin._remove_tagged_layers("network")
        self.assertEqual(len(project.mapLayers()), 0)

        # 2. Al cambiar a Cuenca 1 sin capas cargadas -> _ensure_study_and_basin_layers_loaded las carga
        plugin._ensure_study_and_basin_layers_loaded(s1)
        loaded_names = {lyr.name() for lyr in project.mapLayers().values()}
        self.assertIn("Red_de_Drenaje", loaded_names)
        self.assertIn(f"Cuenca_Delimitada_{s1}", loaded_names)

        # 3. Al cambiar a Cuenca 2 -> carga Cuenca 2, enciende Cuenca 2 y apaga Cuenca 1
        st_a.set_active(s2)
        plugin._ensure_study_and_basin_layers_loaded(s2)
        loaded_names2 = {lyr.name() for lyr in project.mapLayers().values()}
        self.assertIn(f"Cuenca_Delimitada_{s2}", loaded_names2)

        grp_a = plugin._study_group()
        vis_map = {
            sub.customProperty("hydrotorrens/basin"): sub.itemVisibilityChecked()
            for sub in grp_a.children()
            if sub.customProperty("hydrotorrens/basin")
        }
        self.assertTrue(vis_map.get(s2))
        self.assertFalse(vis_map.get(s1))

        # 4. Nuevo estudio B (MDE 2) se inserta arriba (índice 0) y apaga Estudio A
        dem_b = os.path.join(root_b, "red", "dem_filled.tif")
        rel_b = os.path.join(root_b, "red", "dem_relieve_realista.tif")
        seg_b = os.path.join(root_b, "red", "red_drenaje.shp")
        _write_mini_dem(dem_b, 4693000.0, 2089000.0)
        _write_mini_dem(rel_b, 4693000.0, 2089000.0)
        _write_mini_line_shp(seg_b, 4693000.0, 2089000.0)

        st_b = StudyState(root_b)
        st_b.data["dem_name"] = "MDE_B"
        st_b.data["group_name"] = "🌊 MDE_B (Hidrología)"
        st_b.set_network({"filled_dem": dem_b, "relief": rel_b, "segments": seg_b})
        st_b.save()

        plugin.state = st_b
        plugin._ensure_study_and_basin_layers_loaded(None)
        root_children = project.layerTreeRoot().children()
        self.assertEqual(root_children[0].name(), "🌊 MDE_B (Hidrología)")
        self.assertTrue(root_children[0].itemVisibilityChecked())
        self.assertFalse(grp_a.itemVisibilityChecked())

        # 5. _remove_layers_by_paths retira capas no etiquetadas que bloqueen un archivo destino
        untagged = QgsVectorLayer(seg_b, "Manual_Usuario", "ogr")
        project.addMapLayer(untagged, True)
        self.assertIsNotNone(plugin._find_loaded_layer_by_path(seg_b))
        plugin._remove_layers_by_paths([seg_b])
        self.assertIsNone(plugin._find_loaded_layer_by_path(seg_b))


if __name__ == "__main__":
    unittest.main(verbosity=2)
