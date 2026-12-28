import json
import socket
import struct
import threading
import time

import pytest

from main import SoftHMIController
from telemetry_bridge import (
    LocalTelemetryServer,
    build_telemetry_frame,
    compute_ws_accept,
    encode_ws_text_frame,
    validate_loopback_host,
)


def test_validate_loopback_host():
    for host in ("127.0.0.1", "localhost", "::1"):
        assert validate_loopback_host(host) == host
    for host in ("0.0.0.0", "192.168.1.10", "example.com"):
        with pytest.raises(ValueError):
            validate_loopback_host(host)


def test_build_telemetry_frame_shape_and_filtering():
    frame = json.loads(build_telemetry_frame({"Axis1": 42.5, "Axis2": float("nan"), "Axis3": float("inf")}, 1250))
    assert frame == {"timeMs": 1250.0, "values": {"Axis1": 42.5}}

    with pytest.raises(ValueError):
        build_telemetry_frame({"Axis1": float("nan"), "Axis2": float("-inf")})


def test_compute_ws_accept_and_frame_lengths():
    assert compute_ws_accept("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="

    short = encode_ws_text_frame("x" * 125)
    assert short[:2] == bytes((0x81, 125))
    medium = encode_ws_text_frame("x" * 126)
    assert medium[:4] == bytes((0x81, 126, 0, 126))
    long = encode_ws_text_frame("x" * 65536)
    assert long[:4] == bytes((0x81, 127, 0, 0))
    assert struct.unpack("!Q", long[2:10])[0] == 65536


def _receive_http_response(client):
    response = bytearray()
    while b"\r\n\r\n" not in response:
        response.extend(client.recv(4096))
    return bytes(response)


def _read_server_text_frame(client):
    header = client.recv(2)
    assert len(header) == 2
    length = header[1] & 0x7F
    if length == 126:
        length = struct.unpack("!H", client.recv(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", client.recv(8))[0]

    payload = bytearray()
    while len(payload) < length:
        payload.extend(client.recv(length - len(payload)))
    return payload.decode("utf-8")


def test_loopback_server_end_to_end():
    server = LocalTelemetryServer(port=0)
    server.start()
    client = socket.create_connection(("127.0.0.1", server.port), timeout=2)
    client.settimeout(2)

    try:
        key = "dGhlIHNhbXBsZSBub25jZQ=="
        request = (
            "GET / HTTP/1.1\r\n"
            "Host: 127.0.0.1\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        client.sendall(request.encode("ascii"))
        response = _receive_http_response(client)

        assert b"101 Switching Protocols" in response
        assert f"Sec-WebSocket-Accept: {compute_ws_accept(key)}".encode("ascii") in response
        deadline = time.monotonic() + 1
        while server.client_count == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.client_count == 1

        assert server.broadcast({"Axis1": 42.5, "Axis2": -10.0}, time_ms=1250) == 1
        payload = json.loads(_read_server_text_frame(client))
        assert payload == {"timeMs": 1250.0, "values": {"Axis1": 42.5, "Axis2": -10.0}}
    finally:
        client.close()
        server.stop()

    assert server.client_count == 0


def test_extract_telemetry_values():
    snap = type("Snapshot", (), {"actual_pos": 11.25})()
    assert SoftHMIController.extract_telemetry_values(snap) == {"Axis1": 11.25}
    assert SoftHMIController.extract_telemetry_values(
        snap,
        {"Axis1": 12.5, "Axis2": -3.0, "Axis3": 7.0},
    ) == {"Axis1": 12.5, "Axis2": -3.0, "Axis3": 7.0}


def test_handshake_completes_before_client_registration():
    server = LocalTelemetryServer(port=0)
    request = (
        b"GET / HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\n"
        b"Upgrade: websocket\r\n"
        b"Connection: Upgrade\r\n"
        b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
        b"Sec-WebSocket-Version: 13\r\n\r\n"
    )

    class FakeSocket:
        def __init__(self):
            self.request = request
            self.sent = bytearray()
            self.registration_was_empty_during_send = None

        def settimeout(self, _timeout):
            pass

        def recv(self, _size):
            if self.request:
                chunk = self.request
                self.request = b""
                return chunk
            return b""

        def sendall(self, data):
            self.registration_was_empty_during_send = server.client_count == 0
            self.sent.extend(data)

        def shutdown(self, _mode):
            pass

        def close(self):
            pass

    client = FakeSocket()
    server._handle_client(client)

    assert client.registration_was_empty_during_send is True
    assert b"101 Switching Protocols" in client.sent
    assert server.client_count == 0


def test_concurrent_stop_during_accept_and_active_clients():
    request = (
        b"GET / HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\n"
        b"Upgrade: websocket\r\n"
        b"Connection: Upgrade\r\n"
        b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
        b"Sec-WebSocket-Version: 13\r\n\r\n"
    )
    max_burst_connections = 12

    def _connect_burst(
        port: int,
        stop_ev: threading.Event,
        started_ev: threading.Event,
        socks: list[socket.socket],
        socks_lock: threading.Lock,
    ) -> None:
        started_ev.set()
        for _ in range(max_burst_connections):
            if stop_ev.is_set():
                break
            try:
                sock = socket.create_connection(("127.0.0.1", port), timeout=0.5)
                sock.sendall(request)
                with socks_lock:
                    socks.append(sock)
            except OSError:
                break
            stop_ev.wait(0.005)

    for _ in range(6):
        with LocalTelemetryServer(port=0) as server:
            opened: list[socket.socket] = []
            socks_lock = threading.Lock()
            stop_clients = threading.Event()
            burst_started = threading.Event()

            # Establish one active upgraded WebSocket client blocked in recv() before stop()
            active = socket.create_connection(("127.0.0.1", server.port), timeout=2.0)
            active.settimeout(2.0)
            active.sendall(request)
            response = _receive_http_response(active)
            assert b"101 Switching Protocols" in response
            opened.append(active)
            deadline = time.monotonic() + 2.0
            while server.client_count < 1 and time.monotonic() < deadline:
                time.sleep(0.005)
            assert server.client_count >= 1

            # Hold a half-open pre-handshake socket before starting the burst so it never starves
            partial = socket.create_connection(("127.0.0.1", server.port), timeout=2.0)
            partial.sendall(b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n")
            opened.append(partial)

            # Bounded, paced connector burst exercises concurrent stop() during accept()
            connector = threading.Thread(
                target=_connect_burst,
                args=(server.port, stop_clients, burst_started, opened, socks_lock),
                daemon=True,
            )
            connector.start()
            assert burst_started.wait(timeout=1.0)
            time.sleep(0.01)

            t0 = time.monotonic()
            server.stop()
            stop_elapsed = time.monotonic() - t0

            stop_clients.set()
            connector.join(timeout=2.0)
            with socks_lock:
                to_close = list(opened)
                opened.clear()
            for sock in to_close:
                try:
                    sock.close()
                except OSError:
                    pass

            assert stop_elapsed < 1.5
            assert server.client_count == 0
            leaked = [th.name for th in threading.enumerate() if th.name.startswith("telemetry-")]
            assert leaked == []
