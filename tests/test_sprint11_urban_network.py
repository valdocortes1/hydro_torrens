# -*- coding: utf-8 -*-
"""
Pruebas TDD del Sprint 11 — Hidráulica Urbana (Niveles 1 y 2) en HydroTorrens:
  - Geometría hidráulica (circular y/D, box-culvert, canal trapezoidal),
    Manning acoplado a pérdidas menores HEC-22 y alertas RAS Art. 142.
  - Nivel 1 (estimación rápida sin catastro) y Nivel 2 (plantilla .xlsx/.csv,
    grafo ramificado, detección de ruta hidráulica crítica != ramal más largo
    en metros, detección de ciclos).
  - Informe HTML morfométrico urbano con 0 FAIL en auditar_frontend_static.py.
  - Interfaz Qt6 en Paso 4 (QStackedWidget) y propagación de Tc urbano al Paso 6.

Ejecutar con:
  C:\\OSGeo4W\\bin\\python-qgis.bat -m unittest tests/test_sprint11_urban_network.py -v
"""

from __future__ import annotations

import importlib.util
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR.parent))

from hydro_torrens.core.hybrid_land_cover import compute_weighted_cn
from hydro_torrens.core.morphometrics_report import MorphometricsReportBuilder
from hydro_torrens.core.rational_method import RationalMethodEngine
from hydro_torrens.core.rational_report import RationalReportBuilder
from hydro_torrens.core.unit_hydrographs import (
    UnitHydrographEngine,
    compute_mixed_composite_hydrographs,
)
from hydro_torrens.core.urban_network import (
    compute_section_hydraulics,
    compute_urban_level1,
    compute_urban_level2,
    extract_urban_line_geometry,
    generate_urban_template_xlsx,
    load_urban_network_table,
    manhole_k_from_angle,
    solve_reach_hydraulics,
    split_main_channel_at_point,
)

FRONTEND_AUDITOR = Path(
    r"C:\Users\valdo\.gemini\config\skills\diseno-frontend-ingenieria\scripts\auditar_frontend_static.py"
)


