# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Motor de Internacionalización Bilingüe (ES / EN): HydroTorrens
 Archivo: core/i18n.py

 Gestiona el idioma activo de la interfaz Qt6 (incluyendo QTextBrowser de
 Guías Técnicas, MapStyleDialog, BasinBar y pestañas 1 a 6), las gráficas
 Matplotlib y los 4 informes técnicos HTML5 autocontenidos (Cobertura,
 Morfometría, Hidrología y Caudales de Diseño), con persistencia nativa en
 QgsSettings("HydroTorrens/language"):
   - Idioma por defecto: Español ("es") — cero regresión y no-op exacto.
   - Cambio instantáneo ES <-> EN en vivo sin reiniciar QGIS ni perder estado.
   - Traducción reversible del árbol de widgets Qt6 preservando itemData().
   - Localización HTML5 por bloques completos + atributos + nodos hoja,
     protegiendo íntegramente <style>, <script>, PNG base64 y bibliografía.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import logging
import re
from typing import Optional

_LOGGER = logging.getLogger(__name__)

SUPPORTED_LANGUAGES: tuple[str, ...] = ("es", "en")
SETTINGS_KEY = "HydroTorrens/language"
TUTORIAL_BASE_URL = "https://valdocortes1.github.io/hydro_torrens/"


def build_tutorial_url(tab_index: Optional[int] = None, lang: Optional[str] = None) -> str:
    """Construye la URL del manual interactivo sincronizada con idioma y pestaña activa."""
    cur_lang = (lang or get_language()).strip().lower()
    if cur_lang not in SUPPORTED_LANGUAGES:
        cur_lang = "es"
    anchor = ""
    if tab_index is not None and 0 <= int(tab_index) <= 5:
        anchor = f"#step-{int(tab_index) + 1}"
    return f"{TUTORIAL_BASE_URL}?lang={cur_lang}{anchor}"

_CURRENT_LANG: Optional[str] = None


def _read_qgis_setting_lang() -> str:
    try:
        from qgis.core import QgsSettings
        val = str(QgsSettings().value(SETTINGS_KEY, "es") or "es").strip().lower()
        return val if val in SUPPORTED_LANGUAGES else "es"
    except Exception as exc:
        _LOGGER.debug("Lectura QgsSettings idioma omitida (modo headless): %s", exc)
        return "es"


def get_language() -> str:
    """Retorna el código de idioma activo ('es' o 'en')."""
    global _CURRENT_LANG
    if _CURRENT_LANG is None:
        _CURRENT_LANG = _read_qgis_setting_lang()
    return _CURRENT_LANG


def set_language(lang: str, *, persist: bool = True) -> str:
    """Establece el idioma activo ('es' o 'en') y opcionalmente lo persiste en QgsSettings."""
    global _CURRENT_LANG
    norm = str(lang or "es").strip().lower()
    if norm not in SUPPORTED_LANGUAGES:
        norm = "es"
    _CURRENT_LANG = norm
    if persist:
        try:
            from qgis.core import QgsSettings
            QgsSettings().setValue(SETTINGS_KEY, norm)
        except Exception as exc:
            _LOGGER.debug("Persistencia QgsSettings idioma omitida: %s", exc)
    return norm


def is_english(lang: Optional[str] = None) -> bool:
    return (lang or get_language()).strip().lower() == "en"


def lang_button_label(lang: Optional[str] = None) -> str:
    """Etiqueta corta y clara del botón selector de idioma en la barra superior."""
    cur = (lang or get_language()).strip().lower()
    return "EN ⇄ ES" if cur == "en" else "ES ⇄ EN"


