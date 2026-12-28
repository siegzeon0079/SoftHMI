"""Localhost-only, standard-library RFC 6455 telemetry WebSocket server."""

import base64
import hashlib
import json
import math
import socket
import struct
import threading
import time

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def validate_loopback_host(host: str) -> str:
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError(f"host must be loopback; got {host!r}")
    return host


def build_telemetry_frame(values: dict[str, float], time_ms: float | None = None) -> str:
    finite_values = {}
    for channel, value in values.items():
        try:
            numeric_value = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"invalid telemetry value for {channel!r}") from exc
        if math.isfinite(numeric_value):
            finite_values[channel] = numeric_value

    if not finite_values:
        raise ValueError("no finite telemetry channels remain")

    if time_ms is None:
        numeric_time = time.time() * 1000.0
    else:
        try:
            numeric_time = float(time_ms)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("time_ms must be finite") from exc
    if not math.isfinite(numeric_time):
        raise ValueError("time_ms must be finite")

    return json.dumps(
        {"timeMs": numeric_time, "values": finite_values},
        allow_nan=False,
        separators=(",", ":"),
    )


def compute_ws_accept(sec_websocket_key: str) -> str:
    digest = hashlib.sha1((sec_websocket_key + _WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def encode_ws_text_frame(payload: str) -> bytes:
    encoded = payload.encode("utf-8")
    length = len(encoded)
    if length < 126:
        header = struct.pack("!BB", 0x81, length)
    elif length <= 65535:
        header = struct.pack("!BBH", 0x81, 126, length)
    else:
        header = struct.pack("!BBQ", 0x81, 127, length)
    return header + encoded


class LocalTelemetryServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765):
        self.host = validate_loopback_host(host)
        self.requested_port = port
        self.port = port
        self._listen_socket: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None
        self._handler_threads: list[threading.Thread] = []
        self._clients: set[socket.socket] = set()
        self._accepted_sockets: set[socket.socket] = set()
        self._clients_lock = threading.Lock()
        self._threads_lock = threading.Lock()
        self._stopping = threading.Event()
        self._started = threading.Event()

    def __enter__(self) -> "LocalTelemetryServer":
        self.start()
        return self

    def __exit__(self, _exc_type: object, _exc_val: object, _exc_tb: object) -> None:
        self.stop()

    @property
    def url(self) -> str:
        display_host = f"[{self.host}]" if ":" in self.host else self.host
        return f"ws://{display_host}:{self.port}"

    @property
    def client_count(self) -> int:
        with self._clients_lock:
            return len(self._clients)

    def start(self) -> None:
        if self._started.is_set():
            return

        family = socket.AF_INET6 if self.host == "::1" else socket.AF_INET
        listener = socket.socket(family, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((self.host, self.requested_port))
        listener.listen()
        listener.settimeout(0.2)
        self.port = listener.getsockname()[1]
        self._listen_socket = listener
        self._stopping.clear()
        self._started.set()
        self._accept_thread = threading.Thread(target=self._accept_loop, name="telemetry-accept", daemon=True)
        self._accept_thread.start()

    def _wake_accept_loop(self, port: int) -> None:
        wake_host = "::1" if self.host == "::1" else "127.0.0.1"
        try:
            with socket.create_connection((wake_host, port), timeout=0.05):
                pass
        except OSError:
            pass

    def stop(self) -> None:
        if not self._started.is_set():
            return

        self._stopping.set()
        listener = self._listen_socket
        wake_port = self.port
        if listener is not None:
            self._wake_accept_loop(wake_port)

        accept_thread = self._accept_thread
        self._accept_thread = None
        if accept_thread is not None:
            accept_thread.join(timeout=2.0)

        self._listen_socket = None
        if listener is not None:
            try:
                listener.close()
            except OSError:
                pass

        with self._clients_lock:
            accepted = list(self._accepted_sockets)
        for client in accepted:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        with self._threads_lock:
            threads = list(self._handler_threads)
        for thread in threads:
            thread.join(timeout=2.0)

        with self._clients_lock:
            stragglers = list(self._accepted_sockets)
            self._clients.clear()
            self._accepted_sockets.clear()
        for client in stragglers:
            try:
                client.close()
            except OSError:
                pass

        with self._threads_lock:
            self._handler_threads = [t for t in self._handler_threads if t.is_alive()]
        self._started.clear()

    def broadcast(self, values: dict[str, float], time_ms: float | None = None) -> int:
        payload = build_telemetry_frame(values, time_ms)
        frame = encode_ws_text_frame(payload)
        sent = 0
        with self._clients_lock:
            clients = list(self._clients)

        dead = []
        for client in clients:
            try:
                client.sendall(frame)
                sent += 1
            except OSError:
                dead.append(client)

        for client in dead:
            self._remove_client(client)
        return sent

    def _accept_loop(self) -> None:
        listener = self._listen_socket
        if listener is None:
            return
        while not self._stopping.is_set():
            try:
                client, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                break

            if self._stopping.is_set():
                try:
                    client.close()
                except OSError:
                    pass
                break

            client.settimeout(0.5)
            with self._clients_lock:
                if self._stopping.is_set():
                    try:
                        client.close()
                    except OSError:
                        pass
                    break
                self._accepted_sockets.add(client)

            thread = threading.Thread(
                target=self._handle_client,
                args=(client,),
                name="telemetry-client",
                daemon=True,
            )
            with self._threads_lock:
                self._handler_threads.append(thread)
            thread.start()

    def _handle_client(self, client: socket.socket) -> None:
        try:
            request = bytearray()
            while b"\r\n\r\n" not in request:
                if self._stopping.is_set():
                    return
                try:
                    chunk = client.recv(4096)
                except TimeoutError:
                    if self._stopping.is_set():
                        return
                    continue
                except OSError:
                    return
                if not chunk:
                    return
                request.extend(chunk)
                if len(request) > 65536:
                    return

            headers = {}
            lines = request.split(b"\r\n")
            if not lines or not lines[0].startswith(b"GET "):
                return
            for line in lines[1:]:
                if b":" not in line:
                    continue
                name, value = line.split(b":", 1)
                headers[name.decode("ascii", "ignore").lower()] = value.strip().decode("latin-1")

            if headers.get("upgrade", "").lower() != "websocket":
                return
            key = headers.get("sec-websocket-key")
            if not key:
                return

            accept = compute_ws_accept(key)
            response = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
            ).encode("ascii")
            try:
                client.sendall(response)
            except OSError:
                return
            if self._stopping.is_set():
                return
            with self._clients_lock:
                self._clients.add(client)

            while not self._stopping.is_set():
                try:
                    data = client.recv(4096)
                except TimeoutError:
                    continue
                except OSError:
                    break
                if not data:
                    break
        finally:
            self._remove_client(client)
            try:
                client.close()
            except OSError:
                pass
            current = threading.current_thread()
            with self._threads_lock:
                if current in self._handler_threads:
                    self._handler_threads.remove(current)

    def _remove_client(self, client: socket.socket) -> None:
        with self._clients_lock:
            self._clients.discard(client)
            self._accepted_sockets.discard(client)
