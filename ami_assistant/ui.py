"""Ask AMI — the app's one question box (U5).

One assistant, one conversation, shown in one place per device:

- desktop: the sidebar panel;
- phone: an "Ask AMI" bar at the top of every page (the sidebar copy is hidden there).

It answers right away from the read-only AMI engine (``ami_assistant.engine.ask``). Under an
answer about the user's data, **Get full analysis** hands the same question to Command Center
(Applied Mathematical Intelligence) — but only when the user presses it: the host passes that
handoff in as ``full_analysis`` (``baseball_ami_sidebar.submit_baseball_insight``), so this
package never imports the cloud-writing pipeline and a quick answer never saves anything.

Each surface is a Streamlit fragment, so asking reruns only the panel, never the page's
analytics. The conversation lives only in this user's session.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

import streamlit as _streamlit

import action_icons as _icons
from ami_assistant.capabilities import APP_DATA, EXTERNAL_CURRENT
from ami_assistant.context import build_ami_context
from ami_assistant.conversation import load_conversation
from ami_assistant.present import layout_answer

log = logging.getLogger(__name__)

LAST_KEY = "_ami_assistant_last"
PENDING_KEY = "_ami_assistant_pending_question"  # a suggested question waiting to be asked
FULL_ANALYSIS_KEY = "_ami_assistant_full_analysis"  # the last handoff's outcome (this session only)
QUESTION_KEY = "ami_assistant_question"
FORM_KEY = "ami_assistant_form"
SIDEBAR_ROOT_KEY = "ami_sidebar_panel"
PHONE_ROOT_KEY = "ami_phone_entry"
PHONE_PREFIX = "m_"  # widget keys of the phone surface (same conversation, distinct widgets)
DEFAULT_PLACEHOLDER = "e.g. Compare Aaron Judge and Juan Soto"
MAX_SUGGESTIONS = 3
# Where speech goes. Shown once, with the first spoken question on this account, and as the microphone's own description
# (no permanent "About voice input" section: owner 2026-12-10).
VOICE_NOTICE_KEY = "ami_voice_notice_seen"
VOICE_PRIVACY_NOTE = ("🎤 Speech is turned into text by your browser's own speech service (Chrome: Google, Safari: Apple, Edge: Microsoft). AMI receives only the text, and nothing is sent until you press Ask AMI.")
# Answers that aren't analysis of the user's data: product help, refused instructions, a
# question back to the user. Full analysis isn't offered under these.
NO_FULL_ANALYSIS_INTENTS = frozenset({"action_request", "clarify", "capabilities"})
# A tool refused for access or plan reasons: Get full analysis must not become a way around that.
REFUSED_CODES = frozenset({"not_your_team", "unknown_team", "not_entitled", "entitlement_loading",
                           # "this trade" with nothing composed: Command Center couldn't see it either.
                           "no_pending_trade"})
FULL_ANALYSIS_HELP = ("Sends this question, with this page's context, to Command Center for a deeper written "
                      "analysis. That saves the request to your account; quick answers here are never saved.")

# (question, page) -> the submit result ({"duplicate": bool, ...}); supplied by the host app.
FullAnalysis = Callable[[str, str], dict]


def suggested_questions(page: str) -> tuple[str, ...]:
    """The page's suggested questions (page_help metadata). Every one is tested to route to a
    real answer; the panel offers the first few as one-tap questions."""
    from ami_assistant.page_help import PAGE_HELP

    ph = PAGE_HELP.get(page)
    return tuple(ph.questions) if ph else ()


def placeholder_for(page: str) -> str:
    questions = suggested_questions(page)
    return f"e.g. {questions[0]}" if questions else DEFAULT_PLACEHOLDER


def full_analysis_offered(last: Any) -> bool:
    """Offer Command Center only under an answer about data (the app's, the user's league, or a
    question AMI's data can't cover) — not under help, refusals or a clarifying question."""
    if not (isinstance(last, dict) and bool(last.get("answer")) and not last.get("error")):
        return False
    refused = any(isinstance(t, dict) and t.get("error_code") in REFUSED_CODES for t in last.get("tools") or [])
    return (last.get("grounding") in (APP_DATA, EXTERNAL_CURRENT) and last.get("intent") not in NO_FULL_ANALYSIS_INTENTS
            and not refused)


def _debug_visible(st: Any) -> bool:
    try:
        from baseball_ami_sidebar import _ami_debug_visible

        return bool(_ami_debug_visible(st, st.session_state))
    except Exception:
        return False


def _ask(st: Any, question: str, active_page: str, yearly_df: Any, entitlement: Any = None) -> None:
    from ami_assistant.engine import ask

    resp = ask(question, session_state=st.session_state, active_page=active_page, yearly_df=yearly_df,
               entitlement=entitlement)
    st.session_state[LAST_KEY] = {
        "question": question,
        "page": active_page,
        "answer": resp.answer,
        "grounding": resp.grounding,
        "grounding_label": resp.grounding_label,
        "basis": resp.basis,
        "intent": resp.intent,
        "tools": resp.tools,
        "timings_ms": resp.timings_ms,
        "used_context": resp.used_context,
        "error": resp.error,
        "followups": list(getattr(resp, "followups", None) or [])[:MAX_SUGGESTIONS],
    }


def _clear(session: Any) -> None:
    """New conversation: forget the conversation, research focus, coaching goal and last answer (temporary
    context only). Saved strategies, research findings and player notes are untouched. A click callback runs
    before the rerun, so the panel redraws already cleared."""
    from ami_assistant.owner import clear_temporary_context

    clear_temporary_context(session)
    session.pop(LAST_KEY, None)
    session.pop(FULL_ANALYSIS_KEY, None)


SUBMITTED_KEY = "_ami_assistant_submitted"


def _submit_typed(session: Any, question_key: str) -> None:
    """Ask AMI pressed: take the box's text (typed or spoken), queue it and clear the box. Runs before the rerun,
    so the cleared box is drawn on the same run."""
    session[SUBMITTED_KEY] = True
    text = str(session.get(question_key) or "").strip()
    if text:
        session[PENDING_KEY] = text
    session[question_key] = ""


ASKED_KEY = "_ami_assistant_asked"  # (question, monotonic time) of the last question actually asked
DUPLICATE_WINDOW_S = 3.0


def _is_duplicate(session: Any, question: str) -> bool:
    """A double tap on a follow-up (or a second Enter) within a few seconds asks once."""
    import time

    last = session.get(ASKED_KEY)
    now = time.monotonic()
    if isinstance(last, (list, tuple)) and len(last) == 2 and last[0] == question and now - float(last[1]) < DUPLICATE_WINDOW_S:
        return True
    session[ASKED_KEY] = (question, now)
    return False


def _queue(session: Any, question: str) -> None:
    session[PENDING_KEY] = question


def queue_question(session: Any, question: str) -> None:
    """Ask Ask AMI ``question`` on the next run (e.g. from Home's Ask card): the panel asks it into
    the one shared conversation, and the phone bar opens with the answer. Use as a click callback."""
    _queue(session, str(question or "").strip())


def _send_full_analysis(st: Any, full_analysis: FullAnalysis, last: dict[str, Any]) -> None:
    """The explicit handoff: the user pressed Get full analysis."""
    question, page = str(last.get("question") or ""), str(last.get("page") or "")
    try:
        result = full_analysis(question, page) or {}
    except Exception:
        log.exception("AMI full-analysis handoff failed on %s", page)
        st.session_state[FULL_ANALYSIS_KEY] = {"question": question, "failed": True}
        return
    if result.get("save_failed"):
        log.warning("AMI full-analysis handoff was not saved on %s", page)
        st.session_state[FULL_ANALYSIS_KEY] = {"question": question, "failed": True}
        return
    st.session_state[FULL_ANALYSIS_KEY] = {"question": question, "duplicate": bool(result.get("duplicate"))}


def _full_analysis_status(st: Any, last: dict[str, Any]) -> None:
    done = st.session_state.get(FULL_ANALYSIS_KEY)
    if not isinstance(done, dict) or done.get("question") != last.get("question"):
        return
    if done.get("failed"):
        st.error("Couldn't send this to Command Center right now. Try again in a moment.")
    elif done.get("duplicate"):
        st.info("You already asked for this analysis a moment ago. Open Command Center to review it.")
    else:
        st.success("Full analysis requested. Open Command Center when you're ready to review it.")


def _used_strategy_coaching(last: dict[str, Any]) -> bool:
    """True when the answer read the user's saved strategies (tools gated by the Draft Strategies
    capability): the Pro "AMI strategy coaching" label is shown under it. Presentation only."""
    try:
        from ami_assistant.tools.registry import REGISTRY

        names = [str(t.get("tool") if isinstance(t, dict) else t) for t in last.get("tools") or []]
        return any(getattr(REGISTRY.get(n), "plan_capability", "") == "draft_strategy_library" for n in names)
    except Exception:
        return False


# A3: answers worth keeping in a Draft Strategy (research about players and the user's own strategy).
SAVE_OFFER_INTENTS = frozenset({"compare", "trend", "trend_leaders", "valuation", "valuation_board", "leaderboard",
                                "player_profile", "player_seasons", "sleepers", "my_strategy", "draft_explain"})


def save_offered(session: Any, last: Any) -> bool:
    """Offer **Save to strategy** under a research answer when this visitor may use saved strategies: the
    strategy store's own access check (signed in + the shared Pro gate), exactly as the Draft Strategy page.
    A typed save request from anyone else gets that check's plain explanation instead."""
    if not (isinstance(last, dict) and last.get("answer") and not last.get("error")):
        return False
    if last.get("intent") not in SAVE_OFFER_INTENTS:
        return False
    try:
        from ami_assistant.tools.strategy import _access_error

        return _access_error(session, "strategy_save") is None
    except Exception:
        return False


