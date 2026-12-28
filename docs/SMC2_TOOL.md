# `tools/smc2_tool.py` — Sysmac Studio `.smc2` Tool Reference

Standalone offline inspector, variable-table synchronizer, auditor, and pure-Ladder (`.smc2` LD-only) generator for Omron Sysmac Studio project archives.

For pure-Ladder XML/NDJSON schemas and rung specifications, see [`SMC2_LADDER_SPEC.md`](SMC2_LADDER_SPEC.md). For Structured Text (`.st`) adaptation and project integration boundaries, see [`SMC2_ST_AGENT_GUIDE.md`](SMC2_ST_AGENT_GUIDE.md).

---

## 1. Overview & Non-Destructive Safety Model

- **Modular package layout:** `tools/smc2_tool.py` is a thin backward-compatible CLI and re-export shim over `tools/smc2/` (`models.py`, `slwd.py`, `vars.py`, `ld_builders.py`, `ld_templates.py`, `ld_ops.py`, `axes.py`, `pous.py`, `audit.py`, `contract.py`, `diff.py`, `sim3d.py`, `cli.py`). Both `from tools import smc2_tool` and direct CLI execution (`python tools/smc2_tool.py ...`) remain unchanged.
- **Immutable inputs:** Every archive-modifying subcommand (`publish`, `unpublish`, `add-var`, `remove-var`, `sync`, `sync-st`, `add-st-pou`, `sync-ld`, `add-ld-pou`, `set-task`, `set-axis`, `add-axis`, `fix-section0`, `build-ladder`) requires `-o` / `--output <new.smc2>` unless `--dry-run` is passed. The source `.smc2` is never modified in place.
- **Overwrite protection:** Existing output files are refused unless `--force` is explicitly passed.
- **Offline checks vs. Sysmac Studio `F7`:** `verify`, `audit`, and `catalog` perform offline ZIP/XML/NDJSON integrity, global/local shadowing, safety-pattern, and motor-drive pairing checks only. They do **not** compile controller code or replace Sysmac Studio **`Build Controller (F7)`**.

---

## 2. Capabilities & Explicit Limits Matrix

