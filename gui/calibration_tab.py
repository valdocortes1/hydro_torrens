# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Pestaña 7 (Opcional): Calibración y Validación Hidrométrica (PyQt6 / QGIS 4)
 Archivo: gui/calibration_tab.py

 Permite cargar archivos CSV/XLSX de caudales observados (formato DHIME IDEAM o
 genérico internacional), identificar automáticamente la temporalidad de la serie,
 ejecutar QA/QC + Análisis de Frecuencias (11 distribuciones + IC-95 %) y contrastar
 o calibrar los modelos lluvia–escorrentía del Paso 6 (Agregado y Semi-distribuido).
-------------------------------------------------------------------------------
"""

from __future__ import annotations

from typing import Any, Optional

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.flow_calibration import parse_discharge_file
from .theme import wrap_in_scroll_area


class CalibrationTab(QWidget):
    """Pestaña 7 opcional de calibración y validación con caudales observados."""

    run_calibration_requested = pyqtSignal(dict)
    apply_calibrated_params_requested = pyqtSignal(dict)
    clear_calibration_requested = pyqtSignal()
    export_reports_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._is_running = False
        self._has_step6 = False
        self._parsed_stations: list[dict[str, Any]] = []
        self._last_result: Optional[dict[str, Any]] = None
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        h_split = QSplitter(Qt.Orientation.Horizontal, self)
        h_split.setChildrenCollapsible(False)
        outer.addWidget(h_split, stretch=1)

        # --- Panel izquierdo (controles + tablas) ---
        left_w = QWidget(h_split)
        left_col = QVBoxLayout(left_w)
        left_col.setContentsMargins(4, 4, 4, 4)
        left_col.setSpacing(6)

        self.lbl_banner = QLabel(
            "Paso opcional: carga un archivo CSV/XLSX de caudales observados (DHIME IDEAM o genérico) "
            "para validar los caudales del Paso 6, calcular métricas (PBIAS, KGE, NSE, IC-95 %) y anexar "
            "el capítulo de calibración al informe de caudales.",
            left_w,
        )
        self.lbl_banner.setWordWrap(True)
        self.lbl_banner.setStyleSheet(
            "background-color: #f0f9ff; color: #0c4a6e; border: 1px solid #bae6fd; "
            "border-radius: 5px; padding: 6px 8px; font-size: 10.5px;"
        )
        left_col.addWidget(self.lbl_banner)

        grp_cfg = QGroupBox("1. Serie de Caudales Observados (DHIME IDEAM / CSV / XLSX)", left_w)
        form = QFormLayout(grp_cfg)
        form.setVerticalSpacing(5)

        file_row = QHBoxLayout()
        self.btn_load_csv = QPushButton("Cargar CSV / XLSX de Caudales…", grp_cfg)
        self.btn_load_csv.clicked.connect(self._on_browse_file)
        self.lbl_file_info = QLabel("Sin archivo cargado.", grp_cfg)
        self.lbl_file_info.setWordWrap(True)
        self.lbl_file_info.setStyleSheet("color: #475569; font-size: 10px;")
        file_row.addWidget(self.btn_load_csv)
        file_row.addWidget(self.lbl_file_info, stretch=1)
        form.addRow(QLabel("Archivo:"), file_row)

        self.cbo_station = QComboBox(grp_cfg)
        self.cbo_station.currentIndexChanged.connect(self._on_station_changed)
        form.addRow(QLabel("Estación detectada:"), self.cbo_station)

        self.lbl_temporality = QLabel("Temporalidad: —", grp_cfg)
        self.lbl_temporality.setWordWrap(True)
        self.lbl_temporality.setStyleSheet("color: #0f5c7a; font-weight: 600; font-size: 10.5px;")
        form.addRow(QLabel("Temporalidad:"), self.lbl_temporality)

        self.cbo_target_node = QComboBox(grp_cfg)
        self.cbo_target_node.addItem("Cierre principal de la cuenca (Out)", "Out")
        form.addRow(QLabel("Nodo a calibrar:"), self.cbo_target_node)

        pk_row = QHBoxLayout()
        self.cbo_peak_factor = QComboBox(grp_cfg)
        self.cbo_peak_factor.addItem("Sin conversión (K = 1.00 — serie directa)", "none")
        self.cbo_peak_factor.addItem("Fuller (1914) automático según área A", "fuller")
        self.cbo_peak_factor.addItem("Factor manual (diario → instantáneo)", "manual")
        self.cbo_peak_factor.currentIndexChanged.connect(self._sync_peak_factor_spin)
        self.spn_peak_factor = QDoubleSpinBox(grp_cfg)
        self.spn_peak_factor.setRange(1.00, 3.00)
        self.spn_peak_factor.setDecimals(3)
        self.spn_peak_factor.setSingleStep(0.05)
        self.spn_peak_factor.setValue(1.15)
        self.spn_peak_factor.setEnabled(False)
        pk_row.addWidget(self.cbo_peak_factor, stretch=1)
        pk_row.addWidget(self.spn_peak_factor)
        form.addRow(QLabel("Factor pico inst.:"), pk_row)

        qc_row = QHBoxLayout()
        self.spn_min_months = QSpinBox(grp_cfg)
        self.spn_min_months.setRange(1, 12)
        self.spn_min_months.setValue(8)
        self.spn_min_months.setSuffix(" meses/año")
        self.spn_min_months.setToolTip("Mínimo de meses con dato para aceptar un año en la Serie de Máximos Anuales (AMS).")
        self.chk_exclude_low_mgbt = QCheckBox("Excluir atípicos bajos MGBT (Bulletin 17C)", grp_cfg)
        self.chk_exclude_low_mgbt.setChecked(True)
        qc_row.addWidget(self.spn_min_months)
        qc_row.addWidget(self.chk_exclude_low_mgbt, stretch=1)
        form.addRow(QLabel("Control QA/QC:"), qc_row)

        left_col.addWidget(grp_cfg)

        # Botones de acción
        act_row = QHBoxLayout()
        self.btn_run_cal = QPushButton("Ejecutar Calibración Hidrométrica", left_w)
        self.btn_run_cal.setObjectName("btnRun")
        self.btn_run_cal.setEnabled(False)
        self.btn_run_cal.clicked.connect(self._on_run_clicked)

        self.btn_apply_params = QPushButton("Aplicar CN / ρ calibrados a Paso 6", left_w)
        self.btn_apply_params.setEnabled(False)
        self.btn_apply_params.setToolTip(
            "Aplica el CN y factor de almacenamiento Clark sugeridos al Paso 6 para recalcular los caudales calibrados."
        )
        self.btn_apply_params.clicked.connect(self._on_apply_params_clicked)

        self.btn_clear_cal = QPushButton("Limpiar", left_w)
        self.btn_clear_cal.setEnabled(False)
        self.btn_clear_cal.clicked.connect(self._on_clear_clicked)

        act_row.addWidget(self.btn_run_cal, stretch=2)
        act_row.addWidget(self.btn_apply_params, stretch=2)
        act_row.addWidget(self.btn_clear_cal)
        left_col.addLayout(act_row)

        # Pestañas de tablas de resultados
        self.res_tabs = QTabWidget(left_w)

        tab_metrics = QWidget(self.res_tabs)
        lay_m = QVBoxLayout(tab_metrics)
        lay_m.setContentsMargins(4, 4, 4, 4)
        self.table_metrics = QTableWidget(tab_metrics)
        self.table_metrics.setColumnCount(8)
        self.table_metrics.setHorizontalHeaderLabels([
            "Modelo Paso 6", "Q10\n(m³/s)", "Q100\n(m³/s)", "PBIAS\n(%)",
            "KGE", "NSE", "RMSE\n(m³/s)", "Desempeño",
        ])
        self.table_metrics.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table_metrics.verticalHeader().setVisible(False)
        self.table_metrics.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table_metrics.setAlternatingRowColors(True)
        self.table_metrics.setMinimumHeight(140)
        lay_m.addWidget(self.table_metrics)
        self.res_tabs.addTab(tab_metrics, "Métricas vs. Aforo")

        tab_q = QWidget(self.res_tabs)
        lay_q = QVBoxLayout(tab_q)
        lay_q.setContentsMargins(4, 4, 4, 4)
        self.table_quantiles = QTableWidget(tab_q)
        self.table_quantiles.setColumnCount(7)
        self.table_quantiles.setHorizontalHeaderLabels([
            "Tr\n(años)", "Q obs.\n(m³/s)", "IC 95%\nInf.", "IC 95%\nSup.",
            "HU Clark\n(m³/s)", "Semi-dist.\n(m³/s)", "Calibrado\n(m³/s)",
        ])
        self.table_quantiles.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table_quantiles.verticalHeader().setVisible(False)
        self.table_quantiles.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table_quantiles.setAlternatingRowColors(True)
        self.table_quantiles.setMinimumHeight(140)
        lay_q.addWidget(self.table_quantiles)
        self.res_tabs.addTab(tab_q, "Cuantiles Q(Tr) e IC 95%")

        tab_opt = QWidget(self.res_tabs)
        lay_o = QVBoxLayout(tab_opt)
        lay_o.setContentsMargins(6, 6, 6, 6)
        self.lbl_opt_summary = QLabel(
            "Ejecuta la calibración para estimar el ajuste físicamente acotado de CN y almacenamiento Clark (ρ) / PRF SCS.",
            tab_opt,
        )
        self.lbl_opt_summary.setWordWrap(True)
        self.lbl_opt_summary.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        lay_o.addWidget(self.lbl_opt_summary)
        self.res_tabs.addTab(tab_opt, "Parámetros Calibrados")

        left_col.addWidget(self.res_tabs, stretch=1)
        h_split.addWidget(wrap_in_scroll_area(left_w, h_split))

        # --- Panel derecho (gráfico + síntesis multidisciplinar) ---
        right_w = QWidget(h_split)
        right_col = QVBoxLayout(right_w)
        right_col.setContentsMargins(4, 4, 4, 4)
        right_col.setSpacing(6)

        grp_plot = QGroupBox("Diagnóstico Gráfico de Calibración Hidrométrica", right_w)
        p_lay = QVBoxLayout(grp_plot)
        p_ctrl = QHBoxLayout()
        self.cbo_plot_mode = QComboBox(grp_plot)
        self.cbo_plot_mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cbo_plot_mode.setMinimumContentsLength(22)
        self.cbo_plot_mode.addItem("Frecuencia Q(Tr) + IC-95% vs. Modelos Paso 6", "freq_compare")
        self.cbo_plot_mode.addItem("Serie Histórica AMS + Tendencia Mann-Kendall", "ams_trend")
        self.cbo_plot_mode.currentIndexChanged.connect(self._redraw_plot)
        p_ctrl.addWidget(self.cbo_plot_mode, stretch=1)
        p_lay.addLayout(p_ctrl)

        self.fig = Figure(figsize=(4.4, 3.3), tight_layout=True)
        self.canvas = FigureCanvas(self.fig)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.canvas.setMinimumSize(320, 250)
        p_lay.addWidget(self.canvas, stretch=1)
        right_col.addWidget(grp_plot, stretch=2)

        grp_diag = QGroupBox("Síntesis Multidisciplinar (Pasos 3–6 vs. Estación Observada)", right_w)
        d_lay = QVBoxLayout(grp_diag)
        self.lbl_diagnosis = QLabel(
            "Carga los caudales observados y ejecuta la calibración para ver el análisis cruzado "
            "con coberturas/CN, morfometría, lluvias e hidrogramas del Paso 6.",
            grp_diag,
        )
        self.lbl_diagnosis.setWordWrap(True)
        self.lbl_diagnosis.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.lbl_diagnosis.setStyleSheet("color: #334155; font-size: 10.5px;")
        d_lay.addWidget(self.lbl_diagnosis)

        rep_row = QHBoxLayout()
        rep_row.addStretch(1)
        self.btn_open_reports = QPushButton("Exportar Informe de Caudales + Calibración…", grp_diag)
        self.btn_open_reports.setEnabled(False)
        self.btn_open_reports.clicked.connect(self.export_reports_requested.emit)
        rep_row.addWidget(self.btn_open_reports)
        d_lay.addLayout(rep_row)
        right_col.addWidget(grp_diag, stretch=1)

        h_split.addWidget(wrap_in_scroll_area(right_w, h_split))
        h_split.setStretchFactor(0, 11)
        h_split.setStretchFactor(1, 10)
        self._redraw_plot()

    # =====================================================================
    # CONTEXTO Y ESTADO
    # =====================================================================
    def set_step6_context(self, rational_result: Optional[dict]) -> None:
        """Sincroniza disponibilidad del Paso 6 y los nodos (Out + J1..Jn) calibrables."""
        self._has_step6 = bool(
            rational_result
            and (
                rational_result.get("enabled")
                or rational_result.get("primary_rows")
                or rational_result.get("unit_hydrographs")
                or rational_result.get("area_km2")
            )
        )
        prev_node = self.cbo_target_node.currentData() or "Out"
        self.cbo_target_node.blockSignals(True)
        self.cbo_target_node.clear()
        self.cbo_target_node.addItem("Cierre principal de la cuenca (Out)", "Out")
        sd = (rational_result or {}).get("semi_distributed") or {}
        if sd.get("enabled"):
            for jc in ((sd.get("topology") or {}).get("junctions") or []):
                jid = str(jc.get("id") or "")
                if jid and not jc.get("is_outlet"):
                    self.cbo_target_node.addItem(f"Confluencia interna {jid} (Semi-distribuido)", jid)
        idx = self.cbo_target_node.findData(prev_node)
        self.cbo_target_node.setCurrentIndex(idx if idx >= 0 else 0)
        self.cbo_target_node.blockSignals(False)

        if not self._has_step6:
            self.lbl_banner.setText(
                "Completa primero el Paso 6 (Caudales de Diseño) para poder contrastar y calibrar "
                "frente a una serie de caudales observados."
            )
            self.lbl_banner.setStyleSheet(
                "background-color: #fef3c7; color: #78350f; border: 1px solid #fde68a; "
                "border-radius: 5px; padding: 6px 8px; font-size: 10.5px;"
            )
        else:
            self.lbl_banner.setText(
                "Paso 6 listo: carga un archivo CSV/XLSX de caudales observados (DHIME IDEAM o genérico) "
                "para validar los caudales modelados y anexar el análisis de calibración al informe HTML."
            )
            self.lbl_banner.setStyleSheet(
                "background-color: #f0f9ff; color: #0c4a6e; border: 1px solid #bae6fd; "
                "border-radius: 5px; padding: 6px 8px; font-size: 10.5px;"
            )
        self._refresh_buttons()

    def set_processing_state(self, running: bool) -> None:
        self._is_running = bool(running)
        self.btn_load_csv.setEnabled(not running)
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        idle = not self._is_running
        has_st = bool(self._parsed_stations)
        has_res = bool(self._last_result and self._last_result.get("enabled"))
        opt_ok = bool(has_res and ((self._last_result or {}).get("optimization") or {}).get("available"))
        self.btn_run_cal.setEnabled(idle and self._has_step6 and has_st)
        self.btn_apply_params.setEnabled(idle and opt_ok)
        self.btn_clear_cal.setEnabled(idle and (has_res or has_st))
        self.btn_open_reports.setEnabled(idle and has_res)

    def _sync_peak_factor_spin(self) -> None:
        self.spn_peak_factor.setEnabled(self.cbo_peak_factor.currentData() == "manual")

    def _on_browse_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Seleccionar archivo de caudales observados (DHIME IDEAM / CSV / XLSX)",
            "",
            "Archivos de datos (*.csv *.xlsx *.xls *.txt);;Todos (*.*)",
        )
        if not path:
            return
        try:
            stations = parse_discharge_file(path)
        except Exception as err:
            QMessageBox.warning(self, "HydroTorrens — Calibración", f"No se pudo leer el archivo:\n{err}")
            return

        self._parsed_stations = stations
        self.lbl_file_info.setText(f"{stations[0]['source_file']} ({len(stations)} estación(es))")
        self.cbo_station.blockSignals(True)
        self.cbo_station.clear()
        for idx, st in enumerate(stations):
            self.cbo_station.addItem(
                f"{st['station_code']} — {st['station_name']} ({st['n_raw_records']} reg.)", idx
            )
        self.cbo_station.blockSignals(False)
        self._on_station_changed(0)
        self._refresh_buttons()

    def _on_station_changed(self, idx: int) -> None:
        if 0 <= idx < len(self._parsed_stations):
            st = self._parsed_stations[idx]
            self.lbl_temporality.setText(
                f"{st['temporality_label']} · {st['start_date']} a {st['end_date']} "
                f"({st['n_raw_records']} registros · {st['temporality_reason']})"
            )
        else:
            self.lbl_temporality.setText("Temporalidad: —")

    def _on_run_clicked(self) -> None:
        idx = self.cbo_station.currentIndex()
        if not (0 <= idx < len(self._parsed_stations)):
            return
        self.run_calibration_requested.emit({
            "station_data": self._parsed_stations[idx],
            "target_node": str(self.cbo_target_node.currentData() or "Out"),
            "peak_factor_mode": str(self.cbo_peak_factor.currentData() or "none"),
            "manual_peak_factor": float(self.spn_peak_factor.value()),
            "min_months_per_year": int(self.spn_min_months.value()),
            "exclude_low_outliers": self.chk_exclude_low_mgbt.isChecked(),
        })

    def _on_apply_params_clicked(self) -> None:
        opt = (self._last_result or {}).get("optimization") or {}
        clk = opt.get("clark_calibrated") or {}
        scs = opt.get("scs_calibrated") or {}
        if not opt.get("available"):
            return
        self.apply_calibrated_params_requested.emit({
            "cn_amc2": clk.get("cn_amc2"),
            "clark_r_ratio": clk.get("clark_r_ratio"),
            "clark_r_min": clk.get("clark_r_min"),
            "scs_prf": scs.get("scs_prf"),
        })

    def _on_clear_clicked(self) -> None:
        self._parsed_stations = []
        self._last_result = None
        self.cbo_station.clear()
        self.lbl_file_info.setText("Sin archivo cargado.")
        self.lbl_temporality.setText("Temporalidad: —")
        self.table_metrics.setRowCount(0)
        self.table_quantiles.setRowCount(0)
        self.lbl_opt_summary.setText(
            "Ejecuta la calibración para estimar el ajuste físicamente acotado de CN y almacenamiento Clark (ρ) / PRF SCS."
        )
        self.lbl_diagnosis.setText("Calibración eliminada de la sesión activa.")
        self._redraw_plot()
        self._refresh_buttons()
        self.clear_calibration_requested.emit()

    # =====================================================================
    # VISUALIZACIÓN DE RESULTADOS
    # =====================================================================
    def display_results(self, result: Optional[dict]) -> None:
        """Renderiza tablas, parámetros sugeridos, síntesis y gráficos del Paso 7."""
        self._last_result = result if (result and result.get("enabled")) else None
        if not self._last_result:
            self.table_metrics.setRowCount(0)
            self.table_quantiles.setRowCount(0)
            self._redraw_plot()
            self._refresh_buttons()
            return

        res = self._last_result
        st = res.get("station") or {}
        afh = res.get("frequency_analysis") or {}
        self.lbl_file_info.setText(f"{st.get('source_file', '—')} · {st.get('station_code', '—')}")
        self.lbl_temporality.setText(
            f"{st.get('temporality_label', '—')} · n = {afh.get('n_years', 0)} años válidos · "
            f"Mejor ajuste: {afh.get('best_distribution', '—')} · {res.get('peak_factor_label', '')}"
        )

        # Tabla 1: Métricas comparativas
        comps = res.get("model_comparisons") or []
        self.table_metrics.setRowCount(len(comps))
        for r_i, c in enumerate(comps):
            m = c["metrics"]
            qm = c.get("quantiles_m3s") or {}
            vals = [
                c["model_label"],
                f"{float(qm['10']):.1f}" if "10" in qm else "—",
                f"{float(qm['100']):.1f}" if "100" in qm else "—",
                f"{m['pbias_pct']:+.1f}%",
                f"{m['kge']:.3f}",
                f"{m['nse']:.3f}",
                f"{m['rmse_m3s']:.1f}",
                m["rating"],
            ]
            for c_i, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                if c_i > 0 and c_i < 7:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if c_i == 7:
                    if m["rating"] == "Muy Bueno":
                        it.setBackground(QColor("#dcfce7"))
                        it.setForeground(QColor("#166534"))
                    elif m["rating"] == "Bueno":
                        it.setBackground(QColor("#e0f2fe"))
                        it.setForeground(QColor("#075985"))
                    elif m["rating"] == "Satisfactorio":
                        it.setBackground(QColor("#fef3c7"))
                        it.setForeground(QColor("#92400e"))
                    else:
                        it.setBackground(QColor("#fee2e2"))
                        it.setForeground(QColor("#991b1b"))
                self.table_metrics.setItem(r_i, c_i, it)

        # Tabla 2: Cuantiles Q(Tr)
        q_obs = res.get("observed_quantiles_m3s") or {}
        ci_lo = res.get("ci_95_low_m3s") or {}
        ci_hi = res.get("ci_95_high_m3s") or {}
        c_clk = next((c["quantiles_m3s"] for c in comps if c["model_key"] == "clark_uh"), {})
        c_sd = next((c["quantiles_m3s"] for c in comps if c["model_key"] == "semidist"), {})
        c_opt = (((res.get("optimization") or {}).get("clark_calibrated") or {}).get("quantiles_m3s")) or {}
        trs_show = [t for t in (2, 5, 10, 25, 50, 100, 200, 500) if str(t) in q_obs]
        self.table_quantiles.setRowCount(len(trs_show))
        for r_i, tr in enumerate(trs_show):
            k = str(tr)
            row_vals = [
                str(tr),
                f"{float(q_obs[k]):.1f}",
                f"{float(ci_lo[k]):.1f}" if k in ci_lo else "—",
                f"{float(ci_hi[k]):.1f}" if k in ci_hi else "—",
                f"{float(c_clk[k]):.1f}" if k in c_clk else "—",
                f"{float(c_sd[k]):.1f}" if k in c_sd else "—",
                f"{float(c_opt[k]):.1f}" if k in c_opt else "—",
            ]
            for c_i, txt in enumerate(row_vals):
                it = QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table_quantiles.setItem(r_i, c_i, it)

        # Pestaña 3: Parámetros calibrados sugeridos
        opt = res.get("optimization") or {}
        if opt.get("available"):
            bp = opt["base_params"]
            ck = opt["clark_calibrated"]
            sc = opt["scs_calibrated"]
            self.lbl_opt_summary.setText(
                f"<b>Parámetros base (Paso 6):</b> CN(AMC-II) = {bp['cn_amc2']:.2f} · "
                f"Clark ρ = {bp['clark_r_ratio']:.3f} (R = {bp['clark_r_min']:.0f} min) · SCS PRF = {bp['scs_prf']}<br><br>"
                f"<b>Ajuste calibrado HU Clark (acotado CN ±8, ρ ∈ [0.25, 0.78]):</b><br>"
                f"• CN = <b>{ck['cn_amc2']:.2f}</b> (ΔCN = {ck['delta_cn']:+.2f}) · "
                f"ρ = <b>{ck['clark_r_ratio']:.3f}</b> (R = {ck['clark_r_min']:.0f} min, Δρ = {ck['delta_rho']:+.3f})<br>"
                f"• Desempeño post-calibración: <b>PBIAS = {ck['metrics']['pbias_pct']:+.1f}%</b> · "
                f"<b>KGE = {ck['metrics']['kge']:.3f}</b> · <b>NSE = {ck['metrics']['nse']:.3f}</b> · "
                f"Q100 = {ck['quantiles_m3s'].get('100', 0):.1f} m³/s<br><br>"
                f"<b>Ajuste calibrado HU SCS (acotado CN ±8, PRF ∈ [200, 600]):</b><br>"
                f"• CN = <b>{sc['cn_amc2']:.2f}</b> · PRF = <b>{sc['scs_prf']}</b> · "
                f"PBIAS = {sc['metrics']['pbias_pct']:+.1f}% · KGE = {sc['metrics']['kge']:.3f}"
            )
        else:
            self.lbl_opt_summary.setText(str(opt.get("reason") or "Optimización no disponible."))

        # Síntesis multidisciplinar
        syn = res.get("synthesis") or {}
        paras = syn.get("paragraphs") or []
        recs = syn.get("recommendations") or []
        diag_html = "<br><br>".join(paras[:3])
        if recs:
            diag_html += "<br><br><b>Recomendaciones:</b><br>• " + "<br>• ".join(recs[:2])
        self.lbl_diagnosis.setText(diag_html)

        self._redraw_plot()
        self._refresh_buttons()

    def _redraw_plot(self) -> None:
        self.fig.clear()
        ax = self.fig.add_subplot(111)
        if not self._last_result:
            ax.text(0.5, 0.5, "Sin calibración activa.\nCarga un CSV/XLSX de caudales observados.", ha="center", va="center", color="#64748b", fontsize=9)
            ax.axis("off")
            self.canvas.draw()
            return

        res = self._last_result
        mode = str(self.cbo_plot_mode.currentData() or "freq_compare")
        if mode == "ams_trend":
            ams = res.get("ams_rows") or []
            yrs = [r["year"] for r in ams]
            qs = [r["q_scaled_m3s"] for r in ams]
            ax.plot(yrs, qs, "-o", color="#0072b2", markersize=3.5, linewidth=1.3, label="AMS Qmax observado")
            mk = res.get("mann_kendall") or {}
            if mk.get("available") and len(yrs) >= 3:
                ym = float(sum(yrs)) / len(yrs)
                qm = float(sum(qs)) / len(qs)
                sl = float(mk["sen_slope_per_yr"])
                ax.plot(yrs, [qm + sl * (y - ym) for y in yrs], "--", color="#d55e00", linewidth=1.4, label=f"Sen ({mk['sen_slope_per_decade']:+.1f} m³/s/déc.)")
            pet = res.get("pettitt") or {}
            if pet.get("available") and not pet.get("homogeneous") and pet.get("change_year"):
                ax.axvline(pet["change_year"], color="#cc79a7", linestyle=":", linewidth=1.3, label=f"Pettitt ({pet['change_year']})")
            ax.set_xlabel("Año", fontsize=8)
            ax.set_ylabel("Caudal máximo anual (m³/s)", fontsize=8)
            ax.set_title(f"Serie AMS — {res['station'].get('station_code', '')}", fontsize=9)
            ax.grid(True, linestyle="--", alpha=0.3)
            ax.legend(fontsize=7)
        else:
            afh = res.get("frequency_analysis") or {}
            q_obs = res.get("observed_quantiles_m3s") or {}
            ci_lo = res.get("ci_95_low_m3s") or {}
            ci_hi = res.get("ci_95_high_m3s") or {}
            trs = [t for t in (2, 5, 10, 15, 20, 25, 50, 100, 200, 500) if str(t) in q_obs]
            obs_y = [float(q_obs[str(t)]) for t in trs]
            if all(str(t) in ci_lo and str(t) in ci_hi for t in trs):
                ax.fill_between(
                    trs,
                    [float(ci_lo[str(t)]) for t in trs],
                    [float(ci_hi[str(t)]) for t in trs],
                    color="#94a3b8",
                    alpha=0.22,
                    label="IC 95 % observado",
                )
            emp = afh.get("empirical") or {}
            if emp.get("return_periods") and emp.get("values_mm"):
                ax.scatter(emp["return_periods"], emp["values_mm"], s=14, color="#0e2841", zorder=5, label="Aforos empíricos")
            ax.plot(trs, obs_y, "-", color="#0e2841", linewidth=2.0, label=f"Observado ({afh.get('best_distribution', '')})")
            palette = {"clark_uh": ("#0072b2", "--"), "scs_uh": ("#009e73", "-."), "semidist": ("#d55e00", ":"), "rational": ("#cc79a7", "--")}
            for c in (res.get("model_comparisons") or []):
                mk_k = c["model_key"]
                if mk_k in palette:
                    col, ls = palette[mk_k]
                    qm = c["quantiles_m3s"]
                    ys = [float(qm[str(t)]) for t in trs if str(t) in qm]
                    xs = [t for t in trs if str(t) in qm]
                    ax.plot(xs, ys, ls, color=col, linewidth=1.6, label=f"{c['model_label']} ({c['metrics']['pbias_pct']:+.0f}%)")
            opt_clk = ((res.get("optimization") or {}).get("clark_calibrated") or {}).get("quantiles_m3s")
            if opt_clk:
                ys_c = [float(opt_clk[str(t)]) for t in trs if str(t) in opt_clk]
                xs_c = [t for t in trs if str(t) in opt_clk]
                ax.plot(xs_c, ys_c, "-", color="#15803d", linewidth=1.8, label="HU Clark Calibrado")
            ax.set_xscale("log")
            ax.set_xticks([2, 5, 10, 25, 50, 100, 200, 500])
            ax.get_xaxis().set_major_formatter(lambda v, _: f"{int(v)}")
            ax.set_xlabel("Periodo de retorno Tr (años)", fontsize=8)
            ax.set_ylabel("Caudal pico Q (m³/s)", fontsize=8)
            ax.set_title(f"Calibración Q(Tr) — Nodo {res.get('target_node', 'Out')}", fontsize=9)
            ax.grid(True, which="both", linestyle="--", alpha=0.25)
            ax.legend(fontsize=6.6, loc="upper left")

        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        self.canvas.draw()
