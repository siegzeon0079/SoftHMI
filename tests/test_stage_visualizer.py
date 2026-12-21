"""Unit and GUI tests for Phase 15.3 3-axis stage & trajectory visualizer."""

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
from multi_axis_dialog import MultiAxisOverviewDialog
from sequence_runner import DEMO_RECIPE_KEYS, get_builtin_demo_recipes
from stage_visualizer import (
    VIEW_ISO_3D,
    VIEW_SIDE_XZ,
    VIEW_TOP_XY,
    TrajectoryBuffer,
    compute_viewport_bounds,
    extract_sequence_waypoints,
    extract_xyz_from_snapshot,
    format_distance_pls,
    nice_scale_step,
    project_point_3d,
)
from stage_visualizer_dialog import StageVisualizerDialog
from tag_profiles import TelemetrySnapshot


def _make_snap(pos_x: float, pos_y: float, pos_z: float) -> TelemetrySnapshot:
    return TelemetrySnapshot(
        timestamp=0.0,
        actual_pos=pos_x,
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
        axis_id="MC_Axis000",
        all_axes_status={
            "MC_Axis000": {"pos": pos_x},
            "MC_Axis001": {"pos": pos_y},
            "MC_Axis002": {"pos": pos_z},
        },
    )


def test_stage_projection_buffer_and_waypoints() -> None:
    assert project_point_3d(100.0, 200.0, 300.0, VIEW_TOP_XY) == (100.0, 200.0)
    assert project_point_3d(100.0, 200.0, 300.0, VIEW_SIDE_XZ) == (100.0, 300.0)
    iso_x, iso_y = project_point_3d(100.0, 0.0, 300.0, VIEW_ISO_3D)
    assert iso_x > 80.0 and iso_y == 250.0

    buf = TrajectoryBuffer(maxlen=4)
    assert buf.append(0.0, 0.0, 0.0) is True
    assert buf.append(0.0, 0.0, 0.0) is False  # deduplicated
    for i in range(1, 6):
        assert buf.append(float(i * 10), float(i * 20), float(i * 5)) is True
    assert len(buf) == 4
    assert buf.latest() == (50.0, 100.0, 25.0)
    buf.clear()
    assert len(buf) == 0

    snap = _make_snap(1200.0, -3400.0, 560.0)
    assert extract_xyz_from_snapshot(snap, ["MC_Axis000", "MC_Axis001", "MC_Axis002"]) == (1200.0, -3400.0, 560.0)

    wps = extract_sequence_waypoints(
        [
            {"step_type": "MoveRelative", "axis_id": "MC_Axis000", "distance_pls": 5000.0},
            {"step_type": "MoveRelative", "axis_id": "MC_Axis001", "distance_pls": 2500.0},
            {"step_type": "Home", "axis_id": "MC_Axis000"},
        ],
        ["MC_Axis000", "MC_Axis001", "MC_Axis002"],
    )
    assert wps == [
        (0.0, 0.0, 0.0),
        (5000.0, 0.0, 0.0),
        (5000.0, 2500.0, 0.0),
        (0.0, 2500.0, 0.0),
    ]

    assert nice_scale_step(0.4) == 1.0
    assert nice_scale_step(18_000.0) == 20_000.0
    assert nice_scale_step(420_000.0) == 500_000.0
    assert format_distance_pls(500.0) == "500 pls"
    assert format_distance_pls(20_000.0) == "20k pls"
    assert format_distance_pls(1_500_000.0) == "1.5M pls"

    limits = (5_000_000.0, 5_000_000.0, 5_000_000.0)
    trail = [(0.0, 0.0, 0.0), (1_000_000.0, 500_000.0, 0.0)]
    for v in (VIEW_TOP_XY, VIEW_ISO_3D):
        fx0, fx1, fy0, fy1 = compute_viewport_bounds(
            trail, [], trail[-1], limits, v, auto_fit=True
        )
        lx0, lx1, ly0, ly1 = compute_viewport_bounds(
            trail, [], trail[-1], limits, v, auto_fit=False
        )
        assert (fx1 - fx0) < 2_000_000.0
        assert (fy1 - fy0) < 2_000_000.0
        assert (lx1 - lx0) >= 10_000_000.0
        assert (ly1 - ly0) >= 10_000_000.0

    ix0, ix1, iy0, iy1 = compute_viewport_bounds(
        [(0.0, 0.0, 0.0)], [], (0.0, 0.0, 0.0), limits, VIEW_ISO_3D, auto_fit=True
    )
    assert (ix1 - ix0) > 1000.0 and (iy1 - iy0) > 1000.0


