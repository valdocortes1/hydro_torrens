# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Motor de Hidrogramas Unitarios Sintéticos y Recomendación Morfológica
 Archivo: core/unit_hydrographs.py
 Autor: Edison Osvaldo Olaya Cortes (HydroTorrens — PyQGIS 4 / Qt6)

 Implementa modelos lluvia–escorrentía agregados de evento con conservación
 exacta de masa en unidades SI:
   1. Hietograma de diseño por Bloques Alternos (Chow, Maidment & Mays, 1988).
   2. Lluvia efectiva SCS-CN (USDA-NRCS NEH-630 Cap. 10) con AMC-I/II/III y
      abstracción inicial configurable (Ia = λ·S, λ = 0.20 o 0.05).
   3. Hidrograma Unitario Sintético SCS / NRCS (NEH-630 Cap. 16, formulación
      Gamma exacta con Factor de Tasa Pico PRF adaptativo: 600 / 484 / 284).
   4. Hidrograma Unitario Sintético de Snyder (1938) / USACE usando Lc y Lca.
   5. Hidrograma Unitario Instantáneo de Clark (1945 / HEC-HMS) empleando el
      histograma real distancia–área derivado del MDE (fallback a curva
      tiempo–área sintética estándar HEC-HMS) + tránsito por embalse lineal R.
   6. Motor determinista de recomendación hidrológica basado en morfometría
      (A, Ff, Kc, S_cuenca, S_TS, HI, Lca/Lc).
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import math
from typing import Optional

import numpy as np

from .frequency_analysis import RETURN_PERIODS


def evaluate_idf_intensity(idf_curve: dict, duration_min: float, tr: int) -> float:
    """
    Evalúa la intensidad i(d, Tr) [mm/h] desde un objeto IDF de HydroTorrens
    (Campos/Bell o INVIAS) mediante interpolación log–log sobre la matriz
    tabulada (exacta dentro de 5–1440 min) con continuación potencial K·Tr^m / t^n
    para duraciones mayores.
    """
    d = max(1.0, float(duration_min))
    tr_s = str(int(tr))
    imat = (idf_curve or {}).get("intensities_mm_h") or {}
    if imat:
        durs = sorted(
            float(k) for k in imat.keys()
            if tr_s in (imat.get(k) or {})
        )
        if len(durs) >= 2 and durs[0] <= d <= durs[-1]:
            vals = [max(1e-6, float(imat[str(int(x)) if str(int(x)) in imat else str(x)][tr_s])) for x in durs]
            log_d = np.log(np.asarray(durs, dtype=float))
            log_i = np.log(np.asarray(vals, dtype=float))
            return float(math.exp(float(np.interp(math.log(d), log_d, log_i))))
    pw = (idf_curve or {}).get("power_law") or {}
    if pw.get("K") and pw.get("m") is not None and pw.get("n") is not None:
        return float((float(pw["K"]) * (float(tr) ** float(pw["m"]))) / (d ** float(pw["n"])))
    raise ValueError("Curva IDF inválida: no contiene matriz ni ecuación potencial.")


AMC_OPTIONS: tuple[tuple[str, str], ...] = (
    ("AMC-I", "AMC-I — Condición seca (antecedente bajo)"),
    ("AMC-II", "AMC-II — Condición normal / media (estándar NRCS)"),
    ("AMC-III", "AMC-III — Condición húmeda / saturada (conservadora)"),
)

PRF_PRESETS: tuple[tuple[int, str], ...] = (
    (284, "284 — Delmarva / planicie / muy alargada (baja tasa pico)"),
    (484, "484 — Estándar USDA-NRCS (relieve y forma intermedios)"),
    (600, "600 — Empinada / compacta / urbana (picos súbitos)"),
)


def adjust_cn_for_amc(cn_amc2: float, amc: str = "AMC-II") -> float:
    """Ajusta CN(AMC-II) a AMC-I o AMC-III (Chow, Maidment & Mays, 1988)."""
    cn = max(30.0, min(99.0, float(cn_amc2)))
    code = str(amc or "AMC-II").upper().strip()
    if code == "AMC-I":
        val = (4.2 * cn) / (10.0 - 0.058 * cn)
    elif code == "AMC-III":
        val = (23.0 * cn) / (10.0 + 0.13 * cn)
    else:
        val = cn
    return max(20.0, min(99.5, float(val)))


def _gamma_shape_from_prf(prf: float) -> float:
    """
    Mapea el Factor de Tasa Pico (PRF, unidades imperiales NRCS NEH-630 Cap. 16)
    al parámetro de forma m de la función Gamma adimensional:
        q/qp = (t/Tp)^m * exp(m * (1 - t/Tp))
    Valores exactos de referencia NRCS NEH-630 Cap. 16 (Tabla 16-3):
      PRF = 200 -> m = 0.85 | PRF = 284 -> m = 1.65 | PRF = 484 -> m = 3.77
      PRF = 600 -> m = 5.56
    """
    prfs = np.array([150.0, 200.0, 250.0, 284.0, 350.0, 400.0, 484.0, 550.0, 600.0, 650.0])
    ms = np.array([0.48, 0.85, 1.30, 1.65, 2.35, 2.90, 3.77, 4.78, 5.56, 6.45])
    return float(np.interp(max(150.0, min(650.0, float(prf))), prfs, ms))


