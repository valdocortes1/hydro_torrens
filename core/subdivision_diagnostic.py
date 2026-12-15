# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Diagnóstico Cuantitativo de Discretización / Subdivisión de Cuencas
 Archivo: core/subdivision_diagnostic.py
 Autor: Edison Osvaldo Olaya Cortes (HydroTorrens — PyQGIS 4 / Qt6)

 Evalúa de manera objetiva y auditable si una cuenca puede modelarse bajo el
 enfoque agregado (lumped: HU SCS / Snyder / Clark) o si requiere subdivisión
 en subcuencas con tránsito en cauces (esquema semi-distribuido estilo HEC-HMS).

 Criterios físicos implementados (literatura verificada):
   1. Escala espacial / límite de tormenta uniforme (USDA-NRCS NEH-630 / TR-20,
      WMO-168, USACE EM 1110-2-1417).
   2. No linealidad del Número de Curva — Error de Jensen (Grove et al., 1998;
      USDA-NRCS NEH-630 Cap. 10).
   3. Heterogeneidad espacial de precipitación y gradiente orográfico
      (Feldman / HEC-HMS Technical Reference Manual, 2000; Chow et al., 1988).
   4. Forma extrema (L/W, Kc) y bimodalidad de la función de ancho W(x)
      (USACE EM 1110-2-1417).
   5. Cambio de régimen de pendiente longitudinal montaña -> abanico/valle
      (almacenamiento en cauce y atenuación de onda).
   6. Contraste urbano-natural / impermeabilización concentrada.

 Incluye regla explícita de parsimonia contra la sobredivisión (Beven, 2012;
 USACE EM 1110-2-1417) y recordatorio de disparadores externos (embalses,
 puentes internos, estaciones de aforo).
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import math
from typing import Optional

from .clc_colors import normalize_clc_code


def _scs_direct_runoff_mm(p_mm: float, cn: float, ia_ratio: float = 0.20) -> float:
    """Lámina de escorrentía directa SCS-CN Q(P, CN) [mm] (NRCS NEH-630 Cap. 10)."""
    cn_c = max(20.0, min(99.5, float(cn)))
    s_mm = (25400.0 / cn_c) - 254.0
    ia = max(0.0, float(ia_ratio)) * s_mm
    if p_mm <= ia:
        return 0.0
    denom = (p_mm - ia) + s_mm
    if denom <= 1e-9:
        return 0.0
    return float(((p_mm - ia) ** 2) / denom)


def _compute_cn_jensen_metrics(
    land_cover_stats: Optional[list[dict]],
    cn_summary: Optional[dict],
    p_ref_mm: float,
) -> dict:
    """
    Calcula la desviación estándar espacial σ_CN, el rango ΔCN y el sesgo de
    desigualdad de Jensen entre escorrentía distribuida por clase CLC y
    escorrentía con CN compuesto ponderado (Grove et al., 1998):
        Q_dist = Σ w_i * Q(P, CN_i)  >=  Q(P, Σ w_i * CN_i) = Q_comp
    """
    stats = land_cover_stats or []
    valid_pairs: list[tuple[float, float]] = []
    for item in stats:
        cn_v = item.get("cn")
        a_v = item.get("area_km2")
        if cn_v is not None and a_v is not None and float(a_v) > 0.0:
            valid_pairs.append((float(a_v), float(cn_v)))

    if len(valid_pairs) < 2:
        cn_single = (cn_summary or {}).get("cn_amc2")
        return {
            "available": cn_single is not None,
            "cn_mean": float(cn_single) if cn_single is not None else None,
            "sigma_cn": 0.0,
            "delta_cn": 0.0,
            "q_composite_mm": _scs_direct_runoff_mm(p_ref_mm, float(cn_single)) if cn_single else None,
            "q_distributed_mm": _scs_direct_runoff_mm(p_ref_mm, float(cn_single)) if cn_single else None,
            "jensen_bias_pct": 0.0,
            "p_ref_mm": float(p_ref_mm),
        }

    tot_a = sum(a for a, _ in valid_pairs)
    weights = [a / tot_a for a, _ in valid_pairs]
    cns = [c for _, c in valid_pairs]
    cn_mean = sum(w * c for w, c in zip(weights, cns))
    var_cn = sum(w * ((c - cn_mean) ** 2) for w, c in zip(weights, cns))
    sigma_cn = math.sqrt(max(0.0, var_cn))
    delta_cn = max(cns) - min(cns)

    q_comp = _scs_direct_runoff_mm(p_ref_mm, cn_mean)
    q_dist = sum(w * _scs_direct_runoff_mm(p_ref_mm, c) for w, c in zip(weights, cns))
    if q_comp > 0.5:
        bias_pct = max(0.0, ((q_dist - q_comp) / q_comp) * 100.0)
    elif q_dist > 0.5:
        # El CN compuesto predice ~0 mm mientras las zonas impermeables sí generan escorrentía
        bias_pct = 100.0
    else:
        bias_pct = 0.0

    return {
        "available": True,
        "cn_mean": round(cn_mean, 2),
        "sigma_cn": round(sigma_cn, 2),
        "delta_cn": round(delta_cn, 1),
        "q_composite_mm": round(q_comp, 2),
        "q_distributed_mm": round(q_dist, 2),
        "jensen_bias_pct": round(bias_pct, 1),
        "p_ref_mm": round(float(p_ref_mm), 1),
    }


