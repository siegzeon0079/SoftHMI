"""Offline inspector and generator for Sysmac Studio ``.smc2`` project files.

An ``.smc2`` file is an archive of Sysmac Studio project entries. This tool can
inspect and patch variable tables or replace a Ladder section; it does not edit ST
POU bodies.

* The source project is never modified. Every editing command writes a NEW file
  (``-o``) and refuses to overwrite anything unless ``--force`` is given.
* Every archive entry that is not edited is copied byte-for-byte.
* Variable-table XML is patched textually (no re-serialisation), preserving formatting,
  BOM and Sysmac's unusual ``\\r\\r\\n`` line endings. Generated Ladder sections are
  structurally validated offline, but still require a Sysmac Studio build (F7).

Commands::

    python tools/smc2_tool.py info    project.smc2
    python tools/smc2_tool.py list    project.smc2 [--scope global|local] [--published]
    python tools/smc2_tool.py publish project.smc2 -o out.smc2 NAME [NAME ...]
    python tools/smc2_tool.py sync    project.smc2 -o out.smc2 --tsv sysmac_plc/TestLadder_GlobalVariables.tsv
    python tools/smc2_tool.py build-ladder baseline.smc2 -o out.smc2 --template 3wire-servo
    python tools/smc2_tool.py verify  project.smc2 [other.smc2]

``sync`` makes every variable in the TSV a published global: existing globals are
re-published, POU-local variables of elementary type are *promoted* (moved to the globals; the POU
keeps a ``VAR_EXTERNAL`` reference so the ladder still resolves the name), and missing ones are created.

``build-ladder`` replaces the selected Ladder section and updates the declarations
needed by its template; it does not generate or patch ST POU bodies.

IMPORTANT: always open the output in Sysmac Studio, run Build (F7), and keep the original.
``PublicationOnly`` is confirmed against Sysmac Studio v1.30 (and can still be overridden
with ``--publish-value``).
"""

from __future__ import annotations

import argparse
import html
import json
import math
import re
import sys
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    import defusedxml.ElementTree as ET
except ImportError:
    import xml.etree.ElementTree as ET  # noqa: S405


try:
    from tools.smc2.audit import (
        _SMC2_BARE_EDIT_RE,  # noqa: F401
        _SMC2_EXPLICIT_VERSION_RE,  # noqa: F401
        audit_project,  # noqa: F401
        catalog_smc2_directory,  # noqa: F401
        diff_archives,  # noqa: F401
        parse_smc2_sample_name,  # noqa: F401
        verify_archive,  # noqa: F401
    )
    from tools.smc2.axes import (
        SHARED_STATION_GLOBAL_NAMES,  # noqa: F401
        _apply_axis_xml_updates,  # noqa: F401
        _format_compact_number,  # noqa: F401
        _get_axis_xml_options,  # noqa: F401
        _get_axis_xml_value,  # noqa: F401
        _parse_axis_number,  # noqa: F401
        _prefix_axis_tag,  # noqa: F401
        _set_axis_xml_field,  # noqa: F401
        generate_multiaxis_tsv,  # noqa: F401
        op_add_axis,  # noqa: F401
        op_set_axis,  # noqa: F401
    )
    from tools.smc2.ld_builders import (
        LadderBuilder,  # noqa: F401
        NdjsonLadderBuilder,  # noqa: F401
        _normalize_contact,  # noqa: F401
        _normalize_pin,  # noqa: F401
        _xml_text,  # noqa: F401
    )
    from tools.smc2.models import (
        _AXIS_COUNT_MODE_ENUM_TO_NAME,  # noqa: F401
        _AXIS_COUNT_MODE_NAME_TO_ENUM,  # noqa: F401
        _AXIS_SOFT_LIMIT_ENUM_TO_NAME,  # noqa: F401
        _AXIS_SOFT_LIMIT_NAME_TO_ENUM,  # noqa: F401
        _AXIS_TYPE_ENUM_TO_NAME,  # noqa: F401
        _AXIS_TYPE_NAME_TO_ENUM,  # noqa: F401
        _AXIS_UNIT_ENUM_TO_NAME,  # noqa: F401
        _AXIS_UNIT_NAME_TO_ENUM,  # noqa: F401
        _AXIS_UNIT_VALUE2_TAGS,  # noqa: F401
        _AXIS_USE_ENUM_TO_NAME,  # noqa: F401
        _AXIS_USE_NAME_TO_ENUM,  # noqa: F401
        ATTR_RE,  # noqa: F401
        DEFAULT_PUBLISH_VALUE,  # noqa: F401
        ELEMENTARY_TYPES,  # noqa: F401
        GROUP_RE,  # noqa: F401
        MAX_SMC2_TOTAL_BYTES,  # noqa: F401
        MAX_SMC2_XML_ENTRY_BYTES,  # noqa: F401
        PUBLISH_TEXT_TO_XML,  # noqa: F401
        VAR_RE,  # noqa: F401
        AxisInfo,  # noqa: F401
        PouInfo,  # noqa: F401
        Project,  # noqa: F401
        Smc2Error,  # noqa: F401
        Var,  # noqa: F401
        VarTable,  # noqa: F401
        _parse_vars,  # noqa: F401
        _read_zip_member_bounded,  # noqa: F401
        _safe_xml_fromstring,  # noqa: F401
    )
    from tools.smc2.slwd import (
        _parse_slwd_kv_line,  # noqa: F401
        _parse_slwd_var_objects,  # noqa: F401
        _slwd_uses_kv_syntax,  # noqa: F401
        is_slwd_text,  # noqa: F401
        parse_slwd_variables,  # noqa: F401
        patch_slwd_variables,  # noqa: F401
        remove_slwd_variables,  # noqa: F401
    )
