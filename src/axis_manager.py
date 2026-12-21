"""Multi-axis configuration, tag prefix resolution, and .smc2 axis import helpers."""

from __future__ import annotations

import copy
import logging
import math
import re
from dataclasses import dataclass, field
from typing import Any

from unit_scaler import DEFAULT_PULSES_PER_REV, DEFAULT_SCALES_BY_UNIT, MAX_MOTOR_RPM, SUPPORTED_UNITS

log = logging.getLogger(__name__)

SHARED_STATION_TAG_KEYS: frozenset[str] = frozenset(
    {
        "heartbeat",
        "sts_plc_run",
        "sts_ecat_ok",
        "sts_wd_trip",
        "cmd_mc_en",
        "cmd_start_pg",
        "sts_lock1",
    }
)

_PREFIX_CLEAN_RE = re.compile(r"[^A-Za-z0-9_]+")


def normalize_tag_prefix(prefix: str) -> str:
    """Normalize an axis tag prefix (e.g. ``'Ax1'`` -> ``'Ax1_'``, empty stays ``''``)."""
    cleaned = _PREFIX_CLEAN_RE.sub("", str(prefix or "").strip())
    if not cleaned:
        return ""
    return cleaned if cleaned.endswith("_") else f"{cleaned}_"


def resolve_axis_tags(base_tags: dict[str, str], tag_prefix: str = "") -> dict[str, str]:
    """Return a tag map for one axis by applying ``tag_prefix`` to axis-specific tags.

    Shared station tags (heartbeat, PLC run, EtherCAT link, watchdog, master control)
    remain unprefixed so all axes share the same PLC station interlocks.
    """
    pfx = normalize_tag_prefix(tag_prefix)
    if not pfx:
        return dict(base_tags)

    resolved: dict[str, str] = {}
    for key, tag in base_tags.items():
        if key in SHARED_STATION_TAG_KEYS:
            resolved[key] = tag
        elif tag.startswith("HMI_"):
            resolved[key] = f"HMI_{pfx}{tag[4:]}"
        else:
            resolved[key] = f"{pfx}{tag}"
    return resolved


def resolve_axis_optional_tag(base_tag: str, tag_prefix: str = "") -> str:
    """Apply ``tag_prefix`` to an optional axis-specific tag (e.g. ``HMI_Act_FollowErr``)."""
    pfx = normalize_tag_prefix(tag_prefix)
    if not pfx:
        return base_tag
    if base_tag.startswith("HMI_"):
        return f"HMI_{pfx}{base_tag[4:]}"
    return f"{pfx}{base_tag}"


