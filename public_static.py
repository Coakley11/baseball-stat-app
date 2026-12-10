"""The files Baseball Explorer publishes from static/. Everything in that folder can be read by anyone.

A new public file is added to ``APPROVED`` in the commit that adds it, so it gets reviewed. The test suite and the GitHub check
fail on anything else. ``check_at_start`` does the same on the running server: it removes what two old diagnostics left there
before 2026-12-10 and reports, without touching it, any other unexpected file. File contents are never logged.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APPROVED = frozenset({
    "static/brand/dcbe_logo_128.png",
    "static/brand/dcbe_logo_512.png",
    "static/branding/DANIEL_SUITE_BRAND.md",
    "static/branding/ami_emblem_96.png",
    "static/branding/command_emblem_96.png",
    "static/branding/daniel_ai_suite.png",
    "static/branding/daniel_ai_suite_icon.svg",
    "static/s3_oob/.gitignore",
    "static/s3_oob/.gitkeep",
    "static/s3_oob/__repo_static_probe_v1.json",  # a fixed test file (cloud_runtime_fs_probe)
})
_OLD_DIAGNOSTICS = ("static/queue_state", "static/s3_oob")


def unexpected(root: Path = ROOT) -> list[str]:
    found = (p.relative_to(root).as_posix() for p in (root / "static").rglob("*") if p.is_file())
    return sorted(f for f in found if f not in APPROVED)


def remove_old_diagnostics(root: Path = ROOT) -> int:
    """Delete the .json files the old diagnostics wrote; approved files and everything else stay."""
    n = 0
    for name in unexpected(root):
        if name.rsplit("/", 1)[0] in _OLD_DIAGNOSTICS and name.endswith((".json", ".json.tmp")):
            (root / name).unlink(missing_ok=True)
            n += 1
    return n


@lru_cache(maxsize=1)
def check_at_start() -> tuple[int, int]:
    """Once per server process: (old diagnostic files removed, other unexpected files)."""
    log = logging.getLogger("public_static")
    try:
        removed, rest = remove_old_diagnostics(), unexpected()
    except OSError as exc:
        log.error("PUBLIC_STATIC check failed (%s)", type(exc).__name__)
        return 0, 0
    if removed or rest:
        log.error("PUBLIC_STATIC removed %d old diagnostic files; %d other unexpected files in static/", removed, len(rest))
    return removed, len(rest)
