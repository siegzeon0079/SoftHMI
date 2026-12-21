"""Windows SetupAPI / CfgMgr32 Omron USB device discovery & driver health inspector.

Detects connected Omron ``VID_0590`` USB devices (Accurax G5 ``PID_0085``,
SYSMAC PLC ``PID_005B``, NS HMI ``PID_004E``, or unknown NJ301 PIDs) using
pure-Python ``ctypes`` without requiring third-party packages or bundling
proprietary kernel drivers.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from typing import Any

OMRON_VID = 0x0590
PID_G5_SERVO = 0x0085
PID_SYSMAC_PLC = 0x005B
PID_NJ_PLC_CDC = 0x0088
PID_NS_HMI = 0x004E

G5_CLASS_GUID_STR = "{1EB03B55-83D1-43ff-952B-8997FD50E0C1}"

KNOWN_OMRON_PIDS: dict[int, tuple[str, str, str]] = {
    PID_G5_SERVO: ("g5_servo", "OMRON Accurax G5 Servo (CN7 USB)", "PTUDS7"),
    PID_SYSMAC_PLC: ("sysmac_plc", "OMRON SYSMAC PLC Device", "NSX_CUSB"),
    PID_NJ_PLC_CDC: ("sysmac_plc", "OMRON NJ/NX-Series PLC (USB CDC)", "usbser"),
    PID_NS_HMI: ("ns_hmi", "OMRON NS Device", "NSX_CUSB"),
}

_VID_PID_RE = re.compile(r"VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})")
_COM_PORT_RE = re.compile(r"\((COM\d+)\)", re.IGNORECASE)


@dataclass(frozen=True)
class OmronUsbDevice:
    """Discovered Omron USB device and Windows driver health status."""

    vid: int
    pid: int
    device_kind: str
    friendly_name: str
    instance_id: str
    driver_service: str
    driver_version: str
    problem_code: int
    interface_path: str
    ready: bool
    health_note: str


def parse_vid_pid(instance_id: str) -> tuple[int, int] | None:
    """Extract ``(vid, pid)`` from a Windows PnP device instance ID."""
    m = _VID_PID_RE.search(str(instance_id or ""))
    if not m:
        return None
    return int(m.group(1), 16), int(m.group(2), 16)


def evaluate_driver_health(
    pid: int,
    driver_service: str,
    problem_code: int,
    interface_path: str = "",
) -> tuple[bool, str]:
    """Evaluate whether a discovered Omron USB device has a usable driver."""
    svc = str(driver_service or "").strip()
    svc_upper = svc.upper()
    if problem_code in (39, 52):
        return (
            False,
            f"PnP problem code {problem_code}: legacy driver blocked by Windows Core Isolation (HVCI) "
            "or signature policy. Bind WinUSB via Zadig (see docs/WINUSB_SETUP.md) instead of "
            "reinstalling legacy Omron .sys drivers.",
        )

    if problem_code != 0:
        hint = (
            "Omron CX-Drive G5 USB driver"
            if pid == PID_G5_SERVO
            else "Omron Sysmac Studio / NS PLC USB driver"
        )
        return False, f"PnP problem code {problem_code} (reinstall {hint})."

    if not svc:
        hint = (
            "Omron CX-Drive G5 USB driver"
            if pid == PID_G5_SERVO
            else "Omron Sysmac Studio / NS PLC USB driver"
        )
        return False, f"No driver bound (install {hint} or bind WinUSB)."

    if svc_upper in ("WINUSB", "LIBUSBK", "LIBUSB0"):
        return True, f"Ready via {svc} bulk interface."

    expected = KNOWN_OMRON_PIDS.get(pid, ("", "", ""))[2]
    if expected and svc_upper == expected.upper():
        suffix = f" ({interface_path})" if interface_path else ""
        return True, f"Ready via Omron {svc} driver{suffix}."

    if pid not in KNOWN_OMRON_PIDS and svc:
        return True, f"Detected Omron USB device with driver '{svc}'."

    return True, f"Driver '{svc}' active."


def build_omron_device_from_record(
    instance_id: str,
    friendly_name: str = "",
    driver_service: str = "",
    driver_version: str = "",
    problem_code: int = 0,
    interface_path: str = "",
) -> OmronUsbDevice | None:
    """Build an :class:`OmronUsbDevice` if ``instance_id`` belongs to Omron ``VID_0590``."""
    parsed = parse_vid_pid(instance_id)
    if parsed is None:
        return None
    vid, pid = parsed
    if vid != OMRON_VID:
        return None

    if pid in KNOWN_OMRON_PIDS:
        kind, default_name, _ = KNOWN_OMRON_PIDS[pid]
    else:
        kind, default_name = "omron_usb_unknown", f"OMRON USB Device (PID_0x{pid:04X})"

    resolved_if_path = str(interface_path or "").strip()
    if not resolved_if_path and str(driver_service or "").strip().lower() == "usbser":
        com_m = _COM_PORT_RE.search(str(friendly_name or ""))
        if com_m:
            resolved_if_path = rf"\\.\{com_m.group(1).upper()}"

    ready, note = evaluate_driver_health(pid, driver_service, problem_code, resolved_if_path)
    return OmronUsbDevice(
        vid=vid,
        pid=pid,
        device_kind=kind,
        friendly_name=str(friendly_name or "").strip() or default_name,
        instance_id=str(instance_id).strip(),
        driver_service=str(driver_service or "").strip(),
        driver_version=str(driver_version or "").strip(),
        problem_code=int(problem_code),
        interface_path=resolved_if_path,
        ready=ready,
        health_note=note,
    )


def _resolve_interface_path(setupapi: Any, instance_id: str, pid: int) -> str:
    """Resolve the Windows device interface symbolic path for a known Omron USB device."""
    if pid != PID_G5_SERVO or not instance_id:
        return ""
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        DIGCF_PRESENT = 0x00000002
        DIGCF_DEVICEINTERFACE = 0x00000010
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

        class _Guid(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        class _SpDevInterfaceData(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("InterfaceClassGuid", _Guid),
                ("Flags", wintypes.DWORD),
                ("Reserved", ctypes.c_size_t),
            ]

        u = uuid.UUID(G5_CLASS_GUID_STR)
        guid = _Guid(
            u.time_low,
            u.time_mid,
            u.time_hi_version,
            (ctypes.c_ubyte * 8).from_buffer_copy(u.bytes[8:]),
        )
        setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(_Guid),
            wintypes.DWORD,
            ctypes.POINTER(_SpDevInterfaceData),
        ]
        setupapi.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOL
        setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_SpDevInterfaceData),
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        ]
        setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOL

        h_if = setupapi.SetupDiGetClassDevsW(
            ctypes.byref(guid), instance_id, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
        )
        if not h_if or h_if == INVALID_HANDLE_VALUE:
            return ""
        try:
            if_data = _SpDevInterfaceData()
            if_data.cbSize = ctypes.sizeof(_SpDevInterfaceData)
            if not setupapi.SetupDiEnumDeviceInterfaces(
                h_if, None, ctypes.byref(guid), 0, ctypes.byref(if_data)
            ):
                return ""
            req_size = wintypes.DWORD(0)
            setupapi.SetupDiGetDeviceInterfaceDetailW(
                h_if, ctypes.byref(if_data), None, 0, ctypes.byref(req_size), None
            )
            if req_size.value <= ctypes.sizeof(wintypes.DWORD):
                return ""
            buf = ctypes.create_string_buffer(req_size.value)
            cb_detail = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = cb_detail
            if not setupapi.SetupDiGetDeviceInterfaceDetailW(
                h_if, ctypes.byref(if_data), buf, req_size.value, None, None
            ):
                return ""
            path_offset = ctypes.sizeof(wintypes.DWORD)
            return ctypes.wstring_at(ctypes.addressof(buf) + path_offset).strip()
        finally:
            setupapi.SetupDiDestroyDeviceInfoList(h_if)
    except Exception:
        return ""


def enumerate_omron_usb_devices() -> list[OmronUsbDevice]:
    """Enumerate connected Omron ``VID_0590`` USB devices on Windows via SetupAPI."""
    if sys.platform != "win32":
        return []

    import ctypes
    from ctypes import wintypes

    DIGCF_PRESENT = 0x00000002
    DIGCF_ALLCLASSES = 0x00000004
    SPDRP_DEVICEDESC = 0x00000000
    SPDRP_SERVICE = 0x00000004
    SPDRP_FRIENDLYNAME = 0x0000000C
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class _SpDevInfoData(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("ClassGuid", ctypes.c_byte * 16),
            ("DevInst", wintypes.DWORD),
            ("Reserved", ctypes.c_size_t),
        ]

    try:
        setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
        cfgmgr32 = ctypes.WinDLL("cfgmgr32", use_last_error=True)
    except OSError:
        return []

    setupapi.SetupDiGetClassDevsW.argtypes = [
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        wintypes.HWND,
        wintypes.DWORD,
    ]
    setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    setupapi.SetupDiEnumDeviceInfo.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_SpDevInfoData),
    ]
    setupapi.SetupDiEnumDeviceInfo.restype = wintypes.BOOL
    setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_SpDevInfoData),
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    setupapi.SetupDiGetDeviceInstanceIdW.restype = wintypes.BOOL
    setupapi.SetupDiGetDeviceRegistryPropertyW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_SpDevInfoData),
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    setupapi.SetupDiGetDeviceRegistryPropertyW.restype = wintypes.BOOL
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
    setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL
    cfgmgr32.CM_Get_DevNode_Status.argtypes = [
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        wintypes.DWORD,
        wintypes.DWORD,
    ]
    cfgmgr32.CM_Get_DevNode_Status.restype = wintypes.DWORD

    hdev = setupapi.SetupDiGetClassDevsW(None, "USB", None, DIGCF_PRESENT | DIGCF_ALLCLASSES)
    if not hdev or hdev == INVALID_HANDLE_VALUE:
        return []

    def _reg_str(dev_info: _SpDevInfoData, prop: int) -> str:
        buf = ctypes.create_unicode_buffer(512)
        ok = setupapi.SetupDiGetDeviceRegistryPropertyW(
            hdev,
            ctypes.byref(dev_info),
            prop,
            None,
            buf,
            ctypes.sizeof(buf),
            None,
        )
        return buf.value.strip() if ok else ""

    devices: list[OmronUsbDevice] = []
    try:
        idx = 0
        while True:
            dev_info = _SpDevInfoData()
            dev_info.cbSize = ctypes.sizeof(_SpDevInfoData)
            if not setupapi.SetupDiEnumDeviceInfo(hdev, idx, ctypes.byref(dev_info)):
                break
            idx += 1

            inst_buf = ctypes.create_unicode_buffer(512)
            if not setupapi.SetupDiGetDeviceInstanceIdW(
                hdev, ctypes.byref(dev_info), inst_buf, len(inst_buf), None
            ):
                continue
            instance_id = inst_buf.value
            parsed = parse_vid_pid(instance_id)
            if parsed is None or parsed[0] != OMRON_VID:
                continue

            friendly = _reg_str(dev_info, SPDRP_FRIENDLYNAME) or _reg_str(dev_info, SPDRP_DEVICEDESC)
            service = _reg_str(dev_info, SPDRP_SERVICE)
            status_flags = wintypes.DWORD(0)
            problem_code = wintypes.DWORD(0)
            cm_rc = cfgmgr32.CM_Get_DevNode_Status(
                ctypes.byref(status_flags), ctypes.byref(problem_code), dev_info.DevInst, 0
            )
            prob = int(problem_code.value) if cm_rc == 0 else 0

            iface_path = _resolve_interface_path(setupapi, instance_id, parsed[1])
            dev = build_omron_device_from_record(
                instance_id=instance_id,
                friendly_name=friendly,
                driver_service=service,
                problem_code=prob,
                interface_path=iface_path,
            )
            if dev is not None:
                devices.append(dev)
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(hdev)

    return devices
