"""Semantic diff engine for Sysmac Studio ``.smc2`` archives (zero Qt dependencies)."""

from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any

from .audit import diff_archives  # noqa: F401
from .ld_ops import _format_ld_export_text, op_export_ld
from .models import AxisInfo, Project, Smc2Error
from .pous import op_export_st
from .slwd import parse_slwd_variables

_VAR_DIFF_FIELDS = ("data_type", "publication", "initial")
_AXIS_DIFF_FIELDS = (
    "unit",
    "pulses_per_rev",
    "travel_per_rev",
    "axis_type",
    "use_axis",
    "max_velocity",
    "max_accel",
    "max_decel",
    "soft_limit_pos",
    "soft_limit_neg",
)


def _extract_var_maps(proj: Project) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, dict[str, str]]]]:
    """Return ``(global_vars, local_vars_by_pou)`` indexed by lowercase variable name."""
    globals_map: dict[str, dict[str, str]] = {}
    locals_by_pou: dict[str, dict[str, dict[str, str]]] = {}

    for tbl in proj.tables():
        if tbl.is_global:
            if tbl.is_slwd:
                for row in parse_slwd_variables(tbl.text):
                    if row.get("Group") != "VAR_GLOBAL":
                        continue
                    name = row.get("Name", "").strip()
                    if not name:
                        continue
                    globals_map[name.lower()] = {
                        "name": name,
                        "data_type": row.get("Data Type", ""),
                        "publication": row.get("Network Publish", ""),
                        "initial": row.get("Initial Value", ""),
                    }
            else:
                for var in tbl.vars:
                    if var.name:
                        globals_map[var.name.lower()] = {
                            "name": var.name,
                            "data_type": var.data_type,
                            "publication": var.publication,
                            "initial": var.initial,
                        }
        else:
            pou_key = tbl.pou_name or Path(tbl.entry).stem
            bucket = locals_by_pou.setdefault(pou_key, {})
            if tbl.is_slwd:
                for row in parse_slwd_variables(tbl.text):
                    name = row.get("Name", "").strip()
                    if not name:
                        continue
                    bucket[name.lower()] = {
                        "name": name,
                        "data_type": row.get("Data Type", ""),
                        "publication": row.get("Network Publish", ""),
                        "initial": row.get("Initial Value", ""),
                    }
            else:
                for var in tbl.vars:
                    if var.name:
                        bucket[var.name.lower()] = {
                            "name": var.name,
                            "data_type": var.data_type,
                            "publication": var.publication,
                            "initial": var.initial,
                        }

    return globals_map, locals_by_pou


def _diff_var_maps(
    before: dict[str, dict[str, str]],
    after: dict[str, dict[str, str]],
) -> dict[str, Any]:
    added = sorted(after[k]["name"] for k in after if k not in before)
    removed = sorted(before[k]["name"] for k in before if k not in after)
    changed: list[dict[str, Any]] = []
    for k in sorted(set(before) & set(after)):
        vb, va = before[k], after[k]
        changes: dict[str, dict[str, str]] = {}
        for field in _VAR_DIFF_FIELDS:
            if vb[field] != va[field]:
                changes[field] = {"before": vb[field], "after": va[field]}
        if changes:
            changed.append({"name": va["name"], "changes": changes})
    return {"added": added, "removed": removed, "changed": changed}


def _extract_st_pous(proj: Project) -> dict[str, str]:
    """Map ST POU name to normalized UTF-8 ST body text."""
    out: dict[str, str] = {}
    for pou in proj.pous():
        if not any(sub == "StructuredText" and ep for ep, sub, _bn in pou.body_entries):
            continue
        try:
            _p, body = op_export_st(proj, pou.name)
        except Smc2Error:
            continue
        out[pou.name] = body
    return out


