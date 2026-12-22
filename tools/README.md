# SoftHMI CLI Tools

Standalone command-line utilities for offline Sysmac `.smc2` editing, EtherNet/IP CIP pre-flight verification, FINS/UDP PLC diagnostics, and Windows USB Direct bench inspection. (For the standalone GUI bench app, see `usb_bench_main.py` / `SoftHMI-USB.exe`.)

Run any tool from the repository root with `.venv\Scripts\python.exe` (or `python` in an activated environment):

| Tool | Purpose | Safety / Mode |
|---|---|---|
| [`plc_tag_checker.py`](plc_tag_checker.py) | Audit published NJ301 EtherNet/IP CIP tags against SoftHMI tag profiles | **Read-only** (`NativeCipTransport` default or `--backend aphyt`) |
| [`smc2_tool.py`](smc2_tool.py) | Thin backward-compatible CLI/re-export shim over [`tools/smc2/`](smc2/) (`models.py`, `slwd.py`, `vars.py`, `ld_builders.py`, `ld_templates.py`, `ld_ops.py`, `axes.py`, `pous.py`, `audit.py`, `contract.py`, `diff.py`, `sim3d.py`, `cli.py`) to catalog and inspect `.smc2` samples, sync globals (`Publish Only`), manage ST/LD POUs, tasks, and axes, verify, audit, check HMI tag contracts, diff archives semantically, inspect embedded 3D simulation metadata, generate pure-Ladder `.smc2` sections, export ST/LD SVG code dumps, and generate multi-axis TSV tables (full reference: [`docs/SMC2_TOOL.md`](../docs/SMC2_TOOL.md)) | **Offline**, non-destructive (`-o` required for archive writes) |
| [`smc2_svg.py`](smc2_svg.py) | Pure-Python stdlib SVG renderer for Sysmac Studio XML and NDJSON Ladder sections (used by `smc2_tool.py export-ld --format svg` and `export-code`, compatible with `QSvgWidget`) | **Offline**, read-only |
| [`gen_f7_validation_samples.py`](gen_f7_validation_samples.py) | Generate reproducible LD-only, ST-only, and Mixed ST+LD `.smc2` archives for Sysmac Studio `F7` testing | **Offline** (writes to `--out-dir`) |
| [`fins_diag_tool.py`](fins_diag_tool.py) | Query NJ301 CPU mode (`0601`), clock (`0701`), error log (`2102`), and `DM`/`CIO`/`WR`/`HR` memory over FINS/UDP (`9600/UDP`) | **Read-only** |
| [`usb_direct_tool.py`](usb_direct_tool.py) | Discover Omron `VID_0590` USB devices, check driver health, probe descriptors, dump/restore/clone G5 `Pn*` snapshots, apply CN1/torque-cap bench presets, recover PLC IP, and log hex/IOCTL traces (`--trace`) | **Read-only / Dry-Run** (hardware writes locked OFF until Gate B read-only verification & trace checks pass) |

## Quick Examples

