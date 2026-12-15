# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Análisis de Frecuencia de Precipitación Máxima (24 h) y Curvas IDF: HydroTorrens
 Archivo: core/frequency_analysis.py

 Porta, depura y corrige el motor estadístico de AFM_PY (1_station) para
 estudios de precipitación máxima diaria (24 h) a escala de estación y de
 cuenca (100 % Python puro sobre NumPy, Pandas y SciPy):
   - 11 distribuciones de máximos (Log-Normal 2P/3P, Exponencial, Gamma 2P,
     Pearson III, Log-Pearson III CORREGIDA con envoltorio exponencial y
     jacobiano 1/x, Gumbel Max, EV-2 Fréchet, GEV Max, Weibull, Pareto 3P).
   - L-momentos (Hosking, 1990) y probabilidad condicional p0 (USGS B17B/17C).
   - Bondad de ajuste: Chi-cuadrado con Sturges y pooling automático Cochran
     (Ei >= 5), Kolmogorov-Smirnov, Anderson-Darling, AIC y BIC.
   - Selección objetiva por puntaje compuesto de rangos (KS + AD + AIC) e
     intervalos de confianza al 95 % por bootstrap paramétrico.
   - Generación Dual de Curvas IDF:
       1. Desde cuantiles P24h(Tr) de la mejor distribución + Factores de
          Campos (1978) en [60, 1440] min + salvaguarda sub-horaria Bell (1969)
          para t < 60 min (evitando saturación en f = 0.30).
       2. Método Simplificado Regional INVIAS (Vargas & Díaz-Granados, R1-R4)
          ponderando intensidades ik(t, Tr) por estación (nunca promediando
          exponentes no lineales a, b, c, d).
       3. Ajuste de ecuación potencial i = K * T^m / t^n con R² y RMSE.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import logging
import math
from typing import Callable, Optional
import warnings

_LOGGER = logging.getLogger(__name__)

import numpy as np
import pandas as pd
from scipy import stats
from scipy.optimize import minimize

from .station_catalog import NOMBRE_REGION_INVIAS, PARAMETROS_REGIONALES_INVIAS


RETURN_PERIODS: tuple[int, ...] = (2, 5, 10, 15, 20, 25, 50, 100, 200, 500)
DEFAULT_IDF_DURATIONS_MIN: tuple[int, ...] = (
    5, 10, 15, 30, 45, 60, 120, 180, 240, 360, 480, 720, 1080, 1440
)

# Factores de reducción lluvia-duración (Campos, 1978) válidos para [60, 1440] min
FACTORES_CAMPOS_1978: dict[int, float] = {
    60: 0.30,
    120: 0.39,
    180: 0.46,
    240: 0.52,
    300: 0.57,
    360: 0.61,
    480: 0.68,
    720: 0.80,
    1080: 0.91,
    1440: 1.00,
}


# =====================================================================
# 1. MOMENTOS ORDINARIOS, L-MOMENTOS Y ENVOLTORIO LOG-TRANSFORMADO (LP3)
# =====================================================================
def ordinary_moments(x: np.ndarray) -> tuple[float, float, float]:
    arr = np.asarray(x, dtype=float)
    mean = float(np.mean(arr))
    std = float(np.std(arr, ddof=1))
    skew = float(stats.skew(arr, bias=False)) if len(arr) >= 3 else 0.0
    return mean, std, skew


def compute_l_moments(x: np.ndarray) -> dict[str, Optional[float]]:
    """Calcula L-momentos muestrales lambda1, lambda2, tau2, tau3, tau4 (Hosking, 1990)."""
    arr = np.sort(np.asarray(x, dtype=float))
    n = len(arr)
    if n == 0:
        return {"lambda1": None, "lambda2": None, "tau2": None, "tau3": None, "tau4": None}

    l1 = float(np.mean(arr))
    idx = np.arange(1, n + 1, dtype=float)

    l2 = float(np.sum((2.0 * idx - n - 1.0) * arr) / (n * (n - 1))) if n >= 2 else None
    tau2 = (l2 / l1) if (l2 is not None and abs(l1) > 1e-12) else None

    if n >= 3 and l2 is not None and abs(l2) > 1e-12:
        w3 = 6.0 * idx * (idx + 1.0) - 6.0 * (n + 1.0) * idx + (n + 1.0) * (n + 2.0)
        # Re-expresión exacta de coeficientes de orden (0-based i = idx - 1)
        i0 = idx - 1.0
        w3_exact = (
            i0 * (i0 - 1.0) - 2.0 * i0 * (n - 1.0 - i0) + (n - 1.0 - i0) * (n - 2.0 - i0)
        )
        # Usar fórmula combinatoria estándar L3 = (1/n) sum ((C(i,2) - 2*C(i,1)*C(n-1-i,1) + C(n-1-i,2)) / C(n-1,2)) * x_(i)
        denom3 = (n - 1.0) * (n - 2.0)
        c_i2 = i0 * (i0 - 1.0) / 2.0
        c_n2 = (n - 1.0 - i0) * (n - 2.0 - i0) / 2.0
        c_cross = i0 * (n - 1.0 - i0)
        l3 = float(np.sum((c_i2 - 2.0 * c_cross + c_n2) * arr) / (n * denom3 / 2.0))
        tau3 = l3 / l2
    else:
        tau3 = None

    if n >= 4 and l2 is not None and abs(l2) > 1e-12:
        i0 = idx - 1.0
        r = n - 1.0 - i0
        c_i3 = i0 * (i0 - 1.0) * (i0 - 2.0) / 6.0
        c_i2_r1 = (i0 * (i0 - 1.0) / 2.0) * r
        c_i1_r2 = i0 * (r * (r - 1.0) / 2.0)
        c_r3 = r * (r - 1.0) * (r - 2.0) / 6.0
        denom4 = (n - 1.0) * (n - 2.0) * (n - 3.0) / 6.0
        l4 = float(np.sum((c_i3 - 3.0 * c_i2_r1 + 3.0 * c_i1_r2 - c_r3) * arr) / (n * denom4))
        tau4 = l4 / l2
    else:
        tau4 = None

    return {
        "lambda1": round(l1, 4),
        "lambda2": round(l2, 4) if l2 is not None else None,
        "tau2": round(tau2, 4) if tau2 is not None else None,
        "tau3": round(tau3, 4) if tau3 is not None else None,
        "tau4": round(tau4, 4) if tau4 is not None else None,
    }


