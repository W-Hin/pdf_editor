# Edit PDF Added-Text Revamp Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Added text (`new_text`) in Edit PDF looks the same on screen and in the export in both apps, auto-grows, is fully restylable, and gains a properties panel, Duplicate, line spacing, border/background and snap guides.

**Architecture:** One layout rule implemented twice — `app/core/text_layout.py` and `web/frontend/src/textLayout.js` — reading one committed width table generated from PyMuPDF's bundled Nimbus faces, and proven identical by one committed fixture file asserted by pytest and vitest. The export, the desktop preview and the web preview all draw lines at the positions the rule returns. Each app edits the stored element in place (no draft copies); a box's `height` is derived from the layout.

**Tech Stack:** Python 3 + PyMuPDF 1.28.2 (`pymupdf`/`fitz`), PySide6 (desktop), FastAPI + pydantic (web backend), React 18 + Vite + vitest (web frontend), pytest (offscreen Qt).

**Spec:** `docs/superpowers/specs/2026-11-29-pdf-editor-edit-pdf-text-revamp-design.md` — read it before starting any task.

## Global Constraints

- Scope: the Edit PDF tool only, web and desktop.
- Commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` ONLY on commits whose subject starts with `fix:` or `fix(scope):`. feat/chore/docs/perf/build/test commits carry no trailer.
- No tags, releases or version bumps.
- No new runtime or dev dependencies (vitest already present; no testing-library, no jsdom).
- Reproduce each reported bug with a failing test before its fix; run the test and see it fail.
- Fonts: the 12 codes `helv hebo heit hebi tiro tibo tiit tibi cour cobo coit cobi` (existing `_FONT_ALIASES` in `app/core/pdf_ops.py`), via `pymupdf.Font(code)`, embedded and subset.
- Layout constants: `PADDING_PT = 2.0`, line height factor `1.2`, line spacings `(1.0, 1.15, 1.5, 2.0)`, first baseline `padding + size`, underline offset `size * 0.15`, thickness `max(0.5, size * 0.05)`.
- New-text defaults everywhere: family `helvetica`, bold/italic/underline `false`, size `14`, color `#1f2937`, align `left`, line_spacing `1.0`, border_color `null`, border_width `1.0`, background_color `null`, default width `0.25` of page width.
- Snap threshold 6 screen pixels; Alt disables snapping; arrow-key nudges never snap.
- Desktop tests run offscreen (`QT_QPA_PLATFORM=offscreen`, already set in `tests/test_ui_desktop.py`).
- Commands: Python tests `venv/Scripts/python.exe -m pytest <path> -q`; web tests `npm --prefix web/frontend test`.

## Review Focus

- Multi-paragraph text with blank lines and a trailing newline: blank lines are kept as empty lines and counted in the height (preview and export alike). → Task 1 fixture case `blank_lines_and_trailing_newline`.
- A 90°-rotated page: the box appears where it was placed, and lines run in the displayed direction, in the export. → Task 2 `test_new_text_on_rotated_page_lands_in_displayed_box`.
- The size field cleared or set to 0 / non-numeric in either panel: the element keeps its last valid size, nothing is sent with size 0. → Task 5 `patchElement ignores an invalid size`, Task 9 `test_panel_size_spin_never_writes_zero` (QSpinBox min 4 already prevents it; the test pins it).
- Undo around an edit session: typing + restyle + width change; placing a box and leaving it empty leaves no undo step; one Ctrl+Z after a typing session restores the pre-session text. → Task 5 `finishTextEdit` cases, Task 9 `test_empty_new_text_session_leaves_no_undo_step`.
- A box that grows past the page bottom while typing is flagged and Run fails with the exact message; moving it up clears the flag. → Task 2 `test_new_text_off_page_is_rejected`, Task 5 `isOffPage`, Task 10 `test_off_page_box_paints_red_outline`.

---

## File map

| File | Responsibility |
|---|---|
| `app/core/text_layout.py` (new) | Width table, `layout_text`, `unsupported_chars`, `derived_height_fraction` |
| `scripts/gen_text_assets.py` (new) | Writes `web/frontend/src/textWidths.json` and `web/frontend/src/textLayoutCases.json` |
| `web/frontend/src/textWidths.json` (generated, committed) | `{code: {char: width_per_1000_em}}` |
| `web/frontend/src/textLayoutCases.json` (generated, committed) | `[{name, input, expected}]` parity cases |
| `app/core/pdf_ops.py` | `_validate_new_text`, `_apply_new_text` rewritten; `_wrap_text_lines` deleted |
| `web/backend/routes/tools.py` | `NewTextElement` new fields |
| `web/frontend/src/textLayout.js` (new) | JS mirror of `layout_text` + helpers |
| `web/frontend/src/editElementsState.js` (new) | Pure element-state transitions |
| `web/frontend/src/components/NewTextBox.jsx` (new) | SVG preview + in-place textarea for one box |
| `web/frontend/src/components/TextPropertiesPanel.jsx` (new) | Web side panel |
| `web/frontend/src/components/EditPdfCanvas.jsx` | Wiring; `textDraft` removed |
| `web/frontend/src/editGeometry.js` | `snapCandidates`, `snapMove`, `snapEdge` |
| `app/core/edit_geometry.py` | `snap_candidates`, `snap_move`, `snap_edge` |
| `app/ui/edit_properties_panel.py` (new) | Desktop `TextPropertiesPanel` |
| `app/ui/edit_canvas.py` | Model session/undo helpers, layout painting, in-place editor, duplicate, snapping |
| `app/ui/dialogs/edit_dialogs.py` | `EditPdfDialog.build_options` → panel; style routing |

