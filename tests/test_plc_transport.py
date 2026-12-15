"""Tests for Phase 11.1: PlcTransport abstraction, AphytCipTransport, and PlcWorker transport seam."""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from native_cip import (
    CIP_BOOL,
    CIP_DINT,
    CIP_LREAL,
    CIP_UDINT,
    CIP_UINT,
    CIP_WORD,
    SVC_MULTIPLE_SERVICE_PACKET,
    NativeCipTransport,
)
from plc_transport import (
    BACKEND_APHYT,
    BACKEND_NATIVE_CIP,
    AphytCipTransport,
    PlcTransport,
    TransportError,
    create_transport,
)
from plc_worker import PlcWorker
from sdo_mailbox import SDO_MAILBOX_TAGS
from tag_profiles import DEFAULT_TAG_PROFILE, ESTOP_STATUS_TAG, FOLLOW_ERR_TAG, TAG_PROFILES
from tests.test_native_cip import MockNJ301CipServer


def test_create_transport_factory() -> None:
    t_aphyt = create_transport(BACKEND_APHYT)
    assert isinstance(t_aphyt, AphytCipTransport)
    assert isinstance(t_aphyt, PlcTransport)
    assert t_aphyt.backend_name == BACKEND_APHYT
    assert t_aphyt.supports_batch_read is False

    t_native = create_transport(BACKEND_NATIVE_CIP)
    assert isinstance(t_native, NativeCipTransport)
    assert isinstance(t_native, PlcTransport)
    assert t_native.backend_name == BACKEND_NATIVE_CIP
    assert t_native.supports_batch_read is True

    with pytest.raises(ValueError, match="Unknown PLC connection backend"):
        create_transport("modbus_invalid")


def test_aphyt_cip_transport_lifecycle_and_error_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []

    class _FakeNSeries:
        def __init__(self) -> None:
            self.variable_dictionary = {
                "HMI_Act_Pos": types.SimpleNamespace(data_type_name="LREAL"),
                "HMI_Heartbeat": types.SimpleNamespace(type="UDINT"),
            }
            self.tags: dict[str, Any] = {"HMI_Act_Pos": 123.5}

        def connect_explicit(self, ip: str, connection_timeout: float = 3.0) -> None:
            events.append(f"connect:{ip}:{connection_timeout}")

        def register_session(self) -> None:
            events.append("register")

        def update_variable_dictionary(self) -> None:
            events.append("refresh")

        def user_variable_list(self) -> list[str]:
            return ["HMI_Act_Pos", "HMI_Heartbeat"]

        def read_variable(self, name: str) -> Any:
            return self.tags[name]

        def write_variable(self, name: str, value: Any) -> None:
            self.tags[name] = value

        def unregister_session(self) -> None:
            events.append("unregister")

        def close_explicit(self) -> None:
            events.append("close")

    fake_omron = types.ModuleType("aphyt.omron")
    fake_omron.NSeries = _FakeNSeries
    fake_aphyt = types.ModuleType("aphyt")
    fake_aphyt.omron = fake_omron
    monkeypatch.setitem(sys.modules, "aphyt", fake_aphyt)
    monkeypatch.setitem(sys.modules, "aphyt.omron", fake_omron)
    monkeypatch.setattr("aphyt_patch.patch_aphyt_eip", lambda **kw: True)

    tr = AphytCipTransport()
    assert not tr.is_connected()
    with pytest.raises(TransportError):
        tr.read_tag("HMI_Act_Pos")

    tr.connect("192.168.250.1", connect_timeout=2.5, reply_timeout=4.0)
    assert tr.is_connected()
    assert tr.list_user_variables() == ["HMI_Act_Pos", "HMI_Heartbeat"]
    assert tr.get_variable_types() == {"HMI_Act_Pos": "LREAL", "HMI_Heartbeat": "UDINT"}
    assert tr.read_tag("HMI_Act_Pos") == 123.5
    assert tr.read_tags(["HMI_Act_Pos"]) == {"HMI_Act_Pos": 123.5}
    tr.write_tag("HMI_Heartbeat", 42)
    assert tr.read_tag("HMI_Heartbeat") == 42
    tr.refresh_variables()
    tr.close()
    assert not tr.is_connected()
    assert events == [
        "connect:192.168.250.1:2.5",
        "register",
        "refresh",
        "refresh",
        "unregister",
        "close",
    ]

    # Connect failure cleans up session & socket
    events.clear()

    class _FailDictNSeries(_FakeNSeries):
        def update_variable_dictionary(self) -> None:
            raise TimeoutError("CIP timeout")

    fake_omron.NSeries = _FailDictNSeries
    with pytest.raises(TimeoutError):
        tr.connect("192.168.250.1")
    assert not tr.is_connected()
    assert "unregister" in events and "close" in events