def _solve_gamma_shape_for_peak_volume(tp_hr: float, qp_m3s_per_mm: float, area_km2: float) -> float:
    """
    Encuentra el parámetro de forma m > 0.25 de la función Gamma tal que el
    hidrograma unitario con tiempo al pico tp_hr y caudal pico qp_m3s_per_mm
    conserve exactamente el volumen de 1 mm sobre area_km2 (V = 1000 * A m³).
    """
    # Integral analítica de t^m * exp(m*(1 - t/Tp)) * Tp^-m sobre [0, inf):
    # I(m) = Tp * Gamma(m + 1) / (m^(m + 1) * exp(-m))
    # Volumen unitario = qp * I(m) * 3600 = 1000 * A  =>  I(m)/Tp = (1000 * A) / (3600 * qp * Tp)
    target_ratio = (1000.0 * float(area_km2)) / max(3600.0 * float(qp_m3s_per_mm) * float(tp_hr), 1e-9)

    def _ratio(m_val: float) -> float:
        # log(Gamma(m+1) / (m^(m+1) * e^-m)) = lgamma(m+1) - (m+1)*log(m) + m
        return math.exp(math.lgamma(m_val + 1.0) - (m_val + 1.0) * math.log(m_val) + m_val)

    # _ratio(m) es estrictamente decreciente con m
    lo, hi = 0.25, 14.0
    if target_ratio >= _ratio(lo):
        return lo
    if target_ratio <= _ratio(hi):
        return hi
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        if _ratio(mid) > target_ratio:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def recommend_runoff_methods(
    area_km2: float,
    morpho_payload: Optional[dict] = None,
    has_cn: bool = True,
    cn_amc2: Optional[float] = None,
) -> dict:
    """
    Motor determinista de recomendación hidrológica basado en las características
    morfológicas de la cuenca (área A, forma Ff/Kc/Re, relieve HI/S_cuenca,
    contraste S_ladera/S_cauce y posición del centroide Lca/Lc).

    Retorna:
      - regime_label: clasificación morfo-hidrológica de la cuenca
      - primary_method: clave del método #1 recomendado
      - suggested_params: prf, ct, cp, clark_r_ratio, clark_r_min
      - methods: dict[method_key] -> {name, status, badge, priority, reason}
      - summary_text: explicación ejecutiva determinista
    """
    a = max(0.001, float(area_km2))
    morph = morpho_payload or {}
    shape = morph.get("shape") or {}
    relief = morph.get("relief") or {}
    mc = morph.get("main_channel") or {}
    tc_sum = (morph.get("time_of_concentration") or {}).get("summary") or {}

    ff = shape.get("form_factor_ff")
    kc = shape.get("compactness_kc")
    re_v = shape.get("elongation_ratio_re")
    s_basin = relief.get("mean_slope_percent")
    hi = relief.get("hypsometric_integral")
    s_ch = mc.get("slope_ts_pct") or mc.get("slope_simple_pct")
    lc_km = mc.get("length_km")
    lca_km = mc.get("length_to_centroid_km")
    tc_med = tc_sum.get("median_minutes")

    ff_v = float(ff) if ff is not None else 0.45
    kc_v = float(kc) if kc is not None else 1.40
    s_v = float(s_basin) if s_basin is not None else 8.0
    hi_v = float(hi) if hi is not None else 0.45
    lca_ratio = (float(lca_km) / float(lc_km)) if (lca_km and lc_km and float(lc_km) > 0) else 0.50
    slope_contrast = (s_v / float(s_ch)) if (s_ch and float(s_ch) > 0) else 2.0

    cn_v = float(cn_amc2) if (cn_amc2 is not None and float(cn_amc2) > 0) else None
    is_small_basin = (a <= 5.0)
    # No confundir pastos rurales en HSG C (CN~73-75) en cuencas medianas/grandes con cuencas urbanas rápidas
    is_urban_fast = bool(
        cn_v is not None
        and ((is_small_basin and cn_v >= 78.0) or (a <= 25.0 and cn_v >= 82.0))
    )
    # Extraer fracción de área plana/suave (< 7 %) si está disponible en morfometría (IGAC o subcuenca)
    pct_flat_lt7 = relief.get("pct_flat_lt7")
    if pct_flat_lt7 is None:
        slp_cls = relief.get("slope_classes_pct") or {}
        if isinstance(slp_cls, dict) and slp_cls:
            p03 = sum(float(v) for k, v in slp_cls.items() if "0–3" in str(k) or "0-3" in str(k))
            p37 = sum(float(v) for k, v in slp_cls.items() if "3–7" in str(k) or "3-7" in str(k))
            if (p03 + p37) > 0.0:
                pct_flat_lt7 = p03 + p37
    is_predominantly_flat = bool(pct_flat_lt7 is not None and float(pct_flat_lt7) >= 70.0 and s_v < 8.0)

    is_very_elongated = (ff_v < 0.30) or (kc_v > 1.75)
    is_compact = (ff_v >= 0.50) and (kc_v <= 1.35)
    is_steep = (s_v >= 15.0) or (is_small_basin and s_v >= 12.0 and is_urban_fast)
    # Nunca clasificar como llanura/Delmarva una cuenca empinada (S >= 8 %) o una
    # microcuenca urbana (CN >= 78, S >= 5 %), aunque el contraste ladera/cauce sea alto.
    is_flat_or_piedmont = (
        (s_v < 3.5)
        or (is_predominantly_flat and not is_urban_fast)
        or (hi_v < 0.25 and s_v < 10.0)
        or (slope_contrast >= 5.0 and s_v < 8.0 and not is_urban_fast and not is_small_basin)
    )
    is_asymmetric_lca = (lca_ratio < 0.38) or (lca_ratio > 0.62)

    # Parámetros físicos sugeridos por morfología y grado de impermeabilidad
    if is_steep and (is_compact or (is_small_basin and is_urban_fast and ff_v >= 0.32)):
        suggested_prf = 600
        prf_desc = "cuenca empinada/urbana de respuesta rápida (alta tasa pico)"
    elif is_steep or (is_compact and s_v >= 8.0) or (hi_v >= 0.60 and s_v >= 10.0):
        suggested_prf = 484 if (is_very_elongated and not is_urban_fast) else 600
        prf_desc = (
            "cuenca inclinada y alargada (estándar NRCS balanceado)"
            if suggested_prf == 484
            else "cuenca empinada/compacta de respuesta rápida (torrencial)"
        )
    elif (is_very_elongated or is_flat_or_piedmont) and not is_urban_fast and s_v < 8.0:
        suggested_prf = 284
        prf_desc = "cuenca muy alargada, plana o de altillanura/piedemonte con fuerte laminación (Delmarva)"
    else:
        suggested_prf = 484
        prf_desc = "cuenca de relieve y respuesta hidrológica intermedios (estándar NRCS)"

    if is_steep or (is_small_basin and is_urban_fast and s_v >= 10.0):
        suggested_ct, suggested_cp = 1.25, 0.68
    elif is_flat_or_piedmont:
        suggested_ct, suggested_cp = 1.95, 0.56
    else:
        suggested_ct, suggested_cp = 1.55, 0.63

    if (is_steep and is_compact) or (is_small_basin and is_urban_fast and s_v >= 10.0):
        suggested_r_ratio = 0.38
    elif s_v < 2.0 or (is_predominantly_flat and float(pct_flat_lt7 or 0.0) >= 80.0):
        suggested_r_ratio = 0.62
    elif is_predominantly_flat:
        suggested_r_ratio = 0.58
    elif is_flat_or_piedmont or (is_very_elongated and not is_urban_fast and s_v < 8.0):
        suggested_r_ratio = 0.54
    else:
        suggested_r_ratio = 0.45

    suggested_r_min = None
    if tc_med and float(tc_med) > 0:
        # R / (Tc + R) = r_ratio  =>  R = Tc * r_ratio / (1 - r_ratio)
        suggested_r_min = round(float(tc_med) * suggested_r_ratio / (1.0 - suggested_r_ratio), 2)

    # Clasificación de régimen y prioridades
    methods: dict[str, dict] = {}

    # 1. Racional
    if a <= 2.5:
        methods["rational"] = {
            "name": "Método Racional (Suárez 2001)",
            "status": "RECOMENDADO",
            "priority": 1,
            "reason": f"A = {a:.3f} km² ≤ 2.5 km²: cumple plenamente las hipótesis de lluvia uniforme y almacenamiento despreciable.",
        }
    elif a <= 10.0:
        methods["rational"] = {
            "name": "Método Racional (Suárez 2001)",
            "status": "CAUTELA",
            "priority": 3,
            "reason": f"A = {a:.2f} km² (2.5–10 km²): útil como chequeo rápido, pero se recomienda contrastar con Hidrograma Unitario.",
        }
    else:
        methods["rational"] = {
            "name": "Método Racional (Suárez 2001)",
            "status": "REFERENCIA",
            "priority": 5,
            "reason": f"A = {a:.2f} km² excede el dominio clásico (≤ 2.5 km²); emplear únicamente como referencia frente a hidrogramas unitarios.",
        }

    # 2. Bürkli-Ziegler
    if a <= 4.0:
        methods["burkli_ziegler"] = {
            "name": "Bürkli-Ziegler",
            "status": "APTO" if a <= 2.5 else "CAUTELA",
            "priority": 2 if a <= 2.5 else 4,
            "reason": f"A = {a:.3f} km² ≤ 4.0 km²: dentro de rango de drenaje urbano / microcuencas pequeñas.",
        }
    else:
        methods["burkli_ziegler"] = {
            "name": "Bürkli-Ziegler",
            "status": "FUERA DE DOMINIO",
            "priority": 6,
            "reason": f"Calibrado para microcuencas urbanas (≤ 4 km²). En A = {a:.2f} km² el factor (S/A)^0.25 subestima severamente el caudal pico.",
        }

    # 3. Empírico
    methods["empirical"] = {
        "name": "Método Empírico",
        "status": "REFERENCIA",
        "priority": 6,
        "reason": "Ecuación preliminar solo dependiente de P10 y A (ignora forma, pendiente y cobertura); útil únicamente como orden de magnitud.",
    }

    # 4. HU SCS / NRCS
    if not has_cn:
        methods["scs_uh"] = {
            "name": f"HU SCS / NRCS (PRF={suggested_prf})",
            "status": "CAUTELA",
            "priority": 3,
            "reason": "Requiere CN (Paso 3 o manual). Ajusta CN para activar el modelo lluvia–escorrentía SCS-CN.",
        }
    elif a <= 50.0 and (not is_very_elongated or suggested_prf >= 484):
        methods["scs_uh"] = {
            "name": f"HU SCS / NRCS (PRF={suggested_prf})",
            "status": "RECOMENDADO",
            "priority": 1 if a > 2.5 else 2,
            "reason": f"Óptimo para cuencas pequeñas a medianas ({a:.2f} km²); PRF sugerido = {suggested_prf} ({prf_desc}).",
        }
    elif suggested_prf == 284:
        methods["scs_uh"] = {
            "name": f"HU SCS / NRCS (PRF={suggested_prf})",
            "status": "APTO",
            "priority": 3,
            "reason": (
                f"Apto SOLO ajustando PRF = {suggested_prf} (Delmarva/llanura). "
                f"El SCS estándar (PRF=484) sobreestimaría el pico en esta cuenca (Ff={ff_v:.3f}, Kc={kc_v:.2f}, HI={hi_v:.3f})."
            ),
        }
    else:
        methods["scs_uh"] = {
            "name": f"HU SCS / NRCS (PRF={suggested_prf})",
            "status": "RECOMENDADO",
            "priority": 2,
            "reason": f"Adecuado con PRF = {suggested_prf} ({prf_desc}) acoplado a pérdidas SCS-CN.",
        }

    # 5. HU Snyder
    if a < 10.0:
        methods["snyder_uh"] = {
            "name": "HU Sintético de Snyder (USACE)",
            "status": "CAUTELA",
            "priority": 4,
            "reason": f"Snyder fue calibrado en cuencas medianas a grandes (> 25 km²); en {a:.2f} km² usar solo como contraste.",
        }
    elif is_very_elongated or is_asymmetric_lca or a >= 25.0:
        methods["snyder_uh"] = {
            "name": "HU Sintético de Snyder (USACE)",
            "status": "RECOMENDADO",
            "priority": 2 if (is_very_elongated or is_flat_or_piedmont) else 1,
            "reason": (
                f"Incorpora explícitamente Lc y la posición del centroide Lca (Lca/Lc = {lca_ratio:.2f}), "
                f"clave en cuencas medianas/grandes ({a:.1f} km²) o alargadas (Ff={ff_v:.3f})."
            ),
        }
    else:
        methods["snyder_uh"] = {
            "name": "HU Sintético de Snyder (USACE)",
            "status": "APTO",
            "priority": 3,
            "reason": f"Válido para comparación en A = {a:.2f} km² con Ct={suggested_ct:.2f}, Cp={suggested_cp:.2f}.",
        }

    # 6. HU Clark
    if is_very_elongated or is_flat_or_piedmont or a > 50.0:
        methods["clark_uh"] = {
            "name": "HU Instantáneo de Clark (HEC-HMS)",
            "status": "RECOMENDADO",
            "priority": 1,
            "reason": (
                f"Óptimo para esta morfología (A={a:.1f} km², Ff={ff_v:.3f}, Kc={kc_v:.2f}, HI={hi_v:.3f}): "
                "combina la curva tiempo–área real del MDE con el almacenamiento lineal en cauces (R), "
                "reproduciendo fielmente la laminación y atenuación de onda."
            ),
        }
    else:
        methods["clark_uh"] = {
            "name": "HU Instantáneo de Clark (HEC-HMS)",
            "status": "RECOMENDADO" if a > 2.5 else "APTO",
            "priority": 2,
            "reason": (
                f"Separa traslación (curva tiempo–área) y almacenamiento lineal (R/(Tc+R)={suggested_r_ratio:.2f}); "
                "sólido en cualquier geometría de cuenca."
            ),
        }

    # Régimen y ganador #1
    if a <= 2.5:
        regime_label = "Microcuenca (A ≤ 2.5 km²)"
        primary_method = "rational"
    elif is_very_elongated or is_flat_or_piedmont:
        regime_label = "Cuenca alargada / piedemonte o planicie (fuerte laminación)"
        primary_method = "clark_uh"
    elif is_steep or is_compact:
        regime_label = "Cuenca compacta / empinada (respuesta rápida)"
        primary_method = "scs_uh"
    elif a > 50.0:
        regime_label = "Cuenca mediana a grande equilibrada"
        primary_method = "clark_uh"
    else:
        regime_label = "Cuenca pequeña a mediana de relieve intermedio"
        primary_method = "scs_uh"

    rec_list = [
        m["name"] for _, m in sorted(methods.items(), key=lambda kv: kv[1]["priority"])
        if m["status"] == "RECOMENDADO"
    ]
    summary_text = (
        f"Régimen detectado: {regime_label} (A = {a:.2f} km², Ff = {ff_v:.3f}, Kc = {kc_v:.2f}, "
        f"S = {s_v:.2f} %, HI = {hi_v:.3f}). "
        f"Método(s) recomendado(s): {', '.join(rec_list) if rec_list else methods[primary_method]['name']}. "
        f"Parámetros sugeridos: PRF SCS = {suggested_prf}, Snyder Ct = {suggested_ct:.2f} / Cp = {suggested_cp:.2f}, "
        f"Clark R/(Tc+R) = {suggested_r_ratio:.2f}."
    )

    return {
        "regime_label": regime_label,
        "primary_method": primary_method,
        "recommended_keys": [k for k, v in methods.items() if v["status"] == "RECOMENDADO"],
        "suggested_params": {
            "prf": int(suggested_prf),
            "prf_reason": prf_desc,
            "ct": round(suggested_ct, 2),
            "cp": round(suggested_cp, 2),
            "clark_r_ratio": round(suggested_r_ratio, 2),
            "clark_r_min": suggested_r_min,
        },
        "methods": methods,
        "summary_text": summary_text,
    }


