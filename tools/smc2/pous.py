"""ST/LD POU export, sync, task assignment, SVG export, and ``.oem`` helpers."""

from __future__ import annotations

import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    import defusedxml.ElementTree as ET
except ImportError:
    import xml.etree.ElementTree as ET  # noqa: S405

from .ld_builders import _xml_text
from .models import (
    ATTR_RE,
    DEFAULT_PUBLISH_VALUE,
    PouInfo,
    Project,
    Smc2Error,
    _safe_xml_fromstring,
)
from .vars import (
    _attr,
    _collect_existing_ids,
    _fresh_uuid,
    _is_valid_ident,
    _op_sync_global,
    _read_local_tsv,
    _set_attrs,
    op_add_var,
    read_tsv,
)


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
    from .ld_ops import _resolve_ld_section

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
            _export_st_fn = op_export_st
            for _mod_name in ("tools.smc2_tool", "smc2_tool"):
                _cand = getattr(sys.modules.get(_mod_name), "op_export_st", None)
                if _cand is not None and _cand is not op_export_st:
                    _export_st_fn = _cand
                    break
            _p, body = _export_st_fn(proj, pou.name)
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