def _save_proposal(session: Any, proposal_id: str, text_key: str) -> None:
    from ami_assistant.strategy_proposals import apply_proposal

    out = apply_proposal(session, proposal_id, text=session.get(text_key))
    if out.get("ok"):
        _settle_answer(session, "✅ " + str(out.get("message") or "Saved."))
        session[REFRESH_PAGE_KEY] = True


def _dismiss_proposal(session: Any, proposal_id: str) -> None:
    from ami_assistant.strategy_proposals import dismiss_proposal

    dismiss_proposal(session, proposal_id)
    _settle_answer(session, "Dismissed. Nothing was saved.")


# AMI's panel redraws on its own; after a save the page beside it (e.g. the strategy's notes) must redraw too.
REFRESH_PAGE_KEY = "_ami_saved_refresh_page"


def _settle_answer(session: Any, message: str) -> None:
    """The answer asked to press Save: once that is decided it says what happened (owner 2026-12-10)."""
    last = session.get(LAST_KEY)
    if isinstance(last, dict):
        session[LAST_KEY] = {**last, "answer": message, "settled": True}


def _retarget(session: Any, proposal_id: str, pick_key: str, ids: list[str]) -> None:
    from ami_assistant.strategy_proposals import retarget

    choice = session.get(pick_key)
    if isinstance(choice, int) and 0 <= choice < len(ids):
        retarget(session, proposal_id, ids[choice])


