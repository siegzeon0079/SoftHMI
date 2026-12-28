"""CoE SDO mailbox, EtherCAT drive scanner, and 10F3 diagnosis history state machines for PlcWorker."""

from __future__ import annotations

import logging
import time
from typing import Any

from drive_scanner import DriveScanResult, build_scan_result
from g5_catalog import coe_byte_size, validate_sdo_write
from g5_decoders import DiagHistoryEntry, decode_diag_history_entry
from tag_profiles import SDO_MAILBOX_TAGS, SDO_STR_DATA_TAG, SDO_WRITE_MAILBOX_TAGS, _cip_to_int

log = logging.getLogger("softhmi.plc")


class SdoMailboxMixin:
    """Mixin providing CoE SDO read/write, drive scan, and 10F3 diagnostics steps for ``PlcWorker``."""

    def _reset_sdo_req(
        self,
        tag_key: str,
        *,
        mapping: dict[str, str] = SDO_MAILBOX_TAGS,
    ) -> None:
        """Reset an SDO request flag to False, logging any transport failure."""
        tag_name = mapping[tag_key]
        try:
            self._transport.write_tag(self._resolve_live_tag(tag_name), False)
        except Exception as exc:
            log.warning("Failed to reset SDO mailbox tag %s: %s", tag_name, exc)

    def _sdo_mailbox_busy(self, exclude: str = "") -> bool:
        """Return True if another SDO state machine currently owns the PLC mailbox."""
        if exclude != "read" and self._sdo_active is not None:
            return True
        if exclude != "write" and self._sdo_write_active is not None:
            return True
        if exclude != "scan" and self._drive_scan is not None:
            return True
        if exclude != "diag" and self._diag_req_active is not None:
            return True
        return False

    def _step_sdo_queue(self, now: float) -> None:
        """Process on-demand CoE SDO parameter reads (1-2/tick in sim, handshake in live)."""
        if self.sim_mode:
            if self._simulator is None or not self._sdo_queue:
                return
            for _ in range(min(2, len(self._sdo_queue))):
                _node_adr, item = self._sdo_queue.pop(0)
                idx = int(item["index"])
                sub = int(item.get("subindex", 0))
                with self._sim_lock:
                    ok, val, err = self._simulator.read_sdo(idx, sub)
                self.sdo_read_completed.emit(
                    {
                        "key": item["key"],
                        "index": idx,
                        "subindex": sub,
                        "ok": ok,
                        "value": val,
                        "error": err,
                    }
                )
            return

        if self._transport is None or self._sdo_mailbox_busy(exclude="read"):
            return

        if self._sdo_active is None:
            if not self._sdo_queue:
                return
            node_adr, item = self._sdo_queue.pop(0)
            idx = int(item["index"])
            sub = int(item.get("subindex", 0))
            try:
                self._transport.write_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["node_adr"]), int(node_adr))
                self._transport.write_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["index"]), idx)
                self._transport.write_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["subindex"]), sub)
                self._transport.write_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), True)
            except Exception as exc:
                msg = (
                    "HMI_SDO_* tags not published on PLC "
                    f"(import SDO_Mailbox_GlobalVariables.tsv & HMI_Interface.st Section 9): {exc}"
                )
                self.sdo_read_completed.emit(
                    {"key": item["key"], "index": idx, "subindex": sub, "ok": False, "value": None, "error": msg}
                )
                while self._sdo_queue:
                    _, rem = self._sdo_queue.pop(0)
                    self.sdo_read_completed.emit(
                        {
                            "key": rem["key"],
                            "index": int(rem["index"]),
                            "subindex": int(rem.get("subindex", 0)),
                            "ok": False,
                            "value": None,
                            "error": msg,
                        }
                    )
                return
            self._sdo_active = {"node_adr": node_adr, "item": item, "deadline": now + 5.0}
            return

        active = self._sdo_active
        item = active["item"]
        idx = int(item["index"])
        sub = int(item.get("subindex", 0))
        try:
            done = bool(self._transport.read_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["done"])))
            err = bool(self._transport.read_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["err"])))
        except Exception as exc:
            self._sdo_active = None
            self.sdo_read_completed.emit(
                {"key": item["key"], "index": idx, "subindex": sub, "ok": False, "value": None, "error": str(exc)}
            )
            return

        if done:
            try:
                data = self._transport.read_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["data"]))
            except Exception as exc:
                data = None
                self.sdo_read_completed.emit(
                    {"key": item["key"], "index": idx, "subindex": sub, "ok": False, "value": None, "error": str(exc)}
                )
            else:
                self.sdo_read_completed.emit(
                    {"key": item["key"], "index": idx, "subindex": sub, "ok": True, "value": data, "error": ""}
                )
                if idx in (0x6060, 0x6061) and data is not None and hasattr(self, "_live_sdo_status_by_node"):
                    self._live_sdo_status_by_node.setdefault(int(active["node_adr"]), {})["cia402_mode"] = _cip_to_int(data)
            self._reset_sdo_req("read_req")
            self._sdo_active = None
        elif err or now > active["deadline"]:
            self._reset_sdo_req("read_req")
            self._sdo_active = None
            self.sdo_read_completed.emit(
                {
                    "key": item["key"],
                    "index": idx,
                    "subindex": sub,
                    "ok": False,
                    "value": None,
                    "error": "EC_CoESDORead error" if err else "EC_CoESDORead timeout",
                }
            )

    def _step_drive_scan(self, now: float) -> None:
        """Advance non-blocking EtherCAT drive identity scan (sim or live CoE SDO)."""
        scan = self._drive_scan
        if scan is None:
            return
        try:
            self._step_drive_scan_inner(now, scan)
        except Exception as exc:
            log.exception("Unhandled error in drive scan step")
            self.log_message.emit(f"Drive scan error: {exc}")
            results = list(scan.get("results", []))
            self._drive_scan = None
            self.drive_scan_finished.emit(results)

    def _step_drive_scan_inner(self, now: float, scan: dict[str, Any]) -> None:
        nodes: list[int] = scan["nodes"]
        total: int = scan["total"]
        exp_serials: dict[int, int] = scan["expected_serials"]

        if self.sim_mode:
            if self._simulator is None:
                self._drive_scan = None
                self.drive_scan_finished.emit([])
                return
            for _ in range(4):
                if scan["idx"] >= total:
                    break
                node_adr = nodes[scan["idx"]]
                scan["idx"] += 1
                with self._sim_lock:
                    ok_vid, vid, _ = self._simulator.read_sdo(0x1018, 1, node_adr=node_adr)
                    if ok_vid and vid is not None:
                        _, pid, _ = self._simulator.read_sdo(0x1018, 2, node_adr=node_adr)
                        _, rev, _ = self._simulator.read_sdo(0x1018, 3, node_adr=node_adr)
                        _, ser, _ = self._simulator.read_sdo(0x1018, 4, node_adr=node_adr)
                        ok_name, name, _ = self._simulator.read_sdo(0x1008, 0, node_adr=node_adr)
                        ok_sw, sw, _ = self._simulator.read_sdo(0x100A, 0, node_adr=node_adr)
                        esm_state = self._simulator.get_sim_node_esm(node_adr)
                        scan["results"].append(
                            build_scan_result(
                                node_adr=node_adr,
                                vendor_id=_cip_to_int(vid),
                                product_code=_cip_to_int(pid),
                                revision=_cip_to_int(rev),
                                serial_number=_cip_to_int(ser),
                                device_name=str(name or "") if ok_name else "",
                                sw_version=str(sw or "") if ok_sw else "",
                                esm_state=esm_state,
                                expected_serial=exp_serials.get(node_adr),
                            )
                        )
                self.drive_scan_progress.emit(scan["idx"], total, node_adr)
            if scan["idx"] >= total:
                results: list[DriveScanResult] = list(scan["results"])
                self._drive_scan = None
                self.drive_scan_finished.emit(results)
            return

        if self._transport is None or self._sdo_mailbox_busy(exclude="scan"):
            return

        if scan["idx"] >= total:
            results = list(scan["results"])
            self._drive_scan = None
            self.drive_scan_finished.emit(results)
            return

        node_adr = nodes[scan["idx"]]
        probes: list[tuple[int, int, str, bool]] = [
            (0x1018, 1, "vendor", False),
            (0x1018, 2, "product", False),
            (0x1018, 3, "revision", False),
            (0x1018, 4, "serial", False),
        ]
        if SDO_STR_DATA_TAG not in self._missing_optional_tags:
            probes.extend(
                [
                    (0x1008, 0, "name", True),
                    (0x100A, 0, "sw", True),
                ]
            )

        active = scan["active"]
        if active is None:
            if scan["step_idx"] >= len(probes):
                nd = scan["node_data"]
                ecat_ok = True
                if "sts_ecat_ok" in self.tags:
                    try:
                        ecat_ok = bool(
                            self._transport.read_tag(self._resolve_live_tag(self.tags["sts_ecat_ok"]))
                        )
                    except Exception as exc:
                        log.debug("Failed to read sts_ecat_ok during drive scan: %s", exc)
                        ecat_ok = True
                scan["results"].append(
                    build_scan_result(
                        node_adr=node_adr,
                        vendor_id=_cip_to_int(nd.get("vendor", 0)),
                        product_code=_cip_to_int(nd.get("product", 0)),
                        revision=_cip_to_int(nd.get("revision", 0)),
                        serial_number=_cip_to_int(nd.get("serial", 0)),
                        device_name=str(nd.get("name", "") or ""),
                        sw_version=str(nd.get("sw", "") or ""),
                        esm_state="OP" if ecat_ok else "UNKNOWN",
                        expected_serial=exp_serials.get(node_adr),
                    )
                )
                scan["idx"] += 1
                scan["step_idx"] = 0
                scan["node_data"] = {}
                self.drive_scan_progress.emit(scan["idx"], total, node_adr)
                if scan["idx"] >= total:
                    results = list(scan["results"])
                    self._drive_scan = None
                    self.drive_scan_finished.emit(results)
                return

            idx, sub, field_name, is_str = probes[scan["step_idx"]]
            try:
                self._transport.write_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["node_adr"]), int(node_adr))
                self._transport.write_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["index"]), idx)
                self._transport.write_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["subindex"]), sub)
                self._transport.write_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), True)
            except Exception as exc:
                self.log_message.emit(
                    "Drive scan aborted: HMI_SDO_* tags not published on PLC "
                    f"(import SDO_Mailbox_GlobalVariables.tsv & HMI_Interface.st Section 9): {exc}"
                )
                results = list(scan["results"])
                self._drive_scan = None
                self.drive_scan_finished.emit(results)
                return

            scan["active"] = {
                "field": field_name,
                "is_str": is_str,
                "deadline": now + 0.6,
            }
            return

        try:
            done = bool(self._transport.read_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["done"])))
            err = bool(self._transport.read_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["err"])))
        except Exception as exc:
            self.log_message.emit(f"Drive scan read error on node {node_adr}: {exc}")
            scan["active"] = None
            scan["idx"] += 1
            scan["step_idx"] = 0
            scan["node_data"] = {}
            self.drive_scan_progress.emit(scan["idx"], total, node_adr)
            return

        if done:
            field_name = active["field"]
            if active["is_str"]:
                try:
                    val = self._transport.read_tag(self._resolve_live_tag(SDO_STR_DATA_TAG))
                except Exception as exc:
                    log.debug("Optional string SDO tag %s unavailable: %s", SDO_STR_DATA_TAG, exc)
                    self._missing_optional_tags.add(SDO_STR_DATA_TAG)
                    val = ""
                scan["node_data"][field_name] = str(val or "").strip()
            else:
                try:
                    val = self._transport.read_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["data"]))
                except Exception as exc:
                    log.debug("Failed to read SDO data during drive scan: %s", exc)
                    val = 0
                scan["node_data"][field_name] = _cip_to_int(val)
            self._reset_sdo_req("read_req")
            scan["active"] = None
            scan["step_idx"] += 1
        elif err or now > active["deadline"]:
            self._reset_sdo_req("read_req")
            field_name = active["field"]
            scan["active"] = None
            if field_name == "vendor":
                # No slave responded at this node; skip immediately to next node.
                scan["idx"] += 1
                scan["step_idx"] = 0
                scan["node_data"] = {}
                self.drive_scan_progress.emit(scan["idx"], total, node_adr)
                if scan["idx"] >= total:
                    results = list(scan["results"])
                    self._drive_scan = None
                    self.drive_scan_finished.emit(results)
            else:
                scan["step_idx"] += 1

    def _step_sdo_write_queue(self, now: float) -> None:
        """Process CoE SDO parameter writes with optional readback verification."""
        if self.sim_mode:
            if self._simulator is None or not self._sdo_write_queue:
                return
            for _ in range(min(2, len(self._sdo_write_queue))):
                node_adr, item = self._sdo_write_queue.pop(0)
                idx = int(item["index"])
                sub = int(item.get("subindex", 0))
                target_val = int(item["value"])
                verify = bool(item.get("verify", (idx, sub) not in ((0x1010, 1), (0x1011, 1), (0x4100, 0))))
                with self._sim_lock:
                    ok, _val, note = self._simulator.write_sdo(idx, sub, target_val, node_adr=node_adr)
                    if not ok:
                        self.sdo_write_result.emit(
                            {
                                "key": item["key"],
                                "node_adr": node_adr,
                                "index": idx,
                                "subindex": sub,
                                "value": target_val,
                                "ok": False,
                                "readback": None,
                                "readback_match": False,
                                "note": "",
                                "error": note,
                            }
                        )
                        continue
                    rb_val = None
                    rb_match = True
                    if verify:
                        rb_ok, rb_raw, _ = self._simulator.read_sdo(idx, sub)
                        if rb_ok and rb_raw is not None:
                            rb_val = rb_raw
                            if isinstance(rb_raw, (bytes, bytearray)):
                                rb_match = _cip_to_int(rb_raw) == int(target_val)
                            else:
                                try:
                                    rb_match = int(rb_raw) == int(target_val)
                                except (TypeError, ValueError):
                                    rb_match = str(rb_raw) == str(target_val)
                self.sdo_write_result.emit(
                    {
                        "key": item["key"],
                        "node_adr": node_adr,
                        "index": idx,
                        "subindex": sub,
                        "value": target_val,
                        "ok": True,
                        "readback": rb_val,
                        "readback_match": rb_match,
                        "note": note,
                        "error": "" if rb_match else f"Readback mismatch: wrote {target_val}, read {rb_val}",
                    }
                )
            return

        if self._transport is None or self._sdo_mailbox_busy(exclude="write"):
            return

        if self._sdo_write_active is None:
            while self._sdo_write_queue:
                node_adr, item = self._sdo_write_queue.pop(0)
                idx = int(item["index"])
                sub = int(item.get("subindex", 0))
                target_val = int(item["value"])
                verify = bool(item.get("verify", (idx, sub) not in ((0x1010, 1), (0x1011, 1), (0x4100, 0))))
                valid, reason = validate_sdo_write(
                    idx, sub, target_val, servo_on=self._last_servo_on, esm_state="OP"
                )
                if not valid:
                    self.sdo_write_result.emit(
                        {
                            "key": item["key"],
                            "node_adr": node_adr,
                            "index": idx,
                            "subindex": sub,
                            "value": target_val,
                            "ok": False,
                            "readback": None,
                            "readback_match": False,
                            "note": "",
                            "error": reason,
                        }
                    )
                    continue
                size_bytes = int(item.get("size") or coe_byte_size(idx, sub))
                try:
                    self._transport.write_tag(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["node_adr"]), int(node_adr))
                    self._transport.write_tag(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["index"]), idx)
                    self._transport.write_tag(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["subindex"]), sub)
                    self._transport.write_tag(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["data"]), target_val)
                    self._transport.write_tag(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["size"]), size_bytes)
                    self._transport.write_tag(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["write_req"]), True)
                except Exception as exc:
                    msg = (
                        "HMI_SDO_Write* tags not published on PLC "
                        f"(import SDO_Mailbox_GlobalVariables.tsv & HMI_Interface.st Section 9b): {exc}"
                    )
                    self.sdo_write_result.emit(
                        {
                            "key": item["key"],
                            "node_adr": node_adr,
                            "index": idx,
                            "subindex": sub,
                            "value": target_val,
                            "ok": False,
                            "readback": None,
                            "readback_match": False,
                            "note": "",
                            "error": msg,
                        }
                    )
                    while self._sdo_write_queue:
                        rem_node, rem = self._sdo_write_queue.pop(0)
                        self.sdo_write_result.emit(
                            {
                                "key": rem["key"],
                                "node_adr": rem_node,
                                "index": int(rem["index"]),
                                "subindex": int(rem.get("subindex", 0)),
                                "value": int(rem["value"]),
                                "ok": False,
                                "readback": None,
                                "readback_match": False,
                                "note": "",
                                "error": msg,
                            }
                        )
                    return
                timeout_s = 12.0 if (idx, sub) in ((0x1010, 1), (0x1011, 1)) else 2.5
                self._sdo_write_active = {
                    "node_adr": node_adr,
                    "item": item,
                    "verify": verify,
                    "phase": "write",
                    "deadline": now + timeout_s,
                }
                return
            return

        active = self._sdo_write_active
        item = active["item"]
        node_adr = int(active["node_adr"])
        idx = int(item["index"])
        sub = int(item.get("subindex", 0))
        target_val = int(item["value"])

        if active["phase"] == "write":
            try:
                done = bool(self._transport.read_tag(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["done"])))
                err = bool(self._transport.read_tag(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["err"])))
            except Exception as exc:
                self._sdo_write_active = None
                self.sdo_write_result.emit(
                    {
                        "key": item["key"],
                        "node_adr": node_adr,
                        "index": idx,
                        "subindex": sub,
                        "value": target_val,
                        "ok": False,
                        "readback": None,
                        "readback_match": False,
                        "note": "",
                        "error": str(exc),
                    }
                )
                return

            if done:
                self._reset_sdo_req("write_req", mapping=SDO_WRITE_MAILBOX_TAGS)
                if active["verify"]:
                    try:
                        self._transport.write_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), True)
                    except Exception as exc:
                        log.warning("Failed to trigger SDO readback verification: %s", exc)
                        self._sdo_write_active = None
                        self.sdo_write_result.emit(
                            {
                                "key": item["key"],
                                "node_adr": node_adr,
                                "index": idx,
                                "subindex": sub,
                                "value": target_val,
                                "ok": True,
                                "readback": None,
                                "readback_match": True,
                                "note": "Written (readback skipped)",
                                "error": "",
                            }
                        )
                        return
                    active["phase"] = "verify"
                    active["deadline"] = now + 2.0
                    return
                self._sdo_write_active = None
                self.sdo_write_result.emit(
                    {
                        "key": item["key"],
                        "node_adr": node_adr,
                        "index": idx,
                        "subindex": sub,
                        "value": target_val,
                        "ok": True,
                        "readback": None,
                        "readback_match": True,
                        "note": "Command accepted",
                        "error": "",
                    }
                )
            elif err or now > active["deadline"]:
                self._reset_sdo_req("write_req", mapping=SDO_WRITE_MAILBOX_TAGS)
                self._sdo_write_active = None
                self.sdo_write_result.emit(
                    {
                        "key": item["key"],
                        "node_adr": node_adr,
                        "index": idx,
                        "subindex": sub,
                        "value": target_val,
                        "ok": False,
                        "readback": None,
                        "readback_match": False,
                        "note": "",
                        "error": "EC_CoESDOWrite error" if err else "EC_CoESDOWrite timeout",
                    }
                )
            return

        # Phase == "verify"
        try:
            done = bool(self._transport.read_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["done"])))
            err = bool(self._transport.read_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["err"])))
        except Exception as exc:
            self._sdo_write_active = None
            self.sdo_write_result.emit(
                {
                    "key": item["key"],
                    "node_adr": node_adr,
                    "index": idx,
                    "subindex": sub,
                    "value": target_val,
                    "ok": True,
                    "readback": None,
                    "readback_match": False,
                    "note": "",
                    "error": f"Readback failed: {exc}",
                }
            )
            return

        if done:
            try:
                rb_data = self._transport.read_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["data"]))
                rb_int = _cip_to_int(rb_data)
            except Exception as exc:
                rb_data = None
                rb_match = False
                err_txt = f"Readback failed: {exc}"
            else:
                rb_match = rb_int == int(target_val)
                err_txt = "" if rb_match else f"Readback mismatch: wrote {target_val}, read {rb_data}"
            self._reset_sdo_req("read_req")
            self._sdo_write_active = None
            self.sdo_write_result.emit(
                {
                    "key": item["key"],
                    "node_adr": node_adr,
                    "index": idx,
                    "subindex": sub,
                    "value": target_val,
                    "ok": True,
                    "readback": rb_data,
                    "readback_match": rb_match,
                    "note": "",
                    "error": err_txt,
                }
            )
        elif err or now > active["deadline"]:
            self._reset_sdo_req("read_req")
            self._sdo_write_active = None
            self.sdo_write_result.emit(
                {
                    "key": item["key"],
                    "node_adr": node_adr,
                    "index": idx,
                    "subindex": sub,
                    "value": target_val,
                    "ok": True,
                    "readback": None,
                    "readback_match": False,
                    "note": "",
                    "error": "Readback error" if err else "Readback timeout",
                }
            )

    @staticmethod
    def _parse_int_sdo(val: Any) -> int:
        return _cip_to_int(val)

    def _step_diag_requests(self, now: float) -> None:
        """Process on-demand Drive I/O (6041/4000/60FD) and 10F3 Diagnosis History reads."""
        if self.sim_mode:
            if self._simulator is None or not self._diag_req_queue:
                return
            kind, node_adr = self._diag_req_queue.pop(0)
            with self._sim_lock:
                if kind == "io":
                    _, sw, _ = self._simulator.read_sdo(0x6041, 0)
                    _, sw1, _ = self._simulator.read_sdo(0x4000, 0)
                    _, din, _ = self._simulator.read_sdo(0x60FD, 0)
                    _, sysmac, _ = self._simulator.read_sdo(0x2002, 1)
                elif kind == "probe":
                    _, tp_func, _ = self._simulator.read_sdo(0x60B8, 0)
                    _, tp_sts, _ = self._simulator.read_sdo(0x60B9, 0)
                    _, tp1_pos, _ = self._simulator.read_sdo(0x60BA, 0)
                    _, tp1_neg, _ = self._simulator.read_sdo(0x60BB, 0)
                    _, tp2_pos, _ = self._simulator.read_sdo(0x60BC, 0)
                    _, tp2_neg, _ = self._simulator.read_sdo(0x60BD, 0)
                else:
                    _, err_603f, _ = self._simulator.read_sdo(0x603F, 0)
                    _, sub_4001, _ = self._simulator.read_sdo(0x4001, 0)
                    _, sysmac, _ = self._simulator.read_sdo(0x2002, 1)
                    _, newest, _ = self._simulator.read_sdo(0x10F3, 2)
                    entries: list[DiagHistoryEntry] = []
                    for slot, sub in enumerate(range(0x06, 0x14), start=1):
                        ok_e, raw_e, _ = self._simulator.read_sdo(0x10F3, sub)
                        if ok_e and raw_e:
                            entries.append(decode_diag_history_entry(slot, self._parse_int_sdo(raw_e)))
            if kind == "io":
                self.drive_io_updated.emit(
                    {
                        "node_adr": node_adr,
                        "statusword": self._parse_int_sdo(sw),
                        "statusword1": self._parse_int_sdo(sw1),
                        "digital_inputs": self._parse_int_sdo(din),
                        "sysmac_error": self._parse_int_sdo(sysmac),
                    }
                )
            elif kind == "probe":
                self.touch_probe_updated.emit(
                    {
                        "node_adr": node_adr,
                        "func": self._parse_int_sdo(tp_func),
                        "status": self._parse_int_sdo(tp_sts),
                        "tp1_pos": self._parse_int_sdo(tp1_pos),
                        "tp1_neg": self._parse_int_sdo(tp1_neg),
                        "tp2_pos": self._parse_int_sdo(tp2_pos),
                        "tp2_neg": self._parse_int_sdo(tp2_neg),
                    }
                )
            else:
                self.diag_history_loaded.emit(
                    {
                        "node_adr": node_adr,
                        "error_603f": self._parse_int_sdo(err_603f),
                        "sub_error_4001": self._parse_int_sdo(sub_4001),
                        "sysmac_error": self._parse_int_sdo(sysmac),
                        "newest_sub": self._parse_int_sdo(newest),
                        "entries": entries,
                    }
                )
            return

        if self._transport is None or self._sdo_mailbox_busy(exclude="diag"):
            return

        if self._diag_req_active is None:
            if not self._diag_req_queue:
                return
            kind, node_adr = self._diag_req_queue.pop(0)
            if kind == "io":
                probes = [
                    (0x6041, 0, "statusword"),
                    (0x4000, 0, "statusword1"),
                    (0x60FD, 0, "digital_inputs"),
                    (0x2002, 1, "sysmac_error"),
                ]
            elif kind == "probe":
                probes = [
                    (0x60B8, 0, "func"),
                    (0x60B9, 0, "status"),
                    (0x60BA, 0, "tp1_pos"),
                    (0x60BB, 0, "tp1_neg"),
                    (0x60BC, 0, "tp2_pos"),
                    (0x60BD, 0, "tp2_neg"),
                ]
            else:
                probes = [
                    (0x603F, 0, "error_603f"),
                    (0x4001, 0, "sub_error_4001"),
                    (0x2002, 1, "sysmac_error"),
                    (0x10F3, 2, "newest_sub"),
                ] + [(0x10F3, s, f"slot_{s - 5}") for s in range(0x06, 0x14)]
            self._diag_req_active = {
                "kind": kind,
                "node_adr": node_adr,
                "probes": probes,
                "step_idx": 0,
                "data": {},
                "waiting": False,
                "deadline": 0.0,
            }
            return

        act = self._diag_req_active
        probes = act["probes"]
        if not act["waiting"]:
            if act["step_idx"] >= len(probes):
                d = act["data"]
                errors = dict(act.get("errors", {}))
                if act["kind"] == "io":
                    sw_raw = d.get("statusword")
                    sw1_raw = d.get("statusword1")
                    din_raw = d.get("digital_inputs")
                    sysmac_raw = d.get("sysmac_error")
                    sw_val = None if sw_raw is None else self._parse_int_sdo(sw_raw)
                    sw1_val = None if sw1_raw is None else self._parse_int_sdo(sw1_raw)
                    din_val = None if din_raw is None else self._parse_int_sdo(din_raw)
                    sysmac_val = None if sysmac_raw is None else self._parse_int_sdo(sysmac_raw)
                    if hasattr(self, "_live_sdo_status_by_node"):
                        node_cache = self._live_sdo_status_by_node.setdefault(int(act["node_adr"]), {})
                        if sw1_val is not None:
                            node_cache["torque_limit_active"] = bool(sw1_val & (1 << 11))
                        if din_val is not None:
                            node_cache["digital_inputs"] = din_val
                            node_cache["digital_inputs_ts"] = time.monotonic()
                            node_cache["digital_inputs_error"] = None
                        else:
                            node_cache["digital_inputs_error"] = errors.get("digital_inputs", "unavailable")
                    self.drive_io_updated.emit(
                        {
                            "node_adr": act["node_adr"],
                            "statusword": sw_val,
                            "statusword1": sw1_val,
                            "digital_inputs": din_val,
                            "sysmac_error": sysmac_val,
                            "errors": errors,
                        }
                    )
                elif act["kind"] == "probe":
                    self.touch_probe_updated.emit(
                        {
                            "node_adr": act["node_adr"],
                            "func": None if d.get("func") is None else self._parse_int_sdo(d.get("func")),
                            "status": None if d.get("status") is None else self._parse_int_sdo(d.get("status")),
                            "tp1_pos": None if d.get("tp1_pos") is None else self._parse_int_sdo(d.get("tp1_pos")),
                            "tp1_neg": None if d.get("tp1_neg") is None else self._parse_int_sdo(d.get("tp1_neg")),
                            "tp2_pos": None if d.get("tp2_pos") is None else self._parse_int_sdo(d.get("tp2_pos")),
                            "tp2_neg": None if d.get("tp2_neg") is None else self._parse_int_sdo(d.get("tp2_neg")),
                            "errors": errors,
                        }
                    )
                else:
                    entries = []
                    for slot in range(1, 15):
                        slot_raw = d.get(f"slot_{slot}")
                        if slot_raw is None:
                            continue
                        raw_e = self._parse_int_sdo(slot_raw)
                        if raw_e:
                            entries.append(decode_diag_history_entry(slot, raw_e))
                    err_603f_raw = d.get("error_603f")
                    err_603f_val = None if err_603f_raw is None else self._parse_int_sdo(err_603f_raw)
                    sub_4001_raw = d.get("sub_error_4001")
                    sysmac_raw = d.get("sysmac_error")
                    newest_raw = d.get("newest_sub")
                    if err_603f_val is not None and hasattr(self, "_live_sdo_status_by_node"):
                        low_w = err_603f_val & 0xFF
                        self._live_sdo_status_by_node.setdefault(int(act["node_adr"]), {})["active_warning"] = (
                            low_w if 0xA0 <= low_w <= 0xB2 else 0
                        )
                    self.diag_history_loaded.emit(
                        {
                            "node_adr": act["node_adr"],
                            "error_603f": err_603f_val,
                            "sub_error_4001": None if sub_4001_raw is None else self._parse_int_sdo(sub_4001_raw),
                            "sysmac_error": None if sysmac_raw is None else self._parse_int_sdo(sysmac_raw),
                            "newest_sub": None if newest_raw is None else self._parse_int_sdo(newest_raw),
                            "entries": entries,
                            "errors": errors,
                        }
                    )
                self._diag_req_active = None
                return

            idx, sub, _key = probes[act["step_idx"]]
            try:
                self._transport.write_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["node_adr"]), int(act["node_adr"]))
                self._transport.write_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["index"]), idx)
                self._transport.write_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["subindex"]), sub)
                self._transport.write_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), True)
            except Exception as exc:
                self.log_message.emit(f"Drive diagnostics SDO read aborted: {exc}")
                self._diag_req_active = None
                return
            act["waiting"] = True
            act["deadline"] = now + 1.0
            return

        try:
            done = bool(self._transport.read_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["done"])))
            err = bool(self._transport.read_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["err"])))
        except Exception as exc:
            log.debug("Drive diagnostics SDO status poll failed: %s", exc)
            self._diag_req_active = None
            return

        if done:
            _idx, _sub, key = probes[act["step_idx"]]
            try:
                act["data"][key] = self._transport.read_tag(self._resolve_live_tag(SDO_MAILBOX_TAGS["data"]))
            except Exception as exc:
                log.debug("Drive diagnostics SDO data read failed for %s: %s", key, exc)
                act["data"][key] = None
                act.setdefault("errors", {})[key] = str(exc)
            self._reset_sdo_req("read_req")
            act["waiting"] = False
            act["step_idx"] += 1
        elif err or now > act["deadline"]:
            _idx, _sub, key = probes[act["step_idx"]]
            act["data"][key] = None
            act.setdefault("errors", {})[key] = "sdo_error" if err else "timeout"
            self._reset_sdo_req("read_req")
            act["waiting"] = False
            act["step_idx"] += 1
