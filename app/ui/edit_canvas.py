import math
import uuid

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetricsF, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QPolygon,
    QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument, QTextFormat, QTextOption,
)
from PySide6.QtWidgets import QTextEdit, QWidget

from app.core.edit_geometry import (
    clamp_move, element_bounds, guides_on_box, polyline_near_point, rect_from_points, rects_intersect,
    shift_box, snap_candidates, snap_edge, snap_move, union_bounds,
)
from app.core.pdf_ops import text_edit_final_sizes
from app.core.text_layout import (
    LINE_HEIGHT_FACTOR, PADDING_PT, derived_height_fraction, layout_text, min_box_width_pt, runs_past_right_edge,
)
from app.ui.widgets import box_to_insets, insets_to_box

_PASTE_OFFSET = 0.03
_MARKER_SIZE = 14
_HANDLE_SIZE = 14
_MIN_TEXT_WIDTH_FRACTION = 0.05
_MIN_TEXT_HEIGHT_FRACTION = 0.03
_MIN_DRAG_FRACTION = 0.02
_WIDTH_PRESETS = {"thin": 1, "medium": 3, "thick": 6}
# Freehand highlighter: a wide, translucent, round-capped stroke (same values
# as the web app's, and the exporter's `opacity` field).
_MARKER_WIDTHS = {"thin": 8, "medium": 14, "thick": 24}
_MARKER_OPACITY = 0.4
# How close (screen px, beyond a stroke's own half-width) the eraser must pass.
_ERASER_RADIUS_PX = 8
# A marquee smaller than this (page fraction, both axes) is a plain click.
_MIN_MARQUEE_FRACTION = 0.005
# How close (screen px) a dragged edge or centre line has to come to a snap line
# to snap to it. Alt held while dragging turns snapping off.
_SNAP_PX = 6
_GUIDE_COLOR = QColor(37, 99, 235)

# Added text (`new_text`): the style a freshly placed box starts with (the same
# defaults as the web app and the export), and the line spacings the layout
# rule allows.
NEW_TEXT_DEFAULTS = {
    "family": "helvetica", "bold": False, "italic": False, "underline": False, "size": 14,
    "color": "#1f2937", "align": "left", "line_spacing": 1.0,
    "border_color": None, "border_width": 1.0, "background_color": None,
}
NEW_TEXT_DEFAULT_WIDTH = 0.25
LINE_SPACINGS = (1.0, 1.15, 1.5, 2.0)
# Metric-compatible stand-ins for the base-14 fonts the export embeds.
_QT_FAMILIES = {"helvetica": "Arial", "times": "Times New Roman", "courier": "Courier New"}
_OFF_PAGE_COLOR = QColor(220, 40, 40)
# The added-text fields whose change can make the widest character wider.
_WIDENING_KEYS = frozenset({"text", "size", "family", "bold", "italic"})


def _min_box_width_fraction(el: dict, page_w_pt: float) -> float:
    """The narrowest an added-text box may be, as a fraction of the page's
    width: core min_box_width_pt (the web app's minBoxWidthPt)."""
    return min_box_width_pt(el.get("text", ""), el["family"], el["bold"], el["italic"], el["size"]) / page_w_pt


def closest_base14_family(font_name) -> str:
    """Port of the web app's closestBase14Family (EditPdfCanvas.jsx:87): the
    core can only draw replacement text in the three base-14 families, so a
    run's detected font is snapped to the nearest one."""
    lowered = (font_name or "").lower()
    if "times" in lowered or "serif" in lowered or "georgia" in lowered:
        return "times"
    if "courier" in lowered or "mono" in lowered or "consolas" in lowered:
        return "courier"
    return "helvetica"


_PDF_SIZE_PROP = QTextFormat.UserProperty + 1  # a segment's TRUE size in PDF points


def _segment_format(segment: dict, px_per_pt: float) -> QTextCharFormat:
    fmt = QTextCharFormat()
    fmt.setFontFamilies([segment["family"]])
    fmt.setFontWeight(QFont.Bold if segment["bold"] else QFont.Normal)
    fmt.setFontItalic(segment["italic"])
    # Display size in pixels (independent of screen DPI); the true PDF-point
    # size rides along as a custom property so the round trip is exact.
    fmt.setProperty(QTextFormat.FontPixelSize, max(1, round(segment["size"] * px_per_pt)))
    fmt.setProperty(_PDF_SIZE_PROP, float(segment["size"]))
    return fmt


def build_segments_document(segments: list[dict], px_per_pt: float) -> QTextDocument:
    """A QTextDocument holding `segments` in order - used both to seed the
    editor and to paint a committed edit, so the two can never disagree."""
    doc = QTextDocument()
    doc.setDocumentMargin(0)
    cursor = QTextCursor(doc)
    for segment in segments:
        cursor.insertText(segment["text"], _segment_format(segment, px_per_pt))
    return doc


def segments_from_document(doc: QTextDocument, default_style: dict) -> list[dict]:
    """Walks the document block-by-block, fragment-by-fragment - each
    QTextFragment is already a maximal run of uniform formatting, i.e. one
    segment - merging any identical neighbours. Blocks (a run is a single
    line, and the editor refuses Return, so this is defensive) are joined by
    one space. An empty document is an intentional erase: one empty segment
    in the run's own default style."""
    segments: list[dict] = []

    def push(text, style):
        if segments and all(segments[-1][k] == style[k] for k in ("family", "bold", "italic", "size")):
            segments[-1]["text"] += text
        else:
            segments.append({"text": text, **style})

    block = doc.begin()
    first = True
    while block.isValid():
        if not first and segments:
            push(" ", {k: segments[-1][k] for k in ("family", "bold", "italic", "size")})
        first = False
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            if frag.isValid():
                fmt = frag.charFormat()
                families = fmt.fontFamilies()
                pdf_size = fmt.property(_PDF_SIZE_PROP)
                push(frag.text(), {
                    "family": closest_base14_family(families[0]) if families else default_style["family"],
                    "bold": fmt.fontWeight() >= QFont.Bold,
                    "italic": fmt.fontItalic(),
                    "size": float(pdf_size) if pdf_size else float(default_style["size"]),
                })
            it += 1
        block = block.next()
    if not segments or all(s["text"] == "" for s in segments):
        return [{"text": "", **{k: default_style[k] for k in ("family", "bold", "italic", "size")}}]
    return segments


def _editor_document_matches(doc: QTextDocument, padding: float, top_margin: float, line_height: float, alignment) -> bool:
    if doc.documentMargin() != padding or doc.rootFrame().frameFormat().topMargin() != top_margin:
        return False
    block = doc.begin()
    while block.isValid():
        fmt = block.blockFormat()
        if (fmt.lineHeightType() != QTextBlockFormat.FixedHeight.value or fmt.lineHeight() != line_height
                or fmt.alignment() != alignment):
            return False
        block = block.next()
    return True


def _format_editor_document(doc: QTextDocument, padding: float, top_margin: float, line_height: float, alignment) -> None:
    """Lays the Add Text editor's document out like the export (padding,
    first-baseline top margin, fixed line height, alignment), keeping it off
    the editor's undo stack as far as Qt allows: Ctrl+Z there must undo the
    typing, not an invisible format change.

    Unchanged, it is left alone (it is refreshed on every keystroke). With
    nothing to undo yet it is applied with undo off (which empties Qt's
    stacks, so only then). A restyle mid-session (size, spacing, alignment)
    does leave a step; _AddTextEdit's Undo skips steps that change no text."""
    if _editor_document_matches(doc, padding, top_margin, line_height, alignment):
        return
    fresh = not doc.isUndoAvailable()
    if fresh:
        doc.setUndoRedoEnabled(False)
    cursor = QTextCursor(doc)
    cursor.beginEditBlock()  # one step, not one per call below
    try:
        doc.setDocumentMargin(padding)
        root = doc.rootFrame()
        frame_format = root.frameFormat()
        frame_format.setTopMargin(top_margin)
        root.setFrameFormat(frame_format)
        block_format = QTextBlockFormat()
        block_format.setLineHeight(line_height, QTextBlockFormat.FixedHeight.value)
        block_format.setAlignment(alignment)
        cursor.select(QTextCursor.Document)
        cursor.mergeBlockFormat(block_format)
    finally:
        cursor.endEditBlock()
        if fresh:
            doc.setUndoRedoEnabled(True)


class _AddTextEdit(QTextEdit):
    """The Add Text editor. Undo (Ctrl+Z and the right-click menu's Undo) goes
    to `on_undo`, which skips the layout-format steps a restyle leaves (see
    _format_editor_document); Qt's own undo would revert such a step, the
    refresh would re-apply it as a new one, and the text would never change.
    Redo needs no such help: redoing a format step lands on the current
    layout, so the refresh adds nothing."""

    def __init__(self, parent, on_undo):
        super().__init__(parent)
        self._on_undo = on_undo

    def keyPressEvent(self, e) -> None:
        if e.matches(QKeySequence.Undo):
            self._on_undo()
            e.accept()
            return
        super().keyPressEvent(e)

    def _build_context_menu(self):
        """Qt's standard menu, with its Undo routed through `on_undo`."""
        menu = self.createStandardContextMenu()
        for action in menu.actions():
            if action.objectName() == "edit-undo":
                action.triggered.disconnect()
                action.triggered.connect(lambda _checked=False: self._on_undo())
        return menu

    def contextMenuEvent(self, e) -> None:
        menu = self._build_context_menu()
        menu.exec(e.globalPos())
        menu.deleteLater()


class _RunTextEdit(QTextEdit):
    """The in-place run editor. A run is a single text span, so line breaks
    are refused outright (verified: without this Return starts a second
    block)."""

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            return
        super().keyPressEvent(e)