def _render_strategy_save(st: Any, ss: Any, last: dict[str, Any], prefix: str) -> None:
    """The confirmation box for a pending proposal, or the quiet Save to strategy offer. Writes only on Save."""
    from ami_assistant import strategy_proposals as sp

    if ss.pop(REFRESH_PAGE_KEY, False):
        st.rerun()
    result = ss.get(sp.RESULT_KEY)
    p = sp.pending(ss)
    if p is not None:
        box = st.container(border=True, key=f"{prefix}ami_save_box")
        label = sp.KIND_LABELS.get(p.kind, "Change")
        box.markdown(f"**Save to “{p.strategy_name}”?** · {label}" + (f" for **{p.player}**" if p.player else ""))
        ids = [p.strategy_id] + [c["id"] for c in p.candidates]
        if p.candidates and p.kind != sp.QUEUE:
            names = [p.strategy_name] + [c["name"] for c in p.candidates]
            pick_key = f"{prefix}ami_save_pick_{p.id}"
            box.selectbox("Strategy", list(range(len(ids))), format_func=lambda i: names[i], key=pick_key,
                          on_change=_retarget, args=(ss, p.id, pick_key, ids))
        text_key = f"{prefix}ami_save_text_{p.id}"
        if p.kind in (sp.CATEGORIES, sp.APPROACH):
            box.markdown(f"{p.before} → **{p.text}**")
            ss.pop(text_key, None)
        elif p.kind == sp.OBJECTIVES:
            ss.pop(text_key, None)  # the answer above lists them; there is no free text to edit
        elif p.kind == sp.QUEUE:
            box.markdown("\n".join(f"- {ln}" for ln in p.preview))
            for prob in p.problems:
                box.caption(prob)
            ss.pop(text_key, None)
        else:
            box.text_area("Text to save", value=p.text, key=text_key, max_chars=sp.TEXT_MAX * 3)
            if p.replaces:
                box.caption("Your earlier notes on this player stay.")
        cols = box.columns(2)
        cols[0].button(f"Save to {p.strategy_name}", key=f"{prefix}ami_save_ok_{p.id}", type="primary",
                       icon=_icons.SAVE, width="stretch", on_click=_save_proposal, args=(ss, p.id, text_key))
        cols[1].button("Dismiss", key=f"{prefix}ami_save_no_{p.id}", icon=_icons.CANCEL, width="stretch",
                       on_click=_dismiss_proposal, args=(ss, p.id))
        box.caption("Nothing is saved until you press Save. AMI never changes your Global Queue.")
        return
    if isinstance(result, dict) and result.get("message") and result.get("ok") and last.get("settled"):
        ss.pop(sp.RESULT_KEY, None)  # the answer above already says it
    elif isinstance(result, dict) and result.get("message"):
        (st.success if result.get("ok") else st.warning)(result["message"])
        if result.get("dismissed") or result.get("ok"):
            ss.pop(sp.RESULT_KEY, None)  # shown once
    if save_offered(ss, last):
        st.button("Save to strategy…", key=f"{prefix}ami_save_offer", type="tertiary",
                  help="Propose this answer as a research finding in one of your Draft Strategies. "
                       "You review and confirm before anything is saved.",
                  on_click=sp.propose_from_last_answer, args=(ss,))


