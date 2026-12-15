"""Tests for simultaneous live multi-axis polling, per-axis FollowErr, G5 status parity, and all-axes commands."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from axis_manager import default_axis_config, resolve_axis_optional_tag, resolve_axis_tags
from native_cip import CIP_BOOL, CIP_LREAL, CIP_UDINT, CIP_UINT, CIP_WORD
from plc_transport import BACKEND_NATIVE_CIP
from plc_worker import PlcWorker
from tag_profiles import (
    CIA402_MODE_TAG,
    DEFAULT_TAG_PROFILE,
    ESTOP_STATUS_TAG,
    FOLLOW_ERR_TAG,
    G5_WARNING_TAG,
    TAG_PROFILES,
    TORQUE_LIMIT_TAG,
)
from tests.test_native_cip import MockNJ301CipServer


def _build_three_axis_mock_tags() -> tuple[list[dict[str, Any]], dict[str, tuple[int, Any]]]:
    axes = [
        default_axis_config(0).to_dict(),
        default_axis_config(1).to_dict(),
        default_axis_config(2).to_dict(),
    ]
    base_profile = TAG_PROFILES[DEFAULT_TAG_PROFILE]
    tags: dict[str, tuple[int, Any]] = {}
    for idx, ax in enumerate(axes):
        pfx = str(ax["tag_prefix"])
        tmap = resolve_axis_tags(base_profile, pfx)
        for key, plc_tag in tmap.items():
            if plc_tag in tags:
                continue
            if key.startswith("param_"):
                tags[plc_tag] = (CIP_LREAL, 100.0)
            elif key == "act_pos":
                tags[plc_tag] = (CIP_LREAL, float((idx + 1) * 1000.0))
            elif key == "act_vel":
                tags[plc_tag] = (CIP_LREAL, float((idx + 1) * 100.0))
            elif key == "act_torque":
                tags[plc_tag] = (CIP_LREAL, float((idx + 1) * 5.0))
            elif key == "sts_error_id":
                tags[plc_tag] = (CIP_WORD, 0)
            elif key == "heartbeat":
                tags[plc_tag] = (CIP_UDINT, 1)
            else:
                tags[plc_tag] = (CIP_BOOL, key in ("sts_drv_ready", "sts_ecat_ok", "sts_mc_ok", "sts_servo_on"))
        tags[resolve_axis_optional_tag(FOLLOW_ERR_TAG, pfx)] = (CIP_LREAL, float(idx + 0.5))

    tags[ESTOP_STATUS_TAG] = (CIP_BOOL, False)
    # Optional live G5 status tags on Axis 1 (Ax1_)
    tags[resolve_axis_optional_tag(G5_WARNING_TAG, "Ax1_")] = (CIP_UINT, 0xA1)
    tags[resolve_axis_optional_tag(CIA402_MODE_TAG, "Ax1_")] = (CIP_UINT, 9)
    tags[resolve_axis_optional_tag(TORQUE_LIMIT_TAG, "Ax1_")] = (CIP_BOOL, True)
    return axes, tags


def test_simultaneous_live_three_axis_polling_and_g5_status_parity() -> None:
    axes, mock_tags = _build_three_axis_mock_tags()
    with MockNJ301CipServer(mock_tags) as srv:
        worker = PlcWorker(
            f"127.0.0.1:{srv.port}",
            sim_mode=False,
            tag_profile=DEFAULT_TAG_PROFILE,
            axes=axes,
            active_axis_id="MC_Axis000",
            connection_backend=BACKEND_NATIVE_CIP,
        )
        assert worker._connect_live() is True

        raw = worker._read_live_tags()
        assert raw is not None
        snap = worker._build_snapshot(raw, 12.0)

        assert set(snap.all_axes_status.keys()) == {"MC_Axis000", "MC_Axis001", "MC_Axis002"}
        assert snap.all_axes_status["MC_Axis000"]["pos"] == pytest.approx(1000.0)
        assert snap.all_axes_status["MC_Axis001"]["pos"] == pytest.approx(2000.0)
        assert snap.all_axes_status["MC_Axis002"]["pos"] == pytest.approx(3000.0)
        assert snap.all_axes_status["MC_Axis001"]["servo_on"] is True
        assert snap.follow_err == pytest.approx(0.5)

        # SDO-cached fallback populates when live status tags are absent on Axis 0
        worker._live_sdo_status_by_node[1] = {
            "active_warning": 0xA2,
            "cia402_mode": 10,
            "torque_limit_active": True,
        }
        snap_cached = worker._build_snapshot(raw, 10.0)
        assert snap_cached.active_warning == 0xA2
        assert snap_cached.cia402_mode == 10
        assert snap_cached.torque_limit_active is True

        # Switch active axis to MC_Axis001 and verify per-axis FollowErr & live G5 tags
        worker._active_axis_id = "MC_Axis001"
        worker.tags = worker._axis_tags["MC_Axis001"]
        raw1 = worker._read_live_tags()
        assert raw1 is not None
        snap1 = worker._build_snapshot(raw1, 10.0)
        assert snap1.follow_err == pytest.approx(1.5)
        assert snap1.active_warning == 0xA1
        assert snap1.cia402_mode == 9
        assert snap1.torque_limit_active is True

        worker._disconnect_live()


def test_per_axis_and_all_axes_commands_live_and_sim() -> None:
    axes, mock_tags = _build_three_axis_mock_tags()

    # Live mode against MockNJ301CipServer
    with MockNJ301CipServer(mock_tags) as srv:
        worker = PlcWorker(
            f"127.0.0.1:{srv.port}",
            sim_mode=False,
            tag_profile=DEFAULT_TAG_PROFILE,
            axes=axes,
            active_axis_id="MC_Axis000",
            connection_backend=BACKEND_NATIVE_CIP,
        )
        assert worker._connect_live() is True

        worker.enqueue_write_for_axis("MC_Axis002", "cmd_servo_on", True)
        worker.enqueue_move_relative_for_axis("MC_Axis001", 2500.0, 1200.0, 400.0, 400.0, 0.0)
        worker._drain_write_queue()

        assert srv.tags["HMI_Ax2_Cmd_ServoOn"][1] is True
        assert srv.tags["HMI_Ax1_Param_TargetPos"][1] == pytest.approx(2500.0)
        assert srv.tags["HMI_Ax1_Cmd_MoveRel"][1] is True

        worker.stop_all_axes()
        worker._drain_write_queue()
        assert srv.tags["HMI_Cmd_Stop"][1] is True
        assert srv.tags["HMI_Ax1_Cmd_Stop"][1] is True
        assert srv.tags["HMI_Ax2_Cmd_Stop"][1] is True

        worker.servo_off_all_axes()
        worker._drain_write_queue()
        assert srv.tags["HMI_Cmd_ServoOn"][1] is False
        assert srv.tags["HMI_Ax1_Cmd_ServoOn"][1] is False
        assert srv.tags["HMI_Ax2_Cmd_ServoOn"][1] is False

        worker._disconnect_live()

    # Sim mode
    sim_worker = PlcWorker("127.0.0.1", sim_mode=True, axes=axes, active_axis_id="MC_Axis000")
    sim_worker.enqueue_write_for_axis("MC_Axis000", "cmd_servo_on", True)
    sim_worker.enqueue_write_for_axis("MC_Axis001", "cmd_servo_on", True)
    sim_worker.enqueue_write_for_axis("MC_Axis002", "cmd_servo_on", True)
    sim_worker._drain_write_queue()
    assert sim_worker._simulator is not None
    assert all(sim.tags[sim.t["cmd_servo_on"]] for sim in sim_worker._simulator._sims.values())

    sim_worker.servo_off_all_axes()
    sim_worker._drain_write_queue()
    assert not any(sim.tags[sim.t["cmd_servo_on"]] for sim in sim_worker._simulator._sims.values())
