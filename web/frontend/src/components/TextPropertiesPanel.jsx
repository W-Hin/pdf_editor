import { useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  ArrowLineDown,
  ArrowLineUp,
  Copy,
  TextAUnderline,
  TextAlignCenter,
  TextAlignLeft,
  TextAlignRight,
  TextB,
  TextItalic,
  Trash,
  Warning,
} from "@phosphor-icons/react";
import { LINE_SPACINGS } from "../textLayout";
import { BORDER_WIDTHS, FAMILY_OPTIONS, MARKUP_COLORS, sizeFieldPatch } from "../textProperties";
import { TEXT_EDIT_KEEP_ATTR } from "./NewTextBox";

const FAMILY_LABELS = { helvetica: "Helvetica", times: "Times", courier: "Courier" };
const spacingLabel = (n) => (Number.isInteger(n) ? n.toFixed(1) : String(n));

function toggleClass(active) {
  return active ? "text-props__toggle text-props__toggle--active" : "text-props__toggle";
}

// A native colour picker that applies a colour on `change` (the pick being
// committed, e.g. the dialog closing), not on every `input` while the user
// moves around inside the dialog, so one pick on a selected box is one undo
// step. React's onChange fires on `input` for this element, so the commit
// listens for the native event; `input` only moves the picker's own swatch.
function ColorPicker({ value, onPick, label }) {
  const inputRef = useRef(null);
  const [draft, setDraft] = useState(value);
  const onPickRef = useRef(onPick);
  onPickRef.current = onPick;

  useLayoutEffect(() => {
    setDraft(value);
  }, [value]);

  useEffect(() => {
    const input = inputRef.current;
    const handleChange = () => onPickRef.current(input.value);
    input.addEventListener("change", handleChange);
    return () => input.removeEventListener("change", handleChange);
  }, []);

  return (
    <input
      ref={inputRef}
      type="color"
      className="edit-pdf-canvas__color-picker-input"
      value={draft}
      onChange={(e) => setDraft(e.target.value)}
      aria-label={label}
    />
  );
}

// Preset swatches, an optional "None", and a native picker for anything else.
function ColorRow({ label, value, onPick, allowNone, pickerFallback }) {
  return (
    <div className="text-props__colors" role="group" aria-label={label}>
      {allowNone && (
        <button
          type="button"
          className={value == null ? "text-props__none text-props__none--active" : "text-props__none"}
          aria-label={`${label}: none`}
          aria-pressed={value == null}
          onClick={() => onPick(null)}
        >
          None
        </button>
      )}
      {MARKUP_COLORS.map((c) => (
        <button
          key={c}
          type="button"
          className={c === value ? "edit-pdf-canvas__color-swatch edit-pdf-canvas__color-swatch--active" : "edit-pdf-canvas__color-swatch"}
          style={{ background: c }}
          aria-label={`${label} ${c}`}
          aria-pressed={c === value}
          onClick={() => onPick(c)}
        />
      ))}
      <ColorPicker value={value ?? pickerFallback} onPick={onPick} label={`${label}: custom colour`} />
    </div>
  );
}

function Actions({ onAction, canDuplicate }) {
  return (
    <div className="text-props__section text-props__actions">
      <button type="button" className="text-props__action" disabled={!canDuplicate} title="Duplicate (Ctrl+D)" onClick={() => onAction("duplicate")}>
        <Copy size={14} /> Duplicate
      </button>
      <button type="button" className="text-props__action" onClick={() => onAction("delete")}>
        <Trash size={14} /> Delete
      </button>
      <button type="button" className="text-props__action" onClick={() => onAction("front")}>
        <ArrowLineUp size={14} /> Bring to front
      </button>
      <button type="button" className="text-props__action" onClick={() => onAction("back")}>
        <ArrowLineDown size={14} /> Send to back
      </button>
    </div>
  );
}

