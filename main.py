"""SoftHMI desktop application for Omron NJ301-1100 + Accurax G5 training station.

Loads ``main_window.ui`` at runtime via ``QUiLoader`` so layout changes made in
Qt Designer (``pyside6-designer``) take effect immediately without regenerating Python code.
"""

from __future__ import annotations

import csv
import logging
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO, TypeVar

_SRC_DIR = Path(__file__).resolve().parent / "src"
if _SRC_DIR.is_dir() and str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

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
    QFormLayout,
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
    QSizePolicy,
    QSpinBox,
    QStatusBar,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from alarm_manager import AlarmHistoryManager
from app_logging import install_exception_hooks, log_session_banner, setup_logging
from app_paths import bundled_resource_path, resource_path, writable_app_dir  # noqa: F401
from commissioning_wizard import CommissioningState
from config_manager import DEFAULT_UI_CUSTOMIZATION, ConfigManager
from designer_launcher import find_designer_executable
from error_codes import decode_error_id, decode_g5_warning
from g5_catalog import CIA402_MODES
from hmi_designer import generate_theme_qss
from hmi_widgets import AxisTravelBarWidget, HardwareTopologyWidget, ServoMotorGaugeWidget
from i18n import t
from lab_exercises import LabSessionTracker
from plc_transport import BACKEND_APHYT, BACKEND_NATIVE_CIP, DEFAULT_BACKEND
from plc_worker import DEFAULT_TAG_PROFILE, MotionSimulator, PlcWorker, TelemetrySnapshot
from sequence_runner import (
    DEFAULT_SEQUENCE,
    SequenceRunner,
    SequenceStep,
)
from ui_admin import AdminMixin
from ui_axis import AxisControlMixin
from ui_constants import MAX_ALARM_ROWS, TREND_HISTORY_POINTS
from ui_customization import CustomizationMixin
from ui_diagnostics import DiagnosticsMixin
from ui_motion import MotionControlMixin
from ui_sequence import SequenceTabMixin
from ui_smc2_drives import Smc2DrivesMixin
from ui_telemetry import TelemetryToolsMixin
from ui_units import UnitsMixin
from unit_scaler import DEFAULT_PULSES_PER_REV, DEFAULT_SCALES_BY_UNIT, UnitScaler
from user_roles import (
    ROLE_ENGINEER,
    ROLE_OPERATOR,
    VALID_ROLES,
    get_permissions,
)

if TYPE_CHECKING:
    from commissioning_dialog import CommissioningWizardDialog
    from drive_diag_dialog import DriveDiagDialog
    from drive_params_dialog import DriveParamsDialog
    from drive_scanner_dialog import DriveScannerDialog
    from hmi_designer import HmiDesignerDialog
    from lab_exercises_dialog import LabExercisesDialog
    from maintenance_dialog import MaintenanceDialog
    from profile_dialog import MotionProfileDialog
    from smc2_reader import Smc2Summary
    from tag_watch_dialog import TagWatchDialog
    from tuning_dialog import TuningAssistantDialog

TWidget = TypeVar("TWidget", bound=QWidget)




