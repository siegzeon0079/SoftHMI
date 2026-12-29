"""Core data models, XML/ZIP safety helpers, and ``Project`` archive wrapper."""

from __future__ import annotations

import html
import re
import zipfile
from dataclasses import dataclass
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

    def __init__(self, path: Path, *, skip_cad_payloads: bool = False) -> None:
        if not path.is_file():
            raise Smc2Error(f"File not found: {path}")
        self.path = path
        self._skip_cad_payloads = bool(skip_cad_payloads)
        try:
            with zipfile.ZipFile(path) as zf:
                self.infos = zf.infolist()
                self.data = {}
                total_bytes = 0
                for i in self.infos:
                    low_name = i.filename.lower()
                    if self._skip_cad_payloads and low_name.endswith((".obj", ".mtl", ".extobj", ".hulobj")):
                        continue
                    if low_name.endswith(".xml"):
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
        self._oem_pou_map_cache: tuple[tuple[bytes, ...], dict[str, str]] | None = None
        self._table_cache: dict[str, tuple[bytes, VarTable | None]] = {}

    def _iter_entries(self) -> list[tuple[str, bytes]]:
        entries: list[tuple[str, bytes]] = []
        for info in self.infos:
            name = info.filename
            if name in self.removed:
                continue
            raw = self.edited.get(name, self.data.get(name))
            if raw is None:
                continue
            entries.append((name, raw))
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
        oem_raws: list[bytes] = []
        for info in self.infos:
            if not info.filename.lower().endswith(".oem"):
                continue
            oem_raws.append(self.edited.get(info.filename, self.data[info.filename]))
        if (
            self._oem_pou_map_cache is not None
            and len(self._oem_pou_map_cache[0]) == len(oem_raws)
            and all(a is b for a, b in zip(self._oem_pou_map_cache[0], oem_raws, strict=True))
        ):
            return self._oem_pou_map_cache[1]
        mapping: dict[str, str] = {}
        for raw in oem_raws:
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
        self._oem_pou_map_cache = (tuple(oem_raws), mapping)
        return mapping

    def tables(self) -> list[VarTable]:
        id_to_pou = self._oem_var_table_to_pou()
        tables: list[VarTable] = []
        for name, raw in self._iter_entries():
            if not name.lower().endswith((".xml", ".slwd")):
                continue
            cached = self._table_cache.get(name)
            if cached is not None and cached[0] is raw:
                ct = cached[1]
                if ct is not None:
                    pou_name = "" if ct.is_global else id_to_pou.get(Path(name).stem.lower(), "")
                    tables.append(
                        VarTable(
                            ct.entry,
                            ct.group,
                            ct.is_global,
                            ct.text,
                            ct.bom,
                            list(ct.vars),
                            pou_name=pou_name,
                            is_slwd=ct.is_slwd,
                        )
                    )
                continue
            bom = raw.startswith(b"\xef\xbb\xbf")
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                self._table_cache[name] = (raw, None)
                continue
            from .slwd import _parse_slwd_var_objects, is_slwd_text

            if is_slwd_text(text) and "_EN=Variables" in text:
                primary_group, slwd_vars = _parse_slwd_var_objects(text)
                is_global = primary_group == "VAR_GLOBAL"
                stem = Path(name).stem.lower()
                pou_name = "" if is_global else id_to_pou.get(stem, "")
                tbl = VarTable(
                    name,
                    primary_group,
                    is_global,
                    text,
                    bom,
                    slwd_vars,
                    pou_name=pou_name,
                    is_slwd=True,
                )
                self._table_cache[name] = (raw, tbl)
                tables.append(
                    VarTable(
                        tbl.entry,
                        tbl.group,
                        tbl.is_global,
                        tbl.text,
                        tbl.bom,
                        list(tbl.vars),
                        pou_name=pou_name,
                        is_slwd=True,
                    )
                )
                continue
            if not name.lower().endswith(".xml"):
                self._table_cache[name] = (raw, None)
                continue
            m = GROUP_RE.search(text)
            if not m or "<VariableGroup" not in text[:2000]:
                self._table_cache[name] = (raw, None)
                continue
            group = m.group(1)
            if group not in ("VAR_GLOBAL", "VAR"):
                self._table_cache[name] = (raw, None)
                continue
            is_global = group == "VAR_GLOBAL"
            stem = Path(name).stem.lower()
            pou_name = "" if is_global else id_to_pou.get(stem, "")
            tbl = VarTable(name, group, is_global, text, bom, _parse_vars(text), pou_name=pou_name)
            self._table_cache[name] = (raw, tbl)
            tables.append(
                VarTable(
                    tbl.entry,
                    tbl.group,
                    tbl.is_global,
                    tbl.text,
                    tbl.bom,
                    list(tbl.vars),
                    pou_name=pou_name,
                )
            )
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
        if self._skip_cad_payloads:
            raise Smc2Error("Cannot save an archive opened with skip_cad_payloads=True (read-only mode).")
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
        from .audit import verify_archive

        problems = verify_archive(tmp)
        if problems:
            tmp.unlink(missing_ok=True)
            raise Smc2Error("Output failed verification:\n  " + "\n  ".join(problems))
        tmp.replace(out)
