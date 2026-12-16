"""Pure-Python English / Spanish (EN / ES) localization catalog for SoftHMI.

Zero Qt dependencies. Provides ``t(key, **kwargs)`` with automatic English
fallback, plus localized Omron NJ301 / Accurax G5 error tables and categories.
"""

from __future__ import annotations

from typing import Any

SUPPORTED_LANGUAGES: tuple[str, ...] = ("en", "es")
LANGUAGE_NAMES: dict[str, str] = {
    "en": "English",
    "es": "Español",
}

_ACTIVE_LANG: str = "en"


def normalize_language(lang: str | None) -> str:
    """Normalize a language code to ``'en'`` or ``'es'`` (default ``'en'``)."""
    raw = str(lang or "en").strip().lower()
    if raw.startswith("es"):
        return "es"
    return "en"


def get_language() -> str:
    """Return the active UI/report language (``'en'`` or ``'es'``)."""
    return _ACTIVE_LANG


def set_language(lang: str | None) -> str:
    """Set the active UI/report language and return the normalized code."""
    global _ACTIVE_LANG
    _ACTIVE_LANG = normalize_language(lang)
    return _ACTIVE_LANG


CATALOGS: dict[str, dict[str, str]] = {
    "en": {
        # Tabs
        "tab.motion": "Motion Control && Interlocks",
        "tab.telemetry": "Telemetry && Live Trend",
        "tab.diagnostics": "FB Diagnostics && Alarms",
        "tab.sequence": "Sequence && Teach",
        # Header & Connection
        "btn.connect": "Connect",
        "btn.disconnect": "Disconnect",
        "chk.sim_mode": "Simulation Mode",
        "conn.disconnected": "● DISCONNECTED",
        "conn.connected": "● CONNECTED",
        "conn.sim": "● SIMULATION MODE",
        "conn.error": "● ERROR",
        "btn.open_designer": "HMI Designer",
        "btn.reload_ui": "Reload UI",
        "btn.manage_axes": "Axes...",
        "btn.axis_overview": "All Axes...",
        "btn.stop_all_axes": "STOP ALL",
        "btn.usb_direct": "USB Direct",
        # Motion Tab
        "grp.axis_power": "Axis Power & Safety Interlocks",
        "grp.jog_control": "Manual Jog (MC_MoveJog)",
        "grp.move_relative": "Relative Move (MC_MoveRelative)",
        "grp.motion_status": "Live Axis Status & Pilot Lamps",
        "btn.servo_on": "SERVO ON (MC_Power)",
        "btn.servo_off": "SERVO OFF (MC_Power)",
        "btn.reset": "RESET FAULT (MC_Reset)",
        "btn.home": "HOME AXIS (MC_Home)",
        "btn.stop": "STOP (MC_Stop)",
        "btn.jog_fwd": "JOG + (FWD)",
        "btn.jog_rev": "JOG - (REV)",
        "btn.move_rel": "EXECUTE MOVE REL",
        "btn.profile_preview": "Profile Preview...",
        "btn.save_preset": "Save Preset",
        "sts.enabled": "ENABLED",
        "sts.disabled": "DISABLED",
        "sts.homed": "HOMED",
        "sts.not_homed": "NOT HOMED",
        "sts.busy": "BUSY",
        "sts.idle": "IDLE",
        # Telemetry Tab
        "btn.record_csv": "Record CSV",
        "btn.stop_recording": "Stop Recording",
        "sts.recorder_idle": "Recorder: IDLE",
        "btn.pause_trend": "Pause Trend",
        "btn.resume_trend": "Resume Trend",
        "chk.follow_err": "Follow Err (60F4)",
        "chk.all_axes_trend": "All Axes Vel",
        "btn.export_chart": "Export PNG",
        "btn.load_csv": "Load CSV",
        "btn.export_report": "Lab Report",
        "btn.reset_peaks": "Reset Peaks",
        "lbl.cursor_hint": "Cursor: hover over chart to inspect",
        # Diagnostics Tab
        "btn.verify_tags": "Verify PLC Tags",
        "btn.clear_log": "Clear Log",
        "btn.load_smc2": "Load .smc2...",
        "btn.drive_params": "Drive Params...",
        "btn.tag_watch": "Tag Watch...",
        "btn.scan_drives": "Scan Drives...",
        "btn.refresh_drive_io": "Refresh Drive I/O",
        "btn.drive_history": "Drive History (10F3)...",
        "btn.commissioning_wizard": "Bench Wizard",
        "btn.lab_exercises": "Lab Exercises",
        "chk.require_ack": "Require Ack before Reset",
        "btn.ack_selected": "Ack Selected",
        "btn.ack_all": "Ack All",
        "btn.export_alarms": "Export Alarms",
        "g5.warn_none": "G5 Warnings: None",
        "g5.sto_safe": "STO: SAFE",
        "g5.sto_active": "STO: ACTIVE",
        # Sequence Tab
        "btn.seq_add": "Add Step",
        "btn.seq_teach": "Teach Pos",
        "btn.seq_remove": "Remove Step",
        "btn.seq_run": "Run Sequence",
        "btn.seq_stop": "Stop Sequence",
        "btn.seq_save": "Save Recipe...",
        "btn.seq_load": "Load Recipe...",
        "btn.seq_demo": "Demo Recipes",
        "seq.demo.indexing_1axis": "Single-Axis Indexing (4-Step)",
        "seq.demo.pick_place_3axis": "3-Axis Pick & Place (X-Y-Z)",
        "seq.demo.endurance_cycle": "Endurance Back-and-Forth",
        "chk.seq_loop": "Loop Continuously",
        # Roles
        "role.operator": "Operator",
        "role.instructor": "Instructor",
        "role.engineer": "Engineer",
        "role.short.operator": "Oper",
        "role.short.instructor": "Inst",
        "role.short.engineer": "Eng",
        # Custom Painted Widgets
        "widget.fault": "FAULT",
        "widget.moving": "MOVING",
        "widget.servo_on": "SERVO ON",
        "widget.idle_off": "IDLE / OFF",
        "widget.torque": "TORQUE",
        "widget.spd": "SPD",
        "widget.offline": "OFFLINE",
        "widget.sim_run": "SIM RUN",
        "widget.alarm": "ALARM",
        "widget.ready_bb": "READY (bb)",
        "widget.not_ready": "NOT READY",
        "widget.fault_stop": "FAULT STOP",
        "widget.holding": "HOLDING",
        "widget.freewheel": "FREEWHEEL",
        "widget.awaiting_conn": "Awaiting connection",
        "widget.homed": "HOMED",
        "widget.unhomed": "UNHOMED",
        # Fault Banners
        "fault.normal": "SYSTEM NORMAL — NO ACTIVE FAULTS",
        "fault.estop": "E-STOP ACTIVE — HARDWIRED SAFETY CIRCUIT OPEN (release E-Stop, then MC_Reset)",
        "fault.axis_error": "AXIS ERROR",
        "fault.drive_fault": "G5 DRIVE FAULT",
        "fault.press_reset": "(Press RESET FAULT)",
        # Dialog Titles
        "dlg.designer.title": "SoftHMI Designer Studio",
        "dlg.role.title": "Switch User Role",
        "dlg.smc2.title": "Load Sysmac Studio Project (.smc2)",
        "dlg.drive_params.title": "Accurax G5 Servo Drive Parameters",
        "dlg.drive_scanner.title": "EtherCAT Servo Drive Scanner",
        "dlg.drive_diag.title": "Accurax G5 Diagnostics, Statuswords & 10F3 History",
        "dlg.tuning.title": "Accurax G5 Servo Tuning & Vibration Suppression Assistant",
        "dlg.maint.title": "Accurax G5 Preventive Maintenance & Absolute Encoder Setup",
        "dlg.axis.title": "Multi-Axis Manager (MC_Axis000..N)",
        "dlg.multi_axis.title": "Multi-Axis Live Overview & Control",
        "dlg.multi_axis.servo_off_all": "SERVO OFF ALL",
        "dlg.tag_watch.title": "Live PLC Tag Watch & Symbol Browser",
        "dlg.tag_audit.title": "CIP Tag Pre-Flight Audit",
        "dlg.commissioning.title": "Accurax G5 Bench Commissioning Wizard",
        "dlg.profile.title": "Motion Profile Calculator & Preview",
        "dlg.labs.title": "Classroom Lab Exercises & Auto-Grader",
        # Reports & Diffs
        "report.title": "SoftHMI Lab Report — {station}",
        "report.telemetry_peaks": "Telemetry Peaks & Scaling",
        "report.trend_heading": "Velocity & Torque Trend",
        "report.configured_axes": "Configured Axes",
        "report.sequence_recipe": "Sequence Recipe",
        "report.alarm_history": "Alarm & Event History",
        "report.maint_summary": "Preventive Maintenance Summary",
        "diff.title": "Accurax G5 Drive Parameter Diff Report",
        "diff.summary": "Summary",
        "diff.param_comparison": "Parameter Comparison",
        # Common Dialog Buttons
        "dlg.common.close": "Close",
        "dlg.common.cancel": "Cancel",
        "dlg.common.apply": "Apply",
        "dlg.common.export_csv": "Export CSV",
        # Role Switch Dialog
        "dlg.role.current": "Current Role:",
        "dlg.role.target": "Target Role:",
        "dlg.role.pin": "PIN:",
        "dlg.role.pin_placeholder": "Required when elevating role",
        "dlg.role.hint": "Operator: run motion & ack alarms.\nInstructor: + recipes, scaling, presets, ack policy.\nEngineer: + HMI Designer, .smc2 import, tag profiles.",
        # Drive Diagnostics Dialog
        "dlg.diag.refresh": "Refresh Status & History",
        "dlg.diag.error_reset": "Drive Error Reset (4107)",
        "dlg.diag.clear_history": "Clear History (2100)",
        "dlg.diag.merge_alarms": "Merge to Alarm Log",
        "dlg.diag.grp_io": "CiA 402 Status & CN1 / CN8 STO I/O",
        "dlg.diag.grp_tp": "Touch Probe / Latch (60B8–60BDh)",
        "dlg.diag.arm_tp1": "Arm TP1 (60B8)",
        "dlg.diag.sim_latch": "Sim: Trigger Latch",
        "dlg.diag.read_tp": "Read Latch",
        "dlg.diag.active_none": "Active Fault/Warning: None",
        "dlg.diag.col_slot": "Slot",
        "dlg.diag.col_code": "Code",
        "dlg.diag.col_severity": "Severity",
        "dlg.diag.col_desc": "Description",
        "dlg.diag.col_action": "Recommended Action",
        "dlg.diag.status_hint": "Click 'Refresh Status & History' while connected.",
        # Drive Scanner Dialog
        "dlg.scan.nodes": "Nodes:",
        "dlg.scan.start": "Scan Network",
        "dlg.scan.bind": "Bind to Active Axis",
        "dlg.scan.status_ready": "Ready. Connect in Simulation Mode or to NJ301 PLC to scan.",
        # Axis Dialog
        "dlg.axis.add": "Add Axis",
        "dlg.axis.remove": "Remove Selected",
        "dlg.axis.reset": "Reset Default",
        # SMC2 Import & Drive Params Dialogs
        "dlg.smc2.browse": "Load .smc2...",
        "dlg.smc2.motor_model": "Motor Model:",
        "dlg.smc2.apply": "Apply Selected to HMI",
        "dlg.smc2.open_params": "Open Drive Parameters",
        "dlg.smc2.audit": "Pre-Transfer Audit",
        "dlg.params.filter": "Filter Param / Description / Status...",
        "dlg.params.mismatches_only": "Changes / Mismatches only",
        "dlg.params.load_smc2": "Load .smc2",
        "dlg.params.read_live": "Read Live from Drive",
        "dlg.params.save_snap": "Save Snapshot...",
        "dlg.params.compare_snap": "Compare Snapshot / .smc2...",
        "dlg.params.export_diff": "Export Diff (.md)",
        "dlg.params.tuning": "Tuning Assistant...",
        "dlg.params.maint": "Maintenance / Abs Enc...",
        "dlg.params.write_selected": "Write Selected",
        "dlg.params.apply_config": "Apply Config (4100)",
        "dlg.params.save_eeprom": "Save to EEPROM (1010:01)",
        "dlg.params.restore_defaults": "Restore Defaults (1011:01)",
        "dlg.params.tab_params": "Parameters (CoE SDO)",
        "dlg.params.tab_mode_limits": "Mode, Torque & Limits",
        # Tag Watch & Tag Audit Dialogs
        "dlg.watch.refresh": "Refresh Symbols",
        "dlg.watch.add": "Add to Watch",
        "dlg.watch.remove": "Remove",
        "dlg.watch.write": "Write Value",
        "dlg.watch.toggle": "Toggle BOOL",
        "dlg.audit.rerun": "Re-Run Audit",
        # HMI Designer Dialog
        "dlg.designer.reset": "Reset Defaults",
        "dlg.designer.qt_designer": "Open Qt Designer",
        "dlg.designer.export_setup": "Export Setup...",
        "dlg.designer.import_setup": "Import Setup...",
        "dlg.designer.conn_backend": "PLC Transport Backend:",
        "dlg.designer.conn_backend_tip": "Select EtherNet/IP CIP driver (disconnect before changing).",
        "dlg.usb_direct.title": "Omron USB Direct Tool (PLC & G5)",
        "dlg.usb_direct.refresh": "Refresh USB",
        "dlg.usb_direct.probe": "Bench Probe",
        "dlg.usb_direct.disable_cn1": "Disable CN1 I/O (Bench)",
        "dlg.usb_direct.widen_fe": "Widen Following Error (6065h = 2097152)",
        "dlg.usb_direct.cn1_confirm_title": "Confirm CN1 I/O Disable (Bench Setup)",
        "dlg.usb_direct.cn1_confirm_body": (
            "This will backup current parameters, then write:\n"
            "• 3504h = 1 (Disable POT/NOT Error 38.0)\n"
            "• 3400h–3407h = 0 (Disable CN1 SI1–SI8)\n"
            "• 3410h = 0 (Disable CN1 Output 1 BKIR)\n"
            "• 1010:01 EEPROM Save + 4100h Config\n\n"
            "Safety Reminders:\n"
            "1. Keep CN8 STO jumper (or 24 VDC safety relay) installed.\n"
            "2. Release 24 VDC holding brake safely via bench supply.\n\n"
            "Proceed?"
        ),
        "dlg.usb_direct.cn1_power_cycle": "Cycle drive control power now for Attribute C changes to take effect.",
        "dlg.usb_direct.restore_snapshot": "Restore G5 Snapshot...",
        "dlg.usb_direct.restore_confirm_title": "Confirm G5 Snapshot Restore",
        "dlg.usb_direct.restore_confirm_body": (
            "Restore {count} parameters from '{name}' to the G5 drive and save to EEPROM?\n\n"
            "Ensure Servo is OFF before continuing."
        ),
        "dlg.usb_direct.cancel": "Cancel",
        "dlg.usb_direct.op_running": "Running: {op}...",
        "dlg.usb_direct.op_cancelled": "USB operation cancelled.",
        "dlg.usb_direct.auto_refresh": "Auto-Refresh USB (Hot-Plug)",
        "dlg.usb_direct.hotplug_detected": "USB device list updated ({count} detected).",
        "dlg.usb_direct.mock_bench": "Mock USB Bench (Sim)",
        "dlg.usb_direct.mock_bench_hint": "Mock USB Bench active: synthetic NJ301 (NSX_CUSB) + Accurax G5 (PTUsbDrvS7) — no physical hardware written.",
        "dlg.usb_direct.compare_smc2": "Compare .smc2 / Snapshot...",
        "dlg.usb_direct.diff_title": "G5 USB Parameter Diff Preview",
        "dlg.usb_direct.diff_summary": "Current Drive vs. {target} — Changed: {changed} | Added: {added} | Removed: {removed} | Match: {match}",
        "dlg.usb_direct.diff_changes_only": "Show Differences Only",
        "dlg.usb_direct.diff_export": "Export Diff (.md)",
        "dlg.usb_direct.diff_confirm_restore": "Confirm && Restore ({count})",
        "dlg.usb_direct.diff_col_current": "Current Drive",
        "dlg.usb_direct.diff_col_target": "Backup / .smc2",
        "dlg.usb_direct.tab_devices": "Devices && Presets",
        "dlg.usb_direct.tab_pn_editor": "G5 Pn* Editor",
        "dlg.usb_direct.pn_search": "Search Pn* / CoE / description...",
        "dlg.usb_direct.pn_read_all": "Read All Params",
        "dlg.usb_direct.pn_write_edited": "Write Edited",
        "dlg.usb_direct.pn_save_eeprom": "Save EEPROM (1010:01)",
        "dlg.usb_direct.pn_apply_config": "Apply Config (4100:00)",
        "dlg.usb_direct.pn_factory_restore": "Factory Restore (1011:01)",
        "dlg.usb_direct.pn_factory_confirm": "Restore ALL G5 parameters to factory defaults (1011:01) and save to EEPROM?\n\nEnsure Servo is OFF before continuing.",
        "btn.fins_diag": "FINS Info",
        "dlg.fins_diag.title": "Omron FINS/UDP PLC Diagnostics",
        "dlg.fins_diag.refresh": "Read CPU Status && Log",
        "dlg.fins_diag.read_mem": "Read Memory",
        "btn.stage_view": "Stage View...",
        "dlg.stage_viz.title": "3-Axis Stage && Trajectory Visualizer",
        "dlg.stage_viz.clear_trail": "Clear Trail",
    },
    "es": {
        # Tabs
        "tab.motion": "Control de Movimiento",
        "tab.telemetry": "Telemetría && Tendencia",
        "tab.diagnostics": "Diagnóstico && Alarmas",
        "tab.sequence": "Secuencia && Teach",
        # Header & Connection
        "btn.connect": "Conectar",
        "btn.disconnect": "Desconectar",
        "chk.sim_mode": "Modo Simulación",
        "conn.disconnected": "● DESCONECTADO",
        "conn.connected": "● CONECTADO",
        "conn.sim": "● MODO SIMULACIÓN",
        "conn.error": "● ERROR",
        "btn.open_designer": "Diseñador HMI",
        "btn.reload_ui": "Recargar UI",
        "btn.manage_axes": "Ejes...",
        "btn.axis_overview": "Todos Ejes...",
        "btn.stop_all_axes": "PARAR TODOS",
        "btn.usb_direct": "USB Directo",
        # Motion Tab
        "grp.axis_power": "Potencia del Eje e Interlocks",
        "grp.jog_control": "Jog Manual (MC_MoveJog)",
        "grp.move_relative": "Mov. Relativo (MC_MoveRelative)",
        "grp.motion_status": "Estado del Eje y Lámparas",
        "btn.servo_on": "SERVO ON (MC_Power)",
        "btn.servo_off": "SERVO OFF (MC_Power)",
        "btn.reset": "RESET FALLA (MC_Reset)",
        "btn.home": "ORIGEN (MC_Home)",
        "btn.stop": "PARO (MC_Stop)",
        "btn.jog_fwd": "JOG + (AVANCE)",
        "btn.jog_rev": "JOG - (REVERSA)",
        "btn.move_rel": "EJECUTAR MOV. REL",
        "btn.profile_preview": "Vista Previa Perfil...",
        "btn.save_preset": "Guardar Preset",
        "sts.enabled": "HABILITADO",
        "sts.disabled": "DESHABILITADO",
        "sts.homed": "EN ORIGEN",
        "sts.not_homed": "SIN ORIGEN",
        "sts.busy": "OCUPADO",
        "sts.idle": "INACTIVO",
        # Telemetry Tab
        "btn.record_csv": "Grabar CSV",
        "btn.stop_recording": "Detener Grabación",
        "sts.recorder_idle": "Grabador: INACTIVO",
        "btn.pause_trend": "Pausar Gráfica",
        "btn.resume_trend": "Reanudar Gráfica",
        "chk.follow_err": "Error Seg. (60F4)",
        "chk.all_axes_trend": "Vel. Todos Ejes",
        "btn.export_chart": "Exportar PNG",
        "btn.load_csv": "Cargar CSV",
        "btn.export_report": "Reporte Lab",
        "btn.reset_peaks": "Reiniciar Picos",
        "lbl.cursor_hint": "Cursor: pase sobre la gráfica para inspeccionar",
        # Diagnostics Tab
        "btn.verify_tags": "Verificar Tags",
        "btn.clear_log": "Limpiar Log",
        "btn.load_smc2": "Cargar .smc2...",
        "btn.drive_params": "Parám. Drive...",
        "btn.tag_watch": "Monitor Tags...",
        "btn.scan_drives": "Escanear Drives...",
        "btn.refresh_drive_io": "Refrescar E/S Drive",
        "btn.drive_history": "Historial Drive (10F3)...",
        "btn.commissioning_wizard": "Asistente Banco",
        "btn.lab_exercises": "Prácticas Lab",
        "chk.require_ack": "Req. Ack antes de Reset",
        "btn.ack_selected": "Ack Selección",
        "btn.ack_all": "Ack Todo",
        "btn.export_alarms": "Exportar Alarmas",
        "g5.warn_none": "Avisos G5: Ninguno",
        "g5.sto_safe": "STO: SEGURO",
        "g5.sto_active": "STO: ACTIVO",
        # Sequence Tab
        "btn.seq_add": "Agregar Paso",
        "btn.seq_teach": "Enseñar Pos",
        "btn.seq_remove": "Quitar Paso",
        "btn.seq_run": "Ejecutar Secuencia",
        "btn.seq_stop": "Detener Secuencia",
        "btn.seq_save": "Guardar Receta...",
        "btn.seq_load": "Cargar Receta...",
        "btn.seq_demo": "Recetas Demo",
        "seq.demo.indexing_1axis": "Indexado 1 Eje (4 Pasos)",
        "seq.demo.pick_place_3axis": "Pick & Place 3 Ejes (X-Y-Z)",
        "seq.demo.endurance_cycle": "Ciclo de Resistencia Ida y Vuelta",
        "chk.seq_loop": "Ciclo Continuo",
        # Roles
        "role.operator": "Operador",
        "role.instructor": "Instructor",
        "role.engineer": "Ingeniero",
        "role.short.operator": "Oper",
        "role.short.instructor": "Inst",
        "role.short.engineer": "Ing",
        # Custom Painted Widgets
        "widget.fault": "FALLA",
        "widget.moving": "EN MOV.",
        "widget.servo_on": "SERVO ON",
        "widget.idle_off": "REPOSO / OFF",
        "widget.torque": "TORQUE",
        "widget.spd": "VEL",
        "widget.offline": "SIN CONEXIÓN",
        "widget.sim_run": "SIM ACTIVO",
        "widget.alarm": "ALARMA",
        "widget.ready_bb": "LISTO (bb)",
        "widget.not_ready": "NO LISTO",
        "widget.fault_stop": "PARO FALLA",
        "widget.holding": "RETENIDO",
        "widget.freewheel": "LIBRE",
        "widget.awaiting_conn": "Esperando conexión",
        "widget.homed": "ORIGEN OK",
        "widget.unhomed": "SIN ORIGEN",
        # Fault Banners
        "fault.normal": "SISTEMA NORMAL — SIN FALLAS ACTIVAS",
        "fault.estop": "PARO DE EMERGENCIA ACTIVO — CIRCUITO DE SEGURIDAD ABIERTO (libere E-Stop y pulse MC_Reset)",
        "fault.axis_error": "ERROR DE EJE",
        "fault.drive_fault": "FALLA DRIVE G5",
        "fault.press_reset": "(Pulse RESET FALLA)",
        # Dialog Titles
        "dlg.designer.title": "Estudio Diseñador SoftHMI",
        "dlg.role.title": "Cambiar Rol de Usuario",
        "dlg.smc2.title": "Cargar Proyecto Sysmac Studio (.smc2)",
        "dlg.drive_params.title": "Parámetros Servo Drive Accurax G5",
        "dlg.drive_scanner.title": "Escáner de Red EtherCAT Accurax G5",
        "dlg.drive_diag.title": "Diagnóstico Accurax G5, Statuswords e Historial 10F3",
        "dlg.tuning.title": "Asistente de Ajuste y Supresión de Vibración Accurax G5",
        "dlg.maint.title": "Mantenimiento Preventivo y Encoder Absoluto Accurax G5",
        "dlg.axis.title": "Administrador Multi-Eje (MC_Axis000..N)",
        "dlg.multi_axis.title": "Vista General y Control Multi-Eje",
        "dlg.multi_axis.servo_off_all": "APAGAR TODOS SERVOS",
        "dlg.tag_watch.title": "Monitor de Tags PLC y Explorador de Símbolos",
        "dlg.tag_audit.title": "Auditoría Pre-Vuelo de Tags CIP",
        "dlg.commissioning.title": "Asistente de Puesta en Marcha Accurax G5",
        "dlg.profile.title": "Calculadora y Vista Previa de Perfil",
        "dlg.labs.title": "Prácticas de Laboratorio y Evaluación",
        # Reports & Diffs
        "report.title": "Informe de Laboratorio SoftHMI — {station}",
        "report.telemetry_peaks": "Picos de Telemetría y Escalamiento",
        "report.trend_heading": "Tendencia de Velocidad y Torque",
        "report.configured_axes": "Ejes Configurados",
        "report.sequence_recipe": "Receta de Secuencia",
        "report.alarm_history": "Historial de Alarmas y Eventos",
        "report.maint_summary": "Resumen de Mantenimiento Preventivo",
        "diff.title": "Informe de Diferencias de Parámetros Accurax G5",
        "diff.summary": "Resumen",
        "diff.param_comparison": "Comparación de Parámetros",
        # Common Dialog Buttons
        "dlg.common.close": "Cerrar",
        "dlg.common.cancel": "Cancelar",
        "dlg.common.apply": "Aplicar",
        "dlg.common.export_csv": "Exportar CSV",
        # Role Switch Dialog
        "dlg.role.current": "Rol Actual:",
        "dlg.role.target": "Rol Destino:",
        "dlg.role.pin": "PIN:",
        "dlg.role.pin_placeholder": "Requerido al elevar el rol",
        "dlg.role.hint": "Operador: ejecutar movimiento y reconocer alarmas.\nInstructor: + recetas, escala, presets y política de ack.\nIngeniero: + Diseñador HMI, importar .smc2 y perfiles.",
        # Drive Diagnostics Dialog
        "dlg.diag.refresh": "Refrescar Estado e Historial",
        "dlg.diag.error_reset": "Reset Error Drive (4107)",
        "dlg.diag.clear_history": "Limpiar Historial (2100)",
        "dlg.diag.merge_alarms": "Enviar a Alarmas",
        "dlg.diag.grp_io": "Estado CiA 402 y E/S CN1 / CN8 STO",
        "dlg.diag.grp_tp": "Touch Probe / Captura (60B8–60BDh)",
        "dlg.diag.arm_tp1": "Armar TP1 (60B8)",
        "dlg.diag.sim_latch": "Sim: Disparar Captura",
        "dlg.diag.read_tp": "Leer Captura",
        "dlg.diag.active_none": "Falla/Aviso Activo: Ninguno",
        "dlg.diag.col_slot": "Ranura",
        "dlg.diag.col_code": "Código",
        "dlg.diag.col_severity": "Severidad",
        "dlg.diag.col_desc": "Descripción",
        "dlg.diag.col_action": "Acción Recomendada",
        "dlg.diag.status_hint": "Pulse 'Refrescar Estado e Historial' estando conectado.",
        # Drive Scanner Dialog
        "dlg.scan.nodes": "Nodos:",
        "dlg.scan.start": "Escanear Red",
        "dlg.scan.bind": "Vincular al Eje Activo",
        "dlg.scan.status_ready": "Listo. Conéctese en Modo Simulación o al PLC NJ301 para escanear.",
        # Axis Dialog
        "dlg.axis.add": "Agregar Eje",
        "dlg.axis.remove": "Quitar Selección",
        "dlg.axis.reset": "Restablecer",
        # SMC2 Import & Drive Params Dialogs
        "dlg.smc2.browse": "Cargar .smc2...",
        "dlg.smc2.motor_model": "Modelo de Motor:",
        "dlg.smc2.apply": "Aplicar Selección al HMI",
        "dlg.smc2.open_params": "Abrir Parámetros Drive",
        "dlg.smc2.audit": "Auditoría Pre-Transferencia",
        "dlg.params.filter": "Filtrar Parám. / Descripción / Estado...",
        "dlg.params.mismatches_only": "Solo Cambios / Diferencias",
        "dlg.params.load_smc2": "Cargar .smc2",
        "dlg.params.read_live": "Leer en Vivo del Drive",
        "dlg.params.save_snap": "Guardar Captura...",
        "dlg.params.compare_snap": "Comparar Captura / .smc2...",
        "dlg.params.export_diff": "Exportar Diff (.md)",
        "dlg.params.tuning": "Asistente de Ajuste...",
        "dlg.params.maint": "Mantenimiento / Encoder Abs...",
        "dlg.params.write_selected": "Escribir Selección",
        "dlg.params.apply_config": "Aplicar Config (4100)",
        "dlg.params.save_eeprom": "Guardar EEPROM (1010:01)",
        "dlg.params.restore_defaults": "Valores de Fábrica (1011:01)",
        "dlg.params.tab_params": "Parámetros (CoE SDO)",
        "dlg.params.tab_mode_limits": "Modo, Torque y Límites",
        # Tag Watch & Tag Audit Dialogs
        "dlg.watch.refresh": "Refrescar Símbolos",
        "dlg.watch.add": "Agregar al Monitor",
        "dlg.watch.remove": "Quitar",
        "dlg.watch.write": "Escribir Valor",
        "dlg.watch.toggle": "Conmutar BOOL",
        "dlg.audit.rerun": "Re-ejecutar Auditoría",
        # HMI Designer Dialog
        "dlg.designer.reset": "Restablecer",
        "dlg.designer.qt_designer": "Abrir Qt Designer",
        "dlg.designer.export_setup": "Exportar Config...",
        "dlg.designer.import_setup": "Importar Config...",
        "dlg.designer.conn_backend": "Transporte PLC:",
        "dlg.designer.conn_backend_tip": "Seleccione el controlador EtherNet/IP CIP (desconecte antes de cambiar).",
        "dlg.usb_direct.title": "Herramienta USB Directo Omron (PLC y G5)",
        "dlg.usb_direct.refresh": "Refrescar USB",
        "dlg.usb_direct.probe": "Sondeo Banco",
        "dlg.usb_direct.disable_cn1": "Deshabilitar E/S CN1 (Banco)",
        "dlg.usb_direct.widen_fe": "Ampliar Error de Seguimiento (6065h = 2097152)",
        "dlg.usb_direct.cn1_confirm_title": "Confirmar Deshabilitación E/S CN1 (Banco)",
        "dlg.usb_direct.cn1_confirm_body": (
            "Esto respaldará los parámetros actuales y escribirá:\n"
            "• 3504h = 1 (Deshabilitar POT/NOT Error 38.0)\n"
            "• 3400h–3407h = 0 (Deshabilitar CN1 SI1–SI8)\n"
            "• 3410h = 0 (Deshabilitar Salida CN1 1 BKIR)\n"
            "• 1010:01 Guardar EEPROM + 4100h Config\n\n"
            "Recordatorios de Seguridad:\n"
            "1. Mantenga el puente CN8 STO (o relé de seguridad 24 VDC).\n"
            "2. Libere el freno de 24 VDC de forma segura.\n\n"
            "¿Continuar?"
        ),
        "dlg.usb_direct.cn1_power_cycle": "Reinicie la alimentación de control del drive para aplicar los cambios Atributo C.",
        "dlg.usb_direct.restore_snapshot": "Restaurar Respaldo G5...",
        "dlg.usb_direct.restore_confirm_title": "Confirmar Restauración G5",
        "dlg.usb_direct.restore_confirm_body": (
            "¿Restaurar {count} parámetros desde '{name}' al drive G5 y guardar en EEPROM?\n\n"
            "Asegúrese de que el Servo esté en OFF antes de continuar."
        ),
        "dlg.usb_direct.cancel": "Cancelar",
        "dlg.usb_direct.op_running": "Ejecutando: {op}...",
        "dlg.usb_direct.op_cancelled": "Operación USB cancelada.",
        "dlg.usb_direct.auto_refresh": "Auto-Refrescar USB (Hot-Plug)",
        "dlg.usb_direct.hotplug_detected": "Lista USB actualizada ({count} detectados).",
        "dlg.usb_direct.mock_bench": "Banco USB Simulado (Sim)",
        "dlg.usb_direct.mock_bench_hint": "Banco USB simulado activo: NJ301 (NSX_CUSB) + Accurax G5 (PTUsbDrvS7) sintéticos — sin escrituras a hardware real.",
        "dlg.usb_direct.compare_smc2": "Comparar .smc2 / Respaldo...",
        "dlg.usb_direct.diff_title": "Vista Previa de Diferencias de Parámetros G5",
        "dlg.usb_direct.diff_summary": "Drive Actual vs. {target} — Cambiados: {changed} | Nuevos: {added} | Eliminados: {removed} | Iguales: {match}",
        "dlg.usb_direct.diff_changes_only": "Mostrar Solo Diferencias",
        "dlg.usb_direct.diff_export": "Exportar Diferencias (.md)",
        "dlg.usb_direct.diff_confirm_restore": "Confirmar y Restaurar ({count})",
        "dlg.usb_direct.diff_col_current": "Drive Actual",
        "dlg.usb_direct.diff_col_target": "Respaldo / .smc2",
        "dlg.usb_direct.tab_devices": "Dispositivos y Presets",
        "dlg.usb_direct.tab_pn_editor": "Editor Pn* G5",
        "dlg.usb_direct.pn_search": "Buscar Pn* / CoE / descripción...",
        "dlg.usb_direct.pn_read_all": "Leer Todos",
        "dlg.usb_direct.pn_write_edited": "Escribir Editados",
        "dlg.usb_direct.pn_save_eeprom": "Guardar EEPROM (1010:01)",
        "dlg.usb_direct.pn_apply_config": "Aplicar Config (4100:00)",
        "dlg.usb_direct.pn_factory_restore": "Restaurar Fábrica (1011:01)",
        "dlg.usb_direct.pn_factory_confirm": "¿Restaurar TODOS los parámetros G5 a valores de fábrica (1011:01) y guardar en EEPROM?\n\nAsegúrese de que el Servo esté en OFF antes de continuar.",
        "btn.fins_diag": "FINS PLC",
        "dlg.fins_diag.title": "Diagnóstico PLC FINS/UDP Omron",
        "dlg.fins_diag.refresh": "Leer Estado CPU y Registro",
        "dlg.fins_diag.read_mem": "Leer Memoria",
        "btn.stage_view": "Vista Ejes...",
        "dlg.stage_viz.title": "Visualizador 3 Ejes y Trayectoria",
        "dlg.stage_viz.clear_trail": "Limpiar Traza",
    },
}


