"""Deterministic T10e tests for CIP reconnect edges, servo-off preservation, and bounded preemption."""

from __future__ import annotations

import os
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from axis_manager import default_axis_config
from plc_transport import TransportError
from plc_worker import PlcWorker


def _make_worker(sim_mode: bool = False) -> PlcWorker:
    axes = [default_axis_config(0).to_dict(), default_axis_config(1).to_dict()]
    return PlcWorker(
        ip_address="192.168.250.1",
        tag_profile="Test Ladder (Section0)",
        sim_mode=sim_mode,
        axes=axes,
        active_axis_id="MC_Axis000",
    )


def test_read_live_tags_batched_fails_on_optional_transport_error_with_empty_canonical() -> None:
    worker = _make_worker(sim_mode=False)
    worker._canonical_tags = {}

    transport = MagicMock()
    transport.supports_batch_read = True

    def fake_read_tags(names: list[str]) -> dict[str, object]:
        # First call is core batch; second call is optional batch
        if fake_read_tags.calls == 0:
            fake_read_tags.calls += 1
            return {name: 0 for name in names}
        raise TransportError("cable pulled during optional batch")

    fake_read_tags.calls = 0  # type: ignore[attr-defined]
    transport.read_tags.side_effect = fake_read_tags
    worker._transport = transport

    result = worker._read_live_tags_batched()
    assert result is None


def test_drain_write_queue_aborts_and_sets_force_reconnect_on_disconnected_transport() -> None:
    worker = _make_worker(sim_mode=False)
    transport = MagicMock()
    transport.is_connected.return_value = False
    transport.write_tag.side_effect = TransportError("socket closed")
    worker._transport = transport

    worker.enqueue_write("cmd_jog_fwd", True)
    worker.enqueue_write("param_target_pos", 123.0)
    worker._drain_write_queue()

    assert worker._force_reconnect is True
    assert transport.write_tag.call_count == 1
    assert not worker._write_queue.empty()


def test_servo_off_all_axes_preserved_and_applied_after_reconnect(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = _make_worker(sim_mode=False)
    worker._running = True
    applied: list[str] = []

    monkeypatch.setattr(worker, "_disconnect_live", lambda: None)
    monkeypatch.setattr(worker, "_sleep_stoppable", lambda _s: None)
    monkeypatch.setattr(worker, "_connect_live", lambda: True)
    monkeypatch.setattr(worker, "_handle_servo_off_all_axes", lambda: applied.append("servo_off_all"))

    worker.servo_off_all_axes()
    assert worker._reconnect_with_backoff() is True
    assert applied == ["servo_off_all"]
    assert worker._pending_servo_off_all is False


def test_emit_discovered_symbols_passes_should_abort_for_native_cip() -> None:
    worker = _make_worker(sim_mode=False)
    transport = MagicMock()
    transport.backend_name = "native_cip"
    transport.list_user_variables.return_value = ["TagA"]
    transport.get_variable_types.return_value = {"TagA": "BOOL"}
    worker._transport = transport

    worker._emit_discovered_symbols()

    transport.refresh_variables.assert_called_once()
    kwargs = transport.refresh_variables.call_args.kwargs
    assert "should_abort" in kwargs
    cb = kwargs["should_abort"]
    assert cb() is False

    worker.stop_all_axes()
    assert cb() is True


def test_connect_live_timeouts_fit_within_disconnect_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = _make_worker(sim_mode=False)
    seen: dict[str, object] = {}

    class _FakeNativeTransport:
        backend_name = "native_cip"

        def connect(self, ip: str, connect_timeout: float = 0.0, reply_timeout: float = 0.0, should_abort=None) -> None:
            seen["connect_timeout"] = connect_timeout
            seen["reply_timeout"] = reply_timeout
            seen["should_abort"] = should_abort

        def list_user_variables(self) -> list[str]:
            return []

    monkeypatch.setattr("plc_worker.create_transport", lambda _backend: _FakeNativeTransport())

    assert worker._connect_live() is True
    assert float(seen["connect_timeout"]) + float(seen["reply_timeout"]) + worker.SHUTDOWN_STOP_HOLD_S < 7.0
    assert callable(seen["should_abort"])
    assert seen["should_abort"]() is False
    worker.stop_worker()
    assert seen["should_abort"]() is True
