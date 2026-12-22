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
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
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


_AXIS_UNIT_ENUM_TO_NAME: dict[str, str] = {
    "EnumElement1": "pulse",
    "EnumElement2": "mm",
    "EnumElement3": "um",
    "EnumElement4": "nm",
    "EnumElement5": "deg",
    "EnumElement6": "inch",
}
_AXIS_UNIT_NAME_TO_ENUM: dict[str, str] = {v: k for k, v in _AXIS_UNIT_ENUM_TO_NAME.items()}

_AXIS_TYPE_NAME_TO_ENUM: dict[str, str] = {
    "servo": "NexAxisServoType",
    "virtual-servo": "NexAxisVirtualServoType",
    "encoder": "NexAxisEncoderType",
    "virtual-encoder": "NexAxisVirtualEncoderType",
}
_AXIS_TYPE_ENUM_TO_NAME: dict[str, str] = {v: k for k, v in _AXIS_TYPE_NAME_TO_ENUM.items()}

_AXIS_USE_NAME_TO_ENUM: dict[str, str] = {
    "using": "NexAxisUsingAxis",
    "unused": "NexAxisNotUsingAxisChangable",
}
_AXIS_USE_ENUM_TO_NAME: dict[str, str] = {v: k for k, v in _AXIS_USE_NAME_TO_ENUM.items()}

_AXIS_COUNT_MODE_NAME_TO_ENUM: dict[str, str] = {
    "linear": "EnumElement1",
    "rotary": "EnumElement2",
}
_AXIS_COUNT_MODE_ENUM_TO_NAME: dict[str, str] = {v: k for k, v in _AXIS_COUNT_MODE_NAME_TO_ENUM.items()}

_AXIS_SOFT_LIMIT_NAME_TO_ENUM: dict[str, str] = {
    "invalid": "NexAxisInvalid",
    "cmd-decel": "NexAxisValidForSpecifiedValueDecreaseStop",
    "cmd-imm": "NexAxisValidForSpecifiedValueImmediateStop",
    "fb-decel": "NexAxisValidForFeedbackValueDecreaseStop",
    "fb-imm": "NexAxisValidForFeedbackValueImmediateStop",
}
_AXIS_SOFT_LIMIT_ENUM_TO_NAME: dict[str, str] = {v: k for k, v in _AXIS_SOFT_LIMIT_NAME_TO_ENUM.items()}

_AXIS_UNIT_VALUE2_TAGS: tuple[tuple[str, str], ...] = (
    ("NexAxisUnitsDenominatorValue2", "{unit}/rev"),
    ("NexAxisPulseDenominatorValue2", "{unit}/pulse"),
    ("NexAxisMaxVelocityValue2", "{unit}/s"),
    ("NexAxisStartVelocityValue2", "{unit}/s"),
    ("NexAxisMaxJogVelocityValue2", "{unit}/s"),
    ("NexAxisHomingVelocityValue2", "{unit}/s"),
    ("NexAxisHomingApproachVelocityValue2", "{unit}/s"),
    ("NexAxisMaxAccelerationValue2", "{unit}/s^2"),
    ("NexAxisMaxDecelerationValue2", "{unit}/s^2"),
    ("NexAxisHomingAccelerationValue2", "{unit}/s^2"),
    ("NexAxisPositiveSoftwareLimitValue2", "{unit}"),
    ("NexAxisNegativeSoftwareLimitValue2", "{unit}"),
    ("NexAxisFollowingErrorLimitValue2", "{unit}"),
    ("NexAxisFollowingErrorAlarmLimitValue2", "{unit}"),
    ("NexAxisModuloMAXPositionValue2", "{unit}"),
    ("NexAxisModuloMINPositionValue2", "{unit}"),
)


@dataclass
class AxisInfo:
    name: str
    axis_number: int
    entity_id: str
    xml_entry: str
    axis_type: str
    use_axis: str
    output_device: str
    unit: str
    pulses_per_rev: str
    travel_per_rev: str
    max_velocity: str
    max_jog_velocity: str
    max_accel: str
    max_decel: str
    max_torque_pos: str
    max_torque_neg: str
    soft_limit_mode: str
    soft_limit_pos: str
    soft_limit_neg: str
    homing_mode: str
    homing_velocity: str
    count_mode: str
    encoder_type: str


@dataclass
class PouInfo:
    name: str
    subtype: str
    program_id: str
    var_table_id: str
    body_entries: list[tuple[str, str, str]]  # (entry_path, subtype, name)
    tasks: list[str]


@dataclass
class VarTable:
    entry: str          # zip entry name
    group: str          # VAR_GLOBAL / VAR (program local) ...
    is_global: bool
    text: str
    bom: bool
    vars: list[Var]
    pou_name: str = ""  # resolved from .oem (<Entity type="Program" name="...">)
    is_slwd: bool = False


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
        self.added: dict[str, bytes] = {}
        self.removed: set[str] = set()

    def _iter_entries(self) -> list[tuple[str, bytes]]:
        entries: list[tuple[str, bytes]] = []
        for info in self.infos:
            name = info.filename
            if name in self.removed:
                continue
            entries.append((name, self.edited.get(name, self.data[name])))
        for name, raw in self.added.items():
            if name in self.removed:
                continue
            entries.append((name, self.edited.get(name, raw)))
        return entries

    def _oem_entry(self) -> tuple[str, bytes]:
        for name, raw in self._iter_entries():
            if name.lower().endswith(".oem"):
                return name, raw
        raise Smc2Error("No .oem project metadata entry found in archive.")

    # -- .oem & variable tables ------------------------------------------
    def _oem_var_table_to_pou(self) -> dict[str, str]:
        """Map child ``<Entity type="Variables" id="...">`` UUIDs (lowercase) to Program names."""
        mapping: dict[str, str] = {}
        for info in self.infos:
            if not info.filename.lower().endswith(".oem"):
                continue
            raw = self.edited.get(info.filename, self.data[info.filename])
            try:
                root = _safe_xml_fromstring(raw)
            except ET.ParseError:
                continue
            for ent in root.iter("Entity"):
                if ent.attrib.get("type") != "Program":
                    continue
                prog_name = ent.attrib.get("name", "").strip()
                if not prog_name:
                    continue
                for child in ent.iter("Entity"):
                    if child is ent:
                        continue
                    if child.attrib.get("type") == "Variables":
                        vid = child.attrib.get("id", "").strip().lower()
                        if vid:
                            mapping[vid] = prog_name
        return mapping

    def tables(self) -> list[VarTable]:
        id_to_pou = self._oem_var_table_to_pou()
        tables: list[VarTable] = []
        for name, raw in self._iter_entries():
            if not name.lower().endswith((".xml", ".slwd")):
                continue
            bom = raw.startswith(b"\xef\xbb\xbf")
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                continue
            if is_slwd_text(text) and "_EN=Variables" in text:
                primary_group, slwd_vars = _parse_slwd_var_objects(text)
                is_global = primary_group == "VAR_GLOBAL"
                stem = Path(name).stem.lower()
                pou_name = "" if is_global else id_to_pou.get(stem, "")
                tables.append(
                    VarTable(
                        name,
                        primary_group,
                        is_global,
                        text,
                        bom,
                        slwd_vars,
                        pou_name=pou_name,
                        is_slwd=True,
                    )
                )
                continue
            if not name.lower().endswith(".xml"):
                continue
            m = GROUP_RE.search(text)
            if not m or "<VariableGroup" not in text[:2000]:
                continue
            group = m.group(1)
            if group not in ("VAR_GLOBAL", "VAR"):
                continue
            is_global = group == "VAR_GLOBAL"
            stem = Path(name).stem.lower()
            pou_name = "" if is_global else id_to_pou.get(stem, "")
            tables.append(VarTable(name, group, is_global, text, bom, _parse_vars(text), pou_name=pou_name))
        return tables

    def global_table(self) -> VarTable:
        found = [t for t in self.tables() if t.is_global]
        if len(found) != 1:
            raise Smc2Error(f"Expected exactly one global variable table, found {len(found)}.")
        return found[0]

    def local_tables(self) -> list[VarTable]:
        return [t for t in self.tables() if not t.is_global]

    def pou_var_table(self, pou_name: str) -> VarTable:
        """Resolve a POU local variable table by Program name from ``.oem`` (with stem fallback)."""
        target = pou_name.strip().lower()
        ltables = self.local_tables()
        if not ltables:
            raise Smc2Error("No POU local variable table found in archive.")
        for tbl in ltables:
            if tbl.pou_name and tbl.pou_name.lower() == target:
                return tbl
        # Graceful fallback when .oem is absent (or user supplies the entry filename stem).
        for tbl in ltables:
            if Path(tbl.entry).stem.lower() == target:
                return tbl
        available = [t.pou_name or Path(t.entry).stem for t in ltables]
        raise Smc2Error(
            f"POU variable table for '{pou_name}' not found. Available: {', '.join(available)}."
        )

    def project_metadata(self) -> dict[str, Any]:
        """Return controller model/version and unique variable-table/Ladder formats."""
        all_entries = self._iter_entries()
        xml_by_stem = {
            name.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower(): raw
            for name, raw in all_entries
            if name.lower().endswith(".xml")
        }
        controller = ""
        version = ""
        for name, raw in all_entries:
            if not name.lower().endswith(".oem"):
                continue
            try:
                root = _safe_xml_fromstring(raw)
            except ET.ParseError:
                continue
            for el in root.iter():
                if el.attrib.get("type") != "Device":
                    continue
                did = (el.attrib.get("id") or "").strip().lower()
                d_raw = xml_by_stem.get(did)
                if not d_raw:
                    continue
                try:
                    d_root = _safe_xml_fromstring(d_raw)
                except ET.ParseError:
                    continue
                model = (d_root.findtext("ModelName") or "").strip()
                detail = (d_root.findtext("ModelDetail") or "").strip()
                if not model:
                    continue
                controller = f"{model}-{detail}" if detail else model
                maj = (d_root.findtext("MajorVersion") or "").strip()
                min_v = (d_root.findtext("MinorVersion") or "").strip()
                rev = (d_root.findtext("Revision") or "").strip()
                if maj:
                    version = f"v{maj}.{min_v or '0'}.{rev or '0'}"
                break
            if controller:
                break

        var_formats: list[str] = []
        for t in self.tables():
            vfmt = "SLWD" if t.is_slwd else "XML"
            if vfmt not in var_formats:
                var_formats.append(vfmt)

        entry_map = dict(all_entries)
        ld_formats: list[str] = []
        for pou in self.pous():
            for ep, sub, _bname in pou.body_entries:
                if sub != "Ladder" or not ep:
                    continue
                l_raw = entry_map.get(ep)
                if not l_raw:
                    continue
                head = l_raw.decode("utf-8-sig", errors="ignore").lstrip()
                lfmt = "NDJSON" if head.startswith("{") else "XML"
                if lfmt not in ld_formats:
                    ld_formats.append(lfmt)

        return {
            "controller": controller,
            "version": version,
            "var_formats": var_formats,
            "ladder_formats": ld_formats,
        }

    def pous(self) -> list[PouInfo]:
        """Return structured Program POU metadata resolved from ``.oem``."""
        all_entries = self._iter_entries()
        xml_by_stem = {
            name.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower(): name
            for name, _raw in all_entries
            if name.lower().endswith(".xml")
        }
        tasks_by_pou: dict[str, list[str]] = {}
        pous: list[PouInfo] = []

        for name, raw in all_entries:
            if not name.lower().endswith(".oem"):
                continue
            try:
                root = _safe_xml_fromstring(raw)
            except ET.ParseError:
                continue

            for ent in root.iter("Entity"):
                if ent.attrib.get("type") == "NexTask":
                    task_name = ent.attrib.get("name", "").strip()
                    if not task_name:
                        continue
                    for child in ent.iter("Entity"):
                        if child is ent:
                            continue
                        if child.attrib.get("type") == "NexAssociatedProgram":
                            assoc_name = child.attrib.get("name", "").strip()
                            if assoc_name:
                                bucket = tasks_by_pou.setdefault(assoc_name.lower(), [])
                                if task_name not in bucket:
                                    bucket.append(task_name)

            for ent in root.iter("Entity"):
                if ent.attrib.get("type") != "Program":
                    continue
                prog_name = ent.attrib.get("name", "").strip()
                if not prog_name:
                    continue
                var_table_id = ""
                body_entries: list[tuple[str, str, str]] = []
                for child in ent.iter("Entity"):
                    if child is ent:
                        continue
                    ctype = child.attrib.get("type", "")
                    if ctype == "Variables" and not var_table_id:
                        var_table_id = child.attrib.get("id", "").strip()
                    elif ctype == "PouBody":
                        bid = child.attrib.get("id", "").strip()
                        entry_path = xml_by_stem.get(bid.lower(), "")
                        body_entries.append(
                            (entry_path, child.attrib.get("subtype", ""), child.attrib.get("name", ""))
                        )
                pous.append(
                    PouInfo(
                        name=prog_name,
                        subtype=ent.attrib.get("subtype", ""),
                        program_id=ent.attrib.get("id", "").strip(),
                        var_table_id=var_table_id,
                        body_entries=body_entries,
                        tasks=[],
                    )
                )

        for pou in pous:
            pou.tasks = list(tasks_by_pou.get(pou.name.lower(), []))
        return pous

    def axes(self) -> list[AxisInfo]:
        """Return structured axis settings metadata resolved from ``.oem`` and axis XMLs."""
        all_entries = dict(self._iter_entries())
        out: list[AxisInfo] = []

        for name, raw in all_entries.items():
            if not name.lower().endswith(".oem"):
                continue
            oem_dir = name.rsplit("/", 1)[0] if "/" in name else ""
            try:
                root = _safe_xml_fromstring(raw)
            except ET.ParseError:
                continue
            for root_ent in root.iter("Entity"):
                if root_ent.attrib.get("type") != "AxesRootEntity":
                    continue
                for ent in root_ent.iter("Entity"):
                    if ent.attrib.get("type") != "AxisSettingEntity":
                        continue
                    ax_name = ent.attrib.get("name", "").strip()
                    ax_id = ent.attrib.get("id", "").strip()
                    if not ax_name or not ax_id:
                        continue
                    ax_xml_entry = f"{oem_dir}/{ax_id}.xml" if oem_dir else f"{ax_id}.xml"
                    ax_vals: dict[str, str] = {}
                    ax_raw = all_entries.get(ax_xml_entry)
                    if ax_raw is not None:
                        try:
                            ax_root = _safe_xml_fromstring(ax_raw)
                            for el in ax_root.iter():
                                tag = el.tag.rsplit("}", 1)[-1]
                                cv = el.findtext("CurrentValue")
                                if cv is not None:
                                    ax_vals[tag] = cv.strip()
                        except ET.ParseError:
                            pass
                    try:
                        ax_num = int(ax_vals.get("NexAxisAxisNumber", "0") or "0")
                    except ValueError:
                        ax_num = 0
                    unit_raw = ax_vals.get("NexAxisUnitsConversion") or ax_vals.get("NexAxisUnit", "")
                    unit = _AXIS_UNIT_ENUM_TO_NAME.get(unit_raw, unit_raw)
                    axis_type_raw = ax_vals.get("NexAxisAxisType", "")
                    use_axis_raw = ax_vals.get("NexAxisUseAxis", "")
                    soft_raw = ax_vals.get("NexAxisSoftwareLimitMode", "")
                    count_raw = ax_vals.get("NexAxisCountMode", "")
                    out.append(
                        AxisInfo(
                            name=ax_name,
                            axis_number=ax_num,
                            entity_id=ax_id,
                            xml_entry=ax_xml_entry,
                            axis_type=_AXIS_TYPE_ENUM_TO_NAME.get(axis_type_raw, axis_type_raw),
                            use_axis=_AXIS_USE_ENUM_TO_NAME.get(use_axis_raw, use_axis_raw),
                            output_device=ax_vals.get("NexAxisOutputDevice1", ""),
                            unit=unit,
                            pulses_per_rev=ax_vals.get("NexAxisUnitsNumerator", ""),
                            travel_per_rev=ax_vals.get("NexAxisUnitsDenominator", ""),
                            max_velocity=ax_vals.get("NexAxisMaxVelocity", ""),
                            max_jog_velocity=ax_vals.get("NexAxisMaxJogVelocity", ""),
                            max_accel=ax_vals.get("NexAxisMaxAcceleration", ""),
                            max_decel=ax_vals.get("NexAxisMaxDeceleration", ""),
                            max_torque_pos=ax_vals.get("NexAxisMaxPositiveTorqueLimit", ""),
                            max_torque_neg=ax_vals.get("NexAxisMaxNegativeTorqueLimit", ""),
                            soft_limit_mode=_AXIS_SOFT_LIMIT_ENUM_TO_NAME.get(soft_raw, soft_raw),
                            soft_limit_pos=ax_vals.get("NexAxisPositiveSoftwareLimit", ""),
                            soft_limit_neg=ax_vals.get("NexAxisNegativeSoftwareLimit", ""),
                            homing_mode=ax_vals.get("NexAxisHomingMode", ""),
                            homing_velocity=ax_vals.get("NexAxisHomingVelocity", ""),
                            count_mode=_AXIS_COUNT_MODE_ENUM_TO_NAME.get(count_raw, count_raw),
                            encoder_type=ax_vals.get("NexAxisEncoderTypes") or ax_vals.get("NexAxisEncoderType", ""),
                        )
                    )
        return out

    def _store(self, table: VarTable, text: str) -> None:
        if not table.is_slwd:
            try:
                _safe_xml_fromstring(text.encode("utf-8"))
            except ET.ParseError as exc:
                raise Smc2Error(f"Refusing to write malformed XML for {table.entry}: {exc}") from exc
        payload = (b"\xef\xbb\xbf" if table.bom else b"") + text.encode("utf-8")
        if table.entry in self.added:
            self.added[table.entry] = payload
        else:
            self.edited[table.entry] = payload

    def save(self, out: Path, force: bool = False) -> None:
        if out.resolve() == self.path.resolve():
            raise Smc2Error("Output path must differ from the input file (the source is never modified).")
        if out.exists() and not force:
            raise Smc2Error(f"{out} already exists; pass --force to overwrite it.")
        if out.suffix.lower() != ".smc2":
            raise Smc2Error("Output file must end with .smc2")
        tmp = out.with_suffix(".smc2.tmp")
        with zipfile.ZipFile(tmp, "w") as zf:
            existing_names: set[str] = set()
            for info in self.infos:
                if info.filename in self.removed:
                    continue
                existing_names.add(info.filename)
                zi = zipfile.ZipInfo(info.filename, info.date_time)
                zi.compress_type = info.compress_type
                zi.external_attr = info.external_attr
                zi.create_system = info.create_system
                zf.writestr(zi, self.edited.get(info.filename, self.data[info.filename]))
            for name, raw in self.added.items():
                if name in self.removed or name in existing_names:
                    continue
                zi = zipfile.ZipInfo(name)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zf.writestr(zi, self.edited.get(name, raw))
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
def _xml_text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _normalize_contact(spec: tuple[str, ...] | dict[str, object]) -> tuple[str, bool, bool]:
    if isinstance(spec, dict):
        return (
            str(spec["var"]),
            bool(spec.get("nc", False)),
            bool(spec.get("pos_edge", False)),
        )
    if len(spec) == 2:
        return str(spec[0]), bool(spec[1]), False
    if len(spec) == 3:
        return str(spec[0]), bool(spec[1]), bool(spec[2])
    raise Smc2Error(f"Invalid contact spec: {spec!r}")