| Capability | Supported | Behavior & Explicit Limits |
| :--- | :--- | :--- |
| **Baseline `.smc2` editing** | **Yes** | Inspects, diffs, audits, and writes a new modified `.smc2` from an existing Sysmac Studio baseline archive (`-o` required unless `--dry-run`). |
| **Create `.smc2` from scratch** | **No** | Requires an existing Sysmac Studio baseline `.smc2` (cannot synthesize `SysmacStudio.stsdb4`, `.manifest`, `.NxDst`, or `.o` entries). |
| **Global variables (add/update)** | **Yes** | `add-var --scope global`, `sync --scope global\|all`, and `build-ladder` add/update globals. Supports both Sysmac v1.30 XML (`<VariableGroup Name="VAR_GLOBAL">`) and v1.40+ `[SLWD]` variable tables (`patch_slwd_variables`). |
| **`VAR_EXTERNAL` declarations (add/sync)** | **Yes** | `add-var --scope external`, `sync --scope external\|all` (with optional `--pou`), and `build-ladder` mirror `VAR_GLOBAL` entries into a POU's `VAR_EXTERNAL` (`_sync_var_external`). |
| **POU local variables (`VAR`)** | **Yes** | `add-var --scope local` adds/updates local variables (including FB instances) in a POU resolved from `.oem` (`--pou`, auto-selected if 1 POU); `build-ladder` also ensures template-required locals (`_ensure_local_vars`). |
| **Add / remove variables** | **Yes** | `add-var` adds or updates (`--update`) variables across `global`, `external`, and `local` scopes (XML + `[SLWD]`); `remove-var` removes variables while refusing system variables (`_`-prefixed) and LD/ST-referenced variables unless `--allow-referenced` is passed. |
| **Network publishing** | **Yes** | `publish` and `sync` set `NetworkPublication` (default `PublicationOnly`, overridable via `--publish-value`); `unpublish` resets named globals to `NoPublication`. |
| **Ladder (`LD`) inspect / export / sync / add POU** | **Yes (offline)** | `export-ld` reads XML/NDJSON Ladder sections (`text`/`json`/`svg` via [`smc2_svg.py`](../tools/smc2_svg.py)); `export-code` exports all ST POUs and LD SVGs with `index.md`; `sync-ld` compiles a declarative JSON rung spec (`series`, `parallel_or`, `fb`, `move`) into an existing LD section; `add-ld-pou` creates a new `MultipartLadder` POU from `--ld` or `--preset`; `build-ladder` replaces a section; `fix-section0` patches `Section0` Rung 4/5. Sysmac `F7` is still required. |
| **Structured Text (`ST`) inspect / export / sync** | **Yes** | `list-pous` resolves LD/ST POUs and task assignments from `.oem`; `export-st` extracts `<StructuredTextModel><Text>`; `sync-st` replaces ST body XML (`&#xD;\n`) and optionally syncs globals/externals/locals TSVs. |
| **Create new ST POU & assign tasks** | **Yes (offline)** | `add-st-pou` inserts a new `<Entity type="Program" subtype="StructuredText">` into `.oem` (with variables, `<StructuredTextModel>`, and `.BookmarkGroup`) and optionally syncs TSVs/task; `set-task` assigns/unassigns POUs on a `NexTask`. Sysmac Studio `Build Controller (F7)` is still required. |
| **Axis inspection & settings editing** | **Yes (offline)** | `list-axes` reads `AxesRootEntity` / `AxisSettingEntity` XML settings; `set-axis` updates unit, scaling, velocity/accel/torque caps, soft limits, homing, count mode, and axis type/use (both v1.30 XML and v1.33–v1.64 `[SLWD]` archives). Sysmac Studio `F7` is still required. |
| **Virtual / cloned axis creation** | **Yes (offline)** | `add-axis` clones an existing axis XML (`virtual-servo` by default) and updates `.oem`, `VariablesData`, and `VAR_GLOBAL` (`_sAXIS_REF`) in both v1.30 XML and v1.33–v1.64 `[SLWD]` archives. Physical EtherCAT slave/PDO mapping must still be bound in Sysmac Studio. |
| **Multi-axis TSV generation** | **Yes** | `gen-multiaxis` generates paste-ready multi-axis Sysmac Global Variables TSV tables (`Standard (HMI_*)` or `Test Ladder (Section0)`). |
| **Cataloging, auditing & verification** | **Yes** | `info` (entry count, controller model/version, and var/Ladder format summary via `Project.project_metadata()`), `list`, `catalog`, `verify` (1-arg structural check vs. 2-arg archive diff), and `audit` (pre-transfer safety/readiness report). `info`, `list`, `audit`, `add-var`, `remove-var`, `unpublish`, `set-axis`, and `add-axis` all support both v1.30 XML and v1.33–v1.64 (`v1.40+`) `[SLWD]` archives. |
| **NA-HMI screen layout preview (GUI)** | **Yes (read-only)** | `smc2_utility_main.py` embeds an **HMI Screens / Pantallas HMI** tab powered by `nahmi_loader.py` and `nahmi_canvas.py` (opt-in `Load .smc2 Layout…` also available in `main.py`). Filters non-visual entities, resolves `LocalisationResourcesModel` strings, lays out orthogonal `RotationAngle` controls, and never executes VB.NET (`CallSubroutine` safely stubbed). |

---

## 3. Variable & Archive Format Handling

- **v1.30 XML vs. v1.33–v1.64 (`v1.40+`) `[SLWD]` tables:**
  - **v1.30 XML:** Parses `<VariableGroup>` XML tables (`VAR_GLOBAL`, `VAR`, `VAR_EXTERNAL`) using `defusedxml` (`_safe_xml_fromstring`).
  - **v1.33–v1.64 (`v1.40+`) `[SLWD]`:** `is_slwd_text()` detects `[SLWD version=1.0]` plain-text entries (`_EN=Variables`); `parse_slwd_variables()` and `patch_slwd_variables()` read and append/update entries in `+GN=VAR_GLOBAL`, `+GN=VAR_EXTERNAL`, and `+GN=VAR`. `info`, `list`, `audit`, `add-var`, `remove-var`, `unpublish`, `set-axis`, and `add-axis` all support both v1.30 XML and v1.33–v1.64 `[SLWD]` archives.
