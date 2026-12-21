"""Interactive Motion Profile Calculator & Preview dialog (Trapezoidal / S-Curve)."""

from __future__ import annotations

from collections.abc import Callable

import pyqtgraph as pg
from PySide6.QtCore import Slot
from PySide6.QtWidgets import (
    QDialog,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from i18n import t
from motion_profile import compute_motion_profile


class MotionProfileDialog(QDialog):
    """Pre-move Position, Velocity (RPM) & Inertial Torque preview calculator."""

    def __init__(
        self,
        distance_pls: float = 500_000.0,
        velocity_pls_s: float = 500_000.0,
        accel_pls_s2: float = 500.0,
        decel_pls_s2: float = 500.0,
        jerk_pls_s3: float = 0.0,
        pulses_per_rev: float = 10_000.0,
        on_pull_tab1: Callable[[], dict[str, float]] | None = None,
        on_apply_tab1: Callable[[float, float, float, float, float], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.profile.title"))
        self.resize(840, 620)
        self._pulses_per_rev = max(1.0, float(pulses_per_rev or 10_000.0))
        self._on_pull_tab1 = on_pull_tab1
        self._on_apply_tab1 = on_apply_tab1

        root = QVBoxLayout(self)
        root.setSpacing(8)

        grp_in = QGroupBox("Move Parameters (Native Pulses)")
        g = QGridLayout(grp_in)

        self.spin_distance = QDoubleSpinBox()
        self.spin_distance.setRange(-100_000_000.0, 100_000_000.0)
        self.spin_distance.setDecimals(1)
        self.spin_distance.setSuffix(" pls")
        self.spin_distance.setValue(float(distance_pls))

        self.spin_velocity = QDoubleSpinBox()
        self.spin_velocity.setRange(1.0, 100_000_000.0)
        self.spin_velocity.setDecimals(1)
        self.spin_velocity.setSuffix(" pls/s")
        self.spin_velocity.setValue(max(1.0, abs(float(velocity_pls_s))))

        self.spin_accel = QDoubleSpinBox()
        self.spin_accel.setRange(1.0, 100_000_000.0)
        self.spin_accel.setDecimals(1)
        self.spin_accel.setSuffix(" pls/s²")
        self.spin_accel.setValue(max(1.0, abs(float(accel_pls_s2))))

        self.spin_decel = QDoubleSpinBox()
        self.spin_decel.setRange(1.0, 100_000_000.0)
        self.spin_decel.setDecimals(1)
        self.spin_decel.setSuffix(" pls/s²")
        self.spin_decel.setValue(max(1.0, abs(float(decel_pls_s2))))

        self.spin_jerk = QDoubleSpinBox()
        self.spin_jerk.setRange(0.0, 1_000_000_000.0)
        self.spin_jerk.setDecimals(1)
        self.spin_jerk.setSuffix(" pls/s³")
        self.spin_jerk.setValue(max(0.0, float(jerk_pls_s3)))

        self.spin_inertia_ratio = QDoubleSpinBox()
        self.spin_inertia_ratio.setRange(0.0, 10_000.0)
        self.spin_inertia_ratio.setDecimals(0)
        self.spin_inertia_ratio.setSuffix(" %")
        self.spin_inertia_ratio.setValue(100.0)

        for sp in (
            self.spin_distance,
            self.spin_velocity,
            self.spin_accel,
            self.spin_decel,
            self.spin_jerk,
            self.spin_inertia_ratio,
        ):
            sp.valueChanged.connect(self.recompute)

        g.addWidget(QLabel("Distance:"), 0, 0)
        g.addWidget(self.spin_distance, 0, 1)
        g.addWidget(QLabel("Target Velocity:"), 0, 2)
        g.addWidget(self.spin_velocity, 0, 3)
        g.addWidget(QLabel("Acceleration:"), 1, 0)
        g.addWidget(self.spin_accel, 1, 1)
        g.addWidget(QLabel("Deceleration:"), 1, 2)
        g.addWidget(self.spin_decel, 1, 3)
        g.addWidget(QLabel("Jerk (0=Trap):"), 2, 0)
        g.addWidget(self.spin_jerk, 2, 1)
        g.addWidget(QLabel("Inertia Ratio (Pn004):"), 2, 2)
        g.addWidget(self.spin_inertia_ratio, 2, 3)
        root.addWidget(grp_in)

        self.lbl_profile_summary = QLabel("")
        self.lbl_profile_summary.setWordWrap(True)
        root.addWidget(self.lbl_profile_summary)

        # 3 stacked PyQtGraph plots
        pg_win = pg.GraphicsLayoutWidget()
        pg_win.setBackground("#12161f")
        self.plot_pos = pg_win.addPlot(row=0, col=0, title="Position (pls)")
        self.plot_pos.showGrid(x=True, y=True, alpha=0.25)
        self.curve_pos = self.plot_pos.plot(pen=pg.mkPen("#34d399", width=2.0))

        self.plot_vel = pg_win.addPlot(row=1, col=0, title="Velocity (RPM)")
        self.plot_vel.showGrid(x=True, y=True, alpha=0.25)
        self.plot_vel.setXLink(self.plot_pos)
        self.curve_vel = self.plot_vel.plot(pen=pg.mkPen("#38bdf8", width=2.0))

        self.plot_trq = pg_win.addPlot(row=2, col=0, title="Est. Inertial Torque (% rated)")
        self.plot_trq.showGrid(x=True, y=True, alpha=0.25)
        self.plot_trq.setXLink(self.plot_pos)
        self.plot_trq.setLabel("bottom", "Time", units="s")
        self.curve_trq = self.plot_trq.plot(pen=pg.mkPen("#fbbf24", width=2.0))
        root.addWidget(pg_win, 1)

        btns = QHBoxLayout()
        self.btn_pull_tab1 = QPushButton("Load from Tab 1")
        self.btn_pull_tab1.clicked.connect(self._on_pull_clicked)
        self.btn_apply_tab1 = QPushButton("Apply to Tab 1")
        self.btn_apply_tab1.setObjectName("btn_apply_profile_tab1")
        self.btn_apply_tab1.clicked.connect(self._on_apply_clicked)
        btns.addWidget(self.btn_pull_tab1)
        btns.addWidget(self.btn_apply_tab1)
        btns.addStretch(1)
        self.btn_close = QPushButton(t("dlg.common.close"))
        self.btn_close.clicked.connect(self.close)
        btns.addWidget(self.btn_close)
        root.addLayout(btns)

        self.recompute()

    def set_parameters(
        self,
        distance_pls: float,
        velocity_pls_s: float,
        accel_pls_s2: float,
        decel_pls_s2: float,
        jerk_pls_s3: float,
        pulses_per_rev: float = 10_000.0,
    ) -> None:
        self._pulses_per_rev = max(1.0, float(pulses_per_rev or 10_000.0))
        for sp, val in (
            (self.spin_distance, float(distance_pls)),
            (self.spin_velocity, max(1.0, abs(float(velocity_pls_s)))),
            (self.spin_accel, max(1.0, abs(float(accel_pls_s2)))),
            (self.spin_decel, max(1.0, abs(float(decel_pls_s2)))),
            (self.spin_jerk, max(0.0, float(jerk_pls_s3))),
        ):
            sp.blockSignals(True)
            sp.setValue(val)
            sp.blockSignals(False)
        self.recompute()

    @Slot()
    def recompute(self) -> None:
        res = compute_motion_profile(
            self.spin_distance.value(),
            self.spin_velocity.value(),
            self.spin_accel.value(),
            self.spin_decel.value(),
            self.spin_jerk.value(),
            pulses_per_rev=self._pulses_per_rev,
            inertia_ratio_pct=self.spin_inertia_ratio.value(),
        )
        self.curve_pos.setData(res.times, res.positions)
        self.curve_vel.setData(res.times, res.velocities_rpm)
        self.curve_trq.setData(res.times, res.torques_pct)

        warnings: list[str] = []
        if res.exceeds_3000_rpm:
            warnings.append("EXCEEDS 3,000 RPM")
        if res.exceeds_rated_torque:
            warnings.append("EXCEEDS 100% RATED TORQUE")
        warn_txt = f"  |  WARNING: {', '.join(warnings)}" if warnings else ""
        self.lbl_profile_summary.setText(
            f"Shape: {res.profile_shape}  |  Total Time: {res.t_total:.3f} s "
            f"(Accel {res.t_accel:.3f}s / Cruise {res.t_cruise:.3f}s / Decel {res.t_decel:.3f}s)  |  "
            f"Peak Speed: {res.v_peak_rpm:,.1f} RPM  |  Est. Peak Torque: {res.est_peak_torque_pct:.1f}%{warn_txt}"
        )
        self.lbl_profile_summary.setStyleSheet(
            "color: #fbbf24; font-weight: 700;" if warnings else "color: #34d399; font-weight: 600;"
        )

    @Slot()
    def _on_pull_clicked(self) -> None:
        if self._on_pull_tab1 is None:
            return
        vals = self._on_pull_tab1()
        self.set_parameters(
            vals.get("distance", 0.0),
            vals.get("velocity", 1000.0),
            vals.get("accel", 500.0),
            vals.get("decel", 500.0),
            vals.get("jerk", 0.0),
            vals.get("pulses_per_rev", self._pulses_per_rev),
        )

    @Slot()
    def _on_apply_clicked(self) -> None:
        if self._on_apply_tab1 is not None:
            self._on_apply_tab1(
                self.spin_distance.value(),
                self.spin_velocity.value(),
                self.spin_accel.value(),
                self.spin_decel.value(),
                self.spin_jerk.value(),
            )