def choose_storm_timestep_and_duration(tc_min: float, storm_duration_min: Optional[float] = None) -> tuple[float, float]:
    """
    Determina un paso de tiempo Δt (min) y duración total de tormenta D (min)
    hidrológicamente estables para convolución:
      - Δt <= Tc / 6 (estándar HEC-HMS / NRCS: Δt ≈ 0.133·Tc), acotado a [5, 60] min
        y redondeado a múltiplos limpios (5, 10, 15, 20, 30, 60 min).
      - Duración D automática escalada a la escala física de la cuenca:
          * Microcuencas / cuencas rápidas (Tc <= 180 min): D = max(180 min [3 h],
            redondeo a múltiplos de 60 min de 4·Tc), evitando la distorsión de
            abstracción inicial Ia y centroide Pe que ocurre al forzar 24 h en
            cuencas con Tc < 1 h (Chow et al., 1988; HEC-HMS).
          * Cuencas medianas y grandes (Tc > 180 min): D = max(1440 min [24 h],
            2.5·Tc) con techo en 72 h (4320 min).
    """
    tc = max(5.0, float(tc_min))
    raw_dt = tc / 7.5
    nice_dts = (5.0, 10.0, 15.0, 20.0, 30.0, 60.0)
    dt = nice_dts[0]
    for cand in nice_dts:
        if cand <= raw_dt + 1e-6:
            dt = cand
    if storm_duration_min is not None and float(storm_duration_min) > 0:
        dur = max(dt * 6.0, float(storm_duration_min))
    else:
        # Duración estándar NRCS/HEC-HMS >= 24 h (calibración SCS-CN) y >= 2.5·Tc
        dur = max(1440.0, tc * 2.5, dt * 12.0)
        # Limitar duración automática máxima a 72 h para evitar extrapolación extrema de IDF
        dur = min(dur, 4320.0)
    n_steps = max(6, int(round(dur / dt)))
    return float(dt), float(n_steps * dt)


def build_alternating_block_hyetograph(
    idf_curve: dict,
    tr: int,
    duration_min: float,
    dt_min: float,
) -> dict:
    """
    Construye el hietograma de tormenta de diseño mediante el Método de Bloques
    Alternos (Chow, Maidment & Mays, 1988, Cap. 14) a partir de la curva IDF.
    """
    n_steps = max(4, int(round(float(duration_min) / float(dt_min))))
    durs = np.arange(1, n_steps + 1, dtype=float) * float(dt_min)

    cum_p = np.zeros(n_steps, dtype=float)
    for k, d_min in enumerate(durs):
        inten = evaluate_idf_intensity(idf_curve, float(d_min), int(tr))
        p_val = inten * (float(d_min) / 60.0)
        cum_p[k] = max(p_val, cum_p[k - 1] if k > 0 else 0.0)

    inc_desc = np.empty(n_steps, dtype=float)
    inc_desc[0] = cum_p[0]
    inc_desc[1:] = np.maximum(0.0, np.diff(cum_p))
    # Ordenar estrictamente descendente por robustez ante ligeras inflexiones tabulares
    inc_desc = np.sort(inc_desc)[::-1]

    # Distribución de bloques alternos centrada en el pico (50 % de la tormenta)
    blocks = np.zeros(n_steps, dtype=float)
    center = n_steps // 2
    blocks[center] = inc_desc[0]
    left = center - 1
    right = center + 1
    place_right = True
    for val in inc_desc[1:]:
        if place_right and right < n_steps:
            blocks[right] = val
            right += 1
        elif left >= 0:
            blocks[left] = val
            left -= 1
        elif right < n_steps:
            blocks[right] = val
            right += 1
        place_right = not place_right

    times_min = (np.arange(1, n_steps + 1, dtype=float) * float(dt_min)).tolist()
    return {
        "dt_min": float(dt_min),
        "duration_min": float(n_steps * dt_min),
        "times_min": times_min,
        "precip_mm": [float(v) for v in blocks],
        "total_precip_mm": float(np.sum(blocks)),
    }


def apply_scs_cn_losses(
    precip_mm: list[float],
    cn_amc2: float,
    *,
    amc: str = "AMC-II",
    ia_ratio: float = 0.20,
) -> dict:
    """
    Calcula el hietograma de lluvia efectiva Pe(t) con el método SCS-CN
    (USDA-NRCS NEH-630 Cap. 10):
      S = 25400 / CN - 254 (mm),  Ia = ia_ratio * S
      Pe_cum = (P_cum - Ia)^2 / (P_cum - Ia + S)  si P_cum > Ia, sino 0.
    """
    cn_eff = adjust_cn_for_amc(cn_amc2, amc=amc)
    s_mm = (25400.0 / cn_eff) - 254.0
    lam = max(0.01, min(0.30, float(ia_ratio)))
    ia_mm = lam * s_mm

    p_arr = np.maximum(0.0, np.asarray(precip_mm, dtype=float))
    p_cum = np.cumsum(p_arr)
    pe_cum = np.where(p_cum > ia_mm, ((p_cum - ia_mm) ** 2) / (p_cum - ia_mm + s_mm), 0.0)
    pe_inc = np.empty_like(pe_cum)
    pe_inc[0] = pe_cum[0]
    pe_inc[1:] = np.maximum(0.0, np.diff(pe_cum))

    p_tot = float(np.sum(p_arr))
    pe_tot = float(np.sum(pe_inc))
    return {
        "cn_amc2": round(float(cn_amc2), 2),
        "amc": str(amc),
        "cn_effective": round(cn_eff, 2),
        "retention_s_mm": round(s_mm, 2),
        "ia_ratio": round(lam, 3),
        "ia_mm": round(ia_mm, 2),
        "pe_mm": [float(v) for v in pe_inc],
        "total_precip_mm": round(p_tot, 2),
        "total_pe_mm": round(pe_tot, 2),
        "runoff_ratio": round((pe_tot / p_tot) if p_tot > 0 else 0.0, 4),
    }


