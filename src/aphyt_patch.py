"""Runtime compatibility patch for upstream ``aphyt`` asyncio Lock & CIP timeouts.

Upstream ``aphyt.eip.eip.AsyncEIPConnectedCommandMixin`` has two issues on Python 3.12+:
1. It defines a class-level ``lock = asyncio.Lock()`` which raises
   ``RuntimeError: <asyncio.locks.Lock ...> is bound to a different event loop``
   whenever a second ``NSeries`` session runs on a new event loop (e.g. reconnect
   or Tag Audit).
2. ``connect_explicit()`` and ``stream_reader.readexactly()`` have no timeout,
   causing ``CONNECTING...`` to hang indefinitely if a PLC accepts TCP/RegisterSession
   but stops answering CIP ``SendRRData`` requests.
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import logging
import struct
from typing import Any

TESTED_APHYT_VERSIONS: tuple[str, ...] = ("0.1.30",)
log = logging.getLogger("softhmi.plc")


def _check_aphyt_version() -> str | None:
    """Return installed ``aphyt`` version and warn if it differs from tested releases."""
    try:
        ver = importlib.metadata.version("aphyt")
    except importlib.metadata.PackageNotFoundError:
        return None
    if ver not in TESTED_APHYT_VERSIONS:
        log.warning(
            "Untested aphyt version %s detected (tested: %s); verifying EIP patch compatibility.",
            ver,
            ", ".join(TESTED_APHYT_VERSIONS),
        )
    return ver


def _get_instance_lock(self: Any) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = getattr(self, "_softhmi_lock", None)
    lock_loop = getattr(self, "_softhmi_lock_loop", None)
    if lock is None or lock_loop is not loop:
        lock = asyncio.Lock()
        self._softhmi_lock = lock
        self._softhmi_lock_loop = loop
    return lock


def patch_aphyt_eip(connect_timeout: float = 3.0, reply_timeout: float = 5.0) -> bool:
    """Idempotently patch ``aphyt.eip.eip.AsyncEIPConnectedCommandMixin``."""
    try:
        from aphyt.eip import eip as eip_mod
    except ImportError:
        return False

    _check_aphyt_version()
    cls = eip_mod.AsyncEIPConnectedCommandMixin
    if not hasattr(cls, "connect_explicit") or not hasattr(cls, "get_response"):
        log.warning("aphyt AsyncEIPConnectedCommandMixin signature changed; skipping monkeypatch.")
        return False
    cls._softhmi_connect_timeout = float(connect_timeout)
    cls._softhmi_reply_timeout = float(reply_timeout)

    if getattr(cls, "_softhmi_patched", False):
        return True

    async def _patched_connect_explicit(self: Any, host: str, connection_timeout: float | None = None) -> None:
        eff_timeout = float(connection_timeout) if connection_timeout is not None else cls._softhmi_connect_timeout
        try:
            self.stream_reader, self.stream_writer = await asyncio.wait_for(
                asyncio.open_connection(host, self.explicit_message_port),
                timeout=eff_timeout,
            )
            self.host = host
            self.is_connected_explicit = True
        except (OSError, TimeoutError):
            self.is_connected_explicit = False
            writer = getattr(self, "stream_writer", None)
            if writer is not None:
                try:
                    writer.close()
                except Exception as exc:
                    log.debug("aphyt writer close on connect failure ignored: %s", exc)
                self.stream_writer = None
                self.stream_reader = None
            raise

    async def _patched_get_response(self: Any, eip_message: Any) -> Any:
        if eip_message.context_integer() in self.eip_responses.keys():
            return self.eip_responses.pop(eip_message.context_integer())

        timeout = cls._softhmi_reply_timeout
        max_busy_retries = 3
        for attempt in range(max_busy_retries + 1):
            if eip_message.context_integer() in self.eip_responses.keys():
                return self.eip_responses.pop(eip_message.context_integer())

            self.stream_writer.write(eip_message.bytes())
            await asyncio.wait_for(self.stream_writer.drain(), timeout=timeout)

            lock = _get_instance_lock(self)
            async with lock:
                try:
                    received_data = await asyncio.wait_for(self.stream_reader.readexactly(n=24), timeout=timeout)
                    payload_len = struct.unpack("<H", received_data[2:4])[0]
                    if payload_len:
                        received_data += await asyncio.wait_for(
                            self.stream_reader.readexactly(n=payload_len),
                            timeout=timeout,
                        )
                except TimeoutError as exc:
                    # Tear down stream so late/partial bytes cannot desynchronize future replies
                    self.is_connected_explicit = False
                    writer = getattr(self, "stream_writer", None)
                    if writer is not None:
                        try:
                            writer.close()
                        except Exception as close_exc:
                            log.debug("aphyt writer close on reply timeout ignored: %s", close_exc)
                    raise TimeoutError(
                        f"CIP reply timed out after {timeout:.1f}s "
                        "(verify NJ301 is in RUN mode and Sysmac transfer is complete)"
                    ) from exc

            length = struct.unpack("<H", received_data[2:4])[0] + 24
            received_eip_message = eip_mod.EIPMessage()
            received_eip_message.from_bytes(received_data[0:length])

            reply_command_specific_data = eip_mod.CommandSpecificData()
            reply_command_specific_data.from_bytes(received_eip_message.command_data)
            reply_packet = eip_mod.CommonPacketFormat([])
            reply_packet.from_bytes(reply_command_specific_data.encapsulated_packet)
            response = reply_packet.packets[1].bytes()
            reply_data_and_address_item = eip_mod.DataAndAddressItem("", b"")
            reply_data_and_address_item.from_bytes(response)
            cip_reply = eip_mod.CIPReply(reply_data_and_address_item.data)

            if cip_reply.general_status == b"\x02":
                # Resource unavailable — bounded backoff instead of unbounded recursion
                if attempt >= max_busy_retries:
                    raise eip_mod.CIPException(b"\x02", b"")
                await asyncio.sleep(0.03 * (attempt + 1))
                continue

            if received_eip_message.context_integer() == eip_message.context_integer():
                return received_eip_message
            self.eip_responses[received_eip_message.context_integer()] = received_eip_message

        raise eip_mod.CIPException(b"\x02", b"")

    cls.connect_explicit = _patched_connect_explicit
    cls.get_response = _patched_get_response
    cls._softhmi_patched = True
    return True
