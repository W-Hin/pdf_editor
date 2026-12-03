import { describe, expect, it } from "vitest";
import {
  NEW_TEXT_DEFAULTS,
  NEW_TEXT_DEFAULT_WIDTH,
  duplicateElements,
  duplicateSelection,
  finishTextEdit,
  isOffPage,
  isSwallowedTypingKey,
  keepPlaceNotice,
  patchElement,
  placeNewText,
  shiftForPaste,
  shouldEndTextEdit,
  shouldPlaceNewText,
  textBoxResizeWidth,
  unmeasuredPageNotice,
} from "./editElementsState";
import { derivedHeightFraction, minBoxWidthPt } from "./textLayout";

const pageSizes = { 1: { w: 600, h: 800 } };
const place = (point, style, els = []) =>
  placeNewText(els, { id: "t1", page: 1, point, style }, pageSizes);

describe("placeNewText", () => {
  it("creates a defaulted empty element centred on the point", () => {
    const [el] = place({ x: 0.5, y: 0.5 });
    expect(el).toMatchObject({ id: "t1", type: "new_text", page: 1, text: "", ...NEW_TEXT_DEFAULTS });
    expect(el.width).toBe(NEW_TEXT_DEFAULT_WIDTH);
    expect(el.x).toBeCloseTo(0.5 - 0.125);
    expect(el.height).toBeCloseTo(derivedHeightFraction(el, pageSizes[1]));
    expect(el.y).toBeCloseTo(0.5 - el.height / 2);
  });
  it("clamps at the page edges", () => {
    const [tl] = place({ x: 0, y: 0 });
    expect(tl.x).toBe(0);
    expect(tl.y).toBe(0);
    const [br] = place({ x: 1, y: 1 });
    expect(br.x).toBeCloseTo(1 - br.width);
    expect(br.y).toBeCloseTo(1 - br.height);
  });
  it("lets style override the defaults", () => {
    const [el] = place({ x: 0.5, y: 0.5 }, { size: 30, bold: true });
    expect(el.size).toBe(30);
    expect(el.bold).toBe(true);
    expect(el.family).toBe(NEW_TEXT_DEFAULTS.family);
  });
  it("ignores placement when the page size is unknown", () => {
    const els = [];
    expect(placeNewText(els, { id: "t", page: 9, point: { x: 0, y: 0 } }, pageSizes)).toBe(els);
  });
});

