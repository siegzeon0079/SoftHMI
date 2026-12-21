# SoftHMI TODO

Current work only. Completed phase details and original planning notes are preserved in the [full historical roadmap](TODO-full-history.md). User-facing release history is in the [changelog](../CHANGELOG.md).

## Release policy

Do not claim production hardware readiness until the physical safety and commissioning gates below have documented results. Keep simulated/loopback verification distinct from hardware verification.

Keep motion-control and simulation work on a non-release feature branch until the hardware verification gates pass; do not merge it to a release branch based on simulator results alone.

- [ ] Clarify whether `main` is the pre-release integration branch; keep production release builds and tags gated on the hardware verification gates below.

## Working rules

- **Background tests and tasks:** Set reasonable timeouts (`120`–`180` seconds for full `pytest` runs and about `60` seconds for targeted tests or builds). If a test runner prints its final summary but stalls during teardown, inspect its task log and stop the hung process rather than waiting indefinitely.
- **Task decomposition and model selection:** Break substantial work into small, independently verifiable tasks when that improves clarity or parallelism. Keep tightly coupled work together. Choose models based on the task and available tools; do not require a specific model unless its availability is confirmed.
- **Implementation prompts:** Keep each prompt self-contained, with relevant files, one bounded outcome, and acceptance criteria. Batch closely related implementation, documentation, and tests.
- **Evidence and validation:** Prefer local tests and verified vendor or hardware data over assumptions. Reserve higher-capability review for architecture, difficult debugging, safety-critical work, or decisions that materially benefit from it.

## Project context

- **Target system:** Omron NJ301-1100 (Sysmac Studio v1.30), Accurax G5 EtherCAT Servo Drive (`R88D-KN02H-ECT`), and `R88M-K20030H-BS2` motor.
- **Protocol:** EtherNet/IP CIP symbolic tag read/write (`NativeCipTransport` `0x0A` batch by default, or optional `aphyt` via `requirements-aphyt.txt`); optional read-only FINS/UDP (`9600/UDP`) and USB Direct diagnostics.
- **HMI stack:** PySide6, Qt Designer (`main_window.ui`), PyQtGraph, and QThread with a 100 ms poll.
- **HMI-first focus:** SoftHMI primarily connects to NJ301-1100 controllers exposing published global CIP variables (`Publish Only`). PLC-side ladder/ST changes should remain minimal and optional for HMI-driven bench functions.

## Current software work

### Audit remediation follow-ups

#### Wave 1 — Pre-hardware remediation

##### T0 — Worker safety, SDO mutex, and snapshot fail-safe (`src/plc_worker.py`, `src/sdo_mailbox.py`, `src/sequence_runner.py`)

- [x] Enforce per-axis 3,000 RPM velocity clamp, parameter write readback verification, and toggle verification across all axes in `PlcWorker._write_single()` (not only `self.tags`); add jog-clear retry to `__WRITE_AXIS_KEY__`.
- [x] Add a shared mailbox-owner exclusion check in `src/sdo_mailbox.py` across `_step_sdo_queue()`, `_step_drive_scan()`, `_step_sdo_write_queue()`, and `_step_diag_requests()`.
- [x] Restrict `_missing_optional_tags` blacklisting to `TagNotFoundError` in **both** batched and non-batched read paths in `src/plc_worker.py`.
- [x] Default missing snapshot status flags (`mc_en`, `drv_ready`, `plc_run`, `ecat_ok`, `drv_main_pwr`) to fail-safe `False`, wire `sto_active` with cached `60FDh` (`SF1`/`SF2`) alongside `estop_active`, and update any tests affected by fail-safe `False` defaults.
- [x] Add `math.isfinite()` guards to `SequenceStep.__post_init__` and abort `SequenceRunner.tick()` on `wd_trip` or `travel_blocked`.
- [x] T0b: compute `sto_active` through one helper using `decode_g5_digital_inputs(...).sto_active` (sim path reads simulated `60FDh`); clear `_live_sdo_status_by_node` in `_disconnect_live()`; store a `digital_inputs_ts` timestamp but never auto-expire a tripped STO without a fresh `60FDh` read or disconnect.
- [x] T0b: translate aphyt `CIPException` status `0x04`/`0x05` to `TagNotFoundError` in `AphytCipTransport.read_tag()`, and gate `extra_read_tags` on the base symbol (`tag.split(".", 1)[0].split("[", 1)[0].lower()`) against discovered PLC variables.
- [x] T0b: extend `tests/test_t0_worker_safety.py` (per-axis clamp and live `__UPDATE_AXES__` refresh, all four SDO state machines under contention, `__WRITE_AXIS_KEY__` jog-clear retry, `_read_staggered_tag`, E-Stop/extra-tag blacklist branches, sim-path STO, disconnect cache clear, aphyt translation).
- [ ] Follow-up (not in T0): no periodic background `io` SDO poll feeds the `60FDh` cache, so live `sto_active` from `60FDh` only updates when a Drive I/O read is requested; revisit with the Gate C soak, and keep `HMI_Sts_EStop` as the primary live STO indicator until then.

**T0 acceptance:** targeted worker, SDO mailbox, sequence runner, and snapshot tests pass under `QT_QPA_PLATFORM=offscreen`.

##### T1 — Calibration dialog safety and atomic retry

- [x] Synchronize the target axis label and window title in `set_target()`; reset prior samples and retargeting state.
- [x] Add the unit-aware drift threshold `max(0.5, 0.001 * pulses_per_rev)` in native axis units.
- [x] Align `_consistency_pct()` in `src/position_calibration.py` with Gate A3 (`max(fwd, rev)` denominator).
- [x] Guard servo-on and disconnect (`set_connection()`) transitions:
  - [x] Keep idle captures unchanged and avoid repeated `_reset()` calls.
  - [x] Abort an in-flight baseline or later-stage capture.
  - [x] Preserve a completed read-only calibration review (`self._result is not None`).
- [x] Stop `self._sample_timeout` on dialog `closeEvent` / `reject`.
- [x] Make the final sample atomic:
  - [x] Validate the calculated result before appending the third reading.
  - [x] Advance `_stage_index` only after successful calculation.
  - [x] Preserve the first two readings for retry after rejection.
- [x] Add focused tests for retargeting, idle/baseline/mid-run/completed servo-on & disconnect states, unit-aware drift, SDO timeout, final-sample retry, negative-first rotation, and boolean drive-position inputs.

