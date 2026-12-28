"""Zero-dependency pure-Python synchronous EtherNet/IP CIP transport for Omron NJ301.

Implements EtherNet/IP TCP encapsulation (``44818/TCP``), Omron Tag Name Server
symbol discovery (Class ``0x6A``, Service ``0x5F`` ``GET_INSTANCE_LIST_EX2``),
symbolic Read/Write Tag (``0x4C`` / ``0x4D``), and Multiple Service Packet
(``0x0A``) batch reads behind SoftHMI's :class:`~plc_transport.PlcTransport` protocol.
"""

from __future__ import annotations

import logging
import re
import socket
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from plc_transport import BACKEND_NATIVE_CIP, TagNotFoundError, TransportError

log = logging.getLogger("softhmi.native_cip")

# EtherNet/IP encapsulation constants
EIP_DEFAULT_PORT = 44818
EIP_HEADER_FORMAT = "<HHIIQI"
EIP_HEADER_SIZE = 24
EIP_REGISTER_SESSION = 0x0065
EIP_UNREGISTER_SESSION = 0x0066
EIP_SEND_RR_DATA = 0x006F

# Common Packet Format item types
CPF_NULL_ADDRESS = 0x0000
CPF_UNCONNECTED_DATA = 0x00B2

# CIP service codes
SVC_GET_ATTRIBUTE_ALL = 0x01
SVC_MULTIPLE_SERVICE_PACKET = 0x0A
SVC_READ_TAG = 0x4C
SVC_WRITE_TAG = 0x4D
SVC_GET_INSTANCE_LIST_EX2 = 0x5F
_IDEMPOTENT_CIP_SERVICES = frozenset({
    SVC_READ_TAG,
    SVC_GET_INSTANCE_LIST_EX2,
    SVC_GET_ATTRIBUTE_ALL,
    SVC_MULTIPLE_SERVICE_PACKET,
})

# CIP general status codes
CIP_STATUS_OK = 0x00
CIP_STATUS_RESOURCE_UNAVAILABLE = 0x02
CIP_STATUS_PATH_SEGMENT_ERROR = 0x04
CIP_STATUS_PATH_DEST_UNKNOWN = 0x05
CIP_STATUS_EMBEDDED_SERVICE_ERROR = 0x1E

# NJ301 UCMM budget (safe margin under 502-byte limit) & busy retry policy
MAX_UCMM_CIP_BYTES = 480
MAX_BUSY_RETRIES = 3
BUSY_RETRY_BASE_S = 0.03
MAX_SYMBOL_LIST_PAGES = 200

# CIP elementary / Omron data type codes
CIP_BOOL = 0xC1
CIP_SINT = 0xC2
CIP_INT = 0xC3
CIP_DINT = 0xC4
CIP_LINT = 0xC5
CIP_USINT = 0xC6
CIP_UINT = 0xC7
CIP_UDINT = 0xC8
CIP_ULINT = 0xC9
CIP_REAL = 0xCA
CIP_LREAL = 0xCB
CIP_STRING = 0xD0
CIP_BYTE = 0xD1
CIP_WORD = 0xD2
CIP_DWORD = 0xD3
CIP_LWORD = 0xD4

CIP_TYPE_NAMES: dict[int, str] = {
    CIP_BOOL: "BOOL",
    CIP_SINT: "SINT",
    CIP_INT: "INT",
    CIP_DINT: "DINT",
    CIP_LINT: "LINT",
    CIP_USINT: "USINT",
    CIP_UINT: "UINT",
    CIP_UDINT: "UDINT",
    CIP_ULINT: "ULINT",
    CIP_REAL: "REAL",
    CIP_LREAL: "LREAL",
    CIP_STRING: "STRING",
    CIP_BYTE: "BYTE",
    CIP_WORD: "WORD",
    CIP_DWORD: "DWORD",
    CIP_LWORD: "LWORD",
}

