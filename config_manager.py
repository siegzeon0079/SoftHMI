"""Persistent JSON configuration and motion preset manager for SoftHMI."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from axis_manager import default_axis_config, normalize_axes_list
from i18n import SUPPORTED_LANGUAGES, normalize_language
from maintenance_tracker import DriveMaintenanceRecord
from unit_scaler import DEFAULT_PULSES_PER_REV, DEFAULT_SCALES_BY_UNIT, SUPPORTED_UNITS
from user_roles import DEFAULT_ENGINEER_PIN, DEFAULT_INSTRUCTOR_PIN, ROLE_ENGINEER, ROLE_OPERATOR, VALID_ROLES

DEFAULT_PRESETS: dict[str, dict[str, float]] = {
    "Section0 Test (500k pls)": {
        "distance": 500_000.0,
        "velocity": 500_000.0,
        "accel": 500.0,
        "decel": 500.0,
        "jerk": 0.0,
    },
    "Slow Commissioning (10k pls)": {
        "distance": 10_000.0,
        "velocity": 5_000.0,
        "accel": 2_000.0,
        "decel": 2_000.0,
        "jerk": 0.0,
    },
    "Short Jog/Step (1k pls)": {
        "distance": 1_000.0,
        "velocity": 2_000.0,
        "accel": 5_000.0,
        "decel": 5_000.0,
        "jerk": 0.0,
    },
    "Reverse Return (-500k pls)": {
        "distance": -500_000.0,
        "velocity": 500_000.0,
        "accel": 500.0,
        "decel": 500.0,
        "jerk": 0.0,
    },
}

DEFAULT_CARD_ORDER: list[str] = [
    "grp_axis_power",
    "grp_jog_control",
    "grp_move_relative",
    "grp_motion_status",
]

DEFAULT_UI_CUSTOMIZATION: dict[str, Any] = {
    "station_title": "SoftHMI | NJ301-1100",
    "theme": "Dark Slate (Default)",
    "font_size": 13,
    "touch_mode": False,
    "show_hw_mimic": True,
    "show_motor_gauge": True,
    "show_mc_interlocks": True,
    "show_advanced_profile": True,
    "show_csv_bar": True,
    "card_order": list(DEFAULT_CARD_ORDER),
    "label_overrides": {},
    "custom_widgets": [],
}

DEFAULT_CONFIG: dict[str, Any] = {
    "plc_ip": "192.168.250.1",
    "sim_mode": True,
    "tag_profile": "Test Ladder (Section0)",
    "distance": 500_000.0,
    "velocity": 500_000.0,
    "accel": 500.0,
    "decel": 500.0,
    "jerk": 0.0,
    "selected_preset": "Section0 Test (500k pls)",
    "presets": DEFAULT_PRESETS,
    "display_unit": "pls",
    "scales_by_unit": DEFAULT_SCALES_BY_UNIT,
    "pulses_per_rev": DEFAULT_PULSES_PER_REV,
    "operator_lock": {"enabled": False, "pin": DEFAULT_INSTRUCTOR_PIN},
    "user_roles": {
        "active_role": ROLE_ENGINEER,
        "instructor_pin": DEFAULT_INSTRUCTOR_PIN,
        "engineer_pin": DEFAULT_ENGINEER_PIN,
    },
    "require_alarm_ack": False,
    "ui_customization": DEFAULT_UI_CUSTOMIZATION,
    "smc2_project": {},
    "active_axis_id": "MC_Axis000",
    "axes": [default_axis_config(0).to_dict()],
    "watch_tags": [],
    "maintenance_records": {},
    "language": "en",
}


def _merge_config_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """Merge a raw dictionary with ``DEFAULT_CONFIG`` safely."""
    merged = copy.deepcopy(DEFAULT_CONFIG)
    if not isinstance(raw, dict):
        return merged

    for key in (
        "plc_ip",
        "sim_mode",
        "tag_profile",
        "distance",
        "velocity",
        "accel",
        "decel",
        "jerk",
        "selected_preset",
    ):
        if key in raw:
            merged[key] = raw[key]

    if isinstance(raw.get("presets"), dict):
        presets = copy.deepcopy(DEFAULT_PRESETS)
        for name, vals in raw["presets"].items():
            if isinstance(name, str) and isinstance(vals, dict):
                presets[name] = {
                    "distance": float(vals.get("distance", 500_000.0)),
                    "velocity": float(vals.get("velocity", 500_000.0)),
                    "accel": float(vals.get("accel", 500.0)),
                    "decel": float(vals.get("decel", 500.0)),
                    "jerk": float(vals.get("jerk", 0.0)),
                }
        merged["presets"] = presets

    unit = raw.get("display_unit")
    if isinstance(unit, str) and unit in SUPPORTED_UNITS:
        merged["display_unit"] = unit

    if isinstance(raw.get("scales_by_unit"), dict):
        scales = copy.deepcopy(DEFAULT_SCALES_BY_UNIT)
        for u_name in SUPPORTED_UNITS:
            val = raw["scales_by_unit"].get(u_name)
            if val is not None:
                try:
                    scales[u_name] = max(1e-6, float(val))
                except (TypeError, ValueError):
                    pass
        merged["scales_by_unit"] = scales

    if raw.get("pulses_per_rev") is not None:
        try:
            merged["pulses_per_rev"] = max(1.0, float(raw["pulses_per_rev"]))
        except (TypeError, ValueError):
            pass

    if isinstance(raw.get("operator_lock"), dict):
        op_raw = raw["operator_lock"]
        pin_str = str(op_raw.get("pin", DEFAULT_INSTRUCTOR_PIN)).strip() or DEFAULT_INSTRUCTOR_PIN
        merged["operator_lock"] = {
            "enabled": bool(op_raw.get("enabled", False)),
            "pin": pin_str,
        }

    if isinstance(raw.get("user_roles"), dict):
        ur_raw = raw["user_roles"]
        role = str(ur_raw.get("active_role", ROLE_ENGINEER)).lower()
        if role not in VALID_ROLES:
            role = ROLE_ENGINEER
        inst_pin = str(ur_raw.get("instructor_pin", merged["operator_lock"]["pin"])).strip() or DEFAULT_INSTRUCTOR_PIN
        eng_pin = str(ur_raw.get("engineer_pin", DEFAULT_ENGINEER_PIN)).strip() or DEFAULT_ENGINEER_PIN
        merged["user_roles"] = {
            "active_role": role,
            "instructor_pin": inst_pin,
            "engineer_pin": eng_pin,
        }
    else:
        merged["user_roles"] = {
            "active_role": ROLE_OPERATOR if merged["operator_lock"]["enabled"] else ROLE_ENGINEER,
            "instructor_pin": merged["operator_lock"]["pin"],
            "engineer_pin": DEFAULT_ENGINEER_PIN,
        }

    if isinstance(raw.get("smc2_project"), dict):
        merged["smc2_project"] = copy.deepcopy(raw["smc2_project"])

    merged["axes"] = normalize_axes_list(raw.get("axes"), fallback_cfg=merged)
    valid_axis_ids = [ax["axis_id"] for ax in merged["axes"]]
    active_id = str(raw.get("active_axis_id", "")).strip()
    merged["active_axis_id"] = active_id if active_id in valid_axis_ids else valid_axis_ids[0]

    if isinstance(raw.get("watch_tags"), list):
        merged["watch_tags"] = list(
            dict.fromkeys(str(t).strip() for t in raw["watch_tags"] if str(t).strip())
        )

    if "require_alarm_ack" in raw:
        merged["require_alarm_ack"] = bool(raw["require_alarm_ack"])

    if isinstance(raw.get("ui_customization"), dict):
        ui_raw = raw["ui_customization"]
        ui_cfg = copy.deepcopy(DEFAULT_UI_CUSTOMIZATION)
        if isinstance(ui_raw.get("station_title"), str) and ui_raw["station_title"].strip():
            ui_cfg["station_title"] = ui_raw["station_title"].strip()
        if isinstance(ui_raw.get("theme"), str):
            ui_cfg["theme"] = ui_raw["theme"]
        if ui_raw.get("font_size") is not None:
            try:
                ui_cfg["font_size"] = max(11, min(18, int(ui_raw["font_size"])))
            except (TypeError, ValueError):
                pass
        for bool_key in (
            "touch_mode",
            "show_hw_mimic",
            "show_motor_gauge",
            "show_mc_interlocks",
            "show_advanced_profile",
            "show_csv_bar",
        ):
            if bool_key in ui_raw:
                ui_cfg[bool_key] = bool(ui_raw[bool_key])
        order = ui_raw.get("card_order")
        if (
            isinstance(order, list)
            and len(order) == len(DEFAULT_CARD_ORDER)
            and set(order) == set(DEFAULT_CARD_ORDER)
        ):
            ui_cfg["card_order"] = list(order)
        if isinstance(ui_raw.get("label_overrides"), dict):
            ui_cfg["label_overrides"] = {
                str(k): str(v) for k, v in ui_raw["label_overrides"].items() if isinstance(v, str)
            }
        if isinstance(ui_raw.get("custom_widgets"), list):
            valid_cw: list[dict[str, str]] = []
            for item in ui_raw["custom_widgets"]:
                if isinstance(item, dict) and item.get("plc_tag"):
                    valid_cw.append({
                        "id": str(item.get("id", "")),
                        "label": str(item.get("label", "Custom")),
                        "widget_type": str(item.get("widget_type", "Pilot Lamp")),
                        "plc_tag": str(item.get("plc_tag", "")).strip(),
                        "unit": str(item.get("unit", "")),
                        "on_color": str(item.get("on_color", "green")),
                    })
            ui_cfg["custom_widgets"] = valid_cw
        merged["ui_customization"] = ui_cfg

    if isinstance(raw.get("maintenance_records"), dict):
        maint_out: dict[str, dict[str, Any]] = {}
        for k, v in raw["maintenance_records"].items():
            key_str = str(k).strip()
            if key_str and isinstance(v, dict):
                maint_out[key_str] = DriveMaintenanceRecord.from_dict(v, default_key=key_str).to_dict()
        merged["maintenance_records"] = maint_out

    if "language" in raw:
        lang = normalize_language(raw.get("language"))
        merged["language"] = lang if lang in SUPPORTED_LANGUAGES else "en"

    return merged


class ConfigManager:
    """Loads and saves SoftHMI settings and motion presets to JSON."""

    def __init__(self, config_path: Path) -> None:
        self.config_path = config_path

    def load(self) -> dict[str, Any]:
        """Load JSON config merged with defaults."""
        if not self.config_path.exists():
            return copy.deepcopy(DEFAULT_CONFIG)

        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception:
            return copy.deepcopy(DEFAULT_CONFIG)

        return _merge_config_dict(raw)

    def save(self, data: dict[str, Any]) -> None:
        """Persist settings dictionary to JSON safely."""
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            json.dumps(data, indent=2, sort_keys=False),
            encoding="utf-8",
        )

    def export_bundle(self, target_path: Path, data: dict[str, Any]) -> None:
        """Export a validated setup bundle JSON for classroom distribution."""
        target_path.parent.mkdir(parents=True, exist_ok=True)
        bundle = _merge_config_dict(data)
        target_path.write_text(
            json.dumps(bundle, indent=2, sort_keys=False),
            encoding="utf-8",
        )

    def import_bundle(self, source_path: Path) -> dict[str, Any]:
        """Import and validate a setup bundle JSON."""
        raw = json.loads(source_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("Invalid setup bundle JSON: expected an object.")
        return _merge_config_dict(raw)
