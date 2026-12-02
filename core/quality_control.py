# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Control de Calidad Hidrológico, Consistencia Temporal y MGBT: HydroTorrens
 Archivo: core/quality_control.py

 Integra y amplía la metodología auditada de AFM_PY (1_station) para múltiples
 estaciones de influencia bajo criterios IDEAM, OMM-168, OMM-1203 y USGS
 Bulletin 17C (100 % Python puro sobre NumPy, Pandas y SciPy):
   1. Conteo previo de días válidos por mes: invalida (NaN) meses diarios con
      más de N días faltantes (defecto 10 días), eliminando el sesgo de
      "faltantes diarios ocultos".
   2. Análisis de faltantes IDEAM (umbral <= 15 % configurable) y semáforo
      APROBADO / REVISION / RECHAZADO.
   3. Consistencia temporal multi-estación: ventana concurrente común
      [T_ini, T_fin], matriz de traslape entre pares y recomendador de
      subconjunto óptimo (peso Thiessen x años comunes).
   4. Relleno trazable SIN capar extremos mensuales (sin Tukey mensual):
      regresión lineal espacial con vecinas (R² >= 0.70) con respaldo de
      mediana mensual multianual (Helsel & Hirsch, 2002) y máscara NaN.
   5. Exclusión de años originalmente incompletos antes de extraer la AMS.
   6. Test Múltiple de Grubbs-Beck (MGBT, alpha = 0.10, USGS Bulletin 17C)
      para outliers bajos en la AMS.
   7. Homogeneidad y consistencia: test no paramétrico de Pettitt (1979) y
      Curva de Doble Masa contra estaciones vecinas.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd
from scipy import stats

from .series_gateway import StationTimeSeries


# =====================================================================
# 1. MATRIZ MENSUAL CON CONTEO PREVIO DE DÍAS VÁLIDOS
# =====================================================================
def build_monthly_matrix(
    df: pd.DataFrame,
    *,
    mode: str = "max",
    max_missing_days_per_month: int = 10,
    min_physical: Optional[float] = 0.0,
    max_physical: Optional[float] = None,
    zero_omission_mode: str = "auto",
) -> tuple[pd.DataFrame, dict]:
    """
    Construye la matriz Años x 12 Meses a partir de una serie con columnas
    'Fecha' y 'Valor', invalidando como NaN los meses diarios incompletos.

    Manejo de la convención DHIME (IDEAM) de omisión de ceros en días secos:
      - 'auto' (defecto): si una serie diaria de máximos (mode='max') registra
        en mediana < 26 filas/mes (con >= 12 meses), detecta omisión sistemática
        de días sin lluvia (0 mm). En ese caso NO enmascara meses con registros
        de lluvia (pues max(x, 0) = max(x)) y solo marca como NaN los meses sin
        ningún registro (faltantes reales). Si la estación sí graba los ceros
        (mediana >= 26 filas/mes), aplica el filtro estricto de días faltantes.
      - 'strict': exige siempre <= max_missing_days_per_month días ausentes.
      - 'allow_omitted_zeros': asume siempre que días ausentes dentro de un mes
        operativo son 0 mm (solo marca NaN meses sin registros).
    """
    if df.empty:
        empty = pd.DataFrame(columns=list(range(1, 13)), dtype=float)
        return empty, {
            "is_daily": False,
            "physical_outliers_removed": 0,
            "incomplete_months_masked": 0,
            "omitted_zeros_detected": False,
            "daily_filter_applied": False,
            "median_days_per_month": 0.0,
            "zero_ratio_pct": 0.0,
        }

    work = df[["Fecha", "Valor"]].copy()
    work["Fecha"] = pd.to_datetime(work["Fecha"], errors="coerce")
    work["Valor"] = pd.to_numeric(work["Valor"], errors="coerce")
    work = work.dropna(subset=["Fecha", "Valor"])

    # Filtro físico de valores imposibles (ej. precipitación negativa o > 400 mm/día)
    phys_mask = pd.Series(True, index=work.index)
    if min_physical is not None:
        phys_mask &= work["Valor"] >= float(min_physical)
    if max_physical is not None:
        phys_mask &= work["Valor"] <= float(max_physical)
    physical_removed = int((~phys_mask).sum())
    work = work[phys_mask]

    if work.empty:
        empty = pd.DataFrame(columns=list(range(1, 13)), dtype=float)
        return empty, {
            "is_daily": False,
            "physical_outliers_removed": physical_removed,
            "incomplete_months_masked": 0,
            "omitted_zeros_detected": False,
            "daily_filter_applied": False,
            "median_days_per_month": 0.0,
            "zero_ratio_pct": 0.0,
        }

    work["Anio"] = work["Fecha"].dt.year
    work["Mes"] = work["Fecha"].dt.month
    work["Dia"] = work["Fecha"].dt.day

    day_counts = work.groupby(["Anio", "Mes"])["Dia"].nunique()
    is_daily = bool((day_counts > 1).any())
    median_days = float(day_counts.median()) if len(day_counts) > 0 else 0.0
    zero_ratio_pct = float((work["Valor"] == 0.0).mean() * 100.0) if len(work) > 0 else 0.0

    # Detección objetiva de convención DHIME sin días secos (0 mm) explícitos
    omitted_zeros_detected = False
    if is_daily and mode == "max":
        if zero_omission_mode == "allow_omitted_zeros":
            omitted_zeros_detected = True
        elif zero_omission_mode == "auto" and len(day_counts) >= 12 and median_days < 26.0:
            omitted_zeros_detected = True

    agg_map = {"max": "max", "min": "min", "medio": "mean", "mean": "mean", "sum": "sum"}
    agg_op = agg_map.get(mode, "max")

    grouped = work.groupby(["Anio", "Mes"])["Valor"].agg(agg_op)
    incomplete_masked = 0
    apply_daily_mask = bool(
        is_daily and max_missing_days_per_month is not None and not omitted_zeros_detected
    )

    if apply_daily_mask:
        for (year_val, month_val), n_days_obs in day_counts.items():
            expected_days = calendar.monthrange(int(year_val), int(month_val))[1]
            missing_days = expected_days - int(n_days_obs)
            if missing_days > int(max_missing_days_per_month):
                grouped.loc[(year_val, month_val)] = np.nan
                incomplete_masked += 1

    matriz = grouped.unstack(level="Mes")
    year_min, year_max = int(matriz.index.min()), int(matriz.index.max())
    full_years = list(range(year_min, year_max + 1))
    matriz = matriz.reindex(index=full_years, columns=list(range(1, 13)))
    matriz.index.name = "Año"

    return matriz.astype(float), {
        "is_daily": is_daily,
        "physical_outliers_removed": physical_removed,
        "incomplete_months_masked": incomplete_masked,
        "omitted_zeros_detected": omitted_zeros_detected,
        "daily_filter_applied": apply_daily_mask,
        "median_days_per_month": round(median_days, 1),
        "zero_ratio_pct": round(zero_ratio_pct, 1),
    }


