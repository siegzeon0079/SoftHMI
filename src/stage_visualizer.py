"""Pure-Python 3-axis stage projection and trajectory buffer (zero Qt dependencies)."""

from __future__ import annotations

from collections import deque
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