```powershell
# 1. Verify published CIP tags on live NJ301-1100 (exit 0=all present, 1=missing/error, 2=config error)
.venv\Scripts\python.exe tools\plc_tag_checker.py --ip 192.168.250.1 --profile "Test Ladder (Section0)" --backend native_cip

# 2. Offline Sysmac .smc2 inspection, sync, Ladder generation, audit, and TSV generation
.venv\Scripts\python.exe tools\smc2_tool.py info   project.smc2
.venv\Scripts\python.exe tools\smc2_tool.py list   project.smc2 --scope global
.venv\Scripts\python.exe tools\smc2_tool.py publish project.smc2 MC_Axis000 -o project_pub.smc2
.venv\Scripts\python.exe tools\smc2_tool.py catalog "SMC2 samples" --latest-only --verify
.venv\Scripts\python.exe tools\smc2_tool.py catalog "SMC2 samples" --latest-only --audit
.venv\Scripts\python.exe tools\smc2_tool.py sync   project.smc2 --tsv sysmac_plc\TestLadder_GlobalVariables.tsv -o project_synced.smc2
.venv\Scripts\python.exe tools\smc2_tool.py verify project.smc2 project_synced.smc2
.venv\Scripts\python.exe tools\smc2_tool.py fix-section0 project.smc2 -o project_fixed.smc2
.venv\Scripts\python.exe tools\smc2_tool.py build-ladder baseline.smc2 --template 3wire-servo -o generated_ladder.smc2
.venv\Scripts\python.exe tools\smc2_tool.py list-pous project.smc2
.venv\Scripts\python.exe tools\smc2_tool.py add-st-pou baseline.smc2 --pou HMI_Interface --st sysmac_plc\HMI_Interface.st --internals-tsv sysmac_plc\HMI_Interface_Internals.tsv --task PrimaryTask --unassign-pou Program0 -o mixed_st_ld.smc2
.venv\Scripts\python.exe tools\smc2_tool.py set-task mixed_st_ld.smc2 --task PrimaryTask --assign HMI_Interface -o mixed_task.smc2
.venv\Scripts\python.exe tools\smc2_tool.py list-axes project.smc2
.venv\Scripts\python.exe tools\smc2_tool.py set-axis project.smc2 MC_Axis000 --unit mm --pulses-per-rev 1048576 --travel-per-rev 5 -o axis_scaled.smc2
.venv\Scripts\python.exe tools\smc2_tool.py add-axis axis_scaled.smc2 MC_Axis001 -o two_axes.smc2
.venv\Scripts\python.exe tools\smc2_tool.py export-ld project.smc2 Program0 --format svg -o Program0.svg
.venv\Scripts\python.exe tools\smc2_tool.py export-code project.smc2 -o exported_code --st-ext .st
.venv\Scripts\python.exe tools\gen_f7_validation_samples.py --out-dir build\f7_samples
.venv\Scripts\python.exe tools\smc2_tool.py audit  project_synced.smc2
.venv\Scripts\python.exe tools\smc2_tool.py check-contract project_synced.smc2 --profile "Test Ladder (Section0)"
.venv\Scripts\python.exe tools\smc2_tool.py diff   project.smc2 project_synced.smc2
.venv\Scripts\python.exe tools\smc2_tool.py sim3d  project.smc2 --json
.venv\Scripts\python.exe tools\smc2_tool.py gen-multiaxis --axes 3 -o MultiAxis_3Axes_GlobalVariables.tsv

# 3. Read-only Omron FINS/UDP PLC diagnostics
.venv\Scripts\python.exe tools\fins_diag_tool.py --ip 192.168.250.1 --status --clock --errors
.venv\Scripts\python.exe tools\fins_diag_tool.py --ip 192.168.250.1 --read DM:100:4

# 4. Direct USB discovery, driver health, and G5 snapshot backup
.venv\Scripts\python.exe tools\usb_direct_tool.py scan
.venv\Scripts\python.exe tools\usb_direct_tool.py driver-check
.venv\Scripts\python.exe tools\usb_direct_tool.py probe --trace
.venv\Scripts\python.exe tools\usb_direct_tool.py plc-ip
.venv\Scripts\python.exe tools\usb_direct_tool.py g5-dump -o g5_usb_backup.json
.venv\Scripts\python.exe tools\usb_direct_tool.py g5-disable-cn1 --widen-following-error --backup g5_pre_cn1.json
.venv\Scripts\python.exe tools\usb_direct_tool.py g5-torque-cap --percent 30 --backup g5_pre_torque.json
.venv\Scripts\python.exe tools\usb_direct_tool.py g5-restore-cn1-defaults --backup g5_pre_factory_cn1.json
.venv\Scripts\python.exe tools\usb_direct_tool.py g5-restore --input g5_pre_cn1.json
.venv\Scripts\python.exe tools\usb_direct_tool.py g5-clone --source drive1_dump.json --backup drive2_pre_clone.json
```

