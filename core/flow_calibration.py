# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Motor de Calibración y Validación Hidrométrica con Caudales Observados (Paso 7)
 Archivo: core/flow_calibration.py
 Autor: Edison Osvaldo Olaya Cortes (HydroTorrens — PyQGIS 4 / Qt6)

 Funcionalidades científicas (nivel Q1/Q2):
   1. Ingesta flexible de series de caudal observadas en formato DHIME IDEAM
      (CodigoEstacion, NombreEstacion, Variable, Parametro, Fecha, Unidad,
      Valor, NivelAprobacion) y CSV/XLSX internacionales genéricos.
   2. Detección automática de la temporalidad y tipo de parámetro del archivo
      (máximo instantáneo, máximo diario, medio diario, máximo mensual o AMS).
   3. Control de calidad QA/QC, extracción de Serie de Máximos Anuales (AMS),
      detección de atípicos (MGBT / Bulletin 17C) y pruebas de estacionariedad
      (Mann-Kendall con pendiente de Sen y prueba de cambio de Pettitt).
   4. Análisis de Frecuencias Hidrométricas (11 distribuciones de extremos,
      L-momentos, ranking por cola superior AR2 + AD + KS + AIC y bandas de
      confianza al 95 % por bootstrap paramétrico).
   5. Contraste cuantitativo contra modelos del Paso 6 (Agregado: HU Clark,
      HU SCS, HU Snyder, Racional; y Semi-distribuido en cierre Out o nodo
      interno J_k) mediante PBIAS, RMSE, NRMSE, NSE, KGE y cobertura IC-95 %.
   6. Optimización física acotada (calibración guiada de CN y almacenamiento
      Clark ρ = R/(Tc+R) o PRF SCS) y síntesis multidisciplinar integrada con
      los Pasos 3 (cobertura/suelos), 4 (morfometría), 5 (lluvias) y 6.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import logging
import math
import os
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd
from scipy import stats
from scipy.optimize import minimize

from .frequency_analysis import (
    RETURN_PERIODS,
    fit_ams_max_distributions,
)
from .unit_hydrographs import (
    apply_scs_cn_losses,
    build_alternating_block_hyetograph,
    build_clark_unit_hydrograph,
    build_scs_unit_hydrograph,
)

_LOGGER = logging.getLogger(__name__)


TEMPORALITY_META: dict[str, dict[str, Any]] = {
    "instantaneous_max": {
        "label_es": "Caudal máximo instantáneo",
        "label_en": "Instantaneous peak discharge",
        "needs_peak_factor": False,
        "min_obs_per_year": 1,
    },
    "daily_max": {
        "label_es": "Caudal máximo diario",
        "label_en": "Daily maximum discharge",
        "needs_peak_factor": True,
        "min_obs_per_year": 180,
    },
    "daily_mean": {
        "label_es": "Caudal medio diario",
        "label_en": "Daily mean discharge",
        "needs_peak_factor": True,
        "min_obs_per_year": 250,
    },
    "monthly_max": {
        "label_es": "Caudal máximo mensual",
        "label_en": "Monthly maximum discharge",
        "needs_peak_factor": True,
        "min_obs_per_year": 8,
    },
    "annual_max": {
        "label_es": "Serie anual de caudales máximos (AMS)",
        "label_en": "Annual maximum discharge series (AMS)",
        "needs_peak_factor": False,
        "min_obs_per_year": 1,
    },
}


def _norm_col(name: str) -> str:
    txt = str(name or "").strip().lower()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ñ", "n")):
        txt = txt.replace(a, b)
    return "".join(ch for ch in txt if ch.isalnum())


def _find_col(df: pd.DataFrame, candidates: tuple[str, ...]) -> Optional[str]:
    norm_map = {_norm_col(c): c for c in df.columns}
    for cand in candidates:
        if cand in norm_map:
            return norm_map[cand]
    for cand in candidates:
        for nk, orig in norm_map.items():
            if cand in nk:
                return orig
    return None


def _detect_temporality(param_text: str, dates: pd.Series) -> tuple[str, str]:
    """Detecta la temporalidad a partir de la columna Parametro (DHIME) y la cadencia de fechas."""
    pt = str(param_text or "").strip().lower()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u")):
        pt = pt.replace(a, b)

    if "instantan" in pt or "pico" in pt or "peak" in pt:
        return "instantaneous_max", f"Detectado por parámetro ('{param_text}')"
    if "mensual" in pt or "monthly" in pt:
        return "monthly_max", f"Detectado por parámetro ('{param_text}')"
    if ("max" in pt or "maximo" in pt) and ("diar" in pt or "daily" in pt):
        return "daily_max", f"Detectado por parámetro ('{param_text}')"
    if ("medio" in pt or "mean" in pt or "prom" in pt) and ("diar" in pt or "daily" in pt):
        return "daily_mean", f"Detectado por parámetro ('{param_text}')"
    if "anual" in pt or "annual" in pt or "ams" in pt:
        return "annual_max", f"Detectado por parámetro ('{param_text}')"

    # Inferir por cadencia mediana entre fechas únicas ordenadas
    dts = pd.Series(pd.to_datetime(dates, errors="coerce")).dropna().drop_duplicates().sort_values()
    if len(dts) >= 3:
        diffs = dts.diff().dt.total_seconds().dropna() / 86400.0
        med_d = float(np.median(diffs)) if len(diffs) > 0 else 1.0
        if med_d >= 250.0:
            return "annual_max", f"Inferido por cadencia temporal (Δt mediano = {med_d:.0f} d)"
        if med_d >= 20.0:
            return "monthly_max", f"Inferido por cadencia temporal (Δt mediano = {med_d:.1f} d)"
        if med_d <= 3.0:
            return "daily_max", f"Inferido por cadencia temporal (Δt mediano = {med_d:.1f} d)"
    return "daily_max", "Temporalidad diaria por defecto"


