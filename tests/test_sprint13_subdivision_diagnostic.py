# -*- coding: utf-8 -*-
"""
Pruebas TDD del Sprint 13 de HydroTorrens (PyQGIS 4.2.3 / Qt6):
  - core/subdivision_diagnostic.py (6 criterios cuantitativos, sesgo exacto de
    desigualdad de Jensen en SCS-CN, bimodalidad W(x), contraste de pendiente
    montaña-valle, CV pluviométrico, veredicto y regla de parsimonia).
  - core/rational_report.py (sección de Diagnóstico de Subdivisión en ES y EN,
    cumplimiento estricto del auditor estático frontend).
  - gui/rational_tab.py (actualización en vivo del semáforo en QGIS 4.2.3 / Qt6).

Ejecutar con:
  C:\\OSGeo4W\\bin\\python-qgis.bat -m unittest tests/test_sprint13_subdivision_diagnostic.py -v
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR.parent))

from hydro_torrens.core.i18n import set_language
from hydro_torrens.core.rational_report import RationalReportBuilder
from hydro_torrens.core.subdivision_diagnostic import SubdivisionDiagnosticEngine


class TestSprint13SubdivisionDiagnostic(unittest.TestCase):
    """Pruebas unitarias e integración QGIS 4 / Qt6 para Diagnóstico de Subdivisión."""

    def test_01_small_homogeneous_basin_keeps_lumped(self):
        morph = {
            "basic": {"area_km2": 4.2, "axial_length_km": 3.0},
            "shape": {"gravelius_kc": 1.24, "form_factor_ff": 0.47},
            "relief": {"relief_h_m": 280.0, "mean_slope_percent": 14.0},
            "width_function": {"counts": [1, 4, 9, 14, 18, 13, 8, 3, 1]},
            "longitudinal_profile": [
                (0.0, 1200.0), (0.6, 1245.0), (1.2, 1295.0),
                (1.8, 1350.0), (2.4, 1410.0), (3.0, 1480.0),
            ],
        }
        lc = {
            "stats": [
                {"code": "3.1.1", "name": "Bosque denso", "area_km2": 2.8, "percent": 66.7, "cn": 60.0},
                {"code": "2.3.1", "name": "Pastos limpios", "area_km2": 1.4, "percent": 33.3, "cn": 69.0},
            ],
            "cn_summary": {"enabled": True, "cn_amc2": 63.0, "hsg": "B"},
        }
        diag = SubdivisionDiagnosticEngine.evaluate(
            area_km2=4.2,
            morpho_payload=morph,
            land_cover_payload=lc,
            p10_24h_mm=95.0,
        )
        self.assertTrue(diag["enabled"])
        self.assertEqual(diag["verdict_code"], "AGREGADO_ADECUADO")
        self.assertEqual(diag["counts"]["subdivide"], 0)
        self.assertEqual(diag["suggested_subbasins"], "1 cuenca (agregada)")

    def test_02_strong_cn_contrast_triggers_jensen_bias(self):
        # 50% bosque (CN=55) + 50% urbano denso (CN=95), P10=65 mm -> fuerte sesgo de Jensen
        lc = {
            "stats": [
                {"code": "3.1.1", "name": "Bosque denso", "area_km2": 10.0, "percent": 50.0, "cn": 55.0},
                {"code": "1.1.1", "name": "Tejido urbano continuo", "area_km2": 10.0, "percent": 50.0, "cn": 95.0},
            ],
            "cn_summary": {
                "enabled": True,
                "cn_amc2": 75.0,
                "hsg": "B",
                "urban_natural_split": {
                    "pct_urban": 50.0,
                    "cn_urban_amc2": 95.0,
                    "cn_natural_amc2": 55.0,
                    "is_mixed": True,
                },
            },
        }
        diag = SubdivisionDiagnosticEngine.evaluate(
            area_km2=20.0,
            land_cover_payload=lc,
            p10_24h_mm=65.0,
        )
        jm = diag["jensen_metrics"]
        self.assertGreater(jm["q_distributed_mm"], jm["q_composite_mm"])
        self.assertGreaterEqual(jm["jensen_bias_pct"], 12.0)
        by_id = {c["id"]: c for c in diag["criteria"]}
        self.assertEqual(by_id["cn_jensen"]["status"], "SUBDIVIDIR")
        self.assertEqual(by_id["urban_concentration"]["status"], "SUBDIVIDIR")
        self.assertEqual(diag["verdict_code"], "SUBDIVISION_FUERTE")

    def test_03_large_andean_bimodal_steep_to_flat_basin(self):
        morph = {
            "basic": {"area_km2": 85.0, "axial_length_km": 20.5},
            "shape": {"gravelius_kc": 1.88, "form_factor_ff": 0.20},
            "relief": {"relief_h_m": 1850.0, "mean_slope_percent": 26.0},
            # Función de ancho claramente bimodal (dos lóbulos separados por valle profundo)
            "width_function": {"counts": [2, 10, 22, 18, 6, 3, 5, 16, 24, 15, 4, 1]},
            # Cabecera muy empinada (S_alta ~ 15%), tercio inferior plano (S_baja ~ 1.0%)
            "longitudinal_profile": [
                (0.0, 400.0), (3.0, 430.0), (6.0, 460.0),
                (9.0, 620.0), (12.0, 950.0), (15.0, 1450.0), (18.0, 2250.0),
            ],
        }
        freq = {
            "basin_quantiles_24h_mm": {"10": 110.0},
            "station_afh": {
                "ST1": {"quantiles_mm": {"10": 75.0}},
                "ST2": {"quantiles_mm": {"10": 145.0}},
            },
        }
        diag = SubdivisionDiagnosticEngine.evaluate(
            area_km2=85.0,
            morpho_payload=morph,
            freq_payload=freq,
            p10_24h_mm=110.0,
        )
        by_id = {c["id"]: c for c in diag["criteria"]}
        self.assertEqual(by_id["area_scale"]["status"], "SUBDIVIDIR")
        self.assertEqual(by_id["precip_orography"]["status"], "SUBDIVIDIR")
        self.assertEqual(by_id["shape_bimodality"]["status"], "SUBDIVIDIR")
        self.assertEqual(by_id["slope_regime"]["status"], "SUBDIVIDIR")
        self.assertEqual(diag["verdict_code"], "SUBDIVISION_FUERTE")
        self.assertEqual(diag["suggested_subbasins"], "3 a 7 subcuencas")

    def test_04_rational_html_report_includes_diagnostic_es_and_en(self):
        diag = SubdivisionDiagnosticEngine.evaluate(
            area_km2=60.0,
            morpho_payload={
                "basic": {"area_km2": 60.0, "axial_length_km": 16.0},
                "shape": {"gravelius_kc": 1.80, "form_factor_ff": 0.23},
                "relief": {"relief_h_m": 1600.0},
            },
            p10_24h_mm=90.0,
        )
        dummy_result = {
            "area_km2": 60.0,
            "tc_min": 45.0,
            "tc_note": "Kirpich",
            "mean_slope_pct": 12.0,
            "mean_slope_mm_per_m": 120.0,
            "p10_24h_mm": 90.0,
            "c_source_label": "Manual constante",
            "c_by_tr": {"2": 0.40, "10": 0.45, "100": 0.55},
            "q_by_tr_primary": {"2": 18.0, "10": 32.0, "100": 58.0},
            "primary_method_label": "Campos / Bell",
            "primary_eval_mode": "Interpolación",
            "domain_check": {"status": "ALERTA", "label": "Fuera de dominio Racional", "message": "Usar HU."},
            "primary_rows": [
                {"tr": 2, "c": 0.40, "i_mm_h": 27.0, "q_m3s": 18.0, "q_ls": 18000.0, "qs_m3s_km2": 0.30, "volume_m3": 48600.0, "q_bz_m3s": 15.0, "q_emp_m3s": 14.0},
                {"tr": 10, "c": 0.45, "i_mm_h": 42.6, "q_m3s": 32.0, "q_ls": 32000.0, "qs_m3s_km2": 0.53, "volume_m3": 86400.0, "q_bz_m3s": 25.0, "q_emp_m3s": 24.0},
                {"tr": 100, "c": 0.55, "i_mm_h": 63.3, "q_m3s": 58.0, "q_ls": 58000.0, "qs_m3s_km2": 0.97, "volume_m3": 156600.0, "q_bz_m3s": 44.0, "q_emp_m3s": 48.0},
            ],
            "secondary_rows": [],
            "subdivision_diagnostic": diag,
        }
        auditor = Path(
            r"C:\Users\valdo\.gemini\config\skills\diseno-frontend-ingenieria\scripts\auditar_frontend_static.py"
        )
        with tempfile.TemporaryDirectory() as tmp:
            for lang in ("es", "en"):
                set_language(lang)
                out_html = Path(tmp) / f"reporte_subdiv_{lang}.html"
                RationalReportBuilder.write_report(
                    out_html, dummy_result, basin_name="Cuenca Andina Test"
                )
                txt = out_html.read_text(encoding="utf-8")
                self.assertIn('id="subdivision"', txt)
                if lang == "en":
                    self.assertIn("Quantitative Watershed Subdivision Diagnostic", txt)
                if auditor.is_file():
                    clean_html = Path(tmp) / f"reporte_subdiv_{lang}_audit.html"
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

    def test_05_qgis4_qt6_rational_tab_subdivision_banner(self):
        os.environ.setdefault("PROJ_DATA", r"C:\OSGeo4W\share\proj")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from qgis.core import QgsApplication
        from hydro_torrens.gui.rational_tab import RationalTab

        QgsApplication.setPrefixPath(r"C:\OSGeo4W\apps\qgis", True)
        qgs = QgsApplication([], True)
        qgs.initQgis()
        try:
            tab = RationalTab()
            tab.set_context_summary(
                ready=True,
                basin_name="Cuenca Grande",
                area_km2=65.0,
                morpho_payload={
                    "basic": {"area_km2": 65.0, "axial_length_km": 17.0},
                    "shape": {"gravelius_kc": 1.82, "form_factor_ff": 0.22},
                    "relief": {"relief_h_m": 1620.0, "mean_slope_percent": 22.0},
                },
                has_idf=True,
                p10_24h_mm=105.0,
            )
            self.assertIsNotNone(tab._last_subdiv_diag)
            self.assertEqual(tab._last_subdiv_diag["verdict_code"], "SUBDIVISION_FUERTE")
            self.assertTrue(tab.btn_subdiv_detail.isEnabled())
            self.assertIn("3 a 7 subcuencas", tab.lbl_subdiv_banner.text())
            tab.close()
            del tab
        finally:
            qgs.exitQgis()


if __name__ == "__main__":
    unittest.main(verbosity=2)
