"""Loopback mock NJ301 EtherNet/IP CIP server and unit tests for native_cip.py."""

from __future__ import annotations

import os
import socketserver
import struct
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from native_cip import (
    CIP_BOOL,
    CIP_BYTE,
    CIP_DINT,
    CIP_DWORD,
    CIP_INT,
    CIP_LINT,
    CIP_LREAL,
    CIP_LWORD,
    CIP_REAL,
    CIP_SINT,
    CIP_STATUS_EMBEDDED_SERVICE_ERROR,
    CIP_STATUS_OK,
    CIP_STATUS_PATH_DEST_UNKNOWN,
    CIP_STATUS_RESOURCE_UNAVAILABLE,
    CIP_STRING,
    CIP_TYPE_NAMES,
    CIP_UDINT,
    CIP_UINT,
    CIP_ULINT,
    CIP_USINT,
    CIP_WORD,
    EIP_HEADER_SIZE,
    EIP_REGISTER_SESSION,
    EIP_SEND_RR_DATA,
    EIP_UNREGISTER_SESSION,
    MAX_SYMBOL_LIST_PAGES,
    MAX_UCMM_CIP_BYTES,
    SVC_GET_ATTRIBUTE_ALL,
    SVC_GET_INSTANCE_LIST_EX2,
    SVC_MULTIPLE_SERVICE_PACKET,
    SVC_READ_TAG,
    SVC_WRITE_TAG,
    NativeCipTransport,
    build_logical_path,
    build_symbolic_path,
    decode_cip_value,
    encode_cip_value,
    pack_eip_header,
    pack_send_rr_data,
    recv_exact,
    unpack_eip_header,
    unpack_send_rr_data,
)
from plc_transport import TagNotFoundError, TransportError


def _decode_symbolic_path(path: bytes) -> str:
    parts: list[str] = []
    pos = 0
    while pos < len(path):
        seg = path[pos]
        if seg == 0x91:
            slen = path[pos + 1]
            text = path[pos + 2 : pos + 2 + slen].decode("utf-8", errors="replace")
            parts.append(text if not parts else f".{text}")
            step = 2 + slen + (1 if (2 + slen) % 2 != 0 else 0)
            pos += step
        elif seg == 0x28:
            parts.append(f"[{path[pos + 1]}]")
            pos += 2
        elif seg == 0x29:
            idx = struct.unpack_from("<H", path, pos + 2)[0]
            parts.append(f"[{idx}]")
            pos += 4
        elif seg == 0x2A:
            idx = struct.unpack_from("<I", path, pos + 2)[0]
            parts.append(f"[{idx}]")
            pos += 6
        else:
            break
    return "".join(parts)


class _MockCipHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        srv: MockNJ301CipServer = self.server  # type: ignore[assignment]
        sock = self.request
        sock.settimeout(1.0)
        while not srv.stop_event.is_set():
            try:
                hdr = recv_exact(sock, EIP_HEADER_SIZE)
            except TransportError:
                break
            cmd, length, session, _, ctx, _ = unpack_eip_header(hdr)
            try:
                cmd_data = recv_exact(sock, length)
            except TransportError:
                break

            if cmd == EIP_REGISTER_SESSION:
                resp = pack_eip_header(
                    EIP_REGISTER_SESSION,
                    4,
                    session_handle=0x12345678,
                    status=0,
                    sender_context=ctx,
                ) + b"\x01\x00\x00\x00"
                sock.sendall(resp)
            elif cmd == EIP_UNREGISTER_SESSION:
                srv.unregister_count += 1
                break
            elif cmd == EIP_SEND_RR_DATA:
                cip_req = unpack_send_rr_data(cmd_data)
                srv.max_cip_frame_bytes = max(srv.max_cip_frame_bytes, len(cip_req))
                if srv.stall_next_request:
                    srv.stall_next_request = False
                    srv.stop_event.wait(timeout=1.5)
                    break
                if srv.inject_busy_count > 0:
                    srv.inject_busy_count -= 1
                    cip_rep = bytes((cip_req[0] | 0x80, 0x00, CIP_STATUS_RESOURCE_UNAVAILABLE, 0x00))
                else:
                    cip_rep = srv.handle_cip_request(cip_req)
                rr_resp = pack_send_rr_data(cip_rep, timeout=0)
                resp = pack_eip_header(
                    EIP_SEND_RR_DATA,
                    len(rr_resp),
                    session_handle=session,
                    status=0,
                    sender_context=ctx,
                ) + rr_resp
                sock.sendall(resp)


