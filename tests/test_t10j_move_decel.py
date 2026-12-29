"""Deterministic tests for discrete-time standard move deceleration ramp (T10j)."""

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
    sim.tags[sim.t["act_vel"]] = 0.0
    sim._prev_vel = 0.0
    sim.step(dt)


def _run_move_and_assert_ramp(
    sim: MotionSimulator,
    *,
    mode: str,
    start_pos: float,
    target_param: float,
    target_vel: float,
    accel: float,
    decel: float,
    dt: float,
    max_steps: int = 20000,
    initial_vel: float = 0.0,
) -> int:
    _enable_servo(sim, dt)
    sim.tags[sim.t["act_pos"]] = start_pos
    sim.tags[sim.t["act_vel"]] = initial_vel
    sim._prev_vel = initial_vel
    sim.tags[sim.t["param_target_pos"]] = target_param
    sim.tags[sim.t["param_target_vel"]] = target_vel
    sim.tags[sim.t["param_accel"]] = accel
    sim.tags[sim.t["param_decel"]] = decel

    cmd_key = "cmd_move_abs" if mode == "abs" else "cmd_move_rel"
    target_pos = target_param if mode == "abs" else start_pos + target_param

    sim.tags[sim.t[cmd_key]] = True
    prev_vel = float(sim.tags[sim.t["act_vel"]])
    max_dv = max(accel, decel) * dt + 1e-6

    steps = 0
    for steps in range(1, max_steps + 1):
        sim.step(dt)
        pos = float(sim.tags[sim.t["act_pos"]])
        vel = float(sim.tags[sim.t["act_vel"]])
        done = bool(sim.tags[sim.t["fb_mv_done"]])
        delta_vel = abs(vel - prev_vel)
        assert delta_vel <= max_dv, (
            f"{mode} step {steps}: |delta_vel|={delta_vel:.6f} exceeded max_dv={max_dv:.6f} "
            f"(prev_vel={prev_vel:.4f}, vel={vel:.4f}, pos={pos:.4f}, "
            f"target_pos={target_pos:.4f}, decel={decel}, dt={dt})"
        )
        if not done:
            sim.tags[sim.t[cmd_key]] = False
            if abs(pos - target_pos) > 0.5:
                assert done is False
        else:
            break
        prev_vel = vel

    assert bool(sim.tags[sim.t["fb_mv_done"]]) is True, f"{mode} did not finish within {max_steps} steps"
    assert bool(sim.tags[sim.t["fb_mv_busy"]]) is False
    assert float(sim.tags[sim.t["act_pos"]]) == pytest.approx(target_pos, abs=1e-2)
    assert float(sim.tags[sim.t["act_vel"]]) == 0.0
    return steps


@pytest.mark.parametrize("mode", ["abs", "rel"])
@pytest.mark.parametrize(
    ("start_pos", "target_param", "target_vel", "accel", "decel", "dt"),
    [
        # Positive direction, typical dt
        (0.0, 1000.0, 2000.0, 3000.0, 1500.0, 0.02),
        # Negative direction, typical dt
        (500.0, -1000.0, 2000.0, 3000.0, 1500.0, 0.02),
        # Fast dt = 0.01s (where continuous ramp snapped up to 39x)
        (0.0, 500.0, 2000.0, 3000.0, 1500.0, 0.01),
        # Coarse dt = 0.1s (where continuous ramp snapped up to 13x)
        (0.0, 1000.0, 2000.0, 3000.0, 1500.0, 0.1),
        # Coarse dt = 0.1s, negative direction
        (200.0, -1200.0, 2000.0, 2500.0, 1000.0, 0.1),
        # Small decel, long distance
        (0.0, 4000.0, 1500.0, 1000.0, 200.0, 0.02),
    ],
)
def test_single_axis_move_respects_discrete_decel_ramp(
    mode: str,
    start_pos: float,
    target_param: float,
    target_vel: float,
    accel: float,
    decel: float,
    dt: float,
) -> None:
    sim = MotionSimulator(tags=TAG_PROFILES[DEFAULT_TAG_PROFILE])
    steps = _run_move_and_assert_ramp(
        sim,
        mode=mode,
        start_pos=start_pos,
        target_param=target_param,
        target_vel=target_vel,
        accel=accel,
        decel=decel,
        dt=dt,
    )
    assert steps > 1


