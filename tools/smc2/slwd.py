"""Sysmac Studio ``[SLWD ...]`` variable-table parser and patcher."""

from __future__ import annotations

from .models import Var


def is_slwd_text(text: str) -> bool:
    return text.lstrip().startswith("[SLWD ")


def _slwd_uses_kv_syntax(text: str) -> bool:
    for line in text.splitlines():
        if line.startswith("++") and "\tN=" in line:
            return True
        if line.startswith("+GN=") and "GVT=" in line:
            return True
    return False


def _parse_slwd_kv_line(line: str) -> dict[str, str]:
    tokens = line[2:].split("\t") if line.startswith("++") else line.split("\t")
    out: dict[str, str] = {}
    for tok in tokens:
        if "=" in tok:
            k, v = tok.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _parse_slwd_var_objects(text: str) -> tuple[str, list[Var]]:
    """Parse an ``[SLWD version=1.0]`` table into ``(primary_group, list[Var])``."""
    current_group = ""
    groups_seen: list[str] = []
    out: list[Var] = []
    pos = 0
    for raw_line in text.splitlines(keepends=True):
        line = raw_line.rstrip("\r\n")
        span = (pos, pos + len(line))
        pos += len(raw_line)
        if line.startswith("+GN="):
            current_group = line[4:].split("\t", 1)[0].strip()
            if current_group and current_group not in groups_seen:
                groups_seen.append(current_group)
            continue
        if not line or line.startswith(("[", "_", "+", ";")) and not line.startswith("++"):
            continue
        if line.startswith("++"):
            kv = _parse_slwd_kv_line(line)
            name = kv.get("N", "")
            dtype = kv.get("D", "")
            if not name or not dtype:
                continue
            grp = kv.get("G") or current_group
            pub = kv.get("NP") or kv.get("NPub") or "NoPublication"
            init = kv.get("IV", "")
            comment = kv.get("Com", "")
            is_ro = kv.get("RO", "") in ("1", "true", "TRUE")
            is_const = kv.get("Const", "") in ("1", "true", "TRUE")
            is_ret = kv.get("R", kv.get("Ret", "")) in ("1", "true", "TRUE")
            attrs: dict[str, str] = {
                "Name": name,
                "DataTypeName": dtype,
                "Address": kv.get("AT", ""),
                "InitialValue": init,
                "Comment": comment,
                "NetworkPublication": pub,
                "IsReadOnly": str(is_ro).lower(),
                "IsConstant": str(is_const).lower(),
                "Retained": str(is_ret).lower(),
                "Id": kv.get("Id", ""),
                "Group": grp,
            }
            out.append(
                Var(
                    name=name,
                    data_type=dtype,
                    publication=pub,
                    group=grp,
                    initial=init,
                    comment=comment,
                    is_system=name.startswith("_"),
                    span=span,
                    attrs=attrs,
                )
            )
            continue
        cols = line.split("\t")
        if len(cols) >= 2 and cols[0].strip():
            name = cols[0].strip()
            dtype = cols[1].strip()
            init = cols[2].strip() if len(cols) > 2 else ""
            pub = cols[6].strip() if len(cols) > 6 and cols[6].strip() else "NoPublication"
            comment = cols[7].strip() if len(cols) > 7 else ""
            attrs = {
                "Name": name,
                "DataTypeName": dtype,
                "InitialValue": init,
                "Comment": comment,
                "NetworkPublication": pub,
                "Group": current_group,
            }
            out.append(
                Var(
                    name=name,
                    data_type=dtype,
                    publication=pub,
                    group=current_group,
                    initial=init,
                    comment=comment,
                    is_system=name.startswith("_"),
                    span=span,
                    attrs=attrs,
                )
            )
    primary_group = "VAR_GLOBAL" if "VAR_GLOBAL" in groups_seen else (groups_seen[0] if groups_seen else "VAR")
    return primary_group, out


def parse_slwd_variables(text: str) -> list[dict[str, str]]:
    """Parse ``[SLWD version=1.0]`` variable tables (both ``++D=...`` KV and legacy TSV rows)."""
    _primary, vars_list = _parse_slwd_var_objects(text)
    return [
        {
            "Name": v.name,
            "Data Type": v.data_type,
            "Initial Value": v.initial,
            "Network Publish": v.publication,
            "Comment": v.comment,
            "Group": v.group,
        }
        for v in vars_list
    ]


