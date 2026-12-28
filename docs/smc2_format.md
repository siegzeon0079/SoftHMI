# Clean-Room `.smc2` Archive Format Reference

This document records structural observations of Omron Sysmac Studio `.smc2` project archives gathered through clean-room black-box inspection across 81 archives spanning multiple controller families and Sysmac Studio generations (`NJ301 Ver. 1.09`, `NX102 Ver. 1.30–1.50`, `NJ501 Ver. 1.40–1.48`, and `NX1P2 Ver. 1.40–1.60`). It contains no proprietary source code, vendor binaries, or project-specific identifiers; all examples are synthetic.

## Container Overview

A `.smc2` file is a standard ZIP archive containing a solution-level UUID root directory. Inside that directory, metadata, program bodies, variable tables, hardware configurations, HMI resources, and 3D machine-model assets are stored primarily as UUID-named files indexed by a single `.oem` entity tree.

| Member Pattern | Role | Handling Strategy |
| :--- | :--- | :--- |
| `*.manifest`, `*.manifest2` | Solution metadata, controller model, and firmware feature tags | Parse as UTF-8 XML |
| `*.oem` | Master UUID-to-name/type entity hierarchy | Parse as UTF-8 XML to build an `id -> Entity` index |
| `*.xml` | Multi-format entity payloads (XML, NDJSON Ladder, NA-HMI JSON, SLWD text, or 0-byte empty) | Sniff leading non-whitespace bytes before parsing |
| `*.cxil2` | Plain-text IEC/CXIL2 interface and system-variable declarations | Read as UTF-8 text (not XML) |
| `*.obj`, `*.mtl`, `*.extobj`, `*.hulobj` | 3D machine-model meshes, materials, and collision hulls | Detect presence for 3D viewer integration |
| `*.xaml`, `*.png`, `*.gif`, `*.jpg`, `*.json` | NA-HMI layout definitions and visual assets | Inventory under HMI metadata |
| Extensionless UUID files | Obfuscated/binary internal records | Skip cleanly without error |
| `*.dat`, `*.o`, `*.log`, `*.stsdb4`, `*.bookmarkgroup`, `*.nex*`, `*.cxoneuserdata` | Build artifacts, breakpoints, logs, and IDE user state | Ignore during offline logic inspection |

## Solution Metadata and Entity Tree

### `.manifest`

The `.manifest` XML declares the solution name, root UUID, and controller target via `<ApplicationFeature>` entries:

```xml
<Manifest manifestSchemaVersion="1" modelSchemaVersion="1">
  <Application applicationName="sysmac" applicationVersion="Infinity" />
  <Solution solutionName="SampleProject" id="00000000-0000-0000-0000-000000000001" solutionSchemaVersion="2">
    <ApplicationFeatures>
      <ApplicationFeature name="V102Project" />
      <ApplicationFeature name="SetUnit NX1P2-1040DT1 Ver. 1.60" />
    </ApplicationFeatures>
  </Solution>
</Manifest>
```

The `SetUnit <Model> Ver. <Firmware>` feature string provides a reliable controller model and firmware identifier across all observed generations.

### `.oem` Master Entity Index

Every `.smc2` archive contains a `.oem` XML file rooted at `<sysmac schemaVersion="1">` with nested `<Entity>` nodes:

```xml
<sysmac schemaVersion="1">
  <Entity type="Solution" subtype="" id="00000000-0000-0000-0000-000000000001" name="SampleProject">
    <ChildEntities>
      <Entity type="Device" subtype="NJ501" id="..." name="Controller_0" />
      <Entity type="Program" subtype="MultipartLadder" id="..." name="MainProgram">
        <ChildEntities>
          <Entity type="PouBody" subtype="Ladder" id="11111111-1111-1111-1111-111111111111" name="MainSection" />
          <Entity type="Variables" subtype="Ladder" id="22222222-2222-2222-2222-222222222222" name="Variables" />
        </ChildEntities>
      </Entity>
    </ChildEntities>
  </Entity>
</sysmac>
```

Each `<Entity>`'s `id` matches the filename stem of its corresponding `<id>.xml` member in the ZIP archive.

