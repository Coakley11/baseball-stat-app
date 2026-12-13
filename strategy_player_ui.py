"""Saved Draft Strategies on the research pages (Pro): does this player fit, and "Add to <strategy>".

One component for every page. It is drawn by the app's shared player actions, so Trend Value, Valuation, Compare Players,
Sleepers, Leaderboards, ML Predictions and the draft pages behave alike. Fit comes from ``strategy_fit``, the evaluation
AMI uses. The strategies are read from the signed-in account's own storage; only player statistics are shared in the cache.

"Add to <strategy>" saves one player to that strategy at once. The Global Queue, other strategies and unsaved edits in the
Draft Strategy editor are not touched; no pick, roster or waiver move is made.
"""

from __future__ import annotations

from typing import Any, Iterable

import draft_strategy_store as store
import draft_strategy_v2 as v2
import draft_strategy_work as work

SELECTED_KEY = work.SELECTED_KEY  # saved with the account
RESULT_KEY = "_strategy_add_result"
CHOOSE = "Choose a strategy…"  # the "Add to" choice when no strategy is selected
LISTED = 6


def strategies(session: Any) -> list[dict[str, Any]]:
    """This account's saved strategies; [] for Free, signed out, or when they cannot be read."""
    try:
        return [s for s in v2.list_strategies_v2(session) if s.get("id")]
    except store.StrategyError:
        return []


