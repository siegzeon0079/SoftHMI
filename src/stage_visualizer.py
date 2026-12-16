"""Pure-Python 3-axis stage projection and trajectory buffer (zero Qt dependencies)."""

from __future__ import annotations

from collections import deque
import math
from typing import Any

from tag_profiles import TelemetrySnapshot

VIEW_TOP_XY = "xy"
VIEW_SIDE_XZ = "xz"
VIEW_ISO_3D = "iso"
VALID_VIEWS: tuple[str, ...] = (VIEW_TOP_XY, VIEW_SIDE_XZ, VIEW_ISO_3D)

_COS30 = 0.8660254037844386
_SIN30 = 0.5


def project_point_3d(x: float, y: float, z: float, view: str = VIEW_TOP_XY) -> tuple[float, float]:
    """Project a 3D ``(x, y, z)`` point into 2D Cartesian coordinates (``+Y``/``+Z`` up)."""
    key = str(view or VIEW_TOP_XY).strip().lower()
    if key == VIEW_SIDE_XZ:
        return (float(x), float(z))
    if key == VIEW_ISO_3D:
        # Right-handed isometric projection with +Z pointing upward
        return ((float(x) - float(y)) * _COS30, float(z) - (float(x) + float(y)) * _SIN30)
    return (float(x), float(y))


def nice_scale_step(raw_step: float) -> float:
    """Round a positive step size to a clean ``1 / 2 / 5 × 10^n`` value."""
    val = float(raw_step)
    if not math.isfinite(val) or val <= 1.0:
        return 1.0
    exp = math.floor(math.log10(val))
    base = 10.0 ** exp
    frac = val / base
    if frac <= 1.5:
        mult = 1.0
    elif frac <= 3.5:
        mult = 2.0
    elif frac <= 7.5:
        mult = 5.0
    else:
        mult = 10.0
    return max(1.0, mult * base)


def format_distance_pls(val: float) -> str:
    """Format a pulse distance compactly for canvas scale bars."""
    v = abs(float(val))
    if v >= 1_000_000.0:
        scaled = v / 1_000_000.0
        txt = f"{scaled:.0f}" if abs(scaled - round(scaled)) < 1e-6 else f"{scaled:.1f}"
        return f"{txt}M pls"
    if v >= 1_000.0:
        scaled = v / 1_000.0
        txt = f"{scaled:.0f}" if abs(scaled - round(scaled)) < 1e-6 else f"{scaled:.1f}"
        return f"{txt}k pls"
    return f"{v:.0f} pls"


def compute_viewport_bounds(
    trail: list[tuple[float, float, float]],
    waypoints: list[tuple[float, float, float]],
    current_xyz: tuple[float, float, float],
    limits: tuple[float, float, float],
    view: str = VIEW_TOP_XY,
    *,
    auto_fit: bool = True,
    pad_ratio: float = 0.15,
) -> tuple[float, float, float, float]:
    """Compute projected 2D ``(min_x, max_x, min_y, max_y)`` viewport bounds.

    When ``auto_fit`` is True, bounds tightly frame the origin, live trail,
    planned waypoints, and current toolhead instead of shrinking everything
    inside the full ``±travel_limit_pls`` cube.
    """
    lx, ly, lz = (max(1000.0, float(v)) for v in limits)
    active_pts: list[tuple[float, float, float]] = [
        (0.0, 0.0, 0.0),
        *trail,
        *waypoints,
        current_xyz,
    ]

    if not auto_fit:
        corners_3d = [
            (sx * lx, sy * ly, sz * lz)
            for sx in (-1.0, 1.0)
            for sy in (-1.0, 1.0)
            for sz in (-1.0, 1.0)
        ]
        proj = [project_point_3d(x, y, z, view) for x, y, z in (corners_3d + active_pts)]
        xs = [pt[0] for pt in proj]
        ys = [pt[1] for pt in proj]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        pad_x = max(1.0, max_x - min_x) * 0.05
        pad_y = max(1.0, max_y - min_y) * 0.05
        return (min_x - pad_x, max_x + pad_x, min_y - pad_y, max_y + pad_y)

    proj = [project_point_3d(x, y, z, view) for x, y, z in active_pts]
    xs = [pt[0] for pt in proj]
    ys = [pt[1] for pt in proj]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    raw_span = max(max_x - min_x, max_y - min_y)

    if raw_span <= 1.0:
        idle_lx = min(lx, 50_000.0)
        idle_ly = min(ly, 50_000.0)
        idle_lz = min(lz, 50_000.0)
        idle_corners = [
            (sx * idle_lx, sy * idle_ly, sz * idle_lz)
            for sx in (-1.0, 1.0)
            for sy in (-1.0, 1.0)
            for sz in (-1.0, 1.0)
        ]
        idle_proj = [project_point_3d(x, y, z, view) for x, y, z in idle_corners]
        xs = [pt[0] for pt in idle_proj]
        ys = [pt[1] for pt in idle_proj]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        pad_x = max(1.0, max_x - min_x) * 0.05
        pad_y = max(1.0, max_y - min_y) * 0.05
        return (min_x - pad_x, max_x + pad_x, min_y - pad_y, max_y + pad_y)

    min_axis_span = max(1000.0, 0.25 * raw_span)
    span_x = max(min_axis_span, max_x - min_x)
    span_y = max(min_axis_span, max_y - min_y)
    cx = (min_x + max_x) * 0.5
    cy = (min_y + max_y) * 0.5
    half_x = span_x * 0.5 * (1.0 + 2.0 * max(0.0, float(pad_ratio)))
    half_y = span_y * 0.5 * (1.0 + 2.0 * max(0.0, float(pad_ratio)))
    return (cx - half_x, cx + half_x, cy - half_y, cy + half_y)


