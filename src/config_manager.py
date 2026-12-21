"""Persistent JSON configuration and motion preset manager for SoftHMI."""

from __future__ import annotations

import copy
import json
import logging
import math
import os
import tempfile
from pathlib import Path
from typing import Any

from axis_manager import default_axis_config, normalize_axes_list
from i18n import SUPPORTED_LANGUAGES, normalize_language
from maintenance_tracker import DriveMaintenanceRecord
from motion_simulator import (
    STANDARD_SIMULATION_MODEL,
    THREE_SERVO_SEQUENCE_SIMULATION_MODEL,
)
from plc_transport import DEFAULT_BACKEND, VALID_BACKENDS
from unit_scaler import DEFAULT_PULSES_PER_REV, DEFAULT_SCALES_BY_UNIT, SUPPORTED_UNITS
from user_roles import (
    DEFAULT_ENGINEER_PIN,
    DEFAULT_INSTRUCTOR_PIN,
    ROLE_ENGINEER,
    ROLE_OPERATOR,
    VALID_ROLES,
    hash_pin,
    is_pin_hashed,
)

log = logging.getLogger(__name__)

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
    "show_travel_bar": True,
    "show_move_exec": True,
    "card_order": list(DEFAULT_CARD_ORDER),
    "label_overrides": {},
    "custom_widgets": [],
    "custom_panel_position": "bottom",
}

