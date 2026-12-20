"""Answer-first page building blocks (U1).

A page reads top to bottom as:

    page identity (page_head) → answer / takeaway (answer_card, metric_tiles, ranked_list)
    → next actions (action_row) → explore more (explore_more: filters, full tables, charts)

These helpers only present numbers the page already computed. They never compute a
statistic. All text is HTML-escaped unless a caller passes ``html=True`` content it built from
escaped parts.
"""

from __future__ import annotations

import html
from contextlib import contextmanager
from typing import Any, Callable, Iterable, Sequence

U1_CSS = """<style>
.u1-page-head { margin: 0 0 0.35rem 0; }
.u1-page-head .u1-title { font-size: 1.55rem; font-weight: 700; color: #0b2540; line-height: 1.25; margin: 0; }
.u1-page-head .u1-purpose { font-size: 0.95rem; color: #4a5d70; margin: 2px 0 0 0; }
.u1-answer { border: 1px solid #d8e2ec; border-left: 4px solid #1f5fa8; border-radius: 10px;
  padding: 12px 14px; background: #f6f9fc; margin: 0.25rem 0 0.6rem 0; }
.u1-answer.good { border-left-color: #2e7d4f; }
.u1-answer.warn { border-left-color: #b26a00; }
.u1-answer .u1-kicker { font-size: 0.72rem; font-weight: 700; letter-spacing: 0.06em;
  text-transform: uppercase; color: #5a6f82; }
.u1-answer .u1-headline { font-size: 1.2rem; font-weight: 700; color: #0b2540; margin: 2px 0 4px 0; line-height: 1.3; }
.u1-answer .u1-body { font-size: 0.93rem; color: #33475b; margin: 0; }
.u1-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(118px, 1fr)); gap: 8px; margin: 0.35rem 0 0.6rem 0; }
.u1-tile { border: 1px solid #e3e9f0; border-radius: 8px; padding: 8px 10px; background: #fff; min-width: 0; }
.u1-tile .u1-v { font-size: 1.2rem; font-weight: 700; color: #0b2540; overflow-wrap: anywhere; }
.u1-tile .u1-l { font-size: 0.74rem; color: #5a6f82; text-transform: uppercase; letter-spacing: 0.04em; }
.u1-tile .u1-s { font-size: 0.74rem; color: #6b7c8f; }
.u1-ranks { margin: 0.2rem 0 0.6rem 0; width: 100%; }
.u1-rank-row { display: flex; align-items: center; gap: 10px; padding: 7px 6px; border-bottom: 1px solid #eef2f6; min-width: 0; }
.u1-rank-row.me { background: #fff8e6; border-radius: 6px; }
.u1-ranks .u1-name { font-weight: 600; color: #0b2540; flex: 1 1 auto; min-width: 0; overflow-wrap: anywhere; }
.u1-ranks .u1-sub { font-size: 0.8rem; color: #5a6f82; }
.u1-ranks .u1-val { font-weight: 700; color: #0b2540; white-space: nowrap; }
.u1-badge { display: inline-flex; align-items: center; justify-content: center; width: 26px; height: 26px;
  border-radius: 50%; background: #e8eef5; color: #0b2540; font-weight: 700; font-size: 0.85rem; flex: 0 0 auto; }
.u1-badge.r1 { background: #f3d36b; } .u1-badge.r2 { background: #d6dce4; } .u1-badge.r3 { background: #e3b48a; }
.u1-pos { display: inline-block; font-size: 0.7rem; font-weight: 700; padding: 1px 6px; border-radius: 4px;
  background: #eef3f8; color: #28507a; margin-right: 4px; }
.u1-label { font-size: 0.78rem; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase;
  color: #5a6f82; margin: 0.6rem 0 0.2rem 0; }
.u1-banner { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 10px 14px; border-radius: 10px;
  background: #f4f8fc; border: 1px solid #dfe7ef; margin: 0.2rem 0 0.5rem 0; }
.u1-banner .u1-banner-title { font-size: 1.15rem; font-weight: 800; color: #0b2540; }
.u1-banner .u1-banner-tag { font-size: 0.72rem; font-weight: 700; letter-spacing: 0.05em; text-transform: uppercase;
  padding: 2px 8px; border-radius: 999px; background: #0b2540; color: #fff; }
.u1-banner .u1-banner-pill { font-size: 0.82rem; padding: 2px 9px; border-radius: 999px; background: #e8eef5; color: #28507a; font-weight: 600; }
.u1-kv { display: grid; grid-template-columns: auto 1fr; gap: 6px 14px; margin: 0.2rem 0 0.4rem 0; align-items: baseline; }
.u1-kv .u1-k { font-size: 0.8rem; color: #5a6f82; } .u1-kv .u1-v2 { font-weight: 700; color: #0b2540; font-size: 0.95rem; }
.u1-people { display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 6px 10px; margin: 0.2rem 0 0.5rem 0; }
.u1-person { display: flex; align-items: center; gap: 8px; min-width: 0; padding: 4px 6px; border-radius: 8px; background: #fafcfe; border: 1px solid #edf2f7; }
.u1-person .u1-av { width: 34px; height: 34px; border-radius: 50%; object-fit: cover; background: #e8eef5; flex: 0 0 auto;
  display: inline-flex; align-items: center; justify-content: center; font-weight: 700; font-size: 0.8rem; color: #28507a; }
.u1-person .u1-pname { font-size: 0.88rem; font-weight: 600; color: #0b2540; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.u1-person .u1-ppos { line-height: 1.1; }
.u1-sec { display: flex; align-items: center; gap: 8px; font-size: 1.12rem; font-weight: 800; color: #0b2540; margin: 0 0 0.45rem 0; }
.u1-sec .u1-sec-ic { display: inline-flex; width: 30px; height: 30px; align-items: center; justify-content: center; border-radius: 8px; background: #eef3f8; font-size: 1.05rem; }
.u1-chip.lg { font-size: 0.92rem; font-weight: 700; padding: 5px 12px; }
.u1-callout { margin: 0.5rem 0 0.2rem 0; padding: 9px 14px; border-radius: 10px; background: #fff7e8; border-left: 4px solid #e0a030; color: #5a3b00; font-size: 0.95rem; }
.u1-callout b { color: #3d2800; }
.u1-avw { position: relative; display: inline-block; width: 34px; height: 34px; flex: 0 0 auto; }
.u1-avw .u1-av { position: absolute; inset: 0; }
.u1-chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 0.2rem 0 0.5rem 0; }
.u1-chip { font-size: 0.82rem; padding: 3px 9px; border-radius: 999px; background: #eef3f8; color: #28507a; }
.u1-chip.good { background: #e6f4ec; color: #1f6b42; } .u1-chip.warn { background: #fff1dc; color: #8a5300; }
.u1-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 10px; margin: 0.3rem 0 0.4rem 0; }
.u1-card { border: 1px solid #dfe7ef; border-radius: 10px; padding: 12px 14px; background: #fff; min-width: 0; }
.u1-card .u1-card-title { font-weight: 700; color: #0b2540; font-size: 1.02rem; }
.u1-card .u1-card-body { font-size: 0.88rem; color: #4a5d70; margin-top: 3px; }
.u1-card.good { border-top: 3px solid #2e7d4f; } .u1-card.warn { border-top: 3px solid #b26a00; }
.u1-card .u1-card-sub { font-size: 0.8rem; color: #5a6f82; }
.u1-facts { display: flex; flex-wrap: wrap; gap: 6px 14px; margin: 6px 0 2px 0; }
.u1-fact { font-size: 0.8rem; color: #5a6f82; } .u1-fact b { color: #0b2540; font-size: 0.95rem; }
.u1-progress { height: 7px; background: #eef2f6; border-radius: 4px; overflow: hidden; margin: 4px 0 2px 0; }
.u1-progress > span { display: block; height: 7px; background: #1f5fa8; border-radius: 4px; }
.u1-muted { font-size: 0.82rem; color: #5a6f82; }
.u1-bars { margin: 0.2rem 0 0.6rem 0; }
.u1-bar-group { padding: 6px 0 4px 0; border-bottom: 1px solid #eef2f6; }
.u1-bar-group .u1-bar-label { font-size: 0.74rem; font-weight: 700; letter-spacing: 0.05em; color: #5a6f82; text-transform: uppercase; }
.u1-bar-row { display: grid; grid-template-columns: minmax(64px, 28%) minmax(0, 1fr) auto; align-items: center; gap: 8px; margin: 2px 0; }
.u1-bar-row .u1-bar-name { font-size: 0.86rem; color: #33475b; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.u1-bar-track { height: 10px; background: #eef2f6; border-radius: 5px; overflow: hidden; }
.u1-bar-track > span { display: block; height: 10px; border-radius: 5px; opacity: 0.55; }
.u1-bar-row.lead .u1-bar-track > span { opacity: 1; }
.u1-bar-row .u1-bar-val { font-size: 0.86rem; color: #33475b; min-width: 3.2em; text-align: right; }
.u1-bar-row.lead .u1-bar-val { font-weight: 700; color: #0b2540; }
.u1-commish { border: 1px solid #e3d6f2; border-left: 4px solid #6b3fa0; border-radius: 10px; background: #f8f4fc;
  padding: 9px 12px; margin: 0.25rem 0 0.5rem 0; color: #3b2160; font-size: 0.92rem; }
.u1-trade { display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr); gap: 8px; align-items: stretch; margin: 0.3rem 0 0.5rem 0; }
.u1-trade-side { border: 1px solid #dfe7ef; border-radius: 10px; padding: 10px 12px; background: #fff; min-width: 0; }
.u1-trade-side.give { border-top: 3px solid #b26a00; } .u1-trade-side.receive { border-top: 3px solid #2e7d4f; }
.u1-trade-side .u1-kicker { font-size: 0.72rem; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase; color: #5a6f82; }
.u1-trade-arrow { align-self: center; justify-self: center; font-size: 1.4rem; font-weight: 700; color: #1f5fa8; }
.u1-trade-player { padding: 5px 0; border-bottom: 1px solid #eef2f6; min-width: 0; }
.u1-trade-player:last-child { border-bottom: none; }
.u1-trade-player .u1-name { font-weight: 600; color: #0b2540; overflow-wrap: anywhere; }
.u1-trade-player .u1-sub { font-size: 0.8rem; color: #5a6f82; }
@media (max-width: 640px) { .u1-trade { grid-template-columns: minmax(0, 1fr); } .u1-trade-arrow { transform: rotate(90deg); } }
/* Feature identity (feature_identity.py): --fam is the feature family's colour, --fam-tint its light fill. */
.u1-page-head.u1-fam { display: flex; align-items: center; gap: 12px; padding: 2px 0 8px 0;
  border-bottom: 2px solid var(--fam-border, #e3e9f0); margin-bottom: 0.55rem; }
.u1-head-icon { flex: 0 0 auto; width: 46px; height: 46px; border-radius: 12px; display: flex; align-items: center;
  justify-content: center; font-size: 1.55rem; line-height: 1; background: var(--fam-tint, #eef3f8);
  border: 1px solid var(--fam-border, #dbe3ec); }
.u1-head-text { min-width: 0; }
.u1-family { font-size: 0.68rem; font-weight: 800; letter-spacing: 0.08em; text-transform: uppercase;
  color: var(--fam, #5a6f82); margin: 0 0 1px 0; }
.u1-page-head.u1-fam .u1-title { font-size: 1.5rem; }
@media (max-width: 640px) { .u1-head-icon { width: 40px; height: 40px; font-size: 1.3rem; border-radius: 10px; }
  .u1-page-head.u1-fam .u1-title { font-size: 1.3rem; } }
.u1-answer.u1-fam { border-left-color: var(--fam); }
.u1-tiles.u1-fam .u1-tile { border-top: 3px solid var(--fam); }
.u1-tile .u1-l abbr { text-decoration: none; cursor: help; }
.u1-tile .u1-v { font-size: 1.35rem; line-height: 1.2; font-variant-numeric: tabular-nums; }
.u1-tile .u1-hint { font-size: 0.72rem; color: #6b7c8f; margin-top: 1px; }
.u1-label.u1-fam { color: var(--fam); }
.u1-dir-head { display: flex; align-items: baseline; gap: 6px; margin: 0 0 2px 0; color: var(--fam); font-weight: 800;
  font-size: 0.8rem; letter-spacing: 0.06em; text-transform: uppercase; }
.u1-dir-sub { font-size: 0.82rem; color: #5a6f82; margin: 0 0 4px 0; }
</style>"""