**T1 acceptance:** targeted calibration and commissioning tests pass under `QT_QPA_PLATFORM=offscreen`; no hardware writes or simulation bypasses are added.

##### T2a — PLC ST, TSV, ladder guide, and checklist safety

- [x] Implement the two-path stop behavior in `sysmac_plc/HMI_Interface.st`:
  - [x] Clear motion state (`startpg` included) and `HMI_SDO_WriteReq` on `wd_trip OR HMI_Sts_EStop`.
  - [x] Execute `MC_Stop` during normal deceleration when `MC_Axis000.Status.ErrorStop` is false.
  - [x] Execute `MC_ImmediateStop` when `MC_Axis000.Status.ErrorStop` is true.
- [x] Interlock `fbCoEWrite.Execute` against servo power, watchdog trip, E-Stop, read/write conflicts, and write busy state (`sdoWrArmed` gates new request arming while preserving W502 `Execute` edge semantics).
- [x] Apply `CheckReal` or equivalent finite-value checks before arithmetic or `MIN/MAX` handling for velocity, acceleration, deceleration, jerk, and target position.
- [x] Refuse motion commands for `NaN`, `±Inf`, or out-of-approved-range parameters; do not silently substitute fallback values (only `stopDecel` keeps a safe non-zero floor for `fbStop`).
- [x] Fix TSV defaults: initialize `HMI_Sts_PLCRun` / `HMI_Sts_ECATOk` to `FALSE`, and fix the `500.0 pls/s²` (20-second coasting stop) default to `20000.0`.
- [x] Fix `sysmac_plc/Section0_Ladder_Guide.md`: clear `startpg := FALSE` on trip, add `[/ wd_trip]` on Rung 2, remove `[/ pwr_homed]` on Rung 4, and replace `_EC_ErrFlag`.
- [x] Move Section 6a ahead of Section 6 in `sysmac_plc/Commissioning_Checklist.md`.
- [ ] Record live encoder/axis conversion and clarify `262,144` cycles/rev versus `1,048,576` counts/rev without changing numeric limits before Gate A2/A3.
- [ ] Keep numeric motion limits unchanged until live scaling is verified and approved.
- [x] Assign `Commissioning Engineer` (human role) as the physical safety owner for E-Stop/STO polarity, watchdog behavior, SDO/EEPROM writes, and USB hardware writes.
- [ ] `[Post-Gate A2 — do not edit before live scaling verification]` Record approved `MAX_ACCEL`, `MAX_DECEL`, jog distance, position bounds, and velocity bounds after Gate A2.
- [ ] `[Post-Gate A2 — do not edit before live scaling verification]` Apply the initial software planning limits: `0.25 rev` maximum jog distance and `60 RPM` maximum velocity until Gate A4.

**T2a acceptance:** offline Sysmac Studio `Build Controller (F7)` reports 0 errors — **verified 2026-12-21** on `SoftHMI_NJ301_G5_ST_SDO_F7_Test_v2.smc2` (`0 Errors`, `64 Warnings`: 63 `Publish Only` concurrency advisories + 1 *"The program is not assigned to Task"* on `Program1`); live scaling and numeric limits remain gated until owner verification and A2/A3 sign-off.

##### T2b — Pure-ladder generator (`tools/smc2_tool.py`) safety fixes

- [x] Fix `3servo-sequence` Rung 0 self-blocking `StartPulse` logic.
- [x] Fix `StopReq` / `PowerReq` `ErrorStop` fault deadlock.
- [x] Fix `HMI_Sts_Busy` double-coil output.
- [x] Add jog mutual exclusion.
- [x] Wire `HMI_Sts_EStop` in `_add_servo_rungs()` (keep `HMI_Act_FollowErr` published-only in pure-LD until `SUB` XML is `F7`-verified; populated in ST `HMI_Interface.st`).
- [x] Fix `op_build_ladder()` backend discovery / `--axis` validation, `verify_archive()` BOM-prefixed NDJSON, and `audit_project()` scoped literal regex & multi-drive pairing.
- [x] Sync `docs/SMC2_LADDER_SPEC.md` and `tools/README.md`.
- [x] Run Sysmac Studio `F7` build verification on the regenerated pure-ladder `.smc2` archives *(verified 2026-12-21: `SoftHMI_3Servo_Seq_F7_Test.smc2` `0 Errors`, `77 Warnings`; `SoftHMI_3Wire_Servo_F7_Test.smc2` `0 Errors`, `74 Warnings` — 55 concurrency + 19 unused-scratchpad-output advisories)*.

**T2b acceptance:** `tests/test_smc2_tool.py` and `tests/test_lab_exercises_and_audit.py` pass; generated `.smc2` archives pass `smc2_tool.py verify` and `audit`.

##### T3 — Native CIP frame validation, polling timeout, and tag checker

- [x] Preserve the outgoing EtherNet/IP sender context and verify `reply_cmd`, `sender_context`, `reply_session`, and `reply_service` (`cip_request[0] | 0x80`).
- [x] Close and invalidate the socket/session when reply command, sender context, or session mismatches; cap `refresh_variables()` pagination; raise `TransportError`/`ValueError` instead of raw `struct.error` in `encode_cip_value()`.
- [x] Keep `reply_timeout=5.0 s` for connect/discovery.
- [x] Apply the separate steady-state `poll_timeout=1.5 s` after `refresh_variables()` completes.
- [x] Fix `tools/plc_tag_checker.py` to exit non-zero on read errors and log `[WARN]` on batch fallback.
- [x] Add tests for mismatched reply command, mismatched sender context, socket/session invalidation, post-connect poll timeout, and tag checker exit codes.
- [x] Record the CIP soak criteria in this file: warning p95 `150 ms` / max `300 ms`; failure max `500 ms`.

**T3 acceptance:** `tests/test_native_cip.py` and `tests/test_plc_transport.py` pass; public transport signatures remain backwards-compatible.

##### T4a — Build, USB packaging, CI, simulator/reader alignment, and documentation remediation

