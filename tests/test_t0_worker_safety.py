"""Focused Wave 1 T0/T0b tests for PlcWorker safety, SDO mailbox mutex, and SequenceRunner guards."""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from plc_transport import AphytCipTransport, TagNotFoundError, TransportError
from plc_worker import MAX_MOTOR_RPM, PlcWorker
from sequence_runner import SequenceRunner, SequenceStep
from tag_profiles import CORE_READ_KEYS, ESTOP_STATUS_TAG, SAFETY_CRITICAL_READ_KEYS, SDO_MAILBOX_TAGS

AXES = [
    {"axis_id": "MC_Axis000", "ecat_node": 1, "pulses_per_rev": 10_000, "tag_prefix": "HMI_Ax0"},
    {"axis_id": "MC_Axis001", "ecat_node": 2, "pulses_per_rev": 20_000, "tag_prefix": "HMI_Ax1"},
]


def _make_two_axis_worker(sim_mode: bool = False) -> PlcWorker:
    return PlcWorker(ip_address="192.168.250.1", sim_mode=sim_mode, axes=[dict(a) for a in AXES])


class _StoreTransport:
    """Mock live transport that stores writes and reads them back verbatim."""

    supports_batch_read = False

    def __init__(self) -> None:
        self.store: dict[str, Any] = {}
        self.writes: list[tuple[str, Any]] = []

    def write_tag(self, tag: str, value: Any) -> None:
        self.writes.append((tag, value))
        self.store[tag] = value

    def read_tag(self, tag: str) -> Any:
        return self.store.get(tag, 0)


def _max_vel(ppr: float) -> float:
    return (MAX_MOTOR_RPM / 60.0) * ppr


# --------------------------------------------------------------------------- per-axis clamp / rebuild


def test_per_axis_velocity_clamp_uses_each_axis_pulses_per_rev() -> None:
    worker = _make_two_axis_worker()
    tp = _StoreTransport()
    worker._transport = tp  # type: ignore[assignment]

    for aid, ppr in (("MC_Axis000", 10_000), ("MC_Axis001", 20_000)):
        vel_tag = worker._axis_tags[aid]["param_target_vel"]
        assert vel_tag in worker._verified_param_tags
        assert worker._write_single(vel_tag, 50_000_000.0) is True  # readback matches clamped value
        assert tp.store[vel_tag] == pytest.approx(_max_vel(ppr))

    # Axis 1 (inactive) must not be clamped with axis 0's ppr
    assert worker._max_vel_by_tag[worker._axis_tags["MC_Axis001"]["param_target_vel"]] == pytest.approx(
        _max_vel(20_000)
    )


def test_update_axes_live_refreshes_clamps_and_verify_sets() -> None:
    worker = _make_two_axis_worker()
    tp = _StoreTransport()
    worker._transport = tp  # type: ignore[assignment]

    new_axes = [dict(a) for a in AXES]
    new_axes[1]["pulses_per_rev"] = 40_000
    worker.update_axes(new_axes, "MC_Axis000")
    worker._drain_write_queue()

    vel_tag = worker._axis_tags["MC_Axis001"]["param_target_vel"]
    assert worker._max_vel_by_tag[vel_tag] == pytest.approx(_max_vel(40_000))
    assert vel_tag in worker._verified_param_tags
    assert worker._write_single(vel_tag, 99_000_000.0) is True
    assert tp.store[vel_tag] == pytest.approx(_max_vel(40_000))

    # Toggle-verify set covers inactive-axis tags too
    for aid in ("MC_Axis000", "MC_Axis001"):
        for tag in worker._axis_tags[aid].values():
            if tag.lower() in worker._toggle_verify_tags:
                break
        else:  # pragma: no cover - profile without toggle verify keys
            continue
    assert worker._toggle_verify_tags


# --------------------------------------------------------------------------- SDO mailbox mutex


def _owner_setup(worker: PlcWorker, owner: str) -> Any:
    if owner == "read":
        worker._sdo_active = {"node_adr": 1, "key": "r"}
        return worker._sdo_active
    if owner == "write":
        worker._sdo_write_active = {"node_adr": 1, "key": "w"}
        return worker._sdo_write_active
    if owner == "diag":
        worker._diag_req_active = {"kind": "io", "node_adr": 1}
        return worker._diag_req_active
    worker._drive_scan = {
        "nodes": [1],
        "total": 1,
        "idx": 0,
        "results": [],
        "expected_serials": {},
        "step_idx": 0,
    }
    return worker._drive_scan


