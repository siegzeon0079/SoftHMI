"""Offline inspector / variable editor for Sysmac Studio ``.smc2`` project files.

An ``.smc2`` file is a ZIP archive of XML (plus some binary) entries. This tool only
touches the *variable tables* and is deliberately conservative:

* The source project is never modified. Every editing command writes a NEW file
  (``-o``) and refuses to overwrite anything unless ``--force`` is given.
* Every archive entry that is not edited is copied byte-for-byte.
* Edited XML is patched textually (no re-serialisation), so formatting, BOM and
  Sysmac's unusual ``\\r\\r\\n`` line endings are preserved, then re-parsed to be sure it is
  still well-formed.
* The ladder / ST program bodies are NOT edited. Rung rewiring must still be done in
  Sysmac Studio (see ``sysmac_plc/Section0_Ladder_Guide.md``).

Commands::

    python tools/smc2_tool.py info    project.smc2
    python tools/smc2_tool.py list    project.smc2 [--scope global|local] [--published]
    python tools/smc2_tool.py publish project.smc2 -o out.smc2 NAME [NAME ...]
    python tools/smc2_tool.py sync    project.smc2 -o out.smc2 --tsv sysmac_plc/TestLadder_GlobalVariables.tsv
    python tools/smc2_tool.py verify  project.smc2 [other.smc2]

``sync`` makes every variable in the TSV a published global: existing globals are
re-published, POU-local variables of elementary type are *promoted* (moved to the globals; the POU
keeps a ``VAR_EXTERNAL`` reference so the ladder still resolves the name), and missing ones are created.

IMPORTANT: always open the output in Sysmac Studio, run Build (F7), and keep the original.
``PublicationOnly`` is confirmed against Sysmac Studio v1.30 (and can still be overridden
with ``--publish-value``).
"""

from __future__ import annotations

import argparse
import html
import re
import sys
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path

from xml.etree.ElementTree import Element as XmlElement  # noqa: S405

try:
    import defusedxml.ElementTree as ET
except ImportError:
    import xml.etree.ElementTree as ET  # noqa: S405


def _safe_xml_fromstring(data: bytes | str) -> XmlElement:
    """Parse XML bytes/text safely, rejecting DOCTYPE/ENTITY declarations."""
    text = data.decode("utf-8-sig", errors="ignore") if isinstance(data, bytes) else data
    if re.search(r"<!\s*(DOCTYPE|ENTITY)\b", text, re.IGNORECASE):
        raise ET.ParseError("XML DOCTYPE/ENTITY declarations are not permitted")
    return ET.fromstring(data)  # noqa: S314

ELEMENTARY_TYPES = {
    "BOOL", "BYTE", "WORD", "DWORD", "LWORD", "SINT", "INT", "DINT", "LINT",
    "USINT", "UINT", "UDINT", "ULINT", "REAL", "LREAL", "TIME",
}
DEFAULT_PUBLISH_VALUE = "PublicationOnly"
PUBLISH_TEXT_TO_XML = {"publish only": DEFAULT_PUBLISH_VALUE, "do not publish": "NoPublication"}

VAR_RE = re.compile(r"<Variable\b[^>]*?/>")
GROUP_RE = re.compile(r'<VariableGroup\b[^>]*\bName="([^"]*)"')
ATTR_RE = re.compile(r'([A-Za-z_]\w*)="([^"]*)"')


class Smc2Error(Exception):
    """Raised for any user-facing problem (bad input, unsafe operation)."""


MAX_SMC2_XML_ENTRY_BYTES: int = 25 * 1024 * 1024
MAX_SMC2_TOTAL_BYTES: int = 100 * 1024 * 1024