def l_moment_ratio_curves(t3_min: float = -0.10, t3_max: float = 0.65, n_points: int = 80) -> dict:
    """
    Curvas teóricas del Diagrama de Razones de L-Momentos (τ3 vs τ4) según
    Hosking & Wallis (1997, Regional Frequency Analysis, Apéndice A):
      - GEV (Generalizada de Valores Extremos)
      - Log-Normal 3P (LN3)
      - Pearson Tipo III (PE3)
      - Pareto Generalizada (GPA)
      - Puntos fijos: Gumbel (EV-1) y Exponencial
    """
    t3 = np.linspace(float(t3_min), float(t3_max), int(n_points))
    gev = (
        0.10701 + 0.11090 * t3 + 0.84838 * (t3 ** 2) - 0.06669 * (t3 ** 3)
        + 0.00567 * (t3 ** 4) - 0.04208 * (t3 ** 5) + 0.03763 * (t3 ** 6)
    )
    ln3 = 0.12282 + 0.77518 * (t3 ** 2) + 0.12279 * (t3 ** 4) - 0.13638 * (t3 ** 6) + 0.11368 * (t3 ** 8)
    pe3 = 0.12240 + 0.30115 * (t3 ** 2) + 0.95812 * (t3 ** 4) - 0.57488 * (t3 ** 6) + 0.19383 * (t3 ** 8)
    gpa = t3 * (1.0 + 5.0 * t3) / (5.0 + t3)
    return {
        "tau3": t3.tolist(),
        "GEV": gev.tolist(),
        "Log-Normal 3P": ln3.tolist(),
        "Pearson III": pe3.tolist(),
        "Pareto Generalizada": gpa.tolist(),
        "points": {
            "Gumbel (EV-1)": (0.1699, 0.1504),
            "Exponencial": (0.3333, 0.1667),
        },
    }


class _LogTransformedDistribution:
    """
    Envoltorio exacto para X = exp(Y) donde Y sigue una distribución continua
    (usado para Log-Pearson Tipo III).

    Corrige el bug de evaluar Pearson III en espacio logarítmico directamente
    contra datos en escala original:
      - F_X(x) = F_Y(ln x)          para x > 0
      - f_X(x) = f_Y(ln x) / x      (jacobiano 1/x indispensable para AIC/BIC)
      - x_p    = exp(F_Y^{-1}(p))   (cuantiles en unidades originales, ej. mm)
    """

    def __init__(self, base_log_dist):
        self._base = base_log_dist
        self.args = base_log_dist.args
        self.kwds = base_log_dist.kwds

    def cdf(self, x):
        arr = np.asarray(x, dtype=float)
        scalar = arr.ndim == 0
        arr_1d = np.atleast_1d(arr)
        out = np.zeros_like(arr_1d, dtype=float)
        pos = arr_1d > 0.0
        if np.any(pos):
            out[pos] = self._base.cdf(np.log(arr_1d[pos]))
        return float(out[0]) if scalar else out

    def pdf(self, x):
        arr = np.asarray(x, dtype=float)
        scalar = arr.ndim == 0
        arr_1d = np.atleast_1d(arr)
        out = np.zeros_like(arr_1d, dtype=float)
        pos = arr_1d > 0.0
        if np.any(pos):
            out[pos] = self._base.pdf(np.log(arr_1d[pos])) / arr_1d[pos]
        return float(out[0]) if scalar else out

    def logpdf(self, x):
        arr = np.asarray(x, dtype=float)
        scalar = arr.ndim == 0
        arr_1d = np.atleast_1d(arr)
        out = np.full_like(arr_1d, -np.inf, dtype=float)
        pos = arr_1d > 0.0
        if np.any(pos):
            out[pos] = self._base.logpdf(np.log(arr_1d[pos])) - np.log(arr_1d[pos])
        return float(out[0]) if scalar else out

    def ppf(self, p):
        return np.exp(self._base.ppf(p))

    def rvs(self, size=1, random_state=None):
        return np.exp(self._base.rvs(size=size, random_state=random_state))


def _conditional_fit_for_zeros(
    fit_pos_fn: Callable[[np.ndarray], tuple[object, dict]],
    x: np.ndarray,
    name: str,
) -> tuple[object, dict, float]:
    """Enfoque de probabilidad condicional (USGS B17B/17C) si existen ceros."""
    arr = np.asarray(x, dtype=float)
    x_pos = arr[arr > 0.0]
    p0 = float((len(arr) - len(x_pos)) / len(arr)) if len(arr) > 0 else 0.0
    if len(x_pos) < 3:
        raise ValueError(f"Insuficientes valores positivos ({len(x_pos)}) para {name}.")
    dist_obj, params = fit_pos_fn(x_pos)
    return dist_obj, params, p0


