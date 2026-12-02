# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Colores y Nombres Oficiales CORINE Land Cover - Colombia: HydroTorrens
 Archivo: core/clc_colors.py

 Tabla de colores oficiales (RGB/HEX) de la simbología CORINE Land Cover
 adaptada para Colombia (IDEAM), por código jerárquico (Nivel 1 a Nivel 6),
 y tabla de nombres por código de Nivel 3.

 Fuentes:
 - Colores (Nivel 1-6): Franco, R. "CLC Colores RGB" --
   rodolfofrancoweb.com/p-remota/corine-land-cover/clc-colores-rgb/
 - Nombres + colores (Nivel 3): renderer oficial ArcGIS del servicio de
   IDEAM -- visualizador.ideam.gov.co/gisserver/rest/services/
   Estado_Cobertura_Tierra/FeatureServer/10 (campo 'nivel_3', valores
   'UniqueValueInfos' del drawingInfo.renderer). Los colores de ambas
   fuentes coinciden exactamente donde se solapan (verificado).

 IMPORTANTE: el WFS de IDEAM entrega los campos 'Codigo_y_nombre_nivel_N'
 como el código NUMÉRICO SIN PUNTOS y SIN NOMBRE (ej. '311'), a pesar de
 lo que sugiere el nombre del campo -- confirmado contra un caso real
 (nivel_3='311' <-> Codigo_cobertura=31111, que decodifica a
 '3.1.1.1.1', y la propia definición del renderer donde ID=311,
 Label='3.1.1. Bosque denso'). Por eso normalize_clc_code() inserta los
 puntos antes de cualquier búsqueda.
