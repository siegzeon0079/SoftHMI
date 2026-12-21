"""Guided, read-only motor position scaling calibration dialog."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from position_calibration import (
    PositionCalibrationReading,
    PositionCalibrationResult,
    calculate_position_calibration,
)


class PositionCalibrationDialog(QDialog):
    """Collect a baseline, a hand-turned endpoint, and the reverse return sample."""

    _SAMPLE_KEY = "position_calibration_6064"
    _SAMPLE_STAGES = ("baseline", "direction_a", "direction_b")

    def __init__(
        self,
        *,
        axis_id: str,
        node_adr: int,
        current_pulses_per_rev: float,
        on_read_sdo: Callable[[int, list[dict[str, Any]]], None] | None,
        parent: Any = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Motor Position Scaling Calibration")
        self.resize(620, 560)
        self._axis_id = str(axis_id)
        self._node_adr = max(1, int(node_adr))
        self._current_pulses_per_rev = float(current_pulses_per_rev)
        self._on_read_sdo = on_read_sdo
        self._request_key = f"{self._SAMPLE_KEY}_{uuid4().hex}"
        self._latest_snapshot: Any = None
        self._online = False
        self._simulation = True
        self._stage_index = 0
        self._pending_stage: str | None = None
        self._pending_axis_position: float | None = None
        self._turns_per_leg: float | None = None
        self._readings: list[PositionCalibrationReading] = []
        self._result: PositionCalibrationResult | None = None
        self._sample_timeout = QTimer(self)
        self._sample_timeout.setSingleShot(True)
        self._sample_timeout.setInterval(6000)
        self._sample_timeout.timeout.connect(self._on_sample_timeout)

        root = QVBoxLayout(self)
        self.lbl_target = QLabel(f"Axis: {self._axis_id}    EtherCAT node: {self._node_adr}")
        root.addWidget(self.lbl_target)
        root.addWidget(
            QLabel(
                "This tool only reads position. It never commands motion or writes PLC/drive settings. "
                "It samples CoE 0x6064 (drive command units) and the current Sysmac axis position."
            )
        )

        self.spin_turns = QDoubleSpinBox()
        self.spin_turns.setRange(0.25, 10.0)
        self.spin_turns.setSingleStep(0.25)
        self.spin_turns.setDecimals(2)
        self.spin_turns.setValue(0.5)
        turns_row = QHBoxLayout()
        turns_row.addWidget(QLabel("Manual shaft rotation per leg (turns):"))
        turns_row.addWidget(self.spin_turns)
        turns_row.addStretch(1)
        root.addLayout(turns_row)
        root.addWidget(
            QLabel(
                "Use a visible shaft mark. Capture at rest: baseline, rotate in one direction by the "
                "selected amount, capture, then return by the same amount in the opposite direction."
            )
        )

        self.chk_servo_disabled = QCheckBox("Servo torque is disabled")
        self.chk_brake_released = QCheckBox("Holding brake is disengaged")
        self.chk_load_secured = QCheckBox("Load is secured and the shaft is safe to turn by hand")
        self.chk_servo_disabled.toggled.connect(self._refresh_enabled)
        self.chk_brake_released.toggled.connect(self._refresh_enabled)
        self.chk_load_secured.toggled.connect(self._refresh_enabled)
        root.addWidget(self.chk_servo_disabled)
        root.addWidget(self.chk_brake_released)
        root.addWidget(self.chk_load_secured)

        self.lbl_feedback = QLabel("Connect to a live PLC and drive to begin.")
        self.lbl_feedback.setWordWrap(True)
        root.addWidget(self.lbl_feedback)
        self.lbl_stage = QLabel("")
        self.lbl_stage.setWordWrap(True)
        root.addWidget(self.lbl_stage)

        actions = QHBoxLayout()
        self.btn_capture = QPushButton("Capture Position")
        self.btn_capture.clicked.connect(self._request_sample)
        self.btn_reset = QPushButton("Start Over")
        self.btn_reset.clicked.connect(lambda: self._reset())
        actions.addWidget(self.btn_capture)
        actions.addWidget(self.btn_reset)
        actions.addStretch(1)
        root.addLayout(actions)

        self.txt_result = QTextEdit()
        self.txt_result.setReadOnly(True)
        self.txt_result.setPlaceholderText("Calibration candidates will appear here after all three samples.")
        root.addWidget(self.txt_result, 1)

        bottom = QHBoxLayout()
        self.btn_copy = QPushButton("Copy Results")
        self.btn_copy.clicked.connect(self._copy_results)
        self.btn_copy.setEnabled(False)
        self.btn_close = QPushButton("Close")
        self.btn_close.clicked.connect(self.close)
        bottom.addWidget(self.btn_copy)
        bottom.addStretch(1)
        bottom.addWidget(self.btn_close)
        root.addLayout(bottom)

        self._refresh_stage()
        self._refresh_enabled()

    def set_connection(self, online: bool, simulation: bool) -> None:
        self._online = bool(online)
        self._simulation = bool(simulation)
        if (not self._online or self._simulation) and (self._readings or self._pending_stage) and self._result is None:
            self._reset("Connection lost or simulation selected; calibration samples were discarded.")
        self._refresh_enabled()

    def set_target(self, axis_id: str, node_adr: int, current_pulses_per_rev: float) -> None:
        self._axis_id = str(axis_id)
        self._node_adr = max(1, int(node_adr))
        self._current_pulses_per_rev = float(current_pulses_per_rev)
        self.lbl_target.setText(f"Axis: {self._axis_id}    EtherCAT node: {self._node_adr}")
        self._reset("Target axis changed. Align the shaft and capture a new baseline.")
        self.setWindowTitle(f"Motor Position Scaling Calibration - {self._axis_id}")

    def update_telemetry(self, snapshot: Any) -> None:
        self._latest_snapshot = snapshot
        if (self._readings or self._pending_stage) and self._result is None and bool(getattr(snapshot, "servo_on", False)):
            self._reset("Calibration stopped because servo torque became enabled.")
            return
        self._refresh_enabled()

    def on_sdo_read_completed(self, result: dict[str, Any]) -> None:
        if result.get("key") != self._request_key or self._pending_stage is None:
            return
        stage = self._pending_stage
        self._pending_stage = None
        pending_axis_position = self._pending_axis_position
        self._pending_axis_position = None
        self._sample_timeout.stop()
        if not result.get("ok"):
            self.lbl_feedback.setText(
                "Could not read drive position feedback: "
                f"{result.get('error') or 'SDO read failed.'}"
            )
            self._refresh_enabled()
            return

        try:
            position_value = result.get("value")
            if isinstance(position_value, bool):
                raise ValueError("Drive feedback returned a non-integer value.")
            position_float = float(position_value)
            if not math.isfinite(position_float) or not position_float.is_integer():
                raise ValueError("Drive feedback returned a non-integer value.")
            drive_position = int(position_float)
            axis_position = self._latest_axis_position()
            drift_limit = max(0.5, 0.001 * self._current_pulses_per_rev)
            if (
                pending_axis_position is not None
                and abs(axis_position - pending_axis_position) > drift_limit
            ):
                raise ValueError("Axis position changed during the read; keep the shaft still and retry.")
            reading = PositionCalibrationReading(drive_position, axis_position)
            if stage == "baseline":
                self._turns_per_leg = float(self.spin_turns.value())
                self.spin_turns.setEnabled(False)
                self._readings = [reading]
                self._stage_index = 1
                self.lbl_feedback.setText("Baseline captured. Turn the marked shaft by the selected amount.")
            elif stage == "direction_a":
                self._readings.append(reading)
                self._stage_index = 2
                self.lbl_feedback.setText(
                    "Direction A captured. Return the shaft by the same amount in the opposite direction."
                )
            else:
                result_obj = calculate_position_calibration(
                    self._readings[0],
                    self._readings[1],
                    reading,
                    self._turns_per_leg or 0.0,
                )
                self._readings.append(reading)
                self._stage_index = 3
                self._result = result_obj
                self._show_result(self._result)
                self.lbl_feedback.setText(
                    "Candidate values calculated. Review forward/reverse consistency before using them."
                )
        except (TypeError, ValueError) as exc:
            self.lbl_feedback.setText(f"Calibration sample rejected: {exc}")
        self._refresh_stage()
        self._refresh_enabled()

    def _latest_axis_position(self) -> float:
        snapshot = self._latest_snapshot
        if snapshot is None or time.monotonic() - float(getattr(snapshot, "timestamp", 0.0)) > 1.0:
            raise ValueError("Sysmac axis position is unavailable or stale.")
        if bool(getattr(snapshot, "servo_on", False)):
            raise ValueError("Servo torque must remain disabled during manual measurement.")
        if (
            bool(getattr(snapshot, "axis_error", False))
            or bool(getattr(snapshot, "drive_fault", False))
            or bool(getattr(snapshot, "estop_active", False))
        ):
            raise ValueError("Resolve active axis, drive, or E-Stop faults before measuring.")
        value = float(snapshot.actual_pos)
        if not math.isfinite(value):
            raise ValueError("Sysmac axis position is not finite.")
        return value

    def _request_sample(self) -> None:
        if self._pending_stage is not None or self._stage_index >= len(self._SAMPLE_STAGES):
            return
        if self._on_read_sdo is None:
            self.lbl_feedback.setText("Live drive-position reading is not available.")
            return
        try:
            axis_position = self._latest_axis_position()
        except (AttributeError, TypeError, ValueError) as exc:
            self.lbl_feedback.setText(str(exc))
            self._refresh_enabled()
            return
        stage = self._SAMPLE_STAGES[self._stage_index]
        self._pending_stage = stage
        self._pending_axis_position = axis_position
        self._request_key = f"{self._SAMPLE_KEY}_{uuid4().hex}"
        self.lbl_feedback.setText("Reading CoE 0x6064; keep the shaft still until the sample completes.")
        self._refresh_enabled()
        self._on_read_sdo(
            self._node_adr,
            [{"key": self._request_key, "index": 0x6064, "subindex": 0, "verify": True}],
        )
        self._sample_timeout.start()

    def _on_sample_timeout(self) -> None:
        if self._pending_stage is None:
            return
        self._pending_stage = None
        self._pending_axis_position = None
        self.lbl_feedback.setText(
            "Drive-position read timed out. Check the PLC CoE SDO mailbox and retry this sample."
        )
        self._refresh_enabled()

    def _refresh_enabled(self) -> None:
        safe_checks = (
            self.chk_servo_disabled.isChecked()
            and self.chk_brake_released.isChecked()
            and self.chk_load_secured.isChecked()
        )
        snapshot_ok = (
            self._latest_snapshot is not None
            and time.monotonic() - float(getattr(self._latest_snapshot, "timestamp", 0.0)) <= 1.0
            and not bool(getattr(self._latest_snapshot, "servo_on", False))
        )
        self.btn_capture.setEnabled(
            self._online
            and not self._simulation
            and self._on_read_sdo is not None
            and safe_checks
            and snapshot_ok
            and self._pending_stage is None
            and self._stage_index < len(self._SAMPLE_STAGES)
        )
        self.spin_turns.setEnabled(not self._readings and self._pending_stage is None)

    def _refresh_stage(self) -> None:
        prompts = (
            "Step 1 of 3: Align the shaft mark with the starting reference and capture the baseline.",
            f"Step 2 of 3: Rotate the shaft by {self._turns_per_leg or self.spin_turns.value():g} turn(s) in one direction, then capture.",
            "Step 3 of 3: Return by the same amount in the opposite direction, then capture.",
        )
        if self._stage_index < len(prompts):
            self.lbl_stage.setText(prompts[self._stage_index])
        elif self._result is not None:
            self.lbl_stage.setText("Measurement complete. Results are candidates pending operator review.")
        else:
            self.lbl_stage.setText("Measurement could not be completed; start over and repeat the samples.")

    def _show_result(self, result: PositionCalibrationResult) -> None:
        drive_direction = "increases" if result.drive_direction > 0 else "decreases"
        axis_direction = "increases" if result.axis_direction > 0 else "decreases"
        self.txt_result.setPlainText(
            "Measured results (not written to the PLC or drive)\n\n"
            "Drive source: CoE 0x6064 Position Actual Value, in drive command units.\n"
            f"Direction A: {result.drive_forward_units_per_rev:,.3f} command units/rev; "
            f"return: {result.drive_reverse_units_per_rev:,.3f}; "
            f"difference: {result.drive_consistency_pct:.2f}%.\n"
            f"Measured drive command units per motor revolution: {result.drive_units_per_rev:,.3f}\n"
            f"Direction A {drive_direction} the drive position value.\n\n"
            "Sysmac source: MC_Axis.Act.Pos in the units currently configured for this Sysmac axis.\n"
            f"Direction A: {result.axis_forward_units_per_rev:,.6f} axis units/rev; "
            f"return: {result.axis_reverse_units_per_rev:,.6f}; "
            f"difference: {result.axis_consistency_pct:.2f}%.\n"
            f"SoftHMI Motor pls/rev candidate: {result.axis_units_per_rev:,.6f} "
            "current Sysmac axis units per motor revolution (only directly applicable when SoftHMI "
            "native axis values use these same units).\n"
            f"Direction A {axis_direction} the Sysmac axis position.\n\n"
            f"Current SoftHMI Motor pls/rev setting: {self._current_pulses_per_rev:,.6f}.\n"
            "Use the drive-unit result only in a Sysmac conversion field that expects those drive command "
            "units. Confirm the axis and HMI native units and any mechanical ratio before entering either "
            "candidate. Review directional differences; results are not a pass/fail hardware certification."
        )
        self.btn_copy.setEnabled(True)

    def _copy_results(self) -> None:
        if self._result is not None:
            QApplication.clipboard().setText(self.txt_result.toPlainText())

    def closeEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        self._sample_timeout.stop()
        self._pending_stage = None
        self._pending_axis_position = None
        super().closeEvent(event)

    def reject(self) -> None:
        self._sample_timeout.stop()
        self._pending_stage = None
        self._pending_axis_position = None
        super().reject()

    def _reset(self, message: str = "Measurement reset. Align the shaft and capture a new baseline.") -> None:
        self._stage_index = 0
        self._sample_timeout.stop()
        self._pending_stage = None
        self._pending_axis_position = None
        self._turns_per_leg = None
        self._readings.clear()
        self._result = None
        self.spin_turns.setEnabled(True)
        self.btn_copy.setEnabled(False)
        self.txt_result.clear()
        self.lbl_feedback.setText(message)
        self._refresh_stage()
        self._refresh_enabled()
