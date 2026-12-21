"""Pure-Python PLC transport abstraction and backend factory for SoftHMI.

Decouples ``PlcWorker``, ``TagAuditDialog``, and ``tools/plc_tag_checker.py`` from
any specific EtherNet/IP CIP library so ``aphyt`` and ``NativeCipTransport`` can
be swapped seamlessly.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol, runtime_checkable

log = logging.getLogger(__name__)

BACKEND_APHYT = "aphyt"
BACKEND_NATIVE_CIP = "native_cip"
DEFAULT_BACKEND = BACKEND_NATIVE_CIP
VALID_BACKENDS: tuple[str, ...] = (BACKEND_NATIVE_CIP, BACKEND_APHYT)
BACKEND_LABELS: dict[str, str] = {
    BACKEND_NATIVE_CIP: "Native Sync CIP (Default, 0x0A Batch)",
    BACKEND_APHYT: "aphyt (Optional GPLv2 Extra)",
}


class TransportError(RuntimeError):
    """Raised when a PLC transport operation fails due to connection or protocol errors."""


class TagNotFoundError(TransportError):
    """Raised when a requested PLC tag does not exist or is not published."""


@runtime_checkable
class PlcTransport(Protocol):
    """Abstract synchronous PLC CIP transport interface."""

    backend_name: str
    supports_batch_read: bool

    def connect(self, ip: str, connect_timeout: float = 3.0, reply_timeout: float = 5.0) -> None:
        ...

    def close(self) -> None:
        ...

    def is_connected(self) -> bool:
        ...

    def refresh_variables(self) -> None:
        ...

    def list_user_variables(self) -> list[str]:
        ...

    def get_variable_types(self) -> dict[str, str]:
        ...

    def read_tag(self, name: str) -> Any:
        ...

    def read_tags(self, names: list[str]) -> dict[str, Any]:
        ...

    def write_tag(self, name: str, value: Any) -> None:
        ...


class AphytCipTransport:
    """Optional ``PlcTransport`` implementation wrapping ``aphyt.omron.NSeries``."""

    backend_name: str = BACKEND_APHYT
    supports_batch_read: bool = False

    def __init__(self, client: Any = None) -> None:
        self._eip: Any = client
        self._connected: bool = client is not None

    @classmethod
    def from_client(cls, client: Any) -> AphytCipTransport:
        """Wrap an existing (or mocked) ``aphyt`` client instance."""
        return cls(client=client)

    def connect(self, ip: str, connect_timeout: float = 3.0, reply_timeout: float = 5.0) -> None:
        from aphyt import omron

        from aphyt_patch import patch_aphyt_eip

        patch_aphyt_eip(connect_timeout=connect_timeout, reply_timeout=reply_timeout)
        eip_cls = getattr(omron, "NSeries", None) or omron.n_series.NSeriesEIP
        eip = eip_cls()
        try:
            try:
                eip.connect_explicit(ip, connection_timeout=connect_timeout)
            except TypeError:
                eip.connect_explicit(ip)
            if hasattr(eip, "register_session"):
                eip.register_session()
            if hasattr(eip, "update_variable_dictionary"):
                eip.update_variable_dictionary()
            self._eip = eip
            self._connected = True
        except Exception:
            if hasattr(eip, "unregister_session"):
                try:
                    eip.unregister_session()
                except Exception as exc:
                    log.debug("aphyt unregister_session on connect failure ignored: %s", exc)
            if hasattr(eip, "close_explicit"):
                try:
                    eip.close_explicit()
                except Exception as exc:
                    log.debug("aphyt close_explicit on connect failure ignored: %s", exc)
            self._eip = None
            self._connected = False
            raise

    def close(self) -> None:
        eip = self._eip
        self._eip = None
        self._connected = False
        if eip is None:
            return
        if hasattr(eip, "unregister_session"):
            try:
                eip.unregister_session()
            except Exception as exc:
                log.debug("aphyt unregister_session on close ignored: %s", exc)
        if hasattr(eip, "close_explicit"):
            try:
                eip.close_explicit()
            except Exception as exc:
                log.debug("aphyt close_explicit on close ignored: %s", exc)

    def is_connected(self) -> bool:
        return self._eip is not None and self._connected

    def refresh_variables(self) -> None:
        if self._eip is None:
            raise TransportError("AphytCipTransport is not connected.")
        if hasattr(self._eip, "update_variable_dictionary"):
            self._eip.update_variable_dictionary()

    def list_user_variables(self) -> list[str]:
        if self._eip is None:
            return []
        names: list[Any] = []
        if hasattr(self._eip, "user_variable_list"):
            try:
                names = list(self._eip.user_variable_list())
            except Exception:
                names = []
        if not names and hasattr(self._eip, "variable_list"):
            try:
                names = list(self._eip.variable_list())
            except Exception:
                names = []
        if not names:
            dispatcher = getattr(self._eip, "connected_cip_dispatcher", None)
            var_dict = getattr(dispatcher, "variables", None)
            if isinstance(var_dict, dict):
                names = list(var_dict.keys())
        return [str(n) for n in names if n]

    def get_variable_types(self) -> dict[str, str]:
        if self._eip is None:
            return {}
        var_dict = getattr(self._eip, "variable_dictionary", None)
        if not isinstance(var_dict, dict):
            return {}
        types: dict[str, str] = {}
        for name, entry in var_dict.items():
            dtype = str(getattr(entry, "data_type_name", "") or getattr(entry, "type", "") or "")
            if name and dtype:
                types[str(name)] = dtype
        return types

    def read_tag(self, name: str) -> Any:
        if not self.is_connected():
            raise TransportError("AphytCipTransport is not connected.")
        try:
            return self._eip.read_variable(name)
        except Exception as exc:
            # aphyt raises CIPException(status: bytes, extended_status: bytes); 0x04/0x05 mean
            # path segment error / destination unknown, i.e. the symbol is not published.
            status = getattr(exc, "status", None)
            if isinstance(status, (bytes, bytearray)) and len(status) == 1:
                status_code: int | None = status[0]
            elif isinstance(status, int) and not isinstance(status, bool):
                status_code = status
            else:
                status_code = None
            if type(exc).__name__ == "CIPException" and status_code in (0x04, 0x05):
                raise TagNotFoundError(f"Tag '{name}' is not published on the PLC.") from exc
            raise

    def read_tags(self, names: list[str]) -> dict[str, Any]:
        return {name: self.read_tag(name) for name in names}

    def write_tag(self, name: str, value: Any) -> None:
        if not self.is_connected():
            raise TransportError("AphytCipTransport is not connected.")
        self._eip.write_variable(name, value)


def create_transport(backend: str = DEFAULT_BACKEND) -> PlcTransport:
    """Instantiate a ``PlcTransport`` for the requested connection backend."""
    key = str(backend or DEFAULT_BACKEND).strip().lower()
    if key == BACKEND_APHYT:
        return AphytCipTransport()
    if key == BACKEND_NATIVE_CIP:
        try:
            from native_cip import NativeCipTransport
        except ImportError as exc:
            raise NotImplementedError("NativeCipTransport will be implemented in Phase 11.2/11.3.") from exc
        return NativeCipTransport()
    raise ValueError(f"Unknown PLC connection backend '{backend}'. Valid: {', '.join(VALID_BACKENDS)}")
