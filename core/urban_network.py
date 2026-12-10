# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Motor de Hidráulica de Redes Pluviales y Cuencas Urbanas: HydroTorrens
 Archivo: core/urban_network.py

 Implementa un esquema progresivo de 2 niveles para el cálculo del Tiempo de
 Concentración urbano (Tc = t_entrada + t_tránsito) y la ruta hidráulica crítica
 en cuencas urbanas o semiurbanas, 100 % en Python puro (sin dependencias Qt):

   - Nivel 1 (Estimación rápida sin catastro detallado):
       Parámetros equivalentes del colector/cauce principal (longitud, cotas
       inicial y final o pendiente, sección circular/box/canal, Manning n,
       relación de llenado y/D, tiempo de entrada superficial t_e y pérdidas
       menores agregadas por número estimado de pozos de inspección).
   - Nivel 2 (Red pluvial detallada por tramos — Excel .xlsx / .csv):
       Lectura de tabla de tramos y nodos, generación de plantilla .xlsx
       oficial, grafo dirigido de red ramificada, hidráulica por Manning a
       tubo parcialmente lleno, pérdidas localizadas en pozos según FHWA HEC-22
       (h_m = K_m * V^2 / (2g)), detección de la RUTA HIDRÁULICA CRÍTICA
       (máximo Tc acumulado, no solo máxima longitud geométrica) y alertas
       normativas de velocidad según RAS (Resolución 0330 de 2017, Art. 142).

 Referencias:
   - Ministerio de Vivienda, Ciudad y Territorio (2017). Resolución 0330 (RAS),
     Arts. 134, 141 y 142.
   - FHWA (2009 / 2013). Urban Drainage Design Manual (HEC-22, 3rd ed.).
   - USDA-NRCS (1986). Urban Hydrology for Small Watersheds (TR-55, Ch. 15).
   - Chow, V. T. (1959). Open-Channel Hydraulics. McGraw-Hill.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import csv
import logging
import math
from pathlib import Path
from typing import Any, Optional
import unicodedata

_LOGGER = logging.getLogger(__name__)

GRAVITY_MS2 = 9.80665
DEFAULT_FILL_RATIO = 0.80

# Catálogo de materiales con coeficiente de Manning n y límites RAS Art. 142 (m/s)
URBAN_MATERIALS: dict[str, dict[str, float | str]] = {
    "pvc": {
        "label": "PVC / HDPE pared lisa (n = 0.010)",
        "manning_n": 0.010,
        "v_min_ms": 0.75,
        "v_max_ms": 10.0,
    },
    "concreto": {
        "label": "Tubería de concreto prefabricado (n = 0.013)",
        "manning_n": 0.013,
        "v_min_ms": 0.75,
        "v_max_ms": 5.0,
    },
    "box_concreto": {
        "label": "Box-culvert / concreto en sitio (n = 0.015)",
        "manning_n": 0.015,
        "v_min_ms": 0.75,
        "v_max_ms": 5.0,
    },
    "cuneta": {
        "label": "Cuneta o canal revestido en concreto (n = 0.014)",
        "manning_n": 0.014,
        "v_min_ms": 0.75,
        "v_max_ms": 5.0,
    },
    "mamposteria": {
        "label": "Canal en mampostería / piedra pegada (n = 0.020)",
        "manning_n": 0.020,
        "v_min_ms": 0.75,
        "v_max_ms": 4.5,
    },
    "canal_natural": {
        "label": "Cauce urbano natural / tierra (n = 0.030)",
        "manning_n": 0.030,
        "v_min_ms": 0.60,
        "v_max_ms": 2.5,
    },
}

SECTION_TYPES: tuple[tuple[str, str], ...] = (
    ("circular", "Circular (tubería — Diámetro D)"),
    ("rectangular", "Rectangular / Box-culvert (B × H)"),
    ("trapezoidal", "Canal trapezoidal abierto (B, H, talud z)"),
)


def _norm_key(text: object) -> str:
    if text is None:
        return ""
    raw = unicodedata.normalize("NFKD", str(text).strip())
    ascii_only = raw.encode("ascii", "ignore").decode("ascii")
    cleaned = ascii_only.lower().replace(" ", "_").replace("-", "_").replace("/", "_")
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return cleaned.strip("_")


def _parse_float(val: object) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if math.isfinite(f) else None
    text = str(val).strip().replace(",", ".")
    if not text or text in ("-", "—", "na", "n/a", "none", "null"):
        return None
    try:
        f = float(text)
        return f if math.isfinite(f) else None
    except ValueError:
        return None


def manhole_k_from_angle(angle_deg: Optional[float]) -> float:
    """
    Coeficiente de pérdida menor K_m en pozo de inspección según ángulo de
    deflexión (referencia FHWA HEC-22 / RAS):
      0° -> 0.15 | 30° -> 0.35 | 45° -> 0.55 | 60° -> 0.75 | 90° -> 1.00
    """
    if angle_deg is None or not math.isfinite(float(angle_deg)):
        return 0.35
    ang = max(0.0, min(90.0, abs(float(angle_deg))))
    anchors = ((0.0, 0.15), (30.0, 0.35), (45.0, 0.55), (60.0, 0.75), (90.0, 1.00))
    for i in range(len(anchors) - 1):
        a0, k0 = anchors[i]
        a1, k1 = anchors[i + 1]
        if a0 <= ang <= a1:
            t = (ang - a0) / (a1 - a0) if a1 > a0 else 0.0
            return round(k0 + t * (k1 - k0), 4)
    return 1.00


def _material_limits(material_key: str, manning_n: float) -> tuple[float, float]:
    """Retorna (v_min_ms, v_max_ms) normativos RAS según material o n de Manning."""
    mk = _norm_key(material_key)
    for key, spec in URBAN_MATERIALS.items():
        if key == mk or key in mk:
            return float(spec["v_min_ms"]), float(spec["v_max_ms"])
    if "pvc" in mk or "hdpe" in mk or "pead" in mk or manning_n <= 0.011:
        return 0.75, 10.0
    if "tierra" in mk or "natural" in mk or manning_n >= 0.025:
        return 0.60, 2.5
    return 0.75, 5.0


def compute_section_hydraulics(
    section_type: str,
    *,
    diameter_m: Optional[float] = None,
    width_m: Optional[float] = None,
    height_m: Optional[float] = None,
    side_slope_z: float = 1.0,
    fill_ratio: float = DEFAULT_FILL_RATIO,
) -> dict[str, float]:
    """
    Calcula geometría hidráulica (A, P_m, R_h, espejo T, profundidad hidráulica D_h)
    para sección circular parcialmente llena, rectangular/box o canal trapezoidal.
    """
    sec = _norm_key(section_type) or "circular"
    ratio = max(0.05, min(0.99, float(fill_ratio)))

    if sec in ("circular", "tuberia", "tubo", "pipe", "circ"):
        d = float(diameter_m or 0.0)
        if d <= 0.0:
            raise ValueError("El diámetro de la sección circular debe ser > 0 m.")
        cos_arg = max(-1.0, min(1.0, 1.0 - 2.0 * ratio))
        theta = 2.0 * math.acos(cos_arg)
        area = (d * d / 8.0) * (theta - math.sin(theta))
        wetted_p = 0.5 * d * theta
        top_w = max(d * math.sin(0.5 * theta), 1e-4)
        depth = d * ratio
        sec_norm = "circular"
    elif sec in ("rectangular", "box", "box_culvert", "cajon", "rect"):
        b = float(width_m or diameter_m or 0.0)
        h = float(height_m or b)
        if b <= 0.0 or h <= 0.0:
            raise ValueError("Las dimensiones B y H de la sección rectangular deben ser > 0 m.")
        depth = h * ratio
        area = b * depth
        # Si el llenado es >= 95 % se considera contacto con la losa superior
        wetted_p = (2.0 * (b + h)) if ratio >= 0.95 else (b + 2.0 * depth)
        top_w = b
        sec_norm = "rectangular"
    elif sec in ("trapezoidal", "canal", "open_channel", "trap", "cuneta"):
        b = float(width_m or diameter_m or 0.0)
        h = float(height_m or max(0.3, b * 0.5))
        z = max(0.0, float(side_slope_z))
        if b < 0.0 or h <= 0.0 or (b == 0.0 and z == 0.0):
            raise ValueError("La sección trapezoidal/canal requiere B >= 0, H > 0 y área positiva.")
        depth = h * ratio
        area = (b + z * depth) * depth
        wetted_p = b + 2.0 * depth * math.sqrt(1.0 + z * z)
        top_w = max(b + 2.0 * z * depth, 1e-4)
        sec_norm = "trapezoidal"
    else:
        raise ValueError(
            f"Tipo de sección desconocido '{section_type}'. Usa: circular, rectangular o trapezoidal."
        )

    rh = area / wetted_p if wetted_p > 0.0 else 0.0
    dh = area / top_w if top_w > 0.0 else depth
    return {
        "section_type": sec_norm,
        "area_m2": area,
        "wetted_perimeter_m": wetted_p,
        "hydraulic_radius_m": rh,
        "top_width_m": top_w,
        "hydraulic_depth_m": dh,
        "flow_depth_m": depth,
        "fill_ratio": ratio,
    }


