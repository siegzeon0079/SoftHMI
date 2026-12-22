"""Offline HMI-to-``.smc2`` tag-contract checker (zero Qt dependencies)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from .models import Project, Smc2Error, Var
from .slwd import parse_slwd_variables


def _load_tag_profiles() -> tuple[dict[str, dict[str, str]], str]:
    """Import ``TAG_PROFILES`` and ``DEFAULT_TAG_PROFILE`` from ``src/tag_profiles.py``."""
    src_dir = Path(__file__).resolve().parent.parent.parent / "src"
    if src_dir.is_dir() and str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))
    try:
        from tag_profiles import DEFAULT_TAG_PROFILE, TAG_PROFILES
    except ImportError as exc:
        raise Smc2Error(f"Could not import tag_profiles from {src_dir}: {exc}") from exc
    return TAG_PROFILES, DEFAULT_TAG_PROFILE


def _is_published(publication: str) -> bool:
    """Return True when ``publication`` represents an active network publication."""
    pub = (publication or "").strip().lower()
    return bool(pub) and pub not in ("nopublication", "donotpublish", "do not publish")


def _load_config_overrides(config_path: Path) -> tuple[str | None, dict[str, str]]:
    """Read optional SoftHMI JSON config and extract ``tag_profile`` and tag overrides."""
    path = Path(config_path)
    if not path.is_file():
        raise Smc2Error(f"Config file not found: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise Smc2Error(f"Invalid config JSON in {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise Smc2Error(f"Config JSON in {path} must be an object.")

    cfg_profile_raw = raw.get("tag_profile")
    cfg_profile = cfg_profile_raw.strip() if isinstance(cfg_profile_raw, str) and cfg_profile_raw.strip() else None

    overrides: dict[str, str] = {}
    for dict_key in ("tags", "tag_map"):
        section = raw.get(dict_key)
        if section is None:
            continue
        if not isinstance(section, dict):
            raise Smc2Error(f"Config key '{dict_key}' in {path} must be an object.")
        for k, v in section.items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                overrides[k.strip()] = v.strip()
    return cfg_profile, overrides


def _collect_project_vars(proj: Project) -> tuple[dict[str, Var], dict[str, tuple[Var, str]]]:
    """Index global and POU-local variables (XML and ``[SLWD]``) case-insensitively."""
    globals_map: dict[str, Var] = {}
    locals_map: dict[str, tuple[Var, str]] = {}

    for tbl in proj.tables():
        if tbl.is_global:
            # Handle both XML tables and [SLWD] tables containing global vars.
            if tbl.is_slwd:
                slwd_rows = parse_slwd_variables(tbl.text)
                for row in slwd_rows:
                    if row.get("Group") != "VAR_GLOBAL":
                        continue
                    name = row.get("Name", "").strip()
                    if not name:
                        continue
                    key = name.lower()
                    if key not in globals_map:
                        globals_map[key] = Var(
                            name=name,
                            data_type=row.get("Data Type", ""),
                            publication=row.get("Network Publish", ""),
                            group="VAR_GLOBAL",
                            initial=row.get("Initial Value", ""),
                            comment=row.get("Comment", ""),
                            is_system=name.startswith("_"),
                            span=(0, 0),
                            attrs=dict(row),
                        )
            else:
                for var in tbl.vars:
                    key = var.name.lower()
                    if key and key not in globals_map:
                        globals_map[key] = var
        else:
            pou_label = tbl.pou_name or Path(tbl.entry).stem
            if tbl.is_slwd:
                slwd_rows = parse_slwd_variables(tbl.text)
                for row in slwd_rows:
                    grp = row.get("Group", "")
                    if grp == "VAR_EXTERNAL":
                        continue
                    name = row.get("Name", "").strip()
                    if not name:
                        continue
                    key = name.lower()
                    if key not in locals_map:
                        locals_map[key] = (
                            Var(
                                name=name,
                                data_type=row.get("Data Type", ""),
                                publication=row.get("Network Publish", ""),
                                group=grp,
                                initial=row.get("Initial Value", ""),
                                comment=row.get("Comment", ""),
                                is_system=name.startswith("_"),
                                span=(0, 0),
                                attrs=dict(row),
                            ),
                            pou_label,
                        )
            else:
                for var in tbl.vars:
                    if var.group == "VAR_EXTERNAL":
                        continue
                    key = var.name.lower()
                    if key and key not in locals_map:
                        locals_map[key] = (var, pou_label)

    return globals_map, locals_map


def check_contract(
    proj: Project,
    *,
    profile: str | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Validate that expected HMI tags exist and are published in ``proj``.

    Returns a structured dictionary suitable for CLI formatting or JSON export.
    """
    tag_profiles, default_profile = _load_tag_profiles()

    cfg_profile: str | None = None
    overrides: dict[str, str] = {}
    if config_path is not None:
        cfg_profile, overrides = _load_config_overrides(Path(config_path))

    resolved_profile = profile if profile is not None else (cfg_profile or default_profile)
    if resolved_profile not in tag_profiles:
        available = ", ".join(sorted(tag_profiles))
        raise Smc2Error(f"Unknown tag profile '{resolved_profile}'. Available: {available}.")

    expected_tags: dict[str, str] = dict(tag_profiles[resolved_profile])
    if overrides:
        expected_tags.update(overrides)

    globals_map, locals_map = _collect_project_vars(proj)

    published: list[str] = []
    unpublished: list[str] = []
    local_only: list[str] = []
    missing: list[str] = []
    entries: list[dict[str, str]] = []

    for logical_key, expected_tag in expected_tags.items():
        lookup = expected_tag.lower()
        if lookup in globals_map:
            var = globals_map[lookup]
            if _is_published(var.publication):
                status = "published"
                published.append(expected_tag)
            else:
                status = "unpublished"
                unpublished.append(expected_tag)
            entries.append(
                {
                    "logical_key": logical_key,
                    "expected_tag": expected_tag,
                    "actual_tag": var.name,
                    "data_type": var.data_type,
                    "publication": var.publication,
                    "status": status,
                }
            )
        elif lookup in locals_map:
            var, _pou_label = locals_map[lookup]
            local_only.append(expected_tag)
            entries.append(
                {
                    "logical_key": logical_key,
                    "expected_tag": expected_tag,
                    "actual_tag": var.name,
                    "data_type": var.data_type,
                    "publication": var.publication,
                    "status": "local_only",
                }
            )
        else:
            missing.append(expected_tag)
            entries.append(
                {
                    "logical_key": logical_key,
                    "expected_tag": expected_tag,
                    "actual_tag": "",
                    "data_type": "",
                    "publication": "",
                    "status": "missing",
                }
            )

    return {
        "profile": resolved_profile,
        "total": len(entries),
        "published_count": len(published),
        "ok": not (unpublished or local_only or missing),
        "published": published,
        "unpublished": unpublished,
        "local_only": local_only,
        "missing": missing,
        "entries": entries,
    }


def format_contract_report(report: dict[str, Any]) -> str:
    """Format a :func:`check_contract` report dictionary for human-readable CLI output."""
    status_label = "OK" if report.get("ok") else "MISMATCH"
    lines = [
        f"Contract Check [{status_label}] — profile: {report['profile']} "
        f"({report['published_count']}/{report['total']} published)"
    ]
    for label, key in (
        ("Unpublished globals", "unpublished"),
        ("Local-only variables", "local_only"),
        ("Missing tags", "missing"),
    ):
        items = report.get(key) or []
        if items:
            lines.append(f"  {label} ({len(items)}): {', '.join(items)}")
    if report.get("ok"):
        lines.append("  All expected HMI tags are present in VAR_GLOBAL and published.")
    return "\n".join(lines)