def _render_objectives(st: Any, ss: Any) -> None:
    """The selected strategy's saved objectives, once and folded, instead of a paragraph under every answer."""
    try:
        from ami_assistant.settings_context import ami_settings
        from ami_assistant.strategy_context import strategy_profile

        profile = strategy_profile(ss)
        if not profile.has_strategy:
            # After a refresh nothing is open in the editor: the strategy AMI answers about (the account's selected
            # one, restored at sign-in), read only (browser QA 2026-12-13, ami-ab H2).
            from ami_assistant.research_coach import subject_strategy

            view, _name = subject_strategy(ss)
            if view is not ss:
                profile = strategy_profile(view)
        if not profile.has_strategy or profile.saved_objectives is None:
            return
        groups = profile.saved_objectives.groups(int(ami_settings(ss).window))
    except Exception:  # presentation only; never break the panel
        return
    with st.expander(f"Strategy objectives — {profile.name}", expanded=False):
        for title, items in groups:
            st.markdown(f"**{title}**\n" + "\n".join(f"- {i}" for i in items))
        st.caption("Change them on Draft Strategy · PRO, or tell AMI.")


def _panel_body(st: Any, active_page: str, yearly_df: Any, entitlement: Any = None, *,
                full_analysis: FullAnalysis | None = None, surface: str = "sidebar") -> None:
    prefix = PHONE_PREFIX if surface == "phone" else ""
    ss = st.session_state
    if surface == "sidebar":
        st.markdown(_ami_head_html(), unsafe_allow_html=True)
    st.caption("Ask about players, stats, your league or how to use a page. Quick answers come from this app's own "
               "data. AMI never changes your drafts, teams or strategies unless you confirm a save.")
    ctx = build_ami_context(ss, active_page)
    st.caption(f"Looking at: {ctx.summary()}")
    _render_objectives(st, ss)
    try:
        from ami_assistant.strategy_coach import coach_summary

        _coaching = coach_summary(ss)
        if _coaching:
            st.caption(_coaching)
    except Exception:
        pass

    # Voice input (Part 4): the browser's own speech recognition puts editable text into this box; it never asks.
    try:
        from suite_voice_input import baseball_normalizer, render_voice_input

        render_voice_input(st, ss, question_key=f"{prefix}{QUESTION_KEY}", surface=surface,
                           page_suffix="ami", normalizer=baseball_normalizer, env_name="BASEBALL_AMI_VOICE",
                           privacy_note=VOICE_PRIVACY_NOTE, first_use_key=VOICE_NOTICE_KEY)
    except Exception:
        pass
    # Not an st.form: a form widget doesn't show a value set from code (the spoken transcript) until the form is
    # submitted (cloud browser QA 2026-12-07). The Ask button's callback takes the text and clears the box.
    qkey = f"{prefix}{QUESTION_KEY}"
    with st.container(key=f"{prefix}{FORM_KEY}"):
        st.text_area(
            "Ask AMI",
            key=qkey,
            placeholder=placeholder_for(ctx.page),
            max_chars=500,
            height=78,
            label_visibility="collapsed",
        )
        st.button("Ask AMI", key=f"{prefix}ami_ask_btn", type="primary", width="stretch",
                  on_click=_submit_typed, args=(ss, qkey))
    submitted = bool(ss.pop(SUBMITTED_KEY, False))
    pending = ss.pop(PENDING_KEY, None)
    q = str(pending or "").strip()
    if submitted and not q:
        st.warning("Type a question first.")
    elif q and not _is_duplicate(ss, q):
        short = q if len(q) <= 60 else q[:57] + "…"
        with st.spinner(f"AMI is looking up “{short}”…"):
            _ask(st, q, active_page, yearly_df, entitlement)

    last = ss.get(LAST_KEY)
    has_answer = isinstance(last, dict) and bool(last.get("answer"))
    suggestions = suggested_questions(ctx.page)[:MAX_SUGGESTIONS]
    if suggestions and not has_answer:
        st.markdown('<div class="ami-chips-label">Try asking</div>', unsafe_allow_html=True)
        for i, s in enumerate(suggestions):
            st.button(s, key=f"{prefix}ami_suggest_{i}", type="tertiary", on_click=_queue, args=(ss, s))

    if has_answer:
        box = st.container(border=True, key=f"{prefix}ami_answer_box")
        box.markdown('<div class="ami-kicker">⚡ Quick answer</div>', unsafe_allow_html=True)
        box.markdown(f"**You asked:** {last['question']}")
        if last.get("error"):
            box.error(last["answer"])
        else:
            # Readability (owner mobile testing): the verdict stands out, the interpretation and data notes are
            # small, long notes fold away — but stay one tap away (limitations are never hidden).
            lay = layout_answer(last["answer"])
            if lay.interpretation:
                box.caption("🔎 " + lay.interpretation)
            if lay.lead:
                box.markdown(f"##### {lay.lead}")
            if lay.body:
                box.markdown(lay.body)
            for note in lay.notes_visible:
                box.caption(note)
            if lay.notes_more:
                with box.expander("Data context and details", expanded=False):
                    for note in lay.notes_more:
                        st.caption(note)
            meta = [x for x in (last.get("grounding_label"), *(last.get("basis") or [])) if x]
            if meta:
                box.caption(" · ".join(meta))
            if _used_strategy_coaching(last):
                with box:
                    try:
                        from baseball_monetization_ui import render_pro_note

                        render_pro_note(st, ss, "ami_strategy_coaching", key=f"{prefix}pro_ami_coaching",
                                        label="AMI strategy coaching (answers about your saved strategies)")
                    except Exception:  # presentation only; never break the panel
                        pass
        _render_strategy_save(st, ss, last, prefix)
        # A6: contextual next questions (same buttons on desktop and phone). Each only asks AMI; none writes.
        followups = [f for f in (last.get("followups") or []) if isinstance(f, str) and f.strip()][:MAX_SUGGESTIONS]
        if followups and not last.get("error"):
            st.markdown('<div class="ami-chips-label">Suggested follow-up questions</div>', unsafe_allow_html=True)
            for i, f in enumerate(followups):
                st.button(f, key=f"{prefix}ami_followup_{i}", type="tertiary", on_click=_queue, args=(ss, f))
        if full_analysis is not None and full_analysis_offered(last):
            # One send per answer: once requested, the button is spent (a failed send can be retried).
            done = ss.get(FULL_ANALYSIS_KEY)
            sent = isinstance(done, dict) and done.get("question") == last.get("question") and not done.get("failed")
            # on_click runs before the redraw, so the button is already spent when the panel draws again.
            if not sent:
                st.caption("Want more depth? Full analysis sends this question to Command Center for a longer write-up.")
            st.button("Full analysis requested" if sent else "Get full analysis", key=f"{prefix}ami_full_analysis",
                      width="stretch", help=FULL_ANALYSIS_HELP, disabled=sent,
                      on_click=_send_full_analysis, args=(st, full_analysis, dict(last)))
            _full_analysis_status(st, last)
        conv = load_conversation(ss)
        earlier = conv.turns[:-1][-3:]
        if earlier:
            with st.expander("Earlier in this conversation", expanded=False):
                for turn in reversed(earlier):
                    st.markdown(f"**{turn.question}**")
                    st.markdown(turn.answer)
        st.button("New conversation", key=f"{prefix}ami_assistant_clear", width="stretch",
                  on_click=_clear, args=(ss,),
                  help="Forgets this conversation, the players we discussed and any coaching goal. "
                       "Your saved strategies, research findings and notes are not touched.")
        if _debug_visible(st):
            with st.expander("AMI diagnostics (Developer Mode)", expanded=False):
                st.json({k: last.get(k) for k in ("intent", "tools", "timings_ms", "used_context")})
    if surface == "sidebar":
        st.divider()


