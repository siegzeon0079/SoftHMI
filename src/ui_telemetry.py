"""Tab 2 lab telemetry tools (pause, peaks, PNG export, CSV replay, tag audit)."""

import csv
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

import pyqtgraph as pg
import shiboken6
from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QFileDialog,
    QMessageBox,
)

from app_paths import writable_app_dir
from error_codes import decode_error_id, decode_g5_warning
from g5_catalog import CIA402_MODES
from i18n import t
from lab_report import LabReportData, export_lab_report
from maintenance_tracker import DriveMaintenanceRecord, summarize_maintenance_records
from plc_transport import DEFAULT_BACKEND
from plc_worker import DEFAULT_TAG_PROFILE
from tag_audit_dialog import TagAuditDialog
from tag_profiles import STO_FRESHNESS_THRESHOLD_S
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

    # --- Telemetry presentation helpers (called by SoftHMIController._on_telemetry_updated) ---

    def _update_telemetry_readouts(
        self,
        snap: Any,
        disp_pos: float,
        disp_vel: float,
        actual_rpm: float,
        pos_dec: int,
        vel_dec: int,
    ) -> None:
        self.lcd_actual_pos.display(f"{disp_pos:10.{pos_dec}f}")
        self.lcd_actual_vel.display(f"{disp_vel:9.{vel_dec}f}")
        self.lbl_actual_vel_rpm.setText(f"{actual_rpm:,.1f} RPM")
        self.lcd_actual_torque.display(f"{snap.actual_torque:6.1f}")

        self.lbl_sts_servo.setText(t("sts.enabled") if snap.servo_on else t("sts.disabled"))
        self.lbl_sts_homed.setText(t("sts.homed") if snap.homed else t("sts.not_homed"))
        self.lbl_sts_busy.setText(t("sts.busy") if snap.busy else t("sts.idle"))
        self.lbl_sts_pos_quick.setText(f"{disp_pos:,.{pos_dec}f} {self._scaler.unit}")
        self.lbl_sts_vel_quick.setText(
            f"{disp_vel:,.{vel_dec}f} {self._scaler.unit}/s ({actual_rpm:,.1f} RPM)"
        )
        mode_abbr = CIA402_MODES.get(snap.cia402_mode, (f"Mode {snap.cia402_mode}", ""))[0]
        if snap.torque_limit_active:
            self.lbl_sts_cia_mode.setText(f"{mode_abbr} | TLIMT")
            self.lbl_sts_cia_mode.setStyleSheet("color: #fbbf24; font-weight: 700;")
        else:
            self.lbl_sts_cia_mode.setText(mode_abbr)
            self.lbl_sts_cia_mode.setStyleSheet("color: #38bdf8; font-weight: 600;")

    def _update_sto_pill(
        self,
        *,
        sto_active: bool,
        sto_known: bool,
        sto_age_s: float | None = None,
        lang: str | None = None,
    ) -> None:
        if not hasattr(self, "lbl_g5_sto_pill"):
            return
        if sto_active:
            self.lbl_g5_sto_pill.setText(t("g5.sto_active", lang=lang))
            self.lbl_g5_sto_pill.setStyleSheet("color: #ef4444; font-weight: 700;")
        elif not sto_known:
            self.lbl_g5_sto_pill.setText(t("g5.sto_unknown", lang=lang))
            self.lbl_g5_sto_pill.setStyleSheet("color: #94a3b8; font-weight: 600;")
        elif sto_age_s is not None and sto_age_s > STO_FRESHNESS_THRESHOLD_S:
            self.lbl_g5_sto_pill.setText(t("g5.sto_stale", lang=lang).format(age=int(sto_age_s)))
            self.lbl_g5_sto_pill.setStyleSheet("color: #f59e0b; font-weight: 600;")
        else:
            self.lbl_g5_sto_pill.setText(t("g5.sto_safe", lang=lang))
            self.lbl_g5_sto_pill.setStyleSheet("color: #10b981; font-weight: 600;")

    def _handle_telemetry_fault_edges(self, snap: Any, estop_active: bool) -> bool:
        self._sync_toggle_button(
            "mc_en",
            self.btn_mc_enable,
            snap.mc_en,
            "MC ENABLE did not stick on PLC (check Sysmac Force or ladder write on MC_en).",
        )
        self._sync_toggle_button(
            "startpg",
            self.btn_start_pg,
            snap.startpg,
            "START PG did not stick on PLC (check Sysmac Force or ladder write on startpg).",
        )
        self._sync_toggle_button(
            "servo_on",
            self.btn_servo_on,
            snap.servo_on,
            "Servo power (pwr_Status) did not change (check DrvStatus.Ready, startpg, or Rung 1 HMI_Cmd_ServoOn).",
        )
        self.btn_servo_on.setText(
            t("btn.servo_on") if self.btn_servo_on.isChecked() else t("btn.servo_off")
        )

        has_fault = snap.axis_error or snap.drive_fault or snap.error_id != 0 or estop_active
        self._set_fault_banner(has_fault, snap.fault_message)
        if estop_active and not getattr(self, "_last_estop_active", False):
            self._append_alarm("ALARM", "ESTOP", "Hardwired E-Stop activated — servo power inhibited.")
        elif not estop_active and getattr(self, "_last_estop_active", False):
            self._append_alarm("INFO", "ESTOP", "Hardwired E-Stop released.")
        self._last_estop_active = estop_active

        axis_fault = snap.axis_error or snap.drive_fault or snap.error_id != 0
        if axis_fault and not self._last_fault_active:
            info = decode_error_id(snap.error_id)
            detail = (
                f"{snap.fault_message} | Action: {info.action}"
                if info is not None
                else snap.fault_message
            )
            self._append_alarm("FAULT", "AXIS", detail)
        elif not axis_fault and self._last_fault_active:
            self._append_alarm("INFO", "AXIS", "Fault cleared.")
        self._last_fault_active = axis_fault

        wd_trip = bool(getattr(snap, "wd_trip", False))
        if wd_trip and not getattr(self, "_last_wd_trip", False):
            self._append_alarm("ALARM", "WDOG", "PLC watchdog tripped: axis stopped, motion commands cleared.")
        elif not wd_trip and getattr(self, "_last_wd_trip", False):
            self._append_alarm("INFO", "WDOG", "PLC watchdog recovered.")
        self._last_wd_trip = wd_trip

        travel_blocked = bool(getattr(snap, "travel_blocked", False))
        if travel_blocked and not getattr(self, "_last_travel_blocked", False):
            self._append_alarm("WARN", "LIMIT", "PLC travel clamp blocked move beyond +/-TRAVEL_LIMIT.")
        self._last_travel_blocked = travel_blocked
        return bool(has_fault)

    def _update_telemetry_visuals(
        self,
        snap: Any,
        disp_pos: float,
        disp_vel: float,
        has_fault: bool,
        estop_active: bool,
    ) -> None:
        self._set_lamp(self.led_mc_en, "blue" if snap.mc_en else "off")
        self._set_lamp(self.led_drv_ready, "green" if snap.drv_ready else "amber")
        self._set_lamp(self.led_lock1, "green" if snap.lock1 else "off")
        self._set_lamp(self.led_pwr_status, "green" if snap.servo_on else "off")
        self._set_lamp(self.led_home_done, "green" if snap.home_done else "off")
        self._set_lamp(self.led_move_done, "green" if snap.move_done else "off")
        self._set_lamp(self.led_axis_busy, "blue" if snap.busy else "off")
        self._set_lamp(self.led_axis_fault, "red" if has_fault else "off")

        self.hw_topology.update_state(
            conn_state=self._conn_state,
            ip_address=self.line_plc_ip.text().strip(),
            poll_ms=snap.poll_ms,
            plc_run=snap.plc_run,
            ecat_ok=snap.ecat_ok,
            drv_main_pwr=snap.drv_main_pwr,
            drv_ready=snap.drv_ready,
            servo_on=snap.servo_on,
            drive_fault=snap.drive_fault,
            axis_error=snap.axis_error,
            error_id=snap.error_id,
            drv_pot=snap.drv_pot,
            drv_not=snap.drv_not,
            busy=snap.busy,
            homed=snap.homed,
            torque=snap.actual_torque,
            estop_active=estop_active,
            sto_active=snap.sto_active,
            sto_known=snap.sto_known,
            sto_age_s=snap.sto_age_s,
        )
        if snap.active_warning:
            warn_info = decode_g5_warning(snap.active_warning)
            warn_txt = warn_info.name if warn_info is not None else f"Warning 0x{snap.active_warning:04X}"
            self.lbl_g5_warn_banner.setText(warn_txt)
            self.lbl_g5_warn_banner.setStyleSheet(
                "color: #fbbf24; background-color: #451a03; padding: 2px 6px; border-radius: 3px; font-weight: 600;"
            )
        else:
            self.lbl_g5_warn_banner.setText(t("g5.warn_none"))
            self.lbl_g5_warn_banner.setStyleSheet("color: #94a3b8;")
        self._update_sto_pill(
            sto_active=snap.sto_active,
            sto_known=snap.sto_known,
            sto_age_s=snap.sto_age_s,
        )
        self.motor_gauge.update_state(
            pos=disp_pos if self._scaler.unit == "rev" else snap.actual_pos,
            vel=disp_vel,
            target_vel=float(self.spin_target_vel.value()),
            torque=snap.actual_torque,
            servo_on=snap.servo_on,
            busy=snap.busy,
            fault=has_fault,
            homed=snap.homed,
            units_per_rev=1.0 if self._scaler.unit == "rev" else self._scaler.pulses_per_rev,
        )
        self.travel_bar.update_state(
            pos_pls=snap.actual_pos,
            limit_pls=self._travel_limit_pls,
            display_scale=self._scaler.effective_scale,
            unit=self._scaler.unit,
            drv_pot=snap.drv_pot,
            drv_not=snap.drv_not,
            homed=snap.homed,
            fault=has_fault,
        )

    def _update_telemetry_trends(self, snap: Any, disp_vel: float) -> tuple[float, float]:
        if abs(snap.actual_vel) > self._peak_vel_pls:
            self._peak_vel_pls = abs(snap.actual_vel)
        if abs(snap.actual_torque) > self._peak_torque:
            self._peak_torque = abs(snap.actual_torque)
        follow_err = float(getattr(snap, "follow_err", 0.0) or 0.0)
        if abs(follow_err) > self._peak_follow_err_pls:
            self._peak_follow_err_pls = abs(follow_err)
        self._refresh_peak_stats_label()

        t_rel = snap.timestamp - self._start_monotonic
        self._time_buf.append(t_rel)
        self._vel_buf.append(disp_vel)
        self._torque_buf.append(snap.actual_torque)
        self._follow_err_buf.append(self._scaler.to_display(follow_err))
        for ax in self._get_axes_list():
            aid = str(ax.get("axis_id", ""))
            if not aid or aid == self._active_axis_id:
                continue
            buf = self._axis_vel_bufs.setdefault(aid, deque(maxlen=TREND_HISTORY_POINTS))
            while len(buf) + 1 < len(self._time_buf):
                buf.append(0.0)
            st = snap.all_axes_status.get(aid)
            vel_val = self._scaler.to_display(float(st.get("vel", 0.0) or 0.0)) if st is not None else 0.0
            buf.append(vel_val)

        if not self._trend_paused:
            t_list = list(self._time_buf)
            self.curve_vel.setData(t_list, list(self._vel_buf))
            self.curve_torque.setData(t_list, list(self._torque_buf))
            if (
                hasattr(self, "curve_follow_err")
                and self.chk_show_follow_err.isChecked()
                and len(self._follow_err_buf) == len(t_list)
            ):
                self.curve_follow_err.setData(t_list, list(self._follow_err_buf))
            if hasattr(self, "chk_show_all_axes_trend") and self.chk_show_all_axes_trend.isChecked():
                self._refresh_multi_axis_trend_curves(t_list)

        if self._tuning_dialog is not None and shiboken6.isValid(self._tuning_dialog):
            self._tuning_dialog.update_following_error(follow_err, self._peak_follow_err_pls)
        return t_rel, follow_err

    def _record_telemetry_csv_row(
        self,
        snap: Any,
        t_rel: float,
        disp_pos: float,
        disp_vel: float,
        pos_dec: int,
        vel_dec: int,
    ) -> None:
        if self._csv_writer is None:
            return
        self._csv_writer.writerow(
            [
                datetime.now().isoformat(timespec="milliseconds"),
                f"{t_rel:.3f}",
                f"{snap.actual_pos:.2f}",
                f"{snap.actual_vel:.2f}",
                self._scaler.unit,
                f"{disp_pos:.{pos_dec}f}",
                f"{disp_vel:.{vel_dec}f}",
                f"{snap.actual_torque:.2f}",
                int(snap.servo_on),
                int(snap.homed),
                int(snap.busy),
                f"0x{snap.error_id:04X}",
            ]
        )
        self._csv_rows += 1
        if self._csv_rows % 10 == 0 and self._csv_path is not None:
            self._csv_file.flush()
            self.lbl_record_status.setText(
                f"Recording: {self._csv_path.name} ({self._csv_rows} rows)"
            )