def _detect_width_function_bimodality(morpho_payload: Optional[dict]) -> tuple[bool, int]:
    """
    Detecta si la función de ancho W(x) del Paso 4 presenta estructura
    multimodal clara (≥ 2 picos separados por un valle < 75 % del pico menor).
    """
    wf = (morpho_payload or {}).get("width_function") or {}
    raw_vals: list[float] = []
    if isinstance(wf, dict):
        counts = wf.get("counts") or wf.get("area_km2") or wf.get("values") or []
        if counts and isinstance(counts, list):
            if isinstance(counts[0], dict):
                raw_vals = [float(c.get("area_km2") or c.get("count") or c.get("value") or 0.0) for c in counts]
            else:
                raw_vals = [float(v) for v in counts]
        elif isinstance(wf.get("bins"), list) and wf["bins"]:
            raw_vals = [float(b.get("area_km2") or b.get("count") or b.get("fraction") or 0.0) for b in wf["bins"] if isinstance(b, dict)]
    elif isinstance(wf, list) and wf:
        if isinstance(wf[0], dict):
            raw_vals = [float(b.get("area_km2") or b.get("count") or b.get("fraction") or 0.0) for b in wf]
        elif isinstance(wf[0], (list, tuple)) and len(wf[0]) >= 2:
            raw_vals = [float(b[1]) for b in wf]

    if len(raw_vals) < 6:
        return False, 1

    # Suavizado ligero de 3 puntos para evitar falsos picos por ruido de discretización
    n = len(raw_vals)
    smooth = []
    for i in range(n):
        lo = max(0, i - 1)
        hi = min(n, i + 2)
        smooth.append(sum(raw_vals[lo:hi]) / (hi - lo))

    max_v = max(smooth)
    if max_v <= 0.0:
        return False, 1

    peaks: list[int] = []
    for i in range(1, n - 1):
        if smooth[i] >= smooth[i - 1] and smooth[i] > smooth[i + 1] and smooth[i] >= 0.35 * max_v:
            peaks.append(i)

    if len(peaks) < 2:
        return False, max(1, len(peaks))

    # Confirmar al menos un par de picos separados por >= 20% del eje y valle < 75% del pico menor
    min_sep = max(2, int(0.20 * n))
    distinct_peaks = [peaks[0]]
    for p_idx in peaks[1:]:
        prev = distinct_peaks[-1]
        if p_idx - prev < min_sep:
            if smooth[p_idx] > smooth[prev]:
                distinct_peaks[-1] = p_idx
            continue
        valley = min(smooth[prev:p_idx + 1])
        smaller_pk = min(smooth[prev], smooth[p_idx])
        if valley <= 0.75 * smaller_pk:
            distinct_peaks.append(p_idx)
        elif smooth[p_idx] > smooth[prev]:
            distinct_peaks[-1] = p_idx

    return len(distinct_peaks) >= 2, len(distinct_peaks)


