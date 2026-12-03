import { describe, expect, it } from "vitest";
import cases from "./textLayoutCases.json";
import {
  LINE_SPACINGS,
  PADDING_PT,
  derivedHeightFraction,
  describeChars,
  fontCode,
  layoutText,
  minBoxWidthPt,
  pxPerPt,
  runsPastRightEdge,
  unsupportedChars,
} from "./textLayout";

function expectClose(actual, expected, path = "") {
  if (typeof expected === "number") {
    expect(typeof actual, path).toBe("number");
    expect(actual, path).toBeCloseTo(expected, 9);
  } else if (Array.isArray(expected)) {
    expect(Array.isArray(actual), path).toBe(true);
    expect(actual.length, path).toBe(expected.length);
    expected.forEach((v, i) => expectClose(actual[i], v, `${path}[${i}]`));
  } else if (expected && typeof expected === "object") {
    expect(Object.keys(actual).sort(), path).toEqual(Object.keys(expected).sort());
    for (const k of Object.keys(expected)) expectClose(actual[k], expected[k], `${path}.${k}`);
  } else {
    expect(actual, path).toBe(expected);
  }
}

describe("layoutText parity with Python", () => {
  for (const c of cases) {
    it(c.name, () => {
      expectClose(layoutText(c.input), c.expected, c.name);
    });
  }
});

describe("helpers", () => {
  it("exports constants", () => {
    expect(PADDING_PT).toBe(2);
    expect(LINE_SPACINGS).toContain(1.0);
  });

  it("fontCode maps faces and falls back to helvetica", () => {
    expect(fontCode("times", true, true)).toBe("tibi");
    expect(fontCode("Courier", false, false)).toBe("cour");
    expect(fontCode("comic", true, false)).toBe("hebo");
  });

  it("unsupportedChars iterates by code point", () => {
    expect(unsupportedChars("a中b😀\n", "helvetica", false, false)).toEqual(["中", "😀"]);
  });

  it.each([
    ["helvetica", false, false],
    ["times", true, false],
    ["courier", false, true],
    ["times", true, true],
  ])("unsupportedChars accepts ™ and the minus sign in %s bold=%s italic=%s", (family, bold, italic) => {
    expect(unsupportedChars("Price™ −5", family, bold, italic)).toEqual([]);
  });

  it("the parity cases include ™ and the minus sign", () => {
    expect(cases.some((c) => c.input.text.includes("™") && c.input.text.includes("−"))).toBe(true);
  });

  it("describeChars names invisible characters, like describe_chars in Python", () => {
    expect(describeChars(["中", "文"])).toBe("中, 文");
    expect(describeChars(["\t"])).toBe("Tab");
    expect(describeChars(["\u2028", "\u2029"])).toBe(
      "line separator (U+2028), paragraph separator (U+2029)"
    );
    expect(describeChars(["\x07", "\r", "\u200b", "\u3000", "\u{1f600}"])).toBe(
      "U+0007, U+000D, U+200B, U+3000, \u{1f600}"
    );
  });

  it("derivedHeightFraction matches layout height over page height", () => {
    const el = {
      text: "The quick brown fox jumps over the lazy dog",
      family: "helvetica",
      bold: false,
      italic: false,
      size: 14,
      width: 0.5,
    };
    const expected =
      layoutText({
        text: el.text, family: "helvetica", bold: false, italic: false,
        size: 14, line_spacing: 1.0, box_width_pt: 200, align: "left",
      }).height / 800;
    expect(derivedHeightFraction(el, { w: 400, h: 800 })).toBeCloseTo(expected, 12);
  });
});

describe("pxPerPt", () => {
  it("is the rendered page width over the page width in points", () => {
    expect(pxPerPt(1391, { w: 612, h: 792 })).toBeCloseTo(2.2729, 4);
    expect(pxPerPt(1391, { w: 612, h: 792 })).toBeCloseTo(1391 / 612, 12);
  });

  it("is 0 while the page or its size is not measurable yet", () => {
    expect(pxPerPt(0, { w: 612, h: 792 })).toBe(0);
    expect(pxPerPt(1391, undefined)).toBe(0);
  });
});

describe("runsPastRightEdge", () => {
  const el = { text: "W", family: "helvetica", bold: false, italic: false, size: 72, x: 0.97, width: 0.03 };
  const page = { w: 600, h: 800 };
  it("uses max(width, minimum box width), like runs_past_right_edge in Python", () => {
    const minW = minBoxWidthPt(el) / page.w;
    expect(runsPastRightEdge(el, page)).toBe(true);
    expect(runsPastRightEdge({ ...el, x: 1 - minW }, page)).toBe(false);
    expect(runsPastRightEdge({ ...el, x: 0.5, width: 0.6 }, page)).toBe(true);
    expect(runsPastRightEdge({ ...el, x: 0.5, width: 0.5 }, page)).toBe(false);
  });
});

describe("minBoxWidthPt", () => {
  const base = { family: "helvetica", bold: false, italic: false, size: 10 };

  it("is the widest character of the text plus both paddings", () => {
    // Helvetica: i and l are 222, W is 944 per 1000 em.
    expect(minBoxWidthPt({ ...base, text: "il" })).toBeCloseTo(2.22 + 2 * PADDING_PT, 9);
    expect(minBoxWidthPt({ ...base, text: "iWl\nl" })).toBeCloseTo(9.44 + 2 * PADDING_PT, 9);
  });

  it("falls back to W for empty text", () => {
    expect(minBoxWidthPt({ ...base, text: "" })).toBeCloseTo(9.44 + 2 * PADDING_PT, 9);
  });

  it("keeps every character on a line when the box is that narrow", () => {
    const el = { ...base, text: "Wide words wrap", line_spacing: 1.0, align: "left" };
    const { lines } = layoutText({ ...el, box_width_pt: minBoxWidthPt(el) });
    for (const line of lines) expect(line.width).toBeLessThanOrEqual(minBoxWidthPt(el) - 2 * PADDING_PT + 1e-9);
  });
});
