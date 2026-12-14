# SoftHMI Planning & Commissioning TODO

**Target System:** Omron NJ301-1100 (Sysmac Studio v1.30) + Accurax G5 EtherCAT Servo Drive (`R88D-KN02H-ECT`) + `R88M-K20030H-BS2` Motor  
**Protocol:** EtherNet/IP CIP Symbolic Tag Read/Write (`aphyt`)  
**HMI Stack:** PySide6 + Qt Designer (`main_window.ui`) + PyQtGraph + QThread (100 ms poll)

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
- [x] Launch HMI in **Simulation Mode** (verified headlessly via [tests/test_sim_mode.py](tests/test_sim_mode.py)):
  - [x] `btn_servo_on` toggles `MC_Power` state and updates `lbl_sts_servo`
  - [x] `btn_jog_fwd` / `btn_jog_rev` move axis while held and stop on release
  - [x] `btn_move_rel` executes `MC_MoveRelative` using `spin_target_pos` & `spin_target_vel`
  - [x] `btn_home` returns axis to `0.00 mm` and sets `HOMED`
  - [x] `btn_stop` decelerates immediately and clears jogs
  - [x] Overtravel past `±5000 mm` triggers `lbl_fault_banner` (`0x5430`) and `btn_reset` clears it
  - [x] Tab 2 (`lcd_actual_pos`, `lcd_actual_vel`, `lcd_actual_torque`, `frame_trend_chart`) updates smoothly at 100 ms
- [ ] Open `main_window.ui` in `pyside6-designer` to confirm drag-and-drop editing works cleanly
  - [x] Verified `main_window.ui` is valid Qt Designer 4.0 XML with zero custom plugins and `designer.exe` present ([tests/test_estop_and_lite.py](tests/test_estop_and_lite.py))

---

## Phase 2: Sysmac Studio v1.30 PLC Setup
- [x] *(Optional shortcut)* Pre-stage the 48 globals in your project offline: `python tools/smc2_tool.py sync pruebaplc.smc2 --tsv sysmac_plc/TestLadder_GlobalVariables.tsv -o pruebaplc_synced.smc2`, then open it in Sysmac Studio (verified in Sysmac Studio v1.30)
- [ ] **Option A (Keep `Section0` Ladder):** Follow [sysmac_plc/Section0_Ladder_Guide.md](sysmac_plc/Section0_Ladder_Guide.md) and import all 48 Global Variables from [sysmac_plc/TestLadder_GlobalVariables.tsv](sysmac_plc/TestLadder_GlobalVariables.tsv) (`Network Publish = Publish Only`)
- [ ] **Option B (Structured Text POU):** Import [sysmac_plc/GlobalVariables_Sysmac.tsv](sysmac_plc/GlobalVariables_Sysmac.tsv) (or [sysmac_plc/TestLadder_GlobalVariables.tsv](sysmac_plc/TestLadder_GlobalVariables.tsv)) into **Sysmac Studio v1.30 -> Programming -> Data -> Global Variables**
- [ ] Confirm **Network Publish** = `Publish Only` on every published variable so `aphyt` can discover them via `update_variable_dictionary()`
- [ ] Create an `HMI_Interface` Structured Text POU in the Primary Periodic Task using [sysmac_plc/HMI_Interface.st](sysmac_plc/HMI_Interface.st) (or update `Section0` per [sysmac_plc/Section0_Ladder_Guide.md](sysmac_plc/Section0_Ladder_Guide.md)):
  - [ ] Wire `MC_Power` (`Enable := HMI_Cmd_ServoOn AND NOT MC_Axis000.MFaultLvl.Active AND NOT MC_Axis000.DrvStatus.DrvAlarm`)
  - [ ] Wire `MC_Reset` (`Execute := HMI_Cmd_Reset`)
  - [ ] Wire `MC_Home` (`Execute := HMI_Cmd_Home`)
  - [ ] Wire `MC_Stop` (`Execute := HMI_Cmd_Stop`)
  - [ ] Wire `MC_MoveJog` (`PositiveEnable := HMI_Cmd_JogFwd`, `NegativeEnable := HMI_Cmd_JogRev`, `Velocity := MIN(500000.0, ABS(HMI_Param_TargetVel))`)
  - [ ] Wire `MC_MoveRelative` (`Execute := HMI_Cmd_MoveRel`, `Distance := HMI_Param_TargetPos`, `Velocity := MIN(500000.0, ABS(HMI_Param_TargetVel))`)
  - [ ] Map axis feedback members (`MC_Axis000.Act.Pos`, `MC_Axis000.Act.Vel`, `MC_Axis000.Act.Trq`, `MC_Axis000.DrvStatus.ServoOn`, `MC_Axis000.Details.Homed`, `MC_Axis000.Status.Discrete OR MC_Axis000.Status.Continuous OR MC_Axis000.Details.Homing`, `MC_Axis000.MFaultLvl.Active`, `MC_Axis000.MFaultLvl.Code`) to `HMI_Act_*` and `HMI_Sts_*`
  - [ ] Map G5 Drive alarm (`MC_Axis000.DrvStatus.DrvAlarm`) to `HMI_Sts_DriveFault`
