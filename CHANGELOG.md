# Changelog

All notable changes to **SoftHMI** are documented in this file.

## Unreleased (v1.1.0)

### Features
- **Multi-Axis Support (`MC_Axis000..N`):** Added `cbo_active_axis` selector bar, `AxesConfigDialog` ([axis_dialog.py](axis_dialog.py)), per-axis tag prefix resolution ([axis_manager.py](axis_manager.py)) keeping shared station interlocks unprefixed, per-axis unit scaling / travel limits / motion presets, independent multi-axis `MotionSimulator` (`MultiAxisSimulator` in [plc_worker.py](plc_worker.py)), `.smc2` multi-axis & per-node drive auto-import, and axis-aware `Verify PLC Tags`.
- **Live PLC Tag Watch & Symbol Browser:** Added non-modal `TagWatchDialog` ([tag_watch_dialog.py](tag_watch_dialog.py)) via Tab 3 `Tag Watch` (`btn_tag_watch`) with CIP/simulator symbol discovery, filtering, 100 ms live value + delta tracking, persisted `watch_tags`, CSV export, and Engineer-gated writes/BOOL toggles logged to Alarm History.
- **Drive Parameter Snapshots & Diff:** Added [drive_snapshots.py](drive_snapshots.py) and upgraded `DriveParamsDialog` ([smc2_dialog.py](smc2_dialog.py)) with category filtering, JSON snapshot save/load, snapshot/project `.smc2` diff comparison, and Markdown commissioning diff export.
- **One-Click Lab Report Generator:** Added [lab_report.py](lab_report.py) and Tab 2 `Lab Report` (`btn_export_report`) exporting self-contained HTML5 (with embedded base64 trend PNG) or Markdown lab reports combining hardware info, peaks, sequence steps, and alarm history.

## v1.0.0 — 2026-12-13

### Safety & PLC Logic
- **PLC Watchdog & Travel Clamp** ([plc_worker.py](plc_worker.py), [HMI_Interface.st](sysmac_plc/HMI_Interface.st)): `HMI_Heartbeat` (100 ms), 1 s PLC-side timeout stopping the axis and clearing stale commands, `MAX_VEL` / `TRAVEL_LIMIT` clamping, and `HMI_Sts_WdTrip` / `HMI_Sts_TravelBlocked` flags (drafted offline; hardware verification pending).
- **Hardwired E-Stop Status (`HMI_Sts_EStop`):** Read-only safety relay status reflected in the fault banner, `HardwareTopologyWidget` (`ES` / `E-STOP`), `ESTOP` alarm log entries, and `SequenceRunner` fault abort (`Sim: E-Stop` button for offline testing).
- **Omron W508 ST Audit:** Removed invalid `MC_MoveJog` `Jerk`/`InVelocity` pins and blank `=> ,` ST outputs, qualified `_eMC_BUFFER_MODE#_mcAborting` / `_eMC_DIRECTION#_mcNoDirection`, and fixed `mvr.Execute` (`HMI_Cmd_MoveRel` only).
- **Parameter Write Readback Verification:** `PlcWorker` reads back `HMI_Param_*` writes and raises `PARAM` mismatch alarms if the PLC returns a different value.

### Features
- **Sysmac Project (`.smc2`) Auto-Import & Drive Parameters** ([smc2_reader.py](smc2_reader.py), [smc2_dialog.py](smc2_dialog.py)): Offline parsing of NJ301 IP/model, EtherCAT node, `MC_Axis000` scaling/limits, tag readiness, and Accurax G5 `Pn*` parameters, plus on-demand live CoE SDO readback (`EC_CoESDORead` mailbox) with `MATCH` / `MISMATCH` highlighting and CSV export.
- **Persistent Alarm History & Acknowledge Workflow** ([alarm_manager.py](alarm_manager.py)): Atomic JSON persistence (`logs/alarm_history.json`), CSV/JSON export, `Require Ack` reset interlock, `Ack Selected`, and `Ack All`.
- **User Roles** ([user_roles.py](user_roles.py), [ui_admin.py](ui_admin.py)): Three-tier `Operator` / `Instructor` / `Engineer` role switching with configurable Instructor & Engineer PINs.
- **Extended Sequence & Teach** ([sequence_runner.py](sequence_runner.py), [ui_sequence.py](ui_sequence.py)): Added `WaitTag` (with timeout) and `JumpIf` conditional branching alongside `MoveRelative`, `Home`, and `Dwell`.

### Engineering & Packaging
- **Sysmac `.smc2` Offline Variable Sync Tool** ([tools/smc2_tool.py](tools/smc2_tool.py)): Promotes POU locals to `VAR_EXTERNAL` + `PublicationOnly` globals (`info` / `list` / `publish` / `sync` / `verify`).
- **Modular Mixin Architecture:** Extracted `ui_motion.py`, `ui_diagnostics.py`, `ui_telemetry.py`, `ui_sequence.py`, `ui_admin.py`, `app_paths.py`, `app_logging.py`, and `ui_constants.py`.
- **CI, Rotating Logs & Reconnect:** GitHub Actions Windows CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)), rotating `logs/softhmi.log`, and automatic PLC reconnect with exponential backoff.
- **Build Variants:** Added `.\build_exe.ps1 -Lite` (`dist/SoftHMI-Lite.exe`) excluding Qt Designer binaries alongside full `dist/SoftHMI.exe`.