# =====================================================================
# 1. DICCIONARIO EXACTO ES -> EN (100 % GUI + CATEGORÍAS + ETIQUETAS)
# =====================================================================
EXACT_ES_TO_EN: dict[str, str] = {
    # --- Ventanas y barra superior ---
    "HydroTorrens — Análisis Hidrológico Integral (QGIS 4)": "HydroTorrens — Integrated Hydrological Analysis (QGIS 4)",
    "Estilo de Mapas y Resolución en Informes — HydroTorrens": "Map Style & Report Resolution — HydroTorrens",
    "Cuenca:": "Watershed:",
    "＋ Nueva cuenca": "+ New watershed",
    "Abrir estudio…": "Open study…",
    "Flujo completo (Pasos 1–6)": "Workflow complete (Steps 1–6)",
    "Sin pasos completados": "No steps completed",
    "(sin cuencas todavía)": "(no watersheds yet)",
    "Estudio: ninguno — ejecuta la Red Hídrica, o elige en «Carpeta de Salida» una carpeta con un estudio previo.": (
        "Study: none — run Drainage Network, or select a previous study folder in Output Folder."
    ),
    "Mapas: Desactivados": "Maps: Disabled",
    "Mapa: Consultoría Moderna · 400 DPI": "Map: Modern Consulting · 400 DPI",
    "Mapa: Consultoría Moderna · HTML": "Map: Modern Consulting · HTML",
    "Mapa: Académico Q1 · 400 DPI": "Map: Academic Q1 · 400 DPI",
    "Mapa: Académico Q1 · HTML": "Map: Academic Q1 · HTML",
    "Mapa: Normativo IGAC/ANLA · 400 DPI": "Map: Regulatory IGAC/ANLA · 400 DPI",
    "Mapa: Normativo IGAC/ANLA · HTML": "Map: Regulatory IGAC/ANLA · HTML",
    "Cerrar": "Close",
    "Abrir el manual interactivo paso a paso de HydroTorrens en el navegador (en el idioma y paso activos).": (
        "Open the interactive step-by-step HydroTorrens manual in your browser (matching the active language and step)."
    ),
    # --- Selector visual de estilos de mapa ---
    "<b>Selecciona el estilo cartográfico para las láminas embebidas en los informes HTML</b><br><span style='color:#475569;'>Motor nativo PyQGIS 4 (QgsPrintLayout): funciona en cualquier equipo sin dependencias externas ni modificar el lienzo activo del proyecto.</span>": (
        "<b>Select the cartographic style for map plates embedded in HTML reports</b><br>"
        "<span style='color:#475569;'>Native PyQGIS 4 engine (QgsPrintLayout): runs on any machine "
        "with no external dependencies and without altering the active project canvas.</span>"
    ),
    "Consultoría Moderna": "Modern Consulting",
    "Recomendado": "Recommended",
    "Paleta institucional azul marino (#0E2841 / #156082), panel lateral limpio, grilla métrica sutil y encabezado técnico compacto. Ideal para informes de consultoría, interventoría y entregables a clientes.": (
        "Institutional navy palette (#0E2841 / #156082), clean side panel, subtle metric grid, and compact technical header. Ideal for consulting reports, engineering reviews, and client deliverables."
    ),
    "Académico Q1": "Academic Q1",
    "Tesis / Artículo": "Thesis / Paper",
    "Composición minimalista de revista científica: marco negro fino (0.30 mm), marcas exteriores de coordenadas sin grilla invasiva y leyenda sobria sin mancheta comercial (para pies de figura APA 7).": (
        "Minimalist scientific journal composition: thin black neatline (0.30 mm), outward coordinate ticks without intrusive grid, and clean legend without commercial title block (for APA 7 captions)."
    ),
    "Normativo IGAC/ANLA": "Regulatory IGAC/ANLA",
    "EIA / Permisos": "EIA / Permits",
    "Doble marco perimetral, marco de coordenadas tipo cebra, cuadrícula completa rotulada, bloque de especificaciones geodésicas y mancheta técnica estructurada para trámites ambientales y cartografía oficial.": (
        "Double outer border, zebra-style coordinate frame, full labeled grid, geodetic specifications block, and structured technical title block for environmental permitting and official mapping."
    ),
    "Incluir mapas cartográficos (280–300 DPI) embebidos en el informe HTML autocontenido": (
        "Include cartographic maps (280–300 DPI) embedded in the self-contained HTML report"
    ),
    "Exportar además láminas independientes a 400 DPI (PNG + PDF vectorial) en subcarpeta mapas/ (recomendado para Word, tesis y anexos)": (
        "Also export standalone 400 DPI map plates (PNG + vector PDF) in a mapas/ subfolder (recommended for Word, theses, and annexes)"
    ),
    "Configurar el estilo cartográfico (Consultoría Moderna / Académico Q1 / Normativo IGAC-ANLA) y la exportación adicional de láminas a 400 DPI (PNG + PDF).": (
        "Configure the cartographic style (Modern Consulting / Academic Q1 / Regulatory IGAC-ANLA) and standalone 400 DPI plate export (PNG + PDF)."
    ),
    # --- Pestañas principales y subpestañas ---
    "1. Red Hídrica": "1. Drainage Network",
    "2. Delimitación de Cuenca": "2. Watershed Delineation",
    "3. Cobertura de la Tierra": "3. Land Cover",
    "4. Parámetros Morfométricos": "4. Morphometric Parameters",
    "5. Estaciones e Hidrología": "5. Stations & Hydrology",
    "6. Caudales de Diseño": "6. Design Discharges",
    "7. Calibración (Opc.)": "7. Calibration (Opt.)",
    "Registro": "Log",
    "1. Serie de Caudales Observados (DHIME IDEAM / CSV / XLSX)": "1. Observed Streamflow Series (DHIME IDEAM / CSV / XLSX)",
    "Cargar CSV / XLSX de Caudales…": "Load Streamflow CSV / XLSX…",
    "Estación detectada:": "Detected station:",
    "Temporalidad:": "Temporality:",
    "Nodo a calibrar:": "Target node:",
    "Factor pico inst.:": "Peak flow factor:",
    "Control QA/QC:": "QA/QC control:",
    "Ejecutar Calibración Hidrométrica": "Run Hydrometric Calibration",
    "Aplicar CN / ρ calibrados a Paso 6": "Apply Calibrated CN / ρ to Step 6",
    "Limpiar": "Clear",
    "Métricas vs. Aforo": "Metrics vs. Gauge",
    "Cuantiles Q(Tr) e IC 95%": "Q(Tr) Quantiles & 95% CI",
    "Parámetros Calibrados": "Calibrated Parameters",
    "Diagnóstico Gráfico de Calibración Hidrométrica": "Hydrometric Calibration Plots",
    "Síntesis Multidisciplinar (Pasos 3–6 vs. Estación Observada)": "Multidisciplinary Synthesis (Steps 3–6 vs. Observed Gauge)",
    "Exportar Informe de Caudales + Calibración…": "Export Flood Report + Calibration…",
    "Excluir atípicos bajos MGBT (Bulletin 17C)": "Exclude MGBT low outliers (Bulletin 17C)",
    "Cierre principal de la cuenca (Out)": "Main watershed outlet (Out)",
    "Sin conversión (K = 1.00 — serie directa)": "No conversion (K = 1.00 — raw series)",
    "Fuller (1914) automático según área A": "Automatic Fuller (1914) from area A",
    "Factor manual (diario → instantáneo)": "Manual factor (daily → instantaneous)",
    "Frecuencia Q(Tr) + IC-95% vs. Modelos Paso 6": "Q(Tr) Frequency + 95% CI vs. Step 6 Models",
    "Serie Histórica AMS + Tendencia Mann-Kendall": "Historical AMS Series + Mann-Kendall Trend",
    "Calibración hidrométrica (aforos)": "Hydrometric calibration (gauged flows)",
    "Envolvente superior IC-95 % obs. (m³/s)": "Observed 95% CI Upper Envelope (m³/s)",
    "Envolvente IC-95 % obs.": "Observed 95% CI Envelope",
    "Alerta hidráulica de planicie de inundación:": "Floodplain hydraulic alert:",
    "Calibración y Validación Hidrométrica con Caudales Observados (Paso 7)": "Hydrometric Calibration & Validation with Observed Flows (Step 7)",
    "Control de calidad, temporalidad y pruebas de estacionariedad de la serie observada": "Quality Control, Temporality & Stationarity Tests of Observed Series",
    "Análisis de frecuencias hidrométricas — Ranking de 11 distribuciones de extremos": "Hydrometric Frequency Analysis — 11 Extreme-Value Distributions Ranking",
    "Desempeño cuantitativo de los modelos del Paso 6 frente a los caudales observados": "Quantitative Performance of Step 6 Models vs. Observed Discharges",
    "Comparativa de cuantiles de diseño Q(Tr) observados vs. simulados (m³/s)": "Observed vs. Simulated Design Discharge Quantiles Q(Tr) (m³/s)",
    "Calibración física acotada sugerida (optimización CN y almacenamiento)": "Suggested Bounded Physical Calibration (CN & Storage Optimization)",
    "Análisis integral multidisciplinar (Cobertura, Morfometría, Lluvias y Caudales)": "Integrated Multidisciplinary Analysis (Land Cover, Morphometry, Rainfall & Flows)",
    "Recomendaciones técnicas de diseño a partir de la calibración": "Engineering Design Recommendations from Calibration",
    "5.1 Estaciones y Thiessen": "5.1 Stations & Thiessen",
    "5.2 Depuración AMS 24 h (QA/QC)": "5.2 24 h AMS Cleaning (QA/QC)",
    "5.3 Isoyetas, Máximos e IDF": "5.3 Isohyets, Extremes & IDF",
    "Hipsométrica": "Hypsometric",
    "Perfil Cauce": "Channel Profile",
    "Ancho": "Width",
    "Área Umbral S–A": "Threshold Area S–A",
    # --- Pestaña 1: Red Hídrica ---
    "1. Capa de Entrada (DEM / MDE)": "1. Input Layer (DEM)",
    "Capa MDE:": "DEM Layer:",
    "2. Corrección de Depresiones (Fill Sinks)": "2. Depression Filling (Fill Sinks)",
    "Aplicar Fill Sinks (desactivar si el MDE ya está corregido)": "Apply Fill Sinks (uncheck if DEM is already conditioned)",
    "Desmarca esta casilla únicamente si el MDE de entrada ya pasó por Fill Sinks (Wang & Liu / ArcGIS) o Breach Depressions (Whitebox).": (
        "Uncheck this only if the input DEM was already processed with Fill Sinks (Wang & Liu / ArcGIS) or Breach Depressions (Whitebox)."
    ),
    "Método de Fill:": "Fill Method:",
    "Wang & Liu (Mínima pendiente conservada)": "Wang & Liu (Minimum slope preserved)",
    "Planchon & Darboux (Inundación iterativa)": "Planchon & Darboux (Iterative flooding)",
    "GRASS r.fill.dir (Dirección de flujo)": "GRASS r.fill.dir (Flow direction)",
    "Pendiente Mínima:": "Minimum Slope:",
    "Fill Sinks desactivado: se usará el MDE de entrada directamente como MDE corregido.": (
        "Fill Sinks disabled: the input DEM will be used directly as the hydrologically conditioned DEM."
    ),
    "3. Estilo de Relieve (Capa Única RGB)": "3. Relief Styling (Single RGB Layer)",
    "Intensidad de Sombreado:": "Hillshade Strength:",
    "4. Red Hidrológica (SAGA)": "4. Hydrological Network (SAGA)",
    "Método de Acumulación:": "Flow Accumulation Method:",
    "Determinístico 8 (D8) — recomendado, cauces nítidos": "Deterministic 8 (D8) — recommended, crisp channels",
    "Dirección de Flujo Múltiple (MFD) — laderas y flujo difuso": "Multiple Flow Direction (MFD) — hillslopes & diffuse flow",
    "Infinito Determinístico (D-Infinity)": "Deterministic Infinity (D-Infinity)",
    "Rho 8 (estocástico)": "Rho 8 (stochastic)",
    "Braunschweiger Reliefmodell": "Braunschweiger Relief Model",
    "MFD Triangular": "Triangular MFD",
    "Umbral Orden de Strahler:": "Strahler Order Threshold:",
    "Suavizar geometría de cauces (preservando confluencias)": "Smooth channel geometry (preserving confluences)",
    "Aplica suavizado Chaikin con anclaje estricto de cabeceras y confluencias (desviación acotada ≤ 0.75 píxeles) para eliminar el zigzag rígido D8.": (
        "Applies Chaikin smoothing with strict headwater and confluence anchoring (bounded deviation ≤ 0.75 pixels) to remove rigid D8 stair-stepping."
    ),
    "Nivel de Suavizado:": "Smoothing Level:",
    "Suave (1 iteración)": "Gentle (1 iteration)",
    "Moderado (2 iteraciones — Recomendado)": "Moderate (2 iterations — Recommended)",
    "Alto (3 iteraciones)": "High (3 iterations)",
    "Carpeta de Salida\n(vacío = temporal):": "Output Folder\n(empty = temporary):",
    "Ejecutar Red Hídrica y Pendientes": "Run Drainage Network & Slopes",
    "Guía Técnica": "Technical Guide",
    # --- Pestaña 2: Delimitación de Cuenca ---
    "Primero ejecuta la pestaña \"1. Red Hídrica\" — la delimitación de cuenca reutiliza el MDE corregido que esa ejecución genera, y necesitas ver los cauces en el mapa para ubicar el punto de drenaje.": (
        "First complete tab \"1. Drainage Network\" — watershed delineation reuses the conditioned DEM produced there, and you need the channels visible on the map to place the outlet point."
    ),
    "Red Hídrica lista. Selecciona un punto de drenaje sobre los cauces visibles en el mapa y presiona \"Delimitar Cuenca\".": (
        "Drainage network ready. Pick an outlet point along the visible channels on the map and click \"Delineate Watershed\"."
    ),
    "Punto de Drenaje y Método (Upslope Area)": "Pour Point & Method (Upslope Area)",
    "Método:": "Method:",
    "Determinístico 8 (D8) — recomendado, consistente con la Red de Drenaje": "Deterministic 8 (D8) — recommended, consistent with Drainage Network",
    "Dirección de Flujo Múltiple (MFD) — bordes suaves, con filtro anti-fuga ≥ 50%": "Multiple Flow Direction (MFD) — smooth edges, with ≥ 50% anti-leak filter",
    "Infinito Determinístico (D-Infinity) — con filtro anti-fuga ≥ 50%": "Deterministic Infinity (D-Infinity) — with ≥ 50% anti-leak filter",
    "Punto de Drenaje:": "Pour Point:",
    "Seleccionar en el Mapa": "Pick on Map",
    "Sin punto seleccionado.": "No point selected.",
    "Ingresado manualmente.": "Entered manually.",
    "Coordenada editada manualmente. Si el Snap guiado está activo, se validará al delimitar.": (
        "Coordinates edited manually. If guided snapping is enabled, it will be validated during delineation."
    ),
    "Seguridad:": "Safety:",
    "Snap guiado al cauce (anti-confluencia)": "Guided channel snap (anti-confluence)",
    "Engancha el clic al tramo exacto de red_drenaje.shp, identifica aguas arriba por cota del MDE corregido y evita absorber cauces aledaños de orden mayor.": (
        "Snaps the click to the exact reach in red_drenaje.shp, determines upstream direction from the conditioned DEM elevation, and prevents capturing adjacent higher-order streams."
    ),
    "Margen:": "Margin:",
    "Margen mínimo aguas arriba desde una confluencia (en píxeles del MDE).": "Minimum upstream safety margin from a confluence (in DEM pixels).",
    "Diagnóstico:": "Diagnostic:",
    "Haz clic sobre un cauce para ver orden Strahler, cota y área estimada.": "Click on a stream channel to inspect Strahler order, elevation, and estimated contributing area.",
    "Delimitar Cuenca y Recortar Pendientes": "Delineate Watershed & Clip Slopes",
    # --- Pestaña 3: Cobertura de la Tierra ---
    "Primero completa la pestaña \"2. Delimitación de Cuenca\" — la Cobertura de la Tierra se recorta a esa cuenca.": (
        "First complete tab \"2. Watershed Delineation\" — Land Cover is clipped to the delineated watershed."
    ),
    "Cuenca delimitada lista. Elige la fuente de cobertura y presiona «Obtener Cobertura de la Tierra».": (
        "Delineated watershed ready. Choose the land cover source and click \"Fetch Land Cover\"."
    ),
    "Cuenca Delimitada lista. Elige IDEAM WFS (cuencas grandes) o Híbrido 10 m + OSM (microcuencas < 10 km²) y presiona «Obtener Cobertura de la Tierra».": (
        "Delineated watershed ready. Choose IDEAM WFS (large basins) or High-Res Hybrid 10 m + OSM (micro-watersheds < 10 km²) and click \"Fetch Land Cover\"."
    ),
    "Cuenca Delimitada lista. Presiona \"Calcular Parámetros Morfométricos\" para obtener los 7 grupos (55 parámetros), la curva de Área Umbral S–A y Tiempos de Concentración en minutos.": (
        "Delineated watershed ready. Click \"Compute Morphometric Parameters\" to obtain all 7 groups (55 parameters), the S–A Threshold Area curve, and Times of Concentration in minutes."
    ),
    "Cuenca delimitada lista. Flujo de máximos de lluvia 24 h: 5.1 Estaciones/Thiessen → 5.2 Depuración AMS 24 h → 5.3 Isoyetas, Frecuencias e IDF.": (
        "Delineated watershed ready. 24 h extreme rainfall workflow: 5.1 Stations/Thiessen → 5.2 24 h AMS Cleaning → 5.3 Isohyets, Frequency & IDF."
    ),
    "Sin cuenca delimitada activa.": "No active delineated watershed.",
    "Fuente de Cobertura (CORINE Land Cover Colombia) y CN": "Land Cover Source (CORINE Land Cover / WorldCover) & CN",
    "Fuente:": "Source:",
    "Híbrido Alta Resolución (ESA WorldCover 10 m + OSM → CLC)": "High-Res Hybrid (ESA WorldCover 10 m + OSM → CLC)",
    "IDEAM WFS (CLC 1:100 000 — cuencas medianas/grandes)": "IDEAM WFS (CLC 1:100,000 — medium/large basins)",
    "Capa vectorial propia / editada (CLC local)": "Custom / Edited Vector Layer (local CLC)",
    "Nivel IDEAM:": "IDEAM Level:",
    "Nivel 1 (general)": "Level 1 (general)",
    "Nivel 2": "Level 2",
    "Nivel 3": "Level 3",
    "Nivel 4": "Level 4",
    "Nivel 5": "Level 5",
    "Nivel 6 (más detallado)": "Level 6 (most detailed)",
    "Código de cobertura (numérico)": "Land cover code (numeric)",
    "Nivel Híbrido:": "Hybrid Level:",
    "Nivel 1 (5 macro-grupos)": "Level 1 (5 macro-groups)",
    "Nivel 2 (grupos)": "Level 2 (groups)",
    "Nivel 3 (detallado — recomendado)": "Level 3 (detailed — recommended)",
    "Incluir edificios y vías OSM (urbano/rural)": "Include OSM buildings & roads (urban/rural)",
    "Suavizar contornos ráster (eliminar recuadros 10 m, sin huecos en bordes)": "Smooth raster contours (remove 10 m stair-steps, gap-free)",
    "Capa Propia:": "Custom Layer:",
    "Campo CLC:": "CLC Field:",
    "Campo con código CLC (ej. COD_CLC, codigo, CATEGORIA)": "Field with CLC code (e.g. COD_CLC, codigo, CATEGORIA)",
    "Número de Curva:": "Curve Number:",
    "Calcular CN automático (USDA-NRCS TR-55 — para Pasos 4 y 6)": "Auto-compute CN (USDA-NRCS TR-55 — for Steps 4 & 6)",
    "HSG A — Suelos muy permeables (arenas/gravas profundas)": "HSG A — High permeability soils (deep sands/gravels)",
    "HSG B — Permeabilidad moderada (francos; típico andino)": "HSG B — Moderate permeability (loams; typical Andean)",
    "HSG C — Permeabilidad lenta (franco-arcillosos)": "HSG C — Slow permeability (clay loams)",
    "HSG D — Muy baja permeabilidad (arcillas expansivas / roca)": "HSG D — Very low permeability (swelling clays / bedrock)",
    "Escorrentía C:": "Runoff Coeff. C:",
    "Calcular Coeficiente de Escorrentía C (Suárez, 2001 — cruce con pendientes, para Paso 6)": "Compute Runoff Coefficient C(Tr) (Suárez, 2001 — slope cross, for Step 6)",
    "Rugosidad 2D:": "2D Roughness:",
    "Calcular Rugosidad Hidráulica 2D (Manning n editable — SHP HEC-RAS / Iber)": "Compute 2D Hydraulic Roughness (editable Manning n — HEC-RAS / Iber SHP)",
    "Strickler Ks = 1/n (TELEMAC)": "Strickler Ks = 1/n (TELEMAC)",
    "Nikuradse ks (Delft3D)": "Nikuradse ks (Delft3D)",
    "Solo Manning n (HEC-RAS / Iber)": "Manning n only (HEC-RAS / Iber)",
    "Actualizar / Exportar SHP Rugosidad (HEC-RAS / Iber)": "Update / Export Roughness SHP (HEC-RAS / Iber)",
    "Restaurar n sugeridos": "Reset suggested n",
    "Ver 6 criterios…": "View 6 criteria…",
    "Cerrar": "Close",
    "3. Modo Semi-distribuido (Estilo HEC-HMS Ligero — Opcional)": "3. Semi-Distributed Mode (Lightweight HEC-HMS Style — Optional)",
    "Activar Modo Semi-distribuido (Subcuencas + Tránsito Muskingum-Cunge / Lag)": "Enable Semi-Distributed Mode (Subbasins + Muskingum-Cunge / Lag Routing)",
    "División:": "Split mode:",
    "Automática por confluencias (D8)": "Automatic by confluences (D8)",
    "Puntos de control clicados en mapa QGIS": "Control points clicked on QGIS map",
    "+ Clicar punto en mapa": "+ Pick point on map",
    "0 puntos marcados": "0 points marked",
    "Tránsito:": "Routing:",
    "Muskingum-Cunge (difusivo, Manning n)": "Muskingum-Cunge (diffusive, Manning n)",
    "Lag / Traslación pura": "Lag / Pure translation",
    "1. Delimitar Subcuencas": "1. Delineate Subbasins",
    "Editar parámetros…": "Edit parameters…",
    "Exportar HEC-HMS (.basin)": "Export HEC-HMS (.basin)",
    "Adaptativo por subcuenca (Auto)": "Adaptive per subbasin (Auto)",
    "HU SCS (uniforme)": "SCS UH (uniform)",
    "HU Clark (uniforme)": "Clark UH (uniform)",
    "HU Snyder (uniforme)": "Snyder UH (uniform)",
    "Caudales de diseño (Cierre)": "Design Discharges (Outlet)",
    "Subcuencas y Nodos": "Subbasins & Nodes",
    "CSV Subcuencas": "Subbasins CSV",
    "Estación única (uniforme)": "Single station (uniform)",
    "Thiessen post-QC": "Post-QC Thiessen",
    "Isoyetas IDW/RBF": "IDW/RBF Isohyets",
    "Editado usuario": "User edited",
    "Comparativa Agregado vs. Semi-distribuido Q(t)": "Lumped vs. Semi-Distributed Q(t) Comparison",
    "Pulsa «1. Delimitar Subcuencas» para particionar la cuenca y luego «Calcular Caudales de Diseño».": "Click «1. Delineate Subbasins» to partition the watershed and then «Calculate Design Discharges».",
    "Guardar cambios": "Save changes",
    "Cancelar": "Cancel",
    "Diagnóstico de subdivisión (¿modelo agregado o semi-distribuido?): se evalúa automáticamente al cargar la cuenca.": "Subdivision diagnostic (lumped vs. semi-distributed?): evaluated automatically when a watershed is loaded.",
    "n (Manning) ✎": "n (Manning) ✎",
    "Ks (Strickler)": "Ks (Strickler)",
    "ks (m)": "ks (m)",
    "CN automático activo: al finalizar se hereda automáticamente a Paso 4 (Tc USDA-NRCS) y Paso 6 (Hidrogramas Unitarios).": (
        "Auto CN enabled: upon completion it automatically transfers to Step 4 (USDA-NRCS Tc) and Step 6 (Unit Hydrographs)."
    ),
    "Continuar a Paso 4 (Tc USDA-NRCS)": "Continue to Step 4 (USDA-NRCS Tc)",
    "Obtener Cobertura de la Tierra": "Fetch Land Cover",
    "Exportar CSV": "Export CSV",
    "Exportar Informe HTML": "Export HTML Report",
    "Distribución de Coberturas": "Land Cover Distribution",
    "Código": "Code",
    "Cobertura": "Land Cover",
    "Área (km²)": "Area (km²)",
    "% de la Cuenca": "% of Basin",
    "% Cuenca": "% Basin",
    # --- Pestaña 4: Parámetros Morfométricos y Drenaje Urbano ---
    "⚠️ Primero completa la pestaña \"2. Delimitación de Cuenca\" — estos parámetros se calculan sobre la Cuenca Delimitada y su Red de Drenaje recortada.": (
        "⚠️ First complete tab \"2. Watershed Delineation\" — these parameters are computed on the delineated watershed and its clipped drainage network."
    ),
    "Cuenca delimitada lista. Presiona «Calcular Parámetros Morfométricos».": (
        "Delineated watershed ready. Click \"Compute Morphometric Parameters\"."
    ),
    "Incluir Tc USDA-NRCS Lag con Número de Curva (CN):": "Include USDA-NRCS Lag Tc with Curve Number (CN):",
    "Opcional (se hereda automáticamente del Paso 3 si calculas CN)": "Optional (auto-inherited from Step 3 when CN is computed)",
    "Régimen de cuenca:": "Basin regime:",
    "Natural — Cauce principal D8 automático (por defecto)": "Natural — Automatic D8 main channel (default)",
    "Urbana — Nivel 1: Estimación rápida (sección, cotas y pozos)": "Urban — Level 1: Quick estimate (section, inverts & manholes)",
    "Urbana — Nivel 2: Red pluvial por tramos (Excel .xlsx / CSV)": "Urban — Level 2: Reach-based stormwater network (Excel .xlsx / CSV / SWMM)",
    "Natural: usa el cauce principal D8 del MDE.\nUrbana Nivel 1: estima Tc = te + tránsito (Manning + pérdidas menores HEC-22) sin catastro.\nUrbana Nivel 2: lee red ramificada desde Excel/CSV y halla la ruta hidráulica crítica (máximo Tc).": (
        "Natural: uses the DEM-derived D8 main channel.\n"
        "Urban Level 1: estimates Tc = te + routing (Manning + HEC-22 minor losses) without pipe survey.\n"
        "Urban Level 2: reads a branched network from Excel/CSV/SWMM and finds the critical hydraulic path (max Tc)."
    ),
    "Parámetros de Drenaje Urbano (RAS Res. 0330/2017 · FHWA HEC-22)": "Urban Stormwater Parameters (RAS Res. 0330/2017 · FHWA HEC-22)",
    "Circular (tubería — Diámetro D)": "Circular (pipe — Diameter D)",
    "Rectangular / Box-culvert (B × H)": "Rectangular / Box culvert (B × H)",
    "Canal trapezoidal abierto (B, H, talud z)": "Open trapezoidal channel (B, H, side slope z)",
    "PVC / HDPE pared lisa (n = 0.010)": "Smooth-wall PVC / HDPE (n = 0.010)",
    "Tubería de concreto prefabricado (n = 0.013)": "Precast concrete pipe (n = 0.013)",
    "Box-culvert / concreto en sitio (n = 0.015)": "Cast-in-place concrete box culvert (n = 0.015)",
    "Cuneta o canal revestido en concreto (n = 0.014)": "Concrete-lined gutter or channel (n = 0.014)",
    "Canal en mampostería / piedra pegada (n = 0.020)": "Masonry / mortared stone channel (n = 0.020)",
    "Cauce urbano natural / tierra (n = 0.030)": "Natural / earth urban channel (n = 0.030)",
    "Pozos:": "Manholes:",
    "Prof. batea:": "Invert depth:",
    "Eje colector:": "Collector axis:",
    "Cauce D8 automático": "Automatic D8 channel",
    "Capa de línea QGIS (trazada)": "QGIS line layer (digitized)",
    "Longitud manual (m)": "Manual length (m)",
    "Cotas batea manuales:": "Manual invert elevs:",
    "Cargar Excel / CSV / SWMM…": "Load Excel / CSV / SWMM…",
    "Descargar plantilla .xlsx": "Download .xlsx template",
    "te defecto cabeceras:": "Default inlet te:",
    "Nodo salida:": "Outlet node:",
    "Selecciona Excel (.xlsx), CSV (.csv) o modelo EPA SWMM (.inp)...": "Select Excel (.xlsx), CSV (.csv), or EPA SWMM model (.inp)...",
    "Automático (nodo descarga final)": "Automatic (final outlet node)",
    "Resuelve redes ramificadas (.xlsx, .csv o EPA SWMM .inp) por Manning + pérdidas en pozos (HEC-22), halla la ruta hidráulica crítica (máximo Tc) y verifica límites de velocidad RAS Art. 142.": (
        "Solves branched networks (.xlsx, .csv, or EPA SWMM .inp) via Manning + manhole headlosses (HEC-22), finds the critical hydraulic path (max Tc), and checks RAS Art. 142 velocity limits."
    ),
    "Tiempo de entrada aplicado a nodos cabecera que no indiquen te_min en la red.": "Inlet time applied to headwater nodes that omit te_min in the network table.",
    "Tiempo de entrada superficial hasta el primer sumidero (RAS: 5–15 min).": "Overland inlet time to the first catch basin (RAS: 5–15 min).",
    "Relación de llenado de diseño y/D (RAS Art. 141: 0.80–0.85).": "Design filling ratio y/D (RAS Art. 141: 0.80–0.85).",
    "Número estimado de pozos de inspección sobre el eje principal.": "Estimated number of inspection manholes along the main trunk.",
    "Coeficiente promedio K_m de pérdida menor por pozo (HEC-22: 0.15 recto a 1.00 en 90°).": "Average manhole minor loss coefficient K_m (HEC-22: 0.15 straight to 1.00 at 90°).",
    "Elige cómo definir el eje del colector principal en Nivel 1:\n• Cauce D8 automático: usa el cauce extraído del MDE.\n• Capa de línea QGIS: usa una polilínea trazada por las calles y estima\n  cotas reales de batea sobre el MDE (Z_batea = Z_MDE − Prof. batea).\n• Longitud manual: ingresa directamente la longitud en metros.": (
        "Choose how to define the main collector axis in Level 1:\n"
        "• Automatic D8 channel: uses the DEM-extracted main channel.\n"
        "• QGIS line layer: uses a street polyline and estimates real invert\n"
        "  elevations from the DEM (Z_invert = Z_DEM − Invert depth).\n"
        "• Manual length: enter the collector length directly in meters."
    ),
    "Capa vectorial de línea (trazado del colector pluvial en QGIS).": "Line vector layer (digitized stormwater collector alignment in QGIS).",
    "Profundidad media de batea bajo rasante (m).\nSe descuenta de las cotas del MDE a lo largo de la línea trazada: Z_batea = Z_MDE − Prof. batea (típico 1.20–2.50 m).": (
        "Mean invert depth below ground surface (m).\nSubtracted from DEM elevations along the digitized line: Z_invert = Z_DEM − Invert depth (typical 1.20–2.50 m)."
    ),
    "Desmarcado = usa cotas del MDE (o Z_MDE − Prof. batea si hay capa de línea).": (
        "Unchecked = uses DEM elevations (or Z_DEM − Invert depth when a line layer is selected)."
    ),
    "Cuenca mixta / combinada: ubicar punto de descarga pluvial sobre cauce D8": "Mixed / combined basin: locate stormwater outfall on D8 channel",
    "Divide el cauce principal D8 en el punto donde descarga la red pluvial.\nEstima el tiempo de tránsito Δt en el tramo de cauce abierto (Kirpich ≤ 1.5 km / Témez > 1.5 km / Manning)\ny habilita el Hidrograma Compuesto Mixto (Q_natural + Q_urbano) en el Paso 6.": (
        "Splits the D8 main channel at the stormwater outfall point.\nEstimates open-channel travel time Δt (Kirpich ≤ 1.5 km / Témez > 1.5 km / Manning)\nand enables the Mixed Composite Hydrograph (Q_natural + Q_urban) in Step 6."
    ),
    "Red pluvial → descarga a cauce D8 aguas abajo": "Stormwater network → discharges into downstream D8 channel",
    "Cauce D8 aguas arriba → entra a colector aguas abajo": "Upstream D8 channel → enters downstream collector",
    "Tránsito cauce: Auto (Kirpich ≤ 1.5 km / Témez)": "Channel routing: Auto (Kirpich ≤ 1.5 km / Témez)",
    "Tránsito cauce: Manning canal abierto": "Channel routing: Open-channel Manning",
    "📍 Punto descarga en mapa": "📍 Pick outfall on map",
    "Haz clic en el lienzo de QGIS donde el colector pluvial descarga al cauce natural.": "Click on the QGIS map canvas where the stormwater collector discharges into the natural channel.",
    "Calcular Parámetros Morfométricos": "Compute Morphometric Parameters",
    "Exportar Informe Morfométrico (HTML)": "Export Morphometric Report (HTML)",
    "Parámetro": "Parameter",
    "Valor": "Value",
    "Unidad": "Unit",
    "Interpretación": "Interpretation",
    # --- Pestaña 5: Estaciones e Hidrología ---
    "Primero completa la pestaña \"2. Delimitación de Cuenca\" — todo el flujo de estaciones IDEAM y máximos de lluvia opera sobre la cuenca delimitada.": (
        "First complete tab \"2. Watershed Delineation\" — the entire station and extreme rainfall workflow operates on the delineated watershed."
    ),
    "Cuenca delimitada lista para detección espacial de estaciones, QA/QC (AMS 24 h) y curvas IDF.": (
        "Delineated watershed ready for spatial station detection, QA/QC (24 h AMS), and IDF curves."
    ),
    "Criterios de Selección Espacial (CNE IDEAM)": "Spatial Selection Criteria (CNE IDEAM)",
    "Catálogo CNE:": "CNE Catalog:",
    "Actualizar Catálogo (API)": "Refresh Catalog (API)",
    "Descarga el Catálogo Nacional de Estaciones actualizado desde Datos Abiertos Colombia (datos.gov.co, dataset hp9r-jxuu).": (
        "Downloads the latest National Station Catalog from Colombia Open Data (datos.gov.co, dataset hp9r-jxuu)."
    ),
    "Entidad:": "Agency:",
    "Solo IDEAM (DHIME / API — Recomendado)": "IDEAM only (DHIME / API — Recommended)",
    "IDEAM + Convenios / Privadas (CAR, Cenicafé, EPM, CVC…)": "IDEAM + Partner / Private (CAR, Cenicafé, EPM, CVC…)",
    "«Solo IDEAM» incluye únicamente estaciones operadas por el IDEAM (disponibles en DHIME).\n«IDEAM + Convenios / Privadas» añade redes asociadas; si alguna entidad no suministra datos al cargar CSV en 5.2, los polígonos de Thiessen se recalcularán automáticamente.": (
        "\"IDEAM only\" includes solely IDEAM-operated stations (available in DHIME).\n\"IDEAM + Partner / Private\" adds partner networks; if an agency lacks CSV data in 5.2, Thiessen polygons are automatically recomputed."
    ),
    "Tipo de red:": "Network type:",
    "Precipitación (Pluviométricas / Climatológicas)": "Precipitation (Rain gauges / Climatological)",
    "Hidrológicas (Limnimétricas / Limnigráficas)": "Hydrological (Staff / Recording stream gauges)",
    "Todas las categorías del catálogo": "All catalog categories",
    "Estado operativo:": "Operating status:",
    "Solo estaciones Activas": "Active stations only",
    "Activas + En Mantenimiento": "Active + Under Maintenance",
    "Todas (incluye Suspendidas)": "All (including Suspended)",
    "Radio de influencia:": "Influence radius:",
    "Automático (max(15, 1.5·√A))": "Automatic (max(15, 1.5·√A))",
    "Filtros:": "Filters:",
    "Alerta ΔZ:": "ΔZ Alert:",
    "Solo peso Thiessen > 0": "Only Thiessen weight > 0",
    "Solo automáticas (API)": "Automatic only (API)",
    "Sin evaluación de estaciones para esta cuenca.": "No station evaluation for this watershed yet.",
    "Detectar Estaciones y Thiessen": "Detect Stations & Thiessen",
    "Recalcular Pesos": "Recompute Weights",
    "Copiar Códigos DHIME": "Copy DHIME Codes",
    "Exportar Catálogo CSV": "Export Catalog CSV",
    "Pesos de Polígonos de Thiessen (%)": "Thiessen Polygon Weights (%)",
    "Diagnóstico y Advertencias": "Diagnostics & Warnings",
    "Ejecuta la detección espacial para auditar estaciones de influencia, pesos de Thiessen y consistencia altitudinal contra el MDE.": (
        "Run spatial detection to audit nearby stations, Thiessen weights, and elevation consistency against the DEM."
    ),
    # Tab 5.2
    "1. Ingesta de Precipitación Diaria — Máximos 24 h (AMS)": "1. Daily Rainfall Ingestion — 24 h Annual Maxima (AMS)",
    "Alcance activo: Precipitación máxima anual en 24 h (AMS_24h). Importa aquí los CSV/XLSX de series diarias descargados desde dhime.ideam.gov.co (con columnas Fecha y Valor; no el catálogo de estaciones de la pestaña 5.1).": (
        "Active scope: Annual maximum 24 h precipitation (AMS_24h). Import daily time-series CSV/XLSX files here (with Date and Value columns, e.g. from dhime.ideam.gov.co — not the station catalog from Tab 5.1)."
    ),
    "Importar CSV / XLSX de Precipitación (DHIME)": "Import Precipitation CSV / XLSX (DHIME)",
    "Precipitación (sensores automáticos - s54a-sgyg)": "Precipitation (automatic sensors - s54a-sgyg)",
    "Desde:": "From:",
    "Descargar API (Crudos)": "Download API (Raw)",
    "2. Criterios IDEAM / OMM-168 / MGBT (Sin Tukey Mensual)": "2. IDEAM / WMO-168 / MGBT Criteria (No Monthly Tukey)",
    "Umbrales:": "Thresholds:",
    "Faltantes ≤": "Missing ≤",
    "Relleno / B17C:": "Imputation / B17C:",
    "Regresión vecina (R² ≥ 0.70) + Mediana": "Neighbor regression (R² ≥ 0.70) + Median",
    "Solo Mediana mensual multianual": "Multi-year monthly median only",
    "MGBT α:": "MGBT α:",
    "Días secos (0 mm):": "Dry days (0 mm):",
    "Auto DHIME (omite 0 mm en días secos)": "Auto DHIME (omits 0 mm on dry days)",
    "Estricto diario (exigir ≤ N días ausentes/mes)": "Strict daily (require ≤ N missing days/month)",
    "Asumir días sin fila = 0 mm (solo meses vacíos = NaN)": "Assume unlisted days = 0 mm (empty months = NaN)",
    "Sin series temporales cargadas para esta cuenca.": "No time series loaded for this watershed yet.",
    "Depurar Series y Generar AMS 24 h": "Clean Series & Build 24 h AMS",
    "Diagnóstico Gráfico QA/QC": "QA/QC Graphic Diagnostics",
    "Ventana Concurrente (Gantt)": "Concurrent Window (Gantt)",
    "Curva de Doble Masa": "Double Mass Curve",
    "Matriz Mensual (Celdas NaN)": "Monthly Matrix (NaN Cells)",
    # Tab 5.3
    "Configuración de Máximos de Lluvia (24 h), Isoyetas e IDF": "24 h Rainfall Extremes, Isohyets & IDF Configuration",
    "Enfoque de cuenca:": "Basin approach:",
    "Enfoque B: AFH por estación + Thiessen/Isoyetas + FRA (Recomendado)": "Approach B: Per-station FFA + Thiessen/Isohyets + ARF (Recommended)",
    "Enfoque A: Serie diaria areal concurrente → AFH de cuenca": "Approach A: Concurrent areal daily series → Basin FFA",
    "Espacialización:": "Spatialization:",
    "Polígonos de Thiessen": "Thiessen Polygons",
    "Isoyetas (IDW p=2)": "Isohyets (IDW p=2)",
    "Isoyetas (Spline TPS)": "Isohyets (TPS Spline)",
    "Capas Isoyetas:": "Isohyet Layers:",
    "Todos los Tr (2–500 años)": "All Tr (2–500 yr)",
    "Opciones:": "Options:",
    "Aplicar FRA (WMO-168 si A > 25 km²)": "Apply ARF (WMO-168 if A > 25 km²)",
    "Aplicar FRA también a INVIAS": "Also apply ARF to INVIAS",
    "Desmarcado por defecto: respeta la ecuación puntual regional de INVIAS con salvedad explícita.\nActívalo si deseas reducir también INVIAS por FRA (OMM-168) en cuencas > 25 km² para comparación areal.": (
        "Unchecked by default: preserves the regional point INVIAS equation with an explicit caveat.\nEnable it to also reduce INVIAS by ARF (WMO-168) for basins > 25 km² for areal comparison."
    ),
    "Incluir estaciones en REVISIÓN": "Include stations under REVIEW",
    "Completa el paso 5.2 (AMS 24 h depuradas) para ejecutar análisis de frecuencias e IDF.": (
        "Complete step 5.2 (cleaned 24 h AMS) to run frequency analysis and IDF curves."
    ),
    "Tabla visible:": "Visible table:",
    "Cuantiles P24h (mm) — Cuenca y Estaciones": "P24h Quantiles (mm) — Basin & Stations",
    "IDF Método 1 (AFH + Campos/Bell) [mm/h]": "IDF Method 1 (FFA + Campos/Bell) [mm/h]",
    "IDF Método 2 (INVIAS Regional) [mm/h]": "IDF Method 2 (INVIAS Regional) [mm/h]",
    "Ejecutar Frecuencias, Isoyetas e IDF": "Run Frequency, Isohyets & IDF",
    "Exportar Reporte HTML": "Export HTML Report",
    "Gráficos de Frecuencia de Máximos y Curvas IDF": "Extreme Frequency & IDF Charts",
    "Curvas IDF — Método 1 (AFH + Campos/Bell)": "IDF Curves — Method 1 (FFA + Campos/Bell)",
    "Curvas IDF — Método 2 (INVIAS Regional)": "IDF Curves — Method 2 (INVIAS Regional)",
    "Frecuencia P24h(Tr) + Banda 95%": "P24h(Tr) Frequency + 95% Band",
    "Diagrama de L-Momentos (τ3 vs τ4)": "L-Moments Ratio Diagram (τ3 vs τ4)",
    # Encabezados tablas Tab 5
    "Origen": "Source",
    "Periodo": "Period",
    "Años Vál.": "Valid Yr",
    "% Falt.": "% Miss.",
    "Mes Inc.": "Inc. Mo.",
    "D. Masa R²": "D. Mass R²",
    "Estado QC": "QC Status",
    "Inc.": "Incl.",
    "Estación": "Station",
    "Entidad": "Agency",
    "Categoría": "Category",
    "Estado": "Status",
    "Instalación": "Installed",
    "Alt. (m)": "Elev. (m)",
    "Dist. (km)": "Dist. (km)",
    "Peso (%)": "Weight (%)",
    "Región / ΔZ": "Region / ΔZ",
    # --- Pestaña 6: Caudales de Diseño ---
    "Para calcular Caudales de Diseño completa: Cuenca (Paso 2), Cobertura con CN y C (Paso 3), Morfometría (Paso 4) y Curvas IDF (Paso 5).": (
        "To compute Design Discharges complete: Watershed (Step 2), Land Cover with CN & C (Step 3), Morphometrics (Step 4), and IDF Curves (Step 5)."
    ),
    "1. Parámetros Generales y Métodos Directos (Racional / Bürkli-Z. / Empírico)": (
        "1. General Parameters & Direct Methods (Rational / Bürkli-Z. / Empirical)"
    ),
    "Cuenca activa:": "Active basin:",
    "Área A: —": "Area A: —",
    "Tc de diseño:": "Design Tc:",
    "Ingresa el Tiempo de Concentración Tc (min) según tu criterio técnico de los métodos del Paso 4.": (
        "Enter the design Time of Concentration Tc (min) based on your engineering judgment from Step 4."
    ),
    "Criterio / justificación de Tc (opcional, se incluye en el HTML)": "Tc selection rationale (optional, included in HTML report)",
    "Referencia Paso 4: ejecuta Morfometría para ver la mediana y rango de Tc.": "Step 4 reference: run Morphometrics to view Tc median and range.",
    "Pendiente S:": "Slope S:",
    "P10 (24 h, Paso 5): —": "P10 (24 h, Step 5): —",
    "Coeficiente C:": "Runoff coeff. C:",
    "Paso 3 — Suárez (2001) dependiente de Tr (recomendado)": "Step 3 — Suárez (2001) Tr-dependent (recommended)",
    "Valor C constante manual": "Manual constant C value",
    "Sin coeficientes C (Suárez, 2001) cargados desde el Paso 3.": "No Suárez (2001) C coefficients loaded from Step 3.",
    "Curva IDF:": "IDF Curve:",
    "Método 1: AFH 24 h + Campos (1978) / Bell (1969)": "Method 1: 24 h FFA + Campos (1978) / Bell (1969)",
    "Método 2: Simplificado Regional INVIAS": "Method 2: Regional Simplified INVIAS",
    "2. Hidrogramas Unitarios Sintéticos (Bloques Alternos + SCS-CN)": "2. Synthetic Unit Hydrographs (Alternating Blocks + SCS-CN)",
    "Calcular Hidrogramas Unitarios (HU SCS PRF adaptativo + Snyder + Clark MDE)": (
        "Compute Synthetic Unit Hydrographs (Adaptive PRF SCS + Snyder + DEM Clark)"
    ),
    "Pérdidas SCS-CN:": "SCS-CN Losses:",
    "AMC-I — Condición seca (antecedente bajo)": "AMC-I — Dry antecedent moisture condition",
    "AMC-II — Condición normal / media (estándar NRCS)": "AMC-II — Normal / average condition (NRCS standard)",
    "AMC-III — Condición húmeda / saturada (conservadora)": "AMC-III — Wet / saturated condition (conservative)",
    "Ia = 0.20·S (NRCS clásico)": "Ia = 0.20·S (classic NRCS)",
    "Ia = 0.05·S (Woodward 2003)": "Ia = 0.05·S (Woodward 2003)",
    "CN (AMC-II) heredado automáticamente del Paso 3 (editable).": "CN (AMC-II) automatically inherited from Step 3 (editable).",
    "HU SCS (PRF):": "SCS UH (PRF):",
    "284 — Delmarva / planicie / muy alargada (baja tasa pico)": "284 — Delmarva / flat / elongated (low peak rate)",
    "484 — Estándar USDA-NRCS (relieve y forma intermedios)": "484 — Standard USDA-NRCS (intermediate relief & shape)",
    "600 — Empinada / compacta / urbana (picos súbitos)": "600 — Steep / compact / urban (flashy peaks)",
    "HU Snyder:": "Snyder UH:",
    "HU Clark (R):": "Clark UH (R):",
    "Constante de almacenamiento R de Clark (min). 0 = automático según morfología.": "Clark storage coefficient R (min). 0 = automatic from watershed morphology.",
    "Duración tormenta:": "Storm duration:",
    "Automática NRCS (≥ 24 h / 2.5·Tc — recomendada SCS-CN)": "Automatic NRCS (≥ 24 h / 2.5·Tc — recommended SCS-CN)",
    "3 h (180 min — tormenta convectiva urbana)": "3 h (180 min — urban convective storm)",
    "6 h (360 min — tormenta corta)": "6 h (360 min — short storm)",
    "12 h (720 min — tormenta intermedia)": "12 h (720 min — intermediate storm)",
    "24 h (1440 min — estándar diario)": "24 h (1440 min — standard daily)",
    "48 h (2880 min — cuenca grande)": "48 h (2880 min — large basin)",
    "Duración total de la tormenta de Bloques Alternos. Por defecto usa ≥ 24 h (calibración estándar SCS-CN / NRCS); puede elegirse 3–6 h para sensibilidad urbana.": (
        "Total duration of the Alternating Blocks storm. Defaults to ≥ 24 h (standard SCS-CN / NRCS calibration); 3–6 h can be selected for urban sensitivity."
    ),
    "Cuenca mixta:": "Mixed basin:",
    "Hidrograma Compuesto Mixto (Urbano + Natural por CN y desfase Δt)": (
        "Mixed Composite Hydrograph (Urban + Natural by CN & Δt lag)"
    ),
    "Modela por separado la subcuenca natural y la red pluvial urbana bajo la misma lluvia P(t):\nQ_total(t) = Q_natural(t) + Q_urbano(t − Δt_cauce) (NRCS NEH-630 Cap. 10).\nSe prellena automáticamente con los Pasos 3 (CLC urbano/natural) y 4 (Hidráulica Urbana).": (
        "Models the natural subbasin and urban stormwater network separately under the same storm P(t):\n"
        "Q_total(t) = Q_natural(t) + Q_urban(t − Δt_channel) (NRCS NEH-630 Ch. 10).\n"
        "Auto-populated from Step 3 (urban/natural CLC) and Step 4 (Urban Hydraulics)."
    ),
    "% Urb:": "% Urb:",
    "CN urb:": "CN urb:",
    "CN nat:": "CN nat:",
    "Tc urb:": "Tc urb:",
    "Δt cauce:": "Δt ch.:",
    "Tiempo de tránsito Δt en el tramo de cauce D8 aguas abajo del punto de descarga pluvial.": (
        "Channel travel time Δt along the D8 reach downstream of the stormwater outfall."
    ),
    "CN y curva tiempo–área MDE se heredan automáticamente de los Pasos 3 y 4.": (
        "CN and DEM time–area curve are automatically inherited from Steps 3 and 4."
    ),
    "Calcular Caudales de Diseño": "Compute Design Discharges",
    "CSV Caudales": "Discharges CSV",
    "CSV Q(t) HEC-RAS/Iber": "Q(t) CSV (HEC-RAS/Iber)",
    "Informe HTML": "HTML Report",
    "Recomendación morfológica y dictamen de métodos aparecerán aquí al cargar la cuenca o ejecutar el cálculo.": (
        "Morphological recommendation and method suitability assessment will appear here when loading a basin or running the computation."
    ),
    "Visualización de Caudales e Hidrogramas": "Discharges & Hydrographs Viewer",
    "Curva de Caudales Pico Qp(Tr)": "Peak Discharge Curve Qp(Tr)",
    "Hietograma de Diseño P(t) y Pe(t)": "Design Hyetograph P(t) & Pe(t)",
    "Hidrogramas de Crecida Q(t) + Pe(t)": "Flood Hydrographs Q(t) + Pe(t)",
    "Hidrograma Compuesto Mixto (Q_nat + Q_urb)": "Mixed Composite Hydrograph (Q_nat + Q_urb)",
    "Hidrogramas Unitarios (1 mm)": "Unit Hydrographs (1 mm)",
    # Encabezados tablas Tab 6
    "Tr\n(años)": "Tr\n(yr)",
    "Q Racional\n(m³/s)": "Q Rational\n(m³/s)",
    "Q Bürkli-Z.\n(m³/s)": "Q Bürkli-Z.\n(m³/s)",
    "Q Empírico\n(m³/s)": "Q Empirical\n(m³/s)",
    "qs Rac.\n(m³/s/km²)": "qs Rat.\n(m³/s/km²)",
    # --- Pestaña Registro ---
    "Historial consolidado de todos los pasos (sin líneas repetitivas de % de SAGA).": (
        "Consolidated log of all workflow steps (filtering repetitive SAGA % progress lines)."
    ),
    "Copiar registro": "Copy log",
    "Limpiar": "Clear",
    "El registro también queda disponible en <i>Ver → Paneles → Mensajes de Registro (pestaña HydroTorrens)</i>.": (
        "The log is also available under <i>View → Panels → Log Messages (HydroTorrens tab)</i>."
    ),
    # --- Categorías Suárez (2001) y estados de reportes ---
    "Concretos y techos": "Concrete & roofs",
    "Bosque": "Forest",
    "Pastos y parques (>75 % cobertura)": "Pastures & parks (>75% cover)",
    "Pastos y parques (<50 % cobertura)": "Pastures & parks (<50% cover)",
    "Pastos y parques (50–75 % cobertura)": "Pastures & parks (50–75% cover)",
    "Tierra cultivada": "Cultivated land",
    "Tierra descubierta / suelo desnudo": "Bare soil / exposed ground",
    "Asfalto / vías pavimentadas": "Asphalt / paved roads",
    "No aplica": "N/A",
    "TOTAL / PONDERADO CUENCA": "TOTAL / BASIN WEIGHTED",
    "Adimensional": "Dimensionless",
    "Adimensional (diseño estándar)": "Dimensionless (standard design)",
    "% del área de cuenca": "% of watershed area",
    "Territorios artificializados": "Artificial surfaces",
    "Territorios agrícolas": "Agricultural areas",
    "Bosques y áreas seminaturales": "Forests & semi-natural areas",
    "Áreas húmedas": "Wetlands",
    "Superficies de agua": "Water bodies",
    "Activa": "Active",
    "En Mantenimiento": "Maintenance",
    "Suspendida": "Suspended",
    "Sinóptica Principal": "Main Synoptic",
    "Pluviométrica": "Rain Gauge",
    "Pluviográfica": "Recording Rain Gauge",
    "Climatológica Principal": "Main Climatological",
    "Climatológica Ordinaria": "Ordinary Climatological",
    "Agrometeorológica": "Agrometeorological",
    "Exponencial": "Exponential",
    "Pareto Generalizada": "Generalized Pareto",
    "En dominio": "In domain",
    "APROBADO": "APPROVED",
    "RECHAZADO": "REJECTED",
    "REVISIÓN": "REVIEW",
    "REVISION": "REVIEW",
    "RECOMENDADO": "RECOMMENDED",
    "APTO": "SUITABLE",
    "CAUTELA": "CAUTION",
    "REFERENCIA": "REFERENCE",
    "COHERENTE": "COHERENT",
    "AMORTIGUADO": "DAMPED",
    "SUBAMORTIGUADO": "UNDERDAMPED",
    "NO APLICABLE": "NOT APPLICABLE",
    "cauces": "channels",
    "cauces/km²": "channels/km²",
    "cauces/km": "channels/km",
    "cauces / km": "channels / km",
    "conf./km²": "conf./km²",
    # --- Clases IGAC de pendiente ---
    "0–3% (Plano)": "0–3% (Flat)",
    "3–7% (Ligeramente inclinado)": "3–7% (Gently sloping)",
    "7–12% (Moderadamente inclinado)": "7–12% (Moderately sloping)",
    "12–25% (Fuertemente inclinado)": "12–25% (Strongly sloping)",
    "25–50% (Ligeramente escarpado)": "25–50% (Moderately steep)",
    "50–75% (Moderadamente escarpado)": "50–75% (Steep)",
    "> 75% (Fuertemente escarpado)": "> 75% (Very steep)",
    # --- Aplicaciones hidráulicas INVIAS / RAS (Paso 6) ---
    "Cunetas, drenaje menor y manejo temporal de aguas en obra": "Roadside gutters, minor drainage, and temporary construction dewatering",
    "Drenaje superficial menor y canales interceptores secundarios": "Minor surface drainage and secondary interceptor channels",
    "Colectores pluviales urbanos secundarios (RAS Res. 0330/2017)": "Secondary urban storm sewers (RAS Res. 0330/2017)",
    "Colectores troncales urbanos en cuencas medias (RAS)": "Trunk urban storm sewers in medium catchments (RAS)",
    "Alcantarillas transversales en vías secundarias y terciarias": "Cross culverts on secondary and tertiary roads",
    "Alcantarillas en vías primarias y box-culverts menores (INVIAS)": "Primary-highway culverts and minor box culverts (INVIAS)",
    "Box-culverts mayores, pontones y obras de protección de orillas": "Major box culverts, small bridges, and bank-protection works",
    "Puentes vehiculares, jarillones y zonificación de amenaza (INVIAS / POMCA)": "Vehicular bridges, levees, and flood hazard zoning (INVIAS / POMCA)",
    "Verificación de gálibo y socavación extrema en estribos de puentes": "Freeboard and extreme pier/abutment scour verification",
    "Verificación de seguridad extrema en infraestructura crítica y obras mayores": "Extreme safety check for critical infrastructure and major structures",
    # --- Nombres de parámetros en Tabla Maestra Morfométrica ---
    "1. Parámetros Básicos": "1. Basic Parameters",
    "2. Relieve y Pendientes": "2. Relief & Slopes",
    "3. Forma y Asimetría": "3. Shape & Asymmetry",
    "4. Red Hídrica": "4. Drainage Network",
    "5. Cauce Principal": "5. Main Channel",
    "5b. Hidráulica Urbana (Ruta Crítica)": "5b. Urban Hydraulics (Critical Path)",
    "6. Tiempos de Concentración (min)": "6. Times of Concentration (min)",
    "7. Área Umbral (S–A)": "7. Threshold Area (S–A)",
    "Área de la cuenca (A)": "Watershed area (A)",
    "Perímetro (P)": "Perimeter (P)",
    "Ancho medio de la cuenca (B)": "Mean basin width (B)",
    "Elevación máxima": "Maximum elevation",
    "Elevación mínima": "Minimum elevation",
    "Elevación media": "Mean elevation",
    "Orden de cauce (Strahler)": "Stream order (Strahler)",
    "Relieve (H)": "Total relief (H)",
    "Pendiente media de la cuenca (porcentaje)": "Mean basin slope (percent)",
    "Pendiente media de la cuenca (grados)": "Mean basin slope (degrees)",
    "Coeficiente de masividad (Km)": "Massivity coefficient (Km)",
    "Relación de relieve (Rh)": "Relief ratio (Rh)",
    "Rectángulo equivalente — lado mayor": "Equivalent rectangle — major side",
    "Rectángulo equivalente — lado menor": "Equivalent rectangle — minor side",
    "Densidad de confluencias": "Confluence density",
    "Sinuosidad media de la red": "Mean network sinuosity",
    "Elevación inicial (cabecera)": "Headwater elevation",
    "Elevación final (salida)": "Outlet elevation",
    "Gradiente del cauce principal": "Main channel gradient",
    "Sinuosidad del cauce principal": "Main channel sinuosity",
    "Pendiente del cauce — extremos (S)": "Channel slope — end-to-end (S)",
    "Pendiente media 10–85": "10–85 channel slope",
    "Pendiente compensada (Regresión lineal)": "Compensated slope (Linear regression)",
    "Pendiente compensada — RL (%)": "Compensated slope — OLS (%)",
    "Pendiente compensada (Taylor-Schwartz)": "Compensated slope (Taylor-Schwarz)",
    "Pendiente compensada — TS (%)": "Compensated slope — TS (%)",
    "Rango en dominio (Mínimo – Máximo)": "In-domain range (Min – Max)",
    "Coeficiente de almacenamiento (R, Clark)": "Storage coefficient (R, Clark)",
    "Índice de concavidad fluvial (θ, Flint)": "Fluvial concavity index (θ, Flint)",
    "Pendiente representativa sin extremos de cabecera/desembocadura": "Representative slope excluding headwater/outlet endpoints",
    "Trayectoria hidráulica más larga cabecera–salida": "Longest hydraulic path from headwater to outlet",
    "Energía potencial disponible entre divisoria y punto de salida": "Available potential energy between divide and outlet",
    "Martonne: grado de carácter montañoso por unidad de área": "Martonne: mountainous character per unit area",
    "Schumm (1956): gradiente global de energía del terreno": "Schumm (1956): overall terrain energy gradient",
    "Número de cauces continuos por km² (Horton 1945)": "Number of continuous streams per km² (Horton 1945)",
    "Horton (1945): distancia media de ladera antes de encauzarse": "Horton (1945): mean overland flow length prior to channelization",
    "Schumm (1956): área mínima requerida para sostener 1 km de cauce": "Schumm (1956): minimum basin area required to sustain 1 km of channel",
    "Faniran (1968): mayor If implica menor infiltración y mayor escorrentía": "Faniran (1968): higher If implies lower infiltration and greater runoff",
    "Ene": "Jan",
    "Abr": "Apr",
    "Ago": "Aug",
    "Dic": "Dec",
    "AMC-I\n(Seco)": "AMC-I\n(Dry)",
    "AMC-II\n(Normal)": "AMC-II\n(Normal)",
    "AMC-III\n(Húmedo)": "AMC-III\n(Wet)",
    "IC 95%": "95% CI",
    "1. Territorios artificializados": "1. Artificial surfaces",
    "2. Territorios agrícolas": "2. Agricultural areas",
    "3. Bosques y áreas seminaturales": "3. Forests & semi-natural areas",
    "4. Áreas húmedas": "4. Wetlands",
    "5. Superficies de agua": "5. Water bodies",
    "Ventura-Heras (Área)": "Ventura-Heras (Area)",
    # --- Interpretaciones MorphometricInterpreter ---
    "Microcuenca (< 1 km²): respuesta muy sensible a tormentas convectivas cortas e intensas": (
        "Micro-watershed (< 1 km²): highly sensitive to short, intense convective storms"
    ),
    "Microcuenca (1–10 km²): respuesta rápida dominada por la intensidad de lluvia y la pendiente": (
        "Micro-watershed (1–10 km²): rapid response dominated by rainfall intensity and terrain slope"
    ),
    "Cuenca pequeña (10–100 km²): interacción equilibrada entre lluvia areal y tránsito en cauces": (
        "Small watershed (10–100 km²): balanced interplay between areal rainfall and channel routing"
    ),
    "Cuenca mediana a grande (> 100 km²): mayor laminación de onda y efecto de reducción areal (FRA)": (
        "Medium-to-large watershed (> 100 km²): stronger wave attenuation and areal reduction effect (ARF)"
    ),
    "Clase I (redonda a oval redonda): aportes simultáneos a la salida; hidrograma agudo con picos altos": (
        "Class I (round to oval-round): simultaneous arrival at outlet; sharp hydrograph with high peaks"
    ),
    "Clase II (oval redonda a oval oblonga): susceptibilidad intermedia a crecidas concentradas": (
        "Class II (oval-round to oval-oblong): intermediate susceptibility to concentrated floods"
    ),
    "Clase III (oval a rectangular oblonga): retarda y lamina el pico por llegada escalonada de aportes": (
        "Class III (oval to oblong rectangular): delays and attenuates the peak via staggered tributary arrival"
    ),
    "Cuenca joven (Strahler 1952): gran masa elevada, erosión activa y respuesta torrencial energética": (
        "Young watershed (Strahler 1952): large upland mass, active erosion, and energetic torrential response"
    ),
    "Cuenca madura (Strahler 1952): equilibrio dinámico; respuesta hidrológica intermedia sin extremos": (
        "Mature watershed (Strahler 1952): dynamic equilibrium; intermediate hydrological response without extremes"
    ),
    "Cuenca vieja (Strahler 1952): relieve denudado/peneplanicie; tránsito lento con fuerte laminación": (
        "Old watershed (Strahler 1952): denuded relief/peneplain; slow routing with strong attenuation"
    ),
    "Cuenca muy alargada (Horton 1932): hidrograma ancho y pico atenuado; baja probabilidad de lluvia simultánea total": (
        "Strongly elongated basin (Horton 1932): broad hydrograph and attenuated peak; low probability of full simultaneous rainfall"
    ),
    "Cuenca moderadamente alargada (Horton 1932): atenuación moderada del pico de crecida": (
        "Moderately elongated basin (Horton 1932): moderate peak flood attenuation"
    ),
    "Cuenca oval a ensanchada (Horton 1932): concentración relativamente rápida hacia el colector": (
        "Oval to broad basin (Horton 1932): relatively rapid concentration toward the main collector"
    ),
    "Cuenca ensanchada (Horton 1932): alta tendencia a crecidas concentradas y picos súbitos": (
        "Broad basin (Horton 1932): high propensity for concentrated floods and flashy peaks"
    ),
    "Forma circular (Miller 1953): tiempos de viaje similares desde toda la divisoria; pico pronunciado": (
        "Circular shape (Miller 1953): similar travel times from the entire divide; pronounced peak"
    ),
    "Forma intermedia (Miller 1953): respuesta equilibrada entre concentración y laminación": (
        "Intermediate shape (Miller 1953): balanced response between concentration and attenuation"
    ),
    "Forma alargada (Miller 1953): retrasa el pico y distribuye el volumen de escorrentía en el tiempo": (
        "Elongated shape (Miller 1953): delays the peak and spreads runoff volume over time"
    ),
    "Cuenca circular (Schumm 1956): máxima eficiencia de evacuación y picos de crecida elevados": (
        "Circular basin (Schumm 1956): maximum drainage efficiency and elevated flood peaks"
    ),
    "Cuenca oval (Schumm 1956): eficiencia de drenaje moderada a alta": (
        "Oval basin (Schumm 1956): moderate-to-high drainage efficiency"
    ),
    "Cuenca oval alargada (Schumm 1956): flujo escalonado con menor concentración instantánea": (
        "Elongated oval basin (Schumm 1956): staggered flow with reduced instantaneous concentration"
    ),
    "Cuenca muy alargada (Schumm 1956): fuerte laminación de crecidas y mayor tiempo al pico": (
        "Strongly elongated basin (Schumm 1956): strong flood attenuation and longer time to peak"
    ),
    "Cuenca simétrica (Hare & Gardner 1985): aportes laterales balanceados desde ambas márgenes": (
        "Symmetric basin (Hare & Gardner 1985): balanced lateral inflows from both banks"
    ),
    "Drenaje pobre (Villela & Mattos 1992): alta infiltración y flujo lento en laderas; hidrograma aplanado": (
        "Poor drainage (Villela & Mattos 1992): high infiltration and slow hillslope flow; flattened hydrograph"
    ),
    "Drenaje moderado (Villela & Mattos 1992): balance adecuado entre infiltración y evacuación rápida": (
        "Moderate drainage (Villela & Mattos 1992): well-balanced infiltration and rapid evacuation"
    ),
    "Drenaje muy denso (Villela & Mattos 1992): terreno poco permeable y rápida incorporación al cauce": (
        "Very dense drainage (Villela & Mattos 1992): low-permeability terrain and rapid entry into channels"
    ),
    "Drenaje extremadamente denso (Villela & Mattos 1992): sugiere evacuación muy rápida, pero valores > 15 km/km² suelen reflejar umbral bajo de extracción de red en MDE fino": (
        "Extremely dense drainage (Villela & Mattos 1992): suggests very rapid evacuation, though values > 15 km/km² often reflect a low extraction threshold on fine DEMs"
    ),
    "Textura muy gruesa (Smith 1950): baja disección, mayor retención superficial": "Very coarse texture (Smith 1950): low dissection, greater surface retention",
    "Textura gruesa (Smith 1950): suelos permeables y respuesta moderada": "Coarse texture (Smith 1950): permeable soils and moderate response",
    "Textura moderada (Smith 1950): disección intermedia": "Moderate texture (Smith 1950): intermediate dissection",
    "Textura fina (Smith 1950): alta disección y rápida transferencia ladera–cauce": "Fine texture (Smith 1950): high dissection and rapid hillslope-to-channel transfer",
    "Textura muy fina (Smith 1950): terreno altamente disectado con rápida respuesta superficial": "Very fine texture (Smith 1950): highly dissected terrain with rapid surface response",
    "Bifurcación baja: red poco ramificada; hidrograma tiende a un pico más concentrado": "Low bifurcation: lightly branched network; hydrograph tends toward a sharper peak",
    "Rango natural típico (Strahler 1964): sin control estructural fuerte; aportes jerárquicos escalonados": "Typical natural range (Strahler 1964): no strong structural control; staggered hierarchical inflows",
    "Bifurcación alta: fuerte control estructural/geológico; tiende a hidrogramas alargados y picos bajos": "High bifurcation: strong structural/geologic control; favors elongated hydrographs and lower peaks",
    "Rugosidad baja (Melton/Strahler): baja energía potencial para crecidas torrenciales": "Low ruggedness (Melton/Strahler): low potential energy for torrential floods",
    "Rugosidad moderada a alta (Melton/Strahler): combinación significativa de relieve y disección": "Moderate-to-high ruggedness (Melton/Strahler): significant combination of relief and dissection",
    "Rugosidad muy alta (Melton/Strahler): alta susceptibilidad a crecidas rápidas y transporte de sedimentos": "Very high ruggedness (Melton/Strahler): high susceptibility to flash floods and sediment transport",
    "Horton (1945) ρ = RL/Rb: baja capacidad de almacenamiento temporal en la red de drenaje": "Horton (1945) ρ = RL/Rb: low temporary storage capacity in the drainage network",
    "Horton (1945) ρ = RL/Rb: capacidad intermedia de almacenamiento y atenuación en cauces": "Horton (1945) ρ = RL/Rb: intermediate channel storage and attenuation capacity",
    "Horton (1945) ρ = RL/Rb: alta capacidad de almacenamiento fluvial durante eventos de crecida": "Horton (1945) ρ = RL/Rb: high fluvial storage capacity during flood events",
}