---

### Task 1: Shared layout core (Python) + generated assets

**Files:**
- Create: `app/core/text_layout.py`, `scripts/gen_text_assets.py`, `web/frontend/src/textWidths.json`, `web/frontend/src/textLayoutCases.json`
- Test: `tests/test_text_layout.py`

**Interfaces:**
- Produces:
  - `FONT_CODES: dict[tuple[str, bool, bool], str]` (move `_FONT_ALIASES` here; `pdf_ops` imports it).
  - `font_code(family: str, bold: bool, italic: bool) -> str` (unknown family → helvetica, as `_base14_alias` does).
  - `char_widths(code: str) -> dict[str, float]` — cached; for every code point in U+0020–U+007E, U+00A0–U+017F, U+2000–U+206F, U+20A0–U+20CF where `pymupdf.Font(code).has_glyph(cp)`, `round(Font(code).text_length(ch, fontsize=1000), 3)`.
  - `unsupported_chars(text: str, family, bold, italic) -> list[str]` — sorted unique chars (excluding `"\n"`) not in `char_widths`.
  - `layout_text(text, family, bold, italic, size, line_spacing, box_width_pt) -> dict` returning `{"lines": [{"text": str, "x": float, "baseline": float, "width": float}], "height": float, "underline": {"offset": float, "thickness": float}}` (points, relative to box top-left). Unsupported chars measure as the width of `"?"`.
  - `derived_height_fraction(el: dict, page_w_pt: float, page_h_pt: float) -> float` = `layout_text(..., el["width"] * page_w_pt).height / page_h_pt`, with `line_spacing` defaulting to 1.0.
  - JSON files as in the file map.

The wrap algorithm (both implementations must match it exactly; `w(s)` = sum of `char_widths` in string order × `size / 1000`; `avail = box_width_pt - 2 * PADDING_PT`; `fits(s)` = `w(s) <= avail + 1e-6`):

```
lines = []
for para in text.split("\n"):
    line = None
    for word in para.split(" "):
        cand = word if line is None else line + " " + word
        if fits(cand):
            line = cand; continue
        if line is not None:
            lines.append(line); line = None          # wrap: the space is dropped
        while not fits(word) and len(word) > 1:      # break an over-long word
            k = largest k in [1, len(word)-1] with fits(word[:k]), else 1
            lines.append(word[:k]); word = word[k:]
        line = word
    lines.append(line if line is not None else "")
```
x: left `PADDING`, center `PADDING + (avail - width) / 2`, right `PADDING + avail - width`. Baseline i: `PADDING + size + i * size * 1.2 * line_spacing`. Height: `2*PADDING + size*1.2 + (n-1) * size*1.2*line_spacing`.

- [ ] **Step 1: Write failing tests** in `tests/test_text_layout.py`:
  - `test_char_widths_match_pymupdf`: for each of the 12 codes and `"A’—€ é"`, `char_widths(code)[ch] == round(pymupdf.Font(code).text_length(ch, fontsize=1000), 3)`; `"’"` and `"€"` present in `char_widths("helv")`.
  - `test_single_line_left`: `layout_text("Hi", "helvetica", False, False, 10, 1.0, 200)` → one line, `x == 2.0`, `baseline == 12.0`, `height == 2*2 + 12.0`, width == `(char_widths("helv")["H"] + char_widths("helv")["i"]) * 10 / 1000`.
  - `test_wraps_and_drops_space_at_wrap`: a box that fits "aaa bbb" but not "aaa bbb ccc" → lines `["aaa bbb", "ccc"]`.
  - `test_breaks_long_word`: `"W"*40` in a 60 pt box → every line `width <= 56 + 1e-6`, joined lines == original.
  - `test_alignment_center_and_right` and `test_line_spacing_affects_baselines_and_height` (spacing 2.0: baseline[1] − baseline[0] == size*2.4).
  - `test_unsupported_chars`: `unsupported_chars("a中b😀\n", "helvetica", False, False) == ["中", "😀"]` (sorted).
  - `test_derived_height_fraction`: el width 0.5 on a 400×800 pt page equals `layout_text(..., 200)["height"] / 800`.
  - `test_cases_file_matches_python`: load `web/frontend/src/textLayoutCases.json`, assert `layout_text(**case["input"]) == case["expected"]` for each.
  - `test_widths_file_matches_python`: `json.load(textWidths.json)[code] == char_widths(code)` for all 12 codes.
