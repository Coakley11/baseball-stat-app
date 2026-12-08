"""Initials + position badges while MLB withholds player photos (2026 lockout, owner 2026-12-08)."""
from __future__ import annotations

import os
import unittest
from unittest import mock
from urllib.parse import unquote

import player_photos as pp

ROW = {"fullName": "Aaron Judge", "Primary Position": "OF", "MLBAM ID": 592450}


class PhotoBadges(unittest.TestCase):
    def test_withheld_photos_become_initials_badges(self) -> None:
        with mock.patch.dict(os.environ, {pp.PHOTO_MODE_ENV: "initials"}):
            info = pp.get_player_photo_info(row=ROW, use_api=False)
        self.assertEqual(info["photo_kind"], "initials")
        self.assertTrue(info["headshot_url"].startswith("data:image/svg+xml;utf8,"))
        self.assertNotIn("#", info["headshot_url"])  # a '#' would end the data URI
        svg = unquote(info["headshot_url"].split(",", 1)[1])
        self.assertIn(">AJ<", svg)
        self.assertIn(">OF<", svg)
        self.assertIn("592450", info["mlb_headshot_url"])  # the MLB id is kept for when photos return
        self.assertTrue(info["has_photo"])

    def test_mlb_mode_keeps_mlb_urls(self) -> None:
        with mock.patch.dict(os.environ, {pp.PHOTO_MODE_ENV: "mlb"}):
            info = pp.get_player_photo_info(row=ROW, use_api=False)
        self.assertEqual(info["photo_kind"], "mlb")
        self.assertIn("img.mlbstatic.com", info["headshot_url"])

    def test_auto_mode_follows_the_check(self) -> None:
        with mock.patch.dict(os.environ, {pp.PHOTO_MODE_ENV: "auto", "BASEBALL_PHOTO_PROBE": "1"}), \
                mock.patch.object(pp, "_probe_state", {"t": 0.0, "generic": False}), \
                mock.patch.object(pp, "_probe_mlb_generic", return_value=True) as probe:
            self.assertTrue(pp.mlb_photos_withheld())
            self.assertTrue(pp.mlb_photos_withheld())
            self.assertEqual(probe.call_count, 1)  # cached, not one request per player

    def test_network_error_keeps_mlb_urls(self) -> None:
        with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            self.assertFalse(pp._probe_mlb_generic())

    def test_initials(self) -> None:
        self.assertEqual(pp.initials_from_name("Bobby Witt Jr."), "BW")
        self.assertEqual(pp.initials_from_name("Ichiro"), "I")
        self.assertEqual(pp.initials_from_name(""), "?")


if __name__ == "__main__":
    unittest.main()