# =====================================================================
# 2. AJUSTE DE LAS 11 DISTRIBUCIONES DE MÁXIMOS (PRECIPITACIÓN 24 h)
# =====================================================================
def fit_lognormal_2p(x: np.ndarray) -> tuple[object, dict, float]:
    def _fit(xp: np.ndarray):
        ly = np.log(xp)
        mu_y = float(np.mean(ly))
        sigma_y = max(float(np.std(ly, ddof=1)), 1e-6)
        return stats.lognorm(s=sigma_y, scale=np.exp(mu_y)), {"mu_y": mu_y, "sigma_y": sigma_y}

    if np.any(x <= 0.0):
        return _conditional_fit_for_zeros(_fit, x, "Log-Normal 2P")
    d, p = _fit(x)
    return d, p, 0.0


def fit_lognormal_3p(x: np.ndarray) -> tuple[object, dict, float]:
    def _fit(xp: np.ndarray):
        def nll(theta):
            c, mu, sigma = theta
            if sigma <= 1e-6 or np.any(xp <= c):
                return 1e12
            shifted = xp - c
            return float(-np.sum(stats.lognorm.logpdf(shifted, s=sigma, scale=np.exp(mu))))

        c0 = min(float(np.min(xp)) * 0.5, float(np.min(xp)) - 1e-3)
        ly0 = np.log(xp - c0)
        mu0, s0 = float(np.mean(ly0)), max(float(np.std(ly0, ddof=1)), 1e-3)
        res = minimize(
            nll, x0=[c0, mu0, s0],
            bounds=[(None, float(np.min(xp)) - 1e-5), (None, None), (1e-5, None)],
            method="L-BFGS-B",
        )
        c, mu, sigma = (res.x if res.success and np.isfinite(res.fun) else (c0, mu0, s0))
        dist = stats.lognorm(s=float(sigma), scale=float(np.exp(mu)), loc=float(c))
        return dist, {"c": float(c), "mu_y": float(mu), "sigma_y": float(sigma)}

    if np.any(x <= 0.0):
        return _conditional_fit_for_zeros(_fit, x, "Log-Normal 3P")
    d, p = _fit(x)
    return d, p, 0.0


def fit_exponential(x: np.ndarray) -> tuple[object, dict, float]:
    loc = float(np.min(x))
    scale = max(float(np.mean(x)) - loc, 1e-6)
    return stats.expon(loc=loc, scale=scale), {"loc": loc, "scale": scale}, 0.0


def fit_gamma_2p(x: np.ndarray) -> tuple[object, dict, float]:
    mean = float(np.mean(x))
    var = float(np.var(x, ddof=1))
    alpha = (mean ** 2 / var) if var > 1e-12 else 1.0
    beta = (var / mean) if abs(mean) > 1e-12 else max(mean, 1e-6)
    if alpha <= 0.0 or beta <= 0.0:
        alpha, beta = 1.0, max(mean, 1e-6)
    return stats.gamma(a=alpha, scale=beta), {"alpha": alpha, "beta": beta}, 0.0


def fit_pearson3(x: np.ndarray) -> tuple[object, dict, float]:
    mean, std, skew = ordinary_moments(x)
    if abs(skew) < 1e-6:
        skew = 1e-3
    scale = max(std, 1e-6)
    return stats.pearson3(skew=skew, loc=mean, scale=scale), {"skew": skew, "loc": mean, "scale": scale}, 0.0


def fit_logpearson3(x: np.ndarray) -> tuple[object, dict, float]:
    """Log-Pearson Tipo III en escala original mediante _LogTransformedDistribution."""
    def _fit(xp: np.ndarray):
        ly = np.log(xp)
        mean_y, std_y, skew_y = ordinary_moments(ly)
        if abs(skew_y) < 1e-6:
            skew_y = 1e-3
        scale_y = max(std_y, 1e-6)
        base = stats.pearson3(skew=skew_y, loc=mean_y, scale=scale_y)
        dist = _LogTransformedDistribution(base)
        return dist, {"skew_y": skew_y, "loc_y": mean_y, "scale_y": scale_y}

    if np.any(x <= 0.0):
        return _conditional_fit_for_zeros(_fit, x, "Log-Pearson III")
    d, p = _fit(x)
    return d, p, 0.0


def fit_gumbel_max(x: np.ndarray) -> tuple[object, dict, float]:
    mean, std, _ = ordinary_moments(x)
    beta = max(std * np.sqrt(6.0) / np.pi, 1e-6)
    mu = mean - 0.5772156649 * beta
    return stats.gumbel_r(loc=mu, scale=beta), {"mu": mu, "beta": beta}, 0.0


def fit_ev2_max(x: np.ndarray) -> tuple[object, dict, float]:
    def nll(theta):
        c, loc, scale = theta
        if scale <= 1e-6 or c >= 0.0:
            return 1e12
        val = -np.sum(stats.genextreme.logpdf(x, c=c, loc=loc, scale=scale))
        return float(val) if np.isfinite(val) else 1e12

    c0 = -0.15
    loc0 = float(np.median(x))
    scale0 = max(float(np.std(x, ddof=1)) * 0.78, 1e-3)
    res = minimize(
        nll, x0=[c0, loc0, scale0],
        bounds=[(-0.8, -1e-4), (None, None), (1e-5, None)],
        method="L-BFGS-B",
    )
    c, loc, scale = (res.x if res.success and np.isfinite(res.fun) else (c0, loc0, scale0))
    return (
        stats.genextreme(c=float(c), loc=float(loc), scale=float(scale)),
        {"shape": float(c), "loc": float(loc), "scale": float(scale)},
        0.0,
    )


