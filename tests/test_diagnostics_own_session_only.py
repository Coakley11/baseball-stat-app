"""Diagnostics, when a test server allows them, never show one session what another one did."""
from unittest import mock

import pytest

import live_draft_stage1_s3_process_global_diag as pg


@pytest.fixture(autouse=True)
def empty_list():
    pg._UNROUTED_ORPHAN_LEDGER.clear()
    yield
    pg._UNROUTED_ORPHAN_LEDGER.clear()


def as_session(sid):
    return mock.patch.object(pg, "streamlit_session_id_from_ctx", return_value=sid)


def test_a_page_sees_its_own_events_and_no_other_sessions():
    for sid in ("alice-session", "bob-session"):
        with as_session(sid):
            pg.append_unrouted_event("pause", widget_id=f"widget-of-{sid}", attempted_sid=sid)
    with as_session("alice-session"):
        out = pg.unrouted_ledger_export()
    assert out["event_count"] == 2 and [r["widget_id"] for r in out["rows"]] == ["widget-of-alice-session"]
    assert "bob" not in str(out)


def test_an_event_naming_two_sessions_is_shown_to_neither():
    with as_session("alice-session"):
        pg.append_unrouted_event("pause", appsession_sid="bob-session")
        assert pg.unrouted_ledger_export()["rows"] == []


def test_an_event_without_an_owner_keeps_only_type_reason_and_time():
    with as_session(""):
        pg.append_unrouted_event("pause", routing_failure_reason="no id", widget_id="private")
    for viewer in ("alice-session", ""):
        with as_session(viewer):
            (row,) = pg.unrouted_ledger_export()["rows"]
        assert set(row) == {"event_id", "ts", "phase", "routing_failure_reason"} and row["phase"] == "pause"


def test_a_viewer_without_a_session_sees_nobodys_events():
    with as_session("alice-session"):
        pg.append_unrouted_event("pause")
    with as_session(""):
        assert pg.unrouted_ledger_export()["rows"] == []