def test_plc_worker_batch_transport_and_legacy_eip_property() -> None:
    worker = PlcWorker("192.168.250.1", sim_mode=False)

    class _BatchTransport:
        backend_name = "fake_batch"
        supports_batch_read = True

        def __init__(self) -> None:
            self.batch_calls: list[list[str]] = []
            self.single_calls: list[str] = []
            self.writes: list[tuple[str, Any]] = []
            self.fail_core = False

        def connect(self, ip: str, connect_timeout: float = 3.0, reply_timeout: float = 5.0) -> None:
            pass

        def close(self) -> None:
            pass

        def is_connected(self) -> bool:
            return True

        def refresh_variables(self) -> None:
            pass

        def list_user_variables(self) -> list[str]:
            return list(worker.tags.values()) + ["HMI_Sts_EStop"]

        def get_variable_types(self) -> dict[str, str]:
            return {"HMI_Act_Pos": "LREAL"}

        def read_tag(self, name: str) -> Any:
            self.single_calls.append(name)
            return 0

        def read_tags(self, names: list[str]) -> dict[str, Any]:
            self.batch_calls.append(list(names))
            if self.fail_core:
                raise TransportError("link down")
            return {n: (123.0 if n == worker.tags["act_pos"] else 0) for n in names}

        def write_tag(self, name: str, value: Any) -> None:
            self.writes.append((name, value))

    bt = _BatchTransport()
    worker._transport = bt
    worker._canonical_tags = {v.lower(): v for v in bt.list_user_variables()}

    raw = worker._read_live_tags()
    assert raw is not None
    assert raw[worker.tags["act_pos"]] == 123.0
    assert len(bt.batch_calls) == 2  # 1 core batch + 1 optional/diag batch
    assert bt.single_calls == []

    # Core batch failure returns None to trigger reconnect
    bt.fail_core = True
    assert worker._read_live_tags() is None

    # Writes and symbol discovery route through _transport
    assert worker._write_single(worker.tags["cmd_stop"], True) is True
    worker._write_heartbeat()
    assert any(w[0] == worker.tags["cmd_stop"] and w[1] is True for w in bt.writes)
    assert any(w[0] == worker.tags["heartbeat"] for w in bt.writes)

    discovered: list[list[dict[str, Any]]] = []
    worker.symbols_discovered.connect(discovered.append)
    worker._emit_discovered_symbols()
    assert discovered and any(s["name"] == "HMI_Act_Pos" and s["type"] == "LREAL" for s in discovered[0])

    # Backwards-compatible _eip property wraps/unwraps raw clients
    class _LegacyFakeEip:
        def read_variable(self, name: str) -> Any:
            return 7

        def write_variable(self, name: str, value: Any) -> None:
            pass

    legacy = _LegacyFakeEip()
    worker._eip = legacy
    assert isinstance(worker._transport, AphytCipTransport)
    assert worker._eip is legacy
    worker._eip = None
    assert worker._transport is None



def _build_section0_mock_tags() -> dict[str, tuple[int, Any]]:
    profile = TAG_PROFILES[DEFAULT_TAG_PROFILE]
    tags: dict[str, tuple[int, Any]] = {}
    for key, plc_tag in profile.items():
        if key.startswith("param_"):
            tags[plc_tag] = (CIP_LREAL, 100.0)
        elif key.startswith("act_"):
            tags[plc_tag] = (CIP_LREAL, 12.5 if key == "act_pos" else 0.0)
        elif key == "sts_error_id":
            tags[plc_tag] = (CIP_WORD, 0)
        elif key == "heartbeat":
            tags[plc_tag] = (CIP_UDINT, 1)
        else:
            tags[plc_tag] = (CIP_BOOL, key in ("sts_drv_ready", "sts_ecat_ok", "sts_mc_ok"))
    tags[ESTOP_STATUS_TAG] = (CIP_BOOL, False)
    tags[FOLLOW_ERR_TAG] = (CIP_LREAL, 0.25)
    for k, plc_tag in SDO_MAILBOX_TAGS.items():
        if k in ("read_req", "read_done", "read_err", "write_req", "write_done", "write_err"):
            tags[plc_tag] = (CIP_BOOL, False)
        elif k in ("sdo_data", "sdo_write_data"):
            tags[plc_tag] = (CIP_DINT, 0)
        else:
            tags[plc_tag] = (CIP_UINT, 0)
    return tags


def test_plc_worker_end_to_end_with_native_cip_mock_server() -> None:
    mock_tags = _build_section0_mock_tags()
    with MockNJ301CipServer(mock_tags) as srv:
        worker = PlcWorker(
            f"127.0.0.1:{srv.port}",
            sim_mode=False,
            tag_profile=DEFAULT_TAG_PROFILE,
            connection_backend=BACKEND_NATIVE_CIP,
        )
        assert worker._connect_live() is True
        assert worker._transport is not None
        assert worker._transport.backend_name == BACKEND_NATIVE_CIP

        srv.request_counts.clear()
        raw = worker._read_live_tags()
        assert raw is not None
        assert raw[worker.tags["act_pos"]] == pytest.approx(12.5)
        assert raw[ESTOP_STATUS_TAG] is False
        assert raw[FOLLOW_ERR_TAG] == pytest.approx(0.25)
        assert srv.request_counts[SVC_MULTIPLE_SERVICE_PACKET] >= 2

        assert worker._write_single(worker.tags["param_target_vel"], 2500.0) is True
        assert srv.tags[worker.tags["param_target_vel"]][1] == pytest.approx(2500.0)

        worker._write_heartbeat()
        assert srv.tags[worker.tags["heartbeat"]][1] == 1

        discovered: list[list[dict[str, Any]]] = []
        worker.symbols_discovered.connect(discovered.append)
        worker._emit_discovered_symbols()
        assert discovered
        assert any(s["name"] == worker.tags["act_pos"] and s["type"] == "LREAL" for s in discovered[0])

        worker._disconnect_live()
        assert worker._transport is None


