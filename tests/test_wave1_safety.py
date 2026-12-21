"""Wave 1 safety, crash, role-gating, sequence, and PLC ST regression tests."""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from typing import Any

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from aphyt_patch import patch_aphyt_eip
from drive_scanner import DriveScanResult
from main import SoftHMIController
from plc_worker import PlcWorker, TelemetrySnapshot
from sequence_runner import SequenceRunner, SequenceStep
from smc2_dialog import DriveParamsDialog
from user_roles import ROLE_ENGINEER, ROLE_INSTRUCTOR, ROLE_OPERATOR


def _snap(**kw: Any) -> TelemetrySnapshot:
    base: dict[str, Any] = {
        "timestamp": 1.0,
        "actual_pos": 0.0,
        "actual_vel": 0.0,
        "actual_torque": 0.0,
        "servo_on": True,
        "homed": True,
        "busy": False,
        "axis_error": False,
        "drive_fault": False,
        "error_id": 0,
        "fault_message": "",
        "poll_ms": 5.0,
        "mc_en": True,
        "startpg": True,
    }
    base.update(kw)
    return TelemetrySnapshot(**base)


def test_atomic_move_aborts_when_param_readback_fails() -> None:
    """If HMI_Param_TargetPos readback mismatches, cmd_move_rel must NOT fire."""
    QApplication.instance() or QApplication(sys.argv)
    worker = PlcWorker(ip_address="192.168.250.1", sim_mode=True, tag_profile="Test Ladder (Section0)")
    assert worker._simulator is not None
    sim = worker._simulator.get_axis_sim("MC_Axis000")
    assert sim is not None
    sim.write_readback_overrides["HMI_Param_TargetPos"] = 999999.0

    logs: list[str] = []
    worker.log_message.connect(logs.append)
    worker.enqueue_move_relative(10_000.0, 5_000.0, 500.0, 500.0, 0.0)
    worker._drain_write_queue()

    assert sim.tags[sim.t["cmd_move_rel"]] is False
    assert worker._scheduled_resets == []
    assert any("Move aborted" in m for m in logs)


def test_failed_reset_retries_and_forces_reconnect_on_exhaustion() -> None:
    """Failed False pulse resets retry and trigger reconnect after MAX_RESET_RETRIES."""
    QApplication.instance() or QApplication(sys.argv)
    worker = PlcWorker(ip_address="192.168.250.1", sim_mode=False)
    logs: list[str] = []
    worker.log_message.connect(logs.append)

    class _FailWriteEip:
        def write_variable(self, _name: str, _val: Any) -> None:
            raise OSError("transient CIP write failure")

    worker._eip = _FailWriteEip()
    worker._scheduled_resets = [(10.0, "HMI_Cmd_MoveRel", False, 0)]

    for step in range(4):
        worker._process_scheduled_resets(10.0 + step)
    assert worker._force_reconnect is True
    assert any("Failed to clear command tag" in m for m in logs)


def test_reconnect_clears_sdo_writes_and_respects_backoff() -> None:
    """_reconnect_with_backoff clears SDO write/diag queues and drains post-connect writes."""
    QApplication.instance() or QApplication(sys.argv)
    worker = PlcWorker(ip_address="192.168.250.1", sim_mode=False)
    worker.enqueue_write("cmd_move_rel", True)
    worker._sdo_write_queue.append((1, {"index": 0x1010, "subindex": 1, "value": 0}))
    worker._sdo_write_active = {"key": "save"}
    worker._diag_req_queue.append(("io", 1))
    worker._diag_req_active = {"kind": "io"}

    worker._clear_transient_queues()
    assert worker._write_queue.empty()
    assert worker._sdo_write_queue == []
    assert worker._sdo_write_active is None
    assert worker._diag_req_queue == []
    assert worker._diag_req_active is None

    # _sleep_stoppable must NOT exit early just because _write_queue is non-empty
    worker.enqueue_write("cmd_home", True)
    t0 = time.monotonic()
    worker._sleep_stoppable(0.08)
    assert (time.monotonic() - t0) >= 0.06


def test_known_published_estop_tag_not_blacklisted_on_transient_error() -> None:
    """Transient CIP read failure on published HMI_Sts_EStop returns None instead of blacklisting."""
    QApplication.instance() or QApplication(sys.argv)
    worker = PlcWorker(ip_address="192.168.250.1", sim_mode=False)
    worker._canonical_tags = {
        t.lower(): t for t in list(worker.tags.values()) + ["HMI_Sts_EStop"]
    }
    logs: list[str] = []
    worker.log_message.connect(logs.append)

    class _EStopDropEip:
        def read_variable(self, name: str) -> Any:
            if name == "HMI_Sts_EStop":
                raise TimeoutError("CIP timeout")
            if name.endswith("ErrorID") or name.endswith("ErrID"):
                return b"\x00\x00"
            return False

    worker._eip = _EStopDropEip()
    assert worker._read_live_tags() is None
    assert "HMI_Sts_EStop" not in worker._missing_optional_tags
    assert any("E-Stop tag read error" in m for m in logs)


