"""Guided Servo Tuning & Vibration Suppression Assistant dialog for Accurax G5."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app_paths import writable_app_dir
from g5_tuning import (
    ADAPTIVE_FILTER_MODES,
    AUTOTUNE_MODES,
    G5TuningConfig,
    build_tuning_sdo_writes,
    capture_pre_tuning_snapshot,
    validate_tuning_config,
)
from i18n import t


class TuningAssistantDialog(QDialog):
    """Engineer-gated Servo Tuning & Vibration Suppression Assistant."""

    def __init__(
        self,
        node_adr: int = 1,
        drive_model: str = "R88D-KN02H-ECT",
        project_name: str = "",
        initial_config: G5TuningConfig | None = None,
        on_write_live: Callable[[int, list[dict[str, Any]]], None] | None = None,
        on_reset_peak_fe: Callable[[], None] | None = None,
        backup_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.tuning.title"))
        self.resize(780, 610)
        self._node_adr = max(1, int(node_adr or 1))
        self._drive_model = str(drive_model or "R88D-KN02H-ECT")
        self._project_name = str(project_name or "")
        self._on_write_live = on_write_live
        self._on_reset_peak_fe = on_reset_peak_fe
        self._backup_dir = Path(backup_dir) if backup_dir is not None else (writable_app_dir() / "logs")
        self._can_write = False
        self._is_online = False
        self._backup_taken = False
        self._last_backup_path: Path | None = None
        self._baseline_peak_fe: float | None = None
        self._current_live_fe: float = 0.0
        self._current_peak_fe: float = 0.0

        root = QVBoxLayout(self)
        root.setSpacing(8)

        self.lbl_header = QLabel(
            f"Target: Node {self._node_adr} ({self._drive_model}) — Automatic pre-tuning backup enabled"
        )
        self.lbl_header.setStyleSheet("font-weight: 600;")
        root.addWidget(self.lbl_header)

        # 1. Realtime Autotuning (Pn002-Pn004)
        grp_auto = QGroupBox("1. Realtime Autotuning (Pn002–Pn004, Attribute A)")
        g_auto = QGridLayout(grp_auto)
        self.cbo_autotune_mode = QComboBox()
        for code, label in AUTOTUNE_MODES.items():
            self.cbo_autotune_mode.addItem(label, code)
        self.slider_rigidity = QSlider(Qt.Orientation.Horizontal)
        self.slider_rigidity.setRange(0, 31)
        self.spin_rigidity = QSpinBox()
        self.spin_rigidity.setRange(0, 31)
        self.slider_rigidity.valueChanged.connect(self.spin_rigidity.setValue)
        self.spin_rigidity.valueChanged.connect(self.slider_rigidity.setValue)
        self.spin_inertia_ratio = QSpinBox()
        self.spin_inertia_ratio.setRange(0, 10000)
        self.spin_inertia_ratio.setSuffix(" %")

        g_auto.addWidget(QLabel("Autotuning Mode (Pn002 / 3002h):"), 0, 0)
        g_auto.addWidget(self.cbo_autotune_mode, 0, 1, 1, 2)
        g_auto.addWidget(QLabel("Machine Rigidity (Pn003 / 3003h):"), 1, 0)
        g_auto.addWidget(self.slider_rigidity, 1, 1)
        g_auto.addWidget(self.spin_rigidity, 1, 2)
        g_auto.addWidget(QLabel("Inertia Ratio (Pn004 / 3004h):"), 2, 0)
        g_auto.addWidget(self.spin_inertia_ratio, 2, 1)
        root.addWidget(grp_auto)

        # 2. Manual Gains & Compensation (Attribute A)
        grp_gains = QGroupBox("2. Manual Gains, Disturbance Observer & Friction Compensation (Attribute A)")
        g_gains = QGridLayout(grp_gains)
        self.spin_pos_gain1 = QSpinBox()
        self.spin_pos_gain1.setRange(0, 30000)
        self.spin_pos_gain1.setSuffix(" (0.1/s)")
        self.spin_vel_gain1 = QSpinBox()
        self.spin_vel_gain1.setRange(10, 32767)
        self.spin_vel_gain1.setSuffix(" (0.1 Hz)")
        self.spin_vel_int1 = QSpinBox()
        self.spin_vel_int1.setRange(1, 10000)
        self.spin_vel_int1.setSuffix(" (0.1 ms)")
        self.spin_dist_gain = QSpinBox()
        self.spin_dist_gain.setRange(0, 100)
        self.spin_dist_gain.setSuffix(" %")
        self.spin_dist_filter = QSpinBox()
        self.spin_dist_filter.setRange(10, 2500)
        self.spin_dist_filter.setSuffix(" (0.01 ms)")
        self.spin_trq_offset = QSpinBox()
        self.spin_trq_offset.setRange(-100, 100)
        self.spin_trq_offset.setSuffix(" %")
        self.spin_fwd_friction = QSpinBox()
        self.spin_fwd_friction.setRange(-100, 100)
        self.spin_fwd_friction.setSuffix(" %")
        self.spin_rev_friction = QSpinBox()
        self.spin_rev_friction.setRange(-100, 100)
        self.spin_rev_friction.setSuffix(" %")

        g_gains.addWidget(QLabel("Pos Gain 1 (Pn100):"), 0, 0)
        g_gains.addWidget(self.spin_pos_gain1, 0, 1)
        g_gains.addWidget(QLabel("Vel Gain 1 (Pn101):"), 0, 2)
        g_gains.addWidget(self.spin_vel_gain1, 0, 3)
        g_gains.addWidget(QLabel("Vel Int Time (Pn102):"), 1, 0)
        g_gains.addWidget(self.spin_vel_int1, 1, 1)
        g_gains.addWidget(QLabel("Disturbance Gain (3623h):"), 1, 2)
        g_gains.addWidget(self.spin_dist_gain, 1, 3)
        g_gains.addWidget(QLabel("Disturbance Filter (3624h):"), 2, 0)
        g_gains.addWidget(self.spin_dist_filter, 2, 1)
        g_gains.addWidget(QLabel("Torque Offset (3607h):"), 2, 2)
        g_gains.addWidget(self.spin_trq_offset, 2, 3)
        g_gains.addWidget(QLabel("Fwd Friction (3608h):"), 3, 0)
        g_gains.addWidget(self.spin_fwd_friction, 3, 1)
        g_gains.addWidget(QLabel("Rev Friction (3609h):"), 3, 2)
        g_gains.addWidget(self.spin_rev_friction, 3, 3)
        root.addWidget(grp_gains)

        # 3. Vibration Suppression Filters (Attribute B)
        grp_vib = QGroupBox("3. Notch, Adaptive & Damping Filters (Attribute B — Servo OFF to write)")
        g_vib = QGridLayout(grp_vib)
        self.chk_include_filters = QCheckBox("Write Vibration Filters (requires Servo OFF)")
        self.chk_include_filters.setChecked(True)
        self.cbo_adaptive_filter = QComboBox()
        for code, label in ADAPTIVE_FILTER_MODES.items():
            self.cbo_adaptive_filter.addItem(label, code)
        self.spin_notch1_freq = QSpinBox()
        self.spin_notch1_freq.setRange(50, 5000)
        self.spin_notch1_freq.setSuffix(" Hz")
        self.spin_notch1_width = QSpinBox()
        self.spin_notch1_width.setRange(0, 20)
        self.spin_notch1_depth = QSpinBox()
        self.spin_notch1_depth.setRange(0, 99)

        self.spin_notch2_freq = QSpinBox()
        self.spin_notch2_freq.setRange(50, 5000)
        self.spin_notch2_freq.setSuffix(" Hz")
        self.spin_notch2_width = QSpinBox()
        self.spin_notch2_width.setRange(0, 20)
        self.spin_notch2_depth = QSpinBox()
        self.spin_notch2_depth.setRange(0, 99)

        self.spin_damping1_freq = QSpinBox()
        self.spin_damping1_freq.setRange(0, 2000)
        self.spin_damping1_freq.setSuffix(" (0.1 Hz)")
        self.spin_damping1_filter = QSpinBox()
        self.spin_damping1_filter.setRange(0, 1000)
        self.spin_damping1_filter.setSuffix(" (0.1 Hz)")

        g_vib.addWidget(self.chk_include_filters, 0, 0, 1, 2)
        g_vib.addWidget(QLabel("Adaptive Filter (3200h):"), 0, 2)
        g_vib.addWidget(self.cbo_adaptive_filter, 0, 3, 1, 3)

        g_vib.addWidget(QLabel("Notch 1 Freq (3201h):"), 1, 0)
        g_vib.addWidget(self.spin_notch1_freq, 1, 1)
        g_vib.addWidget(QLabel("Width (3202h):"), 1, 2)
        g_vib.addWidget(self.spin_notch1_width, 1, 3)
        g_vib.addWidget(QLabel("Depth (3203h):"), 1, 4)
        g_vib.addWidget(self.spin_notch1_depth, 1, 5)

        g_vib.addWidget(QLabel("Notch 2 Freq (3204h):"), 2, 0)
        g_vib.addWidget(self.spin_notch2_freq, 2, 1)
        g_vib.addWidget(QLabel("Width (3205h):"), 2, 2)
        g_vib.addWidget(self.spin_notch2_width, 2, 3)
        g_vib.addWidget(QLabel("Depth (3206h):"), 2, 4)
        g_vib.addWidget(self.spin_notch2_depth, 2, 5)

        g_vib.addWidget(QLabel("Damping 1 Freq (3214h):"), 3, 0)
        g_vib.addWidget(self.spin_damping1_freq, 3, 1)
        g_vib.addWidget(QLabel("Damping 1 Filter (3215h):"), 3, 2)
        g_vib.addWidget(self.spin_damping1_filter, 3, 3)
        root.addWidget(grp_vib)

        # 4. Following Error Before vs. After Panel
        grp_fe = QGroupBox("4. Following Error (60F4h) Before vs. After Comparison")
        g_fe = QGridLayout(grp_fe)
        self.lbl_fe_before = QLabel("Baseline Peak FE: —")
        self.lbl_fe_live = QLabel("Live FE: 0.0 pls | Current Peak FE: 0.0 pls")
        self.lbl_fe_delta = QLabel("Change: —")
        self.btn_reset_fe_peak = QPushButton("Reset Peak FE")
        self.btn_reset_fe_peak.clicked.connect(self._on_reset_fe_clicked)
        self.lbl_backup_status = QLabel("Pre-tuning backup: not yet captured in this session.")
        self.lbl_backup_status.setWordWrap(True)

        g_fe.addWidget(self.lbl_fe_before, 0, 0)
        g_fe.addWidget(self.lbl_fe_live, 0, 1)
        g_fe.addWidget(self.lbl_fe_delta, 0, 2)
        g_fe.addWidget(self.btn_reset_fe_peak, 0, 3)
        g_fe.addWidget(self.lbl_backup_status, 1, 0, 1, 4)
        root.addWidget(grp_fe)

        # Bottom Actions
        btn_row = QHBoxLayout()
        self.btn_capture_backup = QPushButton("Capture Pre-Tuning Backup")
        self.btn_capture_backup.setObjectName("btn_capture_backup")
        self.btn_capture_backup.clicked.connect(self.capture_backup)
        self.btn_apply_tuning = QPushButton("Apply Tuning SDOs")
        self.btn_apply_tuning.setObjectName("btn_apply_tuning")
        self.btn_apply_tuning.clicked.connect(self.apply_tuning)
        self.btn_close = QPushButton(t("dlg.common.close"))
        self.btn_close.clicked.connect(self.close)
        btn_row.addWidget(self.btn_capture_backup)
        btn_row.addWidget(self.btn_apply_tuning)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_close)
        root.addLayout(btn_row)

        self.set_tuning_config(initial_config or G5TuningConfig())
        self.set_permissions(False, False)

    def set_target(self, node_adr: int, drive_model: str, project_name: str = "") -> None:
        self._node_adr = max(1, int(node_adr or 1))
        self._drive_model = str(drive_model or "R88D-KN02H-ECT")
        self._project_name = str(project_name or "")
        self.lbl_header.setText(
            f"Target: Node {self._node_adr} ({self._drive_model}) — Automatic pre-tuning backup enabled"
        )

    def set_permissions(self, can_write: bool, is_online: bool) -> None:
        self._can_write = bool(can_write)
        self._is_online = bool(is_online)
        self.btn_apply_tuning.setEnabled(self._can_write and self._is_online and self._on_write_live is not None)

    def set_tuning_config(self, cfg: G5TuningConfig) -> None:
        idx_m = self.cbo_autotune_mode.findData(int(cfg.autotune_mode))
        if idx_m >= 0:
            self.cbo_autotune_mode.setCurrentIndex(idx_m)
        self.spin_rigidity.setValue(int(cfg.rigidity))
        self.spin_inertia_ratio.setValue(int(cfg.inertia_ratio))
        self.spin_pos_gain1.setValue(int(cfg.pos_gain1))
        self.spin_vel_gain1.setValue(int(cfg.vel_gain1))
        self.spin_vel_int1.setValue(int(cfg.vel_int_time1))

        idx_a = self.cbo_adaptive_filter.findData(int(cfg.adaptive_filter))
        if idx_a >= 0:
            self.cbo_adaptive_filter.setCurrentIndex(idx_a)
        self.spin_notch1_freq.setValue(int(cfg.notch1_freq))
        self.spin_notch1_width.setValue(int(cfg.notch1_width))
        self.spin_notch1_depth.setValue(int(cfg.notch1_depth))
        self.spin_notch2_freq.setValue(int(cfg.notch2_freq))
        self.spin_notch2_width.setValue(int(cfg.notch2_width))
        self.spin_notch2_depth.setValue(int(cfg.notch2_depth))
        self.spin_damping1_freq.setValue(int(cfg.damping1_freq))
        self.spin_damping1_filter.setValue(int(cfg.damping1_filter))

        self.spin_dist_gain.setValue(int(cfg.disturbance_gain))
        self.spin_dist_filter.setValue(int(cfg.disturbance_filter))
        self.spin_trq_offset.setValue(int(cfg.torque_offset))
        self.spin_fwd_friction.setValue(int(cfg.fwd_friction_offset))
        self.spin_rev_friction.setValue(int(cfg.rev_friction_offset))

    def current_tuning_config(self) -> G5TuningConfig:
        return G5TuningConfig(
            autotune_mode=int(self.cbo_autotune_mode.currentData() or 0),
            rigidity=int(self.spin_rigidity.value()),
            inertia_ratio=int(self.spin_inertia_ratio.value()),
            pos_gain1=int(self.spin_pos_gain1.value()),
            vel_gain1=int(self.spin_vel_gain1.value()),
            vel_int_time1=int(self.spin_vel_int1.value()),
            adaptive_filter=int(self.cbo_adaptive_filter.currentData() or 0),
            notch1_freq=int(self.spin_notch1_freq.value()),
            notch1_width=int(self.spin_notch1_width.value()),
            notch1_depth=int(self.spin_notch1_depth.value()),
            notch2_freq=int(self.spin_notch2_freq.value()),
            notch2_width=int(self.spin_notch2_width.value()),
            notch2_depth=int(self.spin_notch2_depth.value()),
            damping1_freq=int(self.spin_damping1_freq.value()),
            damping1_filter=int(self.spin_damping1_filter.value()),
            disturbance_gain=int(self.spin_dist_gain.value()),
            disturbance_filter=int(self.spin_dist_filter.value()),
            torque_offset=int(self.spin_trq_offset.value()),
            fwd_friction_offset=int(self.spin_fwd_friction.value()),
            rev_friction_offset=int(self.spin_rev_friction.value()),
        )

    def update_following_error(self, live_fe_pls: float, peak_fe_pls: float) -> None:
        self._current_live_fe = float(live_fe_pls)
        self._current_peak_fe = float(peak_fe_pls)
        self.lbl_fe_live.setText(
            f"Live FE: {self._current_live_fe:+,.1f} pls | Current Peak FE: {self._current_peak_fe:,.1f} pls"
        )
        if self._baseline_peak_fe is not None:
            delta = self._current_peak_fe - self._baseline_peak_fe
            if self._baseline_peak_fe > 1e-3:
                pct = (delta / self._baseline_peak_fe) * 100.0
                self.lbl_fe_delta.setText(f"Delta: {delta:+,.1f} pls ({pct:+.1f}%)")
            else:
                self.lbl_fe_delta.setText(f"Delta: {delta:+,.1f} pls")
            color = "#34d399" if delta <= 0 else "#fbbf24"
            self.lbl_fe_delta.setStyleSheet(f"color: {color}; font-weight: 600;")

    @Slot()
    def _on_reset_fe_clicked(self) -> None:
        self._current_peak_fe = 0.0
        if self._on_reset_peak_fe is not None:
            self._on_reset_peak_fe()
        self.update_following_error(self._current_live_fe, 0.0)

    @Slot()
    def capture_backup(self) -> Path:
        cfg = self.current_tuning_config()
        _, path = capture_pre_tuning_snapshot(
            cfg,
            self._backup_dir,
            drive_model=self._drive_model,
            node_address=self._node_adr,
            project_name=self._project_name,
        )
        self._backup_taken = True
        self._last_backup_path = path
        self._baseline_peak_fe = self._current_peak_fe
        self.lbl_fe_before.setText(f"Baseline Peak FE: {self._baseline_peak_fe:,.1f} pls")
        self.lbl_backup_status.setText(f"Pre-tuning backup saved: {path.name}")
        self.lbl_backup_status.setStyleSheet("color: #34d399;")
        self.update_following_error(self._current_live_fe, self._current_peak_fe)
        return path

    @Slot()
    def apply_tuning(self) -> bool:
        if not self._can_write or not self._is_online or self._on_write_live is None:
            return False
        cfg = self.current_tuning_config()
        ok, errors = validate_tuning_config(cfg)
        if not ok:
            QMessageBox.warning(self, "Invalid Tuning Parameters", "\n".join(errors))
            return False
        if not self._backup_taken:
            self.capture_backup()
        items = build_tuning_sdo_writes(
            cfg,
            include_gains=True,
            include_filters=self.chk_include_filters.isChecked(),
            include_compensation=True,
        )
        self._on_write_live(self._node_adr, items)
        return True