def _read_zip_member_bounded(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    max_entry_bytes: int = MAX_SMC2_XML_ENTRY_BYTES,
    remaining_total_bytes: int = MAX_SMC2_TOTAL_BYTES,
) -> bytes:
    """Read a ZIP member while enforcing per-entry and cumulative uncompressed byte caps."""
    if info.file_size > max_entry_bytes:
        raise Smc2Error(
            f"Archive member '{info.filename}' exceeds {max_entry_bytes // (1024 * 1024)} MB limit "
            f"({info.file_size} bytes)."
        )
    if info.file_size > remaining_total_bytes:
        raise Smc2Error(
            f"Archive uncompressed total exceeds {MAX_SMC2_TOTAL_BYTES // (1024 * 1024)} MB limit."
        )
    chunks: list[bytes] = []
    read_bytes = 0
    limit = min(max_entry_bytes, remaining_total_bytes)
    with zf.open(info, "r") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            read_bytes += len(chunk)
            if read_bytes > max_entry_bytes:
                raise Smc2Error(
                    f"Archive member '{info.filename}' exceeds {max_entry_bytes // (1024 * 1024)} MB limit."
                )
            if read_bytes > limit:
                raise Smc2Error(
                    f"Archive uncompressed total exceeds {MAX_SMC2_TOTAL_BYTES // (1024 * 1024)} MB limit."
                )
            chunks.append(chunk)
    return b"".join(chunks)


@dataclass
class Var:
    name: str
    data_type: str
    publication: str
    group: str
    initial: str
    comment: str
    is_system: bool
    span: tuple[int, int]
    attrs: dict[str, str]


@dataclass
class VarTable:
    entry: str          # zip entry name
    group: str          # VAR_GLOBAL / VAR (program local) ...
    is_global: bool
    text: str
    bom: bool
    vars: list[Var]


def _parse_vars(text: str) -> list[Var]:
    out: list[Var] = []
    for m in VAR_RE.finditer(text):
        attrs = {k: html.unescape(v) for k, v in ATTR_RE.findall(m.group(0))}
        out.append(
            Var(
                name=attrs.get("Name", ""),
                data_type=attrs.get("DataTypeName", ""),
                publication=attrs.get("NetworkPublication", ""),
                group=attrs.get("Group", ""),
                initial=attrs.get("InitialValue", ""),
                comment=attrs.get("Comment", ""),
                is_system=attrs.get("IsControllerVariable", "false") == "true" or attrs.get("Name", "").startswith("_"),
                span=m.span(),
                attrs=attrs,
            )
        )
    return out


class Project:
    """In-memory view of an .smc2 archive."""

    def __init__(self, path: Path) -> None:
        if not path.is_file():
            raise Smc2Error(f"File not found: {path}")
        self.path = path
        try:
            with zipfile.ZipFile(path) as zf:
                self.infos = zf.infolist()
                self.data = {}
                total_bytes = 0
                for i in self.infos:
                    if i.filename.lower().endswith(".xml"):
                        raw = _read_zip_member_bounded(
                            zf,
                            i,
                            max_entry_bytes=MAX_SMC2_XML_ENTRY_BYTES,
                            remaining_total_bytes=MAX_SMC2_TOTAL_BYTES - total_bytes,
                        )
                    else:
                        raw = _read_zip_member_bounded(
                            zf,
                            i,
                            max_entry_bytes=MAX_SMC2_TOTAL_BYTES,
                            remaining_total_bytes=MAX_SMC2_TOTAL_BYTES - total_bytes,
                        )
                    total_bytes += len(raw)
                    self.data[i.filename] = raw
        except zipfile.BadZipFile as exc:
            raise Smc2Error(f"{path} is not a valid .smc2 (zip) archive: {exc}") from exc
        self.edited: dict[str, bytes] = {}

    # -- variable tables -------------------------------------------------
    def tables(self) -> list[VarTable]:
        tables: list[VarTable] = []
        for info in self.infos:
            name = info.filename
            if not name.lower().endswith(".xml"):
                continue
            raw = self.edited.get(name, self.data[name])
            bom = raw.startswith(b"\xef\xbb\xbf")
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                continue
            m = GROUP_RE.search(text)
            if not m or "<VariableGroup" not in text[:2000]:
                continue
            group = m.group(1)
            if group not in ("VAR_GLOBAL", "VAR"):
                continue
            tables.append(VarTable(name, group, group == "VAR_GLOBAL", text, bom, _parse_vars(text)))
        return tables

    def global_table(self) -> VarTable:
        found = [t for t in self.tables() if t.is_global]
        if len(found) != 1:
            raise Smc2Error(f"Expected exactly one global variable table, found {len(found)}.")
        return found[0]

    def local_tables(self) -> list[VarTable]:
        return [t for t in self.tables() if not t.is_global]

    def _store(self, table: VarTable, text: str) -> None:
        try:
            _safe_xml_fromstring(text.encode("utf-8"))
        except ET.ParseError as exc:
            raise Smc2Error(f"Refusing to write malformed XML for {table.entry}: {exc}") from exc
        self.edited[table.entry] = (b"\xef\xbb\xbf" if table.bom else b"") + text.encode("utf-8")

    def save(self, out: Path, force: bool = False) -> None:
        if out.resolve() == self.path.resolve():
            raise Smc2Error("Output path must differ from the input file (the source is never modified).")
        if out.exists() and not force:
            raise Smc2Error(f"{out} already exists; pass --force to overwrite it.")
        if out.suffix.lower() != ".smc2":
            raise Smc2Error("Output file must end with .smc2")
        tmp = out.with_suffix(".smc2.tmp")
        with zipfile.ZipFile(tmp, "w") as zf:
            for info in self.infos:
                zi = zipfile.ZipInfo(info.filename, info.date_time)
                zi.compress_type = info.compress_type
                zi.external_attr = info.external_attr
                zi.create_system = info.create_system
                zf.writestr(zi, self.edited.get(info.filename, self.data[info.filename]))
        problems = verify_archive(tmp)
        if problems:
            tmp.unlink(missing_ok=True)
            raise Smc2Error("Output failed verification:\n  " + "\n  ".join(problems))
        tmp.replace(out)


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
def op_publish(proj: Project, names: list[str], publish_value: str) -> list[str]:
    table = proj.global_table()
    text = table.text
    log: list[str] = []
    wanted = {n.lower() for n in names}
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