- [x] Restore `SOFTHMI_LITE`, `SOFTHMI_ONEDIR`, and `QT_QPA_PLATFORM` environment values after build success or failure, including prior unset state.
- [x] Install `requirements-usb.txt` in at least one CI job or a dedicated USB verification job.
- [ ] Pin and verify `WDI_SIMPLE_SHA256` for `pbatard/libwdi` v1.5.1 `wdi-simple.exe` *(verified 2026-12-21: `pbatard/libwdi` `v1.5.1` GitHub release only publishes `zadig-2.9.exe`, so `DEFAULT_URL` returns `HTTP 404`; supply a source-built `wdi-simple.exe` via `--local-file ... --print-sha256` or keep `SoftHMI-USB.exe` relying on Zadig)*; [x] `scripts/fetch_libwdi.py` fails closed when `WDI_SIMPLE_SHA256` is empty.
- [x] Keep `.github/workflows/release.yml` bundling gated on a verified non-empty `WDI_SIMPLE_SHA256` pin; document LGPL-3.0-or-later / GPLv3 notices and the upstream v1.5.1 source reference in `THIRD_PARTY_NOTICES.md` and `docs/WINUSB_SETUP.md`.
- [x] Fix `src_usb/g5_usb_direct.py` `read_parameter()` `INT16`/`INT8`/`UINT16`/`UINT8` unpacking (needed before Gate B read-only WinUSB comparison), and fix the `2,097,152` (`2 rev` vs `8 rev`) wording in `docs/HARDWARE_RESEARCH.md` and `src_usb/g5_usb_direct.py`.
- [x] Guard `resolve_usb_backend_and_target()` so Win32 never passes `"0590:005b"` into `CreateFileW` when no interface path is resolved (raises `UsbDriverNotReadyError` with WinUSB/`pyusb` guidance).
- [x] In a separate commit (T4c): fix stale SDO keys (`0x371E`/`0x371F`/`0x3727` → `0x3730`/`0x3731`/`0x3739`) and `wd_trip` latch parity in `src/motion_simulator.py`, and fix `Pn739` label, multi-axis ZIP-order pairing, and `[SLWD]` variable table parsing in `src/smc2_reader.py`.
- [x] Document that three-servo layout EtherCAT node values (`1`, `2`, `3`) are simulation placeholders in `sysmac_plc/README.md`; add automated relative-Markdown-link test `tests/test_docs_links.py` (0 broken links).
- [x] Verify build environment restoration with failing build/smoke-test path on Windows (`build_exe.ps1 -Lite` locked-file failure restored `SOFTHMI_LITE`, `QT_QPA_PLATFORM`, and unset `SOFTHMI_ONEDIR`).

**T4a acceptance:** link checks pass with 0 broken links; USB dependencies pass CI; clean build and smoke-test paths leave the caller environment unchanged.

**Wave 1 final verification**

- [x] Run `ruff check .`.
- [x] Run `QT_QPA_PLATFORM=offscreen pytest -q` with a 180-second timeout *(local: `302 passed, 6 skipped`; CI `#111` green on `e04206f` in `2m 54s`)*.
- [x] Review the final diff for safety-critical changes and confirm no live-hardware writes or numeric scaling updates were introduced (`TRAVEL_LIMIT`, `MAX_VEL`, `WD_TIMEOUT` unchanged; `allow_hardware_writes=False` intact).

#### Wave 2 — Optional quality and maintainability follow-ups

##### T4b — Incremental Ruff rule expansion

- [x] Enable `I` and fix import-order findings in a separate commit (`4d7ab97`).
- [x] Enable `B` and fix or document valid bugbear exceptions in a separate commit (`21bd12f`).
- [x] Enable `UP` and review modernization diffs in a separate commit.
- [x] Run lint and the full offscreen test suite after each rule expansion commit.

##### T5 — Replace silent exception swallowing

- [x] Replace silent `except ...: pass` blocks in transport, USB, and config layers with targeted `log.debug(...)` breadcrumbs (`3c49034`, `src_usb/`).
- [x] Preserve documented socket-close cleanup behavior.
- [x] Re-run transport, USB, and config test coverage.

##### T6 — Decompose runtime monolith hotspots

- [x] Split `src_usb/usb_direct_dialog.py` tab/panel construction into focused widget classes (`05b970e`, `src_usb/usb_direct_panels.py`).
- [x] Extract `src/plc_worker.py` command dispatch from `_drain_write_queue()` (`0cc29cd`).
- [x] Extract `main.py` widget binding and telemetry presentation helpers (`src/ui_widget_binder.py`, `src/ui_telemetry.py`).
- [x] Preserve external Qt signals and public APIs.
- [x] Re-run lint and the full offscreen test suite after behavior-preserving refactors.

### Phase 20 — Pure-ladder `.smc2` generator