def test_stage_visualizer_dialog_multi_axis_hook_and_spec(qapp: Any) -> None:
    axes = [default_axis_config(0).to_dict(), default_axis_config(1).to_dict(), default_axis_config(2).to_dict()]
    dlg = StageVisualizerDialog(axes)
    dlg.resize(720, 540)
    dlg.show()

    for pos_x, pos_y, pos_z in ((0.0, 0.0, 0.0), (50_000.0, 25_000.0, 10_000.0), (120_000.0, 80_000.0, 30_000.0)):
        dlg.update_snapshot(_make_snap(pos_x, pos_y, pos_z))

    assert dlg.chk_auto_fit.isChecked() is True
    for view in (VIEW_TOP_XY, VIEW_SIDE_XZ, VIEW_ISO_3D):
        dlg.set_view_mode(view)
        qapp.processEvents()
        assert not dlg.canvas.grab().isNull()

    dlg.chk_auto_fit.setChecked(False)
    qapp.processEvents()
    assert not dlg.canvas.grab().isNull()
    dlg.chk_auto_fit.setChecked(True)
    qapp.processEvents()

    assert "120,000.0" in dlg.lbl_coords.text()
    dlg.clear_trail()
    assert len(dlg._buffer) == 0
    dlg.close()

    ov = MultiAxisOverviewDialog(axes, "MC_Axis000", connected=True)
    assert ov.btn_stage_view.isVisibleTo(ov) is True
    ov.close()

    spec_text = (ROOT_DIR / "scripts" / "SoftHMI.spec").read_text(encoding="utf-8")
    assert '"stage_visualizer"' in spec_text
    assert '"stage_visualizer_dialog"' in spec_text


def test_builtin_demo_recipes_and_stage_waypoint_sync(qapp: Any, tmp_path: Path) -> None:
    recipes = get_builtin_demo_recipes(["MC_Axis000", "MC_Axis001", "MC_Axis002"])
    assert set(recipes.keys()) == set(DEMO_RECIPE_KEYS)
    for key in DEMO_RECIPE_KEYS:
        steps = recipes[key]
        assert len(steps) >= 5
        assert all(s.velocity_pls <= 500_000.0 for s in steps)

    pp_steps = [s.to_dict() for s in recipes["pick_place_3axis"]]
    used_axes = {s["axis_id"] for s in pp_steps if s["axis_id"]}
    assert used_axes == {"MC_Axis000", "MC_Axis001", "MC_Axis002"}
    wps = extract_sequence_waypoints(pp_steps, ["MC_Axis000", "MC_Axis001", "MC_Axis002"])
    assert any(x != 0.0 and y != 0.0 and z != 0.0 for x, y, z in wps)

    from main import SoftHMIController

    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.window.resize(1024, 720)
        ctrl.window.tab_main.setCurrentIndex(4)
        ctrl.show()
        qapp.processEvents()

        ctrl.load_demo_recipe("pick_place_3axis")
        assert ctrl.tbl_sequence.rowCount() == len(pp_steps)
        ctrl._on_stage_view_clicked()
        assert ctrl._stage_visualizer_dialog is not None
        assert len(ctrl._stage_visualizer_dialog._waypoints) >= 5

        ctrl.load_demo_recipe("indexing_1axis")
        assert len(ctrl._stage_visualizer_dialog._waypoints) == 5

        ctrl.set_user_role("operator", persist=False)
        assert ctrl.btn_seq_demo.isEnabled() is False
        ctrl.set_user_role("engineer", persist=False)
        assert ctrl.btn_seq_demo.isEnabled() is True

        for lang in ("es", "en"):
            ctrl.apply_language(lang, persist=False)
            qapp.processEvents()
            assert ctrl.btn_seq_demo.menu() is not None
            assert len(ctrl.btn_seq_demo.menu().actions()) == 3
            for w in (
                ctrl.btn_seq_run,
                ctrl.btn_seq_stop,
                ctrl.chk_seq_loop,
                ctrl.btn_seq_save,
                ctrl.btn_seq_load,
                ctrl.btn_seq_demo,
            ):
                assert w.width() > 0 and w.x() + w.width() <= ctrl.window.width()
    finally:
        ctrl.shutdown()
