"""Pluggable USB Direct transport layer for Omron PLC and Accurax G5 drives.

Provides :class:`UsbDirectTransport` with:
- :class:`Win32DeviceHandleTransport` (native Win32 ``CreateFileW`` / overlapped I/O
  coexisting with ``PTUsbDrvS7.sys`` and ``NSX_CUSB.sys``)
- :class:`PyUsbBulkTransport` (optional ``pyusb`` / ``libusb`` bulk endpoints)
- :class:`MockUsbTransport` (scriptable offline CI transport)
"""

from __future__ import annotations

from collections import deque
import sys
from typing import Any, Callable, Protocol, runtime_checkable


class UsbTransportError(RuntimeError):
    """Base error for USB Direct transport failures."""


class UsbTimeoutError(UsbTransportError):
    """Raised when a USB read/write/ioctl exceeds its timeout."""


class UsbDriverNotReadyError(UsbTransportError):
    """Raised when the target USB driver or device handle cannot be opened."""


class UsbOperationCancelledError(UsbTransportError):
    """Raised when an active USB operation is cancelled by the user."""


@runtime_checkable
class UsbDirectTransport(Protocol):
    """Abstract synchronous USB Direct transport protocol."""

    backend_name: str

    def open(self, target: str, timeout: float = 2.0) -> None:
        ...

    def close(self) -> None:
        ...

    def is_open(self) -> bool:
        ...

    def write(self, data: bytes, timeout: float | None = None) -> int:
        ...

    def read(self, size: int, timeout: float | None = None) -> bytes:
        ...

    def transact(self, data: bytes, read_size: int = 512, timeout: float | None = None) -> bytes:
        ...

    def ioctl(
        self,
        code: int,
        in_data: bytes = b"",
        out_size: int = 512,
        timeout: float | None = None,
    ) -> bytes:
        ...

    def reset_pipes(self) -> None:
        ...


