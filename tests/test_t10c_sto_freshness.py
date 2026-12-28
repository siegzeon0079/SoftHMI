"""Deterministic T10c tests for tri-state 60FDh/STO freshness, SDO failure tracking, and resets."""

from __future__ import annotations

import os
import time
from typing import Any
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel

from axis_manager import default_axis_config
from drive_diag_dialog import DriveDiagDialog
from i18n import t
from plc_worker import PlcWorker
from tag_profiles import SDO_MAILBOX_TAGS, STO_FRESHNESS_THRESHOLD_S, TelemetrySnapshot
from ui_smc2_drives import Smc2DrivesMixin
from ui_telemetry import TelemetryToolsMixin


@pytest.fixture(scope="module")
def qapp() -> Any:
    app = QApplication.instance()
    return app if app is not None else QApplication([])


def _make_worker(sim_mode: bool = False) -> PlcWorker:
    axes = [default_axis_config(0).to_dict(), default_axis_config(1).to_dict()]
    return PlcWorker(
        ip_address="192.168.250.1",
        tag_profile="Test Ladder (Section0)",
        sim_mode=sim_mode,
        axes=axes,
        active_axis_id="MC_Axis000",
    )


def _base_raw(worker: PlcWorker) -> dict[str, Any]:
    return {tag: 0 for tag in worker.tags.values()}


# --------------------------------------------------------------------------- 1. Tri-state TelemetrySnapshot


def test_snapshot_defaults_to_unknown_sto() -> None:
    snap = TelemetrySnapshot(
        timestamp=0.0,
        actual_pos=0.0,
        actual_vel=0.0,
        actual_torque=0.0,
        servo_on=False,
        homed=False,
        busy=False,
        axis_error=False,
        drive_fault=False,
        error_id=0,
        fault_message="",
        poll_ms=1.0,
    )
    assert snap.sto_known is False
    assert snap.sto_age_s is None
    assert snap.sto_active is False


def test_live_build_snapshot_tracks_sto_known_and_age() -> None:
    worker = _make_worker(sim_mode=False)
    raw = _base_raw(worker)

    # Unread 60FDh -> sto_known=False, sto_age_s=None, sto_active=False
    snap_unknown = worker._build_snapshot(raw, poll_ms=2.0)
    assert snap_unknown.sto_known is False
    assert snap_unknown.sto_age_s is None
    assert snap_unknown.sto_active is False

    # Cached fresh safe 60FDh (SF1=bit27, SF2=bit28 both set) -> sto_known=True, sto_active=False
    safe_din = (1 << 27) | (1 << 28)
    now = time.monotonic()
    worker._live_sdo_status_by_node[1] = {
        "digital_inputs": safe_din,
        "digital_inputs_ts": now - 2.0,
    }
    snap_safe = worker._build_snapshot(raw, poll_ms=2.0)
    assert snap_safe.sto_known is True
    assert snap_safe.sto_active is False
    assert snap_safe.sto_age_s is not None and 1.5 <= snap_safe.sto_age_s <= 10.0

    # Cached stale safe 60FDh -> sto_known=True, sto_age_s > STO_FRESHNESS_THRESHOLD_S
    worker._live_sdo_status_by_node[1]["digital_inputs_ts"] = now - (STO_FRESHNESS_THRESHOLD_S + 15.0)
    snap_stale = worker._build_snapshot(raw, poll_ms=2.0)
    assert snap_stale.sto_known is True
    assert snap_stale.sto_active is False
    assert snap_stale.sto_age_s is not None and snap_stale.sto_age_s > STO_FRESHNESS_THRESHOLD_S

    # Missing timestamp -> still unknown (not verified safe)
    worker._live_sdo_status_by_node[1] = {"digital_inputs": safe_din}
    snap_no_ts = worker._build_snapshot(raw, poll_ms=2.0)
    assert snap_no_ts.sto_known is False
    assert snap_no_ts.sto_age_s is None

    # Open SF1/SF2 -> sto_active=True
    worker._live_sdo_status_by_node[1] = {
        "digital_inputs": 0,
        "digital_inputs_ts": now,
    }
    snap_active = worker._build_snapshot(raw, poll_ms=2.0)
    assert snap_active.sto_known is True
    assert snap_active.sto_active is True


# --------------------------------------------------------------------------- 2. Per-probe SDO failure tracking


