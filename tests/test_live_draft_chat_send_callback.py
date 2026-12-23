"""The chat Send posts from its on_click callback, so a run cut before the form cannot drop it.

Fast unit tests with a widget stub. The real-app check (a poll rerun cuts the run that carries the
click) is tests/test_live_draft_chat_send_survives_rerun_apptest.py.
"""

from __future__ import annotations

import unittest
from unittest import mock

import live_draft_chat_ui as ui


def _stub_st(*, sent: bool) -> mock.MagicMock:
    st = mock.MagicMock()
    st.form.return_value.__enter__ = mock.Mock(return_value=None)
    st.form.return_value.__exit__ = mock.Mock(return_value=False)
    st.form_submit_button.return_value = sent
    st.text_area.return_value = "typed text"
    st.toggle.return_value = False
    return st


class SendCallbackTests(unittest.TestCase):
    def _body(self, st, session) -> None:
        with mock.patch.object(ui, "refresh_live_draft_chat_if_newer"), mock.patch.object(
            ui, "load_live_draft_chat", return_value={"messages": [], "chat_disabled": False}
        ), mock.patch.object(ui, "is_chat_commissioner", return_value=False), mock.patch.object(
            ui, "direct_message_recipients", return_value=[]
        ):
            ui._chat_body(st, session)

    def test_send_button_has_a_callback_that_posts_the_box_text(self) -> None:
        st, session = _stub_st(sent=False), {}
        self._body(st, session)
        on_click = st.form_submit_button.call_args.kwargs.get("on_click")
        self.assertTrue(callable(on_click))
        # Streamlit calls it at the start of the next run, before any page code.
        session["live_draft_chat_form_input"] = "hello everyone"
        with mock.patch.object(ui, "_post_message", return_value=True) as post:
            on_click()
        post.assert_called_once()
        self.assertEqual(post.call_args.args, (st, session, "hello everyone"))
        self.assertTrue(post.call_args.kwargs.get("client_message_id"), "the send carries its composition id")
        self.assertIn(ui.CHAT_SEND_HANDLED_KEY, session)

    def test_form_body_does_not_post_a_second_time(self) -> None:
        st, session = _stub_st(sent=False), {}
        self._body(st, session)
        on_click = st.form_submit_button.call_args.kwargs["on_click"]
        session["live_draft_chat_form_input"] = "only once"
        with mock.patch.object(ui, "_post_message", return_value=True) as post:
            on_click()
            self._body(_stub_st(sent=True), session)  # same run reaches the form with sent=True
        self.assertEqual(post.call_count, 1)
        self.assertNotIn(ui.CHAT_SEND_HANDLED_KEY, session)

    def test_without_callbacks_the_body_still_posts(self) -> None:
        """Widget stubs (and any runner without callbacks) keep the old in-body send."""
        st, session = _stub_st(sent=True), {}
        with mock.patch.object(ui, "_post_message", return_value=True) as post:
            self._body(st, session)
        post.assert_called_once()
        self.assertEqual(post.call_args.args, (st, session, "typed text"))
        self.assertTrue(post.call_args.kwargs.get("client_message_id"))

    def test_stale_handled_mark_is_cleared_by_the_next_draw(self) -> None:
        session = {ui.CHAT_SEND_HANDLED_KEY: 1.0}  # callback ran in a run that never drew the form
        with mock.patch.object(ui, "_post_message", return_value=True) as post:
            self._body(_stub_st(sent=False), session)
            self.assertNotIn(ui.CHAT_SEND_HANDLED_KEY, session)
            self._body(_stub_st(sent=True), session)
        post.assert_called_once()

    def test_rerun_request_during_the_send_does_not_drop_it(self) -> None:
        class RerunException(BaseException):
            pass

        st, session = _stub_st(sent=False), {}
        self._body(st, session)
        on_click = st.form_submit_button.call_args.kwargs["on_click"]
        session["live_draft_chat_form_input"] = "still sent"
        calls = []

        def post(_st, _session, text, **_kwargs):
            calls.append(text)
            if len(calls) == 1:
                raise RerunException()
            return True

        with mock.patch.object(ui, "_post_message", side_effect=post):
            on_click()
        self.assertEqual(calls, ["still sent", "still sent"])
        self.assertIn(ui.CHAT_SEND_HANDLED_KEY, session)

    def test_failed_send_puts_the_text_back(self) -> None:
        session: dict = {}
        with mock.patch.object(ui, "post_chat_message", return_value=(False, "The room was busy")):
            self.assertFalse(ui._post_message(None, session, "keep me"))
        self.assertEqual(session[ui.CHAT_UNSENT_KEY], "keep me")
        self.assertEqual(session["_live_draft_chat_post_error"], "The room was busy")


if __name__ == "__main__":
    unittest.main()
