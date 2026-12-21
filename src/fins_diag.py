"""Read-only Omron FINS/UDP (9600/UDP) diagnostic client for NJ301-1100.

Complements SoftHMI's primary EtherNet/IP CIP transport with tagless PLC
diagnostics: CPU operating mode/status (``0601``), PLC clock (``0701``),
CPU error log (``2102``), and direct memory area word reads (``0101``).
"""

from __future__ import annotations

import logging
import socket
import struct
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

FINS_DEFAULT_PORT = 9600

FINS_AREA_CODES: dict[str, int] = {
    "DM": 0x82,
    "CIO": 0xB0,
    "WR": 0xB1,
    "HR": 0xB2,
    "AR": 0xB3,
}

FINS_MODE_NAMES: dict[int, str] = {
    0x00: "PROGRAM",
    0x02: "MONITOR",
    0x04: "RUN",
}

FINS_STATUS_NAMES: dict[int, str] = {
    0x00: "STOP",
    0x01: "RUN",
    0x80: "STANDBY",
}


class FinsError(RuntimeError):
    """Raised when a FINS/UDP diagnostic request fails or returns a non-zero end code."""


def pack_fins_header(
    dest_node: int,
    src_node: int,
    sid: int,
    *,
    icf: int = 0x80,
    dest_net: int = 0,
    dest_unit: int = 0,
    src_net: int = 0,
    src_unit: int = 0,
) -> bytes:
    """Pack a 10-byte Omron FINS header."""
    return struct.pack(
        "BBBBBBBBBB",
        icf & 0xFF,
        0x00,  # RSV
        0x02,  # GCT
        dest_net & 0xFF,
        dest_node & 0xFF,
        dest_unit & 0xFF,
        src_net & 0xFF,
        src_node & 0xFF,
        src_unit & 0xFF,
        sid & 0xFF,
    )


def unpack_fins_header(raw: bytes) -> dict[str, int]:
    """Unpack a 10-byte FINS header into named integer fields."""
    if len(raw) < 10:
        raise FinsError(f"Truncated FINS header ({len(raw)} bytes).")
    icf, rsv, gct, dna, da1, da2, sna, sa1, sa2, sid = struct.unpack_from("BBBBBBBBBB", raw, 0)
    return {
        "icf": icf,
        "rsv": rsv,
        "gct": gct,
        "dest_net": dna,
        "dest_node": da1,
        "dest_unit": da2,
        "src_net": sna,
        "src_node": sa1,
        "src_unit": sa2,
        "sid": sid,
    }


def _bcd_to_int(byte_val: int) -> int:
    hi = (byte_val >> 4) & 0x0F
    lo = byte_val & 0x0F
    if hi > 9 or lo > 9:
        raise FinsError(f"Invalid BCD byte 0x{byte_val:02X}.")
    return hi * 10 + lo


@dataclass(frozen=True)
class FinsCpuStatus:
    """Decoded Omron PLC CPU status from FINS ``0601``."""

    status_code: int
    status_name: str
    mode_code: int
    mode_name: str
    fatal_error_flags: int
    non_fatal_error_flags: int
    error_code: int = 0


@dataclass(frozen=True)
class FinsClock:
    """Decoded Omron PLC real-time clock from FINS ``0701``."""

    year: int
    month: int
    day: int
    hour: int
    minute: int
    second: int
    day_of_week: int

    def iso_string(self) -> str:
        return (
            f"{self.year:04d}-{self.month:02d}-{self.day:02d} "
            f"{self.hour:02d}:{self.minute:02d}:{self.second:02d}"
        )


@dataclass(frozen=True)
class FinsErrorLogEntry:
    """Single CPU error log record from FINS ``2102``."""

    record_index: int
    error_code: int
    detail: int
    timestamp: str


