import { describe, expect, it } from "vitest";
import {
  clampMove,
  elementBounds,
  polylineNearPoint,
  rectFromPoints,
  rectsIntersect,
  snapCandidates,
  snapEdge,
  snapMove,
  unionBounds,
} from "./editGeometry";

describe("elementBounds", () => {
  it("covers a stroke's points", () => {
    const el = { type: "stroke", points: [{ x: 0.2, y: 0.5 }, { x: 0.4, y: 0.1 }] };
    expect(elementBounds(el)).toEqual({ left: 0.2, top: 0.1, right: 0.4, bottom: 0.5 });
  });
  it("orders a shape's corners", () => {
    const el = { type: "shape", x0: 0.6, y0: 0.7, x1: 0.2, y1: 0.3 };
    expect(elementBounds(el)).toEqual({ left: 0.2, top: 0.3, right: 0.6, bottom: 0.7 });
  });
  it("converts a highlight's insets", () => {
    const el = { type: "highlight", top: 0.1, right: 0.2, bottom: 0.3, left: 0.4 };
    const b = elementBounds(el);
    expect(b.left).toBe(0.4);
    expect(b.top).toBe(0.1);
    expect(b.right).toBeCloseTo(0.8);
    expect(b.bottom).toBeCloseTo(0.7);
  });
  it("uses x/y/width/height for text boxes and images", () => {
    expect(elementBounds({ type: "new_text", x: 0.1, y: 0.2, width: 0.3, height: 0.1 })).toEqual({
      left: 0.1, top: 0.2, right: 0.4, bottom: 0.30000000000000004,
    });
  });
  it("needs a derived box for text_edit", () => {
    const el = { type: "text_edit", page: 1, run_index: 0, segments: [] };
    expect(elementBounds(el)).toBeNull();
    expect(elementBounds(el, { left: 0.1, top: 0.1, width: 0.2, height: 0.05 })).toEqual({
      left: 0.1, top: 0.1, right: 0.30000000000000004, bottom: 0.15000000000000002,
    });
  });
});

describe("rect helpers", () => {
  it("detects overlap and separation", () => {
    const a = { left: 0, top: 0, right: 0.5, bottom: 0.5 };
    expect(rectsIntersect(a, { left: 0.4, top: 0.4, right: 0.9, bottom: 0.9 })).toBe(true);
    expect(rectsIntersect(a, { left: 0.6, top: 0.6, right: 0.9, bottom: 0.9 })).toBe(false);
  });
  it("builds a rect from two corners in any order", () => {
    expect(rectFromPoints({ x: 0.8, y: 0.2 }, { x: 0.3, y: 0.9 })).toEqual({ left: 0.3, top: 0.2, right: 0.8, bottom: 0.9 });
  });
  it("unions rects", () => {
    expect(unionBounds([{ left: 0.1, top: 0.2, right: 0.3, bottom: 0.4 }, { left: 0.5, top: 0.1, right: 0.6, bottom: 0.9 }])).toEqual({
      left: 0.1, top: 0.1, right: 0.6, bottom: 0.9,
    });
    expect(unionBounds([])).toBeNull();
  });
  it("clamps a group move to the page", () => {
    const b = { left: 0.1, top: 0.1, right: 0.6, bottom: 0.7 };
    expect(clampMove(b, -0.5, 0.5)).toEqual({ dx: -0.1, dy: 0.30000000000000004 });
    expect(clampMove(b, 0.5, -0.5)).toEqual({ dx: 0.4, dy: -0.1 });
  });
});

describe("polylineNearPoint", () => {
  const line = [{ x: 0.1, y: 0.5 }, { x: 0.9, y: 0.5 }];
  it("hits within the radius and misses outside it", () => {
    expect(polylineNearPoint(line, { x: 0.5, y: 0.51 }, 10, 1000, 1000)).toBe(true);
    expect(polylineNearPoint(line, { x: 0.5, y: 0.6 }, 10, 1000, 1000)).toBe(false);
  });
  it("measures in pixels, so page shape matters", () => {
    // 0.02 of a 2000px-tall page is 40px, but of a 200px page it is 4px.
    expect(polylineNearPoint(line, { x: 0.5, y: 0.52 }, 10, 1000, 2000)).toBe(false);
    expect(polylineNearPoint(line, { x: 0.5, y: 0.52 }, 10, 1000, 200)).toBe(true);
  });
  it("treats a single-point stroke as a dot", () => {
    expect(polylineNearPoint([{ x: 0.5, y: 0.5 }], { x: 0.5, y: 0.5 }, 5, 100, 100)).toBe(true);
    expect(polylineNearPoint([{ x: 0.5, y: 0.5 }], { x: 0.9, y: 0.9 }, 5, 100, 100)).toBe(false);
  });
});