def _gev_lmoments_estimate(x: np.ndarray) -> tuple[float, float, float]:
    """
    Estimación inicial robusta de parámetros GEV (c = -k_Hosking, loc, scale)
    mediante L-momentos (Hosking, 1990; Hosking & Wallis, 1997).
    Evita convergencias degeneradas de Nelder-Mead en scipy.stats.genextreme.fit.
    """
    lm = compute_l_moments(x)
    l1 = float(lm["lambda1"]) if lm.get("lambda1") is not None else float(np.mean(x))
    l2 = float(lm["lambda2"]) if lm.get("lambda2") is not None and lm["lambda2"] > 0 else max(float(np.std(x, ddof=1)) * 0.55, 1e-3)
    t3 = float(lm["tau3"]) if lm.get("tau3") is not None else 0.17
    t3 = float(np.clip(t3, -0.45, 0.70))

    # Aproximación de Hosking (1990) para el parámetro de forma k (scipy usa c = k)
    z_c = (2.0 / (3.0 + t3)) - (math.log(2.0) / math.log(3.0))
    k = 7.8590 * z_c + 2.9554 * (z_c ** 2)
    k = float(np.clip(k, -0.45, 0.45))

    if abs(k) < 1e-4:
        scale = max(l2 / math.log(2.0), 1e-6)
        loc = l1 - 0.5772156649 * scale
        return 0.0, float(loc), float(scale)

    g1 = math.gamma(1.0 + k)
    denom = (1.0 - (2.0 ** (-k))) * g1
    if abs(denom) < 1e-9:
        scale = max(l2 / math.log(2.0), 1e-6)
        loc = l1 - 0.5772156649 * scale
        return 0.0, float(loc), float(scale)
    scale = max((l2 * k) / denom, 1e-6)
    loc = l1 - (scale / k) * (1.0 - g1)
    return float(k), float(loc), float(scale)


def fit_gev_max(x: np.ndarray) -> tuple[object, dict, float]:
    """Ajusta GEV Máxima con inicialización por L-momentos y verificación MLE."""
    arr = np.asarray(x, dtype=float)
    med = float(np.median(arr))
    c_lm, loc_lm, scale_lm = _gev_lmoments_estimate(arr)

    candidates: list[tuple[float, float, float]] = [(c_lm, loc_lm, scale_lm)]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            c1, l1, s1 = stats.genextreme.fit(arr, c_lm, loc=loc_lm, scale=scale_lm)
            candidates.append((float(np.clip(c1, -0.55, 0.55)), float(l1), max(float(s1), 1e-6)))
        except (ValueError, RuntimeError):
            pass
        try:
            c2, l2, s2 = stats.genextreme.fit(arr)
            candidates.append((float(np.clip(c2, -0.55, 0.55)), float(l2), max(float(s2), 1e-6)))
        except (ValueError, RuntimeError):
            pass

    best = (c_lm, loc_lm, scale_lm)
    best_nll = float("inf")
    for c_i, loc_i, sc_i in candidates:
        if not (math.isfinite(c_i) and math.isfinite(loc_i) and math.isfinite(sc_i) and sc_i > 1e-6):
            continue
        dist_i = stats.genextreme(c=c_i, loc=loc_i, scale=sc_i)
        q50 = float(dist_i.ppf(0.5))
        if med > 0.0 and not (0.60 * med <= q50 <= 1.50 * med):
            continue
        ll = dist_i.logpdf(arr)
        if np.all(np.isfinite(ll)):
            nll = float(-np.sum(ll))
            if nll < best_nll:
                best_nll = nll
                best = (c_i, loc_i, sc_i)

    c, loc, scale = best
    return (
        stats.genextreme(c=c, loc=loc, scale=scale),
        {"shape": c, "loc": loc, "scale": scale},
        0.0,
    )


def fit_weibull_max(x: np.ndarray) -> tuple[object, dict, float]:
    arr = x[x >= 0.0]
    if len(arr) < 3:
        raise ValueError("Weibull requiere al menos 3 valores no negativos.")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c, _loc, scale = stats.weibull_min.fit(arr, floc=0.0)
    c = max(float(c), 1e-4)
    scale = max(float(scale), 1e-6)
    return stats.weibull_min(c=c, scale=scale), {"shape": c, "scale": scale}, 0.0


def fit_pareto_3p(x: np.ndarray) -> tuple[object, dict, float]:
    arr = x[x > 0.0]
    if len(arr) < 3:
        raise ValueError("Pareto 3P requiere al menos 3 valores positivos.")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c, loc, scale = stats.genpareto.fit(arr)
    scale = max(float(scale), 1e-6)
    return (
        stats.genpareto(c=float(c), loc=float(loc), scale=scale),
        {"shape": float(c), "loc": float(loc), "scale": scale},
        0.0,
    )


MAX_DISTRIBUTIONS: dict[str, Callable[[np.ndarray], tuple[object, dict, float]]] = {
    "Log-Normal 2P": fit_lognormal_2p,
    "Log-Normal 3P": fit_lognormal_3p,
    "Exponencial": fit_exponential,
    "Gamma 2P": fit_gamma_2p,
    "Pearson III (Gamma 3P)": fit_pearson3,
    "Log-Pearson III": fit_logpearson3,
    "Gumbel (EV-1 Max)": fit_gumbel_max,
    "EV-2 (Frechet)": fit_ev2_max,
    "GEV Max": fit_gev_max,
    "Weibull": fit_weibull_max,
    "Pareto Generalizada": fit_pareto_3p,
}


