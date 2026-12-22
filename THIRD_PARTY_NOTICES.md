# Third-Party Notices

SoftHMI itself is licensed under the **MIT License** (see [LICENSE](LICENSE)).  
This document summarizes the licenses of third-party dependencies and excluded vendor materials.

## Runtime Dependencies (`requirements.txt`)

| Package | License | Notes |
|---|---|---|
| `PySide6` (Qt for Python) | **LGPLv3** / GPLv3 / Commercial | Dynamically linked Qt shared libraries (`Qt6*.dll` / `PySide6`). |
| `pyqtgraph` | **MIT** | Live telemetry plotting. |
| `numpy` | **BSD-3-Clause** | Numerical arrays for motion profiles and plotting. |
| `defusedxml` | **PSF-2.0** | Hardened XML parsing for `.smc2` Sysmac Studio archives (`src/smc2_reader.py`, `tools/smc2_tool.py`). |

## Optional Userspace USB Dependencies (`requirements-usb.txt`, `SoftHMI-USB.exe`)

| Package | License | Notes |
|---|---|---|
| `pyusb` (`1.3.1`) | **BSD-3-Clause** | Optional userspace USB bulk transport (`PyUsbBulkTransport`) for `WinUSB` / `libusb` devices under Windows Core Isolation (HVCI). Excluded from `SoftHMI.exe`. |
| `libusb-package` (`1.0.30.1`) / `libusb-1.0.dll` | **MIT** (`libusb-package` wrapper) / **GNU LGPLv2.1** (`libusb-1.0.dll`) | Dynamically loaded `libusb-1.0.dll` shared library bundled only in `SoftHMI-USB.exe` (`scripts/SoftHMI-USB.spec`). Excluded from `SoftHMI.exe`. |
| `libwdi` / `wdi-simple.exe` (`pbatard/libwdi` `v1.5.1`) | **GNU LGPL-3.0-or-later** (with GPLv3 terms as referenced) | Standalone external helper (`third_party/libwdi/wdi-simple.exe`, gitignored and never committed; staged/verified via `scripts/fetch_libwdi.py`) optionally bundled only in `SoftHMI-USB.exe` (`scripts/SoftHMI-USB.spec`) and launched out-of-process via elevated `ShellExecuteExW("runas")` to bind Microsoft's inbox `WinUSB.sys` driver (`src_usb/winusb_installer.py`). Built locally from unmodified `v1.5.1` source (`9b23b82`) as `Release\|x64` WinUSB-only (`LIBUSB0_DIR`, `LIBUSBK_DIR`, and `USER_DIR` disabled; MSVC `v145` / VS Build Tools 2026); pinned SHA-256 `64a0266e0c81e5baa58c6782aae7d12dcd142c93f801f8331af11275ebfb47a8`. Upstream source & release: <https://github.com/pbatard/libwdi/releases/tag/v1.5.1>. Excluded from `SoftHMI.exe`. |

## Optional Legacy Backend (`requirements-aphyt.txt`)

| Package | License | Notes |
|---|---|---|
| `aphyt` (`0.1.30`) | **GNU GPLv2** | Optional user-installed legacy EtherNet/IP CIP backend. **Not** included in `requirements.txt` and intentionally **excluded** from distributed `SoftHMI.exe` binaries so `SoftHMI` and `PySide6` (LGPLv3) remain free of GPLv2-only bundling conflicts. If you choose to install `requirements-aphyt.txt`, your combined usage is subject to the terms of GNU GPLv2. |

## Excluded Vendor Materials

