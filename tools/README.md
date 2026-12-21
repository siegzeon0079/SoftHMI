# SoftHMI CLI Tools

Standalone command-line utilities for offline Sysmac `.smc2` editing, EtherNet/IP CIP pre-flight verification, FINS/UDP PLC diagnostics, and Windows USB Direct bench inspection. (For the standalone GUI bench app, see `usb_bench_main.py` / `SoftHMI-USB.exe`.)

Run any tool from the repository root with `.venv\Scripts\python.exe` (or `python` in an activated environment):

| Tool | Purpose | Safety / Mode |
|---|---|---|
| [`plc_tag_checker.py`](plc_tag_checker.py) | Audit published NJ301 EtherNet/IP CIP tags against SoftHMI tag profiles | **Read-only** (`NativeCipTransport` default or `--backend aphyt`) |
| [`smc2_tool.py`](smc2_tool.py) | Catalog and inspect `.smc2` samples, sync globals (`Publish Only`), verify, audit, generate pure-Ladder `.smc2` sections, and generate multi-axis TSV tables | **Offline**, non-destructive (`-o` required for archive writes) |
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
.venv\Scripts\python.exe tools\smc2_tool.py audit  project_synced.smc2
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
