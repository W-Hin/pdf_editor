"""Single layout rule for added text (``new_text`` elements).

The PDF export, the desktop preview and the JS mirror for the web preview all
use this rule. Strings are measured by summing per-character widths (from
``char_widths``) in string order, so the JS mirror reproduces results exactly
from the committed JSON files.
"""

from functools import lru_cache

import pymupdf

PADDING_PT = 2.0
LINE_HEIGHT_FACTOR = 1.2
_EPS = 1e-6

FONT_CODES = {
    ("helvetica", False, False): "helv",
    ("helvetica", True, False): "hebo",
    ("helvetica", False, True): "heit",
    ("helvetica", True, True): "hebi",
    ("times", False, False): "tiro",
    ("times", True, False): "tibo",
    ("times", False, True): "tiit",
    ("times", True, True): "tibi",
    ("courier", False, False): "cour",
    ("courier", True, False): "cobo",
    ("courier", False, True): "coit",
    ("courier", True, True): "cobi",
}

# Code points the width tables cover (only those the face has a glyph for).
# scripts/gen_text_assets.py writes the web mirror's tables from these.
_RANGES = (
    (0x0020, 0x007E),
    (0x00A0, 0x017F),
    (0x2000, 0x206F),
    (0x20A0, 0x20CF),
    (0x2122, 0x2122),  # ™ trade mark sign
    (0x2212, 0x2212),  # − minus sign
)


def font_code(family: str, bold: bool, italic: bool) -> str:
    key = (family.lower(), bool(bold), bool(italic))
    return FONT_CODES.get(key, FONT_CODES[("helvetica", bool(bold), bool(italic))])


@lru_cache(maxsize=None)
def char_widths(code: str) -> dict:
    """Width of each supported character at font size 1000 (cached)."""
    font = pymupdf.Font(code)
    widths = {}
    for lo, hi in _RANGES:
        for cp in range(lo, hi + 1):
            if font.has_glyph(cp):
                ch = chr(cp)
                widths[ch] = round(font.text_length(ch, fontsize=1000), 3)
    return widths


def unsupported_chars(text: str, family: str, bold: bool, italic: bool) -> list:
    widths = char_widths(font_code(family, bold, italic))
    return sorted({ch for ch in text if ch != "\n" and ch not in widths})


def min_box_width_pt(text: str, family: str, bold: bool, italic: bool, size: float) -> float:
    """Narrowest box (in points) an added-text element may have: its widest
    character plus the padding on both sides, so the layout can always place
    at least one character per line without it spilling past the box. Empty
    text measures "W"; a character the font lacks measures "?". Mirrored by
    minBoxWidthPt in web/frontend/src/textLayout.js."""
    widths = char_widths(font_code(family, bold, italic))
    chars = [ch for ch in text if ch != "\n"] or ["W"]
    return max(widths.get(ch, widths["?"]) for ch in chars) * size / 1000 + 2 * PADDING_PT


_EDGE_EPS = 1e-9

# What to do about a box that runs off the page, shared by Run's message and
# the desktop panel's warning (the web app's textProperties.js has the same).
OFF_RIGHT_ADVICE = "move it left or make the text smaller"
OFF_BOTTOM_ADVICE = "move it up or make it wider"


def runs_past_right_edge(el: dict, page_w_pt: float) -> bool:
    """Whether an added-text box draws past the page's right edge. Its
    effective width is max(width, min box width): a glyph is never broken,
    so it draws past a box narrower than itself. The one rule Run, the
    desktop flag and warning, and the web app's runsPastRightEdge use."""
    min_w = min_box_width_pt(el.get("text", ""), el["family"], el["bold"], el["italic"], el["size"]) / page_w_pt
    return el["x"] + max(el["width"], min_w) > 1 + _EDGE_EPS


_CHAR_NAMES = {
    "\t": "Tab",
    "\u2028": "line separator (U+2028)",
    "\u2029": "paragraph separator (U+2029)",
}


def describe_chars(chars) -> str:
    """Readable, comma-separated list of characters for a message. Invisible
    ones (control, format and whitespace characters) are named - "Tab",
    "line separator (U+2028)" or "U+XXXX" - instead of showing as blanks.
    Mirrored by describeChars in web/frontend/src/textLayout.js."""
    def label(ch: str) -> str:
        if ch in _CHAR_NAMES:
            return _CHAR_NAMES[ch]
        if not ch.isprintable():
            return f"U+{ord(ch):04X}"
        return ch
    return ", ".join(label(ch) for ch in chars)


def layout_text(
    text: str,
    family: str,
    bold: bool,
    italic: bool,
    size: float,
    line_spacing: float,
    box_width_pt: float,
    align: str = "left",
) -> dict:
    widths = char_widths(font_code(family, bold, italic))
    fallback = widths["?"]

    def w(s: str) -> float:
        total = 0.0
        for ch in s:
            total += widths.get(ch, fallback)
        return total * size / 1000

    avail = box_width_pt - 2 * PADDING_PT

    def fits(s: str) -> bool:
        return w(s) <= avail + _EPS

    lines = []
    for para in text.split("\n"):
        line = None
        for word in para.split(" "):
            cand = word if line is None else line + " " + word
            if fits(cand):
                line = cand
                continue
            if line is not None:
                lines.append(line)
                line = None
            while not fits(word) and len(word) > 1:
                k = 1
                for j in range(1, len(word)):
                    if fits(word[:j]):
                        k = j
                lines.append(word[:k])
                word = word[k:]
            line = word
        lines.append(line if line is not None else "")

    out = []
    for i, s in enumerate(lines):
        width = w(s)
        if align == "center":
            x = PADDING_PT + (avail - width) / 2
        elif align == "right":
            x = PADDING_PT + avail - width
        else:
            x = PADDING_PT
        out.append({
            "text": s,
            "x": x,
            "baseline": PADDING_PT + size + i * size * LINE_HEIGHT_FACTOR * line_spacing,
            "width": width,
        })
    n = len(lines)
    height = (
        2 * PADDING_PT
        + size * LINE_HEIGHT_FACTOR
        + (n - 1) * size * LINE_HEIGHT_FACTOR * line_spacing
    )
    return {
        "lines": out,
        "height": height,
        "underline": {"offset": size * 0.15, "thickness": max(0.5, size * 0.05)},
    }


def derived_height_fraction(el: dict, page_w_pt: float, page_h_pt: float) -> float:
    result = layout_text(
        el["text"],
        el["family"],
        el["bold"],
        el["italic"],
        el["size"],
        el.get("line_spacing", 1.0),
        el["width"] * page_w_pt,
        el.get("align", "left"),
    )
    return result["height"] / page_h_pt