- [ ] Build (`F7` -> 0 Errors), Transfer to NJ301-1100, and switch PLC to **RUN** mode

---

## Phase 3: Hardware Commissioning
Follow the full step-by-step [sysmac_plc/Commissioning_Checklist.md](sysmac_plc/Commissioning_Checklist.md):
- [ ] Confirm PC Ethernet NIC is on the same subnet as NJ301-1100 Built-in EtherNet/IP Port (default `192.168.250.1` / `255.255.255.0`)
- [ ] Verify EtherCAT ring status for `R88D-KN02H-ECT` + `R88M-K20030H-BS2` is `OP` (Operational) in Sysmac Studio
- [ ] Run read-only CIP pre-flight check: `.venv\Scripts\python.exe tools\plc_tag_checker.py --ip 192.168.250.1 --profile "Test Ladder (Section0)"` (expect `48/48`)
- [ ] Uncheck `chk_sim_mode`, enter NJ301 IP in `line_plc_ip`, click `btn_connect`
- [ ] Verify `lbl_conn_status` turns green (`● CONNECTED`) and live `Act.Pos` / `Act.Vel` / `Act.Torque` stream at 100 ms
- [ ] Perform low-speed (`<= 60 RPM` / `10,000 pls/s`) jog & relative move test with physical E-Stop within reach

---

