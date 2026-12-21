# Sysmac Studio `.smc2` Structured Text (ST) Agent Guide

This guide helps an agent safely adapt the repository's Structured Text examples to an existing Sysmac Studio project. It distinguishes editable ST source files from `.smc2` archives and documents where automated tooling stops.

## What is and is not automated

An `.smc2` file is a Sysmac Studio project archive, not a standalone ST source file. The repository's `.st` files are code examples for creating or updating POUs in Sysmac Studio; they are not complete `.smc2` projects.

`tools/smc2_tool.py` currently:

- Catalogs version/edit-numbered `.smc2` sample families and identifies the highest suffix as a latest-candidate preference.
- Inspects, audits, verifies, publishes, and synchronizes `.smc2` variable tables.
- Generates and replaces a pure-Ladder section using `build-ladder`.
- Does **not** create or edit an ST POU body, create task assignments, compile an ST project, or prove that an ST example builds in Sysmac Studio.

Therefore:

1. Make ST logic changes in the `.st` source file and update its directly related variable tables or documentation.
2. Do not claim that a changed `.st` file is integrated into an `.smc2` project.
3. If the requested deliverable is an integrated project, use Sysmac Studio to create/update the POU, add variables, assign it to the correct task, and build it. Preserve an untouched copy of the input project.
4. Do not have ST and LD both command the same motion FB instance or write the same output tag. Choose one execution owner for each behavior.

For archive-level Ladder generation, see the [LD generation specification](SMC2_LADDER_SPEC.md).

## Repository reference map

| Resource | Intended use |
|---|---|
| [`sysmac_plc/HMI_Interface.st`](../sysmac_plc/HMI_Interface.st) | Single-axis `HMI_Interface` ST program example for `MC_Axis000`; includes control, telemetry, watchdog, travel clamping, and optional CoE SDO sections. |
| [`sysmac_plc/HMI_Interface_Internals.tsv`](../sysmac_plc/HMI_Interface_Internals.tsv) | Local variables, FB instances, helper state, and constants used by `HMI_Interface.st`. |
| [`sysmac_plc/HMI_Interface_Externals.tsv`](../sysmac_plc/HMI_Interface_Externals.tsv) | External/global references used by `HMI_Interface.st`; compare names and types with the project's Global Variables. |
| [`sysmac_plc/GlobalVariables_Sysmac.tsv`](../sysmac_plc/GlobalVariables_Sysmac.tsv) | Standard single-axis SoftHMI globals. |
| [`sysmac_plc/SDO_Mailbox_GlobalVariables.tsv`](../sysmac_plc/SDO_Mailbox_GlobalVariables.tsv) | Optional SoftHMI CoE SDO mailbox tags. |
| [`sysmac_plc/FB_HMI_Axis.st`](../sysmac_plc/FB_HMI_Axis.st) | Reusable axis-control FB with explicit `VAR_INPUT`, `VAR_OUTPUT`, `VAR_IN_OUT`, and local FB state. |
| [`sysmac_plc/HMI_MultiAxis_3Axes_Example.st`](../sysmac_plc/HMI_MultiAxis_3Axes_Example.st) | Program example that instantiates the axis FB for `MC_Axis000..002` and maps axis-specific tags. |
| [`sysmac_plc/README.md`](../sysmac_plc/README.md) | Index of Sysmac examples, Ladder guides, and tag tables. |
| [`sysmac_plc/Commissioning_Checklist.md`](../sysmac_plc/Commissioning_Checklist.md) | Separate bench and safety pre-flight checklist. |

Use the files together: changing the ST interface often requires synchronized changes to the Global Variables, local/external tables, HMI tag mapping, and tests or examples.

## Additional motion reference projects

The following `.smc2` archives are useful only as motion-control design references. They demonstrate other Omron PLC, axis, drive, model, or mechanism configurations and must not be treated as source-compatible programs or as hardware-commissioning evidence:

| Archive | Reusable idea | Do not reuse directly |
|---|---|---|
| [`Simumatik_Introduction_to_Motion_Control.smc2`](../SMC2%20samples/Simumatik_Introduction_to_Motion_Control.smc2) | State-machine sequencing for power, stop/reset, homing, jog, and zero-position moves. | Its axis declarations, machine values, controller model, and `MC_MoveZeroPosition` implementation. |
| [`Application Note - Nanotec - OMRON NX1P2 - Example Project - MC Function Blocks_V1.1.0.smc2`](../SMC2%20samples/Application%20Note%20-%20Nanotec%20-%20OMRON%20NX1P2%20-%20Example%20Project%20-%20MC%20Function%20Blocks_V1.1.0.smc2) | Servo-enable interlock and sequenced relative moves. | Its NX1P2/Nanotec configuration, axis scaling, and `Distance1/2` and velocity parameters. |
| [`3DSimulationSample_10_High-accuracy_X-Y_table_V1_00.smc2`](../SMC2%20samples/3DSimulationSample_10_High-accuracy_X-Y_table_V1_00.smc2) | Independent X/Y servo, homing, jog, and absolute-position command ownership. | Its `MC_AxisX/Y` names, sample coordinates, task, and 3D-model configuration. |
| [`3DSimulationSample_17_X-Y-Z-Theta_inspection_mechanism_V1_00.smc2`](../SMC2%20samples/3DSimulationSample_17_X-Y-Z-Theta_inspection_mechanism_V1_00.smc2) | Persistent per-axis instances for X, Y, Z, and rotary commands; a logical basis for 4-axis HMI tag expansion. | Its `MC_AxisX/Y/Z/R` names, rotary settings, tool-center-point data, and 3D mechanism. |
| [`3DSimulationSample_26_Cylinder_linear_motion_mechanism_V1_00.smc2`](../SMC2%20samples/3DSimulationSample_26_Cylinder_linear_motion_mechanism_V1_00.smc2) | Manual/automatic command ownership, latched demo state, timed retract delay, and manual override priority. | Its solenoid outputs, 1-second delay, simulation inputs, and sample PLC tags. |

Extracted patterns that already exist in the repository should be implemented through [FB_HMI_Axis.st](../sysmac_plc/FB_HMI_Axis.st), [HMI_Interface.st](../sysmac_plc/HMI_Interface.st), or [HMI_MultiAxis_3Axes_Example.st](../sysmac_plc/HMI_MultiAxis_3Axes_Example.st), not copied from the reference archives. Preserve rising-edge one-shot commands, mutually exclusive jog directions, controlled stop behavior, watchdog/E-Stop interlocks, travel limits, and a single cyclic owner per axis. A 4-axis or sequenced application requires a checked HMI tag map and `MC_Axis000..003` mapping; do not infer the axis order or engineering units from 3D-simulation metadata.

The complete [`SMC2 samples/Omron samples/`](../SMC2%20samples/Omron%20samples/) folder contains additional 3D-simulation mechanisms and third-party actuator/gripper samples. No 3D data, CAD geometry, 3D models, shape scripts, or 3D-simulation project assets from these samples will be used in SoftHMI or copied into a control project. Treat every 3D-simulation project in that folder as excluded reference material only: do not download/use its 3D assets, adapt, or energize it as a physical-device program. These projects generally omit error processing, so an error requires troubleshooting/reset behavior in Sysmac Studio (`Tools` -> `Troubleshooting` -> `Reset All`) rather than inference from the sample PLC logic. CAD-data copyright belongs to MISUMI Corporation or the respective manufacturers; MISUMI does not guarantee the quality, accuracy, functionality, safety, or reliability of the combinations shown, and MISUMI parts may require purchasing separately.

### English-manual planning extracts

The English manuals paired with these projects describe useful control interfaces independent of their 3D assets. Japanese duplicates should not be used when an English manual is available.

| Planning profile | Mechanisms in the English manuals | Interface concepts to carry forward |
|---|---|---|
| Single/linear/rotary axis | 01, 03, 04, 07 | Servo ready/enable, rising-triggered home, mutual-direction jog, demo/sequence start, stop, and actual-axis status. |
| X-Y | 09, 10, 11, 13 | One persistent command/status instance per axis; independent jog/position commands; coordinated sequence entry/exit. |
| X-Y-Z | 14, 15 | X/Y/Z per-axis commands plus station sequence; verify whether Z is linear or a mechanism-specific axis before adding presets. |
| X-Y-Z-R/Theta | 16, 17 | One persistent command/status instance for X/Y/Z/rotary axes; distinguish linear and rotary direction/unit semantics. |
| X-Y-R/Theta | 19, 20, 21 | Separate linear and rotary jog/position commands, with explicit rotary mode/direction and target units. |
| Cylinder/gripper: single level command | 22, 23, 26, 27, 28 | TRUE/forward/close and FALSE/backward/open semantics, manual override owner, and retract/home behavior. |
| Cylinder/gripper: opposed commands | 24, 29, 30 | Separate push/open and pull/close commands with mutual-exclusion and both-active rejection. |
| Electric-actuator presets | CKD ECV-22-40200-RP8XNNNN | Rising-triggered home/middle/end/stop controls; target assignment and a separate start/execute command. |