class TrajectoryBuffer:
    """Bounded ring buffer storing live 3D ``(X, Y, Z)`` stage points."""

    def __init__(self, maxlen: int = 600) -> None:
        self._pts: deque[tuple[float, float, float]] = deque(maxlen=max(2, int(maxlen)))

    def append(self, x: float, y: float, z: float, *, eps: float = 1e-6) -> bool:
        """Append ``(x, y, z)`` unless identical to the previous point."""
        pt = (float(x), float(y), float(z))
        if self._pts:
            px, py, pz = self._pts[-1]
            if abs(pt[0] - px) <= eps and abs(pt[1] - py) <= eps and abs(pt[2] - pz) <= eps:
                return False
        self._pts.append(pt)
        return True

    def points(self) -> list[tuple[float, float, float]]:
        """Return buffered ``(x, y, z)`` points in chronological order."""
        return list(self._pts)

    def latest(self) -> tuple[float, float, float]:
        """Return the most recent ``(x, y, z)`` point, or ``(0.0, 0.0, 0.0)`` if empty."""
        return self._pts[-1] if self._pts else (0.0, 0.0, 0.0)

    def clear(self) -> None:
        """Clear all buffered trajectory points."""
        self._pts.clear()

    def __len__(self) -> int:
        return len(self._pts)


def extract_xyz_from_snapshot(
    snap: TelemetrySnapshot,
    axis_ids: list[str],
) -> tuple[float, float, float]:
    """Extract ``(X, Y, Z)`` positions in pulses for up to the first 3 configured axes."""
    coords = [0.0, 0.0, 0.0]
    states = getattr(snap, "all_axes_status", None) or getattr(snap, "axis_states", None) or {}
    for idx, aid in enumerate(axis_ids[:3]):
        if aid == getattr(snap, "axis_id", ""):
            coords[idx] = float(getattr(snap, "actual_pos", 0.0) or 0.0)
        elif aid in states:
            coords[idx] = float(states[aid].get("pos", 0.0) or 0.0)
    return (coords[0], coords[1], coords[2])


def extract_sequence_waypoints(
    steps: list[dict[str, Any]],
    axis_ids: list[str],
) -> list[tuple[float, float, float]]:
    """Simulate cumulative ``(X, Y, Z)`` waypoints from ``Home`` / ``MoveRelative`` sequence steps."""
    axis_index = {aid: idx for idx, aid in enumerate(axis_ids[:3])}
    cur = [0.0, 0.0, 0.0]
    waypoints: list[tuple[float, float, float]] = [(0.0, 0.0, 0.0)]
    default_aid = axis_ids[0] if axis_ids else "MC_Axis000"

    for step in steps:
        stype = str(step.get("step_type", "")).strip()
        aid = str(step.get("axis_id", "") or default_aid)
        idx = axis_index.get(aid)
        if idx is None:
            continue
        if stype == "Home":
            cur[idx] = 0.0
            waypoints.append((cur[0], cur[1], cur[2]))
        elif stype == "MoveRelative":
            dist = float(step.get("distance_pls", step.get("distance_disp", 0.0)) or 0.0)
            cur[idx] += dist
            waypoints.append((cur[0], cur[1], cur[2]))
    return waypoints
