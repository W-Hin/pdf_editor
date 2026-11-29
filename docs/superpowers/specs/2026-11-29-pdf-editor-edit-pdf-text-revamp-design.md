# Edit PDF: added-text revamp (web + desktop)

Date: 2026-11-29. Status: approved 2026-11-29. Repo version at start: 0.19.0.

## Intent

Added text ("Add Text", element type `new_text`) in the Edit PDF tool must look the
same on screen as in the exported PDF, in both the web app and the desktop app, and
must be fully restylable at any time. Today three reported bugs break daily use:

1. Desktop: added text can't be restyled (size, colour, B/I/U, alignment, family).
2. Moved/resized text lands in the wrong place or overflows in the output.
3. Web: after changing the font size and moving the box, Run sometimes outputs the
   default size and the old position.

The user types mostly English. The three families Helvetica, Times and Courier are enough
for now, but typographic characters (curly quotes, dashes, €, …, •) must print as typed.

## What the code does today (findings)

- **Web preview is not to scale.** `EditPdfCanvas.jsx` renders added text with
  `fontSize: ${el.size}px`, while the export uses PDF points. The page image is shown
  at up to ~1390 px wide for a 612 pt Letter page (1800 px thumbnail, viewer up to
  1400 px), so the export text is ~2.3x larger relative to the page than the preview.
  The text then wraps into more lines, words wider than the box spill sideways, and
  lines past the box bottom are dropped. This is the leading suspect for bug 2 on the
  web and possibly bug 3. The desktop scales correctly (`_qfont_for`, `px_per_pt`).
- **Export drops lines silently** (`_apply_new_text`, `app/core/pdf_ops.py`): wraps
  greedily on spaces with base-14 widths, line height 1.2 x size, first baseline at
  `top + size`, and `break`s once a baseline passes the box bottom. A single word wider
  than the box is never broken, so it draws past the right edge.
- **Previews wrap with different rules.** Web: CSS `pre-wrap` + `break-word`,
  `line-height: 1.2`, browser kerning; the draft `<textarea>` adds `2px 4px` padding and
  a border, so it wraps differently from the non-editing view. Desktop: `QPainter.drawText`
  with `TextWordWrap` and Qt's own line spacing (~1.15 for Arial); the `QTextEdit`
  editor has its own document margin.
- **Web draft copy.** Editing works on `textDraft`, a copy of the element; the stored
  element is hidden while the draft is open, and the editor swallows mousedown, so the
  box cannot be dragged mid-edit. The brief's stale-draft theory for bug 3 therefore
  looks unlikely, but is unproven; bug 3 must be reproduced, not assumed.
- **Desktop style row only targets the Edit Text run editor.** `_apply_text_style`
  acts only on `_open_run_widget()`; it never touches a `new_text` element, and there is
  no colour or alignment control for added text. The size spin defaults to 12 while new
  text defaults to 14. The desktop editor also keeps its own `_pending_style` /
  `_pending_box` copy.
- **Smart quotes are already broken.** Base-14 `insert_text` (`fontname="helv"`) prints
  ’ “ ” — – … € • as a placeholder (`·` on extraction); `fitz.get_text_length` gives them a
  0.278 em fallback width. Latin-1 (é, ½) is fine. MuPDF's bundled Nimbus faces
  (`pymupdf.Font("helv")`, `"hebo"`, `"tiro"`, … `"cobi"`), drawn with `TextWriter`, contain
  and extract all of them correctly (verified on PyMuPDF 1.28.2).
- Already present in both apps: arrow-key nudge, copy/cut/paste, z-order, undo/redo.
  Desktop `ToolDialog` already has a side-panel facility (`app/ui/dialogs/base.py`).

## Goals

1. **One layout rule** for added text, used identically by the web preview, the desktop
   preview and the export: what you see is what you get.
2. **Auto-grow**: the user sets the box width; the text wraps; the box height follows the
   text. No text is ever dropped silently.
3. **Full styling** of added text in both apps: family, size, colour, bold, italic,
   underline, alignment, plus line spacing, border and background (below). Styling applies
   to a selected box and to the one being typed.