@_streamlit.fragment
def _panel(active_page: str, yearly_df: Any, entitlement: Any = None, full_analysis: FullAnalysis | None = None,
           surface: str = "sidebar") -> None:
    """Runs as a fragment, so asking reruns only this panel. Fragment-only reruns skip the
    caller's try/except, hence the guard here too."""
    try:
        _panel_body(_streamlit, active_page, yearly_df, entitlement, full_analysis=full_analysis, surface=surface)
    except Exception:
        log.exception("AMI assistant panel failed on %s", active_page)
        _streamlit.caption("AMI is unavailable right now.")


# AMI's identity (feature_identity.AMI: violet). The suggested questions are buttons, so they get
# a link colour and an arrow; plain captions stay grey.
_AMI_COLOR = "#6d28d9"
_AMI_HEAD_HTML = (
    '<div class="ami-head"><span class="ami-head-icon" aria-hidden="true">💬</span>'
    '<span class="ami-head-title">Ask AMI</span></div>'
)


def _ami_head_html() -> str:
    """The approved AMI emblem in place of the chat-bubble icon; the old head if the asset is missing."""
    try:
        from suite_ami_brand import ami_logo_img_html

        img = ami_logo_img_html(size=32, css_class="ami-head-logo")
    except Exception:
        img = ""
    if not img:
        return _AMI_HEAD_HTML
    return f'<div class="ami-head">{img}<span class="ami-head-title">Ask AMI</span></div>'


