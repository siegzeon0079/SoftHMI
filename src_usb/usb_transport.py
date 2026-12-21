"""Pluggable USB Direct transport layer for Omron PLC and Accurax G5 drives.

Provides :class:`UsbDirectTransport` with:
- :class:`Win32DeviceHandleTransport` (native Win32 ``CreateFileW`` / overlapped I/O
  coexisting with ``PTUsbDrvS7.sys`` and ``NSX_CUSB.sys``)
- :class:`PyUsbBulkTransport` (optional ``pyusb`` / ``libusb`` bulk endpoints)
- :class:`MockUsbTransport` (scriptable offline CI transport)
"""

from __future__ import annotations

import ipaddress
import logging
import struct
import sys
import threading
import weakref
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

log = logging.getLogger(__name__)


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


def _get_win32_kernel32() -> tuple[Any, Any]:
    """Return ``(kernel32, _Win32Overlapped)`` with explicit 64-bit-safe ctypes signatures."""
    import ctypes
    from ctypes import wintypes

    class _Win32Overlapped(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_size_t),
            ("InternalHigh", ctypes.c_size_t),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", ctypes.c_void_p),
        ]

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
    kernel32.CreateEventW.argtypes = [
        ctypes.c_void_p,
        wintypes.BOOL,
        wintypes.BOOL,
        wintypes.LPCWSTR,
    ]
    kernel32.CreateEventW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CancelIoEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel32.CancelIoEx.restype = wintypes.BOOL
    kernel32.GetOverlappedResult.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.BOOL,
    ]
    kernel32.GetOverlappedResult.restype = wintypes.BOOL
    kernel32.WriteFile.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    kernel32.WriteFile.restype = wintypes.BOOL
    kernel32.ReadFile.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    kernel32.ReadFile.restype = wintypes.BOOL
    kernel32.DeviceIoControl.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    kernel32.DeviceIoControl.restype = wintypes.BOOL
    return kernel32, _Win32Overlapped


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

        GENERIC_READ = 0x80000000
        GENERIC_WRITE = 0x40000000
        FILE_SHARE_READ = 0x00000001
        FILE_SHARE_WRITE = 0x00000002
        OPEN_EXISTING = 3
        FILE_FLAG_OVERLAPPED = 0x40000000
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

        kernel32, _ = _get_win32_kernel32()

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

            kernel32, _ = _get_win32_kernel32()
            kernel32.CloseHandle(ctypes.c_void_p(handle))

    def is_open(self) -> bool:
        return self._handle is not None

    def _wait_overlapped(self, ov: Any, timeout_s: float) -> int:
        import ctypes
        from ctypes import wintypes

        WAIT_OBJECT_0 = 0x00000000
        WAIT_TIMEOUT = 0x00000102
        kernel32, _ = _get_win32_kernel32()
        ms = max(1, int(timeout_s * 1000.0))
        rc = kernel32.WaitForSingleObject(ov.hEvent, ms)
        if rc != WAIT_OBJECT_0:
            kernel32.CancelIoEx(ctypes.c_void_p(self._handle), ctypes.byref(ov))
            drained = wintypes.DWORD(0)
            kernel32.GetOverlappedResult(
                ctypes.c_void_p(self._handle), ctypes.byref(ov), ctypes.byref(drained), True
            )
            if rc == WAIT_TIMEOUT:
                raise UsbTimeoutError(f"USB overlapped I/O timed out after {timeout_s:.2f}s.")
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

        ERROR_IO_PENDING = 997
        kernel32, overlapped_cls = _get_win32_kernel32()
        ev = kernel32.CreateEventW(None, True, False, None)
        if not ev:
            raise UsbTransportError(f"CreateEventW failed (Win32 error {ctypes.get_last_error()}).")
        ov = overlapped_cls(hEvent=ev)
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

        ERROR_IO_PENDING = 997
        kernel32, overlapped_cls = _get_win32_kernel32()
        ev = kernel32.CreateEventW(None, True, False, None)
        if not ev:
            raise UsbTransportError(f"CreateEventW failed (Win32 error {ctypes.get_last_error()}).")
        ov = overlapped_cls(hEvent=ev)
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
        if int(out_size) < 0:
            raise ValueError(f"out_size must be >= 0 (got {out_size}).")
        if not self.is_open():
            raise UsbTransportError("Win32DeviceHandleTransport is not open.")
        import ctypes
        from ctypes import wintypes

        ERROR_IO_PENDING = 997
        kernel32, overlapped_cls = _get_win32_kernel32()
        ev = kernel32.CreateEventW(None, True, False, None)
        if not ev:
            raise UsbTransportError(f"CreateEventW failed (Win32 error {ctypes.get_last_error()}).")
        ov = overlapped_cls(hEvent=ev)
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


