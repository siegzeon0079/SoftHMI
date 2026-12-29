"""PLC communication worker for Omron NJ301-1100.

Supports two EtherNet/IP CIP tag profiles:
1. ``Test Ladder (Section0)`` — matches the user's Sysmac Studio v1.30
   Section0 test ladder variable names (``mc_en``, ``startpg``, ``Lock1``,
   ``pwr_Status``, ``Pwr_Bsy``, ``Hm_D``, ``mv_D``, etc.) plus HMI extension tags.
2. ``Standard (HMI_*)`` — structured ``HMI_Cmd_*`` / ``HMI_Param_*`` /
   ``HMI_Act_*`` / ``HMI_Sts_*`` naming.
"""

from __future__ import annotations

import itertools
import logging
import math
import queue
import threading
import time
from typing import Any

from PySide6.QtCore import QThread, Signal

from axis_manager import default_axis_config, resolve_axis_optional_tag, resolve_axis_tags
from error_codes import format_fault_banner
from g5_decoders import decode_g5_digital_inputs
from i18n import t
from motion_simulator import (
    STANDARD_SIMULATION_MODEL,
    THREE_SERVO_SEQUENCE_SIMULATION_MODEL,
    MotionSimulator,  # noqa: F401
    MultiAxisSimulator,
    ThreeServoSequenceSimulator,
)  # noqa: F401
from plc_transport import (
    DEFAULT_BACKEND,
    AphytCipTransport,
    PlcTransport,
    TagNotFoundError,
    TransportError,
    create_transport,
)
from sdo_mailbox import SdoMailboxMixin
from tag_profiles import (  # noqa: F401
    CIA402_MODE_TAG,
    CORE_READ_KEYS,
    CRITICAL_OPTIONAL_READ_KEYS,
    DEFAULT_TAG_PROFILE,
    ESTOP_STATUS_TAG,
    FAST_OPTIONAL_READ_KEYS,
    FOLLOW_ERR_TAG,
    G5_WARNING_TAG,
    MAX_HEARTBEAT_FAILS,
    MAX_RESET_RETRIES,
    MOMENTARY_CMD_KEYS,
    OPTIONAL_READ_KEYS,
    SAFETY_CRITICAL_READ_KEYS,
    SDO_MAILBOX_TAGS,
    SDO_STR_DATA_TAG,
    SDO_WRITE_MAILBOX_TAGS,
    SLOW_DIAG_READ_KEYS,
    SLOW_TAGS_PER_TICK,
    STAGGERED_STATUS_READ_KEYS,
    TAG_PROFILES,
    TAGS,
    TOGGLE_VERIFY_KEYS,
    TORQUE_LIMIT_TAG,
    VERIFIED_PARAM_KEYS,
    TelemetrySnapshot,
    _cip_to_int,
    _infer_iec_type,
    _param_values_match,
)
from unit_scaler import DEFAULT_PULSES_PER_REV, MAX_MOTOR_RPM

log = logging.getLogger("softhmi.plc")
cmd_log = logging.getLogger("softhmi.cmd")


