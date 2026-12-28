"""Tab 1 motion-control handlers for SoftHMIController."""

from __future__ import annotations

import logging
import time

from PySide6.QtCore import Slot

TOGGLE_HOLDOFF_S = 1.2
_ui_log = logging.getLogger("softhmi.ui")


class MotionControlMixin:
    """Mixin providing MC_Power, Home, Reset, Stop, Jog, and Move handlers."""

    @Slot()
    def _on_mc_enable_clicked(self) -> None:
        if self.worker is None:
            return
        state = self.btn_mc_enable.isChecked()
        self._pending_toggle_writes["mc_en"] = (state, time.monotonic() + TOGGLE_HOLDOFF_S)
        self.worker.enqueue_write("cmd_mc_en", state)
        self._append_alarm("INFO", "CMD", f"MC Master Control set to {'ENABLED' if state else 'TRIPPED'}.")

    @Slot()
    def _on_start_pg_clicked(self) -> None:
        if self.worker is None:
            return
        state = self.btn_start_pg.isChecked()
        self._pending_toggle_writes["startpg"] = (state, time.monotonic() + TOGGLE_HOLDOFF_S)
        self.worker.enqueue_write("cmd_start_pg", state)
        self._append_alarm("INFO", "CMD", f"startpg set to {state}.")

    @Slot()
    def _on_servo_clicked(self) -> None:
        if self.worker is None:
            return
        cmd_state = self.btn_servo_on.isChecked()
        self._pending_toggle_writes["servo_on"] = (cmd_state, time.monotonic() + TOGGLE_HOLDOFF_S)
        _ui_log.info("[MOTION] Servo %s requested.", "ON" if cmd_state else "OFF")
        self.worker.enqueue_write("cmd_servo_on", cmd_state)

    @Slot()
    def _on_reset_clicked(self) -> None:
        if self.worker is None:
            return
        if self.chk_require_ack.isChecked():
            unacked = self._alarm_mgr.unacked_count()
            if unacked > 0:
                self.statusbar.showMessage(
                    f"Reset blocked: acknowledge {unacked} active alarm(s) before MC_Reset."
                )
                return
        self.worker.enqueue_pulse("cmd_reset")
        self._append_alarm("INFO", "CMD", "MC_Reset pulsed.")

    @Slot()
    def _on_home_clicked(self) -> None:
        if self.worker is not None:
            self.worker.enqueue_pulse("cmd_home")
            self._append_alarm("INFO", "CMD", "MC_Home pulsed.")

    @Slot()
    def _on_stop_clicked(self) -> None:
        was_running = self._seq_runner.is_running
        self._abort_sequence("Aborted by MC_Stop")
        if self.worker is None:
            return
        if not was_running:
            self.worker.enqueue_write("cmd_jog_fwd", False)
            self.worker.enqueue_write("cmd_jog_rev", False)
            self.worker.enqueue_pulse("cmd_stop")
        self._append_alarm("WARN", "CMD", "MC_Stop commanded.")

    @Slot()
    def _on_jog_fwd_pressed(self) -> None:
        if self.worker is None:
            return
        vel_pls = self._scaler.clamp_vel_pls_s(self._scaler.to_plc(self.spin_target_vel.value()))
        accel_pls = self._scaler.to_plc(self.spin_accel.value())
        decel_pls = self._scaler.to_plc(self.spin_decel.value())
        jerk_pls = self._scaler.to_plc(float(self.spin_jerk.value()))
        _ui_log.info("[MOTION] Jog FWD pressed (vel=%.1f pls/s).", vel_pls)
        self.worker.enqueue_jog_start("fwd", vel_pls, accel_pls, decel_pls, jerk_pls)

    @Slot()
    def _on_jog_fwd_released(self) -> None:
        if self.worker is not None:
            _ui_log.info("[MOTION] Jog FWD released.")
            self.worker.enqueue_write("cmd_jog_fwd", False)

    @Slot()
    def _on_jog_rev_pressed(self) -> None:
        if self.worker is None:
            return
        vel_pls = self._scaler.clamp_vel_pls_s(self._scaler.to_plc(self.spin_target_vel.value()))
        accel_pls = self._scaler.to_plc(self.spin_accel.value())
        decel_pls = self._scaler.to_plc(self.spin_decel.value())
        jerk_pls = self._scaler.to_plc(float(self.spin_jerk.value()))
        _ui_log.info("[MOTION] Jog REV pressed (vel=%.1f pls/s).", vel_pls)
        self.worker.enqueue_jog_start("rev", vel_pls, accel_pls, decel_pls, jerk_pls)

    @Slot()
    def _on_jog_rev_released(self) -> None:
        if self.worker is not None:
            _ui_log.info("[MOTION] Jog REV released.")
            self.worker.enqueue_write("cmd_jog_rev", False)

    def _sync_motion_profile(self) -> None:
        if self.worker is None:
            return
        vel_pls = self._scaler.clamp_vel_pls_s(self._scaler.to_plc(self.spin_target_vel.value()))
        self.worker.enqueue_write("param_target_vel", vel_pls)
        self.worker.enqueue_write("param_accel", self._scaler.to_plc(self.spin_accel.value()))
        self.worker.enqueue_write("param_decel", self._scaler.to_plc(self.spin_decel.value()))
        self.worker.enqueue_write("param_jerk", self._scaler.to_plc(float(self.spin_jerk.value())))

    @Slot(str)
    def _on_move_mode_changed(self, mode_text: str) -> None:
        is_abs = mode_text.startswith("Absolute")
        self.lbl_target_pos.setText("Position:" if is_abs else "Distance:")
        self.btn_move_rel.setText(
            "EXECUTE ABSOLUTE MOVE" if is_abs else "EXECUTE RELATIVE MOVE"
        )

    @Slot()
    def _on_move_rel_clicked(self) -> None:
        if self.worker is None:
            return
        vel_pls = self._scaler.clamp_vel_pls_s(self._scaler.to_plc(self.spin_target_vel.value()))
        target_pls = self._scaler.to_plc(self.spin_target_pos.value())
        accel_pls = self._scaler.to_plc(self.spin_accel.value())
        decel_pls = self._scaler.to_plc(self.spin_decel.value())
        jerk = self._scaler.to_plc(float(self.spin_jerk.value()))
        if self.cbo_move_mode.currentText().startswith("Absolute"):
            _ui_log.info("[MOTION] MoveAbsolute commanded (pos=%.1f pls, vel=%.1f pls/s).", target_pls, vel_pls)
            self.worker.enqueue_move_absolute(target_pls, vel_pls, accel_pls, decel_pls, jerk)
        else:
            _ui_log.info("[MOTION] MoveRelative commanded (dist=%.1f pls, vel=%.1f pls/s).", target_pls, vel_pls)
            self.worker.enqueue_move_relative(target_pls, vel_pls, accel_pls, decel_pls, jerk)