def solve_reach_hydraulics(
    *,
    reach_id: str,
    from_node: str,
    to_node: str,
    length_m: float,
    slope_mm: float,
    section_type: str = "circular",
    diameter_m: Optional[float] = None,
    width_m: Optional[float] = None,
    height_m: Optional[float] = None,
    side_slope_z: float = 1.0,
    manning_n: float = 0.013,
    fill_ratio: float = DEFAULT_FILL_RATIO,
    k_manhole: float = 0.35,
    material: str = "concreto",
    z_start_m: Optional[float] = None,
    z_end_m: Optional[float] = None,
) -> dict[str, Any]:
    """
    Resuelve un tramo de red pluvial con ecuación de Manning acoplada a pérdidas
    menores en pozo de inspección (HEC-22: h_m = K_m * V^2 / (2g)).
    """
    L = float(length_m)
    if L <= 0.0:
        raise ValueError(f"Tramo '{reach_id}': la longitud debe ser > 0 m.")
    n_val = float(manning_n)
    if n_val <= 0.0:
        raise ValueError(f"Tramo '{reach_id}': el coeficiente de Manning n debe ser > 0.")

    warnings: list[str] = []
    s0 = float(slope_mm)
    if s0 <= 0.0:
        s0 = 0.001  # 0.1 % mínimo constructivo de respaldo
        warnings.append(
            f"Tramo {reach_id}: pendiente <= 0; se aplicó respaldo constructivo S0 = 0.10% (verificar cotas)."
        )

    geom = compute_section_hydraulics(
        section_type,
        diameter_m=diameter_m,
        width_m=width_m,
        height_m=height_m,
        side_slope_z=side_slope_z,
        fill_ratio=fill_ratio,
    )
    rh = geom["hydraulic_radius_m"]
    area = geom["area_m2"]
    dh = geom["hydraulic_depth_m"]
    km = max(0.0, float(k_manhole))

    # Velocidad nominal sin pérdidas menores
    v_nom = (1.0 / n_val) * (rh ** (2.0 / 3.0)) * math.sqrt(s0)

    # Acoplamiento iterativo estable con pérdida menor en pozo(s)
    v_eff = v_nom
    sf = s0
    hm = 0.0
    s_floor = 0.15 * s0
    for _ in range(6):
        hm = km * (v_eff * v_eff) / (2.0 * GRAVITY_MS2)
        sf = max(s0 - (hm / L), s_floor)
        v_next = (1.0 / n_val) * (rh ** (2.0 / 3.0)) * math.sqrt(sf)
        v_eff = 0.5 * v_eff + 0.5 * v_next
    hm = km * (v_eff * v_eff) / (2.0 * GRAVITY_MS2)
    sf = max(s0 - (hm / L), s_floor)
    v_eff = (1.0 / n_val) * (rh ** (2.0 / 3.0)) * math.sqrt(sf)

    t_travel_min = L / (60.0 * v_eff) if v_eff > 1e-6 else 0.0
    q_cap = area * v_eff
    froude = v_eff / math.sqrt(GRAVITY_MS2 * max(dh, 1e-4))
    regime = "Supercrítico" if froude > 1.05 else ("Crítico" if froude >= 0.95 else "Subcrítico")

    v_min, v_max = _material_limits(material, n_val)
    if v_eff < v_min:
        warnings.append(
            f"Tramo {reach_id}: V = {v_eff:.2f} m/s < {v_min:.2f} m/s (riesgo de sedimentación, RAS Art. 142)."
        )
    if v_eff > v_max:
        warnings.append(
            f"Tramo {reach_id}: V = {v_eff:.2f} m/s > {v_max:.2f} m/s (excede límite de abrasión RAS Art. 142)."
        )
    if km > 0.0 and (hm / L) > 0.50 * s0:
        warnings.append(
            f"Tramo {reach_id}: pérdida en pozo (hm = {hm:.3f} m) supera 50% de la caída geométrica "
            f"(posible remanso / entrada en carga — verificar en EPA SWMM)."
        )

    sec_label = (
        f"Ø {float(diameter_m):.2f} m"
        if geom["section_type"] == "circular"
        else f"{float(width_m or diameter_m):.2f}×{float(height_m or width_m or diameter_m):.2f} m"
    )

    return {
        "reach_id": str(reach_id),
        "from_node": str(from_node),
        "to_node": str(to_node),
        "length_m": round(L, 2),
        "section_type": geom["section_type"],
        "section_label": sec_label,
        "diameter_m": round(float(diameter_m), 4) if diameter_m else None,
        "width_m": round(float(width_m), 4) if width_m else None,
        "height_m": round(float(height_m), 4) if height_m else None,
        "fill_ratio": round(geom["fill_ratio"], 3),
        "manning_n": round(n_val, 4),
        "material": str(material),
        "z_start_m": round(float(z_start_m), 3) if z_start_m is not None else None,
        "z_end_m": round(float(z_end_m), 3) if z_end_m is not None else None,
        "slope_geom_mm": round(s0, 6),
        "slope_geom_pct": round(s0 * 100.0, 3),
        "k_manhole": round(km, 3),
        "headloss_m": round(hm, 4),
        "slope_eff_mm": round(sf, 6),
        "slope_eff_pct": round(sf * 100.0, 3),
        "area_m2": round(area, 4),
        "hydraulic_radius_m": round(rh, 4),
        "velocity_nominal_ms": round(v_nom, 3),
        "velocity_ms": round(v_eff, 3),
        "q_capacity_m3s": round(q_cap, 4),
        "froude": round(froude, 3),
        "regime": regime,
        "travel_time_min": round(t_travel_min, 3),
        "warnings": warnings,
    }


