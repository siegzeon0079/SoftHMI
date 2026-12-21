"""Accurax G5 (R88D-KN* / CN7 USB) direct USB protocol & bench commissioning client.

Implements CN7 USB packet framing/checksums and standalone drive info,
``Pn*`` parameter dump/backup into :class:`~drive_snapshots.DriveSnapshot`,
alarm history readback, and Servo-OFF-interlocked writes (locked OFF by
default until Gate B live hardware trace verification).
"""

from __future__ import annotations

import math
import struct
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from usb_transport import UsbDirectTransport, UsbOperationCancelledError, UsbTransportError

from drive_snapshots import DriveSnapshot, save_drive_snapshot
from error_codes import decode_g5_sub_error, format_g5_alarm_code
from g5_catalog import (
    G5_MAGIC_CONFIG_APPLY,
    G5_MAGIC_RESTORE_DEFAULTS,
    G5_MAGIC_SAVE_EEPROM,
    decode_unit_version,
    lookup_coe_object,
    lookup_drive_by_product_code,
    validate_sdo_write,
)
from g5_decoders import (
    CiA402Status,
    G5DigitalInputs,
    G5Statusword1,
    decode_cia402_statusword,
    decode_g5_digital_inputs,
    decode_g5_statusword1,
)
from smc2_reader import pn_to_coe

# G5 / MINAS A5 CN7 USB command codes (verified against Gate B hardware trace)
G5_USB_CMD_DRIVE_INFO = 0x01
G5_USB_CMD_READ_PARAM = 0x10
G5_USB_CMD_WRITE_PARAM = 0x11
G5_USB_CMD_ALARM_HISTORY = 0x20
G5_USB_CMD_BENCH_JOG = 0x30

G5_USB_BENCH_JOG_MAX_TORQUE_PCT = 30.0
G5_USB_BENCH_JOG_MAX_RPM = 100.0

DEFAULT_G5_BENCH_PARAMS: tuple[str, ...] = (
    "Pn000",
    "Pn001",
    "Pn002",
    "Pn003",
    "Pn004",
    "Pn013",
    "Pn014",
    "Pn100",
    "Pn101",
    "Pn102",
    "Pn110",
    "Pn312",
    "Pn504",
)

G5_NO_CN1_PRESET_PARAMS: tuple[tuple[str, int, str], ...] = (
    ("3504:00", 1, "Pn504 Drive Prohibition Input Selection (disable POT/NOT Error 38.0)"),
    ("3400:00", 0, "Pn400 Input Signal Selection 1 (disable NC STOP)"),
    ("3401:00", 0, "Pn401 Input Signal Selection 2 (disable POT)"),
    ("3402:00", 0, "Pn402 Input Signal Selection 3 (disable NOT)"),
    ("3403:00", 0, "Pn403 Input Signal Selection 4 (disable)"),
    ("3404:00", 0, "Pn404 Input Signal Selection 5 (disable)"),
    ("3405:00", 0, "Pn405 Input Signal Selection 6 (disable)"),
    ("3406:00", 0, "Pn406 Input Signal Selection 7 (disable)"),
    ("3407:00", 0, "Pn407 Input Signal Selection 8 (disable)"),
    ("3410:00", 0, "Pn410 Output Signal Selection 1 (disable BKIR)"),
)

G5_BENCH_FOLLOWING_ERROR_WINDOW: tuple[str, int, str] = (
    "6065:00",
    2_097_152,
    "Pn739 Following Error Window (2 rev on 20-bit encoder)",
)

G5_FACTORY_CN1_DEFAULTS_PRESET: tuple[tuple[str, int, str], ...] = (
    ("3504:00", 0, "Pn504 Drive Prohibition Input Selection (POT/NOT enabled)"),
    ("3400:00", 0x94, "Pn400 Input Signal Selection 1 (default 0x94)"),
    ("3401:00", 0x81, "Pn401 Input Signal Selection 2 (default 0x81)"),
    ("3402:00", 0x82, "Pn402 Input Signal Selection 3 (default 0x82)"),
    ("3403:00", 0x22, "Pn403 Input Signal Selection 4 (default 0x22)"),
    ("3404:00", 0x28, "Pn404 Input Signal Selection 5 (default 0x28)"),
    ("3405:00", 0x21, "Pn405 Input Signal Selection 6 (default 0x21)"),
    ("3406:00", 0x20, "Pn406 Input Signal Selection 7 (default 0x20)"),
    ("3407:00", 0x2E, "Pn407 Input Signal Selection 8 (default 0x2E)"),
    ("3410:00", 0x03, "Pn410 Output Signal Selection 1 (BKIR default 0x03)"),
)

