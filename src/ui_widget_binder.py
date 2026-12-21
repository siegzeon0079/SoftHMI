"""Widget lookup and binding helpers for SoftHMIController."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLCDNumber,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStatusBar,
    QTableWidget,
    QWidget,
)

from i18n import t
from plc_transport import BACKEND_APHYT, BACKEND_NATIVE_CIP


def get_required_widget[TWidget: QWidget](
    window: QWidget, cls: type[TWidget], object_name: str
) -> TWidget:
    """Look up a required widget by class and object name in ``main_window.ui``."""
    widget = window.findChild(cls, object_name)
    if widget is None:
        raise LookupError(f"Required widget '{object_name}' ({cls.__name__}) not found in main_window.ui")
    return widget


def _bind_header_widgets(ctrl: Any) -> None:
    get = ctrl._get
    ctrl.lbl_app_title = get(QLabel, "lbl_app_title")
    ctrl.cbo_tag_profile = get(QComboBox, "cbo_tag_profile")
    ctrl.line_plc_ip = get(QLineEdit, "line_plc_ip")
    ctrl.chk_sim_mode = get(QCheckBox, "chk_sim_mode")
    ctrl.chk_sim_mode.setVisible(False)
    ctrl.cbo_conn_mode = QComboBox(ctrl.chk_sim_mode.parentWidget())
    ctrl.cbo_conn_mode.setObjectName("cbo_conn_mode")
    ctrl.cbo_conn_mode.setMaximumWidth(168)
    ctrl.cbo_conn_mode.setToolTip(t("conn_mode.tooltip"))
    ctrl.cbo_conn_mode.addItem(t("conn_mode.sim"), "sim")
    ctrl.cbo_conn_mode.addItem(t("conn_mode.native_cip"), BACKEND_NATIVE_CIP)
    ctrl.cbo_conn_mode.addItem(t("conn_mode.aphyt"), BACKEND_APHYT)
    header_lay = (
        ctrl.chk_sim_mode.parentWidget().layout()
        if ctrl.chk_sim_mode.parentWidget() is not None
        else None
    )
    if header_lay is not None:
        idx_sim = header_lay.indexOf(ctrl.chk_sim_mode)
        if idx_sim >= 0:
            header_lay.insertWidget(idx_sim, ctrl.cbo_conn_mode)
        else:
            header_lay.addWidget(ctrl.cbo_conn_mode)
    ctrl.btn_connect = get(QPushButton, "btn_connect")
    ctrl.lbl_conn_status = get(QLabel, "lbl_conn_status")
    ctrl.lbl_fault_banner = get(QLabel, "lbl_fault_banner")
    ctrl.cbo_display_unit = get(QComboBox, "cbo_display_unit")
    ctrl.spin_pulses_per_unit = get(QDoubleSpinBox, "spin_pulses_per_unit")
    ctrl.spin_pulses_per_rev = get(QDoubleSpinBox, "spin_pulses_per_rev")
    ctrl.lbl_scale_hint = get(QLabel, "lbl_scale_hint")
    ctrl.btn_open_designer = get(QPushButton, "btn_open_designer")
    ctrl.btn_reload_ui = get(QPushButton, "btn_reload_ui")
    ctrl.btn_operator_lock = get(QPushButton, "btn_operator_lock")
    ctrl.frame_axis_bar = get(QFrame, "frame_axis_bar")
    ctrl.cbo_active_axis = get(QComboBox, "cbo_active_axis")
    ctrl.lbl_axis_summary = get(QLabel, "lbl_axis_summary")
    ctrl.btn_manage_axes = get(QPushButton, "btn_manage_axes")
    ctrl.btn_axis_overview = QPushButton(t("btn.axis_overview"), ctrl.frame_axis_bar)
    ctrl.btn_axis_overview.setObjectName("btn_axis_overview")
    ctrl.btn_stop_all_axes = QPushButton(t("btn.stop_all_axes"), ctrl.frame_axis_bar)
    ctrl.btn_stop_all_axes.setObjectName("btn_stop_all_axes")
    ctrl.btn_stop_all_axes.setStyleSheet(
        "background-color: #b91c1c; color: #ffffff; font-weight: 700; padding: 3px 10px;"
    )
    axis_lay = ctrl.frame_axis_bar.layout()
    if axis_lay is not None:
        idx_mgr = axis_lay.indexOf(ctrl.btn_manage_axes)
        if idx_mgr >= 0:
            axis_lay.insertWidget(idx_mgr, ctrl.btn_axis_overview)
            axis_lay.insertWidget(idx_mgr + 1, ctrl.btn_stop_all_axes)
        else:
            axis_lay.addWidget(ctrl.btn_axis_overview)
            axis_lay.addWidget(ctrl.btn_stop_all_axes)
    ctrl.frame_hw_status = get(QFrame, "frame_hw_status")


def _bind_motion_tab_widgets(ctrl: Any) -> None:
    get = ctrl._get
    ctrl.tab_motion = get(QWidget, "tab_motion")
    ctrl.motion_grid_host = ctrl.window.findChild(QWidget, "scroll_motion_contents") or ctrl.tab_motion
    ctrl.grp_axis_power = get(QGroupBox, "grp_axis_power")
    ctrl.grp_jog_control = get(QGroupBox, "grp_jog_control")
    ctrl.grp_move_relative = get(QGroupBox, "grp_move_relative")
    ctrl.grp_motion_status = get(QGroupBox, "grp_motion_status")
    grp_cw = ctrl.window.findChild(QGroupBox, "grp_custom_widgets")
    if grp_cw is None:
        grp_cw = QGroupBox("Custom Station Controls", ctrl.motion_grid_host)
        grp_cw.setObjectName("grp_custom_widgets")
        grp_cw.setLayout(QGridLayout(grp_cw))
        grid = ctrl.motion_grid_host.layout()
        if isinstance(grid, QGridLayout):
            grid.addWidget(grp_cw, 3, 0, 1, 2)
    ctrl.grp_custom_widgets = grp_cw
    ctrl.btn_mc_enable = get(QPushButton, "btn_mc_enable")
    ctrl.btn_start_pg = get(QPushButton, "btn_start_pg")
    ctrl.btn_servo_on = get(QPushButton, "btn_servo_on")
    ctrl.btn_reset = get(QPushButton, "btn_reset")
    ctrl.btn_home = get(QPushButton, "btn_home")
    ctrl.btn_stop = get(QPushButton, "btn_stop")
    ctrl.btn_jog_fwd = get(QPushButton, "btn_jog_fwd")
    ctrl.btn_jog_rev = get(QPushButton, "btn_jog_rev")
    ctrl.cbo_preset = get(QComboBox, "cbo_preset")
    ctrl.btn_save_preset = get(QPushButton, "btn_save_preset")
    ctrl.lbl_target_pos = get(QLabel, "lbl_target_pos")
    ctrl.cbo_move_mode = get(QComboBox, "cbo_move_mode")
    ctrl.spin_target_pos = get(QDoubleSpinBox, "spin_target_pos")
    ctrl.spin_target_vel = get(QDoubleSpinBox, "spin_target_vel")
    ctrl.lbl_target_vel_rpm = get(QLabel, "lbl_target_vel_rpm")
    ctrl.lbl_accel = get(QLabel, "lbl_accel")
    ctrl.spin_accel = get(QDoubleSpinBox, "spin_accel")
    ctrl.lbl_decel = get(QLabel, "lbl_decel")
    ctrl.spin_decel = get(QDoubleSpinBox, "spin_decel")
    ctrl.lbl_jerk = get(QLabel, "lbl_jerk")
    ctrl.spin_jerk = get(QDoubleSpinBox, "spin_jerk")
    ctrl.btn_move_rel = get(QPushButton, "btn_move_rel")
    ctrl.btn_profile_preview = get(QPushButton, "btn_profile_preview")
    ctrl.frame_travel_bar = get(QFrame, "frame_travel_bar")

    # Pilot Lamps
    ctrl.led_mc_en = get(QLabel, "led_mc_en")
    ctrl.led_drv_ready = get(QLabel, "led_drv_ready")
    ctrl.led_lock1 = get(QLabel, "led_lock1")
    ctrl.led_pwr_status = get(QLabel, "led_pwr_status")
    ctrl.led_home_done = get(QLabel, "led_home_done")
    ctrl.led_move_done = get(QLabel, "led_move_done")
    ctrl.led_axis_busy = get(QLabel, "led_axis_busy")
    ctrl.led_axis_fault = get(QLabel, "led_axis_fault")

    # Quick Status Labels
    ctrl.lbl_sts_servo = get(QLabel, "lbl_sts_servo")
    ctrl.lbl_sts_homed = get(QLabel, "lbl_sts_homed")
    ctrl.lbl_sts_busy = get(QLabel, "lbl_sts_busy")
    ctrl.lbl_sts_pos_quick = get(QLabel, "lbl_sts_pos_quick")
    ctrl.lbl_sts_vel_quick = get(QLabel, "lbl_sts_vel_quick")
    ctrl.lbl_sts_cia_mode = get(QLabel, "lbl_sts_cia_mode")
    ctrl.frame_motor_visual = get(QFrame, "frame_motor_visual")

    # Prevent dynamic telemetry text width changes from shifting neighboring cards
    for lbl, min_w in (
        (ctrl.lbl_sts_pos_quick, 215),
        (ctrl.lbl_sts_vel_quick, 215),
        (ctrl.lbl_sts_servo, 140),
        (ctrl.lbl_sts_homed, 140),
        (ctrl.lbl_sts_busy, 140),
        (ctrl.lbl_sts_cia_mode, 140),
    ):
        lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lbl.setMinimumWidth(min_w)
    ctrl.lbl_axis_summary.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    ctrl.lbl_axis_summary.setMinimumWidth(160)

    form_status = ctrl.grp_motion_status.findChild(QFormLayout, "layout_motion_status")
    if form_status is not None:
        form_status.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
    split_status = ctrl.grp_motion_status.layout()
    if isinstance(split_status, QHBoxLayout) and split_status.count() >= 2:
        split_status.setStretch(0, 1)
        split_status.setStretch(1, 0)
    if isinstance(ctrl.motion_grid_host.layout(), QGridLayout):
        motion_grid = ctrl.motion_grid_host.layout()
        motion_grid.setColumnStretch(0, 1)
        motion_grid.setColumnStretch(1, 1)


def _bind_telemetry_tab_widgets(ctrl: Any) -> None:
    get = ctrl._get
    ctrl.grp_actual_pos = get(QWidget, "grp_actual_pos")
    ctrl.grp_actual_vel = get(QWidget, "grp_actual_vel")
    ctrl.lcd_actual_pos = get(QLCDNumber, "lcd_actual_pos")
    ctrl.lcd_actual_vel = get(QLCDNumber, "lcd_actual_vel")
    ctrl.lbl_actual_vel_rpm = get(QLabel, "lbl_actual_vel_rpm")
    ctrl.lcd_actual_torque = get(QLCDNumber, "lcd_actual_torque")
    ctrl.btn_record_csv = get(QPushButton, "btn_record_csv")
    ctrl.lbl_record_status = get(QLabel, "lbl_record_status")
    ctrl.btn_pause_trend = get(QPushButton, "btn_pause_trend")
    ctrl.chk_show_follow_err = get(QCheckBox, "chk_show_follow_err")
    ctrl.chk_show_all_axes_trend = QCheckBox(
        t("chk.all_axes_trend"),
        ctrl.chk_show_follow_err.parentWidget(),
    )
    ctrl.chk_show_all_axes_trend.setObjectName("chk_show_all_axes_trend")
    trend_bar_lay = (
        ctrl.chk_show_follow_err.parentWidget().layout()
        if ctrl.chk_show_follow_err.parentWidget() is not None
        else None
    )
    if trend_bar_lay is not None:
        idx_fe = trend_bar_lay.indexOf(ctrl.chk_show_follow_err)
        if idx_fe >= 0:
            trend_bar_lay.insertWidget(idx_fe + 1, ctrl.chk_show_all_axes_trend)
        else:
            trend_bar_lay.addWidget(ctrl.chk_show_all_axes_trend)
    ctrl.chk_show_all_axes_trend.setVisible(len(ctrl._get_axes_list()) > 1)
    ctrl.btn_export_chart = get(QPushButton, "btn_export_chart")
    ctrl.btn_load_csv = get(QPushButton, "btn_load_csv")
    ctrl.btn_export_report = get(QPushButton, "btn_export_report")
    ctrl.lbl_cursor_readout = get(QLabel, "lbl_cursor_readout")
    ctrl.lbl_cursor_readout.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    ctrl.lbl_cursor_readout.setMinimumWidth(160)
    ctrl.lbl_peak_stats = get(QLabel, "lbl_peak_stats")
    ctrl.lbl_peak_stats.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
    ctrl.btn_reset_peaks = get(QPushButton, "btn_reset_peaks")
    ctrl.frame_trend_chart = get(QFrame, "frame_trend_chart")


def _bind_diagnostics_tab_widgets(ctrl: Any) -> None:
    get = ctrl._get
    ctrl.lbl_fb_pwr_status = get(QLabel, "lbl_fb_pwr_status")
    ctrl.lbl_fb_pwr_busy = get(QLabel, "lbl_fb_pwr_busy")
    ctrl.lbl_fb_pwr_err = get(QLabel, "lbl_fb_pwr_err")
    ctrl.lbl_fb_pwr_errid = get(QLabel, "lbl_fb_pwr_errid")

    ctrl.lbl_fb_hm_done = get(QLabel, "lbl_fb_hm_done")
    ctrl.lbl_fb_hm_busy = get(QLabel, "lbl_fb_hm_busy")
    ctrl.lbl_fb_hm_aborted = get(QLabel, "lbl_fb_hm_aborted")
    ctrl.lbl_fb_hm_err = get(QLabel, "lbl_fb_hm_err")
    ctrl.lbl_fb_hm_errid = get(QLabel, "lbl_fb_hm_errid")

    ctrl.lbl_fb_mv_done = get(QLabel, "lbl_fb_mv_done")
    ctrl.lbl_fb_mv_busy = get(QLabel, "lbl_fb_mv_busy")
    ctrl.lbl_fb_mv_active = get(QLabel, "lbl_fb_mv_active")
    ctrl.lbl_fb_mv_aborted = get(QLabel, "lbl_fb_mv_aborted")
    ctrl.lbl_fb_mv_err = get(QLabel, "lbl_fb_mv_err")
    ctrl.lbl_fb_mv_errid = get(QLabel, "lbl_fb_mv_errid")

    ctrl.btn_sim_fault_limit = get(QPushButton, "btn_sim_fault_limit")
    ctrl.btn_sim_fault_drive = get(QPushButton, "btn_sim_fault_drive")
    ctrl.btn_sim_toggle_ready = get(QPushButton, "btn_sim_toggle_ready")
    ctrl.btn_sim_toggle_ecat = get(QPushButton, "btn_sim_toggle_ecat")
    ctrl.btn_sim_toggle_estop = get(QPushButton, "btn_sim_toggle_estop")
    ctrl.tbl_alarm_log = get(QTableWidget, "tbl_alarm_log")
    ctrl.btn_verify_tags = get(QPushButton, "btn_verify_tags")
    ctrl.btn_clear_log = get(QPushButton, "btn_clear_log")
    ctrl.btn_load_smc2 = get(QPushButton, "btn_load_smc2")
    ctrl.btn_drive_params = get(QPushButton, "btn_drive_params")
    ctrl.btn_tag_watch = get(QPushButton, "btn_tag_watch")
    ctrl.btn_scan_drives = get(QPushButton, "btn_scan_drives")
    ctrl.btn_fins_diag = QPushButton(t("btn.fins_diag"), ctrl.btn_scan_drives.parentWidget())
    ctrl.btn_fins_diag.setObjectName("btn_fins_diag")
    diag_bar_lay = ctrl.window.findChild(QHBoxLayout, "layout_plc_tools_bar")
    if diag_bar_lay is None and ctrl.btn_scan_drives.parentWidget() is not None:
        diag_bar_lay = ctrl.btn_scan_drives.parentWidget().layout()
    if diag_bar_lay is not None:
        idx_scan = diag_bar_lay.indexOf(ctrl.btn_scan_drives)
        if idx_scan >= 0:
            diag_bar_lay.insertWidget(idx_scan + 1, ctrl.btn_fins_diag)
        else:
            diag_bar_lay.addWidget(ctrl.btn_fins_diag)
    ctrl.lbl_g5_state_pill = get(QLabel, "lbl_g5_state_pill")
    ctrl.lbl_g5_sto_pill = get(QLabel, "lbl_g5_sto_pill")
    ctrl.lbl_g5_warn_banner = get(QLabel, "lbl_g5_warn_banner")
    ctrl.btn_refresh_drive_io = get(QPushButton, "btn_refresh_drive_io")
    ctrl.btn_drive_history = get(QPushButton, "btn_drive_history")
    ctrl.btn_commissioning_wizard = get(QPushButton, "btn_commissioning_wizard")
    ctrl.btn_lab_exercises = get(QPushButton, "btn_lab_exercises")
    ctrl.lbl_unacked_count = get(QLabel, "lbl_unacked_count")
    ctrl.chk_require_ack = get(QCheckBox, "chk_require_ack")
    ctrl.btn_ack_selected = get(QPushButton, "btn_ack_selected")
    ctrl.btn_ack_all = get(QPushButton, "btn_ack_all")
    ctrl.btn_export_alarms = get(QPushButton, "btn_export_alarms")


def _bind_sequence_tab_widgets(ctrl: Any) -> None:
    get = ctrl._get
    ctrl.cbo_seq_type = get(QComboBox, "cbo_seq_type")
    ctrl.spin_seq_dist = get(QDoubleSpinBox, "spin_seq_dist")
    ctrl.spin_seq_vel = get(QDoubleSpinBox, "spin_seq_vel")
    ctrl.spin_seq_dwell = get(QDoubleSpinBox, "spin_seq_dwell")
    ctrl.line_seq_tag = get(QLineEdit, "line_seq_tag")
    ctrl.cbo_seq_op = get(QComboBox, "cbo_seq_op")
    ctrl.line_seq_val = get(QLineEdit, "line_seq_val")
    ctrl.spin_seq_jump = get(QSpinBox, "spin_seq_jump")
    ctrl.btn_seq_add = get(QPushButton, "btn_seq_add")
    ctrl.btn_seq_teach = get(QPushButton, "btn_seq_teach")
    ctrl.btn_seq_remove = get(QPushButton, "btn_seq_remove")
    ctrl.btn_seq_up = get(QPushButton, "btn_seq_up")
    ctrl.btn_seq_down = get(QPushButton, "btn_seq_down")
    ctrl.tbl_sequence = get(QTableWidget, "tbl_sequence")
    ctrl.btn_seq_run = get(QPushButton, "btn_seq_run")
    ctrl.btn_seq_stop = get(QPushButton, "btn_seq_stop")
    ctrl.chk_seq_loop = get(QCheckBox, "chk_seq_loop")
    ctrl.lbl_seq_status = get(QLabel, "lbl_seq_status")
    ctrl.btn_seq_save = get(QPushButton, "btn_seq_save")
    ctrl.btn_seq_load = get(QPushButton, "btn_seq_load")
    ctrl.btn_seq_demo = QPushButton(t("btn.seq_demo"), ctrl.btn_seq_load.parentWidget())
    ctrl.btn_seq_demo.setObjectName("btn_seq_demo")
    seq_ctrl_lay = ctrl.window.findChild(QHBoxLayout, "layout_seq_controls")
    if seq_ctrl_lay is not None:
        idx_load = seq_ctrl_lay.indexOf(ctrl.btn_seq_load)
        if idx_load >= 0:
            seq_ctrl_lay.insertWidget(idx_load + 1, ctrl.btn_seq_demo)
        else:
            seq_ctrl_lay.addWidget(ctrl.btn_seq_demo)
    ctrl._rebuild_demo_recipe_menu()

    ctrl.statusbar = get(QStatusBar, "statusbar")


def bind_controller_widgets(ctrl: Any) -> None:
    """Bind all ``main_window.ui`` widgets and dynamic toolbar controls onto ``ctrl``."""
    _bind_header_widgets(ctrl)
    _bind_motion_tab_widgets(ctrl)
    _bind_telemetry_tab_widgets(ctrl)
    _bind_diagnostics_tab_widgets(ctrl)
    _bind_sequence_tab_widgets(ctrl)