def _normalize_uh_volume(u_raw: np.ndarray, dt_min: float, area_km2: float) -> np.ndarray:
    """Garantiza conservación exacta del volumen de 1 mm de lluvia efectiva (1000 * A m³)."""
    dt_s = float(dt_min) * 60.0
    vol_target = 1000.0 * float(area_km2)  # m³ para 1 mm sobre A km²
    vol_raw = float(np.sum(u_raw) * dt_s)
    if vol_raw <= 1e-12:
        return u_raw
    return u_raw * (vol_target / vol_raw)


def build_scs_unit_hydrograph(
    area_km2: float,
    tc_min: float,
    dt_min: float,
    *,
    prf: int = 484,
) -> dict:
    """
    Construye el Hidrograma Unitario SCS / NRCS (1 mm de lluvia efectiva) con
    Factor de Tasa Pico PRF configurable (600 / 484 / 284) mediante la ecuación
    Gamma oficial de NRCS NEH-630 Cap. 16.
    """
    dt_h = float(dt_min) / 60.0
    tc_h = max(dt_h, float(tc_min) / 60.0)
    t_lag_h = 0.6 * tc_h
    tp_h = 0.5 * dt_h + t_lag_h
    m_shape = _gamma_shape_from_prf(prf)

    # Extender cola hasta que q/qp < 0.002 (mínimo 5*Tp, máximo 12*Tp)
    t_end_h = max(5.0 * tp_h, min(12.0 * tp_h, tp_h * (3.5 + 4.5 / math.sqrt(max(m_shape, 0.5)))))
    n_pts = max(8, int(math.ceil(t_end_h / dt_h)) + 1)
    t_h = np.arange(n_pts, dtype=float) * dt_h
    ratio = np.maximum(t_h / tp_h, 0.0)

    with np.errstate(divide="ignore", invalid="ignore"):
        u_dim = np.where(ratio > 0.0, (ratio ** m_shape) * np.exp(m_shape * (1.0 - ratio)), 0.0)
    u_dim[0] = 0.0

    # Escalar a m³/s por 1 mm con conservación exacta de masa
    u_m3s = _normalize_uh_volume(u_dim, dt_min, area_km2)
    qp_val = float(np.max(u_m3s))
    tp_idx = int(np.argmax(u_m3s))

    return {
        "method": "scs_uh",
        "label": f"HU SCS / NRCS (PRF={int(prf)})",
        "prf": int(prf),
        "gamma_m": round(m_shape, 3),
        "tp_min": round(float(tp_h * 60.0), 2),
        "qp_m3s_per_mm": round(qp_val, 5),
        "times_min": (t_h * 60.0).tolist(),
        "ordinates_m3s_per_mm": u_m3s.tolist(),
        "t_peak_discrete_min": round(float(t_h[tp_idx] * 60.0), 2),
    }


def build_snyder_unit_hydrograph(
    area_km2: float,
    lc_km: float,
    lca_km: float,
    dt_min: float,
    *,
    ct: float = 1.65,
    cp: float = 0.62,
) -> dict:
    """
    Construye el Hidrograma Unitario Sintético de Snyder (1938 / USACE) en SI
    para 1 mm de lluvia efectiva:
      tp  = 0.75 * Ct * (Lc * Lca)^0.3  [h]
      tr  = tp / 5.5                    [h]
      tpR = tp + 0.25 * (Δt - tr)       [h]
      qpR = (2.75 * Cp * A) / (10 * tpR) [m³/s por 1 mm]
    Ajusta el parámetro Gamma m para satisfacer SIMULTÁNEAMENTE el caudal pico
    exacto de Snyder qpR, el tiempo al pico Tp = tpR + Δt/2 y volumen = 1 mm.
    """
    a = max(0.01, float(area_km2))
    lc = max(0.05, float(lc_km))
    lca = max(0.02, min(lc, float(lca_km)))
    dt_h = float(dt_min) / 60.0

    tp_std_h = 0.75 * float(ct) * ((lc * lca) ** 0.3)
    tr_std_h = tp_std_h / 5.5
    tp_r_h = max(0.5 * dt_h, tp_std_h + 0.25 * (dt_h - tr_std_h))
    qp_m3s_mm = (2.75 * float(cp) * a) / (10.0 * tp_r_h)  # por 1 mm (1/10 de 1 cm)
    t_peak_h = tp_r_h + 0.5 * dt_h

    # Anchos USACE de referencia (para 1 cm -> q_p_cm / A en m³/s/km²)
    qp_per_km2_cm = (qp_m3s_mm * 10.0) / a
    w50_h = 2.14 * (qp_per_km2_cm ** -1.08) if qp_per_km2_cm > 0 else 0.0
    w75_h = 1.22 * (qp_per_km2_cm ** -1.08) if qp_per_km2_cm > 0 else 0.0

    m_shape = _solve_gamma_shape_for_peak_volume(t_peak_h, qp_m3s_mm, a)
    t_end_h = max(5.0 * t_peak_h, min(14.0 * t_peak_h, t_peak_h * (3.5 + 4.8 / math.sqrt(max(m_shape, 0.35)))))
    n_pts = max(8, int(math.ceil(t_end_h / dt_h)) + 1)
    t_h = np.arange(n_pts, dtype=float) * dt_h
    ratio = np.maximum(t_h / t_peak_h, 0.0)

    with np.errstate(divide="ignore", invalid="ignore"):
        u_dim = np.where(ratio > 0.0, (ratio ** m_shape) * np.exp(m_shape * (1.0 - ratio)), 0.0)
    u_dim[0] = 0.0

    u_m3s = _normalize_uh_volume(u_dim, dt_min, a)
    qp_val = float(np.max(u_m3s))
    tp_idx = int(np.argmax(u_m3s))

    return {
        "method": "snyder_uh",
        "label": f"HU Snyder (Ct={ct:.2f}, Cp={cp:.2f})",
        "ct": round(float(ct), 3),
        "cp": round(float(cp), 3),
        "tp_std_min": round(tp_std_h * 60.0, 2),
        "tp_min": round(t_peak_h * 60.0, 2),
        "w50_min": round(w50_h * 60.0, 1),
        "w75_min": round(w75_h * 60.0, 1),
        "qp_m3s_per_mm": round(qp_val, 5),
        "times_min": (t_h * 60.0).tolist(),
        "ordinates_m3s_per_mm": u_m3s.tolist(),
        "t_peak_discrete_min": round(float(t_h[tp_idx] * 60.0), 2),
    }


def _hec_hms_synthetic_time_area(t_frac: np.ndarray) -> np.ndarray:
    """Curva tiempo–área sintética estándar de HEC-HMS (USACE, 2000)."""
    tf = np.clip(t_frac, 0.0, 1.0)
    return np.where(
        tf <= 0.5,
        1.414 * (tf ** 1.5),
        1.0 - 1.414 * ((1.0 - tf) ** 1.5),
    )


def build_clark_unit_hydrograph(
    area_km2: float,
    tc_min: float,
    r_min: float,
    dt_min: float,
    *,
    time_area_histogram: Optional[dict] = None,
) -> dict:
    """
    Construye el Hidrograma Unitario de Clark (1945 / HEC-HMS) para 1 mm de
    lluvia efectiva:
      1. Curva tiempo–área real derivada del MDE (si time_area_histogram['available'])
         o curva sintética estándar de HEC-HMS como fallback.
      2. Tránsito por embalse lineal de constante R (HEC-HMS):
         cA = Δt / (R + 0.5·Δt),  cB = 1 - cA,  O_i = cA·I_i + cB·O_{i-1}
      3. Promediado a duración Δt: U_i = 0.5·(O_i + O_{i-1}), con conservación
         exacta de volumen (1000 * A m³ por mm).
    """
    a = max(0.01, float(area_km2))
    dt_m = float(dt_min)
    dt_s = dt_m * 60.0
    tc_m = max(dt_m, float(tc_min))
    r_m = max(0.15 * dt_m, float(r_min))

    n_trans = max(2, int(math.ceil(tc_m / dt_m)))
    t_edges = np.minimum(1.0, (np.arange(n_trans + 1, dtype=float) * dt_m) / tc_m)

    use_dem_ta = bool(
        time_area_histogram
        and time_area_histogram.get("available")
        and len(time_area_histogram.get("t_frac") or []) >= 5
        and len(time_area_histogram.get("cum_area_frac") or []) == len(time_area_histogram.get("t_frac") or [])
    )
    if use_dem_ta:
        ta_x = np.asarray(time_area_histogram["t_frac"], dtype=float)
        ta_y = np.asarray(time_area_histogram["cum_area_frac"], dtype=float)
        cum_a = np.interp(t_edges, ta_x, ta_y)
        cum_a[0] = 0.0
        cum_a[-1] = 1.0
        ta_source = "MDE real (histograma distancia–área)"
    else:
        cum_a = _hec_hms_synthetic_time_area(t_edges)
        cum_a[0] = 0.0
        cum_a[-1] = 1.0
        ta_source = "Sintética estándar HEC-HMS"

    inc_a_frac = np.maximum(0.0, np.diff(cum_a))
    # Caudal de traslación pura por 1 mm en cada paso [m³/s]
    inflow_trans = (inc_a_frac * a * 1000.0) / dt_s

    # Tránsito por embalse lineal (recesión hasta < 0.1 % del pico o 8*R)
    n_recess = max(8, int(math.ceil((7.5 * r_m) / dt_m)))
    n_total = n_trans + n_recess + 1
    inflow = np.zeros(n_total, dtype=float)
    inflow[1 : 1 + n_trans] = inflow_trans

    c_a = dt_m / (r_m + 0.5 * dt_m)
    c_b = 1.0 - c_a
    outflow = np.zeros(n_total, dtype=float)
    for i in range(1, n_total):
        outflow[i] = c_a * inflow[i] + c_b * outflow[i - 1]

    uh = np.zeros(n_total, dtype=float)
    uh[1:] = 0.5 * (outflow[1:] + outflow[:-1])

    # Recortar cola despreciable (< 0.1 % del pico) tras el pico
    pk = float(np.max(uh))
    pk_idx = int(np.argmax(uh))
    if pk > 0:
        tail_keep = np.where(uh[pk_idx:] >= pk * 0.001)[0]
        last_idx = min(n_total - 1, pk_idx + int(tail_keep[-1]) + 2) if tail_keep.size else n_total - 1
        uh = uh[: last_idx + 1]

    u_m3s = _normalize_uh_volume(uh, dt_m, a)
    times_min = (np.arange(len(u_m3s), dtype=float) * dt_m).tolist()
    tp_idx = int(np.argmax(u_m3s))

    return {
        "method": "clark_uh",
        "label": f"HU Clark (R={r_m:.0f} min, {'MDE' if use_dem_ta else 'HEC-HMS'})",
        "tc_min": round(tc_m, 2),
        "r_min": round(r_m, 2),
        "r_ratio": round(r_m / (tc_m + r_m), 3),
        "time_area_source": ta_source,
        "used_dem_time_area": use_dem_ta,
        "tp_min": round(float(times_min[tp_idx]), 2),
        "qp_m3s_per_mm": round(float(np.max(u_m3s)), 5),
        "times_min": times_min,
        "ordinates_m3s_per_mm": u_m3s.tolist(),
        "t_peak_discrete_min": round(float(times_min[tp_idx]), 2),
    }


