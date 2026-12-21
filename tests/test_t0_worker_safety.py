"""Focused Wave 1 T0 tests for PlcWorker safety, SDO mailbox mutex, and SequenceRunner guards."""

from __future__ import annotations

import math
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from plc_transport import TagNotFoundError, TransportError
from plc_worker import PlcWorker
from sequence_runner import SequenceRunner, SequenceStep
from tag_profiles import CORE_READ_KEYS


def _make_two_axis_worker() -> PlcWorker:
    axes = [
        {"axis_id": "MC_Axis000", "ecat_node": 1, "pulses_per_rev": 10_000, "tag_prefix": "HMI_Ax0"},
        {"axis_id": "MC_Axis001", "ecat_node": 2, "pulses_per_rev": 20_000, "tag_prefix": "HMI_Ax1"},
    ]
    return PlcWorker(ip_address="192.168.250.1", sim_mode=False, axes=axes)


def test_per_axis_velocity_clamp_and_verified_param_for_inactive_axis() -> None:
    worker = _make_two_axis_worker()
    writes: list[tuple[str, object]] = []
    mock_tp = MagicMock()
    mock_tp.write_tag.side_effect = lambda tag, val: writes.append((tag, val))
    mock_tp.read_tag.side_effect = lambda tag: 999_999.0 if "TargetVel" in tag else 123.0
    worker._transport = mock_tp

    ax1_vel_tag = worker._axis_tags["MC_Axis001"]["param_target_vel"]
    # Axis 1 has 20,000 ppr -> 3,000 RPM = 1,000,000 pls/s
    ok = worker._write_single(ax1_vel_tag, 5_000_000.0)
    assert ok is False  # readback (999,999.0) != clamped (1,000,000.0) triggers mismatch
    assert writes == [(ax1_vel_tag, pytest.approx(1_000_000.0))]
    mock_tp.read_tag.assert_called_once_with(ax1_vel_tag)


def test_sdo_mailbox_mutex_blocks_concurrent_state_machines() -> None:
    worker = _make_two_axis_worker()
    worker._transport = MagicMock()

    # When diag request is active, write/scan/read must yield
    worker._diag_req_active = {"kind": "io", "node_adr": 1}
    assert worker._sdo_mailbox_busy(exclude="diag") is False
    assert worker._sdo_mailbox_busy(exclude="write") is True
    assert worker._sdo_mailbox_busy(exclude="scan") is True
    assert worker._sdo_mailbox_busy(exclude="read") is True

    # Calling _step_sdo_write_queue while diag is active must not pop or write
    worker._sdo_write_queue.append((1, {"key": "k", "index": 0x60E0, "subindex": 0, "value": 100}))
    worker._step_sdo_write_queue(0.0)
    assert len(worker._sdo_write_queue) == 1
    assert worker._sdo_write_active is None

    # When write is active, drive scan and read must yield
    worker._diag_req_active = None
    worker._sdo_write_active = {"key": "k", "node_adr": 1}
    assert worker._sdo_mailbox_busy(exclude="scan") is True
    assert worker._sdo_mailbox_busy(exclude="read") is True
    assert worker._sdo_mailbox_busy(exclude="diag") is True


def test_optional_tag_blacklist_only_on_tag_not_found_batched_and_unbatched() -> None:
    worker = _make_two_axis_worker()
    worker._canonical_tags = {}  # treat optional tags as non-safety-critical

    core_tags = {worker.tags[k] for k in CORE_READ_KEYS}

    class TransientThenNotFoundTransport:
        supports_batch_read = True

        def __init__(self) -> None:
            self.fail_not_found = False

        def read_tags(self, tags: list[str]) -> dict[str, object]:
            # Succeed for core tags, fail batch for optional tags
            if set(tags).issubset(core_tags):
                return {t: 0 for t in tags}
            raise TransportError("transient socket timeout")

        def read_tag(self, tag: str) -> object:
            if tag in core_tags:
                return 0
            if self.fail_not_found:
                raise TagNotFoundError(f"missing {tag}")
            raise TransportError("transient timeout")

    tp = TransientThenNotFoundTransport()
    worker._transport = tp

    # Batched path: transient TransportError must NOT blacklist optional tags
    worker._read_live_tags_batched()
    assert len(worker._missing_optional_tags) == 0

    # Non-batched path: transient TransportError must NOT blacklist optional tags
    tp.supports_batch_read = False
    worker._read_live_tags()
    assert len(worker._missing_optional_tags) == 0

    # TagNotFoundError MUST blacklist optional tags
    tp.fail_not_found = True
    worker._read_live_tags()
    assert len(worker._missing_optional_tags) > 0


def test_snapshot_failsafe_false_defaults_and_60fd_sto() -> None:
    worker = _make_two_axis_worker()
    snap = worker._build_snapshot({}, poll_ms=10.0)
    assert snap.mc_en is False
    assert snap.drv_ready is False
    assert snap.plc_run is False
    assert snap.ecat_ok is False
    assert snap.drv_main_pwr is False
    assert snap.sto_active is False

    # Cached 60FDh with SF1=0 (bit 27 clear) trips sto_active even when estop_active=False
    worker._live_sdo_status_by_node[1] = {"digital_inputs": (1 << 28)}  # SF1=0, SF2=1
    snap_sto = worker._build_snapshot({}, poll_ms=10.0)
    assert snap_sto.sto_active is True

    # Both SF1 & SF2 set -> STO inactive
    worker._live_sdo_status_by_node[1] = {"digital_inputs": (1 << 27) | (1 << 28)}
    snap_ok = worker._build_snapshot({}, poll_ms=10.0)
    assert snap_ok.sto_active is False


def test_sequence_step_finite_and_runner_trip_aborts() -> None:
    with pytest.raises(ValueError, match="finite"):
        SequenceStep("MoveRelative", distance_pls=math.nan)
    with pytest.raises(ValueError, match="finite"):
        SequenceStep("Dwell", dwell_s=math.inf)

    for trip_attr in ("wd_trip", "travel_blocked"):
        runner = SequenceRunner()
        runner.start([SequenceStep("Dwell", dwell_s=5.0)], now=0.0)
        snap = SimpleNamespace(
            estop_active=False,
            wd_trip=(trip_attr == "wd_trip"),
            travel_blocked=(trip_attr == "travel_blocked"),
            all_axes_status=None,
            axis_id="MC_Axis000",
            servo_on=True,
            axis_error=False,
            drive_fault=False,
            error_id=0,
            busy=False,
            homed=True,
            actual_pos=0.0,
        )
        assert runner.tick(snap, now=0.1) is None
        assert runner.state == "FAULTED"
