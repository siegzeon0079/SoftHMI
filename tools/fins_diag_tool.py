"""Read-only Omron FINS/UDP (9600/UDP) diagnostic CLI for NJ301-1100.

Usage:
    .venv/Scripts/python.exe tools/fins_diag_tool.py --ip 192.168.250.1 --status --clock --errors
    .venv/Scripts/python.exe tools/fins_diag_tool.py --ip 192.168.250.1 --read DM:100:4
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
for _p in (ROOT_DIR / "src", ROOT_DIR):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from fins_diag import FINS_DEFAULT_PORT, FinsDiagnosticClient, FinsError


def _parse_read_spec(spec: str) -> tuple[str, int, int]:
    parts = [p.strip() for p in str(spec or "").split(":")]
    if len(parts) not in (2, 3):
        raise ValueError(f"Invalid --read '{spec}'. Expected AREA:ADDR[:COUNT], e.g. DM:100:4.")
    area = parts[0].upper()
    addr = int(parts[1], 0)
    count = int(parts[2], 0) if len(parts) == 3 else 1
    return area, addr, count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only Omron FINS/UDP diagnostic CLI for NJ301-1100.")
    parser.add_argument("--ip", default="192.168.250.1", help="NJ301 IP address (or host:port)")
    parser.add_argument("--port", type=int, default=FINS_DEFAULT_PORT, help="FINS/UDP port (default 9600)")
    parser.add_argument("--timeout", type=float, default=2.0, help="UDP reply timeout in seconds")
    parser.add_argument("--status", action="store_true", help="Read CPU operating mode & status (0601)")
    parser.add_argument("--clock", action="store_true", help="Read PLC real-time clock (0701)")
    parser.add_argument("--errors", action="store_true", help="Read PLC CPU error log (2102)")
    parser.add_argument("--read", default="", help="Read memory words: AREA:ADDR[:COUNT] (e.g. DM:100:4)")
    args = parser.parse_args(argv)

    run_status = args.status
    run_clock = args.clock
    run_errors = args.errors
    if not (run_status or run_clock or run_errors or args.read):
        run_status = run_clock = run_errors = True

    read_spec: tuple[str, int, int] | None = None
    if args.read:
        try:
            read_spec = _parse_read_spec(args.read)
        except ValueError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 2

    try:
        with FinsDiagnosticClient(args.ip, port=args.port, timeout=args.timeout) as client:
            if run_status:
                st = client.read_cpu_status()
                print(
                    f"CPU Status: {st.status_name} | Mode: {st.mode_name} | "
                    f"Fatal=0x{st.fatal_error_flags:04X} | NonFatal=0x{st.non_fatal_error_flags:04X}"
                )
            if run_clock:
                clk = client.read_clock()
                print(f"PLC Clock : {clk.iso_string()}")
            if run_errors:
                logs = client.read_error_log(0, 10)
                print(f"Error Log : {len(logs)} record(s)")
                for entry in logs:
                    print(
                        f"  [{entry.record_index}] {entry.timestamp} "
                        f"code=0x{entry.error_code:04X} detail=0x{entry.detail:04X}"
                    )
            if read_spec is not None:
                area, addr, count = read_spec
                words = client.read_memory_words(area, addr, count)
                formatted = " ".join(f"0x{w:04X}({w})" for w in words)
                print(f"{area}{addr}..{area}{addr + count - 1}: {formatted}")
        return 0
    except (FinsError, ValueError, OSError) as exc:
        print(f"[ERROR] FINS diagnostic failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
