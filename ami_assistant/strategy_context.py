"""The strategy AMI should assume: the Draft Strategy the user has selected, plus this session's coaching goal.

Owner testing 2026-12-07: the context line showed "Strategy: Good balanced lineup" but answers ignored it.
This module is the one place answers get the *working* strategy from, so every handler sees the same thing:

* ``selected`` — the account's selected Pro strategy (``draft_strategy_work.selected_id``): id, name, approach,
  category priorities. Its editor working copy when open in this session, else the saved strategy (read only, never
  written). Opening or editing another strategy in the editor does not change it (owner 2026-12-13); with none
  selected, the strategy open in the editor is used.
* ``objectives`` — what the strategy is *for*: the temporary coaching objective if one is active
  (``strategy_coach``), otherwise inferred from the selected strategy's name / approach / categories
  ("Good balanced lineup" → balanced). Inferred objectives are labelled as such.
* ``floors`` — rate-stat floors from coaching ("without sacrificing batting average").

Temporary coaching context and the saved strategy stay separate: nothing here is ever saved.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from ami_assistant.safety import clean_text

_APPROACH_OBJECTIVE = {"balanced": "balanced", "value_based": "young_value", "positional_scarcity": "scarcity",
                       "roster_aware": "league_categories"}


@dataclass(frozen=True)
class StrategyProfile:
    strategy_id: str = ""
    name: str = ""
    approach: str = ""
    categories: tuple[str, ...] = ()
    unsaved: bool = False
    never_saved: bool = False
    objectives: tuple[str, ...] = ()       # strategy_coach objective ids
    objective_names: str = ""
    objective_source: str = ""             # "coaching" | "strategy" | ""
    floors: dict[str, float] = field(default_factory=dict)
    saved_objectives: Any = None           # strategy_objectives.Objectives saved on the strategy (or None)
    floors_source: str = ""                # "saved" | "coaching" | ""

    @property
    def has_strategy(self) -> bool:
        return bool(self.name)

    def wants(self, objective_id: str) -> bool:
        return objective_id in self.objectives

    def label(self) -> str:
        """“your selected strategy **Good balanced lineup** (balanced production …)”."""
        if not self.name and not self.objective_names:
            return ""
        if self.name and self.objective_names:
            return f"your selected strategy **{self.name}** ({self.objective_names.lower()})"
        if self.name:
            return f"your selected strategy **{self.name}**"
        return f"your goal ({self.objective_names.lower()})"


def selected_record(session: Mapping[str, Any] | None) -> tuple[str, dict[str, Any]]:
    """(id, working-copy record) of the strategy the app evaluates: the account's selected strategy
    (``draft_strategy_work.selected_id``), never simply the one open in the editor (owner 2026-12-13). Its working
    copy when this session has one (unsaved edits included, as the user sees it), else the saved strategy through the
    per-session read cache. With none selected (or the selected one gone), the strategy open in the editor."""
    if not session:
        return "", {}
    import draft_strategy_work as work

    recs = session.get(work.WORK_KEY)
    recs = recs if isinstance(recs, dict) else {}
    chosen = str(session.get(work.SELECTED_KEY) or "")
    for sid in dict.fromkeys(s for s in (chosen, str(session.get(work.OPEN_KEY) or "")) if s):
        rec = recs.get(sid)
        if isinstance(rec, dict) and isinstance(rec.get("strategy"), dict):
            return sid, rec
        if sid == chosen:
            try:
                import draft_strategy_v2 as v2

                return sid, {"strategy": v2.get_strategy_v2(session, sid)}  # type: ignore[arg-type]
            except Exception as exc:
                if "no longer exists" in str(exc):
                    continue  # the selected strategy was deleted: the editor's strategy, as with none selected
                return "", {}  # signed out or storage unavailable: no strategy rather than another one
    return "", {}


def selected_strategy(session: Mapping[str, Any] | None) -> dict[str, Any]:
    """{id, name, approach, categories, unsaved, never_saved} of the selected strategy (``selected_record``), or {}."""
    open_id, rec = selected_record(session)
    strategy = rec.get("strategy") if isinstance(rec, dict) else None
    if not isinstance(strategy, dict) or not clean_text(strategy.get("name"), 60):
        return {}
    prefs = strategy.get("preferences") if isinstance(strategy.get("preferences"), dict) else {}
    return {
        "id": str(open_id),
        "name": clean_text(strategy.get("name"), 60),
        "approach": clean_text(strategy.get("approach"), 30),
        "categories": tuple(clean_text(c, 12) for c in prefs.get("category_priorities") or [] if clean_text(c, 12)),
        "unsaved": bool(rec.get("dirty")),
        "never_saved": bool(rec.get("new")),
    }


def strategy_profile(session: Mapping[str, Any] | None) -> StrategyProfile:
    from ami_assistant import strategy_coach as coach

    sel = selected_strategy(session)
    objectives: list[str] = []
    source = ""
    floors: dict[str, float] = {}
    st = coach.load_coach(session) if session is not None else None  # load_coach may pop an expired goal
    if st is not None:
        objectives, source, floors = list(st.objectives), "coaching", dict(st.floors or {})
    elif sel:
        text = " ".join([sel["name"], sel.get("approach", "").replace("_", " ")])
        ranked = coach.score_objectives(text)
        if ranked:
            best = ranked[0][0]
            objectives = [o.id for s, o in ranked if s >= best * 0.6][:2]
        elif sel.get("approach") in _APPROACH_OBJECTIVE:
            objectives = [_APPROACH_OBJECTIVE[sel["approach"]]]
        source = "strategy" if objectives else ""
        if "balanced" in objectives and not floors:
            floors = {}  # balanced builds protect AVG by default (advice only; never applied)
    saved = None
    floors_source = "coaching" if floors else ""
    if sel:
        from ami_assistant import strategy_objectives as so

        saved = so.saved_for(session, sel.get("id", ""))
        if saved.empty():
            saved = None
        elif not floors:
            # Saved requirements apply unless this conversation set its own (temporary) condition.
            floors = {("BA" if k == "AVG" else k): v for k, v in saved.requirements.items() if k != "G"}
            floors_source = "saved" if floors else ""
    names = " + ".join(coach._BY_ID[i].name for i in objectives if i in coach._BY_ID)
    return StrategyProfile(
        strategy_id=sel.get("id", ""), name=sel.get("name", ""), approach=sel.get("approach", ""),
        categories=tuple(sel.get("categories") or ()), unsaved=bool(sel.get("unsaved")),
        never_saved=bool(sel.get("never_saved")), objectives=tuple(objectives), objective_names=names,
        objective_source=source, floors=floors, saved_objectives=saved, floors_source=floors_source,
    )