describe("patchElement", () => {
  const base = () => place({ x: 0.3, y: 0.3 });
  const typed = () => patchElement(base(), "t1", { text: "Hello" }, pageSizes);
  it("recomputes a larger height for a bigger size", () => {
    const before = typed()[0];
    const after = patchElement(typed(), "t1", { size: 20 }, pageSizes)[0];
    expect(after.size).toBe(20);
    expect(after.height).toBeGreaterThan(before.height);
  });
  it.each([0, NaN, "", -3, Infinity])("ignores invalid size %p but applies the rest", (bad) => {
    const after = patchElement(typed(), "t1", { size: bad, x: 0.4 }, pageSizes)[0];
    expect(after.size).toBe(NEW_TEXT_DEFAULTS.size);
    expect(after.x).toBe(0.4);
  });
  it("ignores an unknown line_spacing", () => {
    const after = patchElement(typed(), "t1", { line_spacing: 1.7 }, pageSizes)[0];
    expect(after.line_spacing).toBe(1.0);
    expect(patchElement(typed(), "t1", { line_spacing: 1.5 }, pageSizes)[0].line_spacing).toBe(1.5);
  });
  it("recomputes height when the width shrinks", () => {
    const long = patchElement(base(), "t1", { text: "word ".repeat(30) }, pageSizes);
    const wide = long[0].height;
    const narrow = patchElement(long, "t1", { width: 0.1 }, pageSizes)[0];
    expect(narrow.height).toBeGreaterThan(wide);
  });
  it("just merges non-text elements", () => {
    const els = [{ id: "i", type: "image", page: 1, x: 0, y: 0, width: 0.2, height: 0.2 }];
    const out = patchElement(els, "i", { x: 0.5, size: 0 }, pageSizes);
    expect(out[0]).toMatchObject({ x: 0.5, height: 0.2, size: 0 });
  });
  it("merges without recompute when the page size is missing", () => {
    const els = [{ ...base()[0], page: 7 }];
    const out = patchElement(els, "t1", { text: "x", size: 40 }, pageSizes)[0];
    expect(out.size).toBe(40);
    expect(out.height).toBe(els[0].height);
  });
  it.each([
    [{ size: 72 }],
    [{ family: "courier", size: 40 }],
    [{ bold: true, size: 60 }],
    [{ italic: true, size: 60 }],
    [{ text: "WWW", size: 40 }],
  ])("widens a box too narrow for its text after %o", (patch) => {
    // The minimum width (widest character plus padding) holds after a style
    // or text change too, not only on resize.
    const narrow = patchElement(base(), "t1", { text: "iii", width: 0.02 }, pageSizes);
    const after = patchElement(narrow, "t1", patch, pageSizes)[0];
    expect(after.width).toBeCloseTo(minBoxWidthPt(after) / pageSizes[1].w, 12);
    expect(after.height).toBeCloseTo(derivedHeightFraction(after, pageSizes[1]), 12);
  });
  it("never narrows a box that is wide enough", () => {
    const after = patchElement(typed(), "t1", { size: 20, bold: true }, pageSizes)[0];
    expect(after.width).toBe(NEW_TEXT_DEFAULT_WIDTH);
  });
  it("leaves other elements untouched", () => {
    const els = [...base(), { id: "o", type: "image", page: 1, x: 0, y: 0, width: 0.1, height: 0.1 }];
    const out = patchElement(els, "t1", { x: 0.1 }, pageSizes);
    expect(out[1]).toBe(els[1]);
  });
});

describe("finishTextEdit", () => {
  const snapEls = () => patchElement(place({ x: 0.5, y: 0.5 }), "t1", { text: "Hi" }, pageSizes);
  it("removes a new empty element with no undo", () => {
    const els = place({ x: 0.5, y: 0.5 });
    const r = finishTextEdit(els, "t1", []);
    expect(r.elements).toEqual([]);
    expect(r.undoSnapshot).toBeNull();
  });
  it("removes an emptied existing element with an undo snapshot", () => {
    const snapshot = snapEls();
    const els = patchElement(snapshot, "t1", { text: "  \n " }, pageSizes);
    const r = finishTextEdit(els, "t1", snapshot);
    expect(r.elements).toEqual([]);
    expect(r.undoSnapshot).toBe(snapshot);
  });
  it("returns no undo when unchanged", () => {
    const snapshot = snapEls();
    const r = finishTextEdit(snapEls(), "t1", snapshot);
    expect(r.undoSnapshot).toBeNull();
    expect(r.elements).toHaveLength(1);
  });
  it("returns the snapshot when changed", () => {
    const snapshot = snapEls();
    const els = patchElement(snapshot, "t1", { text: "Hi there" }, pageSizes);
    expect(finishTextEdit(els, "t1", snapshot).undoSnapshot).toBe(snapshot);
  });
  it("returns the snapshot when only the box's stacking order changed", () => {
    const other = { id: "o", type: "image", page: 1, x: 0, y: 0, width: 0.1, height: 0.1 };
    const snapshot = [...snapEls(), other];
    const els = [other, snapshot[0]]; // brought to front during the edit
    expect(finishTextEdit(els, "t1", snapshot).undoSnapshot).toBe(snapshot);
  });
  it("keeps size and move made during the edit (reported steps)", () => {
    const snapshot = [];
    let els = place({ x: 0.5, y: 0.5 });
    els = patchElement(els, "t1", { text: "Hello" }, pageSizes);
    els = patchElement(els, "t1", { size: 24 }, pageSizes);
    els = patchElement(els, "t1", { x: 0.1, y: 0.2 }, pageSizes);
    const r = finishTextEdit(els, "t1", snapshot);
    expect(r.elements[0]).toMatchObject({ text: "Hello", size: 24, x: 0.1, y: 0.2 });
    expect(r.undoSnapshot).toBe(snapshot);
  });
});