- [ ] **Step 2: Run** `venv/Scripts/python.exe -m pytest tests/test_text_layout.py -q` — Expected: FAIL (`ModuleNotFoundError: app.core.text_layout`).
- [ ] **Step 3: Implement `app/core/text_layout.py`** per the interfaces; make `pdf_ops` import `FONT_CODES` and keep `_base14_alias` delegating to `font_code`.
- [ ] **Step 4: Implement `scripts/gen_text_assets.py`** writing both JSON files (UTF-8, `ensure_ascii=False`, sorted keys, indent 1). Cases (each with a stable `name`): `single_line_left`, `wrap_basic`, `long_word`, `blank_lines_and_trailing_newline` (`"a\n\nb\n"`), `double_space_kept` (`"a  b"`), `center`, `right`, each spacing 1.0/1.15/1.5/2.0, each of the 12 faces with `"The quick brown fox’s “jump” — €5"` in a 120 pt box, `smart_punctuation`, `size_72_narrow`. Run `venv/Scripts/python.exe scripts/gen_text_assets.py`; inspect the cases file by eye (lines read sensibly).
- [ ] **Step 5: Run** the Step 2 command — Expected: PASS. Then `venv/Scripts/python.exe -m pytest tests/test_pdf_ops.py -q` — Expected: PASS (alias move broke nothing).
- [ ] **Step 6: Commit** `feat: shared text layout rule for added text, with generated width table and parity cases` (no trailer).

---

### Task 2: Export uses the layout rule, embedded fonts, auto height, border/background (fixes bug 2 in the export)

**Files:**
- Modify: `app/core/pdf_ops.py` (`_NEW_TEXT_*`, `_validate_new_text`, `_apply_new_text`, delete `_wrap_text_lines`, `edit_pdf` save step)
- Modify: `web/backend/routes/tools.py` (`NewTextElement`)
- Test: `tests/test_pdf_ops.py`, `tests/web/test_tools_edit_convert.py`

**Interfaces:**
- Consumes: Task 1 `layout_text`, `unsupported_chars`, `font_code`.
- Produces: `new_text` element contract — `height` optional and ignored; `line_spacing` ∈ (1.0, 1.15, 1.5, 2.0) default 1.0; `border_color` hex|None default None; `border_width` 0.5–4 default 1.0; `background_color` hex|None default None. Error copy (exact):
  - off page: `"A text box on page {n} runs off the bottom of the page — move it up or make it wider."`
  - unsupported: `"A text box on page {n} contains characters the fonts can't show: {chars}"` (chars joined by a space)
  - `"Unknown line spacing: {v}"`, `"Border width must be between 0.5 and 4 points."`

