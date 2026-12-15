"""SoftHMI desktop application for Omron NJ301-1100 + Accurax G5 training station.

Loads ``main_window.ui`` at runtime via ``QUiLoader`` so layout changes made in
Qt Designer (``pyside6-designer``) take effect immediately without regenerating Python code.
"""

from __future__ import annotations

import copy
import logging
import csv
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO, TypeVar

import pyqtgraph as pg
import shiboken6
from PySide6.QtCore import QEvent, QFile, QFileSystemWatcher, QIODevice, QObject, QSize, Qt, Slot
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLCDNumber,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStatusBar,
    QTableWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from alarm_manager import AlarmHistoryManager
from axis_manager import axis_configs_from_smc2
from app_logging import install_exception_hooks, log_session_banner, setup_logging
from app_paths import bundled_resource_path, resource_path, writable_app_dir  # noqa: F401
from commissioning_dialog import CommissioningWizardDialog
from commissioning_wizard import CommissioningState
from config_manager import DEFAULT_CARD_ORDER, DEFAULT_UI_CUSTOMIZATION, ConfigManager
from designer_launcher import ensure_editable_ui_files, find_designer_executable, launch_designer
from drive_diag_dialog import DriveDiagDialog
from drive_scanner import DriveScanResult
from drive_scanner_dialog import DriveScannerDialog
from error_codes import decode_error_id, decode_g5_warning
from g5_catalog import CIA402_MODES, G5_MAGIC_CLEAR_HISTORY, G5_MAGIC_ERROR_RESET
from g5_decoders import DiagHistoryEntry, decode_cia402_statusword, decode_g5_digital_inputs
from hmi_designer import CUSTOMIZABLE_LABELS, HmiDesignerDialog, generate_theme_qss
from hmi_widgets import AxisTravelBarWidget, HardwareTopologyWidget, ServoMotorGaugeWidget
from i18n import get_language, normalize_language, set_language, t
from lab_exercises import LabSessionTracker
from lab_exercises_dialog import LabExercisesDialog
from maintenance_dialog import MaintenanceDialog
from maintenance_tracker import DriveMaintenanceRecord, is_absolute_motor
from plc_worker import DEFAULT_TAG_PROFILE, MotionSimulator, PlcWorker, TelemetrySnapshot
from profile_dialog import MotionProfileDialog
from smc2_dialog import DriveParamsDialog, Smc2ImportDialog
from tag_watch_dialog import TagWatchDialog
from tuning_dialog import TuningAssistantDialog
from smc2_reader import (
    ServoDriveInfo,
    ServoParam,
    Smc2Summary,
    lookup_g5_param,
    pn_to_coe,
    read_smc2,
)
from ui_admin import AdminMixin
from ui_axis import AxisControlMixin
from ui_constants import MAX_ALARM_ROWS, TREND_HISTORY_POINTS
from ui_diagnostics import DiagnosticsMixin
from ui_motion import MotionControlMixin
from ui_sequence import SequenceTabMixin
from ui_telemetry import TelemetryToolsMixin
from sequence_runner import (
    BUILTIN_SNAPSHOT_ALIASES,
    DEFAULT_SEQUENCE,
    SequenceRunner,
    SequenceStep,
)
from unit_scaler import DEFAULT_PULSES_PER_REV, DEFAULT_SCALES_BY_UNIT, UnitScaler
from user_roles import (
    DEFAULT_ENGINEER_PIN,
    DEFAULT_INSTRUCTOR_PIN,
    ROLE_ENGINEER,
    ROLE_OPERATOR,
    VALID_ROLES,
    get_permissions,
    get_role_label,
    get_role_short_label,
    hash_pin,
)

TWidget = TypeVar("TWidget", bound=QWidget)




