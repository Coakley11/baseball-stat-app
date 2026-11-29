"""The approved AMI emblem marks this app's assistant; text heading when the asset is missing."""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

import suite_ami_brand as brand

ROOT = Path(__file__).resolve().parents[1]


class AmiLogoTests(unittest.TestCase):
    def test_asset_is_a_small_square_png(self) -> None:
        from PIL import Image

        raw = brand.AMI_LOGO_PATH.read_bytes()
        self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n")
        with Image.open(brand.AMI_LOGO_PATH) as im:
            self.assertEqual(im.size, (96, 96))
        self.assertLess(len(raw), 40_000)

    def test_heading_has_logo_alt_and_escaped_title(self) -> None:
        out = brand.ami_heading_html("Ask <AMI>")
        self.assertIn('alt="AMI logo"', out)
        self.assertIn("Ask &lt;AMI&gt;", out)
        self.assertIn('role="heading"', out)

    def test_missing_asset_falls_back_to_text_heading(self) -> None:
        target = mock.Mock()
        with mock.patch.object(brand, "AMI_LOGO_PATH", ROOT / "static" / "branding" / "missing.png"):
            self.assertEqual(brand.ami_logo_data_uri(), "")
            brand.render_ami_heading(target, "Ask AMI")
        target.markdown.assert_called_once_with("### Ask AMI")


class BaseballWiringTests(unittest.TestCase):
    def test_ask_ami_head_uses_logo_with_fallback(self) -> None:
        from ami_assistant import ui

        self.assertIn('alt="AMI logo"', ui._ami_head_html())
        self.assertIn("Ask AMI", ui._ami_head_html())
        with mock.patch.object(brand, "AMI_LOGO_PATH", ROOT / "missing.png"):
            self.assertEqual(ui._ami_head_html(), ui._AMI_HEAD_HTML)

    def test_home_ask_card_uses_logo(self) -> None:
        src = (ROOT / "home_page.py").read_text(encoding="utf-8")
        self.assertIn("ami_logo_img_html(size=28)", src)