## Phase 4: Enhancements, Visual Assets & Packaging
- [x] Add industrial HMI assets (`assets/softhmi.ico`, 12 SVG button icons in `assets/icons/`, glowing pilot lamps, and animated `ServoMotorGaugeWidget`)
- [x] Add `Test Ladder (Section0)` tag profile matching the Sysmac Studio v1.30 `Section0` ladder (`mc_en`, `startpg`, `Lock1`, `pwr_Status`, `Pwr_Bsy`, `Hm_D`, `mv_D`, etc.) with [sysmac_plc/TestLadder_GlobalVariables.tsv](sysmac_plc/TestLadder_GlobalVariables.tsv)
- [x] Add CSV telemetry recorder button (`btn_record_csv`) on Tab 2 for student lab reports
- [x] Add Tab 3 Function Block Diagnostics & Alarm History log (`tbl_alarm_log`) with Omron ErrorID decoder ([error_codes.py](error_codes.py)) and Simulation Fault Injection toolbar
- [x] Add persistent JSON configuration & motion presets ([config_manager.py](config_manager.py)) + safety fail-safes (`Esc` instant stop, focus-loss jog release)
- [x] Add Engineering Unit Scaling (`pls` / `mm` / `deg` / `rev` via [unit_scaler.py](unit_scaler.py), default `1.0 pls/unit`, persisted per unit)
- [x] Bundle Qt Designer (`designer.exe`) into `dist/SoftHMI.exe` via [designer_launcher.py](designer_launcher.py) and add user-friendly in-app **HMI Designer Studio** ([hmi_designer.py](hmi_designer.py)) for no-code themes, touch mode, panel visibility, card order, labels, and custom PLC-bound widgets
- [x] Add live NJ301 PLC + EtherCAT + Accurax G5 Servo Drive hardware status mimic (`HardwareTopologyWidget` in [hmi_widgets.py](hmi_widgets.py))
- [x] Add offline unit & mocked-`aphyt` PLC test suite ([tests/test_offline_suite.py](tests/test_offline_suite.py)), read-only CIP tag pre-flight CLI ([tools/plc_tag_checker.py](tools/plc_tag_checker.py)), and [README.md](README.md)
- [x] Add live equivalent RPM readouts (`lbl_target_vel_rpm`, `lbl_actual_vel_rpm`), configurable `Motor pls/rev` (`spin_pulses_per_rev`, default `10,000`), and hard **3,000 RPM** safety cap for `R88M-K20030H-BS2`
- [x] Add non-fullscreen responsive scroll layout (`scroll_motion`) with zero-overlap geometry verification at 1024×720
- [x] Add offline Sysmac Studio `Section0` Ladder Edit Guide ([sysmac_plc/Section0_Ladder_Guide.md](sysmac_plc/Section0_Ladder_Guide.md)) and First-Connection Commissioning Checklist ([sysmac_plc/Commissioning_Checklist.md](sysmac_plc/Commissioning_Checklist.md))
- [x] Add Tab 2 Lab Telemetry Tools (`btn_pause_trend`, Peak Velocity/RPM/Torque hold + `btn_reset_peaks`, and `btn_export_chart` PNG snapshot)
- [x] Add Tab 4 Motion Sequence & Teach (`tab_sequence`, [sequence_runner.py](sequence_runner.py), `Teach Pos`, single-cycle / `Loop`, JSON recipe save/load)
- [x] Add Classroom Operator Lock (`btn_operator_lock` with Instructor PIN) and Setup Bundle Export/Import in [hmi_designer.py](hmi_designer.py) / [config_manager.py](config_manager.py)
- [x] Add In-App **Verify PLC Tags** CIP pre-flight dialog ([tag_audit_dialog.py](tag_audit_dialog.py)), Linear `AxisTravelBarWidget` + `MC_MoveAbsolute` mode, Tab 2 **Load CSV** replay + crosshair cursor, and [package_release.ps1](package_release.ps1)
- [x] Package standalone Windows executable (`dist/SoftHMI.exe`) via [SoftHMI.spec](SoftHMI.spec) and [build_exe.ps1](build_exe.ps1) (verified via `--smoke-test`)
  - Note: Placing an edited `main_window.ui` or `styles.qss` in the same folder as `SoftHMI.exe` overrides the bundled files at runtime without rebuilding.

---

## Phase 5: Suggested Improvements

### Safety
- [x] Add PLC-side watchdog (drafted offline, **unverified on hardware**): HMI writes `HMI_Heartbeat` every 100 ms; PLC logic in [HMI_Interface.st](sysmac_plc/HMI_Interface.st) section 0 stops the axis and clears jog/move commands after 1 s of stale heartbeat; simulator + pytest cover trip and safe recovery; HMI forces commands FALSE on every (re)connect
  - [ ] Verify on hardware (see Commissioning Checklist section 6a)
- [x] Enforce limits in the PLC too (drafted offline, **unverified on hardware**): velocity clamp (`MAX_VEL`) and `TRAVEL_LIMIT` check on jog / relative / absolute moves in [sysmac_plc/HMI_Interface.st](sysmac_plc/HMI_Interface.st), `HMI_Sts_TravelBlocked` flag
  - [ ] Set `TRAVEL_LIMIT` / `MAX_VEL` to the real axis limits and verify on hardware
- [ ] Fix `pruebaplc.smc2` `Section0`: `mvr.Execute` is driven by `Hm_D` (auto-starts a move after homing) with hard-coded `Distance 100000000.0` / `Velocity 10000000.0`; all variables are local and `NoPublication` (see [Section0_Ladder_Guide.md](sysmac_plc/Section0_Ladder_Guide.md) Step 2 and 3b)
  - [x] Offline fix drafted: [HMI_Interface.st](sysmac_plc/HMI_Interface.st) and the ladder guide now trigger `mvr` from `HMI_Cmd_MoveRel` only
  - [ ] Apply the same edits to `Section0` in Sysmac Studio (variables can be pre-staged with `tools/smc2_tool.py sync`)