describe("duplicateElements", () => {
  it("appends offset copies with new ids", () => {
    const a = { id: "a", type: "new_text", page: 1, x: 0.1, y: 0.1, width: 0.2, height: 0.1, text: "a" };
    const b = { id: "b", type: "image", page: 1, x: 0.5, y: 0.5, width: 0.2, height: 0.2 };
    let n = 0;
    const r = duplicateElements([a, b], ["a", "b"], () => `n${++n}`);
    expect(r.newIds).toEqual(["n1", "n2"]);
    expect(r.elements.slice(0, 2)).toEqual([a, b]);
    expect(r.elements[2]).toMatchObject({ id: "n1", x: 0.13, y: 0.13, text: "a" });
    expect(r.elements[3].x).toBeCloseTo(0.53);
  });
  it("skips unknown ids", () => {
    expect(duplicateElements([], ["zz"], () => "n").newIds).toEqual([]);
  });
});

describe("duplicateSelection", () => {
  const a = { id: "a", type: "image", page: 1, x: 0.1, y: 0.1, width: 0.2, height: 0.2 };
  const b = { id: "b", type: "shape", page: 1, shape: "rectangle", x0: 0.5, y0: 0.5, x1: 0.6, y1: 0.6 };
  const te = { id: "te", type: "text_edit", page: 1, run_index: 0, segments: [] };
  const ids = () => {
    let n = 0;
    return () => `n${++n}`;
  };
  it("copies a single selection and selects the copy", () => {
    const r = duplicateSelection([a, b], { selectedId: "a", multiIds: [] }, ids());
    expect(r.selectedId).toBe("n1");
    expect(r.multiIds).toEqual([]);
    expect(r.elements).toHaveLength(3);
    expect(r.elements[2]).toMatchObject({ id: "n1", type: "image", x: 0.13, y: 0.13 });
  });
  it("copies a group and selects the copies as a group, leaving text edits out", () => {
    const r = duplicateSelection([a, b, te], { selectedId: null, multiIds: ["a", "te", "b"] }, ids());
    expect(r.selectedId).toBeNull();
    expect(r.multiIds).toEqual(["n1", "n2"]);
    expect(r.elements.map((e) => e.id)).toEqual(["a", "b", "te", "n1", "n2"]);
  });
  it("does nothing for a text edit, an unknown id or an empty selection", () => {
    expect(duplicateSelection([te], { selectedId: "te", multiIds: [] }, ids())).toBeNull();
    expect(duplicateSelection([a], { selectedId: "zz", multiIds: [] }, ids())).toBeNull();
    expect(duplicateSelection([a], { selectedId: null, multiIds: [] }, ids())).toBeNull();
  });
});

describe("shiftForPaste", () => {
  it("limits the shift to the room left", () => {
    const el = { x: 0.9, y: 0.5, width: 0.095, height: 0.1 };
    const out = shiftForPaste(el, 0.03);
    expect(out.x).toBeCloseTo(0.905);
    expect(out.y).toBeCloseTo(0.53);
  });
  it("shifts highlights by insets, strokes by points, lines by x0/x1", () => {
    expect(shiftForPaste({ left: 0.1, right: 0.5, top: 0.1, bottom: 0.01 }, 0.03)).toMatchObject({
      left: 0.13, right: 0.47, top: 0.11, bottom: 0,
    });
    expect(shiftForPaste({ points: [{ x: 0.1, y: 0.1 }] }, 0.03).points[0].x).toBeCloseTo(0.13);
    const l = shiftForPaste({ x0: 0.1, y0: 0.1, x1: 0.2, y1: 0.2 }, 0.03);
    expect(l.x1).toBeCloseTo(0.23);
  });
});