_AMI_CSS = f"""
.ami-head {{ display: flex; align-items: center; gap: 8px; margin: 0.2rem 0 0.35rem 0; }}
.ami-head-icon {{ width: 32px; height: 32px; border-radius: 9px; display: flex; align-items: center;
  justify-content: center; background: #f3effd; border: 1px solid #d9ccf6; font-size: 1.05rem; }}
.ami-head-title {{ font-size: 1.2rem; font-weight: 800; color: {_AMI_COLOR}; }}
.ami-kicker {{ font-size: 0.68rem; font-weight: 800; letter-spacing: 0.08em; text-transform: uppercase;
  color: {_AMI_COLOR}; margin-bottom: -0.35rem; }}
/* Suggested and follow-up questions: visibly tappable chips (owner mobile testing 2026-12-07: they read as text).
   Outlined, violet, arrow, 44px tap target; hover / pressed / focus / disabled states. A tap asks the question. */
.ami-chips-label {{ font-size: 0.72rem; font-weight: 800; letter-spacing: 0.06em; text-transform: uppercase;
  color: #6b7280; margin: 0.5rem 0 0.15rem 0; }}
[class*="st-key-ami_suggest_"] button, [class*="st-key-m_ami_suggest_"] button,
[class*="st-key-ami_followup_"] button, [class*="st-key-m_ami_followup_"] button {{
  width: 100%; min-height: 44px; justify-content: flex-start; text-align: left; padding: 0.45rem 0.8rem;
  border: 1px solid #c4b5fd; border-radius: 12px; background: #faf7ff; margin: 0.1rem 0;
  transition: background 0.12s ease, border-color 0.12s ease, transform 0.05s ease; }}
[class*="st-key-ami_suggest_"] button p, [class*="st-key-m_ami_suggest_"] button p,
[class*="st-key-ami_followup_"] button p, [class*="st-key-m_ami_followup_"] button p {{
  color: {_AMI_COLOR}; font-weight: 600; text-align: left; text-decoration: none; }}
[class*="st-key-ami_suggest_"] button p::after, [class*="st-key-m_ami_suggest_"] button p::after,
[class*="st-key-ami_followup_"] button p::after, [class*="st-key-m_ami_followup_"] button p::after {{
  content: "  →"; font-weight: 800; }}
[class*="st-key-ami_suggest_"] button:hover, [class*="st-key-m_ami_suggest_"] button:hover,
[class*="st-key-ami_followup_"] button:hover, [class*="st-key-m_ami_followup_"] button:hover {{
  background: #f1eaff; border-color: {_AMI_COLOR}; }}
[class*="st-key-ami_suggest_"] button:active, [class*="st-key-m_ami_suggest_"] button:active,
[class*="st-key-ami_followup_"] button:active, [class*="st-key-m_ami_followup_"] button:active {{
  background: #e4d7ff; transform: scale(0.99); }}
[class*="st-key-ami_suggest_"] button:focus-visible, [class*="st-key-m_ami_suggest_"] button:focus-visible,
[class*="st-key-ami_followup_"] button:focus-visible, [class*="st-key-m_ami_followup_"] button:focus-visible {{
  outline: 2px solid {_AMI_COLOR}; outline-offset: 2px; }}
[class*="st-key-ami_followup_"] button:disabled, [class*="st-key-m_ami_followup_"] button:disabled {{
  opacity: 0.5; }}
/* Answers: tables scroll inside the answer instead of widening the page on a phone. */
[class*="st-key-ami_answer_box"] table, [class*="st-key-m_ami_answer_box"] table {{
  display: block; max-width: 100%; overflow-x: auto; font-size: 0.86rem; }}
[class*="st-key-ami_answer_box"] h5, [class*="st-key-m_ami_answer_box"] h5 {{
  font-size: 1.02rem; line-height: 1.35; color: #1f1147; padding: 0.15rem 0 0.1rem 0; }}
"""