| `.oem` `type\|subtype` | Domain |
| :--- | :--- |
| `Program\|MultipartLadder`, `PouBody\|Ladder` | Ladder programs and sections |
| `PouBody\|StructuredText`, `FunctionBlock\|StructuredText`, `Function\|StructuredText` | Structured Text POUs, FBs, and Functions |
| `Variables\|Ladder`, `Variables\|StructuredTextFunctionBlock`, `Variables\|StructuredTextFunction` | POU local/interface variable tables |
| `DataType\|` | User-defined structs, enums, and unions |
| `AxisSettingEntity\|`, `MotionSettingEntity\|`, `AxesRootEntity\|`, `CamEditor\|` | Motion axes and cam profiles |
| `Servo\|NexECAT`, `Device\|Drive_R88D-1SN-ECT*`, `NexEcatConfiguration\|*` | EtherCAT drives and network topology |
| `NxCpuRack\|*`, `NexNXBusConfiguration\|NXUnit`, `IOMap\|` | NX-Bus rack modules and I/O mapping |
| `TaskConfiguration\|`, `EventTable\|`, `NexControllerSetupEipSetting\|` | Tasks, events, and EtherNet/IP setup |
| `Simulation\|MachineModelConfiguration` | 3D machine-model configuration |
| `HmiPage\|GraphicalPage`, `HmiPage\|VisualBasicPage`, `HmiAlarms\|`, `HmiRecipeTemplate\|`, `HmiDataLogging\|` | NA-HMI screens, VB code-behind, alarms, and recipes |

## `.xml` Payload Format Sniffing

Despite carrying the `.xml` extension, Sysmac Studio stores four distinct payload encodings inside `.xml` members. Across 1,791 `.xml` members inspected in modern and legacy archives, zero unclassified formats were observed once sniffed by leading content:

| Sniff Rule (after UTF-8 BOM strip & `.lstrip()`) | Format | Typical `.oem` Entities |
| :--- | :--- | :--- |
| Empty string (0 bytes) | `empty` | Unused `IOMap`, unpopulated placeholders |
| Raw bytes start with `PK\x03\x04` (checked **before** UTF-8 decode) | `nested_zip` | Nested ZIP containers inside `.xml` (used by `Safety_SL5x00` archives); skipped cleanly |
| Starts with `<` | `xml` | Legacy `<LadderDiagram>`, `<StructuredTextModel>`, `<data>`, `<Variables>`, `<Servo>`, `<CpuRack>`, `<DeviceHmiInfo>` |
| Starts with `{` and contains `"CLs"` | `ndjson_ladder` | Modern `PouBody\|Ladder` (Sysmac v1.30–v1.60) |
| Starts with `{` without `"CLs"` | `hmi_json` | NA-HMI pages (`PageIndex`, `Width`, `Height`, `ChildControls`, `PageElementIdentifier`, `serialData`) |
| Starts with `[SLWD` | `slwd` | Modern `Variables\|*` tables (`_EN=Variables`) and auxiliary SLWD records (e.g., `_EN=It`) |

Disambiguating `{` payloads by `"CLs"` vs. HMI keys prevents NA-HMI JSON files from being misclassified as Ladder POUs.

## Ladder Logic Representations

Sysmac Studio uses two generation-dependent encodings for `PouBody|Ladder` sections. Offline parsers must support both.

### Classic XML Ladder (`<LadderDiagram>`, Sysmac v1.09)

Legacy archives store Ladder sections as DataContract XML rooted at `<LadderDiagram>` with `<DiagramElement i:type="...">` nodes wired through `<ConnectionPoints>` and `<ConnectionPointEdge>` (`<Source>` / `<Target>`). Observed `i:type` classes:

| `i:type` | Key Child Elements |
| :--- | :--- |
| `Rung` | `Id`, `RungNumber`, `RungSize`, `Comment`, `Elements` |
| `LeftPowerRail`, `RightPowerRail` | `Id`, `Name`, `ConnectionPoints` |
| `Contact` | `Id`, `Variable`, `NormallyClosed`, `PositiveTransitionSensing`, `NegativeTransitionSensing`, `ConnectionPoints` |
| `Coil` | `Id`, `Variable`, `Negated`, `Set`, `Reset`, `PositiveTransitionSensing`, `NegativeTransitionSensing`, `ConnectionPoints` |
| `FunctionBlockElement` | `Id`, `Name`, `Definition`, `IsUserDefinedType`, `ConnectionPoints` |
| `FunctionElement` | `Id`, `Name`, `IsPolynomial`, `IsUserDefinedType`, `ConnectionPoints` |
| `VariableElement` | `Id`, `Variable`, `ConnectionPoints` |
| `Connection` | `Id`, `Name`, `ConnectionPoints` |

### Modern NDJSON Ladder (Sysmac v1.30–v1.60)