describe("isOffPage", () => {
  it("flags text/image running past the bottom", () => {
    expect(isOffPage({ type: "new_text", y: 0.9, height: 0.2 })).toBe(true);
    expect(isOffPage({ type: "image", y: 0.5, height: 0.5 })).toBe(false);
    expect(isOffPage({ type: "rect", y: 0.9, height: 0.5 })).toBe(false);
  });
  it("flags text/image running past the right edge", () => {
    expect(isOffPage({ type: "new_text", x: 0.8, width: 0.3, y: 0.1, height: 0.1 })).toBe(true);
    expect(isOffPage({ type: "image", x: 0.8, width: 0.3, y: 0.1, height: 0.1 })).toBe(true);
    expect(isOffPage({ type: "new_text", x: 0.7, width: 0.3, y: 0.1, height: 0.1 })).toBe(false);
  });
});

// A box near the right edge whose widest glyph (plus padding) is wider than
// the box: the box ends on the page, the glyph does not, and Run refuses it.
const wideGlyphBox = () => ({
  ...place({ x: 0.5, y: 0.3 })[0],
  text: "W",
  size: 72,
  x: 0.97,
  width: 0.03,
});

describe("isOffPage with the page size (the rule Run uses)", () => {
  it("flags a box whose widest glyph runs past the right edge", () => {
    const el = wideGlyphBox();
    expect(isOffPage(el, pageSizes[1])).toBe(true);
    expect(isOffPage({ ...el, x: 0.5 }, pageSizes[1])).toBe(false);
  });
  it("flags exactly when x + max(width, minimum width) > 1", () => {
    const el = wideGlyphBox();
    const minW = minBoxWidthPt(el) / pageSizes[1].w;
    expect(isOffPage({ ...el, x: 1 - minW - 1e-6 }, pageSizes[1])).toBe(false);
    expect(isOffPage({ ...el, x: 1 - minW + 1e-6 }, pageSizes[1])).toBe(true);
  });
});

describe("textBoxResizeWidth", () => {
  const ps = pageSizes[1];
  it("follows the drag between the minimum width and the page edge", () => {
    const el = { ...place({ x: 0.3, y: 0.3 })[0], text: "Hello", x: 0.2 };
    expect(textBoxResizeWidth(el, 0.5, ps)).toBeCloseTo(0.3, 12);
    expect(textBoxResizeWidth(el, 1.4, ps)).toBeCloseTo(0.8, 12);
    expect(textBoxResizeWidth(el, 0.2, ps)).toBeCloseTo(minBoxWidthPt(el) / ps.w, 12);
  });
  it("keeps the minimum width outermost, so a box too wide for the room left stays flagged", () => {
    const el = wideGlyphBox();
    const minW = minBoxWidthPt(el) / ps.w;
    for (const right of [0.9, 1.0, 1.3]) {
      const width = textBoxResizeWidth(el, right, ps);
      expect(width).toBeCloseTo(minW, 12);
      const resized = patchElement([el], el.id, { width }, pageSizes)[0];
      expect(isOffPage(resized, ps)).toBe(true);
    }
  });
});

describe("keepPlaceNotice", () => {
  const notice = "This page couldn't be measured, so text can't be placed on it. Try reopening the file.";
  const idle = { activeMode: "new_text", selectedId: null, multiIds: [], editingTextId: null };
  it("keeps the notice while Add Text is active with nothing selected or being typed into", () => {
    expect(keepPlaceNotice(notice, idle)).toBe(notice);
  });
  it.each([
    ["a selection", { selectedId: "a" }],
    ["a group selection", { multiIds: ["a", "b"] }],
    ["a box being typed into (a placement)", { editingTextId: "t1" }],
    ["another mode", { activeMode: "select" }],
  ])("clears it on %s", (_, change) => {
    expect(keepPlaceNotice(notice, { ...idle, ...change })).toBeNull();
  });
  it("stays null when there is no notice", () => {
    expect(keepPlaceNotice(null, idle)).toBeNull();
  });
});