# =====================================================================
# 3. BONDAD DE AJUSTE (COCHRAN CHI2, KS, AD, AIC, BIC) Y BOOTSTRAP
# =====================================================================
def goodness_of_fit(dist, x: np.ndarray, n_params: Optional[int] = None) -> dict:
    """Calcula KS, Anderson-Darling, Chi-cuadrado (Sturges + Cochran Ei >= 5), AIC y BIC."""
    arr = np.asarray(x, dtype=float)
    n = len(arr)
    x_sorted = np.sort(arr)

    m = n_params if n_params is not None else (len(getattr(dist, "args", ())) + len(getattr(dist, "kwds", {})))
    m = max(1, int(m))

    # Chi-cuadrado con Sturges + pooling automático hasta que Ei >= 5
    k = max(4, min(int(1 + 3.322 * np.log10(max(n, 2))), 15))
    edges = np.linspace(float(x_sorted[0]), float(x_sorted[-1]), k + 1)
    obs, edges = np.histogram(arr, bins=edges)
    obs = obs.astype(float)
    exp = np.array([
        max(0.0, float(dist.cdf(edges[i + 1]) - dist.cdf(edges[i]))) * n for i in range(k)
    ], dtype=float)

    while len(obs) > 1 and np.any(exp < 5.0):
        idx = int(np.argmin(exp))
        if idx == 0:
            partner = 1
        elif idx == len(obs) - 1:
            partner = len(obs) - 2
        else:
            partner = idx - 1 if exp[idx - 1] < exp[idx + 1] else idx + 1
        left, right = min(idx, partner), max(idx, partner)
        obs[left] += obs[right]
        exp[left] += exp[right]
        obs = np.delete(obs, right)
        exp = np.delete(exp, right)

    exp_safe = np.clip(exp, 1e-10, None)
    chi2_stat = float(np.sum(((obs - exp_safe) ** 2) / exp_safe))
    df_chi = max(1, len(obs) - 1 - m)
    chi2_p = float(stats.chi2.sf(chi2_stat, df_chi))

    ks_stat, ks_p = stats.kstest(arr, dist.cdf)

    f_vals = np.clip(np.asarray(dist.cdf(x_sorted), dtype=float), 1e-10, 1.0 - 1e-10)
    i_seq = np.arange(1, n + 1, dtype=float)
    ad_stat = float(-n - (1.0 / n) * np.sum((2.0 * i_seq - 1.0) * (np.log(f_vals) + np.log(1.0 - f_vals[::-1]))))
    # Anderson-Darling de cola superior A_R^2 (Sinclair et al., 1990; Laio, 2004):
    # pondera específicamente los máximos extremos (altos periodos de retorno Tr)
    ad_right_stat = float(
        0.5 * n - 2.0 * np.sum(f_vals) - (1.0 / n) * np.sum((2.0 * i_seq - 1.0) * np.log(1.0 - f_vals[::-1]))
    )

    log_pdfs = np.asarray(dist.logpdf(arr), dtype=float)
    if np.all(np.isfinite(log_pdfs)):
        log_lik = float(np.sum(log_pdfs))
        aic = float(-2.0 * log_lik + 2.0 * m)
        bic = float(-2.0 * log_lik + m * np.log(n))
    else:
        aic = float("nan")
        bic = float("nan")

    return {
        "KS_stat": round(float(ks_stat), 5),
        "KS_p": round(float(ks_p), 5),
        "AD_stat": round(ad_stat, 5),
        "AD_right": round(max(0.0, ad_right_stat), 5),
        "Chi2_stat": round(chi2_stat, 4),
        "Chi2_p": round(chi2_p, 5),
        "Chi2_df": int(df_chi),
        "Chi2_bins": int(len(obs)),
        "AIC": round(aic, 3) if np.isfinite(aic) else None,
        "BIC": round(bic, 3) if np.isfinite(bic) else None,
    }


def _compute_quantile(dist, return_period: float, p0: float = 0.0) -> float:
    p = 1.0 - 1.0 / float(return_period)
    if p0 > 0.0:
        p_adj = (p - p0) / (1.0 - p0)
        return 0.0 if p_adj <= 0.0 else float(dist.ppf(p_adj))
    return float(dist.ppf(p))