except ImportError:
    from smc2.audit import (
        _SMC2_BARE_EDIT_RE,  # noqa: F401
        _SMC2_EXPLICIT_VERSION_RE,  # noqa: F401
        audit_project,  # noqa: F401
        catalog_smc2_directory,  # noqa: F401
        diff_archives,  # noqa: F401
        parse_smc2_sample_name,  # noqa: F401
        verify_archive,  # noqa: F401
    )
    from smc2.axes import (
        SHARED_STATION_GLOBAL_NAMES,  # noqa: F401
        _apply_axis_xml_updates,  # noqa: F401
        _format_compact_number,  # noqa: F401
        _get_axis_xml_options,  # noqa: F401
        _get_axis_xml_value,  # noqa: F401
        _parse_axis_number,  # noqa: F401
        _prefix_axis_tag,  # noqa: F401
        _set_axis_xml_field,  # noqa: F401
        generate_multiaxis_tsv,  # noqa: F401
        op_add_axis,  # noqa: F401
        op_set_axis,  # noqa: F401
    )
    from smc2.ld_builders import (
        LadderBuilder,  # noqa: F401
        NdjsonLadderBuilder,  # noqa: F401
        _normalize_contact,  # noqa: F401
        _normalize_pin,  # noqa: F401
        _xml_text,  # noqa: F401
    )
    from smc2.models import (
        _AXIS_COUNT_MODE_ENUM_TO_NAME,  # noqa: F401
        _AXIS_COUNT_MODE_NAME_TO_ENUM,  # noqa: F401
        _AXIS_SOFT_LIMIT_ENUM_TO_NAME,  # noqa: F401
        _AXIS_SOFT_LIMIT_NAME_TO_ENUM,  # noqa: F401
        _AXIS_TYPE_ENUM_TO_NAME,  # noqa: F401
        _AXIS_TYPE_NAME_TO_ENUM,  # noqa: F401
        _AXIS_UNIT_ENUM_TO_NAME,  # noqa: F401
        _AXIS_UNIT_NAME_TO_ENUM,  # noqa: F401
        _AXIS_UNIT_VALUE2_TAGS,  # noqa: F401
        _AXIS_USE_ENUM_TO_NAME,  # noqa: F401
        _AXIS_USE_NAME_TO_ENUM,  # noqa: F401
        ATTR_RE,  # noqa: F401
        DEFAULT_PUBLISH_VALUE,  # noqa: F401
        ELEMENTARY_TYPES,  # noqa: F401
        GROUP_RE,  # noqa: F401
        MAX_SMC2_TOTAL_BYTES,  # noqa: F401
        MAX_SMC2_XML_ENTRY_BYTES,  # noqa: F401
        PUBLISH_TEXT_TO_XML,  # noqa: F401
        VAR_RE,  # noqa: F401
        AxisInfo,  # noqa: F401
        PouInfo,  # noqa: F401
        Project,  # noqa: F401
        Smc2Error,  # noqa: F401
        Var,  # noqa: F401
        VarTable,  # noqa: F401
        _parse_vars,  # noqa: F401
        _read_zip_member_bounded,  # noqa: F401
        _safe_xml_fromstring,  # noqa: F401
    )
    from smc2.slwd import (
        _parse_slwd_kv_line,  # noqa: F401
        _parse_slwd_var_objects,  # noqa: F401
        _slwd_uses_kv_syntax,  # noqa: F401
        is_slwd_text,  # noqa: F401
        parse_slwd_variables,  # noqa: F401
        patch_slwd_variables,  # noqa: F401
        remove_slwd_variables,  # noqa: F401
    )


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _attr(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _is_supported_type(dtype: str) -> bool:
    return dtype in ELEMENTARY_TYPES or bool(re.fullmatch(r"STRING\[\d+\]", dtype))


def _collect_existing_ids(proj: Project) -> set[str]:
    used: set[str] = set()
    for tbl in proj.tables():
        for var in tbl.vars:
            vid = var.attrs.get("Id", "").strip()
            if vid:
                used.add(vid.lower())
    return used


def _fresh_uuid(used_ids: set[str]) -> str:
    while True:
        cand = str(uuid.uuid4())
        if cand.lower() not in used_ids:
            used_ids.add(cand.lower())
            return cand


def _new_global_element(
    name: str,
    dtype: str,
    initial: str,
    comment: str,
    publication: str,
    retain: bool = False,
    constant: bool = False,
    template: str | None = None,
    var_id: str | None = None,
) -> str:
    new_id = var_id or str(uuid.uuid4())
    if template:
        updates = {
            "DataTypeName": dtype,
            "Name": name,
            "Address": "",
            "Length": "",
            "Retained": str(retain).lower(),
            "InitialValue": initial,
            "Comment": comment,
            "NetworkPublication": publication,
            "IsReadOnlyNetwork": "false",
            "Edge": "NoEdge",
            "Id": new_id,
            "Order": "",
            "IsControllerVariable": "false",
            "IsReadOnly": "false",
            "IsConstant": str(constant).lower(),
            "Group": "VAR_GLOBAL",
            "IsAddedInOnlineEdit": "false",
            "InitialValueArrayLength": "",
        }
        elem = template
        for key, value in updates.items():
            pattern = re.compile(rf'(\b{key}=")[^"]*(")')
            if pattern.search(elem):
                val = _attr(value)
                elem = pattern.sub(lambda m, v=val: m.group(1) + v + m.group(2), elem, count=1)
        return elem
    return (
        f'<Variable DataTypeName="{_attr(dtype)}" Name="{_attr(name)}" Address="" Length="" '
        f'Retained="{str(retain).lower()}" InitialValue="{_attr(initial)}" Comment="{_attr(comment)}" '
        f'NetworkPublication="{_attr(publication)}" IsReadOnlyNetwork="false" Edge="NoEdge" '
        f'Id="{new_id}" Order="" IsControllerVariable="false" IsReadOnly="false" '
        f'IsConstant="{str(constant).lower()}" Group="VAR_GLOBAL" IsAddedInOnlineEdit="false" '
        f'InitialValueArrayLength="" />'
    )


def _set_attrs(element: str, **changes: str) -> str:
    for key, value in changes.items():
        pattern = re.compile(rf'(\b{key}=")[^"]*(")')
        if not pattern.search(element):
            raise Smc2Error(f"Variable element has no {key} attribute: {element[:80]}")
        val = _attr(value)
        element = pattern.sub(lambda m, v=val: m.group(1) + v + m.group(2), element, count=1)
    return element


def _separator(text: str, var: Var) -> str:
    """Whitespace (incl. Sysmac's odd line endings) that precedes ``var``'s element."""
    before = text[: var.span[0]]
    m = re.search(r"(\s*)$", before)
    return m.group(1) if m else "\r\n"


def read_tsv(path: Path) -> list[dict[str, str]]:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    if not lines:
        raise Smc2Error(f"{path} is empty")
    header = [h.strip() for h in lines[0].split("\t")]
    need = {"Name", "Data Type", "Network Publish"}
    if not need <= set(header):
        raise Smc2Error(f"{path} must have columns {sorted(need)}; found {header}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        cells = line.split("\t")
        cells += [""] * (len(header) - len(cells))
        rows.append(dict(zip(header, (c.strip() for c in cells), strict=False)))
    return rows


def _publication_xml(tsv_value: str, publish_value: str) -> str:
    key = tsv_value.strip().lower()
    if key == "publish only":
        return publish_value
    if key in ("do not publish", "", "nopublication"):
        return "NoPublication"
    raise Smc2Error(f"Unsupported Network Publish value '{tsv_value}' (only 'Publish Only' / 'Do not publish').")


# ---------------------------------------------------------------------------
# operations
# ---------------------------------------------------------------------------
def op_unpublish(proj: Project, names: list[str]) -> list[str]:
    """Set ``NetworkPublication="NoPublication"`` on named global variables (XML or ``[SLWD]``)."""
    if not names:
        raise Smc2Error("At least one variable name is required.")
    for n in names:
        if n.startswith("_"):
            raise Smc2Error(f"Refusing to unpublish system variable '{n}'.")

    wanted = {n.lower() for n in names}
    if not any(not t.is_slwd for t in proj.tables()):
        slwd = _resolve_slwd_table(proj, "global", None)
        g_rows = {
            r["Name"].lower(): r
            for r in parse_slwd_variables(slwd["text"])
            if r["Group"] == "VAR_GLOBAL"
        }
        missing = wanted - set(g_rows)
        if missing:
            raise Smc2Error("Not found in global variables: " + ", ".join(sorted(missing)))
        updates = [
            {
                "Name": g_rows[k]["Name"],
                "Data Type": g_rows[k]["Data Type"],
                "Initial Value": g_rows[k].get("Initial Value", ""),
                "Network Publish": "NoPublication",
                "Comment": g_rows[k].get("Comment", ""),
            }
            for k in sorted(wanted)
        ]
        patched = patch_slwd_variables(slwd["text"], "VAR_GLOBAL", updates, update=True)
        _store_slwd(proj, slwd["entry"], patched, slwd["bom"])
        return [f"unpublished {g_rows[k]['Name']}" for k in sorted(wanted)]

    table = proj.global_table()
    text = table.text
    log: list[str] = []
    found: set[str] = set()
    for var in reversed(table.vars):
        if var.name.lower() in wanted:
            if var.is_system:
                raise Smc2Error(f"Refusing to unpublish system variable '{var.name}'.")
            found.add(var.name.lower())
            elem = text[var.span[0]: var.span[1]]
            new = _set_attrs(elem, NetworkPublication="NoPublication")
            text = text[: var.span[0]] + new + text[var.span[1]:]
            log.append(f"unpublished {var.name}")
    missing = wanted - found
    if missing:
        raise Smc2Error("Not found in global variables: " + ", ".join(sorted(missing)))
    proj._store(table, text)
    return log


def op_publish(proj: Project, names: list[str], publish_value: str) -> list[str]:
    table = proj.global_table()
    wanted = {n.lower() for n in names}
    if table.is_slwd:
        g_rows = {
            r["Name"].lower(): r
            for r in parse_slwd_variables(table.text)
            if r["Group"] == "VAR_GLOBAL"
        }
        missing = wanted - set(g_rows)
        if missing:
            raise Smc2Error("Not found in global variables: " + ", ".join(sorted(missing)))
        updates = [
            {
                "Name": g_rows[k]["Name"],
                "Data Type": g_rows[k]["Data Type"],
                "Initial Value": g_rows[k].get("Initial Value", ""),
                "Network Publish": publish_value,
                "Comment": g_rows[k].get("Comment", ""),
            }
            for k in sorted(wanted)
        ]
        patched = patch_slwd_variables(table.text, "VAR_GLOBAL", updates, update=True)
        proj._store(table, patched)
        return [f"published {g_rows[k]['Name']}" for k in sorted(wanted)]
    text = table.text
    log: list[str] = []
    found: set[str] = set()
    for var in reversed(table.vars):  # edit back-to-front so spans stay valid
        if var.name.lower() in wanted:
            found.add(var.name.lower())
            elem = text[var.span[0]: var.span[1]]
            new = _set_attrs(elem, NetworkPublication=publish_value)
            text = text[: var.span[0]] + new + text[var.span[1]:]
            log.append(f"published {var.name}")
    missing = wanted - found
    if missing:
        raise Smc2Error("Not found in global variables: " + ", ".join(sorted(missing)))
    proj._store(table, text)
    return log


def _new_external_element(
    name: str,
    dtype: str,
    comment: str = "",
    *,
    constant: bool = False,
    template: str | None = None,
    var_id: str | None = None,
) -> str:
    new_id = var_id or str(uuid.uuid4())
    if template:
        updates = {
            "DataTypeName": dtype,
            "Name": name,
            "Address": "",
            "Length": "",
            "Retained": "false",
            "InitialValue": "",
            "Comment": comment,
            "NetworkPublication": "NoPublication",
            "IsReadOnlyNetwork": "false",
            "Edge": "NoEdge",
            "Id": new_id,
            "Order": "",
            "IsControllerVariable": "false",
            "IsReadOnly": "false",
            "IsConstant": str(constant).lower(),
            "Group": "VAR_EXTERNAL",
            "IsAddedInOnlineEdit": "false",
            "InitialValueArrayLength": "",
        }
        elem = template
        for key, value in updates.items():
            pattern = re.compile(rf'(\b{key}=")[^"]*(")')
            if pattern.search(elem):
                val = _attr(value)
                elem = pattern.sub(lambda m, v=val: m.group(1) + v + m.group(2), elem, count=1)
        return elem
    return (
        f'<Variable DataTypeName="{_attr(dtype)}" Name="{_attr(name)}" Address="" Length="" '
        f'Retained="false" InitialValue="" Comment="{_attr(comment)}" '
        f'NetworkPublication="NoPublication" IsReadOnlyNetwork="false" Edge="NoEdge" '
        f'Id="{new_id}" Order="" IsControllerVariable="false" IsReadOnly="false" '
        f'IsConstant="{str(constant).lower()}" Group="VAR_EXTERNAL" IsAddedInOnlineEdit="false" '
        f'InitialValueArrayLength="" />'
    )


def _collect_ladder_variables(proj: Project) -> set[str]:
    """Return lowercase base variable names referenced in any LadderDiagram XML in ``proj``."""
    names: set[str] = set()
    for info in proj.infos:
        if not info.filename.lower().endswith(".xml"):
            continue
        raw = proj.edited.get(info.filename, proj.data[info.filename])
        txt = raw.decode("utf-8-sig", errors="ignore")
        if "<LadderDiagram" not in txt:
            continue
        try:
            root = _safe_xml_fromstring(raw)
        except ET.ParseError:
            continue
        for el in root.findall(".//Variable"):
            val = (el.text or "").strip()
            if val:
                base = val.split(".", 1)[0].split("[", 1)[0].strip()
                if base:
                    names.add(base.lower())
    return names


def _sync_var_external(
    proj: Project,
    target_names: set[str] | None = None,
    *,
    local_entry: str | None = None,
) -> list[str]:
    """Mirror user ``VAR_GLOBAL`` variables into ``Program0``'s ``VAR_EXTERNAL`` group.

    Excludes system ``_EC_*`` / controller variables (``is_system`` or leading ``_``).
    """
    log: list[str] = []
    gtable = proj.global_table()
    ltables = proj.local_tables()
    if not ltables:
        raise Smc2Error("No POU local variable table found for VAR_EXTERNAL sync.")

    if local_entry is not None:
        lt = next((t for t in ltables if t.entry == local_entry), None)
        if lt is None:
            raise Smc2Error(f"Local variable table '{local_entry}' not found.")
    else:
        lt = next((t for t in ltables if "VAR_EXTERNAL" in t.text), ltables[0])

    used_ids = _collect_existing_ids(proj)
    globals_by_name: dict[str, Var] = {
        v.name.lower(): v
        for v in gtable.vars
        if not v.is_system and not v.name.startswith("_")
    }
    existing_local = {v.name.lower(): v for v in lt.vars}

    wanted_lower: set[str] = set()
    if target_names:
        wanted_lower |= {n.lower() for n in target_names}
    wanted_lower |= _collect_ladder_variables(proj)

    to_add: list[Var] = []
    for key in sorted(wanted_lower):
        if key.startswith("_ec_") or key.startswith("_"):
            continue
        gvar = globals_by_name.get(key)
        if gvar is None:
            continue
        if key in existing_local:
            continue
        to_add.append(gvar)

    if not to_add:
        log.append(f"VAR_EXTERNAL up to date in {lt.entry.split('/')[-1]}")
        return log

    ltext = lt.text
    nl = "\r\r\n" if "\r\r\n" in ltext else ("\r\n" if "\r\n" in ltext else "\n")
    ext_vars = [v for v in lt.vars if v.group == "VAR_EXTERNAL"]
    template = ltext[ext_vars[-1].span[0]: ext_vars[-1].span[1]] if ext_vars else (
        ltext[lt.vars[-1].span[0]: lt.vars[-1].span[1]] if lt.vars else None
    )

    new_elems = [
        _new_external_element(
            gvar.name,
            gvar.data_type,
            gvar.comment,
            constant=gvar.attrs.get("IsConstant") == "true",
            template=template,
            var_id=_fresh_uuid(used_ids),
        )
        for gvar in to_add
    ]

    ext_group_re = re.compile(
        r'(<VariableGroup\b[^>]*\bName="VAR_EXTERNAL"[^>]*?)(/>|>.*?</VariableGroup>)',
        re.DOTALL,
    )
    m = ext_group_re.search(ltext)
    if m:
        if m.group(2) == "/>":
            sep = f"{nl}    "
            replacement = f"{m.group(1)}>{sep}" + sep.join(new_elems) + f"{nl}  </VariableGroup>"
            ltext = ltext[: m.start()] + replacement + ltext[m.end():]
        else:
            if ext_vars:
                last_ext = ext_vars[-1]
                sep = _separator(ltext, last_ext)
                insert_at = last_ext.span[1]
                ltext = ltext[:insert_at] + "".join(sep + e for e in new_elems) + ltext[insert_at:]
            else:
                close_idx = ltext.rfind("</VariableGroup>", m.start(), m.end())
                sep = f"{nl}    "
                ltext = ltext[:close_idx] + "".join(sep + e for e in new_elems) + nl + "  " + ltext[close_idx:]
    else:
        data_close = ltext.rfind("</data>")
        if data_close == -1:
            raise Smc2Error(f"Malformed local variable XML (missing </data>) in {lt.entry}")
        sep = f"{nl}    "
        block = (
            f'  <VariableGroup Name="VAR_EXTERNAL" Attribute="External" ViewType="ExternalGroup">{sep}'
            + sep.join(new_elems)
            + f"{nl}  </VariableGroup>{nl}"
        )
        ltext = ltext[:data_close] + block + ltext[data_close:]

    proj._store(lt, ltext)
    for gvar in to_add:
        log.append(f"added VAR_EXTERNAL {gvar.name} ({gvar.data_type}) in {lt.entry.split('/')[-1]}")
    return log


def op_sync(
    proj: Project,
    rows: list[dict[str, str]],
    publish_value: str,
    *,
    scope: str = "global",
    pou: str | None = None,
) -> list[str]:
    if scope not in ("global", "external", "all"):
        raise Smc2Error(f"Invalid sync scope '{scope}' (expected global, external, or all).")

    log: list[str] = []
    if scope in ("global", "all"):
        log.extend(_op_sync_global(proj, rows, publish_value))
    if scope in ("external", "all"):
        local_entry = proj.pou_var_table(pou).entry if pou else None
        row_names = {r["Name"] for r in rows if r.get("Name")}
        log.extend(_sync_var_external(proj, row_names, local_entry=local_entry))
    return log


def _op_sync_global(proj: Project, rows: list[dict[str, str]], publish_value: str) -> list[str]:
    log: list[str] = []
    gtable = proj.global_table()
    gtext = gtable.text
    used_ids = _collect_existing_ids(proj)
    globals_by_name = {v.name.lower(): v for v in gtable.vars}
    locals_by_name: dict[str, list[tuple[VarTable, Var]]] = {}
    for lt in proj.local_tables():
        for v in lt.vars:
            if v.group == "VAR_EXTERNAL":
                continue  # reference to a global declared in this POU, not a real local
            locals_by_name.setdefault(v.name.lower(), []).append((lt, v))

    seen: set[str] = set()
    for row in rows:
        key = row["Name"].lower()
        if key in seen:
            raise Smc2Error(f"Duplicate name in TSV: {row['Name']}")
        seen.add(key)
        g = globals_by_name.get(key)
        l_entries = locals_by_name.get(key, [])
        if len(l_entries) > 1:
            pou_names = ", ".join(t_entry.entry.split("/")[-1] for t_entry, _ in l_entries)
            raise Smc2Error(
                f"{row['Name']} is declared as a local variable in multiple POUs ({pou_names}); "
                "resolve in Sysmac Studio first."
            )
        l_entry = l_entries[0] if l_entries else None
        if g is not None and l_entry is not None:
            raise Smc2Error(f"{row['Name']} exists as both a global and a POU local; resolve in Sysmac Studio first.")
        if g is not None and g.is_system:
            raise Smc2Error(f"{row['Name']} is a system variable and cannot be redefined.")
        dtype = row["Data Type"]
        if g is not None and g.data_type != dtype:
            raise Smc2Error(f"{row['Name']}: type mismatch (project {g.data_type}, TSV {dtype}).")
        if l_entry is not None and l_entry[1].data_type != dtype:
            raise Smc2Error(f"{row['Name']}: type mismatch (local {l_entry[1].data_type}, TSV {dtype}).")
        if g is None and not _is_supported_type(dtype):
            raise Smc2Error(f"{row['Name']}: only elementary or STRING[N] types are supported, got {dtype}.")

    publications = {r["Name"].lower(): _publication_xml(r["Network Publish"], publish_value) for r in rows}
    rows_by_name = {r["Name"].lower(): r for r in rows}

    # 1) re-publish existing globals (back-to-front)
    for var in sorted((v for v in gtable.vars if v.name.lower() in rows_by_name), key=lambda v: -v.span[0]):
        pub = publications[var.name.lower()]
        if var.publication != pub:
            elem = gtext[var.span[0]: var.span[1]]
            gtext = gtext[: var.span[0]] + _set_attrs(elem, NetworkPublication=pub) + gtext[var.span[1]:]
            log.append(f"republished global {var.name} -> {pub}")
        else:
            log.append(f"unchanged global {var.name}")

    # 2) promote locals + create missing; collect new elements in TSV order
    global_template = gtext[gtable.vars[-1].span[0]: gtable.vars[-1].span[1]] if gtable.vars else None
    new_elems: list[str] = []
    removals: dict[str, list[Var]] = {}
    for row in rows:
        key = row["Name"].lower()
        if key in globals_by_name:
            continue
        pub = publications[key]
        comment = row.get("Comment", "")
        if key in locals_by_name:
            lt, lv = locals_by_name[key][0]
            initial = row.get("Initial Value", "") or lv.initial
            local_template = lt.text[lv.span[0]: lv.span[1]]
            new_elems.append(
                _new_global_element(
                    row["Name"],
                    lv.data_type,
                    initial,
                    comment or lv.comment,
                    pub,
                    retain=lv.attrs.get("Retained") == "true",
                    template=local_template,
                    var_id=_fresh_uuid(used_ids),
                )
            )
            removals.setdefault(lt.entry, []).append(lv)
            log.append(f"promoted local {row['Name']} -> global ({pub}), POU keeps an External reference")
        else:
            new_elems.append(
                _new_global_element(
                    row["Name"],
                    row["Data Type"],
                    row.get("Initial Value", ""),
                    comment,
                    pub,
                    template=global_template,
                    var_id=_fresh_uuid(used_ids),
                )
            )
            log.append(f"added global {row['Name']} ({row['Data Type']}, {pub})")

    if new_elems:
        if not gtable.vars:
            raise Smc2Error("Global table has no variables to copy formatting from.")
        # re-parse because republish edits shifted spans
        last = _parse_vars(gtext)[-1]
        sep = _separator(gtext, last)
        insert_at = last.span[1]
        gtext = gtext[:insert_at] + "".join(sep + e for e in new_elems) + gtext[insert_at:]
    proj._store(gtable, gtext)

    # 3) turn promoted locals into External references so the POU still resolves the names
    for entry, vars_ in removals.items():
        lt = next(t for t in proj.local_tables() if t.entry == entry)
        ltext = lt.text
        current = {v.name.lower(): v for v in _parse_vars(ltext)}
        for v in sorted((current[x.name.lower()] for x in vars_), key=lambda v: -v.span[0]):
            elem = ltext[v.span[0]: v.span[1]]
            ext = _set_attrs(elem, Group="VAR_EXTERNAL", InitialValue="", Comment="", Retained="false",
                             NetworkPublication="NoPublication", IsConstant="false")
            ltext = ltext[: v.span[0]] + ext + ltext[v.span[1]:]
        proj._store(lt, ltext)
    return log


def op_fix_section0(proj: Project) -> list[str]:
    """Surgically fix known Section0 ladder wiring bugs without altering GUIDs/formatting."""
    log: list[str] = []
    coil_re = re.compile(
        r'(<DiagramElement i:type="Coil">(?:(?!</DiagramElement>).)*?<Variable>)HMI_Cmd_MoveRel(</Variable>)',
        re.DOTALL,
    )
    var_elem_re = re.compile(
        r'<DiagramElement i:type="VariableElement">(?:(?!</DiagramElement>).)*?</DiagramElement>',
        re.DOTALL,
    )

    for info in proj.infos:
        if not info.filename.lower().endswith(".xml"):
            continue
        raw_bytes = proj.data[info.filename]
        raw_txt = raw_bytes.decode("utf-8-sig", errors="ignore")
        if "<LadderDiagram" not in raw_txt:
            continue

        updated = raw_txt
        changed = False

        # 1) Rung 4 HM.Done coil: HMI_Cmd_MoveRel -> Hm_D (never touches Contact elements)
        updated, coil_n = coil_re.subn(r"\g<1>Hm_D\g<2>", updated)
        if coil_n:
            changed = True
            log.append(f"fixed Rung 4 HM.Done coil: HMI_Cmd_MoveRel -> Hm_D ({coil_n}x)")

        # 2) Rung 5 MC_MoveRelative swapped Busy/Active pins: mv_Actv <-> mv_Bsy
        swapped_busy = False
        swapped_active = False

        def _swap_pin(m: re.Match[str]) -> str:
            nonlocal swapped_busy, swapped_active
            block = m.group(0)
            if "<Name>Busy</Name>" in block and "<Variable>mv_Actv</Variable>" in block:
                swapped_busy = True
                return block.replace("<Variable>mv_Actv</Variable>", "<Variable>mv_Bsy</Variable>", 1)
            if "<Name>Active</Name>" in block and "<Variable>mv_Bsy</Variable>" in block:
                swapped_active = True
                return block.replace("<Variable>mv_Bsy</Variable>", "<Variable>mv_Actv</Variable>", 1)
            return block

        updated = var_elem_re.sub(_swap_pin, updated)
        if swapped_busy or swapped_active:
            changed = True
            log.append("swapped Rung 5 MC_MoveRelative pins: Busy -> mv_Bsy, Active -> mv_Actv")

        if changed:
            enc = "utf-8-sig" if raw_bytes.startswith(b"\xef\xbb\xbf") else "utf-8"
            out_bytes = updated.encode(enc)
            try:
                _safe_xml_fromstring(out_bytes)
            except ET.ParseError as exc:
                raise Smc2Error(f"Edited ladder XML in {info.filename} failed XML parse: {exc}") from exc
            proj.edited[info.filename] = out_bytes

    if not log:
        log.append("no Section0 Rung 4/5 issues found to fix")
    return log


# ---------------------------------------------------------------------------
# Phase 20: Pure-Ladder (v1.30 XML) Generator
# ---------------------------------------------------------------------------


def _update_section_mc_mcr(proj: Project, *, using_mc_mcr: bool = False) -> list[str]:
    """Update ``<SectionUsingMCOrMcr>`` in companion section metadata XMLs."""
    log: list[str] = []
    target_val = "true" if using_mc_mcr else "false"
    for info in proj.infos:
        if not info.filename.lower().endswith(".xml"):
            continue
        raw = proj.edited.get(info.filename, proj.data[info.filename])
        txt = raw.decode("utf-8-sig", errors="ignore")
        if "<SectionUsingMCOrMcr>" not in txt:
            continue
        new_txt = re.sub(
            r"(<SectionUsingMCOrMcr>)(?:true|false)(</SectionUsingMCOrMcr>)",
            rf"\g<1>{target_val}\g<2>",
            txt,
        )
        if new_txt != txt:
            enc = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
            out_bytes = new_txt.encode(enc)
            _safe_xml_fromstring(out_bytes)
            proj.edited[info.filename] = out_bytes
            log.append(f"updated SectionUsingMCOrMcr -> {target_val} in {info.filename.split('/')[-1]}")
    return log


THREE_WIRE_GLOBALS: list[tuple[str, str, str, str]] = [
    ("HMI_Btn_Start", "BOOL", "FALSE", "3-Wire Momentary Start (NO)"),
    ("HMI_Btn_Stop", "BOOL", "FALSE", "3-Wire Momentary Stop (NC)"),
    ("HMI_Sts_Run", "BOOL", "FALSE", "3-Wire Latched Run Status"),
    ("HMI_Sts_Ready", "BOOL", "FALSE", "3-Wire Stopped and Ready Pilot Lamp"),
    ("HMI_Sts_Fault", "BOOL", "FALSE", "3-Wire Fault Interlock Input"),
]

SERVO_LOCAL_VARS: list[tuple[str, str]] = [
    ("pwr1", "MC_Power"),
    ("fbReset", "MC_Reset"),
    ("fbStop", "MC_Stop"),
    ("HM", "MC_Home"),
    ("fbJog", "MC_MoveJog"),
    ("mvr", "MC_MoveRelative"),
    ("fbMoveAbs", "MC_MoveAbsolute"),
    ("rst_Done", "BOOL"),
    ("rst_Busy", "BOOL"),
    ("rst_Err", "BOOL"),
    ("rst_ErrID", "WORD"),
    ("stp_Done", "BOOL"),
    ("stp_Busy", "BOOL"),
    ("stp_Ca", "BOOL"),
    ("stp_Err", "BOOL"),
    ("stp_ErrID", "WORD"),
    ("jog_Ca", "BOOL"),
    ("jog_Busy", "BOOL"),
    ("jog_Err", "BOOL"),
    ("jog_ErrID", "WORD"),
    ("jog_RevPerm", "BOOL"),
    ("abs_Done", "BOOL"),
    ("abs_Busy", "BOOL"),
    ("abs_Actv", "BOOL"),
    ("abs_Ca", "BOOL"),
    ("abs_Err", "BOOL"),
    ("abs_ErrID", "WORD"),
]

THREE_SERVO_SEQUENCE_GLOBALS: list[tuple[str, str, str, str]] = [
    ("HMI_Cmd_ServoOn", "BOOL", "FALSE", "Servo enable request"),
    ("HMI_Btn_Start", "BOOL", "FALSE", "Start sequential three-servo run"),
    ("HMI_Btn_Stop", "BOOL", "FALSE", "Controlled stop and disable"),
    ("HMI_Btn_Reset", "BOOL", "FALSE", "Reset all three servo axes"),
    ("HMI_Cmd_CW", "BOOL", "FALSE", "Request clockwise direction at full speed"),
    ("HMI_Cmd_CCW", "BOOL", "FALSE", "Request counterclockwise direction at full speed"),
    ("HMI_Sts_AllPowered", "BOOL", "FALSE", "All three servo axes powered"),
    ("HMI_Sts_Running", "BOOL", "FALSE", "Three-servo sequence active"),
    ("HMI_Sts_DirCW", "BOOL", "FALSE", "Current direction is clockwise"),
    ("HMI_Sts_DirCCW", "BOOL", "FALSE", "Current direction is counterclockwise"),
    ("HMI_Sts_M1_AtMax", "BOOL", "FALSE", "Motor 1 reached maximum speed"),
    ("HMI_Sts_M2_AtMax", "BOOL", "FALSE", "Motor 2 reached maximum speed"),
    ("HMI_Sts_M3_AtMax", "BOOL", "FALSE", "Motor 3 reached maximum speed"),
    ("HMI_Sts_RevPermissive", "BOOL", "FALSE", "Direction change allowed at maximum speed"),
]


def _three_servo_sequence_global_rows() -> list[dict[str, str]]:
    return [
        {
            "Name": name,
            "Data Type": dtype,
            "Initial Value": initial,
            "Network Publish": "Publish Only",
            "Comment": comment,
        }
        for name, dtype, initial, comment in THREE_SERVO_SEQUENCE_GLOBALS
    ]


def _three_servo_sequence_local_vars() -> list[tuple[str, str]]:
    specs = [
        ("StartPulse", "BOOL"),
        ("PowerReq", "BOOL"),
        ("StopReq", "BOOL"),
        ("AllAtMax_CW", "BOOL"),
        ("AllAtMax_CCW", "BOOL"),
    ]
    for motor in range(1, 4):
        axis_suffix = f"M{motor}"
        specs.extend(
            [
                (f"fbPwr_{axis_suffix}", "MC_Power"),
                (f"{axis_suffix}_PwrOk", "BOOL"),
                (f"pwrBusy_{axis_suffix}", "BOOL"),
                (f"pwrErr_{axis_suffix}", "BOOL"),
                (f"pwrErrID_{axis_suffix}", "WORD"),
                (f"fbVel{motor}_CW", "MC_MoveVelocity"),
                (f"fbVel{motor}_CCW", "MC_MoveVelocity"),
                (f"{axis_suffix}_AtMax_CW", "BOOL"),
                (f"{axis_suffix}_AtMax_CCW", "BOOL"),
                (f"velBusy_{axis_suffix}_CW", "BOOL"),
                (f"velActive_{axis_suffix}_CW", "BOOL"),
                (f"velAborted_{axis_suffix}_CW", "BOOL"),
                (f"velErr_{axis_suffix}_CW", "BOOL"),
                (f"velErrID_{axis_suffix}_CW", "WORD"),
                (f"velBusy_{axis_suffix}_CCW", "BOOL"),
                (f"velActive_{axis_suffix}_CCW", "BOOL"),
                (f"velAborted_{axis_suffix}_CCW", "BOOL"),
                (f"velErr_{axis_suffix}_CCW", "BOOL"),
                (f"velErrID_{axis_suffix}_CCW", "WORD"),
                (f"fbStop_{axis_suffix}", "MC_Stop"),
                (f"StopDone_{axis_suffix}", "BOOL"),
                (f"{axis_suffix}_StoppedOk", "BOOL"),
                (f"stopBusy_{axis_suffix}", "BOOL"),
                (f"stopAborted_{axis_suffix}", "BOOL"),
                (f"stopErr_{axis_suffix}", "BOOL"),
                (f"stopErrID_{axis_suffix}", "WORD"),
                (f"fbReset_{axis_suffix}", "MC_Reset"),
                (f"ResetDone_{axis_suffix}", "BOOL"),
                (f"resetBusy_{axis_suffix}", "BOOL"),
                (f"resetErr_{axis_suffix}", "BOOL"),
                (f"resetErrID_{axis_suffix}", "WORD"),
            ]
        )
    return specs


def _standard_hmi_global_rows() -> list[dict[str, str]]:
    """Return standard HMI globals plus repository-defined safety/telemetry extras."""
    root_dir = Path(__file__).resolve().parent.parent
    src_dir = root_dir / "src"
    if str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))
    from tag_profiles import TAG_PROFILES

    std_names = list(dict.fromkeys(
        list(TAG_PROFILES["Standard (HMI_*)"].values())
        + ["HMI_Sts_EStop", "HMI_Act_FollowErr"]
    ))
    tsv_path = root_dir / "sysmac_plc" / "GlobalVariables_Sysmac.tsv"
    tsv_meta: dict[str, dict[str, str]] = {}
    if tsv_path.is_file():
        tsv_meta = {r["Name"].lower(): r for r in read_tsv(tsv_path)}

    safe_defaults = {
        "HMI_Param_TargetPos": "10000.0",
        "HMI_Param_TargetVel": "10000.0",
        "HMI_Param_Accel": "10000.0",
        "HMI_Param_Decel": "10000.0",
        "HMI_Param_Jerk": "0.0",
    }
    rows: list[dict[str, str]] = []
    for name in std_names:
        meta = tsv_meta.get(name.lower(), {})
        dtype = meta.get("Data Type") or (
            "UDINT" if name == "HMI_Heartbeat"
            else "WORD" if name.endswith("ErrID") or name == "HMI_Sts_ErrorID"
            else "LREAL" if name.startswith("HMI_Param_") or name.startswith("HMI_Act_")
            else "BOOL"
        )
        init = safe_defaults.get(name, meta.get("Initial Value", ""))
        if not init:
            init = "0.0" if dtype == "LREAL" else ("0" if dtype in ("UDINT", "WORD") else "FALSE")
        rows.append(
            {
                "Name": name,
                "Data Type": dtype,
                "Initial Value": init,
                "Network Publish": "Publish Only",
                "Comment": meta.get("Comment", ""),
            }
        )
    return rows


def _ensure_local_vars(proj: Project, var_specs: list[tuple[str, str]]) -> list[str]:
    """Ensure FB instances and helper variables exist in ``Program0``'s ``VAR`` group."""
    log: list[str] = []
    ltables = proj.local_tables()
    if not ltables:
        raise Smc2Error("No POU local variable table found.")
    lt = next((t for t in ltables if "VAR_EXTERNAL" in t.text), ltables[0])
    used_ids = _collect_existing_ids(proj)
    existing = {v.name.lower(): v for v in lt.vars}
    to_add = [(name, dtype) for name, dtype in var_specs if name.lower() not in existing]
    if not to_add:
        return log

    ltext = lt.text
    nl = "\r\r\n" if "\r\r\n" in ltext else ("\r\n" if "\r\n" in ltext else "\n")
    var_group_re = re.compile(r'(<VariableGroup\b[^>]*\bName="VAR"[^>]*>)(.*?)(</VariableGroup>)', re.DOTALL)
    m = var_group_re.search(ltext)
    if not m:
        raise Smc2Error(f"No <VariableGroup Name=\"VAR\"> found in {lt.entry}")

    local_vars = [v for v in lt.vars if v.group == "VAR"]
    template = ltext[local_vars[-1].span[0]: local_vars[-1].span[1]] if local_vars else None
    new_elems: list[str] = []
    for name, dtype in to_add:
        vid = _fresh_uuid(used_ids)
        if template:
            elem = _set_attrs(
                template,
                DataTypeName=dtype,
                Name=name,
                Address="",
                Length="",
                Retained="false",
                InitialValue="",
                Comment="",
                NetworkPublication="NoPublication",
                IsReadOnlyNetwork="false",
                Edge="NoEdge",
                Id=vid,
                Order="",
                IsControllerVariable="false",
                IsReadOnly="false",
                IsConstant="false",
                Group="VAR",
                IsAddedInOnlineEdit="false",
                InitialValueArrayLength="",
            )
        else:
            elem = (
                f'<Variable DataTypeName="{_attr(dtype)}" Name="{_attr(name)}" Address="" Length="" '
                f'Retained="false" InitialValue="" Comment="" NetworkPublication="NoPublication" '
                f'IsReadOnlyNetwork="false" Edge="NoEdge" Id="{vid}" Order="" '
                f'IsControllerVariable="false" IsReadOnly="false" IsConstant="false" Group="VAR" '
                f'IsAddedInOnlineEdit="false" InitialValueArrayLength="" />'
            )
        new_elems.append(elem)
        log.append(f"added local VAR {name} ({dtype})")

    if local_vars:
        last_v = local_vars[-1]
        sep = _separator(ltext, last_v)
        insert_at = last_v.span[1]
        ltext = ltext[:insert_at] + "".join(sep + e for e in new_elems) + ltext[insert_at:]
    else:
        sep = f"{nl}    "
        ltext = ltext[: m.end(2)] + "".join(sep + e for e in new_elems) + nl + "  " + ltext[m.end(2):]
    proj._store(lt, ltext)
    return log


def _add_3wire_rungs(lb: LadderBuilder | NdjsonLadderBuilder, *, parallel_latch: bool = False) -> None:
    if parallel_latch:
        lb.add_parallel_or_rung(
            "3-Wire Start/Seal-In Latch (Parallel OR)",
            [[("HMI_Btn_Start", False)], [("HMI_Sts_Run", False)]],
            "HMI_Sts_Run",
            post_contacts=[("HMI_Btn_Stop", True), ("HMI_Sts_Fault", True)],
        )
        lb.add_series_rung(
            "Stopped and Ready Pilot Lamp",
            [("HMI_Sts_Run", True), ("HMI_Sts_Fault", True)],
            "HMI_Sts_Ready",
        )
        return

    lb.add_series_rung(
        "3-Wire Start Latch (SoftHMI)",
        [("HMI_Btn_Start", False), ("HMI_Btn_Stop", True), ("HMI_Sts_Fault", True)],
        "HMI_Sts_Run",
        set_coil=True,
    )
    lb.add_series_rung(
        "3-Wire Stop Unlatch (Stop-Dominant)",
        [("HMI_Btn_Stop", False)],
        "HMI_Sts_Run",
        reset_coil=True,
    )
    lb.add_series_rung(
        "Fault Interlock Unlatch",
        [("HMI_Sts_Fault", False)],
        "HMI_Sts_Run",
        reset_coil=True,
    )
    lb.add_series_rung(
        "Stopped and Ready Pilot Lamp",
        [("HMI_Sts_Run", True), ("HMI_Sts_Fault", True)],
        "HMI_Sts_Ready",
    )


