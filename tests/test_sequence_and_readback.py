"""Tests for WaitTag / JumpIf sequence steps and parameter write readback verification."""

from __future__ import annotations

import os
import sys
import time
import types
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from main import SoftHMIController
from plc_worker import PlcWorker, TelemetrySnapshot
from sequence_runner import (
    SequenceRunner,
    SequenceStep,
    evaluate_condition,
    load_sequence_json,
    save_sequence_json,
)


def _snap(**kwargs) -> TelemetrySnapshot:
    defaults = dict(
        timestamp=0.0,
        actual_pos=0.0,
        actual_vel=0.0,
        actual_torque=0.0,
        servo_on=True,
        homed=True,
        busy=False,
        axis_error=False,
        drive_fault=False,
        error_id=0,
        fault_message="",
        poll_ms=5.0,
        custom_values={},
    )
    defaults.update(kwargs)
    return TelemetrySnapshot(**defaults)


def test_sequence_wait_tag_and_timeout() -> None:
    runner = SequenceRunner()
    steps = [
        SequenceStep("WaitTag", io_tag="Sensor_In1", condition_op="==", condition_value="TRUE", timeout_s=2.0),
        SequenceStep("Dwell", dwell_s=0.5),
    ]
    runner.start(steps, now=10.0)
    assert runner.tick(_snap(custom_values={"Sensor_In1": False}), now=10.5) is None
    assert runner.state == "RUNNING" and runner.current_index == 0

    # Condition becomes True -> advances to Dwell
    runner.tick(_snap(custom_values={"Sensor_In1": True}), now=11.0)
    assert runner.state == "RUNNING" and runner.current_index == 1

    # Timeout path
    runner2 = SequenceRunner()
    runner2.start(steps, now=20.0)
    runner2.tick(_snap(custom_values={"Sensor_In1": False}), now=22.1)
    assert runner2.state == "FAULTED" and "WaitTag" in runner2.status_message


def test_sequence_jump_if_and_json_roundtrip(tmp_path: Path) -> None:
    steps = [
        SequenceStep("Dwell", dwell_s=0.1),
        SequenceStep("JumpIf", io_tag="actual_pos", condition_op=">=", condition_value="5000", jump_target=1),
        SequenceStep("WaitTag", io_tag="Sensor_In1", condition_op="==", condition_value="TRUE", timeout_s=5.0),
    ]
    recipe_path = tmp_path / "recipe.json"
    save_sequence_json(recipe_path, steps)
    loaded = load_sequence_json(recipe_path)
    assert len(loaded) == 3
    assert loaded[1].step_type == "JumpIf" and loaded[1].jump_target == 1
    assert loaded[2].io_tag == "Sensor_In1" and loaded[2].timeout_s == 5.0

    runner = SequenceRunner()
    runner.start(loaded, now=0.0)
    runner.tick(_snap(actual_pos=5000.0), now=0.2)  # Dwell completes -> index 1
    assert runner.current_index == 1
    runner.tick(_snap(actual_pos=5000.0), now=0.3)  # JumpIf True -> jumps back to index 0
    assert runner.current_index == 0
    runner.tick(_snap(actual_pos=1000.0), now=0.5)  # Dwell completes -> index 1
    runner.tick(_snap(actual_pos=1000.0), now=0.6)  # JumpIf False -> advances to index 2
    assert runner.current_index == 2