class EditElementsModel:
    """Owns the state that must be shared ACROSS every page of an Edit PDF
    session - unlike RedactDialog/SignDialog's fully independent per-page
    widgets, Edit PDF needs one selection, one undo/redo stack, and one
    clipboard slot spanning the whole document, matching the web app's own
    single flat `elements` array (never bucketed per page internally - each
    element dict carries its own "page" field). EditPageWidget instances
    are thin views onto this shared model, one per page.
    """

    def __init__(self):
        self.elements: list[dict] = []
        self.selected_id: str | None = None
        # The Select tool's marquee/group selection. Independent of selected_id:
        # picking one element clears it, and picking a group clears selected_id.
        self.selected_ids: list[str] = []
        self._undo_stack: list[list[dict]] = []
        self._redo_stack: list[list[dict]] = []
        self._clipboard: dict | None = None
        # Caller-managed subscriptions: whoever appends a callback here is
        # responsible for calling remove_listener() before discarding the
        # object that callback is bound to, whenever this model will
        # outlive that object (otherwise _notify() would later call into a
        # deleted C++ widget).
        self.on_change: list = []
        # Per-page text-run data, filled by whoever opens a document (see
        # set_page_text_info). Kept on the model - not on the page widgets -
        # because clamped_translate/nudge need a text_edit's box and the
        # model is the single source of truth for move math.
        self.text_runs: dict[int, list[dict]] = {}
        self.page_info: dict[int, dict] = {}

    def _snapshot(self) -> list[dict]:
        return [dict(e) for e in self.elements]

    def snapshot(self) -> list[dict]:
        """A copy of the elements as they are now, for push_undo() later."""
        return self._snapshot()

    def push_undo(self, snapshot: list[dict]) -> None:
        """Records `snapshot` (taken before an action that has since mutated
        the elements in place) as one undo step, and clears redo."""
        self._undo_stack.append(snapshot)
        self._redo_stack.clear()

    def page_size_pt(self, page: int) -> tuple[float, float] | None:
        """The page's displayed (rotation-applied) size in points, or None
        when it is unknown - added text cannot be laid out without it."""
        info = self.page_info.get(page)
        if not info or not info["width_pt"] or not info["height_pt"]:
            return None
        return (info["width_pt"], info["height_pt"])

    def remove_listener(self, callback) -> None:
        """Unsubscribes a callback previously appended to on_change; a
        no-op if it was never registered (or already removed)."""
        if callback in self.on_change:
            self.on_change.remove(callback)

    def _notify(self) -> None:
        for callback in self.on_change:
            callback()

    def commit(self) -> None:
        """Pushes the CURRENT state onto the undo stack and clears redo -
        call once per discrete action (an add, a delete, a completed
        drag/resize gesture, a paste), never per intermediate mouse-move
        during a drag."""
        self._undo_stack.append(self._snapshot())
        self._redo_stack.clear()

    def add(self, element: dict, record_undo: bool = True) -> str:
        """Adds and selects `element`. With record_undo=False no undo step is
        pushed: an Add Text session records its own when it ends."""
        if record_undo:
            self.commit()
        new_id = str(uuid.uuid4())
        el = dict(element)
        el["id"] = new_id
        self.elements.append(el)
        self.selected_id = new_id
        self._notify()
        return new_id

    def update(self, element_id: str, **changes) -> None:
        """Live in-place mutation with NO commit - used for drag/resize
        feedback while a gesture is in progress. The caller commits once,
        separately, at gesture-end."""
        for el in self.elements:
            if el["id"] == element_id:
                el.update(changes)
                break
        self._notify()

    @staticmethod
    def valid_text_patch(changes: dict) -> dict:
        """`changes` without the values update_text ignores: a size that is not
        a number above 0, or a line spacing the layout does not know."""
        clean = dict(changes)
        if "size" in clean:
            size = clean["size"]
            if not isinstance(size, (int, float)) or isinstance(size, bool) or not math.isfinite(size) or size <= 0:
                clean.pop("size")
        if "line_spacing" in clean and clean["line_spacing"] not in LINE_SPACINGS:
            clean.pop("line_spacing")
        return clean

    def update_text(self, element_id: str, **changes) -> None:
        """Patches an added-text element in place (NO undo step) and derives its
        height again from the layout rule. Invalid values are ignored (see
        valid_text_patch). A change to the text or its font (size, family,
        bold, italic) widens a box left narrower than its widest character
        plus padding - the floor resizing keeps - so one glyph never draws
        past the box's right edge."""
        changes = self.valid_text_patch(changes)
        el = next((e for e in self.elements if e["id"] == element_id), None)
        if el is None:
            return
        el.update(changes)
        if el["type"] == "new_text":
            size = self.page_size_pt(el["page"])
            if size is not None:
                if _WIDENING_KEYS & changes.keys():
                    el["width"] = max(el["width"], _min_box_width_fraction(el, size[0]))
                el["height"] = derived_height_fraction(el, *size)
        self._notify()

    def finish_text_edit(self, element_id: str, snapshot: list[dict]) -> None:
        """Ends an Add Text session that began at `snapshot` (the web app's
        finishTextEdit). A box left empty is removed, with no undo step unless
        it existed before the session; a box that changed (text, style or
        order) is one undo step back to `snapshot`."""
        el = next((e for e in self.elements if e["id"] == element_id), None)
        if el is None:
            return
        before = next((e for e in snapshot if e["id"] == element_id), None)
        if not el.get("text", "").strip():
            self.elements = [e for e in self.elements if e["id"] != element_id]
            if self.selected_id == element_id:
                self.selected_id = None
            self.selected_ids = [i for i in self.selected_ids if i != element_id]
            if before is not None:
                self.push_undo(snapshot)
            self._notify()
            return
        same_order = before is not None and snapshot.index(before) == self.elements.index(el)
        if before is not None and before == el and same_order:
            return
        self.push_undo(snapshot)
        self._notify()

    def remove(self, element_id: str) -> None:
        self.commit()
        self.elements = [e for e in self.elements if e["id"] != element_id]
        if self.selected_id == element_id:
            self.selected_id = None
        if element_id in self.selected_ids:
            self.selected_ids = [i for i in self.selected_ids if i != element_id]
        self._notify()

    def remove_many(self, ids: list[str]) -> None:
        """Removes several elements as ONE undo step (an eraser sweep)."""
        doomed = set(ids)
        if not doomed:
            return
        self.commit()
        self.elements = [e for e in self.elements if e["id"] not in doomed]
        if self.selected_id in doomed:
            self.selected_id = None
        self.selected_ids = [i for i in self.selected_ids if i not in doomed]
        self._notify()

    def select(self, element_id: str | None) -> None:
        self.selected_id = element_id
        if element_id is not None:
            self.selected_ids = []
        self._notify()

    def select_many(self, ids: list[str]) -> None:
        self.selected_ids = list(ids)
        self.selected_id = None
        self._notify()

    def clear_selection(self) -> None:
        self.selected_id = None
        self.selected_ids = []
        self._notify()

    def element_bounds_for(self, el: dict) -> dict | None:
        """Bounds in page fractions, or None for a text_edit whose run hasn't
        loaded (so it can be neither hit by a marquee nor moved)."""
        box = self.text_edit_box(el) if el["type"] == "text_edit" else None
        return element_bounds(el, box)

    def _group_members(self, ids: list[str]) -> list[dict]:
        return [e for e in self.elements if e["id"] in ids and self.element_bounds_for(e) is not None]

    def delete_selected_group(self) -> None:
        """Removes every element of the group selection as ONE undo step."""
        if not self.selected_ids:
            return
        ids = set(self.selected_ids)
        self.commit()
        self.elements = [e for e in self.elements if e["id"] not in ids]
        self.selected_ids = []
        self._notify()

    def _group_changes(self, members: list[dict], dx: float, dy: float) -> dict[str, dict]:
        """{id: coordinate changes} moving every member by the same delta, first
        clamped so the group as a whole stays on the page."""
        bounds = union_bounds([self.element_bounds_for(m) for m in members])
        if bounds is None:
            return {}
        dx, dy = clamp_move(bounds, dx, dy)
        return {m["id"]: self.clamped_translate(m, dx, dy) for m in members}

    def group_changes(self, ids: list[str], dx: float, dy: float, base: list[dict] | None = None) -> dict[str, dict]:
        """What translate_group WOULD change ({id: coordinate changes}), so a
        caller can tell a real move from one clamped to nothing."""
        source = base if base is not None else self.elements
        members = [e for e in source if e["id"] in ids and self.element_bounds_for(e) is not None]
        return self._group_changes(members, dx, dy)

    def translate_group(self, ids: list[str], dx: float, dy: float, base: list[dict] | None = None) -> None:
        """Live-moves the listed elements by (dx, dy) from their `base` positions
        (the pre-gesture snapshot; the current elements if omitted) with NO undo
        step - the caller commits once, before the first change, like a drag."""
        source = base if base is not None else self.elements
        members = [e for e in source if e["id"] in ids and self.element_bounds_for(e) is not None]
        changes = self._group_changes(members, dx, dy)
        for el in self.elements:
            if el["id"] in changes:
                el.update(changes[el["id"]])
        self._notify()

    def nudge_group(self, dx: float, dy: float) -> None:
        """One keypress moves the whole group selection: one undo step."""
        members = self._group_members(self.selected_ids)
        changes = self._group_changes(members, dx, dy)
        if not changes:
            return
        self.commit()
        for el in self.elements:
            if el["id"] in changes:
                el.update(changes[el["id"]])
        self._notify()

    def elements_for_page(self, page: int) -> list[dict]:
        return [e for e in self.elements if e["page"] == page]

    def set_page_text_info(self, page: int, runs: list[dict], rotation: int, width_pt: float, height_pt: float) -> None:
        self.text_runs[page] = list(runs)
        self.page_info[page] = {"rotation": rotation, "width_pt": width_pt, "height_pt": height_pt}

    def find_run(self, page: int, run_index: int) -> dict | None:
        return next((r for r in self.text_runs.get(page, []) if r["index"] == run_index), None)

    def text_edit_for_run(self, page: int, run_index: int) -> dict | None:
        return next(
            (e for e in self.elements if e["type"] == "text_edit" and e["page"] == page and e["run_index"] == run_index),
            None,
        )

    def text_edit_box(self, el: dict) -> dict | None:
        """The box a text_edit occupies, in page fractions - ALWAYS derived
        from its run (a text_edit never stores width/height). Position is
        the element's own x/y once it has been moved, else the run's
        top-left. Once moved on a 90/270 page the core draws the replacement
        upright in displayed space, transposing the (sideways) original
        run's extent - swapped in POINTS, not fractions, so it is exact for
        a non-square page (the web app swaps the fractions)."""
        run = self.find_run(el["page"], el["run_index"])
        if run is None:
            return None
        bbox = run["bbox"]
        width = 1 - bbox["left"] - bbox["right"]
        height = 1 - bbox["top"] - bbox["bottom"]
        moved = el.get("x") is not None and el.get("y") is not None
        info = self.page_info.get(el["page"])
        if moved and info and info["rotation"] in (90, 270):
            w_pt, h_pt = width * info["width_pt"], height * info["height_pt"]
            width, height = h_pt / info["width_pt"], w_pt / info["height_pt"]
            # A long sideways run can transpose to more than the whole page;
            # the box must never claim more than the page it sits on.
            width, height = min(width, 1.0), min(height, 1.0)
        return {
            "x": el["x"] if moved else bbox["left"],
            "y": el["y"] if moved else bbox["top"],
            "width": width,
            "height": height,
        }

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    @property
    def has_selected_element(self) -> bool:
        """A single selection that still points at a live element (Undo can leave
        selected_id behind on purpose, so Redo brings the element back selected)."""
        return any(e["id"] == self.selected_id for e in self.elements)

    @property
    def can_paste(self) -> bool:
        return self._clipboard is not None

    def undo(self) -> None:
        if not self._undo_stack:
            return
        self._redo_stack.append(self._snapshot())
        self.elements = self._undo_stack.pop()
        self._drop_stale_selection()
        self._notify()

    def redo(self) -> None:
        if not self._redo_stack:
            return
        self._undo_stack.append(self._snapshot())
        self.elements = self._redo_stack.pop()
        self._drop_stale_selection()
        self._notify()

    def _drop_stale_selection(self) -> None:
        alive = {e["id"] for e in self.elements}
        self.selected_ids = [i for i in self.selected_ids if i in alive]

    def _shift_for_paste(self, el: dict) -> dict:
        """Per-type paste-offset math, mirroring the web app's own shift()
        helper: translate the WHOLE element by the same delta on each axis
        (never clamp each coordinate independently - that would distort a
        near-edge element), clamped to [0, _PASTE_OFFSET] per axis. Unlike
        _clamped_translate, the delta here is always down-and-right and is
        capped by the room LEFT of the page's bottom-right corner only."""
        shifted = dict(el)
        if el["type"] in ("new_text", "image"):
            room_x = 1 - (el["x"] + el["width"])
            room_y = 1 - (el["y"] + el["height"])
            dx = min(max(room_x, 0), _PASTE_OFFSET)
            dy = min(max(room_y, 0), _PASTE_OFFSET)
            shifted["x"] = el["x"] + dx
            shifted["y"] = el["y"] + dy
        elif el["type"] == "shape":
            room_x = 1 - max(el["x0"], el["x1"])
            room_y = 1 - max(el["y0"], el["y1"])
            dx = min(max(room_x, 0), _PASTE_OFFSET)
            dy = min(max(room_y, 0), _PASTE_OFFSET)
            shifted["x0"] = el["x0"] + dx
            shifted["x1"] = el["x1"] + dx
            shifted["y0"] = el["y0"] + dy
            shifted["y1"] = el["y1"] + dy
        elif el["type"] == "stroke":
            xs = [p["x"] for p in el["points"]]
            ys = [p["y"] for p in el["points"]]
            room_x = 1 - max(xs)
            room_y = 1 - max(ys)
            dx = min(max(room_x, 0), _PASTE_OFFSET)
            dy = min(max(room_y, 0), _PASTE_OFFSET)
            shifted["points"] = [{"x": p["x"] + dx, "y": p["y"] + dy} for p in el["points"]]
        elif el["type"] == "highlight":
            # The stored right/bottom insets ARE the remaining-room
            # quantity directly - unlike every other type, no separate
            # max-corner calculation is needed here at all.
            dx = min(max(el["right"], 0), _PASTE_OFFSET)
            dy = min(max(el["bottom"], 0), _PASTE_OFFSET)
            shifted["left"] = el["left"] + dx
            shifted["right"] = el["right"] - dx
            shifted["top"] = el["top"] + dy
            shifted["bottom"] = el["bottom"] - dy
        return shifted

    def copy(self) -> None:
        if self.selected_id is None:
            return
        for el in self.elements:
            if el["id"] == self.selected_id:
                if el["type"] == "text_edit":
                    return  # a run_index is meaningless anywhere but its own run
                clip = dict(el)
                clip.pop("id", None)
                self._clipboard = clip
                self._notify()  # the toolbar's Paste button enables itself from this
                return

    def cut(self) -> None:
        selected = next((e for e in self.elements if e["id"] == self.selected_id), None)
        if selected is not None and selected["type"] == "text_edit":
            return  # not copyable, so cutting would just destroy it
        self.copy()
        if self.selected_id is not None:
            self.remove(self.selected_id)

    def paste(self) -> str | None:
        if self._clipboard is None:
            return None
        return self.add(self._shift_for_paste(self._clipboard))

    def duplicate(self, ids: list[str], group: bool = False) -> list[str]:
        """Duplicate (Ctrl+D, the panel's button), the web app's
        duplicateSelection: a copy of each listed element, offset like a
        paste, as ONE undo step, then selects the copies (as a group when
        `group`). A text_edit is skipped (its run_index is meaningless
        anywhere but its own run, so copy/paste leaves it out too). Returns
        the new ids; nothing to copy pushes no undo step."""
        sources = [el for i in ids for el in self.elements if el["id"] == i and el["type"] != "text_edit"]
        if not sources:
            return []
        self.commit()
        new_ids = []
        for el in sources:
            copy = self._shift_for_paste(el)
            copy["id"] = str(uuid.uuid4())
            self.elements.append(copy)
            new_ids.append(copy["id"])
        if group:
            self.selected_ids, self.selected_id = list(new_ids), None
        else:
            self.selected_id, self.selected_ids = new_ids[0], []
        self._notify()
        return new_ids

    def reorder(self, element_id: str, direction: str) -> None:
        """direction in {"front","back","forward","backward"}. "forward"/
        "backward" swap with the nearest SAME-PAGE neighbor in that array
        direction, skipping over any other page's elements sitting between
        them - so this is never a silent no-op just because another
        page's element happens to sit adjacent in the flat array.
        "front"/"back" move the element to be the last/first among its own
        page's elements."""
        self.commit()
        idx = next(i for i, e in enumerate(self.elements) if e["id"] == element_id)
        page = self.elements[idx]["page"]
        if direction in ("forward", "backward"):
            step = 1 if direction == "forward" else -1
            j = idx + step
            while 0 <= j < len(self.elements) and self.elements[j]["page"] != page:
                j += step
            if 0 <= j < len(self.elements):
                self.elements[idx], self.elements[j] = self.elements[j], self.elements[idx]
        elif direction == "front":
            el = self.elements.pop(idx)
            insert_at = max([i for i, e in enumerate(self.elements) if e["page"] == page], default=-1) + 1
            self.elements.insert(insert_at, el)
        elif direction == "back":
            el = self.elements.pop(idx)
            insert_at = min([i for i, e in enumerate(self.elements) if e["page"] == page], default=0)
            self.elements.insert(insert_at, el)
        self._notify()

    def clamped_translate(self, el: dict, dx: float, dy: float) -> dict:
        """Returns the coordinate changes that translate the WHOLE of `el`
        by (dx, dy), with that delta first clamped per axis so no part of
        the element can leave the page - mirroring the web app's own
        moveElement(). `el` itself is never mutated.

        THE single source of truth for move math, shared by nudge (a
        keypress) and EditPageWidget's mouse-drag "move" branch, so a drag
        stops at the page edge exactly like a nudge does. That matters
        beyond cosmetics: QPainter silently clips at the widget edge, so
        out-of-page coordinates look fine on screen but make edit_pdf's
        _validate_shape/_validate_stroke/_validate_highlight reject the
        export of the WHOLE document.

        The delta - not each coordinate independently - is what gets
        clamped: clamping coordinates one by one would squash a
        part-way-off-page element instead of sliding it."""
        el_type = el["type"]
        if el_type == "shape":
            x_min, x_max = min(el["x0"], el["x1"]), max(el["x0"], el["x1"])
            y_min, y_max = min(el["y0"], el["y1"]), max(el["y0"], el["y1"])
            clamped_dx = min(max(dx, -x_min), 1 - x_max)
            clamped_dy = min(max(dy, -y_min), 1 - y_max)
            return {
                "x0": el["x0"] + clamped_dx, "x1": el["x1"] + clamped_dx,
                "y0": el["y0"] + clamped_dy, "y1": el["y1"] + clamped_dy,
            }
        if el_type == "stroke":
            xs = [p["x"] for p in el["points"]]
            ys = [p["y"] for p in el["points"]]
            clamped_dx = min(max(dx, -min(xs)), 1 - max(xs))
            clamped_dy = min(max(dy, -min(ys)), 1 - max(ys))
            return {"points": [{"x": p["x"] + clamped_dx, "y": p["y"] + clamped_dy} for p in el["points"]]}
        if el_type == "highlight":
            # The stored insets ARE the available room on each side, so
            # they double as this type's own clamp bounds directly.
            clamped_dx = min(max(dx, -el["left"]), el["right"])
            clamped_dy = min(max(dy, -el["top"]), el["bottom"])
            return {
                "left": el["left"] + clamped_dx, "right": el["right"] - clamped_dx,
                "top": el["top"] + clamped_dy, "bottom": el["bottom"] - clamped_dy,
            }
        if el_type == "text_edit":
            # Box comes from the run; only x/y are ever returned, so a
            # move can never leak width/height onto the stored element.
            box = self.text_edit_box(el)
            if box is None:
                return {}
            return {
                "x": min(max(box["x"] + dx, 0), max(0, 1 - box["width"])),
                "y": min(max(box["y"] + dy, 0), max(0, 1 - box["height"])),
            }
        # new_text / image: x,y is the top-left corner and width/height are
        # stored, so the clamp can be expressed on the coordinates directly.
        # The top/left edge wins (as in the web's moveElement): a box larger
        # than the page stays at 0 instead of going negative.
        return {
            "x": max(min(el["x"] + dx, 1 - el["width"]), 0),
            "y": max(min(el["y"] + dy, 1 - el["height"]), 0),
        }

    def nudge(self, element_id: str, dx: float, dy: float) -> None:
        """A discrete, deliberate action (one keypress = one small move) -
        unlike a mouse drag's many intermediate positions, each nudge call
        commits its own undo step, matching add/remove's own
        commit-before-mutate pattern."""
        el = next((e for e in self.elements if e["id"] == element_id), None)
        if el is None:
            return
        changes = self.clamped_translate(el, dx, dy)
        if not changes:
            return  # nothing to move (e.g. unknown run): no useless undo step
        self.commit()
        el.update(changes)
        self._notify()


