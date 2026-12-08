"""How an AMI answer is laid out in the panel (owner mobile testing 2026-12-07: answers read as one long block).

The answer text stays plain Markdown (tests, Command Center handoff and saved findings use it as is); this only
decides what the panel draws prominently:

* **lead** — the first paragraph when it is a short bold verdict (“**Recommendation: …**”, “**Short answer: …**”):
  drawn as a heading so the recommendation stands out from routine explanation;
* **interpretation** — AMI's “_I took “he” as …_” line: small, above the answer (easy to check, not in the way);
* **body** — everything else, in order (tables, “Why”, players);
* **notes** — whole-italic paragraphs (data context, method, “I haven't changed anything”): small text under the
  answer. Short notes stay visible; when they are long, the first stays visible and the rest go in an expander,
  so limitations remain visible but boilerplate doesn't bury the answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_ITALIC_PARA = re.compile(r"^_[^_].*[^_]_$", re.S)
_LEAD = re.compile(r"^\*\*(?P<head>[^*]{4,160})\*\*(?P<rest>.{0,220})$", re.S)
VISIBLE_NOTES_CHARS = 260


@dataclass
class Layout:
    interpretation: str = ""
    lead: str = ""
    body: str = ""
    notes_visible: list[str] = field(default_factory=list)
    notes_more: list[str] = field(default_factory=list)


def _unitalic(p: str) -> str:
    return p[1:-1].strip() if _ITALIC_PARA.match(p) else p


def layout_answer(text: str) -> Layout:
    paras = [p.strip() for p in re.split(r"\n\s*\n", str(text or "").strip()) if p.strip()]
    out = Layout()
    if paras and paras[0].startswith("_I took ") and _ITALIC_PARA.match(paras[0]):
        out.interpretation = _unitalic(paras.pop(0))
    notes = [p for p in paras if _ITALIC_PARA.match(p) and "\n" not in p]
    body = [p for p in paras if p not in notes]
    if body:
        m = _LEAD.match(body[0])
        if m and "\n" not in body[0] and "|" not in body[0]:
            out.lead = (m.group("head") + m.group("rest")).strip()
            body = body[1:]
    out.body = "\n\n".join(body)
    plain = [_unitalic(n) for n in notes]
    if sum(len(n) for n in plain) <= VISIBLE_NOTES_CHARS:
        out.notes_visible = plain
    else:
        out.notes_visible, out.notes_more = plain[:1], plain[1:]
    if not out.body and not out.lead and plain:  # an answer that is only a note: show it as the answer
        out.body, out.notes_visible, out.notes_more = "\n\n".join(plain), [], []
    return out