def parse_discharge_file(file_path: str | Path) -> list[dict[str, Any]]:
    """
    Lee un archivo CSV o XLSX de caudales observados (formato DHIME IDEAM o genérico)
    y retorna una lista de diccionarios (uno por estación encontrada en el archivo).
    """
    p = Path(file_path)
    if not p.is_file():
        raise FileNotFoundError(f"No se encontró el archivo de caudales: {p.as_posix()}")

    ext = p.suffix.lower()
    df: Optional[pd.DataFrame] = None
    if ext in (".xlsx", ".xls"):
        df = pd.read_excel(p)
    else:
        last_err: Optional[Exception] = None
        for enc in ("utf-8-sig", "utf-8", "latin-1"):
            for sep in (None, ",", ";", "\t"):
                try:
                    tmp = pd.read_csv(p, encoding=enc, sep=sep, engine="python")
                    if tmp is not None and len(tmp.columns) >= 2:
                        df = tmp
                        break
                except Exception as exc:
                    last_err = exc
            if df is not None:
                break
        if df is None:
            raise ValueError(f"No se pudo leer el archivo CSV '{p.name}': {last_err}")

    if df.empty:
        raise ValueError(f"El archivo '{p.name}' no contiene registros.")

    col_date = _find_col(df, ("fecha", "date", "datetime", "fechahora", "anio", "year"))
    col_val = _find_col(df, ("valor", "caudal", "discharge", "flow", "qm3s", "qmax", "value", "q"))
    if col_date is None or col_val is None:
        raise ValueError(
            "No se identificaron columnas de Fecha y Valor/Caudal. "
            f"Columnas halladas: {', '.join(str(c) for c in df.columns)}"
        )

    col_code = _find_col(df, ("codigoestacion", "codigo", "stationid", "code", "idestacion"))
    col_name = _find_col(df, ("nombreestacion", "estacion", "stationname", "station", "nombre"))
    col_param = _find_col(df, ("parametro", "parameter", "variable", "tipo"))
    col_unit = _find_col(df, ("unidad", "unit", "unidades"))

    work = df.copy()
    # Soportar columna de solo año (ej. 1980, 1981...) o fechas ISO / DD/MM/YYYY
    raw_dates = work[col_date]
    if pd.api.types.is_numeric_dtype(raw_dates) and raw_dates.dropna().between(1900, 2150).all():
        work["_dt"] = pd.to_datetime(raw_dates.astype(int).astype(str) + "-06-15", errors="coerce")
    else:
        work["_dt"] = pd.to_datetime(raw_dates, errors="coerce")
        if work["_dt"].isna().mean() > 0.5:
            work["_dt"] = pd.to_datetime(raw_dates, dayfirst=True, errors="coerce")

    val_s = work[col_val].astype(str).str.replace(",", ".", regex=False).str.strip()
    work["_val"] = pd.to_numeric(val_s, errors="coerce")
    work = work.dropna(subset=["_dt", "_val"]).copy()
    work = work[work["_val"] > 0.0].copy()
    if work.empty:
        raise ValueError(f"El archivo '{p.name}' no contiene registros positivos válidos de caudal.")

    # Convertir L/s a m³/s si la unidad explícita lo indica
    unit_raw = str(work[col_unit].dropna().iloc[0]).strip() if (col_unit and not work[col_unit].dropna().empty) else "m³/s"
    unit_norm = unit_raw.lower().replace(" ", "")
    converted_ls = False
    if unit_norm in ("l/s", "lps", "litros/s", "l/seg"):
        work["_val"] = work["_val"] / 1000.0
        unit_raw = "m³/s (convertido desde L/s)"
        converted_ls = True

    if col_code is not None:
        work["_code"] = work[col_code].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    else:
        work["_code"] = p.stem[:24]

    stations_out: list[dict[str, Any]] = []
    for st_code, grp in work.groupby("_code", sort=True):
        st_name = (
            str(grp[col_name].dropna().iloc[0]).strip()
            if (col_name and not grp[col_name].dropna().empty)
            else f"Estación {st_code}"
        )
        param_txt = (
            str(grp[col_param].dropna().iloc[0]).strip()
            if (col_param and not grp[col_param].dropna().empty)
            else ""
        )
        temp_code, temp_reason = _detect_temporality(param_txt, grp["_dt"])
        t_meta = TEMPORALITY_META.get(temp_code, TEMPORALITY_META["daily_max"])

        records = [
            {"date": dt.strftime("%Y-%m-%d"), "year": int(dt.year), "month": int(dt.month), "q_m3s": round(float(v), 4)}
            for dt, v in zip(grp["_dt"], grp["_val"])
        ]
        stations_out.append({
            "station_code": str(st_code),
            "station_name": st_name,
            "source_file": p.name,
            "source_path": p.as_posix(),
            "parameter_raw": param_txt or t_meta["label_es"],
            "unit": unit_raw,
            "converted_from_ls": converted_ls,
            "temporality_code": temp_code,
            "temporality_label": t_meta["label_es"],
            "temporality_reason": temp_reason,
            "needs_peak_factor": bool(t_meta["needs_peak_factor"]),
            "n_raw_records": len(records),
            "start_date": records[0]["date"],
            "end_date": records[-1]["date"],
            "records": records,
        })
    return stations_out


def fuller_peak_factor(area_km2: float) -> float:
    """Factor de Fuller (1914) para convertir caudal medio/máximo diario a pico instantáneo."""
    a = max(0.5, float(area_km2))
    return round(1.0 + 2.66 * (a ** -0.30), 4)


def mann_kendall_test(years: np.ndarray, values: np.ndarray) -> dict[str, Any]:
    """Prueba no paramétrica de tendencia Mann-Kendall + pendiente de Theil-Sen."""
    x = np.asarray(values, dtype=float)
    t = np.asarray(years, dtype=float)
    n = len(x)
    if n < 5:
        return {"available": False, "z_stat": None, "p_value": None, "sen_slope_per_yr": None, "trend_label": "Serie corta (< 5 años)"}

    s = 0
    slopes: list[float] = []
    for i in range(n - 1):
        diff_x = x[i + 1 :] - x[i]
        diff_t = t[i + 1 :] - t[i]
        s += int(np.sum(np.sign(diff_x)))
        valid_dt = diff_t > 0
        if np.any(valid_dt):
            slopes.extend((diff_x[valid_dt] / diff_t[valid_dt]).tolist())

    # Corrección de varianza por empates
    _, tie_counts = np.unique(x, return_counts=True)
    tie_corr = float(np.sum(tie_counts * (tie_counts - 1) * (2 * tie_counts + 5)))
    var_s = (n * (n - 1) * (2 * n + 5) - tie_corr) / 18.0
    if var_s <= 0.0:
        z = 0.0
    elif s > 0:
        z = (s - 1.0) / math.sqrt(var_s)
    elif s < 0:
        z = (s + 1.0) / math.sqrt(var_s)
    else:
        z = 0.0

    p_val = float(2.0 * (1.0 - stats.norm.cdf(abs(z))))
    sen = float(np.median(slopes)) if slopes else 0.0
    if p_val < 0.05:
        lbl = "Tendencia creciente significativa (p < 0.05)" if z > 0 else "Tendencia decreciente significativa (p < 0.05)"
    else:
        lbl = "Estacionaria (sin tendencia significativa, p ≥ 0.05)"

    return {
        "available": True,
        "s_stat": int(s),
        "z_stat": round(float(z), 3),
        "p_value": round(p_val, 4),
        "sen_slope_per_yr": round(sen, 4),
        "sen_slope_per_decade": round(sen * 10.0, 3),
        "significant": bool(p_val < 0.05),
        "trend_label": lbl,
    }