class Win32DeviceHandleTransport:
    """Pure-Python Win32 overlapped ``CreateFileW`` / ``DeviceIoControl`` transport."""

    backend_name: str = "win32"

    def __init__(self) -> None:
        self._handle: Any = None
        self._timeout: float = 2.0

    def open(self, target: str, timeout: float = 2.0) -> None:
        if sys.platform != "win32":
            raise UsbDriverNotReadyError("Win32DeviceHandleTransport is only available on Windows.")
        path = str(target or "").strip()
        if not path:
            raise UsbDriverNotReadyError("Empty Windows device interface path.")

        import ctypes
        from ctypes import wintypes

        GENERIC_READ = 0x80000000
        GENERIC_WRITE = 0x40000000
        FILE_SHARE_READ = 0x00000001
        FILE_SHARE_WRITE = 0x00000002
        OPEN_EXISTING = 3
        FILE_FLAG_OVERLAPPED = 0x40000000
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
        ]
        kernel32.CreateFileW.restype = ctypes.c_void_p

        self.close()
        handle = kernel32.CreateFileW(
            path,
            GENERIC_READ | GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            None,
            OPEN_EXISTING,
            FILE_FLAG_OVERLAPPED,
            None,
        )
        if not handle or handle == INVALID_HANDLE_VALUE:
            err = ctypes.get_last_error()
            raise UsbDriverNotReadyError(f"Failed to open USB device '{path}' (Win32 error {err}).")

        self._handle = handle
        self._timeout = max(0.05, float(timeout))

    def close(self) -> None:
        handle = self._handle
        self._handle = None
        if handle is not None and sys.platform == "win32":
            import ctypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CloseHandle(ctypes.c_void_p(handle))

    def is_open(self) -> bool:
        return self._handle is not None

    def _wait_overlapped(self, ov: Any, timeout_s: float) -> int:
        import ctypes
        from ctypes import wintypes

        WAIT_OBJECT_0 = 0x00000000
        WAIT_TIMEOUT = 0x00000102
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        ms = max(1, int(timeout_s * 1000.0))
        rc = kernel32.WaitForSingleObject(ov.hEvent, ms)
        if rc == WAIT_TIMEOUT:
            kernel32.CancelIoEx(ctypes.c_void_p(self._handle), ctypes.byref(ov))
            raise UsbTimeoutError(f"USB overlapped I/O timed out after {timeout_s:.2f}s.")
        if rc != WAIT_OBJECT_0:
            raise UsbTransportError(f"USB WaitForSingleObject failed (rc=0x{rc:08X}).")
        transferred = wintypes.DWORD(0)
        if not kernel32.GetOverlappedResult(
            ctypes.c_void_p(self._handle), ctypes.byref(ov), ctypes.byref(transferred), False
        ):
            err = ctypes.get_last_error()
            raise UsbTransportError(f"GetOverlappedResult failed (Win32 error {err}).")
        return int(transferred.value)

    def write(self, data: bytes, timeout: float | None = None) -> int:
        if not self.is_open():
            raise UsbTransportError("Win32DeviceHandleTransport is not open.")
        import ctypes
        from ctypes import wintypes

        class _Overlapped(ctypes.Structure):
            _fields_ = [
                ("Internal", ctypes.c_size_t),
                ("InternalHigh", ctypes.c_size_t),
                ("Offset", wintypes.DWORD),
                ("OffsetHigh", wintypes.DWORD),
                ("hEvent", ctypes.c_void_p),
            ]

        ERROR_IO_PENDING = 997
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        ev = kernel32.CreateEventW(None, True, False, None)
        ov = _Overlapped(hEvent=ev)
        written = wintypes.DWORD(0)
        buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        try:
            ok = kernel32.WriteFile(
                ctypes.c_void_p(self._handle), buf, len(data), ctypes.byref(written), ctypes.byref(ov)
            )
            if ok:
                return int(written.value)
            err = ctypes.get_last_error()
            if err != ERROR_IO_PENDING:
                raise UsbTransportError(f"Win32 WriteFile failed (error {err}).")
            return self._wait_overlapped(ov, self._timeout if timeout is None else float(timeout))
        finally:
            kernel32.CloseHandle(ev)

    def read(self, size: int, timeout: float | None = None) -> bytes:
        if not self.is_open():
            raise UsbTransportError("Win32DeviceHandleTransport is not open.")
        import ctypes
        from ctypes import wintypes

        class _Overlapped(ctypes.Structure):
            _fields_ = [
                ("Internal", ctypes.c_size_t),
                ("InternalHigh", ctypes.c_size_t),
                ("Offset", wintypes.DWORD),
                ("OffsetHigh", wintypes.DWORD),
                ("hEvent", ctypes.c_void_p),
            ]

        ERROR_IO_PENDING = 997
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        ev = kernel32.CreateEventW(None, True, False, None)
        ov = _Overlapped(hEvent=ev)
        read_bytes = wintypes.DWORD(0)
        buf = (ctypes.c_ubyte * max(1, int(size)))()
        try:
            ok = kernel32.ReadFile(
                ctypes.c_void_p(self._handle), buf, len(buf), ctypes.byref(read_bytes), ctypes.byref(ov)
            )
            if ok:
                return bytes(buf[: int(read_bytes.value)])
            err = ctypes.get_last_error()
            if err != ERROR_IO_PENDING:
                raise UsbTransportError(f"Win32 ReadFile failed (error {err}).")
            n = self._wait_overlapped(ov, self._timeout if timeout is None else float(timeout))
            return bytes(buf[:n])
        finally:
            kernel32.CloseHandle(ev)

    def transact(self, data: bytes, read_size: int = 512, timeout: float | None = None) -> bytes:
        self.write(data, timeout=timeout)
        return self.read(read_size, timeout=timeout)

    def ioctl(
        self,
        code: int,
        in_data: bytes = b"",
        out_size: int = 512,
        timeout: float | None = None,
    ) -> bytes:
        if not self.is_open():
            raise UsbTransportError("Win32DeviceHandleTransport is not open.")
        import ctypes
        from ctypes import wintypes

        class _Overlapped(ctypes.Structure):
            _fields_ = [
                ("Internal", ctypes.c_size_t),
                ("InternalHigh", ctypes.c_size_t),
                ("Offset", wintypes.DWORD),
                ("OffsetHigh", wintypes.DWORD),
                ("hEvent", ctypes.c_void_p),
            ]

        ERROR_IO_PENDING = 997
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        ev = kernel32.CreateEventW(None, True, False, None)
        ov = _Overlapped(hEvent=ev)
        ret_bytes = wintypes.DWORD(0)
        in_buf = (ctypes.c_ubyte * len(in_data)).from_buffer_copy(in_data) if in_data else None
        out_buf = (ctypes.c_ubyte * max(1, int(out_size)))()
        try:
            ok = kernel32.DeviceIoControl(
                ctypes.c_void_p(self._handle),
                int(code),
                in_buf,
                len(in_data),
                out_buf,
                int(out_size),
                ctypes.byref(ret_bytes),
                ctypes.byref(ov),
            )
            if ok:
                return bytes(out_buf[: int(ret_bytes.value)])
            err = ctypes.get_last_error()
            if err != ERROR_IO_PENDING:
                raise UsbTransportError(f"DeviceIoControl 0x{code:08X} failed (error {err}).")
            n = self._wait_overlapped(ov, self._timeout if timeout is None else float(timeout))
            return bytes(out_buf[:n])
        finally:
            kernel32.CloseHandle(ev)

    def reset_pipes(self) -> None:
        pass