- [ ] **Step 1: Write failing tests** in `tests/test_pdf_ops.py` (helper `_new_text(**over)` building a default element; helper `_export(tmp_path, elements, rotation=0, size=(595, 842))` returning the opened output doc):
  - `test_moved_resized_box_keeps_every_line_inside_the_box` (bug 2): x 0.6, y 0.7, width 0.18, size 14, text `"Quarterly figures attached supercalifragilisticexpialidocious please review"`. Assert every word of the text appears in `get_text()`; with `flags=fitz.TEXT_ACCURATE_BBOXES`, every char bbox in `get_text("rawdict")` lies within the displayed box rect `(x*W, y*H, (x+width)*W, y*H + layout height)` with 0.5 pt tolerance; span origins' y equal `y*H + line.baseline` (±0.01) for each layout line. Fails today.
  - `test_smart_punctuation_round_trips`: text `"It’s “ok” — 5–6 … €3 •"`; `get_text().strip()` equals it exactly. Fails today.
  - `test_new_text_height_is_derived_not_sent`: sending `height: 0.01` and `height: 0.9` produce identical span positions.
  - `test_new_text_off_page_is_rejected`: y 0.97 with three lines → `PDFError` with the exact off-page message for page 1.
  - `test_new_text_unsupported_chars_rejected`: `"hi 中"` → exact unsupported message containing `中`.
  - `test_new_text_line_spacing_2_doubles_baseline_gap`.
  - `test_new_text_background_and_border_drawn`: `page.get_drawings()` contains a fill rect of the background colour and a stroke rect of the border colour matching the box rect (±0.5 pt), drawn before the text (drawing `seqno` lower than the text's — or assert via content-stream order).
  - `test_new_text_on_rotated_page_lands_in_displayed_box`: rotation 90; the span's displayed bbox (`bbox * page.rotation_matrix`) sits inside the displayed box; `get_text()` correct.
  - `test_new_text_font_is_embedded_subset`: output `doc.get_page_fonts(0)` font name contains `Nimbus` and bold face for bold.
  - Update `test_edit_pdf_new_text_overflow_stops_at_box_bottom_without_raising` → delete it (behaviour replaced by auto-grow); adjust any other existing new_text tests whose exact positions shift by the 2 pt padding.
- [ ] In `tests/web/test_tools_edit_convert.py`: `test_edit_pdf_new_text_accepts_new_fields_without_height` (200, and the output contains the text) and `test_edit_pdf_new_text_rejects_bad_line_spacing` (400/422 with the message).
- [ ] **Step 2: Run** `venv/Scripts/python.exe -m pytest tests/test_pdf_ops.py tests/web/test_tools_edit_convert.py -q -k new_text` — Expected: the new tests FAIL (bug 2 test fails on missing words / spill; smart quotes fail).
- [ ] **Step 3: Implement.** `_validate_new_text(el, page_rect, page_num)` gains the new fields, computes height via `layout_text` and raises the exact messages. `_apply_new_text(page, el)`: displayed box from x, y, width + layout height; background (`fill`, no stroke) then border (stroke centred on the box edge) via `page.new_shape()` in derotated coordinates; register the face once per page with `page.insert_font(fontname=f"NT{code}", fontbuffer=pymupdf.Font(code).buffer)`; draw each line with `page.insert_text(Point(box.x0 + line.x, box.y0 + line.baseline) * page.derotation_matrix, text, fontname=f"NT{code}", fontsize=size, color=..., rotate=page.rotation % 360)` (verified to extract smart punctuation correctly at 0° and 90°); underline per line with the layout's offset/thickness. Call `doc.subset_fonts()` before `doc.save` in `edit_pdf` when any `new_text` was drawn. Backend `NewTextElement`: `height: float | None = None`, plus the four new fields with the defaults above.
- [ ] **Step 4: Run** the Step 2 command, then the full `venv/Scripts/python.exe -m pytest tests/test_pdf_ops.py tests/web -q` — Expected: PASS.
- [ ] **Step 5: Commit** `fix(edit-pdf): added text no longer drops lines or spills past its box, prints curly quotes and dashes, and the box grows to fit` + trailer.

---

### Task 3: JavaScript layout mirror + parity

**Files:**
- Create: `web/frontend/src/textLayout.js`, `web/frontend/src/textLayout.test.js`

**Interfaces:**
- Consumes: Task 1 JSON files and the algorithm block in Task 1.
- Produces (named exports): `PADDING_PT`, `LINE_SPACINGS`, `fontCode(family, bold, italic)`, `layoutText({text, family, bold, italic, size, line_spacing, box_width_pt})` (same keys as the Python kwargs, same return shape), `unsupportedChars(text, family, bold, italic)`, `derivedHeightFraction(el, pageSize /* {w, h} pt */)`.

- [ ] **Step 1: Write failing test** `textLayout.test.js`: for every case in `textLayoutCases.json`, `layoutText(case.input)` deep-equals `case.expected` with numbers compared via `toBeCloseTo(v, 9)` (walk the structure); `unsupportedChars("a中b😀\n", "helvetica", false, false)` equals `["中", "😀"]` (iterate by code point, not UTF-16 unit, so the emoji is one char); `derivedHeightFraction` case mirroring Task 1's.
- [ ] **Step 2: Run** `npm --prefix web/frontend test` — Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `textLayout.js` exactly per the Task 1 algorithm; string iteration by code point (`Array.from`) for widths, breaking and `len`.
- [ ] **Step 4: Run** — Expected: PASS (all cases).
- [ ] **Step 5: Commit** `feat(web): text layout mirror checked against the shared parity cases`.

---

### Task 4: Reproduce web bug 3 (time-boxed investigation)

**Files:**
- Possibly create: `.claude/launch.json` entries for the backend and Vite dev server (check `web/launch.py` and `web/frontend/vite.config.js` for ports/proxy).
- Output: a "Bug 3 findings" section appended to this plan file; a failing test if reproduced.

- [ ] **Step 1:** Start the web app in the in-app browser (`preview_start`), open Edit PDF on a one-page PDF.
- [ ] **Step 2:** Try, capturing the `/api/tools/edit-pdf` request body each time (`read_network_requests`): (a) place text, type, change size in the draft bar, click away, drag the box, Run; (b) same but Run while still typing; (c) change colour via the native picker mid-edit, then continue; (d) double-click a box after a small drag, change size, click away, Run; (e) undo/redo after (a). Compare the payload's `size`/`x`/`y` with what was shown.
- [ ] **Step 3:** Stop after these five paths plus at most three variations. Write findings: steps, payload vs screen, root cause (or "not reproduced"). Note also how much of the visible discrepancy is the px-vs-pt preview scale (spec finding).
- [ ] **Step 4:** If reproduced with a cause that survives the rewrite (e.g. ToolView state, history), write a failing test for it now (vitest on a pure function, or a web-route test) and commit `test(web): reproduce added-text style/position reset` — the fix lands in Task 6. If the cause is the draft copy or the scale, record it; Task 5/6 tests cover it. If not reproduced, record "unconfirmed" and proceed; Task 5's `reported steps` test is the regression guard.

---

### Task 5: Web element-state module

**Files:**
- Create: `web/frontend/src/editElementsState.js`, `web/frontend/src/editElementsState.test.js`

**Interfaces:**
- Consumes: Task 3 `derivedHeightFraction`.
- Produces:
  - `NEW_TEXT_DEFAULTS` (Global Constraints values; `NEW_TEXT_DEFAULT_WIDTH = 0.25`).
  - `placeNewText(elements, { id, page, point, style }, pageSizes) -> elements` — width 0.25, x/y centred on point and clamped on-page, `text: ""`, derived height.
  - `patchElement(elements, id, patch, pageSizes) -> elements` — merges; for `new_text` recomputes `height`; ignores `size` that is not a finite number > 0; ignores unknown `line_spacing`.
  - `finishTextEdit(elements, id, snapshot) -> { elements, undoSnapshot }` — empty/whitespace text: element removed, `undoSnapshot` = `snapshot` if the element existed in it, else `null`; unchanged vs snapshot: `null`; otherwise `snapshot`.
  - `duplicateElements(elements, ids, makeId) -> { elements, newIds }` — copies appended after the originals, offset by the existing paste shift (move the component's paste `shift()` helper here and reuse it for paste).
  - `isOffPage(el) -> boolean` — `new_text`/`image`: `el.y + el.height > 1 + 1e-9`.

- [ ] **Step 1: Write failing tests**: placement clamps at page edges; `patchElement` size 20 recomputes height larger; `patchElement` ignores an invalid size (`0`, `NaN`, `""`); width patch recomputes height; `finishTextEdit` four cases (new+empty → removed, no undo; existing+emptied → removed, undo snapshot; unchanged → null; changed → snapshot); **reported steps** (bug 3 guard): place → type "Hello" → patch size 24 → move via `patchElement(x,y)` → finish → resulting element has size 24 and the moved x/y; `duplicateElements` offsets and new ids; `isOffPage`.
- [ ] **Step 2: Run** `npm --prefix web/frontend test` — Expected: FAIL (module missing).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(web): pure element-state transitions for Edit PDF`.

---

### Task 6: Web canvas — scaled SVG preview, edit in place, auto-grow, overflow (fixes bugs 2 and 3 on the web)

**Files:**
- Create: `web/frontend/src/components/NewTextBox.jsx`
- Modify: `web/frontend/src/components/EditPdfCanvas.jsx`, `web/frontend/src/index.css`
- Test: `web/frontend/src/textLayout.test.js` (scale helper)

**Interfaces:**
- Consumes: Task 3 `layoutText`, Task 5 module.
- Produces: `NewTextBox` props `{ el, pageSize, pxPerPt, selected, editing, offPage, onText(text), onFinish(), onMouseDown(e), onResizeMouseDown(e), onDoubleClick(e), onRemove() }`; `pxPerPt(renderedWidthPx, pageSize) -> number` exported from `textLayout.js`.

- [ ] **Step 1: Write failing test**: `pxPerPt(1391, {w: 612, h: 792})` ≈ 2.2729 (and `toBeCloseTo`), plus a Task 4 test if one was written. Run — FAIL.
- [ ] **Step 2: Implement `pxPerPt`**; run — PASS.
- [ ] **Step 3: Replace `textDraft`** with `editingTextId` + a session snapshot ref: placement calls `placeNewText` (no history push) and sets `editingTextId`; typing calls `patchElement` (no history); style changes during editing patch without ending the session; ending (blur outside the box and panel, Escape, mode switch, Run mousedown) calls `finishTextEdit` and pushes `undoSnapshot` if non-null, then `onChange`. Outside-click detection must treat the properties panel and a native colour input as inside (see Task 4 path c). Placement is ignored on a page whose `pageSizes[page]` is not loaded yet.
- [ ] **Step 4: Render** each `new_text` with `NewTextBox`: an `<svg>` filling the box with `viewBox="0 0 {width_pt} {height_pt}"`, background/border `<rect>`s, one `<text>` per line at `x`/`baseline` (`font-kerning: none`, font stacks `Arial, Helvetica, sans-serif` / `"Times New Roman", Times, serif` / `"Courier New", Courier, monospace`, size in pt units), underline `<line>`s. While editing, a `<textarea>` over it: font-size `size * pxPerPt` px, padding `PADDING_PT * pxPerPt` px, no border, line-height `size*1.2*line_spacing*pxPerPt` px, `font-kerning: none`, `overflow-wrap: anywhere`, transparent background, caret visible; the SVG stays hidden while editing. Only the right-edge handle resizes (width only); `startElementDrag` for `new_text` resize computes width then height via `patchElement`; the old `estimateMinTextBoxSize*` helpers and `NEW_TEXT_DEFAULT_HEIGHT` are deleted (min width: one character + 2×padding). `isOffPage` → red outline class `edit-pdf-canvas__new-text-el--off-page`.
- [ ] **Step 5: Verify in the browser** (dev server from Task 4): place text at size 24, drag, resize narrower, change colour, Run; open the downloaded PDF's page image next to the editor screenshot at the same zoom — line breaks, size and position match. Also re-run Task 4's paths a–e and confirm each payload matches the screen. Take screenshots as proof.
- [ ] **Step 6: Run** `npm --prefix web/frontend test` and `npm --prefix web/frontend run build` — Expected: PASS / build succeeds.
- [ ] **Step 7: Commit** `fix(web): added text previews to scale and keeps every style and position change through Run` + trailer.

---

### Task 7: Web properties panel

**Files:**
- Create: `web/frontend/src/components/TextPropertiesPanel.jsx`
- Modify: `EditPdfCanvas.jsx` (layout row: pages + panel; remove the old draft style bar), `index.css`

**Interfaces:**
- Produces: `TextPropertiesPanel` props `{ mode: "new_text" | "defaults" | "element" | "hint", style, warning, onChange(patch), onAction(name /* "duplicate"|"delete"|"front"|"back" */) }`. Controls: family select, size number input (applies on Enter/blur; invalid ignored), B/I/U toggles, colour swatches (`MARKUP_COLORS`) + native picker, align buttons, line-spacing select (1.0/1.15/1.5/2.0), border none/colour + width (0.5–4, step 0.5), background none/colour, warning text, action buttons. Ctrl+B/I/U while editing still toggle.

- [ ] **Step 1: Wire** modes: editing or selected `new_text` → `new_text` (patches via `patchElement`, one history step per change when not in an edit session); Add Text mode with nothing selected → `defaults` (session-only defaults used by `placeNewText`); other element selected → `element` (actions only); else `hint`. Warning: `isOffPage` → "This box runs off the bottom of the page."; `unsupportedChars` non-empty → "These characters can't be printed: …".
- [ ] **Step 2: Layout**: panel docked right of the page viewer (fixed ~280 px); below 1000 px window width it stacks under the toolbar. Reduce the `PageScrollViewer` width so nothing overlaps.
- [ ] **Step 3: Verify in the browser**: select a committed box (not editing), change every control, Run → output matches; repeat while typing. Screenshot at 1400 px and 900 px widths.
- [ ] **Step 4: Run** tests + build — PASS.
- [ ] **Step 5: Commit** `feat(web): Edit PDF properties panel for added text — family, size, colour, B/I/U, alignment, line spacing, border, background`.

---

### Task 8: Web Duplicate and snap guides

**Files:**
- Modify: `web/frontend/src/editGeometry.js`, `editGeometry.test.js`, `EditPdfCanvas.jsx`, `index.css`

**Interfaces:**
- Produces (also mirrored in Task 11 — same names in snake_case, same semantics):
  - `snapCandidates(pageElements, excludeIds) -> { x: number[], y: number[] }` — page `0, 0.5, 1` on both axes plus each other element's `elementBounds` left/centre/right and top/middle/bottom.
  - `snapMove(box /* {left,top,right,bottom} */, candidates, tolX, tolY) -> { dx, dy, guides: [{axis: "x"|"y", pos}] }` — per axis, the smallest |candidate − edge| over the box's three edges within tolerance; ties → the lower candidate.
  - `snapEdge(value, candidates, tol) -> { value, guide /* {pos} | null */ }`.
- [ ] **Step 1: Write failing tests** (same four cases reused in Task 11): left edge 0.004 from 0 with tol 0.005 → dx −0.004, guide x 0; centre near 0.5 → snaps; nothing within tol → dx 0, no guides; two candidates within tol → nearest wins.
- [ ] **Step 2: Run** — FAIL; **Step 3: Implement**; **Step 4: Run** — PASS.
- [ ] **Step 5: Wire**: tolerance = `6 / renderedPagePx` per axis; applied in single and group moves and in resize (moving edges only), skipped when `e.altKey`; guides drawn as 1 px lines (accent colour) while dragging; Duplicate on Ctrl+D (preventDefault) and the panel button via `duplicateElements`, one history step, selects the copies. Verify in the browser (screenshot of a guide).
- [ ] **Step 6: Run** tests + build — PASS. **Commit** `feat(web): Duplicate (Ctrl+D) and snap-and-align guides in Edit PDF`.

---

### Task 9: Desktop model in place + properties panel + restyle selected text (fixes bug 1)

**Files:**
- Create: `app/ui/edit_properties_panel.py`
- Modify: `app/ui/edit_canvas.py` (`EditElementsModel`, `EditPageWidget` editor), `app/ui/dialogs/edit_dialogs.py` (`EditPdfDialog`)
- Test: `tests/test_ui_desktop.py`

**Interfaces:**
- Consumes: Task 1 `derived_height_fraction`, `unsupported_chars`, `layout_text`.
- Produces:
  - `EditElementsModel.add(element, record_undo=True) -> str`, `push_undo(snapshot: list[dict]) -> None`, `snapshot() -> list[dict]` (public alias of `_snapshot`), `page_size_pt(page) -> tuple[float, float] | None` (from `page_info`, displayed size), `update_text(element_id, **changes) -> None` (merges and recomputes `height` via `derived_height_fraction`; no undo push).
  - `TextPropertiesPanel(QWidget)` with `changed = Signal(dict)`, `action = Signal(str)`; `show_state(mode: str, style: dict | None, warning: str | None)` with modes `"new_text" | "run" | "defaults" | "element" | "hint"`; controls `family_combo, size_spin (4–200), bold_btn, italic_btn, underline_btn, color_swatches: dict[str, QPushButton], align_buttons: dict[str, QPushButton], spacing_combo, border_swatches: dict[str | None, QPushButton], border_width_spin (QDoubleSpinBox 0.5–4 step 0.5), background_swatches: dict[str | None, QPushButton], revert_btn (run mode), duplicate_btn, delete_btn, front_btn, back_btn, warning_label`. `show_state` blocks signals while filling. Palette = `EditPdfDialog._PALETTE`; "More…" opens `QColorDialog`.
  - `EditPdfDialog.text_panel`; existing `text_family_combo`, `text_size_spin`, `text_bold_btn`, `text_italic_btn`, `text_revert_btn` become aliases of the panel's controls (so existing tests keep working); the toolbar text row is removed.
- [ ] **Step 1: Write failing tests** (bug 1 first):
  - `test_panel_restyles_a_selected_new_text` — dialog with a loaded PDF, an added element selected (not editing); set `family_combo` to times, `size_spin` 20, click `bold_btn`, `italic_btn`, `underline_btn`, `color_swatches["#0000ff"]`, `align_buttons["center"]`, `spacing_combo` "1.5", `border_swatches["#ff0000"]`, `background_swatches["#ffff00"]` → the model element has each value and a larger `height`; then export (existing dialog-run helper) and assert font (Nimbus Roman Bold Italic), size 20, colour, centred x. Fails today.
  - `test_panel_restyles_new_text_while_typing` — same with the editor open; text typed so far is kept.
  - `test_panel_shows_selected_elements_values` — selecting a size-30 element shows 30 (not 12/14).
  - `test_panel_size_spin_never_writes_zero`.
  - `test_empty_new_text_session_leaves_no_undo_step` and `test_typing_session_is_one_undo_step`.
  - `test_move_after_restyle_keeps_style` (bug 3 analogue on desktop).
- [ ] **Step 2: Run** `venv/Scripts/python.exe -m pytest tests/test_ui_desktop.py -q -k "panel or new_text_session or typing_session or restyle"` — Expected: FAIL.
- [ ] **Step 3: Implement.** Remove `_pending_style`/`_pending_box`: placing text `model.add(el, record_undo=False)` + session snapshot; `QTextEdit.textChanged` → `model.update_text(id, text=...)`; commit/finish mirrors `finishTextEdit` (empty → remove without undo unless pre-existing; changed → `push_undo(snapshot)`). `_apply_text_style(**patch)` routes: open run editor → `apply_run_style` (family/size/bold/italic only); else editing or selected `new_text` → `model.commit()` (skip if inside an edit session) then `model.update_text`; else → session defaults used for the next placement. Selection/editing changes call `text_panel.show_state(...)`. Panel actions: duplicate (Task 11 wires it; disabled until then), delete, front/back reuse existing model calls. Placement ignored if `page_size_pt(page)` is None.
- [ ] **Step 4: Run** the Step 2 command, then `venv/Scripts/python.exe -m pytest tests/test_ui_desktop.py -q` — Expected: PASS (update any existing test that asserted the old default spin value 12 or the toolbar row).
- [ ] **Step 5: Commit** `fix(desktop): added text can be restyled — family, size, colour, B/I/U and alignment from a new properties panel` + trailer.

---

### Task 10: Desktop preview uses the layout rule; editor matches; width-only resize; overflow flag

**Files:**
- Modify: `app/ui/edit_canvas.py` (`_qfont_for`, `_paint_new_text`, `_paint_chrome`, `_resize_handles`, drag resize for `new_text`, editor setup)
- Test: `tests/test_ui_desktop.py`

**Interfaces:**
- Consumes: Task 1 `layout_text`; Task 9 `update_text`.
- Produces: `EditPageWidget.new_text_line_origins_px(el) -> list[QPointF]` (baseline origins in widget px; used by tests and paint).
- [ ] **Step 1: Write failing tests**: `test_new_text_preview_lines_match_layout` — `new_text_line_origins_px(el)` equals `box.topLeft + (line.x, line.baseline) * px_per_pt` for every layout line (and the count matches a wrapping text); `test_resizing_new_text_changes_width_and_derives_height` (replaces the old free-resize test: height == `derived_height_fraction`); `test_off_page_box_paints_red_outline` (render the widget to a QImage; pixel under the box's bottom-edge outline is red-ish); `test_qfont_for_maps_families_without_kerning` (`"Arial"`, `"Times New Roman"`, `"Courier New"`, `kerning() is False`).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement**: family map `{"helvetica": "Arial", "times": "Times New Roman", "courier": "Courier New"}`, `setKerning(False)`, pixel size `size * px_per_pt`; paint background/border/lines/underlines from the layout; red outline when `y + height > 1`; corner handle → right-edge-middle handle that changes width only; editor `QTextEdit` with `document().setDocumentMargin(PADDING_PT * px_per_pt)`, no frame, fixed line height per block (`QTextBlockFormat.setLineHeight(size*1.2*line_spacing*px_per_pt, FixedHeight)`), wrap at widget width, geometry following the derived height.
- [ ] **Step 4: Run** `venv/Scripts/python.exe -m pytest tests/test_ui_desktop.py -q` — PASS. Launch the desktop app (`venv/Scripts/python.exe -m app.main`, use the `run` skill if needed), place/resize/restyle a box, export, and compare the page render with a screenshot of the editor.
- [ ] **Step 5: Commit** `fix(desktop): added-text preview wraps and spaces lines exactly like the export` + trailer.

---

### Task 11: Desktop Duplicate and snap guides

**Files:**
- Modify: `app/core/edit_geometry.py`, `tests/test_edit_geometry.py`, `app/ui/edit_canvas.py`, `app/ui/dialogs/edit_dialogs.py`
- Test: `tests/test_ui_desktop.py`

**Interfaces:**
- Produces: `snap_candidates(page_elements, exclude_ids) -> dict`, `snap_move(box: dict, candidates: dict, tol_x: float, tol_y: float) -> dict` (`{"dx","dy","guides"}`), `snap_edge(value, candidates: list[float], tol) -> tuple[float, dict | None]` — Task 8 semantics; `EditElementsModel.duplicate(ids: list[str]) -> list[str]` (one undo step, selects copies, offset via `_shift_for_paste`).
- [ ] **Step 1: Write failing tests**: Task 8's four snap cases in `tests/test_edit_geometry.py`; `test_duplicate_selected_new_text` (Ctrl+D via the dialog shortcut and via `text_panel.duplicate_btn`: two elements, offset copy selected, one undo removes it); `test_drag_snaps_to_page_centre` (drag a box so its centre is 3 px from page centre → centre exactly 0.5; with `Qt.AltModifier` → not snapped).
- [ ] **Step 2: Run** — FAIL; **Step 3: Implement** (tolerance `6 / widget px` per axis; guides painted while dragging; `("Ctrl+D", "duplicate")` added to the shortcut table; enable the panel's duplicate button); **Step 4: Run** `venv/Scripts/python.exe -m pytest tests/test_edit_geometry.py tests/test_ui_desktop.py -q` — PASS.
- [ ] **Step 5: Commit** `feat(desktop): Duplicate (Ctrl+D) and snap-and-align guides in Edit PDF`.

---

### Task 12: End-to-end regressions, changelog, full verification

**Files:**
- Test: `tests/test_ui_desktop.py`, `tests/web/test_tools_edit_convert.py`
- Modify: `CHANGELOG.md`

- [ ] **Step 1: Write tests**: `test_edit_pdf_dialog_exports_moved_resized_restyled_text` (desktop dialog: place, type a wrapping sentence, move, resize width, set size 18 / times / bold / blue / right / spacing 1.5 / border / background, Run; assert with PyMuPDF that every line's span origin equals the layout's position for the element, font Nimbus Roman Bold, size 18, colour, drawings present); `test_edit_pdf_route_exports_moved_resized_restyled_text` (same element posted to the route; same assertions). Run — PASS expected (these are guards); if either fails, fix in the owning task's files and commit as `fix(...)` with trailer.
- [ ] **Step 2: Changelog**: add a top `## Unreleased` section in the existing style (no version number): added text matches the export, auto-grows, prints curly quotes/dashes/€, full styling + properties panel in both apps, Duplicate, line spacing, border/background, snap guides; Fixed: the three reported bugs (bug 3 marked per Task 4 findings).
- [ ] **Step 3: Full verification**: `venv/Scripts/python.exe -m pytest -q`, `npm --prefix web/frontend test`, `npm --prefix web/frontend run build` — all PASS; record counts.
- [ ] **Step 4: Commit** `docs: changelog for the Edit PDF added-text revamp` (tests committed with Step 1 as `test: end-to-end export checks for moved, resized and restyled added text`).

---

## Bug 3 findings (Task 4, 2026-11-29)

Setup: web dev server (Vite 5173 + backend 8756), viewport 1600×1000, one-page Letter PDF; Run request bodies captured by wrapping `window.fetch`.

- **(a) place → type → size 24 in the draft bar → click away → drag → Run:** payload `size: 24`, moved `x/y`. Not reproduced.
- **(b) reopen → size 36 → Run while the editor is still open:** payload `size: 36`, same position. Not reproduced (blur commits before Run's click).
- **(c) focus leaves the native colour input with no related target** (what a native picker dialog can do): the draft editor commits and unmounts at once (`afterBlurEditorOpen: false`, colour input detached), so a colour chosen in the picker afterwards is lost. A real "style resets" path, but for colour, not size/position.
- **Scale:** the page renders at 1368.8 CSS px for 612 pt (2.237 px/pt), while added text renders at `size` CSS px — the exported text is ~2.24× larger relative to the page than the preview, so it wraps differently and (before Task 2) lost lines past the box. This is the likeliest source of "the output doesn't match what I set".
- Paths (d) double-click after a small drag and (e) undo/redo were not needed beyond the time box; the code they exercise (`textDraft`, `commitTextDraft`) is deleted by Task 6.

Verdict: the reported size/position reset is **unconfirmed**. Guards: Task 5's `reported steps` test; Task 6 must keep an edit session open when focus moves to the properties panel or a native colour input (path c), with a test for it.
