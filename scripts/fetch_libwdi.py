"""Fetch and SHA-256-verify ``wdi-simple.exe`` (x64) from ``pbatard/libwdi`` releases.

Usage:
    .venv/Scripts/python.exe scripts/fetch_libwdi.py
    .venv/Scripts/python.exe scripts/fetch_libwdi.py --local-file path/to/wdi-simple.exe --print-sha256

By default, downloads ``wdi-simple.exe`` into ``third_party/libwdi/wdi-simple.exe``
for bundling exclusively in ``SoftHMI-USB.exe`` (``scripts/SoftHMI-USB.spec``).
The main ``SoftHMI.exe`` build remains 100% free of USB / libwdi dependencies.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import shutil
import sys
import urllib.request

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_USB = ROOT_DIR / "src_usb"
if str(SRC_USB) not in sys.path:
    sys.path.insert(0, str(SRC_USB))

DEFAULT_OUT = ROOT_DIR / "third_party" / "libwdi" / "wdi-simple.exe"
DEFAULT_URL = "https://github.com/pbatard/libwdi/releases/download/v1.5.1/wdi-simple.exe"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch & verify libwdi wdi-simple.exe for SoftHMI-USB.")
    parser.add_argument("--url", default=DEFAULT_URL, help="Download URL for wdi-simple.exe (x64)")
    parser.add_argument("--output", default=str(DEFAULT_OUT), help="Destination path")
    parser.add_argument("--local-file", default="", help="Copy/verify an existing local wdi-simple.exe instead")
    parser.add_argument("--expected-sha256", default="", help="Expected SHA-256 hex digest")
    parser.add_argument("--print-sha256", action="store_true", help="Print computed SHA-256 for pinning")
    args = parser.parse_args(argv)

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if args.local_file:
        src = Path(args.local_file)
        if not src.is_file():
            print(f"[ERROR] Local file not found: {src}", file=sys.stderr)
            return 1
        if src.resolve() != out_path.resolve():
            shutil.copy2(src, out_path)
    else:
        tmp_path = out_path.with_suffix(".exe.part")
        print(f"Downloading {args.url} -> {out_path} ...")
        try:
            with urllib.request.urlopen(args.url, timeout=60) as resp, tmp_path.open("wb") as fh:
                shutil.copyfileobj(resp, fh)
            tmp_path.replace(out_path)
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            print(f"[ERROR] Download failed: {exc}", file=sys.stderr)
            return 1

    actual = _sha256_file(out_path)
    expected = args.expected_sha256.strip().lower()
    if not expected:
        try:
            from winusb_installer import WDI_SIMPLE_SHA256

            expected = WDI_SIMPLE_SHA256.strip().lower()
        except Exception:
            expected = ""

    if not expected:
        if args.print_sha256:
            print(f"SHA-256: {actual}")
            print(
                "Note: Pin this digest in src_usb/winusb_installer.py (WDI_SIMPLE_SHA256) "
                "after verifying the binary origin."
            )
            return 0
        out_path.unlink(missing_ok=True)
        print(
            "[ERROR] WDI_SIMPLE_SHA256 is empty and --expected-sha256 was not provided. "
            "Refusing to keep an unverified binary (pass --print-sha256 to compute a pin). File removed.",
            file=sys.stderr,
        )
        return 1

    if actual != expected:
        out_path.unlink(missing_ok=True)
        print(
            f"[ERROR] SHA-256 mismatch: expected {expected}, got {actual}. File removed.",
            file=sys.stderr,
        )
        return 1

    if args.print_sha256:
        print(f"SHA-256: {actual}")
    else:
        print(f"[OK] Verified {out_path} (SHA-256: {actual})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
