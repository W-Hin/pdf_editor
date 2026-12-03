// Pure state transitions for Edit PDF elements. No React, no DOM.
import { LINE_SPACINGS, derivedHeightFraction, minBoxWidthPt, runsPastRightEdge } from "./textLayout";

export const NEW_TEXT_DEFAULT_WIDTH = 0.25;

export const NEW_TEXT_DEFAULTS = {
  family: "helvetica",
  bold: false,
  italic: false,
  underline: false,
  size: 14,
  color: "#1f2937",
  align: "left",
  line_spacing: 1.0,
  border_color: null,
  border_width: 1.0,
  background_color: null,
};

export const PASTE_OFFSET = 0.03;

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

// Paste TRANSLATES the element by `offset`. Every type therefore shifts all of
// its coordinates on an axis by the SAME amount, shrunk to whatever room is
// actually left on the page. Clamping each coordinate independently against a
// fixed bound distorts the element near an edge instead of moving it — and for
// a highlight (whose "right"/"bottom" are insets from the FAR edges) shifting
// only "left"/"top" shrinks the box, which for a near-minimum highlight goes
// negative and fails the Run.
export function shiftForPaste(el, offset = PASTE_OFFSET) {
  const shift = (remaining) => Math.max(0, Math.min(offset, remaining));
  const base = { ...el };
  if ("x0" in base) {
    const dx = shift(1 - Math.max(base.x0, base.x1));
    const dy = shift(1 - Math.max(base.y0, base.y1));
    base.x0 += dx;
    base.x1 += dx;
    base.y0 += dy;
    base.y1 += dy;
  } else if ("left" in base) {
    // "right"/"bottom" are exactly the space remaining on those edges.
    const dx = shift(base.right);
    const dy = shift(base.bottom);
    base.left += dx;
    base.right -= dx;
    base.top += dy;
    base.bottom -= dy;
  } else if ("x" in base) {
    const dx = shift(1 - (base.x + base.width));
    const dy = shift(1 - (base.y + base.height));
    base.x += dx;
    base.y += dy;
  } else if ("points" in base) {
    const dx = shift(1 - Math.max(...base.points.map((p) => p.x)));
    const dy = shift(1 - Math.max(...base.points.map((p) => p.y)));
    base.points = base.points.map((p) => ({ x: p.x + dx, y: p.y + dy }));
  }
  return base;
}

export function placeNewText(elements, { id, page, point, style }, pageSizes) {
  const size = pageSizes?.[page];
  if (!size) return elements;
  const el = {
    id,
    type: "new_text",
    page,
    ...NEW_TEXT_DEFAULTS,
    ...style,
    text: "",
    width: NEW_TEXT_DEFAULT_WIDTH,
    x: 0,
    y: 0,
    height: 0,
  };
  el.height = derivedHeightFraction(el, size);
  el.x = clamp(point.x - el.width / 2, 0, Math.max(0, 1 - el.width));
  el.y = clamp(point.y - el.height / 2, 0, Math.max(0, 1 - el.height));
  return [...elements, el];
}

export const UNMEASURED_PAGE_MESSAGE =
  "This page couldn't be measured, so text can't be placed on it. Try reopening the file.";

// What an Add Text press on `page` says when no box can be placed because
// the page's size is unknown: the message once the sizes have loaded (the
// page's failed), nothing while they are still loading or for a measured page.
export function unmeasuredPageNotice({ pageSizes, page, sizesLoaded }) {
  if (pageSizes?.[page] || !sizesLoaded) return null;
  return UNMEASURED_PAGE_MESSAGE;
}

// The notice still worth showing after the editor's state changed: kept only
// while Add Text is active with nothing selected and no box being typed into.
// A selection, a placement (which opens a box for typing) or another mode
// clears it.
export function keepPlaceNotice(notice, { activeMode, selectedId, multiIds, editingTextId }) {
  if (!notice) return null;
  if (activeMode !== "new_text" || selectedId || multiIds?.length || editingTextId) return null;
  return notice;
}

// The added-text fields whose change can make the widest character wider.
const WIDENING_KEYS = ["text", "size", "family", "bold", "italic"];

// A change to the text or its font (size, family, bold, italic) widens a box
// left narrower than its widest character plus padding (minBoxWidthPt, the
// floor resizing keeps), so one glyph never draws past the box's right edge.
export function patchElement(elements, id, patch, pageSizes) {
  return elements.map((el) => {
    if (el.id !== id) return el;
    if (el.type !== "new_text") return { ...el, ...patch };
    const clean = { ...patch };
    if ("size" in clean) {
      const s = clean.size;
      if (typeof s !== "number" || !Number.isFinite(s) || s <= 0) delete clean.size;
    }
    if ("line_spacing" in clean && !LINE_SPACINGS.includes(clean.line_spacing)) {
      delete clean.line_spacing;
    }
    const next = { ...el, ...clean };
    const pageSize = pageSizes?.[next.page];
    if (pageSize) {
      if (WIDENING_KEYS.some((k) => k in clean)) {
        next.width = Math.max(next.width, minBoxWidthPt(next) / pageSize.w);
      }
      next.height = derivedHeightFraction(next, pageSize);
    }
    return next;
  });
}