_NUMERIC_STRUCT_FORMATS: dict[int, str] = {
    CIP_SINT: "<b",
    CIP_INT: "<h",
    CIP_DINT: "<i",
    CIP_LINT: "<q",
    CIP_USINT: "<B",
    CIP_UINT: "<H",
    CIP_UDINT: "<I",
    CIP_ULINT: "<Q",
    CIP_REAL: "<f",
    CIP_LREAL: "<d",
    CIP_BYTE: "<B",
    CIP_WORD: "<H",
    CIP_DWORD: "<I",
    CIP_LWORD: "<Q",
}

_INTEGER_TYPE_CODES = frozenset({
    CIP_SINT,
    CIP_INT,
    CIP_DINT,
    CIP_LINT,
    CIP_USINT,
    CIP_UINT,
    CIP_UDINT,
    CIP_ULINT,
    CIP_BYTE,
    CIP_WORD,
    CIP_DWORD,
    CIP_LWORD,
})


def pack_eip_header(
    command: int,
    length: int,
    session_handle: int = 0,
    status: int = 0,
    sender_context: int = 0,
    options: int = 0,
) -> bytes:
    """Pack a 24-byte little-endian EtherNet/IP encapsulation header."""
    return struct.pack(
        EIP_HEADER_FORMAT,
        command & 0xFFFF,
        length & 0xFFFF,
        session_handle & 0xFFFFFFFF,
        status & 0xFFFFFFFF,
        sender_context & 0xFFFFFFFFFFFFFFFF,
        options & 0xFFFFFFFF,
    )


def unpack_eip_header(raw: bytes) -> tuple[int, int, int, int, int, int]:
    """Unpack a 24-byte EtherNet/IP header into ``(command, length, session_handle, status, context, options)``."""
    if len(raw) < EIP_HEADER_SIZE:
        raise TransportError(f"Truncated EtherNet/IP header ({len(raw)} bytes).")
    return struct.unpack_from(EIP_HEADER_FORMAT, raw, 0)


def pack_send_rr_data(cip_request: bytes, timeout: int = 8) -> bytes:
    """Wrap a CIP request in a SendRRData (``0x006F``) Common Packet Format payload."""
    return (
        struct.pack(
            "<IHHHHHH",
            0,
            timeout & 0xFFFF,
            2,
            CPF_NULL_ADDRESS,
            0,
            CPF_UNCONNECTED_DATA,
            len(cip_request),
        )
        + cip_request
    )


def unpack_send_rr_data(command_data: bytes) -> bytes:
    """Extract the Unconnected Data Item (``0x00B2``) CIP payload from SendRRData command data."""
    if len(command_data) < 8:
        raise TransportError(f"Truncated SendRRData payload ({len(command_data)} bytes).")
    item_count = struct.unpack_from("<H", command_data, 6)[0]
    offset = 8
    for _ in range(item_count):
        if offset + 4 > len(command_data):
            raise TransportError("Truncated Common Packet Format item header.")
        type_id, item_len = struct.unpack_from("<HH", command_data, offset)
        offset += 4
        if offset + item_len > len(command_data):
            raise TransportError("Truncated Common Packet Format item payload.")
        payload = command_data[offset : offset + item_len]
        offset += item_len
        if type_id == CPF_UNCONNECTED_DATA:
            return payload
    raise TransportError("SendRRData reply missing Unconnected Data Item (0x00B2).")


def recv_exact(sock: socket.socket, n: int) -> bytes:
    """Read exactly ``n`` bytes from ``sock`` or raise :class:`TransportError`."""
    if n <= 0:
        return b""
    chunks: list[bytes] = []
    remaining = n
    while remaining > 0:
        try:
            chunk = sock.recv(remaining)
        except TimeoutError as exc:
            raise TransportError(f"Socket read timed out waiting for {n} bytes.") from exc
        except OSError as exc:
            raise TransportError(f"Socket read failed: {exc}") from exc
        if not chunk:
            raise TransportError("PLC closed TCP connection unexpectedly.")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


@dataclass(frozen=True)
class CipReply:
    """Decoded CIP response header and payload."""

    reply_service: int
    general_status: int
    ext_status: bytes
    data: bytes


