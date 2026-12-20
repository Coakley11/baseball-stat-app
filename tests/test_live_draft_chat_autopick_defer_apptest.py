"""Real streamlit_app.py: an auto-pick commit no longer cuts the run off before the Live Draft Chat.

Option A. On the Shared drafting screen the chat is painted below the board. The page used to
request its post-auto-pick refresh right after the timer bar, so during an auto-pick chain no
full run ever reached the chat. Now the commit happens where it always did, the refresh is
deferred, and the run paints the board and the chat first.

The commit itself is stubbed (it is covered by the expired-pick and shared-room tests); this file
pins the ordering on the page: commit -> chat body -> refresh, for each pick of a chain.

One boot of the real app (slow, offline, isolated; see tests/live_draft_real_app_harness.py).
"""

from __future__ import annotations

import unittest
from unittest import mock

from tests import live_draft_real_app_harness as harness

CHAIN = 2


class AutopickChainReachesChatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        harness.isolate_environment()
        import live_draft_chat_ui
        import live_draft_expired_pick
        import live_draft_safe_mode

        cls.events: list[tuple[str, str]] = []
        events = cls.events
        commits = {"n": 0}
        real_body = live_draft_chat_ui._chat_body
        real_rerun = live_draft_safe_mode.request_live_draft_rerun

        def fake_expire(session, room, *, source="page_autopick"):
            # Stands in for a successful authoritative commit of an expired pick.
            if source == "page_autopick" and commits["n"] < CHAIN:
                commits["n"] += 1
                events.append(("commit", str(commits["n"])))
                return live_draft_expired_pick.ExpiredPickPageResult(
                    handled=True, ok=True, should_rerun=True, message="", error=""
                )
            return live_draft_expired_pick.ExpiredPickPageResult(
                handled=False, ok=False, should_rerun=False, message="", error=""
            )

        def chat_body(st, session, *args, **kwargs):
            events.append(("chat_body", ""))
            return real_body(st, session, *args, **kwargs)

        def rerun(st, session, source, *, room=None):
            events.append(("rerun", str(source)))
            return real_rerun(st, session, source, room=room)

        cls._patches = [
            mock.patch.object(live_draft_expired_pick, "handle_expired_pick_on_page", fake_expire),
            mock.patch.object(live_draft_chat_ui, "_chat_body", chat_body),
            mock.patch.object(live_draft_safe_mode, "request_live_draft_rerun", rerun),
        ]
        for p in cls._patches:
            p.start()
        try:
            _code, host, _guest = harness.shared_seeds()
            cls.at = harness.run_page(host)
        finally:
            for p in cls._patches:
                p.stop()

    def _ordered(self) -> list[str]:
        out = []
        for kind, detail in self.events:
            if kind == "commit":
                out.append(f"commit{detail}")
            elif kind == "chat_body":
                out.append("chat")
            elif kind == "rerun" and detail == "page_autopick":
                out.append("refresh")
        return out

    def test_renders_without_errors(self) -> None:
        self.assertEqual([str(e.value)[:300] for e in self.at.exception], [])

    def test_every_commit_paints_the_chat_before_the_refresh(self) -> None:
        seq = self._ordered()
        commits = [i for i, x in enumerate(seq) if x.startswith("commit")]
        self.assertEqual(len(commits), CHAIN, seq)
        for n, at in enumerate(commits):
            end = commits[n + 1] if n + 1 < len(commits) else len(seq)
            window = seq[at + 1 : end]
            self.assertIn("chat", window, seq)
            self.assertIn("refresh", window, seq)
            # The chat body ran in the committing run, before its refresh was requested.
            self.assertLess(window.index("chat"), window.index("refresh"), seq)
            self.assertEqual(window.count("refresh"), 1, seq)

    def test_chat_paints_after_the_chain_too(self) -> None:
        seq = self._ordered()
        self.assertEqual(seq[-1], "chat", seq)

    def test_no_flag_left_behind(self) -> None:
        from live_draft_deferred_rerun import DEFERRED_AUTOPICK_RERUN_KEY

        self.assertNotIn(DEFERRED_AUTOPICK_RERUN_KEY, self.at.session_state)


if __name__ == "__main__":
    unittest.main()