@pytest.mark.parametrize("failure_mode", ["data_exception", "sdo_error", "timeout"])
def test_step_diag_requests_records_probe_failures_without_silent_zero(failure_mode: str) -> None:
    worker = _make_worker(sim_mode=False)
    emitted: list[dict[str, Any]] = []
    worker.drive_io_updated.connect(emitted.append)

    prev_ts = time.monotonic() - 40.0
    prev_din = 0  # previously latched STO active
    worker._live_sdo_status_by_node[1] = {
        "digital_inputs": prev_din,
        "digital_inputs_ts": prev_ts,
    }

    class _FakeTransport:
        def write_tag(self, _tag: str, _val: Any) -> None:
            pass

        def read_tag(self, tag: str) -> Any:
            if tag == SDO_MAILBOX_TAGS["done"]:
                return failure_mode == "data_exception"
            if tag == SDO_MAILBOX_TAGS["err"]:
                return failure_mode == "sdo_error"
            if tag == SDO_MAILBOX_TAGS["data"]:
                raise RuntimeError("cip read failed")
            return False

    worker._transport = _FakeTransport()  # type: ignore[assignment]
    worker._diag_req_active = {
        "kind": "io",
        "node_adr": 1,
        "probes": [(0x6041, 0, "statusword"), (0x60FD, 0, "digital_inputs")],
        "step_idx": 0,
        "waiting": True,
        "deadline": 0.0 if failure_mode == "timeout" else 100.0,
        "data": {},
    }

    # Probe 0 fails
    worker._step_diag_requests(now=10.0)
    # Kick probe 1
    worker._step_diag_requests(now=10.1)
    if failure_mode == "timeout":
        worker._diag_req_active["deadline"] = 0.0
    # Probe 1 fails
    worker._step_diag_requests(now=10.2)
    # Emit completed payload
    worker._step_diag_requests(now=10.3)

    assert len(emitted) == 1
    payload = emitted[0]
    assert payload["statusword"] is None
    assert payload["digital_inputs"] is None
    assert "statusword" in payload["errors"]
    assert "digital_inputs" in payload["errors"]
    # Previously latched digital_inputs and timestamp must not be overwritten
    assert worker._live_sdo_status_by_node[1]["digital_inputs"] == prev_din
    assert worker._live_sdo_status_by_node[1]["digital_inputs_ts"] == prev_ts
    assert worker._live_sdo_status_by_node[1]["digital_inputs_error"] is not None


# --------------------------------------------------------------------------- 3. UI freshness & node filtering


class _DummyStoHost(TelemetryToolsMixin, Smc2DrivesMixin):
    def __init__(self, qapp: Any) -> None:
        del qapp
        self.lbl_g5_sto_pill = QLabel()
        self.lbl_g5_state_pill = QLabel()
        self._active_axis = {"axis_id": "MC_Axis000", "ecat_node": 2}
        self._drive_diag_dialog = None
        self._last_drive_sto_active = False

    def _get_active_axis_dict(self) -> dict[str, Any]:
        return self._active_axis


@pytest.mark.parametrize("lang", ["en", "es"])
def test_update_sto_pill_all_states(qapp: Any, lang: str) -> None:
    host = _DummyStoHost(qapp)

    # Unknown -> gray
    host._update_sto_pill(sto_active=False, sto_known=False, sto_age_s=None, lang=lang)
    assert host.lbl_g5_sto_pill.text() == t("g5.sto_unknown", lang=lang)
    assert "#94a3b8" in host.lbl_g5_sto_pill.styleSheet()

    # Fresh safe -> green
    host._update_sto_pill(sto_active=False, sto_known=True, sto_age_s=5.0, lang=lang)
    assert host.lbl_g5_sto_pill.text() == t("g5.sto_safe", lang=lang)
    assert "#10b981" in host.lbl_g5_sto_pill.styleSheet()

    # Stale safe -> amber (never green)
    host._update_sto_pill(sto_active=False, sto_known=True, sto_age_s=STO_FRESHNESS_THRESHOLD_S + 12.0, lang=lang)
    assert "42" in host.lbl_g5_sto_pill.text()
    assert "#f59e0b" in host.lbl_g5_sto_pill.styleSheet()
    assert "#10b981" not in host.lbl_g5_sto_pill.styleSheet()

    # Active -> red (even if stale/unknown)
    host._update_sto_pill(sto_active=True, sto_known=False, sto_age_s=99.0, lang=lang)
    assert host.lbl_g5_sto_pill.text() == t("g5.sto_active", lang=lang)
    assert "#ef4444" in host.lbl_g5_sto_pill.styleSheet()