def _add_servo_rungs(lb: LadderBuilder, axis_name: str, *, include_3wire: bool) -> None:
    # Status mapping rungs
    lb.add_series_rung("PLC Run Flag", [("P_On", False)], "HMI_Sts_PLCRun")
    lb.add_series_rung("EtherCAT Process Data Active", [(f"{axis_name}.DrvStatus.Ready", False)], "HMI_Sts_ECATOk")
    lb.add_series_rung("Drive Ready Status", [(f"{axis_name}.DrvStatus.Ready", False)], "HMI_Sts_DrvReady")
    lb.add_series_rung("Drive Main Power Status", [(f"{axis_name}.DrvStatus.MainPower", False)], "HMI_Sts_DrvMainPwr")
    lb.add_series_rung("Drive Positive Overtravel", [(f"{axis_name}.DrvStatus.P_OT", False)], "HMI_Sts_DrvPOT")
    lb.add_series_rung("Drive Negative Overtravel", [(f"{axis_name}.DrvStatus.N_OT", False)], "HMI_Sts_DrvNOT")
    lb.add_series_rung("Axis Homed Status", [(f"{axis_name}.Details.Homed", False)], "HMI_Sts_Homed")
    lb.add_series_rung("Axis Error Status", [(f"{axis_name}.MFaultLvl.Active", False)], "HMI_Sts_AxisError")
    lb.add_series_rung("Drive Fault Status", [(f"{axis_name}.DrvStatus.DrvAlarm", False)], "HMI_Sts_DriveFault")
    lb.add_series_rung("Axis Motion Busy Status", [(f"{axis_name}.Status.Discrete", False)], "HMI_Sts_Busy")

    # Master permissive Lock1
    lock_contacts: list[tuple[str, bool]] = []
    if include_3wire:
        lb.add_series_rung(
            "E-Stop Unlatch (3-Wire Run)",
            [("HMI_Sts_EStop", False)],
            "HMI_Sts_Run",
            reset_coil=True,
        )
        lock_contacts.append(("HMI_Sts_Run", False))
    else:
        lock_contacts.extend([("HMI_Cmd_MCEnable", False), ("HMI_Cmd_StartPg", False)])
    lock_contacts.extend([
        ("HMI_Cmd_ServoOn", False),
        ("HMI_Sts_EStop", True),
        (f"{axis_name}.DrvStatus.Ready", False),
        (f"{axis_name}.MFaultLvl.Active", True),
        (f"{axis_name}.DrvStatus.DrvAlarm", True),
    ])
    lb.add_series_rung(
        "Servo Enable Interlock (3-Wire Run + ServoOn + Ready)" if include_3wire
        else "Servo Enable Interlock (MCEnable + StartPg + ServoOn + Ready)",
        lock_contacts,
        "HMI_Sts_Lock1",
    )

    # Motion Control FBs
    lb.add_fb_rung(
        "Servo Power (MC_Power)",
        [("HMI_Sts_Lock1", False)],
        "MC_Power",
        "pwr1",
        in_pins=[("Axis", "_sAXIS_REF", axis_name)],
        out_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Busy", "BOOL", "HMI_Sts_PwrBusy"),
            ("Error", "BOOL", "HMI_Sts_PwrErr"),
            ("ErrorID", "WORD", "HMI_Sts_PwrErrID"),
        ],
        out_coil_var="HMI_Sts_ServoOn",
        in_power_pin="Enable",
        out_power_pin="Status",
    )
    lb.add_fb_rung(
        "Axis Fault Reset (MC_Reset)",
        [("HMI_Cmd_Reset", False, True)],
        "MC_Reset",
        "fbReset",
        in_pins=[("Axis", "_sAXIS_REF", axis_name)],
        out_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Busy", "BOOL", "rst_Busy"),
            ("Error", "BOOL", "rst_Err"),
            ("ErrorID", "WORD", "rst_ErrID"),
        ],
        out_coil_var="rst_Done",
        in_power_pin="Execute",
        out_power_pin="Done",
    )
    lb.add_fb_rung(
        "Controlled Stop (MC_Stop)",
        [("HMI_Cmd_Stop", False)],
        "MC_Stop",
        "fbStop",
        in_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Deceleration", "LREAL", "HMI_Param_Decel"),
            ("Jerk", "LREAL", "LREAL#0.0"),
            ("BufferMode", "_eMC_BUFFER_MODE", ""),
        ],
        out_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Busy", "BOOL", "stp_Busy"),
            ("CommandAborted", "BOOL", "stp_Ca"),
            ("Error", "BOOL", "stp_Err"),
            ("ErrorID", "WORD", "stp_ErrID"),
        ],
        out_coil_var="stp_Done",
        in_power_pin="Execute",
        out_power_pin="Done",
    )
    lb.add_fb_rung(
        "Axis Homing (MC_Home)",
        [("HMI_Sts_ServoOn", False), ("HMI_Cmd_Home", False, True)],
        "MC_Home",
        "HM",
        in_pins=[("Axis", "_sAXIS_REF", axis_name)],
        out_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Busy", "BOOL", "HMI_Sts_HomeBusy"),
            ("CommandAborted", "BOOL", "HMI_Sts_HomeAborted"),
            ("Error", "BOOL", "HMI_Sts_HomeErr"),
            ("ErrorID", "WORD", "HMI_Sts_HomeErrID"),
        ],
        out_coil_var="HMI_Sts_HomeDone",
        in_power_pin="Execute",
        out_power_pin="Done",
    )
    lb.add_series_rung(
        "Manual Jog Reverse Interlock",
        [
            ("HMI_Sts_ServoOn", False),
            ("HMI_Cmd_JogRev", False),
            ("HMI_Cmd_JogFwd", True),
            ("HMI_Cmd_Stop", True),
            ("HMI_Sts_EStop", True),
        ],
        "jog_RevPerm",
    )
    lb.add_fb_rung(
        "Manual Jog (MC_MoveJog)",
        [
            ("HMI_Sts_ServoOn", False),
            ("HMI_Cmd_JogFwd", False),
            ("HMI_Cmd_JogRev", True),
            ("HMI_Cmd_Stop", True),
            ("HMI_Sts_EStop", True),
        ],
        "MC_MoveJog",
        "fbJog",
        in_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("NegativeEnable", "BOOL", "jog_RevPerm"),
            ("Velocity", "LREAL", "HMI_Param_TargetVel"),
            ("Acceleration", "LREAL", "HMI_Param_Accel"),
            ("Deceleration", "LREAL", "HMI_Param_Decel"),
        ],
        out_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("CommandAborted", "BOOL", "jog_Ca"),
            ("Error", "BOOL", "jog_Err"),
            ("ErrorID", "WORD", "jog_ErrID"),
        ],
        out_coil_var="jog_Busy",
        in_power_pin="PositiveEnable",
        out_power_pin="Busy",
    )
    lb.add_fb_rung(
        "Relative Move (MC_MoveRelative)",
        [("HMI_Sts_ServoOn", False), ("HMI_Cmd_MoveRel", False, True)],
        "MC_MoveRelative",
        "mvr",
        in_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Distance", "LREAL", "HMI_Param_TargetPos"),
            ("Velocity", "LREAL", "HMI_Param_TargetVel"),
            ("Acceleration", "LREAL", "HMI_Param_Accel"),
            ("Deceleration", "LREAL", "HMI_Param_Decel"),
            ("Jerk", "LREAL", "HMI_Param_Jerk"),
            ("BufferMode", "_eMC_BUFFER_MODE", ""),
        ],
        out_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Busy", "BOOL", "HMI_Sts_MoveBusy"),
            ("Active", "BOOL", "HMI_Sts_MoveActive"),
            ("CommandAborted", "BOOL", "HMI_Sts_MoveAborted"),
            ("Error", "BOOL", "HMI_Sts_MoveErr"),
            ("ErrorID", "WORD", "HMI_Sts_MoveErrID"),
        ],
        out_coil_var="HMI_Sts_MoveDone",
        in_power_pin="Execute",
        out_power_pin="Done",
    )
    lb.add_fb_rung(
        "Absolute Move (MC_MoveAbsolute)",
        [("HMI_Sts_ServoOn", False), ("HMI_Cmd_MoveAbs", False, True)],
        "MC_MoveAbsolute",
        "fbMoveAbs",
        in_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Position", "LREAL", "HMI_Param_TargetPos"),
            ("Velocity", "LREAL", "HMI_Param_TargetVel"),
            ("Acceleration", "LREAL", "HMI_Param_Accel"),
            ("Deceleration", "LREAL", "HMI_Param_Decel"),
            ("Jerk", "LREAL", "HMI_Param_Jerk"),
            ("Direction", "_eMC_DIRECTION", ""),
            ("BufferMode", "_eMC_BUFFER_MODE", ""),
        ],
        out_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Busy", "BOOL", "abs_Busy"),
            ("Active", "BOOL", "abs_Actv"),
            ("CommandAborted", "BOOL", "abs_Ca"),
            ("Error", "BOOL", "abs_Err"),
            ("ErrorID", "WORD", "abs_ErrID"),
        ],
        out_coil_var="abs_Done",
        in_power_pin="Execute",
        out_power_pin="Done",
    )

    # MOVE telemetry rungs
    # Pure-LD note: HMI_Act_FollowErr is declared/published in globals and populated in ST
    # (sysmac_plc/HMI_Interface.st); pure-LD templates keep it published-only until SUB XML is F7-verified.
    lb.add_move_rung("Actual Position Telemetry", f"{axis_name}.Act.Pos", "HMI_Act_Pos", "LREAL")
    lb.add_move_rung("Actual Velocity Telemetry", f"{axis_name}.Act.Vel", "HMI_Act_Vel", "LREAL")
    lb.add_move_rung("Actual Torque Telemetry", f"{axis_name}.Act.Trq", "HMI_Act_Torque", "LREAL")
    lb.add_move_rung("Axis Error Code Telemetry", f"{axis_name}.MFaultLvl.Code", "HMI_Sts_ErrorID", "WORD")


def _add_three_servo_sequence_rungs(
    lb: LadderBuilder | NdjsonLadderBuilder,
    *,
    max_rpm: float,
    pulses_per_rev: float,
    ramp_seconds: float,
) -> None:
    velocity = pulses_per_rev * max_rpm / 60.0
    ramp = velocity / ramp_seconds
    velocity_lit = f"LREAL#{velocity:.1f}"
    ramp_lit = f"LREAL#{ramp:.1f}"
    axes = [(1, "MC_Axis000"), (2, "MC_Axis001"), (3, "MC_Axis002")]

    start_cond = [
        ("HMI_Btn_Start", False, True),
        ("StopReq", True),
        ("HMI_Sts_Running", True),
        ("MC_Axis000.MFaultLvl.Active", True),
        ("MC_Axis001.MFaultLvl.Active", True),
        ("MC_Axis002.MFaultLvl.Active", True),
        ("MC_Axis000.DrvStatus.DrvAlarm", True),
        ("MC_Axis001.DrvStatus.DrvAlarm", True),
        ("MC_Axis002.DrvStatus.DrvAlarm", True),
    ]
    lb.add_series_rung("Start edge pulse (prevents same-scan self-blocking)", start_cond, "StartPulse")
    start = [("StartPulse", False)]
    lb.add_series_rung("Start requests servo power", start, "PowerReq", set_coil=True)
    lb.add_series_rung("Start defaults to clockwise", start, "HMI_Sts_DirCW", set_coil=True)
    lb.add_series_rung("Start clears counterclockwise state", start, "HMI_Sts_DirCCW", reset_coil=True)
    lb.add_series_rung("Start sequence and auto-enable servos", start, "HMI_Sts_Running", set_coil=True)

    lb.add_series_rung(
        "Servo On requests power",
        [("HMI_Cmd_ServoOn", False, True), ("StopReq", True)],
        "PowerReq",
        set_coil=True,
    )
    stop = [("HMI_Btn_Stop", False, True)]
    lb.add_series_rung("Stop latches controlled-stop request", stop, "StopReq", set_coil=True)
    lb.add_series_rung("Stop clears running state", stop, "HMI_Sts_Running", reset_coil=True)
    lb.add_series_rung("Stop clears clockwise state", stop, "HMI_Sts_DirCW", reset_coil=True)
    lb.add_series_rung("Stop clears counterclockwise state", stop, "HMI_Sts_DirCCW", reset_coil=True)

    for motor, axis in axes:
        suffix = f"M{motor}"
        for fault_sig, label in (
            (f"{axis}.MFaultLvl.Active", "axis fault"),
            (f"{axis}.DrvStatus.DrvAlarm", "drive alarm"),
        ):
            cond = [(fault_sig, False)]
            lb.add_series_rung(f"{suffix} {label} clears running state", cond, "HMI_Sts_Running", reset_coil=True)
            lb.add_series_rung(f"{suffix} {label} clears CW state", cond, "HMI_Sts_DirCW", reset_coil=True)
            lb.add_series_rung(f"{suffix} {label} clears CCW state", cond, "HMI_Sts_DirCCW", reset_coil=True)
            lb.add_series_rung(
                f"{suffix} {label} latches controlled-stop request",
                [("PowerReq", False), (fault_sig, False)],
                "StopReq",
                set_coil=True,
            )

    all_stopped = [
        ("M1_StoppedOk", False),
        ("M2_StoppedOk", False),
        ("M3_StoppedOk", False),
    ]
    lb.add_series_rung(
        "Disable servo power after all axes stop",
        all_stopped,
        "PowerReq",
        reset_coil=True,
    )
    lb.add_series_rung(
        "Clear stop request after all axes stop",
        all_stopped,
        "StopReq",
        reset_coil=True,
    )

    for motor, axis in axes:
        suffix = f"M{motor}"
        lb.add_fb_rung(
            f"Servo power {suffix} ({axis})",
            [("PowerReq", False)],
            "MC_Power",
            f"fbPwr_{suffix}",
            in_pins=[("Axis", "_sAXIS_REF", axis)],
            out_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Busy", "BOOL", f"pwrBusy_{suffix}"),
                ("Error", "BOOL", f"pwrErr_{suffix}"),
                ("ErrorID", "WORD", f"pwrErrID_{suffix}"),
            ],
            out_coil_var=f"{suffix}_PwrOk",
            in_power_pin="Enable",
            out_power_pin="Status",
        )
    lb.add_series_rung(
        "All three servo axes powered",
        [("M1_PwrOk", False), ("M2_PwrOk", False), ("M3_PwrOk", False)],
        "HMI_Sts_AllPowered",
    )

    lb.add_series_rung(
        "All three motors at maximum speed clockwise",
        [("M1_AtMax_CW", False), ("M2_AtMax_CW", False), ("M3_AtMax_CW", False)],
        "AllAtMax_CW",
    )
    lb.add_series_rung(
        "All three motors at maximum speed counterclockwise",
        [("M1_AtMax_CCW", False), ("M2_AtMax_CCW", False), ("M3_AtMax_CCW", False)],
        "AllAtMax_CCW",
    )

    to_ccw = [
        ("HMI_Sts_Running", False),
        ("HMI_Sts_RevPermissive", False),
        ("AllAtMax_CW", False),
        ("HMI_Cmd_CCW", False, True),
    ]
    lb.add_series_rung("Allow CCW request only at full CW speed", to_ccw, "HMI_Sts_DirCCW", set_coil=True)
    lb.add_series_rung("CCW request clears CW state", to_ccw, "HMI_Sts_DirCW", reset_coil=True)
    to_cw = [
        ("HMI_Sts_Running", False),
        ("HMI_Sts_RevPermissive", False),
        ("AllAtMax_CCW", False),
        ("HMI_Cmd_CW", False, True),
    ]
    lb.add_series_rung("Allow CW request only at full CCW speed", to_cw, "HMI_Sts_DirCW", set_coil=True)
    lb.add_series_rung("CW request clears CCW state", to_cw, "HMI_Sts_DirCCW", reset_coil=True)

    for motor, axis in axes:
        prior_at_max = [] if motor == 1 else [(f"M{motor - 1}_AtMax_CW", False)]
        lb.add_fb_rung(
            f"Start CW sequence M{motor} ({axis})",
            [("HMI_Sts_Running", False), ("HMI_Sts_AllPowered", False), ("HMI_Sts_DirCW", False), *prior_at_max],
            "MC_MoveVelocity",
            f"fbVel{motor}_CW",
            in_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Velocity", "LREAL", velocity_lit),
                ("Acceleration", "LREAL", ramp_lit),
                ("Deceleration", "LREAL", ramp_lit),
                ("Jerk", "LREAL", "LREAL#0.0"),
                ("Direction", "_eMC_DIRECTION", "_eMC_DIRECTION#_mcPositiveDirection"),
                ("BufferMode", "_eMC_BUFFER_MODE", "_eMC_BUFFER_MODE#_mcAborting"),
            ],
            out_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Busy", "BOOL", f"velBusy_M{motor}_CW"),
                ("Active", "BOOL", f"velActive_M{motor}_CW"),
                ("CommandAborted", "BOOL", f"velAborted_M{motor}_CW"),
                ("Error", "BOOL", f"velErr_M{motor}_CW"),
                ("ErrorID", "WORD", f"velErrID_M{motor}_CW"),
            ],
            out_coil_var=f"M{motor}_AtMax_CW",
            in_power_pin="Execute",
            out_power_pin="InVelocity",
        )
    for motor, axis in axes:
        lb.add_fb_rung(
            f"Reverse CCW simultaneously M{motor} ({axis})",
            [("HMI_Sts_Running", False), ("HMI_Sts_AllPowered", False), ("HMI_Sts_DirCCW", False)],
            "MC_MoveVelocity",
            f"fbVel{motor}_CCW",
            in_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Velocity", "LREAL", velocity_lit),
                ("Acceleration", "LREAL", ramp_lit),
                ("Deceleration", "LREAL", ramp_lit),
                ("Jerk", "LREAL", "LREAL#0.0"),
                ("Direction", "_eMC_DIRECTION", "_eMC_DIRECTION#_mcNegativeDirection"),
                ("BufferMode", "_eMC_BUFFER_MODE", "_eMC_BUFFER_MODE#_mcAborting"),
            ],
            out_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Busy", "BOOL", f"velBusy_M{motor}_CCW"),
                ("Active", "BOOL", f"velActive_M{motor}_CCW"),
                ("CommandAborted", "BOOL", f"velAborted_M{motor}_CCW"),
                ("Error", "BOOL", f"velErr_M{motor}_CCW"),
                ("ErrorID", "WORD", f"velErrID_M{motor}_CCW"),
            ],
            out_coil_var=f"M{motor}_AtMax_CCW",
            in_power_pin="Execute",
            out_power_pin="InVelocity",
        )

    for motor, _axis in axes:
        suffix = f"M{motor}"
        lb.add_series_rung(
            f"Clear {suffix} at-speed status while stopped",
            [("HMI_Sts_Running", True)],
            f"HMI_Sts_{suffix}_AtMax",
            reset_coil=True,
        )
        lb.add_series_rung(
            f"Clear {suffix} CW at-speed status below target",
            [("HMI_Sts_DirCW", False), (f"{suffix}_AtMax_CW", True)],
            f"HMI_Sts_{suffix}_AtMax",
            reset_coil=True,
        )
        lb.add_series_rung(
            f"Clear {suffix} CCW at-speed status below target",
            [("HMI_Sts_DirCCW", False), (f"{suffix}_AtMax_CCW", True)],
            f"HMI_Sts_{suffix}_AtMax",
            reset_coil=True,
        )
        lb.add_series_rung(
            f"Set {suffix} at-speed status CW",
            [("HMI_Sts_DirCW", False), (f"{suffix}_AtMax_CW", False)],
            f"HMI_Sts_{suffix}_AtMax",
            set_coil=True,
        )
        lb.add_series_rung(
            f"Set {suffix} at-speed status CCW",
            [("HMI_Sts_DirCCW", False), (f"{suffix}_AtMax_CCW", False)],
            f"HMI_Sts_{suffix}_AtMax",
            set_coil=True,
        )

    lb.add_series_rung(
        "Clear reversal permissive while stopped",
        [("HMI_Sts_Running", True)],
        "HMI_Sts_RevPermissive",
        reset_coil=True,
    )
    lb.add_series_rung(
        "Clear CW reversal permissive below maximum speed",
        [("HMI_Sts_DirCW", False), ("AllAtMax_CW", True)],
        "HMI_Sts_RevPermissive",
        reset_coil=True,
    )
    lb.add_series_rung(
        "Clear CCW reversal permissive below maximum speed",
        [("HMI_Sts_DirCCW", False), ("AllAtMax_CCW", True)],
        "HMI_Sts_RevPermissive",
        reset_coil=True,
    )
    lb.add_series_rung(
        "Enable reversal permissive at maximum CW speed",
        [("HMI_Sts_Running", False), ("HMI_Sts_DirCW", False), ("AllAtMax_CW", False)],
        "HMI_Sts_RevPermissive",
        set_coil=True,
    )
    lb.add_series_rung(
        "Enable reversal permissive at maximum CCW speed",
        [("HMI_Sts_Running", False), ("HMI_Sts_DirCCW", False), ("AllAtMax_CCW", False)],
        "HMI_Sts_RevPermissive",
        set_coil=True,
    )

    for motor, axis in axes:
        suffix = f"M{motor}"
        lb.add_fb_rung(
            f"Controlled stop {suffix} ({axis})",
            [("StopReq", False), (f"{axis}.Status.ErrorStop", True), (f"{axis}.Status.Disabled", True)],
            "MC_Stop",
            f"fbStop_{suffix}",
            in_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Deceleration", "LREAL", ramp_lit),
                ("Jerk", "LREAL", "LREAL#0.0"),
                ("BufferMode", "_eMC_BUFFER_MODE", "_eMC_BUFFER_MODE#_mcAborting"),
            ],
            out_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Busy", "BOOL", f"stopBusy_{suffix}"),
                ("CommandAborted", "BOOL", f"stopAborted_{suffix}"),
                ("Error", "BOOL", f"stopErr_{suffix}"),
                ("ErrorID", "WORD", f"stopErrID_{suffix}"),
            ],
            out_coil_var=f"StopDone_{suffix}",
            in_power_pin="Execute",
            out_power_pin="Done",
        )
        lb.add_series_rung(
            f"Reset {suffix} stopped flag when StopReq inactive",
            [("StopReq", True)],
            f"{suffix}_StoppedOk",
            reset_coil=True,
        )
        lb.add_series_rung(
            f"Mark {suffix} stopped when MC_Stop Done",
            [(f"StopDone_{suffix}", False)],
            f"{suffix}_StoppedOk",
            set_coil=True,
        )
        lb.add_series_rung(
            f"Mark {suffix} stopped on ErrorStop (avoid MC_Stop deadlock)",
            [("StopReq", False), (f"{axis}.Status.ErrorStop", False)],
            f"{suffix}_StoppedOk",
            set_coil=True,
        )
        lb.add_series_rung(
            f"Mark {suffix} stopped when Disabled (avoid MC_Stop deadlock)",
            [("StopReq", False), (f"{axis}.Status.Disabled", False)],
            f"{suffix}_StoppedOk",
            set_coil=True,
        )
    for motor, axis in axes:
        suffix = f"M{motor}"
        lb.add_fb_rung(
            f"Reset servo axis {suffix} ({axis})",
            [("HMI_Btn_Reset", False, True)],
            "MC_Reset",
            f"fbReset_{suffix}",
            in_pins=[("Axis", "_sAXIS_REF", axis)],
            out_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Busy", "BOOL", f"resetBusy_{suffix}"),
                ("Error", "BOOL", f"resetErr_{suffix}"),
                ("ErrorID", "WORD", f"resetErrID_{suffix}"),
            ],
            out_coil_var=f"ResetDone_{suffix}",
            in_power_pin="Execute",
            out_power_pin="Done",
        )


