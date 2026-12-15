"""EtherCAT Servo Drive network scanner helpers (pure Python, zero Qt)."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from g5_catalog import (
    G5_VENDOR_ID,
    G5VersionInfo,
    decode_unit_version,
    lookup_drive_by_product_code,
)


@dataclass
class DriveScanResult:
    """Discovered EtherCAT slave identity and Accurax G5 capability summary."""

    node_adr: int
    present: bool
    vendor_id: int = 0
    product_code: int = 0
    revision: int = 0
    serial_number: int = 0
    device_name: str = ""
    sw_version: str = ""
    esm_state: str = "UNKNOWN"
    version_info: G5VersionInfo | None = None
    expected_serial: int | None = None
    serial_mismatch: bool = False
    is_omron_g5: bool = False
    status_note: str = ""
    error: str = ""


def parse_node_range(text: str) -> list[int]:
    """Parse node addresses like ``'1-8, 12'`` into sorted unique ints in ``1..99``."""
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("Node range cannot be empty.")

    nodes: set[int] = set()
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            pieces = token.split("-", 1)
            if len(pieces) != 2:
                raise ValueError(f"Invalid range token: {token}")
            start = int(pieces[0].strip())
            end = int(pieces[1].strip())
            if start > end:
                start, end = end, start
            start = max(1, min(99, start))
            end = max(1, min(99, end))
            for n in range(start, end + 1):
                nodes.add(n)
        else:
            val = max(1, min(99, int(token)))
            nodes.add(val)

    if not nodes:
        raise ValueError("No valid EtherCAT node addresses found.")
    return sorted(nodes)


def build_scan_result(
    node_adr: int,
    vendor_id: int,
    product_code: int,
    revision: int,
    serial_number: int,
    device_name: str = "",
    sw_version: str = "",
    esm_state: str = "UNKNOWN",
    expected_serial: int | None = None,
) -> DriveScanResult:
    """Build a ``DriveScanResult`` from CoE ``1018:01..04`` (and optional ``1008``/``100A``)."""
    vid = int(vendor_id) & 0xFFFFFFFF
    pid = int(product_code) & 0xFFFFFFFF
    rev = int(revision) & 0xFFFFFFFF
    ser = int(serial_number) & 0xFFFFFFFF

    spec = lookup_drive_by_product_code(pid) if vid == G5_VENDOR_ID else None
    clean_name = str(device_name or "").strip()
    if clean_name:
        resolved_name = clean_name
    elif spec is not None:
        resolved_name = spec.model
    else:
        resolved_name = f"EtherCAT Slave (0x{vid:08X}:0x{pid:08X})"

    is_g5 = vid == G5_VENDOR_ID and spec is not None
    ver_info = decode_unit_version(rev, ser, sw_version) if is_g5 else None
    mismatch = bool(
        expected_serial is not None
        and int(expected_serial) != 0
        and ser != int(expected_serial)
    )

    notes: list[str] = []
    if mismatch:
        notes.append("SERIAL MISMATCH")
    if is_g5 and ver_info is not None:
        if ver_info.is_sysmac_device:
            notes.append(f"Sysmac v{ver_info.unit_version}")
        elif ver_info.unit_version == "2.0":
            notes.append("Ver. 2.0 (No pp/Sysmac)")
        elif ver_info.unit_version.startswith("1."):
            notes.append(f"Ver. {ver_info.unit_version} (csp only)")
        else:
            notes.append(ver_info.notes or "G5 Drive")
    else:
        notes.append("Non-G5 Slave")

    return DriveScanResult(
        node_adr=int(node_adr),
        present=True,
        vendor_id=vid,
        product_code=pid,
        revision=rev,
        serial_number=ser,
        device_name=resolved_name,
        sw_version=str(sw_version or "").strip(),
        esm_state=str(esm_state or "UNKNOWN").upper(),
        version_info=ver_info,
        expected_serial=expected_serial,
        serial_mismatch=mismatch,
        is_omron_g5=is_g5,
        status_note=" | ".join(notes),
    )


def export_scan_results_csv(path: str | Path, results: list[DriveScanResult]) -> None:
    """Write discovered drive results to a UTF-8 CSV file."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "Node",
                "Model",
                "VendorID",
                "ProductCode",
                "Revision",
                "UnitVersion",
                "SWVersion",
                "SerialNumber",
                "ESMState",
                "OmronG5",
                "SerialMismatch",
                "Status",
            ]
        )
        for res in results:
            unit_ver = res.version_info.unit_version if res.version_info else ""
            sw_ver = res.sw_version or (res.version_info.sw_version if res.version_info else "")
            writer.writerow(
                [
                    res.node_adr,
                    res.device_name,
                    f"0x{res.vendor_id:08X}",
                    f"0x{res.product_code:08X}",
                    f"0x{res.revision:08X}",
                    unit_ver,
                    sw_ver,
                    f"0x{res.serial_number:08X}" if res.serial_number else "0",
                    res.esm_state,
                    "Yes" if res.is_omron_g5 else "No",
                    "Yes" if res.serial_mismatch else "No",
                    res.status_note,
                ]
            )
