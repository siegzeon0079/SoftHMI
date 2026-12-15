"""Pre-flight EtherNet/IP CIP tag checker for Omron NJ301-1100 commissioning.

Usage:
    .venv/Scripts/python.exe tools/plc_tag_checker.py --ip 192.168.250.1 --profile "Test Ladder (Section0)"
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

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


def run_live_check(ip: str, profile: str) -> int:
    """Connect read-only to Omron NJ301 and audit published CIP tags."""
    if profile not in TAG_PROFILES:
        print(f"[ERROR] Unknown profile '{profile}'. Valid: {list(TAG_PROFILES)}")
        return 2

    try:
        from aphyt import omron
        from aphyt_patch import patch_aphyt_eip

        patch_aphyt_eip()
    except ImportError as exc:
        print(f"[ERROR] aphyt is not installed: {exc}")
        return 2

    expected = TAG_PROFILES[profile]
    eip_cls = getattr(omron, "NSeries", None) or omron.n_series.NSeriesEIP
    eip = eip_cls()

    print(f"Connecting to Omron NJ301 at {ip} (profile: {profile})...")
    try:
        try:
            eip.connect_explicit(ip, connection_timeout=3.0)
        except TypeError:
            eip.connect_explicit(ip)
        if hasattr(eip, "register_session"):
            eip.register_session()
        eip.update_variable_dictionary()

        if hasattr(eip, "user_variable_list"):
            published = set(eip.user_variable_list())
        elif hasattr(eip, "variable_list"):
            published = set(eip.variable_list())
        else:
            published = set()

        present, missing = audit_tag_dictionary(published, expected)
        print(f"\nPublished user variables found on PLC: {len(published)}")
        print(f"Matched SoftHMI tags: {len(present)}/{len(expected)}\n")

        if present:
            print("--- PRESENT TAGS (live read) ---")
            for key, tag in present:
                try:
                    val = eip.read_variable(tag)
                except Exception as exc:
                    val = f"<read error: {exc}>"
                print(f"  [OK] {key:<18} -> {tag:<24} = {val}")

        if missing:
            print("\n--- MISSING TAGS (check Global Variables -> Publish Only) ---")
            for key, tag in missing:
                print(f"  [MISSING] {key:<18} -> {tag}")
            return 1

        print("\nAll SoftHMI tags verified on PLC!")
        return 0
    except Exception as exc:
        print(f"[ERROR] PLC check failed: {exc}")
        return 1
    finally:
        if hasattr(eip, "unregister_session"):
            try:
                eip.unregister_session()
            except Exception:
                pass
        try:
            eip.close_explicit()
        except Exception:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit Omron NJ301 CIP tags for SoftHMI.")
    parser.add_argument("--ip", default="192.168.250.1", help="NJ301 EtherNet/IP address")
    parser.add_argument("--profile", default=DEFAULT_TAG_PROFILE, help="SoftHMI tag profile name")
    args = parser.parse_args()
    return run_live_check(args.ip, args.profile)


if __name__ == "__main__":
    sys.exit(main())