- **Omron USB Drivers (`Drivers/`, `*.sys`, `*.cat`, `*.inf`):** Proprietary Omron / Panasonic USB driver packages are excluded via `.gitignore` and never redistributed in this repository or in `SoftHMI.exe` / `SoftHMI-USB.exe` releases. Install official drivers directly from Omron (CX-Drive / Sysmac Studio) when using live hardware over USB.
- **Omron User Manuals (`*.pdf`):** Proprietary Omron documentation (e.g., *i576*, *w508*) is excluded via `.gitignore` and not redistributed.
- **Sysmac Studio Project Archives (`*.smc2`):** SoftHMI's own sanitized bench/demo `.smc2` archives in `SMC2 samples/` are tracked; site-specific root `*.smc2` archives and vendor sample archives in `SMC2 samples/Omron Samples/` are excluded via `.gitignore`.
- **Third-Party 3D CAD & Simulation Assets (`*.step`, `*.stp`, `*.extobj`, `*.hulobj`, vendor `.smc2`):** Third-party 3D CAD assemblies and vendor 3D-simulation `.smc2` samples (e.g., MISUMI inCAD and CKD Corporation CAD assets) are excluded via `.gitignore` and never redistributed.

## Development & Packaging Tools (`requirements-dev.txt`)

| Package | License | Notes |
|---|---|---|
| `ruff` | **MIT** | Linting and static checks. |
| `pytest` | **MIT** | Automated offline test suite. |
| `PyInstaller` | **GPLv2 with Bootloader Exception** | Build-time packager only (`scripts/build_exe.ps1`, `scripts/SoftHMI.spec`, `scripts/SoftHMI-USB.spec`). |

## Reference Projects & Standards Acknowledgements

- **`aphyt` (`aphytcomm`, Joseph Ryan):** Optional legacy EtherNet/IP CIP library for Omron NJ/NX controllers (`requirements-aphyt.txt`, GNU GPLv2), also referenced for Omron CIP compatibility analysis. SoftHMI's default `NativeCipTransport` (`src/native_cip.py`) is an independent, clean-room pure-Python implementation built on Python's standard-library `socket` and `struct` modules.
- **Open Industrial Protocols & Standards:** ODVA EtherNet/IP™ and Common Industrial Protocol (CIP™), CiA 402 (CANopen over EtherCAT® drives and motion control profile), PLCopen Motion Control function blocks, and Omron FINS protocol (referenced for read-only diagnostics in `src/fins_diag.py` and `src_usb/plc_usb_direct.py`).
- **Vendor Technical Documentation (Reference Only, Not Redistributed):** Omron *W508 NJ/NX-series Motion Control Instructions Reference Manual* and Omron *I576 Accurax G5 Servomotors/Drives with EtherCAT® Control User's Manual*, cited strictly for technical interoperability, object dictionary metadata, and fault code lookup.

## AI-Assisted Development Notice

SoftHMI was designed, implemented, tested, and documented with the assistance of AI coding tools under human direction, code review, and bench hardware validation. Users and engineers are responsible for reviewing the source code, validating behavior in Simulation Mode, and performing full safety checks before connecting to physical machinery.

## Trademarks & Non-Affiliation Notice

**SoftHMI is an independent open-source educational project.** It is **not** affiliated with, endorsed by, sponsored by, or officially supported by OMRON Corporation, Beckhoff Automation GmbH, Panasonic Corporation, ODVA, Inc., The Qt Company Ltd., or Microsoft Corporation.

All product names, logos, and brands are property of their respective owners and are used strictly for technical identification and interoperability:

- **OMRON**, **SYSMAC**, **Sysmac Studio**, **NA-Soft**, **CX-Drive**, **Accurax G5**, **NJ-series**, and **FINS** are trademarks or registered trademarks of OMRON Corporation.
- **EtherCAT®** is a registered trademark and patented technology, licensed by Beckhoff Automation GmbH, Germany.
- **EtherNet/IP™** and **CIP™** are trademarks of ODVA, Inc.
- **MINAS** is a trademark of Panasonic Corporation.
- **Qt®** and **PySide** are trademarks of The Qt Company Ltd.
- **Windows®** and **PowerShell** are trademarks of Microsoft Corporation.