class FinsDiagnosticClient:
    """Read-only Omron FINS/UDP diagnostic client (``9600/UDP``)."""

    def __init__(
        self,
        ip: str,
        port: int = FINS_DEFAULT_PORT,
        *,
        dest_node: int | None = None,
        src_node: int = 0xFE,
        timeout: float = 2.0,
    ) -> None:
        raw_ip = str(ip or "").strip()
        if raw_ip.count(":") == 1 and raw_ip.split(":", 1)[1].isdigit():
            host, p_str = raw_ip.split(":", 1)
            self._host = host.strip()
            self._port = int(p_str)
        else:
            self._host = raw_ip
            self._port = int(port)

        if dest_node is None:
            parts = self._host.split(".")
            self._dest_node = int(parts[-1]) & 0xFF if len(parts) == 4 and parts[-1].isdigit() else 0
        else:
            self._dest_node = int(dest_node) & 0xFF
        self._src_node = int(src_node) & 0xFF
        self._timeout = max(0.05, float(timeout))
        self._sock: socket.socket | None = None
        self._sid: int = 0

    def __enter__(self) -> FinsDiagnosticClient:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def close(self) -> None:
        """Close the UDP socket if open."""
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError as exc:
                log.debug("FINS UDP socket close ignored: %s", exc)

    def _ensure_socket(self) -> socket.socket:
        if self._sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(self._timeout)
            self._sock = sock
        return self._sock

    def _next_sid(self) -> int:
        self._sid = (self._sid + 1) & 0xFF
        return self._sid

    def _transact(self, mrc: int, src: int, params: bytes = b"") -> bytes:
        sock = self._ensure_socket()
        sid = self._next_sid()
        hdr = pack_fins_header(self._dest_node, self._src_node, sid)
        frame = hdr + bytes((mrc & 0xFF, src & 0xFF)) + params
        try:
            sock.sendto(frame, (self._host, self._port))
            reply, _ = sock.recvfrom(2048)
        except TimeoutError as exc:
            raise FinsError(f"FINS/UDP request 0x{mrc:02X}{src:02X} timed out.") from exc
        except OSError as exc:
            raise FinsError(f"FINS/UDP socket error: {exc}") from exc

        if len(reply) < 14:
            raise FinsError(f"Truncated FINS reply ({len(reply)} bytes).")
        r_hdr = unpack_fins_header(reply[:10])
        if (r_hdr["icf"] & 0x40) == 0:
            raise FinsError("Unexpected FINS command frame instead of response.")
        if r_hdr["sid"] != sid:
            raise FinsError(f"FINS SID mismatch: expected {sid}, got {r_hdr['sid']}.")
        if reply[10] != (mrc & 0xFF) or reply[11] != (src & 0xFF):
            raise FinsError(
                f"FINS command echo mismatch: expected 0x{mrc:02X}{src:02X}, got 0x{reply[10]:02X}{reply[11]:02X}."
            )
        mres, sres = reply[12], reply[13]
        if (mres & 0x7F) != 0 or (sres & 0x3F) != 0:
            raise FinsError(f"FINS error end code 0x{mres:02X}{sres:02X} for 0x{mrc:02X}{src:02X}.")
        return reply[14:]

    def read_cpu_status(self) -> FinsCpuStatus:
        """Read PLC CPU operating status and mode via FINS ``0601``."""
        data = self._transact(0x06, 0x01)
        if len(data) < 6:
            raise FinsError(f"Truncated FINS 0601 reply ({len(data)} bytes).")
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
        """Read PLC real-time clock via FINS ``0701``."""
        data = self._transact(0x07, 0x01)
        if len(data) < 7:
            raise FinsError(f"Truncated FINS 0701 reply ({len(data)} bytes).")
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
        """Read PLC CPU error log entries via FINS ``2102``."""
        params = struct.pack(">HH", max(0, int(start_record)), max(1, min(20, int(count))))
        data = self._transact(0x21, 0x02, params)
        if len(data) < 6:
            raise FinsError(f"Truncated FINS 2102 reply ({len(data)} bytes).")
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
        """Read 16-bit words from ``DM`` / ``CIO`` / ``WR`` / ``HR`` / ``AR`` via FINS ``0101``."""
        area_key = str(area or "").strip().upper()
        area_code = FINS_AREA_CODES.get(area_key)
        if area_code is None:
            raise ValueError(f"Unsupported FINS memory area '{area}'. Valid: {', '.join(FINS_AREA_CODES)}")
        if not (0 <= int(address) <= 0xFFFF):
            raise ValueError(f"FINS word address out of range (0..65535): {address}")
        if not (1 <= int(count) <= 500):
            raise ValueError(f"FINS word count must be 1..500 (got {count}).")

        params = struct.pack(">BHBH", area_code, int(address), 0x00, int(count))
        data = self._transact(0x01, 0x01, params)
        needed = 2 * int(count)
        if len(data) < needed:
            raise FinsError(f"Truncated FINS 0101 reply: expected {needed} bytes, got {len(data)}.")
        return list(struct.unpack_from(f">{int(count)}H", data, 0))