def t(key: str, lang: str | None = None, **kwargs: Any) -> str:
    """Translate ``key`` into ``lang`` (or active language), falling back to English."""
    target = normalize_language(lang if lang is not None else _ACTIVE_LANG)
    text = CATALOGS.get(target, {}).get(key)
    if text is None:
        text = CATALOGS["en"].get(key, key)
    if kwargs:
        try:
            return text.format(**kwargs)
        except Exception:
            return text
    return text


OMRON_ERROR_ES: dict[int, tuple[str, str]] = {
    0x5420: ("Servo OFF durante comando de movimiento", "Verifique Lock1 y MC_Power.Status en TRUE antes de mover."),
    0x5430: ("Límite de software excedido", "Haga Jog o Home dentro de límites y pulse RESET FALLA."),
    0x5431: ("Entrada de sobrerrecorrido de hardware activa (POT/NOT)", "Libere el límite físico y haga Jog hacia adentro."),
    0x5440: ("Desbordamiento de error de seguimiento", "Revise atasco mecánico, aceleración o ganancia servo."),
    0x5450: ("Velocidad comandada excede límite máximo", "Reduzca la velocidad objetivo debajo del límite del eje."),
    0x6420: ("Error de comunicación EtherCAT / esclavo", "Verifique cable CAT5e, alimentación y estado EtherCAT OP."),
    0x7420: ("Posición de origen no definida", "Ejecute MC_Home antes de posicionar en modo absoluto."),
    0x1100: ("Alarma G5 11.0 — Subtensión en fuente de control", "Verifique entrada 24 VDC / control en R88D-KN02H-ECT."),
    0x1300: ("Alarma G5 13.0 — Subtensión en potencia principal", "Verifique alimentación AC principal y circuito STO."),
    0x1400: ("Alarma G5 14.0 — Sobrecorriente detectada", "Inspeccione cableado U/V/W del motor y reinicie el drive."),
    0x1600: ("Alarma G5 16.0 — Sobrecarga de motor / drive", "Deje enfriar, reduzca carga/aceleración y reinicie."),
    0x2400: ("Alarma G5 24.0 — Desbordamiento de desviación", "Revise atasco mecánico, cable de encoder o límite de torque."),
    0x3800: ("Alarma G5 38.0 — Entrada de prohibición (POT/NOT)", "Verifique sensores de límite y polaridad en CN1."),
}

