# -*- coding: utf-8 -*-
"""
Pruebas TDD del Sprint 5 (HydroTorrens v3.0 — PyQGIS 4.2.3 / Qt6):
  - Fase A: Pendientes GDAL (%) sobre MDE original + recorte automático a cuenca + simbología IGAC.
  - Fase B: 55 parámetros morfométricos completos, Tc unificado en minutos, USDA-SCS condicional
            al CN, curvas de referencia de Strahler, curva de Área Umbral S–A + sensibilidad Dd,
            y reporte HTML morfométrico auditado (0 FAIL en auditar_frontend_static.py).
  - Fase C y D: Modo Estación Única (N=1), diagrama de razones de L-Momentos (Hosking & Wallis),
            corrección de despliegue de L-momentos, mapa de calor mensual, títulos con distribución
            ganadora, y reporte HTML hidrológico auditado (0 FAIL en auditar_frontend_static.py).
  - UI Qt6: HydroTorrensDialog (CN opcional, 4 pestañas de gráficos morfométricos) y
            HydrologyTabWidget (modo estación única y 4 gráficos en 5.3).
"""

from __future__ import annotations

import math
import os
import importlib.util
from pathlib import Path
import re
import sys
import tempfile
import unittest

import numpy as np
from osgeo import gdal, ogr, osr

gdal.UseExceptions()

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR.parent))

from hydro_torrens.core.basin_clipper import BasinClipper
from hydro_torrens.core.frequency_analysis import (
    fit_ams_max_distributions,
    idf_from_quantiles_campos_bell,
    idf_invias_basin_weighted,
    l_moment_ratio_curves,
)
from hydro_torrens.core.hydrology_report import HydrologyReportBuilder
from hydro_torrens.core.morphometrics import MorphometricsEngine
from hydro_torrens.core.morphometrics_report import MorphometricsReportBuilder
from hydro_torrens.core.pour_point_snapper import PourPointSnapper
from hydro_torrens.core.quality_control import analyze_temporal_consistency
from hydro_torrens.core.watershed_delineator import WatershedDelineator


FRONTEND_AUDITOR = Path(
    r"C:\Users\valdo\.gemini\config\skills\diseno-frontend-ingenieria\scripts\auditar_frontend_static.py"
)


def _audit_html_with_frontend_script(html_text: str, tmp_path: Path, stem: str) -> None:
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