def op_sync(proj: Project, rows: list[dict[str, str]], publish_value: str) -> list[str]:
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
# verification
# ---------------------------------------------------------------------------
def verify_archive(path: Path) -> list[str]:
    problems: list[str] = []
    try:
        with zipfile.ZipFile(path) as zf:
            bad = zf.testzip()
            if bad:
                problems.append(f"corrupt entry: {bad}")
            total_xml_bytes = 0
            for info in zf.infolist():
                if info.filename.lower().endswith(".xml"):
                    try:
                        raw = _read_zip_member_bounded(
                            zf,
                            info,
                            max_entry_bytes=MAX_SMC2_XML_ENTRY_BYTES,
                            remaining_total_bytes=MAX_SMC2_TOTAL_BYTES - total_xml_bytes,
                        )
                    except Smc2Error as exc:
                        return [str(exc)]
                    total_xml_bytes += len(raw)
                    # Sysmac Studio v1.60 stores ProjectShortcut entities as plain-text [SLWD ...]
                    if not raw.strip() or raw.lstrip().startswith(b"[SLWD "):
                        continue
                    try:
                        _safe_xml_fromstring(raw)
                    except ET.ParseError as exc:
                        problems.append(f"malformed XML in {info.filename}: {exc}")
    except zipfile.BadZipFile as exc:
        return [f"not a zip archive: {exc}"]
    proj = Project(path)
    seen: dict[str, str] = {}
    for t in proj.tables():
        for v in t.vars:
            key = v.name.lower()
            if t.is_global:
                if key in seen:
                    problems.append(f"duplicate global variable name: {v.name}")
                seen[key] = "global"
    for t in proj.local_tables():
        for v in t.vars:
            if v.group == "VAR_EXTERNAL":
                continue
            if seen.get(v.name.lower()) == "global" and not v.is_system:
                problems.append(f"local {v.name} shadows a global of the same name ({t.entry[-40:]})")
    return problems


def diff_archives(a: Project, b: Project) -> list[str]:
    out = []
    names = sorted(set(a.data) | set(b.data))
    for n in names:
        if n not in a.data:
            out.append(f"+ {n}")
        elif n not in b.data:
            out.append(f"- {n}")
        elif a.data[n] != b.data[n]:
            out.append(f"~ {n}")
    return out