@dataclass
class AxisConfig:
    """Per-axis configuration, scaling, and motion defaults."""

    axis_id: str = "MC_Axis000"
    label: str = "Axis 0 (MC_Axis000)"
    axis_number: int = 0
    tag_prefix: str = ""
    ecat_node: int = 1
    drive_model: str = "R88D-KN02H-ECT"
    display_unit: str = "pls"
    scales_by_unit: dict[str, float] = field(default_factory=lambda: copy.deepcopy(DEFAULT_SCALES_BY_UNIT))
    pulses_per_rev: float = DEFAULT_PULSES_PER_REV
    travel_limit_pls: float = 5_000_000.0
    distance: float = 500_000.0
    velocity: float = 500_000.0
    accel: float = 500.0
    decel: float = 500.0
    jerk: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """Serialize axis configuration to a JSON-safe dictionary."""
        return {
            "axis_id": self.axis_id,
            "label": self.label,
            "axis_number": int(self.axis_number),
            "tag_prefix": self.tag_prefix,
            "ecat_node": int(self.ecat_node),
            "drive_model": self.drive_model,
            "display_unit": self.display_unit,
            "scales_by_unit": dict(self.scales_by_unit),
            "pulses_per_rev": float(self.pulses_per_rev),
            "travel_limit_pls": float(self.travel_limit_pls),
            "distance": float(self.distance),
            "velocity": float(self.velocity),
            "accel": float(self.accel),
            "decel": float(self.decel),
            "jerk": float(self.jerk),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any], fallback_index: int = 0) -> AxisConfig:
        """Build a validated ``AxisConfig`` from raw dictionary data."""
        base = default_axis_config(fallback_index)
        if not isinstance(raw, dict):
            return base

        axis_num = base.axis_number
        if raw.get("axis_number") is not None:
            try:
                axis_num = max(0, int(raw["axis_number"]))
            except (TypeError, ValueError) as exc:
                log.debug("Invalid axis_number in AxisConfig.from_dict ignored: %s", exc)

        axis_id = str(raw.get("axis_id", "")).strip() or f"MC_Axis{axis_num:03d}"
        label = str(raw.get("label", "")).strip() or f"Axis {axis_num} ({axis_id})"

        if "tag_prefix" in raw:
            tag_prefix = normalize_tag_prefix(str(raw.get("tag_prefix", "")))
        else:
            tag_prefix = "" if fallback_index == 0 and axis_num == 0 else f"Ax{axis_num}_"

        ecat_node = base.ecat_node
        if raw.get("ecat_node") is not None:
            try:
                ecat_node = max(1, int(raw["ecat_node"]))
            except (TypeError, ValueError) as exc:
                log.debug("Invalid ecat_node in AxisConfig.from_dict ignored: %s", exc)

        drive_model = str(raw.get("drive_model", "")).strip() or base.drive_model

        unit = str(raw.get("display_unit", base.display_unit)).strip()
        if unit not in SUPPORTED_UNITS:
            unit = base.display_unit

        scales = copy.deepcopy(DEFAULT_SCALES_BY_UNIT)
        raw_scales = raw.get("scales_by_unit")
        if isinstance(raw_scales, dict):
            for u_name in SUPPORTED_UNITS:
                val = raw_scales.get(u_name)
                if val is not None:
                    try:
                        scales[u_name] = max(1e-6, float(val))
                    except (TypeError, ValueError) as exc:
                        log.debug("Invalid scales_by_unit[%s] in AxisConfig.from_dict ignored: %s", u_name, exc)

        ppr = base.pulses_per_rev
        if raw.get("pulses_per_rev") is not None:
            try:
                ppr = max(1.0, float(raw["pulses_per_rev"]))
            except (TypeError, ValueError) as exc:
                log.debug("Invalid pulses_per_rev in AxisConfig.from_dict ignored: %s", exc)

        travel_limit = base.travel_limit_pls
        if raw.get("travel_limit_pls") is not None:
            try:
                travel_limit = max(1.0, float(raw["travel_limit_pls"]))
            except (TypeError, ValueError) as exc:
                log.debug("Invalid travel_limit_pls in AxisConfig.from_dict ignored: %s", exc)

        def _f(key: str, default: float) -> float:
            try:
                val = float(raw.get(key, default))
                return val if math.isfinite(val) else default
            except (TypeError, ValueError):
                return default

        max_vel = (MAX_MOTOR_RPM / 60.0) * ppr
        return cls(
            axis_id=axis_id,
            label=label,
            axis_number=axis_num,
            tag_prefix=tag_prefix,
            ecat_node=ecat_node,
            drive_model=drive_model,
            display_unit=unit,
            scales_by_unit=scales,
            pulses_per_rev=ppr,
            travel_limit_pls=travel_limit,
            distance=_f("distance", base.distance),
            velocity=max(1.0, min(max_vel, _f("velocity", base.velocity))),
            accel=max(1.0, _f("accel", base.accel)),
            decel=max(1.0, _f("decel", base.decel)),
            jerk=max(0.0, _f("jerk", base.jerk)),
        )


def default_axis_config(axis_number: int = 0) -> AxisConfig:
    """Create a default ``AxisConfig`` for ``MC_Axis000`` or additional axes."""
    num = max(0, int(axis_number))
    if num == 0:
        return AxisConfig(
            axis_id="MC_Axis000",
            label="Axis 0 (MC_Axis000)",
            axis_number=0,
            tag_prefix="",
            ecat_node=1,
        )
    return AxisConfig(
        axis_id=f"MC_Axis{num:03d}",
        label=f"Axis {num} (MC_Axis{num:03d})",
        axis_number=num,
        tag_prefix=f"Ax{num}_",
        ecat_node=num + 1,
    )


