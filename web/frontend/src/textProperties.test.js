import { describe, expect, it } from "vitest";
import {
  BORDER_WIDTHS,
  isNoopPatch,
  parseSizeInput,
  propertiesPanelTarget,
  sizeFieldPatch,
  textBoxWarning,
} from "./textProperties";

const box = (over = {}) => ({
  id: "t1",
  type: "new_text",
  page: 1,
  x: 0.1,
  y: 0.1,
  width: 0.3,
  height: 0.05,
  text: "Hello",
  family: "helvetica",
  bold: false,
  italic: false,
  size: 14,
  ...over,
});
const image = { id: "i1", type: "image", page: 1, x: 0, y: 0, width: 0.2, height: 0.2 };

describe("propertiesPanelTarget", () => {
  const elements = [box(), box({ id: "t2" }), image];
  const target = (over) =>
    propertiesPanelTarget({ elements, editingTextId: null, selectedId: null, activeMode: "select", ...over });

  it("shows the box being edited even when nothing is selected", () => {
    expect(target({ editingTextId: "t2", activeMode: "new_text" })).toEqual({ mode: "new_text", element: elements[1] });
  });
  it("prefers the box being edited over a different selection", () => {
    expect(target({ editingTextId: "t2", selectedId: "i1" })).toEqual({ mode: "new_text", element: elements[1] });
  });
  it("shows a selected added-text box", () => {
    expect(target({ selectedId: "t1" })).toEqual({ mode: "new_text", element: elements[0] });
  });
  it("offers only actions for any other selected element", () => {
    expect(target({ selectedId: "i1", activeMode: "new_text" })).toEqual({ mode: "element", element: image });
  });
  it("edits the next box's defaults in Add Text with nothing selected", () => {
    expect(target({ activeMode: "new_text" })).toEqual({ mode: "defaults", element: null });
  });
  it("shows a hint otherwise", () => {
    expect(target({ activeMode: "draw" })).toEqual({ mode: "hint", element: null });
  });
  it("ignores ids of elements that no longer exist", () => {
    expect(target({ editingTextId: "gone", selectedId: "gone", activeMode: "new_text" })).toEqual({
      mode: "defaults",
      element: null,
    });
  });
});

describe("parseSizeInput", () => {
  it.each([
    ["12", 12],
    [" 10.5 ", 10.5],
    ["0.5", 0.5],
  ])("accepts %p", (text, size) => {
    expect(parseSizeInput(text)).toBe(size);
  });
  it.each(["", "   ", "0", "-4", "abc", "12pt", "Infinity", "NaN", "1e999"])("rejects %p", (text) => {
    expect(parseSizeInput(text)).toBeNull();
  });
});

describe("sizeFieldPatch", () => {
  it("applies a valid new size", () => {
    expect(sizeFieldPatch("18", 14)).toEqual({ size: 18 });
  });
  it("does nothing for an unchanged size", () => {
    expect(sizeFieldPatch("14", 14)).toBeNull();
  });
  it("does nothing for a cleared or invalid field (the field reverts)", () => {
    expect(sizeFieldPatch("", 14)).toBeNull();
    expect(sizeFieldPatch("x", 14)).toBeNull();
  });
});

describe("textBoxWarning", () => {
  it("is null for a printable box on the page", () => {
    expect(textBoxWarning(box())).toBeNull();
  });
  const page = { w: 600, h: 800 };
  it("warns when the box runs off the bottom of the page", () => {
    expect(textBoxWarning(box({ y: 0.98 }), page)).toBe(
      "This box runs off the page — move it up or make it wider."
    );
  });
  it("warns when the box runs past the right edge of the page", () => {
    expect(textBoxWarning(box({ x: 0.8, width: 0.3 }), page)).toBe(
      "This box runs off the page — move it left or make the text smaller."
    );
    expect(textBoxWarning(box({ x: 0.7, width: 0.3 }), page)).toBeNull();
  });
  it("warns when a glyph wider than the box takes it past the right edge (same rule as Run)", () => {
    // The box itself ends on the page, but its widest glyph plus padding does not.
    const el = box({ x: 0.97, width: 0.03, size: 72, text: "W" });
    expect(el.x + el.width).toBeLessThanOrEqual(1);
    expect(textBoxWarning(el, page)).toBe(
      "This box runs off the page — move it left or make the text smaller."
    );
  });
  it("lists characters the font can't print", () => {
    expect(textBoxWarning(box({ text: "Hi 中文 中" }))).toBe(
      "These characters can't be printed: 中, 文"
    );
  });
  it("names invisible characters instead of showing blanks", () => {
    expect(textBoxWarning(box({ text: "a\tb 中\u2028" }))).toBe(
      "These characters can't be printed: Tab, line separator (U+2028), 中"
    );
  });
  it("gives both warnings together", () => {
    expect(textBoxWarning(box({ y: 0.98, text: "中" }), page)).toBe(
      "This box runs off the page — move it up or make it wider. These characters can't be printed: 中"
    );
  });
});

describe("isNoopPatch", () => {
  it("is true when every patched field already has that value", () => {
    expect(isNoopPatch(box(), { bold: false, size: 14 })).toBe(true);
  });
  it("is false when any field changes", () => {
    expect(isNoopPatch(box(), { bold: false, size: 16 })).toBe(false);
    expect(isNoopPatch(box(), { border_color: "#000000" })).toBe(false);
  });
});

describe("BORDER_WIDTHS", () => {
  it("runs 0.5 to 4 in steps of 0.5", () => {
    expect(BORDER_WIDTHS).toEqual([0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4]);
  });
});
