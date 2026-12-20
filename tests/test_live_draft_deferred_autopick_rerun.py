"""Option A: the post-auto-pick page refresh waits until the Live Draft Chat has painted.

Unit level (fast). The real-app ordering checks live in
tests/test_live_draft_chat_autopick_defer_apptest.py.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from unittest import mock

from live_draft_deferred_rerun import (
    DEFERRED_AUTOPICK_RERUN_KEY,
    DEFERRED_AUTOPICK_RERUN_TTL_SEC,
    DeferredAutopickRerunPoint,
    clear_stale_deferred_autopick_rerun,
    defer_autopick_rerun,
    deferred_autopick_rerun_pending,
    take_deferred_autopick_rerun,
)

ROOT = Path(__file__).resolve().parents[1]


class RerunException(Exception):
    """Same class name as Streamlit's; the guard matches on the name."""


class StopException(Exception):
    pass


class _FakeSt:
    def __init__(self) -> None:
        self.reruns = 0

    def rerun(self) -> None:
        self.reruns += 1
        raise RerunException()


def _request_ok(st, session, source, *, room=None):
    session.setdefault("_requested", []).append(source)
    st.rerun()


class FlagLifecycleTests(unittest.TestCase):
    def test_take_returns_source_once(self) -> None:
        session: dict = {}
        defer_autopick_rerun(session, "page_autopick", now=100.0)
        self.assertTrue(deferred_autopick_rerun_pending(session, now=100.5))
        self.assertEqual(take_deferred_autopick_rerun(session, now=100.5), "page_autopick")
        self.assertNotIn(DEFERRED_AUTOPICK_RERUN_KEY, session)
        self.assertIsNone(take_deferred_autopick_rerun(session, now=100.6))

    def test_unconsumed_flag_lapses(self) -> None:
        """A flag nobody consumed never fires later and is removed when read."""
        session: dict = {}
        defer_autopick_rerun(session, "page_autopick", now=100.0)
        late = 100.0 + DEFERRED_AUTOPICK_RERUN_TTL_SEC + 1.0
        self.assertFalse(deferred_autopick_rerun_pending(session, now=late))
        self.assertIsNone(take_deferred_autopick_rerun(session, now=late))
        self.assertNotIn(DEFERRED_AUTOPICK_RERUN_KEY, session)

    def test_future_or_malformed_flag_is_not_pending(self) -> None:
        for raw in ({"source": "page_autopick", "at": 500.0}, {"at": "x"}, True, "page_autopick"):
            session = {DEFERRED_AUTOPICK_RERUN_KEY: raw}
            self.assertFalse(deferred_autopick_rerun_pending(session, now=100.0), raw)
            self.assertIsNone(take_deferred_autopick_rerun(session, now=100.0), raw)
            self.assertNotIn(DEFERRED_AUTOPICK_RERUN_KEY, session)

    def test_run_start_clears_a_leftover_flag(self) -> None:
        session: dict = {}
        defer_autopick_rerun(session, "page_autopick")
        clear_stale_deferred_autopick_rerun(session)
        self.assertNotIn(DEFERRED_AUTOPICK_RERUN_KEY, session)


class RerunPointTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch("live_draft_safe_mode.request_live_draft_rerun", side_effect=_request_ok)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_requests_the_rerun_after_the_block(self) -> None:
        st, session, order = _FakeSt(), {}, []
        defer_autopick_rerun(session, "page_autopick")
        with self.assertRaises(RerunException):
            with DeferredAutopickRerunPoint(st, session, {"status": "in_progress"}):
                order.append("chat")
        self.assertEqual(order, ["chat"])
        self.assertEqual(session["_requested"], ["page_autopick"])
        self.assertNotIn(DEFERRED_AUTOPICK_RERUN_KEY, session)

    def test_no_flag_means_no_rerun(self) -> None:
        st, session = _FakeSt(), {}
        with DeferredAutopickRerunPoint(st, session):
            pass
        self.assertEqual(st.reruns, 0)

    def test_error_in_block_still_refreshes(self) -> None:
        for exc in (ValueError("board"), StopException()):
            st, session = _FakeSt(), {}
            defer_autopick_rerun(session, "page_autopick")
            with self.assertRaises(RerunException):
                with DeferredAutopickRerunPoint(st, session):
                    raise exc
            self.assertEqual(st.reruns, 1, exc)

    def test_rerun_already_under_way_is_left_alone(self) -> None:
        st, session = _FakeSt(), {}
        defer_autopick_rerun(session, "page_autopick")
        with self.assertRaises(RerunException):
            with DeferredAutopickRerunPoint(st, session):
                raise RerunException()
        self.assertEqual(st.reruns, 0)
        # Left for the next run's start to clear; it lapses in any case.
        self.assertIn(DEFERRED_AUTOPICK_RERUN_KEY, session)

    def test_blocked_rerun_does_not_raise(self) -> None:
        st, session = _FakeSt(), {}
        defer_autopick_rerun(session, "page_autopick")
        with mock.patch("live_draft_safe_mode.request_live_draft_rerun", return_value=False) as req:
            with DeferredAutopickRerunPoint(st, session):
                pass
        req.assert_called_once()
        self.assertNotIn(DEFERRED_AUTOPICK_RERUN_KEY, session)

    def test_consecutive_autopicks_each_paint_the_chat_before_refreshing(self) -> None:
        """Model of a chain: every run commits, defers, paints the chat, then refreshes."""
        st, session, order = _FakeSt(), {}, []
        for pick in range(4):
            clear_stale_deferred_autopick_rerun(session)
            order.append(f"commit{pick}")
            defer_autopick_rerun(session, "page_autopick")
            with self.assertRaises(RerunException):
                with DeferredAutopickRerunPoint(st, session):
                    order.append(f"chat{pick}")
        self.assertEqual(st.reruns, 4)
        self.assertEqual(
            order, [x for p in range(4) for x in (f"commit{p}", f"chat{p}")]
        )


