"""Pure-Python offline reader for Sysmac Studio ``.smc2`` project archives.

Extracts controller metadata, Ethernet/IP IP settings, EtherCAT topology,
``MC_Axis000`` unit scaling and software limits, variable-table readiness,
and saved Accurax G5 (``R88D-KN-ECT``) ``Pn*`` drive parameters.
"""

from __future__ import annotations

import html
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from xml.etree.ElementTree import Element as XmlElement  # noqa: S405

try:
    import defusedxml.ElementTree as ET
except ImportError:
    import xml.etree.ElementTree as ET  # noqa: S405

from i18n import G5_CATEGORY_ES, get_language, normalize_language
from tag_profiles import DEFAULT_TAG_PROFILE, TAG_PROFILES


def _safe_xml_fromstring(xml_text: str) -> XmlElement:
    """Parse XML text safely, rejecting DOCTYPE/ENTITY declarations."""
    if re.search(r"<!\s*(DOCTYPE|ENTITY)\b", xml_text, re.IGNORECASE):
        raise ET.ParseError("XML DOCTYPE/ENTITY declarations are not permitted")
    return ET.fromstring(xml_text)  # noqa: S314


class Smc2ReadError(Exception):
    """Raised when an ``.smc2`` archive cannot be opened or parsed."""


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
        raise Smc2ReadError(
            f"Archive member '{info.filename}' exceeds {max_entry_bytes // (1024 * 1024)} MB limit "
            f"({info.file_size} bytes)."
        )
    if info.file_size > remaining_total_bytes:
        raise Smc2ReadError(
            f"Archive uncompressed XML total exceeds {MAX_SMC2_TOTAL_BYTES // (1024 * 1024)} MB limit."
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
                raise Smc2ReadError(
                    f"Archive member '{info.filename}' exceeds {max_entry_bytes // (1024 * 1024)} MB limit."
                )
            if read_bytes > limit:
                raise Smc2ReadError(
                    f"Archive uncompressed XML total exceeds {MAX_SMC2_TOTAL_BYTES // (1024 * 1024)} MB limit."
                )
            chunks.append(chunk)
    return b"".join(chunks)


# Omron Accurax G5 (R88D-KN-ECT) parameter catalog:
# Pn index -> (description, unit, category)
G5_PARAM_CATALOG: dict[str, tuple[str, str, str]] = {
    "Pn000": ("Rotation direction selection", "", "Basic"),
    "Pn001": ("Control mode selection", "", "Basic"),
    "Pn002": ("Real-time auto-tuning mode", "", "Tuning"),
    "Pn003": ("Real-time auto-tuning machine rigidity", "", "Tuning"),
    "Pn004": ("Inertia ratio", "%", "Tuning"),
    "Pn013": ("Overtravel inhibit input selection", "", "Limits"),
    "Pn100": ("Position loop gain 1", "0.1/s", "Gain"),
    "Pn101": ("Speed loop gain 1", "0.1 Hz", "Gain"),
    "Pn102": ("Speed loop integration time constant 1", "0.1 ms", "Gain"),
    "Pn104": ("Torque command filter time constant 1", "0.01 ms", "Gain"),
    "Pn105": ("Position loop gain 2", "0.1/s", "Gain"),
    "Pn106": ("Speed loop gain 2", "0.1 Hz", "Gain"),
    "Pn109": ("Torque command filter time constant 2", "0.01 ms", "Gain"),
    "Pn200": ("Command pulse input / damping control", "", "Position"),
    "Pn300": ("Speed command internal / JOG speed", "r/min", "Speed"),
    "Pn301": ("Speed command direction / JOG acc", "", "Speed"),
    "Pn304": ("JOG speed", "r/min", "Speed"),
    "Pn312": ("Soft start acceleration time", "ms", "Speed"),
    "Pn400": ("Input signal selection / general I/O", "", "I/O"),
    "Pn401": ("Input signal selection 2", "", "I/O"),
    "Pn402": ("Input signal selection 3", "", "I/O"),
    "Pn403": ("Input signal selection 4", "", "I/O"),
    "Pn404": ("Input signal selection 5", "", "I/O"),
    "Pn405": ("Input signal selection 6", "", "I/O"),
    "Pn406": ("Input signal selection 7", "", "I/O"),
    "Pn407": ("Input signal selection 8", "", "I/O"),
    "Pn410": ("Output signal selection 1", "", "I/O"),
    "Pn500": ("Positioning completed range", "pulse", "Position"),
    "Pn504": ("Overtravel stop / deceleration mode", "", "Limits"),
    "Pn600": ("Regenerative resistor selection", "", "Power"),
    "Pn730": ("Positive torque limit (EtherCAT)", "%", "Torque"),
    "Pn731": ("Negative torque limit (EtherCAT)", "%", "Torque"),
    "Pn739": ("Following error window", "pulse", "Position"),
    "Pn753": ("Torque limit 2 positive", "%", "Torque"),
    "Pn754": ("Torque limit 2 negative", "%", "Torque"),
}

# Standard read-only CiA-402 CoE diagnostic objects for Accurax G5
CIA402_LIVE_OBJECTS: list[dict[str, Any]] = [
    {"key": "0x603F:00", "index": 0x603F, "subindex": 0, "description": "CiA-402 Error Code", "unit": "hex", "category": "CiA-402"},
    {"key": "0x6041:00", "index": 0x6041, "subindex": 0, "description": "CiA-402 Statusword", "unit": "hex", "category": "CiA-402"},
    {"key": "0x6064:00", "index": 0x6064, "subindex": 0, "description": "Position Actual Value", "unit": "pls", "category": "CiA-402"},
    {"key": "0x606C:00", "index": 0x606C, "subindex": 0, "description": "Velocity Actual Value", "unit": "pls/s", "category": "CiA-402"},
    {"key": "0x6072:00", "index": 0x6072, "subindex": 0, "description": "Max Torque", "unit": "0.1%", "category": "CiA-402"},
    {"key": "0x6077:00", "index": 0x6077, "subindex": 0, "description": "Torque Actual Value", "unit": "0.1%", "category": "CiA-402"},
]

_PN_RE = re.compile(r"^Pn(\d)(\d{2})(?:\.(\d+))?$", re.IGNORECASE)
_VAR_RE = re.compile(r"<Variable\b[^>]*?/>")
_ATTR_RE = re.compile(r'([A-Za-z_]\w*)="([^"]*)"')
_GROUP_RE = re.compile(r'<VariableGroup\b[^>]*\bName="([^"]*)"')


def pn_to_coe(pn_index: str) -> tuple[int, int] | None:
    """Map an Omron Accurax G5 ``PnXYZ[.sub]`` code to ``(CoE_Index, SubIndex)``.

    Per Omron Accurax G5 EtherCAT Manual (I576): ``PnXYZ`` maps to
    ``0x3000 + int(XYZ, 16)`` (e.g. ``Pn410`` -> ``0x3410``).
    """
    m = _PN_RE.match(pn_index.strip())
    if not m:
        return None
    coe = 0x3000 + int(f"{m.group(1)}{m.group(2)}", 16)
    sub = int(m.group(3)) if m.group(3) is not None else 0
    return (coe, sub)


def lookup_g5_param(index: str, lang: str | None = None) -> tuple[str, str, str]:
    """Return ``(description, unit, category)`` for a G5 ``Pn*`` parameter."""
    key = index.strip()
    target = normalize_language(lang if lang is not None else get_language())
    if key in G5_PARAM_CATALOG:
        desc, unit, cat = G5_PARAM_CATALOG[key]
        return (desc, unit, G5_CATEGORY_ES.get(cat, cat) if target == "es" else cat)
    base = key.split(".", 1)[0]
    if base in G5_PARAM_CATALOG:
        desc, unit, cat = G5_PARAM_CATALOG[base]
        loc_cat = G5_CATEGORY_ES.get(cat, cat) if target == "es" else cat
        if "." in key:
            sub = key.split(".", 1)[1]
            return (f"{desc} (sub {sub})", unit, loc_cat)
        return (desc, unit, loc_cat)
    return ("Parámetro Drive" if target == "es" else "Drive Parameter", "", "Otro" if target == "es" else "Other")


@dataclass
class ControllerInfo:
    project_name: str = ""
    model: str = "NJ301-1100"
    version: str = ""
    ip_address: str = "192.168.250.1"
    subnet_mask: str = "255.255.255.0"


@dataclass
class AxisSettings:
    axis_name: str = "MC_Axis000"
    axis_number: int = 0
    ecat_node: int = 1
    unit_label: str = "pls"
    pulses_per_rev: float = 10_000.0
    work_travel_per_rev: float = 10_000.0
    pulses_per_unit: float = 1.0
    max_velocity: float = 500_000.0
    max_jog_velocity: float = 500_000.0
    homing_mode: str = ""
    homing_velocity: float = 10_000.0
    max_torque_pos: float = 300.0
    max_torque_neg: float = 300.0
    soft_limit_enabled: bool = False
    soft_limit_pos: float = 5_000_000.0
    soft_limit_neg: float = -5_000_000.0
    encoder_type: str = ""


@dataclass
class ServoParam:
    index: str
    value: str
    coe_index: int | None
    coe_subindex: int
    description: str
    unit: str
    category: str


@dataclass
class ServoDriveInfo:
    model: str = "R88D-KN02H-ECT"
    family: str = "R88D-KN"
    firmware: str = ""
    device_name: str = "E001"
    node_address: int = 1
    parameters: list[ServoParam] = field(default_factory=list)


@dataclass
class TagProfileMatch:
    profile_name: str
    total: int
    published_matched: int
    local_only: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


@dataclass
class Smc2Summary:
    path: Path
    controller: ControllerInfo
    axes: list[AxisSettings] = field(default_factory=list)
    drives: list[ServoDriveInfo] = field(default_factory=list)
    global_var_count: int = 0
    published_global_names: list[str] = field(default_factory=list)
    local_var_names: list[str] = field(default_factory=list)
    recommended_profile: str = DEFAULT_TAG_PROFILE
    profile_matches: dict[str, TagProfileMatch] = field(default_factory=dict)


def _xml_text(root: ET.Element, tag: str, default: str = "") -> str:
    elem = root.find(f".//{tag}")
    if elem is not None and elem.text is not None:
        return elem.text.strip()
    return default


def _current_value(root: ET.Element, tag: str, default: str = "") -> str:
    elem = root.find(f".//{tag}/CurrentValue")
    if elem is not None and elem.text is not None:
        return elem.text.strip()
    return default


def _to_float(val: str, default: float) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _to_int(val: str, default: int) -> int:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _map_axis_unit(raw_unit: str) -> str:
    low = raw_unit.strip().lower()
    if low.startswith("mm"):
        return "mm"
    if low.startswith("deg"):
        return "deg"
    if low.startswith("rev"):
        return "rev"
    if low.startswith("pulse") or low == "pls":
        return "pls"
    return "pls"


def read_smc2(path: Path) -> Smc2Summary:
    """Parse a Sysmac Studio ``.smc2`` file and return an ``Smc2Summary``."""
    path = Path(path)
    if not path.is_file():
        raise Smc2ReadError(f"Sysmac project file not found: {path}")
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise Smc2ReadError(f"{path.name} is not a valid .smc2 (ZIP) archive: {exc}") from exc

    controller = ControllerInfo()
    axes: list[AxisSettings] = []
    drives: list[ServoDriveInfo] = []
    topo_nodes: list[int] = []
    axis_names: list[str] = []

    global_names: set[str] = set()
    published_globals: list[str] = []
    published_lower: set[str] = set()
    local_names: list[str] = []
    local_lower: set[str] = set()

    total_xml_bytes = 0
    with zf:
        for info in zf.infolist():
            if not info.filename.lower().endswith((".xml", ".slwd")):
                continue
            raw_bytes = _read_zip_member_bounded(
                zf,
                info,
                max_entry_bytes=MAX_SMC2_XML_ENTRY_BYTES,
                remaining_total_bytes=MAX_SMC2_TOTAL_BYTES - total_xml_bytes,
            )
            total_xml_bytes += len(raw_bytes)
            try:
                text = raw_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                continue

            # Sysmac v1.40+ [SLWD version=1.0] tab-separated variable tables
            if text.lstrip().startswith("[SLWD ") and "_EN=Variables" in text:
                cur_group = ""
                for line in text.splitlines():
                    if line.startswith("+GN="):
                        cur_group = line[4:].split("\t", 1)[0].strip()
                        continue
                    if not line or line.startswith(("[", "_", "+", ";")):
                        continue
                    cols = line.split("\t")
                    vname = cols[0].strip() if cols else ""
                    if not vname or vname.startswith("_"):
                        continue
                    pub = cols[6].strip() if len(cols) > 6 and cols[6].strip() else "NoPublication"
                    if cur_group == "VAR_GLOBAL":
                        global_names.add(vname)
                        if pub != "NoPublication":
                            published_globals.append(vname)
                            published_lower.add(vname.lower())
                    elif cur_group == "VAR":
                        local_names.append(vname)
                        local_lower.add(vname.lower())
                continue

            # Quick variable table scan (preserves exact Sysmac VariableGroup semantics)
            if "<VariableGroup" in text[:2000]:
                gm = _GROUP_RE.search(text)
                if gm and gm.group(1) in ("VAR_GLOBAL", "VAR"):
                    is_global = gm.group(1) == "VAR_GLOBAL"
                    for vm in _VAR_RE.finditer(text):
                        attrs = {k: html.unescape(v) for k, v in _ATTR_RE.findall(vm.group(0))}
                        vname = attrs.get("Name", "")
                        if not vname:
                            continue
                        is_sys = attrs.get("IsControllerVariable", "false") == "true" or vname.startswith("_")
                        if is_sys:
                            continue
                        if is_global:
                            global_names.add(vname)
                            if attrs.get("NetworkPublication", "NoPublication") != "NoPublication":
                                published_globals.append(vname)
                                published_lower.add(vname.lower())
                        else:
                            if attrs.get("Group", "") == "VAR_EXTERNAL":
                                continue
                            local_names.append(vname)
                            local_lower.add(vname.lower())
                    continue

            try:
                root = _safe_xml_fromstring(text)
            except ET.ParseError:
                continue

            if root.find(".//SolutionModel") is not None:
                proj_name = _xml_text(root, "Project")
                if proj_name:
                    controller.project_name = proj_name

            elif root.find(".//ControllerId") is not None and root.find(".//ModelName") is not None:
                m_name = _xml_text(root, "ModelName")
                m_detail = _xml_text(root, "ModelDetail")
                if m_name:
                    controller.model = f"{m_name}-{m_detail}" if m_detail else m_name
                maj = _xml_text(root, "MajorVersion")
                min_v = _xml_text(root, "MinorVersion")
                rev = _xml_text(root, "Revision")
                if maj:
                    controller.version = ".".join(p for p in (maj, min_v, rev) if p)

            elif root.find(".//NexCpuEipTcpIpIPAddressSettingIPAddress") is not None:
                ip = _current_value(root, "NexCpuEipTcpIpIPAddressSettingIPAddress")
                mask = _current_value(root, "NexCpuEipTcpIpIPAddressSettingSubnetMask")
                if ip:
                    controller.ip_address = ip
                if mask:
                    controller.subnet_mask = mask

            elif root.tag.endswith("TopologyInformation"):
                for kv in root.iter():
                    if kv.tag.endswith("KeyValueOfstringstring"):
                        k_el = next((c for c in kv if c.tag.endswith("Key")), None)
                        v_el = next((c for c in kv if c.tag.endswith("Value")), None)
                        if k_el is not None and v_el is not None and (k_el.text or "").strip() == "EtherCAT.NodeAddress":
                            topo_nodes.append(_to_int((v_el.text or "").strip(), 1))

            elif root.tag == "VariablesData":
                ent = root.find(".//Entity")
                if ent is not None and ent.attrib.get("EntityName"):
                    axis_names.append(ent.attrib["EntityName"])

            elif root.find(".//NexAxisGeneralSetting") is not None:
                pls_per_rev = _to_float(_current_value(root, "NexAxisUnitsNumerator"), 10_000.0)
                work_per_rev = _to_float(_current_value(root, "NexAxisUnitsDenominator"), 10_000.0)
                unit_raw = _current_value(root, "NexAxisUnitsDenominatorValue2", "pulse")
                unit_label = _map_axis_unit(unit_raw)
                pls_per_unit = (pls_per_rev / work_per_rev) if work_per_rev > 0 else 1.0
                if unit_label == "pls":
                    pls_per_unit = 1.0
                soft_mode = _current_value(root, "NexAxisSoftwareLimitMode", "NexAxisInvalid")
                soft_enabled = soft_mode not in ("", "NexAxisInvalid", "Invalid", "None")
                axes.append(
                    AxisSettings(
                        axis_number=_to_int(_current_value(root, "NexAxisAxisNumber"), 0),
                        unit_label=unit_label,
                        pulses_per_rev=pls_per_rev if pls_per_rev > 0 else 10_000.0,
                        work_travel_per_rev=work_per_rev if work_per_rev > 0 else 10_000.0,
                        pulses_per_unit=pls_per_unit if pls_per_unit > 0 else 1.0,
                        max_velocity=_to_float(_current_value(root, "NexAxisMaxVelocity"), 500_000.0),
                        max_jog_velocity=_to_float(_current_value(root, "NexAxisMaxJogVelocity"), 500_000.0),
                        homing_mode=_current_value(root, "NexAxisHomingMode"),
                        homing_velocity=_to_float(_current_value(root, "NexAxisHomingVelocity"), 10_000.0),
                        max_torque_pos=_to_float(_current_value(root, "NexAxisMaxPositiveTorqueLimit"), 300.0),
                        max_torque_neg=_to_float(_current_value(root, "NexAxisMaxNegativeTorqueLimit"), 300.0),
                        soft_limit_enabled=soft_enabled,
                        soft_limit_pos=_to_float(_current_value(root, "NexAxisPositiveSoftwareLimit"), 5_000_000.0),
                        soft_limit_neg=_to_float(_current_value(root, "NexAxisNegativeSoftwareLimit"), -5_000_000.0),
                        encoder_type=_current_value(root, "NexAxisEncoderTypes"),
                    )
                )

            elif root.tag == "Servo":
                addr_el = root.find("Address")
                addr_val = _to_int(addr_el.attrib.get("Value", "1") if addr_el is not None else "1", 1)
                params: list[ServoParam] = []
                for p_el in root.findall(".//ParameterCollection/Parameter"):
                    idx = p_el.attrib.get("Index", "").strip()
                    val = p_el.attrib.get("Value", "").strip()
                    if not idx:
                        continue
                    coe = pn_to_coe(idx)
                    desc, unit, cat = lookup_g5_param(idx)
                    params.append(
                        ServoParam(
                            index=idx,
                            value=val,
                            coe_index=coe[0] if coe else None,
                            coe_subindex=coe[1] if coe else 0,
                            description=desc,
                            unit=unit,
                            category=cat,
                        )
                    )
                drives.append(
                    ServoDriveInfo(
                        model=_xml_text(root, "Model", "R88D-KN02H-ECT"),
                        family=_xml_text(root, "Family", "R88D-KN"),
                        firmware=_xml_text(root, "Firmware"),
                        device_name=_xml_text(root, "DeviceName", "E001"),
                        node_address=addr_val,
                        parameters=params,
                    )
                )

    # Pair topology EtherCAT node addresses to drives deterministically
    for idx, drv in enumerate(drives):
        if idx < len(topo_nodes):
            drv.node_address = topo_nodes[idx]
    drives.sort(key=lambda d: d.node_address)
    axes.sort(key=lambda a: a.axis_number)

    # Match MC_AxisNNN entity names by axis_number first so ZIP order cannot cross-wire names
    names_by_num: dict[int, str] = {}
    unmatched_names: list[str] = []
    for nm in axis_names:
        m = re.search(r"(\d+)$", nm)
        if m:
            names_by_num[int(m.group(1))] = nm
        else:
            unmatched_names.append(nm)
    unmatched_iter = iter(unmatched_names)
    for idx, ax in enumerate(axes):
        if ax.axis_number in names_by_num:
            ax.axis_name = names_by_num[ax.axis_number]
        else:
            fallback_name = next(unmatched_iter, "")
            if fallback_name:
                ax.axis_name = fallback_name
            elif not ax.axis_name:
                ax.axis_name = f"MC_Axis{ax.axis_number:03d}"
        if idx < len(drives):
            ax.ecat_node = drives[idx].node_address

    # Score tag profiles
    profile_matches: dict[str, TagProfileMatch] = {}
    for prof_name, tag_map in TAG_PROFILES.items():
        pub_cnt = 0
        local_only: list[str] = []
        missing: list[str] = []
        for tag_name in dict.fromkeys(tag_map.values()):
            low = tag_name.lower()
            if low in published_lower:
                pub_cnt += 1
            elif low in local_lower:
                local_only.append(tag_name)
            else:
                missing.append(tag_name)
        profile_matches[prof_name] = TagProfileMatch(
            profile_name=prof_name,
            total=len(dict.fromkeys(tag_map.values())),
            published_matched=pub_cnt,
            local_only=local_only,
            missing=missing,
        )

    best_profile = DEFAULT_TAG_PROFILE
    best_score = (-1, -1, -1)
    for prof_name, m in profile_matches.items():
        score = (
            m.published_matched,
            m.published_matched + len(m.local_only),
            1 if prof_name == DEFAULT_TAG_PROFILE else 0,
        )
        if score > best_score:
            best_score = score
            best_profile = prof_name

    return Smc2Summary(
        path=path,
        controller=controller,
        axes=axes,
        drives=drives,
        global_var_count=len(global_names),
        published_global_names=sorted(dict.fromkeys(published_globals)),
        local_var_names=sorted(dict.fromkeys(local_names)),
        recommended_profile=best_profile,
        profile_matches=profile_matches,
    )
