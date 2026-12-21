# SoftHMI Playground — Architecture & Implementation Plan

**Status:** Draft Specification (Pre-Phase 1)  
**Target Hardware:** Omron NJ301-1100 (CPU v1.09, `192.168.250.1`) + Accurax G5 EtherCAT Servo (`R88D-KN02H-ECT` / `R88M-K20030H-BS2`, `1,048,576 pls/rev`) + CJ-Series Digital I/O  
**Target Toolchain:** Python 3 / PySide6 standalone app, Sysmac Studio v1.30–v1.64 (dual-target `.smc2` export: v1.30 XML `<LadderDiagram>` / XML tables and v1.33–v1.64 `[SLWD]` / NDJSON)

## 1. Vision & Scope

**SoftHMI Playground** is a standalone PySide6 desktop application for authoring, simulating, and running simple PLC Ladder + motion programs against either a built-in local Python simulator or a live Omron NJ301-1100 PLC.

Core design commitments:
- **Dual-Target from Day One:** A single canonical Ladder Intermediate Representation (`playground_ir.json`) compiles to both:
  1. **Mini-VM Bytecode** — pushed over `NativeCipTransport` in `< 100 ms` to a resident NJ301 ST engine (`PlaygroundVM.st`) with zero Sysmac Studio involvement, or executed scan-for-scan by the built-in local Python simulator.
  2. **Native Sysmac Studio `.smc2`** — exported through `tools/smc2_tool.py` using `F7`-verified v1.30 `<LadderDiagram>` XML rules (`Build Controller (F7)` = 0 errors verified on `F7_Val_ST_Only.smc2`, `F7_Val_Mixed_ST_LD.smc2`, `F7_Val_LD_Only.smc2`, and `F7_Val_Parallel_Cases.smc2`) plus v1.33–v1.64 `[SLWD]` variable-table and NDJSON compatibility.
- **Visual Ladder + Live ST Preview:** Students edit rungs visually on a Ladder canvas while a synchronized side pane renders equivalent IEC 61131-3 Structured Text in real time.
- **Full v1 Instruction Set:** NO/NC contacts, series/parallel branches, coils/latches (`OUT`, `SET`, `RST`), timers (`TON`, `TOF`, `TP`), counters (`CTU`, `CTD`), math & comparators (`=`, `<>`, `<`, `<=`, `>`, `>=`, `+`, `-`, `*`, `/`, `MOV`), virtual HMI buttons/lamps, physical CJ-series I/O, and single-/multi-axis `MC_*` motion blocks.
- **Standalone & Decoupled:** Runs independently of SoftHMI's HMI UI while reusing SoftHMI's low-level `NativeCipTransport` and `tools/smc2_tool.py`. All runtime communication passes through a `RuntimeBackend` abstraction so Playground, SoftHMI, and future 2D/3D digital twins can interconnect later without refactoring.

## 2. Repository & Module Layout

Playground lives cleanly alongside SoftHMI as a self-contained package (or sibling repo importing shared libraries):

```text
playground/
├── app.py                     # Standalone PySide6 entry point
├── core/
│   ├── ir.py                  # Canonical Ladder IR dataclasses + JSON schema validator
│   ├── st_renderer.py         # IR -> synchronized IEC 61131-3 ST preview renderer
│   ├── bytecode.py            # IR -> Mini-VM IL bytecode compiler + disassembler
│   └── smc2_exporter.py       # IR -> tools/smc2_tool.py bridge + preflight checks
├── runtime/
│   ├── backend.py             # Abstract RuntimeBackend interface
│   ├── sim_vm.py              # Local Python scan-loop VM + kinematic multi-axis model
│   └── cip_backend.py         # Live NJ301 backend wrapping NativeCipTransport
├── plc/
│   └── PlaygroundVM.st        # Resident NJ301 v1.09 ST Mini-VM POU + global contract
├── ui/
│   ├── main_window.py         # 3-pane PySide6 workspace
│   ├── ladder_canvas.py       # Visual rung editor + live green power-flow overlay
│   ├── st_preview_pane.py     # Syntax-highlighted ST preview synced to selected rung
│   ├── palette_dock.py        # Instruction palette + symbol/I/O table
│   └── bench_strip.py         # Virtual buttons/lamps, axis gauges, Run/Pause/Step controls
└── tests/
    ├── test_ir_roundtrip.py
    ├── test_bytecode_vm.py
    ├── test_st_renderer.py
    └── test_smc2_export.py
```