class BrowserFlushWaitTests(unittest.TestCase):
    """The refresh waits for Streamlit to send the painted chat (a new run clears unsent messages)."""

    def test_no_runtime_means_no_wait(self) -> None:
        from live_draft_deferred_rerun import wait_for_browser_flush

        with mock.patch("streamlit.runtime.Runtime.exists", return_value=False):
            self.assertEqual(wait_for_browser_flush(), 0.0)

    def test_waits_for_the_event_loop_to_flush_the_queue(self) -> None:
        import asyncio
        import threading

        from live_draft_deferred_rerun import wait_for_browser_flush

        loop = asyncio.new_event_loop()
        thread = threading.Thread(target=loop.run_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (loop.call_soon_threadsafe(loop.stop), thread.join(2)))

        class _Queue:
            def __init__(self) -> None:
                self.items = ["chat delta"]

            def is_empty(self) -> bool:
                return not self.items

        queue = _Queue()
        # The runtime flushes shortly after the queued callbacks run.
        loop.call_soon_threadsafe(lambda: loop.call_later(0.1, queue.items.clear))
        session = mock.Mock(_event_loop=loop, _browser_queue=queue)
        runtime = mock.Mock()
        runtime._session_mgr.get_active_session_info.return_value = mock.Mock(session=session)
        with mock.patch("streamlit.runtime.Runtime.exists", return_value=True), mock.patch(
            "streamlit.runtime.Runtime.instance", return_value=runtime
        ), mock.patch(
            "streamlit.runtime.scriptrunner_utils.script_run_context.get_script_run_ctx",
            return_value=mock.Mock(session_id="s1"),
        ):
            waited = wait_for_browser_flush(max_wait_sec=0.5)
        # Returned only once the queue was flushed (Windows timers may fire up to ~16 ms early).
        self.assertTrue(queue.is_empty())
        self.assertGreaterEqual(waited, 0.05)
        self.assertLess(waited, 0.5)

    def test_wait_is_bounded(self) -> None:
        from live_draft_deferred_rerun import wait_for_browser_flush

        class _Stuck:
            def is_empty(self) -> bool:
                return False

        loop = mock.Mock()
        loop.call_soon_threadsafe.side_effect = lambda cb: cb()
        session = mock.Mock(_event_loop=loop, _browser_queue=_Stuck())
        runtime = mock.Mock()
        runtime._session_mgr.get_active_session_info.return_value = mock.Mock(session=session)
        with mock.patch("streamlit.runtime.Runtime.exists", return_value=True), mock.patch(
            "streamlit.runtime.Runtime.instance", return_value=runtime
        ), mock.patch(
            "streamlit.runtime.scriptrunner_utils.script_run_context.get_script_run_ctx",
            return_value=mock.Mock(session_id="s1"),
        ):
            waited = wait_for_browser_flush(max_wait_sec=0.1)
        self.assertLess(waited, 0.3)

    def test_unexpected_internals_fall_back_to_a_short_sleep(self) -> None:
        from live_draft_deferred_rerun import FLUSH_FALLBACK_SLEEP_SEC, wait_for_browser_flush

        with mock.patch("streamlit.runtime.Runtime.exists", return_value=True), mock.patch(
            "streamlit.runtime.Runtime.instance", side_effect=RuntimeError("no runtime")
        ), mock.patch(
            "streamlit.runtime.scriptrunner_utils.script_run_context.get_script_run_ctx",
            return_value=mock.Mock(session_id="s1"),
        ):
            waited = wait_for_browser_flush()
        self.assertGreaterEqual(waited, FLUSH_FALLBACK_SLEEP_SEC * 0.9)
        self.assertLess(waited, 0.5)


class PageWiringTests(unittest.TestCase):
    """Source checks on streamlit_app.py: where the flag is set, cleared and consumed."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src = (ROOT / "streamlit_app.py").read_text(encoding="utf-8")

    def test_commit_then_defer_then_board_column_consumes(self) -> None:
        src = self.src
        clear = src.index("clear_stale_deferred_autopick_rerun(st.session_state)")
        commit = src.index('handle_expired_pick_on_page(\n                        st.session_state, room, source="page_autopick"')
        defer = src.index("defer_autopick_rerun(")
        consume = src.index("with board_col, _DeferredAutopickRerunPoint(")
        chat = src.index("render_live_draft_chat_section(st, st.session_state)", consume)
        rec_col = src.index("        with rec_col:", consume)
        self.assertLess(clear, commit)
        self.assertLess(commit, defer)
        self.assertLess(defer, consume)
        self.assertLess(consume, chat)
        self.assertLess(chat, rec_col)  # the chat is the last thing in the guarded column

    def test_only_the_shared_drafting_view_defers(self) -> None:
        block = self.src[self.src.index("if _need_expire_rerun:"): self.src.index("defer_autopick_rerun(")]
        self.assertRegex(block, re.compile(r"if _shared_drafting_view:"))
        # Solo / inline-chat views keep the immediate refresh.
        tail = self.src[self.src.index("defer_autopick_rerun("):self.src.index("if _timer_bar_fallback == \"caption\":")]
        self.assertIn("request_live_draft_rerun(", tail)


if __name__ == "__main__":
    unittest.main()
