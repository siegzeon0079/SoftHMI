"""Omron SYSMAC PLC direct USB FINS diagnostics & safe read-only bench probe."""

from __future__ import annotations

import ipaddress
import logging
import struct
from dataclasses import dataclass
from typing import Any

from usb_discovery import OmronUsbDevice
from usb_transport import (
    UsbDirectTransport,
    UsbDriverNotReadyError,
    UsbTransportError,
    resolve_usb_backend_and_target,
    unwrap_usb_transport,
)

from fins_diag import (
    FINS_AREA_CODES,
    FINS_MODE_NAMES,
    FINS_STATUS_NAMES,
    FinsClock,
    FinsCpuStatus,
    FinsError,
    FinsErrorLogEntry,
    _bcd_to_int,
    pack_fins_header,
    unpack_fins_header,
)

log = logging.getLogger(__name__)

FINS_CMD_EIP_IP_READ = (0x05, 0x02)


@dataclass(frozen=True)
class PlcEthernetIpConfig:
    """Recovered Omron NJ301 EtherNet/IP IP configuration over Direct USB."""

    ip_address: str
    subnet_mask: str
    gateway: str = "0.0.0.0"
    source: str = "fins_usb"


def parse_ipv4_bytes(raw: bytes) -> str:
    """Parse 4 network-order bytes into a canonical IPv4 dotted-quad string."""
    if len(raw) != 4:
        raise ValueError(f"IPv4 payload must be 4 bytes (got {len(raw)}).")
    return str(ipaddress.IPv4Address(bytes(raw)))


class PlcUsbDirectClient:
    """Read-only FINS-over-USB diagnostic client for ``NSX_CUSB`` (``PID_005B``)."""

    def __init__(
        self,
        transport: UsbDirectTransport,
        *,
        dest_node: int = 0,
        src_node: int = 0xFE,
    ) -> None:
        self._tr = transport
        self._dest_node = int(dest_node) & 0xFF
        self._src_node = int(src_node) & 0xFF
        self._sid = 0

    def _next_sid(self) -> int:
        self._sid = (self._sid + 1) & 0xFF
        return self._sid

    def _transact_fins(self, mrc: int, src: int, params: bytes = b"") -> bytes:
        sid = self._next_sid()
        hdr = pack_fins_header(self._dest_node, self._src_node, sid)
        frame = hdr + bytes((mrc & 0xFF, src & 0xFF)) + params
        reply = self._tr.transact(frame, read_size=1024)
        if len(reply) < 14:
            raise FinsError(f"Truncated FINS/USB reply ({len(reply)} bytes).")
        r_hdr = unpack_fins_header(reply[:10])
        if (r_hdr["icf"] & 0x40) == 0:
            raise FinsError("Unexpected FINS/USB command frame instead of response.")
        if r_hdr["sid"] != sid:
            raise FinsError(f"FINS/USB SID mismatch: expected {sid}, got {r_hdr['sid']}.")
        if reply[10] != (mrc & 0xFF) or reply[11] != (src & 0xFF):
            raise FinsError("FINS/USB command echo mismatch.")
        mres, sres = reply[12], reply[13]
        if (mres & 0x7F) != 0 or (sres & 0x3F) != 0:
            raise FinsError(f"FINS/USB error end code 0x{mres:02X}{sres:02X}.")
        return reply[14:]

    def read_cpu_status(self) -> FinsCpuStatus:
        """Read PLC CPU operating status and mode via FINS ``0601`` over USB."""
        data = self._transact_fins(0x06, 0x01)
        if len(data) < 6:
            raise FinsError(f"Truncated FINS/USB 0601 reply ({len(data)} bytes).")
        status_code = data[0]
        mode_code = data[1]
        fatal_flags, non_fatal_flags = struct.unpack_from(">HH", data, 2)
        error_code = struct.unpack_from(">H", data, 8)[0] if len(data) >= 10 else 0
        return FinsCpuStatus(
            status_code=status_code,
            status_name=FINS_STATUS_NAMES.get(status_code, f"0x{status_code:02X}"),
            mode_code=mode_code,
            mode_name=FINS_MODE_NAMES.get(mode_code, f"0x{mode_code:02X}"),
            fatal_error_flags=fatal_flags,
            non_fatal_error_flags=non_fatal_flags,
            error_code=error_code,
        )

    def read_clock(self) -> FinsClock:
        """Read PLC real-time clock via FINS ``0701`` over USB."""
        data = self._transact_fins(0x07, 0x01)
        if len(data) < 7:
            raise FinsError(f"Truncated FINS/USB 0701 reply ({len(data)} bytes).")
        return FinsClock(
            year=2000 + _bcd_to_int(data[0]),
            month=_bcd_to_int(data[1]),
            day=_bcd_to_int(data[2]),
            hour=_bcd_to_int(data[3]),
            minute=_bcd_to_int(data[4]),
            second=_bcd_to_int(data[5]),
            day_of_week=_bcd_to_int(data[6]),
        )

    def read_error_log(self, start_record: int = 0, count: int = 10) -> list[FinsErrorLogEntry]:
        """Read PLC CPU error log entries via FINS ``2102`` over USB."""
        params = struct.pack(">HH", max(0, int(start_record)), max(1, min(20, int(count))))
        data = self._transact_fins(0x21, 0x02, params)
        if len(data) < 6:
            raise FinsError(f"Truncated FINS/USB 2102 reply ({len(data)} bytes).")
        returned_count = struct.unpack_from(">H", data, 4)[0]
        entries: list[FinsErrorLogEntry] = []
        offset = 6
        for idx in range(returned_count):
            if offset + 10 > len(data):
                break
            err_code, detail = struct.unpack_from(">HH", data, offset)
            minute = _bcd_to_int(data[offset + 4])
            second = _bcd_to_int(data[offset + 5])
            day = _bcd_to_int(data[offset + 6])
            hour = _bcd_to_int(data[offset + 7])
            year = 2000 + _bcd_to_int(data[offset + 8])
            month = _bcd_to_int(data[offset + 9])
            entries.append(
                FinsErrorLogEntry(
                    record_index=start_record + idx,
                    error_code=err_code,
                    detail=detail,
                    timestamp=f"{year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:{second:02d}",
                )
            )
            offset += 10
        return entries

    def read_memory_words(self, area: str, address: int, count: int = 1) -> list[int]:
        """Read 16-bit words from ``DM`` / ``CIO`` / ``WR`` / ``HR`` / ``AR`` over USB."""
        area_key = str(area or "").strip().upper()
        area_code = FINS_AREA_CODES.get(area_key)
        if area_code is None:
            raise ValueError(f"Unsupported FINS memory area '{area}'.")
        if not (0 <= int(address) <= 0xFFFF):
            raise ValueError(f"FINS word address out of range (0..65535): {address}")
        if not (1 <= int(count) <= 500):
            raise ValueError(f"FINS word count must be 1..500 (got {count}).")
        params = struct.pack(">BHBH", area_code, int(address), 0x00, int(count))
        data = self._transact_fins(0x01, 0x01, params)
        needed = 2 * int(count)
        if len(data) < needed:
            raise FinsError(f"Truncated FINS/USB 0101 reply ({len(data)} bytes).")
        return list(struct.unpack_from(f">{int(count)}H", data, 0))

    def read_ethernet_ip_config(self) -> PlcEthernetIpConfig:
        """Read NJ301 built-in EtherNet/IP IPv4/subnet/gateway settings over USB."""
        data = self._transact_fins(*FINS_CMD_EIP_IP_READ)
        if len(data) < 8:
            raise FinsError(f"Truncated FINS/USB 0502 IP config reply ({len(data)} bytes).")
        ip_str = parse_ipv4_bytes(data[0:4])
        if ip_str == "0.0.0.0":
            raise FinsError("PLC returned unconfigured EtherNet/IP address (0.0.0.0).")
        mask_str = parse_ipv4_bytes(data[4:8])
        gw_str = parse_ipv4_bytes(data[8:12]) if len(data) >= 12 else "0.0.0.0"
        return PlcEthernetIpConfig(
            ip_address=ip_str,
            subnet_mask=mask_str,
            gateway=gw_str,
        )