def esc(text: Any) -> str:
    return html.escape(str(text if text is not None else ""), quote=True)


# Plain-English names for the stat abbreviations a tile can show (tooltip + a small hint line),
# so AVG / OPS / RBI are readable without baseball jargon.
STAT_HINTS = {
    "AVG": "Batting average", "BA": "Batting average", "OBP": "On-base percentage", "SLG": "Slugging percentage",
    "OPS": "On-base + slugging", "HR": "Home runs", "RBI": "Runs batted in", "R": "Runs", "H": "Hits",
    "2B": "Doubles", "3B": "Triples", "SB": "Stolen bases", "BB": "Walks", "AB": "At-bats", "SO": "Strikeouts",
    "WAR": "Wins above replacement", "G": "Games", "PA": "Plate appearances",
}


def _page_feature(st: Any) -> str:
    """The page being shown, when it is a real feature page other than Home (else "")."""
    try:
        from feature_identity import feature

        page = str(st.session_state.get("active_page") or "")
        feat = feature(page)
        return page if feat is not None and feat.family != "home" else ""
    except Exception:
        return ""


def _fam_style(feature: str) -> tuple[str, str]:
    """(" u1-fam", ' style="--fam:…"') for a page key or family key, or ("", "") when none."""
    if not feature:
        return "", ""
    try:
        from feature_identity import family
    except ImportError:
        return "", ""
    fam = family(feature)
    return " u1-fam", f' style="--fam:{fam.color};--fam-tint:{fam.tint};--fam-border:{fam.border}"'


