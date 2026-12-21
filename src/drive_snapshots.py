"""Drive parameter snapshot save/load, diff comparison, and Markdown export."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from i18n import t
from smc2_reader import lookup_g5_param, pn_to_coe, read_smc2

log = logging.getLogger(__name__)


@dataclass
class DriveSnapshot:
    """Captured Accurax G5 drive parameter snapshot (from .smc2, live SDO, or JSON)."""

    timestamp: str = field(
        default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds")
    )
    source: str = "snapshot"
    project_name: str = ""
    drive_model: str = "R88D-KN02H-ECT"
    firmware: str = ""
    node_address: int = 1
    parameters: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "source": self.source,
            "project_name": self.project_name,
            "drive_model": self.drive_model,
            "firmware": self.firmware,
            "node_address": int(self.node_address),
            "parameters": dict(self.parameters),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> DriveSnapshot:
        if not isinstance(raw, dict) or not isinstance(raw.get("parameters"), dict):
            raise ValueError("Invalid drive parameter snapshot JSON format.")
        params = {
            str(k).strip(): str(v).strip()
            for k, v in raw["parameters"].items()
            if str(k).strip()
        }
        return cls(
            timestamp=str(raw.get("timestamp", "")),
            source=str(raw.get("source", "snapshot")),
            project_name=str(raw.get("project_name", "")),
            drive_model=str(raw.get("drive_model", "R88D-KN02H-ECT")),
            firmware=str(raw.get("firmware", "")),
            node_address=max(1, int(raw.get("node_address", 1) or 1)),
            parameters=params,
        )


def save_drive_snapshot(snapshot: DriveSnapshot, path: Path) -> Path:
    """Atomically persist a ``DriveSnapshot`` to UTF-8 JSON."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(snapshot.to_dict(), indent=2)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=out.parent,
            prefix=f".{out.stem}_",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = fh.name
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, out)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError as exc:
                log.debug("Failed to unlink temp snapshot file %s: %s", tmp_path, exc)
    return out


def load_drive_snapshot(path: Path, *, node_address: int | None = None) -> DriveSnapshot:
    """Load a ``DriveSnapshot`` from a ``.json`` snapshot or ``.smc2`` project archive."""
    src = Path(path)
    if not src.is_file():
        raise ValueError(f"Snapshot file not found: {src}")

    if src.suffix.lower() == ".smc2":
        summary = read_smc2(src)
        if not summary.drives:
            raise ValueError(f"No servo drives found in {src.name}.")
        drv = None
        if node_address is not None:
            drv = next((d for d in summary.drives if d.node_address == int(node_address)), None)
        if drv is None:
            drv = summary.drives[0]
        return DriveSnapshot(
            source="smc2",
            project_name=summary.controller.project_name or src.stem,
            drive_model=drv.model,
            firmware=drv.firmware,
            node_address=drv.node_address,
            parameters={p.index: p.value for p in drv.parameters},
        )

    try:
        raw = json.loads(src.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"Failed to read snapshot JSON '{src.name}': {exc}") from exc
    return DriveSnapshot.from_dict(raw)


def values_equal(a: Any, b: Any) -> bool:
    """Compare two parameter values with numeric tolerance."""
    sa = str(a).strip()
    sb = str(b).strip()
    if sa == sb:
        return True
    try:
        return abs(float(sa) - float(sb)) < 1e-6
    except (TypeError, ValueError):
        return sa.lower() == sb.lower()


def diff_drive_snapshots(baseline: DriveSnapshot, target: DriveSnapshot) -> list[dict[str, Any]]:
    """Compare ``baseline`` against ``target`` and classify every parameter."""
    all_keys = sorted(set(baseline.parameters) | set(target.parameters))
    rows: list[dict[str, Any]] = []
    for key in all_keys:
        in_base = key in baseline.parameters
        in_tgt = key in target.parameters
        b_val = baseline.parameters.get(key, "")
        t_val = target.parameters.get(key, "")
        if in_base and in_tgt:
            status = "MATCH" if values_equal(b_val, t_val) else "CHANGED"
        elif in_tgt:
            status = "ADDED"
        else:
            status = "REMOVED"

        coe = pn_to_coe(key)
        coe_str = f"0x{coe[0]:04X}:{coe[1]:02X}" if coe is not None else "—"
        desc, unit, cat = lookup_g5_param(key)
        rows.append(
            {
                "key": key,
                "coe": coe_str,
                "description": desc,
                "unit": unit,
                "category": cat,
                "baseline": b_val,
                "target": t_val,
                "status": status,
            }
        )
    return rows


def summarize_snapshot_diff(rows: list[dict[str, Any]]) -> dict[str, int]:
    """Count total, changed, added, removed, and matching rows in a snapshot diff."""
    changed = sum(1 for r in rows if r["status"] == "CHANGED")
    added = sum(1 for r in rows if r["status"] == "ADDED")
    removed = sum(1 for r in rows if r["status"] == "REMOVED")
    match = sum(1 for r in rows if r["status"] == "MATCH")
    return {
        "total": len(rows),
        "changed": changed,
        "added": added,
        "removed": removed,
        "match": match,
    }


def export_diff_markdown(
    baseline: DriveSnapshot,
    target: DriveSnapshot,
    rows: list[dict[str, Any]],
    path: Path,
    *,
    changes_only: bool = False,
) -> Path:
    """Write a Markdown commissioning diff report comparing two drive snapshots."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)

    counts = summarize_snapshot_diff(rows)
    changed = counts["changed"]
    added = counts["added"]
    removed = counts["removed"]
    matching = counts["match"]

    display_rows = [r for r in rows if not changes_only or r["status"] != "MATCH"]

    lines = [
        f"# {t('diff.title')}",
        "",
        f"- **Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- **Baseline:** {baseline.drive_model} (Node {baseline.node_address}, "
        f"source=`{baseline.source}`, project=`{baseline.project_name or 'N/A'}`)",
        f"- **Compare Target:** {target.drive_model} (Node {target.node_address}, "
        f"source=`{target.source}`, project=`{target.project_name or 'N/A'}`)",
        "",
        f"## {t('diff.summary')}",
        f"- **Total Parameters:** {len(rows)}",
        f"- **Changed:** {changed}",
        f"- **Added:** {added}",
        f"- **Removed:** {removed}",
        f"- **Matching:** {matching}",
        "",
        f"## {t('diff.param_comparison')}" + (" (Changes Only)" if changes_only else ""),
        "",
        "| Param | CoE | Category | Description | Unit | Baseline | Target | Status |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in display_rows:
        lines.append(
            f"| {r['key']} | {r['coe']} | {r['category']} | {r['description']} | "
            f"{r['unit'] or '—'} | {r['baseline'] or '—'} | {r['target'] or '—'} | **{r['status']}** |"
        )
    if not display_rows:
        lines.append("| — | — | — | No differences found | — | — | — | **MATCH** |")

    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out