class MockNJ301CipServer(socketserver.ThreadingTCPServer):
    """In-process loopback EtherNet/IP CIP mock server emulating Omron NJ301."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        tags: dict[str, tuple[int, Any]],
        *,
        page_size: int = 100,
    ) -> None:
        self.tags: dict[str, tuple[int, Any]] = dict(tags)
        self.page_size = page_size
        self.stop_event = threading.Event()
        self.request_counts: Counter[int] = Counter()
        self.unregister_count = 0
        self.max_cip_frame_bytes = 0
        self.inject_busy_count = 0
        self.stall_next_request = False
        self._lock = threading.Lock()
        super().__init__(("127.0.0.1", 0), _MockCipHandler)
        self.port: int = int(self.server_address[1])
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)

    def __enter__(self) -> MockNJ301CipServer:
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.stop_event.set()
        self.shutdown()
        self.server_close()

    def _find_tag(self, name: str) -> tuple[str, int, Any] | None:
        target = name.lower()
        for k, (tc, val) in self.tags.items():
            if k.lower() == target:
                return k, tc, val
        return None

    def handle_cip_request(self, cip_req: bytes) -> bytes:
        service = cip_req[0]
        path_words = cip_req[1]
        path_end = 2 + (2 * path_words)
        path = cip_req[2:path_end]
        req_data = cip_req[path_end:]
        self.request_counts[service] += 1

        if service == SVC_GET_INSTANCE_LIST_EX2:
            start_inst, req_count, _ = struct.unpack_from("<IIH", req_data, 0)
            with self._lock:
                names = list(self.tags.keys())
            start_idx = max(0, start_inst - 1)
            limit = min(req_count, self.page_size)
            slice_names = names[start_idx : start_idx + limit]
            more_flag = 1 if (start_idx + len(slice_names)) < len(names) else 0
            entries = bytearray()
            for offset_idx, name in enumerate(slice_names):
                name_b = name.encode("utf-8")
                inst_id = start_inst + offset_idx
                data_len = 7 + len(name_b)
                entries.extend(b"\x00\x00\x00\x00")
                entries.extend(struct.pack("<H", data_len))
                entries.extend(b"\x6b\x00")
                entries.extend(struct.pack("<IB", inst_id, len(name_b)))
                entries.extend(name_b)
            payload = struct.pack("<HBB", len(slice_names), more_flag, 0) + bytes(entries)
            return bytes((service | 0x80, 0x00, CIP_STATUS_OK, 0x00)) + payload

        if service == SVC_MULTIPLE_SERVICE_PACKET:
            count = struct.unpack_from("<H", req_data, 0)[0]
            offsets = list(struct.unpack_from(f"<{count}H", req_data, 2))
            sub_replies: list[bytes] = []
            any_err = False
            for idx, start in enumerate(offsets):
                end = offsets[idx + 1] if idx + 1 < count else len(req_data)
                sub_rep = self.handle_cip_request(req_data[start:end])
                if sub_rep[2] != CIP_STATUS_OK:
                    any_err = True
                sub_replies.append(sub_rep)
            rep_offsets: list[int] = []
            cursor = 2 + (2 * count)
            for sub in sub_replies:
                rep_offsets.append(cursor)
                cursor += len(sub)
            msp_payload = struct.pack(f"<H{count}H", count, *rep_offsets) + b"".join(sub_replies)
            status = CIP_STATUS_EMBEDDED_SERVICE_ERROR if any_err else CIP_STATUS_OK
            return bytes((service | 0x80, 0x00, status, 0x00)) + msp_payload

        tag_name = _decode_symbolic_path(path)
        with self._lock:
            found = self._find_tag(tag_name)
            if found is None:
                return bytes((service | 0x80, 0x00, CIP_STATUS_PATH_DEST_UNKNOWN, 0x00))
            canon, type_code, val = found

            if service == SVC_GET_ATTRIBUTE_ALL:
                attr_data = bytes((0, 0, 0, 0, type_code)) + (b"\x00" * 11)
                return bytes((service | 0x80, 0x00, CIP_STATUS_OK, 0x00)) + attr_data

            if service == SVC_READ_TAG:
                encoded = encode_cip_value(type_code, val)
                return bytes((service | 0x80, 0x00, CIP_STATUS_OK, 0x00, type_code, 0x00)) + encoded

            if service == SVC_WRITE_TAG:
                w_type = req_data[0]
                add_len = req_data[1]
                w_payload = req_data[4 + add_len :]
                new_val = decode_cip_value(w_type, w_payload)
                self.tags[canon] = (w_type, new_val)
                return bytes((service | 0x80, 0x00, CIP_STATUS_OK, 0x00))

        return bytes((service | 0x80, 0x00, CIP_STATUS_PATH_DEST_UNKNOWN, 0x00))


def test_eip_header_and_path_builders() -> None:
    hdr = pack_eip_header(0x006F, 42, session_handle=0xAABBCCDD, status=0, sender_context=99, options=0)
    assert len(hdr) == 24
    assert unpack_eip_header(hdr) == (0x006F, 42, 0xAABBCCDD, 0, 99, 0)

    # Odd-length tag name gets 0x00 pad byte to stay even-aligned
    sym_odd = build_symbolic_path("HMI_Cmd")
    assert len(sym_odd) % 2 == 0
    assert sym_odd[:2] == b"\x91\x07"
    assert sym_odd.endswith(b"\x00")

    # Array element segment
    sym_arr = build_symbolic_path("Axis[2].Pos")
    assert len(sym_arr) % 2 == 0
    assert b"\x28\x02" in sym_arr

    # Omron Tag Name Server path uses 16-bit instance 0x0000
    tns = build_logical_path(0x6A, 0x0000, force_16bit_instance=True)
    assert tns == b"\x20\x6a\x25\x00\x00\x00"


def test_cip_codec_all_iec_types() -> None:
    # Omron NJ301 BOOL is 2 bytes little-endian on the wire
    bool_wire = encode_cip_value(CIP_BOOL, True)
    assert bool_wire == b"\x01\x00"
    assert decode_cip_value(CIP_BOOL, bool_wire) is True
    assert decode_cip_value(CIP_BOOL, b"\x00\x00") is False

    samples: list[tuple[int, Any]] = [
        (CIP_SINT, -12),
        (CIP_INT, -1234),
        (CIP_DINT, -100_000),
        (CIP_LINT, -5_000_000_000),
        (CIP_USINT, 250),
        (CIP_UINT, 65000),
        (CIP_UDINT, 3_000_000_000),
        (CIP_ULINT, 9_000_000_000),
        (CIP_REAL, 12.5),
        (CIP_LREAL, -9876.54321),
        (CIP_STRING, "NJ301-OK"),
        (CIP_BYTE, 0xAB),
        (CIP_WORD, 0x5430),
        (CIP_DWORD, 0x12345678),
        (CIP_LWORD, 0x0102030405060708),
    ]
    for tc, val in samples:
        wire = encode_cip_value(tc, val)
        decoded = decode_cip_value(tc, wire)
        if tc == CIP_REAL:
            assert decoded == pytest.approx(val, rel=1e-5)
        elif tc == CIP_LREAL:
            assert decoded == pytest.approx(val, rel=1e-9)
        else:
            assert decoded == val


def test_native_cip_connect_discovery_read_write_all_types() -> None:
    tags: dict[str, tuple[int, Any]] = {
        "HMI_Sts_ServoOn": (CIP_BOOL, False),
        "HMI_Act_Pos": (CIP_LREAL, 1234.5),
        "HMI_Heartbeat": (CIP_UDINT, 10),
        "HMI_Sts_ErrorID": (CIP_WORD, 0x5420),
        "HMI_Sdo_Index": (CIP_UINT, 0x607A),
        "HMI_Sdo_Data": (CIP_DINT, -500),
        "HMI_Axis_Name": (CIP_STRING, "Axis000"),
        "HMI_Byte_Flags": (CIP_BYTE, 0x0F),
        "HMI_Dword_Status": (CIP_DWORD, 0x11223344),
        "HMI_Real_Torque": (CIP_REAL, 45.25),
        "HMI_Int_Sub": (CIP_INT, -32),
        "HMI_Sint_Mode": (CIP_SINT, 8),
    }
    # page_size=4 forces multi-page 0x5F pagination
    with MockNJ301CipServer(tags, page_size=4) as srv:
        tr = NativeCipTransport()
        tr.connect(f"127.0.0.1:{srv.port}", connect_timeout=2.0, reply_timeout=2.0)
        assert tr.is_connected()
        assert srv.request_counts[SVC_GET_INSTANCE_LIST_EX2] == 3

        user_vars = tr.list_user_variables()
        assert len(user_vars) == len(tags)
        types = tr.get_variable_types()
        assert types["HMI_Act_Pos"] == CIP_TYPE_NAMES[CIP_LREAL]
        assert types["HMI_Sts_ErrorID"] == "WORD"

        assert tr.read_tag("HMI_Sts_ServoOn") is False
        assert tr.read_tag("HMI_Act_Pos") == pytest.approx(1234.5)
        assert tr.read_tag("HMI_Sts_ErrorID") == 0x5420
        assert tr.read_tag("HMI_Axis_Name") == "Axis000"

        tr.write_tag("HMI_Sts_ServoOn", True)
        tr.write_tag("HMI_Act_Pos", -250.75)
        tr.write_tag("HMI_Axis_Name", "G5_Axis1")
        assert tr.read_tag("HMI_Sts_ServoOn") is True
        assert tr.read_tag("HMI_Act_Pos") == pytest.approx(-250.75)
        assert tr.read_tag("HMI_Axis_Name") == "G5_Axis1"

        with pytest.raises(TagNotFoundError):
            tr.read_tag("HMI_Does_Not_Exist")

        tr.close()
        assert not tr.is_connected()
        time.sleep(0.05)
        assert srv.unregister_count == 1


def test_native_cip_batch_read_chunking_and_partial_1e_errors() -> None:
    # 60 tags across 3 axes to exercise multi-frame 0x0A chunking under 502B
    tags: dict[str, tuple[int, Any]] = {}
    for ax in range(1, 4):
        for idx in range(20):
            tags[f"Ax{ax}_Telemetry_Tag_{idx:02d}"] = (CIP_LREAL, float(ax * 100 + idx))

    with MockNJ301CipServer(tags) as srv:
        tr = NativeCipTransport()
        tr.connect(f"127.0.0.1:{srv.port}")
        srv.request_counts.clear()
        srv.max_cip_frame_bytes = 0

        names = list(tags.keys()) + ["HMI_Missing_Optional_Tag"]
        res = tr.read_tags(names)

        assert len(res) == 60
        assert res["Ax3_Telemetry_Tag_19"] == pytest.approx(319.0)
        assert "HMI_Missing_Optional_Tag" not in res
        assert tr.last_batch_errors["HMI_Missing_Optional_Tag"] == CIP_STATUS_PATH_DEST_UNKNOWN
        assert srv.request_counts[SVC_MULTIPLE_SERVICE_PACKET] >= 3
        assert srv.request_counts[SVC_READ_TAG] == 61  # 61 sub-reads executed inside 0x0A frames
        assert srv.max_cip_frame_bytes <= MAX_UCMM_CIP_BYTES
        tr.close()


def test_native_cip_busy_0x02_retry_and_exhaustion() -> None:
    tags = {"HMI_Heartbeat": (CIP_UDINT, 77)}
    with MockNJ301CipServer(tags) as srv:
        tr = NativeCipTransport()
        tr.connect(f"127.0.0.1:{srv.port}")

        srv.inject_busy_count = 2
        assert tr.read_tag("HMI_Heartbeat") == 77

        srv.inject_busy_count = 5
        with pytest.raises(TransportError, match="0x02"):
            tr.read_tag("HMI_Heartbeat")
        tr.close()


def test_native_cip_stalled_socket_timeout_and_cleanup() -> None:
    tags = {"HMI_Heartbeat": (CIP_UDINT, 99)}
    with MockNJ301CipServer(tags) as srv:
        tr = NativeCipTransport()
        tr.connect(f"127.0.0.1:{srv.port}", connect_timeout=1.0, reply_timeout=0.25)
        assert tr.is_connected()

        srv.stall_next_request = True
        t0 = time.monotonic()
        with pytest.raises(TransportError, match="timed out"):
            tr.read_tag("HMI_Heartbeat")
        elapsed = time.monotonic() - t0
        assert elapsed < 1.5
        assert not tr.is_connected()

        # Reconnect cleanly after socket teardown
        tr.connect(f"127.0.0.1:{srv.port}", connect_timeout=1.0, reply_timeout=1.0)
        assert tr.read_tag("HMI_Heartbeat") == 99
        tr.close()


def _make_eip_reply(
    command: int,
    payload: bytes,
    *,
    session_handle: int,
    sender_context: int,
) -> bytes:
    return pack_eip_header(
        command,
        len(payload),
        session_handle=session_handle,
        status=0,
        sender_context=sender_context,
    ) + payload


class _ScriptedSocket:
    """Minimal in-memory socket returning one prebuilt EIP reply frame."""

    def __init__(self, reply_bytes: bytes) -> None:
        self._buf = bytearray(reply_bytes)
        self.closed = False
        self.timeout: float | None = None

    def sendall(self, data: bytes) -> None:
        return None

    def recv(self, n: int) -> bytes:
        chunk = bytes(self._buf[:n])
        del self._buf[:n]
        return chunk

    def settimeout(self, t: float | None) -> None:
        self.timeout = t

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize(
    ("bad_cmd", "bad_ctx", "bad_session", "bad_service", "match"),
    [
        (EIP_REGISTER_SESSION, False, False, False, "command mismatch"),
        (EIP_SEND_RR_DATA, True, False, False, "sender context mismatch"),
        (EIP_SEND_RR_DATA, False, True, False, "session mismatch"),
        (EIP_SEND_RR_DATA, False, False, True, "reply service mismatch"),
    ],
)
def test_native_cip_frame_and_service_mismatches_invalidate_session(
    bad_cmd: int,
    bad_ctx: bool,
    bad_session: bool,
    bad_service: bool,
    match: str,
) -> None:
    tr = NativeCipTransport()
    tr._session_handle = 0x12345678
    tr._sender_context = 42

    cip_svc = 0x00 if bad_service else (SVC_READ_TAG | 0x80)
    cip_rep = bytes((cip_svc, 0x00, CIP_STATUS_OK, 0x00, CIP_UDINT, 0x00)) + struct.pack("<I", 7)
    rr_rep = pack_send_rr_data(cip_rep)
    raw = _make_eip_reply(
        bad_cmd,
        rr_rep,
        session_handle=0x99999999 if bad_session else 0x12345678,
        sender_context=999 if bad_ctx else 42,
    )
    fake_sock = _ScriptedSocket(raw)
    tr._sock = fake_sock  # type: ignore[assignment]

    with pytest.raises(TransportError, match=match):
        tr.read_tag("HMI_Heartbeat")

    assert fake_sock.closed is True
    assert tr._sock is None
    assert tr._session_handle == 0
    assert not tr.is_connected()


def test_native_cip_poll_timeout_applied_post_connect() -> None:
    tags = {"HMI_Heartbeat": (CIP_UDINT, 55)}
    with MockNJ301CipServer(tags) as srv:
        tr = NativeCipTransport(poll_timeout=1.5)
        tr.connect(f"127.0.0.1:{srv.port}", connect_timeout=1.0, reply_timeout=5.0)
        assert tr._sock is not None
        assert tr._sock.gettimeout() == pytest.approx(1.5)

        tr.refresh_variables()
        assert tr._sock.gettimeout() == pytest.approx(1.5)
        tr.close()


def test_native_cip_refresh_variables_pagination_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    tr = NativeCipTransport()
    tr._sock = _ScriptedSocket(b"")  # type: ignore[assignment]
    tr._session_handle = 1

    # Always return 1 entry with more_flag=1 so pagination would loop forever without bound
    entry_name = b"TagA"
    entry = struct.pack("<HHBBBB", 8 + len(entry_name), 0, 0, 0, len(entry_name), 0)[:6]
    # Build valid TNS entry: 4-byte header + uint16 data_len + 2 pad + uint8 name_len + name
    # Wait: refresh_variables reads data_length at pos+4, entry = raw_entries[pos+4 : pos+4+data_length+2],
    # and name_len at entry[8], name at entry[9 : 9+name_len]
    body = b"\x00\x00" + b"\x00\x00" + bytes([len(entry_name)]) + entry_name
    raw_entry = b"\x00\x00\x00\x00" + struct.pack("<H", len(body)) + body
    _ = entry
    tns_payload = struct.pack("<HBB", 1, 1, 0) + raw_entry

    from native_cip import CipReply

    monkeypatch.setattr(
        tr,
        "_execute_cip",
        lambda req, allow_embedded_error=False: CipReply(
            reply_service=(SVC_GET_INSTANCE_LIST_EX2 | 0x80),
            general_status=CIP_STATUS_OK,
            ext_status=b"",
            data=tns_payload,
        ),
    )

    with pytest.raises(TransportError, match=f"exceeded {MAX_SYMBOL_LIST_PAGES} pages"):
        tr.refresh_variables()


def test_encode_cip_value_overflow_raises_transport_error() -> None:
    with pytest.raises(TransportError, match="Failed to encode CIP type"):
        encode_cip_value(CIP_UINT, -1)
    with pytest.raises(TransportError, match="Failed to encode CIP type"):
        encode_cip_value(CIP_UDINT, 1 << 40)


def test_plc_tag_checker_read_error_returns_one_and_batch_fallback_warns(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from tools import plc_tag_checker

    class _FakeTransport:
        backend_name = "native_cip"
        supports_batch_read = True

        def connect(self, ip: str, connect_timeout: float = 3.0, reply_timeout: float = 5.0) -> None:
            return None

        def list_user_variables(self) -> list[str]:
            return list(plc_tag_checker.TAG_PROFILES[plc_tag_checker.DEFAULT_TAG_PROFILE].values())

        def read_tags(self, names: list[str]) -> dict[str, Any]:
            raise TransportError("batch failed")

        def read_tag(self, name: str) -> Any:
            if name == "mc_en":
                raise TransportError("read timeout")
            return 0

        def close(self) -> None:
            return None

    monkeypatch.setattr(plc_tag_checker, "create_transport", lambda backend: _FakeTransport())
    rc = plc_tag_checker.main(["--ip", "127.0.0.1", "--profile", plc_tag_checker.DEFAULT_TAG_PROFILE])
    out = capsys.readouterr().out
    assert rc == 1
    assert "[WARN]" in out
    assert "<read error:" in out
    assert "All SoftHMI tags verified on PLC!" not in out


def test_transact_eip_closes_socket_on_nonzero_reply_status() -> None:
    from native_cip import EIP_SEND_RR_DATA, pack_eip_header

    tr = NativeCipTransport()
    tr._session_handle = 0x12345678
    expected_ctx = tr._next_context_val = 1  # will be incremented to 2
    _ = expected_ctx

    class _ContextEchoSocket:
        def __init__(self) -> None:
            self.closed = False
            self._reply = b""
            self._pos = 0

        def sendall(self, data: bytes) -> None:
            cmd, _length, sess, status, ctx, _opts = struct.unpack_from("<HHIIQI", data, 0)
            _ = status
            self._reply = pack_eip_header(cmd, 0, session_handle=sess, status=0x0064, sender_context=ctx)
            self._pos = 0

        def recv(self, n: int) -> bytes:
            chunk = self._reply[self._pos : self._pos + n]
            self._pos += len(chunk)
            return chunk

        def close(self) -> None:
            self.closed = True

    sock = _ContextEchoSocket()
    tr._sock = sock  # type: ignore[assignment]

    with pytest.raises(TransportError, match="status=0x00000064"):
        tr._transact_eip(EIP_SEND_RR_DATA, b"")

    assert sock.closed is True
    assert tr._sock is None
    assert tr._session_handle == 0


def test_execute_cip_does_not_retry_busy_on_write_tag(monkeypatch: pytest.MonkeyPatch) -> None:
    from native_cip import CIP_STATUS_RESOURCE_UNAVAILABLE, SVC_READ_TAG, SVC_WRITE_TAG, pack_send_rr_data

    tr = NativeCipTransport()
    tr._sock = object()  # type: ignore[assignment]
    tr._session_handle = 1
    calls = 0

    def fake_transact(cmd: int, payload: bytes) -> tuple[int, int, bytes]:
        nonlocal calls
        calls += 1
        # Reply with general_status = 0x02 (CIP_STATUS_RESOURCE_UNAVAILABLE)
        svc = SVC_WRITE_TAG if calls == 1 and b"\x4d" in payload else SVC_READ_TAG
        cip_reply = bytes([(svc | 0x80) & 0xFF, 0x00, CIP_STATUS_RESOURCE_UNAVAILABLE, 0x00])
        return cmd, 1, pack_send_rr_data(cip_reply)

    monkeypatch.setattr(tr, "_transact_eip", fake_transact)
    monkeypatch.setattr("native_cip.time.sleep", lambda _s: None)

    with pytest.raises(TransportError, match="status 0x02"):
        tr._execute_cip(bytes([SVC_WRITE_TAG, 0x00]))
    assert calls == 1

    # Read tag (idempotent) still retries up to MAX_BUSY_RETRIES + 1 attempts
    calls = 0
    with pytest.raises(TransportError, match="status 0x02"):
        tr._execute_cip(bytes([SVC_READ_TAG, 0x00]))
    assert calls > 1


def test_refresh_variables_aborts_when_should_abort_true(monkeypatch: pytest.MonkeyPatch) -> None:
    from native_cip import CipReply

    tr = NativeCipTransport()
    tr._sock = _ScriptedSocket(b"")  # type: ignore[assignment]
    tr._session_handle = 1
    calls = 0

    entry_name = b"TagA"
    body = b"\x00\x00" + b"\x00\x00" + bytes([len(entry_name)]) + entry_name
    raw_entry = b"\x00\x00\x00\x00" + struct.pack("<H", len(body)) + body
    tns_payload = struct.pack("<HBB", 1, 1, 0) + raw_entry

    def fake_exec(req: bytes, allow_embedded_error: bool = False) -> CipReply:
        nonlocal calls
        calls += 1
        return CipReply(
            reply_service=(SVC_GET_INSTANCE_LIST_EX2 | 0x80),
            general_status=CIP_STATUS_OK,
            ext_status=b"",
            data=tns_payload,
        )

    monkeypatch.setattr(tr, "_execute_cip", fake_exec)

    with pytest.raises(TransportError, match="aborted"):
        tr.refresh_variables(should_abort=lambda: calls >= 2)
    assert calls == 2