function StyleControls({ style, onChange }) {
  const [sizeText, setSizeText] = useState(String(style.size));
  // While the size field has focus: the commit function and size it was
  // focused with. A press elsewhere may select another box before the blur
  // fires; the typed size still belongs to the box it was typed for.
  const sizeEditRef = useRef(null);

  // Before paint, so an applied size never flashes the old value.
  useLayoutEffect(() => {
    if (!sizeEditRef.current) setSizeText(String(style.size));
  }, [style.size]);

  function commitSize() {
    const edit = sizeEditRef.current;
    sizeEditRef.current = null;
    if (!edit) return;
    const patch = sizeFieldPatch(sizeText, edit.size);
    if (patch) edit.commit(patch);
    // The shown box's size; an applied size arrives through the effect above.
    setSizeText(String(style.size));
  }

  const hasBorder = style.border_color != null;

  return (
    <>
      <div className="text-props__section">
        <div className="text-props__row">
          <select
            className="text-props__family"
            aria-label="Font"
            value={style.family}
            onChange={(e) => onChange({ family: e.target.value })}
          >
            {FAMILY_OPTIONS.map((f) => (
              <option key={f} value={f}>
                {FAMILY_LABELS[f]}
              </option>
            ))}
          </select>
          <input
            type="text"
            inputMode="decimal"
            className="text-props__size"
            aria-label="Font size"
            value={sizeText}
            onFocus={() => {
              sizeEditRef.current = { commit: onChange, size: style.size };
            }}
            onChange={(e) => setSizeText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                e.currentTarget.blur();
              }
            }}
            onBlur={commitSize}
          />
          <span className="text-props__unit">pt</span>
        </div>
        <div className="text-props__row">
          <button type="button" className={toggleClass(style.bold)} aria-label="Bold" aria-pressed={style.bold} title="Bold (Ctrl+B)" onClick={() => onChange({ bold: !style.bold })}>
            <TextB size={14} weight="bold" />
          </button>
          <button type="button" className={toggleClass(style.italic)} aria-label="Italic" aria-pressed={style.italic} title="Italic (Ctrl+I)" onClick={() => onChange({ italic: !style.italic })}>
            <TextItalic size={14} weight="bold" />
          </button>
          <button type="button" className={toggleClass(style.underline)} aria-label="Underline" aria-pressed={style.underline} title="Underline (Ctrl+U)" onClick={() => onChange({ underline: !style.underline })}>
            <TextAUnderline size={14} weight="bold" />
          </button>
          <span className="text-props__gap" />
          {[
            ["left", "Align left", TextAlignLeft],
            ["center", "Align center", TextAlignCenter],
            ["right", "Align right", TextAlignRight],
          ].map(([align, label, Icon]) => (
            <button key={align} type="button" className={toggleClass(style.align === align)} aria-label={label} aria-pressed={style.align === align} onClick={() => onChange({ align })}>
              <Icon size={14} weight="bold" />
            </button>
          ))}
        </div>
      </div>

      <div className="text-props__section">
        <span className="text-props__label">Colour</span>
        <ColorRow label="Text colour" value={style.color} onPick={(color) => onChange({ color })} pickerFallback="#000000" />
      </div>

      <div className="text-props__section">
        <label className="text-props__label" htmlFor="text-props-line-spacing">
          Line spacing
        </label>
        <select
          id="text-props-line-spacing"
          value={String(style.line_spacing ?? 1)}
          onChange={(e) => onChange({ line_spacing: Number(e.target.value) })}
        >
          {LINE_SPACINGS.map((n) => (
            <option key={n} value={String(n)}>
              {spacingLabel(n)}
            </option>
          ))}
        </select>
      </div>

      <div className="text-props__section">
        <span className="text-props__label">Border</span>
        <ColorRow label="Border colour" value={style.border_color} onPick={(border_color) => onChange({ border_color })} allowNone pickerFallback="#000000" />
        <div className="text-props__row">
          <label className="text-props__sublabel" htmlFor="text-props-border-width">
            Width
          </label>
          <select
            id="text-props-border-width"
            value={String(style.border_width ?? 1)}
            disabled={!hasBorder}
            onChange={(e) => onChange({ border_width: Number(e.target.value) })}
          >
            {BORDER_WIDTHS.map((w) => (
              <option key={w} value={String(w)}>
                {w} pt
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="text-props__section">
        <span className="text-props__label">Background</span>
        <ColorRow label="Background colour" value={style.background_color} onPick={(background_color) => onChange({ background_color })} allowNone pickerFallback="#ffffff" />
      </div>
    </>
  );
}

const TITLES = {
  new_text: "Text box",
  defaults: "New text box",
  element: "Selected item",
  hint: "Properties",
};

// The Edit PDF properties side panel. Presentational: the canvas decides the
// mode and what a change or action does. Carries the text-edit keep
// attribute so using it never ends an Add Text session, and buttons don't
// take focus, so the caret stays in the box being typed into. `notice` says
// why the last Add Text press placed nothing, in any mode.
export default function TextPropertiesPanel({ mode, style, warning, notice, canDuplicate, onChange, onAction }) {
  return (
    <aside
      className="text-props"
      aria-label="Properties"
      {...{ [TEXT_EDIT_KEEP_ATTR]: "" }}
      onMouseDown={(e) => {
        if (e.target.closest("button")) e.preventDefault();
      }}
    >
      <h3 className="text-props__title">{TITLES[mode]}</h3>
      {notice && (
        <p className="text-props__warning" role="status">
          <Warning size={14} weight="bold" />
          <span>{notice}</span>
        </p>
      )}
      {mode === "defaults" && <p className="text-props__hint">Click the page to place a box with this style.</p>}
      {mode === "hint" && (
        <p className="text-props__hint">Select an item to change it here, or use Add Text to place a new text box.</p>
      )}
      {(mode === "new_text" || mode === "defaults") && style && <StyleControls style={style} onChange={onChange} />}
      {mode === "new_text" && warning && (
        <p className="text-props__warning" role="status">
          <Warning size={14} weight="bold" />
          <span>{warning}</span>
        </p>
      )}
      {(mode === "new_text" || mode === "element") && <Actions onAction={onAction} canDuplicate={canDuplicate} />}
    </aside>
  );
}