def convolve_hyetograph_with_uh(
    pe_mm: list[float],
    uh_ordinates_m3s_per_mm: list[float],
    dt_min: float,
    area_km2: float,
    *,
    tc_min: Optional[float] = None,
) -> dict:
    """
    Convolución discreta lluvia efectiva Pe(t) * HU(t) -> hidrograma Q(t),
    incluyendo auditoría física del tiempo de rezago tL = tp - t_centroide(Pe)
    frente a la relación teórica de cuenca tL ≈ 0.60·Tc (NRCS NEH-630 Cap. 15).
    """
    pe = np.asarray(pe_mm, dtype=float)
    uh = np.asarray(uh_ordinates_m3s_per_mm, dtype=float)
    q = np.convolve(pe, uh)
    times_min = (np.arange(len(q), dtype=float) * float(dt_min)).tolist()

    q_peak = float(np.max(q)) if q.size else 0.0
    tp_idx = int(np.argmax(q)) if q.size else 0
    t_peak_min = float(times_min[tp_idx]) if times_min else 0.0

    # Centroide temporal del núcleo intenso de lluvia efectiva Pe(t) que genera el pico:
    # usa bloques con Pe >= 20 % del máximo dentro de la ventana simétrica centrada en
    # el pico de lluvia (y acotada a t <= tp por causalidad). Esto evita el sesgo de
    # lluvia antecedente (AMC-III) y de lluvia posterior al pico en tormentas de 24 h.
    pe_sum = float(np.sum(pe))
    if pe_sum > 1e-9:
        t_mid = (np.arange(len(pe), dtype=float) + 0.5) * float(dt_min)
        pe_max = float(np.max(pe))
        pk_pe_t = float(t_mid[int(np.argmax(pe))])
        half_sym = max(float(tc_min), 2.0 * float(dt_min)) if (tc_min and float(tc_min) > 0) else t_peak_min
        core_mask = (
            (t_mid <= t_peak_min)
            & (pe >= 0.20 * pe_max)
            & (np.abs(t_mid - pk_pe_t) <= half_sym)
        )
        pe_c = pe[core_mask]
        t_c = t_mid[core_mask]
        pe_c_sum = float(np.sum(pe_c))
        if pe_c_sum > 1e-9:
            t_centroid_pe_min = float(np.sum(t_c * pe_c) / pe_c_sum)
        else:
            causal_mask = t_mid <= t_peak_min
            pe_f = pe[causal_mask]
            t_f = t_mid[causal_mask]
            t_centroid_pe_min = (
                float(np.sum(t_f * pe_f) / float(np.sum(pe_f)))
                if float(np.sum(pe_f)) > 1e-9
                else float(np.sum(t_mid * pe) / pe_sum)
            )
    else:
        t_centroid_pe_min = 0.0

    t_lag_sim_min = max(0.0, t_peak_min - t_centroid_pe_min)
    tc_implied_min = t_lag_sim_min / 0.60 if t_lag_sim_min > 0 else 0.0
    t_lag_ratio_tc = (t_lag_sim_min / float(tc_min)) if (tc_min and float(tc_min) > 0) else None
    if t_lag_ratio_tc is None:
        timing_status = "SIN_REF"
    elif 0.45 <= t_lag_ratio_tc <= 0.90:
        timing_status = "COHERENTE"
    elif t_lag_ratio_tc < 0.45:
        timing_status = "RAPIDO"
    else:
        timing_status = "AMORTIGUADO"

    dt_s = float(dt_min) * 60.0
    vol_m3 = float(np.sum(q) * dt_s)
    vol_expected_m3 = pe_sum * float(area_km2) * 1000.0
    err_pct = (
        abs(vol_m3 - vol_expected_m3) / vol_expected_m3 * 100.0
        if vol_expected_m3 > 1e-6
        else 0.0
    )

    return {
        "times_min": times_min,
        "q_m3s": [round(float(v), 4) for v in q],
        "q_peak_m3s": round(q_peak, 3),
        "t_peak_min": round(t_peak_min, 2),
        "t_centroid_pe_min": round(t_centroid_pe_min, 2),
        "t_lag_sim_min": round(t_lag_sim_min, 2),
        "tc_implied_min": round(tc_implied_min, 2),
        "t_lag_ratio_tc": round(t_lag_ratio_tc, 3) if t_lag_ratio_tc is not None else None,
        "timing_status": timing_status,
        "volume_hm3": round(vol_m3 / 1_000_000.0, 4),
        "volume_m3": round(vol_m3, 1),
        "mass_balance_error_pct": round(err_pct, 4),
    }


def _shift_hydrograph_volume_preserving(q_arr: np.ndarray, lag_min: float, dt_min: float) -> np.ndarray:
    """
    Desplaza un hidrograma discreto hacia adelante en el tiempo `lag_min` (>= 0)
    conservando exactamente el volumen total (interpolación lineal fraccional).
    """
    lag = max(0.0, float(lag_min))
    if lag <= 1e-9 or q_arr.size == 0:
        return q_arr.copy()
    lag_steps = lag / float(dt_min)
    k0 = int(math.floor(lag_steps))
    frac = lag_steps - float(k0)
    out_len = q_arr.size + k0 + (1 if frac > 1e-9 else 0)
    out = np.zeros(out_len, dtype=float)
    out[k0:k0 + q_arr.size] += (1.0 - frac) * q_arr
    if frac > 1e-9:
        out[k0 + 1:k0 + 1 + q_arr.size] += frac * q_arr
    return out


def _detect_bimodal_peaks(times_min: list[float], q_arr: np.ndarray, dt_min: float) -> tuple[bool, list[dict]]:
    """
    Detecta si un hidrograma compuesto presenta comportamiento bimodal
    (dos picos locales bien definidos: pico urbano rápido + pico natural tardío).
    """
    n = int(q_arr.size)
    if n < 5:
        return False, []
    q_max = float(np.max(q_arr))
    if q_max <= 1e-9:
        return False, []

    min_sep_steps = max(2, int(round(3.0 / max(float(dt_min), 0.1))))
    raw_peaks: list[int] = []
    for idx in range(1, n - 1):
        if q_arr[idx] >= q_arr[idx - 1] and q_arr[idx] > q_arr[idx + 1] and q_arr[idx] >= 0.20 * q_max:
            raw_peaks.append(idx)

    # Filtrar picos vecinos demasiado cercanos conservando el mayor
    filtered: list[int] = []
    for idx in raw_peaks:
        if not filtered or (idx - filtered[-1]) >= min_sep_steps:
            filtered.append(idx)
        elif q_arr[idx] > q_arr[filtered[-1]]:
            filtered[-1] = idx

    # Verificar valle real (< 92 % del menor pico) entre pares consecutivos
    prominent: list[int] = []
    for idx in filtered:
        if not prominent:
            prominent.append(idx)
            continue
        prev = prominent[-1]
        valley = float(np.min(q_arr[prev:idx + 1]))
        smaller_pk = min(float(q_arr[prev]), float(q_arr[idx]))
        if valley < 0.92 * smaller_pk:
            prominent.append(idx)
        elif q_arr[idx] > q_arr[prev]:
            prominent[-1] = idx

    peaks_info = [
        {"t_min": round(float(times_min[i]), 2), "q_m3s": round(float(q_arr[i]), 3)}
        for i in prominent
    ]
    return len(prominent) >= 2, peaks_info


