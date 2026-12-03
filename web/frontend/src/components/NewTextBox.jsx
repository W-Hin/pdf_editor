import { useEffect, useRef } from "react";
import { X } from "@phosphor-icons/react";
import { isSwallowedTypingKey, shouldEndTextEdit } from "../editElementsState";
import { PADDING_PT, layoutText } from "../textLayout";

// Marks everything that belongs to the open Add Text edit session: the box
// being edited and the properties panel. Pressing or
// focusing anything carrying it keeps the session open.
export const TEXT_EDIT_KEEP_ATTR = "data-text-edit-keep";

export function isInsideTextEditKeep(node) {
  return Boolean(node?.closest?.(`[${TEXT_EDIT_KEEP_ATTR}]`));
}

// Metric-compatible stand-ins for the base-14 fonts the export embeds.
const FONT_STACKS = {
  helvetica: "Arial, Helvetica, sans-serif",
  times: '"Times New Roman", Times, serif',
  courier: '"Courier New", Courier, monospace',
};

const LINE_HEIGHT_FACTOR = 1.2;

// One added-text box. The preview is an SVG whose viewBox is the box in PDF
// points, drawn from layoutText — the same lines, baselines and underline the
// export draws — so it scales exactly with the page. While editing, a
// textarea with the same scaled font sits over it; the box height follows
// the layout on every keystroke.
export default function NewTextBox({
  el,
  pageSize,
  pxPerPt,
  selected,
  editing,
  offPage,
  onText,
  onPatch,
  onFinish,
  onMouseDown,
  onResizeMouseDown,
  onDoubleClick,
  onRemove,
}) {
  const textareaRef = useRef(null);

  useEffect(() => {
    const area = textareaRef.current;
    if (!editing || !area) return;
    area.focus();
    const end = area.value.length;
    area.setSelectionRange(end, end);
  }, [editing]);

  if (!pageSize) return null;

  const lineSpacing = el.line_spacing ?? 1.0;
  const widthPt = el.width * pageSize.w;
  const layout = layoutText({
    text: el.text,
    family: el.family,
    bold: el.bold,
    italic: el.italic,
    size: el.size,
    line_spacing: lineSpacing,
    box_width_pt: widthPt,
    align: el.align ?? "left",
  });
  const fontFamily = FONT_STACKS[el.family] ?? FONT_STACKS.helvetica;
  const fontWeight = el.bold ? "bold" : "normal";
  const fontStyle = el.italic ? "italic" : "normal";

  function handleBlur(e) {
    if (shouldEndTextEdit({ type: "blur", relatedTarget: e.relatedTarget }, isInsideTextEditKeep)) onFinish();
  }

  function handleKeyDown(e) {
    if (e.key === "Escape") {
      e.preventDefault();
      onFinish();
      return;
    }
    if (isSwallowedTypingKey(e)) {
      e.preventDefault();
      return;
    }
    if (e.target !== textareaRef.current || !(e.ctrlKey || e.metaKey)) return;
    const key = e.key.toLowerCase();
    const toggle = { b: "bold", i: "italic", u: "underline" }[key];
    if (toggle) {
      e.preventDefault();
      onPatch({ [toggle]: !el[toggle] });
    }
  }

  const className = [
    "edit-pdf-canvas__new-text-el",
    selected && "edit-pdf-canvas__new-text-el--selected",
    editing && "edit-pdf-canvas__new-text-el--editing",
    offPage && "edit-pdf-canvas__new-text-el--off-page",
  ]
    .filter(Boolean)
    .join(" ");

  // CSS centres each line in its line box, so with line spacing above 1 the
  // first line would sit half the extra leading too low. Shift the textarea
  // up by that much (and make it that much taller) so its lines track the
  // layout's baselines.
  const lineHeightPx = el.size * LINE_HEIGHT_FACTOR * lineSpacing * pxPerPt;
  const extraLeadingPx = el.size * LINE_HEIGHT_FACTOR * (lineSpacing - 1) * pxPerPt;

  return (
    <div
      className={className}
      {...(editing ? { [TEXT_EDIT_KEEP_ATTR]: "" } : {})}
      style={{ left: `${el.x * 100}%`, top: `${el.y * 100}%`, width: `${el.width * 100}%`, height: `${el.height * 100}%` }}
      onMouseDown={editing ? (e) => e.stopPropagation() : onMouseDown}
      // Selection happens on mousedown (it starts a drag); the click that
      // follows must not reach the stage, which would deselect.
      onClick={(e) => e.stopPropagation()}
      onDoubleClick={editing ? undefined : onDoubleClick}
      onBlur={editing ? handleBlur : undefined}
      onKeyDown={editing ? handleKeyDown : undefined}
    >
      <svg
        className="edit-pdf-canvas__new-text-svg"
        viewBox={`0 0 ${widthPt} ${layout.height}`}
        overflow="visible"
        aria-hidden="true"
        style={{ visibility: editing ? "hidden" : "visible" }}
      >
        {el.background_color && <rect x={0} y={0} width={widthPt} height={layout.height} fill={el.background_color} />}
        {el.border_color && (
          <rect
            x={0}
            y={0}
            width={widthPt}
            height={layout.height}
            fill="none"
            stroke={el.border_color}
            strokeWidth={el.border_width ?? 1.0}
          />
        )}
        {layout.lines.map((line, i) =>
          line.text ? (
            <text
              key={i}
              x={line.x}
              y={line.baseline}
              fontFamily={fontFamily}
              fontSize={el.size}
              fontWeight={fontWeight}
              fontStyle={fontStyle}
              fill={el.color}
              xmlSpace="preserve"
              style={{ fontKerning: "none", whiteSpace: "pre" }}
            >
              {line.text}
            </text>
          ) : null
        )}
        {el.underline &&
          layout.lines.map((line, i) =>
            line.text ? (
              <line
                key={`u${i}`}
                x1={line.x}
                x2={line.x + line.width}
                y1={line.baseline + layout.underline.offset}
                y2={line.baseline + layout.underline.offset}
                stroke={el.color}
                strokeWidth={layout.underline.thickness}
              />
            ) : null
          )}
      </svg>
      {editing && (
        <textarea
          ref={textareaRef}
          className="edit-pdf-canvas__new-text-textarea"
          value={el.text}
          spellCheck={false}
          onChange={(e) => onText(e.target.value)}
          style={{
            top: `${-extraLeadingPx / 2}px`,
            height: `calc(100% + ${extraLeadingPx}px)`,
            fontFamily,
            fontWeight,
            fontStyle,
            textDecoration: el.underline ? "underline" : "none",
            color: el.color,
            fontSize: `${el.size * pxPerPt}px`,
            padding: `${PADDING_PT * pxPerPt}px`,
            lineHeight: `${lineHeightPx}px`,
            textAlign: el.align ?? "left",
          }}
        />
      )}
      <div className="edit-pdf-canvas__new-text-el-handle" onMouseDown={onResizeMouseDown} />
      <button
        type="button"
        className="edit-pdf-canvas__box-remove"
        onMouseDown={(e) => e.stopPropagation()}
        onClick={onRemove}
        aria-label="Remove this text box"
      >
        <X size={12} weight="bold" />
      </button>
    </div>
  );
}
