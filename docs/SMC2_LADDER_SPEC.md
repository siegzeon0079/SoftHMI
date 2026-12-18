# Sysmac Studio `.smc2` Pure-Ladder (LD-Only) Generation Specification

**Status:** Verified on Sysmac Studio (v1.30 → v1.60) — 0 Errors on `Build Controller (F7)`  
**Target Hardware:** Omron NJ301-1100 (`v1.09` / `1.9.0`, `192.168.250.1`) + Accurax G5 EtherCAT (`R88D-KN02H-ECT` / `R88M-K20030H-BS2`)  
**SoftHMI Compatibility:** 48 / 48 `Standard (HMI_*)` tag profile match + 5 3-wire tags (`53` `Publish Only` globals, zero ST POUs)  
**Intended Target:** `tools/smc2_tool.py` (`build-ladder` subcommand, Phase 20 / offline `.smc2` tooling)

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

---

## 1. Executive Summary

Sysmac Studio projects (`.smc2` ZIP archives) can be generated or patched offline as 100% pure Ladder (LD-only, zero Structured Text POUs) that open cleanly across Sysmac Studio v1.30 through v1.60, pass `Build Controller (F7)` with 0 Errors, and expose full SoftHMI control and telemetry over EtherNet/IP CIP.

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
When removing `MC` / `MCR` master control instructions from `Section0`, update `SectionUsingMCOrMcr` in the companion section metadata file (`233c06d3-54d6-48ac-9f8c-292306bb9bf5.xml`) from `true` to `false`.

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

All 7 Motion Control FBs and `MOVE` below compiled and linked with 0 Errors on NJ301-1100 (`v1.09`) in `SoftHMI_3Wire_Servo_Ladder_v4.smc2`:

| Block (`i:type`) | Definition / Name | Input Pins (Exact Order) | Output Pins (Exact Order) |
|---|---|---|---|
| `FunctionBlockElement` | `MC_Power` | `Axis` (`_sAXIS_REF`, InOut), `Enable` (`BOOL`, PowerPin) | `Axis` (`_sAXIS_REF`, InOut), `Status` (`BOOL`, PowerPin), `Busy` (`BOOL`), `Error` (`BOOL`), `ErrorID` (`WORD`) |
| `FunctionBlockElement` | `MC_Reset` | `Axis` (`_sAXIS_REF`, InOut), `Execute` (`BOOL`, PowerPin) | `Axis` (`_sAXIS_REF`, InOut), `Done` (`BOOL`, PowerPin), `Busy` (`BOOL`), `Error` (`BOOL`), `ErrorID` (`WORD`) |
| `FunctionBlockElement` | `MC_Stop` | `Axis` (`_sAXIS_REF`, InOut), `Execute` (`BOOL`, PowerPin), `Deceleration` (`LREAL`), `Jerk` (`LREAL`), `BufferMode` (`_eMC_BUFFER_MODE`) | `Axis` (`_sAXIS_REF`, InOut), `Done` (`BOOL`, PowerPin), `Busy` (`BOOL`), `CommandAborted` (`BOOL`), `Error` (`BOOL`), `ErrorID` (`WORD`) |
| `FunctionBlockElement` | `MC_Home` | `Axis` (`_sAXIS_REF`, InOut), `Execute` (`BOOL`, PowerPin) | `Axis` (`_sAXIS_REF`, InOut), `Done` (`BOOL`, PowerPin), `Busy` (`BOOL`), `CommandAborted` (`BOOL`), `Error` (`BOOL`), `ErrorID` (`WORD`) |
| `FunctionBlockElement` | `MC_MoveJog` | `Axis` (`_sAXIS_REF`, InOut), `PositiveEnable` (`BOOL`, PowerPin), `NegativeEnable` (`BOOL`), `Velocity` (`LREAL`), `Acceleration` (`LREAL`), `Deceleration` (`LREAL`) | `Axis` (`_sAXIS_REF`, InOut), `Busy` (`BOOL`, PowerPin), `CommandAborted` (`BOOL`), `Error` (`BOOL`), `ErrorID` (`WORD`) |
| `FunctionBlockElement` | `MC_MoveRelative` | `Axis` (`_sAXIS_REF`, InOut), `Execute` (`BOOL`, PowerPin), `Distance` (`LREAL`), `Velocity` (`LREAL`), `Acceleration` (`LREAL`), `Deceleration` (`LREAL`), `Jerk` (`LREAL`), `BufferMode` (`_eMC_BUFFER_MODE`) | `Axis` (`_sAXIS_REF`, InOut), `Done` (`BOOL`, PowerPin), `Busy` (`BOOL`), `Active` (`BOOL`), `CommandAborted` (`BOOL`), `Error` (`BOOL`), `ErrorID` (`WORD`) |
| `FunctionBlockElement` | `MC_MoveAbsolute` | `Axis` (`_sAXIS_REF`, InOut), `Execute` (`BOOL`, PowerPin), `Position` (`LREAL`), `Velocity` (`LREAL`), `Acceleration` (`LREAL`), `Deceleration` (`LREAL`), `Jerk` (`LREAL`), `Direction` (`_eMC_DIRECTION`), `BufferMode` (`_eMC_BUFFER_MODE`) | `Axis` (`_sAXIS_REF`, InOut), `Done` (`BOOL`, PowerPin), `Busy` (`BOOL`), `Active` (`BOOL`), `CommandAborted` (`BOOL`), `Error` (`BOOL`), `ErrorID` (`WORD`) |
| `FunctionElement` | `MOVE` | `EN` (`BOOL`, PowerPin), `In` (`LREAL` / `WORD`) | `ENO` (`BOOL`, PowerPin), `Out` (`LREAL` / `WORD`) |

