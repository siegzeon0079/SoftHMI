# Changelog

All notable changes to **SoftHMI** are documented in this file.

## Unreleased (v1.6.0-dev)

### Features & Public Release Preparation
- **USB Direct Tool (Phase 13.1–13.5)** ([usb_discovery.py](src/usb_discovery.py), [usb_transport.py](src/usb_transport.py), [g5_usb_direct.py](src/g5_usb_direct.py), [plc_usb_direct.py](src/plc_usb_direct.py), [usb_direct_dialog.py](src/usb_direct_dialog.py), [tools/usb_direct_tool.py](tools/usb_direct_tool.py)): Added Windows SetupAPI/CfgMgr32 Omron USB discovery (`VID_0590`), pluggable Win32/PyUSB/Mock transports, read-only bench probe, standalone G5 CN7 `Pn*` parameter dump into `DriveSnapshot`, FINS-over-USB PLC diagnostics, and Engineer-gated `UsbDirectDialog` (`1024×720` EN/ES). Hardware USB writes remain locked OFF until Phase 13.6 live bench trace verification.
- **MIT Licensing & Zero-Dependency Default CIP Backend** ([LICENSE](LICENSE), [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), [SECURITY.md](SECURITY.md), [plc_transport.py](src/plc_transport.py)): Switched default PLC backend to `NativeCipTransport`, moved GPLv2 `aphyt` to optional [requirements-aphyt.txt](requirements-aphyt.txt) and excluded it from [SoftHMI.spec](scripts/SoftHMI.spec), added industrial safety/warranty notices, and fixed public documentation links.
- **G5 USB CN1-Disable Bench Helper & Release Automation (Phase 13.7)** ([g5_usb_direct.py](src/g5_usb_direct.py), [usb_direct_dialog.py](src/usb_direct_dialog.py), [tools/usb_direct_tool.py](tools/usb_direct_tool.py), [.github/workflows/release.yml](.github/workflows/release.yml)): Added `apply_no_cn1_preset()` (`3504h=1`, `3400h–3407h=0`, `3410h=0`, optional `6065h=2097152`, EEPROM save + Config) and `restore_snapshot()` with auto-backup and Servo-OFF/`allow_hardware_writes` interlocks, `g5-disable-cn1` CLI subcommand, EN/ES `UsbDirectDialog` controls, and tag-triggered Windows release workflow.
- **Bench Usability, In-App FINS & 3-Axis Stage Visualizer (Phase 15.1–15.3)** ([tools/usb_direct_tool.py](tools/usb_direct_tool.py), [fins_diag_dialog.py](src/fins_diag_dialog.py), [stage_visualizer.py](src/stage_visualizer.py), [stage_visualizer_dialog.py](src/stage_visualizer_dialog.py)): Added `g5-restore` CLI & `UsbDirectDialog` snapshot restore, non-modal `FinsDiagDialog` (async `QThread` FINS/UDP CPU status, clock, error log, and `DM`/`CIO`/`WR`/`HR` memory viewer), and `StageVisualizerDialog` (`Top X-Y`, `Side X-Z`, `Isometric 3D` live trajectory canvas).

## v1.5.0 — 2026-12-15

### Features (Phase 11 — Native Pure-Python Sync CIP Transport)
- **Pluggable `PlcTransport` & `NativeCipTransport`** ([plc_transport.py](src/plc_transport.py), [native_cip.py](src/native_cip.py)):
  - Added zero-dependency synchronous EtherNet/IP CIP transport (`socket`/`struct`, `44818/TCP`) implementing `RegisterSession` (`0x65`), `UnregisterSession` (`0x66`), `SendRRData` (`0x6F`), Omron NJ301 Tag Name Server discovery (`0x6A` / `0x5F` `GET_INSTANCE_LIST_EX2` + `0x01`), `0x4C`/`0x4D` Read/Write Tag (with 2-byte Omron `BOOL` layout), and `0x0A` Multiple Service Packet batching under the 502-byte UCMM budget (`0x1E` partial error isolation + `0x02` bounded retry).
  - Added Engineer-gated **PLC Transport Backend** selector in [hmi_designer.py](src/hmi_designer.py) (`aphyt` default or `native_cip`), persisted `"connection_backend"` in [config_manager.py](src/config_manager.py), `--backend` flag in [tools/plc_tag_checker.py](tools/plc_tag_checker.py), and an in-process `MockNJ301CipServer` loopback test suite ([tests/test_native_cip.py](tests/test_native_cip.py), [tests/test_plc_transport.py](tests/test_plc_transport.py)).

