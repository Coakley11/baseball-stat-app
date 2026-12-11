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