def selected(session: Any, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The account's selected strategy (``draft_strategy_work.selected_id``), or None when none is selected or it no
    longer exists: then no fit is shown and nothing is the default target (owner 2026-12-13: never the strategy open in
    the editor, never a guess). With its unsaved changes when it is open in the editor, so an indicator matches what
    the user sees there."""
    by_id = {str(s["id"]): s for s in rows}
    sid = work.selected_id(session, by_id)
    if sid not in by_id:
        return None
    rec = (session.get(work.WORK_KEY) or {}).get(sid)
    return rec["strategy"] if isinstance(rec, dict) and rec.get("strategy") else by_id[sid]


class Judge:
    """The selected strategy applied to players. ``None`` from ``of`` = nothing to say (unknown or ambiguous name)."""

    def __init__(self, session: Any, strategy: dict[str, Any], yearly: Any) -> None:
        from ami_assistant.data import dataset_from_yearly, load_standalone_dataset
        from ami_assistant.settings_context import ami_settings
        from ami_assistant.strategy_context import strategy_profile

        sid = str(strategy["id"])
        self.name = str(strategy["name"])
        self.ds = dataset_from_yearly(yearly) if yearly is not None else load_standalone_dataset()
        self.profile = strategy_profile({work.SELECTED_KEY: sid, work.WORK_KEY: {sid: {"strategy": strategy}}})
        self.queue = [str(e.get("name") or "") for e in strategy.get("queue") or [] if e.get("name")]
        self.settings = ami_settings(session)

    def of(self, player: Any) -> Any:
        import strategy_fit as sf

        t = sf.table(self.ds, self.profile, self.queue, settings=self.settings)
        pid = t.ids.get(sf.plain_name(player))
        return sf.evaluate(self.ds, self.profile, self.queue, pid, settings=self.settings) if pid else None

    @property
    def window(self) -> int:
        return int(self.settings.window)


def _judge(session: Any, yearly: Any) -> Judge | None:
    strategy = selected(session, strategies(session))
    return Judge(session, strategy, yearly) if strategy else None


def headline(fit: Any, name: str) -> str:
    import strategy_fit as sf

    if fit.verdict == sf.STRONG:
        return f"★ **Fits your {name} strategy**"
    if fit.verdict == sf.MODERATE:
        return f"★ **Fits your {name} strategy moderately**"
    if fit.verdict == sf.FAILS:
        return f"**Does not meet a requirement of {name}:** {fit.failed[0]}"
    if fit.verdict == sf.UNKNOWN:
        return f"**Not enough data to judge the fit with {name}:** {fit.concerns[0]}"
    return f"**{fit.label} for {name}**"


def reasons(fit: Any) -> str:
    """What helps and what to watch, in one or two lines."""
    def cap(text: str) -> str:
        return text[:1].upper() + text[1:]

    bits = []
    if fit.good:
        bits.append("✅ " + " · ".join(cap(g) for g in fit.good[:3]))
    watch = [] if fit.verdict == "unknown" else [*fit.failed[1:], *fit.concerns]  # an unknown's reason is in the headline
    if watch:
        bits.append("⚠️ " + " · ".join(cap(c) for c in watch[:2]))
    return "  \n".join(bits)


def add(session: Any, strategy_id: str, player: str) -> tuple[bool, str]:
    """Save one player to the end of a strategy. Unsaved edits in the editor stay unsaved."""
    try:
        stored = v2.get_strategy_v2(session, strategy_id)
        name = str(stored["name"])
        if _place(stored, player):
            return False, f"{player} is already in {name}. Nothing was changed."
        saved = v2.save_strategy_v2(session, v2.insert(stored, {"name": player}, source="research"), stored["revision"])
        if not _place(v2.get_strategy_v2(session, strategy_id), player):
            return False, f"{player} could not be confirmed in {name}. Check the strategy on Draft Strategy."
    except store.StrategyError as exc:
        return False, f"{exc}" + ("" if "nothing was" in str(exc).lower() else " Nothing was saved.")
    records = session.get(work.WORK_KEY)
    rec = records.get(strategy_id) if isinstance(records, dict) else None
    if isinstance(rec, dict):
        if rec.get("dirty") and not _place(rec["strategy"], player):
            # The same addition on top of the user's unsaved edits, which now start from the version just saved.
            mine = v2.insert(rec["strategy"], {"name": player}, source="research")
            mine = {**mine, "updated_at": saved["updated_at"], "revision": max(mine["revision"], saved["revision"] + 1)}
            records[strategy_id] = {**rec, "strategy": mine, "base_revision": saved["revision"], "base_updated_at": saved["updated_at"]}
        elif rec.get("dirty"):
            records[strategy_id] = {**rec, "strategy": {**rec["strategy"], "updated_at": saved["updated_at"],
                                                        "revision": max(rec["strategy"]["revision"], saved["revision"] + 1)},
                                    "base_revision": saved["revision"], "base_updated_at": saved["updated_at"]}
        else:
            records[strategy_id] = work._record(saved)
    return True, f"{player} added to {name} (#{_place(saved, player)}). Your Global Queue was not changed."


def _place(strategy: dict[str, Any], player: str) -> int:
    from strategy_fit import plain_name

    want = plain_name(player)
    return next((i for i, e in enumerate(strategy.get("queue") or [], 1) if plain_name(e.get("name")) == want), 0)


def _on_add(session: Any, pick_key: str, options: dict[str, str], only: str, player: str, key: str) -> None:
    sid = only or options.get(str(session.get(pick_key) or ""), "")
    ok, message = add(session, sid, player) if sid else (False, "Choose a strategy. Nothing was saved.")
    session[RESULT_KEY] = {"key": key, "ok": ok, "message": message}


def render_player(st: Any, session: Any, player: str, *, key: str, yearly: Any = None, icon: str | None = None, current: bool = True) -> None:
    """In a player's actions: the fit with the selected strategy, and "Add to" any saved strategy."""
    rows = strategies(session)
    if not rows or not player:
        return
    chosen = selected(session, rows)
    if chosen is not None:
        try:
            judge = Judge(session, chosen, yearly)
            fit = judge.of(player)
        except Exception:
            judge, fit = None, None  # an indicator never breaks a page
        if fit is not None:
            st.markdown(headline(fit, judge.name))
            why = reasons(fit)
            if why:
                st.caption(why + f"  \nLast {judge.window} seasons.")
    if current:
        ordered = sorted(rows, key=lambda s: chosen is None or str(s["id"]) != str(chosen["id"]))
        # No selected strategy: nothing is pre-chosen (owner 2026-12-13); the user picks the strategy by name.
        options = ({} if chosen is not None else {CHOOSE: ""}) | {str(s["name"]): str(s["id"]) for s in ordered}
        pick_key = f"{key}_strategy_pick"
        left, right = st.columns([3, 2], vertical_alignment="bottom")
        with left:
            name = st.selectbox("Add to a saved strategy", list(options), key=pick_key,
                                help="Saves this player to the strategy you choose. Your Global Queue and other strategies stay as they are.")
        target = next((s for s in ordered if str(s["name"]) == name), None)
        place = _place(target, player) if target is not None else 0
        with right:
            st.button("Add to a strategy" if target is None else f"In {name} (#{place})" if place else f"Add to {name}",
                      key=f"{key}_strategy_add_button", icon=icon, disabled=bool(place) or target is None,
                      use_container_width=True, on_click=_on_add, args=(session, pick_key, options, "", player, key))
    _result(st, session, key)


def _result(st: Any, session: Any, key: str) -> None:
    got = session.get(RESULT_KEY)
    if isinstance(got, dict) and got.get("key") == key:
        session.pop(RESULT_KEY, None)
        (st.success if got.get("ok") else st.warning)(got["message"])


def render_list(st: Any, session: Any, players: Iterable[str], *, key: str, yearly: Any = None) -> None:
    """For a page's list of players: who fits the selected strategy, with the reasons one click away."""
    names = list(dict.fromkeys(str(p).strip() for p in players if str(p).strip()))
    if not names:
        return
    try:
        judge = _judge(session, yearly)
        if judge is None:
            return
        found = [(n, f) for n, f in ((n, judge.of(n)) for n in names) if f is not None]
    except Exception:
        return
    good = sorted((x for x in found if x[1].fits), key=lambda x: (x[1].verdict != "strong", -x[1].score))
    if not found:
        return
    if len(names) == 1:
        n, f = found[0]
        st.markdown(f"{headline(f, judge.name)} — {n}")
        if reasons(f):
            st.caption(reasons(f))
        return
    if not good:
        st.caption(f"None of these {len(names)} players is a good fit for your {judge.name} strategy.")
        return
    more = f" and {len(good) - LISTED} more" if len(good) > LISTED else ""
    with st.expander(f"★ Fits your {judge.name} strategy: " + ", ".join(n for n, _f in good[:3])
                     + (f" +{len(good) - 3}" if len(good) > 3 else ""), expanded=False):
        for n, f in good[:LISTED]:
            st.markdown(f"★ **{n}** · {f.label}" + (f" · already #{f.in_queue} in {judge.name}" if f.in_queue else ""))
            st.caption(reasons(f))
        st.caption(f"{len(good)} of {len(names)} listed players fit{more}. From your saved objectives and the last {judge.window} "
                   "seasons, the same check AMI uses.")