### Features (Phase 12 — Dynamic 3-Axis Live Control, Dashboard & PLC Templates)
- **Simultaneous Live Multi-Axis Polling & G5 Status Parity** ([plc_worker.py](src/plc_worker.py), [sdo_mailbox.py](src/sdo_mailbox.py), [axis_manager.py](src/axis_manager.py)): Polls summary status for all configured axes simultaneously (`0x0A` batched on `NativeCipTransport`, round-robin on `aphyt`), resolves `HMI_Act_FollowErr` and optional live G5 status tags per axis prefix, and caches live SDO diagnostics (`4000h` `TLIMT`, `603Fh`, `6060h`/`6061h`).
- **Dynamic Multi-Axis Overview Dialog & Multi-Axis Sequences** ([multi_axis_dialog.py](src/multi_axis_dialog.py), [ui_axis.py](src/ui_axis.py), [sequence_runner.py](src/sequence_runner.py)): Added non-modal N-axis overview cards with per-axis Servo/Home/Stop/Select, global **STOP ALL** / **SERVO OFF ALL** bar controls, Tab 2 **All Axes Vel** multi-axis velocity overlay curves, and optional per-step `axis_id` routing in `SequenceRunner`.
- **Read-Only FINS/UDP Diagnostic Complement** ([fins_diag.py](src/fins_diag.py), [tools/fins_diag_tool.py](tools/fins_diag_tool.py)): Added optional zero-dependency FINS/UDP (`9600/UDP`) diagnostic client and CLI for tagless CPU mode/status (`0601`), clock (`0701`), error log (`2102`), and `DM`/`CIO`/`WR`/`HR` memory reads (`tests/test_fins_diag.py`).
- **3-Axis Sysmac PLC Templates & TSV Generator** ([sysmac_plc/FB_HMI_Axis.st](sysmac_plc/FB_HMI_Axis.st), [sysmac_plc/HMI_MultiAxis_3Axes_Example.st](sysmac_plc/HMI_MultiAxis_3Axes_Example.st), [tools/smc2_tool.py](tools/smc2_tool.py)): Added reusable W508 `FB_HMI_Axis` Function Block ST template, 3-axis POU example, and `smc2_tool.py gen-multiaxis --axes 3`.

### Security, Safety & Engineering (Phase 10 Waves 1–3)
- **Safety & Concurrency:** Atomic move/jog parameter writes with readback verification, Jog release on hide/disable/focus-out, bounded reconnect backoff with queue draining, `QThread`-based async tag audit, `PBKDF2-HMAC` PIN hashing with stripped bundle exports, `HMI_Interface.st` `R_TRIG` edge gating & `sdoBuf := 0` zeroing, modular splits (`tag_profiles.py`, `motion_simulator.py`, `sdo_mailbox.py`, `drive_params_dialog.py`, `ui_units.py`, `ui_customization.py`, `ui_smc2_drives.py`), and GitHub Actions Windows CI (`.github/workflows/ci.yml`).

### Features (Phase 9 — HMI Commissioning & Classroom Tools)
- **First-Power-Up Bench Commissioning Wizard** ([commissioning_wizard.py](src/commissioning_wizard.py), [commissioning_dialog.py](src/commissioning_dialog.py)): 9-step bench checklist (CN8 STO, 24 VDC brake, one-click no-CN1 `3504=1` / `3400=0` disable, pairing check, 30% safe torque limits `60E0`/`60E1`, live telemetry checks, and Markdown sign-off export).
- **Motion Profile Calculator & Preview** ([motion_profile.py](src/motion_profile.py), [profile_dialog.py](src/profile_dialog.py)): Pre-move Position / Velocity (RPM) / Inertial Torque calculator and 3-plot PyQtGraph preview (Trapezoidal, Triangular, S-Curve) with `> 3,000 RPM` and rated-torque warnings (`btn_profile_preview`).
- **Classroom Lab Exercises & Auto-Grader** ([lab_exercises.py](src/lab_exercises.py), [lab_exercises_dialog.py](src/lab_exercises_dialog.py)): 5 structured labs with live telemetry/event objective grading (`PASS` / `PENDING`), EN/ES localization, and Markdown/HTML submission export (`btn_lab_exercises`).
- **Offline `.smc2` Pre-Transfer Safety Audit** ([tools/smc2_tool.py](tools/smc2_tool.py), [smc2_dialog.py](src/smc2_dialog.py)): Added `audit` CLI subcommand and **Pre-Transfer Audit** button in `Smc2ImportDialog` checking archive XML integrity (including Sysmac v1.60 `[SLWD` entries), published globals, unsafe `100000000.0` literals, `Hm_D` / `HMI_Cmd_*` rung hazards, swapped `mv_Actv`/`mv_Bsy` pins, and motor-drive pairing.