def _compute_channel_slope_contrast(morpho_payload: Optional[dict]) -> dict:
    """
    Compara la pendiente del tercio superior del cauce principal frente al
    tercio inferior usando el perfil longitudinal del Paso 4.
    """
    mp = morpho_payload or {}
    mc = mp.get("main_channel") or {}
    prof = mp.get("longitudinal_profile") or mc.get("longitudinal_profile") or []
    pts: list[tuple[float, float]] = []
    for item in prof:
        if isinstance(item, dict):
            d = item.get("dist_km") if item.get("dist_km") is not None else item.get("distance_km")
            z = item.get("elev_m") if item.get("elev_m") is not None else item.get("elevation_m")
            if d is not None and z is not None:
                pts.append((float(d), float(z)))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            pts.append((float(item[0]), float(item[1])))

    if len(pts) < 6:
        return {"available": False, "s_upper_pct": None, "s_lower_pct": None, "ratio": None}

    pts.sort(key=lambda t: t[0])
    # MorphometricCalculator almacena main_channel['longitudinal_profile'] en metros;
    # normalizar a km si el rango de abscisas viene en metros.
    len_km_hint = float(mc.get("length_km") or 0.0)
    span_raw = pts[-1][0] - pts[0][0]
    if (len_km_hint > 0.0 and span_raw > 50.0 * len_km_hint) or (len_km_hint <= 0.0 and span_raw > 500.0):
        pts = [(d / 1000.0, z) for d, z in pts]
    # Determinar cuál extremo es cabecera (mayor elevación) y cuál es salida
    if pts[0][1] < pts[-1][1]:
        # Ordenado de salida (0) hacia cabecera (L): invertir para [cabecera -> salida]
        max_d = pts[-1][0]
        pts = [(max_d - d, z) for d, z in reversed(pts)]

    total_len_km = pts[-1][0] - pts[0][0]
    if total_len_km <= 0.1:
        return {"available": False, "s_upper_pct": None, "s_lower_pct": None, "ratio": None}

    d_1 = pts[0][0] + total_len_km / 3.0
    d_2 = pts[0][0] + 2.0 * total_len_km / 3.0

    def _interp_z(target_d: float) -> float:
        for i in range(len(pts) - 1):
            d0, z0 = pts[i]
            d1, z1 = pts[i + 1]
            if d0 <= target_d <= d1 and (d1 - d0) > 1e-9:
                t = (target_d - d0) / (d1 - d0)
                return z0 + t * (z1 - z0)
        return pts[-1][1]

    z_head = pts[0][1]
    z_1 = _interp_z(d_1)
    z_2 = _interp_z(d_2)
    z_out = pts[-1][1]
    seg_m = (total_len_km / 3.0) * 1000.0

    s_upper_pct = max(0.01, ((z_head - z_1) / seg_m) * 100.0)
    s_lower_pct = max(0.01, ((z_2 - z_out) / seg_m) * 100.0)
    ratio = s_upper_pct / s_lower_pct
    return {
        "available": True,
        "s_upper_pct": round(s_upper_pct, 2),
        "s_lower_pct": round(s_lower_pct, 2),
        "ratio": round(ratio, 2),
    }


def _compute_precipitation_cv(freq_payload: Optional[dict]) -> dict:
    """Calcula el CV (%) de P24h (Tr = 10 años) entre las estaciones activas del Paso 5."""
    freq = freq_payload or {}
    st_afh = freq.get("station_afh") or freq.get("stations_afh") or {}
    p10_vals: list[float] = []
    if isinstance(st_afh, dict):
        for _, info in st_afh.items():
            if not isinstance(info, dict):
                continue
            qmap = info.get("quantiles_mm") or info.get("quantiles") or {}
            v10 = qmap.get("10") if isinstance(qmap, dict) else None
            if v10 is None and isinstance(qmap, dict):
                v10 = qmap.get(10)
            if v10 is not None and float(v10) > 0.0:
                p10_vals.append(float(v10))

    if len(p10_vals) < 2:
        return {"station_count": len(p10_vals), "cv_pct": None, "p10_min": None, "p10_max": None}

    mean_p = sum(p10_vals) / len(p10_vals)
    std_p = math.sqrt(sum((x - mean_p) ** 2 for x in p10_vals) / len(p10_vals))
    cv_pct = (std_p / mean_p * 100.0) if mean_p > 1e-6 else 0.0
    return {
        "station_count": len(p10_vals),
        "cv_pct": round(cv_pct, 1),
        "p10_min": round(min(p10_vals), 1),
        "p10_max": round(max(p10_vals), 1),
    }


