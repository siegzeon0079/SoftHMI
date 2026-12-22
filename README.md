# SoftHMI — Omron NJ301-1100 & Accurax G5 Desktop HMI

[![CI](https://github.com/siegzeon0079/SoftHMI/actions/workflows/ci.yml/badge.svg)](https://github.com/siegzeon0079/SoftHMI/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**English** | [Español](README.es.md)

Standalone PySide6 + PyQtGraph desktop HMI designed as an open-source alternative to Omron NA-Soft for an educational motion-control training station. **SoftHMI is primarily an HMI application**: it connects to any Omron NJ301-1100 exposing published global CIP variables (`Publish Only`), so PLC-side ladder/ST additions are minimal and optional depending on which bench functions you want to drive from the HMI.
- **PLC:** Omron NJ301-1100 (Sysmac Studio v1.30 / v1.60)
- **Servo Drive & Motor:** Omron Accurax G5 EtherCAT (`R88D-KN02H-ECT`) + `R88M-K20030H-BS2`
- **Protocol:** EtherNet/IP CIP symbolic tag read/write via zero-dependency `NativeCipTransport` (default, `0x0A` UCMM batching) or optional `aphyt` ([requirements-aphyt.txt](requirements-aphyt.txt), GPLv2), selectable in **HMI Designer** or `--backend aphyt`

> **Safety & Warranty Disclaimer:** SoftHMI is an educational and bench commissioning desktop HMI — it is **not** a safety-rated controller (SIL/PL). Always maintain hardwired safety circuits (CN8 STO `SF1`/`SF2`, physical E-Stop, hardware limits) and safe torque limits (`60E0h`/`60E1h`) when operating live servo hardware. See [SECURITY.md](SECURITY.md).

---

## Screenshots (Simulation Mode)

### Motion Control & Live Hardware Mimic
![SoftHMI Motion Control](assets/screenshots/motion_control.png)

### Real-Time Telemetry & Multi-Axis Trend
![SoftHMI Telemetry & Trends](assets/screenshots/telemetry_trends.png)

### Dynamic Multi-Axis Overview
![SoftHMI Multi-Axis Overview](assets/screenshots/multi_axis_overview.png)

### 3-Axis Stage & Trajectory Visualizer
![SoftHMI 3-Axis Stage Visualizer](assets/screenshots/stage_visualizer.png)

---

## 1. Quick Start

### Option A — Standalone Windows Executables (No Python Required)
Run **`dist\SoftHMI.exe`** directly (or **`dist\SoftHMI-Lite.exe`** without bundled Qt Designer) for the main operator HMI, and **`dist\SoftHMI-USB.exe`** for standalone USB Direct & FINS-over-USB bench diagnostics.
- Place an edited `main_window.ui` or `styles.qss` in the same folder as `SoftHMI.exe` to customize the UI without rebuilding.
- Settings and motion presets are saved automatically to `softhmi_config.json` next to `SoftHMI.exe`.
- Recorded CSV telemetry logs are saved in `logs\telemetry_*.csv`.

### Option B — Python Development Environment
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py             # Main Operator HMI (Simulation / EtherNet/IP / FINS/UDP)
python usb_bench_main.py   # Standalone USB Direct & FINS-over-USB Bench Utility
```

Edit the layout visually in Qt Designer:
```powershell
.venv\Scripts\pyside6-designer.exe main_window.ui
```

---

## 2. Features & Safety
- **Two Tag Profiles:**
  - `Test Ladder (Section0)` *(default)* — matches Sysmac Studio `Section0` ladder variables (`mc_en`, `startpg`, `Lock1`, `pwr_Status`, `Pwr_Bsy`, `pwr_homed`, `Hm_D`, `mv_D`, etc.).
  - `Standard (HMI_*)` — structured `HMI_Cmd_*` / `HMI_Param_*` / `HMI_Act_*` / `HMI_Sts_*` naming.
- **Connection Mode Selector (`cbo_conn_mode`) & Simulation Mode:** Switch between `Simulation`, `EtherNet/IP (Native)`, and `EtherNet/IP (aphyt)` directly from the top toolbar (`chk_sim_mode` remains synced internally for backwards compatibility). Simulation Mode provides full offline motion physics (`MC_Power`, `MC_Home`, `MC_Stop`, `MC_MoveJog`, `MC_MoveRelative`, torque estimation, and fault injection buttons on Tab 3).
- **Motion Presets (`cbo_preset` / `btn_save_preset`):** Built-in presets including `Section0 Test (500k pls)` (`500000` distance, `500000` velocity = `3,000 RPM` cap, `500` accel/decel, `0` jerk).
- **Engineering Unit Scaling & 3,000 RPM Safety Cap:** Display and command in `pls`, `mm`, `deg`, or `rev` (default `1.0 pls/unit`, saved per unit in `softhmi_config.json`) while always transmitting native `pls` to the NJ301. Live equivalent **RPM** readouts appear next to Target Velocity (`lbl_target_vel_rpm`) and Actual Velocity (`lbl_actual_vel_rpm`) based on `Motor pls/rev` (`10,000` default), with a hard **3,000 RPM** velocity clamp for the `R88M-K20030H-BS2` motor.
- **Responsive Non-Fullscreen Layout:** Tab 1 uses a scrollable `QScrollArea` (`scroll_motion`) so controls never overlap in compact or non-fullscreen windows (`1024×720`) or Touchscreen Mode.
- **User-Friendly HMI Designer Studio (`HMI Designer` button):** Built-in no-code editor (`hmi_designer.py`) for themes (`Dark Slate`, `Omron NA-Soft Blue`, `High-Contrast Light`, `Control Room Amber`), font size & Touchscreen Mode, panel visibility, 2×2 card order, custom labels, and custom PLC-bound widgets (`Pilot Lamp`, `Toggle Button`, `Momentary Button`, `Numeric Readout`). Also includes one-click **Qt Designer (Advanced)** + **Reload UI** with automatic file-change detection.
- **Live Hardware Status Mimic (`HardwareTopologyWidget`):** Displays real-time NJ301-1100 PLC (`PWR/RUN/ERR/EIP`), EtherCAT (`ECAT OP/ERR`), Accurax G5 7-segment & LEDs (`--`/`bb`/`run`/`nrd`/`E.xx`, `MAIN/RDY/SVON/ALM/POT/NOT`), and `R88M-K20030H-BS2` motor state.
- **Motion Control, Travel Bar & Positioning Modes:** Toggle between **`Relative (MC_MoveRelative)`** and **`Absolute (MC_MoveAbsolute)`**, monitor live position against `±5,000,000 pls` software limits (`N_OT`/`P_OT`) on the linear `AxisTravelBarWidget`, or run multi-step recipes in **Sequence & Teach**.
- **Industrial Visuals & Lab Telemetry Tools:** Animated `ServoMotorGaugeWidget`, glowing circular pilot lamps, dual-Y-axis PyQtGraph trend with **Pause Trend**, **Peak Hold** (Velocity / RPM / Torque + Reset), **Export PNG**, **Load CSV** offline replay + interactive crosshair cursor, **Record CSV**, Tab 3 Function Block diagnostics, **Verify PLC Tags** in-app CIP audit (`tag_audit_dialog.py`), and Omron ErrorID decoder (`error_codes.py`).
- **Motion Sequence & Teach Tab (`Sequence & Teach`):** Build multi-step routines (`Home`, `MoveRelative`, `Dwell`, `WaitTag` with timeout, `JumpIf` conditional branch), load built-in **Classroom Demo Recipes** (`Single-Axis Indexing`, `3-Axis Pick & Place`, `Endurance Back-and-Forth`), **Teach Pos** from live axis position, run Single Cycle or **Loop**, and save/load JSON recipes (`sequence_runner.py`).
- **Sysmac `.smc2` Auto-Import & G5 Drive Parameters (`Load .smc2` / `Drive Params`):** Parse controller IP, EtherCAT node, `MC_Axis000` scaling/limits, and `Pn*` parameters directly from `.smc2` archives (`smc2_reader.py`), and compare against live drive values via the optional `EC_CoESDORead` CoE SDO mailbox (`HMI_SDO_*`).
- **Accurax G5 EtherCAT Commissioning Suite (`R88D-KN02H-ECT`):** Includes EtherCAT Drive Network Scanner (`drive_scanner_dialog.py`), Engineer-gated live CoE SDO Write / Config (`4100h`) / EEPROM Save (`1010:01`) / Factory Restore (`1011:01`), CiA 402/STO monitor & `10F3` Diagnosis History (`drive_diag_dialog.py`), Operating Modes / Dynamic Torque Limits / Backlash / Touch Probe, Servo Tuning & Vibration Suppression Assistant with live `60F4h` Following Error trend overlay (`tuning_dialog.py`), and Motor-Drive Pairing + `4102h` Abs Encoder & Preventive Maintenance Tracker (`maintenance_dialog.py`). Hardware & cable reference: [docs/HARDWARE_RESEARCH.md](docs/HARDWARE_RESEARCH.md).
- **English / Spanish (EN / ES) Localization:** Switch live between English and Español in **HMI Designer** (`i18n.py`), translating tabs, controls, custom widgets, Omron/G5 fault decoders, and exported HTML/Markdown reports.
- **Offline Commissioning, Profile Preview & Classroom Tools (Phase 9):**
  - **Bench Commissioning Wizard (`commissioning_dialog.py`):** 9-step checklist (CN8 STO, 24 VDC brake, one-click no-CN1 `3504=1` / `3400=0` disable, 30% safe torque limits `60E0`/`60E1`, live telemetry checks, and Markdown sign-off export).
  - **Motion Profile Preview (`profile_dialog.py`):** Pre-move Position / Velocity (RPM) / Inertial Torque calculator & 3-plot preview (Trapezoidal, Triangular, S-Curve) with `> 3,000 RPM` and torque warnings.
  - **Classroom Lab Exercises & Auto-Grader (`lab_exercises_dialog.py`):** 5 structured labs with live objective grading (`PASS` / `PENDING`) and EN/ES Markdown/HTML export.
  - **Pre-Transfer `.smc2` Safety Audit (`smc2_dialog.py` / `tools/smc2_tool.py audit`):** Checks archive XML integrity (including Sysmac v1.60 `[SLWD` entries), published globals, unsafe `100000000.0` literals, `Hm_D` / `HMI_Cmd_*` rung hazards, swapped `mv_Actv`/`mv_Bsy` pins, and motor-drive pairing.
- **Dynamic Multi-Axis Support (`MC_Axis000..N`):** Switch active axis via `cbo_active_axis`, open **All Axes...** (`MultiAxisOverviewDialog`) for simultaneous multi-axis live cards + **STOP ALL** / **SERVO OFF ALL**, inspect live 2D/3D paths in **Stage View...** (`StageVisualizerDialog`, `Top X-Y` / `Side X-Z` / `Isometric 3D` with planned sequence waypoints), and run multi-axis `SequenceStep(axis_id=...)` recipes.
- **In-App FINS Diagnostics (`FinsDiagDialog`):** Query NJ301 CPU mode (`RUN`/`MONITOR`/`PROGRAM`), PLC clock, error log, and `DM`/`CIO`/`WR`/`HR` memory over **Ethernet FINS/UDP** (`9600/UDP`) from Tab 3 (`FINS Info`) in `SoftHMI.exe` without blocking the UI. For **Direct USB (`NSX_CUSB`)** FINS diagnostics, use the standalone `SoftHMI-USB.exe` utility (`usb_bench_main.py`), keeping `SoftHMI.exe` 100% USB-free.
- **USB Direct Bench Utility (`SoftHMI-USB.exe` / `usb_bench_main.py` / `tools/usb_direct_tool.py`):** Standalone Windows SetupAPI/CfgMgr32 discovery (`VID_0590`), driver health check (`PTUDS7`, `NSX_CUSB`, `WinUSB`), hot-plug auto-refresh, offline **Mock USB Bench** simulation, searchable G5 `Pn*` editor, live G5 CN7 status/alarm history, visual `.smc2`/backup diff preview, CN1-disable & 30% torque-cap bench presets, 3-drive clone workflow, PLC EtherNet/IP IP recovery + USB FINS (`NSX_CUSB`) diagnostics, and hex/IOCTL trace logging (`--trace`). Proprietary Omron USB drivers are installed separately from Omron and never bundled.
- **Persistent Alarm History & Acknowledge Workflow:** Persists alarms to `logs/alarm_history.json` (`alarm_manager.py`), exports CSV/JSON, and enforces **`Require Ack`** before `MC_Reset` when enabled.
- **User Roles & Release Packaging:** Switch between **`Operator`**, **`Instructor`**, and **`Engineer`** roles via the toolbar role button (`user_roles.py`, Instructor/Engineer PINs configurable in **HMI Designer**). Use **Export Setup...** / **Import Setup...** in **HMI Designer** to copy configs between lab PCs, or run `.\scripts\package_release.ps1` to generate `release\SoftHMI_Release_<date>.zip`.
- **Safety Fail-Safes:**
  - Press **`Esc`** anytime while connected for instant `MC_Stop`.
  - Window focus loss (`WindowDeactivate`) automatically releases `HMI_Cmd_JogFwd` and `HMI_Cmd_JogRev`.
  - PLC watchdog (`HMI_Heartbeat` / `HMI_Sts_WdTrip`), PLC travel clamp (`HMI_Sts_TravelBlocked`), hardwired E-Stop status (`HMI_Sts_EStop`), and parameter write readback verification (`PARAM` mismatch warnings).

---

## 3. Sysmac Studio v1.30 Setup & Pre-Flight Check
1. Import or paste [sysmac_plc/TestLadder_GlobalVariables.tsv](sysmac_plc/TestLadder_GlobalVariables.tsv) into **Global Variables** with **Network Publish = `Publish Only`**.
2. Follow [sysmac_plc/Section0_Ladder_Guide.md](sysmac_plc/Section0_Ladder_Guide.md) to update your `Section0` Ladder (or use [sysmac_plc/HMI_Interface.st](sysmac_plc/HMI_Interface.st) in a periodic ST POU), build (`F7`), transfer to the NJ301-1100, and switch to **RUN**.
3. Follow [sysmac_plc/Commissioning_Checklist.md](sysmac_plc/Commissioning_Checklist.md) and run the read-only tag pre-flight checker before launching the full HMI against hardware:
   ```powershell
   .venv\Scripts\python.exe tools\plc_tag_checker.py --ip 192.168.250.1 --profile "Test Ladder (Section0)" --backend native_cip
   ```

---

## 3b. Offline & Diagnostic CLI Tools (`tools/`)

See [tools/README.md](tools/README.md) for the full command reference. `.smc2` projects are Sysmac Studio archives containing project metadata, variable tables, and program bodies. Archive-editing commands require a separate output path and leave the source archive unchanged:

```powershell
.venv\Scripts\python.exe tools\smc2_tool.py info   project.smc2
.venv\Scripts\python.exe tools\smc2_tool.py catalog "SMC2 samples" --latest-only --verify
.venv\Scripts\python.exe tools\smc2_tool.py catalog "SMC2 samples" --latest-only --audit
.venv\Scripts\python.exe tools\smc2_tool.py list   project.smc2 --scope local
.venv\Scripts\python.exe tools\smc2_tool.py sync   project.smc2 --tsv sysmac_plc\TestLadder_GlobalVariables.tsv -o project_synced.smc2
.venv\Scripts\python.exe tools\smc2_tool.py build-ladder baseline.smc2 --template 3wire-servo -o project_ladder.smc2
.venv\Scripts\python.exe tools\smc2_tool.py export-ld project.smc2 Program0 --format svg -o Program0.svg
.venv\Scripts\python.exe tools\smc2_tool.py export-code project.smc2 -o exported_code --st-ext .st
.venv\Scripts\python.exe tools\smc2_tool.py verify project.smc2 project_synced.smc2
.venv\Scripts\python.exe tools\smc2_tool.py audit  project_synced.smc2
.venv\Scripts\python.exe tools\smc2_tool.py gen-multiaxis --axes 3 -o sysmac_plc\MultiAxis_3Axes_GlobalVariables.tsv
.venv\Scripts\python.exe tools\fins_diag_tool.py --ip 192.168.250.1 --status --clock --errors
.venv\Scripts\python.exe tools\usb_direct_tool.py scan
.venv\Scripts\python.exe tools\usb_direct_tool.py driver-check
```

`sync` publishes TSV variables as globals (`Publish Only`); `add-var`, `remove-var`, `publish`, and `unpublish` manage individual variables; `list-pous`, `export-st`, `sync-st`, `add-st-pou`, and `set-task` inspect, update, create, and assign ST POUs; `list-axes`, `set-axis`, and `add-axis` inspect, configure, and clone axes; `export-ld --format svg` and `export-code` export Ladder diagrams as standalone SVGs (via `tools/smc2_svg.py`) and project-wide ST/SVG dumps with `index.md`; `check-contract` validates published globals against SoftHMI tag profiles, `diff` compares `.smc2` archives semantically, and `sim3d` inspects embedded 3D simulation metadata read-only without decompressing CAD meshes; and `add-ld-pou` / `build-ladder` create or replace Ladder sections. Add `--dry-run` to supported preview operations. Always retain the original and open generated archives in Sysmac Studio for inspection and `F7`; offline archive checks are not a controller build. For details, see [`docs/SMC2_TOOL.md`](docs/SMC2_TOOL.md), [the ST guide](docs/SMC2_ST_AGENT_GUIDE.md), and [the LD generation specification](docs/SMC2_LADDER_SPEC.md).

## 4. Testing & Rebuilding `SoftHMI.exe`
```powershell
# Lint & full pytest suite (30s per-test / 180s suite watchdogs via tests/conftest.py + --durations=5)
.venv\Scripts\ruff.exe check .
$env:QT_QPA_PLATFORM='offscreen'
.venv\Scripts\python.exe -m pytest -q
# Override watchdogs if needed: --test-timeout=60 --suite-timeout=300 (or 0 to disable)

# Rebuild full dist\SoftHMI.exe, Lite, or standalone SoftHMI-USB.exe (close any running exe first!)
# Timers: -BuildTimeoutSec 300 (5 min), -SmokeTimeoutSec 45 (45 s), plus -TestTimeoutSec 180 in scripts\package_release.ps1
.\scripts\build_exe.ps1
.\scripts\build_exe.ps1 -Lite
.\scripts\build_exe.ps1 -UsbBench

# Faster development onedir builds (folder output; do not use these for release packaging)
.\scripts\build_exe.ps1 -Dev
.\scripts\build_exe.ps1 -Lite -Dev
.\scripts\build_exe.ps1 -UsbBench -Dev

# Package tested release archives into release\
.\scripts\package_release.ps1
.\scripts\package_release.ps1 -Lite
.\scripts\package_release.ps1 -UsbBench
```

`-Dev` builds to `dist\SoftHMI\SoftHMI.exe`, `dist\SoftHMI-Lite\SoftHMI-Lite.exe`, or `dist\SoftHMI-USB\SoftHMI-USB.exe`. The default commands above continue to produce single-file executables for release packaging.

---

## 4b. Repository Layout
- `main.py`, `main_window.ui`, `styles.qss` — main operator HMI entrypoint and Qt Designer UI/stylesheet (`SoftHMI.exe`)
- `usb_bench_main.py` — standalone USB Direct & FINS-over-USB bench utility entrypoint (`SoftHMI-USB.exe`, zero `pyqtgraph`/`numpy`/CIP imports)
- [`src/`](src/) — core Main HMI Python modules (CIP/FINS/UDP transports, motion simulator, PySide6 dialogs, i18n, safety/role policy)
- [`src_usb/`](src_usb/) — isolated USB Direct & G5 CN7 / `NSX_CUSB` bench modules (`usb_discovery.py`, `usb_transport.py`, `g5_usb_direct.py`, `plc_usb_direct.py`, `usb_direct_dialog.py`, `usb_direct_panels.py`, `winusb_installer.py`)
- [`tools/`](tools/README.md) — standalone CLI tools (`plc_tag_checker.py`, `smc2_tool.py` shim + `smc2/` package, `gen_f7_validation_samples.py`, `fins_diag_tool.py`, `usb_direct_tool.py`) and the `smc2_svg.py` Ladder SVG renderer module
- [`sysmac_plc/`](sysmac_plc/README.md) — Sysmac Studio Ladder/ST guides and `Publish Only` Global Variable TSVs
- `SMC2 samples/` — reference Sysmac Studio `.smc2` archives
- [`scripts/`](scripts/build_exe.ps1) — Windows PyInstaller build (`SoftHMI.spec`, `SoftHMI-USB.spec`, `build_exe.ps1`), `fetch_libwdi.py`, and release packager (`package_release.ps1`)
- [`docs/`](docs/HARDWARE_RESEARCH.md) — `HARDWARE_RESEARCH.md`, `SMC2_TOOL.md`, `SMC2_LADDER_SPEC.md`, `SMC2_ST_AGENT_GUIDE.md`, `WINUSB_SETUP.md`, `TODO.md`, and `TODO-full-history.md`
- `tests/` — offline `pytest` suite (Simulation Mode + loopback CIP/FINS/USB mocks)
- [CHANGELOG.md](CHANGELOG.md) — versioned release history
- [CONTRIBUTING.md](CONTRIBUTING.md) — contributor setup and PR checklist

---

## 5. License, Credits, AI Notice & Trademarks
- **License:** [MIT License](LICENSE)
- **Third-Party Notices:** [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) (`PySide6` LGPLv3, `pyqtgraph` MIT, `numpy` BSD-3-Clause; optional `aphyt` GPLv2 is unbundled via [requirements-aphyt.txt](requirements-aphyt.txt))
- **Security & Safety Policy:** [SECURITY.md](SECURITY.md)

### AI-Assisted Development
SoftHMI was developed, tested, and documented with the assistance of AI coding tools under human direction, review, and physical bench validation. Always review the code and validate behavior in Simulation Mode before operating live hardware.

### Credits & Reference Projects
- **Core Stack:** [PySide6](https://doc.qt.io/qtforpython-6/) (LGPLv3), [PyQtGraph](https://www.pyqtgraph.org/) (MIT), [NumPy](https://numpy.org/) (BSD-3-Clause), and [PyInstaller](https://pyinstaller.org/) (build tool).
- **EtherNet/IP CIP Reference:** [`aphyt`](https://github.com/aphyt/aphytcomm) by Joseph Ryan (GNU GPLv2, kept optional and unbundled in [requirements-aphyt.txt](requirements-aphyt.txt)), referenced for Omron NJ/NX CIP compatibility analysis. SoftHMI's default `NativeCipTransport` (`native_cip.py`) is an independent pure-Python implementation using only `socket` and `struct`.
- **Standards & Documentation Referenced:** ODVA EtherNet/IP™ / CIP™, CiA 402 (CANopen over EtherCAT®), PLCopen Motion Control, Omron FINS, and Omron *W508* / *I576* manuals (referenced for interoperability only; no vendor manuals or drivers are redistributed).

### Trademarks & Non-Affiliation
SoftHMI is an independent open-source educational project and is **not** affiliated with, endorsed by, or sponsored by OMRON Corporation, Beckhoff Automation GmbH, Panasonic Corporation, ODVA, Inc., The Qt Company Ltd., or Microsoft Corporation. **OMRON**, **SYSMAC**, **Sysmac Studio**, **NA-Soft**, **CX-Drive**, **Accurax G5**, and **FINS** are trademarks of OMRON Corporation; **EtherCAT®** is a registered trademark licensed by Beckhoff Automation GmbH; **EtherNet/IP™** and **CIP™** are trademarks of ODVA, Inc.; **MINAS** is a trademark of Panasonic Corporation; **Qt®** and **PySide** are trademarks of The Qt Company Ltd.; **Windows®** is a trademark of Microsoft Corporation. Model numbers (e.g., `NJ301-1100`, `R88D-KN02H-ECT`, `R88M-K20030H-BS2`) are cited strictly for technical identification. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
