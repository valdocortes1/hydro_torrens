# HydroTorrens — Integrated Watershed Hydrology & Cartography Plugin for QGIS 4

> **Documentation language:** **English** (current) | [Español (Manual Técnico Completo)](README_ES.md)  
> **Interactive Step-by-Step Manual (ES / EN):** [https://valdocortes1.github.io/hydro_torrens/](https://valdocortes1.github.io/hydro_torrens/) *(also accessible directly via the **`? Tutorial`** button inside HydroTorrens)*

**HydroTorrens** is a native **PyQGIS 4 / Qt6** bilingual (**ES ⇄ EN**) plugin designed to automate end-to-end surface water hydrology workflows from Digital Elevation Models (DEM), integrating hydro-geomorphometry, urban/mixed stormwater hydraulics, land cover classification (High-Res Hybrid ESA WorldCover 10 m + OSM default), runoff parameter estimation ($CN$ and $C(T_r)$), extreme rainfall frequency analysis, synthetic unit hydrographs, and publication-grade `QgsPrintLayout` cartography.

---

## Geographic Scope & Applicability

| Module / Workflow Step | Geographic Scope | Notes |
| :--- | :--- | :--- |
| **Step 1.** DEM Conditioning & Drainage Network | **Global** | Works on any projected DEM (`EPSG:9377`, `EPSG:3116`, UTM, etc.) via SAGA GIS & GDAL. |
| **Step 2.** Watershed Delineation & Guided Snapping | **Global** | Supports D8, MFD, and D-Infinity upslope area with anti-confluence guard. |
| **Step 3.** Land Cover, $CN$ & $C(T_r)$ | **Global / Colombia** | Hybrid **ESA WorldCover 10 m + OpenStreetMap** and **Custom Vector CLC** work globally; **IDEAM WFS (1:100,000)** is specific to Colombia. |
| **Step 4.** Morphometry, $S$–$A$ Curve & $T_c$ | **Global** | 55 geomorphometric parameters, Flint's Law $S$–$A$, and multi-equation $T_c$ comparison. |
| **Step 5.** Hydrometeorology, QA/QC, Frequency & IDF | **Colombia-focused** | Built-in IDEAM station catalog (`CNE_IDEAM`), DHIME CSV/API ingestion, strict IDEAM $\le 15\%$ missing-data QC, and INVIAS R1–R4 regional IDF. Extreme frequency fitting (11 distributions, MGBT, Pettitt, L-moments, Campos/Bell IDF) is statistically general. |
| **Step 6.** Design Floods & Unit Hydrographs | **Global / Colombia** | Rational, Bürkli-Ziegler (SI), Alternating Blocks, SCS, Snyder, and DEM-derived Clark IUH are physically general; design return-period guidance and Suárez (2001) tables follow Colombian engineering practice (**INVIAS 2009 / RAS Res. 0330 of 2017**). |
| **Cartography & HTML Reports** | **Global** | Native `QgsPrintLayout` engine with automatic active-CRS metric grid, 3 visual styles, and optional 400 DPI PNG/PDF plates. |

---

## Table of Contents

1. [Chapter 1. Software Architecture & Workflow Order](#chapter-1-software-architecture--workflow-order)
2. [Chapter 2. Step 1 — DEM Conditioning & Drainage Network Extraction](#chapter-2-step-1--dem-conditioning--drainage-network-extraction)
3. [Chapter 3. Step 2 — Watershed Delineation & Guided Pour-Point Snapping](#chapter-3-step-2--watershed-delineation--guided-pour-point-snapping)
4. [Chapter 4. Step 3 — Land Cover (CLC), Curve Number ($CN$) & Runoff Coefficient $C(T_r)$](#chapter-4-step-3--land-cover-clc-curve-number-cn--runoff-coefficient-ct_r)
5. [Chapter 5. Step 4 — Quantitative Geomorphometry, $S$–$A$ Threshold Area & Concentration Time ($T_c$)](#chapter-5-step-4--quantitative-geomorphometry-sa-threshold-area--concentration-time-t_c)
6. [Chapter 6. Step 5 — Hydrometeorology, QA/QC, Extreme Frequency Analysis & Dual IDF Curves (Colombia)](#chapter-6-step-5--hydrometeorology-qaqc-extreme-frequency-analysis--dual-idf-curves-colombia)
7. [Chapter 7. Step 6 — Design Flood Discharges & Synthetic Unit Hydrographs](#chapter-7-step-6--design-flood-discharges--synthetic-unit-hydrographs)
8. [Chapter 8. Automated HTML5 Reports & High-DPI Cartographic Layouts (`QgsPrintLayout`)](#chapter-8-automated-html5-reports--high-dpi-cartographic-layouts-qgsprintlayout)
9. [Chapter 9. Installation, Requirements, Packaging & Verified References](#chapter-9-installation-requirements-packaging--verified-references)

---

## Chapter 1. Software Architecture & Workflow Order

HydroTorrens follows a strictly sequential, reproducible study architecture persisted on disk via `estudio.json` (`StudyState`):

```text
[1. DEM & Drainage Network] ──► [2. Watershed Delineation] ──► [3. Land Cover / CN / C(Tr)]
                                         │                              │
                                         ▼                              ▼
                              [4. Morphometry & Tc] ◄────────── (Auto-sync CN)
                                         │
                                         ▼
                              [5. IDEAM Stations, QA/QC, AFH & Dual IDF]
                                         │
                                         ▼
                              [6. Design Discharges & Unit Hydrographs (Q(t))]
                                         │
                                         ▼
                    [4 Self-Contained HTML5 Reports + 8 QgsPrintLayout Maps]
```

- **Native PyQGIS 4 / Qt6:** Zero Qt5 compatibility shims, scoped Qt6/QGIS 4 enums, and an integrated `HydroTorrensProvider` registered in the QGIS Processing Toolbox.
- **Multi-DEM & Multi-Basin Isolation:** Multiple watersheds can be delineated and compared under the same DEM study, and multiple DEM studies coexist cleanly in one QGIS project with automatic layer-tree synchronization, lock-safe file replacement, and ASCII staging for SAGA on non-ASCII paths.

---

## Chapter 2. Step 1 — DEM Conditioning & Drainage Network Extraction

1. **Depression Filling (Fill Sinks):** Implements Wang & Liu (2006) (`ta_preprocessor 4`) with configurable minimum slope gradient (default `0.01°`) to enforce continuous downslope drainage while preserving flat-area routing. Optionally skipped when using a pre-conditioned DEM. Generates `Zonas_Modificadas` ($\Delta Z = Z_{\text{filled}} - Z_{\text{orig}}$).
2. **Slope Computation (%):** Computes terrain slope in percent directly on the original DEM using GDAL (`AS_PERCENT=True`) and applies the 7-class IGAC / FAO geomorphological classification (`0–3%`, `3–7%`, `7–12%`, `12–25%`, `25–50%`, `50–75%`, `> 75%`).
3. **Baked Realistic Shaded Relief (`ReliefComposer`):** Combines hypsometric elevation coloring and multi-directional hillshade into a single RGBA GeoTIFF (`dem_relieve_realista.tif`) for fast canvas rendering and print layouts.
4. **Flow Accumulation & Channel Network:** Executes SAGA `ta_hydrology 0` (D8 recommended, MFD, D-Infinity, Rho8) and `ta_channels 5` to produce D8 flow direction, Strahler (1957) stream order raster, vector drainage network, and preliminary sub-basins. Automatically recommends an initial Strahler order threshold based on DEM pixel resolution.
5. **Topology-Preserving Channel Smoothing:** Optional Chaikin corner-cutting algorithm (`channel_graph.py`) that fixes all headwater and confluence nodes while bounding lateral deviation to $\le 0.75$ pixels to remove D8 stair-stepping without leaving the valley floor.

---

## Chapter 3. Step 2 — Watershed Delineation & Guided Pour-Point Snapping

1. **Guided Anti-Confluence Pour-Point Snapping (`PourPointSnapper`):** When clicking on the map canvas (or entering coordinates manually), HydroTorrens snaps the pour point to the exact D8 stream segment beneath the cursor, determines the upstream direction from the conditioned DEM, enforces a configurable upstream safety offset (default `1.5 px`) to avoid accidentally absorbing adjacent higher-order tributaries at confluences, and previews the estimated contributing area and elevation before execution.
2. **Upslope Area & Polygonization:** Executes SAGA `ta_hydrology 4` (D8 default for exact consistency with the drainage network; MFD/D-Infinity with $\ge 50\%$ contribution filter), polygonizes and dissolves the basin mask (`cuenca_delimitada.shp`), writes `punto_drenaje.shp`, and clips the slope raster to the basin boundary.

---

## Chapter 4. Step 3 — Land Cover (CLC), Curve Number ($CN$) & Runoff Coefficient $C(T_r)$

HydroTorrens supports three interchangeable land-cover workflows standardized to the **CORINE Land Cover (CLC)** hierarchy (IDEAM, 2010):

1. **Hybrid High-Resolution (`ESA WorldCover 10 m + OpenStreetMap`):** Recommended for microbasins ($< 10\text{ km}^2$) and globally available. Combines ESA WorldCover 10 m (Zanaga et al., 2022) with sub-pixel smoothing, exact boundary sealing, and OSM building footprints and road networks (including rural tracks), homologous to CLC Level 2/3.
2. **IDEAM WFS (1:100,000):** Direct query to Colombia's official national CORINE Land Cover WFS service (recommended for medium and large basins $> 10\text{ km}^2$).
3. **Custom / User-Edited Vector CLC:** Clips any user-digitized or photo-interpreted polygon shapefile/GeoPackage and recomputes area statistics, $CN$, and $C(T_r)$.

### Hydrological Parameters Derived
- **Composite Curve Number ($CN$, USDA-NRCS TR-55):** Area-weighted $CN_{\text{AMC-II}}$ for the selected Hydrologic Soil Group (HSG A–D), automatically converted to dry ($CN_{\text{I}}$) and wet ($CN_{\text{III}}$) antecedent moisture conditions, maximum potential retention $S = 25400/CN - 254$ (mm), and initial abstraction $I_a = 0.2\,S$ (mm). Synchronizes automatically with Steps 4 and 6.
- **Return-Period Runoff Coefficient $C(T_r)$ (Suárez, 2001 / Chow et al., 1988):** Performs a real spatial intersection between CLC polygons and terrain slope classes (`0–7%` and `> 7%`), correcting the documented typographic erratum for Forest `> 7%` at $T_r = 25\text{ yr}$ (`0.45` per Chow et al., 1988, Table 15.1.1) and applying monotone semi-logarithmic interpolation in $\ln(T_r)$ across all 10 standard return periods (`2, 5, 10, 15, 20, 25, 50, 100, 200, 500 yr`).

---

## Chapter 5. Step 4 — Quantitative Geomorphometry, $S$–$A$ Threshold Area & Concentration Time ($T_c$)

Computes **55 basin parameters across 7 thematic groups** (`core/morphometrics.py`):

1. **Basic Geometry:** Area $A$, topologically smoothed perimeter $P$, axial basin length $L_b$ (Horton, 1932), mean width $B = A/L_b$, min/mean/max elevations, and maximum Strahler order.
2. **Relief & Hypsometry:** Total relief $H$, mean slope (% and °), IGAC slope distribution, Hypsometric Curve and Hypsometric Integral $HI$ (Strahler, 1952), Melton ruggedness number $R_n$, Martonne massivity coefficient $K_m$, and Fournier orographic coefficient $C_o$.
3. **Basin Shape & Asymmetry:** Gravelius compactness coefficient $K_c$, Horton form factor $F_f = A/L_b^2$, Miller circularity ratio $R_c$, Schumm elongation ratio $R_e$, asymmetry factor $A_f$ (Hare & Gardner, 1985), and **Width Function $W(x)$** (area distribution vs. flow distance to outlet).
4. **Drainage Network & Main Channel:** Total channel length $L_t$, drainage density $D_d$, stream frequency $F_s$, drainage texture $D_t$ (Smith, 1950), bifurcation ratio $R_b$ (Strahler, 1964), main channel length $L_c$, sinuosity (Schumm, 1963), centroid distance $L_{ca}$, **Ordinary Least Squares (OLS / RL) compensated slope** ($R^2$), and **Taylor–Schwarz (1952) hydraulically equivalent slope**:
   $$S_{\text{TS}} = \left(\frac{\sum L_i}{\sum L_i / \sqrt{S_i}}\right)^2$$
5. **Slope–Area ($S$–$A$) Threshold Curve & Network Sensitivity $D_d(A_u)$:** Evaluates the bi-logarithmic local slope vs. contributing area relation (Tarboton et al., 1991; Montgomery & Dietrich, 1992) and Flint's (1974) scaling law $S = k_s\,A^{-\theta}$ ($\theta > 0$ enforced). On ultra-fine LiDAR DEMs ($\le 5\text{ m}$) where urban knickpoints or micro-relief prevent a single Flint rollover, the engine guards against spurious secondary peaks and reports the operational threshold from the geometric elbow of $D_d(A_u)$.
6. **Time of Concentration ($T_c$) & Optional Urban Stormwater Hydraulics (`core/urban_network.py`):** Computes and unifies into **minutes** multiple empirical formulations (Kirpich, Giandotti, Témez, California Culverts, Johnstone & Cross, Passini, Ventura, Bransby-Williams, Vélez & Botero, USDA-NRCS Lag using $CN$), filtering out equations outside their physical calibration domain to report the in-domain consensus median and preliminary Clark storage coefficient $R$. For **urban and semi-urban watersheds**, Step 4 provides a two-level regime selector (defaulting to natural D8 watersheds):
   - **Level 1 (Quick Urban Estimate — no pipe cadastre required):** Computes $T_c = t_e + L/(60\,V)$ via Manning's equation for partially filled circular, rectangular/box-culvert, or trapezoidal sections (`y/D` configurable, RAS Art. 141), coupled with aggregated manhole minor headlosses (**FHWA HEC-22**, $h_m = K_m V^2/2g$) and optional manual length/invert elevations.
   - **Level 2 (Detailed Branched Stormwater Network — Excel `.xlsx` / CSV):** Includes a built-in downloadable `.xlsx` template, solves Manning + HEC-22 reach-by-reach across branched node–conduit networks, automatically identifies the **hydraulic critical path** ($\max T_c$, even when shorter in meters than steeper branches), checks **RAS (Res. 0330/2017 Art. 142)** velocity bounds, and propagates the adopted urban $T_c$ directly to Step 6.

---

## Chapter 6. Step 5 — Hydrometeorology, QA/QC, Extreme Frequency Analysis & Dual IDF Curves (Colombia)

> *Designed around Colombia's national hydrometeorological network (**IDEAM**) and highway drainage manual (**INVIAS, 2009**).*

1. **Spatial Station Selection, Live CNE API Sync & Thiessen Polygons:** Reads the built-in compressed IDEAM National Station Catalog (`stations/CNE_IDEAM.csv.gz`, zero `xlrd` dependency) and supports one-click live synchronization against Colombia's official Open Data portal (**Datos Abiertos Colombia**, dataset `hp9r-jxuu`, ~9 900 stations: IDEAM + partner/private networks such as Cenicafé, CARs, EPM, CVC, EAAB, and SIATA) cached safely in the QGIS user profile. Defaults to **IDEAM-only** stations for direct DHIME/API compatibility while allowing the user to opt into partner/private stations, computes Voronoi/Thiessen areal weights clipped to the watershed, and automatically detects single-station mode ($N = 1$).
2. **Time-Series Ingestion, Auto-Thiessen Reconciliation & Strict IDEAM QA/QC:** Imports official DHIME `.csv` exports or open-data API records. Whenever loaded CSV/API series cover only a subset of the stations originally selected in Step 5.1 (e.g. if a private/partner entity or station did not provide records), **HydroTorrens automatically recalculates the Thiessen polygons to 100 %**, updates the Step 5.1 table/chart, and refreshes the active QGIS layers. It then detects dry-day row omission, extracts Annual Maximum 24-hour Series (AMS 24 h), and enforces the **IDEAM $\le 15\%$ global missing-data rule**. Stations exceeding `15%` missing data are rejected, automatically triggering **post-QC Thiessen reweighting**, updated concurrent-window calculation, and replacement of active QGIS layers (`Estaciones_IDEAM_Final` and `Thiessen_Final`). Runs Multiple Grubbs-Beck Test (**MGBT**, USGS Bulletin 17C; England et al., 2019), **Pettitt (1979)** homogeneity change-point detection, and regional **Double Mass** consistency checks.
3. **Extreme Rainfall Frequency Analysis (11 Distributions):** Fits Gumbel, GEV, Log-Normal 2P/3P, Pearson Type III, Log-Pearson Type III (with exact $1/x$ Jacobian on original scale for fair likelihood comparison), Gamma 2P, Weibull 2P, Generalized Logistic, Generalized Pareto, and Exponential. Selects the optimal model by combining **Upper-Tail Anderson-Darling ($A_R^2$)** (Sinclair et al., 1990; Laio, 2004), global AD, AIC, and KS, with a geophysical short-record safeguard against artificially bounded upper tails ($\xi < -0.15$ or $Q_{500}/Q_{10} < 1.12$; Martins & Stedinger, 2000; Papalexiou & Koutsoyiannis, 2013), accompanied by L-moment ratio diagrams ($\tau_3$ vs. $\tau_4$; Hosking, 1990).
4. **Areal Reduction & Isohyets:** Applies WMO-168 Areal Reduction Factor (ARF / FRA) for $A > 25\text{ km}^2$ and generates multi-return-period isohyet rasters and contours (IDW / RBF) when $N \ge 2$.
5. **Dual IDF Curve Derivation:**
   - **Method 1 (Frequency Analysis + Campos, 1978 / Bell, 1969):** Disaggregates $P_{24\text{h}}(T_r)$ via Campos (1978) for $60 \le t \le 1440\text{ min}$ ($P_{60}/P_{24\text{h}} = 0.30$) and couples Bell's (1969) sub-hourly ratio for $5 \le t < 60\text{ min}$ with exact continuity at the **60-minute Bell–Campos transition line**.
   - **Method 2 (INVIAS Regional Simplified, R1–R4):** Evaluates Vargas & Díaz-Granados (1998) / INVIAS (2009) regional intensity equations per station and weights intensities linearly by Thiessen weights.

---

## Chapter 7. Step 6 — Design Flood Discharges & Synthetic Unit Hydrographs

1. **Direct Peak Discharge Methods:**
   - **Rational Method (SI):** $Q(T_r) = C(T_r)\,i(T_c, T_r)\,A / 3.6$ (valid physical domain $A \le 2.5\text{ km}^2$).
   - **Bürkli-Ziegler (1880, dimensionally consistent SI):** $Q(T_r) = 0.002778\,C(T_r)\,i(T_c, T_r)\,S_{\text{[mm/m]}}^{1/4}\,A_{\text{[ha]}}^{3/4}$.
   - **Order-of-Magnitude Empirical Reference:** $Q(T_r) = 0.06\,P_{10}\,\log_{10}(T_r)\,A^{0.75}$.
2. **Design Hyetograph & Effective Rainfall:** Builds centered **Alternating Blocks** design storms from the active IDF curve (with NRCS storm-duration rule $D \ge \max(24\text{ h}, 6\,T_c)$ or user-selected duration `3 h`–`48 h`) and transforms total rainfall $P(t)$ into effective rainfall $P_e(t)$ via **SCS-CN** (USDA-NRCS NEH-630, Ch. 10) for AMC-I, II, or III.
3. **Three Synthetic Unit Hydrographs:**
   - **SCS Dimensionless UH** with morphology-adaptive Peak Rate Factor (PRF: Delmarva `284`, Standard `484`, Mountain/Urban `550–600`).
   - **Snyder (1938) Synthetic UH** with morphology-calibrated $C_t$ and $C_p$.
   - **Clark (1945) Instantaneous Unit Hydrograph (HEC-HMS)** using the **real DEM-derived distance–area histogram** (`time-area curve`) routed through a linear reservoir with storage coefficient $R$.
4. **Physical Coherence & Multicriteria Selection:** Verifies lag-time coherence ($t_L$ from peak-core $P_e$ centroid to hydrograph peak $t_p$ vs. theoretical $0.6\,T_c$), enforces basin-scale domain rules (discarding direct methods for $A > 2.5\text{ km}^2$), scores UH models across a 4-axis 100-point matrix to recommend a single unambiguous design discharge table, and exports ready-to-import `Q(t)` CSV hydrographs for **HEC-RAS**, **Iber**, and **Delft3D**.

---

## Chapter 8. Automated HTML5 Reports & High-DPI Cartographic Layouts (`QgsPrintLayout`)

HydroTorrens generates **4 self-contained HTML5 reports** with native mathematical typography, 300 DPI analytical plots, clickable lightbox zoom, and **8 adaptive cartographic map plates** rendered natively via `QgsPrintLayout` on an isolated `QgsProject()`:

| Report | Embedded Cartographic Plates |
| :--- | :--- |
| `reporte_morfometrico.html` | **Map 1A:** Shaded relief, Strahler network & main channel · **Map 1B:** IGAC terrain slopes (%) |
| `reporte_cobertura_clc.html` | **Map 2A:** CORINE Land Cover · **Map 2B:** Curve Number $CN$ (AMC-II) · **Map 2C:** Multi-$T_r$ Runoff Coefficient $C$ (`C2 / C10 / C100`) |
| `reporte_hidrologico_ideam.html` | **Map 3A:** Adaptive IDEAM station network ($N=1$ with distance line & auto-inset, $N=2$ bisector, $N \ge 3$ post-QC Thiessen + rejected QC stations) over **VersaTiles Muted** vector basemap (offline fallback to local relief) · **Map 3B:** $P_{24\text{h}}$ ($T_r = 100\text{ yr}$) Isohyets |
| `reporte_caudales_diseno.html` | **Map 4A:** Design discharge synthesis plate ($A$, $T_c$, adopted method, $Q_{10}$, $Q_{50}$, $Q_{100}$) |

- **3 Visual Map Styles** (selectable via interactive Qt6 preview dialog): **Modern Consultancy**, **Academic / Q1 Journal (UNAL · AGU)**, and **Colombian Normative (IGAC / ANLA)**.
- **Dual Resolution:** Portable 280–300 DPI Base64 PNG embedded in HTML + optional standalone **400 DPI PNG and vector PDF plates** saved in `mapas/`.

---

## Chapter 9. Installation, Requirements, Packaging & Verified References

### System Requirements
- **QGIS 4.0+** (Qt6, Python 3.12+).
- **SAGA GIS (`saga_cmd`)** installed (included in OSGeo4W / QGIS packages) for Steps 1–2 terrain preprocessing.
- Standard scientific Python stack bundled with QGIS/OSGeo4W: `numpy`, `scipy`, `pandas`, `matplotlib`, `osgeo` (GDAL/OGR). **No `xlrd` required.**

### Installation
1. **QGIS Plugin Manager:** *Plugins → Manage and Install Plugins → Search "HydroTorrens" → Install*.
2. **From Source / ZIP:** Download the release archive or run `python scripts/build_release_zip.py` and install via *Plugins → Install from ZIP*.

### Project Structure
```text
hydro_torrens/
├── __init__.py                 # QGIS classFactory entrypoint
├── metadata.txt                # QGIS 4 Plugin Repository metadata
├── icon.png                    # 128x128 plugin icon
├── LICENSE                     # GNU GPL v2.0 full text
├── README.md / README_ES.md    # Technical documentation (EN / ES)
├── hydro_torrens_main.py       # Main plugin controller & QGIS layer sync
├── core/                       # Hydrology, morphometry, AFH/IDF, UH & QgsPrintLayout engine
├── gui/                        # Native PyQt6 tabbed dialog & map style previewer
├── resources/                  # Embedded SVG north arrow
├── stations/                   # Compressed IDEAM station catalog (CNE_IDEAM.csv.gz)
├── scripts/                    # Automated QGIS release ZIP packager (build_release_zip.py)
├── utils/                      # Geometry & validation helpers
└── tests/                      # Automated QGIS 4.x unit & integration test suites
```

### Verified Scientific References
1. Bell, F. C. (1969). Generalized rainfall-duration-frequency relationships. *Journal of the Hydraulics Division, ASCE*, 95(1), 311–327.
2. Bürkli-Ziegler, A. (1880). *Grösste Abflussmengen bei städtischen Abzugskanälen*. Orell Füssli, Zürich.
3. Campos Aranda, D. F. (1978). *Procesos del Ciclo Hidrológico*. Universidad Autónoma de San Luis Potosí, México.
4. Chow, V. T., Maidment, D. R., & Mays, L. W. (1988). *Applied Hydrology*. McGraw-Hill, New York.
5. Clark, C. O. (1945). Storage and the unit hydrograph. *Transactions of the ASCE*, 110, 1419–1446.
6. England, J. F., Cohn, T. A., Faber, B. A., Stedinger, J. R., Thomas, W. O., Veilleux, A. G., Kiang, J. E., & Mason, R. R. (2019). *Guidelines for Determining Flood Flow Frequency — Bulletin 17C*. U.S. Geological Survey Techniques and Methods, Book 4, Chap. B5.
7. Flint, J. J. (1974). Stream gradient as a function of order, magnitude, and discharge. *Water Resources Research*, 10(5), 969–973.
8. Giandotti, M. (1934). Previsione delle piene e delle magre dei corsi d'acqua. *Memorie e Studi Idrografici*, 8, 107–117.
9. Hare, P. W., & Gardner, T. W. (1985). Geomorphic indicators of vertical neotectonism along converging plate margins, Nicoya Peninsula, Costa Rica. *Tectonic Geomorphology*, 75–104.
10. Horton, R. E. (1932, 1945). Drainage-basin characteristics / Erosional development of streams and their drainage basins. *Trans. AGU*, 13, 350–361; *GSA Bulletin*, 56(3), 275–370.
11. Hosking, J. R. M. (1990). L-moments: Analysis and estimation of distributions using linear combinations of order statistics. *Journal of the Royal Statistical Society, Series B*, 52(1), 105–124.
12. Hosking, J. R. M., & Wallis, J. R. (1997). *Regional Frequency Analysis: An Approach Based on L-Moments*. Cambridge University Press.
13. IDEAM (2010). *Leyenda Nacional de Coberturas de la Tierra. Metodología CORINE Land Cover adaptada para Colombia Escala 1:100.000*. Bogotá D.C., Colombia.
14. INVIAS (2009). *Manual de Drenaje para Carreteras*. Instituto Nacional de Vías, República de Colombia.
15. Kirpich, Z. P. (1940). Time of concentration of small agricultural watersheds. *Civil Engineering*, 10(6), 362.
16. Laio, F. (2004). Cramer-von Mises and Anderson-Darling goodness of fit tests for extreme value distributions with unknown parameters. *Water Resources Research*, 40(9), W09308.
17. Martins, E. S., & Stedinger, J. R. (2000). Generalized maximum-likelihood generalized extreme-value quantile estimators for hydrologic data. *Water Resources Research*, 36(3), 737–744.
18. Melton, M. A. (1957). An analysis of the relations among elements of climate, surface properties, and geomorphology. *Office of Naval Research Technical Report*, 11.
19. Ministerio de Vivienda, Ciudad y Territorio (2017). *Resolución 0330 de 2017 — Reglamento Técnico del Sector de Agua Potable y Saneamiento Básico (RAS)*. República de Colombia.
20. Montgomery, D. R., & Dietrich, W. E. (1988, 1992). Where do channels begin? / Channel initiation and the problem of landscape scale. *Nature*, 336, 232–234; *Science*, 255, 826–830.
21. Papalexiou, S. M., & Koutsoyiannis, D. (2013). Battle of extreme value distributions: A global survey on extreme daily rainfall. *Water Resources Research*, 49(1), 187–201.
22. Pettitt, A. N. (1979). A non-parametric approach to the change-point problem. *Journal of the Royal Statistical Society, Series C*, 28(2), 126–135.
23. Schumm, S. A. (1956, 1963). Evolution of drainage systems and slopes in badlands / Sinuosity of alluvial rivers. *GSA Bulletin*, 67, 597–646; 74, 1089–1100.
24. Sinclair, C. D., Spurr, B. D., & Ahmad, M. I. (1990). Modified Anderson Darling test. *Communications in Statistics — Theory and Methods*, 19(10), 3677–3686.
25. Smith, K. G. (1950). Standards for grading texture of erosional topography. *American Journal of Science*, 248(9), 655–668.
26. Snyder, F. F. (1938). Synthetic unit-graphs. *Transactions, American Geophysical Union*, 19(1), 447–454.
27. Strahler, A. N. (1952, 1957, 1964). Hypsometric analysis of erosional topography / Quantitative analysis of watershed geomorphology. *GSA Bulletin*, 63(11), 1117–1142; *Trans. AGU*, 38(6), 913–920.
28. Suárez, J. (2001). *Control de erosión en zonas tropicales*. Instituto de Investigaciones sobre Erosión y Deslizamientos e Ingeniería de Suelos Ltda., Bucaramanga, Colombia.
29. Tarboton, D. G., Bras, R. L., & Rodriguez-Iturbe, I. (1991). On the extraction of channel networks from digital elevation data. *Hydrological Processes*, 5(1), 81–100.
30. Taylor, A. B., & Schwarz, H. E. (1952). Unit-hydrograph lag and peak flow related to basin characteristics. *Trans. AGU*, 33(2), 235–246.
31. Témez, J. R. (1978). *Cálculo hidrometeorológico de caudales máximos en pequeñas cuencas naturales*. MOPU, España (Instrucción 5.2-IC).
32. USACE Hydrologic Engineering Center (2000). *Hydrologic Modeling System HEC-HMS: Technical Reference Manual*. Davis, CA.
33. USDA-NRCS (1986, 2007, 2010). *Urban Hydrology for Small Watersheds (TR-55)* and *National Engineering Handbook, Part 630: Hydrology* (Chapters 9, 10, 15, 16).
34. Vargas, R., & Díaz-Granados, M. (1998). Curvas sintéticas regionalizadas de intensidad-duración-frecuencia para Colombia. *XVIII Congreso Latinoamericano de Hidráulica*, Oaxaca, México.
35. Vélez, J. J., & Botero, B. A. (2011). Estimación del tiempo de concentración y tiempo de rezago en la cuenca experimental urbana de la quebrada San Luis, Manizales. *DYNA*, 78(165), 58–71.
36. Wang, L., & Liu, H. (2006). An efficient method for identifying and filling surface depressions in digital elevation models for hydrologic analysis and modelling. *International Journal of Geographical Information Science*, 20(2), 193–213.
37. WMO / OMM (2008). *Guide to Hydrological Practices, Vol. I: Hydrology — From Measurement to Hydrological Information* (WMO-No. 168, 6th ed.). Geneva.
38. Zanaga, D., et al. (2022). *ESA WorldCover 10 m 2021 v200*. Zenodo. https://doi.org/10.5281/zenodo.7254221

---

## Author & License

- **Author:** Edison Osvaldo Olaya Cortés (*Chemical Engineer · Specialist in Hydraulic & Environmental Engineering · M.Sc. Candidate in Hydraulic Resources Engineering, Universidad Nacional de Colombia — Sede Manizales*)
- **Contact:** edison.olaya.ing@gmail.com
- **License:** GNU General Public License v2.0 or later ([LICENSE](LICENSE))
