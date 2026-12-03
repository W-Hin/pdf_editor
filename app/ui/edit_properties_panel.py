"""The Edit PDF properties panel: the home for added-text styling and for the
selected element's actions. Presentational only - the dialog decides what it
shows (show_state) and what a change or an action does (changed / action)."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from app.core.text_layout import (
    OFF_BOTTOM_ADVICE, OFF_RIGHT_ADVICE, describe_chars, runs_past_right_edge, unsupported_chars,
)
from app.ui.edit_canvas import LINE_SPACINGS

_FAMILIES = ("helvetica", "times", "courier")
_TITLES = {
    "new_text": "Text box",
    "defaults": "New text box",
    "run": "Edited text",
    "element": "Selected item",
    "hint": "Properties",
}
_HINTS = {
    "defaults": "Click the page to place a box with this style.",
    "hint": "Select an item to change it here, or use Add Text to place a new text box.",
}
_SELECTED_BORDER = "3px solid #1971c2"
_IDLE_BORDER = "1px solid #888"


def _spacing_label(value: float) -> str:
    return f"{value:.1f}" if float(value).is_integer() else str(value)


def _set_style(widget, sheet: str) -> None:
    # The panel is refilled on every model change (each mouse move of a drag);
    # re-applying an unchanged style sheet would restyle the widget each time.
    if widget.styleSheet() != sheet:
        widget.setStyleSheet(sheet)


def text_box_warning(el: dict, page_w_pt: float | None = None) -> str | None:
    """What the panel warns about for an added-text box: running off the page
    (past its right edge by Run's own rule, runs_past_right_edge, or its
    bottom), or characters the export's fonts cannot print. Without the
    page's width (not loaded) only the box itself is checked on the right."""
    parts = []
    if page_w_pt:
        past_right = runs_past_right_edge(el, page_w_pt)
    else:
        past_right = el["x"] + el["width"] > 1 + 1e-9
    if past_right:
        parts.append(f"This box runs off the page — {OFF_RIGHT_ADVICE}.")
    elif el["y"] + el["height"] > 1 + 1e-9:
        parts.append(f"This box runs off the page — {OFF_BOTTOM_ADVICE}.")
    bad = unsupported_chars(el.get("text", ""), el["family"], el["bold"], el["italic"])
    if bad:
        parts.append(f"These characters can't be printed: {describe_chars(bad)}")
    return " ".join(parts) or None