describe("snapCandidates", () => {
  const a = { id: "a", type: "new_text", page: 1, x: 0.25, y: 0.125, width: 0.5, height: 0.25 };
  const b = { id: "b", type: "shape", page: 1, x0: 0.1, y0: 0.1, x1: 0.2, y1: 0.2 };
  it("lists the page edges and centre, then each other element's edges and centre", () => {
    expect(snapCandidates([a, b], ["b"])).toEqual({
      x: [0, 0.5, 1, 0.25, 0.5, 0.75],
      y: [0, 0.5, 1, 0.125, 0.25, 0.375],
    });
  });
  it("skips elements without bounds unless the caller measures them", () => {
    const te = { id: "t", type: "text_edit", page: 1, run_index: 0, segments: [] };
    expect(snapCandidates([te], [])).toEqual({ x: [0, 0.5, 1], y: [0, 0.5, 1] });
    const measure = (el) => (el.type === "text_edit" ? { left: 0.25, top: 0.5, right: 0.75, bottom: 0.75 } : null);
    expect(snapCandidates([te], [], measure)).toEqual({ x: [0, 0.5, 1, 0.25, 0.5, 0.75], y: [0, 0.5, 1, 0.5, 0.625, 0.75] });
  });
});

// The four snapMove cases below are mirrored by the desktop's snap_move tests.
describe("snapMove", () => {
  const page = { x: [0, 0.5, 1], y: [0, 0.5, 1] };
  it("snaps a left edge 0.004 from the page edge", () => {
    const box = { left: 0.004, top: 0.2, right: 0.104, bottom: 0.3 };
    expect(snapMove(box, page, 0.005, 0.005)).toEqual({ dx: -0.004, dy: 0, guides: [{ axis: "x", pos: 0 }] });
  });
  it("snaps a centre near the page centre line", () => {
    const box = { left: 0.398, top: 0.2, right: 0.598, bottom: 0.3 };
    const r = snapMove(box, page, 0.005, 0.005);
    expect(r.dx).toBeCloseTo(0.002, 9);
    expect(r.dy).toBe(0);
    expect(r.guides).toEqual([{ axis: "x", pos: 0.5 }]);
  });
  it("does nothing when no candidate is within tolerance", () => {
    const box = { left: 0.1, top: 0.1, right: 0.3, bottom: 0.2 };
    expect(snapMove(box, page, 0.005, 0.005)).toEqual({ dx: 0, dy: 0, guides: [] });
  });
  it("picks the nearest of two candidates within tolerance", () => {
    const box = { left: 0.2, top: 0.7, right: 0.3, bottom: 0.8 };
    const r = snapMove(box, { x: [0.197, 0.201], y: [] }, 0.005, 0.005);
    expect(r.dx).toBeCloseTo(0.001, 9);
    expect(r.dy).toBe(0);
    expect(r.guides).toEqual([{ axis: "x", pos: 0.201 }]);
  });
  it("breaks a tie towards the lower candidate and snaps each axis on its own tolerance", () => {
    const box = { left: 0.25, top: 0.25, right: 0.375, bottom: 0.375 };
    const r = snapMove(box, { x: [0.25 - 0.0625 / 16, 0.25 + 0.0625 / 16], y: [0.37] }, 0.005, 0.001);
    expect(r.dx).toBe(-0.0625 / 16);
    expect(r.dy).toBe(0);
    expect(r.guides).toEqual([{ axis: "x", pos: 0.25 - 0.0625 / 16 }]);
  });
});

describe("snapEdge", () => {
  it("moves a value onto the nearest candidate within tolerance", () => {
    expect(snapEdge(0.498, [0, 0.5, 1], 0.005)).toEqual({ value: 0.5, guide: { pos: 0.5 } });
  });
  it("leaves a value alone when nothing is close", () => {
    expect(snapEdge(0.4, [0, 0.5, 1], 0.005)).toEqual({ value: 0.4, guide: null });
  });
  it("breaks a tie towards the lower candidate", () => {
    expect(snapEdge(0.5, [0.5 + 1 / 512, 0.5 - 1 / 512], 0.005)).toEqual({ value: 0.5 - 1 / 512, guide: { pos: 0.5 - 1 / 512 } });
  });
});