def fit_ams_max_distributions(
    ams_values: np.ndarray | pd.Series | list[float],
    *,
    return_periods: tuple[int, ...] = RETURN_PERIODS,
    bootstrap_n: int = 200,
    seed: int = 42,
) -> dict:
    """
    Ajusta las 11 distribuciones de máximos sobre una serie AMS de precipitación
    máxima diaria en 24 h (mm), selecciona la ganadora por puntaje compuesto
    (KS + AD + AIC) y calcula intervalos de confianza al 95 % (Bootstrap).
    """
    arr = np.asarray(ams_values, dtype=float)
    arr = arr[np.isfinite(arr)]
    if len(arr) < 5:
        raise ValueError(
            f"Serie AMS insuficiente ({len(arr)} años válidos; se requieren al menos 5 años)."
        )

    rows: list[dict] = []
    fitted_objs: dict[str, tuple[object, float]] = {}

    for name, fit_fn in MAX_DISTRIBUTIONS.items():
        try:
            dist, params, p0 = fit_fn(arr)
            gof = goodness_of_fit(dist, arr, n_params=len(params))
            quantiles = {}
            valid_q = True
            for tr in return_periods:
                q = _compute_quantile(dist, tr, p0=p0)
                if not np.isfinite(q) or q < 0.0:
                    valid_q = False
                    break
                quantiles[str(tr)] = round(float(q), 3)
            if not valid_q:
                continue

            fitted_objs[name] = (dist, p0)
            # Salvaguarda geofísica de cola superior en series cortas (n < 30 años):
            # detecta ajustes con techo acotado artificial (GEV ξ < -0.15 o Q500/Q10 < 1.12)
            # que subestiman lluvia extrema (Papalexiou & Koutsoyiannis, 2013; Martins & Stedinger, 2000).
            q10_v = quantiles.get("10")
            q500_v = quantiles.get("500")
            flat_ratio = bool(q10_v and q500_v and q10_v > 0 and (q500_v / q10_v) < 1.12)
            gev_bounded = bool(name == "GEV Max" and float(params.get("shape", 0.0)) > 0.15)
            gpa_bounded = bool(name == "Pareto Generalizada" and float(params.get("shape", 0.0)) < -0.15)
            bounded_flag = bool(len(arr) < 30 and (flat_ratio or gev_bounded or gpa_bounded))
            rows.append({
                "distribution": name,
                "params": {k: round(float(v), 5) for k, v in params.items()},
                "p0": round(float(p0), 4),
                "upper_tail_bounded_warning": bounded_flag,
                **gof,
                "quantiles": quantiles,
            })
        except Exception as exc:
            _LOGGER.debug("Distribución candidata omitida por no convergencia: %s", exc)
            continue

    if not rows:
        raise RuntimeError("Ninguna distribución de máximos pudo ajustarse a la serie AMS.")

    # Puntaje compuesto orientado a máximos (menor es mejor):
    #   Score = 2.0·r(AD_sup) + 1.0·r(AD) + 1.0·r(AIC) + 0.5·r(KS) + penalización por techo acotado en n < 30
    df_rank = pd.DataFrame([
        {
            "distribution": r["distribution"],
            "ADR": r.get("AD_right", r["AD_stat"]),
            "AD": r["AD_stat"],
            "KS": r["KS_stat"],
            "AIC": r["AIC"] if r["AIC"] is not None else 1e12,
            "pen": 6.0 if r.get("upper_tail_bounded_warning") else 0.0,
        }
        for r in rows
    ])
    df_rank["r_ADR"] = df_rank["ADR"].rank(method="min", ascending=True)
    df_rank["r_AD"] = df_rank["AD"].rank(method="min", ascending=True)
    df_rank["r_AIC"] = df_rank["AIC"].rank(method="min", ascending=True)
    df_rank["r_KS"] = df_rank["KS"].rank(method="min", ascending=True)
    df_rank["score"] = (
        2.0 * df_rank["r_ADR"] + 1.0 * df_rank["r_AD"] + 1.0 * df_rank["r_AIC"] + 0.5 * df_rank["r_KS"] + df_rank["pen"]
    )
    score_map = dict(zip(df_rank["distribution"], df_rank["score"]))

    for r in rows:
        r["composite_score"] = round(float(score_map[r["distribution"]]), 2)
    rows.sort(key=lambda r: (r["composite_score"], r.get("AD_right", r["AD_stat"]), r["AD_stat"], r["KS_stat"]))

    best = rows[0]
    best_name = best["distribution"]
    best_dist, best_p0 = fitted_objs[best_name]

    # Posiciones empíricas de graficado Weibull: Tr_emp = (n + 1) / rank_desc
    sorted_desc = np.sort(arr)[::-1]
    ranks = np.arange(1, len(arr) + 1, dtype=float)
    empirical_tr = ((len(arr) + 1.0) / ranks).tolist()

    # Bandas de confianza al 95 % por bootstrap paramétrico
    ci_low: dict[str, float] = {}
    ci_high: dict[str, float] = {}
    if bootstrap_n > 0:
        rng = np.random.default_rng(seed)
        fit_fn_best = MAX_DISTRIBUTIONS[best_name]
        boot_samples: dict[str, list[float]] = {str(tr): [] for tr in return_periods}
        for _ in range(int(bootstrap_n)):
            try:
                sim = np.asarray(best_dist.rvs(size=len(arr), random_state=rng), dtype=float)
                sim = sim[np.isfinite(sim) & (sim > 0.0)]
                if len(sim) < 5:
                    continue
                b_dist, _, b_p0 = fit_fn_best(sim)
                for tr in return_periods:
                    bq = _compute_quantile(b_dist, tr, p0=b_p0)
                    if np.isfinite(bq) and bq >= 0.0:
                        boot_samples[str(tr)].append(bq)
            except Exception as exc:
                _LOGGER.debug("Réplica bootstrap no convergente descartada: %s", exc)
                continue
        for tr in return_periods:
            vals_b = boot_samples[str(tr)]
            if len(vals_b) >= 10:
                ci_low[str(tr)] = round(float(np.percentile(vals_b, 2.5)), 3)
                ci_high[str(tr)] = round(float(np.percentile(vals_b, 97.5)), 3)

    return {
        "n_years": int(len(arr)),
        "mean_24h_mm": round(float(np.mean(arr)), 3),
        "std_24h_mm": round(float(np.std(arr, ddof=1)), 3),
        "max_24h_mm": round(float(np.max(arr)), 3),
        "l_moments": compute_l_moments(arr),
        "best_distribution": best_name,
        "best_summary": best,
        "all_distributions": rows,
        "empirical": {
            "return_periods": [round(float(v), 4) for v in empirical_tr],
            "values_mm": [round(float(v), 3) for v in sorted_desc],
        },
        "ci_95_low": ci_low,
        "ci_95_high": ci_high,
    }


