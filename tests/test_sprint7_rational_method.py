# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Suite TDD Sprint 7: Coeficiente de Escorrentía C (Suárez, 2001) + Paso 6
 Caudal Pico por el Método Racional (QGIS 4.2.3 / PyQt6)
 Archivo: tests/test_sprint7_rational_method.py
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import gc
import os
import importlib.util
from pathlib import Path
import re
import sys
import tempfile
import unittest

import numpy as np
from osgeo import gdal, ogr, osr

PLUGIN_PARENT = Path(__file__).resolve().parents[2]
if str(PLUGIN_PARENT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_PARENT))

from hydro_torrens.core.frequency_analysis import (
    RETURN_PERIODS,
    idf_from_quantiles_campos_bell,
    idf_invias_basin_weighted,
)
from hydro_torrens.core.rational_method import (
    RationalMethodEngine,
    classify_rational_area_domain,
)
from hydro_torrens.core.rational_report import RationalReportBuilder
from hydro_torrens.core.runoff_coefficient import (
    SLOPE_CLASS_HIGH,
    SLOPE_CLASS_LOW,
    SLOPE_CLASS_NA,
    SUAREZ_2001_TABLE,
    RunoffCoefficientEngine,
    interpolate_suarez_c,
    map_clc_to_suarez_category,
    suarez_c_series,
)

FRONTEND_AUDITOR = Path(
    r"C:\Users\valdo\.gemini\config\skills\diseno-frontend-ingenieria\scripts\auditar_frontend_static.py"
)


def _audit_html(html_text: str, tmp_path: Path, stem: str) -> None:
    if not FRONTEND_AUDITOR.is_file():
        return
    audit_html = tmp_path / f"{stem}_audit.html"
    audit_html.write_text(
        re.sub(
            r"data:image/png;base64,[A-Za-z0-9+/=]+",
            "data:image/png;base64,iVBORw0KGgo=",
            html_text,
        ),
        encoding="utf-8",
    )
    spec = importlib.util.spec_from_file_location(
        "auditar_frontend_static", str(FRONTEND_AUDITOR)
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    audit_res = mod.audit_file(str(audit_html))
    if audit_res.get("status") != "PASS":
        raise AssertionError(
            f"auditar_frontend_static.py reportó FAIL en {stem}:\n{audit_res}"
        )


def _build_synthetic_basin_clc_slope(tmp_path: Path):
    """
    Cuenca 500 m × 500 m (0.25 km²):
      - Mitad Oeste (x: 0..250): Bosque denso (3.1.1) -> 50 % área
      - Mitad Este (x: 250..450): Pastos limpios (2.3.1) -> 40 % área
      - Franja Este (x: 450..500): Red vial (1.2.2) -> 10 % área
    Pendientes (%):
      - Mitad Norte (y: 0..250): 4.0 % (0–7 %)
      - Mitad Sur  (y: 250..500): 18.0 % (> 7 %)
    """
    ox, oy = 4_830_000.0, 2_120_500.0
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(9377)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    drv = ogr.GetDriverByName("ESRI Shapefile")

    def _rect(x0, y0, x1, y1):
        ring = ogr.Geometry(ogr.wkbLinearRing)
        for px, py in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)):
            ring.AddPoint_2D(px, py)
        poly = ogr.Geometry(ogr.wkbPolygon)
        poly.AddGeometry(ring)
        return poly

    # 1. Cuenca
    basin_shp = tmp_path / "cuenca.shp"
    ds_b = drv.CreateDataSource(str(basin_shp))
    lb = ds_b.CreateLayer("cuenca", srs, ogr.wkbPolygon)
    fb = ogr.Feature(lb.GetLayerDefn())
    fb.SetGeometry(_rect(ox, oy - 500.0, ox + 500.0, oy))
    lb.CreateFeature(fb)
    fb = None
    ds_b = None

    # 2. Punto de drenaje
    pour_shp = tmp_path / "punto_drenaje.shp"
    ds_p = drv.CreateDataSource(str(pour_shp))
    lp = ds_p.CreateLayer("punto", srs, ogr.wkbPoint)
    pt = ogr.Geometry(ogr.wkbPoint)
    pt.AddPoint_2D(ox + 250.0, oy - 500.0)
    fp = ogr.Feature(lp.GetLayerDefn())
    fp.SetGeometry(pt)
    lp.CreateFeature(fp)
    fp = None
    ds_p = None

    # 3. Cobertura CLC
    lc_shp = tmp_path / "cobertura_cuenca.shp"
    ds_c = drv.CreateDataSource(str(lc_shp))
    lc = ds_c.CreateLayer("cobertura", srs, ogr.wkbPolygon)
    lc.CreateField(ogr.FieldDefn("COD_CLC", ogr.OFTString))
    lc.CreateField(ogr.FieldDefn("NOMBRE", ogr.OFTString))
    lc.CreateField(ogr.FieldDefn("CATEGORIA", ogr.OFTString))
    lc.CreateField(ogr.FieldDefn("AREA_KM2", ogr.OFTReal))
    polys_spec = [
        ("3.1.1", "Bosque denso", _rect(ox, oy - 500.0, ox + 250.0, oy)),
        ("2.3.1", "Pastos limpios", _rect(ox + 250.0, oy - 500.0, ox + 450.0, oy)),
        ("1.2.2", "Red vial", _rect(ox + 450.0, oy - 500.0, ox + 500.0, oy)),
    ]
    for code, nm, g in polys_spec:
        f = ogr.Feature(lc.GetLayerDefn())
        f.SetField("COD_CLC", code)
        f.SetField("NOMBRE", nm)
        f.SetField("CATEGORIA", f"{code} {nm}")
        f.SetField("AREA_KM2", g.GetArea() / 1_000_000.0)
        f.SetGeometry(g)
        lc.CreateFeature(f)
        f = None
    ds_c = None

    # 4. Ráster de pendientes (%) 50×50 de 10 m: mitad norte 4 %, mitad sur 18 %
    slope_tif = tmp_path / "pendientes_cuenca_pct.tif"
    arr = np.full((50, 50), 4.0, dtype=np.float32)
    arr[25:, :] = 18.0
    rdrv = gdal.GetDriverByName("GTiff")
    rds = rdrv.Create(str(slope_tif), 50, 50, 1, gdal.GDT_Float32)
    rds.SetGeoTransform((ox, 10.0, 0.0, oy, 0.0, -10.0))
    rds.SetProjection(srs.ExportToWkt())
    rb = rds.GetRasterBand(1)
    rb.SetNoDataValue(-9999.0)
    rb.WriteArray(arr)
    rb.FlushCache()
    rds = None

    return basin_shp, pour_shp, lc_shp, slope_tif