def normalize_axes_list(
    raw_axes: Any,
    fallback_cfg: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Validate and deduplicate a list of axis dictionaries.

    When ``raw_axes`` is missing or empty, builds a single default ``MC_Axis000``
    entry seeded from legacy top-level ``fallback_cfg`` keys so existing
    single-axis configs migrate seamlessly.
    """
    result: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    if isinstance(raw_axes, list):
        for idx, item in enumerate(raw_axes):
            if not isinstance(item, dict):
                continue
            ax = AxisConfig.from_dict(item, fallback_index=idx)
            if ax.axis_id in seen_ids:
                suffix = idx
                candidate = f"{ax.axis_id}_{suffix}"
                while candidate in seen_ids:
                    suffix += 1
                    candidate = f"{ax.axis_id}_{suffix}"
                ax.axis_id = candidate
            seen_ids.add(ax.axis_id)
            result.append(ax.to_dict())

    if result:
        return result

    seed: dict[str, Any] = {}
    if isinstance(fallback_cfg, dict):
        for key in (
            "display_unit",
            "scales_by_unit",
            "pulses_per_rev",
            "distance",
            "velocity",
            "accel",
            "decel",
            "jerk",
        ):
            if key in fallback_cfg:
                seed[key] = copy.deepcopy(fallback_cfg[key])
        smc2_cfg = fallback_cfg.get("smc2_project", {})
        if isinstance(smc2_cfg, dict):
            if smc2_cfg.get("travel_limit_pls") is not None:
                seed["travel_limit_pls"] = smc2_cfg["travel_limit_pls"]
            if smc2_cfg.get("ecat_node") is not None:
                seed["ecat_node"] = smc2_cfg["ecat_node"]
            if smc2_cfg.get("drive_model"):
                seed["drive_model"] = smc2_cfg["drive_model"]

    return [AxisConfig.from_dict(seed, fallback_index=0).to_dict()]


def axis_configs_from_smc2(summary: Any) -> list[AxisConfig]:
    """Convert all detected axes in an ``Smc2Summary`` into ``AxisConfig`` items."""
    raw_axes = sorted(list(getattr(summary, "axes", []) or []), key=lambda a: (a.axis_number, a.axis_name))
    if not raw_axes:
        return [default_axis_config(0)]

    drives = list(getattr(summary, "drives", []) or [])
    drive_by_node = {int(d.node_address): d for d in drives}
    configs: list[AxisConfig] = []
    used_prefixes: set[str] = set()

    for idx, ax in enumerate(raw_axes):
        drv = drive_by_node.get(int(ax.ecat_node))
        if drv is None and idx < len(drives):
            drv = drives[idx]

        scales = copy.deepcopy(DEFAULT_SCALES_BY_UNIT)
        unit_label = ax.unit_label if ax.unit_label in SUPPORTED_UNITS else "pls"
        if unit_label != "pls":
            scales[unit_label] = max(1e-6, float(ax.pulses_per_unit))

        if idx == 0:
            prefix = ""
        else:
            num = int(ax.axis_number) if int(ax.axis_number) > 0 else idx
            prefix = f"Ax{num}_"
            while prefix in used_prefixes:
                num += 1
                prefix = f"Ax{num}_"
        used_prefixes.add(prefix)

        if ax.soft_limit_enabled:
            lim_disp = max(abs(float(ax.soft_limit_pos)), abs(float(ax.soft_limit_neg)))
            travel_pls = max(1.0, lim_disp * max(1e-6, float(ax.pulses_per_unit)))
        else:
            travel_pls = 5_000_000.0

        axis_id = str(ax.axis_name or f"MC_Axis{ax.axis_number:03d}").strip()
        label = f"Axis {ax.axis_number} ({axis_id})"
        configs.append(
            AxisConfig(
                axis_id=axis_id,
                label=label,
                axis_number=int(ax.axis_number),
                tag_prefix=prefix,
                ecat_node=int(drv.node_address if drv is not None else ax.ecat_node),
                drive_model=str(drv.model if drv is not None else "R88D-KN02H-ECT"),
                display_unit=unit_label,
                scales_by_unit=scales,
                pulses_per_rev=max(1.0, float(ax.pulses_per_rev)),
                travel_limit_pls=travel_pls,
            )
        )

    return configs