class SoftHMIController(
    AxisControlMixin,
    MotionControlMixin,
    DiagnosticsMixin,
    TelemetryToolsMixin,
    SequenceTabMixin,
    AdminMixin,
    QObject,
):
    """Binds Qt Designer widgets to PlcWorker, ServoMotorGaugeWidget, and PyQtGraph."""

    def __init__(
        self,
        save_on_exit: bool = True,
        config_path: Path | None = None,
        alarm_history_path: Path | None = None,
    ) -> None:
        super().__init__()
        self.worker: PlcWorker | None = None
        self._save_on_exit = save_on_exit
        self._start_monotonic = time.monotonic()
        self._last_fault_active = False
        self._last_estop_active = False
        self._pending_toggle_writes: dict[str, tuple[bool, float]] = {}
        self._shutting_down: bool = False
        self._orphan_workers: list[PlcWorker] = []

        cfg_file = config_path or (writable_app_dir() / "softhmi_config.json")
        self._config_mgr = ConfigManager(cfg_file)
        self._config = self._config_mgr.load()
        self._active_axis_id: str = str(self._config.get("active_axis_id", "MC_Axis000"))
        active_ax = self._get_active_axis_dict()
        init_unit = str(active_ax.get("display_unit", self._config.get("display_unit", "pls")))
        scales_map = active_ax.get("scales_by_unit", self._config.get("scales_by_unit", DEFAULT_SCALES_BY_UNIT))
        init_scale = float(scales_map.get(init_unit, 1.0))
        init_ppr = float(active_ax.get("pulses_per_rev", self._config.get("pulses_per_rev", DEFAULT_PULSES_PER_REV)))
        self._scaler = UnitScaler(init_unit, init_scale, init_ppr)
        self._last_snapshot: TelemetrySnapshot | None = None
        self._conn_state = "disconnected"
        self._default_labels: dict[str, str] = {}
        self._custom_widget_refs: list[dict[str, Any]] = []
        self._designer_dialog: HmiDesignerDialog | None = None
        self._smc2_summary: Smc2Summary | None = None
        self._drive_params_dialog: DriveParamsDialog | None = None
        self._tag_watch_dialog: TagWatchDialog | None = None
        self._drive_scanner_dialog: DriveScannerDialog | None = None
        self._drive_diag_dialog: DriveDiagDialog | None = None
        self._tuning_dialog: TuningAssistantDialog | None = None
        self._maintenance_dialog: MaintenanceDialog | None = None
        self._commissioning_dialog: CommissioningWizardDialog | None = None
        self._commissioning_state = CommissioningState()
        self._profile_dialog: MotionProfileDialog | None = None
        self._lab_tracker = LabSessionTracker()
        self._lab_dialog: LabExercisesDialog | None = None
        self._last_maint_ts: float | None = None
        self._last_maint_servo_on: bool = False
        self._watch_tags: list[str] = list(self._config.get("watch_tags", []))
        smc2_cfg = self._config.get("smc2_project", {})
        self._travel_limit_pls: float = max(
            1.0,
            float(active_ax.get("travel_limit_pls", smc2_cfg.get("travel_limit_pls", MotionSimulator.SOFT_LIMIT_UNITS)) or MotionSimulator.SOFT_LIMIT_UNITS),
        )
        self._ui_watcher = QFileSystemWatcher(self)
        self._ui_watcher.fileChanged.connect(self._on_external_ui_changed)

        self._csv_file: TextIO | None = None
        self._csv_writer: Any = None
        self._csv_path: Path | None = None
        self._csv_rows = 0

        self._time_buf: deque[float] = deque(maxlen=TREND_HISTORY_POINTS)
        self._vel_buf: deque[float] = deque(maxlen=TREND_HISTORY_POINTS)
        self._torque_buf: deque[float] = deque(maxlen=TREND_HISTORY_POINTS)
        self._follow_err_buf: deque[float] = deque(maxlen=TREND_HISTORY_POINTS)
        self._trend_paused: bool = False
        self._peak_vel_pls: float = 0.0
        self._peak_torque: float = 0.0
        self._peak_follow_err_pls: float = 0.0

        self._seq_runner = SequenceRunner()
        self._seq_steps: list[SequenceStep] = [SequenceStep.from_dict(s.to_dict()) for s in DEFAULT_SEQUENCE]
        op_lock = self._config.get("operator_lock", {})
        ur_cfg = self._config.get("user_roles", {})
        role_raw = str(ur_cfg.get("active_role", "")).lower()
        if role_raw not in VALID_ROLES:
            role_raw = ROLE_OPERATOR if bool(op_lock.get("enabled", False)) else ROLE_ENGINEER
        self._active_role: str = role_raw
        self._operator_locked: bool = self._active_role == ROLE_OPERATOR

        self._alarm_mgr = AlarmHistoryManager(
            file_path=alarm_history_path or (writable_app_dir() / "logs" / "alarm_history.json"),
            max_rows=MAX_ALARM_ROWS,
            persist=(save_on_exit or alarm_history_path is not None),
        )
        if save_on_exit or alarm_history_path is not None:
            self._alarm_mgr.load()

        ui_fallback_warning: str | None = None
        self.window = self._load_ui()
        try:
            self._bind_widgets()
        except LookupError as exc:
            bundled_ui = bundled_resource_path("main_window.ui")
            if getattr(sys, "frozen", False) and resource_path("main_window.ui") != bundled_ui:
                if shiboken6.isValid(self.window):
                    self.window.close()
                    self.window.deleteLater()
                self.window = self._load_ui(bundled_ui)
                self._bind_widgets()
                ui_fallback_warning = (
                    f"Side-by-side main_window.ui is outdated ({exc}); loaded built-in UI."
                )
            else:
                raise

        self._apply_stylesheet()
        self._capture_default_labels()
        self._apply_icons()
        self._setup_hw_topology()
        self._setup_travel_bar()
        self._setup_motor_gauge()
        self._setup_trend_chart()
        self._setup_alarm_table()
        self._setup_sequence_table()
        self._load_config_into_ui()
        self.apply_ui_customization(
            self._config.get("ui_customization", DEFAULT_UI_CUSTOMIZATION),
            persist=False,
        )
        self.apply_language(str(self._config.get("language", "en")), persist=False)
        self._connect_signals()
        self.set_user_role(self._active_role, persist=False)

        self._esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.window)
        self._esc_shortcut.activated.connect(self._on_escape_stop)

        self.window.installEventFilter(self)
        self._sync_sim_mode_ui(self.chk_sim_mode.isChecked())
        self._set_motion_controls_enabled(False)
        self._set_status_pill("disconnected", "● DISCONNECTED")
        self._refresh_hw_topology_offline()
        if ui_fallback_warning:
            self._append_alarm("WARN", "UI", ui_fallback_warning)
        self._append_alarm("INFO", "HMI", "SoftHMI initialized. Press ESC anytime for instant MC_Stop.")
        self.statusbar.showMessage("Ready. Enable Simulation Mode or enter NJ301 IP and click Connect.")

    def _load_ui(self, ui_path: Path | None = None) -> QMainWindow:
        resolved_path = ui_path or resource_path("main_window.ui")
        loader = QUiLoader()
        ui_file = QFile(str(resolved_path))
        if not ui_file.open(QIODevice.OpenModeFlag.ReadOnly):
            raise RuntimeError(f"Failed to open UI file: {resolved_path} ({ui_file.errorString()})")
        try:
            loaded = loader.load(ui_file)
        finally:
            ui_file.close()

        if not isinstance(loaded, QMainWindow):
            raise RuntimeError(
                f"Expected QMainWindow root in {resolved_path}, got {type(loaded).__name__}"
            )
        return loaded

    def _apply_stylesheet(self) -> None:
        qss_path = resource_path("styles.qss")
        base_qss = qss_path.read_text(encoding="utf-8") if qss_path.exists() else ""
        ui_cfg = self._config.get("ui_customization", DEFAULT_UI_CUSTOMIZATION)
        themed_qss = generate_theme_qss(
            base_qss,
            theme_name=str(ui_cfg.get("theme", "Dark Slate (Default)")),
            font_size=int(ui_cfg.get("font_size", 13)),
            touch_mode=bool(ui_cfg.get("touch_mode", False)),
        )
        self.window.setStyleSheet(themed_qss)

    def _get(self, cls: type[TWidget], object_name: str) -> TWidget:
        widget = self.window.findChild(cls, object_name)
        if widget is None:
            raise LookupError(f"Required widget '{object_name}' ({cls.__name__}) not found in main_window.ui")
        return widget

    def _bind_widgets(self) -> None:
        # Header
        self.lbl_app_title = self._get(QLabel, "lbl_app_title")
        self.cbo_tag_profile = self._get(QComboBox, "cbo_tag_profile")
        self.line_plc_ip = self._get(QLineEdit, "line_plc_ip")
        self.chk_sim_mode = self._get(QCheckBox, "chk_sim_mode")
        self.btn_connect = self._get(QPushButton, "btn_connect")
        self.lbl_conn_status = self._get(QLabel, "lbl_conn_status")
        self.lbl_fault_banner = self._get(QLabel, "lbl_fault_banner")
        self.cbo_display_unit = self._get(QComboBox, "cbo_display_unit")
        self.spin_pulses_per_unit = self._get(QDoubleSpinBox, "spin_pulses_per_unit")
        self.spin_pulses_per_rev = self._get(QDoubleSpinBox, "spin_pulses_per_rev")
        self.lbl_scale_hint = self._get(QLabel, "lbl_scale_hint")
        self.btn_open_designer = self._get(QPushButton, "btn_open_designer")
        self.btn_reload_ui = self._get(QPushButton, "btn_reload_ui")
        self.btn_operator_lock = self._get(QPushButton, "btn_operator_lock")
        self.frame_axis_bar = self._get(QFrame, "frame_axis_bar")
        self.cbo_active_axis = self._get(QComboBox, "cbo_active_axis")
        self.lbl_axis_summary = self._get(QLabel, "lbl_axis_summary")
        self.btn_manage_axes = self._get(QPushButton, "btn_manage_axes")
        self.frame_hw_status = self._get(QFrame, "frame_hw_status")

        # Tab 1: Motion Control & Interlocks
        self.tab_motion = self._get(QWidget, "tab_motion")
        self.motion_grid_host = (
            self.window.findChild(QWidget, "scroll_motion_contents") or self.tab_motion
        )
        self.grp_axis_power = self._get(QGroupBox, "grp_axis_power")
        self.grp_jog_control = self._get(QGroupBox, "grp_jog_control")
        self.grp_move_relative = self._get(QGroupBox, "grp_move_relative")
        self.grp_motion_status = self._get(QGroupBox, "grp_motion_status")
        grp_cw = self.window.findChild(QGroupBox, "grp_custom_widgets")
        if grp_cw is None:
            grp_cw = QGroupBox("Custom Station Controls", self.motion_grid_host)
            grp_cw.setObjectName("grp_custom_widgets")
            grp_cw.setLayout(QGridLayout(grp_cw))
            grid = self.motion_grid_host.layout()
            if isinstance(grid, QGridLayout):
                grid.addWidget(grp_cw, 3, 0, 1, 2)
        self.grp_custom_widgets = grp_cw
        self.btn_mc_enable = self._get(QPushButton, "btn_mc_enable")
        self.btn_start_pg = self._get(QPushButton, "btn_start_pg")
        self.btn_servo_on = self._get(QPushButton, "btn_servo_on")
        self.btn_reset = self._get(QPushButton, "btn_reset")
        self.btn_home = self._get(QPushButton, "btn_home")
        self.btn_stop = self._get(QPushButton, "btn_stop")
        self.btn_jog_fwd = self._get(QPushButton, "btn_jog_fwd")
        self.btn_jog_rev = self._get(QPushButton, "btn_jog_rev")
        self.cbo_preset = self._get(QComboBox, "cbo_preset")
        self.btn_save_preset = self._get(QPushButton, "btn_save_preset")
        self.lbl_target_pos = self._get(QLabel, "lbl_target_pos")
        self.cbo_move_mode = self._get(QComboBox, "cbo_move_mode")
        self.spin_target_pos = self._get(QDoubleSpinBox, "spin_target_pos")
        self.spin_target_vel = self._get(QDoubleSpinBox, "spin_target_vel")
        self.lbl_target_vel_rpm = self._get(QLabel, "lbl_target_vel_rpm")
        self.lbl_accel = self._get(QLabel, "lbl_accel")
        self.spin_accel = self._get(QDoubleSpinBox, "spin_accel")
        self.lbl_decel = self._get(QLabel, "lbl_decel")
        self.spin_decel = self._get(QDoubleSpinBox, "spin_decel")
        self.lbl_jerk = self._get(QLabel, "lbl_jerk")
        self.spin_jerk = self._get(QDoubleSpinBox, "spin_jerk")
        self.btn_move_rel = self._get(QPushButton, "btn_move_rel")
        self.btn_profile_preview = self._get(QPushButton, "btn_profile_preview")
        self.frame_travel_bar = self._get(QFrame, "frame_travel_bar")

        # Pilot Lamps
        self.led_mc_en = self._get(QLabel, "led_mc_en")
        self.led_drv_ready = self._get(QLabel, "led_drv_ready")
        self.led_lock1 = self._get(QLabel, "led_lock1")
        self.led_pwr_status = self._get(QLabel, "led_pwr_status")
        self.led_home_done = self._get(QLabel, "led_home_done")
        self.led_move_done = self._get(QLabel, "led_move_done")
        self.led_axis_busy = self._get(QLabel, "led_axis_busy")
        self.led_axis_fault = self._get(QLabel, "led_axis_fault")

        # Quick Status Labels
        self.lbl_sts_servo = self._get(QLabel, "lbl_sts_servo")
        self.lbl_sts_homed = self._get(QLabel, "lbl_sts_homed")
        self.lbl_sts_busy = self._get(QLabel, "lbl_sts_busy")
        self.lbl_sts_pos_quick = self._get(QLabel, "lbl_sts_pos_quick")
        self.lbl_sts_vel_quick = self._get(QLabel, "lbl_sts_vel_quick")
        self.lbl_sts_cia_mode = self._get(QLabel, "lbl_sts_cia_mode")
        self.frame_motor_visual = self._get(QFrame, "frame_motor_visual")

        # Tab 2: Telemetry
        self.grp_actual_pos = self._get(QWidget, "grp_actual_pos")
        self.grp_actual_vel = self._get(QWidget, "grp_actual_vel")
        self.lcd_actual_pos = self._get(QLCDNumber, "lcd_actual_pos")
        self.lcd_actual_vel = self._get(QLCDNumber, "lcd_actual_vel")
        self.lbl_actual_vel_rpm = self._get(QLabel, "lbl_actual_vel_rpm")
        self.lcd_actual_torque = self._get(QLCDNumber, "lcd_actual_torque")
        self.btn_record_csv = self._get(QPushButton, "btn_record_csv")
        self.lbl_record_status = self._get(QLabel, "lbl_record_status")
        self.btn_pause_trend = self._get(QPushButton, "btn_pause_trend")
        self.chk_show_follow_err = self._get(QCheckBox, "chk_show_follow_err")
        self.btn_export_chart = self._get(QPushButton, "btn_export_chart")
        self.btn_load_csv = self._get(QPushButton, "btn_load_csv")
        self.btn_export_report = self._get(QPushButton, "btn_export_report")
        self.lbl_cursor_readout = self._get(QLabel, "lbl_cursor_readout")
        self.lbl_peak_stats = self._get(QLabel, "lbl_peak_stats")
        self.btn_reset_peaks = self._get(QPushButton, "btn_reset_peaks")
        self.frame_trend_chart = self._get(QFrame, "frame_trend_chart")

        # Tab 3: FB Diagnostics & Alarm Log
        self.lbl_fb_pwr_status = self._get(QLabel, "lbl_fb_pwr_status")
        self.lbl_fb_pwr_busy = self._get(QLabel, "lbl_fb_pwr_busy")
        self.lbl_fb_pwr_err = self._get(QLabel, "lbl_fb_pwr_err")
        self.lbl_fb_pwr_errid = self._get(QLabel, "lbl_fb_pwr_errid")

        self.lbl_fb_hm_done = self._get(QLabel, "lbl_fb_hm_done")
        self.lbl_fb_hm_busy = self._get(QLabel, "lbl_fb_hm_busy")
        self.lbl_fb_hm_aborted = self._get(QLabel, "lbl_fb_hm_aborted")
        self.lbl_fb_hm_err = self._get(QLabel, "lbl_fb_hm_err")
        self.lbl_fb_hm_errid = self._get(QLabel, "lbl_fb_hm_errid")

        self.lbl_fb_mv_done = self._get(QLabel, "lbl_fb_mv_done")
        self.lbl_fb_mv_busy = self._get(QLabel, "lbl_fb_mv_busy")
        self.lbl_fb_mv_active = self._get(QLabel, "lbl_fb_mv_active")
        self.lbl_fb_mv_aborted = self._get(QLabel, "lbl_fb_mv_aborted")
        self.lbl_fb_mv_err = self._get(QLabel, "lbl_fb_mv_err")
        self.lbl_fb_mv_errid = self._get(QLabel, "lbl_fb_mv_errid")

        self.btn_sim_fault_limit = self._get(QPushButton, "btn_sim_fault_limit")
        self.btn_sim_fault_drive = self._get(QPushButton, "btn_sim_fault_drive")
        self.btn_sim_toggle_ready = self._get(QPushButton, "btn_sim_toggle_ready")
        self.btn_sim_toggle_ecat = self._get(QPushButton, "btn_sim_toggle_ecat")
        self.btn_sim_toggle_estop = self._get(QPushButton, "btn_sim_toggle_estop")
        self.tbl_alarm_log = self._get(QTableWidget, "tbl_alarm_log")
        self.btn_verify_tags = self._get(QPushButton, "btn_verify_tags")
        self.btn_clear_log = self._get(QPushButton, "btn_clear_log")
        self.btn_load_smc2 = self._get(QPushButton, "btn_load_smc2")
        self.btn_drive_params = self._get(QPushButton, "btn_drive_params")
        self.btn_tag_watch = self._get(QPushButton, "btn_tag_watch")
        self.btn_scan_drives = self._get(QPushButton, "btn_scan_drives")
        self.lbl_g5_state_pill = self._get(QLabel, "lbl_g5_state_pill")
        self.lbl_g5_sto_pill = self._get(QLabel, "lbl_g5_sto_pill")
        self.lbl_g5_warn_banner = self._get(QLabel, "lbl_g5_warn_banner")
        self.btn_refresh_drive_io = self._get(QPushButton, "btn_refresh_drive_io")
        self.btn_drive_history = self._get(QPushButton, "btn_drive_history")
        self.btn_commissioning_wizard = self._get(QPushButton, "btn_commissioning_wizard")
        self.btn_lab_exercises = self._get(QPushButton, "btn_lab_exercises")
        self.lbl_unacked_count = self._get(QLabel, "lbl_unacked_count")
        self.chk_require_ack = self._get(QCheckBox, "chk_require_ack")
        self.btn_ack_selected = self._get(QPushButton, "btn_ack_selected")
        self.btn_ack_all = self._get(QPushButton, "btn_ack_all")
        self.btn_export_alarms = self._get(QPushButton, "btn_export_alarms")

        # Tab 4: Sequence & Teach
        self.cbo_seq_type = self._get(QComboBox, "cbo_seq_type")
        self.spin_seq_dist = self._get(QDoubleSpinBox, "spin_seq_dist")
        self.spin_seq_vel = self._get(QDoubleSpinBox, "spin_seq_vel")
        self.spin_seq_dwell = self._get(QDoubleSpinBox, "spin_seq_dwell")
        self.line_seq_tag = self._get(QLineEdit, "line_seq_tag")
        self.cbo_seq_op = self._get(QComboBox, "cbo_seq_op")
        self.line_seq_val = self._get(QLineEdit, "line_seq_val")
        self.spin_seq_jump = self._get(QSpinBox, "spin_seq_jump")
        self.btn_seq_add = self._get(QPushButton, "btn_seq_add")
        self.btn_seq_teach = self._get(QPushButton, "btn_seq_teach")
        self.btn_seq_remove = self._get(QPushButton, "btn_seq_remove")
        self.btn_seq_up = self._get(QPushButton, "btn_seq_up")
        self.btn_seq_down = self._get(QPushButton, "btn_seq_down")
        self.tbl_sequence = self._get(QTableWidget, "tbl_sequence")
        self.btn_seq_run = self._get(QPushButton, "btn_seq_run")
        self.btn_seq_stop = self._get(QPushButton, "btn_seq_stop")
        self.chk_seq_loop = self._get(QCheckBox, "chk_seq_loop")
        self.lbl_seq_status = self._get(QLabel, "lbl_seq_status")
        self.btn_seq_save = self._get(QPushButton, "btn_seq_save")
        self.btn_seq_load = self._get(QPushButton, "btn_seq_load")

        self.statusbar = self._get(QStatusBar, "statusbar")

    def _apply_icons(self) -> None:
        ico_path = resource_path("assets/softhmi.ico")
        if ico_path.exists():
            self.window.setWindowIcon(QIcon(str(ico_path)))

        icon_map: list[tuple[QPushButton, str]] = [
            (self.btn_connect, "connect.svg"),
            (self.btn_mc_enable, "master_key.svg"),
            (self.btn_start_pg, "start.svg"),
            (self.btn_servo_on, "power.svg"),
            (self.btn_home, "home.svg"),
            (self.btn_reset, "reset.svg"),
            (self.btn_stop, "stop.svg"),
            (self.btn_jog_rev, "jog_rev.svg"),
            (self.btn_jog_fwd, "jog_fwd.svg"),
            (self.btn_move_rel, "move_rel.svg"),
            (self.btn_record_csv, "record.svg"),
            (self.btn_clear_log, "clear.svg"),
            (self.btn_open_designer, "designer.svg"),
            (self.btn_reload_ui, "reload.svg"),
        ]
        for btn, filename in icon_map:
            svg_path = resource_path(f"assets/icons/{filename}")
            if svg_path.exists():
                btn.setIcon(QIcon(str(svg_path)))
                btn.setIconSize(QSize(18, 18))

    def _setup_hw_topology(self) -> None:
        self.hw_topology = HardwareTopologyWidget(self.frame_hw_status)
        layout = self.frame_hw_status.layout()
        if layout is None:
            layout = QVBoxLayout(self.frame_hw_status)
        layout.addWidget(self.hw_topology)

    def _setup_travel_bar(self) -> None:
        self.travel_bar = AxisTravelBarWidget(self.frame_travel_bar)
        layout = self.frame_travel_bar.layout()
        if layout is None:
            layout = QVBoxLayout(self.frame_travel_bar)
        layout.addWidget(self.travel_bar)

    def _setup_motor_gauge(self) -> None:
        self.motor_gauge = ServoMotorGaugeWidget(self.frame_motor_visual)
        layout = self.frame_motor_visual.layout()
        if layout is None:
            layout = QVBoxLayout(self.frame_motor_visual)
        layout.addWidget(self.motor_gauge)

    def _setup_trend_chart(self) -> None:
        pg.setConfigOptions(antialias=True, background="#12161f", foreground="#dce3ee")

        self.plot_widget = pg.PlotWidget(title="Real-Time Velocity & Torque Trend (30s Window)")
        self.plot_widget.showGrid(x=True, y=True, alpha=0.25)
        self.plot_widget.setLabel("bottom", "Elapsed Time", units="s")
        self.plot_widget.setLabel("left", "Velocity", units="pls/s", color="#38bdf8")

        plot_item = self.plot_widget.getPlotItem()
        plot_item.showAxis("right")
        plot_item.getAxis("right").setLabel("Torque", units="%", color="#fbbf24")
        plot_item.addLine(y=0, pen=pg.mkPen("#475569", width=1, style=Qt.PenStyle.DashLine))

        self._legend = plot_item.addLegend(offset=(10, 10))
        self.curve_vel = plot_item.plot(
            pen=pg.mkPen("#38bdf8", width=2.2),
            name="Actual Velocity (pls/s)",
        )
        self.curve_follow_err = plot_item.plot(
            pen=pg.mkPen("#f472b6", width=1.8, style=Qt.PenStyle.DashLine),
            name="Following Error (pls)",
        )
        self.curve_follow_err.setVisible(False)

        # Secondary ViewBox for Torque (%) on the right Y-axis
        self._torque_vb = pg.ViewBox()
        plot_item.scene().addItem(self._torque_vb)
        plot_item.getAxis("right").linkToView(self._torque_vb)
        self._torque_vb.setXLink(plot_item)

        self.curve_torque = pg.PlotCurveItem(
            pen=pg.mkPen("#fbbf24", width=2.0),
            name="Actual Torque (%)",
        )
        self._torque_vb.addItem(self.curve_torque)
        self._legend.addItem(self.curve_torque, "Actual Torque (%)")

        plot_item.vb.sigResized.connect(self._sync_right_viewbox)

        self._cursor_vline = pg.InfiniteLine(
            angle=90,
            movable=False,
            pen=pg.mkPen("#94a3b8", width=1, style=Qt.PenStyle.DashLine),
        )
        self._cursor_vline.setVisible(False)
        plot_item.addItem(self._cursor_vline, ignoreBounds=True)
        self.plot_widget.scene().sigMouseMoved.connect(self._on_trend_mouse_moved)

        layout = self.frame_trend_chart.layout()
        if layout is None:
            layout = QVBoxLayout(self.frame_trend_chart)
        layout.addWidget(self.plot_widget)

    def _sync_right_viewbox(self) -> None:
        plot_item = self.plot_widget.getPlotItem()
        self._torque_vb.setGeometry(plot_item.vb.sceneBoundingRect())
        self._torque_vb.linkedViewChanged(plot_item.vb, self._torque_vb.XAxis)

    def _setup_alarm_table(self) -> None:
        header = self.tbl_alarm_log.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self._rebuild_alarm_table()

    def _setup_sequence_table(self) -> None:
        header = self.tbl_sequence.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        self._refresh_sequence_table()

    def _load_config_into_ui(self) -> None:
        self.line_plc_ip.setText(str(self._config.get("plc_ip", "192.168.250.1")))
        self.chk_sim_mode.setChecked(bool(self._config.get("sim_mode", True)))

        profile = str(self._config.get("tag_profile", DEFAULT_TAG_PROFILE))
        idx = self.cbo_tag_profile.findText(profile)
        if idx >= 0:
            self.cbo_tag_profile.setCurrentIndex(idx)

        presets = self._config.get("presets", {})
        self.cbo_preset.blockSignals(True)
        self.cbo_preset.clear()
        for name in presets:
            self.cbo_preset.addItem(name)
        selected_preset = str(self._config.get("selected_preset", ""))
        p_idx = self.cbo_preset.findText(selected_preset)
        if p_idx >= 0:
            self.cbo_preset.setCurrentIndex(p_idx)
        self.cbo_preset.blockSignals(False)

        self.cbo_display_unit.blockSignals(True)
        u_idx = self.cbo_display_unit.findText(self._scaler.unit)
        if u_idx >= 0:
            self.cbo_display_unit.setCurrentIndex(u_idx)
        self.cbo_display_unit.blockSignals(False)

        self.spin_pulses_per_unit.blockSignals(True)
        self.spin_pulses_per_unit.setValue(self._scaler.effective_scale)
        perms = get_permissions(self._active_role)
        self.spin_pulses_per_unit.setEnabled(perms.can_edit_scaling and (self._scaler.unit != "pls"))
        self.spin_pulses_per_unit.blockSignals(False)

        self.spin_pulses_per_rev.blockSignals(True)
        self.spin_pulses_per_rev.setValue(self._scaler.pulses_per_rev)
        self.spin_pulses_per_rev.blockSignals(False)

        self._apply_unit_formatting()

        self.chk_require_ack.blockSignals(True)
        self.chk_require_ack.setChecked(bool(self._config.get("require_alarm_ack", False)))
        self.chk_require_ack.blockSignals(False)
        self._watch_tags = list(self._config.get("watch_tags", []))

        smc2_cfg = self._config.get("smc2_project", {})
        if isinstance(smc2_cfg, dict) and (smc2_cfg.get("plc_label") or smc2_cfg.get("drive_label")):
            self.hw_topology.set_hardware_labels(
                plc_label=smc2_cfg.get("plc_label"),
                drive_label=smc2_cfg.get("drive_label"),
            )

        self._populate_axis_selector()
        self._load_active_axis_into_ui()

    def _save_ui_to_config(self) -> None:
        self._save_active_axis_from_ui()
        self._config["active_axis_id"] = self._active_axis_id
        self._config["plc_ip"] = self.line_plc_ip.text().strip()
        self._config["sim_mode"] = self.chk_sim_mode.isChecked()
        self._config["tag_profile"] = self.cbo_tag_profile.currentText()
        self._config["selected_preset"] = self.cbo_preset.currentText()
        self._config["display_unit"] = self._scaler.unit
        scales = self._config.setdefault("scales_by_unit", dict(DEFAULT_SCALES_BY_UNIT))
        scales[self._scaler.unit] = self._scaler.effective_scale
        self._config["pulses_per_rev"] = self._scaler.pulses_per_rev
        self._config["distance"] = self._scaler.to_plc(self.spin_target_pos.value())
        self._config["velocity"] = self._scaler.clamp_vel_pls_s(
            self._scaler.to_plc(self.spin_target_vel.value())
        )
        self._config["accel"] = self._scaler.to_plc(self.spin_accel.value())
        self._config["decel"] = self._scaler.to_plc(self.spin_decel.value())
        self._config["jerk"] = float(self.spin_jerk.value())
        self._config["require_alarm_ack"] = bool(self.chk_require_ack.isChecked())
        self._config["watch_tags"] = list(self._watch_tags)
        self._config_mgr.save(self._config)

    def _connect_signals(self) -> None:
        self.cbo_display_unit.currentTextChanged.connect(self._on_unit_changed)
        self.spin_pulses_per_unit.valueChanged.connect(self._on_scale_changed)
        self.spin_pulses_per_rev.valueChanged.connect(self._on_ppr_changed)
        self.spin_target_vel.valueChanged.connect(self._update_target_vel_rpm)
        self.btn_open_designer.clicked.connect(self._on_open_designer_clicked)
        self.btn_reload_ui.clicked.connect(self.reload_ui)
        self.btn_operator_lock.clicked.connect(self._on_operator_lock_clicked)
        self.cbo_active_axis.currentIndexChanged.connect(self._on_active_axis_changed)
        self.btn_manage_axes.clicked.connect(self._on_manage_axes_clicked)
        self.chk_sim_mode.toggled.connect(self._on_sim_mode_toggled)
        self.btn_connect.clicked.connect(self._on_connect_clicked)

        # Use clicked (not toggled) so programmatic feedback updates don't re-write the PLC
        self.btn_mc_enable.clicked.connect(self._on_mc_enable_clicked)
        self.btn_start_pg.clicked.connect(self._on_start_pg_clicked)
        self.btn_servo_on.clicked.connect(self._on_servo_clicked)
        self.btn_reset.clicked.connect(self._on_reset_clicked)
        self.btn_home.clicked.connect(self._on_home_clicked)
        self.btn_stop.clicked.connect(self._on_stop_clicked)

        self.btn_jog_fwd.pressed.connect(self._on_jog_fwd_pressed)
        self.btn_jog_fwd.released.connect(self._on_jog_fwd_released)
        self.btn_jog_rev.pressed.connect(self._on_jog_rev_pressed)
        self.btn_jog_rev.released.connect(self._on_jog_rev_released)
        self.btn_jog_fwd.installEventFilter(self)
        self.btn_jog_rev.installEventFilter(self)

        self.cbo_preset.currentTextChanged.connect(self._on_preset_changed)
        self.btn_save_preset.clicked.connect(self._on_save_preset_clicked)
        self.cbo_move_mode.currentTextChanged.connect(self._on_move_mode_changed)
        self.btn_move_rel.clicked.connect(self._on_move_rel_clicked)
        self.btn_profile_preview.clicked.connect(self._on_open_profile_preview)
        self.btn_record_csv.clicked.connect(self._on_record_csv_clicked)
        self.btn_pause_trend.clicked.connect(self._on_pause_trend_clicked)
        self.chk_show_follow_err.toggled.connect(self._on_show_follow_err_toggled)
        self.btn_export_chart.clicked.connect(self._on_export_chart_clicked)
        self.btn_load_csv.clicked.connect(self._on_load_csv_clicked)
        self.btn_export_report.clicked.connect(self._on_export_report_clicked)
        self.btn_reset_peaks.clicked.connect(self._on_reset_peaks_clicked)
        self.btn_verify_tags.clicked.connect(self._on_verify_tags_clicked)
        self.btn_clear_log.clicked.connect(self._on_clear_log_clicked)
        self.btn_load_smc2.clicked.connect(self._on_load_smc2_clicked)
        self.btn_drive_params.clicked.connect(self._on_drive_params_clicked)
        self.btn_tag_watch.clicked.connect(self._on_tag_watch_clicked)
        self.btn_scan_drives.clicked.connect(self._on_scan_drives_clicked)
        self.btn_refresh_drive_io.clicked.connect(self._on_refresh_drive_io_clicked)
        self.btn_drive_history.clicked.connect(self._on_drive_history_clicked)
        self.btn_commissioning_wizard.clicked.connect(self._on_open_commissioning_wizard)
        self.btn_lab_exercises.clicked.connect(self._on_open_lab_exercises)
        self.chk_require_ack.toggled.connect(self._on_require_ack_toggled)
        self.btn_ack_selected.clicked.connect(self._on_ack_selected_clicked)
        self.btn_ack_all.clicked.connect(self._on_ack_all_clicked)
        self.btn_export_alarms.clicked.connect(self._on_export_alarms_clicked)

        self.cbo_seq_type.currentTextChanged.connect(self._on_seq_type_changed)
        self.btn_seq_add.clicked.connect(self._on_seq_add_clicked)
        self.btn_seq_teach.clicked.connect(self._on_seq_teach_clicked)
        self.btn_seq_remove.clicked.connect(self._on_seq_remove_clicked)
        self.btn_seq_up.clicked.connect(lambda: self._move_seq_step(-1))
        self.btn_seq_down.clicked.connect(lambda: self._move_seq_step(1))
        self.btn_seq_run.clicked.connect(self._on_seq_run_clicked)
        self.btn_seq_stop.clicked.connect(self._on_seq_stop_clicked)
        self.btn_seq_save.clicked.connect(self._on_seq_save_clicked)
        self.btn_seq_load.clicked.connect(self._on_seq_load_clicked)
        self._on_seq_type_changed(self.cbo_seq_type.currentText())

        self.btn_sim_fault_limit.clicked.connect(self._on_sim_fault_limit_clicked)
        self.btn_sim_fault_drive.clicked.connect(self._on_sim_fault_drive_clicked)
        self.btn_sim_toggle_ready.clicked.connect(self._on_sim_toggle_ready_clicked)
        self.btn_sim_toggle_ecat.clicked.connect(self._on_sim_toggle_ecat_clicked)
        self.btn_sim_toggle_estop.clicked.connect(self._on_sim_toggle_estop_clicked)

    @Slot(bool)
    def _on_sim_mode_toggled(self, checked: bool) -> None:
        if self.worker is not None:
            self._disconnect()
        self._sync_sim_mode_ui(checked)

    def _sync_sim_mode_ui(self, sim_enabled: bool) -> None:
        perms = get_permissions(self._active_role)
        self.line_plc_ip.setEnabled(
            perms.can_edit_connection and self.worker is None and (not sim_enabled)
        )
        mode_label = "Simulation Mode" if sim_enabled else f"Live PLC ({self.line_plc_ip.text().strip()})"
        self.statusbar.showMessage(f"Mode selected: {mode_label}")

    @Slot()
    def _on_connect_clicked(self) -> None:
        if self.worker is None:
            self._connect()
        else:
            self._disconnect()

    def _connect(self) -> None:
        sim_mode = self.chk_sim_mode.isChecked()
        ip_addr = self.line_plc_ip.text().strip()
        profile = self.cbo_tag_profile.currentText() or DEFAULT_TAG_PROFILE
        if not sim_mode and not ip_addr:
            self._set_status_pill("error", "● ENTER PLC IP")
            self.btn_connect.setChecked(False)
            self.statusbar.showMessage("Enter the Omron NJ301 IP address before connecting.")
            return

        self._time_buf.clear()
        self._vel_buf.clear()
        self._torque_buf.clear()
        self._follow_err_buf.clear()
        self._peak_follow_err_pls = 0.0
        self._start_monotonic = time.monotonic()
        self._last_fault_active = False
        self._last_estop_active = False
        self._pending_toggle_writes: dict[str, tuple[bool, float]] = {}

        self.worker = PlcWorker(
            ip_address=ip_addr,
            sim_mode=sim_mode,
            tag_profile=profile,
            extra_read_tags=self._collect_extra_read_tags(),
            axes=self._get_axes_list(),
            active_axis_id=self._active_axis_id,
            parent=self,
        )
        self.worker.telemetry_updated.connect(self._on_telemetry_updated)
        self.worker.connection_changed.connect(self._on_connection_changed)
        self.worker.log_message.connect(self._on_worker_log)
        self.worker.sdo_read_completed.connect(self._on_sdo_read_completed)
        self.worker.sdo_write_result.connect(self._on_sdo_write_result)
        self.worker.param_write_mismatch.connect(self._on_param_write_mismatch)
        self.worker.symbols_discovered.connect(self._on_symbols_discovered)
        self.worker.drive_scan_progress.connect(self._on_drive_scan_progress)
        self.worker.drive_scan_finished.connect(self._on_drive_scan_finished)
        self.worker.drive_io_updated.connect(self._on_drive_io_updated)
        self.worker.diag_history_loaded.connect(self._on_diag_history_loaded)
        self.worker.touch_probe_updated.connect(self._on_touch_probe_updated)
        self.worker.finished.connect(self._on_worker_finished)
        if sim_mode:
            self._seed_worker_sdo_from_config()

        self.btn_connect.setChecked(True)
        self.btn_connect.setText("Disconnect")
        self.chk_sim_mode.setEnabled(False)
        self.cbo_tag_profile.setEnabled(False)
        self.line_plc_ip.setEnabled(False)
        self.worker.start()

    def _disconnect(self) -> None:
        self._abort_sequence("Disconnected")
        self._stop_csv_recording()
        if self.worker is not None:
            worker = self.worker
            self.worker = None
            self.statusbar.showMessage("Disconnecting...")
            worker.stop_worker()
            if not worker.wait(6500):
                logging.getLogger("softhmi.ui").warning(
                    "PLC worker did not stop within 6.5 s; detaching signals."
                )
                for sig in (
                    worker.telemetry_updated,
                    worker.connection_changed,
                    worker.log_message,
                    worker.sdo_read_completed,
                    worker.sdo_write_result,
                    worker.param_write_mismatch,
                    worker.symbols_discovered,
                    worker.drive_scan_progress,
                    worker.drive_scan_finished,
                    worker.drive_io_updated,
                    worker.diag_history_loaded,
                    worker.touch_probe_updated,
                ):
                    try:
                        sig.disconnect()
                    except (RuntimeError, TypeError):
                        pass
                self._orphan_workers.append(worker)
                worker.finished.connect(
                    lambda w=worker: self._orphan_workers.remove(w)
                    if w in self._orphan_workers
                    else None
                )
            elif hasattr(worker, "deleteLater") and shiboken6.isValid(worker):
                worker.deleteLater()

        self._set_motion_controls_enabled(False)
        self.btn_connect.setChecked(False)
        self.btn_connect.setText("Connect")
        perms = get_permissions(self._active_role)
        self.chk_sim_mode.setEnabled(perms.can_edit_connection)
        self.cbo_tag_profile.setEnabled(perms.can_edit_tag_profile)
        self._sync_sim_mode_ui(self.chk_sim_mode.isChecked())
        self._set_status_pill("disconnected", "● DISCONNECTED")
        self._conn_state = "disconnected"
        self._reset_lamps()
        self._refresh_hw_topology_offline()
        self._sync_tag_watch_permissions()
        self._sync_drive_scanner_permissions()
        self._sync_drive_params_permissions()
        self._sync_drive_diag_permissions()
        self._sync_tuning_permissions()
        self._sync_maintenance_permissions()
        self._sync_commissioning_permissions()
        self._last_maint_ts = None
        self._last_maint_servo_on = False
        self._pending_toggle_writes.clear()

    @Slot()
    def _on_worker_finished(self) -> None:
        if self._shutting_down or not shiboken6.isValid(self.window):
            return
        if self.worker is not None and not self.worker.isRunning():
            self.worker = None
            self._pending_toggle_writes.clear()
            self._abort_sequence("Worker stopped")
            self._stop_csv_recording()
            self._set_motion_controls_enabled(False)
            self.btn_connect.setChecked(False)
            self.btn_connect.setText("Connect")
            perms = get_permissions(self._active_role)
            self.chk_sim_mode.setEnabled(perms.can_edit_connection)
            self.cbo_tag_profile.setEnabled(perms.can_edit_tag_profile)
            self._sync_sim_mode_ui(self.chk_sim_mode.isChecked())
            self._reset_lamps()
            if self._conn_state in ("connected", "connecting", "sim"):
                self._conn_state = "disconnected"
                self._set_status_pill("disconnected", t("conn.disconnected"))
            self._refresh_hw_topology_offline()
            self._sync_tag_watch_permissions()
            self._sync_drive_scanner_permissions()
            self._sync_drive_params_permissions()
            self._sync_drive_diag_permissions()
            self._sync_tuning_permissions()
            self._sync_maintenance_permissions()
            self._sync_commissioning_permissions()
            self._last_maint_ts = None
            self._last_maint_servo_on = False

    @Slot(str, str)
    def _on_connection_changed(self, status_key: str, status_text: str) -> None:
        if self._shutting_down or not shiboken6.isValid(self.window):
            return
        self._conn_state = status_key
        self._set_status_pill(status_key, status_text)
        is_online = status_key in ("connected", "sim")
        self._set_motion_controls_enabled(is_online)
        self._sync_tag_watch_permissions()
        self._sync_drive_scanner_permissions()
        self._sync_drive_params_permissions()
        self._sync_drive_diag_permissions()
        self._sync_tuning_permissions()
        self._sync_maintenance_permissions()
        self._sync_commissioning_permissions()
        if is_online and self._tag_watch_dialog is not None and shiboken6.isValid(self._tag_watch_dialog):
            if self.worker is not None:
                self.worker.request_symbol_list()
        if not is_online:
            self._refresh_hw_topology_offline()
        level = "ALARM" if status_key == "error" else "INFO"
        self._append_alarm(level, "COMM", status_text.replace("● ", ""))

    @Slot(str)
    def _on_worker_log(self, msg: str) -> None:
        if self._shutting_down or not shiboken6.isValid(self.window):
            return
        logging.getLogger("softhmi.ui").info(msg)
        self.statusbar.showMessage(msg)

    @Slot(str, object, object)
    def _on_param_write_mismatch(self, tag_name: str, expected: Any, actual: Any) -> None:
        msg = f"Parameter readback mismatch on {tag_name}: wrote {expected}, PLC returned {actual}."
        self._append_alarm("WARN", "PARAM", msg)
        self.statusbar.showMessage(msg)

    def _sync_toggle_button(
        self,
        key: str,
        btn: QPushButton,
        actual: bool,
        mismatch_hint: str,
    ) -> None:
        """Update a PLC-bound toggle button without letting in-flight stale polls snap it back."""
        pending = self._pending_toggle_writes.get(key)
        if pending is None:
            btn.setChecked(bool(actual))
            return
        expected, deadline = pending
        if bool(actual) == bool(expected):
            self._pending_toggle_writes.pop(key, None)
            btn.setChecked(bool(actual))
        elif time.monotonic() < deadline:
            btn.setChecked(bool(expected))
        else:
            self._pending_toggle_writes.pop(key, None)
            btn.setChecked(bool(actual))
            self._append_alarm("WARN", "CMD", mismatch_hint)
            self.statusbar.showMessage(mismatch_hint)

    @Slot(object)
    def _on_telemetry_updated(self, snap: TelemetrySnapshot) -> None:
        if self._shutting_down or not shiboken6.isValid(self.window):
            return
        if getattr(snap, "axis_id", self._active_axis_id) != self._active_axis_id:
            return
        self._last_snapshot = snap
        self._refresh_axis_summary_label(getattr(snap, "all_axes_status", None))
        disp_pos = self._scaler.to_display(snap.actual_pos)
        disp_vel = self._scaler.to_display(snap.actual_vel)
        actual_rpm = self._scaler.to_rpm(snap.actual_vel)
        pos_dec = self._scaler.pos_decimals()
        vel_dec = self._scaler.vel_decimals()

        # Digital LCDs
        self.lcd_actual_pos.display(f"{disp_pos:10.{pos_dec}f}")
        self.lcd_actual_vel.display(f"{disp_vel:9.{vel_dec}f}")
        self.lbl_actual_vel_rpm.setText(f"{actual_rpm:,.1f} RPM")
        self.lcd_actual_torque.display(f"{snap.actual_torque:6.1f}")

        # Quick status labels on Tab 1
        self.lbl_sts_servo.setText("ENABLED" if snap.servo_on else "DISABLED")
        self.lbl_sts_homed.setText("HOMED" if snap.homed else "NOT HOMED")
        self.lbl_sts_busy.setText("BUSY" if snap.busy else "IDLE")
        self.lbl_sts_pos_quick.setText(f"{disp_pos:,.{pos_dec}f} {self._scaler.unit}")
        self.lbl_sts_vel_quick.setText(
            f"{disp_vel:,.{vel_dec}f} {self._scaler.unit}/s ({actual_rpm:,.1f} RPM)"
        )
        mode_abbr = CIA402_MODES.get(snap.cia402_mode, (f"Mode {snap.cia402_mode}", ""))[0]
        if snap.torque_limit_active:
            self.lbl_sts_cia_mode.setText(f"{mode_abbr} | TLIMT")
            self.lbl_sts_cia_mode.setStyleSheet("color: #fbbf24; font-weight: 700;")
        else:
            self.lbl_sts_cia_mode.setText(mode_abbr)
            self.lbl_sts_cia_mode.setStyleSheet("color: #38bdf8; font-weight: 600;")

        # Sync toggle buttons from PLC feedback without triggering clicked()
        self._sync_toggle_button(
            "mc_en",
            self.btn_mc_enable,
            snap.mc_en,
            "MC ENABLE did not stick on PLC (check Sysmac Force or ladder write on MC_en).",
        )
        self._sync_toggle_button(
            "startpg",
            self.btn_start_pg,
            snap.startpg,
            "START PG did not stick on PLC (check Sysmac Force or ladder write on startpg).",
        )
        self._sync_toggle_button(
            "servo_on",
            self.btn_servo_on,
            snap.servo_on,
            "Servo power (pwr_Status) did not change (check DrvStatus.Ready, startpg, or Rung 1 HMI_Cmd_ServoOn).",
        )
        self.btn_servo_on.setText(
            "SERVO ON (MC_Power)" if self.btn_servo_on.isChecked() else "SERVO OFF (MC_Power)"
        )

        # Fault banner & Alarm log edge detection
        estop_active = bool(getattr(snap, "estop_active", False))
        has_fault = snap.axis_error or snap.drive_fault or snap.error_id != 0 or estop_active
        self._set_fault_banner(has_fault, snap.fault_message)
        if estop_active and not getattr(self, "_last_estop_active", False):
            self._append_alarm("ALARM", "ESTOP", "Hardwired E-Stop activated — servo power inhibited.")
        elif not estop_active and getattr(self, "_last_estop_active", False):
            self._append_alarm("INFO", "ESTOP", "Hardwired E-Stop released.")
        self._last_estop_active = estop_active

        axis_fault = snap.axis_error or snap.drive_fault or snap.error_id != 0
        if axis_fault and not self._last_fault_active:
            info = decode_error_id(snap.error_id)
            detail = (
                f"{snap.fault_message} | Action: {info.action}"
                if info is not None
                else snap.fault_message
            )
            self._append_alarm("FAULT", "AXIS", detail)
        elif not axis_fault and self._last_fault_active:
            self._append_alarm("INFO", "AXIS", "Fault cleared.")
        self._last_fault_active = axis_fault

        # PLC watchdog trip (heartbeat stale on the PLC side)
        wd_trip = bool(getattr(snap, "wd_trip", False))
        if wd_trip and not getattr(self, "_last_wd_trip", False):
            self._append_alarm("ALARM", "WDOG", "PLC watchdog tripped: axis stopped, motion commands cleared.")
        elif not wd_trip and getattr(self, "_last_wd_trip", False):
            self._append_alarm("INFO", "WDOG", "PLC watchdog recovered.")
        self._last_wd_trip = wd_trip

        # Pilot lamps
        self._set_lamp(self.led_mc_en, "blue" if snap.mc_en else "off")
        self._set_lamp(self.led_drv_ready, "green" if snap.drv_ready else "amber")
        self._set_lamp(self.led_lock1, "green" if snap.lock1 else "off")
        self._set_lamp(self.led_pwr_status, "green" if snap.servo_on else "off")
        self._set_lamp(self.led_home_done, "green" if snap.home_done else "off")
        self._set_lamp(self.led_move_done, "green" if snap.move_done else "off")
        self._set_lamp(self.led_axis_busy, "blue" if snap.busy else "off")
        self._set_lamp(self.led_axis_fault, "red" if has_fault else "off")

        # Animated Hardware Topology Mimic & Servo Motor Gauge
        self.hw_topology.update_state(
            conn_state=self._conn_state,
            ip_address=self.line_plc_ip.text().strip(),
            poll_ms=snap.poll_ms,
            plc_run=snap.plc_run,
            ecat_ok=snap.ecat_ok,
            drv_main_pwr=snap.drv_main_pwr,
            drv_ready=snap.drv_ready,
            servo_on=snap.servo_on,
            drive_fault=snap.drive_fault,
            axis_error=snap.axis_error,
            error_id=snap.error_id,
            drv_pot=snap.drv_pot,
            drv_not=snap.drv_not,
            busy=snap.busy,
            homed=snap.homed,
            torque=snap.actual_torque,
            estop_active=estop_active,
            sto_active=snap.sto_active,
        )
        if snap.active_warning:
            warn_info = decode_g5_warning(snap.active_warning)
            warn_txt = warn_info.name if warn_info is not None else f"Warning 0x{snap.active_warning:04X}"
            self.lbl_g5_warn_banner.setText(warn_txt)
            self.lbl_g5_warn_banner.setStyleSheet(
                "color: #fbbf24; background-color: #451a03; padding: 2px 6px; border-radius: 3px; font-weight: 600;"
            )
        else:
            self.lbl_g5_warn_banner.setText("G5 Warnings: None")
            self.lbl_g5_warn_banner.setStyleSheet("color: #94a3b8;")
        if snap.sto_active:
            self.lbl_g5_sto_pill.setText("STO: ACTIVE")
            self.lbl_g5_sto_pill.setStyleSheet("color: #ef4444; font-weight: 700;")
        else:
            self.lbl_g5_sto_pill.setText("STO: SAFE")
            self.lbl_g5_sto_pill.setStyleSheet("color: #10b981; font-weight: 600;")
        self.motor_gauge.update_state(
            pos=disp_pos if self._scaler.unit == "rev" else snap.actual_pos,
            vel=disp_vel,
            target_vel=float(self.spin_target_vel.value()),
            torque=snap.actual_torque,
            servo_on=snap.servo_on,
            busy=snap.busy,
            fault=has_fault,
            homed=snap.homed,
            units_per_rev=1.0 if self._scaler.unit == "rev" else self._scaler.pulses_per_rev,
        )
        self.travel_bar.update_state(
            pos_pls=snap.actual_pos,
            limit_pls=self._travel_limit_pls,
            display_scale=self._scaler.effective_scale,
            unit=self._scaler.unit,
            drv_pot=snap.drv_pot,
            drv_not=snap.drv_not,
            homed=snap.homed,
            fault=has_fault,
        )

        # Tab 3 Function Block Diagnostics & Custom PLC Widgets
        self._update_fb_diagnostics(snap)
        self._update_custom_widgets(snap.custom_values)
        if self._tag_watch_dialog is not None and shiboken6.isValid(self._tag_watch_dialog):
            self._tag_watch_dialog.update_values(snap.custom_values)

        # Live trend chart & Lab Peak Hold
        if abs(snap.actual_vel) > self._peak_vel_pls:
            self._peak_vel_pls = abs(snap.actual_vel)
        if abs(snap.actual_torque) > self._peak_torque:
            self._peak_torque = abs(snap.actual_torque)
        follow_err = float(getattr(snap, "follow_err", 0.0) or 0.0)
        if abs(follow_err) > self._peak_follow_err_pls:
            self._peak_follow_err_pls = abs(follow_err)
        self._refresh_peak_stats_label()

        t_rel = snap.timestamp - self._start_monotonic
        self._time_buf.append(t_rel)
        self._vel_buf.append(disp_vel)
        self._torque_buf.append(snap.actual_torque)
        self._follow_err_buf.append(self._scaler.to_display(follow_err))

        if not self._trend_paused:
            t_list = list(self._time_buf)
            self.curve_vel.setData(t_list, list(self._vel_buf))
            self.curve_torque.setData(t_list, list(self._torque_buf))
            if (
                hasattr(self, "curve_follow_err")
                and self.chk_show_follow_err.isChecked()
                and len(self._follow_err_buf) == len(t_list)
            ):
                self.curve_follow_err.setData(t_list, list(self._follow_err_buf))

        if self._tuning_dialog is not None and shiboken6.isValid(self._tuning_dialog):
            self._tuning_dialog.update_following_error(follow_err, self._peak_follow_err_pls)

        self._update_maintenance_counters(snap)
        if self._commissioning_dialog is not None and shiboken6.isValid(self._commissioning_dialog):
            self._commissioning_dialog.update_telemetry(snap, self._scaler.pulses_per_rev)
        if self._lab_tracker.process_telemetry(snap, self._scaler.pulses_per_rev):
            if self._lab_dialog is not None and shiboken6.isValid(self._lab_dialog):
                self._lab_dialog.refresh_ui()

        # Sequence Runner state machine tick
        if self._seq_runner.is_running:
            self._tick_sequence_runner(snap)

        # CSV Telemetry Recorder
        if self._csv_writer is not None:
            self._csv_writer.writerow([
                datetime.now().isoformat(timespec="milliseconds"),
                f"{t_rel:.3f}",
                f"{snap.actual_pos:.2f}",
                f"{snap.actual_vel:.2f}",
                self._scaler.unit,
                f"{disp_pos:.{pos_dec}f}",
                f"{disp_vel:.{vel_dec}f}",
                f"{snap.actual_torque:.2f}",
                int(snap.servo_on),
                int(snap.homed),
                int(snap.busy),
                f"0x{snap.error_id:04X}",
            ])
            self._csv_rows += 1
            if self._csv_rows % 10 == 0 and self._csv_path is not None:
                self._csv_file.flush()
                self.lbl_record_status.setText(
                    f"Recording: {self._csv_path.name} ({self._csv_rows} rows)"
                )

        self.statusbar.showMessage(
            f"Poll: {snap.poll_ms:.1f} ms | Pos: {disp_pos:,.{pos_dec}f} {self._scaler.unit} | "
            f"Vel: {disp_vel:,.{vel_dec}f} {self._scaler.unit}/s ({actual_rpm:,.1f} RPM) | "
            f"Torque: {snap.actual_torque:.1f}%"
        )

    def _update_fb_diagnostics(self, snap: TelemetrySnapshot) -> None:
        self.lbl_fb_pwr_status.setText("TRUE" if snap.servo_on else "FALSE")
        self.lbl_fb_pwr_busy.setText("TRUE" if snap.pwr_busy else "FALSE")
        self.lbl_fb_pwr_err.setText("TRUE" if snap.pwr_err else "FALSE")
        self.lbl_fb_pwr_errid.setText(f"0x{snap.pwr_err_id:04X}")

        self.lbl_fb_hm_done.setText("TRUE" if snap.home_done else "FALSE")
        self.lbl_fb_hm_busy.setText("TRUE" if snap.home_busy else "FALSE")
        self.lbl_fb_hm_aborted.setText("TRUE" if snap.home_aborted else "FALSE")
        self.lbl_fb_hm_err.setText("TRUE" if snap.home_err else "FALSE")
        self.lbl_fb_hm_errid.setText(f"0x{snap.home_err_id:04X}")

        self.lbl_fb_mv_done.setText("TRUE" if snap.move_done else "FALSE")
        self.lbl_fb_mv_busy.setText("TRUE" if snap.move_busy else "FALSE")
        self.lbl_fb_mv_active.setText("TRUE" if snap.move_active else "FALSE")
        self.lbl_fb_mv_aborted.setText("TRUE" if snap.move_aborted else "FALSE")
        self.lbl_fb_mv_err.setText("TRUE" if snap.move_err else "FALSE")
        self.lbl_fb_mv_errid.setText(f"0x{snap.move_err_id:04X}")

    @Slot()
    def _on_record_csv_clicked(self) -> None:
        if self.btn_record_csv.isChecked():
            self._start_csv_recording()
        else:
            self._stop_csv_recording()

    def _start_csv_recording(self) -> None:
        logs_dir = writable_app_dir() / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._csv_path = logs_dir / f"telemetry_{stamp}.csv"
        self._csv_file = self._csv_path.open("w", newline="", encoding="utf-8")
        self._csv_writer = csv.writer(self._csv_file)
        self._csv_writer.writerow([
            "timestamp_iso",
            "elapsed_s",
            "actual_pos_pls",
            "actual_vel_pls_s",
            "display_unit",
            "actual_pos_scaled",
            "actual_vel_scaled",
            "actual_torque_pct",
            "servo_on",
            "homed",
            "busy",
            "error_id",
        ])
        self._csv_rows = 0
        self.btn_record_csv.setText("Stop Recording")
        self.lbl_record_status.setText(f"Recording: {self._csv_path.name}")
        self._append_alarm("INFO", "CSV", f"Started recording to {self._csv_path.name}")

    def _stop_csv_recording(self) -> None:
        if self._csv_file is not None:
            self._csv_file.flush()
            self._csv_file.close()
            path_name = self._csv_path.name if self._csv_path else "telemetry.csv"
            self._append_alarm("INFO", "CSV", f"Saved {self._csv_rows} rows to {path_name}")
            self.lbl_record_status.setText(f"Saved: {path_name} ({self._csv_rows} rows)")
        else:
            self.lbl_record_status.setText("Recorder: IDLE")

        self._csv_file = None
        self._csv_writer = None
        self.btn_record_csv.setChecked(False)
        self.btn_record_csv.setText("Record CSV")

    @Slot()
    def _on_preset_changed(self, preset_name: str) -> None:
        presets = self._config.get("presets", {})
        if preset_name not in presets:
            return
        vals = presets[preset_name]
        self._set_motion_spinboxes_from_plc(
            distance_pls=float(vals.get("distance", 500_000.0)),
            velocity_pls=float(vals.get("velocity", 1_000_000.0)),
            accel_pls=float(vals.get("accel", 500.0)),
            decel_pls=float(vals.get("decel", 500.0)),
            jerk=float(vals.get("jerk", 0.0)),
        )
        self._append_alarm("INFO", "PRESET", f"Loaded preset '{preset_name}'.")

    @Slot()
    def _on_save_preset_clicked(self) -> None:
        preset_name = self.cbo_preset.currentText().strip() or "Custom"
        presets = self._config.setdefault("presets", {})
        presets[preset_name] = {
            "distance": self._scaler.to_plc(self.spin_target_pos.value()),
            "velocity": self._scaler.to_plc(self.spin_target_vel.value()),
            "accel": self._scaler.to_plc(self.spin_accel.value()),
            "decel": self._scaler.to_plc(self.spin_decel.value()),
            "jerk": float(self.spin_jerk.value()),
        }
        self._save_ui_to_config()
        self._append_alarm("INFO", "PRESET", f"Saved preset '{preset_name}' to softhmi_config.json.")

    @Slot(str)
    def _on_unit_changed(self, new_unit: str) -> None:
        scales = self._config.setdefault("scales_by_unit", dict(DEFAULT_SCALES_BY_UNIT))
        new_scale = float(scales.get(new_unit, 1.0))
        self._switch_scaler(new_unit, new_scale)

    @Slot(float)
    def _on_scale_changed(self, new_scale: float) -> None:
        unit = self._scaler.unit
        scales = self._config.setdefault("scales_by_unit", dict(DEFAULT_SCALES_BY_UNIT))
        scales[unit] = max(1e-6, float(new_scale))
        self._switch_scaler(unit, scales[unit])

    def _switch_scaler(self, new_unit: str, new_scale: float) -> None:
        old_scaler = self._scaler
        dist_pls = old_scaler.to_plc(self.spin_target_pos.value())
        vel_pls = old_scaler.to_plc(self.spin_target_vel.value())
        accel_pls = old_scaler.to_plc(self.spin_accel.value())
        decel_pls = old_scaler.to_plc(self.spin_decel.value())
        jerk = float(self.spin_jerk.value())

        self._scaler = UnitScaler(new_unit, new_scale, self._scaler.pulses_per_rev)

        self.spin_pulses_per_unit.blockSignals(True)
        self.spin_pulses_per_unit.setValue(self._scaler.effective_scale)
        perms = get_permissions(self._active_role)
        self.spin_pulses_per_unit.setEnabled(perms.can_edit_scaling and (self._scaler.unit != "pls"))
        self.spin_pulses_per_unit.blockSignals(False)

        self._apply_unit_formatting()

        self.chk_require_ack.blockSignals(True)
        self.chk_require_ack.setChecked(bool(self._config.get("require_alarm_ack", False)))
        self.chk_require_ack.blockSignals(False)

        smc2_cfg = self._config.get("smc2_project", {})
        if isinstance(smc2_cfg, dict) and (smc2_cfg.get("plc_label") or smc2_cfg.get("drive_label")):
            self.hw_topology.set_hardware_labels(
                plc_label=smc2_cfg.get("plc_label"),
                drive_label=smc2_cfg.get("drive_label"),
            )
        self._set_motion_spinboxes_from_plc(dist_pls, vel_pls, accel_pls, decel_pls, jerk)

        if self._vel_buf or self._follow_err_buf:
            ratio = old_scaler.effective_scale / self._scaler.effective_scale
            buf_maxlen = self._time_buf.maxlen or TREND_HISTORY_POINTS
            t_list = list(self._time_buf)
            if self._vel_buf:
                self._vel_buf = deque((v * ratio for v in self._vel_buf), maxlen=buf_maxlen)
                self.curve_vel.setData(t_list, list(self._vel_buf))
            if self._follow_err_buf:
                self._follow_err_buf = deque((fe * ratio for fe in self._follow_err_buf), maxlen=buf_maxlen)
                if hasattr(self, "curve_follow_err") and len(self._follow_err_buf) == len(t_list):
                    self.curve_follow_err.setData(t_list, list(self._follow_err_buf))

        if self._last_snapshot is not None:
            self._on_telemetry_updated(self._last_snapshot)

    @Slot(float)
    def _on_ppr_changed(self, new_ppr: float) -> None:
        ppr = max(1.0, float(new_ppr))
        self._scaler.pulses_per_rev = ppr
        self._config["pulses_per_rev"] = ppr
        self.spin_target_vel.setMaximum(max(0.001, self._scaler.max_vel_display()))
        self.spin_seq_vel.setMaximum(max(0.001, self._scaler.max_vel_display()))
        self._update_target_vel_rpm()
        self._refresh_peak_stats_label()
        self._refresh_sequence_table()
        if hasattr(self, "travel_bar"):
            self.travel_bar.update_state(
                pos_pls=self._last_snapshot.actual_pos if self._last_snapshot is not None else 0.0,
                limit_pls=self._travel_limit_pls,
                display_scale=self._scaler.effective_scale,
                unit=self._scaler.unit,
                drv_pot=self._last_snapshot.drv_pot if self._last_snapshot is not None else False,
                drv_not=self._last_snapshot.drv_not if self._last_snapshot is not None else False,
                homed=self._last_snapshot.homed if self._last_snapshot is not None else False,
                fault=False,
            )
        if self._last_snapshot is not None:
            self._on_telemetry_updated(self._last_snapshot)

    @Slot()
    def _update_target_vel_rpm(self) -> None:
        raw_vel = self._scaler.clamp_vel_pls_s(self._scaler.to_plc(self.spin_target_vel.value()))
        rpm = self._scaler.to_rpm(raw_vel)
        self.lbl_target_vel_rpm.setText(f"({rpm:,.1f} RPM)")

    def _apply_unit_formatting(self) -> None:
        pos_dec = self._scaler.pos_decimals()
        vel_dec = self._scaler.vel_decimals()

        for sp in (self.spin_target_pos, self.spin_target_vel, self.spin_accel, self.spin_decel):
            sp.blockSignals(True)

        self.spin_target_pos.setSuffix(self._scaler.pos_suffix())
        self.spin_target_pos.setDecimals(pos_dec)
        self.spin_target_pos.setRange(-10_000_000.0, 10_000_000.0)

        self.spin_target_vel.setSuffix(self._scaler.vel_suffix())
        self.spin_target_vel.setDecimals(vel_dec)
        self.spin_target_vel.setRange(0.001, max(0.001, self._scaler.max_vel_display()))

        self.spin_accel.setSuffix(self._scaler.accel_suffix())
        self.spin_accel.setDecimals(vel_dec)
        self.spin_accel.setRange(0.001, 10_000_000.0)

        self.spin_decel.setSuffix(self._scaler.accel_suffix())
        self.spin_decel.setDecimals(vel_dec)
        self.spin_decel.setRange(0.001, 10_000_000.0)

        for sp in (self.spin_target_pos, self.spin_target_vel, self.spin_accel, self.spin_decel):
            sp.blockSignals(False)

        for sp in (self.spin_seq_dist, self.spin_seq_vel):
            sp.blockSignals(True)
        self.spin_seq_dist.setSuffix(self._scaler.pos_suffix())
        self.spin_seq_dist.setDecimals(pos_dec)
        self.spin_seq_vel.setSuffix(self._scaler.vel_suffix())
        self.spin_seq_vel.setDecimals(vel_dec)
        self.spin_seq_vel.setRange(0.001, max(0.001, self._scaler.max_vel_display()))
        for sp in (self.spin_seq_dist, self.spin_seq_vel):
            sp.blockSignals(False)

        self.grp_actual_pos.setTitle(f"Actual Position ({self._scaler.unit})")
        self.grp_actual_vel.setTitle(f"Actual Velocity ({self._scaler.unit}/s)")
        self.plot_widget.setLabel("left", "Velocity", units=f"{self._scaler.unit}/s", color="#38bdf8")
        self.lbl_scale_hint.setText(self._scaler.format_hint())
        self._refresh_peak_stats_label()
        self._refresh_sequence_table()
        if hasattr(self, "travel_bar"):
            self.travel_bar.update_state(
                pos_pls=self._last_snapshot.actual_pos if self._last_snapshot is not None else 0.0,
                limit_pls=self._travel_limit_pls,
                display_scale=self._scaler.effective_scale,
                unit=self._scaler.unit,
                drv_pot=self._last_snapshot.drv_pot if self._last_snapshot is not None else False,
                drv_not=self._last_snapshot.drv_not if self._last_snapshot is not None else False,
                homed=self._last_snapshot.homed if self._last_snapshot is not None else False,
                fault=False,
            )
        if self._last_snapshot is None:
            self.lbl_sts_pos_quick.setText(f"{0.0:.{pos_dec}f} {self._scaler.unit}")
            self.lbl_sts_vel_quick.setText(f"{0.0:.{vel_dec}f} {self._scaler.unit}/s (0.0 RPM)")
            self.lbl_actual_vel_rpm.setText("(0.0 RPM)")

    def _set_motion_spinboxes_from_plc(
        self,
        distance_pls: float,
        velocity_pls: float,
        accel_pls: float,
        decel_pls: float,
        jerk: float,
    ) -> None:
        for sp in (
            self.spin_target_pos,
            self.spin_target_vel,
            self.spin_accel,
            self.spin_decel,
            self.spin_jerk,
        ):
            sp.blockSignals(True)

        self.spin_target_pos.setValue(self._scaler.to_display(distance_pls))
        self.spin_target_vel.setValue(
            self._scaler.to_display(self._scaler.clamp_vel_pls_s(velocity_pls))
        )
        self.spin_accel.setValue(self._scaler.to_display(accel_pls))
        self.spin_decel.setValue(self._scaler.to_display(decel_pls))
        self.spin_jerk.setValue(jerk)

        for sp in (
            self.spin_target_pos,
            self.spin_target_vel,
            self.spin_accel,
            self.spin_decel,
            self.spin_jerk,
        ):
            sp.blockSignals(False)

        self._update_target_vel_rpm()

    @Slot()
    def _on_open_designer_clicked(self) -> None:
        if (
            self._designer_dialog is not None
            and shiboken6.isValid(self._designer_dialog)
            and self._designer_dialog.isVisible()
        ):
            self._designer_dialog.raise_()
            self._designer_dialog.activateWindow()
            return

        current_ui_cfg = self._config.get("ui_customization", DEFAULT_UI_CUSTOMIZATION)
        ur_cfg = self._config.get("user_roles", {})
        pin = str(ur_cfg.get("instructor_pin", self._config.get("operator_lock", {}).get("pin", DEFAULT_INSTRUCTOR_PIN)))
        eng_pin = str(ur_cfg.get("engineer_pin", DEFAULT_ENGINEER_PIN))
        dlg = HmiDesignerDialog(
            current_ui_cfg,
            self._default_labels,
            lock_pin=pin,
            engineer_pin=eng_pin,
            language=str(self._config.get("language", "en")),
            parent=self.window,
        )
        dlg.customization_applied.connect(
            lambda cfg, d=dlg: self._apply_designer_changes(cfg, d.get_lock_pin(), d.get_engineer_pin())
        )
        dlg.reset_requested.connect(self.reset_ui_customization)
        dlg.open_qt_designer_requested.connect(self._launch_external_qt_designer)
        dlg.export_setup_requested.connect(self._on_export_setup_clicked)
        dlg.import_setup_requested.connect(self._on_import_setup_clicked)
        self._designer_dialog = dlg
        dlg.show()

    def _apply_designer_changes(self, cfg: dict[str, Any], lock_pin: str, engineer_pin: str = DEFAULT_ENGINEER_PIN) -> None:
        clean_inst = hash_pin(str(lock_pin or DEFAULT_INSTRUCTOR_PIN))
        clean_eng = hash_pin(str(engineer_pin or DEFAULT_ENGINEER_PIN))
        op_lock = self._config.setdefault("operator_lock", {"enabled": False, "pin": clean_inst})
        op_lock["pin"] = clean_inst
        ur_cfg = self._config.setdefault(
            "user_roles",
            {"active_role": self._active_role, "instructor_pin": clean_inst, "engineer_pin": clean_eng},
        )
        ur_cfg["instructor_pin"] = clean_inst
        ur_cfg["engineer_pin"] = clean_eng
        self.apply_ui_customization(cfg, persist=True)

    @Slot()
    def _launch_external_qt_designer(self) -> None:
        try:
            ui_target = ensure_editable_ui_files(
                writable_app_dir(),
                resource_path("main_window.ui"),
                resource_path("styles.qss"),
            )
            watched = set(self._ui_watcher.files())
            if str(ui_target) not in watched:
                self._ui_watcher.addPath(str(ui_target))
            launch_designer(ui_target)
            self._append_alarm("INFO", "DESIGNER", f"Opened {ui_target.name} in Qt Designer (Advanced).")
            self.statusbar.showMessage(f"Qt Designer launched ({ui_target}). Save and click 'Reload UI'.")
        except Exception as exc:
            QMessageBox.warning(self.window, "Qt Designer Launch Error", str(exc))

    @Slot(str)
    def _on_external_ui_changed(self, path_str: str) -> None:
        if shiboken6.isValid(self.btn_reload_ui):
            self.btn_reload_ui.setText("Reload UI *")
        self.statusbar.showMessage(f"Detected changes in {Path(path_str).name}. Click 'Reload UI *' to apply.")
        if path_str not in self._ui_watcher.files() and Path(path_str).exists():
            self._ui_watcher.addPath(path_str)

    def _capture_default_labels(self) -> None:
        defaults: dict[str, str] = {}
        for obj_name, _ in CUSTOMIZABLE_LABELS:
            w = self.window.findChild(QWidget, obj_name)
            if isinstance(w, QGroupBox):
                defaults[obj_name] = w.title()
            elif isinstance(w, QPushButton):
                defaults[obj_name] = w.text()
        self._default_labels = defaults

    def _collect_extra_read_tags(self) -> list[str]:
        ui_cfg = self._config.get("ui_customization", DEFAULT_UI_CUSTOMIZATION)
        tags: list[str] = []
        for cw in ui_cfg.get("custom_widgets", []):
            tag = str(cw.get("plc_tag", "")).strip()
            if tag:
                tags.append(tag)
        for step in getattr(self, "_seq_steps", ()):
            io_tag = str(getattr(step, "io_tag", "")).strip()
            if io_tag and io_tag.lower() not in BUILTIN_SNAPSHOT_ALIASES:
                tags.append(io_tag)
        for w_tag in getattr(self, "_watch_tags", ()):
            w_clean = str(w_tag).strip()
            if w_clean:
                tags.append(w_clean)
        return list(dict.fromkeys(tags))

    def apply_language(self, lang: str, persist: bool = True) -> None:
        """Apply UI language (``'en'`` or ``'es'``) live across tabs, controls, and custom widgets."""
        clean_lang = set_language(lang)
        self._config["language"] = clean_lang

        tab_widget = self.window.findChild(QTabWidget, "tab_main")
        if tab_widget is not None:
            for idx, key in enumerate(("tab.motion", "tab.telemetry", "tab.diagnostics", "tab.sequence")):
                if idx < tab_widget.count():
                    tab_widget.setTabText(idx, t(key, lang=clean_lang))

        ui_cfg = self._config.get("ui_customization", DEFAULT_UI_CUSTOMIZATION)
        overrides = ui_cfg.get("label_overrides", {}) if isinstance(ui_cfg, dict) else {}

        widget_keys: list[tuple[QWidget, str, str]] = [
            (self.grp_axis_power, "grp.axis_power", "grp_axis_power"),
            (self.grp_jog_control, "grp.jog_control", "grp_jog_control"),
            (self.grp_move_relative, "grp.move_relative", "grp_move_relative"),
            (self.grp_motion_status, "grp.motion_status", "grp_motion_status"),
            (self.btn_reset, "btn.reset", "btn_reset"),
            (self.btn_home, "btn.home", "btn_home"),
            (self.btn_stop, "btn.stop", "btn_stop"),
            (self.btn_jog_rev, "btn.jog_rev", "btn_jog_rev"),
            (self.btn_jog_fwd, "btn.jog_fwd", "btn_jog_fwd"),
            (self.btn_move_rel, "btn.move_rel", "btn_move_rel"),
            (self.btn_profile_preview, "btn.profile_preview", ""),
            (self.chk_sim_mode, "chk.sim_mode", ""),
            (self.btn_open_designer, "btn.open_designer", ""),
            (self.btn_reload_ui, "btn.reload_ui", ""),
            (self.btn_manage_axes, "btn.manage_axes", ""),
            (self.btn_save_preset, "btn.save_preset", ""),
            (self.btn_record_csv, "btn.record_csv", ""),
            (self.chk_show_follow_err, "chk.follow_err", ""),
            (self.btn_export_chart, "btn.export_chart", ""),
            (self.btn_load_csv, "btn.load_csv", ""),
            (self.btn_export_report, "btn.export_report", ""),
            (self.btn_reset_peaks, "btn.reset_peaks", ""),
            (self.btn_verify_tags, "btn.verify_tags", ""),
            (self.btn_clear_log, "btn.clear_log", ""),
            (self.btn_load_smc2, "btn.load_smc2", ""),
            (self.btn_drive_params, "btn.drive_params", ""),
            (self.btn_tag_watch, "btn.tag_watch", ""),
            (self.btn_scan_drives, "btn.scan_drives", ""),
            (self.btn_refresh_drive_io, "btn.refresh_drive_io", ""),
            (self.btn_drive_history, "btn.drive_history", ""),
            (self.btn_commissioning_wizard, "btn.commissioning_wizard", ""),
            (self.btn_lab_exercises, "btn.lab_exercises", ""),
            (self.chk_require_ack, "chk.require_ack", ""),
            (self.btn_ack_selected, "btn.ack_selected", ""),
            (self.btn_ack_all, "btn.ack_all", ""),
            (self.btn_export_alarms, "btn.export_alarms", ""),
            (self.btn_seq_add, "btn.seq_add", ""),
            (self.btn_seq_teach, "btn.seq_teach", ""),
            (self.btn_seq_remove, "btn.seq_remove", ""),
            (self.btn_seq_run, "btn.seq_run", ""),
            (self.btn_seq_stop, "btn.seq_stop", ""),
            (self.btn_seq_save, "btn.seq_save", ""),
            (self.btn_seq_load, "btn.seq_load", ""),
            (self.chk_seq_loop, "chk.seq_loop", ""),
        ]
        for w, key, ov_key in widget_keys:
            if ov_key:
                self._default_labels[ov_key] = t(key, lang=clean_lang)
            if ov_key and str(overrides.get(ov_key, "")).strip():
                continue
            txt = t(key, lang=clean_lang)
            if isinstance(w, QGroupBox):
                w.setTitle(txt)
            elif isinstance(w, (QPushButton, QCheckBox)):
                w.setText(txt)

        self.btn_connect.setText(
            t("btn.disconnect", lang=clean_lang) if self.worker is not None else t("btn.connect", lang=clean_lang)
        )
        self.btn_pause_trend.setText(
            t("btn.resume_trend", lang=clean_lang) if self._trend_paused else t("btn.pause_trend", lang=clean_lang)
        )
        self.btn_servo_on.setText(
            t("btn.servo_on", lang=clean_lang) if self.btn_servo_on.isChecked() else t("btn.servo_off", lang=clean_lang)
        )
        if self._conn_state in ("connected", "sim", "disconnected", "error"):
            self._set_status_pill(self._conn_state, t(f"conn.{self._conn_state}", lang=clean_lang))
        if self.lbl_fault_banner.property("fault") != "true":
            self.lbl_fault_banner.setText(t("fault.normal", lang=clean_lang))
        if hasattr(self, "btn_operator_lock"):
            self.btn_operator_lock.setText(get_role_short_label(self._active_role, lang=clean_lang))
            self.btn_operator_lock.setToolTip(
                f"Active Role: {get_role_label(self._active_role, lang=clean_lang)}"
            )
        if hasattr(self, "lbl_g5_warn_banner") and self._last_snapshot is None:
            self.lbl_g5_warn_banner.setText(t("g5.warn_none", lang=clean_lang))
        if hasattr(self, "lbl_g5_sto_pill") and self._last_snapshot is None:
            self.lbl_g5_sto_pill.setText(t("g5.sto_safe", lang=clean_lang))

        self.hw_topology.update()
        self.motor_gauge.update()
        self.travel_bar.update()

        if persist and self._save_on_exit:
            self._save_ui_to_config()

    def apply_ui_customization(self, custom_cfg: dict[str, Any], persist: bool = True) -> None:
        """Apply theme, visibility, 2x2 card order, labels, and custom PLC widgets live."""
        cfg = copy.deepcopy(DEFAULT_UI_CUSTOMIZATION)
        cfg.update(custom_cfg)
        if "language" in cfg:
            self._config["language"] = normalize_language(cfg.pop("language"))
        self._config["ui_customization"] = cfg

        # 1. Branding & Theme
        station_title = str(cfg.get("station_title", "SoftHMI | NJ301-1100")).strip() or "SoftHMI | NJ301-1100"
        self.lbl_app_title.setText(station_title)
        self.window.setWindowTitle(f"{station_title} — Omron NJ301 / Accurax G5")
        self._apply_stylesheet()

        # 2. Panel Visibility
        self.frame_hw_status.setVisible(bool(cfg.get("show_hw_mimic", True)))
        self.frame_motor_visual.setVisible(bool(cfg.get("show_motor_gauge", True)))
        show_mc = bool(cfg.get("show_mc_interlocks", True))
        self.btn_mc_enable.setVisible(show_mc)
        self.btn_start_pg.setVisible(show_mc)

        show_adv = bool(cfg.get("show_advanced_profile", True))
        for w in (
            self.lbl_accel,
            self.spin_accel,
            self.lbl_decel,
            self.spin_decel,
            self.lbl_jerk,
            self.spin_jerk,
        ):
            w.setVisible(show_adv)

        show_csv = bool(cfg.get("show_csv_bar", True))
        self.btn_record_csv.setVisible(show_csv)
        self.lbl_record_status.setVisible(show_csv)

        # 3. 2x2 Card Order on Motion Tab
        card_map: dict[str, QGroupBox] = {
            "grp_axis_power": self.grp_axis_power,
            "grp_jog_control": self.grp_jog_control,
            "grp_move_relative": self.grp_move_relative,
            "grp_motion_status": self.grp_motion_status,
        }
        order = cfg.get("card_order", DEFAULT_CARD_ORDER)
        if not isinstance(order, list) or set(order) != set(DEFAULT_CARD_ORDER):
            order = list(DEFAULT_CARD_ORDER)
        grid = self.motion_grid_host.layout()
        if isinstance(grid, QGridLayout):
            positions = [(1, 0), (1, 1), (2, 0), (2, 1)]
            for key in DEFAULT_CARD_ORDER:
                grid.removeWidget(card_map[key])
            for key, (r, c) in zip(order, positions):
                grid.addWidget(card_map[key], r, c)

        # 4. Friendly Label Overrides
        overrides = cfg.get("label_overrides", {})
        for obj_name, _ in CUSTOMIZABLE_LABELS:
            w = self.window.findChild(QWidget, obj_name)
            text = str(overrides.get(obj_name, "")).strip() or self._default_labels.get(obj_name, "")
            if isinstance(w, QGroupBox):
                w.setTitle(text)
            elif isinstance(w, QPushButton):
                w.setText(text)

        # 5. Custom PLC-Bound Widgets
        self._rebuild_custom_widgets(cfg.get("custom_widgets", []))
        if self.worker is not None:
            self.worker.set_extra_read_tags(self._collect_extra_read_tags())

        self.apply_language(str(self._config.get("language", get_language())), persist=False)

        if persist and self._save_on_exit:
            self._save_ui_to_config()

    @Slot()
    def reset_ui_customization(self) -> None:
        """Restore all UI customization settings to factory defaults."""
        if getattr(sys, "frozen", False):
            for fname in ("main_window.ui", "styles.qss"):
                override = writable_app_dir() / fname
                if override.exists():
                    override.unlink(missing_ok=True)
        self.apply_ui_customization(copy.deepcopy(DEFAULT_UI_CUSTOMIZATION), persist=True)
        self._append_alarm("INFO", "DESIGNER", "Reset HMI Designer settings to defaults.")

    def _rebuild_custom_widgets(self, custom_widgets: list[dict[str, Any]]) -> None:
        layout = self.grp_custom_widgets.layout()
        if not isinstance(layout, QGridLayout):
            return

        self._custom_widget_refs.clear()
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not custom_widgets:
            self.grp_custom_widgets.setVisible(False)
            return

        self.grp_custom_widgets.setVisible(True)
        online = self._conn_state in ("connected", "sim")

        for idx, cw in enumerate(custom_widgets):
            w_type = str(cw.get("widget_type", "Pilot Lamp"))
            label = str(cw.get("label", "Custom"))
            tag = str(cw.get("plc_tag", "")).strip()
            on_color = str(cw.get("on_color", "green"))
            unit = str(cw.get("unit", ""))

            row = idx // 3
            col = idx % 3

            cell = QFrame(self.grp_custom_widgets)
            cell_lay = QHBoxLayout(cell)
            cell_lay.setContentsMargins(6, 4, 6, 4)
            cell_lay.setSpacing(8)

            if w_type == "Pilot Lamp":
                lamp = QLabel(cell)
                lamp.setProperty("lamp", "true")
                lamp.setProperty("state", "off")
                self._repolish(lamp)
                lbl = QLabel(label, cell)
                cell_lay.addWidget(lamp)
                cell_lay.addWidget(lbl, 1)
                self._custom_widget_refs.append({
                    "type": w_type,
                    "tag": tag,
                    "color": on_color,
                    "widget": lamp,
                })
            elif w_type == "Toggle Button":
                btn = QPushButton(label, cell)
                btn.setCheckable(True)
                btn.setEnabled(online)
                btn.clicked.connect(
                    lambda checked, t=tag: self._on_custom_tag_write(t, bool(checked))
                )
                cell_lay.addWidget(btn)
                self._custom_widget_refs.append({
                    "type": w_type,
                    "tag": tag,
                    "widget": btn,
                })
            elif w_type == "Momentary Button":
                btn = QPushButton(label, cell)
                btn.setEnabled(online)
                btn.pressed.connect(
                    lambda t=tag: self._on_custom_tag_write(t, True)
                )
                btn.released.connect(
                    lambda t=tag: self._on_custom_tag_write(t, False)
                )
                cell_lay.addWidget(btn)
                self._custom_widget_refs.append({
                    "type": w_type,
                    "tag": tag,
                    "widget": btn,
                })
            else:  # Numeric Readout
                lbl_cap = QLabel(f"{label}:", cell)
                lbl_val = QLabel(f"0.0 {unit}".strip(), cell)
                lbl_val.setStyleSheet("font-weight: 700; color: #38bdf8;")
                cell_lay.addWidget(lbl_cap)
                cell_lay.addWidget(lbl_val, 1)
                self._custom_widget_refs.append({
                    "type": w_type,
                    "tag": tag,
                    "unit": unit,
                    "widget": lbl_val,
                })

            layout.addWidget(cell, row, col)

    def _on_custom_tag_write(self, tag: str, value: Any) -> None:
        if self.worker is None:
            return
        logging.getLogger("softhmi.ui").info("[CUSTOM] Write %s = %r", tag, value)
        self.worker.enqueue_write(tag, value)

    def _update_custom_widgets(self, custom_values: dict[str, Any]) -> None:
        for ref in self._custom_widget_refs:
            widget = ref.get("widget")
            if widget is None or not shiboken6.isValid(widget):
                continue
            tag = ref["tag"]
            if tag not in custom_values or custom_values[tag] is None:
                continue
            val = custom_values[tag]
            w_type = ref["type"]
            if w_type == "Pilot Lamp":
                self._set_lamp(widget, ref["color"] if bool(val) else "off")
            elif w_type == "Toggle Button":
                widget.setChecked(bool(val))
            elif w_type == "Numeric Readout":
                unit = ref.get("unit", "")
                if isinstance(val, float):
                    txt = f"{val:,.2f} {unit}".strip()
                else:
                    txt = f"{val} {unit}".strip()
                widget.setText(txt)

    def _close_modeless_dialogs(self) -> None:
        """Close and clear all open modeless child dialogs cleanly."""
        for attr in (
            "_designer_dialog",
            "_drive_params_dialog",
            "_tag_watch_dialog",
            "_drive_scanner_dialog",
            "_drive_diag_dialog",
            "_tuning_dialog",
            "_maintenance_dialog",
            "_commissioning_dialog",
            "_profile_dialog",
            "_lab_dialog",
        ):
            dlg = getattr(self, attr, None)
            if dlg is not None and shiboken6.isValid(dlg):
                try:
                    dlg.close()
                except Exception:
                    pass
            setattr(self, attr, None)

    @Slot()
    def reload_ui(self) -> bool:
        """Reload main_window.ui and styles.qss safely without restarting the app."""
        old_window = self.window
        was_visible = old_window.isVisible()
        self._close_modeless_dialogs()
        self._disconnect()
        if self._save_on_exit:
            self._save_ui_to_config()

        try:
            new_window = self._load_ui()
        except Exception as exc:
            QMessageBox.warning(old_window, "Reload UI Failed", str(exc))
            return False

        try:
            if shiboken6.isValid(old_window):
                old_window.removeEventFilter(self)
            self.window = new_window
            self._apply_stylesheet()
            self._bind_widgets()
            self._capture_default_labels()
            self._apply_icons()
            self._setup_hw_topology()
            self._setup_travel_bar()
            self._setup_motor_gauge()
            self._setup_trend_chart()
            self._setup_alarm_table()
            self._setup_sequence_table()
            self._load_config_into_ui()
            self.apply_ui_customization(
                self._config.get("ui_customization", DEFAULT_UI_CUSTOMIZATION),
                persist=False,
            )
            self.apply_language(str(self._config.get("language", "en")), persist=False)
            self._connect_signals()
            self.set_user_role(self._active_role, persist=False)
            self._esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.window)
            self._esc_shortcut.activated.connect(self._on_escape_stop)
            self.window.installEventFilter(self)
            self._sync_sim_mode_ui(self.chk_sim_mode.isChecked())
            self._set_motion_controls_enabled(False)
            self._set_status_pill("disconnected", "● DISCONNECTED")
            self._refresh_hw_topology_offline()
            self.btn_reload_ui.setText("Reload UI")
            if was_visible:
                self.window.show()
            if shiboken6.isValid(old_window):
                old_window.close()
                old_window.deleteLater()
            self._append_alarm("INFO", "UI", "Reloaded main_window.ui and styles.qss.")
            return True
        except Exception as exc:
            self.window = old_window
            if shiboken6.isValid(old_window):
                old_window.installEventFilter(self)
            QMessageBox.warning(old_window, "Reload UI Failed", f"Reverted to previous UI:\n{exc}")
            return False

    def _refresh_hw_topology_offline(self) -> None:
        if hasattr(self, "travel_bar"):
            self.travel_bar.update_state(
                pos_pls=0.0,
                limit_pls=self._travel_limit_pls,
                display_scale=self._scaler.effective_scale,
                unit=self._scaler.unit,
            )
        self.hw_topology.update_state(
            conn_state=self._conn_state,
            ip_address=self.line_plc_ip.text().strip(),
            poll_ms=0.0,
            plc_run=False,
            ecat_ok=False,
            drv_main_pwr=False,
            drv_ready=False,
            servo_on=False,
            drive_fault=False,
            axis_error=False,
            error_id=0,
            drv_pot=False,
            drv_not=False,
            busy=False,
            homed=False,
            torque=0.0,
        )

    # --- Sysmac Project (.smc2) Auto-Import & G5 Drive Parameters ---

    def _seed_worker_sdo_from_config(self) -> None:
        if self.worker is None or not self.worker.sim_mode:
            return
        smc2_cfg = self._config.get("smc2_project", {})
        by_node = smc2_cfg.get("pn_params_by_node", {}) if isinstance(smc2_cfg, dict) else {}
        axes = self._get_axes_list()
        if by_node:
            for ax in axes:
                node_key = str(int(ax.get("ecat_node", 1) or 1))
                entry = by_node.get(node_key)
                pn_map = entry.get("pn_params", {}) if isinstance(entry, dict) else {}
                sdo_vals: dict[tuple[int, int], Any] = {}
                for idx_name, val in pn_map.items():
                    coe = pn_to_coe(str(idx_name))
                    if coe is not None:
                        try:
                            num = float(val)
                            sdo_vals[coe] = int(num) if num.is_integer() else num
                        except (TypeError, ValueError):
                            sdo_vals[coe] = val
                if sdo_vals:
                    self.worker.seed_sim_sdo(sdo_vals, axis_id=str(ax["axis_id"]))
            return
        pn_map = smc2_cfg.get("pn_params", {}) if isinstance(smc2_cfg, dict) else {}
        sdo_values: dict[tuple[int, int], Any] = {}
        for idx_name, val in pn_map.items():
            coe = pn_to_coe(str(idx_name))
            if coe is not None:
                try:
                    num = float(val)
                    sdo_values[coe] = int(num) if num.is_integer() else num
                except (TypeError, ValueError):
                    sdo_values[coe] = val
        if sdo_values:
            self.worker.seed_sim_sdo(sdo_values)

    def load_smc2_project(
        self,
        path: Path,
        apply_options: dict[str, bool] | None = None,
    ) -> Smc2Summary:
        """Read a Sysmac Studio ``.smc2`` archive and apply selected settings to SoftHMI."""
        summary = read_smc2(Path(path))
        self._apply_smc2_summary(summary, apply_options)
        return summary

    def _apply_smc2_summary(
        self,
        summary: Smc2Summary,
        apply_options: dict[str, bool] | None = None,
    ) -> None:
        if not get_permissions(self._active_role).can_load_smc2:
            self._append_alarm("WARN", "ROLE", "Blocked .smc2 apply: Engineer role required.")
            self.statusbar.showMessage("Permission denied: Engineer role required to load .smc2 projects.")
            return
        opts = {
            "apply_ip": True,
            "apply_profile": True,
            "apply_scaling": True,
            "apply_hw_labels": True,
            "apply_drive_params": True,
            "apply_soft_limits": any(ax.soft_limit_enabled for ax in summary.axes),
            "apply_axes": True,
        }
        if apply_options:
            opts.update(apply_options)

        self._smc2_summary = summary
        smc2_cfg = self._config.setdefault("smc2_project", {})
        if not isinstance(smc2_cfg, dict):
            smc2_cfg = {}
            self._config["smc2_project"] = smc2_cfg
        smc2_cfg["path"] = str(summary.path)
        smc2_cfg["project_name"] = summary.controller.project_name or summary.path.stem

        is_idle = self.worker is None
        if opts["apply_ip"] and is_idle and summary.controller.ip_address:
            self.line_plc_ip.setText(summary.controller.ip_address)

        if opts["apply_profile"] and is_idle:
            p_idx = self.cbo_tag_profile.findText(summary.recommended_profile)
            if p_idx >= 0:
                self.cbo_tag_profile.setCurrentIndex(p_idx)

        if opts.get("apply_axes", True) and summary.axes:
            existing_by_id = {ax["axis_id"]: ax for ax in self._get_axes_list()}
            imported_axes = []
            for ax_cfg in axis_configs_from_smc2(summary):
                ax_dict = ax_cfg.to_dict()
                prev = existing_by_id.get(ax_dict["axis_id"])
                if prev:
                    for m_key in ("distance", "velocity", "accel", "decel", "jerk"):
                        ax_dict[m_key] = prev.get(m_key, ax_dict[m_key])
                    if not opts["apply_scaling"]:
                        ax_dict["display_unit"] = prev.get("display_unit", ax_dict["display_unit"])
                        ax_dict["scales_by_unit"] = prev.get("scales_by_unit", ax_dict["scales_by_unit"])
                        ax_dict["pulses_per_rev"] = prev.get("pulses_per_rev", ax_dict["pulses_per_rev"])
                    if not opts["apply_soft_limits"]:
                        ax_dict["travel_limit_pls"] = prev.get("travel_limit_pls", ax_dict["travel_limit_pls"])
                elif not opts["apply_soft_limits"]:
                    ax_dict["travel_limit_pls"] = MotionSimulator.SOFT_LIMIT_UNITS
                imported_axes.append(ax_dict)
            target_aid = (
                self._active_axis_id
                if self._active_axis_id in {a["axis_id"] for a in imported_axes}
                else imported_axes[0]["axis_id"]
            )
            self.apply_axes_config(imported_axes, active_axis_id=target_aid, persist=False)
        else:
            if opts["apply_scaling"] and summary.axes:
                ax = summary.axes[0]
                self.spin_pulses_per_rev.blockSignals(True)
                self.spin_pulses_per_rev.setValue(ax.pulses_per_rev)
                self.spin_pulses_per_rev.blockSignals(False)
                self._on_ppr_changed(ax.pulses_per_rev)

                scales = self._config.setdefault("scales_by_unit", dict(DEFAULT_SCALES_BY_UNIT))
                if ax.unit_label != "pls":
                    scales[ax.unit_label] = max(1e-6, float(ax.pulses_per_unit))
                self.cbo_display_unit.blockSignals(True)
                u_idx = self.cbo_display_unit.findText(ax.unit_label)
                if u_idx >= 0:
                    self.cbo_display_unit.setCurrentIndex(u_idx)
                self.cbo_display_unit.blockSignals(False)
                self._switch_scaler(ax.unit_label, float(scales.get(ax.unit_label, 1.0)))

            if opts["apply_soft_limits"] and summary.axes and summary.axes[0].soft_limit_enabled:
                ax = summary.axes[0]
                lim_disp = max(abs(ax.soft_limit_pos), abs(ax.soft_limit_neg))
                lim_pls = max(1.0, lim_disp * ax.pulses_per_unit)
                self._travel_limit_pls = lim_pls
                smc2_cfg["travel_limit_pls"] = lim_pls

        if opts["apply_hw_labels"]:
            plc_lbl = f"OMRON {summary.controller.model} PLC"
            if summary.drives:
                d = summary.drives[0]
                active_ax_cfg = self._get_active_axis_dict()
                drv_model = str(active_ax_cfg.get("drive_model", d.model))
                drv_lbl = (
                    f"ACCURAX G5 ({drv_model} | {active_ax_cfg['axis_id']})"
                    if len(self._get_axes_list()) > 1
                    else f"ACCURAX G5 ({drv_model})"
                )
                smc2_cfg["ecat_node"] = d.node_address
                smc2_cfg["drive_model"] = d.model
                smc2_cfg["drive_firmware"] = d.firmware
            else:
                drv_lbl = None
            smc2_cfg["plc_label"] = plc_lbl
            if drv_lbl:
                smc2_cfg["drive_label"] = drv_lbl
            self.hw_topology.set_hardware_labels(plc_label=plc_lbl, drive_label=drv_lbl)

        if opts["apply_drive_params"] and summary.drives:
            d = summary.drives[0]
            smc2_cfg["ecat_node"] = d.node_address
            smc2_cfg["drive_model"] = d.model
            smc2_cfg["drive_firmware"] = d.firmware
            smc2_cfg["pn_params"] = {p.index: p.value for p in d.parameters}
            smc2_cfg["pn_params_by_node"] = {
                str(drv.node_address): {
                    "model": drv.model,
                    "firmware": drv.firmware,
                    "pn_params": {p.index: p.value for p in drv.parameters},
                }
                for drv in summary.drives
            }
            self._seed_worker_sdo_from_config()

        if self._last_snapshot is not None:
            self._on_telemetry_updated(self._last_snapshot)
        else:
            self._refresh_hw_topology_offline()

        if self._drive_params_dialog is not None and shiboken6.isValid(self._drive_params_dialog):
            drv, proj_name = self._current_drive_info()
            active_node = int(self._get_active_axis_dict().get("ecat_node", 1) or 1)
            self._drive_params_dialog.set_default_node_adr(active_node)
            self._drive_params_dialog.set_project_params(drv, proj_name)

        self._save_ui_to_config()
        self._append_alarm(
            "INFO",
            "SMC2",
            f"Loaded {summary.path.name}: {summary.controller.model} ({summary.controller.ip_address}), "
            f"{len(summary.published_global_names)} published globals.",
        )

    @Slot()
    def _on_load_smc2_clicked(self) -> None:
        if not get_permissions(self._active_role).can_load_smc2:
            self._append_alarm("WARN", "ROLE", "Blocked .smc2 load: Engineer role required.")
            self.statusbar.showMessage("Permission denied: Engineer role required to load .smc2 projects.")
            return
        dlg = Smc2ImportDialog(
            summary=self._smc2_summary,
            on_apply=self._apply_smc2_summary,
            on_open_drive_params=self._on_drive_params_clicked,
            parent=self.window,
        )
        dlg.exec()

    def _current_drive_info(self) -> tuple[ServoDriveInfo | None, str]:
        active_ax = self._get_active_axis_dict()
        active_node = int(active_ax.get("ecat_node", 1) or 1)
        if self._smc2_summary is not None and self._smc2_summary.drives:
            proj_title = self._smc2_summary.controller.project_name or self._smc2_summary.path.stem
            matched = next((d for d in self._smc2_summary.drives if d.node_address == active_node), None)
            return matched or self._smc2_summary.drives[0], proj_title
        smc2_cfg = self._config.get("smc2_project", {})
        by_node = smc2_cfg.get("pn_params_by_node", {}) if isinstance(smc2_cfg, dict) else {}
        node_entry = by_node.get(str(active_node)) if isinstance(by_node, dict) else None
        if isinstance(node_entry, dict) and node_entry.get("pn_params"):
            pn_map = node_entry["pn_params"]
            drv_model = str(node_entry.get("model", active_ax.get("drive_model", "R88D-KN02H-ECT")))
            drv_fw = str(node_entry.get("firmware", ""))
            drv_node = active_node
        else:
            pn_map = smc2_cfg.get("pn_params", {}) if isinstance(smc2_cfg, dict) else {}
            drv_model = str(smc2_cfg.get("drive_model", "R88D-KN02H-ECT"))
            drv_fw = str(smc2_cfg.get("drive_firmware", ""))
            drv_node = int(smc2_cfg.get("ecat_node", active_node) or active_node)
        if pn_map:
            params: list[ServoParam] = []
            for idx_name, val in pn_map.items():
                coe = pn_to_coe(str(idx_name))
                desc, unit, cat = lookup_g5_param(str(idx_name))
                params.append(
                    ServoParam(
                        index=str(idx_name),
                        value=str(val),
                        coe_index=coe[0] if coe else None,
                        coe_subindex=coe[1] if coe else 0,
                        description=desc,
                        unit=unit,
                        category=cat,
                    )
                )
            drv = ServoDriveInfo(
                model=drv_model,
                firmware=drv_fw,
                node_address=drv_node,
                parameters=params,
            )
            return drv, str(smc2_cfg.get("project_name", ""))
        return None, ""

    def _sync_drive_params_permissions(self) -> None:
        if self._drive_params_dialog is not None and shiboken6.isValid(self._drive_params_dialog):
            is_online = self.worker is not None and self._conn_state in ("connected", "sim")
            perms = get_permissions(self._active_role)
            self._drive_params_dialog.set_write_permission(
                perms.can_write_drive_sdo,
                is_online,
                can_load_smc2=perms.can_load_smc2,
            )

    @Slot()
    def _on_drive_params_clicked(self) -> None:
        drv, proj_name = self._current_drive_info()
        active_node = int(self._get_active_axis_dict().get("ecat_node", 1) or 1)
        if self._drive_params_dialog is None or not shiboken6.isValid(self._drive_params_dialog):
            self._drive_params_dialog = DriveParamsDialog(
                drive_info=drv,
                project_name=proj_name,
                on_read_live=self._request_live_sdo_reads,
                on_load_smc2=self._on_load_smc2_clicked,
                on_write_live=self._request_live_sdo_writes,
                on_open_tuning=self._on_open_tuning_assistant,
                on_open_maintenance=self._on_open_maintenance_dialog,
                travel_limit_pls=self._travel_limit_pls,
                default_node_adr=active_node,
                parent=self.window,
            )
        else:
            self._drive_params_dialog.set_default_node_adr(active_node)
            self._drive_params_dialog.set_project_params(drv, proj_name)
            self._drive_params_dialog.set_travel_limit_pls(self._travel_limit_pls)
        self._sync_drive_params_permissions()
        self._drive_params_dialog.show()
        self._drive_params_dialog.raise_()
        self._drive_params_dialog.activateWindow()

    def _sync_tuning_permissions(self) -> None:
        if self._tuning_dialog is not None and shiboken6.isValid(self._tuning_dialog):
            is_online = self.worker is not None and self._conn_state in ("connected", "sim")
            can_write = get_permissions(self._active_role).can_write_drive_sdo
            self._tuning_dialog.set_permissions(can_write, is_online)

    @Slot()
    def _on_open_tuning_assistant(self) -> None:
        drv, proj_name = self._current_drive_info()
        ax = self._get_active_axis_dict()
        node = drv.node_address if drv is not None else int(ax.get("ecat_node", 1) or 1)
        model = drv.model if drv is not None else str(ax.get("drive_model", "R88D-KN02H-ECT"))
        if self._tuning_dialog is None or not shiboken6.isValid(self._tuning_dialog):
            self._tuning_dialog = TuningAssistantDialog(
                node_adr=node,
                drive_model=model,
                project_name=proj_name,
                on_write_live=self._request_live_sdo_writes,
                on_reset_peak_fe=self._on_reset_peaks_clicked,
                parent=self.window,
            )
        else:
            self._tuning_dialog.set_target(node, model, proj_name)
        self._sync_tuning_permissions()
        self._tuning_dialog.show()
        self._tuning_dialog.raise_()
        self._tuning_dialog.activateWindow()

    def _get_active_maintenance_record(self) -> DriveMaintenanceRecord:
        ax = self._get_active_axis_dict()
        node = int(ax.get("ecat_node", 1) or 1)
        drive_key = f"Node {node}"
        drive_model = str(ax.get("drive_model", "R88D-KN02H-ECT") or "R88D-KN02H-ECT")
        records = self._config.setdefault("maintenance_records", {})
        raw = records.get(drive_key)
        if isinstance(raw, dict):
            rec = DriveMaintenanceRecord.from_dict(raw, default_key=drive_key)
        else:
            motor = "R88M-K20030H-BS2"
            rec = DriveMaintenanceRecord(
                drive_key=drive_key,
                drive_model=drive_model,
                motor_model=motor,
                is_absolute_encoder=is_absolute_motor(motor),
            )
            records[drive_key] = rec.to_dict()
        return rec

    def _update_maintenance_counters(self, snap: TelemetrySnapshot) -> None:
        records = self._config.setdefault("maintenance_records", {})
        rec = self._get_active_maintenance_record()
        now_ts = float(snap.timestamp)
        if self._last_maint_ts is not None and 0.0 < (now_ts - self._last_maint_ts) < 5.0:
            rec.operating_hours += (now_ts - self._last_maint_ts) / 3600.0
        self._last_maint_ts = now_ts
        if snap.servo_on and not self._last_maint_servo_on:
            rec.servo_on_cycles += 1
        self._last_maint_servo_on = bool(snap.servo_on)
        records[rec.drive_key] = rec.to_dict()
        if self._maintenance_dialog is not None and shiboken6.isValid(self._maintenance_dialog):
            self._sync_maintenance_permissions()

    def _sync_maintenance_permissions(self) -> None:
        if self._maintenance_dialog is not None and shiboken6.isValid(self._maintenance_dialog):
            is_online = self.worker is not None and self._conn_state in ("connected", "sim")
            can_write = get_permissions(self._active_role).can_write_drive_sdo
            servo_on = bool(getattr(self._last_snapshot, "servo_on", False))
            self._maintenance_dialog.set_permissions(can_write, is_online, servo_on)

    def _on_save_maintenance_record(self, rec: DriveMaintenanceRecord) -> None:
        records = self._config.setdefault("maintenance_records", {})
        records[rec.drive_key] = rec.to_dict()
        if self._drive_params_dialog is not None and shiboken6.isValid(self._drive_params_dialog):
            self._drive_params_dialog.set_motor_model(rec.motor_model)
        if self._save_on_exit:
            self._save_ui_to_config()

    @Slot()
    def _on_open_maintenance_dialog(self) -> None:
        ax = self._get_active_axis_dict()
        node = int(ax.get("ecat_node", 1) or 1)
        rec = self._get_active_maintenance_record()
        if self._maintenance_dialog is None or not shiboken6.isValid(self._maintenance_dialog):
            self._maintenance_dialog = MaintenanceDialog(
                record=rec,
                node_adr=node,
                on_save_record=self._on_save_maintenance_record,
                on_write_live=self._request_live_sdo_writes,
                parent=self.window,
            )
        else:
            self._maintenance_dialog.set_record(rec, node)
        self._sync_maintenance_permissions()
        self._maintenance_dialog.show()
        self._maintenance_dialog.raise_()
        self._maintenance_dialog.activateWindow()

    def _sync_commissioning_permissions(self) -> None:
        if self._commissioning_dialog is not None and shiboken6.isValid(self._commissioning_dialog):
            is_online = self.worker is not None and self._conn_state in ("connected", "sim")
            can_write = get_permissions(self._active_role).can_write_drive_sdo
            self._commissioning_dialog.set_permissions(can_write, is_online)

    @Slot()
    def _on_open_commissioning_wizard(self) -> None:
        ax = self._get_active_axis_dict()
        node = int(ax.get("ecat_node", 1) or 1)
        drv_model = str(ax.get("drive_model", "R88D-KN02H-ECT") or "R88D-KN02H-ECT")
        rec = self._get_active_maintenance_record()
        ip_addr = self.line_plc_ip.text().strip() or "192.168.250.1"
        if self._commissioning_dialog is None or not shiboken6.isValid(self._commissioning_dialog):
            self._commissioning_dialog = CommissioningWizardDialog(
                state=self._commissioning_state,
                on_write_live=self._request_live_sdo_writes,
                parent=self.window,
            )
        self._commissioning_dialog.set_target(drv_model, rec.motor_model, ip_addr, node)
        self._sync_commissioning_permissions()
        self._commissioning_dialog.show()
        self._commissioning_dialog.raise_()
        self._commissioning_dialog.activateWindow()

    def _pull_tab1_motion_params(self) -> dict[str, float]:
        return {
            "distance": self._scaler.to_plc(self.spin_target_pos.value()),
            "velocity": self._scaler.to_plc(self.spin_target_vel.value()),
            "accel": self._scaler.to_plc(self.spin_accel.value()),
            "decel": self._scaler.to_plc(self.spin_decel.value()),
            "jerk": float(self.spin_jerk.value()),
            "pulses_per_rev": self._scaler.pulses_per_rev,
        }

    def _apply_profile_to_tab1(
        self,
        distance_pls: float,
        velocity_pls_s: float,
        accel_pls_s2: float,
        decel_pls_s2: float,
        jerk_pls_s3: float,
    ) -> None:
        self.spin_target_pos.setValue(self._scaler.to_display(distance_pls))
        self.spin_target_vel.setValue(self._scaler.to_display(velocity_pls_s))
        self.spin_accel.setValue(self._scaler.to_display(accel_pls_s2))
        self.spin_decel.setValue(self._scaler.to_display(decel_pls_s2))
        self.spin_jerk.setValue(float(jerk_pls_s3))

    @Slot()
    def _on_open_profile_preview(self) -> None:
        params = self._pull_tab1_motion_params()
        if self._profile_dialog is None or not shiboken6.isValid(self._profile_dialog):
            self._profile_dialog = MotionProfileDialog(
                distance_pls=params["distance"],
                velocity_pls_s=params["velocity"],
                accel_pls_s2=params["accel"],
                decel_pls_s2=params["decel"],
                jerk_pls_s3=params["jerk"],
                pulses_per_rev=params["pulses_per_rev"],
                on_pull_tab1=self._pull_tab1_motion_params,
                on_apply_tab1=self._apply_profile_to_tab1,
                parent=self.window,
            )
        else:
            self._profile_dialog.set_parameters(
                params["distance"],
                params["velocity"],
                params["accel"],
                params["decel"],
                params["jerk"],
                params["pulses_per_rev"],
            )
        self._profile_dialog.show()
        self._profile_dialog.raise_()
        self._profile_dialog.activateWindow()

    @Slot()
    def _on_open_lab_exercises(self) -> None:
        if self._lab_dialog is None or not shiboken6.isValid(self._lab_dialog):
            self._lab_dialog = LabExercisesDialog(self._lab_tracker, parent=self.window)
        else:
            self._lab_dialog.refresh_ui()
        self._lab_dialog.show()
        self._lab_dialog.raise_()
        self._lab_dialog.activateWindow()

    def _request_live_sdo_reads(self, node_adr: int, items: list[dict[str, Any]]) -> None:
        if self.worker is None:
            QMessageBox.information(
                self.window,
                "Not Connected",
                "Connect in Simulation Mode or to a live NJ301 PLC before reading drive CoE parameters.",
            )
            return
        self.worker.enqueue_sdo_reads(node_adr, items)

    def _request_live_sdo_writes(self, node_adr: int, items: list[dict[str, Any]]) -> None:
        if not get_permissions(self._active_role).can_write_drive_sdo:
            QMessageBox.warning(
                self.window,
                "Engineer Role Required",
                "Switch to Engineer role before writing CoE SDO parameters to the Servo Drive.",
            )
            return
        if self.worker is None:
            QMessageBox.information(
                self.window,
                "Not Connected",
                "Connect in Simulation Mode or to a live NJ301 PLC before writing drive CoE parameters.",
            )
            return
        self.worker.enqueue_sdo_writes(node_adr, items)

    @Slot(dict)
    def _on_sdo_read_completed(self, result: dict[str, Any]) -> None:
        if self._drive_params_dialog is not None and shiboken6.isValid(self._drive_params_dialog):
            self._drive_params_dialog.on_sdo_result(result)

    @Slot(dict)
    def _on_sdo_write_result(self, result: dict[str, Any]) -> None:
        if self._drive_params_dialog is not None and shiboken6.isValid(self._drive_params_dialog):
            self._drive_params_dialog.on_sdo_write_result(result)
        if self._maintenance_dialog is not None and shiboken6.isValid(self._maintenance_dialog):
            self._maintenance_dialog.on_sdo_write_result(result)
        key = str(result.get("key", ""))
        if result.get("ok") and result.get("readback_match", True):
            self._append_alarm("INFO", "SDO", f"SDO write OK: {key} = {result.get('value')}")
        else:
            self._append_alarm("ALARM", "SDO", f"SDO write failed ({key}): {result.get('error', '')}")

    # --- Live PLC Tag Watch & Symbol Browser ---

    def _sync_tag_watch_permissions(self) -> None:
        if self._tag_watch_dialog is not None and shiboken6.isValid(self._tag_watch_dialog):
            is_online = self.worker is not None and self._conn_state in ("connected", "sim")
            self._tag_watch_dialog.set_write_permission(
                self._active_role == ROLE_ENGINEER,
                is_online,
            )

    @Slot()
    def _on_tag_watch_clicked(self) -> None:
        if self._tag_watch_dialog is None or not shiboken6.isValid(self._tag_watch_dialog):
            self._tag_watch_dialog = TagWatchDialog(
                initial_watch_tags=self._watch_tags,
                on_refresh_symbols=self._request_tag_watch_symbols,
                on_watch_tags_changed=self._on_watch_tags_changed,
                on_write_tag=self._on_tag_watch_write,
                parent=self.window,
            )
        self._sync_tag_watch_permissions()
        self._tag_watch_dialog.show()
        self._tag_watch_dialog.raise_()
        self._tag_watch_dialog.activateWindow()
        self._request_tag_watch_symbols()

    def _request_tag_watch_symbols(self) -> None:
        if self.worker is not None:
            self.worker.request_symbol_list()

    @Slot(list)
    def _on_symbols_discovered(self, symbols: list[dict[str, Any]]) -> None:
        if self._tag_watch_dialog is not None and shiboken6.isValid(self._tag_watch_dialog):
            self._tag_watch_dialog.set_symbols(symbols)

    # --- EtherCAT Servo Drive Network Scanner ---

    def _sync_drive_scanner_permissions(self) -> None:
        if self._drive_scanner_dialog is not None and shiboken6.isValid(self._drive_scanner_dialog):
            is_online = self.worker is not None and self._conn_state in ("connected", "sim")
            self._drive_scanner_dialog.set_permissions(
                self._active_role == ROLE_ENGINEER,
                is_online,
            )

    @Slot()
    def _on_scan_drives_clicked(self) -> None:
        nodes = [int(ax.get("ecat_node", 1) or 1) for ax in self._get_axes_list()]
        if self._drive_scanner_dialog is None or not shiboken6.isValid(self._drive_scanner_dialog):
            self._drive_scanner_dialog = DriveScannerDialog(
                initial_range="1-8",
                configured_nodes=nodes,
                on_start_scan=self._request_drive_scan,
                on_cancel_scan=self._cancel_drive_scan,
                on_bind_axis=self._on_bind_scanned_drive,
                parent=self.window,
            )
        else:
            self._drive_scanner_dialog.set_configured_nodes(nodes)
        self._sync_drive_scanner_permissions()
        self._drive_scanner_dialog.show()
        self._drive_scanner_dialog.raise_()
        self._drive_scanner_dialog.activateWindow()

    def _request_drive_scan(self, nodes: list[int]) -> None:
        if self.worker is None:
            QMessageBox.information(
                self.window,
                "Not Connected",
                "Connect in Simulation Mode or to a live NJ301 PLC before scanning EtherCAT drives.",
            )
            return
        self.worker.enqueue_drive_scan(nodes)

    def _cancel_drive_scan(self) -> None:
        if self.worker is not None:
            self.worker.cancel_drive_scan()

    @Slot(int, int, int)
    def _on_drive_scan_progress(self, done: int, total: int, current_node: int) -> None:
        if self._drive_scanner_dialog is not None and shiboken6.isValid(self._drive_scanner_dialog):
            self._drive_scanner_dialog.on_scan_progress(done, total, current_node)

    @Slot(list)
    def _on_drive_scan_finished(self, results: list[Any]) -> None:
        if self._drive_scanner_dialog is not None and shiboken6.isValid(self._drive_scanner_dialog):
            self._drive_scanner_dialog.on_scan_finished(results)

    def _on_bind_scanned_drive(self, result: DriveScanResult) -> None:
        if not get_permissions(self._active_role).can_edit_tag_profile:
            self._append_alarm("WARN", "ROLE", "Blocked drive bind: Engineer role required.")
            self.statusbar.showMessage("Permission denied: Engineer role required to bind drives.")
            return
        ax = self._get_active_axis_dict()
        ax["ecat_node"] = int(result.node_adr)
        ax["drive_model"] = str(result.device_name or "R88D-KN02H-ECT")
        self._load_active_axis_into_ui()
        if self._drive_params_dialog is not None and shiboken6.isValid(self._drive_params_dialog):
            self._drive_params_dialog.set_default_node_adr(int(result.node_adr))
        if self.worker is not None:
            self.worker.update_axes(self._get_axes_list(), self._active_axis_id)
        self._save_ui_to_config()
        self._append_alarm(
            "INFO",
            "ECAT",
            f"Bound {ax['axis_id']} to Node {result.node_adr} ({ax['drive_model']}).",
        )
        self.statusbar.showMessage(f"Bound {ax['axis_id']} to Node {result.node_adr} ({ax['drive_model']}).")

    # --- Accurax G5 Statusword, CN1/CN8 I/O & 10F3 Diagnosis History ---

    def _sync_drive_diag_permissions(self) -> None:
        is_online = self.worker is not None and self._conn_state in ("connected", "sim")
        if hasattr(self, "btn_refresh_drive_io"):
            self.btn_refresh_drive_io.setEnabled(is_online)
        if self._drive_diag_dialog is not None and shiboken6.isValid(self._drive_diag_dialog):
            can_write = get_permissions(self._active_role).can_write_drive_sdo
            self._drive_diag_dialog.set_permissions(can_write, is_online)

    @Slot()
    def _on_refresh_drive_io_clicked(self) -> None:
        if self.worker is None:
            return
        node = int(self._get_active_axis_dict().get("ecat_node", 1) or 1)
        self.worker.refresh_drive_io_status(node)

    @Slot()
    def _on_drive_history_clicked(self) -> None:
        node = int(self._get_active_axis_dict().get("ecat_node", 1) or 1)
        if self._drive_diag_dialog is None or not shiboken6.isValid(self._drive_diag_dialog):
            self._drive_diag_dialog = DriveDiagDialog(
                node_adr=node,
                on_refresh=self._request_drive_diag_refresh,
                on_error_reset=self._on_drive_error_reset_requested,
                on_clear_history=self._on_clear_drive_history_requested,
                on_merge_alarms=self._on_merge_diag_history_to_alarms,
                on_arm_tp=self._on_arm_touch_probe_requested,
                on_sim_latch=self._on_sim_latch_requested,
                on_read_tp=self._on_read_touch_probe_requested,
                parent=self.window,
            )
        else:
            self._drive_diag_dialog.set_node_adr(node)
        self._sync_drive_diag_permissions()
        self._drive_diag_dialog.show()
        self._drive_diag_dialog.raise_()
        self._drive_diag_dialog.activateWindow()
        if self.worker is not None and self._conn_state in ("connected", "sim"):
            self._request_drive_diag_refresh(node)

    def _request_drive_diag_refresh(self, node_adr: int) -> None:
        if self.worker is None:
            return
        self.worker.refresh_drive_io_status(node_adr)
        self.worker.enqueue_diag_history_read(node_adr)

    @Slot(dict)
    def _on_drive_io_updated(self, payload: dict[str, Any]) -> None:
        sw = decode_cia402_statusword(int(payload.get("statusword", 0)))
        din = decode_g5_digital_inputs(int(payload.get("digital_inputs", 0)))
        self.lbl_g5_state_pill.setText(f"CiA 402: {sw.state_name}")
        if din.sto_active:
            self.lbl_g5_sto_pill.setText("STO: ACTIVE")
            self.lbl_g5_sto_pill.setStyleSheet("color: #ef4444; font-weight: 700;")
        else:
            self.lbl_g5_sto_pill.setText("STO: SAFE")
            self.lbl_g5_sto_pill.setStyleSheet("color: #10b981; font-weight: 600;")
        if self._drive_diag_dialog is not None and shiboken6.isValid(self._drive_diag_dialog):
            self._drive_diag_dialog.update_drive_io(payload)

    @Slot(dict)
    def _on_diag_history_loaded(self, payload: dict[str, Any]) -> None:
        if self._drive_diag_dialog is not None and shiboken6.isValid(self._drive_diag_dialog):
            self._drive_diag_dialog.update_diag_history(payload)

    def _on_drive_error_reset_requested(self, node_adr: int) -> None:
        self._request_live_sdo_writes(
            node_adr,
            [{"key": "Error Reset (4107)", "index": 0x4107, "subindex": 0, "value": G5_MAGIC_ERROR_RESET, "verify": False}],
        )
        if self.worker is not None:
            self._request_drive_diag_refresh(node_adr)

    def _on_clear_drive_history_requested(self, node_adr: int) -> None:
        self._request_live_sdo_writes(
            node_adr,
            [{"key": "Clear History (2100)", "index": 0x2100, "subindex": 0, "value": G5_MAGIC_CLEAR_HISTORY, "verify": False}],
        )
        if self.worker is not None:
            self.worker.enqueue_diag_history_read(node_adr)

    def _on_merge_diag_history_to_alarms(self, entries: list[DiagHistoryEntry]) -> None:
        for entry in entries:
            if entry.severity == "EMPTY":
                continue
            lvl = "WARN" if entry.severity == "WARN" else "FAULT"
            self._append_alarm(lvl, "G5_10F3", f"[{entry.code_hex}] {entry.title}")

    def _on_arm_touch_probe_requested(self, node_adr: int) -> None:
        self._request_live_sdo_writes(
            node_adr,
            [{"key": "Touch Probe (60B8)", "index": 0x60B8, "subindex": 0, "value": 0x0011, "verify": True}],
        )

    def _on_sim_latch_requested(self) -> None:
        if self.worker is not None and self.worker.sim_mode:
            self.worker.trigger_sim_touch_probe(probe=1, edge="pos")

    def _on_read_touch_probe_requested(self, node_adr: int) -> None:
        if self.worker is not None:
            self.worker.read_touch_probe_status(node_adr)

    @Slot(dict)
    def _on_touch_probe_updated(self, payload: dict[str, Any]) -> None:
        if self._drive_diag_dialog is not None and shiboken6.isValid(self._drive_diag_dialog):
            self._drive_diag_dialog.update_touch_probe(payload)

    def _on_watch_tags_changed(self, tags: list[str]) -> None:
        self._watch_tags = list(dict.fromkeys(str(t).strip() for t in tags if str(t).strip()))
        self._config["watch_tags"] = list(self._watch_tags)
        if self.worker is not None:
            self.worker.set_extra_read_tags(self._collect_extra_read_tags())
        if self._save_on_exit:
            self._save_ui_to_config()

    def _on_tag_watch_write(self, tag_name: str, value: Any) -> None:
        if self._active_role != ROLE_ENGINEER or self.worker is None:
            return
        self.worker.enqueue_write(tag_name, value)
        self._append_alarm("WARN", "TAGWATCH", f"Engineer wrote {tag_name} = {value!r}")

    @Slot()
    def _on_escape_stop(self) -> None:
        if self.worker is not None:
            self._on_stop_clicked()

    def _set_motion_controls_enabled(self, enabled: bool) -> None:
        if not enabled and self.worker is not None:
            self.worker.enqueue_write("cmd_jog_fwd", False)
            self.worker.enqueue_write("cmd_jog_rev", False)
        for widget in (
            self.btn_mc_enable,
            self.btn_start_pg,
            self.btn_servo_on,
            self.btn_reset,
            self.btn_home,
            self.btn_stop,
            self.btn_jog_fwd,
            self.btn_jog_rev,
            self.spin_target_pos,
            self.spin_target_vel,
            self.spin_accel,
            self.spin_decel,
            self.spin_jerk,
            self.btn_move_rel,
            self.btn_record_csv,
            self.btn_seq_run,
            self.btn_seq_stop,
        ):
            widget.setEnabled(enabled)
        self.btn_seq_teach.setEnabled(
            enabled and get_permissions(self._active_role).can_edit_recipes
        )

        sim_online = enabled and self.chk_sim_mode.isChecked()
        for sim_btn in (
            self.btn_sim_fault_limit,
            self.btn_sim_fault_drive,
            self.btn_sim_toggle_ready,
            self.btn_sim_toggle_ecat,
            self.btn_sim_toggle_estop,
        ):
            sim_btn.setEnabled(sim_online)

        for ref in self._custom_widget_refs:
            if ref["type"] in ("Toggle Button", "Momentary Button"):
                w = ref.get("widget")
                if w is not None and shiboken6.isValid(w):
                    w.setEnabled(enabled)

    def _reset_lamps(self) -> None:
        for lamp in (
            self.led_mc_en,
            self.led_drv_ready,
            self.led_lock1,
            self.led_pwr_status,
            self.led_home_done,
            self.led_move_done,
            self.led_axis_busy,
            self.led_axis_fault,
        ):
            self._set_lamp(lamp, "off")

    def _set_lamp(self, lamp: QLabel, state: str) -> None:
        if lamp.property("state") == state:
            return
        lamp.setProperty("state", state)
        self._repolish(lamp)

    def _set_status_pill(self, status_key: str, text: str) -> None:
        self.lbl_conn_status.setText(text)
        self.lbl_conn_status.setProperty("status", status_key)
        self._repolish(self.lbl_conn_status)

    def _set_fault_banner(self, has_fault: bool, message: str) -> None:
        self.lbl_fault_banner.setText(message)
        self.lbl_fault_banner.setProperty("fault", "true" if has_fault else "false")
        self._repolish(self.lbl_fault_banner)

    @staticmethod
    def _repolish(widget: QWidget) -> None:
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()

    def shutdown(self) -> None:
        """Cleanly stop the PLC worker, persist settings, and detach event filters."""
        if self._shutting_down:
            return
        self._shutting_down = True
        self._close_modeless_dialogs()
        if shiboken6.isValid(self.window):
            self.window.removeEventFilter(self)
            if self._save_on_exit:
                self._save_ui_to_config()
        self._disconnect()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if not shiboken6.isValid(watched) or not shiboken6.isValid(self.window):
            return False
        etype = event.type()
        if watched is self.window:
            if etype == QEvent.Type.WindowDeactivate and self.worker is not None:
                # Fail-safe: release momentary jog commands if window loses focus
                self.worker.enqueue_write("cmd_jog_fwd", False)
                self.worker.enqueue_write("cmd_jog_rev", False)
            elif etype == QEvent.Type.Close:
                self.shutdown()
        elif watched is self.btn_jog_fwd and self.worker is not None:
            if etype in (QEvent.Type.Hide, QEvent.Type.FocusOut) or (
                etype == QEvent.Type.EnabledChange and not self.btn_jog_fwd.isEnabled()
            ):
                self.worker.enqueue_write("cmd_jog_fwd", False)
        elif watched is self.btn_jog_rev and self.worker is not None:
            if etype in (QEvent.Type.Hide, QEvent.Type.FocusOut) or (
                etype == QEvent.Type.EnabledChange and not self.btn_jog_rev.isEnabled()
            ):
                self.worker.enqueue_write("cmd_jog_rev", False)
        return super().eventFilter(watched, event)

    def show(self) -> None:
        self.window.show()