class PyUsbBulkTransport:
    """Optional ``pyusb`` / ``libusb`` bulk transport (when WinUSB is bound)."""

    backend_name: str = "pyusb"

    def __init__(self) -> None:
        self._dev: Any = None
        self._ep_out: Any = None
        self._ep_in: Any = None
        self._timeout: float = 2.0

    def open(self, target: str, timeout: float = 2.0) -> None:
        try:
            import usb.core
            import usb.util
        except ImportError as exc:
            raise UsbDriverNotReadyError(f"pyusb is not installed: {exc}") from exc

        parts = str(target or "").strip().split(":")
        if len(parts) != 2:
            raise UsbDriverNotReadyError(f"PyUsbBulkTransport expects 'VID:PID' hex target, got {target!r}.")
        vid, pid = int(parts[0], 16), int(parts[1], 16)
        dev = usb.core.find(idVendor=vid, idProduct=pid)
        if dev is None:
            raise UsbDriverNotReadyError(f"USB device 0x{vid:04X}:0x{pid:04X} not found via libusb.")

        dev.set_configuration()
        cfg = dev.get_active_configuration()
        intf = cfg[(0, 0)]
        ep_out = usb.util.find_descriptor(
            intf,
            custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT,
        )
        ep_in = usb.util.find_descriptor(
            intf,
            custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_IN,
        )
        if ep_out is None or ep_in is None:
            raise UsbDriverNotReadyError("Bulk IN/OUT endpoints not found on USB interface.")
        self._dev = dev
        self._ep_out = ep_out
        self._ep_in = ep_in
        self._timeout = max(0.05, float(timeout))

    def close(self) -> None:
        if self._dev is not None:
            try:
                import usb.util

                usb.util.dispose_resources(self._dev)
            except Exception:
                pass
        self._dev = None
        self._ep_out = None
        self._ep_in = None

    def is_open(self) -> bool:
        return self._dev is not None and self._ep_out is not None and self._ep_in is not None

    def write(self, data: bytes, timeout: float | None = None) -> int:
        if not self.is_open():
            raise UsbTransportError("PyUsbBulkTransport is not open.")
        ms = max(1, int((self._timeout if timeout is None else float(timeout)) * 1000.0))
        return int(self._ep_out.write(data, timeout=ms))

    def read(self, size: int, timeout: float | None = None) -> bytes:
        if not self.is_open():
            raise UsbTransportError("PyUsbBulkTransport is not open.")
        ms = max(1, int((self._timeout if timeout is None else float(timeout)) * 1000.0))
        return bytes(self._ep_in.read(size, timeout=ms))

    def transact(self, data: bytes, read_size: int = 512, timeout: float | None = None) -> bytes:
        self.write(data, timeout=timeout)
        return self.read(read_size, timeout=timeout)

    def ioctl(
        self,
        code: int,
        in_data: bytes = b"",
        out_size: int = 512,
        timeout: float | None = None,
    ) -> bytes:
        raise UsbTransportError("IOCTL is not supported by PyUsbBulkTransport.")

    def reset_pipes(self) -> None:
        if self._dev is not None:
            self._dev.reset()