# =====================================================================
# 2. REGLAS REGEX PARA TEXTOS PARAMETRIZADOS (GUI Y BLOQUES HTML)
# =====================================================================
REGEX_ES_TO_EN: tuple[tuple[re.Pattern, str], ...] = (
    # --- GUI dinámicos ---
    (re.compile(r"^Estudio:\s*(.+)$"), r"Study: \1"),
    (re.compile(r"^Mapa:\s*Consultoría Moderna(.*)$"), r"Map: Modern Consulting\1"),
    (re.compile(r"^Mapa:\s*Académico Q1(.*)$"), r"Map: Academic Q1\1"),
    (re.compile(r"^Mapa:\s*Normativo IGAC/ANLA(.*)$"), r"Map: Regulatory IGAC/ANLA\1"),
    (re.compile(r"^Tr\s*=\s*(\d+)\s*a$"), r"Tr = \1 yr"),
    (re.compile(r"^Solo Tr\s*=\s*(\d+)\s*años$"), r"Only Tr = \1 yr"),
    (
        re.compile(r"^Respaldo local offline \(CNE\) · act\. ([^ ]+) \(([^ ]+) est\.: ([^ ]+) IDEAM \+ ([^ ]+) convenios\)$"),
        r"Local offline backup (CNE) · updated \1 (\2 st.: \3 IDEAM + \4 partner)",
    ),
    (
        re.compile(r"^Resolución MDE ≈ ([^ ]+) m → Strahler sugerido = (\d+) \(evita redes sobre-extraídas en MDEs finos\)\.$"),
        r"DEM resolution ≈ \1 m → suggested Strahler = \2 (prevents over-extracted networks on fine DEMs).",
    ),
    (
        re.compile(r"^✓ CN = ([^ ]+) \(HSG ([^)]+)\) heredado automáticamente del Paso 3$"),
        r"✓ CN = \1 (HSG \2) automatically inherited from Step 3",
    ),
    (
        re.compile(r"^Seleccionado en el mapa: \(([^)]+)\)$"),
        r"Picked on map: (\1)",
    ),
    (
        re.compile(r"^CN compuesto \(HSG ([^,]+), AMC-II\) = ([^ ]+) \| AMC-I = ([^ ]+) \| AMC-III = ([^ ]+) \| S = ([^ ]+) mm \| Ia = ([^ ]+) mm(.*)$"),
        r"Composite CN (HSG \1, AMC-II) = \2 | AMC-I = \3 | AMC-III = \4 | S = \5 mm | Ia = \6 mm\7",
    ),
    (
        re.compile(r"^Área A:\s*(.+)$"),
        r"Area A: \1",
    ),
    (
        re.compile(r"^Pendiente S:\s*(.+)$"),
        r"Slope S: \1",
    ),
    (
        re.compile(r"^Referencia Paso 4:\s*(.+)$"),
        r"Step 4 reference: \1",
    ),
    (
        re.compile(r"^Tr\s*=\s*(\d+)\s*a\b(.*)$"),
        r"Tr = \1 yr\2",
    ),
    (
        re.compile(r"^Máx\. ([^ ]+) km a ([^ ]+) km$"),
        r"Max. \1 km at \2 km",
    ),
    (
        re.compile(r"^Pico W = ([^ ]+) km en x = ([^ ]+) km$"),
        r"Peak W = \1 km at x = \2 km",
    ),
    # --- Interpretaciones parametrizadas (morfometría) ---
    (
        re.compile(r"Asimetría fuerte hacia margen derecha \(Hare &(?:amp;)? Gardner 1985\): aporte lateral escalonado desde una sola margen, evitando coincidencia simultánea de ambos flancos \(posible control estructural\)"),
        "Strong asymmetry toward right bank (Hare &amp; Gardner 1985): staggered lateral inflow from one bank, preventing simultaneous coincidence from both flanks (possible structural control)",
    ),
    (
        re.compile(r"Asimetría fuerte hacia margen izquierda \(Hare &(?:amp;)? Gardner 1985\): aporte lateral escalonado desde una sola margen, evitando coincidencia simultánea de ambos flancos \(posible control estructural\)"),
        "Strong asymmetry toward left bank (Hare &amp; Gardner 1985): staggered lateral inflow from one bank, preventing simultaneous coincidence from both flanks (possible structural control)",
    ),
    (
        re.compile(r"Asimetría moderada hacia margen derecha \(Hare &(?:amp;)? Gardner 1985\): tributarios más largos en esa vertiente"),
        "Moderate asymmetry toward right bank (Hare &amp; Gardner 1985): longer tributaries on that flank",
    ),
    (
        re.compile(r"Asimetría moderada hacia margen izquierda \(Hare &(?:amp;)? Gardner 1985\): tributarios más largos en esa vertiente"),
        "Moderate asymmetry toward left bank (Hare &amp; Gardner 1985): longer tributaries on that flank",
    ),
    (
        re.compile(r"Relieve ([^()]+ \([^)]+\)) \(IGAC\): escorrentía superficial lenta con alta infiltración"),
        r"Relief \1 (IGAC): slow surface runoff with high infiltration",
    ),
    (
        re.compile(r"Relieve ([^()]+ \([^)]+\)) \(IGAC\): escorrentía moderada a rápida en laderas"),
        r"Relief \1 (IGAC): moderate-to-rapid hillslope runoff",
    ),
    (
        re.compile(r"Relieve ([^()]+ \([^)]+\)) \(IGAC\): escorrentía ladera muy rápida con alto potencial erosivo y torrencial"),
        r"Relief \1 (IGAC): very rapid hillslope runoff with high erosive and torrential potential",
    ),
    (
        re.compile(r"Cauce recto \(Schumm 1963\)([^:]*): mínima pérdida por curvatura; tránsito rápido hacia la salida"),
        r"Straight channel (Schumm 1963)\1: minimal bend loss; rapid routing to outlet",
    ),
    (
        re.compile(r"Cauce sinuoso \(Schumm 1963\)([^:]*): retardo moderado y almacenamiento temporal en curvas"),
        r"Sinuous channel (Schumm 1963)\1: moderate delay and temporary bend storage",
    ),
    (
        re.compile(r"Cauce meándrico \(Schumm 1963\)([^:]*): alarga el recorrido hidráulico, introduce pérdidas locales en curvas y frena el tránsito de la onda de crecida"),
        r"Meandering channel (Schumm 1963)\1: lengthens hydraulic path, adds bend losses, and slows flood-wave routing",
    ),
    (
        re.compile(r"Suavizado topológico \(contorno ráster crudo: ([^)]+)\)"),
        r"Topologically smoothed (raw raster boundary: \1)",
    ),
    (
        re.compile(r"Cauces continuos de Strahler \(desde (\d+) enlaces GIS\)"),
        r"Continuous Strahler streams (from \1 GIS links)",
    ),
    (
        re.compile(r"(\d+) confluencias topológicas reales"),
        r"\1 true topological confluences",
    ),
    (
        re.compile(r"^(\d+) enlaces$"),
        r"\1 links",
    ),
    (
        re.compile(r"Calculada sobre (\d+)/(\d+) métodos en dominio"),
        r"Computed over \1/\2 in-domain methods",
    ),
    (
        re.compile(r"Fuera de dominio \(flujo superficial L ≤ 0\.365 km\)"),
        "Out of domain (overland flow L ≤ 0.365 km)",
    ),
    (
        re.compile(r"Fuera de dominio \(calibrado para 65–4200 km²\)"),
        "Out of domain (calibrated for 65–4200 km²)",
    ),
    (
        re.compile(r"Fuera de dominio \(([^)]+)\)"),
        r"Out of domain (\1)",
    ),
    (
        re.compile(r"Taylor &(?:amp;)? Schwarz \(1952\): contraste ladera/cauce = ([^ ]+) \(laderas rápidas, pero el tránsito en el cauce principal frena y controla el ([^)]+)\)"),
        r"Taylor &amp; Schwarz (1952): hillslope/channel slope contrast = \1 (steep hillslopes, while main-channel routing governs \2)",
    ),
    (
        re.compile(r"Taylor &(?:amp;)? Schwarz \(1952\): contraste ladera/cauce = ([^ ]+) \(pendientes de vertiente y cauce acopladas; transferencia continua\)"),
        r"Taylor &amp; Schwarz (1952): hillslope/channel slope contrast = \1 (coupled hillslope and channel gradients; continuous transfer)",
    ),
    (
        re.compile(r"Preliminar (.*?) \(HEC-HMS; calibrar con caudal\)"),
        r"Preliminary \1 (HEC-HMS; calibrate with observed streamflow)",
    ),
    (
        re.compile(r"Relieve acentuado / montañoso \(([^,]+), Fournier 1960; adim\. = ([^)]+)\)"),
        r"Pronounced / mountainous relief (\1, Fournier 1960; dimless = \2)",
    ),
    (
        re.compile(r"No resuelto en MDE fino con knickpoints o drenaje urbano; (.*?) adoptado desde codo (.*)"),
        r"Unresolved on fine DEM with knickpoints or urban drainage; \1 adopted from \2 elbow",
    ),
)

