# -*- coding: utf-8 -*-
"""
Pruebas TDD del Sprint 14 de HydroTorrens (PyQGIS 4.2.3 / Qt6):
  - core/semidistributed.py:
      * Conservación exacta de masa y atenuación en Muskingum-Cunge, Lag y Modified Puls.
      * Partición D8 exacta (suma de subcuencas = 100 %) en modo automático y por puntos clicados.
      * Integración con rugosidad de Manning (Fase 1) y cobertura CLC.
      * Simulación topológica DAG y comparativa Agregado vs. Semi-distribuido.
      * Exportador nativo HEC-HMS `.basin` + shapefiles de subcuencas y tramos.
  - core/rational_report.py: sección Semi-distribuido en ES y EN (auditor frontend PASS).
  - core/symbology.py + gui/rational_tab.py: simbología y panel Qt6 en QGIS 4.2.3.

Ejecutar con:
  C:\\OSGeo4W\\bin\\python-qgis.bat -m unittest tests/test_sprint14_semidistributed.py -v
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest

import numpy as np
from osgeo import gdal, ogr, osr

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR.parent))

from hydro_torrens.core.i18n import set_language
from hydro_torrens.core.rational_report import RationalReportBuilder
from hydro_torrens.core.semidistributed import (
    SemiDistributedEngine,
    route_lag,
    route_modified_puls,
    route_muskingum_cunge,
)


def _create_two_branch_basin_dem(out_tif: Path) -> tuple[Path, tuple[float, float], list[tuple[float, float]]]:
    """
    Crea un MDE sintético (60x60 celdas a 50 m = 9.0 km² en EPSG:9377) con dos
    valles tributarios (Oeste y Este) que confluyen en el centro hacia la salida Sur.
    """
    nrows, ncols = 60, 60
    res = 50.0
    x0, y0_top = 4_800_000.0, 2_003_000.0

    r_idx, c_idx = np.indices((nrows, ncols), dtype=np.float64)
    # Pendiente general Norte -> Sur (fila 0 alta -> fila 59 baja)
    z = 1500.0 - 5.0 * r_idx

    # Dos quebradas convergentes en r <= 36 que se unen en (r=36, c=30) y bajan por c=30
    branch_w_c = 15.0 + (15.0 * np.clip(r_idx / 36.0, 0.0, 1.0))
    branch_e_c = 45.0 - (15.0 * np.clip(r_idx / 36.0, 0.0, 1.0))
    dist_w = np.abs(c_idx - branch_w_c)
    dist_e = np.abs(c_idx - branch_e_c)
    valley_dist = np.where(r_idx <= 36, np.minimum(dist_w, dist_e), np.abs(c_idx - 30.0))
    z += 2.2 * valley_dist

    # Asegurar salida única más baja en (59, 30)
    z[59, 30] = float(np.min(z)) - 10.0

    drv = gdal.GetDriverByName("GTiff")
    ds = drv.Create(str(out_tif), ncols, nrows, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((x0, res, 0.0, y0_top, 0.0, -res))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(9377)
    ds.SetProjection(srs.ExportToWkt())
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(-9999.0)
    band.WriteArray(z.astype(np.float32))
    ds = None

    outlet_xy = (x0 + 30.5 * res, y0_top - 59.5 * res)
    # Dos puntos manuales bien diferenciados sobre cada rama tributaria (r=20 en rama oeste y este)
    p_west = (x0 + 23.5 * res, y0_top - 20.5 * res)
    p_east = (x0 + 36.5 * res, y0_top - 20.5 * res)
    return out_tif, outlet_xy, [p_west, p_east]


class TestSprint14SemiDistributed(unittest.TestCase):
    """Pruebas TDD e integración QGIS 4 / Qt6 para Modo Semi-distribuido (HEC-HMS)."""

    SAMPLE_IDF = {
        "power_law": {"K": 950.0, "m": 0.21, "n": 0.72},
    }

    def test_01_routing_mass_conservation_and_attenuation(self):
        # Hidrograma triangular de entrada con cola larga de ceros para comprobar balance exacto
        dt_min = 5.0
        n = 140
        q_in = np.zeros(n, dtype=float)
        for i in range(1, 13):
            q_in[i] = 50.0 * (i / 12.0)
        for i in range(13, 37):
            q_in[i] = 50.0 * max(0.0, 1.0 - (i - 12) / 24.0)
        vol_in = float(np.sum(q_in))

        # 1. Muskingum-Cunge: atenúa pico, retrasa tiempo al pico y conserva masa (<0.5 %)
        q_mc, d_mc = route_muskingum_cunge(
            q_in, dt_min=dt_min, length_m=5000.0, slope_m_m=0.004, manning_n=0.040, bottom_width_m=6.0
        )
        self.assertLess(float(np.max(q_mc)), float(np.max(q_in)))
        self.assertGreater(int(np.argmax(q_mc)), int(np.argmax(q_in)))
        self.assertAlmostEqual(float(np.sum(q_mc)) / vol_in, 1.0, places=2)
        self.assertGreater(d_mc["travel_time_min"], 0.0)

        # 2. Lag: traslada pico y conserva volumen exacto
        q_lg, d_lg = route_lag(
            q_in, dt_min=dt_min, length_m=3000.0, slope_m_m=0.02, manning_n=0.035, bottom_width_m=4.0
        )
        self.assertGreater(int(np.argmax(q_lg)), int(np.argmax(q_in)))
        self.assertAlmostEqual(float(np.sum(q_lg)) / vol_in, 1.0, places=2)
        self.assertGreater(d_lg["travel_time_min"], 0.0)

        # 3. Modified Puls (laguna de laminación): atenúa pico y conserva volumen
        curve = [(0.0, 0.0), (20_000.0, 8.0), (80_000.0, 20.0), (200_000.0, 40.0), (400_000.0, 65.0)]
        q_mp, d_mp = route_modified_puls(q_in, dt_min=dt_min, storage_outflow_curve=curve)
        self.assertLess(float(np.max(q_mp)), float(np.max(q_in)))
        self.assertGreater(d_mp["attenuation_pct"], 5.0)
        self.assertAlmostEqual(float(np.sum(q_mp)) / vol_in, 1.0, delta=0.03)

    def test_02_d8_subbasin_delineation_auto_and_manual_exact_partition(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dem_tif, outlet_xy, manual_pts = _create_two_branch_basin_dem(tmp_path / "dem_cuenca.tif")

            # Modo A: Automático
            topo_auto = SemiDistributedEngine.delineate_subbasins(
                dem_basin_tif=dem_tif,
                output_dir=tmp_path / "auto",
                mode="auto",
                target_subbasins=3,
                outlet_xy=outlet_xy,
                default_cn=74.0,
            )
            self.assertGreaterEqual(len(topo_auto["subbasins"]), 2)
            self.assertAlmostEqual(topo_auto["total_area_km2"], 9.0, places=2)
            self.assertAlmostEqual(
                sum(s["area_km2"] for s in topo_auto["subbasins"]), 9.0, places=2
            )
            self.assertTrue(Path(topo_auto["subbasins_shp"]).is_file())
            self.assertTrue(Path(topo_auto["reaches_shp"]).is_file())

            # Modo B: Puntos manuales clicados en el mapa
            topo_man = SemiDistributedEngine.delineate_subbasins(
                dem_basin_tif=dem_tif,
                output_dir=tmp_path / "manual",
                mode="manual_points",
                user_points_xy=manual_pts,
                outlet_xy=outlet_xy,
                default_cn=74.0,
            )
            self.assertEqual(len(topo_man["subbasins"]), 3)
            self.assertEqual(len(topo_man["reaches"]), 2)
            self.assertAlmostEqual(
                sum(s["area_km2"] for s in topo_man["subbasins"]), 9.0, places=2
            )

    def test_03_dag_simulation_and_hechms_basin_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dem_tif, outlet_xy, manual_pts = _create_two_branch_basin_dem(tmp_path / "dem_cuenca.tif")
            topo = SemiDistributedEngine.delineate_subbasins(
                dem_basin_tif=dem_tif,
                output_dir=tmp_path / "sd",
                mode="manual_points",
                user_points_xy=manual_pts,
                outlet_xy=outlet_xy,
                default_cn=75.0,
            )
            # Simular con contraste real de CN entre rama oeste (bosque 58) y rama este (urbano 90)
            topo["subbasins"][0]["cn_amc2"] = 58.0
            topo["subbasins"][1]["cn_amc2"] = 90.0

            sd_res = SemiDistributedEngine.run_simulation(
                topology=topo,
                idf_curve=self.SAMPLE_IDF,
                return_periods=(2, 10, 100),
                amc="AMC-II",
                uh_method="scs",
                lumped_peaks_by_tr={"2": 12.0, "10": 25.0, "100": 48.0},
            )
            self.assertTrue(sd_res["enabled"])
            pks = {r["tr"]: r["q_semi_m3s"] for r in sd_res["peak_rows"]}
            self.assertGreater(pks[10], pks[2])
            self.assertGreater(pks[100], pks[10])
            self.assertIn("100", sd_res["hydrographs_by_tr"])
            self.assertEqual(len(sd_res["hydrographs_by_tr"]["100"]["subbasins_m3s"]), 3)

            basin_file = SemiDistributedEngine.export_hec_hms_basin(
                topo, tmp_path / "Cuenca_Test.basin", basin_name="Cuenca_Test"
            )
            txt = Path(basin_file).read_text(encoding="utf-8")
            self.assertIn("Basin: Cuenca_Test", txt)
            self.assertIn("Unit System: Metric", txt)
            self.assertIn("Subbasin: Sub1", txt)
            self.assertIn("Reach: R1", txt)
            self.assertIn("Route: Muskingum Cunge", txt)
            self.assertIn("Junction: Out", txt)

    def test_04_rational_report_with_semidistributed_passes_auditor_es_en(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dem_tif, outlet_xy, manual_pts = _create_two_branch_basin_dem(tmp_path / "dem_cuenca.tif")
            topo = SemiDistributedEngine.delineate_subbasins(
                dem_basin_tif=dem_tif,
                output_dir=tmp_path / "sd",
                mode="manual_points",
                user_points_xy=manual_pts,
                outlet_xy=outlet_xy,
                default_cn=75.0,
            )
            sd_res = SemiDistributedEngine.run_simulation(
                topology=topo,
                idf_curve=self.SAMPLE_IDF,
                return_periods=(2, 10, 100),
                lumped_peaks_by_tr={"2": 10.0, "10": 22.0, "100": 42.0},
            )
            dummy_result = {
                "area_km2": 9.0,
                "tc_min": 35.0,
                "tc_note": "Kirpich",
                "mean_slope_pct": 10.0,
                "mean_slope_mm_per_m": 100.0,
                "p10_24h_mm": 95.0,
                "c_source_label": "Manual",
                "c_by_tr": {"2": 0.40, "10": 0.45, "100": 0.55},
                "q_by_tr_primary": {"2": 10.0, "10": 22.0, "100": 42.0},
                "primary_method_label": "Campos / Bell",
                "primary_eval_mode": "Interpolación",
                "domain_check": {"status": "OPTIMO", "label": "Dominio óptimo", "message": "OK"},
                "primary_rows": [
                    {"tr": 2, "c": 0.40, "i_mm_h": 30.0, "q_m3s": 10.0, "q_ls": 10000.0, "qs_m3s_km2": 1.11, "volume_m3": 21000.0, "q_bz_m3s": 9.0, "q_emp_m3s": 8.0},
                    {"tr": 10, "c": 0.45, "i_mm_h": 45.0, "q_m3s": 22.0, "q_ls": 22000.0, "qs_m3s_km2": 2.44, "volume_m3": 46200.0, "q_bz_m3s": 19.0, "q_emp_m3s": 18.0},
                    {"tr": 100, "c": 0.55, "i_mm_h": 70.0, "q_m3s": 42.0, "q_ls": 42000.0, "qs_m3s_km2": 4.67, "volume_m3": 88200.0, "q_bz_m3s": 36.0, "q_emp_m3s": 35.0},
                ],
                "secondary_rows": [],
                "semi_distributed": sd_res,
            }
            auditor = Path(
                r"C:\Users\valdo\.gemini\config\skills\diseno-frontend-ingenieria\scripts\auditar_frontend_static.py"
            )
            for lang in ("es", "en"):
                set_language(lang)
                out_html = tmp_path / f"reporte_sd_{lang}.html"
                RationalReportBuilder.write_report(out_html, dummy_result, basin_name="Cuenca SD")
                txt = out_html.read_text(encoding="utf-8")
                self.assertIn('id="semidistribuido"', txt)
                if lang == "en":
                    self.assertIn("Semi-Distributed Modeling", txt)
                if auditor.is_file():
                    clean_html = tmp_path / f"reporte_sd_{lang}_audit.html"
                    clean_html.write_text(
                        re.sub(
                            r"data:image/png;base64,[A-Za-z0-9+/=]+",
                            "data:image/png;base64,iVBORw0KGgo=",
                            txt,
                        ),
                        encoding="utf-8",
                    )
                    spec = importlib.util.spec_from_file_location("auditar_frontend_static", str(auditor))
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    audit_res = mod.audit_file(str(clean_html))
                    self.assertEqual(
                        audit_res.get("fail_count", 0),
                        0,
                        f"Frontend auditor failed ({lang}): {audit_res}",
                    )
        set_language("es")

    def test_99_qgis4_qt6_symbology_and_rational_tab_semidist_ui(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dem_tif, outlet_xy, manual_pts = _create_two_branch_basin_dem(tmp_path / "dem_cuenca.tif")
            topo = SemiDistributedEngine.delineate_subbasins(
                dem_basin_tif=dem_tif,
                output_dir=tmp_path / "sd",
                mode="manual_points",
                user_points_xy=manual_pts,
                outlet_xy=outlet_xy,
                default_cn=75.0,
            )
            sd_res = SemiDistributedEngine.run_simulation(
                topology=topo,
                idf_curve=self.SAMPLE_IDF,
                return_periods=(2, 10, 100),
            )

            os.environ.setdefault("PROJ_DATA", r"C:\OSGeo4W\share\proj")
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            from qgis.core import QgsApplication, QgsVectorLayer
            from hydro_torrens.core.symbology import HydrologySymbology
            from hydro_torrens.gui.rational_tab import RationalTab

            QgsApplication.setPrefixPath(r"C:\OSGeo4W\apps\qgis", True)
            qgs = QgsApplication([], True)
            qgs.initQgis()
            try:
                sub_lyr = QgsVectorLayer(topo["subbasins_shp"], "Subs_Test", "ogr")
                rch_lyr = QgsVectorLayer(topo["reaches_shp"], "Rchs_Test", "ogr")
                self.assertTrue(sub_lyr.isValid())
                self.assertTrue(rch_lyr.isValid())
                self.assertTrue(HydrologySymbology.style_subbasins(sub_lyr))
                self.assertTrue(HydrologySymbology.style_routing_reaches(rch_lyr))

                tab = RationalTab()
                tab.set_context_summary(ready=True, basin_name="Cuenca SD", area_km2=9.0, has_idf=True)
                tab.chk_enable_semidist.setChecked(True)
                tab.set_semidist_topology(topo)
                self.assertTrue(tab.btn_sd_edit_params.isEnabled())
                self.assertTrue(tab.btn_sd_export_hechms.isEnabled())

                tab.display_results({
                    "area_km2": 9.0,
                    "tc_min": 35.0,
                    "primary_rows": [
                        {"tr": 2, "c": 0.40, "i_mm_h": 30.0, "q_m3s": 10.0},
                        {"tr": 10, "c": 0.45, "i_mm_h": 45.0, "q_m3s": 22.0},
                        {"tr": 100, "c": 0.55, "i_mm_h": 70.0, "q_m3s": 42.0},
                    ],
                    "secondary_rows": [],
                    "domain_check": {"status": "OPTIMO", "label": "OK", "message": "OK"},
                    "semi_distributed": sd_res,
                })
                idx_sd = tab.cbo_chart_mode.findData("semi_distributed")
                self.assertGreaterEqual(idx_sd, 0)
                tab.cbo_chart_mode.setCurrentIndex(idx_sd)
                self.assertEqual(tab.results_tabs.count(), 2)
                self.assertEqual(tab.table_sd_subbasins.rowCount(), len(topo["subbasins"]))
                self.assertEqual(tab.table_sd_junctions.rowCount(), len(topo["junctions"]))
                self.assertTrue(tab.btn_export_sd_csv.isEnabled())
                tab.close()
                del tab, sub_lyr, rch_lyr
            finally:
                qgs.exitQgis()

    def test_05_exact_target_5_adaptive_uh_and_local_thiessen_rainfall(self):
        """Verifica N=5 exacto en modo auto, HU adaptativo por subcuenca y Thiessen multi-estación."""
        from osgeo import ogr, osr

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dem_tif, outlet_xy, _ = _create_two_branch_basin_dem(tmp_path / "dem_cuenca.tif")

            # Crear capa Thiessen GPKG con 2 estaciones (Oeste más lluviosa que Este)
            th_gpkg = tmp_path / "thiessen_final.gpkg"
            srs = osr.SpatialReference()
            srs.ImportFromEPSG(9377)
            drv = ogr.GetDriverByName("GPKG")
            ds = drv.CreateDataSource(str(th_gpkg))
            lyr = ds.CreateLayer("thiessen_cuenca", srs, ogr.wkbPolygon)
            lyr.CreateField(ogr.FieldDefn("codigo", ogr.OFTString))
            for code, x0, x1 in (("EST_W", 4800000.0, 4801500.0), ("EST_E", 4801500.0, 4803000.0)):
                ring = ogr.Geometry(ogr.wkbLinearRing)
                for xv, yv in ((x0, 2000000.0), (x1, 2000000.0), (x1, 2003000.0), (x0, 2003000.0), (x0, 2000000.0)):
                    ring.AddPoint_2D(xv, yv)
                poly = ogr.Geometry(ogr.wkbPolygon)
                poly.AddGeometry(ring)
                feat = ogr.Feature(lyr.GetLayerDefn())
                feat.SetGeometry(poly)
                feat.SetField("codigo", code)
                lyr.CreateFeature(feat)
                feat = None
            ds = None

            topo5 = SemiDistributedEngine.delineate_subbasins(
                dem_basin_tif=dem_tif,
                output_dir=tmp_path / "sd5",
                mode="auto",
                target_subbasins=5,
                outlet_xy=outlet_xy,
                default_cn=74.0,
                thiessen_gpkg=th_gpkg,
                station_quantiles_by_tr={
                    "EST_W": {"2": 80.0, "10": 120.0, "100": 180.0},
                    "EST_E": {"2": 50.0, "10": 80.0, "100": 120.0},
                },
                basin_quantiles_by_tr={"2": 65.0, "10": 100.0, "100": 150.0},
            )
            subs = topo5["subbasins"]
            self.assertEqual(len(subs), 5, f"Esperadas exactamente 5 subcuencas, obtenidas {len(subs)}")
            self.assertAlmostEqual(sum(s["area_pct"] for s in subs), 100.0, delta=0.2)

            # Verificar conservación exacta de masa areal de lluvia (sum((A_i/A_tot)*f_P,i) == 1.0)
            tot_a = sum(s["area_km2"] for s in subs)
            w_mean_fp = sum((s["area_km2"] / tot_a) * s["rain_factor"] for s in subs)
            self.assertAlmostEqual(w_mean_fp, 1.0, delta=0.01)
            # Debe haber contraste real entre subcuencas (no todas 1.000)
            fp_vals = [s["rain_factor"] for s in subs]
            self.assertGreater(max(fp_vals) - min(fp_vals), 0.15)
            for s in subs:
                self.assertEqual(s["rain_source"], "Thiessen post-QC")
                self.assertIn("mean_slope_pct", s)
                self.assertIn("uh_suggested_label", s)
                self.assertTrue(s.get("station_weights"))

            sd_auto = SemiDistributedEngine.run_simulation(
                topology=topo5,
                idf_curve=self.SAMPLE_IDF,
                return_periods=(2, 10, 100),
                uh_method="auto",
            )
            self.assertEqual(sd_auto["uh_method"], "auto")
            self.assertEqual(len(sd_auto["uh_used_by_sub"]), 5)
            self.assertEqual(sd_auto["n_subbasins"], 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
