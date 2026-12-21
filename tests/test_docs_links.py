"""Verify all relative Markdown file links resolve to existing files in the repository."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

ROOT_DIR = Path(__file__).resolve().parent.parent

_LINK_RE = re.compile(r"!?\[[^\]]*\]\((<[^>]+>|[^)\s]+)(?:\s+\"[^\"]*\")?\)")
_FENCE_RE = re.compile(r"^```")


def _iter_markdown_files() -> list[Path]:
    files: list[Path] = []
    for pat in ("README*.md", "CONTRIBUTING.md", "SECURITY.md", "THIRD_PARTY_NOTICES.md"):
        files.extend(ROOT_DIR.glob(pat))
    for sub in ("docs", "sysmac_plc", "tools"):
        sub_dir = ROOT_DIR / sub
        if sub_dir.is_dir():
            files.extend(sub_dir.glob("*.md"))
    return sorted(set(files))


def _strip_code_fences(text: str) -> str:
    out: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if _FENCE_RE.match(line.lstrip()):
            in_fence = not in_fence
            continue
        if not in_fence:
            out.append(line)
    return "\n".join(out)


def test_all_relative_markdown_links_resolve() -> None:
    broken: list[str] = []
    for md_path in _iter_markdown_files():
        text = _strip_code_fences(md_path.read_text(encoding="utf-8", errors="ignore"))
        for match in _LINK_RE.finditer(text):
            raw_target = match.group(1).strip()
            if raw_target.startswith("<") and raw_target.endswith(">"):
                raw_target = raw_target[1:-1].strip()
            if not raw_target or raw_target.startswith("#"):
                continue
            low = raw_target.lower()
            if low.startswith(("http://", "https://", "mailto:", "file://", "conversation://")):
                continue
            path_part = raw_target.split("#", 1)[0].split("?", 1)[0]
            if not path_part:
                continue
            rel = unquote(path_part)
            resolved = (md_path.parent / rel).resolve()
            if not resolved.exists():
                broken.append(f"{md_path.relative_to(ROOT_DIR)} -> {raw_target}")

    assert not broken, "Broken relative Markdown links:\n" + "\n".join(broken)
