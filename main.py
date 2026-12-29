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
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from alarm_manager import AlarmHistoryManager
from app_logging import install_exception_hooks, log_session_banner, setup_logging
from app_paths import bundled_resource_path, resource_path, writable_app_dir  # noqa: F401
from commissioning_wizard import CommissioningState
from config_manager import DEFAULT_UI_CUSTOMIZATION, ConfigManager
from designer_launcher import find_designer_executable
from hmi_designer import generate_theme_qss
from hmi_widgets import AxisTravelBarWidget, HardwareTopologyWidget, ServoMotorGaugeWidget
from i18n import t
from lab_exercises import LabSessionTracker
from plc_transport import DEFAULT_BACKEND
from plc_worker import DEFAULT_TAG_PROFILE, MotionSimulator, PlcWorker, TelemetrySnapshot
from sequence_runner import (
    DEFAULT_SEQUENCE,
    SequenceRunner,
    SequenceStep,
)
from telemetry_bridge import LocalTelemetryServer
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
from ui_widget_binder import bind_controller_widgets, get_required_widget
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
        self._telemetry_server: LocalTelemetryServer | None = None
        self.chk_3d_telemetry: QCheckBox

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
        self._setup_fault_injector_strip()
        self._setup_3d_telemetry_checkbox()
        self._setup_nahmi_layout_button()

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

    def _setup_3d_telemetry_checkbox(self) -> None:
        checkbox = QCheckBox(t("chk.3d_telemetry"), self.chk_sim_mode.parentWidget())
        checkbox.setObjectName("chk_3d_telemetry")
        checkbox.setChecked(False)
        layout = self.chk_sim_mode.parentWidget().layout()
        if layout is not None:
            layout.addWidget(checkbox)
        self.chk_3d_telemetry = checkbox

    def _setup_nahmi_layout_button(self) -> None:
        parent = self.btn_load_smc2.parentWidget()
        btn = QPushButton("Load .smc2 Layout…", parent)
        btn.setObjectName("btn_load_nahmi_layout")
        btn.setToolTip("Open an NA-HMI graphical layout from a .smc2 archive in a secondary viewer dialog.")
        btn.clicked.connect(self._on_load_nahmi_layout_clicked)
        bar = parent.findChild(QHBoxLayout, "layout_plc_tools_bar") if parent is not None else None
        if bar is not None:
            idx = bar.indexOf(self.btn_load_smc2)
            bar.insertWidget(idx + 1 if idx >= 0 else bar.count(), btn)
        self.btn_load_nahmi_layout = btn
        self._nahmi_layout_dialog: Any = None

    @staticmethod
    def extract_telemetry_values(
        snap: TelemetrySnapshot,
        multi_axis_positions: dict[str, float] | None = None,
    ) -> dict[str, float]:
        actual_position = getattr(snap, "actual_position", getattr(snap, "actual_pos", 0.0))
        values = {"Axis1": float(actual_position)}
        if multi_axis_positions:
            for channel in ("Axis1", "Axis2", "Axis3"):
                if channel in multi_axis_positions:
                    values[channel] = float(multi_axis_positions[channel])
        return values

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
        return get_required_widget(self.window, cls, object_name)

    def _bind_widgets(self) -> None:
        bind_controller_widgets(self)

    def _setup_fault_injector_strip(self) -> None:
        frame_header = self.window.findChild(QWidget, "frame_header")
        if frame_header is None:
            return
        strip = QWidget(frame_header)
        self.fault_injector_strip = strip
        strip.setObjectName("fault_injector_strip")
        strip_layout = QHBoxLayout(strip)
        strip_layout.setContentsMargins(0, 0, 0, 0)
        strip_layout.setSpacing(4)

        self.cbo_fault_kind = QComboBox(strip)
        self.cbo_fault_kind.setObjectName("cbo_fault_kind")
        for kind in (
            "overcurrent",
            "following_error",
            "positive_limit",
            "negative_limit",
            "estop",
        ):
            self.cbo_fault_kind.addItem("", kind)

        self.btn_inject_fault = QPushButton(strip)
        self.btn_inject_fault.setObjectName("btn_inject_fault")
        self.btn_clear_faults = QPushButton(strip)
        self.btn_clear_faults.setObjectName("btn_clear_faults")

        strip_layout.addWidget(self.cbo_fault_kind)
        strip_layout.addWidget(self.btn_inject_fault)
        strip_layout.addWidget(self.btn_clear_faults)
        frame_layout = frame_header.layout()
        if frame_layout is not None:
            frame_layout.addWidget(strip)
        self.btn_inject_fault.clicked.connect(self._on_inject_fault_clicked)
        self.btn_clear_faults.clicked.connect(self._on_clear_faults_clicked)
        self._sync_fault_injector_ui()

    @Slot()
    def _on_inject_fault_clicked(self) -> None:
        if not self._fault_injector_available():
            return
        kind = str(self.cbo_fault_kind.currentData() or "").strip()
        if not kind:
            return
        assert self.worker is not None
        self.worker.inject_sim_named_fault(kind, axis=self._active_axis_number())

    @Slot()
    def _on_clear_faults_clicked(self) -> None:
        if not self._fault_injector_available():
            return
        assert self.worker is not None
        self.worker.clear_sim_injected_faults(axis=self._active_axis_number())

    def _active_axis_number(self) -> int:
        try:
            return max(1, int(self.cbo_active_axis.currentIndex()) + 1)
        except (AttributeError, TypeError, ValueError):
            return 1

    def _fault_injector_available(self) -> bool:
        if not self.chk_sim_mode.isChecked() or self._conn_state != "sim":
            return False
        return (
            self.worker is not None
            and self.worker.sim_mode
            and self.worker.isRunning()
        )

    def _sync_fault_injector_ui(self) -> None:
        available = self._fault_injector_available()
        strip = getattr(self, "fault_injector_strip", None)
        if strip is not None:
            strip.setVisible(available)
            strip.setEnabled(available)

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
        self.chk_3d_telemetry.toggled.connect(self._on_3d_telemetry_toggled)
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
        self.btn_seq_up.clicked.connect(self._on_seq_up_clicked)
        self.btn_seq_down.clicked.connect(self._on_seq_down_clicked)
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
        if not checked:
            self._stop_3d_telemetry_server()
        if self.worker is not None:
            self._disconnect()
        self._sync_conn_mode_combo()
        self._sync_sim_mode_ui(checked)

    def _sync_sim_mode_ui(self, sim_enabled: bool) -> None:
        if not sim_enabled:
            self._stop_3d_telemetry_server()
        self.chk_3d_telemetry.setEnabled(sim_enabled)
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
        self._sync_fault_injector_ui()

    @Slot(bool)
    def _on_3d_telemetry_toggled(self, checked: bool) -> None:
        if checked and not self.chk_sim_mode.isChecked():
            self.chk_3d_telemetry.blockSignals(True)
            self.chk_3d_telemetry.setChecked(False)
            self.chk_3d_telemetry.blockSignals(False)
            return
        if checked:
            server = LocalTelemetryServer(host="127.0.0.1", port=8765)
            try:
                server.start()
            except OSError as exc:
                self.chk_3d_telemetry.blockSignals(True)
                self.chk_3d_telemetry.setChecked(False)
                self.chk_3d_telemetry.blockSignals(False)
                message = f"3D telemetry could not start (port 8765 may be in use): {exc}"
                logging.getLogger("softhmi.ui").warning(message)
                self.statusbar.showMessage(message)
                return
            self._telemetry_server = server
            self.statusbar.showMessage(f"3D telemetry publishing on {server.url}")
        else:
            self._stop_3d_telemetry_server()

    def _stop_3d_telemetry_server(self) -> None:
        if self._telemetry_server is not None:
            self._telemetry_server.stop()
            self._telemetry_server = None
        if hasattr(self, "chk_3d_telemetry") and self.chk_3d_telemetry.isChecked():
            self.chk_3d_telemetry.blockSignals(True)
            self.chk_3d_telemetry.setChecked(False)
            self.chk_3d_telemetry.blockSignals(False)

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
        had_active_seq = self._seq_runner.is_running
        self._abort_sequence("Disconnected")
        self._stop_csv_recording()
        self._stop_3d_telemetry_server()
        self.chk_3d_telemetry.setEnabled(self.chk_sim_mode.isChecked())
        if self.worker is not None:
            worker = self.worker
            self.worker = None
            self.statusbar.showMessage("Disconnecting...")
            if not had_active_seq:
                worker.stop_all_axes()
            worker.stop_worker()
            if not worker.wait(7000):
                logging.getLogger("softhmi.ui").warning(
                    "PLC worker did not stop within 7.0 s; detaching signals."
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
        self._reset_drive_diag_indicators()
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
        self._sync_fault_injector_ui()
        if is_online and self._tag_watch_dialog is not None and shiboken6.isValid(self._tag_watch_dialog):
            if self.worker is not None:
                self.worker.request_symbol_list()
        if not is_online:
            if self._seq_runner.is_running:
                self._abort_sequence(f"Connection lost ({status_key})")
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

        self._update_telemetry_readouts(snap, disp_pos, disp_vel, actual_rpm, pos_dec, vel_dec)

        estop_active = bool(getattr(snap, "estop_active", False))
        has_fault = self._handle_telemetry_fault_edges(snap, estop_active)
        self._update_telemetry_visuals(snap, disp_pos, disp_vel, has_fault, estop_active)

        # Tab 3 Function Block Diagnostics & Custom PLC Widgets
        self._update_fb_diagnostics(snap)
        self._update_custom_widgets(snap.custom_values)
        if self._tag_watch_dialog is not None and shiboken6.isValid(self._tag_watch_dialog):
            self._tag_watch_dialog.update_values(snap.custom_values)

        t_rel, _follow_err = self._update_telemetry_trends(snap, disp_vel)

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

        if self._seq_runner.is_running:
            self._tick_sequence_runner(snap)

        if self._telemetry_server is not None and self._telemetry_server.client_count > 0:
            multi_axis_positions: dict[str, float] = {}
            for index, status in enumerate((snap.all_axes_status or {}).values(), start=1):
                if index > 3:
                    break
                if "pos" in status:
                    multi_axis_positions[f"Axis{index}"] = float(status["pos"])
            values = self.extract_telemetry_values(snap, multi_axis_positions)
            self._telemetry_server.broadcast(values)

        self._record_telemetry_csv_row(snap, t_rel, disp_pos, disp_vel, pos_dec, vel_dec)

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
        self._stop_3d_telemetry_server()
        self._close_modeless_dialogs()
        if hasattr(self, "_ui_watcher") and shiboken6.isValid(self._ui_watcher):
            watched = list(self._ui_watcher.files()) + list(self._ui_watcher.directories())
            if watched:
                self._ui_watcher.removePaths(watched)
            self._ui_watcher.blockSignals(True)
            self._ui_watcher.deleteLater()
        if shiboken6.isValid(self.window):
            self.window.removeEventFilter(self)
            if self._save_on_exit:
                self._save_ui_to_config()
        self._disconnect()
        self._release_window_widgets(
            demo_btn=getattr(self, "btn_seq_demo", None),
            plot_widget=getattr(self, "plot_widget", None),
        )
        if shiboken6.isValid(self.window):
            self.window.close()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        win = getattr(self, "window", None)
        if win is None or not shiboken6.isValid(watched) or not shiboken6.isValid(win):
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
