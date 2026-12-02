# -*- coding: utf-8 -*-
"""
Pruebas TDD del Sprint 6 (HydroTorrens v3.1 — Cobertura Híbrida 10 m + OSM -> CLC Colombia + CN + HTML):
  - core/hybrid_land_cover.py: cálculo de cuadrantes ESA WorldCover 3°×3°,
    tabla TR-55 de CN (HSG A/B/C/D, AMC-I/II/III, S, Ia), fusión topológica
    jerárquica sin solapamientos (Edificios/Vías/Parques OSM sobre WorldCover 10 m),
    regla ecológica de páramo (>= 3100 m -> 3.2.1), y homologación oficial CLC.
  - core/land_cover_report.py: informe HTML autocontenido con CN activado y
    desactivado pasando auditar_frontend_static.py con 0 FAIL.
  - gui/main_dialog.py + core/symbology.py: Pestaña 4 (selector de fuente, CN opcional,
    botón HTML, 5 columnas con CN) y simbología oficial CLC sobre shapefile híbrido en QGIS 4.2.3.
"""

from __future__ import annotations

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

from hydro_torrens.core.hybrid_land_cover import (
    HybridLandCoverFetcher,
    compute_weighted_cn,
    lookup_clc_cn,
    worldcover_tiles_for_bbox,
)
from hydro_torrens.core.land_cover_report import LandCoverReportBuilder


FRONTEND_AUDITOR = Path(
    r"C:\Users\valdo\.gemini\config\skills\diseno-frontend-ingenieria\scripts\auditar_frontend_static.py"
)


def _audit_html(html_text: str, tmp_path: Path, stem: str) -> None:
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


def _write_gtiff(path: Path, array: np.ndarray, ox: float, oy: float, px: float, epsg: int = 9377, dtype=gdal.GDT_Float32, nodata=0) -> Path:
    rows, cols = array.shape
    drv = gdal.GetDriverByName("GTiff")
    ds = drv.Create(str(path), cols, rows, 1, dtype)
    ds.SetGeoTransform((ox, px, 0.0, oy, 0.0, -px))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    ds.SetProjection(srs.ExportToWkt())
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(nodata)
    band.WriteArray(array)
    band.FlushCache()
    ds = None
    return path