- **`VAR_EXTERNAL` syncing (`_sync_var_external`):** Mirrors user `VAR_GLOBAL` declarations into `Program0` `VAR_EXTERNAL` with `NetworkPublication="NoPublication"` and unique UUIDs, excluding controller/system `_`-prefixed tags (such as `_EC_PDActive`).
- **Local `VAR` declarations (`_ensure_local_vars`):** Used inside `build-ladder` to add missing FB instances and local helper tags to `Program0` `VAR`.
- **Supported data types (`_is_supported_type`):**
  - Elementary types (`ELEMENTARY_TYPES`): `BOOL`, `BYTE`, `WORD`, `DWORD`, `LWORD`, `SINT`, `INT`, `DINT`, `LINT`, `USINT`, `UINT`, `UDINT`, `ULINT`, `REAL`, `LREAL`, `TIME`.
  - Bounded strings: `STRING[N]` (e.g., `STRING[32]`).
- **ZIP & XML security bounds:**
  - `_read_zip_member_bounded()` enforces `MAX_SMC2_XML_ENTRY_BYTES = 25 MB` per XML entry and `MAX_SMC2_TOTAL_BYTES = 100 MB` cumulative uncompressed total across the archive.
  - XML parsing uses `defusedxml` (`_safe_xml_fromstring`) to block XXE/entity-expansion attacks.

---

## 4. Full CLI Reference

Run from the repository root with `.venv\Scripts\python.exe tools\smc2_tool.py <subcommand> ...`:

### Shared Edit Flags (`publish`, `unpublish`, `add-var`, `remove-var`, `sync`, `sync-st`, `add-st-pou`, `sync-ld`, `add-ld-pou`, `set-task`, `set-axis`, `add-axis`, `fix-section0`, `build-ladder`)
- `-o`, `--output <path>` — New `.smc2` archive to write (required unless `--dry-run`; input archive is never modified).
- `--force` — Overwrite the output file if it already exists.
- `--dry-run` — Preview changes without writing an output archive.
- `--publish-value <val>` — XML `NetworkPublication` value for `'Publish Only'` (default: `PublicationOnly`).

### Subcommands