CN1_SAFETY_REMINDERS: tuple[str, ...] = (
    "CN8 STO (SF1/SF2) factory jumper plug or 24 VDC safety relay is still required.",
    "24 VDC holding brake (R88M-K20030H-BS2) must be released safely via an external 24 VDC bench supply (turn off when idle).",
    "Cycle control power after EEPROM save (1010:01) and Config (4100:00) for Attribute C changes to activate.",
)


def build_no_cn1_usb_plan(*, widen_following_error: bool = False) -> list[tuple[str, int, str]]:
    """Build the ordered parameter & EEPROM/Config write plan to disable CN1 I/O."""
    plan = list(G5_NO_CN1_PRESET_PARAMS)
    if widen_following_error:
        plan.append(G5_BENCH_FOLLOWING_ERROR_WINDOW)
    plan.append(("1010:01", G5_MAGIC_SAVE_EEPROM, "Save parameters to EEPROM"))
    plan.append(("4100:00", G5_MAGIC_CONFIG_APPLY, "Apply Attribute C Config"))
    return plan


def build_torque_cap_usb_plan(limit_percent: float = 30.0) -> list[tuple[str, int, str]]:
    """Build the ordered write plan to clamp forward/reverse torque limits in ``0.1%`` units."""
    pct = float(limit_percent)
    if not (0.0 < pct <= 500.0):
        raise ValueError(f"Torque limit percent must be in (0, 500], got {limit_percent!r}.")
    tenths = max(1, min(5000, int(round(pct * 10.0))))
    return [
        ("60E0:00", tenths, f"Positive Torque Limit Value ({pct:.1f}%)"),
        ("60E1:00", tenths, f"Negative Torque Limit Value ({pct:.1f}%)"),
        ("1010:01", G5_MAGIC_SAVE_EEPROM, "Save parameters to EEPROM"),
    ]


def build_factory_cn1_usb_plan() -> list[tuple[str, int, str]]:
    """Build the ordered write plan to restore Omron factory CN1 I/O defaults."""
    plan = list(G5_FACTORY_CN1_DEFAULTS_PRESET)
    plan.append(("1010:01", G5_MAGIC_SAVE_EEPROM, "Save parameters to EEPROM"))
    plan.append(("4100:00", G5_MAGIC_CONFIG_APPLY, "Apply Attribute C Config"))
    return plan


G5_IDENTITY_STRIP_KEYS: frozenset[str] = frozenset(
    {
        "1018:01",
        "1018:02",
        "1018:03",
        "1018:04",
        "1008:00",
        "100A:00",
        "2002:01",
        "10F0:01",
        "4000:00",
        "4001:00",
        "603F:00",
        "6041:00",
        "6064:00",
        "606C:00",
        "6077:00",
        "60F4:00",
        "60FD:00",
    }
)


def sanitize_snapshot_for_clone(
    source: DriveSnapshot,
    *,
    target_node_address: int = 2,
) -> tuple[DriveSnapshot, list[str]]:
    """Strip drive identity and read-only keys from ``source`` for multi-drive cloning."""
    kept: dict[str, str] = {}
    stripped: list[str] = []
    for key, val in source.parameters.items():
        try:
            idx, sub = _resolve_param_index(key)
            norm_coe = f"{idx:04X}:{sub:02X}"
            spec = lookup_coe_object(idx, sub)
            is_ro = spec is not None and spec.access.upper() == "RO"
        except ValueError:
            norm_coe = str(key).strip().upper()
            is_ro = False
        if norm_coe in G5_IDENTITY_STRIP_KEYS or is_ro:
            stripped.append(key)
        else:
            kept[key] = val

    sanitized = DriveSnapshot(
        source="usb_clone",
        project_name=source.project_name or "Drive Clone",
        drive_model=source.drive_model,
        firmware=source.firmware,
        node_address=max(1, int(target_node_address)),
        parameters=kept,
    )
    return sanitized, stripped


def compute_g5_checksum(payload: bytes) -> int:
    """Compute 8-bit two's complement checksum for a G5 CN7 USB frame."""
    return (-sum(payload)) & 0xFF


def pack_g5_frame(node_id: int, mode: int, cmd: int, data: bytes = b"") -> bytes:
    """Pack a G5 CN7 USB command frame: ``[len, node_id, mode, cmd, data..., chk]``."""
    if len(data) > 255:
        raise ValueError(f"G5 USB frame payload too large ({len(data)} > 255 bytes).")
    body = bytes((len(data), node_id & 0xFF, mode & 0xFF, cmd & 0xFF)) + data
    return body + bytes((compute_g5_checksum(body),))


