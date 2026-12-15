# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Módulo de Simbología Topográfica Robusto: HydroTorrens
 Archivo: core/symbology.py
 Autor: Edison Osvaldo Olaya Cortes
 Email: edison.olaya.ing@gmail.com

 Diagnostica y corrige el rango dinámico de elevación (filtrando NoData)
 para garantizar la visualización continua de la rampa Terrain en QGIS 4.2.
-------------------------------------------------------------------------------
"""

from qgis.core import (
    QgsRasterLayer, QgsSingleBandPseudoColorRenderer, 
    QgsColorRampShader, QgsRasterBandStats, QgsRasterShader,
    QgsContrastEnhancement, QgsHillshadeRenderer, Qgis, QgsMessageLog,
    QgsPalettedRasterRenderer, QgsVectorLayer, QgsLineSymbol,
    QgsSingleSymbolRenderer, QgsCategorizedSymbolRenderer, QgsRendererCategory,
    QgsPalLayerSettings, QgsRuleBasedLabeling, QgsTextFormat, QgsTextBufferSettings,
    QgsUnitTypes
)
from qgis.PyQt.QtGui import QColor, QPainter
import numpy as np
from osgeo import gdal


class HydrologySymbology:
    """Clase para el estilizado y renderizado topográfico de MDEs."""

    @staticmethod
    def apply_terrain_style(raster_layer: QgsRasterLayer, log_callback=None) -> bool:
        """
        Calcula estadisticas reales ignorando valores NoData y aplica la paleta Terrain.

        :param raster_layer: Capa MDE de entrada (GeoTIFF).
        :param log_callback: Callback para enviar registros a la GUI.
        :return: True si la simbología se aplicó correctamente.
        """
        if not raster_layer or not raster_layer.isValid():
            if log_callback: log_callback("❌ Error Symbology: Capa ráster no válida.")
            return False

        provider = raster_layer.dataProvider()
        band = 1

        # --- 1. OBTENCIÓN DE ESTADÍSTICAS REALES FILTRANDO NODATA ---
        # Fuerza el cálculo excluyendo valores nulos del motor SAGA (-9999)
        # NOTA QGIS 4.0: QgsRasterBandStats.All fue eliminado; el flag ahora
        # vive en Qgis.RasterBandStatistic (antes en 3.x era una constante
        # de la propia clase QgsRasterBandStats).
        stats = provider.bandStatistics(band, Qgis.RasterBandStatistic.All)
        min_val = stats.minimumValue
        max_val = stats.maximumValue

        if log_callback:
            log_callback(f"📊 Estadísticas Estadísticas detectadas: Z_min={min_val:.2f} m, Z_max={max_val:.2f} m")

        # Si el rango es anómalo por NoData residual, recalcular con muestra directa
        if min_val < -1000 or max_val > 9000:
            if log_callback: log_callback("⚠️ Ajustando rango dinámico por valores anómalos NoData...")
            min_val = max(min_val, 0.0)

        if min_val >= max_val:
            max_val = min_val + 10.0

        # --- 2. CONSTRUCCIÓN DE LA PALETA TERRAIN (COLOR RAMP) ---
        rango = max_val - min_val
        
        color_ramp_items = [
            QgsColorRampShader.ColorRampItem(min_val, QColor("#2e7559"), f"{min_val:.1f} m"),                      # Valle Verde
            QgsColorRampShader.ColorRampItem(min_val + (rango * 0.25), QColor("#a2b66b"), f"{min_val + (rango * 0.25):.1f} m"),  # Verde claro
            QgsColorRampShader.ColorRampItem(min_val + (rango * 0.50), QColor("#ded6a3"), f"{min_val + (rango * 0.50):.1f} m"),  # Amarillo/Arena
            QgsColorRampShader.ColorRampItem(min_val + (rango * 0.75), QColor("#9f6b48"), f"{min_val + (rango * 0.75):.1f} m"),  # Marrón
            QgsColorRampShader.ColorRampItem(max_val, QColor("#ffffff"), f"{max_val:.1f} m")                     # Blanco Cima
        ]

        shader_fcn = QgsColorRampShader()
        # NOTA QGIS 4.0: QgsColorRampShader.Interpolated fue eliminado; el
        # modo de interpolación ahora vive en Qgis.ShaderInterpolationMethod.
        shader_fcn.setColorRampType(Qgis.ShaderInterpolationMethod.Linear)
        shader_fcn.setColorRampItemList(color_ramp_items)

        raster_shader = QgsRasterShader()
        raster_shader.setRasterShaderFunction(shader_fcn)

        # --- 3. CREACIÓN Y ASIGNACIÓN DEL RENDERIZADOR ---
        renderer = QgsSingleBandPseudoColorRenderer(provider, band, raster_shader)
        renderer.setClassificationMin(min_val)
        renderer.setClassificationMax(max_val)

        raster_layer.setRenderer(renderer)

        # NOTA: aquí solía haber un bloque de QgsContrastEnhancement +
        # raster_layer.setContrastEnhancement(...). Se retiró: ese método
        # está pensado para renderers de banda gris/multibanda, y sobre
        # un QgsSingleBandPseudoColorRenderer termina reemplazando el
        # renderer recién asignado por uno genérico -- es decir, borra
        # la rampa de colores que se acaba de construir arriba.

        raster_layer.triggerRepaint()
        return True

    @staticmethod
    def create_hillshade_layer(dem_layer: QgsRasterLayer, altitude: float = 45.0, azimuth: float = 315.0) -> QgsRasterLayer:
        """
        Genera la capa secundaria Hillshade en modo Multiply.
        """
        if not dem_layer or not dem_layer.isValid():
            return None

        hillshade_layer = QgsRasterLayer(dem_layer.source(), f"{dem_layer.name()}_Sombreado")
        provider = hillshade_layer.dataProvider()

        renderer = QgsHillshadeRenderer(provider, 1, azimuth, altitude)
        renderer.setZFactor(1.0)
        hillshade_layer.setRenderer(renderer)

        # Modo de Mezcla Multiply (Compatible con Qt6)
        try:
            hillshade_layer.setBlendMode(QPainter.CompositionMode.CompositionMode_Multiply)
        except (AttributeError, TypeError):
            hillshade_layer.setBlendMode(13)

        hillshade_layer.triggerRepaint()
        return hillshade_layer

    # -------------------------------------------------------------------
    # RED DE DRENAJE: estilos para Acumulación, Dirección, Strahler y Canales
    # -------------------------------------------------------------------
    @staticmethod
    def style_flow_accumulation(raster_layer: QgsRasterLayer, log_callback=None) -> bool:
        """
        Estilo por cuantiles (no lineal). La acumulación de flujo es muy
        asimétrica: casi todas las celdas tienen valores bajos y solo los
        cauces principales tienen valores muy altos. Una rampa lineal
        min-max dejaría casi todo el mapa de un solo color.
        """
        if not raster_layer or not raster_layer.isValid():
            if log_callback: log_callback("❌ Error Symbology: capa de Acumulación de Flujo no válida.")
            return False

        ds = gdal.Open(raster_layer.source())
        if ds is None:
            return False
        band = ds.GetRasterBand(1)
        nodata = band.GetNoDataValue()
        arr = band.ReadAsArray()
        if arr is None:
            return False

        # Muestreo para rendimiento en rásteres grandes
        step_y = max(1, arr.shape[0] // 500)
        step_x = max(1, arr.shape[1] // 500)
        sample = arr[::step_y, ::step_x].astype(np.float64)
        if nodata is not None:
            sample = sample[sample != nodata]
        sample = sample[np.isfinite(sample)]
        if sample.size == 0:
            return False

        percentiles = [0, 50, 75, 90, 96, 99, 99.9, 100]
        breaks = np.percentile(sample, percentiles)
        colors = ["#eaf3ff", "#b8d8f5", "#7fb8e8", "#4a93d9",
                  "#2166ac", "#0b4a8f", "#062f5c", "#01152e"]

        items = [
            QgsColorRampShader.ColorRampItem(float(b), QColor(c), f"{b:,.0f}")
            for b, c in zip(breaks, colors)
        ]

        shader_fcn = QgsColorRampShader()
        shader_fcn.setColorRampType(Qgis.ShaderInterpolationMethod.Linear)
        shader_fcn.setColorRampItemList(items)

        raster_shader = QgsRasterShader()
        raster_shader.setRasterShaderFunction(shader_fcn)

        provider = raster_layer.dataProvider()
        renderer = QgsSingleBandPseudoColorRenderer(provider, 1, raster_shader)
        renderer.setClassificationMin(float(breaks[0]))
        renderer.setClassificationMax(float(breaks[-1]))
        raster_layer.setRenderer(renderer)
        raster_layer.triggerRepaint()

        if log_callback:
            log_callback("🎨 Estilo de Acumulación de Flujo aplicado (clasificación por cuantiles).")
        return True

    @staticmethod
    def style_flow_direction(raster_layer: QgsRasterLayer, log_callback=None) -> bool:
        """
        Paleta categórica de 8 clases para los códigos de dirección D8 de
        SAGA (0-7, en sentido horario a partir del Este).
        """
        if not raster_layer or not raster_layer.isValid():
            if log_callback: log_callback("❌ Error Symbology: capa de Dirección de Flujo no válida.")
            return False

        compass = ["E", "SE", "S", "SW", "W", "NW", "N", "NE"]
        wheel_colors = ["#e6194b", "#f58231", "#ffe119", "#bfef45",
                         "#3cb44b", "#42d4f4", "#4363d8", "#911eb4"]

        classes = [
            QgsPalettedRasterRenderer.Class(i, QColor(wheel_colors[i]), f"{i} - {compass[i]}")
            for i in range(8)
        ]

        renderer = QgsPalettedRasterRenderer(raster_layer.dataProvider(), 1, classes)
        raster_layer.setRenderer(renderer)
        raster_layer.triggerRepaint()

        if log_callback:
            log_callback("🎨 Estilo de Dirección de Flujo aplicado (8 clases D8).")
        return True

    @staticmethod
    def style_strahler_order(raster_layer: QgsRasterLayer, log_callback=None) -> bool:
        """Rampa secuencial azul clara (orden bajo) a azul oscura (orden alto)."""
        if not raster_layer or not raster_layer.isValid():
            if log_callback: log_callback("❌ Error Symbology: capa de Orden de Strahler no válida.")
            return False

        stats = raster_layer.dataProvider().bandStatistics(1, Qgis.RasterBandStatistic.All)
        min_val = max(stats.minimumValue, 1.0)
        max_val = max(stats.maximumValue, min_val + 1.0)

        color_ramp_items = [
            QgsColorRampShader.ColorRampItem(min_val, QColor("#c6dbef"), f"Orden {min_val:.0f}"),
            QgsColorRampShader.ColorRampItem(
                min_val + (max_val - min_val) * 0.5, QColor("#3182bd"), "Orden medio"
            ),
            QgsColorRampShader.ColorRampItem(max_val, QColor("#08306b"), f"Orden {max_val:.0f}"),
        ]

        shader_fcn = QgsColorRampShader()
        shader_fcn.setColorRampType(Qgis.ShaderInterpolationMethod.Linear)
        shader_fcn.setColorRampItemList(color_ramp_items)

        raster_shader = QgsRasterShader()
        raster_shader.setRasterShaderFunction(shader_fcn)

        renderer = QgsSingleBandPseudoColorRenderer(raster_layer.dataProvider(), 1, raster_shader)
        renderer.setClassificationMin(min_val)
        renderer.setClassificationMax(max_val)
        raster_layer.setRenderer(renderer)
        raster_layer.triggerRepaint()

        if log_callback:
            log_callback("🎨 Estilo de Orden de Strahler aplicado.")
        return True

    @staticmethod
    def _detect_strahler_field(vector_layer: QgsVectorLayer):
        """Busca el campo de Orden de Strahler por coincidencia parcial de nombre."""
        for f in vector_layer.fields():
            if "ORDER" in f.name().upper() or "STRAHLER" in f.name().upper():
                return f.name()
        return None

    @staticmethod
    def style_drainage_network_vector(vector_layer: QgsVectorLayer, log_callback=None) -> bool:
        """
        Estiliza la red de drenaje vectorial: grosor y color de línea
        graduados según el campo de Orden de Strahler (cauces de mayor
        orden se ven más gruesos y oscuros).
        """
        if not vector_layer or not vector_layer.isValid():
            if log_callback: log_callback("❌ Error Symbology: capa de Red de Drenaje no válida.")
            return False

        # El nombre exacto del campo de orden puede variar según la
        # versión del proveedor SAGA; se busca por coincidencia parcial.
        field_name = HydrologySymbology._detect_strahler_field(vector_layer)

        if field_name is None:
            if log_callback:
                log_callback("⚠️ No se encontró un campo de Orden de Strahler; se aplica estilo uniforme.")
            symbol = QgsLineSymbol.createSimple({'color': '#1a5fb4', 'width': '0.4'})
            vector_layer.setRenderer(QgsSingleSymbolRenderer(symbol))
            vector_layer.triggerRepaint()
            return True

        idx = vector_layer.fields().indexFromName(field_name)
        values = sorted({
            feat.attributes()[idx] for feat in vector_layer.getFeatures()
            if feat.attributes()[idx] is not None
        })
        if not values:
            return False

        max_order = max(values) or 1
        categories = []
        for order_val in values:
            t = float(order_val) / float(max_order)
            width = 0.05 + t * 0.45
            r = int(140 - 120 * t)
            g = int(180 - 140 * t)
            b = int(230 - 60 * t)
            symbol = QgsLineSymbol.createSimple({
                'color': f'{r},{g},{b}', 'width': str(round(width, 2))
            })
            categories.append(QgsRendererCategory(order_val, symbol, f"Orden {order_val}"))

        renderer = QgsCategorizedSymbolRenderer(field_name, categories)
        vector_layer.setRenderer(renderer)
        vector_layer.triggerRepaint()

        if log_callback:
            log_callback(f"🎨 Estilo de Red de Drenaje aplicado (por campo '{field_name}').")
        return True

    @staticmethod
    def style_drainage_network_labels(vector_layer: QgsVectorLayer, log_callback=None) -> bool:
        """
        Etiqueta cada tramo de la Red de Drenaje con su Orden de Strahler.
        El tamaño de letra escala con el orden (igual criterio que el
        grosor de línea): cauces principales con letra más grande y en
        negrita, afluentes menores con letra pequeña. Incluye halo
        blanco para que el texto se lea sobre el relieve de fondo.
        """
        if not vector_layer or not vector_layer.isValid():
            if log_callback: log_callback("⚠️ Capa de Red de Drenaje no válida; se omiten etiquetas.")
            return False

        field_name = HydrologySymbology._detect_strahler_field(vector_layer)
        if field_name is None:
            if log_callback:
                log_callback("⚠️ No se encontró campo de Orden de Strahler; no se generan etiquetas.")
            return False

        idx = vector_layer.fields().indexFromName(field_name)
        values = sorted({
            feat.attributes()[idx] for feat in vector_layer.getFeatures()
            if feat.attributes()[idx] is not None
        })
        if not values:
            return False
        max_order = max(values) or 1

        placement_curved = Qgis.LabelPlacement.Curved
        size_unit_points = Qgis.RenderUnit.Points

        root_rule = QgsRuleBasedLabeling.Rule(QgsPalLayerSettings())

        for order_val in values:
            t = float(order_val) / float(max_order)
            font_size = 7.0 + t * 6.0  # 7pt (orden bajo) a 13pt (cauce principal)

            text_format = QgsTextFormat()
            font = text_format.font()
            font.setBold(order_val == max_order)
            text_format.setFont(font)
            text_format.setSize(font_size)
            text_format.setSizeUnit(size_unit_points)
            text_format.setColor(QColor("#0b3d66"))

            buffer_settings = QgsTextBufferSettings()
            buffer_settings.setEnabled(True)
            buffer_settings.setSize(0.8)
            buffer_settings.setColor(QColor(255, 255, 255, 220))
            text_format.setBuffer(buffer_settings)

            label_settings = QgsPalLayerSettings()
            label_settings.fieldName = f'\'Orden \' || "{field_name}"'
            label_settings.isExpression = True
            label_settings.placement = placement_curved
            label_settings.setFormat(text_format)
            label_settings.dist = 1.0

            rule = QgsRuleBasedLabeling.Rule(
                label_settings,
                filterExp=f'"{field_name}" = {order_val}',
                description=f"Orden {order_val}"
            )
            root_rule.appendChild(rule)

        vector_layer.setLabeling(QgsRuleBasedLabeling(root_rule))
        vector_layer.setLabelsEnabled(True)
        vector_layer.triggerRepaint()

        if log_callback:
            log_callback(f"🏷️ Etiquetas de Orden de Strahler aplicadas (campo '{field_name}').")
        return True

    @staticmethod
    def style_drainage_basins_vector(vector_layer: QgsVectorLayer, log_callback=None) -> bool:
        """Relleno categórico semi-transparente, un color distinto por cuenca."""
        if not vector_layer or not vector_layer.isValid():
            if log_callback: log_callback("⚠️ Capa de Cuencas de Drenaje no válida; se omite estilo.")
            return False

        from qgis.core import QgsFillSymbol

        fields = vector_layer.fields()
        id_field = fields[0].name() if len(fields) > 0 else None
        if id_field is None:
            return False

        idx = fields.indexFromName(id_field)
        values = sorted({
            feat.attributes()[idx] for feat in vector_layer.getFeatures()
            if feat.attributes()[idx] is not None
        })
        if not values:
            return False

        categories = []
        n = len(values)
        for i, val in enumerate(values):
            hue = int(360 * i / max(n, 1))
            color = QColor.fromHsv(hue, 110, 235, 140)  # semi-transparente
            symbol = QgsFillSymbol.createSimple({
                'color': color.name(),
                'outline_color': '#4d4d4d',
                'outline_width': '0.25',
            })
            try:
                symbol.setOpacity(0.55)
            except AttributeError:
                pass
            categories.append(QgsRendererCategory(val, symbol, f"Cuenca {val}"))

        renderer = QgsCategorizedSymbolRenderer(id_field, categories)
        vector_layer.setRenderer(renderer)
        vector_layer.triggerRepaint()

        if log_callback:
            log_callback(f"🎨 Estilo de Cuencas de Drenaje aplicado ({n} cuencas).")
        return True

    @staticmethod
    def style_watershed_polygon(vector_layer: QgsVectorLayer, log_callback=None) -> bool:
        """
        Resalta el polígono de la cuenca delimitada (Upslope Area →
        vectorizado y disuelto): relleno naranja semi-transparente y
        contorno grueso, para que destaque sobre el relieve y la red
        de drenaje de fondo.
        """
        if not vector_layer or not vector_layer.isValid():
            if log_callback: log_callback("⚠️ Capa de Cuenca Delimitada no válida; se omite estilo.")
            return False

        from qgis.core import QgsFillSymbol

        symbol = QgsFillSymbol.createSimple({
            'color': '255,165,0,45',       # naranja, muy transparente
            'outline_color': '#d2691e',
            'outline_width': '0.9',
            'outline_style': 'solid',
        })
        vector_layer.setRenderer(QgsSingleSymbolRenderer(symbol))
        vector_layer.triggerRepaint()

        if log_callback:
            log_callback("🎨 Estilo de Cuenca Delimitada aplicado.")
        return True

    @staticmethod
    def style_pour_point(vector_layer: QgsVectorLayer, log_callback=None) -> bool:
        """Resalta el punto de drenaje seleccionado con un símbolo de estrella."""
        if not vector_layer or not vector_layer.isValid():
            if log_callback: log_callback("⚠️ Capa de Punto de Drenaje no válida; se omite estilo.")
            return False

        from qgis.core import QgsMarkerSymbol

        symbol = QgsMarkerSymbol.createSimple({
            'name': 'star',
            'color': '#ffcc00',
            'outline_color': '#7a4a00',
            'outline_width': '0.6',
            'size': '5',
        })
        vector_layer.setRenderer(QgsSingleSymbolRenderer(symbol))
        vector_layer.triggerRepaint()

        if log_callback:
            log_callback("🎨 Estilo de Punto de Drenaje aplicado.")
        return True

    @staticmethod
    def style_main_channel(vector_layer: QgsVectorLayer, log_callback=None) -> bool:
        """
        Resalta el Cauce Principal: línea gruesa en color de alto
        contraste con un halo blanco (efecto 'glow'), para que destaque
        sobre la Red de Drenaje completa (graduada por Orden de Strahler)
        y sobre el Relieve de fondo.
        """
        if not vector_layer or not vector_layer.isValid():
            if log_callback: log_callback("⚠️ Capa de Cauce Principal no válida; se omite estilo.")
            return False

        from qgis.core import QgsSimpleLineSymbolLayer

        symbol = QgsLineSymbol.createSimple({
            'color': '#ff1744',       # rojo brillante, alto contraste
            'width': '1.1',
            'capstyle': 'round',
            'joinstyle': 'round',
        })
        # Halo blanco: una segunda capa del símbolo, más ancha, debajo de
        # la línea roja, para que se lea incluso sobre fondos oscuros.
        halo_layer = QgsSimpleLineSymbolLayer.create({
            'color': '255,255,255,200',
            'width': '2.0',
            'capstyle': 'round',
            'joinstyle': 'round',
        })
        symbol.insertSymbolLayer(0, halo_layer)

        vector_layer.setRenderer(QgsSingleSymbolRenderer(symbol))
        vector_layer.triggerRepaint()

        if log_callback:
            log_callback("🎨 Estilo de Cauce Principal aplicado (resaltado).")
        return True

    @staticmethod
    def style_fill_difference(raster_layer: QgsRasterLayer, log_callback=None) -> bool:
        """
        Estilo para el ráster de diferencia MDE original vs. MDE corregido
        (ver core/dem_diff.py): rampa secuencial amarillo->rojo por
        percentiles, que resalta dónde y cuánto se rellenaron depresiones.
        Las celdas sin cambio significativo quedan en NoData (transparentes).
        """
        if not raster_layer or not raster_layer.isValid():
            if log_callback: log_callback("⚠️ Capa de Zonas Modificadas no válida; se omite estilo.")
            return False

        from osgeo import gdal
        import numpy as np

        ds = gdal.Open(raster_layer.source())
        band = ds.GetRasterBand(1)
        nodata = band.GetNoDataValue()
        arr = band.ReadAsArray().astype(np.float64)
        ds = None
        valid = arr[arr != nodata] if nodata is not None else arr.flatten()
        valid = valid[valid > 0]
        if valid.size == 0:
            if log_callback: log_callback("⚠️ Sin celdas modificadas para estilizar.")
            return False

        breaks = np.percentile(valid, [0, 25, 50, 75, 100])
        colors = ["#fff9c4", "#ffca28", "#fb8c00", "#e64a19", "#b71c1c"]
        items = [
            QgsColorRampShader.ColorRampItem(float(b), QColor(c), f"{b:.2f} m")
            for b, c in zip(breaks, colors)
        ]

        shader_fcn = QgsColorRampShader()
        shader_fcn.setColorRampType(Qgis.ShaderInterpolationMethod.Linear)
        shader_fcn.setColorRampItemList(items)

        raster_shader = QgsRasterShader()
        raster_shader.setRasterShaderFunction(shader_fcn)

        provider = raster_layer.dataProvider()
        renderer = QgsSingleBandPseudoColorRenderer(provider, 1, raster_shader)
        renderer.setClassificationMin(float(breaks[0]))
        renderer.setClassificationMax(float(breaks[-1]))
        renderer.setOpacity(0.85)
        raster_layer.setRenderer(renderer)
        raster_layer.triggerRepaint()

        if log_callback:
            log_callback("🎨 Estilo de Zonas Modificadas aplicado.")
        return True

    @staticmethod
    def style_land_cover(vector_layer: QgsVectorLayer, log_callback=None) -> bool:
        """
        Estilo categórico para la Cobertura de la Tierra disuelta (ver
        core/land_cover_fetcher.py): un color por categoría, usando la
        tabla oficial de colores CORINE Land Cover - Colombia (ver
        core/clc_colors.py), más una etiqueta con el nombre de la
        cobertura sobre cada polígono.
        """
        if not vector_layer or not vector_layer.isValid():
            if log_callback: log_callback("⚠️ Capa de Cobertura de la Tierra no válida; se omite estilo.")
            return False

        from qgis.core import (
            QgsFillSymbol, QgsCategorizedSymbolRenderer, QgsRendererCategory,
            QgsPalLayerSettings, QgsTextFormat, QgsTextBufferSettings,
            QgsVectorLayerSimpleLabeling
        )
        from .clc_colors import get_clc_color

        fields = vector_layer.fields()
        if fields.indexFromName("COD_CLC") < 0 or fields.indexFromName("CATEGORIA") < 0:
            if log_callback:
                log_callback("⚠️ La capa no tiene los campos esperados (COD_CLC/CATEGORIA); se omite estilo.")
            return False

        code_idx = fields.indexFromName("COD_CLC")
        categories_seen = {}
        for feat in vector_layer.getFeatures():
            code = feat.attributes()[code_idx]
            if code is not None and code not in categories_seen:
                categories_seen[code] = feat.attribute("NOMBRE") or feat.attribute("CATEGORIA") or str(code)

        renderer_categories = []
        for code, label in sorted(categories_seen.items()):
            color_hex = get_clc_color(code)
            symbol = QgsFillSymbol.createSimple({
                'color': color_hex,
                'outline_color': '#4d4d4d',
                'outline_width': '0.15',
            })
            renderer_categories.append(QgsRendererCategory(code, symbol, label))

        renderer = QgsCategorizedSymbolRenderer("COD_CLC", renderer_categories)
        vector_layer.setRenderer(renderer)

        # Etiqueta simple con el nombre de la cobertura (un tamaño fijo,
        # a diferencia del etiquetado por reglas de la Red de Drenaje,
        # ya que aquí no hay un orden jerárquico que graduar).
        label_settings = QgsPalLayerSettings()
        label_settings.fieldName = "NOMBRE"
        label_settings.isExpression = False

        text_format = QgsTextFormat()
        text_format.setSize(8.0)
        text_format.setColor(QColor("#1a1a1a"))

        buffer_settings = QgsTextBufferSettings()
        buffer_settings.setEnabled(True)
        buffer_settings.setSize(0.8)
        buffer_settings.setColor(QColor(255, 255, 255, 200))
        text_format.setBuffer(buffer_settings)

        label_settings.setFormat(text_format)

        vector_layer.setLabeling(QgsVectorLayerSimpleLabeling(label_settings))
        vector_layer.setLabelsEnabled(True)
        vector_layer.triggerRepaint()

        if log_callback:
            log_callback(f"🎨 Estilo de Cobertura de la Tierra aplicado ({len(renderer_categories)} categorías).")
        return True

    @staticmethod
    def style_ideam_stations(vector_layer: QgsVectorLayer, log_callback=None) -> bool:
        """
        Estilo categórico por estado operativo para estaciones IDEAM de
        influencia (Activa: esmeralda, En Mantenimiento: ámbar, Suspendida: gris)
        con etiqueta de código y peso de Thiessen (%).
        """
        if not vector_layer or not vector_layer.isValid():
            if log_callback:
                log_callback("Capa de estaciones IDEAM no válida; se omite estilo.")
            return False

        from qgis.core import (
            QgsCategorizedSymbolRenderer,
            QgsMarkerSymbol,
            QgsPalLayerSettings,
            QgsRendererCategory,
            QgsTextBufferSettings,
            QgsTextFormat,
            QgsVectorLayerSimpleLabeling,
        )

        state_palette = [
            ("Activa", "#10b981", "3.4", "Estación Activa"),
            ("En Mantenimiento", "#f59e0b", "3.2", "En Mantenimiento"),
            ("Suspendida", "#64748b", "2.8", "Estación Suspendida"),
        ]

        categories = []
        for state_val, color_hex, size_mm, label in state_palette:
            symbol = QgsMarkerSymbol.createSimple({
                "name": "circle",
                "color": color_hex,
                "outline_color": "#ffffff",
                "outline_width": "0.5",
                "size": size_mm,
            })
            categories.append(QgsRendererCategory(state_val, symbol, label))

        default_symbol = QgsMarkerSymbol.createSimple({
            "name": "circle",
            "color": "#1a5fb4",
            "outline_color": "#ffffff",
            "outline_width": "0.5",
            "size": "3.0",
        })
        categories.append(QgsRendererCategory(None, default_symbol, "Otro estado"))

        renderer = QgsCategorizedSymbolRenderer("estado", categories)
        vector_layer.setRenderer(renderer)

        label_settings = QgsPalLayerSettings()
        label_settings.fieldName = (
            "CASE WHEN \"peso_pct\" > 0 "
            "THEN \"codigo\" || ' (' || format_number(\"peso_pct\", 1) || '%)' "
            "ELSE \"codigo\" END"
        )
        label_settings.isExpression = True
        label_settings.dist = 1.8

        text_format = QgsTextFormat()
        text_format.setSize(8.0)
        text_format.setColor(QColor("#0f2942"))

        buffer_settings = QgsTextBufferSettings()
        buffer_settings.setEnabled(True)
        buffer_settings.setSize(0.9)
        buffer_settings.setColor(QColor(255, 255, 255, 225))
        text_format.setBuffer(buffer_settings)
        label_settings.setFormat(text_format)

        vector_layer.setLabeling(QgsVectorLayerSimpleLabeling(label_settings))
        vector_layer.setLabelsEnabled(True)
        vector_layer.triggerRepaint()

        if log_callback:
            log_callback("Estilo categórico aplicado a Estaciones IDEAM de influencia.")
        return True

    @staticmethod
    def style_thiessen_polygons(vector_layer: QgsVectorLayer, log_callback=None) -> bool:
        """
        Estilo categórico traslúcido para polígonos de Thiessen recortados a la
        cuenca, con contorno azul técnico y etiqueta de código y peso (%).
        """
        if not vector_layer or not vector_layer.isValid():
            if log_callback:
                log_callback("Capa de Polígonos de Thiessen no válida; se omite estilo.")
            return False

        from qgis.core import (
            QgsCategorizedSymbolRenderer,
            QgsFillSymbol,
            QgsPalLayerSettings,
            QgsRendererCategory,
            QgsTextBufferSettings,
            QgsTextFormat,
            QgsVectorLayerSimpleLabeling,
        )

        palette_rgba = [
            "26,95,180,58",
            "0,145,213,58",
            "16,185,129,58",
            "245,158,11,58",
            "99,102,241,58",
            "14,165,233,58",
            "20,184,166,58",
            "234,88,12,58",
        ]

        seen: list[tuple[str, float]] = []
        seen_codes: set[str] = set()
        for feat in vector_layer.getFeatures():
            code = str(feat["codigo"] or "")
            if code and code not in seen_codes:
                seen_codes.add(code)
                pct = float(feat["peso_pct"] or 0.0)
                seen.append((code, pct))

        categories = []
        for idx, (code, pct) in enumerate(sorted(seen, key=lambda x: -x[1])):
            symbol = QgsFillSymbol.createSimple({
                "color": palette_rgba[idx % len(palette_rgba)],
                "outline_color": "#1a5fb4",
                "outline_width": "0.45",
                "outline_style": "dash",
            })
            categories.append(
                QgsRendererCategory(code, symbol, f"{code} ({pct:.1f}%)")
            )

        renderer = QgsCategorizedSymbolRenderer("codigo", categories)
        vector_layer.setRenderer(renderer)

        label_settings = QgsPalLayerSettings()
        label_settings.fieldName = (
            "\"codigo\" || '\n' || format_number(\"peso_pct\", 1) || '%'"
        )
        label_settings.isExpression = True

        text_format = QgsTextFormat()
        text_format.setSize(8.5)
        text_format.setColor(QColor("#0f2942"))

        buffer_settings = QgsTextBufferSettings()
        buffer_settings.setEnabled(True)
        buffer_settings.setSize(0.8)
        buffer_settings.setColor(QColor(255, 255, 255, 210))
        text_format.setBuffer(buffer_settings)
        label_settings.setFormat(text_format)

        vector_layer.setLabeling(QgsVectorLayerSimpleLabeling(label_settings))
        vector_layer.setLabelsEnabled(True)
        vector_layer.triggerRepaint()

        if log_callback:
            log_callback(
                f"Estilo de Polígonos de Thiessen aplicado ({len(categories)} polígonos)."
            )
        return True

    @staticmethod
    def style_isohyets_raster(raster_layer: QgsRasterLayer, log_callback=None) -> bool:
        """
        Rampa continua azul-cian-índigo para superficie interpolada de
        precipitación máxima P24h(Tr) (mm) recortada a la cuenca.
        """
        if not raster_layer or not raster_layer.isValid():
            if log_callback:
                log_callback("Capa ráster de Isoyetas no válida; se omite estilo.")
            return False

        provider = raster_layer.dataProvider()
        stats_band = provider.bandStatistics(1)
        z_min = float(stats_band.minimumValue)
        z_max = float(stats_band.maximumValue)
        if z_max <= z_min:
            z_max = z_min + 1.0

        stops = [0.0, 0.25, 0.50, 0.75, 1.0]
        colors = ["#e0f2fe", "#7dd3fc", "#0284c7", "#1d4ed8", "#1e1b4b"]
        items = [
            QgsColorRampShader.ColorRampItem(
                z_min + frac * (z_max - z_min),
                QColor(col),
                f"{z_min + frac * (z_max - z_min):.1f} mm",
            )
            for frac, col in zip(stops, colors)
        ]

        shader_fcn = QgsColorRampShader()
        shader_fcn.setColorRampType(Qgis.ShaderInterpolationMethod.Linear)
        shader_fcn.setColorRampItemList(items)

        raster_shader = QgsRasterShader()
        raster_shader.setRasterShaderFunction(shader_fcn)

        renderer = QgsSingleBandPseudoColorRenderer(provider, 1, raster_shader)
        renderer.setClassificationMin(z_min)
        renderer.setClassificationMax(z_max)
        renderer.setOpacity(0.72)
        raster_layer.setRenderer(renderer)
        raster_layer.triggerRepaint()

        if log_callback:
            log_callback(f"Estilo continuo aplicado al ráster de Isoyetas ({z_min:.1f}–{z_max:.1f} mm).")
        return True

    @staticmethod
    def style_isohyets_contours(vector_layer: QgsVectorLayer, log_callback=None) -> bool:
        """
        Estilo lineal técnico para curvas de Isoyetas (P_mm) con etiquetas en mm.
        """
        if not vector_layer or not vector_layer.isValid():
            if log_callback:
                log_callback("Capa vectorial de curvas de Isoyetas no válida; se omite estilo.")
            return False

        from qgis.core import (
            QgsLineSymbol,
            QgsPalLayerSettings,
            QgsSingleSymbolRenderer,
            QgsTextBufferSettings,
            QgsTextFormat,
            QgsVectorLayerSimpleLabeling,
        )

        symbol = QgsLineSymbol.createSimple({
            "color": "#0f2942",
            "width": "0.45",
        })
        vector_layer.setRenderer(QgsSingleSymbolRenderer(symbol))

        label_settings = QgsPalLayerSettings()
        label_settings.fieldName = "format_number(\"P_mm\", 0) || ' mm'"
        label_settings.isExpression = True

        text_format = QgsTextFormat()
        text_format.setSize(8.0)
        text_format.setColor(QColor("#0f2942"))

        buffer_settings = QgsTextBufferSettings()
        buffer_settings.setEnabled(True)
        buffer_settings.setSize(0.8)
        buffer_settings.setColor(QColor(255, 255, 255, 220))
        text_format.setBuffer(buffer_settings)
        label_settings.setFormat(text_format)

        vector_layer.setLabeling(QgsVectorLayerSimpleLabeling(label_settings))
        vector_layer.setLabelsEnabled(True)
        vector_layer.triggerRepaint()

        if log_callback:
            log_callback("Estilo vectorial y etiquetas aplicados a curvas de Isoyetas.")
        return True

    @staticmethod
    def style_slope_percent(raster_layer: QgsRasterLayer, log_callback=None) -> bool:
        """
        Aplica simbología discretizada por clases de pendiente IGAC / FAO (%)
        sobre un ráster de pendientes generado con GDAL Slope (AS_PERCENT=True).
        """
        if not raster_layer or not raster_layer.isValid():
            if log_callback:
                log_callback("Capa ráster de pendientes no válida; se omite estilo.")
            return False

        provider = raster_layer.dataProvider()
        # Clasificación geomorfológica estándar IGAC / FAO Colombia (%)
        slope_classes = [
            (3.0, "#2b83ba", "0 – 3% (Plano)"),
            (7.0, "#66c2a5", "3 – 7% (Ligeramente inclinado)"),
            (12.0, "#abdda4", "7 – 12% (Moderadamente inclinado)"),
            (25.0, "#fee08b", "12 – 25% (Fuertemente inclinado)"),
            (50.0, "#fdae61", "25 – 50% (Ligeramente escarpado)"),
            (75.0, "#f46d43", "50 – 75% (Moderadamente escarpado)"),
            (1e9, "#b2182b", "> 75% (Fuertemente escarpado)"),
        ]
        items = [
            QgsColorRampShader.ColorRampItem(upper, QColor(color_hex), label)
            for upper, color_hex, label in slope_classes
        ]

        shader_fcn = QgsColorRampShader()
        shader_fcn.setColorRampType(Qgis.ShaderInterpolationMethod.Discrete)
        shader_fcn.setColorRampItemList(items)

        raster_shader = QgsRasterShader()
        raster_shader.setRasterShaderFunction(shader_fcn)

        renderer = QgsSingleBandPseudoColorRenderer(provider, 1, raster_shader)
        renderer.setClassificationMin(0.0)
        renderer.setClassificationMax(100.0)
        renderer.setOpacity(0.82)
        raster_layer.setRenderer(renderer)
        raster_layer.triggerRepaint()

        if log_callback:
            log_callback("Estilo de pendientes IGAC (%) aplicado al ráster.")
        return True

    @staticmethod
    def style_runoff_coefficient(
        vector_layer: QgsVectorLayer,
        field_name: str = "C_TR10",
        log_callback=None,
    ) -> bool:
        """
        Aplica simbología graduada (5 clases) al mapa espacial de Coeficiente
        de Escorrentía C (Suárez, 2001) y etiqueta con valor C y clase de pendiente.
        """
        if not vector_layer or not vector_layer.isValid():
            if log_callback:
                log_callback("Capa de Coeficiente de Escorrentía C no válida; se omite estilo.")
            return False

        from qgis.core import (
            QgsFillSymbol,
            QgsGraduatedSymbolRenderer,
            QgsPalLayerSettings,
            QgsRendererRange,
            QgsTextBufferSettings,
            QgsTextFormat,
            QgsVectorLayerSimpleLabeling,
        )

        # Paleta secuencial verde -> ámbar -> bermellón (baja a muy alta escorrentía)
        ranges_spec = [
            (0.00, 0.36, "#1b9e77", "0.00 – 0.36 (Baja escorrentía)"),
            (0.36, 0.44, "#66c2a5", "0.36 – 0.44 (Moderada-baja)"),
            (0.44, 0.55, "#fee08b", "0.44 – 0.55 (Moderada)"),
            (0.55, 0.78, "#f46d43", "0.55 – 0.78 (Alta)"),
            (0.78, 1.01, "#b2182b", "0.78 – 1.00 (Impermeable / Muy alta)"),
        ]
        ranges = []
        for lo, hi, col_hex, label in ranges_spec:
            sym = QgsFillSymbol.createSimple({
                "color": col_hex,
                "outline_color": "#475569",
                "outline_width": "0.18",
            })
            sym.setOpacity(0.80)
            ranges.append(QgsRendererRange(lo, hi, sym, label))

        renderer = QgsGraduatedSymbolRenderer(field_name, ranges)
        vector_layer.setRenderer(renderer)

        label_settings = QgsPalLayerSettings()
        label_settings.fieldName = f"'C=' || format_number(\"{field_name}\", 2) || ' (' || \"PEND_CLASE\" || ')'"
        label_settings.isExpression = True

        text_format = QgsTextFormat()
        text_format.setSize(7.5)
        text_format.setColor(QColor("#0f172a"))

        buf = QgsTextBufferSettings()
        buf.setEnabled(True)
        buf.setSize(0.8)
        buf.setColor(QColor(255, 255, 255, 215))
        text_format.setBuffer(buf)
        label_settings.setFormat(text_format)

        vector_layer.setLabeling(QgsVectorLayerSimpleLabeling(label_settings))
        vector_layer.setLabelsEnabled(True)
        vector_layer.triggerRepaint()

        if log_callback:
            log_callback(f"🎨 Simbología graduada de Coeficiente de Escorrentía ({field_name}) aplicada.")
        return True

    @staticmethod
    def style_manning_roughness(
        vector_layer: QgsVectorLayer,
        field_name: str = "MANNING_N",
        log_callback=None,
    ) -> bool:
        """
        Aplica simbología graduada secuencial (5 clases) al shapefile espacial de
        Rugosidad Hidráulica 2D (Manning n) y etiqueta con n y origen.
        """
        if not vector_layer or not vector_layer.isValid():
            if log_callback:
                log_callback("Capa de Rugosidad Hidráulica (Manning n) no válida; se omite estilo.")
            return False

        from qgis.core import (
            QgsFillSymbol,
            QgsGraduatedSymbolRenderer,
            QgsPalLayerSettings,
            QgsRendererRange,
            QgsTextBufferSettings,
            QgsTextFormat,
            QgsVectorLayerSimpleLabeling,
        )

        # Paleta secuencial arena -> verde azulado -> azul pizarra (baja a muy alta fricción)
        ranges_spec = [
            (0.000, 0.025, "#f6e8c3", "0.010 – 0.025 (Muy lisa: vías / agua)"),
            (0.025, 0.045, "#c7eae5", "0.025 – 0.045 (Baja: pastos / cauce)"),
            (0.045, 0.075, "#5ab4ac", "0.045 – 0.075 (Media: cultivos / mosaico)"),
            (0.075, 0.110, "#2166ac", "0.075 – 0.110 (Alta: arbustal / urbano)"),
            (0.110, 0.501, "#08306b", "0.110 – 0.500 (Muy alta: bosque denso / edif.)"),
        ]
        ranges = []
        for lo, hi, col_hex, label in ranges_spec:
            sym = QgsFillSymbol.createSimple({
                "color": col_hex,
                "outline_color": "#475569",
                "outline_width": "0.16",
            })
            sym.setOpacity(0.80)
            ranges.append(QgsRendererRange(lo, hi, sym, label))

        renderer = QgsGraduatedSymbolRenderer(field_name, ranges)
        vector_layer.setRenderer(renderer)

        label_settings = QgsPalLayerSettings()
        label_settings.fieldName = f"'n=' || format_number(\"{field_name}\", 3)"
        label_settings.isExpression = True

        text_format = QgsTextFormat()
        text_format.setSize(7.5)
        text_format.setColor(QColor("#0f172a"))

        buf = QgsTextBufferSettings()
        buf.setEnabled(True)
        buf.setSize(0.8)
        buf.setColor(QColor(255, 255, 255, 220))
        text_format.setBuffer(buf)
        label_settings.setFormat(text_format)

        vector_layer.setLabeling(QgsVectorLayerSimpleLabeling(label_settings))
        vector_layer.setLabelsEnabled(True)
        vector_layer.triggerRepaint()

        if log_callback:
            log_callback(f"🎨 Simbología graduada de Rugosidad Hidráulica ({field_name}) aplicada.")
        return True

    @staticmethod
    def style_subbasins(vector_layer: QgsVectorLayer, log_callback=None) -> bool:
        """Aplica simbología categorizada (paleta pastel daltónica) y etiquetas a subcuencas."""
        if not vector_layer or not vector_layer.isValid():
            return False

        from qgis.core import (
            QgsCategorizedSymbolRenderer,
            QgsFillSymbol,
            QgsPalLayerSettings,
            QgsRendererCategory,
            QgsTextBufferSettings,
            QgsTextFormat,
            QgsVectorLayerSimpleLabeling,
        )

        palette = [
            "#bae6fd", "#bbf7d0", "#fde68a", "#fecdd3", "#ddd6fe",
            "#fed7aa", "#a7f3d0", "#c7d2fe", "#fbcfe8", "#e2e8f0",
        ]
        cats = []
        seen = []
        for feat in vector_layer.getFeatures():
            val = str(feat["SUB_ID"] or "")
            if val and val not in seen:
                seen.append(val)

        for idx, sid in enumerate(seen):
            sym = QgsFillSymbol.createSimple({
                "color": palette[idx % len(palette)],
                "outline_color": "#0e2841",
                "outline_width": "0.55",
            })
            sym.setOpacity(0.55)
            cats.append(QgsRendererCategory(sid, sym, sid))

        if cats:
            vector_layer.setRenderer(QgsCategorizedSymbolRenderer("SUB_ID", cats))

        lbl = QgsPalLayerSettings()
        lbl.fieldName = (
            "\"SUB_ID\" || '\\nA=' || format_number(\"AREA_KM2\", 2) || ' km² · CN=' || format_number(\"CN_AMC2\", 0)"
        )
        lbl.isExpression = True
        tf = QgsTextFormat()
        tf.setSize(8.0)
        tf.setColor(QColor("#0e2841"))
        buf = QgsTextBufferSettings()
        buf.setEnabled(True)
        buf.setSize(0.9)
        buf.setColor(QColor(255, 255, 255, 230))
        tf.setBuffer(buf)
        lbl.setFormat(tf)
        vector_layer.setLabeling(QgsVectorLayerSimpleLabeling(lbl))
        vector_layer.setLabelsEnabled(True)
        vector_layer.triggerRepaint()

        if log_callback:
            log_callback(f"🎨 Simbología de subcuencas semi-distribuidas ({len(cats)} unidades) aplicada.")
        return True

    @staticmethod
    def style_routing_reaches(vector_layer: QgsVectorLayer, log_callback=None) -> bool:
        """Aplica simbología lineal destacada a los tramos de tránsito (Reaches)."""
        if not vector_layer or not vector_layer.isValid():
            return False

        from qgis.core import (
            QgsLineSymbol,
            QgsPalLayerSettings,
            QgsSingleSymbolRenderer,
            QgsTextBufferSettings,
            QgsTextFormat,
            QgsVectorLayerSimpleLabeling,
        )

        sym = QgsLineSymbol.createSimple({
            "color": "#0369a1",
            "width": "1.1",
            "capstyle": "round",
        })
        vector_layer.setRenderer(QgsSingleSymbolRenderer(sym))

        lbl = QgsPalLayerSettings()
        lbl.fieldName = (
            "CASE WHEN \"LONG_M\" >= 1000 "
            "THEN \"TRAMO_ID\" || ' (' || format_number(\"LONG_M\" / 1000.0, 1) || ' km)' "
            "ELSE \"TRAMO_ID\" || ' (' || format_number(\"LONG_M\", 0) || ' m)' END"
        )
        lbl.isExpression = True
        lbl.placement = Qgis.LabelPlacement.Curved
        tf = QgsTextFormat()
        tf.setSize(7.5)
        tf.setColor(QColor("#0369a1"))
        buf = QgsTextBufferSettings()
        buf.setEnabled(True)
        buf.setSize(1.0)
        buf.setColor(QColor(255, 255, 255, 240))
        tf.setBuffer(buf)
        lbl.setFormat(tf)
        vector_layer.setLabeling(QgsVectorLayerSimpleLabeling(lbl))
        vector_layer.setLabelsEnabled(True)
        vector_layer.triggerRepaint()

        if log_callback:
            log_callback("🎨 Simbología de tramos de tránsito (Reaches) aplicada.")
        return True

    @staticmethod
    def style_rational_outlet(vector_layer: QgsVectorLayer, log_callback=None) -> bool:
        """
        Aplica símbolo puntual hidráulico destacado y etiqueta 'Q100 = X.XX m³/s'
        a la capa de salida de Caudal Racional.
        """
        if not vector_layer or not vector_layer.isValid():
            if log_callback:
                log_callback("Capa de Caudal Racional en salida no válida; se omite estilo.")
            return False

        from qgis.core import (
            QgsMarkerSymbol,
            QgsPalLayerSettings,
            QgsSingleSymbolRenderer,
            QgsTextBufferSettings,
            QgsTextFormat,
            QgsVectorLayerSimpleLabeling,
        )

        symbol = QgsMarkerSymbol.createSimple({
            "name": "diamond",
            "color": "#0072b2",
            "outline_color": "#ffffff",
            "outline_width": "0.6",
            "size": "4.6",
        })
        vector_layer.setRenderer(QgsSingleSymbolRenderer(symbol))

        label_settings = QgsPalLayerSettings()
        label_settings.fieldName = (
            "'Q10=' || format_number(\"Q_TR10\", 2) || ' | Q100=' || "
            "format_number(\"Q_TR100\", 2) || ' m³/s'"
        )
        label_settings.isExpression = True
        label_settings.dist = 2.2

        text_format = QgsTextFormat()
        text_format.setSize(8.5)
        text_format.setColor(QColor("#0e2841"))

        buf = QgsTextBufferSettings()
        buf.setEnabled(True)
        buf.setSize(1.0)
        buf.setColor(QColor(255, 255, 255, 235))
        text_format.setBuffer(buf)
        label_settings.setFormat(text_format)

        vector_layer.setLabeling(QgsVectorLayerSimpleLabeling(label_settings))
        vector_layer.setLabelsEnabled(True)
        vector_layer.triggerRepaint()

        if log_callback:
            log_callback("🎨 Estilo y etiqueta de Caudal Racional aplicados en punto de salida.")
        return True