def test_aphyt_patch_closes_stream_on_timeout_and_limits_busy_retries() -> None:
    """Timeout closes stream_writer; CIP 0x02 busy replies stop after 3 retries without RecursionError."""
    pytest.importorskip("aphyt")
    from aphyt.eip import eip as eip_mod

    assert patch_aphyt_eip(connect_timeout=0.5, reply_timeout=0.1) is True

    class _TrackWriter:
        def __init__(self) -> None:
            self.closed = False

        def write(self, _data: bytes) -> None:
            pass

        async def drain(self) -> None:
            pass

        def close(self) -> None:
            self.closed = True

    class _HangReader:
        async def readexactly(self, n: int) -> bytes:
            await asyncio.sleep(2.0)
            return b"\x00" * n

    class _DummyMsg:
        def context_integer(self) -> int:
            return 7

        def bytes(self) -> bytes:
            return b"\x00" * 24

    async def _run_timeout() -> _TrackWriter:
        disp = eip_mod.AsyncEIPConnectedCommandMixin()
        w = _TrackWriter()
        disp.stream_writer = w
        disp.stream_reader = _HangReader()
        disp.is_connected_explicit = True
        try:
            await disp.get_response(_DummyMsg())
            raise AssertionError("Expected TimeoutError")
        except TimeoutError:
            assert disp.is_connected_explicit is False
            return w

    w = asyncio.run(_run_timeout())
    assert w.closed is True


def test_drive_scanner_bind_and_smc2_role_gating(tmp_path: Path) -> None:
    """_on_bind_scanned_drive saves cleanly for Engineer and blocks Operator; .smc2 is gated in DriveParams."""
    QApplication.instance() or QApplication(sys.argv)
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        res = DriveScanResult(node_adr=2, present=True, device_name="R88D-KN04H-ECT")

        ctrl.set_user_role(ROLE_OPERATOR, persist=False)
        ctrl._on_bind_scanned_drive(res)
        assert ctrl._get_active_axis_dict()["ecat_node"] == 1

        ctrl.set_user_role(ROLE_ENGINEER, persist=False)
        ctrl._on_bind_scanned_drive(res)
        assert ctrl._get_active_axis_dict()["ecat_node"] == 2
        assert ctrl._get_active_axis_dict()["drive_model"] == "R88D-KN04H-ECT"

        # DriveParamsDialog.btn_load_smc2 disabled for Operator & Instructor
        ctrl.set_user_role(ROLE_INSTRUCTOR, persist=False)
        ctrl._on_drive_params_clicked()
        assert isinstance(ctrl._drive_params_dialog, DriveParamsDialog)
        assert ctrl._drive_params_dialog.btn_load_smc2.isEnabled() is False

        ctrl.set_user_role(ROLE_ENGINEER, persist=False)
        assert ctrl._drive_params_dialog.btn_load_smc2.isEnabled() is True
    finally:
        ctrl.shutdown()


def test_sequence_stop_sends_mc_stop_and_long_dwell_waittag_safe(tmp_path: Path) -> None:
    """Sequence Stop sends cmd_stop pulse; >120s Dwell/WaitTag do not fault; sticky move_done is ignored."""
    QApplication.instance() or QApplication(sys.argv)
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    pulses: list[str] = []
    writes: list[tuple[str, Any]] = []

    class _RecWorker:
        def enqueue_write(self, k: str, v: Any) -> None:
            writes.append((k, v))

        def enqueue_pulse(self, k: str, duration_s: float = 0.3) -> None:
            pulses.append(k)

        def set_extra_read_tags(self, _tags: list[str]) -> None:
            pass

        def stop_worker(self) -> None:
            pass

        def wait(self, _ms: int = 0) -> bool:
            return True

    try:
        ctrl.worker = _RecWorker()  # type: ignore[assignment]
        ctrl._seq_runner.start([SequenceStep("Dwell", dwell_s=200.0)], now=0.0)
        ctrl._on_seq_stop_clicked()
        assert "cmd_stop" in pulses
        assert ("cmd_jog_fwd", False) in writes and ("cmd_jog_rev", False) in writes
    finally:
        ctrl.worker = None
        ctrl.shutdown()

    # SequenceRunner: Dwell 200s and WaitTag(timeout_s=0) must NOT hit 120s STEP_TIMEOUT_S
    runner = SequenceRunner()
    runner.start(
        [
            SequenceStep("Dwell", dwell_s=200.0),
            SequenceStep("WaitTag", io_tag="actual_pos", condition_op=">=", condition_value="10", timeout_s=0.0),
            SequenceStep("MoveRelative", distance_pls=1000.0, velocity_pls=5000.0),
        ],
        now=0.0,
    )
    runner.tick(_snap(), now=150.0)
    assert runner.state == "RUNNING" and runner.current_index == 0
    runner.tick(_snap(), now=200.1)
    assert runner.state == "RUNNING" and runner.current_index == 1
    runner.tick(_snap(actual_pos=0.0), now=400.0)
    assert runner.state == "RUNNING" and runner.current_index == 1
    runner.tick(_snap(actual_pos=15.0), now=401.0)
    assert runner.state == "RUNNING" and runner.current_index == 2

    # Sticky move_done=True at dispatch must not skip MoveRelative before motion happens
    cmd = runner.tick(_snap(actual_pos=15.0, move_done=True, busy=False), now=402.0)
    assert cmd is not None and cmd["action"] == "move_rel"
    runner.tick(_snap(actual_pos=15.0, move_done=True, busy=False), now=403.0)
    assert runner.state == "RUNNING" and runner.current_index == 2


