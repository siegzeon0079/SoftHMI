"""Variable table XML/SLWD helpers, TSV reading, publish/unpublish/sync, and add/remove var ops."""

from __future__ import annotations

import html
import re
import uuid
from pathlib import Path
from typing import Any

try:
    import defusedxml.ElementTree as ET
except ImportError:
    import xml.etree.ElementTree as ET  # noqa: S405

from .ld_builders import NdjsonLadderBuilder
from .models import (
    DEFAULT_PUBLISH_VALUE,
    ELEMENTARY_TYPES,
    Project,
    Smc2Error,
    Var,
    VarTable,
    _parse_vars,
    _safe_xml_fromstring,
)
from .slwd import (
    is_slwd_text,
    parse_slwd_variables,
    patch_slwd_variables,
    remove_slwd_variables,
)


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
