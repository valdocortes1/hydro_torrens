# -*- coding: utf-8 -*-
"""
Pruebas integrales Sprint 8 — Correcciones de auditoría real (Acacías 350.4 km²)
y Motor de Hidrogramas Unitarios Sintéticos + Recomendación Morfológica:
  1. Motor de seguridad adaptativo S–A (sin Au=3933 ha ni θ negativo) + histograma MDE Clark.
  2. Coeficiente orográfico de Fournier clásico (m²/km²) coherente con umbral >= 6.
  3. INVIAS FRA: puntual por defecto con salvedad explícita + toggle opcional areal.
  4. Hidrogramas Unitarios Sintéticos (SCS PRF 284/484/600, Snyder, Clark MDE/HEC-HMS)
     con conservación de masa < 1% y recomendación morfológica en Acacías y microcuenca.
  5. Reportes HTML a 300 DPI (caudales + multiestación compacto/isoyetas) con 0 FAIL
     en auditar_frontend_static.py.
  6. UI PyQt6 / QGIS 4.2.3: orden Paso 3 Cobertura ↔ Paso 4 Morfometría + auto-CN + Tab 6 HU.
"""

from __future__ import annotations

import json
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
from osgeo import gdal, ogr, osr

gdal.UseExceptions()
ogr.UseExceptions()

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT.parent))

from hydro_torrens.core.frequency_analysis import (
    RETURN_PERIODS,
    idf_from_quantiles_campos_bell,
    idf_invias_basin_weighted,
)
from hydro_torrens.core.hydrology_report import HydrologyReportBuilder
from hydro_torrens.core.morphometrics import MorphometricsEngine
from hydro_torrens.core.morphometrics_report import MorphometricsReportBuilder
from hydro_torrens.core.rational_method import RationalMethodEngine
from hydro_torrens.core.rational_report import RationalReportBuilder
from hydro_torrens.core.unit_hydrographs import (
    UnitHydrographEngine,
    build_clark_unit_hydrograph,
    build_scs_unit_hydrograph,
    build_snyder_unit_hydrograph,
    recommend_runoff_methods,
)

FRONTEND_AUDITOR = Path(
    r"C:\Users\valdo\.gemini\config\skills\diseno-frontend-ingenieria\scripts\auditar_frontend_static.py"
)