class MockUsbTransport:
    """Scriptable offline ``UsbDirectTransport`` for unit tests and CI."""

    backend_name: str = "mock"

    def __init__(
        self,
        *,
        on_transact: Callable[[bytes], bytes] | None = None,
        on_ioctl: Callable[[int, bytes], bytes] | None = None,
    ) -> None:
        self._open = False
        self.target: str = ""
        self.timeout: float = 2.0
        self.sent_frames: list[bytes] = []
        self.ioctls: list[tuple[int, bytes]] = []
        self.read_queue: deque[bytes] = deque()
        self.on_transact = on_transact
        self.on_ioctl = on_ioctl
        self.inject_timeout: bool = False
        self.inject_error: str = ""

    def open(self, target: str, timeout: float = 2.0) -> None:
        self.target = str(target)
        self.timeout = float(timeout)
        self._open = True

    def close(self) -> None:
        self._open = False

    def is_open(self) -> bool:
        return self._open

    def _check_ready(self) -> None:
        if not self._open:
            raise UsbTransportError("MockUsbTransport is not open.")
        if self.inject_timeout:
            self.inject_timeout = False
            raise UsbTimeoutError("Mock USB timeout.")
        if self.inject_error:
            msg = self.inject_error
            self.inject_error = ""
            raise UsbTransportError(msg)

    def write(self, data: bytes, timeout: float | None = None) -> int:
        self._check_ready()
        self.sent_frames.append(bytes(data))
        return len(data)

    def read(self, size: int, timeout: float | None = None) -> bytes:
        self._check_ready()
        if self.read_queue:
            return self.read_queue.popleft()[:size]
        return b""

    def transact(self, data: bytes, read_size: int = 512, timeout: float | None = None) -> bytes:
        self._check_ready()
        self.sent_frames.append(bytes(data))
        if self.on_transact is not None:
            return self.on_transact(bytes(data))[:read_size]
        if self.read_queue:
            return self.read_queue.popleft()[:read_size]
        return b""

    def ioctl(
        self,
        code: int,
        in_data: bytes = b"",
        out_size: int = 512,
        timeout: float | None = None,
    ) -> bytes:
        self._check_ready()
        self.ioctls.append((int(code), bytes(in_data)))
        if self.on_ioctl is not None:
            return self.on_ioctl(int(code), bytes(in_data))[:out_size]
        return b""

    def reset_pipes(self) -> None:
        self.read_queue.clear()


def create_usb_transport(backend: str = "win32", **kwargs: Any) -> UsbDirectTransport:
    """Instantiate a :class:`UsbDirectTransport` for ``win32``, ``pyusb``, or ``mock``."""
    key = str(backend or "win32").strip().lower()
    if key == "win32":
        return Win32DeviceHandleTransport()
    if key == "pyusb":
        return PyUsbBulkTransport()
    if key == "mock":
        return MockUsbTransport(**kwargs)
    raise ValueError(f"Unknown USB transport backend '{backend}'. Valid: win32, pyusb, mock")
