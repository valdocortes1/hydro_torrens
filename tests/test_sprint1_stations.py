# -*- coding: utf-8 -*-
"""
Pruebas TDD del Sprint 1 de HydroTorrens (PyQGIS 4.2.3 / Qt6):
  - core/station_catalog.py (carga real de stations/CNE_IDEAM.xls, normalización
    de tildes NFKD, códigos de 8 dígitos, filtro de coordenadas anómalas).
  - core/spatial_selection.py (cuencas sintéticas con pesos Thiessen exactos:
    1 estación, 2 estaciones simétricas, 4 cuadrantes simétricos, estaciones
    externas a 20 km, rechazo de CRS geográfico EPSG:4326, exportación .gpkg).
  - core/symbology.py (estilizado real en QgsVectorLayer bajo QGIS 4.2.3).
  - gui/hydrology_tab.py (instanciación y contrato Qt6 sin errores).

Ejecutar con:
  C:\\OSGeo4W\\bin\\python-qgis.bat -m unittest tests/test_sprint1_stations.py -v
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

from osgeo import ogr, osr

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR.parent))

from hydro_torrens.core.station_catalog import (
    PRECIPITATION_CATEGORIES,
    StationCatalog,
    infer_idf_region,
    normalize_station_code,
    parse_decimal_coord,
)
from hydro_torrens.core.spatial_selection import StationSpatialSelector


def _create_square_basin_shp(
    out_shp: Path,
    xmin: float,
    ymin: float,
    size_m: float,
    epsg: int = 9377,
) -> Path:
    """Crea un shapefile cuadrado exacto (size_m x size_m) en el EPSG dado."""
    driver = ogr.GetDriverByName("ESRI Shapefile")
    if out_shp.exists():
        driver.DeleteDataSource(str(out_shp))
    ds = driver.CreateDataSource(str(out_shp))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    layer = ds.CreateLayer("cuenca", srs, ogr.wkbPolygon)
    layer.CreateField(ogr.FieldDefn("id", ogr.OFTInteger))

    ring = ogr.Geometry(ogr.wkbLinearRing)
    ring.AddPoint_2D(xmin, ymin)
    ring.AddPoint_2D(xmin + size_m, ymin)
    ring.AddPoint_2D(xmin + size_m, ymin + size_m)
    ring.AddPoint_2D(xmin, ymin + size_m)
    ring.AddPoint_2D(xmin, ymin)
    poly = ogr.Geometry(ogr.wkbPolygon)
    poly.AddGeometry(ring)

    feat = ogr.Feature(layer.GetLayerDefn())
    feat.SetGeometry(poly)
    feat.SetField("id", 1)
    layer.CreateFeature(feat)
    feat = None
    ds = None
    return out_shp


class TestSprint1StationsAndThiessen(unittest.TestCase):
    """Suite TDD por seams públicos para Sprint 1 (Catálogo IDEAM + Thiessen)."""

    def test_01_station_catalog_loads_real_cne_and_sanitizes(self):
        StationCatalog.clear_cache()
        records, audit = StationCatalog.load(StationCatalog.bundled_catalog_path())

        self.assertGreaterEqual(audit["total_rows"], 9000)
        self.assertGreaterEqual(audit["valid_records"], 9000)
        self.assertEqual(len(records), audit["valid_records"])
        self.assertGreaterEqual(audit["ideam_count"], 4500)
        self.assertGreaterEqual(audit["third_party_count"], 5000)

        by_code = {r.code: r for r in records}
        self.assertIn("11010010", by_code)
        st = by_code["11010010"]
        self.assertAlmostEqual(st.lat, 5.458944444, places=5)
        self.assertAlmostEqual(st.lon, -76.544722222, places=5)
        self.assertEqual(st.install_date, "1943-01-15")
        self.assertTrue(st.is_active)
        self.assertTrue(st.is_ideam)
        self.assertEqual(st.region_idf, "R3")  # Chocó -> Pacífico

    def test_02_department_region_normalization_with_accents(self):
        self.assertEqual(infer_idf_region("Boyacá"), "R1")
        self.assertEqual(infer_idf_region("Quindío"), "R1")
        self.assertEqual(infer_idf_region("Córdoba"), "R2")
        self.assertEqual(infer_idf_region("Atlántico"), "R2")
        self.assertEqual(infer_idf_region("Bolívar"), "R2")
        self.assertEqual(infer_idf_region("Chocó"), "R3")
        self.assertEqual(infer_idf_region("Nariño"), "R3")
        self.assertEqual(infer_idf_region("Caquetá"), "R4")
        self.assertEqual(normalize_station_code(11010010.0), "11010010")
        self.assertEqual(normalize_station_code("0035060220"), "35060220")
        self.assertEqual(normalize_station_code("2401500052"), "2401500052")
        self.assertAlmostEqual(parse_decimal_coord("5,4589444440"), 5.458944444, places=9)

    def test_03_filter_active_precipitation_stations(self):
        records, _ = StationCatalog.load(StationCatalog.bundled_catalog_path())
        active_ideam_pluv = StationCatalog.filter_records(
            records, categories=PRECIPITATION_CATEGORIES, states=("Activa",), only_ideam=True
        )
        active_all_pluv = StationCatalog.filter_records(
            records, categories=PRECIPITATION_CATEGORIES, states=("Activa",), only_ideam=False
        )
        active_auto_ideam = StationCatalog.filter_records(
            records,
            categories=PRECIPITATION_CATEGORIES,
            states=("Activa",),
            only_automatic=True,
            only_ideam=True,
        )
        self.assertGreaterEqual(len(active_ideam_pluv), 1600)
        self.assertGreater(len(active_all_pluv), len(active_ideam_pluv))
        self.assertGreaterEqual(len(active_auto_ideam), 300)
        self.assertTrue(all(r.is_ideam for r in active_ideam_pluv))

    def test_04_thiessen_exact_weights_1_2_4_and_external_stations(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            shp = _create_square_basin_shp(
                tmp_path / "cuenca_100km2.shp",
                xmin=4_700_000.0,
                ymin=2_100_000.0,
                size_m=10_000.0,
                epsg=9377,
            )
            basin_geom, _, area_km2, _ = StationSpatialSelector.read_basin_geometry(shp)
            self.assertAlmostEqual(area_km2, 100.0, places=5)

            # Caso 1: 1 estación -> peso exacto 1.0 y área 100.0 km²
            w1, a1, c1 = StationSpatialSelector.compute_thiessen_polygons(
                [("ST1", 4_705_000.0, 2_105_000.0)], basin_geom
            )
            self.assertAlmostEqual(w1["ST1"], 1.0, places=9)
            self.assertAlmostEqual(a1["ST1"], 100.0, places=5)
            self.assertIn("ST1", c1)

            # Caso 2: 2 estaciones simétricas -> 0.50 y 0.50 exactos
            w2, a2, _ = StationSpatialSelector.compute_thiessen_polygons(
                [("L", 4_702_500.0, 2_105_000.0), ("R", 4_707_500.0, 2_105_000.0)],
                basin_geom,
            )
            self.assertAlmostEqual(w2["L"], 0.5, places=6)
            self.assertAlmostEqual(w2["R"], 0.5, places=6)
            self.assertAlmostEqual(a2["L"] + a2["R"], 100.0, places=4)

            # Caso 3: 4 estaciones en centros de cuadrantes -> 0.25 exactos (25.0 km² c/u)
            w4, a4, _ = StationSpatialSelector.compute_thiessen_polygons(
                [
                    ("SW", 4_702_500.0, 2_102_500.0),
                    ("SE", 4_707_500.0, 2_102_500.0),
                    ("NW", 4_702_500.0, 2_107_500.0),
                    ("NE", 4_707_500.0, 2_107_500.0),
                ],
                basin_geom,
            )
            for key in ("SW", "SE", "NW", "NE"):
                self.assertAlmostEqual(w4[key], 0.25, places=6)
                self.assertAlmostEqual(a4[key], 25.0, places=3)

            # Caso 4: Estaciones EXTERNAS a 20 km al oeste y este (fuera de la cuenca)
            w_ext, a_ext, _ = StationSpatialSelector.compute_thiessen_polygons(
                [("EXT_W", 4_680_000.0, 2_105_000.0), ("EXT_E", 4_730_000.0, 2_105_000.0)],
                basin_geom,
            )
            self.assertAlmostEqual(w_ext["EXT_W"], 0.5, places=6)
            self.assertAlmostEqual(w_ext["EXT_E"], 0.5, places=6)
            self.assertAlmostEqual(sum(a_ext.values()), 100.0, places=4)

    def test_05_rejects_geographic_crs_basin(self):
        with tempfile.TemporaryDirectory() as tmp:
            shp_geo = _create_square_basin_shp(
                Path(tmp) / "cuenca_geo.shp", xmin=-75.6, ymin=5.0, size_m=0.1, epsg=4326
            )
            with self.assertRaisesRegex(ValueError, "geográficas"):
                StationSpatialSelector.read_basin_geometry(shp_geo)

    def test_05b_locked_gpkg_falls_back_to_versioned_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            shp = _create_square_basin_shp(
                tmp_path / "cuenca_lock.shp",
                xmin=4_700_000.0,
                ymin=2_100_000.0,
                size_m=10_000.0,
                epsg=9377,
            )
            result = StationSpatialSelector.select_influence_stations(
                basin_shp_path=shp,
                categories=PRECIPITATION_CATEGORIES,
                states=("Activa",),
                buffer_km=80.0,
                only_thiessen_positive=True,
            )
            stations = result["stations"]
            self.assertGreaterEqual(len(stations), 1)

            target_gpkg = tmp_path / "estaciones_influencia.gpkg"
            first_path = StationSpatialSelector.export_stations_gpkg(
                stations, result["crs_wkt"], target_gpkg
            )
            self.assertEqual(Path(first_path), target_gpkg)

            # Simular bloqueo real de archivo (WinError 32 en Windows) manteniendo handle abierto
            with open(target_gpkg, "rb"):
                second_path = StationSpatialSelector.export_stations_gpkg(
                    stations, result["crs_wkt"], target_gpkg
                )

            self.assertTrue(Path(second_path).is_file())
            if os.name == "nt":
                self.assertEqual(Path(second_path).name, "estaciones_influencia_v2.gpkg")

    def test_06_end_to_end_real_ideam_export_and_qgis4_qt6(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = osr.SpatialReference()
            src.ImportFromEPSG(4326)
            src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            dst = osr.SpatialReference()
            dst.ImportFromEPSG(9377)
            dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            tx = osr.CoordinateTransformation(src, dst)
            cx, cy, _ = tx.TransformPoint(-75.5138, 5.0689)

            shp = _create_square_basin_shp(
                tmp_path / "cuenca_manizales.shp",
                xmin=cx - 7_500.0,
                ymin=cy - 7_500.0,
                size_m=15_000.0,
                epsg=9377,
            )

            result = StationSpatialSelector.select_influence_stations(
                basin_shp_path=shp,
                categories=PRECIPITATION_CATEGORIES,
                states=("Activa",),
                buffer_km=20.0,
                only_thiessen_positive=True,
            )

            stations = result["stations"]
            self.assertGreaterEqual(len(stations), 3)
            self.assertAlmostEqual(sum(s.thiessen_weight for s in stations), 1.0, places=5)
            self.assertTrue(all(s.is_active for s in stations))
            self.assertTrue(any(s.region_idf == "R1" for s in stations))

            st_gpkg = StationSpatialSelector.export_stations_gpkg(
                stations, result["crs_wkt"], tmp_path / "estaciones.gpkg"
            )
            th_gpkg = StationSpatialSelector.export_thiessen_gpkg(
                stations, result["cells_ogr"], result["crs_wkt"], tmp_path / "thiessen.gpkg"
            )
            self.assertTrue(Path(st_gpkg).is_file())
            self.assertTrue(Path(th_gpkg).is_file())

            # Recalcular subconjunto dejando las 2 estaciones de mayor peso
            top2 = {stations[0].code, stations[1].code}
            updated, cells2, _ = StationSpatialSelector.recompute_weights_for_subset(
                shp, stations, top2
            )
            inc_weights = [s.thiessen_weight for s in updated if s.included]
            exc_weights = [s.thiessen_weight for s in updated if not s.included]
            self.assertAlmostEqual(sum(inc_weights), 1.0, places=5)
            self.assertTrue(all(w == 0.0 for w in exc_weights))
            self.assertEqual(len(cells2), 2)

            # Validación real en QGIS 4.2.3 + Qt6
            os.environ.setdefault("PROJ_DATA", r"C:\OSGeo4W\share\proj")
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            from qgis.core import QgsApplication, QgsVectorLayer
            from qgis.PyQt.QtGui import QPalette
            from qgis.PyQt.QtWidgets import QDialog
            from hydro_torrens.core.symbology import HydrologySymbology
            from hydro_torrens.gui.hydrology_tab import HydrologyTab
            from hydro_torrens.gui.theme import apply_hydro_theme, build_dialog_stylesheet

            QgsApplication.setPrefixPath(r"C:\OSGeo4W\apps\qgis", True)
            qgs = QgsApplication([], True)
            qgs.initQgis()
            try:
                lyr_st = QgsVectorLayer(st_gpkg, "Estaciones_Test", "ogr")
                lyr_th = QgsVectorLayer(th_gpkg, "Thiessen_Test", "ogr")
                self.assertTrue(lyr_st.isValid())
                self.assertTrue(lyr_th.isValid())
                self.assertEqual(lyr_st.featureCount(), len(stations))
                self.assertEqual(lyr_th.featureCount(), len(result["cells_ogr"]))
                self.assertTrue(HydrologySymbology.style_ideam_stations(lyr_st))
                self.assertTrue(HydrologySymbology.style_thiessen_polygons(lyr_th))

                # Validar que el tema claro bloquea texto blanco heredado de modo oscuro
                dlg = QDialog()
                apply_hydro_theme(dlg)
                pal = dlg.palette()
                self.assertEqual(pal.color(QPalette.ColorRole.WindowText).name().lower(), "#0f172a")
                self.assertEqual(pal.color(QPalette.ColorRole.Text).name().lower(), "#0f172a")
                self.assertEqual(pal.color(QPalette.ColorRole.Base).name().lower(), "#ffffff")
                qss = build_dialog_stylesheet()
                for sel in (
                    "QDialog QLabel",
                    "QDialog QCheckBox",
                    "QComboBox QAbstractItemView",
                    "QTableWidget::item",
                    "QTextBrowser",
                ):
                    self.assertIn(sel, qss)
                dlg.close()
                del dlg

                tab = HydrologyTab()
                tab.set_ready(True)
                self.assertTrue(tab.get_inputs()["only_ideam"])
                self.assertTrue(tab.btn_sync_catalog.isEnabled())
                self.assertEqual(tab.table_stations.columnCount(), 11)
                payload = {
                    "basin": result["basin"],
                    "parameters": result["parameters"],
                    "warnings": result["warnings"],
                    "stations": [s.to_dict() for s in stations],
                }
                tab.display_results(payload)
                self.assertEqual(tab.table_stations.rowCount(), len(stations))
                self.assertTrue(tab.btn_recompute.isEnabled())
                self.assertTrue(tab.btn_copy_codes.isEnabled())
                self.assertTrue(tab.btn_export_csv.isEnabled())
                tab.display_loaded_series(
                    {stations[0].code: {"source_origin": "DHIME_VALIDADO"}},
                    reconciliation={
                        "adjusted": True,
                        "active_codes": [stations[0].code],
                        "excluded_codes": [stations[1].code],
                    },
                )
                self.assertIn("Thiessen reajustado", tab.lbl_qc_summary.text())
                tab.close()
                del tab, lyr_st, lyr_th
            finally:
                qgs.exitQgis()

    def test_05c_entity_filter_ideam_vs_partners_and_missing_csv_reweighting(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = osr.SpatialReference()
            src.ImportFromEPSG(4326)
            src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            dst = osr.SpatialReference()
            dst.ImportFromEPSG(9377)
            dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            tx = osr.CoordinateTransformation(src, dst)
            cx, cy, _ = tx.TransformPoint(-75.5138, 5.0689)

            shp = _create_square_basin_shp(
                tmp_path / "cuenca_entidades.shp",
                xmin=cx - 7_500.0,
                ymin=cy - 7_500.0,
                size_m=15_000.0,
                epsg=9377,
            )

            res_ideam = StationSpatialSelector.select_influence_stations(
                basin_shp_path=shp,
                catalog_path=StationCatalog.bundled_catalog_path(),
                categories=PRECIPITATION_CATEGORIES,
                states=("Activa",),
                only_ideam=True,
                buffer_km=20.0,
                only_thiessen_positive=True,
            )
            res_all = StationSpatialSelector.select_influence_stations(
                basin_shp_path=shp,
                catalog_path=StationCatalog.bundled_catalog_path(),
                categories=PRECIPITATION_CATEGORIES,
                states=("Activa",),
                only_ideam=False,
                buffer_km=20.0,
                only_thiessen_positive=True,
            )

            self.assertTrue(all(s.is_ideam for s in res_ideam["stations"]))
            self.assertTrue(any(not s.is_ideam for s in res_all["stations"]))
            self.assertTrue(
                any("terceras entidades" in w for w in res_all["warnings"])
            )

            # Simular que solo 2 estaciones de las detectadas trajeron CSV en 5.2
            self.assertGreaterEqual(len(res_all["stations"]), 3)
            supplied_subset = [s.code for s in res_all["stations"]][:2]
            updated, cells, _ = StationSpatialSelector.recompute_weights_for_subset(
                shp, res_all["stations"], set(supplied_subset)
            )
            active = [s for s in updated if s.included]
            excluded = [s for s in updated if not s.included]
            self.assertEqual({s.code for s in active}, set(supplied_subset))
            self.assertGreaterEqual(len(excluded), 1)
            self.assertAlmostEqual(sum(s.thiessen_weight for s in active), 1.0, places=5)
            self.assertTrue(all(s.thiessen_weight == 0.0 for s in excluded))
            self.assertEqual(len(cells), 2)
            self.assertTrue(all(bool(s.entity) for s in updated))

    def test_05d_deduplicates_catalog_and_preserves_full_thiessen_coverage(self):
        """
        Regresión: catálogo API (hp9r-jxuu) con estaciones duplicadas por código
        no debe generar filas repetidas, suma Thiessen 200% ni cobertura parcial.
        """
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            csv_dup = tmp_path / "cne_duplicado.csv"
            csv_dup.write_text(
                "Codigo,Nombre,Categoria,Tecnologia,Estado,Departamento,Municipio,"
                "Altitud,LONGITUD,LATITUD,Fecha_instalacion,Fecha_suspension,Corriente,"
                "Area_Hidrografica,Zona_Hidrografica,Subzona_Hidrografica,Entidad\n"
                "0035010040,CAÑO HONDO [35010040],Pluviométrica,Convencional,Suspendida,"
                "Meta,Guamal,, -73.814095,3.925064,1968-11-15,,,Orinoco,Meta,Rio Metica,"
                "INSTITUTO DE HIDROLOGÍA METEOROLOGÍA Y ESTUDIOS AMBIENTALES\n"
                "35010040,CAÑO HONDO [35010040],Pluviométrica,Convencional,Activa,"
                "Meta,Guamal,634,-73.814095,3.925064,1968-11-15,,,Orinoco,Meta,Rio Metica,"
                "INSTITUTO DE HIDROLOGÍA METEOROLOGÍA Y ESTUDIOS AMBIENTALES\n"
                "35010040,CAÑO HONDO [35010040],Pluviométrica,Convencional,Activa,"
                "Meta,Guamal,634,-73.814095,3.925064,1968-11-15,,,Orinoco,Meta,Rio Metica,"
                "INSTITUTO DE HIDROLOGÍA METEOROLOGÍA Y ESTUDIOS AMBIENTALES\n",
                encoding="utf-8",
            )

            records, audit = StationCatalog.load(csv_dup, use_cache=False)
            self.assertEqual(len(records), 1)
            self.assertEqual(audit["valid_records"], 1)
            self.assertEqual(audit["duplicate_codes_removed"], 2)
            self.assertEqual(records[0].code, "35010040")
            self.assertTrue(records[0].is_active)
            self.assertAlmostEqual(records[0].altitude_m, 634.0, places=3)

            # Verificar compute_thiessen_polygons con código duplicado -> 100% cuenca
            src = osr.SpatialReference()
            src.ImportFromEPSG(4326)
            src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            dst = osr.SpatialReference()
            dst.ImportFromEPSG(9377)
            dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            tx = osr.CoordinateTransformation(src, dst)
            cx, cy, _ = tx.TransformPoint(-73.814095, 3.925064)

            shp = _create_square_basin_shp(
                tmp_path / "cuenca_aqua7_test.shp",
                xmin=cx - 2_500.0,
                ymin=cy - 2_500.0,
                size_m=5_000.0,
                epsg=9377,
            )
            basin_geom, _, basin_area_km2, _ = StationSpatialSelector.read_basin_geometry(shp)
            self.assertAlmostEqual(basin_area_km2, 25.0, places=4)

            w_dup, a_dup, c_dup = StationSpatialSelector.compute_thiessen_polygons(
                [("35010040", cx, cy), ("35010040", cx, cy)],
                basin_geom,
            )
            self.assertEqual(len(w_dup), 1)
            self.assertAlmostEqual(w_dup["35010040"], 1.0, places=9)
            self.assertAlmostEqual(a_dup["35010040"], 25.0, places=4)
            self.assertAlmostEqual(
                c_dup["35010040"].GetArea() / 1_000_000.0, 25.0, places=4
            )

            # Verificar dos estaciones DISTINTAS colocalizadas -> cobertura 100% combinada
            w_col, a_col, c_col = StationSpatialSelector.compute_thiessen_polygons(
                [("ST_A", cx, cy), ("ST_B", cx, cy)],
                basin_geom,
            )
            self.assertEqual(len(w_col), 2)
            self.assertAlmostEqual(sum(w_col.values()), 1.0, places=6)
            self.assertAlmostEqual(sum(a_col.values()), 25.0, places=4)
            total_geom_area_km2 = sum(g.GetArea() for g in c_col.values()) / 1_000_000.0
            self.assertAlmostEqual(total_geom_area_km2, 25.0, places=4)

            # Flujo completo select_influence_stations con CSV duplicado
            res = StationSpatialSelector.select_influence_stations(
                basin_shp_path=shp,
                catalog_path=csv_dup,
                categories=PRECIPITATION_CATEGORIES,
                states=("Activa",),
                buffer_km=15.0,
                only_thiessen_positive=True,
            )
            self.assertEqual(len(res["stations"]), 1)
            self.assertAlmostEqual(
                sum(s.thiessen_weight_pct for s in res["stations"]), 100.0, places=4
            )
            self.assertAlmostEqual(
                res["cells_ogr"]["35010040"].GetArea() / 1_000_000.0, 25.0, places=4
            )

            # Recompute sobre lista legada con duplicado también sanea automáticamente
            st_one = res["stations"][0]
            updated, cells_rec, _ = StationSpatialSelector.recompute_weights_for_subset(
                shp, [st_one, st_one], {"35010040"}
            )
            self.assertEqual(len(updated), 1)
            self.assertAlmostEqual(updated[0].thiessen_weight_pct, 100.0, places=4)
            self.assertAlmostEqual(
                cells_rec["35010040"].GetArea() / 1_000_000.0, 25.0, places=4
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