`build-ladder` is a separate operation: it replaces the Ladder section in a **new output archive** and synchronizes the declarations needed by the selected template. It does not create or edit an ST POU body. Supported templates and the v1.30 XML / v1.40+ NDJSON constraints are documented in the [LD generation specification](../docs/SMC2_LADDER_SPEC.md); ST source adaptation and integration limits are in the [ST agent guide](../docs/SMC2_ST_AGENT_GUIDE.md). Offline archive validation does not replace Sysmac Studio `F7`.

## `smc2_tool.py` Capabilities & Explicit Limits

| Capability | Supported | Behavior & Limits |
| :--- | :--- | :--- |
| **Baseline archive editing** | **Yes** | Inspects, diffs, audits, and writes a new modified `.smc2` from an existing baseline archive (`-o` required unless `--dry-run`; never modifies input in place). |
| **Create `.smc2` from scratch** | **No** | Requires an existing Sysmac Studio baseline `.smc2`. |
| **Global variables** | **Yes (add/update)** | `sync --scope global\|all` adds/updates globals from TSV; `build-ladder` ensures template globals exist. Supports both Sysmac v1.30 XML and v1.40+ `[SLWD]` variable tables (`patch_slwd_variables`). |
| **`VAR_EXTERNAL` declarations** | **Yes (add/sync)** | `sync --scope external\|all` and `build-ladder` add matching `VAR_EXTERNAL` entries in `Program0`. |
| **Local program variables** | **Yes** | `add-var --scope local` adds/updates local variables (including FB types) in a POU resolved from `.oem` (`--pou`); `build-ladder` also adds template-required FB instances and internal locals (`VAR`). |
| **Add / remove variables** | **Yes** | `add-var` adds or updates (`--update`) variables across `global`, `external`, and `local` scopes (XML + `[SLWD]`); `remove-var` removes variables while refusing system variables and LD/ST-referenced variables unless `--allow-referenced`. |
| **Network publishing** | **Yes** | `publish` and `sync` set `NetworkPublication` (default `PublicationOnly`, overridable via `--publish-value`); `unpublish` resets named globals to `NoPublication`. |
| **Ladder (`LD`) inspect, export, sync & add POU** | **Yes (offline)** | `export-ld` reads XML/NDJSON rungs (`text`/`json`/`svg`); `export-code` exports all ST POUs and LD SVGs + `index.md`; `sync-ld` compiles a JSON rung spec into an existing LD section; `add-ld-pou` creates a new `MultipartLadder` POU (`--ld` or `--preset`); `build-ladder` replaces a section; `fix-section0` patches `Section0` Rung 4/5. Sysmac `F7` is still required. |
| **Structured Text (`ST`) inspect / export / sync** | **Yes** | `list-pous` lists POUs/tasks from `.oem`; `export-st` extracts ST source; `sync-st` updates `<StructuredTextModel><Text>` and optionally syncs global/external/local TSVs. |
| **Create new ST POU & assign tasks** | **Yes (offline)** | `add-st-pou` inserts a new ST `Program` POU into `.oem` (with variables, `<StructuredTextModel>`, `.BookmarkGroup`, optional TSVs, and `--task`); `set-task` assigns/unassigns POUs on a `NexTask`. Sysmac `F7` build is still required. |
| **Axis inspection, settings & virtual axes** | **Yes (offline)** | `list-axes` inspects `AxisSettingEntity` XML; `set-axis` edits unit/scaling/limits/homing/type; `add-axis` clones an axis (`virtual-servo` default) across `.oem`, `VariablesData`, and `VAR_GLOBAL`. Physical EtherCAT slave/PDO binding stays in Sysmac Studio. |
| **Catalog, audit & verification** | **Yes** | `info`, `list`, `catalog`, `verify` (1-arg structural check vs. 2-arg archive diff), `audit`, and `gen-multiaxis` (TSV generation). |

## `smc2_tool.py` CLI Reference

### Shared Edit Flags (`publish`, `unpublish`, `add-var`, `remove-var`, `sync`, `sync-st`, `add-st-pou`, `sync-ld`, `add-ld-pou`, `set-task`, `set-axis`, `add-axis`, `fix-section0`, `build-ladder`)
- `-o`, `--output`: New `.smc2` output path (required unless `--dry-run`; source archive is never modified in place).
- `--force`: Overwrite the output file if it already exists.
- `--dry-run`: Preview changes without writing an output archive.
- `--publish-value <val>`: XML `NetworkPublication` value (default: `PublicationOnly`).

