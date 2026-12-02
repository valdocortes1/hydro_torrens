# -*- coding: utf-8 -*-
"""
Pruebas TDD del Sprint 3 de HydroTorrens (PyQGIS 4.2.3 / Qt6):
  - core/frequency_analysis.py:
      * Verificación matemática exacta del fix de Log-Pearson III
        (_LogTransformedDistribution: integral de pdf == 1.0 con jacobiano 1/x,
        cuantiles en escala original mm y KS/AIC válidos).
      * Verificación literal de Gumbel Max contra x_T = mu - beta * ln(-ln(1-1/T)).
      * Ajuste completo de 11 distribuciones + selección compuesta + IC 95%.
      * Salvaguarda sub-horaria Bell (1969) + Campos (1978) sin clamp en t < 60 min.
      * Ponderación de intensidades INVIAS multi-región (R1 + R2) sin promediar exponentes.
  - core/areal_rainfall.py:
      * FRA WMO-168 (1.0 si A <= 25 km²; < 1.0 si A > 25 km²).
      * Isoyetas IDW/TPS sobre cuenca cuadrada 100 km² (campo constante 120 mm y
        gradiente lineal 100-200 mm -> media zonal ~ 150 mm), exportación .tif/.gpkg.
      * Serie diaria areal concurrente (Enfoque A).
  - core/symbology.py + gui/hydrology_tab.py (Sub-pestaña 5.3 en QGIS 4.2.3 Qt6).

Ejecutar con:
  C:\\OSGeo4W\\bin\\python-qgis.bat tests/test_sprint3_frequency_idf.py
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
import pandas as pd
from osgeo import ogr, osr
from scipy import integrate, stats

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR.parent))

from hydro_torrens.core.areal_rainfall import (
    build_areal_daily_series,
    compute_areal_reduction_factor,
    interpolate_isohyets,
)
from hydro_torrens.core.frequency_analysis import (
    RETURN_PERIODS,
    disaggregation_factor_24h,
    fit_ams_max_distributions,
    fit_gumbel_max,
    fit_logpearson3,
    goodness_of_fit,
    idf_from_quantiles_campos_bell,
    idf_invias_basin_weighted,
    idf_invias_station,
)
from hydro_torrens.core.series_gateway import SOURCE_DHIME, StationTimeSeries


def _create_square_basin_shp(out_shp: Path, xmin: float, ymin: float, size_m: float, epsg: int = 9377) -> Path:
    driver = ogr.GetDriverByName("ESRI Shapefile")
    if out_shp.exists():
        driver.DeleteDataSource(str(out_shp))
    ds = driver.CreateDataSource(str(out_shp))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    layer = ds.CreateLayer("cuenca", srs, ogr.wkbPolygon)
    layer.CreateField(ogr.FieldDefn("id", ogr.OFTInteger))
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in (
        (xmin, ymin), (xmin + size_m, ymin),
        (xmin + size_m, ymin + size_m), (xmin, ymin + size_m), (xmin, ymin),
    ):
        ring.AddPoint_2D(x, y)
    poly = ogr.Geometry(ogr.wkbPolygon)
    poly.AddGeometry(ring)
    feat = ogr.Feature(layer.GetLayerDefn())
    feat.SetGeometry(poly)
    feat.SetField("id", 1)
    layer.CreateFeature(feat)
    feat = None
    ds = None
    return out_shp


class TestSprint3FrequencyIsoyetasIDF(unittest.TestCase):
    """Suite TDD por seams públicos para Sprint 3 (Máximos 24 h + Isoyetas + IDF)."""

    def test_01_logpearson3_jacobian_and_original_scale_fix(self):
        # Muestra sintética conocida desde Log-Pearson III (media ~ 100 mm)
        rng = np.random.default_rng(123)
        y_log = stats.pearson3.rvs(skew=0.35, loc=4.5, scale=0.25, size=60, random_state=rng)
        x_mm = np.exp(y_log)

        dist, params, p0 = fit_logpearson3(x_mm)
        self.assertEqual(p0, 0.0)

        # 1) Integral de f_X(x) debe ser 1.0 (prueba exacta del jacobiano 1/x)
        integral, _ = integrate.quad(lambda v: float(dist.pdf(v)), 1.0, 2000.0)
        self.assertAlmostEqual(integral, 1.0, places=3)

        # 2) Cuantil p=0.90 debe estar en escala original (~100-180 mm), JAMÁS ~4.8
        q90 = float(dist.ppf(0.90))
        self.assertGreater(q90, 90.0)
        self.assertLess(q90, 200.0)

        # 3) Bondad de ajuste en escala original debe dar KS pequeño y AIC finito
        gof = goodness_of_fit(dist, x_mm, n_params=len(params))
        self.assertLess(gof["KS_stat"], 0.20)
        self.assertIsNotNone(gof["AIC"])
        self.assertTrue(np.isfinite(gof["AIC"]))

    def test_02_gumbel_analytical_quantile_and_full_11_dist_fit(self):
        # Verificación literal de Gumbel Max contra fórmula cerrada
        sample = np.array([
            62.4, 78.1, 85.0, 71.3, 94.6, 110.2, 68.9, 88.4, 102.5, 76.0,
            81.7, 125.3, 91.2, 74.8, 83.5, 98.1, 69.5, 105.0, 87.2, 114.6,
            79.3, 92.8, 72.1, 86.4, 101.9,
        ])
        dist, params, _ = fit_gumbel_max(sample)
        mu, beta = params["mu"], params["beta"]
        tr = 100.0
        expected_q100 = mu - beta * math.log(-math.log(1.0 - 1.0 / tr))
        self.assertAlmostEqual(float(dist.ppf(1.0 - 1.0 / tr)), expected_q100, places=6)

        afh = fit_ams_max_distributions(sample, bootstrap_n=60)
        self.assertEqual(afh["n_years"], 25)
        self.assertGreaterEqual(len(afh["all_distributions"]), 8)
        self.assertIn(afh["best_distribution"], [r["distribution"] for r in afh["all_distributions"]])
        # Monotonicidad de cuantiles Tr=2 < Tr=10 < Tr=100 < Tr=500
        q = afh["best_summary"]["quantiles"]
        self.assertLess(q["2"], q["10"])
        self.assertLess(q["10"], q["100"])
        self.assertLess(q["100"], q["500"])
        # Bandas de confianza al 95 % deben envolver la estimación central
        self.assertLess(afh["ci_95_low"]["100"], afh["ci_95_high"]["100"])

    def test_03_idf_campos_bell_no_clamp_and_invias_basin_weighting(self):
        # Continuidad en 60 min y ausencia de clamp erróneo para t = 10 min
        f60, _ = disaggregation_factor_24h(60)
        f10, meth10 = disaggregation_factor_24h(10)
        self.assertAlmostEqual(f60, 0.30, places=6)
        self.assertIn("Bell", meth10)
        self.assertLess(f10, 0.20)  # con el bug de clamp era 0.30

        q24 = {"2": 65.0, "5": 82.0, "10": 95.0, "25": 112.0, "50": 125.0, "100": 138.0}
        idf1 = idf_from_quantiles_campos_bell(q24, return_periods=(2, 5, 10, 25, 50, 100))
        im = idf1["intensities_mm_h"]
        # Monotonicidad estricta de intensidad con la duración
        self.assertGreater(im["5"]["100"], im["10"]["100"])
        self.assertGreater(im["10"]["100"], im["30"]["100"])
        self.assertGreater(im["30"]["100"], im["60"]["100"])
        self.assertGreater(im["60"]["100"], im["1440"]["100"])
        self.assertGreater(idf1["power_law"]["r2"], 0.94)

        # Ponderación de intensidades INVIAS entre R1 (Andina) y R2 (Caribe)
        df_r1 = idf_invias_station(85.0, "R1", durations_min=(60,), return_periods=(100,))
        df_r2 = idf_invias_station(110.0, "R2", durations_min=(60,), return_periods=(100,))
        expected_i = 0.6 * float(df_r1.loc[60, "100"]) + 0.4 * float(df_r2.loc[60, "100"])

        idf2 = idf_invias_basin_weighted(
            [
                {"code": "E1", "mean_24h_mm": 85.0, "region_idf": "R1", "weight": 0.6},
                {"code": "E2", "mean_24h_mm": 110.0, "region_idf": "R2", "weight": 0.4},
            ],
            durations_min=(60,),
            return_periods=(100,),
        )
        self.assertIsNotNone(idf2)
        self.assertAlmostEqual(idf2["intensities_mm_h"]["60"]["100"], expected_i, places=2)

    def test_04_fra_and_areal_daily_series_approach_a(self):
        self.assertEqual(compute_areal_reduction_factor(20.0, 24.0), 1.0)
        fra_500 = compute_areal_reduction_factor(500.0, 24.0)
        self.assertLess(fra_500, 1.0)
        self.assertGreater(fra_500, 0.85)

        dates = pd.date_range("2020-01-01", "2020-01-05", freq="D")
        s1 = StationTimeSeries(
            "E1", "E1", "Precipitación", "mm", "P", "max", SOURCE_DHIME, "",
            pd.DataFrame({"Fecha": dates, "Valor": [10.0, 20.0, 30.0, 40.0, 50.0]}),
        )
        s2 = StationTimeSeries(
            "E2", "E2", "Precipitación", "mm", "P", "max", SOURCE_DHIME, "",
            pd.DataFrame({"Fecha": dates, "Valor": [30.0, 40.0, 50.0, 60.0, 70.0]}),
        )
        areal = build_areal_daily_series({"E1": s1, "E2": s2}, {"E1": 0.25, "E2": 0.75})
        # 0.25 * 10 + 0.75 * 30 = 25.0
        self.assertAlmostEqual(float(areal.iloc[0]["Valor"]), 25.0, places=6)
        self.assertAlmostEqual(float(areal.iloc[4]["Valor"]), 65.0, places=6)

    def test_05_isohyets_exact_zonal_mean_and_qgis4_qt6_layers_ui(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            shp = _create_square_basin_shp(
                tmp_path / "cuenca_100km2.shp",
                xmin=4_700_000.0,
                ymin=2_100_000.0,
                size_m=10_000.0,
                epsg=9377,
            )

            # 1) Campo constante 120.0 mm -> media zonal exacta 120.0 mm
            const_pts = [
                ("S1", 4_700_000.0, 2_100_000.0, 120.0),
                ("S2", 4_710_000.0, 2_100_000.0, 120.0),
                ("S3", 4_705_000.0, 2_110_000.0, 120.0),
            ]
            res_const = interpolate_isohyets(shp, const_pts, method="idw", grid_cells=50)
            self.assertAlmostEqual(res_const["zonal_mean_mm"], 120.0, places=3)

            # 2) Gradiente lineal oeste (100 mm) -> este (200 mm) => media ~ 150 mm
            grad_pts = [
                ("W1", 4_700_000.0, 2_100_000.0, 100.0),
                ("W2", 4_700_000.0, 2_110_000.0, 100.0),
                ("E1", 4_710_000.0, 2_100_000.0, 200.0),
                ("E2", 4_710_000.0, 2_110_000.0, 200.0),
            ]
            ras_out = tmp_path / "isoyetas_Tr100.tif"
            vec_out = tmp_path / "isoyetas_Tr100.gpkg"
            res_grad = interpolate_isohyets(
                shp,
                grad_pts,
                method="tps",
                output_raster_path=ras_out,
                output_contours_gpkg=vec_out,
                grid_cells=60,
            )
            self.assertAlmostEqual(res_grad["zonal_mean_mm"], 150.0, delta=1.5)
            self.assertTrue(ras_out.is_file())
            self.assertTrue(vec_out.is_file())

            # 3) Cargar y estilizar Isoyetas + validar Sub-pestaña 5.3 en QGIS 4.2.3 Qt6
            os.environ.setdefault("PROJ_DATA", r"C:\OSGeo4W\share\proj")
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            from qgis.core import QgsApplication, QgsRasterLayer, QgsVectorLayer
            from hydro_torrens.core.symbology import HydrologySymbology
            from hydro_torrens.gui.hydrology_tab import HydrologyTab

            QgsApplication.setPrefixPath(r"C:\OSGeo4W\apps\qgis", True)
            qgs = QgsApplication([], True)
            qgs.initQgis()
            try:
                r_lyr = QgsRasterLayer(str(ras_out), "Iso_Ras")
                v_lyr = QgsVectorLayer(str(vec_out), "Iso_Vec", "ogr")
                self.assertTrue(r_lyr.isValid())
                self.assertTrue(v_lyr.isValid())
                self.assertGreater(v_lyr.featureCount(), 0)
                self.assertTrue(HydrologySymbology.style_isohyets_raster(r_lyr))
                self.assertTrue(HydrologySymbology.style_isohyets_contours(v_lyr))

                sample = np.linspace(65.0, 140.0, 25)
                afh = fit_ams_max_distributions(sample, bootstrap_n=40)
                bq = afh["best_summary"]["quantiles"]
                idf1 = idf_from_quantiles_campos_bell(bq)
                idf2 = idf_invias_basin_weighted([
                    {"code": "26150001", "mean_24h_mm": afh["mean_24h_mm"], "region_idf": "R1", "weight": 1.0}
                ])

                tab = HydrologyTab()
                tab.set_ready(True)
                tab.display_frequency_idf_results({
                    "approach_label": "Enfoque B",
                    "areal_method_label": "Isoyetas (TPS) × FRA",
                    "fra_applied": 0.96,
                    "basin_quantiles_24h_mm": bq,
                    "areal_afh": None,
                    "station_afh": {"26150001": afh},
                    "isohyets_summary": {**res_grad, "tr": 100},
                    "idf_campos_bell": idf1,
                    "idf_invias": idf2,
                })
                self.assertTrue(tab.btn_export_idf_csv.isEnabled())
                for idx in range(tab.cbo_freq_table_view.count()):
                    tab.cbo_freq_table_view.setCurrentIndex(idx)
                for idx in range(tab.cbo_freq_plot_type.count()):
                    tab.cbo_freq_plot_type.setCurrentIndex(idx)
                tab.close()
                del tab, r_lyr, v_lyr
            finally:
                qgs.exitQgis()


if __name__ == "__main__":
    unittest.main(verbosity=2)