class TestSprint7RationalMethod(unittest.TestCase):
    """Pruebas TDD de Coeficiente de Escorrentía C (Suárez 2001) y Paso 6 Método Racional."""

    def test_01_suarez_table_errata_fix_and_semilog_interpolation(self):
        # Corrección documentada Bosque >7% Tr=25 -> 0.45 (Chow et al. 1988)
        self.assertAlmostEqual(interpolate_suarez_c("bosque", SLOPE_CLASS_HIGH, 25), 0.45, places=4)
        self.assertAlmostEqual(interpolate_suarez_c("mezcla_asfaltica", SLOPE_CLASS_NA, 10), 0.81, places=4)
        self.assertAlmostEqual(interpolate_suarez_c("concretos_techos", SLOPE_CLASS_NA, 100), 0.97, places=4)

        # Monotonicidad estricta en las 12 filas de la tabla sobre los 10 Tr de HydroTorrens
        for cat, slp in SUAREZ_2001_TABLE:
            ser = suarez_c_series(cat, slp, return_periods=RETURN_PERIODS)
            vals = [ser[str(t)] for t in RETURN_PERIODS]
            for a, b in zip(vals, vals[1:]):
                self.assertLessEqual(a, b, f"No monótono en ({cat}, {slp}): {vals}")
            self.assertLessEqual(max(vals), 1.0)

        # Periodos interpolados (15, 20, 200) estrictamente entre sus vecinos tabulados
        c10 = interpolate_suarez_c("tierra_cultivada", SLOPE_CLASS_LOW, 10)
        c15 = interpolate_suarez_c("tierra_cultivada", SLOPE_CLASS_LOW, 15)
        c20 = interpolate_suarez_c("tierra_cultivada", SLOPE_CLASS_LOW, 20)
        c25 = interpolate_suarez_c("tierra_cultivada", SLOPE_CLASS_LOW, 25)
        self.assertTrue(c10 < c15 < c20 < c25)

        # Homologación CLC -> Suárez
        self.assertEqual(map_clc_to_suarez_category("1.2.2"), "mezcla_asfaltica")
        self.assertEqual(map_clc_to_suarez_category("1.1.2"), "concretos_techos")
        self.assertEqual(map_clc_to_suarez_category("2.1.1"), "tierra_cultivada")
        self.assertEqual(map_clc_to_suarez_category("2.3.1"), "pastos_gt75")
        self.assertEqual(map_clc_to_suarez_category("3.1.1"), "bosque")

    def test_02_spatial_cross_clc_x_slope_and_weighted_c(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            basin_shp, _, lc_shp, slope_tif = _build_synthetic_basin_clc_slope(tmp_path)
            out_c_shp = tmp_path / "coeficiente_escorrentia_c.shp"

            res = RunoffCoefficientEngine.compute_runoff_coefficients(
                land_cover_shp_path=str(lc_shp),
                output_shp_path=str(out_c_shp),
                slope_raster_path=str(slope_tif),
                basin_shp_path=str(basin_shp),
            )
            self.assertTrue(res["enabled"])
            self.assertTrue(res["spatial_slope_used"])
            self.assertTrue(out_c_shp.is_file())
            self.assertAlmostEqual(res["total_area_km2"], 0.25, delta=0.002)

            # Valor analítico exacto para Tr=10:
            # 25% Bosque 0-7% (0.36) + 25% Bosque >7% (0.41)
            # + 20% Pastos>75 0-7% (0.35) + 20% Pastos>75 >7% (0.40)
            # + 10% Asfalto (0.81) = 0.09 + 0.1025 + 0.07 + 0.08 + 0.081 = 0.4235
            expected_c10 = 0.25 * 0.36 + 0.25 * 0.41 + 0.20 * 0.35 + 0.20 * 0.40 + 0.10 * 0.81
            self.assertAlmostEqual(res["weighted_c_by_tr"]["10"], expected_c10, delta=0.003)

            # Verificar campos C_TR2..C_TR500 en el shapefile generado
            ds = ogr.Open(str(out_c_shp))
            self.assertIsNotNone(ds)
            lyr = ds.GetLayer(0)
            fnames = [lyr.GetLayerDefn().GetFieldDefn(i).GetName() for i in range(lyr.GetLayerDefn().GetFieldCount())]
            self.assertIn("CAT_SUAREZ", fnames)
            self.assertIn("PEND_CLASE", fnames)
            self.assertIn("C_TR10", fnames)
            self.assertIn("C_TR100", fnames)
            self.assertEqual(lyr.GetFeatureCount(), 5)  # 2 Bosque + 2 Pastos + 1 Asfalto
            ds = None

            # Prueba de estrés/rendimiento: ráster de pendientes ruidoso 800×800 con miles de
            # oscilaciones 6.8% / 7.2% (antes colgaba en Union O(N²); ahora debe terminar < 5 s)
            import time
            noisy_tif = tmp_path / "pendiente_ruidosa_800.tif"
            rng = np.random.default_rng(7)
            noisy_arr = rng.uniform(5.0, 9.5, size=(800, 800)).astype(np.float32)
            ox, oy = 4_830_000.0, 2_120_500.0
            srs = osr.SpatialReference()
            srs.ImportFromEPSG(9377)
            rds = gdal.GetDriverByName("GTiff").Create(str(noisy_tif), 800, 800, 1, gdal.GDT_Float32)
            rds.SetGeoTransform((ox - 100.0, 1.0, 0.0, oy + 100.0, 0.0, -1.0))
            rds.SetProjection(srs.ExportToWkt())
            rds.GetRasterBand(1).WriteArray(noisy_arr)
            rds.FlushCache()
            rds = None

            t0 = time.perf_counter()
            res_fast = RunoffCoefficientEngine.compute_runoff_coefficients(
                land_cover_shp_path=str(lc_shp),
                output_shp_path=str(tmp_path / "c_fast.shp"),
                slope_raster_path=str(noisy_tif),
                basin_shp_path=str(basin_shp),
            )
            elapsed = time.perf_counter() - t0
            self.assertTrue(res_fast["enabled"])
            self.assertLess(elapsed, 5.0, f"El cruce CLC × Pendiente tardó demasiado: {elapsed:.2f} s")
            self.assertAlmostEqual(res_fast["total_area_km2"], 0.25, delta=0.005)

    def test_03_rational_method_dual_idf_outlet_shp_and_html_0_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            basin_shp, pour_shp, lc_shp, slope_tif = _build_synthetic_basin_clc_slope(tmp_path)
            res_c = RunoffCoefficientEngine.compute_runoff_coefficients(
                land_cover_shp_path=str(lc_shp),
                output_shp_path=str(tmp_path / "c.shp"),
                slope_raster_path=str(slope_tif),
                basin_shp_path=str(basin_shp),
            )

            # Simular payload IDF dual de Pestaña 5
            bq = {"2": 65.0, "5": 85.0, "10": 98.0, "15": 105.0, "20": 110.0, "25": 114.0, "50": 126.0, "100": 138.0, "200": 150.0, "500": 165.0}
            idf1 = idf_from_quantiles_campos_bell(bq)
            idf2 = idf_invias_basin_weighted([
                {"code": "35010020", "name": "Acacías", "mean_24h_mm": 72.0, "region_idf": "R4", "weight": 1.0}
            ])
            freq_payload = {
                "area_km2": 0.25,
                "basin_quantiles_24h_mm": bq,
                "idf_campos_bell": idf1,
                "idf_invias": idf2,
            }
            morpho_payload = {
                "relief": {"mean_slope_percent": 11.0},
                "time_of_concentration": {
                    "methods": [
                        {"method": "Kirpich (1940)", "minutes": 12.5, "in_domain": True},
                        {"method": "Témez (1978)", "minutes": 19.2, "in_domain": True},
                        {"method": "Giandotti (1934)", "minutes": 28.4, "in_domain": True},
                    ],
                    "summary": {"median_minutes": 19.2, "min_minutes": 12.5, "max_minutes": 28.4},
                },
            }

            rat = RationalMethodEngine.compute(
                area_km2=0.25,
                tc_min=18.5,
                tc_note="Promedio ponderado Kirpich y Témez por pendiente media de 11 %.",
                c_by_tr=res_c["weighted_c_by_tr"],
                c_source_label=res_c["method"],
                freq_payload=freq_payload,
                primary_idf_method="campos_bell",
                morpho_payload=morpho_payload,
                runoff_c_payload=res_c,
            )

            self.assertEqual(rat["domain_check"]["status"], "OPTIMO")
            self.assertEqual(classify_rational_area_domain(1.5)["status"], "CAUTELA")
            self.assertEqual(classify_rational_area_domain(5.0)["status"], "ALERTA")
            self.assertEqual(len(rat["primary_rows"]), len(RETURN_PERIODS))
            self.assertEqual(len(rat["secondary_rows"]), len(RETURN_PERIODS))
            self.assertEqual(len(rat["tc_sensitivity_q100"]), 3)

            # Verificar los 3 métodos exactos en Tr=100:
            # 1) Racional: Q = C * i * A / 3.6
            # 2) Bürkli-Ziegler: Q = (1/360) * C * i * (S_mm/m)^(1/4) * (A_ha)^(3/4)
            # 3) Empírico: Q = 0.06 * P10 * log10(Tr) * A^0.75
            import math
            r100 = next(r for r in rat["primary_rows"] if r["tr"] == 100)
            q100_check = (r100["c"] * r100["i_mm_h"] * 0.25) / 3.6
            q100_bz_check = (1.0 / 360.0) * r100["c"] * r100["i_mm_h"] * ((11.0 * 10.0) ** 0.25) * (25.0 ** 0.75)
            q100_emp_check = 0.06 * 98.0 * math.log10(100.0) * (0.25 ** 0.75)
            self.assertAlmostEqual(r100["q_m3s"], q100_check, places=3)
            self.assertAlmostEqual(r100["q_bz_m3s"], q100_bz_check, places=3)
            self.assertAlmostEqual(r100["q_emp_m3s"], q100_emp_check, places=3)

            # Shapefile puntual de salida (incluye Q_TR100, Q_BZ100 y Q_EMP100)
            outlet_shp = tmp_path / "caudal_racional_salida.shp"
            RationalMethodEngine.write_outlet_discharge_shapefile(
                pour_point_shp_path=str(pour_shp),
                output_shp_path=str(outlet_shp),
                rational_result=rat,
                basin_name="Microcuenca Acacías",
            )
            self.assertTrue(outlet_shp.is_file())
            ods = ogr.Open(str(outlet_shp))
            ofeat = ods.GetLayer(0).GetNextFeature()
            self.assertAlmostEqual(float(ofeat.GetField("Q_TR100")), r100["q_m3s"], places=3)
            self.assertAlmostEqual(float(ofeat.GetField("Q_BZ100")), r100["q_bz_m3s"], places=3)
            self.assertAlmostEqual(float(ofeat.GetField("Q_EMP100")), r100["q_emp_m3s"], places=3)
            ods = None

            # Informe HTML 300 DPI + auditoría frontend 0 FAIL (incluye los 3 métodos)
            html_path = tmp_path / "informe_caudal_racional.html"
            RationalReportBuilder.write_report(html_path, rat, basin_name="Microcuenca Acacías")
            html_txt = html_path.read_text(encoding="utf-8")
            self.assertIn("<h2>1. Resumen ejecutivo</h2>", html_txt)
            self.assertIn("Suárez (2001)", html_txt)
            self.assertIn("<i>Q</i>(<i>T</i><sub>r</sub>) = [ <i>C</i>(<i>T</i><sub>r</sub>)", html_txt)
            self.assertIn("Bürkli-Ziegler", html_txt)
            self.assertIn("0.06 &middot; <i>P</i><sub>10</sub> &middot; log<sub>10</sub>(<i>T</i><sub>r</sub>)", html_txt)
            self.assertIn("data:image/png;base64,", html_txt)
            _audit_html(html_txt, tmp_path, "informe_caudal_racional")

    def test_99_qgis4_symbology_and_tab6_rational_ui(self):
        """Último test (exitQgis): simbología C/Q y Pestaña 6 Caudal Racional en QGIS 4.2.3."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from qgis.core import QgsApplication, QgsVectorLayer
        from hydro_torrens.core.symbology import HydrologySymbology
        from hydro_torrens.gui.main_dialog import HydroTorrensDialog

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            qgs = QgsApplication([], False)
            qgs.initQgis()
            try:
                basin_shp, pour_shp, lc_shp, slope_tif = _build_synthetic_basin_clc_slope(tmp_path)
                out_c = tmp_path / "c_qgis4.shp"
                res_c = RunoffCoefficientEngine.compute_runoff_coefficients(
                    land_cover_shp_path=str(lc_shp),
                    output_shp_path=str(out_c),
                    slope_raster_path=str(slope_tif),
                    basin_shp_path=str(basin_shp),
                )
                lc_lyr = QgsVectorLayer(str(out_c), "Coef_C", "ogr")
                self.assertTrue(lc_lyr.isValid())
                self.assertTrue(HydrologySymbology.style_runoff_coefficient(lc_lyr))
                del lc_lyr

                bq = {"2": 65.0, "5": 85.0, "10": 98.0, "15": 105.0, "20": 110.0, "25": 114.0, "50": 126.0, "100": 138.0, "200": 150.0, "500": 165.0}
                rat = RationalMethodEngine.compute(
                    area_km2=0.25,
                    tc_min=16.0,
                    c_by_tr=res_c["weighted_c_by_tr"],
                    freq_payload={"basin_quantiles_24h_mm": bq, "idf_campos_bell": idf_from_quantiles_campos_bell(bq)},
                    runoff_c_payload=res_c,
                )
                out_q = tmp_path / "q_salida.shp"
                RationalMethodEngine.write_outlet_discharge_shapefile(
                    pour_point_shp_path=str(pour_shp),
                    output_shp_path=str(out_q),
                    rational_result=rat,
                )
                q_lyr = QgsVectorLayer(str(out_q), "Q_Salida", "ogr")
                self.assertTrue(q_lyr.isValid())
                self.assertTrue(HydrologySymbology.style_rational_outlet(q_lyr))
                del q_lyr
                gc.collect()

                dlg = HydroTorrensDialog()
                self.assertEqual(dlg.tabs.count(), 7)
                self.assertEqual(dlg.tabs.tabText(5), "6. Caudales de Diseño")
                self.assertTrue(dlg.chk_lc_compute_c.isChecked())

                # Pestaña 6: el usuario escribe su propio Tc + nota
                rtab = dlg.tab_rational
                rtab.set_context_summary(
                    ready=True,
                    basin_name="Microcuenca Acacías",
                    area_km2=0.25,
                    runoff_c_payload=res_c,
                    has_idf=True,
                )
                rtab.spn_tc_min.setValue(22.5)
                rtab.txt_tc_note.setText("Criterio técnico manual")
                r_in = rtab.get_inputs()
                self.assertAlmostEqual(r_in["tc_min"], 22.5, places=2)
                self.assertEqual(r_in["tc_note"], "Criterio técnico manual")

                rtab.display_results(rat)
                self.assertEqual(rtab.table_discharges.rowCount(), len(RETURN_PERIODS))
                self.assertTrue(rtab.btn_export_csv.isEnabled())
                self.assertTrue(rtab.btn_export_html.isEnabled())

                dlg.close()
                del dlg
                gc.collect()
            finally:
                qgs.exitQgis()


if __name__ == "__main__":
    unittest.main(verbosity=2)
