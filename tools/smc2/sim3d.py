"""Read-only 3D simulation metadata inspector for Sysmac Studio ``.smc2`` archives.

Pure Python (zero Qt) using only the Python standard library.  Inspects
``.oem`` entity declarations, ``<ModelData>`` XML descriptors, and ``CAD/``
archive member metadata (``ZipInfo.filename`` / ``ZipInfo.file_size``) without
decoding or parsing ``.obj``, ``.mtl``, ``.extobj``, or ``.hulobj`` contents.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .models import Project

_DOCTYPE_OR_ENTITY_RE = re.compile(r"<!\s*(DOCTYPE|ENTITY)\b", re.IGNORECASE)
_POSE_KEYS = ("X", "Y", "Z", "Yaw", "Pitch", "Roll")
_VEC_KEYS = ("X", "Y", "Z")


def parse_stroke_property(properties: dict[str, Any]) -> float | None:
    """Return a positive stroke/length value from bilingual mechanic properties."""
    for raw_key, raw_value in properties.items():
        key = str(raw_key).strip().lower()
        compact_key = re.sub(r"\s+", "", key)
        if "time" in key or "時間" in key:
            continue
        matches = (
            key in {"stroke", "travel", "cylinder length"}
            or "stroke" in key
            or "travel" in key
            or "cylinder length" in key
            or "開閉ストローク幅" in compact_key
            or "ストローク長" in compact_key
            or "シリンダ長" in compact_key
        )
        if not matches:
            continue
        match = re.search(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)", str(raw_value).replace(",", ""))
        if match:
            value = float(match.group(0))
            if value > 0:
                return value
    return None


def get_rotate_sign(properties: dict[str, Any]) -> int:
    """Return the model's configured rotation sign (English keys take precedence)."""
    english_value: str | None = None
    japanese_value: str | None = None
    english_present = False
    for raw_key, raw_value in properties.items():
        key = str(raw_key).strip().lower()
        if key == "rotate direction":
            english_present = True
            english_value = str(raw_value)
        elif str(raw_key).strip() == "回転方向" and japanese_value is None:
            japanese_value = str(raw_value)
    value = english_value if english_present else japanese_value
    if value is None:
        return 1
    normalized = re.sub(r"\s+", "", value).lower()
    if normalized in {"ccw", "counterclockwise"}:
        return 1
    if normalized in {"cw", "clockwise"}:
        return -1
    return 1


def matches_part_name(part_key: str, candidate: str) -> bool:
    """Match part names safely, requiring delimited single-letter axis hints."""
    part = part_key.strip().lower()
    hint = candidate.strip().lower()
    if not hint:
        return False
    if len(hint) == 1:
        return re.search(rf"(?:^|[_\s-]){re.escape(hint)}(?:$|[_\s-])", part) is not None
    return hint in part