def main() -> int:
    smoke_test = "--smoke-test" in sys.argv[1:]
    if not smoke_test:
        log_path = setup_logging()
        install_exception_hooks()
        log_session_banner(log_path, frozen=getattr(sys, "frozen", False))
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName("SoftHMI")
    try:
        controller = SoftHMIController(save_on_exit=not smoke_test)
    except Exception as exc:
        if not smoke_test:
            QMessageBox.critical(None, "SoftHMI Startup Error", str(exc))
        raise

    app.aboutToQuit.connect(controller.shutdown)

    if smoke_test:
        try:
            from aphyt import omron

            assert hasattr(omron, "NSeries"), "aphyt.omron.NSeries missing from bundle"
            skip_designer = "--no-designer-check" in sys.argv[1:] or "lite" in Path(sys.executable).stem.lower()
            if not skip_designer:
                designer_exe = find_designer_executable()
                assert designer_exe is not None and designer_exe.exists(), (
                    f"Bundled Qt Designer not found: {designer_exe}"
                )
            controller.chk_sim_mode.setChecked(True)
            controller.btn_connect.click()
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                app.processEvents()
                if (
                    controller.lbl_conn_status.property("status") == "sim"
                    and len(controller._time_buf) >= 2
                ):
                    break
                time.sleep(0.02)
            assert controller.lbl_conn_status.property("status") == "sim", (
                "Smoke test failed to enter Simulation Mode"
            )
            assert len(controller._time_buf) >= 2, (
                "Smoke test did not receive telemetry samples"
            )
            return 0
        finally:
            controller.shutdown()

    controller.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