**Edge Triggering Note:** Native rising-edge contacts (`<PositiveTransitionSensing>true</PositiveTransitionSensing>`) eliminate the need for separate `R_TRIG` FB instances on `HMI_Cmd_Reset`, `HMI_Cmd_Home`, `HMI_Cmd_MoveRel`, and `HMI_Cmd_MoveAbs`.

---

## 5. Reference Architecture (`SoftHMI_3Wire_Servo_Ladder_v4.smc2`)

- **27 Pure-Series Rungs in `Program0` → `Section0`:**
  - **Rungs 0–3:** Stop-dominant & fault-dominant 3-wire latch (`HMI_Btn_Start`, `HMI_Btn_Stop`, `HMI_Sts_Fault` → `(S)`/`(R)` `HMI_Sts_Run`, `( )` `HMI_Sts_Ready`).
  - **Rungs 4–13:** Drive/axis status mapping (`P_On` → `HMI_Sts_PLCRun`, `MC_Axis000.DrvStatus.Ready` → `HMI_Sts_ECATOk` & `HMI_Sts_DrvReady`, `MainPower`, `P_OT`, `N_OT`, `Details.Homed`, `MFaultLvl.Active`, `DrvAlarm`, `Status.Discrete`).
  - **Rung 14:** Master permissive `HMI_Sts_Lock1 = HMI_Sts_Run AND HMI_Cmd_ServoOn AND DrvStatus.Ready AND NOT MFaultLvl.Active AND NOT DrvAlarm` (3-wire Stop/Fault drops Servo Power immediately).
  - **Rungs 15–22:** `MC_Power`, `MC_Reset`, `MC_Stop`, `MC_Home`, interlocked `MC_MoveJog`, `MC_MoveRelative`, `MC_MoveAbsolute`.
  - **Rungs 23–26:** `MOVE` telemetry for `Act.Pos`, `Act.Vel`, `Act.Trq`, and `MFaultLvl.Code`.
- **53 `Publish Only` Global Variables:** All 48 `Standard (HMI_*)` tags (`48/48` matched in `src/smc2_reader.py`) + 5 3-wire tags, with safe non-zero motion defaults (`10000.0` for `TargetPos`, `TargetVel`, `Accel`, `Decel`; `0.0` for `Jerk`).
- **`Program0` Local Variables:** All 53 globals mirrored in `VAR_EXTERNAL`, plus FB instances (`pwr1`, `HM`, `mvr`, `fbReset`, `fbStop`, `fbJog`, `fbMoveAbs`) and helper `BOOL`/`WORD` tags in `VAR`.
