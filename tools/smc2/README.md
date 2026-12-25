# SMC2 Tools & Standalone `SMC2 Utility` GUI

Offline inspection, auditing, diffing, and code/SVG export tools for Omron Sysmac Studio `.smc2` project archives.

Back to [SoftHMI README](../../README.md) · Full CLI reference: [docs/SMC2_TOOL.md](../../docs/SMC2_TOOL.md)

## Screenshots

![SMC2 Utility — Overview Tab](../../assets/screenshots/smc2_utility_overview.png)

![SMC2 Utility — Ladder SVG Viewer](../../assets/screenshots/smc2_utility_ladder.png)

![SMC2 Utility — Hardware & Rack Topology](../../assets/screenshots/smc2_utility_topology.png)

---

## 1. Standalone `SMC2 Utility` GUI (`smc2_utility_main.py`)

Launch the dedicated PySide6 desktop utility without starting the main HMI:

```powershell
.venv\Scripts\python.exe smc2_utility_main.py
.venv\Scripts\python.exe smc2_utility_main.py --smoke-test
```

### Capabilities
- **Read-only & CAD-safe:** Opens `.smc2` archives with `skip_cad_payloads=True`, so embedded `.obj` / `.hulobj` CAD payloads are never decompressed or imported.
- **6 inspection tabs:**
  1. **Overview:** Controller metadata, axes, and global variables.
  2. **Hardware & Rack Topology:** Controller identity, sorted CPU rack units, EtherCAT/servo drives, and axis counts; export the topology deterministically as UTF-8 JSON or Markdown.
  3. **POU Viewer (ST + Ladder):** Structured Text viewer and interactive `QGraphicsSvgItem` Ladder Diagram viewer (with deferred `fit_width()`).
  4. **3D Sim Metadata:** Read-only `sim3d` inspection of `CustomMechanics` parts, `MovableMotionPart` bindings, `ZAxis` / `MechanicsMovableDirectionItem` axes, and hinge joints.
  5. **Tag Contract Audit:** Offline `check-contract` validation of published globals against SoftHMI tag profiles.
  6. **Semantic Diff:** Compare two `.smc2` archives (`diff`) across variables, POUs, and axes.
- **Topology exports (`S11c.3.2`):** Use the topology tab's **Export JSON** or **Export Markdown** buttons to write a path-free deterministic report. JSON uses schema `1.0`; rack units are sorted by rack and slot, and axis data is aligned for downstream 3D-viewer use.
- **Live EN / ES toggle & offscreen smoke test:** Switch languages live in the toolbar, or run `--smoke-test` with `QT_QPA_PLATFORM=offscreen` in CI.

For interactive 3D mesh & kinematics visualization, use the decoupled **[smc2-3d-viewer](https://github.com/siegzeon0079/smc2-3d-viewer)** project ([live GitHub Pages demo](https://siegzeon0079.github.io/smc2-3d-viewer/)).

---

## Companion Clean-Room Projects

- **[smc2-3d-viewer](https://github.com/siegzeon0079/smc2-3d-viewer)** — decoupled browser 3D viewer for `.smc2`/CAD visualization and mechanics metadata.
- **[open-zap](https://github.com/siegzeon0079/open-zap)** — TIA Portal to Sysmac ST/CSV conversion tooling.
- **[open-awl](https://github.com/siegzeon0079/open-awl)** — STEP 7 V5.x to Sysmac ST/CSV conversion tooling.

These companion projects are optional and external to SoftHMI; SoftHMI's SMC2 tooling remains 3D-mesh-free and read-only.

---

## 2. `tools/smc2_tool.py` CLI

`tools/smc2_tool.py` delegates to the modular `tools/smc2/` package and `tools/smc2_svg.py` (pure-stdlib XML/NDJSON Ladder SVG renderer, QtSvg 1.1 compatible). Archive-editing commands require `-o <output.smc2>` and never overwrite the source archive.

```powershell
.venv\Scripts\python.exe tools\smc2_tool.py info project.smc2
.venv\Scripts\python.exe tools\smc2_tool.py hardware project.smc2
.venv\Scripts\python.exe tools\smc2_tool.py list-axes project.smc2 --verbose
.venv\Scripts\python.exe tools\smc2_tool.py sim3d project.smc2
.venv\Scripts\python.exe tools\smc2_tool.py audit project.smc2
.venv\Scripts\python.exe tools\smc2_tool.py check-contract project.smc2
.venv\Scripts\python.exe tools\smc2_tool.py diff base.smc2 updated.smc2
.venv\Scripts\python.exe tools\smc2_tool.py export-ld project.smc2 Program0 --format svg -o Program0.svg
.venv\Scripts\python.exe tools\smc2_tool.py export-code project.smc2 -o exported_code --st-ext .st
```

---

## 3. Related Documentation

- [docs/SMC2_TOOL.md](../../docs/SMC2_TOOL.md) — full `smc2_tool.py` subcommands, flags, and examples (`list`, `sync`, `add-var`, `build-ladder`, `add-axis`, `verify`, `catalog`)
- [docs/SMC2_LADDER_SPEC.md](../../docs/SMC2_LADDER_SPEC.md) — Ladder Diagram XML/`[SLWD]` generation specification and Sysmac `F7` rules
- [docs/SMC2_ST_AGENT_GUIDE.md](../../docs/SMC2_ST_AGENT_GUIDE.md) — Structured Text generation guide and 3D-simulation reference boundary
