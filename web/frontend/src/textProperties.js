// Pure logic behind the Edit PDF properties panel. No React, no DOM.
import { isOffPage } from "./editElementsState";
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

export function textBoxWarning(el) {
  const parts = [];
  if (isOffPage(el)) parts.push("This box runs off the bottom of the page.");
  const bad = unsupportedChars(el.text ?? "", el.family, el.bold, el.italic);
  if (bad.length) parts.push(`These characters can't be printed: ${describeChars(bad)}`);
  return parts.length ? parts.join(" ") : null;
}

// Whether applying `patch` would leave `el` unchanged (so no undo step).
export function isNoopPatch(el, patch) {
  return Object.keys(patch).every((k) => el[k] === patch[k]);
}
