"""Classroom Lab Exercises & Auto-Grader dialog for SoftHMI."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app_paths import writable_app_dir
from i18n import get_language, t
from lab_exercises import LAB_EXERCISES, LabSessionTracker, export_lab_submission


class LabExercisesDialog(QDialog):
    """Non-modal classroom lab tracker with live objective grading and export."""

    def __init__(
        self,
        tracker: LabSessionTracker,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.labs.title"))
        self.resize(740, 480)
        self._tracker = tracker

        root = QVBoxLayout(self)
        root.setSpacing(8)

        top = QHBoxLayout()
        top.addWidget(QLabel("Lab:"))
        self.cbo_lab = QComboBox()
        for lab in LAB_EXERCISES:
            self.cbo_lab.addItem(lab.title(get_language()), lab.lab_id)
        idx = self.cbo_lab.findData(self._tracker.active_lab_id)
        if idx >= 0:
            self.cbo_lab.setCurrentIndex(idx)
        self.cbo_lab.currentIndexChanged.connect(self._on_lab_changed)
        top.addWidget(self.cbo_lab, 1)

        top.addWidget(QLabel("Student:"))
        self.line_student_name = QLineEdit()
        self.line_student_name.setPlaceholderText("Student name")
        self.line_student_name.setMaximumWidth(200)
        top.addWidget(self.line_student_name)
        root.addLayout(top)

        self.lbl_lab_summary = QLabel("")
        self.lbl_lab_summary.setWordWrap(True)
        root.addWidget(self.lbl_lab_summary)

        prog_row = QHBoxLayout()
        self.progress_score = QProgressBar()
        self.progress_score.setRange(0, 100)
        self.lbl_score = QLabel("0%")
        prog_row.addWidget(self.progress_score, 1)
        prog_row.addWidget(self.lbl_score)
        root.addLayout(prog_row)

        self.tbl_objectives = QTableWidget(0, 2)
        self.tbl_objectives.setHorizontalHeaderLabels(["Objective", "Status"])
        self.tbl_objectives.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_objectives.verticalHeader().setVisible(False)
        hdr = self.tbl_objectives.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.tbl_objectives, 1)

        bottom = QHBoxLayout()
        self.btn_reset_lab = QPushButton("Reset Lab Progress")
        self.btn_reset_lab.clicked.connect(self._on_reset_clicked)
        self.btn_export_submission = QPushButton("Export Submission...")
        self.btn_export_submission.setObjectName("btn_export_submission")
        self.btn_export_submission.clicked.connect(self._on_export_clicked)
        bottom.addWidget(self.btn_reset_lab)
        bottom.addWidget(self.btn_export_submission)
        bottom.addStretch(1)
        self.btn_close = QPushButton(t("dlg.common.close"))
        self.btn_close.clicked.connect(self.close)
        bottom.addWidget(self.btn_close)
        root.addLayout(bottom)

        self.refresh_ui()

    @Slot()
    def _on_lab_changed(self) -> None:
        lab_id = str(self.cbo_lab.currentData() or LAB_EXERCISES[0].lab_id)
        self._tracker.select_lab(lab_id)
        self.refresh_ui()

    @Slot()
    def _on_reset_clicked(self) -> None:
        self._tracker.reset()
        self.refresh_ui()

    def refresh_ui(self) -> None:
        lang = get_language()
        self.setWindowTitle(t("dlg.labs.title", lang=lang))
        lab = self._tracker.active_lab()
        self.lbl_lab_summary.setText(lab.summary(lang))
        score = self._tracker.score_pct(lab.lab_id)
        self.progress_score.setValue(int(round(score)))
        self.lbl_score.setText(f"{score:.0f}%")

        self.tbl_objectives.setRowCount(len(lab.objectives))
        for r, obj in enumerate(lab.objectives):
            passed = obj.obj_id in self._tracker.completed_objectives
            c0 = QTableWidgetItem(obj.title(lang))
            c1 = QTableWidgetItem("PASS" if passed else "PENDING")
            c1.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            c1.setForeground(QColor("#34d399") if passed else QColor("#94a3b8"))
            self.tbl_objectives.setItem(r, 0, c0)
            self.tbl_objectives.setItem(r, 1, c1)

    @Slot()
    def _on_export_clicked(self) -> None:
        logs_dir = writable_app_dir() / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        path_str, sel = QFileDialog.getSaveFileName(
            self,
            "Export Lab Submission",
            str(logs_dir / f"{self._tracker.active_lab_id}_submission.md"),
            "Markdown (*.md);;HTML (*.html)",
        )
        if not path_str:
            return
        target = Path(path_str)
        if "HTML" in sel and target.suffix.lower() not in (".html", ".htm"):
            target = target.with_suffix(".html")
        out = export_lab_submission(
            self._tracker,
            self.line_student_name.text(),
            target,
            lang=get_language(),
        )
        QMessageBox.information(self, "Lab Submission Exported", f"Saved graded lab submission to:\n{out}")
