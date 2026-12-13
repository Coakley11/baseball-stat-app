"""The SELECTED Draft Strategy (what the whole app evaluates) is separate from the one being EDITED (owner 2026-12-13).

* The editor opens the selected strategy when nothing is open; with none selected, the most recently updated one.
* Opening, editing and saving another strategy never changes ``selected_draft_strategy_id``.
* AMI (strategy_profile, subject_strategy, the objectives section, the strategy tools), the fit indicators, Recommended
  Targets and the default "Add to a saved strategy" target follow the selected strategy, not the editor.
* Changing the selection is an explicit action ("Make this my selected strategy"); it is saved with the account.
"""

from __future__ import annotations

from unittest import mock

import draft_strategy_pro_ui as pro
import draft_strategy_v2 as v2
import draft_strategy_work as work
import strategy_player_ui as spu
from tests.test_strategy_player_ui import _Base


def _st() -> mock.MagicMock:
    st = mock.MagicMock()
    st.columns.side_effect = lambda spec, **_k: [mock.MagicMock() for _ in range(spec if isinstance(spec, int) else len(spec))]
    return st


class _Two(_Base):
    """gbl "Good balanced lineup" (saved objectives) is older; gc "Good catchers" was updated most recently."""

    def setUp(self) -> None:
        super().setUp()
        self.mem.rows["gbl"]["updated_at"] = "2026-11-01T00:00:00+00:00"
        self.mem.rows["gc"]["updated_at"] = "2026-12-01T00:00:00+00:00"

    def open_in_editor(self) -> str | None:
        return pro._render_chooser(_st(), self.s, v2.list_strategies_v2(self.s))


class EditorDefault(_Two):
    def test_the_editor_opens_the_selected_strategy(self) -> None:
        self.s[work.SELECTED_KEY] = "gbl"
        self.assertEqual(self.open_in_editor(), "gbl")
        self.assertEqual(self.s[work.OPEN_KEY], "gbl")

    def test_with_none_selected_the_most_recently_updated(self) -> None:
        self.assertEqual(self.open_in_editor(), "gc")
        self.assertNotIn(work.SELECTED_KEY, self.s, "opening never selects")
        self.s.pop(work.OPEN_KEY)
        self.s.pop("_draft_strategy_open_pick", None)
        self.s[work.SELECTED_KEY] = "deleted-long-ago"
        self.assertEqual(self.open_in_editor(), "gc")

    def test_a_strategy_already_open_stays_open(self) -> None:
        self.s[work.SELECTED_KEY] = "gbl"
        self.s[work.OPEN_KEY] = "gc"
        self.assertEqual(self.open_in_editor(), "gc")
        self.assertEqual(self.s[work.SELECTED_KEY], "gbl")


class EditingDoesNotSelect(_Two):
    def test_open_edit_save_another_strategy_keeps_the_selection(self) -> None:
        from baseball_persistent_state import build_baseball_disk_state

        self.s[work.SELECTED_KEY] = "gbl"
        work.open_strategy(self.s, "gc")
        work.edit(self.s, "gc", v2.insert, {"name": "Cal Raleigh"})
        saved = work.save(self.s, "gc")
        self.assertEqual(self.names("gc"), ["Will Smith", "Cal Raleigh"], "the edited strategy is the one saved")
        self.assertEqual(saved["id"], "gc")
        self.assertEqual(self.names("gbl"), ["José Ramírez"])
        self.assertEqual(self.s[work.SELECTED_KEY], "gbl")
        st = mock.MagicMock()
        st.session_state = self.s
        blob = build_baseball_disk_state(st)  # the workspace save
        self.assertEqual(self.s[work.SELECTED_KEY], "gbl", "the save must not copy the open strategy into the selection")
        self.assertEqual(blob.get(work.SELECTED_KEY), "gbl")
        self.assertNotIn(work.OPEN_KEY, blob)