describe("shouldEndTextEdit (bug 3 path c)", () => {
  const box = { tagName: "TEXTAREA" };
  const panelSelect = { tagName: "SELECT" };
  const outside = { tagName: "BUTTON" };
  const colorInput = { tagName: "INPUT", type: "color" };
  const isInside = (node) => node === box || node === panelSelect;

  it("keeps the session when focus leaves with no related target (native colour dialog)", () => {
    expect(shouldEndTextEdit({ type: "blur", relatedTarget: null }, isInside)).toBe(false);
  });

  it("keeps the session when focus moves inside the box or the panel", () => {
    expect(shouldEndTextEdit({ type: "blur", relatedTarget: box }, isInside)).toBe(false);
    expect(shouldEndTextEdit({ type: "blur", relatedTarget: panelSelect }, isInside)).toBe(false);
  });

  it("keeps the session when focus moves to a native colour input anywhere", () => {
    expect(shouldEndTextEdit({ type: "blur", relatedTarget: colorInput }, isInside)).toBe(false);
    expect(shouldEndTextEdit({ type: "mousedown", target: colorInput }, isInside)).toBe(false);
  });

  it("ends the session when focus moves to a control outside", () => {
    expect(shouldEndTextEdit({ type: "blur", relatedTarget: outside }, isInside)).toBe(true);
  });

  it("ends on a pointer press outside and keeps on one inside", () => {
    expect(shouldEndTextEdit({ type: "mousedown", target: outside }, isInside)).toBe(true);
    expect(shouldEndTextEdit({ type: "mousedown", target: box }, isInside)).toBe(false);
    expect(shouldEndTextEdit({ type: "mousedown", target: panelSelect }, isInside)).toBe(false);
  });
});

describe("shouldPlaceNewText", () => {
  const press = { onEmptyPage: true, sessionOpen: false, endedSessionThisPress: false, clickCount: 1 };

  it("places on a single press on empty page with no session open", () => {
    expect(shouldPlaceNewText(press)).toBe(true);
  });

  it("never places from a press inside a box, its style bar or another element", () => {
    expect(shouldPlaceNewText({ ...press, onEmptyPage: false })).toBe(false);
  });

  it("does not place while a session is open or from the press that ended one", () => {
    expect(shouldPlaceNewText({ ...press, sessionOpen: true })).toBe(false);
    expect(shouldPlaceNewText({ ...press, endedSessionThisPress: true })).toBe(false);
  });

  it("does not place from the later presses of a double or triple click (B1)", () => {
    // Press 1 of a multi-click outside ends the session; presses 2 and 3
    // must not then drop a new box where the style bar used to be.
    expect(shouldPlaceNewText({ ...press, clickCount: 2 })).toBe(false);
    expect(shouldPlaceNewText({ ...press, clickCount: 3 })).toBe(false);
  });
});

describe("isSwallowedTypingKey", () => {
  const key = (k, mods = {}) => ({ key: k, ctrlKey: false, metaKey: false, shiftKey: false, ...mods });

  it("swallows Ctrl/Cmd+D while typing, so the browser's bookmark dialog never opens", () => {
    expect(isSwallowedTypingKey(key("d", { ctrlKey: true }))).toBe(true);
    expect(isSwallowedTypingKey(key("D", { ctrlKey: true, shiftKey: true }))).toBe(true);
    expect(isSwallowedTypingKey(key("d", { metaKey: true }))).toBe(true);
  });

  it("leaves typing and the other shortcuts alone", () => {
    expect(isSwallowedTypingKey(key("d"))).toBe(false);
    expect(isSwallowedTypingKey(key("b", { ctrlKey: true }))).toBe(false);
    expect(isSwallowedTypingKey(key("z", { ctrlKey: true }))).toBe(false);
  });
});

describe("unmeasuredPageNotice", () => {
  it("says so when Add Text is clicked on a page whose size failed to load", () => {
    expect(unmeasuredPageNotice({ pageSizes, page: 2, sizesLoaded: true })).toBe(
      "This page couldn't be measured, so text can't be placed on it. Try reopening the file."
    );
  });
  it("says nothing for a measured page", () => {
    expect(unmeasuredPageNotice({ pageSizes, page: 1, sizesLoaded: true })).toBeNull();
  });
  it("says nothing while the page sizes are still loading", () => {
    expect(unmeasuredPageNotice({ pageSizes: {}, page: 1, sizesLoaded: false })).toBeNull();
  });
});