def inject_css(st: Any) -> None:
    """Emit the U1 stylesheet (one small <style> block; pages call it once via page_head)."""
    st.markdown(U1_CSS, unsafe_allow_html=True)


def page_head(st: Any, title: str, purpose: str = "", *, feature: str = "") -> None:
    """Short page identity: title + one plain-language line.

    With ``feature`` (a page key), the feature's icon sits in a tile in its family colour, with
    the family name above the title, so every page says which part of the product it is in.
    A title that starts with that icon is shown without repeating it."""
    inject_css(st)
    purpose_html = f'<p class="u1-purpose">{esc(purpose)}</p>' if purpose else ""
    fam_cls, fam_style = _fam_style(feature)
    if fam_cls:
        from feature_identity import family, icon

        ico = icon(feature)
        text = title[len(ico):].strip() if ico and title.startswith(ico) else title
        fam = family(feature)
        st.markdown(
            f'<div class="u1-page-head{fam_cls}"{fam_style}>'
            f'<span class="u1-head-icon" aria-hidden="true">{esc(ico or fam.icon)}</span>'
            f'<div class="u1-head-text"><p class="u1-family">{esc(fam.name)}</p>'
            f'<p class="u1-title">{esc(text)}</p>{purpose_html}</div></div>',
            unsafe_allow_html=True,
        )
        return
    st.markdown(f'<div class="u1-page-head"><p class="u1-title">{esc(title)}</p>{purpose_html}</div>',
                unsafe_allow_html=True)