G5_SUB_ERROR_ES: dict[tuple[int, int], tuple[str, str]] = {
    (11, 0): ("Error G5 11.0 — Subtensión de alimentación de control", "Verifique entrada de control 24 VDC / 200 VAC."),
    (12, 0): ("Error G5 12.0 — Sobretensión", "Verifique voltaje AC principal y resistencia regenerativa."),
    (13, 0): ("Error G5 13.0 — Subtensión de potencia principal (P-N)", "Verifique alimentación AC y contactor."),
    (14, 0): ("Error G5 14.0 — Sobrecorriente", "Revise cortocircuitos en U/V/W y reinicie alimentación."),
    (16, 0): ("Error G5 16.0 — Sobrecarga (enfriamiento 10 s)", "Reduzca carga/aceleración, espere 10 s y reinicie."),
    (21, 0): ("Error G5 21.0 — Desconexión de comunicación de encoder", "Verifique conector CN2 R88A-CRKA*."),
    (24, 0): ("Error G5 24.0 — Desbordamiento de desviación de posición", "Revise atasco mecánico, ganancias o límite de torque."),
    (27, 7): ("Error G5 27.7 — Datos de posición inicializados", "Cicle alimentación de control o ejecute reset de falla."),
    (30, 0): ("Error G5 30.0 — Entrada de seguridad (STO)", "Verifique puente CN8 o relé de seguridad SF1/SF2."),
    (38, 0): ("Error G5 38.0 — Prohibición de giro POT/NOT", "Verifique cableado POT/NOT en CN1 o 3504 hex = 1."),
    (40, 0): ("Error G5 40.0 — Sistema de encoder absoluto caído", "Reemplace batería R88A-BAT01G y configure encoder."),
    (83, 3): ("Error G5 83.3 — Error de sincronización EtherCAT", "Revise cables EtherCAT y sincronización DC."),
    (88, 0): ("Error G5 88.0 — Error de dirección de nodo", "Ajuste selectores rotativos entre 00 y 99."),
    (88, 2): ("Error G5 88.2 — Interrupción de enlace EtherCAT", "Inspeccione cableado EtherCAT y conectores RJ45."),
    (91, 1): ("Error G5 91.1 — Error de comando", "Verifique método de homing (6098h) o modo (6060h)."),
}

G5_CATEGORY_ES: dict[str, str] = {
    "Basic": "Básico",
    "Tuning": "Ajuste",
    "Gain": "Ganancia",
    "Position": "Posición",
    "Speed": "Velocidad",
    "Limits": "Límites",
    "I/O": "E/S",
    "Power": "Potencia",
    "Torque": "Torque",
    "CiA-402": "CiA-402",
    "Other": "Otro",
}
