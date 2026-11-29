import { describe, expect, it } from "vitest";
import cases from "./textLayoutCases.json";
import {
  LINE_SPACINGS,
  PADDING_PT,
  derivedHeightFraction,
  fontCode,
  layoutText,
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