# =====================================================================
# 3. REGLAS HTML COMPLETAS (BLOQUES DE PROSA, GUÍAS Y NARRATIVAS)
# =====================================================================
HTML_BLOCK_REGEX_ES_TO_EN: tuple[tuple[re.Pattern, str], ...] = (
    # --- 3 Guías Técnicas QTextBrowser de la interfaz (Tabs 1, 2, 3) ---
    (
        re.compile(r"<h4>1\. Corrección de Depresiones \(Fill Sinks\)</h4>\s*<p>Elimina imperfecciones del MDE.*?</p>\s*<ul>\s*<li><b>Wang &amp; Liu:</b>.*?</li>\s*<li><b>Planchon &amp; Darboux:</b>.*?</li>\s*</ul>\s*<h4>2\. Estilo de Relieve</h4>\s*<p>Combina la rampa Terrain.*?</p>\s*<h4>3\. Red Hidrológica y Suavizado de Cauces</h4>\s*<p>Genera Acumulación de Flujo.*?</p>\s*<ul>.*?</ul>\s*<h4>Siguiente paso</h4>\s*<p>Una vez generada la Red Hídrica.*?</p>", re.S),
        (
            "<h4>1. Depression Filling (Fill Sinks)</h4>"
            "<p>Removes DEM artifacts to ensure continuous hydrological flow. "
            "If your DEM was already conditioned (Wang &amp; Liu, ArcGIS Fill, or Whitebox Breach Depressions), "
            "you can uncheck <b>Apply Fill Sinks</b> to save processing time and use it directly.</p>"
            "<ul>"
            "<li><b>Wang &amp; Liu:</b> Fills depressions while enforcing a minimum drainage gradient.</li>"
            "<li><b>Planchon &amp; Darboux:</b> Iterative flooding from the DEM edges.</li>"
            "</ul>"
            "<h4>2. Relief Styling</h4>"
            "<p>Blends a Terrain color ramp and Hillshade baked into a single RGB layer. "
            "A higher hillshade strength yields a crisper topographic relief.</p>"
            "<h4>3. Drainage Network &amp; Channel Smoothing</h4>"
            "<p>Generates Flow Accumulation, Flow Direction, Strahler Order, and "
            "Drainage Network (plus Basins) from the conditioned DEM via SAGA.</p>"
            "<ul>"
            "<li><b>Deterministic 8 (D8):</b> most widely used; sharp, well-defined channels.</li>"
            "<li><b>MFD / D-Infinity:</b> better suited for diffuse hillslope flow.</li>"
            "<li><b>Strahler Threshold:</b> low values (1–2) yield a dense, detailed network; high values (5+) retain only main stems.</li>"
            "<li><b>Smooth channel geometry:</b> applies Chaikin smoothing keeping all confluence and headwater nodes strictly fixed (deviation ≤ 0.75 pixels) to remove D8 stair-stepping without leaving the valley floor.</li>"
            "<li><b>Output folder:</b> if left empty, layers are written to a system temporary folder; if specified, outputs are stored permanently there.</li>"
            "</ul>"
            "<h4>Next step</h4>"
            "<p>Once the Drainage Network is generated, move to tab \"2. Watershed Delineation\" — "
            "channels will be visible on the map so you can accurately place the pour point.</p>"
        ),
    ),
    (
        re.compile(r"<h4>Delimitación de Cuenca \(Upslope Area\)</h4>\s*<p>Calcula el área que aporta flujo.*?</p>\s*<ul>.*?</ul>\s*<p>El resultado son tres capas nuevas:.*?</p>", re.S),
        (
            "<h4>Watershed Delineation (Upslope Area)</h4>"
            "<p>Computes the contributing area draining to a user-selected pour point on the generated Drainage Network and converts it into a watershed polygon.</p>"
            "<ul>"
            "<li><b>Prerequisite:</b> run tab \"1. Drainage Network\" first — this step reuses the conditioned DEM from that run without recomputing it.</li>"
            "<li><b>Pour point:</b> click \"Pick on Map\" and select a channel on the Drainage Network layer, or enter X/Y coordinates manually (in the DEM CRS).</li>"
            "<li><b>Guided anti-confluence snap:</b> locks onto the exact channel reach under the click, infers upstream direction from the conditioned DEM, prevents capturing neighboring higher-order streams, and previews estimated area before delineation.</li>"
            "<li><b>D8 (recommended):</b> 100% consistent with the D8 Drainage Network, with zero lateral leakage into adjacent basins.</li>"
            "<li><b>MFD / D-Infinity:</b> smooth watershed edges with automatic ≥ 50% contribution filter.</li>"
            "</ul>"
            "<p>Produces three new layers: Delineated Watershed, Pour Point, and Watershed Slopes (%).</p>"
        ),
    ),
    (
        re.compile(r"<h4>Cobertura de la Tierra \(CLC Colombia\)</h4>\s*<ul>.*?</ul>\s*<p>La capa cargada es vectorial y editable.*?</p>", re.S),
        (
            "<h4>Land Cover (CORINE Land Cover / WorldCover)</h4>"
            "<ul>"
            "<li><b>IDEAM WFS (1:100,000):</b> official Colombian CORINE Land Cover (25 ha minimum mapping unit), ideal for medium and large basins (&gt; 10 km²).</li>"
            "<li><b>High-Res Hybrid (10 m + OSM):</b> recommended for <b>micro-watersheds</b> (&lt; 10 km²). Combines ESA WorldCover (10 m) with subpixel smoothing, gap-free edges, and OpenStreetMap urban/rural buildings and road footprints.</li>"
            "<li><b>Custom / Edited Vector Layer (local CLC):</b> lets you load an edited hybrid draft or custom digitized polygon layer, clip it to the watershed, and recompute areas, weighted CN (TR-55), and the HTML report in one click.</li>"
            "<li><b>Auto CN (USDA-NRCS TR-55):</b> estimates area-weighted Curve Number by Hydrologic Soil Group (HSG A–D) and syncs automatically with <b>Step 4</b> (USDA-NRCS Lag Tc) and <b>Step 6</b> (Unit Hydrographs).</li>"
            "</ul>"
            "<p>The loaded layer is an editable vector layer in QGIS with official CLC symbology for manual refinement over orthophotos or satellite imagery.</p>"
        ),
    ),
    # --- REPORTE 1: COBERTURA DE LA TIERRA ---
    (
        re.compile(r"<title>Informe de Cobertura de la Tierra \(CLC Colombia\) — (.*?)</title>"),
        r"<title>Land Cover Report (CORINE Land Cover) — \1</title>",
    ),
    (
        re.compile(r"<h1>HydroTorrens — Informe de Cobertura de la Tierra \(CLC Colombia\)</h1>"),
        "<h1>HydroTorrens — Land Cover Report (CORINE Land Cover)</h1>",
    ),
    (
        re.compile(r"<h2>2\. Distribución detallada de coberturas \(CORINE Land Cover Colombia\)</h2>"),
        "<h2>2. Detailed Land Cover Distribution (CORINE Land Cover)</h2>",
    ),
    (
        re.compile(r"La clasificación de coberturas sigue la leyenda nacional CORINE Land Cover \(CLC\) adaptada para Colombia\s+por el IDEAM \(2010\), estructurada jerárquicamente en tres niveles \(desde 5 macro-grupos en Nivel 1 hasta\s+unidades detalladas en Nivel 3\)\. La diversidad paisajística se resume mediante el índice de entropía de\s+Shannon \(<i>H</i>&prime;\), que crece conforme aumenta el número de coberturas y se equilibra su participación espacial\."),
        "Land cover classification follows the CORINE Land Cover (CLC) hierarchical legend adapted for Colombia by IDEAM (2010) across three levels (from 5 Level 1 macro-groups down to detailed Level 3 classes). Landscape diversity is summarized using the Shannon entropy index (<i>H</i>&prime;), which increases as the number of classes grows and their spatial shares become more balanced.",
    ),
    (
        re.compile(r"Sobre un área total delimitada de ([^ ]+) km² \(([^ ]+) ha\), obtenida mediante (.*?), se identificaron (\d+) categoría\(s\) homologadas a CORINE Land Cover Colombia\. La cobertura predominante es (.*?) con ([^ ]+) km² \(([^)]+)\)\. El índice de diversidad de Shannon es <i>H</i>&prime; = ([^ ]+) \(([^)]+)\)\."),
        r"Over a total delineated watershed area of \1 km² (\2 ha), derived from \3, \4 land cover classes mapped to CORINE Land Cover were identified. The dominant class is \5 covering \6 km² (\7). The Shannon diversity index is <i>H</i>&prime; = \8 (\9).",
    ),
    (
        re.compile(r"<strong>Interpretación hidrológica:</strong> Por macro-grupos Nivel 1, los bosques y áreas seminaturales cubren el ([^,]+), los territorios agrícolas el ([^,]+), y los territorios artificializados el ([^.]+)\. (.*?)</div>", re.S),
        r"<strong>Hydrological interpretation:</strong> By Level 1 macro-groups, forests and semi-natural areas cover \1, agricultural areas cover \2, and artificial surfaces cover \3. \4</div>",
    ),
    (
        re.compile(r"La fracción artificializada elevada incrementa la escorrentía directa superficial, reduce la infiltración efectiva y tiende a acortar el tiempo de concentración con picos más agudos\."),
        "The high artificialized fraction increases direct surface runoff, reduces effective infiltration, and shortens the time of concentration, producing sharper flood peaks.",
    ),
    (
        re.compile(r"El predominio de bosques y cobertura seminatural favorece la intercepción, la infiltración profunda y la regulación del caudal base, atenuando los picos de crecida\."),
        "The dominance of forests and semi-natural cover enhances canopy interception, deep infiltration, and baseflow regulation, attenuating flood peaks.",
    ),
    (
        re.compile(r"El mosaico agrícola y seminatural genera una respuesta hidrológica intermedia, sensible a la humedad antecedente del suelo y al manejo de la cobertura vegetal\."),
        "The agricultural and semi-natural mosaic yields an intermediate hydrological response sensitive to antecedent soil moisture and land management.",
    ),
    (
        re.compile(r"<h2>3\. Síntesis por macro-grupos \(Nivel 1 CLC\) e interpretación hidrológica</h2>"),
        "<h2>3. Level 1 Macro-Group Synthesis &amp; Hydrological Interpretation</h2>",
    ),
    (
        re.compile(r"<h2>4\. Estimación de Número de Curva \(USDA-NRCS TR-55 — HSG ([^)]+)\)</h2>"),
        r"<h2>4. Curve Number Estimation (USDA-NRCS TR-55 — HSG \1)</h2>",
    ),
    (
        re.compile(r"Para el Grupo Hidrológico de Suelo HSG ([^ ]+) en condición normal \(AMC-II\), se obtuvo un Número de Curva ponderado <i>CN</i><sub>II</sub> = ([^,]+), equivalente a una retención potencial máxima <i>S</i> = ([^ ]+) mm y abstracción inicial <i>I</i><sub>a</sub> = ([^ ]+) mm \((.*?)\)\. En escenarios extremos de humedad antecedente el CN varía entre ([^ ]+) \(AMC-I seco\) y ([^ ]+) \(AMC-III húmedo/saturado\)\. Nota técnica: este CN preliminar proviene de tablas USDA-NRCS TR-55 y debe validarse con cartografía edafológica local \(IGAC\) o calibración de caudales observados\."),
        r"For Hydrologic Soil Group HSG \1 under average antecedent moisture (AMC-II), the area-weighted Curve Number is <i>CN</i><sub>II</sub> = \2, corresponding to a maximum potential retention <i>S</i> = \3 mm and initial abstraction <i>I</i><sub>a</sub> = \4 mm (\5). Across extreme antecedent moisture states, CN ranges from \6 (dry AMC-I) to \7 (wet/saturated AMC-III). Technical note: this preliminary CN is derived from USDA-NRCS TR-55 lookup tables and should be validated with local soil mapping or streamflow calibration.",
    ),
    (
        re.compile(r"<h2>(\d+)\. Determinación del Coeficiente de Escorrentía <i>C</i>\(<i>T</i><sub>r</sub>\) — Suárez \(2001\)</h2>"),
        r"<h2>\1. Runoff Coefficient Determination <i>C</i>(<i>T</i><sub>r</sub>) — Suárez (2001)</h2>",
    ),
    (
        re.compile(r"La determinación del coeficiente de escorrentía <i>C</i>\(<i>T</i><sub>r</sub>\) para cada periodo de retorno se realizó mediante cruce espacial directo entre el mapa vectorial de coberturas CLC y el ráster de pendientes de la cuenca reclasificado en las dos clases de Suárez \(2001\): terreno suave \(0–7 %\) y terreno inclinado \(&gt; 7 %\)\. Cada unidad homogénea Cobertura × Pendiente se homologó a las categorías hidrológicas de Suárez \(2001\) y Chow et al\. \(1988, Tabla 15\.1\.1\), ponderando el valor compuesto de la cuenca por área aportante\. Para los periodos de retorno intermedios no tabulados en la fuente original \(<i>T</i><sub>r</sub> = 15, 20 y 200 años\) se aplicó interpolación semilogarítmica respecto a ln\(<i>T</i><sub>r</sub>\), preservando la monotonicidad creciente de la respuesta superficial conforme aumenta la magnitud de la tormenta; en la fila «Bosque · &gt; 7 % · <i>T</i><sub>r</sub> = 25 años» se aplicó la corrección documentada 0\.45 frente a la errata 0\.40\."),
        "The runoff coefficient <i>C</i>(<i>T</i><sub>r</sub>) for each return period was computed by direct spatial overlay of the CLC vector map with the watershed slope raster reclassified into the two Suárez (2001) terrain classes: gentle slope (0–7%) and steep slope (&gt; 7%). Each homogeneous Land Cover × Slope unit was mapped to Suárez (2001) and Chow et al. (1988, Table 15.1.1) hydrological classes and area-weighted across the basin. For intermediate return periods not tabulated in the original source (<i>T</i><sub>r</sub> = 15, 20, and 200 yr), semilogarithmic interpolation in ln(<i>T</i><sub>r</sub>) was applied to preserve strictly increasing surface runoff with storm magnitude; in the \"Forest · &gt; 7% · <i>T</i><sub>r</sub> = 25 yr\" row, the documented correction of 0.45 was applied instead of the 0.40 typographical erratum.",
    ),
    (
        re.compile(r"<strong>Síntesis de escorrentía por <i>T</i><sub>r</sub>:</strong> El coeficiente compuesto evoluciona desde C\(2\) = ([^ ]+) para eventos frecuentes hasta C\(10\) = ([^,]+), C\(100\) = ([^ ]+) y C\(500\) = ([^ ]+) \(incremento relativo de ([^ ]+) entre <i>T</i><sub>r</sub> = 2 y <i>T</i><sub>r</sub> = 100 años\), reflejando la reducción progresiva de las pérdidas por intercepción e infiltración durante tormentas extremas\. Esta matriz <i>C</i>\(<i>T</i><sub>r</sub>\) se transfiere directamente al Paso 6 para el cálculo de caudales de diseño por los métodos Racional y Bürkli-Ziegler\."),
        r"<strong>Runoff synthesis by <i>T</i><sub>r</sub>:</strong> The composite coefficient increases from C(2) = \1 for frequent storms to C(10) = \2, C(100) = \3, and C(500) = \4 (a relative increase of \5 between <i>T</i><sub>r</sub> = 2 and <i>T</i><sub>r</sub> = 100 yr), reflecting progressive saturation and reduced interception/infiltration losses during extreme rainfall. This <i>C</i>(<i>T</i><sub>r</sub>) matrix feeds directly into Step 6 for Rational and Bürkli-Ziegler peak discharge calculations.",
    ),
    (
        re.compile(r"\* Periodos interpolados en escala semilogarítmica ln\(<i>T</i><sub>r</sub>\) a partir de los 7 periodos base de Suárez \(2001\)\."),
        "* Return periods interpolated on a semilogarithmic ln(<i>T</i><sub>r</sub>) scale from the 7 base return periods of Suárez (2001).",
    ),
    (
        re.compile(r"<h2>(\d+)\. Referencias metodológicas verificadas</h2>"),
        r"<h2>\1. Verified Methodological References</h2>",
    ),
    # --- REPORTE 2: MORFOMETRÍA ---
    (
        re.compile(r"<title>Informe de Análisis Morfométrico — (.*?)</title>"),
        r"<title>Morphometric Analysis Report — \1</title>",
    ),
    (
        re.compile(r"<h1>HydroTorrens — Informe de Análisis Morfométrico de la Cuenca</h1>"),
        "<h1>HydroTorrens — Watershed Morphometric Analysis Report</h1>",
    ),
    (
        re.compile(r"Los índices de forma cuantifican la geometría planimétrica de la cuenca y su efecto sobre la concentración\s+de la escorrentía: el coeficiente de compacidad de Gravelius \(<i>K</i><sub>c</sub>\) compara el perímetro de la cuenca con el de\s+un círculo de igual área \(valores próximos a 1 indican formas circulares y respuestas rápidas\); el factor de\s+forma de Horton \(<span class=\"math-expr\"><i>F</i><sub>f</sub> = <i>A</i>/<i>L</i><sub>b</sub><sup>2</sup></span>\) y la relación de elongación de Schumm \(<i>R</i><sub>e</sub>\) disminuyen a medida que la cuenca se\s+alarga y lamina la onda de crecida; el factor de asimetría \(<span class=\"math-expr\"><i>A</i><sub>f</sub> = 100 &middot; <i>A</i><sub>d</sub>/<i>A</i><sub>t</sub></span>\) mide el equilibrio de área entre\s+las márgenes derecha e izquierda respecto al cauce principal; y la función de ancho <i>W</i>\(<i>x</i>\) describe cómo se\s+distribuye el área aportante a lo largo de la distancia al punto de salida\."),
        "Shape indices quantify the planimetric geometry of the watershed and its control on runoff concentration: the Gravelius compactness coefficient (<i>K</i><sub>c</sub>) compares basin perimeter to that of a circle of equal area (values near 1 indicate circular shapes and rapid response); Horton's form factor (<span class=\"math-expr\"><i>F</i><sub>f</sub> = <i>A</i>/<i>L</i><sub>b</sub><sup>2</sup></span>) and Schumm's elongation ratio (<i>R</i><sub>e</sub>) decrease as the basin becomes more elongated and attenuates the flood wave; the asymmetry factor (<span class=\"math-expr\"><i>A</i><sub>f</sub> = 100 &middot; <i>A</i><sub>d</sub>/<i>A</i><sub>t</sub></span>) measures area balance between right and left banks relative to the main channel; and the hydrological width function <i>W</i>(<i>x</i>) describes how contributing area is distributed along hydraulic flow distance to the outlet.",
    ),
    (
        re.compile(r"La cuenca presenta un coeficiente de compacidad de Gravelius <i>K</i><sub>c</sub> = ([^ ]+) \(([^)]+\)?[^)]*)\), factor de forma <i>F</i><sub>f</sub> = ([^ ]+) \(([^)]+\)?[^)]*)\) y relación de elongación <i>R</i><sub>e</sub> = ([^ ]+) \(([^)]+\)?[^)]*)\)\. El factor de asimetría de Hare y Gardner es <i>A</i><sub>f</sub> = ([^ ]+) \((.*?)\)\. La función de ancho alcanza un máximo de ([^ ]+) km a ([^ ]+) km del punto de salida \(([^)]+)\)\."),
        r"The watershed exhibits a Gravelius compactness coefficient <i>K</i><sub>c</sub> = \1 (\2), Horton form factor <i>F</i><sub>f</sub> = \3 (\4), and Schumm elongation ratio <i>R</i><sub>e</sub> = \5 (\6). The Hare &amp; Gardner asymmetry factor is <i>A</i><sub>f</sub> = \7 (\8). The width function reaches a maximum of \9 km at \10 km from the outlet (\11).",
    ),
    (
        re.compile(r"La curva hipsométrica relaciona la elevación relativa \(<i>h</i>/<i>H</i>\) con la fracción de área acumulada por encima de\s+cada cota \(<i>a</i>/<i>A</i>\)\. Su área bajo la curva define la integral hipsométrica \(<i>HI</i>, Strahler, 1952\), que ubica la\s+cuenca en fase juvenil \(<i>HI</i> &gt; 0\.60, erosión activa\), madura \(0\.35–0\.60, equilibrio dinámico\) o senil/piedemonte\s+\(<i>HI</i> &lt; 0\.35, dominio de sedimentación y tránsito lento\)\. El coeficiente orográfico de Fournier \(<span class=\"math-expr\"><i>C</i><sub>o</sub> = <i>Z</i><sub>media</sub><sup>2</sup>/<i>A</i></span>,\s+en m²/km²\) evalúa el potencial erosivo del relieve \(<i>C</i><sub>o</sub> &ge; 6 m²/km² corresponde a relieve acentuado\), mientras\s+que las clases IGAC agrupan las pendientes del terreno según su susceptibilidad a la escorrentía superficial\."),
        "The hypsometric curve relates relative elevation (<i>h</i>/<i>H</i>) to the fraction of basin area lying above each elevation contour (<i>a</i>/<i>A</i>). The area under this curve defines the hypsometric integral (<i>HI</i>, Strahler, 1952), placing the basin in a youthful (<i>HI</i> &gt; 0.60, active erosion), mature (0.35–0.60, dynamic equilibrium), or old/monadnock stage (<i>HI</i> &lt; 0.35, deposition-dominated, slow routing). Fournier's orographic coefficient (<span class=\"math-expr\"><i>C</i><sub>o</sub> = <i>Z</i><sub>mean</sub><sup>2</sup>/<i>A</i></span>, in m²/km²) assesses terrain erosive potential (<i>C</i><sub>o</sub> &ge; 6 m²/km² corresponds to pronounced mountainous relief), while IGAC slope classes categorize terrain gradients by surface runoff susceptibility.",
    ),
    (
        re.compile(r"Con un desnivel topográfico <i>H</i> = ([^ ]+) m \(entre ([^ ]+) m y ([^ ]+) m s\. n\. m\.\) y una pendiente media de ([^ ]+) \(([^)]+)\), el relieve se clasifica como (.*?)\. La integral hipsométrica <i>HI</i> = ([^ ]+) sitúa la cuenca en estado de (.*?)\. El número de rugosidad de Melton-Strahler es <i>R</i><sub>n</sub> = ([^ ]+)\."),
        r"With a total topographic relief <i>H</i> = \1 m (between \2 m and \3 m a.s.l.) and a mean slope of \4 (\5), the terrain is classified as \6. The hypsometric integral <i>HI</i> = \7 places the basin in the \8 stage. The Melton–Strahler ruggedness number is <i>R</i><sub>n</sub> = \9.",
    ),
    (
        re.compile(r"En el perfil longitudinal del cauce principal se contrastan dos pendientes equivalentes: la pendiente compensada\s+por Regresión Lineal \(RL, mínimos cuadrados ordinarios sobre distancia y elevación\), cuyo coeficiente <i>R</i><sup>2</sup> indica\s+qué tan uniforme es el descenso longitudinal, y la pendiente hidráulica equivalente de Taylor y Schwarz \(<i>S</i><sub>TS</sub>\),\s+ponderada por tiempo de tránsito \(<span class=\"math-expr\"><i>L</i><sub>i</sub>/&radic;<i>S</i><sub>i</sub></span>\) y adoptada para estimar el tiempo de concentración en cauces\s+cóncavos o de piedemonte\. La curva bi-logarítmica Pendiente–Área Acumulada \(<i>S</i>–<i>A</i>\) busca la transición física\s+entre laderas difusivas y régimen fluvial descendente \(ley de Flint, <span class=\"math-expr\"><i>S</i> = <i>k</i><sub>s</sub> &middot; <i>A</i><sup>&minus;&theta;</sup></span>, con concavidad <i>&theta;</i> &gt; 0\)\s+para estimar el área umbral de inicio de cauces \(<i>A</i><sub>u</sub>\); cuando la resolución del MDE limita dicho quiebre, la\s+curva <i>D</i><sub>d</sub>\(<i>A</i><sub>u</sub>\) aporta una referencia operativa de densidad de drenaje\."),
        "Along the main channel longitudinal profile, two equivalent gradients are contrasted: the Linear Regression (OLS) compensated slope over distance and elevation, whose <i>R</i><sup>2</sup> quantifies profile linearity, and the Taylor–Schwarz equivalent hydraulic slope (<i>S</i><sub>TS</sub>), weighted by travel time (<span class=\"math-expr\"><i>L</i><sub>i</sub>/&radic;<i>S</i><sub>i</sub></span>) and used for time-of-concentration estimates in concave or piedmont channels. The log–log Slope–Area (<i>S</i>–<i>A</i>) curve identifies the physical transition between diffusive hillslopes and the fluvial scaling regime (Flint's law, <span class=\"math-expr\"><i>S</i> = <i>k</i><sub>s</sub> &middot; <i>A</i><sup>&minus;&theta;</sup></span>, with concavity <i>&theta;</i> &gt; 0) to estimate channel-initiation threshold area (<i>A</i><sub>u</sub>); when DEM resolution or urban artifacts obscure a single break, the <i>D</i><sub>d</sub>(<i>A</i><sub>u</sub>) sensitivity curve provides an operational drainage-density reference.",
    ),
    (
        re.compile(r"La red hídrica de orden (\d+) \(Strahler\) suma (\d+) tramos con longitud total <i>L</i><sub>t</sub> = ([^ ]+) km, densidad de drenaje <i>D</i><sub>d</sub> = ([^ ]+) km/km² \((.*?)\), textura <i>D</i><sub>t</sub> = ([^ ]+) cauces/km \((.*?)\) y relación de bifurcación media <i>R</i><sub>b</sub> = ([^ ]+) \((.*?)\)\. El cauce principal \(<i>L</i><sub>c</sub> = ([^ ]+) km, sinuosidad = ([^,]+), (.*?)\) registra una pendiente compensada de Taylor-Schwartz de ([^ ]+) y por regresión lineal de ([^.]+)\."),
        r"The Strahler order-\1 drainage network comprises \2 reaches totaling <i>L</i><sub>t</sub> = \3 km, with drainage density <i>D</i><sub>d</sub> = \4 km/km² (\5), drainage texture <i>D</i><sub>t</sub> = \6 channels/km (\7), and mean bifurcation ratio <i>R</i><sub>b</sub> = \8 (\9). The main channel (<i>L</i><sub>c</sub> = \10 km, sinuosity = \11, \12) exhibits a Taylor–Schwarz compensated slope of \13 and an OLS linear-regression slope of \14.",
    ),
    (
        re.compile(r"En el MDE de alta resolución \(([^)]+)\) los picos secundarios \(knickpoints o drenaje urbano\) impiden un ajuste Flint único; por seguridad física se adopta <i>A</i><sub>u</sub> ≈ ([^ ]+) ha \(~(\d+) celdas\) desde el codo de sensibilidad <i>D</i><sub>d</sub>\(<i>A</i><sub>u</sub>\)\."),
        r"On this high-resolution DEM (\1), secondary peaks (knickpoints or urban drainage) prevent a unique Flint power-law fit; for physical reliability, <i>A</i><sub>u</sub> ≈ \2 ha (~\3 cells) is adopted from the <i>D</i><sub>d</sub>(<i>A</i><sub>u</sub>) sensitivity elbow.",
    ),
    (
        re.compile(r"El tiempo de concentración \(<i>T</i><sub>c</sub>\) representa el tiempo requerido para que una gota de lluvia caída en el punto\s+hidráulicamente más lejano alcance la salida de la cuenca\. Al existir alta dispersión entre formulaciones\s+empíricas calibradas en regiones y tamaños distintos, se unifican todos los resultados en minutos, se excluyen\s+de la estadística de consenso las ecuaciones fuera de su rango físico de calibración y se reporta la mediana\s+en dominio junto con la constante preliminar de almacenamiento lineal de Clark \(<i>R</i>\)\."),
        "The time of concentration (<i>T</i><sub>c</sub>) represents the travel time required for runoff from the hydraulically most distant point in the watershed to reach the outlet. Because empirical formulas calibrated across diverse regions and scales exhibit wide dispersion, all estimates are standardized in minutes, equations outside their physical calibration domain are excluded from the consensus statistics, and the in-domain median is reported alongside Clark's preliminary linear storage constant (<i>R</i>).",
    ),
    (
        re.compile(r"Evaluados (\d+) métodos empíricos unificados en minutos \((\d+) dentro de dominio físico\), el tiempo de concentración de consenso presenta una mediana de ([^ ]+) min \(([^)]+)\), promedio de ([^ ]+) min y rango en dominio entre ([^ ]+) y ([^ ]+) min\."),
        r"Across \1 empirical methods standardized in minutes (\2 within physical calibration domain), the consensus time of concentration yields a median of \3 min (\4), mean of \5 min, and in-domain range from \6 to \7 min.",
    ),
    (
        re.compile(r"Se excluyeron de la estadística de consenso (.*?) por encontrarse fuera de su rango empírico de calibración para esta cuenca\."),
        r"\1 were excluded from consensus statistics because they fall outside their empirical calibration range for this watershed.",
    ),
    (
        re.compile(r"Este orden de magnitud indica una respuesta hidrológica ([^.]+)\."),
        r"This order of magnitude indicates a \1 hydrological response.",
    ),
    (
        re.compile(r"Cruce geomorfológico de validación: velocidad media aparente v = <i>L</i><sub>c</sub> / <i>T</i><sub>c,med</sub> = ([^ ]+) m/s; forma ([^ ]+) \(([^)]+)\) que favorece llegada escalonada y atenúa el pico; centroide en el ([^ ]+ [^ ]+) \(([^)]+)\); cauce principal ([^ ]+) \(([^)]+)\) que alarga el recorrido y frena el tránsito en canal; contraste de pendientes ladera/cauce de ([^ ]+) \(([^)]+)\), indicando aporte rápido en vertientes pero tránsito controlado por el colector principal\. Se estima un coeficiente de almacenamiento preliminar de Clark <i>R</i> &approx; ([^ ]+) min \(([^;]+); calibrar con hidrogramas observados para diseño definitivo\)\."),
        r"Geomorphological cross-check: apparent mean velocity v = <i>L</i><sub>c</sub> / <i>T</i><sub>c,med</sub> = \1 m/s; \2 shape (\3) promoting staggered arrival and peak attenuation; centroid in the \4 (\5); \6 main channel (\7) lengthening travel distance and moderating in-channel routing; hillslope/channel slope contrast of \8 (\9), indicating rapid hillslope contribution with main-channel-controlled routing. Clark's preliminary storage coefficient is estimated as <i>R</i> &approx; \10 min (\11; calibrate against observed hydrographs for final design).",
    ),
    # --- REPORTE 3: HIDROLOGÍA / AFH / IDF ---
    (
        re.compile(r"<title>Reporte Hidrológico de Máximos 24 h e IDF — (.*?)</title>"),
        r"<title>Hydrological 24 h Extremes &amp; IDF Report — \1</title>",
    ),
    (
        re.compile(r"<h1>HydroTorrens — Análisis de Máximos de Lluvia \(24 h\) y Curvas IDF</h1>"),
        "<h1>HydroTorrens — 24 h Extreme Rainfall Frequency &amp; IDF Analysis</h1>",
    ),
    (
        re.compile(r"<h2>2\. Estación IDEAM representativa \(Modo Estación Única\)</h2>"),
        "<h2>2. Representative Gauge Station (Single-Station Mode)</h2>",
    ),
    (
        re.compile(r"Selección espacial a partir del Catálogo Nacional de Estaciones \(CNE IDEAM\) en el CRS métrico proyectado de la cuenca\. Al existir una única estación activa \(peso areal 100 %\), no aplica la partición de Thiessen ni la interpolación espacial de isoyetas; la precipitación areal de cuenca se obtiene aplicando el Factor de Reducción de Área \(FRA, OMM-168\)\."),
        "Spatial selection from the National Station Catalog (CNE IDEAM) in the watershed's projected metric CRS. Because a single active station is available (100% areal weight), Thiessen tessellation and isohyet interpolation do not apply; basin-average precipitation is obtained via the Areal Reduction Factor (ARF, WMO-168).",
    ),
    (
        re.compile(r"<strong>Síntesis técnica:</strong> La cuenca de ([^ ]+) km² dispone de una sola estación pluviométrica activa \(modo estación única, peso areal 100 %\)\. En este régimen se omiten Polígonos de Thiessen e interpolación espacial de isoyetas \(requieren N ≥ 2 estaciones\), trasladando los cuantiles puntuales a precipitación areal mediante el Factor de Reducción de Área FRA = ([^ ]+) \(OMM-168\)\."),
        r"<strong>Technical synthesis:</strong> The \1 km² watershed has a single active rain gauge (single-station mode, 100% areal weight). Under this regime, Thiessen polygons and isohyet interpolation are omitted (requiring N ≥ 2 stations), and point quantiles are scaled to areal rainfall via Areal Reduction Factor ARF = \2 (WMO-168).",
    ),
    (
        re.compile(r"<h2>3\. Depuración de series de precipitación máxima en 24 h \(QA/QC\)</h2>"),
        "<h2>3. 24 h Annual Maximum Rainfall Quality Control (QA/QC)</h2>",
    ),
    (
        re.compile(r"El control de calidad \(QA/QC\) aplica de forma estricta los criterios del IDEAM \(porcentaje global de datos\s+faltantes &le; 15 %\) y las guías OMM-168 y OMM-1203, detectando automáticamente si las descargas de DHIME\s+omiten filas en días secos \(0 mm\) para evitar clasificar días sin lluvia como datos faltantes\. Las estaciones\s+que superan el 15 % de faltantes globales se descartan de la red definitiva, recalculando los Polígonos de\s+Thiessen y la ventana temporal concurrente sobre las estaciones válidas\. Las series de máximos anuales en 24 h\s+\(AMS 24 h\) se depuran con la prueba múltiple de Grubbs-Beck \(MGBT, USGS Bulletin 17C\), que identifica valores\s+anómalamente bajos capaces de sesgar la cola superior sin recortar los máximos genuinos\. La homogeneidad\s+estadística se evalúa mediante la prueba no paramétrica de Pettitt y la consistencia regional mediante curvas\s+de Doble Masa \(valores de <i>R</i><sup>2</sup> próximos a 1 indican consistencia\)\. Cuando el periodo común\s+contiene años discontinuos en alguna estación activa, la ventana concurrente reporta el número exacto de años\s+válidos simultáneos junto con el total de huecos intermedios\."),
        "Quality control (QA/QC) strictly enforces IDEAM criteria (overall missing data &le; 15%) and WMO-168 / WMO-1203 guidelines, automatically detecting whether DHIME exports omit dry-day rows (0 mm) so zero-rain days are never misclassified as missing records. Stations exceeding 15% overall missingness are excluded from the final network, recomputing Thiessen polygons and the concurrent window on valid stations. Annual maximum 24 h series (24 h AMS) are screened with the Multiple Grubbs–Beck Test (MGBT, USGS Bulletin 17C), identifying potentially influential low outliers without trimming genuine extreme maxima. Statistical homogeneity is tested via the non-parametric Pettitt change-point test and regional consistency via Double Mass Curves (<i>R</i><sup>2</sup> near 1 indicates consistency). When the common period contains discontinuous years, the concurrent window reports both exact simultaneous valid years and intermediate gaps.",
    ),
    (
        re.compile(r"<strong>Síntesis técnica:</strong> Resumen de control de calidad sobre (\d+) estación\(es\): (\d+) aprobada\(s\), (\d+) en revisión y (\d+) rechazada\(s\)\. En la prueba no paramétrica de Pettitt \(α = 0\.05\), (\d+) serie\(s\) muestran homogeneidad estadística sin puntos de cambio significativos\."),
        r"<strong>Technical synthesis:</strong> Quality control summary across \1 station(s): \2 approved, \3 under review, and \4 rejected. Under the non-parametric Pettitt test (α = 0.05), \5 series show statistical homogeneity with no significant change points.",
    ),
    (
        re.compile(r"Se detectó un posible punto de cambio estadísticamente significativo \(no estacionariedad\) en: (.*?)\. Conviene verificar si corresponde a cambio instrumental, reubicación o tendencia climática al interpretar cuantiles de periodos de retorno altos\."),
        r"A statistically significant potential change point (non-stationarity) was detected at: \1. Verify whether it reflects instrument replacement, station relocation, or climatic trend when interpreting high-return-period quantiles.",
    ),
    (
        re.compile(r"<h2>4\. Análisis de frecuencia de máximos \(24 h\) y L-Momentos</h2>"),
        "<h2>4. 24 h Extreme Rainfall Frequency Analysis &amp; L-Moments</h2>",
    ),
    (
        re.compile(r"Cada serie AMS 24 h se ajustó a 11 distribuciones de probabilidad de valores extremos, incluyendo\s+Log-Pearson Tipo III evaluada en escala original con jacobiano 1/<i>x</i> para preservar la comparabilidad exacta\s+de la verosimilitud\. Para priorizar la precisión en periodos de retorno altos \(<i>T</i><sub>r</sub> &ge; 25 años\), la selección\s+de la función ganadora pondera la prueba de Anderson-Darling de cola superior \(<i>A</i><sub>R</sub><sup>2</sup>, Sinclair et al\., 1990;\s+Laio, 2004\) junto con Anderson-Darling global \(AD\), el criterio de información de Akaike \(AIC\) y\s+Kolmogorov-Smirnov \(KS\)\. En series cortas \(<i>n</i> &lt; 30 años\), se aplica una salvaguarda geofísica que penaliza\s+distribuciones con techo superior artificialmente acotado \(GEV con <i>&xi;</i> &lt; &minus;0\.15 o razón\s+<span class=\"math-expr\"><i>Q</i><sub>500</sub>/<i>Q</i><sub>10</sub> &lt; 1\.12</span>\),\s+evitando subestimar tormentas extremas por sesgo muestral negativo \(Martins &amp; Stedinger, 2000;\s+Papalexiou &amp; Koutsoyiannis, 2013\)\. El Factor de Reducción de Área \(FRA, OMM-168\) transforma la precipitación\s+puntual en lámina media areal cuando el área de la cuenca supera 25 km², reflejando la menor probabilidad de\s+ocurrencia simultánea de intensidades pico en toda la superficie\."),
        "Each 24 h AMS series was fitted to 11 extreme-value probability distributions, including Log-Pearson Type III evaluated in original scale with the 1/<i>x</i> Jacobian to preserve exact likelihood comparability. To prioritize accuracy at high return periods (<i>T</i><sub>r</sub> &ge; 25 yr), best-fit model selection weights the right-tail Anderson–Darling test (<i>A</i><sub>R</sub><sup>2</sup>, Sinclair et al., 1990; Laio, 2004) together with global Anderson–Darling (AD), Akaike Information Criterion (AIC), and Kolmogorov–Smirnov (KS). For short records (<i>n</i> &lt; 30 yr), a geophysical safeguard penalizes distributions with an artificially bounded upper tail (GEV with <i>&xi;</i> &lt; &minus;0.15 or ratio <span class=\"math-expr\"><i>Q</i><sub>500</sub>/<i>Q</i><sub>10</sub> &lt; 1.12</span>), preventing underestimation of extreme storms due to negative sampling bias (Martins &amp; Stedinger, 2000; Papalexiou &amp; Koutsoyiannis, 2013). The Areal Reduction Factor (ARF, WMO-168) converts point rainfall into basin-average depth when watershed area exceeds 25 km², reflecting the lower probability of simultaneous peak intensities over the entire catchment.",
    ),
    (
        re.compile(r"<h3>Evaluación comparativa de las 11 distribuciones de probabilidad \((.*?)\)</h3>"),
        r"<h3>Comparative Evaluation of 11 Probability Distributions (\1)</h3>",
    ),
    (
        re.compile(r"<h3>Resultados de la distribución de mejor ajuste y cuantiles <i>P</i><sub>24h</sub>\(<i>T</i><sub>r</sub>\)</h3>"),
        "<h3>Best-Fit Distribution Results &amp; <i>P</i><sub>24h</sub>(<i>T</i><sub>r</sub>) Quantiles</h3>",
    ),
    (
        re.compile(r"<strong>Síntesis técnica:</strong> La distribución ganadora fue (.*?) \(KS = ([^,]+), AD = ([^)]+)\)\. El cuantil de diseño <i>P</i><sub>24h</sub> para <i>T</i><sub>r</sub> = 100 años asciende a ([^ ]+) mm \(FRA aplicado = ([^)]+)\)\. La L-asimetría muestral \(τ3 = ([^)]+)\) refleja ([^.]+)\."),
        r"<strong>Technical synthesis:</strong> The best-fit distribution is \1 (KS = \2, AD = \3). The 100-year design quantile <i>P</i><sub>24h</sub> reaches \4 mm (applied ARF = \5). Sample L-skewness (τ3 = \6) indicates \7.",
    ),
    (
        re.compile(r"<h3>Estadísticos de L-Momentos muestrales \(Hosking, 1990\)</h3>"),
        "<h3>Sample L-Moment Statistics (Hosking, 1990)</h3>",
    ),
    (
        re.compile(r"<strong>Lectura del Diagrama de L-Momentos:</strong> Las curvas continuas representan familias teóricas de 3 parámetros \(GEV, Log-Normal 3P, Pearson III y Pareto Generalizada\) y los rombos representan distribuciones de 2 parámetros \(Gumbel y Exponencial\) bajo tamaño de muestra infinito\. En series finitas de una estación \(n = (\d+) años\), la variabilidad muestral desplaza el punto \(τ3 = ([^,]+), τ4 = ([^)]+)\) fuera de las líneas exactas; el diagnóstico se lee por la menor distancia vertical \|Δτ4\| hasta cada curva teórica\. Para la serie principal, la curva teórica más próxima es <strong>([^<]+)</strong> \(τ4 teórico = ([^,]+), \|Δτ4\| = ([^)]+)\), que actúa como diagnóstico geométrico complementario a las pruebas KS, AD y AIC\."),
        r"<strong>Reading the L-Moments Diagram:</strong> Solid curves represent theoretical 3-parameter families (GEV, Log-Normal 3P, Pearson III, and Generalized Pareto) and diamonds represent 2-parameter distributions (Gumbel and Exponential) under infinite sample size. In finite station records (n = \1 yr), sampling variability shifts the sample point (τ3 = \2, τ4 = \3) off the exact loci; the diagnostic is read via minimum vertical distance |Δτ4| to each curve. For the primary series, the closest theoretical curve is <strong>\4</strong> (theoretical τ4 = \5, |Δτ4| = \6), serving as a geometric complement to KS, AD, and AIC goodness-of-fit tests.",
    ),
    (
        re.compile(r"<h2>5\. Ficha técnica, serie AMS 24 h y análisis comparativo por estación</h2>"),
        "<h2>5. Station Fact Sheet, 24 h AMS Series &amp; Comparative Fit</h2>",
    ),
    (
        re.compile(r"Desglose detallado de la estación IDEAM representativa: metadatos, diagnóstico QA/QC, gráficos de serie cronológica y ajuste de frecuencias, tabla completa de máximos anuales en 24 h \(AMS\) y evaluación comparativa de las 11 distribuciones de probabilidad\."),
        "Detailed breakdown of the representative gauge station: metadata, QA/QC diagnostics, chronological series and frequency-fit charts, complete 24 h annual maxima table (AMS), and comparative evaluation of all 11 probability distributions.",
    ),
    (
        re.compile(r"<h4>Serie anual de precipitación máxima en 24 h \(AMS 24 h depurada\)</h4>"),
        "<h4>Annual Maximum 24 h Precipitation Series (Cleaned 24 h AMS)</h4>",
    ),
    (
        re.compile(r"Serie AMS 24 h detallada no disponible en caché para esta estación\."),
        "Detailed 24 h AMS series not cached for this station.",
    ),
    (
        re.compile(r"<h4>Evaluación comparativa de las 11 distribuciones de probabilidad</h4>"),
        "<h4>Comparative Evaluation of 11 Probability Distributions</h4>",
    ),
    (
        re.compile(r"<h4>Resultado de la función de mejor ajuste e intervalo de confianza \(95 %\)</h4>"),
        "<h4>Best-Fit Distribution &amp; 95% Confidence Interval</h4>",
    ),
    (
        re.compile(r"<h2>6\. Curvas Intensidad-Duración-Frecuencia \(IDF\) de cuenca</h2>"),
        "<h2>6. Watershed Intensity–Duration–Frequency (IDF) Curves</h2>",
    ),
    (
        re.compile(r"<strong>Síntesis técnica:</strong> Para una tormenta de referencia de t = (\d+) min y <i>T</i><sub>r</sub> = (\d+) años, el Método 1 \(AFH \+ Campos/Bell\) estima i = ([^ ]+) mm/h frente a i = ([^ ]+) mm/h del Método 2 \(INVIAS Regional\), con una diferencia relativa de ([^.]+)\."),
        r"<strong>Technical synthesis:</strong> For a reference storm of t = \1 min and <i>T</i><sub>r</sub> = \2 yr, Method 1 (FFA + Campos/Bell) yields i = \3 mm/h versus i = \4 mm/h from Method 2 (Regional INVIAS), a relative difference of \5.",
    ),
    (
        re.compile(r"<h3>Método 1: Cuantiles <i>P</i><sub>24h</sub> \(AFH\) \+ Campos \(1978\) y razón sub-horaria Bell \(1969\)</h3>"),
        "<h3>Method 1: <i>P</i><sub>24h</sub> Quantiles (FFA) + Campos (1978) &amp; Bell (1969) Sub-Hourly Ratio</h3>",
    ),
    (
        re.compile(r"Como las estaciones pluviométricas convencionales del IDEAM registran lluvia acumulada en 24 h,\s+los cuantiles <i>P</i><sub>24h</sub>\(<i>T</i><sub>r</sub>\) se desagregan a duraciones entre 60 y 1440 min mediante los factores\s+empíricos <i>P</i>\(<i>t</i>\)/<i>P</i>\(24 h\) de Campos \(1978\) \(con <i>f</i>\(60 min\) = 0\.30\)\. Para duraciones sub-horarias\s+de 5 a 45 min, donde Campos \(1978\) no aplica, se acopla la razón sub-horaria de Bell \(1969\),\s+<span class=\"math-expr\"><i>P</i>\(<i>t</i>\)/<i>P</i>\(60\) = \(0\.54 &middot; <i>t</i><sup>0\.25</sup> &minus; 0\.50\) / \(0\.54 &middot; 60<sup>0\.25</sup> &minus; 0\.50\)</span>, garantizando continuidad\s+física en <i>t</i> = 60 min y evitando sobrestimación artificial de intensidades cortas\."),
        "Because conventional rain gauges record accumulated 24 h rainfall, <i>P</i><sub>24h</sub>(<i>T</i><sub>r</sub>) quantiles are disaggregated to 60–1440 min durations using the empirical <i>P</i>(<i>t</i>)/<i>P</i>(24 h) ratios of Campos (1978) (with <i>f</i>(60 min) = 0.30). For sub-hourly durations from 5 to 45 min, where Campos (1978) does not apply, Bell's (1969) sub-hourly ratio <span class=\"math-expr\"><i>P</i>(<i>t</i>)/<i>P</i>(60) = (0.54 &middot; <i>t</i><sup>0.25</sup> &minus; 0.50) / (0.54 &middot; 60<sup>0.25</sup> &minus; 0.50)</span> is coupled, ensuring physical continuity at <i>t</i> = 60 min and avoiding artificial overestimation of short-duration intensities.",
    ),
    (
        re.compile(r"<h3>Método 2: Simplificado Regional INVIAS \(intensidades ponderadas por estación\)</h3>"),
        "<h3>Method 2: Simplified Regional INVIAS (Station-Weighted Intensities)</h3>",
    ),
    (
        re.compile(r"Cálculo de intensidades por estación según su región hidrológica oficial INVIAS \(R1 Andina,\s+R2 Caribe, R3 Pacífico, R4 Orinoquía\) y ponderación lineal de intensidades <i>i</i><sub>k</sub>\(<i>t</i>, <i>T</i>\) por peso\s+areal de cada estación sin promediar exponentes no lineales\."),
        "Per-station intensities computed from the official INVIAS hydrological region (R1 Andean, R2 Caribbean, R3 Pacific, R4 Orinoquía) with linear areal weighting of intensities <i>i</i><sub>k</sub>(<i>t</i>, <i>T</i>) without averaging nonlinear exponents.",
    ),
    (
        re.compile(r"Ecuación original INVIAS \(Manual de Drenaje, 2009; Vargas &amp; Díaz-Granados, 1998\): <span class=\"math-block\"><i>i</i> = \(<i>a</i> &middot; <i>T</i><sup><i>b</i></sup> &middot; <i>M</i><sup><i>d</i></sup>\) / \(<i>t</i>/60\)<sup><i>c</i></sup></span> — donde <i>i</i> es intensidad \(mm/h\), <i>T</i> es periodo de retorno \(años\), <i>M</i> es la precipitación media máxima diaria anual en 24 h \(mm\) y <i>t</i> es la duración de la tormenta \(min\)\."),
        "Original INVIAS equation (Highway Drainage Manual, 2009; Vargas &amp; Díaz-Granados, 1998): <span class=\"math-block\"><i>i</i> = (<i>a</i> &middot; <i>T</i><sup><i>b</i></sup> &middot; <i>M</i><sup><i>d</i></sup>) / (<i>t</i>/60)<sup><i>c</i></sup></span> — where <i>i</i> is intensity (mm/h), <i>T</i> is return period (yr), <i>M</i> is mean annual maximum 24 h rainfall (mm), and <i>t</i> is storm duration (min).",
    ),
    (
        re.compile(r"Región\(es\) hidrológica\(s\) asignada\(s\) a la cuenca: (.*?)\."),
        r"Assigned hydrological region(s) for the watershed: \1.",
    ),
    (
        re.compile(r"<strong>Alcance areal \(FRA\) — Método 2 INVIAS:</strong> Cuenca ≤ 25 km² \(FRA = 1\.00\): intensidades puntuales equivalentes a areales\."),
        "<strong>Areal scope (ARF) — Method 2 INVIAS:</strong> Basin ≤ 25 km² (ARF = 1.00): point intensities are equivalent to areal intensities.",
    ),
    (
        re.compile(r"<h2>7\. Referencias técnicas y metodológicas</h2>"),
        "<h2>7. Technical &amp; Methodological References</h2>",
    ),
    # --- REPORTE 4: CAUDALES DE DISEÑO ---
    (
        re.compile(r"<title>Informe Hidrológico — Caudales Método Racional \((.*?)\)</title>"),
        r"<title>Hydrological Design Discharges Report — \1</title>",
    ),
    (
        re.compile(r"<h1>HydroTorrens — Informe de Caudales de Diseño \(Racional, Bürkli-Ziegler y Empírico\)</h1>"),
        "<h1>HydroTorrens — Design Discharges Report (Rational, Bürkli-Ziegler &amp; Empirical)</h1>",
    ),
    (
        re.compile(r"El área de la cuenca \(([^)]+)\) se encuentra plenamente dentro del rango clásico recomendado por INVIAS \(2009\) y Chow et al\. \(1988\) para aplicar el Método Racional sin restricciones de laminación\."),
        r"The watershed area (\1) lies well within the classic domain recommended by INVIAS (2009) and Chow et al. (1988) for applying the Rational Method without storage-routing restrictions.",
    ),
    (
        re.compile(r"El área de la cuenca \(([^)]+)\) supera el límite clásico de 0\.80 km² pero permanece por debajo de 2\.50 km² \(rango aceptable INVIAS con cautela\); se recomienda corroborar con Hidrogramas Unitarios Sintéticos\."),
        r"The watershed area (\1) exceeds the classic 0.80 km² threshold while remaining below 2.50 km² (acceptable INVIAS range with caution); cross-checking with Synthetic Unit Hydrographs is recommended.",
    ),
    (
        re.compile(r"El área de la cuenca \(([^)]+)\) excede el dominio físico del Método Racional \(A &gt; 2\.50 km²\)\. Los métodos directos se reportan únicamente como referencia comparativa; el caudal de diseño debe adoptarse de los Hidrogramas Unitarios Sintéticos\."),
        r"The watershed area (\1) exceeds the physical domain of the Rational Method (A &gt; 2.50 km²). Direct methods are reported strictly as comparative reference; design discharges must be adopted from Synthetic Unit Hydrographs.",
    ),
    (
        re.compile(r"<h2>2\. Coeficiente de escorrentía <i>C</i>\(<i>T</i><sub>r</sub>\) — Suárez \(2001\)</h2>"),
        "<h2>2. Runoff Coefficient <i>C</i>(<i>T</i><sub>r</sub>) — Suárez (2001)</h2>",
    ),
    (
        re.compile(r"Fuente de <i>C</i>: <strong>(.*?)</strong>\.\s+El coeficiente compuesto de la cuenca se calcula como promedio ponderado por área a partir del cruce\s+espacial de las coberturas CORINE Land Cover Colombia con las clases de pendiente del terreno\s+\(0–7 % y &gt; 7 %\), conservando la dependencia con el periodo de retorno <i>T</i><sub>r</sub>\."),
        r"Source of <i>C</i>: <strong>\1</strong>. The composite watershed coefficient is computed as the area-weighted mean from the spatial overlay of CORINE Land Cover polygons with terrain slope classes (0–7% and &gt; 7%), preserving return-period dependence <i>T</i><sub>r</sub>.",
    ),
    (
        re.compile(r"\* Periodos marcados con asterisco fueron interpolados en escala semilogarítmica ln\(<i>T</i><sub>r</sub>\) a partir de los 7 periodos base de Suárez \(2001\)\. En la fila «Bosque · &gt;7 % · <i>T</i><sub>r</sub> = 25 años» se aplicó la corrección documentada 0\.45 \(Chow et al\., 1988, Tabla 15\.1\.1\) frente a la errata 0\.40 para preservar monotonicidad\."),
        "* Return periods marked with an asterisk were interpolated on a semilogarithmic ln(<i>T</i><sub>r</sub>) scale from the 7 base periods of Suárez (2001). In the \"Forest · &gt; 7% · <i>T</i><sub>r</sub> = 25 yr\" row, the documented 0.45 correction (Chow et al., 1988, Table 15.1.1) was applied instead of the 0.40 erratum to preserve monotonicity.",
    ),
    (
        re.compile(r"<h3>Desglose espacial Cobertura CLC × Pendiente \(0–7 % vs\. &gt; 7 %\)</h3>"),
        "<h3>Spatial Breakdown: CLC Land Cover × Slope (0–7% vs. &gt; 7%)</h3>",
    ),
    (
        re.compile(r"<h2>3\. Formulaciones hidrológicas, <i>T</i><sub>c</sub> de diseño e intensidades IDF</h2>"),
        "<h2>3. Hydrological Formulations, Design <i>T</i><sub>c</sub> &amp; IDF Intensities</h2>",
    ),
    (
        re.compile(r"<strong>1\) Método Racional \(SI\):</strong> (<span class=\"math-block\">.*?</span>) — con\s+<i>Q</i> en m³/s, <i>C</i> adimensional, <i>i</i> en mm/h evaluada en duración <i>t</i> = <i>T</i><sub>c</sub> y <i>A</i> en km²\."),
        r"<strong>1) Rational Method (SI):</strong> \1 — with <i>Q</i> in m³/s, dimensionless <i>C</i>, <i>i</i> in mm/h evaluated at duration <i>t</i> = <i>T</i><sub>c</sub>, and <i>A</i> in km².",
    ),
    (
        re.compile(r"<strong>2\) Método de Bürkli-Ziegler \(1880, SI consistente\):</strong>\s+(<span class=\"math-block\">.*?</span>)\s+\(equivalente a (<span class=\"math-expr\">.*?</span>)\)\. Pendiente media empleada:\s+<i>S</i> = ([^ ]+) \(([^)]+)\)\.\s+<em>Nota de verificación dimensional:</em> la constante 27\.78 de algunos textos corresponde\s+a <i>Q</i> en L/s con <i>i</i> en cm/h y <i>A</i> en ha; en m³/s con <i>i</i> en mm/h y <i>A</i> en ha la constante exacta es 0\.002778 \(= 1/360\)\."),
        r"<strong>2) Bürkli-Ziegler Method (1880, consistent SI):</strong> \1 (equivalent to \2). Mean slope used: <i>S</i> = \3 (\4). <em>Dimensional verification note:</em> the constant 27.78 cited in some textbooks applies to <i>Q</i> in L/s with <i>i</i> in cm/h and <i>A</i> in ha; in m³/s with <i>i</i> in mm/h and <i>A</i> in ha, the exact constant is 0.002778 (= 1/360).",
    ),
    (
        re.compile(r"<strong>3\) Método Empírico \(orden de magnitud\):</strong>\s+(<span class=\"math-block\">.*?</span>) — con <i>P</i><sub>10</sub> = ([^ ]+) mm\s+\(lluvia máxima 24 h para <i>T</i><sub>r</sub> = 10 años\)\. Sirve únicamente como referencia de orden de magnitud\."),
        r"<strong>3) Empirical Method (order of magnitude):</strong> \1 — with <i>P</i><sub>10</sub> = \2 mm (24 h maximum rainfall for <i>T</i><sub>r</sub> = 10 yr). Serves strictly as an order-of-magnitude benchmark.",
    ),
    (
        re.compile(r"<strong>Tiempo de concentración adoptado:</strong> <i>T</i><sub>c</sub> = ([^ ]+) min \(([^)]+)\)\.\s+Definido por criterio técnico a partir de los parámetros morfométricos del Paso 4\."),
        r"<strong>Adopted time of concentration:</strong> <i>T</i><sub>c</sub> = \1 min (\2). Selected by engineering judgment from the Step 4 morphometric analysis.",
    ),
    (
        re.compile(r"<h2>4\. Caudales pico de diseño, comparativo multimétodo y sensibilidad</h2>"),
        "<h2>4. Peak Design Discharges, Multi-Method Comparison &amp; Sensitivity</h2>",
    ),
    (
        re.compile(r"Para modelar la transformación lluvia–escorrentía con conservación exacta de masa, se construye el hietograma de diseño por el método de Bloques Alternos \(Chow et al\., 1988\) a partir de la curva IDF y se aplica la ecuación de pérdidas SCS-CN \(USDA-NRCS NEH-630, Cap\. 10\), donde (<span class=\"math-expr\">.*?</span>) mm representa la retención potencial máxima y (<span class=\"math-expr\">.*?</span>) las pérdidas iniciales\. El hietograma efectivo <i>P</i><sub>e</sub>\(<i>t</i>\) se convoluciona con tres hidrogramas unitarios complementarios: \(1\) <strong>SCS/NRCS</strong>, cuya agudeza controla el Factor de Tasa Pico \(PRF: 600 en cuencas empinadas/compactas, 484 en relieves intermedios y 284 tipo Delmarva en cuencas planas o muy alargadas\); \(2\) <strong>Snyder \(1938\)</strong>, que emplea la longitud del cauce \(<i>L</i><sub>c</sub>\) y la distancia al centroide \(<i>L</i><sub>ca</sub>\) junto con <i>C</i><sub>t</sub> \(regula el tiempo al pico: valores bajos en montaña, altos en valle\) y <i>C</i><sub>p</sub> \(regula la magnitud del pico: valores bajos en cuencas con mayor laminación\); y \(3\) <strong>Clark \(1945 / HEC-HMS\)</strong>, que separa la traslación \(curva tiempo–área derivada del MDE o sintética\) del almacenamiento lineal en cauces y planicies \(<i>R</i>\)\."),
        r"To model rainfall–runoff transformation with exact mass conservation, the design hyetograph is constructed via the Alternating Blocks method (Chow et al., 1988) from the IDF curve and routed through the SCS-CN loss equation (USDA-NRCS NEH-630, Ch. 10), where \1 mm is the maximum potential retention and \2 represents initial abstraction. The effective hyetograph <i>P</i><sub>e</sub>(<i>t</i>) is convolved with three complementary unit hydrographs: (1) <strong>SCS/NRCS</strong>, whose peakedness is controlled by the Peak Rate Factor (PRF: 600 for steep/compact basins, 484 for intermediate relief, and 284 Delmarva-type for flat or strongly elongated basins); (2) <strong>Snyder (1938)</strong>, parameterized by main-channel length (<i>L</i><sub>c</sub>) and centroidal distance (<i>L</i><sub>ca</sub>) with <i>C</i><sub>t</sub> (time-to-peak factor: low in mountains, high in valleys) and <i>C</i><sub>p</sub> (peaking factor: lower in basins with higher storage attenuation); and (3) <strong>Clark (1945 / HEC-HMS)</strong>, separating pure translation (DEM-derived or synthetic time–area curve) from linear reservoir storage routing (<i>R</i>).",
    ),
    (
        re.compile(r"<h3>Matriz de idoneidad hidrológica según morfología de la cuenca</h3>"),
        "<h3>Hydrological Method Suitability Matrix by Watershed Morphology</h3>",
    ),
    (
        re.compile(r"<strong>Dictamen morfológico:</strong> Régimen detectado: (.*?) \(([^)]+)\)\. Método\(s\) recomendado\(s\): (.*?)\. Parámetros sugeridos: PRF SCS = (\d+), Snyder <i>C</i><sub>t</sub> = ([^ ]+) / <i>C</i><sub>p</sub> = ([^,]+), Clark (<span class=\"math-expr\">.*?</span>) = ([^.]+)\."),
        r"<strong>Morphological assessment:</strong> Detected regime: \1 (\2). Recommended method(s): \3. Suggested parameters: SCS PRF = \4, Snyder <i>C</i><sub>t</sub> = \5 / <i>C</i><sub>p</sub> = \6, Clark \7 = \8.",
    ),
    (
        re.compile(r"<h3>Caudales pico, tiempos al pico y volúmenes \(Bloques Alternos \+ SCS-CN\)</h3>"),
        "<h3>Peak Discharges, Times to Peak &amp; Volumes (Alternating Blocks + SCS-CN)</h3>",
    ),
    (
        re.compile(r"<h3>Verificación física de respuesta temporal \(<i>T</i><sub>r</sub> = (\d+) años\)</h3>"),
        r"<h3>Physical Verification of Timing Response (<i>T</i><sub>r</sub> = \1 yr)</h3>",
    ),
    (
        re.compile(r"En hidrología de eventos, el intervalo entre el centroide temporal de la lluvia efectiva \(<i>t</i><sub>c,<i>P</i><sub>e</sub></sub>\) y el caudal pico del hidrograma \(<i>t</i><sub>p</sub>\) define el <strong>tiempo de rezago de la cuenca \(<i>t</i><sub>L</sub>\)</strong>\. Por su parte, el tiempo de concentración \(<i>T</i><sub>c</sub>\) representa el tiempo de viaje desde el punto hidráulicamente más lejano hasta la salida, medido en un hidrograma desde el fin de la lluvia efectiva hasta el punto de inflexión de la curva de recesión\. Bajo la relación estándar USDA-NRCS \(NEH-630, Cap\. 15\), ambas escalas temporales se vinculan mediante (<span class=\"math-expr\">.*?</span>) \(para <i>T</i><sub>c</sub> = ([^ ]+) h, <i>t</i><sub>L</sub> teórico &approx; ([^ ]+) h; banda coherente (<span class=\"math-expr\">.*?</span>) entre 0\.45 y 0\.90; centroide <i>t</i><sub>c,<i>P</i><sub>e</sub></sub> evaluado sobre el núcleo intenso de tormenta <i>P</i><sub>e</sub> &ge; 20 % del máximo con <i>t</i> &le; <i>t</i><sub>p</sub> para evitar sesgo de lluvia antecedente o posterior al pico\)\. Contrastar el rezago simulado entre los tres hidrogramas unitarios permite verificar la consistencia del almacenamiento lineal y descartar subamortiguamiento o sobreamortiguamiento\."),
        r"In event hydrology, the interval between the temporal centroid of effective rainfall (<i>t</i><sub>c,<i>P</i><sub>e</sub></sub>) and hydrograph peak time (<i>t</i><sub>p</sub>) defines the <strong>basin lag time (<i>t</i><sub>L</sub>)</strong>. Meanwhile, the time of concentration (<i>T</i><sub>c</sub>) represents travel time from the hydraulically most distant point to the outlet, measured on a hydrograph from the end of effective rainfall to the recession inflection point. Under the standard USDA-NRCS relation (NEH-630, Ch. 15), both timescales are linked by \1 (for <i>T</i><sub>c</sub> = \2 h, theoretical <i>t</i><sub>L</sub> &approx; \3 h; coherent band \4 between 0.45 and 0.90; centroid <i>t</i><sub>c,<i>P</i><sub>e</sub></sub> evaluated over the intense storm core <i>P</i><sub>e</sub> &ge; 20% of peak with <i>t</i> &le; <i>t</i><sub>p</sub> to avoid bias from antecedent or post-peak rainfall). Comparing simulated lag across all three unit hydrographs verifies linear-storage consistency and rules out underdamping or overdamping.",
    ),
    (
        re.compile(r"<strong>Síntesis técnica y selección:</strong> Para la microcuenca de ([^ ]+) km² \(([^)]+)\) y tiempo de concentración de diseño <i>T</i><sub>c</sub> = ([^ ]+) min, el Método Racional se encuentra dentro de su dominio físico de validez \(([^)]+)\) y se selecciona como método de diseño principal, con caudales pico de <i>Q</i><sub>10</sub> = ([^ ]+) m³/s \(cunetas y alcantarillas menores\), <i>Q</i><sub>50</sub> = ([^ ]+) m³/s \(box-culverts y obras de cruce secundarias\) y <i>Q</i><sub>100</sub> = ([^ ]+) m³/s \(puentes, pontones y protección de bancas\), equivalentes a un caudal específico de ([^ ]+) m³/s/km²\. Al contrastar con el método IDF comparativo \((.*?)\), para <i>T</i><sub>r</sub> = 100 años se obtiene <i>Q</i><sub>100</sub> = ([^ ]+) m³/s \(diferencia relativa de ([^)]+)\)\. Como verificación multimétodo en <i>T</i><sub>r</sub> = 100 años: Bürkli-Ziegler = ([^ ]+) m³/s \(pendiente media <i>S</i> = ([^)]+)\); Método Empírico = ([^ ]+) m³/s \(referencia con <i>P</i><sub>10</sub> = ([^)]+)\)\."),
        r"<strong>Technical synthesis &amp; selection:</strong> For this \1 km² (\2) micro-watershed with design time of concentration <i>T</i><sub>c</sub> = \3 min, the Rational Method lies within its physical validity domain (\4) and is selected as the primary design method, yielding peak discharges of <i>Q</i><sub>10</sub> = \5 m³/s (gutters and minor culverts), <i>Q</i><sub>50</sub> = \6 m³/s (box culverts and secondary crossings), and <i>Q</i><sub>100</sub> = \7 m³/s (bridges and bank protection), equivalent to a specific discharge of \8 m³/s/km². Contrasting against the comparative IDF method (\9), <i>T</i><sub>r</sub> = 100 yr yields <i>Q</i><sub>100</sub> = \10 m³/s (relative difference of \11). Multi-method verification at <i>T</i><sub>r</sub> = 100 yr: Bürkli-Ziegler = \12 m³/s (mean slope <i>S</i> = \13); Empirical Method = \14 m³/s (reference with <i>P</i><sub>10</sub> = \15).",
    ),
    (
        re.compile(r"Conforme al Manual de Drenaje para Carreteras del INVIAS \(2009\) y la Resolución 0330 de 2017 \(RAS\), las obras\s+de drenaje menor \(cunetas, zanjas de coronación y alcantarillas secundarias\) se diseñan para periodos de\s+retorno entre 10 y 25 años; los box-culverts y colectores principales, entre 25 y 50 años; y los puentes,\s+pontones, jarillones y manchas de amenaza hidrológica, para 100 años \(con verificación extraordinaria de\s+socavación y gálibo para 200 y 500 años\)\."),
        "In accordance with the INVIAS Highway Drainage Manual (2009) and Colombian Resolution 0330 of 2017 (RAS), minor drainage works (gutters, interceptor ditches, and secondary culverts) are designed for 10–25 yr return periods; box culverts and trunk storm sewers for 25–50 yr; and bridges, levees, and flood hazard delineations for 100 yr (with extreme scour and freeboard checks at 200 and 500 yr).",
    ),
    # --- Justificaciones de idoneidad en matriz HU ---
    (
        re.compile(r"A = ([^ ]+) km² ≤ 2\.5 km²: cumple plenamente las hipótesis de lluvia uniforme y almacenamiento despreciable\."),
        r"A = \1 km² ≤ 2.5 km²: fully satisfies uniform-rainfall and negligible-storage assumptions.",
    ),
    (
        re.compile(r"Óptimo para esta morfología \(([^)]+)\): combina la curva tiempo–área real del MDE con el almacenamiento lineal en cauces \(R\), reproduciendo fielmente la laminación y atenuación de onda\."),
        r"Optimal for this morphology (\1): combines the actual DEM time–area curve with linear channel storage (R), faithfully reproducing flood-wave routing and attenuation.",
    ),
    (
        re.compile(r"A = ([^ ]+) km² ≤ 4\.0 km²: dentro de rango de drenaje urbano / microcuencas pequeñas\."),
        r"A = \1 km² ≤ 4.0 km²: within urban drainage / small micro-watershed range.",
    ),
    (
        re.compile(r"Óptimo para cuencas pequeñas a medianas \(([^)]+)\); PRF sugerido = (\d+) \(([^)]+\)?[^)]*)\)\."),
        r"Optimal for small-to-medium basins (\1); suggested PRF = \2 (\3).",
    ),
    (
        re.compile(r"Snyder fue calibrado en cuencas medianas a grandes \(&gt; 25 km²\); en ([^ ]+) km² usar solo como contraste\."),
        r"Snyder was calibrated on medium-to-large basins (&gt; 25 km²); for \1 km² use strictly as a cross-check.",
    ),
    (
        re.compile(r"Ecuación preliminar solo dependiente de <i>P</i><sub>10</sub> y A \(ignora forma, pendiente y cobertura\); útil únicamente como orden de magnitud\."),
        "Preliminary equation depending only on <i>P</i><sub>10</sub> and A (ignores shape, slope, and land cover); useful strictly as an order-of-magnitude check.",
    ),
    # --- Pies de figura de Mapas Cartográficos QgsPrintLayout (Mapas 1A–4A) ---
    (
        re.compile(r"Mapa 1A\. Relieve topográfico, divisoria, red de drenaje jerarquizada por orden de Strahler y cauce principal de la cuenca (.*?) \(escala ([^,]+), ([^)]+)\)\."),
        r"Map 1A. Topographic relief, watershed divide, Strahler-ordered drainage network, and main channel of the \1 watershed (scale \2, \3).",
    ),
    (
        re.compile(r"Mapa 1B\. Mapa de pendientes del terreno en porcentaje clasificadas según rangos geomorfológicos IGAC / FAO para la cuenca (.*?) \(escala ([^,]+), ([^)]+)\)\."),
        r"Map 1B. Terrain slope map (%) classified according to IGAC / FAO geomorphological classes for the \1 watershed (scale \2, \3).",
    ),
    (
        re.compile(r"Mapa 2A\. Distribución espacial de coberturas de la tierra bajo la leyenda CORINE Land Cover Colombia en la cuenca (.*?) \(escala ([^,]+), ([^)]+)\)\."),
        r"Map 2A. Spatial distribution of land cover under the CORINE Land Cover legend for the \1 watershed (scale \2, \3).",
    ),
    (
        re.compile(r"Mapa 2B\. Distribución espacial del Número de Curva \(CN\) en condición AMC-II para el Grupo Hidrológico de Suelo ([^ ]+) \(USDA-NRCS TR-55\) en la cuenca (.*?) \(escala ([^,]+), ([^)]+)\)\."),
        r"Map 2B. Spatial distribution of Curve Number (CN) under AMC-II for Hydrologic Soil Group \1 (USDA-NRCS TR-55) in the \2 watershed (scale \3, \4).",
    ),
    (
        re.compile(r"Mapa 2C\. Distribución espacial del coeficiente de escorrentía C \(Suárez, 2001\) por cruce CLC × pendiente en la cuenca (.*?), simbolizado para Tr = 100 años con etiquetas multiperiodo C2, C10 y C100 \(escala ([^,]+), ([^)]+)\)\."),
        r"Map 2C. Spatial distribution of runoff coefficient C (Suárez, 2001) from CLC × slope overlay in the \1 watershed, symbolized for Tr = 100 yr with multi-period C2, C10, and C100 labels (scale \2, \3).",
    ),
    (
        re.compile(r"Mapa 3A\. Ubicación de la estación pluviométrica representativa IDEAM respecto a la cuenca (.*?) bajo modo de estación única \(peso 100 %\)(.*?) \(escala ([^,]+), ([^)]+)\)\."),
        r"Map 3A. Location of the representative rain gauge relative to the \1 watershed under single-station mode (100% weight)\2 (scale \3, \4).",
    ),
    (
        re.compile(r"Mapa 3A\. Partición de polígonos de Thiessen \(mediatriz de 2 estaciones activas\) y red pluviométrica IDEAM post-QC en la cuenca (.*?)(?: con mapa base.*?)? \(escala ([^,]+), ([^)]+)\)\."),
        r"Map 3A. Thiessen polygon partition (bisector of 2 active stations) and post-QC rain-gauge network for the \1 watershed (scale \2, \3).",
    ),
    (
        re.compile(r"Mapa 3A\. Red de estaciones pluviométricas IDEAM depurada tras control de calidad y polígonos de Thiessen finales \((\d+) estaciones activas\) en la cuenca (.*?)(?: con mapa base.*?)? \(escala ([^,]+), ([^)]+)\)\."),
        r"Map 3A. Quality-controlled rain-gauge network and final Thiessen polygons (\1 active stations) for the \2 watershed (scale \3, \4).",
    ),
    (
        re.compile(r"Mapa 3B\. Distribución espacial e isoyetas de precipitación máxima diaria P24h para periodo de retorno Tr = 100 años en la cuenca (.*?) \(escala ([^,]+), ([^)]+)\)\."),
        r"Map 3B. Spatial distribution and isohyets of maximum 24 h precipitation P24h for Tr = 100 yr in the \1 watershed (scale \2, \3).",
    ),
    (
        re.compile(r"Mapa 4A\. Mapa síntesis de la cuenca (.*?), red de drenaje, cauce principal y caudales de diseño adoptados \(([^)]+)\) en el punto de cierre \(escala ([^,]+), ([^)]+)\)\."),
        r"Map 4A. Synthesis map of the \1 watershed, drainage network, main channel, and adopted design discharges (\2) at the outlet (scale \3, \4).",
    ),
    # --- Pies de figura (figcaptions) en los 4 reportes ---
    (
        re.compile(r"<figcaption>Figura (\d+)\. Distribución de áreas y porcentajes por categoría oficial CORINE Land Cover Colombia\.</figcaption>"),
        r"<figcaption>Figure \1. Area and percentage distribution by official CORINE Land Cover class.</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Composición porcentual de la cuenca agrupada en los 5 macro-grupos CORINE Land Cover Nivel 1\.</figcaption>"),
        r"<figcaption>Figure \1. Basin percentage composition grouped into the 5 CORINE Land Cover Level 1 macro-groups.</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Número de Curva individual por cobertura CLC y sensibilidad a la condición de humedad antecedente \(AMC-I/II/III\)\.</figcaption>"),
        r"<figcaption>Figure \1. Individual Curve Number by CLC land cover and sensitivity to antecedent moisture condition (AMC-I/II/III).</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Evolución del coeficiente de escorrentía ponderado <i>C</i>\(<i>T</i><sub>r</sub>\) y desglose por unidad Cobertura CLC × Pendiente \(<i>T</i><sub>r</sub> = 10 vs\. 100 años\)\.</figcaption>"),
        r"<figcaption>Figure \1. Weighted runoff coefficient <i>C</i>(<i>T</i><sub>r</sub>) curve and breakdown by CLC Land Cover × Slope unit (<i>T</i><sub>r</sub> = 10 vs. 100 yr).</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Distribución del ancho equivalente de la cuenca W\(x\) en función de la distancia al punto de salida\.</figcaption>"),
        r"<figcaption>Figure \1. Spatial isodistance distribution and equivalent basin width function W(x) versus flow distance to the outlet.</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Curva hipsométrica de la cuenca frente a las referencias teóricas de Strahler \(1952\): joven, madura y vieja\.</figcaption>"),
        r"<figcaption>Figure \1. Basin hypsometric curve compared against Strahler's (1952) theoretical youthful, mature, and old reference curves.</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Distribución porcentual de área por clases geomorfológicas de pendiente IGAC \(%\)\.</figcaption>"),
        r"<figcaption>Figure \1. Percentage basin area distribution across geomorphological IGAC slope classes (%).</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Perfil longitudinal del cauce principal, recta compensada por regresión lineal \(RL\) y pendiente hidráulica equivalente de Taylor-Schwarz \(<i>S</i><sub>TS</sub>\)\.</figcaption>"),
        r"<figcaption>Figure \1. Main channel longitudinal profile, linear-regression (OLS) compensated line, and Taylor–Schwarz equivalent hydraulic slope (<i>S</i><sub>TS</sub>).</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Relación bi-logarítmica Pendiente–Área Acumulada \(S–A, Tarboton et al\., 1991; Montgomery &amp; Dietrich, 1992\) y curva complementaria de sensibilidad de densidad de drenaje <i>D</i><sub>d</sub>\(<i>A</i><sub>u</sub>\)\.</figcaption>"),
        r"<figcaption>Figure \1. Log–log Slope–Area relationship (S–A, Tarboton et al., 1991; Montgomery &amp; Dietrich, 1992) and complementary drainage-density sensitivity curve <i>D</i><sub>d</sub>(<i>A</i><sub>u</sub>).</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Comparativa de tiempos de concentración estimados por métodos empíricos \(todos unificados en minutos\)\.</figcaption>"),
        r"<figcaption>Figure \1. Comparison of times of concentration estimated by empirical methods (all standardized in minutes).</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Matriz mensual Año × Mes de máximos en 24 h; los recuadros naranja señalan celdas imputadas\.</figcaption>"),
        r"<figcaption>Figure \1. Year × Month matrix of 24 h maxima; orange boxes indicate imputed cells.</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Ajuste probabilístico ganador frente a posiciones empíricas de Weibull e intervalo de confianza al 95%\.</figcaption>"),
        r"<figcaption>Figure \1. Best-fit probability distribution against empirical Weibull plotting positions and 95% confidence band.</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Diagrama de razones de L-momentos \(τ3 vs τ4\) comparando las series muestrales con curvas teóricas \(Hosking &amp; Wallis, 1997\)\.</figcaption>"),
        r"<figcaption>Figure \1. L-moments ratio diagram (τ3 vs τ4) comparing sample series against theoretical distributions (Hosking &amp; Wallis, 1997).</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Ajuste probabilístico ganador e IC 95% \(([^)]+)\)\.</figcaption>"),
        r"<figcaption>Best-fit probability distribution &amp; 95% CI (\1).</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Curvas IDF de cuenca derivadas de cuantiles 24 h \(Campos 1978 / Bell 1969\)\.</figcaption>"),
        r"<figcaption>Figure \1. Watershed IDF curves derived from 24 h quantiles (Campos 1978 / Bell 1969).</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Curvas IDF de cuenca por método simplificado regional INVIAS ponderado\.</figcaption>"),
        r"<figcaption>Figure \1. Watershed IDF curves via weighted regional simplified INVIAS method.</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Evolución del coeficiente de escorrentía <i>C</i>\(<i>T</i><sub>r</sub>\) ponderado de la cuenca y desglose por unidad Cobertura CLC × Pendiente\.</figcaption>"),
        r"<figcaption>Figure \1. Area-weighted runoff coefficient <i>C</i>(<i>T</i><sub>r</sub>) curve and breakdown by CLC Land Cover × Slope unit.</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Comparativo de caudales pico <i>Q</i>\(<i>T</i><sub>r</sub>\) entre Método Racional, Bürkli-Ziegler y Método Empírico \(incluyendo contraste dual de curvas IDF\)\.</figcaption>"),
        r"<figcaption>Figure \1. Peak discharge comparison <i>Q</i>(<i>T</i><sub>r</sub>) across Rational, Bürkli-Ziegler, and Empirical methods (including dual IDF contrast).</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Sensibilidad del caudal pico Q\(<i>T</i><sub>r</sub> = 100 años\) frente a las formulaciones empíricas de <i>T</i><sub>c</sub> respecto al <i>T</i><sub>c</sub> elegido\.</figcaption>"),
        r"<figcaption>Figure \1. Sensitivity of peak discharge Q(<i>T</i><sub>r</sub> = 100 yr) across empirical <i>T</i><sub>c</sub> formulas relative to the adopted <i>T</i><sub>c</sub>.</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Hidrogramas triangulares del Método Racional \(<i>t</i><sub>p</sub> = <i>T</i><sub>c</sub>, tb = 2·<i>T</i><sub>c</sub>\) para periodos de retorno característicos\.</figcaption>"),
        r"<figcaption>Figure \1. Rational Method triangular hydrographs (<i>t</i><sub>p</sub> = <i>T</i><sub>c</sub>, tb = 2·<i>T</i><sub>c</sub>) for key return periods.</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Hietograma de diseño de la cuenca \(Bloques Alternos\) mostrando precipitación total P\(t\), lluvia efectiva <i>P</i><sub>e</sub>\(t\) tras pérdidas SCS-CN, láminas acumuladas y centroide temporal para <i>T</i><sub>r</sub> = 10, 50 y 100 años\.</figcaption>"),
        r"<figcaption>Figure \1. Basin design hyetograph (Alternating Blocks) showing total rainfall P(t), effective rainfall <i>P</i><sub>e</sub>(t) after SCS-CN losses, cumulative depths, and temporal centroid for <i>T</i><sub>r</sub> = 10, 50, and 100 yr.</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Comparativa de Hidrogramas Unitarios \(1 mm de lluvia efectiva\) entre Clark, Snyder y SCS/NRCS\.</figcaption>"),
        r"<figcaption>Figure \1. Comparison of Synthetic Unit Hydrographs (1 mm effective rainfall) among Clark, Snyder, and SCS/NRCS.</figcaption>",
    ),
    (
        re.compile(r"<figcaption>Figura (\d+)\. Hietograma de tormenta P\(t\) y lluvia efectiva <i>P</i><sub>e</sub>\(t\) \(panel superior\) acoplado a los hidrogramas de crecida Q\(t\) \(panel inferior\) con línea de centroide <i>P</i><sub>e</sub> para <i>T</i><sub>r</sub> = 10, 50 y 100 años\.</figcaption>"),
        r"<figcaption>Figure \1. Design storm hyetograph P(t) and effective rainfall <i>P</i><sub>e</sub>(t) (top panel) coupled to flood hydrographs Q(t) (bottom panel) with <i>P</i><sub>e</sub> centroid marker for <i>T</i><sub>r</sub> = 10, 50, and 100 yr.</figcaption>",
    ),
    # --- Miscelánea HTML con tags inline ---
    (
        re.compile(r"Caudales de diseño seleccionados — (.*?) \(<i>T</i><sub>r</sub> = 2 a 500 años\)"),
        r"Selected Design Discharges — \1 (<i>T</i><sub>r</sub> = 2 to 500 yr)",
    ),
    (
        re.compile(r"<i>P</i><sub>24h</sub> de diseño \(<i>T</i><sub>r</sub> = 100 años\)"),
        "Design <i>P</i><sub>24h</sub> (<i>T</i><sub>r</sub> = 100 yr)",
    ),
    (
        re.compile(r"<i>T</i><sub>c</sub> de diseño elegido"),
        "Selected design <i>T</i><sub>c</sub>",
    ),
    (
        re.compile(r"<i>C</i> ponderado \(<i>T</i><sub>r</sub> = 10 / 100\)"),
        "Weighted <i>C</i> (<i>T</i><sub>r</sub> = 10 / 100)",
    ),
    (
        re.compile(r"<i>C</i> ponderado cuenca"),
        "Basin weighted <i>C</i>",
    ),
    (
        re.compile(r"<i>C</i> compuesto cuenca"),
        "Basin composite <i>C</i>",
    ),
    (
        re.compile(r"<i>Q</i><sub>100</sub> Método Racional"),
        "<i>Q</i><sub>100</sub> Rational Method",
    ),
    (
        re.compile(r"<i>Q</i><sub>100</sub> Método Empírico"),
        "<i>Q</i><sub>100</sub> Empirical Method",
    ),
    (
        re.compile(r"<i>Q</i><sub>10</sub> / <i>Q</i><sub>50</sub> Racional"),
        "<i>Q</i><sub>10</sub> / <i>Q</i><sub>50</sub> Rational",
    ),
    (
        re.compile(r"<i>Q</i><sub>100</sub> HU Clark"),
        "<i>Q</i><sub>100</sub> Clark UH",
    ),
    (
        re.compile(r"<i>Q</i><sub>100</sub> HU Snyder"),
        "<i>Q</i><sub>100</sub> Snyder UH",
    ),
    (
        re.compile(r"<i>Q</i><sub>100</sub> HU SCS \(PRF=(\d+)\)"),
        r"<i>Q</i><sub>100</sub> SCS UH (PRF=\1)",
    ),
    (
        re.compile(r"<i>T</i><sub>c</sub> mediano"),
        "Median <i>T</i><sub>c</sub>",
    ),
    (
        re.compile(r"<i>T</i><sub>r</sub> \(años\)"),
        "<i>T</i><sub>r</sub> (yr)",
    ),
    (
        re.compile(r"<i>Q</i> Racional \(m³/s\)"),
        "<i>Q</i> Rational (m³/s)",
    ),
    (
        re.compile(r"<i>Q</i> Rac\. \(L/s\)"),
        "<i>Q</i> Rat. (L/s)",
    ),
    (
        re.compile(r"<i>Q</i> Empírico \(m³/s\)"),
        "<i>Q</i> Empirical (m³/s)",
    ),
    (
        re.compile(r"<i>Q</i> Rac\. Comp\. \(m³/s\)"),
        "<i>Q</i> Comp. Rat. (m³/s)",
    ),
    (
        re.compile(r"<i>Q</i> seleccionado — Racional \(m³/s\)"),
        "Selected <i>Q</i> — Rational (m³/s)",
    ),
    (
        re.compile(r"<i>Q</i> seleccionado — ([^<]+)"),
        r"Selected <i>Q</i> — \1",
    ),
    (
        re.compile(r"Corroboración HU Clark \(m³/s\)"),
        "Clark UH Cross-Check (m³/s)",
    ),
    (
        re.compile(r"Corroboración HU SCS \(m³/s\)"),
        "SCS UH Cross-Check (m³/s)",
    ),
    (
        re.compile(r"Centroide <i>P</i><sub>e</sub> \(h\)"),
        "<i>P</i><sub>e</sub> Centroid (h)",
    ),
    (
        re.compile(r"Pico <i>t</i><sub>p</sub> \(h\)"),
        "Peak <i>t</i><sub>p</sub> (h)",
    ),
    (
        re.compile(r"Rezago <i>t</i><sub>L</sub> \(h\)"),
        "Lag <i>t</i><sub>L</sub> (h)",
    ),
    (
        re.compile(r"Razón <i>t</i><sub>L</sub>/<i>T</i><sub>c</sub>"),
        "Ratio <i>t</i><sub>L</sub>/<i>T</i><sub>c</sub>",
    ),
    (
        re.compile(r"<i>T</i><sub>c</sub> implícito \(h\)"),
        "Implied <i>T</i><sub>c</sub> (h)",
    ),
    (
        re.compile(r"<i>A</i><sub>R</sub><sup>2</sup> \(sup\.\)"),
        "<i>A</i><sub>R</sub><sup>2</sup> (tail)",
    ),
    (
        re.compile(r"Doble Masa <i>R</i><sup>2</sup>"),
        "Double Mass <i>R</i><sup>2</sup>",
    ),
    (
        re.compile(r"Diversidad Shannon \(<i>H</i>&prime;\)"),
        "Shannon Diversity (<i>H</i>&prime;)",
    ),
    (
        re.compile(r"Retención potencial \(<i>S</i>\)"),
        "Potential Retention (<i>S</i>)",
    ),
    (
        re.compile(r"Retención potencial máxima \(([^)]+)\)"),
        r"Maximum potential retention (\1)",
    ),
    (
        re.compile(r"Abstracción inicial \(([^)]+)\)"),
        r"Initial abstraction (\1)",
    ),
    (
        re.compile(r"Longitud de la cuenca \(<i>L</i><sub>b</sub>\)"),
        "Basin axial length (<i>L</i><sub>b</sub>)",
    ),
    (
        re.compile(r"Integral hipsométrica \(<i>HI</i>\)"),
        "Hypsometric integral (<i>HI</i>)",
    ),
    (
        re.compile(r"Número de rugosidad \(<i>R</i><sub>n</sub>\)"),
        "Ruggedness number (<i>R</i><sub>n</sub>)",
    ),
    (
        re.compile(r"Coeficiente orográfico \(<i>C</i><sub>o</sub> — Fournier 1960\)"),
        "Orographic coefficient (<i>C</i><sub>o</sub> — Fournier 1960)",
    ),
    (
        re.compile(r"Coeficiente orográfico relativo \(<i>C</i><sub>o</sub>,rel\)"),
        "Relative orographic coefficient (<i>C</i><sub>o</sub>,rel)",
    ),
    (
        re.compile(r"Coeficiente de compacidad de Gravelius \(<i>K</i><sub>c</sub>\)"),
        "Gravelius compactness coefficient (<i>K</i><sub>c</sub>)",
    ),
    (
        re.compile(r"Factor de forma \(<i>F</i><sub>f</sub>\) — Horton \(1932\)"),
        "Form factor (<i>F</i><sub>f</sub>) — Horton (1932)",
    ),
    (
        re.compile(r"Relación de elongación \(<i>R</i><sub>e</sub>\) — Schumm \(1956\)"),
        "Elongation ratio (<i>R</i><sub>e</sub>) — Schumm (1956)",
    ),
    (
        re.compile(r"Relación de circularidad \(<i>R</i><sub>c</sub>\) — Miller \(1953\)"),
        "Circularity ratio (<i>R</i><sub>c</sub>) — Miller (1953)",
    ),
    (
        re.compile(r"Factor de asimetría \(<i>A</i><sub>f</sub>\)"),
        "Asymmetry factor (<i>A</i><sub>f</sub>)",
    ),
    (
        re.compile(r"Relación de ajuste / Fitness Ratio \(<i>R</i><sub>f</sub>\)"),
        "Fitness Ratio (<i>R</i><sub>f</sub>)",
    ),
    (
        re.compile(r"Índice de alargamiento \(<i>I</i><sub>a</sub>\)"),
        "Elongation index (<i>I</i><sub>a</sub>)",
    ),
    (
        re.compile(r"Mayor <i>I</i><sub>a</sub> indica mayor alargamiento y respuesta escalonada"),
        "Higher <i>I</i><sub>a</sub> indicates greater elongation and staggered response",
    ),
    (
        re.compile(r"Número total de cauces \(<i>N</i><sub>u</sub>\)"),
        "Total number of streams (<i>N</i><sub>u</sub>)",
    ),
    (
        re.compile(r"Longitud total de cauces \(<i>L</i><sub>t</sub>\)"),
        "Total stream length (<i>L</i><sub>t</sub>)",
    ),
    (
        re.compile(r"Longitud media de cauces \(<i>L</i><sub>m</sub>\)"),
        "Mean stream length (<i>L</i><sub>m</sub>)",
    ),
    (
        re.compile(r"Densidad de drenaje \(<i>D</i><sub>d</sub>\)"),
        "Drainage density (<i>D</i><sub>d</sub>)",
    ),
    (
        re.compile(r"Frecuencia de cauces \(<i>F</i><sub>s</sub>\)"),
        "Stream frequency (<i>F</i><sub>s</sub>)",
    ),
    (
        re.compile(r"Textura de drenaje \(<i>D</i><sub>t</sub>\)"),
        "Drainage texture (<i>D</i><sub>t</sub>)",
    ),
    (
        re.compile(r"Intensidad de drenaje \(<i>I</i><sub>d</sub>\)"),
        "Drainage intensity (<i>I</i><sub>d</sub>)",
    ),
    (
        re.compile(r"Longitud del flujo superficial \(<i>L</i><sub>o</sub>\)"),
        "Length of overland flow (<i>L</i><sub>o</sub>)",
    ),
    (
        re.compile(r"Constante de mantenimiento del cauce \(C\)"),
        "Constant of channel maintenance (C)",
    ),
    (
        re.compile(r"Número de infiltración \(<i>I</i><sub>f</sub>\)"),
        "Infiltration number (<i>I</i><sub>f</sub>)",
    ),
    (
        re.compile(r"Relación de bifurcación media \(<i>R</i><sub>b</sub>\)"),
        "Mean bifurcation ratio (<i>R</i><sub>b</sub>)",
    ),
    (
        re.compile(r"Coeficiente de almacenamiento de red \(ρ, Horton\)"),
        "Network storage coefficient (ρ, Horton)",
    ),
    (
        re.compile(r"Orden (\d+): <i>N</i><sub>u</sub> / longitud"),
        r"Order \1: <i>N</i><sub>u</sub> / length",
    ),
    (
        re.compile(r"Longitud del cauce principal \(<i>L</i><sub>c</sub>\)"),
        "Main channel length (<i>L</i><sub>c</sub>)",
    ),
    (
        re.compile(r"Longitud al centroide \(<i>L</i><sub>ca</sub>\)"),
        "Centroidal channel length (<i>L</i><sub>ca</sub>)",
    ),
    (
        re.compile(r"Pendiente hidráulica equivalente usada en el cálculo de <i>T</i><sub>c</sub>"),
        "Equivalent hydraulic slope used for <i>T</i><sub>c</sub> estimation",
    ),
    (
        re.compile(r"Mediana de <i>T</i><sub>c</sub> \(referencia\)"),
        "Median <i>T</i><sub>c</sub> (reference)",
    ),
    (
        re.compile(r"Promedio de <i>T</i><sub>c</sub>"),
        "Mean <i>T</i><sub>c</sub>",
    ),
    (
        re.compile(r"Área umbral de inicio de cauces \(<i>A</i><sub>u</sub>\)"),
        "Channel-initiation threshold area (<i>A</i><sub>u</sub>)",
    ),
    (
        re.compile(r"Índice de inclinación fluvial \(<i>k</i><sub>s</sub>, Flint\)"),
        "Fluvial steepness index (<i>k</i><sub>s</sub>, Flint)",
    ),
    (
        re.compile(r"Generado automáticamente por HydroTorrens ([^ ]+) para QGIS 4\.x \(Qt6\) — Uso técnico y académico\."),
        r"Automatically generated by HydroTorrens \1 for QGIS 4.x (Qt6) — Technical and academic use.",
    ),
    (
        re.compile(r"(\d+\.\d+) km² \(~(\d+) celdas MDE\) · ventana física \[([^\]]+)\] · MDE de alta resolución \(([^)]+)\): se filtraron picos secundarios \(knickpoints o artefactos urbanos\) en la cola S–A; se adopta como referencia operativa el codo de sensibilidad <i>D</i><sub>d</sub>\(<i>A</i><sub>u</sub>\) dentro de la ventana física\."),
        r"\1 km² (~\2 DEM cells) · physical window [\3] · High-resolution DEM (\4): secondary peaks (knickpoints or urban artifacts) in the S–A tail were filtered; the <i>D</i><sub>d</sub>(<i>A</i><sub>u</sub>) sensitivity elbow within the physical window is adopted as operational reference.",
    ),
    (
        re.compile(r"\(centroide en tercio medio\): distribución de masa equilibrada sobre el hidrograma"),
        "(centroid in middle third): balanced mass distribution over the hydrograph",
    ),
    (
        re.compile(r"\(centroide cercano a la salida\): acelera la rama ascendente y eleva el caudal pico"),
        "(centroid near outlet): accelerates rising limb and increases peak discharge",
    ),
    (
        re.compile(r"\(centroide en cabecera\): retrasa el tiempo al pico y favorece laminación en canal"),
        "(centroid near headwaters): delays time to peak and enhances in-channel attenuation",
    ),
    (
        re.compile(r"Distancia axial salida–divisoria \(Horton 1932\)"),
        "Outlet-to-divide axial distance (Horton 1932)",
    ),
    (
        re.compile(r"eficiencia longitudinal del colector"),
        "longitudinal collector efficiency",
    ),
)

