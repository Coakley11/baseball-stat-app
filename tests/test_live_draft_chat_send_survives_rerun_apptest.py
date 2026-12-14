"""Real streamlit_app.py: a chat Send is stored even when the run carrying it is cut before the chat.

QA lost 3 of 5 sends during an auto-pick chain. The click reaches the server as a one-shot
trigger in the widget states. When a full rerun is requested in the run that carries it (here the
shared-room poll at the top of the page; in the field also the auto-pick refresh or the timer),
that run never reaches the chat form, Streamlit resets the trigger at the end of the run, and
``clear_on_submit`` has already emptied the box: the message vanished without a word.

The fix posts from the Send button's ``on_click`` callback, which Streamlit runs at the start of
the first run carrying the click, before any page code.

One boot of the real app (slow, offline, isolated; see tests/live_draft_real_app_harness.py).
"""

from __future__ import annotations

import unittest
from unittest import mock

from tests import live_draft_real_app_harness as harness

TEXT = "Send survives the rerun 7Q"


def _stored_texts(code: str) -> list[str]:
    from draft_room_shared_state import load_shared_room

    doc = load_shared_room(code) or {}
    return [str(m.get("text") or "") for m in ((doc.get("chat") or {}).get("messages") or [])]


class ChatSendSurvivesEarlyRerunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        harness.isolate_environment()
        import live_draft_poll_ui
        import live_draft_safe_mode

        cls.code, host, _guest = harness.shared_seeds()
        cls.at = harness.run_page(host)
        cls.boot_errors = [str(e.value)[:300] for e in cls.at.exception]

        cls.events: list[str] = []
        events = cls.events
        cut = {"armed": True}
        real_poll = live_draft_poll_ui._run_shared_poll
        real_apply = live_draft_safe_mode.request_poll_apply_rerun

        def poll_once_changed(session):
            # A remote revision lands right as the Send arrives: the page reruns from the top.
            if cut["armed"]:
                cut["armed"] = False
                events.append("poll_changed")
                return True
            return real_poll(session)

        def apply_rerun(st, session, *, room=None):
            events.append("poll_apply_rerun")
            return real_apply(st, session, room=room)

        box = [t for t in cls.at.text_area if t.key == "live_draft_chat_form_input"]
        send = [b for b in cls.at.button if str(b.label) == "Send"]
        cls.found_widgets = bool(box) and bool(send)
        if not cls.found_widgets:
            return
        box[0].input(TEXT)
        send[0].click()
        with mock.patch.object(live_draft_poll_ui, "_run_shared_poll", poll_once_changed), mock.patch.object(
            live_draft_safe_mode, "request_poll_apply_rerun", apply_rerun
        ):
            cls.at.run()

    def test_boot_renders_the_chat_form(self) -> None:
        self.assertEqual(self.boot_errors, [])
        self.assertTrue(self.found_widgets, "chat text box / Send button not found")

    def test_the_run_carrying_the_click_was_cut_before_the_chat(self) -> None:
        self.assertIn("poll_apply_rerun", self.events)

    def test_message_is_stored_once(self) -> None:
        texts = _stored_texts(self.code)
        self.assertEqual(texts.count(TEXT), 1, texts)

    def test_no_errors_after_send(self) -> None:
        self.assertEqual([str(e.value)[:300] for e in self.at.exception], [])


if __name__ == "__main__":
    unittest.main()