def _normalize_pin(spec: tuple[str, ...]) -> tuple[str, str, str, bool]:
    if len(spec) == 3:
        pin_name, dtype, var_name = spec
        return pin_name, dtype, var_name, (dtype == "_sAXIS_REF")
    if len(spec) == 4:
        pin_name, dtype, var_name, is_inout = spec
        return pin_name, dtype, var_name, bool(is_inout)
    raise Smc2Error(f"Invalid FB pin spec: {spec!r}")


class LadderBuilder:
    """Builds a Sysmac Studio v1.30 ``<LadderDiagram>`` XML document.

    Enforces all verified v1.30 invariants:
    - Sequential GUIDs with ``<ConsecutiveLastId>`` strictly above the max used ID.
    - String interning: first empty comment is ``<Comment z:Id="3" />``; all later
      empty comments are ``<Comment z:Ref="3" i:nil="true" />``.
    - ``<Elements z:Size="N_elements + N_edges">`` per rung.
    - ``<ReduceSizeFormat />`` one-way edge serialization + back-reference stubs.
    """

    def __init__(self, *, guid_prefix: str | None = None, start_id: int = 0x6001) -> None:
        if guid_prefix is None:
            hx = uuid.uuid4().hex
            guid_prefix = f"{hx[:8]}-{hx[8:12]}-{hx[12:16]}-{hx[16:20]}-{hx[20:28]}"
        self._guid_prefix = guid_prefix
        self._next_id = start_id
        self._first_empty_comment_used = False
        self._rungs: list[str] = []

    def next_guid(self) -> str:
        val = f"{self._guid_prefix}{self._next_id:04x}"
        self._next_id += 1
        return val

    def _empty_comment(self) -> str:
        if not self._first_empty_comment_used:
            self._first_empty_comment_used = True
            return '<Comment z:Id="3" />'
        return '<Comment z:Ref="3" i:nil="true" />'

    def _comment_node(self, text: str) -> str:
        if not text:
            return self._empty_comment()
        return f"<Comment>{_xml_text(text)}</Comment>"

    @staticmethod
    def _nil_edge() -> str:
        return '<Edges z:Size="1"><ConnectionPointEdge i:nil="true" /></Edges>'

    def _edge_cp(self, *, is_input_cp: bool, source_xml: str = '<Source i:nil="true" />',
                 target_xml: str = '<Target i:nil="true" />', focusable: bool = True) -> str:
        return (
            f"<ConnectionPoint>{self._empty_comment()}"
            f"<Id>00000000-0000-0000-0000-000000000000</Id>"
            f'<Edges z:Size="1"><ConnectionPointEdge>{self._empty_comment()}'
            f"<Id>00000000-0000-0000-0000-000000000000</Id>"
            f"{source_xml}{target_xml}"
            f"<Focusable>{str(focusable).lower()}</Focusable>"
            f"</ConnectionPointEdge></Edges>"
            f"<IsInputConnection>{str(is_input_cp).lower()}</IsInputConnection>"
            f"</ConnectionPoint>"
        )

    @staticmethod
    def _stub_cp(peer_id: str) -> str:
        return f'<ConnectionPoint i:nil="true"><Id>{peer_id}</Id></ConnectionPoint>'

    @staticmethod
    def _ref_node(tag: str, peer_id: str, *, is_input_conn: bool) -> str:
        return (
            f"<{tag}>{''}"
            f'<Comment z:Ref="3" i:nil="true" />'
            f"<Id>{peer_id}</Id>"
            f'<Edges z:Size="1"><ConnectionPointEdge i:nil="true" /></Edges>'
            f"<IsInputConnection>{str(is_input_conn).lower()}</IsInputConnection>"
            f"</{tag}>"
        )

    def _fn_ref_node(
        self,
        tag: str,
        fn_id: str,
        *,
        is_input_conn: bool,
        pin_name: str,
        dtype: str,
        power_pin: bool,
        is_inout: bool = False,
    ) -> str:
        return (
            f'<{tag} i:type="FunctionConnectionPoint">'
            f'<Comment i:nil="true" />'
            f"<Id>{fn_id}</Id>"
            f"{self._nil_edge()}"
            f"<IsInputConnection>{str(is_input_conn).lower()}</IsInputConnection>"
            f"<CommentRowHeight>0</CommentRowHeight>"
            f"<DataType>{_xml_text(dtype)}</DataType>"
            f"<FallingEdge>false</FallingEdge>"
            f"<IsInOut>{str(is_inout).lower()}</IsInOut>"
            f"<IsUserCreatedPin>false</IsUserCreatedPin>"
            f"<Name>{_xml_text(pin_name)}</Name>"
            f"<Negated>false</Negated>"
            f"<PowerPin>{str(power_pin).lower()}</PowerPin>"
            f"<RisingEdge>false</RisingEdge>"
            f"<Virtual>false</Virtual>"
            f"</{tag}>"
        )

    def _contact_xml(
        self,
        cid: str,
        var_name: str,
        *,
        nc: bool,
        pos_edge: bool,
        in_cp: str,
        out_cp: str,
    ) -> str:
        return (
            f'<DiagramElement i:type="Contact">{self._empty_comment()}'
            f"<Id>{cid}</Id>"
            f'<ConnectionPoints z:Size="2">{in_cp}{out_cp}</ConnectionPoints>'
            f"<NegativeTransitionSensing>false</NegativeTransitionSensing>"
            f"<NormallyClosed>{str(nc).lower()}</NormallyClosed>"
            f"<PositiveTransitionSensing>{str(pos_edge).lower()}</PositiveTransitionSensing>"
            f"<Variable>{_xml_text(var_name)}</Variable>"
            f"</DiagramElement>"
        )

    def _coil_xml(
        self,
        cid: str,
        var_name: str,
        *,
        set_coil: bool,
        reset_coil: bool,
        negated: bool,
        in_cp: str,
        out_cp: str,
    ) -> str:
        return (
            f'<DiagramElement i:type="Coil">{self._empty_comment()}'
            f"<Id>{cid}</Id>"
            f'<ConnectionPoints z:Size="2">{in_cp}{out_cp}</ConnectionPoints>'
            f"<Negated>{str(negated).lower()}</Negated>"
            f"<NegativeTransitionSensing>false</NegativeTransitionSensing>"
            f"<PositiveTransitionSensing>false</PositiveTransitionSensing>"
            f"<Reset>{str(reset_coil).lower()}</Reset>"
            f"<Set>{str(set_coil).lower()}</Set>"
            f"<Variable>{_xml_text(var_name)}</Variable>"
            f"</DiagramElement>"
        )

    def _var_element_xml(self, vid: str, var_name: str, cp_xml: str) -> str:
        var_tag = f"<Variable>{_xml_text(var_name)}</Variable>" if var_name else "<Variable />"
        return (
            f'<DiagramElement i:type="VariableElement">{self._empty_comment()}'
            f"<Id>{vid}</Id>"
            f'<ConnectionPoints z:Size="1">{cp_xml}</ConnectionPoints>'
            f"{var_tag}"
            f"</DiagramElement>"
        )

    def _rails_xml(self, left_id: str, left_peer: str, right_id: str, right_peer: str) -> tuple[str, str]:
        return (
            f'<DiagramElement i:type="LeftPowerRail">{self._empty_comment()}'
            f"<Id>{left_id}</Id>"
            f'<ConnectionPoints z:Size="1">{self._stub_cp(left_peer)}</ConnectionPoints>'
            f"<Name />"
            f"</DiagramElement>",
            f'<DiagramElement i:type="RightPowerRail">{self._empty_comment()}'
            f"<Id>{right_id}</Id>"
            f'<ConnectionPoints z:Size="1">{self._stub_cp(right_peer)}</ConnectionPoints>'
            f"<Name />"
            f"</DiagramElement>",
        )

    def _wrap_rung(self, rung_id: str, comment: str, elements_xml: list[str], n_edges: int, height: float = 81.4) -> None:
        rung_num = len(self._rungs)
        z_size = len(elements_xml) + n_edges
        rung_xml = (
            f'<DiagramElement i:type="Rung">'
            f"{self._comment_node(comment)}"
            f"<Id>{rung_id}</Id>"
            f'<Elements z:Size="{z_size}">'
            + "".join(elements_xml)
            + f"</Elements>"
            f"<RungNumber>{rung_num}</RungNumber>"
            f'<RungSize xmlns:a="http://schemas.datacontract.org/2004/07/System.Windows">'
            f"<a:_height>{height}</a:_height><a:_width>697</a:_width></RungSize>"
            f"</DiagramElement>"
        )
        self._rungs.append(rung_xml)

    def add_series_rung(
        self,
        comment: str,
        contacts: list[tuple[str, ...]],
        coil_var: str,
        *,
        set_coil: bool = False,
        reset_coil: bool = False,
        negated_coil: bool = False,
    ) -> None:
        if not contacts:
            raise Smc2Error("add_series_rung requires at least one contact.")
        rung_id = self.next_guid()
        coil_id = self.next_guid()
        left_id = self.next_guid()
        right_id = self.next_guid()
        contact_specs = [_normalize_contact(c) for c in contacts]
        contact_ids = [self.next_guid() for _ in contact_specs]

        elements: list[str] = []
        n_edges = 0
        for idx, ((var_name, nc, pos_edge), cid) in enumerate(zip(contact_specs, contact_ids, strict=True)):
            if idx == 0:
                in_cp = self._edge_cp(
                    is_input_cp=True,
                    source_xml=self._ref_node("Source", left_id, is_input_conn=False),
                )
                n_edges += 1
            else:
                in_cp = self._stub_cp(contact_ids[idx - 1])
            next_id = contact_ids[idx + 1] if idx + 1 < len(contact_ids) else coil_id
            out_cp = self._edge_cp(
                is_input_cp=False,
                target_xml=self._ref_node("Target", next_id, is_input_conn=True),
            )
            n_edges += 1
            elements.append(self._contact_xml(cid, var_name, nc=nc, pos_edge=pos_edge, in_cp=in_cp, out_cp=out_cp))

        coil_in_cp = self._stub_cp(contact_ids[-1])
        coil_out_cp = self._edge_cp(
            is_input_cp=False,
            target_xml=self._ref_node("Target", right_id, is_input_conn=True),
        )
        n_edges += 1
        elements.append(
            self._coil_xml(
                coil_id,
                coil_var,
                set_coil=set_coil,
                reset_coil=reset_coil,
                negated=negated_coil,
                in_cp=coil_in_cp,
                out_cp=coil_out_cp,
            )
        )
        elements.extend(self._rails_xml(left_id, contact_ids[0], right_id, coil_id))
        self._wrap_rung(rung_id, comment, elements, n_edges, height=81.4)

    def add_fb_rung(
        self,
        comment: str,
        contacts: list[tuple[str, ...]],
        fb_def: str,
        fb_inst: str,
        in_pins: list[tuple[str, ...]],
        out_pins: list[tuple[str, ...]],
        out_coil_var: str,
        *,
        in_power_pin: str = "Enable",
        out_power_pin: str = "Done",
    ) -> None:
        if not contacts:
            raise Smc2Error("add_fb_rung requires at least one contact.")
        rung_id = self.next_guid()
        fb_id = self.next_guid()
        coil_id = self.next_guid()
        left_id = self.next_guid()
        right_id = self.next_guid()

        contact_specs = [_normalize_contact(c) for c in contacts]
        contact_ids = [self.next_guid() for _ in contact_specs]
        norm_in_pins = [_normalize_pin(p) for p in in_pins]
        norm_out_pins = [_normalize_pin(p) for p in out_pins]
        in_var_ids = [self.next_guid() for _ in norm_in_pins]
        out_var_ids = [self.next_guid() for _ in norm_out_pins]

        elements: list[str] = []
        n_edges = 0

        # 1. Input contact chain
        for idx, ((var_name, nc, pos_edge), cid) in enumerate(zip(contact_specs, contact_ids, strict=True)):
            if idx == 0:
                in_cp = self._edge_cp(
                    is_input_cp=True,
                    source_xml=self._ref_node("Source", left_id, is_input_conn=False),
                )
                n_edges += 1
            else:
                in_cp = self._stub_cp(contact_ids[idx - 1])

            if idx + 1 < len(contact_ids):
                out_cp = self._edge_cp(
                    is_input_cp=False,
                    target_xml=self._ref_node("Target", contact_ids[idx + 1], is_input_conn=True),
                )
            else:
                out_cp = self._edge_cp(
                    is_input_cp=False,
                    target_xml=self._fn_ref_node(
                        "Target",
                        fb_id,
                        is_input_conn=True,
                        pin_name=in_power_pin,
                        dtype="BOOL",
                        power_pin=True,
                    ),
                )
            n_edges += 1
            elements.append(self._contact_xml(cid, var_name, nc=nc, pos_edge=pos_edge, in_cp=in_cp, out_cp=out_cp))

        # 2. Output coil
        coil_in_cp = self._edge_cp(
            is_input_cp=True,
            source_xml=self._fn_ref_node(
                "Source",
                fb_id,
                is_input_conn=False,
                pin_name=out_power_pin,
                dtype="BOOL",
                power_pin=True,
            ),
        )
        n_edges += 1
        coil_out_cp = self._edge_cp(
            is_input_cp=False,
            target_xml=self._ref_node("Target", right_id, is_input_conn=True),
        )
        n_edges += 1
        elements.append(
            self._coil_xml(
                coil_id,
                out_coil_var,
                set_coil=False,
                reset_coil=False,
                negated=False,
                in_cp=coil_in_cp,
                out_cp=coil_out_cp,
            )
        )

        # 3. Input VariableElements
        for (pin_name, dtype, var_name, is_inout), vid in zip(norm_in_pins, in_var_ids, strict=True):
            cp = self._edge_cp(
                is_input_cp=False,
                target_xml=self._fn_ref_node(
                    "Target",
                    fb_id,
                    is_input_conn=True,
                    pin_name=pin_name,
                    dtype=dtype,
                    power_pin=False,
                    is_inout=is_inout,
                ),
                focusable=False,
            )
            n_edges += 1
            elements.append(self._var_element_xml(vid, var_name, cp))

        # 4. Output VariableElements
        for (pin_name, dtype, var_name, is_inout), vid in zip(norm_out_pins, out_var_ids, strict=True):
            cp = self._edge_cp(
                is_input_cp=True,
                source_xml=self._fn_ref_node(
                    "Source",
                    fb_id,
                    is_input_conn=False,
                    pin_name=pin_name,
                    dtype=dtype,
                    power_pin=False,
                    is_inout=is_inout,
                ),
                focusable=False,
            )
            n_edges += 1
            elements.append(self._var_element_xml(vid, var_name, cp))

        # 5. FunctionBlockElement ConnectionPoints (all stubs in exact pin order)
        # Motion Control FBs place Axis (IN_OUT _sAXIS_REF) at index 0 and PowerPin at index 1;
        # standard IEC FBs (e.g. TON, CTU) place PowerPin (In/Q) at index 0.
        fb_cps: list[str] = []
        if in_var_ids and norm_in_pins[0][3]:
            fb_cps.append(self._stub_cp(in_var_ids[0]))
            fb_cps.append(self._stub_cp(contact_ids[-1]))
            for vid in in_var_ids[1:]:
                fb_cps.append(self._stub_cp(vid))
        else:
            fb_cps.append(self._stub_cp(contact_ids[-1]))
            for vid in in_var_ids:
                fb_cps.append(self._stub_cp(vid))

        if out_var_ids and norm_out_pins[0][3]:
            fb_cps.append(self._stub_cp(out_var_ids[0]))
            fb_cps.append(self._stub_cp(coil_id))
            for vid in out_var_ids[1:]:
                fb_cps.append(self._stub_cp(vid))
        else:
            fb_cps.append(self._stub_cp(coil_id))
            for vid in out_var_ids:
                fb_cps.append(self._stub_cp(vid))

        elements.append(
            f'<DiagramElement i:type="FunctionBlockElement">{self._empty_comment()}'
            f"<Id>{fb_id}</Id>"
            f'<ConnectionPoints z:Size="{len(fb_cps)}">' + "".join(fb_cps) + "</ConnectionPoints>"
            f"<Definition>{_xml_text(fb_def)}</Definition>"
            f"<IsUserDefinedType>false</IsUserDefinedType>"
            f"<Name>{_xml_text(fb_inst)}</Name>"
            f"</DiagramElement>"
        )

        # 6-7. Rails
        elements.extend(self._rails_xml(left_id, contact_ids[0], right_id, coil_id))
        fb_height = max(140.0, 50.0 + 28.0 * max(len(norm_in_pins) + 1, len(norm_out_pins) + 1))
        self._wrap_rung(rung_id, comment, elements, n_edges, height=fb_height)

    def add_move_rung(
        self,
        comment: str,
        in_var: str,
        out_var: str,
        data_type: str = "LREAL",
        *,
        contact_var: str = "P_On",
        contact_nc: bool = False,
    ) -> None:
        rung_id = self.next_guid()
        fn_id = self.next_guid()
        in_vid = self.next_guid()
        out_vid = self.next_guid()
        left_id = self.next_guid()
        right_id = self.next_guid()
        cid = self.next_guid()

        elements: list[str] = []
        n_edges = 0

        # 1. Contact
        c_in = self._edge_cp(
            is_input_cp=True,
            source_xml=self._ref_node("Source", left_id, is_input_conn=False),
        )
        n_edges += 1
        c_out = self._edge_cp(
            is_input_cp=False,
            target_xml=self._fn_ref_node(
                "Target",
                fn_id,
                is_input_conn=True,
                pin_name="EN",
                dtype="BOOL",
                power_pin=True,
            ),
        )
        n_edges += 1
        elements.append(self._contact_xml(cid, contact_var, nc=contact_nc, pos_edge=False, in_cp=c_in, out_cp=c_out))

        # 2. Input VariableElement
        in_cp = self._edge_cp(
            is_input_cp=False,
            target_xml=self._fn_ref_node(
                "Target",
                fn_id,
                is_input_conn=True,
                pin_name="In",
                dtype=data_type,
                power_pin=False,
            ),
            focusable=False,
        )
        n_edges += 1
        elements.append(self._var_element_xml(in_vid, in_var, in_cp))

        # 3. Output VariableElement
        out_cp = self._edge_cp(
            is_input_cp=True,
            source_xml=self._fn_ref_node(
                "Source",
                fn_id,
                is_input_conn=False,
                pin_name="Out",
                dtype=data_type,
                power_pin=False,
            ),
            focusable=False,
        )
        n_edges += 1
        elements.append(self._var_element_xml(out_vid, out_var, out_cp))

        # 4. FunctionElement (MOVE): CP0=stub EN, CP1=stub In, CP2=full ENO->RightPowerRail, CP3=stub Out
        eno_cp = (
            f'<ConnectionPoint i:type="FunctionConnectionPoint">'
            f'<Comment i:nil="true" />'
            f"<Id>00000000-0000-0000-0000-000000000000</Id>"
            f'<Edges z:Size="1"><ConnectionPointEdge>{self._empty_comment()}'
            f"<Id>00000000-0000-0000-0000-000000000000</Id>"
            f'<Source i:nil="true" />'
            f"{self._ref_node('Target', right_id, is_input_conn=True)}"
            f"<Focusable>true</Focusable>"
            f"</ConnectionPointEdge></Edges>"
            f"<IsInputConnection>false</IsInputConnection>"
            f"<CommentRowHeight>0</CommentRowHeight>"
            f"<DataType>BOOL</DataType>"
            f"<FallingEdge>false</FallingEdge>"
            f"<IsInOut>false</IsInOut>"
            f"<IsUserCreatedPin>false</IsUserCreatedPin>"
            f"<Name>ENO</Name>"
            f"<Negated>false</Negated>"
            f"<PowerPin>true</PowerPin>"
            f"<RisingEdge>false</RisingEdge>"
            f"<Virtual>false</Virtual>"
            f"</ConnectionPoint>"
        )
        n_edges += 1
        fn_cps = self._stub_cp(cid) + self._stub_cp(in_vid) + eno_cp + self._stub_cp(out_vid)
        elements.append(
            f'<DiagramElement i:type="FunctionElement">{self._empty_comment()}'
            f"<Id>{fn_id}</Id>"
            f'<ConnectionPoints z:Size="4">{fn_cps}</ConnectionPoints>'
            f"<IsPolynomial>false</IsPolynomial>"
            f"<IsUserDefinedType>false</IsUserDefinedType>"
            f"<Name>MOVE</Name>"
            f"</DiagramElement>"
        )

        # 5-6. Rails
        elements.extend(self._rails_xml(left_id, cid, right_id, fn_id))
        self._wrap_rung(rung_id, comment, elements, n_edges, height=81.4)

    def add_parallel_or_rung(
        self,
        comment: str,
        branches: list[list[tuple[str, ...]]],
        coil_var: str,
        *,
        post_contacts: list[tuple[str, ...]] | tuple[tuple[str, ...], ...] = (),
        set_coil: bool = False,
        reset_coil: bool = False,
        negated_coil: bool = False,
    ) -> None:
        """Experimental v1.30 XML parallel OR rung using ``<DiagramElement i:type="Connection">``.

        Note: Per ``docs/SMC2_LADDER_SPEC.md``, Sysmac Studio's v1.30->v1.40+ converter
        can drop wires when a Connection feeds a downstream Contact. Prefer pure-series +
        Set/Reset coils in v1.30 XML or ``NdjsonLadderBuilder`` (v1.40+) for production.
        """
        if len(branches) < 2 or any(not b for b in branches):
            raise Smc2Error("add_parallel_or_rung requires at least 2 non-empty branches.")

        rung_id = self.next_guid()
        coil_id = self.next_guid()
        left_id = self.next_guid()
        right_id = self.next_guid()
        conn_id = self.next_guid()

        norm_branches = [[_normalize_contact(c) for c in b] for b in branches]
        branch_ids = [[self.next_guid() for _ in b] for b in norm_branches]
        norm_post = [_normalize_contact(c) for c in post_contacts]
        post_ids = [self.next_guid() for _ in norm_post]

        elements: list[str] = []
        n_edges = 0

        for b_specs, b_ids in zip(norm_branches, branch_ids, strict=True):
            for idx, ((var_name, nc, pos_edge), cid) in enumerate(zip(b_specs, b_ids, strict=True)):
                if idx == 0:
                    in_cp = self._edge_cp(
                        is_input_cp=True,
                        source_xml=self._ref_node("Source", left_id, is_input_conn=False),
                    )
                    n_edges += 1
                else:
                    in_cp = self._stub_cp(b_ids[idx - 1])
                next_id = b_ids[idx + 1] if idx + 1 < len(b_ids) else conn_id
                out_cp = self._edge_cp(
                    is_input_cp=False,
                    target_xml=self._ref_node("Target", next_id, is_input_conn=True),
                )
                n_edges += 1
                elements.append(
                    self._contact_xml(cid, var_name, nc=nc, pos_edge=pos_edge, in_cp=in_cp, out_cp=out_cp)
                )

        # Match real Sysmac Studio v1.30 XML (parallel sample.smc2):
        # Connection holds STUBs only, downstream element owns the incoming EDGE (src=conn_id),
        # and Connection is serialized after RightPowerRail.
        conn_out_target = post_ids[0] if post_ids else coil_id
        conn_cps = "".join(self._stub_cp(b_ids[-1]) for b_ids in branch_ids) + self._stub_cp(conn_out_target)
        conn_xml = (
            f'<DiagramElement i:type="Connection">{self._empty_comment()}'
            f"<Id>{conn_id}</Id>"
            f'<ConnectionPoints z:Size="{len(branch_ids) + 1}">{conn_cps}</ConnectionPoints>'
            f"<Name />"
            f"</DiagramElement>"
        )

        for idx, ((var_name, nc, pos_edge), cid) in enumerate(zip(norm_post, post_ids, strict=True)):
            if idx == 0:
                in_cp = self._edge_cp(
                    is_input_cp=True,
                    source_xml=self._ref_node("Source", conn_id, is_input_conn=False),
                )
                n_edges += 1
            else:
                in_cp = self._stub_cp(post_ids[idx - 1])
            next_id = post_ids[idx + 1] if idx + 1 < len(post_ids) else coil_id
            out_cp = self._edge_cp(
                is_input_cp=False,
                target_xml=self._ref_node("Target", next_id, is_input_conn=True),
            )
            n_edges += 1
            elements.append(
                self._contact_xml(cid, var_name, nc=nc, pos_edge=pos_edge, in_cp=in_cp, out_cp=out_cp)
            )

        if post_ids:
            coil_in_cp = self._stub_cp(post_ids[-1])
        else:
            coil_in_cp = self._edge_cp(
                is_input_cp=True,
                source_xml=self._ref_node("Source", conn_id, is_input_conn=False),
            )
            n_edges += 1
        coil_out_cp = self._edge_cp(
            is_input_cp=False,
            target_xml=self._ref_node("Target", right_id, is_input_conn=True),
        )
        n_edges += 1
        elements.append(
            self._coil_xml(
                coil_id,
                coil_var,
                set_coil=set_coil,
                reset_coil=reset_coil,
                negated=negated_coil,
                in_cp=coil_in_cp,
                out_cp=coil_out_cp,
            )
        )

        # LeftPowerRail lists branch first-contact stubs in reverse order (verified against Sysmac Studio v1.30
        # parallel sample.smc2 and F7_Val_LD_Only_7.smc2).
        left_cps = "".join(self._stub_cp(b_ids[0]) for b_ids in reversed(branch_ids))
        elements.append(
            f'<DiagramElement i:type="LeftPowerRail">{self._empty_comment()}'
            f"<Id>{left_id}</Id>"
            f'<ConnectionPoints z:Size="{len(branch_ids)}">{left_cps}</ConnectionPoints>'
            f"<Name />"
            f"</DiagramElement>"
        )
        elements.append(
            f'<DiagramElement i:type="RightPowerRail">{self._empty_comment()}'
            f"<Id>{right_id}</Id>"
            f'<ConnectionPoints z:Size="1">{self._stub_cp(coil_id)}</ConnectionPoints>'
            f"<Name />"
            f"</DiagramElement>"
        )
        elements.append(conn_xml)
        self._wrap_rung(rung_id, comment, elements, n_edges, height=max(81.4, 42.0 * len(branch_ids)))

    def to_xml(self) -> str:
        last_id = self.next_guid()
        xml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<LadderDiagram xmlns:i="http://www.w3.org/2001/XMLSchema-instance" '
            'xmlns:z="http://schemas.microsoft.com/2003/10/Serialization/">'
            f"<ConsecutiveLastId>{last_id}</ConsecutiveLastId>"
            f'<Elements z:Size="{len(self._rungs)}">'
            + "".join(self._rungs)
            + "</Elements>"
            "<ReduceSizeFormat />"
            "</LadderDiagram>"
        )
        empty_comment_index = 0

        def intern_empty_comment(_match: re.Match[str]) -> str:
            nonlocal empty_comment_index
            empty_comment_index += 1
            if empty_comment_index == 1:
                return '<Comment z:Id="3" />'
            return '<Comment z:Ref="3" i:nil="true" />'

        return re.sub(
            r'<Comment z:(?:Id|Ref)="3"(?: i:nil="true")? />',
            intern_empty_comment,
            xml,
        )