# =====================================================================
# 4. FRASES MULTI-PALABRA SEGURAS ES -> EN (SIN SPANGLISH)
# =====================================================================
PHRASE_ES_TO_EN: tuple[tuple[str, str], ...] = (
    # Títulos y encabezados de reporte
    ("Autoría técnica:", "Technical authorship:"),
    ("Generado automáticamente por HydroTorrens", "Automatically generated by HydroTorrens"),
    ("Uso técnico y académico.", "Technical and academic use."),
    ("Generado:", "Generated:"),
    ("Contenido", "Contents"),
    ("Índice del informe morfométrico", "Morphometric report contents"),
    ("Índice del informe de cobertura", "Land cover report contents"),
    ("Índice del informe de caudales", "Design discharges report contents"),
    ("Índice del reporte", "Report contents"),
    ("Resumen ejecutivo e indicadores principales", "Executive summary & key indicators"),
    ("Indicadores principales de cobertura", "Key land cover indicators"),
    ("1. Resumen ejecutivo", "1. Executive Summary"),
    ("2. Distribución detallada CLC", "2. Detailed CLC Distribution"),
    ("3. Macro-grupos Nivel 1", "3. Level 1 Macro-Groups"),
    ("4. Número de Curva (SCS-CN)", "4. Curve Number (SCS-CN)"),
    ("5. Coeficiente ", "5. Runoff Coefficient "),
    ("2. Coeficiente ", "2. Runoff Coefficient "),
    ("2. Forma y función de ancho", "2. Basin Shape & Width Function"),
    ("2. Análisis de forma, asimetría y función de ancho", "2. Basin Shape, Asymmetry & Width Function Analysis"),
    ("3. Relieve e hipsometría", "3. Relief & Hypsometry"),
    ("3. Relieve, pendientes IGAC y ciclo geomorfológico (Curva Hipsométrica)", "3. Relief, IGAC Slopes & Geomorphic Cycle (Hypsometric Curve)"),
    ("4. Red hídrica y área umbral", "4. Drainage Network & Threshold Area"),
    ("4. Red hídrica, cauce principal y Curva de Área Umbral", "4. Drainage Network, Main Channel & Threshold Area Curve"),
    ("5. Tiempos de concentración", "5. Times of Concentration"),
    ("5. Análisis comparativo de Tiempos de Concentración (en minutos)", "5. Comparative Time of Concentration Analysis (minutes)"),
    ("6. Tabla maestra de parámetros morfométricos", "6. Master Table of Morphometric Parameters"),
    ("6. Tabla maestra de parámetros", "6. Master Parameter Table"),
    ("2. Estación representativa", "2. Representative Station"),
    ("3. Depuración AMS 24 h", "3. 24 h AMS Cleaning"),
    ("4. Frecuencias y L-Momentos", "4. Frequency & L-Moments"),
    ("5. Fichas por estación y AMS", "5. Station Fact Sheets & AMS"),
    ("6. Curvas IDF duales", "6. Dual IDF Curves"),
    ("7. Referencias técnicas", "7. Technical References"),
    ("3. Ecuaciones, ", "3. Equations, "),
    (" e IDF", " & IDF"),
    ("4. Caudales pico y comparativo", "4. Peak Discharges & Comparison"),
    ("5. Hidrogramas unitarios y recomendación", "5. Unit Hydrographs & Recommendation"),
    ("5. Hidrogramas unitarios sintéticos y recomendación morfológica", "5. Synthetic Unit Hydrographs & Morphological Recommendation"),
    ("6. Selección del caudal de diseño y criterios hidráulicos (INVIAS / RAS)", "6. Design Discharge Selection & Hydraulic Criteria (INVIAS / RAS)"),
    ("5. Selección del caudal de diseño y criterios hidráulicos (INVIAS / RAS)", "5. Design Discharge Selection & Hydraulic Criteria (INVIAS / RAS)"),
    ("6. Selección del caudal de diseño", "6. Design Discharge Selection"),
    ("7. Referencias verificadas", "7. Verified References"),
    ("7. Referencias bibliográficas verificadas", "7. Verified Bibliographic References"),
    ("6. Referencias verificadas", "6. Verified References"),
    ("6. Referencias bibliográficas verificadas", "6. Verified Bibliographic References"),
    ("5. Referencias verificadas", "5. Verified References"),
    # KPIs, celdas y etiquetas técnicas
    ("Área de la cuenca", "Watershed area"),
    ("Área en hectáreas", "Area in hectares"),
    ("Cobertura dominante", "Dominant land cover"),
    ("Clases CLC identificadas", "CLC classes identified"),
    ("Fracción impermeable est.", "Est. impervious fraction"),
    ("Fracción impermeable estimada (urbano/vial/agua)", "Estimated impervious fraction (urban/roads/water)"),
    ("CN compuesto — Condición seca (AMC-I)", "Composite CN — Dry condition (AMC-I)"),
    ("CN compuesto — Condición normal (AMC-II)", "Composite CN — Normal condition (AMC-II)"),
    ("CN compuesto — Condición húmeda (AMC-III)", "Composite CN — Wet condition (AMC-III)"),
    ("CN compuesto (", "Composite CN ("),
    ("Parámetro hidrológico SCS-CN", "SCS-CN Hydrological Parameter"),
    ("Unidad / Condición", "Unit / Condition"),
    ("Parámetro ponderado", "Weighted parameter"),
    ("Código CLC", "CLC Code"),
    ("Cobertura oficial (CLC Colombia)", "Official Land Cover (CLC)"),
    ("Macro-grupo CORINE Land Cover", "CORINE Land Cover Macro-Group"),
    ("Categoría Suárez (2001)", "Suárez (2001) Category"),
    ("Interpretación / Referencia", "Interpretation / Reference"),
    ("Clase de pendiente IGAC (%)", "IGAC Slope Class (%)"),
    ("Área de la cuenca (%)", "Watershed Area (%)"),
    ("Estaciones activas en cálculo", "Active stations in calculation"),
    ("Periodo efectivo (estación única)", "Effective period (single station)"),
    ("Factor de reducción de área (FRA)", "Areal Reduction Factor (ARF)"),
    ("Altitud (m)", "Elevation (m)"),
    ("Peso areal", "Areal weight"),
    ("Región IDF", "IDF Region"),
    ("Región INVIAS", "INVIAS Region"),
    ("Alerta ΔZ", "ΔZ Alert"),
    ("Años válidos", "Valid years"),
    ("Faltantes", "Missing"),
    ("Meses incomp.", "Inc. months"),
    ("Dictamen QC", "QC Verdict"),
    ("Distribución (11 evaluadas)", "Distribution (11 tested)"),
    ("Distribución ganadora", "Best-fit distribution"),
    ("P24h areal de diseño", "Design areal P24h"),
    ("Estación única", "Single station"),
    ("estación principal / única", "primary / single station"),
    ("Altitud / Distancia", "Elevation / Distance"),
    ("Fuente / Periodo", "Source / Period"),
    ("DHIME oficial", "Official DHIME"),
    ("Faltantes / Meses inc.", "Missing / Inc. months"),
    ("Pettitt / Doble Masa", "Pettitt / Double Mass"),
    ("AMS 24 h (Media / DE / Máx)", "24 h AMS (Mean / SD / Max)"),
    ("Duración (min)", "Duration (min)"),
    ("Ecuación ajustada:", "Fitted equation:"),
    ("Método empírico", "Empirical method"),
    ("Equivalente (h)", "Equivalent (h)"),
    ("Validez física", "Physical validity"),
    ("Método HU", "UH Method"),
    ("Consistencia", "Consistency"),
    ("Idoneidad", "Suitability"),
    ("Justificación morfológica", "Morphological justification"),
    ("Aplicación hidráulica de referencia (INVIAS / RAS)", "Reference Hydraulic Application (INVIAS / RAS)"),
    ("Caudal específico", "Specific discharge"),
    ("Orden de Strahler", "Strahler order"),
    ("Pendiente media", "Mean slope"),
    ("Perímetro", "Perimeter"),
    ("Área umbral", "Threshold area"),
    ("Óptimo (A ≤ 0.80 km² / 80 ha)", "Optimal (A ≤ 0.80 km² / 80 ha)"),
    ("Aceptable con cautela (0.80 < A ≤ 2.50 km²)", "Acceptable with caution (0.80 < A ≤ 2.50 km²)"),
    ("Fuera de dominio (A > 2.50 km²)", "Out of domain (A > 2.50 km²)"),
    ("Método IDF principal:", "Primary IDF method:"),
    ("Método IDF comparativo:", "Comparative IDF method:"),
    ("Método 1: AFH 24 h + Campos (1978) / Bell (1969)", "Method 1: 24 h FFA + Campos (1978) / Bell (1969)"),
    ("Método 2: Simplificado Regional INVIAS", "Method 2: Regional Simplified INVIAS"),
    ("evaluación: Exacta (Bell (1969) sub-horario", "evaluation: Exact (Bell (1969) sub-hourly"),
    ("Exacta por ponderación de estaciones INVIAS", "Exact station-weighted INVIAS"),
    ("Parámetros lluvia–escorrentía:", "Rainfall–runoff parameters:"),
    ("CN efectivo", "Effective CN"),
    ("Duración tormenta =", "Storm duration ="),
    ("curva tiempo–área =", "time–area curve ="),
    ("MDE real (histograma distancia–área)", "Actual DEM (distance–area histogram)"),
    ("Microcuenca (", "Micro-watershed ("),
    ("Método Racional (Suárez 2001)", "Rational Method (Suárez 2001)"),
    ("HU Instantáneo de Clark (HEC-HMS)", "Clark Instantaneous UH (HEC-HMS)"),
    ("HU SCS / NRCS", "SCS / NRCS UH"),
    ("HU Sintético de Snyder (USACE)", "Snyder Synthetic UH (USACE)"),
    ("HU Clark (", "Clark UH ("),
    ("HU Snyder (", "Snyder UH ("),
    ("HU SCS/NRCS (", "SCS/NRCS UH ("),
    ("Método Empírico", "Empirical Method"),
    ("cuenca empinada/urbana de respuesta rápida (alta tasa pico)", "steep/urban fast-response watershed (high peak rate)"),
    ("heterogeneidad paisajística moderada", "moderate landscape heterogeneity"),
    ("heterogeneidad paisajística alta", "high landscape heterogeneity"),
    ("baja heterogeneidad paisajística", "low landscape heterogeneity"),
    ("potencial de escorrentía alto a muy alto (superficie con baja retención)", "high to very high runoff potential (low surface retention)"),
    ("potencial de escorrentía moderado", "moderate runoff potential"),
    ("potencial de escorrentía bajo (alta capacidad de infiltración)", "low runoff potential (high infiltration capacity)"),
    ("cerca de la salida, favoreciendo concentración rápida del hidrograma", "near the outlet, promoting rapid hydrograph concentration"),
    ("en la zona media, favoreciendo respuesta equilibrada", "in the middle zone, promoting a balanced response"),
    ("en cabecera, retrasando el pico del hidrograma", "near headwaters, delaying the hydrograph peak"),
    ("muy rápida (cuenca torrencial / propensa a crecientes súbitas)", "very rapid (torrential / flash-flood prone)"),
    ("comportamiento cercano a la simetría", "near-symmetric tail behavior"),
    ("asimetría positiva moderada", "moderate positive skewness"),
    ("asimetría positiva marcada (cola pesada)", "strong positive skewness (heavy tail)"),
    ("año de quiebre", "change-point year"),
    ("años vál.)", "valid yr)"),
    ("mes(es)", "month(s)"),
    ("n (años)", "n (yr)"),
    ("L-Asim. (τ3)", "L-Skew (τ3)"),
    ("L-Curt. (τ4)", "L-Kurt (τ4)"),
    ("Región INVIAS R1 (Andina)", "INVIAS Region R1 (Andean)"),
    ("R1 (Andina)", "R1 (Andean)"),
    ("R2 (Caribe)", "R2 (Caribbean)"),
    ("R3 (Pacífico)", "R3 (Pacific)"),
    ("R4 (Orinoquía)", "R4 (Orinoquía)"),
    ("Convencional", "Conventional"),
    ("Peso areal:", "Areal weight:"),
    ("Híbrido Alta Resolución (ESA WorldCover 10 m + OpenStreetMap -> CLC Colombia)", "High-Res Hybrid (ESA WorldCover 10 m + OpenStreetMap -> CORINE Land Cover)"),
    ("[contornos suavizados 2.5 m]", "[2.5 m smoothed contours]"),
    ("Nivel 3", "Level 3"),
    ("Nivel 2", "Level 2"),
    ("Nivel 1", "Level 1"),
    ("Suárez (2001) — Control de erosión en zonas tropicales", "Suárez (2001) — Erosion Control in Tropical Regions"),
    ("CUENCA", "BASIN"),
    ("Cuenca:", "Watershed:"),
    ("Fuente:", "Source:"),
    ("Pendiente", "Slope"),
    ("Cobertura", "Land Cover"),
    ("Fuente", "Source"),
    ("Área (km²)", "Area (km²)"),
    ("Área (ha)", "Area (ha)"),
    ("% Área", "% Area"),
    ("% Cuenca", "% Basin"),
    ("Código", "Code"),
    ("Estación", "Station"),
    ("Categoría", "Category"),
    ("Estado", "Status"),
    ("Método", "Method"),
    ("Parámetro", "Parameter"),
    ("Valor", "Value"),
    ("Unidad", "Unit"),
    ("Interpretación", "Interpretation"),
    # --- Interpretaciones MorphometricInterpreter (subcadenas seguras en párrafos y celdas) ---
    ("Microcuenca (< 1 km²): respuesta muy sensible a tormentas convectivas cortas e intensas", "Micro-watershed (< 1 km²): highly sensitive to short, intense convective storms"),
    ("Microcuenca (1–10 km²): respuesta rápida dominada por la intensidad de lluvia y la pendiente", "Micro-watershed (1–10 km²): rapid response dominated by rainfall intensity and terrain slope"),
    ("Cuenca pequeña (10–100 km²): interacción equilibrada entre lluvia areal y tránsito en cauces", "Small watershed (10–100 km²): balanced interplay between areal rainfall and channel routing"),
    ("Cuenca mediana a grande (> 100 km²): mayor laminación de onda y efecto de reducción areal (FRA)", "Medium-to-large watershed (> 100 km²): stronger wave attenuation and areal reduction effect (ARF)"),
    ("Clase I (redonda a oval redonda): aportes simultáneos a la salida; hidrograma agudo con picos altos", "Class I (round to oval-round): simultaneous arrival at outlet; sharp hydrograph with high peaks"),
    ("Clase II (oval redonda a oval oblonga): susceptibilidad intermedia a crecidas concentradas", "Class II (oval-round to oval-oblong): intermediate susceptibility to concentrated floods"),
    ("Clase III (oval a rectangular oblonga): retarda y lamina el pico por llegada escalonada de aportes", "Class III (oval to oblong rectangular): delays and attenuates the peak via staggered tributary arrival"),
    ("Cuenca joven (Strahler 1952): gran masa elevada, erosión activa y respuesta torrencial energética", "Young watershed (Strahler 1952): large upland mass, active erosion, and energetic torrential response"),
    ("Cuenca madura (Strahler 1952): equilibrio dinámico; respuesta hidrológica intermedia sin extremos", "Mature watershed (Strahler 1952): dynamic equilibrium; intermediate hydrological response without extremes"),
    ("Cuenca vieja (Strahler 1952): relieve denudado/peneplanicie; tránsito lento con fuerte laminación", "Old watershed (Strahler 1952): denuded relief/peneplain; slow routing with strong attenuation"),
    ("Cuenca muy alargada (Horton 1932): hidrograma ancho y pico atenuado; baja probabilidad de lluvia simultánea total", "Strongly elongated basin (Horton 1932): broad hydrograph and attenuated peak; low probability of full simultaneous rainfall"),
    ("Cuenca moderadamente alargada (Horton 1932): atenuación moderada del pico de crecida", "Moderately elongated basin (Horton 1932): moderate peak flood attenuation"),
    ("Cuenca oval a ensanchada (Horton 1932): concentración relativamente rápida hacia el colector", "Oval to broad basin (Horton 1932): relatively rapid concentration toward the main collector"),
    ("Cuenca ensanchada (Horton 1932): alta tendencia a crecidas concentradas y picos súbitos", "Broad basin (Horton 1932): high propensity for concentrated floods and flashy peaks"),
    ("Forma circular (Miller 1953): tiempos de viaje similares desde toda la divisoria; pico pronunciado", "Circular shape (Miller 1953): similar travel times from the entire divide; pronounced peak"),
    ("Forma intermedia (Miller 1953): respuesta equilibrada entre concentración y laminación", "Intermediate shape (Miller 1953): balanced response between concentration and attenuation"),
    ("Forma alargada (Miller 1953): retrasa el pico y distribuye el volumen de escorrentía en el tiempo", "Elongated shape (Miller 1953): delays the peak and spreads runoff volume over time"),
    ("Cuenca circular (Schumm 1956): máxima eficiencia de evacuación y picos de crecida elevados", "Circular basin (Schumm 1956): maximum drainage efficiency and elevated flood peaks"),
    ("Cuenca oval (Schumm 1956): eficiencia de drenaje moderada a alta", "Oval basin (Schumm 1956): moderate-to-high drainage efficiency"),
    ("Cuenca oval alargada (Schumm 1956): flujo escalonado con menor concentración instantánea", "Elongated oval basin (Schumm 1956): staggered flow with reduced instantaneous concentration"),
    ("Cuenca muy alargada (Schumm 1956): fuerte laminación de crecidas y mayor tiempo al pico", "Strongly elongated basin (Schumm 1956): strong flood attenuation and longer time to peak"),
    ("Cuenca simétrica (Hare & Gardner 1985): aportes laterales balanceados desde ambas márgenes", "Symmetric basin (Hare & Gardner 1985): balanced lateral inflows from both banks"),
    ("Cuenca simétrica (Hare &amp; Gardner 1985): aportes laterales balanceados desde ambas márgenes", "Symmetric basin (Hare &amp; Gardner 1985): balanced lateral inflows from both banks"),
    ("Drenaje pobre (Villela & Mattos 1992): alta infiltración y flujo lento en laderas; hidrograma aplanado", "Poor drainage (Villela & Mattos 1992): high infiltration and slow hillslope flow; flattened hydrograph"),
    ("Drenaje pobre (Villela &amp; Mattos 1992): alta infiltración y flujo lento en laderas; hidrograma aplanado", "Poor drainage (Villela &amp; Mattos 1992): high infiltration and slow hillslope flow; flattened hydrograph"),
    ("Drenaje moderado (Villela & Mattos 1992): balance adecuado entre infiltración y evacuación rápida", "Moderate drainage (Villela & Mattos 1992): well-balanced infiltration and rapid evacuation"),
    ("Drenaje moderado (Villela &amp; Mattos 1992): balance adecuado entre infiltración y evacuación rápida", "Moderate drainage (Villela &amp; Mattos 1992): well-balanced infiltration and rapid evacuation"),
    ("Drenaje muy denso (Villela & Mattos 1992): terreno poco permeable y rápida incorporación al cauce", "Very dense drainage (Villela & Mattos 1992): low-permeability terrain and rapid entry into channels"),
    ("Drenaje muy denso (Villela &amp; Mattos 1992): terreno poco permeable y rápida incorporación al cauce", "Very dense drainage (Villela &amp; Mattos 1992): low-permeability terrain and rapid entry into channels"),
    ("Drenaje extremadamente denso (Villela & Mattos 1992): sugiere evacuación muy rápida, pero valores > 15 km/km² suelen reflejar umbral bajo de extracción de red en MDE fino", "Extremely dense drainage (Villela & Mattos 1992): suggests very rapid evacuation, though values > 15 km/km² often reflect a low extraction threshold on fine DEMs"),
    ("Drenaje extremadamente denso (Villela &amp; Mattos 1992): sugiere evacuación muy rápida, pero valores &gt; 15 km/km² suelen reflejar umbral bajo de extracción de red en MDE fino", "Extremely dense drainage (Villela &amp; Mattos 1992): suggests very rapid evacuation, though values &gt; 15 km/km² often reflect a low extraction threshold on fine DEMs"),
    ("Textura muy gruesa (Smith 1950): baja disección, mayor retención superficial", "Very coarse texture (Smith 1950): low dissection, greater surface retention"),
    ("Textura gruesa (Smith 1950): suelos permeables y respuesta moderada", "Coarse texture (Smith 1950): permeable soils and moderate response"),
    ("Textura moderada (Smith 1950): disección intermedia", "Moderate texture (Smith 1950): intermediate dissection"),
    ("Textura fina (Smith 1950): alta disección y rápida transferencia ladera–cauce", "Fine texture (Smith 1950): high dissection and rapid hillslope-to-channel transfer"),
    ("Textura muy fina (Smith 1950): terreno altamente disectado con rápida respuesta superficial", "Very fine texture (Smith 1950): highly dissected terrain with rapid surface response"),
    ("Bifurcación baja: red poco ramificada; hidrograma tiende a un pico más concentrado", "Low bifurcation: lightly branched network; hydrograph tends toward a sharper peak"),
    ("Rango natural típico (Strahler 1964): sin control estructural fuerte; aportes jerárquicos escalonados", "Typical natural range (Strahler 1964): no strong structural control; staggered hierarchical inflows"),
    ("Bifurcación alta: fuerte control estructural/geológico; tiende a hidrogramas alargados y picos bajos", "High bifurcation: strong structural/geologic control; favors elongated hydrographs and lower peaks"),
    ("Rugosidad baja (Melton/Strahler): baja energía potencial para crecidas torrenciales", "Low ruggedness (Melton/Strahler): low potential energy for torrential floods"),
    ("Rugosidad moderada a alta (Melton/Strahler): combinación significativa de relieve y disección", "Moderate-to-high ruggedness (Melton/Strahler): significant combination of relief and dissection"),
    ("Rugosidad muy alta (Melton/Strahler): alta susceptibilidad a crecidas rápidas y transporte de sedimentos", "Very high ruggedness (Melton/Strahler): high susceptibility to flash floods and sediment transport"),
    ("Horton (1945) ρ = RL/Rb: baja capacidad de almacenamiento temporal en la red de drenaje", "Horton (1945) ρ = RL/Rb: low temporary storage capacity in the drainage network"),
    ("Horton (1945) ρ = RL/Rb: capacidad intermedia de almacenamiento y atenuación en cauces", "Horton (1945) ρ = RL/Rb: intermediate channel storage and attenuation capacity"),
    ("Horton (1945) ρ = RL/Rb: alta capacidad de almacenamiento fluvial durante eventos de crecida", "Horton (1945) ρ = RL/Rb: high fluvial storage capacity during flood events"),
    ("0–3% (Plano)", "0–3% (Flat)"),
    ("3–7% (Ligeramente inclinado)", "3–7% (Gently sloping)"),
    ("7–12% (Moderadamente inclinado)", "7–12% (Moderately sloping)"),
    ("12–25% (Fuertemente inclinado)", "12–25% (Strongly sloping)"),
    ("25–50% (Ligeramente escarpado)", "25–50% (Moderately steep)"),
    ("50–75% (Moderadamente escarpado)", "50–75% (Steep)"),
    ("> 75% (Fuertemente escarpado)", "> 75% (Very steep)"),
    ("alargada (", "elongated ("),
    ("tercio medio", "middle third"),
    ("meándrico (", "meandering ("),
    ("sinuoso (", "sinuous ("),
    ("recto (", "straight ("),
    # --- Gráficos Matplotlib (ejes, títulos, leyendas — 4 reportes completos) ---
    ("Distribución de Coberturas de la Tierra (CORINE Land Cover Colombia)", "Land Cover Distribution (CORINE Land Cover)"),
    ("Participación en el área de la cuenca (%)", "Share of watershed area (%)"),
    ("% de la cuenca", "% of watershed"),
    ("Macro-grupos CLC Nivel 1", "CLC Level 1 Macro-Groups"),
    ("Composición porcentual", "Percentage Composition"),
    ("1. Territorios artificializados", "1. Artificial surfaces"),
    ("1. Territorios artificial", "1. Artificial surfaces"),
    ("2. Territorios agrícolas", "2. Agricultural areas"),
    ("3. Bosques y áreas seminaturales", "3. Forests & semi-natural areas"),
    ("3. Bosques y áreas semina", "3. Forests & semi-natural"),
    ("4. Áreas húmedas", "4. Wetlands"),
    ("5. Superficies de agua", "5. Water bodies"),
    ("Número de Curva (AMC-II)", "Curve Number (AMC-II)"),
    ("CN por cobertura (", "CN by land cover ("),
    ("CN compuesto", "Composite CN"),
    ("Sensibilidad a Humedad Antecedente (AMC)", "Antecedent Moisture Sensitivity (AMC)"),
    ("C ponderado de la cuenca vs. Tr (Suárez, 2001)", "Basin Weighted C vs. Tr (Suárez, 2001)"),
    ("C ponderado cuenca", "Basin weighted C"),
    ("Variación de C compuesto con el periodo de retorno", "Composite C Variation with Return Period"),
    ("Tabulados (Suárez, 2001)", "Tabulated (Suárez, 2001)"),
    ("Interpolados ln(Tr)", "Interpolated ln(Tr)"),
    ("Periodo de retorno Tr (años)", "Return period Tr (yr)"),
    ("Coeficiente de escorrentía C", "Runoff coefficient C"),
    ("Coeficiente C (Tr = 10 años)", "Runoff coefficient C (Tr = 10 yr)"),
    ("Coeficiente C", "Runoff coefficient C"),
    ("C por unidad Cobertura CLC × Pendiente", "C by CLC Land Cover × Slope Unit"),
    ("Desglose CLC × Pendiente (Tr=10 vs. 100)", "CLC × Slope Breakdown (Tr=10 vs. 100)"),
    ("Curva Hipsométrica — ", "Hypsometric Curve — "),
    ("Cuenca en estudio (", "Study watershed ("),
    ("Referencia Joven (HI > 0.60)", "Young Reference (HI > 0.60)"),
    ("Referencia Madura (HI = 0.50)", "Mature Reference (HI = 0.50)"),
    ("Referencia Vieja (HI < 0.35)", "Old Reference (HI < 0.35)"),
    ("Área relativa acumulada (a/A)", "Cumulative relative area (a/A)"),
    ("Distribución espacial de pendientes por clases IGAC (%)", "Spatial Slope Distribution by IGAC Classes (%)"),
    ("W(x) = dA/dx (MDE real)", "W(x) = dA/dx (actual DEM)"),
    ("Función de ancho W(x)", "Width function W(x)"),
    ("Mediana en dominio =", "In-domain median ="),
    ("Tiempo de concentración Tc (min)  (* fuera de rango típico de calibración)", "Time of concentration Tc (min) (* outside typical calibration domain)"),
    ("Comparativa de Tiempos de Concentración (unificados en minutos)", "Time of Concentration Comparison (standardized in minutes)"),
    ("Ventura-Heras (Área)", "Ventura-Heras (Area)"),
    ("Peso areal de Polígonos de Thiessen (%)", "Thiessen Polygon Areal Weight (%)"),
    ("Contribución espacial por estación IDEAM de influencia", "Spatial Contribution by Influencing Station"),
    ("Disponibilidad temporal de años válidos y ventana concurrente post-QC", "Valid-Year Availability & Post-QC Concurrent Window"),
    ("Curva de frecuencia de máximos — ", "Extreme Rainfall Frequency Curve — "),
    ("Ajuste AFH — ", "FFA Fit — "),
    ("Mejor ajuste:", "Best fit:"),
    ("Ganadora:", "Best-fit:"),
    ("IC 95%", "95% CI"),
    ("(cerca de ", "(near "),
    ("Curvas IDF de cuenca — Método 1 (AFH [", "Watershed IDF Curves — Method 1 (FFA ["),
    ("Curvas IDF de cuenca — Método 2 (Simplificado Regional INVIAS)", "Watershed IDF Curves — Method 2 (Regional Simplified INVIAS)"),
    ("P24h máx. (mm)", "Max P24h (mm)"),
    ("L-Asimetría muestral (τ3)", "Sample L-Skewness (τ3)"),
    ("L-Curtosis muestral (τ4)", "Sample L-Kurtosis (τ4)"),
    ("Diagrama de Razones de L-Momentos (Hosking & Wallis, 1997)", "L-Moments Ratio Diagram (Hosking & Wallis, 1997)"),
    ("Matriz mensual de máximos 24 h —", "Monthly Matrix of 24 h Maxima —"),
    ("(recuadro naranja = imputado)", "(orange box = imputed)"),
    ("Media =", "Mean ="),
    ("Año", "Year"),
    ("Serie anual AMS 24 h — Estación", "Annual 24 h AMS Series — Station"),
    ("Transición Bell / Campos (60 min)", "Bell / Campos transition (60 min)"),
    ("Duración de tormenta t (min)", "Storm duration t (min)"),
    ("Intensidad i (mm/h)", "Intensity i (mm/h)"),
    ("Rango espacial en cuenca (mín–máx)", "Spatial range across basin (min–max)"),
    ("Media zonal isoyetas (sin FRA)", "Zonal mean isohyets (no ARF)"),
    ("P24h diseño areal (× FRA=", "Design areal P24h (× ARF="),
    ("Variabilidad espacial de superficies de Isoyetas por Tr", "Spatial Variability of Isohyet Surfaces by Tr"),
    ("Comparativo Multimétodo de Caudales Pico", "Multi-Method Peak Discharge Comparison"),
    ("Caudales Pico de Diseño — Método Racional", "Design Peak Discharges — Rational Method"),
    ("Racional comp. (", "Comp. Rational ("),
    ("Racional (", "Rational ("),
    ("Empírico orden mag. (", "Empirical order-of-mag. ("),
    ("HU SCS (", "SCS UH ("),
    ("Caudal pico de diseño Q (m³/s)", "Design peak discharge Q (m³/s)"),
    ("Diseño elegido (", "Selected design ("),
    ("Caudal pico Q100 (m³/s) — (* rayado = método Tc fuera de dominio)", "Peak discharge Q100 (m³/s) — (* hatched = out-of-domain Tc)"),
    ("Sensibilidad de Q(Tr = 100 años) frente a la selección de Tc", "Sensitivity of Q(Tr = 100 yr) to Tc Selection"),
    ("Tiempo al pico tp = Tc =", "Time to peak tp = Tc ="),
    ("Tiempo t (min)", "Time t (min)"),
    ("Hidrogramas triangulares del Método Racional (base tb = 2·Tc)", "Rational Method Triangular Hydrographs (base tb = 2·Tc)"),
    ("(Bloques Alternos + Pérdidas SCS-CN", "(Alternating Blocks + SCS-CN Losses"),
    ("MDE)", "DEM)"),
    ("(No aplica", "(N/A"),
    ("Centroide (", "Centroid ("),
    ("Q urbano (", "Urban Q ("),
    # --- Mapas cartográficos QgsPrintLayout (core/report_maps.py) ---
    ("Relieve, Red Hídrica (Strahler) y Cauce Principal", "Relief, Drainage Network (Strahler) & Main Channel"),
    ("Jerarquía fluvial, divisoria topográfica y punto de cierre", "Stream hierarchy, watershed divide & outlet point"),
    ("Síntesis morfométrica", "Morphometric Summary"),
    ("Distribución Espacial de Pendientes (Clases IGAC %)", "Spatial Slope Distribution (IGAC Classes %)"),
    ("Clasificación geomorfológica estándar IGAC / FAO", "Standard IGAC / FAO geomorphological classification"),
    ("Coberturas de la Tierra (CORINE Land Cover)", "Land Cover (CORINE Land Cover)"),
    ("Paleta oficial CLC Colombia", "Official CORINE Land Cover palette"),
    ("Número de Curva CN (USDA-NRCS · HSG ", "Curve Number CN (USDA-NRCS · HSG "),
    ("Distribución espacial en condición antecedente normal (AMC-II)", "Spatial distribution under average antecedent moisture (AMC-II)"),
    ("Parámetros SCS-CN compuestos", "Composite SCS-CN Parameters"),
    ("Coeficiente de Escorrentía C(Tr) — Suárez (2001)", "Runoff Coefficient C(Tr) — Suárez (2001)"),
    ("Rugosidad Hidráulica 2D (Manning / Strickler)", "2D Hydraulic Roughness (Manning / Strickler)"),
    ("Rugosidad Hidráulica Espacial 2D (Manning <i>n</i>, Strickler <i>K</i><sub>s</sub> y Nikuradse <i>k</i><sub>s</sub>)", "2D Spatial Hydraulic Roughness (Manning <i>n</i>, Strickler <i>K</i><sub>s</sub> &amp; Nikuradse <i>k</i><sub>s</sub>)"),
    ("Rugosidad 2D (Manning <i>n̄</i> / <i>K</i><sub>s</sub>)", "2D Roughness (Manning <i>n̄</i> / <i>K</i><sub>s</sub>)"),
    ("Síntesis de rugosidad de cuenca:", "Basin roughness summary:"),
    ("Manning ponderado por área", "Area-weighted Manning"),
    ("Strickler equivalente", "Equivalent Strickler"),
    ("rango espacial", "spatial range"),
    ("clase(s) editadas por el usuario", "user-edited class(es)"),
    ("clase(s) ajustadas por usuario", "user-adjusted class(es)"),
    ("Rango [mín–máx]", "Range [min–max]"),
    ("Origen", "Origin"),
    ("Referencia", "Reference"),
    ("Sugerido", "Suggested"),
    ("Usuario", "User"),
    ("Coeficiente de rugosidad de Manning n [s/m^(1/3)]", "Manning roughness coefficient n [s/m^(1/3)]"),
    ("Rugosidad Hidráulica 2D por cobertura (barra = valor adoptado; trazo gris = rango bibliográfico)", "2D Hydraulic Roughness by Land Cover (bar = adopted value; gray span = literature range)"),
    ("n̄ ponderado = ", "Weighted n̄ = "),
    ("Coeficiente de rugosidad de Manning <i>n</i> adoptado por clase CLC frente al rango bibliográfico de referencia (los valores personalizados por el usuario se resaltan en ámbar con *).", "Adopted Manning roughness coefficient <i>n</i> by CLC class against literature reference range (user-customized values highlighted in amber with *)."),
    ("La asignación de rugosidad hidráulica superficial 2D se homologó por categoría CORINE Land Cover (y coberturas híbridas ESA WorldCover 10 m + OpenStreetMap) siguiendo los rangos de referencia para flujo superficial y llanuras de inundación de Chow (1959), USACE HEC-RAS 2D, Manual de Iber (Bladé et al., 2014) y Kalyanapu et al. (2009). A partir del coeficiente de Manning n [s/m^(1/3)] (editable en la interfaz por el ingeniero especialista) se derivan automáticamente el coeficiente de Strickler Ks = 1/n [m^(1/3)/s] para TELEMAC-2D y la altura equivalente de rugosidad de Nikuradse ks = (26·n)^6 [m] para modelos de ley logarítmica (Delft3D-FM / TELEMAC). Nota física: estos valores corresponden a rugosidad 2D de llanura y superficie (no a escorrentía laminar ultra-somera de Engman, 1986); para cauces estrechos cubiertos por dosel forestal se recomienda sobreponer en el modelo 2D el polígono del cauce activo estimado en campo (p. ej. Cowan, 1956).", "2D surface hydraulic roughness was mapped per CORINE Land Cover category (and hybrid ESA WorldCover 10 m + OpenStreetMap layers) following floodplain and overland reference ranges from Chow (1959), USACE HEC-RAS 2D, the Iber Manual (Bladé et al., 2014), and Kalyanapu et al. (2009). From the Manning coefficient n [s/m^(1/3)] (editable directly in the interface by the specialist engineer), the Strickler coefficient Ks = 1/n [m^(1/3)/s] for TELEMAC-2D and equivalent Nikuradse roughness height ks = (26·n)^6 [m] for log-law models (Delft3D-FM / TELEMAC) are automatically derived. Physical note: these values represent 2D floodplain/overland roughness (not ultra-shallow overland sheet flow from Engman, 1986); for narrow active channels masked by forest canopy, overlaying a field-estimated channel polygon (e.g., Cowan, 1956) is recommended inside the 2D model."),
    ("La capa vectorial <code>rugosidad_manning.shp</code> y las tablas auxiliares (<code>iber_usos_manning.txt</code>, <code>hecras_manning_table.csv</code>) quedan listas para importación directa en HEC-RAS 2D (RAS Mapper), Iber, TELEMAC-2D y Delft3D.", "The vector layer <code>rugosidad_manning.shp</code> and auxiliary lookup tables (<code>iber_usos_manning.txt</code>, <code>hecras_manning_table.csv</code>) are ready for direct import into HEC-RAS 2D (RAS Mapper), Iber, TELEMAC-2D, and Delft3D."),
    ("Diagnóstico cuantitativo de subdivisión de cuenca (¿Modelo agregado o semi-distribuido?)", "Quantitative Watershed Subdivision Diagnostic (Lumped vs. Semi-Distributed?)"),
    ("Diagnóstico de subdivisión", "Subdivision Diagnostic"),
    ("Subdivisión fuertemente recomendada (Modo Semi-distribuido)", "Subdivision Strongly Recommended (Semi-Distributed Mode)"),
    ("Subdivisión recomendada — evaluar según criterio del ingeniero", "Subdivision Recommended — Evaluate per Engineer's Judgment"),
    ("Modelo agregado adecuado (No requiere subdividir)", "Lumped Model Adequate (No Subdivision Required)"),
    ("Sugerencia parsimoniosa:", "Parsimonious suggestion:"),
    ("Puntaje:", "Score:"),
    ("3 a 7 subcuencas", "3 to 7 subbasins"),
    ("2 a 5 subcuencas", "2 to 5 subbasins"),
    ("1 cuenca (agregada)", "1 basin (lumped)"),
    ("Criterio hidrológico", "Hydrological Criterion"),
    ("Estado", "Status"),
    ("Indicador", "Indicator"),
    ("Interpretación física y referencia", "Physical Interpretation & Reference"),
    ("1. Escala espacial (tormenta uniforme)", "1. Spatial Scale (Uniform Storm Limit)"),
    ("2. Heterogeneidad CN (sesgo de Jensen)", "2. CN Heterogeneity (Jensen's Bias)"),
    ("3. Lluvia espacial y gradiente orográfico", "3. Spatial Rainfall & Orographic Gradient"),
    ("4. Forma (L/W, Kc) y función de ancho W(x)", "4. Shape (L/W, Kc) & Width Function W(x)"),
    ("5. Cambio de régimen de pendiente del cauce", "5. Channel Slope Regime Transition"),
    ("6. Contraste urbano–natural", "6. Urban–Natural Contrast"),
    ("Disparadores adicionales de criterio del especialista (siempre exigen subdividir):", "Additional specialist triggers (always require subdivision):"),
    ("SUBDIVIDIR", "SUBDIVIDE"),
    ("REVISAR", "REVIEW"),
    ("Modelo Semi-distribuido (HEC-HMS)", "Semi-Distributed Model (HEC-HMS)"),
    ("Modelación Semi-distribuida (Estilo HEC-HMS) y Comparativa vs. Modelo Agregado", "Semi-Distributed Modeling (HEC-HMS Style) & Lumped Comparison"),
    ("Parámetros locales por subcuenca", "Local Subbasin Parameters"),
    ("Tramos de tránsito hidráulico (DAG)", "Hydraulic Routing Reaches (DAG)"),
    ("Subcuenca", "Subbasin"),
    ("Nodo salida", "Outlet Node"),
    ("Factor lluvia", "Rain Factor"),
    ("Tramo", "Reach"),
    ("Conexión", "Connection"),
    ("Método", "Method"),
    ("Caudales pico Agregado vs. Semi-distribuido", "Peak Discharges: Lumped vs. Semi-Distributed"),
    ("Hidrograma de crecida (Tr = 100 años)", "Flood Hydrograph (Tr = 100 yr)"),
    ("Semi-distribuido", "Semi-distributed"),
    ("Completados: ", "Completed: "),
    (" · Retomar en Paso ", " · Resume at Step "),
    ("Agregado SCS", "Lumped SCS"),
    ("Agregado", "Lumped"),
    ("Cruce espacial CLC × Pendiente (etiquetas C2 · C10 · C100)", "CLC × Slope spatial overlay (C2 · C10 · C100 labels)"),
    ("Equivalencia C (Tr = 2 / 10 / 100 años)", "C Equivalence (Tr = 2 / 10 / 100 yr)"),
    ("Estación IDEAM Representativa (Modo Estación Única)", "Representative Gauge Station (Single-Station Mode)"),
    ("Polígonos de Thiessen (2 Estaciones — Mediatriz)", "Thiessen Polygons (2 Stations — Bisector)"),
    ("Red de Estaciones IDEAM y Thiessen Post-QC (", "Post-QC Station Network & Thiessen ("),
    ("Ponderación espacial post-QC", "Post-QC Spatial Weighting"),
    ("Isoyetas de Precipitación Máxima P24h (Tr = 100 años)", "Maximum 24 h Rainfall Isohyets P24h (Tr = 100 yr)"),
    ("Superficie interpolada y curvas de igual lámina diaria (mm)", "Interpolated surface & daily equal-depth contours (mm)"),
    ("Mapa Síntesis de Caudales de Diseño", "Design Discharges Synthesis Map"),
    ("Cuenca aportante, cauce principal y descarga de diseño en el cierre", "Contributing basin, main channel & outlet design discharge"),
    ("Caudales adoptados en cierre", "Adopted Outlet Discharges"),
    ("Detalle Thiessen en cuenca", "Thiessen Detail in Basin"),
    ("Detalle de la cuenca", "Watershed Detail"),
    ("Detalle cuenca", "Watershed Detail"),
    ("Detalle: ", "Detail: "),
    ("Divisoria de cuenca", "Watershed divide"),
    ("Red hídrica (Strahler)", "Drainage network (Strahler)"),
    ("Red hídrica", "Drainage network"),
    ("Relieve topográfico", "Topographic relief"),
    ("Relieve base", "Base relief"),
    ("Pendientes IGAC (%)", "IGAC Slopes (%)"),
    ("Cobertura CLC Colombia", "CORINE Land Cover"),
    ("Número de Curva CN (HSG ", "Curve Number CN (HSG "),
    ("Coeficiente C (Tr=100 años)", "Runoff Coeff. C (Tr=100 yr)"),
    ("Estaciones IDEAM activas", "Active IDEAM Stations"),
    ("Estaciones IDEAM", "IDEAM Stations"),
    ("Polígonos de Thiessen", "Thiessen Polygons"),
    ("Isoyetas P24h Tr=100 (mm)", "P24h Isohyets Tr=100 (mm)"),
    ("Curvas isoyetas (mm)", "Isohyet contours (mm)"),
    ("Punto de diseño (salida)", "Design outlet point"),
    ("Descartada por QC (>15% falt.)", "Rejected by QC (>15% miss.)"),
    ("Distancia a estación (", "Distance to station ("),
    ("Mapa 1A", "Map 1A"),
    ("Mapa 1B", "Map 1B"),
    ("Mapa 2A", "Map 2A"),
    ("Mapa 2B", "Map 2B"),
    ("Mapa 2C", "Map 2C"),
    ("Mapa 2D", "Map 2D"),
    ("Mapa 3A", "Map 3A"),
    ("Mapa 3B", "Map 3B"),
    ("Mapa 4A", "Map 4A"),
    ("Mapa 4B", "Map 4B"),
    ("Rugosidad Hidráulica 2D (Manning n)", "2D Hydraulic Roughness (Manning n)"),
    ("Distribución espacial para modelación 2D (HEC-RAS / Iber / TELEMAC)", "Spatial distribution for 2D modeling (HEC-RAS / Iber / TELEMAC)"),
    ("Síntesis de rugosidad 2D", "2D Roughness Summary"),
    ("Discretización Semi-distribuida (Subcuencas y Tramos)", "Semi-Distributed Discretization (Subbasins & Reaches)"),
    ("Partición D8 exacta, parámetros locales y red de tránsito (estilo HEC-HMS)", "Exact D8 partition, local parameters & routing network (HEC-HMS style)"),
    ("Síntesis semi-distribuida", "Semi-Distributed Summary"),
    ("Subcuencas Semi-distribuidas", "Semi-Distributed Subbasins"),
    ("Tramos de tránsito (DAG)", "Routing Reaches (DAG)"),
    ("Punto de cierre (Out)", "Main Outlet (Out)"),
    ("Resumen de CN y Rugosidad Hidráulica por Subcuenca (Modo Semi-distribuido)", "Per-Subbasin CN & Hydraulic Roughness Summary (Semi-Distributed Mode)"),
    ("Desglose morfométrico y recomendación de HU por subcuenca (Modo Semi-distribuido)", "Per-Subbasin Morphometric Breakdown & Adaptive UH Recommendation (Semi-Distributed Mode)"),
    ("Desglose morfométrico por subcuenca (Modo Semi-distribuido)", "Per-Subbasin Morphometric Breakdown (Semi-Distributed Mode)"),
    ("Distribución pluviométrica local por subcuenca (Modo Semi-distribuido)", "Per-Subbasin Local Rainfall Distribution (Semi-Distributed Mode)"),
    ("Ficha hidrológica, HU adaptativo, lluvia local y caudales por subcuenca", "Per-Subbasin Hydrologic Sheet, Adaptive UH, Local Rainfall & Discharges"),
    ("Estaciones (pesos locales)", "Stations (local weights)"),
    ("Fuente lluvia", "Rainfall source"),
    ("HU sugerido", "Suggested UH"),
    ("HU aplicado", "Applied UH"),
    ("Estación única (uniforme)", "Single station (uniform)"),
    ("Thiessen post-QC", "Post-QC Thiessen"),
    ("Isoyetas IDW/RBF", "IDW/RBF Isohyets"),
    ("Editado usuario", "User edited"),
    ("HU Adaptativo por subcuenca (ajustando automáticamente el método y el Factor de Tasa Pico PRF según pendiente media, forma y CN local de cada unidad)", "Adaptive UH per subbasin (automatically adjusting transform method and Peak Rate Factor PRF from local slope, shape, and CN)"),
    ("Alcance físico en macrocuencas / tormentas &gt; 24 h:", "Physical scope in macro-watersheds / storms &gt; 24 h:"),
    ("Análisis hidrológico individual por subcuenca", "Individual Hydrological Analysis by Subbasin"),
    ("relieve plano (alta laminación superficial)", "flat relief (high surface attenuation)"),
    ("relieve ligeramente inclinado (laminación moderada a alta)", "gently sloping relief (moderate-to-high attenuation)"),
    ("relieve moderadamente inclinado (respuesta intermedia)", "moderately sloping relief (intermediate response)"),
    ("relieve fuertemente inclinado (respuesta rápida)", "strongly sloping relief (rapid response)"),
    ("relieve escarpado / montañoso (respuesta torrencial)", "steep / mountainous relief (torrential response)"),
    ("subcuenca inferior de cierre directo hacia la salida principal (Out)", "lower subbasin draining directly to the main outlet (Out)"),
    ("subcuenca de cabecera que drena hacia el nodo", "headwater subbasin draining to node"),
    ("subcuenca intermedia aportante al nodo de confluencia", "intermediate subbasin contributing to confluence node"),
    ("sobre el rendimiento medio de la cuenca: unidad crítica de aporte específico", "above basin mean specific yield: critical runoff-generating unit"),
    ("por debajo del rendimiento medio: aporte más atenuado", "below basin mean specific yield: more attenuated contribution"),
    ("en línea con el rendimiento específico medio de la cuenca", "in line with basin mean specific yield"),
    ("Ficha hidrológica, morfométrica y caudales locales por subcuenca", "Per-Subbasin Hydro-Morphometric & Local Peak Discharges"),
    ("Caudales pico transitados por confluencia / nodo de control (m³/s)", "Routed Peak Discharges per Confluence / Control Node (m³/s)"),
    ("Cierre principal (Out)", "Main Outlet (Out)"),
    ("Confluencia / Control interno", "Internal Confluence / Control"),
    ("Rol topológico", "Topological Role"),
    ("Tramo saliente", "Outgoing Reach"),
    ("Mapa 4A", "Map 4A"),
    ("A) Distribución Espacial de Isodistancias (x)", "A) Spatial Isodistance Distribution (x)"),
    ("B) Función de Ancho Hidrológica W(x) = dA/dx", "B) Hydrological Width Function W(x) = dA/dx"),
    ("Distribución espacial de isodistancias y función de ancho W(x)", "Spatial isodistance distribution & width function W(x)"),
    ("Función de Ancho Hidrológica de la Cuenca", "Basin Hydrological Width Function"),
    ("Función de Ancho de la Cuenca", "Basin Width Function"),
    ("Distancia hidráulica al punto de cierre x (km)", "Hydraulic flow distance to outlet x (km)"),
    ("Ancho equivalente W(x) = dA/dx (km)", "Equivalent width W(x) = dA/dx (km)"),
    ("Ancho equivalente W(x) (km)", "Equivalent width W(x) (km)"),
    ("Distancia desde el punto de salida (km)", "Distance from outlet (km)"),
    ("Distancia desde la salida (km)", "Distance from outlet (km)"),
    ("Distancia desde la cabecera (km)", "Distance from headwaters (km)"),
    ("Distancia media =", "Mean distance ="),
    ("Pico W =", "Peak W ="),
    ("Cauce principal", "Main channel"),
    ("Punto de cierre", "Outlet point"),
    ("Este (m", "Easting (m"),
    ("Norte (m", "Northing (m"),
    ("Curva Hipsométrica de la Cuenca", "Basin Hypsometric Curve"),
    ("Curva hipsométrica con referencias de Strahler", "Hypsometric curve with Strahler references"),
    ("Área relativa (a/A)", "Relative area (a/A)"),
    ("Elevación relativa (h/H)", "Relative elevation (h/H)"),
    ("Joven (HI>0.60)", "Young (HI>0.60)"),
    ("Madura (HI=0.50)", "Mature (HI=0.50)"),
    ("Vieja (HI<0.35)", "Old (HI<0.35)"),
    ("Cuenca (HI=", "Basin (HI="),
    ("Cuenca madura", "Mature basin"),
    ("Cuenca joven", "Young basin"),
    ("Cuenca vieja", "Old basin"),
    ("Distribución de Pendientes del Terreno (IGAC)", "Terrain Slope Class Distribution (IGAC)"),
    ("Distribución de pendientes IGAC", "IGAC slope distribution"),
    ("Porcentaje del área de la cuenca (%)", "Percentage of basin area (%)"),
    ("Perfil Longitudinal del Cauce Principal", "Main Channel Longitudinal Profile"),
    ("Perfil longitudinal del cauce principal", "Main channel longitudinal profile"),
    ("Perfil Longitudinal", "Longitudinal Profile"),
    ("Elevación (m s. n. m.)", "Elevation (m a.s.l.)"),
    ("Elevación (m)", "Elevation (m)"),
    ("Perfil real del cauce", "Actual channel profile"),
    ("Perfil cauce", "Channel profile"),
    ("Compensada RL", "OLS Compensated"),
    ("Curva S–A · Doble Escala en MDE Fino (1.º Pico + 2.º Pico Fluvial)", "S–A Curve · Dual Scale on Fine DEM (1st Peak + 2nd Fluvial Peak)"),
    ("Curva de Área Umbral S–A (Ladera → Cambio de sentido → Cauce)", "Slope–Area (S–A) Threshold Curve (Hillslope → Rollover → Channel)"),
    ("Curva S–A (sin rollover claro — ver codo Dd en panel derecho)", "S–A Curve (no clear rollover — see Dd elbow on right panel)"),
    ("Curva de área umbral S-A y sensibilidad de red Dd", "Slope–area threshold curve S-A & drainage-density sensitivity"),
    ("Sensibilidad de Red Hídrica (Dd vs Au)", "Drainage Network Sensitivity (Dd vs Au)"),
    ("Área acumulada A (km²)", "Contributing area A (km²)"),
    ("Pendiente local S (m/m)", "Local slope S (m/m)"),
    ("Pendiente S (m/m)", "Slope S (m/m)"),
    ("Área umbral Au (ha)", "Threshold area Au (ha)"),
    ("Densidad de drenaje Dd (km/km²)", "Drainage density Dd (km/km²)"),
    ("Píxeles MDE", "DEM pixels"),
    ("Banda P25–P75", "P25–P75 band"),
    ("Mediana por bin", "Bin median"),
    ("Mediana bin", "Bin median"),
    ("Tendencia suavizada S(A)", "Smoothed S(A) trend"),
    ("S(A) suavizada", "Smoothed S(A)"),
    ("Tramo ladera", "Hillslope limb"),
    ("Tramo fluvial Flint", "Flint fluvial limb"),
    ("Descenso 1.º pico", "1st peak decline"),
    ("Descenso fluvial", "Fluvial decline"),
    ("1.º pico (ladera→surco):", "1st peak (hillslope→rill):"),
    ("2.º pico fluvial (cauce):", "2nd fluvial peak (channel):"),
    ("2.º pico fluvial S–A =", "2nd fluvial S–A peak ="),
    ("Codo operativo Dd ≈", "Operational Dd elbow ≈"),
    ("Codo Dd ≈", "Dd elbow ≈"),
    ("Comparativa de Tiempos de Concentración (min)", "Time of Concentration Comparison (min)"),
    ("Comparativa de tiempos de concentración en minutos", "Time of concentration comparison in minutes"),
    ("Tiempo de concentración Tc (min)", "Time of concentration Tc (min)"),
    ("Hietograma de Diseño de la Cuenca", "Basin Design Hyetograph"),
    ("Hietograma de diseño de la cuenca P(t) y lluvia efectiva Pe(t)", "Basin design hyetograph P(t) & effective rainfall Pe(t)"),
    ("Hietograma de Diseño", "Design Hyetograph"),
    ("Hidrogramas de Crecida Q(t) + Hietograma Pe(t)", "Flood Hydrographs Q(t) + Effective Hyetograph Pe(t)"),
    ("Hidrogramas de crecida Q(t) y hietograma efectivo Pe(t)", "Flood hydrographs Q(t) & effective hyetograph Pe(t)"),
    ("Hidrogramas Q(t) + Hietograma Pe(t)", "Flood Hydrographs Q(t) + Pe(t) Hyetograph"),
    ("Hidrogramas Unitarios Sintéticos (1 mm", "Synthetic Unit Hydrographs (1 mm"),
    ("Hidrogramas unitarios sintéticos de 1 mm", "Synthetic 1 mm unit hydrographs"),
    ("Hidrogramas Unitarios (1 mm", "Unit Hydrographs (1 mm"),
    ("Hidrogramas triangulares racionales", "Rational triangular hydrographs"),
    ("Hidrograma Compuesto Mixto", "Mixed Composite Hydrograph"),
    ("Curva comparativa de caudales pico", "Comparative peak discharge curve"),
    ("Sensibilidad de Q100 frente a métodos de Tc", "Q100 sensitivity across Tc methods"),
    ("Coeficiente de escorrentía C por Tr y por cobertura", "Runoff coefficient C by Tr and land cover"),
    ("Evolución del coeficiente de escorrentía C(Tr) y desglose CLC por pendiente", "Runoff coefficient C(Tr) curve and CLC-by-slope breakdown"),
    ("Análisis de Número de Curva por cobertura y AMC", "Curve Number analysis by land cover and AMC"),
    ("Síntesis por macro-grupos CLC Nivel 1", "CLC Level 1 macro-group synthesis"),
    ("Distribución detallada de coberturas CLC Colombia", "Detailed CORINE Land Cover distribution"),
    ("Mapa de calor mensual de máximos 24 h e imputaciones", "Monthly heatmap of 24 h maxima and imputations"),
    ("Curva de frecuencia de máximos en 24 horas", "24 h extreme rainfall frequency curve"),
    ("Curva de frecuencia estación", "Station frequency curve"),
    ("Diagrama de razones de L-momentos", "L-moments ratio diagram"),
    ("Curvas IDF Método 1 AFH Campos Bell", "IDF Curves Method 1 FFA Campos-Bell"),
    ("Curvas IDF Método 2 INVIAS Regional", "IDF Curves Method 2 Regional INVIAS"),
    ("Caudal Q (m³/s)", "Discharge Q (m³/s)"),
    ("Q pico (m³/s)", "Peak Q (m³/s)"),
    ("Caudal unitario U (m³/s por mm de Pe)", "Unit discharge U (m³/s per mm Pe)"),
    ("Tiempo (h)", "Time (h)"),
    ("Lámina por bloque (mm)", "Block depth (mm)"),
    ("Lámina acumulada (mm)", "Cumulative depth (mm)"),
    ("Acumulada (mm)", "Cumulative (mm)"),
    ("Lluvia (mm)", "Rainfall (mm)"),
    ("P total", "Total P"),
    ("Pe efectiva", "Effective Pe"),
    ("Centroide Pe", "Pe centroid"),
    ("P acumulada", "Cumulative P"),
    ("Pe acumulada", "Cumulative Pe"),
    ("P acum.", "Cum. P"),
    ("Pe acum.", "Cum. Pe"),
    ("Caudales Pico", "Peak Discharges"),
    ("Curvas IDF", "IDF Curves"),
    ("Intensidad (mm/h)", "Intensity (mm/h)"),
    ("Periodo de retorno", "Return period"),
    ("años", "yr"),
    ("65 a)", "65 yr)"),
    ("· ⚠️ OSM Overpass sin respuesta (solo ESA WorldCover 10 m)", "· ⚠️ OSM Overpass unavailable (ESA WorldCover 10 m only)"),
    ("· ℹ️ Sin vías ni edificios registrados en OSM dentro de la cuenca", "· ℹ️ No OSM roads or buildings mapped within the watershed"),
    ("listo para Paso 6", "ready for Step 6"),
    ("CN automático desactivado (no se calcula ni se reporta)", "Auto CN disabled (not computed or reported)"),
)


