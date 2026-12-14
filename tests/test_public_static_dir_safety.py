"""Everything in static/ is public, and the repository is public too: what lands there stays published.

Only the files named in public_static.APPROVED may be there. On top of that their text is checked for credentials, session data
and personal addresses, so an approved note cannot turn into a leak. Approach from Music's guard
(cand/static-dir-guard-20261210).
"""
import re
from pathlib import Path

import public_static as ps
import url_diagnostics

ROOT = Path(__file__).resolve().parents[1]
NEVER = {
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "secret key": r"\bsk-[A-Za-z0-9_-]{20,}|\bsb_secret_[A-Za-z0-9_-]{10,}",
    "GitHub token": r"\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}",
    "JWT": r"\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.",
    "assigned credential": r"(?i)\b(?:api[_-]?key|secret|password|passwd|token)\s*[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9/+_-]{12,}",
    "session or account id": r"(?i)\b(?:session_id|suite_sid|user_id|account_id|workspace_id)\b",
    "email address": r"\b[A-Za-z0-9._%+-]+@(?!example\.(?:com|org))[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
}


def private(path: Path) -> list[str]:
    if path.suffix.lower() == ".png":
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    return [what for what, pattern in NEVER.items() if re.search(pattern, text)]


def test_only_approved_files_are_public():
    assert ps.unexpected() == []
    assert all((ROOT / f).is_file() for f in ps.APPROVED), "the list names files that are gone"


def test_no_approved_file_holds_anything_private():
    assert {f: private(ROOT / f) for f in ps.APPROVED if private(ROOT / f)} == {}


def test_the_guard_catches_what_it_is_for(tmp_path):
    (tmp_path / "static" / "branding").mkdir(parents=True)
    bad = {"branding/secrets.toml": "x", "branding/users.csv": "a,b", "export.sql": "insert", "app.log": "x", "logo copy.png": "x",
           "branding/state.json": "{}", "key.pem": "x", ".env": "x"}
    for name, text in bad.items():
        (tmp_path / "static" / name).write_text(text)
    assert len(ps.unexpected(tmp_path)) == len(bad)
    for i, text in enumerate(("api_key: AKIA1234567890ABCDEF", "jane.doe@mailhost.example", "-----BEGIN RSA PRIVATE KEY-----",
                              "eyJ" + "a" * 24 + "." + "b" * 24 + ".c", '{"streamlit": 1, "session_id": "x"}', "sb_secret_abcdefghijkl")):
        (tmp_path / f"{i}.md").write_text(text)
        assert private(tmp_path / f"{i}.md"), text
    (tmp_path / "ok.md").write_text("The approved artwork. Questions: team@example.com")
    assert private(tmp_path / "ok.md") == []


def test_old_diagnostic_files_are_removed_and_nothing_else(tmp_path):
    for name in ("s3_oob/0123456789abcdef.json", "s3_oob/x.json.tmp", "queue_state/some-session.json", "s3_oob/__repo_static_probe_v1.json",
                 "branding/daniel_ai_suite.png", "branding/other.json"):
        (tmp_path / "static" / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "static" / name).write_text("{}")
    assert ps.remove_old_diagnostics(tmp_path) == 3
    assert ps.unexpected(tmp_path) == ["static/branding/other.json"]


def test_the_app_writes_no_files_into_the_public_folder():
    import live_draft_queue_state_snapshot_diag as queue_diag
    import live_draft_stage1_s3_oob_snapshot as oob

    for root in (queue_diag.snapshot_static_root(), oob.oob_snapshot_root()):
        assert ROOT not in root.parents, root


def test_a_visitor_cannot_switch_diagnostics_on(monkeypatch):
    """Through every reader of the address: the parameter and the full address behind it."""
    import live_draft_cloud_diagnostics as cloud
    import live_draft_queue_state_snapshot_diag as queue_diag
    import live_draft_solo_component_diagnostics as solo

    names = ("solo_component_diag", "solo_stage1_parent_boundary", "solo_delivery_diag", "ld_canary")
    url = "https://app.example.com/?" + "&".join(f"{n}=1" for n in names)
    st = type("St", (), {"query_params": {n: "1" for n in names} | {"active_page": "Home"}, "context": type("C", (), {"url": url})()})()
    assert solo.solo_component_diag_enabled(st, {}) and queue_diag.queue_state_snapshot_diag_enabled(st, {})
    monkeypatch.delenv("BASEBALL_URL_DIAGNOSTICS")
    assert not solo.solo_component_diag_enabled(st, {})
    assert not queue_diag.queue_state_snapshot_diag_enabled(st, {})
    assert not any(cloud._qp_flag(st, n) or cloud._qp_from_context_url(st, n) for n in names)
    assert cloud._qp_get(st, "active_page") == "Home"
    assert not url_diagnostics.blocked("solo_expire_token")


def test_every_reader_of_the_address_asks_first():
    """Each diagnostics module has its own small reader; a new one must ask url_diagnostics too."""
    for path in ROOT.glob("live_draft*.py"):
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r"^def _qp_(?:flag|get|from_context_url)\(.*\n", text, re.M):
            assert "blocked(" in text[m.end():m.end() + 900], f"{path.name}: {m.group(0).strip()}"
