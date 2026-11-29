// Pure geometry helpers for the Edit PDF canvas. Everything is in page
// fractions (0-1) unless a function says it takes pixels.

// Bounding box { left, top, right, bottom } of any element, in page fractions.
// A text_edit element stores no size of its own, so callers pass the box they
// derived from its run as `textEditBox` ({ left, top, width, height }); without
// one a text_edit has no bounds (null).
export function elementBounds(el, textEditBox) {
  if (el.type === "text_edit") {
    if (!textEditBox) return null;
    return {
      left: textEditBox.left,
      top: textEditBox.top,
      right: textEditBox.left + textEditBox.width,
      bottom: textEditBox.top + textEditBox.height,
    };
  }
  if ("points" in el) {
    const xs = el.points.map((p) => p.x);
    const ys = el.points.map((p) => p.y);
    return { left: Math.min(...xs), top: Math.min(...ys), right: Math.max(...xs), bottom: Math.max(...ys) };
  }
  if ("x0" in el) {
    return {
      left: Math.min(el.x0, el.x1),
      top: Math.min(el.y0, el.y1),
      right: Math.max(el.x0, el.x1),
      bottom: Math.max(el.y0, el.y1),
    };
  }
  if ("left" in el) {
    return { left: el.left, top: el.top, right: 1 - el.right, bottom: 1 - el.bottom };
  }
  return { left: el.x, top: el.y, right: el.x + el.width, bottom: el.y + el.height };
}

export function rectsIntersect(a, b) {
  return a.left <= b.right && a.right >= b.left && a.top <= b.bottom && a.bottom >= b.top;
}

export function rectFromPoints(a, b) {
  return {
    left: Math.min(a.x, b.x),
    top: Math.min(a.y, b.y),
    right: Math.max(a.x, b.x),
    bottom: Math.max(a.y, b.y),
  };
}

export function unionBounds(list) {
  if (list.length === 0) return null;
  return {
    left: Math.min(...list.map((r) => r.left)),
    top: Math.min(...list.map((r) => r.top)),
    right: Math.max(...list.map((r) => r.right)),
    bottom: Math.max(...list.map((r) => r.bottom)),
  };
}

// Limit a move of (dx, dy) so `bounds` stays on the page.
export function clampMove(bounds, dx, dy) {
  return {
    dx: Math.min(Math.max(dx, -bounds.left), 1 - bounds.right),
    dy: Math.min(Math.max(dy, -bounds.top), 1 - bounds.bottom),
  };
}

function distanceToSegment(p, a, b) {
  const abx = b.x - a.x;
  const aby = b.y - a.y;
  const lengthSquared = abx * abx + aby * aby;
  let t = lengthSquared === 0 ? 0 : ((p.x - a.x) * abx + (p.y - a.y) * aby) / lengthSquared;
  t = Math.min(Math.max(t, 0), 1);
  return Math.hypot(p.x - (a.x + t * abx), p.y - (a.y + t * aby));
}

// True when `point` (page fractions) is within `radiusPx` of the polyline.
// Distances are measured in pixels (fractions scaled by the page's on-screen
// size) so the eraser feels the same on a wide and a tall page.
export function polylineNearPoint(points, point, radiusPx, pageWidthPx, pageHeightPx) {
  const scale = (p) => ({ x: p.x * pageWidthPx, y: p.y * pageHeightPx });
  const target = scale(point);
  const scaled = points.map(scale);
  if (scaled.length === 1) return Math.hypot(target.x - scaled[0].x, target.y - scaled[0].y) <= radiusPx;
  for (let i = 0; i < scaled.length - 1; i += 1) {
    if (distanceToSegment(target, scaled[i], scaled[i + 1]) <= radiusPx) return true;
  }
  return false;
}

// --- Snapping ----------------------------------------------------------------
// While a box is dragged with the mouse, its edges and centre lines snap to the
// page's edges and centre lines and to the other elements' edges and centres on
// the same page. Callers pass tolerances in page fractions per axis (a fixed
// number of screen pixels divided by the rendered page size along that axis).

// Snap lines for a drag: page 0, 0.5 and 1 on both axes, then each element's
// left/centre/right and top/middle/bottom, skipping `excludeIds` (the elements
// being dragged). `boundsOf` measures an element; a text_edit needs one that
// derives its box from its run, and an element it can't measure is skipped.
export function snapCandidates(pageElements, excludeIds, boundsOf = elementBounds) {
  const x = [0, 0.5, 1];
  const y = [0, 0.5, 1];
  for (const el of pageElements) {
    if (excludeIds.includes(el.id)) continue;
    const b = boundsOf(el);
    if (!b) continue;
    x.push(b.left, (b.left + b.right) / 2, b.right);
    y.push(b.top, (b.top + b.bottom) / 2, b.bottom);
  }
  return { x, y };
}

// The candidate nearest to any of `edges` within `tol` (inclusive), as
// { pos, delta: pos - edge }, or null. Ties go to the lower candidate, then to
// the earlier edge.
function nearestSnap(edges, candidates, tol) {
  let best = null;
  for (const edge of edges) {
    for (const pos of candidates) {
      const distance = Math.abs(pos - edge);
      if (distance > tol) continue;
      if (!best || distance < best.distance || (distance === best.distance && pos < best.pos)) {
        best = { distance, pos, delta: pos - edge };
      }
    }
  }
  return best;
}

// The extra move that snaps `box` (left/top/right/bottom), per axis: the
// smallest |candidate - edge| over the box's three edges on that axis. Returns
// { dx, dy, guides: [{ axis: "x" | "y", pos }] }, one guide per snapped axis.
export function snapMove(box, candidates, tolX, tolY) {
  const sx = nearestSnap([box.left, (box.left + box.right) / 2, box.right], candidates.x, tolX);
  const sy = nearestSnap([box.top, (box.top + box.bottom) / 2, box.bottom], candidates.y, tolY);
  const guides = [];
  if (sx) guides.push({ axis: "x", pos: sx.pos });
  if (sy) guides.push({ axis: "y", pos: sy.pos });
  return { dx: sx ? sx.delta : 0, dy: sy ? sy.delta : 0, guides };
}

// Snaps one moving edge (a resize) to the nearest candidate within `tol`.
export function snapEdge(value, candidates, tol) {
  const s = nearestSnap([value], candidates, tol);
  return s ? { value: s.pos, guide: { pos: s.pos } } : { value, guide: null };
}