function deepEqual(a, b) {
  if (a === b) return true;
  if (typeof a !== "object" || typeof b !== "object" || !a || !b) return false;
  const ka = Object.keys(a);
  if (ka.length !== Object.keys(b).length) return false;
  return ka.every((k) => k in b && deepEqual(a[k], b[k]));
}

export function finishTextEdit(elements, id, snapshot) {
  const el = elements.find((e) => e.id === id);
  if (!el) return { elements, undoSnapshot: null };
  const before = snapshot.find((e) => e.id === id);
  if (!(el.text ?? "").trim()) {
    return { elements: elements.filter((e) => e.id !== id), undoSnapshot: before ? snapshot : null };
  }
  // Bring to front / send to back during the session only moves the box.
  const sameOrder = snapshot.indexOf(before) === elements.indexOf(el);
  if (before && deepEqual(before, el) && sameOrder) return { elements, undoSnapshot: null };
  return { elements, undoSnapshot: snapshot };
}

export function duplicateElements(elements, ids, makeId) {
  const copies = [];
  const newIds = [];
  for (const id of ids) {
    const el = elements.find((e) => e.id === id);
    if (!el) continue;
    const newId = makeId();
    copies.push({ ...shiftForPaste(el), id: newId });
    newIds.push(newId);
  }
  return { elements: [...elements, ...copies], newIds };
}

// Duplicate (Ctrl+D, panel button) of the current selection: the group
// `multiIds` when there is one, else `selectedId`. Text edits are left out, as
// copy/paste leaves them out. Returns the new list and the selection to show
// (the copies, as a group for a group), or null when there is nothing to copy.
export function duplicateSelection(elements, { selectedId, multiIds }, makeId) {
  const group = multiIds.length > 0;
  const ids = (group ? multiIds : selectedId ? [selectedId] : []).filter((id) =>
    elements.some((el) => el.id === id && el.type !== "text_edit")
  );
  if (ids.length === 0) return null;
  const { elements: next, newIds } = duplicateElements(elements, ids, makeId);
  return { elements: next, selectedId: group ? null : newIds[0], multiIds: group ? newIds : [] };
}

// Whether added text or an image runs past the page's right edge. Added text
// uses Run's own rule (runsPastRightEdge: the box or its widest glyph plus
// padding) when the page size is known; otherwise only the box is checked.
export function isPastRightEdge(el, pageSize) {
  if (el.type === "new_text" && pageSize?.w) return runsPastRightEdge(el, pageSize);
  return el.x + el.width > 1 + 1e-9;
}

// Whether added text or an image runs off the page: past its bottom or its
// right edge (see isPastRightEdge).
export function isOffPage(el, pageSize) {
  if (el.type !== "new_text" && el.type !== "image") return false;
  return el.y + el.height > 1 + 1e-9 || isPastRightEdge(el, pageSize);
}

// The width an added-text box's width handle gives it when dragged so its
// right edge is at `right`: the drag, capped at the page edge, but never
// below the minimum width (the floor is outermost). A box with too little
// room left therefore keeps its minimum width and stays flagged, instead of
// being capped below it, unflagged, while Run still refuses it.
export function textBoxResizeWidth(el, right, pageSize) {
  const minWidth = pageSize?.w ? minBoxWidthPt(el) / pageSize.w : 0.05;
  return Math.max(minWidth, Math.min(right - el.x, 1 - el.x));
}

// Whether an Add Text edit session ends. `event` is either
// { type: "blur", relatedTarget } (focus leaving the editor) or
// { type: "mousedown", target } (a pointer press anywhere on the document).
// `isInside(node)` says whether a node belongs to the editing box or the
// properties panel. A blur with no related target is what a native colour
// dialog (or switching windows) causes, so it keeps the session; so does
// any native colour input, which can open that dialog.
export function shouldEndTextEdit(event, isInside) {
  const node = event.type === "blur" ? event.relatedTarget : event.target;
  if (!node) return false;
  if (node.tagName === "INPUT" && String(node.type).toLowerCase() === "color") return false;
  return !isInside(node);
}

// Whether a press on the Add Text stage places a new box. Only a single
// press (clickCount = the mousedown's `detail`) straight on empty page does:
// never one inside a box, its style bar or another element, never while a
// session is open or from the press that just ended one, and never the
// second/third press of a multi-click (whose first press ended a session).
export function shouldPlaceNewText({ onEmptyPage, sessionOpen, endedSessionThisPress, clickCount }) {
  return onEmptyPage && !sessionOpen && !endedSessionThisPress && clickCount <= 1;
}

// Whether a key pressed while typing in an added-text box must do nothing
// but be swallowed: Ctrl/Cmd+D, which would otherwise open the browser's
// bookmark dialog. Duplicate is off while typing, as on the desktop.
export function isSwallowedTypingKey(event) {
  return (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "d";
}
