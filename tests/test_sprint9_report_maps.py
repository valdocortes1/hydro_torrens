# -*- coding: utf-8 -*-
"""
Sprint 9 — Pruebas unitarias e integración del motor cartográfico nativo
QgsPrintLayout (core/report_maps.py) y selector visual (gui/map_style_dialog.py)
en QGIS 4.2.3 (Qt6).
"""

from __future__ import annotations

import base64
import os
import sys
import tempfile
import unittest

import numpy as np
from osgeo import gdal, ogr, osr

PLUGIN_PARENT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PLUGIN_PARENT not in sys.path:
    sys.path.insert(0, PLUGIN_PARENT)

from qgis.core import QgsApplication  # noqa: E402

_QGS_APP = None


def setUpModule():
    global _QGS_APP
    if QgsApplication.instance() is None:
        _QGS_APP = QgsApplication([], False)
        _QGS_APP.initQgis()


def tearDownModule():
    global _QGS_APP
    if _QGS_APP is not None:
        _QGS_APP.exitQgis()
        _QGS_APP = None


def _make_srs_9377():
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(9377)
    return srs


def _create_synthetic_study(base_dir: str) -> dict:
    """Crea capas sintéticas realistas en EPSG:9377 (relieve, pendientes, CLC, C, estaciones, Thiessen, isoyetas)."""
    srs = _make_srs_9377()
    x0, y0 = 4880000.0, 1995000.0
    w_m, h_m = 6000.0, 4500.0

    # 1. Relieve horneado RGBA (GeoTIFF 4 bandas)
    relief_tif = os.path.join(base_dir, "dem_relieve_realista.tif")
    nx, ny = 120, 90
    drv_tif = gdal.GetDriverByName("GTiff")
    ds = drv_tif.Create(relief_tif, nx, ny, 4, gdal.GDT_Byte)
    ds.SetGeoTransform((x0 - 800, (w_m + 1600) / nx, 0, y0 + h_m + 600, 0, -(h_m + 1200) / ny))
    ds.SetProjection(srs.ExportToWkt())
    yy, xx = np.mgrid[0:ny, 0:nx]
    elev = 0.5 + 0.45 * np.sin(xx / 18.0) * np.cos(yy / 15.0) + 0.3 * (1.0 - yy / ny)
    r_band = np.clip(150 + 70 * elev, 80, 240).astype(np.uint8)
    g_band = np.clip(185 + 40 * (1.0 - elev), 110, 235).astype(np.uint8)
    b_band = np.clip(130 + 35 * (1.0 - elev), 95, 200).astype(np.uint8)
    a_band = np.full((ny, nx), 255, dtype=np.uint8)
    for idx, arr in enumerate((r_band, g_band, b_band, a_band), start=1):
        ds.GetRasterBand(idx).WriteArray(arr)
    ds = None

    # 2. Pendientes IGAC (%)
    slope_tif = os.path.join(base_dir, "pendientes_cuenca.tif")
    ds_s = drv_tif.Create(slope_tif, nx, ny, 1, gdal.GDT_Float32)
    ds_s.SetGeoTransform((x0, w_m / nx, 0, y0 + h_m, 0, -h_m / ny))
    ds_s.SetProjection(srs.ExportToWkt())
    slp = (4.0 + 55.0 * (1.0 - yy / ny) + 12.0 * np.abs(np.sin(xx / 14.0))).astype(np.float32)
    ds_s.GetRasterBand(1).WriteArray(slp)
    ds_s = None

    # 3. Cuenca delimitada (polígono)
    ws_shp = os.path.join(base_dir, "cuenca_delimitada.shp")
    drv_shp = ogr.GetDriverByName("ESRI Shapefile")
    ds_w = drv_shp.CreateDataSource(ws_shp)
    lyr_w = ds_w.CreateLayer("cuenca", srs, ogr.wkbPolygon)
    lyr_w.CreateField(ogr.FieldDefn("ID", ogr.OFTInteger))
    ring = ogr.Geometry(ogr.wkbLinearRing)
    pts = [
        (x0 + 600, y0 + 500),
        (x0 + 3200, y0 + 250),
        (x0 + 5500, y0 + 1300),
        (x0 + 5300, y0 + 3700),
        (x0 + 2800, y0 + 4250),
        (x0 + 450, y0 + 3200),
        (x0 + 600, y0 + 500),
    ]
    for px, py in pts:
        ring.AddPoint(px, py)
    poly = ogr.Geometry(ogr.wkbPolygon)
    poly.AddGeometry(ring)
    ft = ogr.Feature(lyr_w.GetLayerDefn())
    ft.SetField("ID", 1)
    ft.SetGeometry(poly)
    lyr_w.CreateFeature(ft)
    ds_w = None

    # 4. Punto de salida
    pour_shp = os.path.join(base_dir, "punto_drenaje.shp")
    ds_p = drv_shp.CreateDataSource(pour_shp)
    lyr_p = ds_p.CreateLayer("salida", srs, ogr.wkbPoint)
    lyr_p.CreateField(ogr.FieldDefn("Q_TR10", ogr.OFTReal))
    lyr_p.CreateField(ogr.FieldDefn("Q_TR100", ogr.OFTReal))
    fp = ogr.Feature(lyr_p.GetLayerDefn())
    fp.SetField("Q_TR10", 42.5)
    fp.SetField("Q_TR100", 88.4)
    g_pt = ogr.Geometry(ogr.wkbPoint)
    g_pt.AddPoint(x0 + 600, y0 + 500)
    fp.SetGeometry(g_pt)
    lyr_p.CreateFeature(fp)
    ds_p = None

    # 5. Red de drenaje Strahler + Cauce principal
    net_shp = os.path.join(base_dir, "red_drenaje_cuenca.shp")
    ds_n = drv_shp.CreateDataSource(net_shp)
    lyr_n = ds_n.CreateLayer("red", srs, ogr.wkbLineString)
    lyr_n.CreateField(ogr.FieldDefn("ORDER", ogr.OFTInteger))
    segs = [
        (1, [(x0 + 4800, y0 + 3400), (x0 + 3400, y0 + 2500)]),
        (1, [(x0 + 2600, y0 + 3900), (x0 + 2600, y0 + 2400)]),
        (2, [(x0 + 3400, y0 + 2500), (x0 + 2200, y0 + 1600)]),
        (3, [(x0 + 2200, y0 + 1600), (x0 + 600, y0 + 500)]),
    ]
    for ord_v, coords in segs:
        ln = ogr.Geometry(ogr.wkbLineString)
        for px, py in coords:
            ln.AddPoint(px, py)
        fn = ogr.Feature(lyr_n.GetLayerDefn())
        fn.SetField("ORDER", ord_v)
        fn.SetGeometry(ln)
        lyr_n.CreateFeature(fn)
    ds_n = None

    mc_shp = os.path.join(base_dir, "cauce_principal.shp")
    ds_m = drv_shp.CreateDataSource(mc_shp)
    lyr_m = ds_m.CreateLayer("cauce", srs, ogr.wkbLineString)
    ln_mc = ogr.Geometry(ogr.wkbLineString)
    for px, py in [(x0 + 4800, y0 + 3400), (x0 + 3400, y0 + 2500), (x0 + 2200, y0 + 1600), (x0 + 600, y0 + 500)]:
        ln_mc.AddPoint(px, py)
    fm = ogr.Feature(lyr_m.GetLayerDefn())
    fm.SetGeometry(ln_mc)
    lyr_m.CreateFeature(fm)
    ds_m = None

    # 6. Cobertura CLC (3 polígonos cubriendo la cuenca)
    clc_shp = os.path.join(base_dir, "cobertura_cuenca.shp")
    ds_c = drv_shp.CreateDataSource(clc_shp)
    lyr_c = ds_c.CreateLayer("clc", srs, ogr.wkbPolygon)
    lyr_c.CreateField(ogr.FieldDefn("COD_CLC", ogr.OFTString))
    lyr_c.CreateField(ogr.FieldDefn("CATEGORIA", ogr.OFTString))
    lyr_c.CreateField(ogr.FieldDefn("NOMBRE", ogr.OFTString))
    lyr_c.CreateField(ogr.FieldDefn("CN_VAL", ogr.OFTReal))
    boxes_clc = [
        ("3.1.1", "3.1.1. Bosque denso", 55.0, (x0 + 450, y0 + 2300, x0 + 5500, y0 + 4250)),
        ("2.3.1", "2.3.1. Pastos limpios", 61.0, (x0 + 450, y0 + 1200, x0 + 5500, y0 + 2300)),
        ("1.1.2", "1.1.2. Tejido urbano discontinuo", 85.0, (x0 + 450, y0 + 250, x0 + 5500, y0 + 1200)),
    ]
    for code, cat, cn_v, (bx1, by1, bx2, by2) in boxes_clc:
        r_b = ogr.Geometry(ogr.wkbLinearRing)
        for px, py in [(bx1, by1), (bx2, by1), (bx2, by2), (bx1, by2), (bx1, by1)]:
            r_b.AddPoint(px, py)
        pb = ogr.Geometry(ogr.wkbPolygon)
        pb.AddGeometry(r_b)
        inter = pb.Intersection(poly)
        fc = ogr.Feature(lyr_c.GetLayerDefn())
        fc.SetField("COD_CLC", code)
        fc.SetField("CATEGORIA", cat)
        fc.SetField("NOMBRE", cat)
        fc.SetField("CN_VAL", cn_v)
        fc.SetGeometry(inter)
        lyr_c.CreateFeature(fc)
    ds_c = None

    # 7. Coeficiente de escorrentía C (Suárez 2001) multi-Tr
    rc_shp = os.path.join(base_dir, "coeficiente_escorrentia_c.shp")
    ds_rc = drv_shp.CreateDataSource(rc_shp)
    lyr_rc = ds_rc.CreateLayer("runoff_c", srs, ogr.wkbPolygon)
    lyr_rc.CreateField(ogr.FieldDefn("PEND_CLASE", ogr.OFTString))
    for tr_v in (2, 10, 50, 100):
        lyr_rc.CreateField(ogr.FieldDefn(f"C_TR{tr_v}", ogr.OFTReal))
    boxes_rc = [
        (">7%", 0.34, 0.40, 0.47, 0.51, (x0 + 450, y0 + 2300, x0 + 5500, y0 + 4250)),
        (">7%", 0.37, 0.42, 0.49, 0.53, (x0 + 450, y0 + 1200, x0 + 5500, y0 + 2300)),
        ("No aplica", 0.75, 0.83, 0.92, 0.97, (x0 + 450, y0 + 250, x0 + 5500, y0 + 1200)),
    ]
    for slp_c, c2, c10, c50, c100, (bx1, by1, bx2, by2) in boxes_rc:
        r_b = ogr.Geometry(ogr.wkbLinearRing)
        for px, py in [(bx1, by1), (bx2, by1), (bx2, by2), (bx1, by2), (bx1, by1)]:
            r_b.AddPoint(px, py)
        pb = ogr.Geometry(ogr.wkbPolygon)
        pb.AddGeometry(r_b)
        inter = pb.Intersection(poly)
        frc = ogr.Feature(lyr_rc.GetLayerDefn())
        frc.SetField("PEND_CLASE", slp_c)
        frc.SetField("C_TR2", c2)
        frc.SetField("C_TR10", c10)
        frc.SetField("C_TR50", c50)
        frc.SetField("C_TR100", c100)
        frc.SetGeometry(inter)
        lyr_rc.CreateFeature(frc)
    ds_rc = None

    # 8. Estaciones IDEAM (3 activas + 1 descartada QC) + Thiessen + Isoyetas
    drv_gpkg = ogr.GetDriverByName("GPKG")
    st_final_gpkg = os.path.join(base_dir, "estaciones_influencia_final.gpkg")
    ds_sf = drv_gpkg.CreateDataSource(st_final_gpkg)
    lyr_sf = ds_sf.CreateLayer("estaciones", srs, ogr.wkbPoint)
    for fn_s, ftype in (("codigo", ogr.OFTString), ("nombre", ogr.OFTString), ("estado", ogr.OFTString), ("peso_pct", ogr.OFTReal)):
        lyr_sf.CreateField(ogr.FieldDefn(fn_s, ftype))
    stations_3 = [
        ("35030010", "Acacias", "Activa", 46.5, x0 + 1800, y0 + 1500),
        ("35030020", "Guamal", "Activa", 31.2, x0 + 4400, y0 + 1300),
        ("35030030", "La Loma", "Activa", 22.3, x0 + 3100, y0 + 3800),
    ]
    for code, name, est, w_pct, sx, sy in stations_3:
        fs = ogr.Feature(lyr_sf.GetLayerDefn())
        fs.SetField("codigo", code)
        fs.SetField("nombre", name)
        fs.SetField("estado", est)
        fs.SetField("peso_pct", w_pct)
        gpt = ogr.Geometry(ogr.wkbPoint)
        gpt.AddPoint(sx, sy)
        fs.SetGeometry(gpt)
        lyr_sf.CreateFeature(fs)
    ds_sf = None

    st_prelim_gpkg = os.path.join(base_dir, "estaciones_influencia.gpkg")
    ds_sp = drv_gpkg.CreateDataSource(st_prelim_gpkg)
    lyr_sp = ds_sp.CreateLayer("estaciones", srs, ogr.wkbPoint)
    for fn_s, ftype in (("codigo", ogr.OFTString), ("nombre", ogr.OFTString), ("estado", ogr.OFTString), ("peso_pct", ogr.OFTReal)):
        lyr_sp.CreateField(ogr.FieldDefn(fn_s, ftype))
    for code, name, est, w_pct, sx, sy in stations_3 + [("35010150", "Yaguarito", "Activa", 0.0, x0 + 5800, y0 + 3900)]:
        fs = ogr.Feature(lyr_sp.GetLayerDefn())
        fs.SetField("codigo", code)
        fs.SetField("nombre", name)
        fs.SetField("estado", est)
        fs.SetField("peso_pct", w_pct)
        gpt = ogr.Geometry(ogr.wkbPoint)
        gpt.AddPoint(sx, sy)
        fs.SetGeometry(gpt)
        lyr_sp.CreateFeature(fs)
    ds_sp = None

    # Estación única lejana (para probar inset N=1)
    st_single_gpkg = os.path.join(base_dir, "estacion_unica.gpkg")
    ds_s1 = drv_gpkg.CreateDataSource(st_single_gpkg)
    lyr_s1 = ds_s1.CreateLayer("estaciones", srs, ogr.wkbPoint)
    for fn_s, ftype in (("codigo", ogr.OFTString), ("nombre", ogr.OFTString), ("estado", ogr.OFTString), ("peso_pct", ogr.OFTReal)):
        lyr_s1.CreateField(ogr.FieldDefn(fn_s, ftype))
    fs1 = ogr.Feature(lyr_s1.GetLayerDefn())
    fs1.SetField("codigo", "26135040")
    fs1.SetField("nombre", "Apto La Nubia")
    fs1.SetField("estado", "Activa")
    fs1.SetField("peso_pct", 100.0)
    gpt1 = ogr.Geometry(ogr.wkbPoint)
    gpt1.AddPoint(x0 + 13500, y0 + 8500)
    fs1.SetGeometry(gpt1)
    lyr_s1.CreateFeature(fs1)
    ds_s1 = None

    # Thiessen 3 estaciones
    th_gpkg = os.path.join(base_dir, "thiessen_cuenca_final.gpkg")
    ds_th = drv_gpkg.CreateDataSource(th_gpkg)
    lyr_th = ds_th.CreateLayer("thiessen", srs, ogr.wkbPolygon)
    lyr_th.CreateField(ogr.FieldDefn("codigo", ogr.OFTString))
    lyr_th.CreateField(ogr.FieldDefn("peso_pct", ogr.OFTReal))
    th_boxes = [
        ("35030010", 46.5, (x0 + 450, y0 + 250, x0 + 3000, y0 + 2500)),
        ("35030020", 31.2, (x0 + 3000, y0 + 250, x0 + 5500, y0 + 2500)),
        ("35030030", 22.3, (x0 + 450, y0 + 2500, x0 + 5500, y0 + 4250)),
    ]
    for code, pct, (bx1, by1, bx2, by2) in th_boxes:
        r_b = ogr.Geometry(ogr.wkbLinearRing)
        for px, py in [(bx1, by1), (bx2, by1), (bx2, by2), (bx1, by2), (bx1, by1)]:
            r_b.AddPoint(px, py)
        pb = ogr.Geometry(ogr.wkbPolygon)
        pb.AddGeometry(r_b)
        inter = pb.Intersection(poly)
        fth = ogr.Feature(lyr_th.GetLayerDefn())
        fth.SetField("codigo", code)
        fth.SetField("peso_pct", pct)
        fth.SetGeometry(inter)
        lyr_th.CreateFeature(fth)
    ds_th = None

    # Isoyetas Tr=100 (ráster + curvas)
    iso_tif = os.path.join(base_dir, "isoyetas_P24h_Tr100.tif")
    ds_i = drv_tif.Create(iso_tif, nx, ny, 1, gdal.GDT_Float32)
    ds_i.SetGeoTransform((x0, w_m / nx, 0, y0 + h_m, 0, -h_m / ny))
    ds_i.SetProjection(srs.ExportToWkt())
    p24 = (155.0 + 35.0 * (xx / nx) + 18.0 * (1.0 - yy / ny)).astype(np.float32)
    ds_i.GetRasterBand(1).WriteArray(p24)
    ds_i = None

    iso_gpkg = os.path.join(base_dir, "isoyetas_P24h_Tr100.gpkg")
    ds_ic = drv_gpkg.CreateDataSource(iso_gpkg)
    lyr_ic = ds_ic.CreateLayer("isoyetas", srs, ogr.wkbLineString)
    lyr_ic.CreateField(ogr.FieldDefn("P_mm", ogr.OFTReal))
    for k, p_val in enumerate((170.0, 180.0, 190.0, 200.0)):
        ln = ogr.Geometry(ogr.wkbLineString)
        ln.AddPoint(x0 + 1200 + k * 950, y0 + 500)
        ln.AddPoint(x0 + 1500 + k * 950, y0 + 3900)
        fic = ogr.Feature(lyr_ic.GetLayerDefn())
        fic.SetField("P_mm", p_val)
        fic.SetGeometry(ln)
        lyr_ic.CreateFeature(fic)
    ds_ic = None

    return {
        "basin_name": "Cuenca Prueba Acacias",
        "slug": "cuenca_prueba",
        "watershed_shp": ws_shp,
        "pour_shp": pour_shp,
        "relief_tif": relief_tif,
        "slope_clipped_tif": slope_tif,
        "drainage_clipped_shp": net_shp,
        "main_channel_shp": mc_shp,
        "land_cover_shp": clc_shp,
        "runoff_c_shp": rc_shp,
        "stations_final_gpkg": st_final_gpkg,
        "stations_gpkg": st_prelim_gpkg,
        "stations_single_gpkg": st_single_gpkg,
        "thiessen_final_gpkg": th_gpkg,
        "isohyets_tr100_tif": iso_tif,
        "isohyets_tr100_gpkg": iso_gpkg,
        "rational_outlet_shp": pour_shp,
    }


