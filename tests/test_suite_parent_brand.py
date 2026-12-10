"""Approved parent artwork must stay local, exact and accessible."""
import base64
import hashlib
from xml.etree import ElementTree
from unittest import mock

import suite_parent_brand as brand

def test_approved_artwork_identity_and_compact_viewport():
    assert hashlib.sha256(brand.LOGO.read_bytes()).hexdigest() == (
        "b4761538cca65b91dbd6bccccc48b710f7e99d318c91e09a073030cc84a3807f"
    )
    svg = ElementTree.parse(brand.LOGO.with_name("daniel_ai_suite_icon.svg")).getroot()
    assert svg.attrib["viewBox"] == "320 0 850 710"
    image, = svg.findall("{http://www.w3.org/2000/svg}image")
    assert image.attrib["href"] == "daniel_ai_suite.png"
    assert (image.attrib["width"], image.attrib["height"]) == ("1536", "1024")

class Target:
    def markdown(self, markup, **kwargs):
        self.markup = markup


def _rendered(placement, *, served):
    target = Target()
    with mock.patch.object(brand, "_static_files_served", return_value=served):
        brand.render_suite_logo(target, placement=placement)
    return target.markup


def test_full_and_compact_render_without_app_state_or_remote_images():
    embedded = base64.b64encode(brand.LOGO.read_bytes()).decode()
    for placement in ("login", "sidebar", "hub"):
        for served in (True, False):
            markup = _rendered(placement, served=served)
            assert "Daniel AI Suite" in markup
            assert "background:#fff" in markup
            assert 'src="http' not in markup and 'href="http' not in markup
            assert "width:100%;height:auto" in markup
            assert (embedded in markup) is not served


def test_the_logo_adds_almost_nothing_to_the_page_text():
    """Embedded it was 1.57 million characters, parsed again by the browser at every background refresh."""
    for placement in ("login", "sidebar", "hub"):
        markup = _rendered(placement, served=True)
        assert "app/static/branding/daniel_ai_suite.png" in markup
        assert len(markup) < 1000


def test_this_app_serves_its_static_folder():
    config = (brand.LOGO.parents[2] / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    assert "enableStaticServing = true" in config
    assert brand._static_files_served()