| Subcommand | Arguments & Flags | Behavior |
| :--- | :--- | :--- |
| **`info`** | `<project>` | Summarize archive entry count, controller model/version + variable/Ladder formats (`Controller: <Model> <ver> \| Vars: XML\|SLWD \| Ladder: XML\|NDJSON`), `[GLOBAL]` / `[POU-LOCAL]` variable tables, and a 1-line `3D Sim:` summary when embedded 3D simulation data is present. |
| **`list`** | `<project>` `[--scope {global,local}]` `[--pou <name>]` `[--published]` `[--all]` | List variables (`--pou` filters local variables to a Program resolved from `.oem`; `--all` includes `_`-prefixed system variables). |
| **`publish`** | `<project>` `<names...>` + shared edit flags | Set `NetworkPublication` on named global variables. |
| **`unpublish`** | `<project>` `<names...>` + shared edit flags | Set `NetworkPublication="NoPublication"` on named global variables (XML + `[SLWD]`, refusing system variables). |
| **`add-var`** | `<project>` `<name>` `<dtype>` `[--scope {global,external,local}]` `[--pou <name>]` `[--initial <val>]` `[--comment <text>]` `[--publish]` `[--update]` + shared edit flags | Add (or `--update`) a variable in XML or `[SLWD]` (`--pou` required if `external`/`local` and >1 POU exists; `--publish` is global-only; FB types allowed in `local`). |
| **`remove-var`** | `<project>` `<names...>` `[--scope {global,external,local}]` `[--pou <name>]` `[--allow-referenced]` + shared edit flags | Remove variables from XML or `[SLWD]`; refuses `_`-prefixed/system variables and LD/ST-referenced variables unless `--allow-referenced`. |
| **`sync`** | `<project>` `--tsv <path>` (required) `[--scope {global,external,all}]` (default `global`) `[--pou <name>]` + shared edit flags | Add/update variables from TSV into `VAR_GLOBAL`, a POU's `VAR_EXTERNAL` (`--pou` from `.oem`), or `all`. |
| **`verify`** | `<project>` `[other]` | **1-arg:** verify ZIP integrity, XML/NDJSON syntax, and check for duplicate/shadowed globals. **2-arg:** also print line-by-line archive diff (`+`/`-`/`~`). |
| **`catalog`** | `[directory]` (default `SMC2 samples`) `[--latest-only]` `[--verify]` `[--audit]` `[--json]` | Group versioned/edit-numbered `.smc2` sample families and flag the highest suffix as `LATEST CANDIDATE`. |
| **`list-pous`** | `<project>` `[--json]` | List all `Program` POUs resolved from `.oem` (type `LD`/`ST`, variable table GUID, bodies, and assigned task(s) or `unassigned`). |
| **`export-st`** | `<project>` `--pou <name>` `[-o <path>]` `[--force]` | Extract unescaped UTF-8 ST source (`\n` line endings) from a POU's `<StructuredTextModel><Text>` (stdout by default). |
| **`sync-st`** | `<project>` `--pou <name>` `--st <file.st>` `[--globals-tsv <path>]` `[--externals-tsv <path>]` `[--internals-tsv <path>]` + shared edit flags | Replace `<Text>` in the target POU's `<StructuredTextModel>` (`&#xD;\n`, validated XML) and optionally sync global/external/local TSVs. |
| **`add-st-pou`** | `<project>` `--pou <name>` `--st <file.st>` `[--globals-tsv <path>]` `[--externals-tsv <path>]` `[--internals-tsv <path>]` `[--task <task_name>]` `[--unassign-pou <other_pou>]` + shared edit flags | Create a new Structured Text `Program` POU in `.oem` (`IecPous`), add its variable table / `<StructuredTextModel>` / `.BookmarkGroup`, sync optional TSVs, and optionally assign to `--task` (optionally unassigning `--unassign-pou`). |
| **`export-ld`** | `<project>` `<pou_name>` `[--section <name>]` `[--format {text,json,svg}]` `[-o <path>]` `[--force]` | Read-only export of an XML or NDJSON Ladder section (including real Sysmac v1.40–v1.60 `__type` `LD`/`ST`/`FB`/`FUN` cells and per-row `VLs` segments) as readable rung text (`text`, default), structured JSON (`json`), or standalone SVG (`svg`, rendered via `tools/smc2_svg.py`) to stdout or `-o`. |
| **`export-code`** | `<project>` `-o, --output <dir>` `[--st-ext {.st,.txt}]` `[--force]` | Export all ST POUs (as `.st` by default or `.txt` via `--st-ext`) and all Ladder sections (as `<POU>__<Section>.svg`) into the output directory with a generated `index.md`. Deduplicates case-insensitive filename collisions (`_2`, `_3`, ...) and runs an atomic pre-flight check across all planned outputs before writing (fails with zero partial writes if any target exists without `--force`). |
| **`sync-ld`** | `<project>` `--pou <name>` `--ld <spec.json>` `[--section <name>]` `[--globals-tsv <path>]` `[--externals-tsv <path>]` `[--internals-tsv <path>]` + shared edit flags | Compile a declarative JSON rung spec (`series`, `parallel_or`, `fb`, `move`) into an existing LD POU section (auto-detecting XML vs. NDJSON) and optionally sync TSVs. |
| **`add-ld-pou`** | `<project>` `--pou <name>` `(--ld <spec.json> \| --preset {3wire,servo,3wire-servo,3servo-sequence})` `[--section <name>]` (default `Section0`) `[--axis <name>]` (default `MC_Axis000`) `[--globals-tsv <path>]` `[--externals-tsv <path>]` `[--internals-tsv <path>]` `[--task <task_name>]` `[--unassign-pou <other_pou>]` + shared edit flags | Create a new `MultipartLadder` POU in `.oem` (`IecPous`) with `DebugProgramSetting`, `Variables`, `PouBody`, `.BookmarkGroup`, and `PouBodySourceHolder`, sync optional TSVs, and optionally assign to `--task`. |
| **`set-task`** | `<project>` `--task <task_name>` `[--assign <pou...>]` `[--unassign <pou...>]` + shared edit flags | Assign and/or unassign existing `Program` POUs on a `NexTask` in `.oem` (`NexAssociatedProgram` + `<AssociatedProgramModel>`). |
| **`list-axes`** | `<project>` `[--json]` | Inspect all `AxisSettingEntity` axes (axis number, type, use, unit, pulses/travel per rev, velocity/torque caps, soft limits, homing, count mode, output device). |
| **`set-axis`** | `<project>` `<axis_name>` `[--unit {pulse,mm,um,nm,deg,inch}]` `[--pulses-per-rev <n>]` `[--travel-per-rev <n>]` `[--max-vel <n>]` `[--max-jog-vel <n>]` `[--max-accel <n>]` `[--max-decel <n>]` `[--max-torque-pos <n>]` `[--max-torque-neg <n>]` `[--soft-limit-mode <mode>]` `[--soft-limit-pos <n>]` `[--soft-limit-neg <n>]` `[--homing-mode <str>]` `[--homing-vel <n>]` `[--count-mode {linear,rotary}]` `[--axis-type {servo,virtual-servo,encoder,virtual-encoder}]` `[--use-axis {using,unused}]` + shared edit flags | Update axis XML settings, sync `*Value2` unit labels, recompute `NexAxisPulseDenominator`, and toggle soft-limit `<IsEnabled>` flags (`--soft-limit-mode`: `invalid`, `cmd-decel`, `cmd-imm`, `fb-decel`, `fb-imm`, or raw Sysmac enum). |
| **`add-axis`** | `<project>` `<axis_name>` `[--axis-number <0..63>]` `[--from-axis <name>]` `[--axis-type {virtual-servo,virtual-encoder,servo,encoder}]` (default `virtual-servo`) `[--output-device <uuid>]` `[--unit ...]` `[--pulses-per-rev ...]` `[--travel-per-rev ...]` `[--max-vel ...]` `[--max-jog-vel ...]` `[--soft-limit-mode ...]` `[--soft-limit-pos ...]` `[--soft-limit-neg ...]` `[--homing-mode ...]` `[--count-mode ...]` + shared edit flags | Clone an axis XML into `.oem` (`AxesRootEntity`), `VariablesData`, and `VAR_GLOBAL` (`_sAXIS_REF`, `MC://_MC_AX[n]`). Physical `servo`/`encoder` axes require `--output-device` (EtherCAT slave binding stays in Sysmac Studio). |
| **`audit`** | `<project>` `[--motor <model>]` (default `R88M-K20030H-BS2`) `[--profile {auto, Standard (HMI_*), Test Ladder (Section0), 3-Servo Sequence}]` (default `auto`) | Run offline pre-transfer checks: Archive/XML Integrity, Published Globals, CoE SDO Mailbox Globals, Section0 Ladder Safety Scan, Program Tag Wiring Coverage, Motor-Drive Pairing, POU Task Assignment (unassigned POUs / same-task `MC_Axis*` overlap), and ST W502 `CheckReal` Syntax. |
| **`check-contract`** | `<project>` `[--profile <name>]` `[--config <path>]` `[--json]` `[--export-contract <path>]` `[--force]` | Offline HMI-to-`.smc2` tag-contract check against `TAG_PROFILES` (with optional `softhmi_config.json` overrides), classifying each expected tag as `published`, `unpublished`, `local_only`, or `missing` across XML and `[SLWD]` tables (exits `0` if all published, `1` on mismatch). |
| **`diff`** | `<old_project> <new_project>` `[--json]` `[--raw]` `[--exit-code]` | Semantic diff comparing controller metadata, global/local variables (XML & `[SLWD]`), ST POUs (unified diff), LD sections (rung counts + unified diff), and axes (`--raw` prints ZIP-member `diff_archives()` lines; `--exit-code` returns `1` on differences). |
| **`sim3d`** | `<project>` `[--json]` | Read-only 3D simulation metadata inspector: reads `.oem` (`PhrEquipmentObject` / `PhrEquipmentObjectCad`, `CustomMechanics`, `AppMgr3D` `ShapeScript`, `ShapeScriptSequence`, primitives), `<ModelData>` and `<CustomMechanics>` SOAP XML (`MechaType`, `<ItemKey>` part names, `MovableMotionPart` variables, poses, `MoveDirection` / `MechanicsMovableDirectionItem`, `RotateAxis`, `JointCount`, properties), and `CAD/` + `.FileDetails/` ZIP headers (`ZipInfo.filename` / `ZipInfo.file_size`) without decompressing or parsing `.obj`/`.extobj`/`.hulobj` meshes. |
| **`fix-section0`** | `<project>` + shared edit flags | Surgically patch `Section0` `<LadderDiagram>` XML (`op_fix_section0()`): (1) Rung 4 `HM.Done` coil `HMI_Cmd_MoveRel` → `Hm_D`, (2) Rung 5 `MC_MoveRelative` swapped `Busy`/`Active` pins `mv_Actv` ↔ `mv_Bsy`. |
| **`build-ladder`** | `<project>` `[--template {3wire,servo,3wire-servo,3servo-sequence}]` (default `3wire-servo`) `[--axis <name>]` (default `MC_Axis000`) `[--max-rpm <float>]` (default `3000.0`) `[--pulses-per-rev <float>]` (default `1048576.0`) `[--ramp-seconds <float>]` (default `10.0`) `[--backend {auto,xml,ndjson}]` (default `auto`) `[--parallel-latch]` + shared edit flags | Replace Ladder section and synchronize global/external/local declarations (`--parallel-latch` uses parallel OR seal-in branch instead of Set/Reset coils, recommended with `--backend ndjson`). |
| **`gen-multiaxis`** | `[--axes <int>]` (default `3`) `[--profile {Standard (HMI_*), Test Ladder (Section0)}]` (default `Standard (HMI_*)`) `[--no-sdo]` `[-o <path>]` (default stdout) `[--force]` | Generate a multi-axis Sysmac Global Variables TSV table. |

