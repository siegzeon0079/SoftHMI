# SoftHMI TODO

Current work only. Completed phase details and original planning notes are preserved in the [full historical roadmap](TODO-full-history.md). User-facing release history is in the [changelog](../CHANGELOG.md).

## Current software work

### Phase 20 — Pure-ladder `.smc2` generator

- [x] Add the `3servo-sequence` generator template: sequential 10-second acceleration to 3000 RPM, simultaneous direction reversal only at full speed, controlled stop, and automatic power re-enable on Start.
- [x] Open `SMC2 samples/ThreeServo_Sequential_CW_CCW_Demo_v2.smc2` in Sysmac Studio and confirm it compiles (user-verified; Sysmac version and warning count not reported).
- [ ] Review motor scaling/direction and perform controlled commissioning before any live run.

See the [ladder generator specification](SMC2_LADDER_SPEC.md).

## `.smc2`-Aware SoftHMI Layout Guidance

When preparing a SoftHMI layout for a Sysmac project, use SoftHMI's `.smc2` import/reader and multi-axis configuration; do not assume the project has only one axis. Cross-check discovered axes against the archive's `MC_Axis*` globals and configure additional axes as needed. The recommended tag profile may still be generic, so verify published tags and custom application controls separately. See the [ST agent guide](SMC2_ST_AGENT_GUIDE.md).

- [x] Add a three-servo sequence simulation model for the generated project; keep continuous rotation independent of the generic linear-axis travel limit.
- [x] Confirm the reported `0x5430` screenshot was from simulation and prevent the sequence model from triggering that generic linear-axis limit; ordinary linear simulation retains its limit.

## Hardware verification gates

- [ ] Verify physical E-Stop/STO feedback, PLC watchdog trip behavior, and configured travel/velocity limits on the NJ301.
- [ ] Confirm unique EtherCAT node addresses, axis-to-drive mapping, exact pulses-per-revolution values, and axis scaling.
- [ ] Complete a 5-minute Native CIP soak during jog/move/SDO activity, including disconnect and reconnect after an Ethernet cable pull.
- [ ] Verify live G5 SDO writes and `1010:01` EEPROM save on the NJ301 and Accurax G5.
- [ ] Verify read-only G5 USB access over WinUSB; compare the dump against `.smc2` and EtherCAT SDO values.
- [ ] Keep USB hardware writes disabled (`allow_hardware_writes=False`) until the required live read-only verification and trace checks pass.

Commissioning procedures are in the [hardware checklist](../sysmac_plc/Commissioning_Checklist.md) and [WinUSB setup guide](WINUSB_SETUP.md).

## Release policy

Do not claim production hardware readiness until the physical safety and commissioning gates above have documented results. Keep simulated/loopback verification distinct from hardware verification.

Keep motion-control and simulation work on a non-release feature branch until the hardware verification gates pass; do not merge it to a release branch based on simulator results alone.

**Target System:** Omron NJ301-1100 (Sysmac Studio v1.30) + Accurax G5 EtherCAT Servo Drive (`R88D-KN02H-ECT`) + `R88M-K20030H-BS2` Motor  
**Protocol:** EtherNet/IP CIP Symbolic Tag Read/Write (zero-dependency `NativeCipTransport` `0x0A` batch default, or optional `aphyt` via `requirements-aphyt.txt`) + optional read-only FINS/UDP (`9600/UDP`) & USB Direct diagnostics  
**HMI Stack:** PySide6 + Qt Designer (`main_window.ui`) + PyQtGraph + QThread (100 ms poll)  
**HMI-First Focus:** SoftHMI is primarily a desktop HMI application that connects to any Omron NJ301-1100 exposing published global CIP variables (`Publish Only`). PLC-side ladder/ST additions are kept minimal and optional depending on which bench functions you drive from the HMI.  
**Background Tests & Tasks Rule:** Always set a reasonable timer/timeout (`NotificationTimeoutSeconds`, e.g., `120`–`180` s for full `pytest` runs, `60` s for targeted test files or builds) when launching background tests or long-running tasks. If a test runner prints its final summary (`passed`/`skipped`) and stalls on teardown, inspect its task log and terminate the hung process rather than waiting indefinitely.  
**Task Decomposition & Model Selection Rule:** Break substantial work into small, independently verifiable subtasks when that improves clarity or parallelism; keep tightly coupled work together and avoid unnecessary decomposition. Select models based on the task and the models actually available: use specialist or higher-capability models for architecture, difficult debugging, and safety-critical work, and suitable lighter models for bounded implementation and tests. If a preferred model is unavailable, use the best available alternative and adjust scope or review accordingly. Do not require specific model names in task assignments unless their availability has been confirmed.