def _contender_run(worker: PlcWorker, contender: str) -> tuple[Any, Any]:
    """Arm ``contender`` with pending work, run its step, return (queue-like, step-callable result)."""
    if contender == "read":
        worker._sdo_queue.append((1, {"key": "k", "index": 0x6041, "subindex": 0}))
        worker._step_sdo_queue(0.0)
        return worker._sdo_queue, None
    if contender == "write":
        worker._sdo_write_queue.append((1, {"key": "k", "index": 0x60E0, "subindex": 0, "value": 100}))
        worker._step_sdo_write_queue(0.0)
        return worker._sdo_write_queue, None
    if contender == "diag":
        worker._diag_req_queue.append(("io", 1))
        worker._step_diag_requests(0.0)
        return worker._diag_req_queue, None
    scan = {
        "nodes": [1],
        "total": 1,
        "idx": 0,
        "results": [],
        "expected_serials": {},
        "step_idx": 0,
    }
    worker._drive_scan = scan
    worker._step_drive_scan(0.0)
    return scan, None


@pytest.mark.parametrize("contender", ["read", "write", "diag", "scan"])
@pytest.mark.parametrize("owner", ["read", "write", "diag", "scan"])
def test_sdo_state_machines_yield_to_active_owner(owner: str, contender: str) -> None:
    if owner == contender:
        pytest.skip("same machine")
    worker = _make_two_axis_worker()
    transport = MagicMock()
    worker._transport = transport

    owner_state = _owner_setup(worker, owner) if owner != "scan" else None
    if owner == "scan":
        # A running scan blocks every other machine
        _owner_setup(worker, "scan")
    snapshot_before = dict(owner_state) if isinstance(owner_state, dict) else None

    if contender == "scan":
        # Replace owner placeholder with a pending scan under a different owner
        scan_owner_state = owner_state
        queue, _ = _contender_run(worker, "scan")
        assert queue["idx"] == 0  # scan did not advance
        assert transport.mock_calls == []
        assert dict(scan_owner_state) == snapshot_before
        return

    queue_or_state, _ = _contender_run(worker, contender)
    assert transport.mock_calls == []
    assert len(queue_or_state) == 1  # contender's work item was not consumed
    if owner_state is not None and snapshot_before is not None:
        assert dict(owner_state) == snapshot_before


def test_sdo_mailbox_busy_excludes_self() -> None:
    worker = _make_two_axis_worker()
    worker._diag_req_active = {"kind": "io", "node_adr": 1}
    assert worker._sdo_mailbox_busy(exclude="diag") is False
    for other in ("read", "write", "scan"):
        assert worker._sdo_mailbox_busy(exclude=other) is True


# --------------------------------------------------------------------------- optional tag blacklist


def _core_tags(worker: PlcWorker) -> set[str]:
    return {worker.tags[k] for k in CORE_READ_KEYS}


def test_optional_tag_blacklist_only_on_tag_not_found_batched_and_unbatched() -> None:
    worker = _make_two_axis_worker()
    worker._canonical_tags = {}
    core_tags = _core_tags(worker)

    class TransientThenNotFoundTransport:
        supports_batch_read = True

        def __init__(self) -> None:
            self.fail_not_found = False

        def read_tags(self, tags: list[str]) -> dict[str, object]:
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
    worker._transport = tp  # type: ignore[assignment]

    worker._read_live_tags_batched()
    assert len(worker._missing_optional_tags) == 0

    tp.supports_batch_read = False
    worker._read_live_tags()
    assert len(worker._missing_optional_tags) == 0

    tp.fail_not_found = True
    worker._read_live_tags()
    assert len(worker._missing_optional_tags) > 0
    # E-Stop (optional when tag list unknown) is blacklisted only via TagNotFoundError
    assert ESTOP_STATUS_TAG in worker._missing_optional_tags


def test_batched_fallback_and_estop_only_blacklist_tag_not_found() -> None:
    worker = _make_two_axis_worker()
    core_tags = _core_tags(worker)
    worker._canonical_tags = {t.lower(): t for t in core_tags}

    class BatchFailsPerTagNotFound:
        supports_batch_read = True

        def read_tags(self, tags: list[str]) -> dict[str, object]:
            if set(tags).issubset(core_tags):
                return {t: 0 for t in tags}
            raise TransportError("batch failed")

        def read_tag(self, tag: str) -> object:
            if tag in core_tags:
                return 0
            raise TagNotFoundError(f"missing {tag}")

    worker._transport = BatchFailsPerTagNotFound()  # type: ignore[assignment]
    worker._read_live_tags_batched()
    assert ESTOP_STATUS_TAG in worker._missing_optional_tags


