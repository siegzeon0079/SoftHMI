"""Pure-Python NA-HMI layout loader for Omron Sysmac Studio ``.smc2`` archives.

Parses verified ``docs/smc2_format.md`` (``OS6.4``) schemas using only the Python
standard library and ``smc2_reader``'s bounded ZIP / safe-XML helpers:

- ``.oem`` master entity index (``HmiPage|GraphicalPage``, ``HmiPage|VisualBasicPage``)
- ``LocalisationResourcesModel`` string lookup table
- JSON graphical pages (``ChildControls[]`` and nested ``IagControls[]``)
- Dual color formats (legacy ``{"c": int32}`` and WPF ``{"A", "R", "G", "B"}``)
- Control bindings (``Expression``, ``Variable.Name``, ``Text``/``TextOn``)
- Declarative ``Events[]`` / ``Actions[]`` and ``Animations[]``
- VB.NET ``<CodeEditorModel><Text>`` presence/count as read-only metadata

Safety: **never** executes VB.NET code or evaluates expressions (no ``eval``/``exec``).
"""

from __future__ import annotations

import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import Element as XmlElement  # noqa: S405

from smc2_reader import (
    MAX_SMC2_TOTAL_BYTES,
    MAX_SMC2_XML_ENTRY_BYTES,
    Smc2ReadError,
    _read_zip_member_bounded,
    _safe_xml_fromstring,
)

MAX_NAHMI_ZIP_MEMBERS: int = 10_000

_SIMPLE_TAG_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_HEX_COLOR_RE = re.compile(r"^#([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})$")
UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_NON_VISUAL_NAME_RE = re.compile(r"^(global\s*events|group\d*)$", re.IGNORECASE)


def is_uuid(text: str) -> bool:
    """Return True if ``text`` is a canonical 8-4-4-4-12 UUID/GUID string."""
    return bool(text and UUID_RE.match(text.strip()))


def _is_visual_screen(screen: HmiScreen) -> bool:
    """Return True if ``screen`` represents a renderable graphical NA-HMI page."""
    if not screen.controls:
        if not screen.page_type:
            return False
        if _NON_VISUAL_NAME_RE.match((screen.name or "").strip()):
            return False
    return True


@dataclass
class HmiAction:
    """Declarative NA-HMI action attached to an :class:`HmiEvent`."""

    name: str = ""
    resource_key: str = ""
    page_name: str = ""
    subroutine_name: str = ""
    variable_name: str = ""


@dataclass
class HmiEvent:
    """Declarative NA-HMI event containing zero or more :class:`HmiAction` entries."""

    name: str = ""
    resource_key: str = ""
    expression: str = ""
    actions: list[HmiAction] = field(default_factory=list)


@dataclass
class HmiAnimation:
    """Declarative NA-HMI animation metadata on a control."""

    resource_key: str = ""
    expression: str = ""
    horizontal_expression: str = ""
    vertical_expression: str = ""
    direction: str = ""
    on_color: str = ""


@dataclass
class HmiControl:
    """Single positioned control inside an :class:`HmiScreen`."""

    name: str = ""
    resource_key: str = ""
    left: float = 0.0
    top: float = 0.0
    width: float = 120.0
    height: float = 36.0
    text: str = ""
    text_on: str = ""
    fill: str = ""
    stroke: str = ""
    expression: str = ""
    variable_name: str = ""
    visibility_level: str = ""
    access_level: str = ""
    events: list[HmiEvent] = field(default_factory=list)
    animations: list[HmiAnimation] = field(default_factory=list)
    has_explicit_width: bool = True
    has_explicit_height: bool = True
    rotation_angle: float = 0.0


def is_orthogonal_rotation(angle: float) -> bool:
    """Return True if ``angle`` is an orthogonal ±90° / 270° rotation."""
    return abs((angle % 180.0) - 90.0) < 1.0


def control_bounding_box(
    ctrl: HmiControl,
    *,
    width_override: float | None = None,
    height_override: float | None = None,
) -> tuple[float, float, float, float]:
    """Return ``(left, top, width, height)`` applying center-preserving ±90° rotation."""
    w = ctrl.width if width_override is None else width_override
    h = ctrl.height if height_override is None else height_override
    if is_orthogonal_rotation(ctrl.rotation_angle):
        cx = ctrl.left + w / 2.0
        cy = ctrl.top + h / 2.0
        return (cx - h / 2.0, cy - w / 2.0, h, w)
    return (ctrl.left, ctrl.top, w, h)


