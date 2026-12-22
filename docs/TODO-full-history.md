# SoftHMI Planning & Commissioning TODO

**Target System:** Omron NJ301-1100 (Sysmac Studio v1.30) + Accurax G5 EtherCAT Servo Drive (`R88D-KN02H-ECT`) + `R88M-K20030H-BS2` Motor  
**Protocol:** EtherNet/IP CIP Symbolic Tag Read/Write (zero-dependency `NativeCipTransport` `0x0A` batch default, or optional `aphyt` via `requirements-aphyt.txt`) + optional read-only FINS/UDP (`9600/UDP`) & USB Direct diagnostics  
**HMI Stack:** PySide6 + Qt Designer (`main_window.ui`) + PyQtGraph + QThread (100 ms poll)  
**HMI-First Focus:** SoftHMI is primarily a desktop HMI application that connects to any Omron NJ301-1100 exposing published global CIP variables (`Publish Only`). PLC-side ladder/ST additions are kept minimal and optional depending on which bench functions you drive from the HMI.  
**Background Tests & Tasks Rule:** Always set a reasonable timer/timeout (`NotificationTimeoutSeconds`, e.g., `120`–`180` s for full `pytest` runs, `60` s for targeted test files or builds) when launching background tests or long-running tasks. If a test runner prints its final summary (`passed`/`skipped`) and stalls on teardown, inspect its task log and terminate the hung process rather than waiting indefinitely.  
**Task Decomposition & Model Rule:** Always break tasks into smaller, atomic subtasks that can be completed by Gemini Hydrogen (`[Model: Gemini Hydrogen]`); only use Gemini Neon for high-level planning, complex debugging, or cross-cutting architecture when a task cannot be decomposed further.

---

## Phase 1: Starter Codebase & Offline Verification
- [x] Generate `requirements.txt` (`PySide6`, `pyqtgraph`, `numpy`, `aphyt`)
- [x] Generate `main_window.ui` (Qt Designer 4.0 XML with standard widgets, no custom plugins)
- [x] Generate `plc_worker.py` (`PlcWorker` 100 ms QThread + `MotionSimulator`)
- [x] Generate `styles.qss` (Dark industrial HMI theme)
- [x] Generate `main.py` (`QUiLoader` runtime loader + dual-axis PyQtGraph live trend)
- [x] Create Python virtual environment and install dependencies:
  ```powershell
  python -m venv .venv
  .venv\Scripts\Activate.ps1
  pip install -r requirements.txt
  ```
- [x] Launch HMI in **Simulation Mode** (verified headlessly via [tests/test_sim_mode.py](../tests/test_sim_mode.py)):
  - [x] `btn_servo_on` toggles `MC_Power` state and updates `lbl_sts_servo`
  - [x] `btn_jog_fwd` / `btn_jog_rev` move axis while held and stop on release
  - [x] `btn_move_rel` executes `MC_MoveRelative` using `spin_target_pos` & `spin_target_vel`
  - [x] `btn_home` returns axis to `0.00 mm` and sets `HOMED`
  - [x] `btn_stop` decelerates immediately and clears jogs
  - [x] Overtravel past `±5000 mm` triggers `lbl_fault_banner` (`0x5430`) and `btn_reset` clears it
  - [x] Tab 2 (`lcd_actual_pos`, `lcd_actual_vel`, `lcd_actual_torque`, `frame_trend_chart`) updates smoothly at 100 ms
- [ ] Open `main_window.ui` in `pyside6-designer` to confirm drag-and-drop editing works cleanly
  - [x] Verified `main_window.ui` is valid Qt Designer 4.0 XML with zero custom plugins and `designer.exe` present ([tests/test_estop_and_lite.py](../tests/test_estop_and_lite.py))

---

## Phase 2: Sysmac Studio v1.30 PLC Setup
- [x] *(Optional shortcut)* Pre-stage the 48 globals in your project offline: `python tools/smc2_tool.py sync project.smc2 --tsv sysmac_plc/TestLadder_GlobalVariables.tsv -o project_synced.smc2`, then open it in Sysmac Studio (verified in Sysmac Studio v1.30)
- [ ] **Option A (Keep `Section0` Ladder):** Follow [sysmac_plc/Section0_Ladder_Guide.md](../sysmac_plc/Section0_Ladder_Guide.md) and import all 48 Global Variables from [sysmac_plc/TestLadder_GlobalVariables.tsv](../sysmac_plc/TestLadder_GlobalVariables.tsv) (`Network Publish = Publish Only`)
- [x] **Option B (Structured Text POU):** Import [sysmac_plc/GlobalVariables_Sysmac.tsv](../sysmac_plc/GlobalVariables_Sysmac.tsv) (or [sysmac_plc/TestLadder_GlobalVariables.tsv](../sysmac_plc/TestLadder_GlobalVariables.tsv)) into **Sysmac Studio v1.30 -> Programming -> Data -> Global Variables** *(verified `TestLadder_GlobalVariables.tsv` + `SDO_Mailbox_GlobalVariables.tsv` in `pruebaplc_softhmi_ready.smc2`, 2026-12-17)*
- [x] Confirm **Network Publish** = `Publish Only` on every published variable so CIP can discover them via `update_variable_dictionary()` *(verified `63` published globals on live NJ301 `192.168.250.1` and in synced `.smc2` bench project)*
- [x] Create an `HMI_Interface` Structured Text POU in the Primary Periodic Task using [sysmac_plc/HMI_Interface.st](../sysmac_plc/HMI_Interface.st) (or update `Section0` per [sysmac_plc/Section0_Ladder_Guide.md](../sysmac_plc/Section0_Ladder_Guide.md)):
  - [x] Wire `MC_Power` (`Enable := HMI_Cmd_ServoOn AND NOT MC_Axis000.MFaultLvl.Active AND NOT MC_Axis000.DrvStatus.DrvAlarm`)
  - [x] Wire `MC_Reset` (`Execute := HMI_Cmd_Reset`)
  - [x] Wire `MC_Home` (`Execute := HMI_Cmd_Home`)
  - [x] Wire `MC_Stop` (`Execute := HMI_Cmd_Stop`)
  - [x] Wire `MC_MoveJog` (`PositiveEnable := HMI_Cmd_JogFwd`, `NegativeEnable := HMI_Cmd_JogRev`, `Velocity := MIN(500000.0, ABS(HMI_Param_TargetVel))`)
  - [x] Wire `MC_MoveRelative` (`Execute := HMI_Cmd_MoveRel`, `Distance := HMI_Param_TargetPos`, `Velocity := MIN(500000.0, ABS(HMI_Param_TargetVel))`)
  - [x] Map axis feedback members (`MC_Axis000.Act.Pos`, `MC_Axis000.Act.Vel`, `MC_Axis000.Act.Trq`, `MC_Axis000.DrvStatus.ServoOn`, `MC_Axis000.Details.Homed`, `MC_Axis000.Status.Discrete OR MC_Axis000.Status.Continuous OR Hm_bsy`, `MC_Axis000.MFaultLvl.Active`, `MC_Axis000.MFaultLvl.Code`) to `HMI_Act_*` and `HMI_Sts_*`
  - [x] Map G5 Drive alarm (`MC_Axis000.DrvStatus.DrvAlarm`) to `HMI_Sts_DriveFault`
- [x] Build (`F7` -> 0 Errors), Transfer to NJ301-1100, and switch PLC to **RUN** mode *(verified 0 Errors, transferred to `192.168.250.1`, `RUN` mode active, 2026-12-17)*

---

## Phase 3: Hardware Commissioning
Follow the full step-by-step [sysmac_plc/Commissioning_Checklist.md](../sysmac_plc/Commissioning_Checklist.md):
- [x] Confirm PC Ethernet NIC is on the same subnet as NJ301-1100 Built-in EtherNet/IP Port (default `192.168.250.1` / `255.255.255.0`) *(verified PC `192.168.250.52` ↔ PLC `192.168.250.1`, 1 ms RTT)*
- [x] Verify EtherCAT ring status for `R88D-KN02H-ECT` + `R88M-K20030H-BS2` is `OP` (Operational) in Sysmac Studio *(verified live `ECAT OP` + `SERVO ON` + `HOMED` on Node 2, 2026-12-17)*
- [x] Run read-only CIP pre-flight check: `.venv\Scripts\python.exe tools\plc_tag_checker.py --ip 192.168.250.1 --profile "Test Ladder (Section0)"` (verified **`48/48`** live!)
- [x] Select `EtherNet/IP (Native)` in `cbo_conn_mode`, enter NJ301 IP in `line_plc_ip`, click `btn_connect` *(verified live via `NativeCipTransport`, 2026-12-17)*
- [x] Verify `lbl_conn_status` turns green (`● CONNECTED`) and live `Act.Pos` / `Act.Vel` / `Act.Torque` stream at 100 ms *(verified live `32 ms` avg poll, `63` published globals, `0x0A` batching, and FINS/UDP `RUN`, 2026-12-17)*
- [ ] Perform low-speed (`<= 60 RPM`) jog & relative move test with physical E-Stop within reach *(initial shaft motion & `48/48` `Standard (HMI_*)` 3-wire live run verified on `192.168.250.1` 2026-12-18; 1-turn hand check for exact drive `pls/rev` pending)*

---

## Phase 4: Enhancements, Visual Assets & Packaging
- [x] Add industrial HMI assets (`assets/softhmi.ico`, 12 SVG button icons in `assets/icons/`, glowing pilot lamps, and animated `ServoMotorGaugeWidget`)
- [x] Add `Test Ladder (Section0)` tag profile matching the Sysmac Studio v1.30 `Section0` ladder (`mc_en`, `startpg`, `Lock1`, `pwr_Status`, `Pwr_Bsy`, `Hm_D`, `mv_D`, etc.) with [sysmac_plc/TestLadder_GlobalVariables.tsv](../sysmac_plc/TestLadder_GlobalVariables.tsv)
- [x] Add CSV telemetry recorder button (`btn_record_csv`) on Tab 2 for student lab reports
- [x] Add Tab 3 Function Block Diagnostics & Alarm History log (`tbl_alarm_log`) with Omron ErrorID decoder ([error_codes.py](../src/error_codes.py)) and Simulation Fault Injection toolbar
- [x] Add persistent JSON configuration & motion presets ([config_manager.py](../src/config_manager.py)) + safety fail-safes (`Esc` instant stop, focus-loss jog release)
- [x] Add Engineering Unit Scaling (`pls` / `mm` / `deg` / `rev` via [unit_scaler.py](../src/unit_scaler.py), default `1.0 pls/unit`, persisted per unit)
- [x] Bundle Qt Designer (`designer.exe`) into `dist/SoftHMI.exe` via [designer_launcher.py](../src/designer_launcher.py) and add user-friendly in-app **HMI Designer Studio** ([hmi_designer.py](../src/hmi_designer.py)) for no-code themes, touch mode, panel visibility, card order, labels, and custom PLC-bound widgets
- [x] Add live NJ301 PLC + EtherCAT + Accurax G5 Servo Drive hardware status mimic (`HardwareTopologyWidget` in [hmi_widgets.py](../src/hmi_widgets.py))
- [x] Add offline unit & mocked-`aphyt` PLC test suite ([tests/test_offline_suite.py](../tests/test_offline_suite.py)), read-only CIP tag pre-flight CLI ([tools/plc_tag_checker.py](../tools/plc_tag_checker.py)), and [README.md](../README.md)
- [x] Add live equivalent RPM readouts (`lbl_target_vel_rpm`, `lbl_actual_vel_rpm`), configurable `Motor pls/rev` (`spin_pulses_per_rev`, default `10,000`), and hard **3,000 RPM** safety cap for `R88M-K20030H-BS2`
- [x] Add non-fullscreen responsive scroll layout (`scroll_motion`) with zero-overlap geometry verification at 1024×720
- [x] Add offline Sysmac Studio `Section0` Ladder Edit Guide ([sysmac_plc/Section0_Ladder_Guide.md](../sysmac_plc/Section0_Ladder_Guide.md)) and First-Connection Commissioning Checklist ([sysmac_plc/Commissioning_Checklist.md](../sysmac_plc/Commissioning_Checklist.md))
- [x] Add Tab 2 Lab Telemetry Tools (`btn_pause_trend`, Peak Velocity/RPM/Torque hold + `btn_reset_peaks`, and `btn_export_chart` PNG snapshot)
- [x] Add Tab 4 Motion Sequence & Teach (`tab_sequence`, [sequence_runner.py](../src/sequence_runner.py), `Teach Pos`, single-cycle / `Loop`, JSON recipe save/load)
- [x] Add Classroom Operator Lock (`btn_operator_lock` with Instructor PIN) and Setup Bundle Export/Import in [hmi_designer.py](../src/hmi_designer.py) / [config_manager.py](../src/config_manager.py)
- [x] Add In-App **Verify PLC Tags** CIP pre-flight dialog ([tag_audit_dialog.py](../src/tag_audit_dialog.py)), Linear `AxisTravelBarWidget` + `MC_MoveAbsolute` mode, Tab 2 **Load CSV** replay + crosshair cursor, and [package_release.ps1](../scripts/package_release.ps1)
- [x] Package standalone Windows executable (`dist/SoftHMI.exe`) via [SoftHMI.spec](../scripts/SoftHMI.spec) and [build_exe.ps1](../scripts/build_exe.ps1) (verified via `--smoke-test`)
  - Note: Placing an edited `main_window.ui` or `styles.qss` in the same folder as `SoftHMI.exe` overrides the bundled files at runtime without rebuilding.

---

## Phase 5: Suggested Improvements

### Safety
- [x] Add PLC-side watchdog (drafted offline, **unverified on hardware**): HMI writes `HMI_Heartbeat` every 100 ms; PLC logic in [HMI_Interface.st](../sysmac_plc/HMI_Interface.st) section 0 stops the axis and clears jog/move commands after 1 s of stale heartbeat; simulator + pytest cover trip and safe recovery; HMI forces commands FALSE on every (re)connect
  - [ ] Verify on hardware (see Commissioning Checklist section 6a)
- [x] Enforce limits in the PLC too (drafted offline, **unverified on hardware**): velocity clamp (`MAX_VEL`) and `TRAVEL_LIMIT` check on jog / relative / absolute moves in [sysmac_plc/HMI_Interface.st](../sysmac_plc/HMI_Interface.st), `HMI_Sts_TravelBlocked` flag
  - [ ] Set `TRAVEL_LIMIT` / `MAX_VEL` to the real axis limits and verify on hardware
- [ ] Fix starter `.smc2` `Section0`: `mvr.Execute` is driven by `Hm_D` (auto-starts a move after homing) with hard-coded `Distance 100000000.0` / `Velocity 10000000.0`; all variables are local and `NoPublication` (see [Section0_Ladder_Guide.md](../sysmac_plc/Section0_Ladder_Guide.md) Step 2 and 3b)
  - [x] Offline fix drafted: [HMI_Interface.st](../sysmac_plc/HMI_Interface.st) and the ladder guide now trigger `mvr` from `HMI_Cmd_MoveRel` only
  - [ ] Apply the same edits to `Section0` in Sysmac Studio (variables can be pre-staged with `tools/smc2_tool.py sync`)
- [x] Keep E-Stop hardwired (not HMI-dependent) and display its state in the HMI ([HMI_Sts_EStop](../src/plc_worker.py): banner, `HardwareTopologyWidget` `ES` mimic, `ESTOP` alarm, sequence abort, `Sim: E-Stop` button; drafted offline)
  - [ ] Map physical safety relay / STO input to `HMI_Sts_EStop` on the real NJ301 (see [HMI_Interface.st](../sysmac_plc/HMI_Interface.st) Section 7)

### Engineering
- [x] Put project under git (repo exists with `origin`; `.gitignore` covers `build/`, `dist/`, `.venv/`, `__pycache__/`, `*.smc2`, `*.pdf`, `logs/`, `softhmi_config.json`, `.pytest_cache/`, `.ruff_cache/`; changes committed)
- [x] Split `main.py` into mixins: [ui_telemetry.py](../src/ui_telemetry.py), [ui_sequence.py](../src/ui_sequence.py), [ui_admin.py](../src/ui_admin.py), plus [app_paths.py](../src/app_paths.py) / [ui_constants.py](../src/ui_constants.py)
  - [x] Extracted motion-control and diagnostics handlers into [ui_motion.py](../src/ui_motion.py) and [ui_diagnostics.py](../src/ui_diagnostics.py)
  - [x] Verified GitHub Actions CI green on `windows-latest` (`49191552273`) and verified [HMI_Interface.st](../sysmac_plc/HMI_Interface.st) `HMI_*` tag parity against TSVs (`36/36`)
- [x] Add CI ([.github/workflows/ci.yml](../.github/workflows/ci.yml): Windows, offscreen Qt, `ruff check .` + `pytest`); run locally with `pip install -r requirements-dev.txt` then `python -m pytest -q`
- [x] Pin exact dependency versions in `requirements.txt`; dev tools in `requirements-dev.txt`
- [x] Add rotating log files ([app_logging.py](../src/app_logging.py) -> `logs/softhmi.log`) and automatic PLC reconnect with backoff (1 s to 10 s) in [plc_worker.py](../src/plc_worker.py); stale queued writes/pulses are discarded on reconnect
- [x] Add offline Sysmac project tool [tools/smc2_tool.py](../tools/smc2_tool.py) (`info` / `list` / `publish` / `sync` / `verify`; writes a new `.smc2`, edits variable tables only) with [tests/test_smc2_tool.py](../tests/test_smc2_tool.py)
  - [x] Opened `project_synced.smc2` in Sysmac Studio v1.30 (0 Errors / 0 Warnings on controller & program build); confirmed `NetworkPublication="PublicationOnly"` and regenerated with all 48 globals set to `PublicationOnly`
    - [x] Reopened regenerated `project_synced.smc2` in Sysmac Studio — confirmed all 48 globals show `Publish Only`
  - [ ] Ladder rewiring (`mvr.Execute`, `HMI_Param_*` inputs, watchdog) is still manual in Sysmac Studio
- [x] Fix malformed rows (extra column) for `HMI_Param_Accel/Decel/Jerk` in [TestLadder_GlobalVariables.tsv](../sysmac_plc/TestLadder_GlobalVariables.tsv); profile and TSV now both list 48 variables
- [x] Audit & fix [HMI_Interface.st](../sysmac_plc/HMI_Interface.st) and [Section0_Ladder_Guide.md](../sysmac_plc/Section0_Ladder_Guide.md) against Omron W508: removed invalid `Jerk`/`InVelocity` pins on `MC_MoveJog`, removed blank `=> ,` ST outputs, qualified `_eMC_BUFFER_MODE#_mcAborting` and `_eMC_DIRECTION#_mcNoDirection`, fixed `fbCoERead.Execute`, and noted W508 §3-141 `Status.ErrorStop` caveat on `MC_Stop`
- [x] Push local commits on `main` to `origin/main` to trigger GitHub Actions CI ([.github/workflows/ci.yml](../.github/workflows/ci.yml))

### Features
- [x] Persist alarm history to disk, add export, and an acknowledge-required workflow ([alarm_manager.py](../src/alarm_manager.py): `logs/alarm_history.json`, CSV/JSON export, `Require Ack` reset interlock, `Ack Selected` / `Ack All`)
- [x] Add user roles (operator / instructor / engineer) extending the operator lock ([user_roles.py](../src/user_roles.py), `RoleSwitchDialog` in [ui_admin.py](../src/ui_admin.py), Instructor/Engineer PINs in [hmi_designer.py](../src/hmi_designer.py))
- [x] Extend sequence editor: conditional steps, dwell steps, digital I/O waits ([sequence_runner.py](../src/sequence_runner.py) / [ui_sequence.py](../src/ui_sequence.py): `Dwell`, `WaitTag` with timeout, `JumpIf` conditional branching)
- [x] Verify parameter writes by reading back and flagging mismatches ([plc_worker.py](../src/plc_worker.py): `VERIFIED_PARAM_KEYS` readback + `param_write_mismatch` signal -> `PARAM` alarm & statusbar warning)
- [x] **Sysmac Project (`.smc2`) Auto-Import (offline):** shared [smc2_reader.py](../src/smc2_reader.py) parses controller model/IP, EtherCAT drive metadata (`R88D-KN02H-ECT`, node address), `MC_Axis000` unit conversion (`pls/rev`, `pls/unit`, limits, homing), tag-profile readiness, and saved `Pn*` servo parameters; added **"Load .smc2"** (`Smc2ImportDialog`) and **"Drive Params"** (`DriveParamsDialog`) in [smc2_dialog.py](../src/smc2_dialog.py) with Omron G5 `Pn` code descriptions and CSV export
- [x] **Live Accurax G5 Drive Parameter Readback (offline/simulated complete; unverified on hardware):** added read-only CoE SDO mailbox (`HMI_SDO_*` tags in [SDO_Mailbox_GlobalVariables.tsv](../sysmac_plc/SDO_Mailbox_GlobalVariables.tsv) + Section 9 `EC_CoESDORead` in [HMI_Interface.st](../sysmac_plc/HMI_Interface.st)), simulated SDO responder in `MotionSimulator`, and **"Read Live from Drive"** with **Project (`.smc2`) vs. Live Drive** mismatch highlighting
  - [x] Verify `EC_CoESDORead` and `SDO_Mailbox_GlobalVariables.tsv` on the real NJ301 + Accurax G5 drive *(verified 2026-12-17 on Node 2: `1018:01..04` `R88D-KN02H-ECT` Ver `2.1` serial `0x0E0700EE`, `6041h`, `4000h`, `4001h`, `603Fh`, `60FDh` `sf1/sf2`)*

### Packaging
- [x] Rebuild `dist/SoftHMI.exe` via [build_exe.ps1](../scripts/build_exe.ps1) (rebuilt `66.47 MB`, smoke test `ExitCode: 0`) and packaged `release/SoftHMI_Release_20261213.zip` (`66.09 MB`) via [package_release.ps1](../scripts/package_release.ps1)
- [x] Add `-Lite` build option (`build_exe.ps1 -Lite` -> `dist/SoftHMI-Lite.exe` without bundled Qt Designer)
- [x] Tagged `v1.0.0` (`5562d8f`) and published GitHub Release (`SoftHMI_Release_20261213.zip` + `SoftHMI-Lite.exe`)
- [ ] Code-sign the exe to reduce SmartScreen warnings (`-CertThumbprint` signing hook wired into [package_release.ps1](../scripts/package_release.ps1); needs a trusted code-signing certificate)

---

## Phase 6: v1.1.0 Roadmap
- [x] **Multi-Axis Support (`MC_Axis000..N`):** Added [axis_manager.py](../src/axis_manager.py), [axis_dialog.py](../src/axis_dialog.py), [ui_axis.py](../src/ui_axis.py), `MultiAxisSimulator` + `PlcWorker.select_axis()` in [plc_worker.py](../src/plc_worker.py), `frame_axis_bar` (`cbo_active_axis`, `lbl_axis_summary`, `btn_manage_axes`), `.smc2` multi-axis auto-import, and [tests/test_multi_axis.py](../tests/test_multi_axis.py) (`ruff` clean, `40/40` pytest passed)
  - [ ] Verify multi-axis prefixed tags (`HMI_Ax1_*` / `Ax1_*`) on live NJ301 PLC
- [x] **Live PLC Tag Watch & Symbol Browser:** Discover published CIP tags (`update_variable_dictionary()`), live watch table with filtering, and Engineer-gated test writes/toggles ([tag_watch_dialog.py](../src/tag_watch_dialog.py), `PlcWorker.request_symbol_list()`, `btn_tag_watch`, [tests/test_tag_watch.py](../tests/test_tag_watch.py))
  - [x] Verify CIP symbol discovery (`update_variable_dictionary()`) and Engineer writes on live NJ301 PLC *(verified 2026-12-17 on `192.168.250.1`: `63`-tag symbol discovery + safe write/readback/restore `HMI_SDO_NodeAdr` `1 -> 99 -> 1`)*
