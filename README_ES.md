# HydroTorrens — Complemento Integral de Hidrología de Cuencas y Cartografía para QGIS 4

> **Idioma de la documentación:** **Español** (actual) | [English (Official QGIS Repository README)](README.md)  
> **Manual Interactivo Paso a Paso (ES / EN):** [https://valdocortes1.github.io/hydro_torrens/](https://valdocortes1.github.io/hydro_torrens/) *(también accesible desde el botón **`? Tutorial`** dentro de HydroTorrens)*

**HydroTorrens** es un complemento nativo en **PyQGIS 4 / Qt6** bilingüe (**ES ⇄ EN**) diseñado para automatizar flujos completos de hidrología superficial a partir de Modelos Digitales de Elevación (MDE), integrando geomorfometría cuantitativa, hidráulica de drenaje urbano/mixto, coberturas de la tierra (Híbrido Alta Resolución ESA WorldCover 10 m + OSM por defecto, $CN$ y $C(T_r)$), análisis de frecuencias de precipitación extrema, hidrogramas unitarios sintéticos y cartografía automatizada de alta resolución mediante `QgsPrintLayout`.

---

## Alcance Geográfico y Delimitación del Proyecto

| Módulo / Paso del Flujo | Alcance Geográfico | Delimitación Técnica |
| :--- | :--- | :--- |
| **Paso 1.** Acondicionamiento de MDE y Red Hídrica | **Global** | Aplicable a cualquier MDE en CRS proyectado (`EPSG:9377`, `EPSG:3116`, UTM, etc.) vía SAGA GIS y GDAL. |
| **Paso 2.** Delimitación de Cuenca y Enganche Guiado | **Global** | Delimitación D8 / MFD / D-Infinity con candado anti-confluencia aguas arriba. |
| **Paso 3.** Cobertura de la Tierra, $CN$ y $C(T_r)$ | **Global / Colombia** | Los modos **Híbrido ESA WorldCover 10 m + OSM** y **Capa Propia CLC** funcionan en cualquier región; el servicio **IDEAM WFS (1:100 000)** aplica exclusivamente a Colombia. |
| **Paso 4.** Morfometría, Curva $S$–$A$ y $T_c$ | **Global** | 55 parámetros geomorfométricos, ley de Flint ($S$–$A$) y comparativa multi-ecuación de $T_c$. |
| **Paso 5.** Estaciones IDEAM, QA/QC, Frecuencias e IDF | **Enfocado en Colombia** | Catálogo Nacional de Estaciones IDEAM integrado (`CNE_IDEAM`), ingesta DHIME/API, control estricto IDEAM ($\le 15\,\%$ faltantes) y método regional INVIAS (regiones R1–R4). El ajuste de frecuencias (11 distribuciones, MGBT, Pettitt, L-momentos, Campos/Bell) es estadísticamente general. |
| **Paso 6.** Caudales de Diseño e Hidrogramas Unitarios | **Global / Colombia** | Las formulaciones Racional, Bürkli-Ziegler (SI), Bloques Alternos y los HU SCS, Snyder y Clark (MDE) son físicamente generales; las tablas de escorrentía de Suárez (2001) y los criterios de periodos de retorno siguen la normativa colombiana (**INVIAS 2009 / RAS Res. 0330 de 2017**). |
| **Informes HTML5 y Cartografía `QgsPrintLayout`** | **Global** | Grilla métrica automática en el CRS activo del estudio, 3 estilos seleccionables y exportación opcional a 400 DPI (PNG + PDF). |

---

## Tabla de Contenido

1. [Capítulo 1. Arquitectura de Software y Orden de Procesamiento](#capítulo-1-arquitectura-de-software-y-orden-de-procesamiento)
2. [Capítulo 2. Paso 1 — Acondicionamiento de MDE y Extracción de Red Hídrica](#capítulo-2-paso-1--acondicionamiento-de-mde-y-extracción-de-red-hídrica)
3. [Capítulo 3. Paso 2 — Delimitación de Cuenca y Enganche Guiado al Cauce](#capítulo-3-paso-2--delimitación-de-cuenca-y-enganche-guiado-al-cauce)
4. [Capítulo 4. Paso 3 — Cobertura de la Tierra (CLC), Número de Curva ($CN$) y Coeficiente $C(T_r)$](#capítulo-4-paso-3--cobertura-de-la-tierra-clc-número-de-curva-cn-y-coeficiente-ct_r)
5. [Capítulo 5. Paso 4 — Morfometría Cuantitativa, Área Umbral ($S$–$A$) y Tiempos de Concentración ($T_c$)](#capítulo-5-paso-4--morfometría-cuantitativa-área-umbral-sa-y-tiempos-de-concentración-t_c)
6. [Capítulo 6. Paso 5 — Hidrometeorología IDEAM, QA/QC, Frecuencias e IDF Duales (Colombia)](#capítulo-6-paso-5--hidrometeorología-ideam-qaqc-frecuencias-e-idf-duales-colombia)
7. [Capítulo 7. Paso 6 — Caudales de Diseño e Hidrogramas Unitarios Sintéticos](#capítulo-7-paso-6--caudales-de-diseño-e-hidrogramas-unitarios-sintéticos)
8. [Capítulo 8. Informes Técnicos HTML5 y Motor Cartográfico `QgsPrintLayout`](#capítulo-8-informes-técnicos-html5-y-motor-cartográfico-qgsprintlayout)
9. [Capítulo 9. Instalación, Requisitos, Empaquetado y Referencias Bibliográficas Verificadas](#capítulo-9-instalación-requisitos-empaquetado-y-referencias-bibliográficas-verificadas)

---

## Capítulo 1. Arquitectura de Software y Orden de Procesamiento

El flujo de trabajo de HydroTorrens está organizado en seis etapas secuenciales con persistencia reproducible en disco (`estudio.json` vía `StudyState`):

```text
[1. MDE y Red Hídrica] ──► [2. Delimitación de Cuenca] ──► [3. Cobertura / CN / C(Tr)]
                                     │                              │
                                     ▼                              ▼
                          [4. Morfometría y Tc] ◄────────── (Sincronización CN)
                                     │
                                     ▼
                          [5. Estaciones IDEAM, QA/QC, AFH e IDF Duales]
                                     │
                                     ▼
                          [6. Caudales de Diseño e Hidrogramas Unitarios Q(t)]
                                     │
                                     ▼
               [4 Informes HTML5 Autocontenidos + 8 Láminas QgsPrintLayout]
```

- **100 % PyQGIS 4 / Qt6 nativo:** sin dependencias Qt5 heredadas, con proveedor propio en la Caja de Herramientas de Procesos (`HydroTorrensProvider`).
- **Aislamiento multi-MDE y multi-cuenca:** permite delimitar múltiples cuencas sobre un mismo MDE o trabajar con distintos MDEs en el mismo proyecto QGIS con sincronización automática de grupos, visibilidad, liberación de bloqueos de archivo en Windows y staging ASCII seguro para rutas con tildes en SAGA.

---

## Capítulo 2. Paso 1 — Acondicionamiento de MDE y Extracción de Red Hídrica

1. **Corrección de depresiones (*Fill Sinks*):** aplica el algoritmo de conservación de pendiente mínima de Wang & Liu (2006) (`ta_preprocessor 4`, pendiente mínima por defecto `0.01°`). Permite desactivarlo si el MDE ya está hidro-corregido y calcula la capa diagnóstica `Zonas_Modificadas` ($\Delta Z = Z_{\text{corregido}} - Z_{\text{original}}$).
2. **Pendientes del terreno (%):** cálculo sobre el MDE original con GDAL (`AS_PERCENT=True`) y clasificación geomorfológica estándar **IGAC / FAO** en 7 clases (`0–3%`, `3–7%`, `7–12%`, `12–25%`, `25–50%`, `50–75%`, `> 75%`).
3. **Relieve realista horneado (`ReliefComposer`):** fusiona rampa hipsométrica y *Hillshade* multidireccional en un único GeoTIFF RGBA (`dem_relieve_realista.tif`).
4. **Acumulación de flujo y red de drenaje:** ejecuta SAGA `ta_hydrology 0` (D8 recomendado, MFD, D-Infinity, Rho8) y `ta_channels 5` para obtener dirección D8, orden de Strahler (1957), red vectorial de cauces y cuencas preliminares, sugiriendo automáticamente el umbral inicial de Strahler según el tamaño de píxel del MDE.
5. **Suavizado topológico de cauces:** algoritmo de Chaikin (`channel_graph.py`) con nodos de cabecera y confluencia fijos y desviación lateral acotada ($\le 0.75$ píxeles) para eliminar el zigzag rígido D8 sin abandonar el fondo del valle.

---

## Capítulo 3. Paso 2 — Delimitación de Cuenca y Enganche Guiado al Cauce

1. **Enganche guiado anti-confluencia (`PourPointSnapper`):** identifica el tramo exacto de drenaje bajo el clic del usuario, determina la dirección aguas arriba con el MDE corregido, aplica un desplazamiento de seguridad configurable (`1.5 px` por defecto) para evitar absorber cauces vecinos en confluencias y muestra en tiempo real orden Strahler, cota y área aportante estimada.
2. **Área aportante (*Upslope Area*) y poligonización:** ejecuta SAGA `ta_hydrology 4` (D8 consistente con la red; MFD/D-Infinity con filtro de aporte $\ge 50\,\%$), genera `cuenca_delimitada.shp`, `punto_drenaje.shp` y recorta el ráster de pendientes a la cuenca.

---

## Capítulo 4. Paso 3 — Cobertura de la Tierra (CLC), Número de Curva ($CN$) y Coeficiente $C(T_r)$

Homologa tres fuentes de cobertura bajo la leyenda oficial **CORINE Land Cover Colombia** (IDEAM, 2010):

1. **Híbrido Alta Resolución (`ESA WorldCover 10 m + OpenStreetMap`):** recomendado para microcuencas ($< 10\text{ km}^2$) y de cobertura global. Integra ESA WorldCover 10 m (Zanaga et al., 2022) con suavizado subpíxel, sellado de bordes y huellas de edificaciones y red vial (incluyendo vías rurales `track`) de OSM.
2. **IDEAM WFS (1:100 000):** consulta directa al servicio oficial nacional del IDEAM para cuencas medianas y grandes en Colombia.
3. **Capa vectorial propia / editada (CLC local):** permite recortar una capa digitalizada o fotointerpretada y recalcular áreas, $CN$ y $C(T_r)$.

### Parámetros Hidrológicos Derivados
- **Número de Curva compuesto ($CN$, USDA-NRCS TR-55):** $CN_{\text{AMC-II}}$ ponderado por área para el Grupo Hidrológico de Suelo (HSG A–D), conversión a condiciones seca ($CN_{\text{I}}$) y húmeda ($CN_{\text{III}}$), retención potencial $S = 25400/CN - 254$ (mm) y abstracción inicial $I_a = 0.2\,S$ (mm).
- **Coeficiente de Escorrentía $C(T_r)$ (Suárez, 2001 / Chow et al., 1988):** cruce espacial real entre los polígonos CLC y las clases de pendiente (`0–7%` y `> 7%`), corrigiendo la errata documentada en Bosque `> 7%` para $T_r = 25\text{ años}$ (`0.45` según Chow et al., 1988, Tabla 15.1.1) e interpolando monótonamente en escala semilogarítmica $\ln(T_r)$ para los 10 periodos de retorno (`2` a `500 años`).

---

## Capítulo 5. Paso 4 — Morfometría Cuantitativa, Área Umbral ($S$–$A$) y Tiempos de Concentración ($T_c$)

Calcula **55 parámetros en 7 grupos** (`core/morphometrics.py`):

1. **Geometría básica:** área $A$, perímetro suavizado $P$, longitud axial $L_b$ (Horton, 1932), ancho medio $B = A/L_b$, cotas mínima/media/máxima y orden máximo de Strahler.
2. **Relieve e hipsometría:** relieve $H$, pendiente media (% y °), distribución IGAC, curva e integral hipsométrica $HI$ (Strahler, 1952), número de rugosidad de Melton $R_n$, masividad de Martonne $K_m$ y coeficiente orográfico de Fournier $C_o$.
3. **Forma y asimetría:** compacidad de Gravelius $K_c$, factor de forma $F_f$, circularidad de Miller $R_c$, elongación de Schumm $R_e$, asimetría $A_f$ (Hare & Gardner, 1985) y **Función de Ancho $W(x)$**.
4. **Red hídrica y cauce principal:** longitud total $L_t$, densidad de drenaje $D_d$, frecuencia $F_s$, textura $D_t$ (Smith, 1950), bifurcación $R_b$ (Strahler, 1964), longitud del cauce principal $L_c$, sinuosidad (Schumm, 1963), distancia al centroide $L_{ca}$, **pendiente compensada por Regresión Lineal (RL)** y **pendiente hidráulica equivalente de Taylor y Schwarz (1952)**:
   $$S_{\text{TS}} = \left(\frac{\sum L_i}{\sum L_i / \sqrt{S_i}}\right)^2$$
5. **Curva de Área Umbral ($S$–$A$) y Sensibilidad $D_d(A_u)$:** analiza la relación bi-logarítmica pendiente–área acumulada (Tarboton et al., 1991; Montgomery & Dietrich, 1992) bajo la ley de Flint (1974), $S = k_s\,A^{-\theta}$ ($\theta > 0$ obligatorio). En MDEs finos ($\le 5\text{ m}$) con *knickpoints* o drenaje urbano, filtra picos secundarios y adopta la referencia operativa del codo de $D_d(A_u)$ conservando la rama fluvial completa.
6. **Tiempos de Concentración ($T_c$) e Hidráulica de Drenaje Urbano Opcional (`core/urban_network.py`):** unifica en **minutos** más de 10 ecuaciones empíricas (Kirpich, Giandotti, Témez, California Culverts, Johnstone & Cross, Passini, Ventura, Bransby-Williams, Vélez & Botero, USDA-NRCS Lag con $CN$), excluye formulaciones fuera de su dominio físico para calcular la mediana de consenso y estima la constante preliminar de almacenamiento lineal de Clark ($R$). Para **cuencas urbanas o semiurbanas**, el Paso 4 incluye un selector progresivo en 2 niveles (manteniendo *Natural D8* por defecto):
   - **Nivel 1 (Estimación rápida sin catastro):** calcula $T_c = t_e + L/(60\,V)$ por Manning en sección circular, rectangular/*box-culvert* o trapezoidal a llenado parcial ($y/D$, RAS Art. 141), con pérdidas menores agregadas en pozos (**FHWA HEC-22**, $h_m = K_m V^2/2g$) y longitud/cotas de batea opcionales.
   - **Nivel 2 (Red pluvial ramificada por tramos — Excel `.xlsx` / CSV):** incluye botón para descargar plantilla `.xlsx` oficial, resuelve Manning + HEC-22 tramo a tramo sobre el grafo dirigido, halla automáticamente la **ruta hidráulica crítica** ($\max T_c$, aunque difiera del ramal más largo en metros), emite alertas normativas **RAS Art. 142** y propaga el $T_c$ urbano adoptado al Paso 6.

---

## Capítulo 6. Paso 5 — Hidrometeorología IDEAM, QA/QC, Frecuencias e IDF Duales (Colombia)

> *Módulo enfocado específicamente en el contexto hidrometeorológico y normativo de **Colombia** (**IDEAM** e **INVIAS, 2009**).*

1. **Selección espacial IDEAM, sincronización API CNE y Polígonos de Thiessen:** lee el catálogo comprimido nativo `stations/CNE_IDEAM.csv.gz` (cero dependencia `xlrd`) y permite actualizarlo en vivo con un clic desde **Datos Abiertos Colombia** (`datos.gov.co`, dataset oficial `hp9r-jxuu`, ~9 900 estaciones: IDEAM + redes en convenio/privadas como Cenicafé, CARs, EPM, CVC, EAAB y SIATA) almacenado en caché de perfil de usuario con respaldo offline automático. Por defecto filtra **Solo IDEAM** (compatible directo con DHIME/API) y permite al usuario incluir opcionalmente estaciones de convenios/privadas, calcula pesos de Thiessen recortados a la cuenca y detecta automáticamente el modo de estación única ($N = 1$).
2. **Ingesta DHIME/API, reajuste automático de Thiessen y QA/QC estricto IDEAM:** importa descargas `.csv`/`.xlsx` o series vía API. Si las series cargadas cubren solo un subconjunto de las estaciones detectadas en 5.1 (por ejemplo, si alguna entidad privada o estación no suministró datos), **HydroTorrens recalcula automáticamente los polígonos de Thiessen al 100 %**, actualiza la tabla y el gráfico de 5.1 y reemplaza las capas en QGIS. Luego detecta omisión de días secos (`0 mm`), extrae series de máximos anuales en 24 h (AMS 24 h) y aplica estrictamente el criterio **IDEAM $\le 15\,\%$ de faltantes globales**. Las estaciones rechazadas se excluyen automáticamente recalculando los **Polígonos de Thiessen finales**, la ventana concurrente y reemplazando las capas activas en QGIS (`Estaciones_IDEAM_Final` y `Thiessen_Final`). Incluye prueba múltiple de Grubbs-Beck (**MGBT**, USGS Bulletin 17C), homogeneidad de **Pettitt (1979)** y consistencia regional por **Doble Masa**.
3. **Análisis de Frecuencias (11 distribuciones):** ajusta Gumbel, GEV, Log-Normal 2P/3P, Pearson III, Log-Pearson III (con jacobiano $1/x$ en escala original), Gamma 2P, Weibull 2P, Logística Generalizada, Pareto Generalizada y Exponencial. Selecciona la mejor función ponderando **Anderson-Darling de cola superior ($A_R^2$)** (Sinclair et al., 1990; Laio, 2004), AD global, AIC y KS, con salvaguarda geofísica en series cortas contra techos superiores artificiales ($\xi < -0.15$ o $Q_{500}/Q_{10} < 1.12$) y diagramas de L-momentos ($\tau_3$ vs. $\tau_4$; Hosking, 1990).
4. **Reducción areal e isoyetas:** aplica Factor de Reducción de Área (FRA, OMM-168) cuando $A > 25\text{ km}^2$ e interpola capas ráster y curvas isoyetas (IDW / RBF) para $N \ge 2$.
5. **Curvas IDF Duales:**
   - **Método 1 (AFH + Campos 1978 / Bell 1969):** desagrega $P_{24\text{h}}(T_r)$ mediante Campos (1978) para $60 \le t \le 1440\text{ min}$ ($f(60) = 0.30$) y acopla la razón sub-horaria de Bell (1969) para $5 \le t < 60\text{ min}$ con continuidad exacta en la **línea de transición Bell–Campos (`60 min`)**.
   - **Método 2 (Simplificado Regional INVIAS R1–R4):** evalúa las ecuaciones de Vargas & Díaz-Granados (1998) / INVIAS (2009) por estación y pondera linealmente las intensidades por peso de Thiessen.

---

## Capítulo 7. Paso 6 — Caudales de Diseño e Hidrogramas Unitarios Sintéticos

1. **Métodos directos:** Racional ($Q = C\,i\,A / 3.6$, dominio $A \le 2.5\text{ km}^2$), Bürkli-Ziegler en SI consistente ($Q = 0.002778\,C\,i\,S_{\text{[mm/m]}}^{1/4}\,A_{\text{[ha]}}^{3/4}$) y referencia empírica de orden de magnitud.
2. **Hietograma de diseño y lluvia efectiva:** tormenta centrada de **Bloques Alternos** (regla NRCS de duración $D \ge \max(24\text{ h}, 6\,T_c)$ o duración configurable `3 h`–`48 h`) y pérdidas por **SCS-CN** (AMC-I/II/III).
3. **Hidrogramas Unitarios Sintéticos:** **SCS** (PRF adaptativo `284`, `484`, `550–600`), **Snyder (1938)** ($C_t, C_p$ calibrados por morfología) y **Clark (1945)** (curva tiempo–área extraída directamente del MDE y tránsito en embalse lineal $R$).
4. **Coherencia física y selección multicriterio:** verifica el tiempo de rezago $t_L$ frente a $0.6\,T_c$, descarta métodos directos cuando $A > 2.5\text{ km}^2$, pondera los modelos HU en una matriz de 4 ejes (100 pts) para recomendar un único caudal de diseño por $T_r$ (criterios **INVIAS 2009 / RAS Res. 0330 de 2017**) y exporta hidrogramas `Q(t)` en CSV listos para **HEC-RAS**, **Iber** y **Delft3D**.

---

## Capítulo 8. Informes Técnicos HTML5 y Motor Cartográfico `QgsPrintLayout`

Genera **4 informes HTML5 autocontenidos** con tipografía matemática nativa, gráficos a 300 DPI, visor ampliable (*lightbox*) y **8 láminas cartográficas nativas (`QgsPrintLayout`)** renderizadas en un `QgsProject()` aislado:

- **Morfometría:** Mapa 1A (Relieve, red Strahler y cauce principal) y Mapa 1B (Pendientes IGAC %).
- **Cobertura CLC:** Mapa 2A (Coberturas CLC), Mapa 2B (Número de Curva $CN$ AMC-II) y Mapa 2C (Coeficiente $C(T_r)$ multiperiodo con etiquetas `C2 · C10 · C100` y tabla lateral).
- **Hidrología IDEAM:** Mapa 3A (Red de estaciones IDEAM adaptativa $N=1 / 2 / \ge 3$ con línea de distancia, *inset* automático y estaciones descartadas QC sobre mapa base vectorial **VersaTiles Muted**, con respaldo local sin internet) y Mapa 3B (Isoyetas $P_{24\text{h}}$, $T_r = 100\text{ años}$).
- **Caudales de Diseño:** Mapa 4A (Síntesis ejecutiva de cuenca, cauce principal y caudales adoptados $Q_{10}$, $Q_{50}$, $Q_{100}$).
- **3 estilos seleccionables con vista previa visual en Qt6:** *Consultoría Moderna*, *Académico Q1 (UNAL · AGU)* y *Normativo Colombiano (IGAC / ANLA)*, con salida portátil en HTML (280–300 DPI) + exportación opcional de láminas sueltas a **400 DPI (PNG + PDF vectorial)** en `mapas/`.

---

## Capítulo 9. Instalación, Requisitos, Empaquetado y Referencias Bibliográficas Verificadas

### Requisitos
- **QGIS 4.0+** (Qt6, Python 3.12+) y **SAGA GIS (`saga_cmd`)** para los Pasos 1–2.
- Librerías científicas estándar incluidas en QGIS / OSGeo4W: `numpy`, `scipy`, `pandas`, `matplotlib`, `osgeo` (GDAL/OGR). **No requiere `xlrd`.**

### Referencias Bibliográficas Verificadas
Las 38 referencias científicas y normativas que sustentan cada algoritmo y ecuación (Bell 1969, Bürkli-Ziegler 1880, Campos 1978, Chow et al. 1988, Clark 1945, England et al. / USGS Bulletin 17C 2019, Flint 1974, Giandotti 1934, Hare & Gardner 1985, Horton 1932/1945, Hosking 1990, Hosking & Wallis 1997, IDEAM 2010, INVIAS 2009, Kirpich 1940, Laio 2004, Martins & Stedinger 2000, Melton 1957, MVCT Res. 0330/2017 RAS, Montgomery & Dietrich 1988/1992, Papalexiou & Koutsoyiannis 2013, Pettitt 1979, Schumm 1956/1963, Sinclair et al. 1990, Smith 1950, Snyder 1938, Strahler 1952/1957/1964, Suárez 2001, Tarboton et al. 1991, Taylor & Schwarz 1952, Témez 1978, USACE HEC-HMS 2000, USDA-NRCS TR-55/NEH-630, Vargas & Díaz-Granados 1998, Vélez & Botero 2011, Wang & Liu 2006, OMM-168 2008 y Zanaga et al. 2022) se encuentran listadas con citación completa en [README.md](README.md#verified-scientific-references).

---

## Autoría y Licencia

- **Autor:** Ing. Edison Osvaldo Olaya Cortés (*Ingeniero Químico · Esp. Ingeniería Hidráulica y Ambiental · Maestría en Ingeniería de Recursos Hidráulicos, Universidad Nacional de Colombia — Sede Manizales*)
- **Contacto:** edison.olaya.ing@gmail.com
- **Licencia:** GNU General Public License v2.0 o posterior ([LICENSE](LICENSE))
