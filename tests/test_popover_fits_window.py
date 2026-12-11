"""Popovers fit the window at every size (browser QA 2026-12-11, Trend table player actions at 1400x950)."""

from __future__ import annotations

import re
import unittest

import mobile_foundation as m


class PopoverFitsWindow(unittest.TestCase):
    def test_height_capped_below_half_the_window_at_every_size(self) -> None:
        css = m.mobile_foundation_css()
        match = re.search(r"\[data-testid=\"stPopoverBody\"\]\s*\{\s*max-height:\s*45vh;\s*overflow-y:\s*auto;", css)
        self.assertIsNotNone(match)
        depth = sum(1 if ch == "{" else -1 if ch == "}" else 0 for ch in css[: match.start()])
        self.assertEqual(depth, 0, "the rule must not sit inside a media query")


if __name__ == "__main__":
    unittest.main()