class NdjsonLadderBuilder:
    """Builds Sysmac Studio v1.40–v1.60 NDJSON ladder sections (``CLs`` + ``VLs``).

    Each rung is emitted as a compact JSON line containing ``CMT``, ``LRI``, ``RRI``,
    ``CLs`` (explicit ``(X, Y)`` grid elements), and ``VLs`` (vertical branch wires).
    """

    def __init__(self) -> None:
        self._rungs: list[dict[str, Any]] = []

    def add_series_rung(
        self,
        comment: str,
        contacts: list[tuple[str, ...]],
        coil_var: str,
        *,
        set_coil: bool = False,
        reset_coil: bool = False,
        negated_coil: bool = False,
    ) -> None:
        if not contacts:
            raise Smc2Error("add_series_rung requires at least one contact.")
        cls: list[dict[str, Any]] = []
        for x, spec in enumerate(contacts):
            var_name, nc, pos_edge = _normalize_contact(spec)
            cls.append({"T": "C", "X": x, "Y": 0, "V": var_name, "NC": nc, "PE": pos_edge})
        coil_x = len(contacts)
        cls.append(
            {
                "T": "O",
                "X": coil_x,
                "Y": 0,
                "V": coil_var,
                "S": set_coil,
                "R": reset_coil,
                "N": negated_coil,
            }
        )
        self._rungs.append(
            {
                "CMT": comment,
                "LRI": {"X": 0, "Y": 0, "H": 1},
                "RRI": {"X": coil_x + 1, "Y": 0, "H": 1},
                "CLs": cls,
                "VLs": [],
            }
        )

    def add_parallel_or_rung(
        self,
        comment: str,
        branches: list[list[tuple[str, ...]]],
        coil_var: str,
        *,
        post_contacts: list[tuple[str, ...]] | tuple[tuple[str, ...], ...] = (),
        set_coil: bool = False,
        reset_coil: bool = False,
        negated_coil: bool = False,
    ) -> None:
        if len(branches) < 2 or any(not b for b in branches):
            raise Smc2Error("add_parallel_or_rung requires at least 2 non-empty branches.")
        cls: list[dict[str, Any]] = []
        branch_cols = max(len(b) for b in branches)
        for y, branch in enumerate(branches):
            for x, spec in enumerate(branch):
                var_name, nc, pos_edge = _normalize_contact(spec)
                cls.append({"T": "C", "X": x, "Y": y, "V": var_name, "NC": nc, "PE": pos_edge})

        max_y = len(branches) - 1
        vls: list[dict[str, int]] = [
            {"X": 0, "Y1": 0, "Y2": max_y},
            {"X": branch_cols, "Y1": 0, "Y2": max_y},
        ]
        cur_x = branch_cols
        for spec in post_contacts:
            var_name, nc, pos_edge = _normalize_contact(spec)
            cls.append({"T": "C", "X": cur_x, "Y": 0, "V": var_name, "NC": nc, "PE": pos_edge})
            cur_x += 1

        cls.append(
            {
                "T": "O",
                "X": cur_x,
                "Y": 0,
                "V": coil_var,
                "S": set_coil,
                "R": reset_coil,
                "N": negated_coil,
            }
        )
        self._rungs.append(
            {
                "CMT": comment,
                "LRI": {"X": 0, "Y": 0, "H": max_y + 1},
                "RRI": {"X": cur_x + 1, "Y": 0, "H": max_y + 1},
                "CLs": cls,
                "VLs": vls,
            }
        )

    def add_fb_rung(
        self,
        comment: str,
        contacts: list[tuple[str, ...]],
        fb_def: str,
        fb_inst: str,
        in_pins: list[tuple[str, ...]],
        out_pins: list[tuple[str, ...]],
        out_coil_var: str,
        *,
        in_power_pin: str = "Enable",
        out_power_pin: str = "Done",
    ) -> None:
        if not contacts:
            raise Smc2Error("add_fb_rung requires at least one contact.")
        cls: list[dict[str, Any]] = []
        for x, spec in enumerate(contacts):
            var_name, nc, pos_edge = _normalize_contact(spec)
            cls.append({"T": "C", "X": x, "Y": 0, "V": var_name, "NC": nc, "PE": pos_edge})
        fb_x = len(contacts)
        cls.append(
            {
                "T": "FB",
                "X": fb_x,
                "Y": 0,
                "D": fb_def,
                "I": fb_inst,
                "IPP": in_power_pin,
                "OPP": out_power_pin,
                "IN": [list(_normalize_pin(p)) for p in in_pins],
                "OUT": [list(_normalize_pin(p)) for p in out_pins],
            }
        )
        coil_x = fb_x + 1
        cls.append(
            {
                "T": "O",
                "X": coil_x,
                "Y": 0,
                "V": out_coil_var,
                "S": False,
                "R": False,
                "N": False,
            }
        )
        self._rungs.append(
            {
                "CMT": comment,
                "LRI": {"X": 0, "Y": 0, "H": 1},
                "RRI": {"X": coil_x + 1, "Y": 0, "H": 1},
                "CLs": cls,
                "VLs": [],
            }
        )

    def add_move_rung(
        self,
        comment: str,
        in_var: str,
        out_var: str,
        data_type: str = "LREAL",
        *,
        contact_var: str = "P_On",
        contact_nc: bool = False,
    ) -> None:
        cls: list[dict[str, Any]] = [
            {"T": "C", "X": 0, "Y": 0, "V": contact_var, "NC": contact_nc, "PE": False},
            {"T": "FN", "X": 1, "Y": 0, "D": "MOVE", "DT": data_type, "IN": in_var, "OUT": out_var},
        ]
        self._rungs.append(
            {
                "CMT": comment,
                "LRI": {"X": 0, "Y": 0, "H": 1},
                "RRI": {"X": 2, "Y": 0, "H": 1},
                "CLs": cls,
                "VLs": [],
            }
        )

    def to_ndjson(self) -> str:
        return "\n".join(json.dumps(r, separators=(",", ":")) for r in self._rungs) + "\n"

    @staticmethod
    def parse_ndjson(text: str) -> list[dict[str, Any]]:
        rungs: list[dict[str, Any]] = []
        for idx, line in enumerate(text.splitlines()):
            s = line.strip()
            if not s:
                continue
            obj = json.loads(s)
            if not isinstance(obj, dict) or "CLs" not in obj or "VLs" not in obj:
                raise Smc2Error(f"Invalid NDJSON ladder rung at line {idx + 1}")
            rungs.append(obj)
        return rungs