# =====================================================================
# 2. ANÁLISIS DE FALTANTES IDEAM Y SEMÁFORO
# =====================================================================
def analyze_missing_data(
    matriz: pd.DataFrame,
    *,
    umbral_faltantes: float = 15.0,
    max_missing_months_per_year: int = 2,
    min_years_optimal: int = 20,
    min_years_acceptable: int = 10,
) -> dict:
    """Evalúa completitud global, por año, años válidos y semáforo IDEAM/OMM."""
    if matriz.empty or matriz.size == 0:
        return {
            "total_years": 0,
            "valid_years_count": 0,
            "valid_years": [],
            "excluded_years": [],
            "missing_global_pct": 100.0,
            "missing_by_year_pct": {},
            "cumple_ideam": False,
            "status": "RECHAZADO",
            "rejection_reason": "Sin registros diarios válidos en la serie",
        }

    total_cells = int(matriz.size)
    total_nans = int(matriz.isna().sum().sum())
    missing_global_pct = (total_nans / total_cells) * 100.0

    missing_months_per_year = matriz.isna().sum(axis=1)
    missing_by_year_pct = {
        int(yr): round(float(n_miss) / 12.0 * 100.0, 2)
        for yr, n_miss in missing_months_per_year.items()
    }
    valid_years = [
        int(yr)
        for yr, n_miss in missing_months_per_year.items()
        if int(n_miss) <= int(max_missing_months_per_year)
    ]
    excluded_years = [int(yr) for yr in matriz.index if int(yr) not in valid_years]
    n_valid = len(valid_years)
    cumple_ideam = missing_global_pct <= float(umbral_faltantes)

    # Criterio estricto IDEAM/OMM: ninguna estación con faltantes globales
    # superiores al umbral configurado (15 % por defecto) puede ser aprobada
    # ni pasar a revisión; se descarta automáticamente para depurar la red.
    if cumple_ideam and n_valid >= int(min_years_optimal):
        status = "APROBADO"
        rejection_reason = ""
    elif cumple_ideam and n_valid >= int(min_years_acceptable):
        status = "REVISION"
        rejection_reason = ""
    else:
        status = "RECHAZADO"
        reasons: list[str] = []
        if not cumple_ideam:
            reasons.append(
                f"Faltantes globales {missing_global_pct:.1f}% > {float(umbral_faltantes):.1f}% (criterio IDEAM)"
            )
        if n_valid < int(min_years_acceptable):
            reasons.append(
                f"{n_valid} años válidos < {int(min_years_acceptable)} mínimo aceptable"
            )
        rejection_reason = "; ".join(reasons)

    return {
        "total_years": int(len(matriz.index)),
        "valid_years_count": n_valid,
        "valid_years": valid_years,
        "excluded_years": excluded_years,
        "missing_global_pct": round(missing_global_pct, 2),
        "missing_by_year_pct": missing_by_year_pct,
        "cumple_ideam": cumple_ideam,
        "status": status,
        "rejection_reason": rejection_reason,
    }