@dataclass
class HmiScreen:
    """Single NA-HMI graphical page."""

    name: str = ""
    page_index: int = 0
    width: float = 1280.0
    height: float = 800.0
    background: str = ""
    page_type: str = ""
    background_page: str = ""
    controls: list[HmiControl] = field(default_factory=list)
    events: list[HmiEvent] = field(default_factory=list)


@dataclass
class NahmiLayout:
    """Loaded NA-HMI layout inventory extracted from a ``.smc2`` archive."""

    source_path: str = ""
    project_name: str = ""
    screens: list[HmiScreen] = field(default_factory=list)
    vb_page_names: list[str] = field(default_factory=list)
    has_vb: bool = False
    vb_page_count: int = 0
    warnings: list[str] = field(default_factory=list)


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _as_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return default
    return default


def _extract_named_ref(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        name = value.get("Name")
        if isinstance(name, str):
            return name.strip()
    return ""


def _lookup_loc(key: str, loc_map: dict[str, str]) -> str:
    if key in loc_map:
        return loc_map[key]
    lower = key.lower()
    if lower in loc_map:
        return loc_map[lower]
    return key


def _resolve_hmi_text(value: Any, loc_map: dict[str, str]) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        key = value.strip()
        return _lookup_loc(key, loc_map) if key else ""
    if isinstance(value, dict):
        for k in ("Text", "Value", "DefaultText", "ResourceKey"):
            raw = value.get(k)
            if isinstance(raw, str) and raw.strip():
                key = raw.strip()
                return _lookup_loc(key, loc_map)
    return ""


def color_to_hex(value: Any) -> str:
    """Convert NA-HMI color representations to a ``#RRGGBB`` hex string.

    Supports:
    - Hex strings (``#RGB``, ``#RRGGBB``, ``#AARRGGBB``)
    - Legacy integer dicts (``{"c": int32}``)
    - WPF ARGB dicts (``{"A": ..., "R": ..., "G": ..., "B": ...}``)
    """
    if isinstance(value, str):
        raw = value.strip()
        m = _HEX_COLOR_RE.match(raw)
        if not m:
            return ""
        digits = m.group(1)
        if len(digits) == 3:
            return "#" + "".join(ch * 2 for ch in digits).upper()
        if len(digits) == 8:
            # Strip alpha channel for QSS/hex consistency (#AARRGGBB -> #RRGGBB)
            return f"#{digits[2:].upper()}"
        return f"#{digits.upper()}"

    if isinstance(value, dict):
        if "c" in value and isinstance(value["c"], int) and not isinstance(value["c"], bool):
            argb = value["c"] & 0xFFFFFFFF
            rgb = argb & 0xFFFFFF
            return f"#{rgb:06X}"
        if all(k in value for k in ("R", "G", "B")):
            try:
                r = max(0, min(255, int(value["R"])))
                g = max(0, min(255, int(value["G"])))
                b = max(0, min(255, int(value["B"])))
                return f"#{r:02X}{g:02X}{b:02X}"
            except (TypeError, ValueError):
                return ""
    return ""


def classify_widget_kind(resource_key: str, name: str = "") -> str:
    """Classify an NA-HMI control ``resource_key`` into a canonical widget kind."""
    token = f"{resource_key} {name}".lower()
    if "triangle" in token:
        return "Triangle"
    if "ellipse" in token or "circle" in token:
        return "Ellipse"
    if "line" in token:
        return "Line"
    if "alarm" in token:
        return "AlarmViewer"
    if "recipe" in token:
        return "RecipeViewer"
    if "trend" in token or "chart" in token or "graph" in token:
        return "Trend"
    if "button" in token or "btn" in token:
        return "Button"
    if "lamp" in token or "indicator" in token or "pilot" in token or "led" in token:
        return "Indicator"
    if (
        "datadisplay" in token
        or "dataedit" in token
        or "numeric" in token
        or "gauge" in token
        or "meter" in token
        or "textbox" in token
        or "display" in token
    ):
        return "DataDisplay"
    if "label" in token or "textblock" in token or "caption" in token:
        return "Label"
    if "container" in token or "group" in token or "panel" in token or "iag" in token:
        return "Container"
    if "rect" in token or "box" in token or "frame" in token or "shape" in token:
        return "Rectangle"
    return "Control"


def extract_simple_tag_name(expression: str) -> str:
    """Return ``expression`` if it is a simple identifier/dotted tag name, else ``""``."""
    stripped = (expression or "").strip()
    if stripped and _SIMPLE_TAG_RE.match(stripped):
        return stripped
    return ""


def _parse_hmi_events(raw_events: Any) -> list[HmiEvent]:
    if not isinstance(raw_events, list):
        return []
    events: list[HmiEvent] = []
    for ev in raw_events:
        if not isinstance(ev, dict):
            continue
        actions: list[HmiAction] = []
        raw_actions = ev.get("Actions")
        if isinstance(raw_actions, list):
            for act in raw_actions:
                if not isinstance(act, dict):
                    continue
                actions.append(
                    HmiAction(
                        name=str(act.get("Name") or ""),
                        resource_key=str(act.get("ResourceKey") or ""),
                        page_name=str(act.get("PageName") or ""),
                        subroutine_name=str(act.get("SubroutineName") or ""),
                        variable_name=_extract_named_ref(act.get("VariableName")),
                    )
                )
        events.append(
            HmiEvent(
                name=str(ev.get("Name") or ""),
                resource_key=str(ev.get("ResourceKey") or ""),
                expression=str(ev.get("Expression") or ""),
                actions=actions,
            )
        )
    return events


def _parse_hmi_animations(raw_animations: Any) -> list[HmiAnimation]:
    if not isinstance(raw_animations, list):
        return []
    animations: list[HmiAnimation] = []
    for anim in raw_animations:
        if not isinstance(anim, dict):
            continue
        animations.append(
            HmiAnimation(
                resource_key=str(anim.get("ResourceKey") or anim.get("$type") or ""),
                expression=str(anim.get("Expression") or ""),
                horizontal_expression=str(anim.get("HorizontalExpression") or ""),
                vertical_expression=str(anim.get("VerticalExpression") or ""),
                direction=str(anim.get("Direction") or anim.get("DirectionOfFill") or ""),
                on_color=color_to_hex(anim.get("OnColor")),
            )
        )
    return animations


def _walk_hmi_controls(
    raw_controls: Any,
    loc_map: dict[str, str],
    out: list[HmiControl],
    *,
    offset_x: float = 0.0,
    offset_y: float = 0.0,
) -> None:
    if not isinstance(raw_controls, list):
        return
    for item in raw_controls:
        if not isinstance(item, dict):
            continue
        left = offset_x + _as_float(item.get("Left"), 0.0)
        top = offset_y + _as_float(item.get("Top"), 0.0)
        raw_w = _as_float(item.get("Width"), 0.0)
        raw_h = _as_float(item.get("Height"), 0.0)
        has_explicit_w = item.get("Width") is not None and raw_w > 0
        has_explicit_h = item.get("Height") is not None and raw_h > 0
        width = raw_w if has_explicit_w else 120.0
        height = raw_h if has_explicit_h else 36.0

        fill = color_to_hex(item.get("Fill")) or color_to_hex(item.get("Background"))
        stroke = color_to_hex(item.get("Stroke")) or color_to_hex(item.get("BorderBrush"))
        res_key = str(item.get("ResourceKey") or item.get("$type") or "")
        expr_raw = item.get("Expression")
        expression = expr_raw.strip() if isinstance(expr_raw, str) else ""
        var_name = _extract_named_ref(item.get("Variable"))

        out.append(
            HmiControl(
                name=str(item.get("Name") or ""),
                resource_key=res_key,
                left=left,
                top=top,
                width=width,
                height=height,
                text=_resolve_hmi_text(item.get("Text"), loc_map),
                text_on=_resolve_hmi_text(item.get("TextOn"), loc_map),
                fill=fill,
                stroke=stroke,
                expression=expression,
                variable_name=var_name,
                visibility_level=str(item.get("VisibilityLevel") or ""),
                access_level=str(item.get("AccessLevel") or ""),
                events=_parse_hmi_events(item.get("Events")),
                animations=_parse_hmi_animations(item.get("Animations")),
                has_explicit_width=has_explicit_w,
                has_explicit_height=has_explicit_h,
                rotation_angle=_as_float(item.get("RotationAngle"), 0.0),
            )
        )

        # Recurse into ChildControls[] and IagControls[]
        _walk_hmi_controls(item.get("ChildControls"), loc_map, out, offset_x=left, offset_y=top)
        _walk_hmi_controls(item.get("IagControls"), loc_map, out, offset_x=left, offset_y=top)


def _parse_hmi_screen(
    data: dict[str, Any],
    fallback_name: str,
    loc_map: dict[str, str],
) -> HmiScreen:
    controls: list[HmiControl] = []
    _walk_hmi_controls(data.get("ChildControls"), loc_map, controls)
    _walk_hmi_controls(data.get("IagControls"), loc_map, controls)

    width = _as_float(data.get("Width"), 0.0)
    height = _as_float(data.get("Height"), 0.0)
    if width <= 0 or height <= 0:
        margin = 12.0
        positive_ctrls = [c for c in controls if c.left + c.width > 0 and c.top + c.height > 0]
        if width <= 0:
            if positive_ctrls:
                max_x = max(c.left + c.width for c in positive_ctrls)
                width = max(160.0, min(2560.0, max_x + margin))
            else:
                width = 1280.0
        if height <= 0:
            if positive_ctrls:
                max_y = max(c.top + c.height for c in positive_ctrls)
                height = max(100.0, min(1600.0, max_y + margin))
            else:
                height = 800.0
    width = max(width, 100.0)
    height = max(height, 100.0)

    raw_idx = data.get("PageIndex", 0)
    try:
        page_index = int(raw_idx)
    except (TypeError, ValueError):
        page_index = 0

    bg = color_to_hex(data.get("Background")) or color_to_hex(data.get("Fill"))
    return HmiScreen(
        name=str(data.get("Name") or fallback_name),
        page_index=page_index,
        width=width,
        height=height,
        background=bg,
        page_type=str(data.get("PageType") or ""),
        background_page=str(data.get("BackgroundPage") or ""),
        controls=controls,
        events=_parse_hmi_events(data.get("Events")),
    )


def _parse_oem_entities(root: XmlElement) -> tuple[str, dict[str, tuple[str, str, str]]]:
    """Return ``(solution_name, {entity_id: (type, subtype, name)})``."""
    project_name = ""
    entities: dict[str, tuple[str, str, str]] = {}
    for elem in root.iter():
        if _strip_ns(elem.tag) != "Entity":
            continue
        ent_id = str(elem.attrib.get("id") or "").strip().lower()
        ent_type = str(elem.attrib.get("type") or "").strip()
        ent_subtype = str(elem.attrib.get("subtype") or "").strip()
        ent_name = str(elem.attrib.get("name") or "").strip()
        if ent_type == "Solution" and ent_name and not project_name:
            project_name = ent_name
        if ent_id:
            entities[ent_id] = (ent_type, ent_subtype, ent_name)
    return project_name, entities


def _extract_localisation_strings(root: XmlElement, loc_map: dict[str, str]) -> None:
    """Populate ``loc_map`` from a ``LocalisationResourcesModel`` XML tree."""
    for elem in root.iter():
        key = elem.attrib.get("Key") or elem.attrib.get("Id") or elem.attrib.get("Name")
        val = elem.attrib.get("Value") or elem.attrib.get("Text")
        if key and val is not None:
            k = key.strip()
            if k and k not in loc_map:
                loc_map[k] = val
                loc_map.setdefault(k.lower(), val)
            continue
        k_text = ""
        v_text = ""
        has_kv_children = False
        for child in elem:
            cname = _strip_ns(child.tag)
            if cname == "Key" and child.text:
                k_text = child.text.strip()
                has_kv_children = True
            elif cname == "Value" and child.text is not None:
                v_text = child.text
                has_kv_children = True
        if has_kv_children and k_text and k_text not in loc_map:
            loc_map[k_text] = v_text
            loc_map.setdefault(k_text.lower(), v_text)


def _has_code_editor_text(root: XmlElement) -> bool:
    for elem in root.iter():
        if _strip_ns(elem.tag) == "Text" and (elem.text or "").strip():
            return True
    return False


def load_nahmi_layout(path: str | Path) -> NahmiLayout:
    """Load an NA-HMI layout from a Sysmac Studio ``.smc2`` archive."""
    archive_path = Path(path)
    if not archive_path.is_file():
        raise Smc2ReadError(f"Archive not found: {archive_path}")

    layout = NahmiLayout(source_path=str(archive_path))
    entities: dict[str, tuple[str, str, str]] = {}
    loc_map: dict[str, str] = {}
    pending_screens: list[tuple[str, dict[str, Any]]] = []
    remaining_bytes = MAX_SMC2_TOTAL_BYTES

    try:
        with zipfile.ZipFile(archive_path, "r") as zf:
            infos = [info for info in zf.infolist() if not info.is_dir()]
            if len(infos) > MAX_NAHMI_ZIP_MEMBERS:
                raise Smc2ReadError(
                    f"Archive exceeds {MAX_NAHMI_ZIP_MEMBERS} member limit ({len(infos)} members)."
                )

            # Pass 1: .oem entity tree
            for info in infos:
                if not info.filename.lower().endswith(".oem"):
                    continue
                raw = _read_zip_member_bounded(
                    zf,
                    info,
                    max_entry_bytes=MAX_SMC2_XML_ENTRY_BYTES,
                    remaining_total_bytes=remaining_bytes,
                )
                remaining_bytes -= len(raw)
                try:
                    root = _safe_xml_fromstring(raw.decode("utf-8-sig", errors="replace"))
                    proj_name, parsed = _parse_oem_entities(root)
                    if proj_name and not layout.project_name:
                        layout.project_name = proj_name
                    entities.update(parsed)
                except Exception as exc:  # noqa: BLE001
                    layout.warnings.append(f"Skipped malformed .oem member '{info.filename}': {exc}")

            # Pass 2: .xml payloads (Localisation, VB metadata, graphical JSON pages)
            for info in infos:
                if not info.filename.lower().endswith(".xml"):
                    continue
                stem = Path(info.filename).stem.strip().lower()
                ent_type, ent_subtype, ent_name = entities.get(stem, ("", "", Path(info.filename).stem))

                raw = _read_zip_member_bounded(
                    zf,
                    info,
                    max_entry_bytes=MAX_SMC2_XML_ENTRY_BYTES,
                    remaining_total_bytes=remaining_bytes,
                )
                remaining_bytes -= len(raw)
                if not raw:
                    continue
                # Skip nested ZIP containers (e.g. Safety_SL5x00 .xml members)
                if raw.startswith(b"PK\x03\x04"):
                    continue

                text = raw.decode("utf-8-sig", errors="replace").lstrip()
                if not text:
                    continue

                if text.startswith("{"):
                    # Disambiguate NDJSON ladder ("CLs") from NA-HMI JSON pages
                    if '"CLs"' in text[:256]:
                        continue
                    try:
                        data = json.loads(text)
                    except json.JSONDecodeError as exc:
                        layout.warnings.append(f"Skipped malformed HMI JSON '{info.filename}': {exc}")
                        continue
                    is_graphical_entity = ent_type == "HmiPage" and ent_subtype == "GraphicalPage"
                    is_non_visual_entity = ent_type.lower() in (
                        "alarmgroup",
                        "subalarmgroup",
                        "globalevents",
                    ) or "alarm" in ent_subtype.lower()
                    if (
                        isinstance(data, dict)
                        and not is_non_visual_entity
                        and (is_graphical_entity or any(k in data for k in ("ChildControls", "IagControls")))
                    ):
                        pending_screens.append((ent_name, data))
                    continue

                if text.startswith("<"):
                    if ent_type == "HmiPage" and ent_subtype == "VisualBasicPage":
                        try:
                            root = _safe_xml_fromstring(text)
                        except Exception as exc:  # noqa: BLE001
                            layout.warnings.append(f"Skipped malformed VB page XML '{info.filename}': {exc}")
                            continue
                        if _strip_ns(root.tag) == "CodeEditorModel" or _has_code_editor_text(root):
                            if _has_code_editor_text(root):
                                layout.has_vb = True
                            layout.vb_page_count += 1
                            layout.vb_page_names.append(ent_name or Path(info.filename).stem)
                        continue

                    if "LocalisationResourcesModel" in text[:512]:
                        try:
                            root = _safe_xml_fromstring(text)
                            _extract_localisation_strings(root, loc_map)
                        except Exception as exc:  # noqa: BLE001
                            layout.warnings.append(
                                f"Skipped malformed localisation XML '{info.filename}': {exc}"
                            )
    except Smc2ReadError:
        raise
    except (zipfile.BadZipFile, OSError) as exc:
        raise Smc2ReadError(f"Failed to read .smc2 archive '{archive_path}': {exc}") from exc

    for fallback_name, data in pending_screens:
        screen = _parse_hmi_screen(data, fallback_name, loc_map)
        if _is_visual_screen(screen):
            layout.screens.append(screen)

    layout.screens.sort(key=lambda s: (s.page_index, s.name.lower()))
    return layout
