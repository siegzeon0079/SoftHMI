from __future__ import annotations

import math

import pytest

from servo_plant import ServoAxisPlant, ServoPlantParameters, ServoPlantState


def _parameters(
    *,
    inertia: float = 0.01,
    viscous_friction: float = 0.0,
    max_torque: float = 10.0,
    max_speed: float = 100.0,
    time_step: float = 0.01,
) -> ServoPlantParameters:
    return ServoPlantParameters(
        equivalent_inertia_kg_m2=inertia,
        viscous_friction_nm_s_per_rad=viscous_friction,
        max_torque_nm=max_torque,
        max_speed_rad_s=max_speed,
        time_step_s=time_step,
    )


def test_constant_torque_matches_rotational_acceleration() -> None:
    plant = ServoAxisPlant(_parameters())

    state = plant.step(2.0)

    assert state.acceleration_rad_s2 == pytest.approx(200.0)
    assert state.speed_rad_s == pytest.approx(2.0)
    assert state.position_rad == pytest.approx(0.01)
    assert state.motor_torque_nm == pytest.approx(2.0)
    assert not state.torque_limited


def test_torque_and_speed_caps_are_reported() -> None:
    plant = ServoAxisPlant(_parameters(inertia=1.0, max_torque=2.0, max_speed=1.5, time_step=1.0))

    state = plant.step(10.0)

    assert state.motor_torque_nm == pytest.approx(2.0)
    assert state.speed_rad_s == pytest.approx(1.5)
    assert state.position_rad == pytest.approx(0.75)
    assert state.torque_limited
    assert state.speed_limited


def test_load_and_viscous_friction_can_balance_at_constant_speed() -> None:
    initial = ServoPlantState(speed_rad_s=4.0)
    plant = ServoAxisPlant(
        _parameters(inertia=0.2, viscous_friction=0.5, time_step=0.01),
        initial_state=initial,
    )

    state = plant.step(motor_torque_request_nm=3.0, external_load_torque_nm=1.0)

    assert state.speed_rad_s == pytest.approx(4.0)
    assert state.acceleration_rad_s2 == pytest.approx(0.0)
    assert state.position_rad == pytest.approx(0.04)


def test_identical_fixed_step_inputs_produce_identical_states() -> None:
    first = ServoAxisPlant(_parameters(inertia=0.2, viscous_friction=0.5))
    second = ServoAxisPlant(_parameters(inertia=0.2, viscous_friction=0.5))
    inputs = ((1.0, 0.0), (0.5, 0.1), (-0.25, 0.0), (0.0, 0.0))

    first_states = [first.step(torque, load) for torque, load in inputs]
    second_states = [second.step(torque, load) for torque, load in inputs]

    assert first_states == second_states


def test_smaller_fixed_steps_converge_toward_viscous_plant_solution() -> None:
    duration = 1.0
    inertia = 0.2
    friction = 0.5
    torque = 1.0
    steady_speed = torque / friction
    decay = math.exp(-(friction / inertia) * duration)
    exact_speed = steady_speed * (1.0 - decay)
    exact_position = steady_speed * duration - steady_speed * (inertia / friction) * (1.0 - decay)

    def simulate(time_step: float) -> ServoPlantState:
        plant = ServoAxisPlant(
            _parameters(
                inertia=inertia,
                viscous_friction=friction,
                max_torque=5.0,
                max_speed=100.0,
                time_step=time_step,
            )
        )
        for _ in range(round(duration / time_step)):
            state = plant.step(torque)
        return state

    coarse = simulate(0.02)
    fine = simulate(0.01)
    coarse_error = abs(coarse.speed_rad_s - exact_speed) + abs(coarse.position_rad - exact_position)
    fine_error = abs(fine.speed_rad_s - exact_speed) + abs(fine.position_rad - exact_position)

    assert fine_error < coarse_error


@pytest.mark.parametrize(
    "overrides",
    [
        {"inertia": 0.0},
        {"viscous_friction": -0.1},
        {"max_torque": 0.0},
        {"max_speed": math.inf},
        {"time_step": 0.0},
    ],
)
def test_invalid_parameters_are_rejected(overrides: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        _parameters(**overrides)


def test_non_finite_torque_request_is_rejected_without_advancing() -> None:
    plant = ServoAxisPlant(_parameters())

    with pytest.raises(ValueError, match="motor_torque_request_nm must be finite"):
        plant.step(math.nan)

    assert plant.state == ServoPlantState()