Modern archives store each Ladder rung as one JSON object per line (newline-delimited JSON) with explicit grid coordinates (`X`, `Y`), making layout reconstruction direct:

```json
{"CLs":[{"__type":"LD","Var":"StartBtn"},{"__type":"ST","Var":"MotorRun","X":1}],"LRI":1,"RRI":2,"VLs":[],"CMT":"Start latch"}
```

| Key / `__type` | Meaning |
| :--- | :--- |
| `CLs` | List of cells in the rung |
| `VLs` | Vertical branch/wire segments |
| `LRI`, `RRI` | Left and right power-rail indices |
| `CMT` | Optional rung comment string |
| `__type: "LD"` | Contact (`Var`, optional `Not: true`, `X`, `Y`) |
| `__type: "ST"` | Coil (`Var`, optional `Not: true`, `S: true` Set, `RS: true` Reset, `X`, `Y`) |
| `__type: "F"` / `"FB"` | Function / Function Block (`Name`, `In` / `Out` pin lists, `PL`) |
| `__type: "PF"` / `"PRM"` | Power-flow pin (`Arg: "EN"`) / Parameter pin (`Arg`, `Var`, `Type`, `Ix`) |
| `__type: "HL"` | Horizontal wire cell |

## Structured Text and CXIL2

- **Structured Text (`<StructuredTextModel>`):** Verbatim IEC 61131-3 ST source is stored inside `<StructuredTextModel><Text>...</Text></StructuredTextModel>` with standard XML entity escaping (`&#xD;`, `&amp;`, `&lt;`).
- **CXIL2 (`*.cxil2`):** Plain-text Omron IEC/CXIL2 interface and system-variable declarations (`INTERFACE ... VAR ... END_VAR __VAR_SYSTEM ... __END_VAR`). Because `.cxil2` is not XML, it must never be routed to an XML parser.

## Variables and Data Types

Variable tables appear in three forms depending on controller generation and scope:

1. **Classic `<data><VariableGroup>` XML:** `<Variable>` attributes include `Name`, `DataTypeName`, `Address`, `Length`, `Retained`, `InitialValue`, `Comment`, `NetworkPublication`, `IsReadOnlyNetwork`, `Edge`, `IsControllerVariable`, `IsConstant`, and `Group` (`VAR_GLOBAL`, `VAR`, etc.).
2. **Direct `<Variables>` Root XML:** Used in auxiliary/HMI variable definitions.
3. **Modern `[SLWD version=1.0]` Text:** Tab-delimited line format:

```text
[SLWD version=1.0]
_EN=Variables
+GN=VAR_INPUT	GA=InputOutput	GVT=EdgeInputOutputGroup
++D=BOOL	N=Enable	Ord=0	RO=1	G=VAR_INPUT	Com=Enable command
++D=INT	N=Setpoint	Ord=1	G=VAR_INPUT
```

Parsers must verify `_EN=Variables` before extracting rows, as non-variable SLWD files (such as `_EN=It`) also exist. Observed `+GN=` groups include `VAR`, `VAR_GLOBAL`, `VAR_INPUT`, `VAR_OUTPUT`, `VAR_IN_OUT`, `VAR_EXTERNAL`, and `RETURN`.

**Data Types (`<data><DataType>`):** Nested `<DataType>` elements expose `Name`, `BaseType`, `ArrayType`, `Length`, `InitialValue`, `EnumValue`, `Comment`, `OffsetChannel`, `OffsetBit`, and `IsControllerDefinedType`. Filtering on `IsControllerDefinedType="false"` cleanly isolates user-defined types from built-in controller definitions.

## Hardware, Motion, Tasks, and 3D Scenes

- **EtherCAT Drives (`<Servo>`):** Exposes `VendorId`, `ProductCode`, `Revision`, `TypeName`, `DeviceName`, `Family`, `Model`, `Firmware`, and `<Address Value="..." />` across both Accurax G5 (`R88D-KN*`) and 1S-series (`R88D-1SN-ECT`) drives.
- **NX-Bus & Controller Racks:** Represented via `<CpuRack>`, `<CpuRackNXBusMaster>`, `<CpuRackNetworkData>`, `<TopologyInformation>`, and `<EipConnectionSetting>`.
- **Motion Axes:** Stored under `<data>` with `NexAxisGeneralSetting`, `NexAxisCount`, `NexAxisDynamics`, `NexAxisHoming`, and `NexAxisLimits`.
- **Task Scheduling:** Stored under `<data>` with `GeneralSettingsData`, `Programs`, `RefreshUnitIds`, and `TaskInterfaceVariables`.
- **3D Machine Models:** Presence of `.obj`/`.mtl`/`.extobj`/`.hulobj` assets alongside `MachineModelPersister.MachinePersistRootModel` indicates an inspectable 3D scene suitable for delegation to `smc2-3d-viewer`.

