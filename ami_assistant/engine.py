"""``ask()``: one question in, one grounded read-only answer out, with timings."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, MutableMapping

import pandas as pd

from ami_assistant.capabilities import GROUNDING_LABELS
from ami_assistant.context import build_ami_context
from ami_assistant.conversation import Turn, load_conversation, save_conversation
from ami_assistant.data import BaseballDataset, dataset_from_yearly, load_standalone_dataset
from ami_assistant.fantasy_router import FANTASY_INTENTS
from ami_assistant.provider import AnswerProvider, ComposeRequest, DeterministicProvider
from ami_assistant.router import STAT_INTENTS, Router
from ami_assistant.strategy_router import MY_STRATEGY
from ami_assistant.tools import REGISTRY

log = logging.getLogger(__name__)
MAX_QUESTION_CHARS = 500


@dataclass
class AmiResponse:
    answer: str
    intent: str
    grounding: str
    grounding_label: str
    basis: list[str] = field(default_factory=list)
    tools: list[dict[str, Any]] = field(default_factory=list)
    context_summary: str = ""
    used_context: list[str] = field(default_factory=list)
    timings_ms: dict[str, float] = field(default_factory=dict)
    provider: str = ""
    error: bool = False
    # A6: up to three contextual next questions (the panel shows them as buttons on desktop and phone).
    followups: list[str] = field(default_factory=list)


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 2)


def _ask_core(
    question: str,
    *,
    session_state: MutableMapping[str, Any] | None = None,
    active_page: str = "",
    yearly_df: pd.DataFrame | None = None,
    dataset: BaseballDataset | None = None,
    provider: AnswerProvider | None = None,
    remember: bool = True,
    entitlement: Any = None,
) -> AmiResponse:
    """``entitlement``: the plan snapshot the host already resolved this run (the same one its page
    gate uses). Tools tied to an enforced plan feature check it; AMI never resolves it itself."""
    t_all = time.perf_counter()
    timings: dict[str, float] = {}
    q = str(question or "").strip()[:MAX_QUESTION_CHARS]
    session = session_state if session_state is not None else {}
    try:
        t = time.perf_counter()
        ctx = build_ami_context(session, active_page)
        conv = load_conversation(session)
        timings["context_ms"] = _ms(t)

        t = time.perf_counter()
        if dataset is None:
            dataset = dataset_from_yearly(yearly_df) if yearly_df is not None else load_standalone_dataset()
        timings["dataset_ms"] = _ms(t)

        # A3: "save this finding to my Power-Hitting strategy" → a proposal the user confirms (or dismisses)
        # in the panel. Building it reads only; the write happens in the Save button's handler. Not added
        # as a conversation turn, so "save that" keeps meaning the research answer the user just read.
        if session_state is not None:
            from ami_assistant.strategy_proposals import handle_save_request

            t = time.perf_counter()
            proposed = handle_save_request(session, q, dataset=dataset)
            if proposed is not None:
                timings["proposal_ms"] = _ms(t)
                timings["total_ms"] = _ms(t_all)
                return AmiResponse(
                    answer=proposed, intent="strategy_save", grounding="app_data",
                    grounding_label=GROUNDING_LABELS.get("app_data", ""),
                    tools=[{"tool": "strategy_save_proposal", "ok": True, "ms": timings["proposal_ms"],
                            "error_code": ""}],
                    context_summary=ctx.summary(), timings_ms=timings, provider="deterministic",
                )

        # Page settings ("What min filters should I use?", "Should I use three or four seasons?", "Should I
        # increase the trend weight?"): answered from the current page's control contract, its current values,
        # the app's data and the active strategy. Only on pages with a contract; never changes a setting.
        from ami_assistant.page_advisor import PAGE_SETTINGS, advise

        t = time.perf_counter()
        advice = advise(q, session=session, page=ctx.page, dataset=dataset, page_players=ctx.players)
        if advice is not None:
            timings["page_settings_ms"] = _ms(t)
            timings["total_ms"] = _ms(t_all)
            if remember and session_state is not None:
                conv.remember(intent=PAGE_SETTINGS, page=ctx.page)
                conv.add_turn(Turn(q, advice.text, PAGE_SETTINGS, "app_data", ["page_contract"]))
                save_conversation(session_state, conv)
            return AmiResponse(
                answer=advice.text, intent=PAGE_SETTINGS, grounding="app_data",
                grounding_label=GROUNDING_LABELS.get("app_data", ""),
                tools=[{"tool": "page_settings_advice", "ok": True, "ms": timings["page_settings_ms"], "error_code": ""}],
                context_summary=ctx.summary(), used_context=advice.used_context, timings_ms=timings,
                provider="deterministic", followups=advice.followups[:3],
            )

        # A6: live-draft questions (available-only category leaders, strategy fit, now-or-wait, category
        # standing, pick effect, alternatives) and positional depth. Read-only; never drafts or queues.
        if session_state is not None:
            from ami_assistant.draft_coach import DRAFT_COACH, handle_draft_question

            dc_log: list[dict[str, Any]] = []

            def _dc_call(name: str, args: dict[str, Any]) -> Any:
                res = REGISTRY.call(name, args, dataset=dataset, session=session, entitlement=entitlement)
                dc_log.append({"tool": name, "ok": res.ok, "ms": res.elapsed_ms, "error_code": res.error_code})
                return res

            t = time.perf_counter()
            drafted = handle_draft_question(session, q, dataset=dataset, call=_dc_call)
            if drafted is not None:
                timings["draft_coach_ms"] = _ms(t)
                timings["total_ms"] = _ms(t_all)
                if remember:
                    conv.add_turn(Turn(q, drafted.text, DRAFT_COACH, "app_data", [c["tool"] for c in dc_log]))
                    save_conversation(session_state, conv)
                return AmiResponse(
                    answer=drafted.text, intent=DRAFT_COACH, grounding="app_data",
                    grounding_label=GROUNDING_LABELS.get("app_data", ""), tools=dc_log,
                    context_summary=ctx.summary(), used_context=[drafted.kind], timings_ms=timings,
                    provider="deterministic", followups=drafted.followups[:3],
                )

        # A5: a strategic objective ("I want to build a strategy around power hitters") or a coaching
        # follow-up. Read-only: candidates come from the registry's tools; saving goes through proposals.
        if session_state is not None:
            from ami_assistant.strategy_coach import handle_coach

            coach_log: list[dict[str, Any]] = []

            def _coach_call(name: str, args: dict[str, Any]) -> Any:
                res = REGISTRY.call(name, args, dataset=dataset, session=session, entitlement=entitlement)
                coach_log.append({"tool": name, "ok": res.ok, "ms": res.elapsed_ms, "error_code": res.error_code})
                return res

            t = time.perf_counter()
            coached = handle_coach(session, q, dataset=dataset, call=_coach_call, page=ctx.page)
            if coached is not None:
                timings["coach_ms"] = _ms(t)
                timings["total_ms"] = _ms(t_all)
                if remember:
                    conv.add_turn(Turn(q, coached, "strategy_coach", "app_data", [c["tool"] for c in coach_log]))
                    save_conversation(session_state, conv)
                from ami_assistant.followups import suggest_followups

                return AmiResponse(
                    answer=coached, intent="strategy_coach", grounding="app_data",
                    grounding_label=GROUNDING_LABELS.get("app_data", ""), tools=coach_log,
                    context_summary=ctx.summary(), timings_ms=timings, provider="deterministic",
                    followups=suggest_followups("strategy_coach", None, session),
                )

        # A2: "compare my top two first basemen" → players resolved from the user's own strategy first.
        t = time.perf_counter()
        from ami_assistant.strategy_research import (
            membership_line,
            membership_players,
            resolve_depth_question,
            resolve_top_question,
        )

        pre_log: list[dict[str, Any]] = []

        def _call(name: str, args: dict[str, Any]) -> Any:
            res = REGISTRY.call(name, args, dataset=dataset, session=session, entitlement=entitlement)
            pre_log.append({"tool": name, "ok": res.ok, "ms": res.elapsed_ms, "error_code": res.error_code})
            return res

        top = resolve_top_question(q, _call)
        depth = None if top is not None else resolve_depth_question(q, _call)
        if depth is not None or (top is not None and top.answer):
            timings["total_ms"] = _ms(t_all)
            return AmiResponse(
                answer=depth if depth is not None else top.answer, intent="my_strategy", grounding="app_data",
                grounding_label=GROUNDING_LABELS.get("app_data", ""), tools=pre_log,
                context_summary=ctx.summary(), timings_ms=timings, provider="deterministic",
            )
        routed_q = top.question if top is not None else q
        plan = Router(dataset).route(routed_q, ctx, conv)
        timings["route_ms"] = _ms(t)

        t = time.perf_counter()
        results: dict[str, list[Any]] = {}
        tool_log: list[dict[str, Any]] = list(pre_log)
        for call in plan.calls:
            res = REGISTRY.call(call.name, call.args, dataset=dataset, session=session, entitlement=entitlement)
            results.setdefault(call.name, []).append(res)
            tool_log.append({"tool": call.name, "ok": res.ok, "ms": res.elapsed_ms, "error_code": res.error_code})
        timings["tools_ms"] = _ms(t)

        t = time.perf_counter()
        provider = provider or DeterministicProvider(dataset.latest_season, dataset.first_season)
        composed = provider.compose(
            ComposeRequest(
                question=q,
                plan=plan,
                results=results,
                context=ctx.as_dict(),
                tool_schemas=REGISTRY.schemas(),
            )
        )
        timings["compose_ms"] = _ms(t)

        # A2: where the answer's players sit in the selected strategy (nothing when there is none).
        answer_text = composed.text
        if top is not None and top.lead:
            answer_text = top.lead + "\n\n" + answer_text
        names = membership_players(plan)
        if names and not getattr(plan, "clarification", ""):
            res = REGISTRY.call("strategy_membership", {"players": names}, dataset=dataset, session=session,
                                entitlement=entitlement)
            tool_log.append({"tool": "strategy_membership", "ok": res.ok, "ms": res.elapsed_ms,
                             "error_code": res.error_code})
            line = membership_line(res)
            if line:
                answer_text = answer_text + "\n\n" + line

        # The membership line is optional: a refused or empty lookup never marks the answer as failed.
        ok = all(entry["ok"] for entry in tool_log if entry["tool"] != "strategy_membership")
        if remember and session_state is not None:
            if plan.intent in STAT_INTENTS and ok:
                conv.remember(
                    intent=plan.intent,
                    player_ids=[p.player_id for p in plan.players],
                    player_names=[p.name for p in plan.players],
                    year_range=list(plan.year_range) if plan.year_range else None,
                    window=plan.window,
                    stats=plan.stats if plan.intent in ("compare", "leaderboard") else [],
                    position=plan.position,
                    page=ctx.page,
                )
            elif plan.intent == MY_STRATEGY:
                hint = next((c.args.get("name", "") for c in plan.calls if "name" in c.args), "")
                conv.remember(intent=plan.intent, page=ctx.page, subject_player=plan.subject,
                              strategy=hint, strategy_focus=plan.focus)
            elif plan.intent in FANTASY_INTENTS:
                # Same league/team every turn (resolved fresh); remember the slot, player and week.
                conv.remember(intent=plan.intent, position=plan.position, page=ctx.page,
                              subject_player=plan.subject, week=plan.week)
            conv.add_turn(Turn(q, answer_text, plan.intent, plan.grounding, [e["tool"] for e in tool_log]))
            save_conversation(session_state, conv)
        from ami_assistant.followups import suggest_followups

        followups = suggest_followups(plan.intent, plan, session,
                                      answer_ok=ok and not getattr(plan, "clarification", ""))
        timings["total_ms"] = _ms(t_all)
        return AmiResponse(
            followups=followups,
            answer=answer_text,
            intent=plan.intent,
            grounding=plan.grounding,
            grounding_label=GROUNDING_LABELS.get(plan.grounding, ""),
            basis=composed.basis,
            tools=tool_log,
            context_summary=ctx.summary(),
            used_context=list(plan.used_context),
            timings_ms=timings,
            provider=getattr(provider, "name", ""),
        )
    except Exception:
        log.exception("AMI assistant failed for page %s", active_page)
        timings["total_ms"] = _ms(t_all)
        return AmiResponse(
            answer="Sorry — I hit a problem answering that. Try rephrasing, or ask about a specific player or page.",
            intent="error",
            grounding="",
            grounding_label="",
            timings_ms=timings,
            error=True,
        )


# --- conversation layer (2026-12-07): references, active strategy, research focus -------------------------

_BARE_SAVE = re.compile(r"^\s*(?:please\s+)?(?:save|add|record|log|keep|store|remember|note)\s+(?:this|that|it|"
                        r"the\s+(?:finding|answer|result|research|comparison)|(?:this|that)\s+(?:finding|result|"
                        r"comparison|research|answer|observation|note))(?:\s+(?:for\s+me|please))?\s*[.!]?\s*$", re.I)
_MY_QUEUE = re.compile(r"\b(?:in|on|to|from|of|within)\s+(?:my|the)\s+(?:ranked\s+)?(?:queue|list|rankings?)\b", re.I)
_GLOBAL = re.compile(r"\bglobal\b", re.I)
# "Which player would help balance my lineup?" is a next-target question about the strategy, not "which one".
_STRATEGY_NEXT = re.compile(r"\bwhich\s+players?\s+(?:would|could|should|might)\s+(?:help|improve|balance|fill)\b", re.I)
# "1. **Aaron Judge** — …" (coach, strategy) and "1. Elly De La Cruz — 139 SB" (leaderboards, value boards).
_LIST_ITEM = re.compile(r"^\s*\d+\.\s+(?:\*\*)?(?P<name>[A-Z][^*—–\n]{2,40}?)(?:\*\*)?\s+(?:—|–|-)\s", re.M)
_BOLD = re.compile(r"\*\*(?P<name>[A-Z][^*]{2,40})\*\*")


def _resolved_names(ds: BaseballDataset | None, text: str) -> list[str]:
    if ds is None:
        return []
    from ami_assistant.players import RESOLVED, find_player_mentions

    return [m.resolution.player.name for m in find_player_mentions(ds, text)
            if m.resolution.status == RESOLVED and m.resolution.player]


def _answer_list(ds: BaseballDataset | None, answer: str) -> list[str]:
    """Players of a numbered list in the answer (“1. **Aaron Judge** — …”), in order."""
    if ds is None:
        return []
    from ami_assistant.players import RESOLVED, resolve_player

    out = []
    for m in _LIST_ITEM.finditer(answer or ""):
        res = resolve_player(ds, m.group("name").strip())
        if res.status == RESOLVED and res.player:
            out.append(res.player.name)
    return list(dict.fromkeys(out))


def ask(
    question: str,
    *,
    session_state: MutableMapping[str, Any] | None = None,
    active_page: str = "",
    yearly_df: pd.DataFrame | None = None,
    dataset: BaseballDataset | None = None,
    provider: AnswerProvider | None = None,
    remember: bool = True,
    entitlement: Any = None,
) -> AmiResponse:
    """One question → one answer, with conversation continuity.

    Before routing: AMI's temporary state is checked against the signed-in account (``owner``); natural
    references (“he”, “Elly”, “the other player”, “the first three”, “which one”) are rewritten to names from
    the research focus (``references``); “my queue” / a bare “save that finding” mean the **selected** Draft
    Strategy. After answering: the research focus (players discussed, last pair, last list) is updated.
    """
    from ami_assistant.owner import ensure_owner
    from ami_assistant.rank_between import RANK_BETWEEN, is_rank_between, rank_between
    from ami_assistant.references import resolve_references
    from ami_assistant.strategy_context import strategy_profile

    t_all = time.perf_counter()
    q = str(question or "").strip()[:MAX_QUESTION_CHARS]
    session = session_state
    try:
        if session is not None:
            ensure_owner(session)
        if dataset is None:
            dataset = dataset_from_yearly(yearly_df) if yearly_df is not None else load_standalone_dataset()
        ctx = build_ami_context(session or {}, active_page)
        conv = load_conversation(session)
        profile = strategy_profile(session)
        if conv.strategy_id and profile.strategy_id and conv.strategy_id != profile.strategy_id:
            conv.recommended = ""  # a recommendation was made for another strategy
        rw = resolve_references(q, conv, dataset, ctx.players, ctx.page)
        if rw.clarification:
            return AmiResponse(answer=rw.clarification, intent="clarify", grounding="", grounding_label="",
                               context_summary=ctx.summary(), timings_ms={"total_ms": _ms(t_all)},
                               provider="deterministic")
        q2, notes = rw.text, list(rw.notes)
        # Research about a saved strategy (who to add, how to research, does he fit, which of two, what next) before any
        # reader of the strategy: naming a strategy makes it the subject, not the question (owner 2026-12-10).
        if session is not None:
            from ami_assistant import research_coach as rcoach

            coached = rcoach.handle(session, q2, dataset=dataset, conv=conv, page=ctx.page, page_players=ctx.players,
                                    names=_resolved_names(dataset, q2))
            if coached is not None:
                done, plan = coached
                text = done.text if not notes else "_I took " + "; ".join(notes) + "._\n\n" + done.text
                if remember:
                    conv.add_turn(Turn(q, done.text, rcoach.INTENT, "app_data", ["strategy_fit"]))
                    if done.listed:
                        conv.note_players(done.listed, listed=True)
                        conv.player_names, conv.player_ids, conv.subject_player = [], [], ""
                    elif done.players:
                        conv.note_players(done.players, pair=done.pair)
                        conv.player_names, conv.player_ids = list(done.players[:1]), []
                        conv.recommended = done.players[0] if done.pair else ""
                    conv.strategy_focus = done.focus
                    conv.focus_page, conv.page = ctx.page, ctx.page
                    conv.strategy_id, conv.strategy = profile.strategy_id, plan.name
                    if plan.strategy_id != profile.strategy_id:  # another strategy was named: keep working on that one
                        conv.working_strategy_id, conv.working_strategy = plan.strategy_id, plan.name
                        conv.working_for = profile.strategy_id
                    save_conversation(session, conv)
                return AmiResponse(answer=text, intent=rcoach.INTENT, grounding="app_data",
                                   grounding_label=GROUNDING_LABELS.get("app_data", ""),
                                   tools=[{"tool": f"research_coach:{done.kind}", "ok": True, "ms": _ms(t_all), "error_code": ""}],
                                   context_summary=ctx.summary(), used_context=["strategy", "conversation"],
                                   timings_ms={"total_ms": _ms(t_all)}, provider="deterministic",
                                   followups=done.followups[:3])
        # Saved Draft Strategy requests are recognised by object and operation first (owner testing 2026-12-08:
        # "draft", "right now" and "add" used to win over "my … strategy"). Reads answer from the saved
        # strategy; changes become one proposal the user confirms.
        if session is not None:
            from ami_assistant import strategy_intent as si

            had_pending = bool(getattr(conv, "pending_strategy", None))
            handled = si.handle(q2, session, conv, ctx.page, dataset, original=q)
            if handled is None and had_pending and not conv.pending_strategy:
                fresh = load_conversation(session)  # persist only the cleared "Did you mean …?"
                fresh.pending_strategy = {}
                save_conversation(session, fresh)
            if handled is not None:
                text, s_intent, again = handled
                if s_intent in ("rerun", "delegate") and again:
                    save_conversation(session, conv)
                    if s_intent == "rerun":
                        return ask(again, session_state=session_state, active_page=active_page, dataset=dataset,
                                   provider=provider, remember=remember, entitlement=entitlement)
                    q2 = again
                else:
                    if s_intent == si.EDIT_INTENT:
                        # Only the readings that name a player this change is about ("him" inside the note's own
                        # words is the user's text, not a reference to resolve).
                        from ami_assistant.strategy_proposals import pending as _pending_edit

                        _pe = _pending_edit(session)
                        involved = [op.get("name") for op in (_pe.ops if _pe else []) if op.get("name")]
                        notes = [n for n in notes if any(f"**{x}**" in n for x in involved)]
                    if notes and s_intent != si.CLARIFY_INTENT:
                        text = "_I took " + "; ".join(notes) + "._\n\n" + text
                    if remember:
                        conv.add_turn(Turn(q, text, s_intent, "app_data", ["saved_strategy"]))
                        conv.intent = si.READ_INTENT if s_intent != si.CLARIFY_INTENT else conv.intent
                        conv.strategy_id = profile.strategy_id
                        conv.strategy = conv.working_strategy or profile.name
                        from ami_assistant.strategy_proposals import pending as _pending

                        p = _pending(session) if s_intent == si.EDIT_INTENT else None
                        touched = [op.get("name") for op in (p.ops if p else []) if op.get("name")]
                        if p and p.player:
                            touched = [p.player]
                        if touched:
                            conv.note_players(list(dict.fromkeys(touched))[:3])
                            conv.player_names, conv.player_ids = [touched[0]], []
                            conv.focus_page = ctx.page
                    save_conversation(session, conv)
                    return AmiResponse(answer=text, intent=s_intent, grounding="app_data",
                                       grounding_label=GROUNDING_LABELS.get("app_data", ""),
                                       tools=[{"tool": "saved_strategy", "ok": True, "ms": _ms(t_all), "error_code": ""}],
                                       context_summary=ctx.summary(), used_context=["strategy", "conversation"],
                                       timings_ms={"total_ms": _ms(t_all)}, provider="deterministic",
                                       followups=si.followups(s_intent, session, conv))
        if profile.has_strategy:
            if _BARE_SAVE.match(q2):
                q2 = q2.rstrip(" .!") + " to my strategy"
                notes.append(f"“save” as a save to your selected strategy **{profile.name}**")
            elif _MY_QUEUE.search(q2) and not _GLOBAL.search(q2) and re.search(
                    r"\b(?:move|bump|raise|lower|drop|put|rank|add|remove|pin|unpin)\b", q2, re.I):
                q2 = _MY_QUEUE.sub(f"in my {profile.name} strategy", q2, count=1)
                notes.append(f"“my queue” as the ranked queue of your selected strategy **{profile.name}** "
                             "(say “Global Queue” for that one)")
        # "Move Judge higher in my Global Queue": AMI never changes the Global Queue — say so plainly, with where.
        if _GLOBAL.search(q2) and re.search(r"\b(?:move|bump|raise|lower|drop|put|add|remove|pin|unpin|re-?order)\b",
                                            q2, re.I):
            text = ("**AMI doesn't change your Global Queue.** Edit it yourself on **Draft Strategy · PRO** (its "
                    "**Global Queue** tab), or copy a strategy's order into it with **Replace Global Queue with This "
                    "Strategy**, which shows the change and asks first. " +
                    (f"I can propose the same change to your selected strategy **{profile.name}** — say “move him "
                     "higher in my queue”." if profile.has_strategy else ""))
            return AmiResponse(answer=text, intent="action_request", grounding="", grounding_label="",
                               context_summary=ctx.summary(), timings_ms={"total_ms": _ms(t_all)},
                               provider="deterministic")
        names = _resolved_names(dataset, q2)
        # "Who are my best alternatives?" during a draft names nobody: alternatives to the current top recommendation
        # (cloud QA 2026-12-08: it fell through to an all-time OPS leaderboard).
        if not names and re.search(r"\balternatives?\b|\bbackups?\b|\bplan b\b", q2, re.I) and ctx.draft:
            from ami_assistant.tools.draft import _snapshot

            dsnap, _dproj = _snapshot(session or {})
            recs = [r for r in dsnap.get("recommended_players") or [] if isinstance(r, dict) and r.get("player")]
            if recs:
                top = str(recs[0]["player"])
                q2 = f"Who are some alternatives to {top}?"
                notes.append(f"“alternatives” as alternatives to your top recommendation **{top}**")
                names = [top]

        if is_rank_between(q2) and len(names) < 2 and re.search(r"\b(?:which|who)\b", q2, re.I) \
                and not re.search(r"\b(?:draft|available|next|now|pick)\b", q2, re.I) \
                and not (profile.has_strategy and _STRATEGY_NEXT.search(q2)) \
                and not (profile.has_strategy and re.search(r"\bwho\s+should\s+i\s+rank\s+(?:higher|up)\b", q2, re.I)):
            options = ", ".join(f"**{n}**" for n in conv.discussed[:3])
            text = ("Which players should I rank against each other?" +
                    (f" We've discussed {options}." if options else " Name two players."))
            return AmiResponse(answer=text, intent="clarify", grounding="", grounding_label="",
                               context_summary=ctx.summary(), timings_ms={"total_ms": _ms(t_all)},
                               provider="deterministic")

        from ami_assistant.research_explain import WHY_RANKED, explain_decline, is_decline_question, why_ranked_lead

        # "Why did Betts's numbers decline?": playing time vs hitting rates, season by season, with age.
        if is_decline_question(q2) and len(names) == 1:
            text = explain_decline(dataset, names[0])
            if text:
                if notes:
                    text = "_I took " + "; ".join(notes) + "._\n\n" + text
                if remember and session is not None:
                    conv.add_turn(Turn(q, text, "decline_explain", "app_data", ["season_table"]))
                    conv.note_players(names)
                    conv.player_names, conv.player_ids = list(names), []
                    conv.focus_page, conv.page = ctx.page, ctx.page
                    save_conversation(session, conv)
                return AmiResponse(answer=text, intent="decline_explain", grounding="app_data",
                                   grounding_label=GROUNDING_LABELS.get("app_data", ""),
                                   tools=[{"tool": "season_table", "ok": True, "ms": _ms(t_all), "error_code": ""}],
                                   context_summary=ctx.summary(), used_context=["conversation"],
                                   timings_ms={"total_ms": _ms(t_all)}, provider="deterministic",
                                   followups=[f"Is {names[0]} improving or declining over three seasons?",
                                              f"Does {names[0]} fit my strategy?"] if profile.has_strategy else
                                   [f"How has {names[0]}'s power changed?"])

        if (is_rank_between(q2) or WHY_RANKED.search(q2)) and len(names) == 2:
            from ami_assistant.settings_context import ami_settings as _effective
            from ami_assistant.strategy_review import queue_names as _queue_names

            ranked = rank_between(names, dataset, profile, queue=_queue_names(session or {}), settings=_effective(session))
            if ranked is not None:
                text = ranked.text
                if WHY_RANKED.search(q2):  # "Why is Witt ranked higher than Freeman?": the user's own ranking first
                    lead = why_ranked_lead(session or {}, profile, names)
                    if lead:
                        text = lead + "\n\n" + text
                if notes:
                    text = "_I took " + "; ".join(notes) + "._\n\n" + text
                if remember and session is not None:
                    conv.add_turn(Turn(q, ranked.finding or ranked.text, RANK_BETWEEN, "app_data", ["season_table"]))
                    conv.note_players(ranked.pair, pair=True)
                    conv.focus_page = ctx.page
                    conv.recommended = ranked.winner
                    conv.strategy_id = profile.strategy_id
                    conv.page = ctx.page
                    # A saved finding about this comparison is filed under the recommended player.
                    conv.player_names = [ranked.winner]
                    conv.player_ids = []
                    save_conversation(session, conv)
                return AmiResponse(answer=text, intent=RANK_BETWEEN, grounding="app_data",
                                   grounding_label=GROUNDING_LABELS.get("app_data", ""),
                                   tools=[{"tool": "rank_between", "ok": True, "ms": _ms(t_all), "error_code": ""}],
                                   context_summary=ctx.summary(), used_context=["conversation", "strategy"],
                                   timings_ms={"total_ms": _ms(t_all)}, provider="deterministic",
                                   followups=ranked.followups)

        # "Find strong RBI producers with a minimum .260 batting average" (Scenario E, cloud QA 2026-12-08: these fell
        # to the generic reply). Named categories + floors, ranked over the effective window. Also while coaching: an
        # explicit "find players with HR, RBI and SB" is a direct question (it needs a finder verb and named
        # categories, so coaching follow-ups like "show me more candidates" never land here) — cloud QA ami-only-2.
        from ami_assistant import category_research as cres

        if not names and cres.is_category_research(q2):
            from ami_assistant.strategy_review import _resolve, queue_names

            queued = tuple(pid for pid in (_resolve(dataset, n) for n in queue_names(session or {})) if pid)
            found = cres.answer(q2, dataset=dataset, session=session, exclude_ids=queued)
            if found is not None:
                text = found.text if not notes else "_I took " + "; ".join(notes) + "._\n\n" + found.text
                if queued:
                    text += "\n\n_Players already in your selected strategy are left out._"
                if remember and session is not None:
                    conv.add_turn(Turn(q, text, "category_research", "app_data", ["season_table"]))
                    if found.listed:
                        conv.note_players(found.listed, listed=True)
                        conv.player_names, conv.player_ids = [], []
                    conv.focus_page, conv.page = ctx.page, ctx.page
                    save_conversation(session, conv)
                return AmiResponse(answer=text, intent="category_research", grounding="app_data",
                                   grounding_label=GROUNDING_LABELS.get("app_data", ""),
                                   tools=[{"tool": "candidate_ranking", "ok": True, "ms": _ms(t_all), "error_code": ""}],
                                   context_summary=ctx.summary(), used_context=["settings", "conversation"],
                                   timings_ms={"total_ms": _ms(t_all)}, provider="deterministic",
                                   followups=found.followups[:3])

        # Questions about the selected strategy itself (fit, weaknesses, concentration, next targets, who to move
        # higher) — answered from the strategy's queue and categories. An active coaching goal keeps its own
        # candidate list ("show me more" there pages the coach's list).
        from ami_assistant.strategy_coach import load_coach
        from ami_assistant.strategy_review import NEXT, STRATEGY_REVIEW, handle_strategy_review

        # Not isinstance(session, dict): the running app's session is Streamlit's own mapping, so this never applied there.
        coaching = session is not None and load_coach(session) is not None
        if not (coaching and NEXT.search(q2)) and not re.search(r"\b(?:global queue|draft (?:next|now))\b", q2, re.I):
            last_next = conv.strategy_focus.startswith("next:") and conv.turns and conv.turns[-1].intent == STRATEGY_REVIEW
            review = handle_strategy_review(session or {}, q2, dataset=dataset, profile=profile, page=ctx.page)
            if review is not None and review.kind == "next" and re.search(r"\bmore\b", q2, re.I) and last_next:
                from ami_assistant.strategy_review import candidates, queue_names

                review = candidates(dataset, profile, queue_names(session or {}),
                                    offset=int(conv.strategy_focus.split(":")[1]) + 6)
            if review is not None:
                text = review.text if not notes else "_I took " + "; ".join(notes) + "._\n\n" + review.text
                if remember and session is not None:
                    conv.add_turn(Turn(q, review.text, STRATEGY_REVIEW, "app_data", ["season_table", "strategy"]))
                    if review.listed:
                        conv.note_players(review.listed, listed=True)
                        conv.player_names, conv.player_ids, conv.subject_player = [], [], ""  # a saved list: general finding
                        shown = re.search(r"^\s*(\d+)\.", review.text, re.M)
                        conv.strategy_focus = f"next:{int(shown.group(1)) - 1 if shown else 0}"
                    elif review.players:
                        conv.note_players(review.players)
                        conv.player_names = list(review.players[:1])
                        conv.player_ids = []
                    conv.focus_page, conv.page, conv.strategy_id = ctx.page, ctx.page, profile.strategy_id
                    save_conversation(session, conv)
                return AmiResponse(answer=text, intent=STRATEGY_REVIEW, grounding="app_data",
                                   grounding_label=GROUNDING_LABELS.get("app_data", ""),
                                   tools=[{"tool": f"strategy_review:{review.kind}", "ok": True, "ms": _ms(t_all),
                                           "error_code": ""}],
                                   context_summary=ctx.summary(), used_context=["strategy", "conversation"],
                                   timings_ms={"total_ms": _ms(t_all)}, provider="deterministic",
                                   followups=review.followups[:3])

        resp = _ask_core(q2, session_state=session_state, active_page=active_page, dataset=dataset,
                         provider=provider, remember=remember, entitlement=entitlement)
        # A draft question with no draft open: keep the honest answer, add what's useful before a draft.
        if not resp.error and "no draft in progress" in resp.answer.lower():
            from ami_assistant.research_explain import predraft_addendum

            extra = predraft_addendum(dataset, profile, session or {}, q2)
            if extra:
                resp.answer = resp.answer + "\n\n" + extra
        if notes and not resp.error:
            resp.answer = "_I took " + "; ".join(notes) + "._\n\n" + resp.answer
            resp.used_context = list(resp.used_context) + ["conversation"]
        if remember and session is not None and not resp.error and resp.intent == "strategy_save":
            # A proposal built by the existing handlers ("Add Francisco Lindor to my strategy"): its player is now
            # the one under discussion, so "put him first" means him (cloud QA 2026-12-08: it meant the previous one).
            from ami_assistant.strategy_proposals import pending as _pending_after

            _pa = _pending_after(session)
            touched = [n for n in ([_pa.player] if _pa and _pa.player else
                                   [op.get("name") for op in (_pa.ops if _pa else [])]) if n]
            if touched:
                conv = load_conversation(session)
                conv.note_players(list(dict.fromkeys(touched))[:3])
                conv.player_names, conv.player_ids = [touched[0]], []
                conv.focus_page = ctx.page
                save_conversation(session, conv)
        if remember and session is not None and not resp.error and resp.intent != "strategy_save":
            conv = load_conversation(session)  # the core may have added a turn
            listed = _answer_list(dataset, resp.answer)
            if names:
                if conv.recommended and conv.recommended not in names:
                    conv.recommended = ""
                conv.note_players(names, pair=len(names) == 2)
                conv.focus_page = ctx.page
            if len(listed) >= 2:
                conv.note_players(listed, listed=True)
                conv.focus_page = ctx.page
            elif not names and ctx.players and not conv.discussed:
                conv.note_players([p.split(" (")[0] for p in ctx.players[:1]])
            conv.strategy_id = profile.strategy_id
            conv.page = ctx.page
            save_conversation(session, conv)
        resp.timings_ms["total_ms"] = _ms(t_all)
        return resp
    except Exception:
        log.exception("AMI conversation layer failed for page %s", active_page)
        return _ask_core(q, session_state=session_state, active_page=active_page, yearly_df=yearly_df,
                         dataset=dataset, provider=provider, remember=remember, entitlement=entitlement)
