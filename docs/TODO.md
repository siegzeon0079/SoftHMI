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

- [ ] Update `scripts/build_exe.ps1` to preserve and restore the prior process values (including unset values) of `SOFTHMI_LITE`, `SOFTHMI_ONEDIR`, and `QT_QPA_PLATFORM` on successful and failed build/smoke-test paths; verify restoration behavior.
- [ ] Keep the calibration dialog's displayed axis and EtherCAT node synchronized when `set_target()` changes an already-open dialog; add a regression test that confirms retargeting resets prior samples and displays the new target.
- [ ] Add focused calibration tests for servo-on transitions during baseline and later stages, SDO timeout, axis drift rejection, final-sample error recovery, negative-first direction, and boolean drive-position inputs.
- [ ] Verify calibration sampling stays bound to its selected axis throughout a run, rejects servo-on at the initial stage, and retries the final sample atomically; add guards/tests only for gaps confirmed by review or reproduction.

### Phase 20 — Pure-ladder `.smc2` generator

- [x] Add the `3servo-sequence` generator template: sequential 10-second acceleration to 3000 RPM, simultaneous direction reversal only at full speed, controlled stop, and automatic power re-enable on Start.
- [x] Open `SMC2 samples/ThreeServo_Sequential_CW_CCW_Demo_v2.smc2` in Sysmac Studio and confirm it compiles (user-verified; Sysmac version and warning count not reported).
- [x] Add `smc2_tool.py catalog` to group versioned/edit-numbered sample filenames and identify the highest suffix as the latest candidate for manual Sysmac Studio testing.
- [x] Add catalog `--audit`/JSON metadata and improve the standard Ladder generator with `HMI_Sts_EStop` and `HMI_Act_FollowErr`, matching the repository's safety/telemetry TSV definitions.
- [ ] Review motor scaling/direction and perform controlled commissioning before any live run; retain the Sysmac Studio version, build output (0 errors and warning count), and a reduced-speed bench log with the shaft decoupled confirming M1 → M2 → M3 ramp order, early direction reversal blocked, reversal permitted only when all three axes report `InVelocity`, and `MC_Stop` halting all axes cleanly.
- [ ] Open the 3D Simulation and Nanotec/NX1P2 application samples in Sysmac Studio for manual review/build; the offline archive verifier reports malformed XML in one nested entry in each sample, so neither warning can be resolved by filename/version alone.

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
  - Record the wizard readout and a screenshot from the live NJ301/G5 over at least one full turn out-and-back; verify directional consistency against a technician-agreed tolerance and compare each axis/node with Sysmac Studio Unit Conversion Settings and EtherCAT `0x6091:01`/`0x6091:02`. Neon suggested `<2%` only as an example; agree on the tolerance before testing.

### Servo digital twin

- [ ] Deliver a validated, physics-informed digital twin for one configured servo axis, with a design that can later scale to multiple axes:
  - [x] Define first-version scope and acceptance: one deterministic, fixed-step, simulation-only motor/load plant using explicit axis parameters; expose physical position, speed, and torque, and model drive-control behavior only to the fidelity supported by verified data. Require explicit physical parameters, test torque/inertia response, load/friction equilibrium, configured torque/speed limits, repeatability, and time-step convergence. Do not use the twin for safety functions or live hardware writes, or claim G5 controller fidelity before calibration.
  - [x] Inventory repository evidence, sources, units, and gaps; distinguish saved project data from verified live hardware data.
    - [x] Record documented hardware: the `R88M-K20030H-BS2` is 200 W, 200 VAC, 3,000 r/min rated / 6,000 r/min maximum, 0.64 N·m rated / 1.91 N·m peak, 1.5 A rms rated, with a 20-bit incremental encoder; the `R88D-KN02H-ECT` is rated 200 W / 1.6 A rms continuous. Source: [hardware research](HARDWARE_RESEARCH.md).
    - [x] Distinguish physical encoder resolution from PLC scaling: `unit_scaler.py` defaults to 10,000 pulses/rev; [HMI_Interface.st](../sysmac_plc/HMI_Interface.st) has a separate 262,144 pulses/rev example; and the two local Omron project samples parsed by [smc2_reader.py](../src/smc2_reader.py) report `MC_Axis000` at 10,000 pulses/rev. These are different project configurations, not confirmed live settings; the [commissioning checklist](../sysmac_plc/Commissioning_Checklist.md) requires verifying the actual Sysmac axis conversion. The software's 3,000 RPM cap is not the motor's documented 6,000 RPM maximum.
    - [x] Parse the [baseline project](<../SMC2 samples/baseline for working Servocontrol.smc2>) and [three-servo project](<../SMC2 samples/ThreeServo_Sequential_CW_CCW_Demo_v2.smc2>): each reports one `MC_Axis000` configured in `mm`, with EtherCAT node 2. Saved drive parameters in these archives are project snapshots, not live readback.
    - [x] Record remaining unknowns: motor rotor inertia and electrical constants, verified G5 current/velocity-loop settings, and actual load inertia, friction, and coupling ratio. Calibration will need a technician-approved parameter readout and position/speed/torque measurements under the existing commissioning safety checks; none are available in the repository.
  - [x] Design the axis-scoped core separately from the HMI polling loop: accept motor-torque and signed external-load-torque inputs at a required fixed step, and evolve the shaft using `J_eq * alpha = torque - load - viscous_friction * speed`. Apply explicit configured torque/speed caps; leave G5 control loops, electrical dynamics, and gear/load parameter derivation outside the core until verified data is available.
  - [ ] Implement and validate the hardware-configured drive/motor/load model:
    - [x] Add the parameterized mechanics core in [servo_plant.py](../src/servo_plant.py) and focused tests in [test_servo_plant.py](../tests/test_servo_plant.py); this is a generic foundation, not a calibrated G5 twin.
    - [ ] Bind verified motor/load parameters and integrate the model with the simulator only after those parameters and command mapping are confirmed.
  - [ ] Calibrate and compare the model against safely collected single-axis measurements; document error and limitations before claiming fidelity.
  - [ ] Extend to multiple axes only after the single-axis acceptance criteria pass; add coupling or synchronization only when supported by the machine requirements.

