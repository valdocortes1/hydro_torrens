# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Motor de Caudales Pico por el Método Racional: HydroTorrens (Paso 6)
 Archivo: core/rational_method.py

 Calcula el caudal pico de diseño Q(Tr) mediante la ecuación del Método
 Racional en unidades del Sistema Internacional (Chow et al., 1988; INVIAS,
 2009; RAS Res. 0330/2017):

     Q(Tr) = [ C(Tr) · i(Tc, Tr) · A ] / 3.6    [m³/s]

 donde:
   - C(Tr): coeficiente de escorrentía ponderado por área según Suárez (2001)
            (dependiente del periodo de retorno Tr) o constante manual.
   - i(Tc, Tr): intensidad de precipitación (mm/h) evaluada exactamente en la
            duración crítica t = Tc (min) ingresada por el usuario según su
            criterio del Paso 3, desde las curvas IDF del Paso 5:
              * Método 1: Cuantiles P24h (AFH) + Campos (1978) / Bell (1969).
              * Método 2: Simplificado Regional INVIAS (Vargas & Díaz-Granados).
   - A: área de la cuenca delimitada (km²).

 Incluye:
   - Comparativo dual automático (Método 1 vs. Método 2 cuando ambos existen).
   - Semáforo de validez física por área (INVIAS 2009 / Chow et al. 1988).
   - Caudal específico qs (m³/s/km² y L/s/ha) y volumen del hidrograma
     triangular racional (base 2·Tc, V = Qp · 60·Tc en m³).
   - Análisis de sensibilidad de Q100 frente a los métodos de Tc del Paso 3.
   - Exportación de la capa puntual 'caudal_racional_salida.shp' en el punto
     de drenaje con Q_TR2..Q_TR500 listos para etiquetado cartográfico en QGIS.