## 3. Canonical Ladder IR (`playground_ir.json`)

Every program is saved as a versioned JSON file. The editor mutates this IR; the ST preview, Mini-VM compiler, and `.smc2` exporter all read from it.

### 3.1 Schema Overview

| Top-Level Key | Type | Purpose |
| :--- | :--- | :--- |
| `schema_version` | `string` | Semver (`"1.0"`) for forward-compatible migrations |
| `meta` | `object` | Program name, author, target hardware profile, soft safety limits |
| `symbols` | `array` | Friendly names mapped to `M`, `D`, `DI`, `DO`, `HMI_Btn`, `HMI_Lamp`, `T`, `C`, or `Axis` |
| `axes` | `array` | Axis definitions (`id`, `name`, `pls_per_rev`, `max_vel`, `min_pos`, `max_pos`) |
| `rungs` | `array` | Ordered list of rungs (`id`, `comment`, `condition`, `actions`) |

### 3.2 Condition & Action Node Types

- **Condition tree (`condition`):**
  - `{"op": "contact", "addr": "HMI_Btn[0]", "negated": false}`
  - `{"op": "series", "items": [...]}`
  - `{"op": "parallel", "items": [...]}`
  - `{"op": "compare", "cmp": "GT", "left": "D[0]", "right": 100.0}`
- **Action list (`actions`):**
  - Coils: `{"op": "coil", "mode": "OUT" | "SET" | "RST", "addr": "M[0]"}`
  - Timers: `{"op": "timer", "kind": "TON" | "TOF" | "TP", "idx": 0, "pt_ms": 2000, "q_addr": "M[1]"}`
  - Counters: `{"op": "counter", "kind": "CTU" | "CTD", "idx": 0, "pv": 5, "reset_addr": "HMI_Btn[2]", "q_addr": "M[2]"}`
  - Math: `{"op": "math", "func": "MOV" | "ADD" | "SUB" | "MUL" | "DIV", "dst": "D[1]", "a": "D[0]", "b": 10.0}`
  - Motion: `{"op": "mc", "fb": "MC_Power" | "MC_Home" | "MC_MoveVelocity" | "MC_MoveAbsolute" | "MC_MoveRelative" | "MC_Stop" | "MC_Reset", "axis": 0, "params": {"velocity": 50000.0, "direction": 0}}`

### 3.3 Worked Example (3-Wire Start/Stop + Axis 0 Velocity Move)

```json
{
  "schema_version": "1.0",
  "meta": {
    "name": "3Wire_Servo_Vel",
    "target_plc": "NJ301-1100_v1.09",
    "max_vel_pls_s": 200000.0
  },
  "axes": [
    {
      "id": 0,
      "name": "MC_Axis000",
      "pls_per_rev": 1048576,
      "max_vel": 200000.0,
      "min_pos": -5242880.0,
      "max_pos": 5242880.0
    }
  ],
  "symbols": [
    {"name": "PB_Start", "addr": "HMI_Btn[0]"},
    {"name": "PB_Stop", "addr": "HMI_Btn[1]"},
    {"name": "RunLatch", "addr": "M[0]"},
    {"name": "Lamp_Run", "addr": "HMI_Lamp[0]"}
  ],
  "rungs": [
    {
      "id": 0,
      "comment": "3-wire latch (Set on Start)",
      "condition": {
        "op": "series",
        "items": [
          {"op": "contact", "addr": "HMI_Btn[0]", "negated": false},
          {"op": "contact", "addr": "HMI_Btn[1]", "negated": true}
        ]
      },
      "actions": [
        {"op": "coil", "mode": "SET", "addr": "M[0]"}
      ]
    },
    {
      "id": 1,
      "comment": "3-wire unlatch (Reset on Stop)",
      "condition": {"op": "contact", "addr": "HMI_Btn[1]", "negated": false},
      "actions": [
        {"op": "coil", "mode": "RST", "addr": "M[0]"}
      ]
    },
    {
      "id": 2,
      "comment": "Drive indicator and Axis 0 velocity",
      "condition": {"op": "contact", "addr": "M[0]", "negated": false},
      "actions": [
        {"op": "coil", "mode": "OUT", "addr": "HMI_Lamp[0]"},
        {
          "op": "mc",
          "fb": "MC_MoveVelocity",
          "axis": 0,
          "params": {"velocity": 50000.0, "accel": 100000.0, "decel": 100000.0, "direction": 0}
        }
      ]
    }
  ]
}
```