def _extract_ld_sections(proj: Project) -> dict[str, tuple[str, str, int, str]]:
    """Map ``pou/section`` to ``(pou, section, rung_count, formatted_text)``."""
    out: dict[str, tuple[str, str, int, str]] = {}
    for pou in proj.pous():
        for ep, sub, bname in pou.body_entries:
            if sub != "Ladder" or not ep:
                continue
            sec = bname or "Section0"
            try:
                data = op_export_ld(proj, pou.name, section=sec)
            except (Smc2Error, ValueError, KeyError):
                continue
            key = f"{pou.name}/{sec}"
            out[key] = (pou.name, sec, int(data["rung_count"]), _format_ld_export_text(data))
    return out


def _diff_axes(axes_a: list[AxisInfo], axes_b: list[AxisInfo]) -> dict[str, Any]:
    map_a = {a.name: a for a in axes_a}
    map_b = {a.name: a for a in axes_b}
    added = sorted(k for k in map_b if k not in map_a)
    removed = sorted(k for k in map_a if k not in map_b)
    changed: list[dict[str, Any]] = []
    for name in sorted(set(map_a) & set(map_b)):
        aa, ab = map_a[name], map_b[name]
        changes: dict[str, dict[str, str]] = {}
        for field in _AXIS_DIFF_FIELDS:
            vb = getattr(aa, field)
            va = getattr(ab, field)
            if vb != va:
                changes[field] = {"before": vb, "after": va}
        if changes:
            changed.append({"name": name, "changes": changes})
    return {"added": added, "removed": removed, "changed": changed}


def semantic_diff(proj_a: Project, proj_b: Project) -> dict[str, Any]:
    """Compute a JSON-serializable semantic diff between two ``.smc2`` projects."""
    meta_a = proj_a.project_metadata()
    meta_b = proj_b.project_metadata()
    ctrl_a = f"{meta_a['controller']} {meta_a['version']}".strip()
    ctrl_b = f"{meta_b['controller']} {meta_b['version']}".strip()

    # Variables
    glob_a, loc_a = _extract_var_maps(proj_a)
    glob_b, loc_b = _extract_var_maps(proj_b)
    global_diff = _diff_var_maps(glob_a, glob_b)
    local_diff: dict[str, dict[str, Any]] = {}
    for pou_name in sorted(set(loc_a) | set(loc_b)):
        d = _diff_var_maps(loc_a.get(pou_name, {}), loc_b.get(pou_name, {}))
        if d["added"] or d["removed"] or d["changed"]:
            local_diff[pou_name] = d

    # ST POUs
    st_a = _extract_st_pous(proj_a)
    st_b = _extract_st_pous(proj_b)
    st_added = sorted(k for k in st_b if k not in st_a)
    st_removed = sorted(k for k in st_a if k not in st_b)
    st_changed: list[dict[str, Any]] = []
    for pou_name in sorted(set(st_a) & set(st_b)):
        if st_a[pou_name] != st_b[pou_name]:
            udiff = list(
                difflib.unified_diff(
                    st_a[pou_name].splitlines(),
                    st_b[pou_name].splitlines(),
                    fromfile=f"a/{pou_name}.st",
                    tofile=f"b/{pou_name}.st",
                    lineterm="",
                )
            )
            st_changed.append({"pou": pou_name, "unified_diff": udiff})

    # LD sections
    ld_a = _extract_ld_sections(proj_a)
    ld_b = _extract_ld_sections(proj_b)
    ld_added = sorted(k for k in ld_b if k not in ld_a)
    ld_removed = sorted(k for k in ld_a if k not in ld_b)
    ld_changed: list[dict[str, Any]] = []
    for key in sorted(set(ld_a) & set(ld_b)):
        pou_name, sec_name, rungs_before, text_a = ld_a[key]
        _pb, _sb, rungs_after, text_b = ld_b[key]
        if text_a != text_b:
            udiff = list(
                difflib.unified_diff(
                    text_a.splitlines(),
                    text_b.splitlines(),
                    fromfile=f"a/{key}",
                    tofile=f"b/{key}",
                    lineterm="",
                )
            )
            ld_changed.append(
                {
                    "pou": pou_name,
                    "section": sec_name,
                    "rungs_before": rungs_before,
                    "rungs_after": rungs_after,
                    "unified_diff": udiff,
                }
            )

    # Axes
    axes_diff = _diff_axes(proj_a.axes(), proj_b.axes())

    has_changes = bool(
        ctrl_a != ctrl_b
        or global_diff["added"]
        or global_diff["removed"]
        or global_diff["changed"]
        or local_diff
        or st_added
        or st_removed
        or st_changed
        or ld_added
        or ld_removed
        or ld_changed
        or axes_diff["added"]
        or axes_diff["removed"]
        or axes_diff["changed"]
    )

    result: dict[str, Any] = {
        "has_changes": has_changes,
        "variables": {"global": global_diff, "local": local_diff},
        "st_pous": {"added": st_added, "removed": st_removed, "changed": st_changed},
        "ld_sections": {"added": ld_added, "removed": ld_removed, "changed": ld_changed},
        "axes": axes_diff,
    }
    if ctrl_a != ctrl_b:
        result["controller"] = {"before": ctrl_a, "after": ctrl_b}
    return result