## `.smc2` layout and simulation notes

When preparing a SoftHMI layout for a Sysmac project, use SoftHMI's `.smc2` import/reader and multi-axis configuration; do not assume the project has only one axis. Cross-check discovered axes against the archive's `MC_Axis*` globals and configure additional axes as needed. The recommended tag profile may still be generic, so verify published tags and custom application controls separately. See the [ST agent guide](SMC2_ST_AGENT_GUIDE.md).

- [ ] Document in `sysmac_plc/README.md` that `SoftHMI_ThreeServo_Sequence_Layout.json` uses simulation EtherCAT node placeholders (`1`, `2`, `3`); require matching the live Sysmac topology before connecting (sample projects map `MC_Axis000` to node 2).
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

- **A — Before routine energized motion:** Complete the calibration-dialog fixes/tests (A1), document simulation node placeholders, then verify the live EtherCAT topology, axis mapping, and scaling with servo torque disabled (A2). Complete read-only position calibration with the brake disengaged and load secured (A3) before relying on SoftHMI RPM/position scaling; A4 safety checks depend on A2 and on A3 when that scaling is used. Verify E-Stop/STO, watchdog, and travel/velocity limits before routine motion. The first energized single-axis jog is limited to `<= 60 RPM` by the [commissioning checklist](../sysmac_plc/Commissioning_Checklist.md). Use a technician-approved speed for three-servo commissioning; do not assume the single-axis jog limit is its acceptance limit.
- **B — Before hardware writes:** Permit a live EtherCAT SDO write only after A2 and A4, with an authorized engineer and a technician-approved benign parameter. WinUSB read-only comparison needs verified node mapping and torque disabled; it may proceed independently of A4/B1. Keep USB writes disabled until read-only verification and trace checks pass and a separate signed approval is recorded; USB write enablement is not a prerequisite for Ethernet/CIP HMI release.
- **C — Before production release:** Resolve the `main`/release-branch policy, verify build-script environment restoration, and pass clean default onefile builds and headless smoke tests. Complete the Native CIP soak after A4 and SDO mailbox verification (B1). Live deployment of the three-servo template additionally requires commissioning after A2, A4, and the soak; this does not automatically gate a general Ethernet/CIP HMI release. The servo digital twin is post-release, non-blocking R&D and must not be used for safety functions or live hardware writes.
- **Limits still requiring an owner and approval before their related tests:** directional-consistency tolerance for A3 (`<2%` remains illustrative only); calibration axis-drift threshold across native units; maximum CIP poll latency (define a metric such as p95 or maximum and keep it comfortably below the configured `1 s` watchdog); machine-specific travel-limit margin; reduced three-servo commissioning speed; and acceptable position/velocity/torque error bounds for digital-twin calibration. Record the approving technician, controls engineer, mechanical owner, or project owner as appropriate; do not infer these values from simulator results.

Commissioning procedures are in the [hardware checklist](../sysmac_plc/Commissioning_Checklist.md) and [WinUSB setup guide](WINUSB_SETUP.md).

## Completed work

### Build iteration speed

- [x] Improve PyInstaller development iteration speed without weakening clean release builds:
  - [x] Record clean build times for the full, Lite, and USB targets; separate PyInstaller time from setup and smoke-test time. Windows 11 / Python 3.12.10 / PyInstaller 6.22.3: full 84.4 s build + 20.1 s smoke (109.5 s total); Lite 87.5 s + 19.4 s (107.4 s total); USB 53.3 s + 13.8 s (70.7 s total). Dependency installation was skipped because the pinned build tools were already installed.
  - [x] Compare repeated no-clean USB builds: 48.9 s, 50.1 s, and 55.0 s versus 53.3 s clean; each repeated run re-analyzed modules (`excludes changed`), so no reliable PyInstaller speedup was demonstrated.
  - [x] Benchmark onedir separately in isolated paths. Matched local runs: full onefile 71.4 s build + 19.7 s smoke versus `-Dev` 58.5 s + 6.3 s; Lite 69.9 s + 16.4 s versus 55.6 s + 6.3 s; USB 45.2 s + 12.8 s versus 32.1 s + 4.1 s. The onedir bundles are larger (full 166.34 MB/388 files; Lite 158.42 MB/385 files; USB 115.76 MB/234 files).
  - [x] Verify full, Lite, and USB onedir builds with smoke tests; verify the default full, Lite, and USB onefile builds still pass and remain the release path.
  - [x] Add and document opt-in `-Dev` onedir builds; keep release packaging and CI on the default onefile mode.