class SubdivisionDiagnosticEngine:
    """Motor de diagnóstico cuantitativo para decidir modelación agregada vs. semi-distribuida."""

    @classmethod
    def evaluate(
        cls,
        *,
        area_km2: Optional[float],
        morpho_payload: Optional[dict] = None,
        land_cover_payload: Optional[dict] = None,
        cn_summary: Optional[dict] = None,
        freq_payload: Optional[dict] = None,
        p10_24h_mm: Optional[float] = None,
    ) -> dict:
        """
        Evalúa los 6 criterios hidrológicos cuantitativos y entrega un dictamen
        estructurado con semáforo, puntaje, métricas y sugerencia parsimoniosa
        del número de subcuencas.
        """
        area = float(area_km2 or 0.0)
        morph = morpho_payload or {}
        lc = land_cover_payload or {}
        lc_stats = lc.get("stats") or []
        cn_s = cn_summary or lc.get("cn_summary") or {}
        freq = freq_payload or {}

        if p10_24h_mm is None:
            p10_raw = (freq.get("basin_quantiles_24h_mm") or {}).get("10")
            p_ref = float(p10_raw) if p10_raw is not None and float(p10_raw) > 5.0 else 80.0
        else:
            p_ref = max(10.0, float(p10_24h_mm))

        criteria: list[dict] = []

        # --- Criterio 1: Escala espacial (límite de tormenta uniforme) ---
        if area <= 0.0:
            c1_st = "OK"
            c1_met = "A = —"
            c1_det = "Sin área delimitada disponible para evaluar escala espacial."
        elif area > 50.0:
            c1_st = "SUBDIVIDIR"
            c1_met = f"A = {area:.2f} km² (> 50 km²)"
            c1_det = (
                "Supera el límite práctico de cuenca agregada NRCS TR-20 (≈ 51.8 km²) y de tormenta "
                "uniforme convectiva (WMO-168); se requiere dividir en subcuencas con tránsito en cauce."
            )
        elif area > 25.0:
            c1_st = "REVISAR"
            c1_met = f"A = {area:.2f} km² (25–50 km²)"
            c1_det = (
                "Zona de transición para tormentas convectivas andinas; evaluar subdivisión si además "
                "existen gradientes de lluvia o tributarios mayores."
            )
        else:
            c1_st = "OK"
            c1_met = f"A = {area:.2f} km² (≤ 25 km²)"
            c1_det = (
                "Escala compatible con hipótesis de lluvia espacialmente uniforme (modelo agregado válido)."
            )
        criteria.append({
            "id": "area_scale",
            "title": "1. Escala espacial (tormenta uniforme)",
            "status": c1_st,
            "metric": c1_met,
            "detail": c1_det,
            "reference": "USDA-NRCS NEH-630 / TR-20; WMO-168",
        })

        # --- Criterio 2: No linealidad del CN (Error de Jensen) ---
        jensen = _compute_cn_jensen_metrics(lc_stats, cn_s, p_ref)
        if not jensen["available"]:
            c2_st = "OK"
            c2_met = "Sin CN del Paso 3"
            c2_det = "Ejecuta el Paso 3 con cálculo de CN para evaluar la no linealidad de escorrentía."
        else:
            jb = float(jensen["jensen_bias_pct"])
            sig = float(jensen["sigma_cn"])
            dcn = float(jensen["delta_cn"])
            c2_met = f"Sesgo Jensen = +{jb:.1f}% | σ_CN = {sig:.1f} | ΔCN = {dcn:.0f}"
            if jb >= 12.0 or sig >= 12.0:
                c2_st = "SUBDIVIDIR"
                c2_det = (
                    f"Fuerte heterogeneidad de suelos/coberturas: para P10 = {p_ref:.0f} mm, el CN compuesto "
                    f"subestima la escorrentía directa en {jb:.1f}% (Q_comp = {jensen['q_composite_mm']:.1f} mm vs. "
                    f"Q_dist = {jensen['q_distributed_mm']:.1f} mm; Grove et al., 1998)."
                )
            elif jb >= 5.0 or sig >= 8.0 or dcn >= 25.0:
                c2_st = "REVISAR"
                c2_det = (
                    f"Heterogeneidad moderada de CN (sesgo Jensen +{jb:.1f}% para P10 = {p_ref:.0f} mm); "
                    "conviene revisar si las coberturas contrastantes se agrupan en zonas diferenciables."
                )
            else:
                c2_st = "OK"
                c2_det = (
                    f"CN espacialmente homogéneo (σ_CN = {sig:.1f}, sesgo Jensen +{jb:.1f}% < 5%): "
                    "el CN compuesto no introduce sesgo apreciable."
                )
        criteria.append({
            "id": "cn_jensen",
            "title": "2. Heterogeneidad CN (sesgo de Jensen)",
            "status": c2_st,
            "metric": c2_met,
            "detail": c2_det,
            "reference": "Grove et al. (1998); NRCS NEH-630 Cap. 10",
        })

        # --- Criterio 3: Precipitación espacial y gradiente orográfico ---
        rel = morph.get("relief") or {}
        dz = rel.get("relief_h_m")
        if dz is None and rel.get("max_elev_m") is not None and rel.get("min_elev_m") is not None:
            dz = float(rel["max_elev_m"]) - float(rel["min_elev_m"])
        dz_val = float(dz) if dz is not None else None
        pcv = _compute_precipitation_cv(freq)
        cv_p = pcv.get("cv_pct")

        parts_m3 = []
        if dz_val is not None:
            parts_m3.append(f"ΔZ = {dz_val:.0f} m")
        if cv_p is not None:
            parts_m3.append(f"CV(P10) = {cv_p:.1f}% ({pcv['station_count']} est.)")
        c3_met = " | ".join(parts_m3) if parts_m3 else "Sin datos altitudinales / multi-estación"

        if (cv_p is not None and cv_p >= 20.0) or (dz_val is not None and dz_val >= 1500.0):
            c3_st = "SUBDIVIDIR"
            c3_det = (
                "Fuerte gradiente orográfico o variabilidad pluviométrica entre estaciones: "
                "promediar un hietograma único oculta diferencias entre cuenca alta y baja."
            )
        elif (cv_p is not None and cv_p >= 12.0) or (dz_val is not None and dz_val >= 900.0):
            c3_st = "REVISAR"
            c3_det = (
                "Desnivel altitudinal o contraste de lluvia moderado; si existen pisos térmicos "
                "con regímenes de lluvia distintos, considerar separar cuenca alta y baja."
            )
        else:
            c3_st = "OK"
            c3_det = "Gradiente altitudinal y distribución espacial de precipitación compatibles con hietograma único."
        criteria.append({
            "id": "precip_orography",
            "title": "3. Lluvia espacial y gradiente orográfico",
            "status": c3_st,
            "metric": c3_met,
            "detail": c3_det,
            "reference": "USACE HEC-HMS TRM (2000); Chow et al. (1988)",
        })

        # --- Criterio 4: Forma extrema y bimodalidad de W(x) ---
        shp = morph.get("shape") or {}
        bas = morph.get("basic") or {}
        kc = shp.get("gravelius_kc")
        ff = shp.get("form_factor_ff")
        l_ax = bas.get("axial_length_km") or bas.get("main_channel_length_km")
        lw_ratio = (float(l_ax) ** 2 / area) if (l_ax and area > 0.0) else (1.0 / float(ff) if (ff and float(ff) > 0.0) else None)
        is_bimodal, n_peaks = _detect_width_function_bimodality(morph)

        parts_m4 = []
        if lw_ratio is not None:
            parts_m4.append(f"L/W = {lw_ratio:.2f}")
        if kc is not None:
            parts_m4.append(f"Kc = {float(kc):.2f}")
        parts_m4.append(f"W(x): {'bimodal' if is_bimodal else 'unimodal'} ({n_peaks} pico{'s' if n_peaks != 1 else ''})")
        c4_met = " | ".join(parts_m4)

        if (lw_ratio is not None and lw_ratio >= 4.0) or (kc is not None and float(kc) >= 1.75) or (is_bimodal and area > 10.0):
            c4_st = "SUBDIVIDIR"
            c4_det = (
                "Cuenca muy alargada (L/W ≥ 4:1) o función de ancho bimodal: un único hidrograma unitario "
                "suaviza la traslación de onda y el desfase entre tributarios principales."
            )
        elif (lw_ratio is not None and lw_ratio >= 3.0) or (kc is not None and float(kc) >= 1.50) or is_bimodal:
            c4_st = "REVISAR"
            c4_det = (
                "Geometría moderadamente alargada o con múltiples lóbulos; el HU de Clark con histograma "
                "real del MDE mitiga parcialmente la forma en cuencas pequeñas (< 15 km²)."
            )
        else:
            c4_st = "OK"
            c4_det = "Morfología compacta/intermedia con función de ancho unimodal adecuada para HU agregado."
        criteria.append({
            "id": "shape_bimodality",
            "title": "4. Forma (L/W, Kc) y función de ancho W(x)",
            "status": c4_st,
            "metric": c4_met,
            "detail": c4_det,
            "reference": "USACE EM 1110-2-1417; Feldman (2000)",
        })

        # --- Criterio 5: Contraste de pendiente montaña -> valle ---
        sc = _compute_channel_slope_contrast(morph)
        if not sc["available"]:
            c5_st = "OK"
            c5_met = "Perfil longitudinal no disponible"
            c5_det = "Ejecuta el Paso 4 (Morfometría) para analizar el cambio de pendiente del cauce principal."
        else:
            su = float(sc["s_upper_pct"])
            sl = float(sc["s_lower_pct"])
            rat = float(sc["ratio"])
            c5_met = f"S_alta = {su:.1f}% vs. S_baja = {sl:.1f}% (razón {rat:.1f}×)"
            if su >= 8.0 and sl <= 2.0 and rat >= 4.0 and area > 5.0:
                c5_st = "SUBDIVIDIR"
                c5_det = (
                    "Transición abrupta de régimen torrencial de montaña a abanico/planicie aluvial: "
                    "se recomienda separar la subcuenca alta y transitar el tramo bajo por Muskingum-Cunge."
                )
            elif rat >= 3.0 and sl <= 3.0 and area > 5.0:
                c5_st = "REVISAR"
                c5_det = (
                    "Cambio moderado de pendiente a lo largo del cauce principal; evaluar si existe "
                    "laminación en valle en el tercio inferior."
                )
            else:
                c5_st = "OK"
                c5_det = "Perfil longitudinal sin quiebre abrupto montaña–planicie que exija tránsito separado."
        criteria.append({
            "id": "slope_regime",
            "title": "5. Cambio de régimen de pendiente del cauce",
            "status": c5_st,
            "metric": c5_met,
            "detail": c5_det,
            "reference": "USACE EM 1110-2-1417; Chow et al. (1988)",
        })

        # --- Criterio 6: Contraste urbano-natural ---
        split = cn_s.get("urban_natural_split") or {}
        pct_urb = split.get("pct_urban")
        if pct_urb is None and lc_stats:
            pct_urb = sum(
                float(s.get("percent", 0.0) or 0.0)
                for s in lc_stats
                if normalize_clc_code(str(s.get("code", ""))).startswith(("1.1", "1.2"))
            )
        pct_urb_val = float(pct_urb or 0.0)
        cn_u = split.get("cn_urban_amc2")
        cn_n = split.get("cn_natural_amc2")
        dcn_un = (float(cn_u) - float(cn_n)) if (cn_u is not None and cn_n is not None) else 0.0

        c6_met = (
            f"Urbano = {pct_urb_val:.1f}%"
            + (f" (CN_urb={float(cn_u):.0f} vs. CN_nat={float(cn_n):.0f})" if (cn_u is not None and cn_n is not None) else "")
        )
        if 15.0 <= pct_urb_val <= 85.0 and (dcn_un >= 15.0 or cn_u is None):
            if area > 15.0:
                c6_st = "SUBDIVIDIR"
                c6_det = (
                    "Cuenca mixta urbano–rural extensa (> 15 km²): aislar el núcleo urbano en subcuenca propia "
                    "evita diluir el pico rápido urbano dentro del hidrograma rural."
                )
            else:
                c6_st = "REVISAR"
                c6_det = (
                    "Cuenca mixta urbano–natural: puedes modelarla directamente con el Hidrograma Compuesto Mixto "
                    "(Urbano + Natural) del Paso 6 o subdividir si existen múltiples descargas pluviales independientes."
                )
        else:
            c6_st = "OK"
            c6_det = (
                "Cobertura predominantemente homogénea (rural o completamente urbana) sin contraste mixto crítico."
            )
        criteria.append({
            "id": "urban_concentration",
            "title": "6. Contraste urbano–natural",
            "status": c6_st,
            "metric": c6_met,
            "detail": c6_det,
            "reference": "USDA-NRCS NEH-630; RAS Res. 0330/2017",
        })

        # --- Dictamen global + regla de parsimonia ---
        n_sub = sum(1 for c in criteria if c["status"] == "SUBDIVIDIR")
        n_rev = sum(1 for c in criteria if c["status"] == "REVISAR")
        n_ok = sum(1 for c in criteria if c["status"] == "OK")
        score = 2 * n_sub + n_rev  # escala 0..12

        if n_sub >= 2:
            verdict_code = "SUBDIVISION_FUERTE"
            verdict_label = "Subdivisión fuertemente recomendada (Modo Semi-distribuido)"
            suggested_range = "3 a 7 subcuencas"
            summary_text = (
                f"Se activaron {n_sub} criterios críticos de discretización (puntaje {score}/12). "
                "El modelo agregado puede distorsionar el volumen (sesgo de Jensen) o el tiempo/magnitud "
                "del pico por heterogeneidad espacial y tránsito en cauce. Se recomienda dividir en "
                f"{suggested_range} físicamente justificadas (evitando sobredividir > 10 sin aforos ni "
                "secciones transversales levantadas)."
            )
        elif n_sub == 1 or n_rev >= 2:
            verdict_code = "SUBDIVISION_RECOMENDADA"
            verdict_label = "Subdivisión recomendada — evaluar según criterio del ingeniero"
            suggested_range = "2 a 5 subcuencas"
            summary_text = (
                f"Se detectaron {n_sub} criterio(s) crítico(s) y {n_rev} en alerta (puntaje {score}/12). "
                "Puedes continuar en modo agregado usando HU de Clark (curva tiempo–área real del MDE) "
                "o Hidrograma Compuesto Mixto si es contraste urbano, o subdividir en "
                f"{suggested_range} si el proyecto requiere caudales en confluencias internas."
            )
        else:
            verdict_code = "AGREGADO_ADECUADO"
            verdict_label = "Modelo agregado adecuado (No requiere subdividir)"
            suggested_range = "1 cuenca (agregada)"
            summary_text = (
                f"Los indicadores físicos cumplen las hipótesis de cuenca agregada ({n_ok}/6 en verde, "
                f"puntaje {score}/12). Subdividir sin calibración hidrométrica añadiría incertidumbre "
                "paramétrica de tránsito sin mejora física real (Beven, 2012; USACE EM 1110-2-1417)."
            )

        manual_triggers = [
            "Presencia de embalses, lagunas de laminación/detención, obras viales con remanso o trasvases internos (exige nodo de almacenamiento Modified Puls).",
            "Puntos internos obligatorios de diseño (puentes, tramos 2D HEC-RAS/Iber con múltiples afluentes) o estaciones limnimétricas internas para calibración (NSE / KGE).",
        ]

        return {
            "enabled": area > 0.0,
            "verdict_code": verdict_code,
            "verdict_label": verdict_label,
            "score": score,
            "max_score": 12,
            "counts": {"subdivide": n_sub, "review": n_rev, "ok": n_ok},
            "suggested_subbasins": suggested_range,
            "summary_text": summary_text,
            "jensen_metrics": jensen,
            "slope_contrast": sc,
            "precip_cv": pcv,
            "criteria": criteria,
            "manual_triggers": manual_triggers,
        }
