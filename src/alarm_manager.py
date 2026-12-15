"""Persistent alarm history manager with CSV/JSON export and acknowledge tracking."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

CRITICAL_LEVELS = ("FAULT", "ALARM")


@dataclass
class AlarmRecord:
    """Single alarm or event entry in the SoftHMI alarm history."""

    id: int
    timestamp: str
    timestamp_iso: str
    level: str
    source: str
    message: str
    requires_ack: bool
    acknowledged: bool
    acked_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "timestamp": self.timestamp,
            "timestamp_iso": self.timestamp_iso,
            "level": self.level,
            "source": self.source,
            "message": self.message,
            "requires_ack": self.requires_ack,
            "acknowledged": self.acknowledged,
            "acked_at": self.acked_at,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> AlarmRecord:
        level = str(raw.get("level", "INFO")).upper()
        req_ack = bool(raw.get("requires_ack", level in CRITICAL_LEVELS))
        acked = bool(raw.get("acknowledged", not req_ack))
        return cls(
            id=int(raw.get("id", 0)),
            timestamp=str(raw.get("timestamp", "")),
            timestamp_iso=str(raw.get("timestamp_iso", "")),
            level=level,
            source=str(raw.get("source", "")),
            message=str(raw.get("message", "")),
            requires_ack=req_ack,
            acknowledged=acked,
            acked_at=str(raw.get("acked_at", "")),
        )


class AlarmHistoryManager:
    """Manages newest-first alarm records, JSON persistence, acks, and export."""

    def __init__(
        self,
        file_path: Path | None = None,
        max_rows: int = 200,
        persist: bool = True,
    ) -> None:
        self.file_path = Path(file_path) if file_path is not None else None
        self.max_rows = max(1, int(max_rows))
        self.persist = bool(persist)
        self.records: list[AlarmRecord] = []
        self._next_id = 1

    def load(self) -> list[AlarmRecord]:
        """Load persisted alarm records from disk (newest-first)."""
        self.records.clear()
        self._next_id = 1
        if self.file_path is None or not self.file_path.exists():
            return self.records
        try:
            data = json.loads(self.file_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return self.records

        raw_list = data.get("alarms", []) if isinstance(data, dict) else data
        if not isinstance(raw_list, list):
            return self.records

        loaded: list[AlarmRecord] = []
        max_id = 0
        for item in raw_list[: self.max_rows]:
            if isinstance(item, dict):
                rec = AlarmRecord.from_dict(item)
                loaded.append(rec)
                if rec.id > max_id:
                    max_id = rec.id
        self.records = loaded
        self._next_id = max_id + 1
        return self.records

    def save(self) -> None:
        """Persist alarm records atomically when persistence is enabled."""
        if not self.persist or self.file_path is None:
            return
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "alarms": [r.to_dict() for r in self.records],
        }
        tmp = self.file_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.file_path)

    def add(self, level: str, source: str, message: str) -> AlarmRecord:
        """Prepend a new alarm/event record and persist."""
        now = datetime.now()
        lvl = str(level).upper()
        req_ack = lvl in CRITICAL_LEVELS
        rec = AlarmRecord(
            id=self._next_id,
            timestamp=now.strftime("%H:%M:%S"),
            timestamp_iso=now.isoformat(timespec="seconds"),
            level=lvl,
            source=str(source),
            message=str(message),
            requires_ack=req_ack,
            acknowledged=not req_ack,
            acked_at="",
        )
        self._next_id += 1
        self.records.insert(0, rec)
        if len(self.records) > self.max_rows:
            self.records = self.records[: self.max_rows]
        self.save()
        return rec

    def acknowledge(self, record_id: int) -> bool:
        """Mark the record with ``record_id`` acknowledged. Returns True if changed."""
        now_str = datetime.now().strftime("%H:%M:%S")
        for rec in self.records:
            if rec.id == record_id:
                if rec.requires_ack and not rec.acknowledged:
                    rec.acknowledged = True
                    rec.acked_at = now_str
                    self.save()
                    return True
                return False
        return False

    def acknowledge_all(self) -> int:
        """Acknowledge all unacknowledged critical records. Returns count updated."""
        now_str = datetime.now().strftime("%H:%M:%S")
        count = 0
        for rec in self.records:
            if rec.requires_ack and not rec.acknowledged:
                rec.acknowledged = True
                rec.acked_at = now_str
                count += 1
        if count > 0:
            self.save()
        return count

    def unacked_count(self) -> int:
        """Return number of critical records not yet acknowledged."""
        return sum(1 for r in self.records if r.requires_ack and not r.acknowledged)

    def clear(self, keep_unacked: bool = False) -> int:
        """Clear records (optionally retaining unacknowledged critical alarms)."""
        before = len(self.records)
        if keep_unacked:
            self.records = [r for r in self.records if r.requires_ack and not r.acknowledged]
        else:
            self.records.clear()
        removed = before - len(self.records)
        if removed > 0 or not keep_unacked:
            self.save()
        return removed

    def export_csv(self, target_path: Path) -> Path:
        """Export alarm records to a UTF-8 CSV file."""
        target_path = Path(target_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        with target_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                ["ID", "TimestampISO", "Level", "Source", "Message", "RequiresAck", "Acknowledged", "AckedAt"]
            )
            for rec in self.records:
                writer.writerow([
                    rec.id,
                    rec.timestamp_iso,
                    rec.level,
                    rec.source,
                    rec.message,
                    rec.requires_ack,
                    rec.acknowledged,
                    rec.acked_at,
                ])
        return target_path

    def export_json(self, target_path: Path) -> Path:
        """Export alarm records to a formatted UTF-8 JSON file."""
        target_path = Path(target_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "count": len(self.records),
            "unacked_count": self.unacked_count(),
            "alarms": [r.to_dict() for r in self.records],
        }
        target_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return target_path