def compute_mixed_composite_hydrographs(
    *,
    area_total_km2: float,
    urban_pct: float,
    cn_natural_amc2: float,
    cn_urban_amc2: float,
    tc_natural_min: float,
    tc_urban_min: float,
    idf_curve: dict,
    lag_channel_min: float = 0.0,
    amc: str = "AMC-II",
    ia_ratio: float = 0.20,
    prf_natural: int = 484,
    prf_urban: int = 600,
    storm_duration_min: Optional[float] = None,
    return_periods: tuple[int, ...] = RETURN_PERIODS,
    topology: str = "parallel_mixed",
) -> dict:
    """
    Hidrograma Compuesto para Cuencas Mixtas (Urbano + Natural) bajo lluvia
    de diseño homogénea P(t) (NRCS NEH-630 Cap. 10 / TR-55 desagregado):

        Q_total(t) = Q_natural(t) + Q_urbano(t - Δt_cauce)

    Evita el sesgo no lineal de promediar CN_urbano y CN_natural antes de
    calcular la lluvia efectiva Pe(t) y preserva la física del desfase temporal
    entre la respuesta pluvial rápida y la cuenca natural (picos bimodales).
    """
    a_tot = float(area_total_km2)
    u_pct = float(urban_pct)
    tc_nat = float(tc_natural_min)
    tc_urb = float(tc_urban_min)
    lag_ch = max(0.0, float(lag_channel_min or 0.0))

    if a_tot <= 0.0:
        raise ValueError("El área total debe ser positiva para el Hidrograma Compuesto Mixto.")
    if not (1.0 <= u_pct <= 99.0):
        raise ValueError("El porcentaje urbano debe estar entre 1 % y 99 % para cuenca mixta.")
    if tc_nat <= 0.0 or tc_urb <= 0.0:
        raise ValueError("Tc natural y Tc urbano deben ser positivos.")

    a_urb = a_tot * (u_pct / 100.0)
    a_nat = a_tot - a_urb

    dt_urb, dur_urb = choose_storm_timestep_and_duration(tc_urb, storm_duration_min=storm_duration_min)
    dt_nat, dur_nat = choose_storm_timestep_and_duration(tc_nat, storm_duration_min=storm_duration_min)
    dt_min = min(dt_urb, dt_nat)
    dur_min = max(dur_urb, dur_nat)
    # Asegurar múltiplo exacto de dt_min
    n_steps = max(4, int(math.ceil(dur_min / dt_min)))
    dur_min = round(n_steps * dt_min, 2)

    uh_nat = build_scs_unit_hydrograph(a_nat, tc_nat, dt_min, prf=int(prf_natural))
    uh_urb = build_scs_unit_hydrograph(a_urb, tc_urb, dt_min, prf=int(prf_urban))

    by_tr: dict[str, dict] = {}
    peak_rows: list[dict] = []
    any_bimodal = False

    for tr in return_periods:
        tr_i = int(tr)
        tr_s = str(tr_i)
        hyet = build_alternating_block_hyetograph(idf_curve, tr_i, dur_min, dt_min)
        losses_nat = apply_scs_cn_losses(hyet["precip_mm"], float(cn_natural_amc2), amc=amc, ia_ratio=ia_ratio)
        losses_urb = apply_scs_cn_losses(hyet["precip_mm"], float(cn_urban_amc2), amc=amc, ia_ratio=ia_ratio)

        h_nat = convolve_hyetograph_with_uh(
            losses_nat["pe_mm"], uh_nat["ordinates_m3s_per_mm"], dt_min, a_nat, tc_min=tc_nat
        )
        h_urb = convolve_hyetograph_with_uh(
            losses_urb["pe_mm"], uh_urb["ordinates_m3s_per_mm"], dt_min, a_urb, tc_min=tc_urb
        )

        q_nat_arr = np.asarray(h_nat["q_m3s"], dtype=float)
        q_urb_raw = np.asarray(h_urb["q_m3s"], dtype=float)
        q_urb_shifted = _shift_hydrograph_volume_preserving(q_urb_raw, lag_ch, dt_min)

        n_len = max(q_nat_arr.size, q_urb_shifted.size)
        q_nat_pad = np.zeros(n_len, dtype=float)
        q_urb_pad = np.zeros(n_len, dtype=float)
        q_nat_pad[:q_nat_arr.size] = q_nat_arr
        q_urb_pad[:q_urb_shifted.size] = q_urb_shifted
        q_tot = q_nat_pad + q_urb_pad

        times_min = [round(float(idx) * float(dt_min), 2) for idx in range(n_len)]
        q_pk_tot = float(np.max(q_tot)) if n_len else 0.0
        tp_tot_min = float(times_min[int(np.argmax(q_tot))]) if n_len else 0.0
        q_pk_nat = float(np.max(q_nat_pad)) if n_len else 0.0
        tp_nat_min = float(times_min[int(np.argmax(q_nat_pad))]) if n_len else 0.0
        q_pk_urb = float(np.max(q_urb_pad)) if n_len else 0.0
        tp_urb_min = float(times_min[int(np.argmax(q_urb_pad))]) if n_len else 0.0

        is_bimodal, peaks_info = _detect_bimodal_peaks(times_min, q_tot, dt_min)
        if is_bimodal:
            any_bimodal = True

        dt_s = float(dt_min) * 60.0
        vol_tot_m3 = float(np.sum(q_tot) * dt_s)
        vol_exp_m3 = (
            float(sum(losses_nat["pe_mm"])) * a_nat + float(sum(losses_urb["pe_mm"])) * a_urb
        ) * 1000.0
        mb_err_pct = (
            abs(vol_tot_m3 - vol_exp_m3) / vol_exp_m3 * 100.0
            if vol_exp_m3 > 1e-6
            else 0.0
        )

        by_tr[tr_s] = {
            "tr": tr_i,
            "times_min": times_min,
            "q_natural_m3s": [round(float(v), 4) for v in q_nat_pad],
            "q_urban_m3s": [round(float(v), 4) for v in q_urb_pad],
            "q_total_m3s": [round(float(v), 4) for v in q_tot],
            "q_peak_natural_m3s": round(q_pk_nat, 3),
            "tp_natural_min": round(tp_nat_min, 2),
            "q_peak_urban_m3s": round(q_pk_urb, 3),
            "tp_urban_min": round(tp_urb_min, 2),
            "q_peak_total_m3s": round(q_pk_tot, 3),
            "tp_total_min": round(tp_tot_min, 2),
            "is_bimodal": is_bimodal,
            "peaks": peaks_info,
            "pe_natural_mm": losses_nat["total_pe_mm"],
            "pe_urban_mm": losses_urb["total_pe_mm"],
            "volume_hm3": round(vol_tot_m3 / 1_000_000.0, 4),
            "volume_m3": round(vol_tot_m3, 1),
            "mass_balance_error_pct": round(mb_err_pct, 4),
        }
        peak_rows.append({
            "tr": tr_i,
            "total_precip_mm": round(hyet["total_precip_mm"], 2),
            "pe_natural_mm": losses_nat["total_pe_mm"],
            "pe_urban_mm": losses_urb["total_pe_mm"],
            "q_natural_m3s": round(q_pk_nat, 3),
            "tp_natural_min": round(tp_nat_min, 2),
            "q_urban_m3s": round(q_pk_urb, 3),
            "tp_urban_min": round(tp_urb_min, 2),
            "q_composite_m3s": round(q_pk_tot, 3),
            "tp_composite_min": round(tp_tot_min, 2),
            "is_bimodal": is_bimodal,
            "volume_hm3": round(vol_tot_m3 / 1_000_000.0, 4),
            "mass_balance_error_pct": round(mb_err_pct, 4),
        })

    return {
        "enabled": True,
        "topology": str(topology or "parallel_mixed"),
        "area_total_km2": round(a_tot, 4),
        "area_urban_km2": round(a_urb, 4),
        "area_natural_km2": round(a_nat, 4),
        "urban_pct": round(u_pct, 2),
        "natural_pct": round(100.0 - u_pct, 2),
        "cn_urban_amc2": round(float(cn_urban_amc2), 2),
        "cn_natural_amc2": round(float(cn_natural_amc2), 2),
        "cn_urban_effective": round(adjust_cn_for_amc(float(cn_urban_amc2), amc), 2),
        "cn_natural_effective": round(adjust_cn_for_amc(float(cn_natural_amc2), amc), 2),
        "tc_urban_min": round(tc_urb, 2),
        "tc_natural_min": round(tc_nat, 2),
        "lag_channel_min": round(lag_ch, 2),
        "prf_urban": int(prf_urban),
        "prf_natural": int(prf_natural),
        "dt_min": round(dt_min, 2),
        "storm_duration_min": round(dur_min, 1),
        "amc": str(amc),
        "ia_ratio": round(float(ia_ratio), 3),
        "any_bimodal": any_bimodal,
        "peak_rows": peak_rows,
        "hydrographs_by_tr": by_tr,
    }