# Ordenar automáticamente por longitud descendente para garantizar que ninguna
# palabra corta ("Cobertura", "Pendiente", "Método", "Nivel 1") intercepte nunca
# una frase técnica más larga ni produzca títulos mixtos ES/EN.
_PHRASE_ES_TO_EN_SORTED: tuple[tuple[str, str], ...] = tuple(
    sorted(PHRASE_ES_TO_EN, key=lambda kv: len(kv[0]), reverse=True)
)


def tr_text(text: str, lang: Optional[str] = None) -> str:
    """
    Traduce una cadena técnica ES -> EN cuando el idioma activo es 'en'.
    Cuando el idioma es 'es', retorna la cadena original sin modificaciones.
    """
    if not text or not is_english(lang):
        return text
    if text in EXACT_ES_TO_EN:
        return EXACT_ES_TO_EN[text]

    stripped = text.strip()
    if stripped in EXACT_ES_TO_EN:
        lead = text[: len(text) - len(text.lstrip())]
        trail = text[len(text.rstrip()):]
        return f"{lead}{EXACT_ES_TO_EN[stripped]}{trail}"

    out = text
    for pat, repl in REGEX_ES_TO_EN:
        out = pat.sub(repl, out)
    if out in EXACT_ES_TO_EN:
        return EXACT_ES_TO_EN[out]

    for es_phrase, en_phrase in _PHRASE_ES_TO_EN_SORTED:
        if es_phrase in out:
            out = out.replace(es_phrase, en_phrase)
    return out