def answer_card(st: Any, headline: str, body: str = "", *, kicker: str = "", tone: str = "",
                body_html: bool = False, feature: str = "") -> None:
    """The first answer on the page. ``tone``: "" | "good" | "warn" (a tone wins over ``feature``,
    whose family colour otherwise marks the card; it defaults to the page being shown)."""
    tone_cls = f" {tone}" if tone in ("good", "warn") else ""
    fam_cls, fam_style = ("", "") if tone_cls else _fam_style(feature or _page_feature(st))
    kicker_html = f'<div class="u1-kicker">{esc(kicker)}</div>' if kicker else ""
    body_part = (body if body_html else esc(body)) if body else ""
    body_html_block = f'<p class="u1-body">{body_part}</p>' if body_part else ""
    st.markdown(
        f'<div class="u1-answer{tone_cls}{fam_cls}"{fam_style}>{kicker_html}<div class="u1-headline">{esc(headline)}</div>{body_html_block}</div>',
        unsafe_allow_html=True,
    )


def _tile_html(label: Any, value: Any, sub: Any) -> str:
    text = str(label if label is not None else "")
    hint = STAT_HINTS.get(text.strip().upper())
    label_html = f'<abbr title="{esc(hint)}">{esc(text)}</abbr>' if hint else esc(text)
    # A sub-line the page supplied wins; otherwise a bare abbreviation gets its plain name.
    under = f'<div class="u1-s">{esc(sub)}</div>' if sub else (f'<div class="u1-hint">{esc(hint)}</div>' if hint else "")
    return f'<div class="u1-tile"><div class="u1-l">{label_html}</div><div class="u1-v">{esc(value)}</div>{under}</div>'


