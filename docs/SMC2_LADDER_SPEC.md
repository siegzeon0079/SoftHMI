# Sysmac Studio `.smc2` Pure-Ladder (LD-Only) Generation Specification

**Status:** Reference projects/schema behavior verified on Sysmac Studio v1.30–v1.60. Generated Wave 1 outputs passed Sysmac Studio `F7` with **`0 Errors`** on 2026-12-21: `SoftHMI_3Wire_Servo_F7_Test.smc2` (`74` warnings: 55 concurrency + 19 unused-scratchpad-output advisories) and `SoftHMI_3Servo_Seq_F7_Test.smc2` (`77` warnings: standard `Publish Only` concurrency advisories). Other newly generated outputs still require their own `F7` build.
**Target Hardware:** Omron NJ301-1100 (`v1.09` / `1.9.0`, `192.168.250.1`) + Accurax G5 EtherCAT (`R88D-KN02H-ECT` / `R88M-K20030H-BS2`)  
**SoftHMI Compatibility:** 48 / 48 `Standard (HMI_*)` tag profile match + 5 3-wire tags (`53` `Publish Only` globals, zero ST POUs)  
**Intended Target:** `tools/smc2_tool.py` (`build-ladder` subcommand, Phase 20 / offline `.smc2` tooling — full CLI & capability reference in [`SMC2_TOOL.md`](SMC2_TOOL.md))

---

## 0. AI Tool Generation Playbook (Quick-Start Rules)

Use this checklist whenever an AI tool generates or patches a pure-Ladder `.smc2` project:

1. **Always clone a known-good v1.30 `.smc2` baseline** (e.g., `pruebaplc.smc2`). **Never** attempt to synthesize `SysmacStudio.stsdb4`, `.manifest`, `.NxDst`, or `.o` files from scratch — preserve all non-edited ZIP entries verbatim.
2. **Identify the 4 editable XML entries** (inspect via `tools/smc2_tool.py info <base.smc2>`):
   - **Global Variables (`VAR_GLOBAL`):** `<VariableGroup Name="VAR_GLOBAL" ...>` (e.g., `d5e0dd86-*.xml`). Set `NetworkPublication="PublicationOnly"` for SoftHMI-visible tags.
   - **POU Local & External Variables (`VAR` + `VAR_EXTERNAL`):** e.g., `d926a489-*.xml`. Every FB instance (`MC_Power`, `MC_Home`, etc.) goes in `VAR`; every user `VAR_GLOBAL` referenced in Ladder **must** be mirrored in `VAR_EXTERNAL` with `Group="VAR_EXTERNAL"`, `NetworkPublication="NoPublication"`, and a fresh UUID. **Never** add system `_EC_*` tags (like `_EC_PDActive`) to `VAR_EXTERNAL`.
   - **Ladder Section (`<LadderDiagram>`):** e.g., `69c73353-*.xml` (or the `<LadderDiagram` XML entry in the baseline).
   - **Companion Section Metadata:** e.g., `233c06d3-*.xml`. Set `<SectionUsingMCOrMcr>false</SectionUsingMCOrMcr>` if `MC`/`MCR` instructions are removed.
3. **Follow the 5 mandatory v1.30 XML invariants:**
   - UTF-8 with BOM (`utf-8-sig`) on `<LadderDiagram>` XML.
   - First empty comment is `<Comment z:Id="3" />`; all other empty comments are `<Comment z:Ref="3" i:nil="true" />`.
   - Rung `<Elements z:Size="...">` = `N_elements + N_edges` (not just element count!).
   - `<ReduceSizeFormat />` edges are serialized once on the earlier element (`Source`/`Target` -> later element `<Id>`) and as `<ConnectionPoint i:nil="true"><Id>earlier_id</Id></ConnectionPoint>` stubs on the later element.
   - `<ConsecutiveLastId>` is strictly greater than the highest sequential element/rung GUID.
4. **Parallel Branching Status (Important — Further Testing Pending):**
   - **Settled & Verified (0 Errors):** Pure-series rungs + native Set (`<Set>true</Set>`) / Reset (`<Reset>true</Reset>`) coils, and native rising-edge contacts (`<PositiveTransitionSensing>true</PositiveTransitionSensing>`). **Default to this pattern** for all generated v1.30 projects.
   - **In Progress (Needs More Parallel Testing):** Multi-branch parallel OR junctions (`<DiagramElement i:type="Connection">` in v1.30 XML, or `CLs` + `VLs` in v1.40+ NDJSON) show promising early findings, but additional Sysmac Studio cross-version testing is still pending before treating parallel branch synthesis as settled.