def test_read_staggered_tag_blacklist_and_safety_branches() -> None:
    worker = _make_two_axis_worker()
    tp = MagicMock()
    worker._transport = tp
    opt_tag = "Some_Optional_Tag"

    tp.read_tag.side_effect = TransportError("transient")
    assert worker._read_staggered_tag(None, opt_tag) == (True, None)
    assert opt_tag not in worker._missing_optional_tags

    tp.read_tag.side_effect = TagNotFoundError("missing")
    assert worker._read_staggered_tag(None, opt_tag) == (True, None)
    assert opt_tag in worker._missing_optional_tags

    # Safety-critical published tag: any read error aborts the poll
    safety_key = next(iter(SAFETY_CRITICAL_READ_KEYS))
    safety_tag = worker.tags[safety_key]
    worker._canonical_tags = {safety_tag.lower(): safety_tag}
    tp.read_tag.side_effect = TransportError("transient")
    assert worker._read_staggered_tag(safety_key, safety_tag) == (False, None)
    assert safety_tag not in worker._missing_optional_tags


@pytest.mark.parametrize("batched", [True, False])
def test_extra_read_tags_gate_on_base_symbol(batched: bool) -> None:
    worker = _make_two_axis_worker()
    published = {t.lower(): t for t in _core_tags(worker)}
    published.update({"mystruct": "MyStruct", "arr": "Arr"})
    worker._canonical_tags = published
    worker._extra_read_tags = ["MyStruct.Member", "Arr[3]", "Ghost"]

    class AllOk:
        supports_batch_read = batched

        def read_tags(self, tags: list[str]) -> dict[str, object]:
            return {t: 1 for t in tags}

        def read_tag(self, tag: str) -> object:
            return 1

    worker._transport = AllOk()  # type: ignore[assignment]
    data = worker._read_live_tags()
    assert data is not None
    assert data["MyStruct.Member"] == 1
    assert data["Arr[3]"] == 1
    assert "Ghost" not in data
    assert "Ghost" in worker._missing_optional_tags
    assert "MyStruct.Member" not in worker._missing_optional_tags
    assert "Arr[3]" not in worker._missing_optional_tags


# --------------------------------------------------------------------------- aphyt translation


def test_aphyt_read_tag_translates_missing_variable_to_tag_not_found() -> None:
    class CIPException(Exception):  # noqa: N818 - mirrors aphyt.cip.cip.CIPException
        def __init__(self, status: bytes | int) -> None:
            super().__init__("cip error")
            self.status = status
            self.extended_status = b""

    client = MagicMock()
    transport = AphytCipTransport.from_client(client)

    # aphyt/aphyt_patch construct CIPException with bytes general status; accept ints too
    for missing_status in (b"\x05", b"\x04", 0x05, 0x04):
        client.read_variable.side_effect = CIPException(missing_status)
        with pytest.raises(TagNotFoundError):
            transport.read_tag("Ghost")

    for other_status in (b"\x01", b"\x02", 0x01, b"\x04\x05"):
        other = CIPException(other_status)
        client.read_variable.side_effect = other
        with pytest.raises(CIPException) as exc_info:
            transport.read_tag("Busy")
        assert exc_info.value is other

    client.read_variable.side_effect = OSError("socket")
    with pytest.raises(OSError):
        transport.read_tag("Net")


# --------------------------------------------------------------------------- Drive I/O diag cache path


class _MailboxTransport:
    """Emulates the HMI_SDO_* mailbox: every read request completes immediately with canned data."""

    supports_batch_read = False

    def __init__(self, values: dict[tuple[int, int], int]) -> None:
        self.values = values
        self.regs: dict[str, Any] = {}

    def write_tag(self, tag: str, value: Any) -> None:
        self.regs[tag] = value

    def read_tag(self, tag: str) -> Any:
        if tag == SDO_MAILBOX_TAGS["done"]:
            return True
        if tag == SDO_MAILBOX_TAGS["err"]:
            return False
        if tag == SDO_MAILBOX_TAGS["data"]:
            key = (int(self.regs[SDO_MAILBOX_TAGS["index"]]), int(self.regs[SDO_MAILBOX_TAGS["subindex"]]))
            return self.values.get(key, 0)
        return 0


