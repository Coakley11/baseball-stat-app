"""Draft Strategy refinements: scoring labels, headings, emphasis, and initials under every headshot."""
import unittest
from types import SimpleNamespace

import draft_strategy_ui as ui
import ui_hierarchy as u1


class _St:
    def __init__(self):
        self.out = []

    def markdown(self, html, **_):
        self.out.append(html)


class ScoringLabelTests(unittest.TestCase):
    def test_roto_label_is_shown_once(self):
        self.assertEqual(ui._scoring_label(SimpleNamespace(scoring_format="5x5 Roto", is_points=False)), "5x5 Roto")

    def test_points_label_is_not_repeated(self):
        self.assertEqual(ui._scoring_label(SimpleNamespace(scoring_format="Points League", is_points=True)), "Points League")
        self.assertEqual(ui._scoring_label(SimpleNamespace(scoring_format="H2H", is_points=True)), "H2H · points")

    def test_empty_labels_have_a_plain_default(self):
        self.assertEqual(ui._scoring_label(SimpleNamespace(scoring_format="", is_points=True)), "Points")
        self.assertEqual(ui._scoring_label(SimpleNamespace(scoring_format="", is_points=False)), "Categories")


class MarkupTests(unittest.TestCase):
    def test_heading_has_icon_and_title(self):
        st = _St()
        u1.section_heading(st, "⚙️", "Your draft settings")
        self.assertIn("u1-sec-ic", st.out[0])
        self.assertIn("Your draft settings", st.out[0])

    def test_large_chips_and_callout(self):
        st = _St()
        u1.chips(st, [("Home runs: 2nd of 12", "good")], large=True)
        u1.callout(st, "Draft priorities:", "look for SB and AVG.")
        self.assertIn("u1-chip good lg", st.out[0])
        self.assertIn("u1-callout", st.out[1])

    def test_photo_sits_over_initials(self):
        st = _St()
        u1.people_rows(st, [{"name": "Aaron Judge", "positions": ["OF"], "photo": "https://img.example/x.png"},
                            {"name": "Juan Soto", "positions": [], "photo": ""}])
        html = st.out[0]
        self.assertIn('<span class="u1-av">AJ</span><img', html)
        self.assertIn('<span class="u1-av">JS</span>', html)


if __name__ == "__main__":
    unittest.main()