class UnitHydrographEngine:
    """Orquestador de Hidrogramas Unitarios Sintéticos para todos los Tr."""

    @classmethod
    def compute_suite(
        cls,
        *,
        area_km2: float,
        tc_min: float,
        cn_amc2: float,
        idf_curve: dict,
        morpho_payload: Optional[dict] = None,
        amc: str = "AMC-II",
        ia_ratio: float = 0.20,
        prf: Optional[int] = None,
        snyder_ct: Optional[float] = None,
        snyder_cp: Optional[float] = None,
        clark_r_min: Optional[float] = None,
        storm_duration_min: Optional[float] = None,
        return_periods: tuple[int, ...] = RETURN_PERIODS,
        mixed_config: Optional[dict] = None,
    ) -> dict:
        """
        Ejecuta Bloques Alternos + SCS-CN + HU SCS + HU Snyder + HU Clark
        para todos los periodos de retorno de estudio.
        """
        a = float(area_km2)
        tc = float(tc_min)
        if a <= 0 or tc <= 0:
            raise ValueError("Área y Tc deben ser positivos para Hidrogramas Unitarios.")

        morph = morpho_payload or {}
        mc = morph.get("main_channel") or {}
        basic = morph.get("basic") or {}
        ta_hist = morph.get("time_area_histogram")

        rec = recommend_runoff_methods(a, morph, has_cn=True, cn_amc2=cn_amc2)
        sug = rec["suggested_params"]

        eff_prf = int(prf) if prf is not None else int(sug["prf"])
        eff_ct = float(snyder_ct) if snyder_ct is not None else float(sug["ct"])
        eff_cp = float(snyder_cp) if snyder_cp is not None else float(sug["cp"])
        if clark_r_min is not None and float(clark_r_min) > 0:
            eff_r_min = float(clark_r_min)
        else:
            r_ratio = float(sug["clark_r_ratio"])
            eff_r_min = tc * r_ratio / (1.0 - r_ratio)

        # Longitudes Lc y Lca (fallback geométrico conservador si no hay morfometría)
        lc_km = float(mc.get("length_km") or basic.get("basin_length_km") or (1.4 * (a ** 0.6)))
        lca_km = float(mc.get("length_to_centroid_km") or (0.5 * lc_km))

        dt_min, dur_min = choose_storm_timestep_and_duration(tc, storm_duration_min=storm_duration_min)

        uh_scs = build_scs_unit_hydrograph(a, tc, dt_min, prf=eff_prf)
        uh_snyder = build_snyder_unit_hydrograph(a, lc_km, lca_km, dt_min, ct=eff_ct, cp=eff_cp)
        uh_clark = build_clark_unit_hydrograph(
            a, tc, eff_r_min, dt_min, time_area_histogram=ta_hist
        )

        by_tr: dict[str, dict] = {}
        peak_rows: list[dict] = []

        for tr in return_periods:
            tr_i = int(tr)
            tr_s = str(tr_i)
            hyet = build_alternating_block_hyetograph(idf_curve, tr_i, dur_min, dt_min)
            losses = apply_scs_cn_losses(hyet["precip_mm"], cn_amc2, amc=amc, ia_ratio=ia_ratio)

            h_scs = convolve_hyetograph_with_uh(losses["pe_mm"], uh_scs["ordinates_m3s_per_mm"], dt_min, a, tc_min=tc)
            h_sny = convolve_hyetograph_with_uh(losses["pe_mm"], uh_snyder["ordinates_m3s_per_mm"], dt_min, a, tc_min=tc)
            h_clk = convolve_hyetograph_with_uh(losses["pe_mm"], uh_clark["ordinates_m3s_per_mm"], dt_min, a, tc_min=tc)

            by_tr[tr_s] = {
                "tr": tr_i,
                "hyetograph": hyet,
                "losses": losses,
                "scs_uh": h_scs,
                "snyder_uh": h_sny,
                "clark_uh": h_clk,
            }
            peak_rows.append({
                "tr": tr_i,
                "total_precip_mm": round(hyet["total_precip_mm"], 2),
                "total_pe_mm": losses["total_pe_mm"],
                "q_scs_m3s": h_scs["q_peak_m3s"],
                "tp_scs_min": h_scs["t_peak_min"],
                "q_snyder_m3s": h_sny["q_peak_m3s"],
                "tp_snyder_min": h_sny["t_peak_min"],
                "q_clark_m3s": h_clk["q_peak_m3s"],
                "tp_clark_min": h_clk["t_peak_min"],
                "volume_hm3": h_clk["volume_hm3"],
            })

        payload = {
            "enabled": True,
            "area_km2": round(a, 4),
            "tc_min": round(tc, 2),
            "dt_min": round(dt_min, 2),
            "storm_duration_min": round(dur_min, 1),
            "cn_amc2": round(float(cn_amc2), 2),
            "amc": str(amc),
            "cn_effective": round(adjust_cn_for_amc(cn_amc2, amc), 2),
            "ia_ratio": round(float(ia_ratio), 3),
            "lc_km": round(lc_km, 3),
            "lca_km": round(lca_km, 3),
            "recommendation": rec,
            "unit_hydrographs": {
                "scs_uh": uh_scs,
                "snyder_uh": uh_snyder,
                "clark_uh": uh_clark,
            },
            "peak_rows": peak_rows,
            "hydrographs_by_tr": by_tr,
        }
        payload["design_selection"] = select_design_discharge(
            area_km2=a,
            uh_result=payload,
        )
        if mixed_config and bool(mixed_config.get("enabled")):
            u_pct = float(mixed_config.get("urban_pct") or 0.0)
            if 1.0 <= u_pct <= 99.0:
                payload["mixed_composite"] = compute_mixed_composite_hydrographs(
                    area_total_km2=a,
                    urban_pct=u_pct,
                    cn_natural_amc2=float(mixed_config.get("cn_natural_amc2") or cn_amc2),
                    cn_urban_amc2=float(mixed_config.get("cn_urban_amc2") or max(cn_amc2, 88.0)),
                    tc_natural_min=float(mixed_config.get("tc_natural_min") or tc),
                    tc_urban_min=float(mixed_config.get("tc_urban_min") or max(5.0, min(tc * 0.5, 25.0))),
                    idf_curve=idf_curve,
                    lag_channel_min=float(mixed_config.get("lag_channel_min") or 0.0),
                    amc=amc,
                    ia_ratio=ia_ratio,
                    prf_natural=int(mixed_config.get("prf_natural") or eff_prf),
                    prf_urban=int(mixed_config.get("prf_urban") or 600),
                    storm_duration_min=storm_duration_min,
                    return_periods=return_periods,
                    topology=str(mixed_config.get("topology") or "parallel_mixed"),
                )
        return payload


_INVIAS_RAS_WORKS_BY_TR: dict[int, str] = {
    2: "Cunetas, drenaje menor y manejo temporal de aguas en obra",
    5: "Drenaje superficial menor y canales interceptores secundarios",
    10: "Colectores pluviales urbanos secundarios (RAS Res. 0330/2017)",
    15: "Colectores troncales urbanos en cuencas medias (RAS)",
    20: "Alcantarillas transversales en vías secundarias y terciarias",
    25: "Alcantarillas en vías primarias y box-culverts menores (INVIAS)",
    50: "Box-culverts mayores, pontones y obras de protección de orillas",
    100: "Puentes vehiculares, jarillones y zonificación de amenaza (INVIAS / POMCA)",
    200: "Verificación de gálibo y socavación extrema en estribos de puentes",
    500: "Verificación de seguridad extrema en infraestructura crítica y obras mayores",
}