class AppFollowsTheSelection(_Two):
    """Good balanced lineup is selected; Good catchers is open (and edited) in the editor."""

    def setUp(self) -> None:
        super().setUp()
        self.s[work.SELECTED_KEY] = "gbl"
        work.open_strategy(self.s, "gc")
        work.edit(self.s, "gc", v2.insert, {"name": "Cal Raleigh"})

    def test_ami_profile_and_subject(self) -> None:
        from ami_assistant.research_coach import subject_strategy
        from ami_assistant.strategy_context import selected_strategy, strategy_profile

        self.assertEqual(selected_strategy(self.s)["id"], "gbl")
        p = strategy_profile(self.s)
        self.assertEqual((p.strategy_id, p.name), ("gbl", "Good balanced lineup"))
        self.assertIsNotNone(p.saved_objectives, "gbl's saved objectives, read without opening it")
        self.assertEqual(subject_strategy(self.s)[1], "Good balanced lineup")
        self.assertEqual(subject_strategy(self.s, "Does Will Smith fit my Good catchers strategy?")[1], "Good catchers")
        self.assertEqual(self.s[work.OPEN_KEY], "gc", "reading never changes the editor")

    def test_ami_objectives_section(self) -> None:
        from ami_assistant import ui

        st = mock.MagicMock()
        ui._render_objectives(st, self.s)
        self.assertEqual([c.args[0] for c in st.expander.call_args_list], ["Strategy objectives — Good balanced lineup"])

    def test_ami_strategy_tools(self) -> None:
        from ami_assistant.tools import strategy as ts
        from ami_assistant.tools import strategy_research as tsr

        rows = ts.list_my_strategies(session=self.s).data["strategies"]
        self.assertEqual([r["name"] for r in rows if r["selected"]], ["Good balanced lineup"])
        got = ts.get_my_strategy(session=self.s).data
        self.assertEqual((got["saved"]["name"], got["chosen_by"]), ("Good balanced lineup", "selected"))
        view, _info = tsr._selected_view(self.s, v2.list_strategies_v2(self.s))
        self.assertEqual(view["name"], "Good balanced lineup")

    def test_fit_indicators_targets_and_the_add_default(self) -> None:
        self.assertEqual(spu.selected(self.s, spu.strategies(self.s))["id"], "gbl")
        self.assertEqual(spu._judge(self.s, None).name, "Good balanced lineup")
        st = _st()
        st.selectbox.side_effect = lambda label, options, **_k: options[0]
        with mock.patch.object(spu, "Judge") as judge:
            judge.return_value.of.return_value = None
            spu.render_player(st, self.s, "Aaron Judge", key="t")
        self.assertEqual(judge.call_args.args[1]["id"], "gbl")
        self.assertEqual(st.selectbox.call_args.args[1][0], "Good balanced lineup", "the default Add to target")

    def test_ami_context_line(self) -> None:
        from ami_assistant.context import build_ami_context

        self.assertEqual(build_ami_context(self.s, "Trend Value").strategy, {})  # gbl isn't loaded in this session
        work.open_strategy(self.s, "gbl")
        work.open_strategy(self.s, "gc")
        self.assertEqual(build_ami_context(self.s, "Trend Value").strategy["selected"], "Good balanced lineup")

    def test_the_editor_says_which_is_which(self) -> None:
        self.assertEqual(pro.selection_caption(self.s, v2.list_strategies_v2(self.s), "gc"),
                         "Editing: **Good catchers** · Selected for the app: **Good balanced lineup**")
        self.assertIn("this is also the strategy selected for the app",
                      pro.selection_caption(self.s, v2.list_strategies_v2(self.s), "gbl"))


class SelectionUnavailable(_Two):
    def test_a_deleted_selection_falls_back_to_the_editor_but_an_outage_never_swaps_strategies(self) -> None:
        from ami_assistant.strategy_context import selected_strategy

        self.s[work.SELECTED_KEY] = "gbl"
        work.open_strategy(self.s, "gc")
        with mock.patch.object(self.mem, "all", side_effect=OSError("down")):
            self.assertEqual(selected_strategy(self.s), {}, "never evaluates the edited strategy instead")
        del self.mem.rows["gbl"]
        self.assertEqual(selected_strategy(self.s)["id"], "gc")
        self.assertEqual(spu._judge(self.s, None).name, "Good catchers")


class ExplicitSelection(_Two):
    def test_make_this_my_selected_strategy(self) -> None:
        from draft_queue_modes import SAVE_PENDING_KEY

        self.s[work.SELECTED_KEY] = "gbl"
        work.open_strategy(self.s, "gc")
        self.assertEqual(spu._judge(self.s, None).name, "Good balanced lineup")
        pro._select(self.s, "gc")
        self.assertEqual(self.s[work.SELECTED_KEY], "gc")
        self.assertTrue(self.s.get(SAVE_PENDING_KEY), "saved with the account at the end of the run")
        self.assertEqual(spu._judge(self.s, None).name, "Good catchers")
        from ami_assistant.strategy_context import strategy_profile

        self.assertEqual(strategy_profile(self.s).name, "Good catchers")


class SelectionPersists(_Two):
    def test_refresh_and_sign_in_restore_the_selection_not_the_editor(self) -> None:
        from baseball_persistent_state import apply_baseball_disk_state, build_baseball_disk_state

        self.s[work.SELECTED_KEY] = "gbl"
        work.open_strategy(self.s, "gc")
        st = mock.MagicMock()
        st.session_state = self.s
        blob = build_baseball_disk_state(st)
        fresh = mock.MagicMock()
        fresh.session_state = {"active_page": "Home"}  # refresh / sign-in on another device: nothing open
        apply_baseball_disk_state(fresh, blob)
        restored = fresh.session_state
        self.assertEqual(restored.get(work.SELECTED_KEY), "gbl")
        self.assertNotIn(work.OPEN_KEY, restored)
        from ami_assistant.strategy_context import strategy_profile

        restored.update({k: v for k, v in self.s.items() if k == "draft_queue"})
        self.assertEqual(strategy_profile(restored).name, "Good balanced lineup")
        self.assertEqual(spu._judge(restored, None).name, "Good balanced lineup")
        self.assertEqual(pro._render_chooser(_st(), restored, v2.list_strategies_v2(restored)), "gbl")

    def test_another_account_does_not_inherit_it(self) -> None:
        from baseball_persistent_state import clear_baseball_account_workspace

        self.s[work.SELECTED_KEY] = "gbl"
        clear_baseball_account_workspace(self.s)
        self.assertNotIn(work.SELECTED_KEY, self.s)


if __name__ == "__main__":
    import unittest

    unittest.main()
