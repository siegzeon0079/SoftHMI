"""One-click WinUSB driver binder & revert helper using ``wdi-simple.exe`` (libwdi).

Keeps SoftHMI non-elevated by launching a single elevated ``ShellExecuteExW("runas")``
call only when the user explicitly requests binding Microsoft's inbox ``WinUSB.sys``
driver (e.g., under Windows 11 Core Isolation / HVCI Code 39 / 52) or reverting
back to the vendor Omron driver via ``pnputil``.

Safety invariants:
- Strictly allowlists ``VID = 0x0590`` and ``PID in {0x0085, 0x005B, 0x004E}``.
  ``0x0088`` (NJ/NX USB CDC ``usbser.sys``) is intentionally excluded.
- Verifies the pinned SHA-256 hash of ``wdi-simple.exe`` before launching it.
- Closes any open :class:`PyUsbBulkTransport` handles for the target device first.
- Treats UAC cancellation (``ERROR_CANCELLED = 1223``) cleanly without errors.
- Logs actions and exit codes to ``%LOCALAPPDATA%\\SoftHMI\\winusb_install.log``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Callable

from usb_discovery import (
    OMRON_VID,
    PID_G5_SERVO,
    PID_NS_HMI,
    PID_SYSMAC_PLC,
    OmronUsbDevice,
)
from usb_transport import close_open_pyusb_transports

WINUSB_ALLOWED_PIDS: frozenset[int] = frozenset(
    {
        PID_G5_SERVO,    # 0x0085 — Accurax G5 Servo (CN7 USB)
        PID_SYSMAC_PLC,  # 0x005B — SYSMAC PLC Device
        PID_NS_HMI,      # 0x004E — NS Device
    }
)

ERROR_CANCELLED = 1223
WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102
SEE_MASK_NOCLOSEPROCESS = 0x00000040
SW_HIDE = 0

# Official libwdi release binary SHA-256 pin (update via scripts/fetch_libwdi.py --print-sha256
# when fetching/updating third_party/libwdi/wdi-simple.exe).
WDI_SIMPLE_VERSION = "1.5.1"
WDI_SIMPLE_SHA256 = ""

_INSTANCE_ID_RE = re.compile(
    r"^USB\\VID_0590&PID_(0085|005B|004E)\\[A-Za-z0-9&_.\-]+$",
    re.IGNORECASE,
)
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9 ._()\-]+")

ElevatedRunner = Callable[[str, list[str], float], tuple[int, bool, bool]]
"""Signature: ``(executable, args, timeout_s) -> (exit_code, cancelled, timed_out)``."""


class WinUsbAllowlistError(ValueError):
    """Raised when a device fails the strict Omron WinUSB VID/PID/instance allowlist."""


class WinUsbIntegrityError(RuntimeError):
    """Raised when ``wdi-simple.exe`` fails pinned SHA-256 verification."""


class WinUsbInstallerNotFoundError(FileNotFoundError):
    """Raised when ``wdi-simple.exe`` is not present locally or in the frozen bundle."""


@dataclass(frozen=True)
class WinUsbInstallResult:
    """Outcome of a WinUSB bind or driver revert operation."""

    ok: bool
    action: str
    exit_code: int
    cancelled: bool
    timed_out: bool
    log_path: Path
    message: str


def default_winusb_log_path() -> Path:
    """Return ``%LOCALAPPDATA%\\SoftHMI\\winusb_install.log`` (with POSIX fallback)."""
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        return Path(local_app) / "SoftHMI" / "winusb_install.log"
    if sys.platform == "win32":
        return Path.home() / "AppData" / "Local" / "SoftHMI" / "winusb_install.log"
    return Path.home() / ".local" / "share" / "SoftHMI" / "winusb_install.log"


def _append_log(log_path: Path, text: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] {text.rstrip()}\n")
    except OSError:
        pass


def is_allowed_omron_device(dev: OmronUsbDevice) -> bool:
    """Return True if ``dev`` matches ``VID = 0x0590`` and allowlisted PIDs."""
    return int(dev.vid) == OMRON_VID and int(dev.pid) in WINUSB_ALLOWED_PIDS


def validate_allowlist(dev: OmronUsbDevice) -> None:
    """Validate strict Omron VID/PID allowlist; raise :class:`WinUsbAllowlistError` otherwise."""
    vid = int(dev.vid)
    pid = int(dev.pid)
    if vid != OMRON_VID or pid not in WINUSB_ALLOWED_PIDS:
        allowed_txt = ", ".join(f"0x{p:04X}" for p in sorted(WINUSB_ALLOWED_PIDS))
        raise WinUsbAllowlistError(
            f"Refusing WinUSB operation for VID=0x{vid:04X} PID=0x{pid:04X}. "
            f"Only Omron VID=0x{OMRON_VID:04X} with PID in {{{allowed_txt}}} is permitted "
            "(CDC usbser PID 0x0088 is excluded)."
        )


def validate_instance_id(instance_id: str) -> str:
    """Validate a Windows PnP instance ID against the strict Omron allowlist regex."""
    cleaned = str(instance_id or "").strip()
    if not _INSTANCE_ID_RE.match(cleaned):
        raise WinUsbAllowlistError(
            f"Refusing pnputil operation for unexpected instance ID: {cleaned!r}."
        )
    return cleaned


def needs_winusb(dev: OmronUsbDevice) -> bool:
    """Return True when an allowlisted Omron device should be offered WinUSB binding."""
    if not is_allowed_omron_device(dev):
        return False
    svc_upper = str(dev.driver_service or "").strip().upper()
    if svc_upper in ("WINUSB", "LIBUSBK", "LIBUSB0"):
        return False
    if int(dev.problem_code) in (39, 52):
        return True
    if int(dev.problem_code) != 0:
        return True
    return not svc_upper


def is_hvci_blocked(dev: OmronUsbDevice) -> bool:
    """Return True when an allowlisted device is blocked by Code 39 or Code 52."""
    return needs_winusb(dev) and int(dev.problem_code) in (39, 52)


def can_revert_driver(dev: OmronUsbDevice) -> bool:
    """Return True when an allowlisted device is currently bound to ``WinUSB``."""
    if not is_allowed_omron_device(dev):
        return False
    return str(dev.driver_service or "").strip().upper() == "WINUSB"


def _sanitize_device_name(name: str, pid: int) -> str:
    cleaned = _SAFE_NAME_RE.sub("", str(name or "")).strip()
    if not cleaned:
        return f"OMRON USB Device (PID_{pid:04X})"
    return cleaned[:64]


def find_wdi_simple() -> Path | None:
    """Locate ``wdi-simple.exe`` in frozen PyInstaller bundle, app dir, or repo checkout."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        mp = Path(meipass)
        candidates.append(mp / "third_party" / "libwdi" / "wdi-simple.exe")
        candidates.append(mp / "wdi-simple.exe")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "third_party" / "libwdi" / "wdi-simple.exe")
        candidates.append(exe_dir / "wdi-simple.exe")
    repo_root = Path(__file__).resolve().parent.parent
    candidates.append(repo_root / "third_party" / "libwdi" / "wdi-simple.exe")
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def compute_file_sha256(path: Path) -> str:
    """Compute lowercase hex SHA-256 digest of ``path``."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def verify_wdi_sha256(exe_path: Path, expected_sha256: str | None = None) -> str:
    """Verify ``exe_path`` against the pinned SHA-256 digest before execution."""
    if not exe_path.is_file():
        raise WinUsbInstallerNotFoundError(
            f"wdi-simple.exe not found at {exe_path}. Run scripts/fetch_libwdi.py first."
        )
    pin = (WDI_SIMPLE_SHA256 if expected_sha256 is None else str(expected_sha256)).strip().lower()
    if not pin or len(pin) != 64 or not re.fullmatch(r"[0-9a-f]{64}", pin):
        raise WinUsbIntegrityError(
            "Pinned SHA-256 for wdi-simple.exe is missing or invalid. "
            "Verify the downloaded binary and pin WDI_SIMPLE_SHA256 before launching."
        )
    actual = compute_file_sha256(exe_path)
    if actual != pin:
        raise WinUsbIntegrityError(
            f"SHA-256 mismatch for {exe_path.name}: expected {pin}, got {actual}."
        )
    return actual


def _run_elevated_win32(executable: str, args: list[str], timeout_s: float = 120.0) -> tuple[int, bool, bool]:
    """Launch ``executable`` elevated via ``ShellExecuteExW("runas")`` and wait."""
    if sys.platform != "win32":
        return 1, False, False

    import ctypes
    from ctypes import wintypes

    class _ShellExecuteInfoW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", wintypes.ULONG),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIconOrMonitor", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfoW)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    sei = _ShellExecuteInfoW()
    sei.cbSize = ctypes.sizeof(_ShellExecuteInfoW)
    sei.fMask = SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "runas"
    sei.lpFile = str(executable)
    sei.lpParameters = subprocess.list2cmdline(args)
    sei.nShow = SW_HIDE

    ctypes.set_last_error(0)
    ok = shell32.ShellExecuteExW(ctypes.byref(sei))
    if not ok:
        err = ctypes.get_last_error()
        if err == ERROR_CANCELLED:
            return ERROR_CANCELLED, True, False
        return int(err or 1), False, False

    hproc = sei.hProcess
    if not hproc:
        return 0, False, False

    try:
        timeout_ms = max(1000, int(float(timeout_s) * 1000.0))
        wait_rc = kernel32.WaitForSingleObject(hproc, timeout_ms)
        if wait_rc == WAIT_TIMEOUT:
            kernel32.TerminateProcess(hproc, 1)
            kernel32.WaitForSingleObject(hproc, 2000)
            return WAIT_TIMEOUT, False, True
        if wait_rc != WAIT_OBJECT_0:
            return int(wait_rc), False, False
        exit_code = wintypes.DWORD(1)
        if not kernel32.GetExitCodeProcess(hproc, ctypes.byref(exit_code)):
            return int(ctypes.get_last_error() or 1), False, False
        return int(exit_code.value), False, False
    finally:
        kernel32.CloseHandle(hproc)


def bind_winusb(
    dev: OmronUsbDevice,
    *,
    wdi_path: Path | None = None,
    expected_sha256: str | None = None,
    log_path: Path | None = None,
    timeout_s: float = 120.0,
    runner: ElevatedRunner = _run_elevated_win32,
    close_handles_cb: Callable[[], int] | None = None,
) -> WinUsbInstallResult:
    """Bind Microsoft inbox ``WinUSB.sys`` to an allowlisted Omron USB device."""
    validate_allowlist(dev)
    resolved_log = log_path or default_winusb_log_path()
    exe = wdi_path if wdi_path is not None else find_wdi_simple()
    if exe is None:
        msg = (
            "wdi-simple.exe not found. Run scripts/fetch_libwdi.py or bind WinUSB manually "
            "via Zadig (see docs/WINUSB_SETUP.md)."
        )
        _append_log(resolved_log, f"ERROR bind_winusb: {msg}")
        raise WinUsbInstallerNotFoundError(msg)

    sha = verify_wdi_sha256(exe, expected_sha256=expected_sha256)
    closed_count = (
        close_handles_cb()
        if close_handles_cb is not None
        else close_open_pyusb_transports(vid=dev.vid, pid=dev.pid)
    )
    safe_name = _sanitize_device_name(dev.friendly_name, dev.pid)

    with tempfile.TemporaryDirectory(prefix="softhmi_winusb_") as tmp_dir:
        args = [
            "-v",
            f"0x{int(dev.vid):04X}",
            "-p",
            f"0x{int(dev.pid):04X}",
            "-t",
            "0",  # WDI_WINUSB
            "-n",
            safe_name,
            "-d",
            tmp_dir,
            "-l",
            "0",
        ]
        _append_log(
            resolved_log,
            f"START bind_winusb VID=0x{dev.vid:04X} PID=0x{dev.pid:04X} "
            f"sha256={sha[:12]} closed_handles={closed_count} exe={exe} args={args}",
        )
        exit_code, cancelled, timed_out = runner(str(exe), args, float(timeout_s))

    if cancelled:
        msg = "UAC elevation was cancelled by user."
        _append_log(resolved_log, f"CANCELLED bind_winusb (code={exit_code}): {msg}")
        return WinUsbInstallResult(
            ok=False,
            action="bind_winusb",
            exit_code=ERROR_CANCELLED,
            cancelled=True,
            timed_out=False,
            log_path=resolved_log,
            message=msg,
        )
    if timed_out:
        msg = f"wdi-simple.exe timed out after {timeout_s:.0f}s."
        _append_log(resolved_log, f"TIMEOUT bind_winusb: {msg}")
        return WinUsbInstallResult(
            ok=False,
            action="bind_winusb",
            exit_code=int(exit_code),
            cancelled=False,
            timed_out=True,
            log_path=resolved_log,
            message=msg,
        )
    if exit_code != 0:
        msg = f"wdi-simple.exe failed with exit code {exit_code}. See {resolved_log}."
        _append_log(resolved_log, f"FAILED bind_winusb (exit={exit_code})")
        return WinUsbInstallResult(
            ok=False,
            action="bind_winusb",
            exit_code=int(exit_code),
            cancelled=False,
            timed_out=False,
            log_path=resolved_log,
            message=msg,
        )

    msg = f"WinUSB bound successfully for 0x{dev.vid:04X}:0x{dev.pid:04X}."
    _append_log(resolved_log, f"SUCCESS bind_winusb: {msg}")
    return WinUsbInstallResult(
        ok=True,
        action="bind_winusb",
        exit_code=0,
        cancelled=False,
        timed_out=False,
        log_path=resolved_log,
        message=msg,
    )


def revert_driver(
    dev: OmronUsbDevice,
    *,
    log_path: Path | None = None,
    timeout_s: float = 60.0,
    runner: ElevatedRunner = _run_elevated_win32,
    close_handles_cb: Callable[[], int] | None = None,
) -> WinUsbInstallResult:
    """Remove WinUSB binding via elevated ``pnputil /remove-device`` and rescan hardware."""
    validate_allowlist(dev)
    instance_id = validate_instance_id(dev.instance_id)
    resolved_log = log_path or default_winusb_log_path()
    closed_count = (
        close_handles_cb()
        if close_handles_cb is not None
        else close_open_pyusb_transports(vid=dev.vid, pid=dev.pid)
    )

    remove_args = ["/remove-device", instance_id]
    _append_log(
        resolved_log,
        f"START revert_driver instance={instance_id} closed_handles={closed_count} args={remove_args}",
    )
    rc, cancelled, timed_out = runner("pnputil.exe", remove_args, float(timeout_s))
    if cancelled:
        msg = "UAC elevation was cancelled by user."
        _append_log(resolved_log, f"CANCELLED revert_driver (code={rc}): {msg}")
        return WinUsbInstallResult(
            ok=False,
            action="revert_driver",
            exit_code=ERROR_CANCELLED,
            cancelled=True,
            timed_out=False,
            log_path=resolved_log,
            message=msg,
        )
    if timed_out:
        msg = f"pnputil /remove-device timed out after {timeout_s:.0f}s."
        _append_log(resolved_log, f"TIMEOUT revert_driver: {msg}")
        return WinUsbInstallResult(
            ok=False,
            action="revert_driver",
            exit_code=int(rc),
            cancelled=False,
            timed_out=True,
            log_path=resolved_log,
            message=msg,
        )
    if rc != 0:
        msg = f"pnputil /remove-device failed with exit code {rc}. See {resolved_log}."
        _append_log(resolved_log, f"FAILED revert_driver /remove-device (exit={rc})")
        return WinUsbInstallResult(
            ok=False,
            action="revert_driver",
            exit_code=int(rc),
            cancelled=False,
            timed_out=False,
            log_path=resolved_log,
            message=msg,
        )

    scan_args = ["/scan-devices"]
    _append_log(resolved_log, f"RUN revert_driver args={scan_args}")
    scan_rc, scan_cancelled, scan_timed_out = runner("pnputil.exe", scan_args, float(timeout_s))
    if scan_cancelled:
        msg = "Device removed, but UAC elevation for pnputil /scan-devices was cancelled."
        _append_log(resolved_log, f"CANCELLED revert_driver /scan-devices (code={scan_rc})")
        return WinUsbInstallResult(
            ok=False,
            action="revert_driver",
            exit_code=ERROR_CANCELLED,
            cancelled=True,
            timed_out=False,
            log_path=resolved_log,
            message=msg,
        )
    if scan_timed_out:
        msg = f"Device removed, but pnputil /scan-devices timed out after {timeout_s:.0f}s."
        _append_log(resolved_log, f"TIMEOUT revert_driver /scan-devices: {msg}")
        return WinUsbInstallResult(
            ok=False,
            action="revert_driver",
            exit_code=int(scan_rc),
            cancelled=False,
            timed_out=True,
            log_path=resolved_log,
            message=msg,
        )
    if scan_rc != 0:
        msg = f"Device removed, but pnputil /scan-devices failed with exit code {scan_rc}. See {resolved_log}."
        _append_log(resolved_log, f"FAILED revert_driver /scan-devices (exit={scan_rc})")
        return WinUsbInstallResult(
            ok=False,
            action="revert_driver",
            exit_code=int(scan_rc),
            cancelled=False,
            timed_out=False,
            log_path=resolved_log,
            message=msg,
        )

    msg = f"Reverted driver for 0x{dev.vid:04X}:0x{dev.pid:04X} and rescanned devices."
    _append_log(resolved_log, f"SUCCESS revert_driver: {msg}")
    return WinUsbInstallResult(
        ok=True,
        action="revert_driver",
        exit_code=0,
        cancelled=False,
        timed_out=False,
        log_path=resolved_log,
        message=msg,
    )