def format_semantic_diff(diff: dict[str, Any]) -> str:
    """Format a :func:`semantic_diff` dict as concise human-readable text."""
    if not diff.get("has_changes"):
        return "No semantic differences found."

    lines: list[str] = []

    ctrl = diff.get("controller")
    if ctrl:
        lines.append(f"Controller: {ctrl['before']!r} -> {ctrl['after']!r}")

    def _fmt_var_section(title: str, sec: dict[str, Any]) -> None:
        if not (sec["added"] or sec["removed"] or sec["changed"]):
            return
        lines.append(title)
        for name in sec["added"]:
            lines.append(f"  + {name}")
        for name in sec["removed"]:
            lines.append(f"  - {name}")
        for item in sec["changed"]:
            parts = [f"{f}: {c['before']!r} -> {c['after']!r}" for f, c in item["changes"].items()]
            lines.append(f"  ~ {item['name']} ({', '.join(parts)})")

    _fmt_var_section("Global Variables:", diff["variables"]["global"])
    for pou_name, sec in diff["variables"]["local"].items():
        _fmt_var_section(f"Local Variables ({pou_name}):", sec)

    st = diff["st_pous"]
    if st["added"] or st["removed"] or st["changed"]:
        lines.append("ST POUs:")
        for name in st["added"]:
            lines.append(f"  + {name}")
        for name in st["removed"]:
            lines.append(f"  - {name}")
        for item in st["changed"]:
            lines.append(f"  ~ {item['pou']}")
            for uline in item["unified_diff"]:
                lines.append(f"    {uline}")

    ld = diff["ld_sections"]
    if ld["added"] or ld["removed"] or ld["changed"]:
        lines.append("LD Sections:")
        for key in ld["added"]:
            lines.append(f"  + {key}")
        for key in ld["removed"]:
            lines.append(f"  - {key}")
        for item in ld["changed"]:
            lines.append(
                f"  ~ {item['pou']}/{item['section']} "
                f"(rungs: {item['rungs_before']} -> {item['rungs_after']})"
            )
            for uline in item["unified_diff"]:
                lines.append(f"    {uline}")

    ax = diff["axes"]
    if ax["added"] or ax["removed"] or ax["changed"]:
        lines.append("Axes:")
        for name in ax["added"]:
            lines.append(f"  + {name}")
        for name in ax["removed"]:
            lines.append(f"  - {name}")
        for item in ax["changed"]:
            parts = [f"{f}: {c['before']!r} -> {c['after']!r}" for f, c in item["changes"].items()]
            lines.append(f"  ~ {item['name']} ({', '.join(parts)})")

    return "\n".join(lines)