def audit_project(path: Path, motor_model: str = "R88M-K20030H-BS2") -> list[dict[str, str]]:
    """Run an offline pre-transfer safety & readiness audit on an ``.smc2`` archive."""
    root_dir = Path(__file__).resolve().parent.parent
    for _p in (root_dir / "src", root_dir):
        if _p.is_dir() and str(_p) not in sys.path:
            sys.path.insert(0, str(_p))
    from g5_catalog import validate_motor_drive_pairing
    from smc2_reader import read_smc2

    src = Path(path)
    results: list[dict[str, str]] = []

    # 1. Archive & XML integrity
    problems = verify_archive(src)
    results.append(
        {
            "check": "Archive & XML Integrity",
            "status": "PASS" if not problems else "FAIL",
            "detail": "Valid zip/XML and no duplicate/shadowed globals." if not problems else "; ".join(problems),
        }
    )
    if problems:
        return results

    proj = Project(src)
    pub_names = {v.name.lower() for v in proj.global_table().vars if v.publication != "NoPublication"}

    # 2. TestLadder_GlobalVariables.tsv coverage
    tsv_main = root_dir / "sysmac_plc" / "TestLadder_GlobalVariables.tsv"
    expected_main: list[str] = []
    if tsv_main.is_file():
        expected_main = [r["Name"] for r in read_tsv(tsv_main)]
        missing_main = [n for n in expected_main if n.lower() not in pub_names]
        matched = len(expected_main) - len(missing_main)
        results.append(
            {
                "check": "SoftHMI Published Globals",
                "status": "PASS" if not missing_main else "FAIL",
                "detail": f"{matched}/{len(expected_main)} tags published"
                + ("" if not missing_main else f" (missing: {', '.join(missing_main[:5])})"),
            }
        )

    # 3. Optional SDO Mailbox coverage
    tsv_sdo = root_dir / "sysmac_plc" / "SDO_Mailbox_GlobalVariables.tsv"
    if tsv_sdo.is_file():
        expected_sdo = [r["Name"] for r in read_tsv(tsv_sdo)]
        matched_sdo = sum(1 for n in expected_sdo if n.lower() in pub_names)
        results.append(
            {
                "check": "CoE SDO Mailbox Globals",
                "status": "PASS" if matched_sdo == len(expected_sdo) else "WARN",
                "detail": f"{matched_sdo}/{len(expected_sdo)} SDO mailbox tags published (optional for G5 tools).",
            }
        )

    # 4. Unsafe Section0 ladder literal & Rung-level safety scan + program tag wiring collection
    unsafe_hits: list[str] = []
    wired_names: set[str] = set()
    xsi_type = "{http://www.w3.org/2001/XMLSchema-instance}type"
    for info in proj.infos:
        if not info.filename.lower().endswith(".xml"):
            continue
        raw_bytes = proj.data[info.filename]
        raw_txt = raw_bytes.decode("utf-8-sig", errors="ignore")
        if "100000000.0" in raw_txt or "10000000.0" in raw_txt:
            unsafe_hits.append("hard-coded 10M/100M motion literal found")
        if "<LadderDiagram" in raw_txt:
            try:
                root = _safe_xml_fromstring(raw_bytes)
            except ET.ParseError:
                continue
            for v_el in root.findall(".//Variable"):
                v_name = (v_el.text or "").strip().lower()
                if v_name:
                    wired_names.add(v_name)
            elements = root.find("Elements")
            if elements is None:
                continue
            rungs = [el for el in elements if el.attrib.get(xsi_type) == "Rung"]
            for r_idx, rung in enumerate(rungs):
                rung_els = rung.find("Elements")
                if rung_els is None:
                    continue
                children = list(rung_els)
                for child in children:
                    if child.attrib.get(xsi_type) == "Coil":
                        var = (child.findtext("Variable") or "").strip()
                        if var.lower().startswith("hmi_cmd_"):
                            unsafe_hits.append(
                                f"Rung {r_idx}: PLC coil overwrites HMI command tag '{var}' "
                                "(should not drive HMI_Cmd_* from a coil)"
                            )
                has_move_rel = any(
                    c.attrib.get(xsi_type) == "FunctionBlockElement"
                    and (c.findtext("Definition") or "").strip() == "MC_MoveRelative"
                    for c in children
                )
                if has_move_rel:
                    for c in children:
                        ctype = c.attrib.get(xsi_type)
                        if ctype == "Contact" and (c.findtext("Variable") or "").strip().lower() == "hm_d":
                            unsafe_hits.append(
                                f"Rung {r_idx}: Hm_D directly triggers MC_MoveRelative "
                                "(use HMI_Cmd_MoveRel instead)"
                            )
                        elif ctype == "VariableElement":
                            var_l = (c.findtext("Variable") or "").strip().lower()
                            for edge in c.findall(".//ConnectionPointEdge"):
                                for end in ("Source", "Target"):
                                    node = edge.find(end)
                                    if node is None:
                                        continue
                                    pname = (node.findtext("Name") or "").strip()
                                    if (var_l == "mv_actv" and pname == "Busy") or (
                                        var_l == "mv_bsy" and pname == "Active"
                                    ):
                                        unsafe_hits.append(
                                            f"Rung {r_idx}: MC_MoveRelative Busy/Active pins swapped "
                                            "(mv_Actv <-> mv_Bsy)"
                                        )
        elif "<StructuredText" in raw_txt or "<Text>" in raw_txt:
            for tok in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", raw_txt):
                wired_names.add(tok.lower())
        elif "<VariableGroup" not in raw_txt and "Hm_D" in raw_txt and "MC_MoveRelative" in raw_txt:
            unsafe_hits.append("Hm_D present alongside MC_MoveRelative (verify Section0_Ladder_Guide.md Rung 5)")
    unique_hits = list(dict.fromkeys(unsafe_hits))
    results.append(
        {
            "check": "Section0 Ladder Safety Scan",
            "status": "PASS" if not unique_hits else "WARN",
            "detail": "No unsafe 10M/100M literals or Hm_D->mvr patterns detected."
            if not unique_hits
            else "; ".join(unique_hits),
        }
    )

    if expected_main:
        wired = [n for n in expected_main if n.lower() in wired_names]
        unwired = [n for n in expected_main if n.lower() not in wired_names]
        results.append(
            {
                "check": "Program Tag Wiring Coverage",
                "status": "PASS" if not unwired else "WARN",
                "detail": f"{len(wired)}/{len(expected_main)} core SoftHMI tags wired in PLC program"
                + ("" if not unwired else f" ({len(unwired)} published-only, e.g. {', '.join(unwired[:6])})"),
            }
        )

    # 5. Motor-Drive pairing check
    summary = read_smc2(src)
    if summary.drives:
        drv = summary.drives[0]
        ok_p, msg_p = validate_motor_drive_pairing(drv.model, motor_model)
        results.append(
            {
                "check": "Motor-Drive Pairing",
                "status": "PASS" if ok_p else "WARN",
                "detail": msg_p,
            }
        )
    else:
        results.append(
            {
                "check": "Motor-Drive Pairing",
                "status": "WARN",
                "detail": "No EtherCAT servo drive detected in .smc2.",
            }
        )
    return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _cmd_info(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    print(f"{proj.path.name}: {len(proj.infos)} entries")
    for t in proj.tables():
        user = [v for v in t.vars if not v.is_system]
        kind = "GLOBAL" if t.is_global else "POU-LOCAL"
        pub = sum(1 for v in t.vars if v.publication != "NoPublication")
        print(f"  [{kind}] {t.entry.split('/')[-1]}: {len(t.vars)} vars ({len(user)} user), {pub} published")
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    for t in proj.tables():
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


def _cmd_publish(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    return _finish(proj, args, op_publish(proj, args.names, args.publish_value))


def _cmd_sync(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    rows = read_tsv(Path(args.tsv))
    return _finish(proj, args, op_sync(proj, rows, args.publish_value))


def _cmd_fix_section0(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    return _finish(proj, args, op_fix_section0(proj))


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


def _cmd_audit(args: argparse.Namespace) -> int:
    rows = audit_project(Path(args.project), motor_model=args.motor)
    has_fail = False
    for r in rows:
        print(f"[{r['status']}] {r['check']}: {r['detail']}")
        if r["status"] == "FAIL":
            has_fail = True
    return 1 if has_fail else 0


SHARED_STATION_GLOBAL_NAMES: frozenset[str] = frozenset(
    {
        "HMI_Heartbeat",
        "HMI_Sts_PLCRun",
        "HMI_Sts_ECATOk",
        "HMI_Sts_WdTrip",
        "HMI_Sts_EStop",
        "HMI_Cmd_MCEnable",
        "HMI_Cmd_StartPg",
        "HMI_Sts_Lock1",
        "mc_en",
        "startpg",
        "Lock1",
    }
)


def _prefix_axis_tag(name: str, axis_idx: int) -> str:
    if axis_idx <= 0 or name in SHARED_STATION_GLOBAL_NAMES:
        return name
    pfx = f"Ax{axis_idx}_"
    if name.startswith("HMI_"):
        return f"HMI_{pfx}{name[4:]}"
    return f"{pfx}{name}"


def generate_multiaxis_tsv(
    num_axes: int = 3,
    profile: str = "Standard (HMI_*)",
    *,
    include_sdo: bool = True,
) -> str:
    """Generate a deduplicated Sysmac Global Variable TSV for ``num_axes`` servo axes."""
    if num_axes < 1:
        raise Smc2Error(f"num_axes must be >= 1 (got {num_axes}).")

    sysmac_dir = Path(__file__).resolve().parent.parent / "sysmac_plc"
    if profile == "Standard (HMI_*)":
        base_path = sysmac_dir / "GlobalVariables_Sysmac.tsv"
    elif profile == "Test Ladder (Section0)":
        base_path = sysmac_dir / "TestLadder_GlobalVariables.tsv"
    else:
        raise Smc2Error(f"Unknown profile '{profile}'. Expected 'Standard (HMI_*)' or 'Test Ladder (Section0)'.")

    lines = [ln for ln in base_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not lines:
        raise Smc2Error(f"Base TSV is empty: {base_path}")
    header = lines[0]
    base_rows = [ln.split("\t") for ln in lines[1:]]

    out_lines: list[str] = [header]
    seen_lower: set[str] = set()

    for cols in base_rows:
        name = cols[0].strip()
        if not name or name.lower() in seen_lower:
            continue
        seen_lower.add(name.lower())
        out_lines.append("\t".join(cols))

    for axis_idx in range(1, num_axes):
        axis_tag = f"MC_Axis{axis_idx:03d}"
        for cols in base_rows:
            name = cols[0].strip()
            if not name or name in SHARED_STATION_GLOBAL_NAMES:
                continue
            new_name = _prefix_axis_tag(name, axis_idx)
            if new_name.lower() in seen_lower:
                continue
            seen_lower.add(new_name.lower())
            row_copy = list(cols)
            row_copy[0] = new_name
            if len(row_copy) >= 8 and "MC_Axis000" in row_copy[7]:
                row_copy[7] = row_copy[7].replace("MC_Axis000", axis_tag)
            elif len(row_copy) >= 8:
                row_copy[7] = f"{row_copy[7]} ({axis_tag})".strip()
            out_lines.append("\t".join(row_copy))

    if include_sdo:
        sdo_path = sysmac_dir / "SDO_Mailbox_GlobalVariables.tsv"
        if sdo_path.exists():
            for ln in sdo_path.read_text(encoding="utf-8").splitlines()[1:]:
                if not ln.strip():
                    continue
                cols = ln.split("\t")
                name = cols[0].strip()
                if name and name.lower() not in seen_lower:
                    seen_lower.add(name.lower())
                    out_lines.append(ln)

    return "\n".join(out_lines) + "\n"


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
    p.add_argument("--published", action="store_true")
    p.add_argument("--all", action="store_true", help="include system variables")
    p.set_defaults(fn=_cmd_list)

    p = sub.add_parser("publish")
    p.add_argument("project")
    p.add_argument("names", nargs="+")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_publish)

    p = sub.add_parser("sync")
    p.add_argument("project")
    p.add_argument("--tsv", required=True)
    add_edit_args(p)
    p.set_defaults(fn=_cmd_sync)

    p = sub.add_parser("verify")
    p.add_argument("project")
    p.add_argument("other", nargs="?")
    p.set_defaults(fn=_cmd_verify)

    p = sub.add_parser("audit")
    p.add_argument("project")
    p.add_argument("--motor", default="R88M-K20030H-BS2")
    p.set_defaults(fn=_cmd_audit)

    p = sub.add_parser("fix-section0")
    p.add_argument("project")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_fix_section0)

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
    if getattr(args, "output", None) is None and args.cmd in ("publish", "sync", "fix-section0") and not args.dry_run:
        print("error: -o/--output is required (the source file is never modified)", file=sys.stderr)
        return 2
    try:
        return args.fn(args)
    except Smc2Error as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