def unpack_g5_frame(raw: bytes) -> tuple[int, int, int, bytes]:
    """Unpack and validate a G5 CN7 USB reply frame into ``(node_id, mode, cmd, data)``."""
    if len(raw) < 5:
        raise UsbTransportError(f"Truncated G5 USB frame ({len(raw)} bytes).")
    data_len = raw[0]
    expected_len = 5 + data_len
    if len(raw) < expected_len:
        raise UsbTransportError(
            f"Incomplete G5 USB frame: expected {expected_len} bytes, got {len(raw)}."
        )
    frame = raw[:expected_len]
    if compute_g5_checksum(frame[:-1]) != frame[-1]:
        raise UsbTransportError("G5 USB frame checksum mismatch.")
    return frame[1], frame[2], frame[3], frame[4:-1]


@dataclass(frozen=True)
class G5UsbDriveInfo:
    """Decoded Accurax G5 drive identity & active alarm state over USB."""

    model: str
    product_code: int
    firmware: str
    serial_number: int
    unit_version: str
    statusword: int
    active_alarm_code: int
    alarm_text: str


@dataclass(frozen=True)
class G5UsbLiveStatus:
    """Live CN7 USB drive identity, decoded CiA 402/STO I/O status, and alarm history."""

    info: G5UsbDriveInfo
    cia402: CiA402Status
    statusword1: G5Statusword1
    digital_inputs: G5DigitalInputs
    active_alarm_code_str: str
    active_alarm_name: str
    active_alarm_action: str
    alarm_history: list[dict[str, Any]]