# =====================================================================
# 4. CURVAS IDF DUALES (CAMPOS 1978 + BELL 1969 SUB-HORARIO + INVIAS R1-R4)
# =====================================================================
def bell_1969_subhourly_ratio(duration_min: float) -> float:
    """
    Razón P(t) / P(60 min) según Bell (1969) para duraciones cortas t <= 60 min:
        R(t) = 0.54 * t^0.25 - 0.50
    Normalizada para que R(60) = 1.0 exactamente y empalme suave con Campos (1978).
    """
    t = max(1.0, min(float(duration_min), 60.0))
    r60 = 0.54 * (60.0 ** 0.25) - 0.50
    rt = max(0.05, 0.54 * (t ** 0.25) - 0.50)
    return float(rt / r60)


def disaggregation_factor_24h(duration_min: float) -> tuple[float, str]:
    """
    Retorna (factor P(t)/P(24h), metodo) combinando:
      - Campos (1978) por interpolación log-log en [60, 1440] min.
      - Bell (1969) acoplado a f(60)=0.30 para t < 60 min (sin clamp erróneo).
    """
    t = float(duration_min)
    if t >= 60.0:
        t_clamped = min(t, 1440.0)
        if int(round(t_clamped)) in FACTORES_CAMPOS_1978 and abs(t_clamped - round(t_clamped)) < 1e-6:
            return FACTORES_CAMPOS_1978[int(round(t_clamped))], "Campos (1978)"
        keys = np.array(sorted(FACTORES_CAMPOS_1978.keys()), dtype=float)
        vals = np.array([FACTORES_CAMPOS_1978[int(k)] for k in keys], dtype=float)
        f_val = float(np.exp(np.interp(np.log(t_clamped), np.log(keys), np.log(vals))))
        return f_val, "Campos (1978) log-log"

    f60 = FACTORES_CAMPOS_1978[60]
    return float(f60 * bell_1969_subhourly_ratio(t)), "Bell (1969) sub-horario"


def fit_idf_power_law(
    df_intensities: pd.DataFrame,
) -> Optional[dict]:
    """
    Ajusta la ecuación potencial generalizada:
        i(t, T) = K * T^m / t^n   (t en minutos, T en años, i en mm/h)
    y reporta K, m, n, R² y RMSE (mm/h).
    """
    durations = np.asarray(df_intensities.index, dtype=float)
    periods = np.asarray([float(c) for c in df_intensities.columns], dtype=float)

    t_grid, T_grid = np.meshgrid(durations, periods, indexing="ij")
    i_obs = df_intensities.to_numpy(dtype=float)
    mask = np.isfinite(i_obs) & (i_obs > 0.0) & (t_grid > 0.0) & (T_grid > 0.0)
    if int(np.sum(mask)) < 4:
        return None

    # Regresión lineal múltiple exacta en espacio log: ln(i) = ln(K) + m*ln(T) - n*ln(t)
    X = np.column_stack([
        np.ones(int(np.sum(mask))),
        np.log(T_grid[mask]),
        -np.log(t_grid[mask]),
    ])
    y = np.log(i_obs[mask])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    K = float(np.exp(beta[0]))
    m = float(beta[1])
    n = float(beta[2])

    i_pred = (K * (T_grid[mask] ** m)) / (t_grid[mask] ** n)
    i_true = i_obs[mask]
    ss_res = float(np.sum((i_true - i_pred) ** 2))
    ss_tot = float(np.sum((i_true - np.mean(i_true)) ** 2))
    r2 = (1.0 - ss_res / ss_tot) if ss_tot > 1e-12 else 1.0
    rmse = float(np.sqrt(np.mean((i_true - i_pred) ** 2)))

    return {
        "K": round(K, 3),
        "m": round(m, 4),
        "n": round(n, 4),
        "r2": round(r2, 5),
        "rmse_mm_h": round(rmse, 3),
        "equation": f"i = ({K:.2f} · T^{m:.4f}) / t^{n:.4f}",
    }


def idf_from_quantiles_campos_bell(
    quantiles_24h_mm: dict[str | int, float],
    *,
    durations_min: tuple[int, ...] = DEFAULT_IDF_DURATIONS_MIN,
    return_periods: Optional[tuple[int, ...]] = None,
) -> dict:
    """
    Calcula la matriz de intensidades IDF (mm/h) desde cuantiles P24h(Tr)
    usando Campos (1978) para t >= 60 min y Bell (1969) para t < 60 min.
    """
    trs = list(return_periods) if return_periods is not None else sorted(int(k) for k in quantiles_24h_mm)
    durs = list(durations_min)

    data = {}
    methods_used: dict[int, str] = {}
    for tr in trs:
        p24 = float(quantiles_24h_mm[str(tr)] if str(tr) in quantiles_24h_mm else quantiles_24h_mm[tr])
        col_vals = []
        for t in durs:
            f_val, meth = disaggregation_factor_24h(t)
            methods_used[int(t)] = meth
            pt = p24 * f_val
            intensity = pt / (float(t) / 60.0)
            col_vals.append(round(float(intensity), 3))
        data[str(tr)] = col_vals

    df_i = pd.DataFrame(data, index=durs)
    df_i.index.name = "Duracion_min"
    power_fit = fit_idf_power_law(df_i)

    return {
        "method": "Cuantiles AFH 24h + Campos (1978) / Bell (1969)",
        "durations_min": durs,
        "return_periods": trs,
        "intensities_mm_h": {str(t): {str(tr): float(df_i.loc[t, str(tr)]) for tr in trs} for t in durs},
        "disaggregation_by_duration": {str(k): v for k, v in methods_used.items()},
        "power_law": power_fit,
    }