## 4. Mini-VM Bytecode Specification

The bytecode is a flat, fixed-width instruction stream designed for deterministic single-pass execution in both Python (`sim_vm.py`) and NJ301 Structured Text (`PlaygroundVM.st`).

### 4.1 Virtual Address Space (`BitAddr` & `RegAddr`)

| Bit Address Range | Region | Access | Notes |
| :--- | :--- | :--- | :--- |
| `0..63` | Internal Coils (`M[0..63]`) | R/W | Cleared on program reset |
| `64..79` | Virtual HMI Buttons (`HMI_Btn[0..15]`) | R | Written by Playground UI / Simulator |
| `80..95` | Virtual HMI Lamps (`HMI_Lamp[0..15]`) | R/W | Read by Playground UI / Simulator |
| `96..111` | Physical CJ Inputs (`DI[0..15]`) | R | Mapped to NJ301 CJ I/O (or sim switches) |
| `112..127` | Physical CJ Outputs (`DO[0..15]`) | R/W | Forced OFF on E-Stop / Fault |
| `128..135` | Timer Done Bits (`T[0..7].Q`) | R | Updated by timer FBs |
| `136..143` | Counter Done Bits (`C[0..7].Q`) | R | Updated by counter FBs |
| `144..159` | System / Axis Status (`SysBits`) | R | `144=EStopOK`, `145=Ax0Ready`, `146=Ax0Done`, `147=Ax0Busy`, `148=Ax0Err` (repeated per axis) |

| Register Reference (`RegRef`) | Meaning |
| :--- | :--- |
| `0..31` | Read/Write `LREAL` registers `D[0..31]` |
| `32..95` | Read-Only `LREAL` constant pool `VM_Const[0..63]` |
| `96..103` | Read-Only Timer elapsed ms `T[0..7].ET` |
| `104..111` | Read-Only Counter current value `C[0..7].CV` |
| `112..117` | Read-Only Axis actual position/velocity (`Ax0Pos`, `Ax0Vel`, `Ax1Pos`, `Ax1Vel`, `Ax2Pos`, `Ax2Vel`) |

### 4.2 Instruction Format & Opcode Table

Each instruction is stored across 4 parallel arrays (`VM_Op[i]`, `VM_A[i]`, `VM_B[i]`, `VM_C[i]`, all `UINT`) for trivial CIP serialization and zero struct-alignment ambiguity. Execution uses a boolean accumulator (`acc : BOOL`) and an 8-deep boolean stack (`stk[0..7]`) for nested parallel/series branches.