---

## 5. Ladder Templates & Backends Summary

| Template | Purpose & Required Baseline |
| :--- | :--- |
| **`3wire`** | 3-wire Start/Stop/Fault seal-in latch (`HMI_Btn_Start`, `HMI_Btn_Stop`, `HMI_Sts_Fault` → `HMI_Sts_Run`, `HMI_Sts_Ready`). |
| **`servo`** | Single-axis `MC_Power`, `MC_Reset`, `MC_Stop`, `MC_Home`, mutually-exclusive `MC_MoveJog` (`jog_Busy`), `MC_MoveRelative`, `MC_MoveAbsolute`, `HMI_Sts_EStop` interlocks, and `MOVE` telemetry. |
| **`3wire-servo`** *(default)* | Combines `3wire` latch + `servo` rungs (`28` pure-series v1.30 rungs, `48/48` `Standard (HMI_*)` + 3-wire + `HMI_Sts_EStop` / `HMI_Act_FollowErr`). |
| **`3servo-sequence`** | 3-axis sequential CW ramp + simultaneous full-speed CW/CCW reversal + controlled stop (`StartPulse`, `M1..3_StoppedOk`, `PowerReq`-gated fault stop). Requires `MC_Axis000..002` (`_sAXIS_REF`) in XML `VAR_GLOBAL`. |