def is_slwd_text(text: str) -> bool:
    return text.lstrip().startswith("[SLWD ")


def _slwd_uses_kv_syntax(text: str) -> bool:
    for line in text.splitlines():
        if line.startswith("++") and "\tN=" in line:
            return True
        if line.startswith("+GN=") and "GVT=" in line:
            return True
    return False


def _parse_slwd_kv_line(line: str) -> dict[str, str]:
    tokens = line[2:].split("\t") if line.startswith("++") else line.split("\t")
    out: dict[str, str] = {}
    for tok in tokens:
        if "=" in tok:
            k, v = tok.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _parse_slwd_var_objects(text: str) -> tuple[str, list[Var]]:
    """Parse an ``[SLWD version=1.0]`` table into ``(primary_group, list[Var])``."""
    current_group = ""
    groups_seen: list[str] = []
    out: list[Var] = []
    pos = 0
    for raw_line in text.splitlines(keepends=True):
        line = raw_line.rstrip("\r\n")
        span = (pos, pos + len(line))
        pos += len(raw_line)
        if line.startswith("+GN="):
            current_group = line[4:].split("\t", 1)[0].strip()
            if current_group and current_group not in groups_seen:
                groups_seen.append(current_group)
            continue
        if not line or line.startswith(("[", "_", "+", ";")) and not line.startswith("++"):
            continue
        if line.startswith("++"):
            kv = _parse_slwd_kv_line(line)
            name = kv.get("N", "")
            dtype = kv.get("D", "")
            if not name or not dtype:
                continue
            grp = kv.get("G") or current_group
            pub = kv.get("NP") or kv.get("NPub") or "NoPublication"
            init = kv.get("IV", "")
            comment = kv.get("Com", "")
            is_ro = kv.get("RO", "") in ("1", "true", "TRUE")
            is_const = kv.get("Const", "") in ("1", "true", "TRUE")
            is_ret = kv.get("R", kv.get("Ret", "")) in ("1", "true", "TRUE")
            attrs: dict[str, str] = {
                "Name": name,
                "DataTypeName": dtype,
                "Address": kv.get("AT", ""),
                "InitialValue": init,
                "Comment": comment,
                "NetworkPublication": pub,
                "IsReadOnly": str(is_ro).lower(),
                "IsConstant": str(is_const).lower(),
                "Retained": str(is_ret).lower(),
                "Id": kv.get("Id", ""),
                "Group": grp,
            }
            out.append(
                Var(
                    name=name,
                    data_type=dtype,
                    publication=pub,
                    group=grp,
                    initial=init,
                    comment=comment,
                    is_system=name.startswith("_"),
                    span=span,
                    attrs=attrs,
                )
            )
            continue
        cols = line.split("\t")
        if len(cols) >= 2 and cols[0].strip():
            name = cols[0].strip()
            dtype = cols[1].strip()
            init = cols[2].strip() if len(cols) > 2 else ""
            pub = cols[6].strip() if len(cols) > 6 and cols[6].strip() else "NoPublication"
            comment = cols[7].strip() if len(cols) > 7 else ""
            attrs = {
                "Name": name,
                "DataTypeName": dtype,
                "InitialValue": init,
                "Comment": comment,
                "NetworkPublication": pub,
                "Group": current_group,
            }
            out.append(
                Var(
                    name=name,
                    data_type=dtype,
                    publication=pub,
                    group=current_group,
                    initial=init,
                    comment=comment,
                    is_system=name.startswith("_"),
                    span=span,
                    attrs=attrs,
                )
            )
    primary_group = "VAR_GLOBAL" if "VAR_GLOBAL" in groups_seen else (groups_seen[0] if groups_seen else "VAR")
    return primary_group, out


