"""Tab 2 lab telemetry tools (pause, peaks, PNG export, CSV replay, tag audit)."""

import csv
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QFileDialog,
    QMessageBox,
)
import pyqtgraph as pg

from lab_report import LabReportData, export_lab_report
from maintenance_tracker import DriveMaintenanceRecord, summarize_maintenance_records
from plc_transport import DEFAULT_BACKEND
from plc_worker import DEFAULT_TAG_PROFILE
from tag_audit_dialog import TagAuditDialog
from app_paths import writable_app_dir
from ui_constants import TREND_HISTORY_POINTS

MULTI_AXIS_CURVE_COLORS: tuple[str, ...] = ("#34d399", "#a78bfa", "#fb7185", "#22d3ee", "#facc15")


class TelemetryToolsMixin:
    """Mixin for SoftHMIController (uses controller attributes)."""

    # --- Tab 2: Lab Telemetry Tools ---

    @Slot(bool)
    def _on_show_follow_err_toggled(self, checked: bool) -> None:
        if hasattr(self, "curve_follow_err"):
            self.curve_follow_err.setVisible(bool(checked))
            if checked and self._time_buf and len(self._follow_err_buf) == len(self._time_buf):
                self.curve_follow_err.setData(list(self._time_buf), list(self._follow_err_buf))
        self._refresh_peak_stats_label()

    def _sync_multi_axis_trend_curves(self) -> None:
        axes = self._get_axes_list() if hasattr(self, "_get_axes_list") else []
        multi = len(axes) > 1
        show_curves = bool(
            multi
            and hasattr(self, "chk_show_all_axes_trend")
            and self.chk_show_all_axes_trend.isChecked()
        )
        if hasattr(self, "chk_show_all_axes_trend"):
            self.chk_show_all_axes_trend.setVisible(multi)
        if not hasattr(self, "plot_widget"):
            return

        plot_item = self.plot_widget.getPlotItem()
        inactive_axes = [
            ax for ax in axes if str(ax.get("axis_id", "")) and str(ax.get("axis_id", "")) != self._active_axis_id
        ]
        inactive_ids = {str(ax["axis_id"]) for ax in inactive_axes}

        for old_aid in [aid for aid in self._axis_vel_curves if aid not in inactive_ids]:
            old_curve = self._axis_vel_curves.pop(old_aid)
            if hasattr(self, "_legend") and self._legend is not None:
                try:
                    self._legend.removeItem(old_curve)
                except Exception:
                    pass
            try:
                plot_item.removeItem(old_curve)
            except Exception:
                pass

        for idx, ax in enumerate(inactive_axes):
            aid = str(ax["axis_id"])
            if aid not in self._axis_vel_curves:
                color = MULTI_AXIS_CURVE_COLORS[idx % len(MULTI_AXIS_CURVE_COLORS)]
                label = str(ax.get("label", aid))
                curve = plot_item.plot(
                    pen=pg.mkPen(color, width=1.6, style=Qt.PenStyle.DotLine),
                    name=f"{label} Vel",
                )
                self._axis_vel_curves[aid] = curve
                self._axis_vel_bufs.setdefault(aid, deque(maxlen=TREND_HISTORY_POINTS))
            self._axis_vel_curves[aid].setVisible(show_curves)

    def _refresh_multi_axis_trend_curves(self, t_list: list[float]) -> None:
        for aid, curve in self._axis_vel_curves.items():
            if not curve.isVisible():
                continue
            buf = self._axis_vel_bufs.get(aid)
            if buf is not None and len(buf) == len(t_list):
                curve.setData(t_list, list(buf))

    def _clear_multi_axis_trend_bufs(self) -> None:
        for buf in self._axis_vel_bufs.values():
            buf.clear()
        for curve in self._axis_vel_curves.values():
            curve.setData([], [])

    @Slot(bool)
    def _on_show_all_axes_trend_toggled(self, checked: bool) -> None:
        self._sync_multi_axis_trend_curves()
        if checked and self._time_buf:
            self._refresh_multi_axis_trend_curves(list(self._time_buf))

    @Slot()
    def _on_pause_trend_clicked(self) -> None:
        self._trend_paused = self.btn_pause_trend.isChecked()
        self.btn_pause_trend.setText("Resume Trend" if self._trend_paused else "Pause Trend")
        if not self._trend_paused and self._time_buf:
            t_list = list(self._time_buf)
            self.curve_vel.setData(t_list, list(self._vel_buf))
            self.curve_torque.setData(t_list, list(self._torque_buf))
            if hasattr(self, "curve_follow_err") and len(self._follow_err_buf) == len(t_list):
                self.curve_follow_err.setData(t_list, list(self._follow_err_buf))
            if hasattr(self, "chk_show_all_axes_trend") and self.chk_show_all_axes_trend.isChecked():
                self._refresh_multi_axis_trend_curves(t_list)

    @Slot()
    def _on_reset_peaks_clicked(self) -> None:
        self._peak_vel_pls = 0.0
        self._peak_torque = 0.0
        self._peak_follow_err_pls = 0.0
        self._refresh_peak_stats_label()

    def _refresh_peak_stats_label(self) -> None:
        if not hasattr(self, "lbl_peak_stats"):
            return
        vel_disp = self._scaler.to_display(self._peak_vel_pls)
        vel_dec = self._scaler.vel_decimals()
        peak_rpm = self._scaler.to_rpm(self._peak_vel_pls)
        fe_part = ""
        show_fe = hasattr(self, "chk_show_follow_err") and self.chk_show_follow_err.isChecked()
        if show_fe or self._peak_follow_err_pls > 0.0:
            fe_disp = self._scaler.to_display(self._peak_follow_err_pls)
            fe_part = f" | Peak FE: {fe_disp:,.2f} {self._scaler.unit}"
        self.lbl_peak_stats.setText(
            f"Peaks: {vel_disp:,.{vel_dec}f} {self._scaler.unit}/s ({peak_rpm:,.1f} RPM) | "
            f"{self._peak_torque:.1f}% trq{fe_part}"
        )

    @Slot()
    def _on_export_chart_clicked(self) -> None:
        out_path = self.export_trend_png()
        QMessageBox.information(self.window, "Chart Exported", f"Saved trend snapshot to:\n{out_path}")

    def export_trend_png(self, target_path: Path | None = None) -> Path:
        """Capture the live trend chart frame as a PNG for student lab reports."""
        if target_path is None:
            logs_dir = writable_app_dir() / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = logs_dir / f"trend_{stamp}.png"
        else:
            out_path = target_path
            out_path.parent.mkdir(parents=True, exist_ok=True)
        pixmap = self.frame_trend_chart.grab()
        pixmap.save(str(out_path), "PNG")
        self._append_alarm("INFO", "EXPORT", f"Exported trend chart to {out_path.name}.")
        self.statusbar.showMessage(f"Exported chart PNG: {out_path}")
        return out_path

    def _on_trend_mouse_moved(self, pos: Any) -> None:
        if not self._time_buf:
            return
        plot_item = self.plot_widget.getPlotItem()
        if not plot_item.vb.sceneBoundingRect().contains(pos):
            self._cursor_vline.setVisible(False)
            return
        mouse_point = plot_item.vb.mapSceneToView(pos)
        t_val = float(mouse_point.x())
        t_list = list(self._time_buf)
        idx = min(range(len(t_list)), key=lambda i: abs(t_list[i] - t_val))
        t_near = t_list[idx]
        v_near = list(self._vel_buf)[idx]
        trq_near = list(self._torque_buf)[idx]
        vel_pls = self._scaler.to_plc(v_near)
        rpm = self._scaler.to_rpm(vel_pls)
        vel_dec = self._scaler.vel_decimals()
        self._cursor_vline.setPos(t_near)
        self._cursor_vline.setVisible(True)
        self.lbl_cursor_readout.setText(
            f"Cursor @ t={t_near:.2f}s | Vel={v_near:,.{vel_dec}f} {self._scaler.unit}/s ({rpm:,.1f} RPM) | Torque={trq_near:+.1f}%"
        )

    @Slot()
    def _on_load_csv_clicked(self) -> None:
        logs_dir = writable_app_dir() / "logs"
        path_str, _ = QFileDialog.getOpenFileName(
            self.window,
            "Load CSV Telemetry for Offline Replay",
            str(logs_dir if logs_dir.exists() else writable_app_dir()),
            "CSV Files (*.csv)",
        )
        if path_str:
            try:
                rows = self.load_csv_replay(Path(path_str))
                self._append_alarm("INFO", "REPLAY", f"Loaded {rows} samples from {Path(path_str).name}.")
            except Exception as exc:
                QMessageBox.warning(self.window, "CSV Replay Failed", str(exc))

    def load_csv_replay(self, csv_path: Path) -> int:
        """Load a recorded telemetry CSV into the Tab 2 trend chart for offline analysis."""
        times: list[float] = []
        vels_pls: list[float] = []
        trqs: list[float] = []
        follow_errs_pls: list[float] = []
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                times.append(float(row["elapsed_s"]))
                vels_pls.append(float(row["actual_vel_pls_s"]))
                trqs.append(float(row["actual_torque_pct"]))
                raw_fe = row.get("follow_err_pls")
                follow_errs_pls.append(float(raw_fe) if raw_fe not in (None, "") else 0.0)
        if not times:
            raise ValueError("CSV file contains no telemetry rows.")

        self._trend_paused = True
        self.btn_pause_trend.setChecked(True)
        self.btn_pause_trend.setText("Resume Trend")
        buf_maxlen = max(TREND_HISTORY_POINTS, len(times))
        self._time_buf = deque(times, maxlen=buf_maxlen)
        self._vel_buf = deque(
            (self._scaler.to_display(v) for v in vels_pls),
            maxlen=buf_maxlen,
        )
        self._torque_buf = deque(trqs, maxlen=buf_maxlen)
        self._follow_err_buf = deque(
            (self._scaler.to_display(fe) for fe in follow_errs_pls),
            maxlen=buf_maxlen,
        )
        self._peak_vel_pls = max(abs(v) for v in vels_pls)
        self._peak_torque = max(abs(q) for q in trqs)
        self._peak_follow_err_pls = max((abs(fe) for fe in follow_errs_pls), default=0.0)
        self._refresh_peak_stats_label()
        t_list = list(self._time_buf)
        self.curve_vel.setData(t_list, list(self._vel_buf))
        self.curve_torque.setData(t_list, list(self._torque_buf))
        if hasattr(self, "curve_follow_err"):
            self.curve_follow_err.setData(t_list, list(self._follow_err_buf))
        if hasattr(self, "_clear_multi_axis_trend_bufs"):
            self._clear_multi_axis_trend_bufs()
        self.lbl_record_status.setText(f"Replaying: {csv_path.name} ({len(times)} rows)")
        return len(times)

    @Slot()
    def _on_export_report_clicked(self) -> None:
        logs_dir = writable_app_dir() / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path_str, selected_filter = QFileDialog.getSaveFileName(
            self.window,
            "Export Lab Report",
            str(logs_dir / f"lab_report_{stamp}.html"),
            "HTML Lab Report (*.html);;Markdown Lab Report (*.md)",
        )
        if not path_str:
            return
        target = Path(path_str)
        if "Markdown" in selected_filter and target.suffix.lower() not in (".md", ".markdown"):
            target = target.with_suffix(".md")
        elif "HTML" in selected_filter and target.suffix.lower() not in (".html", ".htm"):
            target = target.with_suffix(".html")
        out_path = self.export_lab_report(target)
        QMessageBox.information(self.window, "Lab Report Exported", f"Saved lab report to:\n{out_path}")

    def export_lab_report(self, target_path: Path | None = None) -> Path:
        """Generate a one-click HTML or Markdown lab report with chart, peaks, sequence, and alarms."""
        logs_dir = writable_app_dir() / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = Path(target_path) if target_path is not None else (logs_dir / f"lab_report_{stamp}.html")
        out_path.parent.mkdir(parents=True, exist_ok=True)

        is_md = out_path.suffix.lower() in (".md", ".markdown")
        chart_path = (
            out_path.with_name(f"{out_path.stem}_trend.png")
            if is_md
            else out_path.with_name(f"._{out_path.stem}_tmp_trend.png")
        )
        self.frame_trend_chart.grab().save(str(chart_path), "PNG")

        ui_cfg = self._config.get("ui_customization", {})
        station_title = str(ui_cfg.get("station_title", "SoftHMI | NJ301-1100"))
        mode_str = (
            "Simulation Mode"
            if self.chk_sim_mode.isChecked()
            else f"Live PLC ({self._conn_state})"
        )
        ax_active = dict(self._get_active_axis_dict())
        maint_records = dict(self._config.get("maintenance_records", {}))
        if not maint_records:
            node = int(ax_active.get("ecat_node", 1) or 1)
            drv_key = f"Node {node}"
            maint_records = {
                drv_key: DriveMaintenanceRecord(
                    drive_key=drv_key,
                    drive_model=str(ax_active.get("drive_model", "R88D-KN02H-ECT")),
                    motor_model="R88M-K20030H-BS2",
                ).to_dict()
            }

        data = LabReportData(
            generated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            station_title=station_title,
            plc_ip=self.line_plc_ip.text().strip() or "192.168.250.1",
            mode=mode_str,
            tag_profile=self.cbo_tag_profile.currentText() or DEFAULT_TAG_PROFILE,
            active_axis=ax_active,
            axes=list(self._get_axes_list()),
            smc2_info=dict(self._config.get("smc2_project", {})),
            display_unit=self._scaler.unit,
            scale_pls_per_unit=self._scaler.effective_scale,
            pulses_per_rev=self._scaler.pulses_per_rev,
            peak_vel_display=self._scaler.to_display(self._peak_vel_pls),
            peak_vel_rpm=self._scaler.to_rpm(self._peak_vel_pls),
            peak_torque_pct=float(self._peak_torque),
            sample_count=len(self._time_buf),
            chart_png_path=chart_path if chart_path.is_file() else None,
            sequence_steps=[s.to_dict() for s in getattr(self, "_seq_steps", ())],
            alarm_records=[r.to_dict() for r in self._alarm_mgr.records],
            maintenance_summary=summarize_maintenance_records(maint_records),
        )
        try:
            export_lab_report(data, out_path)
        finally:
            if not is_md and chart_path.exists():
                chart_path.unlink(missing_ok=True)
        self._append_alarm("INFO", "REPORT", f"Exported lab report to {out_path.name}.")
        self.statusbar.showMessage(f"Exported lab report: {out_path}")
        return out_path

    @Slot()
    def _on_verify_tags_clicked(self) -> None:
        sim_mode = self.chk_sim_mode.isChecked()
        sim_tags = self.worker.get_sim_tags_snapshot() if self.worker is not None else None
        ax_cfg = self._get_active_axis_dict() if hasattr(self, "_get_active_axis_dict") else {}
        dlg = TagAuditDialog(
            self.line_plc_ip.text().strip() or "192.168.250.1",
            self.cbo_tag_profile.currentText() or DEFAULT_TAG_PROFILE,
            sim_mode=sim_mode,
            sim_tags=sim_tags,
            tag_prefix=str(ax_cfg.get("tag_prefix", "")),
            axis_label=str(ax_cfg.get("label", "")),
            connection_backend=str(self._config.get("connection_backend", DEFAULT_BACKEND)),
            parent=self.window,
        )
        dlg.exec()