def metric_tiles(st: Any, tiles: Iterable[tuple[str, Any, str]], *, feature: str = "") -> None:
    """Small metric tiles: (label, value, sub-line). Wraps on phones; never scrolls sideways.
    Stat abbreviations get their plain-English name; ``feature`` tints the tiles' top edge."""
    items = "".join(_tile_html(label, value, sub) for label, value, sub in tiles)
    if items:
        fam_cls, fam_style = _fam_style(feature or _page_feature(st))
        st.markdown(f'<div class="u1-tiles{fam_cls}"{fam_style}>{items}</div>', unsafe_allow_html=True)


def ranked_list(st: Any, rows: Sequence[dict[str, Any]], *, start: int = 1) -> None:
    """Rank badges + name + sub-line + value. Row keys: name, sub, value, me (bool), positions (list)."""
    items = []
    for i, row in enumerate(rows, start=start):
        rank = row.get("rank", i)
        try:
            rank_n = int(rank)
        except (TypeError, ValueError):
            rank_n = 0
        badge_cls = f" r{rank_n}" if 1 <= rank_n <= 3 else ""  # medal colour follows the rank, so ties match
        pos = "".join(f'<span class="u1-pos">{esc(p)}</span>' for p in (row.get("positions") or []))
        sub = f'<div class="u1-sub">{pos}{esc(row.get("sub") or "")}</div>' if (pos or row.get("sub")) else ""
        me = " me" if row.get("me") else ""
        items.append(
            f'<div class="u1-rank-row{me}"><span class="u1-badge{badge_cls}">{esc(rank)}</span>'
            f'<div class="u1-name">{esc(row.get("name"))}{sub}</div>'
            f'<span class="u1-val">{esc(row.get("value", ""))}</span></div>'
        )
    if items:
        st.markdown(f'<div class="u1-ranks">{"".join(items)}</div>', unsafe_allow_html=True)