def op_build_ladder(
    proj: Project,
    template: str = "3wire-servo",
    *,
    publish_value: str = DEFAULT_PUBLISH_VALUE,
    axis_name: str = "MC_Axis000",
    backend: str = "auto",
    parallel_latch: bool = False,
    max_rpm: float = 3000.0,
    pulses_per_rev: float = 1_048_576.0,
    ramp_seconds: float = 10.0,
) -> list[str]:
    """Generate a pure-Ladder (LD-only) section (v1.30 XML or v1.40+ NDJSON) and sync all tables."""
    templates = ("3wire", "servo", "3wire-servo", "3servo-sequence")
    if template not in templates:
        raise Smc2Error(f"Unknown ladder template '{template}' (expected {', '.join(templates)}).")
    if backend not in ("auto", "xml", "ndjson"):
        raise Smc2Error(f"Unknown ladder backend '{backend}' (expected auto, xml, or ndjson).")
    if template == "3servo-sequence" and any(
        not math.isfinite(value) or value <= 0
        for value in (max_rpm, pulses_per_rev, ramp_seconds)
    ):
        raise Smc2Error("3servo-sequence max RPM, pulses per revolution, and ramp seconds must be finite and > 0.")

    xml_ladder_entry: str | None = None
    ndjson_ladder_entry: str | None = None
    text_exts = (".xml", ".txt", ".ld", ".st", ".json")
    for info in proj.infos:
        low_name = info.filename.lower()
        if not low_name.endswith(text_exts):
            continue
        txt = proj.data[info.filename].decode("utf-8-sig", errors="ignore")
        if xml_ladder_entry is None and low_name.endswith(".xml") and "<LadderDiagram" in txt:
            xml_ladder_entry = info.filename
        first_line = txt.lstrip().splitlines()[0] if txt.strip() else ""
        if ndjson_ladder_entry is None and first_line.startswith("{") and '"CLs"' in first_line:
            ndjson_ladder_entry = info.filename
        if backend == "xml" and xml_ladder_entry is not None:
            break
        if backend == "ndjson" and ndjson_ladder_entry is not None:
            break
        if backend == "auto" and xml_ladder_entry is not None and ndjson_ladder_entry is not None:
            break

    resolved_backend = backend
    if resolved_backend == "auto":
        resolved_backend = "ndjson" if (ndjson_ladder_entry and not xml_ladder_entry) else "xml"

    ladder_entry = ndjson_ladder_entry or xml_ladder_entry if resolved_backend == "ndjson" else xml_ladder_entry
    if ladder_entry is None:
        raise Smc2Error("No <LadderDiagram> XML or NDJSON ladder entry found in baseline .smc2 archive.")

    log: list[str] = []
    rows: list[dict[str, str]] = []
    if template in ("servo", "3wire-servo"):
        rows.extend(_standard_hmi_global_rows())
    if template == "3servo-sequence":
        rows.extend(_three_servo_sequence_global_rows())
    if template in ("3wire", "3wire-servo"):
        for name, dtype, init, comment in THREE_WIRE_GLOBALS:
            rows.append(
                {
                    "Name": name,
                    "Data Type": dtype,
                    "Initial Value": init,
                    "Network Publish": "Publish Only",
                    "Comment": comment,
                }
            )

    has_xml_tables = any(t.is_global and not t.is_slwd for t in proj.tables())
    if has_xml_tables and template in ("servo", "3wire-servo"):
        global_vars = {v.name: v for t in proj.tables() if t.is_global for v in t.vars}
        if axis_name not in global_vars:
            raise Smc2Error(
                f"{template} baseline is missing configured axis global '{axis_name}' in VAR_GLOBAL."
            )
        if global_vars[axis_name].data_type != "_sAXIS_REF":
            raise Smc2Error(
                f"{template} axis global '{axis_name}' must use _sAXIS_REF "
                f"(found '{global_vars[axis_name].data_type}')."
            )
    if template == "3servo-sequence":
        if not has_xml_tables:
            raise Smc2Error("3servo-sequence requires an XML VAR_GLOBAL table and three configured servo axes.")
        global_vars = {v.name: v for t in proj.tables() if t.is_global for v in t.vars}
        axis_names = [f"MC_Axis{idx:03d}" for idx in range(3)]
        missing_axes = [name for name in axis_names if name not in global_vars]
        if missing_axes:
            raise Smc2Error(
                "3servo-sequence baseline is missing configured axis globals: " + ", ".join(missing_axes)
            )
        wrong_axis_types = [name for name in axis_names if global_vars[name].data_type != "_sAXIS_REF"]
        if wrong_axis_types:
            raise Smc2Error(
                "3servo-sequence axis globals must use _sAXIS_REF: " + ", ".join(wrong_axis_types)
            )
    if has_xml_tables:
        log.extend(_op_sync_global(proj, rows, publish_value))
        if template in ("servo", "3wire-servo"):
            log.extend(_ensure_local_vars(proj, SERVO_LOCAL_VARS))
        elif template == "3servo-sequence":
            log.extend(_ensure_local_vars(proj, _three_servo_sequence_local_vars()))
    else:
        # Patch v1.40+ [SLWD version=1.0] variable tables if present
        for info in proj.infos:
            raw = proj.data[info.filename]
            txt = raw.decode("utf-8-sig", errors="ignore")
            if not is_slwd_text(txt) or "_EN=Variables" not in txt:
                continue
            if "+GN=VAR_GLOBAL" in txt:
                patched = patch_slwd_variables(txt, "VAR_GLOBAL", rows)
                if patched != txt:
                    proj.edited[info.filename] = patched.encode("utf-8")
                    log.append(f"patched SLWD VAR_GLOBAL in {info.filename.split('/')[-1]}")
            elif "+GN=VAR_EXTERNAL" in txt or "+GN=VAR" in txt:
                ext_rows = [
                    {**r, "Network Publish": "NoPublication", "Initial Value": ""}
                    for r in rows
                ]
                patched = patch_slwd_variables(txt, "VAR_EXTERNAL", ext_rows)
                if template in ("servo", "3wire-servo"):
                    local_rows = [
                        {"Name": n, "Data Type": dt, "Initial Value": "", "Network Publish": "NoPublication"}
                        for n, dt in SERVO_LOCAL_VARS
                    ]
                    patched = patch_slwd_variables(patched, "VAR", local_rows)
                elif template == "3servo-sequence":
                    local_rows = [
                        {"Name": n, "Data Type": dt, "Initial Value": "", "Network Publish": "NoPublication"}
                        for n, dt in _three_servo_sequence_local_vars()
                    ]
                    patched = patch_slwd_variables(patched, "VAR", local_rows)
                if patched != txt:
                    proj.edited[info.filename] = patched.encode("utf-8")
                    log.append(f"patched SLWD VAR/VAR_EXTERNAL in {info.filename.split('/')[-1]}")

    lb: LadderBuilder | NdjsonLadderBuilder = (
        NdjsonLadderBuilder() if resolved_backend == "ndjson" else LadderBuilder()
    )
    if template in ("3wire", "3wire-servo"):
        _add_3wire_rungs(lb, parallel_latch=parallel_latch)
    if template in ("servo", "3wire-servo"):
        _add_servo_rungs(lb, axis_name, include_3wire=(template == "3wire-servo"))
    if template == "3servo-sequence":
        _add_three_servo_sequence_rungs(
            lb,
            max_rpm=max_rpm,
            pulses_per_rev=pulses_per_rev,
            ramp_seconds=ramp_seconds,
        )

    if isinstance(lb, NdjsonLadderBuilder):
        ndjson_str = lb.to_ndjson()
        NdjsonLadderBuilder.parse_ndjson(ndjson_str)
        proj.edited[ladder_entry] = ndjson_str.encode("utf-8")
        log.append(f"generated {len(lb._rungs)} NDJSON rungs ({template}) in {ladder_entry.split('/')[-1]}")
    else:
        xml_str = lb.to_xml()
        _safe_xml_fromstring(xml_str.encode("utf-8"))
        proj.edited[ladder_entry] = xml_str.encode("utf-8-sig")
        log.append(f"generated {len(lb._rungs)} pure-ladder rungs ({template}) in {ladder_entry.split('/')[-1]}")

    if has_xml_tables:
        referenced = {r["Name"] for r in rows}
        if template in ("servo", "3wire-servo"):
            referenced.add(axis_name)
        elif template == "3servo-sequence":
            referenced.update(f"MC_Axis{idx:03d}" for idx in range(3))
        log.extend(_sync_var_external(proj, referenced))
        log.extend(_update_section_mc_mcr(proj, using_mc_mcr=False))
    return log


# ---------------------------------------------------------------------------
# verification
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _cmd_info(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    print(f"{proj.path.name}: {len(proj.infos)} entries")
    meta = proj.project_metadata()
    summary_parts: list[str] = []
    if meta["controller"]:
        ctrl_str = f"{meta['controller']} {meta['version']}".strip()
        summary_parts.append(f"Controller: {ctrl_str}")
    if meta["var_formats"]:
        summary_parts.append(f"Vars: {'/'.join(meta['var_formats'])}")
    if meta["ladder_formats"]:
        summary_parts.append(f"Ladder: {'/'.join(meta['ladder_formats'])}")
    if summary_parts:
        print(f"  {' | '.join(summary_parts)}")
    for t in proj.tables():
        user = [v for v in t.vars if not v.is_system]
        kind = "GLOBAL" if t.is_global else "POU-LOCAL"
        pub = sum(1 for v in t.vars if v.publication != "NoPublication")
        fmt_tag = "[SLWD]" if t.is_slwd else "[XML]"
        print(f"  [{kind}]{fmt_tag} {t.entry.split('/')[-1]}: {len(t.vars)} vars ({len(user)} user), {pub} published")
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    if getattr(args, "pou", None):
        if args.scope == "global":
            raise Smc2Error("--pou cannot be combined with --scope global.")
        tables = [proj.pou_var_table(args.pou)]
    else:
        tables = proj.tables()
    for t in tables:
        if args.scope and (args.scope == "global") != t.is_global:
            continue
        for v in t.vars:
            if v.is_system and not args.all:
                continue
            if args.published and v.publication == "NoPublication":
                continue
            scope = "global" if t.is_global else "local "
            print(f"{scope}  {v.name:<28} {v.data_type:<18} {v.publication}")
    return 0


def _finish(proj: Project, args: argparse.Namespace, log: list[str]) -> int:
    for line in log:
        print("  " + line)
    if args.dry_run:
        print("Dry run: nothing written.")
        return 0
    out = Path(args.output)
    proj.save(out, force=args.force)
    print(f"Wrote {out}")
    changed = diff_archives(Project(Path(args.project)), Project(out))
    print("Changed entries: " + (", ".join(c[2:].split("/")[-1] for c in changed) or "none"))
    print("Next: open the output in Sysmac Studio, rebuild (F7), and compare before transferring.")
    return 0


def _is_valid_ident(name: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name))


def _is_local_supported_type(dtype: str) -> bool:
    return _is_supported_type(dtype) or bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\[\d+\])?", dtype))


def _new_local_element(
    name: str,
    dtype: str,
    initial: str = "",
    comment: str = "",
    *,
    template: str | None = None,
    var_id: str | None = None,
) -> str:
    new_id = var_id or str(uuid.uuid4())
    if template:
        return _set_attrs(
            template,
            DataTypeName=dtype,
            Name=name,
            Address="",
            Length="",
            Retained="false",
            InitialValue=initial,
            Comment=comment,
            NetworkPublication="NoPublication",
            IsReadOnlyNetwork="false",
            Edge="NoEdge",
            Id=new_id,
            Order="",
            IsControllerVariable="false",
            IsReadOnly="false",
            IsConstant="false",
            Group="VAR",
            IsAddedInOnlineEdit="false",
            InitialValueArrayLength="",
        )
    return (
        f'<Variable DataTypeName="{_attr(dtype)}" Name="{_attr(name)}" Address="" Length="" '
        f'Retained="false" InitialValue="{_attr(initial)}" Comment="{_attr(comment)}" '
        f'NetworkPublication="NoPublication" IsReadOnlyNetwork="false" Edge="NoEdge" '
        f'Id="{new_id}" Order="" IsControllerVariable="false" IsReadOnly="false" '
        f'IsConstant="false" Group="VAR" IsAddedInOnlineEdit="false" '
        f'InitialValueArrayLength="" />'
    )


def _resolve_pou_table(proj: Project, pou: str | None) -> VarTable:
    ltables = proj.local_tables()
    if not ltables:
        raise Smc2Error("No POU local variable table found in archive.")
    if pou:
        return proj.pou_var_table(pou)
    if len(ltables) == 1:
        return ltables[0]
    available = [t.pou_name or Path(t.entry).stem for t in ltables]
    raise Smc2Error(
        f"--pou is required when more than one POU variable table exists. Available: {', '.join(available)}."
    )


def _slwd_var_tables(proj: Project) -> list[dict[str, Any]]:
    id_to_pou = proj._oem_var_table_to_pou()
    out: list[dict[str, Any]] = []
    for info in proj.infos:
        raw = proj.edited.get(info.filename, proj.data[info.filename])
        bom = raw.startswith(b"\xef\xbb\xbf")
        txt = raw.decode("utf-8-sig", errors="ignore")
        if not is_slwd_text(txt) or "_EN=Variables" not in txt:
            continue
        is_global = "+GN=VAR_GLOBAL" in txt
        stem = Path(info.filename).stem.lower()
        pou_name = "" if is_global else id_to_pou.get(stem, "")
        out.append({"entry": info.filename, "text": txt, "bom": bom, "is_global": is_global, "pou_name": pou_name})
    return out


def _resolve_slwd_table(proj: Project, scope: str, pou: str | None) -> dict[str, Any]:
    tables = _slwd_var_tables(proj)
    if scope == "global":
        found = [t for t in tables if t["is_global"]]
        if len(found) != 1:
            raise Smc2Error(f"Expected exactly one global variable table, found {len(found)}.")
        return found[0]
    ltables = [t for t in tables if not t["is_global"]]
    if not ltables:
        raise Smc2Error("No POU local [SLWD] variable table found in archive.")
    if pou:
        target = pou.strip().lower()
        for tbl in ltables:
            if tbl["pou_name"] and tbl["pou_name"].lower() == target:
                return tbl
        for tbl in ltables:
            if Path(tbl["entry"]).stem.lower() == target:
                return tbl
        available = [t["pou_name"] or Path(t["entry"]).stem for t in ltables]
        raise Smc2Error(
            f"POU variable table for '{pou}' not found. Available: {', '.join(available)}."
        )
    if len(ltables) == 1:
        return ltables[0]
    available = [t["pou_name"] or Path(t["entry"]).stem for t in ltables]
    raise Smc2Error(
        f"--pou is required when more than one POU variable table exists. Available: {', '.join(available)}."
    )


