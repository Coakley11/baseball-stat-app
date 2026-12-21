"""Draft Strategy page and AMI panel after the owner's testing of 2026-12-10 (Parts 4, 5, 11, 13, 14, 15)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from streamlit.testing.v1 import AppTest

import action_icons as icons
import draft_strategy_v2 as v2
from ami_assistant import strategy_objectives as so

OWNER = so.Objectives({"AVG": 0.25, "G": 120}, ["AVG", "RBI"], ["HR", "R", "SB", "OPS"], ["HR"], False, False, {"AVG": 0.275}, True)
SCRIPT = '''
import pandas as pd
import streamlit as st
from draft_strategy_ui import render_draft_strategy_page

def pool():
    rows = [("Aaron Judge", "OF", 90), ("Juan Soto", "OF", 88), ("Nick Kurtz", "1B", 80), ("Cal Raleigh", "C", 70), ("Josh Naylor", "1B", 60)]
    return pd.DataFrame([{"fullName": n, "Primary Position": p, "Decision Score": s, "ADP": 10, "proj_HR": 30, "proj_RBI": 90, "proj_R": 90,
                          "proj_SB": 5, "proj_BA": .27, "PA": 600, "Team": "X"} for n, p, s in rows])

render_draft_strategy_page(st, st.session_state, pool_fn=pool)
'''
LEAGUE = {"league_context_id": "L1", "league_name": "Danny vs Barry League", "my_team_name": "Danny",
          "league_rosters": {"Danny": {"players": [{"player_name": "Juan Soto"}]}, "Barry": {"players": [{"player_name": "Nick Kurtz"}]}}}


class PageTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "draft_strategies.json"
        for target, kw in (("draft_strategy_store._LocalBackend._path", {"new": lambda _s: self.path}),
                           ("suite_storage_config.cloud_storage_enabled", {"return_value": False})):
            p = mock.patch(target, **kw)
            p.start()
            self.addCleanup(p.stop)

    def store(self, *strategies: dict) -> None:
        self.path.write_text(json.dumps({s["id"]: s for s in strategies}), encoding="utf-8")

    def strategy(self, obj: so.Objectives = OWNER, queue=("José Ramírez",)) -> dict:
        prefs = {k: v for k, v in obj.to_prefs().items() if v is not None}
        return v2.set_preferences(v2.new_strategy("Good balanced lineup", queue=list(queue), strategy_id="gbl"), prefs)

    def app(self, **state) -> AppTest:
        at = AppTest.from_string(SCRIPT, default_timeout=90)
        for k, v in state.items():
            at.session_state[k] = v
        at.run()
        self.assertFalse(at.exception, at.exception)
        return at

    @staticmethod
    def text(at: AppTest) -> str:
        return "\n".join(str(x.value) for x in [*at.markdown, *at.caption])

    def test_a_strategys_targets_come_from_every_player_and_go_to_that_strategy(self) -> None:
        self.store(self.strategy())
        at = self.app(draft_queue=["Aaron Judge"], selected_draft_strategy_id="gbl")  # selected (owner 2026-12-13)
        adds = [b for b in at.button if b.label == "Add to Good balanced lineup"]
        self.assertEqual(len(adds), 8)
        text = self.text(at)
        self.assertIn("For your strategy: Good balanced lineup", text)
        self.assertIn("in your Global Queue or in another strategy are included", text)
        self.assertRegex(text, r"\*\*\d\. Aaron Judge\*\*", "a Global Queue player is still a candidate for the strategy")
        self.assertNotRegex(text, r"José Ramírez\*\* · [^\n]*fit", "already in this strategy")
        adds[0].click()
        at.run()
        stored = json.loads(self.path.read_text(encoding="utf-8"))["gbl"]
        self.assertEqual(len(stored["queue"]), 2)
        self.assertEqual(at.session_state["draft_queue"], ["Aaron Judge"])

    def test_the_position_choice_is_for_the_list_only(self) -> None:
        self.store(self.strategy())
        at = self.app(selected_draft_strategy_id="gbl")
        at.selectbox(key="draft_strategy_target_pos_gbl").set_value("SS").run()
        rows = [m.value for m in at.markdown if str(m.value).startswith("**") and " · " in str(m.value) and "fit" in str(m.value)]
        self.assertTrue(rows)
        self.assertTrue(all("SS" in r.split(" · ")[1] for r in rows), rows)
        self.assertNotIn("obj_positions", json.loads(self.path.read_text(encoding="utf-8"))["gbl"]["preferences"])

    def test_general_targets_include_players_on_league_teams_unless_drafting(self) -> None:
        import draft_strategy_plan as plan

        profile = {"drafted": ["Nick Kurtz", "Juan Soto"], "position_needs": [], "team": "Danny", "fantasy_format": "5x5 Roto", "roster": [],
                   "category_needs": [], "strengths": [], "_ctx": None, "source": "active_draft"}
        with mock.patch.object(plan, "team_profile", return_value=profile):
            text = self.text(self.app())
            self.assertIn("Nick Kurtz** · 1B · ADP 10 · on a team in your league", text)
            with mock.patch("draft_strategy_ui._drafting_now", return_value=True):
                drafting = self.text(self.app())
        self.assertNotIn("Nick Kurtz**", drafting)
        self.assertIn("Still available in this draft", drafting)

    def test_objectives_form_keeps_what_it_has_no_field_for_and_saves_positions(self) -> None:
        obj = so.Objectives.from_prefs(self.strategy()["preferences"])
        obj.requirements["SLG"], obj.team_targets["HR"] = 0.42, 200
        self.store(self.strategy(obj))
        at = self.app(_draft_strategy_open_id="gbl")
        apply = next((b for b in at.button if b.label == "Apply objectives"), None)
        if apply is None:
            opener = next(b for b in at.button if b.label.startswith("Open"))
            opener.click()
            at.run()
            apply = next(b for b in at.button if b.label == "Apply objectives")
        self.assertEqual(apply.icon, icons.PREFERENCES)
        next(m for m in at.multiselect if m.label == "Positions allowed").set_value(["1B", "2B", "3B", "SS", "OF"])
        next(m for m in at.multiselect if m.label == "Positions to prioritize" and "obj_pos" in m.key).set_value(["SS"])
        next(b for b in at.button if b.label == "Apply objectives").click()
        at.run()
        got = so.Objectives.from_prefs(at.session_state["_draft_strategy_work"]["gbl"]["strategy"]["preferences"])
        self.assertEqual((got.eligible, got.positions), (["1B", "2B", "3B", "SS", "OF"], ["SS"]))
        self.assertEqual((got.requirements, got.team_targets), ({"AVG": 0.25, "G": 120.0, "SLG": 0.42}, {"AVG": 0.275, "HR": 200.0}))


class PanelTests(unittest.TestCase):
    def test_objectives_in_groups(self) -> None:
        groups = dict(OWNER.groups(4))
        self.assertEqual(groups["Requirements"], ["Minimum individual AVG: .250", "Minimum games per season: 120"])
        self.assertEqual(groups["Priorities"], ["AVG", "RBI", "Improving HR production"])
        self.assertEqual(groups["Maintain reasonable production"], ["HR", "R", "SB", "OPS"])
        self.assertEqual(groups["Team objectives"], ["Target AVG: .275", "Balanced category production"])
        self.assertEqual(groups["Research settings"], ["4-season window"])
        self.assertEqual(so.Objectives(improving=["RBI"]).groups(), [("Priorities", ["Improving RBI production"])])

    def test_the_panel_shows_them_once_and_has_no_about_voice_section(self) -> None:
        script = '''
import streamlit as st
import draft_strategy_work as work
import draft_strategy_v2 as v2
from ami_assistant import ui
s = v2.set_preferences(v2.new_strategy("Good balanced lineup", queue=["José Ramírez"], strategy_id="gbl"), PREFS)
st.session_state.setdefault(work.WORK_KEY, {"gbl": work._record(s)})
st.session_state[work.OPEN_KEY] = "gbl"
st.session_state[work.SELECTED_KEY] = "gbl"
ui._panel_body(st, "Trend Value", None)
'''.replace("PREFS", repr({k: v for k, v in OWNER.to_prefs().items() if v is not None}))
        at = AppTest.from_string(script, default_timeout=60).run()
        self.assertFalse(at.exception)
        labels = [e.label for e in at.expander]
        self.assertEqual(labels.count("Strategy objectives — Good balanced lineup"), 1)
        self.assertFalse([x for x in labels if "voice" in x.lower()])

    def test_the_speech_service_note_comes_with_the_first_spoken_question_only(self) -> None:
        import suite_voice_input as voice

        holder = mock.MagicMock()
        box = mock.MagicMock()
        box.container.return_value = holder
        ss = {"q": "hello", "seen": None}

        def said() -> bool:
            holder.caption.reset_mock()
            with mock.patch.object(voice, "_component", return_value=lambda **k: None), mock.patch.object(voice, "voice_enabled", return_value=True):
                voice.render_voice_input(box, ss, question_key="q", surface="sidebar", page_suffix="ami", privacy_note="NOTE", first_use_key="seen")
            return any(c.args == ("NOTE",) for c in holder.caption.call_args_list)

        self.assertFalse(said(), "nothing before speaking")
        ss[voice.notice_key("sidebar")] = {"question_key": "q", "after": "hello", "before": ""}
        self.assertTrue(said())
        self.assertTrue(said(), "stays while the same spoken text is being checked")
        ss[voice.notice_key("sidebar")] = {"question_key": "q", "after": "hello", "before": ""}
        self.assertFalse(said())
        holder.expander.assert_not_called()


if __name__ == "__main__":
    unittest.main()
