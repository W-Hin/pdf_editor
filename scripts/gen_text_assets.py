"""Generate the web mirror's width table and layout parity cases.

Run: venv/Scripts/python.exe scripts/gen_text_assets.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.text_layout import FONT_CODES, char_widths, layout_text  # noqa: E402

OUT = ROOT / "web" / "frontend" / "src"
SAMPLE = "The quick brown fox’s “jump” — €5"
PARAGRAPH = "The quick brown fox jumps over the lazy dog and keeps running far away"


def case(name, text, family="helvetica", bold=False, italic=False, size=14,
         line_spacing=1.0, box_width_pt=200, align="left"):
    inp = {
        "text": text, "family": family, "bold": bold, "italic": italic,
        "size": size, "line_spacing": line_spacing,
        "box_width_pt": box_width_pt, "align": align,
    }
    return {"name": name, "input": inp, "expected": layout_text(**inp)}


def build_cases():
    cases = [
        case("single_line_left", "Hello", box_width_pt=200),
        case("wrap_basic", PARAGRAPH, box_width_pt=150),
        case("long_word", "Supercalifragilisticexpialidocious WWWWWWWWWWWWWWWWWWWW", box_width_pt=90),
        case("blank_lines_and_trailing_newline", "a\n\nb\n"),
        case("double_space_kept", "a  b"),
        case("center", PARAGRAPH, box_width_pt=150, align="center"),
        case("right", PARAGRAPH, box_width_pt=150, align="right"),
    ]
    for ls in (1.0, 1.15, 1.5, 2.0):
        cases.append(case(f"spacing_{ls}", PARAGRAPH, box_width_pt=150, line_spacing=ls))
    for (family, bold, italic), code in FONT_CODES.items():
        cases.append(case(f"face_{code}", SAMPLE, family=family, bold=bold, italic=italic,
                          box_width_pt=120))
    cases.append(case("smart_punctuation", "‘single’ “double” – en — em … • ™ © é ñ ü", box_width_pt=100))
    cases.append(case("size_72_narrow", "Big words wrap", size=72, box_width_pt=100))
    cases.append(case("empty_text", ""))
    cases.append(case("single_glyph_wider_than_box", "W", size=72, box_width_pt=20))
    cases.append(case("leading_spaces", "  indented"))
    cases.append(case("trademark_and_minus", "Price™ −5 and Brand™ − more", box_width_pt=80))
    return cases


def dump(path, data):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=1) + "\n")


def main():
    codes = sorted(set(FONT_CODES.values()))
    dump(OUT / "textWidths.json", {c: char_widths(c) for c in codes})
    dump(OUT / "textLayoutCases.json", build_cases())


if __name__ == "__main__":
    main()