def select_design_discharge(
    *,
    area_km2: float,
    uh_result: Optional[dict] = None,
    rational_result: Optional[dict] = None,
) -> dict:
    """
    Motor determinista de selección del caudal de diseño según el dominio físico
    de la cuenca (A <= 2.5 km² vs A > 2.5 km²) y matriz multicriterio de 4 ejes
    para Hidrogramas Unitarios (Clark, Snyder y SCS):
      1. Idoneidad morfológica (35 pts): forma, relieve y contraste de pendientes.
      2. Fidelidad geométrica (25 pts): curva tiempo–área real del MDE / Lc, Lca.
      3. Coherencia temporal del rezago tL/Tc frente a 0.60 (25 pts).
      4. Convergencia inter-método respecto a la mediana HU en Tr = 100 años (15 pts).
    """
    a = max(0.001, float(area_km2))
    has_uh = bool(uh_result and uh_result.get("enabled") and uh_result.get("peak_rows"))
    direct_valid = (a <= 2.5)

    if direct_valid:
        p_rows = (rational_result or {}).get("primary_rows") or []
        uh_map = {int(r["tr"]): r for r in (uh_result.get("peak_rows") or [])} if has_uh else {}
        selected_rows: list[dict] = []
        for r in p_rows:
            tr_i = int(r["tr"])
            q_sel = float(r.get("q_m3s", 0.0))
            ur = uh_map.get(tr_i)
            q_env_max = max(
                [q_sel]
                + ([float(ur["q_scs_m3s"]), float(ur["q_snyder_m3s"]), float(ur["q_clark_m3s"])] if ur else [])
            )
            q_env_min = min(
                [q_sel]
                + ([float(ur["q_scs_m3s"]), float(ur["q_snyder_m3s"]), float(ur["q_clark_m3s"])] if ur else [])
            )
            selected_rows.append({
                "tr": tr_i,
                "q_selected_m3s": round(q_sel, 3),
                "q_clark_m3s": round(float(ur["q_clark_m3s"]), 3) if ur else None,
                "q_scs_m3s": round(float(ur["q_scs_m3s"]), 3) if ur else None,
                "q_uh_min_m3s": round(q_env_min, 3),
                "q_uh_max_m3s": round(q_env_max, 3),
                "t_peak_h": round(float(ur["tp_scs_min"]) / 60.0, 2) if ur else None,
                "volume_hm3": round(float(ur["volume_hm3"]), 4) if ur else None,
                "recommended_works": _INVIAS_RAS_WORKS_BY_TR.get(tr_i, "Verificación hidráulica de diseño"),
            })
        return {
            "domain_regime": "MICROCUENCA_DIRECTO",
            "discarded_direct_methods": False,
            "selected_method_key": "rational",
            "selected_method_label": "Método Racional" + (" (corroborado con HU SCS)" if has_uh else ""),
            "selected_short_label": "Método Racional",
            "runner_up_key": "scs_uh" if has_uh else None,
            "runner_up_label": "HU SCS (corroboración)" if has_uh else None,
            "criteria_table": [],
            "selected_rows": selected_rows,
            "summary_reason": (
                f"El área de drenaje ({a:.2f} km²) se ubica dentro del límite físico clásico "
                f"del Método Racional (A ≤ 2.50 km²), donde la hipótesis de precipitación uniforme "
                f"y almacenamiento en cauce despreciable conserva validez hidrológica."
            ),
        }

    # A > 2.5 km²: los métodos directos quedan descartados para diseño definitivo
    if not has_uh:
        return {
            "domain_regime": "CUENCA_MAYOR_SIN_HU",
            "discarded_direct_methods": True,
            "selected_method_key": "none_requires_uh",
            "selected_method_label": "Requiere Hidrograma Unitario (A > 2.5 km²)",
            "selected_short_label": "Sin HU (solo referencia)",
            "runner_up_key": None,
            "runner_up_label": None,
            "criteria_table": [],
            "selected_rows": [],
            "summary_reason": (
                f"El área de la cuenca ({a:.2f} km²) supera el límite de aplicabilidad de los "
                f"métodos directos (A ≤ 2.50 km²). Los caudales Racional, Bürkli-Ziegler y Empírico "
                f"tienen carácter exclusivamente referencial; se requiere ejecutar el Paso 3 (Número de Curva CN) "
                f"y activar los Hidrogramas Unitarios para adoptar un caudal de diseño definitivo."
            ),
        }

    rec = uh_result.get("recommendation") or {}
    rec_methods = rec.get("methods") or {}
    uh_defs = uh_result.get("unit_hydrographs") or {}
    by_tr = uh_result.get("hydrographs_by_tr") or uh_result.get("by_tr") or {}
    peak_rows = uh_result.get("peak_rows") or []

    ref_tr = "100" if "100" in by_tr else (sorted(by_tr.keys(), key=lambda x: int(x))[-1] if by_tr else None)
    ref_entry = by_tr.get(ref_tr, {}) if ref_tr else {}
    q100_vals = {}
    for m_key in ("clark_uh", "snyder_uh", "scs_uh"):
        q100_vals[m_key] = float((ref_entry.get(m_key) or {}).get("q_peak_m3s") or 0.0)
    pos_qs = [v for v in q100_vals.values() if v > 0]
    q100_med = float(np.median(pos_qs)) if pos_qs else 1.0

    clark_used_dem = bool((uh_defs.get("clark_uh") or {}).get("used_dem_time_area", False))
    snyder_has_geom = bool(uh_result.get("lc_km") and uh_result.get("lca_km"))

    method_meta = {
        "clark_uh": {
            "label": "HU Clark (MDE real)" if clark_used_dem else "HU Clark (HEC-HMS)",
            "short": "HU Clark",
            "q_col": "q_clark_m3s",
            "tp_col": "tp_clark_min",
            "geom_score": 25.0 if clark_used_dem else 15.0,
            "geom_note": (
                "Histograma distancia–área extraído del MDE y embalse lineal R"
                if clark_used_dem
                else "Curva tiempo–área sintética HEC-HMS y embalse lineal R"
            ),
        },
        "snyder_uh": {
            "label": "HU Snyder (USACE)",
            "short": "HU Snyder",
            "q_col": "q_snyder_m3s",
            "tp_col": "tp_snyder_min",
            "geom_score": 21.0 if snyder_has_geom else 14.0,
            "geom_note": "Longitudes reales del cauce principal y al centroide de la cuenca",
        },
        "scs_uh": {
            "label": "HU SCS / NRCS",
            "short": "HU SCS",
            "q_col": "q_scs_m3s",
            "tp_col": "tp_scs_min",
            "geom_score": 17.0,
            "geom_note": "Forma Gamma adimensional controlada por PRF adaptativo",
        },
    }

    priority_pts = {1: 35.0, 2: 26.0, 3: 18.0}
    criteria_table: list[dict] = []

    for m_key in ("clark_uh", "snyder_uh", "scs_uh"):
        meta = method_meta[m_key]
        rm = rec_methods.get(m_key) or {}
        prio = int(rm.get("priority") or 3)
        s_morph = priority_pts.get(prio, 18.0)
        s_geom = float(meta["geom_score"])

        m_ref = ref_entry.get(m_key) or {}
        ratio = m_ref.get("t_lag_ratio_tc")
        t_stat = str(m_ref.get("timing_status") or "SIN_REF")
        if ratio is not None and t_stat == "COHERENTE":
            s_time = round(25.0 - 20.0 * min(0.35, abs(float(ratio) - 0.60)), 1)
        elif ratio is not None:
            s_time = 10.0
        else:
            s_time = 15.0

        q_ref = q100_vals[m_key]
        rel_dev = abs(q_ref - q100_med) / max(q100_med, 1e-6) if q_ref > 0 else 0.5
        s_conv = round(max(5.0, 15.0 * (1.0 - min(0.65, rel_dev))), 1)

        total = round(s_morph + s_geom + s_time + s_conv, 1)
        criteria_table.append({
            "method_key": m_key,
            "method_label": meta["label"],
            "short_label": meta["short"],
            "morph_priority": prio,
            "score_morph": round(s_morph, 1),
            "score_geom": round(s_geom, 1),
            "score_timing": round(s_time, 1),
            "score_convergence": round(s_conv, 1),
            "total_score": total,
            "q100_m3s": round(q_ref, 2),
            "t_lag_ratio_tc": ratio,
            "timing_status": t_stat,
            "geom_note": meta["geom_note"],
            "morph_reason": str(rm.get("reason") or ""),
        })

    criteria_table.sort(key=lambda x: (-x["total_score"], x["morph_priority"]))
    winner = criteria_table[0]
    runner_up = criteria_table[1] if len(criteria_table) > 1 else None
    w_key = winner["method_key"]
    w_meta = method_meta[w_key]

    selected_rows: list[dict] = []
    for r in peak_rows:
        tr_i = int(r["tr"])
        qs = [float(r["q_clark_m3s"]), float(r["q_snyder_m3s"]), float(r["q_scs_m3s"])]
        q_sel = float(r[w_meta["q_col"]])
        tp_min = float(r[w_meta["tp_col"]])
        selected_rows.append({
            "tr": tr_i,
            "q_selected_m3s": round(q_sel, 3),
            "q_uh_min_m3s": round(min(qs), 3),
            "q_uh_max_m3s": round(max(qs), 3),
            "t_peak_h": round(tp_min / 60.0, 2),
            "volume_hm3": round(float(r["volume_hm3"]), 4),
            "recommended_works": _INVIAS_RAS_WORKS_BY_TR.get(tr_i, "Verificación hidráulica de diseño"),
        })

    return {
        "domain_regime": "CUENCA_MAYOR_HU",
        "discarded_direct_methods": True,
        "selected_method_key": w_key,
        "selected_method_label": winner["method_label"],
        "selected_short_label": winner["short_label"],
        "winner_score": winner["total_score"],
        "runner_up_key": runner_up["method_key"] if runner_up else None,
        "runner_up_label": runner_up["method_label"] if runner_up else None,
        "runner_up_score": runner_up["total_score"] if runner_up else None,
        "ref_tr": int(ref_tr) if ref_tr else 100,
        "criteria_table": criteria_table,
        "selected_rows": selected_rows,
        "summary_reason": (
            f"Con un área de drenaje de {a:.2f} km² (muy superior al límite de 2.50 km²), "
            f"los métodos directos (Racional, Bürkli-Ziegler y Empírico) se descartan para el diseño "
            f"hidráulico definitivo y se adopta {winner['method_label']} (puntaje multicriterio "
            f"{winner['total_score']:.1f}/100), seguido de {runner_up['method_label']} "
            f"({runner_up['total_score']:.1f}/100) como referencia de envolvente superior."
            if runner_up
            else f"Se adopta {winner['method_label']} ({winner['total_score']:.1f}/100) como método principal de diseño."
        ),
    }