def _find_libusb_library(name: str = "libusb-1.0") -> str | None:
    """Locate ``libusb-1.0.dll`` in frozen PyInstaller bundles or standard environments."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            candidates.append(Path(meipass) / "libusb-1.0.dll")
        candidates.append(Path(sys.executable).resolve().parent / "libusb-1.0.dll")
    candidates.append(Path(__file__).resolve().parent.parent / "libusb-1.0.dll")

    for cand in candidates:
        if cand.is_file():
            return str(cand)

    try:
        import libusb_package

        found = libusb_package.find_library(name)
        if found:
            return str(found)
    except Exception as exc:
        log.debug("libusb_package lookup failed for %s: %s", name, exc)

    import ctypes.util

    return ctypes.util.find_library(name)


def _get_libusb_backend() -> Any:
    """Return a ``usb.backend.libusb1`` backend instance using :func:`_find_libusb_library`."""
    try:
        import usb.backend.libusb1 as libusb1

        return libusb1.get_backend(find_library=_find_libusb_library)
    except Exception:
        return None


def _parse_pyusb_target(target: str) -> tuple[int, int, int | None, int | None]:
    """Parse ``VID:PID`` or ``VID:PID@bus:addr`` hex/decimal target for ``PyUsbBulkTransport``."""
    raw = str(target or "").strip()
    bus_val: int | None = None
    addr_val: int | None = None
    vid_pid_part = raw
    if "@" in raw:
        vid_pid_part, loc_part = raw.split("@", 1)
        loc_bits = loc_part.strip().split(":")
        if len(loc_bits) != 2:
            raise UsbDriverNotReadyError(
                f"PyUsbBulkTransport expects 'VID:PID' or 'VID:PID@bus:addr', got {target!r}."
            )
        try:
            bus_val = int(loc_bits[0], 0)
            addr_val = int(loc_bits[1], 0)
        except ValueError as exc:
            raise UsbDriverNotReadyError(f"Invalid bus:addr in target {target!r}: {exc}") from exc

    parts = vid_pid_part.strip().split(":")
    if len(parts) != 2:
        raise UsbDriverNotReadyError(
            f"PyUsbBulkTransport expects 'VID:PID' or 'VID:PID@bus:addr', got {target!r}."
        )
    try:
        vid, pid = int(parts[0], 16), int(parts[1], 16)
    except ValueError as exc:
        raise UsbDriverNotReadyError(f"Invalid hex VID:PID in target {target!r}: {exc}") from exc
    return vid, pid, bus_val, addr_val


_OPEN_PYUSB_LOCK = threading.Lock()
_OPEN_PYUSB_TRANSPORTS: weakref.WeakSet[PyUsbBulkTransport] = weakref.WeakSet()


def close_open_pyusb_transports(vid: int | None = None, pid: int | None = None) -> int:
    """Close any currently open :class:`PyUsbBulkTransport` handles.

    When ``vid``/``pid`` are given, only handles matching that device are closed.
    Returns the number of handles closed.
    """
    with _OPEN_PYUSB_LOCK:
        targets = list(_OPEN_PYUSB_TRANSPORTS)
    closed = 0
    for tr in targets:
        if not tr.is_open():
            continue
        if vid is not None and tr._opened_vid != vid:
            continue
        if pid is not None and tr._opened_pid != pid:
            continue
        try:
            tr.close()
            closed += 1
        except Exception as exc:
            log.debug("PyUsbBulkTransport.close failed during close_open_pyusb_transports: %s", exc)
    return closed


class PyUsbBulkTransport:
    """Optional ``pyusb`` / ``libusb`` bulk transport (when WinUSB is bound)."""

    backend_name: str = "pyusb"

    def __init__(self) -> None:
        self._dev: Any = None
        self._ep_out: Any = None
        self._ep_in: Any = None
        self._timeout: float = 2.0
        self._opened_vid: int | None = None
        self._opened_pid: int | None = None
        with _OPEN_PYUSB_LOCK:
            _OPEN_PYUSB_TRANSPORTS.add(self)

    def open(self, target: str, timeout: float = 2.0) -> None:
        if self.is_open():
            self.close()
        try:
            import usb.core
            import usb.util
        except ImportError as exc:
            raise UsbDriverNotReadyError(f"pyusb is not installed: {exc}") from exc

        vid, pid, bus_val, addr_val = _parse_pyusb_target(target)
        backend = _get_libusb_backend()
        find_kwargs: dict[str, Any] = {"idVendor": vid, "idProduct": pid}
        if bus_val is not None:
            find_kwargs["bus"] = bus_val
        if addr_val is not None:
            find_kwargs["address"] = addr_val
        if backend is not None:
            find_kwargs["backend"] = backend

        dev = usb.core.find(**find_kwargs)
        if dev is None:
            loc = f"@{bus_val}:{addr_val}" if bus_val is not None else ""
            raise UsbDriverNotReadyError(f"USB device 0x{vid:04X}:0x{pid:04X}{loc} not found via libusb.")

        try:
            try:
                dev.set_configuration()
            except NotImplementedError:
                pass
            cfg = dev.get_active_configuration()
            intf = cfg[(0, 0)]
            if hasattr(usb.util, "claim_interface"):
                usb.util.claim_interface(dev, getattr(intf, "bInterfaceNumber", 0))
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
        except UsbTransportError:
            try:
                usb.util.dispose_resources(dev)
            except Exception as dispose_exc:
                log.debug("dispose_resources after UsbTransportError ignored: %s", dispose_exc)
            raise
        except Exception as exc:
            try:
                usb.util.dispose_resources(dev)
            except Exception as dispose_exc:
                log.debug("dispose_resources after open failure ignored: %s", dispose_exc)
            raise UsbDriverNotReadyError(
                f"Failed to open USB device 0x{vid:04X}:0x{pid:04X}: {exc}"
            ) from exc
        self._dev = dev
        self._ep_out = ep_out
        self._ep_in = ep_in
        self._opened_vid = vid
        self._opened_pid = pid
        self._timeout = max(0.05, float(timeout))

    def close(self) -> None:
        if self._dev is not None:
            try:
                import usb.util

                usb.util.dispose_resources(self._dev)
            except Exception as exc:
                log.debug("PyUsbBulkTransport.close dispose_resources ignored: %s", exc)
        self._dev = None
        self._ep_out = None
        self._ep_in = None
        self._opened_vid = None
        self._opened_pid = None

    def is_open(self) -> bool:
        return self._dev is not None and self._ep_out is not None and self._ep_in is not None

    def write(self, data: bytes, timeout: float | None = None) -> int:
        if not self.is_open():
            raise UsbTransportError("PyUsbBulkTransport is not open.")
        ms = max(1, int((self._timeout if timeout is None else float(timeout)) * 1000.0))
        try:
            return int(self._ep_out.write(data, timeout=ms))
        except Exception as exc:
            if "timeout" in type(exc).__name__.lower() or "timed out" in str(exc).lower():
                raise UsbTimeoutError(f"USB bulk write timed out: {exc}") from exc
            raise UsbTransportError(f"USB bulk write failed: {exc}") from exc

    def read(self, size: int, timeout: float | None = None) -> bytes:
        if not self.is_open():
            raise UsbTransportError("PyUsbBulkTransport is not open.")
        ms = max(1, int((self._timeout if timeout is None else float(timeout)) * 1000.0))
        try:
            return bytes(self._ep_in.read(size, timeout=ms))
        except Exception as exc:
            if "timeout" in type(exc).__name__.lower() or "timed out" in str(exc).lower():
                raise UsbTimeoutError(f"USB bulk read timed out: {exc}") from exc
            raise UsbTransportError(f"USB bulk read failed: {exc}") from exc

    def transact(self, data: bytes, read_size: int = 512, timeout: float | None = None) -> bytes:
        self.write(data, timeout=timeout)
        return self.read(read_size, timeout=timeout)

    def control_transfer(
        self,
        bmRequestType: int,
        bRequest: int,
        wValue: int = 0,
        wIndex: int = 0,
        data_or_wLength: bytes | int = 0,
        timeout: float | None = None,
    ) -> bytes | int:
        """Issue a USB control transfer (EP0) on the open device."""
        if self._dev is None:
            raise UsbTransportError("PyUsbBulkTransport is not open.")
        ms = max(1, int((self._timeout if timeout is None else float(timeout)) * 1000.0))
        try:
            res = self._dev.ctrl_transfer(
                bmRequestType,
                bRequest,
                wValue,
                wIndex,
                data_or_wLength,
                timeout=ms,
            )
        except Exception as exc:
            if "timeout" in type(exc).__name__.lower() or "timed out" in str(exc).lower():
                raise UsbTimeoutError(f"USB control transfer timed out: {exc}") from exc
            raise UsbTransportError(f"USB control transfer failed: {exc}") from exc
        if isinstance(data_or_wLength, int):
            return bytes(res)
        return int(res)

    def describe_endpoints(self) -> list[dict[str, Any]]:
        """Return a read-only list of active configuration interfaces and endpoints."""
        if self._dev is None:
            raise UsbTransportError("PyUsbBulkTransport is not open.")
        cfg = self._dev.get_active_configuration()
        endpoints: list[dict[str, Any]] = []
        for intf in cfg:
            intf_num = int(getattr(intf, "bInterfaceNumber", 0))
            alt = int(getattr(intf, "bAlternateSetting", 0))
            cls = int(getattr(intf, "bInterfaceClass", 0))
            for ep in intf:
                addr = int(getattr(ep, "bEndpointAddress", 0))
                endpoints.append(
                    {
                        "interface": intf_num,
                        "alt_setting": alt,
                        "interface_class": cls,
                        "endpoint_address": f"0x{addr:02X}",
                        "direction": "IN" if (addr & 0x80) else "OUT",
                        "attributes": int(getattr(ep, "bmAttributes", 0)),
                        "max_packet_size": int(getattr(ep, "wMaxPacketSize", 0)),
                    }
                )
        return endpoints

    def ioctl(
        self,
        code: int,
        in_data: bytes = b"",
        out_size: int = 512,
        timeout: float | None = None,
    ) -> bytes:
        raise UsbTransportError("IOCTL is not supported by PyUsbBulkTransport.")

    def reset_pipes(self) -> None:
        if self._dev is None:
            return
        for ep in (self._ep_in, self._ep_out):
            if ep is not None:
                self._dev.clear_halt(ep.bEndpointAddress)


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


def make_usb_trace_path(log_dir: Path, *, prefix: str = "usb_trace") -> Path:
    """Return a timestamped UTC log file path for raw USB frame/IOCTL tracing."""
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    return Path(log_dir) / f"{prefix}_{stamp}.log"


class UsbTraceLogger:
    """Thread-safe file & bounded ring logger for raw USB hex frames and Win32 IOCTLs."""

    def __init__(
        self,
        path: Path,
        *,
        on_line: Callable[[str], None] | None = None,
        max_memory_lines: int = 200,
    ) -> None:
        self.path = Path(path)
        self._on_line = on_line
        self._lock = threading.Lock()
        self._lines: deque[str] = deque(maxlen=max(1, int(max_memory_lines)))

    @staticmethod
    def _format_hex(data: bytes) -> str:
        return " ".join(f"{b:02X}" for b in data)

    def record(
        self,
        direction: str,
        backend: str,
        detail: str = "",
        data: bytes = b"",
        *,
        error: str = "",
    ) -> str:
        ts = datetime.now(UTC).isoformat(timespec="milliseconds")
        parts = [ts, direction.upper(), f"backend={backend}"]
        if detail:
            parts.append(detail)
        if data:
            parts.append(f"len={len(data)}")
            parts.append(f"hex=[{self._format_hex(data)}]")
        if error:
            parts.append(f"err={error}")
        line = " | ".join(parts)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
            self._lines.append(line)
        if self._on_line is not None:
            self._on_line(line)
        return line

    def recent_lines(self) -> list[str]:
        with self._lock:
            return list(self._lines)


class TracingUsbTransport:
    """``UsbDirectTransport`` wrapper logging every open/close/TX/RX/IOCTL/error."""

    def __init__(self, inner: UsbDirectTransport, logger: UsbTraceLogger) -> None:
        self.inner = inner
        self.logger = logger
        self.backend_name = getattr(inner, "backend_name", "unknown")

    def open(self, target: str, timeout: float = 2.0) -> None:
        try:
            self.inner.open(target, timeout=timeout)
            self.logger.record("OPEN", self.backend_name, f"target={target} timeout={timeout:.2f}s")
        except Exception as exc:
            self.logger.record("ERR", self.backend_name, f"open target={target}", error=str(exc))
            raise

    def close(self) -> None:
        was_open = self.inner.is_open()
        try:
            self.inner.close()
        finally:
            if was_open:
                self.logger.record("CLOSE", self.backend_name)

    def is_open(self) -> bool:
        return self.inner.is_open()

    def write(self, data: bytes, timeout: float | None = None) -> int:
        payload = bytes(data)
        self.logger.record("TX", self.backend_name, "write", payload)
        try:
            return self.inner.write(payload, timeout=timeout)
        except Exception as exc:
            self.logger.record("ERR", self.backend_name, "write", error=str(exc))
            raise

    def read(self, size: int, timeout: float | None = None) -> bytes:
        try:
            rep = self.inner.read(size, timeout=timeout)
            self.logger.record("RX", self.backend_name, f"read_req={size}", rep)
            return rep
        except Exception as exc:
            self.logger.record("ERR", self.backend_name, f"read_req={size}", error=str(exc))
            raise

    def transact(self, data: bytes, read_size: int = 512, timeout: float | None = None) -> bytes:
        payload = bytes(data)
        self.logger.record("TX", self.backend_name, f"transact read_size={read_size}", payload)
        try:
            rep = self.inner.transact(payload, read_size=read_size, timeout=timeout)
            self.logger.record("RX", self.backend_name, "transact_reply", rep)
            return rep
        except Exception as exc:
            self.logger.record("ERR", self.backend_name, "transact", error=str(exc))
            raise

    def ioctl(
        self,
        code: int,
        in_data: bytes = b"",
        out_size: int = 512,
        timeout: float | None = None,
    ) -> bytes:
        in_bytes = bytes(in_data)
        self.logger.record("IOCTL_TX", self.backend_name, f"code=0x{int(code):08X} out_size={out_size}", in_bytes)
        try:
            out = self.inner.ioctl(code, in_bytes, out_size=out_size, timeout=timeout)
            self.logger.record("IOCTL_RX", self.backend_name, f"code=0x{int(code):08X}", out)
            return out
        except Exception as exc:
            self.logger.record("ERR", self.backend_name, f"ioctl code=0x{int(code):08X}", error=str(exc))
            raise

    def reset_pipes(self) -> None:
        self.logger.record("RESET", self.backend_name, "reset_pipes")
        self.inner.reset_pipes()


PYUSB_DRIVER_SERVICES = frozenset({"WINUSB", "LIBUSBK", "LIBUSB0"})


def resolve_usb_backend_and_target(
    device: Any,
    requested_backend: str = "auto",
) -> tuple[str, str]:
    """Return ``(backend, target)`` for a discovered ``OmronUsbDevice``.

    Devices bound to ``WINUSB``, ``LIBUSBK``, or ``LIBUSB0`` automatically route
    to ``pyusb`` with ``VID:PID`` targeting instead of ``CreateFileW`` (``win32``).
    """
    svc = str(getattr(device, "driver_service", "") or "").strip().upper()
    req = str(requested_backend or "auto").strip().lower()
    if req in ("", "auto"):
        backend = "pyusb" if svc in PYUSB_DRIVER_SERVICES else "win32"
    elif req == "win32" and svc in PYUSB_DRIVER_SERVICES:
        backend = "pyusb"
    else:
        backend = req

    if backend == "pyusb":
        target = f"{int(device.vid):04X}:{int(device.pid):04X}"
    else:
        if_path = str(getattr(device, "interface_path", "") or "").strip()
        if not if_path:
            raise UsbDriverNotReadyError(
                f"No Win32 device interface path resolved for VID_0x{int(device.vid):04X} "
                f"PID_0x{int(device.pid):04X} (driver '{svc or 'unknown'}'). "
                "Bind WinUSB and use the pyusb backend instead (see docs/WINUSB_SETUP.md)."
            )
        target = if_path
    return backend, target


def unwrap_usb_transport(transport: UsbDirectTransport) -> UsbDirectTransport:
    """Return the innermost wrapped transport (handles ``TracingUsbTransport``)."""
    cur: Any = transport
    while isinstance(cur, TracingUsbTransport):
        cur = cur.inner
    return cur


def create_usb_transport(
    backend: str = "win32",
    *,
    trace_logger: UsbTraceLogger | None = None,
    **kwargs: Any,
) -> UsbDirectTransport:
    """Instantiate a :class:`UsbDirectTransport` for ``win32``, ``pyusb``, or ``mock``."""
    key = str(backend or "win32").strip().lower()
    if key == "win32":
        tr: UsbDirectTransport = Win32DeviceHandleTransport()
    elif key == "pyusb":
        tr = PyUsbBulkTransport()
    elif key == "mock":
        tr = MockUsbTransport(**kwargs)
    else:
        raise ValueError(f"Unknown USB transport backend '{backend}'. Valid: win32, pyusb, mock")
    if trace_logger is not None:
        return TracingUsbTransport(tr, trace_logger)
    return tr


def _g5_checksum(payload: bytes) -> int:
    return (-sum(payload)) & 0xFF


def _pack_g5_reply(node: int, mode: int, cmd: int, data: bytes = b"") -> bytes:
    body = bytes((len(data) & 0xFF, node & 0xFF, mode & 0xFF, cmd & 0xFF)) + data
    return body + bytes((_g5_checksum(body),))


def _to_bcd(val: int) -> int:
    v = int(val) % 100
    return ((v // 10) << 4) | (v % 10)


class MockUsbBench:
    """Thread-safe offline classroom bench simulating NJ301 (NSX_CUSB) + G5 (PTUsbDrvS7)."""

    @staticmethod
    def _default_g5_params() -> dict[tuple[int, int], int]:
        return {
            (0x3000, 0): 1,
            (0x3001, 0): 0,
            (0x3002, 0): 2,
            (0x3003, 0): 12,
            (0x3004, 0): 250,
            (0x3013, 0): 300,
            (0x3014, 0): 0,
            (0x3100, 0): 480,
            (0x3101, 0): 270,
            (0x3102, 0): 180,
            (0x3110, 0): 50,
            (0x3312, 0): 0,
            (0x3504, 0): 0,
            (0x3400, 0): 0x94,
            (0x3401, 0): 0x81,
            (0x3402, 0): 0x82,
            (0x3403, 0): 0x22,
            (0x3404, 0): 0x28,
            (0x3405, 0): 0x21,
            (0x3406, 0): 0x20,
            (0x3407, 0): 0x2E,
            (0x3410, 0): 0x03,
            (0x4000, 0): 0x0204,  # CMDRDY | ZSP
            (0x6065, 0): 100_000,
            (0x60E0, 0): 1000,
            (0x60E1, 0): 1000,
            (0x60FD, 0): (1 << 27) | (1 << 28),  # SF1 | SF2 healthy CN8 STO
        }

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.statusword: int = 0x0250  # CiA 402 Switch-On Disabled (Servo OFF)
        self.active_alarm: int = 0
        self.alarm_history: tuple[int, ...] = (0xF727, 0xF016)
        self.bench_jog_state: tuple[int, int, int] = (0, 0, 0)
        self.plc_ip_address: str = "192.168.250.1"
        self.plc_subnet_mask: str = "255.255.255.0"
        self.plc_gateway: str = "0.0.0.0"
        self.g5_params: dict[tuple[int, int], int] = self._default_g5_params()

    def devices(self) -> list[Any]:
        """Return synthetic ready-state Accurax G5 and NJ301-1100 USB device records."""
        from usb_discovery import build_omron_device_from_record

        devs: list[Any] = []
        g5 = build_omron_device_from_record(
            r"USB\VID_0590&PID_0085\MOCK_G5_01",
            friendly_name="OMRON Servo (Mock Bench)",
            driver_service="PTUDS7",
            driver_version="1.6.0-mock",
            problem_code=0,
            interface_path="mock://usb/g5_kn02h",
        )
        plc = build_omron_device_from_record(
            r"USB\VID_0590&PID_005B\MOCK_PLC_01",
            friendly_name="OMRON SYSMAC NJ301-1100 (Mock Bench)",
            driver_service="NSX_CUSB",
            driver_version="1.6.0-mock",
            problem_code=0,
            interface_path="mock://usb/nj301_plc",
        )
        for item in (g5, plc):
            if item is not None:
                devs.append(item)
        return devs

    def _handle_g5(self, req: bytes) -> bytes:
        if len(req) < 5:
            raise UsbTransportError("Truncated mock G5 USB frame.")
        data_len = req[0]
        frame = req[: 5 + data_len]
        if len(frame) < 5 + data_len or _g5_checksum(frame[:-1]) != frame[-1]:
            raise UsbTransportError("Mock G5 USB frame checksum mismatch.")
        node, mode, cmd, data = frame[1], frame[2], frame[3], frame[4:-1]

        with self._lock:
            if cmd == 0x01:  # G5_USB_CMD_DRIVE_INFO
                payload = (
                    struct.pack(
                        "<IIIHH",
                        0x00000006,
                        0x00020001,
                        0x20260001,
                        self.statusword,
                        self.active_alarm,
                    )
                    + b"V2.10\x00"
                )
                return _pack_g5_reply(node, mode, cmd, payload)
            if cmd == 0x10:  # G5_USB_CMD_READ_PARAM
                idx, sub = struct.unpack_from("<HB", data, 0)
                val = self.g5_params.get((idx, sub), 0)
                return _pack_g5_reply(node, mode, cmd, struct.pack("<i", int(val)))
            if cmd == 0x11:  # G5_USB_CMD_WRITE_PARAM
                idx, sub, raw_u32 = struct.unpack_from("<HBI", data, 0)
                if (idx, sub) == (0x1011, 1) and raw_u32 == 0x64616F6C:
                    self.g5_params = self._default_g5_params()
                elif idx not in (0x1010, 0x1011, 0x4100):
                    signed_val = struct.unpack("<i", struct.pack("<I", raw_u32))[0]
                    self.g5_params[(idx, sub)] = int(signed_val)
                return _pack_g5_reply(node, mode, cmd, b"\x00")
            if cmd == 0x20:  # G5_USB_CMD_ALARM_HISTORY
                payload = bytes((len(self.alarm_history),)) + b"".join(
                    struct.pack("<H", code) for code in self.alarm_history
                )
                return _pack_g5_reply(node, mode, cmd, payload)
            if cmd == 0x30:  # G5_USB_CMD_BENCH_JOG
                direction, speed_rpm, torque_tenths = struct.unpack_from("<bHH", data, 0)
                self.bench_jog_state = (int(direction), int(speed_rpm), int(torque_tenths))
                return _pack_g5_reply(node, mode, cmd, b"\x00")
        raise UsbTransportError(f"Unsupported mock G5 USB command 0x{cmd:02X}.")

    def _handle_plc(self, req: bytes) -> bytes:
        if len(req) < 12:
            raise UsbTransportError("Truncated mock FINS/USB request.")
        _icf, _rsv, _gct, dna, da1, da2, sna, sa1, sa2, sid = struct.unpack_from(
            "BBBBBBBBBB", req, 0
        )
        mrc, src = req[10], req[11]
        rep_hdr = struct.pack("BBBBBBBBBB", 0xC0, 0x00, 0x02, sna, sa1, sa2, dna, da1, da2, sid)
        if (mrc, src) == (0x06, 0x01):
            return rep_hdr + bytes((mrc, src, 0, 0)) + struct.pack(">BBHHBBH", 0x01, 0x04, 0, 0, 0, 0, 0)
        if (mrc, src) == (0x07, 0x01):
            now = datetime.now()
            clk = bytes(
                (
                    _to_bcd(now.year % 100),
                    _to_bcd(now.month),
                    _to_bcd(now.day),
                    _to_bcd(now.hour),
                    _to_bcd(now.minute),
                    _to_bcd(now.second),
                    _to_bcd((now.weekday() + 1) % 7),
                )
            )
            return rep_hdr + bytes((mrc, src, 0, 0)) + clk
        if (mrc, src) == (0x21, 0x02):
            return rep_hdr + bytes((mrc, src, 0, 0)) + struct.pack(">HHH", 0, 0, 0)
        if (mrc, src) == (0x01, 0x01):
            _area, addr, _bit, count = struct.unpack_from(">BHBH", req, 12)
            words = b"".join(
                struct.pack(">H", ((addr + i) * 10 + 100) & 0xFFFF) for i in range(count)
            )
            return rep_hdr + bytes((mrc, src, 0, 0)) + words
        if (mrc, src) == (0x05, 0x02):
            ip_bytes = (
                ipaddress.IPv4Address(self.plc_ip_address).packed
                + ipaddress.IPv4Address(self.plc_subnet_mask).packed
                + ipaddress.IPv4Address(self.plc_gateway).packed
            )
            return rep_hdr + bytes((mrc, src, 0, 0)) + ip_bytes
        return rep_hdr + bytes((mrc, src, 0x04, 0x01))

    def create_transport(self, backend: str = "mock") -> MockUsbTransport:
        """Create a :class:`MockUsbTransport` bound to this synthetic bench state."""
        del backend
        tr = MockUsbTransport()

        def _dispatch(req: bytes) -> bytes:
            target = tr.target.lower()
            if "plc" in target or "005b" in target:
                return self._handle_plc(req)
            return self._handle_g5(req)

        tr.on_transact = _dispatch
        return tr


def create_mock_usb_bench() -> MockUsbBench:
    """Instantiate an offline :class:`MockUsbBench` for classroom USB practice."""
    return MockUsbBench()