def pettitt_change_point_test(years: np.ndarray, values: np.ndarray) -> dict[str, Any]:
    """Prueba no paramétrica de Pettitt (1979) para detección de punto de cambio en la media."""
    x = np.asarray(values, dtype=float)
    y = np.asarray(years, dtype=int)
    n = len(x)
    if n < 8:
        return {"available": False, "p_value": None, "change_year": None, "status": "Serie corta (< 8 años)"}

    u_vals = np.zeros(n - 1, dtype=float)
    for k in range(1, n):
        diff = np.sign(x[:k, None] - x[None, k:])
        u_vals[k - 1] = float(np.sum(diff))
    idx_max = int(np.argmax(np.abs(u_vals)))
    k_stat = float(abs(u_vals[idx_max]))
    p_val = float(min(1.0, 2.0 * math.exp((-6.0 * (k_stat ** 2)) / ((n ** 3) + (n ** 2)))))
    chg_yr = int(y[idx_max])
    mean_pre = float(np.mean(x[: idx_max + 1]))
    mean_post = float(np.mean(x[idx_max + 1 :]))
    return {
        "available": True,
        "k_stat": round(k_stat, 1),
        "p_value": round(p_val, 4),
        "change_year": chg_yr,
        "mean_before": round(mean_pre, 2),
        "mean_after": round(mean_post, 2),
        "homogeneous": bool(p_val >= 0.05),
        "status": "Homogénea (p ≥ 0.05)" if p_val >= 0.05 else f"Posible cambio en {chg_yr} (p = {p_val:.3f})",
    }


def mgbt_outlier_screen(years: np.ndarray, values: np.ndarray) -> dict[str, Any]:
    """Cribado de valores atípicos bajos y altos (Grubbs-Beck / USGS Bulletin 17C)."""
    x = np.asarray(values, dtype=float)
    y = np.asarray(years, dtype=int)
    n = len(x)
    if n < 6:
        return {"low_outliers": [], "high_outliers": [], "low_threshold": None, "high_threshold": None}

    lx = np.log10(np.maximum(x, 1e-6))
    mu = float(np.mean(lx))
    sd = float(np.std(lx, ddof=1))
    # Factor K_n de Grubbs-Beck (aproximación USGS Bulletin 17B/17C)
    k_n = -0.9043 + 3.345 * math.sqrt(math.log10(n)) - 0.4046 * math.log10(n)
    lo_thr = 10.0 ** (mu - k_n * sd)
    hi_thr = 10.0 ** (mu + k_n * sd)

    low_list = [
        {"year": int(yr), "value": round(float(val), 2)}
        for yr, val in zip(y, x)
        if val < lo_thr
    ]
    high_list = [
        {"year": int(yr), "value": round(float(val), 2)}
        for yr, val in zip(y, x)
        if val > hi_thr
    ]
    return {
        "low_outliers": low_list,
        "high_outliers": high_list,
        "low_threshold": round(float(lo_thr), 2),
        "high_threshold": round(float(hi_thr), 2),
    }


def extract_annual_max_series(
    station_data: dict[str, Any],
    *,
    min_months_per_year: int = 8,
    exclude_low_outliers: bool = True,
    peak_factor: float = 1.0,
) -> dict[str, Any]:
    """
    Extrae la Serie de Máximos Anuales (AMS) de caudal con control de completitud anual,
    cribado MGBT y aplicación opcional de factor de pico instantáneo.
    """
    recs = station_data.get("records") or []
    if not recs:
        raise ValueError("La estación de caudales no contiene registros válidos.")

    temp_code = str(station_data.get("temporality_code") or "daily_max")
    df = pd.DataFrame(recs)

    ams_rows: list[dict[str, Any]] = []
    dropped_incomplete: list[dict[str, Any]] = []
    for yr, grp in df.groupby("year", sort=True):
        n_obs = len(grp)
        n_months = int(grp["month"].nunique())
        q_raw = float(grp["q_m3s"].max())
        date_max = str(grp.loc[grp["q_m3s"].idxmax(), "date"])
        # En series ya anuales o instantáneas no exigir 8 meses; en diarias/mensuales sí
        req_months = 1 if temp_code in ("annual_max", "instantaneous_max") else max(1, int(min_months_per_year))
        if n_months < req_months:
            dropped_incomplete.append({
                "year": int(yr),
                "q_raw_m3s": round(q_raw, 2),
                "months_present": n_months,
                "n_obs": n_obs,
                "reason": f"Año incompleto ({n_months}/{req_months} meses mínimos)",
            })
            continue
        ams_rows.append({
            "year": int(yr),
            "date_peak": date_max,
            "months_present": n_months,
            "n_obs": n_obs,
            "q_raw_m3s": round(q_raw, 3),
            "q_scaled_m3s": round(q_raw * float(peak_factor), 3),
        })

    if len(ams_rows) < 5:
        # Relajar exigencia si casi todos los años tienen pocos meses (p. ej. campaña de aforos estacional)
        ams_rows = []
        dropped_incomplete = []
        for yr, grp in df.groupby("year", sort=True):
            q_raw = float(grp["q_m3s"].max())
            date_max = str(grp.loc[grp["q_m3s"].idxmax(), "date"])
            ams_rows.append({
                "year": int(yr),
                "date_peak": date_max,
                "months_present": int(grp["month"].nunique()),
                "n_obs": len(grp),
                "q_raw_m3s": round(q_raw, 3),
                "q_scaled_m3s": round(q_raw * float(peak_factor), 3),
            })

    if len(ams_rows) < 5:
        raise ValueError(
            f"Solo se encontraron {len(ams_rows)} años válidos de caudal (mínimo requerido: 5 años para AFH)."
        )

    yrs_all = np.array([r["year"] for r in ams_rows], dtype=int)
    vals_all = np.array([r["q_scaled_m3s"] for r in ams_rows], dtype=float)
    mgbt = mgbt_outlier_screen(yrs_all, vals_all)

    low_yrs = {o["year"] for o in mgbt["low_outliers"]}
    dropped_outliers: list[dict[str, Any]] = []
    if exclude_low_outliers and low_yrs and (len(ams_rows) - len(low_yrs)) >= 5:
        kept = []
        for r in ams_rows:
            if r["year"] in low_yrs:
                dropped_outliers.append({
                    "year": r["year"],
                    "q_m3s": r["q_scaled_m3s"],
                    "reason": f"Atípico bajo MGBT (< {mgbt['low_threshold']:.1f} m³/s)",
                })
            else:
                kept.append(r)
        ams_rows = kept

    return {
        "ams_rows": ams_rows,
        "dropped_incomplete": dropped_incomplete,
        "dropped_low_outliers": dropped_outliers,
        "mgbt": mgbt,
        "peak_factor_applied": round(float(peak_factor), 4),
    }


