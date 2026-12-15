# Third-Party Notices

SoftHMI itself is licensed under the **MIT License** (see [LICENSE](LICENSE)).  
This document summarizes the licenses of third-party dependencies and excluded vendor materials.

## Runtime Dependencies (`requirements.txt`)

| Package | License | Notes |
|---|---|---|
| `PySide6` (Qt for Python) | **LGPLv3** / GPLv3 / Commercial | Dynamically linked Qt shared libraries (`Qt6*.dll` / `PySide6`). |
| `pyqtgraph` | **MIT** | Live telemetry plotting. |
| `numpy` | **BSD-3-Clause** | Numerical arrays for motion profiles and plotting. |

## Optional Legacy Backend (`requirements-aphyt.txt`)

| Package | License | Notes |
|---|---|---|
| `aphyt` (`0.1.30`) | **GNU GPLv2** | Optional user-installed legacy EtherNet/IP CIP backend. **Not** included in `requirements.txt` and intentionally **excluded** from distributed `SoftHMI.exe` binaries so `SoftHMI` and `PySide6` (LGPLv3) remain free of GPLv2-only bundling conflicts. If you choose to install `requirements-aphyt.txt`, your combined usage is subject to the terms of GNU GPLv2. |

## Excluded Vendor Materials

- **Omron USB Drivers (`Drivers/`, `*.sys`, `*.cat`, `*.inf`):** Proprietary Omron / Panasonic USB driver packages are excluded via `.gitignore` and never redistributed in this repository or in `SoftHMI.exe` releases. Install official drivers directly from Omron (CX-Drive / Sysmac Studio) when using live hardware over USB.
- **Omron User Manuals (`*.pdf`):** Proprietary Omron documentation (e.g., *i576*, *w508*) is excluded via `.gitignore` and not redistributed.
- **Sysmac Studio Project Archives (`*.smc2`):** Site-specific `.smc2` project archives are excluded via `.gitignore`.
