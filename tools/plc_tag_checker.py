"""Pre-flight EtherNet/IP CIP tag checker for Omron NJ301-1100 commissioning.

Usage:
    .venv/Scripts/python.exe tools/plc_tag_checker.py --ip 192.168.250.1 --profile "Test Ladder (Section0)"
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
for _p in (ROOT_DIR / "src", ROOT_DIR):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from plc_transport import DEFAULT_BACKEND, VALID_BACKENDS, create_transport
from tag_profiles import DEFAULT_TAG_PROFILE, TAG_PROFILES


def audit_tag_dictionary(
    published_vars: set[str],
    expected_tags: dict[str, str],
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Compare published PLC variables against expected SoftHMI tags (case-insensitive).

    Returns ``(present, missing)`` where each item is ``(logical_key, plc_tag)``.
    """
    lower_map = {v.lower(): v for v in published_vars}
    present: list[tuple[str, str]] = []
    missing: list[tuple[str, str]] = []
    for key, tag in expected_tags.items():
        canonical = lower_map.get(tag.lower())
        if canonical is not None:
            present.append((key, canonical))
        else:
            missing.append((key, tag))
    return present, missing


def run_live_check(ip: str, profile: str, backend: str = DEFAULT_BACKEND) -> int:
    """Connect read-only to Omron NJ301 and audit published CIP tags."""
    if profile not in TAG_PROFILES:
        print(f"[ERROR] Unknown profile '{profile}'. Valid: {list(TAG_PROFILES)}")
        return 2

    try:
        transport = create_transport(backend)
    except Exception as exc:
        print(f"[ERROR] Transport '{backend}' unavailable: {exc}")
        return 2

    expected = TAG_PROFILES[profile]
    print(f"Connecting to Omron NJ301 at {ip} (backend: {transport.backend_name}, profile: {profile})...")
    try:
        transport.connect(ip, connect_timeout=3.0, reply_timeout=5.0)
        published = set(transport.list_user_variables())

        present, missing = audit_tag_dictionary(published, expected)
        print(f"\nPublished user variables found on PLC: {len(published)}")
        print(f"Matched SoftHMI tags: {len(present)}/{len(expected)}\n")

        read_errors: list[tuple[str, str, str]] = []
        if present:
            print("--- PRESENT TAGS (live read) ---")
            batch_vals: dict[str, Any] = {}
            if getattr(transport, "supports_batch_read", False):
                try:
                    batch_vals = transport.read_tags([tag for _, tag in present])
                except Exception as exc:
                    print(f"  [WARN] Batch tag read failed ({exc}); falling back to single-tag reads.")
                    batch_vals = {}
            for key, tag in present:
                if tag in batch_vals:
                    print(f"  [OK] {key:<18} -> {tag:<24} = {batch_vals[tag]}")
                else:
                    try:
                        val = transport.read_tag(tag)
                        print(f"  [OK] {key:<18} -> {tag:<24} = {val}")
                    except Exception as exc:
                        read_errors.append((key, tag, str(exc)))
                        print(f"  [ERR] {key:<18} -> {tag:<24} = <read error: {exc}>")

        if missing:
            print("\n--- MISSING TAGS (check Global Variables -> Publish Only) ---")
            for key, tag in missing:
                print(f"  [MISSING] {key:<18} -> {tag}")

        if read_errors:
            print("\n--- TAG READ ERRORS ---")
            for key, tag, err in read_errors:
                print(f"  [ERROR] {key:<18} -> {tag}: {err}")

        if missing or read_errors:
            return 1

        print("\nAll SoftHMI tags verified on PLC!")
        return 0
    except Exception as exc:
        print(f"[ERROR] PLC check failed: {exc}")
        return 1
    finally:
        transport.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit Omron NJ301 CIP tags for SoftHMI.")
    parser.add_argument("--ip", default="192.168.250.1", help="NJ301 EtherNet/IP address")
    parser.add_argument("--profile", default=DEFAULT_TAG_PROFILE, help="SoftHMI tag profile name")
    parser.add_argument(
        "--backend",
        default=DEFAULT_BACKEND,
        choices=list(VALID_BACKENDS),
        help="PLC transport backend",
    )
    args = parser.parse_args(argv)
    return run_live_check(args.ip, args.profile, backend=args.backend)


if __name__ == "__main__":
    sys.exit(main())
