"""The SELECTED Draft Strategy (what the whole app evaluates) is separate from the one being EDITED (owner 2026-12-13).

* The editor opens the selected strategy when nothing is open; with none selected, the most recently updated one.
* Opening, editing and saving another strategy never changes ``selected_draft_strategy_id``.
* AMI (strategy_profile, subject_strategy, the objectives section, the strategy tools), the fit indicators, Recommended
  Targets and the default "Add to a saved strategy" target follow the selected strategy, not the editor.
* Changing the selection is an explicit action ("Make this my selected strategy"); it is saved with the account.
* With no valid selection (none, or a deleted one) nothing is evaluated: AMI asks which strategy, no fit is shown, nothing
  is the default "Add to" target, never the strategy open in the editor (owner follow-up 2026-12-13).
* Deleting the selected strategy clears the selection (session and saved); restoring it does not select it again.
"""

from __future__ import annotations

from unittest import mock

import draft_strategy_pro_ui as pro
import draft_strategy_v2 as v2
import draft_strategy_work as work
import strategy_player_ui as spu
from tests.test_strategy_player_ui import _Base


def _st(press: str = "") -> mock.MagicMock:
    """A Streamlit stand-in whose buttons are not pressed, except the one whose key ends with ``press``."""
    def button(*_a, key: str = "", **_k) -> bool:
        return bool(press) and str(key).endswith(press)

    def col() -> mock.MagicMock:
        c = mock.MagicMock()
        c.button.side_effect = button
        return c

    st = mock.MagicMock()
    st.button.side_effect = button
    st.columns.side_effect = lambda spec, **_k: [col() for _ in range(spec if isinstance(spec, int) else len(spec))]
    st.text_input.return_value = ""
    return st


class _Mem:
    """One item type's rows, with delete (the trash flow needs it)."""

    def __init__(self, rows: dict | None = None) -> None:
        self.rows = rows if rows is not None else {}

    def put(self, key, title, payload):
        import copy

        self.rows[key] = copy.deepcopy(payload)

    def all(self):
        import copy

        return [copy.deepcopy(r) for r in self.rows.values()]

    def fetch(self, key):
        import copy

        return copy.deepcopy(self.rows.get(key))

    def delete(self, key):
        self.rows.pop(key, None)


class _Two(_Base):
    """gbl "Good balanced lineup" (saved objectives) is older; gc "Good catchers" was updated most recently."""

    def setUp(self) -> None:
        super().setUp()
        self.mem.rows["gbl"]["updated_at"] = "2026-11-01T00:00:00+00:00"
        self.mem.rows["gc"]["updated_at"] = "2026-12-01T00:00:00+00:00"
        import draft_strategy_store as store

        self.backends = {t: _Mem() for t in (v2.BACKUP_ITEM_TYPE, v2.RESEARCH_ITEM_TYPE, v2.TRASH_ITEM_TYPE)}
        self.backends[v2.ITEM_TYPE] = self.mem = _Mem(self.mem.rows)
        p = mock.patch.object(store, "_backend", side_effect=lambda t=store.ITEM_TYPE: self.backends[t])
        p.start()
        self.addCleanup(p.stop)

    def saved_blob(self, session: dict | None = None) -> dict:
        from baseball_persistent_state import build_baseball_disk_state

        st = mock.MagicMock()
        st.session_state = self.s if session is None else session
        return build_baseball_disk_state(st)

    def refreshed(self, blob: dict) -> dict:
        from baseball_persistent_state import apply_baseball_disk_state

        fresh = mock.MagicMock()
        fresh.session_state = {"active_page": "Home"}
        apply_baseball_disk_state(fresh, blob)
        return fresh.session_state

    def ask(self, q: str, page: str = "Trend Value", **state) -> str:
        from ami_assistant import engine
        from tests.test_strategy_player_ui import DS

        self.s.update(state)
        self.s.pop("_ami_assistant_conversation", None)
        return engine.ask(q, session_state=self.s, active_page=page, dataset=DS).answer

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
    def test_a_deleted_selection_or_an_outage_never_evaluates_the_edited_strategy(self) -> None:
        from ami_assistant.strategy_context import selected_strategy

        self.s[work.SELECTED_KEY] = "gbl"
        work.open_strategy(self.s, "gc")
        with mock.patch.object(self.mem, "all", side_effect=OSError("down")):
            self.assertEqual(selected_strategy(self.s), {}, "never evaluates the edited strategy instead")
        del self.mem.rows["gbl"]  # deleted on another device
        self.assertEqual(selected_strategy(self.s), {})
        self.assertIsNone(spu._judge(self.s, None))