class G5UsbDirectClient:
    """Standalone Accurax G5 CN7 USB client over :class:`~usb_transport.UsbDirectTransport`."""

    def __init__(
        self,
        transport: UsbDirectTransport,
        *,
        node_id: int = 0,
        allow_hardware_writes: bool = False,
    ) -> None:
        self._tr = transport
        self._node_id = int(node_id) & 0xFF
        self.allow_hardware_writes = bool(allow_hardware_writes)

    def _transact_cmd(self, cmd: int, data: bytes = b"", mode: int = 0x00) -> bytes:
        req = pack_g5_frame(self._node_id, mode, cmd, data)
        rep_raw = self._tr.transact(req, read_size=512)
        rep_node, rep_mode, rep_cmd, rep_data = unpack_g5_frame(rep_raw)
        if rep_node != self._node_id:
            raise UsbTransportError(
                f"G5 USB node ID mismatch: expected {self._node_id}, got {rep_node}."
            )
        if rep_mode & 0x80:
            raise UsbTransportError(
                f"G5 USB command 0x{cmd:02X} returned error mode 0x{rep_mode:02X}."
            )
        if rep_cmd != (cmd & 0xFF):
            raise UsbTransportError(
                f"G5 USB command echo mismatch: expected 0x{cmd:02X}, got 0x{rep_cmd:02X}."
            )
        return rep_data

    def read_drive_info(self) -> G5UsbDriveInfo:
        """Read drive product code, revision/serial, statusword, and active alarm."""
        data = self._transact_cmd(G5_USB_CMD_DRIVE_INFO)
        if len(data) < 16:
            raise UsbTransportError(f"Truncated G5 drive info payload ({len(data)} bytes).")
        product_code, revision_u32, serial_u32, statusword, alarm_code = struct.unpack_from(
            "<IIIHH", data, 0
        )
        sw_ver = data[16:].split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()
        spec = lookup_drive_by_product_code(product_code)
        model = spec.model if spec is not None else f"R88D-KN (0x{product_code:08X})"
        vinfo = decode_unit_version(revision_u32, serial_u32, sw_ver)
        alarm_info = decode_g5_sub_error(alarm_code) if alarm_code else None
        alarm_text = alarm_info.name if alarm_info is not None else ("Normal" if alarm_code == 0 else f"0x{alarm_code:04X}")
        return G5UsbDriveInfo(
            model=model,
            product_code=product_code,
            firmware=vinfo.sw_version or f"rev 0x{revision_u32:08X}",
            serial_number=serial_u32,
            unit_version=vinfo.unit_version,
            statusword=statusword,
            active_alarm_code=alarm_code,
            alarm_text=alarm_text,
        )

    def read_parameter(self, param_code: str) -> int:
        """Read a single G5 parameter (e.g. ``'Pn002'`` or ``'3002'``)."""
        coe_idx, sub = _resolve_param_index(param_code)
        req_data = struct.pack("<HB", coe_idx, sub)
        rep = self._transact_cmd(G5_USB_CMD_READ_PARAM, req_data)
        if len(rep) < 4:
            raise UsbTransportError(f"Truncated G5 parameter reply for {param_code}.")
        spec = lookup_coe_object(coe_idx, sub)
        dtype = spec.data_type.upper() if spec is not None else ""
        if dtype in ("U8", "UINT8", "USINT"):
            return struct.unpack_from("<B", rep, 0)[0]
        if dtype in ("I8", "INT8", "SINT"):
            return struct.unpack_from("<b", rep, 0)[0]
        if dtype in ("U16", "UINT16", "UINT"):
            return struct.unpack_from("<H", rep, 0)[0]
        if dtype in ("I16", "INT16", "INT"):
            return struct.unpack_from("<h", rep, 0)[0]
        if dtype in ("U32", "UINT32", "UDINT"):
            return struct.unpack_from("<I", rep, 0)[0]
        return struct.unpack_from("<i", rep, 0)[0]

    def dump_parameters(
        self,
        param_codes: list[str] | None = None,
        *,
        progress_cb: Callable[[int, int, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> DriveSnapshot:
        """Dump G5 ``Pn*`` parameters over USB into a :class:`DriveSnapshot`."""
        if cancel_check is not None and cancel_check():
            raise UsbOperationCancelledError("G5 USB dump cancelled.")
        info = self.read_drive_info()
        codes = list(param_codes) if param_codes else list(DEFAULT_G5_BENCH_PARAMS)
        total = len(codes)
        params: dict[str, str] = {}
        for idx, code in enumerate(codes, start=1):
            if cancel_check is not None and cancel_check():
                raise UsbOperationCancelledError("G5 USB dump cancelled.")
            val = self.read_parameter(code)
            params[code] = str(val)
            if progress_cb is not None:
                progress_cb(idx, total, code)
        return DriveSnapshot(
            source="usb_direct",
            project_name="USB Bench Capture",
            drive_model=info.model,
            firmware=info.firmware,
            node_address=max(1, self._node_id or 1),
            parameters=params,
        )

    def read_alarm_history(self) -> list[dict[str, Any]]:
        """Read and decode the G5 drive alarm history ring over USB."""
        rep = self._transact_cmd(G5_USB_CMD_ALARM_HISTORY)
        if not rep:
            return []
        count = rep[0]
        entries: list[dict[str, Any]] = []
        offset = 1
        for slot in range(1, count + 1):
            if offset + 2 > len(rep):
                break
            code = struct.unpack_from("<H", rep, offset)[0]
            offset += 2
            decoded = decode_g5_sub_error(code)
            entries.append(
                {
                    "slot": slot,
                    "code": code,
                    "code_str": format_g5_alarm_code(code),
                    "name": decoded.name if decoded else f"0x{code:04X}",
                    "action": decoded.action if decoded else "",
                }
            )
        return entries

    def read_live_status(self) -> G5UsbLiveStatus:
        """Read drive info, ``4000h``/``60FDh`` statuswords, and decoded alarm history over USB."""
        info = self.read_drive_info()
        sw1_raw = self.read_parameter("4000:00")
        di_raw = self.read_parameter("60FD:00")
        history = self.read_alarm_history()

        cia402 = decode_cia402_statusword(info.statusword)
        sw1 = decode_g5_statusword1(sw1_raw)
        di = decode_g5_digital_inputs(di_raw)

        alarm_info = decode_g5_sub_error(info.active_alarm_code) if info.active_alarm_code else None
        code_str = format_g5_alarm_code(info.active_alarm_code)
        alarm_name = alarm_info.name if alarm_info is not None else info.alarm_text
        alarm_action = alarm_info.action if alarm_info is not None else ""
        return G5UsbLiveStatus(
            info=info,
            cia402=cia402,
            statusword1=sw1,
            digital_inputs=di,
            active_alarm_code_str=code_str,
            active_alarm_name=alarm_name,
            active_alarm_action=alarm_action,
            alarm_history=history,
        )

    def write_parameter(self, param_code: str, value: int, *, servo_on: bool = False) -> None:
        """Write a G5 parameter over USB (blocked unless ``allow_hardware_writes=True`` and Servo OFF)."""
        if not self.allow_hardware_writes:
            raise UsbTransportError(
                "G5 USB writes are disabled until Gate B hardware trace verification "
                "(set allow_hardware_writes=True only after bench verification)."
            )
        coe_idx, sub = _resolve_param_index(param_code)
        ok, reason = validate_sdo_write(coe_idx, sub, int(value), servo_on=servo_on, esm_state="OP")
        if not ok:
            raise UsbTransportError(f"G5 USB write blocked for {param_code}: {reason}")
        req_data = struct.pack("<HBI", coe_idx, sub, int(value) & 0xFFFFFFFF)
        self._transact_cmd(G5_USB_CMD_WRITE_PARAM, req_data)

    def _apply_plan_preset(
        self,
        plan: list[tuple[str, int, str]],
        *,
        cancel_label: str,
        servo_off_error: str,
        safety_reminders: list[str],
        power_cycle_required: bool,
        require_servo_off: bool = True,
        backup_path: Path | None = None,
        servo_on: bool | None = None,
        dry_run: bool = False,
        progress_cb: Callable[[int, int, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        if cancel_check is not None and cancel_check():
            raise UsbOperationCancelledError(f"{cancel_label} cancelled.")
        info = self.read_drive_info()
        param_codes = [code for code, _, _ in plan if code not in ("1010:01", "4100:00")]
        backup_snap = self.dump_parameters(
            param_codes=param_codes,
            progress_cb=progress_cb if dry_run else None,
            cancel_check=cancel_check,
        )
        saved_path = save_drive_snapshot(backup_snap, backup_path) if backup_path is not None else None
        effective_servo_on = bool(info.statusword & 0x0004) if servo_on is None else bool(servo_on)

        if dry_run:
            return {
                "applied": False,
                "dry_run": True,
                "drive_model": info.model,
                "servo_on": effective_servo_on,
                "backup_snapshot": backup_snap,
                "backup_path": str(saved_path) if saved_path else "",
                "planned_writes": [(c, v, d) for c, v, d in plan],
                "power_cycle_required": power_cycle_required,
                "safety_reminders": list(safety_reminders),
            }

        if not self.allow_hardware_writes:
            raise UsbTransportError(
                "G5 USB writes are disabled until Gate B hardware trace verification "
                "(set allow_hardware_writes=True only after bench verification)."
            )
        if require_servo_off and effective_servo_on:
            raise UsbTransportError(servo_off_error)

        written: list[tuple[str, int]] = []
        total = len(plan)
        for step, (code, val, _desc) in enumerate(plan, start=1):
            if cancel_check is not None and cancel_check():
                raise UsbOperationCancelledError(f"{cancel_label} cancelled.")
            self.write_parameter(code, val, servo_on=effective_servo_on)
            written.append((code, val))
            if progress_cb is not None:
                progress_cb(step, total, code)

        return {
            "applied": True,
            "dry_run": False,
            "drive_model": info.model,
            "servo_on": effective_servo_on,
            "backup_snapshot": backup_snap,
            "backup_path": str(saved_path) if saved_path else "",
            "written": written,
            "power_cycle_required": power_cycle_required,
            "safety_reminders": list(safety_reminders),
        }

    def apply_no_cn1_preset(
        self,
        *,
        widen_following_error: bool = False,
        backup_path: Path | None = None,
        servo_on: bool | None = None,
        dry_run: bool = False,
        progress_cb: Callable[[int, int, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Backup current CN1 parameters and optionally apply the no-CN1 bench preset."""
        plan = build_no_cn1_usb_plan(widen_following_error=widen_following_error)
        return self._apply_plan_preset(
            plan,
            cancel_label="CN1 disable preset",
            servo_off_error="Turn Servo OFF before applying the CN1 I/O disable preset.",
            safety_reminders=list(CN1_SAFETY_REMINDERS),
            power_cycle_required=True,
            require_servo_off=True,
            backup_path=backup_path,
            servo_on=servo_on,
            dry_run=dry_run,
            progress_cb=progress_cb,
            cancel_check=cancel_check,
        )

    def apply_torque_cap_preset(
        self,
        *,
        limit_percent: float = 30.0,
        backup_path: Path | None = None,
        servo_on: bool | None = None,
        dry_run: bool = False,
        progress_cb: Callable[[int, int, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Backup current torque limits and optionally clamp ``60E0h``/``60E1h`` (default 30%)."""
        plan = build_torque_cap_usb_plan(limit_percent=limit_percent)
        reminders = [
            f"Forward/Reverse torque limits clamped to {float(limit_percent):.1f}% rated torque for bench collision protection.",
        ]
        return self._apply_plan_preset(
            plan,
            cancel_label="Torque cap preset",
            servo_off_error="Turn Servo OFF before applying the torque cap preset.",
            safety_reminders=reminders,
            power_cycle_required=False,
            require_servo_off=False,
            backup_path=backup_path,
            servo_on=servo_on,
            dry_run=dry_run,
            progress_cb=progress_cb,
            cancel_check=cancel_check,
        )

    def apply_factory_cn1_preset(
        self,
        *,
        backup_path: Path | None = None,
        servo_on: bool | None = None,
        dry_run: bool = False,
        progress_cb: Callable[[int, int, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Backup current CN1 parameters and optionally restore Omron factory CN1 I/O defaults."""
        plan = build_factory_cn1_usb_plan()
        reminders = [
            "Ensure field/limit-switch CN1 wiring (POT/NOT/STOP/BKIR) is connected before enabling Servo.",
            "Cycle drive control power after EEPROM save (1010:01) and Config (4100:00) for Attribute C changes to activate.",
        ]
        return self._apply_plan_preset(
            plan,
            cancel_label="Factory CN1 restore preset",
            servo_off_error="Turn Servo OFF before restoring factory CN1 I/O defaults.",
            safety_reminders=reminders,
            power_cycle_required=True,
            require_servo_off=True,
            backup_path=backup_path,
            servo_on=servo_on,
            dry_run=dry_run,
            progress_cb=progress_cb,
            cancel_check=cancel_check,
        )

    def restore_snapshot(
        self,
        snapshot: DriveSnapshot,
        *,
        save_eeprom: bool = True,
        servo_on: bool | None = None,
        progress_cb: Callable[[int, int, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> list[str]:
        """Restore G5 parameters from a :class:`DriveSnapshot` over USB (Servo OFF + writes unlocked)."""
        if not self.allow_hardware_writes:
            raise UsbTransportError(
                "G5 USB writes are disabled until Gate B hardware trace verification "
                "(set allow_hardware_writes=True only after bench verification)."
            )
        if cancel_check is not None and cancel_check():
            raise UsbOperationCancelledError("G5 snapshot restore cancelled.")
        info = self.read_drive_info()
        effective_servo_on = bool(info.statusword & 0x0004) if servo_on is None else bool(servo_on)
        if effective_servo_on:
            raise UsbTransportError("Turn Servo OFF before restoring a G5 USB snapshot.")

        items = list(snapshot.parameters.items())
        total = len(items) + (2 if save_eeprom else 0)
        restored: list[str] = []
        step = 0
        for key, raw_val in items:
            if cancel_check is not None and cancel_check():
                raise UsbOperationCancelledError("G5 snapshot restore cancelled.")
            val = int(str(raw_val).strip(), 0)
            self.write_parameter(key, val, servo_on=effective_servo_on)
            restored.append(key)
            step += 1
            if progress_cb is not None:
                progress_cb(step, total, key)

        if save_eeprom:
            for magic_code, magic_val in (("1010:01", G5_MAGIC_SAVE_EEPROM), ("4100:00", G5_MAGIC_CONFIG_APPLY)):
                if cancel_check is not None and cancel_check():
                    raise UsbOperationCancelledError("G5 snapshot restore cancelled.")
                self.write_parameter(magic_code, magic_val, servo_on=effective_servo_on)
                step += 1
                if progress_cb is not None:
                    progress_cb(step, total, magic_code)
        return restored

    def _resolve_effective_servo_on(self, servo_on: bool | None) -> bool:
        if servo_on is not None:
            return bool(servo_on)
        info = self.read_drive_info()
        return bool(info.statusword & 0x0004)

    def save_eeprom(self, *, servo_on: bool | None = None) -> None:
        """Persist current drive RAM parameters to EEPROM (``1010:01 = 0x65766173``)."""
        if not self.allow_hardware_writes:
            raise UsbTransportError(
                "G5 USB writes are disabled until Gate B hardware trace verification "
                "(set allow_hardware_writes=True only after bench verification)."
            )
        effective_servo_on = self._resolve_effective_servo_on(servo_on)
        self.write_parameter("1010:01", G5_MAGIC_SAVE_EEPROM, servo_on=effective_servo_on)

    def apply_config(self, *, servo_on: bool | None = None) -> None:
        """Apply Attribute C parameter changes (``4100:00 = 0x666E6F63``)."""
        if not self.allow_hardware_writes:
            raise UsbTransportError(
                "G5 USB writes are disabled until Gate B hardware trace verification "
                "(set allow_hardware_writes=True only after bench verification)."
            )
        effective_servo_on = self._resolve_effective_servo_on(servo_on)
        self.write_parameter("4100:00", G5_MAGIC_CONFIG_APPLY, servo_on=effective_servo_on)

    def restore_factory_defaults(
        self,
        *,
        save_eeprom: bool = True,
        servo_on: bool | None = None,
    ) -> None:
        """Restore factory defaults (``1011:01 = 0x64616F6C``, Servo OFF required)."""
        if not self.allow_hardware_writes:
            raise UsbTransportError(
                "G5 USB writes are disabled until Gate B hardware trace verification "
                "(set allow_hardware_writes=True only after bench verification)."
            )
        effective_servo_on = self._resolve_effective_servo_on(servo_on)
        if effective_servo_on:
            raise UsbTransportError("Turn Servo OFF before restoring default parameters (1011:01).")
        self.write_parameter("1011:01", G5_MAGIC_RESTORE_DEFAULTS, servo_on=effective_servo_on)
        if save_eeprom:
            self.write_parameter("1010:01", G5_MAGIC_SAVE_EEPROM, servo_on=effective_servo_on)

    def write_parameters(
        self,
        updates: dict[str, int],
        *,
        save_eeprom: bool = False,
        servo_on: bool | None = None,
        progress_cb: Callable[[int, int, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> list[tuple[str, int]]:
        """Write multiple ``Pn*`` / CoE parameters over USB with Servo-OFF & attribute checks."""
        if not self.allow_hardware_writes:
            raise UsbTransportError(
                "G5 USB writes are disabled until Gate B hardware trace verification "
                "(set allow_hardware_writes=True only after bench verification)."
            )
        if cancel_check is not None and cancel_check():
            raise UsbOperationCancelledError("G5 parameter write cancelled.")
        effective_servo_on = self._resolve_effective_servo_on(servo_on)
        items = list(updates.items())
        total = len(items) + (1 if save_eeprom else 0)
        written: list[tuple[str, int]] = []
        for step, (code, val) in enumerate(items, start=1):
            if cancel_check is not None and cancel_check():
                raise UsbOperationCancelledError("G5 parameter write cancelled.")
            int_val = int(val)
            self.write_parameter(code, int_val, servo_on=effective_servo_on)
            written.append((code, int_val))
            if progress_cb is not None:
                progress_cb(step, total, code)
        if save_eeprom:
            if cancel_check is not None and cancel_check():
                raise UsbOperationCancelledError("G5 parameter write cancelled.")
            self.save_eeprom(servo_on=effective_servo_on)
            if progress_cb is not None:
                progress_cb(total, total, "1010:01")
        return written

    def clone_from_snapshot(
        self,
        source_snapshot: DriveSnapshot,
        *,
        target_backup_path: Path | None = None,
        save_eeprom: bool = True,
        allow_model_mismatch: bool = False,
        servo_on: bool | None = None,
        dry_run: bool = False,
        progress_cb: Callable[[int, int, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Clone tuning/I/O config from ``source_snapshot`` onto target drive with auto-backup."""
        if cancel_check is not None and cancel_check():
            raise UsbOperationCancelledError("G5 drive clone cancelled.")
        sanitized, stripped = sanitize_snapshot_for_clone(
            source_snapshot,
            target_node_address=max(1, self._node_id or 2),
        )
        info = self.read_drive_info()
        if (
            not allow_model_mismatch
            and source_snapshot.drive_model
            and info.model != source_snapshot.drive_model
        ):
            raise UsbTransportError(
                f"Drive model mismatch: source is '{source_snapshot.drive_model}', "
                f"target is '{info.model}'."
            )
        backup_snap = self.dump_parameters(
            param_codes=list(sanitized.parameters.keys()),
            cancel_check=cancel_check,
        )
        saved_path = (
            save_drive_snapshot(backup_snap, target_backup_path)
            if target_backup_path is not None
            else None
        )
        effective_servo_on = bool(info.statusword & 0x0004) if servo_on is None else bool(servo_on)

        if dry_run:
            return {
                "applied": False,
                "dry_run": True,
                "source_model": source_snapshot.drive_model,
                "target_model": info.model,
                "stripped_keys": stripped,
                "backup_snapshot": backup_snap,
                "backup_path": str(saved_path) if saved_path else "",
                "planned_keys": list(sanitized.parameters.keys()),
                "written": [],
            }

        if not self.allow_hardware_writes:
            raise UsbTransportError(
                "G5 USB writes are disabled until Gate B hardware trace verification "
                "(set allow_hardware_writes=True only after bench verification)."
            )
        if effective_servo_on:
            raise UsbTransportError("Turn Servo OFF before cloning parameters to target drive.")

        written = self.restore_snapshot(
            sanitized,
            save_eeprom=save_eeprom,
            servo_on=effective_servo_on,
            progress_cb=progress_cb,
            cancel_check=cancel_check,
        )
        return {
            "applied": True,
            "dry_run": False,
            "source_model": source_snapshot.drive_model,
            "target_model": info.model,
            "stripped_keys": stripped,
            "backup_snapshot": backup_snap,
            "backup_path": str(saved_path) if saved_path else "",
            "written": written,
        }

    def _require_bench_jog_unlocked(self, hardware_trace_verified: bool) -> None:
        if not self.allow_hardware_writes:
            raise UsbTransportError(
                "G5 USB writes are disabled until Gate B hardware trace verification "
                "(set allow_hardware_writes=True only after bench verification)."
            )
        if not hardware_trace_verified:
            raise UsbTransportError(
                "USB bench test jog is locked until Gate B live hardware trace verification "
                "(set hardware_trace_verified=True only after trace sign-off)."
            )

    def bench_test_jog(
        self,
        direction: int,
        *,
        speed_rpm: float = 30.0,
        torque_limit_pct: float = 20.0,
        hardware_trace_verified: bool = False,
    ) -> dict[str, Any]:
        """Execute a low-speed (<=100 RPM), torque-capped (<=30%) CN7 USB bench jog."""
        self._require_bench_jog_unlocked(hardware_trace_verified)
        dir_int = int(direction)
        if dir_int not in (-1, 0, 1):
            raise ValueError(f"Jog direction must be -1, 0, or 1 (got {direction!r}).")

        rpm = float(speed_rpm)
        torque = float(torque_limit_pct)
        if not math.isfinite(rpm) or (dir_int != 0 and not (0.0 < rpm <= G5_USB_BENCH_JOG_MAX_RPM)):
            raise ValueError(
                f"USB bench jog speed must be in (0, {G5_USB_BENCH_JOG_MAX_RPM:.0f}] RPM (got {speed_rpm!r})."
            )
        if not math.isfinite(torque) or not (0.0 < torque <= G5_USB_BENCH_JOG_MAX_TORQUE_PCT):
            raise ValueError(
                f"USB bench jog torque limit must be in (0, {G5_USB_BENCH_JOG_MAX_TORQUE_PCT:.0f}%] "
                f"(got {torque_limit_pct!r})."
            )

        torque_tenths = max(1, min(300, int(round(torque * 10.0))))
        rpm_int = 0 if dir_int == 0 else max(1, min(100, int(round(rpm))))

        if dir_int != 0:
            info = self.read_drive_info()
            cia = decode_cia402_statusword(info.statusword)
            if info.active_alarm_code != 0 or cia.fault:
                raise UsbTransportError(
                    f"Refusing USB bench jog: drive has active fault ({info.alarm_text})."
                )
            di_raw = self.read_parameter("60FD:00")
            di = decode_g5_digital_inputs(di_raw)
            if di.sto_active:
                raise UsbTransportError(
                    "Refusing USB bench jog: CN8 STO safety input is active (SF1/SF2 open)."
                )

        # Enforce torque cap in 60E0h / 60E1h before issuing the bench jog command
        self.write_parameter("60E0:00", torque_tenths, servo_on=False)
        self.write_parameter("60E1:00", torque_tenths, servo_on=False)
        payload = struct.pack("<bHH", dir_int, rpm_int, torque_tenths)
        self._transact_cmd(G5_USB_CMD_BENCH_JOG, payload)
        return {
            "direction": dir_int,
            "speed_rpm": rpm_int,
            "torque_limit_pct": torque_tenths / 10.0,
            "torque_tenths": torque_tenths,
        }

    def bench_test_jog_stop(self, *, hardware_trace_verified: bool = False) -> dict[str, Any]:
        """Stop an active CN7 USB bench test jog immediately."""
        self._require_bench_jog_unlocked(hardware_trace_verified)
        payload = struct.pack("<bHH", 0, 0, 0)
        self._transact_cmd(G5_USB_CMD_BENCH_JOG, payload)
        return {"direction": 0, "speed_rpm": 0, "torque_tenths": 0}


def _resolve_param_index(param_code: str) -> tuple[int, int]:
    clean = str(param_code or "").strip()
    if clean.lower().startswith("pn"):
        coe_res = pn_to_coe(clean)
        if isinstance(coe_res, tuple) and len(coe_res) >= 2:
            return int(coe_res[0]), int(coe_res[1])
        if coe_res is not None:
            return int(coe_res), 0
    if ":" in clean:
        idx_s, sub_s = clean.split(":", 1)
        return int(idx_s, 16), int(sub_s, 16)
    return int(clean, 16), 0