def chips(st: Any, items: Iterable[tuple[str, str]], *, large: bool = False) -> None:
    """Small labelled chips: (text, tone) with tone "" | "good" | "warn". large=True gives them more emphasis."""
    size = " lg" if large else ""
    parts = "".join(f'<span class="u1-chip{(" " + t) if t in ("good", "warn") else ""}{size}">{esc(x)}</span>' for x, t in items)
    if parts:
        st.markdown(f'<div class="u1-chips">{parts}</div>', unsafe_allow_html=True)


def identity_banner(st: Any, icon: str, title: Any, *, tag: str = "", pills: Iterable[Any] = ()) -> None:
    """A prominent name line (a league or a team) with a small tag and short pills."""
    tag_html = f'<span class="u1-banner-tag">{esc(tag)}</span>' if tag else ""
    pill_html = "".join(f'<span class="u1-banner-pill">{esc(p)}</span>' for p in pills if str(p or "").strip())
    st.markdown(f'<div class="u1-banner"><span>{esc(icon)}</span><span class="u1-banner-title">{esc(title)}</span>'
                f'{tag_html}{pill_html}</div>', unsafe_allow_html=True)


def kv_grid(st: Any, rows: Iterable[tuple[str, Any]]) -> None:
    """Label / value pairs in two aligned columns."""
    body = "".join(f'<span class="u1-k">{esc(k)}</span><span class="u1-v2">{esc(v)}</span>' for k, v in rows if str(v or "") != "")
    if body:
        st.markdown(f'<div class="u1-kv">{body}</div>', unsafe_allow_html=True)


def people_rows(st: Any, people: Iterable[dict[str, Any]]) -> None:
    """Player rows: photo (or initials), name, position badges. Keys: name, positions (list), photo (url or "")."""
    items = []
    for p in people:
        name = str(p.get("name") or "")
        initials = "".join(w[0] for w in name.split()[:2]).upper() or "?"
        photo = str(p.get("photo") or "")
        # Initials sit underneath the photo: a missing or failed photo simply shows them.
        av = (f'<span class="u1-avw"><span class="u1-av">{esc(initials)}</span>'
              f'<img class="u1-av" src="{esc(photo)}" alt="" loading="lazy"></span>' if photo.startswith("https://")
              else f'<span class="u1-av">{esc(initials)}</span>')
        pos = "".join(f'<span class="u1-pos">{esc(x)}</span>' for x in (p.get("positions") or []))
        items.append(f'<div class="u1-person">{av}<div style="min-width:0"><div class="u1-pname">{esc(name)}</div>'
                     f'<div class="u1-ppos">{pos}</div></div></div>')
    if items:
        st.markdown(f'<div class="u1-people">{"".join(items)}</div>', unsafe_allow_html=True)


def section_heading(st: Any, icon: str, title: str, *, suffix: str = "") -> None:
    """A card's main heading: a small icon tile and a prominent title (optional muted suffix)."""
    tail = f' <span style="font-weight:600;color:#5a6f82;font-size:0.9rem">{esc(suffix)}</span>' if suffix else ""
    st.markdown(f'<div class="u1-sec"><span class="u1-sec-ic">{esc(icon)}</span><span>{esc(title)}{tail}</span></div>',
                unsafe_allow_html=True)


def callout(st: Any, label: str, text: str) -> None:
    """One highlighted line, e.g. the draft priorities."""
    st.markdown(f'<div class="u1-callout"><b>{esc(label)}</b> {esc(text)}</div>', unsafe_allow_html=True)


def section_label(st: Any, text: str, *, feature: str = "") -> None:
    fam_cls, fam_style = _fam_style(feature)
    st.markdown(f'<div class="u1-label{fam_cls}"{fam_style}>{esc(text)}</div>', unsafe_allow_html=True)