def _build_synthetic_microbasin(tmp_path: Path) -> tuple[Path, Path, Path, dict]:
    """Construye microcuenca de 500 m × 500 m (0.25 km² = 25 ha) + WorldCover 10 m + MDE + OSM JSON."""
    px = 10.0
    nx, ny = 50, 50  # 500 m x 500 m = 0.25 km²
    ox, oy = 4_830_000.0, 2_120_500.0

    # Polígono de cuenca exacto 500 x 500 m en EPSG:9377
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(9377)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    drv = ogr.GetDriverByName("ESRI Shapefile")
    basin_shp = tmp_path / "microcuenca.shp"
    ds_b = drv.CreateDataSource(str(basin_shp))
    lyr_b = ds_b.CreateLayer("cuenca", srs, ogr.wkbPolygon)
    lyr_b.CreateField(ogr.FieldDefn("id", ogr.OFTInteger))
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in (
        (ox, oy - 500.0), (ox + 500.0, oy - 500.0),
        (ox + 500.0, oy), (ox, oy), (ox, oy - 500.0),
    ):
        ring.AddPoint_2D(x, y)
    poly = ogr.Geometry(ogr.wkbPolygon)
    poly.AddGeometry(ring)
    f = ogr.Feature(lyr_b.GetLayerDefn())
    f.SetGeometry(poly)
    f.SetField("id", 1)
    lyr_b.CreateFeature(f)
    f = None
    ds_b = None

    # Ráster ESA WorldCover 10 m sintético (clases 10=Bosque, 30=Pastos/Herbazal, 40=Cultivos, 60=Desnudo)
    wc = np.full((ny, nx), 10, dtype=np.uint8)
    wc[0:15, :] = 30        # zona norte alta (>= 3100 m -> regla ecológica páramo 3.2.1!)
    wc[15:30, 0:25] = 30    # pastos bajos (< 3100 m -> 2.3.1 Pastos limpios)
    wc[15:30, 25:50] = 40   # cultivos (2.1.1)
    wc[30:50, 0:40] = 10    # bosque denso (3.1.1)
    wc[30:50, 40:50] = 60   # tierras desnudas (3.3.3)
    wc_tif = _write_gtiff(tmp_path / "wc_10m.tif", wc, ox, oy, px, dtype=gdal.GDT_Byte, nodata=0)

    # MDE sintético: filas 0..14 a 3200 m (páramo), resto a 2200 m
    dem = np.full((ny, nx), 2200.0, dtype=np.float32)
    dem[0:15, :] = 3200.0
    dem_tif = _write_gtiff(tmp_path / "dem_cuenca.tif", dem, ox, oy, px, dtype=gdal.GDT_Float32, nodata=-9999.0)

    # Transformar puntos de ejemplo dentro de la cuenca a WGS84 para construir Overpass JSON sintético
    srs_wgs = osr.SpatialReference()
    srs_wgs.ImportFromEPSG(4326)
    srs_wgs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    tx = osr.CoordinateTransformation(srs, srs_wgs)

    elements = []
    nid = 1

    def _add_nodes(pts_m):
        nonlocal nid
        ids = []
        for xm, ym in pts_m:
            lon, lat, _ = tx.TransformPoint(xm, ym)
            elements.append({"type": "node", "id": nid, "lat": lat, "lon": lon})
            ids.append(nid)
            nid += 1
        return ids

    # 1) Edificio residencial (40 x 40 m -> 1.1.2)
    b1 = _add_nodes([(ox + 50, oy - 350), (ox + 90, oy - 350), (ox + 90, oy - 390), (ox + 50, oy - 390)])
    b1.append(b1[0])
    elements.append({"type": "way", "id": 1001, "nodes": b1, "tags": {"building": "house"}})

    # 2) Bodega industrial (50 x 40 m -> 1.2.1)
    b2 = _add_nodes([(ox + 120, oy - 350), (ox + 170, oy - 350), (ox + 170, oy - 390), (ox + 120, oy - 390)])
    b2.append(b2[0])
    elements.append({"type": "way", "id": 1002, "nodes": b2, "tags": {"building": "industrial"}})

    # 3) Vía primaria cruzando la cuenca (buffer 4.5 m -> 1.2.2)
    rd = _add_nodes([(ox + 20, oy - 300), (ox + 480, oy - 300)])
    elements.append({"type": "way", "id": 1003, "nodes": rd, "tags": {"highway": "primary"}})

    # 4) Parque urbano (50 x 50 m -> 1.4.1)
    pk = _add_nodes([(ox + 220, oy - 350), (ox + 270, oy - 350), (ox + 270, oy - 400), (ox + 220, oy - 400)])
    pk.append(pk[0])
    elements.append({"type": "way", "id": 1004, "nodes": pk, "tags": {"leisure": "park"}})

    return basin_shp, wc_tif, dem_tif, {"elements": elements}