| Backend | Target Sysmac Version & Serialization |
| :--- | :--- |
| **`auto`** *(default)* | Selects `ndjson` if the baseline already uses NDJSON without XML `<LadderDiagram>`, otherwise `xml`. |
| **`xml`** | Sysmac Studio v1.30 `<LadderDiagram>` (`DataContractSerializer` + `<ReduceSizeFormat />`, UTF-8 BOM). |
| **`ndjson`** | Sysmac Studio v1.40+ NDJSON (`CLs`, `CMT`, `LRI`, `RRI`, `VLs` grid coordinates). |

See [`SMC2_LADDER_SPEC.md`](SMC2_LADDER_SPEC.md) for complete rung-by-rung, XML, and NDJSON specifications.

### Expected Sysmac Studio `F7` Warnings
- **Network-published concurrency advisories:** Sysmac Studio emits a standard concurrency advisory for each `PublicationOnly` global variable; these are expected unless the application requires task-synchronized buffering.
- **Unused FB output pins:** Pure-LD templates that leave optional FB output pins unwired or route them to scratchpad booleans may emit unused-output advisories (e.g., 19 advisories on `SoftHMI_3Wire_Servo_F7_Test.smc2`) with `0 Errors`.

### Declarative JSON Ladder Spec (`--ld <spec.json>`) & `F7` Validation Generator
- **JSON rung spec (`{"rungs": [...]}`):** Supports `"kind"` values `"series"`, `"parallel_or"`, `"fb"`, and `"move"`.
  - Contacts accept `"var"`, `"!var"` (NC), or `{"var": "...", "nc": false, "pos_edge": false}`; coils accept `"var"` or `{"var": "...", "set": false, "reset": false, "negated": false}`.
  - FB pin dicts use `{"name": "PT", "type": "TIME", "var": "T#500ms"}` (for `TON`, set `"in_power_pin": "In"` and `"out_power_pin": "Q"`).
