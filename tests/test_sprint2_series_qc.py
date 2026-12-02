# -*- coding: utf-8 -*-
"""
Pruebas TDD del Sprint 2 de HydroTorrens (PyQGIS 4.2.3 / Qt6):
  - core/series_gateway.py (lectura DHIME multi-estación, reparación mojibake,
    separador ';' y ',', caché local en disco, mock de API SODA datos.gov.co).
  - core/quality_control.py (conteo previo de días válidos/mes, umbral <= 15 %,
    ventana temporal concurrente y matriz de traslape, relleno por regresión
    espacial R² >= 0.70 sin capar extremos, exclusión de años incompletos,
    MGBT Grubbs-Beck alpha = 0.10, Pettitt y Curva de Doble Masa).
  - gui/hydrology_tab.py (sub-pestaña 5.2 QA/QC, Gantt, Doble Masa y Heatmap).

Ejecutar con:
  C:\\OSGeo4W\\bin\\python-qgis.bat tests/test_sprint2_series_qc.py
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
import pandas as pd

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR.parent))

from hydro_torrens.core.series_gateway import (
    SOURCE_API_RAW,
    SOURCE_DHIME,
    IdeamSeriesGateway,
    StationTimeSeries,
    fix_ideam_mojibake,
)
from hydro_torrens.core.quality_control import (
    HydroQualityController,
    analyze_missing_data,
    analyze_temporal_consistency,
    build_monthly_matrix,
    detect_low_outliers_mgbt,
    double_mass_curve,
    extract_ams,
    fill_monthly_matrix,
    pettitt_test,
)


def _make_daily_series(
    code: str,
    start_year: int,
    end_year: int,
    base_value: float = 50.0,
    seed: int = 42,
    drop_month: tuple[int, int] | None = None,
    sparse_month: tuple[int, int] | None = None,
) -> StationTimeSeries:
    rng = np.random.default_rng(seed)
    dates = pd.date_range(f"{start_year}-01-01", f"{end_year}-12-31", freq="D")
    vals = np.clip(rng.normal(loc=base_value * 0.25, scale=base_value * 0.12, size=len(dates)), 0.0, 250.0)
    # Inyectar un pico anual conocido en octubre de cada año
    df = pd.DataFrame({"Fecha": dates, "Valor": vals})
    oct_15 = (df["Fecha"].dt.month == 10) & (df["Fecha"].dt.day == 15)
    df.loc[oct_15, "Valor"] = base_value + rng.normal(0.0, 5.0, size=int(oct_15.sum()))

    if drop_month is not None:
        yr_d, m_d = drop_month
        df = df[~((df["Fecha"].dt.year == yr_d) & (df["Fecha"].dt.month == m_d))]

    if sparse_month is not None:
        yr_s, m_s = sparse_month
        mask_m = (df["Fecha"].dt.year == yr_s) & (df["Fecha"].dt.month == m_s)
        # Dejar solo 3 días en ese mes (> 10 días faltantes -> debe quedar NaN)
        keep_3 = mask_m & (df["Fecha"].dt.day <= 3)
        df = df[(~mask_m) | keep_3]

    return StationTimeSeries(
        station_code=code,
        station_name=f"ESTACION_{code}",
        variable="Precipitación",
        unit="mm",
        parameter_raw="Precipitación diaria",
        analysis_type="max",
        source_origin=SOURCE_DHIME,
        source_ref="synthetic",
        df=df.reset_index(drop=True),
    )


class _MockResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _MockSession:
    def __init__(self, pages):
        self._pages = list(pages)
        self._calls = 0
        self.recorded_params: list[dict] = []

    def get(self, _url, **kwargs):
        self.recorded_params.append(dict(kwargs.get("params") or {}))
        if self._calls < len(self._pages):
            data = self._pages[self._calls]
            self._calls += 1
            return _MockResponse(data)
        return _MockResponse([])


class TestSprint2SeriesAndQC(unittest.TestCase):
    """Suite TDD por seams públicos para Sprint 2 (Series IDEAM + QA/QC)."""

    def test_01_dhime_multi_station_mojibake_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "dhime_lote.csv"
            csv_path.write_text(
                "CodigoEstacion;NombreEstacion;Fecha;Valor;Unidad;Parametro\n"
                "26155150;AEROPUERTO LA NUBIA [26155150];2020-01-01;12,5;mm;PrecipitaciÃ³n mÃ¡ximo diario\n"
                "26155150;AEROPUERTO LA NUBIA [26155150];2020-01-02;24,0;mm;PrecipitaciÃ³n mÃ¡ximo diario\n"
                "26150120;CENICAFE [26150120];2020-01-01;8,4;mm;PrecipitaciÃ³n mÃ¡ximo diario\n"
                "26150120;CENICAFE [26150120];2020-01-02;19,2;mm;PrecipitaciÃ³n mÃ¡ximo diario\n",
                encoding="utf-8",
            )
            self.assertEqual(fix_ideam_mojibake("Caudal mÃ¡ximo mensual"), "Caudal máximo mensual")

            loaded, errors = IdeamSeriesGateway.load_dhime_batch([csv_path])
            self.assertEqual(errors, [])
            self.assertEqual(set(loaded.keys()), {"26155150", "26150120"})
            st = loaded["26155150"]
            self.assertEqual(st.variable, "Precipitación")
            self.assertEqual(st.unit, "mm")
            self.assertEqual(st.analysis_type, "max")
            self.assertEqual(st.source_origin, SOURCE_DHIME)
            self.assertAlmostEqual(float(st.df["Valor"].max()), 24.0, places=5)

            # Verificar caché ida y vuelta en disco
            cache_dir = Path(tmp) / "cache_series"
            IdeamSeriesGateway.save_series_cache(loaded, cache_dir)
            reloaded = IdeamSeriesGateway.load_series_cache(cache_dir)
            self.assertEqual(set(reloaded.keys()), {"26155150", "26150120"})
            self.assertEqual(len(reloaded["26155150"].df), 2)

    def test_02_socrata_api_aggregates_daily_and_tags_raw(self):
        mock_rows = [
            {"codigoestacion": "26155150", "nombreestacion": "LA NUBIA", "fechaobservacion": "2024-05-01T01:00:00", "valorobservado": "4.5"},
            {"codigoestacion": "26155150", "nombreestacion": "LA NUBIA", "fechaobservacion": "2024-05-01T02:00:00", "valorobservado": "5.5"},
            {"codigoestacion": "26155150", "nombreestacion": "LA NUBIA", "fechaobservacion": "2024-05-02T03:00:00", "valorobservado": "12.0"},
        ]
        sess = _MockSession([mock_rows])
        ts = IdeamSeriesGateway.fetch_socrata_station(
            "26155150", dataset_key="precipitacion", start_year=2024, session=sess
        )
        self.assertIsNotNone(ts)
        self.assertEqual(ts.source_origin, SOURCE_API_RAW)
        self.assertEqual(len(ts.df), 2)
        # Verifica que la consulta incluye código de 10 dígitos con ceros iniciales ('0026155150')
        self.assertTrue(sess.recorded_params)
        self.assertEqual(sess.recorded_params[0].get("codigoestacion"), "0026155150")
        # Suma diaria de 2024-05-01 = 4.5 + 5.5 = 10.0 mm
        self.assertAlmostEqual(float(ts.df.iloc[0]["Valor"]), 10.0, places=6)
        self.assertTrue(any("DATO_CRUDO_AUTOMATICO" in w for w in ts.warnings))

    def test_02b_dhime_rejects_station_catalog_csv_with_actionable_hint(self):
        with tempfile.TemporaryDirectory() as tmp:
            cat_csv = Path(tmp) / "estaciones_influencia_ideam.csv"
            cat_csv.write_text(
                "Incluida,Codigo,Nombre,Categoria,Tecnologia,Estado,Fecha_Instalacion,"
                "Fecha_Suspension,Altitud_m,Latitud,Longitud,Departamento,Municipio,"
                "Subzona_Hidrografica,Region_IDF,En_Cuenca,Distancia_km,Area_Thiessen_km2,"
                "Peso_Thiessen_w,Peso_Thiessen_pct,Delta_Z_m,Alerta_Altitudinal,Motivo\n"
                "SI,35025110,LA LIBERTAD - AUT,Climática Principal,Automática,Activa,"
                "1968-01-15,,336,4.05,-73.46,Meta,Villavicencio,Rio Guayuriba,R4,NO,12.1,10.0,0.5,50.0,0,NO,\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "dhime\\.ideam\\.gov\\.co"):
                IdeamSeriesGateway.load_dhime_file(cat_csv)

    def test_03_hidden_daily_missing_months_are_masked_nan(self):
        # Mes 2010-05 con solo 3 días observados debe enmascararse como NaN (>10 d faltantes)
        ts = _make_daily_series("26150001", 2005, 2014, base_value=80.0, sparse_month=(2010, 5))
        mat, info = build_monthly_matrix(ts.df, mode="max", max_missing_days_per_month=10)
        self.assertTrue(info["is_daily"])
        self.assertFalse(info["omitted_zeros_detected"])
        self.assertEqual(info["incomplete_months_masked"], 1)
        self.assertTrue(pd.isna(mat.loc[2010, 5]))
        self.assertFalse(pd.isna(mat.loc[2010, 10]))

    def test_03b_dhime_omitted_dry_days_auto_vs_strict(self):
        # Simular convención DHIME donde solo se guardan días con lluvia (> 0 mm: ~10 días/mes)
        # excepto un mes realmente vacío (2012-06) que debe seguir quedando NaN.
        rows = []
        rng = np.random.default_rng(7)
        for yr in range(2005, 2025):
            for mo in range(1, 13):
                if yr == 2012 and mo == 6:
                    continue
                n_rain = 8 if mo in (1, 2, 12) else 18
                for d in range(1, n_rain + 1):
                    rows.append((pd.Timestamp(yr, mo, d), float(rng.uniform(2.0, 95.0))))
        df_sparse = pd.DataFrame(rows, columns=["Fecha", "Valor"])

        mat_auto, info_auto = build_monthly_matrix(
            df_sparse, mode="max", max_missing_days_per_month=10, zero_omission_mode="auto"
        )
        self.assertTrue(info_auto["omitted_zeros_detected"])
        self.assertEqual(info_auto["incomplete_months_masked"], 0)
        self.assertTrue(pd.isna(mat_auto.loc[2012, 6]))  # mes realmente vacío sigue siendo NaN
        self.assertFalse(pd.isna(mat_auto.loc[2010, 1]))  # enero seco (8 días) se preserva

        # En modo estricto sí debe enmascarar los meses con < 20 días
        _, info_strict = build_monthly_matrix(
            df_sparse, mode="max", max_missing_days_per_month=10, zero_omission_mode="strict"
        )
        self.assertFalse(info_strict["omitted_zeros_detected"])
        self.assertGreater(info_strict["incomplete_months_masked"], 100)

    def test_04_spatial_regression_fill_and_no_tukey_clipping(self):
        years = list(range(2000, 2020))
        x_vals = np.linspace(40.0, 120.0, len(years))
        # Estación Y perfectamente correlacionada con X: Y = 1.2 * X + 5.0 (R² = 1.0)
        y_vals = 1.2 * x_vals + 5.0
        # Evento extremo genuino en 2018 (320 mm) NO debe ser capado por Tukey
        y_vals[18] = 320.0

        mat_x = pd.DataFrame({m: x_vals for m in range(1, 13)}, index=years)
        mat_y = pd.DataFrame({m: y_vals.copy() for m in range(1, 13)}, index=years)
        expected_missing = float(mat_y.loc[2010, 6])
        mat_y.loc[2010, 6] = np.nan

        # Para que 2018 no rompa R² en mes 6, usar la relación exacta en mes 6
        mat_y.loc[2018, 6] = 1.2 * float(mat_x.loc[2018, 6]) + 5.0

        filled, mask_nan, fsum = fill_monthly_matrix(
            "Y", {"X": mat_x, "Y": mat_y}, method="spatial_regression", min_r2=0.70
        )
        self.assertTrue(bool(mask_nan.loc[2010, 6]))
        self.assertEqual(fsum["regression_filled"], 1)
        self.assertAlmostEqual(float(filled.loc[2010, 6]), expected_missing, places=4)
        # El extremo genuino en 2018 mes 10 se preserva intacto (sin Tukey)
        self.assertAlmostEqual(float(filled.loc[2018, 10]), 320.0, places=6)

    def test_05_mgbt_low_outlier_and_pettitt_and_double_mass_and_window(self):
        # 1) MGBT debe detectar 2.0 mm como outlier bajo pero conservar 195.0 mm (extremo alto)
        years = list(range(1995, 2020))
        vals = [82, 91, 78, 88, 95, 102, 84, 79, 90, 93, 86, 97, 81, 195.0, 89, 85, 92, 87, 94, 80, 2.0, 88, 91, 83, 96]
        ams = pd.DataFrame({"Año": years, "Valor_Anual": vals})
        mgbt = detect_low_outliers_mgbt(ams, alpha=0.10)
        self.assertIn(2015, mgbt["outlier_years"])
        self.assertNotIn(2008, mgbt["outlier_years"])  # 195.0 mm se conserva

        # 2) Test de Pettitt detecta salto de +50 mm desde 2008 (p < 0.01)
        yrs_p = list(range(1995, 2021))
        vals_p = [50.0 + (i % 3) for i in range(13)] + [100.0 + (i % 3) for i in range(13)]
        pet = pettitt_test(pd.DataFrame({"Año": yrs_p, "Valor_Anual": vals_p}))
        self.assertFalse(pet["homogeneous"])
        self.assertLess(pet["p_value"], 0.01)
        self.assertIn(pet["change_year"], (2007, 2008))

        # 3) Curva de Doble Masa consistente (R² ~ 1.0)
        ams_a = pd.DataFrame({"Año": yrs_p, "Valor_Anual": [60.0 + i for i in range(len(yrs_p))]})
        ams_b = pd.DataFrame({"Año": yrs_p, "Valor_Anual": [1.1 * (60.0 + i) for i in range(len(yrs_p))]})
        dm = double_mass_curve("A", {"A": ams_a, "B": ams_b})
        self.assertTrue(dm["consistent"])
        self.assertGreater(dm["r2"], 0.999)

        # 4) Ventana concurrente exacta entre 3 estaciones: común = 1995-2015 (21 años)
        tc = analyze_temporal_consistency(
            {
                "E1": list(range(1980, 2021)),
                "E2": list(range(1990, 2024)),
                "E3": list(range(1995, 2016)),
            },
            thiessen_weights={"E1": 0.4, "E2": 0.4, "E3": 0.2},
        )
        self.assertEqual(tc["common_start_year"], 1995)
        self.assertEqual(tc["common_end_year"], 2015)
        self.assertEqual(tc["common_years_count"], 21)
        self.assertEqual(tc["status"], "OPTIMO")

    def test_06_full_qc_suite_and_qt6_subtab_integration(self):
        s1 = _make_daily_series("26150001", 1998, 2022, base_value=90.0, seed=1, drop_month=(2005, 4))
        s2 = _make_daily_series("26150002", 2000, 2022, base_value=85.0, seed=2, sparse_month=(2012, 7))
        qc = HydroQualityController.run_qc_suite(
            {"26150001": s1, "26150002": s2},
            thiessen_weights={"26150001": 0.6, "26150002": 0.4},
            umbral_faltantes=15.0,
        )
        self.assertEqual(qc["temporal_consistency"]["common_start_year"], 2000)
        self.assertEqual(qc["temporal_consistency"]["common_end_year"], 2022)
        self.assertEqual(qc["summary_by_station"]["26150001"]["status"], "APROBADO")
        self.assertEqual(qc["summary_by_station"]["26150002"]["incomplete_months_masked"], 1)

        # Verificar sub-pestaña 5.2 y sus 3 modos gráficos bajo QGIS 4.2.3 Qt6
        os.environ.setdefault("PROJ_DATA", r"C:\OSGeo4W\share\proj")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from qgis.core import QgsApplication
        from hydro_torrens.gui.hydrology_tab import HydrologyTab

        QgsApplication.setPrefixPath(r"C:\OSGeo4W\apps\qgis", True)
        qgs = QgsApplication([], True)
        qgs.initQgis()
        try:
            tab = HydrologyTab()
            tab.set_ready(True)
            tab.display_loaded_series({"26150001": s1.metadata_dict(), "26150002": s2.metadata_dict()})
            self.assertTrue(tab.btn_run_qc.isEnabled())
            tab.display_qc_results(
                {
                    "parameters": qc["parameters"],
                    "temporal_consistency": qc["temporal_consistency"],
                    "summary_by_station": qc["summary_by_station"],
                },
                reports_live=qc["reports"],
            )
            self.assertEqual(tab.table_qc.rowCount(), 2)
            for idx in range(tab.cbo_qc_plot_type.count()):
                tab.cbo_qc_plot_type.setCurrentIndex(idx)
            tab.close()
            del tab
        finally:
            qgs.exitQgis()


if __name__ == "__main__":
    unittest.main(verbosity=2)
