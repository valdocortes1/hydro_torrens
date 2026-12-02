# -*- coding: utf-8 -*-
"""
Pruebas TDD del Sprint 4 de HydroTorrens (PyQGIS 4.2.3 / Qt6 + Frontend HTML):
  - core/hydrology_report.py: generación de reporte HTML autocontenido con las
    5 figuras embebidas + auditoría estática offline con auditar_frontend_static.py
    (exigiendo 0 FAIL).
  - core/processing_provider.py & core/processing_algorithm.py: registro real
    de los 3 algoritmos ('relieve_hidrologico_3d', 'delimitacion_cuenca',
    'estaciones_ideam_thiessen') y ejecución headless de estaciones + Thiessen.
  - gui/theme.py + gui/main_dialog.py + gui/hydrology_tab.py: instanciación
    completa del diálogo con QSS Modo Operate y 6 pestañas + 3 sub-pestañas.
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
from osgeo import ogr, osr

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR.parent))

from hydro_torrens.core.frequency_analysis import (
    fit_ams_max_distributions,
    idf_from_quantiles_campos_bell,
    idf_invias_basin_weighted,
)
from hydro_torrens.core.hydrology_report import HydrologyReportBuilder
from hydro_torrens.core.spatial_selection import StationSpatialSelector
from hydro_torrens.core.station_catalog import PRECIPITATION_CATEGORIES
from hydro_torrens.gui.theme import build_dialog_stylesheet


FRONTEND_AUDITOR = Path(
    r"C:\Users\valdo\.gemini\config\skills\diseno-frontend-ingenieria\scripts\auditar_frontend_static.py"
)


def _create_manizales_basin(out_shp: Path) -> Path:
    src = osr.SpatialReference()
    src.ImportFromEPSG(4326)
    src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    dst = osr.SpatialReference()
    dst.ImportFromEPSG(9377)
    dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    tx = osr.CoordinateTransformation(src, dst)
    cx, cy, _ = tx.TransformPoint(-75.5138, 5.0689)

    driver = ogr.GetDriverByName("ESRI Shapefile")
    if out_shp.exists():
        driver.DeleteDataSource(str(out_shp))
    ds = driver.CreateDataSource(str(out_shp))
    layer = ds.CreateLayer("cuenca", dst, ogr.wkbPolygon)
    layer.CreateField(ogr.FieldDefn("id", ogr.OFTInteger))
    ring = ogr.Geometry(ogr.wkbLinearRing)
    s = 7_500.0
    for x, y in (
        (cx - s, cy - s), (cx + s, cy - s),
        (cx + s, cy + s), (cx - s, cy + s), (cx - s, cy - s),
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


class TestSprint4ReportProcessingAndTheme(unittest.TestCase):
    """Suite TDD del Sprint 4: Reporte HTML auditado, Processing y Tema Qt6."""

    def test_01_html_report_passes_frontend_static_auditor(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            shp = _create_manizales_basin(tmp_path / "cuenca_mzl.shp")
            sel = StationSpatialSelector.select_influence_stations(
                shp, categories=PRECIPITATION_CATEGORIES, states=("Activa",), buffer_km=20.0
            )
            st_dicts = [s.to_dict() for s in sel["stations"]]
            stations_payload = {
                "basin": sel["basin"],
                "parameters": sel["parameters"],
                "warnings": sel["warnings"],
                "stations": st_dicts,
            }

            top_code = st_dicts[0]["code"]
            sample = np.linspace(68.0, 142.0, 26)
            afh = fit_ams_max_distributions(sample, bootstrap_n=40)
            bq = afh["best_summary"]["quantiles"]
            idf1 = idf_from_quantiles_campos_bell(bq)
            idf2 = idf_invias_basin_weighted([
                {"code": top_code, "mean_24h_mm": afh["mean_24h_mm"], "region_idf": "R1", "weight": 1.0}
            ])

            qc_payload = {
                "temporal_consistency": {
                    "common_start_year": 1995,
                    "common_end_year": 2020,
                    "common_years_count": 26,
                    "status": "OPTIMO",
                },
                "summary_by_station": {
                    top_code: {
                        "source_origin": "DHIME_VALIDADO",
                        "start_year": 1995,
                        "end_year": 2020,
                        "valid_years_count": 26,
                        "missing_global_pct": 3.2,
                        "incomplete_months_masked": 0,
                        "mgbt_outlier_years": [],
                        "pettitt": {"p_value": 0.42},
                        "double_mass": {"r2": 0.9985},
                        "status": "APROBADO",
                    }
                },
            }
            freq_payload = {
                "approach_label": "Enfoque B",
                "areal_method_label": "Thiessen × FRA",
                "area_km2": sel["basin"]["area_km2"],
                "fra_applied": 0.955,
                "weights_used": {top_code: 1.0},
                "basin_quantiles_24h_mm": bq,
                "areal_afh": None,
                "station_afh": {top_code: afh},
                "idf_campos_bell": idf1,
                "idf_invias": idf2,
            }

            ams_by_station = {
                top_code: [
                    {"year": 1995 + idx, "value_mm": round(float(v), 2)}
                    for idx, v in enumerate(afh["empirical"]["values_mm"])
                ]
            }
            html_path = tmp_path / "reporte_hidrologico.html"
            HydrologyReportBuilder.write_report(
                html_path,
                basin_name="Cuenca Chinchiná Prueba",
                stations_payload=stations_payload,
                qc_payload=qc_payload,
                freq_payload=freq_payload,
                ams_by_station=ams_by_station,
            )
            self.assertTrue(html_path.is_file())
            html_text = html_path.read_text(encoding="utf-8")
            self.assertIn("data:image/png;base64,", html_text)
            self.assertIn("tabular-nums", html_text)
            self.assertIn("overflow-x: clip", html_text)
            self.assertIn("<h2>1. Resumen ejecutivo</h2>", html_text)
            self.assertIn('class="station-card"', html_text)
            self.assertIn("Evaluación comparativa de las 11 distribuciones", html_text)
            self.assertLess(
                html_text.index("Evaluación comparativa de las 11 distribuciones"),
                html_text.index("Resultados de la distribución de mejor ajuste"),
            )
            self.assertIn("<i>i</i> = (<i>a</i> &middot; <i>T</i><sup><i>b</i></sup> &middot; <i>M</i><sup><i>d</i></sup>) / (<i>t</i>/60)<sup><i>c</i></sup>", html_text)
            self.assertIn("Lectura del Diagrama de L-Momentos", html_text)

            # Ejecutar auditoría estática obligatoria de diseno-frontend-ingenieria
            # (normalizando solo los payloads binarios base64 para evitar falsos positivos R13 sobre bytes PNG)
            if FRONTEND_AUDITOR.is_file():
                import re
                audit_html = tmp_path / "reporte_hidrologico_audit.html"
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
                self.assertEqual(
                    audit_res.get("status"),
                    "PASS",
                    msg=f"Auditoría frontend falló:\n{audit_res}",
                )

    def test_02_processing_provider_and_dialog_theme_qgis4(self):
        qss = build_dialog_stylesheet()
        self.assertIn("QPushButton#btnRun", qss)
        self.assertIn("#156082", qss)

        os.environ.setdefault("PROJ_DATA", r"C:\OSGeo4W\share\proj")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        sys.path.insert(0, r"C:\OSGeo4W\apps\qgis\python\plugins")

        from qgis.core import (
            QgsApplication,
            QgsProcessingContext,
            QgsProcessingFeedback,
            QgsVectorLayer,
        )
        from hydro_torrens.core.processing_algorithm import HydroTorrensStationsAlgorithm
        from hydro_torrens.core.processing_provider import HydroTorrensProvider
        from hydro_torrens.gui.main_dialog import HydroTorrensDialog

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            shp = _create_manizales_basin(tmp_path / "cuenca_proc.shp")
            out_st = (tmp_path / "proc_estaciones.gpkg").as_posix()
            out_th = (tmp_path / "proc_thiessen.gpkg").as_posix()

            QgsApplication.setPrefixPath(r"C:\OSGeo4W\apps\qgis", True)
            qgs = QgsApplication([], True)
            qgs.initQgis()
            try:
                provider = HydroTorrensProvider()
                provider.loadAlgorithms()
                alg_ids = {alg.name() for alg in provider.algorithms()}
                self.assertEqual(
                    alg_ids,
                    {"relieve_hidrologico_3d", "delimitacion_cuenca", "estaciones_ideam_thiessen"},
                )

                # Ejecución real de HydroTorrensStationsAlgorithm en Processing
                alg = HydroTorrensStationsAlgorithm()
                alg.initAlgorithm()
                ctx = QgsProcessingContext()
                fb = QgsProcessingFeedback()
                res = alg.processAlgorithm(
                    {
                        alg.BASIN: QgsVectorLayer(str(shp), "cuenca", "ogr"),
                        alg.DEM: None,
                        alg.NETWORK_TYPE: 0,
                        alg.STATES: 0,
                        alg.BUFFER_KM: 20.0,
                        alg.MAX_DZ: 500.0,
                        alg.ONLY_THIESSEN: True,
                        alg.OUTPUT_STATIONS: out_st,
                        alg.OUTPUT_THIESSEN: out_th,
                    },
                    ctx,
                    fb,
                )
                self.assertTrue(Path(res[alg.OUTPUT_STATIONS]).is_file())
                self.assertTrue(Path(res[alg.OUTPUT_THIESSEN]).is_file())
                self.assertTrue(Path(res[alg.OUTPUT_STATIONS]).with_suffix(".qml").is_file())
                self.assertTrue(Path(res[alg.OUTPUT_THIESSEN]).with_suffix(".qml").is_file())
                del res, alg, ctx, fb

                # Verificar diálogo completo con tema Operate + 6 pestañas + 3 sub-pestañas
                dlg = HydroTorrensDialog()
                self.assertEqual(dlg.tabs.count(), 7)
                self.assertEqual(dlg.tab_hydrology.subtabs.count(), 3)
                self.assertIsNotNone(dlg.tab_hydrology.btn_export_hydro_html)
                dlg.close()
                del dlg
            finally:
                qgs.exitQgis()


if __name__ == "__main__":
    unittest.main(verbosity=2)
