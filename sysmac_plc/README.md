# Sysmac Studio PLC Templates & Variable Tables

Reference Structured Text (`.st`), Ladder guides, and paste-ready Global Variable `.tsv` tables for connecting an **Omron NJ301-1100** (Sysmac Studio v1.30 / v1.60) to SoftHMI.

| File | Purpose |
|---|---|
| [`Section0_Ladder_Guide.md`](Section0_Ladder_Guide.md) | Step-by-step edits for an existing `Section0` Ladder POU (`Test Ladder (Section0)` profile) |
| [`Commissioning_Checklist.md`](Commissioning_Checklist.md) | Bench pre-flight safety & EtherCAT/CN8 STO checklist before first servo power-on |
| [`HMI_Interface.st`](HMI_Interface.st) | Complete single-axis Structured Text POU (`Standard (HMI_*)` profile + CoE SDO mailbox) |
| [`FB_HMI_Axis.st`](FB_HMI_Axis.st) | Reusable W508-compliant `FB_HMI_Axis` Function Block for multi-axis stations |
| [`HMI_MultiAxis_3Axes_Example.st`](HMI_MultiAxis_3Axes_Example.st) | 3-axis POU example wiring `FB_HMI_Axis` instances to `MC_Axis000..002` |
| [`SoftHMI_ThreeServo_Sequence_Layout.json`](SoftHMI_ThreeServo_Sequence_Layout.json) | SoftHMI preset with sequence-aware simulation for the three-servo project; uses three configured axes, 3000 RPM, and 10-second ramps (not a live CIP profile) |
| [`TestLadder_GlobalVariables.tsv`](TestLadder_GlobalVariables.tsv) | Paste-ready `Publish Only` Global Variables for `Test Ladder (Section0)` |
| [`GlobalVariables_Sysmac.tsv`](GlobalVariables_Sysmac.tsv) | Paste-ready `Publish Only` Global Variables for `Standard (HMI_*)` |
| [`SDO_Mailbox_GlobalVariables.tsv`](SDO_Mailbox_GlobalVariables.tsv) | Optional CoE SDO Read/Write mailbox globals (`HMI_SDO_*`) |
| [`HMI_Interface_Internals.tsv`](HMI_Interface_Internals.tsv) / [`HMI_Interface_Externals.tsv`](HMI_Interface_Externals.tsv) | POU internal and external variable tables for [`HMI_Interface.st`](HMI_Interface.st) |
| [`ThreeWire_GlobalVariables.tsv`](ThreeWire_GlobalVariables.tsv) | 3-wire Start/Stop seal-in `Publish Only` globals (`ThreeWire_StartPB`, `ThreeWire_StopPB_NC`, `ThreeWire_SealOut`) |
| [`../docs/SMC2_LADDER_SPEC.md`](../docs/SMC2_LADDER_SPEC.md) | AI & tooling specification for offline pure-Ladder (`.smc2` LD-only) generation (v1.30–v1.60) |
| [`../docs/SMC2_ST_AGENT_GUIDE.md`](../docs/SMC2_ST_AGENT_GUIDE.md) | Agent workflow for adapting ST examples, synchronizing POU/global declarations, and integrating code into a Sysmac project |

> **Tip:** You can promote/publish variables offline in an `.smc2` archive using `python tools/smc2_tool.py sync ...` (see [`tools/README.md`](../tools/README.md)).

The three-servo layout selects the `three_servo_sequence` simulation model. It reproduces
the generated 3000 RPM / 10-second-ramp behavior and allows continuous rotary travel without
SoftHMI's generic 5,000,000-unit linear-axis limit. This exception is simulation-only: it
does not disable Sysmac or drive limits. The model does not interpret Ladder instructions or
substitute for hardware commissioning. Import/configure
`MC_Axis000`, `MC_Axis001`, and `MC_Axis002` from the `.smc2` project before connecting;
use the sequence controls and lamps in the custom panel.