| Opcode | Mnemonic | Operands (`A`, `B`, `C`) | Behavior |
| :--- | :--- | :--- | :--- |
| `0x00` | `NOP` | — | No operation |
| `0x01` | `LD` | `A = BitAddr` | `acc := ReadBit(A)` |
| `0x02` | `LDN` | `A = BitAddr` | `acc := NOT ReadBit(A)` |
| `0x03` | `AND` | `A = BitAddr` | `acc := acc AND ReadBit(A)` |
| `0x04` | `ANDN` | `A = BitAddr` | `acc := acc AND NOT ReadBit(A)` |
| `0x05` | `OR` | `A = BitAddr` | `acc := acc OR ReadBit(A)` |
| `0x06` | `ORN` | `A = BitAddr` | `acc := acc OR NOT ReadBit(A)` |
| `0x07` | `PUSH` | — | Push `acc` onto `stk` |
| `0x08` | `AND_STK` | — | Pop `top`; `acc := acc AND top` |
| `0x09` | `OR_STK` | — | Pop `top`; `acc := acc OR top` |
| `0x10` | `OUT` | `A = BitAddr` | `WriteBit(A, acc)` |
| `0x11` | `SET` | `A = BitAddr` | `IF acc THEN WriteBit(A, TRUE)` |
| `0x12` | `RST` | `A = BitAddr` | `IF acc THEN WriteBit(A, FALSE)` |
| `0x20` | `TON` | `A = TIdx(0..7)`, `B = RegRef(pt_ms)` | Run `TON[A]` with `IN := acc`, `PT := DINT_TO_TIME(Reg[B])`; `acc := TON[A].Q` |
| `0x21` | `TOF` | `A = TIdx(0..7)`, `B = RegRef(pt_ms)` | Run `TOF[A]` with `IN := acc`; `acc := TOF[A].Q` |
| `0x22` | `TP` | `A = TIdx(0..7)`, `B = RegRef(pt_ms)` | Run `TP[A]` with `IN := acc`; `acc := TP[A].Q` |
| `0x24` | `CTU` | `A = CIdx(0..7)`, `B = RegRef(pv)`, `C = ResetBit` | Run `CTU[A]` with `CU := acc`, `R := ReadBit(C)`; `acc := CTU[A].Q` |
| `0x25` | `CTD` | `A = CIdx(0..7)`, `B = RegRef(pv)`, `C = LoadBit` | Run `CTD[A]` with `CD := acc`, `LD := ReadBit(C)`; `acc := CTD[A].Q` |
| `0x30` | `CMP_EQ` | `A = RegRef`, `B = RegRef` | `acc := acc AND (Reg[A] = Reg[B])` |
| `0x31` | `CMP_NE` | `A = RegRef`, `B = RegRef` | `acc := acc AND (Reg[A] <> Reg[B])` |
| `0x32` | `CMP_LT` | `A = RegRef`, `B = RegRef` | `acc := acc AND (Reg[A] < Reg[B])` |
| `0x33` | `CMP_LE` | `A = RegRef`, `B = RegRef` | `acc := acc AND (Reg[A] <= Reg[B])` |
| `0x34` | `CMP_GT` | `A = RegRef`, `B = RegRef` | `acc := acc AND (Reg[A] > Reg[B])` |
| `0x35` | `CMP_GE` | `A = RegRef`, `B = RegRef` | `acc := acc AND (Reg[A] >= Reg[B])` |
| `0x40` | `MOV` | `A = DstReg(0..31)`, `B = SrcReg` | `IF acc THEN D[A] := Reg[B]` |
| `0x41` | `ADD` | `A = DstReg`, `B = RegRef`, `C = RegRef` | `IF acc THEN D[A] := Reg[B] + Reg[C]` |
| `0x42` | `SUB` | `A = DstReg`, `B = RegRef`, `C = RegRef` | `IF acc THEN D[A] := Reg[B] - Reg[C]` |
| `0x43` | `MUL` | `A = DstReg`, `B = RegRef`, `C = RegRef` | `IF acc THEN D[A] := Reg[B] * Reg[C]` |
| `0x44` | `DIV` | `A = DstReg`, `B = RegRef`, `C = RegRef` | `IF acc THEN IF Reg[C] <> 0.0 THEN D[A] := Reg[B] / Reg[C] ELSE Fault(ERR_DIV0)` |
| `0x50` | `MC_PWR` | `A = Axis(0..2)` | Set `MC_Power[A].Enable := acc` |
| `0x51` | `MC_HOME` | `A = Axis(0..2)` | Trigger `MC_Home[A].Execute := acc` |
| `0x52` | `MC_VEL` | `A = Axis(0..2)`, `B = VelReg`, `C = Dir(0/1)` | Clamp `Reg[B]` to axis max vel; trigger `MC_MoveVelocity[A]` |
| `0x53` | `MC_ABS` | `A = Axis(0..2)`, `B = PosReg`, `C = VelReg` | Clamp pos & vel to axis limits; trigger `MC_MoveAbsolute[A]` |
| `0x54` | `MC_REL` | `A = Axis(0..2)`, `B = DistReg`, `C = VelReg` | Clamp velocity & target travel; trigger `MC_MoveRelative[A]` |
| `0x55` | `MC_STOP` | `A = Axis(0..2)` | Trigger `MC_Stop[A].Execute := acc` |
| `0x56` | `MC_RST` | `A = Axis(0..2)` | Trigger `MC_Reset[A].Execute := acc` |
| `0xFF` | `END` | — | Terminate current scan pass cleanly |