### Live Hardware & Engineering Fixes
- **Live NJ301-1100 CIP Compatibility** ([aphyt_patch.py](src/aphyt_patch.py), [plc_worker.py](src/plc_worker.py), [tools/plc_tag_checker.py](tools/plc_tag_checker.py), [tag_audit_dialog.py](src/tag_audit_dialog.py), [main.py](main.py), [ui_motion.py](src/ui_motion.py)):
  - Patched upstream `aphyt` with a per-loop `asyncio.Lock` and enforced 3 s TCP connect / 5 s CIP reply timeouts so `CONNECTING...` never hangs or crashes across reconnects.
  - Added `_cip_to_int()` to decode `aphyt` 2-byte little-endian `bytes` returned for IEC `WORD` tags (`HMI_Sts_ErrorID`, `pwr_ErrID`, `Hm_ErrID`, `mv_ErrID`) and case-insensitive canonical CIP tag resolution (**48/48** verified live on `192.168.250.1`).
  - Added a 1.2 s pending-write holdoff on `mc_en`, `startpg`, and `pwr_Status` toggle buttons to prevent stale in-flight poll snap-back, 3×-decimated slow FB diagnostics, immediate write-queue wakeup, and readback warnings if a toggle fails to stick.
- **Upgraded Diagnostic Logging & Program Wiring Audit** ([app_logging.py](src/app_logging.py), [plc_worker.py](src/plc_worker.py), [ui_diagnostics.py](src/ui_diagnostics.py), [tools/smc2_tool.py](tools/smc2_tool.py)):
  - Added `SOFTHMI_LOG_LEVEL` / `SOFTHMI_LOG_CONSOLE` support, startup session banner, `sys.excepthook` / `threading.excepthook` crash logging (`logs/softhmi.log`), timed CIP command write + readback logging, PLC interlock/status edge-transition logging, slow-poll (>250 ms) warnings, and UI alarm mirroring to `softhmi.ui`.
  - Added `Program Tag Wiring Coverage` check to `tools/smc2_tool.py audit` alongside `fix-section0` surgical Rung 4/5 repair.
- **Test & Build Timers** ([tests/conftest.py](tests/conftest.py), [pyproject.toml](pyproject.toml), [build_exe.ps1](scripts/build_exe.ps1), [package_release.ps1](scripts/package_release.ps1)):
  - Added 30 s per-test and 180 s full-suite watchdog timers (`--test-timeout`, `--suite-timeout`), clean Qt top-level widget teardown on exit, and `--durations=5`.
  - Added `BuildTimeoutSec` (300 s), `SmokeTimeoutSec` (45 s), `TestTimeoutSec` (180 s), and an instant locked-exe pre-check (`FileShare.None`) before PyInstaller compiles.

## v1.3.0 — 2026-12-14