def idf_invias_station(
    mean_24h_mm: float,
    region_code: str,
    *,
    durations_min: tuple[int, ...] = DEFAULT_IDF_DURATIONS_MIN,
    return_periods: tuple[int, ...] = RETURN_PERIODS,
) -> pd.DataFrame:
    """Método simplificado INVIAS (Vargas & Díaz-Granados): i = a·T^b·M^d / (t/60)^c."""
    if region_code not in PARAMETROS_REGIONALES_INVIAS:
        raise ValueError(f"Región INVIAS no válida: '{region_code}'.")
    p = PARAMETROS_REGIONALES_INVIAS[region_code]
    durs = np.asarray(durations_min, dtype=float)
    trs = np.asarray(return_periods, dtype=float)
    t_grid, T_grid = np.meshgrid(durs, trs, indexing="ij")
    i_mat = (p["a"] * (T_grid ** p["b"]) * (float(mean_24h_mm) ** p["d"])) / ((t_grid / 60.0) ** p["c"])
    df_i = pd.DataFrame(i_mat, index=[int(d) for d in durs], columns=[str(int(tr)) for tr in trs])
    df_i.index.name = "Duracion_min"
    return df_i


def idf_invias_basin_weighted(
    station_specs: list[dict],
    *,
    durations_min: tuple[int, ...] = DEFAULT_IDF_DURATIONS_MIN,
    return_periods: tuple[int, ...] = RETURN_PERIODS,
    area_km2: Optional[float] = None,
    apply_fra: bool = False,
) -> Optional[dict]:
    """
    Calcula las curvas IDF simplificadas INVIAS a escala de cuenca ponderando
    linealmente las INTENSIDADES ik(t, T) de cada estación por su peso areal wk
    (NO promediando los parámetros no lineales a, b, c, d).

    Por defecto respeta la ecuación normativa puntual INVIAS (sin FRA). Si
    apply_fra=True y area_km2 > 25 km², aplica el mismo FRA 24 h (OMM-168 /
    Leclerc & Schaake) que el Método 1 para comparación en igualdad areal.
    """
    valid = [
        s for s in station_specs
        if s.get("region_idf") in PARAMETROS_REGIONALES_INVIAS
        and s.get("mean_24h_mm") is not None
        and float(s.get("mean_24h_mm", 0.0)) > 0.0
        and float(s.get("weight", 0.0)) > 0.0
    ]
    if not valid:
        return None

    total_w = sum(float(s["weight"]) for s in valid)
    acc_df: Optional[pd.DataFrame] = None
    regions_used: dict[str, float] = {}
    stations_used: list[dict] = []

    for spec in valid:
        w_norm = float(spec["weight"]) / total_w
        reg = str(spec["region_idf"])
        reg_name = NOMBRE_REGION_INVIAS.get(reg, reg)
        p_reg = PARAMETROS_REGIONALES_INVIAS[reg]
        m_val = float(spec["mean_24h_mm"])
        df_st = idf_invias_station(
            m_val,
            reg,
            durations_min=durations_min,
            return_periods=return_periods,
        )
        acc_df = (df_st * w_norm) if acc_df is None else (acc_df + df_st * w_norm)
        reg_label = f"{reg} ({reg_name})"
        regions_used[reg_label] = round(regions_used.get(reg_label, 0.0) + w_norm * 100.0, 2)
        stations_used.append({
            "code": str(spec.get("code", "")),
            "name": str(spec.get("name") or ""),
            "department": str(spec.get("department") or ""),
            "region_idf": reg,
            "region_name": reg_name,
            "mean_24h_mm": round(m_val, 3),
            "weight_pct": round(w_norm * 100.0, 2),
            "a": p_reg["a"],
            "b": p_reg["b"],
            "c": p_reg["c"],
            "d": p_reg["d"],
        })

    fra_invias = 1.0
    if apply_fra and area_km2 is not None and float(area_km2) > 25.0:
        from .areal_rainfall import compute_areal_reduction_factor
        fra_invias = compute_areal_reduction_factor(float(area_km2), duration_hours=24.0, enabled=True)
        acc_df = acc_df * fra_invias

    is_areal = bool(apply_fra and fra_invias < 0.9999)
    if is_areal:
        fra_note = (
            f"Intensidades INVIAS ajustadas a lámina areal mediante FRA = {fra_invias:.4f} "
            f"(OMM-168, A = {float(area_km2):.2f} km²) para comparabilidad directa con el Método 1."
        )
        method_lbl = f"Simplificado Regional INVIAS × FRA ({fra_invias:.4f})"
    elif area_km2 is not None and float(area_km2) > 25.0:
        fra_note = (
            f"Salvedad metodológica: la ecuación regional INVIAS es puntual (sin FRA). "
            f"Para esta cuenca de {float(area_km2):.2f} km² (> 25 km²), el Método 1 sí aplica "
            "reducción areal (FRA < 1), por lo que INVIAS arroja intensidades conservadoras mayores."
        )
        method_lbl = "Simplificado Regional INVIAS (puntual, sin FRA)"
    else:
        fra_note = "Cuenca ≤ 25 km² (FRA = 1.00): intensidades puntuales equivalentes a areales."
        method_lbl = "Simplificado Regional INVIAS (intensidades ponderadas por cuenca)"

    power_fit = fit_idf_power_law(acc_df)
    durs = list(durations_min)
    trs = list(return_periods)

    return {
        "method": method_lbl,
        "original_equation": "i = (a × T^b × M^d) / (t / 60)^c",
        "fra_applied": round(fra_invias, 5),
        "is_areal_adjusted": is_areal,
        "fra_note": fra_note,
        "regions_weight_pct": regions_used,
        "stations_used": stations_used,
        "durations_min": durs,
        "return_periods": trs,
        "intensities_mm_h": {
            str(t): {str(tr): round(float(acc_df.loc[t, str(tr)]), 3) for tr in trs}
            for t in durs
        },
        "power_law": power_fit,
    }