- [x] Keep E-Stop hardwired (not HMI-dependent) and display its state in the HMI ([HMI_Sts_EStop](plc_worker.py): banner, `HardwareTopologyWidget` `ES` mimic, `ESTOP` alarm, sequence abort, `Sim: E-Stop` button; drafted offline)
  - [ ] Map physical safety relay / STO input to `HMI_Sts_EStop` on the real NJ301 (see [HMI_Interface.st](sysmac_plc/HMI_Interface.st) Section 7)

### Engineering
- [x] Put project under git (repo exists with `origin`; `.gitignore` covers `build/`, `dist/`, `.venv/`, `__pycache__/`, `*.smc2`, `*.pdf`, `logs/`, `softhmi_config.json`, `.pytest_cache/`, `.ruff_cache/`; changes committed)
- [x] Split `main.py` into mixins: [ui_telemetry.py](ui_telemetry.py), [ui_sequence.py](ui_sequence.py), [ui_admin.py](ui_admin.py), plus [app_paths.py](app_paths.py) / [ui_constants.py](ui_constants.py)
  - [x] Extracted motion-control and diagnostics handlers into [ui_motion.py](ui_motion.py) and [ui_diagnostics.py](ui_diagnostics.py)
  - [x] Verified GitHub Actions CI green on `windows-latest` (`49191552273`) and verified [HMI_Interface.st](sysmac_plc/HMI_Interface.st) `HMI_*` tag parity against TSVs (`36/36`)
- [x] Add CI ([.github/workflows/ci.yml](.github/workflows/ci.yml): Windows, offscreen Qt, `ruff check .` + `pytest`); run locally with `pip install -r requirements-dev.txt` then `python -m pytest -q`
- [x] Pin exact dependency versions in `requirements.txt`; dev tools in `requirements-dev.txt`
- [x] Add rotating log files ([app_logging.py](app_logging.py) -> `logs/softhmi.log`) and automatic PLC reconnect with backoff (1 s to 10 s) in [plc_worker.py](plc_worker.py); stale queued writes/pulses are discarded on reconnect
- [x] Add offline Sysmac project tool [tools/smc2_tool.py](tools/smc2_tool.py) (`info` / `list` / `publish` / `sync` / `verify`; writes a new `.smc2`, edits variable tables only) with [tests/test_smc2_tool.py](tests/test_smc2_tool.py)
  - [x] Opened `pruebaplc_synced.smc2` in Sysmac Studio v1.30 (0 Errors / 0 Warnings on controller & program build); confirmed `NetworkPublication="PublicationOnly"` from `pruebaplc_synced_1.smc2` and regenerated `pruebaplc_synced.smc2` with all 48 globals set to `PublicationOnly`
    - [x] Reopened regenerated `pruebaplc_synced.smc2` in Sysmac Studio — confirmed all 48 globals show `Publish Only`
  - [ ] Ladder rewiring (`mvr.Execute`, `HMI_Param_*` inputs, watchdog) is still manual in Sysmac Studio
- [x] Fix malformed rows (extra column) for `HMI_Param_Accel/Decel/Jerk` in [TestLadder_GlobalVariables.tsv](sysmac_plc/TestLadder_GlobalVariables.tsv); profile and TSV now both list 48 variables
- [x] Audit & fix [HMI_Interface.st](sysmac_plc/HMI_Interface.st) and [Section0_Ladder_Guide.md](sysmac_plc/Section0_Ladder_Guide.md) against Omron W508: removed invalid `Jerk`/`InVelocity` pins on `MC_MoveJog`, removed blank `=> ,` ST outputs, qualified `_eMC_BUFFER_MODE#_mcAborting` and `_eMC_DIRECTION#_mcNoDirection`, fixed `fbCoERead.Execute`, and noted W508 §3-141 `Status.ErrorStop` caveat on `MC_Stop`
- [x] Push local commits on `main` to `origin/main` to trigger GitHub Actions CI ([.github/workflows/ci.yml](.github/workflows/ci.yml))

