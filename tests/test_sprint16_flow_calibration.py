# -*- coding: utf-8 -*-
"""
Pruebas unitarias Sprint 16:
  1. Exclusión de estaciones desmarcadas en Paso 5 + nota al pie en reporte hidrológico.
  2. Ingesta DHIME IDEAM (mensual/diario), auto-detección de temporalidad, QA/QC AMS,
     Mann-Kendall, Pettitt, MGBT, 11 distribuciones + IC-95 %, métricas Moriasi/Gupta
     y optimización física acotada (CN + Clark ρ / SCS PRF).
  3. Sección 9 de calibración en reporte_caudales_diseno.html (ES y EN, 0 FAIL).
  4. Interfaz Qt6 CalibrationTab + botón CTA de BasinBar en QGIS 4.2.3.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

PLUGIN_PARENT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PLUGIN_PARENT not in sys.path:
    sys.path.insert(0, PLUGIN_PARENT)

from hydro_torrens.core.flow_calibration import (
    FlowCalibrationEngine,
    fuller_peak_factor,
    parse_discharge_file,
)
from hydro_torrens.core.frequency_analysis import idf_from_quantiles_campos_bell
from hydro_torrens.core.hydrology_report import HydrologyReportBuilder
from hydro_torrens.core.i18n import set_language
from hydro_torrens.core.rational_report import RationalReportBuilder
from hydro_torrens.core.unit_hydrographs import UnitHydrographEngine


class TestSprint16FlowCalibration(unittest.TestCase):
    def test_01_step5_excluded_stations_omitted_from_table_with_audit_footnote(self):
        html = HydrologyReportBuilder.render_html(
            basin_name="Cuenca Test",
            stations_payload={
                "basin": {"area_km2": 100.0},
                "stations": [
                    {"code": "35180030", "name": "HUMAPO", "category": "Pluviométrica", "state": "Activa", "altitude_m": 187, "distance_km": 3.1, "thiessen_weight_pct": 60.0, "region_idf": "R4", "included": True},
                    {"code": "35130010", "name": "LA PLATA", "category": "Pluviométrica", "state": "Activa", "altitude_m": 244, "distance_km": 0.0, "thiessen_weight_pct": 40.0, "region_idf": "R4", "included": True},
                    {"code": "35185010", "name": "LA PALOMERA", "category": "Agrometeorológica", "state": "Activa", "altitude_m": 182, "distance_km": 4.5, "thiessen_weight_pct": 0.0, "region_idf": "R4", "included": False},
                ],
                "user_excluded_stations": [{"code": "35185010", "name": "LA PALOMERA"}],
            },
        )
        # No debe aparecer en filas de Tabla 1 ni en conteo "3 estaciones"
        self.assertIn("Se evaluaron 2 estación(es) IDEAM", html)
        self.assertNotIn("<td>35185010</td>", html)
        # Sí debe aparecer en la nota al pie de trazabilidad
        self.assertIn("Nota de trazabilidad", html)
        self.assertIn("35185010 (LA PALOMERA)", html)

    def test_02_parse_dhime_temporality_and_full_calibration_engine(self):
        with tempfile.TemporaryDirectory() as td:
            csv_p = Path(td) / "caudal_max_mensual.csv"
            rng = np.random.default_rng(123)
            lines = ["CodigoEstacion,NombreEstacion,Variable,Parametro,Fecha,Unidad,Valor,NivelAprobacion"]
            for yr in range(1995, 2025):
                for mo in range(1, 13):
                    # Ciclo estacional con pico mayo-julio
                    base = 180.0 if mo in (5, 6, 7) else 45.0
                    val = max(10.0, base + float(rng.normal(0, 35.0)))
                    lines.append(f"35127020,CAMPAMENTO YUCAO,CAUDAL,Caudal máximo mensual,{yr}-{mo:02d}-01 00:00,m^3/s,{val:.2f},Preliminar")
            # Añadir un año incompleto (solo 2 meses) que debe descartarse
            lines.append("35127020,CAMPAMENTO YUCAO,CAUDAL,Caudal máximo mensual,2025-01-01 00:00,m^3/s,18.50,Preliminar")
            csv_p.write_text("\n".join(lines), encoding="utf-8")

            parsed = parse_discharge_file(csv_p)
            self.assertEqual(len(parsed), 1)
            st = parsed[0]
            self.assertEqual(st["station_code"], "35127020")
            self.assertEqual(st["temporality_code"], "monthly_max")
            self.assertTrue(st["needs_peak_factor"])

            # Construir resultados de Paso 6 sintéticos coherentes
            idf = idf_from_quantiles_campos_bell({
                "2": 90.0, "5": 110.0, "10": 122.0, "15": 128.0, "20": 133.0,
                "25": 136.0, "50": 146.0, "100": 156.0, "200": 166.0, "500": 179.0,
            })
            uh = UnitHydrographEngine.compute_suite(
                area_km2=350.0,
                tc_min=480.0,
                cn_amc2=62.0,
                idf_curve=idf,
                morpho_payload={
                    "main_channel": {"length_km": 38.0, "lca_km": 19.0, "slope_10_85_pct": 0.45},
                    "basic": {"area_km2": 350.0, "mean_slope_pct": 2.5},
                },
                prf=284,
                clark_r_min=480.0 * 0.58 / (1.0 - 0.58),
            )
            rat_res = {
                "enabled": True,
                "area_km2": 350.0,
                "area_ha": 35000.0,
                "tc_min": 480.0,
                "tc_note": "Kirpich/Giandotti mediana (480.0 min)",
                "mean_slope_pct": 2.5,
                "p10_24h_mm": 122.0,
                "c_source_label": "CLC + SCS-CN",
                "primary_method_key": "campos_bell",
                "primary_method_label": "Método 1 (AFH + Campos/Bell)",
                "primary_eval_mode": "Campos/Bell",
                "domain_check": {"status": "FUERA_DOMINIO", "label": "Fuera de dominio (> 2.5 km²)"},
                "runoff_c_summary": {"weighted_c_by_tr": {"2": 0.31, "10": 0.37, "100": 0.47}},
                "primary_rows": [
                    {"tr": r["tr"], "c": 0.38, "i_mm_h": 6.0, "q_m3s": r["q_clark_m3s"], "q_ls": r["q_clark_m3s"] * 1000, "qs_m3s_km2": r["q_clark_m3s"] / 350.0, "volume_m3": r["volume_hm3"] * 1e6}
                    for r in uh["peak_rows"]
                ],
                "unit_hydrographs": uh,
            }

            cal = FlowCalibrationEngine.run_calibration(
                station_data=st,
                rational_result=rat_res,
                target_node="Out",
                peak_factor_mode="none",
                min_months_per_year=8,
                idf_curve=idf,
                bootstrap_n=40,
            )
            self.assertTrue(cal["enabled"])
            self.assertEqual(cal["frequency_analysis"]["n_years"], 30)
            self.assertEqual(len(cal["dropped_incomplete"]), 1)
            self.assertGreaterEqual(len(cal["model_comparisons"]), 3)
            self.assertTrue(cal["optimization"]["available"])
            self.assertGreater(fuller_peak_factor(350.0), 1.2)

            # Verificar render HTML ES y EN con sección de calibración incluida
            rat_res["flow_calibration"] = cal
            for lang in ("es", "en"):
                set_language(lang)
                html_out = RationalReportBuilder.render_html(rat_res, basin_name="Cuenca Test")
                self.assertIn('id="calibracion"', html_out)
                self.assertIn("35127020", html_out)
                self.assertIn("PBIAS", html_out)
            set_language("es")

    def test_99_qgis4_qt6_calibration_tab_and_basin_bar_cta(self):
        os.environ.setdefault("PROJ_DATA", r"C:\OSGeo4W\share\proj")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from qgis.core import QgsApplication
        from hydro_torrens.gui.basin_bar import BasinBar
        from hydro_torrens.gui.calibration_tab import CalibrationTab

        QgsApplication.setPrefixPath(r"C:\OSGeo4W\apps\qgis", True)
        qgs = QgsApplication([], True)
        qgs.initQgis()
        try:
            tab = CalibrationTab()
            tab.set_step6_context({"enabled": True, "semi_distributed": {"enabled": True, "topology": {"junctions": [{"id": "J1", "is_outlet": False}, {"id": "Out", "is_outlet": True}]}}})
            self.assertEqual(tab.cbo_target_node.count(), 2)
            bar = BasinBar()
            self.assertEqual(len(bar._step_buttons), 7)
            bar.set_progress({"steps": {1: True, 2: True, 3: True, 4: True, 5: True, 6: True, 7: True}, "completed_steps": [1, 2, 3, 4, 5, 6], "next_step": 6})
            self.assertTrue(bar.btn_export_reports.isEnabled())
            self.assertIn("4", bar.btn_export_reports.text())
            self.assertIn("✓", bar._step_buttons[6].text())

            # Verificar sincronización Paso 3/4 -> Paso 6 al restaurar y al re-ejecutar pasos previos
            from hydro_torrens.gui.rational_tab import RationalTab
            rtab = RationalTab()
            rtab.display_results({
                "tc_min": 3867.83,
                "mean_slope_pct": 5.38,
                "primary_rows": [],
                "unit_hydrographs": {
                    "enabled": True,
                    "cn_amc2": 59.95,
                    "amc": "AMC-II",
                    "ia_ratio": 0.20,
                    "unit_hydrographs": {
                        "scs_uh": {"prf": 284},
                        "snyder_uh": {"ct": 1.95, "cp": 0.56},
                    },
                },
            })
            self.assertAlmostEqual(rtab.spn_tc_min.value(), 3867.83, places=2)
            self.assertAlmostEqual(rtab.spn_slope_pct.value(), 5.38, places=2)
            self.assertAlmostEqual(rtab.spn_uh_cn.value(), 59.95, places=2)

            # Simular re-ejecución del Paso 4 con nuevo Tc y pendiente
            rtab.mark_upstream_dirty(morpho=True)
            rtab.set_context_summary(
                ready=True,
                basin_name="Yucao",
                area_km2=2306.5,
                morpho_payload={
                    "relief": {"mean_slope_percent": 3.25},
                    "time_of_concentration": {"summary": {"median_minutes": 2140.5, "min_minutes": 1800.0, "max_minutes": 2500.0}},
                },
                cn_summary={"enabled": True, "cn_amc2": 59.95, "hsg": "B"},
                has_idf=True,
            )
            self.assertAlmostEqual(rtab.spn_tc_min.value(), 2140.5, places=2)
            self.assertAlmostEqual(rtab.spn_slope_pct.value(), 3.25, places=2)

            # Simular ajuste manual en Paso 6 sin cambios aguas arriba: debe preservarse
            rtab.spn_tc_min.setValue(2250.0)
            rtab.set_context_summary(
                ready=True,
                basin_name="Yucao",
                area_km2=2306.5,
                morpho_payload={
                    "relief": {"mean_slope_percent": 3.25},
                    "time_of_concentration": {"summary": {"median_minutes": 2140.5, "min_minutes": 1800.0, "max_minutes": 2500.0}},
                },
                cn_summary={"enabled": True, "cn_amc2": 59.95, "hsg": "B"},
                has_idf=True,
            )
            self.assertAlmostEqual(rtab.spn_tc_min.value(), 2250.0, places=2)

            # Simular re-ejecución del Paso 3 con nuevo CN: actualiza CN sin pisar Tc
            rtab.mark_upstream_dirty(land_cover=True)
            rtab.set_context_summary(
                ready=True,
                basin_name="Yucao",
                area_km2=2306.5,
                morpho_payload={
                    "relief": {"mean_slope_percent": 3.25},
                    "time_of_concentration": {"summary": {"median_minutes": 2140.5, "min_minutes": 1800.0, "max_minutes": 2500.0}},
                },
                cn_summary={"enabled": True, "cn_amc2": 68.40, "hsg": "C"},
                has_idf=True,
            )
            self.assertAlmostEqual(rtab.spn_uh_cn.value(), 68.40, places=2)
            self.assertAlmostEqual(rtab.spn_tc_min.value(), 2250.0, places=2)

            rtab.close()
            tab.close()
            bar.close()
            del rtab, tab, bar
        finally:
            qgs.exitQgis()


if __name__ == "__main__":
    unittest.main(verbosity=2)
