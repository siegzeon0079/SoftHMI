# SoftHMI CLI Tools

Standalone command-line utilities for offline Sysmac `.smc2` editing, EtherNet/IP CIP pre-flight verification, FINS/UDP PLC diagnostics, and Windows USB Direct bench inspection.

For the standalone desktop GUIs, see [`smc2/README.md`](smc2/README.md) (`smc2_utility_main.py` / `SMC2 Utility`) and [`../docs/USB_BENCH.md`](../docs/USB_BENCH.md) (`usb_bench_main.py` / `SoftHMI-USB.exe`).

Run any CLI tool from the repository root with `.venv\Scripts\python.exe` (or `python` in an activated environment):

| Tool | Purpose | Safety / Mode |
|---|---|---|
| [`plc_tag_checker.py`](plc_tag_checker.py) | Audit published NJ301 EtherNet/IP CIP tags against SoftHMI tag profiles | **Read-only** (`NativeCipTransport` default or `--backend aphyt`) |
| [`smc2_tool.py`](smc2_tool.py) | CLI over [`tools/smc2/`](smc2/README.md) for `.smc2` inspection, globals sync, POUs/axes, audit, contract check, semantic diff, `sim3d`, and Ladder/ST export (full reference: [`docs/SMC2_TOOL.md`](../docs/SMC2_TOOL.md)) | **Offline**, non-destructive (`-o` required for archive writes) |
| [`smc2_svg.py`](smc2_svg.py) | Pure-Python stdlib SVG renderer for Sysmac Studio XML and NDJSON Ladder sections (used by `export-ld --format svg` and `export-code`, compatible with `QSvgWidget`) | **Offline**, read-only |
| [`gen_f7_validation_samples.py`](gen_f7_validation_samples.py) | Generate reproducible LD-only, ST-only, and Mixed ST+LD `.smc2` archives for Sysmac Studio `F7` testing | **Offline** (writes to `--out-dir`) |
| [`fins_diag_tool.py`](fins_diag_tool.py) | Query NJ301 CPU mode (`0601`), clock (`0701`), error log (`2102`), and `DM`/`CIO`/`WR`/`HR` memory over FINS/UDP (`9600/UDP`) | **Read-only** |
| [`usb_direct_tool.py`](usb_direct_tool.py) | Discover Omron `VID_0590` USB devices, check driver health, probe descriptors, dump/restore/clone G5 `Pn*` snapshots, and log hex/IOCTL traces (see [`docs/USB_BENCH.md`](../docs/USB_BENCH.md)) | **Read-only / Dry-Run** (`allow_hardware_writes=False` by default) |

## Quick Examples

```powershell
# 1. Verify published CIP tags on live NJ301-1100 (exit 0=all present, 1=missing/error, 2=config error)
.venv\Scripts\python.exe tools\plc_tag_checker.py --ip 192.168.250.1 --profile "Test Ladder (Section0)" --backend native_cip

# 2. Offline .smc2 inspection, audit, and SVG/code export (see smc2/README.md & docs/SMC2_TOOL.md for all commands)
.venv\Scripts\python.exe tools\smc2_tool.py info   project.smc2
.venv\Scripts\python.exe tools\smc2_tool.py audit  project.smc2
.venv\Scripts\python.exe tools\smc2_tool.py export-ld project.smc2 Program0 --format svg -o Program0.svg
.venv\Scripts\python.exe tools\smc2_tool.py export-code project.smc2 -o exported_code --st-ext .st

# 3. Generate F7 validation samples
.venv\Scripts\python.exe tools\gen_f7_validation_samples.py --out-dir build\f7_samples

# 4. Read-only Omron FINS/UDP PLC diagnostics
.venv\Scripts\python.exe tools\fins_diag_tool.py --ip 192.168.250.1 --status --clock --errors
.venv\Scripts\python.exe tools\fins_diag_tool.py --ip 192.168.250.1 --read DM:100:4

# 5. Direct USB discovery & driver health (see docs/USB_BENCH.md for full USB Bench & G5 snapshot workflows)
.venv\Scripts\python.exe tools\usb_direct_tool.py scan
.venv\Scripts\python.exe tools\usb_direct_tool.py driver-check
```

## Full References

- [`smc2/README.md`](smc2/README.md) & [`../docs/SMC2_TOOL.md`](../docs/SMC2_TOOL.md) — `SMC2 Utility` GUI, complete `smc2_tool.py` subcommands, flags, `F7`-verified baselines, and exit codes
- [`../docs/SMC2_LADDER_SPEC.md`](../docs/SMC2_LADDER_SPEC.md) & [`../docs/SMC2_ST_AGENT_GUIDE.md`](../docs/SMC2_ST_AGENT_GUIDE.md) — Ladder generation spec & ST agent guide (offline validation does not replace Sysmac Studio `F7`)
- [`../docs/USB_BENCH.md`](../docs/USB_BENCH.md) & [`../docs/WINUSB_SETUP.md`](../docs/WINUSB_SETUP.md) — `SoftHMI-USB.exe` / `usb_bench_main.py` and Windows WinUSB setup