def compute_calibration_metrics(
    q_obs_by_tr: dict[str, float],
    q_sim_by_tr: dict[str, float],
    ci_low_by_tr: Optional[dict[str, float]] = None,
    ci_high_by_tr: Optional[dict[str, float]] = None,
    eval_trs: tuple[int, ...] = (2, 5, 10, 25, 50, 100),
) -> dict[str, Any]:
    """
    Calcula métricas hidrológicas estándar sobre la curva de cuantiles Q(Tr):
    PBIAS (%), RMSE (m³/s), NRMSE (%), MAE, NSE, KGE (r, alpha, beta) y cobertura IC-95 %.
    """
    common = [
        str(tr)
        for tr in eval_trs
        if str(tr) in q_obs_by_tr and str(tr) in q_sim_by_tr
        and q_obs_by_tr[str(tr)] is not None and q_sim_by_tr[str(tr)] is not None
        and float(q_obs_by_tr[str(tr)]) > 0.0
    ]
    if len(common) < 2:
        common = sorted(
            [
                k for k in q_obs_by_tr
                if k in q_sim_by_tr and q_obs_by_tr[k] is not None and q_sim_by_tr[k] is not None and float(q_obs_by_tr[k]) > 0.0
            ],
            key=lambda s: int(float(s)),
        )
    if not common:
        return {"valid": False}

    obs = np.array([float(q_obs_by_tr[k]) for k in common], dtype=float)
    sim = np.array([float(q_sim_by_tr[k]) for k in common], dtype=float)
    err = sim - obs

    sum_obs = float(np.sum(obs))
    pbias = (100.0 * float(np.sum(err)) / sum_obs) if sum_obs > 1e-9 else 0.0
    rmse = float(np.sqrt(np.mean(err ** 2)))
    mean_obs = float(np.mean(obs))
    nrmse = (100.0 * rmse / mean_obs) if mean_obs > 1e-9 else 0.0
    mae = float(np.mean(np.abs(err)))

    denom_nse = float(np.sum((obs - mean_obs) ** 2))
    nse = (1.0 - float(np.sum(err ** 2)) / denom_nse) if denom_nse > 1e-9 else 0.0

    # Kling-Gupta Efficiency (Gupta et al., 2009)
    std_obs = float(np.std(obs, ddof=1)) if len(obs) >= 2 else 0.0
    std_sim = float(np.std(sim, ddof=1)) if len(sim) >= 2 else 0.0
    r_corr = float(np.corrcoef(obs, sim)[0, 1]) if (std_obs > 1e-9 and std_sim > 1e-9) else 1.0
    if not math.isfinite(r_corr):
        r_corr = 0.0
    alpha = (std_sim / std_obs) if std_obs > 1e-9 else 1.0
    beta = (float(np.mean(sim)) / mean_obs) if mean_obs > 1e-9 else 1.0
    kge = 1.0 - math.sqrt(((r_corr - 1.0) ** 2) + ((alpha - 1.0) ** 2) + ((beta - 1.0) ** 2))

    # Cobertura dentro del intervalo de confianza al 95 % de la estación
    in_ci = 0
    ci_total = 0
    if ci_low_by_tr and ci_high_by_tr:
        for k in common:
            lo = ci_low_by_tr.get(k)
            hi = ci_high_by_tr.get(k)
            if lo is not None and hi is not None:
                ci_total += 1
                if float(lo) <= float(q_sim_by_tr[k]) <= float(hi):
                    in_ci += 1
    ci_cov_pct = (100.0 * in_ci / ci_total) if ci_total > 0 else None

    abs_pb = abs(pbias)
    if abs_pb <= 15.0 and kge >= 0.75 and nse >= 0.70:
        rating = "Muy Bueno"
    elif abs_pb <= 25.0 and kge >= 0.60 and nse >= 0.50:
        rating = "Bueno"
    elif abs_pb <= 35.0 and kge >= 0.40:
        rating = "Satisfactorio"
    else:
        rating = "Requiere calibración"

    return {
        "valid": True,
        "trs_evaluated": [int(float(k)) for k in common],
        "pbias_pct": round(pbias, 1),
        "rmse_m3s": round(rmse, 2),
        "nrmse_pct": round(nrmse, 1),
        "mae_m3s": round(mae, 2),
        "nse": round(nse, 3),
        "kge": round(kge, 3),
        "kge_r": round(r_corr, 3),
        "kge_alpha": round(alpha, 3),
        "kge_beta": round(beta, 3),
        "ci95_in_count": in_ci,
        "ci95_total": ci_total,
        "ci95_coverage_pct": round(ci_cov_pct, 1) if ci_cov_pct is not None else None,
        "rating": rating,
    }


