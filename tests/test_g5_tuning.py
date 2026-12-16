"""Tests for Phase 8.8: Servo Tuning & Vibration Suppression Assistant + Following Error."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from drive_snapshots import load_drive_snapshot
from g5_tuning import (
    G5TuningConfig,
    build_tuning_sdo_writes,
    capture_pre_tuning_snapshot,
    validate_tuning_config,
)
from main import SoftHMIController
from plc_worker import MotionSimulator
from tuning_dialog import TuningAssistantDialog


def test_tuning_config_validation_bounds() -> None:
    cfg = G5TuningConfig()
    ok, errs = validate_tuning_config(cfg)
    assert ok and not errs

    bad = G5TuningConfig(
        rigidity=35,
        inertia_ratio=12000,
        adaptive_filter=3,  # reserved
        damping1_freq=100,
        damping1_filter=150,  # exceeds min(100, 1900)
        fwd_friction_offset=150,
    )
    ok_bad, errs_bad = validate_tuning_config(bad)
    assert not ok_bad
    assert len(errs_bad) == 5


def test_build_tuning_sdo_writes_and_pre_tuning_backup(tmp_path: Path) -> None:
    cfg = G5TuningConfig(autotune_mode=1, rigidity=18, pos_gain1=65, notch1_freq=850, notch1_depth=25)
    items = build_tuning_sdo_writes(cfg, include_gains=True, include_filters=True, include_compensation=False)
    by_idx = {it["index"]: it["value"] for it in items}
    assert by_idx[0x3002] == 1
    assert by_idx[0x3003] == 18
    assert by_idx[0x3100] == 65
    assert by_idx[0x3201] == 850
    assert 0x3623 not in by_idx

    snap, out_path = capture_pre_tuning_snapshot(cfg, tmp_path, node_address=2, project_name="TuningLab")
    assert out_path.is_file()
    loaded = load_drive_snapshot(out_path)
    assert loaded.source == "pre_tuning_backup"
    assert loaded.node_address == 2
    assert loaded.parameters["Pn003"] == "18"
    assert loaded.parameters["0x3201"] == "850"


def test_simulator_following_error_scales_with_pn100() -> None:
    sim = MotionSimulator()
    sim.write(sim.t["cmd_start_pg"], True)
    sim.write(sim.t["cmd_servo_on"], True)
    sim.write(sim.t["param_target_vel"], 50_000.0)
    sim.write(sim.t["param_accel"], 100_000.0)
    sim.write(sim.t["cmd_jog_fwd"], True)

    sim.write_sdo(0x3100, 0, 20)  # Lower position loop gain -> larger following error
    for _ in range(10):
        sim.step(0.05)
    ok_low, fe_low, _ = sim.read_sdo(0x60F4, 0)
    assert ok_low and abs(fe_low) > 0

    sim.write_sdo(0x3100, 0, 200)  # 10x higher position loop gain -> smaller following error
    sim.step(0.05)
    ok_high, fe_high, _ = sim.read_sdo(0x60F4, 0)
    assert ok_high and abs(fe_high) < abs(fe_low)


def test_tuning_dialog_auto_backup_and_role_gating(tmp_path: Path) -> None:
    QApplication.instance() or QApplication(sys.argv)
    written_batches: list[tuple[int, list[dict]]] = []
    dlg = TuningAssistantDialog(
        node_adr=1,
        drive_model="R88D-KN02H-ECT",
        on_write_live=lambda node, items: written_batches.append((node, items)),
        backup_dir=tmp_path,
    )
    # Disabled when not Engineer or offline
    assert not dlg.btn_apply_tuning.isEnabled()
    dlg.set_permissions(False, True)
    assert not dlg.btn_apply_tuning.isEnabled()
    assert dlg.apply_tuning() is False

    # Enabled for Engineer + online, automatically creates pre-tuning backup
    dlg.set_permissions(True, True)
    assert dlg.btn_apply_tuning.isEnabled()
    dlg.spin_rigidity.setValue(16)
    dlg.update_following_error(120.0, 250.0)
    assert dlg.apply_tuning() is True
    assert len(written_batches) == 1
    assert dlg._last_backup_path is not None and dlg._last_backup_path.is_file()
    assert "250.0" in dlg.lbl_fe_before.text()
    dlg.close()


def test_tab2_follow_err_overlay_and_1024x720_clearance(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.window.resize(1024, 720)
        ctrl.window.show()
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and (ctrl._conn_state != "sim" or len(ctrl._time_buf) < 2):
            app.processEvents()
            time.sleep(0.02)

        assert not ctrl.curve_follow_err.isVisible()
        ctrl.chk_show_follow_err.setChecked(True)
        app.processEvents()
        assert ctrl.curve_follow_err.isVisible()
        assert "Peak FE:" in ctrl.lbl_peak_stats.text()

        # Role gating on Tuning Assistant launcher
        ctrl.set_user_role("operator", persist=False)
        ctrl._on_drive_params_clicked()
        assert ctrl._drive_params_dialog is not None
        assert not ctrl._drive_params_dialog.btn_tuning_assistant.isEnabled()
        ctrl.set_user_role("engineer", persist=False)
        assert ctrl._drive_params_dialog.btn_tuning_assistant.isEnabled()
        ctrl._drive_params_dialog.close()

        # Verify Tab 2 toolbar & status bar clearance at 1024x720 in EN and ES
        from PySide6.QtWidgets import QTabWidget

        tab_main = ctrl.window.findChild(QTabWidget, "tab_main")
        assert tab_main is not None
        tab_main.setCurrentIndex(1)
        for lang in ("en", "es"):
            ctrl.apply_language(lang, persist=False)
            app.processEvents()
            assert ctrl.chk_show_follow_err.width() > 40
            assert ctrl.btn_export_report.x() + ctrl.btn_export_report.width() <= ctrl.window.width()
            assert not ctrl.lbl_peak_stats.geometry().intersects(ctrl.btn_reset_peaks.geometry())
            assert not ctrl.lbl_cursor_readout.geometry().intersects(ctrl.lbl_peak_stats.geometry())
            assert ctrl.lbl_peak_stats.x() + ctrl.lbl_peak_stats.width() <= ctrl.btn_reset_peaks.x()
            assert ctrl.btn_reset_peaks.x() + ctrl.btn_reset_peaks.width() <= ctrl.window.width()
        ctrl.apply_language("en", persist=False)
    finally:
        ctrl.shutdown()