DEFAULT_CONFIG: dict[str, Any] = {
    "plc_ip": "192.168.250.1",
    "connection_backend": DEFAULT_BACKEND,
    "sim_mode": True,
    "simulation_model": STANDARD_SIMULATION_MODEL,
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


def _safe_float(val: Any, default: float) -> float:
    """Convert ``val`` to a finite float, returning ``default`` on invalid or non-finite input."""
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def _atomic_write_text(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically via a same-directory temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _has_plaintext_pins(raw: dict[str, Any]) -> bool:
    """Return True if ``raw`` contains any non-empty unhashed PIN strings."""
    op_raw = raw.get("operator_lock")
    if isinstance(op_raw, dict):
        pin = op_raw.get("pin")
        if isinstance(pin, str) and pin.strip() and not is_pin_hashed(pin.strip()):
            return True
    ur_raw = raw.get("user_roles")
    if isinstance(ur_raw, dict):
        for key in ("instructor_pin", "engineer_pin"):
            pin = ur_raw.get(key)
            if isinstance(pin, str) and pin.strip() and not is_pin_hashed(pin.strip()):
                return True
    return False


def _merge_config_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """Merge a raw dictionary with ``DEFAULT_CONFIG`` safely."""
    merged = copy.deepcopy(DEFAULT_CONFIG)
    if not isinstance(raw, dict):
        raw = {}

    for key in ("plc_ip", "tag_profile", "selected_preset"):
        if key in raw and isinstance(raw[key], str):
            merged[key] = raw[key]
    if "sim_mode" in raw:
        merged["sim_mode"] = bool(raw["sim_mode"])
    backend = str(raw.get("connection_backend", DEFAULT_BACKEND)).strip().lower()
    if backend in VALID_BACKENDS:
        merged["connection_backend"] = backend
    simulation_model = raw.get("simulation_model", STANDARD_SIMULATION_MODEL)
    if simulation_model in (
        STANDARD_SIMULATION_MODEL,
        THREE_SERVO_SEQUENCE_SIMULATION_MODEL,
    ):
        merged["simulation_model"] = simulation_model
    for key in ("distance", "velocity", "accel", "decel", "jerk"):
        if key in raw:
            merged[key] = _safe_float(raw[key], float(DEFAULT_CONFIG[key]))

    if isinstance(raw.get("presets"), dict):
        presets = copy.deepcopy(DEFAULT_PRESETS)
        for name, vals in raw["presets"].items():
            if isinstance(name, str) and isinstance(vals, dict):
                presets[name] = {
                    "distance": _safe_float(vals.get("distance"), 500_000.0),
                    "velocity": _safe_float(vals.get("velocity"), 500_000.0),
                    "accel": _safe_float(vals.get("accel"), 500.0),
                    "decel": _safe_float(vals.get("decel"), 500.0),
                    "jerk": _safe_float(vals.get("jerk"), 0.0),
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
                    fval = float(val)
                    if math.isfinite(fval):
                        scales[u_name] = max(1e-6, fval)
                except (TypeError, ValueError) as exc:
                    log.debug("Invalid scales_by_unit[%s] config value ignored: %s", u_name, exc)
        merged["scales_by_unit"] = scales

    if raw.get("pulses_per_rev") is not None:
        try:
            fval = float(raw["pulses_per_rev"])
            if math.isfinite(fval):
                merged["pulses_per_rev"] = max(1.0, fval)
        except (TypeError, ValueError) as exc:
            log.debug("Invalid pulses_per_rev config value ignored: %s", exc)

    op_raw = raw.get("operator_lock") if isinstance(raw.get("operator_lock"), dict) else {}
    raw_op_pin = str(op_raw.get("pin", DEFAULT_INSTRUCTOR_PIN)).strip() or DEFAULT_INSTRUCTOR_PIN
    op_pin_hash = hash_pin(raw_op_pin)
    merged["operator_lock"] = {
        "enabled": bool(op_raw.get("enabled", False)),
        "pin": op_pin_hash,
    }

    if isinstance(raw.get("user_roles"), dict):
        ur_raw = raw["user_roles"]
        role = str(ur_raw.get("active_role", ROLE_ENGINEER)).lower()
        if role not in VALID_ROLES:
            role = ROLE_ENGINEER
        inst_raw = str(ur_raw.get("instructor_pin", "")).strip()
        inst_pin_hash = hash_pin(inst_raw) if inst_raw else op_pin_hash
        eng_raw = str(ur_raw.get("engineer_pin", "")).strip()
        eng_pin_hash = hash_pin(eng_raw) if eng_raw else hash_pin(DEFAULT_ENGINEER_PIN)
        merged["user_roles"] = {
            "active_role": role,
            "instructor_pin": inst_pin_hash,
            "engineer_pin": eng_pin_hash,
        }
    else:
        merged["user_roles"] = {
            "active_role": ROLE_OPERATOR if merged["operator_lock"]["enabled"] else ROLE_ENGINEER,
            "instructor_pin": op_pin_hash,
            "engineer_pin": hash_pin(DEFAULT_ENGINEER_PIN),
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
            except (TypeError, ValueError) as exc:
                log.debug("Invalid ui_customization.font_size config value ignored: %s", exc)
        for bool_key in (
            "touch_mode",
            "show_hw_mimic",
            "show_motor_gauge",
            "show_mc_interlocks",
            "show_advanced_profile",
            "show_csv_bar",
            "show_travel_bar",
            "show_move_exec",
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
        if isinstance(ui_raw.get("custom_panel_position"), str):
            pos_val = ui_raw["custom_panel_position"].strip().lower()
            if pos_val in ("top", "bottom"):
                ui_cfg["custom_panel_position"] = pos_val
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
        """Load JSON config merged with defaults and migrate plain-text PINs on disk."""
        if not self.config_path.exists():
            return _merge_config_dict({})

        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception:
            return _merge_config_dict({})

        merged = _merge_config_dict(raw)
        if isinstance(raw, dict) and _has_plaintext_pins(raw):
            try:
                self.save(merged)
            except OSError as exc:
                log.debug("Config PIN migration save failed: %s", exc)
        return merged

    def save(self, data: dict[str, Any]) -> None:
        """Persist settings dictionary to JSON atomically with hashed PINs."""
        payload = copy.deepcopy(data)
        op = payload.get("operator_lock")
        if isinstance(op, dict) and isinstance(op.get("pin"), str) and op["pin"].strip():
            op["pin"] = hash_pin(op["pin"].strip())
        ur = payload.get("user_roles")
        if isinstance(ur, dict):
            for key in ("instructor_pin", "engineer_pin"):
                if isinstance(ur.get(key), str) and ur[key].strip():
                    ur[key] = hash_pin(ur[key].strip())
        _atomic_write_text(
            self.config_path,
            json.dumps(payload, indent=2, sort_keys=False),
        )

    def export_bundle(
        self,
        target_path: Path,
        data: dict[str, Any],
        *,
        include_pins: bool = False,
    ) -> None:
        """Export a validated setup bundle JSON for classroom distribution (PINs stripped by default)."""
        bundle = _merge_config_dict(data)
        if not include_pins:
            bundle["operator_lock"].pop("pin", None)
            bundle["user_roles"].pop("instructor_pin", None)
            bundle["user_roles"].pop("engineer_pin", None)
        _atomic_write_text(
            target_path,
            json.dumps(bundle, indent=2, sort_keys=False),
        )

    def import_bundle(
        self,
        source_path: Path,
        *,
        fallback_pins: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Import and validate a setup bundle JSON."""
        raw = json.loads(source_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("Invalid setup bundle JSON: expected an object.")
        merged = _merge_config_dict(raw)
        if fallback_pins:
            op_raw = raw.get("operator_lock") if isinstance(raw.get("operator_lock"), dict) else {}
            ur_raw = raw.get("user_roles") if isinstance(raw.get("user_roles"), dict) else {}
            if "pin" not in op_raw and "instructor_pin" not in ur_raw:
                fb_inst = fallback_pins.get("instructor_pin", "").strip()
                if fb_inst:
                    hashed_inst = hash_pin(fb_inst)
                    merged["operator_lock"]["pin"] = hashed_inst
                    merged["user_roles"]["instructor_pin"] = hashed_inst
            if "engineer_pin" not in ur_raw:
                fb_eng = fallback_pins.get("engineer_pin", "").strip()
                if fb_eng:
                    merged["user_roles"]["engineer_pin"] = hash_pin(fb_eng)
        return merged