### Features
- **Accurax G5 EtherCAT Commissioning Suite (Phase 8.1–8.9):**
  - **G5 Catalog & Unit-Version Decoder** ([g5_catalog.py](src/g5_catalog.py)): Vendor/Product Code lookup (`0x00000006` -> `R88D-KN02H-ECT`), CoE Object Dictionary metadata, motor-drive pairing rules, and Ver. `1.0`/`2.0`/`2.1+` capability gating.
  - **EtherCAT Drive Network Scanner** ([drive_scanner.py](src/drive_scanner.py), [drive_scanner_dialog.py](src/drive_scanner_dialog.py)): Scans nodes `1–99` (`1018:01–04`, `1008`, `100A`, ESM state), detects replaced-drive serial mismatches, and supports one-click **Bind to Active Axis**.
  - **Live CoE SDO Write, EEPROM & Factory Restore** ([smc2_dialog.py](src/smc2_dialog.py), [HMI_Interface.st](sysmac_plc/HMI_Interface.st), [SDO_Mailbox_GlobalVariables.tsv](sysmac_plc/SDO_Mailbox_GlobalVariables.tsv)): Engineer-gated `EC_CoESDOWrite` mailbox with G5 attribute interlocks (`A`/`B`/`C`/`D`), readback verification, Config Apply (`4100h`), EEPROM Save (`1010:01`), and double-confirmed Factory Restore (`1011:01`).
  - **CiA 402 / STO Monitor & `10F3` Diagnosis History** ([g5_decoders.py](src/g5_decoders.py), [drive_diag_dialog.py](src/drive_diag_dialog.py), [error_codes.py](src/error_codes.py)): Live `6041h` Statusword, `4000h` Statusword 1, `60FDh` Digital Inputs + `STO` badge in `HardwareTopologyWidget`, 14-entry `10F3` history, `4001h` `Main.Sub` errors, amber G5 warnings (`A0`–`B2`), `2100h` Clear History, and `4107h` Drive Error Reset.
  - **Operating Modes, Torque Limits, Software Limits, Backlash & Touch Probe:** Mode/Homing config (`6060h`/`6098h`/`6099h`), Forward/Reverse Torque Limits (`60E0h`/`60E1h`) with `TLIMT` pill, Drive Software Limits (`607Dh`/`3801h`) mismatch check, Backlash Compensation (`3704`–`3706h`), and Touch Probe 1/2 (`60B8`–`60BDh`).
  - **Servo Tuning & Vibration Suppression Assistant** ([g5_tuning.py](src/g5_tuning.py), [tuning_dialog.py](src/tuning_dialog.py)): Guided Realtime Autotuning (`Pn002`–`Pn004`), Manual Gains (`Pn100`–`Pn102`), Notch/Adaptive/Damping filters (`3200`–`3217h`), Disturbance Observer (`3623`–`3624h`), Friction Comp (`3607`–`3609h`), automatic pre-tuning backup snapshots, and live `60F4h` Following Error trend overlay (`chk_show_follow_err`).
  - **Motor-Drive Pairing, Abs Encoder Setup (`4102h`) & Preventive Maintenance Tracker** ([maintenance_tracker.py](src/maintenance_tracker.py), [maintenance_dialog.py](src/maintenance_dialog.py)): Pairing validation in `.smc2` import & scanner, `4102h` Servo-OFF interlocked reset, `R88A-BAT01G` battery guide, i576 Section 12-5 component life tracking persisted in `softhmi_config.json`, and Maintenance Summary in Lab Reports.
  - **Hardware & Wiring Reference:** Added [Research.md](docs/HARDWARE_RESEARCH.md) for `R88D-KN02H-ECT` + `R88M-K20030H-BS2`.
- **English / Spanish Localization (Phase 7):** Pure-Python [i18n.py](src/i18n.py), persisted `"language"` config, live `English / Español` switcher in `HmiDesignerDialog`, localized main UI, custom painted widgets, Omron/G5 error codes, dialog titles, and HTML/Markdown reports (`tests/test_i18n.py`, `1024×720` verified).
- **Sysmac Studio Prep:** Added `HMI_Sts_EStop` to [TestLadder_GlobalVariables.tsv](sysmac_plc/TestLadder_GlobalVariables.tsv) and copy-paste TSV tables ([HMI_Interface_Internals.tsv](sysmac_plc/HMI_Interface_Internals.tsv), [HMI_Interface_Externals.tsv](sysmac_plc/HMI_Interface_Externals.tsv)); verified `pruebaplc_synced.smc2` builds with **61** `Publish Only` globals and `0 Errors` in Sysmac Studio v1.30.

## v1.1.0 — 2026-12-14

### Features
- **Multi-Axis Support (`MC_Axis000..N`):** Added `cbo_active_axis` selector bar, `AxesConfigDialog` ([axis_dialog.py](src/axis_dialog.py)), per-axis tag prefix resolution ([axis_manager.py](src/axis_manager.py)) keeping shared station interlocks unprefixed, per-axis unit scaling / travel limits / motion presets, independent multi-axis `MotionSimulator` (`MultiAxisSimulator` in [plc_worker.py](src/plc_worker.py)), `.smc2` multi-axis & per-node drive auto-import, and axis-aware `Verify PLC Tags`.
- **Live PLC Tag Watch & Symbol Browser:** Added non-modal `TagWatchDialog` ([tag_watch_dialog.py](src/tag_watch_dialog.py)) via Tab 3 `Tag Watch` (`btn_tag_watch`) with CIP/simulator symbol discovery, filtering, 100 ms live value + delta tracking, persisted `watch_tags`, CSV export, and Engineer-gated writes/BOOL toggles logged to Alarm History.
- **Drive Parameter Snapshots & Diff:** Added [drive_snapshots.py](src/drive_snapshots.py) and upgraded `DriveParamsDialog` ([smc2_dialog.py](src/smc2_dialog.py)) with category filtering, JSON snapshot save/load, snapshot/project `.smc2` diff comparison, and Markdown commissioning diff export.
- **One-Click Lab Report Generator:** Added [lab_report.py](src/lab_report.py) and Tab 2 `Lab Report` (`btn_export_report`) exporting self-contained HTML5 (with embedded base64 trend PNG) or Markdown lab reports combining hardware info, peaks, sequence steps, and alarm history.