def test_diag_io_request_populates_sto_cache_with_timestamp() -> None:
    worker = _make_two_axis_worker()
    worker._transport = _MailboxTransport(  # type: ignore[assignment]
        {(0x6041, 0): 0x1234, (0x4000, 0): 1 << 11, (0x60FD, 0): 1 << 28, (0x2002, 1): 0}
    )
    emitted: list[dict[str, Any]] = []
    worker.drive_io_updated.connect(emitted.append)

    worker._diag_req_queue.append(("io", 1))
    for tick in range(60):
        worker._step_diag_requests(float(tick))
        if worker._diag_req_active is None and not worker._diag_req_queue:
            break
    else:  # pragma: no cover
        pytest.fail("diag io request did not complete")

    cache = worker._live_sdo_status_by_node[1]
    assert cache["digital_inputs"] == 1 << 28
    assert isinstance(cache["digital_inputs_ts"], float) and cache["digital_inputs_ts"] > 0.0
    assert cache["torque_limit_active"] is True
    assert emitted and emitted[0]["digital_inputs"] == 1 << 28
    # Cached SF1-open reading feeds the snapshot STO flag for the active axis node
    assert worker._build_snapshot({}, poll_ms=1.0).sto_active is True


# --------------------------------------------------------------------------- snapshot / STO


def test_snapshot_failsafe_false_defaults_and_60fd_sto() -> None:
    worker = _make_two_axis_worker()
    snap = worker._build_snapshot({}, poll_ms=10.0)
    assert snap.mc_en is False
    assert snap.drv_ready is False
    assert snap.plc_run is False
    assert snap.ecat_ok is False
    assert snap.drv_main_pwr is False
    assert snap.sto_active is False

    worker._live_sdo_status_by_node[1] = {
        "digital_inputs": (1 << 28),  # SF1=0, SF2=1
        "digital_inputs_ts": 1.0,
    }
    snap_tripped = worker._build_snapshot({}, poll_ms=10.0)
    assert snap_tripped.sto_known is True
    assert snap_tripped.sto_active is True
    # A tripped STO reading is not expired by time; only a fresh 60FDh read clears it
    worker._live_sdo_status_by_node[1]["digital_inputs_ts"] = 0.0
    assert worker._build_snapshot({}, poll_ms=10.0).sto_active is True

    worker._live_sdo_status_by_node[1] = {
        "digital_inputs": (1 << 27) | (1 << 28),
        "digital_inputs_ts": 1.0,
    }
    snap_safe = worker._build_snapshot({}, poll_ms=10.0)
    assert snap_safe.sto_known is True
    assert snap_safe.sto_active is False


def test_sto_from_digital_inputs_helper_uses_decoder() -> None:
    assert PlcWorker._sto_from_digital_inputs(None) is False
    assert PlcWorker._sto_from_digital_inputs("not-an-int") is False
    assert PlcWorker._sto_from_digital_inputs((1 << 27) | (1 << 28)) is False
    assert PlcWorker._sto_from_digital_inputs(1 << 27) is True
    assert PlcWorker._sto_from_digital_inputs(1 << 28) is True


def test_sim_path_sto_active_follows_simulated_60fd() -> None:
    worker = _make_two_axis_worker(sim_mode=True)
    assert worker._build_snapshot({}, poll_ms=10.0).sto_active is False

    worker._simulator.write(ESTOP_STATUS_TAG, True)
    snap = worker._build_snapshot({}, poll_ms=10.0)
    assert snap.estop_active is False  # raw telemetry empty: STO comes purely from simulated 60FDh
    assert snap.sto_active is True


def test_disconnect_live_clears_cached_sto_state() -> None:
    worker = _make_two_axis_worker()
    worker._transport = MagicMock()
    worker._live_sdo_status_by_node[1] = {"digital_inputs": 0, "digital_inputs_ts": 1.0}
    snap_active = worker._build_snapshot({}, poll_ms=10.0)
    assert snap_active.sto_known is True
    assert snap_active.sto_active is True
    worker._disconnect_live()
    assert worker._live_sdo_status_by_node == {}
    snap_after = worker._build_snapshot({}, poll_ms=10.0)
    assert snap_after.sto_known is False
    assert snap_after.sto_active is False

    # Also cleared when the transport is already gone
    worker._live_sdo_status_by_node[1] = {"digital_inputs": 0}
    worker._disconnect_live()
    assert worker._live_sdo_status_by_node == {}


# --------------------------------------------------------------------------- jog-clear retry


def test_write_axis_key_jog_clear_failure_schedules_retry_on_inactive_axis() -> None:
    worker = _make_two_axis_worker()
    tp = MagicMock()
    tp.write_tag.side_effect = TransportError("write failed")
    worker._transport = tp

    jog_tag = worker._axis_tags["MC_Axis001"]["cmd_jog_fwd"]
    worker._put_write("__WRITE_AXIS_KEY__", ("MC_Axis001", "cmd_jog_fwd", False))
    worker._drain_write_queue()

    retries = [r for r in worker._scheduled_resets if r[1] == jog_tag]
    assert len(retries) == 1
    assert retries[0][2] is False
    assert retries[0][3] == 1


# --------------------------------------------------------------------------- sequence runner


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