def test_config_connection_backend_persistence_and_validation(tmp_path: Path) -> None:
    from config_manager import DEFAULT_CONFIG, ConfigManager, _merge_config_dict

    assert DEFAULT_CONFIG["connection_backend"] == BACKEND_NATIVE_CIP
    assert _merge_config_dict({"connection_backend": "invalid"})["connection_backend"] == BACKEND_NATIVE_CIP
    assert _merge_config_dict({"connection_backend": "aphyt"})["connection_backend"] == BACKEND_APHYT

    cfg_path = tmp_path / "softhmi_config.json"
    cm = ConfigManager(cfg_path)
    cfg = cm.load()
    assert cfg["connection_backend"] == BACKEND_NATIVE_CIP
    cfg["connection_backend"] = BACKEND_APHYT
    cm.save(cfg)

    reloaded = cm.load()
    assert reloaded["connection_backend"] == BACKEND_APHYT

    bundle_path = tmp_path / "setup_bundle.json"
    cm.export_bundle(bundle_path, reloaded)
    imported = cm.import_bundle(bundle_path)
    assert imported["connection_backend"] == BACKEND_APHYT


def test_tag_audit_and_cli_checker_with_native_cip_mock_server() -> None:
    from tag_audit_dialog import run_tag_audit
    from tools.plc_tag_checker import run_live_check

    mock_tags = _build_section0_mock_tags()
    with MockNJ301CipServer(mock_tags) as srv:
        res = run_tag_audit(
            f"127.0.0.1:{srv.port}",
            DEFAULT_TAG_PROFILE,
            sim_mode=False,
            connection_backend=BACKEND_NATIVE_CIP,
        )
        assert res["ok"] is True
        assert res["backend"] == BACKEND_NATIVE_CIP
        assert len(res["missing"]) == 0
        assert len(res["present"]) == len(TAG_PROFILES[DEFAULT_TAG_PROFILE])

        rc = run_live_check(
            f"127.0.0.1:{srv.port}",
            DEFAULT_TAG_PROFILE,
            backend=BACKEND_NATIVE_CIP,
        )
        assert rc == 0

        # Remove one tag and confirm missing detection works
        srv.tags.pop(TAG_PROFILES[DEFAULT_TAG_PROFILE]["act_pos"], None)
        res_missing = run_tag_audit(
            f"127.0.0.1:{srv.port}",
            DEFAULT_TAG_PROFILE,
            sim_mode=False,
            connection_backend=BACKEND_NATIVE_CIP,
        )
        assert res_missing["ok"] is False
        assert any(k == "act_pos" for k, _ in res_missing["missing"])


def test_hmi_designer_connection_backend_selector(qapp: Any) -> None:
    from config_manager import DEFAULT_UI_CUSTOMIZATION
    from hmi_designer import HmiDesignerDialog

    dlg = HmiDesignerDialog(
        DEFAULT_UI_CUSTOMIZATION,
        {},
        connection_backend=BACKEND_NATIVE_CIP,
        is_connected=False,
    )
    assert dlg.get_connection_backend() == BACKEND_NATIVE_CIP
    assert dlg.cbo_connection_backend.isEnabled() is True

    dlg_conn = HmiDesignerDialog(
        DEFAULT_UI_CUSTOMIZATION,
        {},
        connection_backend=BACKEND_APHYT,
        is_connected=True,
    )
    assert dlg_conn.get_connection_backend() == BACKEND_APHYT
    assert dlg_conn.cbo_connection_backend.isEnabled() is False


def test_spec_and_release_script_include_native_cip() -> None:
    spec_text = (ROOT_DIR / "scripts" / "SoftHMI.spec").read_text(encoding="utf-8")
    assert '"plc_transport"' in spec_text
    assert '"native_cip"' in spec_text
    assert 'collect_submodules("aphyt")' not in spec_text
    assert '"aphyt"' in spec_text

    ps1_text = (ROOT_DIR / "scripts" / "package_release.ps1").read_text(encoding="utf-8")
    assert '"plc_transport.py"' in ps1_text
    assert '"native_cip.py"' in ps1_text

    assert (ROOT_DIR / "LICENSE").exists()
    assert (ROOT_DIR / "THIRD_PARTY_NOTICES.md").exists()
    assert (ROOT_DIR / "SECURITY.md").exists()
    assert (ROOT_DIR / "requirements-aphyt.txt").exists()
    req_text = (ROOT_DIR / "requirements.txt").read_text(encoding="utf-8")
    assert "aphyt" not in req_text.lower()