def set_localized_text(widget, es_text: str, lang: Optional[str] = None) -> None:
    """
    Actualiza dinámicamente el texto de un QLabel/QAbstractButton guardando
    el origen en español (`_ht_src_text`) y aplicando traducción si EN está activo.
    """
    if widget is None:
        return
    widget.setProperty("_ht_src_text", es_text)
    target = (lang or get_language()).strip().lower()
    if target == "en":
        if "<" in es_text and ">" in es_text:
            widget.setText(localize_report_html(es_text, "en"))
        else:
            widget.setText(tr_text(es_text, "en"))
    else:
        widget.setText(es_text)


# =====================================================================
# 3. TRADUCCIÓN RECURSIVA REVERSIBLE DEL ÁRBOL DE WIDGETS QT6
# =====================================================================
def _remember_src(widget, prop_name: str, current_val):
    if widget.property(prop_name) is None:
        widget.setProperty(prop_name, current_val)
    return widget.property(prop_name)


def translate_widget_tree(root, lang: Optional[str] = None) -> None:
    """
    Traduce (o restaura a español original) de forma reversible todos los
    widgets Qt6 descendientes de `root` (incluidos QTextBrowser de Guías
    Técnicas y QLabel HTML), sin alterar nunca `itemData()` ni `objectName()`.
    """
    from qgis.PyQt.QtWidgets import (
        QAbstractButton,
        QComboBox,
        QDialog,
        QGroupBox,
        QLabel,
        QLineEdit,
        QTableWidget,
        QTabWidget,
        QTextBrowser,
        QWidget,
    )

    target_lang = (lang or get_language()).strip().lower()

    def _apply_plain(val: str) -> str:
        return tr_text(val, target_lang) if target_lang == "en" else val

    def _apply_rich_or_plain(val: str) -> str:
        if target_lang != "en":
            return val
        if val in EXACT_ES_TO_EN:
            return EXACT_ES_TO_EN[val]
        if "<" in val and ">" in val:
            return localize_report_html(val, "en")
        return tr_text(val, "en")

    def _qt_amp(val: str) -> str:
        # Escapa '&' simple a '&&' en botones y pestañas Qt para que no se oculte como atajo mnemónico
        return re.sub(r"(?<!&)&(?!&)", "&&", val)

    widgets = [root] + list(root.findChildren(QWidget))
    for w in widgets:
        if w.property("_ht_skip_i18n"):
            continue

        if isinstance(w, QDialog):
            wt = w.windowTitle()
            if wt:
                src = _remember_src(w, "_ht_src_wtitle", wt)
                w.setWindowTitle(_apply_plain(str(src)))

        tt = w.toolTip()
        if tt:
            src_tt = _remember_src(w, "_ht_src_tooltip", tt)
            w.setToolTip(_apply_plain(str(src_tt)))

        if isinstance(w, QTabWidget):
            orig_tabs = w.property("_ht_src_tabs")
            if orig_tabs is None or len(orig_tabs) != w.count():
                orig_tabs = [w.tabText(i) for i in range(w.count())]
                w.setProperty("_ht_src_tabs", orig_tabs)
            for idx, src_t in enumerate(orig_tabs):
                if idx < w.count():
                    w.setTabText(idx, _qt_amp(_apply_plain(str(src_t))))
        elif isinstance(w, QGroupBox):
            title = w.title()
            if title:
                src = _remember_src(w, "_ht_src_title", title)
                w.setTitle(_apply_plain(str(src)))
        elif isinstance(w, QAbstractButton):
            txt = w.text()
            if txt:
                src = _remember_src(w, "_ht_src_text", txt)
                w.setText(_qt_amp(_apply_plain(str(src))))
        elif isinstance(w, QLabel):
            txt = w.text()
            if txt:
                src = _remember_src(w, "_ht_src_text", txt)
                w.setText(_apply_rich_or_plain(str(src)))
        elif isinstance(w, QLineEdit):
            ph = w.placeholderText()
            if ph:
                src = _remember_src(w, "_ht_src_placeholder", ph)
                w.setPlaceholderText(_apply_plain(str(src)))
        elif isinstance(w, QTextBrowser):
            html_now = w.toHtml()
            if html_now:
                src_html = _remember_src(w, "_ht_src_html", html_now)
                if target_lang == "en":
                    w.setHtml(localize_report_html(str(src_html), "en"))
                else:
                    w.setHtml(str(src_html))
        elif isinstance(w, QComboBox):
            if w.metaObject().className() == "QgsMapLayerComboBox":
                continue
            orig_items = w.property("_ht_src_items")
            if orig_items is None or len(orig_items) != w.count():
                orig_items = [w.itemText(i) for i in range(w.count())]
                w.setProperty("_ht_src_items", orig_items)
            for idx, src_it in enumerate(orig_items):
                if idx < w.count():
                    w.setItemText(idx, _apply_plain(str(src_it)))
        elif isinstance(w, QTableWidget):
            cols = w.columnCount()
            if cols > 0:
                orig_hdr = w.property("_ht_src_headers")
                if orig_hdr is None or len(orig_hdr) != cols:
                    orig_hdr = [
                        w.horizontalHeaderItem(i).text() if w.horizontalHeaderItem(i) else ""
                        for i in range(cols)
                    ]
                    w.setProperty("_ht_src_headers", orig_hdr)
                for idx, src_h in enumerate(orig_hdr):
                    item = w.horizontalHeaderItem(idx)
                    if item is not None and src_h:
                        item.setText(_apply_plain(str(src_h)))