def _write_gtiff(path: Path, array: np.ndarray, origin_x: float, origin_y: float, px: float, epsg: int = 9377) -> Path:
    rows, cols = array.shape
    drv = gdal.GetDriverByName("GTiff")
    ds = drv.Create(str(path), cols, rows, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((origin_x, px, 0.0, origin_y, 0.0, -px))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    ds.SetProjection(srs.ExportToWkt())
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(-9999.0)
    band.WriteArray(array.astype(np.float32))
    band.FlushCache()
    ds = None
    return path


def _create_synthetic_watershed_bundle(tmp_path: Path) -> dict[str, Path]:
    """Crea MDE V-valle realista, pendiente %, acumulación, cuenca y red Strahler (órdenes 1-3)."""
    px = 50.0
    nx, ny = 80, 80  # 4000 m x 4000 m = 16 km2
    ox, oy = 4_800_000.0, 2_104_000.0

    # Coordenadas locales: x de 0 a 4000 (centro en 2000), y de 0 (norte/cabecera) a 4000 (sur/salida)
    xs = (np.arange(nx) + 0.5) * px
    ys = (np.arange(ny) + 0.5) * px
    xx, yy = np.meshgrid(xs, ys)

    dist_center = np.abs(xx - 2000.0)
    # Cabecera alta en norte (y=0) -> salida baja en sur (y=4000), laderas inclinadas hacia el centro
    # Incluye transición convexa en divisoria -> cóncava en valle para curva S-A realista
    valley_elev = 1200.0 + 0.08 * (4000.0 - yy) + 0.000012 * ((4000.0 - yy) ** 2)
    hillslope = 0.22 * dist_center - 0.000025 * (dist_center ** 2)
    dem_arr = valley_elev + hillslope

    dem_tif = _write_gtiff(tmp_path / "dem_cuenca.tif", dem_arr, ox, oy, px)

    # Pendiente en porcentaje con gdal.DEMProcessing (mismo motor GDAL de Paso 1)
    slope_tif = tmp_path / "pendientes_pct.tif"
    ds_slp = gdal.DEMProcessing(
        str(slope_tif),
        str(dem_tif),
        "slope",
        slopeFormat="percent",
        computeEdges=True,
    )
    ds_slp = None

    # Acumulación sintética (en celdas): crece desde laderas hacia el eje central y hacia el sur (salida)
    # Rango desde 1 celda (0.25 ha) hasta ~6400 celdas (1600 ha)
    axial_acc = np.maximum(1.0, (yy / px) * 18.0 * np.exp(-((dist_center / 500.0) ** 2)))
    hill_acc = np.maximum(1.0, (2000.0 - dist_center) / px * 1.2)
    acc_cells = np.where(dist_center < 220.0, axial_acc * 4.5 + hill_acc, hill_acc)
    acc_tif = _write_gtiff(tmp_path / "acumulacion_cuenca.tif", acc_cells, ox, oy, px)

    # Polígono de cuenca (cuadrado 3.6 km x 3.6 km interior al DEM = 12.96 km2)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(9377)
    drv = ogr.GetDriverByName("ESRI Shapefile")
    basin_shp = tmp_path / "cuenca.shp"
    ds_b = drv.CreateDataSource(str(basin_shp))
    lyr_b = ds_b.CreateLayer("cuenca", srs, ogr.wkbPolygon)
    lyr_b.CreateField(ogr.FieldDefn("id", ogr.OFTInteger))
    ring = ogr.Geometry(ogr.wkbLinearRing)
    x0, x1 = ox + 200.0, ox + 3800.0
    y1, y0 = oy - 200.0, oy - 3800.0
    for px_c, py_c in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)):
        ring.AddPoint_2D(px_c, py_c)
    poly = ogr.Geometry(ogr.wkbPolygon)
    poly.AddGeometry(ring)
    feat = ogr.Feature(lyr_b.GetLayerDefn())
    feat.SetGeometry(poly)
    feat.SetField("id", 1)
    lyr_b.CreateFeature(feat)
    feat = None
    ds_b = None

    # Red de drenaje Strahler (órdenes 1, 2 y 3 con confluencias claras)
    net_shp = tmp_path / "red_drenaje.shp"
    ds_n = drv.CreateDataSource(str(net_shp))
    lyr_n = ds_n.CreateLayer("red", srs, ogr.wkbLineString)
    lyr_n.CreateField(ogr.FieldDefn("ORDER", ogr.OFTInteger))

    cx = ox + 2000.0
    segments = [
        # Orden 1 (cabeceras laterales)
        (1, [(cx - 1200, oy - 400), (cx - 600, oy - 900), (cx, oy - 1200)]),
        (1, [(cx + 1200, oy - 400), (cx + 600, oy - 900), (cx, oy - 1200)]),
        (1, [(cx - 1400, oy - 1400), (cx - 700, oy - 1800), (cx, oy - 2200)]),
        (1, [(cx + 1300, oy - 1500), (cx + 700, oy - 1900), (cx, oy - 2200)]),
        (1, [(cx - 1100, oy - 2500), (cx, oy - 3000)]),
        (1, [(cx + 1100, oy - 2500), (cx, oy - 3000)]),
        # Orden 2 (tronco medio)
        (2, [(cx, oy - 1200), (cx + 60, oy - 1700), (cx, oy - 2200)]),
        (2, [(cx - 600, oy - 900), (cx - 300, oy - 1600), (cx, oy - 2200)]),
        # Orden 3 (cauce principal hasta salida)
        (3, [(cx, oy - 2200), (cx - 50, oy - 2600), (cx, oy - 3000), (cx + 40, oy - 3400), (cx, oy - 3750)]),
    ]
    for order_val, pts in segments:
        line = ogr.Geometry(ogr.wkbLineString)
        for px_c, py_c in pts:
            line.AddPoint_2D(px_c, py_c)
        f = ogr.Feature(lyr_n.GetLayerDefn())
        f.SetGeometry(line)
        f.SetField("ORDER", order_val)
        lyr_n.CreateFeature(f)
        f = None
    ds_n = None

    return {
        "dem": dem_tif,
        "slope": slope_tif,
        "acc": acc_tif,
        "basin": basin_shp,
        "network": net_shp,
    }


