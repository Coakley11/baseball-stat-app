"""Test and fixture files use fictional email addresses only.

Every address in a test or fixture file must be on a reserved, non-deliverable domain (RFC 2606 / RFC 6761):
``example.com``, ``example.org``, ``example.net``, or any domain with an ``example``, ``test``, ``invalid`` or
``localhost`` label (for example ``mail-a.example`` or ``db.example.supabase.co``). Real mailbox providers and other
registered domains are refused, so a real person's address cannot be committed with a test by accident.
"""

from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EMAIL_RX = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
RESERVED_LABELS = {"example", "test", "invalid", "localhost"}
RESERVED_SUFFIXES = ("example.com", "example.org", "example.net")
SCANNED_SUFFIXES = {".py", ".json", ".txt", ".csv", ".md", ".toml", ".yaml", ".yml", ".html", ".sql"}


def is_fictional_domain(domain: str) -> bool:
    d = domain.lower().rstrip(".")
    if d.endswith(RESERVED_SUFFIXES):
        return True
    return any(label in RESERVED_LABELS for label in d.split("."))


def fixture_files() -> list[Path]:
    """Tracked files under tests/ and any fixtures/ folder (untracked scratch files are not part of a commit)."""
    try:
        out = subprocess.run(["git", "ls-files", "tests", "*fixtures*"], cwd=ROOT, capture_output=True, text=True,
                             check=True).stdout.split()
        paths = [ROOT / p for p in out]
    except Exception:  # noqa: BLE001 - not a git checkout: scan the folder
        paths = list((ROOT / "tests").rglob("*"))
    return [p for p in paths if p.is_file() and p.suffix.lower() in SCANNED_SUFFIXES]


def offending_addresses(text: str) -> list[str]:
    return [m.group(0) for m in EMAIL_RX.finditer(text) if not is_fictional_domain(m.group(1))]


class FixtureEmailsAreFictionalTests(unittest.TestCase):
    def test_rule_accepts_reserved_and_refuses_real_domains(self) -> None:
        for ok in ("qa@example.com", "a@mail-a.example", "x@db.example.supabase.co", "u@host.test", "n@x.invalid",
                   "me@localhost.localdomain"):
            self.assertEqual(offending_addresses(ok), [], ok)
        for bad in ("someone@" + "gmail.com", "someone@" + "aol.com", "a@" + "b.com", "j@" + "mailhost.net"):
            self.assertEqual(offending_addresses(bad), [bad], bad)

    def test_test_and_fixture_files_use_fictional_addresses_only(self) -> None:
        problems: list[str] = []
        for path in fixture_files():
            if path.resolve() == Path(__file__).resolve():
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for addr in offending_addresses(text):
                domain = addr.split("@", 1)[1]
                problems.append(f"{path.relative_to(ROOT).as_posix()}: …@{domain}")
        self.assertEqual(problems, [], "Use a fictional address on a reserved domain (e.g. example.com) instead:\n"
                         + "\n".join(sorted(set(problems))))


if __name__ == "__main__":
    unittest.main()
