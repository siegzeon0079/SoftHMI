"""Pure-Python Motion Profile Calculator & Preview for SoftHMI.

Zero Qt dependencies. Computes exact trapezoidal, triangular, and jerk-limited
S-curve trajectories plus R88M-K20030H-BS2 speed/torque safety estimates.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

R88M_K20030H_RATED_TORQUE_NM = 0.637
R88M_K20030H_MAX_TORQUE_NM = 1.91
R88M_K20030H_INERTIA_KGM2 = 0.25e-4
R88M_K20030H_MAX_RPM = 3000.0


@dataclass
class MotionProfileResult:
    """Computed time-series trajectory and safety KPIs for a point-to-point move."""

    distance_pls: float
    target_vel_pls_s: float
    accel_pls_s2: float
    decel_pls_s2: float
    jerk_pls_s3: float
    pulses_per_rev: float
    inertia_ratio_pct: float
    profile_shape: str
    t_accel: float
    t_cruise: float
    t_decel: float
    t_total: float
    v_peak_pls_s: float
    v_peak_rpm: float
    a_peak_pls_s2: float
    est_peak_torque_pct: float
    exceeds_3000_rpm: bool
    exceeds_rated_torque: bool
    times: list[float]
    positions: list[float]
    velocities_rpm: list[float]
    accels: list[float]
    torques_pct: list[float]


def _scurve_segment_vel(tau: float, t_seg: float, t_j: float, v_max: float) -> tuple[float, float]:
    """Return ``(vel_mag, accel_mag)`` for a symmetric jerk-limited accel segment."""
    if t_seg <= 0.0:
        return 0.0, 0.0
    t_j = max(0.0, min(t_j, 0.5 * t_seg))
    t_const = max(0.0, t_seg - 2.0 * t_j)
    a_peak = v_max / (t_j + t_const) if (t_j + t_const) > 0.0 else 0.0
    if tau <= 0.0:
        return 0.0, 0.0
    if tau >= t_seg:
        return v_max, 0.0
    if t_j > 0.0 and tau < t_j:
        j = a_peak / t_j
        return 0.5 * j * tau * tau, j * tau
    if tau < t_j + t_const:
        v1 = 0.5 * a_peak * t_j
        return v1 + a_peak * (tau - t_j), a_peak
    dt_end = t_seg - tau
    j = a_peak / t_j if t_j > 0.0 else 0.0
    return v_max - 0.5 * j * dt_end * dt_end, j * dt_end


def compute_motion_profile(
    distance_pls: float,
    velocity_pls_s: float,
    accel_pls_s2: float,
    decel_pls_s2: float,
    jerk_pls_s3: float = 0.0,
    *,
    pulses_per_rev: float = 10_000.0,
    inertia_ratio_pct: float = 100.0,
    samples: int = 160,
) -> MotionProfileResult:
    """Compute trapezoidal, triangular, or S-curve trajectory and torque estimates."""
    v_cmd = abs(float(velocity_pls_s))
    a_cmd = abs(float(accel_pls_s2))
    d_cmd = abs(float(decel_pls_s2))
    j_cmd = max(0.0, float(jerk_pls_s3 or 0.0))
    ppr = max(1.0, float(pulses_per_rev or 10_000.0))
    inertia_pct = max(0.0, float(inertia_ratio_pct or 0.0))
    n_samples = max(20, int(samples))

    if v_cmd <= 0.0 or a_cmd <= 0.0 or d_cmd <= 0.0:
        raise ValueError("Velocity, acceleration, and deceleration must be positive.")

    dist = float(distance_pls)
    abs_dist = abs(dist)
    sign = 1.0 if dist >= 0.0 else -1.0

    if abs_dist < 1e-6:
        zeros = [0.0] * 2
        return MotionProfileResult(
            distance_pls=0.0,
            target_vel_pls_s=v_cmd,
            accel_pls_s2=a_cmd,
            decel_pls_s2=d_cmd,
            jerk_pls_s3=j_cmd,
            pulses_per_rev=ppr,
            inertia_ratio_pct=inertia_pct,
            profile_shape="Trapezoidal",
            t_accel=0.0,
            t_cruise=0.0,
            t_decel=0.0,
            t_total=0.0,
            v_peak_pls_s=0.0,
            v_peak_rpm=0.0,
            a_peak_pls_s2=0.0,
            est_peak_torque_pct=0.0,
            exceeds_3000_rpm=False,
            exceeds_rated_torque=False,
            times=[0.0, 0.1],
            positions=zeros,
            velocities_rpm=zeros,
            accels=zeros,
            torques_pct=zeros,
        )

    if j_cmd <= 0.0:
        # Exact trapezoidal / triangular analytical solution
        t_a_full = v_cmd / a_cmd
        t_d_full = v_cmd / d_cmd
        d_ramp = 0.5 * v_cmd * (t_a_full + t_d_full)
        if abs_dist >= d_ramp:
            shape = "Trapezoidal"
            t_accel = t_a_full
            t_decel = t_d_full
            t_cruise = (abs_dist - d_ramp) / v_cmd
            v_peak = v_cmd
        else:
            shape = "Triangular"
            v_peak = math.sqrt((2.0 * abs_dist) / ((1.0 / a_cmd) + (1.0 / d_cmd)))
            t_accel = v_peak / a_cmd
            t_decel = v_peak / d_cmd
            t_cruise = 0.0
        t_j_a = 0.0
        t_j_d = 0.0
    else:
        shape = "S-Curve"
        t_j_a = min(a_cmd / j_cmd, math.sqrt(v_cmd / j_cmd))
        t_a_full = max(2.0 * t_j_a, (v_cmd / a_cmd) + t_j_a)
        t_j_d = min(d_cmd / j_cmd, math.sqrt(v_cmd / j_cmd))
        t_d_full = max(2.0 * t_j_d, (v_cmd / d_cmd) + t_j_d)
        d_ramp = 0.5 * v_cmd * (t_a_full + t_d_full)
        if abs_dist >= d_ramp:
            v_peak = v_cmd
            t_accel = t_a_full
            t_decel = t_d_full
            t_cruise = (abs_dist - d_ramp) / v_peak
        else:
            scale = math.sqrt(abs_dist / d_ramp)
            v_peak = v_cmd * scale
            t_accel = t_a_full * scale
            t_decel = t_d_full * scale
            t_j_a *= scale
            t_j_d *= scale
            t_cruise = 0.0

    t_total = t_accel + t_cruise + t_decel
    times: list[float] = []
    vel_pls: list[float] = []
    acc_pls: list[float] = []

    for i in range(n_samples):
        t_cur = (t_total * i) / (n_samples - 1)
        times.append(t_cur)
        if t_cur <= t_accel:
            if j_cmd <= 0.0:
                v_mag = (v_peak * (t_cur / t_accel)) if t_accel > 0 else 0.0
                a_mag = (v_peak / t_accel) if t_accel > 0 else 0.0
            else:
                v_mag, a_mag = _scurve_segment_vel(t_cur, t_accel, t_j_a, v_peak)
        elif t_cur <= t_accel + t_cruise:
            v_mag = v_peak
            a_mag = 0.0
        else:
            rem = max(0.0, t_total - t_cur)
            if j_cmd <= 0.0:
                v_mag = (v_peak * (rem / t_decel)) if t_decel > 0 else 0.0
                a_mag = -(v_peak / t_decel) if t_decel > 0 else 0.0
            else:
                v_mag, d_mag = _scurve_segment_vel(rem, t_decel, t_j_d, v_peak)
                a_mag = -d_mag
        vel_pls.append(sign * v_mag)
        acc_pls.append(sign * a_mag)

    # Integrate velocity to exact final position
    raw_pos: list[float] = [0.0]
    for i in range(1, n_samples):
        dt = times[i] - times[i - 1]
        raw_pos.append(raw_pos[-1] + 0.5 * (vel_pls[i - 1] + vel_pls[i]) * dt)
    if abs(raw_pos[-1]) > 1e-9:
        pos_scale = dist / raw_pos[-1]
        positions = [p * pos_scale for p in raw_pos]
    else:
        positions = raw_pos

    j_total = R88M_K20030H_INERTIA_KGM2 * (1.0 + inertia_pct / 100.0)
    velocities_rpm = [(v / ppr) * 60.0 for v in vel_pls]
    torques_pct: list[float] = []
    for a_val in acc_pls:
        alpha_rad_s2 = (a_val / ppr) * (2.0 * math.pi)
        tau_nm = j_total * alpha_rad_s2
        torques_pct.append((tau_nm / R88M_K20030H_RATED_TORQUE_NM) * 100.0)

    v_peak_rpm = (v_peak / ppr) * 60.0
    a_peak = max((abs(a) for a in acc_pls), default=0.0)
    est_peak_trq = max((abs(q) for q in torques_pct), default=0.0)

    return MotionProfileResult(
        distance_pls=dist,
        target_vel_pls_s=v_cmd,
        accel_pls_s2=a_cmd,
        decel_pls_s2=d_cmd,
        jerk_pls_s3=j_cmd,
        pulses_per_rev=ppr,
        inertia_ratio_pct=inertia_pct,
        profile_shape=shape,
        t_accel=t_accel,
        t_cruise=t_cruise,
        t_decel=t_decel,
        t_total=t_total,
        v_peak_pls_s=v_peak,
        v_peak_rpm=v_peak_rpm,
        a_peak_pls_s2=a_peak,
        est_peak_torque_pct=est_peak_trq,
        exceeds_3000_rpm=v_peak_rpm > (R88M_K20030H_MAX_RPM + 1e-6),
        exceeds_rated_torque=est_peak_trq > 100.0,
        times=times,
        positions=positions,
        velocities_rpm=velocities_rpm,
        accels=acc_pls,
        torques_pct=torques_pct,
    )