def discover_plc_usb_target(devices: list[OmronUsbDevice]) -> tuple[OmronUsbDevice, str, str]:
    """Select the first Omron SYSMAC PLC (``PID_005B``) and return ``(device, backend, target)``."""
    dev = next(
        (d for d in devices if d.device_kind == "sysmac_plc" or d.pid == 0x005B),
        None,
    )
    if dev is None:
        raise UsbDriverNotReadyError("No Omron SYSMAC PLC (NSX_CUSB) USB device detected.")
    backend, target = resolve_usb_backend_and_target(dev)
    return dev, backend, target


def probe_usb_device(
    device: OmronUsbDevice,
    transport: UsbDirectTransport | None = None,
    *,
    target: str = "",
) -> dict[str, Any]:
    """Perform a safe read-only bench probe on a discovered Omron USB device."""
    result: dict[str, Any] = {
        "vid": f"0x{device.vid:04X}",
        "pid": f"0x{device.pid:04X}",
        "device_kind": device.device_kind,
        "friendly_name": device.friendly_name,
        "instance_id": device.instance_id,
        "driver_service": device.driver_service or "<none>",
        "problem_code": device.problem_code,
        "ready": device.ready,
        "health_note": device.health_note,
        "interface_path": device.interface_path,
        "handle_opened": False,
        "probe_error": "",
    }
    if transport is not None and device.ready:
        resolved_target = target
        if not resolved_target:
            inner = unwrap_usb_transport(transport)
            if getattr(inner, "backend_name", "") == "pyusb":
                resolved_target = f"{device.vid:04X}:{device.pid:04X}"
            else:
                _, resolved_target = resolve_usb_backend_and_target(device)
        try:
            transport.open(resolved_target, timeout=1.0)
            result["handle_opened"] = transport.is_open()
            inner_tr = unwrap_usb_transport(transport)
            if result["handle_opened"] and hasattr(inner_tr, "describe_endpoints"):
                try:
                    result["endpoints"] = inner_tr.describe_endpoints()
                except Exception as ep_exc:
                    result["endpoints_error"] = str(ep_exc)
        except UsbTransportError as exc:
            result["probe_error"] = str(exc)
        finally:
            try:
                transport.close()
            except Exception as close_exc:
                log.debug("probe_usb_device transport close ignored: %s", close_exc)
    return result
