# Sysmac Studio PLC Templates & Variable Tables

Reference Structured Text (`.st`), Ladder guides, and paste-ready Global Variable `.tsv` tables for connecting an **Omron NJ301-1100** (Sysmac Studio v1.30 / v1.60) to SoftHMI.

| File | Purpose |
|---|---|
| [`Section0_Ladder_Guide.md`](Section0_Ladder_Guide.md) | Step-by-step edits for an existing `Section0` Ladder POU (`Test Ladder (Section0)` profile) |
| [`Commissioning_Checklist.md`](Commissioning_Checklist.md) | Bench pre-flight safety & EtherCAT/CN8 STO checklist before first servo power-on |
| [`HMI_Interface.st`](HMI_Interface.st) | Complete single-axis Structured Text POU using the `Test Ladder (Section0)` globals plus CoE SDO mailbox |
| [`FB_HMI_Axis.st`](FB_HMI_Axis.st) | Reusable W508-compliant `FB_HMI_Axis` Function Block for multi-axis stations |
| [`HMI_MultiAxis_3Axes_Example.st`](HMI_MultiAxis_3Axes_Example.st) | 3-axis POU example wiring `FB_HMI_Axis` instances to `MC_Axis000..002` |
| [`SoftHMI_ThreeServo_Sequence_Layout.json`](SoftHMI_ThreeServo_Sequence_Layout.json) | SoftHMI preset with sequence-aware simulation for the three-servo project; uses three configured axes, 3000 RPM, and 10-second ramps (not a live CIP profile) |
| [`SoftHMI_SingleAxis_Calibration_Layout.json`](SoftHMI_SingleAxis_Calibration_Layout.json) | Live `Test Ladder (Section0)` layout for the ST-enabled `MC_Axis000` project; uses pulse units, starts with motion execution hidden, and assumes EtherCAT node 2 |
| [`../SMC2 samples/SoftHMI_NJ301_G5_SingleAxis_ST_SDO.smc2`](../SMC2%20samples/SoftHMI_NJ301_G5_SingleAxis_ST_SDO.smc2) | Synchronized copy of the ST-enabled NJ301/G5 sample, preserving its `HMI_Interface` SDO program and cyclic-task assignment |
| [`TestLadder_GlobalVariables.tsv`](TestLadder_GlobalVariables.tsv) | Paste-ready `Publish Only` Global Variables for `Test Ladder (Section0)` |
| [`GlobalVariables_Sysmac.tsv`](GlobalVariables_Sysmac.tsv) | Paste-ready `Publish Only` Global Variables for `Standard (HMI_*)` |
| [`SDO_Mailbox_GlobalVariables.tsv`](SDO_Mailbox_GlobalVariables.tsv) | Optional CoE SDO Read/Write mailbox globals (`HMI_SDO_*`) |
| [`HMI_Interface_Internals.tsv`](HMI_Interface_Internals.tsv) / [`HMI_Interface_Externals.tsv`](HMI_Interface_Externals.tsv) | POU internal and external variable tables for [`HMI_Interface.st`](HMI_Interface.st) |
| [`ThreeWire_GlobalVariables.tsv`](ThreeWire_GlobalVariables.tsv) | 3-wire Start/Stop seal-in `Publish Only` globals (`ThreeWire_StartPB`, `ThreeWire_StopPB_NC`, `ThreeWire_SealOut`) |
| [`../docs/SMC2_LADDER_SPEC.md`](../docs/SMC2_LADDER_SPEC.md) | AI & tooling specification for offline pure-Ladder (`.smc2` LD-only) generation (v1.30–v1.60) |
| [`../docs/SMC2_ST_AGENT_GUIDE.md`](../docs/SMC2_ST_AGENT_GUIDE.md) | Agent workflow for adapting ST examples, synchronizing POU/global declarations, and integrating code into a Sysmac project |

> **Tip:** You can promote/publish variables offline in an `.smc2` archive using `python tools/smc2_tool.py sync ...` (see [`tools/README.md`](../tools/README.md)).

## Motion reference ideas

The `Simumatik_Introduction_to_Motion_Control.smc2`, Nanotec/NX1P2 application note, and the X-Y, X-Y-Z-Theta, and cylinder 3D-simulation samples provide conceptual motion patterns, but were created for different controllers or mechanisms. Keep these ideas only:

- State-machine or sequence control for power, homing, jog, stop/reset, and timed retraction.
- Separate persistent motion-FB instances for each axis.
- Rising-edge one-shot moves and mutually exclusive manual directions.
- Independent manual and automatic command sources with a clearly defined override owner.
- Station-level watchdog, stop, fault, and safety interlocks.
- Separate ready/enable, homing, jog, preset/move, stop, status, and sequence-start functions.
- A CKD-style preset pattern that assigns a target and executes it separately (home/middle/end/stop), with busy/done/error/stop feedback.
- Level-controlled actuator/gripper commands and opposed push/pull or open/close commands.
- Mutual-exclusion and both-active rejection for opposed actuator commands.
- Manual/demo sequence ownership separated from station stop/fault/watchdog/E-Stop dominance.
- Axis-prefix/tag expansion for X/Y/Z/rotary mechanisms only after actual axis mapping, units, direction, and travel limits are known.

Do not copy their axis names, target-controller settings, positions, velocities, task periods, solenoid variables, or 3D-model coordinates into the NJ301/G5 project. Apply new ideas through `FB_HMI_Axis.st`, `HMI_Interface.st`, `HMI_MultiAxis_3Axes_Example.st`, or a focused Ladder template after verifying machine-specific scaling and safety limits.

The wider [`SMC2 samples/Omron samples/`](../SMC2%20samples/Omron%20samples/) folder contains further 3D-simulation projects and third-party actuator/gripper archives. No 3D data, CAD geometry, 3D models, shape scripts, or 3D-simulation project assets from these samples will be used in SoftHMI or copied into a control project. They are excluded 3D/reference material, never for physical device control. They do not include error processing; if a simulation reports an error, use Sysmac Studio `Tools` -> `Troubleshooting` -> `Reset All`. CAD data and mechanism content remain subject to MISUMI/third-party copyright and design disclaimers. MISUMI Corporation does not guarantee availability, accuracy, safety, reliability, or the machine suitability of the shown combinations.

The three-servo layout selects the `three_servo_sequence` simulation model. It reproduces
the generated 3000 RPM / 10-second-ramp behavior and allows continuous rotary travel without
SoftHMI's generic 5,000,000-unit linear-axis limit. This exception is simulation-only: it
does not disable Sysmac or drive limits. The model does not interpret Ladder instructions or
substitute for hardware commissioning. Import/configure
`MC_Axis000`, `MC_Axis001`, and `MC_Axis002` from the `.smc2` project before connecting;
use the sequence controls and lamps in the custom panel.

The single-axis calibration archive is based on `pruebaplc_softhmi_ready_4.smc2`. Its HMI layout
uses the `Test Ladder (Section0)` tag profile because that profile matches the project globals and
the `HMI_Interface` program; the `Standard (HMI_*)` profile is not fully wired in this archive.
The offline archive audit confirms published tags, SDO mailbox globals, and preserved ST/task
entries, but does not compile the project. Open the output in Sysmac Studio and run **Build
Controller (F7)** before any download. Confirm node 2 and physical scaling against the live
machine; the layout is not a safety validation.