**No backward jump opcode** is included in the Ladder VM: every scan executes at most `VM_Len <= 512` instructions in a bounded `FOR` loop, eliminating any risk of an NJ301 task-watchdog trip.

## 5. NJ301-1100 (v1.09) Published Global Contract

All tags below are published as `Publish Only` globals on the NJ301 so `NativeCipTransport` can push programs and poll live status efficiently:

- **Program Load & Control:**
  - `PG_VM_Op[0..511]`, `PG_VM_A[0..511]`, `PG_VM_B[0..511]`, `PG_VM_C[0..511]` (`ARRAY[0..511] OF UINT`)
  - `PG_VM_Const[0..63]` (`ARRAY[0..63] OF LREAL`)
  - `PG_VM_Len` (`UINT`), `PG_VM_CRC` (`UDINT`), `PG_VM_Commit` (`BOOL`)
  - `PG_VM_Cmd` (`UINT`: `0=Stop`, `1=Run`, `2=Pause`, `3=SingleScan`, `4=ResetFault`)
  - `PG_HMI_BtnMask` (`WORD` — 16 virtual buttons written by Playground UI)
  - `PG_Watchdog` (`UDINT` — heartbeat counter incremented by Playground)
- **Live Telemetry (Single-Poll Packed State):**
  - `PG_VM_State` (`UINT`: `0=Idle`, `1=Running`, `2=Paused`, `3=Faulted`, `4=InvalidProg`)
  - `PG_VM_ErrCode` (`UINT`), `PG_VM_ErrPC` (`UINT`), `PG_VM_ActiveCRC` (`UDINT`)
  - `PG_BitMask[0..4]` (`ARRAY[0..4] OF DWORD` — packs all 160 virtual/I/O/timer/counter/status bits for live green power-flow rendering in one CIP read)
  - `PG_Reg_D[0..31]` (`ARRAY[0..31] OF LREAL`)
  - `PG_Axis_Pos[0..2]`, `PG_Axis_Vel[0..2]` (`ARRAY[0..2] OF LREAL`)
- **Safety Precedence (Non-Overridable in `PlaygroundVM.st`):**
  1. Hardware E-Stop (`HMI_Sts_EStop`) or lost EtherCAT / drive readiness (`NOT (_EC_PDActive AND (_EC_ErrSta = 16#0000))` or `NOT MC_Axis000.DrvStatus.Ready`) immediately forces `DO[0..15] := FALSE`, triggers a two-path stop (`MC_Stop` when `NOT Axis.Status.ErrorStop`, `MC_ImmediateStop` when `Axis.Status.ErrorStop`), and latches `PG_VM_State := Faulted`. (Declare `_EC_PDActive` and `_EC_ErrSta` in `VAR_EXTERNAL` with `IsConstant="true"` inherited from `VAR_GLOBAL`, verified `0 Errors` in Sysmac Studio v1.30 `F7`.)
  2. Parameter validation before motion execution uses Omron W502 **4-parameter** `CheckReal(In := val, Nan => chkNan, PosInfinite => chkPosInf, NegInfinite => chkNegInf);` syntax (never 1-argument `CheckReal(val)`).
  3. Watchdog timeout (`PG_Watchdog` stagnant for `> 1000 ms` while `Running`) executes the same safe stop.
  4. On `PG_VM_Commit`, the PLC rejects writes while `Running` and validates `PG_VM_Len`, every opcode, stack depth (`0..7`), register indices, and axis bounds before latching `PG_VM_ActiveCRC`.