### Features
- [x] Persist alarm history to disk, add export, and an acknowledge-required workflow ([alarm_manager.py](alarm_manager.py): `logs/alarm_history.json`, CSV/JSON export, `Require Ack` reset interlock, `Ack Selected` / `Ack All`)
- [x] Add user roles (operator / instructor / engineer) extending the operator lock ([user_roles.py](user_roles.py), `RoleSwitchDialog` in [ui_admin.py](ui_admin.py), Instructor/Engineer PINs in [hmi_designer.py](hmi_designer.py))
- [x] Extend sequence editor: conditional steps, dwell steps, digital I/O waits ([sequence_runner.py](sequence_runner.py) / [ui_sequence.py](ui_sequence.py): `Dwell`, `WaitTag` with timeout, `JumpIf` conditional branching)
- [x] Verify parameter writes by reading back and flagging mismatches ([plc_worker.py](plc_worker.py): `VERIFIED_PARAM_KEYS` readback + `param_write_mismatch` signal -> `PARAM` alarm & statusbar warning)
- [x] **Sysmac Project (`.smc2`) Auto-Import (offline):** shared [smc2_reader.py](smc2_reader.py) parses controller model/IP, EtherCAT drive metadata (`R88D-KN02H-ECT`, node address), `MC_Axis000` unit conversion (`pls/rev`, `pls/unit`, limits, homing), tag-profile readiness, and saved `Pn*` servo parameters; added **"Load .smc2"** (`Smc2ImportDialog`) and **"Drive Params"** (`DriveParamsDialog`) in [smc2_dialog.py](smc2_dialog.py) with Omron G5 `Pn` code descriptions and CSV export
- [x] **Live Accurax G5 Drive Parameter Readback (offline/simulated complete; unverified on hardware):** added read-only CoE SDO mailbox (`HMI_SDO_*` tags in [SDO_Mailbox_GlobalVariables.tsv](sysmac_plc/SDO_Mailbox_GlobalVariables.tsv) + Section 9 `EC_CoESDORead` in [HMI_Interface.st](sysmac_plc/HMI_Interface.st)), simulated SDO responder in `MotionSimulator`, and **"Read Live from Drive"** with **Project (`.smc2`) vs. Live Drive** mismatch highlighting
  - [ ] Verify `EC_CoESDORead` and `SDO_Mailbox_GlobalVariables.tsv` on the real NJ301 + Accurax G5 drive

### Packaging
- [x] Rebuild `dist/SoftHMI.exe` via [build_exe.ps1](build_exe.ps1) (rebuilt `66.47 MB`, smoke test `ExitCode: 0`) and packaged `release/SoftHMI_Release_20261213.zip` (`66.09 MB`) via [package_release.ps1](package_release.ps1)
- [x] Add `-Lite` build option (`build_exe.ps1 -Lite` -> `dist/SoftHMI-Lite.exe` without bundled Qt Designer)
- [x] Tagged `v1.0.0` (`5562d8f`) and published GitHub Release (`SoftHMI_Release_20261213.zip` + `SoftHMI-Lite.exe`)
- [ ] Code-sign the exe to reduce SmartScreen warnings (`-CertThumbprint` signing hook wired into [package_release.ps1](package_release.ps1); needs a trusted code-signing certificate)

---

## Phase 6: v1.1.0 Roadmap
- [x] **Multi-Axis Support (`MC_Axis000..N`):** Added [axis_manager.py](axis_manager.py), [axis_dialog.py](axis_dialog.py), [ui_axis.py](ui_axis.py), `MultiAxisSimulator` + `PlcWorker.select_axis()` in [plc_worker.py](plc_worker.py), `frame_axis_bar` (`cbo_active_axis`, `lbl_axis_summary`, `btn_manage_axes`), `.smc2` multi-axis auto-import, and [tests/test_multi_axis.py](tests/test_multi_axis.py) (`ruff` clean, `40/40` pytest passed)
  - [ ] Verify multi-axis prefixed tags (`HMI_Ax1_*` / `Ax1_*`) on live NJ301 PLC
