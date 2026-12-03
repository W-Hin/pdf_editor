// Pure logic behind the Edit PDF properties panel. No React, no DOM.
import { isPastRightEdge } from "./editElementsState";
import { describeChars, unsupportedChars } from "./textLayout";

export const MARKUP_COLORS = ["#1f2937", "#e03131", "#f08c00", "#2f9e44", "#1971c2", "#9c36b5", "#ffffff"];
export const FAMILY_OPTIONS = ["helvetica", "times", "courier"];
export const BORDER_WIDTHS = [0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4];

// What the panel shows. The box being edited wins over the selection: a
// freshly placed box is being edited even if a stage click deselected it.
// Returns { mode: "new_text" | "element" | "defaults" | "hint", element }.
export function propertiesPanelTarget({ elements, editingTextId, selectedId, activeMode }) {
  const find = (id) => (id ? elements.find((e) => e.id === id) : undefined);
  const editing = find(editingTextId);
  if (editing?.type === "new_text") return { mode: "new_text", element: editing };
  const selected = find(selectedId);
  if (selected) return { mode: selected.type === "new_text" ? "new_text" : "element", element: selected };
  if (activeMode === "new_text") return { mode: "defaults", element: null };
  return { mode: "hint", element: null };
}

// A typed font size, or null unless it is a finite number above 0.
export function parseSizeInput(text) {
  const trimmed = String(text).trim();
  if (!trimmed) return null;
  const size = Number(trimmed);
  return Number.isFinite(size) && size > 0 ? size : null;
}

// The patch the size field applies on Enter/blur, or null (field reverts).
export function sizeFieldPatch(text, currentSize) {
  const size = parseSizeInput(text);
  return size === null || size === currentSize ? null : { size };
}

// What to do about a box that runs off the page; Run's messages (and the
// desktop panel's, via app/core/text_layout.py) give the same advice.
export const OFF_RIGHT_WARNING = "This box runs off the page — move it left or make the text smaller.";
export const OFF_BOTTOM_WARNING = "This box runs off the page — move it up or make it wider.";

// `pageSize` ({ w, h } in points) lets the right edge use Run's own rule.
export function textBoxWarning(el, pageSize) {
  const parts = [];
  if (isPastRightEdge(el, pageSize)) parts.push(OFF_RIGHT_WARNING);
  else if (el.y + el.height > 1 + 1e-9) parts.push(OFF_BOTTOM_WARNING);
  const bad = unsupportedChars(el.text ?? "", el.family, el.bold, el.italic);
  if (bad.length) parts.push(`These characters can't be printed: ${describeChars(bad)}`);
  return parts.length ? parts.join(" ") : null;
}

// Whether applying `patch` would leave `el` unchanged (so no undo step).
export function isNoopPatch(el, patch) {
  return Object.keys(patch).every((k) => el[k] === patch[k]);
}