def _suggest_bounded_calibration(
    *,
    q_obs_by_tr: dict[str, float],
    ci_low: dict[str, float],
    ci_high: dict[str, float],
    rational_result: Optional[dict],
    idf_curve: Optional[dict],
    time_area_histogram: Optional[dict] = None,
) -> dict[str, Any]:
    """
    Ejecuta calibración física acotada (CN ± 8 y almacenamiento Clark ρ ∈ [0.25, 0.78]
    o PRF SCS ∈ [200, 600]) contra la curva de cuantiles observada Q_obs(Tr).
    """
    uh = (rational_result or {}).get("unit_hydrographs") or {}
    if not (uh.get("enabled") and idf_curve):
        return {"available": False, "reason": "Se requieren Hidrogramas Unitarios (Paso 6) e IDF (Paso 5) para optimización."}

    area_km2 = float(uh.get("area_km2") or (rational_result or {}).get("area_km2") or 0.0)
    tc_min = float(uh.get("tc_min") or (rational_result or {}).get("tc_min") or 0.0)
    dt_min = float(uh.get("dt_min") or 5.0)
    dur_min = float(uh.get("storm_duration_min") or max(60.0, tc_min))
    cn_base = float(uh.get("cn_amc2") or 72.0)
    amc = str(uh.get("amc") or "AMC-II")
    ia_ratio = float(uh.get("ia_ratio") or 0.20)
    if area_km2 <= 0.0 or tc_min <= 0.0:
        return {"available": False, "reason": "Área o Tc no disponibles para optimización."}

    uh_defs = uh.get("unit_hydrographs") or {}
    u_clk = uh_defs.get("clark_uh") or {}
    u_scs = uh_defs.get("scs_uh") or {}
    r_base = float(u_clk.get("r_min") or tc_min)
    rho_base = r_base / max(1e-6, tc_min + r_base)
    prf_base = int(u_scs.get("prf") or 484)

    eval_trs = [tr for tr in (2, 5, 10, 25, 50, 100) if str(tr) in q_obs_by_tr and float(q_obs_by_tr[str(tr)]) > 0.0]
    if len(eval_trs) < 3:
        return {"available": False, "reason": "Se requieren al menos 3 periodos de retorno observados."}

    # Precalcular hietogramas de Bloques Alternos para cada Tr (rápido y exacto)
    hyet_by_tr: dict[int, list[float]] = {}
    for tr in eval_trs:
        hy = build_alternating_block_hyetograph(idf_curve, int(tr), dur_min, dt_min)
        hyet_by_tr[tr] = list(hy["precip_mm"])
    obs_vec = np.array([float(q_obs_by_tr[str(tr)]) for tr in eval_trs], dtype=float)

    cn_lo = max(35.0, cn_base - 8.0)
    cn_hi = min(96.0, cn_base + 8.0)

    def _sim_clark_peaks(cn_v: float, rho_v: float, tr_list: list[int]) -> dict[str, float]:
        r_m = max(3.0, tc_min * (rho_v / max(0.05, 1.0 - rho_v)))
        uh_arr = np.asarray(
            build_clark_unit_hydrograph(
                area_km2, tc_min, r_m, dt_min, time_area_histogram=time_area_histogram
            )["ordinates_m3s_per_mm"],
            dtype=float,
        )
        out: dict[str, float] = {}
        for tr_i in tr_list:
            p_inc = hyet_by_tr.get(tr_i)
            if p_inc is None:
                p_inc = list(build_alternating_block_hyetograph(idf_curve, int(tr_i), dur_min, dt_min)["precip_mm"])
            pe = np.asarray(apply_scs_cn_losses(p_inc, cn_v, amc=amc, ia_ratio=ia_ratio)["pe_mm"], dtype=float)
            q_c = np.convolve(pe, uh_arr)
            out[str(tr_i)] = round(float(np.max(q_c)), 3)
        return out

    def _obj_clark(x: np.ndarray) -> float:
        cn_v = float(np.clip(x[0], cn_lo, cn_hi))
        rho_v = float(np.clip(x[1], 0.25, 0.78))
        sim_d = _sim_clark_peaks(cn_v, rho_v, eval_trs)
        sim_v = np.array([sim_d[str(tr)] for tr in eval_trs], dtype=float)
        rel_err = (sim_v - obs_vec) / np.maximum(obs_vec, 1e-3)
        # Regularización física suave para evitar alejarse innecesariamente de CN/rho base
        reg = 0.0008 * (((cn_v - cn_base) / 8.0) ** 2 + ((rho_v - rho_base) / 0.25) ** 2)
        return float(np.mean(rel_err ** 2) + reg)

    res_clk = minimize(
        _obj_clark,
        x0=np.array([cn_base, float(np.clip(rho_base, 0.25, 0.78))], dtype=float),
        method="Powell",
        bounds=[(cn_lo, cn_hi), (0.25, 0.78)],
        options={"maxiter": 40, "ftol": 1e-4},
    )
    cn_opt_c = round(float(np.clip(res_clk.x[0], cn_lo, cn_hi)), 2)
    rho_opt_c = round(float(np.clip(res_clk.x[1], 0.25, 0.78)), 3)
    r_opt_c = round(tc_min * (rho_opt_c / max(0.05, 1.0 - rho_opt_c)), 1)
    q_cal_clark = _sim_clark_peaks(cn_opt_c, rho_opt_c, list(RETURN_PERIODS))
    met_cal_clark = compute_calibration_metrics(q_obs_by_tr, q_cal_clark, ci_low, ci_high)

    # Optimización paralela para HU SCS (CN y PRF ∈ [200, 600])
    def _sim_scs_peaks(cn_v: float, prf_v: int, tr_list: list[int]) -> dict[str, float]:
        uh_arr = np.asarray(
            build_scs_unit_hydrograph(area_km2, tc_min, dt_min, prf=int(prf_v))["ordinates_m3s_per_mm"],
            dtype=float,
        )
        out: dict[str, float] = {}
        for tr_i in tr_list:
            p_inc = hyet_by_tr.get(tr_i)
            if p_inc is None:
                p_inc = list(build_alternating_block_hyetograph(idf_curve, int(tr_i), dur_min, dt_min)["precip_mm"])
            pe = np.asarray(apply_scs_cn_losses(p_inc, cn_v, amc=amc, ia_ratio=ia_ratio)["pe_mm"], dtype=float)
            q_c = np.convolve(pe, uh_arr)
            out[str(tr_i)] = round(float(np.max(q_c)), 3)
        return out

    def _obj_scs(x: np.ndarray) -> float:
        cn_v = float(np.clip(x[0], cn_lo, cn_hi))
        prf_v = int(round(float(np.clip(x[1], 200.0, 600.0))))
        sim_d = _sim_scs_peaks(cn_v, prf_v, eval_trs)
        sim_v = np.array([sim_d[str(tr)] for tr in eval_trs], dtype=float)
        rel_err = (sim_v - obs_vec) / np.maximum(obs_vec, 1e-3)
        reg = 0.0008 * (((cn_v - cn_base) / 8.0) ** 2 + ((prf_v - prf_base) / 150.0) ** 2)
        return float(np.mean(rel_err ** 2) + reg)

    res_scs = minimize(
        _obj_scs,
        x0=np.array([cn_base, float(np.clip(prf_base, 200, 600))], dtype=float),
        method="Powell",
        bounds=[(cn_lo, cn_hi), (200.0, 600.0)],
        options={"maxiter": 35, "ftol": 1e-4},
    )
    cn_opt_s = round(float(np.clip(res_scs.x[0], cn_lo, cn_hi)), 2)
    prf_opt_s = int(round(float(np.clip(res_scs.x[1], 200.0, 600.0))))
    q_cal_scs = _sim_scs_peaks(cn_opt_s, prf_opt_s, list(RETURN_PERIODS))
    met_cal_scs = compute_calibration_metrics(q_obs_by_tr, q_cal_scs, ci_low, ci_high)

    return {
        "available": True,
        "base_params": {
            "cn_amc2": round(cn_base, 2),
            "clark_r_ratio": round(rho_base, 3),
            "clark_r_min": round(r_base, 1),
            "scs_prf": int(prf_base),
        },
        "clark_calibrated": {
            "cn_amc2": cn_opt_c,
            "clark_r_ratio": rho_opt_c,
            "clark_r_min": r_opt_c,
            "delta_cn": round(cn_opt_c - cn_base, 2),
            "delta_rho": round(rho_opt_c - rho_base, 3),
            "quantiles_m3s": q_cal_clark,
            "metrics": met_cal_clark,
        },
        "scs_calibrated": {
            "cn_amc2": cn_opt_s,
            "scs_prf": prf_opt_s,
            "delta_cn": round(cn_opt_s - cn_base, 2),
            "delta_prf": int(prf_opt_s - prf_base),
            "quantiles_m3s": q_cal_scs,
            "metrics": met_cal_scs,
        },
    }