class TestSprint9ReportMaps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="ht_sprint9_")
        cls.ctx = _create_synthetic_study(cls._tmpdir.name)

    @classmethod
    def tearDownClass(cls):
        import gc
        gc.collect()
        try:
            cls._tmpdir.cleanup()
        except OSError:
            pass

    def test_01_style_prefs_and_preview_pixmaps(self):
        from hydro_torrens.core.report_maps import (
            MAP_STYLE_ACADEMICO,
            MAP_STYLE_CONSULTORIA,
            MAP_STYLE_NORMATIVO,
            MAP_STYLE_ORDER,
            get_saved_map_prefs,
            save_map_prefs,
        )
        from hydro_torrens.gui.map_style_dialog import (
            _render_style_preview_pixmap,
            format_map_style_button_label,
        )

        orig = get_saved_map_prefs()
        try:
            save_map_prefs(MAP_STYLE_ACADEMICO, export_400dpi=False, include_maps=True)
            cur = get_saved_map_prefs()
            self.assertEqual(cur["style"], MAP_STYLE_ACADEMICO)
            self.assertFalse(cur["export_400dpi"])
            self.assertIn("Académico Q1", format_map_style_button_label(cur))
        finally:
            save_map_prefs(orig["style"], orig["export_400dpi"], orig["include_maps"])

        for key in MAP_STYLE_ORDER:
            pm = _render_style_preview_pixmap(key)
            self.assertFalse(pm.isNull(), f"Preview QPixmap nulo para estilo {key}")
            self.assertGreaterEqual(pm.width(), 200)
            self.assertGreaterEqual(pm.height(), 120)

    def test_02_all_8_maps_and_400dpi_plates_consultoria(self):
        from hydro_torrens.core.report_maps import (
            MAP_STYLE_CONSULTORIA,
            ReportMapGenerator,
        )

        plates_dir = os.path.join(self._tmpdir.name, "plates_consultoria")

        # 1. Morfometría (Mapa 1A + 1B)
        morph_res = {
            "basic": {"area_km2": 18.42, "perimeter_km": 17.85, "elevation_min_m": 540.0, "elevation_max_m": 1620.0},
            "relief": {"mean_slope_percent": 22.4},
        }
        m_maps = ReportMapGenerator.build_morphometrics_maps(
            self.ctx, morph_res, style_key=MAP_STYLE_CONSULTORIA, plates_dir=plates_dir, export_400dpi=True
        )
        self.assertIn("relief_network", m_maps)
        self.assertIn("slope", m_maps)
        for k in ("relief_network", "slope"):
            self.assertGreater(len(base64.b64decode(m_maps[k]["b64"])), 15000)
            self.assertTrue(os.path.isfile(m_maps[k]["png_400"]))
            self.assertTrue(os.path.isfile(m_maps[k]["pdf"]))

        # 2. Cobertura CLC (Mapa 2A + 2B CN + 2C Coef C multi-Tr)
        lc_meta = {
            "source_label": "Híbrido 10 m + OSM",
            "cn_summary": {"enabled": True, "hsg": "B", "cn_amc1": 46.0, "cn_amc2": 65.4, "cn_amc3": 81.2, "retention_s_mm": 134.4},
            "runoff_c_summary": {
                "enabled": True,
                "weighted_c_by_tr": {"2": 0.452, "10": 0.514, "50": 0.592, "100": 0.635},
                "breakdown": [
                    {"suarez_label": "Bosque", "slope_class": ">7%", "c_by_tr": {"2": 0.34, "10": 0.40, "100": 0.51}},
                    {"suarez_label": "Concretos y techos", "slope_class": "No aplica", "c_by_tr": {"2": 0.75, "10": 0.83, "100": 0.97}},
                ],
            },
        }
        lc_maps = ReportMapGenerator.build_land_cover_maps(
            self.ctx, lc_meta, style_key=MAP_STYLE_CONSULTORIA, plates_dir=plates_dir, export_400dpi=True
        )
        self.assertIn("clc", lc_maps)
        self.assertIn("cn", lc_maps)
        self.assertIn("runoff_c", lc_maps)

        # 3. Hidrología IDEAM N=3 + descartada QC + Isoyetas (Mapa 3A + 3B)
        st_payload_3 = {
            "stations": [
                {"code": "35030010", "name": "Acacias", "included": True, "thiessen_weight_pct": 46.5},
                {"code": "35030020", "name": "Guamal", "included": True, "thiessen_weight_pct": 31.2},
                {"code": "35030030", "name": "La Loma", "included": True, "thiessen_weight_pct": 22.3},
            ],
            "qc_depuration": {"rejected_details": [{"code": "35010150", "station_name": "Yaguarito"}]},
        }
        h_maps = ReportMapGenerator.build_hydrology_maps(
            self.ctx, st_payload_3, freq_payload={}, style_key=MAP_STYLE_CONSULTORIA, plates_dir=plates_dir, export_400dpi=True
        )
        self.assertIn("stations_thiessen", h_maps)
        self.assertIn("isohyets", h_maps)
        self.assertEqual(h_maps["stations_thiessen"]["n_active"], 3)

        # 4. Caudales de Diseño (Mapa 4A)
        rat_res = {
            "area_km2": 18.42,
            "tc_min": 68.5,
            "q_by_tr_primary": {"10": 42.5, "50": 71.2, "100": 88.4},
            "unit_hydrographs": {
                "selection": {
                    "recommended_method_short": "HU Clark (MDE)",
                    "selected_q_by_tr": {"10": 39.8, "50": 68.1, "100": 84.6},
                }
            },
        }
        r_maps = ReportMapGenerator.build_rational_maps(
            self.ctx, rat_res, style_key=MAP_STYLE_CONSULTORIA, plates_dir=plates_dir, export_400dpi=True
        )
        self.assertIn("design_synthesis", r_maps)

    def test_03_single_station_distant_inset_and_other_styles(self):
        from hydro_torrens.core.report_maps import (
            MAP_STYLE_ACADEMICO,
            MAP_STYLE_NORMATIVO,
            ReportMapGenerator,
        )

        # Modo N=1 estación lejana con inset automático
        ctx_single = dict(self.ctx)
        ctx_single["stations_final_gpkg"] = self.ctx["stations_single_gpkg"]
        ctx_single["thiessen_final_gpkg"] = None
        ctx_single["thiessen_gpkg"] = None
        st_payload_1 = {
            "single_station_mode": True,
            "stations": [
                {"code": "26135040", "name": "Apto La Nubia", "included": True, "thiessen_weight_pct": 100.0}
            ],
        }
        h1_maps = ReportMapGenerator.build_hydrology_maps(
            ctx_single, st_payload_1, freq_payload={}, style_key=MAP_STYLE_ACADEMICO, export_400dpi=False
        )
        self.assertIn("stations_thiessen", h1_maps)
        self.assertNotIn("isohyets", h1_maps)
        self.assertEqual(h1_maps["stations_thiessen"]["n_active"], 1)

        # Estilo Normativo IGAC/ANLA en Morfometría
        m_norm = ReportMapGenerator.build_morphometrics_maps(
            self.ctx,
            {"basic": {"area_km2": 18.42, "perimeter_km": 17.85, "elevation_min_m": 540, "elevation_max_m": 1620},
             "relief": {"mean_slope_percent": 22.4}},
            style_key=MAP_STYLE_NORMATIVO,
            export_400dpi=False,
        )
        self.assertIn("relief_network", m_norm)
        self.assertEqual(m_norm["relief_network"]["style"], MAP_STYLE_NORMATIVO)

    def test_04_html_reports_embed_maps_and_lightbox(self):
        from hydro_torrens.core.report_math import render_map_plate_html
        from hydro_torrens.core.morphometrics_report import MorphometricsReportBuilder
        from hydro_torrens.core.land_cover_report import LandCoverReportBuilder
        from hydro_torrens.core.hydrology_report import HydrologyReportBuilder
        from hydro_torrens.core.rational_report import RationalReportBuilder

        dummy_plate = {
            "b64": base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii"),
            "title": "Mapa de prueba",
            "plate_code": "Mapa 1A",
            "scale": "1:25 000",
            "crs": "EPSG:9377",
            "style": "consultoria",
            "caption": "Mapa 1A. Prueba de inserción con P24h y C(Tr).",
        }
        frag = render_map_plate_html(dummy_plate)
        self.assertIn("map-plate-card", frag)
        self.assertIn("<i>P</i><sub>24h</sub>", frag)
        self.assertIn("<i>C</i>(<i>T</i><sub>r</sub>)", frag)

        # Verificar que MorphometricsReportBuilder inserta el mapa + lightbox
        html_m = MorphometricsReportBuilder.render_html(
            {"basic": {"area_km2": 10.0}, "relief": {}, "shape": {}, "network": {}, "main_channel": {}, "time_of_concentration": {}},
            basin_name="Cuenca Test",
            map_figures={"relief_network": dummy_plate},
        )
        self.assertIn("ht-lightbox", html_m)
        self.assertIn("Mapa 1A", html_m)

        # Verificar compatibilidad hacia atrás sin map_figures (sin lightbox innecesario)
        html_no_map = MorphometricsReportBuilder.render_html(
            {"basic": {"area_km2": 10.0}, "relief": {}, "shape": {}, "network": {}, "main_channel": {}, "time_of_concentration": {}},
            basin_name="Cuenca Test",
        )
        self.assertNotIn('id="ht-lightbox"', html_no_map)

        # Verificar LandCoverReportBuilder + HydrologyReportBuilder + RationalReportBuilder
        html_lc = LandCoverReportBuilder.render_html(
            basin_name="Cuenca Test",
            stats=[{"code": "3.1.1", "name": "Bosque denso", "area_km2": 10.0, "percent": 100.0}],
            map_figures={"clc": dummy_plate},
        )
        self.assertIn("ht-lightbox", html_lc)

        html_hy = HydrologyReportBuilder.render_html(
            basin_name="Cuenca Test",
            map_figures={"stations_thiessen": dummy_plate},
        )
        self.assertIn("ht-lightbox", html_hy)

        html_ra = RationalReportBuilder.render_html(
            {
                "area_km2": 1.2, "area_ha": 120.0, "tc_min": 25.0, "tc_note": "",
                "primary_method_label": "Campos/Bell", "primary_eval_mode": "IDF",
                "primary_rows": [], "secondary_rows": [], "q_by_tr_primary": {"10": 5.0, "100": 9.0},
                "c_by_tr": {"10": 0.5, "100": 0.6}, "domain_check": {"label": "Microcuenca"},
            },
            basin_name="Cuenca Test",
            map_figures={"design_synthesis": dummy_plate},
        )
        self.assertIn("ht-lightbox", html_ra)


if __name__ == "__main__":
    unittest.main(verbosity=2)
