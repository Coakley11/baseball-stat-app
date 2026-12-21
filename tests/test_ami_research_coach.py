"""AMI as a Draft Strategy research coach: what a question asks, the answers, and one definition of fit."""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from unittest import mock

import draft_strategy_v2 as v2
import draft_strategy_work as work
import strategy_fit as sf
from ami_assistant import engine
from ami_assistant import research_coach as rc
from ami_assistant import strategy_objectives as so
from ami_assistant.data import load_standalone_dataset
from ami_assistant.settings_context import AmiSettings
from ami_assistant.strategy_context import StrategyProfile
from ami_assistant.strategy_review import _resolve

NAME = "Good balanced lineup"
STRATEGY_PAGE = "Draft Strategy Assistant"
DS = load_standalone_dataset()
OBJECTIVES = so.Objectives({"AVG": 0.25, "G": 120}, ["AVG", "RBI"], ["HR", "R", "SB", "OPS"], ["HR"], True, True, {"AVG": 0.275}, True)
SETTINGS = AmiSettings(window=4, source="official", league="QA League")


def _prefs(o: so.Objectives) -> dict:
    return {k: v for k, v in o.to_prefs().items() if v is not None}


def _strategy(o: so.Objectives = OBJECTIVES, queue=("José Ramírez",), sid="gbl", name=NAME) -> dict:
    return v2.set_preferences(v2.new_strategy(name, queue=list(queue), strategy_id=sid), _prefs(o))


class UnderstandTests(unittest.TestCase):
    """The strategy's name is the subject; it never decides the kind of question."""

    def wants(self, q: str, names=(), page_players=(), **k) -> list[str]:
        return rc.understand(q, strategy_name=NAME, names=list(names), page_players=tuple(page_players), **k).wants

    def test_research_questions_whatever_their_words(self) -> None:
        for q, expected in (
            ("I need a shortstop and a catcher, who do you recommend?", ["recommend"]),
            ("Which second basemen would work for Good balanced lineup?", ["recommend"]),
            ("Give me a few ideas for third base and teach me how to research them in the app", ["recommend", "guide"]),
            ("How do I find out which outfielders belong in good balanced lineup?", ["guide"]),
            ("Where in the app could I check whether a second baseman is getting better?", ["guide"]),
            ("What other tools should I use to evaluate hitters for my strategy?", ["guide"]),
        ):
            self.assertEqual(self.wants(q), expected, q)

    def test_one_player(self) -> None:
        for q in ("Would Kyle Schwarber make sense for Good balanced lineup?", "Is Kyle Schwarber a good choice for my strategy?",
                  "How well does Kyle Schwarber fit the Good balanced lineup plan?"):
            self.assertEqual(self.wants(q, ["Kyle Schwarber"]), ["fit"], q)
        self.assertEqual(self.wants("Kyle Schwarber's power seems to be declining, right?", ["Kyle Schwarber"]), ["trend"])

    def test_two_players_named_or_selected_on_the_page(self) -> None:
        self.assertEqual(self.wants("These two have similar numbers. How should I choose?", page_players=["A", "B"]), ["decide"])
        self.assertEqual(self.wants("Who looks better for my strategy, A or B?", ["A", "B"]), ["decide"])

    def test_other_work_is_left_alone(self) -> None:
        for q in ("What players are in my Good balanced lineup strategy?", "Show me my queue", "Add Josh Naylor to Good balanced lineup",
                  "How do I set my weekly lineup?", "Who should I start this week?", "Who should I draft next?", "Who should I drop?",
                  "Which waiver players should I add?", "How can I find a good trade?", "Add a note that his RBI are improving",
                  "What settings would you recommend?", "Which one should I rank higher?", "Who led the league in home runs in 2024?",
                  "What does my Good balanced lineup strategy prioritize?"):
            self.assertEqual(self.wants(q, ["Josh Naylor"] if "Naylor" in q else ()), [], q)

    def test_every_position_asked_for_is_kept(self) -> None:
        ask = rc.understand("suggest a 1B, some outfielders, catchers and a designated hitter", strategy_name=NAME)
        self.assertEqual(ask.positions, ["C", "1B", "OF", "DH"])
        self.assertEqual(rc.positions_in("Which of these catchers is the best of them?"), ["C"])
        self.assertEqual(rc.positions_in("any good OF or SS left?"), ["SS", "OF"])


class FitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = StrategyProfile("gbl", NAME, "balanced", objectives=("balanced",), saved_objectives=OBJECTIVES)

    def fit(self, name: str, profile=None, queue=("José Ramírez",)) -> sf.Fit:
        return sf.evaluate(DS, profile or self.profile, list(queue), _resolve(DS, name), settings=SETTINGS)

    def test_a_missed_requirement_outranks_any_score(self) -> None:
        f = self.fit("Kyle Schwarber")
        self.assertEqual(f.verdict, sf.FAILS)
        self.assertGreaterEqual(f.score, 60)
        self.assertFalse(f.fits)
        self.assertIn("you require .250", f.failed[0])
        self.assertIn("games", self.fit("Mike Trout").failed[0])

    def test_verdicts_are_not_about_fame(self) -> None:
        self.assertEqual(self.fit("Aaron Judge").verdict, sf.STRONG)
        speed = StrategyProfile("sp", "Speed", "balanced", categories=("SB",), saved_objectives=so.Objectives(prioritize=["SB"]))
        self.assertEqual(self.fit("Aaron Judge", speed).verdict, sf.MODERATE)  # 10 steals: above average, not a speed target
        self.assertEqual(self.fit("Trea Turner", speed).verdict, sf.STRONG)
        slow = sf.table(DS, speed, [], settings=SETTINGS)
        pid = next(p for p, r in slow.rows.items() if slow.pct["SB"][p] < 20 and r["AB"] * r["seasons"] > 1500)
        f = sf.evaluate(DS, speed, [], pid, settings=SETTINGS)
        self.assertFalse(f.fits)
        self.assertTrue(any("priority, but low SB" in c for c in f.concerns), f)

    def test_too_little_data_is_said(self) -> None:
        rookie = next(p for p, r in sf.table(DS, self.profile, [], settings=SETTINGS).rows.items() if r["AB"] * r["seasons"] < 100)
        self.assertEqual(sf.evaluate(DS, self.profile, [], rookie, settings=SETTINGS).verdict, sf.UNKNOWN)

    def test_lists_and_single_answers_agree(self) -> None:
        for r in sf.candidates(DS, self.profile, ["José Ramírez"], settings=SETTINGS, limit=15):
            f = sf.evaluate(DS, self.profile, ["José Ramírez"], r["player_id"], settings=SETTINGS)
            self.assertFalse(f.failed, r["name"])
            self.assertEqual(f.score, int(round(max(0, min(100, r["fit"])))))

    def test_a_changed_objective_is_used_at_once(self) -> None:
        self.assertEqual(self.fit("Kyle Schwarber").verdict, sf.FAILS)
        loose = StrategyProfile("gbl", NAME, "balanced", objectives=("balanced",), saved_objectives=so.Objectives({"AVG": 0.2}))
        self.assertNotEqual(self.fit("Kyle Schwarber", loose).verdict, sf.FAILS)

    def test_allowed_and_wanted_positions(self) -> None:
        o = so.Objectives(positions=["SS"], eligible=["1B", "2B", "3B", "SS", "OF"])
        self.assertEqual(so.Objectives.from_prefs(_prefs(o)).to_prefs(), o.to_prefs())  # saved and read back
        p = StrategyProfile("x", "X", "balanced", saved_objectives=o)
        listed = sf.candidates(DS, p, [], settings=SETTINGS, limit=60)
        self.assertFalse([r["name"] for r in listed if set(r["positions"]) == {"DH"}])
        self.assertTrue(any("DH" in r["positions"] for r in sf.candidates(DS, p, [], settings=SETTINGS, limit=400)),
                        "a DH who also plays an allowed position stays")
        self.assertIn("this strategy allows", self.fit("Shohei Ohtani", p, ()).failed[0])
        plain = StrategyProfile("x", "X", "balanced")
        place = lambda prof: [r["name"] for r in sf.candidates(DS, prof, [], settings=SETTINGS, limit=400)].index("Trea Turner")  # noqa: E731
        self.assertLess(place(p), place(plain))
        self.assertTrue(any("DH" in r["positions"] for r in sf.candidates(DS, plain, [], settings=SETTINGS, limit=30)), "no rule: every position")

    def test_both_improvements_asked_for_are_judged(self) -> None:
        two = StrategyProfile("x", "X", "balanced", saved_objectives=so.Objectives(improving=["HR", "RBI"]))
        self.assertEqual(set(self.fit("Juan Soto", two).row["trends"]), {"HR", "RBI"})


class ConversationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.s = {work.OPEN_KEY: "gbl", work.SELECTED_KEY: "gbl", work.WORK_KEY: {"gbl": work._record(_strategy())}}
        self.saved = [_strategy(), _strategy(so.Objectives(prioritize=["HR"]), ("Will Smith",), "gc", "Good catchers")]
        for target, value in (("ami_assistant.tools.strategy._live", (self.saved, None)), ("ami_assistant.settings_context.ami_settings", SETTINGS)):
            p = mock.patch(target, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def ask(self, q: str, page: str = STRATEGY_PAGE, **state) -> str:
        self.s.update(state)
        self.last = engine.ask(q, session_state=self.s, active_page=page, dataset=DS)
        return self.last.answer

    @staticmethod
    def listed(answer: str) -> list[tuple[int, str]]:
        return [(int(m.group(1)), m.group(2)) for m in re.finditer(r"^(\d+)\. \*\*([^*]+)\*\* — ", answer, re.M)]

    def test_positions_and_guidance_in_one_answer(self) -> None:
        a = self.ask("Suggest some catchers and second basemen for my Good balanced lineup strategy and tell me how to research them here.")
        self.assertIn("**Catcher**", a)
        self.assertIn("**Second base**", a)
        self.assertNotIn("**Outfield**", a)
        self.assertNotIn("José Ramírez", a)  # not the existing queue
        self.assertIn("**Compare Players**", a)
        self.assertIn("2022–2025", a)
        self.assertIn("**Trend Window (Years)**: 4", a)
        places = sf.positions_of(DS, 4)
        for _n, name in self.listed(a):
            self.assertTrue({"C", "2B"} & set(places[_resolve(DS, name)]), name)

    def test_a_statement_of_objectives_is_left_to_the_objectives_proposal(self) -> None:
        # Browser QA 2026-12-10 (ami-abc-2): the coach answered this with "New players for …" and nothing could be saved.
        q = ("I want my Good balanced lineup strategy to only consider players with a batting average of at least .250 "
             "and at least 120 games per season, prioritize AVG and RBI, keep HR, R, SB and OPS at a reasonable level, "
             "prefer players whose home runs are improving, and target a team batting average of .275 with balanced "
             "team production.")
        conv = mock.Mock(turns=[], strategy_focus="")
        self.assertIsNone(rc.handle(self.s, q, dataset=DS, conv=conv, page=STRATEGY_PAGE, page_players=(), names=[]))
        self.assertIsNotNone(rc.handle(self.s, "Who else should I add to my Good balanced lineup strategy?", dataset=DS,
                                       conv=conv, page=STRATEGY_PAGE, page_players=(), names=[]))

    def test_a_new_list_starts_at_one_and_more_continues_it(self) -> None:
        first = self.listed(self.ask("Who else should I add?"))
        self.assertEqual([n for n, _x in first], [1, 2, 3, 4, 5, 6])
        a = self.ask("Show me more candidates")
        self.assertIn("Additional candidates", a)
        self.assertEqual([n for n, _x in self.listed(a)], [7, 8, 9, 10, 11, 12])
        self.assertFalse({x for _n, x in first} & {x for _n, x in self.listed(a)})
        self.assertEqual(self.listed(self.ask("Recommend three shortstops for my strategy"))[0][0], 1)

    def test_fit_with_a_team_average_target_gives_a_verdict(self) -> None:
        """A saved team AVG target made this fail inside AMI and answer with a summary of the strategy."""
        a = self.ask("Does Aaron Judge fit my strategy?")
        self.assertTrue(a.startswith("**Yes — Aaron Judge is a strong fit"), a[:120])
        self.assertIn("Team AVG target .275", a)
        self.assertIn("Add Aaron Judge to my strategy", self.last.followups)

    def test_after_a_reload_the_strategy_is_still_known(self) -> None:
        self.s = {rc.SELECTED_KEY: "gbl"}
        self.assertIn("Good balanced lineup", self.ask("Does Kyle Schwarber fit my strategy?", page="Home"))

    def test_another_named_strategy_is_used_without_changing_the_selection(self) -> None:
        self.assertIn("Good catchers", self.ask("Does Cal Raleigh fit my Good catchers strategy?"))
        self.assertEqual(self.s[work.OPEN_KEY], "gbl")
        self.assertNotIn("gc", self.s[work.WORK_KEY])

    def test_a_conversation_across_pages(self) -> None:
        self.ask("Recommend some first basemen for my strategy")
        a = self.ask("Which one looks better for my strategy?", "Comparison Tool", compare_players=["Josh Naylor", "Paul Goldschmidt"])
        self.assertIn("Josh Naylor fits", a)
        self.assertIn("not evidence about this player", a)  # age is a general pattern
        self.assertIn("**RBI**", a)
        self.assertIn("on Trend Value", self.ask("What should I look at next?", "Comparison Tool"))
        a = self.ask("His RBI production looks like it's improving. What do you think?", "Trend Value", single_trend_dashboard_player="Josh Naylor")
        self.assertIn("Not really — Josh Naylor's RBI is up and down", a)
        for season in ("2022", "2023", "2024", "2025"):
            self.assertIn(season, a)

    def test_a_comparison_names_the_strategy_whatever_the_verdict(self) -> None:
        # Browser QA 2026-12-13 (ami-ab B2): a "Very close" verdict never named the strategy the comparison was for.
        a = self.ask("These two look alike to me. Which one is better for what I'm building?", "Comparison Tool",
                     compare_players=["Josh Naylor", "Paul Goldschmidt"])
        self.assertIn("**What separates them for Good balanced lineup**", a)

    def test_nobody_is_left_out_for_being_owned_elsewhere(self) -> None:
        """League rosters, the Simulator board, the Global Queue and other strategies never shrink a strategy's pool."""
        want = self.listed(self.ask("Who else should I add?"))
        self.s.pop("_ami_assistant_conversation", None)
        names = [n for _i, n in want]
        owned = self.ask("Who else should I add?", draft_queue=names[:2], _ami_draft_snapshot={}, draft_room_table=[{"Team 1": names[2]}],
                         fantasy_league_context_state={"contexts": [{"league_rosters": {"Danny": {"players": [{"player_name": names[3]}]}}}]})
        self.assertEqual(self.listed(owned), want)

    def test_a_players_verdict_is_the_same_in_every_kind_of_answer(self) -> None:
        for pair in (("Josh Naylor", "Paul Goldschmidt"), ("Kyle Schwarber", "Trea Turner"), ("Bobby Witt Jr.", "Aaron Judge")):
            self.s.pop("_ami_assistant_conversation", None)
            higher = self.ask(f"Should I rank {pair[0]} or {pair[1]} higher?")
            self.s.pop("_ami_assistant_conversation", None)
            better = self.ask(f"Which player is better for my strategy, {pair[0]} or {pair[1]}?")
            winner = re.search(r"(?:rank|lean) (.+?)(?: higher|\.)", higher.split("\n\n")[0])
            self.assertIsNotNone(winner, higher[:200])
            self.assertIn(winner.group(1), better.split("\n\n")[0].split(" — ")[0], (higher[:160], better[:160]))


class RealControlsTests(unittest.TestCase):
    def test_every_control_named_exists_in_the_app(self) -> None:
        root = Path(__file__).resolve().parents[1]
        src = (root / "streamlit_app.py").read_text(encoding="utf-8")
        for page in rc.RESEARCH_PAGES:
            if page == "Career Totals":
                continue
            steps = rc.page_steps(page, players=["A", "B"], stats=["AVG", "RBI", "HR"], settings=SETTINGS, latest=2025, positions=("1B", "DH"), min_games=120)
            labels = re.findall(r"\*\*([^*]+)\*\*", " ".join(steps))
            self.assertTrue(labels, page)
            for label in labels:
                self.assertIn(f'"{label}"', src, f"{page}: {label}")

    def test_games_are_counted_over_the_window_like_the_pages_do(self) -> None:
        steps = " ".join(rc.page_steps("Trend Value", players=["A"], stats=["RBI"], settings=SETTINGS, latest=2025, min_games=120))
        self.assertIn("**Minimum Games Played**: 480", steps)


if __name__ == "__main__":
    unittest.main()
