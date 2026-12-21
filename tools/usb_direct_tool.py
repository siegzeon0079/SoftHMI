"""Standalone Omron USB Direct CLI for Accurax G5 (CN7) & SYSMAC PLC diagnostics.

Usage:
    .venv/Scripts/python.exe tools/usb_direct_tool.py scan
    .venv/Scripts/python.exe tools/usb_direct_tool.py driver-check
    .venv/Scripts/python.exe tools/usb_direct_tool.py probe --backend win32
    .venv/Scripts/python.exe tools/usb_direct_tool.py g5-dump -o g5_usb_backup.json
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
for _p in (ROOT_DIR / "src_usb", ROOT_DIR / "src", ROOT_DIR):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from g5_usb_direct import G5UsbDirectClient
from plc_usb_direct import PlcUsbDirectClient, probe_usb_device
from usb_discovery import OmronUsbDevice, enumerate_omron_usb_devices
from usb_transport import (
    TracingUsbTransport,
    UsbDirectTransport,
    UsbTraceLogger,
    create_usb_transport,
    make_usb_trace_path,
    resolve_usb_backend_and_target,
)
from winusb_installer import (
    bind_winusb,
    can_revert_driver,
    needs_winusb,
    revert_driver,
)

from app_paths import writable_app_dir
from drive_snapshots import load_drive_snapshot, save_drive_snapshot


def run_cli(
    argv: list[str] | None = None,
    *,
    enumerator: Callable[[], list[OmronUsbDevice]] = enumerate_omron_usb_devices,
    transport_factory: Callable[[str], UsbDirectTransport] = create_usb_transport,
) -> int:
    parser = argparse.ArgumentParser(description="Omron USB Direct bench tool (PLC & Accurax G5).")
    parser.add_argument("--trace", action="store_true", help="Log raw USB hex frames and IOCTLs to a trace file")
    parser.add_argument("--trace-file", default="", help="Explicit USB trace log file path (implies --trace)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    for name in ("scan", "driver-check"):
        sub.add_parser(name)

    p_probe = sub.add_parser("probe")
    p_probe.add_argument("--backend", default="auto", choices=["auto", "win32", "pyusb", "mock"])

    p_g5_info = sub.add_parser("g5-info")
    p_g5_info.add_argument("--backend", default="auto", choices=["auto", "win32", "pyusb", "mock"])
    p_g5_info.add_argument("--target", default="")

    p_g5_dump = sub.add_parser("g5-dump")
    p_g5_dump.add_argument("--backend", default="auto", choices=["auto", "win32", "pyusb", "mock"])
    p_g5_dump.add_argument("--target", default="")
    p_g5_dump.add_argument("-o", "--output", required=True, help="Output DriveSnapshot JSON path")

    p_plc = sub.add_parser("plc-status")
    p_plc.add_argument("--backend", default="auto", choices=["auto", "win32", "pyusb", "mock"])
    p_plc.add_argument("--target", default="")

    p_plc_ip = sub.add_parser("plc-ip")
    p_plc_ip.add_argument("--backend", default="auto", choices=["auto", "win32", "pyusb", "mock"])
    p_plc_ip.add_argument("--target", default="")

    p_cn1 = sub.add_parser("g5-disable-cn1")
    p_cn1.add_argument("--backend", default="auto", choices=["auto", "win32", "pyusb", "mock"])
    p_cn1.add_argument("--target", default="")
    p_cn1.add_argument("--widen-following-error", action="store_true", help="Also set 6065h (Pn739) = 2097152")
    p_cn1.add_argument("--backup", default="", help="Optional pre-change DriveSnapshot JSON backup path")
    p_cn1.add_argument("--apply-writes", action="store_true", help="Execute writes (otherwise dry-run preview)")
    p_cn1.add_argument(
        "--unlock-hardware-writes",
        action="store_true",
        help="Explicitly unlock USB writes (only after Phase 13.6 trace verification)",
    )

    p_restore = sub.add_parser("g5-restore")
    p_restore.add_argument("--input", required=True, help="Input DriveSnapshot JSON path")
    p_restore.add_argument("--backend", default="auto", choices=["auto", "win32", "pyusb", "mock"])
    p_restore.add_argument("--target", default="")
    p_restore.add_argument("--no-save-eeprom", action="store_true", help="Skip EEPROM save (1010:01) & Config (4100h)")
    p_restore.add_argument("--apply-writes", action="store_true", help="Execute writes (otherwise dry-run preview)")
    p_restore.add_argument(
        "--unlock-hardware-writes",
        action="store_true",
        help="Explicitly unlock USB writes (only after Phase 13.6 trace verification)",
    )

    p_tcap = sub.add_parser("g5-torque-cap")
    p_tcap.add_argument("--backend", default="auto", choices=["auto", "win32", "pyusb", "mock"])
    p_tcap.add_argument("--target", default="")
    p_tcap.add_argument("--percent", type=float, default=30.0, help="Torque limit in %% (default 30.0)")
    p_tcap.add_argument("--backup", default="", help="Optional pre-change DriveSnapshot JSON backup path")
    p_tcap.add_argument("--apply-writes", action="store_true", help="Execute writes (otherwise dry-run preview)")
    p_tcap.add_argument(
        "--unlock-hardware-writes",
        action="store_true",
        help="Explicitly unlock USB writes (only after Phase 13.6 trace verification)",
    )

    p_f_cn1 = sub.add_parser("g5-restore-cn1-defaults")
    p_f_cn1.add_argument("--backend", default="auto", choices=["auto", "win32", "pyusb", "mock"])
    p_f_cn1.add_argument("--target", default="")
    p_f_cn1.add_argument("--backup", default="", help="Optional pre-change DriveSnapshot JSON backup path")
    p_f_cn1.add_argument("--apply-writes", action="store_true", help="Execute writes (otherwise dry-run preview)")
    p_f_cn1.add_argument(
        "--unlock-hardware-writes",
        action="store_true",
        help="Explicitly unlock USB writes (only after Phase 13.6 trace verification)",
    )

    p_clone = sub.add_parser("g5-clone")
    p_clone.add_argument("--source", required=True, help="Source Drive 1 DriveSnapshot JSON or .smc2 path")
    p_clone.add_argument("--backend", default="auto", choices=["auto", "win32", "pyusb", "mock"])
    p_clone.add_argument("--target", default="")
    p_clone.add_argument("--backup", default="", help="Optional target drive pre-clone backup JSON path")
    p_clone.add_argument("--allow-model-mismatch", action="store_true", help="Allow cloning across drive models")
    p_clone.add_argument("--no-save-eeprom", action="store_true", help="Skip EEPROM save (1010:01) & Config (4100h)")
    p_clone.add_argument("--apply-writes", action="store_true", help="Execute writes (otherwise dry-run preview)")
    p_clone.add_argument(
        "--unlock-hardware-writes",
        action="store_true",
        help="Explicitly unlock USB writes (only after Phase 13.6 trace verification)",
    )

    p_bind = sub.add_parser("bind-winusb")
    p_bind.add_argument("--pid", default="", help="Optional hex PID filter (e.g. 0x0085, 0x005B, 0x004E)")
    p_bind.add_argument("--wdi-path", default="", help="Optional explicit path to wdi-simple.exe")
    p_bind.add_argument("--expected-sha256", default="", help="Optional expected SHA-256 hex digest")

    p_revert = sub.add_parser("revert-driver")
    p_revert.add_argument("--pid", default="", help="Optional hex PID filter (e.g. 0x0085, 0x005B, 0x004E)")

    for p_sub in (p_probe, p_g5_info, p_g5_dump, p_plc, p_plc_ip, p_cn1, p_restore, p_tcap, p_f_cn1, p_clone):
        p_sub.add_argument(
            "--trace",
            action="store_true",
            default=argparse.SUPPRESS,
            help="Log raw USB hex frames and IOCTLs to a trace file",
        )
        p_sub.add_argument(
            "--trace-file",
            default=argparse.SUPPRESS,
            help="Explicit USB trace log file path (implies --trace)",
        )

    args = parser.parse_args(argv)
    trace_file_str = str(getattr(args, "trace_file", "") or "").strip()
    trace_enabled = bool(getattr(args, "trace", False) or trace_file_str)
    active_factory = transport_factory
    if trace_enabled:
        trace_path = Path(trace_file_str) if trace_file_str else make_usb_trace_path(writable_app_dir() / "logs")
        trace_logger = UsbTraceLogger(trace_path)
        print(f"[TRACE] Logging raw USB frames & IOCTLs to: {trace_logger.path}")

        def _traced_factory(backend: str) -> UsbDirectTransport:
            return TracingUsbTransport(transport_factory(backend), trace_logger)

        active_factory = _traced_factory

    devices = enumerator()

    if args.cmd == "scan":
        if not devices:
            print("No Omron (VID_0590) USB devices detected.")
            return 0
        for d in devices:
            print(
                f"[{d.device_kind}] VID=0x{d.vid:04X} PID=0x{d.pid:04X} "
                f"Name='{d.friendly_name}' Driver='{d.driver_service or 'NONE'}' "
                f"Ready={d.ready}"
            )
        return 0

    if args.cmd == "driver-check":
        if not devices:
            print("No Omron (VID_0590) USB devices detected.")
            return 1
        all_ok = True
        for d in devices:
            tag = "OK" if d.ready else "ISSUE"
            print(f"[{tag}] {d.friendly_name} (0x{d.vid:04X}:0x{d.pid:04X}): {d.health_note}")
            if not d.ready:
                all_ok = False
        return 0 if all_ok else 1

    if args.cmd == "probe":
        if not devices:
            print("No Omron (VID_0590) USB devices detected.")
            return 1
        for d in devices:
            backend, dev_target = resolve_usb_backend_and_target(d, args.backend)
            tr = active_factory(backend)
            info = probe_usb_device(d, tr, target=dev_target)
            print(
                f"{info['device_kind']} ({info['vid']}:{info['pid']}) "
                f"driver={info['driver_service']} ready={info['ready']} "
                f"handle_opened={info['handle_opened']} err={info['probe_error'] or 'none'}"
            )
            for ep in info.get("endpoints", []):
                print(
                    f"  IF#{ep['interface']}.{ep['alt_setting']} "
                    f"{ep['endpoint_address']} ({ep['direction']}) "
                    f"attr=0x{ep['attributes']:02X} mps={ep['max_packet_size']}"
                )
        return 0

    if args.cmd in ("bind-winusb", "revert-driver"):
        pid_filter: int | None = None
        if args.pid:
            try:
                pid_filter = int(args.pid, 0)
            except ValueError:
                print(f"[ERROR] Invalid --pid value: {args.pid!r}", file=sys.stderr)
                return 1
        candidates = [d for d in devices if pid_filter is None or d.pid == pid_filter]
        if args.cmd == "bind-winusb":
            dev = next((d for d in candidates if needs_winusb(d)), candidates[0] if candidates else None)
        else:
            dev = next((d for d in candidates if can_revert_driver(d)), candidates[0] if candidates else None)
        if dev is None:
            print(f"No matching Omron USB device found for '{args.cmd}'.", file=sys.stderr)
            return 1
        try:
            if args.cmd == "bind-winusb":
                res = bind_winusb(
                    dev,
                    wdi_path=Path(args.wdi_path) if args.wdi_path else None,
                    expected_sha256=args.expected_sha256 or None,
                )
            else:
                res = revert_driver(dev)
        except Exception as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 1
        print(res.message)
        print(f"Log: {res.log_path}")
        if res.cancelled:
            return 2
        return 0 if res.ok else 1

    target = args.target
    if not target:
        if args.cmd in (
            "g5-info",
            "g5-dump",
            "g5-disable-cn1",
            "g5-restore",
            "g5-torque-cap",
            "g5-restore-cn1-defaults",
            "g5-clone",
        ):
            dev = next((d for d in devices if d.device_kind == "g5_servo"), None)
        else:
            dev = next((d for d in devices if d.device_kind == "sysmac_plc"), None)
        if dev is None:
            print(f"No matching Omron USB device found for '{args.cmd}'.", file=sys.stderr)
            return 1
        backend, target = resolve_usb_backend_and_target(dev, args.backend)
    else:
        backend = "win32" if args.backend == "auto" else args.backend
        if args.backend == "auto" and ":" in target and not target.startswith("\\\\"):
            backend = "pyusb"

    tr = active_factory(backend)
    try:
        tr.open(target, timeout=2.0)
        if args.cmd == "g5-info":
            info = G5UsbDirectClient(tr).read_drive_info()
            print(
                f"Model: {info.model} | FW: {info.firmware} | {info.unit_version} | "
                f"Serial: {info.serial_number} | Alarm: {info.alarm_text}"
            )
            return 0
        if args.cmd == "g5-dump":
            snap = G5UsbDirectClient(tr).dump_parameters()
            out_path = save_drive_snapshot(snap, Path(args.output))
            print(f"Saved {len(snap.parameters)} G5 parameters to {out_path}")
            return 0
        if args.cmd == "plc-status":
            plc = PlcUsbDirectClient(tr)
            st = plc.read_cpu_status()
            clk = plc.read_clock()
            print(f"PLC Status: {st.status_name} | Mode: {st.mode_name} | Clock: {clk.iso_string()}")
            return 0
        if args.cmd == "plc-ip":
            cfg = PlcUsbDirectClient(tr).read_ethernet_ip_config()
            print(
                f"PLC EtherNet/IP: {cfg.ip_address} | Subnet: {cfg.subnet_mask} | Gateway: {cfg.gateway}"
            )
            return 0
        if args.cmd == "g5-disable-cn1":
            client = G5UsbDirectClient(tr, allow_hardware_writes=bool(args.unlock_hardware_writes))
            backup_path = Path(args.backup) if args.backup else None
            res = client.apply_no_cn1_preset(
                widen_following_error=bool(args.widen_following_error),
                backup_path=backup_path,
                dry_run=not bool(args.apply_writes),
            )
            mode_lbl = "APPLIED" if res["applied"] else "DRY-RUN"
            print(f"[{mode_lbl}] Drive: {res['drive_model']} | Servo ON: {res['servo_on']}")
            if res["backup_path"]:
                print(f"Pre-change backup saved to: {res['backup_path']}")
            if res["applied"]:
                for code, val in res["written"]:
                    print(f"  [WROTE] {code} = {val} (0x{val & 0xFFFFFFFF:X})")
            else:
                for code, val, desc in res["planned_writes"]:
                    print(f"  [PLAN]  {code} = {val} (0x{val & 0xFFFFFFFF:X}) — {desc}")
            for note in res["safety_reminders"]:
                print(f"  [SAFETY] {note}")
            return 0
        if args.cmd == "g5-clone":
            src_snap = load_drive_snapshot(Path(args.source))
            client = G5UsbDirectClient(tr, allow_hardware_writes=bool(args.unlock_hardware_writes))
            backup_path = Path(args.backup) if args.backup else None
            res = client.clone_from_snapshot(
                src_snap,
                target_backup_path=backup_path,
                save_eeprom=not bool(args.no_save_eeprom),
                allow_model_mismatch=bool(args.allow_model_mismatch),
                dry_run=not bool(args.apply_writes),
            )
            mode_lbl = "CLONED" if res["applied"] else "DRY-RUN"
            print(
                f"[{mode_lbl}] {res['source_model']} -> {res['target_model']} | "
                f"stripped={len(res['stripped_keys'])}"
            )
            if res["backup_path"]:
                print(f"Target pre-clone backup saved to: {res['backup_path']}")
            if not res["applied"]:
                print(f"  [PLAN]  {len(res['planned_keys'])} parameters ready to clone.")
            else:
                print(f"  [WROTE] {len(res['written'])} parameters cloned.")
            return 0
        if args.cmd == "g5-restore":
            snap = load_drive_snapshot(Path(args.input))
            if not args.apply_writes:
                print(f"[DRY-RUN] Restore {len(snap.parameters)} parameters from {args.input}")
                for k, v in snap.parameters.items():
                    print(f"  [PLAN]  {k} = {v}")
                return 0
            client = G5UsbDirectClient(tr, allow_hardware_writes=bool(args.unlock_hardware_writes))
            restored = client.restore_snapshot(snap, save_eeprom=not bool(args.no_save_eeprom))
            print(f"[RESTORED] {len(restored)} parameters from {args.input}")
            print("  [SAFETY] Cycle drive control power for Attribute C changes to take effect.")
            return 0
        if args.cmd in ("g5-torque-cap", "g5-restore-cn1-defaults"):
            client = G5UsbDirectClient(tr, allow_hardware_writes=bool(args.unlock_hardware_writes))
            backup_path = Path(args.backup) if args.backup else None
            if args.cmd == "g5-torque-cap":
                res = client.apply_torque_cap_preset(
                    limit_percent=float(args.percent),
                    backup_path=backup_path,
                    dry_run=not bool(args.apply_writes),
                )
            else:
                res = client.apply_factory_cn1_preset(
                    backup_path=backup_path,
                    dry_run=not bool(args.apply_writes),
                )
            mode_lbl = "APPLIED" if res["applied"] else "DRY-RUN"
            print(f"[{mode_lbl}] Drive: {res['drive_model']} | Servo ON: {res['servo_on']}")
            if res["backup_path"]:
                print(f"Pre-change backup saved to: {res['backup_path']}")
            if res["applied"]:
                for code, val in res["written"]:
                    print(f"  [WROTE] {code} = {val} (0x{val & 0xFFFFFFFF:X})")
            else:
                for code, val, desc in res["planned_writes"]:
                    print(f"  [PLAN]  {code} = {val} (0x{val & 0xFFFFFFFF:X}) — {desc}")
            for note in res["safety_reminders"]:
                print(f"  [SAFETY] {note}")
            return 0
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    finally:
        tr.close()
    return 0


def main() -> int:
    return run_cli()


if __name__ == "__main__":
    sys.exit(main())