- [x] **Drive Parameter Snapshots & Diff:** Save/compare G5 `Pn*` snapshots across `.smc2` files and live reads, filter by group/changes, and export a commissioning diff report ([drive_snapshots.py](../src/drive_snapshots.py), `DriveParamsDialog` in [smc2_dialog.py](../src/smc2_dialog.py), [tests/test_drive_snapshots.py](../tests/test_drive_snapshots.py))
- [x] **One-Click Lab Report Generator:** Export an HTML/Markdown lab report combining `.smc2` hardware info, trend chart snapshot, peak metrics, sequence steps, and alarm history ([lab_report.py](../src/lab_report.py), `btn_export_report` in [ui_telemetry.py](../src/ui_telemetry.py), [tests/test_lab_report.py](../tests/test_lab_report.py))
- [x] **v1.1.0 Release Packaging:** Tagged `v1.1.0` (`cdd7c2a`), Windows CI green (`49296937396`, `47/47` pytest, `ruff` clean), built & smoke-tested `SoftHMI.exe` (`66.53 MB`), `SoftHMI-Lite.exe` (`62.41 MB`), and `SoftHMI_Release_20261214.zip` (`66.16 MB`), and published GitHub Release `v1.1.0`

---

## Phase 7: v1.3.0 — Spanish Translation (EN / ES i18n)
*Model tags: `[Model: Gemini Hydrogen]` = self-contained implementation / UI / tests; `[Model: Gemini Neon]` = PLC ST / safety-critical protocol work; `[Model: Gemini Neon → Gemini Hydrogen]` = plan/design with Neon, execute with Hydrogen; `[Model: Manual / Hardware]` = physical bench / Sysmac Studio verification.*