def patch_slwd_variables(
    text: str,
    group_name: str,
    vars_to_add: list[dict[str, str]],
    *,
    update: bool = False,
) -> str:
    """Append (or update when ``update=True``) variables in ``+GN=<group_name>`` of an ``[SLWD version=1.0]`` file."""
    existing = {v["Name"].lower() for v in parse_slwd_variables(text)}
    lines = text.splitlines()
    nl = "\r\n" if "\r\n" in text else "\n"
    use_kv = _slwd_uses_kv_syntax(text)

    def _format_slwd_row(row: dict[str, str]) -> str:
        name = row["Name"]
        dtype = row["Data Type"]
        init = row.get("Initial Value", "")
        pub = row.get("Network Publish", "NoPublication")
        comment = row.get("Comment", "")
        if use_kv:
            parts = [f"++D={dtype}", f"N={name}"]
            if row.get("Address"):
                parts.append(f"AT={row['Address']}")
            if init:
                parts.append(f"IV={init}")
            if row.get("ReadOnly"):
                parts.append("RO=1")
            if row.get("Constant"):
                parts.append("Const=1")
            if pub and pub != "NoPublication":
                parts.append(f"NP={pub}")
            if comment:
                parts.append(f"Com={comment}")
            parts.append(f"G={group_name}")
            return "\t".join(parts)
        return f"{name}\t{dtype}\t{init}\t\tFALSE\tFALSE\t{pub}\t{comment}"

    rows_by_lower = {r["Name"].lower(): r for r in vars_to_add}
    if update:
        current_group = ""
        for idx, ln in enumerate(lines):
            if ln.startswith("+GN="):
                current_group = ln[4:].split("\t", 1)[0].strip()
                continue
            if not ln or (ln.startswith(("[", "_", "+", ";")) and not ln.startswith("++")):
                continue
            if current_group != group_name:
                continue
            if ln.startswith("++"):
                kv = _parse_slwd_kv_line(ln)
                key = kv.get("N", "").lower()
                if key in rows_by_lower:
                    row = rows_by_lower[key]
                    merged = dict(row)
                    merged.setdefault("Address", kv.get("AT", ""))
                    if kv.get("RO") == "1":
                        merged["ReadOnly"] = True
                    if kv.get("Const") == "1":
                        merged["Constant"] = True
                    lines[idx] = _format_slwd_row(merged)
                continue
            cols = ln.split("\t")
            key = cols[0].strip().lower()
            if key in rows_by_lower:
                row = rows_by_lower[key]
                while len(cols) < 8:
                    cols.append("")
                cols[0] = row["Name"]
                cols[1] = row["Data Type"]
                cols[2] = row.get("Initial Value", "")
                cols[6] = row.get("Network Publish", "NoPublication")
                cols[7] = row.get("Comment", "")
                lines[idx] = "\t".join(cols)

    new_lines: list[str] = []
    for row in vars_to_add:
        name = row["Name"]
        if name.lower() in existing:
            continue
        existing.add(name.lower())
        new_lines.append(_format_slwd_row(row))

    if not new_lines:
        return nl.join(lines) + nl if update else text

    target_hdr = f"+GN={group_name}"
    insert_idx: int | None = None
    in_group = False
    for idx, ln in enumerate(lines):
        if ln.startswith("+GN=") and ln[4:].split("\t", 1)[0].strip() == group_name:
            in_group = True
            insert_idx = idx + 1
            continue
        if in_group:
            if (ln.startswith("+GN=") or ln.startswith("_EN=")) and not ln.startswith("++"):
                insert_idx = idx
                break
            insert_idx = idx + 1

    if insert_idx is None:
        lines.append(target_hdr)
        lines.extend(new_lines)
    else:
        lines = lines[:insert_idx] + new_lines + lines[insert_idx:]
    return nl.join(lines) + nl


def remove_slwd_variables(
    text: str,
    group_name: str,
    names_to_remove: set[str],
) -> tuple[str, list[str]]:
    """Remove matching variables from ``+GN=<group_name>`` of an ``[SLWD version=1.0]`` file."""
    wanted = {n.lower() for n in names_to_remove}
    lines = text.splitlines()
    nl = "\r\n" if "\r\n" in text else "\n"
    current_group = ""
    kept: list[str] = []
    removed: list[str] = []
    for ln in lines:
        if ln.startswith("+GN="):
            current_group = ln[4:].split("\t", 1)[0].strip()
            kept.append(ln)
            continue
        if current_group == group_name and ln:
            if ln.startswith("++"):
                kv = _parse_slwd_kv_line(ln)
                var_name = kv.get("N", "")
                if var_name.lower() in wanted:
                    removed.append(var_name)
                    continue
            elif not ln.startswith(("[", "_", "+", ";")):
                cols = ln.split("\t")
                var_name = cols[0].strip()
                if var_name.lower() in wanted:
                    removed.append(var_name)
                    continue
        kept.append(ln)
    if not removed:
        return text, removed
    return nl.join(kept) + nl, removed