class TestSprint11UrbanNetwork(unittest.TestCase):
    """Suite TDD para Hidrología e Hidráulica Urbana (Nivel 1 y Nivel 2)."""

    def test_01_section_hydraulics_manning_hec22_and_ras_alerts(self):
        # Circular D = 1.0 m a llenado y/D = 0.50 -> A = pi/8, P = pi/2, Rh = 0.25 m exactos
        g_half = compute_section_hydraulics("circular", diameter_m=1.0, fill_ratio=0.50)
        self.assertAlmostEqual(g_half["area_m2"], math.pi / 8.0, places=5)
        self.assertAlmostEqual(g_half["hydraulic_radius_m"], 0.25, places=5)

        # Box-culvert 2.0 x 1.0 m a y/H = 0.80 -> A = 1.60 m², P = 3.60 m
        g_box = compute_section_hydraulics("rectangular", width_m=2.0, height_m=1.0, fill_ratio=0.80)
        self.assertAlmostEqual(g_box["area_m2"], 1.60, places=5)
        self.assertAlmostEqual(g_box["wetted_perimeter_m"], 3.60, places=5)

        # Canal trapezoidal B=1.0, H=1.0, z=1.0, y/H=0.80 -> y=0.8, A=(1+0.8)*0.8=1.44
        g_trap = compute_section_hydraulics(
            "trapezoidal", width_m=1.0, height_m=1.0, side_slope_z=1.0, fill_ratio=0.80
        )
        self.assertAlmostEqual(g_trap["area_m2"], 1.44, places=5)

        # Pérdida menor HEC-22: 0° -> 0.15, 90° -> 1.00
        self.assertAlmostEqual(manhole_k_from_angle(0.0), 0.15, places=3)
        self.assertAlmostEqual(manhole_k_from_angle(90.0), 1.00, places=3)

        # Con pozo K=1.0 en tramo plano, Sf < S0 y V < V_nominal
        r_clean = solve_reach_hydraulics(
            reach_id="T1", from_node="A", to_node="B", length_m=100.0,
            slope_mm=0.005, diameter_m=0.60, manning_n=0.013, k_manhole=0.0,
        )
        r_mh = solve_reach_hydraulics(
            reach_id="T1", from_node="A", to_node="B", length_m=100.0,
            slope_mm=0.005, diameter_m=0.60, manning_n=0.013, k_manhole=1.0,
        )
        self.assertLess(r_mh["slope_eff_mm"], r_clean["slope_eff_mm"])
        self.assertLess(r_mh["velocity_ms"], r_clean["velocity_ms"])
        self.assertGreater(r_mh["travel_time_min"], r_clean["travel_time_min"])

        # Alerta RAS Art. 142 por baja velocidad (< 0.75 m/s) y alta velocidad (> 5.0 m/s en concreto)
        r_slow = solve_reach_hydraulics(
            reach_id="T_SLOW", from_node="A", to_node="B", length_m=100.0,
            slope_mm=0.0004, diameter_m=0.30, manning_n=0.015, k_manhole=0.0, material="concreto",
        )
        self.assertTrue(any("sedimentación" in w for w in r_slow["warnings"]))

        r_fast = solve_reach_hydraulics(
            reach_id="T_FAST", from_node="A", to_node="B", length_m=100.0,
            slope_mm=0.12, diameter_m=0.80, manning_n=0.013, k_manhole=0.0, material="concreto",
        )
        self.assertTrue(any("abrasión" in w for w in r_fast["warnings"]))

    def test_02_level1_quick_estimate_and_zero_te_warning(self):
        res = compute_urban_level1(
            length_m=600.0,
            z_start_m=2130.0,
            z_end_m=2118.0,
            section_type="circular",
            diameter_m=0.60,
            manning_n=0.013,
            fill_ratio=0.80,
            t_entry_min=10.0,
            n_manholes=6,
            k_manhole_avg=0.50,
        )
        self.assertTrue(res["enabled"])
        self.assertEqual(res["mode"], "urban_level1")
        self.assertAlmostEqual(res["tc_urban_min"], res["t_entry_min"] + res["t_travel_min"], places=1)
        self.assertGreater(res["total_headloss_m"], 0.0)
        self.assertLess(res["slope_eff_pct"], res["slope_geom_pct"])

        res_zero = compute_urban_level1(
            length_m=400.0, slope_pct=2.0, diameter_m=0.50, t_entry_min=0.0
        )
        self.assertTrue(any("t_e = 0 min" in w for w in res_zero["warnings"]))

        # Regresión: secciones rectangular y trapezoidal con diameter_m=None
        res_box = compute_urban_level1(
            length_m=350.0, slope_pct=1.5, section_type="rectangular",
            diameter_m=None, width_m=1.20, height_m=0.80, manning_n=0.015,
            t_entry_min=8.0, n_manholes=2,
        )
        self.assertTrue(res_box["enabled"])
        self.assertGreater(res_box["tc_urban_min"], 8.0)

        res_trap = compute_urban_level1(
            length_m=500.0, slope_pct=2.5, section_type="trapezoidal",
            diameter_m=None, width_m=1.00, height_m=0.70, manning_n=0.020,
            t_entry_min=10.0, n_manholes=0,
        )
        self.assertTrue(res_trap["enabled"])
        self.assertGreater(res_trap["tc_urban_min"], 10.0)

    def test_03_level2_template_xlsx_csv_critical_path_and_cycle_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            xlsx_path = tmp_path / "red_pluvial.xlsx"
            csv_path = tmp_path / "red_pluvial.csv"
            generate_urban_template_xlsx(xlsx_path)
            generate_urban_template_xlsx(csv_path)
            self.assertTrue(xlsx_path.is_file())
            self.assertTrue(csv_path.is_file())

            reaches_xlsx = load_urban_network_table(xlsx_path)
            reaches_csv = load_urban_network_table(csv_path)
            self.assertEqual(len(reaches_xlsx), 5)
            self.assertEqual(len(reaches_csv), 5)

            res = compute_urban_level2(reaches_xlsx, default_t_entry_min=10.0, source_file=str(xlsx_path))
            self.assertEqual(res["mode"], "urban_level2")
            self.assertEqual(res["headwater_paths_count"], 2)
            # La plantilla está diseñada para que Ramal B (P2->P4->P5->DESC, 580 m, suave, te=10)
            # tenga MAYOR Tc que Ramal A (P1->P3->P5->DESC, 680 m, empinado, te=6)
            self.assertEqual(res["critical_path_nodes"], ["P2", "P4", "P5", "DESC"])
            self.assertTrue(res["differs_from_longest_path"])
            self.assertEqual(res["longest_path_info"]["nodes"], ["P1", "P3", "P5", "DESC"])
            self.assertGreater(res["tc_urban_min"], res["longest_path_info"]["tc_total_min"])
            self.assertEqual(len(res["critical_reaches"]), 3)
            self.assertAlmostEqual(res["critical_reaches"][-1]["cum_time_min"], res["tc_urban_min"], places=1)

            # Detección de ciclo en red corrupta
            cyclic = [
                {"reach_id": "C1", "from_node": "N1", "to_node": "N2", "length_m": 100.0, "slope_mm": 0.01, "diameter_m": 0.5},
                {"reach_id": "C2", "from_node": "N2", "to_node": "N3", "length_m": 100.0, "slope_mm": 0.01, "diameter_m": 0.5},
                {"reach_id": "C3", "from_node": "N3", "to_node": "N2", "length_m": 100.0, "slope_mm": 0.01, "diameter_m": 0.5},
            ]
            with self.assertRaises(ValueError):
                compute_urban_level2(cyclic)

    def test_04_html_report_urban_passes_frontend_auditor(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            xlsx_path = tmp_path / "red_pluvial.xlsx"
            generate_urban_template_xlsx(xlsx_path)
            urb = compute_urban_level2(load_urban_network_table(xlsx_path), default_t_entry_min=10.0)

            mock_results = {
                "basin_name": "Quebrada Urbana Prueba",
                "basic": {
                    "area_km2": 0.85,
                    "perimeter_km": 4.2,
                    "basin_order": 2,
                    "basin_length_km": 1.15,
                    "elevation_min_m": 2112.0,
                    "elevation_mean_m": 2128.0,
                    "elevation_max_m": 2150.0,
                },
                "relief": {
                    "relief_m": 38.0,
                    "mean_slope_percent": 9.5,
                    "hypsometric_integral": 0.48,
                    "hypsometric_curve": [{"relative_area": 0.0, "relative_elevation": 1.0}, {"relative_area": 1.0, "relative_elevation": 0.0}],
                    "slope_classes_igac": [{"label": "7–12% (Moderadamente inclinado)", "percent": 100.0}],
                },
                "shape": {"compactness_kc": 1.28, "form_factor_ff": 0.64, "elongation_re": 0.90},
                "network": {"drainage_density_km_km2": 2.4, "stream_frequency_fs": 3.5},
                "main_channel": {
                    "length_km": 0.68,
                    "length_m": 680.0,
                    "elevation_headwater_m": 2140.0,
                    "elevation_outlet_m": 2112.0,
                    "slope_simple_mm": 0.041,
                    "slope_simple_pct": 4.1,
                    "slope_ts_mm": 0.032,
                    "slope_ts_pct": 3.2,
                    "slope_lr_mm": 0.038,
                    "slope_lr_pct": 3.8,
                    "slope_lr_r2": 0.96,
                    "longitudinal_profile": [(0.0, 2140.0), (680.0, 2112.0)],
                },
                "urban_hydraulics": urb,
                "time_of_concentration": {
                    "methods": [
                        {"method": "Hidráulica Urbana — Nivel 2 (Red Pluvial Crítica)", "minutes": urb["tc_urban_min"], "in_domain": True, "domain_note": "Adoptado"},
                        {"method": "Kirpich (1940)", "minutes": 8.4, "in_domain": True, "domain_note": ""},
                    ],
                    "summary": {
                        "median_minutes": 8.4,
                        "mean_minutes": 8.4,
                        "urban_tc_minutes": urb["tc_urban_min"],
                        "adopted_tc_minutes": urb["tc_urban_min"],
                        "adopted_source": "urban_level2",
                        "min_minutes": 8.4,
                        "max_minutes": 8.4,
                        "in_domain_count": 1,
                        "total_count": 2,
                        "storage_coefficient_clark_min": 1.5 * urb["tc_urban_min"],
                    },
                },
                "width_function": [{"distance_km": 0.0, "width_km": 0.2}, {"distance_km": 0.68, "width_km": 0.0}],
                "threshold_area": {"available": False},
            }

            html_text = MorphometricsReportBuilder.render_html(mock_results)
            self.assertIn("Hidráulica de drenaje urbano", html_text)
            self.assertIn("P2 &rarr; P4 &rarr; P5 &rarr; DESC", html_text)
            self.assertIn("EPA SWMM", html_text)

            if FRONTEND_AUDITOR.is_file():
                audit_html = tmp_path / "reporte_urbano_audit.html"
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
                self.assertEqual(audit_res.get("status"), "PASS", msg=f"Audit FAIL: {audit_res}")

    def test_05_swmm_inp_import_si_and_us_units(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            inp_si = tmp_path / "red_si.inp"
            inp_si.write_text(
                "[OPTIONS]\n"
                "FLOW_UNITS           LPS\n"
                "\n"
                "[JUNCTIONS]\n"
                ";;Name           Elevation  MaxDepth   InitDepth  SurDepth   Aponded\n"
                "J1               2140.00    2.5        0          0          0\n"
                "J2               2136.00    2.5        0          0          0\n"
                "J3               2130.00    3.0        0          0          0\n"
                "\n"
                "[OUTFALLS]\n"
                "OUT1             2124.00    FREE\n"
                "\n"
                "[CONDUITS]\n"
                ";;Name           From Node        To Node          Length     Roughness  InOffset   OutOffset\n"
                "C1               J1               J2               200.0      0.013      0          0\n"
                "C2               J2               J3               300.0      0.013      0          0\n"
                "C3               J3               OUT1             250.0      0.015      0          0\n"
                "\n"
                "[XSECTIONS]\n"
                ";;Link           Shape        Geom1            Geom2      Geom3      Geom4\n"
                "C1               CIRCULAR     0.50             0          0          0\n"
                "C2               RECT_CLOSED  0.80             1.20       0          0\n"
                "C3               TRAPEZOIDAL  1.00             1.50       1.0        1.0\n"
                "\n"
                "[LOSSES]\n"
                "C1               0.25             0.35       0.0\n"
                "C2               0.20             0.30       0.0\n",
                encoding="utf-8",
            )
            reaches_si = load_urban_network_table(inp_si)
            self.assertEqual(len(reaches_si), 3)
            self.assertEqual(reaches_si[0]["section_type"], "circular")
            self.assertEqual(reaches_si[1]["section_type"], "rectangular")
            self.assertEqual(reaches_si[2]["section_type"], "trapezoidal")
            self.assertAlmostEqual(reaches_si[0]["k_manhole"], 0.60, places=3)
            res_si = compute_urban_level2(reaches_si, default_t_entry_min=10.0, source_file=str(inp_si))
            self.assertEqual(res_si["critical_path_nodes"], ["J1", "J2", "J3", "OUT1"])
            self.assertAlmostEqual(res_si["critical_length_m"], 750.0, places=1)
            self.assertGreater(res_si["tc_urban_min"], 10.0)

            # Verificar conversión automática US (CFS -> ft a m)
            inp_us = tmp_path / "red_us.inp"
            inp_us.write_text(
                "[OPTIONS]\nFLOW_UNITS CFS\n\n"
                "[JUNCTIONS]\nJ1 100.0 5.0 0 0 0\n\n"
                "[OUTFALLS]\nOUT1 90.0 FREE\n\n"
                "[CONDUITS]\nC1 J1 OUT1 1000.0 0.013 0 0\n\n"
                "[XSECTIONS]\nC1 CIRCULAR 2.0 0 0 0\n",
                encoding="utf-8",
            )
            reaches_us = load_urban_network_table(inp_us)
            self.assertEqual(len(reaches_us), 1)
            self.assertAlmostEqual(reaches_us[0]["length_m"], 1000.0 * 0.3048, places=2)
            self.assertAlmostEqual(reaches_us[0]["diameter_m"], 2.0 * 0.3048, places=3)
            self.assertAlmostEqual(reaches_us[0]["z_start_m"], 100.0 * 0.3048, places=2)

    def test_06_qgis_line_invert_depth_over_dem(self):
        import numpy as np
        from osgeo import gdal

        with tempfile.TemporaryDirectory() as tmp:
            dem_path = os.path.join(tmp, "dem_synth.tif")
            nx, ny = 100, 40
            # Z_DEM(x) = 2150.0 - 0.02 * x  (x en [0, 1000] m, píxel = 10 m)
            xs = (np.arange(nx, dtype=np.float32) + 0.5) * 10.0
            arr = np.tile((2150.0 - 0.02 * xs)[None, :], (ny, 1)).astype(np.float32)
            drv = gdal.GetDriverByName("GTiff")
            ds = drv.Create(dem_path, nx, ny, 1, gdal.GDT_Float32)
            ds.SetGeoTransform((0.0, 10.0, 0.0, 400.0, 0.0, -10.0))
            ds.GetRasterBand(1).WriteArray(arr)
            ds.FlushCache()
            ds = None

            # Línea de 500 m en 2 segmentos (100,200)->(350,200) y (350,200)->(600,200), prof batea 1.80 m
            polylines = [
                [(100.0, 200.0), (350.0, 200.0)],
                [(350.0, 200.0), (600.0, 200.0)],
            ]
            geom = extract_urban_line_geometry(
                polylines, dem_path, invert_depth_m=1.80, target_xy=(600.0, 200.0)
            )
            self.assertAlmostEqual(geom["length_m"], 500.0, places=1)
            self.assertAlmostEqual(geom["invert_depth_m"], 1.80, places=2)
            self.assertAlmostEqual(
                geom["z_invert_start_m"], geom["z_surface_start_m"] - 1.80, places=2
            )
            self.assertAlmostEqual(
                geom["z_invert_end_m"], geom["z_surface_end_m"] - 1.80, places=2
            )
            self.assertAlmostEqual(geom["slope_pct"], 2.0, delta=0.15)

    def test_07_split_main_channel_kirpich_temez_and_parallel_guard(self):
        # Caso 1: cauce corto (1000 m), descarga en x=200 m -> tramo abajo = 800 m <= 1500 m (Kirpich)
        pts_short = [(float(x), 0.0) for x in range(0, 1001, 100)]
        prof_short = [(float(x), 2100.0 - 0.02 * float(x)) for x in range(0, 1001, 100)]
        sp_short = split_main_channel_at_point(
            pts_short, prof_short, (200.0, 5.0),
            combined_mode="urban_to_channel", channel_method="auto", urban_length_m=600.0,
        )
        self.assertAlmostEqual(sp_short["length_upstream_m"], 200.0, places=1)
        self.assertAlmostEqual(sp_short["length_downstream_m"], 800.0, places=1)
        self.assertEqual(sp_short["channel_method_used"], "kirpich")
        self.assertEqual(sp_short["topology"], "series_urban")
        self.assertGreater(sp_short["channel_travel_time_min"], 0.0)

        # Caso 2: cauce largo (6000 m), descarga en x=3500 m -> L_up = 3500 m > 1500 m y L_down = 2500 m > 1500 m (Témez + parallel_mixed!)
        pts_long = [(float(x), 0.0) for x in range(0, 6001, 200)]
        prof_long = [(float(x), 2300.0 - 0.015 * float(x)) for x in range(0, 6001, 200)]
        sp_long = split_main_channel_at_point(
            pts_long, prof_long, (3500.0, 10.0),
            combined_mode="urban_to_channel", channel_method="auto", urban_length_m=900.0,
        )
        self.assertEqual(sp_long["channel_method_used"], "temez")
        self.assertEqual(sp_long["topology"], "parallel_mixed")
        self.assertTrue(len(sp_long["warnings"]) >= 1)

        # Caso 3: Manning canal abierto
        sp_man = split_main_channel_at_point(
            pts_long, prof_long, (3500.0, 0.0),
            combined_mode="urban_to_channel", channel_method="manning",
            channel_n=0.035, channel_width_m=4.0, channel_depth_m=1.0, urban_length_m=900.0,
        )
        self.assertEqual(sp_man["channel_method_used"], "manning_open")
        self.assertIn("Manning", sp_man["channel_method_label"])
        self.assertGreater(sp_man["channel_travel_time_min"], 0.0)

    def test_08_mixed_cn_split_composite_hydrograph_and_step6_report(self):
        # 1) División automática urbano vs natural en Paso 3 (compute_weighted_cn)
        stats = [
            {"code": "111", "name": "Tejido urbano continuo", "area_km2": 3.0, "percent": 30.0},
            {"code": "311", "name": "Bosque denso", "area_km2": 7.0, "percent": 70.0},
        ]
        cn_sum = compute_weighted_cn(stats, hsg="B")
        split = cn_sum.get("urban_natural_split") or {}
        self.assertTrue(split.get("is_mixed"))
        self.assertAlmostEqual(split["pct_urban"], 30.0, places=1)
        self.assertAlmostEqual(split["pct_natural"], 70.0, places=1)
        self.assertGreater(split["cn_urban_amc2"], split["cn_natural_amc2"])

        # 2) Hidrograma Compuesto Mixto con balance de masa exacto (< 0.5 %) y detección bimodal
        idf_curve = {
            "method_label": "Campos-Bell Test",
            "power_law": {"K": 950.0, "m": 0.18, "n": 0.72, "r2": 0.99},
            "intensities_mm_h": {},
            "durations_min": [10, 15, 30, 60, 120, 180, 360, 720, 1440],
        }
        mix = compute_mixed_composite_hydrographs(
            area_total_km2=10.0,
            urban_pct=30.0,
            cn_natural_amc2=62.0,
            cn_urban_amc2=92.0,
            tc_natural_min=110.0,
            tc_urban_min=15.0,
            lag_channel_min=8.0,
            idf_curve=idf_curve,
            return_periods=(10, 50, 100),
            storm_duration_min=360.0,
        )
        self.assertTrue(mix["enabled"])
        self.assertEqual(len(mix["peak_rows"]), 3)
        for row in mix["peak_rows"]:
            self.assertLess(row["mass_balance_error_pct"], 0.5)
            self.assertGreater(row["q_composite_m3s"], 0.0)
        # Verificar que cuenca natural (mixed_config=None) no inyecta mixed_composite
        uh_nat = UnitHydrographEngine.compute_suite(
            area_km2=10.0, tc_min=110.0, cn_amc2=71.0, idf_curve=idf_curve,
            return_periods=(10, 50, 100), mixed_config=None,
        )
        self.assertNotIn("mixed_composite", uh_nat)

        # Verificar suite mixta + reporte HTML Paso 6 con 0 FAIL en auditor frontend
        uh_mix = UnitHydrographEngine.compute_suite(
            area_km2=10.0, tc_min=110.0, cn_amc2=71.0, idf_curve=idf_curve,
            return_periods=(10, 50, 100),
            mixed_config={
                "enabled": True,
                "urban_pct": 30.0,
                "cn_natural_amc2": 62.0,
                "cn_urban_amc2": 92.0,
                "tc_urban_min": 15.0,
                "tc_natural_min": 110.0,
                "lag_channel_min": 8.0,
            },
        )
        self.assertIn("mixed_composite", uh_mix)
        freq_mock = {
            "idf_campos_bell": idf_curve,
            "basin_quantiles_24h_mm": {"10": 95.0, "50": 130.0, "100": 148.0},
        }
        rat_res = RationalMethodEngine.compute(
            area_km2=10.0,
            tc_min=110.0,
            tc_note="Cuenca mixta prueba",
            c_by_tr={str(t): 0.55 for t in (2, 5, 10, 15, 20, 25, 50, 100, 200, 500)},
            c_source_label="Suárez (2001)",
            freq_payload=freq_mock,
            mean_slope_pct=12.0,
        )
        rat_res["unit_hydrographs"] = uh_mix
        html_step6 = RationalReportBuilder.render_html(rat_res, basin_name="Cuenca Mixta Prueba")
        self.assertIn("Hidrograma compuesto de cuenca mixta", html_step6)
        self.assertIn("Figura 8.", html_step6)

        if FRONTEND_AUDITOR.is_file():
            with tempfile.TemporaryDirectory() as tmp:
                audit_html = Path(tmp) / "reporte_mixto_paso6.html"
                audit_html.write_text(
                    re.sub(
                        r"data:image/png;base64,[A-Za-z0-9+/=]+",
                        "data:image/png;base64,iVBORw0KGgo=",
                        html_step6,
                    ),
                    encoding="utf-8",
                )
                spec = importlib.util.spec_from_file_location(
                    "auditar_frontend_static", str(FRONTEND_AUDITOR)
                )
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                audit_res = mod.audit_file(str(audit_html))
                self.assertEqual(audit_res.get("status"), "PASS", msg=f"Audit Step 6 FAIL: {audit_res}")

    def test_09_qgis4_qt6_tab4_urban_ui_and_rational_propagation(self):
        os.environ.setdefault("PROJ_DATA", r"C:\OSGeo4W\share\proj")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from qgis.core import QgsApplication
        from hydro_torrens.gui.main_dialog import HydroTorrensDialog

        QgsApplication.setPrefixPath(r"C:\OSGeo4W\apps\qgis", True)
        qgs = QgsApplication([], True)
        qgs.initQgis()
        try:
            dlg = HydroTorrensDialog()
            # Por defecto: modo natural y panel urbano oculto (cero regresión)
            self.assertIsNone(dlg.get_morphometrics_inputs()["urban_config"])
            self.assertFalse(dlg.group_urban_cfg.isVisible())

            # Cambiar a Nivel 1 + capa de línea QGIS + profundidad media de batea 2.10 m + descarga combinada
            dlg.cbo_basin_regime.setCurrentIndex(1)
            self.assertEqual(dlg.stack_urban.currentIndex(), 0)
            idx_qline = dlg.cbo_urb_line_source.findData("qgis_line")
            dlg.cbo_urb_line_source.setCurrentIndex(idx_qline)
            dlg.spn_urb_invert_depth.setValue(2.10)
            dlg.set_discharge_point(834500.0, 1054200.0)
            cfg1 = dlg.get_morphometrics_inputs()["urban_config"]
            self.assertEqual(cfg1["mode"], "urban_level1")
            self.assertEqual(cfg1["line_source"], "qgis_line")
            self.assertAlmostEqual(cfg1["invert_depth_m"], 2.10, places=2)
            self.assertTrue(cfg1["combined_enabled"])
            self.assertAlmostEqual(cfg1["discharge_x"], 834500.0, places=1)

            # Cambiar a Nivel 2 (Excel / CSV / SWMM .inp)
            dlg.cbo_basin_regime.setCurrentIndex(2)
            self.assertEqual(dlg.stack_urban.currentIndex(), 1)
            cfg2 = dlg.get_morphometrics_inputs()["urban_config"]
            self.assertEqual(cfg2["mode"], "urban_level2")

            # Propagación mixta automática al Paso 6 (RationalTab)
            dlg.tab_rational.set_context_summary(
                ready=True,
                area_km2=10.0,
                cn_summary={
                    "enabled": True,
                    "cn_amc2": 71.0,
                    "hsg": "B",
                    "urban_natural_split": {
                        "pct_urban": 30.0,
                        "pct_natural": 70.0,
                        "cn_urban_amc2": 92.0,
                        "cn_natural_amc2": 62.0,
                        "is_mixed": True,
                    },
                },
                morpho_payload={
                    "relief": {"mean_slope_percent": 9.5},
                    "urban_hydraulics": {
                        "enabled": True,
                        "tc_urban_min": 15.0,
                        "tc_network_only_min": 15.0,
                        "lag_channel_min": 8.5,
                        "combined_channel": {"topology": "parallel_mixed"},
                    },
                    "time_of_concentration": {
                        "summary": {
                            "median_minutes": 95.0,
                            "urban_tc_minutes": 15.0,
                            "adopted_source": "mixed_parallel",
                            "min_minutes": 70.0,
                            "max_minutes": 120.0,
                        }
                    },
                },
            )
            self.assertTrue(dlg.tab_rational.chk_mixed_composite.isChecked())
            self.assertAlmostEqual(dlg.tab_rational.spn_tc_min.value(), 95.0, places=2)
            self.assertAlmostEqual(dlg.tab_rational.spn_mix_tc_urb.value(), 15.0, places=2)
            self.assertAlmostEqual(dlg.tab_rational.spn_mix_lag_ch.value(), 8.5, places=2)
            rat_in = dlg.tab_rational.get_inputs()
            self.assertIsNotNone(rat_in["mixed_config"])
            self.assertAlmostEqual(rat_in["mixed_config"]["urban_pct"], 30.0, places=1)

            # Verificar Paso 3 por defecto = Híbrido Alta Resolución (hybrid_10m)
            self.assertEqual(dlg.get_land_cover_inputs()["source_mode"], "hybrid_10m")

            # Verificar botón ES/EN en BasinBar, traducción reversible Qt6 y reporte HTML en inglés
            from hydro_torrens.core.i18n import get_language, set_language
            from hydro_torrens.gui.basin_bar import BasinBar

            bar = BasinBar(dlg)
            dlg.layout().insertWidget(0, bar)
            bar.language_changed.connect(dlg.apply_language)
            try:
                set_language("es", persist=False)
                dlg.apply_language("es")
                self.assertEqual(dlg.tabs.tabText(0), "1. Red Hídrica")
                self.assertEqual(dlg.tabs.tabText(2), "3. Cobertura de la Tierra")

                # Clic en el botón ES ⇄ EN -> cambia a inglés en vivo (botones, pestañas, guías y diálogos)
                bar.btn_language.click()
                self.assertEqual(get_language(), "en")
                self.assertEqual(dlg.tabs.tabText(0), "1. Drainage Network")
                self.assertEqual(dlg.tabs.tabText(2), "3. Land Cover")
                self.assertEqual(dlg.tabs.tabText(3), "4. Morphometric Parameters")
                self.assertEqual(dlg.tabs.tabText(5), "6. Design Discharges")
                self.assertEqual(dlg.btn_run_network.text(), "Run Drainage Network && Slopes")
                self.assertEqual(dlg.btn_run_watershed.text(), "Delineate Watershed && Clip Slopes")
                self.assertEqual(dlg.btn_run_land_cover.text(), "Fetch Land Cover")
                self.assertEqual(dlg.btn_run_morphometrics.text(), "Compute Morphometric Parameters")
                self.assertEqual(dlg.btn_close.text(), "Close")
                self.assertIn("Depression Filling", dlg.txt_help_network.toPlainText())
                self.assertIn("Watershed Delineation", dlg.txt_help_watershed.toPlainText())
                # Banners dinámicos respetan inglés al actualizarse
                dlg.set_watershed_ready(True)
                self.assertIn("Drainage network ready", dlg.lbl_watershed_prereq.text())
                # Selector visual de estilos de mapa abre en inglés
                from hydro_torrens.gui.map_style_dialog import MapStyleDialog
                ms_dlg = MapStyleDialog(dlg)
                self.assertIn("Map Style", ms_dlg.windowTitle())
                ms_dlg.close()
                # itemData interno permanece intacto
                self.assertEqual(dlg.get_land_cover_inputs()["source_mode"], "hybrid_10m")

                # Reporte HTML generado en inglés (prosa completa + encabezados + lang=en)
                html_en = MorphometricsReportBuilder.render_html({
                    "basin_name": "Test Basin EN",
                    "basic": {"area_km2": 1.2, "perimeter_km": 4.5, "basin_order": 3},
                    "relief": {"mean_slope_percent": 12.0, "hypsometric_integral": 0.48},
                    "shape": {"compactness_kc": 1.25},
                    "network": {"drainage_density_km_km2": 2.1},
                    "main_channel": {"length_km": 1.4, "slope_ts_pct": 3.5},
                    "time_of_concentration": {"methods": [], "summary": {"median_minutes": 18.0}},
                    "width_function": [{"distance_km": 0.0, "width_km": 0.2}, {"distance_km": 1.4, "width_km": 0.0}],
                    "threshold_area": {"available": False},
                })
                self.assertIn('<html lang="en">', html_en)
                self.assertIn("Morphometric Analysis Report", html_en)
                self.assertIn("1. Executive Summary", html_en)
                self.assertIn("Shape indices quantify", html_en)
                self.assertIn("hypsometric curve relates", html_en)
                if FRONTEND_AUDITOR.is_file():
                    with tempfile.TemporaryDirectory() as tmp_en:
                        aud_en = Path(tmp_en) / "report_en.html"
                        aud_en.write_text(
                            re.sub(
                                r"data:image/png;base64,[A-Za-z0-9+/=]+",
                                "data:image/png;base64,iVBORw0KGgo=",
                                html_en,
                            ),
                            encoding="utf-8",
                        )
                        spec = importlib.util.spec_from_file_location(
                            "auditar_frontend_static", str(FRONTEND_AUDITOR)
                        )
                        mod = importlib.util.module_from_spec(spec)
                        spec.loader.exec_module(mod)
                        res_aud = mod.audit_file(str(aud_en))
                        self.assertEqual(res_aud.get("status"), "PASS", msg=f"EN HTML audit fail: {res_aud}")

                # Verificar botón ? Tutorial y URL sincronizada con idioma + pestaña activa
                from hydro_torrens.core.i18n import build_tutorial_url
                self.assertEqual(bar.btn_tutorial.text(), "? Tutorial")
                self.assertEqual(
                    build_tutorial_url(tab_index=3, lang="en"),
                    "https://valdocortes1.github.io/hydro_torrens/?lang=en#step-4",
                )
                self.assertEqual(
                    build_tutorial_url(tab_index=0, lang="es"),
                    "https://valdocortes1.github.io/hydro_torrens/?lang=es#step-1",
                )

                # Clic de vuelta -> restaura español exacto
                bar.btn_language.click()
                self.assertEqual(get_language(), "es")
                self.assertEqual(dlg.tabs.tabText(0), "1. Red Hídrica")
                self.assertEqual(dlg.tabs.tabText(2), "3. Cobertura de la Tierra")
            finally:
                set_language("es", persist=False)

            dlg.close()
            del dlg
        finally:
            qgs.exitQgis()


if __name__ == "__main__":
    unittest.main(verbosity=2)