def build_multidisciplinary_synthesis(
    *,
    cal_result: dict[str, Any],
    land_cover_payload: Optional[dict] = None,
    morpho_payload: Optional[dict] = None,
    freq_payload: Optional[dict] = None,
    rational_result: Optional[dict] = None,
) -> dict[str, Any]:
    """
    Genera una interpretación hidrológica experta integrando los resultados reales
    de Cobertura/CN/Rugosidad (Paso 3), Morfometría/Tc (Paso 4), Pluviometría/IDF
    (Paso 5) y Modelación Agregada/Semi-distribuida (Paso 6).
    """
    st = cal_result.get("station") or {}
    afh = cal_result.get("frequency_analysis") or {}
    mk = cal_result.get("mann_kendall") or {}
    pet = cal_result.get("pettitt") or {}
    comps = cal_result.get("model_comparisons") or []
    best_m = comps[0] if comps else None
    target_node = str(cal_result.get("target_node") or "Out")

    n_yrs = int(afh.get("n_years") or 0)
    q100_obs = (afh.get("best_summary") or {}).get("quantiles", {}).get("100")
    ci_lo100 = (afh.get("ci_95_low") or {}).get("100")
    ci_hi100 = (afh.get("ci_95_high") or {}).get("100")
    best_dist = str(afh.get("best_distribution") or "—")

    # Extraer contexto real de Pasos 3, 4, 5 y 6 (cero cifras inventadas)
    basic = (morpho_payload or {}).get("basic") or {}
    relief = (morpho_payload or {}).get("relief") or {}
    shape = (morpho_payload or {}).get("shape") or {}
    mc = (morpho_payload or {}).get("main_channel") or {}
    area_km2 = float(
        basic.get("area_km2")
        or (rational_result or {}).get("area_km2")
        or cal_result.get("reference_area_km2")
        or 0.0
    )
    slope_pct = relief.get("mean_slope_percent")
    s_ch_pct = mc.get("slope_simple_pct")
    ff = shape.get("form_factor_ff")
    kc = shape.get("compactness_kc")

    cn_s = (land_cover_payload or {}).get("cn_summary") or {}
    rough_s = (land_cover_payload or {}).get("roughness_summary") or {}
    lc_stats = (land_cover_payload or {}).get("stats") or []
    top_lc = sorted(lc_stats, key=lambda r: float(r.get("percent") or 0.0), reverse=True)[:2]

    bq = (freq_payload or {}).get("basin_quantiles_24h_mm") or {}
    p100_24 = bq.get("100")
    n_rain_st = len((freq_payload or {}).get("station_afh") or {})

    paragraphs: list[str] = []

    # 1. Evaluación de la serie observada
    ci_txt = (
        f" (IC 95 %: {float(ci_lo100):.1f}–{float(ci_hi100):.1f} m³/s)"
        if (ci_lo100 is not None and ci_hi100 is not None)
        else ""
    )
    p1 = (
        f"La estación hidrométrica {st.get('station_code', '—')} ({st.get('station_name', '—')}), "
        f"evaluada en el nodo {target_node} a partir de registros de {str(st.get('temporality_label', '')).lower()}, "
        f"cuenta con n = {n_yrs} años válidos de caudales máximos anuales (media {afh.get('mean_24h_mm', 0):.1f} m³/s, "
        f"máximo observado {afh.get('max_24h_mm', 0):.1f} m³/s). La función de mejor ajuste por cola superior "
        f"(Anderson-Darling AR2, AD, KS y AIC) es {best_dist}, arrojando Q100 observado = "
        f"{float(q100_obs):.2f} m³/s{ci_txt}."
    )
    if mk.get("available"):
        p1 += f" La prueba de Mann-Kendall indica serie {str(mk.get('trend_label', '')).lower()} (Z = {mk['z_stat']}, p = {mk['p_value']:.3f}, pendiente de Sen = {mk['sen_slope_per_decade']:+.2f} m³/s por década)"
        if pet.get("available"):
            p1 += f" y la prueba de Pettitt reporta: {str(pet.get('status', '')).lower()}."
        else:
            p1 += "."
    paragraphs.append(p1)

    # 2. Contraste cuantitativo con modelos del Paso 6
    if best_m:
        m_met = best_m["metrics"]
        pb = float(m_met["pbias_pct"])
        sesgo_dir = "sobreestimación" if pb > 0 else ("subestimación" if pb < 0 else "sesgo nulo")
        p2 = (
            f"Al contrastar las curvas de frecuencia simuladas del Paso 6 frente a los cuantiles hidrométricos "
            f"observados, el modelo lluvia–escorrentía con mejor correspondencia es {best_m['model_label']} "
            f"(calificación Moriasi/Gupta: {m_met['rating']}, PBIAS = {pb:+.1f} % [{sesgo_dir}], "
            f"KGE = {m_met['kge']:.3f}, NSE = {m_met['nse']:.3f}, RMSE = {m_met['rmse_m3s']:.1f} m³/s"
        )
        if m_met.get("ci95_coverage_pct") is not None:
            p2 += f", {m_met['ci95_in_count']}/{m_met['ci95_total']} periodos de retorno dentro del IC 95 %"
        p2 += ")."
        sd_comp = next((c for c in comps if c.get("model_key") == "semidist"), None)
        if sd_comp and sd_comp["model_key"] != best_m["model_key"]:
            sd_pb = float(sd_comp["metrics"]["pbias_pct"])
            p2 += (
                f" Por su parte, el modelo Semi-distribuido presenta PBIAS = {sd_pb:+.1f} % "
                f"(KGE = {sd_comp['metrics']['kge']:.3f}), diferencia típicamente asociada en cauces de baja pendiente "
                "al tránsito en sección trapezoidal confinada sin laminación lateral por desborde en llanuras de inundación."
            )
        paragraphs.append(p2)

    # 3. Interpretación física cruzada con Pasos 3, 4 y 5
    phys_parts: list[str] = []
    if top_lc:
        lc_txt = " y ".join(f"{r.get('name', r.get('code'))} ({float(r.get('percent', 0)):.1f} %)" for r in top_lc)
        cn_txt = (
            f"con CN(AMC-II) = {float(cn_s['cn_amc2']):.2f} (HSG {cn_s.get('hsg', 'B')}, S = {float(cn_s.get('retention_s_mm', 0)):.1f} mm)"
            if cn_s.get("cn_amc2") is not None
            else ""
        )
        n_txt = (
            f" y rugosidad superficial media n̄ = {float(rough_s['weighted_n']):.3f}"
            if rough_s.get("weighted_n") is not None
            else ""
        )
        phys_parts.append(f"Desde la cobertura de la tierra (Paso 3), el dominio de {lc_txt} {cn_txt}{n_txt} controla la partición infiltración–escorrentía")
    if area_km2 > 0.0:
        qs_obs100 = (float(q100_obs) / area_km2) if q100_obs else None
        morph_bits = [f"A = {area_km2:.2f} km²"]
        if slope_pct is not None:
            morph_bits.append(f"pendiente media {float(slope_pct):.2f} %")
        if s_ch_pct is not None:
            morph_bits.append(f"pendiente de cauce {float(s_ch_pct):.3f} %")
        if ff is not None and kc is not None:
            morph_bits.append(f"Ff = {float(ff):.2f}, Kc = {float(kc):.2f}")
        qs_str = f" (rendimiento específico observado qs100 = {qs_obs100:.2f} m³/s/km²)" if qs_obs100 is not None else ""
        phys_parts.append(
            f"en conjunto con la morfometría del Paso 4 ({', '.join(morph_bits)}){qs_str}"
        )
    if n_rain_st > 0 and p100_24 is not None:
        phys_parts.append(
            f"y la forzante pluviométrica del Paso 5 ({n_rain_st} estación(es) depurada(s), P24h(100) areal = {float(p100_24):.1f} mm)"
        )
    if phys_parts:
        paragraphs.append("; ".join(phys_parts) + ".")

    # 4. Recomendaciones prácticas de diseño
    recs: list[str] = []
    if n_yrs >= 20:
        recs.append(
            f"Dado que la estación dispone de {n_yrs} años válidos (≥ 20 años), los cuantiles directos de frecuencia "
            f"hidrométrica ({best_dist}) constituyen la referencia empírica primaria para Tr ≤ 50–100 años en el nodo {target_node}."
        )
    else:
        recs.append(
            f"Debido a la longitud moderada/corta de la serie ({n_yrs} años < 20 años), la extrapolación a Tr ≥ 50–100 años "
            "presenta incertidumbre alta en el IC 95 %; se recomienda ponderar el aforo junto con el hidrograma lluvia–escorrentía calibrado."
        )
    if st.get("needs_peak_factor") and float(cal_result.get("peak_factor_applied", 1.0)) <= 1.001:
        f_sug = fuller_peak_factor(area_km2) if area_km2 > 0 else 1.15
        recs.append(
            f"La serie cargada corresponde a {str(st.get('temporality_label', '')).lower()} sin factor de pico instantáneo "
            f"(K = 1.00); en diseño hidráulico de puentes y obras críticas conviene verificar el margen instantáneo "
            f"(referencia de Fuller para {area_km2:.1f} km²: K ≈ {f_sug:.2f})."
        )
    if area_km2 > 250.0:
        recs.append(
            "Para macrocuencas (> 250 km²) con llanuras de inundación extensas, emplear el modelo lluvia–escorrentía calibrado "
            "(y el archivo .basin en HEC-HMS con secciones transversales compuestas o almacenamiento Modified Puls) "
            "para evaluar escenarios de cambio de uso de suelo y tormentas extremas."
        )
    if mk.get("significant"):
        recs.append(
            "Al detectarse tendencia estadísticamente significativa en Mann-Kendall (p < 0.05), se recomienda verificar "
            "posibles cambios de cobertura, intervención antrópica en el cauce o variabilidad climática no estacionaria."
        )

    return {
        "paragraphs": paragraphs,
        "recommendations": recs,
    }