def _surface_css() -> str:
    """Exactly one Ask AMI per device: the phone bar below the phone breakpoint, the sidebar
    panel above it. (Both stay mounted so widget identity is stable across reruns.)"""
    try:
        from mobile_foundation import PHONE_MAX_PX
    except ImportError:
        PHONE_MAX_PX = 640
    return f"""<style>{_AMI_CSS}
@media (min-width: {PHONE_MAX_PX + 1}px) {{
    .st-key-{PHONE_ROOT_KEY},
    [data-testid="stLayoutWrapper"]:has(> .st-key-{PHONE_ROOT_KEY}) {{ display: none; }}
}}
@media (max-width: {PHONE_MAX_PX}px) {{
    .st-key-{SIDEBAR_ROOT_KEY} {{ display: none; }}
}}
</style>"""


def render_ami_assistant_panel(st: Any, *, active_page: str, yearly_df: Any = None, entitlement: Any = None,
                               full_analysis: FullAnalysis | None = None) -> None:
    """The one Ask AMI entry: the sidebar panel (desktop) and the top-of-page bar (phone).
    Never breaks the page: any failure shows a short notice instead.

    ``entitlement``: the page gate's own plan snapshot for this run (see
    tools.registry.entitlement_block). ``full_analysis``: the host's Command Center handoff,
    called only when the user presses Get full analysis; without it the button isn't shown."""
    try:
        with st.sidebar:
            with st.container(key=SIDEBAR_ROOT_KEY):
                _panel(active_page, yearly_df, entitlement, full_analysis, "sidebar")
    except Exception:
        log.exception("AMI assistant panel failed on %s", active_page)
        try:
            st.sidebar.caption("AMI is unavailable right now.")
        except Exception:
            pass
    try:
        with st.container(key=PHONE_ROOT_KEY):
            st.markdown(_surface_css(), unsafe_allow_html=True)
            last = st.session_state.get(LAST_KEY)
            opened = bool(st.session_state.get(PENDING_KEY)) or (isinstance(last, dict) and bool(last.get("answer")))
            with st.expander("💬 Ask AMI", expanded=opened):
                _panel(active_page, yearly_df, entitlement, full_analysis, "phone")
    except Exception:
        log.exception("AMI phone entry failed on %s", active_page)