Useful planning requirements derived from the manuals:

- Keep ready/power, home, jog, stop, preset/move, and demonstration/sequence commands as separate functions and preserve a single cyclic owner for each axis or actuator.
- Treat manual and automatic/demo commands as competing sources; define station/manual priority, sequence hold/release, and override behavior rather than ORing commands without ownership.
- Jog signals are held commands and should require mutually exclusive directions. Home/preset/sequence starts should normally use rising-edge or explicit execute semantics.
- CKD-style preset moves require target, execute/start, active/busy, done, and stop inputs/outputs to be modeled separately; a target value alone must not start motion.
- Multi-axis work needs axis-prefix/tag expansion and explicit mapping to the configured `MC_Axis*` variables. Do not infer axis order, unit conversion, linear/rotary mode, physical direction, or mechanical coordinates from the 3D samples.
- Cylinder/gripper controls need command interlocks, feedback mismatch/timeout handling, and stop-safe state. Opposed push/pull or open/close commands must not both be allowed.
- Manual/demo sequences should have their own state and completion/error feedback. The samples do not provide adequate error processing or physical safety validation.
- Use the English PDFs for function/interface planning only. If there is no matching English PDF, do not infer behavior from a Japanese duplicate or archive 3D assets.

## Requirements to establish before changing motion logic

Do not infer these machine-specific values from an example project. Find them in the project configuration or ask the user:

- Sysmac Studio and controller version; target CPU and motion-control configuration.
- Which POU and task execute the logic, task period, and whether an existing program already owns the axis.
- Axis variable names and types; encoder/electronic-gear scaling in pulses per revolution; linear/rotary mode; positive and negative physical directions.
- Use SoftHMI's `.smc2` import/reader and multi-axis configuration when preparing the HMI. Cross-check detected axes against the archive's `MC_Axis*` globals and configure additional axes when needed; do not assume the reader's recommended tag profile covers project-specific tags.
- Motor/drive limits, configured velocity/acceleration/deceleration limits, software travel limits, and homing method.
- Required command behavior: momentary vs latched, edge-triggering, sequence/interlocks, reversal behavior, and normal-stop behavior.
- SoftHMI tag profile, data types, publication requirements, and whether the HMI will write the command globals.
- Which safety functions are physically hardwired and independent of standard PLC motion logic.

If requirements are incomplete, keep the example's existing behavior rather than inventing machine limits. Flag unresolved values and prevent hardware-use claims.

## ST adaptation workflow

1. **Inspect the project and source files.** Use `smc2_tool.py info` and `list` on the baseline archive; read the target `.st` file and its related TSVs. Identify the existing POU, task, axis globals, FB instances, and any Ladder rung that could duplicate the requested logic.
2. **Choose the POU boundary.** Use a Program POU for a complete cyclic application, or a Function Block when logic must be reusable per axis. The multi-axis example demonstrates the latter pattern. Keep global HMI tags in the Global Variables table; use local variables for FB instances and internal state.
3. **Keep the interface synchronized.** For every referenced name, confirm exact spelling, data type, scope, and direction. Add HMI-visible tags as globals with the project's intended network publication setting. Add FB instances and scratch variables to `VAR`; add global references to the POU's external declarations where required by that project format.
4. **Preserve cyclic FB state.** Declare each motion FB and edge detector as an instance with persistent POU/FB state, then call it in the appropriate cyclic execution path. Do not replace an FB instance on each scan or call the same instance from multiple POUs.
5. **Define command semantics.** Treat held jog signals as level-sensitive commands with mutually exclusive directions. Use rising-edge detection for one-shot Home/Move commands where appropriate. Ensure Stop, watchdog, drive fault, and E-Stop conditions inhibit motion commands as intended; document the behavior rather than relying on tag names.
6. **Keep telemetry current.** Assign status and actual-value globals each scan from the configured axis members and FB outputs. Do not let a PLC assignment overwrite a command tag that the HMI is expected to own.
7. **Check types and library pins.** Verify named FB parameters, pin types, enumerations, axis-member names, and library availability against the target Sysmac version and the configured axis. Do not assume syntax accepted by another IEC 61131-3 vendor is valid in Sysmac.
8. **Review limits and units.** Motion FB values use the axis's configured engineering units. If using pulses:

   ```text
   velocity (pulses/s) = RPM × pulses_per_revolution ÷ 60
   acceleration (pulses/s²) = velocity change (pulses/s) ÷ ramp time (s)
   ```

   These conversions do not validate axis scaling, motor/drive ratings, or mechanical limits. Use project configuration and manufacturer limits.