class PlcWorker(SdoMailboxMixin, QThread):
    """Background QThread polling Omron NJ301 tags every 100 ms."""

    telemetry_updated = Signal(object)
    connection_changed = Signal(str, str)
    log_message = Signal(str)
    sdo_read_completed = Signal(dict)
    sdo_write_result = Signal(dict)
    param_write_mismatch = Signal(str, object, object)
    symbols_discovered = Signal(list)
    drive_scan_progress = Signal(int, int, int)
    drive_scan_finished = Signal(list)
    drive_io_updated = Signal(dict)
    diag_history_loaded = Signal(dict)
    touch_probe_updated = Signal(dict)

    POLL_INTERVAL_S = 0.10
    RECONNECT_INITIAL_S = 1.0
    RECONNECT_MAX_S = 10.0
    SHUTDOWN_STOP_HOLD_S = 0.30
    LIVE_CONNECT_TIMEOUT_S = 3.0
    LIVE_REPLY_TIMEOUT_S = 3.0

    _PRIORITY_SAFETY = 0
    _PRIORITY_NORMAL = 1
    _MOTION_FLUSH_COMMANDS = frozenset({"__EXEC_MOVE__", "__EXEC_MOVE_AXIS__", "__START_JOG__"})
    _MOTION_START_KEYS = frozenset({"cmd_jog_fwd", "cmd_jog_rev", "cmd_move_rel", "cmd_move_abs", "cmd_home"})

    def __init__(
        self,
        ip_address: str,
        sim_mode: bool = True,
        tag_profile: str = DEFAULT_TAG_PROFILE,
        extra_read_tags: list[str] | None = None,
        axes: list[dict[str, Any]] | None = None,
        active_axis_id: str = "MC_Axis000",
        connection_backend: str = DEFAULT_BACKEND,
        parent: Any = None,
        simulation_model: str = STANDARD_SIMULATION_MODEL,
    ) -> None:
        super().__init__(parent)
        self.ip_address = ip_address.strip()
        self.sim_mode = sim_mode
        self.connection_backend = str(connection_backend or DEFAULT_BACKEND).strip().lower()
        self.tag_profile = tag_profile if tag_profile in TAG_PROFILES else DEFAULT_TAG_PROFILE
        if simulation_model not in (
            STANDARD_SIMULATION_MODEL,
            THREE_SERVO_SEQUENCE_SIMULATION_MODEL,
        ):
            raise ValueError(f"Unknown simulation model: {simulation_model!r}")
        self.simulation_model = simulation_model
        self._base_tags = TAG_PROFILES[self.tag_profile]
        self._axis_tags: dict[str, dict[str, str]] = self._build_axis_tag_maps(axes)
        self._axis_meta: dict[str, dict[str, Any]] = self._build_axis_meta(axes)
        self._active_axis_id: str = (
            active_axis_id if active_axis_id in self._axis_tags else next(iter(self._axis_tags))
        )
        self._requested_axis_id: str = self._active_axis_id
        self.tags = self._axis_tags[self._active_axis_id]
        self._running = True
        self._sim_lock = threading.RLock()
        self._write_queue_lock = threading.Lock()
        self._write_seq = itertools.count()
        self._write_queue: queue.PriorityQueue[tuple[int, int, str, Any]] = queue.PriorityQueue()
        self._scheduled_resets: list[tuple[float, str, Any, int]] = []
        if sim_mode:
            simulator_type = (
                ThreeServoSequenceSimulator
                if simulation_model == THREE_SERVO_SEQUENCE_SIMULATION_MODEL
                else MultiAxisSimulator
            )
            self._simulator = simulator_type(
                self._axis_tags,
                self._active_axis_id,
                axis_meta=self._axis_meta,
            )
            config_error = getattr(self._simulator, "configuration_error", "")
            if config_error:
                raise ValueError(config_error)
        else:
            self._simulator = None
        self._transport: PlcTransport | None = None
        self._canonical_tags: dict[str, str] = {}
        self._missing_optional_tags: set[str] = set()
        self._extra_read_tags: list[str] = list(dict.fromkeys(t for t in (extra_read_tags or []) if t))
        self._heartbeat = 0
        self._heartbeat_enabled = True
        self._sdo_queue: list[tuple[int, dict[str, Any]]] = []
        self._sdo_active: dict[str, Any] | None = None
        self._sdo_write_queue: list[tuple[int, dict[str, Any]]] = []
        self._sdo_write_active: dict[str, Any] | None = None
        self._last_servo_on: bool = False
        self._drive_scan: dict[str, Any] | None = None
        self._diag_req_queue: list[tuple[str, int]] = []
        self._diag_req_active: dict[str, Any] | None = None
        self._verified_param_tags: set[str] = set()
        self._toggle_verify_tags: set[str] = set()
        self._max_vel_by_tag: dict[str, float] = {}
        self._live_poll_count: int = 0
        self._stagger_cursor: int = 0
        self._cached_slow_tags: dict[str, Any] = {}
        self._last_logged_state: dict[str, Any] = {}
        self._poll_ms_total: float = 0.0
        self._poll_samples: int = 0
        self._last_slow_poll_warn: float = 0.0
        self._max_vel_pls_s: float = self._compute_active_max_vel()
        self._rebuild_axis_safety_maps()
        self._heartbeat_fail_count: int = 0
        self._force_reconnect: bool = False
        self._pending_servo_off_all: bool = False
        self._pending_stop_all: bool = False
        self._pending_stop_axes: set[str] = set()
        self._inactive_axes_live_raw: dict[str, dict[str, Any]] = {}
        self._inactive_axis_cursor: int = 0
        self._live_sdo_status_by_node: dict[int, dict[str, Any]] = {}

    @property
    def _eip(self) -> Any:
        """Backwards-compatible accessor for the underlying CIP client or transport."""
        if isinstance(self._transport, AphytCipTransport):
            return self._transport._eip
        return self._transport

    @_eip.setter
    def _eip(self, value: Any) -> None:
        if value is None:
            self._transport = None
        elif isinstance(value, PlcTransport):
            self._transport = value
        else:
            self._transport = AphytCipTransport.from_client(value)

    def _compute_active_max_vel(self) -> float:
        meta = self._axis_meta.get(self._active_axis_id, {})
        ppr = max(1.0, float(meta.get("pulses_per_rev", DEFAULT_PULSES_PER_REV) or DEFAULT_PULSES_PER_REV))
        return (MAX_MOTOR_RPM / 60.0) * ppr

    @staticmethod
    def _sto_from_digital_inputs(din: Any) -> bool:
        """Return True when decoded ``60FDh`` shows CN8 SF1/SF2 open; unknown input is not a trip."""
        if din is None or isinstance(din, str):
            return False
        try:
            return decode_g5_digital_inputs(_cip_to_int(din)).sto_active
        except (TypeError, ValueError):
            return False

    def _extra_tag_published(self, tag: str) -> bool:
        """Check an extra read tag's base symbol against discovered PLC variables (when known)."""
        if not self._canonical_tags:
            return True
        base = tag.split(".", 1)[0].split("[", 1)[0].lower()
        return base in self._canonical_tags

    def _rebuild_axis_safety_maps(self) -> None:
        """Rebuild per-axis velocity limits and verified/toggle tag sets across all axes."""
        self._max_vel_pls_s = self._compute_active_max_vel()
        max_vel_by_tag: dict[str, float] = {}
        verified_params: set[str] = set()
        toggle_verify: set[str] = set()
        for aid, tmap in self._axis_tags.items():
            meta = self._axis_meta.get(aid, {})
            ppr = max(1.0, float(meta.get("pulses_per_rev", DEFAULT_PULSES_PER_REV) or DEFAULT_PULSES_PER_REV))
            vel_tag = tmap.get("param_target_vel")
            if vel_tag:
                max_vel_by_tag[vel_tag] = (MAX_MOTOR_RPM / 60.0) * ppr
            for k in VERIFIED_PARAM_KEYS:
                if k in tmap:
                    verified_params.add(tmap[k])
            for k in TOGGLE_VERIFY_KEYS:
                if k in tmap:
                    toggle_verify.add(tmap[k].lower())
        self._max_vel_by_tag = max_vel_by_tag
        self._verified_param_tags = verified_params
        self._toggle_verify_tags = toggle_verify

    def _build_axis_meta(self, axes: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
        if not axes:
            ax0 = default_axis_config(0)
            return {
                ax0.axis_id: {
                    "ecat_node": ax0.ecat_node,
                    "drive_model": ax0.drive_model,
                    "pulses_per_rev": ax0.pulses_per_rev,
                    "tag_prefix": ax0.tag_prefix,
                }
            }
        meta: dict[str, dict[str, Any]] = {}
        for idx, ax in enumerate(axes):
            if not isinstance(ax, dict):
                continue
            aid = str(ax.get("axis_id", "")).strip() or f"MC_Axis{idx:03d}"
            meta[aid] = {
                "ecat_node": int(ax.get("ecat_node", idx + 1) or (idx + 1)),
                "drive_model": str(ax.get("drive_model", "R88D-KN02H-ECT") or "R88D-KN02H-ECT"),
                "pulses_per_rev": max(1.0, float(ax.get("pulses_per_rev", DEFAULT_PULSES_PER_REV) or DEFAULT_PULSES_PER_REV)),
                "tag_prefix": str(ax.get("tag_prefix", "")),
            }
        if not meta:
            ax0 = default_axis_config(0)
            meta[ax0.axis_id] = {
                "ecat_node": ax0.ecat_node,
                "drive_model": ax0.drive_model,
                "pulses_per_rev": ax0.pulses_per_rev,
                "tag_prefix": ax0.tag_prefix,
            }
        return meta

    def _build_axis_tag_maps(self, axes: list[dict[str, Any]] | None) -> dict[str, dict[str, str]]:
        if not axes:
            ax0 = default_axis_config(0)
            return {ax0.axis_id: resolve_axis_tags(self._base_tags, ax0.tag_prefix)}
        maps: dict[str, dict[str, str]] = {}
        for idx, ax in enumerate(axes):
            if not isinstance(ax, dict):
                continue
            aid = str(ax.get("axis_id", "")).strip() or f"MC_Axis{idx:03d}"
            pfx = str(ax.get("tag_prefix", ""))
            maps[aid] = resolve_axis_tags(self._base_tags, pfx)
        if not maps:
            ax0 = default_axis_config(0)
            maps[ax0.axis_id] = resolve_axis_tags(self._base_tags, ax0.tag_prefix)
        return maps

    def _is_stop_tag(self, tag_key_or_name: str, axis_id: str | None = None) -> bool:
        """Return True if ``tag_key_or_name`` resolves to an ``MC_Stop`` command tag."""
        if tag_key_or_name == "cmd_stop":
            return True
        if axis_id is not None:
            tmap = self._axis_tags.get(str(axis_id))
            return bool(tmap and tag_key_or_name == tmap.get("cmd_stop"))
        if tag_key_or_name == self.tags.get("cmd_stop"):
            return True
        return any(tag_key_or_name == tmap.get("cmd_stop") for tmap in self._axis_tags.values())

    def _jog_direction_for_tag(self, tag_key_or_name: str, axis_id: str | None = None) -> str | None:
        """Return ``'fwd'`` or ``'rev'`` if ``tag_key_or_name`` is a jog command tag, else ``None``."""
        if tag_key_or_name == "cmd_jog_fwd":
            return "fwd"
        if tag_key_or_name == "cmd_jog_rev":
            return "rev"
        tmap = self._axis_tags.get(str(axis_id)) if axis_id is not None else self.tags
        if tmap:
            if tag_key_or_name == tmap.get("cmd_jog_fwd"):
                return "fwd"
            if tag_key_or_name == tmap.get("cmd_jog_rev"):
                return "rev"
        return None

    def _is_motion_start_tag(self, tag_key_or_name: str, axis_id: str | None = None) -> bool:
        """Return True if ``tag_key_or_name`` is a logical motion-start key or its resolved PLC tag."""
        if tag_key_or_name in self._MOTION_START_KEYS:
            return True
        tmap = self._axis_tags.get(str(axis_id)) if axis_id is not None else self.tags
        if not tmap and axis_id == self._active_axis_id:
            tmap = self.tags
        if not tmap:
            return False
        return any(tag_key_or_name == tmap.get(k) for k in self._MOTION_START_KEYS if tmap.get(k))

    def _flush_queued_motion_locked(self, axis_id: str | None = None) -> int:
        """Remove queued motion commands from ``_write_queue`` (caller holds ``_write_queue_lock``)."""
        kept: list[tuple[int, int, str, Any]] = []
        flushed = 0
        while True:
            try:
                item = self._write_queue.get_nowait()
            except queue.Empty:
                break
            _prio, _seq, cmd, payload = item
            drop = False
            if cmd in self._MOTION_FLUSH_COMMANDS:
                if axis_id is None:
                    drop = True
                elif cmd == "__EXEC_MOVE_AXIS__":
                    drop = isinstance(payload, dict) and str(payload.get("axis_id", "")) == axis_id
                elif axis_id == self._active_axis_id:
                    drop = True
            elif cmd == "__WRITE_KEY__" and isinstance(payload, tuple) and len(payload) == 2:
                key_or_raw, val = payload
                if (
                    (axis_id is None or axis_id == self._active_axis_id)
                    and bool(val)
                    and self._is_motion_start_tag(key_or_raw, axis_id=self._active_axis_id)
                ):
                    drop = True
            elif cmd == "__PULSE_KEY__" and isinstance(payload, tuple) and len(payload) == 2:
                key_or_raw, _duration_s = payload
                if (axis_id is None or axis_id == self._active_axis_id) and self._is_motion_start_tag(
                    key_or_raw, axis_id=self._active_axis_id
                ):
                    drop = True
            elif cmd == "__WRITE_AXIS_KEY__" and isinstance(payload, tuple) and len(payload) == 3:
                item_axis_id, key_or_raw, val = payload
                item_aid = str(item_axis_id)
                if (
                    (axis_id is None or item_aid == axis_id)
                    and bool(val)
                    and self._is_motion_start_tag(key_or_raw, axis_id=item_aid)
                ):
                    drop = True
            elif cmd == "__PULSE_AXIS_KEY__" and isinstance(payload, tuple) and len(payload) == 3:
                item_axis_id, key_or_raw, _duration_s = payload
                item_aid = str(item_axis_id)
                if (axis_id is None or item_aid == axis_id) and self._is_motion_start_tag(
                    key_or_raw, axis_id=item_aid
                ):
                    drop = True
            if drop:
                flushed += 1
            else:
                kept.append(item)
        for item in kept:
            self._write_queue.put(item)
        if flushed:
            cmd_log.debug("Flushed %d queued motion command(s) on stop (axis=%s)", flushed, axis_id or "ALL")
        return flushed

    def _flush_queued_jog_locked(self, direction: str, axis_id: str | None = None) -> int:
        """Remove queued jog-start commands for ``direction`` (caller holds ``_write_queue_lock``)."""
        jog_key = "cmd_jog_fwd" if direction == "fwd" else "cmd_jog_rev"
        target_aid = str(axis_id) if axis_id is not None else None
        active_tmap = self._axis_tags.get(self._active_axis_id) or self.tags
        active_jog_tag = active_tmap.get(jog_key)
        target_tmap = self._axis_tags.get(target_aid) if target_aid is not None else None
        target_jog_tag = target_tmap.get(jog_key) if target_tmap else None
        kept: list[tuple[int, int, str, Any]] = []
        flushed = 0
        while True:
            try:
                item = self._write_queue.get_nowait()
            except queue.Empty:
                break
            _prio, _seq, cmd, payload = item
            drop = False
            matches_active = target_aid is None or target_aid == self._active_axis_id
            if cmd == "__START_JOG__" and isinstance(payload, dict) and payload.get("direction") == direction:
                if matches_active:
                    drop = True
            elif cmd == "__WRITE_KEY__" and isinstance(payload, tuple) and len(payload) == 2:
                key_or_raw, val = payload
                if (
                    matches_active
                    and bool(val)
                    and (key_or_raw == jog_key or (active_jog_tag is not None and key_or_raw == active_jog_tag))
                ):
                    drop = True
            elif cmd == "__WRITE_AXIS_KEY__" and isinstance(payload, tuple) and len(payload) == 3:
                item_axis_id, key_or_raw, val = payload
                item_aid = str(item_axis_id)
                if (target_aid is None or item_aid == target_aid) and bool(val):
                    item_tmap = self._axis_tags.get(item_aid)
                    item_jog_tag = (
                        target_jog_tag
                        if target_aid == item_aid
                        else (item_tmap.get(jog_key) if item_tmap else None)
                    )
                    if key_or_raw == jog_key or (item_jog_tag is not None and key_or_raw == item_jog_tag):
                        drop = True
            if drop:
                flushed += 1
            else:
                kept.append(item)
        for item in kept:
            self._write_queue.put(item)
        if flushed:
            cmd_log.debug("Flushed %d queued jog-%s command(s) on jog release", flushed, direction)
        return flushed

    def _put_write(
        self,
        tag_name: str,
        payload: Any,
        *,
        priority: int = _PRIORITY_NORMAL,
        flush_motion: bool = False,
        flush_axis_id: str | None = None,
        flush_jog_dir: str | None = None,
    ) -> None:
        """Thread-safe priority enqueue with monotonic tie-breaker and optional motion flush."""
        with self._write_queue_lock:
            if flush_motion:
                self._flush_queued_motion_locked(axis_id=flush_axis_id)
            if flush_jog_dir is not None:
                self._flush_queued_jog_locked(flush_jog_dir, axis_id=flush_axis_id)
            seq = next(self._write_seq)
            self._write_queue.put((priority, seq, tag_name, payload))

    def _put_write_for_requested_axis(
        self,
        cmd_name: str,
        tag_key_or_name: str,
        payload_tail: Any,
        *,
        priority: int,
        flush_motion: bool = False,
        flush_jog_dir: str | None = None,
    ) -> None:
        """Atomically bind a write/pulse to ``_requested_axis_id``, flush, and enqueue."""
        with self._write_queue_lock:
            target_aid = self._requested_axis_id
            if flush_motion and target_aid in self._axis_tags:
                self._flush_queued_motion_locked(axis_id=target_aid)
            if flush_jog_dir is not None and target_aid in self._axis_tags:
                self._flush_queued_jog_locked(flush_jog_dir, axis_id=target_aid)
            seq = next(self._write_seq)
            self._write_queue.put((priority, seq, cmd_name, (target_aid, tag_key_or_name, payload_tail)))

    def select_axis(self, axis_id: str) -> None:
        """Thread-safe switch of the active PLC axis."""
        aid = str(axis_id)
        with self._write_queue_lock:
            self._requested_axis_id = aid
            seq = next(self._write_seq)
            self._write_queue.put((self._PRIORITY_NORMAL, seq, "__SELECT_AXIS__", aid))

    def update_axes(self, axes: list[dict[str, Any]], active_axis_id: str) -> None:
        """Thread-safe update of configured axes and active axis selection."""
        axes_copy = list(axes)
        aid = str(active_axis_id)
        with self._write_queue_lock:
            self._requested_axis_id = aid
            seq = next(self._write_seq)
            self._write_queue.put((self._PRIORITY_NORMAL, seq, "__UPDATE_AXES__", (axes_copy, aid)))

    def set_extra_read_tags(self, tags: list[str]) -> None:
        """Thread-safe update of custom PLC tags to poll every 100 ms."""
        clean = list(dict.fromkeys(t.strip() for t in tags if t and t.strip()))
        self._put_write("__SET_EXTRA_TAGS__", clean)

    def request_symbol_list(self) -> None:
        """Thread-safe request to enumerate all available PLC/simulator symbols."""
        self._put_write("__LIST_SYMBOLS__", None)

    def enqueue_write(self, tag_key_or_name: str, value: Any) -> None:
        """Thread-safe enqueue of a tag write (accepts profile key or raw PLC tag)."""
        if self._is_stop_tag(tag_key_or_name) and bool(value):
            self._put_write_for_requested_axis(
                "__WRITE_AXIS_KEY__",
                tag_key_or_name,
                value,
                priority=self._PRIORITY_SAFETY,
                flush_motion=True,
            )
            return
        jog_dir = self._jog_direction_for_tag(tag_key_or_name)
        if jog_dir is not None and not bool(value):
            self._put_write_for_requested_axis(
                "__WRITE_AXIS_KEY__",
                tag_key_or_name,
                value,
                priority=self._PRIORITY_SAFETY,
                flush_jog_dir=jog_dir,
            )
            return
        self._put_write("__WRITE_KEY__", (tag_key_or_name, value))

    def enqueue_pulse(self, tag_key_or_name: str, duration_s: float = 0.30) -> None:
        """Set a BOOL tag True immediately and schedule False after ``duration_s``."""
        if self._is_stop_tag(tag_key_or_name):
            with self._write_queue_lock:
                target_aid = self._requested_axis_id
                if target_aid in self._axis_tags:
                    self._flush_queued_motion_locked(axis_id=target_aid)
                seq = next(self._write_seq)
                self._write_queue.put(
                    (
                        self._PRIORITY_SAFETY,
                        seq,
                        "__PULSE_AXIS_KEY__",
                        (target_aid, tag_key_or_name, float(duration_s), False),
                    )
                )
            return
        self._put_write("__PULSE_KEY__", (tag_key_or_name, float(duration_s)))

    def enqueue_write_for_axis(self, axis_id: str, tag_key_or_name: str, value: Any) -> None:
        """Thread-safe write targeting a specific configured axis without switching active axis."""
        aid = str(axis_id)
        if self._is_stop_tag(tag_key_or_name, axis_id=aid) and bool(value):
            self._put_write(
                "__WRITE_AXIS_KEY__",
                (aid, tag_key_or_name, value),
                priority=self._PRIORITY_SAFETY,
                flush_motion=aid in self._axis_tags,
                flush_axis_id=aid,
            )
            return
        jog_dir = self._jog_direction_for_tag(tag_key_or_name, axis_id=aid)
        if jog_dir is not None and not bool(value):
            self._put_write(
                "__WRITE_AXIS_KEY__",
                (aid, tag_key_or_name, value),
                priority=self._PRIORITY_SAFETY,
                flush_axis_id=aid,
                flush_jog_dir=jog_dir if aid in self._axis_tags else None,
            )
            return
        self._put_write("__WRITE_AXIS_KEY__", (aid, tag_key_or_name, value))

    def enqueue_pulse_for_axis(self, axis_id: str, tag_key_or_name: str, duration_s: float = 0.30) -> None:
        """Thread-safe BOOL pulse targeting a specific configured axis."""
        aid = str(axis_id)
        if self._is_stop_tag(tag_key_or_name, axis_id=aid):
            self._put_write(
                "__PULSE_AXIS_KEY__",
                (aid, tag_key_or_name, float(duration_s)),
                priority=self._PRIORITY_SAFETY,
                flush_motion=aid in self._axis_tags,
                flush_axis_id=aid,
            )
            return
        self._put_write("__PULSE_AXIS_KEY__", (aid, tag_key_or_name, float(duration_s)))

    def enqueue_move_relative_for_axis(
        self,
        axis_id: str,
        distance: float,
        velocity: float,
        accel: float = 500.0,
        decel: float = 500.0,
        jerk: float = 0.0,
    ) -> None:
        """Atomically write motion profile parameters and pulse MC_MoveRelative for ``axis_id``."""
        self._put_write(
            "__EXEC_MOVE_AXIS__",
            {
                "axis_id": str(axis_id),
                "cmd_key": "cmd_move_rel",
                "target": float(distance),
                "vel": float(velocity),
                "accel": float(accel),
                "decel": float(decel),
                "jerk": float(jerk),
                "duration_s": 0.30,
            },
        )

    def stop_all_axes(self) -> None:
        """Clear jogs and pulse MC_Stop across all configured axes."""
        self._put_write(
            "__STOP_ALL_AXES__",
            None,
            priority=self._PRIORITY_SAFETY,
            flush_motion=True,
        )

    def servo_off_all_axes(self) -> None:
        """Disable MC_Power and clear jogs across all configured axes."""
        self._put_write(
            "__SERVO_OFF_ALL_AXES__",
            None,
            priority=self._PRIORITY_SAFETY,
            flush_motion=True,
        )

    def enqueue_move_relative(
        self,
        distance: float,
        velocity: float,
        accel: float = 500.0,
        decel: float = 500.0,
        jerk: float = 0.0,
    ) -> None:
        """Atomically write motion profile parameters and pulse MC_MoveRelative execute."""
        self._put_write(
            "__EXEC_MOVE__",
            {
                "cmd_key": "cmd_move_rel",
                "target": float(distance),
                "vel": float(velocity),
                "accel": float(accel),
                "decel": float(decel),
                "jerk": float(jerk),
                "duration_s": 0.30,
            },
        )

    def enqueue_move_absolute(
        self,
        position: float,
        velocity: float,
        accel: float = 500.0,
        decel: float = 500.0,
        jerk: float = 0.0,
    ) -> None:
        """Atomically write motion profile parameters and pulse MC_MoveAbsolute execute."""
        self._put_write(
            "__EXEC_MOVE__",
            {
                "cmd_key": "cmd_move_abs",
                "target": float(position),
                "vel": float(velocity),
                "accel": float(accel),
                "decel": float(decel),
                "jerk": float(jerk),
                "duration_s": 0.30,
            },
        )

    def enqueue_jog_start(
        self,
        direction: str,
        velocity: float,
        accel: float = 500.0,
        decel: float = 500.0,
        jerk: float = 0.0,
    ) -> None:
        """Atomically write profile parameters and assert JogFwd or JogRev."""
        self._put_write(
            "__START_JOG__",
            {
                "direction": "fwd" if direction == "fwd" else "rev",
                "vel": float(velocity),
                "accel": float(accel),
                "decel": float(decel),
                "jerk": float(jerk),
            },
        )

    def inject_sim_fault(self, error_id: int, drive_fault: bool = False) -> None:
        """Thread-safe request to inject a fault into Simulation Mode."""
        if self.sim_mode:
            self._put_write("__SIM_INJECT_FAULT__", (int(error_id), bool(drive_fault)))

    def inject_sim_named_fault(self, fault_kind: str, axis: int = 1) -> None:
        """Thread-safe request to inject a named fault in Simulation Mode."""
        if self.sim_mode:
            self._put_write("__SIM_INJECT_NAMED_FAULT__", (str(fault_kind), int(axis)))

    def clear_sim_injected_faults(self, axis: int | None = None) -> None:
        """Thread-safe request to clear injected faults in Simulation Mode."""
        if self.sim_mode:
            self._put_write("__SIM_CLEAR_INJECTED_FAULTS__", axis)

    def toggle_sim_drv_ready(self) -> None:
        """Thread-safe request to toggle simulated DrvStatus.Ready."""
        if self.sim_mode:
            self._put_write("__SIM_TOGGLE_DRV_READY__", None)

    def toggle_sim_ecat(self) -> None:
        """Thread-safe request to toggle simulated EtherCAT link health."""
        if self.sim_mode:
            self._put_write("__SIM_TOGGLE_ECAT__", None)

    def toggle_sim_estop(self) -> None:
        """Thread-safe request to toggle simulated hardwired E-Stop."""
        if self.sim_mode:
            self._put_write("__SIM_TOGGLE_ESTOP__", None)

    def enqueue_sdo_reads(self, node_adr: int, items: list[dict[str, Any]]) -> None:
        """Queue CoE SDO parameter reads (``[{key, index, subindex}, ...]``)."""
        self._put_write("__ENQUEUE_SDO__", (int(node_adr), list(items)))

    def enqueue_sdo_writes(self, node_adr: int, items: list[dict[str, Any]]) -> None:
        """Queue CoE SDO parameter writes (``[{key, index, subindex, value, verify?}, ...]``)."""
        self._put_write("__ENQUEUE_SDO_WRITE__", (int(node_adr), list(items)))

    def enqueue_drive_scan(
        self,
        node_addresses: list[int],
        expected_serials: dict[int, int] | None = None,
    ) -> None:
        """Queue a non-blocking EtherCAT drive identity scan across ``node_addresses``."""
        clean_nodes = sorted({max(1, min(99, int(n))) for n in node_addresses})
        exp = {int(k): int(v) for k, v in (expected_serials or {}).items()}
        self._put_write("__SCAN_DRIVES__", (clean_nodes, exp))

    def cancel_drive_scan(self) -> None:
        """Cancel any active EtherCAT drive scan."""
        self._put_write("__CANCEL_SCAN_DRIVES__", None)

    def refresh_drive_io_status(self, node_adr: int = 1) -> None:
        """Queue a read of ``6041``, ``4000``, ``60FD``, and ``2002:01`` for ``node_adr``."""
        self._put_write("__REFRESH_DRIVE_IO__", int(node_adr))

    def enqueue_diag_history_read(self, node_adr: int = 1) -> None:
        """Queue a read of ``603F``, ``4001``, ``2002:01``, and ``10F3:01..13``."""
        self._put_write("__READ_DIAG_HISTORY__", int(node_adr))

    def inject_sim_warning(self, warning_code: int) -> None:
        """Thread-safe request to inject a simulated G5 warning (e.g. ``0xFFA0``)."""
        if self.sim_mode:
            self._put_write("__SIM_INJECT_WARNING__", int(warning_code))

    def trigger_sim_touch_probe(self, probe: int = 1, edge: str = "pos") -> None:
        """Simulate a Touch Probe latch capture and emit updated probe values."""
        if self.sim_mode:
            self._put_write("__SIM_TRIGGER_PROBE__", (int(probe), str(edge)))

    def read_touch_probe_status(self, node_adr: int = 1) -> None:
        """Queue a read of ``60B8``, ``60B9``, and ``60BA``–``60BD``."""
        self._put_write("__READ_PROBE__", int(node_adr))

    def seed_sim_sdo(self, values: dict[tuple[int, int], Any], axis_id: str | None = None) -> None:
        """Thread-safe update of simulated CoE SDO values (e.g., from ``.smc2``)."""
        if self.sim_mode:
            self._put_write("__SIM_SEED_SDO__", (dict(values), axis_id))

    def get_sim_tags_snapshot(self) -> dict[str, Any] | None:
        """Return a thread-safe shallow copy of the simulated PLC tag dictionary."""
        if not self.sim_mode or self._simulator is None:
            return None
        with self._sim_lock:
            return self._simulator.read_all()

    def stop_worker(self) -> None:
        """Request clean shutdown of the polling loop."""
        self._running = False

    def run(self) -> None:
        if self.sim_mode:
            self.connection_changed.emit("sim", "● SIMULATION MODE")
            self.log_message.emit(f"Simulation Mode active ({self.tag_profile}, 100 ms poll).")
            if self.simulation_model == THREE_SERVO_SEQUENCE_SIMULATION_MODEL:
                self.log_message.emit("Three-servo sequence simulation active (3000 RPM, 10 s ramps).")
        else:
            self.connection_changed.emit("connecting", f"● CONNECTING ({self.ip_address})...")
            if not self._connect_live():
                self.connection_changed.emit("error", "● CONNECTION FAILED")
                return
            self.connection_changed.emit("connected", f"● CONNECTED ({self.ip_address})")
            self.log_message.emit(f"Connected to Omron NJ301 at {self.ip_address} ({self.tag_profile}).")

        last_step = time.monotonic()
        try:
            while self._running:
                cycle_start = time.monotonic()

                self._process_scheduled_resets(cycle_start)
                self._drain_write_queue()
                self._write_heartbeat()

                if self.sim_mode:
                    assert self._simulator is not None
                    with self._sim_lock:
                        self._simulator.step(cycle_start - last_step)
                        last_step = cycle_start
                        raw = self._simulator.read_all()
                        for extra_tag in self._extra_read_tags:
                            if extra_tag not in raw:
                                for sim in self._simulator._sims.values():
                                    if extra_tag in sim.tags:
                                        raw[extra_tag] = sim.tags[extra_tag]
                                        break
                else:
                    if self._force_reconnect:
                        self._force_reconnect = False
                        self.connection_changed.emit("error", "● CONNECTION LOST")
                        log.warning("Reconnect requested for %s due to failed command/heartbeat writes", self.ip_address)
                        if not self._reconnect_with_backoff():
                            break
                        continue
                    raw = self._read_live_tags()
                    if raw is None:
                        self.connection_changed.emit("error", "● CONNECTION LOST")
                        log.warning("Connection to %s lost", self.ip_address)
                        if not self._reconnect_with_backoff():
                            break
                        continue

                poll_ms = (time.monotonic() - cycle_start) * 1000.0
                snapshot = self._build_snapshot(raw, poll_ms)
                self.telemetry_updated.emit(snapshot)
                if not self.sim_mode:
                    self._log_live_state_transitions(snapshot)
                self._step_sdo_queue(time.monotonic())
                self._step_sdo_write_queue(time.monotonic())
                self._step_drive_scan(time.monotonic())
                self._step_diag_requests(time.monotonic())

                elapsed = time.monotonic() - cycle_start
                remaining = max(0.0, self.POLL_INTERVAL_S - elapsed)
                self._interruptible_sleep(remaining)
        except Exception as exc:
            log.exception("Unhandled error in PlcWorker poll loop")
            self.connection_changed.emit("error", f"● WORKER ERROR: {exc}")
            self.log_message.emit(f"PlcWorker error: {exc}")
        finally:
            if not self._running:
                self._drain_pending_shutdown_stops()
            self._safe_shutdown_outputs()
            self._disconnect_live()
            if not self._running:
                self.connection_changed.emit("disconnected", "● DISCONNECTED")

    def _drain_pending_shutdown_stops(self) -> None:
        """Execute queued safety stop commands before clearing momentary outputs on exit."""
        pending_stops: list[tuple[str, Any]] = []
        stop_all_seen = False
        with self._write_queue_lock:
            while True:
                try:
                    _priority, _seq, tag_name, payload = self._write_queue.get_nowait()
                except queue.Empty:
                    break
                if tag_name == "__STOP_ALL_AXES__":
                    if not stop_all_seen:
                        stop_all_seen = True
                        pending_stops.append((tag_name, payload))
                elif tag_name == "__WRITE_KEY__":
                    key_or_raw, val = payload
                    if self._is_stop_tag(key_or_raw) and bool(val):
                        pending_stops.append((tag_name, payload))
                elif tag_name == "__PULSE_KEY__":
                    key_or_raw, _duration_s = payload
                    if self._is_stop_tag(key_or_raw):
                        pending_stops.append((tag_name, payload))
                elif tag_name == "__WRITE_AXIS_KEY__":
                    axis_id, key_or_raw, val = payload
                    if self._is_stop_tag(key_or_raw, axis_id=str(axis_id)) and bool(val):
                        pending_stops.append((tag_name, payload))
                elif tag_name == "__PULSE_AXIS_KEY__":
                    axis_id, key_or_raw, _duration_s = payload[:3]
                    if self._is_stop_tag(key_or_raw, axis_id=str(axis_id)):
                        pending_stops.append((tag_name, payload))
                elif not tag_name.startswith("__") and self._is_stop_tag(tag_name) and bool(payload):
                    pending_stops.append((tag_name, payload))

        if not pending_stops:
            return
        if not self.sim_mode and self._transport is None:
            return
        if self.sim_mode and self._simulator is None:
            return

        hold_s = 0.0
        if stop_all_seen:
            self._handle_stop_all_axes()
            hold_s = max(hold_s, self.SHUTDOWN_STOP_HOLD_S)
        else:
            for tag_name, payload in pending_stops:
                if not self.sim_mode and (self._transport is None or self._force_reconnect):
                    break
                if tag_name == "__WRITE_KEY__":
                    self._handle_write_key(payload)
                    hold_s = max(hold_s, self.SHUTDOWN_STOP_HOLD_S)
                elif tag_name == "__PULSE_KEY__":
                    self._handle_pulse_key(payload)
                    hold_s = max(hold_s, max(0.0, float(payload[1])))
                elif tag_name == "__WRITE_AXIS_KEY__":
                    self._handle_write_axis_key(payload)
                    hold_s = max(hold_s, self.SHUTDOWN_STOP_HOLD_S)
                elif tag_name == "__PULSE_AXIS_KEY__":
                    self._handle_pulse_axis_key(payload)
                    hold_s = max(hold_s, max(0.0, float(payload[2])))
                else:
                    self._write_single(tag_name, True)
                    hold_s = max(hold_s, self.SHUTDOWN_STOP_HOLD_S)

        if hold_s > 0.0 and (self.sim_mode or (self._transport is not None and not self._force_reconnect)):
            time.sleep(hold_s)

    def _record_pending_outage_stop(self, tag_name: str, payload: Any) -> None:
        """Preserve stop commands across reconnect queue flushes."""
        if tag_name == "__STOP_ALL_AXES__":
            self._pending_stop_all = True
            return
        if tag_name == "__PULSE_AXIS_KEY__" and isinstance(payload, tuple) and len(payload) >= 2:
            axis_id, key_or_raw = str(payload[0]), payload[1]
            if self._is_stop_tag(key_or_raw, axis_id=axis_id):
                self._pending_stop_axes.add(axis_id)
            return
        if tag_name == "__WRITE_AXIS_KEY__" and isinstance(payload, tuple) and len(payload) >= 3:
            axis_id, key_or_raw, val = str(payload[0]), payload[1], payload[2]
            if self._is_stop_tag(key_or_raw, axis_id=axis_id) and bool(val):
                self._pending_stop_axes.add(axis_id)
            return
        if bool(payload):
            for axis_id, tmap in self._axis_tags.items():
                if tmap.get("cmd_stop") == tag_name:
                    self._pending_stop_axes.add(axis_id)
                    return

    def _clear_transient_queues(self) -> None:
        """Discard all queued writes, scheduled resets, and pending SDO/diag requests."""
        with self._write_queue_lock:
            while True:
                try:
                    _priority, _seq, tag_name, _payload = self._write_queue.get_nowait()
                    if tag_name == "__SERVO_OFF_ALL_AXES__":
                        self._pending_servo_off_all = True
                    else:
                        self._record_pending_outage_stop(tag_name, _payload)
                except queue.Empty:
                    break
        self._scheduled_resets.clear()
        self._sdo_queue.clear()
        self._sdo_active = None
        self._sdo_write_queue.clear()
        self._sdo_write_active = None
        self._drive_scan = None
        self._diag_req_queue.clear()
        self._diag_req_active = None

    def _has_priority_safety_queued(self) -> bool:
        with self._write_queue_lock:
            return any(item[0] == self._PRIORITY_SAFETY for item in self._write_queue.queue)

    def _should_abort_discovery(self) -> bool:
        return (not self._running) or self._has_priority_safety_queued()

    def _sleep_stoppable(self, seconds: float) -> None:
        """Sleep in 20 ms slices, waking only on stop_worker() (safe for backoff)."""
        deadline = time.monotonic() + seconds
        while self._running and time.monotonic() < deadline:
            time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))

    def _reconnect_with_backoff(self) -> bool:
        """Retry the live connection with exponential backoff until stopped."""
        self._disconnect_live()
        self._clear_transient_queues()
        self._missing_optional_tags.clear()

        delay = self.RECONNECT_INITIAL_S
        attempt = 0
        while self._running:
            self._sleep_stoppable(delay)
            if not self._running:
                break
            attempt += 1
            self.connection_changed.emit("connecting", f"● RECONNECTING ({self.ip_address}) #{attempt}...")
            log.info("Reconnect attempt %d to %s", attempt, self.ip_address)
            if self._connect_live():
                self._clear_transient_queues()
                if self._pending_stop_all:
                    self._pending_stop_all = False
                    self._pending_stop_axes.clear()
                    self._handle_stop_all_axes()
                elif self._pending_stop_axes:
                    pending_axes = sorted(self._pending_stop_axes)
                    self._pending_stop_axes.clear()
                    for axis_id in pending_axes:
                        self._handle_pulse_axis_key((axis_id, "cmd_stop", 0.30, True))
                if self._pending_servo_off_all:
                    self._pending_servo_off_all = False
                    self._handle_servo_off_all_axes()
                self.connection_changed.emit("connected", f"● CONNECTED ({self.ip_address})")
                self.log_message.emit(f"Reconnected to PLC after {attempt} attempt(s).")
                return True
            delay = min(delay * 2.0, self.RECONNECT_MAX_S)
        return False

    def _interruptible_sleep(self, seconds: float) -> None:
        """Sleep in 20 ms slices so stop_worker() and queued writes execute promptly."""
        deadline = time.monotonic() + seconds
        while self._running and self._write_queue.empty() and time.monotonic() < deadline:
            time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))

    def _schedule_dedup_reset(self, due_time: float, tag_name: str, reset_val: Any, retries: int = 0) -> None:
        self._scheduled_resets = [r for r in self._scheduled_resets if r[1] != tag_name]
        self._scheduled_resets.append((due_time, tag_name, reset_val, retries))

    def _process_scheduled_resets(self, now: float) -> None:
        still_pending: list[tuple[float, str, Any, int]] = []
        for entry in self._scheduled_resets:
            due_time, tag_name, reset_val = entry[0], entry[1], entry[2]
            retries = int(entry[3]) if len(entry) >= 4 else 0
            if now >= due_time:
                ok = self._write_single(tag_name, reset_val)
                if not ok:
                    if retries < MAX_RESET_RETRIES:
                        log.warning(
                            "Failed to write reset %s=%r (retry %d/%d)",
                            tag_name,
                            reset_val,
                            retries + 1,
                            MAX_RESET_RETRIES,
                        )
                        still_pending.append((now + 0.05, tag_name, reset_val, retries + 1))
                    else:
                        msg = f"Failed to clear command tag {tag_name} after {MAX_RESET_RETRIES} retries; reconnecting."
                        log.error(msg)
                        self.log_message.emit(msg)
                        self._force_reconnect = True
            else:
                still_pending.append((due_time, tag_name, reset_val, retries))
        self._scheduled_resets = still_pending

    def _resolve_axis_tmap(self, axis_id: Any, op_name: str) -> dict[str, str] | None:
        """Return tag map for ``axis_id`` or log/emit an error and return ``None``."""
        aid = str(axis_id)
        tmap = self._axis_tags.get(aid)
        if tmap is None:
            log.error("Rejected %s for unknown axis_id %r (configured=%s)", op_name, aid, list(self._axis_tags))
            self.log_message.emit(f"Rejected command for unknown axis '{aid}'.")
            return None
        return tmap

    _SIM_COMMANDS: frozenset[str] = frozenset(
        {
            "__SIM_INJECT_FAULT__",
            "__SIM_INJECT_WARNING__",
            "__SIM_TRIGGER_PROBE__",
            "__SIM_TOGGLE_DRV_READY__",
            "__SIM_TOGGLE_ECAT__",
            "__SIM_TOGGLE_ESTOP__",
            "__SIM_SEED_SDO__",
        }
    )
    _SDO_COMMANDS: frozenset[str] = frozenset(
        {
            "__ENQUEUE_SDO__",
            "__ENQUEUE_SDO_WRITE__",
            "__SCAN_DRIVES__",
            "__CANCEL_SCAN_DRIVES__",
        }
    )
    _DIAG_QUEUE_KINDS: dict[str, str] = {
        "__REFRESH_DRIVE_IO__": "io",
        "__READ_DIAG_HISTORY__": "history",
        "__READ_PROBE__": "probe",
    }

    def _drain_write_queue(self) -> None:
        while True:
            if not self.sim_mode and self._force_reconnect:
                break
            try:
                with self._write_queue_lock:
                    _priority, _seq, tag_name, payload = self._write_queue.get_nowait()
            except queue.Empty:
                break

            if tag_name == "__WRITE_KEY__":
                self._handle_write_key(payload)
            elif tag_name == "__PULSE_KEY__":
                self._handle_pulse_key(payload)
            elif tag_name == "__EXEC_MOVE__":
                self._handle_exec_move(payload)
            elif tag_name == "__START_JOG__":
                self._handle_start_jog(payload)
            elif tag_name == "__SELECT_AXIS__":
                self._handle_select_axis(payload)
            elif tag_name == "__UPDATE_AXES__":
                self._handle_update_axes(payload)
            elif tag_name == "__SCHEDULE_RESET__":
                self._handle_schedule_reset(payload)
            elif tag_name in self._SIM_COMMANDS:
                self._handle_sim_command(tag_name, payload)
            elif tag_name in self._DIAG_QUEUE_KINDS:
                self._diag_req_queue.append((self._DIAG_QUEUE_KINDS[tag_name], int(payload)))
            elif tag_name == "__SET_EXTRA_TAGS__":
                self._extra_read_tags = list(payload)
            elif tag_name == "__LIST_SYMBOLS__":
                self._emit_discovered_symbols()
            elif tag_name in self._SDO_COMMANDS:
                self._handle_sdo_command(tag_name, payload)
            elif tag_name == "__STOP_ALL_AXES__":
                self._handle_stop_all_axes()
            elif tag_name == "__SERVO_OFF_ALL_AXES__":
                self._handle_servo_off_all_axes()
            elif tag_name == "__WRITE_AXIS_KEY__":
                self._handle_write_axis_key(payload)
            elif tag_name == "__PULSE_AXIS_KEY__":
                self._handle_pulse_axis_key(payload)
            elif tag_name == "__EXEC_MOVE_AXIS__":
                self._handle_exec_move_axis(payload)
            else:
                self._write_single(tag_name, payload)

    def _handle_write_key(self, payload: Any) -> None:
        key_or_raw, val = payload
        resolved_tag = self.tags.get(key_or_raw, key_or_raw)
        if self._is_stop_tag(key_or_raw) and bool(val):
            with self._write_queue_lock:
                self._flush_queued_motion_locked(axis_id=self._active_axis_id)
        ok = self._write_single(resolved_tag, val)
        jog_clear_tags = {self.tags[k] for k in ("cmd_jog_fwd", "cmd_jog_rev") if k in self.tags}
        if not ok and resolved_tag in jog_clear_tags and val is False:
            self._schedule_dedup_reset(time.monotonic() + 0.05, resolved_tag, False, retries=1)

    def _handle_pulse_key(self, payload: Any) -> None:
        key_or_raw, duration_s = payload
        resolved_tag = self.tags.get(key_or_raw, key_or_raw)
        is_stop = self._is_stop_tag(key_or_raw)
        if is_stop:
            with self._write_queue_lock:
                self._flush_queued_motion_locked(axis_id=self._active_axis_id)
        if not is_stop and any(r[1] == resolved_tag for r in self._scheduled_resets):
            cmd_log.debug("Ignored duplicate in-flight pulse for %s", resolved_tag)
            return
        if self._write_single(resolved_tag, True):
            self._schedule_dedup_reset(time.monotonic() + float(duration_s), resolved_tag, False, retries=0)

    def _handle_exec_move(self, payload: Any) -> None:
        spec = payload
        cmd_tag = self.tags[spec["cmd_key"]]
        if any(r[1] == cmd_tag for r in self._scheduled_resets):
            cmd_log.debug("Ignored duplicate in-flight move pulse for %s", cmd_tag)
            return
        params_ok = all(
            self._write_single(self.tags[k], spec[sk])
            for k, sk in (
                ("param_target_pos", "target"),
                ("param_target_vel", "vel"),
                ("param_accel", "accel"),
                ("param_decel", "decel"),
                ("param_jerk", "jerk"),
            )
        )
        if not params_ok:
            msg = "Move aborted: parameter write or readback verification failed."
            log.error(msg)
            self.log_message.emit(msg)
            return
        if self._write_single(cmd_tag, True):
            self._schedule_dedup_reset(
                time.monotonic() + float(spec.get("duration_s", 0.30)),
                cmd_tag,
                False,
                retries=0,
            )

    def _handle_start_jog(self, payload: Any) -> None:
        spec = payload
        opp_key = "cmd_jog_rev" if spec["direction"] == "fwd" else "cmd_jog_fwd"
        act_key = "cmd_jog_fwd" if spec["direction"] == "fwd" else "cmd_jog_rev"
        self._write_single(self.tags[opp_key], False)
        params_ok = all(
            self._write_single(self.tags[k], spec[sk])
            for k, sk in (
                ("param_target_vel", "vel"),
                ("param_accel", "accel"),
                ("param_decel", "decel"),
                ("param_jerk", "jerk"),
            )
        )
        if not params_ok:
            msg = "Jog aborted: parameter write or readback verification failed."
            log.error(msg)
            self.log_message.emit(msg)
            return
        self._write_single(self.tags[act_key], True)

    def _handle_select_axis(self, payload: Any) -> None:
        target_axis = str(payload)
        if target_axis in self._axis_tags and target_axis != self._active_axis_id:
            for j_key in ("cmd_jog_fwd", "cmd_jog_rev"):
                self._write_single(self.tags[j_key], False)
            self._active_axis_id = target_axis
            self.tags = self._axis_tags[target_axis]
            self._rebuild_axis_safety_maps()
            self._missing_optional_tags.clear()
            if self._simulator is not None:
                with self._sim_lock:
                    self._simulator.select_axis(target_axis)
            self.log_message.emit(f"Switched active axis to {target_axis}.")

    def _handle_update_axes(self, payload: Any) -> None:
        axes_list, target_axis = payload
        self._axis_tags = self._build_axis_tag_maps(axes_list)
        self._axis_meta = self._build_axis_meta(axes_list)
        next_axis = target_axis if target_axis in self._axis_tags else next(iter(self._axis_tags))
        if next_axis != self._active_axis_id:
            for j_key in ("cmd_jog_fwd", "cmd_jog_rev"):
                if j_key in self.tags:
                    self._write_single(self.tags[j_key], False)
        self._active_axis_id = next_axis
        self.tags = self._axis_tags[next_axis]
        self._rebuild_axis_safety_maps()
        self._missing_optional_tags.clear()
        if self._simulator is not None:
            with self._sim_lock:
                self._simulator.sync_axes(
                    self._axis_tags,
                    next_axis,
                    axis_meta=self._axis_meta,
                )
                config_error = getattr(self._simulator, "configuration_error", "")
                if config_error:
                    self.log_message.emit(config_error)

    def _handle_schedule_reset(self, payload: Any) -> None:
        if len(payload) == 3:
            self._schedule_dedup_reset(float(payload[0]), str(payload[1]), payload[2], retries=0)
        else:
            self._schedule_dedup_reset(
                float(payload[0]),
                str(payload[1]),
                payload[2],
                retries=int(payload[3]),
            )

    def _handle_sim_command(self, tag_name: str, payload: Any) -> None:
        if self._simulator is None:
            return
        if tag_name == "__SIM_INJECT_FAULT__":
            with self._sim_lock:
                self._simulator.inject_fault(*payload)
        elif tag_name == "__SIM_INJECT_NAMED_FAULT__":
            fault_kind, axis = payload
            with self._sim_lock:
                self._simulator.inject_fault(fault_kind, axis=int(axis))
        elif tag_name == "__SIM_CLEAR_INJECTED_FAULTS__":
            with self._sim_lock:
                self._simulator.clear_injected_faults(axis=payload)
        elif tag_name == "__SIM_INJECT_WARNING__":
            with self._sim_lock:
                self._simulator.inject_warning(int(payload))
        elif tag_name == "__SIM_TRIGGER_PROBE__":
            probe, edge = payload
            with self._sim_lock:
                self._simulator.trigger_touch_probe(probe=probe, edge=edge)
            self._diag_req_queue.append(("probe", 1))
        elif tag_name == "__SIM_TOGGLE_DRV_READY__":
            with self._sim_lock:
                cur = bool(self._simulator.tags[self._simulator.t["sts_drv_ready"]])
                self._simulator.set_drv_ready(not cur)
        elif tag_name == "__SIM_TOGGLE_ECAT__":
            with self._sim_lock:
                cur = bool(self._simulator.tags[self._simulator.t["sts_ecat_ok"]])
                self._simulator.set_ecat_ok(not cur)
        elif tag_name == "__SIM_TOGGLE_ESTOP__":
            with self._sim_lock:
                cur = bool(self._simulator.tags.get(ESTOP_STATUS_TAG, False))
                self._simulator.set_estop(not cur)
        elif tag_name == "__SIM_SEED_SDO__":
            with self._sim_lock:
                if isinstance(payload, tuple) and len(payload) == 2:
                    sdo_vals, target_aid = payload
                    self._simulator.seed_sdo_values(sdo_vals, axis_id=target_aid)
                else:
                    self._simulator.seed_sdo_values(payload)

    def _handle_sdo_command(self, tag_name: str, payload: Any) -> None:
        if tag_name == "__ENQUEUE_SDO__":
            node_adr, items = payload
            for item in items:
                self._sdo_queue.append((node_adr, item))
        elif tag_name == "__ENQUEUE_SDO_WRITE__":
            node_adr, items = payload
            for item in items:
                self._sdo_write_queue.append((node_adr, item))
        elif tag_name == "__SCAN_DRIVES__":
            nodes, exp_serials = payload
            if not nodes:
                self.drive_scan_finished.emit([])
            else:
                self._drive_scan = {
                    "nodes": list(nodes),
                    "total": len(nodes),
                    "idx": 0,
                    "results": [],
                    "expected_serials": dict(exp_serials),
                    "step_idx": 0,
                    "node_data": {},
                    "active": None,
                }
        elif tag_name == "__CANCEL_SCAN_DRIVES__":
            if self._drive_scan is not None:
                results = list(self._drive_scan.get("results", []))
                self._drive_scan = None
                if not self.sim_mode and self._transport is not None:
                    try:
                        self._transport.write_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), False)
                    except Exception as exc:
                        log.debug("Failed to clear SDO read_req on drive scan cancel: %s", exc)
                self.drive_scan_finished.emit(results)

    def _handle_stop_all_axes(self) -> None:
        with self._write_queue_lock:
            self._flush_queued_motion_locked()
        if self.sim_mode and self._simulator is not None:
            with self._sim_lock:
                for sim in self._simulator._sims.values():
                    for j_key in ("cmd_jog_fwd", "cmd_jog_rev"):
                        sim.write(sim.t[j_key], False)
                    sim.write(sim.t["cmd_stop"], True)
            for tmap in self._axis_tags.values():
                self._schedule_dedup_reset(time.monotonic() + 0.30, tmap["cmd_stop"], False, retries=0)
        else:
            for tmap in self._axis_tags.values():
                for j_key in ("cmd_jog_fwd", "cmd_jog_rev"):
                    j_tag = tmap.get(j_key)
                    if j_tag and (not self._canonical_tags or j_tag.lower() in self._canonical_tags):
                        self._write_single(j_tag, False)
                s_tag = tmap.get("cmd_stop")
                if s_tag and (not self._canonical_tags or s_tag.lower() in self._canonical_tags):
                    if self._write_single(s_tag, True):
                        self._schedule_dedup_reset(time.monotonic() + 0.30, s_tag, False, retries=0)

    def _handle_servo_off_all_axes(self) -> None:
        with self._write_queue_lock:
            self._flush_queued_motion_locked()
        if self.sim_mode and self._simulator is not None:
            with self._sim_lock:
                for sim in self._simulator._sims.values():
                    for key in ("cmd_jog_fwd", "cmd_jog_rev", "cmd_servo_on"):
                        sim.write(sim.t[key], False)
        else:
            for tmap in self._axis_tags.values():
                for key in ("cmd_jog_fwd", "cmd_jog_rev", "cmd_servo_on"):
                    tag = tmap.get(key)
                    if tag and (not self._canonical_tags or tag.lower() in self._canonical_tags):
                        self._write_single(tag, False)

    def _handle_write_axis_key(self, payload: Any) -> None:
        axis_id, key_or_raw, val = payload
        tmap = self._resolve_axis_tmap(axis_id, "__WRITE_AXIS_KEY__")
        if tmap is None:
            return
        if self._is_stop_tag(key_or_raw, axis_id=str(axis_id)) and bool(val):
            with self._write_queue_lock:
                self._flush_queued_motion_locked(axis_id=str(axis_id))
        resolved_tag = tmap.get(key_or_raw, key_or_raw)
        if self.sim_mode and self._simulator is not None:
            sim = self._simulator._sims.get(str(axis_id))
            if sim is not None:
                with self._sim_lock:
                    sim.write(resolved_tag, val)
        else:
            ok = self._write_single(resolved_tag, val)
            jog_clear_tags = {tmap[k] for k in ("cmd_jog_fwd", "cmd_jog_rev") if k in tmap}
            if not ok and resolved_tag in jog_clear_tags and val is False:
                self._schedule_dedup_reset(time.monotonic() + 0.05, resolved_tag, False, retries=1)

    def _handle_pulse_axis_key(self, payload: Any) -> None:
        axis_id, key_or_raw, duration_s = payload[:3]
        clear_jogs_first = bool(payload[3]) if len(payload) > 3 else True
        tmap = self._resolve_axis_tmap(axis_id, "__PULSE_AXIS_KEY__")
        if tmap is None:
            return
        is_stop = self._is_stop_tag(key_or_raw, axis_id=str(axis_id))
        if is_stop:
            with self._write_queue_lock:
                self._flush_queued_motion_locked(axis_id=str(axis_id))
        resolved_tag = tmap.get(key_or_raw, key_or_raw)
        if self.sim_mode and self._simulator is not None:
            sim = self._simulator._sims.get(str(axis_id))
            if sim is not None:
                with self._sim_lock:
                    if is_stop:
                        for j_key in ("cmd_jog_fwd", "cmd_jog_rev"):
                            j_tag = tmap.get(j_key)
                            if j_tag:
                                sim.write(j_tag, False)
                    sim.write(resolved_tag, True)
                self._schedule_dedup_reset(
                    time.monotonic() + float(duration_s),
                    resolved_tag,
                    False,
                    retries=0,
                )
        else:
            if is_stop and clear_jogs_first:
                for j_key in ("cmd_jog_fwd", "cmd_jog_rev"):
                    j_tag = tmap.get(j_key)
                    if j_tag and (not self._canonical_tags or j_tag.lower() in self._canonical_tags):
                        self._write_single(j_tag, False)
            if self._write_single(resolved_tag, True):
                self._schedule_dedup_reset(
                    time.monotonic() + float(duration_s),
                    resolved_tag,
                    False,
                    retries=0,
                )

    def _handle_exec_move_axis(self, payload: Any) -> None:
        spec = payload
        axis_id = str(spec["axis_id"])
        tmap = self._resolve_axis_tmap(axis_id, "__EXEC_MOVE_AXIS__")
        if tmap is None:
            return
        cmd_tag = tmap[spec["cmd_key"]]
        if any(r[1] == cmd_tag for r in self._scheduled_resets):
            return
        if self.sim_mode and self._simulator is not None:
            sim = self._simulator._sims.get(axis_id)
            if sim is not None:
                with self._sim_lock:
                    for k, sk in (
                        ("param_target_pos", "target"),
                        ("param_target_vel", "vel"),
                        ("param_accel", "accel"),
                        ("param_decel", "decel"),
                        ("param_jerk", "jerk"),
                    ):
                        sim.write(tmap[k], spec[sk])
                    sim.write(cmd_tag, True)
                self._schedule_dedup_reset(
                    time.monotonic() + float(spec.get("duration_s", 0.30)),
                    cmd_tag,
                    False,
                    retries=0,
                )
            return
        params_ok = all(
            self._write_single(tmap[k], spec[sk])
            for k, sk in (
                ("param_target_pos", "target"),
                ("param_target_vel", "vel"),
                ("param_accel", "accel"),
                ("param_decel", "decel"),
                ("param_jerk", "jerk"),
            )
        )
        if not params_ok:
            return
        if self._write_single(cmd_tag, True):
            self._schedule_dedup_reset(
                time.monotonic() + float(spec.get("duration_s", 0.30)),
                cmd_tag,
                False,
                retries=0,
            )

    def _emit_discovered_symbols(self) -> None:
        """Discover all published PLC or simulated tags and emit ``symbols_discovered``."""
        if self.sim_mode:
            if self._simulator is None:
                self.symbols_discovered.emit([])
                return
            merged: dict[str, Any] = {}
            with self._sim_lock:
                for sim in self._simulator._sims.values():
                    for k, v in sim.tags.items():
                        if k not in merged:
                            merged[k] = v
            for extra in self._extra_read_tags:
                if extra not in merged:
                    merged[extra] = None
            symbols = [
                {"name": name, "type": _infer_iec_type(val), "value": val}
                for name, val in sorted(merged.items(), key=lambda kv: kv[0].lower())
            ]
            self.symbols_discovered.emit(symbols)
            return

        if self._transport is None:
            self.symbols_discovered.emit([])
            return

        try:
            if getattr(self._transport, "backend_name", "") == "native_cip":
                self._transport.refresh_variables(should_abort=self._should_abort_discovery)
            else:
                self._transport.refresh_variables()
            names = self._transport.list_user_variables()
            var_types = self._transport.get_variable_types()
            symbols = []
            for name in sorted(set(str(n) for n in names if n), key=str.lower):
                dtype = str(var_types.get(name, "") or "")
                symbols.append({"name": name, "type": dtype, "value": None})
            self.symbols_discovered.emit(symbols)
        except Exception as exc:
            self.log_message.emit(f"Symbol discovery failed: {exc}")
            self.symbols_discovered.emit([])

    def _write_heartbeat(self) -> None:
        """Increment the HMI heartbeat counter the PLC watchdog monitors."""
        if not self._heartbeat_enabled:
            return
        self._heartbeat = (self._heartbeat + 1) % 1_000_000
        tag = self.tags["heartbeat"]
        if self.sim_mode:
            assert self._simulator is not None
            with self._sim_lock:
                self._simulator.write(tag, self._heartbeat)
            return
        if self._transport is None:
            return
        resolved = self._resolve_live_tag(tag)
        try:
            self._transport.write_tag(resolved, self._heartbeat)
            self._heartbeat_fail_count = 0
        except Exception as exc:
            if self._canonical_tags and tag.lower() not in self._canonical_tags:
                self._heartbeat_enabled = False
                log.warning("Heartbeat tag %s not published; PLC watchdog inactive: %s", tag, exc)
                self.log_message.emit(f"Heartbeat tag {tag} not published - PLC watchdog inactive.")
                return
            self._heartbeat_fail_count += 1
            log.warning(
                "Heartbeat write error (%s, attempt %d/%d): %s",
                resolved,
                self._heartbeat_fail_count,
                MAX_HEARTBEAT_FAILS,
                exc,
            )
            if self._heartbeat_fail_count >= MAX_HEARTBEAT_FAILS:
                self.log_message.emit(f"Heartbeat write failed {MAX_HEARTBEAT_FAILS}x; reconnecting.")
                self._force_reconnect = True

    def _clear_all_axes_momentary_commands(self) -> None:
        """Clear momentary motion commands across all configured axes."""
        if self.sim_mode and self._simulator is not None:
            with self._sim_lock:
                for aid in list(self._axis_tags):
                    sim = self._simulator.get_axis_sim(aid)
                    if sim is not None:
                        for key in MOMENTARY_CMD_KEYS:
                            if key in sim.t:
                                sim.write(sim.t[key], False)
            return
        if self._transport is None:
            return
        seen_tags: set[str] = set()
        for tmap in self._axis_tags.values():
            for key in MOMENTARY_CMD_KEYS:
                tag = tmap.get(key)
                if not tag or tag.lower() in seen_tags:
                    continue
                seen_tags.add(tag.lower())
                if self._canonical_tags and tag.lower() not in self._canonical_tags:
                    continue
                try:
                    self._transport.write_tag(self._resolve_live_tag(tag), False)
                except Exception as exc:
                    log.debug("Could not clear command tag %s: %s", tag, exc)

    def _clear_motion_commands(self) -> None:
        """Force momentary motion commands FALSE after (re)connecting so nothing stale can move the axis."""
        self._clear_all_axes_momentary_commands()

    def _write_single(self, tag_name: str, value: Any) -> bool:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            fval = float(value)
            if not math.isfinite(fval):
                log.warning("Rejected non-finite write (%s=%r)", tag_name, value)
                self.log_message.emit(f"Rejected non-finite value for {tag_name}.")
                return False
            max_vel = self._max_vel_by_tag.get(tag_name)
            if max_vel is None and tag_name == self.tags.get("param_target_vel"):
                max_vel = self._max_vel_pls_s
            if max_vel is not None:
                clamped = max(0.0, min(fval, max_vel))
                if clamped != fval:
                    log.warning("Clamped target velocity %s from %.1f to %.1f pls/s", tag_name, fval, clamped)
                    value = clamped

        if self.sim_mode:
            assert self._simulator is not None
            with self._sim_lock:
                self._simulator.write(tag_name, value)
                if tag_name in self._verified_param_tags:
                    actual = self._simulator.tags.get(tag_name)
                    if not _param_values_match(value, actual):
                        log.warning("Parameter readback mismatch (%s): wrote %s, read %s", tag_name, value, actual)
                        self.param_write_mismatch.emit(tag_name, value, actual)
                        self.log_message.emit(f"Param mismatch ({tag_name}): wrote {value}, read {actual}")
                        return False
            return True

        if self._transport is None:
            self._force_reconnect = True
            return False
        resolved = self._resolve_live_tag(tag_name)
        t0 = time.monotonic()
        try:
            self._transport.write_tag(resolved, value)
            dt_ms = (time.monotonic() - t0) * 1000.0
            status_suffix = ""
            ok = True
            if tag_name in self._verified_param_tags:
                actual = self._transport.read_tag(resolved)
                if not _param_values_match(value, actual):
                    status_suffix = f" [MISMATCH: plc={actual!r}]"
                    log.warning("Parameter readback mismatch (%s): wrote %s, read %s", tag_name, value, actual)
                    self.param_write_mismatch.emit(tag_name, value, actual)
                    self.log_message.emit(f"Param mismatch ({tag_name}): wrote {value}, read {actual}")
                    ok = False
                else:
                    status_suffix = " [confirmed]"
            elif tag_name.lower() in self._toggle_verify_tags:
                actual = self._transport.read_tag(resolved)
                if bool(actual) != bool(value):
                    status_suffix = f" [MISMATCH: plc={actual!r}]"
                    log.warning(
                        "Toggle write did not stick (%s): wrote %s, PLC read back %s",
                        resolved,
                        value,
                        actual,
                    )
                    self.log_message.emit(
                        f"Toggle write did not stick ({resolved}): wrote {value}, PLC read back {actual}"
                    )
                else:
                    status_suffix = " [confirmed]"
            cmd_log.info("WRITE %s (plc=%s) = %r (%.1f ms)%s", tag_name, resolved, value, dt_ms, status_suffix)
            return ok
        except Exception as exc:
            if self._transport is None or not getattr(self._transport, "is_connected", lambda: True)():
                self._force_reconnect = True
            cmd_log.error("WRITE FAILED %s (plc=%s) = %r: %s", tag_name, resolved, value, exc)
            self.log_message.emit(f"Write failed ({tag_name}): {exc}")
            return False

    def _resolve_live_tag(self, tag_name: str) -> str:
        """Resolve a tag name case-insensitively against the connected PLC dictionary."""
        return self._canonical_tags.get(tag_name.lower(), tag_name)

    def _populate_canonical_tags(self, transport: PlcTransport) -> None:
        try:
            names = transport.list_user_variables()
        except Exception:
            names = []
        self._canonical_tags = {str(n).lower(): str(n) for n in names if not str(n).startswith("_")}

    def _connect_live(self) -> bool:
        try:
            transport = create_transport(self.connection_backend)
        except Exception as exc:
            self.log_message.emit(f"Transport '{self.connection_backend}' unavailable: {exc}")
            return False

        t0 = time.monotonic()
        log.info(
            "Connecting to NJ301 at %s (backend=%s, profile=%s, axis=%s)...",
            self.ip_address,
            self.connection_backend,
            self.tag_profile,
            self._active_axis_id,
        )
        try:
            if getattr(transport, "backend_name", "") == "native_cip":
                transport.connect(
                    self.ip_address,
                    connect_timeout=self.LIVE_CONNECT_TIMEOUT_S,
                    reply_timeout=self.LIVE_REPLY_TIMEOUT_S,
                    should_abort=lambda: not self._running,
                )
            else:
                transport.connect(
                    self.ip_address,
                    connect_timeout=self.LIVE_CONNECT_TIMEOUT_S,
                    reply_timeout=self.LIVE_REPLY_TIMEOUT_S,
                )
            self._populate_canonical_tags(transport)
            remapped = {
                t_name: self._resolve_live_tag(t_name)
                for t_name in self.tags.values()
                if self._resolve_live_tag(t_name) != t_name
            }
            log.info(
                "CIP session ready for %s via %s in %.0f ms (%d published user tags, %d case-remapped: %s)",
                self.ip_address,
                transport.backend_name,
                (time.monotonic() - t0) * 1000.0,
                len(self._canonical_tags),
                len(remapped),
                remapped or "none",
            )
            self._transport = transport
            self._missing_optional_tags.clear()
            if self._canonical_tags:
                for key in OPTIONAL_READ_KEYS:
                    t_opt = self.tags[key]
                    if t_opt.lower() not in self._canonical_tags:
                        self._missing_optional_tags.add(t_opt)
                for extra_opt in (ESTOP_STATUS_TAG, FOLLOW_ERR_TAG):
                    if extra_opt.lower() not in self._canonical_tags:
                        self._missing_optional_tags.add(extra_opt)
                self._heartbeat_enabled = self.tags["heartbeat"].lower() in self._canonical_tags
            else:
                self._heartbeat_enabled = True
            self._heartbeat_fail_count = 0
            self._force_reconnect = False
            self._live_poll_count = 0
            self._stagger_cursor = 0
            self._cached_slow_tags.clear()
            self._inactive_axes_live_raw.clear()
            self._inactive_axis_cursor = 0
            self._last_logged_state.clear()
            self._poll_ms_total = 0.0
            self._poll_samples = 0
            self._last_slow_poll_warn = 0.0
            self._clear_motion_commands()
            return True
        except ImportError as exc:
            self.log_message.emit(
                f"Optional aphyt library not installed (install requirements-aphyt.txt or switch to Native Sync CIP): {exc}"
            )
            return False
        except Exception as exc:
            log.error("PLC connection error (%s): %s", self.ip_address, exc)
            self.log_message.emit(f"PLC connection error ({self.ip_address}): {exc}")
            try:
                transport.close()
            except Exception as exc:
                log.debug("Transport close after connect error ignored: %s", exc)
            self._transport = None
            self._live_poll_count = 0
            self._stagger_cursor = 0
            self._cached_slow_tags.clear()
            return False

    def _read_staggered_tag(self, key: str | None, tag: str) -> tuple[bool, Any]:
        """Read a single staggered tag, preserving safety-critical error handling."""
        assert self._transport is not None
        try:
            val = self._transport.read_tag(self._resolve_live_tag(tag))
            self._cached_slow_tags[tag] = val
            return True, val
        except Exception as exc:
            if (
                key is not None
                and self._canonical_tags
                and tag.lower() in self._canonical_tags
                and key in SAFETY_CRITICAL_READ_KEYS
            ):
                self.log_message.emit(f"Safety tag read error ({tag}): {exc}")
                return False, None
            if isinstance(exc, TagNotFoundError):
                self._missing_optional_tags.add(tag)
                if key is not None:
                    self.log_message.emit(f"Optional PLC tag not published: {tag}")
            else:
                log.debug("Transient read error for optional tag %s: %s", tag, exc)
            return True, None

    def _active_axis_optional_tag(self, base_tag: str) -> str:
        pfx = str(self._axis_meta.get(self._active_axis_id, {}).get("tag_prefix", ""))
        return resolve_axis_optional_tag(base_tag, pfx)

    def _read_inactive_axes_live(self) -> None:
        """Poll summary telemetry for inactive configured axes in live mode."""
        if self._transport is None or len(self._axis_tags) <= 1 or not self._canonical_tags:
            return
        inactive_ids = [
            aid
            for aid, tmap in self._axis_tags.items()
            if aid != self._active_axis_id and tmap["act_pos"].lower() in self._canonical_tags
        ]
        if not inactive_ids:
            return

        if getattr(self._transport, "supports_batch_read", False):
            tag_pairs: list[tuple[str, str, str]] = []
            for aid in inactive_ids:
                tmap = self._axis_tags[aid]
                for key in CORE_READ_KEYS:
                    logical = tmap[key]
                    if logical.lower() in self._canonical_tags:
                        tag_pairs.append((aid, logical, self._resolve_live_tag(logical)))
            if not tag_pairs:
                return
            try:
                batch_vals = self._transport.read_tags([res for _, _, res in tag_pairs])
            except Exception:
                return
            for aid, logical, resolved in tag_pairs:
                if resolved in batch_vals:
                    self._inactive_axes_live_raw.setdefault(aid, {})[logical] = batch_vals[resolved]
            return

        aid = inactive_ids[self._inactive_axis_cursor % len(inactive_ids)]
        self._inactive_axis_cursor = (self._inactive_axis_cursor + 1) % len(inactive_ids)
        tmap = self._axis_tags[aid]
        ax_data = self._inactive_axes_live_raw.setdefault(aid, {})
        for key in CORE_READ_KEYS:
            logical = tmap[key]
            if logical.lower() not in self._canonical_tags:
                continue
            try:
                ax_data[logical] = self._transport.read_tag(self._resolve_live_tag(logical))
            except Exception:
                break

    def _read_live_tags_batched(self) -> dict[str, Any] | None:
        """Read all active tags via ``PlcTransport.read_tags()`` batching."""
        assert self._transport is not None
        data: dict[str, Any] = {}
        core_pairs = [(self.tags[k], self._resolve_live_tag(self.tags[k])) for k in CORE_READ_KEYS]
        try:
            core_vals = self._transport.read_tags([res for _, res in core_pairs])
            for logical_tag, resolved in core_pairs:
                if resolved not in core_vals:
                    raise KeyError(f"Missing core tag {resolved} in batch response")
                data[logical_tag] = core_vals[resolved]
        except Exception as exc:
            self.log_message.emit(f"Tag read error: {exc}")
            return None

        opt_pairs: list[tuple[str | None, str, str, bool]] = []
        seen_logical: set[str] = set()
        for key in (*CRITICAL_OPTIONAL_READ_KEYS, *STAGGERED_STATUS_READ_KEYS, *SLOW_DIAG_READ_KEYS):
            tag = self.tags[key]
            if tag in self._missing_optional_tags or tag in seen_logical:
                continue
            seen_logical.add(tag)
            is_safety = bool(
                self._canonical_tags and tag.lower() in self._canonical_tags and key in SAFETY_CRITICAL_READ_KEYS
            )
            opt_pairs.append((key, tag, self._resolve_live_tag(tag), is_safety))

        for tag in self._extra_read_tags:
            if tag in data or tag in self._missing_optional_tags or tag in seen_logical:
                continue
            seen_logical.add(tag)
            if not self._extra_tag_published(tag):
                self._missing_optional_tags.add(tag)
                self.log_message.emit(f"Custom PLC tag not published: {tag}")
                continue
            opt_pairs.append((None, tag, self._resolve_live_tag(tag), False))

        if ESTOP_STATUS_TAG not in data and ESTOP_STATUS_TAG not in self._missing_optional_tags:
            is_estop_safety = bool(self._canonical_tags and ESTOP_STATUS_TAG.lower() in self._canonical_tags)
            opt_pairs.append(("__estop__", ESTOP_STATUS_TAG, self._resolve_live_tag(ESTOP_STATUS_TAG), is_estop_safety))

        follow_err_tag = self._active_axis_optional_tag(FOLLOW_ERR_TAG)
        if follow_err_tag not in data and follow_err_tag not in self._missing_optional_tags:
            opt_pairs.append((None, follow_err_tag, self._resolve_live_tag(follow_err_tag), False))

        for opt_base in (G5_WARNING_TAG, CIA402_MODE_TAG, TORQUE_LIMIT_TAG):
            opt_tag = self._active_axis_optional_tag(opt_base)
            if (
                opt_tag not in data
                and opt_tag not in self._missing_optional_tags
                and self._canonical_tags
                and opt_tag.lower() in self._canonical_tags
            ):
                opt_pairs.append((None, opt_tag, self._resolve_live_tag(opt_tag), False))

        if opt_pairs:
            try:
                batch_vals = self._transport.read_tags([res for _, _, res, _ in opt_pairs])
            except TransportError as exc:
                if not self._canonical_tags:
                    self.log_message.emit(f"Optional tag batch transport error: {exc}")
                    return None
                batch_vals = {}
            except Exception:
                batch_vals = {}
            for key, logical_tag, resolved, is_safety in opt_pairs:
                if resolved in batch_vals:
                    data[logical_tag] = batch_vals[resolved]
                else:
                    try:
                        data[logical_tag] = self._transport.read_tag(resolved)
                    except Exception as exc:
                        if is_safety:
                            prefix = "E-Stop" if key == "__estop__" else "Safety"
                            self.log_message.emit(f"{prefix} tag read error ({logical_tag}): {exc}")
                            return None
                        if isinstance(exc, TagNotFoundError):
                            self._missing_optional_tags.add(logical_tag)
                            if key is not None:
                                self.log_message.emit(f"Optional PLC tag not published: {logical_tag}")
                        else:
                            log.debug("Transient batched fallback read error for %s: %s", logical_tag, exc)

        self._read_inactive_axes_live()
        self._live_poll_count += 1
        return data

    def _read_live_tags(self) -> dict[str, Any] | None:
        if self._transport is None:
            return None

        if getattr(self._transport, "supports_batch_read", False):
            return self._read_live_tags_batched()

        data: dict[str, Any] = {}
        try:
            for key in CORE_READ_KEYS:
                tag = self.tags[key]
                data[tag] = self._transport.read_tag(self._resolve_live_tag(tag))
        except Exception as exc:
            self.log_message.emit(f"Tag read error: {exc}")
            return None

        for key in CRITICAL_OPTIONAL_READ_KEYS:
            tag = self.tags[key]
            if tag in self._missing_optional_tags:
                continue
            try:
                data[tag] = self._transport.read_tag(self._resolve_live_tag(tag))
            except Exception as exc:
                if self._canonical_tags and tag.lower() in self._canonical_tags and key in SAFETY_CRITICAL_READ_KEYS:
                    self.log_message.emit(f"Safety tag read error ({tag}): {exc}")
                    return None
                if isinstance(exc, TagNotFoundError):
                    self._missing_optional_tags.add(tag)
                    self.log_message.emit(f"Optional PLC tag not published: {tag}")
                else:
                    log.debug("Transient read error for optional tag %s: %s", tag, exc)

        stagger_items: list[tuple[str | None, str]] = [
            (key, self.tags[key])
            for key in (*STAGGERED_STATUS_READ_KEYS, *SLOW_DIAG_READ_KEYS)
            if self.tags[key] not in self._missing_optional_tags
        ]
        follow_err_tag = self._active_axis_optional_tag(FOLLOW_ERR_TAG)
        if follow_err_tag not in self._missing_optional_tags:
            stagger_items.append((None, follow_err_tag))
        for opt_base in (G5_WARNING_TAG, CIA402_MODE_TAG, TORQUE_LIMIT_TAG):
            opt_tag = self._active_axis_optional_tag(opt_base)
            if (
                opt_tag not in self._missing_optional_tags
                and self._canonical_tags
                and opt_tag.lower() in self._canonical_tags
            ):
                stagger_items.append((None, opt_tag))

        if stagger_items:
            if self._live_poll_count == 0:
                selected_indices = set(range(len(stagger_items)))
            else:
                cursor = self._stagger_cursor % len(stagger_items)
                slice_count = min(SLOW_TAGS_PER_TICK, len(stagger_items))
                selected_indices = {(cursor + offset) % len(stagger_items) for offset in range(slice_count)}
                self._stagger_cursor = (cursor + slice_count) % len(stagger_items)

            for idx_item, (key, tag) in enumerate(stagger_items):
                if idx_item in selected_indices or tag not in self._cached_slow_tags:
                    ok, val = self._read_staggered_tag(key, tag)
                    if not ok:
                        return None
                    if tag not in self._missing_optional_tags:
                        data[tag] = val
                else:
                    data[tag] = self._cached_slow_tags[tag]

        for tag in self._extra_read_tags:
            if tag in data or tag in self._missing_optional_tags:
                continue
            if not self._extra_tag_published(tag):
                self._missing_optional_tags.add(tag)
                self.log_message.emit(f"Custom PLC tag not published: {tag}")
                continue
            try:
                data[tag] = self._transport.read_tag(self._resolve_live_tag(tag))
            except Exception as exc:
                if isinstance(exc, TagNotFoundError):
                    self._missing_optional_tags.add(tag)
                    self.log_message.emit(f"Custom PLC tag not published: {tag}")
                else:
                    log.debug("Transient read error for custom tag %s: %s", tag, exc)

        if ESTOP_STATUS_TAG not in data and ESTOP_STATUS_TAG not in self._missing_optional_tags:
            try:
                data[ESTOP_STATUS_TAG] = self._transport.read_tag(self._resolve_live_tag(ESTOP_STATUS_TAG))
            except Exception as exc:
                if self._canonical_tags and ESTOP_STATUS_TAG.lower() in self._canonical_tags:
                    self.log_message.emit(f"E-Stop tag read error ({ESTOP_STATUS_TAG}): {exc}")
                    return None
                if isinstance(exc, TagNotFoundError):
                    self._missing_optional_tags.add(ESTOP_STATUS_TAG)
                    self.log_message.emit(f"Optional PLC tag not published: {ESTOP_STATUS_TAG}")
                else:
                    log.debug("Transient read error for optional tag %s: %s", ESTOP_STATUS_TAG, exc)

        self._read_inactive_axes_live()
        self._live_poll_count += 1
        return data

    def _safe_shutdown_outputs(self) -> None:
        """Ensure all momentary motion commands are cleared on disconnect/exit."""
        self._clear_all_axes_momentary_commands()

    def _disconnect_live(self) -> None:
        self._live_sdo_status_by_node.clear()
        if self._transport is None:
            return
        try:
            self._transport.close()
        except Exception as exc:
            log.debug("Transport close on disconnect ignored: %s", exc)
        if self._poll_samples > 0:
            avg_ms = self._poll_ms_total / self._poll_samples
            log.info(
                "Disconnected from %s (polls=%d, avg_poll=%.1f ms)",
                self.ip_address,
                self._poll_samples,
                avg_ms,
            )
        else:
            log.info("Disconnected from %s", self.ip_address)
        self._transport = None
        self._live_poll_count = 0
        self._stagger_cursor = 0
        self._cached_slow_tags.clear()
        self._inactive_axes_live_raw.clear()
        self._inactive_axis_cursor = 0
        self._last_logged_state.clear()
        self._poll_ms_total = 0.0
        self._poll_samples = 0

    def _log_live_state_transitions(self, snap: TelemetrySnapshot) -> None:
        """Record slow-poll warnings and PLC interlock/status edge transitions."""
        self._poll_ms_total += float(snap.poll_ms)
        self._poll_samples += 1
        now = time.monotonic()
        if snap.poll_ms > 250.0 and (now - self._last_slow_poll_warn) >= 30.0:
            self._last_slow_poll_warn = now
            avg_ms = self._poll_ms_total / max(1, self._poll_samples)
            log.warning(
                "Slow live CIP poll: %.1f ms (avg %.1f ms over %d polls)",
                snap.poll_ms,
                avg_ms,
                self._poll_samples,
            )

        state = {
            "mc_en": bool(snap.mc_en),
            "startpg": bool(snap.startpg),
            "lock1": bool(snap.lock1),
            "servo_on": bool(snap.servo_on),
            "homed": bool(snap.homed),
            "drv_ready": bool(snap.drv_ready),
            "drv_main_pwr": bool(snap.drv_main_pwr),
            "axis_error": bool(snap.axis_error),
            "drive_fault": bool(snap.drive_fault),
            "error_id": int(snap.error_id),
            "estop_active": bool(snap.estop_active),
            "wd_trip": bool(snap.wd_trip),
            "travel_blocked": bool(snap.travel_blocked),
            "home_done": bool(snap.home_done),
            "move_done": bool(snap.move_done),
        }
        if not self._last_logged_state:
            self._last_logged_state = state
            summary = ", ".join(f"{k}={v}" for k, v in state.items())
            log.info("Initial live PLC state: %s", summary)
            return

        diffs = [
            f"{k}: {self._last_logged_state[k]} -> {v}"
            for k, v in state.items()
            if self._last_logged_state.get(k) != v
        ]
        if diffs:
            self._last_logged_state = state
            log.info("PLC state change: %s", ", ".join(diffs))

    def _build_snapshot(self, raw: dict[str, Any], poll_ms: float) -> TelemetrySnapshot:
        t_map = self.tags
        axis_error = bool(raw.get(t_map["sts_axis_error"], False))
        drive_fault = bool(raw.get(t_map["sts_drive_fault"], False))
        error_id = _cip_to_int(raw.get(t_map["sts_error_id"], 0))
        estop_active = bool(raw.get(ESTOP_STATUS_TAG, False))

        if estop_active:
            fault_msg = t("fault.estop")
        else:
            fault_msg = format_fault_banner(axis_error, drive_fault, error_id)

        if self.sim_mode and self._simulator is not None:
            with self._sim_lock:
                all_axes_status = self._simulator.read_all_axes_summary()
                active_warning = self._simulator.active_sim._active_warning
                cia402_mode = int(self._simulator.active_sim._sdo_store.get((0x6061, 0), 8))
                torque_limit_active = self._simulator.active_sim._torque_limited
                follow_err = self._simulator.active_sim._follow_err
                din_60fd = None
                ok_din, val_din, _ = self._simulator.read_sdo(0x60FD, 0)
                if ok_din:
                    din_60fd = val_din
                sto_known = din_60fd is not None
                sto_age_s: float | None = 0.0 if sto_known else None
                sto_from_60fd = self._sto_from_digital_inputs(din_60fd) if sto_known else False
        else:
            all_axes_status = {
                self._active_axis_id: {
                    "pos": float(raw.get(t_map["act_pos"], 0.0) or 0.0),
                    "vel": float(raw.get(t_map["act_vel"], 0.0) or 0.0),
                    "torque": float(raw.get(t_map["act_torque"], 0.0) or 0.0),
                    "servo_on": bool(raw.get(t_map["sts_servo_on"], False)),
                    "homed": bool(raw.get(t_map["sts_homed"], False)),
                    "busy": bool(raw.get(t_map["sts_busy"], False)),
                    "fault": axis_error or drive_fault or error_id != 0 or estop_active,
                    "error_id": error_id,
                }
            }
            for aid, ax_tmap in self._axis_tags.items():
                if aid == self._active_axis_id:
                    continue
                ax_raw = self._inactive_axes_live_raw.get(aid)
                if not ax_raw:
                    continue
                ax_err = bool(ax_raw.get(ax_tmap["sts_axis_error"], False))
                ax_drv_flt = bool(ax_raw.get(ax_tmap["sts_drive_fault"], False))
                ax_err_id = _cip_to_int(ax_raw.get(ax_tmap["sts_error_id"], 0))
                all_axes_status[aid] = {
                    "pos": float(ax_raw.get(ax_tmap["act_pos"], 0.0) or 0.0),
                    "vel": float(ax_raw.get(ax_tmap["act_vel"], 0.0) or 0.0),
                    "torque": float(ax_raw.get(ax_tmap["act_torque"], 0.0) or 0.0),
                    "servo_on": bool(ax_raw.get(ax_tmap["sts_servo_on"], False)),
                    "homed": bool(ax_raw.get(ax_tmap["sts_homed"], False)),
                    "busy": bool(ax_raw.get(ax_tmap["sts_busy"], False)),
                    "fault": ax_err or ax_drv_flt or ax_err_id != 0 or estop_active,
                    "error_id": ax_err_id,
                }
            active_node = int(self._axis_meta.get(self._active_axis_id, {}).get("ecat_node", 1) or 1)
            sdo_cached = self._live_sdo_status_by_node.get(active_node, {})
            warn_tag = self._active_axis_optional_tag(G5_WARNING_TAG)
            mode_tag = self._active_axis_optional_tag(CIA402_MODE_TAG)
            tlim_tag = self._active_axis_optional_tag(TORQUE_LIMIT_TAG)
            follow_tag = self._active_axis_optional_tag(FOLLOW_ERR_TAG)
            active_warning = _cip_to_int(raw.get(warn_tag, sdo_cached.get("active_warning", 0)))
            cia402_mode = _cip_to_int(raw.get(mode_tag, sdo_cached.get("cia402_mode", 8))) or 8
            torque_limit_active = bool(raw.get(tlim_tag, sdo_cached.get("torque_limit_active", False)))
            follow_err = float(raw.get(follow_tag, raw.get(FOLLOW_ERR_TAG, 0.0)) or 0.0)
            din_raw = sdo_cached.get("digital_inputs")
            din_ts = sdo_cached.get("digital_inputs_ts")
            sto_known = din_raw is not None and din_ts is not None
            sto_age_s = max(0.0, time.monotonic() - float(din_ts)) if sto_known else None
            sto_from_60fd = self._sto_from_digital_inputs(din_raw) if sto_known else False

        servo_on = bool(raw.get(t_map["sts_servo_on"], False))
        self._last_servo_on = servo_on
        return TelemetrySnapshot(
            timestamp=time.monotonic(),
            actual_pos=float(raw.get(t_map["act_pos"], 0.0) or 0.0),
            actual_vel=float(raw.get(t_map["act_vel"], 0.0) or 0.0),
            actual_torque=float(raw.get(t_map["act_torque"], 0.0) or 0.0),
            servo_on=servo_on,
            homed=bool(raw.get(t_map["sts_homed"], False)),
            busy=bool(raw.get(t_map["sts_busy"], False)),
            axis_error=axis_error,
            drive_fault=drive_fault,
            error_id=error_id,
            fault_message=fault_msg,
            poll_ms=poll_ms,
            mc_en=bool(raw.get(t_map["cmd_mc_en"], False)),
            startpg=bool(raw.get(t_map["cmd_start_pg"], False)),
            drv_ready=bool(raw.get(t_map["sts_drv_ready"], False)),
            plc_run=bool(raw.get(t_map["sts_plc_run"], False)),
            ecat_ok=bool(raw.get(t_map["sts_ecat_ok"], False)),
            drv_main_pwr=bool(raw.get(t_map["sts_drv_main_pwr"], False)),
            drv_pot=bool(raw.get(t_map["sts_drv_pot"], False)),
            drv_not=bool(raw.get(t_map["sts_drv_not"], False)),
            lock1=bool(raw.get(t_map["sts_lock1"], False)),
            pwr_busy=bool(raw.get(t_map["fb_pwr_busy"], False)),
            pwr_err=bool(raw.get(t_map["fb_pwr_err"], False)),
            pwr_err_id=_cip_to_int(raw.get(t_map["fb_pwr_errid"], 0)),
            home_done=bool(raw.get(t_map["fb_hm_done"], False)),
            home_busy=bool(raw.get(t_map["fb_hm_busy"], False)),
            home_aborted=bool(raw.get(t_map["fb_hm_ca"], False)),
            home_err=bool(raw.get(t_map["fb_hm_err"], False)),
            home_err_id=_cip_to_int(raw.get(t_map["fb_hm_errid"], 0)),
            move_done=bool(raw.get(t_map["fb_mv_done"], False)),
            move_busy=bool(raw.get(t_map["fb_mv_busy"], False)),
            move_active=bool(raw.get(t_map["fb_mv_actv"], False)),
            move_aborted=bool(raw.get(t_map["fb_mv_ca"], False)),
            move_err=bool(raw.get(t_map["fb_mv_err"], False)),
            move_err_id=_cip_to_int(raw.get(t_map["fb_mv_errid"], 0)),
            wd_trip=bool(raw.get(t_map["sts_wd_trip"], False)),
            travel_blocked=bool(raw.get(t_map["sts_travel_blocked"], False)),
            estop_active=estop_active,
            sto_active=estop_active or sto_from_60fd,
            sto_known=sto_known,
            sto_age_s=sto_age_s,
            active_warning=active_warning,
            cia402_mode=cia402_mode,
            torque_limit_active=torque_limit_active,
            follow_err=follow_err,
            custom_values={tag: raw.get(tag) for tag in self._extra_read_tags},
            axis_id=self._active_axis_id,
            all_axes_status=all_axes_status,
        )
