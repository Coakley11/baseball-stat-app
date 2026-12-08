"""Follow-up memory: the subject of the last answer, so "what about the last three years?"
and "who had more power?" keep the same players without repeating them.

Kept in the user's own session only (``SESSION_KEY``); it is not in any persistence
allowlist, so it is never saved to the cloud workspace.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, MutableMapping

SESSION_KEY = "_ami_assistant_conversation"
MAX_TURNS = 8


@dataclass
class Turn:
    question: str
    answer: str
    intent: str
    grounding: str
    tools: list[str] = field(default_factory=list)


@dataclass
class ConversationState:
    intent: str = ""
    player_ids: list[str] = field(default_factory=list)
    player_names: list[str] = field(default_factory=list)
    year_range: list[int] | None = None
    window: int | None = None
    stats: list[str] = field(default_factory=list)
    position: str = ""
    page: str = ""
    # Fantasy follow-ups: the roster player last discussed (as typed) and the week.
    subject_player: str = ""
    week: int | None = None
    # my_strategy follow-ups: the strategy name the user typed (empty = the selected one) and the focus.
    strategy: str = ""
    strategy_focus: str = ""
    turns: list[Turn] = field(default_factory=list)
    # Research focus (2026-12-07, conversational memory): who the conversation is about, so "he", "the other
    # player", "those players", "the first three" and "which one" resolve. Names only (app data), newest first.
    discussed: list[str] = field(default_factory=list)   # players talked about, most recent first
    pair: list[str] = field(default_factory=list)        # the last two players compared
    candidates: list[str] = field(default_factory=list)  # the last list AMI showed, in order
    recommended: str = ""                                # the player AMI last recommended between options
    strategy_id: str = ""                                # the strategy selected when the focus was built
    owner: str = ""                                      # owner.owner_key() of the account it belongs to
    focus_page: str = ""                                 # the page the current focus (players/pair) was built on
    # Strategy continuity (owner testing 2026-12-08): the saved strategy this conversation is working on once the
    # user names (or confirms) it, valid only while the editor's selection is the one it was set under.
    working_strategy_id: str = ""
    working_strategy: str = ""
    working_for: str = ""                                # the selected strategy id when working_strategy was set
    pending_strategy: dict = field(default_factory=dict)  # "Did you mean …?" awaiting yes/no
    reasons: dict = field(default_factory=dict)          # player (folded) -> the reason the user stated for him

    def note_players(self, names: list[str], *, listed: bool = False, pair: bool = False) -> None:
        names = [n for n in dict.fromkeys(str(x) for x in names if x)]
        if not names:
            return
        for n in reversed(names[:3] if listed else names):
            if n in self.discussed:
                self.discussed.remove(n)
            self.discussed.insert(0, n)
        del self.discussed[8:]
        if listed and len(names) >= 2:
            self.candidates = names[:15]
        if pair and len(names) == 2:
            self.pair = list(names)

    def remember(
        self,
        *,
        intent: str,
        player_ids: list[str] | None = None,
        player_names: list[str] | None = None,
        year_range: list[int] | None = None,
        window: int | None = None,
        stats: list[str] | None = None,
        position: str = "",
        page: str = "",
        subject_player: str = "",
        week: int | None = None,
        strategy: str | None = None,
        strategy_focus: str = "",
    ) -> None:
        """Update the subject only with what this turn actually established."""
        self.intent = intent
        if player_ids:
            # New subject: its range is whatever this turn used (None = full careers).
            self.player_ids = list(player_ids)[:3]
            self.player_names = list(player_names or [])[:3]
            self.year_range = list(year_range) if year_range else None
        elif year_range:
            self.year_range = list(year_range)
        if window:
            self.window = int(window)
        if stats:
            self.stats = list(stats)
        if position:
            self.position = position
        if subject_player:
            self.subject_player = subject_player
        if week:
            self.week = int(week)
        if strategy is not None:
            self.strategy = str(strategy)[:60]
        if strategy_focus:
            self.strategy_focus = strategy_focus
        self.page = page or self.page

    def add_turn(self, turn: Turn) -> None:
        self.turns.append(turn)
        del self.turns[:-MAX_TURNS]

    def has_subject(self) -> bool:
        return bool(self.player_ids or self.position or self.intent)

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "player_ids": list(self.player_ids),
            "player_names": list(self.player_names),
            "year_range": list(self.year_range) if self.year_range else None,
            "window": self.window,
            "stats": list(self.stats),
            "position": self.position,
            "page": self.page,
            "subject_player": self.subject_player,
            "week": self.week,
            "strategy": self.strategy,
            "strategy_focus": self.strategy_focus,
            "turns": [t.__dict__.copy() for t in self.turns],
            "discussed": list(self.discussed),
            "pair": list(self.pair),
            "candidates": list(self.candidates),
            "recommended": self.recommended,
            "strategy_id": self.strategy_id,
            "owner": self.owner,
            "focus_page": self.focus_page,
            "working_strategy_id": self.working_strategy_id,
            "working_strategy": self.working_strategy,
            "working_for": self.working_for,
            "pending_strategy": dict(self.pending_strategy),
            "reasons": dict(self.reasons),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "ConversationState":
        if not isinstance(raw, dict):
            return cls()
        state = cls(
            intent=str(raw.get("intent") or ""),
            player_ids=[str(x) for x in raw.get("player_ids") or []][:3],
            player_names=[str(x) for x in raw.get("player_names") or []][:3],
            year_range=list(raw["year_range"]) if raw.get("year_range") else None,
            window=raw.get("window"),
            stats=[str(x) for x in raw.get("stats") or []],
            position=str(raw.get("position") or ""),
            page=str(raw.get("page") or ""),
            subject_player=str(raw.get("subject_player") or ""),
            week=raw.get("week") if isinstance(raw.get("week"), int) else None,
            strategy=str(raw.get("strategy") or "")[:60],
            strategy_focus=str(raw.get("strategy_focus") or "")[:20],
            discussed=[str(x)[:60] for x in raw.get("discussed") or []][:8],
            pair=[str(x)[:60] for x in raw.get("pair") or []][:2],
            candidates=[str(x)[:60] for x in raw.get("candidates") or []][:15],
            recommended=str(raw.get("recommended") or "")[:60],
            strategy_id=str(raw.get("strategy_id") or "")[:40],
            owner=str(raw.get("owner") or "")[:16],
            focus_page=str(raw.get("focus_page") or "")[:60],
            working_strategy_id=str(raw.get("working_strategy_id") or "")[:40],
            working_strategy=str(raw.get("working_strategy") or "")[:60],
            working_for=str(raw.get("working_for") or "")[:40],
            pending_strategy={str(k)[:20]: str(v)[:500] for k, v in (raw.get("pending_strategy") or {}).items()}
            if isinstance(raw.get("pending_strategy"), dict) else {},
            reasons={str(k)[:60]: str(v)[:500] for k, v in list((raw.get("reasons") or {}).items())[-10:]}
            if isinstance(raw.get("reasons"), dict) else {},
        )
        for t in raw.get("turns") or []:
            if isinstance(t, dict):
                state.turns.append(
                    Turn(
                        question=str(t.get("question") or ""),
                        answer=str(t.get("answer") or ""),
                        intent=str(t.get("intent") or ""),
                        grounding=str(t.get("grounding") or ""),
                        tools=[str(x) for x in t.get("tools") or []],
                    )
                )
        return state


def load_conversation(session: MutableMapping[str, Any] | None) -> ConversationState:
    if session is None:
        return ConversationState()
    return ConversationState.from_dict(session.get(SESSION_KEY))


def save_conversation(session: MutableMapping[str, Any] | None, state: ConversationState) -> None:
    if session is not None:
        from ami_assistant.owner import owner_key

        state.owner = owner_key(session)
        session[SESSION_KEY] = state.to_dict()


def clear_conversation(session: MutableMapping[str, Any] | None) -> None:
    if session is not None:
        session.pop(SESSION_KEY, None)