## NA-HMI Projects

Archives containing an Omron NA-series HMI include `DeviceHmiInfo`, `LocalisationResourcesModel`, `SecuritySettingsModel`, `ScaleTransformationModel`, `OperationLogModel`, `.xaml` layouts, embedded image assets (`.png`, `.gif`, `.jpg`), `CodeEditorModel` (VB.NET code-behind for `HmiPage|VisualBasicPage`), and JSON page definitions (`HmiPage|GraphicalPage`).

### Currently Decoded (`project.py`, `hmi_svg.py`)

- **Inventory (`HmiInventory`):** Tracks `present`, `devices`, `graphical_pages`, `vb_pages`, `vb_sources`, `alarms_count`, `recipes_count`, `data_logs_count`, `xaml_count`, `asset_count`, and parsed `screens`.
- **Screen Parsing (`_parse_hmi_screen` → `HmiScreen`):** Extracts `Name`, `PageIndex`, `Width`, `Height` (for unsized pages with `Width=None` / `Height=None`, computes logical bounds from positive-quadrant child controls plus a `12px` margin clamped to `[160, 2560] × [100, 1600]`, falling back to `1280×800` only when no positive controls exist), `PageType` (`page_type`), `BackgroundPage` (`background_page`), page-level `Events[]` (`events`), and `Background` (or `Fill`) converted to hex via `_color_to_hex()`. Non-visual entities (`AlarmGroup`, `SubAlarmGroup`, `GlobalEvents`, empty `Global Events` / `Group*`, and `0`-control screens without an explicit `PageType`) are excluded via `_is_visual_screen()`.
- **Recursive Controls (`_walk_hmi_controls` → `HmiControl`):** Walks nested `ChildControls[]` and `IagControls[]` accumulating parent `(Left, Top)` offsets (treating `Left=None`/`Top=None` as `0.0`), normalizing positive `(Width, Height)` (default `120×36`) while tracking `has_explicit_width` / `has_explicit_height`, parsing `RotationAngle` (`rotation_angle`, where NA-HMI stores unrotated `(Left, Top, Width, Height)` rotated around the control center `(Left + Width / 2, Top + Height / 2)` for orthogonal `±90°`/`270°` layouts), reading `Name`, `ResourceKey` (or `$type`), `Fill`/`Background`, `Stroke`/`BorderBrush`, `Expression`, `Variable.Name`, `TextOn`, `VisibilityLevel`, `AccessLevel`, `Events[]` (`HmiEvent` / `HmiAction`), `Animations[]` (`HmiAnimation`), and resolving `Text` / `TextOn` via `_resolve_hmi_text()` against the `LocalisationResourcesModel` string lookup table (`loc_map`, case-insensitive GUID lookup supporting both attribute `Key`/`Id`/`Name`/`Value`/`Text` and child `<Key>`/`<Value>` elements). `UUID_RE` / `is_uuid()` are exposed for downstream consumers to avoid displaying unresolved GUIDs.
- **Dual Color Decoding (`_color_to_hex`):** Handles hex strings (`#RGB` / `#RRGGBB`), legacy integer dicts (`{"c": int32}`), and WPF ARGB dicts (`{"A", "R", "G", "B", "ScA", "ScR", "ScG", "ScB", "ColorContext"}`).
- **VB.NET Code-Behind (`<CodeEditorModel>`):** For `HmiPage|VisualBasicPage` entities, extracts `<Text>` into `HmiInventory.vb_sources[page_name]` without logging raw source text.
- **SVG Wireframes (`hmi_svg.py`):** `_widget_kind()` classifies `resource_key` (or `name`) into `Triangle`, `Ellipse`, `Line`, `Button`, `Label`, `AlarmViewer`, `RecipeViewer`, `Trend`, `Indicator`, `DataDisplay`, `Container`, `Rectangle`, or `Control`, with ISA-101 fallback palettes (`_fallback_palette()`).

### Verified Anonymized NA-HMI Schemas

