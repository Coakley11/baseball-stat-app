"""Daniel AI Suite voice input: speak a question, get editable text in an app's existing question box.

Reused from Music Practice Coach's ``ami_voice_input`` (Music dev 7afa1910, 2026-12-02, built and verified by the
Music AMI session); generalised so any suite app can use it with its own wording rules:

    render_voice_input(container, st.session_state, question_key="ami_assistant_question", surface="sidebar",
                       page_suffix="trend", normalizer=baseball_normalizer)

The browser's own speech recognition (``SpeechRecognition`` / ``webkitSpeechRecognition``) runs in a small component
frame and returns TEXT only. Nothing here records, keeps or uploads audio; the browser's recognizer may send audio to its
vendor's speech service (Chrome: Google, Edge: Microsoft, Safari: Apple). No paid API.

Rules (unchanged from Music):
- The transcript goes into the EXISTING keyed question box and is never submitted; the user edits it and presses the
  app's own Ask button, so a spoken question passes every check a typed one does.
- Typed text is never replaced: speech is appended, and "Undo voice text" puts the box back exactly as it was.
- Each transcript has a unique id and is applied once; one meant for a box that has since been replaced is dropped.
- Word tidy-ups are conservative and every change is recorded (``normalizer`` returns (text, [(heard, written)])).
- A component takes no callback ``args=`` (it would be serialised as data): callbacks are bound with functools.partial.

Kill switch: ``<APP>_VOICE=0`` (default env name ``SUITE_VOICE``).
"""

from __future__ import annotations

import functools
import os
import re
from pathlib import Path
from typing import Any, Callable

APPLIED_KEY = "_suite_voice_applied_ids"
_NOTICE_PREFIX = "_suite_voice_notice_"
_MAX_IDS = 64
_COMPONENT = None

Normalizer = Callable[[str], "tuple[str, list[tuple[str, str]]]"]


def voice_enabled(env_name: str = "SUITE_VOICE") -> bool:
    return str(os.environ.get(env_name, "1")).strip().lower() not in {"0", "false", "off", "no"}


def no_change(text: str) -> tuple[str, list[tuple[str, str]]]:
    return re.sub(r"\s+", " ", str(text or "")).strip(), []


def merge(existing: str, spoken: str) -> str:
    """Typed text stays first and untouched; speech is added after it."""
    spoken = str(spoken or "").strip()
    if not spoken:
        return str(existing or "")
    base = str(existing or "").rstrip()
    if not base:
        return spoken[:1].upper() + spoken[1:]
    return f"{base} {spoken}"


def _component():
    global _COMPONENT
    if _COMPONENT is None:
        import streamlit.components.v1 as components

        _COMPONENT = components.declare_component(
            "suite_voice_input", path=str(Path(__file__).resolve().parent / "suite_voice_input_component"))
    return _COMPONENT


def notice_key(surface: str) -> str:
    return f"{_NOTICE_PREFIX}{surface}"


def apply_transcript(ss: Any, value: Any, *, question_key: str, surface: str,
                     normalizer: Normalizer = no_change) -> bool:
    """Put one transcript into the question box — once. Returns True when the box changed."""
    if not isinstance(value, dict):
        return False
    tid = str(value.get("id") or "")
    heard = str(value.get("text") or "").strip()
    applied = list(ss.get(APPLIED_KEY) or [])
    if not tid or not heard or tid in applied:
        return False
    ss[APPLIED_KEY] = (applied + [tid])[-_MAX_IDS:]
    if str(value.get("context") or "") != question_key:  # heard for a box that was replaced
        return False
    written, changes = normalizer(heard)
    before = str(ss.get(question_key) or "")
    after = merge(before, written)
    ss[question_key] = after
    ss[notice_key(surface)] = {"id": tid, "question_key": question_key, "before": before, "after": after,
                               "heard": heard, "written": written, "changes": changes}
    return True


def _on_transcript(ss: Any, component_key: str, question_key: str, surface: str, normalizer: Normalizer) -> None:
    apply_transcript(ss, ss.get(component_key), question_key=question_key, surface=surface, normalizer=normalizer)


def _undo(ss: Any, surface: str) -> None:
    n = ss.get(notice_key(surface))
    if isinstance(n, dict) and ss.get(n.get("question_key")) == n.get("after"):
        ss[n["question_key"]] = n.get("before", "")
    ss[notice_key(surface)] = None


