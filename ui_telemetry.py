"""Tab 2 lab telemetry tools (pause, peaks, PNG export, CSV replay, tag audit)."""

import csv
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import Slot
from PySide6.QtWidgets import (
    QFileDialog,
    QMessageBox,
)

from plc_worker import DEFAULT_TAG_PROFILE
from tag_audit_dialog import TagAuditDialog
from app_paths import writable_app_dir
from ui_constants import TREND_HISTORY_POINTS


class TelemetryToolsMixin:
    """Mixin for SoftHMIController (uses controller attributes)."""

    # --- Tab 2: Lab Telemetry Tools ---

    @Slot()
    def _on_pause_trend_clicked(self) -> None:
        self._trend_paused = self.btn_pause_trend.isChecked()
        self.btn_pause_trend.setText("Resume Trend" if self._trend_paused else "Pause Trend")
        if not self._trend_paused and self._time_buf:
            t_list = list(self._time_buf)
            self.curve_vel.setData(t_list, list(self._vel_buf))
            self.curve_torque.setData(t_list, list(self._torque_buf))

    @Slot()
    def _on_reset_peaks_clicked(self) -> None:
        self._peak_vel_pls = 0.0
        self._peak_torque = 0.0
        self._refresh_peak_stats_label()

    def _refresh_peak_stats_label(self) -> None:
        if not hasattr(self, "lbl_peak_stats"):
            return
        vel_disp = self._scaler.to_display(self._peak_vel_pls)
        vel_dec = self._scaler.vel_decimals()
        peak_rpm = self._scaler.to_rpm(self._peak_vel_pls)
        self.lbl_peak_stats.setText(
            f"Peaks: {vel_disp:,.{vel_dec}f} {self._scaler.unit}/s ({peak_rpm:,.1f} RPM) | "
            f"{self._peak_torque:.1f}% trq"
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
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                times.append(float(row["elapsed_s"]))
                vels_pls.append(float(row["actual_vel_pls_s"]))
                trqs.append(float(row["actual_torque_pct"]))
        if not times:
            raise ValueError("CSV file contains no telemetry rows.")

        self._trend_paused = True
        self.btn_pause_trend.setChecked(True)
        self.btn_pause_trend.setText("Resume Trend")
        self._time_buf = deque(times, maxlen=max(TREND_HISTORY_POINTS, len(times)))
        self._vel_buf = deque(
            (self._scaler.to_display(v) for v in vels_pls),
            maxlen=max(TREND_HISTORY_POINTS, len(times)),
        )
        self._torque_buf = deque(trqs, maxlen=max(TREND_HISTORY_POINTS, len(times)))
        self._peak_vel_pls = max(abs(v) for v in vels_pls)
        self._peak_torque = max(abs(q) for q in trqs)
        self._refresh_peak_stats_label()
        self.curve_vel.setData(list(self._time_buf), list(self._vel_buf))
        self.curve_torque.setData(list(self._time_buf), list(self._torque_buf))
        self.lbl_record_status.setText(f"Replaying: {csv_path.name} ({len(times)} rows)")
        return len(times)

    @Slot()
    def _on_verify_tags_clicked(self) -> None:
        sim_mode = self.chk_sim_mode.isChecked()
        sim_tags = (
            self.worker._simulator.read_all()
            if (self.worker is not None and self.worker._simulator is not None)
            else None
        )
        ax_cfg = self._get_active_axis_dict() if hasattr(self, "_get_active_axis_dict") else {}
        dlg = TagAuditDialog(
            self.line_plc_ip.text().strip() or "192.168.250.1",
            self.cbo_tag_profile.currentText() or DEFAULT_TAG_PROFILE,
            sim_mode=sim_mode,
            sim_tags=sim_tags,
            tag_prefix=str(ax_cfg.get("tag_prefix", "")),
            axis_label=str(ax_cfg.get("label", "")),
            parent=self.window,
        )
        dlg.exec()