def build_cip_request(service: int, path: bytes, data: bytes = b"") -> bytes:
    """Build a CIP request frame with 1-byte service, word-sized path, and data."""
    if len(path) % 2 != 0:
        raise ValueError(f"CIP request path must have an even byte length (got {len(path)}).")
    return bytes((service & 0xFF, (len(path) // 2) & 0xFF)) + path + data


def parse_cip_reply(raw: bytes) -> CipReply:
    """Parse a CIP response frame into a :class:`CipReply`."""
    if len(raw) < 4:
        raise TransportError(f"Truncated CIP reply ({len(raw)} bytes).")
    reply_service = raw[0]
    general_status = raw[2]
    ext_words = raw[3]
    ext_end = 4 + (2 * ext_words)
    if len(raw) < ext_end:
        raise TransportError(
            f"Truncated CIP extended status (expected {ext_end} bytes, got {len(raw)})."
        )
    return CipReply(
        reply_service=reply_service,
        general_status=general_status,
        ext_status=raw[4:ext_end],
        data=raw[ext_end:],
    )


def build_logical_path(
    class_id: int,
    instance_id: int | None = None,
    attribute_id: int | None = None,
    *,
    force_16bit_instance: bool = False,
) -> bytes:
    """Build a CIP logical Class/Instance/Attribute path segment."""
    parts: list[bytes] = []
    if class_id <= 0xFF:
        parts.append(struct.pack("<BB", 0x20, class_id))
    else:
        parts.append(struct.pack("<BBH", 0x21, 0x00, class_id))

    if instance_id is not None:
        if not force_16bit_instance and instance_id <= 0xFF:
            parts.append(struct.pack("<BB", 0x24, instance_id))
        else:
            parts.append(struct.pack("<BBH", 0x25, 0x00, instance_id))

    if attribute_id is not None:
        if attribute_id <= 0xFF:
            parts.append(struct.pack("<BB", 0x30, attribute_id))
        else:
            parts.append(struct.pack("<BBH", 0x31, 0x00, attribute_id))

    return b"".join(parts)


def build_symbolic_path(tag_name: str) -> bytes:
    """Build an ANSI Extended Symbolic CIP path (``0x91``) with array element support."""
    clean = str(tag_name or "").strip()
    if not clean:
        raise ValueError("Tag name cannot be empty.")
    tokens = [tok for tok in re.split(r"\[|\]|\.", clean) if tok]
    if not tokens:
        raise ValueError(f"Invalid symbolic tag name: {tag_name!r}")

    parts: list[bytes] = []
    for tok in tokens:
        if tok.isdigit():
            idx = int(tok)
            if idx <= 0xFF:
                parts.append(struct.pack("<BB", 0x28, idx))
            elif idx <= 0xFFFF:
                parts.append(struct.pack("<BBH", 0x29, 0x00, idx))
            else:
                parts.append(struct.pack("<BBI", 0x2A, 0x00, idx))
        else:
            encoded = tok.encode("utf-8")
            if len(encoded) > 0xFF:
                raise ValueError(f"Symbol segment {tok!r} exceeds 255 bytes.")
            seg = bytes((0x91, len(encoded))) + encoded
            if len(seg) % 2 != 0:
                seg += b"\x00"
            parts.append(seg)
    return b"".join(parts)


def decode_cip_value(type_code: int, payload: bytes) -> Any:
    """Decode a little-endian CIP value payload using Omron NJ301 wire conventions."""
    if type_code == CIP_BOOL:
        if not payload:
            raise TransportError("Empty payload for CIP BOOL.")
        if len(payload) == 1:
            return payload[0] != 0
        return struct.unpack_from("<H", payload, 0)[0] != 0

    if type_code == CIP_STRING:
        if len(payload) < 2:
            raise TransportError("Truncated CIP STRING payload.")
        str_len = struct.unpack_from("<H", payload, 0)[0]
        raw_str = payload[2 : 2 + str_len]
        return raw_str.rstrip(b"\x00").decode("utf-8", errors="replace")

    fmt = _NUMERIC_STRUCT_FORMATS.get(type_code)
    if fmt is None:
        raise TransportError(f"Unsupported CIP data type code 0x{type_code:02X}.")
    needed = struct.calcsize(fmt)
    if len(payload) < needed:
        raise TransportError(
            f"Truncated CIP payload for type 0x{type_code:02X}: expected {needed} bytes, got {len(payload)}."
        )
    return struct.unpack_from(fmt, payload, 0)[0]


def encode_cip_value(type_code: int, value: Any) -> bytes:
    """Encode a Python value into little-endian CIP wire bytes using Omron NJ301 conventions."""
    if type_code == CIP_BOOL:
        return struct.pack("<H", 1 if bool(value) else 0)

    if type_code == CIP_STRING:
        raw = str(value).encode("utf-8")
        return struct.pack("<H", len(raw)) + raw

    fmt = _NUMERIC_STRUCT_FORMATS.get(type_code)
    if fmt is None:
        raise TransportError(f"Unsupported CIP data type code 0x{type_code:02X}.")

    try:
        if type_code in _INTEGER_TYPE_CODES:
            if isinstance(value, (bytes, bytearray)):
                ival = int.from_bytes(value, "little")
            elif isinstance(value, bool):
                ival = int(value)
            else:
                ival = int(round(float(value))) if isinstance(value, float) else int(value)
            return struct.pack(fmt, ival)

        return struct.pack(fmt, float(value))
    except (struct.error, OverflowError, TypeError, ValueError) as exc:
        raise TransportError(f"Failed to encode CIP type 0x{type_code:02X} ({fmt}) value {value!r}: {exc}") from exc


def decode_read_tag_reply(reply_data: bytes) -> tuple[int, Any]:
    """Decode ``0x4C`` Read Tag reply data into ``(type_code, decoded_value)``."""
    if len(reply_data) < 2:
        raise TransportError(f"Truncated Read Tag reply ({len(reply_data)} bytes).")
    type_code = reply_data[0]
    add_info_len = reply_data[1]
    payload_offset = 2 + add_info_len
    if len(reply_data) < payload_offset:
        raise TransportError("Truncated Read Tag additional type info.")
    return type_code, decode_cip_value(type_code, reply_data[payload_offset:])


class NativeCipTransport:
    """Pure-Python synchronous EtherNet/IP CIP transport implementing ``PlcTransport``."""

    backend_name: str = BACKEND_NATIVE_CIP
    supports_batch_read: bool = True

    def __init__(self, port: int = EIP_DEFAULT_PORT, poll_timeout: float = 1.5) -> None:
        self._port = int(port)
        self._reply_timeout: float = 5.0
        self._poll_timeout: float = max(0.05, float(poll_timeout))
        self._sock: socket.socket | None = None
        self._session_handle: int = 0
        self._sender_context: int = 1
        self._user_variables: list[str] = []
        self._tag_types: dict[str, int] = {}
        self._tag_types_lower: dict[str, int] = {}
        self._tag_type_names: dict[str, str] = {}
        self.last_batch_errors: dict[str, int] = {}

    def _parse_host_port(self, ip: str) -> tuple[str, int]:
        raw = str(ip or "").strip()
        if raw.count(":") == 1:
            host, port_str = raw.split(":", 1)
            if port_str.isdigit():
                return host.strip(), int(port_str)
        return raw, self._port

    def _next_context(self) -> int:
        ctx = self._sender_context
        self._sender_context = (self._sender_context + 1) & 0xFFFFFFFFFFFFFFFF
        if self._sender_context == 0:
            self._sender_context = 1
        return ctx

    def _close_socket_only(self) -> None:
        sock = self._sock
        self._sock = None
        self._session_handle = 0
        if sock is not None:
            try:
                sock.close()
            except OSError as exc:
                log.debug("Native CIP socket close ignored: %s", exc)

    def connect(
        self,
        ip: str,
        connect_timeout: float = 3.0,
        reply_timeout: float = 5.0,
        should_abort: Callable[[], bool] | None = None,
    ) -> None:
        """Open TCP connection, register EtherNet/IP session, and load Omron symbol table."""
        self.close()
        self._reply_timeout = max(0.05, float(reply_timeout))
        host, port = self._parse_host_port(ip)
        try:
            sock = socket.create_connection((host, port), timeout=connect_timeout)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(self._reply_timeout)
            self._sock = sock
        except OSError as exc:
            self._close_socket_only()
            raise TransportError(f"Failed to connect to {host}:{port}: {exc}") from exc

        try:
            _, session_handle, _ = self._transact_eip(EIP_REGISTER_SESSION, b"\x01\x00\x00\x00")
            if session_handle == 0:
                raise TransportError("PLC returned zero session handle on RegisterSession.")
            self._session_handle = session_handle
            self.refresh_variables(should_abort=should_abort)
            if self._sock is not None:
                self._sock.settimeout(min(self._poll_timeout, self._reply_timeout))
        except Exception:
            self._close_socket_only()
            raise

    def close(self) -> None:
        """Unregister EtherNet/IP session (best-effort) and close TCP socket."""
        sock = self._sock
        session = self._session_handle
        if sock is not None and session != 0:
            try:
                frame = pack_eip_header(
                    EIP_UNREGISTER_SESSION,
                    0,
                    session_handle=session,
                    sender_context=self._next_context(),
                )
                sock.sendall(frame)
            except OSError as exc:
                log.debug("Native CIP UnregisterSession on close ignored: %s", exc)
        self._close_socket_only()

    def is_connected(self) -> bool:
        """Return True if the TCP socket and EtherNet/IP session are active."""
        return self._sock is not None and self._session_handle != 0

    def _transact_eip(self, command: int, command_data: bytes) -> tuple[int, int, bytes]:
        sock = self._sock
        if sock is None:
            raise TransportError("NativeCipTransport is not connected.")

        sent_context = self._next_context()
        frame = (
            pack_eip_header(
                command,
                len(command_data),
                session_handle=self._session_handle,
                sender_context=sent_context,
            )
            + command_data
        )
        try:
            sock.sendall(frame)
            hdr_raw = recv_exact(sock, EIP_HEADER_SIZE)
            reply_cmd, reply_len, reply_session, reply_status, reply_context, _ = unpack_eip_header(hdr_raw)
            reply_payload = recv_exact(sock, reply_len)
        except Exception as exc:
            self._close_socket_only()
            if isinstance(exc, TransportError):
                raise
            raise TransportError(f"EtherNet/IP transaction failed: {exc}") from exc

        if reply_cmd != command:
            self._close_socket_only()
            raise TransportError(
                f"EtherNet/IP command mismatch: expected 0x{command:04X}, got 0x{reply_cmd:04X}."
            )
        if reply_context != sent_context:
            self._close_socket_only()
            raise TransportError(
                f"EtherNet/IP sender context mismatch: expected 0x{sent_context:016X}, got 0x{reply_context:016X}."
            )
        if command != EIP_REGISTER_SESSION and reply_session != self._session_handle:
            self._close_socket_only()
            raise TransportError(
                f"EtherNet/IP session mismatch: expected 0x{self._session_handle:08X}, got 0x{reply_session:08X}."
            )
        if reply_status != 0:
            self._close_socket_only()
            raise TransportError(
                f"EtherNet/IP encapsulation error status=0x{reply_status:08X} for command 0x{reply_cmd:04X}."
            )
        return reply_cmd, reply_session, reply_payload

    def _execute_cip(self, cip_request: bytes, *, allow_embedded_error: bool = False) -> CipReply:
        if not self.is_connected():
            raise TransportError("NativeCipTransport is not connected.")

        expected_reply_service = (cip_request[0] | 0x80) & 0xFF
        rr_payload = pack_send_rr_data(cip_request)
        for attempt in range(MAX_BUSY_RETRIES + 1):
            _, _, eip_data = self._transact_eip(EIP_SEND_RR_DATA, rr_payload)
            cip_bytes = unpack_send_rr_data(eip_data)
            reply = parse_cip_reply(cip_bytes)
            if reply.reply_service != expected_reply_service:
                self._close_socket_only()
                raise TransportError(
                    f"CIP reply service mismatch: expected 0x{expected_reply_service:02X}, "
                    f"got 0x{reply.reply_service:02X}."
                )
            if (
                reply.general_status == CIP_STATUS_RESOURCE_UNAVAILABLE
                and cip_request[0] in _IDEMPOTENT_CIP_SERVICES
                and attempt < MAX_BUSY_RETRIES
            ):
                time.sleep(BUSY_RETRY_BASE_S * (attempt + 1))
                continue
            if reply.general_status == CIP_STATUS_OK or (
                allow_embedded_error and reply.general_status == CIP_STATUS_EMBEDDED_SERVICE_ERROR
            ):
                return reply
            if reply.general_status in (CIP_STATUS_PATH_SEGMENT_ERROR, CIP_STATUS_PATH_DEST_UNKNOWN):
                raise TagNotFoundError(
                    f"CIP path error status=0x{reply.general_status:02X} for service 0x{cip_request[0]:02X}."
                )
            raise TransportError(
                f"CIP service 0x{cip_request[0]:02X} failed with status 0x{reply.general_status:02X}."
            )

        raise TransportError("CIP request exhausted busy retries.")

    def _execute_multiple_service(self, sub_requests: list[bytes]) -> list[CipReply]:
        count = len(sub_requests)
        header_size = 2 + (2 * count)
        offsets: list[int] = []
        cursor = header_size
        for req in sub_requests:
            offsets.append(cursor)
            cursor += len(req)
        msp_data = struct.pack(f"<H{count}H", count, *offsets) + b"".join(sub_requests)
        msp_req = build_cip_request(
            SVC_MULTIPLE_SERVICE_PACKET,
            build_logical_path(0x02, 0x01),
            msp_data,
        )
        reply = self._execute_cip(msp_req, allow_embedded_error=True)
        if len(reply.data) < 2:
            raise TransportError("Truncated Multiple Service Packet reply.")

        reply_count = struct.unpack_from("<H", reply.data, 0)[0]
        if reply_count != count:
            raise TransportError(
                f"Multiple Service Packet count mismatch: expected {count}, got {reply_count}."
            )
        if len(reply.data) < 2 + (2 * reply_count):
            raise TransportError("Truncated Multiple Service Packet reply offset table.")

        reply_offsets = list(struct.unpack_from(f"<{reply_count}H", reply.data, 2))
        sub_replies: list[CipReply] = []
        for idx, start in enumerate(reply_offsets):
            end = reply_offsets[idx + 1] if idx + 1 < reply_count else len(reply.data)
            if start > end or end > len(reply.data):
                raise TransportError("Invalid offset in Multiple Service Packet reply.")
            sub_replies.append(parse_cip_reply(reply.data[start:end]))
        return sub_replies

    def refresh_variables(self, should_abort: Callable[[], bool] | None = None) -> None:
        """Query Omron Tag Name Server (``0x6A``/``0x5F``) and resolve variable data types."""
        if not self.is_connected():
            raise TransportError("NativeCipTransport is not connected.")

        tns_path = build_logical_path(0x6A, 0x0000, force_16bit_instance=True)
        current_instance = 1
        discovered: list[str] = []
        seen_lower: set[str] = set()

        sock = self._sock
        if sock is not None:
            sock.settimeout(self._reply_timeout)
        try:
            for _page in range(MAX_SYMBOL_LIST_PAGES):
                if should_abort is not None and should_abort():
                    raise TransportError("Tag discovery aborted.")
                req_data = struct.pack("<IIH", current_instance, 100, 2)
                req = build_cip_request(SVC_GET_INSTANCE_LIST_EX2, tns_path, req_data)
                reply = self._execute_cip(req)
                if len(reply.data) < 4:
                    break

                instance_count = struct.unpack_from("<H", reply.data, 0)[0]
                more_flag = reply.data[2]
                raw_entries = reply.data[4:]
                pos = 0
                for _ in range(instance_count):
                    if pos + 6 > len(raw_entries):
                        raise TransportError("Truncated Omron Tag Name Server instance list entry.")
                    data_length = struct.unpack_from("<H", raw_entries, pos + 4)[0]
                    entry_start = pos + 4
                    entry_end = entry_start + data_length + 2
                    if entry_end > len(raw_entries):
                        raise TransportError("Truncated Omron Tag Name Server entry payload.")
                    entry = raw_entries[entry_start:entry_end]
                    pos = entry_end
                    if len(entry) >= 9:
                        name_len = entry[8]
                        tag_name = entry[9 : 9 + name_len].decode("utf-8", errors="replace")
                        if tag_name and tag_name.lower() not in seen_lower:
                            seen_lower.add(tag_name.lower())
                            discovered.append(tag_name)

                if more_flag == 0 or instance_count == 0:
                    break
                current_instance += instance_count
            else:
                raise TransportError(
                    f"Omron Tag Name Server pagination exceeded {MAX_SYMBOL_LIST_PAGES} pages."
                )

            self._user_variables = discovered
            self._tag_types.clear()
            self._tag_types_lower.clear()
            self._tag_type_names.clear()
            self._discover_variable_types(discovered, should_abort=should_abort)
        finally:
            if self._sock is not None:
                self._sock.settimeout(min(self._poll_timeout, self._reply_timeout))

    def _discover_variable_types(
        self,
        names: list[str],
        should_abort: Callable[[], bool] | None = None,
    ) -> None:
        if not names:
            return
        chunks: list[list[tuple[str, bytes]]] = []
        cur_chunk: list[tuple[str, bytes]] = []
        cur_req_bytes = 6 + 2
        cur_rep_bytes = 6

        for name in names:
            sub_req = build_cip_request(SVC_GET_ATTRIBUTE_ALL, build_symbolic_path(name))
            est_rep = 32
            next_req = cur_req_bytes + 2 + len(sub_req)
            next_rep = cur_rep_bytes + 2 + est_rep
            if cur_chunk and (next_req > MAX_UCMM_CIP_BYTES or next_rep > MAX_UCMM_CIP_BYTES):
                chunks.append(cur_chunk)
                cur_chunk = []
                cur_req_bytes = 6 + 2
                cur_rep_bytes = 6
            cur_chunk.append((name, sub_req))
            cur_req_bytes += 2 + len(sub_req)
            cur_rep_bytes += 2 + est_rep
        if cur_chunk:
            chunks.append(cur_chunk)

        for chunk in chunks:
            if should_abort is not None and should_abort():
                raise TransportError("Tag type discovery aborted.")
            if len(chunk) == 1:
                name, sub_req = chunk[0]
                try:
                    sub_reply = self._execute_cip(sub_req)
                    self._record_attr_all_type(name, sub_reply)
                except TagNotFoundError:
                    continue
            else:
                try:
                    sub_replies = self._execute_multiple_service([req for _, req in chunk])
                except TransportError:
                    for name, sub_req in chunk:
                        if should_abort is not None and should_abort():
                            raise TransportError("Tag type discovery aborted.") from None
                        try:
                            self._record_attr_all_type(name, self._execute_cip(sub_req))
                        except TagNotFoundError:
                            continue
                    continue
                for (name, _), sub_reply in zip(chunk, sub_replies, strict=True):
                    if sub_reply.general_status == CIP_STATUS_OK:
                        self._record_attr_all_type(name, sub_reply)

    def _record_attr_all_type(self, name: str, reply: CipReply) -> None:
        if len(reply.data) >= 5:
            self._cache_tag_type(name, reply.data[4])

    def _cache_tag_type(self, name: str, type_code: int) -> None:
        self._tag_types[name] = type_code
        self._tag_types_lower[name.lower()] = type_code
        self._tag_type_names[name] = CIP_TYPE_NAMES.get(type_code, f"0x{type_code:02X}")

    def list_user_variables(self) -> list[str]:
        """Return cached list of user-published PLC variable names."""
        return list(self._user_variables)

    def get_variable_types(self) -> dict[str, str]:
        """Return mapping of variable name to IEC data type string."""
        return dict(self._tag_type_names)

    def read_tag(self, name: str) -> Any:
        """Read a single symbolic PLC tag using CIP Read Tag (``0x4C``)."""
        path = build_symbolic_path(name)
        req = build_cip_request(SVC_READ_TAG, path, struct.pack("<H", 1))
        reply = self._execute_cip(req)
        type_code, value = decode_read_tag_reply(reply.data)
        self._cache_tag_type(name, type_code)
        return value

    def _resolve_tag_type(self, name: str) -> int:
        if name in self._tag_types:
            return self._tag_types[name]
        lower_code = self._tag_types_lower.get(name.lower())
        if lower_code is not None:
            self._tag_types[name] = lower_code
            return lower_code

        path = build_symbolic_path(name)
        try:
            attr_reply = self._execute_cip(build_cip_request(SVC_GET_ATTRIBUTE_ALL, path))
            if len(attr_reply.data) >= 5:
                type_code = attr_reply.data[4]
                self._cache_tag_type(name, type_code)
                return type_code
        except (TagNotFoundError, TransportError) as exc:
            log.debug("Get_Attribute_All for tag '%s' fell back to Read_Tag: %s", name, exc)

        req = build_cip_request(SVC_READ_TAG, path, struct.pack("<H", 1))
        read_reply = self._execute_cip(req)
        type_code, _ = decode_read_tag_reply(read_reply.data)
        self._cache_tag_type(name, type_code)
        return type_code

    def write_tag(self, name: str, value: Any) -> None:
        """Write a single symbolic PLC tag using CIP Write Tag (``0x4D``)."""
        type_code = self._resolve_tag_type(name)
        encoded = encode_cip_value(type_code, value)
        payload = bytes((type_code, 0x00)) + struct.pack("<H", 1) + encoded
        req = build_cip_request(SVC_WRITE_TAG, build_symbolic_path(name), payload)
        self._execute_cip(req)

    def read_tags(self, names: list[str]) -> dict[str, Any]:
        """Batch-read symbolic tags via CIP Multiple Service Packet (``0x0A``)."""
        self.last_batch_errors.clear()
        if not names:
            return {}
        if not self.is_connected():
            raise TransportError("NativeCipTransport is not connected.")

        unique_names = list(dict.fromkeys(names))
        items: list[tuple[str, bytes, int]] = []
        for name in unique_names:
            sub_req = build_cip_request(SVC_READ_TAG, build_symbolic_path(name), struct.pack("<H", 1))
            est_reply = 260 if self._tag_types_lower.get(name.lower()) == CIP_STRING else 24
            items.append((name, sub_req, est_reply))

        chunks: list[list[tuple[str, bytes, int]]] = []
        cur_chunk: list[tuple[str, bytes, int]] = []
        cur_req_bytes = 6 + 2
        cur_rep_bytes = 6

        for item in items:
            _, sub_req, est_rep = item
            next_req = cur_req_bytes + 2 + len(sub_req)
            next_rep = cur_rep_bytes + 2 + est_rep
            if cur_chunk and (next_req > MAX_UCMM_CIP_BYTES or next_rep > MAX_UCMM_CIP_BYTES):
                chunks.append(cur_chunk)
                cur_chunk = []
                cur_req_bytes = 6 + 2
                cur_rep_bytes = 6
            cur_chunk.append(item)
            cur_req_bytes += 2 + len(sub_req)
            cur_rep_bytes += 2 + est_rep
        if cur_chunk:
            chunks.append(cur_chunk)

        results: dict[str, Any] = {}
        for chunk in chunks:
            if len(chunk) == 1:
                name = chunk[0][0]
                try:
                    results[name] = self.read_tag(name)
                except TagNotFoundError:
                    self.last_batch_errors[name] = CIP_STATUS_PATH_DEST_UNKNOWN
                continue

            sub_replies = self._execute_multiple_service([sub_req for _, sub_req, _ in chunk])
            for (name, _, _), sub_reply in zip(chunk, sub_replies, strict=True):
                if sub_reply.general_status == CIP_STATUS_OK:
                    type_code, val = decode_read_tag_reply(sub_reply.data)
                    self._cache_tag_type(name, type_code)
                    results[name] = val
                elif sub_reply.general_status == CIP_STATUS_RESOURCE_UNAVAILABLE:
                    try:
                        results[name] = self.read_tag(name)
                    except TagNotFoundError:
                        self.last_batch_errors[name] = CIP_STATUS_PATH_DEST_UNKNOWN
                else:
                    self.last_batch_errors[name] = sub_reply.general_status

        return results