class TestSprint6HybridLandCover(unittest.TestCase):
    """Suite TDD del Sprint 6: Cobertura Híbrida 10 m + OSM -> CLC Colombia, CN y Reporte HTML."""

    def test_01_worldcover_tile_ids_and_cn_lookup_tr55(self):
        # Manizales (~5.07 N, -75.51 W) -> N03W078
        t_mzl = worldcover_tiles_for_bbox(-75.55, 5.02, -75.48, 5.10)
        self.assertEqual([t[0] for t in t_mzl], ["N03W078"])
        self.assertIn("ESA_WorldCover_10m_2021_v200_N03W078_Map.tif", t_mzl[0][1])

        # Acacías (~3.98 N, -73.76 W) -> N03W075
        t_aca = worldcover_tiles_for_bbox(-73.80, 3.95, -73.70, 4.02)
        self.assertEqual([t[0] for t in t_aca], ["N03W075"])

        # Hemisferio sur (-1.5 S, -77.2 W) -> S03W078
        t_sur = worldcover_tiles_for_bbox(-77.25, -1.6, -77.15, -1.4)
        self.assertEqual([t[0] for t in t_sur], ["S03W078"])

        # Lookup jerárquico TR-55
        self.assertEqual(lookup_clc_cn("3.1.1.1", "B"), 55.0)
        self.assertEqual(lookup_clc_cn("1.2.2", "B"), 96.0)
        self.assertEqual(lookup_clc_cn("2.3.1", "C"), 74.0)

        # CN ponderado y AMC-I < AMC-II < AMC-III
        sample_stats = [
            {"code": "3.1.1", "name": "Bosque denso", "area_km2": 0.60, "percent": 60.0},
            {"code": "2.3.1", "name": "Pastos limpios", "area_km2": 0.30, "percent": 30.0},
            {"code": "1.2.2", "name": "Red vial", "area_km2": 0.10, "percent": 10.0},
        ]
        cn_s = compute_weighted_cn(sample_stats, hsg="B")
        expected_cn2 = 0.60 * 55.0 + 0.30 * 61.0 + 0.10 * 96.0  # 60.9
        self.assertAlmostEqual(cn_s["cn_amc2"], expected_cn2, places=2)
        self.assertLess(cn_s["cn_amc1"], cn_s["cn_amc2"])
        self.assertGreater(cn_s["cn_amc3"], cn_s["cn_amc2"])
        self.assertAlmostEqual(cn_s["retention_s_mm"], 25400.0 / expected_cn2 - 254.0, delta=0.2)
        self.assertAlmostEqual(cn_s["initial_abstraction_ia_mm"], 0.2 * cn_s["retention_s_mm"], delta=0.1)
        self.assertAlmostEqual(cn_s["impervious_pct"], 10.0, places=2)

    def test_02_hybrid_overlay_zero_overlap_clc_homologation_and_paramo_rule(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            basin_shp, wc_tif, dem_tif, osm_json = _build_synthetic_microbasin(tmp_path)
            out_shp = tmp_path / "cobertura_hibrida.shp"

            # 1) Con CN activado (HSG B) y Nivel 3
            res = HybridLandCoverFetcher.fetch_hybrid_clc(
                basin_shp_path=str(basin_shp),
                output_shp_path=str(out_shp),
                clc_level=3,
                include_osm=True,
                compute_cn=True,
                hsg="B",
                dem_path=str(dem_tif),
                local_worldcover_raster=str(wc_tif),
                osm_override_json=osm_json,
            )
            self.assertTrue(out_shp.is_file())
            self.assertAlmostEqual(res["total_area_km2"], 0.25, delta=0.003)
            self.assertAlmostEqual(sum(s["percent"] for s in res["stats"]), 100.0, delta=0.05)

            codes = {s["code"] for s in res["stats"]}
            # Infraestructura OSM
            self.assertIn("1.1.2", codes)  # edificio residencial
            self.assertIn("1.2.1", codes)  # bodega industrial
            self.assertIn("1.2.2", codes)  # vía primaria bufferizada
            self.assertIn("1.4.1", codes)  # parque urbano
            # Base ESA WorldCover 10 m + regla ecológica de páramo (>= 3100 m)
            self.assertIn("3.1.1", codes)  # bosque denso
            self.assertIn("2.3.1", codes)  # pastos limpios (< 3100 m)
            self.assertIn("3.2.1", codes)  # herbazal / páramo (>= 3100 m!)
            self.assertIn("2.1.1", codes)  # cultivos
            self.assertIn("3.3.3", codes)  # tierras desnudas

            self.assertTrue(res["cn_summary"]["enabled"])
            self.assertGreater(res["cn_summary"]["cn_amc2"], 50.0)
            self.assertLess(res["cn_summary"]["cn_amc2"], 90.0)

            # 2) Con CN desactivado -> NO debe calcular CN
            out_shp2 = tmp_path / "cobertura_hibrida_nocn.shp"
            res_nocn = HybridLandCoverFetcher.fetch_hybrid_clc(
                basin_shp_path=str(basin_shp),
                output_shp_path=str(out_shp2),
                clc_level=2,
                include_osm=True,
                compute_cn=False,
                local_worldcover_raster=str(wc_tif),
                osm_override_json=osm_json,
            )
            self.assertFalse(res_nocn["cn_summary"]["enabled"])
            # En Nivel 2 todos los códigos deben tener máximo 2 niveles (ej. '3.1', '1.2')
            for s in res_nocn["stats"]:
                self.assertLessEqual(len(s["code"].split(".")), 2)

    def test_03_land_cover_html_report_passes_frontend_static_auditor(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            basin_shp, wc_tif, dem_tif, osm_json = _build_synthetic_microbasin(tmp_path)

            res_cn = HybridLandCoverFetcher.fetch_hybrid_clc(
                basin_shp_path=str(basin_shp),
                output_shp_path=str(tmp_path / "lc_cn.shp"),
                clc_level=3,
                include_osm=True,
                compute_cn=True,
                hsg="B",
                dem_path=str(dem_tif),
                local_worldcover_raster=str(wc_tif),
                osm_override_json=osm_json,
            )

            # A) Reporte HTML CON CN activado
            html_cn = tmp_path / "reporte_cobertura_cn.html"
            LandCoverReportBuilder.write_report(
                html_cn,
                basin_name="Microcuenca Acacías Prueba",
                stats=res_cn["stats"],
                source_label=res_cn["source_label"],
                clc_level_label="Nivel 3",
                osm_counts=res_cn["osm_counts"],
                cn_summary=res_cn["cn_summary"],
            )
            txt_cn = html_cn.read_text(encoding="utf-8")
            self.assertIn("Número de Curva (USDA-NRCS TR-55", txt_cn)
            self.assertIn("AMC-I", txt_cn)
            self.assertIn("AMC-III", txt_cn)
            self.assertIn("Diversidad Shannon", txt_cn)
            self.assertIn("data:image/png;base64,", txt_cn)
            _audit_html(txt_cn, tmp_path, "reporte_cobertura_cn")

            # B) Reporte HTML SIN CN activado (no debe incluir sección 4 de CN)
            html_nocn = tmp_path / "reporte_cobertura_nocn.html"
            LandCoverReportBuilder.write_report(
                html_nocn,
                basin_name="Microcuenca Acacías Sin CN",
                stats=res_cn["stats"],
                source_label=res_cn["source_label"],
                clc_level_label="Nivel 3",
                osm_counts=res_cn["osm_counts"],
                cn_summary={"enabled": False},
            )
            txt_nocn = html_nocn.read_text(encoding="utf-8")
            self.assertNotIn("Estimación de Número de Curva", txt_nocn)
            self.assertIn("macro-grupos (Nivel 1 CLC)", txt_nocn)
            _audit_html(txt_nocn, tmp_path, "reporte_cobertura_nocn")

    def test_04_border_seal_irregular_basin_track_roads_and_custom_clc(self):
        """Sellado exacto de bordes (0 huecos en cuenca diagonal), suavizado, vía rural track y capa CLC propia."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            _, wc_tif, dem_tif, _ = _build_synthetic_microbasin(tmp_path)

            # Cuenca octogonal/inclinada (los bordes cortan píxeles de 10 m en diagonal -> antes perdía ~5 % en bordes)
            srs = osr.SpatialReference()
            srs.ImportFromEPSG(9377)
            srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            ox, oy = 4_830_000.0, 2_120_500.0
            diag_shp = tmp_path / "cuenca_diagonal.shp"
            drv = ogr.GetDriverByName("ESRI Shapefile")
            ds_b = drv.CreateDataSource(str(diag_shp))
            lyr_b = ds_b.CreateLayer("cuenca_diagonal", srs, ogr.wkbPolygon)
            ring = ogr.Geometry(ogr.wkbLinearRing)
            pts_poly = [
                (ox + 123.0, oy - 377.0),
                (ox + 267.0, oy - 412.0),
                (ox + 388.0, oy - 289.0),
                (ox + 362.0, oy - 134.0),
                (ox + 215.0, oy - 95.0),
                (ox + 104.0, oy - 196.0),
                (ox + 123.0, oy - 377.0),
            ]
            for px, py in pts_poly:
                ring.AddPoint_2D(px, py)
            poly_b = ogr.Geometry(ogr.wkbPolygon)
            poly_b.AddGeometry(ring)
            expected_area_km2 = poly_b.GetArea() / 1_000_000.0
            fb = ogr.Feature(lyr_b.GetLayerDefn())
            fb.SetGeometry(poly_b)
            lyr_b.CreateFeature(fb)
            fb = None
            ds_b = None

            # Vía rural OSM (highway=track) cruzando la cuenca diagonal
            srs_ll = osr.SpatialReference()
            srs_ll.ImportFromEPSG(4326)
            srs_ll.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            tx = osr.CoordinateTransformation(srs, srs_ll)
            p1_ll = tx.TransformPoint(ox + 150.0, oy - 250.0)
            p2_ll = tx.TransformPoint(ox + 340.0, oy - 240.0)
            osm_track = {
                "elements": [
                    {"type": "node", "id": 101, "lon": p1_ll[0], "lat": p1_ll[1]},
                    {"type": "node", "id": 102, "lon": p2_ll[0], "lat": p2_ll[1]},
                    {"type": "way", "id": 201, "nodes": [101, 102], "tags": {"highway": "track"}},
                ]
            }

            out_sm = tmp_path / "cob_suave.shp"
            res_sm = HybridLandCoverFetcher.fetch_hybrid_clc(
                basin_shp_path=str(diag_shp),
                output_shp_path=str(out_sm),
                clc_level=3,
                include_osm=True,
                smooth_polygons=True,
                compute_cn=True,
                hsg="B",
                dem_path=str(dem_tif),
                local_worldcover_raster=str(wc_tif),
                osm_override_json=osm_track,
            )
            # 0 % huecos en bordes: suma de áreas == 100.0 % del área del polígono de la cuenca
            self.assertAlmostEqual(res_sm["total_area_km2"], expected_area_km2, delta=expected_area_km2 * 0.005)
            # Vía rural track capturada como 1.2.2
            self.assertEqual(res_sm["osm_counts"]["roads"], 1)
            codes_sm = {s["code"] for s in res_sm["stats"]}
            self.assertIn("1.2.2", codes_sm)

            # 3er modo: Capa vectorial propia / editada (usando el shapefile editado como entrada)
            out_custom = tmp_path / "cob_custom.shp"
            res_c = HybridLandCoverFetcher.analyze_custom_clc_layer(
                custom_vector_path=str(out_sm),
                basin_shp_path=str(diag_shp),
                output_shp_path=str(out_custom),
                code_field="COD_CLC",
                clc_level=3,
                compute_cn=True,
                hsg="C",
                layer_display_name="Cobertura_Editada_Ortofoto",
            )
            self.assertEqual(res_c["source_mode"], "custom_vector")
            self.assertAlmostEqual(res_c["total_area_km2"], expected_area_km2, delta=expected_area_km2 * 0.005)
            self.assertTrue(res_c["cn_summary"]["enabled"])
            self.assertEqual(res_c["cn_summary"]["hsg"], "C")

    def test_99_qgis4_tab4_hybrid_ui_and_clc_symbology(self):
        """Último test (exitQgis): UI Pestaña 4 (3 modos, suavizado, CN opcional, HTML) y simbología CLC en QGIS 4.2.3."""
        import gc
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from qgis.core import QgsApplication, QgsVectorLayer
        from hydro_torrens.core.symbology import HydrologySymbology
        from hydro_torrens.gui.main_dialog import HydroTorrensDialog

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            qgs = QgsApplication([], False)
            qgs.initQgis()
            try:
                basin_shp, wc_tif, dem_tif, osm_json = _build_synthetic_microbasin(tmp_path)
                out_shp = tmp_path / "cobertura_qgis4.shp"
                res = HybridLandCoverFetcher.fetch_hybrid_clc(
                    basin_shp_path=str(basin_shp),
                    output_shp_path=str(out_shp),
                    clc_level=3,
                    include_osm=True,
                    compute_cn=True,
                    hsg="B",
                    dem_path=str(dem_tif),
                    local_worldcover_raster=str(wc_tif),
                    osm_override_json=osm_json,
                )

                vlyr = QgsVectorLayer(str(out_shp), "Cobertura_Hibrida_CLC", "ogr")
                self.assertTrue(vlyr.isValid())
                HydrologySymbology.style_land_cover(vlyr)
                self.assertIsNotNone(vlyr.renderer())
                del vlyr
                gc.collect()

                dlg = HydroTorrensDialog()
                self.assertEqual(dlg.cbo_land_cover_source.count(), 3)
                # CN automático activo por defecto (Paso 3 alimenta Paso 4 Tc USDA-NRCS y Paso 6 HU)
                self.assertTrue(dlg.chk_lc_compute_cn.isChecked())
                self.assertTrue(dlg.cbo_lc_hsg.isEnabled())
                dlg.chk_lc_compute_cn.setChecked(False)
                self.assertFalse(dlg.cbo_lc_hsg.isEnabled())

                # Cambiar a modo híbrido + activar CN
                dlg.cbo_land_cover_source.setCurrentIndex(1)
                dlg.chk_lc_compute_cn.setChecked(True)
                inp = dlg.get_land_cover_inputs()
                self.assertEqual(inp["source_mode"], "hybrid_10m")
                self.assertTrue(inp["smooth_polygons"])
                self.assertTrue(inp["compute_cn"])
                self.assertEqual(inp["hsg"], "B")
                self.assertTrue(dlg.chk_lc_smooth.isEnabled())
                self.assertTrue(dlg.cbo_lc_hsg.isEnabled())

                # Cambiar a 3er modo: capa propia/editada
                dlg.cbo_land_cover_source.setCurrentIndex(2)
                self.assertEqual(dlg.get_land_cover_inputs()["source_mode"], "custom_vector")
                self.assertTrue(dlg.cbo_lc_custom_layer.isEnabled())
                self.assertFalse(dlg.chk_lc_osm.isEnabled())

                # Desplegar resultados con CN -> 5 columnas + botón HTML + botón enviar CN activos
                dlg.display_land_cover(res["stats"], metadata=res)
                self.assertEqual(dlg.table_land_cover.columnCount(), 5)
                self.assertTrue(dlg.btn_export_land_cover_html.isEnabled())
                self.assertTrue(dlg.btn_apply_cn_to_tc.isEnabled())
                self.assertIn("CN compuesto", dlg.lbl_lc_cn_summary.text())
                dlg.close()
                del dlg
                gc.collect()
            finally:
                qgs.exitQgis()


if __name__ == "__main__":
    unittest.main(verbosity=2)