- [x] Add the `3servo-sequence` generator template: sequential 10-second acceleration to 3000 RPM, simultaneous direction reversal only at full speed, controlled stop, and automatic power re-enable on Start.
- [x] Open `SMC2 samples/ThreeServo_Sequential_CW_CCW_Demo_v2.smc2` in Sysmac Studio and confirm it compiles (user-verified; Sysmac version and warning count not reported).
- [x] Add `smc2_tool.py catalog` to group versioned/edit-numbered sample filenames and identify the highest suffix as the latest candidate for manual Sysmac Studio testing.
- [x] Add catalog `--audit`/JSON metadata and improve the standard Ladder generator with `HMI_Sts_EStop` and `HMI_Act_FollowErr`, matching the repository's safety/telemetry TSV definitions.
- [ ] Review motor scaling/direction and perform controlled commissioning before any live run; retain the Sysmac Studio version, build output (0 errors and warning count), and a reduced-speed bench log with the shaft decoupled confirming M1 → M2 → M3 ramp order, early direction reversal blocked, reversal permitted only when all three axes report `InVelocity`, and `MC_Stop` halting all axes cleanly.
- **Standing boundary:** Keep the 3D-simulation and Nanotec/NX1P2 application samples excluded from SoftHMI implementation under the canonical [Omron 3D-simulation reference boundary](SMC2_ST_AGENT_GUIDE.md#omron-3d-simulation-reference-boundary). The offline archive verifier reports malformed XML in one nested entry in selected samples, so neither warning can be resolved by filename/version alone.

See the [ladder generator specification](SMC2_LADDER_SPEC.md).

### Motor pulses-per-revolution calibration wizard

- [x] Implement a read-only wizard to help commissioning staff measure and compare drive and axis position scaling by manually turning the motor shaft with servo torque disabled and the brake disengaged:
  - [x] Trace available position sources: `HMI_Act_Pos` is `MC_Axis.Act.Pos` in Sysmac axis units; CoE `0x6064` is drive position actual value in command units. Neither is labeled as a raw encoder-count stream by SoftHMI.
  - [x] Require operator confirmation that the correct axis/motor is selected, servo torque is disabled, the brake is disengaged, the load is secured, and the shaft is safe to turn by hand. The wizard does not energize the brake or write PLC/drive settings.
  - [x] Capture a baseline, an operator-measured half/full turn in one direction, and the reverse return; calculate units per motor revolution and direction for both sources, handle signed 32-bit drive-position rollover, and report directional consistency.
  - [x] Present separate drive command-unit and Sysmac-axis-unit results, the current SoftHMI `Motor pls/rev`, and explain that candidates depend on configured native units and mechanical ratio.
  - [x] Support start-over/close and reject unavailable, stale, changing, invalid, or non-reversing samples. Disable the hardware procedure in simulation.
  - [x] Add focused calculation/UI tests and document the procedure in the [commissioning checklist](../sysmac_plc/Commissioning_Checklist.md).
- [ ] Verify live G5 `0x6064` and Sysmac position readings with servo torque disabled and brake disengaged; confirm the displayed units against the actual Sysmac conversion fields before using the candidates on hardware.
  - Record the wizard readout and a screenshot from the live NJ301/G5 over at least one full turn out-and-back.
  - Compare positive- and negative-rotation `pulses_per_rev`; accept only a relative difference of `<= 1.0%`.
  - Cross-check each axis/node against Sysmac Studio Unit Conversion Settings and EtherCAT `0x6091:01`/`0x6091:02`.

### Servo digital twin

- [ ] Deliver a validated, physics-informed digital twin for one configured servo axis, with a design that can later scale to multiple axes:
  - [x] Define first-version scope and acceptance: one deterministic, fixed-step, simulation-only motor/load plant using explicit axis parameters; expose physical position, speed, and torque, and model drive-control behavior only to the fidelity supported by verified data. Require explicit physical parameters, test torque/inertia response, load/friction equilibrium, configured torque/speed limits, repeatability, and time-step convergence. Do not use the twin for safety functions or live hardware writes, or claim G5 controller fidelity before calibration.
  - [x] Inventory repository evidence, sources, units, and gaps; distinguish saved project data from verified live hardware data.
    - [x] Record documented hardware: the `R88M-K20030H-BS2` is 200 W, 200 VAC, 3,000 r/min rated / 6,000 r/min maximum, 0.64 N·m rated / 1.91 N·m peak, 1.5 A rms rated, with a 20-bit incremental encoder; the `R88D-KN02H-ECT` is rated 200 W / 1.6 A rms continuous. Source: [hardware research](HARDWARE_RESEARCH.md).
    - [x] Distinguish physical encoder resolution from PLC scaling: `unit_scaler.py` defaults to 10,000 pulses/rev; [HMI_Interface.st](../sysmac_plc/HMI_Interface.st) has a separate 262,144 pulses/rev example; and the two local Omron project samples parsed by [smc2_reader.py](../src/smc2_reader.py) report `MC_Axis000` at 10,000 pulses/rev. These are different project configurations, not confirmed live settings; the [commissioning checklist](../sysmac_plc/Commissioning_Checklist.md) requires verifying the actual Sysmac axis conversion. The software's 3,000 RPM cap is not the motor's documented 6,000 RPM maximum.
    - [x] Parse the `baseline for working Servocontrol.smc2` and [three-servo project](<../SMC2 samples/ThreeServo_Sequential_CW_CCW_Demo_v2.smc2>): each reports one `MC_Axis000` configured in `mm`, with EtherCAT node 2. Saved drive parameters in these archives are project snapshots, not live readback.
    - [x] Record remaining unknowns: motor rotor inertia and electrical constants, verified G5 current/velocity-loop settings, and actual load inertia, friction, and coupling ratio. Calibration will need a technician-approved parameter readout and position/speed/torque measurements under the existing commissioning safety checks; none are available in the repository.
  - [x] Design the axis-scoped core separately from the HMI polling loop: accept motor-torque and signed external-load-torque inputs at a required fixed step, and evolve the shaft using `J_eq * alpha = torque - load - viscous_friction * speed`. Apply explicit configured torque/speed caps; leave G5 control loops, electrical dynamics, and gear/load parameter derivation outside the core until verified data is available.
  - [ ] Implement and validate the hardware-configured drive/motor/load model:
    - [x] Add the parameterized mechanics core in [servo_plant.py](../src/servo_plant.py) and focused tests in [test_servo_plant.py](../tests/test_servo_plant.py); this is a generic foundation, not a calibrated G5 twin.
    - [ ] Bind verified motor/load parameters and integrate the model with the simulator only after those parameters and command mapping are confirmed.
  - [ ] Calibrate and compare the model against safely collected single-axis measurements; document error and limitations before claiming fidelity.
    - [ ] Position error: `<= 0.5%` of commanded move or `<= 0.01 rev` steady-state.
    - [ ] Velocity error: `<= 2.0%` of commanded speed in steady-state.
    - [ ] Torque error: `<= 10.0%` of rated torque in steady-state.
    - [ ] Time step: `<= 10 ms`; settling time within `±10%` or `±50 ms` of hardware response to a `±2%` band.
  - [ ] Extend to multiple axes only after the single-axis acceptance criteria pass; add coupling or synchronization only when supported by the machine requirements.

## `.smc2` layout and simulation notes

When preparing a SoftHMI layout for a Sysmac project, use SoftHMI's `.smc2` import/reader and multi-axis configuration; do not assume the project has only one axis. Cross-check discovered axes against the archive's `MC_Axis*` globals and configure additional axes as needed. The recommended tag profile may still be generic, so verify published tags and custom application controls separately. See the [ST agent guide](SMC2_ST_AGENT_GUIDE.md).

- [x] Plan 3D-free interfaces from the English Omron reference manuals: preserve axis-ready/home/jog/preset/sequence profiles, X/Y/Z/Theta/R axis expansion, CKD preset-target/execute behavior, level-controlled actuator commands, opposed-command mutual exclusion, and station stop/fault/watchdog/E-Stop dominance. See [3D-free interface contracts (planned)](SMC2_ST_AGENT_GUIDE.md#3d-free-interface-contracts-planned) *(code/template implementation remains parked post-gates)*.
- **Standing boundary:** Where an English manual is available, do not use its Japanese duplicate for planning. Do not import 3D models, CAD geometry, shape scripts, or 3D-simulation project assets. See [Omron 3D-simulation reference boundary](SMC2_ST_AGENT_GUIDE.md#omron-3d-simulation-reference-boundary).
- **Standing boundary:** Treat manual/demo sequences as source ownership and state-planning references only; add application-specific feedback, timeout/recovery, and safety/error design rather than importing omitted 3D-sample error handling.

- [x] Document in `sysmac_plc/README.md` that `SoftHMI_ThreeServo_Sequence_Layout.json` uses simulation EtherCAT node placeholders (`1`, `2`, `3`); require matching the live Sysmac topology before connecting (sample projects map `MC_Axis000` to node 2). *(Completed under T4a.)*
- [x] Add a three-servo sequence simulation model for the generated project; keep continuous rotation independent of the generic linear-axis travel limit.
- [x] Confirm the reported `0x5430` screenshot was from simulation and prevent the sequence model from triggering that generic linear-axis limit; ordinary linear simulation retains its limit.

## Hardware verification gates

- [ ] Verify physical E-Stop/STO feedback, PLC watchdog trip behavior, and configured travel/velocity limits on the NJ301.
  - Retain a dated bench log showing physical E-Stop drops the drive to STO and halts motion; SoftHMI shutdown and Ethernet loss trip the PLC watchdog within its configured timeout and zero outputs; and travel/velocity limits stop motion before mechanical end stops.
- [ ] Confirm unique EtherCAT node addresses, axis-to-drive mapping, exact pulses-per-revolution values, and axis scaling.
- [ ] Complete a 5-minute Native CIP soak during jog/move/SDO activity, including disconnect and reconnect after an Ethernet cable pull.
  - Retain a continuous log and CSV trend covering at least 300 seconds, with zero unhandled exceptions, poll latency within an agreed bound, and clean safe-state, disconnect, and reconnect behavior after physical cable unplug/replug.
- [ ] Verify live G5 SDO writes and `1010:01` EEPROM save on the NJ301 and Accurax G5.
  - For a technician-approved benign parameter, retain readback before write, after write, after `1010:01`, and after a full drive power cycle; confirm persistence and zero drive alarms.
- [ ] Verify read-only G5 USB access over WinUSB; compare the dump against `.smc2` and EtherCAT SDO values.
  - Retain a programmatic comparison against the `.smc2` snapshot and live EtherCAT reads for `0x1018`, `0x6064`, `0x6091`, `0x3504`, and `0x3400`, with zero unexplained mismatches, plus a test confirming `allow_hardware_writes=False` remains enforced.
- [ ] Keep USB hardware writes disabled (`allow_hardware_writes=False`) until the required live read-only verification and trace checks pass.

## Verification order and unresolved acceptance limits

### Omron manual-derived ST and motion validation

- [ ] Confirm [W501 E1-49](https://files.omron.eu/downloads/latest/manual/en/w501_nj_nx-series_cpu_unit_software_users_manual_en.pdf), [W502 E1-45](https://files.omron.eu/downloads/latest/manual/en/w502_nj_nx-series_instructions_reference_manual_en.pdf), [W507 E1-29](https://files.omron.eu/downloads/latest/manual/en/w507_nj_nx-series_cpu_unit_motion_control_users_manual_en.pdf), and [W508 E1-28](https://files.omron.eu/downloads/latest/manual/en/w508_nj_nx-series_motion_control_instructions_reference_manual_en.pdf) revision applicability to the repository's Sysmac Studio v1.30 / NJ301-1100 target; record firmware/controller/software versions and whether catalog revisions match the installed release.
- [ ] Reconcile `HMI_Interface.st`, `FB_HMI_Axis.st`, and `HMI_MultiAxis_3Axes_Example.st` with W501/W502:
  - [ ] Verify supported ST constructs, POU/task usage, persistent FB instance behavior, variable scopes/types, expression and assignment rules, and general instruction invocation syntax against Sysmac Studio.
  - [ ] Verify the repository's instruction calls and omitted/required input pins against W502 and a successful target-project build.
  - [ ] Record Sysmac `F7` build 0-error/0-warning or exact warning/error results; do not mark manual guidance verified by PDF text alone.
- [ ] Reconcile motion logic and commissioning assumptions with W507/W508:
  - [ ] Verify axis variable names/members, command FB pin names/types, execution behavior, stop and immediate-stop choices, and axis-state transitions used by the PLC examples.
  - [ ] Verify live axis unit conversion, pulses/revolution, positive direction, electronic gear/ratio, velocity/acceleration units, and travel limits in Sysmac Studio and EtherCAT drive parameters.
  - [ ] Test normal stop and error-stop behavior only under the approved bench sequence and safety owner; confirm PLC logic, axis status, and hardware outcome rather than assuming manual text maps directly to this project.
- [ ] Keep W508 E1-20 only as a historical comparison revision unless project/firmware compatibility requires it; do not treat revision differences or catalog numbers as proof of equivalent behavior.

### Additional Omron manual-derived items to test

- [ ] Confirm whether [W503 E1-43](https://files.omron.eu/downloads/latest/manual/en/w503_nj_nx-series_troubleshooting_manual_users_manual_en.pdf) revision applicability matches the NJ301-1100 firmware/controller in use; do not assume the latest manual covers this project version.
  - [ ] Identify potentially relevant CPU/task, watchdog, EtherCAT/axis, and communications error sections and compare names/codes with repository logs and live controller data.
  - [ ] Verify any candidate recovery/reset sequence in simulation or under the approved commissioning procedure; do not add it to safety logic or hardware procedures solely from manual text.
  - [ ] Record the exact controller, firmware, manual revision, observed code/status, evidence source, and approved recovery for any mapped fault.
- [ ] Confirm whether [W504 E1-53](https://files.omron.eu/downloads/latest/manual/en/w504_sysmac_studio_operation_manual_en.pdf) revision/features correspond to the repository's Sysmac Studio v1.30 workflow; menu names and procedures may differ by installed version.
  - [ ] Verify project build, transfer, online monitoring, simulation/verification, and troubleshooting steps used for this project in the installed Sysmac Studio.
  - [ ] Retain build output and exact Sysmac Studio/controller/firmware versions rather than treating a PDF description or an offline project audit as a build.
- [ ] Confirm whether [W506 E1-37](https://files.omron.eu/downloads/latest/manual/en/w506_nj_nx-series_cpu_unit_built-in_ethernet_ip_port_users_manual_en.pdf) revision/configuration topics apply to the NJ301-1100 and the project's actual built-in port settings.
  - [ ] Compare documented built-in EtherNet/IP/CIP setup and status/timeout concepts with the configured CPU project and live network settings.
  - [ ] Verify whether relevant Native CIP behavior, `Published`/symbolic tag access, connection/session handling, timeout/reconnect, and FINS/UDP options are supported and configured as intended.
  - [ ] Add live evidence and focused tests before changing transport defaults or documenting a network configuration as project-verified.
- [ ] Treat W503/W504/W506 additions as candidates for review/testing only; no listed item is project truth until matched to a target project, installed tool version, live controller/network evidence, or approved bench result.

- **A — Before routine energized motion:** Complete the calibration-dialog fixes/tests (A1), document simulation node placeholders, then verify the live EtherCAT topology, axis mapping, and scaling with servo torque disabled (A2). Complete read-only position calibration with the brake disengaged and load secured (A3) before relying on SoftHMI RPM/position scaling; A4 safety checks depend on A2 and on A3 when that scaling is used. Verify E-Stop/STO, watchdog, and travel/velocity limits before routine motion. The first energized single-axis jog is limited to `<= 60 RPM` by the [commissioning checklist](../sysmac_plc/Commissioning_Checklist.md). Three-servo commissioning starts at `60 RPM` with a `0.5 s` linear ramp (`120 RPM/s`), after unloaded single-axis commissioning.
- **B — Before hardware writes:** Permit a live EtherCAT SDO write only after A2 and A4, with an authorized engineer and a technician-approved benign parameter. WinUSB read-only comparison needs verified node mapping and torque disabled; it may proceed independently of A4/B1. Keep USB writes disabled until read-only verification and trace checks pass and a separate signed approval is recorded; USB write enablement is not a prerequisite for Ethernet/CIP HMI release.
- **C — Before production release:** Resolve the `main`/release-branch policy, verify build-script environment restoration, and pass clean default onefile builds and headless smoke tests. Complete the Native CIP soak after A4 and SDO mailbox verification (B1). Live deployment of the three-servo template additionally requires commissioning after A2, A4, and the soak; this does not automatically gate a general Ethernet/CIP HMI release. The servo digital twin is post-release, non-blocking R&D and must not be used for safety functions or live hardware writes.

### Remediation and commissioning gates

| Gate | Status / required evidence |
| :--- | :--- |
| T0 | Worker multi-axis safety, SDO mutex, fail-safe snapshot defaults, and sequence guards must pass. |
| T1 | Implemented calibration fixes and focused tests must pass. |
| T2a | Structural PLC stop/SDO/interlock/TSV/guide changes must pass offline Sysmac build; numeric constants remain gated. |
| T2b | Pure-ladder generator (`tools/smc2_tool.py`) fixes must pass unit/audit tests. |
| T3 | CIP frame/context validation, `1.5 s` poll timeout, and tag checker fixes must pass focused tests. |
| T4a | Build, USB, CI, license/SHA, `INT16` sign-extension, simulator/reader alignment, and Markdown-link remediation must pass. |
| A2/A3 | Record live `0x6064`, `0x6091:01/:02`, Sysmac unit conversion, axis scaling, and `<= 1.0%` calibration directional consistency. |
| A4 | Commissioning Engineer signs off E-Stop/STO polarity and watchdog behavior; approve travel/velocity limits and maximum jog distance. |
| B1 | Commissioning Engineer approves one benign SDO write and `1010:01` EEPROM save, with before/after/power-cycle evidence. |
| C | Pass the 5-minute CIP soak and cable-pull reconnect test. |

- **Remediation completion gates:**
  - [x] T0 complete: per-axis worker safety, SDO mailbox mutex, `TagNotFoundError`-only blacklist, fail-safe `False` snapshot defaults, and sequence runner guards are implemented and tested (T0 + T0b; ruff clean, full offscreen suite 275 passed / 6 skipped).
  - [x] T1 complete: calibration retargeting, servo-on/disconnect state handling, unit-aware drift, gate-aligned formula, `_sample_timeout` cleanup, and atomic final-sample retry are implemented and tested.
  - [x] T2a/T2b complete for offline work: `T2a` (W502 4-parameter `CheckReal`, `MC_ImmediateStop`, `sdoWrArmed`, TSV/guide/checklist fixes) and `T2b` (`smc2_tool.py`) all passed Sysmac Studio `F7` with `0 Errors` on 2026-12-21 (`SoftHMI_3Servo_Seq_F7_Test.smc2`, `SoftHMI_3Wire_Servo_F7_Test.smc2`, `SoftHMI_NJ301_G5_ST_SDO_F7_Test_v2.smc2`). Numeric motion limits remain gated on A2/A3.
  - [x] T3 complete: CIP reply validation, separate poll timeout, and `plc_tag_checker.py` exit codes are implemented and tested.
  - [ ] T4a complete: `T4a` + `T4c` code, USB/CI checks, `INT16` fix, `[SLWD]`/reader/simulator alignment, Windows build-script failure-path env restoration, and Markdown link validation pass; pinning `WDI_SIMPLE_SHA256` (`--print-sha256` online) remains pending.
  - [x] Wave 2 complete: optional `T4b` (ruff `I`/`B`/`UP`), `T5` (silent `except: pass` logging breadcrumbs), and `T6` (`usb_direct_dialog.py`, `plc_worker.py`, `main.py` decompositions) are implemented and verified.

- **Approved starting limits:** calibration drift uses `max(0.5, 0.001 * pulses_per_rev)` native axis units; invalid HMI parameters refuse motion; completed calibration review is preserved; steady-state CIP timeout is `1.5 s`; A3 permits at most `1.0%` directional difference; initial three-servo commissioning is `60 RPM` with a `0.5 s` ramp.
- **Live-hardware values pending:** `0x6064`, `0x6091:01/:02`, Sysmac pulses/revolution, Sysmac axis units/revolution, `MAX_ACCEL`, `MAX_DECEL`, final jog distance, position/velocity bounds, and travel-limit margin.
- **Safety owner:** Commissioning Engineer (human role) for E-Stop/STO polarity, watchdog behavior, SDO/EEPROM writes, and USB hardware writes.
- **Digital-twin targets:** apply only after a calibrated single-axis model: `<= 0.5%` position error or `<= 0.01 rev`, `<= 2.0%` velocity error, `<= 10.0%` torque error, `<= 10 ms` timestep, and `±10%`/`±50 ms` settling criterion.

Commissioning procedures are in the [hardware checklist](../sysmac_plc/Commissioning_Checklist.md) and [WinUSB setup guide](WINUSB_SETUP.md).

## Architectural Reference & Parked Roadmap

### Verified `.smc2` Layout Notes (v1.30–v1.64)

- **Dual format support in `tools/smc2_tool.py`:** Supports Sysmac Studio v1.30 XML and v1.40–v1.64 `[SLWD]` variable tables (`Project.tables()` unified with `is_slwd=True`) as well as NDJSON ladder bodies.
- **Four linked axis locations:**
  1. `.oem`: `AxesRootEntity` → `AxisSettingEntity` (`DN="{name} ({num})"`).
  2. `{oem_dir}/{axes_root_id}.xml`: `<VariablesData><Entity ... /></VariablesData>`.
  3. `VAR_GLOBAL` (XML or `[SLWD]`): `_sAXIS_REF` with `Address="MC://_MC_AX[{num}]"`, `IsReadOnly="true"`, `IsConstant="true"`.
  4. `{oem_dir}/{axis_id}.xml`: `NexAxisGeneralSetting`, `NexAxisScaling`, `NexAxisDynamics`, `NexAxisStopOptions`, `NexAxisLimits`, `NexAxisHoming`, and `NexAxisCount`.
- **Verified v1.30 XML generation rules:** See [SMC2_LADDER_SPEC.md §8](SMC2_LADDER_SPEC.md#8-verified-sysmac-studio-v130-rules-from-f7-testing-2026-12-21) for the 6 verified Sysmac Studio `F7` (`0 Errors`) v1.30 XML POU/ladder generation rules.
- **Archive size guard:** Keep `MAX_SMC2_TOTAL_BYTES = 100 MB` intact as a zip-bomb cap; archives with heavy embedded 3D CAD meshes exceeding 100 MB are intentionally rejected by default.

### Sysmac 3D Simulation Notes (Reference Only — Out of Scope for SoftHMI)

- **Reference manual:** Omron `W618-E1-10` (*Sysmac Studio 3D Simulation Function Operation Manual*, April 2023). Requires Sysmac Studio 64-bit v1.40+ and the `SYSMAC-SA401L-64` option license. *(Reference only; not implemented in SoftHMI.)*
- **Archive structure:**
  - `.oem` nodes: `Simulation` / `VirtualDisplaySetting` / `PhrEquipmentObjectCad`.
  - `{solution_id}/CAD/{cad_id}/`: stores Wavefront `.obj`/`.mtl` + `.extobj` assets (imported from STEP AP203/214/242 or IGES 5.3+).
  - `{solution_id}/{cad_id}.xml`: `<ModelData>` uses right-handed `(X, Y, Z)` mm coordinates and Z-Y-Z Euler `(yaw, pitch, roll)` degrees, binding `MC_Axis*` via `AxisTrackingId`.
- **Sections of interest if an external simulator bridge is ever revisited:** Section 7 (*Behaviors Settings*) and Appendix A-2 (simulator caveats).
- **Hard boundary:** SoftHMI's `StageVisualizerDialog` remains strictly 2D and 3D-mesh-free (`CAD/` and `PhrEquipmentObjectCad` stay excluded).

### Post-Wave-2 & Post-Hardware-Gate Roadmap (Parked)

- **Hold current layout:** Keep the existing single-app layout until Wave 2 (`chore/wave2-quality-hygiene`) and live Hardware Gates `A2 → A3 → A4 → B1 → C` complete. *(All items below are parked post-gates and not yet implemented.)*
- **Planned monorepo entry-point split (post-gates):** Separate entry points for the `SoftHMI` runtime, `USB Direct Service` (from `src_usb/`), and an `SMC2 Utility` GUI backed by a modularized `smc2_tool` library (retiring `src/smc2_reader.py`).
- **Long-term trajectory:** `HMI-to-SMC2` → `Python-to-SMC2 DSL` → `Natural Language → Python/IR → SMC2 + HMI`.

## Completed work

### `smc2_tool.py` capabilities (`S1a`–`S6b`, merged to `main` in `b6ab66f`)

- [x] **S1a (`bb3c353`):** `.oem` POU resolver (`Project._oem_var_table_to_pou()`, `VarTable.pou_name`, `Project.pou_var_table()`), `add-var` (`global`/`external`/`local`, `--pou`, `--initial`, `--comment`, `--publish`, `--update`, XML + `[SLWD]`, FB types in `local`), and `remove-var` (XML + `[SLWD]`, system-var refusal, LD/ST reference guard with `--allow-referenced`).
- [x] **S1b (`4b0def3`):** `unpublish` (`NoPublication` for XML + `[SLWD]`, refusing system variables), optional `--pou` scoping on `list --scope local` and `sync --scope external|all`, `patch_slwd_variables()` exact `+GN=` header matching, `tests/test_smc2_tool.py` S1 test suite (`36 passed, 1 skipped`), and `docs/SMC2_TOOL.md` / `tools/README.md` sync.
- [x] **S2a (`30d5682`):** `PouInfo` / `Project.pous()` (resolving `Program` + `PouBody` + `NexTask` from `.oem`), `list-pous` (table + `--json`), `export-st`, and `sync-st` (`&#xD;\n` XML-escaped `<Text>` + optional `--globals-tsv` / `--externals-tsv` / `--internals-tsv`).
- [x] **S2b (`cec38fd`):** `audit_project()` `POU Task Assignment` (unassigned POUs + same-task `MC_Axis*` overlap) and `ST W502 CheckReal Syntax` checks, S2 tests in `tests/test_smc2_tool.py`, and `docs/SMC2_TOOL.md` / `tools/README.md` sync.
- [x] **S3a (`f9353d4`):** `Project.added` / `Project.removed` archive support, `add-st-pou` (inserts new ST `Program` subtree into `.oem` `IecPous`, creates variables/`<StructuredTextModel>`/`.BookmarkGroup`, syncs optional TSVs and `--task`), and `set-task` (`--assign`/`--unassign` `NexAssociatedProgram` + `<AssociatedProgramModel>`).
- [x] **S3b (`9fbf347`):** Allow `_sAXIS_REF` / `_sSDO_ACCESS` in `op_add_var(scope="external")`, add S3 mixed ST+LD and `set-task` tests in `tests/test_smc2_tool.py`, and sync `docs/SMC2_TOOL.md`, `docs/SMC2_ST_AGENT_GUIDE.md`, and `tools/README.md`.
- [x] **S4a (`fc35bbc`):** `AxisInfo` / `Project.axes()`, `list-axes` (`--json`), `set-axis` (unit + `*Value2` label sync, `NexAxisPulseDenominator` recomputation, soft-limit `<IsEnabled>` toggle, numeric/homing validation), and `add-axis` (virtual/cloned axis across `.oem`, axis XML, `VariablesData`, and `VAR_GLOBAL` `_sAXIS_REF`).
- [x] **S4b (`6909473`):** Add `test_s4_list_and_set_axis` and `test_s4_add_axis_virtual_and_guards` in `tests/test_smc2_tool.py` and sync `docs/SMC2_TOOL.md`, `docs/SMC2_ST_AGENT_GUIDE.md`, `tools/README.md`, `CHANGELOG.md`, and `docs/TODO.md`.
- [x] **S5a (`a26ec40`):** Declarative JSON rung compiler (`_compile_ld_spec` for `series`/`parallel_or`/`fb`/`move`), `export-ld` (`text`/`json` on XML/NDJSON), `sync-ld`, and `add-ld-pou` (`MultipartLadder` `.oem` + companion XMLs, TSVs, `--task`).
- [x] **S5b (`aa0d706`, `a7d620a`):** Add `tools/gen_f7_validation_samples.py` (`F7_Val_LD_Only.smc2`, `F7_Val_ST_Only.smc2`, `F7_Val_Mixed_ST_LD.smc2`), S5 unit tests in `tests/test_smc2_tool.py`, and sync `docs/SMC2_TOOL.md`, `docs/SMC2_LADDER_SPEC.md`, `docs/SMC2_ST_AGENT_GUIDE.md`, `tools/README.md`, `CHANGELOG.md`, and `docs/TODO.md`.
  - **Sysmac Studio `F7` verification (2026-12-21 — 4/4 `0 Errors`):**
    - `F7_Val_ST_Only.smc2` (`add-st-pou` `HMI_Interface` on `PrimaryTask`, `Program0` unassigned, `add-axis MC_Axis001` virtual-servo, `_EC_PDActive`/`_EC_ErrSta`/`MC_Axis000` `VAR_EXTERNAL`, `HMI_SDO_*` globals) compiled with **`0 Errors`, `107 Warnings`** (`Publish Only` concurrency advisories).
    - `F7_Val_Mixed_ST_LD.smc2` (`HMI_Interface` ST + `AuxLogicLD` LD with `series` + `TON` FB on `PrimaryTask`, `Program0` unassigned, `MC_Axis001` virtual-servo scaled to `mm`/`1048576`/`5`) compiled with **`0 Errors`, `110 Warnings`**.
    - `F7_Val_LD_Only.smc2` (`CustomLD` with `series`, `parallel_or`, `move`, and `TON` FB on `PrimaryTask`, `MC_Axis001` virtual-servo) compiled with **`0 Errors`** after fixing `LeftPowerRail` reversed stub order + `<Connection><Name /></Connection>` (matching `parallel sample.smc2` and `F7_Val_LD_Only_7.smc2`, `9f88432`).
    - `F7_Val_Parallel_Cases.smc2` (`ParallelLD`: 3-branch OR, 3-wire seal-in with `post_contacts`, unequal-length 2/1/2 OR, rising-edge + NC Set coil) compiled with **`0 Errors`**. Verified rules recorded in [`SMC2_LADDER_SPEC.md` §8](SMC2_LADDER_SPEC.md#8-verified-sysmac-studio-v130-rules-from-f7-testing-2026-12-21).
- [x] **S6a (`ea44236`):** Extend `info`, `list`, `audit`, `set-axis`, and `add-axis` for Sysmac v1.33–v1.64 `[SLWD]` variable tables alongside v1.30 XML.
- [x] **S6b (`1d41202`):** Add `test_s6_slwd_info_list_audit_and_add_axis` synthetic `[SLWD]` unit tests in `tests/test_smc2_tool.py` and sync `docs/SMC2_TOOL.md`, `CHANGELOG.md`, and `docs/TODO.md`.

### Build iteration speed

- [x] Improve PyInstaller development iteration speed without weakening clean release builds:
  - [x] Record clean build times for the full, Lite, and USB targets; separate PyInstaller time from setup and smoke-test time. Windows 11 / Python 3.12.10 / PyInstaller 6.22.3: full 84.4 s build + 20.1 s smoke (109.5 s total); Lite 87.5 s + 19.4 s (107.4 s total); USB 53.3 s + 13.8 s (70.7 s total). Dependency installation was skipped because the pinned build tools were already installed.
  - [x] Compare repeated no-clean USB builds: 48.9 s, 50.1 s, and 55.0 s versus 53.3 s clean; each repeated run re-analyzed modules (`excludes changed`), so no reliable PyInstaller speedup was demonstrated.
  - [x] Benchmark onedir separately in isolated paths. Matched local runs: full onefile 71.4 s build + 19.7 s smoke versus `-Dev` 58.5 s + 6.3 s; Lite 69.9 s + 16.4 s versus 55.6 s + 6.3 s; USB 45.2 s + 12.8 s versus 32.1 s + 4.1 s. The onedir bundles are larger (full 166.34 MB/388 files; Lite 158.42 MB/385 files; USB 115.76 MB/234 files).
  - [x] Verify full, Lite, and USB onedir builds with smoke tests; verify the default full, Lite, and USB onefile builds still pass and remain the release path.
  - [x] Add and document opt-in `-Dev` onedir builds; keep release packaging and CI on the default onefile mode.
