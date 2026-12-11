"""Diagnostics must not write sign-in tokens or passwords anywhere (server log, page markers, private files).

QA 2026-12-10: with diagnostics switched on, a canary line printed Streamlit's session-state object, and its text holds
every key, the signed-in user's ``_suite_auth_tokens`` included.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import unittest
from unittest import mock
from pathlib import Path

from diagnostic_redaction import REDACTED, redact, redacted_json

ROOT = Path(__file__).resolve().parents[1]
FAKE_JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJxYS11c2VyLWZha2UifQ.c2lnbmF0dXJlLWZha2UtZm9yLXRlc3Rz"
FAKE_REFRESH = "fakeRefreshTokenValue123456"
FAKE_PASSWORD = "fake-password-not-real"


class StateLike:
    """Prints itself the way Streamlit's SafeSessionState does: ``{key: value!r, ...}``."""

    def __repr__(self) -> str:
        state = {
            "projection_style": "Balanced",
            "_suite_auth_tokens": {"access_token": FAKE_JWT, "refresh_token": FAKE_REFRESH},
            "suite_auth_login_password": FAKE_PASSWORD,
            "draft_queue": ["p1", "p2"],
        }
        return "{" + ", ".join(f"{k}: {v!r}" for k, v in state.items()) + "}"

    __str__ = __repr__


def _no_secret(text: str) -> bool:
    return not any(s in text for s in (FAKE_JWT, FAKE_REFRESH, FAKE_PASSWORD, "eyJhbGci"))


class RedactTests(unittest.TestCase):
    def test_session_state_text(self) -> None:
        out = redact(repr(StateLike()))
        self.assertTrue(_no_secret(out), out)
        self.assertIn("projection_style: 'Balanced'", out)
        self.assertIn("draft_queue: ['p1', 'p2']", out)

    def test_json_text_stays_valid_json(self) -> None:
        raw = json.dumps({"access_token": FAKE_JWT, "refresh_token": FAKE_REFRESH, "password": FAKE_PASSWORD, "pick": 3})
        out = redact(raw)
        self.assertTrue(_no_secret(out), out)
        self.assertEqual(json.loads(out)["pick"], 3)

    def test_json_inside_a_json_string(self) -> None:
        inner = json.dumps({"refresh_token": FAKE_REFRESH})
        out = redact(json.dumps({"note": inner}))
        self.assertTrue(_no_secret(out), out)
        self.assertNotIn(FAKE_REFRESH, json.loads(json.loads(out)["note"]).get("refresh_token", ""))

    def test_bearer_header_and_bare_jwt(self) -> None:
        out = redact(f"Authorization: Bearer {FAKE_JWT} then {FAKE_JWT}")
        self.assertTrue(_no_secret(out), out)

    def test_ordinary_text_unchanged(self) -> None:
        for s in ("pick 12 of 240", "session 1f0c-ab", "token_count: 4", "passwords_match: True", "keyboard: on"):
            self.assertEqual(redact(s), s)


class RedactedJsonTests(unittest.TestCase):
    def test_object_values_and_secret_keys(self) -> None:
        out = redacted_json({"state": StateLike(), "auth": {"access_token": FAKE_JWT}, "n": 1}, default=str)
        self.assertTrue(_no_secret(out), out)
        data = json.loads(out)
        self.assertEqual(data["auth"]["access_token"], REDACTED)
        self.assertEqual(data["n"], 1)

    def test_value_of_a_password_widget_under_a_neutral_name(self) -> None:
        row = {"widget_key": "suite_auth_login_password", "session_state_widget_value": repr(FAKE_PASSWORD), "pick": 2}
        out = redacted_json(row, default=str)
        self.assertTrue(_no_secret(out), out)
        self.assertEqual(json.loads(out)["pick"], 2)
        other = {"widget_key": "fantasy_team_name", "session_state_widget_value": "'Sluggers'"}
        self.assertEqual(redacted_json(other, default=str), json.dumps(other))

    def test_same_output_as_before_without_secrets(self) -> None:
        payload = {"a": [1, 2.5, None, True], "b": {"c": "text"}, "t": (1, 2)}
        self.assertEqual(redacted_json(payload, default=str), json.dumps(payload, default=str))
        self.assertEqual(redacted_json(payload, default=str, sort_keys=True), json.dumps(payload, default=str, sort_keys=True))


class CanaryOutputTests(unittest.TestCase):
    def test_a_canary_line_with_session_state_prints_no_token(self) -> None:
        import live_draft_start_stage1_observability as obs

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            obs._note(None, {}, "redaction_test", widget_key="k", source="test", state=StateLike())
        text = buf.getvalue()
        self.assertIn("redaction_test", text)
        self.assertTrue(_no_secret(text), text)