-------------------------------------------------------------------------------
"""

from __future__ import annotations

import logging
import math
import os
from typing import Optional

_LOG = logging.getLogger(__name__)

from osgeo import ogr, osr

from .frequency_analysis import (
    RETURN_PERIODS,
    disaggregation_factor_24h,
    idf_invias_station,
)


def classify_rational_area_domain(area_km2: float) -> dict:
    """
    Evalúa el dominio físico de aplicación del Método Racional según
    INVIAS (2009) y Chow, Maidment & Mays (1988).
    """
    a = float(area_km2)
    if a <= 0.80:
        return {
            "status": "OPTIMO",
            "label": "Óptimo (A ≤ 0.80 km² / 80 ha)",
            "message": (
                f"El área de la cuenca ({a:.4f} km² = {a * 100.0:.2f} ha) se encuentra "
                "plenamente dentro del rango clásico recomendado por INVIAS (2009) y "
                "Chow et al. (1988) para aplicar el Método Racional sin restricciones de laminación."
            ),
        }
    if a <= 2.50:
        return {
            "status": "CAUTELA",
            "label": "Aceptable con cautela (0.80 < A ≤ 2.50 km²)",
            "message": (
                f"El área de la cuenca ({a:.4f} km² = {a * 100.0:.1f} ha) supera el límite "
                "estricto de 80 ha, pero permanece en el rango extendido de microcuencas "
                "(≤ 2.5 km²). Los resultados son útiles para diseño preliminar; para obras "
                "mayores se recomienda contrastar con Hidrograma Unitario SCS (HEC-HMS)."
            ),
        }
    return {
        "status": "ALERTA",
        "label": "Fuera de rango clásico (A > 2.50 km²)",
        "message": (
            f"Advertencia hidrológica: el área de la cuenca ({a:.3f} km²) excede el rango "
            "recomendado del Método Racional (≤ 2.5 km², donde se asume lluvia uniforme y "
            "almacenamiento despreciable). Reporte los caudales únicamente como referencia "
            "y emplee un modelo lluvia–escorrentía distribuido (SCS-CN / HEC-HMS) para diseño definitivo."
        ),
    }


def evaluate_intensity_at_tc(
    freq_payload: dict,
    method_key: str,
    tc_min: float,
    return_periods: tuple[int, ...] = RETURN_PERIODS,
) -> Optional[dict]:
    """
    Evalúa exactamente la intensidad i(Tc, Tr) [mm/h] en t = tc_min para el
    método IDF solicitado ('campos_bell' o 'invias').
    """
    tc = max(1.0, float(tc_min))
    if not freq_payload:
        return None

    if method_key == "campos_bell":
        bq = freq_payload.get("basin_quantiles_24h_mm") or {}
        if bq:
            f_val, disagg_lbl = disaggregation_factor_24h(tc)
            intensities: dict[str, float] = {}
            for tr in return_periods:
                k = str(int(tr))
                if k not in bq:
                    continue
                p24 = float(bq[k])
                i_val = (p24 * f_val) / (tc / 60.0)
                intensities[k] = round(i_val, 3)
            if intensities:
                return {
                    "method_key": "campos_bell",
                    "method_label": "Método 1: AFH 24 h + Campos (1978) / Bell (1969)",
                    "evaluation_mode": f"Exacta ({disagg_lbl}, f={f_val:.4f})",
                    "intensities_mm_h": intensities,
                }
        # Fallback desde ecuación potencial ajustada
        idf1 = freq_payload.get("idf_campos_bell") or {}
        pw = idf1.get("power_law") or {}
        if pw.get("K") and pw.get("m") is not None and pw.get("n") is not None:
            K, m, n = float(pw["K"]), float(pw["m"]), float(pw["n"])
            intensities = {
                str(int(tr)): round((K * (float(tr) ** m)) / (tc ** n), 3)
                for tr in return_periods
            }
            return {
                "method_key": "campos_bell",
                "method_label": "Método 1: AFH 24 h + Campos (1978) / Bell (1969)",
                "evaluation_mode": f"Ecuación potencial ({pw.get('equation', '')})",
                "intensities_mm_h": intensities,
            }
        return None

    if method_key == "invias":
        idf2 = freq_payload.get("idf_invias") or {}
        st_used = idf2.get("stations_used") or []
        if st_used:
            tot_w = sum(float(s.get("weight_pct", 0.0)) for s in st_used)
            if tot_w > 0.0:
                acc = {str(int(tr)): 0.0 for tr in return_periods}
                for s in st_used:
                    w_norm = float(s.get("weight_pct", 0.0)) / tot_w
                    df_st = idf_invias_station(
                        float(s["mean_24h_mm"]),
                        str(s["region_idf"]),
                        durations_min=(tc,),
                        return_periods=return_periods,
                    )
                    for tr in return_periods:
                        k = str(int(tr))
                        acc[k] += float(df_st.iloc[0][k]) * w_norm
                fra_inv = float(idf2.get("fra_applied", 1.0)) if idf2.get("is_areal_adjusted") else 1.0
                regs_s = ", ".join((idf2.get("regions_weight_pct") or {}).keys()) or "Regional"
                fra_s = f" × FRA={fra_inv:.4f}" if fra_inv < 0.9999 else ""
                return {
                    "method_key": "invias",
                    "method_label": f"Método 2: Simplificado Regional INVIAS ({regs_s}{fra_s})",
                    "evaluation_mode": f"Exacta por ponderación de estaciones INVIAS{fra_s}",
                    "intensities_mm_h": {k: round(v * fra_inv, 3) for k, v in acc.items()},
                }
        # Fallback desde ecuación potencial ajustada
        pw = idf2.get("power_law") or {}
        if pw.get("K") and pw.get("m") is not None and pw.get("n") is not None:
            K, m, n = float(pw["K"]), float(pw["m"]), float(pw["n"])
            intensities = {
                str(int(tr)): round((K * (float(tr) ** m)) / (tc ** n), 3)
                for tr in return_periods
            }
            return {
                "method_key": "invias",
                "method_label": "Método 2: Simplificado Regional INVIAS",
                "evaluation_mode": f"Ecuación potencial ({pw.get('equation', '')})",
                "intensities_mm_h": intensities,
            }
        return None

    return None


class RationalMethodEngine:
    """
    Orquesta el cálculo de caudales pico de diseño mediante 3 métodos:
      1. Método Racional: Q = C(Tr) · i(Tc, Tr) · A / 3.6
      2. Método de Bürkli-Ziegler (1880):
           Q [m³/s] = 0.002778 · C(Tr) · i(Tc, Tr) · S[mm/m]^(1/4) · A[ha]^(3/4)
                    = 0.08784  · C(Tr) · i(Tc, Tr) · S[mm/m]^(1/4) · A[km²]^(3/4)
         (nota: S[mm/m] = 10 · S[%]; la constante 27.78 de textos clásicos
         corresponde a L/s con I en cm/h y A en ha).
      3. Método Empírico (orden de magnitud):
           Q [m³/s] = 0.06 · P10 · log10(Tr) · A[km²]^0.75
    """

    @staticmethod
    def compute_empirical_q(p10_mm: float, return_period: float, area_km2: float) -> float:
        """Método Empírico (orden de magnitud): Q [m³/s] = 0.06 · P10 · log10(Tr) · A^0.75."""
        if p10_mm <= 0.0 or area_km2 <= 0.0 or return_period <= 1.0:
            return 0.0
        return float(0.06 * float(p10_mm) * math.log10(float(return_period)) * (float(area_km2) ** 0.75))

    @staticmethod
    def compute_burkli_ziegler_q(
        c_val: float,
        i_mm_h: float,
        slope_pct: float,
        area_km2: float,
    ) -> float:
        """
        Método de Bürkli-Ziegler (1880) en unidades SI consistentes:
            Q [m³/s] = 0.002778 · C · I[mm/h] · S[mm/m]^(1/4) · A[ha]^(3/4)
        donde S[mm/m] = 10 · S[%] y A[ha] = 100 · A[km²].
        Equivalente a Q_Racional · (S[mm/m] / A[ha])^(1/4).
        """
        if c_val <= 0.0 or i_mm_h <= 0.0 or slope_pct <= 0.0 or area_km2 <= 0.0:
            return 0.0
        s_mm_per_m = float(slope_pct) * 10.0  # 1 % = 10 mm/m = 10 m/km
        a_ha = float(area_km2) * 100.0
        return float((1.0 / 360.0) * float(c_val) * float(i_mm_h) * (s_mm_per_m ** 0.25) * (a_ha ** 0.75))

    @classmethod
    def _compute_series(
        cls,
        area_km2: float,
        tc_min: float,
        c_by_tr: dict[str, float],
        i_by_tr: dict[str, float],
        *,
        mean_slope_pct: Optional[float] = None,
        p10_24h_mm: Optional[float] = None,
        return_periods: tuple[int, ...] = RETURN_PERIODS,
    ) -> list[dict]:
        rows: list[dict] = []
        a_km2 = float(area_km2)
        a_ha = a_km2 * 100.0
        tc_s = float(tc_min) * 60.0
        has_slope = mean_slope_pct is not None and float(mean_slope_pct) > 0.0
        has_p10 = p10_24h_mm is not None and float(p10_24h_mm) > 0.0

        for tr in return_periods:
            k = str(int(tr))
            if k not in c_by_tr or k not in i_by_tr:
                continue
            c_v = float(c_by_tr[k])
            i_v = float(i_by_tr[k])
            q_m3s = (c_v * i_v * a_km2) / 3.6
            q_ls = q_m3s * 1000.0
            qs_m3s_km2 = (q_m3s / a_km2) if a_km2 > 0 else 0.0
            qs_ls_ha = (q_ls / a_ha) if a_ha > 0 else 0.0
            vol_m3 = q_m3s * tc_s  # Hidrograma triangular simétrico base 2·Tc: V = 0.5 * 2*Tc * Qp

            q_bz = (
                cls.compute_burkli_ziegler_q(c_v, i_v, float(mean_slope_pct), a_km2)
                if has_slope
                else None
            )
            q_emp = (
                cls.compute_empirical_q(float(p10_24h_mm), float(tr), a_km2)
                if has_p10
                else None
            )

            rows.append({
                "tr": int(tr),
                "c": round(c_v, 4),
                "i_mm_h": round(i_v, 3),
                "q_m3s": round(q_m3s, 4),
                "q_ls": round(q_ls, 2),
                "qs_m3s_km2": round(qs_m3s_km2, 4),
                "qs_ls_ha": round(qs_ls_ha, 2),
                "volume_m3": round(vol_m3, 1),
                "q_bz_m3s": round(q_bz, 4) if q_bz is not None else None,
                "q_bz_ls": round(q_bz * 1000.0, 2) if q_bz is not None else None,
                "q_emp_m3s": round(q_emp, 4) if q_emp is not None else None,
                "q_emp_ls": round(q_emp * 1000.0, 2) if q_emp is not None else None,
            })
        return rows

    @classmethod
    def compute(
        cls,
        *,
        area_km2: float,
        tc_min: float,
        tc_note: str = "",
        c_by_tr: dict[str, float],
        c_source_label: str = "Suárez (2001)",
        freq_payload: dict,
        primary_idf_method: str = "campos_bell",
        mean_slope_pct: Optional[float] = None,
        p10_24h_mm: Optional[float] = None,
        morpho_payload: Optional[dict] = None,
        runoff_c_payload: Optional[dict] = None,
        return_periods: tuple[int, ...] = RETURN_PERIODS,
    ) -> dict:
        """
        Ejecuta el cálculo unificado de los 3 métodos (Racional, Bürkli-Ziegler y
        Empírico) con comparativo dual IDF y sensibilidad frente a Tc del Paso 3.
        """
        if float(area_km2) <= 0.0:
            raise ValueError("El área de la cuenca debe ser mayor a cero.")
        if float(tc_min) <= 0.0:
            raise ValueError("El tiempo de concentración Tc (min) debe ser mayor a cero.")

        # Resolver pendiente media (%) y P10 (mm) automáticamente si no se pasan explícitos
        if mean_slope_pct is None and morpho_payload:
            slp_m = (morpho_payload.get("relief") or {}).get("mean_slope_percent")
            if slp_m is not None and float(slp_m) > 0.0:
                mean_slope_pct = float(slp_m)

        if p10_24h_mm is None and freq_payload:
            bq = freq_payload.get("basin_quantiles_24h_mm") or {}
            if "10" in bq and float(bq["10"]) > 0.0:
                p10_24h_mm = float(bq["10"])
            else:
                # Fallback desde intensidad a 24 h (1440 min) para Tr=10
                i24 = ((freq_payload.get("idf_campos_bell") or {}).get("intensities_mm_h") or {}).get("1440", {}).get("10")
                if i24 is not None and float(i24) > 0.0:
                    p10_24h_mm = float(i24) * 24.0

        ev1 = evaluate_intensity_at_tc(freq_payload, "campos_bell", tc_min, return_periods=return_periods)
        ev2 = evaluate_intensity_at_tc(freq_payload, "invias", tc_min, return_periods=return_periods)

        if primary_idf_method == "invias" and ev2 is not None:
            primary_ev, secondary_ev = ev2, ev1
        elif ev1 is not None:
            primary_ev, secondary_ev = ev1, ev2
        elif ev2 is not None:
            primary_ev, secondary_ev = ev2, None
        else:
            raise ValueError(
                "No se encontraron curvas IDF válidas en la Pestaña 5. "
                "Ejecuta primero el análisis de frecuencias e IDF (Paso 5.3)."
            )

        primary_rows = cls._compute_series(
            area_km2,
            tc_min,
            c_by_tr,
            primary_ev["intensities_mm_h"],
            mean_slope_pct=mean_slope_pct,
            p10_24h_mm=p10_24h_mm,
            return_periods=return_periods,
        )
        secondary_rows = (
            cls._compute_series(
                area_km2,
                tc_min,
                c_by_tr,
                secondary_ev["intensities_mm_h"],
                mean_slope_pct=mean_slope_pct,
                p10_24h_mm=p10_24h_mm,
                return_periods=return_periods,
            )
            if secondary_ev is not None
            else []
        )

        # Sensibilidad de Q100 frente a los métodos empíricos de Tc del Paso 3
        tc_sensitivity: list[dict] = []
        tc_block = (morpho_payload or {}).get("time_of_concentration") or {}
        c100 = float(c_by_tr.get("100", next(iter(c_by_tr.values()))))
        for m in tc_block.get("methods") or []:
            m_tc = float(m.get("minutes") or 0.0)
            if m_tc <= 0.0:
                continue
            ev_s = evaluate_intensity_at_tc(
                freq_payload, primary_ev["method_key"], m_tc, return_periods=(100,)
            )
            if ev_s and "100" in ev_s["intensities_mm_h"]:
                i100 = float(ev_s["intensities_mm_h"]["100"])
                q100 = (c100 * i100 * float(area_km2)) / 3.6
                tc_sensitivity.append({
                    "method": str(m.get("method", "")),
                    "tc_min": round(m_tc, 2),
                    "in_domain": bool(m.get("in_domain", True)),
                    "i100_mm_h": round(i100, 2),
                    "q100_m3s": round(q100, 4),
                })

        domain_check = classify_rational_area_domain(area_km2)
        q_by_tr_primary = {str(r["tr"]): r["q_m3s"] for r in primary_rows}
        q_bz_by_tr = {str(r["tr"]): r["q_bz_m3s"] for r in primary_rows if r["q_bz_m3s"] is not None}
        q_emp_by_tr = {str(r["tr"]): r["q_emp_m3s"] for r in primary_rows if r["q_emp_m3s"] is not None}

        return {
            "area_km2": round(float(area_km2), 6),
            "area_ha": round(float(area_km2) * 100.0, 3),
            "tc_min": round(float(tc_min), 3),
            "tc_note": str(tc_note or "").strip(),
            "mean_slope_pct": round(float(mean_slope_pct), 3) if mean_slope_pct is not None else None,
            "mean_slope_mm_per_m": round(float(mean_slope_pct) * 10.0, 2) if mean_slope_pct is not None else None,
            "p10_24h_mm": round(float(p10_24h_mm), 3) if p10_24h_mm is not None else None,
            "c_source_label": c_source_label,
            "c_by_tr": {str(k): round(float(v), 4) for k, v in c_by_tr.items()},
            "domain_check": domain_check,
            "primary_method_key": primary_ev["method_key"],
            "primary_method_label": primary_ev["method_label"],
            "primary_eval_mode": primary_ev["evaluation_mode"],
            "primary_rows": primary_rows,
            "q_by_tr_primary": q_by_tr_primary,
            "q_bz_by_tr": q_bz_by_tr,
            "q_emp_by_tr": q_emp_by_tr,
            "secondary_method_key": secondary_ev["method_key"] if secondary_ev else None,
            "secondary_method_label": secondary_ev["method_label"] if secondary_ev else None,
            "secondary_eval_mode": secondary_ev["evaluation_mode"] if secondary_ev else None,
            "secondary_rows": secondary_rows,
            "tc_sensitivity_q100": tc_sensitivity,
            "runoff_c_summary": runoff_c_payload,
        }

    @staticmethod
    def write_outlet_discharge_shapefile(
        *,
        pour_point_shp_path: str,
        output_shp_path: str,
        rational_result: dict,
        basin_name: str = "Cuenca",
    ) -> str:
        """
        Escribe la capa puntual 'caudal_racional_salida.shp' en el punto de
        drenaje con todos los caudales pico Q_TR2..Q_TR500 (m³/s) para carga
        y etiquetado cartográfico directo en QGIS.
        """
        if not os.path.isfile(pour_point_shp_path):
            raise FileNotFoundError(f"No se encontró el punto de drenaje: {pour_point_shp_path}")

        in_ds = ogr.Open(pour_point_shp_path)
        if in_ds is None:
            raise RuntimeError(f"No se pudo abrir el punto de drenaje: {pour_point_shp_path}")
        in_lyr = in_ds.GetLayer(0)
        in_feat = in_lyr.GetNextFeature()
        if in_feat is None or in_feat.GetGeometryRef() is None:
            in_ds = None
            raise ValueError("La capa de punto de drenaje está vacía.")
        pt_geom = in_feat.GetGeometryRef().Clone()
        srs = in_lyr.GetSpatialRef()
        srs_out = srs.Clone() if srs else None
        in_ds = None

        shp_drv = ogr.GetDriverByName("ESRI Shapefile")
        os.makedirs(os.path.dirname(os.path.abspath(output_shp_path)), exist_ok=True)
        target_shp = output_shp_path
        if os.path.exists(target_shp):
            try:
                shp_drv.DeleteDataSource(target_shp)
            except (OSError, RuntimeError) as exc:
                _LOG.debug("DeleteDataSource diferido en %s: %s", target_shp, exc)
            base_no_ext = os.path.splitext(target_shp)[0]
            for ext in (".shp", ".shx", ".dbf", ".prj", ".cpg", ".qix", ".fix"):
                cand = base_no_ext + ext
                if os.path.exists(cand):
                    try:
                        os.remove(cand)
                    except OSError as exc:
                        _LOG.debug("No se pudo eliminar %s: %s", cand, exc)
            # Si Windows/Google Drive aún mantiene bloqueado el archivo original,
            # escribir en una ruta alterna limpia en vez de abortar el Paso 6.
            if os.path.exists(target_shp):
                for rev in range(2, 20):
                    alt_shp = f"{base_no_ext}_r{rev}.shp"
                    if not os.path.exists(alt_shp):
                        target_shp = alt_shp
                        break

        out_ds = shp_drv.CreateDataSource(target_shp)
        if out_ds is None:
            raise RuntimeError(f"No se pudo crear el shapefile de salida: {target_shp}")
        out_lyr = out_ds.CreateLayer("caudal_racional_salida", srs=srs_out, geom_type=ogr.wkbPoint)
        out_lyr.CreateField(ogr.FieldDefn("CUENCA", ogr.OFTString))
        out_lyr.CreateField(ogr.FieldDefn("AREA_KM2", ogr.OFTReal))
        out_lyr.CreateField(ogr.FieldDefn("TC_MIN", ogr.OFTReal))
        out_lyr.CreateField(ogr.FieldDefn("IDF_MET", ogr.OFTString))
        out_lyr.CreateField(ogr.FieldDefn("DOMINIO", ogr.OFTString))

        q_map = rational_result.get("q_by_tr_primary") or {}
        q_bz_map = rational_result.get("q_bz_by_tr") or {}
        q_emp_map = rational_result.get("q_emp_by_tr") or {}
        for tr in RETURN_PERIODS:
            out_lyr.CreateField(ogr.FieldDefn(f"Q_TR{int(tr)}", ogr.OFTReal))
        for key_f in ("Q_BZ10", "Q_BZ50", "Q_BZ100", "Q_EMP10", "Q_EMP50", "Q_EMP100"):
            out_lyr.CreateField(ogr.FieldDefn(key_f, ogr.OFTReal))

        feat = ogr.Feature(out_lyr.GetLayerDefn())
        feat.SetGeometry(pt_geom)
        feat.SetField("CUENCA", str(basin_name)[:60])
        feat.SetField("AREA_KM2", float(rational_result["area_km2"]))
        feat.SetField("TC_MIN", float(rational_result["tc_min"]))
        feat.SetField("IDF_MET", str(rational_result["primary_method_key"])[:24])
        feat.SetField("DOMINIO", str(rational_result["domain_check"]["status"])[:16])
        for tr in RETURN_PERIODS:
            k = str(int(tr))
            if k in q_map:
                feat.SetField(f"Q_TR{int(tr)}", float(q_map[k]))
        for tr_s, fld in (("10", "Q_BZ10"), ("50", "Q_BZ50"), ("100", "Q_BZ100")):
            if tr_s in q_bz_map:
                feat.SetField(fld, float(q_bz_map[tr_s]))
        for tr_s, fld in (("10", "Q_EMP10"), ("50", "Q_EMP50"), ("100", "Q_EMP100")):
            if tr_s in q_emp_map:
                feat.SetField(fld, float(q_emp_map[tr_s]))
        out_lyr.CreateFeature(feat)
        feat = None
        out_ds = None
        return target_shp
