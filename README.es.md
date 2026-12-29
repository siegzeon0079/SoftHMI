# SoftHMI — HMI de Escritorio para Omron NJ301-1100 y Accurax G5

[![CI](https://github.com/siegzeon0079/SoftHMI/actions/workflows/ci.yml/badge.svg)](https://github.com/siegzeon0079/SoftHMI/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[English](README.md) | **Español**

HMI de escritorio independiente con PySide6 + PyQtGraph diseñada como alternativa de código abierto a Omron NA-Soft para una estación educativa de control de movimiento. **SoftHMI es principalmente una aplicación HMI**: se conecta a cualquier Omron NJ301-1100 que exponga variables globales CIP publicadas (`Publish Only`), por lo que las adiciones de lógica en el PLC (Ladder/ST) son mínimas y opcionales según las funciones que desee operar desde la HMI.
- **PLC:** Omron NJ301-1100 (Sysmac Studio v1.30 / v1.60)
- **Servodrive y Servomotor:** Omron Accurax G5 EtherCAT (`R88D-KN02H-ECT`) + `R88M-K20030H-BS2`
- **Protocolo:** Lectura/escritura simbólica EtherNet/IP CIP mediante `NativeCipTransport` sin dependencias externas (predeterminado, agrupación UCMM `0x0A`) u opcional `aphyt` ([requirements-aphyt.txt](requirements-aphyt.txt), GPLv2), seleccionable en **HMI Designer** o con `--backend aphyt`

> **Aviso de Seguridad y Garantía:** SoftHMI es una HMI de escritorio para educación y puesta en marcha en banco — **no** es un controlador de seguridad certificado (SIL/PL). Mantenga siempre circuitos de seguridad cableados (CN8 STO `SF1`/`SF2`, paro de emergencia físico E-Stop, límites por hardware) y límites seguros de torque (`60E0h`/`60E1h`) al operar hardware servo real. Consulte [SECURITY.md](SECURITY.md).

## Herramientas y Puntos de Entrada

| Herramienta / Punto de Entrada | Propósito | Guía |
| :--- | :--- | :--- |
| `main.py` (`SoftHMI.exe`) | HMI de escritorio principal (Simulación, EtherNet/IP CIP, FINS/UDP) | [Inicio Rápido](#1-inicio-rápido) |
| `usb_bench_main.py` (`SoftHMI-USB.exe`) | Banco independiente de diagnóstico USB Directo y FINS por USB (`NSX_CUSB`) | [docs/USB_BENCH.md](docs/USB_BENCH.md) |
| `smc2_utility_main.py` y `tools/smc2_tool.py` | GUI independiente de inspección `.smc2` (`SMC2 Utility`) y CLI offline | [tools/smc2/README.md](tools/smc2/README.md) · [docs/SMC2_TOOL.md](docs/SMC2_TOOL.md) |
| `smc2-3d-viewer` | Visor 3D web desacoplado para mallas y cinemática `.smc2` | [GitHub](https://github.com/siegzeon0079/smc2-3d-viewer) · [Demo en Vivo](https://siegzeon0079.github.io/smc2-3d-viewer/) |

---

## Capturas de Pantalla (Modo Simulación)

### Control de Movimiento y Mímico de Hardware en Vivo
![SoftHMI Motion Control](assets/screenshots/motion_control.png)

### Telemetría en Tiempo Real y Tendencia Multi-Eje
![SoftHMI Telemetry & Trends](assets/screenshots/telemetry_trends.png)

### Vista General Dinámica Multi-Eje
![SoftHMI Multi-Axis Overview](assets/screenshots/multi_axis_overview.png)

### Visualizador 3D de Etapa y Trayectoria Multi-Eje
![SoftHMI 3-Axis Stage Visualizer](assets/screenshots/stage_visualizer.png)

---

## 1. Inicio Rápido

### Opción A — Ejecutables Independientes para Windows (Sin Python)
Ejecute **`dist\SoftHMI.exe`** directamente (o **`dist\SoftHMI-Lite.exe`** sin Qt Designer incluido) para la HMI principal, y **`dist\SoftHMI-USB.exe`** para diagnóstico independiente USB Directo y FINS por USB.
- Coloque un archivo `main_window.ui` o `styles.qss` editado en la misma carpeta que `SoftHMI.exe` para personalizar la interfaz sin recompilar.
- La configuración y los presets de movimiento se guardan automáticamente en `softhmi_config.json` junto a `SoftHMI.exe`.
- Los registros CSV de telemetría se guardan en `logs\telemetry_*.csv`.

### Opción B — Entorno de Desarrollo Python
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py             # HMI Principal (Simulación / EtherNet/IP / FINS/UDP)
python usb_bench_main.py   # Utilidad Independiente USB Directo y FINS por USB
```

Edite el diseño visualmente en Qt Designer:
```powershell
.venv\Scripts\pyside6-designer.exe main_window.ui
```

---

## 2. Características y Seguridad
- **Dos Perfiles de Tags:**
  - `Test Ladder (Section0)` *(predeterminado)* — coincide con las variables de la escalera `Section0` en Sysmac Studio (`mc_en`, `startpg`, `Lock1`, `pwr_Status`, `Pwr_Bsy`, `pwr_homed`, `Hm_D`, `mv_D`, etc.).
  - `Standard (HMI_*)` — nomenclatura estructurada `HMI_Cmd_*` / `HMI_Param_*` / `HMI_Act_*` / `HMI_Sts_*`.
- **Selector de Modo de Conexión (`cbo_conn_mode`) y Modo Simulación:** Alterne entre `Simulation`, `EtherNet/IP (Native)` y `EtherNet/IP (aphyt)` directamente desde la barra superior (`chk_sim_mode` se mantiene sincronizado internamente por compatibilidad). El Modo Simulación ofrece física completa de movimiento sin conexión (`MC_Power`, `MC_Home`, `MC_Stop`, `MC_MoveJog`, `MC_MoveRelative`, estimación de torque y botones de inyección de fallas en la Pestaña 3).
- **Presets de Movimiento (`cbo_preset` / `btn_save_preset`):** Presets integrados incluyendo `Section0 Test (500k pls)` (`500000` distancia, `500000` velocidad = límite de `3,000 RPM`, `500` acel/decel, `0` jerk).
- **Escalamiento de Unidades de Ingeniería y Tope de Seguridad de 3,000 RPM:** Visualice y comande en `pls`, `mm`, `deg` o `rev` (predeterminado `1.0 pls/unit`, guardado por unidad en `softhmi_config.json`) transmitiendo siempre `pls` nativos al NJ301. Lecturas equivalentes en **RPM** junto a Velocidad Objetivo (`lbl_target_vel_rpm`) y Velocidad Actual (`lbl_actual_vel_rpm`) basadas en `Motor pls/rev` (`10,000` por defecto), con tope estricto de **3,000 RPM** para el motor `R88M-K20030H-BS2`.
- **Diseño Responsivo Sin Pantalla Completa:** La Pestaña 1 usa un `QScrollArea` (`scroll_motion`) para que los controles nunca se traslapen en ventanas compactas (`1024×720`) o en Modo Táctil.
- **Estudio HMI Designer (`HMI Designer`):** Editor integrado sin código (`hmi_designer.py`) para temas (`Dark Slate`, `Omron NA-Soft Blue`, `High-Contrast Light`, `Control Room Amber`), tamaño de fuente, Modo Táctil, visibilidad de paneles, orden de tarjetas 2×2, etiquetas personalizadas y widgets enlazados al PLC (`Pilot Lamp`, `Toggle Button`, `Momentary Button`, `Numeric Readout`). Incluye **Qt Designer (Avanzado)** + **Reload UI** con recarga automática al detectar cambios.
- **Mímico de Estado de Hardware en Vivo (`HardwareTopologyWidget`):** Muestra en tiempo real el PLC NJ301-1100 (`PWR/RUN/ERR/EIP`), EtherCAT (`ECAT OP/ERR`), display de 7 segmentos y LEDs del Accurax G5 (`--`/`bb`/`run`/`nrd`/`E.xx`, `MAIN/RDY/SVON/ALM/POT/NOT`), y el estado del motor `R88M-K20030H-BS2`.
- **Control de Movimiento, Barra de Recorrido y Modos de Posicionamiento:** Alterne entre **`Relative (MC_MoveRelative)`** y **`Absolute (MC_MoveAbsolute)`**, supervise la posición contra límites de software de `±5,000,000 pls` (`N_OT`/`P_OT`) en `AxisTravelBarWidget`, o ejecute rutinas en **Sequence & Teach**.
- **Visualización Industrial y Telemetría de Laboratorio:** `ServoMotorGaugeWidget` animado, lámparas piloto circulares, gráfica PyQtGraph de doble eje Y con **Pause Trend**, **Peak Hold** (Velocidad / RPM / Torque + Reset), **Export PNG**, reproducción sin conexión **Load CSV** con cursor interactivo, **Record CSV**, diagnósticos de Bloques de Función en la Pestaña 3, auditoría CIP **Verify PLC Tags** (`tag_audit_dialog.py`) y decodificador de `ErrorID` Omron (`error_codes.py`).
- **Pestaña Secuencia y Enseñanza (`Sequence & Teach`):** Cree rutinas multipaso (`Home`, `MoveRelative`, `Dwell`, `WaitTag` con timeout, `JumpIf` condicional), cargue **Recetas Demo** integradas (`Indexado 1 Eje`, `Pick & Place 3 Ejes`, `Ciclo de Resistencia`), **Teach Pos** desde la posición actual, ciclo único o **Loop**, y guardar/cargar recetas JSON (`sequence_runner.py`).
- **Auto-Importación `.smc2` y Visor NA-HMI (`Load .smc2` / `Load .smc2 Layout…` / `Drive Params`):** Extrae IP del controlador, nodo EtherCAT, escalamiento/límites de `MC_Axis000` y parámetros `Pn*` desde archivos `.smc2` (`smc2_reader.py`) y compara contra el drive en vivo vía `EC_CoESDORead` (`HMI_SDO_*`). Incluye también un visor opcional de pantallas NA-HMI de un solo archivo (`nahmi_loader.py`, `nahmi_canvas.py`) mediante **`Load .smc2 Layout…`** y una pestaña integrada **Pantallas HMI** en SMC2 Utility (`smc2_utility_main.py`) con filtrado de páginas visuales, disposición ortogonal `RotationAngle`, búsqueda en `LocalisationResourcesModel` y cero ejecución de VB.NET (`CallSubroutine` simulado de forma segura). Para inspección offline, exportación SVG Ladder y diff semántico, consulte [tools/smc2/README.md](tools/smc2/README.md).
- **Suite de Puesta en Marcha Accurax G5 EtherCAT (`R88D-KN02H-ECT`):** Incluye Escáner de Red EtherCAT (`drive_scanner_dialog.py`), escritura CoE SDO protegida para Ingeniero / Config (`4100h`) / Guardar en EEPROM (`1010:01`) / Restaurar Valores de Fábrica (`1011:01`), monitor CiA 402/STO e historial `10F3` (`drive_diag_dialog.py`), Modos de Operación / Límites Dinámicos de Torque / Backlash / Touch Probe, Asistente de Sintonización y Supresión de Vibración con tendencia `60F4h` de Error de Seguimiento (`tuning_dialog.py`), validación Motor-Drive + Encóder Absoluto `4102h` y Seguimiento de Mantenimiento Preventivo (`maintenance_dialog.py`). Referencia de hardware y cableado: [docs/HARDWARE_RESEARCH.md](docs/HARDWARE_RESEARCH.md).
- **Localización Inglés / Español (EN / ES):** Cambie en vivo entre English y Español en **HMI Designer** (`i18n.py`), traduciendo pestañas, controles, widgets personalizados, códigos de falla Omron/G5 y reportes HTML/Markdown exportados.
- **Herramientas Offline de Puesta en Marcha, Perfil y Laboratorio (Fase 9):**
  - **Asistente de Puesta en Marcha en Banco (`commissioning_dialog.py`):** Lista de 9 pasos (CN8 STO, freno 24 VDC, deshabilitación CN1 sin cable `3504=1` / `3400=0`, límites seguros de torque al 30% `60E0`/`60E1`, verificación en vivo y exportación Markdown).
  - **Vista Previa de Perfil de Movimiento (`profile_dialog.py`):** Calculadora previa de Posición / Velocidad (RPM) / Torque Inercial con 3 gráficas (Trapezoidal, Triangular, Curva-S) y alertas de `> 3,000 RPM` o sobre-torque.
  - **Prácticas de Laboratorio y Auto-Evaluador (`lab_exercises_dialog.py`):** 5 prácticas guiadas con evaluación en vivo (`PASS` / `PENDING`) y exportación EN/ES en Markdown/HTML.
  - **Auditoría de Seguridad `.smc2` Pre-Transferencia (`smc2_dialog.py`):** Verificación en la app de integridad, variables globales publicadas, riesgos en escalera y compatibilidad motor-drive (CLI/GUI offline: [tools/smc2/README.md](tools/smc2/README.md) · [docs/SMC2_TOOL.md](docs/SMC2_TOOL.md)).
- **Soporte Multi-Eje Dinámico (`MC_Axis000..N`):** Cambie de eje mediante `cbo_active_axis`, abra **All Axes...** (`MultiAxisOverviewDialog`) para ver tarjetas simultáneas de todos los ejes + **STOP ALL** / **SERVO OFF ALL**, visualice trayectorias en **Stage View...** (`StageVisualizerDialog`, vistas `Top X-Y` / `Side X-Z` / `Isometric 3D` con trayectoria planeada) y ejecute recetas multi-eje `SequenceStep(axis_id=...)`.
- **Diagnóstico FINS Integrado (`FinsDiagDialog`):** Consulte el modo CPU del NJ301 (`RUN`/`MONITOR`/`PROGRAM`), reloj del PLC, historial de errores y memoria `DM`/`CIO`/`WR`/`HR` por **Ethernet FINS/UDP** (`9600/UDP`) desde la Pestaña 3 (`FINS PLC`) en `SoftHMI.exe` sin bloquear la interfaz.
- **Utilidad USB Directa (`SoftHMI-USB.exe` / `usb_bench_main.py`):** Utilidad independiente en Windows para diagnóstico USB Directo y FINS por USB (`NSX_CUSB`), de solo lectura por defecto y desacoplada de `SoftHMI.exe`; consulte [docs/USB_BENCH.md](docs/USB_BENCH.md) y [tools/README.md](tools/README.md).
- **Historial Persistente de Alarmas y Reconocimiento:** Guarda alarmas en `logs/alarm_history.json` (`alarm_manager.py`), exporta CSV/JSON y exige **`Require Ack`** antes de `MC_Reset` cuando está habilitado.
- **Roles de Usuario y Empaquetado:** Alterne entre **`Operator`**, **`Instructor`** y **`Engineer`** desde la barra de herramientas (`user_roles.py`, con PINs configurables en **HMI Designer**). Use **Export Setup...** / **Import Setup...** para copiar configuraciones entre PCs de laboratorio, o ejecute `.\scripts\package_release.ps1` para generar `release\SoftHMI_Release_<fecha>.zip`.
- **Protecciones de Seguridad:**
  - Presione **`Esc`** en cualquier momento mientras esté conectado para `MC_Stop` inmediato.
  - La pérdida de foco de ventana (`WindowDeactivate`) libera automáticamente `HMI_Cmd_JogFwd` y `HMI_Cmd_JogRev`.
  - Watchdog del PLC (`HMI_Heartbeat` / `HMI_Sts_WdTrip`), limitación de recorrido en PLC (`HMI_Sts_TravelBlocked`), estado de E-Stop cableado (`HMI_Sts_EStop`) y verificación por relectura de parámetros (`PARAM`).

---

## 3. Configuración en Sysmac Studio v1.30 y Verificación Previa
1. Importe o pegue [sysmac_plc/TestLadder_GlobalVariables.tsv](sysmac_plc/TestLadder_GlobalVariables.tsv) en **Global Variables** con **Network Publish = `Publish Only`**.
2. Siga [sysmac_plc/Section0_Ladder_Guide.md](sysmac_plc/Section0_Ladder_Guide.md) para actualizar su escalera `Section0` (o use [sysmac_plc/HMI_Interface.st](sysmac_plc/HMI_Interface.st) en un POU ST periódico), compile (`F7`), transfiera al NJ301-1100 y pase a modo **RUN**.
3. Siga [sysmac_plc/Commissioning_Checklist.md](sysmac_plc/Commissioning_Checklist.md) y ejecute el verificador de solo lectura antes de abrir la HMI contra hardware real:
   ```powershell
   .venv\Scripts\python.exe tools\plc_tag_checker.py --ip 192.168.250.1 --profile "Test Ladder (Section0)" --backend native_cip
   ```

---

## 3b. Herramientas sin Conexión y de Diagnóstico (`tools/`, `SMC2 Utility`, `USB Bench`)

Para inspección offline de `.smc2`, exportación SVG de diagramas Ladder, auditoría de contrato de tags y diff semántico, use la GUI independiente `SMC2 Utility` (`python smc2_utility_main.py`) o la CLI `tools/smc2_tool.py` — consulte [tools/smc2/README.md](tools/smc2/README.md) y [docs/SMC2_TOOL.md](docs/SMC2_TOOL.md) (además de [la guía ST](docs/SMC2_ST_AGENT_GUIDE.md) y [la especificación LD](docs/SMC2_LADDER_SPEC.md)). Para diagnóstico USB Directo / `NSX_CUSB` (`usb_bench_main.py` / `tools/usb_direct_tool.py`), consulte [docs/USB_BENCH.md](docs/USB_BENCH.md); para el índice completo de CLIs (`plc_tag_checker.py`, `fins_diag_tool.py`), consulte [tools/README.md](tools/README.md). Conserve siempre los archivos `.smc2` originales y valide los resultados en Sysmac Studio (`F7`).

SoftHMI v1.8.0 agrega el inspector de solo lectura **Hardware y Topología de Rack**, con identidad del controlador, unidades del rack CPU, servos EtherCAT y ejes, además de exportaciones deterministas JSON y Markdown desde `SMC2 Utility`.

## 4. Pruebas y Recompilación de `SoftHMI.exe`
```powershell
# Linter y suite completa pytest (watchdogs de 30s por prueba / 180s total en tests/conftest.py + --durations=5)
.venv\Scripts\ruff.exe check .
$env:QT_QPA_PLATFORM='offscreen'
.venv\Scripts\python.exe -m pytest -q
# Ejecución paralela multinúcleo (requiere pytest-xdist de requirements-dev.txt)
# En equipos con pocos núcleos o alta carga, defina SOFTHMI_TEST_TIMEOUT=60 para evitar activar el watchdog de 30s por prueba.
.venv\Scripts\python.exe -m pytest -n auto --dist loadgroup -q
# Ajuste los watchdogs si es necesario: --test-timeout=60 --suite-timeout=300 (o 0 para desactivar)

# Recompilar dist\SoftHMI.exe, Lite o SoftHMI-USB.exe independiente (¡cierre cualquier exe abierto antes!)
.\scripts\build_exe.ps1
.\scripts\build_exe.ps1 -Lite
.\scripts\build_exe.ps1 -UsbBench

# Compilaciones onedir más rápidas para desarrollo (salida en carpeta; no usar para empaquetar lanzamientos)
.\scripts\build_exe.ps1 -Dev
.\scripts\build_exe.ps1 -Lite -Dev
.\scripts\build_exe.ps1 -UsbBench -Dev

# Empaquetar archivos de lanzamiento verificados en release\
.\scripts\package_release.ps1
.\scripts\package_release.ps1 -Lite
.\scripts\package_release.ps1 -UsbBench
```

`-Dev` genera `dist\SoftHMI\SoftHMI.exe`, `dist\SoftHMI-Lite\SoftHMI-Lite.exe` o `dist\SoftHMI-USB\SoftHMI-USB.exe`. Los comandos predeterminados siguen generando ejecutables de un solo archivo para empaquetar lanzamientos.

---

## 4b. Estructura del Repositorio
- `main.py`, `main_window.ui`, `styles.qss` — punto de entrada del HMI principal y diseño visual Qt Designer (`SoftHMI.exe`)
- `usb_bench_main.py` — utilidad independiente USB Directa y FINS por USB (`SoftHMI-USB.exe`, sin `pyqtgraph`/`numpy`/CIP; consulte [docs/USB_BENCH.md](docs/USB_BENCH.md))
- `smc2_utility_main.py` — GUI independiente de inspección `.smc2` (`SMC2 Utility`; consulte [tools/smc2/README.md](tools/smc2/README.md))
- [`src/`](src/) — módulos Python del HMI principal (transportes CIP/FINS/UDP, simulador de movimiento, diálogos PySide6, i18n, roles)
- [`src_usb/`](src_usb/) — módulos aislados USB Directo / G5 CN7 / `NSX_CUSB` (`usb_discovery.py`, `usb_transport.py`, `g5_usb_direct.py`, `plc_usb_direct.py`, `usb_direct_dialog.py`, `usb_direct_panels.py`, `winusb_installer.py`)
- [`tools/`](tools/README.md) — utilidades CLI independientes (`plc_tag_checker.py`, shim `smc2_tool.py` + paquete [`smc2/`](tools/smc2/README.md), `gen_f7_validation_samples.py`, `fins_diag_tool.py`, `usb_direct_tool.py`) y el módulo renderizador SVG Ladder `smc2_svg.py`
- [`sysmac_plc/`](sysmac_plc/README.md) — guías Ladder/ST de Sysmac Studio y tablas TSV `Publish Only`
- `SMC2 samples/` — archivos `.smc2` de referencia de Sysmac Studio
- [`scripts/`](scripts/build_exe.ps1) — scripts de compilación PyInstaller (`SoftHMI.spec`, `SoftHMI-USB.spec`, `build_exe.ps1`), `fetch_libwdi.py` y empaquetado (`package_release.ps1`)
- [`docs/`](docs/HARDWARE_RESEARCH.md) — `HARDWARE_RESEARCH.md`, `USB_BENCH.md`, `SMC2_TOOL.md`, `SMC2_LADDER_SPEC.md`, `SMC2_ST_AGENT_GUIDE.md`, `WINUSB_SETUP.md` y `TODO-full-history.md`
- `tests/` — suite `pytest` sin conexión (Modo Simulación + servidores locales simulados CIP/FINS/USB)
- [TODO.md](TODO.md) — hoja de ruta activa (solo IDs `T*`; nunca numeración heredada `Phase N`)
- [CHANGELOG.md](CHANGELOG.md) — historial de versiones
- [CONTRIBUTING.md](CONTRIBUTING.md) — guía de contribución y verificación PR

---

## 5. Licencia, Créditos, Aviso de IA y Marcas Registradas
- **Licencia:** [MIT License](LICENSE)
- **Avisos de Terceros:** [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) (`PySide6` LGPLv3, `pyqtgraph` MIT, `numpy` BSD-3-Clause; `aphyt` GPLv2 opcional y excluido mediante [requirements-aphyt.txt](requirements-aphyt.txt))
- **Seguridad y Política de Uso:** [SECURITY.md](SECURITY.md)

### Desarrollo Asistido por IA
SoftHMI fue diseñado, implementado, probado y documentado con la asistencia de herramientas de programación por IA bajo dirección, revisión y validación en banco por parte humana. Revise siempre el código y valide el comportamiento en Modo Simulación antes de operar hardware real.

### Créditos y Proyectos de Referencia
- **Componentes Base:** [PySide6](https://doc.qt.io/qtforpython-6/) (LGPLv3), [PyQtGraph](https://www.pyqtgraph.org/) (MIT), [NumPy](https://numpy.org/) (BSD-3-Clause) y [PyInstaller](https://pyinstaller.org/) (herramienta de empaquetado).
- **Referencia EtherNet/IP CIP:** [`aphyt`](https://github.com/aphyt/aphytcomm) de Joseph Ryan (GNU GPLv2, mantenido como extra opcional en [requirements-aphyt.txt](requirements-aphyt.txt)), consultado como referencia de compatibilidad CIP para Omron NJ/NX. El transporte predeterminado `NativeCipTransport` (`native_cip.py`) es una implementación independiente en Python puro con `socket` y `struct`.
- **Estándares y Documentación Consultada:** ODVA EtherNet/IP™ / CIP™, CiA 402 (CANopen sobre EtherCAT®), PLCopen Motion Control, Omron FINS y manuales Omron *W508* / *I576* (citados únicamente con fines de interoperabilidad; no se redistribuyen manuales ni drivers propietarios).

### Marcas Registradas y No Afiliación
SoftHMI es un proyecto educativo independiente de código abierto y **no** está afiliado, respaldado ni patrocinado por OMRON Corporation, Beckhoff Automation GmbH, Panasonic Corporation, ODVA, Inc., The Qt Company Ltd. ni Microsoft Corporation. **OMRON**, **SYSMAC**, **Sysmac Studio**, **NA-Soft**, **CX-Drive**, **Accurax G5** y **FINS** son marcas de OMRON Corporation; **EtherCAT®** es una marca registrada licenciada por Beckhoff Automation GmbH; **EtherNet/IP™** y **CIP™** son marcas de ODVA, Inc.; **MINAS** es marca de Panasonic Corporation; **Qt®** y **PySide** son marcas de The Qt Company Ltd.; **Windows®** es marca de Microsoft Corporation. Los modelos (`NJ301-1100`, `R88D-KN02H-ECT`, `R88M-K20030H-BS2`) se mencionan estrictamente para identificación técnica. Consulte [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