def _parse_xml_bytes(raw: bytes) -> ET.Element | None:
    """Decode UTF-8 (with optional BOM) and parse XML safely; return ``None`` on error."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    if _DOCTYPE_OR_ENTITY_RE.search(text):
        return None
    try:
        return ET.fromstring(text)
    except ET.ParseError:
        return None


def _is_cad_entry(filename: str) -> bool:
    norm = filename.replace("\\", "/")
    norm_lower = norm.lower()
    return (
        norm_lower.startswith("cad/")
        or "/cad/" in norm_lower
        or ".filedetails/" in norm_lower
    )


def _to_number_or_str(text: str | None) -> float | str:
    val = (text or "").strip()
    if not val:
        return ""
    try:
        return float(val)
    except ValueError:
        return val


def _parse_pose_element(elem: ET.Element | None) -> dict[str, float | str] | str | None:
    if elem is None:
        return None
    children = list(elem)
    if children:
        out: dict[str, float | str] = {}
        for child in children:
            tag = child.tag.split("}")[-1]
            out[tag] = _to_number_or_str(child.text)
        return out
    text = (elem.text or "").strip()
    return text if text else None


def _local_tag(elem: ET.Element) -> str:
    return elem.tag.split("}")[-1]


def _find_child(parent: ET.Element, tag_name: str) -> ET.Element | None:
    for child in parent:
        if _local_tag(child) == tag_name:
            return child
    return None


def _find_children(parent: ET.Element, tag_name: str) -> list[ET.Element]:
    return [child for child in parent if _local_tag(child) == tag_name]


def _find_text(parent: ET.Element, tag_name: str) -> str:
    child = _find_child(parent, tag_name)
    if child is None or child.text is None:
        return ""
    return child.text.strip()


def _parse_model_data(raw: bytes) -> dict[str, Any] | None:
    root = _parse_xml_bytes(raw)
    if root is None:
        return None
    if _local_tag(root) == "ModelData":
        md = root
    else:
        md = None
        for elem in root.iter():
            if _local_tag(elem) == "ModelData":
                md = elem
                break
        if md is None:
            return None

    dep_el = _find_child(md, "DependingData")
    dep = dep_el if dep_el is not None else md
    mech_el = _find_child(md, "MechanicalData")
    mech = mech_el if mech_el is not None else md

    variables: list[dict[str, Any]] = []
    var_list = _find_child(dep, "VariableList")
    if var_list is not None:
        for var_el in _find_children(var_list, "Variable"):
            vt_el = None
            for sub in var_el.iter():
                if _local_tag(sub) == "ValueType":
                    vt_el = sub
                    break
            value_type = (vt_el.text or "").strip() if vt_el is not None else ""
            variables.append(
                {
                    "name": _find_text(var_el, "VariableName"),
                    "value_type": value_type,
                    "is_rotate": _find_text(var_el, "IsRotate").lower() == "true",
                    "axis_tracking_id": _find_text(var_el, "AxisTrackingId"),
                    "convert_coefficient": _find_text(var_el, "ConvertCoefficient"),
                    "description": _find_text(var_el, "Description"),
                }
            )

    move_directions: list[dict[str, Any]] = []
    move_el = _find_child(mech, "MoveDirection")
    if move_el is not None:
        for val_el in _find_children(move_el, "Value"):
            key = (
                _find_text(val_el, "Key")
                or val_el.attrib.get("key", "")
                or val_el.attrib.get("Key", "")
            ).strip()
            direction: list[float | str] = []
            vec_source = val_el
            if _find_child(val_el, "X") is None:
                for sub in val_el:
                    if _find_child(sub, "X") is not None:
                        vec_source = sub
                        break
            for axis_key in _VEC_KEYS:
                direction.append(_to_number_or_str(_find_text(vec_source, axis_key)))
            move_directions.append(
                {
                    "key": key,
                    "direction": direction,
                    "arrow_type": _find_text(val_el, "SelectedArrowType"),
                }
            )

    rotate_axes: list[dict[str, Any]] = []
    rot_el = _find_child(mech, "RotateAxis")
    if rot_el is not None:
        for ax_el in _find_children(rot_el, "Axis"):
            entry: dict[str, Any] = {
                "key": (
                    _find_text(ax_el, "Key")
                    or ax_el.attrib.get("key", "")
                    or ax_el.attrib.get("Key", "")
                ).strip()
            }
            val_el = _find_child(ax_el, "Value")
            pose_src = val_el if val_el is not None else ax_el
            for field in _POSE_KEYS:
                child = _find_child(pose_src, field)
                if child is not None:
                    entry[field] = _to_number_or_str(child.text)
            rotate_axes.append(entry)

    properties: dict[str, str] = {}
    prop_list = _find_child(mech, "PropertyList")
    if prop_list is not None:
        for prop_el in _find_children(prop_list, "Property"):
            desc = _find_text(prop_el, "Description")
            val = _find_text(prop_el, "Value")
            if desc and val:
                properties[desc] = val
    joints: list[dict[str, Any]] = []
    for elem in mech.iter():
        tag = _local_tag(elem)
        if not (tag.startswith("Joint") or tag.startswith("MechanicsJointItem")):
            continue
        target1 = _find_text(elem, "Target1_SelectedParts") or _find_text(elem, "Parent")
        target2 = _find_text(elem, "Target2_SelectedParts") or _find_text(elem, "Child")
        joint_setting = _find_child(elem, "JointSettingModel")
        setting = joint_setting if joint_setting is not None else elem
        joint_type = _find_text(setting, "JointType") or _find_text(elem, "JointType")
        if not (joint_type or target1 or target2):
            continue
        joints.append(
            {
                "joint_type": joint_type,
                "target1": target1,
                "target2": target2,
            }
        )

    result: dict[str, Any] = {
        "mecha_type": _find_text(mech, "MechaType"),
        "file_version": _find_text(mech, "FileVersion"),
        "local_position": _parse_pose_element(_find_child(dep, "LocalPosition")),
        "world_position": _parse_pose_element(_find_child(dep, "WorldPosition")),
        "tcp": _parse_pose_element(_find_child(dep, "ToolCenterPoint")),
        "has_multiple_hulls": _find_child(dep, "IsUseMultipleHullsList") is not None,
        "variables": variables,
        "move_directions": move_directions,
        "rotate_axes": rotate_axes,
        "properties": properties,
    }
    stroke_mm = parse_stroke_property(properties)
    if stroke_mm is not None:
        result["stroke_mm"] = stroke_mm
    if any(str(key).strip().lower() in {"rotate direction", "回転方向"} for key in properties):
        result["rotate_sign"] = get_rotate_sign(properties)
    if joints:
        result["joints"] = joints
    return result


def _find_model_xml_bytes(
    entity_id: str,
    xml_entries: list[tuple[str, bytes]],
) -> bytes | None:
    target = entity_id.strip().lower()
    if not target:
        return None
    suffix_stem_match: bytes | None = None
    for norm_lower, raw in xml_entries:
        stem = Path(norm_lower).stem
        if stem == target:
            return raw
        if suffix_stem_match is None and stem.endswith(target):
            suffix_stem_match = raw
    return suffix_stem_match


def _cad_parts_for_entity(entity_id: str, cad_filenames: list[str]) -> list[str]:
    target = entity_id.strip().lower()
    if not target:
        return []
    cad_needle = f"/cad/{target}/"
    fd_needle = f"/{target}.filedetails/"
    parts: set[str] = set()
    for norm in cad_filenames:
        padded_lower = f"/{norm}".lower()
        if (cad_needle in padded_lower or fd_needle in padded_lower) and norm.lower().endswith(".obj"):
            parts.add(Path(norm).stem)
    return sorted(parts)


def _strip_cad_ext(raw_name: str) -> str:
    return re.sub(r"\.(step|stp|obj)$", "", raw_name.strip(), flags=re.IGNORECASE)


def _parse_custom_mechanics(raw: bytes) -> dict[str, Any] | None:
    """Parse ``<CustomMechanics>`` SOAP XML metadata without reading mesh payloads."""
    root = _parse_xml_bytes(raw)
    if root is None:
        return None

    by_id: dict[str, ET.Element] = {}
    cm_root: ET.Element | None = None
    for elem in root.iter():
        ref_id = (elem.attrib.get("id") or "").strip()
        if ref_id:
            by_id[ref_id] = elem
        if cm_root is None and _local_tag(elem) == "CustomMechanics":
            cm_root = elem

    if cm_root is None:
        return None

    def _resolve(el: ET.Element | None) -> ET.Element | None:
        if el is None:
            return None
        href = (el.attrib.get("href") or "").strip()
        if href.startswith("#"):
            return by_id.get(href[1:].strip())
        return el

    def _resolve_text(parent: ET.Element, tag_name: str) -> str:
        target = _resolve(_find_child(parent, tag_name))
        if target is None or target.text is None:
            return ""
        return target.text.strip()

    def _parse_vec3(el: ET.Element | None) -> list[float | str]:
        if el is None:
            return []
        return [_to_number_or_str(_find_text(el, axis_key)) for axis_key in _VEC_KEYS]

    def _clean_float(val: float) -> float:
        return 0.0 if abs(val) < 1e-12 else val

    def _parse_numeric_vec3(el: ET.Element | None) -> list[float] | None:
        if el is None:
            return None
        vec = _parse_vec3(el)
        if len(vec) != 3 or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vec):
            return None
        return [_clean_float(float(v)) for v in vec]

    def _transform_z_axis(tf_el: ET.Element | None) -> list[float] | None:
        if tf_el is None:
            return None
        x_vec = _parse_numeric_vec3(_resolve(_find_child(tf_el, "XAxis")))
        y_vec = _parse_numeric_vec3(_resolve(_find_child(tf_el, "YAxis")))
        if x_vec is None or y_vec is None:
            return None
        cx = x_vec[1] * y_vec[2] - x_vec[2] * y_vec[1]
        cy = x_vec[2] * y_vec[0] - x_vec[0] * y_vec[2]
        cz = x_vec[0] * y_vec[1] - x_vec[1] * y_vec[0]
        mag = (cx * cx + cy * cy + cz * cz) ** 0.5
        if mag < 1e-12:
            return None
        return [_clean_float(cx / mag), _clean_float(cy / mag), _clean_float(cz / mag)]

    def _parse_optional_float(parent: ET.Element, tag_name: str) -> float | None:
        txt = _resolve_text(parent, tag_name)
        if not txt:
            return None
        try:
            return _clean_float(float(txt))
        except ValueError:
            return None

    cad_parts: list[str] = []
    move_directions: list[dict[str, Any]] = []
    rotate_axes: list[dict[str, Any]] = []
    joints: list[dict[str, Any]] = []
    variables: list[dict[str, Any]] = []
    properties: dict[str, str] = {}
    seen_vars: set[str] = set()

    for elem in cm_root.iter():
        if _local_tag(elem) != "Property":
            continue
        desc = _find_text(elem, "Description") or elem.attrib.get("Description", "")
        val = _find_text(elem, "Value") or elem.attrib.get("Value", "")
        if desc and val:
            properties[desc.strip()] = val.strip()

    joint_count_txt = _find_text(cm_root, "MechanicsJointItemCount")
    if joint_count_txt:
        try:
            joint_count = int(joint_count_txt)
        except ValueError:
            joint_count = 0
        if joint_count > 0:
            properties["JointCount"] = str(joint_count)

    for child in cm_root:
        tag = _local_tag(child)
        if re.match(r"^CustomMechanicsItem\d+$", tag):
            item_el = _resolve(child)
            if item_el is None:
                continue
            item_key = _resolve_text(item_el, "ItemKey")
            wf_name = _resolve_text(item_el, "WavefrontFileName")
            if item_key:
                cad_parts.append(_strip_cad_ext(item_key))
            elif wf_name:
                cad_parts.append(Path(wf_name.replace("\\", "/")).stem)
        elif re.match(r"^MechanicsMovableDirectionItem\d+$", tag):
            dir_item = _resolve(child)
            if dir_item is None:
                continue
            model_el = _resolve(_find_child(dir_item, "MechanicsMovableDirectionModel"))
            if model_el is None:
                continue
            raw_key = _resolve_text(model_el, "ItemKey")
            key = _strip_cad_ext(raw_key)
            mech_type = _resolve_text(model_el, "MechanicsType")
            direction = _parse_vec3(_find_child(model_el, "DirectionVector"))
            if "rotat" in mech_type.lower():
                rot_center = _resolve(_find_child(model_el, "RotateCenterPosition"))
                z_axis = _transform_z_axis(rot_center)
                rot_entry: dict[str, Any] = {
                    "key": key,
                    "direction": z_axis if z_axis is not None else direction,
                }
                if rot_center is not None:
                    pivot_offset = _parse_numeric_vec3(_resolve(_find_child(rot_center, "Offset")))
                    if pivot_offset is not None:
                        rot_entry["pivot_offset"] = pivot_offset
                        rot_entry["pivot_relative_to_bbox_center"] = True
                rotate_axes.append(rot_entry)
            else:
                move_directions.append(
                    {
                        "key": key,
                        "direction": direction,
                        "arrow_type": _resolve_text(model_el, "ArrowIndex"),
                    }
                )
        elif re.match(r"^MechanicsJointItem\d+$", tag):
            joint_item = _resolve(child)
            if joint_item is None:
                continue
            target1 = _strip_cad_ext(
                _resolve_text(joint_item, "Target1_SelectedParts")
                or _resolve_text(joint_item, "Parent")
                or _resolve_text(joint_item, "ParentPart")
            )
            target2 = _strip_cad_ext(
                _resolve_text(joint_item, "Target2_SelectedParts")
                or _resolve_text(joint_item, "Child")
                or _resolve_text(joint_item, "ChildPart")
            )
            joint_setting = _resolve(_find_child(joint_item, "JointSettingModel"))
            if joint_setting is None:
                joint_setting = joint_item
            joint_type = _resolve_text(joint_setting, "JointType")
            joint_point = _resolve(_find_child(joint_setting, "JointPoint"))
            point = (
                _parse_numeric_vec3(_resolve(_find_child(joint_point, "Offset")))
                if joint_point is not None
                else None
            )
            axis = _transform_z_axis(joint_point)
            min_angle = _parse_optional_float(joint_setting, "MinimumAngle")
            max_angle = _parse_optional_float(joint_setting, "MaximumAngle")
            if not (joint_type or target1 or target2):
                continue
            joint_entry: dict[str, Any] = {
                "joint_type": joint_type,
                "target1": target1,
                "target2": target2,
            }
            if point is not None:
                joint_entry["point"] = point
            if axis is not None:
                joint_entry["axis"] = axis
            if min_angle is not None:
                joint_entry["min_angle"] = min_angle
            if max_angle is not None:
                joint_entry["max_angle"] = max_angle
            joints.append(joint_entry)
        elif re.match(r"^MovableMotionPart\d+$", tag):
            part_el = _resolve(child)
            if part_el is None:
                continue
            cur_lin = _resolve_text(part_el, "CurrentLinearPositionIoName")
            cur_rot = _resolve_text(part_el, "CurrentRotatePositionIoName")
            start_io = _resolve_text(part_el, "StartIoName")
            if cur_rot:
                var_name = cur_rot
                is_rotate = True
            elif cur_lin:
                var_name = cur_lin
                is_rotate = False
            else:
                var_name = start_io
                is_rotate = False
            if var_name and var_name not in seen_vars:
                seen_vars.add(var_name)
                variables.append(
                    {
                        "name": var_name,
                        "value_type": "",
                        "is_rotate": is_rotate,
                    }
                )

    result: dict[str, Any] = {
        "mecha_type": "CustomMechanics",
        "variables": variables,
        "move_directions": move_directions,
        "rotate_axes": rotate_axes,
        "properties": properties,
    }
    stroke_mm = parse_stroke_property(properties)
    if stroke_mm is not None:
        result["stroke_mm"] = stroke_mm
    if any(str(key).strip().lower() in {"rotate direction", "回転方向"} for key in properties):
        result["rotate_sign"] = get_rotate_sign(properties)
    if joints:
        result["joints"] = joints
    if cad_parts:
        result["cad_parts"] = cad_parts
    return result


def inspect_sim3d(project: Project) -> dict[str, Any]:
    """Inspect 3D simulation metadata in a ``Project`` without reading CAD payloads."""
    cad_filenames: list[str] = []
    cad_uncompressed_bytes = 0
    has_hulobj = False

    for info in project.infos:
        if info.is_dir():
            continue
        norm = info.filename.replace("\\", "/")
        if _is_cad_entry(norm):
            cad_filenames.append(norm)
            cad_uncompressed_bytes += int(info.file_size)
            if norm.lower().endswith(".hulobj"):
                has_hulobj = True

    cad_entry_count = len(cad_filenames)

    xml_entries: list[tuple[str, bytes]] = []
    oem_entries: list[bytes] = []
    for name, raw in project._iter_entries():
        norm_lower = name.replace("\\", "/").lower()
        if _is_cad_entry(norm_lower):
            continue
        if norm_lower.endswith(".oem"):
            oem_entries.append(raw)
        elif norm_lower.endswith(".xml"):
            xml_entries.append((norm_lower, raw))

    models: list[dict[str, Any]] = []
    primitives: list[dict[str, str]] = []
    shape_scripts: list[dict[str, str]] = []
    shape_script_sequences: list[dict[str, str]] = []

    for oem_raw in oem_entries:
        root = _parse_xml_bytes(oem_raw)
        if root is None:
            continue
        for ent in root.iter():
            if _local_tag(ent) != "Entity":
                continue
            ent_type = (ent.attrib.get("type") or "").strip()
            ent_subtype = (ent.attrib.get("subtype") or "").strip()
            name = (ent.attrib.get("name") or "").strip()
            entity_id = (ent.attrib.get("id") or "").strip()
            comment = (ent.attrib.get("comment") or ent.attrib.get("Comment") or "").strip()

            if ent_type in ("PhrEquipmentObject", "PhrEquipmentObjectCad"):
                is_cad_model = (
                    ent_type == "PhrEquipmentObjectCad"
                    or ent_subtype == "PhrEquipmentObjectCad"
                )
                model: dict[str, Any] = {
                    "entity_type": ent_subtype if is_cad_model else ent_type,
                    "name": name,
                    "entity_id": entity_id,
                    "comment": comment,
                    "mecha_type": "",
                    "file_version": "",
                    "local_position": None,
                    "world_position": None,
                    "tcp": None,
                    "has_multiple_hulls": False,
                    "variables": [],
                    "move_directions": [],
                    "rotate_axes": [],
                    "properties": {},
                    "cad_parts": _cad_parts_for_entity(entity_id, cad_filenames),
                }
                if is_cad_model or ent_type == "PhrEquipmentObject":
                    md_raw = _find_model_xml_bytes(entity_id, xml_entries)
                    if md_raw is not None:
                        parsed = _parse_model_data(md_raw)
                        if parsed is not None:
                            model.update(parsed)
                models.append(model)
            elif ent_type == "CustomMechanics":
                cm_model: dict[str, Any] = {
                    "entity_type": ent_type,
                    "name": name,
                    "entity_id": entity_id,
                    "comment": comment,
                    "mecha_type": "CustomMechanics",
                    "file_version": "",
                    "local_position": None,
                    "world_position": None,
                    "tcp": None,
                    "has_multiple_hulls": False,
                    "variables": [],
                    "move_directions": [],
                    "rotate_axes": [],
                    "properties": {},
                    "cad_parts": _cad_parts_for_entity(entity_id, cad_filenames),
                }
                cm_raw = _find_model_xml_bytes(entity_id, xml_entries)
                if cm_raw is not None:
                    parsed_cm = _parse_custom_mechanics(cm_raw)
                    if parsed_cm is not None:
                        cm_model.update(parsed_cm)
                models.append(cm_model)
            elif ent_type == "AppMgr3D" or ent_type.startswith("AppMgr3D/"):
                subtype = (
                    ent_subtype
                    if ent_type == "AppMgr3D"
                    else ent_type.split("/", 1)[1]
                )
                if subtype == "ShapeScript":
                    shape_scripts.append({"name": name, "entity_id": entity_id})
                elif subtype == "ShapeScriptSequence":
                    shape_script_sequences.append({"name": name, "entity_id": entity_id})
                elif subtype:
                    primitives.append({"type": subtype, "name": name, "entity_id": entity_id})

    has_sim3d = bool(
        models
        or primitives
        or shape_scripts
        or shape_script_sequences
        or cad_entry_count > 0
    )

    return {
        "project": project.path.name,
        "has_sim3d": has_sim3d,
        "cad_entry_count": cad_entry_count,
        "cad_uncompressed_bytes": cad_uncompressed_bytes,
        "has_hulobj": has_hulobj,
        "models": models,
        "primitives": primitives,
        "shape_scripts": shape_scripts,
        "shape_script_sequences": shape_script_sequences,
    }


def _format_size_mb(size_bytes: int) -> str:
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def format_sim3d_report(summary: dict[str, Any]) -> str:
    """Format an ``inspect_sim3d`` summary dict into a readable text report."""
    if not summary.get("has_sim3d"):
        return "No embedded 3D simulation data found."

    lines: list[str] = [
        f"3D Simulation Metadata: {summary['project']}",
        (
            f"  CAD entries: {summary['cad_entry_count']} "
            f"({_format_size_mb(summary['cad_uncompressed_bytes'])} uncompressed)"
            + (" [has .hulobj]" if summary.get("has_hulobj") else "")
        ),
    ]

    models = summary.get("models") or []
    lines.append(f"  Models ({len(models)}):")
    for m in models:
        label = m.get("name") or m.get("entity_id") or "<unnamed>"
        mecha = m.get("mecha_type") or ""
        header = f"    - {label} ({m['entity_type']}"
        if mecha:
            header += f", MechaType={mecha}"
        if m.get("file_version"):
            header += f", v{m['file_version']}"
        header += ")"
        lines.append(header)
        if m.get("comment"):
            lines.append(f"      Comment: {m['comment']}")
        if m.get("stroke_mm") is not None:
            lines.append(f"      Stroke: {m['stroke_mm']:g} mm")
        if m.get("rotate_sign") is not None:
            lines.append(f"      Rotate sign: {m['rotate_sign']:+d}")
        cad_parts = m.get("cad_parts") or []
        if cad_parts:
            lines.append(f"      CAD parts ({len(cad_parts)}): {', '.join(cad_parts)}")
        variables = m.get("variables") or []
        if variables:
            lines.append(f"      Variables ({len(variables)}):")
            for v in variables:
                vtype = v.get("value_type") or "?"
                extra: list[str] = []
                if v.get("is_rotate"):
                    extra.append("rotate")
                if v.get("convert_coefficient"):
                    extra.append(f"scale={v['convert_coefficient']}")
                if v.get("axis_tracking_id"):
                    extra.append(f"axis_id={v['axis_tracking_id']}")
                extra_str = f" [{', '.join(extra)}]" if extra else ""
                lines.append(f"        * {v['name']}: {vtype}{extra_str}")
        if m.get("move_directions"):
            lines.append(f"      Move directions: {len(m['move_directions'])}")
        if m.get("rotate_axes"):
            lines.append(f"      Rotate axes: {len(m['rotate_axes'])}")
        joints = m.get("joints") or []
        if joints:
            lines.append(f"      Joints ({len(joints)}):")
            for j in joints:
                jtype = j.get("joint_type") or "Joint"
                t1 = j.get("target1") or "?"
                t2 = j.get("target2") or "?"
                jline = f"        * {jtype}: {t1} <-> {t2}"
                if j.get("min_angle") is not None or j.get("max_angle") is not None:
                    jline += f" [{j.get('min_angle')}..{j.get('max_angle')} deg]"
                lines.append(jline)
        if m.get("has_multiple_hulls"):
            lines.append("      Multiple hulls: yes")
        props = m.get("properties") or {}
        if props:
            prop_str = ", ".join(f"{k}={v}" for k, v in props.items())
            lines.append(f"      Properties: {prop_str}")

    primitives = summary.get("primitives") or []
    if primitives:
        lines.append(f"  Primitives ({len(primitives)}):")
        for p in primitives:
            lines.append(f"    - {p['type']}: {p.get('name') or p.get('entity_id')}")

    scripts = summary.get("shape_scripts") or []
    if scripts:
        lines.append(f"  ShapeScripts ({len(scripts)}):")
        for s in scripts:
            lines.append(f"    - {s.get('name') or s.get('entity_id')}")

    sequences = summary.get("shape_script_sequences") or []
    if sequences:
        lines.append(f"  ShapeScriptSequences ({len(sequences)}):")
        for s in sequences:
            lines.append(f"    - {s.get('name') or s.get('entity_id')}")

    return "\n".join(lines)