- [x] **Live PLC Tag Watch & Symbol Browser:** Discover published CIP tags (`update_variable_dictionary()`), live watch table with filtering, and Engineer-gated test writes/toggles ([tag_watch_dialog.py](tag_watch_dialog.py), `PlcWorker.request_symbol_list()`, `btn_tag_watch`, [tests/test_tag_watch.py](tests/test_tag_watch.py))
  - [ ] Verify CIP symbol discovery (`update_variable_dictionary()`) and Engineer writes on live NJ301 PLC
- [x] **Drive Parameter Snapshots & Diff:** Save/compare G5 `Pn*` snapshots across `.smc2` files and live reads, filter by group/changes, and export a commissioning diff report ([drive_snapshots.py](drive_snapshots.py), `DriveParamsDialog` in [smc2_dialog.py](smc2_dialog.py), [tests/test_drive_snapshots.py](tests/test_drive_snapshots.py))
- [x] **One-Click Lab Report Generator:** Export an HTML/Markdown lab report combining `.smc2` hardware info, trend chart snapshot, peak metrics, sequence steps, and alarm history ([lab_report.py](lab_report.py), `btn_export_report` in [ui_telemetry.py](ui_telemetry.py), [tests/test_lab_report.py](tests/test_lab_report.py))
- [x] **v1.1.0 Release Packaging:** Tagged `v1.1.0` (`cdd7c2a`), Windows CI green (`49296937396`, `47/47` pytest, `ruff` clean), built & smoke-tested `SoftHMI.exe` (`66.53 MB`), `SoftHMI-Lite.exe` (`62.41 MB`), and `SoftHMI_Release_20261214.zip` (`66.16 MB`), and published GitHub Release `v1.1.0`

---

## Phase 7: v1.2.0 — Spanish Translation (EN / ES i18n)
- [ ] **i18n Core & Persistence (`i18n.py`, `config_manager.py`):** Create a lightweight zero-dependency dictionary translator (`t(key, **kwargs)`, `en`/`es` catalogs with English fallback, PyInstaller-safe without `.qm` compilation) and persist `"language": "en"` in `softhmi_config.json` & setup bundles (keeping 2-key `operator_lock` compatibility)
- [ ] **Language Switcher & Live Retranslation (`hmi_designer.py`, `main.py`, `ui_admin.py`):** Add `English / Español` selector in HMI Designer Studio (and/or compact switcher that preserves `1024×720` header/toolbar clearance) plus `apply_language()` live UI updates respecting custom `label_overrides`
- [ ] **Main Window & Tab Mixins (`main_window.ui`, `main.py`, `ui_motion.py`, `ui_axis.py`, `ui_telemetry.py`, `ui_sequence.py`, `ui_diagnostics.py`, `ui_admin.py`):** Translate tabs, group headers, buttons, status pills, fault/E-Stop banners, pilot lamp captions, tooltips, and status bar messages while preserving IEC/PLCopen identifiers (`MC_Power`, `MC_Home`, `MC_Stop`, `MC_Axis000`)
- [ ] **Custom Widgets & Hardware Mimics (`hmi_widgets.py`):** Translate `HardwareTopologyWidget`, `ServoMotorGaugeWidget`, and `AxisTravelBarWidget` painted labels/tooltips with concise Spanish text fitting fixed heights
- [ ] **Dialogs & Engineering Tools (`hmi_designer.py`, `axis_dialog.py`, `smc2_dialog.py`, `tag_audit_dialog.py`, `tag_watch_dialog.py`, `user_roles.py`):** Translate all modal/non-modal dialogs and role labels (`Operador` / `Instructor` / `Ingeniero`, keeping compact `btn_operator_lock` width at `1024×720`)
- [ ] **Omron Fault Codes & Accurax G5 Catalog (`error_codes.py`, `smc2_reader.py`):** Add Spanish translations for decoded NJ301/G5 error descriptions & corrective actions and G5 `Pn*` parameter descriptions/categories
- [ ] **Localized Reports & Diff Exports (`lab_report.py`, `drive_snapshots.py`):** Localize HTML/Markdown Lab Report (`Informe de Laboratorio SoftHMI`) and Drive Parameter Diff Report headings/columns when `language == "es"`
- [ ] **i18n Test Suite & 1024×720 Layout Verification (`tests/test_i18n.py`):** Verify 100% `en`/`es` key & placeholder parity, live switching, config round-trip, localized reports, and zero overlap/clipping at `1024×720` (normal & `touch_mode=True`) with Spanish strings