class EveryDiagnosticOutputIsRedacted(unittest.TestCase):
    """A diagnostic module that writes to the page, the log or a file must not serialise with plain json.dumps(default=str)."""

    def test_no_plain_default_str_dumps_in_diagnostic_modules(self) -> None:
        name = re.compile(r"diag|probe|observ|canar|ledger|repro|matrix|ladder|trace|snapshot")
        offenders = []
        for path in sorted(ROOT.glob("*.py")):
            if not name.search(path.stem):
                continue
            src = path.read_text(encoding="utf-8", errors="replace")
            if not re.search(r"unsafe_allow_html|print\(f?\"[A-Z0-9_]{6,}|write_text", src):
                continue
            for m in re.finditer(r"json\.dumps\(", src):
                depth, k = 1, m.end()
                while depth and k < len(src):
                    depth += (src[k] == "(") - (src[k] == ")")
                    k += 1
                if "default=str" in src[m.start():k]:
                    offenders.append(f"{path.name}:{src.count(chr(10), 0, m.start()) + 1}")
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()


class KnownValuesAreBlankedWhateverTheFieldName(unittest.TestCase):
    """QA 2026-12-10 (diag-combo3): a typed password reached the log as "new_value_repr", in a row that named no
    sign-in field, so neither key names nor the quick check could see it."""

    def test_a_noted_password_is_blanked_in_a_neutral_field(self) -> None:
        import diagnostic_redaction as dr

        dr.note_secrets({"suite_auth_login_password": "Neutral-Field-Pw-91", "draft_queue": ["Aaron Judge"]})
        out = redacted_json({"event": "dispatch", "new_value_repr": "'Neutral-Field-Pw-91'", "pick": 4})
        self.assertNotIn("Neutral-Field-Pw-91", out)
        self.assertEqual(json.loads(out)["pick"], 4)
        self.assertIn("Aaron Judge", redacted_json({"queue": ["Aaron Judge"]}))  # only sensitive keys are noted

    def test_values_typed_in_a_real_session_are_blanked(self) -> None:
        from streamlit.testing.v1 import AppTest

        def script() -> None:
            import streamlit as st

            from diagnostic_redaction import redacted_json

            st.text_input("Password", type="password", key="suite_auth_login_password")
            st.text_input("Team", key="fantasy_team_name")
            print("TESTLINE|" + redacted_json({"new_value_repr": repr(st.session_state.get("suite_auth_login_password")),
                                               "team": st.session_state.get("fantasy_team_name")}), flush=True)

        at = AppTest.from_function(script, default_timeout=30)
        at.run()
        at.text_input(key="suite_auth_login_password").set_value("Typed-In-Browser-Pw-7")
        at.text_input(key="fantasy_team_name").set_value("Sluggers United")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            at.run()
        lines = [ln for ln in buf.getvalue().splitlines() if ln.startswith("TESTLINE|")]
        self.assertTrue(lines)
        self.assertNotIn("Typed-In-Browser-Pw-7", lines[-1])
        self.assertIn("Sluggers United", lines[-1])

    def test_widget_values_of_sign_in_fields_are_not_collected(self) -> None:
        from diagnostic_redaction import is_sensitive_key, widget_value_repr

        for key in ("suite_auth_login_password", "suite_auth_login_email", "suite_auth_signup_password", "_suite_auth_tokens"):
            self.assertTrue(is_sensitive_key(key), key)
            self.assertNotIn("abc12345", widget_value_repr("abc12345", key))
        for key in ("fantasy_team_name", "live_draft_start_delay", "solo_expire_token_x"):
            self.assertFalse(is_sensitive_key(key), key)
        self.assertEqual(widget_value_repr("Sluggers", "fantasy_team_name"), "'Sluggers'")

    def test_callback_arguments_are_recorded_by_type(self) -> None:
        from live_draft_streamlit_registration_hooks import _metadata_fields_from_register_widget_args

        state = {"_suite_auth_tokens": {"access_token": FAKE_JWT, "refresh_token": FAKE_REFRESH}}
        out = _metadata_fields_from_register_widget_args(("$$ID-1-k",), {"args": (state,), "kwargs": {"s": state}})
        text = json.dumps(out)
        self.assertTrue(_no_secret(text), text)
        self.assertIn("dict", out["callback_args_repr"])


class SessionStateIsNeverPrinted(unittest.TestCase):
    def test_a_session_state_object_becomes_a_placeholder(self) -> None:
        from diagnostic_redaction import NOT_RECORDED_STATE

        SafeSessionState = type("SafeSessionState", (StateLike,), {})
        out = json.loads(redacted_json({"session": SafeSessionState(), "pick": 1}, default=str))
        self.assertEqual(out["session"], NOT_RECORDED_STATE)
        self.assertEqual(out["pick"], 1)