def test_on_drive_io_updated_filters_by_active_node_and_handles_failed_probes(qapp: Any) -> None:
    host = _DummyStoHost(qapp)
    host._reset_drive_diag_indicators()
    assert host.lbl_g5_sto_pill.text() == t("g5.sto_unknown")
    assert host.lbl_g5_state_pill.text() == "CiA 402: --"

    # Mismatched node (node 1 while active is node 2) is ignored
    safe_din = (1 << 27) | (1 << 28)
    host._on_drive_io_updated({"node_adr": 1, "statusword": 0x0221, "digital_inputs": safe_din})
    assert host.lbl_g5_sto_pill.text() == t("g5.sto_unknown")
    assert host.lbl_g5_state_pill.text() == "CiA 402: --"

    # Matching node with STO active latches active
    host._on_drive_io_updated({"node_adr": 2, "statusword": 0x0221, "digital_inputs": 0})
    assert host.lbl_g5_sto_pill.text() == t("g5.sto_active")
    assert "CiA 402:" in host.lbl_g5_state_pill.text()

    # Failed 60FDh probe (digital_inputs=None) must NOT claim SAFE; stays latched ACTIVE
    host._on_drive_io_updated({"node_adr": 2, "statusword": None, "digital_inputs": None})
    assert host.lbl_g5_sto_pill.text() == t("g5.sto_active")
    assert host.lbl_g5_state_pill.text() == "CiA 402: --"

    # Reset clears both pills to neutral unknown
    host._reset_drive_diag_indicators()
    assert host.lbl_g5_sto_pill.text() == t("g5.sto_unknown")
    assert host.lbl_g5_state_pill.text() == "CiA 402: --"


def test_drive_diag_dialog_none_probes_and_reset(qapp: Any) -> None:
    dlg = DriveDiagDialog(node_adr=2)
    try:
        # Failed probe when unknown keeps neutral UNKNOWN
        dlg.update_drive_io({"statusword": None, "statusword1": None, "digital_inputs": None, "sysmac_error": None})
        assert dlg.lbl_state_machine.text() == "6041h: --"
        assert dlg.lbl_sw1_flags.text() == "4000h: --"
        assert dlg.lbl_sysmac_status.text() == "2002:01h: --"
        assert dlg._io_labels["STO"].text() == t("g5.sto_unknown")
        assert dlg._io_labels["POT"].text() == "POT: --"

        # Active STO latches through failed probe
        dlg.update_drive_io({"statusword": 0x0637, "statusword1": 0, "digital_inputs": 0, "sysmac_error": 0})
        assert dlg._io_labels["STO"].text() == t("g5.sto_active")
        dlg.update_drive_io({"statusword": None, "statusword1": None, "digital_inputs": None, "sysmac_error": None})
        assert dlg._io_labels["STO"].text() == t("g5.sto_active")

        # Reset returns everything to neutral unknown
        dlg.reset_indicators()
        assert dlg.lbl_state_machine.text() == "6041h: --"
        assert dlg._io_labels["STO"].text() == t("g5.sto_unknown")
        assert dlg._io_labels["POT"].text() == "POT: --"
    finally:
        dlg.close()


def test_select_axis_resets_drive_diag_indicators() -> None:
    from ui_axis import AxisControlMixin

    class _AxisHost(AxisControlMixin):
        def __init__(self) -> None:
            self._axes = [default_axis_config(0).to_dict(), default_axis_config(1).to_dict()]
            self._active_axis_id = "MC_Axis000"
            self._config: dict[str, Any] = {"axes": self._axes, "active_axis_id": "MC_Axis000"}
            self._seq_runner = MagicMock(is_running=False)
            self._time_buf: list[float] = []
            self._vel_buf: list[float] = []
            self._torque_buf: list[float] = []
            self._follow_err_buf: list[float] = []
            self._peak_vel_pls = 0.0
            self._peak_torque = 0.0
            self._peak_follow_err_pls = 0.0
            self._last_fault_active = False
            self._last_snapshot = None
            self._drive_params_dialog = None
            self._multi_axis_dialog = None
            self.worker = None
            self.reset_called = False

        def _get_axes_list(self) -> list[dict[str, Any]]:
            return self._axes

        def _abort_sequence(self, _reason: str) -> None:
            pass

        def _save_active_axis_from_ui(self) -> None:
            pass

        def _load_active_axis_into_ui(self) -> None:
            pass

        def _refresh_peak_stats_label(self) -> None:
            pass

        def _refresh_hw_topology_offline(self) -> None:
            pass

        def _append_alarm(self, _lvl: str, _src: str, _msg: str) -> None:
            pass

        def _reset_drive_diag_indicators(self) -> None:
            self.reset_called = True

    host = _AxisHost()
    assert host.select_axis("MC_Axis001", persist=False) is True
    assert host.reset_called is True