def parse_slwd_variables(text: str) -> list[dict[str, str]]:
    """Parse ``[SLWD version=1.0]`` variable tables (both ``++D=...`` KV and legacy TSV rows)."""
    _primary, vars_list = _parse_slwd_var_objects(text)
    return [
        {
            "Name": v.name,
            "Data Type": v.data_type,
            "Initial Value": v.initial,
            "Network Publish": v.publication,
            "Comment": v.comment,
            "Group": v.group,
        }
        for v in vars_list
    ]


def patch_slwd_variables(
    text: str,
    group_name: str,
    vars_to_add: list[dict[str, str]],
    *,
    update: bool = False,
) -> str:
    """Append (or update when ``update=True``) variables in ``+GN=<group_name>`` of an ``[SLWD version=1.0]`` file."""
    existing = {v["Name"].lower() for v in parse_slwd_variables(text)}
    lines = text.splitlines()
    nl = "\r\n" if "\r\n" in text else "\n"
    use_kv = _slwd_uses_kv_syntax(text)

    def _format_slwd_row(row: dict[str, str]) -> str:
        name = row["Name"]
        dtype = row["Data Type"]
        init = row.get("Initial Value", "")
        pub = row.get("Network Publish", "NoPublication")
        comment = row.get("Comment", "")
        if use_kv:
            parts = [f"++D={dtype}", f"N={name}"]
            if row.get("Address"):
                parts.append(f"AT={row['Address']}")
            if init:
                parts.append(f"IV={init}")
            if row.get("ReadOnly"):
                parts.append("RO=1")
            if row.get("Constant"):
                parts.append("Const=1")
            if pub and pub != "NoPublication":
                parts.append(f"NP={pub}")
            if comment:
                parts.append(f"Com={comment}")
            parts.append(f"G={group_name}")
            return "\t".join(parts)
        return f"{name}\t{dtype}\t{init}\t\tFALSE\tFALSE\t{pub}\t{comment}"

    rows_by_lower = {r["Name"].lower(): r for r in vars_to_add}
    if update:
        current_group = ""
        for idx, ln in enumerate(lines):
            if ln.startswith("+GN="):
                current_group = ln[4:].split("\t", 1)[0].strip()
                continue
            if not ln or (ln.startswith(("[", "_", "+", ";")) and not ln.startswith("++")):
                continue
            if current_group != group_name:
                continue
            if ln.startswith("++"):
                kv = _parse_slwd_kv_line(ln)
                key = kv.get("N", "").lower()
                if key in rows_by_lower:
                    row = rows_by_lower[key]
                    merged = dict(row)
                    merged.setdefault("Address", kv.get("AT", ""))
                    if kv.get("RO") == "1":
                        merged["ReadOnly"] = True
                    if kv.get("Const") == "1":
                        merged["Constant"] = True
                    lines[idx] = _format_slwd_row(merged)
                continue
            cols = ln.split("\t")
            key = cols[0].strip().lower()
            if key in rows_by_lower:
                row = rows_by_lower[key]
                while len(cols) < 8:
                    cols.append("")
                cols[0] = row["Name"]
                cols[1] = row["Data Type"]
                cols[2] = row.get("Initial Value", "")
                cols[6] = row.get("Network Publish", "NoPublication")
                cols[7] = row.get("Comment", "")
                lines[idx] = "\t".join(cols)

    new_lines: list[str] = []
    for row in vars_to_add:
        name = row["Name"]
        if name.lower() in existing:
            continue
        existing.add(name.lower())
        new_lines.append(_format_slwd_row(row))

    if not new_lines:
        return nl.join(lines) + nl if update else text

    target_hdr = f"+GN={group_name}"
    insert_idx: int | None = None
    in_group = False
    for idx, ln in enumerate(lines):
        if ln.startswith("+GN=") and ln[4:].split("\t", 1)[0].strip() == group_name:
            in_group = True
            insert_idx = idx + 1
            continue
        if in_group:
            if (ln.startswith("+GN=") or ln.startswith("_EN=")) and not ln.startswith("++"):
                insert_idx = idx
                break
            insert_idx = idx + 1

    if insert_idx is None:
        lines.append(target_hdr)
        lines.extend(new_lines)
    else:
        lines = lines[:insert_idx] + new_lines + lines[insert_idx:]
    return nl.join(lines) + nl


