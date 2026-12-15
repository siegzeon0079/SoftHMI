"""Engineering unit scaling, preset management, and RPM readout mixin for SoftHMIController."""

from __future__ import annotations

from collections import deque

from PySide6.QtCore import Slot

from ui_constants import TREND_HISTORY_POINTS
from unit_scaler import DEFAULT_SCALES_BY_UNIT, UnitScaler
from user_roles import get_permissions


class UnitsMixin:
    """Mixin providing unit scaling, presets, and spinbox formatting for ``SoftHMIController``."""

    @Slot()
    def _on_preset_changed(self, preset_name: str) -> None:
        presets = self._config.get("presets", {})
        if preset_name not in presets:
            return
        vals = presets[preset_name]
        self._set_motion_spinboxes_from_plc(
            distance_pls=float(vals.get("distance", 500_000.0)),
            velocity_pls=float(vals.get("velocity", 1_000_000.0)),
            accel_pls=float(vals.get("accel", 500.0)),
            decel_pls=float(vals.get("decel", 500.0)),
            jerk=float(vals.get("jerk", 0.0)),
        )
        self._append_alarm("INFO", "PRESET", f"Loaded preset '{preset_name}'.")

    @Slot()
    def _on_save_preset_clicked(self) -> None:
        preset_name = self.cbo_preset.currentText().strip() or "Custom"
        presets = self._config.setdefault("presets", {})
        presets[preset_name] = {
            "distance": self._scaler.to_plc(self.spin_target_pos.value()),
            "velocity": self._scaler.to_plc(self.spin_target_vel.value()),
            "accel": self._scaler.to_plc(self.spin_accel.value()),
            "decel": self._scaler.to_plc(self.spin_decel.value()),
            "jerk": float(self.spin_jerk.value()),
        }
        self._save_ui_to_config()
        self._append_alarm("INFO", "PRESET", f"Saved preset '{preset_name}' to softhmi_config.json.")

    @Slot(str)
    def _on_unit_changed(self, new_unit: str) -> None:
        scales = self._config.setdefault("scales_by_unit", dict(DEFAULT_SCALES_BY_UNIT))
        new_scale = float(scales.get(new_unit, 1.0))
        self._switch_scaler(new_unit, new_scale)

    @Slot(float)
    def _on_scale_changed(self, new_scale: float) -> None:
        unit = self._scaler.unit
        scales = self._config.setdefault("scales_by_unit", dict(DEFAULT_SCALES_BY_UNIT))
        scales[unit] = max(1e-6, float(new_scale))
        self._switch_scaler(unit, scales[unit])

    def _switch_scaler(self, new_unit: str, new_scale: float) -> None:
        old_scaler = self._scaler
        dist_pls = old_scaler.to_plc(self.spin_target_pos.value())
        vel_pls = old_scaler.to_plc(self.spin_target_vel.value())
        accel_pls = old_scaler.to_plc(self.spin_accel.value())
        decel_pls = old_scaler.to_plc(self.spin_decel.value())
        jerk = float(self.spin_jerk.value())

        self._scaler = UnitScaler(new_unit, new_scale, self._scaler.pulses_per_rev)

        self.spin_pulses_per_unit.blockSignals(True)
        self.spin_pulses_per_unit.setValue(self._scaler.effective_scale)
        perms = get_permissions(self._active_role)
        self.spin_pulses_per_unit.setEnabled(perms.can_edit_scaling and (self._scaler.unit != "pls"))
        self.spin_pulses_per_unit.blockSignals(False)

        self._apply_unit_formatting()

        self.chk_require_ack.blockSignals(True)
        self.chk_require_ack.setChecked(bool(self._config.get("require_alarm_ack", False)))
        self.chk_require_ack.blockSignals(False)

        smc2_cfg = self._config.get("smc2_project", {})
        if isinstance(smc2_cfg, dict) and (smc2_cfg.get("plc_label") or smc2_cfg.get("drive_label")):
            self.hw_topology.set_hardware_labels(
                plc_label=smc2_cfg.get("plc_label"),
                drive_label=smc2_cfg.get("drive_label"),
            )
        self._set_motion_spinboxes_from_plc(dist_pls, vel_pls, accel_pls, decel_pls, jerk)

        if self._vel_buf or self._follow_err_buf:
            ratio = old_scaler.effective_scale / self._scaler.effective_scale
            buf_maxlen = self._time_buf.maxlen or TREND_HISTORY_POINTS
            t_list = list(self._time_buf)
            if self._vel_buf:
                self._vel_buf = deque((v * ratio for v in self._vel_buf), maxlen=buf_maxlen)
                self.curve_vel.setData(t_list, list(self._vel_buf))
            if self._follow_err_buf:
                self._follow_err_buf = deque((fe * ratio for fe in self._follow_err_buf), maxlen=buf_maxlen)
                if hasattr(self, "curve_follow_err") and len(self._follow_err_buf) == len(t_list):
                    self.curve_follow_err.setData(t_list, list(self._follow_err_buf))
            if hasattr(self, "_clear_multi_axis_trend_bufs"):
                self._clear_multi_axis_trend_bufs()

        if self._last_snapshot is not None:
            self._on_telemetry_updated(self._last_snapshot)

    @Slot(float)
    def _on_ppr_changed(self, new_ppr: float) -> None:
        ppr = max(1.0, float(new_ppr))
        self._scaler.pulses_per_rev = ppr
        self._config["pulses_per_rev"] = ppr
        self.spin_target_vel.setMaximum(max(0.001, self._scaler.max_vel_display()))
        self.spin_seq_vel.setMaximum(max(0.001, self._scaler.max_vel_display()))
        self._update_target_vel_rpm()
        self._refresh_peak_stats_label()
        self._refresh_sequence_table()
        if hasattr(self, "travel_bar"):
            self.travel_bar.update_state(
                pos_pls=self._last_snapshot.actual_pos if self._last_snapshot is not None else 0.0,
                limit_pls=self._travel_limit_pls,
                display_scale=self._scaler.effective_scale,
                unit=self._scaler.unit,
                drv_pot=self._last_snapshot.drv_pot if self._last_snapshot is not None else False,
                drv_not=self._last_snapshot.drv_not if self._last_snapshot is not None else False,
                homed=self._last_snapshot.homed if self._last_snapshot is not None else False,
                fault=False,
            )
        if self._last_snapshot is not None:
            self._on_telemetry_updated(self._last_snapshot)

    @Slot()
    def _update_target_vel_rpm(self) -> None:
        raw_vel = self._scaler.clamp_vel_pls_s(self._scaler.to_plc(self.spin_target_vel.value()))
        rpm = self._scaler.to_rpm(raw_vel)
        self.lbl_target_vel_rpm.setText(f"({rpm:,.1f} RPM)")

    def _apply_unit_formatting(self) -> None:
        pos_dec = self._scaler.pos_decimals()
        vel_dec = self._scaler.vel_decimals()

        for sp in (self.spin_target_pos, self.spin_target_vel, self.spin_accel, self.spin_decel):
            sp.blockSignals(True)

        self.spin_target_pos.setSuffix(self._scaler.pos_suffix())
        self.spin_target_pos.setDecimals(pos_dec)
        self.spin_target_pos.setRange(-10_000_000.0, 10_000_000.0)

        self.spin_target_vel.setSuffix(self._scaler.vel_suffix())
        self.spin_target_vel.setDecimals(vel_dec)
        self.spin_target_vel.setRange(0.001, max(0.001, self._scaler.max_vel_display()))

        self.spin_accel.setSuffix(self._scaler.accel_suffix())
        self.spin_accel.setDecimals(vel_dec)
        self.spin_accel.setRange(0.001, 10_000_000.0)

        self.spin_decel.setSuffix(self._scaler.accel_suffix())
        self.spin_decel.setDecimals(vel_dec)
        self.spin_decel.setRange(0.001, 10_000_000.0)

        for sp in (self.spin_target_pos, self.spin_target_vel, self.spin_accel, self.spin_decel):
            sp.blockSignals(False)

        for sp in (self.spin_seq_dist, self.spin_seq_vel):
            sp.blockSignals(True)
        self.spin_seq_dist.setSuffix(self._scaler.pos_suffix())
        self.spin_seq_dist.setDecimals(pos_dec)
        self.spin_seq_vel.setSuffix(self._scaler.vel_suffix())
        self.spin_seq_vel.setDecimals(vel_dec)
        self.spin_seq_vel.setRange(0.001, max(0.001, self._scaler.max_vel_display()))
        for sp in (self.spin_seq_dist, self.spin_seq_vel):
            sp.blockSignals(False)

        self.grp_actual_pos.setTitle(f"Actual Position ({self._scaler.unit})")
        self.grp_actual_vel.setTitle(f"Actual Velocity ({self._scaler.unit}/s)")
        self.plot_widget.setLabel("left", "Velocity", units=f"{self._scaler.unit}/s", color="#38bdf8")
        self.lbl_scale_hint.setText(self._scaler.format_hint())
        self._refresh_peak_stats_label()
        self._refresh_sequence_table()
        if hasattr(self, "travel_bar"):
            self.travel_bar.update_state(
                pos_pls=self._last_snapshot.actual_pos if self._last_snapshot is not None else 0.0,
                limit_pls=self._travel_limit_pls,
                display_scale=self._scaler.effective_scale,
                unit=self._scaler.unit,
                drv_pot=self._last_snapshot.drv_pot if self._last_snapshot is not None else False,
                drv_not=self._last_snapshot.drv_not if self._last_snapshot is not None else False,
                homed=self._last_snapshot.homed if self._last_snapshot is not None else False,
                fault=False,
            )
        if self._last_snapshot is None:
            self.lbl_sts_pos_quick.setText(f"{0.0:.{pos_dec}f} {self._scaler.unit}")
            self.lbl_sts_vel_quick.setText(f"{0.0:.{vel_dec}f} {self._scaler.unit}/s (0.0 RPM)")
            self.lbl_actual_vel_rpm.setText("(0.0 RPM)")

    def _set_motion_spinboxes_from_plc(
        self,
        distance_pls: float,
        velocity_pls: float,
        accel_pls: float,
        decel_pls: float,
        jerk: float,
    ) -> None:
        for sp in (
            self.spin_target_pos,
            self.spin_target_vel,
            self.spin_accel,
            self.spin_decel,
            self.spin_jerk,
        ):
            sp.blockSignals(True)

        self.spin_target_pos.setValue(self._scaler.to_display(distance_pls))
        self.spin_target_vel.setValue(
            self._scaler.to_display(self._scaler.clamp_vel_pls_s(velocity_pls))
        )
        self.spin_accel.setValue(self._scaler.to_display(accel_pls))
        self.spin_decel.setValue(self._scaler.to_display(decel_pls))
        self.spin_jerk.setValue(jerk)

        for sp in (
            self.spin_target_pos,
            self.spin_target_vel,
            self.spin_accel,
            self.spin_decel,
            self.spin_jerk,
        ):
            sp.blockSignals(False)

        self._update_target_vel_rpm()