class NoSelection(_Two):
    """Two strategies, none selected (or the selected one deleted elsewhere); Good catchers is open in the editor."""

    def setUp(self) -> None:
        super().setUp()
        work.open_strategy(self.s, "gc")

    def check_nothing_is_evaluated(self) -> None:
        from ami_assistant import ui
        from ami_assistant.context import build_ami_context
        from ami_assistant.research_coach import subject_strategy
        from ami_assistant.strategy_context import strategy_profile

        self.assertFalse(strategy_profile(self.s).has_strategy)
        self.assertEqual(subject_strategy(self.s)[1], "")
        st = mock.MagicMock()
        ui._render_objectives(st, self.s)
        st.expander.assert_not_called()
        self.assertEqual(build_ami_context(self.s, "Trend Value").strategy, {})
        # Fit indicators, Recommended targets and the "Add to" default.
        self.assertIsNone(spu.selected(self.s, spu.strategies(self.s)))
        self.assertIsNone(spu._judge(self.s, None))
        st = _st()
        st.selectbox.side_effect = lambda label, options, **_k: options[0]
        with mock.patch.object(spu, "Judge") as judge:
            spu.render_player(st, self.s, "Aaron Judge", key="t")
            spu.render_list(st, self.s, ["Aaron Judge", "Juan Soto"], key="l")
        judge.assert_not_called()
        self.assertEqual(st.selectbox.call_args.args[1][0], spu.CHOOSE, "nothing is pre-chosen")
        # AMI asks which strategy instead of answering for the open one.
        for q in ("Does Aaron Judge fit my strategy?", "Who else should I add to my strategy?", "What's in my strategy?",
                  "Add Ben Rice to my strategy"):
            a = self.ask(q)
            self.assertIn("Which strategy do you mean?", a, q)
            self.assertIn("Good balanced lineup", a, q)
            self.assertIn("Good catchers", a, q)
        self.assertEqual(self.names("gc"), ["Will Smith"], "nothing was added to the open strategy")
        # Naming a strategy still works.
        self.assertIn("Good catchers", self.ask("Does Cal Raleigh fit my Good catchers strategy?").split("\n\n")[0])
        self.assertTrue(spu.add(self.s, "gc", "Ben Rice")[0])

    def test_none_selected(self) -> None:
        self.check_nothing_is_evaluated()

    def test_the_selected_strategy_was_deleted_elsewhere(self) -> None:
        self.s[work.SELECTED_KEY] = "gone"
        self.check_nothing_is_evaluated()

    def test_the_add_button_waits_for_a_choice(self) -> None:
        st = _st()
        st.selectbox.side_effect = lambda label, options, **_k: options[0]
        spu.render_player(st, self.s, "Aaron Judge", key="t")
        st.button.assert_called_once()
        self.assertEqual(st.button.call_args.args[0], "Add to a strategy")
        self.assertTrue(st.button.call_args.kwargs["disabled"])

    def test_the_editor_caption(self) -> None:
        self.assertIn("No strategy selected for the app yet: AMI asks which one you mean",
                      pro.selection_caption(self.s, v2.list_strategies_v2(self.s), "gc"))