| Area | Format | Observed Keys / XML Elements |
| :--- | :--- | :--- |
| **Control bindings** | JSON (`ChildControls[]`, `IagControls[]`) | `Expression` (`str \| null`), `Variable` (`{Id, Name}`), `DataSet` (`{Id, Name}`), `Data` (`{pg}`), `DataType` (`{v}`), `Text`, `TextOn`, `VisibilityLevel`, `AccessLevel`, `ItemsSource`, `Animations[]` (`Expression`, `HorizontalExpression`, `VerticalExpression`, `Direction`, `DirectionOfFill`, `MaxFill`, `MinFill`, `MaxSize`, `MaxValue`, `OnColor`). |
| **Events & Actions** | JSON (`Events[]`) | Event keys: `Name`, `ResourceKey`, `ResourceVersion`, `PageElementIdentifier`, `Expression`, `isDefaultProperty`, `Actions[]`. Observed event `ResourceKey`s: `Omron.StandardEvents.Release`, `Click`, `SelectionChanged`, `Press`, `PageDisplayed`, `Omron.GlobalEvents.Condition`. Action keys: `Name`, `ResourceKey`, `ResourceVersion`, `PageElementIdentifier`, `isDefaultProperty`, `PageName`, `SubroutineName`, `VariableName` (`{Id, Name}`). Observed action `ResourceKey`s: `Omron.StandardActions.CallSubroutine`, `ShowPage`, `ClosePage`, `ResetVariable`, `Login`, `Logout`. |
| **HMI variable tables** | XML (`Variables\|MemoryVariables`, `Variables\|IagVariables`) | `<Variables><VariableGroup Attribute Name ViewType><Variable .../></VariableGroup></Variables>` with attributes `Address`, `Comment`, `DataTypeName`, `Edge`, `Group`, `Id`, `InitialValue`, `InitialValueArrayLength`, `IsConstant`, `IsControllerVariable`, `IsReadOnly`, `IsReadOnlyNetwork`, `Length`, `Name`, `NetworkPublication`, `Order`, `Retained`, `UpdateRate`. |
| **Device references** | XML (`DeviceReference\|InternalDevice`) | `<DeviceReferenceModel Id>` with `CommunicationDriverType`, `DeviceSeries`, `DeviceVendor`, `InternalDeviceId`, `NetworkNumber`, `NodeNumber`, `RoutePath`, `VariablesImported`, `userEventMappings`, and `<Device><Ports><HmiIOPort>` (`AccessPath`, `DataName`, `Group`, `IOPortID`, `SubIOPorts`, `VisibleAccessPath`, `VisibleName`, `address`, `comment`). |
| **VB.NET code-behind** | XML (`HmiPage\|VisualBasicPage`) | `<CodeEditorModel>` children: `CodingLanguageName` (`VBNET`), `HiddenHeader`, `HiddenFooter`, `Text`, `SerialData`, `SerialDeviceHmiId`, `SerialScaleData`. |
| **Alarms** | JSON (`AlarmGroup\|SubAlarmGroup`) | Top-level `Name`, `PageElementIdentifier`, `ResourceKey`, `ResourceVersion`, `isDefaultProperty`, `Alarms[]` (`Name`, `EventCode`, `Expression`, `Message`, `Details`, `DisplayPopupMessage`, `PageElementIdentifier`, `ResourceKey`, `ResourceVersion`). |
| **Recipes** | XML (`HmiRecipeTemplate\|`, `HmiRecipeInstances\|`) | `<RecipeTemplateModel><ingredients><IngredientTemplateModel>` (`DataTypeName`, `DefaultValue`, `Editable`, `IsEditable`, `IsVisible`, `MaxValue`, `MinValue`, `Name`, `SequenceNumber`, `UniqueId`, `Variable`, `VariableId`) and `<RecipeInstancesModel><recipeInstances><RecipeInstanceModel>` (`Name`, `SequenceNumber`, `UniqueId`, `ingredientInstances/KeyValueOfstringstring/{Key,Value}`). |
| **Data logging** | XML (`HmiDataSet\|`) | `<DataSetModel>` (`DatabasePeriod`, `DatabaseStartType`, `Expression`, `MaxNumberOfRecords`, `StartLoggingOnRuntime`, `StorageType`, `Target`, `TargetDevice`, `TimingType`, `UpdateRate`, `UpdateType`, `dataLoggingItems/DataLoggingItemModel/{VariableGuid,VariableName}`). |

### Not Yet Decoded

- Structured alarm, recipe, and data-log row tables (only counts are inventoried)
- NA-to-controller `DeviceReferenceModel` port mapping graphs