def compute_urban_level1(
    *,
    length_m: float,
    z_start_m: Optional[float] = None,
    z_end_m: Optional[float] = None,
    slope_pct: Optional[float] = None,
    section_type: str = "circular",
    diameter_m: Optional[float] = 0.60,
    width_m: Optional[float] = None,
    height_m: Optional[float] = None,
    side_slope_z: float = 1.0,
    manning_n: float = 0.013,
    material: str = "concreto",
    fill_ratio: float = DEFAULT_FILL_RATIO,
    t_entry_min: float = 10.0,
    n_manholes: int = 0,
    k_manhole_avg: float = 0.50,
    channel_source: str = "cauce_d8",
) -> dict[str, Any]:
    """
    Nivel 1 — Estimación rápida para cuencas urbanas sin catastro detallado.
    Calcula Tc = t_entry_min + t_tránsito usando sección equivalente, Manning y
    pérdidas menores agregadas por pozos de inspección (HEC-22).
    """
    L = float(length_m)
    if L <= 0.0:
        raise ValueError("La longitud del colector/cauce urbano (Nivel 1) debe ser > 0 m.")

    te = max(0.0, float(t_entry_min))
    n_mh = max(0, int(n_manholes))
    k_avg = max(0.0, float(k_manhole_avg))
    k_total = n_mh * k_avg

    extra_warnings: list[str] = []
    s_mm: Optional[float] = None
    if z_start_m is not None and z_end_m is not None:
        dz = float(z_start_m) - float(z_end_m)
        if dz > 0.0:
            s_mm = dz / L
        else:
            extra_warnings.append(
                f"Cota inicial ({z_start_m:.2f} m) <= cota final ({z_end_m:.2f} m); "
                "se utilizó pendiente alternativa o respaldo constructivo."
            )
    if s_mm is None and slope_pct is not None and float(slope_pct) > 0.0:
        s_mm = float(slope_pct) / 100.0
    if s_mm is None:
        s_mm = 0.01  # 1.0 % por defecto si no se suministraron cotas ni pendiente
        extra_warnings.append("No se suministraron cotas ni pendiente válida; se usó S0 = 1.00%.")

    reach = solve_reach_hydraulics(
        reach_id="COLECTOR_EQ",
        from_node="CABECERA_URB",
        to_node="SALIDA",
        length_m=L,
        slope_mm=s_mm,
        section_type=section_type,
        diameter_m=diameter_m,
        width_m=width_m,
        height_m=height_m,
        side_slope_z=side_slope_z,
        manning_n=manning_n,
        fill_ratio=fill_ratio,
        k_manhole=k_total,
        material=material,
        z_start_m=z_start_m,
        z_end_m=z_end_m,
    )

    tc_total = te + reach["travel_time_min"]
    all_warnings = extra_warnings + list(reach["warnings"])
    if te <= 0.0:
        all_warnings.append(
            "Tiempo de entrada superficial t_e = 0 min: verifica que L incluya el recorrido "
            "desde la divisoria hasta el primer sumidero (RAS Res. 0330/2017 recomienda 5–15 min)."
        )

    profile_pts: list[tuple[float, float]] = []
    if z_start_m is not None and z_end_m is not None:
        profile_pts = [(0.0, float(z_start_m)), (L, float(z_end_m))]

    return {
        "enabled": True,
        "mode": "urban_level1",
        "mode_label": "Cuenca Urbana — Nivel 1 (Estimación rápida: Manning + HEC-22)",
        "channel_source": channel_source,
        "tc_urban_min": round(tc_total, 2),
        "t_entry_min": round(te, 2),
        "t_travel_min": round(reach["travel_time_min"], 2),
        "critical_length_m": round(L, 2),
        "critical_length_km": round(L / 1000.0, 4),
        "mean_velocity_ms": reach["velocity_ms"],
        "slope_geom_pct": reach["slope_geom_pct"],
        "slope_eff_pct": reach["slope_eff_pct"],
        "total_headloss_m": reach["headloss_m"],
        "n_manholes": n_mh,
        "k_manhole_total": round(k_total, 3),
        "q_capacity_outlet_m3s": reach["q_capacity_m3s"],
        "critical_path_nodes": ["CABECERA_URB", "SALIDA"],
        "critical_reaches": [reach],
        "all_reaches_count": 1,
        "headwater_paths_count": 1,
        "differs_from_longest_path": False,
        "longest_path_info": None,
        "longitudinal_profile": profile_pts,
        "warnings": all_warnings,
        "swmm_note": (
            "Nivel 1 (hidrología urbana agregada): válido para estimación de Tc, IDF y "
            "caudales/hidrogramas de diseño. Para verificación dinámica de entrada en carga "
            "y remansos en pozos, importe el hidrograma Q(t) del Paso 6 en EPA SWMM."
        ),
    }


def generate_urban_template_xlsx(output_path: str | Path) -> str:
    """
    Genera una plantilla oficial (.xlsx o .csv) para carga de red pluvial urbana
    (Nivel 2) con columnas validadas, unidades SI y una red ramificada de ejemplo.
    """
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    headers = [
        "ID_Tramo",
        "Nodo_Ini",
        "Nodo_Fin",
        "Longitud_m",
        "Seccion",
        "Diametro_m",
        "Ancho_m",
        "Alto_m",
        "Cota_Ini_m",
        "Cota_Fin_m",
        "Pendiente_pct",
        "Manning_n",
        "Material",
        "Llenado_yD",
        "Angulo_Pozo_deg",
        "te_min",
    ]
    sample_rows = [
        # Ramal A: más largo pero empinado (rápido)
        ["T-A1", "P1", "P3", 280.0, "circular", 0.45, "", "", 2140.00, 2124.60, 5.50, 0.010, "pvc", 0.80, 0, 6.0],
        ["T-A2", "P3", "P5", 220.0, "circular", 0.60, "", "", 2124.60, 2114.70, 4.50, 0.013, "concreto", 0.80, 30, ""],
        # Ramal B: más corto pero de pendiente suave y mayor te (ruta crítica real)
        ["T-B1", "P2", "P4", 210.0, "circular", 0.40, "", "", 2117.20, 2115.94, 0.60, 0.013, "concreto", 0.80, 45, 10.0],
        ["T-B2", "P4", "P5", 190.0, "circular", 0.50, "", "", 2115.94, 2114.70, 0.65, 0.013, "concreto", 0.80, 90, ""],
        # Colector troncal de descarga (box-culvert)
        ["T-OUT", "P5", "DESC", 180.0, "rectangular", "", 1.20, 0.90, 2114.70, 2112.00, 1.50, 0.015, "box_concreto", 0.80, 0, ""],
    ]

    if out.suffix.lower() == ".csv":
        with open(out, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(headers)
            writer.writerows(sample_rows)
        return out.as_posix()

    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Red_Pluvial"

    hdr_fill = PatternFill(start_color="0E2841", end_color="0E2841", fill_type="solid")
    hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    for col_idx, col_name in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=col_name)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = max(13, len(col_name) + 3)

    for r_idx, row_vals in enumerate(sample_rows, start=2):
        for c_idx, val in enumerate(row_vals, start=1):
            ws.cell(row=r_idx, column=c_idx, value=val if val != "" else None)
    ws.freeze_panes = "A2"

    ws_doc = wb.create_sheet("Instrucciones")
    instructions = [
        ("Plantilla de Red Pluvial Urbana — HydroTorrens (Nivel 2)", ""),
        ("Columna", "Descripción y Unidades (SI, punto decimal)"),
        ("ID_Tramo", "Identificador único del tramo o colector (ej. T-1, C-01)."),
        ("Nodo_Ini / Nodo_Fin", "Pozo o nodo aguas arriba -> pozo o nodo aguas abajo (red ramificada permitida)."),
        ("Longitud_m", "Longitud real del tramo en metros (obligatorio, > 0)."),
        ("Seccion", "circular | rectangular (box-culvert) | trapezoidal (opcional, defecto: circular)."),
        ("Diametro_m", "Diámetro interno en metros para sección circular (si ingresa en mm, usar columna Diametro_mm)."),
        ("Ancho_m / Alto_m", "Base B y altura H en metros para secciones rectangulares/box o trapezoidales."),
        ("Cota_Ini_m / Cota_Fin_m", "Cotas de batea (m s.n.m.) aguas arriba y aguas abajo (si se llenan, definen la pendiente)."),
        ("Pendiente_pct", "Pendiente geométrica del tramo en % (usada si no se indican cotas de batea)."),
        ("Manning_n", "Coeficiente de rugosidad n (PVC: 0.010, Concreto: 0.013, Box: 0.015, Canal: 0.014–0.030)."),
        ("Material", "pvc | concreto | box_concreto | cuneta | mamposteria | canal_natural (límites RAS Art. 142)."),
        ("Llenado_yD", "Relación de llenado de diseño y/D (opcional, defecto: 0.80 según RAS Art. 141)."),
        ("Angulo_Pozo_deg", "Ángulo de deflexión en el pozo de salida del tramo (0–90°) para pérdida menor HEC-22 (o columna K_Pozo)."),
        ("te_min", "Tiempo de entrada superficial (min) en nodos cabecera (opcional; si se deja vacío usa el valor por defecto del diálogo)."),
    ]
    for r_idx, (k, v) in enumerate(instructions, start=1):
        c1 = ws_doc.cell(row=r_idx, column=1, value=k)
        c2 = ws_doc.cell(row=r_idx, column=2, value=v)
        if r_idx <= 2:
            c1.font = Font(name="Calibri", size=10, bold=True)
            c2.font = Font(name="Calibri", size=10, bold=True)
    ws_doc.column_dimensions["A"].width = 28
    ws_doc.column_dimensions["B"].width = 92

    wb.save(str(out))
    return out.as_posix()