def test_move_small_decel_long_distance_stays_not_done_until_arrival() -> None:
    sim = MotionSimulator(tags=TAG_PROFILES[DEFAULT_TAG_PROFILE])
    dt = 0.02
    accel = 1000.0
    decel = 150.0
    target_pos = 3000.0
    _enable_servo(sim, dt)
    sim.tags[sim.t["act_pos"]] = 0.0
    sim.tags[sim.t["param_target_pos"]] = target_pos
    sim.tags[sim.t["param_target_vel"]] = 1200.0
    sim.tags[sim.t["param_accel"]] = accel
    sim.tags[sim.t["param_decel"]] = decel
    sim.tags[sim.t["cmd_move_abs"]] = True

    saw_far_not_done = False
    prev_vel = 0.0
    max_dv = max(accel, decel) * dt + 1e-6

    for _ in range(5000):
        sim.step(dt)
        sim.tags[sim.t["cmd_move_abs"]] = False
        pos = float(sim.tags[sim.t["act_pos"]])
        vel = float(sim.tags[sim.t["act_vel"]])
        done = bool(sim.tags[sim.t["fb_mv_done"]])
        assert abs(vel - prev_vel) <= max_dv
        if abs(pos - target_pos) > 0.5:
            assert done is False
            saw_far_not_done = True
        prev_vel = vel
        if done:
            break

    assert saw_far_not_done is True
    assert bool(sim.tags[sim.t["fb_mv_done"]]) is True
    assert float(sim.tags[sim.t["act_pos"]]) == pytest.approx(target_pos, abs=1e-2)
    assert float(sim.tags[sim.t["act_vel"]]) == 0.0


def test_move_high_speed_overshoot_returns_without_snap() -> None:
    sim = MotionSimulator(tags=TAG_PROFILES[DEFAULT_TAG_PROFILE])
    dt = 0.02
    accel = 1000.0
    decel = 500.0
    target_pos = 100.0
    _enable_servo(sim, dt)
    # Start just before target moving rapidly forward (|vel| = 400 >> decel*dt = 10)
    sim.tags[sim.t["act_pos"]] = 98.0
    sim.tags[sim.t["act_vel"]] = 400.0
    sim._prev_vel = 400.0
    sim.tags[sim.t["param_target_pos"]] = target_pos
    sim.tags[sim.t["param_target_vel"]] = 1000.0
    sim.tags[sim.t["param_accel"]] = accel
    sim.tags[sim.t["param_decel"]] = decel
    sim.tags[sim.t["cmd_move_abs"]] = True

    prev_vel = 400.0
    max_dv = max(accel, decel) * dt + 1e-6
    saw_overshoot = False

    for _ in range(3000):
        sim.step(dt)
        sim.tags[sim.t["cmd_move_abs"]] = False
        pos = float(sim.tags[sim.t["act_pos"]])
        vel = float(sim.tags[sim.t["act_vel"]])
        done = bool(sim.tags[sim.t["fb_mv_done"]])
        assert abs(vel - prev_vel) <= max_dv
        if pos > target_pos + 0.5:
            assert done is False
            saw_overshoot = True
        prev_vel = vel
        if done:
            break

    assert saw_overshoot is True
    assert bool(sim.tags[sim.t["fb_mv_done"]]) is True
    assert float(sim.tags[sim.t["act_pos"]]) == pytest.approx(target_pos, abs=1e-2)
    assert float(sim.tags[sim.t["act_vel"]]) == 0.0


