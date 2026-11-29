"""AMI A4 (owner, 2026-11-28): confirmed ranking changes to a named Draft Strategy.

Add / remove / move / pin / group / top-N requests become one previewed proposal (before → after); only
Save applies it through the editor's own queue functions with the revision check. The Global Queue and the
other strategies are never changed; nothing is stored before Save.
"""
from __future__ import annotations

import unittest

import draft_strategy_v2 as v2
from ami_assistant import strategy_proposals as sp
from ami_assistant import strategy_ranking as srk
from tests.test_ami_my_strategy import _Base

P = "Power-Hitting"


class RecognitionTests(unittest.TestCase):
    def test_ranking_requests(self) -> None:
        for q in (f"Add Juan Soto to my {P} strategy", f"Remove Pete Alonso from my {P} strategy",
                  f"Move Will Smith to #2 in my {P} strategy", f"Pin Kyle Schwarber in my {P} strategy",
                  f"Make Will Smith, Pete Alonso and Aaron Judge my top three in my {P} strategy",
                  f"Can you move Pete Alonso up 2 in my {P} strategy?"):
            self.assertTrue(srk.is_ranking_request(q), q)

    def test_not_ranking_requests(self) -> None:
        for q in ("Add Aaron Judge to my queue", "Where did I rank Aaron Judge?",
                  f"Is Juan Soto in my {P} strategy?", "Move to the next pick", "Save my strategy"):
            self.assertFalse(srk.is_ranking_request(q), q)


class RankingChangeTests(_Base):
    def queue(self, sid: str = "P") -> list[str]:
        return [e["name"] for e in self.stores["A"][v2.ITEM_TYPE].rows[sid]["queue"]]

    def propose(self, q: str):
        resp = self.ask(q)
        return resp, sp.pending(self.s)

    def save(self, p) -> dict:
        return sp.apply_proposal(self.s, p.id)

    def test_add_is_previewed_and_stored_only_on_save(self) -> None:
        resp, p = self.propose(f"Add Juan Soto to my {P} strategy")
        self.assertEqual((p.kind, p.strategy_id), (sp.QUEUE, "P"))
        self.assertTrue(any("Juan Soto" in ln and "new" in ln for ln in p.preview), p.preview)
        self.assertIn("Global Queue is not changed", resp.answer)
        self.assertEqual(self.writes(), [])
        self.assertTrue(self.save(p)["ok"])
        self.assertEqual(self.queue()[-1], "Juan Soto")
        self.assertEqual(self.s["draft_queue"], ["Aaron Judge", "Juan Soto"], "Global Queue untouched")
        self.assertEqual([e["name"] for e in self.stores["A"][v2.ITEM_TYPE].rows["S"]["queue"]],
                         ["Bobby Witt Jr.", "Elly De La Cruz"], "other strategies untouched")

    def test_add_at_a_position_and_a_player_already_ranked(self) -> None:
        _, p = self.propose(f"Add Juan Soto at #2 to my {P} strategy")
        self.assertTrue(self.save(p)["ok"])
        self.assertEqual(self.queue()[1], "Juan Soto")
        resp, p = self.propose(f"Add Aaron Judge to my {P} strategy")
        self.assertIsNone(p)
        self.assertIn("already in this strategy (#1)", resp.answer)

    def test_remove_one_and_several(self) -> None:
        _, p = self.propose(f"Remove Pete Alonso and Will Smith from my {P} strategy")
        self.assertTrue(any(ln.startswith("removed: Pete Alonso") for ln in p.preview), p.preview)
        self.assertTrue(self.save(p)["ok"])
        self.assertEqual(self.queue(), ["Aaron Judge", "Kyle Schwarber", "Salvador Perez"])

    def test_moves(self) -> None:
        _, p = self.propose(f"Move Will Smith to #2 in my {P} strategy")
        self.save(p)
        self.assertEqual(self.queue()[1], "Will Smith")
        _, p = self.propose(f"Move Pete Alonso above Kyle Schwarber in my {P} strategy")
        self.save(p)
        q = self.queue()
        self.assertLess(q.index("Pete Alonso"), q.index("Kyle Schwarber"))
        _, p = self.propose(f"Move Aaron Judge down 2 in my {P} strategy")
        self.save(p)
        self.assertEqual(self.queue().index("Aaron Judge"), 2)
        _, p = self.propose(f"Move Salvador Perez below Aaron Judge in my {P} strategy")
        self.save(p)
        q = self.queue()
        self.assertEqual(q.index("Salvador Perez"), q.index("Aaron Judge") + 1)

    def test_pin_and_unpin(self) -> None:
        _, p = self.propose(f"Pin Kyle Schwarber in my {P} strategy")
        self.assertTrue(self.save(p)["ok"])
        self.assertIn("kyle schwarber", self.stores["A"][v2.ITEM_TYPE].rows["P"]["pins"])
        _, p = self.propose(f"Unpin Aaron Judge in my {P} strategy")
        self.save(p)
        self.assertNotIn("aaron judge", self.stores["A"][v2.ITEM_TYPE].rows["P"]["pins"])

    def test_top_three_shortlist(self) -> None:
        _, p = self.propose(f"Make Will Smith, Pete Alonso and Juan Soto my top three in my {P} strategy")
        self.assertEqual([op["op"] for op in p.ops], ["move", "move", "add"])
        self.assertTrue(self.save(p)["ok"])
        self.assertEqual(self.queue()[:3], ["Will Smith", "Pete Alonso", "Juan Soto"])

    def test_unknown_players_are_reported_not_invented(self) -> None:
        resp, p = self.propose(f"Remove Nobody Atall from my {P} strategy")
        self.assertIsNone(p)
        self.assertIn("isn't in this strategy", resp.answer)
        self.assertEqual(self.writes(), [])

    def test_a_changed_strategy_is_refused(self) -> None:
        _, p = self.propose(f"Move Will Smith to #1 in my {P} strategy")
        self.stores["A"][v2.ITEM_TYPE].rows["P"]["revision"] += 1
        out = self.save(p)
        self.assertFalse(out["ok"])
        self.assertEqual(self.queue().index("Will Smith"), 4)

    def test_dismiss_changes_nothing(self) -> None:
        _, p = self.propose(f"Remove Pete Alonso from my {P} strategy")
        sp.dismiss_proposal(self.s, p.id)
        self.assertIn("Pete Alonso", self.queue())
        self.assertEqual(self.writes(), [])

    def test_history_records_ami_confirmed(self) -> None:
        _, p = self.propose(f"Pin Kyle Schwarber in my {P} strategy")
        self.save(p)
        self.assertEqual(self.stores["A"][v2.ITEM_TYPE].rows["P"]["edits"][-1]["actor"], "ami_confirmed")


if __name__ == "__main__":
    unittest.main()