4. **Single source of truth**: moving, resizing and restyling edit the same stored element;
   none can lose another's change. No draft copies.
5. **Properties side panel** in both apps, the home for text styling and element actions.
6. **Extras this round**: Duplicate (Ctrl+D), line spacing, text-box border and background,
   snap and align guides while dragging.
7. **Regression tests** that reproduce each reported bug first, then export moved,
   resized and restyled boxes and assert position, size and style with PyMuPDF, for both apps.

## Non-goals

- User-chosen, system or other embedded fonts beyond the bundled Helvetica/Times/Courier
  lookalikes; non-Latin scripts; per-character mixed styling inside an
  added text box (the Edit Text run editor already does mixed styling for existing text).
- Moving the other tools' style rows (pen, shapes, highlight, marker) into the side panel.
- Justified alignment, rotation of text boxes, multi-column text.
- Changing how existing-text editing (`text_edit`) is laid out, beyond moving its style
  controls into the panel.

## Anti-goals (a failure even if it "works")

- The preview and the export disagree on line breaks, line positions or size for any box.
- Any typed character disappears from the output without the user being told.
- A style or position change made by the user is reverted by another action.
- A second copy of the layout rule that is not checked against the first.

## Approaches considered

- **A. Same layout code in Python and JavaScript, checked by shared test cases (chosen).**
  A small Python module and a matching JS module implement the rule against one letter-width
  table generated from PyMuPDF. One fixture file of cases is asserted by pytest and vitest.
  Instant, works offline in both apps, and the shared fixtures prove parity. Cost: two ~100-line
  copies kept honest by tests.
- **B. Backend layout endpoint for the web.** One implementation, but a round trip per
  keystroke and per resize frame, and out-of-order responses reintroduce the stale-state
  class of bug we're removing. Rejected.
- **C. Preview a PyMuPDF-rendered image of the box.** Pixel-exact and cheap on desktop, but
  laggy on the web while typing or dragging, and the two apps would diverge. Rejected.

## The layout rule (decided)

All measurements are in PDF points, in the page's **displayed** (rotation-applied) space,
as today. The rule lives in `app/core/text_layout.py` and `web/frontend/src/textLayout.js`.

Input: `text, family, bold, italic, size, line_spacing, box_width_pt` (+ `underline` for
decoration metrics). Output: `{ lines: [{ text, x, baseline, width }], height, underline:
{ offset, thickness } }`, all relative to the box top-left.