class DeletingAndRestoring(_Two):
    def delete_in_editor(self, sid: str) -> None:
        rec = work.open_strategy(self.s, sid)
        with mock.patch("ui_confirm.confirm_destructive_action", side_effect=lambda _st, key, **_k: key == f"dsp_{sid}_delete"), \
                mock.patch("draft_strategy_pro_ui._flash"):
            pro._render_manage_tab(_st(), self.s, rec)
        self.assertNotIn(sid, self.mem.rows, "deleted")

    def restore_in_editor(self, sid: str) -> None:
        (row,) = [r for r in v2.list_trash(self.s) if r["strategy_id"] == sid]
        with mock.patch("ui_confirm.confirm_destructive_action", return_value=False), mock.patch("draft_strategy_pro_ui._flash"):
            pro._render_trash(_st(press=f"dsp_trash_{row['trash_id']}_restore"), self.s)
        self.assertIn(sid, self.mem.rows, "restored")

    def test_deleting_the_selected_strategy_clears_it_everywhere(self) -> None:
        from draft_queue_modes import SAVE_PENDING_KEY
        from ami_assistant.strategy_context import strategy_profile

        self.s[work.SELECTED_KEY] = "gbl"
        self.delete_in_editor("gbl")
        self.assertEqual(self.s[work.SELECTED_KEY], "", "cleared in the session at once")
        self.assertTrue(self.s.get(SAVE_PENDING_KEY), "saved at the end of the run")
        blob = self.saved_blob()
        self.assertIn(work.SELECTED_KEY, blob, "the empty selection is written over the stored one")
        self.assertEqual(blob[work.SELECTED_KEY], "")
        restored = self.refreshed(blob)
        self.assertFalse(restored.get(work.SELECTED_KEY))
        self.assertFalse(strategy_profile(restored).has_strategy)
        # Restoring it from Recently deleted does not select it again.
        self.restore_in_editor("gbl")
        self.assertEqual(self.s[work.SELECTED_KEY], "")
        self.assertIsNone(spu._judge(self.s, None))
        self.assertFalse(self.refreshed(self.saved_blob()).get(work.SELECTED_KEY))

    def test_a_selection_left_by_a_deletion_on_another_device_is_not_revived_by_a_restore(self) -> None:
        self.s[work.SELECTED_KEY] = "gbl"
        v2.soft_delete({}, "gbl", confirmed=True)  # another device
        self.assertIsNone(spu._judge(self.s, None))
        self.restore_in_editor("gbl")
        self.assertEqual(self.s[work.SELECTED_KEY], "")
        self.assertIsNone(spu._judge(self.s, None))

    def test_deleting_another_strategy_keeps_the_selection(self) -> None:
        self.s[work.SELECTED_KEY] = "gbl"
        self.delete_in_editor("gc")
        self.assertEqual(self.s[work.SELECTED_KEY], "gbl")
        self.assertEqual(self.saved_blob()[work.SELECTED_KEY], "gbl")
        self.assertEqual(spu._judge(self.s, None).name, "Good balanced lineup")
        self.restore_in_editor("gc")
        self.assertEqual(self.s[work.SELECTED_KEY], "gbl")

    def test_the_store_delete_path_clears_it_too(self) -> None:
        import draft_strategy_store as store

        self.s[work.SELECTED_KEY] = "gbl"
        store.delete_strategy(self.s, "gc", confirmed=True)
        self.assertEqual(self.s[work.SELECTED_KEY], "gbl")
        store.delete_strategy(self.s, "gbl", confirmed=True)
        self.assertEqual(self.s[work.SELECTED_KEY], "")


class OnceSelected(_Two):
    """The owner's checks once Good balanced lineup is explicitly selected while Good catchers is edited."""

    def setUp(self) -> None:
        super().setUp()
        work.open_strategy(self.s, "gc")
        pro._select(self.s, "gbl")
        work.edit(self.s, "gc", v2.insert, {"name": "Cal Raleigh"})
        work.save(self.s, "gc")
        self.s = self.refreshed(self.saved_blob()) | {"draft_queue": ["Aaron Judge"]}  # refresh / sign in again

    def test_after_a_refresh_ami_the_objectives_and_the_indicators_agree(self) -> None:
        from ami_assistant import ui
        from ami_assistant.strategy_context import strategy_profile
        import strategy_fit as sf

        self.assertEqual(self.s[work.SELECTED_KEY], "gbl")
        self.assertEqual(strategy_profile(self.s).name, "Good balanced lineup")
        st = mock.MagicMock()
        ui._render_objectives(st, self.s)
        self.assertEqual([c.args[0] for c in st.expander.call_args_list], ["Strategy objectives — Good balanced lineup"])
        # gbl requires AVG >= .250: Schwarber misses it, in AMI and in the indicator alike.
        fit = spu._judge(self.s, None).of("Kyle Schwarber")
        self.assertEqual(fit.verdict, sf.FAILS)
        a = self.ask("Does Kyle Schwarber fit my strategy?")
        self.assertIn("requirement", a.split("\n\n")[0].lower())
        self.assertIn("Good balanced lineup", a)
        self.assertNotIn("Good catchers", a)

    def test_recommendations_and_comparisons_use_its_requirements(self) -> None:
        import re

        import strategy_fit as sf

        judge = spu._judge(self.s, None)
        a = self.ask("Who else should I add to my strategy?", page="Draft Strategy Assistant")
        self.assertIn("Good balanced lineup", a)
        listed = re.findall(r"^\d+\. \*\*([^*]+)\*\*", a, re.M)
        self.assertTrue(listed, a[:300])
        for name in listed:
            self.assertNotEqual(judge.of(name).verdict, sf.FAILS, name)  # every recommendation meets its requirements
        a = self.ask("Which one looks better for my strategy?", page="Comparison Tool",
                     compare_players=["Kyle Schwarber", "José Ramírez"])
        self.assertIn("Good balanced lineup", a)
        self.assertNotIn("Good catchers", a)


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