def tool_directory(st: Any, groups: Sequence[tuple[str, str, Sequence[str]]], *, key: str,
                   open_page: Callable[[str], Callable[[], None]], columns: int = 2) -> None:
    """Every tool, grouped by family: [(family key, one line, [page keys])]. Each page is one
    button (its icon and name, its purpose as the tooltip) that only schedules navigation.
    Families sit ``columns`` to a row and stack on phones."""
    from feature_identity import family, feature as feature_of

    groups = [g for g in groups if g[2]]
    for start in range(0, len(groups), columns):
        row = groups[start:start + columns]
        cols = st.columns(columns)
        for col, (fam_key, line, pages) in zip(cols, row):
            fam = family(fam_key)
            _cls, style = _fam_style(fam_key)
            with col.container(border=True, key=f"u1-dir-{key}-{fam.key}"):
                st.markdown(
                    f'<div class="u1-dir-head"{style}><span aria-hidden="true">{esc(fam.icon)}</span>{esc(fam.name)}</div>'
                    f'<div class="u1-dir-sub">{esc(line)}</div>',
                    unsafe_allow_html=True,
                )
                feats = [f for f in (feature_of(page) for page in pages) if f is not None]
                # Two buttons per row, kept two-up on phones (mobile_wrap_row), so a family stays compact.
                for pair_start in range(0, len(feats), 2):
                    pair = feats[pair_start:pair_start + 2]
                    try:
                        from mobile_foundation import mobile_wrap_row

                        wrap = mobile_wrap_row(st, f"u1-dir-row-{key}-{fam.key}-{pair_start}")
                    except ImportError:
                        wrap = st.container()
                    with wrap:
                        btn_cols = st.columns(2)
                    for btn_col, feat in zip(btn_cols, pair):
                        btn_col.button(f"{feat.icon} {feat.name}", key=f"u1_dir_{key}_{feat.page}", help=feat.purpose,
                                       on_click=open_page(feat.page), use_container_width=True, type="secondary")


def action_row(st: Any, actions: Sequence[tuple[Any, ...]], *, key: str, primary: int | None = 0) -> None:
    """2–4 next-step buttons: ``(label, callback)`` or ``(label, callback, icon)``; the icon is drawn left of the label.
    Each action runs its callback via ``on_click`` (survives reruns); callbacks should only schedule navigation or set
    state — never save or execute a move."""
    if not actions:
        return
    try:
        from mobile_foundation import mobile_wrap_row

        wrap = mobile_wrap_row(st, f"u1-actions-{key}")
    except ImportError:
        wrap = st.container()
    with wrap:
        cols = st.columns(len(actions))
    for i, (action, col) in enumerate(zip(actions, cols)):
        label, callback = action[0], action[1]
        icon = action[2] if len(action) > 2 and action[2] else None
        col.button(label, key=f"u1_action_{key}_{i}", on_click=callback, use_container_width=True, icon=icon,
                   type="primary" if primary is not None and i == primary else "secondary")


PLAYER_COLORS = ("#1f77b4", "#ff7f0e", "#2ca02c")  # matplotlib's default cycle, so the trend chart matches


def stat_bars(st: Any, groups: Sequence[dict[str, Any]]) -> None:
    """Head-to-head bars: one group per metric, one bar per player, the leader in full colour.

    ``groups``: [{"label": "HR", "rows": [{"name", "value", "fraction" (0–1), "lead" (bool)}]}].
    Player colours follow row order, so the first player is always blue."""
    parts = []
    for group in groups:
        rows = []
        for i, row in enumerate(group.get("rows") or []):
            width = max(0.0, min(1.0, float(row.get("fraction") or 0.0))) * 100
            lead = " lead" if row.get("lead") else ""
            rows.append(
                f'<div class="u1-bar-row{lead}"><span class="u1-bar-name">{esc(row.get("name"))}</span>'
                f'<span class="u1-bar-track"><span style="width:{width:.1f}%;background:{PLAYER_COLORS[i % len(PLAYER_COLORS)]}"></span></span>'
                f'<span class="u1-bar-val">{esc(row.get("value"))}</span></div>'
            )
        parts.append(f'<div class="u1-bar-group"><div class="u1-bar-label">{esc(group.get("label"))}</div>{"".join(rows)}</div>')
    if parts:
        st.markdown(f'<div class="u1-bars">{"".join(parts)}</div>', unsafe_allow_html=True)