- **Reproducible `F7` validation samples:** Run `.venv\Scripts\python.exe tools\gen_f7_validation_samples.py --out-dir build\f7_samples` to generate `F7_Val_LD_Only.smc2`, `F7_Val_ST_Only.smc2`, and `F7_Val_Mixed_ST_LD.smc2` and verify each with `verify_archive()` and `audit_project()`. (All 3 + `F7_Val_Parallel_Cases.smc2` verified in Sysmac Studio `F7` on 2026-12-21 with **`0 Errors`**: `ST_Only` `107` warnings, `Mixed_ST_LD` `110` warnings, `LD_Only` & `Parallel_Cases` `0 Errors` after `9f88432`. See [`SMC2_LADDER_SPEC.md` §8](SMC2_LADDER_SPEC.md#8-verified-sysmac-studio-v130-rules-from-f7-testing-2026-12-21).)

### `F7`-Verified Baselines (`SMC2 samples/`)
- **`SoftHMI_3Servo_Seq_F7_Test.smc2`** — 3-servo sequential CW/CCW pure-LD baseline (Sysmac Studio `F7`: `0 Errors`).
- **`SoftHMI_3Wire_Servo_F7_Test.smc2`** — 3-wire + single-axis servo pure-LD baseline (Sysmac Studio `F7`: `0 Errors`).
- **`SoftHMI_NJ301_G5_ST_SDO_F7_Test_v2.smc2`** — Multi-POU (`Program0` LD + `Program1` ST) baseline (Sysmac Studio `F7`: `0 Errors`).
- For older versioned archives in `SMC2 samples/`, run `catalog "SMC2 samples" --latest-only` to identify the latest candidate in each family.

---

## 6. Exit Codes & Common Workflows

### Exit Codes (`main()` / `_cmd_*()`)
- **`0`** — Command succeeded (`verify` found `0` problems; `audit` had `0` `FAIL` checks, though `WARN` checks may be present).
- **`1`** — Operational or validation failure (`Smc2Error`, `verify` reported archive/global problems, or `audit` reported at least one `FAIL` check).
- **`2`** — CLI usage error (e.g., missing `-o`/`--output` without `--dry-run` on edit subcommands, or invalid `argparse` options).

### Common Workflows

**1. Inspect → Sync Globals → Verify → Audit (ST or Existing Ladder Project)**
```powershell
.venv\Scripts\python.exe tools\smc2_tool.py info project.smc2
.venv\Scripts\python.exe tools\smc2_tool.py sync project.smc2 --tsv sysmac_plc\TestLadder_GlobalVariables.tsv --scope all -o project_synced.smc2
.venv\Scripts\python.exe tools\smc2_tool.py verify project.smc2 project_synced.smc2
.venv\Scripts\python.exe tools\smc2_tool.py audit project_synced.smc2
```

**3. Baseline → Add New ST POU + Task Assignment (Mixed ST + LD) → Verify → Audit → Sysmac `F7`**
```powershell
.venv\Scripts\python.exe tools\smc2_tool.py add-st-pou baseline.smc2 --pou HMI_Interface --st sysmac_plc\HMI_Interface.st --globals-tsv sysmac_plc\TestLadder_GlobalVariables.tsv --externals-tsv sysmac_plc\HMI_Interface_Externals.tsv --internals-tsv sysmac_plc\HMI_Interface_Internals.tsv --task PrimaryTask --unassign-pou Program0 -o mixed_st_ld.smc2
.venv\Scripts\python.exe tools\smc2_tool.py list-pous mixed_st_ld.smc2
.venv\Scripts\python.exe tools\smc2_tool.py verify baseline.smc2 mixed_st_ld.smc2
.venv\Scripts\python.exe tools\smc2_tool.py audit mixed_st_ld.smc2
# Open mixed_st_ld.smc2 in Sysmac Studio and run Build Controller (F7)
```

**4. Axis Scaling & Virtual Axis Creation**
```powershell
.venv\Scripts\python.exe tools\smc2_tool.py list-axes project.smc2
.venv\Scripts\python.exe tools\smc2_tool.py set-axis project.smc2 MC_Axis000 --unit deg --pulses-per-rev 1048576 --travel-per-rev 360 --max-vel 720 --soft-limit-mode cmd-decel --soft-limit-pos 180 --soft-limit-neg -180 --count-mode rotary -o axis_scaled.smc2
.venv\Scripts\python.exe tools\smc2_tool.py add-axis axis_scaled.smc2 MC_Axis001 --unit mm --pulses-per-rev 1048576 --travel-per-rev 5 -o two_axes.smc2
.venv\Scripts\python.exe tools\smc2_tool.py verify axis_scaled.smc2 two_axes.smc2
```

**5. Project-Wide Code Export (`export-code`) & Visual Inspection**
```powershell
.venv\Scripts\python.exe tools\smc2_tool.py export-code "SMC2 samples\F7_Val_Mixed_ST_LD.smc2" -o build\exported_code --st-ext .txt --force
Get-Content build\exported_code\index.md
# Open generated *.svg files in a browser or load into PySide6 QSvgWidget
```

---

## 7. Python API (`tools/smc2_svg.py`)

[`tools/smc2_svg.py`](../tools/smc2_svg.py) is a pure-stdlib library module (no standalone `__main__` CLI; invoked via `smc2_tool.py export-ld --format svg` and `export-code`).

- **`parse_ladder_rungs(raw_text: str) -> tuple[str, list[RungModel]]`** — Parse raw Sysmac XML (`<LadderDiagram>`) or NDJSON (`CLs` + `VLs`, supporting both legacy synthetic `"T"` / `Y1`/`Y2`/`H` and native v1.40–v1.60 `"__type"` `LD`/`ST`/`FB`/`FUN` + per-row `VLs`) text into `(format_name, rungs)` where `format_name` is `"xml"` or `"ndjson"`.
- **`render_ladder_svg(raw_text: str, *, pou_name: str = "Program0", section_name: str = "Section0", title: str | None = None) -> str`** — Render a raw Sysmac XML or NDJSON Ladder section to a standalone, QtSvg 1.1-compatible SVG string.
- **Dataclasses:**
  - `PinWire(pin_name: str, var_name: str = "", is_power: bool = False, is_input: bool = True)` — Single input or output pin on an FB/FN block.
  - `LadderNode(node_id: str, kind: str, ...)` — Visual element placed on a rung grid (`contact`, `coil`, `fb`, `fn`, `inline_st`, `unknown`) with flags (`nc`, `pos_edge`, `neg_edge`, `set_coil`, `reset_coil`, `negated_coil`), `in_pins` / `out_pins`, `col` / `row`, and computed pixel geometry (`x`, `y`, `out_y`, `w`, `h`, `left_label_w`, `right_label_w`, `box_top_offset`, `box_bottom_offset`).
  - `VerticalBus(col_boundary: int, row_top: int, row_bottom: int)` — Orthogonal vertical branch/merge wire at a grid column boundary.
  - `RungModel(index: int, comment: str, nodes: list[LadderNode], edges: list[tuple[str, str]], v_buses: list[VerticalBus], num_cols: int = 1, num_rows: int = 1)` — Parsed, laid-out representation of a single Ladder rung.
