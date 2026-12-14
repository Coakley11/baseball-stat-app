"""Defer the post-auto-pick page refresh until the Live Draft Chat has painted.

On the Shared drafting screen the chat sits below the board. The page used to call
``st.rerun()`` right after the timer bar once an expired pick was committed, so every
full run of an auto-pick chain stopped before the chat: the chat body never ran and
its ``run_every`` timer was never registered again (Streamlit 1.59 cancels fragment
timers at each full run). Messages could stay undelivered for the whole chain.

Only the refresh is deferred. The pick commit (server write, revision check, duplicate
guard, draft order) has already happened by the time the page reaches the timer bar.

Flow, per full run:

1. ``clear_stale_deferred_autopick_rerun`` before expiry handling drops a flag that a
   previous run left behind (that run was stopped by another rerun before it consumed it).
2. ``defer_autopick_rerun`` replaces the immediate ``request_live_draft_rerun`` call.
3. ``DeferredAutopickRerunPoint`` wraps the board column (whose last element is the
   chat). On exit it pops the flag, waits (at most 0.5 s) until Streamlit has sent what
   the run painted (see ``wait_for_browser_flush``), and requests the rerun. It also does
   so when the column raised, so an error or ``st.stop()`` there cannot swallow the
   refresh. When a
   rerun is already under way (``RerunException``) it does nothing: that rerun refreshes
   the page and the next run clears the flag.

The flag carries a timestamp and lapses after ``DEFERRED_AUTOPICK_RERUN_TTL_SEC`` so it
can never cause a late, unrelated rerun.
"""

from __future__ import annotations

import threading
import time
from typing import Any

DEFERRED_AUTOPICK_RERUN_KEY = "_ld_deferred_autopick_rerun"
# Diagnostics: how long the last deferred refresh waited for the browser flush.
DEFERRED_AUTOPICK_FLUSH_WAIT_MS_KEY = "_ld_deferred_autopick_flush_wait_ms"
# Generous: the flag is consumed in the same run, a few hundred ms after it is set.
DEFERRED_AUTOPICK_RERUN_TTL_SEC = 60.0
# Upper bound on the wait for Streamlit to send the chat before the refresh starts.
FLUSH_WAIT_MAX_SEC = 0.5
FLUSH_FALLBACK_SLEEP_SEC = 0.15


def defer_autopick_rerun(session: Any, source: str, *, now: float | None = None) -> None:
    """Record that this run owes a page refresh for a committed auto-pick."""
    session[DEFERRED_AUTOPICK_RERUN_KEY] = {
        "source": str(source or "page_autopick"),
        "at": float(time.time() if now is None else now),
    }


def deferred_autopick_rerun_pending(session: Any, *, now: float | None = None) -> bool:
    raw = session.get(DEFERRED_AUTOPICK_RERUN_KEY)
    if not isinstance(raw, dict):
        return False
    try:
        age = float(time.time() if now is None else now) - float(raw.get("at") or 0.0)
    except (TypeError, ValueError):
        return False
    return 0.0 <= age <= DEFERRED_AUTOPICK_RERUN_TTL_SEC


def take_deferred_autopick_rerun(session: Any, *, now: float | None = None) -> str | None:
    """Pop the flag. Returns its rerun source when still fresh, else ``None`` (lapsed)."""
    fresh = deferred_autopick_rerun_pending(session, now=now)
    raw = session.pop(DEFERRED_AUTOPICK_RERUN_KEY, None)
    if not fresh or not isinstance(raw, dict):
        return None
    return str(raw.get("source") or "page_autopick")


def clear_stale_deferred_autopick_rerun(session: Any) -> None:
    """Start of a run: any flag still present belongs to an earlier, interrupted run."""
    session.pop(DEFERRED_AUTOPICK_RERUN_KEY, None)


def wait_for_browser_flush(max_wait_sec: float = FLUSH_WAIT_MAX_SEC) -> float:
    """Let Streamlit send what this run painted before a rerun discards it.

    Streamlit 1.59 clears the session's unsent messages when the next run starts
    (``AppSession._clear_queue`` on SCRIPT_STARTED). A rerun requested right after the chat
    paints therefore often dropped the chat messages and its timer registration before the
    event loop sent them (measured on a model app: most messages undelivered for 49-78 s).

    Waits until the event loop has taken every message queued so far (a sentinel callback,
    FIFO behind them) and flushed the browser queue, at most ``max_wait_sec``. Returns the
    seconds waited. Without a Runtime (AppTest, bare mode) there is nothing to flush; if the
    internals are not as expected it sleeps a short fixed time instead.
    """
    t0 = time.monotonic()
    try:
        from streamlit.runtime import Runtime
        from streamlit.runtime.scriptrunner_utils.script_run_context import get_script_run_ctx

        if not Runtime.exists():
            return 0.0
        ctx = get_script_run_ctx()
        if ctx is None:
            return 0.0
        info = Runtime.instance()._session_mgr.get_active_session_info(ctx.session_id)
        session = info.session  # type: ignore[union-attr]
        loop = session._event_loop
        queue = session._browser_queue
        handed_over = threading.Event()
        loop.call_soon_threadsafe(handed_over.set)
    except Exception:
        time.sleep(min(FLUSH_FALLBACK_SLEEP_SEC, max_wait_sec))
        return time.monotonic() - t0
    handed_over.wait(max_wait_sec)
    try:
        while not queue.is_empty() and time.monotonic() - t0 < max_wait_sec:
            time.sleep(0.005)
    except Exception:
        pass
    return time.monotonic() - t0


def _is_rerun_exception(exc_type: Any) -> bool:
    return isinstance(exc_type, type) and exc_type.__name__ == "RerunException"


class DeferredAutopickRerunPoint:
    """Context manager: request the deferred refresh when the wrapped block exits."""

    def __init__(self, st: Any, session: Any, room: dict[str, Any] | None = None) -> None:
        self._st = st
        self._session = session
        self._room = room

    def __enter__(self) -> "DeferredAutopickRerunPoint":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        if exc_type is not None and _is_rerun_exception(exc_type):
            return False
        source = take_deferred_autopick_rerun(self._session)
        if source:
            waited = wait_for_browser_flush()
            try:
                self._session[DEFERRED_AUTOPICK_FLUSH_WAIT_MS_KEY] = round(waited * 1000.0, 1)
            except Exception:
                pass
            try:
                from live_draft_safe_mode import request_live_draft_rerun
            except ImportError:
                self._st.rerun()
                return False
            request_live_draft_rerun(self._st, self._session, source, room=self._room)
        return False