class FlowCalibrationEngine:
    """Orquestador completo del Paso 7 (Calibración y Validación Hidrométrica Opcional)."""

    @staticmethod
    def run_calibration(
        *,
        station_data: dict[str, Any],
        rational_result: dict[str, Any],
        target_node: str = "Out",
        peak_factor_mode: str = "none",
        manual_peak_factor: float = 1.0,
        min_months_per_year: int = 8,
        exclude_low_outliers: bool = True,
        land_cover_payload: Optional[dict] = None,
        morpho_payload: Optional[dict] = None,
        freq_payload: Optional[dict] = None,
        idf_curve: Optional[dict] = None,
        time_area_histogram: Optional[dict] = None,
        bootstrap_n: int = 250,
    ) -> dict[str, Any]:
        """Ejecuta QA/QC, AFH de caudales, comparativa contra Paso 6 y optimización acotada."""
        sd_res = (rational_result or {}).get("semi_distributed") or {}
        sd_topo = sd_res.get("topology") or {}
        area_total = float((rational_result or {}).get("area_km2") or 0.0)

        # Determinar área tributaria efectiva del nodo evaluado (Out o nodo interno J_k)
        ref_area_km2 = area_total
        if target_node != "Out" and sd_topo.get("subbasins"):
            # Acumular área de subcuencas que drenan directa o indirectamente al target_node
            subs = sd_topo.get("subbasins") or []
            reaches = sd_topo.get("reaches") or []
            up_nodes = {target_node}
            changed = True
            while changed:
                changed = False
                for r in reaches:
                    if str(r.get("to_node")) in up_nodes and str(r.get("from_node")) not in up_nodes:
                        up_nodes.add(str(r.get("from_node")))
                        changed = True
            a_up = sum(float(sb.get("area_km2") or 0.0) for sb in subs if str(sb.get("outlet_node")) in up_nodes)
            if a_up > 0.0:
                ref_area_km2 = a_up

        if peak_factor_mode == "fuller":
            k_peak = fuller_peak_factor(ref_area_km2 if ref_area_km2 > 0 else 10.0)
            k_label = f"Fuller (1914): K = {k_peak:.3f} (A = {ref_area_km2:.1f} km²)"
        elif peak_factor_mode == "manual":
            k_peak = max(1.0, min(3.0, float(manual_peak_factor)))
            k_label = f"Factor manual: K = {k_peak:.3f}"
        else:
            k_peak = 1.0
            k_label = "Sin conversión (K = 1.00 — serie directa)"

        ams_pack = extract_annual_max_series(
            station_data,
            min_months_per_year=min_months_per_year,
            exclude_low_outliers=exclude_low_outliers,
            peak_factor=k_peak,
        )
        ams_rows = ams_pack["ams_rows"]
        yrs = np.array([r["year"] for r in ams_rows], dtype=int)
        vals = np.array([r["q_scaled_m3s"] for r in ams_rows], dtype=float)

        mk = mann_kendall_test(yrs, vals)
        pet = pettitt_change_point_test(yrs, vals)
        afh = fit_ams_max_distributions(
            vals,
            return_periods=RETURN_PERIODS,
            bootstrap_n=int(bootstrap_n),
            seed=42,
        )
        q_obs_by_tr = dict((afh.get("best_summary") or {}).get("quantiles") or {})
        ci_low = dict(afh.get("ci_95_low") or {})
        ci_high = dict(afh.get("ci_95_high") or {})

        # Recopilar curvas simuladas del Paso 6 aplicables al nodo seleccionado
        sim_models: list[tuple[str, str, dict[str, float]]] = []
        uh = (rational_result or {}).get("unit_hydrographs") or {}
        if target_node == "Out":
            if uh.get("enabled") and (uh.get("peak_rows") or []):
                p_uh = uh["peak_rows"]
                sim_models.append(("clark_uh", "HU Clark (MDE real)", {str(r["tr"]): float(r["q_clark_m3s"]) for r in p_uh}))
                sim_models.append(("scs_uh", f"HU SCS/NRCS (PRF={int(((uh.get('unit_hydrographs') or {}).get('scs_uh') or {}).get('prf') or 484)})", {str(r["tr"]): float(r["q_scs_m3s"]) for r in p_uh}))
                sim_models.append(("snyder_uh", "HU Snyder (USACE)", {str(r["tr"]): float(r["q_snyder_m3s"]) for r in p_uh}))
            if (area_total <= 5.0 or not uh.get("enabled")) and (rational_result.get("primary_rows") or []):
                sim_models.append((
                    "rational",
                    "Método Racional (Suárez 2001)",
                    {str(r["tr"]): float(r["q_m3s"]) for r in rational_result["primary_rows"]},
                ))

        if sd_res.get("enabled") and (sd_res.get("peak_rows") or []):
            sd_map: dict[str, float] = {}
            for r in sd_res["peak_rows"]:
                tr_s = str(r["tr"])
                if target_node == "Out":
                    sd_map[tr_s] = float(r["q_semi_m3s"])
                else:
                    jp = (r.get("junction_peaks_m3s") or {}).get(target_node)
                    if jp is not None:
                        sd_map[tr_s] = float(jp)
            if sd_map:
                lbl_sd = (
                    f"Semi-distribuido (Cierre Out, {sd_res.get('n_subbasins', 0)} subc.)"
                    if target_node == "Out"
                    else f"Semi-distribuido (Nodo interno {target_node})"
                )
                sim_models.append(("semidist", lbl_sd, sd_map))

        comparisons: list[dict[str, Any]] = []
        for m_key, m_lbl, q_map in sim_models:
            met = compute_calibration_metrics(q_obs_by_tr, q_map, ci_low, ci_high)
            if met.get("valid"):
                comparisons.append({
                    "model_key": m_key,
                    "model_label": m_lbl,
                    "quantiles_m3s": {k: round(float(v), 2) for k, v in q_map.items()},
                    "metrics": met,
                })

        # Ordenar por mejor desempeño global (menor |PBIAS| ponderado + mayor KGE)
        comparisons.sort(
            key=lambda c: (
                -float(c["metrics"]["kge"]),
                abs(float(c["metrics"]["pbias_pct"])),
            )
        )

        # Optimización física acotada (solo cuando se calibra el cierre Out con HU activos)
        opt_pack = (
            _suggest_bounded_calibration(
                q_obs_by_tr=q_obs_by_tr,
                ci_low=ci_low,
                ci_high=ci_high,
                rational_result=rational_result,
                idf_curve=idf_curve,
                time_area_histogram=time_area_histogram,
            )
            if target_node == "Out"
            else {"available": False, "reason": "Optimización automática global disponible para el cierre principal (Out)."}
        )

        # Compactar metadatos de estación (sin guardar miles de filas crudas en estudio.json)
        st_compact = {k: v for k, v in station_data.items() if k != "records"}
        payload: dict[str, Any] = {
            "enabled": True,
            "target_node": target_node,
            "reference_area_km2": round(ref_area_km2, 4),
            "station": st_compact,
            "peak_factor_mode": peak_factor_mode,
            "peak_factor_applied": round(k_peak, 4),
            "peak_factor_label": k_label,
            "ams_rows": ams_rows,
            "dropped_incomplete": ams_pack["dropped_incomplete"],
            "dropped_low_outliers": ams_pack["dropped_low_outliers"],
            "mgbt": ams_pack["mgbt"],
            "mann_kendall": mk,
            "pettitt": pet,
            "frequency_analysis": afh,
            "observed_quantiles_m3s": {k: round(float(v), 2) for k, v in q_obs_by_tr.items()},
            "ci_95_low_m3s": {k: round(float(v), 2) for k, v in ci_low.items()},
            "ci_95_high_m3s": {k: round(float(v), 2) for k, v in ci_high.items()},
            "model_comparisons": comparisons,
            "optimization": opt_pack,
        }
        payload["synthesis"] = build_multidisciplinary_synthesis(
            cal_result=payload,
            land_cover_payload=land_cover_payload,
            morpho_payload=morpho_payload,
            freq_payload=freq_payload,
            rational_result=rational_result,
        )
        return payload
