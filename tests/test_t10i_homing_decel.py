"""Deterministic tests for discrete-time homing deceleration ramp (T10i)."""

from __future__ import annotations

import pytest

from axis_manager import resolve_axis_tags
from motion_simulator import MotionSimulator, MultiAxisSimulator, ThreeServoSequenceSimulator
from tag_profiles import DEFAULT_TAG_PROFILE, TAG_PROFILES


def _enable_servo(sim: MotionSimulator, dt: float) -> None:
    sim.tags[sim.t["cmd_mc_en"]] = True
    sim.tags[sim.t["cmd_start_pg"]] = True
    sim.tags[sim.t["cmd_servo_on"]] = True
    sim.tags[sim.t["sts_drv_ready"]] = True
    sim.tags[sim.t["sts_servo_on"]] = True
    sim.tags[sim.t["sts_homed"]] = False
    sim.tags[sim.t["act_vel"]] = 0.0
    sim._prev_vel = 0.0
    sim.step(dt)


def _run_homing_and_assert_ramp(
    sim: MotionSimulator,
    *,
    start_pos: float,
    target_vel: float,
    accel: float,
    decel: float,
    dt: float,
    max_steps: int = 10000,
    initial_vel: float = 0.0,
) -> int:
    _enable_servo(sim, dt)
    sim.tags[sim.t["act_pos"]] = start_pos
    sim.tags[sim.t["act_vel"]] = initial_vel
    sim._prev_vel = initial_vel
    sim.tags[sim.t["param_target_vel"]] = target_vel
    sim.tags[sim.t["param_accel"]] = accel
    sim.tags[sim.t["param_decel"]] = decel
    sim.tags[sim.t["sts_homed"]] = False

    # Trigger rising edge on MC_Home
    sim.tags[sim.t["cmd_home"]] = True
    prev_vel = float(sim.tags[sim.t["act_vel"]])
    max_dv = max(accel, decel) * dt + 1e-6

    steps = 0
    for steps in range(1, max_steps + 1):
        sim.step(dt)
        pos = float(sim.tags[sim.t["act_pos"]])
        vel = float(sim.tags[sim.t["act_vel"]])
        homed = bool(sim.tags[sim.t["sts_homed"]])
        delta_vel = abs(vel - prev_vel)
        assert delta_vel <= max_dv, (
            f"step {steps}: |delta_vel|={delta_vel:.6f} exceeded max_dv={max_dv:.6f} "
            f"(prev_vel={prev_vel:.4f}, vel={vel:.4f}, pos={pos:.4f}, decel={decel}, dt={dt})"
        )
        if not homed:
            # Verify homing command clears after rising edge on step 1
            sim.tags[sim.t["cmd_home"]] = False
        else:
            break
        assert abs(pos) > 0.5 or not homed
        if abs(pos) > 0.5:
            assert homed is False
        prev_vel = vel

    assert bool(sim.tags[sim.t["sts_homed"]]) is True, f"did not home within {max_steps} steps"
    assert bool(sim.tags[sim.t["fb_hm_done"]]) is True
    assert bool(sim.tags[sim.t["fb_hm_busy"]]) is False
    assert float(sim.tags[sim.t["act_pos"]]) == 0.0
    assert float(sim.tags[sim.t["act_vel"]]) == 0.0
    return steps


@pytest.mark.parametrize(
    ("start_pos", "target_vel", "accel", "decel", "dt"),
    [
        (500.0, 2000.0, 3000.0, 1500.0, 0.01),
        (-500.0, 2000.0, 3000.0, 1500.0, 0.01),
        (1200.0, 3000.0, 4000.0, 800.0, 0.02),
        (250.0, 1000.0, 2000.0, 400.0, 0.05),
        (150.0, 800.0, 1000.0, 100.0, 0.005),
        # Small decel and long distance: stays unhomed while |position| > 0.5
        (4000.0, 1500.0, 1000.0, 200.0, 0.02),
    ],
)
def test_single_axis_homing_respects_discrete_decel_ramp(
    start_pos: float,
    target_vel: float,
    accel: float,
    decel: float,
    dt: float,
) -> None:
    sim = MotionSimulator(tags=TAG_PROFILES[DEFAULT_TAG_PROFILE])
    steps = _run_homing_and_assert_ramp(
        sim,
        start_pos=start_pos,
        target_vel=target_vel,
        accel=accel,
        decel=decel,
        dt=dt,
    )
    assert steps > 1


