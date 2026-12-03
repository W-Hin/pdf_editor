import json
from pathlib import Path

import pymupdf
import pytest

from app.core.text_layout import (
    FONT_CODES,
    PADDING_PT,
    char_widths,
    derived_height_fraction,
    describe_chars,
    font_code,
    layout_text,
    min_box_width_pt,
    unsupported_chars,
)

SRC = Path(__file__).resolve().parent.parent / "web" / "frontend" / "src"
CODES = sorted(set(FONT_CODES.values()))


def test_twelve_codes():
    assert len(CODES) == 12


@pytest.mark.parametrize("code", CODES)
def test_char_widths_match_pymupdf(code):
    font = pymupdf.Font(code)
    widths = char_widths(code)
    for ch in "A’—€ é":
        assert widths[ch] == round(font.text_length(ch, fontsize=1000), 3)
    assert "’" in char_widths("helv")
    assert "€" in char_widths("helv")


def test_font_code_unknown_family_falls_back_to_helvetica():
    assert font_code("Comic", True, False) == "hebo"
    assert font_code("Times", False, True) == "tiit"


def test_single_line_left():
    r = layout_text("Hi", "helvetica", False, False, 10, 1.0, 200)
    assert len(r["lines"]) == 1
    line = r["lines"][0]
    cw = char_widths("helv")
    assert line["x"] == 2.0
    assert line["baseline"] == 12.0
    assert r["height"] == 2 * 2 + 12.0
    assert line["width"] == (cw["H"] + cw["i"]) * 10 / 1000


def test_wraps_and_drops_space_at_wrap():
    cw = char_widths("helv")
    w = lambda s: sum(cw[c] for c in s) * 10 / 1000
    box = 2 * 2 + (w("aaa bbb") + w("aaa bbb ccc")) / 2
    r = layout_text("aaa bbb ccc", "helvetica", False, False, 10, 1.0, box)
    assert [l["text"] for l in r["lines"]] == ["aaa bbb", "ccc"]


def test_breaks_long_word():
    text = "W" * 40
    r = layout_text(text, "helvetica", False, False, 10, 1.0, 60)
    assert len(r["lines"]) > 1
    for line in r["lines"]:
        assert line["width"] <= 56 + 1e-6
    assert "".join(l["text"] for l in r["lines"]) == text


def test_alignment_center_and_right():
    left = layout_text("Hi", "helvetica", False, False, 10, 1.0, 100)["lines"][0]
    c = layout_text("Hi", "helvetica", False, False, 10, 1.0, 100, align="center")["lines"][0]
    r = layout_text("Hi", "helvetica", False, False, 10, 1.0, 100, align="right")["lines"][0]
    avail = 96
    assert left["x"] == 2.0
    assert c["x"] == 2.0 + (avail - c["width"]) / 2
    assert r["x"] == 2.0 + avail - r["width"]


def test_line_spacing_affects_baselines_and_height():
    r = layout_text("a\nb", "helvetica", False, False, 10, 2.0, 100)
    assert r["lines"][1]["baseline"] - r["lines"][0]["baseline"] == pytest.approx(10 * 2.4)
    assert r["height"] == pytest.approx(4 + 12 + 24)


def test_unsupported_chars():
    assert unsupported_chars("a中b😀\n", "helvetica", False, False) == ["中", "😀"]


@pytest.mark.parametrize("code", CODES)
def test_trademark_and_minus_sign_are_supported_in_every_face(code):
    widths = char_widths(code)
    assert "™" in widths and "−" in widths


def test_describe_chars_names_invisible_characters():
    assert describe_chars(["中", "文"]) == "中, 文"
    assert describe_chars(["\t"]) == "Tab"
    assert describe_chars(["\u2028", "\u2029"]) == "line separator (U+2028), paragraph separator (U+2029)"
    # any other control, format or whitespace character gets its code point
    assert describe_chars(["\x07", "\r", "\u200b", "\u3000", "\U0001f600"]) == (
        "U+0007, U+000D, U+200B, U+3000, \U0001f600"
    )


def test_derived_height_fraction():
    el = {
        "text": "Some words that should wrap in a narrow box",
        "family": "helvetica", "bold": False, "italic": False,
        "size": 14, "width": 0.5, "align": "left",
    }
    expected = layout_text(el["text"], "helvetica", False, False, 14, 1.0, 200)["height"] / 800
    assert derived_height_fraction(el, 400, 800) == expected


def test_cases_file_matches_python():
    cases = json.loads((SRC / "textLayoutCases.json").read_text(encoding="utf-8"))
    assert cases
    for case in cases:
        assert layout_text(**case["input"]) == case["expected"], case["name"]


def test_widths_file_matches_python():
    data = json.loads((SRC / "textWidths.json").read_text(encoding="utf-8"))
    for code in CODES:
        assert data[code] == char_widths(code)


def test_runs_past_right_edge_uses_the_effective_width():
    # Mirrors runsPastRightEdge in web/frontend/src/textLayout.js.
    from app.core.text_layout import runs_past_right_edge
    el = {"text": "W", "family": "helvetica", "bold": False, "italic": False, "size": 72, "x": 0.97, "width": 0.03}
    min_w = min_box_width_pt("W", "helvetica", False, False, 72) / 600
    assert runs_past_right_edge(el, 600)
    assert not runs_past_right_edge({**el, "x": 1 - min_w}, 600)
    assert runs_past_right_edge({**el, "x": 0.5, "width": 0.6}, 600)
    assert not runs_past_right_edge({**el, "x": 0.5, "width": 0.5}, 600)


def test_min_box_width_pt_is_the_widest_character_plus_padding():
    # Mirrors minBoxWidthPt in web/frontend/src/textLayout.js.
    w = char_widths("helv")
    assert min_box_width_pt("il", "helvetica", False, False, 10) == pytest.approx(
        max(w["i"], w["l"]) * 10 / 1000 + 2 * PADDING_PT)
    assert min_box_width_pt("iWl\nl", "helvetica", False, False, 10) == pytest.approx(
        w["W"] * 10 / 1000 + 2 * PADDING_PT)
    # empty text measures "W"; a character the font lacks measures "?"
    assert min_box_width_pt("", "helvetica", False, False, 10) == pytest.approx(w["W"] * 10 / 1000 + 2 * PADDING_PT)
    assert min_box_width_pt("中", "helvetica", False, False, 10) == pytest.approx(w["?"] * 10 / 1000 + 2 * PADDING_PT)
    # the face matters
    cb = char_widths("cobo")
    assert min_box_width_pt("i", "courier", True, False, 20) == pytest.approx(cb["i"] * 20 / 1000 + 2 * PADDING_PT)