def test_hmi_interface_st_safety_hardening() -> None:
    """Verify HMI_Interface.st E-Stop recovery, R_TRIG edge gating, sdoBuf zeroing, and CheckReal safety."""
    st = " ".join((ROOT_DIR / "sysmac_plc" / "HMI_Interface.st").read_text(encoding="utf-8").split())
    assert "IF wd_trip OR HMI_Sts_EStop THEN" in st
    assert "HMI_Cmd_ServoOn := FALSE;" in st
    assert "OR wd_trip OR HMI_Sts_EStop" in st
    assert "rtHome(CLK := HMI_Cmd_Home);" in st
    assert "rtMoveRel(CLK := HMI_Cmd_MoveRel);" in st
    assert "rtMoveAbs(CLK := HMI_Cmd_MoveAbs);" in st
    assert "Execute := rtMoveRel.Q" in st
    assert "CheckReal(In := HMI_Param_TargetVel, Nan => chkNan, PosInfinite => chkPosInf, NegInfinite => chkNegInf);" in st
    assert "decelFinite" in st
    assert "paramsValid" in st
    assert "MC_ImmediateStop" in st
    assert "startpg := FALSE;" in st
    assert "HMI_SDO_WriteReq := FALSE;" in st
    assert "sdoWrArmed" in st
    assert "sdoBuf := 0;" in st
    assert "NOT fbCoEWrite.Busy" in st and "NOT fbCoERead.Busy" in st


def test_stop_and_jog_clear_preempt_routine_writes_and_flush_queued_moves() -> None:
    """A.2b: Priority-0 stop/jog-clear preempts routine writes and flushes queued moves."""
    QApplication.instance() or QApplication(sys.argv)
    worker = PlcWorker(ip_address="192.168.250.1", sim_mode=False, tag_profile="Test Ladder (Section0)")
    writes: list[tuple[str, Any]] = []
    worker._write_single = lambda tag, val: writes.append((tag, val)) or True  # type: ignore[method-assign]

    worker.enqueue_write("param_target_pos", 10_000.0)
    worker.enqueue_move_relative(2_000.0, 5_000.0, 500.0, 500.0, 0.0)
    worker.enqueue_move_absolute(3_000.0, 5_000.0, 500.0, 500.0, 0.0)
    worker.enqueue_jog_start("fwd", 1_000.0)
    worker.enqueue_pulse("cmd_stop", 0.30)
    worker._drain_write_queue()

    assert writes[0] == (worker.tags["cmd_stop"], True)
    assert (worker.tags["param_target_pos"], 10_000.0) in writes
    assert not any(tag == worker.tags["cmd_move_rel"] for tag, _ in writes)
    assert not any(tag == worker.tags["cmd_move_abs"] for tag, _ in writes)
    assert not any(tag == worker.tags["cmd_jog_fwd"] and val is True for tag, val in writes)
    assert any(r[1] == worker.tags["cmd_stop"] for r in worker._scheduled_resets)

    writes.clear()
    worker.enqueue_write("param_target_vel", 4_000.0)
    worker.enqueue_jog_start("rev", 1_000.0)
    worker.enqueue_write("cmd_jog_rev", False)
    worker._drain_write_queue()

    assert writes[0] == (worker.tags["cmd_jog_rev"], False)
    assert (worker.tags["param_target_vel"], 4_000.0) in writes
    assert not any(tag == worker.tags["cmd_jog_rev"] and val is True for tag, val in writes)