class SoftHMIController(
    AxisControlMixin,
    MotionControlMixin,
    DiagnosticsMixin,
    TelemetryToolsMixin,
    SequenceTabMixin,
    AdminMixin,
    UnitsMixin,
    CustomizationMixin,
    Smc2DrivesMixin,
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
        self._last_travel_blocked = False
        self._pending_toggle_writes: dict[str, tuple[bool, float]] = {}
        self._axis_vel_bufs: dict[str, deque[float]] = {}
        self._axis_vel_curves: dict[str, Any] = {}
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
        self._multi_axis_dialog: Any = None
        self._fins_diag_dialog: Any = None
        self._stage_visualizer_dialog: Any = None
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
        self._set_status_pill("disconnected", t("conn.disconnected"))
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
        self.chk_sim_mode.setVisible(False)
        self.cbo_conn_mode = QComboBox(self.chk_sim_mode.parentWidget())
        self.cbo_conn_mode.setObjectName("cbo_conn_mode")
        self.cbo_conn_mode.setMaximumWidth(168)
        self.cbo_conn_mode.setToolTip(t("conn_mode.tooltip"))
        self.cbo_conn_mode.addItem(t("conn_mode.sim"), "sim")
        self.cbo_conn_mode.addItem(t("conn_mode.native_cip"), BACKEND_NATIVE_CIP)
        self.cbo_conn_mode.addItem(t("conn_mode.aphyt"), BACKEND_APHYT)
        header_lay = (
            self.chk_sim_mode.parentWidget().layout()
            if self.chk_sim_mode.parentWidget() is not None
            else None
        )
        if header_lay is not None:
            idx_sim = header_lay.indexOf(self.chk_sim_mode)
            if idx_sim >= 0:
                header_lay.insertWidget(idx_sim, self.cbo_conn_mode)
            else:
                header_lay.addWidget(self.cbo_conn_mode)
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
        self.btn_axis_overview = QPushButton(t("btn.axis_overview"), self.frame_axis_bar)
        self.btn_axis_overview.setObjectName("btn_axis_overview")
        self.btn_stop_all_axes = QPushButton(t("btn.stop_all_axes"), self.frame_axis_bar)
        self.btn_stop_all_axes.setObjectName("btn_stop_all_axes")
        self.btn_stop_all_axes.setStyleSheet(
            "background-color: #b91c1c; color: #ffffff; font-weight: 700; padding: 3px 10px;"
        )
        axis_lay = self.frame_axis_bar.layout()
        if axis_lay is not None:
            idx_mgr = axis_lay.indexOf(self.btn_manage_axes)
            if idx_mgr >= 0:
                axis_lay.insertWidget(idx_mgr, self.btn_axis_overview)
                axis_lay.insertWidget(idx_mgr + 1, self.btn_stop_all_axes)
            else:
                axis_lay.addWidget(self.btn_axis_overview)
                axis_lay.addWidget(self.btn_stop_all_axes)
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

        # Prevent dynamic telemetry text width changes from shifting neighboring cards
        for _lbl, _min_w in (
            (self.lbl_sts_pos_quick, 215),
            (self.lbl_sts_vel_quick, 215),
            (self.lbl_sts_servo, 140),
            (self.lbl_sts_homed, 140),
            (self.lbl_sts_busy, 140),
            (self.lbl_sts_cia_mode, 140),
        ):
            _lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            _lbl.setMinimumWidth(_min_w)
        self.lbl_axis_summary.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.lbl_axis_summary.setMinimumWidth(160)

        _form_status = self.grp_motion_status.findChild(QFormLayout, "layout_motion_status")
        if _form_status is not None:
            _form_status.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        _split_status = self.grp_motion_status.layout()
        if isinstance(_split_status, QHBoxLayout) and _split_status.count() >= 2:
            _split_status.setStretch(0, 1)
            _split_status.setStretch(1, 0)
        if isinstance(self.motion_grid_host.layout(), QGridLayout):
            _motion_grid = self.motion_grid_host.layout()
            _motion_grid.setColumnStretch(0, 1)
            _motion_grid.setColumnStretch(1, 1)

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
        self.chk_show_all_axes_trend = QCheckBox(
            t("chk.all_axes_trend"),
            self.chk_show_follow_err.parentWidget(),
        )
        self.chk_show_all_axes_trend.setObjectName("chk_show_all_axes_trend")
        trend_bar_lay = (
            self.chk_show_follow_err.parentWidget().layout()
            if self.chk_show_follow_err.parentWidget() is not None
            else None
        )
        if trend_bar_lay is not None:
            idx_fe = trend_bar_lay.indexOf(self.chk_show_follow_err)
            if idx_fe >= 0:
                trend_bar_lay.insertWidget(idx_fe + 1, self.chk_show_all_axes_trend)
            else:
                trend_bar_lay.addWidget(self.chk_show_all_axes_trend)
        self.chk_show_all_axes_trend.setVisible(len(self._get_axes_list()) > 1)
        self.btn_export_chart = self._get(QPushButton, "btn_export_chart")
        self.btn_load_csv = self._get(QPushButton, "btn_load_csv")
        self.btn_export_report = self._get(QPushButton, "btn_export_report")
        self.lbl_cursor_readout = self._get(QLabel, "lbl_cursor_readout")
        self.lbl_cursor_readout.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_cursor_readout.setMinimumWidth(160)
        self.lbl_peak_stats = self._get(QLabel, "lbl_peak_stats")
        self.lbl_peak_stats.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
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
        self.btn_fins_diag = QPushButton(t("btn.fins_diag"), self.btn_scan_drives.parentWidget())
        self.btn_fins_diag.setObjectName("btn_fins_diag")
        diag_bar_lay = self.window.findChild(QHBoxLayout, "layout_plc_tools_bar")
        if diag_bar_lay is None and self.btn_scan_drives.parentWidget() is not None:
            diag_bar_lay = self.btn_scan_drives.parentWidget().layout()
        if diag_bar_lay is not None:
            idx_scan = diag_bar_lay.indexOf(self.btn_scan_drives)
            if idx_scan >= 0:
                diag_bar_lay.insertWidget(idx_scan + 1, self.btn_fins_diag)
            else:
                diag_bar_lay.addWidget(self.btn_fins_diag)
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
        self.btn_seq_demo = QPushButton(t("btn.seq_demo"), self.btn_seq_load.parentWidget())
        self.btn_seq_demo.setObjectName("btn_seq_demo")
        seq_ctrl_lay = self.window.findChild(QHBoxLayout, "layout_seq_controls")
        if seq_ctrl_lay is not None:
            idx_load = seq_ctrl_lay.indexOf(self.btn_seq_load)
            if idx_load >= 0:
                seq_ctrl_lay.insertWidget(idx_load + 1, self.btn_seq_demo)
            else:
                seq_ctrl_lay.addWidget(self.btn_seq_demo)
        self._rebuild_demo_recipe_menu()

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
        self._sync_multi_axis_trend_curves()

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
        self._sync_conn_mode_combo()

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
        self.btn_axis_overview.clicked.connect(self._on_axis_overview_clicked)
        self.btn_stop_all_axes.clicked.connect(self._on_stop_all_axes_clicked)
        self.btn_manage_axes.clicked.connect(self._on_manage_axes_clicked)
        self.chk_sim_mode.toggled.connect(self._on_sim_mode_toggled)
        self.cbo_conn_mode.currentIndexChanged.connect(self._on_conn_mode_changed)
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
        self.chk_show_all_axes_trend.toggled.connect(self._on_show_all_axes_trend_toggled)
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
        self.btn_fins_diag.clicked.connect(self._on_fins_diag_clicked)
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

    def _sync_conn_mode_combo(self) -> None:
        """Align ``cbo_conn_mode`` with ``chk_sim_mode`` and ``connection_backend``."""
        if not hasattr(self, "cbo_conn_mode"):
            return
        if self.chk_sim_mode.isChecked():
            target = "sim"
        else:
            target = str(self._config.get("connection_backend", DEFAULT_BACKEND)).strip().lower()
        idx = self.cbo_conn_mode.findData(target)
        if idx < 0:
            idx = self.cbo_conn_mode.findData(DEFAULT_BACKEND)
        self.cbo_conn_mode.blockSignals(True)
        if idx >= 0:
            self.cbo_conn_mode.setCurrentIndex(idx)
        self.cbo_conn_mode.blockSignals(False)

    @Slot(int)
    def _on_conn_mode_changed(self, _index: int) -> None:
        mode = str(self.cbo_conn_mode.currentData() or "sim").strip().lower()
        if self.worker is not None:
            self._disconnect()
        is_sim = mode == "sim"
        if not is_sim:
            self._config["connection_backend"] = mode
        self.chk_sim_mode.blockSignals(True)
        self.chk_sim_mode.setChecked(is_sim)
        self.chk_sim_mode.blockSignals(False)
        self._sync_sim_mode_ui(is_sim)

    @Slot(bool)
    def _on_sim_mode_toggled(self, checked: bool) -> None:
        if self.worker is not None:
            self._disconnect()
        self._sync_conn_mode_combo()
        self._sync_sim_mode_ui(checked)

    def _sync_sim_mode_ui(self, sim_enabled: bool) -> None:
        perms = get_permissions(self._active_role)
        self.line_plc_ip.setEnabled(
            perms.can_edit_connection and self.worker is None and (not sim_enabled)
        )
        backend = str(self._config.get("connection_backend", DEFAULT_BACKEND))
        mode_label = (
            "Simulation Mode"
            if sim_enabled
            else f"Live PLC ({self.line_plc_ip.text().strip()}, {backend})"
        )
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
        self._clear_multi_axis_trend_bufs()
        self._peak_follow_err_pls = 0.0
        self._start_monotonic = time.monotonic()
        self._last_fault_active = False
        self._last_estop_active = False
        self._last_travel_blocked = False
        self._pending_toggle_writes: dict[str, tuple[bool, float]] = {}

        try:
            worker = PlcWorker(
                ip_address=ip_addr,
                sim_mode=sim_mode,
                tag_profile=profile,
                extra_read_tags=self._collect_extra_read_tags(),
                axes=self._get_axes_list(),
                active_axis_id=self._active_axis_id,
                connection_backend=str(self._config.get("connection_backend", DEFAULT_BACKEND)),
                parent=self,
                simulation_model=str(self._config.get("simulation_model", "standard")),
            )
        except ValueError as exc:
            self.btn_connect.setChecked(False)
            self._set_status_pill("error", "● SIM CONFIG ERROR")
            self.statusbar.showMessage(str(exc))
            QMessageBox.warning(self.window, "Simulation Configuration", str(exc))
            return
        self.worker = worker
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
        self.btn_connect.setText(t("btn.disconnect"))
        self.chk_sim_mode.setEnabled(False)
        self.cbo_conn_mode.setEnabled(False)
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
        self.btn_connect.setText(t("btn.connect"))
        perms = get_permissions(self._active_role)
        self.chk_sim_mode.setEnabled(perms.can_edit_connection)
        self.cbo_conn_mode.setEnabled(perms.can_edit_connection)
        self.cbo_tag_profile.setEnabled(perms.can_edit_tag_profile)
        self._sync_sim_mode_ui(self.chk_sim_mode.isChecked())
        self._set_status_pill("disconnected", t("conn.disconnected"))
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
            self.btn_connect.setText(t("btn.connect"))
            perms = get_permissions(self._active_role)
            self.chk_sim_mode.setEnabled(perms.can_edit_connection)
            self.cbo_conn_mode.setEnabled(perms.can_edit_connection)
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
        if status_key == "sim":
            disp_status = t("conn.sim")
        elif status_key == "disconnected":
            disp_status = t("conn.disconnected")
        elif status_key == "connected":
            ip_txt = self.worker.ip_address if self.worker is not None else self.line_plc_ip.text().strip()
            disp_status = f"{t('conn.connected')} ({ip_txt})" if ip_txt else t("conn.connected")
        else:
            disp_status = status_text
        self._set_status_pill(status_key, disp_status)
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
        self.lbl_sts_servo.setText(t("sts.enabled") if snap.servo_on else t("sts.disabled"))
        self.lbl_sts_homed.setText(t("sts.homed") if snap.homed else t("sts.not_homed"))
        self.lbl_sts_busy.setText(t("sts.busy") if snap.busy else t("sts.idle"))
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
            t("btn.servo_on") if self.btn_servo_on.isChecked() else t("btn.servo_off")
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

        travel_blocked = bool(getattr(snap, "travel_blocked", False))
        if travel_blocked and not getattr(self, "_last_travel_blocked", False):
            self._append_alarm("WARN", "LIMIT", "PLC travel clamp blocked move beyond +/-TRAVEL_LIMIT.")
        self._last_travel_blocked = travel_blocked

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
            self.lbl_g5_warn_banner.setText(t("g5.warn_none"))
            self.lbl_g5_warn_banner.setStyleSheet("color: #94a3b8;")
        if snap.sto_active:
            self.lbl_g5_sto_pill.setText(t("g5.sto_active"))
            self.lbl_g5_sto_pill.setStyleSheet("color: #ef4444; font-weight: 700;")
        else:
            self.lbl_g5_sto_pill.setText(t("g5.sto_safe"))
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
        for ax in self._get_axes_list():
            aid = str(ax.get("axis_id", ""))
            if not aid or aid == self._active_axis_id:
                continue
            buf = self._axis_vel_bufs.setdefault(aid, deque(maxlen=TREND_HISTORY_POINTS))
            while len(buf) + 1 < len(self._time_buf):
                buf.append(0.0)
            st = snap.all_axes_status.get(aid)
            vel_val = self._scaler.to_display(float(st.get("vel", 0.0) or 0.0)) if st is not None else 0.0
            buf.append(vel_val)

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
            if hasattr(self, "chk_show_all_axes_trend") and self.chk_show_all_axes_trend.isChecked():
                self._refresh_multi_axis_trend_curves(t_list)

        if self._tuning_dialog is not None and shiboken6.isValid(self._tuning_dialog):
            self._tuning_dialog.update_following_error(follow_err, self._peak_follow_err_pls)

        self._update_maintenance_counters(snap)
        if self._multi_axis_dialog is not None and shiboken6.isValid(self._multi_axis_dialog):
            self._multi_axis_dialog.update_snapshot(snap)
        if self._stage_visualizer_dialog is not None and shiboken6.isValid(self._stage_visualizer_dialog):
            self._stage_visualizer_dialog.update_snapshot(snap)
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
        self.btn_record_csv.setText(t("btn.stop_recording"))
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
            self.lbl_record_status.setText(t("sts.recorder_idle"))

        self._csv_file = None
        self._csv_writer = None
        self.btn_record_csv.setChecked(False)
        self.btn_record_csv.setText(t("btn.record_csv"))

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
        if hasattr(self, "btn_stop_all_axes"):
            self.btn_stop_all_axes.setEnabled(enabled)
        if self._multi_axis_dialog is not None and shiboken6.isValid(self._multi_axis_dialog):
            self._multi_axis_dialog.set_controls_enabled(enabled)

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
            from plc_transport import DEFAULT_BACKEND, create_transport

            assert create_transport(DEFAULT_BACKEND).backend_name == DEFAULT_BACKEND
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