- **Fonts and widths**: the export draws added text with MuPDF's bundled Nimbus faces —
  `pymupdf.Font(code)` for the 12 codes helv/hebo/heit/hebi, tiro/tibo/tiit/tibi,
  cour/cobo/coit/cobi — embedded in the output and subset (`doc.subset_fonts()`) so only the
  glyphs used are stored. *(User's decision: print what was typed, including ’ “ ” — – … € •.)*
  Per-character widths come from `Font.text_length` (not `fitz.get_text_length`, whose
  fallback widths are wrong for these characters). `scripts/gen_text_widths.py` generates
  `web/frontend/src/textWidths.json` (committed) for every character the faces cover in
  Basic Latin, Latin-1, Latin Extended-A, General Punctuation and Currency Symbols. The Python
  side calls `Font.text_length` directly; a test asserts the table matches it. No kerning anywhere.
- **Padding**: constant 2 pt inside the box on all sides. *(My call: needed so a border or
  background doesn't touch the glyphs; applies with or without them so the rule stays one rule.)*
- **Wrapping**: explicit newlines start new paragraphs. Greedy word wrap on spaces within
  `box_width - 2 x padding`. A word wider than the available width is broken between
  characters (fixes text spilling past the right edge). The space at a wrap point is dropped;
  other spaces are kept. An empty paragraph is an empty line.
- **Vertical metrics**: line advance = `size x 1.2 x line_spacing`. First baseline =
  `padding + size` (today's export uses `top + size` with no inset, so text sits 2 pt lower
  and 2 pt further right than before). Line *i* baseline = first + *i* x advance.
  Height = `2 x padding + size x 1.2 + (n - 1) x advance`.
- **Alignment**: left / center / right, per line, within the padded width.
- **Underline**: offset `size x 0.15` below the baseline, thickness `max(0.5, size x 0.05)`
  (today's values), one line per text line, matching that line's width.
- `line_spacing` values offered: 1.0, 1.15, 1.5, 2.0 (default 1.0).

## Auto-grow and overflow (decided)

- `height` stays on the element (all existing geometry code — hit testing, paste offset,
  clamping, bounds — reads it), but it is **derived**: written only by the layout function
  whenever text, style or width changes. The user can only resize the width. The export
  ignores any sent height and recomputes it.
- Dragging the right-hand handle changes width; height recalculates live.
- If `y + height` exceeds the page bottom, the box is drawn with a red outline and the panel
  says it runs off the page. Run then fails with a clear message naming the page ("A text box on
  page 3 runs off the bottom of the page — move it up or make it wider"). Text is never clipped
  or dropped. *(My call: refusing is honest; drawing past the page would silently lose text.)*
- Moving clamps the box so it stays fully on the page when it fits.
- Characters outside the width table (now rare: e.g. CJK, emoji) are flagged in the panel and
  rejected by the export with a message listing them. *(My call.)*

## Rendering the previews (decided)

- **Web**: each added-text box renders as an SVG sized to the box, with a viewBox in points, so
  scaling is exact at any window width. One `<text>` per line at the computed `x`/`baseline`
  (alphabetic baseline), `font-kerning: none`, fonts Arial / Times New Roman / Courier New
  (metric-compatible with Helvetica / Times / Courier) with generic fallbacks. Underline,
  border and background are SVG shapes using the same numbers as the export.
- **Desktop**: `_paint_new_text` calls `text_layout.py` and draws each line with
  `QPainter.drawText(QPointF)` at its baseline, scaled by `px_per_pt`, kerning off.
- **While typing**: the editor (`<textarea>` / `QTextEdit`) sits exactly over the box with the
  same scaled font, zero extra padding beyond the 2 pt rule, the same line height and no
  kerning, so wrapping matches in practice; the box height comes from the layout function on
  every keystroke. Small caret-position differences during typing are acceptable; the
  committed render is always the layout function's.

## Single source of truth (decided)

- **Web**: remove `textDraft`. Placing text creates the element immediately and sets an
  `editingTextId`; typing and panel changes patch that element in `elements`. Editing a box is
  one undo step: snapshot when the edit starts, push it when the edit ends if anything changed.
  An element left empty when editing ends is removed (and leaves no undo step). `onChange` is
  called with the current elements after every committed change. Pull the element-state
  transitions into a pure module (e.g. `editElementsState.js`) so they can be unit-tested in
  vitest without new dependencies.
- **Desktop**: remove `_pending_style` / `_pending_box`. The `QTextEdit` edits the model element
  directly (text + derived height); the panel patches the model element. Same undo semantics.
- Both: style controls show the **selected or editing element's actual values**; with nothing
  selected in Add Text mode they set the defaults for the next box (kept for the session). The
  default size is 14 everywhere.

## Properties side panel (decided)

Both apps get a right-hand panel in Edit PDF.

- **Added text selected or being edited**: family, size, bold, italic, underline, colour
  (swatches + picker), alignment, line spacing, border (none or a colour, width 0.5–4 pt,
  default 1), background (none or a colour), the off-page/unsupported-character warning, and
  actions: Duplicate, Delete, Bring to front / Send to back.
- **Edit Text run open**: the existing run controls (family, size, bold, italic, Revert) move
  here from the desktop toolbar row; the web keeps its run editor UI unless moving it is trivial.
- **Other element selected**: actions only (Duplicate, Delete, order). Their style rows stay in
  the toolbar (non-goal).
- **Nothing selected**: in Add Text mode, defaults for the next box; otherwise a short hint.
- Desktop builds on `ToolDialog`'s side panel. Web: a panel docked right of the page viewer;
  below ~1000 px window width it stacks under the toolbar. *(My call.)*

## Extras (decided)

- **Duplicate**: Ctrl+D and a panel button. Duplicates the selection (single or group), offset
  the same way paste already offsets, on the same page, and selects the copy. One undo step.
- **Line spacing**: as in the layout rule.
- **Border and background** on added text: optional `border_color` (+ `border_width`) and
  `background_color`. Export draws background, then border (stroke centred on the box edge),
  then text, all in the content stream so z-order keeps working.
- **Snap and align guides** while moving or resizing with the mouse (not arrow-key nudges), in
  both apps: snap a box's left/centre/right and top/middle/bottom to the page's centre lines and
  edges and to other elements' edges and centres on the same page, within 6 screen pixels; show
  thin guide lines while snapped; hold Alt to drag without snapping. Applies to every element
  with a box (added text, image, shape, highlight, moved text-edit runs; groups use their
  bounding box; strokes use their bounding box when moved). *(Threshold and Alt are my calls.)*

## Element schema (`new_text`)

`page, x, y, width, height (derived), text, family, bold, italic, underline, size, color, align,
line_spacing (default 1.0), border_color (hex or null, default null), border_width (pt, default 1),
background_color (hex or null, default null)`. `x, y, width` are page fractions in displayed space,
as today. New fields are optional with defaults, so older payloads still work. The backend
`NewTextElement` model and `_validate_new_text` gain the new fields and validation.

## Testing (decided)

Working rule: reproduce each bug with a failing test before fixing it; verify before claiming.

1. **Bug 1 (desktop)**: with an added-text element selected (and, separately, while typing),
   changing family, size, colour, B/I/U and alignment through the panel changes the element and the
   export. Fails today.
2. **Bug 2 (export)**: a box moved and resized narrower, with text that wraps and a long word;
   assert every line is present in the output (`get_text`), every glyph lies inside the
   box rect, and baselines match the layout function. Fails today (dropped lines, spilled word).
   PyMuPDF's default char bboxes use the font's full ascender/descender (Helvetica 1.075 /
   -0.299), so use `TEXT_ACCURATE_BBOXES` or a stated tolerance for the inside-the-box check.
   Also a smart-quote round trip: ’ “ ” — – … € • extract back exactly. Fails today.
3. **Bug 3 (web)**: reproduce in the running web app (in-app browser) with the reported steps,
   capture the Run payload, identify the cause, then encode it as a failing test. Time-boxed
   *(user's decision)*: try the reported steps plus the likely paths (native colour picker
   stealing focus mid-edit, Run while typing, double-click on a box mid-drag). If it does not
   reproduce within the time box, record it as unconfirmed in the plan/commit notes, add a
   regression test for the reported steps against the new state module, and continue — the code
   it would live in is being replaced. Also a test that the preview's points-to-pixels scale
   equals displayed width / page width in points.
4. **Parity**: `tests/fixtures/text_layout_cases.json` (generated once from Python, reviewed,
   committed) asserted by both pytest and vitest; includes wrapping, long words, newlines,
   each alignment, each spacing, each family/weight.
5. **Export round-trips** (PyMuPDF), for both the core function and the web route: position, size,
   font, colour, alignment, underline, line spacing, border, background, rotated (90°) page,
   off-page rejection, unsupported-character rejection.
6. **Desktop UI tests** (offscreen Qt, existing style in `tests/test_ui_desktop.py`): move, resize,
   restyle, duplicate, snapping, undo across an edit session, and an end-to-end export.

## Constraints and working rules

- Both apps, Edit PDF tool only.
- Commit trailer `Co-Authored-By:` only on commits whose subject starts with `fix:` or `fix(scope):`;
  never on feat/chore/docs/perf/build.
- No tags or releases unless the user says "tag vX".
- No new runtime dependencies; vitest is already available for the web. Output PDFs grow by
  one embedded font subset per face used (a few KB).

## Left to the builder

- Module/function names, file split inside `EditPdfCanvas.jsx` and `edit_canvas.py`, panel styling
  within each app's existing look.
- Order of work, as long as each bug's failing test lands before its fix.
- How the web panel collapses on narrow screens.
- Exact guide-line colour and look.