---

## Qt `objectName` ↔ Sysmac Studio 1.30 Global Variable Mapping Table

| Qt `objectName` | Qt Widget Class | Direction | Sysmac Studio Global Variable | IEC Data Type | Network Publish | Sysmac / PLCopen Mapping |
|---|---|---|---|---|---|---|
| `line_plc_ip` | `QLineEdit` | HMI Local | *(N/A — EIP Target IP)* | — | — | NJ301 Built-in EtherNet/IP Port IP (e.g. `192.168.250.1`) |
| `btn_connect` | `QPushButton` | HMI Local | *(N/A — Session Control)* | — | — | Opens/closes `aphyt` CIP explicit session |
| `lbl_conn_status` | `QLabel` | HMI Local | *(N/A — Worker State)* | — | — | Displays `DISCONNECTED` / `SIMULATION MODE` / `CONNECTED` |
| `chk_sim_mode` | `QCheckBox` | HMI Local | *(N/A — Mode Toggle)* | — | — | Switches between `MotionSimulator` and live NJ301 |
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
| `btn_load_smc2` | `QPushButton` | HMI Local | *(N/A — Offline `.smc2` Reader)* | — | — | Parses Sysmac `.smc2` archive via [smc2_reader.py](smc2_reader.py) |
| `btn_drive_params` | `QPushButton` | HMI ↔ PLC | `HMI_SDO_NodeAdr`, `HMI_SDO_Index`, `HMI_SDO_SubIndex`, `HMI_SDO_ReadReq`, `HMI_SDO_Done`, `HMI_SDO_Err`, `HMI_SDO_Data` | `UINT`, `UINT`, `USINT`, `BOOL`, `BOOL`, `BOOL`, `DINT` | `Publish Only` | Optional `EC_CoESDORead` mailbox ([SDO_Mailbox_GlobalVariables.tsv](sysmac_plc/SDO_Mailbox_GlobalVariables.tsv)) |
| `btn_operator_lock` | `QPushButton` | HMI Local | *(N/A — Role Switch)* | — | — | Switches `Operator` / `Instructor` / `Engineer` roles via [user_roles.py](user_roles.py) |
| `chk_require_ack`, `btn_ack_selected`, `btn_ack_all`, `btn_export_alarms` | `QCheckBox` / `QPushButton` | HMI Local | *(N/A — Alarm Workflow)* | — | — | Persistent alarm history & ack-before-reset interlock via [alarm_manager.py](alarm_manager.py) |
| `line_seq_tag`, `cbo_seq_op`, `line_seq_val`, `spin_seq_jump` | `QLineEdit` / `QComboBox` / `QSpinBox` | PLC → HMI | *(Dynamic `io_tag` or alias)* | `BOOL` / numeric | `Publish Only` | `WaitTag` / `JumpIf` sequence steps polled via `_collect_extra_read_tags()` |
| `btn_sim_toggle_estop` / `lbl_fault_banner` | `QPushButton` / `QLabel` | PLC → HMI | `HMI_Sts_EStop` *(optional)* | `BOOL` | `Publish Only` | Hardwired E-Stop status display (`TRUE` = E-Stop open/active) |
| `cbo_active_axis` / `btn_manage_axes` | `QComboBox` / `QPushButton` | HMI Local | *(Axis Selector & Prefix Router)* | — | — | Switches active `MC_Axis000..N` and routes per-axis tag prefixes (`Ax1_*`) |
| `btn_tag_watch` | `QPushButton` | HMI ↔ PLC | *(Dynamic Symbol Browser & Watch)* | Any | `Publish Only` | Discovers published CIP tags, polls watched tags at 100 ms, Engineer-gated writes |
| `btn_export_report` | `QPushButton` | HMI Local | *(HTML / Markdown Lab Report)* | — | — | Exports trend PNG, peaks, hardware info, sequence, and alarm history |