5. **Validate before returning:** Run `tools/smc2_tool.py info <out.smc2>` and `tools/smc2_tool.py audit <out.smc2>` (and `read_smc2()` in `src/smc2_reader.py`) to confirm valid ZIP/XML, zero duplicate/shadowed globals, and expected published tag counts.
6. **Keep the input immutable:** All archive-writing commands require `-o <new-file>`; never overwrite the only baseline. Review the generated archive against the baseline and state clearly whether Sysmac Studio `F7` was run.
7. **Separate source ST from archived Ladder:** `.st` files in `sysmac_plc` are reference source; `build-ladder` only replaces Ladder sections (use `export-st` / `sync-st` for existing ST POU bodies — see [`SMC2_TOOL.md`](SMC2_TOOL.md) and the [ST agent guide](SMC2_ST_AGENT_GUIDE.md)).

### Agent-friendly generation and verification

From the repository root, inspect the baseline before selecting a template:

```powershell
.venv\Scripts\python.exe tools\smc2_tool.py catalog "SMC2 samples" --latest-only --verify
.venv\Scripts\python.exe tools\smc2_tool.py catalog "SMC2 samples" --latest-only --audit
.venv\Scripts\python.exe tools\smc2_tool.py info "path\to\baseline.smc2"
.venv\Scripts\python.exe tools\smc2_tool.py list "path\to\baseline.smc2" --scope global
.venv\Scripts\python.exe tools\smc2_tool.py list "path\to\baseline.smc2" --scope local
```

`build-ladder` supports `3wire`, `servo`, `3wire-servo`, and `3servo-sequence`. For example:

```powershell
.venv\Scripts\python.exe tools\smc2_tool.py build-ladder `
  "SMC2 samples\Omron_3Servo_SeqStart_CW_CCW_LD_v5.smc2" `
  --template 3servo-sequence --max-rpm 3000 --pulses-per-rev 1048576 `
  --ramp-seconds 10 --backend xml `
  -o "SMC2 samples\ThreeServo_Sequential_CW_CCW_Demo.smc2"
.venv\Scripts\python.exe tools\smc2_tool.py info "SMC2 samples\ThreeServo_Sequential_CW_CCW_Demo.smc2"
.venv\Scripts\python.exe tools\smc2_tool.py audit "SMC2 samples\ThreeServo_Sequential_CW_CCW_Demo.smc2"
.venv\Scripts\python.exe tools\smc2_tool.py verify `
  "SMC2 samples\Omron_3Servo_SeqStart_CW_CCW_LD_v5.smc2" `
  "SMC2 samples\ThreeServo_Sequential_CW_CCW_Demo.smc2"
```

Use a unique output path. `--force` overwrites that output; omit it unless replacement is intentional. `--dry-run` previews supported changes without writing an archive. The CLI's `info`, `audit`, and `verify` results establish offline archive/table checks only; they do not compile or simulate the controller. Run the focused Python tests if generator code changed, then open the output in the target Sysmac Studio and perform `F7` before describing it as build-verified.

The `3servo-sequence` template requires an XML `VAR_GLOBAL` table with `MC_Axis000`, `MC_Axis001`, and `MC_Axis002`, each typed `_sAXIS_REF`. It synchronizes its HMI globals and local/external variable declarations and replaces the Ladder section in the output archive. It is not a generic sequence editor; adapt or add logic only after checking generated rung order, axis scaling, direction, command behavior, and stop semantics.

### Motion reference-project concepts

The following mechanism samples are visual or cross-controller references, not Ladder baselines for the NJ301/G5 project:

- `Simumatik_Introduction_to_Motion_Control.smc2`: power, reset/stop, homing, jog, and state-machine sequencing concepts.
- `Application Note - Nanotec - OMRON NX1P2 - Example Project - MC Function Blocks_V1.1.0.smc2`: servo enable and sequenced relative-move concepts.
- `3DSimulationSample_10_High-accuracy_X-Y_table_V1_00.smc2`: independent X/Y axis command ownership.
- `3DSimulationSample_17_X-Y-Z-Theta_inspection_mechanism_V1_00.smc2`: separate X/Y/Z/Theta motion ownership and sequenced station behavior.
- `3DSimulationSample_26_Cylinder_linear_motion_mechanism_V1_00.smc2`: manual/automatic priority, latched demo state, and timed retract concepts.

Do not import their axis names, pulse values, task settings, solenoid tags, mechanism coordinates, or 3D model variables into a generated NJ301 Ladder project. Generate reusable behavior only after confirming the target `MC_Axis*` references, scaling, engineering units, travel limits, stop semantics, HMI tag publication, and Sysmac Studio version. The repository's FB/ST and verified Ladder patterns are the implementation references; these archives are conceptual sources only.