## 6. `RuntimeBackend` Interface (Simulator + Live PLC + Future Twin)

```python
class RuntimeBackend(Protocol):
    def connect(self) -> None: ...
    def disconnect(self) -> None: ...
    def push_program(self, bytecode: CompiledProgram) -> LoadResult: ...
    def set_command(self, cmd: VmCommand) -> None: ...
    def set_virtual_buttons(self, mask: int) -> None: ...
    def read_snapshot(self) -> VmSnapshot: ...
```

- **`SimVmBackend` (`runtime/sim_vm.py`):** Runs a configurable scan tick (default `10 ms`) on a background `QTimer`/thread, executes the exact bytecode spec, updates `TON`/`TOF`/`TP` and `CTU`/`CTD`, and steps a trapezoidal kinematic axis model (using `1,048,576 pls/rev` scaling, soft limits, homing state, and simulated E-Stop).
- **`CipVmBackend` (`runtime/cip_backend.py`):** Wraps SoftHMI's `NativeCipTransport`, writes the bytecode arrays + `PG_VM_Commit`, maintains `PG_Watchdog`, and polls `PG_BitMask[0..4]` + `PG_Axis_Pos/Vel` at ~27–50 ms.
- **Future Interconnect:** Because `VmSnapshot` is plain serializable data (bitmasks, registers, axis positions/velocities), adding a local IPC/WebSocket publisher later lets SoftHMI or a 3D digital twin subscribe to simulated axes without changing any VM code.

## 7. Dual-Target `.smc2` Export Mapping

When the user clicks **Export `.smc2`**, `core/smc2_exporter.py` compiles the same `playground_ir.json` into a native Sysmac Studio project via `tools/smc2_tool.py` (see [`SMC2_TOOL.md`](SMC2_TOOL.md) and [`SMC2_LADDER_SPEC.md`](SMC2_LADDER_SPEC.md)):
- Starts from a locked **station base `.smc2`** (NJ301-1100 v1.09, EtherCAT topology, Accurax G5 PDOs, and `1,048,576 pls/rev` axis scaling) so user logic never corrupts hardware setup. Physical EtherCAT slave/PDO binding stays in Sysmac Studio.
- Leverages the existing `tools/smc2_tool.py` CLI/API capabilities (S1–S6a):
  - **POU & task authoring:** `add-ld-pou` / `sync-ld` / `export-ld` (declarative JSON rung specs: `series`, `parallel_or`, `fb`, `move`), `add-st-pou` / `sync-st` / `export-st`, and `set-task` (`--assign` / `--unassign`).
  - **Variable lifecycle:** `add-var`, `remove-var`, `publish`, `unpublish`, and `sync` across `VAR_GLOBAL`, `VAR_EXTERNAL`, and POU local `VAR` tables.
  - **Axis authoring:** `list-axes`, `set-axis` (unit, scaling, limits, homing, count mode), and `add-axis` (virtual or cloned axes with `_sAXIS_REF` `MC://_MC_AX[n]`).
  - **Dual-format compatibility:** v1.30 XML (`<VariableGroup>` + `<LadderDiagram>`) and v1.33–v1.64 `[SLWD version=1.0]` (`++D=...\tN=...` key=value variable tables + NDJSON Ladder).