# =====================================================================
# 3. RELLENO TRAZABLE (REGRESIÓN ESPACIAL R² >= 0.70 + MEDIANA MENSUAL)
# =====================================================================
def fill_monthly_matrix(
    target_code: str,
    matrices_by_code: dict[str, pd.DataFrame],
    *,
    method: str = "spatial_regression",
    min_r2: float = 0.70,
    min_pairs: int = 8,
    allow_negative: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """
    Rellena vacíos NaN en la matriz mensual SIN aplicar recorte de Tukey a
    los valores observados (preserva eventos extremos genuinos).

    :param method: 'spatial_regression' (usa regresión con la estación vecina
                   de mayor R² >= min_r2 por mes y respalda con mediana mensual)
                   o 'median' (solo mediana mensual multianual, Helsel & Hirsch).
    :return: (matriz_rellena, mascara_nan, fill_summary)
    """
    matriz = matrices_by_code[target_code]
    mascara_nan = matriz.isna()
    filled = matriz.copy()

    regression_filled = 0
    median_filled = 0
    unfilled = 0
    neighbor_usage: dict[str, int] = {}

    other_codes = [c for c in matrices_by_code if c != target_code]

    for month in range(1, 13):
        col_target = matriz[month]
        missing_years = col_target[col_target.isna()].index.tolist()
        if not missing_years:
            continue

        # Buscar mejor estación vecina correlacionada en ese mes
        best_model = None  # (r2, neighbor_code, slope, intercept)
        if method == "spatial_regression" and other_codes:
            for nb_code in other_codes:
                nb_mat = matrices_by_code[nb_code]
                if month not in nb_mat.columns:
                    continue
                joined = pd.concat(
                    [col_target.rename("y"), nb_mat[month].rename("x")], axis=1
                ).dropna()
                if len(joined) < int(min_pairs):
                    continue
                if joined["x"].std(ddof=1) <= 1e-12 or joined["y"].std(ddof=1) <= 1e-12:
                    continue
                lr = stats.linregress(joined["x"].to_numpy(), joined["y"].to_numpy())
                r2 = float(lr.rvalue ** 2)
                if r2 >= float(min_r2) and (best_model is None or r2 > best_model[0]):
                    best_model = (r2, nb_code, float(lr.slope), float(lr.intercept))

        month_median = col_target.median(skipna=True)

        for yr in missing_years:
            imputed = np.nan
            used_reg = False
            if best_model is not None:
                _, nb_code, slope, intercept = best_model
                nb_mat = matrices_by_code[nb_code]
                if yr in nb_mat.index and not pd.isna(nb_mat.loc[yr, month]):
                    est = intercept + slope * float(nb_mat.loc[yr, month])
                    if not allow_negative:
                        est = max(0.0, est)
                    imputed = est
                    used_reg = True
                    regression_filled += 1
                    neighbor_usage[nb_code] = neighbor_usage.get(nb_code, 0) + 1

            if not used_reg and not pd.isna(month_median):
                imputed = float(month_median)
                median_filled += 1

            if pd.isna(imputed):
                unfilled += 1
            else:
                filled.loc[yr, month] = imputed

    return filled, mascara_nan, {
        "method": method,
        "regression_filled": regression_filled,
        "median_filled": median_filled,
        "unfilled": unfilled,
        "neighbor_usage": neighbor_usage,
    }


# =====================================================================
# 4. EXTRACCIÓN DE AMS Y TEST MÚLTIPLE DE GRUBBS-BECK (MGBT - B17C)
# =====================================================================
def extract_ams(
    matriz_rellena: pd.DataFrame,
    *,
    mode: str = "max",
    valid_years: Optional[list[int]] = None,
) -> pd.DataFrame:
    """
    Extrae la serie anual (máximos, mínimos o medios) excluyendo años
    originalmente incompletos para no sesgar la varianza con años sintéticos.
    """
    sub = matriz_rellena
    if valid_years is not None:
        keep = [yr for yr in matriz_rellena.index if int(yr) in set(valid_years)]
        sub = matriz_rellena.loc[keep]

    if sub.empty:
        return pd.DataFrame(columns=["Año", "Valor_Anual"])

    if mode == "max":
        vals = sub.max(axis=1)
    elif mode == "min":
        vals = sub.min(axis=1)
    elif mode in ("medio", "mean"):
        vals = sub.mean(axis=1)
    else:
        raise ValueError(f"Modo anual no válido: '{mode}'. Use 'max', 'min' o 'medio'.")

    ams = pd.DataFrame({"Año": sub.index.astype(int), "Valor_Anual": vals.to_numpy(dtype=float)})
    return ams.dropna(subset=["Valor_Anual"]).reset_index(drop=True)


def detect_low_outliers_mgbt(
    ams_df: pd.DataFrame,
    *,
    alpha: float = 0.10,
    max_iter: int = 10,
) -> dict:
    """
    Test iterativo de Grubbs-Beck (MGBT simplificado, USGS Bulletin 17C) para
    detectar outliers bajos en escala logarítmica sobre la AMS.
    """
    if ams_df.empty or len(ams_df) < 4:
        return {
            "outlier_years": [],
            "details": [],
            "ams_clean": ams_df.copy(),
            "alpha": float(alpha),
        }

    work = ams_df.set_index("Año")["Valor_Anual"].astype(float).copy()
    outlier_years: list[int] = []
    details: list[dict] = []

    # Valores <= 0 son outliers bajos triviales en escala logarítmica para máximos
    non_pos = work[work <= 0.0]
    for yr, val in non_pos.items():
        outlier_years.append(int(yr))
        details.append({"year": int(yr), "value": float(val), "G": None, "G_crit": None, "reason": "<= 0"})
    work = work[work > 0.0]

    for _ in range(int(max_iter)):
        n = len(work)
        if n < 4:
            break
        log_vals = np.log(work.to_numpy(dtype=float))
        mean_l = float(np.mean(log_vals))
        std_l = float(np.std(log_vals, ddof=1))
        if std_l <= 1e-12:
            break

        idx_min = int(np.argmin(log_vals))
        min_log = float(log_vals[idx_min])
        g_stat = (mean_l - min_log) / std_l

        t_crit = float(stats.t.ppf(1.0 - float(alpha) / n, n - 2))
        g_crit = ((n - 1) / np.sqrt(n)) * np.sqrt((t_crit ** 2) / (n - 2 + t_crit ** 2))

        if g_stat > g_crit:
            yr = int(work.index[idx_min])
            val = float(work.iloc[idx_min])
            outlier_years.append(yr)
            details.append(
                {
                    "year": yr,
                    "value": val,
                    "G": round(g_stat, 4),
                    "G_crit": round(float(g_crit), 4),
                    "reason": "MGBT",
                }
            )
            work = work.drop(yr)
        else:
            break

    outlier_set = set(outlier_years)
    ams_clean = ams_df[~ams_df["Año"].isin(outlier_set)].reset_index(drop=True)
    return {
        "outlier_years": sorted(outlier_years),
        "details": details,
        "ams_clean": ams_clean,
        "alpha": float(alpha),
    }


# =====================================================================
# 5. HOMOGENEIDAD (PETTITT) Y CONSISTENCIA (DOBLE MASA)
# =====================================================================
def pettitt_test(ams_df: pd.DataFrame) -> dict:
    """
    Test no paramétrico de Pettitt (1979) para detección de un punto de cambio
    en la tendencia central de una serie anual.
    """
    if ams_df.empty or len(ams_df) < 8:
        return {
            "K_stat": None,
            "p_value": None,
            "change_year": None,
            "homogeneous": True,
            "note": "Serie insuficiente (< 8 años) para test de Pettitt.",
        }

    years = ams_df["Año"].to_numpy(dtype=int)
    x = ams_df["Valor_Anual"].to_numpy(dtype=float)
    n = len(x)

    # Matriz antisimétrica de signos sgn(x_j - x_i) vectorizada
    diff_sign = np.sign(x[None, :] - x[:, None])
    u_vals = np.zeros(n - 1, dtype=float)
    for t in range(1, n):
        u_vals[t - 1] = float(np.sum(diff_sign[:t, t:]))

    abs_u = np.abs(u_vals)
    best_idx = int(np.argmax(abs_u))
    k_stat = float(abs_u[best_idx])
    p_val = float(min(1.0, 2.0 * np.exp((-6.0 * (k_stat ** 2)) / (n ** 3 + n ** 2))))
    change_year = int(years[best_idx])

    return {
        "K_stat": round(k_stat, 2),
        "p_value": round(p_val, 4),
        "change_year": change_year,
        "homogeneous": p_val >= 0.05,
        "note": "Homogénea (p >= 0.05)" if p_val >= 0.05 else f"Posible salto alrededor de {change_year} (p < 0.05)",
    }


def double_mass_curve(
    target_code: str,
    ams_by_code: dict[str, pd.DataFrame],
) -> dict:
    """
    Construye la Curva de Doble Masa de una estación frente al promedio de las
    demás estaciones concurrentes, evaluando linealidad (R²) y cambio de pendiente.
    """
    target = ams_by_code.get(target_code)
    others = {c: df for c, df in ams_by_code.items() if c != target_code and not df.empty}
    if target is None or target.empty or not others:
        return {
            "years": [],
            "cum_base": [],
            "cum_station": [],
            "r2": None,
            "slope_change_pct": None,
            "consistent": True,
            "note": "Se requieren al menos 2 estaciones para Curva de Doble Masa.",
        }

    base_frames = [df.set_index("Año")["Valor_Anual"].rename(c) for c, df in others.items()]
    base_mean = pd.concat(base_frames, axis=1).mean(axis=1, skipna=True).rename("base")
    joined = pd.concat(
        [target.set_index("Año")["Valor_Anual"].rename("st"), base_mean], axis=1
    ).dropna().sort_index()

    if len(joined) < 5:
        return {
            "years": [],
            "cum_base": [],
            "cum_station": [],
            "r2": None,
            "slope_change_pct": None,
            "consistent": True,
            "note": "Traslape insuficiente (< 5 años) para Curva de Doble Masa.",
        }

    cum_base = joined["base"].cumsum().to_numpy(dtype=float)
    cum_st = joined["st"].cumsum().to_numpy(dtype=float)
    lr = stats.linregress(cum_base, cum_st)
    r2 = float(lr.rvalue ** 2)

    mid = len(cum_base) // 2
    s1 = float(stats.linregress(cum_base[:mid], cum_st[:mid]).slope) if mid >= 3 else float(lr.slope)
    s2 = float(stats.linregress(cum_base[mid:], cum_st[mid:]).slope) if (len(cum_base) - mid) >= 3 else float(lr.slope)
    slope_change_pct = abs(s2 - s1) / abs(s1) * 100.0 if abs(s1) > 1e-9 else 0.0
    consistent = bool(r2 >= 0.98 and slope_change_pct <= 12.0)

    return {
        "years": [int(y) for y in joined.index],
        "cum_base": [round(float(v), 3) for v in cum_base],
        "cum_station": [round(float(v), 3) for v in cum_st],
        "r2": round(r2, 5),
        "slope_change_pct": round(slope_change_pct, 2),
        "consistent": consistent,
        "note": "Consistente" if consistent else f"Cambio de pendiente ({slope_change_pct:.1f}%)",
    }


# =====================================================================
# 6. CONSISTENCIA TEMPORAL MULTI-ESTACIÓN Y ORQUESTADOR QA/QC
# =====================================================================
def analyze_temporal_consistency(
    valid_years_by_code: dict[str, list[int]],
    thiessen_weights: Optional[dict[str, float]] = None,
    min_concurrent_years: int = 15,
) -> dict:
    """
    Calcula ventana temporal concurrente común, matriz de traslape entre pares
    y subconjunto recomendado que maximiza (peso Thiessen x años comunes).
    """
    codes = sorted(valid_years_by_code.keys())
    if not codes:
        return {
            "common_start_year": None,
            "common_end_year": None,
            "common_years_count": 0,
            "common_years": [],
            "overlap_matrix": {},
            "recommended_codes": [],
            "recommended_window": None,
            "status": "INSUFICIENTE",
        }

    sets = {c: set(valid_years_by_code[c]) for c in codes}
    non_empty = [c for c in codes if sets[c]]

    if non_empty:
        common_set = set.intersection(*(sets[c] for c in non_empty))
        common_years = sorted(common_set)
        common_start = common_years[0] if common_years else None
        common_end = common_years[-1] if common_years else None
    else:
        common_years = []
        common_start = None
        common_end = None

    overlap_matrix: dict[str, dict[str, int]] = {}
    for c1 in codes:
        overlap_matrix[c1] = {}
        for c2 in codes:
            overlap_matrix[c1][c2] = len(sets[c1].intersection(sets[c2]))

    # Subconjunto recomendado: prueba quitar 0 o 1 estación corta si mejora la ventana común
    weights = thiessen_weights or {c: 1.0 / len(codes) for c in codes}
    best_subset = list(non_empty)
    best_years = list(common_years)
    best_score = sum(weights.get(c, 0.1) for c in best_subset) * len(best_years)

    if len(non_empty) >= 2 and len(common_years) < int(min_concurrent_years):
        for drop_c in non_empty:
            cand = [c for c in non_empty if c != drop_c]
            cand_years = sorted(set.intersection(*(sets[c] for c in cand)))
            score = sum(weights.get(c, 0.1) for c in cand) * len(cand_years)
            if len(cand_years) >= int(min_concurrent_years) and score > best_score:
                best_subset = cand
                best_years = cand_years
                best_score = score

    n_common = len(common_years)
    single_station = (len(codes) == 1)
    if single_station:
        status = "ESTACION_UNICA"
    elif n_common >= 20:
        status = "OPTIMO"
    elif n_common >= 10:
        status = "ACEPTABLE"
    else:
        status = "INSUFICIENTE"

    return {
        "single_station": single_station,
        "common_start_year": common_start,
        "common_end_year": common_end,
        "common_years_count": n_common,
        "common_years": common_years,
        "overlap_matrix": overlap_matrix,
        "recommended_codes": best_subset,
        "recommended_window": (
            [best_years[0], best_years[-1], len(best_years)] if best_years else None
        ),
        "status": status,
    }


@dataclass
class StationQCReport:
    """Resultado completo de depuración y control de calidad de una estación."""

    station_code: str
    station_name: str
    variable: str
    unit: str
    analysis_type: str
    source_origin: str
    start_year: Optional[int]
    end_year: Optional[int]
    missing_summary: dict
    build_info: dict
    fill_summary: dict
    mgbt: dict
    pettitt: dict
    double_mass: dict
    matriz_original: pd.DataFrame = field(repr=False)
    matriz_rellena: pd.DataFrame = field(repr=False)
    mascara_nan: pd.DataFrame = field(repr=False)
    ams_original: pd.DataFrame = field(repr=False)
    ams_clean: pd.DataFrame = field(repr=False)

    def to_summary_dict(self) -> dict:
        hm_years = [int(y) for y in self.matriz_rellena.index] if not self.matriz_rellena.empty else []
        hm_vals = [
            [None if pd.isna(v) else round(float(v), 2) for v in row]
            for row in self.matriz_rellena.to_numpy()
        ] if hm_years else []
        hm_mask = [
            [bool(b) for b in row]
            for row in self.mascara_nan.to_numpy()
        ] if hm_years else []

        return {
            "station_code": self.station_code,
            "station_name": self.station_name,
            "variable": self.variable,
            "unit": self.unit,
            "analysis_type": self.analysis_type,
            "source_origin": self.source_origin,
            "start_year": self.start_year,
            "end_year": self.end_year,
            "total_years": self.missing_summary["total_years"],
            "valid_years_count": self.missing_summary["valid_years_count"],
            "valid_years": self.missing_summary["valid_years"],
            "excluded_years": self.missing_summary["excluded_years"],
            "missing_global_pct": self.missing_summary["missing_global_pct"],
            "missing_by_year_pct": self.missing_summary["missing_by_year_pct"],
            "cumple_ideam": self.missing_summary["cumple_ideam"],
            "status": self.missing_summary["status"],
            "rejection_reason": self.missing_summary.get("rejection_reason", ""),
            "incomplete_months_masked": self.build_info["incomplete_months_masked"],
            "physical_outliers_removed": self.build_info["physical_outliers_removed"],
            "omitted_zeros_detected": bool(self.build_info.get("omitted_zeros_detected", False)),
            "median_days_per_month": float(self.build_info.get("median_days_per_month", 0.0)),
            "zero_ratio_pct": float(self.build_info.get("zero_ratio_pct", 0.0)),
            "fill_summary": self.fill_summary,
            "mgbt_outlier_years": self.mgbt["outlier_years"],
            "mgbt_details": self.mgbt["details"],
            "pettitt": self.pettitt,
            "double_mass": {
                "r2": self.double_mass["r2"],
                "slope_change_pct": self.double_mass["slope_change_pct"],
                "consistent": self.double_mass["consistent"],
                "note": self.double_mass["note"],
                "years": self.double_mass["years"],
                "cum_base": self.double_mass["cum_base"],
                "cum_station": self.double_mass["cum_station"],
            },
            "ams_clean_count": int(len(self.ams_clean)),
            "monthly_heatmap": {
                "years": hm_years,
                "values": hm_vals,
                "imputed_mask": hm_mask,
            },
        }


class HydroQualityController:
    """Orquestador QA/QC multi-estación para el Sprint 2 de HydroTorrens."""

    @staticmethod
    def run_qc_suite(
        series_map: dict[str, StationTimeSeries],
        *,
        thiessen_weights: Optional[dict[str, float]] = None,
        umbral_faltantes: float = 15.0,
        max_missing_days_per_month: int = 10,
        max_missing_months_per_year: int = 2,
        fill_method: str = "spatial_regression",
        min_r2_fill: float = 0.70,
        mgbt_alpha: float = 0.10,
        max_physical_precip_mm: float = 400.0,
        zero_omission_mode: str = "auto",
    ) -> dict:
        """
        Ejecuta todo el pipeline QA/QC sobre un conjunto de series de estaciones.
        """
        if not series_map:
            raise ValueError("No hay series temporales cargadas para ejecutar el control de calidad.")

        matrices_orig: dict[str, pd.DataFrame] = {}
        build_infos: dict[str, dict] = {}
        missing_summaries: dict[str, dict] = {}

        # Paso 1: Matriz mensual con conteo previo de días válidos y análisis de faltantes
        for code, ts in series_map.items():
            max_phys = max_physical_precip_mm if ts.variable == "Precipitación" else None
            min_phys = 0.0 if ts.variable in ("Precipitación", "Caudal", "Humedad") else None
            mat, binfo = build_monthly_matrix(
                ts.df,
                mode=ts.analysis_type,
                max_missing_days_per_month=max_missing_days_per_month,
                min_physical=min_phys,
                max_physical=max_phys,
                zero_omission_mode=zero_omission_mode,
            )
            matrices_orig[code] = mat
            build_infos[code] = binfo
            missing_summaries[code] = analyze_missing_data(
                mat,
                umbral_faltantes=umbral_faltantes,
                max_missing_months_per_year=max_missing_months_per_year,
            )

        # Separar estaciones aceptadas (APROBADO / REVISION) de las rechazadas
        # bajo el criterio estricto IDEAM/OMM para evitar que series incompletas
        # contaminen las regresiones espaciales, la curva de doble masa o la ventana común.
        accepted_codes = sorted(
            c for c in series_map if missing_summaries[c]["status"] != "RECHAZADO"
        )
        rejected_codes = sorted(
            c for c in series_map if missing_summaries[c]["status"] == "RECHAZADO"
        )
        ref_matrices = (
            {c: matrices_orig[c] for c in accepted_codes}
            if len(accepted_codes) >= 2
            else matrices_orig
        )

        # Paso 2: Relleno trazable multi-estación + AMS + MGBT
        filled_mats: dict[str, pd.DataFrame] = {}
        nan_masks: dict[str, pd.DataFrame] = {}
        fill_summaries: dict[str, dict] = {}
        ams_orig_map: dict[str, pd.DataFrame] = {}
        mgbt_map: dict[str, dict] = {}
        ams_clean_map: dict[str, pd.DataFrame] = {}

        for code, ts in series_map.items():
            allow_neg = ts.variable == "Temperatura"
            pool_for_code = ref_matrices if code in ref_matrices else {**ref_matrices, code: matrices_orig[code]}
            filled, mask_nan, fsum = fill_monthly_matrix(
                code,
                pool_for_code,
                method=fill_method,
                min_r2=min_r2_fill,
                allow_negative=allow_neg,
            )
            filled_mats[code] = filled
            nan_masks[code] = mask_nan
            fill_summaries[code] = fsum

            ams_orig = extract_ams(
                filled,
                mode=ts.analysis_type,
                valid_years=missing_summaries[code]["valid_years"],
            )
            ams_orig_map[code] = ams_orig

            if ts.analysis_type == "max":
                mgbt_res = detect_low_outliers_mgbt(ams_orig, alpha=mgbt_alpha)
            else:
                mgbt_res = {
                    "outlier_years": [],
                    "details": [],
                    "ams_clean": ams_orig.copy(),
                    "alpha": float(mgbt_alpha),
                }
            mgbt_map[code] = mgbt_res
            ams_clean_map[code] = mgbt_res["ams_clean"]

        # Paso 3: Homogeneidad (Pettitt), Doble Masa y consistencia temporal concurrente
        valid_years_all = {
            code: missing_summaries[code]["valid_years"] for code in series_map
        }
        temporal_before = analyze_temporal_consistency(
            valid_years_all, thiessen_weights=thiessen_weights
        )

        if accepted_codes:
            valid_years_active = {c: valid_years_all[c] for c in accepted_codes}
            active_weights = None
            if thiessen_weights:
                raw_w = {c: float(thiessen_weights.get(c, 0.0)) for c in accepted_codes}
                tot_w = sum(raw_w.values())
                if tot_w > 0:
                    active_weights = {c: v / tot_w for c, v in raw_w.items()}
            temporal = analyze_temporal_consistency(
                valid_years_active, thiessen_weights=active_weights
            )
        else:
            temporal = dict(temporal_before)

        temporal["active_codes"] = list(accepted_codes)
        temporal["rejected_codes"] = list(rejected_codes)
        temporal["rejected_details"] = [
            {
                "code": c,
                "station_name": series_map[c].station_name,
                "missing_global_pct": float(missing_summaries[c]["missing_global_pct"]),
                "valid_years_count": int(missing_summaries[c]["valid_years_count"]),
                "reason": str(missing_summaries[c].get("rejection_reason", "")),
            }
            for c in rejected_codes
        ]
        temporal["temporal_before_qc"] = {
            "common_start_year": temporal_before.get("common_start_year"),
            "common_end_year": temporal_before.get("common_end_year"),
            "common_years_count": int(temporal_before.get("common_years_count", 0)),
            "status": temporal_before.get("status"),
        }

        ref_ams_map = (
            {c: ams_clean_map[c] for c in accepted_codes}
            if len(accepted_codes) >= 2
            else ams_clean_map
        )

        reports: dict[str, StationQCReport] = {}
        for code, ts in series_map.items():
            mat = matrices_orig[code]
            start_yr = int(mat.index.min()) if not mat.empty else None
            end_yr = int(mat.index.max()) if not mat.empty else None
            pet = pettitt_test(ams_clean_map[code])
            dm_pool = ref_ams_map if code in ref_ams_map else {**ref_ams_map, code: ams_clean_map[code]}
            dmc = double_mass_curve(code, dm_pool)

            reports[code] = StationQCReport(
                station_code=code,
                station_name=ts.station_name,
                variable=ts.variable,
                unit=ts.unit,
                analysis_type=ts.analysis_type,
                source_origin=ts.source_origin,
                start_year=start_yr,
                end_year=end_yr,
                missing_summary=missing_summaries[code],
                build_info=build_infos[code],
                fill_summary=fill_summaries[code],
                mgbt=mgbt_map[code],
                pettitt=pet,
                double_mass=dmc,
                matriz_original=mat,
                matriz_rellena=filled_mats[code],
                mascara_nan=nan_masks[code],
                ams_original=ams_orig_map[code],
                ams_clean=ams_clean_map[code],
            )

        return {
            "parameters": {
                "umbral_faltantes": float(umbral_faltantes),
                "max_missing_days_per_month": int(max_missing_days_per_month),
                "max_missing_months_per_year": int(max_missing_months_per_year),
                "fill_method": fill_method,
                "min_r2_fill": float(min_r2_fill),
                "mgbt_alpha": float(mgbt_alpha),
                "zero_omission_mode": zero_omission_mode,
            },
            "temporal_consistency": temporal,
            "reports": reports,
            "summary_by_station": {c: r.to_summary_dict() for c, r in reports.items()},
        }