## NX-SL5x00 Safety Projects (`DeviceNes`)

Archives containing an Omron NX-SL5x00 Safety CPU (`DeviceNes`) bundle a mix of cleartext metadata XML, nested-ZIP `.xml` containers, and signed/binary companion blobs:

- **Manifest Feature Flags (`<ApplicationFeature>`):** Entries containing `"Safety"`, e.g. `Safety_SL5x00_V1_3` and `Safety_SL5x00_V1_4`.
- **`.oem` Entity Types:**
  - CIP Safety: `EipSafetyConnectionSettings`, `CipSafetyDevice`, `CipSafetyTarget` (`SafetyInfo.cip_safety_count`).
  - FSoE / Motion Safety: `SafetySlave`, `MotionSafetyMonitoring` (`SafetyInfo.fsoe_slave_count`).
- **Cleartext Config XML Roots:** `ConnectionSettingsModel`, `LogicalExchangeAdditionalModels`, `SimulationInitialValueSettingsModel`.
- **Nested-ZIP `.xml` Members:** Raw bytes starting with `PK\x03\x04` (`nested_zip`) — detected before UTF-8 decoding or XML parsing and counted in `SafetyInfo.nested_zip_xml_count`.
- **Binary Companion Blobs (`.bin`, `.meta`, `.model`):**
  - `.model` — `.NET BinaryFormatter` serialized payload (never deserialized).
  - `.meta` / `.bin` — custom binary header starting with `21 1D 30 85 6A FC 6F 07`.
- **Metadata-Only Handling Policy:** `open-smc2` inventories these items in `Smc2Project.safety` (`SafetyInfo`) and emits a non-fatal warning on `project.warnings`. Signed/binary safety logic is never decoded, deserialized, or modified.

## Defensive Parsing Guidelines

Real-world and early/generated `.smc2` archives can contain incomplete or malformed entries. Offline parsers should enforce four safeguards:

1. **Per-Member Fault Isolation:** Catch `xml.etree.ElementTree.ParseError`, `json.JSONDecodeError`, and bad-ZIP member errors individually per entry, append a structured non-fatal warning to `project.warnings`, and continue loading remaining sections.
2. **Tolerance for Empty/Missing Sections:** Treat 0-byte `.xml` members, missing `.manifest`/`.oem` files, or absent hardware/motion sections as normal empty states rather than fatal errors.
3. **Binary & Extensionless Skipping:** Skip extensionless UUID blobs and non-text IDE state files without attempting XML or UTF-8 decoding.
4. **Long-Path Resilience:** Surface clear `OSError` / `FileNotFoundError` diagnostics on Windows `MAX_PATH` violations when opening deeply nested archive paths.

### Safety & Decompression Bounds (`limits.py`)

To guard against ZIP-bomb and zlib-bomb inputs, `src/open_smc2/limits.py` defines pure-stdlib upper bounds enforced during archive loading (`load_smc2()`):

| Constant | Value | Scope |
| :--- | :--- | :--- |
| `MAX_DECOMPRESSED_BYTES` | `128 MiB` | Maximum bytes per ZIP member or zlib stream |
| `MAX_ZIP_TOTAL_BYTES` | `256 MiB` | Maximum cumulative uncompressed bytes across an archive |
| `MAX_ZIP_MEMBERS` | `10,000` | Maximum non-directory ZIP member count |
| `MAX_ZIP_DEPTH` | `3` | Maximum nested archive depth constant |

Helpers:
- `check_zip_limits(zf)` — rejects archives exceeding `max_members` or declared cumulative `info.file_size` (`max_total_bytes`), raising `ValueError`.
- `read_zip_member_bounded(zf, member_or_info, *, max_bytes=MAX_DECOMPRESSED_BYTES)` — reads `max_bytes + 1` bytes and raises `ValueError` if exceeded.
- `decompress_zlib_bounded(data, *, max_bytes=MAX_DECOMPRESSED_BYTES)` — uses `zlib.decompressobj().decompress(data, max_length=max_bytes + 1)` and raises `ValueError` if output exceeds `max_bytes` or `unconsumed_tail` remains.
- **Running Cumulative Tracking (`load_smc2()`):** Calls `check_zip_limits(zf)` before iterating members, reads each member via `read_zip_member_bounded(zf, info)`, increments `total_read += len(data)`, and raises `ValueError` if `total_read > MAX_ZIP_TOTAL_BYTES`.