def _store_slwd(proj: Project, entry: str, text: str, bom: bool) -> None:
    proj.edited[entry] = (b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8")


def _insert_xml_var_into_group(text: str, group_name: str, elem: str, existing_in_group: list[Var], entry: str) -> str:
    nl = "\r\r\n" if "\r\r\n" in text else ("\r\n" if "\r\n" in text else "\n")
    group_re = re.compile(
        rf'(<VariableGroup\b[^>]*\bName="{re.escape(group_name)}"[^>]*?)(/>|>.*?</VariableGroup>)',
        re.DOTALL,
    )
    m = group_re.search(text)
    if m:
        if m.group(2) == "/>":
            sep = f"{nl}    "
            replacement = f"{m.group(1)}>{sep}{elem}{nl}  </VariableGroup>"
            return text[: m.start()] + replacement + text[m.end():]
        if existing_in_group:
            last_v = existing_in_group[-1]
            sep = _separator(text, last_v)
            insert_at = last_v.span[1]
            return text[:insert_at] + sep + elem + text[insert_at:]
        close_idx = text.rfind("</VariableGroup>", m.start(), m.end())
        sep = f"{nl}    "
        return text[:close_idx] + sep + elem + nl + "  " + text[close_idx:]

    if group_name == "VAR_EXTERNAL":
        data_close = text.rfind("</data>")
        if data_close == -1:
            raise Smc2Error(f"Malformed local variable XML (missing </data>) in {entry}")
        sep = f"{nl}    "
        block = (
            f'  <VariableGroup Name="VAR_EXTERNAL" Attribute="External" ViewType="ExternalGroup">{sep}'
            f"{elem}{nl}  </VariableGroup>{nl}"
        )
        return text[:data_close] + block + text[data_close:]
    raise Smc2Error(f'No <VariableGroup Name="{group_name}"> found in {entry}')


def op_add_var(
    proj: Project,
    name: str,
    dtype: str,
    *,
    scope: str = "global",
    pou: str | None = None,
    initial: str = "",
    comment: str = "",
    publish: bool = False,
    publish_value: str = DEFAULT_PUBLISH_VALUE,
    update: bool = False,
) -> list[str]:
    """Add (or update with ``update=True``) a single variable in XML or ``[SLWD]`` tables."""
    if scope not in ("global", "external", "local"):
        raise Smc2Error(f"Invalid scope '{scope}' (expected global, external, or local).")
    if not _is_valid_ident(name):
        raise Smc2Error(f"Invalid variable name '{name}'.")
    if publish and scope != "global":
        raise Smc2Error("--publish is only valid with --scope global.")
    if scope == "global":
        if not _is_supported_type(dtype):
            raise Smc2Error(f"{name}: only elementary or STRING[N] types are supported for {scope}, got {dtype}.")
    else:
        if not _is_local_supported_type(dtype):
            raise Smc2Error(f"{name}: unsupported {scope} data type '{dtype}'.")

    pub = publish_value if (scope == "global" and publish) else "NoPublication"
    target_group = "VAR_GLOBAL" if scope == "global" else ("VAR_EXTERNAL" if scope == "external" else "VAR")
    eff_initial = "" if scope == "external" else initial

    has_xml_tables = any(not t.is_slwd for t in proj.tables())
    if not has_xml_tables:
        slwd = _resolve_slwd_table(proj, scope, pou)
        existing_rows = parse_slwd_variables(slwd["text"])
        key = name.lower()
        match_row = next((r for r in existing_rows if r["Name"].lower() == key), None)
        if match_row is not None:
            if match_row["Group"] != target_group:
                raise Smc2Error(
                    f"{name} already exists in group {match_row['Group']} of {Path(slwd['entry']).name}."
                )
            if not update:
                raise Smc2Error(f"{name} already exists in {target_group} (pass --update to modify it).")
            if name.startswith("_"):
                raise Smc2Error(f"{name} is a system variable and cannot be modified.")
        row = {
            "Name": name,
            "Data Type": dtype,
            "Initial Value": eff_initial,
            "Network Publish": pub,
            "Comment": comment,
        }
        patched = patch_slwd_variables(slwd["text"], target_group, [row], update=update)
        _store_slwd(proj, slwd["entry"], patched, slwd["bom"])
        action = "updated" if match_row is not None else "added"
        target_label = slwd["pou_name"] or Path(slwd["entry"]).name
        return [f"{action} {scope} SLWD var {name} ({dtype}, {pub}) in {target_label}"]

    used_ids = _collect_existing_ids(proj)
    table = proj.global_table() if scope == "global" else _resolve_pou_table(proj, pou)
    text = table.text
    key = name.lower()
    existing = next((v for v in table.vars if v.name.lower() == key), None)
    label = table.pou_name or Path(table.entry).name

    if existing is not None:
        if scope != "global" and existing.group != target_group:
            raise Smc2Error(f"{name} already exists in {existing.group} of {label}.")
        if existing.is_system:
            raise Smc2Error(f"{existing.name} is a system variable and cannot be modified.")
        if not update:
            raise Smc2Error(f"{name} already exists in {target_group} of {label} (pass --update to modify it).")
        elem = text[existing.span[0]: existing.span[1]]
        changes: dict[str, str] = {
            "DataTypeName": dtype,
            "InitialValue": eff_initial,
            "Comment": comment,
        }
        if scope == "global":
            changes["NetworkPublication"] = pub
        elif scope == "external":
            gvar = next((gv for gv in proj.global_table().vars if gv.name.lower() == key), None)
            if gvar is not None:
                changes["IsConstant"] = "true" if gvar.attrs.get("IsConstant") == "true" else "false"
        new_elem = _set_attrs(elem, **changes)
        text = text[: existing.span[0]] + new_elem + text[existing.span[1]:]
        proj._store(table, text)
        return [f"updated {scope} {existing.name} ({dtype}, {pub}) in {label}"]

    in_group = [v for v in table.vars if v.group == target_group]
    template = text[in_group[-1].span[0]: in_group[-1].span[1]] if in_group else (
        text[table.vars[-1].span[0]: table.vars[-1].span[1]] if table.vars else None
    )
    new_id = _fresh_uuid(used_ids)
    if scope == "global":
        new_elem = _new_global_element(
            name, dtype, eff_initial, comment, pub, template=template, var_id=new_id
        )
    elif scope == "external":
        gvar = next((gv for gv in proj.global_table().vars if gv.name.lower() == key), None)
        ext_const = gvar is not None and gvar.attrs.get("IsConstant") == "true"
        new_elem = _new_external_element(
            name, dtype, comment, constant=ext_const, template=template, var_id=new_id
        )
    else:
        new_elem = _new_local_element(name, dtype, eff_initial, comment, template=template, var_id=new_id)

    text = _insert_xml_var_into_group(text, target_group, new_elem, in_group, table.entry)
    proj._store(table, text)
    return [f"added {scope} {name} ({dtype}, {pub}) in {label}"]


def _find_var_references(proj: Project, names_lower: set[str]) -> dict[str, list[str]]:
    """Scan LD ``<Variable>`` / FB instance names, NDJSON ladders, and ST ``<Text>`` tokens."""
    refs: dict[str, list[str]] = {}

    def _add(var_l: str, where: str) -> None:
        if var_l in names_lower:
            bucket = refs.setdefault(var_l, [])
            if where not in bucket:
                bucket.append(where)

    def _collect_expr_tokens(expr: str, where: str) -> None:
        for tok in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", expr):
            _add(tok.lower(), where)

    for info in proj.infos:
        low_name = info.filename.lower()
        raw = proj.edited.get(info.filename, proj.data[info.filename])
        short = Path(info.filename).name
        if not low_name.endswith((".xml", ".txt", ".ld", ".st", ".json")):
            continue
        txt = raw.decode("utf-8-sig", errors="ignore")
        stripped = txt.lstrip()

        if "<LadderDiagram" in txt:
            try:
                root = _safe_xml_fromstring(raw)
            except ET.ParseError:
                continue
            for el in root.findall(".//Variable"):
                val = (el.text or "").strip()
                if val:
                    base = val.split(".", 1)[0].split("[", 1)[0].strip().lower()
                    _add(base, f"LD:{short}")
            for el in root.iter():
                if el.tag == "DiagramElement" and el.attrib.get(
                    "{http://www.w3.org/2001/XMLSchema-instance}type"
                ) == "FunctionBlockElement":
                    inst = (el.findtext("Name") or "").strip().lower()
                    if inst:
                        _add(inst, f"LD:{short}")
            continue

        if stripped.startswith('{"CMT"') or stripped.startswith('{"CLs"'):
            try:
                rungs = NdjsonLadderBuilder.parse_ndjson(txt)
            except (Smc2Error, ValueError):
                continue
            for rung in rungs:
                for cl in rung.get("CLs", []):
                    for key in ("V", "I"):
                        val = cl.get(key)
                        if isinstance(val, str) and val.strip():
                            base = val.split(".", 1)[0].split("[", 1)[0].strip().lower()
                            _add(base, f"LD:{short}")
                    for pin_key in ("IN", "OUT"):
                        val = cl.get(pin_key)
                        if isinstance(val, str) and val.strip():
                            _collect_expr_tokens(val, f"LD:{short}")
                        elif isinstance(val, list):
                            for pin in val:
                                if isinstance(pin, list) and len(pin) >= 3 and isinstance(pin[2], str):
                                    _collect_expr_tokens(pin[2], f"LD:{short}")
            continue

        if "<StructuredText" in txt or "<Text>" in txt:
            st_bodies: list[str] = []
            try:
                root = _safe_xml_fromstring(raw)
                for el in root.iter():
                    local_tag = el.tag.rsplit("}", 1)[-1]
                    if local_tag == "Text" and el.text:
                        st_bodies.append(el.text)
            except ET.ParseError:
                for m in re.finditer(r"<Text>(.*?)</Text>", txt, re.DOTALL):
                    st_bodies.append(html.unescape(m.group(1)))
            for body in st_bodies:
                cleaned = re.sub(r"\(\*.*?\*\)", " ", body, flags=re.DOTALL)
                cleaned = re.sub(r"//.*", " ", cleaned)
                _collect_expr_tokens(cleaned, f"ST:{short}")

    return refs


def op_remove_var(
    proj: Project,
    names: list[str],
    *,
    scope: str = "global",
    pou: str | None = None,
    allow_referenced: bool = False,
) -> list[str]:
    """Remove one or more variables from XML or ``[SLWD]`` tables with safety checks."""
    if scope not in ("global", "external", "local"):
        raise Smc2Error(f"Invalid scope '{scope}' (expected global, external, or local).")
    if not names:
        raise Smc2Error("At least one variable name is required.")

    for name in names:
        if name.startswith("_"):
            raise Smc2Error(f"Refusing to remove system variable '{name}'.")

    target_group = "VAR_GLOBAL" if scope == "global" else ("VAR_EXTERNAL" if scope == "external" else "VAR")
    wanted_lower = {n.lower() for n in names}

    has_xml_tables = any(not t.is_slwd for t in proj.tables())
    if not has_xml_tables:
        slwd = _resolve_slwd_table(proj, scope, pou)
        existing_in_group = {
            r["Name"].lower(): r["Name"]
            for r in parse_slwd_variables(slwd["text"])
            if r["Group"] == target_group
        }
        missing = sorted(wanted_lower - set(existing_in_group))
        if missing:
            raise Smc2Error(
                f"Not found in {target_group} of {Path(slwd['entry']).name}: " + ", ".join(missing)
            )
        if not allow_referenced:
            refs = _find_var_references(proj, wanted_lower)
            if refs:
                details = "; ".join(f"{existing_in_group[k]} ({', '.join(v)})" for k, v in sorted(refs.items()))
                raise Smc2Error(
                    f"Refusing to remove referenced variable(s): {details} (pass --allow-referenced to override)."
                )
        new_text, removed = remove_slwd_variables(slwd["text"], target_group, wanted_lower)
        _store_slwd(proj, slwd["entry"], new_text, slwd["bom"])
        label = slwd["pou_name"] or Path(slwd["entry"]).name
        return [f"removed {scope} SLWD var {n} from {label}" for n in removed]

    table = proj.global_table() if scope == "global" else _resolve_pou_table(proj, pou)
    label = table.pou_name or Path(table.entry).name
    in_group = {v.name.lower(): v for v in table.vars if v.group == target_group}
    missing = sorted(wanted_lower - set(in_group))
    if missing:
        raise Smc2Error(f"Not found in {target_group} of {label}: " + ", ".join(missing))

    for key in sorted(wanted_lower):
        var = in_group[key]
        if var.is_system:
            raise Smc2Error(f"Refusing to remove system variable '{var.name}'.")

    if not allow_referenced:
        refs = _find_var_references(proj, wanted_lower)
        if refs:
            details = "; ".join(f"{in_group[k].name} ({', '.join(v)})" for k, v in sorted(refs.items()))
            raise Smc2Error(
                f"Refusing to remove referenced variable(s): {details} (pass --allow-referenced to override)."
            )

    text = table.text
    log: list[str] = []
    targets = sorted((in_group[k] for k in wanted_lower), key=lambda v: -v.span[0])
    for var in targets:
        start, end = var.span
        # Remove leading whitespace (line indentation/CRLF) belonging to this element when possible.
        ws_start = start
        while ws_start > 0 and text[ws_start - 1] in (" ", "\t", "\r", "\n"):
            ws_start -= 1
        text = text[:ws_start] + text[end:]
        log.append(f"removed {scope} {var.name} from {label}")
    proj._store(table, text)
    return log


def _cmd_add_var(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    return _finish(
        proj,
        args,
        op_add_var(
            proj,
            args.name,
            args.dtype,
            scope=args.scope,
            pou=args.pou,
            initial=args.initial,
            comment=args.comment,
            publish=args.publish,
            publish_value=args.publish_value,
            update=args.update,
        ),
    )


def _cmd_remove_var(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    return _finish(
        proj,
        args,
        op_remove_var(
            proj,
            args.names,
            scope=args.scope,
            pou=args.pou,
            allow_referenced=args.allow_referenced,
        ),
    )


def _read_local_tsv(path: Path) -> list[dict[str, str]]:
    """Read a variable TSV requiring only ``Name`` and ``Data Type`` columns."""
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    if not lines:
        raise Smc2Error(f"{path} is empty")
    header = [h.strip() for h in lines[0].split("\t")]
    need = {"Name", "Data Type"}
    if not need <= set(header):
        raise Smc2Error(f"{path} must have columns {sorted(need)}; found {header}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        cells = line.split("\t")
        cells += [""] * (len(header) - len(cells))
        rows.append(dict(zip(header, (c.strip() for c in cells), strict=False)))
    return rows


def _pou_short_type(subtype: str) -> str:
    low = subtype.lower()
    if "ladder" in low:
        return "LD"
    if "structuredtext" in low:
        return "ST"
    return subtype or "?"


def _resolve_st_body(proj: Project, pou_name: str) -> tuple[PouInfo, str]:
    pous = proj.pous()
    if not pous:
        raise Smc2Error("No Program POUs found (missing or empty .oem metadata).")
    target = pou_name.strip().lower()
    pou = next((p for p in pous if p.name.lower() == target), None)
    if pou is None:
        available = ", ".join(p.name for p in pous)
        raise Smc2Error(f"POU '{pou_name}' not found. Available: {available}.")
    st_entries = [
        entry_path
        for entry_path, subtype, _bname in pou.body_entries
        if subtype == "StructuredText" and entry_path
    ]
    if not st_entries:
        raise Smc2Error(
            f"POU '{pou.name}' ({_pou_short_type(pou.subtype)}) has no StructuredText body entry."
        )
    return pou, st_entries[0]


def op_export_st(proj: Project, pou_name: str) -> tuple[PouInfo, str]:
    """Extract unescaped UTF-8 ST source (``\\n`` line endings) from ``pou_name``."""
    pou, entry_path = _resolve_st_body(proj, pou_name)
    raw = proj.edited.get(entry_path, proj.data[entry_path])
    try:
        root = _safe_xml_fromstring(raw)
    except ET.ParseError as exc:
        raise Smc2Error(f"Malformed ST XML in {entry_path}: {exc}") from exc
    text_el = next((el for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "Text"), None)
    if text_el is None:
        raise Smc2Error(f"No <Text> element found in ST entry {entry_path}.")
    body = (text_el.text or "").replace("\r\n", "\n").replace("\r", "\n")
    return pou, body


def op_sync_st(
    proj: Project,
    pou_name: str,
    st_source: str,
    *,
    globals_tsv: Path | None = None,
    externals_tsv: Path | None = None,
    internals_tsv: Path | None = None,
    publish_value: str = DEFAULT_PUBLISH_VALUE,
) -> list[str]:
    """Replace ``<Text>`` in ``pou_name``'s ``<StructuredTextModel>`` and optionally sync TSVs."""
    pou, entry_path = _resolve_st_body(proj, pou_name)
    raw = proj.edited.get(entry_path, proj.data[entry_path])
    bom = raw.startswith(b"\xef\xbb\xbf")
    xml_txt = raw.decode("utf-8-sig")

    normalized = st_source.replace("\r\n", "\n").replace("\r", "\n")
    escaped = _xml_text(normalized).replace("\n", "&#xD;\n")
    text_re = re.compile(r"(<Text\b[^>]*>.*?</Text>|<Text\b[^>]*/>)", re.DOTALL)
    if not text_re.search(xml_txt):
        raise Smc2Error(f"No <Text> element found in ST entry {entry_path}.")
    updated_xml = text_re.sub(lambda _m: f"<Text>{escaped}</Text>", xml_txt, count=1)

    out_bytes = (b"\xef\xbb\xbf" if bom else b"") + updated_xml.encode("utf-8")
    try:
        _safe_xml_fromstring(out_bytes)
    except ET.ParseError as exc:
        raise Smc2Error(f"Refusing to write malformed ST XML for {entry_path}: {exc}") from exc
    proj.edited[entry_path] = out_bytes
    log = [f"updated ST body in {pou.name} ({Path(entry_path).name}, {len(normalized.splitlines())} lines)"]

    if globals_tsv is not None:
        g_rows = read_tsv(globals_tsv)
        log.extend(_op_sync_global(proj, g_rows, publish_value))
    if externals_tsv is not None:
        ext_rows = _read_local_tsv(externals_tsv)
        for row in ext_rows:
            name = row["Name"]
            if not name or name.startswith("_"):
                continue
            log.extend(
                op_add_var(
                    proj,
                    name,
                    row["Data Type"],
                    scope="external",
                    pou=pou.name,
                    comment=row.get("Comment", ""),
                    update=True,
                )
            )
    if internals_tsv is not None:
        int_rows = _read_local_tsv(internals_tsv)
        for row in int_rows:
            name = row["Name"]
            if not name or name.startswith("_"):
                continue
            log.extend(
                op_add_var(
                    proj,
                    name,
                    row["Data Type"],
                    scope="local",
                    pou=pou.name,
                    initial=row.get("Initial Value", ""),
                    comment=row.get("Comment", ""),
                    update=True,
                )
            )
    return log


def _cmd_list_axes(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    axes = proj.axes()
    if args.json:
        payload = [
            {
                "name": a.name,
                "axis_number": a.axis_number,
                "entity_id": a.entity_id,
                "xml_entry": a.xml_entry,
                "axis_type": a.axis_type,
                "use_axis": a.use_axis,
                "output_device": a.output_device,
                "unit": a.unit,
                "pulses_per_rev": a.pulses_per_rev,
                "travel_per_rev": a.travel_per_rev,
                "max_velocity": a.max_velocity,
                "max_jog_velocity": a.max_jog_velocity,
                "max_accel": a.max_accel,
                "max_decel": a.max_decel,
                "max_torque_pos": a.max_torque_pos,
                "max_torque_neg": a.max_torque_neg,
                "soft_limit_mode": a.soft_limit_mode,
                "soft_limit_pos": a.soft_limit_pos,
                "soft_limit_neg": a.soft_limit_neg,
                "homing_mode": a.homing_mode,
                "homing_velocity": a.homing_velocity,
                "count_mode": a.count_mode,
                "encoder_type": a.encoder_type,
            }
            for a in axes
        ]
        print(json.dumps(payload, indent=2))
        return 0
    if not axes:
        print("No axes found.")
        return 0
    print(
        f"{'#':<3} {'Name':<14} {'Type':<16} {'Use':<7} {'Unit':<6} "
        f"{'Pls/Rev':<10} {'Trv/Rev':<10} {'MaxVel':<12} {'MaxJogVel':<11} "
        f"{'SoftLimits':<12} {'Homing':<14} {'Count':<7} {'OutputDevice'}"
    )
    for a in axes:
        print(
            f"{a.axis_number:<3} {a.name:<14} {a.axis_type:<16} {a.use_axis:<7} {a.unit:<6} "
            f"{a.pulses_per_rev:<10} {a.travel_per_rev:<10} {a.max_velocity:<12} {a.max_jog_velocity:<11} "
            f"{a.soft_limit_mode:<12} {a.homing_mode:<14} {a.count_mode:<7} {a.output_device}"
        )
    return 0


def _cmd_set_axis(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    log = op_set_axis(
        proj,
        args.axis_name,
        unit=args.unit,
        pulses_per_rev=args.pulses_per_rev,
        travel_per_rev=args.travel_per_rev,
        max_vel=args.max_vel,
        max_jog_vel=args.max_jog_vel,
        max_accel=args.max_accel,
        max_decel=args.max_decel,
        max_torque_pos=args.max_torque_pos,
        max_torque_neg=args.max_torque_neg,
        soft_limit_mode=args.soft_limit_mode,
        soft_limit_pos=args.soft_limit_pos,
        soft_limit_neg=args.soft_limit_neg,
        homing_mode=args.homing_mode,
        homing_vel=args.homing_vel,
        count_mode=args.count_mode,
        axis_type=args.axis_type,
        use_axis=args.use_axis,
    )
    return _finish(proj, args, log)


def _cmd_add_axis(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    log = op_add_axis(
        proj,
        args.axis_name,
        axis_number=args.axis_number,
        from_axis=args.from_axis,
        axis_type=args.axis_type,
        output_device=args.output_device,
        unit=args.unit,
        pulses_per_rev=args.pulses_per_rev,
        travel_per_rev=args.travel_per_rev,
        max_vel=args.max_vel,
        max_jog_vel=args.max_jog_vel,
        soft_limit_mode=args.soft_limit_mode,
        soft_limit_pos=args.soft_limit_pos,
        soft_limit_neg=args.soft_limit_neg,
        homing_mode=args.homing_mode,
        count_mode=args.count_mode,
    )
    return _finish(proj, args, log)


def _cmd_list_pous(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    pous = proj.pous()
    if args.json:
        payload = [
            {
                "name": p.name,
                "subtype": p.subtype,
                "type": _pou_short_type(p.subtype),
                "program_id": p.program_id,
                "var_table_id": p.var_table_id,
                "body_entries": [
                    {"entry": e, "subtype": s, "name": n} for e, s, n in p.body_entries
                ],
                "tasks": p.tasks,
            }
            for p in pous
        ]
        print(json.dumps(payload, indent=2))
        return 0
    if not pous:
        print("No Program POUs found.")
        return 0
    print(f"{'POU':<20} {'Type':<6} {'Var Table GUID':<38} {'Bodies':<24} {'Tasks'}")
    for p in pous:
        bodies = f"{len(p.body_entries)}: " + ", ".join(n or s for _e, s, n in p.body_entries)
        tasks = ", ".join(p.tasks) if p.tasks else "unassigned"
        print(f"{p.name:<20} {_pou_short_type(p.subtype):<6} {p.var_table_id:<38} {bodies:<24} {tasks}")
    return 0


def _cmd_export_st(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    _pou, body = op_export_st(proj, args.pou)
    if args.output:
        out = Path(args.output)
        if out.exists() and not args.force:
            raise Smc2Error(f"{out} already exists; pass --force to overwrite it.")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(body, encoding="utf-8", newline="\n")
        print(f"Exported ST source for '{args.pou}' to {out}")
    else:
        print(body, end="")
    return 0


def _collect_all_guids(proj: Project) -> set[str]:
    """Collect GUIDs from all variable tables and ``.oem`` entities to guarantee uniqueness."""
    used = _collect_existing_ids(proj)
    for name, raw in proj._iter_entries():
        if not name.lower().endswith(".oem"):
            continue
        txt = raw.decode("utf-8-sig", errors="ignore")
        for m in re.finditer(r'\b(?:id|trackingId)="([0-9a-fA-F-]{36})"', txt):
            used.add(m.group(1).lower())
    return used


_ENTITY_TAG_RE = re.compile(r"<(/?)Entity\b([^>]*?)(/?)>")


def _find_entity_span(
    oem_text: str,
    entity_type: str,
    *,
    subtype: str | None = None,
    name: str | None = None,
    start_pos: int = 0,
    end_pos: int | None = None,
) -> tuple[int, int] | None:
    """Locate the ``(start, end)`` span of a balanced ``<Entity ...>...</Entity>`` block."""
    search_end = len(oem_text) if end_pos is None else end_pos
    target_name = name.lower() if name is not None else None
    pos = start_pos
    while True:
        m = _ENTITY_TAG_RE.search(oem_text, pos, search_end)
        if not m:
            return None
        is_close, attr_str, is_self = m.group(1) == "/", m.group(2), m.group(3) == "/"
        if is_close:
            pos = m.end()
            continue
        attrs = dict(ATTR_RE.findall(attr_str))
        if (
            attrs.get("type") == entity_type
            and (subtype is None or attrs.get("subtype") == subtype)
            and (target_name is None or attrs.get("name", "").lower() == target_name)
        ):
            if is_self:
                return m.start(), m.end()
            depth = 1
            scan = m.end()
            while depth > 0:
                nm = _ENTITY_TAG_RE.search(oem_text, scan, search_end)
                if not nm:
                    return None
                if nm.group(1) == "/":
                    depth -= 1
                elif nm.group(3) != "/":
                    depth += 1
                scan = nm.end()
            return m.start(), scan
        pos = m.end()


def _insert_into_child_entities(oem_text: str, parent_span: tuple[int, int], child_xml: str) -> str:
    """Insert ``child_xml`` inside ``parent_span``'s ``<ChildEntities>`` element."""
    p_start, p_end = parent_span
    block = oem_text[p_start:p_end]
    nl = "\r\n" if "\r\n" in oem_text else "\n"
    # Match the parent's own ChildEntities tag (last one at parent's closing edge)
    ce_close = block.rfind("</ChildEntities>")
    if ce_close != -1:
        line_start = block.rfind("\n", 0, ce_close)
        indent = block[line_start + 1: ce_close] if line_start != -1 else ""
        if indent.strip():
            indent = ""
        indented_child = nl.join((indent + "  " + ln) if ln else ln for ln in child_xml.splitlines())
        insert_at = p_start + ce_close
        return oem_text[:insert_at] + indented_child + nl + indent + oem_text[insert_at:]

    ce_self_re = re.compile(r"<ChildEntities\s*/>")
    matches = list(ce_self_re.finditer(block))
    if not matches:
        raise Smc2Error("Parent <Entity> has no <ChildEntities> element in .oem.")
    m = matches[-1]
    line_start = block.rfind("\n", 0, m.start())
    indent = block[line_start + 1: m.start()] if line_start != -1 else ""
    if indent.strip():
        indent = ""
    indented_child = nl.join((indent + "  " + ln) if ln else ln for ln in child_xml.splitlines())
    replacement = f"<ChildEntities>{nl}{indented_child}{nl}{indent}</ChildEntities>"
    return oem_text[: p_start + m.start()] + replacement + oem_text[p_start + m.end():]


def _store_oem(proj: Project, oem_path: str, oem_text: str, bom: bool) -> None:
    out_bytes = (b"\xef\xbb\xbf" if bom else b"") + oem_text.encode("utf-8")
    try:
        _safe_xml_fromstring(out_bytes)
    except ET.ParseError as exc:
        raise Smc2Error(f"Refusing to write malformed .oem XML ({oem_path}): {exc}") from exc
    proj.edited[oem_path] = out_bytes


_ASSOC_PROG_XML = (
    '<AssociatedProgramModel '
    'xmlns="http://schemas.datacontract.org/2004/07/Omron.Cxap.Modules.TaskConfiguration.Models" '
    'xmlns:i="http://www.w3.org/2001/XMLSchema-instance">'
    "<PouInstanceName/></AssociatedProgramModel>"
)

_BOOKMARK_GROUP_XML = (
    '<BookmarkGroup '
    'xmlns="http://schemas.datacontract.org/2004/07/Omron.Cxap.Modules.Programming.Core" '
    'xmlns:i="http://www.w3.org/2001/XMLSchema-instance">'
    "<Bookmarks/></BookmarkGroup>"
)


def op_set_task(
    proj: Project,
    task_name: str,
    *,
    assign: list[str] | None = None,
    unassign: list[str] | None = None,
) -> list[str]:
    """Assign and/or unassign Program POUs on a ``NexTask`` in ``.oem``."""
    assign_list = list(assign or [])
    unassign_list = list(unassign or [])
    if not assign_list and not unassign_list:
        raise Smc2Error("Specify at least one --assign or --unassign POU.")

    oem_path, oem_raw = proj._oem_entry()
    bom = oem_raw.startswith(b"\xef\xbb\xbf")
    oem_text = oem_raw.decode("utf-8-sig")
    oem_dir = oem_path.rsplit("/", 1)[0] if "/" in oem_path else ""

    task_span = _find_entity_span(oem_text, "NexTask", name=task_name)
    if task_span is None:
        try:
            root = _safe_xml_fromstring(oem_raw)
            avail = [
                e.attrib.get("name", "")
                for e in root.iter("Entity")
                if e.attrib.get("type") == "NexTask" and e.attrib.get("name")
            ]
        except ET.ParseError:
            avail = []
        raise Smc2Error(
            f"Task '{task_name}' not found in .oem."
            + (f" Available: {', '.join(avail)}." if avail else "")
        )

    pous_by_name = {p.name.lower(): p for p in proj.pous()}
    used_ids = _collect_all_guids(proj)
    now_str = datetime.now().strftime("%m/%d/%Y %H:%M:%S")
    log: list[str] = []

    for pou_name in unassign_list:
        if pou_name.lower() not in pous_by_name:
            raise Smc2Error(
                f"POU '{pou_name}' not found. Available: {', '.join(p.name for p in pous_by_name.values())}."
            )
        task_span = _find_entity_span(oem_text, "NexTask", name=task_name)
        assert task_span is not None
        assoc_span = _find_entity_span(
            oem_text,
            "NexAssociatedProgram",
            name=pou_name,
            start_pos=task_span[0],
            end_pos=task_span[1],
        )
        if assoc_span is None:
            log.append(f"POU '{pou_name}' is not assigned to task '{task_name}' (skipped)")
            continue
        assoc_block = oem_text[assoc_span[0]: assoc_span[1]]
        id_match = re.search(r'\bid="([^"]+)"', assoc_block)
        ws_start = assoc_span[0]
        while ws_start > 0 and oem_text[ws_start - 1] in (" ", "\t", "\r", "\n"):
            ws_start -= 1
        oem_text = oem_text[:ws_start] + oem_text[assoc_span[1]:]
        if id_match:
            assoc_id = id_match.group(1)
            assoc_entry = f"{oem_dir}/{assoc_id}.xml" if oem_dir else f"{assoc_id}.xml"
            if assoc_entry in proj.data or assoc_entry in proj.added:
                proj.removed.add(assoc_entry)
                proj.added.pop(assoc_entry, None)
                proj.edited.pop(assoc_entry, None)
        log.append(f"unassigned {pous_by_name[pou_name.lower()].name} from task {task_name}")

    for pou_name in assign_list:
        pou = pous_by_name.get(pou_name.lower())
        if pou is None:
            raise Smc2Error(
                f"POU '{pou_name}' not found. Available: {', '.join(p.name for p in pous_by_name.values())}."
            )
        task_span = _find_entity_span(oem_text, "NexTask", name=task_name)
        assert task_span is not None
        existing_assoc = _find_entity_span(
            oem_text,
            "NexAssociatedProgram",
            name=pou.name,
            start_pos=task_span[0],
            end_pos=task_span[1],
        )
        if existing_assoc is not None:
            log.append(f"POU '{pou.name}' already assigned to task '{task_name}' (skipped)")
            continue
        assoc_id = _fresh_uuid(used_ids)
        track_id = _fresh_uuid(used_ids)
        assoc_xml = (
            f'<Entity type="NexAssociatedProgram" subtype="{_attr(pou.subtype)}" id="{assoc_id}" '
            f'name="{_attr(pou.name)}" version="0" dateCreated="{now_str}" '
            f'dateLastModified="{now_str}" trackingId="{track_id}" DN="{_attr(pou.name)}">\n'
            f"  <AccessInfos />\n"
            f"  <ChildEntities />\n"
            f"</Entity>"
        )
        oem_text = _insert_into_child_entities(oem_text, task_span, assoc_xml)
        assoc_entry = f"{oem_dir}/{assoc_id}.xml" if oem_dir else f"{assoc_id}.xml"
        proj.added[assoc_entry] = _ASSOC_PROG_XML.encode("utf-8")
        proj.removed.discard(assoc_entry)
        log.append(f"assigned {pou.name} -> task {task_name} ({assoc_id})")

    _store_oem(proj, oem_path, oem_text, bom)
    return log


def op_add_st_pou(
    proj: Project,
    pou_name: str,
    st_source: str,
    *,
    globals_tsv: Path | None = None,
    externals_tsv: Path | None = None,
    internals_tsv: Path | None = None,
    task: str | None = None,
    unassign_pou: str | None = None,
    publish_value: str = DEFAULT_PUBLISH_VALUE,
) -> list[str]:
    """Create a new Structured Text ``Program`` POU in ``.oem`` and sync optional TSVs/task."""
    if not _is_valid_ident(pou_name):
        raise Smc2Error(f"Invalid POU name '{pou_name}'.")
    if unassign_pou and not task:
        raise Smc2Error("--unassign-pou requires --task.")

    existing_pous = proj.pous()
    if any(p.name.lower() == pou_name.lower() for p in existing_pous):
        raise Smc2Error(f"POU '{pou_name}' already exists in archive (use sync-st to update it).")

    oem_path, oem_raw = proj._oem_entry()
    bom = oem_raw.startswith(b"\xef\xbb\xbf")
    oem_text = oem_raw.decode("utf-8-sig")
    oem_dir = oem_path.rsplit("/", 1)[0] if "/" in oem_path else ""

    iec_span = _find_entity_span(oem_text, "Group", subtype="IecPrograms")
    if iec_span is None:
        iec_span = _find_entity_span(oem_text, "Group", subtype="IecPous")
    if iec_span is None:
        raise Smc2Error('No <Entity type="Group" subtype="IecPrograms"> found in .oem.')

    used_ids = _collect_all_guids(proj)
    now_str = datetime.now().strftime("%m/%d/%Y %H:%M:%S")
    prog_id = _fresh_uuid(used_ids)
    prog_track = _fresh_uuid(used_ids)
    dbg_id = _fresh_uuid(used_ids)
    dbg_track = _fresh_uuid(used_ids)
    var_id = _fresh_uuid(used_ids)
    var_track = _fresh_uuid(used_ids)
    var_src_id = _fresh_uuid(used_ids)
    var_src_track = _fresh_uuid(used_ids)
    body_id = _fresh_uuid(used_ids)
    body_track = _fresh_uuid(used_ids)
    body_src_id = _fresh_uuid(used_ids)
    body_src_track = _fresh_uuid(used_ids)
    body_psrc_id = _fresh_uuid(used_ids)
    body_psrc_track = _fresh_uuid(used_ids)

    prog_xml = (
        f'<Entity type="Program" subtype="StructuredText" id="{prog_id}" name="{_attr(pou_name)}" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" author="Admin" '
        f'trackingId="{prog_track}" DN="{_attr(pou_name)}">\n'
        f"  <AccessInfos />\n"
        f"  <ChildEntities>\n"
        f'    <Entity type="DebugProgramSetting" subtype="" id="{dbg_id}" '
        f'name="DebugProgramSetting0.00" version="0" dateCreated="{now_str}" '
        f'dateLastModified="{now_str}" trackingId="{dbg_track}">\n'
        f"      <AccessInfos />\n"
        f"      <ChildEntities />\n"
        f"    </Entity>\n"
        f'    <Entity type="Variables" subtype="StructuredText" id="{var_id}" name="Variables" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" trackingId="{var_track}">\n'
        f"      <AccessInfos />\n"
        f"      <ChildEntities>\n"
        f'        <Entity type="SourceHolder" subtype="" id="{var_src_id}" name="Source" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" trackingId="{var_src_track}">\n'
        f"          <AccessInfos />\n"
        f"          <ChildEntities />\n"
        f"        </Entity>\n"
        f"      </ChildEntities>\n"
        f"    </Entity>\n"
        f'    <Entity type="PouBody" subtype="StructuredText" id="{body_id}" name="Program Body" '
        f'version="0.2" dateCreated="{now_str}" dateLastModified="{now_str}" trackingId="{body_track}">\n'
        f"      <AccessInfos />\n"
        f"      <ChildEntities>\n"
        f'        <Entity type="SourceHolder" subtype="" id="{body_src_id}" name="Source" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" trackingId="{body_src_track}">\n'
        f"          <AccessInfos />\n"
        f"          <ChildEntities />\n"
        f"        </Entity>\n"
        f'        <Entity type="PouBodySourceHolder" subtype="" id="{body_psrc_id}" '
        f'name="PouBodySourceHolder" version="0" dateCreated="{now_str}" '
        f'dateLastModified="{now_str}" trackingId="{body_psrc_track}">\n'
        f"          <AccessInfos />\n"
        f"          <ChildEntities />\n"
        f"        </Entity>\n"
        f"      </ChildEntities>\n"
        f"    </Entity>\n"
        f"  </ChildEntities>\n"
        f"</Entity>"
    )
    oem_text = _insert_into_child_entities(oem_text, iec_span, prog_xml)
    _store_oem(proj, oem_path, oem_text, bom)

    # Create variable table XML (clone system vars from an existing local VarTable when available)
    ltables = proj.local_tables()
    sys_elems: list[str] = []
    if ltables:
        src_lt = ltables[0]
        for v in src_lt.vars:
            if v.group == "VAR" and v.is_system:
                elem = src_lt.text[v.span[0]: v.span[1]]
                sys_elems.append(_set_attrs(elem, Id=_fresh_uuid(used_ids)))

    var_body = "\r\n".join(f"    {e}" for e in sys_elems)
    if var_body:
        var_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\r\n'
            "<data>\r\n"
            '  <VariableGroup Name="VAR" Attribute="" ViewType="DefaultGroup">\r\n'
            f"{var_body}\r\n"
            "  </VariableGroup>\r\n"
            '  <VariableGroup Name="VAR_EXTERNAL" Attribute="External" ViewType="ExternalGroup">\r\n'
            "  </VariableGroup>\r\n"
            "</data>\r\n"
        )
    else:
        var_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\r\n'
            "<data>\r\n"
            '  <VariableGroup Name="VAR" Attribute="" ViewType="DefaultGroup">\r\n'
            "  </VariableGroup>\r\n"
            '  <VariableGroup Name="VAR_EXTERNAL" Attribute="External" ViewType="ExternalGroup">\r\n'
            "  </VariableGroup>\r\n"
            "</data>\r\n"
        )
    var_entry = f"{oem_dir}/{var_id}.xml" if oem_dir else f"{var_id}.xml"
    var_bytes = var_xml.encode("utf-8")
    _safe_xml_fromstring(var_bytes)
    proj.added[var_entry] = var_bytes

    # Create StructuredTextModel XML + companion BookmarkGroup
    normalized = st_source.replace("\r\n", "\n").replace("\r", "\n")
    escaped = _xml_text(normalized).replace("\n", "&#xD;\n")
    body_xml = (
        '<StructuredTextModel '
        'xmlns="http://schemas.datacontract.org/2004/07/Omron.Cxap.Modules.StructuredText.Core" '
        'xmlns:i="http://www.w3.org/2001/XMLSchema-instance">'
        f"<Text>{escaped}</Text></StructuredTextModel>"
    )
    body_entry = f"{oem_dir}/{body_id}.xml" if oem_dir else f"{body_id}.xml"
    body_bytes = body_xml.encode("utf-8")
    _safe_xml_fromstring(body_bytes)
    proj.added[body_entry] = body_bytes

    bm_entry = f"{oem_dir}/{body_id}.BookmarkGroup" if oem_dir else f"{body_id}.BookmarkGroup"
    proj.added[bm_entry] = _BOOKMARK_GROUP_XML.encode("utf-8")

    log = [
        f"added ST POU {pou_name} (vars={var_id}.xml, body={body_id}.xml, {len(normalized.splitlines())} lines)"
    ]

    if globals_tsv is not None:
        g_rows = read_tsv(globals_tsv)
        log.extend(_op_sync_global(proj, g_rows, publish_value))
    if externals_tsv is not None:
        ext_rows = _read_local_tsv(externals_tsv)
        for row in ext_rows:
            name = row["Name"]
            if not name:
                continue
            log.extend(
                op_add_var(
                    proj,
                    name,
                    row["Data Type"],
                    scope="external",
                    pou=pou_name,
                    comment=row.get("Comment", ""),
                    update=True,
                )
            )
    if internals_tsv is not None:
        int_rows = _read_local_tsv(internals_tsv)
        for row in int_rows:
            name = row["Name"]
            if not name or name.startswith("_"):
                continue
            log.extend(
                op_add_var(
                    proj,
                    name,
                    row["Data Type"],
                    scope="local",
                    pou=pou_name,
                    initial=row.get("Initial Value", ""),
                    comment=row.get("Comment", ""),
                    update=True,
                )
            )

    if task:
        log.extend(
            op_set_task(
                proj,
                task,
                assign=[pou_name],
                unassign=[unassign_pou] if unassign_pou else None,
            )
        )
    return log


def _cmd_add_st_pou(args: argparse.Namespace) -> int:
    st_path = Path(args.st)
    if not st_path.is_file():
        raise Smc2Error(f"ST file not found: {st_path}")
    st_source = st_path.read_text(encoding="utf-8-sig")
    proj = Project(Path(args.project))
    log = op_add_st_pou(
        proj,
        args.pou,
        st_source,
        globals_tsv=Path(args.globals_tsv) if args.globals_tsv else None,
        externals_tsv=Path(args.externals_tsv) if args.externals_tsv else None,
        internals_tsv=Path(args.internals_tsv) if args.internals_tsv else None,
        task=args.task,
        unassign_pou=args.unassign_pou,
        publish_value=args.publish_value,
    )
    return _finish(proj, args, log)


def _cmd_set_task(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    log = op_set_task(proj, args.task, assign=args.assign, unassign=args.unassign)
    return _finish(proj, args, log)


def _sync_pou_tsvs(
    proj: Project,
    pou_name: str,
    *,
    globals_tsv: Path | None = None,
    externals_tsv: Path | None = None,
    internals_tsv: Path | None = None,
    publish_value: str = DEFAULT_PUBLISH_VALUE,
) -> list[str]:
    """Sync optional globals/externals/internals TSV files into a POU."""
    log: list[str] = []
    if globals_tsv is not None:
        g_rows = read_tsv(globals_tsv)
        log.extend(_op_sync_global(proj, g_rows, publish_value))
    if externals_tsv is not None:
        ext_rows = _read_local_tsv(externals_tsv)
        for row in ext_rows:
            name = row["Name"]
            if not name:
                continue
            log.extend(
                op_add_var(
                    proj,
                    name,
                    row["Data Type"],
                    scope="external",
                    pou=pou_name,
                    comment=row.get("Comment", ""),
                    update=True,
                )
            )
    if internals_tsv is not None:
        int_rows = _read_local_tsv(internals_tsv)
        for row in int_rows:
            name = row["Name"]
            if not name or name.startswith("_"):
                continue
            log.extend(
                op_add_var(
                    proj,
                    name,
                    row["Data Type"],
                    scope="local",
                    pou=pou_name,
                    initial=row.get("Initial Value", ""),
                    comment=row.get("Comment", ""),
                    update=True,
                )
            )
    return log


def _spec_parse_contact(item: Any, rung_idx: int) -> tuple[str, bool, bool]:
    if isinstance(item, str):
        s = item.strip()
        if not s:
            raise Smc2Error(f"Rung {rung_idx}: empty contact name.")
        if s.startswith("!"):
            return s[1:].strip(), True, False
        return s, False, False
    if isinstance(item, dict):
        var = str(item.get("var", "")).strip()
        if not var:
            raise Smc2Error(f"Rung {rung_idx}: contact dict missing 'var'.")
        return var, bool(item.get("nc", False)), bool(item.get("pos_edge", False))
    if isinstance(item, (list, tuple)):
        return _normalize_contact(tuple(item))
    raise Smc2Error(f"Rung {rung_idx}: invalid contact spec {item!r}.")


def _spec_parse_coil(item: Any, rung_idx: int) -> tuple[str, bool, bool, bool]:
    if isinstance(item, str):
        var = item.strip()
        if not var:
            raise Smc2Error(f"Rung {rung_idx}: empty coil name.")
        return var, False, False, False
    if isinstance(item, dict):
        var = str(item.get("var", "")).strip()
        if not var:
            raise Smc2Error(f"Rung {rung_idx}: coil dict missing 'var'.")
        return (
            var,
            bool(item.get("set", False)),
            bool(item.get("reset", False)),
            bool(item.get("negated", False)),
        )
    raise Smc2Error(f"Rung {rung_idx}: invalid coil spec {item!r}.")


def _spec_parse_pin(item: Any, rung_idx: int) -> tuple[str, ...]:
    if isinstance(item, dict):
        pname = str(item.get("name", "")).strip()
        dtype = str(item.get("type", "")).strip()
        var = str(item.get("var", "")).strip()
        if not pname or not dtype:
            raise Smc2Error(f"Rung {rung_idx}: FB pin dict requires 'name' and 'type'.")
        if "inout" in item:
            return (pname, dtype, var, bool(item["inout"]))
        return (pname, dtype, var)
    if isinstance(item, (list, tuple)):
        return _normalize_pin(tuple(item))
    raise Smc2Error(f"Rung {rung_idx}: invalid FB pin spec {item!r}.")


def _compile_ld_spec(spec: dict[str, Any] | list[dict[str, Any]], *, ndjson: bool = False) -> str:
    """Compile a declarative JSON Ladder rung spec into v1.30 XML or v1.40+ NDJSON."""
    if isinstance(spec, dict):
        if "rungs" not in spec or not isinstance(spec["rungs"], list):
            raise Smc2Error('Ladder spec object must contain a "rungs" list.')
        rungs = spec["rungs"]
    elif isinstance(spec, list):
        rungs = spec
    else:
        raise Smc2Error("Ladder spec must be a JSON object with 'rungs' or a list of rung dicts.")

    if not rungs:
        raise Smc2Error("Ladder spec 'rungs' list cannot be empty.")

    lb: LadderBuilder | NdjsonLadderBuilder = NdjsonLadderBuilder() if ndjson else LadderBuilder()
    for idx, rung in enumerate(rungs):
        if not isinstance(rung, dict):
            raise Smc2Error(f"Rung {idx}: expected dict, got {type(rung).__name__}.")
        kind = str(rung.get("kind", "")).strip().lower()
        comment = str(rung.get("comment", ""))

        if kind == "series":
            raw_contacts = rung.get("contacts")
            if not isinstance(raw_contacts, list) or not raw_contacts:
                raise Smc2Error(f"Rung {idx} (series): missing non-empty 'contacts' list.")
            if "coil" not in rung:
                raise Smc2Error(f"Rung {idx} (series): missing required 'coil'.")
            contacts = [_spec_parse_contact(c, idx) for c in raw_contacts]
            coil_var, set_c, rst_c, neg_c = _spec_parse_coil(rung["coil"], idx)
            lb.add_series_rung(
                comment,
                contacts,
                coil_var,
                set_coil=set_c,
                reset_coil=rst_c,
                negated_coil=neg_c,
            )
        elif kind == "parallel_or":
            raw_branches = rung.get("branches")
            if not isinstance(raw_branches, list) or len(raw_branches) < 2:
                raise Smc2Error(f"Rung {idx} (parallel_or): 'branches' must have >= 2 branch lists.")
            if "coil" not in rung:
                raise Smc2Error(f"Rung {idx} (parallel_or): missing required 'coil'.")
            branches = [[_spec_parse_contact(c, idx) for c in b] for b in raw_branches]
            raw_post = rung.get("post_contacts") or []
            post_contacts = [_spec_parse_contact(c, idx) for c in raw_post]
            coil_var, set_c, rst_c, neg_c = _spec_parse_coil(rung["coil"], idx)
            lb.add_parallel_or_rung(
                comment,
                branches,
                coil_var,
                post_contacts=post_contacts,
                set_coil=set_c,
                reset_coil=rst_c,
                negated_coil=neg_c,
            )
        elif kind == "fb":
            fb_type = str(rung.get("fb_type") or rung.get("definition") or "").strip()
            instance = str(rung.get("instance", "")).strip()
            if not fb_type or not instance:
                raise Smc2Error(f"Rung {idx} (fb): requires 'fb_type' and 'instance'.")
            if "inputs" not in rung or "outputs" not in rung:
                raise Smc2Error(f"Rung {idx} (fb): requires 'inputs' and 'outputs' lists.")
            raw_en = rung.get("enable_contacts")
            contacts = (
                [_spec_parse_contact(c, idx) for c in raw_en]
                if isinstance(raw_en, list) and raw_en
                else [("P_On", False, False)]
            )
            in_pins = [_spec_parse_pin(p, idx) for p in rung["inputs"]]
            out_pins = [_spec_parse_pin(p, idx) for p in rung["outputs"]]
            out_coil = str(rung.get("out_coil", "")).strip() or f"{instance}_Done"
            in_power_pin = str(rung.get("in_power_pin", "Enable")).strip() or "Enable"
            out_power_pin = str(rung.get("out_power_pin", "Done")).strip() or "Done"
            lb.add_fb_rung(
                comment,
                contacts,
                fb_type,
                instance,
                in_pins,
                out_pins,
                out_coil,
                in_power_pin=in_power_pin,
                out_power_pin=out_power_pin,
            )
        elif kind == "move":
            src = str(rung.get("src") if "src" in rung else rung.get("in", "")).strip()
            dst = str(rung.get("dst") if "dst" in rung else rung.get("out", "")).strip()
            if not src or not dst:
                raise Smc2Error(f"Rung {idx} (move): requires 'src' and 'dst'.")
            dtype = str(rung.get("data_type", "LREAL")).strip() or "LREAL"
            raw_en = rung.get("enable_contacts")
            if isinstance(raw_en, list) and raw_en:
                c_var, c_nc, _c_pe = _spec_parse_contact(raw_en[0], idx)
            else:
                c_var, c_nc = "P_On", False
            lb.add_move_rung(comment, src, dst, data_type=dtype, contact_var=c_var, contact_nc=c_nc)
        else:
            raise Smc2Error(
                f"Rung {idx}: unsupported kind '{kind}' (expected series, parallel_or, fb, or move)."
            )

    return lb.to_ndjson() if isinstance(lb, NdjsonLadderBuilder) else lb.to_xml()


def _resolve_ld_section(
    proj: Project,
    pou_name: str,
    section: str | None = None,
) -> tuple[PouInfo, str, str]:
    pous = proj.pous()
    if not pous:
        raise Smc2Error("No Program POUs found (missing or empty .oem metadata).")
    target = pou_name.strip().lower()
    pou = next((p for p in pous if p.name.lower() == target), None)
    if pou is None:
        available = ", ".join(p.name for p in pous)
        raise Smc2Error(f"POU '{pou_name}' not found. Available: {available}.")
    ld_entries = [
        (entry_path, bname or "Section0")
        for entry_path, subtype, bname in pou.body_entries
        if subtype == "Ladder" and entry_path
    ]
    if not ld_entries:
        raise Smc2Error(
            f"POU '{pou.name}' ({_pou_short_type(pou.subtype)}) has no Ladder body entry."
        )
    if section:
        sec_l = section.strip().lower()
        match = next(((ep, bn) for ep, bn in ld_entries if bn.lower() == sec_l), None)
        if match is None:
            avail = ", ".join(bn for _ep, bn in ld_entries)
            raise Smc2Error(f"Ladder section '{section}' not found in '{pou.name}'. Available: {avail}.")
        return pou, match[0], match[1]
    if len(ld_entries) == 1:
        return pou, ld_entries[0][0], ld_entries[0][1]
    avail = ", ".join(bn for _ep, bn in ld_entries)
    raise Smc2Error(
        f"--section is required when POU '{pou.name}' has multiple Ladder sections. Available: {avail}."
    )


def op_export_ld(
    proj: Project,
    pou_name: str,
    *,
    section: str | None = None,
) -> dict[str, Any]:
    """Parse an XML or NDJSON Ladder section into a structured dict."""
    pou, entry_path, sec_name = _resolve_ld_section(proj, pou_name, section=section)
    all_entries = dict(proj._iter_entries())
    raw = all_entries.get(entry_path)
    if raw is None:
        raise Smc2Error(f"Ladder entry '{entry_path}' not found in archive.")
    txt = raw.decode("utf-8-sig", errors="ignore")
    stripped = txt.lstrip()

    rungs_out: list[dict[str, Any]] = []
    if stripped.startswith("{"):
        fmt = "ndjson"
        for idx, r in enumerate(NdjsonLadderBuilder.parse_ndjson(txt)):
            contacts = []
            coils = []
            fbs = []
            functions = []
            for cl in r.get("CLs", []):
                t = cl.get("T")
                native_type = cl.get("__type")
                if t == "C":
                    contacts.append(
                        {"var": cl.get("V", ""), "nc": bool(cl.get("NC")), "pos_edge": bool(cl.get("PE"))}
                    )
                elif native_type == "LD":
                    contacts.append(
                        {
                            "var": cl.get("Var", ""),
                            "nc": bool(cl.get("Not") or cl.get("Neg")),
                            "pos_edge": bool(cl.get("Up")),
                        }
                    )
                elif t == "O":
                    coils.append(
                        {
                            "var": cl.get("V", ""),
                            "set": bool(cl.get("S")),
                            "reset": bool(cl.get("R")),
                            "negated": bool(cl.get("N")),
                        }
                    )
                elif native_type == "ST":
                    coils.append(
                        {
                            "var": cl.get("Var", ""),
                            "set": bool(cl.get("Set") or cl.get("S")),
                            "reset": bool(cl.get("Rst") or cl.get("Reset") or cl.get("R")),
                            "negated": bool(cl.get("Not") or cl.get("Neg")),
                        }
                    )
                elif t == "FB" or native_type == "FB":
                    if native_type == "FB":
                        fbs.append(
                            {
                                "definition": cl.get("Name", "") or cl.get("D", ""),
                                "instance": cl.get("Var", "") or cl.get("I", ""),
                                "inputs": cl.get("In", []),
                                "outputs": cl.get("Out", []),
                            }
                        )
                    else:
                        fbs.append(
                            {
                                "definition": cl.get("D", ""),
                                "instance": cl.get("I", ""),
                                "inputs": cl.get("IN", []),
                                "outputs": cl.get("OUT", []),
                            }
                        )
                elif t == "FN" or native_type in ("FUN", "FN"):
                    functions.append(
                        {
                            "name": cl.get("Name", "") or cl.get("D", ""),
                            "data_type": cl.get("DT", ""),
                            "in": cl.get("In", cl.get("IN", "")),
                            "out": cl.get("Out", cl.get("OUT", "")),
                        }
                    )
            rungs_out.append(
                {
                    "index": idx,
                    "comment": r.get("CMT", ""),
                    "contacts": contacts,
                    "coils": coils,
                    "fbs": fbs,
                    "functions": functions,
                    "inline_st": [],
                }
            )
    else:
        fmt = "xml"
        try:
            root = _safe_xml_fromstring(raw)
        except ET.ParseError as exc:
            raise Smc2Error(f"Malformed Ladder XML in {entry_path}: {exc}") from exc
        xsi_type = "{http://www.w3.org/2001/XMLSchema-instance}type"
        elements = root.find("Elements")
        rung_els = [el for el in (elements if elements is not None else []) if el.attrib.get(xsi_type) == "Rung"]
        for idx, rel in enumerate(rung_els):
            comment = (rel.findtext("Comment") or "").strip()
            contacts = []
            coils = []
            fbs = []
            functions = []
            inline_st = []
            children = rel.find("Elements")
            for c in (children if children is not None else []):
                ctype = c.attrib.get(xsi_type, "")
                if ctype == "Contact":
                    contacts.append(
                        {
                            "var": (c.findtext("Variable") or "").strip(),
                            "nc": (c.findtext("NormallyClosed") or "").lower() == "true",
                            "pos_edge": (c.findtext("PositiveTransitionSensing") or "").lower() == "true",
                        }
                    )
                elif ctype == "Coil":
                    coils.append(
                        {
                            "var": (c.findtext("Variable") or "").strip(),
                            "set": (c.findtext("Set") or "").lower() == "true",
                            "reset": (c.findtext("Reset") or "").lower() == "true",
                            "negated": (c.findtext("Negated") or "").lower() == "true",
                        }
                    )
                elif ctype == "FunctionBlockElement":
                    fbs.append(
                        {
                            "definition": (c.findtext("Definition") or "").strip(),
                            "instance": (c.findtext("Name") or "").strip(),
                        }
                    )
                elif ctype == "FunctionElement":
                    functions.append({"name": (c.findtext("Name") or "").strip()})
                elif ctype == "InlineST":
                    inline_st.append((c.findtext("Text") or c.findtext("Program") or "").strip())
            rungs_out.append(
                {
                    "index": idx,
                    "comment": comment,
                    "contacts": contacts,
                    "coils": coils,
                    "fbs": fbs,
                    "functions": functions,
                    "inline_st": inline_st,
                }
            )

    return {
        "pou": pou.name,
        "section": sec_name,
        "format": fmt,
        "rung_count": len(rungs_out),
        "rungs": rungs_out,
    }


def _format_ld_export_text(data: dict[str, Any]) -> str:
    lines = [
        f"POU: {data['pou']}  Section: {data['section']}  Format: {data['format']}  Rungs: {data['rung_count']}"
    ]
    for r in data["rungs"]:
        hdr = f"  [{r['index']:02d}]" + (f" {r['comment']}" if r["comment"] else "")
        lines.append(hdr)
        parts: list[str] = []
        if r["contacts"]:
            c_txt = " & ".join(
                ("!" if c["nc"] else "") + c["var"] + ("(P)" if c["pos_edge"] else "")
                for c in r["contacts"]
            )
            parts.append(f"IF {c_txt}")
        if r["fbs"]:
            parts.append("FB(" + ", ".join(f"{f['definition']}:{f['instance']}" for f in r["fbs"]) + ")")
        if r["functions"]:
            parts.append("FN(" + ", ".join(f["name"] for f in r["functions"]) + ")")
        if r["coils"]:
            o_txt = ", ".join(
                f"{o['var']}"
                + ("(S)" if o["set"] else "(R)" if o["reset"] else "(/)" if o["negated"] else "")
                for o in r["coils"]
            )
            parts.append(f"-> {o_txt}")
        if r["inline_st"]:
            parts.append(f"InlineST({len(r['inline_st'])})")
        if parts:
            lines.append("       " + "  ".join(parts))
    return "\n".join(lines) + "\n"


def _project_uses_ndjson_ld(proj: Project) -> bool:
    for name, raw in proj._iter_entries():
        if not name.lower().endswith((".xml", ".txt", ".ld", ".json")):
            continue
        txt = raw.decode("utf-8-sig", errors="ignore")
        stripped = txt.lstrip()
        if stripped.startswith(('{"CMT"', '{"CLs"')):
            return True
    return False


def op_sync_ld(
    proj: Project,
    pou_name: str,
    ld_spec: dict[str, Any] | list[dict[str, Any]],
    *,
    section: str | None = None,
    globals_tsv: Path | None = None,
    externals_tsv: Path | None = None,
    internals_tsv: Path | None = None,
    publish_value: str = DEFAULT_PUBLISH_VALUE,
) -> list[str]:
    """Replace an existing Ladder section with a compiled declarative JSON spec."""
    pou, entry_path, sec_name = _resolve_ld_section(proj, pou_name, section=section)
    all_entries = dict(proj._iter_entries())
    raw = all_entries.get(entry_path)
    if raw is None:
        raise Smc2Error(f"Ladder entry '{entry_path}' not found in archive.")
    is_ndjson = raw.decode("utf-8-sig", errors="ignore").lstrip().startswith(('{"CMT"', '{"CLs"'))

    compiled = _compile_ld_spec(ld_spec, ndjson=is_ndjson)
    if is_ndjson:
        NdjsonLadderBuilder.parse_ndjson(compiled)
        out_bytes = compiled.encode("utf-8")
        rung_count = len(compiled.splitlines())
    else:
        out_bytes = compiled.encode("utf-8-sig")
        _safe_xml_fromstring(compiled.encode("utf-8"))
        rung_count = len(ld_spec["rungs"] if isinstance(ld_spec, dict) else ld_spec)

    if entry_path in proj.added:
        proj.added[entry_path] = out_bytes
    else:
        proj.edited[entry_path] = out_bytes

    fmt = "ndjson" if is_ndjson else "xml"
    log = [f"updated LD section {sec_name} in {pou.name} ({fmt}, {rung_count} rungs)"]
    log.extend(
        _sync_pou_tsvs(
            proj,
            pou.name,
            globals_tsv=globals_tsv,
            externals_tsv=externals_tsv,
            internals_tsv=internals_tsv,
            publish_value=publish_value,
        )
    )
    return log


def op_add_ld_pou(
    proj: Project,
    pou_name: str,
    *,
    ld_spec: dict[str, Any] | list[dict[str, Any]] | None = None,
    preset: str | None = None,
    section_name: str = "Section0",
    axis_name: str = "MC_Axis000",
    globals_tsv: Path | None = None,
    externals_tsv: Path | None = None,
    internals_tsv: Path | None = None,
    task: str | None = None,
    unassign_pou: str | None = None,
    publish_value: str = DEFAULT_PUBLISH_VALUE,
) -> list[str]:
    """Create a new ``MultipartLadder`` Program POU in ``.oem`` with optional TSVs and task."""
    if not _is_valid_ident(pou_name):
        raise Smc2Error(f"Invalid POU name '{pou_name}'.")
    if (ld_spec is None) == (preset is None):
        raise Smc2Error("Specify exactly one of --ld <spec.json> or --preset <preset>.")
    if unassign_pou and not task:
        raise Smc2Error("--unassign-pou requires --task.")
    if any(p.name.lower() == pou_name.lower() for p in proj.pous()):
        raise Smc2Error(f"POU '{pou_name}' already exists in archive (use sync-ld to update it).")

    use_ndjson = _project_uses_ndjson_ld(proj)
    preset_globals: list[dict[str, str]] = []
    preset_locals: list[tuple[str, str]] = []
    if ld_spec is not None:
        compiled = _compile_ld_spec(ld_spec, ndjson=use_ndjson)
        rung_count = len(ld_spec["rungs"] if isinstance(ld_spec, dict) else ld_spec)
    else:
        assert preset is not None
        valid_presets = ("3wire", "servo", "3wire-servo", "3servo-sequence")
        if preset not in valid_presets:
            raise Smc2Error(f"Unknown preset '{preset}' (expected {', '.join(valid_presets)}).")
        lb: LadderBuilder | NdjsonLadderBuilder = NdjsonLadderBuilder() if use_ndjson else LadderBuilder()
        if preset in ("3wire", "3wire-servo"):
            _add_3wire_rungs(lb, parallel_latch=use_ndjson)
            for name, dtype, init, comment in THREE_WIRE_GLOBALS:
                preset_globals.append(
                    {"Name": name, "Data Type": dtype, "Initial Value": init, "Network Publish": "Publish Only", "Comment": comment}
                )
        if preset in ("servo", "3wire-servo"):
            _add_servo_rungs(lb, axis_name, include_3wire=(preset == "3wire-servo"))
            preset_globals.extend(_standard_hmi_global_rows())
            preset_locals.extend(SERVO_LOCAL_VARS)
        if preset == "3servo-sequence":
            _add_three_servo_sequence_rungs(lb, max_rpm=3000.0, pulses_per_rev=1_048_576.0, ramp_seconds=10.0)
            preset_globals.extend(_three_servo_sequence_global_rows())
            preset_locals.extend(_three_servo_sequence_local_vars())
        compiled = lb.to_ndjson() if isinstance(lb, NdjsonLadderBuilder) else lb.to_xml()
        rung_count = len(lb._rungs)

    oem_path, oem_raw = proj._oem_entry()
    bom = oem_raw.startswith(b"\xef\xbb\xbf")
    oem_text = oem_raw.decode("utf-8-sig")
    oem_dir = oem_path.rsplit("/", 1)[0] if "/" in oem_path else ""

    iec_span = _find_entity_span(oem_text, "Group", subtype="IecPrograms")
    if iec_span is None:
        iec_span = _find_entity_span(oem_text, "Group", subtype="IecPous")
    if iec_span is None:
        raise Smc2Error('No <Entity type="Group" subtype="IecPrograms"> found in .oem.')

    used_ids = _collect_all_guids(proj)
    now_str = datetime.now().strftime("%m/%d/%Y %H:%M:%S")
    prog_id = _fresh_uuid(used_ids)
    prog_track = _fresh_uuid(used_ids)
    dbg_id = _fresh_uuid(used_ids)
    dbg_track = _fresh_uuid(used_ids)
    var_id = _fresh_uuid(used_ids)
    var_track = _fresh_uuid(used_ids)
    var_src_id = _fresh_uuid(used_ids)
    var_src_track = _fresh_uuid(used_ids)
    body_id = _fresh_uuid(used_ids)
    body_track = _fresh_uuid(used_ids)
    body_src_id = _fresh_uuid(used_ids)
    body_src_track = _fresh_uuid(used_ids)
    pbsh_id = _fresh_uuid(used_ids)
    pbsh_track = _fresh_uuid(used_ids)

    prog_xml = (
        f'<Entity type="Program" subtype="MultipartLadder" id="{prog_id}" name="{_attr(pou_name)}" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" author="Admin" '
        f'trackingId="{prog_track}" DN="{_attr(pou_name)}">\n'
        f"  <AccessInfos />\n"
        f"  <ChildEntities>\n"
        f'    <Entity type="DebugProgramSetting" subtype="" id="{dbg_id}" '
        f'name="DebugProgramSetting0.00" version="0" dateCreated="{now_str}" '
        f'dateLastModified="{now_str}" trackingId="{dbg_track}">\n'
        f"      <AccessInfos />\n"
        f"      <ChildEntities />\n"
        f"    </Entity>\n"
        f'    <Entity type="Variables" subtype="Ladder" id="{var_id}" name="Variables" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" trackingId="{var_track}">\n'
        f"      <AccessInfos />\n"
        f"      <ChildEntities>\n"
        f'        <Entity type="SourceHolder" subtype="" id="{var_src_id}" name="Source" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" trackingId="{var_src_track}">\n'
        f"          <AccessInfos />\n"
        f"          <ChildEntities />\n"
        f"        </Entity>\n"
        f"      </ChildEntities>\n"
        f"    </Entity>\n"
        f'    <Entity type="PouBody" subtype="Ladder" id="{body_id}" name="{_attr(section_name)}" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" trackingId="{body_track}" '
        f'DN="{_attr(section_name)}">\n'
        f"      <AccessInfos />\n"
        f"      <ChildEntities>\n"
        f'        <Entity type="SourceHolder" subtype="" id="{body_src_id}" name="Source" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" trackingId="{body_src_track}">\n'
        f"          <AccessInfos />\n"
        f"          <ChildEntities />\n"
        f"        </Entity>\n"
        f'        <Entity type="PouBodySourceHolder" subtype="" id="{pbsh_id}" '
        f'name="PouBodySourceHolder" version="0" dateCreated="{now_str}" '
        f'dateLastModified="{now_str}" trackingId="{pbsh_track}">\n'
        f"          <AccessInfos />\n"
        f"          <ChildEntities />\n"
        f"        </Entity>\n"
        f"      </ChildEntities>\n"
        f"    </Entity>\n"
        f"  </ChildEntities>\n"
        f"</Entity>"
    )
    oem_text = _insert_into_child_entities(oem_text, iec_span, prog_xml)
    _store_oem(proj, oem_path, oem_text, bom)

    def _p(name: str) -> str:
        return f"{oem_dir}/{name}" if oem_dir else name

    # DebugProgramSetting XML
    dbg_xml = '<?xml version="1.0" encoding="utf-8"?>\r\n<data>\r\n  <DebugProgramSetting Flag="False" />\r\n</data>'
    proj.added[_p(f"{dbg_id}.xml")] = dbg_xml.encode("utf-8")

    # Variables XML (clone system vars if an existing local table exists)
    ltables = proj.local_tables()
    sys_elems: list[str] = []
    if ltables:
        src_lt = ltables[0]
        for v in src_lt.vars:
            if v.group == "VAR" and v.is_system:
                elem = src_lt.text[v.span[0]: v.span[1]]
                sys_elems.append(_set_attrs(elem, Id=_fresh_uuid(used_ids)))
    var_body = "\r\n".join(f"    {e}" for e in sys_elems)
    if var_body:
        var_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\r\n<data>\r\n'
            '  <VariableGroup Name="VAR" Attribute="" ViewType="DefaultGroup">\r\n'
            f"{var_body}\r\n  </VariableGroup>\r\n"
            '  <VariableGroup Name="VAR_EXTERNAL" Attribute="External" ViewType="ExternalGroup">\r\n'
            "  </VariableGroup>\r\n</data>\r\n"
        )
    else:
        var_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\r\n<data>\r\n'
            '  <VariableGroup Name="VAR" Attribute="" ViewType="DefaultGroup">\r\n'
            "  </VariableGroup>\r\n"
            '  <VariableGroup Name="VAR_EXTERNAL" Attribute="External" ViewType="ExternalGroup">\r\n'
            "  </VariableGroup>\r\n</data>\r\n"
        )
    var_bytes = var_xml.encode("utf-8")
    _safe_xml_fromstring(var_bytes)
    proj.added[_p(f"{var_id}.xml")] = var_bytes

    # Ladder body + BookmarkGroup + PouBodySourceHolder
    if use_ndjson:
        NdjsonLadderBuilder.parse_ndjson(compiled)
        proj.added[_p(f"{body_id}.xml")] = compiled.encode("utf-8")
    else:
        _safe_xml_fromstring(compiled.encode("utf-8"))
        proj.added[_p(f"{body_id}.xml")] = compiled.encode("utf-8-sig")
    proj.added[_p(f"{body_id}.BookmarkGroup")] = _BOOKMARK_GROUP_XML.encode("utf-8")
    pbsh_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<data><SectionUsingMCOrMcr>false</SectionUsingMCOrMcr>'
        f'<CxilVariableGroup POUTrackingId="{prog_track}" /></data>'
    )
    proj.added[_p(f"{pbsh_id}.xml")] = pbsh_xml.encode("utf-8")

    fmt = "ndjson" if use_ndjson else "xml"
    log = [
        f"added LD POU {pou_name} (section={section_name}, fmt={fmt}, {rung_count} rungs, vars={var_id}.xml, body={body_id}.xml)"
    ]

    if preset_globals and any(t.is_global and not t.is_slwd for t in proj.tables()):
        log.extend(_op_sync_global(proj, preset_globals, publish_value))
        if preset_locals:
            for lname, ltype in preset_locals:
                log.extend(op_add_var(proj, lname, ltype, scope="local", pou=pou_name, update=True))
    log.extend(
        _sync_pou_tsvs(
            proj,
            pou_name,
            globals_tsv=globals_tsv,
            externals_tsv=externals_tsv,
            internals_tsv=internals_tsv,
            publish_value=publish_value,
        )
    )
    if task:
        log.extend(
            op_set_task(
                proj,
                task,
                assign=[pou_name],
                unassign=[unassign_pou] if unassign_pou else None,
            )
        )
    return log


def _load_ld_spec(path: Path) -> dict[str, Any] | list[dict[str, Any]]:
    if not path.is_file():
        raise Smc2Error(f"Ladder spec file not found: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise Smc2Error(f"Invalid JSON in ladder spec '{path}': {exc}") from exc


def _import_smc2_svg():
    try:
        from tools import smc2_svg  # type: ignore[import-not-found]
    except ImportError:
        import smc2_svg  # type: ignore[import-not-found]
    return smc2_svg


def _safe_filename_stem(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("._")
    return cleaned or "unnamed"


def op_export_ld_svg(
    proj: Project,
    pou_name: str,
    *,
    section: str | None = None,
) -> tuple[str, str, str]:
    """Render a Ladder section to a standalone SVG string.

    Returns ``(pou_name, section_name, svg_text)``.
    """
    pou, entry_path, sec_name = _resolve_ld_section(proj, pou_name, section=section)
    all_entries = dict(proj._iter_entries())
    raw = all_entries.get(entry_path)
    if raw is None:
        raise Smc2Error(f"Ladder entry '{entry_path}' not found in archive.")
    txt = raw.decode("utf-8-sig", errors="ignore")
    svg_mod = _import_smc2_svg()
    svg = svg_mod.render_ladder_svg(txt, pou_name=pou.name, section_name=sec_name)
    return pou.name, sec_name, svg


def _allocate_unique_filename(stem: str, ext: str, used_lower: set[str]) -> str:
    """Allocate a case-insensitively unique filename ``<stem><ext>``."""
    candidate = f"{stem}{ext}"
    if candidate.lower() not in used_lower:
        used_lower.add(candidate.lower())
        return candidate
    suffix = 2
    while True:
        candidate = f"{stem}_{suffix}{ext}"
        if candidate.lower() not in used_lower:
            used_lower.add(candidate.lower())
            return candidate
        suffix += 1


def op_export_code(
    proj: Project,
    out_dir: Path,
    *,
    st_ext: str = ".st",
    force: bool = False,
) -> dict[str, Any]:
    """Export all ST POUs (as text) and Ladder sections (as SVG) to ``out_dir``."""
    ext = st_ext if st_ext.startswith(".") else f".{st_ext}"
    all_entries = dict(proj._iter_entries())
    svg_mod = _import_smc2_svg()

    st_files: list[dict[str, str]] = []
    ld_files: list[dict[str, str]] = []
    planned_writes: list[tuple[Path, str]] = []
    used_names: set[str] = {"index.md"}
    pous = proj.pous()

    for pou in pous:
        ptype = _pou_short_type(pou.subtype)
        pou_stem = _safe_filename_stem(pou.name)
        if ptype == "ST":
            _p, body = op_export_st(proj, pou.name)
            fname = _allocate_unique_filename(pou_stem, ext, used_names)
            planned_writes.append((out_dir / fname, body))
            st_files.append({"pou": pou.name, "file": fname, "tasks": ", ".join(pou.tasks) or "unassigned"})
        elif ptype == "LD":
            for entry_path, _sub, sec_name in pou.body_entries:
                raw = all_entries.get(entry_path)
                if raw is None:
                    continue
                txt = raw.decode("utf-8-sig", errors="ignore")
                display_sec = sec_name or "Section0"
                svg = svg_mod.render_ladder_svg(txt, pou_name=pou.name, section_name=display_sec)
                sec_stem = _safe_filename_stem(display_sec)
                fname = _allocate_unique_filename(f"{pou_stem}__{sec_stem}", ".svg", used_names)
                planned_writes.append((out_dir / fname, svg))
                ld_files.append(
                    {
                        "pou": pou.name,
                        "section": display_sec,
                        "file": fname,
                        "tasks": ", ".join(pou.tasks) or "unassigned",
                    }
                )

    index_lines = [
        f"# {proj.path.name} — Exported Code",
        "",
        f"- **ST POUs:** {len(st_files)}",
        f"- **Ladder Sections:** {len(ld_files)}",
        "",
    ]
    if st_files:
        index_lines.append("## Structured Text (ST)")
        index_lines.append("")
        for item in st_files:
            index_lines.append(f"- [`{item['pou']}`]({item['file']}) *(Tasks: {item['tasks']})*")
        index_lines.append("")
    if ld_files:
        index_lines.append("## Ladder Diagrams (LD)")
        index_lines.append("")
        for item in ld_files:
            index_lines.append(f"### {item['pou']} — {item['section']} *(Tasks: {item['tasks']})*")
            index_lines.append("")
            index_lines.append(f"![{item['pou']} {item['section']}]({item['file']})")
            index_lines.append("")

    planned_writes.append((out_dir / "index.md", "\n".join(index_lines)))

    # Pre-flight all target paths before writing anything to avoid partial writes
    if not force:
        collisions = [target for target, _ in planned_writes if target.exists()]
        if collisions:
            raise Smc2Error(f"{collisions[0]} already exists; pass --force to overwrite it.")

    out_dir.mkdir(parents=True, exist_ok=True)
    for target, content in planned_writes:
        target.write_text(content, encoding="utf-8", newline="\n")

    return {
        "out_dir": str(out_dir),
        "st_files": st_files,
        "ld_files": ld_files,
        "index": "index.md",
    }


def _cmd_export_ld(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    if args.format == "svg":
        pou_name, sec_name, rendered = op_export_ld_svg(proj, args.pou_name, section=args.section)
    else:
        data = op_export_ld(proj, args.pou_name, section=args.section)
        pou_name, sec_name = data["pou"], data["section"]
        rendered = json.dumps(data, indent=2) + "\n" if args.format == "json" else _format_ld_export_text(data)
    if args.output:
        out = Path(args.output)
        if out.exists() and not args.force:
            raise Smc2Error(f"{out} already exists; pass --force to overwrite it.")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(rendered, encoding="utf-8", newline="\n")
        print(f"Exported LD section '{sec_name}' of '{pou_name}' to {out}")
    else:
        print(rendered, end="")
    return 0


def _cmd_export_code(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    result = op_export_code(proj, Path(args.output), st_ext=args.st_ext, force=args.force)
    print(
        f"Exported {len(result['st_files'])} ST POU(s) and {len(result['ld_files'])} LD section(s) "
        f"to {result['out_dir']} (index: {result['index']})"
    )
    return 0


def _cmd_sync_ld(args: argparse.Namespace) -> int:
    spec = _load_ld_spec(Path(args.ld))
    proj = Project(Path(args.project))
    log = op_sync_ld(
        proj,
        args.pou,
        spec,
        section=args.section,
        globals_tsv=Path(args.globals_tsv) if args.globals_tsv else None,
        externals_tsv=Path(args.externals_tsv) if args.externals_tsv else None,
        internals_tsv=Path(args.internals_tsv) if args.internals_tsv else None,
        publish_value=args.publish_value,
    )
    return _finish(proj, args, log)


def _cmd_add_ld_pou(args: argparse.Namespace) -> int:
    spec = _load_ld_spec(Path(args.ld)) if args.ld else None
    proj = Project(Path(args.project))
    log = op_add_ld_pou(
        proj,
        args.pou,
        ld_spec=spec,
        preset=args.preset,
        section_name=args.section,
        axis_name=args.axis,
        globals_tsv=Path(args.globals_tsv) if args.globals_tsv else None,
        externals_tsv=Path(args.externals_tsv) if args.externals_tsv else None,
        internals_tsv=Path(args.internals_tsv) if args.internals_tsv else None,
        task=args.task,
        unassign_pou=args.unassign_pou,
        publish_value=args.publish_value,
    )
    return _finish(proj, args, log)


def _cmd_sync_st(args: argparse.Namespace) -> int:
    st_path = Path(args.st)
    if not st_path.is_file():
        raise Smc2Error(f"ST file not found: {st_path}")
    st_source = st_path.read_text(encoding="utf-8-sig")
    proj = Project(Path(args.project))
    log = op_sync_st(
        proj,
        args.pou,
        st_source,
        globals_tsv=Path(args.globals_tsv) if args.globals_tsv else None,
        externals_tsv=Path(args.externals_tsv) if args.externals_tsv else None,
        internals_tsv=Path(args.internals_tsv) if args.internals_tsv else None,
        publish_value=args.publish_value,
    )
    return _finish(proj, args, log)


def _cmd_publish(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    return _finish(proj, args, op_publish(proj, args.names, args.publish_value))


def _cmd_unpublish(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    return _finish(proj, args, op_unpublish(proj, args.names))


def _cmd_sync(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    rows = read_tsv(Path(args.tsv))
    return _finish(proj, args, op_sync(proj, rows, args.publish_value, scope=args.scope, pou=args.pou))


def _cmd_fix_section0(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    return _finish(proj, args, op_fix_section0(proj))


def _cmd_build_ladder(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    log = op_build_ladder(
        proj,
        template=args.template,
        publish_value=args.publish_value,
        axis_name=args.axis,
        backend=args.backend,
        parallel_latch=args.parallel_latch,
        max_rpm=args.max_rpm,
        pulses_per_rev=args.pulses_per_rev,
        ramp_seconds=args.ramp_seconds,
    )
    rc = _finish(proj, args, log)
    if rc == 0 and not args.dry_run:
        root_dir = Path(__file__).resolve().parent.parent
        src_dir = root_dir / "src"
        if str(src_dir) not in sys.path:
            sys.path.insert(0, str(src_dir))
        from smc2_reader import read_smc2

        out = Path(args.output)
        summary = read_smc2(out)
        print(
            f"Validated with read_smc2(): {summary.global_var_count} globals "
            f"({len(summary.published_global_names)} published), "
            f"{len(summary.axes)} axes, {len(summary.drives)} drives, "
            f"profile={summary.recommended_profile!r}."
        )
    return rc


def _cmd_verify(args: argparse.Namespace) -> int:
    problems = verify_archive(Path(args.project))
    if args.other:
        a, b = Project(Path(args.project)), Project(Path(args.other))
        for line in diff_archives(a, b):
            print(line)
    for p in problems:
        print("PROBLEM: " + p)
    print("OK" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


def _cmd_catalog(args: argparse.Namespace) -> int:
    catalog = catalog_smc2_directory(Path(args.directory))
    entries = [entry for entry in catalog if not args.latest_only or entry["latest"]]
    if args.json:
        payload = []
        for entry in entries:
            item = {
                "base": entry["base"],
                "file": entry["path"].name,
                "version": entry["version"],
                "latest": entry["latest"],
            }
            if args.verify:
                problems = verify_archive(entry["path"])
                item["archive"] = "OK" if not problems else "ERROR"
            if args.audit:
                try:
                    rows = audit_project(entry["path"], profile="auto")
                    item["audit"] = "PASS" if not any(row["status"] == "FAIL" for row in rows) else "FAIL"
                    item["audit_warnings"] = sum(row["status"] == "WARN" for row in rows)
                except (Smc2Error, zipfile.BadZipFile):
                    item["audit"] = "ERROR"
            payload.append(item)
        print(json.dumps(payload, indent=2))
        return 0

    for entry in entries:
        marker = "  LATEST CANDIDATE" if entry["latest"] else ""
        version = entry["version"] or "unversioned"
        status = ""
        if args.verify:
            problems = verify_archive(entry["path"])
            status = "  archive=OK" if not problems else "  archive=ERROR"
        if args.audit:
            try:
                rows = audit_project(entry["path"], profile="auto")
                failed = any(row["status"] == "FAIL" for row in rows)
                warnings = sum(row["status"] == "WARN" for row in rows)
                status += "  audit=" + ("FAIL" if failed else ("WARN" if warnings else "PASS"))
            except (Smc2Error, zipfile.BadZipFile):
                status += "  audit=ERROR"
        print(f"{entry['path'].name}  |  {entry['base']}  |  {version}{marker}{status}")

    if catalog:
        print("\nHighest version/edit number is used only as a preference for the next Sysmac Studio test.")
        print("It is not proof that the project builds, compiles, or transfers to a PLC.")
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    rows = audit_project(Path(args.project), motor_model=args.motor, profile=args.profile)
    has_fail = False
    for r in rows:
        print(f"[{r['status']}] {r['check']}: {r['detail']}")
        if r["status"] == "FAIL":
            has_fail = True
    return 1 if has_fail else 0


def _cmd_gen_multiaxis(args: argparse.Namespace) -> int:
    tsv_text = generate_multiaxis_tsv(
        num_axes=int(args.axes),
        profile=args.profile,
        include_sdo=not args.no_sdo,
    )
    if args.output:
        out_path = Path(args.output)
        if out_path.exists() and not args.force:
            raise Smc2Error(f"Output already exists: {out_path} (pass --force to overwrite)")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(tsv_text, encoding="utf-8")
        print(f"Wrote multi-axis Sysmac TSV ({args.axes} axes) to {out_path}")
    else:
        print(tsv_text, end="")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add_edit_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("-o", "--output", help="new .smc2 to write (required unless --dry-run)")
        p.add_argument("--force", action="store_true", help="overwrite the output file if it exists")
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--publish-value", default=DEFAULT_PUBLISH_VALUE,
                       help=f"XML value for 'Publish Only' (default {DEFAULT_PUBLISH_VALUE})")

    p = sub.add_parser("info")
    p.add_argument("project")
    p.set_defaults(fn=_cmd_info)

    p = sub.add_parser("list")
    p.add_argument("project")
    p.add_argument("--scope", choices=["global", "local"])
    p.add_argument("--pou", default=None, help="filter local variables to a specific Program (from .oem)")
    p.add_argument("--published", action="store_true")
    p.add_argument("--all", action="store_true", help="include system variables")
    p.set_defaults(fn=_cmd_list)

    p = sub.add_parser("publish")
    p.add_argument("project")
    p.add_argument("names", nargs="+")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_publish)

    p = sub.add_parser("unpublish")
    p.add_argument("project")
    p.add_argument("names", nargs="+")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_unpublish)

    p = sub.add_parser("add-var")
    p.add_argument("project")
    p.add_argument("name")
    p.add_argument("dtype")
    p.add_argument("--scope", choices=["global", "external", "local"], default="global")
    p.add_argument("--pou", default=None, help="target Program name (resolved from .oem)")
    p.add_argument("--initial", default="", help="initial value")
    p.add_argument("--comment", default="", help="variable comment")
    p.add_argument("--publish", action="store_true", help="publish global variable (global scope only)")
    p.add_argument("--update", action="store_true", help="update existing variable if present")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_add_var)

    p = sub.add_parser("remove-var")
    p.add_argument("project")
    p.add_argument("names", nargs="+")
    p.add_argument("--scope", choices=["global", "external", "local"], default="global")
    p.add_argument("--pou", default=None, help="target Program name (resolved from .oem)")
    p.add_argument("--allow-referenced", action="store_true", help="allow removing variables referenced in LD/ST")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_remove_var)

    p = sub.add_parser("sync")
    p.add_argument("project")
    p.add_argument("--tsv", required=True)
    p.add_argument(
        "--scope",
        choices=["global", "external", "all"],
        default="global",
        help="sync target: global (default), external (POU VAR_EXTERNAL), or all",
    )
    p.add_argument("--pou", default=None, help="target Program name for external/all sync (from .oem)")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_sync)

    p = sub.add_parser("verify")
    p.add_argument("project")
    p.add_argument("other", nargs="?")
    p.set_defaults(fn=_cmd_verify)

    p = sub.add_parser("catalog")
    p.add_argument("directory", nargs="?", default="SMC2 samples",
                   help="directory containing .smc2 samples (default: SMC2 samples)")
    p.add_argument("--latest-only", action="store_true", help="show only the highest version/edit in each family")
    p.add_argument("--verify", action="store_true", help="run offline ZIP/XML archive verification")
    p.add_argument("--audit", action="store_true", help="run the offline pre-transfer audit for each candidate")
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    p.set_defaults(fn=_cmd_catalog)

    p = sub.add_parser("audit")
    p.add_argument("project")
    p.add_argument("--motor", default="R88M-K20030H-BS2")
    p.add_argument(
        "--profile",
        choices=["auto", "Standard (HMI_*)", "Test Ladder (Section0)", "3-Servo Sequence"],
        default="auto",
        help="SoftHMI tag profile to audit against (default: auto)",
    )
    p.set_defaults(fn=_cmd_audit)

    p = sub.add_parser("fix-section0")
    p.add_argument("project")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_fix_section0)

    p = sub.add_parser("build-ladder")
    p.add_argument("project", help="baseline .smc2 archive (e.g. pruebaplc.smc2)")
    p.add_argument(
        "--template",
        choices=["3wire", "servo", "3wire-servo", "3servo-sequence"],
        default="3wire-servo",
        help="pure-ladder template to generate (default: 3wire-servo)",
    )
    p.add_argument("--axis", default="MC_Axis000", help="target axis name (default: MC_Axis000)")
    p.add_argument("--max-rpm", type=float, default=3000.0, help="three-servo maximum speed in RPM")
    p.add_argument(
        "--pulses-per-rev",
        type=float,
        default=1_048_576.0,
        help="axis pulses per revolution for 3servo-sequence (default 1048576)",
    )
    p.add_argument(
        "--ramp-seconds",
        type=float,
        default=10.0,
        help="seconds from zero to max RPM; also used for controlled stop/reversal ramps",
    )
    p.add_argument(
        "--backend",
        choices=["auto", "xml", "ndjson"],
        default="auto",
        help="ladder serialization backend: auto (default), xml (v1.30), or ndjson (v1.40+)",
    )
    p.add_argument(
        "--parallel-latch",
        action="store_true",
        help="use parallel OR seal-in branch instead of Set/Reset coils (recommended with --backend ndjson)",
    )
    add_edit_args(p)
    p.set_defaults(fn=_cmd_build_ladder)

    p = sub.add_parser("list-axes")
    p.add_argument("project")
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    p.set_defaults(fn=_cmd_list_axes)

    p = sub.add_parser("set-axis")
    p.add_argument("project")
    p.add_argument("axis_name")
    p.add_argument("--unit", choices=list(_AXIS_UNIT_NAME_TO_ENUM), default=None)
    p.add_argument("--pulses-per-rev", default=None, help="NexAxisUnitsNumerator")
    p.add_argument("--travel-per-rev", default=None, help="NexAxisUnitsDenominator")
    p.add_argument("--max-vel", default=None, help="NexAxisMaxVelocity")
    p.add_argument("--max-jog-vel", default=None, help="NexAxisMaxJogVelocity")
    p.add_argument("--max-accel", default=None, help="NexAxisMaxAcceleration")
    p.add_argument("--max-decel", default=None, help="NexAxisMaxDeceleration")
    p.add_argument("--max-torque-pos", default=None, help="NexAxisMaxPositiveTorqueLimit")
    p.add_argument("--max-torque-neg", default=None, help="NexAxisMaxNegativeTorqueLimit")
    p.add_argument(
        "--soft-limit-mode",
        default=None,
        help="invalid, cmd-decel, cmd-imm, fb-decel, fb-imm, or raw Sysmac enum",
    )
    p.add_argument("--soft-limit-pos", default=None, help="NexAxisPositiveSoftwareLimit")
    p.add_argument("--soft-limit-neg", default=None, help="NexAxisNegativeSoftwareLimit")
    p.add_argument("--homing-mode", default=None, help="NexAxisHomingMode")
    p.add_argument("--homing-vel", default=None, help="NexAxisHomingVelocity")
    p.add_argument("--count-mode", choices=list(_AXIS_COUNT_MODE_NAME_TO_ENUM), default=None)
    p.add_argument("--axis-type", choices=list(_AXIS_TYPE_NAME_TO_ENUM), default=None)
    p.add_argument("--use-axis", choices=list(_AXIS_USE_NAME_TO_ENUM), default=None)
    add_edit_args(p)
    p.set_defaults(fn=_cmd_set_axis)

    p = sub.add_parser("add-axis")
    p.add_argument("project")
    p.add_argument("axis_name")
    p.add_argument("--axis-number", type=int, default=None, help="axis number 0..63 (default: lowest unused)")
    p.add_argument("--from-axis", default=None, help="existing axis name to clone (default: first axis)")
    p.add_argument(
        "--axis-type",
        choices=["virtual-servo", "virtual-encoder", "servo", "encoder"],
        default="virtual-servo",
    )
    p.add_argument("--output-device", default=None, help="EtherCAT slave device UUID (required for physical servo/encoder)")
    p.add_argument("--unit", choices=list(_AXIS_UNIT_NAME_TO_ENUM), default=None)
    p.add_argument("--pulses-per-rev", default=None, help="NexAxisUnitsNumerator")
    p.add_argument("--travel-per-rev", default=None, help="NexAxisUnitsDenominator")
    p.add_argument("--max-vel", default=None, help="NexAxisMaxVelocity")
    p.add_argument("--max-jog-vel", default=None, help="NexAxisMaxJogVelocity")
    p.add_argument(
        "--soft-limit-mode",
        default=None,
        help="invalid, cmd-decel, cmd-imm, fb-decel, fb-imm, or raw Sysmac enum",
    )
    p.add_argument("--soft-limit-pos", default=None, help="NexAxisPositiveSoftwareLimit")
    p.add_argument("--soft-limit-neg", default=None, help="NexAxisNegativeSoftwareLimit")
    p.add_argument("--homing-mode", default=None, help="NexAxisHomingMode")
    p.add_argument("--count-mode", choices=list(_AXIS_COUNT_MODE_NAME_TO_ENUM), default=None)
    add_edit_args(p)
    p.set_defaults(fn=_cmd_add_axis)

    p = sub.add_parser("list-pous")
    p.add_argument("project")
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    p.set_defaults(fn=_cmd_list_pous)

    p = sub.add_parser("export-st")
    p.add_argument("project")
    p.add_argument("--pou", required=True, help="target ST Program name (resolved from .oem)")
    p.add_argument("-o", "--output", help="write ST source to file (default: stdout)")
    p.add_argument("--force", action="store_true", help="overwrite output file if it exists")
    p.set_defaults(fn=_cmd_export_st)

    p = sub.add_parser("add-st-pou")
    p.add_argument("project")
    p.add_argument("--pou", required=True, help="new ST Program POU name")
    p.add_argument("--st", required=True, help="path to UTF-8 .st source file")
    p.add_argument("--globals-tsv", default=None, help="optional TSV to sync into VAR_GLOBAL")
    p.add_argument("--externals-tsv", default=None, help="optional TSV to sync into POU VAR_EXTERNAL")
    p.add_argument("--internals-tsv", default=None, help="optional TSV to sync into POU local VAR")
    p.add_argument("--task", default=None, help="optional NexTask name to assign the new POU to")
    p.add_argument("--unassign-pou", default=None, help="optional existing POU to unassign from --task")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_add_st_pou)

    p = sub.add_parser("set-task")
    p.add_argument("project")
    p.add_argument("--task", required=True, help="target NexTask name in .oem")
    p.add_argument("--assign", nargs="+", default=None, help="POU name(s) to assign to the task")
    p.add_argument("--unassign", nargs="+", default=None, help="POU name(s) to unassign from the task")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_set_task)

    p = sub.add_parser("export-ld")
    p.add_argument("project")
    p.add_argument("pou_name")
    p.add_argument("--section", default=None, help="Ladder section name (required if >1 section)")
    p.add_argument("--format", choices=["text", "json", "svg"], default="text")
    p.add_argument("-o", "--output", default=None, help="write exported output to file (default: stdout)")
    p.add_argument("--force", action="store_true", help="overwrite output file if it exists")
    p.set_defaults(fn=_cmd_export_ld)

    p = sub.add_parser("export-code")
    p.add_argument("project")
    p.add_argument("-o", "--output", required=True, help="output directory for exported ST and LD SVG files")
    p.add_argument(
        "--st-ext",
        choices=[".st", ".txt"],
        default=".st",
        help="file extension for exported ST POUs (default: .st)",
    )
    p.add_argument("--force", action="store_true", help="overwrite existing files in output directory")
    p.set_defaults(fn=_cmd_export_code)

    p = sub.add_parser("sync-ld")
    p.add_argument("project")
    p.add_argument("--pou", required=True, help="target LD Program name (resolved from .oem)")
    p.add_argument("--ld", required=True, help="path to declarative JSON Ladder rung spec")
    p.add_argument("--section", default=None, help="Ladder section name (required if >1 section)")
    p.add_argument("--globals-tsv", default=None, help="optional TSV to sync into VAR_GLOBAL")
    p.add_argument("--externals-tsv", default=None, help="optional TSV to sync into POU VAR_EXTERNAL")
    p.add_argument("--internals-tsv", default=None, help="optional TSV to sync into POU local VAR")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_sync_ld)

    p = sub.add_parser("add-ld-pou")
    p.add_argument("project")
    p.add_argument("--pou", required=True, help="new MultipartLadder Program POU name")
    ld_src = p.add_mutually_exclusive_group(required=True)
    ld_src.add_argument("--ld", default=None, help="path to declarative JSON Ladder rung spec")
    ld_src.add_argument(
        "--preset",
        choices=["3wire", "servo", "3wire-servo", "3servo-sequence"],
        default=None,
        help="built-in pure-ladder preset",
    )
    p.add_argument("--section", default="Section0", help="Ladder section name (default: Section0)")
    p.add_argument("--axis", default="MC_Axis000", help="target axis name for presets (default: MC_Axis000)")
    p.add_argument("--globals-tsv", default=None, help="optional TSV to sync into VAR_GLOBAL")
    p.add_argument("--externals-tsv", default=None, help="optional TSV to sync into POU VAR_EXTERNAL")
    p.add_argument("--internals-tsv", default=None, help="optional TSV to sync into POU local VAR")
    p.add_argument("--task", default=None, help="optional NexTask name to assign the new POU to")
    p.add_argument("--unassign-pou", default=None, help="optional existing POU to unassign from --task")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_add_ld_pou)

    p = sub.add_parser("sync-st")
    p.add_argument("project")
    p.add_argument("--pou", required=True, help="target ST Program name (resolved from .oem)")
    p.add_argument("--st", required=True, help="path to UTF-8 .st source file")
    p.add_argument("--globals-tsv", default=None, help="optional TSV to sync into VAR_GLOBAL")
    p.add_argument("--externals-tsv", default=None, help="optional TSV to sync into POU VAR_EXTERNAL")
    p.add_argument("--internals-tsv", default=None, help="optional TSV to sync into POU local VAR")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_sync_st)

    p = sub.add_parser("gen-multiaxis")
    p.add_argument("--axes", type=int, default=3, help="Number of servo axes (default: 3)")
    p.add_argument(
        "--profile",
        choices=["Standard (HMI_*)", "Test Ladder (Section0)"],
        default="Standard (HMI_*)",
    )
    p.add_argument("--no-sdo", action="store_true", help="Omit shared HMI_SDO_* mailbox tags")
    p.add_argument("-o", "--output", help="Write TSV to file (default: stdout)")
    p.add_argument("--force", action="store_true", help="Overwrite existing output file")
    p.set_defaults(fn=_cmd_gen_multiaxis)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if (
        getattr(args, "output", None) is None
        and args.cmd in (
            "publish",
            "unpublish",
            "sync",
            "fix-section0",
            "build-ladder",
            "add-var",
            "remove-var",
            "sync-st",
            "add-st-pou",
            "set-task",
            "set-axis",
            "add-axis",
            "sync-ld",
            "add-ld-pou",
        )
        and not args.dry_run
    ):
        print("error: -o/--output is required (the source file is never modified)", file=sys.stderr)
        return 2
    try:
        return args.fn(args)
    except Smc2Error as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
