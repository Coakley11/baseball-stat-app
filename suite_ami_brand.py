"""AMI assistant identity (Applied Mathematical Intelligence): presentation only.

The approved AMI emblem marks the suite's shared assistant wherever an app already offers it
(Ask AMI, Ask the Music Coach, Basketball / Investment insight). It never replaces an app's own
logo. Local asset only, no network requests; with the asset missing every helper falls back to
the plain text heading the app showed before.

Canonical copy: daniel-ai-command-center (synced by scripts/sync_suite_cloud_modules.py).
"""
from __future__ import annotations

import base64
import html
from pathlib import Path

AMI_LOGO_PATH = Path(__file__).resolve().parent / "static" / "branding" / "ami_emblem_96.png"
AMI_LOGO_ALT = "AMI logo"

_cache: dict[tuple[int, int], str] = {}


def ami_logo_data_uri() -> str:
    """The shipped emblem as a data URI, refreshed when the file changes; '' when missing."""
    try:
        stat = AMI_LOGO_PATH.stat()
        key = (stat.st_mtime_ns, stat.st_size)
        if key not in _cache:
            _cache.clear()
            _cache[key] = "data:image/png;base64," + base64.b64encode(AMI_LOGO_PATH.read_bytes()).decode("ascii")
        return _cache[key]
    except OSError:
        return ""


def ami_logo_img_html(*, size: int = 28, css_class: str = "ami-logo") -> str:
    uri = ami_logo_data_uri()
    if not uri:
        return ""
    return (
        f'<img class="{html.escape(css_class, quote=True)}" src="{uri}" alt="{AMI_LOGO_ALT}" '
        f'width="{int(size)}" height="{int(size)}" '
        f'style="width:{int(size)}px;height:{int(size)}px;object-fit:contain;border-radius:{max(4, int(size) // 4)}px;'
        'flex-shrink:0;vertical-align:middle">'
    )


def ami_heading_html(title: str, *, size: int = 28, font_size: str = "1.25rem") -> str:
    """Logo + title as one level-3 heading; '' when the asset is unavailable."""
    img = ami_logo_img_html(size=size)
    if not img:
        return ""
    return (
        '<div class="ami-heading" role="heading" aria-level="3" '
        'style="display:flex;align-items:center;gap:0.5rem;margin:0.25rem 0 0.4rem 0;'
        f'font-size:{font_size};font-weight:700;line-height:1.25">'
        f"{img}<span>{html.escape(title)}</span></div>"
    )


def render_ami_heading(target, title: str, *, size: int = 28) -> None:
    """Render the assistant heading on ``target`` (st or st.sidebar)."""
    block = ami_heading_html(title, size=size)
    if block:
        target.markdown(block, unsafe_allow_html=True)
    else:
        target.markdown(f"### {title}")
