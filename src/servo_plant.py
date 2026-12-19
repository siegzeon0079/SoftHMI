"""Deterministic, torque-driven mechanical plant for one servo axis."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class ServoPlantParameters:
    """Required SI parameters; torque and speed caps are explicit drive abstractions."""

    equivalent_inertia_kg_m2: float
    viscous_friction_nm_s_per_rad: float
    max_torque_nm: float
    max_speed_rad_s: float
    time_step_s: float

    def __post_init__(self) -> None:
        positive_values = (
            ("equivalent_inertia_kg_m2", self.equivalent_inertia_kg_m2),
            ("max_torque_nm", self.max_torque_nm),
            ("max_speed_rad_s", self.max_speed_rad_s),
            ("time_step_s", self.time_step_s),
        )
        for name, value in positive_values:
            if not math.isfinite(value) or value <= 0.0:
                raise ValueError(f"{name} must be finite and greater than zero")
        if (
            not math.isfinite(self.viscous_friction_nm_s_per_rad)
            or self.viscous_friction_nm_s_per_rad < 0.0
        ):
            raise ValueError("viscous_friction_nm_s_per_rad must be finite and non-negative")


@dataclass(frozen=True)
class ServoPlantState:
    position_rad: float = 0.0
    speed_rad_s: float = 0.0
    acceleration_rad_s2: float = 0.0
    motor_torque_nm: float = 0.0
    external_load_torque_nm: float = 0.0
    torque_limited: bool = False
    speed_limited: bool = False


class ServoAxisPlant:
    """Advance a single motor shaft under torque, external load, and viscous friction.

    Positive external load torque opposes positive shaft rotation. The model does
    not simulate motor electrical dynamics or the G5 drive's control loops.
    """

    def __init__(
        self,
        parameters: ServoPlantParameters,
        initial_state: ServoPlantState | None = None,
    ) -> None:
        self._parameters = parameters
        self._state = initial_state if initial_state is not None else ServoPlantState()
        if abs(self._state.speed_rad_s) > parameters.max_speed_rad_s:
            raise ValueError("initial speed exceeds max_speed_rad_s")
        self._validate_state(self._state)

    @property
    def state(self) -> ServoPlantState:
        return self._state

    def step(
        self,
        motor_torque_request_nm: float,
        external_load_torque_nm: float = 0.0,
    ) -> ServoPlantState:
        """Advance exactly one configured fixed step and return the new state."""
        self._require_finite("motor_torque_request_nm", motor_torque_request_nm)
        self._require_finite("external_load_torque_nm", external_load_torque_nm)

        params = self._parameters
        applied_torque = max(
            -params.max_torque_nm,
            min(float(motor_torque_request_nm), params.max_torque_nm),
        )
        torque_limited = applied_torque != motor_torque_request_nm
        previous = self._state
        net_torque = (
            applied_torque
            - external_load_torque_nm
            - params.viscous_friction_nm_s_per_rad * previous.speed_rad_s
        )
        acceleration = net_torque / params.equivalent_inertia_kg_m2
        proposed_speed = previous.speed_rad_s + acceleration * params.time_step_s
        speed = max(-params.max_speed_rad_s, min(proposed_speed, params.max_speed_rad_s))
        speed_limited = speed != proposed_speed
        position = previous.position_rad + (
            (previous.speed_rad_s + speed) * 0.5 * params.time_step_s
        )

        next_state = ServoPlantState(
            position_rad=position,
            speed_rad_s=speed,
            acceleration_rad_s2=(speed - previous.speed_rad_s) / params.time_step_s,
            motor_torque_nm=applied_torque,
            external_load_torque_nm=float(external_load_torque_nm),
            torque_limited=torque_limited,
            speed_limited=speed_limited,
        )
        self._validate_state(next_state)
        self._state = next_state
        return next_state

    @staticmethod
    def _require_finite(name: str, value: float) -> None:
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite")

    @classmethod
    def _validate_state(cls, state: ServoPlantState) -> None:
        for name in (
            "position_rad",
            "speed_rad_s",
            "acceleration_rad_s2",
            "motor_torque_nm",
            "external_load_torque_nm",
        ):
            cls._require_finite(name, getattr(state, name))