class TestSprint5V3Upgrades(unittest.TestCase):
    """Suite TDD integral para todas las mejoras de HydroTorrens v3.0."""

    def test_01_gdal_slope_percent_and_basin_clip(self):
        """Fase A: Pendiente GDAL en porcentaje exacto sobre MDE plano 10% y recorte a cuenca."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            px = 20.0
            nx, ny = 40, 40
            ox, oy = 4_800_000.0, 2_100_800.0
            # Plano inclinado con pendiente exacta 10 % hacia el sur (dz/dy = 0.10)
            ys = np.arange(ny)[:, None] * px
            dem_plane = 1000.0 + 0.10 * np.broadcast_to(ys, (ny, nx))
            dem_tif = _write_gtiff(tmp_path / "dem_plane.tif", dem_plane, ox, oy, px)

            slope_tif = tmp_path / "slope_pct.tif"
            ds = gdal.DEMProcessing(
                str(slope_tif),
                str(dem_tif),
                "slope",
                slopeFormat="percent",
                computeEdges=True,
            )
            ds = None
            self.assertTrue(slope_tif.is_file())

            # Verificar exactitud del 10.0 % en celdas interiores
            ds_r = gdal.Open(str(slope_tif))
            arr = ds_r.GetRasterBand(1).ReadAsArray()
            ds_r = None
            interior = arr[2:-2, 2:-2]
            self.assertAlmostEqual(float(np.mean(interior)), 10.0, delta=0.15)

            # Verificar recorte a cuenca con BasinClipper
            srs = osr.SpatialReference()
            srs.ImportFromEPSG(9377)
            drv = ogr.GetDriverByName("ESRI Shapefile")
            bshp = tmp_path / "b.shp"
            ds_b = drv.CreateDataSource(str(bshp))
            lyr = ds_b.CreateLayer("b", srs, ogr.wkbPolygon)
            ring = ogr.Geometry(ogr.wkbLinearRing)
            for x, y in (
                (ox + 100, oy - 700), (ox + 700, oy - 700),
                (ox + 700, oy - 100), (ox + 100, oy - 100), (ox + 100, oy - 700),
            ):
                ring.AddPoint_2D(x, y)
            poly = ogr.Geometry(ogr.wkbPolygon)
            poly.AddGeometry(ring)
            f = ogr.Feature(lyr.GetLayerDefn())
            f.SetGeometry(poly)
            lyr.CreateFeature(f)
            f = None
            ds_b = None

            clipped_tif = tmp_path / "slope_clipped.tif"
            BasinClipper.clip_raster_to_basin(str(slope_tif), str(bshp), str(clipped_tif))
            self.assertTrue(clipped_tif.is_file())
            ds_c = gdal.Open(str(clipped_tif))
            carr = ds_c.GetRasterBand(1).ReadAsArray()
            nodata = ds_c.GetRasterBand(1).GetNoDataValue()
            ds_c = None
            valid = carr[carr != nodata]
            self.assertGreater(valid.size, 50)
            self.assertAlmostEqual(float(np.mean(valid)), 10.0, delta=0.2)

    def test_02_morphometrics_55_params_tc_minutes_cn_optional_and_threshold_area(self):
        """Fase B: 55 parámetros, Tc en min, USDA-SCS condicional al CN, Strahler y Área Umbral S–A."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _create_synthetic_watershed_bundle(tmp_path)
            pour_x, pour_y = 4_800_000.0 + 2000.0, 2_104_000.0 - 3750.0

            # 1) Sin CN -> USDA-SCS NO debe calcularse ni reportarse
            eng_no_cn = MorphometricsEngine(
                str(bundle["basin"]),
                str(bundle["network"]),
                str(bundle["dem"]),
                pour_x=pour_x,
                pour_y=pour_y,
                slope_raster_path=str(bundle["slope"]),
                flow_accum_raster_path=str(bundle["acc"]),
                curve_number=None,
            )
            res_no_cn = eng_no_cn.compute_all()

            basic = res_no_cn["basic"]
            shape = res_no_cn["shape"]
            rel = res_no_cn["relief"]
            net = res_no_cn["network"]
            mc = res_no_cn["main_channel"]
            tc = res_no_cn["time_of_concentration"]
            ta = res_no_cn["threshold_area"]

            # Verificar nuevos parámetros obligatorios (55/55)
            self.assertGreater(basic["basin_length_km"], 1.0)
            self.assertGreater(shape["asymmetry_factor_af"], 0.0)
            self.assertLess(shape["asymmetry_factor_af"], 100.0)
            self.assertGreater(shape["fitness_ratio_rf"], 0.0)

            self.assertGreater(rel["mean_slope_degrees"], 0.0)
            self.assertGreater(rel["mean_slope_percent"], 0.0)
            self.assertGreater(rel["ruggedness_number_rn"], 0.0)
            self.assertEqual(len(rel["slope_classes_igac"]), 7)
            self.assertGreater(rel["hypsometric_integral"], 0.0)

            self.assertGreater(mc["gradient_m_per_km"], 0.0)
            self.assertGreater(mc["slope_lr_pct"], 0.0)
            self.assertGreater(mc["slope_ts_pct"], 0.0)

            self.assertGreater(net["total_segments_nu"], 0)
            self.assertGreater(net["drainage_texture_dt"], 0.0)
            self.assertGreater(net["drainage_intensity_id"], 0.0)
            self.assertGreater(net["overland_flow_length_km"], 0.0)
            self.assertGreater(net["infiltration_number_if"], 0.0)
            self.assertGreater(net["mean_stream_length_km"], 0.0)
            self.assertGreaterEqual(net["confluence_density_per_km2"], 0.0)

            # Todos los Tc en minutos (min)
            methods_by_name = {m["method"]: m for m in tc["methods"]}
            self.assertFalse(any("USDA-SCS" in k for k in methods_by_name))
            expected_base = {
                "Kirpich (1940)",
                "California Culverts Practice (1942)",
                "Témez (1978)",
                "Giandotti (1934)",
                "Passini",
                "Bransby-Williams (1922)",
                "Kerby (1959)",
                "Ventura-Heras (Área)",
                "Johnstone-Cross (1949)",
                "Clark (1945)",
            }
            for name in expected_base:
                self.assertIn(name, methods_by_name, f"Falta método Tc: {name}")
                self.assertEqual(methods_by_name[name]["unit"], "min")
                self.assertGreater(methods_by_name[name]["value"], 0.0)
            self.assertGreater(tc["storage_coefficient_clark_min"], 0.0)

            # Curvas de referencia de Strahler (1952)
            refs = MorphometricsEngine.hypsometric_reference_curves()
            self.assertIn("young", refs)
            self.assertIn("mature", refs)
            self.assertIn("old", refs)
            self.assertGreater(refs["young"][10][1], refs["mature"][10][1])
            self.assertGreater(refs["mature"][10][1], refs["old"][10][1])

            # Curva de Área Umbral S–A + Sensibilidad Dd
            self.assertTrue(ta["available"], f"Área umbral no disponible: {ta.get('note')}")
            self.assertGreater(ta["threshold_area_ha"], 0.0)
            self.assertGreater(len(ta["bins"]), 4)
            self.assertGreater(len(ta["sensitivity_curve"]), 3)
            self.assertTrue(all(pt["drainage_density_km_km2"] > 0.0 for pt in ta["sensitivity_curve"]))

            # 2) Con CN = 75 -> USDA-SCS SÍ debe calcularse y reportarse en min
            eng_cn = MorphometricsEngine(
                str(bundle["basin"]),
                str(bundle["network"]),
                str(bundle["dem"]),
                pour_x=pour_x,
                pour_y=pour_y,
                slope_raster_path=str(bundle["slope"]),
                flow_accum_raster_path=str(bundle["acc"]),
                curve_number=75.0,
            )
            res_with_cn = eng_cn.compute_all()
            methods_cn = {m["method"]: m for m in res_with_cn["time_of_concentration"]["methods"]}
            usda_keys = [k for k in methods_cn if "USDA-SCS" in k]
            self.assertEqual(len(usda_keys), 1)
            self.assertEqual(methods_cn[usda_keys[0]]["unit"], "min")
            self.assertGreater(methods_cn[usda_keys[0]]["value"], 0.0)

            # 3) Reporte HTML morfométrico completo + auditoría estática (0 FAIL)
            html_path = tmp_path / "reporte_morfometria.html"
            MorphometricsReportBuilder.write_report(
                html_path,
                res_with_cn,
                basin_name="Cuenca Sintética Acacías",
            )
            self.assertTrue(html_path.is_file())
            html_text = html_path.read_text(encoding="utf-8")
            self.assertIn("Curva de Área Umbral", html_text)
            self.assertIn("Ventura-Heras", html_text)
            self.assertIn("USDA-SCS", html_text)
            self.assertIn("Strahler", html_text)
            self.assertIn("Horton (1945) ρ = RL/<i>R</i><sub>b</sub>", html_text)
            self.assertIn("Cruce geomorfológico de validación", html_text)
            self.assertIn("velocidad media aparente", html_text)
            self.assertIn("data:image/png;base64,", html_text)
            _audit_html_with_frontend_script(html_text, tmp_path, "reporte_morfometria")

            # Verificar correcciones científicas de los 6 puntos auditados:
            # a) Coeficiente orográfico adimensional (Fournier 1960, no millones)
            self.assertLess(rel["orographic_coefficient"], 100.0)
            self.assertGreater(rel["orographic_coefficient_relative"], 0.0)
            # b) Coeficiente de almacenamiento morfométrico de Horton (rho = RL / Rb)
            self.assertIsNotNone(net["horton_storage_coef_rho"])
            self.assertGreater(net["horton_storage_coef_rho"], 0.0)
            # c) Validez física en Tc: Kerby y Johnstone-Cross fuera de dominio en 13 km2 / L>0.365 km
            self.assertFalse(methods_by_name["Kerby (1959)"]["in_domain"])
            self.assertFalse(methods_by_name["Johnstone-Cross (1949)"]["in_domain"])
            self.assertTrue(methods_by_name["Kirpich (1940)"]["in_domain"])
            self.assertIn("Kerby (1959)", tc["summary"]["out_of_domain_methods"])
            # d) Área umbral S-A con piso físico >= 10 celdas y m2 reportado
            self.assertGreaterEqual(ta["threshold_cells"], 10)
            self.assertGreater(ta["threshold_area_m2"], 0.0)

    def test_02b_strahler_continuous_stream_counting_and_staircase_perimeter(self):
        """Verifica conteo topológico exacto de cauces Strahler (sin doble conteo de enlaces SAGA) y suavizado de perímetro."""
        # 1) Red sintética tipo SAGA: 8 cauces orden 1, 2 cauces orden 2 (partidos en 5 enlaces)
        #    y 1 cauce orden 3 (partido en 4 enlaces por tributarios orden 1) -> 17 enlaces, 11 cauces Strahler reales.
        edges = [
            # Dos orden 1 que crean orden 2 izquierda en (0, 100)
            (1, (-100, 200), (0, 100)),
            (1, (100, 200), (0, 100)),
            # Orden 2 izquierda partida en 3 enlaces por 2 tributarios orden 1 en (0, 70) y (0, 40)
            (2, (0, 100), (0, 70)),
            (1, (-80, 90), (0, 70)),
            (2, (0, 70), (0, 40)),
            (1, (-80, 60), (0, 40)),
            (2, (0, 40), (0, 0)),
            # Dos orden 1 que crean orden 2 derecha en (200, 100)
            (1, (150, 200), (200, 100)),
            (1, (250, 200), (200, 100)),
            # Orden 2 derecha partida en 2 enlaces por 1 tributario orden 1 en (100, 50)
            (2, (200, 100), (100, 50)),
            (1, (180, 60), (100, 50)),
            (2, (100, 50), (0, 0)),
            # Orden 3 (cauce principal único desde (0,0) hasta (0,-120)) partido en 4 enlaces por 3 tributarios orden 1
            (3, (0, 0), (0, -30)),
            (1, (-50, -20), (0, -30)),
            (3, (0, -30), (0, -60)),
            (1, (50, -50), (0, -60)),
            (3, (0, -60), (0, -90)),
            (1, (-50, -80), (0, -90)),
            (3, (0, -90), (0, -120)),
        ]
        counts = MorphometricsEngine._count_strahler_streams(edges, snap_tol=0.5)
        self.assertEqual(counts[1], 10)
        self.assertEqual(counts[2], 2)
        self.assertEqual(counts[3], 1)

        # 2) Polígono escalonado (efecto escalera de píxel 10 m en un rombo de radio 100 m):
        #    perímetro real del rombo = 4 * sqrt(100^2 + 100^2) = 565.7 m
        #    perímetro escalonado = 8 * 100 = 800 m (+41.4 % de inflación).
        ring = ogr.Geometry(ogr.wkbLinearRing)
        step = 10.0
        pts = []
        # Cuadrante 1: (0,100) -> (100,0) en escalera
        for i in range(10):
            pts.append((i * step, 100.0 - i * step))
            pts.append(((i + 1) * step, 100.0 - i * step))
        # Cuadrante 2: (100,0) -> (0,-100)
        for i in range(10):
            pts.append((100.0 - i * step, -i * step))
            pts.append((100.0 - i * step, -(i + 1) * step))
        # Cuadrante 3: (0,-100) -> (-100,0)
        for i in range(10):
            pts.append((-i * step, -100.0 + i * step))
            pts.append((-(i + 1) * step, -100.0 + i * step))
        # Cuadrante 4: (-100,0) -> (0,100)
        for i in range(10):
            pts.append((-100.0 + i * step, i * step))
            pts.append((-100.0 + i * step, (i + 1) * step))
        pts.append(pts[0])
        for px_c, py_c in pts:
            ring.AddPoint_2D(px_c, py_c)
        poly = ogr.Geometry(ogr.wkbPolygon)
        poly.AddGeometry(ring)
        p_raw = poly.Boundary().Length()
        p_simp = poly.SimplifyPreserveTopology(0.75 * step).Boundary().Length()
        self.assertAlmostEqual(p_raw, 800.0, delta=1.0)
        # El contorno suavizado converge al perímetro real del rombo (~565.7–594 m según borde interior/exterior del píxel)
        self.assertLess(p_simp, 600.0)
        self.assertGreater(p_simp, 550.0)

    def test_03_single_station_mode_lmoments_and_hydrology_html_audit(self):
        """Fase C y D: Modo Estación Única (N=1), L-momentos (τ3 vs τ4), Heatmap y reporte HTML 0 FAIL."""
        # 1) Curvas teóricas de razones de L-Momentos (Hosking & Wallis, 1997)
        curves = l_moment_ratio_curves()
        self.assertIn("GEV", curves)
        self.assertIn("Log-Normal 3P", curves)
        self.assertIn("Pearson III", curves)
        self.assertIn("Pareto Generalizada", curves)
        self.assertAlmostEqual(curves["points"]["Gumbel (EV-1)"][0], 0.1699, places=4)
        self.assertAlmostEqual(curves["points"]["Gumbel (EV-1)"][1], 0.1504, places=4)

        # 2) Consistencia temporal en modo estación única
        years_list = list(range(1998, 2024))
        rng = np.random.default_rng(42)
        vals = rng.gumbel(loc=82.0, scale=18.0, size=len(years_list))
        vals = np.maximum(vals, 35.0)
        qc_single_check = analyze_temporal_consistency({"35010020": years_list})
        self.assertTrue(qc_single_check["single_station"])
        self.assertEqual(qc_single_check["status"], "ESTACION_UNICA")

        # 3) Ajuste AFH + IDF + Reporte HTML en Modo Estación Única
        afh = fit_ams_max_distributions(vals, bootstrap_n=40)
        best_dist = afh["best_summary"]["distribution"]
        bq = {k: round(float(v) * 0.96, 2) for k, v in afh["best_summary"]["quantiles"].items()}
        idf1 = idf_from_quantiles_campos_bell(bq)
        idf2 = idf_invias_basin_weighted([
            {"code": "35010020", "mean_24h_mm": afh["mean_24h_mm"], "region_idf": "R3", "weight": 1.0}
        ])

        hm_values = [[round(float(20.0 + 3.0 * m + (y % 5) * 4.0), 1) for m in range(12)] for y in range(2010, 2024)]
        hm_mask = [[False] * 12 for _ in range(2010, 2024)]
        hm_mask[3][5] = True

        stations_payload = {
            "single_station_mode": True,
            "basin": {"area_km2": 42.5, "mean_elevation_m": 620.0},
            "stations": [
                {
                    "code": "35010020",
                    "name": "ACACIAS - PM",
                    "category": "Pluviométrica",
                    "technology": "Convencional",
                    "state": "Activa",
                    "altitude_m": 520.0,
                    "distance_km": 1.4,
                    "thiessen_weight_pct": 100.0,
                    "region_idf": "R3",
                    "altitude_alert": False,
                    "included": True,
                }
            ],
        }
        qc_payload = {
            "temporal_consistency": qc_single_check,
            "summary_by_station": {
                "35010020": {
                    "station_name": "ACACIAS - PM",
                    "source_origin": "DHIME_VALIDADO",
                    "omitted_zeros_detected": True,
                    "start_year": 1998,
                    "end_year": 2023,
                    "valid_years_count": len(years_list),
                    "missing_global_pct": 2.4,
                    "incomplete_months_masked": 1,
                    "mgbt_outlier_years": [],
                    "pettitt": {"p_value": 0.41},
                    "double_mass": {"r2": None},
                    "status": "APROBADO",
                    "monthly_heatmap": {
                        "years": list(range(2010, 2024)),
                        "values": hm_values,
                        "imputed_mask": hm_mask,
                    },
                }
            },
        }
        freq_payload = {
            "single_station_mode": True,
            "areal_method_label": "Estación única × FRA",
            "area_km2": 42.5,
            "fra_applied": 0.96,
            "weights_used": {"35010020": 1.0},
            "basin_quantiles_24h_mm": bq,
            "areal_afh": None,
            "station_afh": {"35010020": afh},
            "idf_campos_bell": idf1,
            "idf_invias": idf2,
        }
        ams_by_station = {
            "35010020": [{"year": y, "value_mm": round(float(v), 2)} for y, v in zip(years_list, vals)]
        }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            html_path = tmp_path / "reporte_hidrologico_n1.html"
            HydrologyReportBuilder.write_report(
                html_path,
                basin_name="Cuenca Acacías (Estación Única)",
                stations_payload=stations_payload,
                qc_payload=qc_payload,
                freq_payload=freq_payload,
                ams_by_station=ams_by_station,
            )
            html_text = html_path.read_text(encoding="utf-8")
            # Verificar modo estación única
            self.assertIn("Modo Estación Única", html_text)
            self.assertNotIn("Pesos de Thiessen por estación", html_text)
            self.assertNotIn("Resumen espacial de superficies de Isoyetas", html_text)
            # Verificar corrección de L-momentos y diagrama
            self.assertIn("λ1=", html_text)
            self.assertIn("τ3=", html_text)
            self.assertIn("τ4=", html_text)
            self.assertIn("Diagrama de razones de L-momentos", html_text)
            # Verificar Heatmap mensual y distribución ganadora
            self.assertIn("Matriz mensual Año × Mes", html_text)
            self.assertIn(best_dist, html_text)
            # Auditoría frontend obligatoria (0 FAIL)
            _audit_html_with_frontend_script(html_text, tmp_path, "reporte_hidrologico_n1")

    def test_04_pour_point_snapper_anti_confluence_and_mfd_filter(self):
        """Escudo hidrológico Paso 2: snap guiado al cauce, orientación aguas arriba por MDE y filtro MFD >=50%."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            px = 20.0
            nx, ny = 30, 30
            ox, oy = 4_800_000.0, 2_100_600.0

            # MDE descendiendo de norte (y alto, fila 0) hacia sur (y bajo, fila 29)
            rows_idx = np.arange(ny)[:, None]
            dem = 1500.0 - 2.0 * np.broadcast_to(rows_idx, (ny, nx))
            dem_tif = _write_gtiff(tmp_path / "filled_dem.tif", dem, ox, oy, px)

            # Orden Strahler ráster:
            # - Columna 15 (x = ox + 310), filas 2..15: tributario Orden 1
            # - Fila 16 (y = oy - 330), cols 0..29: río principal Orden 3 (confluencia en col 15, fila 16)
            ord_arr = np.zeros((ny, nx), dtype=np.float32)
            ord_arr[2:16, 15] = 1.0
            ord_arr[16, :] = 3.0
            ord_tif = _write_gtiff(tmp_path / "strahler_order.tif", ord_arr, ox, oy, px)

            # Acumulación en m²: tributario ~0.35 km² (350 000 m²), río principal ~12.0 km² (12 000 000 m²)
            acc_arr = np.full((ny, nx), 400.0, dtype=np.float32)
            acc_arr[2:16, 15] = 350_000.0
            acc_arr[16, :] = 12_000_000.0
            acc_tif = _write_gtiff(tmp_path / "flow_accum.tif", acc_arr, ox, oy, px)

            # Shapefile red_drenaje.shp: tributario digitalizado AL REVÉS (desde confluencia hacia cabecera)
            srs = osr.SpatialReference()
            srs.ImportFromEPSG(9377)
            drv = ogr.GetDriverByName("ESRI Shapefile")
            net_shp = tmp_path / "red_drenaje.shp"
            ds_n = drv.CreateDataSource(str(net_shp))
            lyr_n = ds_n.CreateLayer("red", srs, ogr.wkbLineString)
            lyr_n.CreateField(ogr.FieldDefn("ORDER", ogr.OFTInteger))

            trib_x = ox + 15.5 * px  # centro col 15
            conf_y = oy - 16.5 * px  # centro fila 16 (confluencia)
            head_y = oy - 2.5 * px   # centro fila 2 (cabecera)

            # Tributario Orden 1 (digitalizado aguas abajo -> aguas arriba para probar orientación por DEM)
            l_trib = ogr.Geometry(ogr.wkbLineString)
            l_trib.AddPoint_2D(trib_x, conf_y)
            l_trib.AddPoint_2D(trib_x, oy - 9.5 * px)
            l_trib.AddPoint_2D(trib_x, head_y)
            f1 = ogr.Feature(lyr_n.GetLayerDefn())
            f1.SetGeometry(l_trib)
            f1.SetField("ORDER", 1)
            lyr_n.CreateFeature(f1)

            # Río principal Orden 3 pasando por la confluencia (dividido en 2 tramos)
            for x_a, x_b in ((ox + 2.5 * px, trib_x), (trib_x, ox + 27.5 * px)):
                l_main = ogr.Geometry(ogr.wkbLineString)
                l_main.AddPoint_2D(x_a, conf_y)
                l_main.AddPoint_2D(x_b, conf_y)
                fm = ogr.Feature(lyr_n.GetLayerDefn())
                fm.SetGeometry(l_main)
                fm.SetField("ORDER", 3)
                lyr_n.CreateFeature(fm)
            f1 = None
            ds_n = None

            # Clic de usuario muy pegado a la confluencia (a solo 8 m del río Orden 3!)
            click_x = trib_x + 3.0
            click_y = conf_y + 8.0
            diag = PourPointSnapper.snap_to_channel(
                click_x,
                click_y,
                network_shp_path=str(net_shp),
                filled_dem_path=str(dem_tif),
                strahler_order_path=str(ord_tif),
                flow_accum_path=str(acc_tif),
                upstream_safety_pixels=1.5,
            )

            self.assertTrue(diag["snapped_to_channel"])
            self.assertTrue(diag["confluence_avoided"])
            self.assertEqual(diag["channel_order"], 1)
            self.assertEqual(diag["cell_order"], 1)
            # Debe haberse desplazado aguas arriba (Y mayor, hacia cabecera más alta)
            self.assertGreater(diag["snapped_y"], click_y)
            self.assertGreater(diag["elevation_up_m"], diag["elevation_down_m"])
            # Área estimada corresponde al tributario (~0.35 km²), NO al río principal (12 km²)
            self.assertAlmostEqual(diag["estimated_area_km2"], 0.35, delta=0.05)

            # 2) Verificar filtro anti-fuga MFD (>= 50 %) en WatershedDelineator
            mfd_arr = np.zeros((20, 20), dtype=np.float32)
            mfd_arr[2:12, 2:12] = 100.0  # cuenca real: 10x10 celdas = 100 * 400 m² = 40 000 m²
            mfd_arr[2:12, 12:18] = 5.0   # fuga difusa lateral MFD (5 %) hacia cuenca vecina
            mfd_tif = _write_gtiff(tmp_path / "upslope_mfd.tif", mfd_arr, ox, oy, px)
            out_shp = tmp_path / "cuenca_mfd.shp"
            WatershedDelineator.polygonize_and_dissolve(
                str(mfd_tif), str(out_shp), min_contribution_pct=50.0
            )
            ds_out = ogr.Open(str(out_shp))
            feat_out = ds_out.GetLayer(0).GetNextFeature()
            area_m2 = float(feat_out.GetField("area_m2"))
            ds_out = None
            # Exactamente 10x10 celdas * 400 m² = 40 000 m² (excluyó las 60 celdas de fuga al 5 %)
            self.assertAlmostEqual(area_m2, 40_000.0, delta=10.0)

    def test_05_channel_smoothing_preserves_confluences_and_offset_bound(self):
        """Suavizado Chaikin anclado: conserva confluencias intactas, respeta tope de desvío y mantiene ChannelGraph."""
        from hydro_torrens.core.channel_graph import (
            ChannelGraph,
            _closest_point_on_polyline,
            smooth_channel_network_shapefile,
            smooth_polyline_chaikin_anchored,
        )

        # 1) Escalera D8 con esquinas de 90° (píxel de 30 m)
        stair = [(0.0, 0.0), (30.0, 0.0), (30.0, 30.0), (60.0, 30.0), (60.0, 60.0), (90.0, 60.0)]
        max_off = 12.0
        sm = smooth_polyline_chaikin_anchored(stair, iterations=2, max_offset=max_off)
        self.assertEqual(sm[0], stair[0])
        self.assertEqual(sm[-1], stair[-1])
        self.assertGreater(len(sm), len(stair))
        for px, py in sm:
            _, _, dist = _closest_point_on_polyline(px, py, stair)
            self.assertLessEqual(dist, max_off + 1e-6)

        # 2) Red en forma de Y en Shapefile: 2 tributarios orden 1 confluyen en (100, 100) hacia salida (100, 0)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            shp_path = tmp_path / "red_y.shp"
            srs = osr.SpatialReference()
            srs.ImportFromEPSG(9377)
            drv = ogr.GetDriverByName("ESRI Shapefile")
            ds = drv.CreateDataSource(str(shp_path))
            lyr = ds.CreateLayer("red_y", srs, ogr.wkbLineString)
            lyr.CreateField(ogr.FieldDefn("ORDER", ogr.OFTInteger))

            branches = [
                (1, [(0.0, 200.0), (0.0, 150.0), (50.0, 150.0), (50.0, 100.0), (100.0, 100.0)]),
                (1, [(200.0, 180.0), (150.0, 180.0), (150.0, 100.0), (100.0, 100.0)]),
                (2, [(100.0, 100.0), (100.0, 50.0), (130.0, 50.0), (130.0, 0.0)]),
            ]
            for order_v, pts in branches:
                g = ogr.Geometry(ogr.wkbLineString)
                for x, y in pts:
                    g.AddPoint_2D(x, y)
                f = ogr.Feature(lyr.GetLayerDefn())
                f.SetField("ORDER", order_v)
                f.SetGeometry(g)
                lyr.CreateFeature(f)
                f = None
            ds = None

            info = smooth_channel_network_shapefile(str(shp_path), iterations=2, max_offset=15.0)
            self.assertEqual(info["features_smoothed"], 3)
            self.assertLess(info["length_after_km"], info["length_before_km"])

            # ChannelGraph debe seguir encontrando el cauce principal completo desde la salida (130, 0)
            cg = ChannelGraph(snap_tolerance=0.01)
            cg.build_from_shapefile(str(shp_path))
            mc = cg.find_main_channel(130.0, 0.0)
            self.assertIsNotNone(mc)
            self.assertEqual(len(mc["geometries_wkt"]), 2)
            pts_mc = cg.main_channel_ordered_points(mc)
            self.assertAlmostEqual(pts_mc[-1][0], 130.0, places=3)
            self.assertAlmostEqual(pts_mc[-1][1], 0.0, places=3)

    def test_99_qgis4_symbology_and_dialog_ui(self):
        """Último test (exitQgis): Simbología IGAC de pendientes y UI Qt6 v3.0 en QGIS 4.2.3."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from qgis.core import QgsApplication, QgsRasterLayer
        from hydro_torrens.core.symbology import HydrologySymbology
        from hydro_torrens.core.processing_algorithm import HydroTorrensReliefAlgorithm
        from hydro_torrens.gui.main_dialog import HydroTorrensDialog

        qgs = QgsApplication([], False)
        qgs.initQgis()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                bundle = _create_synthetic_watershed_bundle(tmp_path)
                rl = QgsRasterLayer(str(bundle["slope"]), "Pendientes (%)")
                self.assertTrue(rl.isValid())
                HydrologySymbology.style_slope_percent(rl)
                self.assertIsNotNone(rl.renderer())
                del rl

            # Algoritmo Processing incluye APPLY_FILL_SINKS y SMOOTH_CHANNELS
            alg = HydroTorrensReliefAlgorithm()
            alg.initAlgorithm()
            p_names = {p.name() for p in alg.parameterDefinitions()}
            self.assertIn("APPLY_FILL_SINKS", p_names)
            self.assertIn("SMOOTH_CHANNELS", p_names)
            self.assertIn("SMOOTH_ITERATIONS", p_names)

            dlg = HydroTorrensDialog()
            # Pestaña 1: Fill Sinks opcional y suavizado de cauces
            net_in = dlg.get_network_inputs()
            self.assertTrue(net_in["apply_fill_sinks"])
            self.assertTrue(net_in["smooth_channels"])
            self.assertEqual(net_in["smooth_iterations"], 2)
            self.assertTrue(dlg.cbo_method.isEnabled())
            self.assertTrue(dlg.spn_slope.isEnabled())
            self.assertTrue(dlg.cbo_smooth_level.isEnabled())

            dlg.chk_apply_fill_sinks.setChecked(False)
            dlg.chk_smooth_channels.setChecked(False)
            self.assertFalse(dlg.cbo_method.isEnabled())
            self.assertFalse(dlg.spn_slope.isEnabled())
            self.assertFalse(dlg.cbo_smooth_level.isEnabled())
            net_off = dlg.get_network_inputs()
            self.assertFalse(net_off["apply_fill_sinks"])
            self.assertFalse(net_off["smooth_channels"])

            # D8 por defecto en Paso 2 y snap guiado anti-confluencia activo
            w_in = dlg.get_watershed_inputs()
            self.assertEqual(w_in["upslope_method"], 0)
            self.assertTrue(w_in["guided_snap"])
            dlg.set_pour_point(500000.0, 1000000.0, diagnostic={
                "snapped_to_channel": True,
                "confluence_avoided": True,
                "diagnostic_summary": "Cauce Orden 2 | Cota 1231.4 m | Área est. ≈ 0.580 km²",
            })
            self.assertIn("0.580 km²", dlg.lbl_pour_point_diag.text())

            # CN opcional apagado por defecto -> None
            self.assertIsNone(dlg.get_morphometrics_inputs()["curve_number"])
            dlg.chk_use_cn.setChecked(True)
            dlg.spn_cn.setValue(78.0)
            self.assertAlmostEqual(dlg.get_morphometrics_inputs()["curve_number"], 78.0, places=2)

            # 4 subpestañas de gráficos en Morfometría (incluyendo Área Umbral S–A)
            self.assertEqual(dlg.morpho_plot_tabs.count(), 4)
            tab_titles = [dlg.morpho_plot_tabs.tabText(i) for i in range(dlg.morpho_plot_tabs.count())]
            self.assertTrue(any("Umbral" in t for t in tab_titles), f"Tabs encontrados: {tab_titles}")

            # Modo Estación Única en HydrologyTab (vía _sync_buttons automático)
            htab = dlg.tab_hydrology
            htab.set_ready(True)
            htab._last_payload = {
                "basin": {"area_km2": 15.0},
                "stations": [{"code": "35010020", "included": True, "thiessen_weight_pct": 100.0}],
            }
            htab._sync_buttons()
            self.assertFalse(htab.cbo_areal_method.isEnabled())
            self.assertFalse(htab.cbo_iso_tr.isEnabled())
            self.assertFalse(htab.cbo_approach.isEnabled())
            self.assertEqual(htab.cbo_freq_plot_type.count(), 4)

            htab._last_payload["stations"].append(
                {"code": "35010040", "included": True, "thiessen_weight_pct": 40.0}
            )
            htab._sync_buttons()
            self.assertTrue(htab.cbo_areal_method.isEnabled())
            self.assertTrue(htab.cbo_iso_tr.isEnabled())
            dlg.close()
        finally:
            qgs.exitQgis()


if __name__ == "__main__":
    unittest.main(verbosity=2)