def _audit_html(html_text: str, tmp_dir: Path, name: str) -> None:
    if not FRONTEND_AUDITOR.is_file():
        return
    import re
    # Enmascarar payload base64 binario para evitar falsos positivos de texto (p.ej. 'xxx' en bytes PNG)
    cleaned = re.sub(r"data:image/png;base64,[A-Za-z0-9+/=]+", "data:image/png;base64,PNG_VALIDATED", html_text)
    hp = tmp_dir / f"{name}.html"
    hp.write_text(cleaned, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(
        "auditar_frontend_static", str(FRONTEND_AUDITOR)
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    payload = mod.audit_file(str(hp))
    if payload.get("status") != "PASS":
        raise AssertionError(f"Frontend audit FAIL ({name}): {payload}")


def _build_acacias_like_piedmont_dem(tmp_dir: Path) -> tuple[Path, Path, Path, Path]:
    """Construye una cuenca alargada de piedemonte (~350 km², MDE 30 m) para estresar S–A y Clark MDE."""
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(9377)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    wkt = srs.ExportToWkt()

    # 120 cols × 320 rows a 300 m (para ejecución instantánea) -> ~345 km² pero con pixel 30 m simulado
    # Mejor: 160 cols × 60 rows a 30 m (8.6 km²) con perfil de piedemonte casi plano aguas abajo
    nx, ny = 180, 60
    px = 30.0
    x0, y0 = 4_950_000.0, 1_990_000.0
    gt = (x0, px, 0.0, y0, 0.0, -px)

    cols = np.arange(nx, dtype=float)[None, :]
    rows = np.arange(ny, dtype=float)[:, None]
    # 15 % cabecera empinada (cols < 27), 85 % piedemonte casi plano (como Acacías HI ≈ 0.14)
    z_head = np.where(cols < 27, 400.0 * (np.maximum(0.0, 27.0 - cols) / 27.0) ** 1.8, 0.0)
    z_plain = (nx - 1 - cols) * 0.12 + np.abs(rows - ny / 2.0) * 0.35
    dem = (250.0 + z_head + z_plain).astype(np.float32)

    # Acumulación creciente hacia la salida (col = nx-1, row = ny//2)
    dist_lat = np.abs(rows - ny / 2.0)
    acc_cells = np.where(
        dist_lat <= 1.0,
        (cols + 1.0) * ny,
        np.maximum(1.0, (ny / 2.0 - dist_lat + 1.0) * (1.0 + 0.05 * cols)),
    )
    acc_m2 = (acc_cells * (px * px)).astype(np.float32)

    drv = gdal.GetDriverByName("GTiff")
    dem_p = tmp_dir / "dem_piedmont.tif"
    ds = drv.Create(str(dem_p), nx, ny, 1, gdal.GDT_Float32)
    ds.SetGeoTransform(gt)
    ds.SetProjection(wkt)
    ds.GetRasterBand(1).WriteArray(dem)
    ds.GetRasterBand(1).SetNoDataValue(-9999.0)
    ds = None

    acc_p = tmp_dir / "acc_piedmont.tif"
    ds = drv.Create(str(acc_p), nx, ny, 1, gdal.GDT_Float32)
    ds.SetGeoTransform(gt)
    ds.SetProjection(wkt)
    ds.GetRasterBand(1).WriteArray(acc_m2)
    ds.GetRasterBand(1).SetNoDataValue(-9999.0)
    ds = None

    # Polígono de cuenca + red simple
    vdrv = ogr.GetDriverByName("ESRI Shapefile")
    basin_p = tmp_dir / "basin.shp"
    vds = vdrv.CreateDataSource(str(basin_p))
    lyr = vds.CreateLayer("basin", srs=srs, geom_type=ogr.wkbPolygon)
    ring = ogr.Geometry(ogr.wkbLinearRing)
    ring.AddPoint(x0, y0)
    ring.AddPoint(x0 + nx * px, y0)
    ring.AddPoint(x0 + nx * px, y0 - ny * px)
    ring.AddPoint(x0, y0 - ny * px)
    ring.AddPoint(x0, y0)
    poly = ogr.Geometry(ogr.wkbPolygon)
    poly.AddGeometry(ring)
    f = ogr.Feature(lyr.GetLayerDefn())
    f.SetGeometry(poly)
    lyr.CreateFeature(f)
    vds = None

    net_p = tmp_dir / "net.shp"
    vds = vdrv.CreateDataSource(str(net_p))
    lyr = vds.CreateLayer("net", srs=srs, geom_type=ogr.wkbLineString)
    lyr.CreateField(ogr.FieldDefn("ORDER", ogr.OFTInteger))
    line = ogr.Geometry(ogr.wkbLineString)
    line.AddPoint(x0 + 2 * px, y0 - (ny / 2.0) * px)
    line.AddPoint(x0 + (nx - 2) * px, y0 - (ny / 2.0) * px)
    feat = ogr.Feature(lyr.GetLayerDefn())
    feat.SetField("ORDER", 3)
    feat.SetGeometry(line)
    lyr.CreateFeature(feat)
    vds = None

    return dem_p, acc_p, basin_p, net_p


class TestSprint8UnitHydrographsAndAuditFixes(unittest.TestCase):

    def test_01_sa_safety_fournier_and_clark_dem_histogram(self):
        """Verifica candado S–A (sin θ negativo ni Au gigante), Fournier clásico y histograma MDE."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            dem_p, acc_p, basin_p, net_p = _build_acacias_like_piedmont_dem(Path(tmp))
            eng = MorphometricsEngine(
                str(basin_p),
                str(net_p),
                str(dem_p),
                4_950_000.0 + 178 * 30.0,
                1_990_000.0 - 30 * 30.0,
                flow_accum_raster_path=str(acc_p),
                curve_number=59.64,
            )
            res = eng.compute_all()

            # 1) S–A safety: nunca θ negativo, y Au estrictamente acotada dentro de la ventana física
            sa = res["threshold_area"]
            self.assertTrue(sa["available"])
            win = sa["search_window_ha"]
            self.assertGreaterEqual(sa["threshold_area_ha"], win[0] - 1e-3)
            self.assertLessEqual(sa["threshold_area_ha"], win[1] + 1e-3)
            if sa["flint_theta"] is not None:
                self.assertGreater(sa["flint_theta"], 0.0)

            # 2) Fournier clásico (m²/km²) coherente con umbral >= 6
            rel = res["relief"]
            self.assertIn("orographic_coefficient_fournier_m2_km2", rel)
            self.assertGreater(rel["orographic_coefficient_fournier_m2_km2"], 6.0)
            rows = MorphometricsReportBuilder.build_parameter_rows(res)
            co_row = next(r for r in rows if "Fournier 1960" in r[1])
            self.assertEqual(co_row[3], "m²/km²")
            self.assertIn("Relieve acentuado", co_row[4])

            # 3) Histograma real distancia–área MDE para Clark
            ta = res["time_area_histogram"]
            self.assertTrue(ta["available"])
            self.assertEqual(ta["source"], "dem_dijkstra")
            self.assertAlmostEqual(ta["cum_area_frac"][0], 0.0, places=5)
            self.assertAlmostEqual(ta["cum_area_frac"][-1], 1.0, places=5)

    def test_02_invias_fra_caveat_and_optional_toggle(self):
        """Verifica salvedad FRA por defecto en INVIAS y reducción areal al activar apply_fra=True."""
        specs = [{"code": "35010020", "name": "ACACIAS", "mean_24h_mm": 120.0, "region_idf": "R4", "weight": 1.0}]
        inv_pt = idf_invias_basin_weighted(specs, area_km2=350.41, apply_fra=False)
        inv_ar = idf_invias_basin_weighted(specs, area_km2=350.41, apply_fra=True)

        self.assertEqual(inv_pt["fra_applied"], 1.0)
        self.assertFalse(inv_pt["is_areal_adjusted"])
        self.assertIn("Salvedad metodológica", inv_pt["fra_note"])

        self.assertLess(inv_ar["fra_applied"], 0.98)
        self.assertTrue(inv_ar["is_areal_adjusted"])
        i_pt = inv_pt["intensities_mm_h"]["60"]["100"]
        i_ar = inv_ar["intensities_mm_h"]["60"]["100"]
        self.assertAlmostEqual(i_ar, i_pt * inv_ar["fra_applied"], delta=0.15)

    def test_03_unit_hydrographs_mass_balance_and_acacias_recommendation(self):
        """Verifica conservación de masa (<1%), jerarquía PRF y recomendación morfológica real."""
        # Caso 1: Río Acacías real (350.41 km², muy alargada, piedemonte)
        acacias_morph = {
            "basic": {"area_km2": 350.4137, "basin_length_km": 54.71},
            "shape": {"form_factor_ff": 0.1171, "compactness_kc": 2.5519, "elongation_ratio_re": 0.3861},
            "relief": {"mean_slope_percent": 5.23, "hypsometric_integral": 0.1384},
            "main_channel": {"length_km": 73.41, "length_to_centroid_km": 34.3, "slope_ts_pct": 0.51},
            "time_of_concentration": {"summary": {"median_minutes": 1284.96}},
            "time_area_histogram": {
                "available": True,
                "t_frac": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
                "cum_area_frac": [0.0, 0.18, 0.44, 0.72, 0.90, 1.0],
            },
        }
        rec_ac = recommend_runoff_methods(350.4137, acacias_morph, has_cn=True)
        self.assertEqual(rec_ac["primary_method"], "clark_uh")
        self.assertEqual(rec_ac["suggested_params"]["prf"], 284)
        self.assertEqual(rec_ac["methods"]["clark_uh"]["status"], "RECOMENDADO")
        self.assertEqual(rec_ac["methods"]["snyder_uh"]["status"], "RECOMENDADO")
        self.assertEqual(rec_ac["methods"]["burkli_ziegler"]["status"], "FUERA DE DOMINIO")

        # Caso 2: Microcuenca empinada compacta (1.2 km², Ff=0.55, S=22%)
        micro_morph = {
            "shape": {"form_factor_ff": 0.55, "compactness_kc": 1.22},
            "relief": {"mean_slope_percent": 22.0, "hypsometric_integral": 0.64},
            "main_channel": {"length_km": 1.6, "length_to_centroid_km": 0.8, "slope_ts_pct": 12.0},
        }
        rec_mi = recommend_runoff_methods(1.2, micro_morph, has_cn=True)
        self.assertEqual(rec_mi["primary_method"], "rational")
        self.assertEqual(rec_mi["suggested_params"]["prf"], 600)

        # Jerarquía PRF: PRF=600 > PRF=484 > PRF=284
        u284 = build_scs_unit_hydrograph(50.0, 120.0, 15.0, prf=284)
        u484 = build_scs_unit_hydrograph(50.0, 120.0, 15.0, prf=484)
        u600 = build_scs_unit_hydrograph(50.0, 120.0, 15.0, prf=600)
        self.assertGreater(u600["qp_m3s_per_mm"], u484["qp_m3s_per_mm"])
        self.assertGreater(u484["qp_m3s_per_mm"], u284["qp_m3s_per_mm"])

        # Suite completa sobre Acacías con cuantiles reales
        bq = {"2": 115.0, "5": 139.0, "10": 154.9, "15": 162.5, "20": 168.0, "25": 172.0, "50": 182.5, "100": 192.0, "200": 201.0, "500": 212.5}
        idf1 = idf_from_quantiles_campos_bell(bq)
        uh = UnitHydrographEngine.compute_suite(
            area_km2=350.4137,
            tc_min=1284.96,
            cn_amc2=59.64,
            idf_curve=idf1,
            morpho_payload=acacias_morph,
        )
        self.assertTrue(uh["enabled"])
        self.assertTrue(uh["unit_hydrographs"]["clark_uh"]["used_dem_time_area"])
        self.assertEqual(len(uh["peak_rows"]), len(RETURN_PERIODS))

        # Conservación de masa exacta (< 1 %) para Tr=100 en los 3 métodos
        h100 = uh["hydrographs_by_tr"]["100"]
        for k in ("scs_uh", "snyder_uh", "clark_uh"):
            self.assertLess(h100[k]["mass_balance_error_pct"], 1.0)
            self.assertGreater(h100[k]["q_peak_m3s"], 50.0)

        # Reporte HTML unificado con 0 FAIL en auditoría frontend
        rat_res = RationalMethodEngine.compute(
            area_km2=350.4137,
            tc_min=1284.96,
            tc_note="Mediana Paso 4",
            c_by_tr={str(t): 0.40 for t in RETURN_PERIODS},
            c_source_label="Suárez (2001)",
            freq_payload={"idf_campos_bell": idf1, "basin_quantiles_24h_mm": bq},
            mean_slope_pct=5.23,
            morpho_payload=acacias_morph,
        )
        rat_res["unit_hydrographs"] = uh
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            html_out = RationalReportBuilder.render_html(rat_res, basin_name="Río Acacías")
            self.assertIn("Hidrogramas unitarios sintéticos", html_out)
            self.assertIn("Matriz de idoneidad hidrológica", html_out)
            self.assertIn("MDE real", html_out)
            _audit_html(html_out, Path(tmp), "reporte_caudales_hu")

    def test_04_compact_multistation_hydrology_report_0_fail(self):
        """Verifica layout compacto 2-columnas + rango de isoyetas + salvedad FRA INVIAS con 0 FAIL."""
        bq = {str(t): 110.0 + 18.0 * np.log(t) for t in RETURN_PERIODS}
        idf1 = idf_from_quantiles_campos_bell(bq)
        specs = [
            {"code": "35010020", "name": "ACACIAS", "mean_24h_mm": 120.0, "region_idf": "R4", "weight": 0.6},
            {"code": "35025110", "name": "LA LIBERTAD", "mean_24h_mm": 108.0, "region_idf": "R4", "weight": 0.4},
        ]
        idf2 = idf_invias_basin_weighted(specs, area_km2=350.41, apply_fra=False)
        iso_by_tr = {
            str(t): {
                "tr": t, "method": "idw", "cell_size_m": 30.0, "ncols": 200, "nrows": 120,
                "zonal_min_mm": bq[str(t)] * 0.90,
                "zonal_mean_mm": bq[str(t)] * 1.05,
                "zonal_max_mm": bq[str(t)] * 1.18,
                "contour_interval_mm": 5.0,
            }
            for t in RETURN_PERIODS
        }
        st_payload = {
            "basin": {"area_km2": 350.41},
            "stations": [
                {"code": "35010020", "name": "ACACIAS", "category": "Pluviométrica", "state": "Activa",
                 "altitude_m": 537, "distance_km": 0.0, "region_idf": "R4", "thiessen_weight_pct": 60.0, "included": True},
                {"code": "35025110", "name": "LA LIBERTAD", "category": "Agromet", "state": "Activa",
                 "altitude_m": 340, "distance_km": 14.9, "region_idf": "R4", "thiessen_weight_pct": 40.0, "included": True},
            ],
        }
        freq_payload = {
            "single_station_mode": False,
            "area_km2": 350.41,
            "fra_applied": 0.925,
            "basin_quantiles_24h_mm": bq,
            "isohyets_by_tr": iso_by_tr,
            "idf_campos_bell": idf1,
            "idf_invias": idf2,
            "station_afh": {},
        }
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            html_h = HydrologyReportBuilder.render_html(
                basin_name="Río Acacías",
                stations_payload=st_payload,
                freq_payload=freq_payload,
            )
            self.assertIn("fig-pair-grid", html_h)
            self.assertIn("Salvedad metodológica", html_h)
            self.assertIn("Variabilidad espacial de isoyetas", html_h)
            _audit_html(html_h, Path(tmp), "reporte_hidro_compacto")

    def test_05_strict_ideam_qc_rejection_and_window_gain(self):
        """Verifica rechazo estricto > 15% IDEAM (p. ej. 23.8%), ganancia de ventana común y trazabilidad HTML."""
        import pandas as pd
        from hydro_torrens.core.quality_control import HydroQualityController, analyze_missing_data
        from hydro_torrens.core.series_gateway import StationTimeSeries

        # Matriz con 23.8% faltantes (como Yaguarito 35010150) debe ser RECHAZADO estrictamente
        yrs = list(range(2006, 2026))
        mat_bad = pd.DataFrame(80.0, index=yrs, columns=list(range(1, 13)))
        mat_bad.loc[2006:2009, :] = np.nan  # 48/240 = 20%
        mat_bad.loc[2012, 1:9] = np.nan     # +9/240 -> 23.75%
        res_bad = analyze_missing_data(mat_bad, umbral_faltantes=15.0)
        self.assertFalse(res_bad["cumple_ideam"])
        self.assertEqual(res_bad["status"], "RECHAZADO")
        self.assertIn("15.0%", res_bad["rejection_reason"])

        # Estación con 19 años válidos y 2.5% faltantes sigue en REVISION (no rechazada)
        mat_rev = pd.DataFrame(90.0, index=yrs, columns=list(range(1, 13)))
        mat_rev.loc[2011, 1:6] = np.nan  # 2.5% faltantes, 19 años válidos
        res_rev = analyze_missing_data(mat_rev, umbral_faltantes=15.0)
        self.assertTrue(res_rev["cumple_ideam"])
        self.assertEqual(res_rev["status"], "REVISION")

        # Pipeline multi-estación: al rechazar 35010150, la ventana común salta de 15 a 19 años
        def _mk_ts(code: str, name: str, drop_years: set[int]) -> StationTimeSeries:
            dates = pd.date_range("2006-01-01", "2025-12-31", freq="D")
            df = pd.DataFrame({"Fecha": dates, "Valor": 12.0 + (dates.day_of_year % 7) * 8.0})
            df = df[~df["Fecha"].dt.year.isin(drop_years)].reset_index(drop=True)
            return StationTimeSeries(
                station_code=code, station_name=name, variable="Precipitación",
                parameter_raw="PTPM_CON", unit="mm", analysis_type="max",
                source_origin="DHIME_CSV", source_ref="test.csv", df=df,
            )

        series_map = {
            "35010020": _mk_ts("35010020", "ACACIAS", {2011}),
            "35010040": _mk_ts("35010040", "CANO HONDO", set()),
            "35010150": _mk_ts("35010150", "YAGUARITO", {2007, 2008, 2009, 2012, 2014}),
        }
        qc = HydroQualityController.run_qc_suite(
            series_map, umbral_faltantes=15.0, zero_omission_mode="explicit_zeros"
        )
        self.assertEqual(qc["summary_by_station"]["35010150"]["status"], "RECHAZADO")
        self.assertEqual(qc["summary_by_station"]["35010020"]["status"], "REVISION")
        self.assertEqual(qc["summary_by_station"]["35010040"]["status"], "APROBADO")
        tc = qc["temporal_consistency"]
        self.assertEqual(tc["rejected_codes"], ["35010150"])
        self.assertGreater(tc["common_years_count"], tc["temporal_before_qc"]["common_years_count"])
        self.assertEqual(tc["common_years_count"], 19)

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            html_h = HydrologyReportBuilder.render_html(
                basin_name="Río Acacías",
                qc_payload={
                    "parameters": qc["parameters"],
                    "temporal_consistency": tc,
                    "summary_by_station": qc["summary_by_station"],
                },
            )
            self.assertIn("Depuración automática de red", html_h)
            self.assertIn("YAGUARITO", html_h)
            _audit_html(html_h, Path(tmp), "reporte_hidro_post_qc")

    def test_06_design_discharge_selection_and_clean_prose(self):
        """Verifica descarte de métodos directos en A > 2.5 km², selección clara de HU y prosa limpia."""
        from hydro_torrens.core.unit_hydrographs import select_design_discharge

        acacias_morph = {
            "basic": {"area_km2": 350.4137, "basin_length_km": 54.71},
            "shape": {"form_factor_ff": 0.1171, "compactness_kc": 2.5519, "elongation_ratio_re": 0.3861},
            "relief": {"mean_slope_percent": 5.23, "hypsometric_integral": 0.1384},
            "main_channel": {"length_km": 73.41, "length_to_centroid_km": 34.3, "slope_ts_pct": 0.51},
            "time_of_concentration": {"summary": {"median_minutes": 1284.96}},
            "time_area_histogram": {
                "available": True,
                "t_frac": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
                "cum_area_frac": [0.0, 0.18, 0.44, 0.72, 0.90, 1.0],
            },
        }
        bq = {"2": 115.0, "5": 139.0, "10": 154.9, "15": 162.5, "20": 168.0, "25": 172.0, "50": 182.5, "100": 192.0, "200": 201.0, "500": 212.5}
        idf1 = idf_from_quantiles_campos_bell(bq)
        uh = UnitHydrographEngine.compute_suite(
            area_km2=350.4137, tc_min=1284.96, cn_amc2=59.64, idf_curve=idf1, morpho_payload=acacias_morph
        )
        sel_big = select_design_discharge(area_km2=350.4137, uh_result=uh)
        self.assertTrue(sel_big["discarded_direct_methods"])
        self.assertEqual(sel_big["selected_method_key"], "clark_uh")
        self.assertEqual(len(sel_big["criteria_table"]), 3)
        self.assertEqual(len(sel_big["selected_rows"]), len(RETURN_PERIODS))

        # En microcuenca <= 2.5 km² selecciona Racional
        rat_small = RationalMethodEngine.compute(
            area_km2=1.2, tc_min=22.0, tc_note="Microcuenca",
            c_by_tr={str(t): 0.45 for t in RETURN_PERIODS},
            c_source_label="Suárez (2001)",
            freq_payload={"idf_campos_bell": idf1, "basin_quantiles_24h_mm": bq},
            mean_slope_pct=12.0,
        )
        sel_small = select_design_discharge(area_km2=1.2, rational_result=rat_small)
        self.assertFalse(sel_small["discarded_direct_methods"])
        self.assertEqual(sel_small["selected_method_key"], "rational")

        # En el reporte HTML de Acacías no aparece "no al tiempo de concentración" y sí la tabla seleccionada
        rat_big = RationalMethodEngine.compute(
            area_km2=350.4137, tc_min=1284.96, tc_note="Mediana Paso 4",
            c_by_tr={str(t): 0.40 for t in RETURN_PERIODS},
            c_source_label="Suárez (2001)",
            freq_payload={"idf_campos_bell": idf1, "basin_quantiles_24h_mm": bq},
            mean_slope_pct=5.23, morpho_payload=acacias_morph,
        )
        rat_big["unit_hydrographs"] = uh
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            html_out = RationalReportBuilder.render_html(rat_big, basin_name="Río Acacías")
            self.assertNotIn("no al tiempo de concentración", html_out)
            self.assertIn("DISEÑO POR HIDROGRAMA UNITARIO", html_out)
            self.assertIn("Evaluación multicriterio de Hidrogramas Unitarios", html_out)
            self.assertIn("Caudales de diseño seleccionados", html_out)
            self.assertNotIn("t_c,Pe", html_out)
            _audit_html(html_out, Path(tmp), "reporte_caudales_seleccion")

    def test_07_html_math_typography_zero_raw_tokens(self):
        """Verifica tipografía matemática HTML5 (sin tokens crudos S_TS, S_i, L_i/, Z_media², A^(-, t_c,Pe)."""
        from hydro_torrens.core.land_cover_report import LandCoverReportBuilder
        from hydro_torrens.core.morphometrics_report import MorphometricsReportBuilder
        from hydro_torrens.core.report_math import format_math_html

        sample = format_math_html("S_TS usa L_i/√S_i, Co = Z_media²/A, S = ks · A^(-θ) y tL = tp − t_c,Pe")
        for forbidden in ("S_TS", "S_i", "L_i/", "Z_media", "A^(-", "t_c,Pe"):
            self.assertNotIn(forbidden, sample)
        self.assertIn("<i>S</i><sub>TS</sub>", sample)
        self.assertIn("<sup>&minus;&theta;</sup>", sample)

        # Render mínimo de Morfometría y Cobertura y verificar 0 tokens crudos + 0 FAIL frontend
        morph_min = {
            "basin_name": "Acacías",
            "basic": {"area_km2": 350.4, "perimeter_km": 170.0, "basin_order": 5},
            "relief": {"mean_slope_percent": 5.2, "hypsometric_integral": 0.14, "relief_h_m": 1578.0, "ruggedness_number_rn": 0.8},
            "shape": {"compactness_kc": 2.55, "form_factor_ff": 0.12, "elongation_ratio_re": 0.39},
            "network": {"basin_order": 5, "total_segments_nu": 100, "total_length_km": 400.0, "drainage_density_km_km2": 1.14},
            "main_channel": {"length_km": 73.4, "length_to_centroid_km": 34.3, "slope_ts_pct": 0.51, "slope_lr_pct": 1.56},
            "time_of_concentration": {"methods": [], "summary": {"median_minutes": 1285.0}},
            "threshold_area": {"available": True, "threshold_area_ha": 12.5, "threshold_area_km2": 0.125, "threshold_cells": 139, "flint_theta": 0.45, "flint_ks": 12.0, "flint_r2": 0.88},
        }
        lc_stats = [{"code": "2.3.1", "name": "Pastos limpios", "area_km2": 200.0, "percent": 100.0, "cn": 61.0}]
        cn_sum = {"enabled": True, "hsg": "B", "cn_amc1": 38.3, "cn_amc2": 59.6, "cn_amc3": 77.3, "retention_s_mm": 172.0, "initial_abstraction_ia_mm": 34.4}

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            h_m = MorphometricsReportBuilder.render_html(morph_min, basin_name="Río Acacías")
            h_lc = LandCoverReportBuilder.render_html(basin_name="Río Acacías", stats=lc_stats, cn_summary=cn_sum)
            for forbidden in ("S_TS", "L_i/", "Z_media²", "A^(-"):
                self.assertNotIn(forbidden, h_m)
            self.assertIn("<i>S</i><sub>TS</sub>", h_m)
            self.assertIn("<i>I</i><sub>a</sub>", h_lc)
            _audit_html(h_m, Path(tmp), "reporte_morfo_math")
            _audit_html(h_lc, Path(tmp), "reporte_lc_math")

    def test_08_mielitas_microbasin_hyetograph_c_report_and_pettitt(self):
        """Valida caso real Mielitas: tormenta escalada a Tc, PRF urbano/inclinado, hietograma, C(Tr) en cobertura y Pettitt."""
        from hydro_torrens.core.land_cover_report import LandCoverReportBuilder

        mielitas_morph = {
            "basic": {"area_km2": 0.5675, "basin_length_km": 1.289},
            "shape": {"form_factor_ff": 0.3415, "compactness_kc": 1.8699, "elongation_ratio_re": 0.6594},
            "relief": {"mean_slope_percent": 14.83, "hypsometric_integral": 0.5436},
            "main_channel": {"length_km": 2.1226, "length_to_centroid_km": 1.1109, "slope_ts_pct": 2.23},
            "time_of_concentration": {"summary": {"median_minutes": 44.36}},
            "time_area_histogram": {
                "available": True,
                "t_frac": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
                "cum_area_frac": [0.0, 0.16, 0.42, 0.69, 0.88, 1.0],
            },
        }
        rec_mi = recommend_runoff_methods(0.5675, mielitas_morph, has_cn=True, cn_amc2=77.14)
        self.assertGreaterEqual(rec_mi["suggested_params"]["prf"], 484)
        self.assertNotEqual(rec_mi["suggested_params"]["prf"], 284)

        bq = {"2": 79.43, "5": 92.52, "10": 100.21, "15": 104.28, "20": 107.03, "25": 109.10, "50": 115.27, "100": 121.11, "200": 126.71, "500": 133.85}
        idf1 = idf_from_quantiles_campos_bell(bq)
        uh = UnitHydrographEngine.compute_suite(
            area_km2=0.5675, tc_min=44.36, cn_amc2=77.14, idf_curve=idf1, morpho_payload=mielitas_morph
        )
        # Tormenta estándar NRCS >= 24 h (conserva calibración SCS-CN) con centroide causal
        self.assertGreaterEqual(uh["storm_duration_min"], 1440.0)
        h100_clk = uh["hydrographs_by_tr"]["100"]["clark_uh"]
        h100_scs = uh["hydrographs_by_tr"]["100"]["scs_uh"]
        # Rezago causal positivo y coherente (se elimina el bug tL = 0.00 h)
        self.assertGreater(h100_clk["t_lag_sim_min"], 15.0)
        self.assertGreater(h100_scs["t_lag_sim_min"], 15.0)
        self.assertEqual(h100_scs["timing_status"], "COHERENTE")
        # Caudales HU realistas en microcuenca urbana (convergen hacia Racional 5.55 m³/s)
        self.assertGreater(h100_scs["q_peak_m3s"], 4.0)
        self.assertGreater(h100_clk["q_peak_m3s"], 3.0)

        # Verificación AMC-III (suelo saturado CN=84.73 -> 92.73, Tc=40.73 min):
        # el centroide de núcleo intenso mantiene SCS en estado COHERENTE (sin sesgo antecedente)
        uh_amc3 = UnitHydrographEngine.compute_suite(
            area_km2=0.5675, tc_min=40.73, cn_amc2=84.73, amc="AMC-III",
            idf_curve=idf1, morpho_payload=mielitas_morph,
        )
        scs_amc3 = uh_amc3["hydrographs_by_tr"]["100"]["scs_uh"]
        self.assertEqual(scs_amc3["timing_status"], "COHERENTE")
        self.assertAlmostEqual(scs_amc3["tc_implied_min"], 40.73, delta=12.0)

        # Verificación duración explícita configurable (3 h = 180 min)
        uh_3h = UnitHydrographEngine.compute_suite(
            area_km2=0.5675, tc_min=40.73, cn_amc2=77.14, idf_curve=idf1,
            morpho_payload=mielitas_morph, storm_duration_min=180.0,
        )
        self.assertEqual(uh_3h["storm_duration_min"], 180.0)

        c_map = {"2": 0.602, "5": 0.645, "10": 0.675, "15": 0.695, "20": 0.710, "25": 0.721, "50": 0.758, "100": 0.804, "200": 0.825, "500": 0.852}
        rat_res = RationalMethodEngine.compute(
            area_km2=0.5675, tc_min=44.36, tc_note="Mediana Paso 4",
            c_by_tr=c_map, c_source_label="Suárez (2001)",
            freq_payload={"idf_campos_bell": idf1, "basin_quantiles_24h_mm": bq},
            mean_slope_pct=14.83, morpho_payload=mielitas_morph,
        )
        rat_res["unit_hydrographs"] = uh

        rc_sum = {
            "enabled": True,
            "spatial_slope_used": True,
            "weighted_c_by_tr": c_map,
            "breakdown": [
                {"code": "1.1.2", "name": "Tejido urbano discontinuo", "suarez_label": "Concretos y techos", "slope_class": "No aplica", "area_km2": 0.3142, "percent": 55.37, "c_by_tr": {k: min(1.0, v + 0.15) for k, v in c_map.items()}},
                {"code": "2.3.1", "name": "Pastos limpios", "suarez_label": "Pastos (>75%)", "slope_class": ">7%", "area_km2": 0.2533, "percent": 44.63, "c_by_tr": {k: max(0.3, v - 0.25) for k, v in c_map.items()}},
            ],
        }
        lc_stats = [
            {"code": "1.1.2", "name": "1.1.2. Tejido urbano discontinuo", "area_km2": 0.3142, "percent": 55.37, "cn": 85.0},
            {"code": "2.3.1", "name": "2.3.1. Pastos limpios", "area_km2": 0.2533, "percent": 44.63, "cn": 61.0},
        ]
        cn_sum = {"enabled": True, "hsg": "B", "cn_amc1": 58.6, "cn_amc2": 77.14, "cn_amc3": 88.6, "retention_s_mm": 75.3, "initial_abstraction_ia_mm": 15.1}

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            # 1) Reporte de caudales con Hietograma de Diseño + Corroboración HU en microcuenca
            h_rat = RationalReportBuilder.render_html(rat_res, basin_name="Mielitas")
            self.assertIn("Hietograma de diseño de la cuenca", h_rat)
            self.assertIn("Corroboración HU Clark", h_rat)
            self.assertIn("Corroboración HU SCS", h_rat)
            _audit_html(h_rat, Path(tmp), "reporte_caudales_mielitas")

            # 2) Reporte de coberturas con análisis completo de C(Tr) para todos los Tr
            h_lc = LandCoverReportBuilder.render_html(
                basin_name="Mielitas", stats=lc_stats, cn_summary=cn_sum, runoff_c_summary=rc_sum
            )
            self.assertIn("Determinación del Coeficiente de Escorrentía", h_lc)
            self.assertIn("Suárez (2001)", h_lc)
            self.assertIn("TOTAL / PONDERADO CUENCA", h_lc)
            _audit_html(h_lc, Path(tmp), "reporte_cobertura_c_mielitas")

            # 3) Reporte hidrológico con año de quiebre Pettitt y exponentes numéricos formateados
            h_hyd = HydrologyReportBuilder.render_html(
                basin_name="Mielitas",
                qc_payload={
                    "parameters": {},
                    "temporal_consistency": {"single_station": True},
                    "summary_by_station": {
                        "26135040": {
                            "station_name": "AEROPUERTO MATECANA", "start_year": 1960, "end_year": 2025,
                            "valid_years_count": 65, "missing_global_pct": 1.3, "incomplete_months_masked": 1,
                            "mgbt_outlier_years": [], "status": "APROBADO",
                            "pettitt": {"p_value": 0.028, "change_year": 1994},
                            "double_mass": {"r2": None},
                        }
                    },
                },
                freq_payload={
                    "single_station_mode": True, "area_km2": 0.5675, "fra_applied": 1.0,
                    "basin_quantiles_24h_mm": bq, "idf_campos_bell": idf1, "station_afh": {},
                },
            )
            self.assertIn("año de quiebre 1994", h_hyd)
            self.assertIn("<i>T</i><sup>", h_hyd)
            self.assertIn("<i>t</i><sup>", h_hyd)
            _audit_html(h_hyd, Path(tmp), "reporte_hidro_mielitas")

    def test_99_qgis4_ui_tab_swap_autocn_and_tab6_uh(self):
        """Último test (exitQgis): valida orden Paso 3↔4, auto-CN, tabla C(Tr) ampliada, hietograma Tab 6 y UI en QGIS 4.2.3."""
        import gc
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from qgis.core import QgsApplication
        from hydro_torrens.gui.main_dialog import HydroTorrensDialog

        qgs = QgsApplication([], False)
        qgs.initQgis()
        try:
            dlg = HydroTorrensDialog()
            # Orden de pestañas actualizado: 3 = Cobertura, 4 = Morfometría, 6 = Caudales de Diseño
            self.assertEqual(dlg.tabs.tabText(2), "3. Cobertura de la Tierra")
            self.assertEqual(dlg.tabs.tabText(3), "4. Parámetros Morfométricos")
            self.assertEqual(dlg.tabs.tabText(5), "6. Caudales de Diseño")

            # Auto-sincronización de CN + tabla ampliada con todos los C(Tr) y fila TOTAL en Paso 3
            c_all = {str(t): round(0.30 + 0.02 * i, 3) for i, t in enumerate(RETURN_PERIODS)}
            dlg.display_land_cover(
                [{"code": "2.3.1", "name": "Pastos limpios", "area_km2": 200.0, "percent": 100.0, "cn": 61.0}],
                metadata={
                    "cn_summary": {
                        "enabled": True, "hsg": "B", "cn_amc2": 59.64,
                        "cn_amc1": 38.3, "cn_amc3": 77.3, "retention_s_mm": 171.9, "initial_abstraction_ia_mm": 34.4,
                    },
                    "runoff_c_summary": {
                        "enabled": True,
                        "return_periods": list(RETURN_PERIODS),
                        "weighted_c_by_tr": c_all,
                        "c_by_clc_code": {"2.3.1": c_all},
                    },
                },
            )
            self.assertTrue(dlg.chk_use_cn.isChecked())
            self.assertAlmostEqual(dlg.spn_cn.value(), 59.64, places=2)
            self.assertIn("heredado", dlg.lbl_cn_inherited.text())
            # 5 cols base (Código, Cobertura, Área, %, CN) + 10 cols C(2)..C(500) = 15 cols, y 2 filas (cobertura + TOTAL)
            self.assertEqual(dlg.table_land_cover.columnCount(), 5 + len(RETURN_PERIODS))
            self.assertEqual(dlg.table_land_cover.rowCount(), 2)
            self.assertEqual(dlg.table_land_cover.item(1, 0).text(), "TOTAL")

            # Checkbox FRA INVIAS desactivado por defecto en Paso 5.3
            self.assertFalse(dlg.tab_hydrology.chk_apply_fra_invias.isChecked())
            self.assertFalse(dlg.tab_hydrology.get_frequency_inputs()["apply_fra_invias"])

            # Tab 6 hereda CN, auto-sugiere PRF=284 para Acacías, expone Hietograma y Duración de Tormenta
            self.assertGreaterEqual(dlg.tab_rational.cbo_chart_mode.findData("hyetograph"), 0)
            self.assertIsNone(dlg.tab_rational.get_inputs()["uh_storm_duration_min"])
            idx_3h = dlg.tab_rational.cbo_uh_duration.findData(180.0)
            self.assertGreaterEqual(idx_3h, 0)
            dlg.tab_rational.cbo_uh_duration.setCurrentIndex(idx_3h)
            self.assertEqual(dlg.tab_rational.get_inputs()["uh_storm_duration_min"], 180.0)
            dlg.tab_rational.cbo_uh_duration.setCurrentIndex(0)
            dlg.tab_rational.set_context_summary(
                ready=True,
                basin_name="Acacias",
                area_km2=350.4137,
                morpho_payload={
                    "shape": {"form_factor_ff": 0.1171, "compactness_kc": 2.5519},
                    "relief": {"mean_slope_percent": 5.23, "hypsometric_integral": 0.1384},
                    "time_of_concentration": {"summary": {"median_minutes": 1284.96}},
                },
                cn_summary={"enabled": True, "hsg": "B", "cn_amc2": 59.64},
                has_idf=True,
                p10_24h_mm=154.9,
            )
            inp6 = dlg.tab_rational.get_inputs()
            self.assertTrue(inp6["enable_uh"])
            self.assertAlmostEqual(inp6["uh_cn"], 59.64, places=2)
            self.assertEqual(inp6["uh_prf"], 284)

            dlg.close()
            del dlg
            gc.collect()
        finally:
            qgs.exitQgis()


if __name__ == "__main__":
    unittest.main()
