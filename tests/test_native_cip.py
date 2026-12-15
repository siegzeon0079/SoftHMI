"""Loopback mock NJ301 EtherNet/IP CIP server and unit tests for native_cip.py."""

from __future__ import annotations

from collections import Counter
import os
import socketserver
import struct
import sys
import threading
import time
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
