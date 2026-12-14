"""Pure-Python Servo Tuning & Vibration Suppression model for Omron Accurax G5.

Zero Qt dependencies. Encapsulates Realtime Autotuning (Pn002-Pn004),
Manual Gains (Pn100-Pn102), Adaptive/Notch/Damping Vibration Suppression
(3200-3217 hex), Disturbance Observer (3623-3624 hex), Friction Torque
Compensation (3607-3609 hex), bounds validation, SDO write item generation,
and automatic pre-tuning backup snapshots via ``drive_snapshots.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from drive_snapshots import DriveSnapshot, save_drive_snapshot

AUTOTUNE_MODES: dict[int, str] = {
    0: "0: Disabled (Manual Tuning)",
    1: "1: Standard Realtime Autotuning",
    2: "2: Vertical Axis Mode",
    3: "3: Friction Compensation Mode",
    4: "4: Vertical + Friction Compensation",
    6: "6: Customized Autotuning",
}

ADAPTIVE_FILTER_MODES: dict[int, str] = {
    0: "0: Disabled",
    1: "1: 1 Adaptive Filter (Notch 3)",
    2: "2: 2 Adaptive Filters (Notch 3 & 4)",
    4: "4: Clear Adaptive Result",
}


@dataclass
class G5TuningConfig:
    """Structured G5 servo tuning & vibration suppression parameter set."""

    # Realtime Autotuning (Attribute A)
    autotune_mode: int = 0          # 0x3002 (Pn002)
    rigidity: int = 12              # 0x3003 (Pn003), 0..31
    inertia_ratio: int = 72         # 0x3004 (Pn004), 0..10000 %

    # Manual Gains (Attribute A)
    pos_gain1: int = 39             # 0x3100 (Pn100), 0..30000 (0.1/s)
    vel_gain1: int = 22             # 0x3101 (Pn101), 10..32767 (0.1 Hz)
    vel_int_time1: int = 25         # 0x3102 (Pn102), 1..10000 (0.1 ms)

    # Vibration Suppression (Attribute B — requires Servo OFF)
    adaptive_filter: int = 0        # 0x3200, 0,1,2,4
    notch1_freq: int = 5000         # 0x3201, 50..5000 Hz (5000 = disabled)
    notch1_width: int = 2           # 0x3202, 0..20
    notch1_depth: int = 0           # 0x3203, 0..99
    notch2_freq: int = 5000         # 0x3204, 50..5000 Hz (5000 = disabled)
    notch2_width: int = 2           # 0x3205, 0..20
    notch2_depth: int = 0           # 0x3206, 0..99
    damping1_freq: int = 0          # 0x3214, 0..2000 (0.1 Hz)
    damping1_filter: int = 0        # 0x3215, 0..min(freq, 2000-freq)

    # Disturbance Observer & Friction Compensation (Attribute A)
    disturbance_gain: int = 0       # 0x3623, 0..100 %
    disturbance_filter: int = 53    # 0x3624, 10..2500 (0.01 ms)
    torque_offset: int = 0          # 0x3607, -100..100 %
    fwd_friction_offset: int = 0    # 0x3608, -100..100 %
    rev_friction_offset: int = 0    # 0x3609, -100..100 %

    def to_param_dict(self) -> dict[str, str]:
        """Return parameter dictionary suitable for ``DriveSnapshot``."""
        return {
            "Pn002": str(int(self.autotune_mode)),
            "Pn003": str(int(self.rigidity)),
            "Pn004": str(int(self.inertia_ratio)),
            "Pn100": str(int(self.pos_gain1)),
            "Pn101": str(int(self.vel_gain1)),
            "Pn102": str(int(self.vel_int_time1)),
            "0x3200": str(int(self.adaptive_filter)),
            "0x3201": str(int(self.notch1_freq)),
            "0x3202": str(int(self.notch1_width)),
            "0x3203": str(int(self.notch1_depth)),
            "0x3204": str(int(self.notch2_freq)),
            "0x3205": str(int(self.notch2_width)),
            "0x3206": str(int(self.notch2_depth)),
            "0x3214": str(int(self.damping1_freq)),
            "0x3215": str(int(self.damping1_filter)),
            "0x3623": str(int(self.disturbance_gain)),
            "0x3624": str(int(self.disturbance_filter)),
            "0x3607": str(int(self.torque_offset)),
            "0x3608": str(int(self.fwd_friction_offset)),
            "0x3609": str(int(self.rev_friction_offset)),
        }

    @classmethod
    def from_sdo_map(cls, sdo_map: dict[tuple[int, int], Any]) -> G5TuningConfig:
        """Build ``G5TuningConfig`` from a ``(index, subindex) -> value`` SDO map."""
        def _get(idx: int, default: int) -> int:
            raw = sdo_map.get((idx, 0))
            if raw is None:
                return default
            try:
                return int(round(float(raw)))
            except (TypeError, ValueError):
                return default

        return cls(
            autotune_mode=_get(0x3002, 0),
            rigidity=_get(0x3003, 12),
            inertia_ratio=_get(0x3004, 72),
            pos_gain1=_get(0x3100, 39),
            vel_gain1=_get(0x3101, 22),
            vel_int_time1=_get(0x3102, 25),
            adaptive_filter=_get(0x3200, 0),
            notch1_freq=_get(0x3201, 5000),
            notch1_width=_get(0x3202, 2),
            notch1_depth=_get(0x3203, 0),
            notch2_freq=_get(0x3204, 5000),
            notch2_width=_get(0x3205, 2),
            notch2_depth=_get(0x3206, 0),
            damping1_freq=_get(0x3214, 0),
            damping1_filter=_get(0x3215, 0),
            disturbance_gain=_get(0x3623, 0),
            disturbance_filter=_get(0x3624, 53),
            torque_offset=_get(0x3607, 0),
            fwd_friction_offset=_get(0x3608, 0),
            rev_friction_offset=_get(0x3609, 0),
        )


def validate_tuning_config(cfg: G5TuningConfig) -> tuple[bool, list[str]]:
    """Validate tuning parameters against Omron i576 Accurax G5 ranges."""
    errors: list[str] = []

    if int(cfg.autotune_mode) not in AUTOTUNE_MODES:
        errors.append(f"Autotune mode {cfg.autotune_mode} invalid (allowed: 0, 1, 2, 3, 4, 6).")
    if not (0 <= int(cfg.rigidity) <= 31):
        errors.append(f"Machine rigidity {cfg.rigidity} out of range (0..31).")
    if not (0 <= int(cfg.inertia_ratio) <= 10000):
        errors.append(f"Inertia ratio {cfg.inertia_ratio}% out of range (0..10000%).")

    if not (0 <= int(cfg.pos_gain1) <= 30000):
        errors.append(f"Pn100 Position Gain 1 ({cfg.pos_gain1}) out of range (0..30000).")
    if not (10 <= int(cfg.vel_gain1) <= 32767):
        errors.append(f"Pn101 Speed Loop Gain 1 ({cfg.vel_gain1}) out of range (10..32767).")
    if not (1 <= int(cfg.vel_int_time1) <= 10000):
        errors.append(f"Pn102 Speed Integration Time 1 ({cfg.vel_int_time1}) out of range (1..10000).")

    if int(cfg.adaptive_filter) not in ADAPTIVE_FILTER_MODES:
        errors.append(
            f"Adaptive filter selection {cfg.adaptive_filter} invalid (allowed: 0, 1, 2, 4; 3 is reserved)."
        )

    for label, freq, width, depth in (
        ("Notch 1", cfg.notch1_freq, cfg.notch1_width, cfg.notch1_depth),
        ("Notch 2", cfg.notch2_freq, cfg.notch2_width, cfg.notch2_depth),
    ):
        if not (50 <= int(freq) <= 5000):
            errors.append(f"{label} frequency {freq} Hz out of range (50..5000 Hz).")
        if not (0 <= int(width) <= 20):
            errors.append(f"{label} width {width} out of range (0..20).")
        if not (0 <= int(depth) <= 99):
            errors.append(f"{label} depth {depth} out of range (0..99).")

    d_freq = int(cfg.damping1_freq)
    d_filt = int(cfg.damping1_filter)
    if not (0 <= d_freq <= 2000):
        errors.append(f"Damping frequency 1 ({d_freq}) out of range (0..2000 [0.1 Hz]).")
    elif d_freq < 10:
        if d_filt != 0:
            errors.append("Damping filter 1 must be 0 when Damping frequency 1 is disabled (< 10 [1.0 Hz]).")
    else:
        max_filt = min(d_freq, 2000 - d_freq)
        if not (0 <= d_filt <= max_filt):
            errors.append(
                f"Damping filter 1 ({d_filt}) out of range (0..{max_filt} for freq {d_freq})."
            )

    if not (0 <= int(cfg.disturbance_gain) <= 100):
        errors.append(f"Disturbance gain {cfg.disturbance_gain}% out of range (0..100%).")
    if not (10 <= int(cfg.disturbance_filter) <= 2500):
        errors.append(f"Disturbance filter {cfg.disturbance_filter} out of range (10..2500 [0.01 ms]).")

    for label, val in (
        ("Torque offset (3607h)", cfg.torque_offset),
        ("Forward friction offset (3608h)", cfg.fwd_friction_offset),
        ("Reverse friction offset (3609h)", cfg.rev_friction_offset),
    ):
        if not (-100 <= int(val) <= 100):
            errors.append(f"{label} ({val}%) out of range (-100..100%).")

    return (len(errors) == 0, errors)


def build_tuning_sdo_writes(
    cfg: G5TuningConfig,
    *,
    include_gains: bool = True,
    include_filters: bool = True,
    include_compensation: bool = True,
) -> list[dict[str, Any]]:
    """Validate ``cfg`` and build CoE SDO write items for ``PlcWorker.enqueue_sdo_writes``."""
    ok, errors = validate_tuning_config(cfg)
    if not ok:
        raise ValueError("; ".join(errors))

    items: list[dict[str, Any]] = []
    if include_gains:
        items.extend(
            [
                {"key": "Pn002", "index": 0x3002, "subindex": 0, "value": int(cfg.autotune_mode), "verify": True},
                {"key": "Pn003", "index": 0x3003, "subindex": 0, "value": int(cfg.rigidity), "verify": True},
                {"key": "Pn004", "index": 0x3004, "subindex": 0, "value": int(cfg.inertia_ratio), "verify": True},
                {"key": "Pn100", "index": 0x3100, "subindex": 0, "value": int(cfg.pos_gain1), "verify": True},
                {"key": "Pn101", "index": 0x3101, "subindex": 0, "value": int(cfg.vel_gain1), "verify": True},
                {"key": "Pn102", "index": 0x3102, "subindex": 0, "value": int(cfg.vel_int_time1), "verify": True},
            ]
        )

    if include_filters:
        items.extend(
            [
                {"key": "0x3200:00", "index": 0x3200, "subindex": 0, "value": int(cfg.adaptive_filter), "verify": True},
                {"key": "0x3201:00", "index": 0x3201, "subindex": 0, "value": int(cfg.notch1_freq), "verify": True},
                {"key": "0x3202:00", "index": 0x3202, "subindex": 0, "value": int(cfg.notch1_width), "verify": True},
                {"key": "0x3203:00", "index": 0x3203, "subindex": 0, "value": int(cfg.notch1_depth), "verify": True},
                {"key": "0x3204:00", "index": 0x3204, "subindex": 0, "value": int(cfg.notch2_freq), "verify": True},
                {"key": "0x3205:00", "index": 0x3205, "subindex": 0, "value": int(cfg.notch2_width), "verify": True},
                {"key": "0x3206:00", "index": 0x3206, "subindex": 0, "value": int(cfg.notch2_depth), "verify": True},
                {"key": "0x3214:00", "index": 0x3214, "subindex": 0, "value": int(cfg.damping1_freq), "verify": True},
                {"key": "0x3215:00", "index": 0x3215, "subindex": 0, "value": int(cfg.damping1_filter), "verify": True},
            ]
        )

    if include_compensation:
        items.extend(
            [
                {"key": "0x3623:00", "index": 0x3623, "subindex": 0, "value": int(cfg.disturbance_gain), "verify": True},
                {"key": "0x3624:00", "index": 0x3624, "subindex": 0, "value": int(cfg.disturbance_filter), "verify": True},
                {"key": "0x3607:00", "index": 0x3607, "subindex": 0, "value": int(cfg.torque_offset), "verify": True},
                {"key": "0x3608:00", "index": 0x3608, "subindex": 0, "value": int(cfg.fwd_friction_offset), "verify": True},
                {"key": "0x3609:00", "index": 0x3609, "subindex": 0, "value": int(cfg.rev_friction_offset), "verify": True},
            ]
        )

    return items


def capture_pre_tuning_snapshot(
    cfg: G5TuningConfig,
    target_dir: Path,
    *,
    drive_model: str = "R88D-KN02H-ECT",
    node_address: int = 1,
    project_name: str = "",
    extra_params: dict[str, str] | None = None,
) -> tuple[DriveSnapshot, Path]:
    """Save a pre-tuning ``DriveSnapshot`` JSON to ``target_dir`` before modifying gains."""
    params = dict(extra_params or {})
    params.update(cfg.to_param_dict())
    snap = DriveSnapshot(
        source="pre_tuning_backup",
        project_name=project_name,
        drive_model=drive_model or "R88D-KN02H-ECT",
        node_address=max(1, int(node_address or 1)),
        parameters=params,
    )
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    out_path = Path(target_dir) / f"pre_tuning_node{snap.node_address}_{stamp}.json"
    save_drive_snapshot(snap, out_path)
    return snap, out_path