## v1.0.0 — 2026-12-13

### Safety & PLC Logic
- **PLC Watchdog & Travel Clamp** ([plc_worker.py](src/plc_worker.py), [HMI_Interface.st](sysmac_plc/HMI_Interface.st)): `HMI_Heartbeat` (100 ms), 1 s PLC-side timeout stopping the axis and clearing stale commands, `MAX_VEL` / `TRAVEL_LIMIT` clamping, and `HMI_Sts_WdTrip` / `HMI_Sts_TravelBlocked` flags (drafted offline; hardware verification pending).
- **Hardwired E-Stop Status (`HMI_Sts_EStop`):** Read-only safety relay status reflected in the fault banner, `HardwareTopologyWidget` (`ES` / `E-STOP`), `ESTOP` alarm log entries, and `SequenceRunner` fault abort (`Sim: E-Stop` button for offline testing).
- **Omron W508 ST Audit:** Removed invalid `MC_MoveJog` `Jerk`/`InVelocity` pins and blank `=> ,` ST outputs, qualified `_eMC_BUFFER_MODE#_mcAborting` / `_eMC_DIRECTION#_mcNoDirection`, and fixed `mvr.Execute` (`HMI_Cmd_MoveRel` only).
- **Parameter Write Readback Verification:** `PlcWorker` reads back `HMI_Param_*` writes and raises `PARAM` mismatch alarms if the PLC returns a different value.

### Features
- **Sysmac Project (`.smc2`) Auto-Import & Drive Parameters** ([smc2_reader.py](src/smc2_reader.py), [smc2_dialog.py](src/smc2_dialog.py)): Offline parsing of NJ301 IP/model, EtherCAT node, `MC_Axis000` scaling/limits, tag readiness, and Accurax G5 `Pn*` parameters, plus on-demand live CoE SDO readback (`EC_CoESDORead` mailbox) with `MATCH` / `MISMATCH` highlighting and CSV export.
- **Persistent Alarm History & Acknowledge Workflow** ([alarm_manager.py](src/alarm_manager.py)): Atomic JSON persistence (`logs/alarm_history.json`), CSV/JSON export, `Require Ack` reset interlock, `Ack Selected`, and `Ack All`.
- **User Roles** ([user_roles.py](src/user_roles.py), [ui_admin.py](src/ui_admin.py)): Three-tier `Operator` / `Instructor` / `Engineer` role switching with configurable Instructor & Engineer PINs.
- **Extended Sequence & Teach** ([sequence_runner.py](src/sequence_runner.py), [ui_sequence.py](src/ui_sequence.py)): Added `WaitTag` (with timeout) and `JumpIf` conditional branching alongside `MoveRelative`, `Home`, and `Dwell`.

### Engineering & Packaging
- **Sysmac `.smc2` Offline Variable Sync Tool** ([tools/smc2_tool.py](tools/smc2_tool.py)): Promotes POU locals to `VAR_EXTERNAL` + `PublicationOnly` globals (`info` / `list` / `publish` / `sync` / `verify`).
- **Modular Mixin Architecture:** Extracted `ui_motion.py`, `ui_diagnostics.py`, `ui_telemetry.py`, `ui_sequence.py`, `ui_admin.py`, `app_paths.py`, `app_logging.py`, and `ui_constants.py`.
- **CI, Rotating Logs & Reconnect:** GitHub Actions Windows CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)), rotating `logs/softhmi.log`, and automatic PLC reconnect with exponential backoff.
- **Build Variants:** Added `.\build_exe.ps1 -Lite` (`dist/SoftHMI-Lite.exe`) excluding Qt Designer binaries alongside full `dist/SoftHMI.exe`.
