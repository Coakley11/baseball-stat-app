"""Everything in static/ is public once the app serves it, and the repository is public too: what lands there stays published.

Approach from Music's guard (cand/static-dir-guard-20261210). It fails when a file type nobody decided on appears, when a
served file holds something that looks like a credential or a personal address, and when the folder is missing (a guard that
checks nothing protects nothing). A new type is added to ALLOWED in the same commit as the file, so it gets reviewed.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVED = sorted(p for p in (ROOT / "static").rglob("*") if p.is_file() and p.name not in (".gitignore", ".gitkeep"))
ALLOWED = {".png", ".webp", ".svg", ".md"}
PROBE = "static/s3_oob/__repo_static_probe_v1.json"  # a fixed test file, read by cloud_runtime_fs_probe
NEVER = {
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "secret key": r"\bsk-[A-Za-z0-9_-]{20,}|\bsb_secret_[A-Za-z0-9_-]{10,}",
    "GitHub token": r"\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}",
    "JWT": r"\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.",
    "assigned credential": r"(?i)\b(?:api[_-]?key|secret|password|passwd|token)\s*[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9/+_-]{12,}",
    "email address": r"\b[A-Za-z0-9._%+-]+@(?!example\.(?:com|org))[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
}


def problems(path: Path) -> list[str]:
    out = [] if path.suffix.lower() in ALLOWED else [f"type {path.suffix or '(none)'} is not on the allowed list"]
    if path.suffix.lower() not in {".png", ".webp"}:
        text = path.read_text(encoding="utf-8", errors="replace")
        out += [f"looks like it holds a {what}" for what, pattern in NEVER.items() if re.search(pattern, text)]
    return out


def test_the_folder_is_really_checked():
    assert SERVED


def test_nothing_private_is_served():
    found = {p.relative_to(ROOT).as_posix(): problems(p) for p in SERVED if p.relative_to(ROOT).as_posix() != PROBE}
    assert {name: why for name, why in found.items() if why} == {}


def test_the_guard_catches_what_it_is_for(tmp_path):
    for name, text in {"a.pem": "x", "b.json": "{}", "c.md": "api_key = abcdefghijkl1234", "d.md": "write to someone@mail.net",
                       "e.svg": "-----BEGIN RSA PRIVATE KEY-----", "f.md": "eyJ" + "a" * 24 + "." + "b" * 24 + ".c"}.items():
        (tmp_path / name).write_text(text)
        assert problems(tmp_path / name), name
    (tmp_path / "ok.md").write_text("The approved artwork. Questions: team@example.com")
    assert problems(tmp_path / "ok.md") == []


def test_this_app_serves_its_static_folder():
    assert "enableStaticServing = true" in (ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")


def test_the_app_writes_no_files_into_the_public_folder():
    import live_draft_queue_state_snapshot_diag as queue_diag
    import live_draft_stage1_s3_oob_snapshot as oob

    for root in (queue_diag.snapshot_static_root(), oob.oob_snapshot_root()):
        assert "static" not in root.parts, root
    assert "repo_static_probe" in (ROOT / PROBE).read_text(encoding="utf-8") and (ROOT / PROBE).stat().st_size < 1000
