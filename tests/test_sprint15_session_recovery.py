# -*- coding: utf-8 -*-
"""
Pruebas TDD del Sprint 15 de HydroTorrens (PyQGIS 4.2.3 / Qt6):
  - core/study_state.py: find_manifest_upwards() y detect_progress() sobre
    estudios en distintas etapas (solo Red, hasta Cuenca, hasta Paso 5, completo).
  - gui/basin_bar.py: píldoras de progreso de los 6 pasos, botón Abrir estudio…
    y señal step_jump_requested en QGIS 4.2.3 / Qt6.

Ejecutar con:
  C:\\OSGeo4W\\bin\\python-qgis.bat -m unittest tests/test_sprint15_session_recovery.py -v
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR.parent))

from hydro_torrens.core.study_state import StudyState


class TestSprint15SessionRecovery(unittest.TestCase):
    """Valida auto-descubrimiento de estudio y detección real de progreso (Pasos 1–6)."""

    def test_01_find_manifest_upwards_and_detect_progress_stages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "estudio_aqua7"
            red_dir = root / "red"
            red_dir.mkdir(parents=True)
            filled = red_dir / "dem_filled.tif"
            segs = red_dir / "red_drenaje.shp"
            filled.write_bytes(b"DEM")
            segs.write_bytes(b"SHP")

            st = StudyState(str(root))
            st.data["dem_name"] = "AQUA7"
            st.set_network({"filled_dem": str(filled), "segments": str(segs)})
            st.save()

            # Etapa 1: solo Paso 1 completo -> siguiente Paso 2 (tab 1)
            p1 = st.detect_progress()
            self.assertEqual(p1["completed_steps"], [1])
            self.assertEqual(p1["next_step"], 2)
            self.assertEqual(p1["next_tab_index"], 1)

            # Crear cuenca (Paso 2) y verificar descubrimiento subiendo desde cuencas/<slug>/cuenca_delimitada.shp
            slug = st.add_basin("Cuenca Aqua7")
            bdir = Path(st.basin_dir(slug, create=True))
            wshp = bdir / "cuenca_delimitada.shp"
            wshp.write_bytes(b"BASIN")
            st.update_basin(slug, watershed_shp=st.rel(str(wshp)))
            st.save()

            found = StudyState.find_manifest_upwards(str(wshp), max_levels=3)
            self.assertEqual(os.path.normpath(found), os.path.normpath(str(root)))

            p2 = st.detect_progress()
            self.assertEqual(p2["completed_steps"], [1, 2])
            self.assertEqual(p2["next_step"], 3)

            # Simular Pasos 3, 4 y 5 completos -> debe saltar directo a Paso 6 (tab 5)
            st.save_results(slug, "land_cover", {"stats": [{"code": "3.1.1", "area_km2": 5.0}]})
            st.save_results(slug, "morphometrics", {"basic": {"area_km2": 5.0}})
            st.save_results(slug, "hydrology_frequency_idf", {"basin_quantiles_24h_mm": {"10": 95.0}})
            p5 = st.detect_progress()
            self.assertEqual(p5["completed_steps"], [1, 2, 3, 4, 5])
            self.assertEqual(p5["next_step"], 6)
            self.assertEqual(p5["next_tab_index"], 5)

            # Simular Paso 6 completo -> flujo completo
            st.save_results(slug, "rational_method", {"primary_rows": [{"tr": 100, "q_m3s": 25.0}]})
            p6 = st.detect_progress()
            self.assertEqual(p6["completed_steps"], [1, 2, 3, 4, 5, 6])
            self.assertEqual(p6["completed_count"], 6)
            self.assertEqual(p6["next_step"], 6)

            # Paso 7 completado y verificación de invalidación selectiva por DAG
            st.save_results(slug, "flow_calibration", {"enabled": True, "observed_quantiles_m3s": {"100": 515.0}})
            marked_s3 = st.mark_step_updated(slug, 3, "Paso 3: HSG B")
            self.assertEqual(marked_s3, [6, 7])
            p_after_s3 = st.detect_progress(slug)
            self.assertEqual(sorted(p_after_s3["stale_steps"].keys()), [6, 7])
            # Pasos 4 y 5 (paralelos a Paso 3) NO se marcan como desactualizados
            self.assertNotIn(4, p_after_s3["stale_steps"])
            self.assertNotIn(5, p_after_s3["stale_steps"])

            # Al recalcular Paso 6 se limpia 6 y solo queda 7 en ámbar
            marked_s6 = st.mark_step_updated(slug, 6, "Paso 6: Caudales")
            self.assertEqual(marked_s6, [7])
            self.assertEqual(sorted(st.detect_progress(slug)["stale_steps"].keys()), [7])

            # Al recalcular Paso 7 se limpia 7 por completo
            st.mark_step_updated(slug, 7, "Paso 7: Calibración")
            self.assertEqual(st.detect_progress(slug)["stale_steps"], {})

            # Al re-delimitar Paso 2 se resetean limpiamente los Pasos 3–7 preservando Paso 1
            st.reset_basin_downstream(slug)
            p_reset = st.detect_progress(slug)
            self.assertTrue(p_reset["steps"][1])
            self.assertTrue(p_reset["steps"][2])
            for s_k in (3, 4, 5, 6, 7):
                self.assertFalse(p_reset["steps"][s_k])

    def test_02_qgis4_qt6_basin_bar_progress_pills_and_signals(self):
        os.environ.setdefault("PROJ_DATA", r"C:\OSGeo4W\share\proj")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from qgis.core import QgsApplication
        from hydro_torrens.gui.basin_bar import BasinBar
        from hydro_torrens.gui.export_reports_dialog import ExportReportsDialog

        QgsApplication.setPrefixPath(r"C:\OSGeo4W\apps\qgis", True)
        qgs = QgsApplication([], True)
        qgs.initQgis()
        try:
            bar = BasinBar()
            jumped: list[int] = []
            opened: list[bool] = []
            bar.step_jump_requested.connect(lambda idx: jumped.append(idx))
            bar.open_study_requested.connect(lambda: opened.append(True))

            bar.set_progress({
                "steps": {1: True, 2: True, 3: True, 4: True, 5: True, 6: False},
                "completed_steps": [1, 2, 3, 4, 5],
                "next_step": 6,
                "summary_label": "Completados: 1,2,3,4,5 · Retomar en Paso 6",
            })
            self.assertIn("✓", bar._step_buttons[0].text())
            self.assertIn("●", bar._step_buttons[5].text())
            bar._step_buttons[5].click()
            bar.btn_open_study.click()
            self.assertEqual(jumped, [5])
            self.assertEqual(opened, [True])

            # Verificar píldoras ámbar ⚠ cuando Pasos 6 y 7 quedan desactualizados por Paso 3 (ES y EN)
            stale_prog = {
                "steps": {1: True, 2: True, 3: True, 4: True, 5: True, 6: True, 7: True},
                "stale_steps": {6: {"by_step": 3, "reason": "Paso 3"}, 7: {"by_step": 3, "reason": "Paso 3"}},
                "completed_steps": [1, 2, 3, 4, 5, 6],
                "next_step": 6,
            }
            bar.set_progress(stale_prog, lang="es")
            self.assertIn("✓", bar._step_buttons[3].text())
            self.assertIn("⚠", bar._step_buttons[5].text())
            self.assertIn("⚠", bar._step_buttons[6].text())
            self.assertIn("Recalcula", bar.lbl_progress_note.text())
            bar.set_progress(stale_prog, lang="en")
            self.assertIn("Re-run", bar.lbl_progress_note.text())

            # Verificar que ExportReportsDialog desmarca por defecto informes desactualizados
            dlg_rep = ExportReportsDialog(
                basin_name="Yucao",
                availability={
                    "land_cover": True,
                    "morphometrics": True,
                    "hydrology": True,
                    "rational": True,
                    "has_calibration": True,
                    "stale_steps": {6: {"by_step": 3, "reason": "Paso 3"}},
                },
                default_output_dir=tempfile.gettempdir(),
            )
            self.assertTrue(dlg_rep._checkboxes["land_cover"].isChecked())
            self.assertTrue(dlg_rep._checkboxes["morphometrics"].isChecked())
            self.assertFalse(dlg_rep._checkboxes["rational"].isChecked())
            dlg_rep.close()
            bar.close()
            del dlg_rep, bar
        finally:
            qgs.exitQgis()


if __name__ == "__main__":
    unittest.main(verbosity=2)
