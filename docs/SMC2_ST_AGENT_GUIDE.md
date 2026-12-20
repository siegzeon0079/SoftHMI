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