The additional Omron 3D-simulation collection is governed by the canonical [Omron 3D-simulation reference boundary](SMC2_ST_AGENT_GUIDE.md#omron-3d-simulation-reference-boundary): no 3D/CAD/shape/simulation project assets may be used or copied, and the projects are not physical-device references.

#### English-manual Ladder planning profiles

The included English manuals describe interfaces that can inform offline Ladder planning without importing 3D/CAD assets:

| Profile | Example projects | Ladder/ST planning notes |
|---|---|---|
| Axis-ready/home/jog/demo | 01, 03, 04, 07, and multi-axis mechanisms | Separate ready/enable, rising-edge home, held mutually exclusive jog, demo/sequence, stop, and status. |
| X-Y / X-Y-Z / X-Y-Z-R | 09, 10, 11, 13, 14, 15, 16, 17, 19, 20, 21 | One persistent motion FB/axis or clearly owned rung set per axis; separate linear/rotary semantics and axis-specific tags. |
| Level-controlled actuator | 22, 23, 26, 27, 28 | One manual level command can represent close/forward or open/backward; define retract/default and output-owner behavior. |
| Opposed actuator commands | 24, 29, 30 | Separate commands with mutual exclusion and both-active rejection rather than ORing outputs. |
| Preset actuator | CKD ECV-22-40200-RP8XNNNN | Rising-triggered home/middle/end/stop; set target and execute separately, and publish busy/done/error/stop feedback. |

Planning-only requirements for any generated Ladder:

1. Use explicit command sources and one owner for each motion or actuator output.
2. Keep motion enable/power, stop, reset/home, jog, preset/move, and sequence start as distinct behaviors.
3. Apply stop/fault/watchdog/E-Stop dominance; do not use manual/demo commands to bypass it.
4. For opposed actuators, reject or suppress both-active commands and add feedback mismatch/timeout handling for physical implementations.
5. For preset moves, model target assignment and execute/start separately and expose active/busy/done/stopped/error states.
6. Do not copy sample `MC_AxisX/Y/Z/R`, target positions, velocities, task timing, solenoid tags, or 3D variables.
7. Confirm target `MC_Axis*`, scaling, engineering units, direction, travel limits, feedback devices, and task ownership before generating an archive.
8. Treat manuals as interface references, not hardware safety or error-processing specifications. Japanese duplicates are not needed where English manuals are present.

The 3D-simulation projects generally omit error processing. Any Reset All procedure described for the samples is not an application recovery design.

---

## 1. Executive Summary

Sysmac Studio projects (`.smc2` archives) can be patched offline while preserving the original project structure. The verified reference projects demonstrate pure Ladder (LD-only, zero Structured Text POUs) across Sysmac Studio v1.30 through v1.60. Offline generation validates archive structure and selected invariants; only building the exact output in the target Sysmac Studio version establishes whether that project compiles and links.

Two distinct `.smc2` Ladder/Variable encodings exist across Sysmac Studio versions:

| Sysmac Studio Version | Variable Table Format | Ladder Section Format | Notes |
|---|---|---|---|
| **v1.30** (e.g. `pruebaplc.smc2`) | XML `<data><VariableGroup>` | XML `<LadderDiagram>` (`DataContractSerializer` + `<ReduceSizeFormat />`) | Opens natively in v1.30 and auto-upgrades cleanly in v1.40–v1.60. Recommended baseline for maximum compatibility. |
| **v1.40 – v1.60** (e.g. `3DSimulationSample_*`) | `[SLWD version=1.0]` tab-separated text (`_EN=Variables`, `+GN=VAR_GLOBAL`) | NDJSON (one JSON object per rung: `CLs`, `CMT`, `LRI`, `RRI`, `VLs`) | Explicit `(X, Y)` grid coordinates + `VLs` vertical branch wires. Use only when targeting v1.40+ archives directly. |

---

## 2. Verified v1.30 XML `<LadderDiagram>` Schema Rules

All rules below were reverse-engineered from `pruebaplc.smc2` and `parallel sample.smc2` and validated against live Sysmac Studio `F7` builds (`SoftHMI_3Wire_Ladder_POC_v3.smc2` and `SoftHMI_3Wire_Servo_Ladder_v4.smc2`).

### 2.1 Root Envelope & Encoding
- **Encoding:** UTF-8 with BOM (`\ufeff<?xml version="1.0" encoding="utf-8"?>`).
- **Root element:**
  ```xml
  <LadderDiagram xmlns:i="http://www.w3.org/2001/XMLSchema-instance"
                 xmlns:z="http://schemas.microsoft.com/2003/10/Serialization/">
    <ConsecutiveLastId>4cf346b7-0d54-4783-8f41-8d830000XXXX</ConsecutiveLastId>
    <Elements z:Size="N">...</Elements>
    <ReduceSizeFormat />
  </LadderDiagram>
  ```
- **Sequential GUIDs:** Every `Rung` and `DiagramElement` uses a unique sequential GUID (`4cf346b7-0d54-4783-8f41-8d830000XXXX`); `<ConsecutiveLastId>` must be strictly greater than the highest GUID used in the diagram.
- **String interning (`z:Id="3"`):** The first empty `<Comment />` in XML document order must declare `<Comment z:Id="3" />`. Every subsequent empty comment in the file references `<Comment z:Ref="3" i:nil="true" />`. Never place non-empty text inside `<Comment z:Id="3">`, or every `z:Ref="3"` element will inherit that text.

### 2.2 `<Elements z:Size="...">` Formula (Critical)
Inside each `<DiagramElement i:type="Rung">`, the `z:Size` attribute on `<Elements>` is **not** the number of child `<DiagramElement>` nodes—it equals:

```text
z:Size = N_elements + N_edges
```

where `N_elements` is the count of `<DiagramElement>` children inside the rung (contacts, coils, variable elements, FB/FN blocks, `LeftPowerRail`, `RightPowerRail`) and `N_edges` is the count of non-nil `<ConnectionPointEdge>` connections in that rung.

### 2.3 `<ReduceSizeFormat />` Connection Rules
- Every edge between element A (earlier in XML order) and element B (later in XML order) is serialized once in full on A (with `<Source>` or `<Target>` naming B's `<Id>`), and as a back-reference stub `<ConnectionPoint i:nil="true"><Id>A_id</Id></ConnectionPoint>` on B.
- `LeftPowerRail` and `RightPowerRail` are placed at the end of each rung's `<Elements>` list, so their `<ConnectionPoints>` are always stubs (`i:nil="true"`).
- **Element order inside a `FunctionBlockElement` rung:**
  1. Series input `Contact` chain (last contact targets FB's input `PowerPin`, e.g. `Enable` / `Execute` / `PositiveEnable`)
  2. Output `Coil` (sourced from FB's output `PowerPin`, e.g. `Status` / `Done` / `Busy`; outputs to `RightPowerRail`)
  3. Input `VariableElement`s (all non-`PowerPin` inputs, in exact pin order)
  4. Output `VariableElement`s (all non-`PowerPin` outputs, in exact pin order)
  5. `FunctionBlockElement` (all `ConnectionPoints` are stubs in exact pin order: inputs first, then outputs)
  6. `LeftPowerRail` → stub to first `Contact`
  7. `RightPowerRail` → stub to output `Coil`
- **Element order inside a `FunctionElement` rung (e.g. `MOVE`):**
  1. Input `Contact` (e.g. `P_On`, targets `EN` `PowerPin`)
  2. Input `VariableElement` (targets `In`)
  3. Output `VariableElement` (sourced from `Out`)
  4. `FunctionElement` (`CP0` = stub `EN`, `CP1` = stub `In`, `CP2` = full `ENO` `FunctionConnectionPoint` targeting `RightPowerRail`, `CP3` = stub `Out`)
  5. `LeftPowerRail` → stub to `Contact`
  6. `RightPowerRail` → stub to `FunctionElement`

### 2.4 Companion Section Metadata
When removing `MC` / `MCR` master control instructions from `Section0`, update `SectionUsingMCOrMcr` in the companion section metadata file (`<section-meta-guid>.xml`) from `true` to `false`.

### 2.5 Typed Literal & Qualified Enum Rules
- Always use typed numeric literals on motion FB pins (e.g., `LREAL#0.0`, `LREAL#10000.0`) rather than untyped bare floats.
- Always qualify enum literals on `_eMC_DIRECTION` / `_eMC_BUFFER_MODE` pins (e.g., `_eMC_DIRECTION#_mcPositiveDirection`, `_eMC_BUFFER_MODE#_mcAborting`).

---

## 3. Verified Pitfalls & Solutions

| # | Symptom in Sysmac Studio | Root Cause | Verified Solution |
|---|---|---|---|
| 1 | Corrupt Rung 0 (parallel contacts overlapped at `(0,0)`, all horizontal wires dropped) | v1.30 XML `<DiagramElement i:type="Connection">` parallel OR junction feeding a downstream `Contact` (rather than an FB) broke Sysmac Studio's v1.30→v1.40+ layout converter. | Use pure series rungs with native Set (`<Set>true</Set>`) and Reset (`<Reset>true</Reset>`) coils for latching logic in v1.30 XML (strictly Stop-Dominant & Fault-Dominant). For true parallel OR branches, emit v1.40+ NDJSON with explicit `X`/`Y` + `VLs` coordinates. |
| 2 | 11 Errors: *"A variable not registered in the local variable table is used. To use a global variable, a corresponding external variable must be registered."* | Global variables (`VAR_GLOBAL` in `d5e0dd86-*.xml`) are not automatically visible inside a Ladder Program POU (`Program0`). | Register every user global referenced in `Program0` inside `Program0`'s local variable file (`d926a489-*.xml`) under `<VariableGroup Name="VAR_EXTERNAL" Attribute="External" ViewType="ExternalGroup">` with `Group="VAR_EXTERNAL"`, `NetworkPublication="NoPublication"`, and a fresh UUID. |
| 3 | Link Error on Row 5 (passed Check All Programs, failed Build Controller): *"Link error. The used name, data type, or namespace does not match its definition."* | System-defined EtherCAT global `_EC_PDActive` cannot be linked via a user `VAR_EXTERNAL` entry in NJ301 v1.09 Ladder (fails check if absent, fails link if added with either `IsControllerVariable="false"` or `"true"`). | Avoid `_EC_PDActive` in v1.09 Ladder `VAR_EXTERNAL`. Drive `HMI_Sts_ECATOk` from `MC_Axis000.DrvStatus.Ready` (an EtherCAT PDO-mapped axis member that is only `TRUE` while EtherCAT process data is active). |
| 4 | Build Warnings on `Publish Only` globals (*"Variable concurrency may not be ensured..."*) | Standard Sysmac Studio advisory whenever `Publish Only` EIP/CIP variables are not assigned to a concurrent-access task. | Harmless advisory (`0 Errors`); identical to `pruebaplc_softhmi_ready.smc2`. |

---

## 4. Verified Omron Motion Control FB & Function Pin Schemas

All 8 Motion Control FBs and `MOVE` below compiled and linked with 0 Errors on NJ301-1100 (`v1.09`) in the verified servo ladder samples:

| Block (`i:type`) | Definition / Name | Input Pins (Exact Order) | Output Pins (Exact Order) |
|---|---|---|---|
| `FunctionBlockElement` | `MC_Power` | `Axis` (`_sAXIS_REF`, InOut), `Enable` (`BOOL`, PowerPin) | `Axis` (`_sAXIS_REF`, InOut), `Status` (`BOOL`, PowerPin), `Busy` (`BOOL`), `Error` (`BOOL`), `ErrorID` (`WORD`) |
| `FunctionBlockElement` | `MC_Reset` | `Axis` (`_sAXIS_REF`, InOut), `Execute` (`BOOL`, PowerPin) | `Axis` (`_sAXIS_REF`, InOut), `Done` (`BOOL`, PowerPin), `Busy` (`BOOL`), `Error` (`BOOL`), `ErrorID` (`WORD`) |
| `FunctionBlockElement` | `MC_Stop` | `Axis` (`_sAXIS_REF`, InOut), `Execute` (`BOOL`, PowerPin), `Deceleration` (`LREAL`), `Jerk` (`LREAL`), `BufferMode` (`_eMC_BUFFER_MODE`) | `Axis` (`_sAXIS_REF`, InOut), `Done` (`BOOL`, PowerPin), `Busy` (`BOOL`), `CommandAborted` (`BOOL`), `Error` (`BOOL`), `ErrorID` (`WORD`) |
| `FunctionBlockElement` | `MC_Home` | `Axis` (`_sAXIS_REF`, InOut), `Execute` (`BOOL`, PowerPin) | `Axis` (`_sAXIS_REF`, InOut), `Done` (`BOOL`, PowerPin), `Busy` (`BOOL`), `CommandAborted` (`BOOL`), `Error` (`BOOL`), `ErrorID` (`WORD`) |
| `FunctionBlockElement` | `MC_MoveJog` | `Axis` (`_sAXIS_REF`, InOut), `PositiveEnable` (`BOOL`, PowerPin), `NegativeEnable` (`BOOL`), `Velocity` (`LREAL`), `Acceleration` (`LREAL`), `Deceleration` (`LREAL`) | `Axis` (`_sAXIS_REF`, InOut), `Busy` (`BOOL`, PowerPin), `CommandAborted` (`BOOL`), `Error` (`BOOL`), `ErrorID` (`WORD`) |
| `FunctionBlockElement` | `MC_MoveVelocity` | `Axis` (`_sAXIS_REF`, InOut), `Execute` (`BOOL`, PowerPin), `Velocity` (`LREAL`), `Acceleration` (`LREAL`), `Deceleration` (`LREAL`), `Jerk` (`LREAL`), `Direction` (`_eMC_DIRECTION`), `BufferMode` (`_eMC_BUFFER_MODE`) | `Axis` (`_sAXIS_REF`, InOut), `InVelocity` (`BOOL`, PowerPin), `Busy` (`BOOL`), `Active` (`BOOL`), `CommandAborted` (`BOOL`), `Error` (`BOOL`), `ErrorID` (`WORD`) |
| `FunctionBlockElement` | `MC_MoveRelative` | `Axis` (`_sAXIS_REF`, InOut), `Execute` (`BOOL`, PowerPin), `Distance` (`LREAL`), `Velocity` (`LREAL`), `Acceleration` (`LREAL`), `Deceleration` (`LREAL`), `Jerk` (`LREAL`), `BufferMode` (`_eMC_BUFFER_MODE`) | `Axis` (`_sAXIS_REF`, InOut), `Done` (`BOOL`, PowerPin), `Busy` (`BOOL`), `Active` (`BOOL`), `CommandAborted` (`BOOL`), `Error` (`BOOL`), `ErrorID` (`WORD`) |
| `FunctionBlockElement` | `MC_MoveAbsolute` | `Axis` (`_sAXIS_REF`, InOut), `Execute` (`BOOL`, PowerPin), `Position` (`LREAL`), `Velocity` (`LREAL`), `Acceleration` (`LREAL`), `Deceleration` (`LREAL`), `Jerk` (`LREAL`), `Direction` (`_eMC_DIRECTION`), `BufferMode` (`_eMC_BUFFER_MODE`) | `Axis` (`_sAXIS_REF`, InOut), `Done` (`BOOL`, PowerPin), `Busy` (`BOOL`), `Active` (`BOOL`), `CommandAborted` (`BOOL`), `Error` (`BOOL`), `ErrorID` (`WORD`) |
| `FunctionElement` | `MOVE` | `EN` (`BOOL`, PowerPin), `In` (`LREAL` / `WORD`) | `ENO` (`BOOL`, PowerPin), `Out` (`LREAL` / `WORD`) |

**Edge Triggering Note:** Native rising-edge contacts (`<PositiveTransitionSensing>true</PositiveTransitionSensing>`) eliminate the need for separate `R_TRIG` FB instances on `HMI_Cmd_Reset`, `HMI_Cmd_Home`, `HMI_Cmd_MoveRel`, and `HMI_Cmd_MoveAbs`.

---

## 5. Reference Architecture (`SoftHMI_3Wire_Servo_Ladder_v4.smc2`)

- **28 Pure-Series Rungs in `Program0` → `Section0` (v5 / T2b generated template):**
  - **Rungs 0–3:** Stop-dominant & fault-dominant 3-wire latch (`HMI_Btn_Start`, `HMI_Btn_Stop`, `HMI_Sts_Fault` → `(S)`/`(R)` `HMI_Sts_Run`, `( )` `HMI_Sts_Ready`).
  - **Rungs 4–13:** Drive/axis status mapping (`P_On` → `HMI_Sts_PLCRun`, `MC_Axis000.DrvStatus.Ready` → `HMI_Sts_ECATOk` & `HMI_Sts_DrvReady`, `MainPower`, `P_OT`, `N_OT`, `Details.Homed`, `MFaultLvl.Active`, `DrvAlarm`, `Status.Discrete` → sole coil owner of `HMI_Sts_Busy`).
  - **Rung 14:** `HMI_Sts_EStop` unlatch of `HMI_Sts_Run` (when `include_3wire=True`).
  - **Rung 15:** Master permissive `HMI_Sts_Lock1 = HMI_Sts_Run AND HMI_Cmd_ServoOn AND NOT HMI_Sts_EStop AND DrvStatus.Ready AND NOT MFaultLvl.Active AND NOT DrvAlarm` (3-wire Stop/Fault/E-Stop drops Servo Power immediately).
  - **Rungs 16–23:** `MC_Power`, `MC_Reset`, `MC_Stop`, `MC_Home`, mutually-exclusive & Stop/E-Stop-interlocked `MC_MoveJog` (`fbJog.Busy` wired to local `jog_Busy` to avoid double-coiling `HMI_Sts_Busy`), `MC_MoveRelative`, `MC_MoveAbsolute`.
  - **Rungs 24–27:** `MOVE` telemetry for `Act.Pos`, `Act.Vel`, `Act.Trq`, and `MFaultLvl.Code`.
- **Pure-LD vs ST Safety Boundaries:** `HMI_Act_FollowErr` is declared/published in globals and populated in ST (`sysmac_plc/HMI_Interface.st`); pure-LD templates leave it published-only until a `SUB` XML `FunctionElement` is `F7`-verified.
- **53+ `Publish Only` Global Variables:** All 48 `Standard (HMI_*)` tags (`48/48` matched in `src/smc2_reader.py`) + 5 3-wire tags + safety/telemetry extras (`HMI_Sts_EStop`, `HMI_Act_FollowErr`), with safe non-zero motion defaults (`10000.0` for `TargetPos`, `TargetVel`, `Accel`, `Decel`; `0.0` for `Jerk`).
- **`Program0` Local Variables:** All globals mirrored in `VAR_EXTERNAL`, plus FB instances (`pwr1`, `HM`, `mvr`, `fbReset`, `fbStop`, `fbJog`, `fbMoveAbs`) and helper `BOOL`/`WORD` tags (including `jog_Busy`) in `VAR`.

## 6. Three-Servo Sequential CW/CCW Template

`build-ladder --template 3servo-sequence` generates a three-axis continuous-velocity application for a baseline project that already defines `MC_Axis000`, `MC_Axis001`, and `MC_Axis002` as `_sAXIS_REF`. It publishes the template's `HMI_Btn_*`, `HMI_Cmd_*`, and `HMI_Sts_*` controls/statuses and replaces the ladder section in the output copy only.

```powershell
# Simulation/reference scaling example only (3000 RPM). Initial live commissioning is capped at 60 RPM (Gate A4).
python tools\smc2_tool.py build-ladder "SMC2 samples\Omron_3Servo_SeqStart_CW_CCW_LD_v5.smc2" `
  -o "SMC2 samples\Omron_3Servo_SeqStart_CW_CCW_LD_v5_generated.smc2" `
  --template 3servo-sequence --max-rpm 3000 --pulses-per-rev 1048576 --ramp-seconds 10
```

The generated rungs:

- Start clockwise using a single-scan `StartPulse` coil (preventing same-scan self-blocking) to auto-enable the three axes, then command M1, M2, and M3 in order; each next axis waits for the previous `MC_MoveVelocity.InVelocity`.
- Permit a CW/CCW request only while all three axes are at maximum speed. A valid direction change commands all three axes simultaneously in the opposite direction.
- On Stop or any axis fault/drive alarm, clear `HMI_Sts_Running`/`DirCW`/`DirCCW` and latch `StopReq`. Gate `MC_Stop` with `StopReq AND NOT ErrorStop AND NOT Disabled`, and track per-axis `M1..3_StoppedOk` (set on `StopDone`, `ErrorStop`, or `Disabled`) so `PowerReq` and `StopReq` always release without deadlocking on faulted/disabled axes.
- Use axis positive as clockwise and negative as counterclockwise, matching the reference project. Verify this orientation on the configured machine.

The defaults reproduce the reference scaling: `3000 RPM × 1,048,576 pulses/rev ÷ 60 = 52,428,800 pulses/s`; a 10-second ramp uses `5,242,880 pulses/s²`. Confirm the configured pulses/revolution, motor/drive ratings, and mechanical speed limits before use.

SoftHMI's `three_servo_sequence` simulator models this template's sequence; it is not an interpreter for arbitrary `.smc2` Ladder logic. It omits SoftHMI's generic 5,000,000-unit linear-axis travel limit for these continuously rotating simulated axes only. This does not change or validate Sysmac/drive limits, the imported axis-to-node mapping, or hardware behavior. The user confirmed the reported `0x5430` screen was from simulation; live hardware commissioning remains outstanding.

This generator has offline archive/XML and structural tests. The user confirmed that `SMC2 samples/ThreeServo_Sequential_CW_CCW_Demo_v2.smc2` compiles in Sysmac Studio (version and warning count not reported); this does not certify other baselines, configurations, or generated outputs. The physical E-Stop and other safety-rated functions must remain independent of this ordinary motion-control ladder; do not transfer or run generated motion logic before review and controlled commissioning.

## 7. Agent Review Checklist and Scope Boundaries

Before generating or changing a project:

- Confirm the requested control behavior, controller/Sysmac version, baseline project, number and names of configured axes, axis units/scaling, direction convention, motion limits, and intended HMI profile. Do not copy the example's numbers into a different machine without confirmation.
- Check whether the project uses v1.30 XML tables/ladder or v1.40+ SLWD/NDJSON. Select `--backend` deliberately when the archive format or target Sysmac version is known; inspect the result rather than assuming an encoding upgrade is safe.
- Check for a pre-existing Program/Section implementation or ST POU that already owns the axis. Avoid duplicate commands to the same axis and conflicting assignments to HMI tags.
- Keep all changes confined to the generated output and directly related source/docs; preserve unrelated ZIP members and user project metadata.
- Validate the intended tag profile. For the three-servo template, `audit` auto-detects the `3-Servo Sequence` profile; it may report optional CoE SDO tags as absent because that template does not add them.

After generation:

1. Run `info`, `audit`, and `verify` on the generated archive. Review warnings as well as passes; a successful archive parse is not a controller compile.
2. Inspect all generated rungs and declarations for command-to-pin mapping, edge/level behavior, set/reset behavior, interlocks, axis references, and speed/acceleration literals.
3. If generator code changed, run `pytest tests\test_smc2_tool.py` and Ruff on the changed Python files.
4. Open the exact output archive in the intended Sysmac Studio version, inspect the Ladder and variable tables, assign/check tasks as needed, and run `F7`. Record the actual result; never infer a successful F7 from offline tests.
5. Before any transfer or motion, independently review physical E-Stop/STO, guarding, axis scaling/direction, motor and mechanical limits, and the commissioning procedure.

For changes to ST source examples, POU declarations, or integration of ST into a `.smc2` project, use the [ST agent guide](SMC2_ST_AGENT_GUIDE.md). `build-ladder` edits Ladder and related variable tables; `sync` edits variable tables only.

For declarative JSON Ladder specs (`export-ld`, `sync-ld`, `add-ld-pou`), `{"rungs": [...]}` supports `"series"`, `"parallel_or"`, `"fb"`, and `"move"` rungs:
- Contacts accept `"var"`, `"!var"` (NC), or `{"var": "...", "nc": false, "pos_edge": false}`; coils accept `"var"` or `{"var": "...", "set": false, "reset": false, "negated": false}`.
- FB pin dicts use `{"name": "PT", "type": "TIME", "var": "T#500ms"}` (for `TON`, set `"in_power_pin": "In"` and `"out_power_pin": "Q"`).

To generate reproducible LD-only, ST-only, and Mixed ST+LD validation archives for Sysmac Studio `F7` testing, run `tools/gen_f7_validation_samples.py --out-dir <dir>` (see [`SMC2_TOOL.md`](SMC2_TOOL.md)).

## 8. Verified Sysmac Studio v1.30 Rules (from `F7` Testing, 2026-12-21)

Confirmed across `F7_Val_ST_Only.smc2` (`0 Errors`, `107` warnings), `F7_Val_Mixed_ST_LD.smc2` (`0 Errors`, `110` warnings), `F7_Val_LD_Only.smc2` (`0 Errors`), and `F7_Val_Parallel_Cases.smc2` (`0 Errors`):

- **`.oem` parent group:** Insert new `Program` POUs (`MultipartLadder` or `StructuredText`) under `<Entity type="Group" subtype="IecPrograms">` (`POUs → Programs`), never directly under `IecPous`.
- **Unique element GUIDs per section:** Generate a fresh `guid_prefix` per `LadderBuilder` instance so multiple LD POUs in the same `.smc2` archive never share `DiagramElement` IDs.
- **`PouBodySourceHolder` link:** Include `<CxilVariableGroup POUTrackingId="{prog_track}" />` alongside `<SectionUsingMCOrMcr>false</SectionUsingMCOrMcr>`.
- **FB `ConnectionPoints` pin order:** Motion Control FBs (first pin `IN_OUT` `_sAXIS_REF`) place `Axis` at index `0` and `PowerPin` at index `1`; standard IEC FBs (`TON`, `CTU`, etc.) place `PowerPin` (`In`/`Q`) at index `0`.
- **Parallel OR (`<Connection>`) XML rules** (verified against `parallel sample.smc2`, `F7_Val_LD_Only_7.smc2`, and `F7_Val_Parallel_Cases.smc2`):
  - `<Connection>` holds **stubs only** (branch last contacts in forward order + downstream target), includes `<Name />` after `</ConnectionPoints>`, and is serialized *after* `RightPowerRail`.
  - The downstream element (`Coil` or first `post_contact`) owns the incoming `EDGE` (`source=conn_id`).
  - `LeftPowerRail` lists branch first-contact stubs in **reverse branch order** (`reversed(branch_ids)`).
  - Verified cases: 2-branch OR, 3-branch OR (top/middle/bottom), 3-wire seal-in with `post_contacts`, unequal-length branches (2/1/2), and rising-edge/NC branches feeding a Set coil.
- **`VAR_EXTERNAL` & system globals:**
  - `VAR_EXTERNAL` entries must inherit `IsConstant="true"` from matching `VAR_GLOBAL` entries (e.g., `MC_Axis000`, `_EC_PDActive`, `_EC_ErrSta`).
  - Do not skip `_`-prefixed controller globals (`_EC_PDActive`, `_EC_ErrSta`) when syncing `--externals-tsv`.
  - When injecting `HMI_Interface.st`, ensure `SDO_Mailbox_GlobalVariables.tsv` (`HMI_SDO_*`) is synced into `VAR_GLOBAL`.

## 9. Native Sysmac Studio v1.40–v1.60 NDJSON Schema (`S7i`)

Observed in real Sysmac Studio v1.40+ NDJSON Ladder sections and supported by `tools/smc2_svg.py` (`_extract_ndjson_rung`) and `tools/smc2_tool.py` (`op_export_ld`) alongside legacy synthetic `"T"` entries:

- **Cell dispatch (`"__type"`):**
  - `"LD"` → `contact` (`"Var"`, modifiers `"Up"` → `pos_edge`, `"Down"`/`"Dn"` → `neg_edge`, `"Not"`/`"Neg"` → `nc`).
  - `"ST"` → `coil` (`"Var"`, modifiers `"Set"`/`"S"` → `set_coil`, `"Rst"`/`"Reset"`/`"R"` → `reset_coil`, `"Not"`/`"Neg"` → `negated_coil`).
  - `"FB"` → `fb` (`"Name"` → definition, `"Var"` → instance label, `"In"`/`"Out"` pin lists).
  - `"FUN"` / `"FN"` → `fn` (`"Name"` or `"D"` → definition, `"In"`/`"Out"` or legacy `"IN"`/`"OUT"` pins).
- **FB/FUN pin entries (`"In"` / `"Out"`):**
  - `{"__type": "PF", "Arg": "<pin>"}` → power-flow pin (`PinWire(pin_name=Arg, is_power=True, ...)`).
  - `{"__type": "PRM", "Arg": "<pin>", "Var": "<var_or_literal>"}` → parameter/variable pin (`PinWire(pin_name=Arg, var_name=Var, is_power=False, ...)`).
- **Implicit grid coordinates:** Omitted `"X"` or `"Y"` on a cell or `VLs` entry defaults to `0`.
- **Per-row vertical bus segments (`"VLs"`):** Real Sysmac NDJSON emits per-row segments (e.g., `{"Ix": 63, "X": 1}`, `{"Ix": 63, "X": 1, "Y": 1}`, `{"Ix": 63, "X": 1, "Y": 2}`), where each segment spans row `Y` to `Y + 1`. `smc2_svg.py` groups segments by `X` and merges contiguous `Y` runs into `VerticalBus(col_boundary=X, row_top=run_start, row_bottom=run_end + 1)`, while keeping legacy `Y1`/`Y2`/`H` entries supported.
