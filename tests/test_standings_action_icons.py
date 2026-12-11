"""League Standings' next-step buttons carry icons left of their labels (owner, 2026-12-11)."""

from __future__ import annotations

import unittest
from pathlib import Path

import action_icons as icons
import ui_hierarchy as ui

ROOT = Path(__file__).resolve().parents[1]


class _St:
    def __init__(self) -> None:
        self.buttons: list[tuple[str, object, str]] = []

    def columns(self, n):
        return [self for _ in range(int(n))]

    def container(self, **_k):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def button(self, label, *, icon=None, type="secondary", **_k):
        self.buttons.append((label, icon, type))
        return False

    def markdown(self, *_a, **_k):
        pass


class ActionRowIcons(unittest.TestCase):
    def test_icons_are_passed_and_two_part_actions_still_work(self) -> None:
        st = _St()
        ui.action_row(st, [("Set Lineup", lambda: None, icons.LINEUP), ("Check Waivers", lambda: None)], key="t")
        self.assertEqual(st.buttons, [("Set Lineup", icons.LINEUP, "primary"), ("Check Waivers", None, "secondary")])

    def test_the_owner_named_icons(self) -> None:
        self.assertEqual((icons.LINEUP, icons.WAIVERS, icons.EXPLORE_TRADES), ("📋", "🔄", "↔️"))

    def test_standings_and_lineup_page_use_the_same_icons(self) -> None:
        home = (ROOT / "league_home_ui.py").read_text(encoding="utf-8")
        for label, name in (("Set Lineup", "LINEUP"), ("Check Waivers", "WAIVERS"), ("Explore Trades", "EXPLORE_TRADES")):
            block = home[home.index(f'("{label}"'):]
            self.assertIn(f"_icons.{name})", block[: block.index("\n        (") if label != "Explore Trades" else 200])
        lineup = (ROOT / "fantasy_weekly_lineup_ui.py").read_text(encoding="utf-8")
        self.assertIn('"Explore Trades", key=f"u3lu_trades_', lineup)
        self.assertIn("icon=_icons.EXPLORE_TRADES", lineup)


if __name__ == "__main__":
    unittest.main()
