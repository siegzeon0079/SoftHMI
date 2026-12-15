"""Tests for dynamic MultiAxisOverviewDialog, global stop bar, multi-axis sequences, and 1024x720 clearance."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from axis_manager import default_axis_config
from main import SoftHMIController
from multi_axis_dialog import MultiAxisOverviewDialog
from sequence_runner import SequenceRunner, SequenceStep
from tag_profiles import TelemetrySnapshot


def _make_three_axes() -> list[dict[str, Any]]:
    return [
        default_axis_config(0).to_dict(),
        default_axis_config(1).to_dict(),
        default_axis_config(2).to_dict(),
    ]


def _make_snap(all_axes_status: dict[str, dict[str, Any]], *, servo_on: bool = True) -> TelemetrySnapshot:
    return TelemetrySnapshot(
        timestamp=0.0,
        actual_pos=0.0,
        actual_vel=0.0,
        actual_torque=0.0,
        servo_on=servo_on,
        homed=False,
        busy=False,
        axis_error=False,
        drive_fault=False,
        error_id=0,
        fault_message="",
        poll_ms=10.0,
        all_axes_status=all_axes_status,
    )


def test_multi_axis_overview_dialog_dynamic_cards_and_signals(qapp: Any) -> None:
    axes = _make_three_axes()
    dlg = MultiAxisOverviewDialog(axes, "MC_Axis000", connected=True)
    assert len(dlg._cards) == 3

    snap = _make_snap(
        {
            "MC_Axis000": {"pos": 1000.0, "vel": 5000.0, "torque": 12.0, "servo_on": True, "homed": True, "busy": False, "fault": False, "error_id": 0},
            "MC_Axis001": {"pos": -2500.0, "vel": 10000.0, "torque": 25.5, "servo_on": True, "homed": False, "busy": True, "fault": False, "error_id": 0},
            "MC_Axis002": {"pos": 0.0, "vel": 0.0, "torque": 0.0, "servo_on": False, "homed": False, "busy": False, "fault": True, "error_id": 0x5420},
        }
    )
    dlg.update_snapshot(snap)
    assert "SERVO ON" in dlg._cards["MC_Axis000"]["lbl_state"].text()
    assert "MOVING" in dlg._cards["MC_Axis001"]["lbl_state"].text()
    assert "0x5420" in dlg._cards["MC_Axis002"]["lbl_state"].text()

    events: list[tuple[str, Any]] = []
    dlg.stop_all_requested.connect(lambda: events.append(("stop_all", None)))
    dlg.servo_off_all_requested.connect(lambda: events.append(("servo_off_all", None)))
    dlg.axis_home_requested.connect(lambda aid: events.append(("home", aid)))
    dlg.axis_select_requested.connect(lambda aid: events.append(("select", aid)))

    dlg.btn_stop_all.click()
    dlg.btn_servo_off_all.click()
    dlg._cards["MC_Axis001"]["btn_home"].click()
    dlg._cards["MC_Axis002"]["btn_select"].click()
    assert events == [
        ("stop_all", None),
        ("servo_off_all", None),
        ("home", "MC_Axis001"),
        ("select", "MC_Axis002"),
    ]

    # Dynamically rebuild when a 4th axis is added
    axes.append(default_axis_config(3).to_dict())
    dlg.set_axes(axes, "MC_Axis002")
    assert len(dlg._cards) == 4
    dlg.close()


def test_sequence_runner_multi_axis_recipe_round_trip() -> None:
    steps = [
        SequenceStep("Home", axis_id="MC_Axis000", note="Home Ax0"),
        SequenceStep("MoveRelative", distance_pls=1000.0, velocity_pls=5000.0, axis_id="MC_Axis001", note="Move Ax1"),
        SequenceStep("MoveRelative", distance_pls=-500.0, velocity_pls=5000.0, axis_id="MC_Axis002", note="Move Ax2"),
    ]
    rt = SequenceStep.from_dict(steps[1].to_dict())
    assert rt.axis_id == "MC_Axis001"
    # Backwards compatibility when axis_id is omitted
    assert SequenceStep.from_dict({"step_type": "Home"}).axis_id == ""

    runner = SequenceRunner()
    runner.start(steps, loop=False, now=0.0)

    def _snap(ax_busy: dict[str, bool], ax_pos: dict[str, float], ax_homed: dict[str, bool]) -> TelemetrySnapshot:
        return _make_snap(
            {
                aid: {
                    "pos": ax_pos.get(aid, 0.0),
                    "vel": 0.0,
                    "torque": 0.0,
                    "servo_on": True,
                    "homed": ax_homed.get(aid, False),
                    "busy": ax_busy.get(aid, False),
                    "fault": False,
                    "error_id": 0,
                }
                for aid in ("MC_Axis000", "MC_Axis001", "MC_Axis002")
            }
        )

    cmd0 = runner.tick(_snap({}, {}, {}), now=0.1)
    assert cmd0 == {"action": "home", "axis_id": "MC_Axis000"}
    runner.tick(_snap({"MC_Axis000": True}, {}, {}), now=0.2)
    runner.tick(_snap({"MC_Axis000": False}, {}, {"MC_Axis000": True}), now=0.3)

    # Step 2 dispatches MoveRelative to MC_Axis001 without switching active axis
    cmd1 = runner.tick(_snap({}, {}, {"MC_Axis000": True}), now=0.4)
    assert cmd1 is not None and cmd1["action"] == "move_rel" and cmd1["axis_id"] == "MC_Axis001"
    runner.tick(_snap({"MC_Axis001": True}, {}, {"MC_Axis000": True}), now=0.5)
    runner.tick(_snap({"MC_Axis001": False}, {"MC_Axis001": 1000.0}, {"MC_Axis000": True}), now=0.6)

    # Step 3 dispatches MoveRelative to MC_Axis002
    cmd2 = runner.tick(_snap({}, {"MC_Axis001": 1000.0}, {"MC_Axis000": True}), now=0.7)
    assert cmd2 is not None and cmd2["action"] == "move_rel" and cmd2["axis_id"] == "MC_Axis002"
    runner.tick(_snap({"MC_Axis002": True}, {"MC_Axis001": 1000.0}, {"MC_Axis000": True}), now=0.8)
    runner.tick(_snap({"MC_Axis002": False}, {"MC_Axis001": 1000.0, "MC_Axis002": -500.0}, {"MC_Axis000": True}), now=0.9)
    assert runner.state == "COMPLETED"


def test_three_axis_bar_visibility_and_1024x720_clearance(qapp: Any, tmp_path: Path) -> None:
    cfg_path = tmp_path / "softhmi_config.json"
    ctrl = SoftHMIController(config_path=cfg_path, save_on_exit=False)
    try:
        ctrl.window.resize(1024, 720)
        ctrl.window.show()
        qapp.processEvents()

        # Single axis: overview & stop-all buttons stay hidden
        assert ctrl.btn_axis_overview.isVisible() is False
        assert ctrl.btn_stop_all_axes.isVisible() is False

        # 3 axes in EN and ES at 1024x720: visible and cleanly inside frame_axis_bar
        ctrl.apply_axes_config(_make_three_axes(), persist=False)
        for lang in ("en", "es"):
            ctrl.apply_language(lang, persist=False)
            qapp.processEvents()
            assert ctrl.btn_axis_overview.isVisible() is True
            assert ctrl.btn_stop_all_axes.isVisible() is True
            bar_rect = ctrl.frame_axis_bar.rect()
            for w in (ctrl.cbo_active_axis, ctrl.btn_axis_overview, ctrl.btn_stop_all_axes, ctrl.btn_manage_axes):
                g = w.geometry()
                assert g.width() > 0 and g.height() > 0
                assert g.right() <= bar_rect.right() + 1
    finally:
        ctrl.apply_language("en", persist=False)
        ctrl.shutdown()
        ctrl.window.close()


def test_multi_axis_trend_overlay_curves_and_alignment(qapp: Any, tmp_path: Path) -> None:
    cfg_path = tmp_path / "softhmi_config.json"
    ctrl = SoftHMIController(config_path=cfg_path, save_on_exit=False)
    try:
        ctrl.window.resize(1024, 720)
        ctrl.window.show()
        qapp.processEvents()

        from PySide6.QtWidgets import QTabWidget

        tab_main = ctrl.window.findChild(QTabWidget, "tab_main")
        if tab_main is not None:
            tab_main.setCurrentIndex(1)
            qapp.processEvents()

        # Hidden for single axis
        assert ctrl.chk_show_all_axes_trend.isVisible() is False

        # Visible for 3 axes
        ctrl.apply_axes_config(_make_three_axes(), persist=False)
        qapp.processEvents()
        assert ctrl.chk_show_all_axes_trend.isVisible() is True
        assert set(ctrl._axis_vel_curves.keys()) == {"MC_Axis001", "MC_Axis002"}

        ctrl.chk_show_all_axes_trend.setChecked(True)
        qapp.processEvents()
        assert ctrl._axis_vel_curves["MC_Axis001"].isVisible() is True
        assert ctrl._axis_vel_curves["MC_Axis002"].isVisible() is True

        for step_idx in range(5):
            snap = TelemetrySnapshot(
                timestamp=float(step_idx + 1),
                actual_pos=float(step_idx * 100.0),
                actual_vel=1000.0,
                actual_torque=10.0,
                servo_on=True,
                homed=True,
                busy=True,
                axis_error=False,
                drive_fault=False,
                error_id=0,
                fault_message="",
                poll_ms=10.0,
                all_axes_status={
                    "MC_Axis000": {"pos": 0.0, "vel": 1000.0, "torque": 10.0, "servo_on": True, "homed": True, "busy": True, "fault": False, "error_id": 0},
                    "MC_Axis001": {"pos": 0.0, "vel": 2500.0 + step_idx, "torque": 12.0, "servo_on": True, "homed": True, "busy": True, "fault": False, "error_id": 0},
                    "MC_Axis002": {"pos": 0.0, "vel": -1500.0, "torque": 8.0, "servo_on": True, "homed": True, "busy": True, "fault": False, "error_id": 0},
                },
            )
            ctrl._on_telemetry_updated(snap)

        assert len(ctrl._time_buf) == 5
        assert len(ctrl._axis_vel_bufs["MC_Axis001"]) == 5
        assert len(ctrl._axis_vel_bufs["MC_Axis002"]) == 5

        # Switch active axis to MC_Axis001 -> curves update to MC_Axis000 & MC_Axis002 cleanly
        ctrl.select_axis("MC_Axis001", persist=False)
        qapp.processEvents()
        assert set(ctrl._axis_vel_curves.keys()) == {"MC_Axis000", "MC_Axis002"}
        assert len(ctrl._axis_vel_bufs["MC_Axis002"]) == 0
    finally:
        ctrl.apply_language("en", persist=False)
        ctrl.shutdown()
        ctrl.window.close()