def info_cards(st: Any, cards: Sequence[dict[str, Any]]) -> None:
    """Compact cards: title, sub-line, facts [(label, value)], body, tone ("" | "good" | "warn").
    Wraps to one column on phones."""
    items = []
    for card in cards:
        tone = f" {card['tone']}" if card.get("tone") in ("good", "warn") else ""
        sub = f'<div class="u1-card-sub">{esc(card.get("sub"))}</div>' if card.get("sub") else ""
        facts = "".join(f'<span class="u1-fact">{esc(k)} <b>{esc(v)}</b></span>' for k, v in (card.get("facts") or []))
        facts_html = f'<div class="u1-facts">{facts}</div>' if facts else ""
        body = f'<div class="u1-card-body">{esc(card.get("body"))}</div>' if card.get("body") else ""
        items.append(f'<div class="u1-card{tone}"><div class="u1-card-title">{esc(card.get("title"))}</div>{sub}{facts_html}{body}</div>')
    if items:
        st.markdown(f'<div class="u1-cards">{"".join(items)}</div>', unsafe_allow_html=True)


COMMISSIONER_PANEL_LABEL = "🛡️ Commissioner Tools"


def commissioner_panel(st: Any, *, expanded: bool = False) -> Any:
    """One clearly marked panel for commissioner-only controls (U3), kept apart from the owner's
    own team management. Returns the expander; callers fill it with ``with panel:`` as the page
    renders (it keeps its place on the page). The label is the same everywhere, so its
    open/closed state survives reruns. Callers show it only to commissioners."""
    panel = st.expander(COMMISSIONER_PANEL_LABEL, expanded=expanded)
    with panel:
        st.caption("Only the commissioner sees these. They change the league, or a team no manager has "
                   "claimed yet, and are logged as commissioner actions.")
    return panel


def proxy_banner(st: Any, text: str, detail: str = "") -> None:
    """Always-visible notice while the commissioner acts for another team, e.g.
    "Commissioner acting for Team 3" (``TeamControl.banner()``)."""
    inject_css(st)
    detail_html = f" {esc(detail)}" if detail else ""
    st.markdown(f'<div class="u1-commish">🛡️ <b>{esc(text)}.</b>{detail_html}</div>', unsafe_allow_html=True)


def trade_sides(st: Any, give: Sequence[dict[str, Any]], receive: Sequence[dict[str, Any]], *,
                give_title: str = "You give", receive_title: str = "You receive") -> None:
    """You give ⇄ You receive: one card per side, each player with position badges and a stat
    line. Rows: {"player", "position" ("SS/2B"), "stats_line"}. Stacks on phones."""
    def side(rows: Sequence[dict[str, Any]], title: str, cls: str) -> str:
        items = "".join(
            '<div class="u1-trade-player"><div class="u1-name">'
            + "".join(f'<span class="u1-pos">{esc(p.strip())}</span>'
                      for p in str(r.get("position") or "").replace(",", "/").split("/") if p.strip() and p.strip() != "—")
            + f'{esc(r.get("player"))}</div><div class="u1-sub">{esc(r.get("stats_line") or "")}</div></div>'
            for r in rows
        ) or '<div class="u1-muted">No players</div>'
        return f'<div class="u1-trade-side {cls}"><div class="u1-kicker">{esc(title)}</div>{items}</div>'

    st.markdown(f'<div class="u1-trade">{side(give, give_title, "give")}'
                f'<div class="u1-trade-arrow">⇄</div>{side(receive, receive_title, "receive")}</div>',
                unsafe_allow_html=True)


@contextmanager
def explore_more(st: Any, label: str = "Explore more", *, expanded: bool = False):
    """Everything advanced: full filters, full tables, secondary charts, methodology.

    Keep ``label`` constant for a page so the open/closed state survives reruns."""
    with st.expander(label, expanded=expanded):
        yield