def remove_slwd_variables(
    text: str,
    group_name: str,
    names_to_remove: set[str],
) -> tuple[str, list[str]]:
    """Remove matching variables from ``+GN=<group_name>`` of an ``[SLWD version=1.0]`` file."""
    wanted = {n.lower() for n in names_to_remove}
    lines = text.splitlines()
    nl = "\r\n" if "\r\n" in text else "\n"
    current_group = ""
    kept: list[str] = []
    removed: list[str] = []
    for ln in lines:
        if ln.startswith("+GN="):
            current_group = ln[4:].split("\t", 1)[0].strip()
            kept.append(ln)
            continue
        if current_group == group_name and ln:
            if ln.startswith("++"):
                kv = _parse_slwd_kv_line(ln)
                var_name = kv.get("N", "")
                if var_name.lower() in wanted:
                    removed.append(var_name)
                    continue
            elif not ln.startswith(("[", "_", "+", ";")):
                cols = ln.split("\t")
                var_name = cols[0].strip()
                if var_name.lower() in wanted:
                    removed.append(var_name)
                    continue
        kept.append(ln)
    if not removed:
        return text, removed
    return nl.join(kept) + nl, removed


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
                    raw_text = raw.decode("utf-8-sig", errors="ignore")
                    raw_stripped = raw_text.lstrip()
                    if not raw_stripped or raw_stripped.startswith("[SLWD "):
                        continue
                    if raw_stripped.startswith('{"CMT"') or raw_stripped.startswith('{"CLs"'):
                        try:
                            NdjsonLadderBuilder.parse_ndjson(raw_text)
                        except (Smc2Error, ValueError, UnicodeDecodeError) as exc:
                            problems.append(f"malformed NDJSON ladder in {info.filename}: {exc}")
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


