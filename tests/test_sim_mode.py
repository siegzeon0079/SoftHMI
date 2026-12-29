"""Headless integration test for SoftHMI Simulation Mode & Section0 HMI Assets.

Run with:
    QT_QPA_PLATFORM=offscreen .venv/Scripts/python.exe tests/test_sim_mode.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from main import SoftHMIController


def pump_events(app: QApplication, duration_s: float) -> None:
    """Process Qt events for ``duration_s`` seconds."""
    deadline = time.monotonic() + duration_s
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.02)


def wait_until(app: QApplication, predicate, timeout_s: float = 3.5, desc: str = "") -> None:
    """Pump Qt events until ``predicate()`` returns True or raise AssertionError."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError(f"Timed out waiting for: {desc}")


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    tmp_cfg_dir = tempfile.TemporaryDirectory(prefix="softhmi_sim_test_")
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=Path(tmp_cfg_dir.name) / "softhmi_config.json",
    )
    app.aboutToQuit.connect(ctrl.shutdown)

    created_csv: Path | None = None
    created_png: Path | None = None
    try:
        # 1. Connect in Simulation Mode (Test Ladder Section0 profile)
        assert ctrl.chk_sim_mode.isChecked(), "Simulation Mode should default to checked"
        assert ctrl.cbo_tag_profile.currentText() == "Test Ladder (Section0)"
        ctrl.cbo_preset.setCurrentText("Slow Commissioning (10k pls)")
        assert ctrl.spin_target_pos.value() == 10000.0
        ctrl.cbo_preset.setCurrentText("Section0 Test (500k pls)")
        assert ctrl.spin_target_pos.value() == 500000.0
        ctrl.btn_connect.click()
        wait_until(
            app,
            lambda: ctrl.lbl_conn_status.property("status") == "sim" and ctrl.btn_servo_on.isEnabled(),
            timeout_s=2.0,
            desc="Simulation Mode connection",
        )
        print("[PASS] 1. Connected in Simulation Mode (Test Ladder Section0)")

        # 2. Master Control (mc_en) & Servo ON (Lock1 -> pwr_Status)
        ctrl.btn_servo_on.click()
        wait_until(
            app,
            lambda: ctrl.lbl_sts_servo.text() == "ENABLED"
            and ctrl.led_lock1.property("state") == "green"
            and ctrl.led_pwr_status.property("state") == "green"
            and ctrl.lbl_fb_pwr_busy.text() == "TRUE",
            timeout_s=1.5,
            desc="Servo ON & Lock1/Pwr_Bsy",
        )
        # Trip MC_en -> Lock1 & Servo must drop
        ctrl.btn_mc_enable.click()
        wait_until(
            app,
            lambda: ctrl.lbl_sts_servo.text() == "DISABLED" and ctrl.led_mc_en.property("state") == "off",
            timeout_s=1.5,
            desc="MC_en trip drops servo",
        )
        # Restore MC_en -> Lock1 & Servo recover
        ctrl.btn_mc_enable.click()
        wait_until(
            app,
            lambda: ctrl.lbl_sts_servo.text() == "ENABLED" and ctrl.led_mc_en.property("state") == "blue",
            timeout_s=1.5,
            desc="MC_en restore",
        )
        print("[PASS] 2. MC_en, Lock1, and MC_Power (pwr1) interlocks")

        # 3. Jog Forward (momentary pressed/released)
        ctrl.spin_target_vel.setValue(1000.0)
        ctrl.spin_accel.setValue(20000.0)
        ctrl.spin_decel.setValue(20000.0)
        pos_before_fwd = float(ctrl.lcd_actual_pos.value())
        ctrl.btn_jog_fwd.pressed.emit()
        wait_until(
            app,
            lambda: float(ctrl.lcd_actual_vel.value()) > 0.0
            and float(ctrl.lcd_actual_pos.value()) > pos_before_fwd,
            timeout_s=1.5,
            desc="Jog Forward motion",
        )
        vel_fwd = float(ctrl.lcd_actual_vel.value())
        pos_during_fwd = float(ctrl.lcd_actual_pos.value())
        ctrl.btn_jog_fwd.released.emit()
        wait_until(
            app,
            lambda: abs(float(ctrl.lcd_actual_vel.value())) < 0.5,
            timeout_s=1.5,
            desc="Jog Forward stop after release",
        )
        assert vel_fwd > 0.0, f"Expected positive jog velocity, got {vel_fwd}"
        assert pos_during_fwd > pos_before_fwd, "Expected position to increase during Jog Forward"
        print(f"[PASS] 3. Jog Forward (vel={vel_fwd:.1f} pls/s, pos={pos_during_fwd:.1f} pls)")

        # 4. Jog Reverse (momentary pressed/released)
        pos_before_rev = float(ctrl.lcd_actual_pos.value())
        ctrl.btn_jog_rev.pressed.emit()
        wait_until(
            app,
            lambda: float(ctrl.lcd_actual_vel.value()) < 0.0
            and float(ctrl.lcd_actual_pos.value()) < pos_before_rev,
            timeout_s=1.5,
            desc="Jog Reverse motion",
        )
        vel_rev = float(ctrl.lcd_actual_vel.value())
        pos_during_rev = float(ctrl.lcd_actual_pos.value())
        ctrl.btn_jog_rev.released.emit()
        wait_until(
            app,
            lambda: abs(float(ctrl.lcd_actual_vel.value())) < 0.5,
            timeout_s=1.5,
            desc="Jog Reverse stop after release",
        )
        assert vel_rev < 0.0, f"Expected negative jog velocity, got {vel_rev}"
        assert pos_during_rev < pos_before_rev, "Expected position to decrease during Jog Reverse"
        print(f"[PASS] 4. Jog Reverse (vel={vel_rev:.1f} pls/s, pos={pos_during_rev:.1f} pls)")

        # 5. Relative Move (+4000 pls at 10000 pls/s) -> mv_D turns green
        pos_start_rel = float(ctrl.lcd_actual_pos.value())
        ctrl.spin_target_pos.setValue(4000.0)
        ctrl.spin_target_vel.setValue(10000.0)
        ctrl.btn_move_rel.click()
        wait_until(
            app,
            lambda: ctrl.lbl_sts_busy.text() == "IDLE"
            and ctrl.led_move_done.property("state") == "green"
            and ctrl.lbl_fb_mv_done.text() == "TRUE"
            and abs((float(ctrl.lcd_actual_pos.value()) - pos_start_rel) - 4000.0) <= 50.0,
            timeout_s=3.0,
            desc="Relative move settle and mv_D",
        )
        pos_after_rel = float(ctrl.lcd_actual_pos.value())
        delta_rel = pos_after_rel - pos_start_rel
        assert abs(delta_rel - 4000.0) <= 50.0, f"Expected ~4000 pls move, got {delta_rel:.1f}"
        print(f"[PASS] 5. Relative Move (delta={delta_rel:.1f} pls, mv_D=TRUE)")

        # 6. Home Axis -> Hm_D turns green
        ctrl.btn_home.click()
        wait_until(
            app,
            lambda: ctrl.lbl_sts_homed.text() == "HOMED"
            and ctrl.led_home_done.property("state") == "green"
            and ctrl.lbl_fb_hm_done.text() == "TRUE"
            and abs(float(ctrl.lcd_actual_pos.value())) < 1.0,
            timeout_s=3.0,
            desc="Home axis completion and Hm_D",
        )
        print(f"[PASS] 6. Home Axis (pos={ctrl.lcd_actual_pos.value():.1f} pls, Hm_D=TRUE)")

        # 7. Stop during long relative move
        ctrl.spin_target_pos.setValue(100000.0)
        ctrl.spin_target_vel.setValue(50000.0)
        ctrl.btn_move_rel.click()
        wait_until(
            app,
            lambda: float(ctrl.lcd_actual_vel.value()) > 1000.0,
            timeout_s=1.5,
            desc="Motion started before Stop",
        )
        ctrl.btn_stop.click()
        wait_until(
            app,
            lambda: abs(float(ctrl.lcd_actual_vel.value())) < 1.0,
            timeout_s=2.0,
            desc="Stop deceleration to zero",
        )
        stopped_pos = float(ctrl.lcd_actual_pos.value())
        assert stopped_pos < 80000.0, f"Expected Stop to halt before 100000 pls, got {stopped_pos:.1f}"
        print(f"[PASS] 7. MC_Stop halted axis at {stopped_pos:.1f} pls")

        # 8. Overtravel Fault (>5,000,000 pls) & Reset + Alarm Log check
        assert ctrl.worker is not None and ctrl.worker._simulator is not None
        stop_tag = ctrl.worker.tags["cmd_stop"]
        wait_until(
            app,
            lambda: not ctrl.worker._simulator.tags.get(stop_tag, False)
            and not ctrl.worker._simulator.active_sim._stopping,
            timeout_s=1.5,
            desc="MC_Stop pulse cleared before overtravel test",
        )
        act_pos_tag = ctrl.worker.tags["act_pos"]
        ctrl.worker._simulator.tags[act_pos_tag] = 4_995_000.0
        ctrl.spin_target_pos.setValue(20_000.0)
        ctrl.spin_target_vel.setValue(50_000.0)
        ctrl.btn_move_rel.click()
        wait_until(
            app,
            lambda: ctrl.lbl_fault_banner.property("fault") == "true"
            and "0x5430" in ctrl.lbl_fault_banner.text()
            and ctrl.led_axis_fault.property("state") == "red",
            timeout_s=2.5,
            desc="Overtravel fault 0x5430",
        )
        assert ctrl.tbl_alarm_log.rowCount() > 0, "Expected alarm log entries"
        ctrl.btn_reset.click()
        wait_until(
            app,
            lambda: ctrl.lbl_fault_banner.property("fault") == "false"
            and ctrl.led_axis_fault.property("state") == "off",
            timeout_s=2.0,
            desc="Fault reset",
        )
        print("[PASS] 8. Overtravel Fault (0x5430), Alarm Log, & MC_Reset cleared")

        # 8b. Simulated G5 Overload Fault (0x1600) + decoded banner + Reset
        reset_tag = ctrl.worker.tags["cmd_reset"]
        wait_until(
            app,
            lambda: not ctrl.worker._simulator.tags.get(reset_tag, False),
            timeout_s=1.5,
            desc="MC_Reset pulse cleared before G5 overload test",
        )
        ctrl.btn_sim_fault_drive.click()
        wait_until(
            app,
            lambda: ctrl.lbl_fault_banner.property("fault") == "true"
            and "0x1600" in ctrl.lbl_fault_banner.text()
            and "Overload" in ctrl.lbl_fault_banner.text(),
            timeout_s=2.0,
            desc="Simulated G5 Overload fault 0x1600",
        )
        ctrl.btn_reset.click()
        wait_until(
            app,
            lambda: ctrl.lbl_fault_banner.property("fault") == "false",
            timeout_s=2.0,
            desc="G5 fault reset",
        )
        print("[PASS] 8b. Simulated G5 Overload (0x1600) decoded & reset")

        # 9. Tab 2 Telemetry, PyQtGraph buffers, ServoMotorGaugeWidget & CSV recorder
        ctrl.btn_record_csv.click()
        created_csv = ctrl._csv_path
        wait_until(
            app,
            lambda: created_csv is not None
            and created_csv.exists()
            and len(created_csv.read_text(encoding="utf-8").strip().splitlines()) >= 2
            and len(ctrl._time_buf) >= 10,
            timeout_s=2.0,
            desc="CSV rows and trend buffer populated",
        )
        ctrl.btn_record_csv.click()
        assert created_csv is not None and created_csv.exists(), "CSV file should be created"
        csv_lines = created_csv.read_text(encoding="utf-8").strip().splitlines()
        assert len(csv_lines) >= 2, f"Expected CSV header + rows, got {len(csv_lines)} lines"

        assert len(ctrl._time_buf) >= 10, f"Expected >= 10 trend points, got {len(ctrl._time_buf)}"
        x_vel, y_vel = ctrl.curve_vel.getData()
        x_trq, y_trq = ctrl.curve_torque.getData()
        assert x_vel is not None and y_vel is not None and len(x_vel) == len(ctrl._time_buf)
        assert x_trq is not None and y_trq is not None and len(x_trq) == len(ctrl._time_buf)
        assert ctrl.motor_gauge.width() > 0
        print(f"[PASS] 9. Telemetry, Motor Gauge, & CSV Recorder ({len(csv_lines) - 1} rows)")

        # 9b. Engineering Unit Scaling (pls <-> mm at 1000.0 pls/mm)
        ctrl.worker._simulator.tags[act_pos_tag] = 0.0
        wait_until(
            app,
            lambda: abs(float(ctrl.lcd_actual_pos.value())) < 1.0,
            timeout_s=1.5,
            desc="Zero position before unit scaling test",
        )
        ctrl._on_preset_changed("Section0 Test (500k pls)")
        ctrl.cbo_display_unit.setCurrentText("mm")
        ctrl.spin_pulses_per_unit.setValue(1000.0)
        assert abs(ctrl.spin_target_pos.value() - 500.0) < 0.01, (
            f"Expected 500000 pls -> 500.00 mm, got {ctrl.spin_target_pos.value()}"
        )
        ctrl.spin_target_pos.setValue(4.0)
        ctrl.spin_target_vel.setValue(10.0)
        ctrl.spin_accel.setValue(20.0)
        ctrl.spin_decel.setValue(20.0)
        ctrl.btn_move_rel.click()
        wait_until(
            app,
            lambda: ctrl.lbl_sts_busy.text() == "IDLE" and abs(float(ctrl.lcd_actual_pos.value()) - 4.0) <= 0.1,
            timeout_s=3.0,
            desc="Scaled 4.00 mm relative move",
        )
        ctrl.cbo_display_unit.setCurrentText("pls")
        wait_until(
            app,
            lambda: abs(float(ctrl.lcd_actual_pos.value()) - 4000.0) <= 50.0,
            timeout_s=1.5,
            desc="Switch back to pls shows ~4000.0 pls",
        )
        print("[PASS] 9b. Engineering Unit Scaling (500k pls <-> 500 mm, 4 mm move = 4000 pls)")

        # 9b2. Equivalent RPM display & 3,000 RPM maximum cap
        assert ctrl.spin_target_vel.maximum() == 500_000.0
        ctrl.spin_target_vel.setValue(999_999.0)
        assert ctrl.spin_target_vel.value() == 500_000.0
        assert ctrl.lbl_target_vel_rpm.text() == "(3,000.0 RPM)"
        ctrl.spin_pulses_per_rev.setValue(20_000.0)
        assert ctrl.spin_target_vel.maximum() == 1_000_000.0
        assert ctrl.lbl_target_vel_rpm.text() == "(1,500.0 RPM)"
        assert "RPM" in ctrl.lbl_sts_vel_quick.text()
        assert "RPM" in ctrl.lbl_actual_vel_rpm.text()
        ctrl.spin_pulses_per_rev.setValue(10_000.0)
        print("[PASS] 9b2. Equivalent RPM display & 3,000 RPM maximum cap")

        # 9c. Simulated EtherCAT Fault (0x6420) & Recovery + Hot Reload UI
        ctrl.btn_sim_toggle_ecat.click()
        wait_until(
            app,
            lambda: ctrl.lbl_fault_banner.property("fault") == "true"
            and "0x6420" in ctrl.lbl_fault_banner.text(),
            timeout_s=2.0,
            desc="Simulated EtherCAT link loss 0x6420",
        )
        ctrl.btn_sim_toggle_ecat.click()
        wait_until(
            app,
            lambda: bool(ctrl.worker and ctrl.worker._simulator and ctrl.worker._simulator.active_sim.tags.get(ctrl.worker._simulator.active_sim.t["sts_ecat_ok"], False)),
            timeout_s=1.5,
            desc="EtherCAT link restored",
        )
        ctrl.btn_reset.click()
        wait_until(
            app,
            lambda: ctrl.lbl_fault_banner.property("fault") == "false",
            timeout_s=2.0,
            desc="EtherCAT fault reset",
        )
        assert ctrl.reload_ui() is True, "Hot reload_ui() should succeed"
        assert ctrl.hw_topology.height() >= 112
        print("[PASS] 9c. Simulated EtherCAT Fault (0x6420) & Hot Reload UI")

        # 9d. In-app HMI Designer Studio live customization + custom PLC widgets + reset
        ctrl.btn_connect.click()
        wait_until(
            app,
            lambda: ctrl.lbl_conn_status.property("status") == "sim",
            timeout_s=2.0,
            desc="Reconnect for HMI Designer test",
        )
        ctrl.apply_ui_customization(
            {
                "station_title": "Cell 2 Training",
                "theme": "High-Contrast Light",
                "font_size": 14,
                "touch_mode": True,
                "show_hw_mimic": False,
                "show_motor_gauge": True,
                "show_mc_interlocks": True,
                "show_advanced_profile": True,
                "show_csv_bar": True,
                "card_order": [
                    "grp_motion_status",
                    "grp_move_relative",
                    "grp_jog_control",
                    "grp_axis_power",
                ],
                "label_overrides": {"btn_home": "ZERO AXIS"},
                "custom_widgets": [
                    {
                        "id": "cw1",
                        "widget_type": "Toggle Button",
                        "label": "Test Output",
                        "plc_tag": "HMI_Custom_LampTest",
                        "on_color": "green",
                        "unit": "",
                    },
                    {
                        "id": "cw2",
                        "widget_type": "Pilot Lamp",
                        "label": "Test Lamp",
                        "plc_tag": "HMI_Custom_LampTest",
                        "on_color": "green",
                        "unit": "",
                    },
                ],
            },
            persist=False,
        )
        assert ctrl.lbl_app_title.text() == "Cell 2 Training"
        assert ctrl.frame_hw_status.isHidden()
        assert ctrl.btn_home.text() == "ZERO AXIS"
        assert not ctrl.grp_custom_widgets.isHidden()
        assert len(ctrl._custom_widget_refs) == 2

        toggle_btn = ctrl._custom_widget_refs[0]["widget"]
        lamp_lbl = ctrl._custom_widget_refs[1]["widget"]
        toggle_btn.click()
        wait_until(
            app,
            lambda: lamp_lbl.property("state") == "green",
            timeout_s=2.0,
            desc="Custom PLC lamp turns green from custom toggle",
        )

        ctrl.reset_ui_customization()
        assert not ctrl.frame_hw_status.isHidden()
        assert ctrl.grp_custom_widgets.isHidden()
        print("[PASS] 9d. HMI Designer Studio live customization, custom PLC widgets, & reset")

        # 9e. Non-fullscreen windowed layout geometry check (zero button overlaps & no clipping)
        ctrl.window.resize(1024, 720)
        ctrl.show()
        app.processEvents()
        header_frame = ctrl.lbl_conn_status.parentWidget()
        units_frame = ctrl.btn_reload_ui.parentWidget()
        assert header_frame is not None and units_frame is not None
        assert ctrl.lbl_conn_status.x() + ctrl.lbl_conn_status.width() <= header_frame.width(), (
            f"Header clipped at 1024x720: conn_status right={ctrl.lbl_conn_status.x() + ctrl.lbl_conn_status.width()} > {header_frame.width()}"
        )
        assert ctrl.btn_open_designer.width() >= 112, (
            f"btn_open_designer too narrow: {ctrl.btn_open_designer.width()}"
        )
        assert ctrl.btn_reload_ui.width() >= 88, (
            f"btn_reload_ui too narrow: {ctrl.btn_reload_ui.width()}"
        )
        assert ctrl.btn_operator_lock.x() + ctrl.btn_operator_lock.width() <= units_frame.width(), (
            f"Units toolbar clipped at 1024x720: operator_lock right={ctrl.btn_operator_lock.x() + ctrl.btn_operator_lock.width()} > {units_frame.width()}"
        )
        assert ctrl.lbl_scale_hint.width() >= 100, (
            f"lbl_scale_hint too narrow: {ctrl.lbl_scale_hint.width()}"
        )
        if app.platformName() != "offscreen":
            for w in (
                ctrl.lbl_app_title,
                ctrl.lbl_conn_status,
                ctrl.lbl_scale_hint,
                ctrl.btn_open_designer,
                ctrl.btn_reload_ui,
                ctrl.btn_operator_lock,
            ):
                assert w.width() >= w.sizeHint().width(), (
                    f"{w.objectName()} clipped at 1024x720: {w.width()} < {w.sizeHint().width()}"
                )
        power_buttons = [
            ctrl.btn_mc_enable,
            ctrl.btn_start_pg,
            ctrl.btn_servo_on,
            ctrl.btn_home,
            ctrl.btn_reset,
            ctrl.btn_stop,
        ]
        for i, b1 in enumerate(power_buttons):
            for b2 in power_buttons[i + 1 :]:
                assert not b1.geometry().intersects(b2.geometry()), (
                    f"Button overlap at 1024x720: {b1.objectName()} {b1.geometry()} vs "
                    f"{b2.objectName()} {b2.geometry()}"
                )
        # Verify touch_mode=True at 1024x720 also has zero overlaps
        cfg_touch = dict(ctrl._config["ui_customization"])
        cfg_touch["touch_mode"] = True
        ctrl.apply_ui_customization(cfg_touch, persist=False)
        app.processEvents()
        for i, b1 in enumerate(power_buttons):
            for b2 in power_buttons[i + 1 :]:
                assert not b1.geometry().intersects(b2.geometry()), (
                    f"Button overlap in touch_mode at 1024x720: {b1.objectName()} vs {b2.objectName()}"
                )
        ctrl.reset_ui_customization()
        # Verify offline unit switch refreshes quick status units immediately
        ctrl.btn_connect.click()
        wait_until(
            app,
            lambda: ctrl.lbl_conn_status.property("status") == "disconnected",
            timeout_s=2.0,
            desc="Disconnect before offline unit refresh test",
        )
        ctrl._last_snapshot = None
        ctrl.cbo_display_unit.setCurrentText("mm")
        pump_events(app, 0.05)
        assert ctrl.lbl_sts_pos_quick.text().endswith(" mm"), (
            f"Expected offline pos quick in mm, got {ctrl.lbl_sts_pos_quick.text()}"
        )
        assert " mm/s" in ctrl.lbl_sts_vel_quick.text(), (
            f"Expected offline vel quick in mm/s, got {ctrl.lbl_sts_vel_quick.text()}"
        )
        ctrl.cbo_display_unit.setCurrentText("pls")
        print("[PASS] 9e. Windowed 1024x720 layout has zero overlaps/clipping & offline unit refresh")

        # 9f. Tab 2 Lab Telemetry Tools (Pause Trend, Peak Hold/Reset, Export PNG)
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()
        wait_until(
            app,
            lambda: ctrl.lbl_conn_status.property("status") == "sim",
            timeout_s=2.0,
            desc="Reconnect for Tab 2 & Tab 4 tests",
        )
        ctrl.btn_reset_peaks.click()
        assert ctrl._peak_vel_pls == 0.0 and ctrl._peak_torque == 0.0
        ctrl.btn_mc_enable.setChecked(True)
        ctrl._on_mc_enable_clicked()
        ctrl.btn_servo_on.setChecked(True)
        ctrl._on_servo_clicked()
        wait_until(
            app,
            lambda: ctrl.lbl_sts_servo.text() == "ENABLED",
            timeout_s=2.0,
            desc="Servo enabled for sequence & lab tools",
        )
        ctrl._on_jog_fwd_pressed()
        wait_until(
            app,
            lambda: ctrl._peak_vel_pls > 0.0,
            timeout_s=1.5,
            desc="Peak velocity captured",
        )
        ctrl._on_jog_fwd_released()
        ctrl.btn_pause_trend.click()
        assert ctrl._trend_paused is True
        ctrl.btn_pause_trend.click()
        assert ctrl._trend_paused is False
        ctrl.btn_reset_peaks.click()
        assert ctrl._peak_vel_pls == 0.0 and ctrl._peak_torque == 0.0
        created_png = Path(tmp_cfg_dir.name) / "test_sim_trend.png"
        ctrl.export_trend_png(created_png)
        assert created_png.exists() and created_png.stat().st_size > 100
        print("[PASS] 9f. Tab 2 Lab Telemetry Tools (Pause Trend, Peak Hold/Reset, Export PNG)")

        # 9g. Tab 4 Motion Sequence & Teach + Operator Lock
        from sequence_runner import SequenceStep

        ctrl._seq_steps = [
            SequenceStep("Home", note="Zero"),
            SequenceStep("MoveRelative", distance_pls=3_000.0, velocity_pls=10_000.0, accel_pls=20_000.0, decel_pls=20_000.0),
            SequenceStep("Dwell", dwell_s=0.15),
        ]
        ctrl._refresh_sequence_table()
        ctrl.chk_seq_loop.setChecked(False)
        ctrl.btn_seq_run.click()
        wait_until(
            app,
            lambda: ctrl._seq_runner.state == "COMPLETED",
            timeout_s=5.0,
            desc="3-step sequence completes in Simulation Mode",
        )
        ctrl._on_seq_teach_clicked()
        assert len(ctrl._seq_steps) == 4

        ctrl.set_operator_locked(True, persist=False)
        assert not ctrl.cbo_display_unit.isEnabled()
        assert not ctrl.btn_open_designer.isEnabled()
        assert not ctrl.btn_seq_add.isEnabled()
        assert ctrl.btn_servo_on.isEnabled()
        assert ctrl.btn_stop.isEnabled()
        ctrl.set_operator_locked(False, persist=False)
        assert ctrl.cbo_display_unit.isEnabled()
        print("[PASS] 9g. Tab 4 Motion Sequence & Teach + Classroom Operator Lock")

        # 9h. MC_MoveAbsolute, CSV Replay, & TSV tag parity
        ctrl.cbo_move_mode.setCurrentText("Absolute (MC_MoveAbsolute)")
        assert ctrl.lbl_target_pos.text() == "Position:"
        ctrl.spin_target_pos.setValue(2_500.0)
        ctrl.spin_target_vel.setValue(10_000.0)
        ctrl.spin_accel.setValue(25_000.0)
        ctrl.spin_decel.setValue(25_000.0)
        ctrl.btn_move_rel.click()
        wait_until(
            app,
            lambda: ctrl.lbl_sts_busy.text() == "IDLE"
            and ctrl.lbl_fb_mv_done.text() == "TRUE"
            and abs(float(ctrl.lcd_actual_pos.value()) - 2_500.0) <= 50.0,
            timeout_s=3.0,
            desc="MC_MoveAbsolute to 2500 pls",
        )
        move_abs_tag = ctrl.worker.tags["cmd_move_abs"]
        wait_until(
            app,
            lambda: not ctrl.worker._simulator.tags.get(move_abs_tag, False),
            timeout_s=1.5,
            desc="MC_MoveAbsolute pulse cleared",
        )
        ctrl.spin_target_pos.setValue(500.0)
        ctrl.btn_move_rel.click()
        wait_until(
            app,
            lambda: ctrl.lbl_sts_busy.text() == "IDLE" and abs(float(ctrl.lcd_actual_pos.value()) - 500.0) <= 50.0,
            timeout_s=3.0,
            desc="MC_MoveAbsolute back to 500 pls",
        )
        ctrl.cbo_move_mode.setCurrentText("Relative (MC_MoveRelative)")

        assert created_csv is not None and created_csv.exists()
        replayed = ctrl.load_csv_replay(created_csv)
        assert replayed >= 3 and ctrl._trend_paused is True
        print(f"[PASS] 9h. MC_MoveAbsolute (2500 -> 500 pls) & CSV Replay ({replayed} rows)")

        # 10. Clean shutdown
        ctrl.shutdown()
        assert ctrl.worker is None
        print("[PASS] 10. Clean shutdown")
        return 0
    finally:
        try:
            app.aboutToQuit.disconnect(ctrl.shutdown)
        except (RuntimeError, TypeError):
            pass
        ctrl.shutdown()
        tmp_cfg_dir.cleanup()
        if created_csv is not None and created_csv.exists():
            created_csv.unlink(missing_ok=True)
        if created_png is not None and created_png.exists():
            created_png.unlink(missing_ok=True)


def test_sim_mode_end_to_end() -> None:
    """pytest entry point wrapping the full headless Simulation Mode walkthrough."""
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