-------------------------------------------------------------------------------
"""

CLC_COLOMBIA_COLORS = {
    # 1. TERRITORIOS ARTIFICIALIZADOS
    "1.1": "#CC0000", "1.1.1": "#CC0000", "1.1.2": "#F80000",
    "1.2": "#CC4D2A", "1.2.1": "#CC4D2A", "1.2.1.1": "#CC4D2A", "1.2.1.2": "#D45430",
    "1.2.2": "#D96545", "1.2.2.1": "#D96545", "1.2.2.2": "#DC7256",
    "1.2.3": "#E1846B", "1.2.3.1": "#E1846B", "1.2.3.2": "#E4927C",
    "1.2.4": "#E79C87", "1.2.4.1": "#E79C87", "1.2.4.2": "#EAA694",
    "1.2.5": "#EEB9AA",
    "1.3": "#A600CC", "1.3.1": "#A600CC",
    "1.3.1.1": "#A600CC", "1.3.1.2": "#AE00CC", "1.3.1.3": "#B600CC",
    "1.3.1.4": "#BE00CC", "1.3.1.5": "#C600CC", "1.3.1.6": "#CE00CC",
    "1.3.2": "#D317FF", "1.3.2.1": "#D317FF", "1.3.2.2": "#DB17FF",
    "1.3.2.3": "#E317FF", "1.3.2.4": "#EB17FF",
    "1.4": "#FF8080", "1.4.1": "#FF8080",
    "1.4.1.1": "#FF8080", "1.4.1.2": "#FF7676", "1.4.1.3": "#FF6C6C",
    "1.4.1.4": "#FF6262", "1.4.1.5": "#FF5858", "1.4.1.6": "#FF4E4E",
    "1.4.2": "#FFAFAF", "1.4.2.1": "#FFAFAF", "1.4.2.2": "#FFBDBD", "1.4.2.3": "#FFC8C8",

    # 2. TERRITORIOS AGRÍCOLAS
    "2.1": "#FFFFA6", "2.1.1": "#FFFFA6",
    "2.1.2": "#EEE800", "2.1.2.1": "#EEE800", "2.1.2.2": "#EBE605",
    "2.1.2.3": "#E7E40A", "2.1.2.4": "#E5E50F", "2.1.2.5": "#E0E014",
    "2.1.3": "#FFFF5F", "2.1.3.1": "#FFFF5F", "2.1.3.2": "#FFFF44",
    "2.1.3.3": "#FFFF00", "2.1.3.4": "#FAFA00", "2.1.3.5": "#F5F500",
    "2.1.4": "#E1D200", "2.1.4.1": "#E1D200", "2.1.4.2": "#D7C800", "2.1.4.3": "#CDBE00",
    "2.1.5": "#D2CD00", "2.1.5.1": "#D2CD00", "2.1.5.2": "#C8CD00",
    "2.2": "#F2CCA6", "2.2.1": "#F2CCA6",
    "2.2.1.1": "#F2CCA6", "2.2.1.2": "#EFC69E", "2.2.1.3": "#ECC096",
    "2.2.1.4": "#E8BA8E", "2.2.1.5": "#EABC8A", "2.2.1.6": "#E0AE7E",
    "2.2.2": "#F2A64D", "2.2.2.1": "#F2A64D", "2.2.2.2": "#EEA043",
    "2.2.2.3": "#EA9A39", "2.2.2.4": "#E6942F", "2.2.2.5": "#E28E25",
    "2.2.3": "#E6A600", "2.2.3.1": "#E6A600", "2.2.3.2": "#DEA400",
    "2.2.3.3": "#D7A200", "2.2.3.4": "#D0A000",
    "2.2.4": "#CC900A", "2.2.4.1": "#CC900A", "2.2.4.2": "#BE870A",
    "2.2.5": "#824A12",
    "2.3": "#CCFFCC", "2.3.1": "#CCFFCC", "2.3.2": "#9EFF9E", "2.3.3": "#9EFFC8",
    "2.4": "#FFE6A6", "2.4.1": "#FFE6A6", "2.4.2": "#FFD875",
    "2.4.3": "#FFC941", "2.4.4": "#FEB500", "2.4.5": "#FFB03C",

    # 3. BOSQUES Y ÁREAS SEMINATURALES
    "3.1": "#478F00", "3.1.1": "#478F00",
    "3.1.1.1": "#478F00", "3.1.1.1.1": "#478F00", "3.1.1.1.2": "#4A9200",
    "3.1.1.1.2.1": "#4A9200", "3.1.1.1.2.2": "#4B9600", "3.1.1.1.2.3": "#4B9A00",
    "3.1.1.2": "#4C9D00", "3.1.1.2.1": "#4C9D00", "3.1.1.2.2": "#51A200",
    "3.1.2": "#55AB00",
    "3.1.2.1": "#55AB00", "3.1.2.1.1": "#55AB00", "3.1.2.1.2": "#58B000",
    "3.1.2.2": "#5BB600", "3.1.2.2.1": "#5BB600", "3.1.2.2.2": "#5EBC00",
    "3.1.3": "#61C200", "3.1.3.1": "#61C200", "3.1.3.2": "#61CB00",
    "3.1.4": "#70E000",
    "3.1.5": "#80FF00", "3.1.5.1": "#80FF00", "3.1.5.2": "#94FF00",
    "3.2": "#CCF24E", "3.2.1": "#CCF24E",
    "3.2.1.1": "#CCF24E", "3.2.1.1.1": "#CCF24E",
    "3.2.1.1.1.1": "#CCF24E", "3.2.1.1.1.2": "#CDF451", "3.2.1.1.1.3": "#CEF654",
    "3.2.1.1.2": "#CFF957",
    "3.2.1.1.2.1": "#CFF957", "3.2.1.1.2.2": "#D0F95A",
    "3.2.1.1.2.3": "#D1FA5D", "3.2.1.1.2.4": "#D2FB60",
    "3.2.1.2": "#D3FD63", "3.2.1.2.1": "#D3FD63", "3.2.1.2.2": "#D4FF66",
    "3.2.2": "#ACDB0F", "3.2.2.1": "#ACDB0F",
    "3.2.2.2": "#ACE20F", "3.2.2.2.1": "#ACE20F", "3.2.2.2.2": "#ACE80F",
    "3.2.3": "#96BF0D", "3.2.3.1": "#96BF0D", "3.2.3.2": "#96C90D",
    "3.3": "#C2C2C2", "3.3.1": "#C2C2C2",
    "3.3.1.1": "#C2C2C2", "3.3.1.2": "#B9BDB9", "3.3.1.3": "#B4BEB4",
    "3.3.2": "#B3B3B3", "3.3.3": "#9E9E9E", "3.3.4": "#898989",
    "3.3.5": "#6565B4", "3.3.5.1": "#6565B4", "3.3.5.2": "#6565A0",

    # 4. ÁREAS HÚMEDAS
    "4.1": "#A6A6FF", "4.1.1": "#A6A6FF", "4.1.2": "#4D91FF", "4.1.3": "#5050FF",
    "4.2": "#CCCCFF", "4.2.1": "#CCCCFF", "4.2.2": "#B7B7FF", "4.2.3": "#A6A6E6",

    # 5. SUPERFICIES DE AGUA
    "5.1": "#0000F8", "5.1.1": "#0000F8", "5.1.2": "#0080FF", "5.1.3": "#00B2FF",
    "5.1.4": "#00CEF2", "5.1.4.1": "#00CEF2", "5.1.4.2": "#00C9ED", "5.1.4.3": "#00C0E8",
    "5.2": "#45E0F5", "5.2.1": "#45E0F5",
    "5.2.2": "#A9F1FF", "5.2.2.1": "#A9F1FF", "5.2.2.2": "#A0EEFF",
    "5.2.2.3": "#92EBFF", "5.2.2.4": "#92E4FF", "5.2.3": "#CCF6FF",
}

# Nombres oficiales de Nivel 3, extraídos directamente del renderer del
# servicio de IDEAM (drawingInfo.renderer, campo 'nivel_3'). Los colores
# de esta misma fuente coinciden exactamente con CLC_COLOMBIA_COLORS
# donde se solapan -- se confirmó cruzando varios valores.
CLC_NAMES_NIVEL3 = {
    "1.1.1": "Tejido urbano continuo",
    "1.1.2": "Tejido urbano discontinuo",
    "1.2.1": "Zonas industriales o comerciales",
    "1.2.2": "Red vial, ferroviaria y terrenos asociados",
    "1.2.3": "Zonas portuarias",
    "1.2.4": "Aeropuertos",
    "1.2.5": "Obras hidráulicas",
    "1.3.1": "Zonas de extracción minera",
    "1.3.2": "Zona de disposición de residuos",
    "1.4.1": "Zonas verdes urbanas",
    "1.4.2": "Instalaciones recreativas",
    "2.1.1": "Otros cultivos transitorios",
    "2.1.2": "Cereales",
    "2.1.3": "Oleaginosas y leguminosas",
    "2.1.4": "Hortalizas",
    "2.1.5": "Tubérculos",
    "2.2.1": "Cultivos permanentes herbáceos",
    "2.2.2": "Cultivos permanentes arbustivos",
    "2.2.3": "Cultivos permanentes arbóreos",
    "2.2.4": "Cultivos agroforestales",
    "2.2.5": "Cultivos confinados",
    "2.3.1": "Pastos limpios",
    "2.3.2": "Pastos arbolados",
    "2.3.3": "Pastos enmalezados",
    "2.4.1": "Mosaico de cultivos",
    "2.4.2": "Mosaico de pastos y cultivos",
    "2.4.3": "Mosaico de cultivos, pastos y espacios naturales",
    "2.4.4": "Mosaico de pastos con espacios naturales",
    "2.4.5": "Mosaico de cultivos con espacios naturales",
    "3.1.1": "Bosque denso",
    "3.1.2": "Bosque abierto",
    "3.1.3": "Bosque fragmentado",
    "3.1.4": "Bosque de galería y ripario",
    "3.1.5": "Plantación forestal",
    "3.2.1": "Herbazal",
    "3.2.2": "Arbustal",
    "3.2.3": "Vegetación secundaria o en transición",
    "3.3.1": "Zonas arenosas naturales",
    "3.3.2": "Afloramientos rocosos",
    "3.3.3": "Tierras desnudas y degradadas",
    "3.3.4": "Zonas quemadas",
    "3.3.5": "Zonas glaciares y nivales",
    "4.1.1": "Zonas pantanosas",
    "4.1.2": "Turberas",
    "4.1.3": "Vegetación acuática sobre cuerpos de agua",
    "4.2.1": "Pantanos costeros",
    "4.2.2": "Salitral",
    "4.2.3": "Sedimentos expuestos en bajamar",
    "5.1.1": "Ríos",
    "5.1.2": "Lagunas, lagos y ciénagas naturales",
    "5.1.3": "Canales",
    "5.1.4": "Cuerpos de agua artificiales",
    "5.2.1": "Lagunas costeras",
    "5.2.3": "Estanques para acuicultura marina",
}

# Nombres de Nivel 1 y Nivel 2 (nomenclatura CORINE-Colombia estándar;
# consistentes con los grupos que forman los nombres de Nivel 3 de
# arriba). No vienen de un listado tan verificable como el de Nivel 3,
# pero son la nomenclatura ampliamente usada y estable en toda la
# documentación de IDEAM/IGAC.
CLC_NAMES_NIVEL1 = {
    "1": "Territorios artificializados",
    "2": "Territorios agrícolas",
    "3": "Bosques y áreas seminaturales",
    "4": "Áreas húmedas",
    "5": "Superficies de agua",
}

CLC_NAMES_NIVEL2 = {
    "1.1": "Zonas urbanizadas",
    "1.2": "Zonas industriales o comerciales y redes de comunicación",
    "1.3": "Zonas de extracción minera y escombreras",
    "1.4": "Zonas verdes artificializadas, no agrícolas",
    "2.1": "Cultivos transitorios",
    "2.2": "Cultivos permanentes",
    "2.3": "Pastos",
    "2.4": "Áreas agrícolas heterogéneas",
    "3.1": "Bosques",
    "3.2": "Áreas con vegetación herbácea y/o arbustiva",
    "3.3": "Áreas abiertas, sin o con poca vegetación",
    "4.1": "Áreas húmedas continentales",
    "4.2": "Áreas húmedas costeras",
    "5.1": "Aguas continentales",
    "5.2": "Aguas marítimas",
}

# Colores de respaldo para el nivel 1, por si un código no calza ni
# siquiera truncándolo (no debería ocurrir con datos IDEAM válidos).
CLC_LEVEL1_FALLBACK = {
    "1": "#CC0000",  # Territorios artificializados
    "2": "#FFFFA6",  # Territorios agrícolas
    "3": "#478F00",  # Bosques y áreas seminaturales
    "4": "#A6A6FF",  # Áreas húmedas
    "5": "#0000F8",  # Superficies de agua
}

_DEFAULT_COLOR = "#CCCCCC"


def normalize_clc_code(code) -> str:
    """
    Normaliza un código CLC-Colombia al formato con puntos (ej. '311'
    -> '3.1.1'). El WFS de IDEAM entrega los campos
    'Codigo_y_nombre_nivel_N' como el código sin puntos y sin nombre
    (confirmado contra el renderer oficial del servicio). Si el código
    ya viene con puntos, se deja igual; si no es numérico, se deja igual.
    """
    code = str(code).strip() if code is not None else ""
    if not code:
        return code
    if "." in code:
        return code
    if code.isdigit():
        return ".".join(list(code))
    return code


def get_clc_color(code) -> str:
    """
    Busca el color oficial CLC-Colombia para un código jerárquico,
    aceptando tanto el formato con puntos ('3.1.1') como el formato
    crudo del WFS de IDEAM sin puntos ('311'). Si el código exacto no
    está en la tabla, sube de nivel (quita el último segmento) hasta
    encontrar una coincidencia; si ni el nivel 1 calza, devuelve un
    gris neutro.
    """
    code = normalize_clc_code(code)
    current = code
    while current:
        if current in CLC_COLOMBIA_COLORS:
            return CLC_COLOMBIA_COLORS[current]
        parts = current.split(".")
        if len(parts) <= 1:
            break
        current = ".".join(parts[:-1])

    level1 = code.split(".")[0] if code else ""
    return CLC_LEVEL1_FALLBACK.get(level1, _DEFAULT_COLOR)


def get_clc_name(code) -> str:
    """
    Busca el nombre oficial CLC-Colombia para un código jerárquico,
    aceptando tanto el formato con puntos como el formato crudo del WFS
    ('311'). Prueba Nivel 3, luego Nivel 2, luego Nivel 1 (subiendo de
    nivel si el código exacto no está en la tabla correspondiente). Si
    no encuentra nada, devuelve 'Cobertura {código}' en vez de inventar
    un nombre.
    """
    code = normalize_clc_code(code)
    if not code:
        return "Sin clasificar"

    parts = code.split(".")

    if len(parts) >= 3:
        code3 = ".".join(parts[:3])
        if code3 in CLC_NAMES_NIVEL3:
            return f"{code3}. {CLC_NAMES_NIVEL3[code3]}"

    if len(parts) >= 2:
        code2 = ".".join(parts[:2])
        if code2 in CLC_NAMES_NIVEL2:
            return f"{code2}. {CLC_NAMES_NIVEL2[code2]}"

    code1 = parts[0]
    if code1 in CLC_NAMES_NIVEL1:
        return f"{code1}. {CLC_NAMES_NIVEL1[code1]}"

    return f"Cobertura {code}"


def extract_clc_code(text) -> str:
    """
    Extrae el código numérico inicial de un valor de texto que pueda
    traer código y nombre juntos (ej. '3.1.1. Bosque denso' -> '3.1.1').
    Tolera varios separadores ('. ', ' - ', ': ', o solo un espacio), y
    también el caso en que el valor sea directamente el código (con o
    sin puntos) sin nombre pegado -- que es lo que realmente entrega el
    WFS de IDEAM. Devuelve cadena vacía si no encuentra nada reconocible.
    """
    import re
    if not text:
        return ""
    text = str(text).strip()

    match = re.match(r'^(\d+(?:\.\d+)*)\s*[.\-:]?\s+\S', text)
    if match:
        return match.group(1)

    if re.match(r'^\d+(?:\.\d+)*$', text):
        return text

    return ""


def extract_clc_name(text) -> str:
    """
    Extrae solo el nombre (sin el código) de un valor tipo
    'código. nombre' (ej. '3.1.1. Bosque denso' -> 'Bosque denso').
    Si el texto es solo un código (como entrega el WFS de IDEAM en los
    campos 'Codigo_y_nombre_nivel_N'), no hay nombre que extraer y se
    devuelve cadena vacía -- usar get_clc_name(código) en ese caso.
    """
    import re
    if not text:
        return ""
    text = str(text).strip()
    match = re.match(r'^\d+(?:\.\d+)*\s*[.\-:]?\s+(\S.*)$', text)
    if match:
        return match.group(1).strip()
    if re.match(r'^\d+(?:\.\d+)*$', text):
        return ""  # es solo un código, no hay nombre que extraer
    return text