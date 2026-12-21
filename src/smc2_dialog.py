"""Dialog for Sysmac Studio (.smc2) project auto-import (and DriveParamsDialog re-export)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app_paths import writable_app_dir
from drive_params_dialog import DriveParamsDialog, _values_match  # noqa: F401
from g5_catalog import validate_motor_drive_pairing
from i18n import t
from smc2_reader import Smc2ReadError, Smc2Summary, read_smc2


class Smc2ImportDialog(QDialog):
    """Preview and apply settings extracted from a Sysmac Studio ``.smc2`` file."""

    def __init__(
        self,
        summary: Smc2Summary | None,
        on_apply: Callable[[Smc2Summary, dict[str, bool]], None],
        on_open_drive_params: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.smc2.title"))
        self.resize(680, 520)
        self._summary = summary
        self._on_apply = on_apply
        self._on_open_drive_params = on_open_drive_params

        root = QVBoxLayout(self)

        top_bar = QHBoxLayout()
        self.lbl_path = QLabel("No .smc2 file loaded.")
        self.lbl_path.setWordWrap(True)
        self.btn_browse = QPushButton(t("dlg.smc2.browse"))
        self.btn_browse.clicked.connect(self._on_browse_clicked)
        top_bar.addWidget(self.lbl_path, 1)
        top_bar.addWidget(self.btn_browse)
        root.addLayout(top_bar)

        self.txt_summary = QTextEdit()
        self.txt_summary.setReadOnly(True)
        self.txt_summary.setMinimumHeight(210)
        root.addWidget(self.txt_summary)

        self.lbl_profile_status = QLabel("")
        self.lbl_profile_status.setWordWrap(True)
        root.addWidget(self.lbl_profile_status)

        motor_row = QHBoxLayout()
        motor_row.addWidget(QLabel(t("dlg.smc2.motor_model")))
        self.cbo_motor_model = QComboBox()
        self.cbo_motor_model.setEditable(True)
        self.cbo_motor_model.addItems(
            [
                "R88M-K20030H-BS2",
                "R88M-K20030T-BS2",
                "R88M-K10030H",
                "R88M-K40030H",
                "R88M-K75030H",
            ]
        )
        self.cbo_motor_model.setCurrentText("R88M-K20030H-BS2")
        self.cbo_motor_model.currentTextChanged.connect(self._refresh_pairing_status)
        motor_row.addWidget(self.cbo_motor_model)
        self.lbl_pairing_status = QLabel("")
        self.lbl_pairing_status.setWordWrap(True)
        motor_row.addWidget(self.lbl_pairing_status, 1)
        root.addLayout(motor_row)

        self.chk_apply_ip = QCheckBox("Apply PLC IP address (when disconnected)")
        self.chk_apply_profile = QCheckBox("Apply recommended Tag Profile (when disconnected)")
        self.chk_apply_scaling = QCheckBox("Apply Axis unit scaling (pls/rev, pls/unit, display unit)")
        self.chk_apply_hw_labels = QCheckBox("Update Hardware Topology mimic labels (PLC / G5 Drive)")
        self.chk_apply_drive_params = QCheckBox("Load saved G5 Servo Drive parameters (Pn*)")
        self.chk_apply_soft_limits = QCheckBox("Apply Axis software travel limits to Travel Bar")
        self.chk_apply_axes = QCheckBox("Import all detected Axes into Multi-Axis selector")

        for chk in (
            self.chk_apply_ip,
            self.chk_apply_profile,
            self.chk_apply_scaling,
            self.chk_apply_hw_labels,
            self.chk_apply_drive_params,
            self.chk_apply_axes,
        ):
            chk.setChecked(True)
            root.addWidget(chk)
        root.addWidget(self.chk_apply_soft_limits)

        btn_row = QHBoxLayout()
        self.btn_apply = QPushButton(t("dlg.smc2.apply"))
        self.btn_apply.clicked.connect(self._on_apply_clicked)
        self.btn_drive_params = QPushButton(t("dlg.smc2.open_params"))
        self.btn_drive_params.clicked.connect(self._on_drive_params_clicked)
        self.btn_pretransfer_audit = QPushButton(t("dlg.smc2.audit"))
        self.btn_pretransfer_audit.setObjectName("btn_pretransfer_audit")
        self.btn_pretransfer_audit.clicked.connect(self._on_pretransfer_audit_clicked)
        self.btn_close = QPushButton(t("dlg.common.close"))
        self.btn_close.clicked.connect(self.close)
        btn_row.addWidget(self.btn_apply)
        btn_row.addWidget(self.btn_drive_params)
        btn_row.addWidget(self.btn_pretransfer_audit)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_close)
        root.addLayout(btn_row)

        self.set_summary(summary)

    @Slot()
    def _refresh_pairing_status(self) -> None:
        if not hasattr(self, "lbl_pairing_status"):
            return
        if self._summary is None or not self._summary.drives:
            self.lbl_pairing_status.setText("Pairing check: load an .smc2 with a G5 drive.")
            self.lbl_pairing_status.setStyleSheet("color: #94a3b8;")
            return
        drv_model = self._summary.drives[0].model
        motor_model = self.cbo_motor_model.currentText().strip()
        ok, msg = validate_motor_drive_pairing(drv_model, motor_model)
        self.lbl_pairing_status.setText(f"Pairing OK: {msg}" if ok else f"Pairing Warning: {msg}")
        self.lbl_pairing_status.setStyleSheet(
            "color: #34d399; font-weight: 600;" if ok else "color: #fbbf24; font-weight: 600;"
        )

    def set_summary(self, summary: Smc2Summary | None) -> None:
        self._summary = summary
        has_sum = summary is not None
        self.btn_apply.setEnabled(has_sum)
        self.btn_drive_params.setEnabled(has_sum and bool(summary.drives))
        self.btn_pretransfer_audit.setEnabled(has_sum and summary.path.is_file())
        if summary is None:
            self.lbl_path.setText("No .smc2 file loaded. Click 'Load .smc2...' to inspect a Sysmac project.")
            self.txt_summary.clear()
            self.lbl_profile_status.clear()
            self.chk_apply_soft_limits.setChecked(False)
            return

        self.lbl_path.setText(str(summary.path))
        c = summary.controller
        lines = [
            f"Project:    {c.project_name or summary.path.stem}",
            f"Controller: {c.model} (fw {c.version or '?'})  |  IP: {c.ip_address} / {c.subnet_mask}",
            f"Variables:  {summary.global_var_count} globals ({len(summary.published_global_names)} published), "
            f"{len(summary.local_var_names)} POU-local",
        ]
        if summary.drives:
            for idx, d in enumerate(summary.drives):
                prefix = f"Servo Drive {idx + 1}" if len(summary.drives) > 1 else "Servo Drive"
                lines.append(
                    f"{prefix}: {d.model} (fw {d.firmware or '?'}, device {d.device_name}, "
                    f"EtherCAT Node {d.node_address}) — {len(d.parameters)} saved Pn* params"
                )
        else:
            lines.append("Servo Drive: None detected in .smc2")

        if summary.axes:
            any_soft_lim = False
            for ax in summary.axes:
                lim_txt = (
                    f"Enabled ({ax.soft_limit_neg:,.0f} .. +{ax.soft_limit_pos:,.0f})"
                    if ax.soft_limit_enabled
                    else "Disabled (Invalid)"
                )
                if ax.soft_limit_enabled:
                    any_soft_lim = True
                lines.append(
                    f"Axis ({ax.axis_name}, Node {ax.ecat_node}): {ax.pulses_per_rev:,.0f} pls/rev, "
                    f"{ax.pulses_per_unit:g} pls/{ax.unit_label} (unit={ax.unit_label}), "
                    f"Homing={ax.homing_mode or 'Default'}, Soft Limits={lim_txt}"
                )
            self.chk_apply_soft_limits.setChecked(any_soft_lim)
        else:
            lines.append("Axis: None detected in .smc2")
            self.chk_apply_soft_limits.setChecked(False)

        self.txt_summary.setPlainText("\n".join(lines))
        self._refresh_pairing_status()

        pm = summary.profile_matches.get(summary.recommended_profile)
        if pm is not None:
            if pm.published_matched == pm.total:
                self.lbl_profile_status.setStyleSheet("color: #34d399; font-weight: 600;")
                self.lbl_profile_status.setText(
                    f"Recommended Profile '{pm.profile_name}': {pm.published_matched}/{pm.total} "
                    "published globals ready for CIP."
                )
            else:
                self.lbl_profile_status.setStyleSheet("color: #fbbf24; font-weight: 600;")
                self.lbl_profile_status.setText(
                    f"Recommended Profile '{pm.profile_name}': {pm.published_matched}/{pm.total} published, "
                    f"{len(pm.local_only)} POU-local only, {len(pm.missing)} missing. "
                    "Run tools/smc2_tool.py sync to publish globals."
                )

    @Slot()
    def _on_browse_clicked(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "Open Sysmac Studio Project",
            str(writable_app_dir()),
            "Sysmac Studio Project (*.smc2)",
        )
        if not path_str:
            return
        try:
            summary = read_smc2(Path(path_str))
        except Smc2ReadError as exc:
            QMessageBox.warning(self, "Read .smc2 Failed", str(exc))
            return
        self.set_summary(summary)

    def apply_options(self) -> dict[str, bool]:
        return {
            "apply_ip": self.chk_apply_ip.isChecked(),
            "apply_profile": self.chk_apply_profile.isChecked(),
            "apply_scaling": self.chk_apply_scaling.isChecked(),
            "apply_hw_labels": self.chk_apply_hw_labels.isChecked(),
            "apply_drive_params": self.chk_apply_drive_params.isChecked(),
            "apply_soft_limits": self.chk_apply_soft_limits.isChecked(),
            "apply_axes": self.chk_apply_axes.isChecked(),
        }

    @Slot()
    def _on_apply_clicked(self) -> None:
        if self._summary is None:
            return
        self._on_apply(self._summary, self.apply_options())
        self.accept()

    @Slot()
    def _on_drive_params_clicked(self) -> None:
        if self._summary is not None:
            self._on_apply(self._summary, self.apply_options())
        if self._on_open_drive_params is not None:
            self._on_open_drive_params()

    @Slot()
    def _on_pretransfer_audit_clicked(self) -> None:
        if self._summary is None or not self._summary.path.is_file():
            return
        from tools.smc2_tool import audit_project

        rows = audit_project(self._summary.path, motor_model=self.cbo_motor_model.currentText().strip() or "R88M-K20030H-BS2")
        lines = [f"[{r['status']}] {r['check']}: {r['detail']}" for r in rows]
        self.txt_summary.append("\n--- Pre-Transfer Safety Audit ---\n" + "\n".join(lines))