def test_multi_axis_moves_respect_discrete_decel_ramp() -> None:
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

    configs = {
        "MC_Axis000": ("cmd_move_abs", 0.0, 800.0, 800.0),
        "MC_Axis001": ("cmd_move_rel", 200.0, -1000.0, -800.0),
    }
    prev_vels: dict[str, float] = {}
    for aid, sim in multi._sims.items():
        cmd_key, start_pos, target_param, _ = configs[aid]
        _enable_servo(sim, dt)
        sim.tags[sim.t["act_pos"]] = start_pos
        sim.tags[sim.t["param_target_pos"]] = target_param
        sim.tags[sim.t["param_target_vel"]] = 1500.0
        sim.tags[sim.t["param_accel"]] = accel
        sim.tags[sim.t["param_decel"]] = decel
        sim.tags[sim.t[cmd_key]] = True
        prev_vels[aid] = 0.0

    for _ in range(5000):
        multi.step(dt)
        all_done = True
        for aid, sim in multi._sims.items():
            cmd_key, _, _, target_pos = configs[aid]
            sim.tags[sim.t[cmd_key]] = False
            pos = float(sim.tags[sim.t["act_pos"]])
            vel = float(sim.tags[sim.t["act_vel"]])
            done = bool(sim.tags[sim.t["fb_mv_done"]])
            assert abs(vel - prev_vels[aid]) <= max_dv
            if abs(pos - target_pos) > 0.5:
                assert done is False
            prev_vels[aid] = vel
            if not done:
                all_done = False
        if all_done:
            break

    for aid, sim in multi._sims.items():
        _, _, _, target_pos = configs[aid]
        assert bool(sim.tags[sim.t["fb_mv_done"]]) is True, f"{aid} did not finish move"
        assert float(sim.tags[sim.t["act_pos"]]) == pytest.approx(target_pos, abs=1e-2)
        assert float(sim.tags[sim.t["act_vel"]]) == 0.0


def test_stop_estop_and_servo_off_brake_harder_than_move_decel() -> None:
    dt = 0.02
    decel = 300.0
    for fault_mode in ("stop", "estop", "servo_off"):
        sim = MotionSimulator(tags=TAG_PROFILES[DEFAULT_TAG_PROFILE])
        _enable_servo(sim, dt)
        sim.tags[sim.t["act_vel"]] = 1000.0
        sim._prev_vel = 1000.0
        sim.tags[sim.t["param_accel"]] = 1000.0
        sim.tags[sim.t["param_decel"]] = decel

        if fault_mode == "stop":
            sim.tags[sim.t["cmd_stop"]] = True
        elif fault_mode == "estop":
            sim.set_estop(True)
        else:
            sim.tags[sim.t["cmd_start_pg"]] = False
            sim.tags[sim.t["cmd_servo_on"]] = False

        sim.step(dt)
        new_vel = float(sim.tags[sim.t["act_vel"]])
        delta_vel = abs(new_vel - 1000.0)
        assert delta_vel > decel * dt, f"{fault_mode} should brake harder than param_decel * dt"


def test_three_servo_simulator_clears_move_commands() -> None:
    base = TAG_PROFILES[DEFAULT_TAG_PROFILE]
    axes = {
        "MC_Axis000": resolve_axis_tags(base, ""),
        "MC_Axis001": resolve_axis_tags(base, "Ax1_"),
        "MC_Axis002": resolve_axis_tags(base, "Ax2_"),
    }
    sim = ThreeServoSequenceSimulator(axes, active_axis_id="MC_Axis000")
    for axis_sim in sim._sims.values():
        axis_sim.tags[axis_sim.t["cmd_move_abs"]] = True
        axis_sim.tags[axis_sim.t["cmd_move_rel"]] = True
    sim.step(0.02)
    for axis_sim in sim._sims.values():
        assert axis_sim.tags[axis_sim.t["cmd_move_abs"]] is False
        assert axis_sim.tags[axis_sim.t["cmd_move_rel"]] is False