# =====================================================================
# 4. LOCALIZACIÓN DE FIGURAS MATPLOTLIB Y REPORTES HTML5
# =====================================================================
def localize_matplotlib_figure(fig, lang: Optional[str] = None) -> None:
    """
    Traduce en sitio títulos, ejes, leyendas y anotaciones de una figura
    Matplotlib cuando el idioma activo es inglés ('en'). No-op en 'es'.
    """
    if fig is None or not is_english(lang):
        return
    try:
        st = getattr(fig, "_suptitle", None)
        if st is not None and st.get_text():
            st.set_text(tr_text(st.get_text(), "en"))
        for ax in fig.get_axes():
            if ax.get_title():
                ax.set_title(tr_text(ax.get_title(), "en"))
            if ax.get_xlabel():
                ax.set_xlabel(tr_text(ax.get_xlabel(), "en"))
            if ax.get_ylabel():
                ax.set_ylabel(tr_text(ax.get_ylabel(), "en"))
            leg = ax.get_legend()
            if leg is not None:
                lt = leg.get_title()
                if lt is not None and lt.get_text():
                    lt.set_text(tr_text(lt.get_text(), "en"))
                for t_obj in leg.get_texts():
                    if t_obj.get_text():
                        t_obj.set_text(tr_text(t_obj.get_text(), "en"))
            for t_obj in ax.texts:
                if t_obj.get_text():
                    t_obj.set_text(tr_text(t_obj.get_text(), "en"))
            # Traducir etiquetas categóricas de ejes (FixedFormatter y StrCategoryFormatter) sin UserWarning
            from matplotlib.category import StrCategoryFormatter
            from matplotlib.ticker import FixedFormatter, FuncFormatter
            for axis_obj in (ax.xaxis, ax.yaxis):
                fmt = axis_obj.get_major_formatter()
                if isinstance(fmt, FixedFormatter) and getattr(fmt, "seq", None):
                    fmt.seq = [tr_text(str(s), "en") if s else s for s in fmt.seq]
                elif isinstance(fmt, StrCategoryFormatter):
                    def _tr_fmt(val, pos, _orig=fmt):
                        s = _orig(val, pos)
                        return tr_text(str(s), "en") if s else s
                    axis_obj.set_major_formatter(FuncFormatter(_tr_fmt))
    except Exception as exc:
        _LOGGER.debug("Localización Matplotlib omitida: %s", exc)


_PROTECTED_BLOCK_RE = re.compile(
    r"(<style\b[^>]*>.*?</style>|<script\b[^>]*>.*?</script>|<ol\s+class=\"ref-list\"[^>]*>.*?</ol>|data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=]+)",
    re.S | re.I,
)
_TAG_SPLIT_RE = re.compile(r"(<[^>]+>)")
_ATTR_TRANSLATE_RE = re.compile(r'\b(alt|title|aria-label)="([^"]+)"')


def localize_report_html(html: str, lang: Optional[str] = None) -> str:
    """
    Localiza un informe HTML5 autocontenido (o guía QTextBrowser) a inglés
    cuando el idioma activo es 'en', protegiendo íntegramente <style>,
    <script>, lista bibliográfica <ol class="ref-list"> y PNG base64.
    En 'es' retorna el HTML original byte a byte sin alteraciones.
    """
    if not html or not is_english(lang):
        return html

    parts = _PROTECTED_BLOCK_RE.split(html)
    out_parts: list[str] = []
    for idx, chunk in enumerate(parts):
        if idx % 2 == 1:
            out_parts.append(chunk)
            continue

        chunk = chunk.replace('<html lang="es">', '<html lang="en">')

        # Fase 1: Traducción de bloques/oraciones completas preservando tags inline (<i>, <sub>, <sup>, <strong>, <span>)
        for pat, repl in HTML_BLOCK_REGEX_ES_TO_EN:
            chunk = pat.sub(repl, chunk)

        # Fase 2: Traducción de atributos (alt/title/aria-label) y nodos de texto hoja restantes
        sub_tokens = _TAG_SPLIT_RE.split(chunk)
        rebuilt: list[str] = []
        for tok in sub_tokens:
            if not tok:
                continue
            if tok.startswith("<") and tok.endswith(">"):
                tok = _ATTR_TRANSLATE_RE.sub(
                    lambda m: f'{m.group(1)}="{tr_text(m.group(2), "en")}"',
                    tok,
                )
                rebuilt.append(tok)
            else:
                rebuilt.append(tr_text(tok, "en"))
        out_parts.append("".join(rebuilt))

    return "".join(out_parts)