def test_homing_small_decel_long_distance_stays_unhomed_until_arrival() -> None:
    sim = MotionSimulator(tags=TAG_PROFILES[DEFAULT_TAG_PROFILE])
    dt = 0.02
    accel = 1000.0
    decel = 150.0
    _enable_servo(sim, dt)
    sim.tags[sim.t["act_pos"]] = 3000.0
    sim.tags[sim.t["param_target_vel"]] = 1200.0
    sim.tags[sim.t["param_accel"]] = accel
    sim.tags[sim.t["param_decel"]] = decel
    sim.tags[sim.t["cmd_home"]] = True

    saw_far_unhomed = False
    prev_vel = 0.0
    max_dv = max(accel, decel) * dt + 1e-6

    for _ in range(5000):
        sim.step(dt)
        sim.tags[sim.t["cmd_home"]] = False
        pos = float(sim.tags[sim.t["act_pos"]])
        vel = float(sim.tags[sim.t["act_vel"]])
        homed = bool(sim.tags[sim.t["sts_homed"]])
        assert abs(vel - prev_vel) <= max_dv
        if abs(pos) > 0.5:
            assert homed is False
            saw_far_unhomed = True
        prev_vel = vel
        if homed:
            break

    assert saw_far_unhomed is True
    assert bool(sim.tags[sim.t["sts_homed"]]) is True
    assert float(sim.tags[sim.t["act_pos"]]) == 0.0
    assert float(sim.tags[sim.t["act_vel"]]) == 0.0


def test_homing_fast_zero_crossing_overshoots_and_returns_without_snap() -> None:
    sim = MotionSimulator(tags=TAG_PROFILES[DEFAULT_TAG_PROFILE])
    dt = 0.02
    accel = 1000.0
    decel = 500.0
    _enable_servo(sim, dt)
    # Start near zero moving rapidly past zero (|vel| = 400 >> decel*dt = 10)
    sim.tags[sim.t["act_pos"]] = 2.0
    sim.tags[sim.t["act_vel"]] = -400.0
    sim._prev_vel = -400.0
    sim.tags[sim.t["param_target_vel"]] = 1000.0
    sim.tags[sim.t["param_accel"]] = accel
    sim.tags[sim.t["param_decel"]] = decel
    sim.tags[sim.t["cmd_home"]] = True

    prev_vel = -400.0
    max_dv = max(accel, decel) * dt + 1e-6
    saw_overshoot = False

    for _ in range(3000):
        sim.step(dt)
        sim.tags[sim.t["cmd_home"]] = False
        pos = float(sim.tags[sim.t["act_pos"]])
        vel = float(sim.tags[sim.t["act_vel"]])
        homed = bool(sim.tags[sim.t["sts_homed"]])
        assert abs(vel - prev_vel) <= max_dv
        if pos < -0.5:
            assert homed is False
            saw_overshoot = True
        prev_vel = vel
        if homed:
            break

    assert saw_overshoot is True
    assert bool(sim.tags[sim.t["sts_homed"]]) is True
    assert float(sim.tags[sim.t["act_pos"]]) == 0.0
    assert float(sim.tags[sim.t["act_vel"]]) == 0.0


def test_multi_axis_homing_respects_discrete_decel_ramp() -> None:
    base = TAG_PROFILES[DEFAULT_TAG_PROFILE]
    axes = {
        "MC_Axis000": resolve_axis_tags(base, ""),
        "MC_Axis001": resolve_axis_tags(base, "Ax1_"),
    }
    multi = MultiAxisSimulator(axes, active_axis_id="MC_Axis000")
    dt = 0.02
    accel = 2000.0
    decel = 600.0
    max_dv = max(accel, decel) * dt + 1e-6

    start_positions = {"MC_Axis000": 800.0, "MC_Axis001": -1200.0}
    prev_vels: dict[str, float] = {}
    for aid, sim in multi._sims.items():
        _enable_servo(sim, dt)
        sim.tags[sim.t["act_pos"]] = start_positions[aid]
        sim.tags[sim.t["param_target_vel"]] = 1500.0
        sim.tags[sim.t["param_accel"]] = accel
        sim.tags[sim.t["param_decel"]] = decel
        sim.tags[sim.t["cmd_home"]] = True
        prev_vels[aid] = 0.0

    for _ in range(5000):
        multi.step(dt)
        all_homed = True
        for aid, sim in multi._sims.items():
            sim.tags[sim.t["cmd_home"]] = False
            pos = float(sim.tags[sim.t["act_pos"]])
            vel = float(sim.tags[sim.t["act_vel"]])
            homed = bool(sim.tags[sim.t["sts_homed"]])
            assert abs(vel - prev_vels[aid]) <= max_dv
            if abs(pos) > 0.5:
                assert homed is False
            prev_vels[aid] = vel
            if not homed:
                all_homed = False
        if all_homed:
            break

    for aid, sim in multi._sims.items():
        assert bool(sim.tags[sim.t["sts_homed"]]) is True, f"{aid} did not home"
        assert float(sim.tags[sim.t["act_pos"]]) == 0.0
        assert float(sim.tags[sim.t["act_vel"]]) == 0.0


def test_three_servo_simulator_clears_cmd_home() -> None:
    base = TAG_PROFILES[DEFAULT_TAG_PROFILE]
    axes = {
        "MC_Axis000": resolve_axis_tags(base, ""),
        "MC_Axis001": resolve_axis_tags(base, "Ax1_"),
        "MC_Axis002": resolve_axis_tags(base, "Ax2_"),
    }
    sim = ThreeServoSequenceSimulator(axes, active_axis_id="MC_Axis000")
    for axis_sim in sim._sims.values():
        axis_sim.tags[axis_sim.t["cmd_home"]] = True
    sim.step(0.02)
    for axis_sim in sim._sims.values():
        assert axis_sim.tags[axis_sim.t["cmd_home"]] is False