def test_sequence_ui_wait_tag_and_extra_read_tags(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    del app
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.cbo_seq_type.setCurrentText("WaitTag")
        assert ctrl.line_seq_tag.isEnabled() and not ctrl.spin_seq_jump.isEnabled()
        ctrl.line_seq_tag.setText("Sensor_In1")
        ctrl.cbo_seq_op.setCurrentText("==")
        ctrl.line_seq_val.setText("TRUE")
        ctrl.btn_seq_add.click()

        ctrl.cbo_seq_type.setCurrentText("JumpIf")
        assert ctrl.spin_seq_jump.isEnabled()
        ctrl.line_seq_tag.setText("actual_pos")
        ctrl.cbo_seq_op.setCurrentText(">=")
        ctrl.line_seq_val.setText("1000")
        ctrl.spin_seq_jump.setValue(1)
        ctrl.btn_seq_add.click()

        assert "Sensor_In1" in ctrl._collect_extra_read_tags()
        assert "actual_pos" not in ctrl._collect_extra_read_tags()  # built-in alias
        assert ctrl.tbl_sequence.rowCount() >= 2
    finally:
        ctrl.shutdown()


def test_param_write_readback_mismatch_sim_and_mocked_live(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and ctrl._conn_state != "sim":
            app.processEvents()
            time.sleep(0.02)
        assert ctrl.worker is not None and ctrl.worker._simulator is not None

        # Force PLC-side clamp mismatch on HMI_Param_TargetVel
        ctrl.worker._simulator.write_readback_overrides["HMI_Param_TargetVel"] = 1234.0
        ctrl.worker.enqueue_move_relative(1000.0, 5000.0, 500.0, 500.0, 0.0)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            app.processEvents()
            if any("mismatch" in ctrl.tbl_alarm_log.item(r, 3).text().lower() for r in range(ctrl.tbl_alarm_log.rowCount())):
                break
            time.sleep(0.02)
        assert any(
            ctrl.tbl_alarm_log.item(r, 2).text() == "PARAM"
            for r in range(ctrl.tbl_alarm_log.rowCount())
        )
    finally:
        ctrl.shutdown()

    # Live mocked aphyt readback mismatch
    mem: dict[str, object] = {
        "HMI_Act_Pos": 0.0, "HMI_Act_Vel": 0.0, "HMI_Act_Torque": 0.0, "pwr_Status": False,
        "pwr_homed": False, "HMI_Sts_Busy": False, "HMI_Sts_AxisError": False,
        "HMI_Sts_DriveFault": False, "HMI_Sts_ErrorID": 0,
    }

    class FakeNSeries:
        def connect_explicit(self, host, connection_timeout=None):
            pass

        def register_session(self):
            pass

        def update_variable_dictionary(self):
            pass

        def read_variable(self, name):
            if name == "HMI_Param_TargetPos":
                return 999.0  # mismatch vs written 5000.0
            return mem.get(name, 0.0)

        def write_variable(self, name, value):
            mem[name] = value

        def close_explicit(self):
            pass

    fake_aphyt = types.ModuleType("aphyt")
    fake_omron = types.ModuleType("aphyt.omron")
    fake_omron.NSeries = FakeNSeries
    fake_aphyt.omron = fake_omron
    orig = (sys.modules.get("aphyt"), sys.modules.get("aphyt.omron"))
    sys.modules["aphyt"], sys.modules["aphyt.omron"] = fake_aphyt, fake_omron

    mismatches: list[tuple] = []
    worker = PlcWorker(
        ip_address="192.168.250.1",
        sim_mode=False,
        tag_profile="Test Ladder (Section0)",
        connection_backend="aphyt",
    )
    worker.param_write_mismatch.connect(lambda t, e, a: mismatches.append((t, e, a)))
    try:
        worker.start()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and worker._eip is None:
            app.processEvents()
            time.sleep(0.02)
        worker.enqueue_write("param_target_pos", 5000.0)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not mismatches:
            app.processEvents()
            time.sleep(0.02)
        assert mismatches == [("HMI_Param_TargetPos", 5000.0, 999.0)]
    finally:
        worker.stop_worker()
        worker.wait(2000)
        for name, mod in zip(("aphyt", "aphyt.omron"), orig, strict=True):
            if mod is not None:
                sys.modules[name] = mod
            else:
                sys.modules.pop(name, None)


def test_evaluate_condition_numeric_and_boolean_semantics() -> None:
    """A.3: Numeric comparisons must not coerce numbers to bool; Boolean tags keep bool semantics."""
    # Numeric comparisons against 0, 1, negative, and float values across all operators
    assert evaluate_condition(5000.0, ">=", "0") is True
    assert evaluate_condition(2.0, ">", "1") is True
    assert evaluate_condition(-5.5, "<", "0") is True
    assert evaluate_condition(-5.5, "<=", "-5.5") is True
    assert evaluate_condition(0.0, "==", "0") is True
    assert evaluate_condition(0.0, "!=", "1") is True
    assert evaluate_condition(1.0, "==", "1") is True
    assert evaluate_condition(1.5, ">", "1.0") is True
    assert evaluate_condition(0.0, ">", "0") is False
    assert evaluate_condition(-1, ">=", "0") is False

    # Actual Boolean tag semantics preserved (including "0"/"1" and "TRUE"/"FALSE")
    assert evaluate_condition(True, "==", "TRUE") is True
    assert evaluate_condition(True, "==", "1") is True
    assert evaluate_condition(False, "==", "FALSE") is True
    assert evaluate_condition(False, "==", "0") is True
    assert evaluate_condition(True, "!=", "0") is True
    assert evaluate_condition(True, ">", "0") is False
    assert evaluate_condition(5000.0, "==", "TRUE") is False


def test_sequence_jump_if_consecutive_and_duration_watchdog() -> None:
    """A.4: Unconditional/permanently true JumpIf loops fault deterministically."""
    # 1. Consecutive JumpIf limit
    runner = SequenceRunner(max_consecutive_jumps=5, max_sequence_duration_s=60.0)
    steps = [SequenceStep("JumpIf", io_tag="actual_pos", condition_op=">=", condition_value="0", jump_target=1)]
    runner.start(steps, now=10.0)
    for tick_idx in range(6):
        cmd = runner.tick(_snap(actual_pos=5000.0), now=10.0 + tick_idx * 0.1)
        assert cmd is None
    assert runner.state == "FAULTED"
    assert "JumpIf" in runner.status_message

    # Restarting resets consecutive jump counter and sequence watchdog
    runner.start(steps, now=20.0)
    assert runner.state == "RUNNING"
    runner.tick(_snap(actual_pos=5000.0), now=20.1)
    assert runner.state == "RUNNING"

    # 2. Sequence-wide elapsed-time watchdog (not reset by _begin_step on Dwell/JumpIf)
    runner2 = SequenceRunner(max_consecutive_jumps=100, max_sequence_duration_s=1.0)
    loop_steps = [
        SequenceStep("Dwell", dwell_s=0.4),
        SequenceStep("JumpIf", io_tag="actual_pos", condition_op=">=", condition_value="0", jump_target=1),
    ]
    runner2.start(loop_steps, now=100.0)
    runner2.tick(_snap(actual_pos=0.0), now=100.5)  # Dwell completes -> JumpIf
    runner2.tick(_snap(actual_pos=0.0), now=100.6)  # JumpIf -> Dwell (_begin_step)
    assert runner2.state == "RUNNING"
    runner2.tick(_snap(actual_pos=0.0), now=101.2)  # Exceeds 1.0s sequence-wide watchdog
    assert runner2.state == "FAULTED"
    assert "watchdog" in runner2.status_message.lower()