class EditPageWidget(QWidget):
    """One page's view onto a shared EditElementsModel - renders that
    page's own filtered elements via QPainter, dispatching by
    element["type"], and translates mouse events into calls on the shared
    model. Hit-test order (topmost-first, matching ImagePlacementWidget's
    proven convention): marker (delete) -> handle(s) (resize) -> body
    (move) -> empty space, which creates a new element of whichever type
    `self.create_mode` currently names. Existing elements of ANY type
    remain selectable/movable/resizable/deletable regardless of which
    creation mode is active - the mode only gates what an empty-space
    click does."""

    run_editor_cursor_moved = Signal()  # the dialog's properties panel listens to keep itself in step
    editor_state_changed = Signal()  # a text or run editor opened or closed

    def __init__(self, model, page_number: int, parent=None, on_image_click=None):
        super().__init__(parent)
        self.model = model
        self.page_number = page_number
        self.page_pixmap = None
        self.create_mode = "new_text"
        self.on_image_click = on_image_click
        # Set by the owning dialog: commits the OTHER pages' open editors so
        # only one editor is ever open across the whole dialog.
        self.commit_other_editors = None
        self.image_cache: dict = {}
        self.rendered_width = 0
        self.render_requested_width = 0  # a picture of this width is already being drawn
        # Edit Text mode: the detected run under the mouse, outlined so you can see
        # what is editable (like the web app).
        self._hover_run: dict | None = None
        self.setMouseTracking(True)
        # Clicking the page must give it the keyboard, or Delete / arrows / Esc
        # would go to whatever else had focus (they bubble up to the dialog).
        self.setFocusPolicy(Qt.ClickFocus)
        self.shape_type = "rectangle"
        self.color = "#ff0000"
        self.width_preset = "medium"
        self.filled = False
        self.px_per_pt = 1.0
        # Draw's sub-tool: "pen" uses color/width_preset, "marker" (the freehand
        # highlighter) uses its own colour and width.
        self.draw_tool = "pen"
        self.marker_color = "#ffd43b"
        self.marker_width_preset = "medium"
        # While the eraser button is held: {"last": point | None, "ids": set}.
        self._erase: dict | None = None
        # Select tool: a marquee being dragged on empty space, and a group move.
        self._marquee: dict | None = None
        self._group_drag: dict | None = None
        self._run_editor: _RunTextEdit | None = None
        self._editing_run: dict | None = None
        self._drag: dict | None = None
        self._create_drag: dict | None = None
        # Snap lines the dragged box sits on, shown only while dragging:
        # [{"axis": "x" | "y", "pos": page fraction}].
        self._snap_guides: list[dict] = []
        self._text_editor: QTextEdit | None = None
        self._editing_element_id: str | None = None
        self._session_snapshot: list[dict] | None = None  # the elements when the text session began
        self._formatting_editor = False  # refresh_text_editor is reformatting the editor
        self._editor_style: str | None = None
        # The style the next placed text box gets (the dialog shares its own
        # session defaults here, set from the properties panel).
        self.new_text_defaults: dict = dict(NEW_TEXT_DEFAULTS)
        self.model.on_change.append(self.update)

    def set_page_size(self, size: QSize) -> None:
        """Sizes the page (logical px) without needing its picture yet, so a big
        document can be laid out at once and its pages drawn only as they come
        into view. Element coordinates are fractions, so they follow any size."""
        self.setFixedSize(size)
        info = self.model.page_info.get(self.page_number)
        if info and info["width_pt"]:
            self.px_per_pt = size.width() / info["width_pt"]
        self.refresh_text_editor()  # an open Add Text editor follows the zoom
        self.update()

    def attach_pixmap(self, pixmap) -> None:
        """Shows a rendered picture at the page's current size (no resize)."""
        self.page_pixmap = pixmap
        self.rendered_width = self.width()
        self.update()

    def release_pixmap(self) -> None:
        """Drops the picture (a far-off page's memory, or one rendered at a stale
        zoom); the page keeps its size and shows blank white until redrawn."""
        self.page_pixmap = None
        self.rendered_width = 0
        self.render_requested_width = 0
        self.update()

    @property
    def has_pixmap(self) -> bool:
        return self.page_pixmap is not None

    def set_page_pixmap(self, pixmap) -> None:
        self.page_pixmap = pixmap
        self.set_page_size(pixmap.deviceIndependentSize().toSize())
        self.rendered_width = self.width()

    def _elements(self) -> list[dict]:
        return self.model.elements_for_page(self.page_number)

    def _point_from_pos(self, pos) -> tuple[float, float] | None:
        if self.width() == 0 or self.height() == 0:
            return None
        x = min(max(pos.x() / self.width(), 0), 1)
        y = min(max(pos.y() / self.height(), 0), 1)
        return (x, y)

    def _element_rect_px(self, el: dict) -> QRect:
        t = el.get("type")
        if t == "text_edit":
            box = self.model.text_edit_box(el)
            if box is None:
                return QRect()
            x0, y0, x1, y1 = box["x"], box["y"], box["x"] + box["width"], box["y"] + box["height"]
        elif t == "shape":
            x0, x1 = sorted((el["x0"], el["x1"]))
            y0, y1 = sorted((el["y0"], el["y1"]))
        elif t == "stroke":
            xs = [p["x"] for p in el["points"]]
            ys = [p["y"] for p in el["points"]]
            x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        elif t == "highlight":
            box = insets_to_box({"top": el["top"], "left": el["left"], "right": el["right"], "bottom": el["bottom"]})
            x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]
        else:
            x0, y0 = el["x"], el["y"]
            x1, y1 = el["x"] + el["width"], el["y"] + el["height"]
        px0, py0 = x0 * self.width(), y0 * self.height()
        px1, py1 = x1 * self.width(), y1 * self.height()
        return QRect(int(px0), int(py0), int(px1 - px0), int(py1 - py0))

    def _corner_size(self, rect: QRect) -> int:
        # Same clamp ImagePlacementWidget._corner_size uses (deliberately
        # duplicated - these two widgets share no base class). QRect's
        # bottom()/right() are inclusive (bottom() == top() + height() - 1),
        # so a marker anchored at the top and a handle anchored at the
        # bottom, each sized height()//2, would share one row right where
        # they meet. Halving (height() - 1) instead keeps them strictly
        # apart. Without this, a minimum-sized element's marker rect
        # swallows the resize handle's centre and - since markers are
        # hit-tested first - a click meant to resize deletes instead.
        return max(6, min(_MARKER_SIZE, _HANDLE_SIZE, (rect.height() - 1) // 2, (rect.width() - 1) // 2))

    def _marker_rect(self, el: dict) -> QRect:
        rect = self._element_rect_px(el)
        size = self._corner_size(rect)
        return QRect(rect.right() - size, rect.top(), size, size)

    def _resize_handles(self, el: dict) -> dict:
        """One width-only handle, mid right edge, for new_text (its height
        always follows the layout). One bottom-right handle for shape
        (drags x1,y1 directly - see mouseMoveEvent) and for highlight
        (drags the right/bottom insets only, keeping left/top pinned).
        None at all for stroke, whose freehand points have no meaningful
        resize gesture. Three for image: a corner (aspect-locked uniform
        scale, matching
        ImagePlacementWidget's existing formula exactly), plus independent
        width-only and height-only handles (mid-right / mid-bottom edges)
        that deliberately allow aspect distortion, matching the web app's
        own three-handle image behavior (_apply_image's own
        keep_proportion=False trusts whatever box the editor produced)."""
        rect = self._element_rect_px(el)
        size = self._corner_size(rect)
        if el["type"] == "new_text":
            # Centred on the right edge, but never up into the delete marker
            # (top-right corner) on a short box: _corner_size keeps two
            # handle heights inside the box, so it still fits below it.
            top = max(rect.top() + rect.height() // 2 - size // 2, rect.top() + size)
            return {"width": QRect(rect.right() - size, top, size, size)}
        if el["type"] in ("shape", "highlight"):
            return {"corner": QRect(rect.right() - size, rect.bottom() - size, size, size)}
        if el["type"] == "image":
            mid_x = rect.left() + rect.width() // 2
            mid_y = rect.top() + rect.height() // 2
            return {
                "corner": QRect(rect.right() - size, rect.bottom() - size, size, size),
                "width": QRect(rect.right() - size, mid_y - size // 2, size, size),
                "height": QRect(mid_x - size // 2, rect.bottom() - size, size, size),
            }
        return {}

    def _qfont_for(self, el: dict) -> QFont:
        font = QFont(_QT_FAMILIES.get(el["family"], "Arial"))
        # el["size"] is in PDF points; the thumbnail is px_per_pt pixels per
        # point (1.0 when the page size is unknown), so size in pixels - not
        # in screen points, which would depend on the display's DPI.
        font.setPixelSize(max(1, round(el["size"] * self.px_per_pt)))
        font.setBold(el["bold"])
        font.setItalic(el["italic"])
        font.setUnderline(el["underline"])
        font.setKerning(False)  # the layout rule sums plain character widths
        return font

    def _new_text_layout(self, el: dict) -> dict:
        """The export's layout of an added-text box (points, box-relative)."""
        size = self.model.page_size_pt(el["page"])
        page_w_pt = size[0] if size is not None else self.width() / self.px_per_pt
        return layout_text(
            el["text"], el["family"], el["bold"], el["italic"], el["size"],
            el.get("line_spacing", 1.0), el["width"] * page_w_pt, el.get("align", "left"),
        )

    def new_text_line_origins_px(self, el: dict, layout: dict | None = None) -> list[QPointF]:
        """Where each laid-out line's baseline starts, in widget pixels."""
        layout = layout or self._new_text_layout(el)
        left, top = el["x"] * self.width(), el["y"] * self.height()
        s = self.px_per_pt
        return [QPointF(left + line["x"] * s, top + line["baseline"] * s) for line in layout["lines"]]

    def _run_bbox_rect_px(self, run: dict) -> QRect:
        b = run["bbox"]
        x0, y0 = b["left"] * self.width(), b["top"] * self.height()
        x1, y1 = (1 - b["right"]) * self.width(), (1 - b["bottom"]) * self.height()
        return QRect(int(x0), int(y0), int(x1 - x0), int(y1 - y0))

    def _run_at(self, pos) -> dict | None:
        """The detected run under `pos`, topmost (last) first."""
        for run in reversed(self.model.text_runs.get(self.page_number, [])):
            if self._run_bbox_rect_px(run).contains(pos):
                return run
        return None

    @staticmethod
    def _run_default_style(run: dict) -> dict:
        return {"family": closest_base14_family(run["font"]), "bold": run["bold"],
                "italic": run["italic"], "size": float(run["size"])}

    def mousePressEvent(self, e) -> None:
        # Every gesture this widget understands is a LEFT-button one, and
        # this guard runs before anything else (including the text-editor
        # commit and all hit-testing) so a non-left button is inert: a
        # right-click must not delete an element via its marker, must not
        # start a drag-to-create, and - crucially - must not re-arm
        # _create_drag partway through a freehand stroke, which silently
        # threw away everything drawn so far.
        if e.button() != Qt.LeftButton:
            return
        self.setFocus()
        # Whether an Add Text session (on any page) was open when this press
        # arrived: the press then only ends it and never also places a new box
        # (the web app's shouldPlaceNewText).
        ended_text_session = self._text_editor is not None
        # THE commit path for an open text draft in the real running app:
        # clicking anywhere else on the page finishes whatever is being
        # typed, before any hit-testing runs (so the click itself then
        # acts on the post-commit element list). Without this, a typed
        # draft is silently discarded and _text_editor never returns to
        # None - which would also leave EditPdfDialog._any_text_editor_open
        # stuck True, disabling every shortcut for the rest of the session.
        ended_text_session = self._commit_others() or ended_text_session
        self.commit_open_editors()
        pos = e.position().toPoint()
        elements = self._elements()
        if self.create_mode in ("stroke", "eraser"):
            # Drawing and erasing work anywhere on the page, including on top of
            # existing elements: a press here never selects, moves or resizes
            # one (matching the web app).
            point = self._point_from_pos(pos)
            if point is None:
                return
            if self.create_mode == "eraser":
                self._erase = {"last": None, "ids": set()}
                self._erase_at(point)
            elif self._create_drag is None:
                self._create_drag = {"start": point, "current": point, "points": [point]}
            return
        if self.create_mode == "select" and self.model.selected_ids:
            group = self._group_rect_px()
            if group is not None and group.contains(pos):
                ids = list(self.model.selected_ids)
                base = [dict(e) for e in self.model.elements]
                self._group_drag = {
                    "start": self._point_from_pos(pos),
                    "ids": ids,
                    "base": base,
                    "committed": False,
                    "box": union_bounds([b for b in (self.model.element_bounds_for(m) for m in base if m["id"] in ids) if b is not None]),
                    "snap": self._snap_setup(ids),
                }
                return
        for i in reversed(range(len(elements))):
            el = elements[i]
            # The marker is only DRAWN for the selected element (every type),
            # so it must only be clickable then; otherwise it is an invisible
            # delete hotspot.
            if self.model.selected_id != el["id"]:
                continue
            if self._marker_rect(el).contains(pos):
                self.model.remove(el["id"])
                return
        for i in reversed(range(len(elements))):
            el = elements[i]
            # Handles are only DRAWN for the selected element, so they must
            # only be live then; otherwise a click meant to select an
            # element near its corner would silently resize it.
            if self.model.selected_id != el["id"]:
                continue
            for handle_name, rect in self._resize_handles(el).items():
                if rect.contains(pos):
                    point = self._point_from_pos(pos)
                    self.model.select(el["id"])
                    self._drag = {"mode": f"resize-{handle_name}", "id": el["id"], "start": point, "start_element": dict(el), "committed": False,
                                  "snap": self._snap_setup([el["id"]])}
                    return
        for i in reversed(range(len(elements))):
            el = elements[i]
            if el["type"] == "stroke" and self.create_mode != "select":
                continue  # drawings are only selectable with the Select tool
            hit_rect = self._element_rect_px(el)
            if el["type"] in ("shape", "stroke"):
                # EVERY shape and stroke bbox is inflated, by at least 6px
                # on each side: the degenerate case is a horizontal/vertical
                # line or arrow, whose zero-height/zero-width bbox
                # QRect.contains() could never match for a real
                # (integer-rounded) click point, but a thin diagonal line or
                # freehand stroke is just as hard to hit exactly, so the
                # margin is applied unconditionally (and grows with the
                # stroke's own drawn width).
                margin = max(6, el["width"] * self.px_per_pt)
                hit_rect = hit_rect.adjusted(-margin, -margin, margin, margin)
            if hit_rect.contains(pos):
                point = self._point_from_pos(pos)
                self.model.select(el["id"])
                self._drag = {"mode": "move", "id": el["id"], "start": point, "start_element": dict(el), "committed": False,
                              "snap": self._snap_setup([el["id"]]), "start_box": self.model.element_bounds_for(el)}
                return
        point = self._point_from_pos(pos)
        if point is None:
            return
        if self.create_mode == "select":
            self.model.clear_selection()
            self._marquee = {"start": point, "current": point}
            self.update()
        elif self.create_mode == "new_text":
            if not ended_text_session:
                self._open_text_editor_for_new(point)
        elif self.create_mode == "image" and self.on_image_click is not None:
            self.on_image_click(point)
        elif self.create_mode in ("shape", "stroke", "highlight") and self._create_drag is None:
            # Never re-arm an already-running gesture: a second press
            # arriving mid-drag would reset it to the new press position
            # and discard the in-progress element.
            self._create_drag = {"start": point, "current": point, "points": [point]}

    def create_image_at(self, x: float, y: float, image_path: str) -> str:
        pixmap = self.image_cache.get(image_path)
        if pixmap is None:
            pixmap = QPixmap(image_path)
            self.image_cache[image_path] = pixmap
        sig_w, sig_h = pixmap.width(), pixmap.height()
        width = 0.25
        height = min(0.9, width * (sig_h / sig_w))
        box_x = min(max(x - width / 2, 0), 1 - width)
        box_y = min(max(y - height / 2, 0), 1 - height)
        return self.model.add({
            "page": self.page_number, "type": "image",
            "x": box_x, "y": box_y, "width": width, "height": height,
            "file_id": image_path,
        })

    def mouseDoubleClickEvent(self, e) -> None:
        if e.button() != Qt.LeftButton:
            return
        pos = e.position().toPoint()
        for el in reversed(self._elements()):
            if el["type"] == "new_text" and self._element_rect_px(el).contains(pos):
                self._drag = None
                self._open_text_editor_for_existing(el)
                return
            if el["type"] == "text_edit" and self.create_mode == "text" and self._element_rect_px(el).contains(pos):
                run = self.model.find_run(self.page_number, el["run_index"])
                if run is not None:
                    self._drag = None
                    self.open_run_editor(run)
                return
        if self.create_mode == "text":
            run = self._run_at(pos)
            if run is not None:
                self._drag = None
                self.open_run_editor(run)

    def _apply_drag(self, **changes) -> None:
        """Applies one intermediate position of the in-progress gesture,
        committing an undo step LAZILY: on the first move that genuinely
        changes the element, and never afterwards. That single commit runs
        before that first mutation, so - exactly like add/remove/nudge/
        reorder - the snapshot it pushes is the PRE-gesture state and an
        undo after the drag really does put the element back. Committing at
        gesture-END instead would snapshot the already-mutated element,
        making undo pop the state it already has (a silent no-op), and
        committing unconditionally at gesture-START would let a plain
        zero-movement click-to-select push a junk undo step and wipe the
        redo stack."""
        current = next((el for el in self.model.elements if el["id"] == self._drag["id"]), None)
        if current is None:
            return
        if all(current.get(k) == v for k, v in changes.items()):
            return  # nothing actually moved yet
        if not self._drag["committed"]:
            self.model.commit()
            self._drag["committed"] = True
        self.model.update(self._drag["id"], **changes)

    def _erase_at(self, point: tuple[float, float]) -> None:
        """Marks every stroke the eraser touched. A fast drag delivers sparse
        mouse events, so the whole segment since the last event is tested, not
        just its endpoint, or thin lines would be skipped."""
        last = self._erase["last"] or point
        self._erase["last"] = point
        w, h = self.width(), self.height()
        length_px = math.hypot((point[0] - last[0]) * w, (point[1] - last[1]) * h)
        steps = max(1, math.ceil(length_px / 4))
        samples = [
            (last[0] + (point[0] - last[0]) * i / steps, last[1] + (point[1] - last[1]) * i / steps)
            for i in range(steps + 1)
        ]
        for el in self._elements():
            if el["type"] != "stroke" or el["id"] in self._erase["ids"]:
                continue
            radius = _ERASER_RADIUS_PX + max(1.0, el["width"] * self.px_per_pt) / 2
            if any(polyline_near_point(el["points"], s, radius, w, h) for s in samples):
                self._erase["ids"].add(el["id"])
        self.update()

    def _group_rect_px(self) -> QRect | None:
        """The box around this page's group-selected elements (a little padded
        so a lone horizontal line, whose box has no height, is still hittable)."""
        members = [el for el in self._elements() if el["id"] in self.model.selected_ids]
        bounds = union_bounds([b for b in (self.model.element_bounds_for(m) for m in members) if b is not None])
        if bounds is None:
            return None
        w, h = self.width(), self.height()
        rect = QRect(
            int(bounds["left"] * w), int(bounds["top"] * h),
            int((bounds["right"] - bounds["left"]) * w), int((bounds["bottom"] - bounds["top"]) * h),
        )
        return rect.adjusted(-6, -6, 6, 6)

    def _snap_setup(self, exclude_ids: list[str]) -> dict:
        """Snap lines and per-axis tolerances (page fractions) for a mouse drag
        on this page, ignoring the dragged elements; computed once per drag."""
        w, h = self.width(), self.height()
        return {
            "candidates": snap_candidates(self._elements(), exclude_ids, self.model.element_bounds_for),
            "tol": {"x": _SNAP_PX / w if w else 0, "y": _SNAP_PX / h if h else 0},
        }

    @staticmethod
    def _snapped_move(box: dict | None, dx: float, dy: float, snap: dict, snapping: bool) -> tuple[float, float, list[dict]]:
        """(dx, dy, guides): the move clamped so `box` stays on the page, then
        snapped where the clamp puts it and clamped again."""
        if box is None:
            return dx, dy, []
        dx, dy = clamp_move(box, dx, dy)
        if not snapping:
            return dx, dy, []
        s = snap_move(shift_box(box, dx, dy), snap["candidates"], snap["tol"]["x"], snap["tol"]["y"])
        dx, dy = clamp_move(box, dx + s["dx"], dy + s["dy"])
        return dx, dy, s["guides"]

    @staticmethod
    def _snap_axis(snap: dict, axis: str, value: float, snapping: bool) -> tuple[float, list[dict]]:
        """(value, guides): one moving edge of a resize, snapped."""
        if not snapping:
            return value, []
        value, guide = snap_edge(value, snap["candidates"][axis], snap["tol"][axis])
        return value, ([{"axis": axis, "pos": guide["pos"]}] if guide is not None else [])

    def _show_snap_guides(self, guides: list[dict], box: dict | None) -> None:
        kept = guides_on_box(guides, box)
        if kept != self._snap_guides:
            self._snap_guides = kept
            self.update()

    def _move_group_drag(self, point: tuple[float, float], snapping: bool = True) -> None:
        drag = self._group_drag
        dx, dy = point[0] - drag["start"][0], point[1] - drag["start"][1]
        dx, dy, guides = self._snapped_move(drag["box"], dx, dy, drag["snap"], snapping)
        self._show_snap_guides(guides, drag["box"] and shift_box(drag["box"], dx, dy))
        changes = self.model.group_changes(drag["ids"], dx, dy, drag["base"])
        current = {el["id"]: el for el in self.model.elements}
        if all(all(current[i].get(k) == v for k, v in ch.items()) for i, ch in changes.items()):
            return  # nothing actually moved (yet, or clamped to nothing)
        if not drag["committed"]:
            # Lazily, before the first real change, so Undo puts the whole group
            # back and a plain click on the group pushes no junk undo step.
            self.model.commit()
            drag["committed"] = True
        self.model.translate_group(drag["ids"], dx, dy, drag["base"])

    def _finish_marquee(self) -> None:
        marquee, self._marquee = self._marquee, None
        box = rect_from_points(marquee["start"], marquee["current"])
        self.update()
        if box["right"] - box["left"] < _MIN_MARQUEE_FRACTION and box["bottom"] - box["top"] < _MIN_MARQUEE_FRACTION:
            return  # a click on empty space just deselects (done when it began)
        picked = []
        for el in self._elements():
            bounds = self.model.element_bounds_for(el)
            if bounds is not None and rects_intersect(bounds, box):
                picked.append(el["id"])
        self.model.select_many(picked)

    def _update_hover(self, pos) -> None:
        run = None
        if self.create_mode == "text" and self._run_editor is None and self._drag is None:
            run = self._run_at(pos)
        if run is not self._hover_run:
            self._hover_run = run
            self.setCursor(Qt.PointingHandCursor if run is not None else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, e) -> None:
        if self._hover_run is not None:
            self._hover_run = None
            self.setCursor(Qt.ArrowCursor)
            self.update()
        super().leaveEvent(e)

    def mouseMoveEvent(self, e) -> None:
        self._update_hover(e.position().toPoint())
        if self._group_drag is not None:
            point = self._point_from_pos(e.position().toPoint())
            if point is not None:
                self._move_group_drag(point, snapping=not (e.modifiers() & Qt.AltModifier))
            return
        if self._marquee is not None:
            point = self._point_from_pos(e.position().toPoint())
            if point is not None:
                self._marquee["current"] = point
                self.update()
            return
        if self._erase is not None:
            point = self._point_from_pos(e.position().toPoint())
            if point is not None:
                self._erase_at(point)
            return
        if self._create_drag is not None:
            point = self._point_from_pos(e.position().toPoint())
            if point is not None:
                self._create_drag["current"] = point
                self._create_drag["points"].append(point)
                self.update()
            return
        if self._drag is None:
            return
        point = self._point_from_pos(e.position().toPoint())
        if point is None:
            return
        dx = point[0] - self._drag["start"][0]
        dy = point[1] - self._drag["start"][1]
        sp = self._drag["start_element"]
        snap = self._drag["snap"]
        # Mouse drags snap (Alt turns it off); only the edges a gesture moves
        # snap, and a guide shows only while the box still lies on it.
        snapping = not (e.modifiers() & Qt.AltModifier)
        guides: list[dict] = []
        if self._drag["mode"] == "move":
            # Always translated from the PRE-gesture snapshot by the drag's
            # total delta (never incrementally), so re-clamping on every
            # intermediate move is stable: dragging past the edge and back
            # returns the element to where the cursor actually is.
            dx, dy, guides = self._snapped_move(self._drag["start_box"], dx, dy, snap, snapping)
            changes = self.model.clamped_translate(sp, dx, dy)
            unmoved = False
            if sp["type"] == "text_edit" and sp.get("x") is None:
                box = self.model.text_edit_box(sp)
                # Clamped to exactly where it already is: no move.
                unmoved = box is not None and changes.get("x") == box["x"] and changes.get("y") == box["y"]
            if not unmoved:
                self._apply_drag(**changes)
        elif self._drag["mode"] == "resize-corner":
            if sp["type"] == "shape":
                x1, gx = self._snap_axis(snap, "x", sp["x1"] + dx, snapping)
                y1, gy = self._snap_axis(snap, "y", sp["y1"] + dy, snapping)
                guides = gx + gy
                self._apply_drag(x1=min(max(x1, 0), 1), y1=min(max(y1, 0), 1))
            elif sp["type"] == "highlight":
                box = insets_to_box({"top": sp["top"], "left": sp["left"], "right": sp["right"], "bottom": sp["bottom"]})
                x1, gx = self._snap_axis(snap, "x", box["x1"] + dx, snapping)
                y1, gy = self._snap_axis(snap, "y", box["y1"] + dy, snapping)
                guides = gx + gy
                new_x1 = min(max(x1, box["x0"] + _MIN_DRAG_FRACTION), 1)
                new_y1 = min(max(y1, box["y0"] + _MIN_DRAG_FRACTION), 1)
                self._apply_drag(right=1 - new_x1, bottom=1 - new_y1)
            elif sp["type"] == "image":
                aspect = sp["height"] / sp["width"]
                width_cap = min(1 - sp["x"], (1 - sp["y"]) / aspect)
                desired = sp["width"] + dx
                if snapping:
                    # Width and height move together, so snap whichever of the
                    # right and bottom edges is nearer its line (in screen px).
                    right, bottom = sp["x"] + desired, sp["y"] + desired * aspect
                    vx, gx = self._snap_axis(snap, "x", right, snapping)
                    vy, gy = self._snap_axis(snap, "y", bottom, snapping)

                    def off(value, edge, found, tol):
                        # How far the snap moved the edge, in tolerances (a
                        # zero tolerance only ever snaps an edge already on a line).
                        if not found:
                            return math.inf
                        return abs(value - edge) / tol if tol else 0.0

                    off_x = off(vx, right, gx, snap["tol"]["x"])
                    off_y = off(vy, bottom, gy, snap["tol"]["y"])
                    if gx and off_x <= off_y:
                        desired, guides = vx - sp["x"], gx
                    elif gy:
                        desired, guides = (vy - sp["y"]) / aspect, gy
                width = max(_MIN_TEXT_WIDTH_FRACTION, min(desired, width_cap))
                height = width * aspect
                self._apply_drag(width=width, height=height)
        elif self._drag["mode"] == "resize-width" and sp["type"] == "new_text":
            # Width only; the height follows from the layout, as in the export.
            page_size = self.model.page_size_pt(sp["page"])
            min_width = _min_box_width_fraction(sp, page_size[0]) if page_size else _MIN_TEXT_WIDTH_FRACTION
            right, guides = self._snap_axis(snap, "x", sp["x"] + sp["width"] + dx, snapping)
            # The floor is outermost: a box with too little room left keeps its
            # minimum width (and stays flagged) instead of being capped at the
            # page edge below it, where Run would still refuse it unflagged.
            width = max(min_width, min(right - sp["x"], 1 - sp["x"]))
            changes = {"width": width}
            if page_size:
                changes["height"] = derived_height_fraction({**sp, "width": width}, *page_size)
            self._apply_drag(**changes)
        elif self._drag["mode"] == "resize-width":
            right, guides = self._snap_axis(snap, "x", sp["x"] + sp["width"] + dx, snapping)
            width = max(_MIN_TEXT_WIDTH_FRACTION, min(right - sp["x"], 1 - sp["x"]))
            self._apply_drag(width=width)
        elif self._drag["mode"] == "resize-height":
            bottom, guides = self._snap_axis(snap, "y", sp["y"] + sp["height"] + dy, snapping)
            height = max(_MIN_TEXT_HEIGHT_FRACTION, min(bottom - sp["y"], 1 - sp["y"]))
            self._apply_drag(height=height)
        current = next((el for el in self.model.elements if el["id"] == self._drag["id"]), None)
        self._show_snap_guides(guides, self.model.element_bounds_for(current) if current is not None else None)

    def mouseReleaseEvent(self, e) -> None:
        # Mirrors mousePressEvent's left-button guard: only the button that
        # can START a gesture may end one, so releasing a second button
        # mid-stroke neither commits nor cancels what is being drawn.
        if e.button() != Qt.LeftButton:
            return
        self._show_snap_guides([], None)  # guides show only while dragging
        if self._group_drag is not None:
            self._group_drag = None  # the single undo step was pushed on the first real move
            return
        if self._marquee is not None:
            self._finish_marquee()
            return
        if self._erase is not None:
            ids = list(self._erase["ids"])
            self._erase = None
            self.model.remove_many(ids)  # one undo step for the whole sweep
            self.update()
            return
        if self._create_drag is not None:
            drag = self._create_drag
            self._create_drag = None
            self._finish_create_drag(drag)
            self.update()
            return
        # Deliberately commits NOTHING: _apply_drag already pushed this
        # gesture's single undo step, pre-mutation, the moment the gesture
        # first changed anything - and a gesture that changed nothing (the
        # plain click-to-select mousePressEvent also arms a drag for) must
        # not push one at all.
        self._drag = None

    def _finish_create_drag(self, drag: dict) -> str | None:
        """Dispatches a completed drag-to-create gesture by self.create_mode
        into the appropriate new element, or discards it if it didn't clear
        that type's own minimum-size/extent gate. Each gate matches the web
        app's own EditPdfCanvas.jsx rule for that type, and they genuinely
        differ: a rectangle/ellipse or a highlight needs BOTH axes to clear
        _MIN_DRAG_FRACTION, a line/arrow needs EITHER axis, and a freehand
        stroke is discarded only when BOTH axes of its whole extent fall
        below it (so a deliberate near-straight line survives)."""
        x0, y0 = drag["start"]
        x1, y1 = drag["current"]
        if self.create_mode == "shape":
            if self.shape_type in ("rectangle", "ellipse"):
                ok = abs(x1 - x0) >= _MIN_DRAG_FRACTION and abs(y1 - y0) >= _MIN_DRAG_FRACTION
            else:
                ok = abs(x1 - x0) >= _MIN_DRAG_FRACTION or abs(y1 - y0) >= _MIN_DRAG_FRACTION
            if not ok:
                return None
            filled = self.filled if self.shape_type in ("rectangle", "ellipse") else False
            return self.model.add({
                "page": self.page_number, "type": "shape", "shape": self.shape_type,
                "x0": x0, "y0": y0, "x1": x1, "y1": y1,
                "color": self.color, "width": _WIDTH_PRESETS[self.width_preset], "filled": filled,
            })
        elif self.create_mode == "stroke":
            # Any press-and-release makes a mark, however short: a lone point
            # is a dot. (The old two-point / 2%-extent gate threw away short
            # lines, which is exactly what the web app fixed.)
            pts = drag["points"]
            if not pts:
                return None
            marker = self.draw_tool == "marker"
            stroke = {
                "page": self.page_number, "type": "stroke",
                "points": [{"x": x, "y": y} for x, y in pts],
                "color": self.marker_color if marker else self.color,
                "width": _MARKER_WIDTHS[self.marker_width_preset] if marker else _WIDTH_PRESETS[self.width_preset],
            }
            if marker:
                stroke["opacity"] = _MARKER_OPACITY
            new_id = self.model.add(stroke)
            self.model.clear_selection()  # drawings are only selectable with Select
            return new_id
        elif self.create_mode == "highlight":
            sx0, sx1 = sorted((x0, x1))
            sy0, sy1 = sorted((y0, y1))
            if (sx1 - sx0) < _MIN_DRAG_FRACTION or (sy1 - sy0) < _MIN_DRAG_FRACTION:
                return None
            insets = box_to_insets({"x0": sx0, "y0": sy0, "x1": sx1, "y1": sy1})
            return self.model.add({"page": self.page_number, "type": "highlight", "color": self.color, **insets})
        return None

    def _paint_create_preview(self, painter: QPainter) -> None:
        """Renders the in-progress drag-to-create gesture directly from
        local widget state - deliberately never touches the model, so
        there is nothing to undo/commit if the drag is abandoned (e.g.
        released below the minimum threshold)."""
        if self._create_drag is None:
            return
        if self.create_mode == "shape":
            filled = self.filled if self.shape_type in ("rectangle", "ellipse") else False
            preview = {
                "type": "shape", "shape": self.shape_type,
                "x0": self._create_drag["start"][0], "y0": self._create_drag["start"][1],
                "x1": self._create_drag["current"][0], "y1": self._create_drag["current"][1],
                "color": self.color, "width": _WIDTH_PRESETS[self.width_preset], "filled": filled,
            }
            self._paint_shape(painter, preview)
        elif self.create_mode == "stroke":
            marker = self.draw_tool == "marker"
            preview = {
                "points": [{"x": x, "y": y} for x, y in self._create_drag["points"]],
                "color": self.marker_color if marker else self.color,
                "width": _MARKER_WIDTHS[self.marker_width_preset] if marker else _WIDTH_PRESETS[self.width_preset],
            }
            if marker:
                preview["opacity"] = _MARKER_OPACITY
            self._paint_stroke(painter, preview)
        elif self.create_mode == "highlight":
            sx0, sx1 = sorted((self._create_drag["start"][0], self._create_drag["current"][0]))
            sy0, sy1 = sorted((self._create_drag["start"][1], self._create_drag["current"][1]))
            insets = box_to_insets({"x0": sx0, "y0": sy0, "x1": sx1, "y1": sy1})
            preview = {"color": self.color, **insets}
            self._paint_highlight(painter, preview)

    def _commit_others(self) -> bool:
        """Commits the other pages' editors; True if one of them was an open
        Add Text session."""
        if self.commit_other_editors is None:
            return False
        return bool(self.commit_other_editors())

    def _open_text_editor_for_new(self, point: tuple[float, float]) -> None:
        """Places a new text box at `point` in the model straight away (no undo
        step yet) and opens the editor on it: typing and the properties panel
        change that element in place, and the session's single undo step is
        recorded when it ends. Ignored while the page's size is unknown."""
        size = self.model.page_size_pt(self.page_number)
        if size is None:
            return
        self._commit_others()
        self.commit_open_editors()
        el = {
            "page": self.page_number, "type": "new_text", **NEW_TEXT_DEFAULTS, **self.new_text_defaults,
            "text": "", "width": NEW_TEXT_DEFAULT_WIDTH, "x": 0.0, "y": 0.0, "height": 0.0,
        }
        el["height"] = derived_height_fraction(el, *size)
        el["x"] = min(max(point[0] - el["width"] / 2, 0), max(0, 1 - el["width"]))
        el["y"] = min(max(point[1] - el["height"] / 2, 0), max(0, 1 - el["height"]))
        snapshot = self.model.snapshot()
        new_id = self.model.add(el, record_undo=False)
        self._show_text_editor(new_id, snapshot)

    def _open_text_editor_for_existing(self, el: dict) -> None:
        self._commit_others()
        self.commit_open_editors()
        if not any(e["id"] == el["id"] for e in self.model.elements):
            return
        self._show_text_editor(el["id"], self.model.snapshot())

    def editing_text_element(self) -> dict | None:
        """The added-text element the open editor is typing into, if any."""
        if self._text_editor is None:
            return None
        return next((e for e in self.model.elements if e["id"] == self._editing_element_id), None)

    def _show_text_editor(self, element_id: str, snapshot: list[dict]) -> None:
        el = next(e for e in self.model.elements if e["id"] == element_id)
        editor = _AddTextEdit(self, self._undo_text_editor)
        # Laid out like the export: no frame or scroll bars, wrapped at the
        # box's width (breaking an over-long word), padding as the document
        # margin and a fixed line height (refresh_text_editor).
        editor.setFrameShape(QTextEdit.NoFrame)
        editor.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        editor.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        editor.setLineWrapMode(QTextEdit.WidgetWidth)
        editor.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        editor.setAcceptRichText(False)
        editor.setPlainText(el["text"])
        self._text_editor = editor
        self._editor_style = None
        self._editing_element_id = element_id
        self._session_snapshot = snapshot
        # Connected after the text is set, so opening a box is not an edit.
        editor.textChanged.connect(lambda e=editor: self._text_editor_changed(e))
        self.refresh_text_editor()
        editor.show()
        editor.setFocus()
        self.editor_state_changed.emit()

    def focus_text_editor(self) -> None:
        """Gives the open Add Text editor the keyboard back (after a panel change)."""
        if self._text_editor is not None:
            self._text_editor.setFocus()

    def _text_editor_changed(self, editor: QTextEdit) -> None:
        if editor is not self._text_editor:
            return  # an editor being torn down
        el = self.editing_text_element()
        if el is None:
            return
        text = editor.toPlainText()
        if text != el["text"]:
            self.model.update_text(el["id"], text=text)
        self.refresh_text_editor()

    def _undo_text_editor(self) -> None:
        """Ctrl+Z in the Add Text editor: undoes back to the last change of
        TEXT, passing over layout-format steps (a restyle's), with the
        refresh held until the end so it adds none while undoing."""
        editor = self._text_editor
        if editor is None:
            return
        doc = editor.document()
        text = editor.toPlainText()
        self._formatting_editor = True
        try:
            while doc.isUndoAvailable() and editor.toPlainText() == text:
                editor.undo()
        finally:
            self._formatting_editor = False
        self._text_editor_changed(editor)

    def refresh_text_editor(self) -> None:
        """Keeps the open editor's font and box in step with its element after
        typing or a restyle."""
        el = self.editing_text_element()
        if el is None or self._formatting_editor:
            return
        editor = self._text_editor
        s = self.px_per_pt
        font = self._qfont_for(el)
        # Reformatting the document fires textChanged, which lands back here.
        self._formatting_editor = True
        try:
            # Transparent: the box's background and border are painted under
            # it by _paint_new_text, from the layout. The font is in the style
            # sheet too, or the app theme's font rule would win over setFont.
            style = (
                f"QTextEdit {{ background: transparent; color: {el['color']}; border: none; padding: 0px;"
                f" font-family: \"{font.family()}\"; font-size: {font.pixelSize()}px;"
                f" font-weight: {'bold' if el['bold'] else 'normal'};"
                f" font-style: {'italic' if el['italic'] else 'normal'};"
                f" text-decoration: {'underline' if el['underline'] else 'none'}; }}"
            )
            if style != self._editor_style:
                editor.setStyleSheet(style)
                self._editor_style = style
            editor.setFont(font)
            doc = editor.document()
            padding = PADDING_PT * s
            line_height = el["size"] * LINE_HEIGHT_FACTOR * el.get("line_spacing", 1.0) * s
            # Qt puts a fixed-height line's baseline 4/5 of the line height
            # (less the font's leading) below the line's top; the export puts
            # the first one a font size below the padding. The top margin
            # makes up the difference, and where it would be negative (wide
            # line spacing) the editor is raised by that much instead, so
            # every baseline lands where the export draws it.
            first_baseline = line_height * 4 / 5 - max(0.0, QFontMetricsF(font).leading())
            top_offset = padding + el["size"] * s - first_baseline
            raise_px = int(math.ceil(max(0.0, -top_offset)))
            alignment = {"left": Qt.AlignLeft, "center": Qt.AlignHCenter, "right": Qt.AlignRight}[el.get("align", "left")]
            _format_editor_document(doc, padding, top_offset + raise_px, line_height, alignment)
        finally:
            self._formatting_editor = False
        # The box's own width (where the layout wraps) and derived height.
        rect = self._element_rect_px(el).adjusted(0, -raise_px, 0, 0)
        doc.setTextWidth(rect.width())  # measured now, even before the editor is first shown
        # Never shorter than the text it holds, or the editor would scroll
        # (its last line takes a full line height, the layout's does not).
        rect.setHeight(max(rect.height(), int(math.ceil(doc.size().height()))))
        editor.setGeometry(rect)

    def _commit_text_editor(self) -> None:
        """Ends the Add Text session: the box keeps what was typed (one undo
        step if anything changed) or, left empty, is removed."""
        if self._text_editor is None:
            return
        editor = self._text_editor
        el = self.editing_text_element()
        if el is not None and editor.toPlainText() != el["text"]:
            self.model.update_text(el["id"], text=editor.toPlainText())
        element_id, snapshot = self._editing_element_id, self._session_snapshot
        self._text_editor = None
        self._editing_element_id = None
        self._session_snapshot = None
        # Hidden now, not only when the deferred delete runs, so nothing
        # painted or grabbed before then (a Run right after) shows it.
        editor.hide()
        editor.deleteLater()
        self.model.finish_text_edit(element_id, snapshot)
        self.update()
        self.editor_state_changed.emit()

    def open_run_editor(self, run: dict) -> None:
        """Opens the unified rich-text editor over a detected run, seeded from
        the pending text_edit's segments if there is one, else from the run's
        own text in the run's own default style."""
        self._commit_others()
        self.commit_open_editors()
        pending = self.model.text_edit_for_run(self.page_number, run["index"])
        default = self._run_default_style(run)
        segments = pending["segments"] if pending else [{"text": run["text"], **default}]
        editor = _RunTextEdit(self)
        editor.setFrameShape(QTextEdit.NoFrame)
        editor.setAcceptRichText(False)  # paste/drop is plain text and takes the cursor's format
        editor.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        editor.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        editor.setLineWrapMode(QTextEdit.NoWrap)
        doc = build_segments_document(segments, self.px_per_pt)
        doc.setParent(editor)  # QTextEdit does not own a parentless document; without this it can be collected mid-use
        # Verified: after select-all + Delete, Qt drops the character format,
        # so whatever is typed next is unformatted. The document's default font
        # is what such text displays in - set it to the run's own default style
        # (export already falls back to that same style for a format-less
        # fragment, see segments_from_document).
        self._apply_default_font(doc, default)
        # Qt pads a document by 4px on every side. Beside a run of ~20px that padding
        # pushed the text past the box, the editor scrolled to keep the cursor in
        # view, and only the bottom half of the line showed.
        doc.setDocumentMargin(1)
        editor.setDocument(doc)
        # The app theme pads every text box by 6px top and bottom and draws a border
        # (right for a form field, wrong for an editor that must sit exactly over one
        # line of text): squeezing the line into the padding is what clipped it.
        editor.setStyleSheet("QTextEdit { background: white; color: #1f2937; padding: 0px; border: none; }")
        # typing continues in the style of the last segment (or the run's default)
        cursor = editor.textCursor()
        cursor.movePosition(QTextCursor.End)
        editor.setTextCursor(cursor)
        editor.setCurrentCharFormat(_segment_format(segments[-1] if segments else {**default, "text": ""}, self.px_per_pt))
        rect = self._element_rect_px(pending) if pending else self._run_bbox_rect_px(run)
        # never narrower than a usable input, never past the page's right edge
        doc.setTextWidth(-1)
        # As wide as the text itself needs (the preview font can be wider than the
        # original's), or a longer line would scroll sideways and hide its start.
        text_width = int(math.ceil(doc.idealWidth())) + 8
        width = min(max(rect.width() + 8, text_width, 120), max(self.width() - rect.x(), 40))
        needed = int(math.ceil(doc.size().height())) + 4  # the text's own height, whatever the run's box says
        height = max(rect.height() + 6, needed, 20)
        top = max(0, rect.y() - (height - rect.height()) // 2)  # centred on the text it replaces
        editor.setGeometry(rect.x(), top, width, height)
        editor.verticalScrollBar().setValue(0)
        editor.horizontalScrollBar().setValue(0)
        editor.show()
        editor.setFocus()
        self._run_editor = editor
        self._editing_run = {"run": run, "default": default,
                             "initial_segments": segments_from_document(doc, default)}
        editor.cursorPositionChanged.connect(self.run_editor_cursor_moved)
        self.run_editor_cursor_moved.emit()
        self.editor_state_changed.emit()
        self.update()

    def _apply_default_font(self, doc: QTextDocument, default: dict) -> None:
        font = QFont(default["family"])
        font.setPixelSize(max(1, round(default["size"] * self.px_per_pt)))
        font.setBold(default["bold"])
        font.setItalic(default["italic"])
        doc.setDefaultFont(font)

    def _commit_run_editor(self) -> None:
        if self._run_editor is None:
            return
        editor, info = self._run_editor, self._editing_run
        self._run_editor = None
        self._editing_run = None
        run = info["run"]
        segments = segments_from_document(editor.document(), info["default"])
        editor.hide()  # at once, as in _commit_text_editor
        editor.deleteLater()
        self.editor_state_changed.emit()
        pending = self.model.text_edit_for_run(self.page_number, run["index"])
        default = info["default"]
        # Compared against the seeded document as Qt actually holds it (not
        # run["text"]), so Qt-normalised characters never look like an edit.
        unchanged = segments == info["initial_segments"]
        if unchanged:
            self.update()
            return  # opened and closed without touching it: no element, no undo step
        if pending is not None:
            # commit() BEFORE update(): the snapshot must be the pre-edit
            # state so undo really restores the previous segments.
            self.model.commit()
            self.model.update(pending["id"], segments=segments)
        else:
            self.model.add({"page": self.page_number, "type": "text_edit", "run_index": run["index"], "segments": segments})
        self.update()

    def commit_open_editors(self) -> None:
        """Commits whichever editor is open (new_text or run). Safe to call
        with none open."""
        if self._text_editor is not None:
            self._commit_text_editor()
        if self._run_editor is not None:
            self._commit_run_editor()

    def apply_run_style(self, **patch) -> None:
        """Applies family/bold/italic/size to the run editor's SELECTION, or -
        with nothing selected - to the cursor's typing format, so the next
        characters typed take the style. No-op with no run editor open."""
        if self._run_editor is None:
            return
        fmt = QTextCharFormat()
        if "family" in patch:
            fmt.setFontFamilies([patch["family"]])
        if "bold" in patch:
            fmt.setFontWeight(QFont.Bold if patch["bold"] else QFont.Normal)
        if "italic" in patch:
            fmt.setFontItalic(patch["italic"])
        if "size" in patch:
            fmt.setProperty(QTextFormat.FontPixelSize, max(1, round(float(patch["size"]) * self.px_per_pt)))
            fmt.setProperty(_PDF_SIZE_PROP, float(patch["size"]))
        cursor = self._run_editor.textCursor()
        if cursor.hasSelection():
            cursor.mergeCharFormat(fmt)
            self._run_editor.setTextCursor(cursor)
        else:
            self._run_editor.mergeCurrentCharFormat(fmt)
        self._run_editor.setFocus()

    def run_editor_state(self) -> dict | None:
        """The style at the run editor's cursor (for the dialog's style row)."""
        if self._run_editor is None:
            return None
        fmt = self._run_editor.currentCharFormat()
        families = fmt.fontFamilies()
        size = fmt.property(_PDF_SIZE_PROP)
        default = self._editing_run["default"]
        return {
            "family": families[0] if families else default["family"],
            "bold": fmt.fontWeight() >= QFont.Bold,
            "italic": fmt.fontItalic(),
            "size": float(size) if size else default["size"],
        }

    def revert_run_editor(self) -> None:
        """Discards this run's pending text_edit (if any) and reseeds the
        still-open editor from the run's own original text and style."""
        if self._run_editor is None:
            return
        run, default = self._editing_run["run"], self._editing_run["default"]
        pending = self.model.text_edit_for_run(self.page_number, run["index"])
        if pending is not None:
            self.model.remove(pending["id"])
        doc = build_segments_document([{"text": run["text"], **default}], self.px_per_pt)
        doc.setParent(self._run_editor)
        self._apply_default_font(doc, default)
        self._run_editor.setDocument(doc)
        self._run_editor.setCurrentCharFormat(_segment_format({**default, "text": ""}, self.px_per_pt))
        self._editing_run["initial_segments"] = segments_from_document(doc, default)
        self._run_editor.setFocus()
        self.update()

    def paintEvent(self, e) -> None:
        painter = QPainter(self)
        if self.page_pixmap is not None:
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawPixmap(self.rect(), self.page_pixmap)
        else:
            painter.fillRect(self.rect(), Qt.white)  # not drawn yet: a blank page, elements still shown
        elements = self._elements()
        if self._erase is not None:
            elements = [el for el in elements if el["id"] not in self._erase["ids"]]  # fade out while sweeping
        # edit_pdf applies every text_edit FIRST and everything else after,
        # in array order - paint in that same order so the preview layers
        # the way the export will.
        for el in elements:
            if el["type"] == "text_edit":
                self._paint_text_edit(painter, el)
        for el in elements:
            if el["type"] == "new_text":
                self._paint_new_text(painter, el)
            elif el["type"] == "image":
                self._paint_image(painter, el)
            elif el["type"] == "shape":
                self._paint_shape(painter, el)
            elif el["type"] == "stroke":
                self._paint_stroke(painter, el)
            elif el["type"] == "highlight":
                self._paint_highlight(painter, el)
        for el in elements:
            if el["type"] == "stroke" and self.create_mode != "select":
                continue  # a drawing shows no selection chrome outside the Select tool
            self._paint_chrome(painter, el)
        self._paint_group_selection(painter)
        self._paint_hover_run(painter)
        self._paint_create_preview(painter)
        self._paint_snap_guides(painter)

    def _paint_snap_guides(self, painter: QPainter) -> None:
        """A 1px accent line across the page for each snap line in use."""
        if not self._snap_guides:
            return
        w, h = self.width(), self.height()
        painter.setPen(QPen(_GUIDE_COLOR, 1))
        for g in self._snap_guides:
            if g["axis"] == "x":
                x = min(max(round(g["pos"] * w), 0), w - 1)  # page edge lines stay visible
                painter.drawLine(x, 0, x, h)
            else:
                y = min(max(round(g["pos"] * h), 0), h - 1)
                painter.drawLine(0, y, w, y)

    def _paint_new_text(self, painter: QPainter, el: dict) -> None:
        """Draws an added-text box from the export's own layout: background,
        border, each line at its baseline and its underline, scaled to the
        page's pixels. A box running off the bottom of the page, or past its
        right edge, is outlined in red (the export refuses it)."""
        s = self.px_per_pt
        layout = self._new_text_layout(el)
        box = QRectF(el["x"] * self.width(), el["y"] * self.height(), el["width"] * self.width(), layout["height"] * s)
        painter.save()
        if el.get("background_color"):
            painter.fillRect(box, QColor(el["background_color"]))
        if el.get("border_color"):
            painter.setPen(QPen(QColor(el["border_color"]), el.get("border_width", 1.0) * s))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(box)
        # While the box is being typed in, the editor overlay shows the text.
        if not (self._editing_element_id == el["id"] and self._text_editor is not None):
            font = self._qfont_for(el)
            font.setUnderline(False)  # drawn below from the layout instead
            # The font's pixel size is a whole number; scale each line by the
            # rest so the glyphs are the exact size the export uses.
            glyph_scale = el["size"] * s / font.pixelSize()
            color = QColor(el["color"])
            painter.setFont(font)
            underline = layout["underline"]
            for line, origin in zip(layout["lines"], self.new_text_line_origins_px(el, layout)):
                if not line["text"]:
                    continue
                painter.save()
                painter.translate(origin)
                painter.scale(glyph_scale, glyph_scale)
                painter.setPen(color)
                painter.drawText(QPointF(0, 0), line["text"])
                painter.restore()
                if el["underline"]:
                    y = origin.y() + underline["offset"] * s
                    painter.setPen(QPen(color, underline["thickness"] * s))
                    painter.drawLine(QPointF(origin.x(), y), QPointF(origin.x() + line["width"] * s, y))
        # The layout's height, like the box itself (the stored one can be
        # stale), as a fraction of the page's height in points like the export.
        size = self.model.page_size_pt(el["page"])
        page_w_pt, page_h_pt = size if size is not None else (self.width() / s, self.height() / s)
        off_bottom = bool(page_h_pt) and el["y"] + layout["height"] / page_h_pt > 1 + 1e-9
        # Run's own right-edge rule: the box or its widest glyph plus padding.
        off_right = runs_past_right_edge(el, page_w_pt) if page_w_pt else el["x"] + el["width"] > 1 + 1e-9
        if off_bottom or off_right:
            # Just outside the box, clipped to the page so its bottom or right
            # edge shows where the page cuts the text off.
            outline = box.adjusted(-2, -2, 2, 2).intersected(QRectF(self.rect())).adjusted(1, 1, -1, -1)
            painter.setPen(QPen(_OFF_PAGE_COLOR, 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(outline)
        painter.restore()

    def _text_edit_preview_segments(self, el: dict, run: dict) -> list[dict]:
        """The segments as the EXPORT will draw them: over-wide replacement
        text is shrunk to fit the original run's width by the core's own
        text_edit_final_sizes (never below half size / 6pt). Only the
        preview uses these sizes - the stored element is never touched.
        Falls back to the stored sizes when the page's size is unknown."""
        info = self.model.page_info.get(el["page"])
        if not info or not info["width_pt"] or not el["segments"]:
            return el["segments"]
        b = run["bbox"]
        displayed_w = (1 - b["left"] - b["right"]) * info["width_pt"]
        displayed_h = (1 - b["top"] - b["bottom"]) * info["height_pt"]
        # raw and displayed axes are swapped on a 90/270 page
        original_width = displayed_h if info["rotation"] in (90, 270) else displayed_w
        sizes = text_edit_final_sizes(el["segments"], original_width)
        return [{**seg, "size": size} for seg, size in zip(el["segments"], sizes)]

    def _paint_text_edit(self, painter: QPainter, el: dict) -> None:
        run = self.model.find_run(el["page"], el["run_index"])
        if run is None:
            return
        # the export redacts the ORIGINAL run with a white fill, wherever the
        # replacement ends up - mirror that
        painter.fillRect(self._run_bbox_rect_px(run), QColor("white"))
        if self._editing_run is not None and self._editing_run["run"]["index"] == el["run_index"]:
            return  # the live editor overlay is showing this run's text
        rect = self._element_rect_px(el)
        doc = build_segments_document(self._text_edit_preview_segments(el, run), self.px_per_pt)
        painter.save()
        painter.translate(rect.x(), rect.y())
        painter.setPen(QColor("#1f2937"))
        doc.drawContents(painter, QRectF(0, 0, max(rect.width(), int(doc.idealWidth()) + 1), max(rect.height(), int(doc.size().height()) + 1)))
        painter.restore()

    def _paint_image(self, painter: QPainter, el: dict) -> None:
        pixmap = self.image_cache.get(el["file_id"])
        if pixmap is None:
            pixmap = QPixmap(el["file_id"])
            self.image_cache[el["file_id"]] = pixmap
        painter.drawPixmap(self._element_rect_px(el), pixmap)

    def _paint_shape(self, painter: QPainter, el: dict) -> None:
        x0_px, y0_px = el["x0"] * self.width(), el["y0"] * self.height()
        x1_px, y1_px = el["x1"] * self.width(), el["y1"] * self.height()
        color = QColor(el["color"])
        painter.setPen(QPen(color, max(1.0, el["width"] * self.px_per_pt)))
        if el["shape"] in ("rectangle", "ellipse"):
            rect = QRect(int(min(x0_px, x1_px)), int(min(y0_px, y1_px)), int(abs(x1_px - x0_px)), int(abs(y1_px - y0_px)))
            painter.setBrush(color if el["filled"] else Qt.NoBrush)
            if el["shape"] == "rectangle":
                painter.drawRect(rect)
            else:
                painter.drawEllipse(rect)
        elif el["shape"] == "line":
            painter.setBrush(Qt.NoBrush)
            painter.drawLine(int(x0_px), int(y0_px), int(x1_px), int(y1_px))
        else:  # arrow
            painter.setBrush(color)
            self._draw_arrow_head(painter, x0_px, y0_px, x1_px, y1_px, el["width"])

    def _paint_stroke(self, painter: QPainter, el: dict) -> None:
        points = el["points"]
        if not points:
            return
        color = QColor(el["color"])
        opacity = el.get("opacity")
        if opacity is not None:
            color.setAlphaF(opacity)
        diameter = max(1.0, el["width"] * self.px_per_pt)
        first = points[0]
        if len(points) == 1:
            # A lone point is a dot. Qt draws nothing for a zero-length line even
            # with a round cap, so paint the circle the export's round cap makes.
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(
                QPointF(first["x"] * self.width(), first["y"] * self.height()), diameter / 2, diameter / 2
            )
            painter.setBrush(Qt.NoBrush)
            return
        path = QPainterPath()
        path.moveTo(first["x"] * self.width(), first["y"] * self.height())
        for p in points[1:]:
            path.lineTo(p["x"] * self.width(), p["y"] * self.height())
        pen = QPen(color, diameter)
        if opacity is not None:
            pen.setCapStyle(Qt.RoundCap)  # marker ends are round, as in the export
            pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.drawPath(path)

    def _paint_highlight(self, painter: QPainter, el: dict) -> None:
        box = insets_to_box({"top": el["top"], "left": el["left"], "right": el["right"], "bottom": el["bottom"]})
        rect = QRect(
            int(box["x0"] * self.width()), int(box["y0"] * self.height()),
            int((box["x1"] - box["x0"]) * self.width()), int((box["y1"] - box["y0"]) * self.height()),
        )
        color = QColor(el["color"])
        color.setAlphaF(0.4)
        painter.setPen(Qt.NoPen)
        painter.fillRect(rect, color)

    def _draw_arrow_head(self, painter: QPainter, x0: float, y0: float, x1: float, y1: float, width: float) -> None:
        """Client-side port of _apply_shape's _draw_arrow (pdf_ops.py:693)
        for the on-screen preview only - the actual PDF export still goes
        through the unchanged, existing _apply_shape/_draw_arrow, so this
        only needs to look reasonably like an arrow, not byte-for-byte
        match the export's geometry."""
        painter.drawLine(int(x0), int(y0), int(x1), int(y1))
        angle = math.atan2(y1 - y0, x1 - x0)
        head_len = max(8, width * 3) * self.px_per_pt  # the core's head length is in PDF points
        head_angle = math.radians(25)
        h1x = x1 - head_len * math.cos(angle - head_angle)
        h1y = y1 - head_len * math.sin(angle - head_angle)
        h2x = x1 - head_len * math.cos(angle + head_angle)
        h2y = y1 - head_len * math.sin(angle + head_angle)
        painter.drawPolygon(QPolygon([
            QPoint(int(x1), int(y1)), QPoint(int(h1x), int(h1y)), QPoint(int(h2x), int(h2y)),
        ]))

    def _paint_hover_run(self, painter: QPainter) -> None:
        """A dashed outline and a light tint over the editable text under the mouse."""
        if self._hover_run is None or self.create_mode != "text" or self._run_editor is not None:
            return
        rect = self._run_bbox_rect_px(self._hover_run).adjusted(-2, -2, 2, 2)
        pen = QPen(QColor(37, 99, 235), 1)
        pen.setStyle(Qt.DashLine)
        painter.setPen(pen)
        painter.setBrush(QColor(37, 99, 235, 30))
        painter.drawRect(rect)
        painter.setBrush(Qt.NoBrush)

    def _paint_group_selection(self, painter: QPainter) -> None:
        """Outlines each group-selected element, and the marquee being dragged."""
        accent = QColor(37, 99, 235)
        fill = QColor(37, 99, 235, 28)
        w, h = self.width(), self.height()
        painter.setPen(QPen(accent, 1))
        painter.setBrush(fill)
        for el in self._elements():
            if el["id"] not in self.model.selected_ids:
                continue
            bounds = self.model.element_bounds_for(el)
            if bounds is None:
                continue
            # Padded a little so a straight line (a box with no height) still
            # gets a visible outline.
            painter.drawRect(QRectF(
                bounds["left"] * w, bounds["top"] * h,
                (bounds["right"] - bounds["left"]) * w, (bounds["bottom"] - bounds["top"]) * h,
            ).adjusted(-3, -3, 3, 3))
        if self._marquee is not None:
            box = rect_from_points(self._marquee["start"], self._marquee["current"])
            pen = QPen(accent, 1)
            pen.setStyle(Qt.DashLine)
            painter.setPen(pen)
            painter.setBrush(fill)
            painter.drawRect(QRectF(
                box["left"] * w, box["top"] * h, (box["right"] - box["left"]) * w, (box["bottom"] - box["top"]) * h,
            ))
        painter.setBrush(Qt.NoBrush)

    def _paint_chrome(self, painter: QPainter, el: dict) -> None:
        if self.model.selected_id != el["id"]:
            return
        marker = self._marker_rect(el)
        painter.setPen(QPen(QColor(255, 255, 255), 1))
        painter.setBrush(QColor(220, 40, 40))
        painter.drawEllipse(marker)
        for rect in self._resize_handles(el).values():
            painter.setPen(QPen(QColor(255, 255, 255), 1))
            painter.setBrush(QColor(40, 100, 220))
            painter.drawRect(rect)
