# -*- coding: utf-8 -*-
"""
Pruebas TDD del Sprint 12 de HydroTorrens (PyQGIS 4.2.3 / Qt6):
  - core/roughness.py (homologación CLC -> Manning n 2D, Strickler Ks = 1/n,
    Nikuradse ks = (26·n)^6, sobrescrituras editables del usuario, exportación
    de rugosidad_manning.shp + iber_usos_manning.txt + hecras_manning_table.csv).
  - core/land_cover_report.py (sección de Rugosidad Hidráulica 2D en ES y EN,
    cumplimiento estricto del auditor estático frontend).
  - core/symbology.py + gui/main_dialog.py (simbología graduada en QGIS 4.2.3,
    columna editable n (Manning) en table_land_cover, señal y restauración).

Ejecutar con:
  C:\\OSGeo4W\\bin\\python-qgis.bat -m unittest tests/test_sprint12_roughness.py -v
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest

from osgeo import ogr, osr

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR.parent))

from hydro_torrens.core.i18n import set_language
from hydro_torrens.core.land_cover_report import LandCoverReportBuilder
from hydro_torrens.core.roughness import (
    HydraulicRoughnessEngine,
    clamp_manning_n,
    lookup_manning_for_clc,
    manning_to_nikuradse,
    manning_to_strickler,
)


def _create_sample_clc_shp(out_shp: Path) -> Path:
    """Crea un shapefile de cobertura CLC con 3 polígonos en EPSG:9377."""
    drv = ogr.GetDriverByName("ESRI Shapefile")
    if out_shp.exists():
        drv.DeleteDataSource(str(out_shp))
    ds = drv.CreateDataSource(str(out_shp))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(9377)
    lyr = ds.CreateLayer("cobertura", srs, ogr.wkbPolygon, options=["ENCODING=UTF-8"])
    lyr.CreateField(ogr.FieldDefn("COD_CLC", ogr.OFTString))
    lyr.CreateField(ogr.FieldDefn("NOMBRE", ogr.OFTString))

    polys = [
        ("3.1.1", "Bosque denso", 4_800_000.0, 2_000_000.0, 2_000.0, 2_000.0),      # 4 km²
        ("2.3.1", "Pastos limpios", 4_802_000.0, 2_000_000.0, 2_000.0, 2_000.0),    # 4 km²
        ("1.2.2", "Red vial, ferroviaria y terrenos asociados", 4_804_000.0, 2_000_000.0, 1_000.0, 2_000.0),  # 2 km²
    ]
    defn = lyr.GetLayerDefn()
    for code, name, x0, y0, dx, dy in polys:
        ring = ogr.Geometry(ogr.wkbLinearRing)
        ring.AddPoint_2D(x0, y0)
        ring.AddPoint_2D(x0 + dx, y0)
        ring.AddPoint_2D(x0 + dx, y0 + dy)
        ring.AddPoint_2D(x0, y0 + dy)
        ring.AddPoint_2D(x0, y0)
        poly = ogr.Geometry(ogr.wkbPolygon)
        poly.AddGeometry(ring)
        feat = ogr.Feature(defn)
        feat.SetGeometry(poly)
        feat.SetField("COD_CLC", code)
        feat.SetField("NOMBRE", name)
        lyr.CreateFeature(feat)
        feat = None
    ds = None
    return out_shp


class TestSprint12HydraulicRoughness(unittest.TestCase):
    """Pruebas unitarias e integración QGIS 4 / Qt6 para Rugosidad Hidráulica 2D."""

    SAMPLE_STATS = [
        {"code": "3.1.1", "name": "Bosque denso", "area_km2": 4.0, "percent": 40.0, "cn": 55.0},
        {"code": "2.3.1", "name": "Pastos limpios", "area_km2": 4.0, "percent": 40.0, "cn": 69.0},
        {"code": "1.2.2", "name": "Red vial, ferroviaria y terrenos asociados", "area_km2": 2.0, "percent": 20.0, "cn": 98.0},
    ]

    def test_01_lookup_and_physical_conversions(self):
        r_forest = lookup_manning_for_clc("3.1.1.1.2")
        self.assertEqual(r_forest["clc_matched"], "3.1.1")
        self.assertAlmostEqual(r_forest["n_suggested"], 0.120, places=3)

        r_road = lookup_manning_for_clc("122")
        self.assertEqual(r_road["clc_matched"], "1.2.2")
        self.assertAlmostEqual(r_road["n_suggested"], 0.016, places=3)

        self.assertAlmostEqual(manning_to_strickler(0.040), 25.0, places=2)
        self.assertAlmostEqual(manning_to_nikuradse(0.016), (26.0 * 0.016) ** 6, places=4)
        self.assertEqual(clamp_manning_n(0.001), 0.010)
        self.assertEqual(clamp_manning_n(1.500), 0.500)

    def test_02_weighted_summary_and_user_overrides(self):
        # Sugeridos: 0.40*0.120 + 0.40*0.035 + 0.20*0.016 = 0.048 + 0.014 + 0.0032 = 0.0652
        s_def = HydraulicRoughnessEngine.compute_roughness_summary(self.SAMPLE_STATS)
        self.assertTrue(s_def["enabled"])
        self.assertAlmostEqual(s_def["weighted_n"], 0.0652, places=4)
        self.assertAlmostEqual(s_def["weighted_ks"], 1.0 / 0.0652, places=1)
        self.assertEqual(s_def["customized_count"], 0)
        self.assertEqual(s_def["by_clc_code"]["3.1.1"]["origin"], "Sugerido")

        # Sobrescribir Pastos (2.3.1) a 0.045 -> 0.40*0.120 + 0.40*0.045 + 0.20*0.016 = 0.0692
        s_usr = HydraulicRoughnessEngine.compute_roughness_summary(
            self.SAMPLE_STATS, custom_overrides={"2.3.1": 0.045}
        )
        self.assertAlmostEqual(s_usr["weighted_n"], 0.0692, places=4)
        self.assertEqual(s_usr["customized_count"], 1)
        self.assertEqual(s_usr["by_clc_code"]["2.3.1"]["origin"], "Usuario")
        self.assertAlmostEqual(s_usr["by_clc_code"]["2.3.1"]["manning_n"], 0.045, places=4)

    def test_03_export_shapefile_and_iber_hecras_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            clc_shp = _create_sample_clc_shp(tmp_path / "cobertura.shp")
            summary = HydraulicRoughnessEngine.compute_roughness_summary(
                self.SAMPLE_STATS, custom_overrides={"2.3.1": 0.045}
            )
            out_shp = HydraulicRoughnessEngine.export_roughness_shapefile(
                clc_shp, tmp_path / "rugosidad_manning.shp", summary
            )
            self.assertTrue(Path(out_shp).is_file())

            ds = ogr.Open(out_shp, 0)
            self.assertIsNotNone(ds)
            try:
                lyr = ds.GetLayer(0)
                self.assertEqual(lyr.GetFeatureCount(), 3)
                feats = {f.GetField("CLC_COD"): f for f in lyr}
                self.assertAlmostEqual(feats["3.1.1"].GetField("MANNING_N"), 0.120, places=3)
                self.assertEqual(feats["3.1.1"].GetField("ORIGEN_N"), "Sugerido")
                self.assertAlmostEqual(feats["2.3.1"].GetField("MANNING_N"), 0.045, places=3)
                self.assertEqual(feats["2.3.1"].GetField("ORIGEN_N"), "Usuario")
                self.assertAlmostEqual(feats["1.2.2"].GetField("STRICK_KS"), 62.5, places=1)
                self.assertAlmostEqual(
                    sum(f.GetField("PCT_CUENCA") for f in feats.values()), 100.0, places=1
                )
            finally:
                ds = None

            aux = HydraulicRoughnessEngine.export_auxiliary_tables(summary, tmp_path)
            iber_txt = Path(aux["iber_txt"]).read_text(encoding="utf-8")
            hec_csv = Path(aux["hecras_csv"]).read_text(encoding="utf-8")
            self.assertIn("2.3.1\tPastos limpios\t0.0450", iber_txt)
            self.assertIn("LandCover_Code,LandCover_Name,Manning_n", hec_csv)
            self.assertIn("2.3.1,Pastos limpios,0.0450", hec_csv)

    def test_04_html_report_es_and_en_pass_frontend_auditor(self):
        summary = HydraulicRoughnessEngine.compute_roughness_summary(
            self.SAMPLE_STATS, custom_overrides={"2.3.1": 0.045}
        )
        auditor = Path(
            r"C:\Users\valdo\.gemini\config\skills\diseno-frontend-ingenieria\scripts\auditar_frontend_static.py"
        )
        with tempfile.TemporaryDirectory() as tmp:
            for lang in ("es", "en"):
                set_language(lang)
                out_html = Path(tmp) / f"reporte_lc_{lang}.html"
                LandCoverReportBuilder.write_report(
                    out_html,
                    basin_name="Cuenca Prueba",
                    stats=self.SAMPLE_STATS,
                    roughness_summary=summary,
                )
                txt = out_html.read_text(encoding="utf-8")
                self.assertIn("rugosidad_manning.shp", txt)
                self.assertIn("0.069", txt)
                if lang == "en":
                    self.assertIn("2D Hydraulic Roughness", txt)
                    self.assertIn("Basin roughness summary", txt)
                if auditor.is_file():
                    spec = importlib.util.spec_from_file_location("auditar_frontend_static", str(auditor))
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    audit_res = mod.audit_file(str(out_html))
                    self.assertEqual(
                        audit_res.get("fail_count", 0),
                        0,
                        f"Frontend auditor failed ({lang}): {audit_res}",
                    )
        set_language("es")

    def test_05_qgis4_symbology_and_editable_dialog_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            clc_shp = _create_sample_clc_shp(tmp_path / "cobertura_qgis.shp")
            summary = HydraulicRoughnessEngine.compute_roughness_summary(self.SAMPLE_STATS)
            out_shp = HydraulicRoughnessEngine.export_roughness_shapefile(
                clc_shp, tmp_path / "rugosidad_manning.shp", summary
            )

            os.environ.setdefault("PROJ_DATA", r"C:\OSGeo4W\share\proj")
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            from qgis.PyQt.QtCore import Qt
            from qgis.core import QgsApplication, QgsVectorLayer
            from hydro_torrens.core.symbology import HydrologySymbology
            from hydro_torrens.gui.main_dialog import HydroTorrensDialog

            QgsApplication.setPrefixPath(r"C:\OSGeo4W\apps\qgis", True)
            qgs = QgsApplication([], True)
            qgs.initQgis()
            try:
                lyr = QgsVectorLayer(out_shp, "Rugosidad_Test", "ogr")
                self.assertTrue(lyr.isValid())
                self.assertEqual(lyr.featureCount(), 3)
                self.assertTrue(HydrologySymbology.style_manning_roughness(lyr))

                dlg = HydroTorrensDialog()
                emitted: list[dict] = []
                dlg.roughness_overrides_changed.connect(lambda d: emitted.append(d))
                dlg.display_land_cover(
                    self.SAMPLE_STATS,
                    metadata={"roughness_summary": summary},
                )
                n_col = dlg._lc_manning_col_idx
                self.assertGreaterEqual(n_col, 4)
                # Columna n editable, columna código solo lectura
                self.assertTrue(
                    bool(dlg.table_land_cover.item(0, n_col).flags() & Qt.ItemFlag.ItemIsEditable)
                )
                self.assertFalse(
                    bool(dlg.table_land_cover.item(0, 0).flags() & Qt.ItemFlag.ItemIsEditable)
                )
                # Simular edición del usuario en fila 1 (Pastos 2.3.1 -> 0.045)
                dlg.table_land_cover.item(1, n_col).setText("0.045")
                self.assertEqual(len(emitted), 1)
                self.assertAlmostEqual(emitted[-1]["weighted_n"], 0.0692, places=4)
                self.assertTrue(dlg.btn_reset_roughness.isEnabled())

                # Restaurar valores sugeridos
                dlg._on_reset_roughness_clicked()
                self.assertEqual(len(emitted), 2)
                self.assertAlmostEqual(emitted[-1]["weighted_n"], 0.0652, places=4)
                self.assertFalse(dlg.btn_reset_roughness.isEnabled())
                dlg.close()
                del dlg, lyr
            finally:
                qgs.exitQgis()


if __name__ == "__main__":
    unittest.main(verbosity=2)