- Enforces all **`F7`-verified Sysmac Studio v1.30 rules** ([`SMC2_LADDER_SPEC.md` §8](SMC2_LADDER_SPEC.md#8-verified-sysmac-studio-v130-rules-from-f7-testing-2026-12-21)):
  - **`.oem` parent group:** Insert new `Program` POUs under `<Entity type="Group" subtype="IecPrograms">` (`POUs → Programs`), never directly under `IecPous`.
  - **Unique element GUIDs & `POUTrackingId`:** Generate a fresh `guid_prefix` per `LadderBuilder` instance and include `<CxilVariableGroup POUTrackingId="{prog_track}" />` in `PouBodySourceHolder`.
  - **FB `ConnectionPoints` pin order:** `_sAXIS_REF` motion FBs place `Axis` at index `0` and `PowerPin` at index `1`; standard IEC FBs (`TON`, `CTU`, etc.) place `PowerPin` (`In`/`Q`) at index `0`.
  - **Verified Parallel OR (`<Connection>`) XML:** Stubs only (branch last contacts in forward order + downstream target), `<Name />` after `</ConnectionPoints>`, serialized after `RightPowerRail`, downstream element owns the incoming `EDGE`, and `LeftPowerRail` lists branch first-contact stubs in `reversed(branch_ids)` order. Verified `0 Errors` in `F7` for 2-branch OR, 3-branch OR, 3-wire seal-in with `post_contacts`, unequal-length (2/1/2) branches, and rising-edge/NC branches feeding a Set coil.
  - **General XML & `VAR_EXTERNAL` hygiene:** `z:Size = num_elements + num_edges`, `<Comment z:Id="3" />` interning, typed `LREAL#` literals, `IsConstant="true"` inherited from `VAR_GLOBAL` on `VAR_EXTERNAL`, and preserving `_`-prefixed controller globals (`_EC_PDActive`, `_EC_ErrSta`) when syncing externals.
- Stamps a unique `HMI_Prog_BuildID` into the exported globals so Playground can detect when Sysmac Studio finishes downloading and transitions the NJ301 back to `RUN`.

## 8. Sysmac Studio 3D Simulation Capabilities & Digital Twin Boundary

Inspection of Sysmac Studio `.smc2` project archives confirms how Sysmac manages built-in 3D machine simulation natively:

| Archive Structure | Role in Sysmac Studio 3D Simulation |
| :--- | :--- |
| `Simulation/MachineModelConfiguration` | Root configuration for the 3D machine model hierarchy and simulation links. |
| `VirtualDisplaySetting/3DVisualizerSettings` | 3D viewport camera, display, and visualizer preferences. |
| `PhrEquipmentObject/PhrEquipmentObjectCad` | Equipment mechanism definitions tying CAD geometry to simulated axes/IO. |
| `CAD/{cad_id}/*.obj`, `*.mtl`, `*.extobj` | Wavefront geometry meshes (`.obj`), materials (`.mtl`), and Sysmac extended-object metadata (`.extobj`). |
| `{cad_id}.xml` (`<ModelData>`) | Maps CAD part kinematics to PLC `_sAXIS_REF` variables via `AxisTrackingId`. |

### Implications & Policy Boundary for SoftHMI Playground
- **Decoupled digital twin path:** Playground should **not** attempt to synthesize Sysmac Studio `MachineModelConfiguration` / `CAD/` / `AxisTrackingId` XML inside `tools/smc2_tool.py` (keep 3D modeling inside Sysmac Studio if needed). Instead, Playground's `RuntimeBackend` emits plain serializable `VmSnapshot` data (`PG_BitMask[0..4]`, `PG_Reg_D[0..31]`, `PG_Axis_Pos[0..2]`, `PG_Axis_Vel[0..2]`) so a lightweight 2D/3D viewer can subscribe over local IPC/WebSocket using original or user-supplied meshes.
- **What stays valid from 3D samples:** High-level control/HMI concepts (independent X/Y/Z/Θ command ownership, manual/auto priority, interlocks) summarized in [`SMC2_ST_AGENT_GUIDE.md`](SMC2_ST_AGENT_GUIDE.md#english-manual-planning-extracts).
- **Strict asset boundary:** Per [`SMC2_ST_AGENT_GUIDE.md`](SMC2_ST_AGENT_GUIDE.md#omron-3d-simulation-reference-boundary), **no 3D data, CAD geometry, `.obj`/`.mtl`/`.extobj` models, shape scripts, or 3D-simulation project assets from `SMC2 samples/Omron Samples/`** may be copied, redistributed, or embedded in SoftHMI or Playground. Those sample archives also omit error processing and physical safety logic and must never be treated as physical-device templates.

## 9. Phased Implementation Roadmap

### Phase 1 — Canonical IR, Bytecode Compiler, ST Renderer & Local Python Simulator
- Implement `core/ir.py` (schema + validator), `core/st_renderer.py` (rung-indexed ST generator), `core/bytecode.py` (IR → IL bytecode + stack-depth validator), and `runtime/sim_vm.py` (full opcode set + kinematic multi-axis model).
- **Exit Gate:** Automated pytest suite passes 3-wire latch, timer/counter sequence, math/comparator branching, and multi-axis `MC_MoveAbsolute` / `MC_MoveVelocity` + E-Stop abort purely offline.

### Phase 2 — Standalone PySide6 App (Visual Ladder + Live ST Preview + Sim Bench)
- Build the 3-pane PySide6 UI: visual Ladder canvas (insert/edit contacts, branches, coils, timers, counters, math, `MC_*`), synchronized ST preview pane, live green power-flow overlay, virtual pushbutton/lamp + axis gauge strip, and JSON save/load.
- **Exit Gate:** A user can author the 3-wire + servo velocity example from scratch in the GUI, watch ST update live, run/pause/single-scan in the simulator, and see live green power flow and moving axis gauges.

### Phase 3 — NJ301 Resident Engine (`PlaygroundVM.st`) & Live CIP Push
- Author `plc/PlaygroundVM.st` + global variable table for NJ301-1100 v1.09 (using W502 4-parameter `CheckReal`, two-path `MC_Stop`/`MC_ImmediateStop`, and `IsConstant="true"` on `_EC_*` externals), build with 0 errors in Sysmac Studio, and implement `runtime/cip_backend.py` over `NativeCipTransport`.
- **Exit Gate:** Same `.json` programs from Phase 1/2 push to live NJ301 in `< 200 ms`, match simulator behavior 1-to-1 on the Accurax G5 bench, and pass physical E-Stop, soft-limit clamp, and watchdog-trip safety tests.

### Phase 4 — Dual-Target `.smc2` Export & Sysmac Studio Handoff
- **Already complete in `tools/smc2_tool.py` (S1–S6a):** `add-ld-pou`/`sync-ld`/`export-ld`, `add-st-pou`/`sync-st`/`export-st`, `set-task`, `add-var`/`remove-var`/`publish`/`unpublish`, `list-axes`/`set-axis`/`add-axis`, `F7`-verified parallel OR `<Connection>` XML (4/4 `0 Errors` in v1.30), and `[SLWD]` variable-table parity.
- **Remaining:** Wire `core/smc2_exporter.py` to lower Playground IR into declarative `--ld <spec.json>` / ST output, `F7`-verify timers (`TOF`/`TP`), counters (`CTU`/`CTD`), and math/comparator XML emission, add one-click `.smc2` launch, and add `HMI_Prog_BuildID` post-download verification.
- **Exit Gate:** Exported `.smc2` opens cleanly in Sysmac Studio v1.30–v1.64, passes `Build Controller (F7)` with 0 errors, and verifies live on the NJ301 after Synchronize/Transfer.

### Phase 5 (Optional) — Digital Twin / 3D Visualization Bridge
- Add a local IPC/WebSocket publisher streaming `VmSnapshot` (`MC_Axis*` position/velocity + `PG_BitMask`) to a decoupled 2D/3D viewer using original or user-supplied geometry (strictly excluding vendor CAD assets from `SMC2 samples/Omron Samples/`).
- **Exit Gate:** Live or simulated multi-axis motion animates smoothly in the external viewer with zero coupling to the VM scan loop.
