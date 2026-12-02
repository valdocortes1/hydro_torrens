# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Envoltorio SAGA GIS con Trazabilidad Completa de Archivos
 Archivo: core/saga_wrapper.py

 Invoca saga_cmd directamente (mismo patrón probado para Fill Sinks) para:
   - Fill Sinks (Wang & Liu)                    ta_preprocessor 4
   - Acumulación de Flujo (Top-Down)             ta_hydrology 0
   - Dirección de Flujo + Orden de Strahler +
     Red de Drenaje (vectorial) + Cuencas        ta_channels 5
-------------------------------------------------------------------------------
"""

import os
import shutil
import subprocess
import tempfile
from qgis.PyQt.QtCore import QCoreApplication
from qgis.core import QgsMessageLog, Qgis


class SAGALocator:
    @staticmethod
    def get_saga_cmd_path() -> str:
        system_drive = os.environ.get('SystemDrive', 'C:')
        osgeo_root = os.environ.get('OSGEO4W_ROOT', '')

        candidate_paths = []
        if osgeo_root:
            candidate_paths.append(os.path.join(osgeo_root, 'apps', 'saga', 'saga_cmd.exe'))
            candidate_paths.append(os.path.join(osgeo_root, 'apps', 'saga-ltr', 'saga_cmd.exe'))

        candidate_paths.extend([
            os.path.join(system_drive, os.sep, 'OSGeo4W', 'apps', 'saga', 'saga_cmd.exe'),
            os.path.join(system_drive, os.sep, 'OSGeo4W', 'apps', 'saga-ltr', 'saga_cmd.exe'),
            os.path.join(system_drive, os.sep, 'OSGeo4W', 'bin', 'saga_cmd.exe')
        ])

        for path in candidate_paths:
            if os.path.exists(path):
                return path

        return shutil.which("saga_cmd")


# Métodos de Acumulación de Flujo disponibles en "Flow Accumulation (Top-Down)"
# (ta_hydrology 0). El índice es el valor que espera el parámetro -METHOD de SAGA.
FLOW_ACCUMULATION_METHODS = [
    (0, "Determinístico 8 (D8) — recomendado, cauces nítidos"),
    (4, "Dirección de Flujo Múltiple (MFD) — laderas y flujo difuso"),
    (3, "Infinito Determinístico (D-Infinity)"),
    (1, "Rho 8 (estocástico)"),
    (2, "Braunschweiger Reliefmodell"),
    (5, "MFD Triangular"),
]

# Métodos disponibles en "Upslope Area" (ta_hydrology 4) para delimitar cuencas.
# D8 va primero por ser 100 % consistente con la Red de Drenaje (ta_channels 5)
# y evitar fugas laterales hacia cauces vecinos cerca de confluencias.
UPSLOPE_AREA_METHODS = [
    (0, "Determinístico 8 (D8) — recomendado, consistente con la Red de Drenaje"),
    (2, "Dirección de Flujo Múltiple (MFD) — bordes suaves, con filtro anti-fuga ≥ 50%"),
    (1, "Infinito Determinístico (D-Infinity) — con filtro anti-fuga ≥ 50%"),
]


class SAGAHydrologyWrapper:
    def __init__(self):
        self.saga_cmd = SAGALocator.get_saga_cmd_path()

    def is_available(self) -> bool:
        return self.saga_cmd is not None and os.path.exists(self.saga_cmd)

    # -------------------------------------------------------------------
    # HELPERS COMPARTIDOS (LIMPIEZA ANTI-OBSOLETOS Y RUTAS ASCII SEGURAS)
    # -------------------------------------------------------------------
    @staticmethod
    def _is_ascii_path(path: str) -> bool:
        try:
            str(path).encode("ascii")
            return True
        except UnicodeEncodeError:
            return False

    @staticmethod
    def _purge_outputs(*paths: str) -> None:
        """
        Elimina archivos de salida previos (.sdat/.sgrd/.mgrd/.prj/.tif/.shp/...)
        antes de lanzar SAGA/GDAL para impedir reutilización silenciosa de
        archivos obsoletos si SAGA falla al abrir el MDE de entrada.
        """
        sidecar_exts = {
            ".sdat": (".sdat", ".sgrd", ".mgrd", ".prj", ".sdat.aux.xml"),
            ".tif": (".tif", ".tif.aux.xml", ".tfw"),
            ".shp": (".shp", ".shx", ".dbf", ".prj", ".cpg", ".qpj", ".qix"),
        }
        for p in paths:
            if not p:
                continue
            stem, ext = os.path.splitext(p)
            exts = sidecar_exts.get(ext.lower(), (ext,))
            for sx in exts:
                cand = stem + sx if not sx.startswith(ext.lower() + ".") else p + sx[len(ext):]
                if os.path.isfile(cand):
                    try:
                        os.remove(cand)
                    except OSError:
                        pass

    @classmethod
    def _stage_input_for_saga(cls, input_dem_path: str, stage_dir: str, log_callback=None) -> str:
        """
        Garantiza que SAGA reciba un GeoTIFF ASCII legible en disco. Si la ruta
        de entrada tiene tildes/ñ, prefijos GDAL (GPKG:, |layername=) o no es
        un archivo plano estándar, materializa una copia limpia vía GDAL.
        """
        raw = str(input_dem_path or "").strip()
        needs_stage = (
            not raw
            or not os.path.isfile(raw)
            or not cls._is_ascii_path(raw)
            or "|" in raw
            or raw.lower().endswith((".vrt", ".gpkg", ".mbtiles"))
        )
        if not needs_stage:
            return raw

        from osgeo import gdal

        os.makedirs(stage_dir, exist_ok=True)
        staged = os.path.join(stage_dir, "input_dem_saga.tif")
        cls._purge_outputs(staged)
        ds = gdal.Translate(staged, raw, format="GTiff")
        if ds is None or not os.path.isfile(staged) or os.path.getsize(staged) <= 0:
            raise FileNotFoundError(
                f"No se pudo preparar el MDE para SAGA desde: {raw}"
            )
        ds = None
        if log_callback:
            log_callback("🔄 MDE preparado en ruta ASCII temporal segura para SAGA.")
        return staged

    @staticmethod
    def _copy_shapefile_set(src_shp: str, dst_shp: str) -> str:
        """Copia un shapefile completo (.shp/.shx/.dbf/.prj/.cpg) al destino."""
        src_stem = os.path.splitext(src_shp)[0]
        dst_stem = os.path.splitext(dst_shp)[0]
        SAGAHydrologyWrapper._purge_outputs(dst_shp)
        for ext in (".shp", ".shx", ".dbf", ".prj", ".cpg", ".qpj"):
            s = src_stem + ext
            if os.path.isfile(s):
                shutil.copy2(s, dst_stem + ext)
        return dst_shp

    def _run_saga_command(self, cmd, log_callback=None, log_prefix="[SAGA]"):
        """Ejecuta saga_cmd filtrando líneas de porcentaje puro (%) y detectando fallos fatales."""
        import re
        tool_tag = " ".join(cmd[1:3]) if len(cmd) >= 3 else os.path.basename(cmd[0])
        if log_callback:
            log_callback(f"{log_prefix} Ejecutando módulo {tool_tag}...")

        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        )

        pct_re = re.compile(r"^\s*\d{1,3}(?:\.\d+)?\s*%?\s*$")
        banner_re = re.compile(r"^[\s_\-=#:*\.]{4,}$")
        noise_prefixes = (
            "SAGA Version:", "library path:", "library name:", "library :", "tool :",
            "identifier :", "author :", "processors :", "Parameters", "Grid system:",
            "Loading grid:", "Saving grid:", "Loading shapes:", "Saving shapes:",
            "go...", "okay", "100%",
        )
        fatal_markers = (
            "error: executing tool",
            "execution failed",
            "could not open",
            "file could not be opened",
            "error: input file",
            "invalid input",
            "error: grid",
        )

        last_err_lines: list[str] = []
        fatal_detected: list[str] = []
        try:
            for line in iter(process.stdout.readline, ''):
                if not line:
                    continue
                clean_line = line.strip()
                if not clean_line:
                    continue
                if pct_re.match(clean_line) or banner_re.match(clean_line):
                    QCoreApplication.processEvents()
                    continue
                if any(clean_line.startswith(p) for p in noise_prefixes):
                    QCoreApplication.processEvents()
                    continue
                low = clean_line.lower()
                last_err_lines.append(clean_line)
                if len(last_err_lines) > 10:
                    last_err_lines.pop(0)
                if any(m in low for m in fatal_markers):
                    fatal_detected.append(clean_line)
                if log_callback and ("error" in low or "failed" in low or "warning" in low):
                    log_callback(f"{log_prefix} {clean_line}")
                QCoreApplication.processEvents()
        finally:
            if process.stdout is not None:
                try:
                    process.stdout.close()
                except Exception:
                    pass
            process.wait()

        if process.returncode != 0 or fatal_detected:
            detail_src = fatal_detected or last_err_lines[-4:]
            tail = " | ".join(detail_src[-4:])
            raise RuntimeError(
                f"Error en SAGA CMD ({tool_tag}, código {process.returncode}). "
                f"Detalle: {tail or 'sin salida'}"
            )
        if log_callback:
            log_callback(f"{log_prefix} Módulo {tool_tag} completado correctamente.")

    def _sdat_to_tif(self, sdat_path: str, tif_path: str, log_callback=None) -> str:
        """Traduce una salida nativa .sdat de SAGA a GeoTIFF universal verificando integridad."""
        if not os.path.isfile(sdat_path) or os.path.getsize(sdat_path) <= 0:
            raise FileNotFoundError(f"SAGA no generó el archivo .sdat esperado en: {sdat_path}")

        if log_callback:
            log_callback(f"🔄 Traduciendo {os.path.basename(sdat_path)} a GeoTIFF...")

        self._purge_outputs(tif_path)

        # Preferir gdal.Translate en proceso (inmune a rutas con acentos/espacios en Windows)
        try:
            from osgeo import gdal
            ds = gdal.Translate(tif_path, sdat_path, format="GTiff")
            if ds is not None:
                ds = None
        except Exception:
            pass

        if not os.path.isfile(tif_path) or os.path.getsize(tif_path) <= 0:
            gdal_bin = shutil.which("gdal_translate") or r"C:\OSGeo4W\bin\gdal_translate.exe"
            cmd_gdal = [gdal_bin, "-of", "GTiff", sdat_path, tif_path]
            res = subprocess.run(
                cmd_gdal,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
            )
            if res.returncode != 0:
                raise RuntimeError(
                    f"gdal_translate falló al escribir {tif_path}: {(res.stderr or res.stdout or '').strip()}"
                )

        if not os.path.isfile(tif_path) or os.path.getsize(tif_path) <= 0:
            raise FileNotFoundError(f"GDAL no pudo escribir el archivo GeoTIFF en: {tif_path}")

        return tif_path

    def _work_dir(self, output_dir: str = None) -> str:
        """
        Si output_dir viene definido (el usuario pidió guardar permanentemente),
        se usa y se crea si no existe. Si no, se genera una carpeta temporal del
        sistema, tal como hacía el plugin originalmente.
        """
        if output_dir:
            os.makedirs(output_dir, exist_ok=True)
            return output_dir
        return tempfile.mkdtemp(prefix="hydro_torrens_saga_")

    def _saga_exec_dir(self, work_dir: str) -> tuple[str, bool]:
        """Devuelve (dir_ejecucion_ascii, es_temporal) para aislar a SAGA de rutas con tildes."""
        if self._is_ascii_path(work_dir):
            return work_dir, False
        return tempfile.mkdtemp(prefix="ht_saga_ascii_"), True

    # -------------------------------------------------------------------
    # PASO 1: CORRECCIÓN DE DEPRESIONES (FILL SINKS)
    # -------------------------------------------------------------------
    def process_fill_sinks_wang_liu(self, input_dem_path: str, min_slope: float = 0.01,
                                     output_dir: str = None, log_callback=None) -> str:
        if not self.is_available():
            raise FileNotFoundError(f"No se encontró saga_cmd.exe en OSGeo4W. Ruta intentada: {self.saga_cmd}")

        work_dir = self._work_dir(output_dir)
        output_tif = os.path.join(work_dir, "dem_filled.tif")
        saga_dir, is_tmp = self._saga_exec_dir(work_dir)
        output_sdat = os.path.join(saga_dir, "dem_filled.sdat")
        self._purge_outputs(output_sdat, output_tif)

        if log_callback:
            log_callback(f"📁 Directorio de trabajo: {work_dir}", 5)
            log_callback(f"📄 MDE Entrante: {input_dem_path}", 8)
            log_callback("⚙️ Corrigiendo depresiones (Fill Sinks - Wang & Liu)...", 10)

        stage_tmp = None
        try:
            in_dem = self._stage_input_for_saga(input_dem_path, saga_dir, log_callback)
            if in_dem != input_dem_path:
                stage_tmp = in_dem
            cmd = [
                self.saga_cmd,
                "ta_preprocessor", "4",
                "-ELEV", in_dem,
                "-FILLED", output_sdat,
                "-MINSLOPE", str(min_slope)
            ]
            self._run_saga_command(cmd, log_callback)
            tif = self._sdat_to_tif(output_sdat, output_tif, log_callback)
        finally:
            if stage_tmp:
                self._purge_outputs(stage_tmp)
            if is_tmp:
                shutil.rmtree(saga_dir, ignore_errors=True)

        if log_callback:
            file_size = os.path.getsize(tif) / (1024 * 1024)
            log_callback(f"✅ MDE corregido verificado en disco ({file_size:.2f} MB)", 20)

        return tif

    # -------------------------------------------------------------------
    # PASO 2: ACUMULACIÓN DE FLUJO (Flow Accumulation - Top-Down)
    # -------------------------------------------------------------------
    def process_flow_accumulation(self, filled_dem_path: str, method: int = 0,
                                   output_dir: str = None, log_callback=None) -> str:
        """
        ta_hydrology 0 - "Flow Accumulation (Top-Down)".
        :param method: índice SAGA (ver FLOW_ACCUMULATION_METHODS). 0 = Determinístico 8.
        """
        if not self.is_available():
            raise FileNotFoundError(f"No se encontró saga_cmd.exe en OSGeo4W. Ruta intentada: {self.saga_cmd}")

        work_dir = self._work_dir(output_dir)
        flow_tif = os.path.join(work_dir, "flow_accumulation.tif")
        saga_dir, is_tmp = self._saga_exec_dir(work_dir)
        flow_sdat = os.path.join(saga_dir, "flow_accumulation.sdat")
        self._purge_outputs(flow_sdat, flow_tif)

        if log_callback:
            log_callback("⚙️ Calculando Acumulación de Flujo...", 45)

        stage_tmp = None
        try:
            in_dem = self._stage_input_for_saga(filled_dem_path, saga_dir, log_callback)
            if in_dem != filled_dem_path:
                stage_tmp = in_dem
            cmd = [
                self.saga_cmd,
                "ta_hydrology", "0",
                "-ELEVATION", in_dem,
                "-METHOD", str(method),
                "-FLOW", flow_sdat
            ]
            self._run_saga_command(cmd, log_callback)
            tif = self._sdat_to_tif(flow_sdat, flow_tif, log_callback)
        finally:
            if stage_tmp:
                self._purge_outputs(stage_tmp)
            if is_tmp:
                shutil.rmtree(saga_dir, ignore_errors=True)

        if log_callback:
            log_callback("✅ Acumulación de Flujo generada.", 55)

        return tif

    # -------------------------------------------------------------------
    # PASO 3: DIRECCIÓN DE FLUJO + ORDEN DE STRAHLER + RED DE DRENAJE + CUENCAS
    # -------------------------------------------------------------------
    def process_channel_network(self, filled_dem_path: str, strahler_threshold: int = 1,
                                 output_dir: str = None, log_callback=None) -> dict:
        """
        ta_channels 5 - "Channel Network and Drainage Basins". Un único algoritmo D8
        que entrega en una sola pasada: Dirección de Flujo (raster), Orden de
        Strahler (raster), Red de Drenaje (vector) y Cuencas de Drenaje (vector).
        """
        if not self.is_available():
            raise FileNotFoundError(f"No se encontró saga_cmd.exe en OSGeo4W. Ruta intentada: {self.saga_cmd}")

        work_dir = self._work_dir(output_dir)
        direction_tif = os.path.join(work_dir, "flow_direction.tif")
        order_tif = os.path.join(work_dir, "strahler_order.tif")
        segments_final = os.path.join(work_dir, "red_drenaje.shp")
        basins_final = os.path.join(work_dir, "cuencas_drenaje.shp")

        saga_dir, is_tmp = self._saga_exec_dir(work_dir)
        direction_sdat = os.path.join(saga_dir, "flow_direction.sdat")
        order_sdat = os.path.join(saga_dir, "strahler_order.sdat")
        segments_saga = os.path.join(saga_dir, "red_drenaje.shp")
        basins_saga = os.path.join(saga_dir, "cuencas_drenaje.shp")

        self._purge_outputs(
            direction_sdat, direction_tif, order_sdat, order_tif,
            segments_saga, segments_final, basins_saga, basins_final,
        )

        if log_callback:
            log_callback(
                "⚙️ Extrayendo Dirección de Flujo, Orden de Strahler, "
                "Red de Drenaje y Cuencas...", 65
            )

        stage_tmp = None
        try:
            in_dem = self._stage_input_for_saga(filled_dem_path, saga_dir, log_callback)
            if in_dem != filled_dem_path:
                stage_tmp = in_dem
            cmd = [
                self.saga_cmd,
                "ta_channels", "5",
                "-DEM", in_dem,
                "-DIRECTION", direction_sdat,
                "-ORDER", order_sdat,
                "-SEGMENTS", segments_saga,
                "-BASINS", basins_saga,
                "-THRESHOLD", str(strahler_threshold),
            ]
            self._run_saga_command(cmd, log_callback)

            direction_out = self._sdat_to_tif(direction_sdat, direction_tif, log_callback)
            order_out = self._sdat_to_tif(order_sdat, order_tif, log_callback)

            if not os.path.isfile(segments_saga):
                raise FileNotFoundError(f"SAGA no generó la Red de Drenaje en: {segments_saga}")

            if is_tmp:
                self._copy_shapefile_set(segments_saga, segments_final)
                if os.path.isfile(basins_saga):
                    self._copy_shapefile_set(basins_saga, basins_final)
        finally:
            if stage_tmp:
                self._purge_outputs(stage_tmp)
            if is_tmp:
                shutil.rmtree(saga_dir, ignore_errors=True)

        if log_callback:
            log_callback("✅ Red hidrológica (dirección, orden, cauces, cuencas) generada.", 85)

        return {
            'direction': direction_out,
            'order': order_out,
            'segments': segments_final,
            'basins': basins_final if os.path.isfile(basins_final) else None,
        }

    # -------------------------------------------------------------------
    # PASO 4: DELIMITACIÓN DE CUENCA (Upslope Area)
    # -------------------------------------------------------------------
    def process_upslope_area(self, filled_dem_path: str, pour_x: float, pour_y: float,
                              method: int = 2, converge: float = 1.1,
                              output_dir: str = None, log_callback=None) -> str:
        """
        ta_hydrology 4 - "Upslope Area". Devuelve la ruta de un ráster
        booleano: 1 = celda que aporta flujo hacia el punto de drenaje
        (pour_x, pour_y), 0/NoData = fuera del área de aporte.
        """
        if not self.is_available():
            raise FileNotFoundError(f"No se encontró saga_cmd.exe en OSGeo4W. Ruta intentada: {self.saga_cmd}")

        work_dir = self._work_dir(output_dir)
        area_tif = os.path.join(work_dir, "upslope_area.tif")
        saga_dir, is_tmp = self._saga_exec_dir(work_dir)
        area_sdat = os.path.join(saga_dir, "upslope_area.sdat")
        self._purge_outputs(area_sdat, area_tif)

        if log_callback:
            log_callback(f"⚙️ Delimitando cuenca aguas arriba de ({pour_x:.4f}, {pour_y:.4f})...", 90)

        stage_tmp = None
        try:
            in_dem = self._stage_input_for_saga(filled_dem_path, saga_dir, log_callback)
            if in_dem != filled_dem_path:
                stage_tmp = in_dem
            cmd = [
                self.saga_cmd,
                "ta_hydrology", "4",
                "-ELEVATION", in_dem,
                "-TARGET_PT_X", str(pour_x),
                "-TARGET_PT_Y", str(pour_y),
                "-AREA", area_sdat,
                "-METHOD", str(method),
                "-CONVERGE", str(converge),
            ]
            self._run_saga_command(cmd, log_callback)
            tif = self._sdat_to_tif(area_sdat, area_tif, log_callback)
        finally:
            if stage_tmp:
                self._purge_outputs(stage_tmp)
            if is_tmp:
                shutil.rmtree(saga_dir, ignore_errors=True)

        if log_callback:
            log_callback("✅ Ráster de área de aporte (Upslope Area) generado.", 92)

        return tif