9. **Validate in Sysmac Studio.** Add/update declarations and task assignment, run `Build Controller (F7)`, inspect warnings and errors, and test in simulation where available. Offline text inspection is not a substitute for a Sysmac build.
10. **Review the result.** Compare against the original project, ensure only intended POUs/tables changed, check that there is one owner per axis command and HMI tag, and report which checks were actually run.

## Existing example behavior and cautions

- `HMI_Interface.st` contains single-axis servo power, reset, controlled stop, home, jog, relative/absolute moves, telemetry, a heartbeat watchdog, and a software travel clamp. Its header calls out hardware-unverified logic; treat it as a reference, not a validated machine program.
- `FB_HMI_Axis.st` packages similar behavior for reuse. `HMI_MultiAxis_3Axes_Example.st` shows three instances with separate axis command/status tags and shared station-level logic. Confirm the associated multi-axis tag table is generated for the intended profile and axis count.
- The optional SDO reader/writer section requires its declarations and mailbox globals. The writer can change drive parameters; do not enable or exercise it as part of routine documentation or offline validation.
- `HMI_Sts_EStop` is only a status/interlock input in ordinary PLC logic. It is not a safety-rated stop. Keep physical E-Stop/STO and other required safety functions independent.
- A watchdog, software travel clamp, MC_Stop, PLC compile, or offline audit does not replace risk assessment, guarding, commissioning, or safety-rated hardware.

## Useful offline commands

Run from the repository root in PowerShell:

```powershell
.venv\Scripts\python.exe tools\smc2_tool.py catalog "SMC2 samples" --latest-only --verify
.venv\Scripts\python.exe tools\smc2_tool.py catalog "SMC2 samples" --latest-only --audit
.venv\Scripts\python.exe tools\smc2_tool.py info "path\to\baseline.smc2"
.venv\Scripts\python.exe tools\smc2_tool.py list "path\to\baseline.smc2" --scope global
.venv\Scripts\python.exe tools\smc2_tool.py list "path\to\baseline.smc2" --scope local
.venv\Scripts\python.exe tools\smc2_tool.py audit "path\to\baseline.smc2"
.venv\Scripts\python.exe tools\smc2_tool.py gen-multiaxis --axes 3 -o "sysmac_plc\MultiAxis_3Axes_GlobalVariables.tsv"
```

`sync` can prepare variable tables in a **new output archive**, but it does not edit ST or Ladder bodies:

```powershell
.venv\Scripts\python.exe tools\smc2_tool.py sync "path\to\baseline.smc2" `
  --tsv "sysmac_plc\GlobalVariables_Sysmac.tsv" -o "path\to\variables_prepared.smc2"
.venv\Scripts\python.exe tools\smc2_tool.py verify "path\to\baseline.smc2" "path\to\variables_prepared.smc2"
```

`build-ladder` replaces Ladder content and is documented separately; it does not turn an `.st` source file into an ST POU. The tool requires `-o` for archive edits and leaves the input archive unchanged.

## Completion report template

When an agent changes ST, report:

- Files changed and the target POU/task/axis assumptions.
- Global/local/external variable changes and HMI publication implications.
- Motion semantics changed and any unresolved scaling or safety assumptions.
- Static checks, tests, and whether Sysmac `F7` was actually run.
- Whether the result is source-only or integrated into a build-verified `.smc2` project.