- [x] **i18n Core & Persistence (`i18n.py`, `config_manager.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:** Create a lightweight zero-dependency dictionary translator (`t(key, **kwargs)`, `en`/`es` catalogs with English fallback, PyInstaller-safe without `.qm` compilation) and persist `"language": "en"` in `softhmi_config.json` & setup bundles (keeping 2-key `operator_lock` compatibility)
- [x] **Language Switcher & Live Retranslation (`hmi_designer.py`, `main.py`, `ui_admin.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:** Add `English / Español` selector in HMI Designer Studio (and/or compact switcher that preserves `1024×720` header/toolbar clearance) plus `apply_language()` live UI updates respecting custom `label_overrides`
- [x] **Main Window & Tab Mixins (`main_window.ui`, `main.py`, `ui_motion.py`, `ui_axis.py`, `ui_telemetry.py`, `ui_sequence.py`, `ui_diagnostics.py`, `ui_admin.py`) `[Model: Gemini Hydrogen]`:** Translate tabs, group headers, buttons, status pills, fault/E-Stop banners, pilot lamp captions, tooltips, and status bar messages while preserving IEC/PLCopen identifiers (`MC_Power`, `MC_Home`, `MC_Stop`, `MC_Axis000`)
- [x] **Custom Widgets & Hardware Mimics (`hmi_widgets.py`) `[Model: Gemini Hydrogen]`:** Translate `HardwareTopologyWidget`, `ServoMotorGaugeWidget`, and `AxisTravelBarWidget` painted labels/tooltips with concise Spanish text fitting fixed heights
- [x] **Dialogs & Engineering Tools (`hmi_designer.py`, `axis_dialog.py`, `smc2_dialog.py`, `tag_audit_dialog.py`, `tag_watch_dialog.py`, `drive_scanner_dialog.py`, `user_roles.py`) `[Model: Gemini Hydrogen]`:** Translate all modal/non-modal dialogs and role labels (`Operador` / `Instructor` / `Ingeniero`, keeping compact `btn_operator_lock` width at `1024×720`)
- [x] **Omron Fault Codes & Accurax G5 Catalog (`error_codes.py`, `smc2_reader.py`, `g5_catalog.py`) `[Model: Gemini Hydrogen]`:** Add Spanish translations for decoded NJ301/G5 error descriptions & corrective actions and G5 `Pn*` parameter descriptions/categories
- [x] **Localized Reports & Diff Exports (`lab_report.py`, `drive_snapshots.py`) `[Model: Gemini Hydrogen]`:** Localize HTML/Markdown Lab Report (`Informe de Laboratorio SoftHMI`) and Drive Parameter Diff Report headings/columns when `language == "es"`
- [x] **i18n Test Suite & 1024×720 Layout Verification (`tests/test_i18n.py`) `[Model: Gemini Hydrogen]`:** Verify 100% `en`/`es` key & placeholder parity, live switching, config round-trip, localized reports, and zero overlap/clipping at `1024×720` (normal & `touch_mode=True`) with Spanish strings

---

## Phase 8: v1.3.0 — Accurax G5 (`R88D-KN02H-ECT`) & EtherCAT Feature Backlog
*Derived from the Omron i576 Accurax G5 EtherCAT User's Manual (local PDF, excluded via `.gitignore`) for initial target `R88D-KN02H-ECT` (200 VAC, 200 W, `R88M-K20030H`/`T`, CiA 402 / CoE). Broken into atomic, single-PR tasks ordered by dependency:*

### 8.1 G5 Object Dictionary, Product Catalog & Unit-Version Decoder (Foundation)
- [x] **Create `g5_catalog.py` (pure Python, no Qt) `[Model: Gemini Hydrogen]`:** Add `G5_VENDOR_ID = 0x00000083`, `G5_PRODUCT_CODES` table from i576 p. 589 (`0x00000006` -> `R88D-KN02H-ECT`, plus all 100V/200V/400V models, rated watts, voltage, and valid `R88M-K*` motor pairings from Section 2-3-3)
- [x] **Add CoE Object Metadata (`g5_catalog.py`) `[Model: Gemini Hydrogen]`:** Define `G5ObjectSpec` (`index`, `subindex`, `name`, `data_type`, `access`, `attribute` in `A`/`B`/`C`/`D`/`R`, `unit`, `min_val`, `max_val`, `category`) covering Communication (`1000`, `1008`, `100A`, `1010`, `1011`, `1018`, `10F0`, `10F3`), Manufacturer (`2002`, `2100`, `4000`, `4001`, `4100`, `4102`, `4107`), CiA 402 (`603F`–`60FF`), and key `3xxx` (`Pn*`) objects
- [x] **Add Unit-Version & Capability Decoder (`g5_catalog.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:** Implement `decode_unit_version(revision_u32, serial_u32, sw_version="") -> G5VersionInfo` (`1018:03` bits `16–31` major / `0–15` minor, `100A` `"V*.**"` string, `1018:04 == 0` -> Ver. 2.0 or earlier vs. non-zero -> Ver. 2.1+) and `G5Capabilities` flags (`csv`/`cst`/`hm`, `pp`, Variable PDO `1600`/`1A00`, Sysmac Device `2002-01`) per Section 1-6 & Appendix A-5
- [x] **Add Unit Tests (`tests/test_g5_catalog.py`) `[Model: Gemini Hydrogen]`:** Verify product-code lookup, motor-drive pairing checks, attribute metadata, and Ver. `1.0`/`2.0`/`2.1+` capability matrices (`ruff check .` + `pytest`)

### 8.2 EtherCAT Servo Drive Network Scanner / Find / List
- [x] **Add Per-Node Simulated Drives (`plc_worker.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:** Extend `MotionSimulator` / `MultiAxisSimulator` with a `node_adr -> SimDriveNode` map (default Node 1 = `R88D-KN02H-ECT`, `1018:01=0x83`, `1018:02=0x06`, `1018:03=0x00020001`, `1018:04=0x20260001`, `1008="R88D-KN02H-ECT"`, `100A="V2.10"`, ESM=`OP`, plus optional Node 2) and route `read_sdo(index, subindex, node_adr=...)` by `node_adr` (keeping `node_adr=None` backwards-compatible)
- [x] **Optional String SDO Mailbox Extension (`sysmac_plc/SDO_Mailbox_GlobalVariables.tsv`, `sysmac_plc/HMI_Interface.st`) `[Model: Gemini Hydrogen]`:** Document/add optional `HMI_SDO_StrData` (`STRING[32]`) read path for `1008` / `100A` Visible Strings, while ensuring scanner still succeeds with existing `DINT`-only `HMI_SDO_Data` by decoding model name from `1018:02` via `g5_catalog.py`
- [x] **Implement Scanner Logic (`drive_scanner.py`, `plc_worker.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:** Add `DriveScanResult` dataclass and `PlcWorker.enqueue_drive_scan(node_addresses)` probing `1018:01..04` (and `1008`/`100A` if supported) across `1–99` or `.smc2`-known nodes, emitting `drive_scan_progress` and `drive_scan_finished`, computing `G5VersionInfo`, and flagging `serial_mismatch` against `.smc2` expected serial
- [x] **Build Drive Scanner Dialog (`drive_scanner_dialog.py`, `main_window.ui`, `main.py`, `ui_admin.py`) `[Model: Gemini Hydrogen]`:** Add `"Scan Drives"` (`btn_scan_drives`) in the Tab 3 Diagnostics toolbar (preserving `1024×720` layout), results table (Node, Model, Product Code, Unit Ver, SW Ver, Serial, ESM State, Status), **Bind to Active Axis** action (updates active axis `ecat_node` & `drive_model`), and CSV export
- [x] **Add Scanner Tests (`tests/test_drive_scanner.py`) `[Model: Gemini Hydrogen]`:** Test range scan, `DINT`-only product-code fallback, Ver. 2.0 (`serial=0`) vs. Ver. 2.1 detection, serial-mismatch flagging, and bind-to-axis persistence
- [ ] **Hardware Verification `[Model: Manual / Hardware]`:** Verify live scan on NJ301 + `R88D-KN02H-ECT` with rotary switches (`01–99`) and software-assigned mode (`00`)

### 8.3 Live CoE SDO Parameter Write, EEPROM Save & Factory Restore
- [x] **Add PLC SDO Write Mailbox (`sysmac_plc/SDO_Mailbox_GlobalVariables.tsv`, `sysmac_plc/HMI_Interface.st`) `[Model: Gemini Neon]`:** Add `HMI_SDO_WriteData` (`DINT`), `HMI_SDO_WriteSize` (`USINT`), `HMI_SDO_WriteReq` (`BOOL`), `HMI_SDO_WriteDone` (`BOOL`), `HMI_SDO_WriteErr` (`BOOL`) and Section 9b `EC_CoESDOWrite` block (verify exact W508 pins & ST syntax)
- [x] **Add Worker & Simulator SDO Write (`plc_worker.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:** Add `SDO_WRITE_MAILBOX_TAGS`, `PlcWorker.enqueue_sdo_writes(node_adr, items)`, `sdo_write_result` signal, and `MotionSimulator.write_sdo()` enforcing G5 update attributes (`A` always, `B`/`C`/`D` blocked while Servo ON, EEPROM ops blocked on UV error `11.0`, `4100 hex` triggers simulated `27.7` Config fault)
- [x] **Wire Engineer-Gated Write UI (`smc2_dialog.py`, `user_roles.py`) `[Model: Gemini Hydrogen]`:** Add `can_write_drive_sdo` Engineer permission, editable target values + attribute badges (`A`/`B`/`C`/`D`/`R`) + **"Write Selected"** (with readback verification), **"Apply Config (`4100`)"** (`0x666E6F63`), **"Save to EEPROM (`1010:01`)"** (`0x65766173`, 10 s notice), and double-confirmed **"Restore Defaults (`1011:01`)"** (`0x64616F6C`)
- [x] **Add SDO Write Tests (`tests/test_sdo_write.py`) `[Model: Gemini Hydrogen]`:** Test attribute gating, Servo-ON / UV `11.0` interlocks, role gating, magic-word commands, and write-then-readback verification
- [ ] **Hardware Verification `[Model: Manual / Hardware]`:** Verify `EC_CoESDOWrite` and `1010:01` EEPROM save on live NJ301 + `R88D-KN02H-ECT`

### 8.4 CiA 402 / G5 Statusword, Digital I/O & STO Safety Monitor
- [x] **Add Bit-Field Decoders (`g5_decoders.py`) `[Model: Gemini Hydrogen]`:** Implement pure-Python decoders for `6041 hex` CiA 402 Statusword (state machine name + bits `0–15`), `4000 hex` Manufacturer Statusword 1 (`ZPOINT`, `DEN`, `ZSP`, `TLIMT`, `VLIMT`, `PSOT`/`NSOT`, `VCMP`, `INP2`, `CMDRDY`), and `60FD hex` Digital Inputs (`NOT`, `POT`, `HOME`, `EXT1–3`, `MON0–2`, `PCL`/`NCL`, `STOP`, `BKIR`, `SF1`/`SF2` CN8 STO, `EDM`)
- [x] **Synthesize Simulated Statuswords & Poll Hook (`plc_worker.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:** Compute live `6041`, `4000`, and `60FD` values in `MotionSimulator` (mapping `estop` -> `SF1`/`SF2` OFF, `p_ot`/`n_ot`, `servo_on`, torque limit) and add on-demand/periodic `refresh_drive_io_status(node_adr)` read helper
- [x] **Display Drive Status & STO Indicators (`ui_diagnostics.py`, `hmi_widgets.py`, `main_window.ui`) `[Model: Gemini Hydrogen]`:** Add compact **Drive Status & CN1/CN8 I/O** monitor panel in Tab 3 showing state-machine pill, `4000 hex` flags, and `60FD` LEDs; add `STO` (`SF1`/`SF2`/`EDM`) badge to `HardwareTopologyWidget` alongside `ES`
- [x] **Add Decoder & Widget Tests (`tests/test_g5_decoders.py`) `[Model: Gemini Hydrogen]`:** Test all CiA 402 states, `4000`/`60FD` bitmasks, STO active/clear states, and `1024×720` layout clearance

### 8.5 Drive Fault/Warning History (`10F3`), Sub-Error (`4001`) & Sysmac Error Status
- [x] **Expand G5 Fault/Warning Catalog (`error_codes.py`) `[Model: Gemini Hydrogen]`:** Add `decode_g5_sub_error(code_4001)` (`Main.Sub` per Section 12-3: `11.0`, `12.0`, `14.0`, `16.0`, `21.0`, `24.0`, `27.7`, `40.0`, `83.3`, `88.0`, `88.2`, `91.1`, `93.4`, etc.), `decode_g5_warning(code_603f)` (`A0`–`A9`, `B0`–`B2`), `decode_al_status(code)` (Section 12-4-2), and `decode_sysmac_error_status(val)` (`2002-01`)
- [x] **Add Diagnosis History Reader (`plc_worker.py`, `g5_decoders.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:** Implement `enqueue_diag_history_read(node_adr)` reading `603F`, `4001`, `2002:01`, `10F3:01..02`, and `10F3:06..13` (14 entries, unit-version-aware format per i576 p. 591), backed by a simulated 14-entry ring buffer in `MotionSimulator`
- [x] **Wire Drive History & Reset UI (`ui_diagnostics.py`, `alarm_manager.py`) `[Model: Gemini Hydrogen]`:** Add **"Read Drive History"** table/dialog, distinct amber G5 Warning banner (vs. red Fault), Engineer-gated **"Drive Error Reset (`4107`)"** (`0x74737274`) and **"Clear Drive History (`2100`)"** (`0x6C636861`), and include decoded `Main.Sub` codes in alarm exports
- [x] **Add Diagnostics Tests (`tests/test_g5_diagnostics.py`) `[Model: Gemini Hydrogen]`:** Verify `4001`/`603F`/AL-status decoding, 14-entry history ring read/clear, and warning vs. fault UI display

### 8.6 Operating Mode (`6060`), Homing Method (`6098`) & Dynamic Torque Limit Controls
- [x] **Add Mode, Homing & Torque Limit Helpers (`g5_catalog.py`, `plc_worker.py`) `[Model: Gemini Hydrogen]`:** Define SDO read/write helpers for `6060`/`6061` Modes of Operation (`8=csp`, `9=csv`, `10=cst`, `1=pp`, `6=hm`, gated by `G5Capabilities`), `6098` Homing Method (`8, 12, 19, 20, 33, 34, 35`) + `6099:01/02` Homing Speeds, and `60E0`/`60E1` + `3521`/`3013`/`3522`/`3525`/`3526` Forward/Reverse Torque Limits (`0.1%` units)
- [x] **Simulate Torque Clamping & Mode Gating (`plc_worker.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:** Clamp simulated motor torque to `60E0`/`60E1` (setting `4000` `TLIMT` bit when active), reject unsupported modes for simulated Unit Version, and simulate Error `91.1` on invalid `6098` homing method
- [x] **Add Mode & Torque Limit UI (`ui_motion.py`, `smc2_dialog.py`) `[Model: Gemini Hydrogen]`:** Display active CiA 402 mode badge (`CSP`/`CSV`/`CST`/`PP`/`HM`) + `TLIMT` active pill on Motion tab, add Engineer-gated Mode/Homing config controls (Servo OFF only), and add Forward/Reverse Torque Limit presets for safe lab collision protection
- [x] **Add Mode & Torque Tests (`tests/test_g5_motion_modes.py`) `[Model: Gemini Hydrogen]`:** Verify version-gated mode checks (e.g. `pp` blocked on Ver. 2.0), homing method validation, and simulated torque-limit clamping

### 8.7 Software Position Limits, Backlash Compensation & Touch Probe (Latch)
- [x] **Add Drive Limits & Backlash Form (`smc2_dialog.py`, `g5_catalog.py`) `[Model: Gemini Hydrogen]`:** Add a structured sub-tab in `DriveParamsDialog` to read/write `607D:01`/`02` (Min/Max Software Position Limit), `3801` (Software Limit Function), and `3704`–`3706` (Backlash Compensation Selection, Amount, Time Constant), comparing drive limits against SoftHMI/PLC `TRAVEL_LIMIT` and flagging mismatches
- [x] **Add Touch Probe / Latch Helpers (`plc_worker.py`, `ui_diagnostics.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:** Support reading/arming `60B8` (Touch Probe Function), `60B9` (Status), `60BA`–`60BD` (Captured Latch Positions 1/2 rising & falling), and `3758` (Trigger Selection), with a **"Sim: Trigger Latch"** button in Simulation Mode and captured-position readout in Tab 3
- [x] **Add Applied Functions Tests (`tests/test_g5_applied_functions.py`) `[Model: Gemini Hydrogen]`:** Test software-limit mismatch warnings, backlash bounds/writes, and simulated Touch Probe 1/2 capture flow

### 8.8 Servo Tuning & Vibration Suppression Assistant
- [x] **Create Tuning Parameter Model (`g5_tuning.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:** Encapsulate Realtime Autotuning (`Pn002`/`3002`, `Pn003`/`3003` machine rigidity `0–31`, `Pn004`/`3004` inertia ratio `%`), Manual Gains (`Pn100`–`Pn102`), Notch Filters (freq/width/depth), Adaptive Filter, Damping Control, Disturbance Observer (`3623`/`3624`), and Friction Torque Compensation (`3607`–`3609`) with safe validation and automatic pre-tuning backup via `drive_snapshots.py`
- [x] **Add Following Error Telemetry (`plc_worker.py`, `ui_telemetry.py`) `[Model: Gemini Hydrogen]`:** Add optional `follow_err` (`60F4 hex` / `HMI_Act_FollowErr`) to `TelemetrySnapshot` & `MotionSimulator`, add Tab 2 trend overlay checkbox (`chk_show_follow_err`), and display Peak Following Error for tuning feedback
- [x] **Build Tuning Assistant Dialog (`tuning_dialog.py`, `smc2_dialog.py`) `[Model: Gemini Hydrogen]`:** Add Engineer-gated **"Tuning Assistant"** launcher inside `DriveParamsDialog` with Realtime Autotuning rigidity slider, vibration filter controls, automatic pre-tuning snapshot capture, and before/after Following Error comparison
- [x] **Add Tuning Tests (`tests/test_g5_tuning.py`) `[Model: Gemini Hydrogen]`:** Verify rigidity/inertia bounds, pre-tuning snapshot creation, following-error overlay data, and role gating

### 8.9 Absolute Encoder Setup & Preventive Maintenance Tracker
- [x] **Wire Motor-Drive Pairing Validator (`g5_catalog.py`, `smc2_dialog.py`, `drive_scanner_dialog.py`) `[Model: Gemini Hydrogen]`:** Wire existing `validate_motor_drive_pairing()` into `.smc2` import and drive scan flows to check `R88D-KN02H-ECT` + `R88M-K20030H`/`T` rules from i576 Section 2-3-3 and warn on mismatched voltage/capacity
- [x] **Add Absolute Encoder & Battery Wizard (`maintenance_dialog.py`, `plc_worker.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:** Add Engineer-gated wizard for **Absolute Encoder Multi-Turn Reset (`4102 hex` = `0x6A646165`)** (interlocked to Servo OFF + post-clear `27.7` power-cycle checklist) and **R88A-BAT01G Battery Replacement Guide** (explicit "keep control power ON" warning + `4107 hex` warning reset)
- [x] **Add Preventive Maintenance Tracker (`maintenance_tracker.py`, `config_manager.py`, `lab_report.py`) `[Model: Gemini Hydrogen]`:** Persist per-drive install date, battery install date, operating hours, and servo-ON cycles in `softhmi_config.json`; evaluate against i576 Section 12-5 limits (capacitors `28,000 h @ 55 °C`, fan `10,000–30,000 h`, inrush relay `20,000 ops`, `3-yr` battery, `5-yr` inspection) and include a Maintenance Summary section in exported Lab Reports
- [x] **Add Maintenance Tests (`tests/test_g5_maintenance.py`) `[Model: Gemini Hydrogen]`:** Verify motor-drive pairing warnings, Servo-ON block on `4102 hex`, threshold warning calculations, and config/report round-trip

---

## Phase 9: v1.4.0 — Offline Commissioning, Profile Preview, Classroom Labs & Safety Audit
- [x] **First-Power-Up Bench Commissioning Wizard (`commissioning_wizard.py`, `commissioning_dialog.py`, `g5_catalog.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:** Guided 9-step bench checklist (CN8 STO, 24 VDC brake, one-click no-CN1 `3504=1` / `3400=0` disable, pairing check, 30% safe torque limits `60E0`/`60E1`, live telemetry auto-verification, and Markdown sign-off export)
- [x] **Motion Profile Calculator & Preview (`motion_profile.py`, `profile_dialog.py`) `[Model: Gemini Hydrogen]`:** Pre-move Position / Velocity (RPM) / Inertial Torque calculator & 3-plot PyQtGraph preview (Trapezoidal, Triangular, and jerk-limited S-Curve) with `> 3,000 RPM` / `> 100%` rated torque warnings and Tab 1 parameter sync (`btn_profile_preview`)
- [x] **Classroom Lab Exercises & Auto-Grader (`lab_exercises.py`, `lab_exercises_dialog.py`) `[Model: Gemini Hydrogen]`:** 5 structured labs with live telemetry/event objective auto-grading (`PASS` / `PENDING`), EN/ES localization, and Markdown/HTML submission export (`btn_lab_exercises`)
- [x] **Offline `.smc2` Pre-Transfer Safety Audit (`tools/smc2_tool.py`, `smc2_dialog.py`) `[Model: Gemini Hydrogen]`:** Added `audit` CLI subcommand and **Pre-Transfer Audit** button in `Smc2ImportDialog` checking archive XML integrity (including Sysmac v1.60 `[SLWD` entries), published globals, unsafe `100000000.0`/`Hm_D`/`HMI_Cmd_*` rung patterns, swapped `mv_Actv`/`mv_Bsy` pins, and motor-drive pairing (`tests/test_lab_exercises_and_audit.py`)
- [x] **Live NJ301 CIP Compatibility Fixes (`plc_worker.py`, `tools/plc_tag_checker.py`, `tag_audit_dialog.py`, `main.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:** Decode `aphyt` 2-byte little-endian `bytes` for IEC `WORD` tags, resolve published CIP tag casing case-insensitively (`48/48` verified live on `192.168.250.1`), and reset status pill/mimic cleanly on worker exit
- [x] **Test & Build Watchdog Timers (`tests/conftest.py`, `pyproject.toml`, `build_exe.ps1`, `package_release.ps1`) `[Model: Gemini Hydrogen]`:** Added 30 s per-test / 180 s suite watchdogs with clean Qt teardown, `--durations=5`, 300 s PyInstaller build / 45 s smoke-test timers, and instant locked-`.exe` pre-check
- [x] **Diagnostic Logging, Toggle Holdoff & Program Wiring Audit (`app_logging.py`, `aphyt_patch.py`, `plc_worker.py`, `ui_motion.py`, `ui_diagnostics.py`, `tools/smc2_tool.py`) `[Model: Gemini Neon]`:** Patched `aphyt` per-loop lock + timeouts, prevented toggle button snap-back on slow polls, added crash hooks / startup banner / timed CIP write & state-edge logging + UI alarm mirroring, and added `Program Tag Wiring Coverage` + `fix-section0` to `smc2_tool.py`

---

## Phase 10: v1.4.0+ — Project Audit Remediation Waves & Suggestions

*Derived from the 2026-12-14 full-project audit (`project_audit_report.md`). Every task and subtask is tagged with its recommended model (`[Model: Gemini Hydrogen]`, `[Model: Gemini Neon]`, `[Model: Gemini Neon → Gemini Hydrogen]`, or `[Model: Manual / Hardware]`).*

### Wave 1 — Machine Safety & Critical Crashes (Completed: `5c27636`, `48899e0`, `874f7f0`)
- [x] **Atomic Move/Jog Parameter Writes & Retry Failed Resets (`plc_worker.py`, `ui_motion.py`, `unit_scaler.py`) `[Model: Gemini Neon]`:** Make move/jog parameter + command writes atomic with readback verification (`C1`), retry failed Jog/pulse `False` resets (`C2`), clamp `param_target_vel` + `math.isfinite()` + scale `jerk` + fix `rev` scaling (`H4`), and add Jog release event filter on disable/hide/focus-out (`H5`)
- [x] **Safe Reconnect, Safety Tag Availability & Heartbeat Resilience (`plc_worker.py`) `[Model: Gemini Neon]`:** Replace `_interruptible_sleep` backoff loop with `_sleep_stoppable()` and drain all motion/SDO/scan/diag queues before and after reconnect (`C3`), resolve optional safety tags once at connect (`C4`), complete `_safe_shutdown_outputs()`/`_clear_motion_commands()` (`H1`), and keep `HMI_Heartbeat` alive across transient errors (`H2`)
- [x] **Async Tag Audit & `aphyt_patch` Timeout Recovery (`tag_audit_dialog.py`, `tools/plc_tag_checker.py`, `aphyt_patch.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:** Move `run_tag_audit()` to a `QThread` so GUI/Esc stays responsive (`H3`), close `stream_writer` on `TimeoutError`, and replace unbounded CIP `0x02` recursion with a bounded 3-attempt loop (`H6`)
- [x] **Drive Scanner Bind Crash, `.smc2` Role Bypass & Sequence `MC_Stop` (`main.py`, `smc2_dialog.py`, `ui_sequence.py`, `sequence_runner.py`, `tests/test_wave1_safety.py`) `[Model: Gemini Hydrogen]`:** Fix `_save_config()` → `_save_ui_to_config()` + role guard in `_on_bind_scanned_drive()` (`C5`), gate `DriveParamsDialog.btn_load_smc2` and `_on_load_smc2_clicked()` with `can_load_smc2` (`C6`), and send `MC_Stop` when aborting a running sequence (`H10`)
- [x] **Hardened `HMI_Interface.st` Safety & SDO Zeroing (`sysmac_plc/HMI_Interface.st`, `sysmac_plc/HMI_Interface_Internals.tsv`, `sysmac_plc/Section0_Ladder_Guide.md`) `[Model: Gemini Neon]`:** Clear `HMI_Cmd_ServoOn` and motion commands on `wd_trip OR HMI_Sts_EStop` (`H14`), gate Home/MoveRel/MoveAbs with `R_TRIG` edges (`H15`), and zero `sdoBuf := 0` before `EC_CoESDORead` (`H16`)

### Wave 2 — Role Security, Lifecycle, Concurrency & Diagnostics (Completed)
- [x] **Role Security & PIN Protection (`config_manager.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Hash `instructor_pin` and `engineer_pin` with `hashlib.pbkdf2_hmac` + per-config salt and constant-time comparison (`H7`) `[Model: Gemini Neon]`
  - [x] Strip PIN fields from `export_bundle()` by default (opt-in flag only) and migrate legacy plain-text PINs on config load (`H7`) `[Model: Gemini Hydrogen]`
- [x] **Close Operator UI Permission Leaks & Stale Control States (`main.py`, `ui_axis.py`, `smc2_dialog.py`, `drive_scanner_dialog.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Enforce `user_roles` permissions in `_sync_sim_mode_ui()`, `_switch_scaler()`, `_load_active_axis_into_ui()`, and `_set_motion_controls_enabled()` so `line_plc_ip`, `spin_pulses_per_unit`, and `btn_seq_teach` stay locked for Operators (`H8`) `[Model: Gemini Hydrogen]`
  - [x] Fix disconnected/stale button states (`btn_sim_toggle_estop`, `DriveParamsDialog.btn_read_live`, `DriveScannerDialog._scanning`) (`M7`) `[Model: Gemini Hydrogen]`
  - [x] Pass the active axis EtherCAT node address into `DriveParamsDialog` instead of hardcoding Node 1 when no `.smc2` is loaded (`M6`) `[Model: Gemini Hydrogen]`
- [x] **Following Error Plot, Sequence Runner & Unit-Switch Stability (`ui_axis.py`, `ui_telemetry.py`, `main.py`, `maintenance_dialog.py`, `sequence_runner.py`, `error_codes.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Clear/resize `_follow_err_buf` in `ui_axis.py`, `ui_telemetry.py`, and `_switch_scaler()` to prevent `pyqtgraph` shape-mismatch crashes on axis switch, CSV replay, or unit change (`H9`, `M8`) `[Model: Gemini Hydrogen]`
  - [x] Clear `MaintenanceDialog` red `BLOCKED:` label whenever Servo turns OFF (`M8`) `[Model: Gemini Hydrogen]`
  - [x] Fix `SequenceRunner` >120 s `WaitTag`/`Dwell` spurious fault and sticky `homed`/`move_done` flags (`H10`), plus verify `format_fault_banner()` `0xFxxx` G5 sub-error fallback (`L3`) `[Model: Gemini Hydrogen]`
- [x] **Lifecycle, Shutdown, Atomic Config & Worker Exit Cleanup (`main.py`, `config_manager.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Guard `self._designer_dialog` with `shiboken6.isValid(...)` after `reload_ui()`, prevent duplicate `shutdown()` execution on close, and close all modeless dialogs cleanly (`H11`) `[Model: Gemini Hydrogen]`
  - [x] In `_on_worker_finished()`, call `_stop_csv_recording()`, `_abort_sequence()`, `_reset_lamps()`, and all 7 `_sync_*_permissions()` (`H12`) `[Model: Gemini Hydrogen]`
  - [x] Increase `worker.wait(...)` beyond the `5.0s` CIP timeout so disconnect never leaves an overlapping `QThread` (`M4`) `[Model: Gemini Hydrogen]`
  - [x] Make `config_manager.py` writes atomic (temp-file + `os.replace()`) and wrap numeric conversions in `_merge_config_dict()` with `try/except ValueError` (`H13`) `[Model: Gemini Hydrogen]`
- [x] **PLC Worker Thread-Safety, SDO Robustness & Live Diagnostics (`plc_worker.py`, `ui_telemetry.py`, `main.py`, `tag_audit_dialog.py`, `app_logging.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Synchronize GUI-thread reads/writes to `worker._simulator` via snapshot/lock instead of direct unsynchronized attribute access (`M1`) `[Model: Gemini Neon → Gemini Hydrogen]`
  - [x] Guard `_step_drive_scan` and `_step_sdo_write_queue` (`int(rb_data)` on `bytes`) against unhandled exceptions so `PlcWorker` cannot crash (`M2`) `[Model: Gemini Hydrogen]`
  - [x] Route SDO mailbox tags through `_resolve_live_tag()`, call `unregister_session()` in audit tools (`M5`), and deduplicate rapid double-click pulse commands (`L1`) `[Model: Gemini Hydrogen]`
  - [x] Log Servo/Jog/Move/Custom-tag UI actions to `softhmi.ui`; in `app_logging.py`, set `propagate=False`, close stale file handlers on directory change, and validate `SOFTHMI_LOG_LEVEL` against named levels (`M9`) `[Model: Gemini Hydrogen]`

### Wave 3 — CI, Packaging, i18n, PLC Tooling & Refactoring (Completed)
- [x] **CI & Dependency Hygiene (`.github/workflows/ci.yml`, `requirements-dev.txt`) `[Model: Gemini Hydrogen]`:**
  - [x] Change CI pip `cache-dependency-path` from `requirements-dev.txt` to `requirements*.txt` and add `timeout-minutes: 15` (`H18`) `[Model: Gemini Hydrogen]`
  - [x] Pin versions in `requirements-dev.txt` and add `pyinstaller` (`M12`) `[Model: Gemini Hydrogen]`
- [x] **PyInstaller Spec & Release Packaging (`SoftHMI.spec`, `package_release.ps1`) `[Model: Gemini Hydrogen]`:**
  - [x] Add the 8 missing root modules (`aphyt_patch`, `axis_dialog`, `axis_manager`, `drive_snapshots`, `lab_report`, `plc_worker`, `tag_watch_dialog`, `ui_axis`) to `SoftHMI.spec` `hidden_imports` (`H19`) `[Model: Gemini Hydrogen]`
  - [x] Include `plc_worker.py` and `aphyt_patch.py` alongside `tools/plc_tag_checker.py` in `package_release.ps1` or remove the runtime dependency (`M12`) `[Model: Gemini Hydrogen]`
- [x] **Test Suite Quality & Coverage (`tests/conftest.py`, `tests/`) `[Model: Gemini Hydrogen]`:**
  - [x] Add shared `qapp` and `wait_until` fixtures in `tests/conftest.py` (`M12`) `[Model: Gemini Hydrogen]`
  - [x] Add direct tests for `drive_diag_dialog.py`, Wave 2 role/lifecycle fixes, and `SequenceRunner` long dwells/sticky flags (`M12`) `[Model: Gemini Hydrogen]`
- [x] **Spanish i18n Completeness (`main.py`, `ui_i18n.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Keep translated Spanish status/alarm labels intact across `_on_telemetry_updated()` ticks in `main.py` (`M10`) `[Model: Gemini Hydrogen]`
  - [x] Translate dialog body controls (not just window titles) across dialogs (`M10`) `[Model: Gemini Hydrogen]`
- [x] **PLC Tooling, ST/TSV Parity & Docs (`tools/smc2_tool.py`, `sysmac_plc/`, `plc_worker.py`, `aphyt_patch.py`, `smc2_dialog.py`, `TODO.md`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Update `tools/smc2_tool.py` `op_sync` to preserve target Sysmac XML version/GUIDs and detect multi-POU local variable collisions (`H17`) `[Model: Gemini Neon]`
  - [x] Wire `fbMoveAbs` diagnostic outputs, add symmetric SDO `Busy` interlocks, clamp velocity `>= 1.0`, add `HMI_Act_FollowErr` & `HMI_SDO_StrData` to TSVs, poll `HMI_Sts_TravelBlocked` in Python, update `Section0_Ladder_Guide.md` (49 tags + `fbMoveAbs`/E-Stop), and sync `GlobalVariables_Sysmac.tsv` (`29` `Standard (HMI_*)` tags) (`M11`, `L5`) `[Model: Gemini Neon → Gemini Hydrogen]`
  - [x] Add `aphyt_patch.py` version check (`L2`), remove duplicate `_refresh_pairing_status` in `smc2_dialog.py` (`L4`), and clean up broken PDF link / `v1.2.0` vs `v1.3.0` label drift in `TODO.md` (`L6`) `[Model: Gemini Hydrogen]`
- [x] **CIP Poll Batching & Core Module Refactoring (`plc_worker.py`, `main.py`, `smc2_dialog.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Batch or stagger non-critical CIP tag reads in `plc_worker.py` so normal poll ticks stay within the 100 ms budget (`M3`) `[Model: Gemini Neon]`
  - [x] Split oversized modules along clean boundaries: `plc_worker.py` → `tag_profiles.py`, `motion_simulator.py`, `sdo_mailbox.py`; `main.py` → `ui_customization.py`, `ui_units.py`, `ui_smc2_drives.py`; `smc2_dialog.py` → `drive_params_dialog.py` (`H20`) `[Model: Gemini Neon → Gemini Hydrogen]`

### Physical PLC Bench Updates (`Section0` in Sysmac Studio)
- [ ] **P0 — Inline ST Watchdog, E-Stop Clear & Parameter Clamp (Before Rung 0) `[Model: Manual / Hardware]`:** Monitor `HMI_Heartbeat` (`1s` TON), clear `HMI_Cmd_ServoOn` + momentary motion commands on `wd_trip OR HMI_Sts_EStop`, compute `cmd_vel := LIMIT(1.0, ABS(HMI_Param_TargetVel), 500000.0)`, and add `R_TRIG` edges (`rtHome`, `rtMoveRel`, `rtMoveAbs`)
- [ ] **P0 — Rung 7 `fbStop` (`MC_Stop`) `[Model: Manual / Hardware]`:** Wire `Execute := HMI_Cmd_Stop OR wd_trip OR HMI_Sts_EStop` and `Deceleration := MAX(1000.0, cmd_dec * 2.0)` so HMI `STOP` / `Esc` halts motion
- [ ] **P0 — Update Rungs 1, 2, 4, 5 & Axis Velocity Cap `[Model: Manual / Hardware]`:** OR `HMI_Cmd_ServoOn` on Rung 1, add `/MFaultLvl.Active` + `/DrvAlarm` + `/HMI_Sts_EStop` on Rung 2, gate Rung 4 with `rtHome.Q` & `cmdOk` (stop auto-homing on power-on), gate Rung 5 with `rtMoveRel.Q` & travel clamp, and cap `MC_Axis000` `MaxVelocity`/`MaxJogVelocity` to `500,000`
- [ ] **P1 — Rungs 6, 8, 8b & Rung 9 Telemetry Feedback `[Model: Manual / Hardware]`:** Add `fbReset` (`MC_Reset`), `fbJog` (`MC_MoveJog`), `fbMoveAbs` (`MC_MoveAbsolute`), and Rung 9 Inline ST copying `MC_Axis000.Act.*`, `Details.Homed`, `DrvStatus.*`, `MFaultLvl.*`, `HMI_Sts_PLCRun`, `HMI_Sts_ECATOk`, and latched `HMI_Sts_TravelBlocked`
- [ ] **P2 — Rung 10 CoE SDO Mailbox (Optional) `[Model: Manual / Hardware]`:** Add `EC_CoESDORead` / `EC_CoESDOWrite` with `sdoBuf := 0` before reads and symmetric `Busy` interlocks

---

## Investigation: Second PLC Connection Method

**Goal:** Add a second PLC connection method for the Omron **NJ301-1100** (Sysmac Studio v1.30) that integrates seamlessly with `PlcWorker`, tag profiles (`Test Ladder (Section0)` / `Standard (HMI_*)`), multi-axis routing, CoE SDO mailbox, watchdog (`HMI_Heartbeat`), `TagAuditDialog`, `TagWatchDialog`, and Windows PyInstaller packaging.

### 1. Evaluated Connection Options for Omron NJ301-1100

| Option | Protocol / Transport | PLC-Side Changes | Symbol Discovery | Batch Polling (`0x0A`) | Dependencies & License | Verdict |
|---|---|---|---|---|---|---|
| **1. Native Pure-Python Sync CIP** *(Recommended Primary)* | EtherNet/IP Explicit CIP (`44818/TCP`, `0x4C`/`0x4D` + `0x0A` Multi-Service + `0x6B`/`0x6C`) | **None** (uses existing `Publish Only` globals) | **Yes** (Class `0x6B`/`0x6C`) | **Yes** (~2–5 ms/tick, also solves Wave 3 `M3`) | **None** (Python stdlib `socket`/`struct`) | **Best drop-in**; removes `aphyt` GPLv2 + asyncio loop lock + monkey-patch fragility |
| **2. `libplctag` (`plctag.dll` + `ctypes`/`pyplctag`)** | EtherNet/IP CIP (`protocol=ab_eip&plc=omron-njnx`) | **None** (uses existing `Publish Only` globals) | **No** (`@tags` is Rockwell-only; requires `.smc2`/TSV fallback) | Partial (`elem_count=1` & string prefix quirks) | External `plctag.dll` (MPL 2.0 / LGPL 2+) | Viable C-backed alternative if PyInstaller bundles `plctag.dll` |
| **3. Omron FINS/UDP** (`9600/UDP`, stdlib `socket` or `fins-driver`) | FINS Memory Area Read/Write (`0101`/`0102`) | **High** (enable FINS/UDP + CJ Memory Settings + `AT` map every tag to `DM`/`CIO`) | **No** | Contiguous DM block reads only | None (stdlib UDP) or `fins-driver` | Best **non-CIP fallback** if CIP Class 3 channels are exhausted, but breaks zero-PLC-change symbolic workflow |
| **4. Modbus TCP** (`pymodbus`) | Modbus TCP (`502/TCP`) | **High** (NJ301 has no built-in server; requires `MTCP_NJNX` FB library + register map) | **No** | Coils/Registers only | `pymodbus` | Too much PLC ladder/ST overhead for NJ301 |
| **5. OPC UA** (`asyncua`) | OPC UA (`4840/TCP`) | **Blocked** (NJ301-1100 has no native OPC UA server; built-in only on NJ501/NX102/NX1P2/NX701) | N/A | N/A | N/A | **Ruled out** without an external gateway |
| **6. `pycomm3`** (`LogixDriver` / `CIPDriver`) | EtherNet/IP CIP | **None** | **No** | Rockwell-specific | `pycomm3` | **Ruled out** (`LogixDriver` is Allen-Bradley only; raw `CIPDriver` has no edge over Option 1) |
| **7. Built-in USB Port** | Proprietary Omron WDM USB (`PTUsbDrvS7.sys` / `NSX_CUSB.sys`) | None (direct USB cable) | N/A | N/A | Local Omron drivers (gitignored) | **Not for cyclic 100 ms CIP motion**; planned in **Phase 13** as a dedicated bench commissioning / recovery USB Direct tool |

### 2. Recommended Seamless Integration Architecture (`plc_transport.py`)
Keep `PlcWorker` ([plc_worker.py](../src/plc_worker.py)) unchanged at the signal/queue/simulator boundary by extracting a thin transport abstraction:
- **`PlcTransport` protocol (`plc_transport.py`):** `connect(ip, timeout_s)`, `close()`, `is_connected()`, `list_variables() -> dict[str, str]`, `read_tag(name)`, `read_tags(names) -> dict[str, Any]` (supports single or `0x0A` Multiple Service Packet batching), `write_tag(name, value)`.
- **`AphytCipTransport` (Default):** Wraps existing `aphyt` + [aphyt_patch.py](../src/aphyt_patch.py) so current behavior remains 100% unchanged.
- **`NativeCipTransport` (Second Method):** Pure-Python synchronous TCP CIP client implementing `RegisterSession` (`0x65`), `ForwardOpen` / `UnconnectedSend`, `0x4C` Read Tag, `0x4D` Write Tag, `0x0A` Multiple Service Packet batch reads, and Omron `0x6B`/`0x6C` variable dictionary discovery with deterministic `socket.settimeout(...)` (no `asyncio` event-loop locks).
- **`create_transport(backend)` factory + UI/Config:** Persist `"connection_backend": "aphyt" | "native_cip"` in [config_manager.py](../src/config_manager.py), expose selector in [hmi_designer.py](../src/hmi_designer.py) / header (preserving `1024×720` clearance), and reuse the same factory in [tag_audit_dialog.py](../src/tag_audit_dialog.py) and [tools/plc_tag_checker.py](../tools/plc_tag_checker.py).

### 3. Implementation Roadmap
See **Phase 11** below for the atomic, dependency-ordered tasks, target files, and model assignments for `PlcTransport` and `NativeCipTransport`.

### 4. FINS Protocol Complement Investigation (NJ301-1100)
*Evaluated whether a custom pure-Python Omron FINS/UDP (`9600/UDP`) or FINS/TCP (`9600/TCP`) module should complement EtherNet/IP CIP (`aphyt` + `NativeCipTransport`).*

| Capability | EtherNet/IP CIP (`aphyt` / `NativeCipTransport`) | Omron FINS (`9600/UDP` or `9600/TCP`) | Recommendation |
|---|---|---|---|
| **Symbolic Tags (`HMI_*`, `MC_Axis*`)** | Native (`0x4C`/`0x4D`/`0x0A`, `0x6A`/`0x5F` discovery) | Not supported (requires `AT` mapping to `DM`/`CIO`/`WR`/`HR`) | Keep on **CIP** |
| **PLC CPU Mode (`RUN` / `MONITOR` / `PROGRAM`)** | Requires a published user tag (`HMI_Sts_PLCRun`) | Native FINS `0601` (CPU Unit Status Read) without PLC code | **FINS complement candidate** |
| **Direct Memory Diagnostics (`DM`/`CIO`/`HR`)** | Requires `Publish Only` symbols | Native FINS `0101`/`0102` direct memory read/write | **FINS complement candidate** |
| **CPU Error Log & PLC Clock** | Not exposed via symbolic CIP | Native FINS `2102` (Error Log Read) & `0701` (Clock Read) | **FINS complement candidate** |
| **CoE SDO / Drive Params (`EC_CoESDORead`)** | Handled via `HMI_SDO_*` symbolic mailbox | Indirect via `DM` mapping only | Keep on **CIP** |

**Conclusion:** Keep CIP (`aphyt` + `NativeCipTransport`) as the sole motion/tag/SDO transport. Added optional read-only [fins_diag.py](../src/fins_diag.py) (`FinsDiagnosticClient`, `9600/UDP`) and [tools/fins_diag_tool.py](../tools/fins_diag_tool.py) for tagless NJ301 CPU status (`0601`), PLC clock (`0701`), CPU error log (`2102`), and direct `DM`/`CIO`/`WR`/`HR` word reads (verified offline via [tests/test_fins_diag.py](../tests/test_fins_diag.py)).

---

## Phase 11: v1.5.0 — Native Pure-Python Sync CIP Transport (`NativeCipTransport`)
*Zero-dependency synchronous EtherNet/IP CIP transport (`socket`/`struct`) for Omron NJ301-1100 (`44818/TCP`), engineered to drop in seamlessly behind a shared `PlcTransport` interface alongside the existing `aphyt` backend. Model tags follow the Phase 7/8/10 convention (`[Model: Gemini Neon]` = protocol framing/codecs/concurrency; `[Model: Gemini Hydrogen]` = config/UI/CLI/packaging/tests; `[Model: Gemini Neon → Gemini Hydrogen]` = design with Neon, implement/test with Hydrogen; `[Model: Manual / Hardware]` = live NJ301 bench).*

### 11.1 Transport Abstraction & `AphytCipTransport` Seam (Completed)
- [x] **Define `PlcTransport` Protocol & Factory (`plc_transport.py`) `[Model: Gemini Neon]`:**
  - [x] Specify `PlcTransport` interface (`connect(ip, connect_timeout=3.0, reply_timeout=5.0)`, `close()`, `is_connected()`, `refresh_variables()`, `list_user_variables()`, `get_variable_types()`, `read_tag(name)`, `read_tags(names) -> dict[str, Any]`, `write_tag(name, value)`) and `TransportError` / `TagNotFoundError` exceptions
  - [x] Implement `create_transport(backend: str = "aphyt") -> PlcTransport` supporting `"aphyt"` and `"native_cip"` (with clean `ValueError` on unknown backend)
- [x] **Implement `AphytCipTransport` Wrapper (`plc_transport.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Wrap `aphyt.omron.NSeries` + [aphyt_patch.py](../src/aphyt_patch.py) inside `AphytCipTransport`, preserving `connect_explicit`, `register_session`, `update_variable_dictionary`, `unregister_session`, `close_explicit`, and single-tag `read_tags()` fallback
- [x] **Refactor `PlcWorker` to Use `PlcTransport` (`plc_worker.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Accept `connection_backend: str = "aphyt"` on `PlcWorker.__init__` and route `_connect_live()`, `_disconnect_live()`, `_read_live_tags()`, `_write_single()`, `_write_heartbeat()`, `_emit_discovered_symbols()`, `_step_sdo_queue()`, `_step_sdo_write_queue()`, `_step_drive_scan()`, and `_step_diag_requests()` through `self._transport`
  - [x] Use `self._transport.read_tags(...)` in `_read_live_tags()` so `NativeCipTransport` automatically batches core/optional reads via `0x0A` while `AphytCipTransport` remains 100% unchanged
  - [x] Keep `self._eip` compatibility or update existing `mocked aphyt` unit tests cleanly without breaking any Phase 1–10 tests

### 11.2 Native EtherNet/IP Framing & Omron CIP Codec (`native_cip.py`) (Completed)
- [x] **EtherNet/IP Encapsulation & TCP Framing (`native_cip.py`) `[Model: Gemini Neon]`:**
  - [x] Implement 24-byte EtherNet/IP encapsulation header pack/unpack (`command`, `length`, `session_handle`, `status`, `sender_context`, `options`) and deterministic `socket.create_connection` + `recv_exact()` with `SO_TCP_NODELAY` and socket close on timeout/partial frame
  - [x] Implement `RegisterSession` (`0x65`), `UnregisterSession` (`0x66`), and `SendRRData` (`0x6F`) UCMM Common Packet Format (Null Address Item `0x0000` + Unconnected Data Item `0x00B2`)
  - [x] Enforce bounded retry loop (max 3 retries, 30–90 ms backoff) on CIP General Status `0x02` (Resource Unavailable), mirroring [aphyt_patch.py](../src/aphyt_patch.py)
- [x] **CIP Path & Omron Data Type Codec (`native_cip.py`) `[Model: Gemini Neon]`:**
  - [x] Implement ANSI Extended Symbolic Segment (`0x91` + length + ASCII tag + even-byte pad) and Logical Class/Instance (`0x20`/`0x24`) path builders
  - [x] Implement little-endian encode/decode for all SoftHMI & NJ301 IEC types: `BOOL` (`0xC1`), `SINT` (`0xC2`), `INT` (`0xC3`), `DINT` (`0xC4`), `LINT` (`0xC5`), `USINT` (`0xC6`), `UINT` (`0xC7`), `UDINT` (`0xC8`), `ULINT` (`0xC9`), `REAL` (`0xCA`), `LREAL` (`0xCB`), `STRING` (`0xD0` 2-byte length prefix), `BYTE` (`0xD1`), `WORD` (`0xD2`), `DWORD` (`0xD3`), `LWORD` (`0xD4`)

### 11.3 Symbolic Read/Write (`0x4C`/`0x4D`), `0x0A` Batching & Symbol Discovery (Completed)
- [x] **Single-Tag Read (`0x4C`) & Typed Write (`0x4D`) (`native_cip.py`, `plc_transport.py`) `[Model: Gemini Neon]`:**
  - [x] Implement `read_tag(name)` (`0x4C`, `elem_count=1`) decoding CIP data type code + payload (and 2-byte `WORD`/`UINT` handling compatible with `_cip_to_int`)
  - [x] Implement `write_tag(name, value)` (`0x4D`) using cached PLC variable type code from symbol discovery (with `0x4C` or `GetAttributeAll` type lookup fallback for uncached tags)
- [x] **Multiple Service Packet (`0x0A`) Batch Reader (`native_cip.py`, `plc_transport.py`) `[Model: Gemini Neon]`:**
  - [x] Pack `0x4C` sub-requests into `0x0A` Multiple Service Packet frames respecting the NJ301 UCMM `502`-byte request/reply budget (auto-chunking into minimal frames per poll cycle)
  - [x] Handle CIP `0x1E` (Embedded Service Error) cleanly: return valid values for succeeding sub-tags and surface per-tag status (`0x05` Path Destination Unknown, etc.) so missing optional tags are detected without failing the whole batch
- [x] **Omron Symbol Dictionary Discovery (`native_cip.py`, `plc_transport.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Query Omron Tag Name Server (`Class 0x6A` / `GET_INSTANCE_LIST_EX2` `0x5F`) and Variable Object (`GetAttributeAll` `0x01`) to populate user-published variable names, canonical casing, and IEC/CIP type names for `TagWatchDialog`, `TagAuditDialog`, and `plc_tag_checker.py`

### 11.4 Config Persistence, Backend Selector, Audit Tools & Packaging (Completed)
- [x] **Persist `connection_backend` Setting (`config_manager.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Add `"connection_backend": "aphyt"` to `DEFAULT_CONFIG` and validate against `("aphyt", "native_cip")` in `_merge_config_dict()` (preserving bundle export/import compatibility)
- [x] **UI Backend Selector & i18n (`hmi_designer.py`, `main.py`, `ui_customization.py`, `i18n.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Add `Connection Backend` (`aphyt (Default)` / `Native Sync CIP (0x0A Batch)`) selector in `HmiDesignerDialog` (Engineer-gated, applied while disconnected) without regressing `1024×720` layout clearance
  - [x] Add EN/ES translations in `i18n.py` and log active backend in `PlcWorker` startup/connection messages (`softhmi.plc`)
- [x] **Audit Tools & PyInstaller Spec (`tag_audit_dialog.py`, `tools/plc_tag_checker.py`, `SoftHMI.spec`, `package_release.ps1`) `[Model: Gemini Hydrogen]`:**
  - [x] Route `run_tag_audit()` (`tag_audit_dialog.py`) and `tools/plc_tag_checker.py` through `create_transport(backend)` and add `--backend` CLI option
  - [x] Add `plc_transport` and `native_cip` to `SoftHMI.spec` `hidden_imports` and `package_release.ps1`

### 11.5 Loopback Mock CIP Server & Transport Parity Test Suite (Completed)
- [x] **Build In-Process Loopback Mock NJ301 CIP Server (`tests/test_native_cip.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Implement a lightweight `socketserver` / `threading` TCP mock server speaking `0x65` `RegisterSession`, `0x66` `UnregisterSession`, `0x6F` `SendRRData`, `0x4C`, `0x4D`, `0x0A` (including `0x1E` partial errors), `0x02` busy retry, and `0x6A`/`0x5F` symbol listing
  - [x] Verify framing, all IEC/CIP types (`BOOL`, `WORD`, `UINT`, `DINT`, `UDINT`, `LREAL`, `STRING`), timeout cleanup on stalled sockets, and `0x0A` multi-chunk batching
- [x] **Transport Parity & `PlcWorker` Integration Tests (`tests/test_plc_transport.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Verify `AphytCipTransport` vs `NativeCipTransport` parity across `PlcWorker` (live poll, parameter readback, SDO mailbox tags, `TagAuditDialog`, `plc_tag_checker.py`)
  - [x] Verify `config_manager.py` round-trip, `SoftHMI.spec` hidden imports, `ruff check .`, and full `pytest -q` pass

### 11.6 Live NJ301-1100 Hardware Verification & Rollout
- [ ] **Bench Verification on `192.168.250.1` `[Model: Manual / Hardware]`:**
  - [x] Run `tools/plc_tag_checker.py --ip 192.168.250.1 --backend native_cip` and confirm `48/48` `Test Ladder (Section0)` tags + `HMI_Sts_EStop` discovery *(verified `48/48` + `HMI_Sts_EStop` + `63` globals + `0x0A` batching, 2026-12-17)*
  - [ ] Benchmark poll cycle latency (`poll_ms`) of `NativeCipTransport` (`0x0A` batching) vs `AphytCipTransport` over 5+ minutes of jog/move/SDO operations and verify clean disconnect/reconnect on Ethernet cable pull *(50-cycle 32-tag live benchmark on `192.168.250.1`, 2026-12-17: `NativeCipTransport` `avg=26.94 ms` / `p95=30.04 ms` vs `AphytCipTransport` `avg=98.21 ms` / `p95=103.14 ms` — **3.65× faster**; 5-min soak & physical cable-pull test pending)*

---

## Phase 12: v1.5.0 — Dynamic 3-Axis Live Control, Overview Dashboard & PLC Templates (Completed)
- [x] **Simultaneous Live Multi-Axis Polling & G5 Status Parity (`axis_manager.py`, `tag_profiles.py`, `plc_worker.py`, `sdo_mailbox.py`) `[Model: Gemini Neon]`:**
  - [x] Poll summary telemetry (`pos`, `vel`, `torque`, `servo_on`, `homed`, `busy`, `fault`, `error_id`) for all configured axes simultaneously (`0x0A` batching on `NativeCipTransport`, round-robin on `aphyt`)
  - [x] Resolve `HMI_Act_FollowErr` and optional live G5 status tags (`HMI_Sts_G5Warning`, `HMI_Sts_CiA402Mode`, `HMI_Sts_TorqueLim`) per axis prefix, with SDO-cached live fallback from `sdo_mailbox.py`
  - [x] Add thread-safe `stop_all_axes()`, `servo_off_all_axes()`, `enqueue_write_for_axis()`, `enqueue_pulse_for_axis()`, and `enqueue_move_relative_for_axis()` (with `MultiAxisSimulator.write()` per-axis routing)
- [x] **Dynamic Multi-Axis Overview Dialog, Trend Overlay & Sequences (`multi_axis_dialog.py`, `ui_axis.py`, `ui_telemetry.py`, `main.py`, `sequence_runner.py`, `ui_sequence.py`, `i18n.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Add `MultiAxisOverviewDialog` rendering 1..N axis cards dynamically with live state, per-axis Servo/Home/Stop/Select, and global `STOP ALL` / `SERVO OFF ALL` `[Model: Gemini Hydrogen]`
  - [x] Add compact `All Axes...` and `STOP ALL` axis-bar buttons visible when `len(axes) > 1` (verified `1024×720` clearance in EN & ES) `[Model: Gemini Hydrogen]`
  - [x] Add Tab 2 `All Axes Vel` (`chk_show_all_axes_trend`) multi-axis velocity overlay curves with aligned buffers across axis switch, unit change, and CSV replay `[Model: Gemini Hydrogen]`
  - [x] Add optional `axis_id` routing to `SequenceStep` / `SequenceRunner` for multi-axis recipes without active-axis switching `[Model: Gemini Hydrogen]`
- [x] **3-Axis Sysmac PLC Templates & Generator (`sysmac_plc/FB_HMI_Axis.st`, `sysmac_plc/HMI_MultiAxis_3Axes_Example.st`, `tools/smc2_tool.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Create W508-compliant reusable `FB_HMI_Axis` Function Block ST template and 3-axis POU example `[Model: Gemini Neon]`
  - [x] Add `gen-multiaxis` CLI subcommand to `tools/smc2_tool.py` generating deduplicated N-axis Sysmac Global Variable TSVs verified with `sync` & `verify_archive()` `[Model: Gemini Hydrogen]`
- [x] **Read-Only Omron FINS/UDP Diagnostic Client & CLI (`fins_diag.py`, `tools/fins_diag_tool.py`, `tests/test_fins_diag.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Implement zero-dependency `FinsDiagnosticClient` (`9600/UDP`) for tagless `0601` CPU status/mode, `0701` BCD PLC clock, `2102` error log, and `0101` `DM`/`CIO`/`WR`/`HR`/`AR` word reads `[Model: Gemini Neon]`
  - [x] Add standalone CLI [tools/fins_diag_tool.py](../tools/fins_diag_tool.py), packaging hooks, and `MockOmronFinsUdpServer` loopback tests `[Model: Gemini Hydrogen]`

---

## Phase 13: v1.6.0 — USB Direct Tool (Omron PLC & Accurax G5 Servo Drive)
*Dedicated bench commissioning, drive-backup, and PLC-recovery tool over direct USB, keeping EtherNet/IP CIP (`NativeCipTransport` / `aphyt`) as the primary 100 ms cyclic motion transport. Reference drivers in local `Drivers/` are **gitignored** (`Drivers/`, `*.sys`, `*.cat`) and never uploaded to GitHub.*

### Reference Driver Analysis (`Drivers/`, Local Only)
- **Accurax G5 Servo Drive (`R88D-KN02H-ECT`, CN7 mini-USB):** `Drivers/G5-Series/PTUsbDrvS7.Inf` → **`VID_0590&PID_0085`** (`"OMRON Servo"`, Class `PTUDS7`, ClassGUID `{1EB03B55-83D1-43ff-952B-8997FD50E0C1}`, WDM driver `PTUsbDrvS7.sys` using `IoRegisterDeviceInterface` + bulk pipes — *not* a Virtual COM port). Shares hardware/protocol lineage with Panasonic MINAS A5 (`PTUsbDrv*`).
- **Omron SYSMAC PLC / NS HMI:** `Drivers/PLC_NS/64bit/Omrcomusb.inf` → **`VID_0590&PID_005B`** (`"OMRON SYSMAC PLC Device"`, `PortName="OMR"`, `\Device\NSX_CUSB`) and **`VID_0590&PID_004E`** (`"OMRON NS Device"`, `PortName="NS"`), WDM driver `NSX_CUSB.sys` using `IoRegisterDeviceInterface` + symbolic link `\DosDevices\OMR*` (*not* a Virtual COM port).
- **Architecture Decision:** Build USB Direct with pluggable Win32 `SetupAPI`/`CreateFile` (coexists with official Omron drivers and Sysmac Studio / CX-Drive) plus optional `WinUSB`/`pyusb` bulk backends and a `MockUsbTransport` for offline CI testing.

### 13.1 Windows USB Discovery & Driver Health Inspector (`usb_discovery.py`) (Completed)
- [x] **Define Omron USB Hardware Catalog & Device Model (`usb_discovery.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Define `OmronUsbDevice` dataclass (`vid`, `pid`, `device_kind`, `friendly_name`, `instance_id`, `driver_service`, `driver_version`, `problem_code`, `interface_path`, `ready`) and known `VID_0590` catalog (`PID_0085` Accurax G5 Servo, `PID_005B` SYSMAC PLC, `PID_004E` NS HMI, plus generic `VID_0590` NJ301 fallback) `[Model: Gemini Hydrogen]`
  - [x] Implement driver health evaluator (`check_driver_health()`) flagging `PTUDS7`, `NSX_CUSB`, `WinUSB`, or `Missing/Error` with local `Drivers/` install guidance (never bundling `Drivers/`) `[Model: Gemini Hydrogen]`
- [x] **Implement Win32 SetupAPI / CfgMgr32 Enumerator (`usb_discovery.py`) `[Model: Gemini Neon]`:**
  - [x] Implement zero-dependency `ctypes` bindings for `setupapi.dll` (`SetupDiGetClassDevsW`, `SetupDiEnumDeviceInfo`, `SetupDiGetDeviceRegistryPropertyW`, `SetupDiEnumDeviceInterfaces`, `SetupDiGetDeviceInterfaceDetailW`) and `cfgmgr32.dll` (`CM_Get_DevNode_Status`) `[Model: Gemini Neon]`
  - [x] Filter present USB devices by `VID_0590`, resolve Device Interface symbolic paths for `PTUDS7` (`{1EB03B55-83D1-43ff-952B-8997FD50E0C1}`) and `NSX_CUSB` (`\DosDevices\OMR*`), and degrade gracefully on non-Windows hosts `[Model: Gemini Neon]`
- [x] **Add Offline Discovery Tests (`tests/test_usb_direct.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Test `VID_0590` parsing, `PID_0085` / `PID_005B` / `PID_004E` / unknown-NJ301 classification, and healthy vs. missing-driver status using mocked SetupAPI records `[Model: Gemini Hydrogen]`

### 13.2 Pluggable USB Direct Transport Layer (`usb_transport.py`) (Completed)
- [x] **Define `UsbDirectTransport` Protocol & Errors (`usb_transport.py`) `[Model: Gemini Neon]`:**
  - [x] Specify `UsbDirectTransport` protocol (`open`, `close`, `is_open`, `write`, `read`, `transact`, `ioctl`, `reset_pipes`) and `UsbTransportError` / `UsbTimeoutError` / `UsbDriverNotReadyError` exceptions `[Model: Gemini Neon]`
  - [x] Implement `create_usb_transport(backend)` factory supporting `"win32"`, `"pyusb"`, and `"mock"` `[Model: Gemini Hydrogen]`
- [x] **Implement Win32 Overlapped Handle, Optional PyUSB & Mock Transports (`usb_transport.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Implement `Win32DeviceHandleTransport` using `ctypes` `CreateFileW` (`FILE_FLAG_OVERLAPPED`), `ReadFile`, `WriteFile`, `DeviceIoControl`, and `CancelIoEx` with deterministic timeouts for native `PTUsbDrvS7.sys` / `NSX_CUSB.sys` handles `[Model: Gemini Neon]`
  - [x] Implement optional lazy-imported `PyUsbBulkTransport` (`pyusb` / `libusb` bulk OUT/IN endpoints when WinUSB is bound via Zadig) `[Model: Gemini Neon]`
  - [x] Implement `MockUsbTransport` with scripted request/response hooks and timeout/error injection for offline CI tests `[Model: Gemini Hydrogen]`

### 13.3 Accurax G5 Direct USB Protocol (`g5_usb_direct.py`) (Completed)
- [x] **Implement G5 CN7 USB Framing & Checksum Codec (`g5_usb_direct.py`) `[Model: Gemini Neon]`:**
  - [x] Implement G5 / MINAS A5 CN7 packet framing, checksum verification, retry/timeout handling, and transport IOCTL/bulk dispatch hooks (wire trace verified in 13.6) `[Model: Gemini Neon]`
  - [x] Reuse [g5_catalog.py](../src/g5_catalog.py), [g5_decoders.py](../src/g5_decoders.py), and [error_codes.py](../src/error_codes.py) to decode model identity, Unit Version, statuswords (`6041h`/`4000h`/`60FDh`), and `Main.Sub` alarms `[Model: Gemini Hydrogen]`
- [x] **Implement Standalone Bench Drive Operations (`g5_usb_direct.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Implement read-only drive identity read, full `Pn*` parameter dump, alarm/history read, and export directly into [drive_snapshots.py](../src/drive_snapshots.py) format without needing an NJ301 PLC `[Model: Gemini Hydrogen]`
  - [x] Implement Servo-OFF-interlocked parameter write & EEPROM save gated behind an explicit `allow_hardware_writes` safety flag (locked OFF until Phase 13.6 bench trace passes) `[Model: Gemini Neon]`

### 13.4 Omron PLC Direct USB Diagnostics & Bench Probe (`plc_usb_direct.py`, `tools/usb_direct_tool.py`) (Completed)
- [x] **Implement FINS-over-USB Framing for `NSX_CUSB` (`plc_usb_direct.py`) `[Model: Gemini Neon]`:**
  - [x] Wrap [fins_diag.py](../src/fins_diag.py) commands (`0601` CPU status, `0701` clock, `2102` error log, `0101` `DM`/`CIO`/`WR`/`HR` reads) over `UsbDirectTransport` for `PID_005B` (`NSX_CUSB.sys`) `[Model: Gemini Neon]`
  - [x] Add safe read-only **USB Bench Probe** (`probe_usb_device()`) inspecting device descriptors, interface paths, and driver readiness without issuing unsafe writes `[Model: Gemini Neon]`
- [x] **Build Standalone USB Direct CLI (`tools/usb_direct_tool.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Implement subcommands `scan`, `driver-check`, `probe`, `g5-info`, `g5-dump --output <snapshot.json>`, and `plc-status` with clear exit codes (`0`/`1`/`2`) `[Model: Gemini Hydrogen]`
  - [x] Add unit tests for CLI subcommands and `MockUsbTransport` protocol round-trips in `tests/test_usb_direct.py` `[Model: Gemini Hydrogen]`

### 13.5 In-App USB Direct Dialog, i18n, Packaging & Offline Tests (`usb_direct_dialog.py`, `ui_diagnostics.py`, `i18n.py`, `SoftHMI.spec`, `package_release.ps1`) (Completed)
- [x] **Build Engineer-Gated USB Direct Dialog (`usb_direct_dialog.py`, `ui_diagnostics.py`, `i18n.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Create non-modal `UsbDirectDialog` listing live Omron USB devices (`VID_0590`), driver status badges, **Refresh**, **Probe**, **Dump G5 Snapshot → Drive Params**, and **Read PLC USB Status** `[Model: Gemini Hydrogen]`
  - [x] Wire Engineer-gated launcher in Tab 3 Diagnostics + EN/ES translations in [i18n.py](../src/i18n.py) while verifying zero regression on `1024×720` clearance (EN & ES, normal & `touch_mode=True`) `[Model: Gemini Hydrogen]`
- [x] **Update Packaging & Verify Offline Suite (`SoftHMI.spec`, `package_release.ps1`, `tests/test_usb_direct.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Add `usb_discovery`, `usb_transport`, `g5_usb_direct`, `plc_usb_direct`, and `usb_direct_dialog` to [SoftHMI.spec](../scripts/SoftHMI.spec) and standalone CLI deps to [package_release.ps1](../scripts/package_release.ps1) (verifying `Drivers/` is never packaged or committed) `[Model: Gemini Hydrogen]`
  - [x] Add GUI/dialog & packaging tests in `tests/test_usb_direct.py` and verify `ruff check .` + full `pytest -q` pass `[Model: Gemini Hydrogen]`

### 13.6 Live Hardware Bench Capture & Verification
- [ ] **Capture Physical USB Descriptors & Wire Traces `[Model: Manual / Hardware]`:**
  - [ ] Connect physical NJ301-1100 and `R88D-KN02H-ECT` (CN7) via USB, run `tools/usb_direct_tool.py scan` and `probe`, and record exact NJ301 PID and driver bindings `[Model: Manual / Hardware]` *(2026-12-17 partial scan: NJ301 `VID=0x0590 PID=0x0088` `usbser` `COM9` recorded; G5 `VID=0x0590 PID=0x0085` `PTUDS7` blocked by Windows Code 39 driver load failure — `probe` pending)*
  - [ ] Capture read-only Wireshark/USBPcap traces during CX-Drive (`PTUsbDrvS7.sys`) and Sysmac Studio (`NSX_CUSB.sys`) sessions to confirm exact IOCTL codes and handshake bytes `[Model: Manual / Hardware]`
- [ ] **Bench Read-Only Validation Before Enabling Writes `[Model: Manual / Hardware]`:**
  - [ ] Verify `tools/usb_direct_tool.py g5-dump` matches `.smc2` / live CoE SDO parameter values 100% on `R88D-KN02H-ECT` `[Model: Manual / Hardware]`
  - [ ] Verify `tools/usb_direct_tool.py plc-status` against physical NJ301-1100 USB port before unlocking any USB write command `[Model: Manual / Hardware]`

### 13.7 Accurax G5 USB "Disable CN1 I/O" Bench Helper (`g5_usb_direct.py`, `g5_catalog.py`, `tools/usb_direct_tool.py`, `usb_direct_dialog.py`) (Completed)
- [x] **CN1 I/O Disable Preset & Safe Restore Flow (`g5_usb_direct.py`, `g5_catalog.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Register `3401h`–`3407h`, `3410h`, and `6065h` in `g5_catalog.py` and define the bench-verified CN1-disable preset: `3504.00`/`Pn504 = 1` (disable POT/NOT Error `38.0`, Attr `C`), `3400.00`–`3407.00`/`Pn400.0–Pn407.2 = 0x00000000` (all 8 CN1 inputs `0: Disabled - Contact NO` across Pos/Speed/Torque; defaults `94h/81h/82h/22h/28h/21h/20h/2Eh`, Attr `C`), `3410.00`/`Pn410.0–Pn410.2 = 0x00000000` (disable CN1 Output 1 `BKIR` default `03h`, Attr `C`; keep `3411.00`/`Pn411` `READY` intact), optional `6065.00`/`Pn739 = 2097152` (`8 × 262,144 pls` Following Error Window, Attr `A`, default `100000`), EEPROM save (`1010:01` = `0x65766173`), and Config (`4100h` = `0x666E6F63`) `[Model: Gemini Neon]`
  - [x] Implement `apply_no_cn1_preset(widen_following_error=False, backup_path=...)` and `restore_snapshot()` on `G5UsbDirectClient` with automatic pre-write `DriveSnapshot` backup, Servo-OFF interlock (`validate_sdo_write`), and `allow_hardware_writes` gate (unlocked after Phase 13.6 trace verification) `[Model: Gemini Neon → Gemini Hydrogen]`
- [x] **CLI Command, Engineer-Gated UI Action & Tests (`tools/usb_direct_tool.py`, `usb_direct_dialog.py`, `i18n.py`, `tests/test_usb_direct.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Add `g5-disable-cn1 [--widen-following-error] [--backup <snapshot.json>] [--apply-writes]` CLI subcommand in `tools/usb_direct_tool.py` with dry-run preview by default and explicit CN8 STO jumper + 24 VDC holding brake safety reminders `[Model: Gemini Hydrogen]`
  - [x] Add Engineer-gated **"Disable CN1 I/O (Bench Setup)"** action, optional Following Error Window checkbox, & double-confirmation dialog in `UsbDirectDialog` with EN/ES translations in `i18n.py`, auto-backup notice, and post-write power-cycle prompt `[Model: Gemini Hydrogen]`
  - [x] Add offline tests in `tests/test_usb_direct.py` covering auto-backup, Servo-ON refusal, `allow_hardware_writes=False` guard, `3400`–`3407`/`3410`/`3504`/`6065` writes, and snapshot restore (`ruff check .` + `pytest -q`) `[Model: Gemini Hydrogen]`

---

## Phase 14: v1.6.0-beta.1 — Public MIT Release, Repo Organization & Automation (Completed)
- [x] **MIT Licensing, Notices & Safety Policy:** Added [LICENSE](../LICENSE), [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md), [SECURITY.md](../SECURITY.md), AI-assisted development notice, reference/project credits, and trademark & non-affiliation notices in EN & ES
- [x] **Zero-Dependency Default CIP Backend (`NativeCipTransport`):** Switched `DEFAULT_BACKEND` to `native_cip`, moved GPLv2 `aphyt` to optional [requirements-aphyt.txt](../requirements-aphyt.txt), and excluded `aphyt` from [SoftHMI.spec](../scripts/SoftHMI.spec)
- [x] **Clean Repository Structure:** Organized modules into `src/`, build/release scripts into `scripts/`, docs into `docs/`, added [tools/README.md](../tools/README.md), [sysmac_plc/README.md](../sysmac_plc/README.md), [CONTRIBUTING.md](../CONTRIBUTING.md), and `.github/ISSUE_TEMPLATE/*`
- [x] **Bilingual Docs & UI Polish:** Added [README.es.md](../README.es.md) with language switcher and Simulation Mode screenshots, fixed Live Axis Status layout jitter (`QSizePolicy.Ignored` + 50/50 grid stretch), and escaped `&` → `&&` in `QGroupBox` titles (`tests/test_wave3_quality.py`)
- [x] **Public GitHub Launch & CI/CD:** Published clean `v1.6.0-beta.1` release, added tag-triggered [.github/workflows/release.yml](../.github/workflows/release.yml) automation, and enabled `main` branch protection requiring the `test` CI check

---

## Phase 15: v1.7.0 — Bench Usability, In-App FINS & 3-Axis Stage Visualizer (Completed)

### 15.1 G5 USB Snapshot Restore CLI & Dialog (`g5-restore`) (Completed)
- [x] **CLI `g5-restore` Subcommand (`tools/usb_direct_tool.py`, `tools/README.md`) `[Model: Gemini Hydrogen]`:**
  - [x] Add `g5-restore --input <snapshot.json> [--backend ...] [--target ...] [--no-save-eeprom] [--apply-writes] [--unlock-hardware-writes]` with dry-run parameter preview by default and Servo-OFF / `allow_hardware_writes` interlocks `[Model: Gemini Hydrogen]`
  - [x] Document `g5-restore` rollback workflow alongside `g5-disable-cn1` in [tools/README.md](../tools/README.md) `[Model: Gemini Hydrogen]`
- [x] **In-App Restore Action & Tests (`src/usb_direct_dialog.py`, `src/i18n.py`, `tests/test_usb_direct.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Add Engineer-gated **"Restore G5 Snapshot..."** button in `UsbDirectDialog` (JSON file picker, parameter-count confirmation dialog, `restore_snapshot()` call, and post-write power-cycle notice) `[Model: Gemini Hydrogen]`
  - [x] Add EN/ES translations in [src/i18n.py](../src/i18n.py) and offline CLI/GUI restore tests in [tests/test_usb_direct.py](../tests/test_usb_direct.py) (`ruff check .` + `pytest -q`) `[Model: Gemini Hydrogen]`

### 15.2 In-App FINS/UDP PLC Diagnostics Dialog (`src/fins_diag_dialog.py`, `src/ui_diagnostics.py`) (Completed)
- [x] **Build Non-Modal `FinsDiagDialog` & Async `QThread` Worker (`src/fins_diag_dialog.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Execute `FinsDiagnosticClient` queries (`0601` CPU status/mode, `0701` PLC clock, `2102` CPU error log, `0101` `DM`/`CIO`/`WR`/`HR`/`AR` word reads) in a background `QThread` (with synthetic NJ301 response in Simulation Mode) so the GUI never blocks `[Model: Gemini Neon]`
  - [x] Render CPU mode pill (`RUN`/`MONITOR`/`PROGRAM`), PLC clock, error-log table, and interactive memory viewer (`AREA:ADDR:COUNT` displaying hex, unsigned, and signed 16-bit values) `[Model: Gemini Hydrogen]`
- [x] **Wire Tab 3 Launcher, Packaging & Tests (`src/ui_diagnostics.py`, `src/i18n.py`, `scripts/SoftHMI.spec`, `tests/test_fins_diag.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Add compact **PLC FINS Info** button in Tab 3 Diagnostics (preserving `1024×720` clearance in EN & ES) and register `fins_diag_dialog` in [scripts/SoftHMI.spec](../scripts/SoftHMI.spec) `[Model: Gemini Hydrogen]`
  - [x] Add Simulation Mode + loopback `MockOmronFinsUdpServer` dialog tests in [tests/test_fins_diag.py](../tests/test_fins_diag.py) `[Model: Gemini Hydrogen]`

### 15.3 Dynamic 3-Axis X-Y / X-Y-Z Stage & Trajectory Visualizer (`src/stage_visualizer.py`, `src/stage_visualizer_dialog.py`) (Completed)
- [x] **Pure-Python 3-Axis Projection & Trajectory Buffer (`src/stage_visualizer.py`) `[Model: Gemini Neon]`:**
  - [x] Create zero-Qt trajectory ring buffer and orthogonal (`X-Y`, `X-Z`) + isometric `3D→2D` projection helpers tracking live `(X, Y, Z)` positions from multi-axis telemetry, software travel limits, and planned `SequenceStep` waypoints `[Model: Gemini Neon]`
- [x] **Interactive `StageVisualizerDialog`, Packaging & Tests (`src/stage_visualizer_dialog.py`, `src/ui_axis.py`, `src/i18n.py`, `scripts/SoftHMI.spec`, `tests/test_stage_visualizer.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Render live toolhead marker, trail history, travel-limit bounding box, view-mode selector (`Top X-Y` / `Side X-Z` / `Isometric 3D`), **Clear Trail** button, and axis legend `[Model: Gemini Hydrogen]`
  - [x] Wire **Stage View...** launcher in `MultiAxisOverviewDialog` / axis bar (`len(axes) >= 2`), add EN/ES keys in [src/i18n.py](../src/i18n.py), register in [scripts/SoftHMI.spec](../scripts/SoftHMI.spec), and add unit + GUI tests in `tests/test_stage_visualizer.py` (`1024×720` verified) `[Model: Gemini Hydrogen]`

### 15.4 Classroom Demo Recipes, Cross-Platform Linux CI & Stage Screenshot (`v1.7.0-beta.1`) (Completed)
- [x] **Built-in Classroom Sequence Demo Recipes & Waypoint Sync (`src/sequence_runner.py`, `src/ui_sequence.py`, `src/ui_axis.py`, `src/i18n.py`) `[Model: Gemini Hydrogen]`:** Added `get_builtin_demo_recipes()` (`Single-Axis Indexing`, `3-Axis Pick & Place`, `Endurance Back-and-Forth`), Tab 4 `Demo Recipes` menu (`btn_seq_demo`, EN/ES, role-gated), and live `StageVisualizerDialog` planned-waypoint sync (`1024×720` verified)
- [x] **Cross-Platform Linux CI Job (`.github/workflows/ci.yml`, `src/designer_launcher.py`, `tests/test_estop_and_lite.py`) `[Model: Gemini Hydrogen]`:** Added `test-linux` (`ubuntu-latest`) running `ruff check .` + `pytest -q` under offscreen Qt6 while preserving Windows `test` branch-protection status check
- [x] **3-Axis Stage Visualizer Screenshot (`assets/screenshots/stage_visualizer.png`, `README.md`, `README.es.md`) `[Model: Gemini Hydrogen]`:** Captured live Simulation Mode 3D isometric trajectory screenshot and embedded it in bilingual READMEs

### 15.5 Automated `v1.7.0-beta.1` Release Verification (`.github/workflows/release.yml`) (Completed)
- [x] Tag and push `v1.7.0-beta.1` after Windows + Linux CI pass on `main`, and verify `.github/workflows/release.yml` publishes `SoftHMI-Lite.exe` + `SoftHMI_Lite_Release_*.zip` (run `49664371461` succeeded in `3m7s`)

---

## Phase 16: v1.8.0 Backlog — USB Direct Tools Expansion (`UsbDirectDialog`, `G5UsbDirectClient`, `PlcUsbDirectClient`, `FinsDiagDialog`, `tools/usb_direct_tool.py`)

### 16.1 Dialog UX, Async Worker & Offline Classroom Bench (`src/usb_direct_dialog.py`, `src/drive_snapshots.py`, `src/i18n.py`) (Completed)
- [x] **Async `QThread` USB Worker & Progress/Cancel (`src/usb_direct_dialog.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Move USB probe, `Pn*` dump, preset write, and snapshot restore off the GUI thread into a cancellable `QThread` worker with progress bar so timeouts never freeze the HMI `[Model: Gemini Neon → Gemini Hydrogen]`
- [x] **USB Hot-Plug Auto-Refresh (`src/usb_direct_dialog.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Refresh `tbl_devices` automatically on cable plug/unplug while the dialog is open (2 s active poll or Windows `WM_DEVICECHANGE`) `[Model: Gemini Hydrogen]`
- [x] **Offline "Mock USB Bench" Simulation Toggle (`src/usb_direct_dialog.py`, `src/usb_transport.py`, `src/i18n.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Add a Simulation/Classroom toggle loading synthetic NJ301 (`NSX_CUSB`) + Accurax G5 (`PTUsbDrvS7`) devices backed by `MockUsbTransport` so students can practice USB probing, CN1-disable dry runs, and snapshot restore without hardware `[Model: Gemini Hydrogen]`
- [x] **Pre-Restore & `.smc2` Visual Parameter Diff Preview (`src/usb_direct_dialog.py`, `src/drive_snapshots.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Display a color-coded *"Current Drive vs. Backup / `.smc2`"* diff table before committing `restore_snapshot()` or comparing a live CN7 USB dump against a Sysmac `.smc2` project `[Model: Gemini Hydrogen]`

### 16.2 Accurax G5 CN7 Standalone Commissioning (`src/g5_usb_direct.py`, `src/usb_direct_dialog.py`, `src/g5_catalog.py`, `tools/usb_direct_tool.py`) (Completed)
- [x] **Searchable Full `Pn*` Parameter Editor (`src/usb_direct_dialog.py`, `src/g5_catalog.py`, `src/g5_usb_direct.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Add a searchable/filterable `Pn*` parameter grid over CN7 USB with Servo-OFF & `allow_hardware_writes` interlocks plus one-click **Save EEPROM (`1010:01`)**, **Apply Config (`4100:00`)**, and **Factory Restore (`1011:01`)** `[Model: Gemini Neon → Gemini Hydrogen]`
- [x] **Additional One-Click Bench Presets (`src/g5_usb_direct.py`, `src/usb_direct_dialog.py`, `tools/usb_direct_tool.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Add **Safe Bench Torque Cap (30%)** (`60E0h`/`60E1h = 300`) and **Restore Factory CN1 I/O Defaults** (`3504h=0`, `3400h–3407h` & `3410h` restored to Omron factory defaults `94h/81h/82h/22h/28h/21h/20h/2Eh` & `03h`) `[Model: Gemini Hydrogen]`
- [x] **Live G5 CN7 Status & Alarm History Tab (`src/usb_direct_dialog.py`, `src/g5_usb_direct.py`, `src/error_codes.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Surface `read_drive_info()` and `G5_USB_CMD_ALARM_HISTORY` (`0x20`) in a dedicated status tab showing active `E.xx` fault + EN/ES corrective action, CiA 402/STO/CN1 status bits, and drive alarm history `[Model: Gemini Hydrogen]`
- [x] **3-Drive Clone Workflow (`src/g5_usb_direct.py`, `src/usb_direct_dialog.py`, `tools/usb_direct_tool.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Add **Clone Drive 1 → Drives 2 & 3** helper that dumps a source drive over CN7 USB, strips node/serial identity fields, backs up the target drive automatically, and applies matching tuning/I/O config `[Model: Gemini Neon → Gemini Hydrogen]`
- [x] **Low-Speed, Torque-Capped USB Bench Test Run / Jog *(Phase 13.6+)* (`src/g5_usb_direct.py`, `src/usb_direct_dialog.py`) `[Model: Gemini Neon]`:**
  - [x] Add optional hold-to-run CN7 USB test jog capped at `≤ 30%` torque and `≤ 100 RPM` to verify `U/V/W` phasing, encoder direction, and 24 VDC brake release before EtherCAT wiring *(gated behind `[Model: Manual / Hardware]` live trace verification)* `[Model: Gemini Neon]`

### 16.3 NJ301 PLC Direct USB (`NSX_CUSB`) Expansions (`src/fins_diag_dialog.py`, `src/plc_usb_direct.py`, `src/usb_direct_dialog.py`) (Completed)
- [x] **Unify `FinsDiagDialog` with `Direct USB (NSX_CUSB)` Transport (`src/fins_diag_dialog.py`, `src/plc_usb_direct.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Add a transport selector (`Ethernet FINS/UDP` vs. `Direct USB NSX_CUSB`) so `FinsDiagDialog` can read CPU status (`0601`), PLC clock (`0701`), error log (`2102`), and `DM`/`CIO`/`WR`/`HR` memory over the front-panel USB cable `[Model: Gemini Neon → Gemini Hydrogen]`
- [x] **PLC EtherNet/IP IP Recovery & Auto-Fill (`src/plc_usb_direct.py`, `src/usb_direct_dialog.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - [x] Read the NJ301's configured EtherNet/IP IP address over USB and offer a one-click **"Copy IP to Main HMI"** action `[Model: Gemini Neon → Gemini Hydrogen]`

### 16.4 Live Bench Bring-Up Trace Logger (Phase 13.6 Aid) (`src/usb_transport.py`, `tools/usb_direct_tool.py`, `src/usb_direct_dialog.py`) (Offline Tooling Completed; Hardware Trace Pending)
- [x] **Built-in Hex Frame & Win32 IOCTL Trace Logger (`src/usb_transport.py`, `tools/usb_direct_tool.py`, `src/usb_direct_dialog.py`) `[Model: Gemini Hydrogen]`:**
  - [x] Add `--trace` CLI flag and toggleable hex trace log in `UsbDirectDialog` writing raw TX/RX frames and Win32 IOCTL results to `logs/usb_trace_*.log` `[Model: Gemini Hydrogen]`
- [ ] **Physical NJ301 + Accurax G5 USB Trace Verification (`[Model: Manual / Hardware]`)**:
  - [ ] Capture and verify live `PTUsbDrvS7` & `NSX_CUSB` framing on physical bench hardware before unlocking `allow_hardware_writes=True` `[Model: Manual / Hardware]`

---

## Phase 17: v1.8.x Audit Remediation (`v1.8.0-beta.1` Post-Merge Hardening)
*Derived from the post-merge audit of `v1.8.0-beta.1` (`4711184`). Broken into small, atomic subtasks sized for `[Model: Gemini Hydrogen]`, reserving `[Model: Gemini Neon]` strictly for subtle `QThread`/dead-man-jog concurrency and Win32 overlapped-I/O memory-lifetime invariants (3 subtasks total).*

### Wave A — Safety, Threading & Protocol Correctness (3 `[Model: Gemini Neon]` + 6 `[Model: Gemini Hydrogen]`) (Completed)
- [x] **A.1a `UsbDirectDialog` `QThread` Close & `reject()` Lifecycle (`src/usb_direct_dialog.py`) (`C1`) `[Model: Gemini Neon]`:**
  - [x] Override `reject()` and guard `closeEvent()` / `hideEvent()` with `_closing` & `shiboken6.isValid(self)` so `_on_worker_finished` never respawns threads on a closed dialog; detach/clean up timed-out workers
- [x] **A.1b `FinsDiagDialog` `_FinsQueryThread` Cancellation & `reject()` (`src/fins_diag_dialog.py`) (`C1`) `[Model: Gemini Hydrogen]`:**
  - [x] Add cancellation flag/check, clear `self._thread = None` on finish, and handle `reject()` cleanly in `_FinsQueryThread` / `FinsDiagDialog`
- [x] **A.2a USB Bench Jog Dead-Man Release & Event Filter (`src/usb_direct_dialog.py`) (`C2`) `[Model: Gemini Neon]`:**
  - [x] Install an `eventFilter` on `UsbDirectDialog` and jog buttons to stop jog on `WindowDeactivate`, `FocusOut`, `Hide`, `Leave`, and tab switches; drain `_pending_jog_stop` even when cancelled; only set `_jog_active = True` when `_start_async_op()` succeeds; disable jog buttons while busy; send synchronous jog-stop on dialog close
- [x] **A.2b Pre-Jog Drive Status & STO Interlock (`src/g5_usb_direct.py`) (`C2`) `[Model: Gemini Hydrogen]`:**
  - [x] Check live drive status/STO state before commanding `bench_test_jog()` and refuse jog if faulted or STO is active
- [x] **A.3a Omron G5 `PnXYZ` ↔ CoE `0x3XYZ` Hex Indexing (`src/smc2_reader.py`, `src/g5_catalog.py`) (`H1`) `[Model: Gemini Hydrogen]`:**
  - [x] Align `pn_to_coe()` and `list_writable_g5_usb_params()` to Omron G5 BCD/hex CoE indexing (`Pn410 = 0x3410`, `Pn312 = 0x3312`, `Pn014 = 0x3014`, resolving `0x3013`/`0x3014`/`0x3312`/`0x3410` mismatch)
- [x] **A.3b CN7 Frame Codec Guards & Dead Constant Cleanup (`src/g5_usb_direct.py`) (`M`) `[Model: Gemini Hydrogen]`:**
  - [x] Enforce `len(data) <= 255` in `pack_g5_frame()`, validate reply `node_id`/status in `_transact_cmd()`, decode `U32` unsigned in `read_parameter()`, and remove unused `G5_SAFE_TORQUE_CAP_30_PRESET`
- [x] **A.4a Win32 Overlapped I/O `ctypes` Signatures & `CancelIoEx` Safety (`src/usb_transport.py`) (`H2`) `[Model: Gemini Neon]`:**
  - [x] Define explicit `argtypes`/`restype` (`c_void_p`) for all `kernel32` calls (`CreateEventW`, `CloseHandle`, `CancelIoEx`, `GetOverlappedResult`, `WriteFile`, `ReadFile`, `DeviceIoControl`), check `NULL` event handles, and wait on `GetOverlappedResult(..., True)` after `CancelIoEx` before freeing overlapped buffers
- [x] **A.4b `_Overlapped` Deduplication, `PyUsb` Cleanup & `interface_path` (`src/usb_transport.py`, `src/usb_discovery.py`) (`M`) `[Model: Gemini Hydrogen]`:**
  - [x] Deduplicate `_Overlapped` in `src/usb_transport.py`, close leaked `dev` handles on partial failure in `PyUsbBulkTransport.open()`, and populate/handle `interface_path` safely in `src/usb_discovery.py`
- [x] **A.5 Cross-Thread Mock Checkbox Snapshot & Safe `WM_DEVICECHANGE` (`src/usb_direct_dialog.py`) (`H4`) `[Model: Gemini Hydrogen]`:**
  - [x] Snapshot `chk_mock_bench.isChecked()` on the GUI thread before spawning `_UsbOperationThread`, and guard `nativeEvent` `QTimer.singleShot` with `self` context, `shiboken6.isValid(self)`, `isVisible()`, and `_worker` idle check

### Wave B — Security, Packaging, Layout & Cleanup (All `[Model: Gemini Hydrogen]`) (Completed)
- [x] **B.1 Release Zip CLI Dependencies (`src/smc2_reader.py`, `scripts/package_release.ps1`) (`H3`) `[Model: Gemini Hydrogen]`:**
  - [x] Import `DEFAULT_TAG_PROFILE, TAG_PROFILES` from `tag_profiles` (not `plc_worker`) in [src/smc2_reader.py](../src/smc2_reader.py) and add `app_paths.py` to `$ToolDep` in [scripts/package_release.ps1](../scripts/package_release.ps1) so packaged CLI tools run without `ModuleNotFoundError`
- [x] **B.2 Role Downgrade Guard for Open `UsbDirectDialog` (`src/ui_admin.py`, `src/usb_direct_dialog.py`) (`H5`) `[Model: Gemini Hydrogen]`:**
  - [x] Close or lock open `self._usb_direct_dialog` whenever `set_user_role()` downgrades below Engineer
- [x] **B.3 Safe `Copy IP to Main HMI` Connected Guard (`src/ui_diagnostics.py`, `src/usb_direct_dialog.py`) (`H5`) `[Model: Gemini Hydrogen]`:**
  - [x] Block `_on_usb_plc_ip_recovered()` while `self.worker is not None` and return status so `UsbDirectDialog` never reports false copy success
- [x] **B.4 USB Write & Factory Restore Confirmations (`src/usb_direct_dialog.py`) (`H6`) `[Model: Gemini Hydrogen]`:**
  - [x] Require typed `"RESTORE"` double-confirmation on USB Factory Restore (`1011:01`), add confirmation prompts for `Write Edited` / `Save EEPROM` / `Apply Config`, and respect Mock Bench `dry_run` in `_on_clone_drive_clicked`
- [x] **B.5 Atomic Snapshot Saves & Timestamped Backups (`src/drive_snapshots.py`, `src/usb_direct_dialog.py`) (`H6`) `[Model: Gemini Hydrogen]`:**
  - [x] Make `save_drive_snapshot()` atomic (`os.replace`) and use timestamped backup filenames
- [x] **B.6 Tab 3 Toolbar Placement & `1024×720` Dialog Wrapping (`main.py`, `src/usb_direct_dialog.py`, `src/fins_diag_dialog.py`) (`H7`) `[Model: Gemini Hydrogen]`:**
  - [x] Insert `btn_usb_direct` and `btn_fins_diag` into `layout_plc_tools_bar` (not `grp_alarm_log`'s outer `QVBoxLayout`) in [main.py](../main.py), and wrap wide button rows in `UsbDirectDialog` & `FinsDiagDialog` so zero widgets clip or overlap at `1024×720` in EN & ES
- [x] **B.7 CLI Dead-Code & Dialog Helper Deduplication (`tools/usb_direct_tool.py`, `src/usb_direct_dialog.py`) (`M`) `[Model: Gemini Hydrogen]`:**
  - [x] Remove duplicate unreachable `if args.cmd == "g5-clone":` block in [tools/usb_direct_tool.py](../tools/usb_direct_tool.py) and extract shared device-selection / transport-context helpers in [src_usb/usb_direct_dialog.py](../src_usb/usb_direct_dialog.py)

### Wave C — i18n, Docs & Hardening Tests (All `[Model: Gemini Hydrogen]`) (Completed)
- [x] **C.1 Externalize Hardcoded Strings & Fix i18n Keys (`src/i18n.py`, `src/usb_direct_dialog.py`, `src/fins_diag_dialog.py`, `src/ui_diagnostics.py`) (`M`) `[Model: Gemini Hydrogen]`:**
  - [x] Externalize remaining hardcoded English strings in `UsbDirectDialog`, `FinsDiagDialog`, and `ui_diagnostics.py`, fix literal `&&` in `dlg.stage_viz.title`, and remove or wire unused `restore_confirm_*` keys
- [x] **C.2 Live Retranslation of Open USB & FINS Dialogs (`src/ui_customization.py`, `src/usb_direct_dialog.py`, `src/fins_diag_dialog.py`) (`M`) `[Model: Gemini Hydrogen]`:**
  - [x] Retranslate/sync open `UsbDirectDialog` and `FinsDiagDialog` instances in `apply_language()`
- [x] **C.3 Update Docs for Phase 16 / `v1.8.0-beta.1` (`README.md`, `README.es.md`, `tools/README.md`, `docs/TODO.md`) (`M`) `[Model: Gemini Hydrogen]`:**
  - [x] Document Phase 16 USB Direct & FINS-over-USB capabilities in [README.md](../README.md), [README.es.md](../README.es.md), and [tools/README.md](../tools/README.md), and clean up stale Phase 16 heading/status labels
- [x] **C.4 Protocol, Transport & CLI Hardening Tests (`tests/test_usb_direct.py`, `tests/test_fins_diag.py`) (`M`) `[Model: Gemini Hydrogen]`:**
  - [x] Add tests covering `PnXYZ` hex mapping, `Win32`/`PyUSB` guards & non-Windows fallback, `PlcUsbDirectClient.read_error_log()`, malformed FINS/G5 packets, atomic snapshot saves, and CLI exit-code error cases
- [x] **C.5 Dialog Lifecycle, Safety & Layout Hardening Tests (`tests/test_usb_direct.py`, `tests/test_fins_diag.py`) (`M`) `[Model: Gemini Hydrogen]`:**
  - [x] Add tests covering `UsbDirectDialog` & `FinsDiagDialog` `Esc`/close lifecycle, jog-stop dead-man release, role-downgrade lock/close, `Copy IP` connected guard, and `1024×720` EN/ES geometry clearance

---

## Phase 18: Feature Freeze — Connection Mode Selector & Standalone USB App Spin-Out
*Feature freeze policy: No new HMI features after 18.1; focus shifts to physical hardware commissioning, bugfixes, and spinning out the USB utilities into a dedicated standalone app.*

### 18.1 Top-Bar Connection Mode Selector (`cbo_conn_mode`) `[Model: Gemini Hydrogen]`
- [x] **Replace visible `chk_sim_mode` with `cbo_conn_mode` (`main.py`, `src/i18n.py`, `src/ui_admin.py`, `src/ui_customization.py`):** Offer `Simulation`, `EtherNet/IP (Native)`, and `EtherNet/IP (aphyt)` in a compact top-bar dropdown, keeping `chk_sim_mode` hidden and bi-directionally synced for backwards compatibility, role gating, HMI Designer sync, and EN/ES live retranslation (`tests/test_wave3_quality.py`)

### 18.2 Standalone USB Bench App Spin-Out (`SoftHMI-USB.exe`)
- [x] **18.2a Standalone USB App Shell (`usb_bench_main.py`) `[Model: Gemini Hydrogen]`:** Create standalone Qt entrypoint hosting `UsbDirectDialog` + USB `FinsDiagDialog` launcher, EN/ES switcher, dark QSS styling, and `--smoke-test` flag with zero `pyqtgraph`/`numpy`/CIP imports
- [x] **18.2b Standalone Packaging (`scripts/SoftHMI-USB.spec`, `scripts/build_exe.ps1`, `scripts/package_release.ps1`) `[Model: Gemini Hydrogen]`:** Add `-UsbBench` build/package target producing `dist/SoftHMI-USB.exe` (excluding `pyqtgraph`, `numpy`, Qt Designer, `aphyt`) with `--smoke-test` verification
- [x] **18.2c Slim Main Operator HMI (`main.py`, `src/ui_diagnostics.py`, `src/ui_admin.py`, `src/ui_customization.py`, `scripts/SoftHMI.spec`) `[Model: Gemini Hydrogen]`:** Remove `btn_usb_direct` / `_usb_direct_dialog` from the main operator HMI (retaining Ethernet FINS/UDP `FinsDiagDialog`) and update `SoftHMI.spec` + affected GUI tests
- [x] **18.2d Standalone USB App Tests & Docs (`tests/test_usb_bench_app.py`, `README.md`, `README.es.md`, `tools/README.md`) `[Model: Gemini Hydrogen]`:** Add headless smoke/EN-ES/`1024×720` tests for `usb_bench_main.py` and document `SoftHMI.exe` vs `SoftHMI-USB.exe` in bilingual READMEs
- [x] **18.2f Separate `src_usb/` Source Folder & Decouple `FinsDiagDialog` (`src_usb/`, `src/fins_diag_dialog.py`, `scripts/SoftHMI.spec`, `.github/workflows/release.yml`) `[Model: Gemini Neon]`:** Move the 5 USB modules into `src_usb/`, make USB imports optional in `src/fins_diag_dialog.py` so `SoftHMI.exe` is 100% USB-free, and build/publish `SoftHMI-USB.exe` in `release.yml`
- [ ] **18.2e Hardware Trace Verification (`[Model: Manual / Hardware]`):** Capture and verify live `PTUsbDrvS7` & `NSX_CUSB` framing on physical NJ301 + `R88D-KN02H-ECT` hardware (Phase 13.6) before enabling live USB hardware writes

### 18.3 Post-`v1.8.0-beta.2` Audit Remediation (Hygiene & Packaging) (Completed)
*Derived from the post-`v1.8.0-beta.2` project audit (`658c829`). All subtasks are atomic and sized for `[Model: Gemini Hydrogen]` per the Task Decomposition & Model Rule.*
- [x] **18.3a Update `CHANGELOG.md` for `v1.8.0-beta.2` (`CHANGELOG.md`) `[Model: Gemini Hydrogen]`:** Document Phase 17 hardening, Phase 18.1 (`cbo_conn_mode`), Phase 18.2 (`SoftHMI-USB.exe` & `src_usb/` split), Tab 2 peak-stats overlap fix, and Stage Visualizer auto-fit scaling
- [x] **18.3b Upgrade GitHub Actions to Node 24-Compatible Versions (`.github/workflows/ci.yml`, `.github/workflows/release.yml`) `[Model: Gemini Hydrogen]`:** Bump `actions/checkout`, `actions/setup-python`, and `actions/upload-artifact` to Node 24-compatible major versions to eliminate runner deprecation annotations
- [x] **18.3c Slim `-UsbBench` Release Zip (`scripts/package_release.ps1`) `[Model: Gemini Hydrogen]`:** Exclude non-USB CIP CLI tools (`plc_tag_checker.py`, `native_cip.py`, `plc_transport.py`, `aphyt_patch.py`) when packaging `-UsbBench` so `SoftHMI_USB_Release_*.zip` is strictly USB/FINS-focused
- [x] **18.3d Prune Unused i18n Keys (`src/i18n.py`) `[Model: Gemini Hydrogen]`:** Remove `btn.usb_direct`, `dlg.usb_direct.ip_copy_blocked_connected`, and `dlg.usb_direct.ip_copy_blocked_role` left unused after spinning `UsbDirectDialog` out of the main HMI, preserving 100% EN↔ES parity
- [x] **18.3e Extended Lint Cleanup (`src/axis_dialog.py`, `tools/smc2_tool.py`, `src/native_cip.py`, `src/ui_customization.py`) `[Model: Gemini Hydrogen]`:** Resolve `ruff --select B` warnings (`B023` loop-var binding in `axis_dialog.py`, `B008` default-arg call in `smc2_tool.py`, and `zip(..., strict=True)` `B905` in `native_cip.py`/`ui_customization.py`)
- [x] **18.3f Optional `.smc2` XML Parser Hardening (`src/smc2_reader.py`, `tools/smc2_tool.py`, `requirements.txt`) `[Model: Gemini Hydrogen]`:** Switch `xml.etree.ElementTree` parsing to `defusedxml` (or add safe XML entity guards) if untrusted `.smc2` archives will be opened (`S314`)
- *Note on Large Monoliths:* `src_usb/usb_direct_dialog.py` (1,980 lines), `main.py` (1,632 lines), and `src/plc_worker.py` (1,586 lines) are intentionally left unsplit under the Phase 18 feature freeze unless touched by future bugfixes.

---

## Phase 19: v1.8.x Post-Audit Remediation — Motion Safety, Protocol Integrity & System Hardening

*Feature freeze remains in effect (no new HMI features; large monoliths remain unsplit). Merged from the post-Phase-18.3 source, protocol, and security audits (`8e9cdf9`). Optimized for `[Model: Gemini Hydrogen]` (26 subtasks across Waves A–D & F), reserving `[Model: Gemini Neon]` strictly for `PlcWorker` queue concurrency (`A.2a`) and independent raw-byte CIP fixture authoring (`D.1a`).*

### Phase 19 Implementation Authorization Gate

- **Unblocked Pre-Bench Safety Fixes (may proceed before expanded hardware testing):** Confirmed hardware-independent safety and memory defects (`A.1a`–`A.1c`, `A.2a`–`A.2b`, `A.3`, `A.4`, `C.4`, `C.5`), WinUSB userspace transport (`F.1`–`F.4`), and non-hardware hygiene (`D.3a`–`D.5b`) may be fixed and unit-tested prior to energizing expanded hardware tests so known hazards are not carried onto the bench.
- **Hardware-Gated Protocol & PLC Changes (`A.5`, `Wave B`, `C.1`–`C.3`, `D.1a`–`D.2`, `F.5`):** May begin only after:
  - [ ] Expanded hardware-testing coverage has been completed on physical NJ301 / Accurax G5 hardware. *(2026-12-17 CIP/EtherCAT bench done: `NativeCipTransport` `48/48` + `63` globals, `ECAT OP`, `SERVO ON`, `HOMED`, `EC_CoESDORead` on Node 2; remaining: `EC_CoESDOWrite`, 1 s watchdog trip, `262,144 pls/rev` 1:1 move, and G5 USB via WinUSB)*
  - [ ] Observed hardware behavior and live CIP/USB traces have been documented. *(2026-12-17: 50-transaction live CIP wire capture `logs/cip_wire_capture_20261217.txt`, `26.94 ms` vs `98.21 ms` benchmark, and NJ301 `PID=0x0088` `usbser` trace documented; G5 USB trace pending WinUSB)*
  - [ ] Existing safety behavior (E-Stop, STO, watchdog, limits) has been evaluated against physical hardware.
  - [ ] Hardware-specific firmware quirks have been distinguished from confirmed software defects.
  - [ ] The Phase 19 backlog has been reviewed against hardware findings and explicitly authorized.

Until the hardware gate is met:
- All hardware-gated Phase 19 tasks (`A.5`, `Wave B`, `C.1`–`C.3`, `D.1a`–`D.2`, `F.5`) remain `[ ]` and their source files are not modified under this phase.
- No hardware-dependent or Wave E item is marked completed based on simulation or emulator results.
- Passing the authorization gate permits implementation; it does not establish hardware readiness or production safety.

### Wave A — Motion Safety, PLC Watchdog & Sequence Correctness

#### A.1 Multi-Axis Command Routing (`C7`)
- [x] **A.1a Worker Strict Axis Lookup (`src/plc_worker.py`) `[Model: Gemini Hydrogen]`:** Remove `self.tags` fallback in `__WRITE_AXIS_KEY__`, `__PULSE_AXIS_KEY__`, and `__EXEC_MOVE_AXIS__`; reject unknown `axis_id` with an explicit error log and no write.
- [x] **A.1b Sequence Missing-Axis Fault (`src/sequence_runner.py`) `[Model: Gemini Hydrogen]`:** Remove primary-axis telemetry fallback when an explicit `step.axis_id` is missing; raise an axis-specific sequence fault and abort execution.
- [x] **A.1c Multi-Axis Safety Regression Tests (`tests/test_wave4_safety.py`) `[Model: Gemini Hydrogen]`:** Add tests proving an invalid `MC_Axis002` command or sequence step never writes to `MC_Axis000` (`NotificationTimeoutSeconds=60`).

**Acceptance:** An invalid `MC_Axis002` request must never generate a command targeting `MC_Axis000` or another configured axis.

#### A.2 Priority Stop & Jog-Clear Preemption (`M17`)
- [x] **A.2a `PlcWorker` Priority Queue & Stop Flush (`src/plc_worker.py`) `[Model: Gemini Neon]`:** Replace FIFO `self._write_queue` (`queue.Queue`) with `queue.PriorityQueue` using a monotonic tie-breaker so `cmd_stop`, jog clears (`cmd_jog_fwd`/`cmd_jog_rev` `False`), `__STOP_ALL_AXES__`, and `__SERVO_OFF_ALL_AXES__` run at priority `0` ahead of routine writes (priority `1`), and flush queued `__EXEC_MOVE__`/`__EXEC_MOVE_AXIS__`/`__START_JOG__` items on stop while preserving `_interruptible_sleep` and `_scheduled_resets` safety.
- [x] **A.2b Stop Preemption Regression Tests (`tests/test_wave1_safety.py`, `tests/test_wave4_safety.py`) `[Model: Gemini Hydrogen]`:** Add unit tests proving a queued stop preempts pending parameter/move writes and prevents queued moves from firing after stop (`NotificationTimeoutSeconds=60`).

**Acceptance:** `MC_Stop` and jog-release commands must preempt pending routine writes and cancel queued moves.

#### A.3 Numeric Condition Evaluation (`src/sequence_runner.py`, `tests/test_sequence_and_readback.py`) (`H21`) `[Model: Gemini Hydrogen]`
- [x] Fix `evaluate_condition()` so numeric values are not converted into Booleans during comparison (preserve Boolean semantics for actual Boolean tags; support `0`, `1`, negative, and float values across `==`, `!=`, `>`, `>=`, `<`, `<=`) and add tests (`NotificationTimeoutSeconds=60`).

**Acceptance:** `5000 >= 0` and `2 > 1` must evaluate `True` without breaking Boolean tag conditions.

#### A.4 Sequence Jump Watchdog (`src/sequence_runner.py`, `tests/test_sequence_and_readback.py`) (`H22`) `[Model: Gemini Hydrogen]`
- [x] Add a maximum consecutive `JumpIf` count and a sequence-wide elapsed-time watchdog not reset by `_begin_step()`, reset only on `start()`, faulting and safely aborting on expiration; add tests (`NotificationTimeoutSeconds=60`).

**Acceptance:** An unconditional or permanently true jump loop must terminate deterministically with a sequence fault.

#### A.5 PLC Watchdog Latch & `startpg` Interlock (`sysmac_plc/HMI_Interface.st`, `sysmac_plc/FB_HMI_Axis.st`, `sysmac_plc/Section0_Ladder_Guide.md`) (`M18`) `[Model: Gemini Hydrogen]` *(Hardware-Gated)*
- [ ] Latch `wd_trip` until `HMI_Cmd_Reset` is pulsed (keeping `fbStop` active) and clear `startpg` on `wd_trip` or explicitly document `startpg` as a hardware-maintained selector; mirror in `FB_HMI_Axis.st` where applicable.

**Acceptance:** A heartbeat timeout leaves the axis stopped and requires explicit operator reset before motion can resume.

### Wave B — Native CIP Protocol Integrity *(Hardware-Gated)*

#### B.1 EtherNet/IP Response Correlation (`src/native_cip.py`, `tests/test_native_cip.py`) (`H23`) `[Model: Gemini Hydrogen]`
- [ ] Validate encapsulation `reply_cmd`, `reply_session` (handling `RegisterSession`), `sender_context`, and `reply_status` in `_transact_eip()`; reject mismatches with `TransportError` and add mismatch tests (`NotificationTimeoutSeconds=60`).

**Acceptance:** No unexpected EtherNet/IP encapsulation response may be accepted as a successful transaction.

#### B.2 CIP Service Response Validation (`src/native_cip.py`, `tests/test_native_cip.py`) (`H24`) `[Model: Gemini Hydrogen]`
- [ ] Validate `reply.reply_service == (request_service | 0x80)` in `_execute_cip()`, preserving embedded service error (`0x1E`) handling; add mismatched service tests (`NotificationTimeoutSeconds=60`).

**Acceptance:** A CIP response with an unexpected service code must not be treated as a successful response.

#### B.3 Strict STRING Payload Validation (`src/native_cip.py`, `tests/test_native_cip.py`) (`H25`) `[Model: Gemini Hydrogen]`
- [ ] Verify `len(payload) >= 2 + str_len` in `decode_cip_value()` for `CIP_STRING`, validate UTF-8 decoding behavior, and add zero-length, max-length, truncated, and malformed string tests (`NotificationTimeoutSeconds=60`).

**Acceptance:** Invalid or truncated strings must never silently produce apparently valid diagnostic values.

### Wave C — Discovery, Parser & Memory/Bounds Hardening

#### C.1 Tag Discovery Integrity (`src/native_cip.py`, `tests/test_native_cip.py`) (`M13`) `[Model: Gemini Hydrogen]` *(Hardware-Gated)*
- [ ] Reject short Tag Name Server responses, detect incomplete symbol enumeration, preserve the previous valid symbol dictionary until a full refresh succeeds, and add interrupted-discovery tests (`NotificationTimeoutSeconds=60`).

**Acceptance:** Incomplete discovery must fail cleanly without overwriting a previously valid symbol dictionary.

#### C.2 Multiple Service Packet Offset Validation (`src/native_cip.py`, `tests/test_native_cip.py`) (`M14`) `[Model: Gemini Hydrogen]` *(Hardware-Gated)*
- [ ] Validate all MSP offsets against the offset-table boundary (`>= 2 + 2 * reply_count` and `<= len(reply.data)`), require strictly ascending non-overlapping offsets, validate each embedded response boundary, and add malformed-packet tests (`NotificationTimeoutSeconds=60`).

**Acceptance:** Malformed Multiple Service Packet responses must be rejected without interpreting unrelated bytes as valid CIP responses.

#### C.3 Symbolic Tag Path Validation (`src/native_cip.py`, `tests/test_native_cip.py`) (`M15`) `[Model: Gemini Hydrogen]` *(Hardware-Gated)*
- [ ] Replace permissive `re.split(r"\[|\]|\.", clean)` in `build_symbolic_path()` with strict grammar validation rejecting unmatched brackets, empty segments, trailing chars after array indexes, and non-numeric indexes while preserving valid nested struct/array paths; add tests (`NotificationTimeoutSeconds=60`).

**Acceptance:** Invalid user-provided tag paths must be rejected before generating CIP packets.

#### C.4 Win32 `DeviceIoControl` `out_size` Guard & IRP Drain (`src_usb/usb_transport.py`, `tests/test_usb_direct.py`) (`M19`) `[Model: Gemini Hydrogen]`
- [x] Reject negative `out_size` (`ValueError`) in `Win32DeviceHandleTransport.ioctl()` before passing `nOutBufferSize` to `DeviceIoControl`, call `CancelIoEx` + blocking `GetOverlappedResult(..., True)` on any non-`WAIT_OBJECT_0` exit in `_wait_overlapped()`, and add mocked-`kernel32` tests (`NotificationTimeoutSeconds=60`).

**Acceptance:** Negative `out_size` cannot wrap to an unsigned `DWORD` buffer overflow, and failed waits always drain pending IRPs before freeing buffers.

#### C.5 Bounded `.smc2` ZIP Decompression & `defusedxml` Pin (`src/smc2_reader.py`, `tools/smc2_tool.py`, `requirements.txt`, `THIRD_PARTY_NOTICES.md`, `tests/test_smc2_import_and_sdo.py`, `tests/test_smc2_tool.py`) (`M20`) `[Model: Gemini Hydrogen]`
- [x] Enforce per-entry (`25 MB`) and cumulative (`100 MB`) uncompressed size caps on `.xml` members before `zf.read()` in `src/smc2_reader.py` and `tools/smc2_tool.py`, pin `defusedxml` in `requirements.txt` (and document in `THIRD_PARTY_NOTICES.md`), and add oversized-member tests (`NotificationTimeoutSeconds=60`).

**Acceptance:** Malformed or high-ratio `.smc2` archives fail with `Smc2ReadError` instead of exhausting memory.

### Wave D — Independent Verification, Auth & Release Hygiene

#### D.1 Independent CIP Protocol Fixtures (`M16`) *(Hardware-Gated)*
- [ ] **D.1a Author Independent Golden Wire Fixtures (`tests/fixtures/native_cip/`) `[Model: Gemini Neon]`:** Construct raw-byte EtherNet/IP encapsulation, Omron Read/Write Tag, STRING/numeric, MSP, and malformed/truncated fixtures from spec and live NJ301 captures without using `native_cip.py` encoders.
- [ ] **D.1b Wire Fixture Parametrization Tests (`tests/test_native_cip.py`) `[Model: Gemini Hydrogen]`:** Load and assert all golden and malformed fixtures in pytest (`NotificationTimeoutSeconds=60`).

**Acceptance:** Codec tests must detect shared encoder/decoder mistakes that the loopback emulator could conceal.

#### D.2 Protocol Conformance Documentation (`docs/NATIVE_CIP_CONFORMANCE.md`, `docs/TODO.md`) (`L7`) `[Model: Gemini Hydrogen]` *(Hardware-Gated)*
- [ ] Document supported CIP services, datatype mappings, NJ301 limitations, fixture provenance, and emulator vs. physical PLC verification status.

**Acceptance:** Protocol capabilities and verification status are clearly distinguished from unverified hardware assumptions.

#### D.3 Auth & Setup Bundle Hardening (`L8`)
- [x] **D.3a PBKDF2 Iteration Cap & 600k Default (`src/user_roles.py`, `tests/test_user_roles.py`) `[Model: Gemini Hydrogen]`:** Enforce `10_000 <= iters <= 2_000_000` in `verify_pin()`, bump `PIN_PBKDF2_ITERATIONS` to `600_000` for new hashes (keeping existing `100_000` hashes valid), and add tests (`NotificationTimeoutSeconds=60`).
- [x] **D.3b Setup Bundle PIN Import Guard (`src/ui_admin.py`, `tests/test_wave2_security_lifecycle.py`) `[Model: Gemini Hydrogen]`:** Preserve local PINs unless explicitly confirmed when importing a setup bundle in `import_setup_bundle()`, and add regression tests (`NotificationTimeoutSeconds=60`).

**Acceptance:** Tampered iteration counts cannot hang login, new hashes meet OWASP PBKDF2 guidance, and imported bundles do not silently overwrite local PINs.

#### D.4 SDO Mailbox Reset Failure Logging (`src/sdo_mailbox.py`, `tests/test_sdo_write.py`) (`L9`) `[Model: Gemini Hydrogen]`
- [x] Replace the 10 silent `except Exception: pass` blocks in `src/sdo_mailbox.py` with `log.debug(...)` / `log.warning(...)` and verify in tests (`NotificationTimeoutSeconds=60`).

**Acceptance:** Failed SDO mailbox resets are logged to `logs/softhmi.log` rather than silently discarded.

#### D.5 Supply-Chain Action Pinning & Release Checksums (`L10`)
- [x] **D.5a Pin GitHub Actions to Commit SHAs (`.github/workflows/ci.yml`, `.github/workflows/release.yml`) `[Model: Gemini Hydrogen]`:** Pin `actions/checkout`, `actions/setup-python`, `actions/upload-artifact`, and `softprops/action-gh-release` to full commit SHAs with `# vX` comments.
- [x] **D.5b Build Pinning & Release Checksums (`scripts/build_exe.ps1`, `scripts/package_release.ps1`, `.github/workflows/release.yml`) `[Model: Gemini Hydrogen]`:** Install `pyinstaller` from `requirements-dev.txt` in `build_exe.ps1`, and generate/publish `SHA256SUMS.txt` in `package_release.ps1` and `release.yml`.

**Acceptance:** CI/release workflows use immutable action SHAs, builds use pinned PyInstaller, and every release publishes verifiable SHA-256 checksums.

### Wave E — Hardware Verification Gate *(Tracked in Phases 2, 3, 13.6 & 18.2e — `[Model: Manual / Hardware]`)*

Open physical commissioning items remain mandatory release gates and must not be marked complete from simulation or loopback tests alone:
- [x] Native CIP live verification against NJ301 (Phase 3) *(verified 2026-12-17: `NativeCipTransport` `48/48` tags, `63` globals, `0x0A` batching, 50-transaction wire capture, FINS/UDP `RUN`, `HMI_Interface.st` Sysmac build fixes, `axis_configs_from_smc2` primary-axis prefix fix, and live `R88D-KN02H-ECT` Node 2 `ECAT OP` / `SERVO ON` / motion; noted 20-bit `262,144 pls/rev` scaling)*
- [ ] EtherCAT `OP` state, physical E-Stop/STO feedback mapping, PLC watchdog/ladder commissioning, and real axis travel/velocity limits (Phases 2–3) *(`ECAT OP` & `SERVO ON` verified 2026-12-17; E-Stop mapping, watchdog trip test, and 20-bit `262,144 pls/rev` limit verification remaining)*
- [ ] Accurax G5 SDO mailbox live verification & physical `PTUsbDrvS7`/`NSX_CUSB` USB trace verification before enabling `allow_hardware_writes=True` (Phases 13.6, 16.4 & 18.2e) *(2026-12-17 bench notes: `EC_CoESDORead` readback verified live on Node 2 `R88D-KN02H-ECT` Ver `2.1`; `EC_CoESDOWrite` & `1010:01` EEPROM write pending; NJ301 front USB `PID=0x0088` enumerates as `usbser` COM port and does not speak `NSX_CUSB` FINS; G5 `PID=0x0085` `PTUDS7` currently reports Windows Code 39 driver load failure)*

### Wave F — Windows Core Isolation (`WinUSB` + `pyusb` Userspace Transport)

*Replaces dependency on legacy Omron kernel drivers (`PTUsbDrvS7.sys`, `NSX_CUSB.sys`) blocked by Windows 11 Core Isolation (HVCI). Uses Microsoft's inbox `WinUSB.sys` + `PyUsbBulkTransport` (`pyusb`/`libusb`), laying the exact foundation needed for Linux (`usbfs`) next. Hardware writes remain gated behind `allow_hardware_writes=False` until live read-only verification passes.*

#### F.1 Core-Isolation Diagnostics & Zadig WinUSB Guide (`src_usb/usb_discovery.py`, `docs/WINUSB_SETUP.md`, `tests/test_usb_direct.py`) `[Model: Gemini Hydrogen]`
- [x] Update `evaluate_driver_health()` in `src_usb/usb_discovery.py` to detect HVCI/driver-load problem codes (e.g., `CM_PROB_FAILED_START` / code `39` & `52`) and recommend binding `WinUSB` via Zadig rather than reinstalling legacy Omron `.sys` drivers.
- [x] Add `docs/WINUSB_SETUP.md` documenting step-by-step Zadig `WinUSB` binding for `VID_0590&PID_0085` (G5 `CN7`) and `PID_005B` (NJ301), how to revert in Device Manager when CX-Drive / Sysmac Studio is needed, and the NJ301 Ethernet (`NativeCipTransport`) zero-driver alternative.

**Acceptance:** Code `39`/`52` driver failures report actionable `WinUSB` guidance, and `docs/WINUSB_SETUP.md` covers binding, reverting, and Ethernet fallback.

#### F.2 Auto-Route `WINUSB` Devices to `PyUsbBulkTransport` (`src_usb/usb_transport.py`, `src_usb/usb_direct_dialog.py`, `tools/usb_direct_tool.py`, `tests/test_usb_direct.py`) `[Model: Gemini Hydrogen]`
- [x] Route discovered devices with `driver_service` in `("WINUSB", "LIBUSBK", "LIBUSB0")` automatically to `PyUsbBulkTransport` (`f"{vid:04X}:{pid:04X}"`) instead of `Win32DeviceHandleTransport` (`CreateFileW`), since `WinUSB` requires `libusb` / `WinUsb_*` calls rather than raw `ReadFile`/`WriteFile`.
- [x] Add unit tests verifying automatic `pyusb` routing vs. `win32` routing (`NotificationTimeoutSeconds=60`).

**Acceptance:** Devices bound to `WinUSB`/`libusbK`/`libusb0` never attempt raw `CreateFileW` opens and route to `PyUsbBulkTransport`.

#### F.3 `PyUsbBulkTransport` Hardening & Endpoint Inspector (`src_usb/usb_transport.py`, `tools/usb_direct_tool.py`, `tests/test_usb_direct.py`) `[Model: Gemini Hydrogen]`
- [x] Resolve bundled `libusb-1.0.dll` explicitly via `usb.backend.libusb1.get_backend(find_library=...)` (checking `sys._MEIPASS` in frozen `SoftHMI-USB.exe`).
- [x] Add `control_transfer()` and `describe_endpoints()` (read-only interface/endpoint dump for bench bring-up), support optional `VID:PID@bus:addr` targeting for multi-drive benches, and replace `self._dev.reset()` in `reset_pipes()` with targeted `clear_halt()` on `ep_in`/`ep_out`.
- [x] Add mocked-`pyusb` unit tests (`NotificationTimeoutSeconds=60`).

**Acceptance:** `PyUsbBulkTransport` locates `libusb-1.0.dll` in dev and frozen builds, inspects endpoints read-only, and clears pipe halts without resetting the USB device.

#### F.4 `SoftHMI-USB.exe` Packaging & License Notices (`requirements-usb.txt`, `scripts/SoftHMI-USB.spec`, `scripts/build_exe.ps1`, `THIRD_PARTY_NOTICES.md`) `[Model: Gemini Hydrogen]`
- [x] Create `requirements-usb.txt` pinning `pyusb` (BSD-3) and `libusb-package` (MIT wrapper shipping LGPLv2.1 `libusb-1.0.dll`) so the main `SoftHMI.exe` build stays 100% USB-free.
- [x] Bundle `libusb-1.0.dll` dynamically in `scripts/SoftHMI-USB.spec` and document `pyusb` / `libusb` licenses in `THIRD_PARTY_NOTICES.md`; verify `SoftHMI-USB.exe --smoke-test` (`NotificationTimeoutSeconds=60`). *(offline spec/notices/tests verified; live `build_exe.ps1 -UsbBench` requires installing `requirements-usb.txt` with network access)*

**Acceptance:** `SoftHMI.exe` remains 100% free of USB/libusb dependencies while `SoftHMI-USB.exe` bundles `libusb-1.0.dll` with compliant notices.

#### F.5 Live Windows WinUSB Read-Only Bench Verification `[Model: Manual / Hardware]` *(Hardware-Gated)*
- [ ] With Windows Core Isolation **ON**, bind `VID_0590&PID_0085` (Accurax G5 `CN7`) to `WinUSB` via Zadig (or F.6 1-click once `WDI_SIMPLE_SHA256` is pinned) and run `tools/usb_direct_tool.py scan` and `probe --trace` to capture exact bulk IN/OUT endpoints and any required control-transfer init sequence.
- [ ] Verify `tools/usb_direct_tool.py g5-dump` matches `.smc2` / live EtherCAT CoE SDO values 100% before considering `allow_hardware_writes=True`.

**Acceptance:** Live read-only `g5-dump` over `WinUSB` matches `.smc2` and EtherCAT SDO readback 100% with Core Isolation enabled.

#### F.6 1-Click In-App `libwdi` WinUSB Driver Binder & Revert (`src_usb/winusb_installer.py`, `src_usb/usb_direct_dialog.py`, `tools/usb_direct_tool.py`, `scripts/SoftHMI-USB.spec`, `tests/test_winusb_installer.py`) `[Model: Gemini Hydrogen]`
- [x] Add `src_usb/winusb_installer.py` wrapping `wdi-simple.exe` (`pbatard/libwdi`, LGPLv3) via one-shot elevated `ShellExecuteExW("runas")` so SoftHMI stays non-elevated while binding Microsoft's inbox `WinUSB.sys` without manual Zadig setup.
- [x] Enforce a strict Omron allowlist (`VID = 0x0590`, `PID in {0x0085, 0x005B, 0x004E}` — excluding `0x0088` CDC `usbser.sys`), verify pinned SHA-256 of `wdi-simple.exe` before launch, close any open `PyUsbBulkTransport` handle first, treat UAC cancel (`ERROR_CANCELLED = 1223`) cleanly, and log installer output to `%LOCALAPPDATA%\SoftHMI\winusb_install.log`.
- [x] Add `revert_driver(dev)` running elevated `pnputil /remove-device "<instance_id>"` followed by `pnputil /scan-devices` so CX-Drive / Sysmac Studio can reclaim `PTUDS7` / `NSX_CUSB` in one click.
- [x] Wire `btn_bind_winusb` (enabled on `needs_winusb(dev)`, highlighted on Code `39`/`52`) and `btn_revert_driver` (enabled when `driver_service == "WINUSB"`) into `src_usb/usb_direct_dialog.py` on a background worker with automatic device-list refresh, and expose `bind-winusb` / `revert-driver` subcommands in `tools/usb_direct_tool.py`.
- [x] Add `scripts/fetch_libwdi.py` for fetching/verifying `wdi-simple.exe` (x64) into `third_party/libwdi/`, include it conditionally in `scripts/SoftHMI-USB.spec` with LGPLv3 attribution in `THIRD_PARTY_NOTICES.md`, and keep the main `SoftHMI.exe` build USB-free. *(run `scripts/fetch_libwdi.py` with network access and pin `WDI_SIMPLE_SHA256` before building `SoftHMI-USB.exe`)*
- [x] Add mocked unit tests in `tests/test_winusb_installer.py` verifying allowlist rejection, SHA-256 mismatch rejection, `needs_winusb()` logic (Code `39`/`52`, `WinUSB`, `PTUDS7`, `usbser`), UAC cancel/timeout handling, and `UsbDirectDialog` button states (`NotificationTimeoutSeconds=60`). *(verified: `ruff check .` clean, `39 passed in 7.83s`)*

**Acceptance:** Users can bind `WinUSB` (under HVCI) and revert to Omron drivers in one click from `UsbDirectDialog` or `usb_direct_tool.py` without downloading Zadig, while `SoftHMI.exe` stays 100% USB-free.

### Phase 19 Completion Criteria
- [ ] All Wave A–D & F (`F.1`–`F.4`, `F.6`) regression tests and independent CIP protocol fixtures pass (`NotificationTimeoutSeconds=60` per targeted run).
- [x] `ruff check .` and full `python -m pytest -q` pass (`NotificationTimeoutSeconds=180`; inspect log and terminate if teardown stalls after the final `passed`/`skipped` summary). *(verified 2026-12-18: `ruff check .` clean, `199 passed, 2 skipped` + `test_sim_mode.py` fixed & passed `1 passed in 13.45s` after isolating temp `config_path`)*
- [ ] No regressions in Simulation Mode or single-axis operation, and documentation accurately separates emulator vs. physical hardware verification.
- [ ] **Release policy:** No production hardware-readiness claim may be made until the Wave E physical commissioning and safety verification tasks are completed with documented test results.

---

## Phase 20: Offline Pure-Ladder (`.smc2` LD-Only) Generator (`tools/smc2_tool.py`)

*Full specification documented in [docs/SMC2_LADDER_SPEC.md](SMC2_LADDER_SPEC.md), derived from empirical Sysmac Studio v1.30–v1.60 `F7` builds (`SoftHMI_3Wire_Ladder_POC_v3.smc2`, `SoftHMI_3Wire_Servo_Ladder_v4.smc2` — 0 Errors, 48/48 `Standard (HMI_*)` + 5 3-wire `Publish Only` globals, zero ST POUs).*

- [x] **20.1 `VAR_EXTERNAL` Sync & Audit Profile Support (`tools/smc2_tool.py`) `[Model: Gemini Hydrogen]`:**
  - Extend `op_sync()` scope to accept `external` (targeting `Program0`'s `d926a489-*.xml` `<VariableGroup Name="VAR_EXTERNAL">`), automatically mirroring user `VAR_GLOBAL` tags referenced by generated Ladder rungs while excluding system `_EC_*` variables (such as `_EC_PDActive`).
  - Add `--profile` support (or auto-detect `Standard (HMI_*)` vs. `Test Ladder (Section0)`) in `smc2_tool.py audit` so pure-Ladder `Standard (HMI_*)` projects report `48/48` `[PASS]`.
- [x] **20.2 `LadderBuilder` v1.30 XML Generator (`tools/smc2_tool.py`) `[Model: Gemini Hydrogen]`:**
  - Implement `LadderBuilder` with `add_series_rung(comment, contacts, coil_var, set_coil=False, reset_coil=False)`, `add_fb_rung(comment, contacts, fb_def, fb_inst, in_pins, out_pins, out_coil_var)`, and `add_move_rung(comment, in_var, out_var, data_type)`.
  - Enforce `<Comment z:Id="3" />` string interning, `z:Size = N_elements + N_edges`, `<ReduceSizeFormat />` edge serialization, `<ConsecutiveLastId>` tracking, native `<PositiveTransitionSensing>true</PositiveTransitionSensing>` edge contacts, and `SectionUsingMCOrMcr` update (`true` → `false` when `MC`/`MCR` is removed).
- [x] **20.3 `build-ladder` CLI Subcommand & Templates (`tools/smc2_tool.py`) `[Model: Gemini Hydrogen]`:**
  - Add `python tools/smc2_tool.py build-ladder <base.smc2> -o <out.smc2> --template 3wire|servo|3wire-servo` generating pure-series Stop-dominant & Fault-dominant 3-wire rungs, `MC_Power` / `MC_Reset` / `MC_Stop` / `MC_Home` / `MC_MoveJog` / `MC_MoveRelative` / `MC_MoveAbsolute`, and `MOVE` telemetry rungs, and automatically running archive + `read_smc2()` validation.
- [x] **20.4 Pure-Ladder Generator Tests (`tests/test_smc2_tool.py`) `[Model: Gemini Hydrogen]`:**
  - Verify `VAR_EXTERNAL` sync (including `_EC_*` exclusion), `z:Size = N_elements + N_edges`, `<Comment z:Id="3">` interning, `SectionUsingMCOrMcr` update, and `build-ladder` templates (`NotificationTimeoutSeconds=60`).
- [x] **20.5 Optional v1.40+ NDJSON Ladder Backend & Parallel Branch Testing (`tools/smc2_tool.py`) `[Model: Gemini Neon → Gemini Hydrogen]`:**
  - Add `NdjsonLadderBuilder` (`CLs` + `VLs`) for patching v1.40–v1.60 `[SLWD version=1.0]` archives and complete cross-version parallel OR branch testing (promising early findings; default to pure-series + Set/Reset coils in v1.30 XML until verified).
- [ ] **20.6 Sysmac Studio `F7` & Live NJ301 Bench Verification `[Model: Manual / Hardware]`:**
  - Open generated `.smc2` projects in Sysmac Studio v1.30–v1.60, verify `Build Controller (F7)` = 0 Errors, and test 3-wire Start/Stop + SoftHMI motion on live NJ301 (`192.168.250.1`).

---

## Qt `objectName` ↔ Sysmac Studio 1.30 Global Variable Mapping Table

| Qt `objectName` | Qt Widget Class | Direction | Sysmac Studio Global Variable | IEC Data Type | Network Publish | Sysmac / PLCopen Mapping |
|---|---|---|---|---|---|---|
| `line_plc_ip` | `QLineEdit` | HMI Local | *(N/A — EIP Target IP)* | — | — | NJ301 Built-in EtherNet/IP Port IP (e.g. `192.168.250.1`) |
| `btn_connect` | `QPushButton` | HMI Local | *(N/A — Session Control)* | — | — | Opens/closes CIP session (`AphytCipTransport` or `NativeCipTransport`) |
| `cbo_conn_mode` | `QComboBox` | HMI Local | *(N/A — Connection Mode)* | — | — | Top-bar selector: `Simulation`, `EtherNet/IP (Native)`, or `EtherNet/IP (aphyt)` |
| `cbo_connection_backend` | `QComboBox` | HMI Local | *(N/A — Driver Selector)* | — | — | Selects `native_cip` (default) or `aphyt` in `HmiDesignerDialog` (synced with `cbo_conn_mode`) |
| `lbl_conn_status` | `QLabel` | HMI Local | *(N/A — Worker State)* | — | — | Displays `DISCONNECTED` / `SIMULATION MODE` / `CONNECTED` |
| `chk_sim_mode` | `QCheckBox` | HMI Local | *(N/A — Hidden/Synced)* | — | — | Hidden compatibility checkbox kept bi-directionally synced with `cbo_conn_mode` |
| *(no widget)* | — | HMI → PLC | `HMI_Heartbeat` | `UDINT` | `Publish Only` | PLC watchdog input (incremented every 100 ms by `PlcWorker`) |
| `tbl_alarm_log` (WDOG rows) | `QTableWidget` | PLC → HMI | `HMI_Sts_WdTrip`, `HMI_Sts_TravelBlocked` | `BOOL`, `BOOL` | `Publish Only` | PLC watchdog trip / travel-clamp refusal flags |
| `lbl_fault_banner` | `QLabel` | PLC → HMI | `HMI_Sts_AxisError`, `HMI_Sts_DriveFault`, `HMI_Sts_ErrorID` | `BOOL`, `BOOL`, `WORD` | `Publish Only` | `MC_Axis000.MFaultLvl.Active`, `MC_Axis000.DrvStatus.DrvAlarm`, `MC_Axis000.MFaultLvl.Code` |
| `btn_servo_on` | `QPushButton` | HMI ↔ PLC | `HMI_Cmd_ServoOn` (W) / `HMI_Sts_ServoOn` (R) | `BOOL` / `BOOL` | `Publish Only` | `MC_Power.Enable` (W) / `MC_Axis000.DrvStatus.ServoOn` (R) |
| `btn_reset` | `QPushButton` | HMI → PLC | `HMI_Cmd_Reset` | `BOOL` | `Publish Only` | `MC_Reset.Execute` (300 ms pulse) |
| `btn_home` | `QPushButton` | HMI → PLC | `HMI_Cmd_Home` | `BOOL` | `Publish Only` | `MC_Home.Execute` (300 ms pulse) |
| `btn_stop` | `QPushButton` | HMI → PLC | `HMI_Cmd_Stop` | `BOOL` | `Publish Only` | `MC_Stop.Execute` (300 ms pulse + clears jogs) |
| `btn_jog_fwd` | `QPushButton` | HMI → PLC | `HMI_Cmd_JogFwd` | `BOOL` | `Publish Only` | `MC_MoveJog.PositiveEnable` (momentary pressed/released) |
| `btn_jog_rev` | `QPushButton` | HMI → PLC | `HMI_Cmd_JogRev` | `BOOL` | `Publish Only` | `MC_MoveJog.NegativeEnable` (momentary pressed/released) |
| `spin_target_pos` | `QDoubleSpinBox` | HMI → PLC | `HMI_Param_TargetPos` | `LREAL` | `Publish Only` | `MC_MoveRelative.Distance` (native `pls`; scaled from `cbo_display_unit`) |
| `spin_target_vel` | `QDoubleSpinBox` | HMI → PLC | `HMI_Param_TargetVel` | `LREAL` | `Publish Only` | `MC_MoveRelative.Velocity` / `MC_MoveJog.Velocity` (native `pls/s`, capped at `3,000 RPM`) |
| `lbl_target_vel_rpm` | `QLabel` | HMI Local | *(Computed from `spin_target_vel`)* | — | — | Equivalent commanded speed in `RPM` (`MAX 3,000`) |
| `cbo_display_unit` | `QComboBox` | HMI Local | *(Unit Selector)* | — | — | Display/command unit (`pls`, `mm`, `deg`, `rev`) |
| `spin_pulses_per_unit` | `QDoubleSpinBox` | HMI Local | *(Scale Factor)* | — | — | Encoder pulses per selected engineering unit (persisted per unit) |
| `spin_pulses_per_rev` | `QDoubleSpinBox` | HMI Local | *(Motor Gear Ratio)* | — | — | Motor `pls/rev` (default `10,000`) used for RPM readouts & 3,000 RPM cap |
| `btn_move_rel` | `QPushButton` | HMI → PLC | `HMI_Cmd_MoveRel` | `BOOL` | `Publish Only` | `MC_MoveRelative.Execute` (300 ms pulse after params) |
| `lbl_sts_homed` | `QLabel` | PLC → HMI | `HMI_Sts_Homed` | `BOOL` | `Publish Only` | `MC_Axis000.Details.Homed` |
| `lbl_sts_busy` | `QLabel` | PLC → HMI | `HMI_Sts_Busy` | `BOOL` | `Publish Only` | `MC_Axis000.Status.Discrete OR MC_Axis000.Status.Continuous OR MC_Axis000.Details.Homing` |
| `lcd_actual_pos` | `QLCDNumber` | PLC → HMI | `HMI_Act_Pos` | `LREAL` | `Publish Only` | `MC_Axis000.Act.Pos` (native `pls`; displayed in `cbo_display_unit`) |
| `lcd_actual_vel` | `QLCDNumber` | PLC → HMI | `HMI_Act_Vel` | `LREAL` | `Publish Only` | `MC_Axis000.Act.Vel` (native `pls/s`; displayed in `cbo_display_unit/s`) |
| `lbl_actual_vel_rpm` | `QLabel` | PLC → HMI | `HMI_Act_Vel` | `LREAL` | `Publish Only` | Equivalent actual motor speed in `RPM` |
| `lcd_actual_torque` | `QLCDNumber` | PLC → HMI | `HMI_Act_Torque` | `LREAL` | `Publish Only` | `MC_Axis000.Act.Trq` (% rated torque) |
| `cbo_tag_profile` | `QComboBox` | HMI Local | *(Profile Selector)* | — | — | Switches between `Test Ladder (Section0)` and `Standard (HMI_*)` |
| `btn_mc_enable` | `QPushButton` | HMI ↔ PLC | `mc_en` / `HMI_Cmd_MCEnable` | `BOOL` | `Publish Only` | Section0 Rung 0 Master Control (`MC` / `MCR`) |
| `btn_start_pg` | `QPushButton` | HMI ↔ PLC | `startpg` / `HMI_Cmd_StartPg` | `BOOL` | `Publish Only` | Section0 Rung 1 Start permissive (`Lock1`) |
| `spin_accel` | `QDoubleSpinBox` | HMI → PLC | `HMI_Param_Accel` | `LREAL` | `Publish Only` | `MC_MoveRelative.Acceleration` / `MC_MoveJog.Acceleration` (`pls/s²`) |
| `spin_decel` | `QDoubleSpinBox` | HMI → PLC | `HMI_Param_Decel` | `LREAL` | `Publish Only` | `MC_MoveRelative.Deceleration` / `MC_MoveJog.Deceleration` (`pls/s²`) |
| `spin_jerk` | `QDoubleSpinBox` | HMI → PLC | `HMI_Param_Jerk` | `LREAL` | `Publish Only` | `MC_MoveRelative.Jerk` / `MC_MoveAbsolute.Jerk` |
| `frame_trend_chart` | `QFrame` | PLC → HMI | `HMI_Act_Vel`, `HMI_Act_Torque` | `LREAL`, `LREAL` | `Publish Only` | PyQtGraph dual-Y live trend (30 s rolling window) |
| `btn_load_smc2` | `QPushButton` | HMI Local | *(N/A — Offline `.smc2` Reader)* | — | — | Parses Sysmac `.smc2` archive via [smc2_reader.py](../src/smc2_reader.py) |
| `btn_drive_params` | `QPushButton` | HMI ↔ PLC | `HMI_SDO_NodeAdr`, `HMI_SDO_Index`, `HMI_SDO_SubIndex`, `HMI_SDO_ReadReq`, `HMI_SDO_Done`, `HMI_SDO_Err`, `HMI_SDO_Data` | `UINT`, `UINT`, `USINT`, `BOOL`, `BOOL`, `BOOL`, `DINT` | `Publish Only` | Optional `EC_CoESDORead` mailbox ([SDO_Mailbox_GlobalVariables.tsv](../sysmac_plc/SDO_Mailbox_GlobalVariables.tsv)) |
| `btn_operator_lock` | `QPushButton` | HMI Local | *(N/A — Role Switch)* | — | — | Switches `Operator` / `Instructor` / `Engineer` roles via [user_roles.py](../src/user_roles.py) |
| `chk_require_ack`, `btn_ack_selected`, `btn_ack_all`, `btn_export_alarms` | `QCheckBox` / `QPushButton` | HMI Local | *(N/A — Alarm Workflow)* | — | — | Persistent alarm history & ack-before-reset interlock via [alarm_manager.py](../src/alarm_manager.py) |
| `line_seq_tag`, `cbo_seq_op`, `line_seq_val`, `spin_seq_jump` | `QLineEdit` / `QComboBox` / `QSpinBox` | PLC → HMI | *(Dynamic `io_tag` or alias)* | `BOOL` / numeric | `Publish Only` | `WaitTag` / `JumpIf` sequence steps polled via `_collect_extra_read_tags()` |
| `btn_sim_toggle_estop` / `lbl_fault_banner` | `QPushButton` / `QLabel` | PLC → HMI | `HMI_Sts_EStop` *(optional)* | `BOOL` | `Publish Only` | Hardwired E-Stop status display (`TRUE` = E-Stop open/active) |
| `cbo_active_axis` / `btn_manage_axes` | `QComboBox` / `QPushButton` | HMI Local | *(Axis Selector & Prefix Router)* | — | — | Switches active `MC_Axis000..N` and routes per-axis tag prefixes (`Ax1_*`) |
| `btn_axis_overview` / `btn_stop_all_axes` | `QPushButton` | HMI ↔ PLC | *(All-Axes Overview & Global Stop)* | `BOOL` | `Publish Only` | Opens `MultiAxisOverviewDialog` and issues `MC_Stop` across all configured axes |
| `btn_tag_watch` | `QPushButton` | HMI ↔ PLC | *(Dynamic Symbol Browser & Watch)* | Any | `Publish Only` | Discovers published CIP tags, polls watched tags at 100 ms, Engineer-gated writes |
| `btn_export_report` | `QPushButton` | HMI Local | *(HTML / Markdown Lab Report)* | — | — | Exports trend PNG, peaks, hardware info, sequence, and alarm history |
| `btn_scan_drives` | `QPushButton` | HMI ↔ PLC | `HMI_SDO_*` (optional `HMI_SDO_StrData`) | `UINT`/`USINT`/`BOOL`/`DINT` | `Publish Only` | Opens `DriveScannerDialog` ([drive_scanner_dialog.py](../src/drive_scanner_dialog.py)) to discover G5 drives (`1018:01–04`), Unit Version, and bind active axis |
| `chk_show_follow_err` | `QCheckBox` | PLC → HMI | `HMI_Act_FollowErr` *(optional / `60F4 hex`)* | `LREAL` | `Publish Only` | Toggles Following Error overlay on Tab 2 trend chart and displays Peak Following Error |
| `chk_show_all_axes_trend` | `QCheckBox` | PLC → HMI | `HMI_Ax*_Act_Vel` | `LREAL` | `Publish Only` | Overlays velocity curves for all inactive configured axes on Tab 2 trend chart |
| `btn_profile_preview` | `QPushButton` | HMI Local | *(Motion Profile Preview)* | — | — | Opens [profile_dialog.py](../src/profile_dialog.py) to preview Trapezoidal/S-Curve RPM & torque |
| `btn_commissioning_wizard` | `QPushButton` | HMI ↔ PLC | `HMI_SDO_*` *(optional)* | — | — | Opens [commissioning_dialog.py](../src/commissioning_dialog.py) 9-step bench commissioning checklist |
| `btn_lab_exercises` | `QPushButton` | HMI Local | *(Classroom Auto-Grader)* | — | — | Opens [lab_exercises_dialog.py](../src/lab_exercises_dialog.py) 5-lab live objective tracker & export |
| `btn_fins_diag` | `QPushButton` | HMI Local | *(Read-Only FINS/UDP)* | — | — | Opens [fins_diag_dialog.py](../src/fins_diag_dialog.py) for tagless NJ301 CPU status, clock, error log, and `DM`/`CIO`/`WR`/`HR` reads |
| `btn_stage_view` | `QPushButton` | HMI Local | *(3-Axis Trajectory Canvas)* | — | — | Opens [stage_visualizer_dialog.py](../src/stage_visualizer_dialog.py) (`Top X-Y` / `Side X-Z` / `Isometric 3D`, auto-fit scaling, planned waypoints) from `MultiAxisOverviewDialog` |

---

## Archived Completed Work (moved from `docs/TODO.md` on 2026-12-22)

### Audit remediation — Wave 1 & Wave 2 completed checklists

- **T0 — Worker safety, SDO mutex, and snapshot fail-safe (`src/plc_worker.py`, `src/sdo_mailbox.py`, `src/sequence_runner.py`):**
  - [x] Enforce per-axis 3,000 RPM velocity clamp, parameter write readback verification, and toggle verification across all axes in `PlcWorker._write_single()` (not only `self.tags`); add jog-clear retry to `__WRITE_AXIS_KEY__`.
  - [x] Add a shared mailbox-owner exclusion check in `src/sdo_mailbox.py` across `_step_sdo_queue()`, `_step_drive_scan()`, `_step_sdo_write_queue()`, and `_step_diag_requests()`.
  - [x] Restrict `_missing_optional_tags` blacklisting to `TagNotFoundError` in **both** batched and non-batched read paths in `src/plc_worker.py`.
  - [x] Default missing snapshot status flags (`mc_en`, `drv_ready`, `plc_run`, `ecat_ok`, `drv_main_pwr`) to fail-safe `False`, wire `sto_active` with cached `60FDh` (`SF1`/`SF2`) alongside `estop_active`, and update any tests affected by fail-safe `False` defaults.
  - [x] Add `math.isfinite()` guards to `SequenceStep.__post_init__` and abort `SequenceRunner.tick()` on `wd_trip` or `travel_blocked`.
  - [x] T0b: compute `sto_active` through one helper using `decode_g5_digital_inputs(...).sto_active` (sim path reads simulated `60FDh`); clear `_live_sdo_status_by_node` in `_disconnect_live()`; store a `digital_inputs_ts` timestamp but never auto-expire a tripped STO without a fresh `60FDh` read or disconnect.
  - [x] T0b: translate aphyt `CIPException` status `0x04`/`0x05` to `TagNotFoundError` in `AphytCipTransport.read_tag()`, and gate `extra_read_tags` on the base symbol (`tag.split(".", 1)[0].split("[", 1)[0].lower()`) against discovered PLC variables.
  - [x] T0b: extend `tests/test_t0_worker_safety.py` (per-axis clamp and live `__UPDATE_AXES__` refresh, all four SDO state machines under contention, `__WRITE_AXIS_KEY__` jog-clear retry, `_read_staggered_tag`, E-Stop/extra-tag blacklist branches, sim-path STO, disconnect cache clear, aphyt translation).

- **T1 — Calibration dialog safety and atomic retry:**
  - [x] Synchronize the target axis label and window title in `set_target()`; reset prior samples and retargeting state.
  - [x] Add the unit-aware drift threshold `max(0.5, 0.001 * pulses_per_rev)` in native axis units.
  - [x] Align `_consistency_pct()` in `src/position_calibration.py` with Gate A3 (`max(fwd, rev)` denominator).
  - [x] Guard servo-on and disconnect (`set_connection()`) transitions (keep idle unchanged, abort in-flight capture, preserve completed read-only review).
  - [x] Stop `self._sample_timeout` on dialog `closeEvent` / `reject`.
  - [x] Make the final sample atomic (validate before appending, advance `_stage_index` only on success, preserve first two readings for retry).
  - [x] Add focused tests for retargeting, state transitions, unit-aware drift, SDO timeout, final-sample retry, negative-first rotation, and boolean drive-position inputs.

- **T2a — Offline PLC ST, TSV, ladder guide, and checklist safety:**
  - [x] Two-path stop behavior in `sysmac_plc/HMI_Interface.st` (`wd_trip OR HMI_Sts_EStop` clears motion state/`HMI_SDO_WriteReq`, `MC_Stop` when not `ErrorStop`, `MC_ImmediateStop` when `ErrorStop`).
  - [x] Interlock `fbCoEWrite.Execute` (`sdoWrArmed` gates arming while preserving W502 `Execute` edge semantics).
  - [x] Apply `CheckReal` / finite-value checks and refuse `NaN`, `±Inf`, or out-of-range parameters.
  - [x] Fix TSV defaults (`HMI_Sts_PLCRun` / `HMI_Sts_ECATOk` `FALSE`, `500.0` → `20000.0` `pls/s²`).
  - [x] Fix `sysmac_plc/Section0_Ladder_Guide.md` and move Section 6a ahead of Section 6 in `sysmac_plc/Commissioning_Checklist.md`.
  - [x] Assign `Commissioning Engineer` (human role) as physical safety owner.
  - [x] Offline Sysmac Studio `F7` verified 2026-12-21 on `SoftHMI_NJ301_G5_ST_SDO_F7_Test_v2.smc2` (`0 Errors`, `64 Warnings`).

- **T2b — Pure-ladder generator (`tools/smc2_tool.py`) safety fixes:**
  - [x] Fix `3servo-sequence` Rung 0 self-blocking `StartPulse` logic, `StopReq`/`PowerReq` `ErrorStop` deadlock, `HMI_Sts_Busy` double-coil output, and add jog mutual exclusion.
  - [x] Wire `HMI_Sts_EStop` in `_add_servo_rungs()` (keep `HMI_Act_FollowErr` published-only in pure-LD until `SUB` XML is `F7`-verified).
  - [x] Fix `op_build_ladder()`, `verify_archive()` BOM-prefixed NDJSON, and `audit_project()` scoped literal regex & multi-drive pairing.
  - [x] Sync `docs/SMC2_LADDER_SPEC.md` and `tools/README.md`.
  - [x] Sysmac Studio `F7` verified 2026-12-21 (`SoftHMI_3Servo_Seq_F7_Test.smc2`: `0 Errors`, `77 Warnings`; `SoftHMI_3Wire_Servo_F7_Test.smc2`: `0 Errors`, `74 Warnings`).

- **T3 — Native CIP frame validation, polling timeout, and tag checker:**
  - [x] Preserve outgoing sender context and verify `reply_cmd`, `sender_context`, `reply_session`, and `reply_service` (`cip_request[0] | 0x80`).
  - [x] Close/invalidate socket on mismatch; cap `refresh_variables()` pagination; raise `TransportError`/`ValueError` instead of raw `struct.error` in `encode_cip_value()`.
  - [x] Keep `reply_timeout=5.0 s` for connect/discovery; apply `poll_timeout=1.5 s` after `refresh_variables()`.
  - [x] Fix `tools/plc_tag_checker.py` exit codes and `[WARN]` batch fallback logging.
  - [x] Add focused tests and record CIP soak criteria (warning p95 `150 ms` / max `300 ms`; failure max `500 ms`).

- **T4a — Completed build/USB/CI/simulator/reader/docs items:**
  - [x] Restore `SOFTHMI_LITE`, `SOFTHMI_ONEDIR`, and `QT_QPA_PLATFORM` after build success or failure (verified on Windows failure path).
  - [x] Install `requirements-usb.txt` in CI.
  - [x] `scripts/fetch_libwdi.py` fails closed when `WDI_SIMPLE_SHA256` is empty; `.github/workflows/release.yml` gated on verified pin; notices in `THIRD_PARTY_NOTICES.md` and `docs/WINUSB_SETUP.md`.
  - [x] Fix `src_usb/g5_usb_direct.py` `read_parameter()` `INT16`/`INT8`/`UINT16`/`UINT8` unpacking and `2,097,152` wording in `docs/HARDWARE_RESEARCH.md`.
  - [x] Guard `resolve_usb_backend_and_target()` against passing `"0590:005b"` into `CreateFileW`.
  - [x] T4c: fix stale SDO keys (`0x371E`/`0x371F`/`0x3727` → `0x3730`/`0x3731`/`0x3739`), `wd_trip` latch parity in `src/motion_simulator.py`, and `Pn739` label / ZIP-order pairing / `[SLWD]` variable table parsing in `src/smc2_reader.py`.
  - [x] Document simulation EtherCAT node placeholders (`1`, `2`, `3`) in `sysmac_plc/README.md`; add `tests/test_docs_links.py` (0 broken links).

- **Wave 1 final verification:**
  - [x] `ruff check .` clean; `QT_QPA_PLATFORM=offscreen pytest -q` (`302 passed, 6 skipped`; CI `#111` green on `e04206f` in `2m 54s`); diff safety review passed.

- **Wave 2 — Quality and maintainability (`T4b`, `T5`, `T6`):**
  - [x] **T4b:** Enable Ruff `I` (`4d7ab97`), `B` (`21bd12f`), and `UP`, with lint + full offscreen tests after each.
  - [x] **T5:** Replace silent `except ...: pass` in transport, USB, and config layers with `log.debug(...)` (`3c49034`, `src_usb/`).
  - [x] **T6:** Split `src_usb/usb_direct_dialog.py` (`05b970e`, `src_usb/usb_direct_panels.py`), extract `src/plc_worker.py` command dispatch (`0cc29cd`), and extract `main.py` helpers (`src/ui_widget_binder.py`, `src/ui_telemetry.py`).

### `smc2_tool.py` capabilities (`S1a`–`S6b`, merged to `main` in `b6ab66f`)

- [x] **S1a (`bb3c353`):** `.oem` POU resolver, `add-var`, and `remove-var` (XML + `[SLWD]`).
- [x] **S1b (`4b0def3`):** `unpublish`, `--pou` scoping, `patch_slwd_variables()`, S1 tests (`36 passed, 1 skipped`), docs sync.
- [x] **S2a (`30d5682`):** `PouInfo` / `Project.pous()`, `list-pous`, `export-st`, `sync-st`.
- [x] **S2b (`cec38fd`):** `audit_project()` `POU Task Assignment` & `ST W502 CheckReal Syntax`, S2 tests, docs sync.
- [x] **S3a (`f9353d4`):** `Project.added` / `Project.removed`, `add-st-pou`, `set-task`.
- [x] **S3b (`9fbf347`):** `_sAXIS_REF` / `_sSDO_ACCESS` in `op_add_var(scope="external")`, S3 mixed ST+LD tests, docs sync.
- [x] **S4a (`fc35bbc`):** `AxisInfo` / `Project.axes()`, `list-axes`, `set-axis`, `add-axis`.
- [x] **S4b (`6909473`):** S4 unit tests and docs sync.
- [x] **S5a (`a26ec40`):** Declarative JSON rung compiler (`series`/`parallel_or`/`fb`/`move`), `export-ld`, `sync-ld`, `add-ld-pou`.
- [x] **S5b (`aa0d706`, `a7d620a`):** `tools/gen_f7_validation_samples.py`, S5 tests, docs sync. Sysmac Studio `F7` verified 2026-12-21 (`0 Errors` on `F7_Val_ST_Only.smc2` `107 Warnings`, `F7_Val_Mixed_ST_LD.smc2` `110 Warnings`, `F7_Val_LD_Only.smc2` after `9f88432`, and `F7_Val_Parallel_Cases.smc2`).
- [x] **S6a (`ea44236`):** Extend `info`, `list`, `audit`, `set-axis`, and `add-axis` for `[SLWD]` variable tables.
- [x] **S6b (`1d41202`):** S6 synthetic `[SLWD]` tests and docs sync.

### Build iteration speed

- [x] Recorded clean PyInstaller build times (Windows 11 / Python 3.12.10 / PyInstaller 6.22.3): full 84.4 s + 20.1 s smoke; Lite 87.5 s + 19.4 s; USB 53.3 s + 13.8 s.
- [x] Compared repeated no-clean USB builds (48.9–55.0 s vs 53.3 s clean; no reliable speedup due to `excludes changed`).
- [x] Benchmarked onedir vs onefile: full 58.5 s + 6.3 s vs 71.4 s + 19.7 s; Lite 55.6 s + 6.3 s vs 69.9 s + 16.4 s; USB 32.1 s + 4.1 s vs 45.2 s + 12.8 s (bundles: full 166.34 MB, Lite 158.42 MB, USB 115.76 MB).
- [x] Verified full/Lite/USB onedir and onefile builds; added opt-in `-Dev` onedir builds while keeping default onefile for release packaging and CI.

### `feat/smc2-svg-export` (`S7`, merged `47892a1` / `45fab5c`)

- [x] **S7a — Branch setup and v2 patch application:** Applied `feat-smc2-svg-export-v2.patch` onto `feat/smc2-svg-export` (`tools/smc2_svg.py`, `tools/smc2_tool.py`, `tests/test_smc2_svg.py`).
- [x] **S7b — Lint and automated test verification:** Fixed `UP012` (`tests/test_smc2_svg.py:262-263`) and `B905` (`tools/smc2_svg.py:591`); `ruff check` clean, `tests/test_smc2_svg.py` (`7 passed`), `tests/test_smc2_tool.py` (`45 passed, 1 skipped`).
- [x] **S7c — CLI smoke test, `QSvgWidget`, and visual SVG check:** Tuned `_CHAR_W`/`_MONO_CHAR_W` (`7.6`), contact/coil padding/cap (`+32`/`360.0`), FB/FN pin gap (`+60`), and unquoted CSS font names; verified `ParallelLD.svg` (`750x902`) and `parallel_sample.svg` (`1030x1326`) via `QSvgRenderer` (0 warnings) and visual inspection.
- [x] **S7d — Documentation sync:** Updated `docs/SMC2_TOOL.md` and `tools/README.md` for `export-ld --format svg`, `export-code`, and `tools/smc2_svg.py`; `tests/test_docs_links.py` passed.
- [x] **S7e — Final verification and PR:** `ruff check .` (0 errors), `QT_QPA_PLATFORM=offscreen pytest -q` (`320 passed, 8 skipped in 123.13s`), committed (`45fab5c`), pushed `feat/smc2-svg-export`, and merged PR #7 (`47892a1`).
- [x] **S7f — Post-merge docs wrap-up (`6390b47`):** Updated `CHANGELOG.md` (`S7`), added `export-code` workflow recipe #5 and §7 Python API reference (`tools/smc2_svg.py`) to `docs/SMC2_TOOL.md`, and archived `S7a`–`S7e` into `docs/TODO-full-history.md` (`tests/test_docs_links.py` passed).
- [x] **S7g — EN/ES README capability sync (`88d0aa3`):** Updated `README.md` and `README.es.md` with `export-ld --format svg` and `export-code` examples, `S3`–`S7` capability summaries, and `smc2_svg.py` under `tools/` (`tests/test_docs_links.py` passed).
- [x] **S7h — EN/ES README `4b` repository layout refresh (`640cf9e`):** Updated section `4b` in `README.md` and `README.es.md` (`src_usb/`, `tools/` + `smc2_svg.py`, `scripts/`, `docs/`, `SMC2 samples/`, and `CHANGELOG.md`; `tests/test_docs_links.py` passed).
- [x] **S7i — Real Sysmac NDJSON parsing & `info` metadata (`45b7b4f`):** Added native Sysmac v1.40–v1.60 NDJSON `__type` (`LD`/`ST`/`FB`/`FUN`) and per-row `VLs` vertical bus merging in `tools/smc2_svg.py` and `op_export_ld`, plus `Project.project_metadata()` controller/format summary in `smc2_tool.py info`.

### `refactor/smc2-tool-split` (`S8`, merged `9cebc2e`)

- [x] **S8a — Lower-layer `tools/smc2/` extraction (`d7c9e56`):** Created `tools/smc2/` and extracted `models.py`, `slwd.py`, `ld_builders.py`, `audit.py`, and `axes.py` with backward-compatible re-exports in `tools/smc2_tool.py`; `69 passed, 1 skipped`.
- [x] **S8b — Upper-layer extraction & thin shim (`483c40a`):** Extracted `vars.py`, `ld_templates.py`, `ld_ops.py`, `pous.py`, and `cli.py`, reducing `tools/smc2_tool.py` to a `37`-line CLI/re-export shim; `ruff check` clean and `69 passed, 1 skipped`.
- [x] **S8c — Documentation sync & full-suite verification (`f18f7b5`):** Documented `tools/smc2/` across `tools/README.md`, `README.md`, `README.es.md`, `docs/SMC2_TOOL.md`, `CHANGELOG.md`, `docs/TODO.md`, and `docs/TODO-full-history.md`; `ruff check .` (`0` errors), `tests/test_docs_links.py` (`1 passed`), and full `pytest` (`324 passed, 6 skipped`).

### `feat/smc2-hmi-bridge` (`S9`)

- [x] **S9a — Branch setup (`b218296`):** Synced `main` and created `feat/smc2-hmi-bridge` tracking `origin/feat/smc2-hmi-bridge`.
- [x] **S9b — Offline tag-contract checker (`180dceb`):** Added `tools/smc2/contract.py` (`check_contract()`, `format_contract_report()`), `check-contract` CLI subcommand (`--profile`, `--config`, `--json`, `--export-contract`, `--force`), `smc2_tool.py` re-exports, and `tests/test_smc2_contract.py` (`ruff` clean, `16 passed`).
- [x] **S9c — Semantic `.smc2` diff (`d211262`):** Added `tools/smc2/diff.py` (`semantic_diff()`, `format_semantic_diff()`), `diff` CLI subcommand (`--json`, `--raw`, `--exit-code`), `smc2_tool.py` re-exports, and `tests/test_smc2_diff.py` (`ruff` clean, `12 passed`).
- [x] **S9d — Documentation sync & full-suite verification:** Updated `docs/SMC2_TOOL.md`, `tools/README.md`, `README.md`, `README.es.md`, `CHANGELOG.md`, `docs/TODO.md`, and `docs/TODO-full-history.md` for `check-contract` and `diff`; verified `ruff check .`, `tests/test_docs_links.py`, and full `pytest`.

### `feat/smc2-sim3d-metadata` (`S10`)

- [x] **S10a — Branch setup & clean-room CAD exclusions (`e3adae5`):** Created `feat/smc2-sim3d-metadata` from `main`, added `*.step`/`*.stp`/`*.extobj`/`*.hulobj` to `.gitignore`, and documented excluded vendor 3D CAD assets in `THIRD_PARTY_NOTICES.md`.
- [x] **S10b — Read-only `sim3d` metadata inspector (`aa1ff48`, `559e93a`):** Added pure-Python `tools/smc2/sim3d.py` (`inspect_sim3d()`, `format_sim3d_report()`), wired `sim3d <project> [--json]` and `info` 1-line `3D Sim:` summary in `tools/smc2/cli.py` and `tools/smc2_tool.py`, updated `.oem` `subtype` + nested `<DependingData>`/`<MechanicalData>` `<ModelData>` parsing, and added synthetic tests in `tests/test_smc2_sim3d.py` (`ruff` clean, `13 passed`).
- [x] **S10c — Documentation sync & verification:** Updated `docs/SMC2_TOOL.md`, `tools/README.md`, `README.md`, `README.es.md`, `CHANGELOG.md`, `docs/TODO.md`, and `docs/TODO-full-history.md` for `sim3d`; verified `ruff check .` and `tests/test_docs_links.py`.