class NewSignInValuesAreBlankedOnTheNextLine(unittest.TestCase):
    """A token refresh or an account switch puts new values in the session: they must be blanked on the very next
    diagnostic line, not after the once-a-minute full scan."""

    def test_refreshed_tokens_and_a_second_account(self) -> None:
        from streamlit.testing.v1 import AppTest

        def script() -> None:
            import streamlit as st

            from diagnostic_redaction import redacted_json

            gen = st.text_input("gen", key="qa_generation")
            st.session_state["_suite_auth_tokens"] = {"access_token": f"eyJhbGciOiJIUzI1NiJ9.eyJnZW4iOiJ{gen}In0.c2lnbmF0dXJl{gen}",
                                                      "refresh_token": f"refresh-value-{gen}-abcdef"}
            st.text_input("Email", key="suite_auth_login_email")
            print("TESTLINE|" + redacted_json({"tokens_seen": repr(st.session_state["_suite_auth_tokens"]),
                                               "email_seen": st.session_state.get("suite_auth_login_email"),
                                               "neutral": "refresh-value-" + gen + "-abcdef"}), flush=True)

        at = AppTest.from_function(script, default_timeout=30)
        at.run()
        for gen, email in (("first", "first.account@example.com"), ("second", "second.account@example.com")):
            at.text_input(key="qa_generation").set_value(gen)
            at.text_input(key="suite_auth_login_email").set_value(email)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                at.run()
            line = [ln for ln in buf.getvalue().splitlines() if ln.startswith("TESTLINE|")][-1]
            self.assertNotIn(f"refresh-value-{gen}-abcdef", line)  # including under a neutral field name
            self.assertNotIn(email, line)
            self.assertNotIn("eyJhbGci", line)


class WidgetMetadataCallbackArguments(unittest.TestCase):
    """Callbacks are often handed the session itself: the metadata snapshot records argument types, never their text
    (it held the sign-in tokens, and built the whole session's repr on every widget registration)."""

    def test_callback_arguments_by_type(self) -> None:
        from types import SimpleNamespace

        from live_draft_streamlit_widget_metadata_diag import snapshot_from_widget_metadata_object

        SessionStateProxy = type("SessionStateProxy", (StateLike,), {})
        meta = SimpleNamespace(id="$$ID-1-team_name", value_type="string_value", callback=print,
                               callback_args=(SessionStateProxy(),), callback_kwargs={"s": SessionStateProxy()})
        out = snapshot_from_widget_metadata_object(meta, user_key="team_name")
        text = json.dumps(out, default=str)
        self.assertTrue(_no_secret(text), text)
        self.assertIn("SessionStateProxy", out["callback_args_repr"])


class RegistrationArgumentsNeverBecomeText(unittest.TestCase):
    """When the hook wraps the class function, args[0] is the session itself and args[1] the WidgetMetadata; the
    metadata was taken as the "user key" and its text (callback arguments → the session → sign-in values) recorded
    as widget_key on every registration row (QA 2026-12-11, 568 rows)."""

    def test_metadata_and_key_with_and_without_the_session_argument(self) -> None:
        from types import SimpleNamespace

        from live_draft_streamlit_registration_hooks import _metadata_and_user_key

        SessionState = type("SessionState", (StateLike,), {})
        meta = SimpleNamespace(id="$$ID-1-team_name", callback_args=(SessionState(),))
        self.assertEqual(_metadata_and_user_key((SessionState(), meta, "team_name"), {}), (meta, "team_name"))
        self.assertEqual(_metadata_and_user_key((meta, "team_name"), {}), (meta, "team_name"))
        self.assertEqual(_metadata_and_user_key((SessionState(), meta, meta), {})[1], "")  # never text of an object

    def test_emitted_row_holds_no_session_text(self) -> None:
        from types import SimpleNamespace

        import live_draft_streamlit_widget_metadata_diag as md

        SessionState = type("SessionState", (StateLike,), {})
        meta = SimpleNamespace(id="$$ID-1-team_name", value_type="string_value", callback=print, callback_args=(SessionState(),))
        captured = {}
        with mock.patch.object(md, "_diag_enabled", return_value=True), \
             mock.patch.object(md, "_emit", side_effect=lambda *a, **k: captured.update(k) or {}):
            md.emit_metadata_at_registration(meta, user_key=repr(meta), session={"x": 1})
        text = json.dumps(captured, default=str)
        self.assertTrue(_no_secret(text), text)
        self.assertLessEqual(len(captured.get("widget_key", "")), 160)