def render_voice_input(container: Any, ss: Any, *, question_key: str, surface: str, page_suffix: str,
                       normalizer: Normalizer = no_change, env_name: str = "SUITE_VOICE", tone: str = "light",
                       privacy_note: str = "", first_use_key: str = "") -> None:
    """The microphone control and, after speech, the word changes made plus Undo. Call it just above the question
    box. Any failure leaves typing exactly as it was."""
    if not voice_enabled(env_name):
        return
    component_key = f"suite_voice_{surface}_{page_suffix}"
    try:
        holder = container.container()
        with holder:
            _component()(context=question_key, tone=tone, note=privacy_note, key=component_key, default=None,
                         on_change=functools.partial(_on_transcript, ss, component_key, question_key, surface,
                                                     normalizer))
    except Exception as exc:
        ss["_suite_voice_render_error"] = f"{type(exc).__name__}: {exc}"[:300]
        return
    n = ss.get(notice_key(surface))
    if not (isinstance(n, dict) and n.get("question_key") == question_key and ss.get(question_key) == n.get("after")):
        if privacy_note and not first_use_key:
            # Compact (owner testing 2026-12-08): the speech-service disclosure stays one tap away instead of a
            # paragraph under the microphone every time the panel opens.
            try:
                holder.expander("ⓘ About voice input", expanded=False).caption(privacy_note)
            except Exception:
                holder.caption(privacy_note)
        return
    # The four stages the owner asked to be clear (2026-12-08): listening and stopping are shown by the mic button
    # itself (red dot, "Finish speaking", "Processing speech…"); this line covers transcription → edit → submit.
    holder.caption("✏️ Check the words below, fix any, then press **Ask AMI** — nothing is sent until you do.")
    if privacy_note and first_use_key and (n.get("first_use") or not ss.get(first_use_key)):
        n["first_use"] = ss[first_use_key] = True  # with the first spoken question of this account only
        holder.caption(privacy_note)
    if n.get("changes"):
        holder.caption("Tidied: " + ", ".join(f"“{a}” → “{b}”" for a, b in n["changes"][:4]))
    holder.button("↩️ Undo voice text", key=f"suite_voice_undo_{surface}_{page_suffix}", on_click=_undo,
                  args=(ss, surface), help="Put the question box back exactly as it was before the spoken words.")


# ------------------------------------------------------------------------------------------- Baseball wording
_SPELLED = {"o p s": "OPS", "o b p": "OBP", "r b i": "RBI", "r b is": "RBIs", "e r a": "ERA", "w a r": "WAR",
            "w h i p": "WHIP", "s l g": "SLG", "b a b i p": "BABIP", "i s o": "ISO", "a b": "AB", "p a": "PA"}
_WORDS = {"ops": "OPS", "obp": "OBP", "rbi": "RBI", "rbis": "RBIs", "era": "ERA", "whip": "WHIP", "babip": "BABIP",
          "slg": "SLG", "war": "WAR"}


def baseball_normalizer(heard: str) -> tuple[str, list[tuple[str, str]]]:
    """Spelled-out stat abbreviations (“o p s”, “r b i”, “O.B.P.”) → OPS/RBI/OBP; lower-case stat words in caps.
    Player names are left as heard (AMI's player resolver handles case and first names)."""
    text = re.sub(r"\s+", " ", str(heard or "")).strip()
    changes: list[tuple[str, str]] = []
    for spoken, abbr in sorted(_SPELLED.items(), key=lambda kv: -len(kv[0])):
        pat = re.compile(r"(?<![a-z])" + r"[\s.]*".join(re.escape(c) for c in spoken.replace(" ", "")) + r"\.?(?![a-z])",
                         re.I)
        def sub(m: re.Match, abbr=abbr) -> str:
            raw = m.group(0)
            if raw.replace(".", "").replace(" ", "").isalpha() and (" " in raw.strip() or "." in raw):
                changes.append((raw.strip(), abbr))
                return abbr
            return raw
        text = pat.sub(sub, text)
    for word, abbr in _WORDS.items():
        new = re.sub(rf"\b{word}\b", abbr, text)
        if new != text and word != abbr:
            if word not in ("war", "era"):  # "war"/"era" are ordinary words too; only spelled-out forms change
                changes.append((word, abbr))
                text = new
    return text, changes
