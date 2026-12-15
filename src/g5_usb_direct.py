"""Accurax G5 (R88D-KN* / CN7 USB) direct USB protocol & bench commissioning client.

Implements CN7 USB packet framing/checksums and standalone drive info,
``Pn*`` parameter dump/backup into :class:`~drive_snapshots.DriveSnapshot`,
alarm history readback, and Servo-OFF-interlocked writes (locked OFF by
default until Phase 13.6 live hardware trace verification).
"""

from __future__ import annotations

from dataclasses import dataclass
import struct
from typing import Any

from drive_snapshots import DriveSnapshot
from error_codes import decode_g5_sub_error
from g5_catalog import decode_unit_version, lookup_drive_by_product_code, validate_sdo_write
from smc2_reader import pn_to_coe
from usb_transport import UsbDirectTransport, UsbTransportError

# G5 / MINAS A5 CN7 USB command codes (verified against Phase 13.6 hardware trace)
G5_USB_CMD_DRIVE_INFO = 0x01
G5_USB_CMD_READ_PARAM = 0x10
G5_USB_CMD_WRITE_PARAM = 0x11
G5_USB_CMD_ALARM_HISTORY = 0x20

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


def compute_g5_checksum(payload: bytes) -> int:
    """Compute 8-bit two's complement checksum for a G5 CN7 USB frame."""
    return (-sum(payload)) & 0xFF


def pack_g5_frame(node_id: int, mode: int, cmd: int, data: bytes = b"") -> bytes:
    """Pack a G5 CN7 USB command frame: ``[len, node_id, mode, cmd, data..., chk]``."""
    body = bytes((len(data) & 0xFF, node_id & 0xFF, mode & 0xFF, cmd & 0xFF)) + data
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
        _, _, rep_cmd, rep_data = unpack_g5_frame(rep_raw)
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
        return struct.unpack_from("<i", rep, 0)[0]

    def dump_parameters(self, param_codes: list[str] | None = None) -> DriveSnapshot:
        """Dump G5 ``Pn*`` parameters over USB into a :class:`DriveSnapshot`."""
        info = self.read_drive_info()
        codes = list(param_codes) if param_codes else list(DEFAULT_G5_BENCH_PARAMS)
        params: dict[str, str] = {}
        for code in codes:
            val = self.read_parameter(code)
            params[code] = str(val)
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
                    "name": decoded.name if decoded else f"0x{code:04X}",
                    "action": decoded.action if decoded else "",
                }
            )
        return entries

    def write_parameter(self, param_code: str, value: int, *, servo_on: bool = False) -> None:
        """Write a G5 parameter over USB (blocked unless ``allow_hardware_writes=True`` and Servo OFF)."""
        if not self.allow_hardware_writes:
            raise UsbTransportError(
                "G5 USB writes are disabled until Phase 13.6 hardware trace verification "
                "(set allow_hardware_writes=True only after bench verification)."
            )
        coe_idx, sub = _resolve_param_index(param_code)
        ok, reason = validate_sdo_write(coe_idx, sub, int(value), servo_on=servo_on, esm_state="OP")
        if not ok:
            raise UsbTransportError(f"G5 USB write blocked for {param_code}: {reason}")
        req_data = struct.pack("<HBi", coe_idx, sub, int(value))
        self._transact_cmd(G5_USB_CMD_WRITE_PARAM, req_data)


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
        return int(idx_s, 16), int(sub_s, 0)
    return int(clean, 16), 0