def load_urban_network_table(file_path: str | Path) -> list[dict[str, Any]]:
    """
    Carga y normaliza una tabla de tramos de red pluvial desde Excel (.xlsx) o CSV (.csv).
    """
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"No se encontró el archivo de red pluvial: {path.as_posix()}")

    raw_headers: list[str] = []
    raw_rows: list[list[object]] = []

    suf = path.suffix.lower()
    if suf == ".inp":
        return load_swmm_inp_network(path)
    if suf == ".xlsx":
        import openpyxl

        wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
        try:
            ws = wb["Red_Pluvial"] if "Red_Pluvial" in wb.sheetnames else wb.active
            iter_rows = ws.iter_rows(values_only=True)
            first = next(iter_rows, None)
            if first is None:
                raise ValueError(f"El archivo Excel '{path.name}' está vacío.")
            raw_headers = [_norm_key(h) for h in first]
            for row in iter_rows:
                if row and any(v is not None and str(v).strip() != "" for v in row):
                    raw_rows.append(list(row))
        finally:
            wb.close()
    elif suf == ".csv":
        text = None
        for enc in ("utf-8-sig", "latin-1"):
            try:
                text = path.read_text(encoding=enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ValueError(f"No se pudo decodificar el archivo CSV '{path.name}'.")
        sample = text[:4096]
        delim = ";" if sample.count(";") > sample.count(",") else ","
        reader = csv.reader(text.splitlines(), delimiter=delim)
        all_rows = [r for r in reader if r and any(c.strip() for c in r)]
        if len(all_rows) < 2:
            raise ValueError(f"El archivo CSV '{path.name}' no contiene tramos.")
        raw_headers = [_norm_key(h) for h in all_rows[0]]
        raw_rows = all_rows[1:]
    else:
        raise ValueError(
            f"Formato no soportado '{path.suffix}'. Usa Excel (.xlsx), CSV (.csv) o EPA SWMM (.inp)."
        )

    col_idx = {h: i for i, h in enumerate(raw_headers) if h}

    def get_col(row: list[object], *aliases: str) -> object:
        for al in aliases:
            idx = col_idx.get(al)
            if idx is not None and idx < len(row):
                return row[idx]
        return None

    reaches: list[dict[str, Any]] = []
    for idx_r, row in enumerate(raw_rows, start=2):
        reach_id = str(
            get_col(row, "id_tramo", "tramo", "id", "codigo", "conduit") or f"T-{idx_r - 1}"
        ).strip()
        from_node = str(
            get_col(row, "nodo_ini", "pozo_ini", "nodo_inicio", "pozo_inicio", "from_node", "de", "inicio") or ""
        ).strip()
        to_node = str(
            get_col(row, "nodo_fin", "pozo_fin", "nodo_final", "pozo_final", "to_node", "a", "fin") or ""
        ).strip()
        length_m = _parse_float(get_col(row, "longitud_m", "longitud", "length_m", "length", "l_m"))

        if not from_node or not to_node or length_m is None or length_m <= 0.0:
            raise ValueError(
                f"Fila {idx_r} ({reach_id}): se requieren Nodo_Ini, Nodo_Fin y Longitud_m > 0."
            )

        sec_raw = str(get_col(row, "seccion", "tipo_seccion", "shape") or "circular").strip()
        d_m = _parse_float(get_col(row, "diametro_m", "diametro", "d_m", "diameter_m"))
        d_mm = _parse_float(get_col(row, "diametro_mm", "d_mm", "diameter_mm"))
        if d_m is None and d_mm is not None:
            d_m = d_mm / 1000.0
        elif d_m is not None and d_m > 15.0:
            # Auto-conversión segura si el usuario escribió mm (ej. 600) en Diametro_m
            d_m = d_m / 1000.0

        w_m = _parse_float(get_col(row, "ancho_m", "base_m", "b_m", "width_m"))
        h_m = _parse_float(get_col(row, "alto_m", "altura_m", "h_m", "height_m"))
        z_slope = _parse_float(get_col(row, "talud_z", "z", "side_slope_z"))
        z_ini = _parse_float(get_col(row, "cota_ini_m", "cota_ini", "z_ini", "batea_ini", "cota_batea_ini"))
        z_fin = _parse_float(get_col(row, "cota_fin_m", "cota_fin", "z_fin", "batea_fin", "cota_batea_fin"))
        s_pct = _parse_float(get_col(row, "pendiente_pct", "pendiente", "slope_pct", "s_pct"))
        n_val = _parse_float(get_col(row, "manning_n", "n", "rugosidad"))
        material = str(get_col(row, "material", "tipo_material") or "concreto").strip()
        fill_r = _parse_float(get_col(row, "llenado_yd", "y_d", "llenado", "fill_ratio"))
        k_pozo = _parse_float(get_col(row, "k_pozo", "k_m", "km"))
        ang_deg = _parse_float(get_col(row, "angulo_pozo_deg", "angulo_deg", "angulo", "deflexion_deg"))
        te_min = _parse_float(get_col(row, "te_min", "t_entrada_min", "tiempo_entrada", "te"))

        if n_val is None:
            mk = _norm_key(material)
            n_val = float(URBAN_MATERIALS.get(mk, {}).get("manning_n", 0.013))

        if k_pozo is None:
            k_pozo = manhole_k_from_angle(ang_deg) if ang_deg is not None else 0.35

        slope_mm = None
        if z_ini is not None and z_fin is not None and (z_ini - z_fin) > 0.0:
            slope_mm = (z_ini - z_fin) / length_m
        elif s_pct is not None and s_pct > 0.0:
            slope_mm = s_pct / 100.0
        else:
            slope_mm = 0.0

        reaches.append({
            "reach_id": reach_id,
            "from_node": from_node,
            "to_node": to_node,
            "length_m": length_m,
            "section_type": sec_raw,
            "diameter_m": d_m,
            "width_m": w_m,
            "height_m": h_m,
            "side_slope_z": z_slope if z_slope is not None else 1.0,
            "z_start_m": z_ini,
            "z_end_m": z_fin,
            "slope_mm": slope_mm,
            "manning_n": n_val,
            "material": material,
            "fill_ratio": fill_r if fill_r is not None else DEFAULT_FILL_RATIO,
            "k_manhole": k_pozo,
            "t_entry_min": te_min,
        })

    if not reaches:
        raise ValueError(f"No se encontraron tramos válidos en '{path.name}'.")
    return reaches


def compute_urban_level2(
    reaches_input: list[dict[str, Any]],
    *,
    default_t_entry_min: float = 10.0,
    outlet_node: Optional[str] = None,
    source_file: str = "",
) -> dict[str, Any]:
    """
    Nivel 2 — Análisis hidráulico de red pluvial ramificada por tramos.
    Resuelve Manning + HEC-22 en todos los tramos, recorre todas las trayectorias
    cabecera -> descarga y selecciona la RUTA HIDRÁULICA CRÍTICA (máximo Tc).
    """
    if not reaches_input:
        raise ValueError("La red pluvial no contiene tramos.")

    solved_reaches: list[dict[str, Any]] = []
    outgoing: dict[str, list[dict[str, Any]]] = {}
    incoming: dict[str, list[dict[str, Any]]] = {}
    all_nodes: set[str] = set()
    node_te: dict[str, float] = {}

    for item in reaches_input:
        solved = solve_reach_hydraulics(
            reach_id=str(item["reach_id"]),
            from_node=str(item["from_node"]),
            to_node=str(item["to_node"]),
            length_m=float(item["length_m"]),
            slope_mm=float(item.get("slope_mm", 0.0)),
            section_type=str(item.get("section_type", "circular")),
            diameter_m=item.get("diameter_m"),
            width_m=item.get("width_m"),
            height_m=item.get("height_m"),
            side_slope_z=float(item.get("side_slope_z", 1.0)),
            manning_n=float(item.get("manning_n", 0.013)),
            fill_ratio=float(item.get("fill_ratio", DEFAULT_FILL_RATIO)),
            k_manhole=float(item.get("k_manhole", 0.35)),
            material=str(item.get("material", "concreto")),
            z_start_m=item.get("z_start_m"),
            z_end_m=item.get("z_end_m"),
        )
        solved_reaches.append(solved)
        u = solved["from_node"]
        v = solved["to_node"]
        all_nodes.add(u)
        all_nodes.add(v)
        outgoing.setdefault(u, []).append(solved)
        incoming.setdefault(v, []).append(solved)
        if item.get("t_entry_min") is not None:
            te_val = max(0.0, float(item["t_entry_min"]))
            node_te[u] = max(node_te.get(u, 0.0), te_val)

    # Identificar nodo(s) cabecera y nodo de salida (sumidero de red)
    headwaters = sorted(n for n in all_nodes if n not in incoming)
    sinks = sorted(n for n in all_nodes if n not in outgoing)
    if not headwaters:
        raise ValueError("La red pluvial contiene un ciclo cerrado sin nodo cabecera (verifica Nodo_Ini -> Nodo_Fin).")

    target_outlet = outlet_node if (outlet_node and outlet_node in all_nodes) else None
    if target_outlet is None:
        if len(sinks) == 1:
            target_outlet = sinks[0]
        elif len(sinks) > 1:
            # Elegir el sumidero con mayor número de tramos tributarios o menor cota
            target_outlet = sorted(sinks, key=lambda n: (-len(incoming.get(n, [])), n))[0]
        else:
            raise ValueError("No se encontró un nodo de descarga final sin tramos salientes (posible ciclo).")

    # Enumerar todas las rutas simples cabecera -> target_outlet (DFS con detección de ciclos)
    all_paths: list[dict[str, Any]] = []

    def _dfs(curr_node: str, visited: set[str], edge_chain: list[dict[str, Any]]) -> None:
        if curr_node == target_outlet and edge_chain:
            start_n = edge_chain[0]["from_node"]
            te_start = float(node_te.get(start_n, max(0.0, float(default_t_entry_min))))
            t_travel = sum(e["travel_time_min"] for e in edge_chain)
            tot_len = sum(e["length_m"] for e in edge_chain)
            tot_hm = sum(e["headloss_m"] for e in edge_chain)
            nodes_seq = [e["from_node"] for e in edge_chain] + [edge_chain[-1]["to_node"]]
            all_paths.append({
                "headwater_node": start_n,
                "outlet_node": target_outlet,
                "nodes": nodes_seq,
                "reaches": list(edge_chain),
                "t_entry_min": te_start,
                "t_travel_min": t_travel,
                "tc_total_min": te_start + t_travel,
                "length_m": tot_len,
                "headloss_m": tot_hm,
            })
            return
        for edge in outgoing.get(curr_node, []):
            nxt = edge["to_node"]
            if nxt in visited:
                raise ValueError(
                    f"Se detectó un ciclo en la red pluvial al regresar al nodo '{nxt}' "
                    f"(tramo {edge['reach_id']})."
                )
            visited.add(nxt)
            edge_chain.append(edge)
            _dfs(nxt, visited, edge_chain)
            edge_chain.pop()
            visited.remove(nxt)

    for hw in headwaters:
        _dfs(hw, {hw}, [])

    if not all_paths:
        raise ValueError(
            f"Ninguna ruta conecta las cabeceras ({', '.join(headwaters)}) con el nodo de salida '{target_outlet}'."
        )

    # Seleccionar ruta hidráulica crítica (máximo Tc) y comparar contra ruta geométricamente más larga
    critical = max(all_paths, key=lambda p: (p["tc_total_min"], p["length_m"]))
    longest = max(all_paths, key=lambda p: (p["length_m"], p["tc_total_min"]))
    differs = (critical["nodes"] != longest["nodes"])

    crit_reaches = critical["reaches"]
    L_crit = float(critical["length_m"])
    t_travel_crit = float(critical["t_travel_min"])
    mean_vel = (L_crit / (60.0 * t_travel_crit)) if t_travel_crit > 1e-6 else 0.0

    # Pendiente equivalente Taylor-Schwarz sobre la ruta crítica (geométrica y efectiva)
    sum_l_sq_s0 = sum(r["length_m"] / math.sqrt(max(r["slope_geom_mm"], 1e-5)) for r in crit_reaches)
    sum_l_sq_sf = sum(r["length_m"] / math.sqrt(max(r["slope_eff_mm"], 1e-5)) for r in crit_reaches)
    s0_eq_mm = (L_crit / sum_l_sq_s0) ** 2 if sum_l_sq_s0 > 0 else 0.0
    sf_eq_mm = (L_crit / sum_l_sq_sf) ** 2 if sum_l_sq_sf > 0 else 0.0

    # Perfil longitudinal de batea (si todos los tramos de la ruta crítica tienen cotas)
    profile_pts: list[tuple[float, float]] = []
    if all(r["z_start_m"] is not None and r["z_end_m"] is not None for r in crit_reaches):
        cum = 0.0
        profile_pts.append((0.0, float(crit_reaches[0]["z_start_m"])))
        for r in crit_reaches:
            cum += float(r["length_m"])
            profile_pts.append((round(cum, 2), float(r["z_end_m"])))

    # Consolidar alertas RAS y trazabilidad de la red
    warnings: list[str] = []
    if len(sinks) > 1:
        warnings.append(
            f"La red tiene {len(sinks)} nodos de salida ({', '.join(sinks)}); "
            f"se analizó la descarga principal '{target_outlet}'."
        )
    if differs:
        warnings.append(
            f"La ruta hidráulica crítica ({critical['headwater_node']}→{target_outlet}: "
            f"Tc = {critical['tc_total_min']:.2f} min, L = {critical['length_m']:.0f} m) "
            f"difiere del ramal más largo en metros ({longest['headwater_node']}→{target_outlet}: "
            f"Tc = {longest['tc_total_min']:.2f} min, L = {longest['length_m']:.0f} m). "
            f"Se adopta la ruta crítica hidráulica (criterio RAS / TR-55)."
        )
    for r in crit_reaches:
        warnings.extend(r["warnings"])

    # Enriquecer tabla de ruta crítica con tiempo acumulado
    enriched_crit: list[dict[str, Any]] = []
    cum_t = float(critical["t_entry_min"])
    cum_l = 0.0
    for r in crit_reaches:
        cum_t += float(r["travel_time_min"])
        cum_l += float(r["length_m"])
        enriched_crit.append({
            **r,
            "cum_length_m": round(cum_l, 2),
            "cum_time_min": round(cum_t, 2),
        })

    return {
        "enabled": True,
        "mode": "urban_level2",
        "mode_label": "Cuenca Urbana — Nivel 2 (Red pluvial detallada por tramos)",
        "source_file": str(source_file),
        "tc_urban_min": round(float(critical["tc_total_min"]), 2),
        "t_entry_min": round(float(critical["t_entry_min"]), 2),
        "t_travel_min": round(t_travel_crit, 2),
        "critical_length_m": round(L_crit, 2),
        "critical_length_km": round(L_crit / 1000.0, 4),
        "mean_velocity_ms": round(mean_vel, 3),
        "slope_geom_pct": round(s0_eq_mm * 100.0, 3),
        "slope_eff_pct": round(sf_eq_mm * 100.0, 3),
        "total_headloss_m": round(float(critical["headloss_m"]), 4),
        "n_manholes": len(crit_reaches),
        "k_manhole_total": round(sum(float(r["k_manhole"]) for r in crit_reaches), 3),
        "q_capacity_outlet_m3s": crit_reaches[-1]["q_capacity_m3s"],
        "critical_path_nodes": list(critical["nodes"]),
        "critical_reaches": enriched_crit,
        "all_reaches_count": len(solved_reaches),
        "headwater_paths_count": len(all_paths),
        "differs_from_longest_path": differs,
        "longest_path_info": (
            {
                "nodes": list(longest["nodes"]),
                "length_m": round(float(longest["length_m"]), 2),
                "tc_total_min": round(float(longest["tc_total_min"]), 2),
            }
            if differs
            else None
        ),
        "longitudinal_profile": profile_pts,
        "warnings": warnings,
        "swmm_note": (
            "Nivel 2 (ruta crítica hidráulica por tramos — Manning + pérdidas menores HEC-22): "
            "provee Tc de diseño trazable tramo a tramo. Para verificación dinámica de entrada "
            "en carga, sobrecarga en pozos y laminación en red, importe el hidrograma Q(t) del "
            "Paso 6 en EPA SWMM."
        ),
    }


def load_swmm_inp_network(file_path: str | Path) -> list[dict[str, Any]]:
    """
    Lee una red pluvial directamente desde un archivo de modelo EPA SWMM (.inp).
    Parsea [OPTIONS] (unidades SI vs. US), [JUNCTIONS], [OUTFALLS], [STORAGE],
    [DIVIDERS], [CONDUITS] y [XSECTIONS], normalizando longitudes, diámetros y
    cotas de batea a metros SI para alimentar el motor Nivel 2.
    """
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"No se encontró el archivo SWMM .inp: {path.as_posix()}")

    text = None
    for enc in ("utf-8-sig", "latin-1"):
        try:
            text = path.read_text(encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError(f"No se pudo decodificar el archivo SWMM '{path.name}'.")

    sections: dict[str, list[list[str]]] = {}
    current_sec = ""
    for raw_line in text.splitlines():
        clean = raw_line.split(";", 1)[0].strip()
        if not clean:
            continue
        if clean.startswith("[") and clean.endswith("]"):
            current_sec = clean[1:-1].strip().upper()
            sections.setdefault(current_sec, [])
            continue
        if current_sec:
            tokens = clean.split()
            if tokens:
                sections[current_sec].append(tokens)

    # Detectar unidades (US: CFS/GPM/MGD -> pies a metros; SI: CMS/LPS/MLD -> metros)
    ft_to_m = 1.0
    for tok in sections.get("OPTIONS", []):
        if len(tok) >= 2 and tok[0].upper() == "FLOW_UNITS":
            unit = tok[1].upper()
            if unit in ("CFS", "GPM", "MGD"):
                ft_to_m = 0.3048
            break

    # Cotas de batea por nodo (JUNCTIONS, OUTFALLS, STORAGE, DIVIDERS)
    node_invert: dict[str, float] = {}
    for sec_name in ("JUNCTIONS", "OUTFALLS", "STORAGE", "DIVIDERS"):
        for tok in sections.get(sec_name, []):
            if len(tok) >= 2:
                elev = _parse_float(tok[1])
                if elev is not None:
                    node_invert[tok[0]] = elev * ft_to_m

    # Secciones transversales por conducto ([XSECTIONS]: Link Shape Geom1 Geom2 Geom3 Geom4)
    xsec_map: dict[str, dict[str, Any]] = {}
    for tok in sections.get("XSECTIONS", []):
        if len(tok) < 3:
            continue
        link_id = tok[0]
        shape = tok[1].upper()
        g1 = _parse_float(tok[2]) or 0.0
        g2 = _parse_float(tok[3]) if len(tok) > 3 else None
        g3 = _parse_float(tok[4]) if len(tok) > 4 else None
        g4 = _parse_float(tok[5]) if len(tok) > 5 else None

        if shape in ("CIRCULAR", "FORCE_MAIN", "FILLED_CIRCULAR"):
            xsec_map[link_id] = {
                "section_type": "circular",
                "diameter_m": g1 * ft_to_m,
                "width_m": None,
                "height_m": None,
                "side_slope_z": 1.0,
            }
        elif shape in ("RECT_CLOSED", "RECT_OPEN", "ARCH", "BASKET_HANDLE", "HORSE_SHOE"):
            h_m = g1 * ft_to_m
            b_m = (g2 * ft_to_m) if (g2 and g2 > 0) else h_m
            xsec_map[link_id] = {
                "section_type": "rectangular",
                "diameter_m": None,
                "width_m": b_m,
                "height_m": h_m,
                "side_slope_z": 0.0,
            }
        elif shape in ("TRAPEZOIDAL", "TRIANGULAR"):
            h_m = g1 * ft_to_m
            b_m = (g2 * ft_to_m) if (shape == "TRAPEZOIDAL" and g2 is not None) else 0.0
            z_avg = 1.0
            if g3 is not None and g4 is not None:
                z_avg = 0.5 * (abs(g3) + abs(g4))
            elif g3 is not None:
                z_avg = abs(g3)
            xsec_map[link_id] = {
                "section_type": "trapezoidal",
                "diameter_m": None,
                "width_m": b_m,
                "height_m": max(h_m, 0.2),
                "side_slope_z": z_avg,
            }
        else:
            xsec_map[link_id] = {
                "section_type": "circular",
                "diameter_m": max(g1 * ft_to_m, 0.30),
                "width_m": None,
                "height_m": None,
                "side_slope_z": 1.0,
            }

    # Pérdidas menores en [LOSSES] (si existen): Link Kentry Kexit Kavg
    loss_map: dict[str, float] = {}
    for tok in sections.get("LOSSES", []):
        if len(tok) >= 2:
            vals = [_parse_float(tok[i]) or 0.0 for i in range(1, min(4, len(tok)))]
            loss_map[tok[0]] = max(0.0, sum(vals))

    # Conductos ([CONDUITS]: Name FromNode ToNode Length Roughness InOffset OutOffset ...)
    conduits = sections.get("CONDUITS", [])
    if not conduits:
        raise ValueError(
            f"El archivo SWMM '{path.name}' no contiene tramos en la sección [CONDUITS]."
        )

    reaches: list[dict[str, Any]] = []
    for tok in conduits:
        if len(tok) < 5:
            continue
        cid = tok[0]
        from_n = tok[1]
        to_n = tok[2]
        length_m = (_parse_float(tok[3]) or 0.0) * ft_to_m
        manning_n = _parse_float(tok[4]) or 0.013
        in_off = (_parse_float(tok[5]) or 0.0) * ft_to_m if len(tok) > 5 else 0.0
        out_off = (_parse_float(tok[6]) or 0.0) * ft_to_m if len(tok) > 6 else 0.0

        if length_m <= 0.0:
            continue

        z_ini = (node_invert[from_n] + in_off) if from_n in node_invert else None
        z_fin = (node_invert[to_n] + out_off) if to_n in node_invert else None
        slope_mm = ((z_ini - z_fin) / length_m) if (z_ini is not None and z_fin is not None and z_ini > z_fin) else 0.0

        xs = xsec_map.get(cid, {
            "section_type": "circular",
            "diameter_m": 0.60,
            "width_m": None,
            "height_m": None,
            "side_slope_z": 1.0,
        })
        mat = "pvc" if manning_n <= 0.011 else ("box_concreto" if xs["section_type"] == "rectangular" else "concreto")
        k_mh = loss_map.get(cid, 0.35)

        reaches.append({
            "reach_id": cid,
            "from_node": from_n,
            "to_node": to_n,
            "length_m": length_m,
            "section_type": xs["section_type"],
            "diameter_m": xs["diameter_m"],
            "width_m": xs["width_m"],
            "height_m": xs["height_m"],
            "side_slope_z": xs["side_slope_z"],
            "z_start_m": z_ini,
            "z_end_m": z_fin,
            "slope_mm": slope_mm,
            "manning_n": manning_n,
            "material": mat,
            "fill_ratio": DEFAULT_FILL_RATIO,
            "k_manhole": k_mh,
            "t_entry_min": None,
        })

    if not reaches:
        raise ValueError(f"No se pudieron extraer conductos válidos de '{path.name}'.")
    return reaches


def extract_urban_line_geometry(
    polylines: list[list[tuple[float, float]]],
    dem_path: str | Path,
    *,
    invert_depth_m: float = 1.50,
    target_xy: Optional[tuple[float, float]] = None,
) -> dict[str, Any]:
    """
    Analiza una polilínea (o red de líneas) trazada por el usuario en QGIS en
    el CRS proyectado del MDE, muestrea las cotas de terreno del MDE y resta la
    profundidad media de batea (invert_depth_m) para estimar las cotas de batea
    reales (Z_batea = Z_DEM - h_batea), la longitud exacta y la pendiente.
    """
    clean_lines = [
        [(float(x), float(y)) for x, y in line]
        for line in (polylines or [])
        if len(line) >= 2
    ]
    if not clean_lines:
        raise ValueError("La capa vectorial de red pluvial no contiene geometrías de línea válidas.")

    from osgeo import gdal

    ds = gdal.Open(str(dem_path))
    if ds is None:
        raise FileNotFoundError(f"No se pudo abrir el MDE para muestrear batea: {dem_path}")
    gt = ds.GetGeoTransform()
    band = ds.GetRasterBand(1)
    nodata = band.GetNoDataValue()
    inv_gt = gdal.InvGeoTransform(gt)
    nx, ny = band.XSize, band.YSize

    def _sample_z(x: float, y: float) -> Optional[float]:
        px, py = gdal.ApplyGeoTransform(inv_gt, x, y)
        col = max(0, min(int(px), nx - 1))
        row = max(0, min(int(py), ny - 1))
        val = float(band.ReadAsArray(col, row, 1, 1)[0][0])
        if not math.isfinite(val) or (nodata is not None and val == nodata):
            return None
        return val

    # Si hay múltiples polilíneas, elegir la más larga (o concatenar si forman cadena simple)
    def _line_len(pts: list[tuple[float, float]]) -> float:
        return sum(
            math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
            for i in range(len(pts) - 1)
        )

    ordered: list[tuple[float, float]]
    if len(clean_lines) == 1:
        ordered = list(clean_lines[0])
    else:
        # Construir cadena conectada más larga o más cercana a target_xy
        # Enlazar extremos dentro de tolerancia de 5 m
        tol = 5.0
        used = [False] * len(clean_lines)
        # Iniciar desde el tramo más largo (o más cercano a target_xy)
        if target_xy is not None:
            def _dist_to_target(pts: list[tuple[float, float]]) -> float:
                return min(math.hypot(p[0] - target_xy[0], p[1] - target_xy[1]) for p in (pts[0], pts[-1]))
            seed_idx = min(range(len(clean_lines)), key=lambda i: _dist_to_target(clean_lines[i]))
        else:
            seed_idx = max(range(len(clean_lines)), key=lambda i: _line_len(clean_lines[i]))
        ordered = list(clean_lines[seed_idx])
        used[seed_idx] = True

        extended = True
        while extended:
            extended = False
            for idx, seg in enumerate(clean_lines):
                if used[idx]:
                    continue
                if math.hypot(seg[0][0] - ordered[-1][0], seg[0][1] - ordered[-1][1]) <= tol:
                    ordered.extend(seg[1:])
                    used[idx] = True
                    extended = True
                elif math.hypot(seg[-1][0] - ordered[-1][0], seg[-1][1] - ordered[-1][1]) <= tol:
                    ordered.extend(list(reversed(seg))[1:])
                    used[idx] = True
                    extended = True
                elif math.hypot(seg[-1][0] - ordered[0][0], seg[-1][1] - ordered[0][1]) <= tol:
                    ordered = list(seg[:-1]) + ordered
                    used[idx] = True
                    extended = True
                elif math.hypot(seg[0][0] - ordered[0][0], seg[0][1] - ordered[0][1]) <= tol:
                    ordered = list(reversed(seg))[:-1] + ordered
                    used[idx] = True
                    extended = True

    # Orientar de cabecera (mayor cota / más lejos de target_xy) -> descarga (menor cota / cerca de target_xy)
    z0 = _sample_z(ordered[0][0], ordered[0][1])
    z1 = _sample_z(ordered[-1][0], ordered[-1][1])
    if target_xy is not None:
        d0 = math.hypot(ordered[0][0] - target_xy[0], ordered[0][1] - target_xy[1])
        d1 = math.hypot(ordered[-1][0] - target_xy[0], ordered[-1][1] - target_xy[1])
        if d0 < d1:
            ordered.reverse()
            z0, z1 = z1, z0
    elif z0 is not None and z1 is not None and z0 < z1:
        ordered.reverse()
        z0, z1 = z1, z0

    # Densificar muestreo cada ~10 m para perfil fiel del MDE
    inv_depth = max(0.0, float(invert_depth_m))
    cum = 0.0
    surface_profile: list[tuple[float, float]] = []
    invert_profile: list[tuple[float, float]] = []
    for i in range(len(ordered) - 1):
        ax, ay = ordered[i]
        bx, by = ordered[i + 1]
        seg_l = math.hypot(bx - ax, by - ay)
        if seg_l <= 1e-6:
            continue
        steps = max(1, int(math.ceil(seg_l / 10.0)))
        for s_idx in range(steps):
            t = s_idx / steps
            px = ax + t * (bx - ax)
            py = ay + t * (by - ay)
            d_here = cum + t * seg_l
            z_s = _sample_z(px, py)
            if z_s is not None:
                surface_profile.append((round(d_here, 2), round(z_s, 3)))
                invert_profile.append((round(d_here, 2), round(z_s - inv_depth, 3)))
        cum += seg_l

    z_end_s = _sample_z(ordered[-1][0], ordered[-1][1])
    if z_end_s is not None:
        surface_profile.append((round(cum, 2), round(z_end_s, 3)))
        invert_profile.append((round(cum, 2), round(z_end_s - inv_depth, 3)))
    ds = None

    total_len_m = cum
    if total_len_m <= 0.0:
        raise ValueError("La geometría de la red pluvial tiene longitud nula.")

    z_surf_ini = surface_profile[0][1] if surface_profile else None
    z_surf_fin = surface_profile[-1][1] if surface_profile else None
    z_inv_ini = invert_profile[0][1] if invert_profile else None
    z_inv_fin = invert_profile[-1][1] if invert_profile else None
    slope_pct = (
        ((z_inv_ini - z_inv_fin) / total_len_m) * 100.0
        if (z_inv_ini is not None and z_inv_fin is not None and z_inv_ini > z_inv_fin)
        else None
    )

    return {
        "length_m": round(total_len_m, 2),
        "invert_depth_m": round(inv_depth, 2),
        "z_surface_start_m": z_surf_ini,
        "z_surface_end_m": z_surf_fin,
        "z_invert_start_m": z_inv_ini,
        "z_invert_end_m": z_inv_fin,
        "slope_pct": round(slope_pct, 3) if slope_pct is not None else None,
        "ordered_points": ordered,
        "invert_profile": invert_profile,
        "segments_count": len(clean_lines),
    }


def _subprofile_taylor_schwarz(profile: list[tuple[float, float]], n_reaches: int = 8) -> Optional[float]:
    """Pendiente equivalente Taylor-Schwarz (m/m) sobre un subtramo de perfil (dist_m, z_m)."""
    if len(profile) < 2:
        return None
    d0 = profile[0][0]
    d1 = profile[-1][0]
    total_l = d1 - d0
    if total_l <= 1e-3:
        return None

    def _z_at(dist: float) -> float:
        for i in range(len(profile) - 1):
            a_d, a_z = profile[i]
            b_d, b_z = profile[i + 1]
            if a_d <= dist <= b_d and b_d > a_d:
                return a_z + ((dist - a_d) / (b_d - a_d)) * (b_z - a_z)
        return profile[-1][1]

    k = max(2, min(int(n_reaches), len(profile) - 1))
    edges = [d0 + (i / k) * total_l for i in range(k + 1)]
    z_edges = [_z_at(d) for d in edges]
    # Envolvente no creciente
    z_mono = [z_edges[0]]
    for z in z_edges[1:]:
        z_mono.append(min(z_mono[-1], z))
    drop = z_mono[0] - z_mono[-1]
    if drop <= 0.0:
        return None

    min_s = max(1e-5, (drop / total_l) * 0.05)
    denom = 0.0
    for i in range(k):
        li = edges[i + 1] - edges[i]
        si = max((z_mono[i] - z_mono[i + 1]) / li, min_s)
        denom += li / math.sqrt(si)
    return (total_l / denom) ** 2 if denom > 0.0 else None


def split_main_channel_at_point(
    ordered_points: list[tuple[float, float]],
    dem_profile: list[tuple[float, float]],
    discharge_xy: tuple[float, float],
    *,
    combined_mode: str = "urban_to_channel",
    channel_method: str = "auto",
    channel_n: float = 0.030,
    channel_width_m: float = 2.0,
    channel_depth_m: float = 0.80,
    urban_length_m: float = 0.0,
) -> dict[str, Any]:
    """
    Divide el Cauce Principal D8 en el punto de descarga/transición (X, Y) para
    cuencas mixtas o combinadas (red pluvial + cauce receptor abierto):
      - Calcula longitudes y pendientes Taylor-Schwarz aguas arriba y aguas abajo.
      - Estima el tiempo de tránsito en el tramo de cauce abierto (Kirpich si
        L <= 1500 m, Témez si L > 1500 m, o Manning en canal abierto).
      - Detecta topología 'series_urban' vs. 'parallel_mixed' (cuando existe un
        cauce natural significativo antes del punto de descarga).
    """
    if len(ordered_points) < 2:
        raise ValueError("El cauce principal D8 no tiene suficientes vértices para dividirlo.")

    qx, qy = float(discharge_xy[0]), float(discharge_xy[1])
    cum_pts = [0.0]
    for i in range(1, len(ordered_points)):
        cum_pts.append(
            cum_pts[-1]
            + math.hypot(
                ordered_points[i][0] - ordered_points[i - 1][0],
                ordered_points[i][1] - ordered_points[i - 1][1],
            )
        )
    total_len_m = cum_pts[-1]
    if total_len_m <= 1e-3:
        raise ValueError("El cauce principal D8 tiene longitud nula.")

    # Proyectar punto (qx, qy) sobre la polilínea ordenada
    best_dist_sq = float("inf")
    best_s = 0.0
    best_xy = ordered_points[0]
    for i in range(len(ordered_points) - 1):
        ax, ay = ordered_points[i]
        bx, by = ordered_points[i + 1]
        vx, vy = bx - ax, by - ay
        seg2 = vx * vx + vy * vy
        t = 0.0 if seg2 <= 1e-12 else max(0.0, min(1.0, ((qx - ax) * vx + (qy - ay) * vy) / seg2))
        px = ax + t * vx
        py = ay + t * vy
        d2 = (qx - px) ** 2 + (qy - py) ** 2
        if d2 < best_dist_sq:
            best_dist_sq = d2
            best_s = cum_pts[i] + t * math.sqrt(seg2)
            best_xy = (px, py)

    snap_dist_m = math.sqrt(best_dist_sq)
    l_up_m = max(0.0, best_s)
    l_down_m = max(0.0, total_len_m - best_s)

    # Dividir perfil longitudinal (dist_m, elev_m) en best_s
    prof = sorted([(float(d), float(z)) for d, z in (dem_profile or [])], key=lambda p: p[0])
    z_split = None
    if len(prof) >= 2:
        z_split = prof[-1][1]
        for i in range(len(prof) - 1):
            d0, z0 = prof[i]
            d1, z1 = prof[i + 1]
            if d0 <= best_s <= d1 and d1 > d0:
                z_split = z0 + ((best_s - d0) / (d1 - d0)) * (z1 - z0)
                break
        if best_s <= prof[0][0]:
            z_split = prof[0][1]

    up_prof = [(d, z) for d, z in prof if d < best_s]
    if z_split is not None:
        up_prof.append((best_s, z_split))
    down_prof = [(best_s, z_split)] if z_split is not None else []
    down_prof.extend([(d, z) for d, z in prof if d > best_s])

    s_up_mm = _subprofile_taylor_schwarz(up_prof) if len(up_prof) >= 2 else None
    s_down_mm = _subprofile_taylor_schwarz(down_prof) if len(down_prof) >= 2 else None

    # Tramo de cauce abierto que transita en serie con la red pluvial
    if combined_mode == "channel_to_urban":
        active_l_m = l_up_m
        active_s_mm = s_up_mm or 0.01
    else:
        active_l_m = l_down_m
        active_s_mm = s_down_mm or 0.01

    warnings: list[str] = []
    if snap_dist_m > 150.0:
        warnings.append(
            f"El punto de descarga indicado está a {snap_dist_m:.0f} m del cauce principal D8 "
            "(se proyectó al punto más cercano sobre el cauce)."
        )

    # Calcular tiempo de tránsito en el tramo de cauce abierto
    method_req = _norm_key(channel_method) or "auto"
    if method_req == "manning":
        method_req = "manning_open"
    used_method = method_req
    t_channel_min = 0.0
    v_channel_ms = 0.0
    if active_l_m > 1.0:
        s_eff = max(float(active_s_mm), 1e-4)
        if method_req == "auto":
            used_method = "kirpich" if active_l_m <= 1500.0 else "temez"
        if used_method == "manning_open":
            reach_ch = solve_reach_hydraulics(
                reach_id="CAUCE_RECEPTOR",
                from_node="DESCARGA",
                to_node="SALIDA",
                length_m=active_l_m,
                slope_mm=s_eff,
                section_type="trapezoidal",
                width_m=max(0.5, float(channel_width_m)),
                height_m=max(0.3, float(channel_depth_m)),
                side_slope_z=1.5,
                manning_n=max(0.015, float(channel_n)),
                fill_ratio=0.80,
                k_manhole=0.0,
                material="canal_natural",
            )
            t_channel_min = float(reach_ch["travel_time_min"])
            v_channel_ms = float(reach_ch["velocity_ms"])
        elif used_method == "temez":
            l_km = active_l_m / 1000.0
            t_hr = 0.3 * ((l_km / (s_eff ** 0.25)) ** 0.76)
            t_channel_min = 60.0 * t_hr
            v_channel_ms = active_l_m / (60.0 * t_channel_min) if t_channel_min > 0 else 0.0
        else:
            # Kirpich sobre subtramo (válido <= 1500 m)
            t_channel_min = 0.0195 * (active_l_m ** 0.77) * (s_eff ** (-0.385))
            v_channel_ms = active_l_m / (60.0 * t_channel_min) if t_channel_min > 0 else 0.0
            if active_l_m > 1500.0:
                warnings.append(
                    f"El tramo de cauce abierto mide {active_l_m:.0f} m (> 1500 m): "
                    "Kirpich puede subestimar el tiempo de tránsito; se recomienda Témez o Manning."
                )

    # Candado físico de topología: Serie pura vs. Confluencia en paralelo (Cuenca mixta)
    is_parallel_mixed = (
        combined_mode == "urban_to_channel"
        and l_up_m > max(float(urban_length_m or 0.0), 1000.0)
    )
    topology = "parallel_mixed" if is_parallel_mixed else "series_urban"
    if is_parallel_mixed:
        warnings.append(
            f"Confluencia en paralelo detectada: existe un cauce natural significativo aguas arriba "
            f"del punto de descarga (L_arriba = {l_up_m:.0f} m vs. L_red = {urban_length_m:.0f} m). "
            "No apliques el Tc urbano corto al área total rural; usa el Hidrograma Compuesto Mixto "
            "(Urbano + Natural desagregado por CN) en el Paso 6."
        )

    method_labels = {
        "kirpich": "Kirpich (subtramo cauce ≤ 1.5 km)",
        "temez": "Témez (subtramo cauce > 1.5 km)",
        "manning_open": f"Manning canal abierto (n = {channel_n:.3f})",
    }

    return {
        "enabled": True,
        "combined_mode": combined_mode,
        "topology": topology,
        "discharge_x": round(best_xy[0], 3),
        "discharge_y": round(best_xy[1], 3),
        "snap_distance_m": round(snap_dist_m, 2),
        "z_discharge_m": round(z_split, 2) if z_split is not None else None,
        "length_upstream_m": round(l_up_m, 2),
        "length_downstream_m": round(l_down_m, 2),
        "active_channel_length_m": round(active_l_m, 2),
        "slope_upstream_ts_pct": round(s_up_mm * 100.0, 3) if s_up_mm is not None else None,
        "slope_downstream_ts_pct": round(s_down_mm * 100.0, 3) if s_down_mm is not None else None,
        "active_channel_slope_pct": round(active_s_mm * 100.0, 3),
        "channel_method_used": used_method,
        "channel_method_label": method_labels.get(used_method, used_method),
        "channel_travel_time_min": round(t_channel_min, 2),
        "channel_velocity_ms": round(v_channel_ms, 2),
        "warnings": warnings,
    }
