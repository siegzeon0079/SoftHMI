from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import pytest
from PySide6.QtWidgets import QApplication

from main import SoftHMIController
from motion_simulator import MotionSimulator
from tag_profiles import DEFAULT_TAG_PROFILE, ESTOP_STATUS_TAG, TAG_PROFILES


@pytest.fixture
def sim() -> MotionSimulator:
    return MotionSimulator(tags=TAG_PROFILES[DEFAULT_TAG_PROFILE])


@pytest.mark.parametrize(
    ("kind", "drive_fault"),
    [
        ("overcurrent", True),
        ("following_error", False),
        ("positive_limit", False),
        ("negative_limit", False),
    ],
)
def test_named_axis_faults_halt_and_flag(sim: MotionSimulator, kind: str, drive_fault: bool) -> None:
    sim.inject_fault(kind)

    assert kind in sim.active_injected_faults
    assert sim.tags[sim.t["sts_axis_error"]] is True
    assert sim.tags[sim.t["sts_drive_fault"]] is drive_fault
    assert sim.tags[sim.t["sts_servo_on"]] is False
    assert sim.tags[sim.t["act_vel"]] == 0.0
    assert sim.tags[sim.t["sts_busy"]] is False

    if kind == "positive_limit":
        assert sim.tags[sim.t["sts_drv_pot"]] is True
    if kind == "negative_limit":
        assert sim.tags[sim.t["sts_drv_not"]] is True
    if kind == "following_error":
        assert sim._follow_err > 0


def test_estop_halts_all_and_requires_clear(sim: MotionSimulator) -> None:
    sim.inject_fault("estop")

    assert "estop" in sim.active_injected_faults
    assert sim.tags[ESTOP_STATUS_TAG] is True

    sim.write(sim.t["cmd_reset"], True)
    sim.step(0.1)
    assert sim.tags[ESTOP_STATUS_TAG] is True
    assert "estop" in sim.active_injected_faults

    sim.clear_injected_faults()
    assert sim.tags[ESTOP_STATUS_TAG] is False
    assert sim.active_injected_faults == frozenset()


def test_clear_and_reset_clear_injected_faults(sim: MotionSimulator) -> None:
    sim.inject_fault("overcurrent")
    sim.clear_injected_faults()
    assert sim.active_injected_faults == frozenset()
    assert sim.tags[sim.t["sts_drive_fault"]] is False
    assert sim.tags[sim.t["sts_axis_error"]] is False

    sim.inject_fault("following_error")
    sim.write(sim.t["cmd_reset"], True)
    sim.step(0.1)
    assert sim.active_injected_faults == frozenset()
    assert sim.tags[sim.t["sts_axis_error"]] is False


def test_alarm_reset_clears_injected_fault_but_not_estop(sim: MotionSimulator) -> None:
    sim.inject_fault("overcurrent")
    sim.write_sdo(0x4107, 0, 0x74737274)
    assert sim.active_injected_faults == frozenset()

    sim.inject_fault("estop")
    sim.write_sdo(0x4107, 0, 0x74737274)
    assert sim.tags[ESTOP_STATUS_TAG] is True
    assert "estop" in sim.active_injected_faults


def test_unknown_fault_kind_is_rejected(sim: MotionSimulator) -> None:
    with pytest.raises(ValueError):
        sim.inject_fault("not_a_fault")


def test_fault_injector_strip_tracks_sim_mode_and_connection(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    ctrl.window.show()
    try:
        worker = SimpleNamespace(
            sim_mode=True,
            isRunning=lambda: True,
            inject_sim_named_fault=lambda *_args, **_kwargs: None,
            clear_sim_injected_faults=lambda *_args, **_kwargs: None,
        )
        ctrl.worker = worker
        ctrl._conn_state = "sim"
        ctrl.chk_sim_mode.blockSignals(True)
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.chk_sim_mode.blockSignals(False)
        ctrl._sync_fault_injector_ui()

        assert ctrl.fault_injector_strip.isVisible()
        assert ctrl.fault_injector_strip.isEnabled()

        ctrl.chk_sim_mode.blockSignals(True)
        ctrl.chk_sim_mode.setChecked(False)
        ctrl.chk_sim_mode.blockSignals(False)
        ctrl._sync_fault_injector_ui()
        assert not ctrl.fault_injector_strip.isVisible()
        assert not ctrl.fault_injector_strip.isEnabled()

        ctrl.chk_sim_mode.blockSignals(True)
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.chk_sim_mode.blockSignals(False)
        ctrl._sync_fault_injector_ui()
        assert ctrl.fault_injector_strip.isVisible()
    finally:
        ctrl.worker = None
        ctrl.shutdown()
        app.processEvents()


def test_fault_injector_commands_are_sim_only(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    calls: list[tuple[str, tuple[object, ...], dict[str, object]]] = []

    def inject(kind: str, *, axis: int) -> None:
        calls.append(("inject", (kind,), {"axis": axis}))

    def clear(*, axis: int) -> None:
        calls.append(("clear", (), {"axis": axis}))

    worker = SimpleNamespace(
        sim_mode=True,
        isRunning=lambda: True,
        inject_sim_named_fault=inject,
        clear_sim_injected_faults=clear,
    )
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    ctrl.window.show()
    try:
        ctrl.worker = worker
        ctrl._conn_state = "sim"
        ctrl.chk_sim_mode.blockSignals(True)
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.chk_sim_mode.blockSignals(False)
        ctrl._sync_fault_injector_ui()
        ctrl.cbo_fault_kind.setCurrentIndex(0)

        ctrl.btn_inject_fault.click()
        ctrl.btn_clear_faults.click()
        assert calls == [
            ("inject", ("overcurrent",), {"axis": ctrl._active_axis_number()}),
            ("clear", (), {"axis": ctrl._active_axis_number()}),
        ]

        ctrl.chk_sim_mode.blockSignals(True)
        ctrl.chk_sim_mode.setChecked(False)
        ctrl.chk_sim_mode.blockSignals(False)
        ctrl._sync_fault_injector_ui()
        ctrl._on_inject_fault_clicked()
        ctrl._on_clear_faults_clicked()
        assert len(calls) == 2
    finally:
        ctrl.worker = None
        ctrl.shutdown()
        app.processEvents()