### Subcommands
- `info <project>` — Summarize ZIP entry count, controller model/version + variable/Ladder formats (`Controller: <Model> <ver> | Vars: XML|SLWD | Ladder: XML|NDJSON`), and `[GLOBAL]` / `[POU-LOCAL]` variable tables.
- `list <project>` — List variables (`--scope {global,local}`, `--pou <name>` to filter local variables to a Program from `.oem`, `--published`, `--all` to include `_`-prefixed system variables).
- `publish <project> <names...>` — Promote named global variables to `PublicationOnly` (+ shared edit flags).
- `unpublish <project> <names...>` — Reset named global variables to `NoPublication` (XML + `[SLWD]`, refusing system variables, + shared edit flags).
- `add-var <project> <name> <dtype>` — Add or update (`--update`) a variable (`--scope {global,external,local}` default `global`, `--pou <name>`, `--initial`, `--comment`, `--publish` for global only, + shared edit flags).
- `remove-var <project> <names...>` — Remove variables (`--scope {global,external,local}` default `global`, `--pou <name>`, `--allow-referenced`, + shared edit flags; refuses system variables and LD/ST-referenced variables by default).
- `sync <project>` — Sync globals/externals from TSV (`--tsv <path>` required, `--scope {global,external,all}` default `global`, `--pou <name>` for external/all, + shared edit flags).
- `verify <project> [other]` — Verify ZIP/XML/NDJSON integrity and check for duplicate/shadowed globals; with `[other]`, also print line-by-line archive diff (`+`/`-`/`~`).
- `catalog [directory]` — Group versioned `.smc2` samples (default: `SMC2 samples`, `--latest-only`, `--verify`, `--audit`, `--json`).
- `list-pous <project>` — List all `Program` POUs from `.oem` (type `LD`/`ST`, var table GUID, bodies, assigned task(s) or `unassigned`, `--json`).
- `export-st <project>` — Extract unescaped UTF-8 ST source from `<StructuredTextModel><Text>` (`--pou <name>` required, `-o`/`--output` default stdout, `--force`).
- `sync-st <project>` — Replace ST `<Text>` (`&#xD;\n`) and optionally sync TSVs (`--pou <name>` required, `--st <file.st>` required, `--globals-tsv`, `--externals-tsv`, `--internals-tsv`, + shared edit flags).
- `add-st-pou <project>` — Create a new ST `Program` POU in `.oem` (`--pou <name>` required, `--st <file.st>` required, `--globals-tsv`, `--externals-tsv`, `--internals-tsv`, `--task <name>`, `--unassign-pou <name>`, + shared edit flags).
- `export-ld <project> <pou_name>` — Read-only export of an XML or NDJSON Ladder section (including native Sysmac v1.40–v1.60 `__type` `LD`/`ST`/`FB`/`FUN` cells and per-row `VLs` segments, `--section <name>`, `--format {text,json,svg}` default `text`, `-o`/`--output` default stdout, `--force`).
- `export-code <project>` — Export all ST POUs (`--st-ext {.st,.txt}` default `.st`) and Ladder sections (`<POU>__<Section>.svg`) plus `index.md` to `-o`/`--output` (required), with collision deduplication, atomic pre-flight checks, and `--force`.
- `sync-ld <project>` — Compile JSON rung spec (`--ld <spec.json>` required) into an existing LD POU (`--pou <name>` required, `--section <name>`, `--globals-tsv`, `--externals-tsv`, `--internals-tsv`, + shared edit flags).
- `add-ld-pou <project>` — Create a new `MultipartLadder` POU in `.oem` (`--pou <name>` required, `--ld <spec.json>` or `--preset {3wire,servo,3wire-servo,3servo-sequence}`, `--section` default `Section0`, `--axis` default `MC_Axis000`, `--globals-tsv`, `--externals-tsv`, `--internals-tsv`, `--task`, `--unassign-pou`, + shared edit flags).
- `set-task <project>` — Assign/unassign POUs on a `NexTask` in `.oem` (`--task <name>` required, `--assign <pou...>`, `--unassign <pou...>`, + shared edit flags).
- `list-axes <project>` — Inspect `AxisSettingEntity` XML settings (`--json`).
- `set-axis <project> <axis_name>` — Edit axis unit, scaling, velocity/accel/torque limits, soft limits, homing, count mode, and type/use (+ shared edit flags).
- `add-axis <project> <axis_name>` — Clone an axis XML (`--axis-type` default `virtual-servo`, `--axis-number`, `--from-axis`, `--output-device`, + override and shared edit flags; physical EtherCAT slave binding stays in Sysmac Studio).
- `audit <project>` — Run offline pre-transfer safety & readiness checks (`--motor` default `R88M-K20030H-BS2`, `--profile {auto, Standard (HMI_*), Test Ladder (Section0), 3-Servo Sequence}` default `auto`), including `POU Task Assignment` and `ST W502 CheckReal Syntax`.
- `check-contract <project>` — Verify all expected SoftHMI tags exist in `VAR_GLOBAL` and are published (`--profile`, `--config <softhmi_config.json>`, `--json`, `--export-contract <path>`, `--force`; exits `0` when OK, `1` on mismatch).
- `diff <old_project> <new_project>` — Semantic diff comparing controller metadata, variables (XML & `[SLWD]`), ST POUs, LD sections, and axes (`--json`, `--raw` for ZIP-member diff, `--exit-code`).
- `sim3d <project>` — Read-only 3D simulation metadata inspector (`--json`; inspects `.oem`, `<ModelData>` XML, and `CAD/` ZIP headers without decompressing `.obj`/`.extobj`/`.hulobj` meshes).
- `fix-section0 <project>` — Surgically patch `Section0` `<LadderDiagram>` XML (`Rung 4` `HM.Done` coil `HMI_Cmd_MoveRel` → `Hm_D`, `Rung 5` `MC_MoveRelative` swapped `Busy`/`Active` pins `mv_Actv` ↔ `mv_Bsy`, + shared edit flags).
- `build-ladder <project>` — Generate pure-Ladder section and sync tables (`--template {3wire,servo,3wire-servo,3servo-sequence}` default `3wire-servo`, `--axis` default `MC_Axis000`, `--max-rpm` default `3000.0`, `--pulses-per-rev` default `1048576.0`, `--ramp-seconds` default `10.0`, `--backend {auto,xml,ndjson}` default `auto`, `--parallel-latch` for OR seal-in branch instead of Set/Reset coils, + shared edit flags).
- `gen-multiaxis` — Generate multi-axis Sysmac Global Variables TSV (`--axes` default `3`, `--profile {Standard (HMI_*), Test Ladder (Section0)}` default `Standard (HMI_*)`, `--no-sdo`, `-o` / `--output` default stdout, `--force`).

### `F7`-Verified Baselines
- `SMC2 samples/SoftHMI_3Servo_Seq_F7_Test.smc2`, `SMC2 samples/SoftHMI_3Wire_Servo_F7_Test.smc2`, and `SMC2 samples/SoftHMI_NJ301_G5_ST_SDO_F7_Test_v2.smc2` (`0 Errors` in Sysmac Studio `F7`); use `catalog "SMC2 samples" --latest-only` to inspect older sample families. Expected `F7` warnings include `PublicationOnly` concurrency advisories and unused FB output pin advisories.

### Exit Codes
- `0` — Success (`verify` found 0 problems; `audit` had 0 `FAIL` checks, though `WARN` checks may be present).
- `1` — Operational/validation failure (`Smc2Error`, `verify` found archive/global problems, or `audit` reported at least one `FAIL` check).
- `2` — CLI usage error (e.g., missing `-o`/`--output` without `--dry-run` on edit commands, or invalid `argparse` arguments).
