// JS mirror of app/core/text_layout.py. Keep the two in lockstep; the shared
// parity cases (textLayoutCases.json) are generated from the Python side.
import widthTables from "./textWidths.json";

export const PADDING_PT = 2.0;
export const LINE_SPACINGS = [1.0, 1.15, 1.5, 2.0];
const LINE_HEIGHT_FACTOR = 1.2;
const EPS = 1e-6;

const FONT_CODES = {
  "helvetica|0|0": "helv",
  "helvetica|1|0": "hebo",
  "helvetica|0|1": "heit",
  "helvetica|1|1": "hebi",
  "times|0|0": "tiro",
  "times|1|0": "tibo",
  "times|0|1": "tiit",
  "times|1|1": "tibi",
  "courier|0|0": "cour",
  "courier|1|0": "cobo",
  "courier|0|1": "coit",
  "courier|1|1": "cobi",
};

export function fontCode(family, bold, italic) {
  const b = bold ? 1 : 0;
  const i = italic ? 1 : 0;
  return (
    FONT_CODES[`${String(family).toLowerCase()}|${b}|${i}`] ||
    FONT_CODES[`helvetica|${b}|${i}`]
  );
}

export function unsupportedChars(text, family, bold, italic) {
  const widths = widthTables[fontCode(family, bold, italic)];
  const bad = new Set();
  for (const ch of Array.from(text)) {
    if (ch !== "\n" && !Object.prototype.hasOwnProperty.call(widths, ch)) bad.add(ch);
  }
  // Python sorts by code point; default JS sort is by UTF-16 unit, so compare explicitly.
  return Array.from(bad).sort((a, b) => a.codePointAt(0) - b.codePointAt(0));
}

const CHAR_NAMES = {
  "\t": "Tab",
  "\u2028": "line separator (U+2028)",
  "\u2029": "paragraph separator (U+2029)",
};

// Readable, comma-separated list of characters for a message. Invisible ones
// (control, format and whitespace characters - Python's not isprintable())
// are named - "Tab", "line separator (U+2028)" or "U+XXXX" - instead of
// showing as blanks. Mirrors describe_chars in app/core/text_layout.py.
export function describeChars(chars) {
  return chars
    .map((ch) => {
      if (Object.prototype.hasOwnProperty.call(CHAR_NAMES, ch)) return CHAR_NAMES[ch];
      if (ch !== " " && /^[\p{C}\p{Z}]$/u.test(ch)) {
        return `U+${ch.codePointAt(0).toString(16).toUpperCase().padStart(4, "0")}`;
      }
      return ch;
    })
    .join(", ");
}

export function layoutText({
  text,
  family,
  bold,
  italic,
  size,
  line_spacing,
  box_width_pt,
  align = "left",
}) {
  const widths = widthTables[fontCode(family, bold, italic)];
  const fallback = widths["?"];

  // Strings are arrays of code points; width sums in order, then scales.
  const w = (chars) => {
    let total = 0.0;
    for (const ch of chars) {
      total += Object.prototype.hasOwnProperty.call(widths, ch) ? widths[ch] : fallback;
    }
    return (total * size) / 1000;
  };
  const avail = box_width_pt - 2 * PADDING_PT;
  const fits = (chars) => w(chars) <= avail + EPS;

  const lines = [];
  for (const para of text.split("\n")) {
    let line = null;
    for (const wordStr of para.split(" ")) {
      let word = Array.from(wordStr);
      const cand = line === null ? word : [...line, " ", ...word];
      if (fits(cand)) {
        line = cand;
        continue;
      }
      if (line !== null) {
        lines.push(line);
        line = null;
      }
      while (!fits(word) && word.length > 1) {
        let k = 1;
        for (let j = 1; j < word.length; j++) {
          if (fits(word.slice(0, j))) k = j;
        }
        lines.push(word.slice(0, k));
        word = word.slice(k);
      }
      line = word;
    }
    lines.push(line !== null ? line : []);
  }

  const out = lines.map((chars, i) => {
    const width = w(chars);
    let x;
    if (align === "center") x = PADDING_PT + (avail - width) / 2;
    else if (align === "right") x = PADDING_PT + avail - width;
    else x = PADDING_PT;
    return {
      text: chars.join(""),
      x,
      baseline: PADDING_PT + size + i * size * LINE_HEIGHT_FACTOR * line_spacing,
      width,
    };
  });
  const n = lines.length;
  const height =
    2 * PADDING_PT +
    size * LINE_HEIGHT_FACTOR +
    (n - 1) * size * LINE_HEIGHT_FACTOR * line_spacing;
  return {
    lines: out,
    height,
    underline: { offset: size * 0.15, thickness: Math.max(0.5, size * 0.05) },
  };
}

export function derivedHeightFraction(el, pageSize) {
  const result = layoutText({
    text: el.text,
    family: el.family,
    bold: el.bold,
    italic: el.italic,
    size: el.size,
    line_spacing: el.line_spacing ?? 1.0,
    box_width_pt: el.width * pageSize.w,
    align: el.align ?? "left",
  });
  return result.height / pageSize.h;
}

// CSS pixels per PDF point for a page rendered `renderedWidthPx` wide.
// `pageSize` is the displayed page size in points. 0 until both are known.
export function pxPerPt(renderedWidthPx, pageSize) {
  if (!renderedWidthPx || !pageSize?.w) return 0;
  return renderedWidthPx / pageSize.w;
}

// Narrowest box (in points) an added-text element may be resized to: its
// widest character plus the padding on both sides, so the layout can always
// place at least one character per line. Empty text measures "W".
export function minBoxWidthPt({ text, family, bold, italic, size }) {
  const widths = widthTables[fontCode(family, bold, italic)];
  const chars = Array.from(text ?? "").filter((ch) => ch !== "\n");
  let widest = 0;
  for (const ch of chars.length ? chars : ["W"]) {
    const w = Object.prototype.hasOwnProperty.call(widths, ch) ? widths[ch] : widths["?"];
    if (w > widest) widest = w;
  }
  return (widest * size) / 1000 + 2 * PADDING_PT;
}

// Whether an added-text box draws past the page's right edge. Its effective
// width is max(width, minimum box width): a glyph is never broken, so it
// draws past a box narrower than itself. The rule Run uses; mirrors
// runs_past_right_edge in app/core/text_layout.py.
export function runsPastRightEdge(el, pageSize) {
  const minW = minBoxWidthPt(el) / pageSize.w;
  return el.x + Math.max(el.width, minW) > 1 + 1e-9;
}