def audit_project(
    path: Path,
    motor_model: str = "R88M-K20030H-BS2",
    profile: str = "auto",
) -> list[dict[str, str]]:
    """Run an offline pre-transfer safety & readiness audit on an ``.smc2`` archive."""
    root_dir = Path(__file__).resolve().parent.parent
    for _p in (root_dir / "src", root_dir):
        if _p.is_dir() and str(_p) not in sys.path:
            sys.path.insert(0, str(_p))
    from g5_catalog import validate_motor_drive_pairing
    from smc2_reader import read_smc2
    from tag_profiles import TAG_PROFILES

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

    # 2. Profile resolution & SoftHMI Published Globals coverage
    tsv_main = root_dir / "sysmac_plc" / "TestLadder_GlobalVariables.tsv"
    test_tags = [r["Name"] for r in read_tsv(tsv_main)] if tsv_main.is_file() else []
    std_tags = list(TAG_PROFILES["Standard (HMI_*)"].values())
    sequence_tags = [name for name, _dtype, _initial, _comment in THREE_SERVO_SEQUENCE_GLOBALS]

    resolved_profile = profile
    if resolved_profile == "auto":
        std_hits = sum(1 for n in std_tags if n.lower() in pub_names)
        test_hits = sum(1 for n in test_tags if n.lower() in pub_names)
        sequence_hits = sum(1 for n in sequence_tags if n.lower() in pub_names)
        if sequence_hits > max(std_hits, test_hits):
            resolved_profile = "3-Servo Sequence"
        else:
            resolved_profile = "Standard (HMI_*)" if std_hits >= test_hits and std_hits > 0 else "Test Ladder (Section0)"

    if resolved_profile == "Standard (HMI_*)":
        expected_main = std_tags
    elif resolved_profile == "Test Ladder (Section0)":
        expected_main = test_tags
    elif resolved_profile == "3-Servo Sequence":
        expected_main = sequence_tags
    else:
        raise Smc2Error(f"Unknown audit profile '{profile}'.")

    if expected_main:
        missing_main = [n for n in expected_main if n.lower() not in pub_names]
        matched = len(expected_main) - len(missing_main)
        results.append(
            {
                "check": f"SoftHMI Published Globals ({resolved_profile})",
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
        is_program_entry = (
            "<LadderDiagram" in raw_txt
            or "<StructuredText" in raw_txt
            or "<Text>" in raw_txt
            or (raw_txt.lstrip().startswith("{") and '"CLs"' in raw_txt.lstrip()[:120])
        )
        if is_program_entry and re.search(r"(?<![0-9.])(?:100000000\.0|10000000\.0)(?![0-9])", raw_txt):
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
                "detail": f"{len(wired)}/{len(expected_main)} profile tags wired in PLC program"
                + ("" if not unwired else f" ({len(unwired)} published-only, e.g. {', '.join(unwired[:6])})"),
            }
        )

    # 5. Motor-Drive pairing check (all detected drives)
    summary = read_smc2(src)
    if summary.drives:
        pairing_msgs: list[str] = []
        all_ok = True
        for drv in summary.drives:
            ok_p, msg_p = validate_motor_drive_pairing(drv.model, motor_model)
            if not ok_p:
                all_ok = False
            pairing_msgs.append(f"{drv.model}: {msg_p}")
        results.append(
            {
                "check": "Motor-Drive Pairing",
                "status": "PASS" if all_ok else "WARN",
                "detail": "; ".join(pairing_msgs),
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

    # 6. POU Task Assignment & same-task MC_Axis* overlap (F7 Warning 64 / dual-owner check)
    pous = proj.pous()
    if pous:
        unassigned_pous = [p.name for p in pous if not p.tasks]
        task_axis_owners: dict[str, dict[str, list[str]]] = {}
        for p in pous:
            if not p.tasks:
                continue
            axes_used: set[str] = set()
            for entry_path, _bsub, _bname in p.body_entries:
                if not entry_path or entry_path not in proj.data:
                    continue
                raw_b = proj.data[entry_path]
                txt_b = raw_b.decode("utf-8-sig", errors="ignore")
                if "<LadderDiagram" in txt_b:
                    try:
                        b_root = _safe_xml_fromstring(raw_b)
                    except ET.ParseError:
                        continue
                    for el in b_root.findall(".//Variable"):
                        val = (el.text or "").strip()
                        if val:
                            base = val.split(".", 1)[0].split("[", 1)[0].strip()
                            if re.fullmatch(r"MC_Axis\w*", base):
                                axes_used.add(base)
                elif "<StructuredText" in txt_b or "<Text>" in txt_b:
                    st_txt = ""
                    try:
                        b_root = _safe_xml_fromstring(raw_b)
                        st_txt = "\n".join(
                            el.text for el in b_root.iter() if el.tag.rsplit("}", 1)[-1] == "Text" and el.text
                        )
                    except ET.ParseError:
                        st_txt = txt_b
                    cleaned_st = re.sub(r"\(\*.*?\*\)", " ", st_txt, flags=re.DOTALL)
                    cleaned_st = re.sub(r"//.*", " ", cleaned_st)
                    axes_used.update(re.findall(r"\bMC_Axis\w*\b", cleaned_st))
                elif txt_b.lstrip().startswith(('{"CMT"', '{"CLs"')):
                    axes_used.update(re.findall(r"\bMC_Axis\w*\b", txt_b))
            for tname in p.tasks:
                by_axis = task_axis_owners.setdefault(tname, {})
                for ax in axes_used:
                    owners = by_axis.setdefault(ax, [])
                    if p.name not in owners:
                        owners.append(p.name)

        axis_conflicts = [
            f"task '{tname}': {ax} referenced by {', '.join(owners)}"
            for tname, by_axis in sorted(task_axis_owners.items())
            for ax, owners in sorted(by_axis.items())
            if len(owners) > 1
        ]
        task_issues: list[str] = []
        if unassigned_pous:
            task_issues.append(f"unassigned POU(s): {', '.join(unassigned_pous)} (Sysmac F7 Warning 64)")
        task_issues.extend(axis_conflicts)
        results.append(
            {
                "check": "POU Task Assignment",
                "status": "PASS" if not task_issues else "WARN",
                "detail": "All Program POUs assigned to tasks without same-task MC_Axis* overlap."
                if not task_issues
                else "; ".join(task_issues),
            }
        )

    # 7. ST W502 4-parameter CheckReal syntax check
    st_scanned = 0
    bad_checkreal: list[str] = []
    for info in proj.infos:
        if not info.filename.lower().endswith(".xml"):
            continue
        raw_b = proj.data[info.filename]
        txt_b = raw_b.decode("utf-8-sig", errors="ignore")
        if "<StructuredText" not in txt_b and "<Text>" not in txt_b:
            continue
        st_bodies: list[str] = []
        try:
            st_root = _safe_xml_fromstring(raw_b)
            for el in st_root.iter():
                if el.tag.rsplit("}", 1)[-1] == "Text" and el.text:
                    st_bodies.append(el.text)
        except ET.ParseError:
            continue
        if not st_bodies:
            continue
        st_scanned += 1
        short_name = Path(info.filename).name
        for body in st_bodies:
            cleaned = re.sub(r"\(\*.*?\*\)", " ", body, flags=re.DOTALL)
            cleaned = re.sub(r"//.*", " ", cleaned)
            for m in re.finditer(r"\bCheckReal\s*\(", cleaned, re.IGNORECASE):
                depth = 1
                pos = m.end()
                while pos < len(cleaned) and depth > 0:
                    ch = cleaned[pos]
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                    pos += 1
                args_text = cleaned[m.end(): pos - 1]
                missing_pins = [
                    pin
                    for pin in ("Nan", "PosInfinite", "NegInfinite")
                    if not re.search(rf"\b{pin}\s*=>", args_text, re.IGNORECASE)
                ]
                if missing_pins:
                    bad_checkreal.append(
                        f"{short_name}: CheckReal(...) missing {', '.join(missing_pins)}"
                    )
                    break

    if st_scanned > 0:
        results.append(
            {
                "check": "ST W502 CheckReal Syntax",
                "status": "PASS" if not bad_checkreal else "WARN",
                "detail": "All CheckReal(...) calls use Omron W502 4-parameter syntax."
                if not bad_checkreal
                else "; ".join(bad_checkreal)
                + " (use Omron W502 4-parameter syntax: CheckReal(In := ..., Nan => ..., PosInfinite => ..., NegInfinite => ...))",
            }
        )
    return results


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


def _format_compact_number(value: float) -> str:
    if not math.isfinite(value):
        raise Smc2Error(f"Numeric value must be finite (got {value!r}).")
    if value == int(value):
        return str(int(value))
    return f"{value:.12g}"


def _parse_axis_number(value: str | float, label: str, *, require_positive: bool = False) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise Smc2Error(f"Invalid numeric value for {label}: {value!r}") from exc
    if not math.isfinite(num):
        raise Smc2Error(f"{label} must be finite (got {value!r}).")
    if require_positive and num <= 0:
        raise Smc2Error(f"{label} must be > 0 (got {value!r}).")
    return num


def _set_axis_xml_field(
    xml_text: str,
    tag: str,
    *,
    current_value: str | None = None,
    is_enabled: bool | None = None,
) -> tuple[str, bool]:
    """Update ``<CurrentValue>`` and/or ``<IsEnabled>`` inside ``<tag>...</tag>`` textually."""
    pattern = re.compile(rf"(<{re.escape(tag)}\b[^>]*>)(.*?)(</{re.escape(tag)}>)", re.DOTALL)
    m = pattern.search(xml_text)
    if not m:
        return xml_text, False
    body = m.group(2)
    changed = False
    if current_value is not None:
        esc = _xml_text(current_value)
        cv_re = re.compile(r"(<CurrentValue>)(.*?)(</CurrentValue>|<CurrentValue\s*/>)", re.DOTALL)
        if cv_re.search(body):
            new_body = cv_re.sub(lambda cm: f"{cm.group(1)}{esc}</CurrentValue>", body, count=1)
        else:
            cv_self = re.compile(r"<CurrentValue\s*/>")
            if not cv_self.search(body):
                return xml_text, False
            new_body = cv_self.sub(f"<CurrentValue>{esc}</CurrentValue>", body, count=1)
        if new_body != body:
            body = new_body
            changed = True
    if is_enabled is not None:
        en_str = "true" if is_enabled else "false"
        en_re = re.compile(r"(<IsEnabled>)(?:true|false)(</IsEnabled>)")
        if en_re.search(body):
            new_body = en_re.sub(rf"\g<1>{en_str}\g<2>", body, count=1)
            if new_body != body:
                body = new_body
                changed = True
    if not changed:
        return xml_text, False
    return xml_text[: m.start(2)] + body + xml_text[m.end(2):], True


def _get_axis_xml_value(xml_text: str, tag: str) -> str:
    pattern = re.compile(rf"<{re.escape(tag)}\b[^>]*>(.*?)</{re.escape(tag)}>", re.DOTALL)
    m = pattern.search(xml_text)
    if not m:
        return ""
    cv = re.search(r"<CurrentValue>(.*?)</CurrentValue>", m.group(1), re.DOTALL)
    return html.unescape(cv.group(1).strip()) if cv else ""


def _get_axis_xml_options(xml_text: str, tag: str) -> list[str]:
    pattern = re.compile(rf"<{re.escape(tag)}\b[^>]*>(.*?)</{re.escape(tag)}>", re.DOTALL)
    m = pattern.search(xml_text)
    if not m:
        return []
    return [html.unescape(opt.strip()) for opt in re.findall(r"<Option>(.*?)</Option>", m.group(1), re.DOTALL)]


def _apply_axis_xml_updates(
    xml_text: str,
    *,
    unit: str | None = None,
    pulses_per_rev: str | float | None = None,
    travel_per_rev: str | float | None = None,
    max_vel: str | float | None = None,
    max_jog_vel: str | float | None = None,
    max_accel: str | float | None = None,
    max_decel: str | float | None = None,
    max_torque_pos: str | float | None = None,
    max_torque_neg: str | float | None = None,
    soft_limit_mode: str | None = None,
    soft_limit_pos: str | float | None = None,
    soft_limit_neg: str | float | None = None,
    homing_mode: str | None = None,
    homing_vel: str | float | None = None,
    count_mode: str | None = None,
    axis_type: str | None = None,
    use_axis: str | None = None,
) -> tuple[str, list[str]]:
    """Apply validated settings changes to an axis XML document, returning ``(xml, log)``."""
    log: list[str] = []
    text = xml_text

    def _set(tag: str, val: str, desc: str | None = None, *, is_enabled: bool | None = None) -> None:
        nonlocal text
        new_text, ok = _set_axis_xml_field(text, tag, current_value=val, is_enabled=is_enabled)
        if ok:
            text = new_text
            log.append(desc or f"{tag} -> {val}")

    if unit is not None:
        unit_key = unit.strip().lower()
        if unit_key not in _AXIS_UNIT_NAME_TO_ENUM:
            raise Smc2Error(
                f"Invalid unit '{unit}'. Expected one of: {', '.join(_AXIS_UNIT_NAME_TO_ENUM)}."
            )
        unit_enum = _AXIS_UNIT_NAME_TO_ENUM[unit_key]
        unit_tag = "NexAxisUnitsConversion" if "<NexAxisUnitsConversion>" in text else "NexAxisUnit"
        _set(unit_tag, unit_enum, f"unit -> {unit_key} ({unit_enum})")
        for label_tag, fmt in _AXIS_UNIT_VALUE2_TAGS:
            new_text, ok = _set_axis_xml_field(text, label_tag, current_value=fmt.format(unit=unit_key))
            if ok:
                text = new_text

    ppr_num: float | None = None
    tpr_num: float | None = None
    if pulses_per_rev is not None:
        ppr_num = _parse_axis_number(pulses_per_rev, "--pulses-per-rev", require_positive=True)
        _set("NexAxisUnitsNumerator", _format_compact_number(ppr_num), f"pulses_per_rev -> {_format_compact_number(ppr_num)}")
    if travel_per_rev is not None:
        tpr_num = _parse_axis_number(travel_per_rev, "--travel-per-rev", require_positive=True)
        _set("NexAxisUnitsDenominator", _format_compact_number(tpr_num), f"travel_per_rev -> {_format_compact_number(tpr_num)}")
    if ppr_num is not None or tpr_num is not None:
        eff_ppr = ppr_num if ppr_num is not None else _parse_axis_number(
            _get_axis_xml_value(text, "NexAxisUnitsNumerator") or "1",
            "NexAxisUnitsNumerator",
            require_positive=True,
        )
        eff_tpr = tpr_num if tpr_num is not None else _parse_axis_number(
            _get_axis_xml_value(text, "NexAxisUnitsDenominator") or "1",
            "NexAxisUnitsDenominator",
            require_positive=True,
        )
        ratio_str = _format_compact_number(eff_tpr / eff_ppr)
        _set("NexAxisPulseDenominator", ratio_str, f"pulse_denominator -> {ratio_str}")

    if max_vel is not None:
        v = _parse_axis_number(max_vel, "--max-vel", require_positive=True)
        _set("NexAxisMaxVelocity", _format_compact_number(v), f"max_vel -> {_format_compact_number(v)}")
    if max_jog_vel is not None:
        v = _parse_axis_number(max_jog_vel, "--max-jog-vel", require_positive=True)
        _set("NexAxisMaxJogVelocity", _format_compact_number(v), f"max_jog_vel -> {_format_compact_number(v)}")
    if max_accel is not None:
        v = _parse_axis_number(max_accel, "--max-accel")
        if v < 0:
            raise Smc2Error(f"--max-accel must be >= 0 (got {max_accel!r}).")
        _set("NexAxisMaxAcceleration", _format_compact_number(v), f"max_accel -> {_format_compact_number(v)}")
    if max_decel is not None:
        v = _parse_axis_number(max_decel, "--max-decel")
        if v < 0:
            raise Smc2Error(f"--max-decel must be >= 0 (got {max_decel!r}).")
        _set("NexAxisMaxDeceleration", _format_compact_number(v), f"max_decel -> {_format_compact_number(v)}")
    if max_torque_pos is not None:
        v = _parse_axis_number(max_torque_pos, "--max-torque-pos", require_positive=True)
        _set("NexAxisMaxPositiveTorqueLimit", _format_compact_number(v), f"max_torque_pos -> {_format_compact_number(v)}")
    if max_torque_neg is not None:
        v = _parse_axis_number(max_torque_neg, "--max-torque-neg", require_positive=True)
        _set("NexAxisMaxNegativeTorqueLimit", _format_compact_number(v), f"max_torque_neg -> {_format_compact_number(v)}")

    if soft_limit_mode is not None:
        sl_key = soft_limit_mode.strip()
        if sl_key.lower() in _AXIS_SOFT_LIMIT_NAME_TO_ENUM:
            sl_enum = _AXIS_SOFT_LIMIT_NAME_TO_ENUM[sl_key.lower()]
        elif sl_key in _AXIS_SOFT_LIMIT_ENUM_TO_NAME:
            sl_enum = sl_key
        else:
            valid = ", ".join(list(_AXIS_SOFT_LIMIT_NAME_TO_ENUM) + list(_AXIS_SOFT_LIMIT_ENUM_TO_NAME))
            raise Smc2Error(f"Invalid --soft-limit-mode '{soft_limit_mode}'. Expected: {valid}.")
        _set("NexAxisSoftwareLimitMode", sl_enum, f"soft_limit_mode -> {sl_enum}")
        enable_limits = sl_enum != "NexAxisInvalid"
        for lim_tag in ("NexAxisPositiveSoftwareLimit", "NexAxisNegativeSoftwareLimit"):
            new_text, ok = _set_axis_xml_field(text, lim_tag, is_enabled=enable_limits)
            if ok:
                text = new_text
                log.append(f"{lim_tag}.IsEnabled -> {str(enable_limits).lower()}")

    if soft_limit_pos is not None:
        v = _parse_axis_number(soft_limit_pos, "--soft-limit-pos")
        _set("NexAxisPositiveSoftwareLimit", _format_compact_number(v), f"soft_limit_pos -> {_format_compact_number(v)}")
    if soft_limit_neg is not None:
        v = _parse_axis_number(soft_limit_neg, "--soft-limit-neg")
        _set("NexAxisNegativeSoftwareLimit", _format_compact_number(v), f"soft_limit_neg -> {_format_compact_number(v)}")

    if homing_mode is not None:
        hm = homing_mode.strip()
        opts = _get_axis_xml_options(text, "NexAxisHomingMode")
        if opts and hm not in opts and hm != "OriginPreset":
            raise Smc2Error(
                f"Invalid --homing-mode '{homing_mode}'. Valid options: {', '.join(opts)}."
            )
        _set("NexAxisHomingMode", hm, f"homing_mode -> {hm}")
    if homing_vel is not None:
        v = _parse_axis_number(homing_vel, "--homing-vel", require_positive=True)
        _set("NexAxisHomingVelocity", _format_compact_number(v), f"homing_vel -> {_format_compact_number(v)}")

    if count_mode is not None:
        cm_key = count_mode.strip().lower()
        if cm_key not in _AXIS_COUNT_MODE_NAME_TO_ENUM:
            raise Smc2Error(
                f"Invalid --count-mode '{count_mode}'. Expected: {', '.join(_AXIS_COUNT_MODE_NAME_TO_ENUM)}."
            )
        cm_enum = _AXIS_COUNT_MODE_NAME_TO_ENUM[cm_key]
        _set("NexAxisCountMode", cm_enum, f"count_mode -> {cm_key} ({cm_enum})")

    if axis_type is not None:
        at_key = axis_type.strip().lower()
        if at_key not in _AXIS_TYPE_NAME_TO_ENUM:
            raise Smc2Error(
                f"Invalid --axis-type '{axis_type}'. Expected: {', '.join(_AXIS_TYPE_NAME_TO_ENUM)}."
            )
        at_enum = _AXIS_TYPE_NAME_TO_ENUM[at_key]
        _set("NexAxisAxisType", at_enum, f"axis_type -> {at_key} ({at_enum})")

    if use_axis is not None:
        ua_key = use_axis.strip().lower()
        if ua_key not in _AXIS_USE_NAME_TO_ENUM:
            raise Smc2Error(
                f"Invalid --use-axis '{use_axis}'. Expected: {', '.join(_AXIS_USE_NAME_TO_ENUM)}."
            )
        ua_enum = _AXIS_USE_NAME_TO_ENUM[ua_key]
        _set("NexAxisUseAxis", ua_enum, f"use_axis -> {ua_key} ({ua_enum})")

    return text, log


def op_set_axis(
    proj: Project,
    axis_name: str,
    *,
    unit: str | None = None,
    pulses_per_rev: str | float | None = None,
    travel_per_rev: str | float | None = None,
    max_vel: str | float | None = None,
    max_jog_vel: str | float | None = None,
    max_accel: str | float | None = None,
    max_decel: str | float | None = None,
    max_torque_pos: str | float | None = None,
    max_torque_neg: str | float | None = None,
    soft_limit_mode: str | None = None,
    soft_limit_pos: str | float | None = None,
    soft_limit_neg: str | float | None = None,
    homing_mode: str | None = None,
    homing_vel: str | float | None = None,
    count_mode: str | None = None,
    axis_type: str | None = None,
    use_axis: str | None = None,
) -> list[str]:
    """Update one or more settings on an existing axis XML entry."""
    options = (
        unit,
        pulses_per_rev,
        travel_per_rev,
        max_vel,
        max_jog_vel,
        max_accel,
        max_decel,
        max_torque_pos,
        max_torque_neg,
        soft_limit_mode,
        soft_limit_pos,
        soft_limit_neg,
        homing_mode,
        homing_vel,
        count_mode,
        axis_type,
        use_axis,
    )
    if all(v is None for v in options):
        raise Smc2Error("Specify at least one setting flag for set-axis.")

    axes = proj.axes()
    target = next((a for a in axes if a.name.lower() == axis_name.strip().lower()), None)
    if target is None:
        avail = ", ".join(a.name for a in axes) if axes else "none"
        raise Smc2Error(f"Axis '{axis_name}' not found. Available: {avail}.")

    all_entries = dict(proj._iter_entries())
    raw = all_entries.get(target.xml_entry)
    if raw is None:
        raise Smc2Error(f"Axis XML entry '{target.xml_entry}' not found in archive.")
    bom = raw.startswith(b"\xef\xbb\xbf")
    xml_text = raw.decode("utf-8-sig")

    updated, log = _apply_axis_xml_updates(
        xml_text,
        unit=unit,
        pulses_per_rev=pulses_per_rev,
        travel_per_rev=travel_per_rev,
        max_vel=max_vel,
        max_jog_vel=max_jog_vel,
        max_accel=max_accel,
        max_decel=max_decel,
        max_torque_pos=max_torque_pos,
        max_torque_neg=max_torque_neg,
        soft_limit_mode=soft_limit_mode,
        soft_limit_pos=soft_limit_pos,
        soft_limit_neg=soft_limit_neg,
        homing_mode=homing_mode,
        homing_vel=homing_vel,
        count_mode=count_mode,
        axis_type=axis_type,
        use_axis=use_axis,
    )
    out_bytes = (b"\xef\xbb\xbf" if bom else b"") + updated.encode("utf-8")
    try:
        _safe_xml_fromstring(out_bytes)
    except ET.ParseError as exc:
        raise Smc2Error(f"Refusing to write malformed axis XML ({target.xml_entry}): {exc}") from exc
    if target.xml_entry in proj.added:
        proj.added[target.xml_entry] = out_bytes
    else:
        proj.edited[target.xml_entry] = out_bytes
    return [f"axis {target.name}: {line}" for line in (log or ["no values changed"])]


def op_add_axis(
    proj: Project,
    axis_name: str,
    *,
    axis_number: int | None = None,
    from_axis: str | None = None,
    axis_type: str = "virtual-servo",
    output_device: str | None = None,
    unit: str | None = None,
    pulses_per_rev: str | float | None = None,
    travel_per_rev: str | float | None = None,
    max_vel: str | float | None = None,
    max_jog_vel: str | float | None = None,
    soft_limit_mode: str | None = None,
    soft_limit_pos: str | float | None = None,
    soft_limit_neg: str | float | None = None,
    homing_mode: str | None = None,
    count_mode: str | None = None,
) -> list[str]:
    """Create a new virtual (or cloned) axis across ``.oem``, axis XML, VariablesData, and ``VAR_GLOBAL``."""
    if not _is_valid_ident(axis_name):
        raise Smc2Error(f"Invalid axis name '{axis_name}'.")
    at_key = axis_type.strip().lower()
    if at_key not in _AXIS_TYPE_NAME_TO_ENUM:
        raise Smc2Error(
            f"Invalid --axis-type '{axis_type}'. Expected: {', '.join(_AXIS_TYPE_NAME_TO_ENUM)}."
        )
    if at_key in ("servo", "encoder") and not output_device:
        raise Smc2Error(
            f"Creating a physical '{at_key}' axis requires --output-device <uuid>. "
            "Physical EtherCAT slave binding must be done in Sysmac Studio."
        )

    existing_axes = proj.axes()
    if any(a.name.lower() == axis_name.lower() for a in existing_axes):
        raise Smc2Error(f"Axis '{axis_name}' already exists in .oem.")

    if not any(t.is_global for t in proj.tables()):
        raise Smc2Error("XML VAR_GLOBAL table is required for add-axis ([SLWD] global tables are not supported).")
    gtable = proj.global_table()
    if any(v.name.lower() == axis_name.lower() for v in gtable.vars):
        raise Smc2Error(f"Global variable '{axis_name}' already exists in VAR_GLOBAL.")

    oem_path, oem_raw = proj._oem_entry()
    oem_bom = oem_raw.startswith(b"\xef\xbb\xbf")
    oem_text = oem_raw.decode("utf-8-sig")
    oem_dir = oem_path.rsplit("/", 1)[0] if "/" in oem_path else ""

    axes_root_span = _find_entity_span(oem_text, "AxesRootEntity")
    if axes_root_span is None:
        raise Smc2Error('No <Entity type="AxesRootEntity"> found in .oem.')
    if not existing_axes:
        raise Smc2Error("No template axis found in AxesRootEntity to clone.")

    root_id_m = re.search(r'\bid="([^"]+)"', oem_text[axes_root_span[0]: axes_root_span[1]])
    if not root_id_m:
        raise Smc2Error("AxesRootEntity in .oem is missing an id attribute.")
    axes_root_id = root_id_m.group(1)

    if from_axis:
        tpl_axis = next((a for a in existing_axes if a.name.lower() == from_axis.strip().lower()), None)
        if tpl_axis is None:
            avail = ", ".join(a.name for a in existing_axes)
            raise Smc2Error(f"Template axis '{from_axis}' not found. Available: {avail}.")
    else:
        tpl_axis = existing_axes[0]

    used_numbers = {a.axis_number for a in existing_axes}
    if axis_number is None:
        chosen_num = next((n for n in range(64) if n not in used_numbers), None)
        if chosen_num is None:
            raise Smc2Error("All axis numbers 0..63 are already in use.")
    else:
        if not (0 <= axis_number <= 63):
            raise Smc2Error(f"--axis-number must be between 0 and 63 (got {axis_number}).")
        if axis_number in used_numbers:
            raise Smc2Error(f"Axis number {axis_number} is already in use.")
        chosen_num = axis_number

    all_entries = dict(proj._iter_entries())
    tpl_raw = all_entries.get(tpl_axis.xml_entry)
    if tpl_raw is None:
        raise Smc2Error(f"Template axis XML '{tpl_axis.xml_entry}' not found in archive.")
    tpl_bom = tpl_raw.startswith(b"\xef\xbb\xbf")
    cloned_xml = tpl_raw.decode("utf-8-sig")

    # Apply identity, type, and output-device bindings
    cloned_xml, _ = _set_axis_xml_field(cloned_xml, "NexAxisAxisNumber", current_value=str(chosen_num))
    cloned_xml, _ = _set_axis_xml_field(
        cloned_xml, "NexAxisAxisType", current_value=_AXIS_TYPE_NAME_TO_ENUM[at_key]
    )
    if at_key in ("virtual-servo", "virtual-encoder"):
        cloned_xml, _ = _set_axis_xml_field(cloned_xml, "NexAxisOutputDevice1", current_value="")
        cloned_xml, _ = _set_axis_xml_field(cloned_xml, "UsedPDONumber", current_value="0")
    elif output_device:
        cloned_xml, _ = _set_axis_xml_field(cloned_xml, "NexAxisOutputDevice1", current_value=output_device)

    cloned_xml, override_log = _apply_axis_xml_updates(
        cloned_xml,
        unit=unit,
        pulses_per_rev=pulses_per_rev,
        travel_per_rev=travel_per_rev,
        max_vel=max_vel,
        max_jog_vel=max_jog_vel,
        soft_limit_mode=soft_limit_mode,
        soft_limit_pos=soft_limit_pos,
        soft_limit_neg=soft_limit_neg,
        homing_mode=homing_mode,
        count_mode=count_mode,
    )

    used_ids = _collect_all_guids(proj)
    new_axis_id = _fresh_uuid(used_ids)
    new_track_id = _fresh_uuid(used_ids)
    new_var_id = _fresh_uuid(used_ids)
    now_str = datetime.now().strftime("%m/%d/%Y %H:%M:%S")

    # 1) Add new axis XML entry
    new_axis_entry = f"{oem_dir}/{new_axis_id}.xml" if oem_dir else f"{new_axis_id}.xml"
    new_axis_bytes = (b"\xef\xbb\xbf" if tpl_bom else b"") + cloned_xml.encode("utf-8")
    try:
        _safe_xml_fromstring(new_axis_bytes)
    except ET.ParseError as exc:
        raise Smc2Error(f"Generated malformed axis XML: {exc}") from exc
    proj.added[new_axis_entry] = new_axis_bytes

    # 2) Append AxisSettingEntity under AxesRootEntity/ChildEntities in .oem
    ax_entity_xml = (
        f'<Entity type="AxisSettingEntity" subtype="" id="{new_axis_id}" name="{_attr(axis_name)}" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" '
        f'trackingId="{new_track_id}" DN="{_attr(axis_name)} ({chosen_num})">\n'
        f"  <AccessInfos />\n"
        f"  <ChildEntities />\n"
        f"</Entity>"
    )
    oem_text = _insert_into_child_entities(oem_text, axes_root_span, ax_entity_xml)
    _store_oem(proj, oem_path, oem_text, oem_bom)

    # 3) Append <Entity EntityName=... VariableId=... /> to <VariablesData> in {axes_root_id}.xml
    vdata_entry = f"{oem_dir}/{axes_root_id}.xml" if oem_dir else f"{axes_root_id}.xml"
    vdata_raw = all_entries.get(vdata_entry)
    if vdata_raw is None:
        if not gtable.is_slwd:
            raise Smc2Error(f"AxesRootEntity VariablesData entry '{vdata_entry}' not found in archive.")
    else:
        vdata_bom = vdata_raw.startswith(b"\xef\xbb\xbf")
        vdata_text = vdata_raw.decode("utf-8-sig")
        vdata_nl = "\r\n" if "\r\n" in vdata_text else "\n"
        vdata_close = vdata_text.rfind("</VariablesData>")
        if vdata_close == -1:
            raise Smc2Error(f"Malformed VariablesData XML (missing </VariablesData>) in {vdata_entry}.")
        vdata_line = f'  <Entity EntityName="{_attr(axis_name)}" VariableId="{new_var_id}" />{vdata_nl}'
        vdata_updated = vdata_text[:vdata_close] + vdata_line + vdata_text[vdata_close:]
        vdata_bytes = (b"\xef\xbb\xbf" if vdata_bom else b"") + vdata_updated.encode("utf-8")
        try:
            _safe_xml_fromstring(vdata_bytes)
        except ET.ParseError as exc:
            raise Smc2Error(f"Generated malformed VariablesData XML ({vdata_entry}): {exc}") from exc
        proj.edited[vdata_entry] = vdata_bytes

    # 4) Insert _sAXIS_REF global variable into VAR_GLOBAL (XML or [SLWD])
    if gtable.is_slwd:
        axis_row = {
            "Name": axis_name,
            "Data Type": "_sAXIS_REF",
            "Address": f"MC://_MC_AX[{chosen_num}]",
            "ReadOnly": True,
            "Constant": True,
            "Network Publish": "NoPublication",
        }
        patched_g = patch_slwd_variables(gtable.text, "VAR_GLOBAL", [axis_row])
        proj._store(gtable, patched_g)
    else:
        var_elem = (
            f'<Variable DataTypeName="_sAXIS_REF" Name="{_attr(axis_name)}" '
            f'Address="MC://_MC_AX[{chosen_num}]" Length="" Retained="false" InitialValue="" '
            f'Comment="" NetworkPublication="NoPublication" IsReadOnlyNetwork="false" Edge="NoEdge" '
            f'Id="{new_var_id}" Order="" IsControllerVariable="false" IsReadOnly="true" '
            f'IsConstant="true" Group="VAR_GLOBAL" IsAddedInOnlineEdit="false" '
            f'InitialValueArrayLength="" />'
        )
        gtext = _insert_xml_var_into_group(gtable.text, "VAR_GLOBAL", var_elem, gtable.vars, gtable.entry)
        proj._store(gtable, gtext)

    log = [
        f"added axis {axis_name} (num={chosen_num}, type={at_key}, cloned={tpl_axis.name}, xml={new_axis_id}.xml)",
        f"added VAR_GLOBAL {axis_name} (_sAXIS_REF, Address=MC://_MC_AX[{chosen_num}])",
    ]
    log.extend(f"  {line}" for line in override_log)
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


_SMC2_EXPLICIT_VERSION_RE = re.compile(r"(?i)(?:^|[\s_-])v(\d+(?:[._-]\d+)*)$")
_SMC2_BARE_EDIT_RE = re.compile(r"[_-](\d+)$")


def parse_smc2_sample_name(path: Path) -> tuple[str, str, tuple[int, ...]]:
    """Return (base name, displayed version, sortable version) for an SMC2 filename."""
    stem = path.stem

    match = _SMC2_EXPLICIT_VERSION_RE.search(stem)
    if match:
        base = stem[: match.start()].rstrip(" _-")
        version_text = match.group(1)
        version = tuple(int(part) for part in re.split(r"[._-]", version_text))
        return base, "v" + version_text, version

    match = _SMC2_BARE_EDIT_RE.search(stem)
    if match:
        base = stem[: match.start()].rstrip(" _-")
        version_text = match.group(1)
        return base, "edit " + version_text, (int(version_text),)

    return stem, "", (0,)


def catalog_smc2_directory(directory: Path) -> list[dict[str, Any]]:
    if not directory.is_dir():
        raise Smc2Error(f"Directory not found: {directory}")

    grouped: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(directory.glob("*.smc2"), key=lambda item: item.name.lower()):
        base, version_text, version_rank = parse_smc2_sample_name(path)
        entry = {
            "path": path,
            "base": base,
            "version": version_text,
            "rank": version_rank,
        }
        grouped.setdefault(base, []).append(entry)

    catalog: list[dict[str, Any]] = []
    for _base, entries in sorted(grouped.items(), key=lambda item: item[0].lower()):
        latest = max(entries, key=lambda entry: entry["rank"])
        for entry in entries:
            entry["latest"] = entry["path"] == latest["path"]
            catalog.append(entry)
    return catalog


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
