"""Streamlit's magic is off (first page 7-8 s faster). That is safe only while the main file has nothing for it to show."""
import tomllib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def shown_by_magic(source: str) -> list[int]:
    from streamlit.runtime.scriptrunner import magic

    lines: list[int] = []
    real = magic._build_st_write_call
    with mock.patch.object(magic, "_build_st_write_call", side_effect=lambda nodes: lines.extend(n.lineno for n in nodes) or real(nodes)):
        magic.add_magic(source, "streamlit_app.py")
    return lines


def test_magic_is_off():
    assert tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))["runner"]["magicEnabled"] is False


def test_the_main_file_shows_nothing_through_magic():
    assert shown_by_magic((ROOT / "streamlit_app.py").read_text(encoding="utf-8-sig")) == []


def test_the_check_finds_a_bare_expression():
    assert shown_by_magic("x = 1\nx\nprint(x)\n") == [2]