class TextPropertiesPanel(QWidget):
    """Modes: "new_text" (an added-text box selected or being typed into),
    "defaults" (Add Text with nothing selected: the next box's style), "run"
    (an Edit Text run editor is open: family, size, B/I and Revert), "element"
    (another element selected: actions only) and "hint"."""

    changed = Signal(dict)
    action = Signal(str)

    def __init__(self, palette: list[str], parent=None):
        super().__init__(parent)
        self._palette = list(palette)
        self._style: dict = {}
        self._mode = "hint"
        # Replaced by the dialog so tests can stand in for the modal picker.
        self.pick_color = lambda initial: QColorDialog.getColor(QColor(initial), self, "Choose colour")

        # The app theme's roomy button padding would clip the short labels
        # ("Centre", "More...") in a 320 px side panel.
        self.setStyleSheet("QPushButton { padding: 2px 6px; min-width: 0px; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.title_label = QLabel()
        self.title_label.setStyleSheet("font-weight: 600;")
        layout.addWidget(self.title_label)
        self.hint_label = QLabel()
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        # Family + size
        self._font_row = QWidget()
        font_row = QHBoxLayout(self._font_row)
        font_row.setContentsMargins(0, 0, 0, 0)
        self.family_combo = QComboBox()
        self.family_combo.addItems(_FAMILIES)
        self.family_combo.currentTextChanged.connect(lambda text: self.changed.emit({"family": text}))
        font_row.addWidget(self.family_combo, 1)
        self.size_spin = QSpinBox()
        self.size_spin.setRange(4, 200)
        self.size_spin.setValue(14)
        self.size_spin.setSuffix(" pt")
        # Typed digits must not apply (and refocus the editor) one at a time.
        self.size_spin.setKeyboardTracking(False)
        self.size_spin.valueChanged.connect(lambda value: self.changed.emit({"size": value}))
        font_row.addWidget(self.size_spin)
        layout.addWidget(self._font_row)

        # B / I / U, then alignment
        self._toggle_row = QWidget()
        toggle_row = QHBoxLayout(self._toggle_row)
        toggle_row.setContentsMargins(0, 0, 0, 0)
        self.bold_btn = self._toggle("B", "Bold", lambda checked: self.changed.emit({"bold": checked}))
        self.italic_btn = self._toggle("I", "Italic", lambda checked: self.changed.emit({"italic": checked}))
        self.underline_btn = self._toggle("U", "Underline", lambda checked: self.changed.emit({"underline": checked}))
        for btn in (self.bold_btn, self.italic_btn, self.underline_btn):
            toggle_row.addWidget(btn)
        toggle_row.addSpacing(8)
        self._align_widget = QWidget()
        align_row = QHBoxLayout(self._align_widget)
        align_row.setContentsMargins(0, 0, 0, 0)
        self.align_buttons: dict[str, QPushButton] = {}
        for align, label in (("left", "Left"), ("center", "Centre"), ("right", "Right")):
            btn = self._toggle(label, f"Align {label.lower()}", lambda _checked, a=align: self.changed.emit({"align": a}))
            self.align_buttons[align] = btn
            align_row.addWidget(btn)
        toggle_row.addWidget(self._align_widget)
        toggle_row.addStretch(1)
        layout.addWidget(self._toggle_row)

        # Colour, line spacing, border, background
        self._style_section = QWidget()
        style = QVBoxLayout(self._style_section)
        style.setContentsMargins(0, 0, 0, 0)
        style.setSpacing(6)
        style.addWidget(self._section_label("Colour"))
        self.color_swatches, self.color_more_btn = self._color_row(style, "color", allow_none=False)
        style.addWidget(self._section_label("Line spacing"))
        self.spacing_combo = QComboBox()
        self.spacing_combo.addItems([_spacing_label(s) for s in LINE_SPACINGS])
        self.spacing_combo.currentTextChanged.connect(lambda text: self.changed.emit({"line_spacing": float(text)}))
        style.addWidget(self.spacing_combo)
        style.addWidget(self._section_label("Border"))
        self.border_swatches, self.border_more_btn = self._color_row(style, "border_color", allow_none=True)
        width_row = QHBoxLayout()
        width_row.addWidget(QLabel("Width"))
        self.border_width_spin = QDoubleSpinBox()
        self.border_width_spin.setRange(0.5, 4)
        self.border_width_spin.setSingleStep(0.5)
        self.border_width_spin.setDecimals(1)
        self.border_width_spin.setValue(1.0)
        self.border_width_spin.setSuffix(" pt")
        self.border_width_spin.setKeyboardTracking(False)
        self.border_width_spin.valueChanged.connect(lambda value: self.changed.emit({"border_width": value}))
        width_row.addWidget(self.border_width_spin)
        width_row.addStretch(1)
        style.addLayout(width_row)
        style.addWidget(self._section_label("Background"))
        self.background_swatches, self.background_more_btn = self._color_row(style, "background_color", allow_none=True)
        layout.addWidget(self._style_section)

        self.warning_label = QLabel()
        self.warning_label.setWordWrap(True)
        self.warning_label.setStyleSheet("color: #c92a2a;")
        layout.addWidget(self.warning_label)

        self.revert_btn = self._action_button("Revert", "revert", "Put the original text back")
        layout.addWidget(self.revert_btn)

        self._actions = QWidget()
        actions = QVBoxLayout(self._actions)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(4)
        self.duplicate_btn = self._action_button("Duplicate", "duplicate", "Duplicate (Ctrl+D)")
        self.duplicate_btn.setEnabled(False)
        self.delete_btn = self._action_button("Delete", "delete", "Delete (Del)")
        self.front_btn = self._action_button("Bring to front", "front", "Bring to front")
        self.back_btn = self._action_button("Send to back", "back", "Send to back")
        for btn in (self.duplicate_btn, self.delete_btn, self.front_btn, self.back_btn):
            actions.addWidget(btn)
        layout.addWidget(self._actions)

        self.show_state("hint", None, None)

    # ---- building blocks ----

    @staticmethod
    def _section_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("sidePanelTitle")
        return label

    @staticmethod
    def _toggle(text: str, name: str, on_click) -> QPushButton:
        btn = QPushButton(text)
        btn.setCheckable(True)
        btn.setAccessibleName(name)
        btn.setToolTip(name)
        btn.setFocusPolicy(Qt.NoFocus)  # the caret stays in the box being typed into
        btn.clicked.connect(on_click)
        return btn

    def _action_button(self, text: str, action: str, tooltip: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setToolTip(tooltip)
        btn.setFocusPolicy(Qt.NoFocus)
        btn.clicked.connect(lambda _=False: self.action.emit(action))
        return btn

    def _color_row(self, parent_layout, key: str, allow_none: bool):
        row = QHBoxLayout()
        row.setSpacing(4)
        swatches: dict = {}
        if allow_none:
            none_btn = QPushButton("None")
            none_btn.setCheckable(True)
            none_btn.setFixedHeight(22)
            none_btn.setFocusPolicy(Qt.NoFocus)
            none_btn.clicked.connect(lambda _=False: self.changed.emit({key: None}))
            row.addWidget(none_btn)
            swatches[None] = none_btn
        for hex_color in self._palette:
            btn = QPushButton()
            btn.setCheckable(True)
            btn.setFixedSize(20, 20)
            btn.setToolTip(hex_color)
            btn.setAccessibleName(hex_color)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.clicked.connect(lambda _=False, c=hex_color: self.changed.emit({key: c}))
            row.addWidget(btn)
            swatches[hex_color] = btn
        more = QPushButton("More…")
        more.setFixedHeight(22)
        more.setToolTip("Pick any colour")
        more.setFocusPolicy(Qt.NoFocus)
        more.clicked.connect(lambda _=False: self._pick_custom(key))
        row.addWidget(more)
        row.addStretch(1)
        parent_layout.addLayout(row)
        return swatches, more

    def _pick_custom(self, key: str) -> None:
        picked = self.pick_color(self._style.get(key) or "#000000")
        if picked is None or not isinstance(picked, QColor) or not picked.isValid():
            return
        self.changed.emit({key: picked.name(QColor.HexRgb).lower()})

    def _paint_swatches(self, swatches: dict, more: QPushButton, current) -> None:
        for value, btn in swatches.items():
            selected = value == current
            btn.setChecked(selected)
            border = _SELECTED_BORDER if selected else _IDLE_BORDER
            if value is None:
                _set_style(btn, f"border: {border}; padding: 0 6px;")
            else:
                _set_style(btn, f"background-color: {value}; border: {border};")
        if current is None or current in swatches:
            _set_style(more, f"border: {_IDLE_BORDER};")
        else:
            # A custom colour: the More button is the selected one and wears it.
            text = "#000000" if QColor(current).lightness() > 128 else "#ffffff"
            _set_style(more, f"background-color: {current}; color: {text}; border: {_SELECTED_BORDER};")

    def _controls(self) -> list:
        return [
            self.family_combo, self.size_spin, self.bold_btn, self.italic_btn, self.underline_btn,
            *self.align_buttons.values(), self.spacing_combo, self.border_width_spin,
            *self.color_swatches.values(), *self.border_swatches.values(), *self.background_swatches.values(),
        ]

    # ---- state ----

    @property
    def mode(self) -> str:
        return self._mode

    def show_state(self, mode: str, style: dict | None, warning: str | None) -> None:
        """Shows `mode`'s controls filled from `style`. Signals are blocked
        while filling, so showing a value never writes it back."""
        self._mode = mode
        self._style = dict(style or {})
        self.title_label.setText(_TITLES[mode])
        self.hint_label.setText(_HINTS.get(mode, ""))
        self.hint_label.setVisible(mode in _HINTS)
        text_style = mode in ("new_text", "defaults")
        self._font_row.setVisible(text_style or mode == "run")
        self._toggle_row.setVisible(text_style or mode == "run")
        self.underline_btn.setVisible(text_style)
        self._align_widget.setVisible(text_style)
        self._style_section.setVisible(text_style)
        self.revert_btn.setVisible(mode == "run")
        self._actions.setVisible(mode in ("new_text", "element"))
        self.warning_label.setText(warning or "")
        self.warning_label.setVisible(mode == "new_text" and bool(warning))
        if not style:
            return
        controls = self._controls()
        for control in controls:
            control.blockSignals(True)
        try:
            s = self._style
            if s.get("family") in _FAMILIES:
                self.family_combo.setCurrentText(s["family"])
            if s.get("size"):
                self.size_spin.setValue(int(round(float(s["size"]))))
            self.bold_btn.setChecked(bool(s.get("bold")))
            self.italic_btn.setChecked(bool(s.get("italic")))
            if not text_style:
                return
            self.underline_btn.setChecked(bool(s.get("underline")))
            for align, btn in self.align_buttons.items():
                btn.setChecked(s.get("align", "left") == align)
            self.spacing_combo.setCurrentText(_spacing_label(s.get("line_spacing", 1.0)))
            self._paint_swatches(self.color_swatches, self.color_more_btn, s.get("color"))
            self._paint_swatches(self.border_swatches, self.border_more_btn, s.get("border_color"))
            self._paint_swatches(self.background_swatches, self.background_more_btn, s.get("background_color"))
            self.border_width_spin.setValue(float(s.get("border_width", 1.0)))
            self.border_width_spin.setEnabled(s.get("border_color") is not None)
        finally:
            for control in controls:
                control.blockSignals(False)
