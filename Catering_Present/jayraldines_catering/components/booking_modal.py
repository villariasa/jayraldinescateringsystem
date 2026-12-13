"""Multi-step "New / Edit Booking" dialog for the catering system.

This module implements ``BookingModal``, a frameless modal ``QDialog`` that walks
the user through a 4-step reservation wizard: Customer -> Event -> Menu -> Payment.
It also defines ``StepIndicator`` (the numbered progress header) and a family of
theme-aware stylesheet helper functions (prefixed with ``_``) that return Qt style
strings tuned for the current light/dark theme.

Key responsibilities:
    - Collect and validate customer, event, menu and pricing details across steps.
    - Support both "package" menus (with per-package dish selection and optional
      per-category selection "buckets"/quotas) and a free-form "custom" menu.
    - Compute a live cost breakdown (base total + custom add-ons + required deposit).
    - Pre-populate every field when editing an existing booking (``edit_mode``).
    - Emit ``booking_saved`` with a flat dict describing the finished booking.

Steps 2 and 3 are built lazily (only when first navigated to) so a tall hidden
step never inflates the stacked widget's height for the other steps.
Data is read through ``utils.repository`` (``repo``) and ``utils.menu_store``.
"""

from PySide6.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QComboBox, QDateEdit, QTimeEdit, QSpinBox, QDoubleSpinBox,
    QFrame, QWidget, QStackedWidget, QTextEdit, QCheckBox,
    QScrollArea, QSizePolicy,
)
from components.customer_search import CustomerSearchWidget
from PySide6.QtCore import Qt, QDate, QTime, QSize, Signal

from utils.icons import btn_icon_primary, btn_icon_secondary, get_icon
from utils.theme import ThemeManager
from utils.animations import animate_dialog_open, animate_slide_fade_in
import utils.menu_store as menu_store
import utils.repository as repo
from components.color_picker_widget import ColorThemeSelector, clean_motif_name


def _is_light():
    """Return True when the app is currently in light theme (inverse of dark)."""
    return not ThemeManager().is_dark()


def _readonly_input_style():
    """Qt stylesheet for a disabled / read-only input, theme-aware."""
    if _is_light():
        return "background:#F3F5F9;color:#5B6B84;border:1px solid #E4E9F1;border-radius:9px;padding:8px 14px;"
    return "background:#111827;color:#9CA3AF;border:1px solid #243244;border-radius:9px;padding:8px 14px;"


def _muted_style(size=12):
    """Qt stylesheet for muted/secondary text at the given point size."""
    return "color: %s; font-size: %dpx;" % ("#7A879E" if _is_light() else "#9CA3AF", size)


def _price_style(size=13):
    """Qt stylesheet for emphasised price text (amber/orange accent)."""
    return "font-weight: 700; color: %s; font-size: %dpx;" % (
        "#B45309" if _is_light() else "#F59E0B", size
    )


def _package_card_style(selected=False):
    """Qt stylesheet for a package card frame; ``selected`` uses the rose accent border."""
    if selected:
        if _is_light():
            return ("QFrame#packageCard { background: rgba(225,29,72,0.06); border-radius: 12px; border: 2px solid #E11D48; }"
                    "QFrame#packageCard QLabel { color: #101828; }")
        return ("QFrame#packageCard { background: rgba(225,29,72,0.12); border-radius: 12px; border: 2px solid #E11D48; }"
                "QFrame#packageCard QLabel { color: #F9FAFB; }")
    if _is_light():
        return ("QFrame#packageCard { background: #FFFFFF; border-radius: 12px; border: 2px solid #E4E9F1; }"
                "QFrame#packageCard:hover { border: 2px solid #F4A6B8; background: #FFF8F9; }"
                "QFrame#packageCard QLabel { color: #101828; }")
    return ("QFrame#packageCard { background: #1F2937; border-radius: 12px; border: 2px solid #243244; }"
            "QFrame#packageCard:hover { border: 2px solid #E11D48; }"
            "QFrame#packageCard QLabel { color: #F9FAFB; }")


def _package_name_style():
    """Qt stylesheet for a package card's title label."""
    return "font-weight: 700; color: %s; font-size: 13px;" % ("#101828" if _is_light() else "#F9FAFB")


def _package_desc_style():
    """Qt stylesheet for a package card's description label."""
    return "color: %s; font-size: 12px;" % ("#5B6B84" if _is_light() else "#9CA3AF")


def _notes_style():
    """Qt stylesheet for the multi-line notes/textarea input, theme-aware."""
    if _is_light():
        return ("background: #FFFFFF; color: #101828; border: 1px solid #D8DFEA; "
                "border-radius: 9px; padding: 8px; font-size: 13px;")
    return ("background: #1F2937; color: #F9FAFB; border: 1px solid #243244; "
            "border-radius: 9px; padding: 8px; font-size: 13px;")


def _cost_breakdown_style():
    """Qt stylesheet for the small uppercase "COST BREAKDOWN" heading."""
    return "color: %s; font-size: 11px; font-weight: 700; letter-spacing: 1px;" % (
        "#5B6B84" if _is_light() else "#6B7280"
    )


def _cost_base_style():
    """Qt stylesheet for the base-total line in the cost breakdown."""
    return "color: %s; font-size: 13px;" % ("#46536B" if _is_light() else "#9CA3AF")


def _cost_total_style():
    """Qt stylesheet for the emphasised grand-total line."""
    return "color: %s; font-size: 15px; font-weight: 800;" % ("#101828" if _is_light() else "#F9FAFB")


def _checkbox_item_style():
    """Qt stylesheet for a menu/dish checkbox label."""
    return "color: %s; font-size: 13px;" % ("#101828" if _is_light() else "#F9FAFB")


def _combo_style():
    """Qt stylesheet for the occasion combo box, including its popup item view."""
    if _is_light():
        return (
            "QComboBox { padding: 10px 14px; border: 1px solid #D8DFEA; border-radius: 9px;"
            " background-color: #FFFFFF; color: #101828; font-size: 13px; }"
            "QComboBox:hover { border: 1px solid #B9C4D4; }"
            "QComboBox:focus { border: 1px solid #E11D48; }"
            "QComboBox::drop-down { width: 28px; border-left: none; background: transparent; }"
            "QComboBox QAbstractItemView { background-color: #FFFFFF; color: #101828;"
            " border: 1px solid #E4E9F1; border-radius: 9px; outline: none; padding: 4px;"
            " selection-background-color: rgba(225,29,72,0.08); selection-color: #D31647; }"
            "QComboBox QAbstractItemView::item { padding: 8px 12px; border-radius: 6px;"
            " color: #101828; background-color: #FFFFFF; }"
            "QComboBox QAbstractItemView::item:hover { background-color: #F3F5F9; color: #101828; }"
            "QComboBox QAbstractItemView::item:selected { background-color: rgba(225,29,72,0.08); color: #D31647; }"
        )
    return (
        "QComboBox { padding: 10px 14px; border: 1px solid #243244; border-radius: 8px;"
        " background-color: #1F2937; color: #F9FAFB; font-size: 13px; }"
        "QComboBox:focus { border: 1px solid #E11D48; }"
        "QComboBox::drop-down { width: 28px; border-left: none; background: transparent; }"
        "QComboBox QAbstractItemView { background-color: #1F2937; color: #F9FAFB;"
        " border: 1px solid #243244; border-radius: 8px; outline: none; padding: 4px;"
        " selection-background-color: rgba(225,29,72,0.15); selection-color: #E11D48; }"
        "QComboBox QAbstractItemView::item { padding: 8px 12px; border-radius: 6px;"
        " color: #F9FAFB; background-color: #1F2937; }"
        "QComboBox QAbstractItemView::item:hover { background-color: #243244; color: #F9FAFB; }"
        "QComboBox QAbstractItemView::item:selected { background-color: rgba(225,29,72,0.15); color: #E11D48; }"
    )


def _step_inactive_fg():
    """Foreground colour for an inactive step dot/label in the progress header."""
    return "#98A2B3" if _is_light() else "#6B7280"


def _step_line_inactive():
    """Qt stylesheet for the connector line between two inactive steps."""
    return "background: %s; margin-top: 13px;" % ("#E4E9F1" if _is_light() else "#243244")


# Ordered wizard step titles; index into this drives the whole modal flow.
_STEPS = ["Customer", "Event", "Menu", "Payment"]



def _section_label(text):
    """Build a QLabel styled (via objectName) as a step's section heading."""
    lbl = QLabel(text)
    lbl.setObjectName("sectionLabel")
    return lbl


def _segment_button_style(selected=False, left=True):
    """Return stylesheet for segment buttons (Packages / Custom Menu).
    left=True for the left segment, False for the right.
    """
    # Round only the outer corners so the two segments meet flush in the middle.
    radius = ("border-top-left-radius: 9px; border-bottom-left-radius: 9px;"
              " border-top-right-radius: 0px; border-bottom-right-radius: 0px;") if left else \
             ("border-top-right-radius: 9px; border-bottom-right-radius: 9px;"
              " border-top-left-radius: 0px; border-bottom-left-radius: 0px;")
    if selected:
        return ("background: #E11D48; color: #FFFFFF; border: 1px solid #E11D48;"
                " font-weight: 700; padding: 10px 16px; " + radius)
    if _is_light():
        return ("background: #FFFFFF; color: #46536B; border: 1px solid #D8DFEA;"
                " padding: 10px 16px; " + radius)
    return ("background: #111827; color: #F9FAFB; border: 1px solid #243244;"
            " padding: 10px 16px; " + radius)


def _field_label(text):
    """Build a QLabel styled (via objectName) as an individual field caption."""
    lbl = QLabel(text)
    lbl.setObjectName("fieldLabel")
    return lbl


# Short survey-option values (as stored in ``bk_survey_source``'s JSON array)
# mapped to their human-readable labels, mirroring utils.repository's
# _SURVEY_SOURCE_LABELS mapping used for the reports chart.
_SURVEY_SOURCE_LABELS = {
    "previous_client": "Previous Client / Rebooking",
    "rebooking": "Previous Client / Rebooking",
    "word_of_mouth": "Word of Mouth / Personal Referral",
    "personal_referral": "Word of Mouth / Personal Referral",
    "social_media": "Social Media",
    "search_engine": "Search Engine",
    "online_advertising": "Online Advertising or Media",
    "online_advertising_or_media": "Online Advertising or Media",
    "events_local_community": "Events & Local Community",
    "events_and_local_community": "Events & Local Community",
    "online_reviews": "Online Reviews & Recommendations",
    "online_reviews_recommendations": "Online Reviews & Recommendations",
}


def _format_survey_sources(raw):
    """Turn a stored ``bk_survey_source`` value into a display string.

    The value is normally a JSON array string like
    ``["word_of_mouth","social_media"]``, but may be empty/NULL for older
    bookings, or (defensively) a plain legacy string. Returns "" when there's
    nothing worth showing.
    """
    if not raw:
        return ""
    raw = str(raw).strip()
    if not raw:
        return ""

    values = None
    try:
        import json
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            values = parsed
        elif isinstance(parsed, str):
            values = [parsed]
    except Exception:
        values = None

    if values is None:
        # Not valid JSON — treat as a plain legacy string value.
        values = [raw]

    labels = []
    for v in values:
        if not isinstance(v, str) or not v.strip():
            continue
        key = v.strip().lower().replace(" ", "_").replace("-", "_")
        labels.append(_SURVEY_SOURCE_LABELS.get(key, v.strip()))

    return ", ".join(labels)


def _input(placeholder="", fixed_height=38):
    """Create a QLineEdit with the given placeholder text and fixed height."""
    f = QLineEdit()
    f.setPlaceholderText(placeholder)
    f.setFixedHeight(fixed_height)
    return f


class StepIndicator(QWidget):
    """Horizontal numbered progress header (dot + label per step, connector lines).

    Renders one circular "dot" and caption for each step name, joined by lines.
    ``set_step`` recolours dots/lines to reflect done / current / upcoming state.
    """

    def __init__(self, steps, parent=None):
        """Build the dots, labels and connector lines for ``steps`` (list of names).

        All widgets start in the inactive style; call ``set_step`` to highlight.
        """
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._labels = []
        self._dots = []
        self._lines = []

        for i, step in enumerate(steps):
            col = QVBoxLayout()
            col.setSpacing(4)
            col.setAlignment(Qt.AlignHCenter)

            fg = _step_inactive_fg()
            dot = QLabel()
            dot.setFixedSize(28, 28)
            dot.setAlignment(Qt.AlignCenter)
            dot.setStyleSheet(f"border-radius: 14px; background: transparent; color: {fg}; font-weight: 700; font-size: 12px; border: 2px solid {fg};")
            dot.setText(str(i + 1))

            lbl = QLabel(step)
            lbl.setAlignment(Qt.AlignHCenter)
            lbl.setStyleSheet(f"color: {fg}; font-size: 11px; font-weight: 600;")
            lbl.setObjectName("stepLblInactive")

            col.addWidget(dot, alignment=Qt.AlignHCenter)
            col.addWidget(lbl, alignment=Qt.AlignHCenter)

            self._dots.append(dot)
            self._labels.append(lbl)

            w = QWidget()
            w.setLayout(col)
            layout.addWidget(w)

            if i < len(steps) - 1:
                line = QFrame()
                line.setFrameShape(QFrame.HLine)
                line.setFixedHeight(2)
                line.setStyleSheet(_step_line_inactive())
                line.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                layout.addWidget(line)
                self._lines.append(line)

    def set_step(self, index):
        """Highlight the wizard at step ``index``.

        Steps before ``index`` render as completed (green check), the step at
        ``index`` renders active (rose), and later steps stay inactive/grey.
        Connector lines before ``index`` also turn green. No return value.
        """
        fg = _step_inactive_fg()
        done_fg = "#16A34A" if _is_light() else "#22C55E"
        for i, (dot, lbl) in enumerate(zip(self._dots, self._labels)):
            if i < index:  # already-completed step -> green with a check mark
                dot.setStyleSheet(f"border-radius: 14px; background: {done_fg}; color: #FFFFFF; font-weight: 700; font-size: 12px; border: 2px solid {done_fg};")
                dot.setText("✓")
                lbl.setStyleSheet(f"color: {done_fg}; font-size: 11px; font-weight: 600;")
            elif i == index:  # currently active step -> rose accent, keeps its number
                dot.setStyleSheet("border-radius: 14px; background: #E11D48; color: #FFFFFF; font-weight: 700; font-size: 12px; border: 2px solid #E11D48;")
                dot.setText(str(i + 1))
                lbl.setStyleSheet("color: #E11D48; font-size: 11px; font-weight: 700;")
            else:  # upcoming step -> inactive/grey outline
                dot.setStyleSheet(f"border-radius: 14px; background: transparent; color: {fg}; font-weight: 700; font-size: 12px; border: 2px solid {fg};")
                dot.setText(str(i + 1))
                lbl.setStyleSheet(f"color: {fg}; font-size: 11px; font-weight: 600;")

        for i, line in enumerate(self._lines):
            line.setStyleSheet(
                f"background: {done_fg}; margin-top: 13px;" if i < index else _step_line_inactive()
            )


def _make_step_scroll(content_widget):
    """Wrap a step widget in its own isolated QScrollArea.
    This ensures each step's scroll is completely independent —
    a long Menu tab will never push a scrollbar into Customer/Event/Payment.
    """
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.NoFrame)
    sa.setStyleSheet(
        "QScrollArea { background: transparent; border: none; }"
        "QScrollBar:vertical { width: 6px; border-radius: 3px; }"
        "QScrollBar::handle:vertical { background: rgba(148,163,184,0.42); border-radius: 3px; min-height: 28px; }"
        "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }"
    )
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    sa.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    sa.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    sa.setWidget(content_widget)
    return sa


class BookingModal(QDialog):
    """Frameless 4-step modal dialog for creating or editing a booking.

    Emits ``booking_saved`` (a dict) when the final step is confirmed. When
    ``booking_data`` is provided the dialog runs in edit mode and pre-fills all
    fields from it. Steps are held in a ``QStackedWidget``; steps 2 (Menu) and
    3 (Payment) are built lazily the first time they are shown.
    """

    # Emitted on save with the flattened booking dict (see ``_save``).
    booking_saved = Signal(dict)
    cancelled = Signal()

    def __init__(self, parent=None, booking_data=None, embedded: bool = False):
        """Set up window chrome, sizing and all eagerly-built widgets.

        Args:
            parent: Optional parent widget.
            booking_data: Existing booking dict to edit; falsy => "new booking".
            embedded: When True, render as an inline page widget instead of a popup dialog.

        Side effects: reads customers/occasions via ``repo``, builds steps 0 & 1
        immediately (2 & 3 are placeholders built on demand), and shows the first step.
        """
        super().__init__(parent)
        self._embedded = bool(embedded)
        self._booking_data = booking_data or {}
        self._edit_mode = bool(booking_data)  # truthy booking_data => editing existing
        self.setWindowTitle("Edit Booking" if self._edit_mode else "New Booking")
        if self._embedded:
            self.setWindowFlags(Qt.Widget)
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        else:
            self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.setModal(True)

            # Cap dialog height to 90% of the screen (or 920px) so it never overflows.
            screen = QApplication.primaryScreen()
            screen_h = screen.availableGeometry().height() if screen else 900
            max_h = min(int(screen_h * 0.90), 920)
            self.setFixedWidth(760)
            self.setMinimumHeight(520)
            self.setMaximumHeight(max_h)

        self._step = 0                     # index into _STEPS of the visible step
        self._data = {}
        self._addon_items = []             # (row_widget, name_edit, amount_edit) tuples
        self._pkg_selected_dishes = {}     # package_id -> list of chosen dish names
        # Order Type ("package" | "food_tray" | "food_set") drives which Menu-step
        # pane is shown; separate from the legacy Packages/Custom segment switch.
        self._order_type = "package"
        self._step2_dirty = False          # set True when Order Type changes after step 2 was built
        self._fs_set_packages = []         # Food Set pane: predefined pkg_is_set=1 packages
        self._fs_qty_spins = {}            # Food Set pane: package_id -> QSpinBox (quantity)
        self._fs_dish_selected = {}        # Food Set pane: package_id -> list of chosen dish names
        self._fs_cat_lookup = {}           # Food Set pane: dish name (lower) -> category
        self._occasions = repo.get_all_occasions()
        if self._edit_mode and self._booking_data:
            # Seed the per-package dish cache from the booking being edited so the
            # Menu step shows the previously chosen dishes pre-checked.
            b_pkg_id = self._booking_data.get("package_id")
            b_dishes = self._booking_data.get("dishes") or []
            if b_pkg_id and b_dishes:
                self._pkg_selected_dishes[b_pkg_id] = [d.get("name") for d in b_dishes if d.get("name")]
            b_menu_type = str(self._booking_data.get("menu_type") or "").strip().lower()
            if b_menu_type in ("food_tray", "food_set", "food_service"):
                self._order_type = b_menu_type
            # Seed the Food Set dish-selection cache from the booking being edited.
            for s in (self._booking_data.get("sets") or []):
                sid = s.get("set_id")
                dish_names = [d.get("name") for d in (s.get("dishes") or []) if d.get("name")]
                if sid is not None and dish_names:
                    self._fs_dish_selected[sid] = dish_names


        # Inherit the app-wide stylesheet so the frameless card matches the theme.
        self.setStyleSheet(QApplication.instance().styleSheet() if QApplication.instance() else "")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._container = QFrame()
        self._container.setObjectName("modalCard")

        container_layout = QVBoxLayout(self._container)
        container_layout.setContentsMargins(24, 18, 24, 16)
        container_layout.setSpacing(12)

        from components.loading_overlay import LoadingOverlay
        self._overlay = LoadingOverlay(parent=self._container, text="Saving reservation & updating schedule...")

        title_row = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self._title_lbl = QLabel("Edit Booking" if self._edit_mode else "New Booking")
        self._title_lbl.setObjectName("h2")
        title_col.addWidget(self._title_lbl)
        self._subtitle_lbl = QLabel()
        self._subtitle_lbl.setObjectName("subtitle")
        title_col.addWidget(self._subtitle_lbl)
        title_row.addLayout(title_col)
        title_row.addStretch()
        if self._embedded:
            back_list_btn = QPushButton("  Back to Orders & Bookings")
            back_list_btn.setObjectName("secondaryButton")
            back_list_btn.setIcon(btn_icon_secondary("chevron-left"))
            back_list_btn.setIconSize(QSize(14, 14))
            back_list_btn.setCursor(Qt.PointingHandCursor)
            back_list_btn.clicked.connect(self.reject)
            title_row.addWidget(back_list_btn, alignment=Qt.AlignVCenter)
        else:
            close_btn = QPushButton()
            close_btn.setIcon(get_icon("close", color="#98A2B3", size=QSize(16, 16)))
            close_btn.setIconSize(QSize(16, 16))
            close_btn.setFixedSize(30, 30)
            close_btn.setObjectName("modalCloseBtn")
            close_btn.setCursor(Qt.PointingHandCursor)
            close_btn.clicked.connect(self.reject)
            title_row.addWidget(close_btn, alignment=Qt.AlignTop)
        container_layout.addLayout(title_row)

        self._step_indicator = StepIndicator(_STEPS)
        container_layout.addWidget(self._step_indicator)

        div = QFrame()
        div.setObjectName("divider")
        container_layout.addWidget(div)

        # Each step gets its own isolated QScrollArea so scrollbars on one step
        # never affect other steps (e.g. Menu with many packages won't bleed into Customer tab).
        self._stack = QStackedWidget()
        self._stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        # Parallel arrays: the content widget and its scroll wrapper per step.
        self._step_widgets = [None, None, None, None]
        self._step_scrolls = [None, None, None, None]
        # Only steps 0 and 1 are built up front; 2 and 3 are built on first visit.
        self._step_widgets[0] = self._build_step0()
        self._step_widgets[1] = self._build_step1()
        self._step_scrolls[0] = _make_step_scroll(self._step_widgets[0])
        self._step_scrolls[1] = _make_step_scroll(self._step_widgets[1])
        self._stack.addWidget(self._step_scrolls[0])
        self._stack.addWidget(self._step_scrolls[1])
        for _ in range(2):
            self._stack.addWidget(QWidget())  # placeholder; replaced lazily
        container_layout.addWidget(self._stack, 1)

        footer_div = QFrame()
        footer_div.setObjectName("divider")
        container_layout.addWidget(footer_div)

        nav_row = QHBoxLayout()
        nav_row.setSpacing(12)
        self._btn_back = QPushButton("  Back")
        self._btn_back.setObjectName("secondaryButton")
        self._btn_back.setIcon(btn_icon_secondary("chevron-left"))
        self._btn_back.setIconSize(QSize(14, 14))
        self._btn_back.setMinimumWidth(96)
        self._btn_back.setCursor(Qt.PointingHandCursor)
        self._btn_back.setVisible(False)
        self._btn_back.clicked.connect(self._go_back)

        self._step_hint = QLabel()
        self._step_hint.setObjectName("muted")

        self._btn_next = QPushButton("Next  ")
        self._btn_next.setObjectName("primaryButton")
        self._btn_next.setIcon(get_icon("chevron-right", color="#F9FAFB", size=QSize(14, 14)))
        self._btn_next.setIconSize(QSize(14, 14))
        self._btn_next.setMinimumWidth(130)
        self._btn_next.setCursor(Qt.PointingHandCursor)
        self._btn_next.clicked.connect(self._go_next)

        nav_row.addWidget(self._btn_back)
        nav_row.addStretch()
        nav_row.addWidget(self._step_hint)
        nav_row.addStretch()
        nav_row.addWidget(self._btn_next)
        container_layout.addLayout(nav_row)

        outer.addWidget(self._container)
        self._refresh_step()

    def _ensure_step_built(self, idx: int):
        """Lazily build step ``idx`` and swap it into the stack if not already built.

        Returns the step's content widget (or None for an out-of-range index).
        For steps 2/3 this replaces the placeholder QWidget inserted in __init__
        with the real, scroll-wrapped step and deletes the placeholder.
        """
        if idx < 0 or idx >= len(self._step_widgets):
            return None
        if self._step_widgets[idx] is not None:
            return self._step_widgets[idx]  # already built -> reuse
        builders = [self._build_step0, self._build_step1, self._build_step2, self._build_step3]
        w = builders[idx]()
        self._step_widgets[idx] = w
        sa = _make_step_scroll(w)
        self._step_scrolls[idx] = sa
        # Replace the placeholder widget occupying this stack slot with the real one.
        old = self._stack.widget(idx)
        self._stack.removeWidget(old)
        self._stack.insertWidget(idx, sa)
        if old:
            old.deleteLater()
        return w

    def showEvent(self, event):
        """Animate the dialog open (and auto-center) the first time it is shown."""
        super().showEvent(event)
        if not getattr(self, "_embedded", False):
            animate_dialog_open(self, duration=240, auto_center=True)
        # Do NOT pre-build steps 2/3 eagerly — lazy build on navigate prevents
        # tall hidden steps from inflating the stack height for other tabs.

    def reject(self):
        if getattr(self, "_embedded", False):
            self.cancelled.emit()
        else:
            super().reject()

    def accept(self):
        if not getattr(self, "_embedded", False):
            super().accept()



    def _build_step0(self):
        """Build step 0 (Customer): customer search + contact/email/address fields.

        Returns the step's content QWidget. In edit mode it pre-selects the
        customer whose name matches the booking being edited.
        """
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(w)
        lay.setSpacing(12)
        lay.setContentsMargins(0, 0, 0, 0)

        lay.addWidget(_section_label("Customer Information"))

        note = QLabel("Select an existing customer. To add a new customer, go to the Customers module first.")
        note.setStyleSheet(
            "color:%s;font-size:11px;" % ("#B45309" if _is_light() else "#F59E0B")
        )
        note.setWordWrap(True)
        lay.addWidget(note)

        lay.addWidget(_field_label("Select Customer *"))
        self._customers = repo.get_all_customers() or []
        self.f_customer_search = CustomerSearchWidget()
        self.f_customer_search.load_customers(self._customers)
        self.f_customer_search.customer_selected.connect(self._on_customer_selected)
        self.f_customer_search.customer_cleared.connect(self._on_customer_cleared)
        lay.addWidget(self.f_customer_search)

        row = QHBoxLayout()
        row.setSpacing(16)
        left = QVBoxLayout()
        left.addWidget(_field_label("Contact Number"))
        self.f_contact = _input("+63 9XX XXX XXXX")
        left.addWidget(self.f_contact)

        right = QVBoxLayout()
        right.addWidget(_field_label("Email"))
        self.f_email = _input("email@example.com")
        right.addWidget(self.f_email)

        row.addLayout(left)
        row.addLayout(right)
        lay.addLayout(row)

        lay.addWidget(_field_label("Address"))
        self.f_address = _input("Street, Barangay, City")
        lay.addWidget(self.f_address)
        lay.addStretch()

        if self._edit_mode:
            # Re-select the previously booked customer by matching their name.
            name = self._booking_data.get("name", "")
            match = next((c for c in self._customers if c.get("name") == name), None)
            if match:
                self.f_customer_search.set_customer(match)
                self._on_customer_selected(match)

        return w

    def _on_customer_selected(self, data: dict):
        """Populate contact/email/address from the chosen customer ``data`` dict.

        Also seeds the venue with the customer's address only if the venue field
        exists and is still empty. Clears any "no customer" validation error.
        """
        if data.get("contact"):
            self.f_contact.setText(str(data.get("contact", "")))
        if data.get("email"):
            self.f_email.setText(str(data.get("email", "")))
        if data.get("address"):
            self.f_address.setText(str(data.get("address", "")))
            if hasattr(self, "f_venue") and not self.f_venue.text().strip():
                self.f_venue.setText(str(data.get("address", "")))
        self.f_customer_search.clear_error()

    def _on_customer_cleared(self):
        """Reset contact/email/address fields when the customer selection is cleared."""
        self.f_contact.clear()
        self.f_email.clear()
        self.f_address.clear()

    def _build_step1(self):
        """Build step 1 (Event): occasion, venue, date/time, pax, motif and notes.

        Returns the step's content QWidget. In edit mode it parses and restores
        the stored date/time strings, pax, occasion, venue, motif and notes,
        then runs an initial date-availability check.
        """
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(w)
        lay.setSpacing(12)
        lay.setContentsMargins(0, 0, 0, 0)

        lay.addWidget(_section_label("Event Details"))

        # Order Type selector: drives which Menu-step pane is shown (Packages /
        # Food Tray / Food Set). Separate from the Occasion combo below, which
        # stays purely for reporting/labeling.
        order_row = QHBoxLayout()
        order_row.setSpacing(16)
        ov = QVBoxLayout()
        ov.addWidget(_field_label("Order Type *"))
        self.f_order_type = QComboBox()
        self.f_order_type.setFixedHeight(38)
        self.f_order_type.setStyleSheet(_combo_style())
        self.f_order_type.addItems(["Packages", "Food Tray", "Food Set", "Food and Services"])
        _ot_map = {"package": "Packages", "food_tray": "Food Tray", "food_set": "Food Set", "food_service": "Food and Services"}
        _ot_idx = self.f_order_type.findText(_ot_map.get(self._order_type, "Packages"))
        if _ot_idx >= 0:
            self.f_order_type.setCurrentIndex(_ot_idx)
        self.f_order_type.currentIndexChanged.connect(self._on_order_type_changed)
        ov.addWidget(self.f_order_type)
        order_row.addLayout(ov)
        order_row.addStretch()
        lay.addLayout(order_row)

        row1 = QHBoxLayout()
        row1.setSpacing(16)
        v1 = QVBoxLayout()
        v1.addWidget(_field_label("Occasion *"))
        self.f_occasion = QComboBox()
        self.f_occasion.setFixedHeight(38)
        self.f_occasion.setEditable(True)
        if self.f_occasion.lineEdit():
            self.f_occasion.lineEdit().setPlaceholderText("Select or Type Occasion...")
        self.f_occasion.setStyleSheet(_combo_style())
        self._occasions = repo.get_all_occasions() or []
        if "Food and Services" not in self._occasions:
            self._occasions.insert(0, "Food and Services")
        self.f_occasion.addItems(self._occasions)
        self.f_occasion.currentTextChanged.connect(self._on_occasion_changed)
        v1.addWidget(self.f_occasion)
        v2 = QVBoxLayout()
        v2.addWidget(_field_label("Venue (Leave blank or 'To be followed')"))
        self.f_venue = _input("Event Location / Venue")
        v2.addWidget(self.f_venue)
        row1.addLayout(v1)
        row1.addLayout(v2)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(12)

        v3 = QVBoxLayout()
        v3.setSpacing(4)
        v3.addWidget(_field_label("Event Date *"))
        self.f_date = QDateEdit(QDate.currentDate())
        self.f_date.setCalendarPopup(True)
        self.f_date.setFixedHeight(38)
        self.f_date.setMinimumWidth(115)
        v3.addWidget(self.f_date)

        v4 = QVBoxLayout()
        v4.setSpacing(4)
        v4.addWidget(_field_label("Start Time"))
        self.f_time = QTimeEdit(QTime(18, 0))
        self.f_time.setDisplayFormat("hh:mm AP")
        self.f_time.setFixedHeight(38)
        self.f_time.setMinimumWidth(105)
        v4.addWidget(self.f_time)

        v4b = QVBoxLayout()
        v4b.setSpacing(4)
        end_top = QHBoxLayout()
        end_top.setContentsMargins(0, 0, 0, 0)
        end_top.setSpacing(4)
        self.chk_end_time = QCheckBox("Set End Time")
        self.chk_end_time.setStyleSheet("font-size: 11px; font-weight: 600; color: #94A3B8;")
        end_top.addWidget(self.chk_end_time)
        v4b.addLayout(end_top)
        self.f_end_time = QTimeEdit(QTime(22, 0))
        self.f_end_time.setDisplayFormat("hh:mm AP")
        self.f_end_time.setFixedHeight(38)
        self.f_end_time.setMinimumWidth(105)
        self.f_end_time.setEnabled(False)  # end time is opt-in via the checkbox
        self.chk_end_time.toggled.connect(self.f_end_time.setEnabled)
        v4b.addWidget(self.f_end_time)

        v5 = QVBoxLayout()
        v5.setSpacing(4)
        self.lbl_pax_field = _field_label("No. of Pax *")
        v5.addWidget(self.lbl_pax_field)
        self.f_pax = QSpinBox()
        self.f_pax.setRange(1, 2000)
        self.f_pax.setValue(100)
        self.f_pax.setFixedHeight(38)
        self.f_pax.setMinimumWidth(90)
        v5.addWidget(self.f_pax)

        row2.addLayout(v3, 3)
        row2.addLayout(v4, 2)
        row2.addLayout(v4b, 2)
        row2.addLayout(v5, 2)
        lay.addLayout(row2)

        # Pickup / Drop-off time (opt-in, like End Time) + No. of Sets
        row3 = QHBoxLayout()
        row3.setSpacing(12)

        vpt = QVBoxLayout()
        vpt.setSpacing(4)
        pt_top = QHBoxLayout()
        pt_top.setContentsMargins(0, 0, 0, 0)
        pt_top.setSpacing(4)
        self.chk_pickup_time = QCheckBox("Pickup Time")
        self.chk_pickup_time.setStyleSheet("font-size: 11px; font-weight: 600; color: #94A3B8;")
        pt_top.addWidget(self.chk_pickup_time)
        vpt.addLayout(pt_top)
        self.f_pickup_time = QTimeEdit(QTime(10, 0))
        self.f_pickup_time.setDisplayFormat("hh:mm AP")
        self.f_pickup_time.setFixedHeight(38)
        self.f_pickup_time.setMinimumWidth(105)
        self.f_pickup_time.setEnabled(False)  # pickup time is opt-in via the checkbox
        self.chk_pickup_time.toggled.connect(self.f_pickup_time.setEnabled)
        vpt.addWidget(self.f_pickup_time)

        vdt = QVBoxLayout()
        vdt.setSpacing(4)
        dt_top = QHBoxLayout()
        dt_top.setContentsMargins(0, 0, 0, 0)
        dt_top.setSpacing(4)
        self.chk_dropoff_time = QCheckBox("Drop-off Time")
        self.chk_dropoff_time.setStyleSheet("font-size: 11px; font-weight: 600; color: #94A3B8;")
        dt_top.addWidget(self.chk_dropoff_time)
        vdt.addLayout(dt_top)
        self.f_dropoff_time = QTimeEdit(QTime(22, 0))
        self.f_dropoff_time.setDisplayFormat("hh:mm AP")
        self.f_dropoff_time.setFixedHeight(38)
        self.f_dropoff_time.setMinimumWidth(105)
        self.f_dropoff_time.setEnabled(False)  # drop-off time is opt-in via the checkbox
        self.chk_dropoff_time.toggled.connect(self.f_dropoff_time.setEnabled)
        vdt.addWidget(self.f_dropoff_time)

        vns = QVBoxLayout()
        vns.setSpacing(4)
        vns.addWidget(_field_label("No. of Sets"))
        self.f_num_sets = QSpinBox()
        self.f_num_sets.setRange(0, 2000)
        self.f_num_sets.setValue(0)
        self.f_num_sets.setFixedHeight(38)
        self.f_num_sets.setMinimumWidth(90)
        vns.addWidget(self.f_num_sets)

        row3.addLayout(vpt, 2)
        row3.addLayout(vdt, 2)
        row3.addLayout(vns, 2)
        row3.addStretch(1)
        lay.addLayout(row3)

        # Date Conflict / Availability Notification Banner
        self.lbl_date_warning = QLabel()
        self.lbl_date_warning.setWordWrap(True)
        self.lbl_date_warning.hide()
        lay.addWidget(self.lbl_date_warning)
        self.f_date.dateChanged.connect(self._check_date_availability)

        lay.addWidget(_field_label("🎨 Theme & Motif"))
        self.f_motif = _input("e.g. Royal Blue & Gold, Dusty Pink, Rustic Green, Ivory...")
        lay.addWidget(self.f_motif)

        lay.addWidget(_field_label("Event Special Notes / Requests"))
        self.f_notes = QTextEdit()
        self.f_notes.setPlaceholderText("e.g. Twin Babies, Big Venue setup, VIP table layout...")
        self.f_notes.setFixedHeight(60)
        self.f_notes.setStyleSheet(_notes_style())
        lay.addWidget(self.f_notes)

        # Read-only "How did you hear about us?" info row (tablet survey
        # answer). Only shown when there's an actual value to display —
        # old bookings have no survey data, so the row is just omitted.
        self.lbl_survey_source = QLabel()
        self.lbl_survey_source.setWordWrap(True)
        self.lbl_survey_source.setStyleSheet("color: #64748B; font-size: 12px; font-weight: 600;")
        self.lbl_survey_source.hide()
        lay.addWidget(self.lbl_survey_source)

        lay.addStretch()

        if self._edit_mode:
            # Stored date may be in any of several formats; try each until one parses.
            raw_date = str(self._booking_data.get("date") or self._booking_data.get("event_date") or "")
            for fmt in ("MMM dd, yyyy", "yyyy-MM-dd", "yyyy-MM-dd HH:mm:ss", "MM/dd/yyyy"):
                d = QDate.fromString(raw_date, fmt)
                if d.isValid():
                    self.f_date.setDate(d)
                    break
            raw_time = str(self._booking_data.get("time") or self._booking_data.get("event_time") or "")
            for fmt in ("h:mm AP", "hh:mm AP", "h:mm A", "hh:mm A", "HH:mm:ss", "HH:mm"):
                t = QTime.fromString(raw_time, fmt)
                if t.isValid():
                    self.f_time.setTime(t)
                    break
            raw_end = str(self._booking_data.get("event_end_time") or self._booking_data.get("end_time") or "")
            if raw_end:
                for fmt in ("h:mm AP", "hh:mm AP", "h:mm A", "hh:mm A", "HH:mm:ss", "HH:mm"):
                    t_end = QTime.fromString(raw_end, fmt)
                    if t_end.isValid():
                        self.f_end_time.setTime(t_end)
                        self.chk_end_time.setChecked(True)
                        break
            try:
                self.f_pax.setValue(int(self._booking_data.get("pax", 100)))
            except (ValueError, TypeError):
                pass

            # Pickup / Drop-off time + No. of sets (new data-contract fields).
            raw_pickup = str(self._booking_data.get("pickup_time") or "")
            if raw_pickup:
                for fmt in ("h:mm AP", "hh:mm AP", "h:mm A", "hh:mm A", "HH:mm:ss", "HH:mm"):
                    t_pick = QTime.fromString(raw_pickup, fmt)
                    if t_pick.isValid():
                        self.f_pickup_time.setTime(t_pick)
                        self.chk_pickup_time.setChecked(True)
                        break
            raw_dropoff = str(self._booking_data.get("dropoff_time") or "")
            if raw_dropoff:
                for fmt in ("h:mm AP", "hh:mm AP", "h:mm A", "hh:mm A", "HH:mm:ss", "HH:mm"):
                    t_drop = QTime.fromString(raw_dropoff, fmt)
                    if t_drop.isValid():
                        self.f_dropoff_time.setTime(t_drop)
                        self.chk_dropoff_time.setChecked(True)
                        break
            try:
                self.f_num_sets.setValue(int(self._booking_data.get("num_sets") or 0))
            except (ValueError, TypeError):
                pass

            # Strip any machine-appended add-ons out of the notes so
            # only the human-written notes show; add-ons are restored separately in step 3.
            notes_raw = str(self._booking_data.get("notes", "") or "")
            _, clean_notes = repo.extract_and_clean_addons(notes_raw)
            self.f_notes.setPlainText(clean_notes)

            survey_label = _format_survey_sources(self._booking_data.get("survey_source"))
            if survey_label:
                self.lbl_survey_source.setText(f"Heard about us: {survey_label}")
                self.lbl_survey_source.show()

            # Robust case-insensitive occasion selection
            occasion_val = str(self._booking_data.get("occasion", "") or "").strip()
            found_idx = -1
            for i in range(self.f_occasion.count()):
                if self.f_occasion.itemText(i).strip().lower() == occasion_val.lower():
                    found_idx = i
                    break
            if found_idx >= 0:
                self.f_occasion.setCurrentIndex(found_idx)
            elif occasion_val:
                # Occasion not in the predefined list -> inject it so it can be selected.
                self.f_occasion.insertItem(0, occasion_val)
                self.f_occasion.setCurrentIndex(0)

            from components.color_picker_widget import clean_motif_name
            raw_motif = str(self._booking_data.get("motif") or self._booking_data.get("color_theme") or self._booking_data.get("color") or "")
            motif_init = clean_motif_name(raw_motif)
            if motif_init and motif_init.lower() != "standard":
                self.f_motif.setText(motif_init)
            else:
                self.f_motif.setText(motif_init or "Standard")

        # Initial date conflict check
        self._check_date_availability()
        self._update_pax_set_labels()
        return w

    def _check_date_availability(self):
        """Show/hide the amber schedule-conflict banner for the selected event date.

        Queries ``repo.get_date_bookings_summary`` and, when other events already
        exist on that date, displays a warning summarising up to 3 of them plus a
        total-pax figure. Any error is swallowed and simply hides the banner.
        """
        if not hasattr(self, "lbl_date_warning") or not hasattr(self, "f_date"):
            return
        try:
            d_val = self.f_date.date().toPython()
            summary = repo.get_date_bookings_summary(d_val)
            if summary.get("count", 0) > 0:
                bk_list = summary.get("bookings", [])
                # Preview the first 3 conflicting events; collapse the rest into a count.
                events_str = "; ".join([f"{b['occasion']} ({b['time']}, {b['pax']}p)" for b in bk_list[:3]])
                if len(bk_list) > 3:
                    events_str += f" and {len(bk_list)-3} more"
                self.lbl_date_warning.setText(
                    f"⚠️ <b>Schedule Warning:</b> {summary['count']} event(s) already booked on this date ({summary['total_pax']} total pax).<br/>"
                    f"<span style='opacity:0.9;'>Existing: {events_str}</span>"
                )
                self.lbl_date_warning.setStyleSheet(
                    "background: rgba(245, 158, 11, 0.16); color: #F59E0B; border: 1px solid rgba(245, 158, 11, 0.4); "
                    "border-radius: 8px; padding: 7px 12px; font-size: 11.5px; margin-top: 4px;"
                )
                self.lbl_date_warning.show()
            else:
                self.lbl_date_warning.hide()
        except Exception:
            self.lbl_date_warning.hide()

    def _on_order_type_changed(self, _idx):
        """React to the Order Type combo (Packages / Food Tray / Food Set / Food and Services).

        Normalizes the selected text into ``self._order_type`` and, if it
        actually changed, marks step 2 (Menu) dirty so it gets rebuilt with
        the matching pane the next time the wizard navigates into it.
        """
        text = self.f_order_type.currentText() if hasattr(self, "f_order_type") else "Packages"
        mapping = {"Packages": "package", "Food Tray": "food_tray", "Food Set": "food_set", "Food and Services": "food_service"}
        new_type = mapping.get(text, "package")
        if new_type != getattr(self, "_order_type", "package"):
            self._order_type = new_type
            self._step2_dirty = True
            if new_type == "food_set" and hasattr(self, "f_occasion"):
                cur_occ = self.f_occasion.currentText().strip()
                if not cur_occ or cur_occ.lower() in ("wedding", "birthday", "corporate"):
                    idx = self.f_occasion.findText("Food Set")
                    if idx >= 0:
                        self.f_occasion.setCurrentIndex(idx)
            elif new_type == "food_service" and hasattr(self, "f_occasion"):
                cur_occ = self.f_occasion.currentText().strip()
                if not cur_occ or cur_occ.lower() in ("wedding", "birthday", "corporate", "food set"):
                    idx = self.f_occasion.findText("Food and Services")
                    if idx >= 0:
                        self.f_occasion.setCurrentIndex(idx)

    def _on_occasion_changed(self, text):
        """Auto-sync Order Type when occasion is set to 'Food Set' or 'Food and Services'."""
        t_lower = str(text).strip().lower()
        if t_lower == "food set":
            if hasattr(self, "f_order_type"):
                idx = self.f_order_type.findText("Food Set")
                if idx >= 0 and self.f_order_type.currentIndex() != idx:
                    self.f_order_type.setCurrentIndex(idx)
        elif t_lower in ("food and services", "food & services", "food and service"):
            if hasattr(self, "f_order_type"):
                idx = self.f_order_type.findText("Food and Services")
                if idx >= 0 and self.f_order_type.currentIndex() != idx:
                    self.f_order_type.setCurrentIndex(idx)

    def _build_step2(self):
        """Build step 2 (Menu): a Packages/Custom Menu segmented switch.

        The "Packages" pane lists selectable package cards plus an inline dish
        customiser box; the "Custom Menu" pane lists priced menu items with
        checkboxes. Returns the step's content QWidget and selects the first
        package (if any) by default.
        """
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(w)
        lay.setSpacing(12)
        lay.setContentsMargins(0, 0, 0, 0)

        lay.addWidget(_section_label("Menu Selection"))

        # Order Type ("package" | "food_tray" | "food_set") selected on step 1
        # decides which pane this step shows. Food Set gets a dedicated
        # "Choose Sets" pane entirely replacing the Packages/Custom switch.
        order_type = getattr(self, "_order_type", "package")
        self._step2_built_for_type = order_type
        if order_type == "food_set":
            self._populate_food_set_step(lay)
            return w

        type_row = QHBoxLayout()
        type_row.setSpacing(0)
        self.btn_pkg = QPushButton("Packages")
        self.btn_pkg.setObjectName("segmentLeft")
        self.btn_pkg.setCheckable(True)
        self.btn_pkg.setChecked(True)
        self.btn_pkg.setStyleSheet(_segment_button_style(selected=True, left=True))
        self.btn_custom = QPushButton("Custom Menu")
        self.btn_custom.setObjectName("segmentRight")
        self.btn_custom.setCheckable(True)
        self.btn_custom.setStyleSheet(_segment_button_style(selected=False, left=False))
        type_row.addWidget(self.btn_pkg)
        type_row.addWidget(self.btn_custom)
        self._type_row_widget = QWidget()
        self._type_row_widget.setLayout(type_row)
        lay.addWidget(self._type_row_widget)

        self.menu_stack = QStackedWidget()
        self.menu_stack.setStyleSheet("background: transparent;")

        pkg_w = QWidget()
        pkg_w.setStyleSheet("background: transparent;")
        pkg_lay = QVBoxLayout(pkg_w)
        pkg_lay.setSpacing(12)
        pkg_lay.setContentsMargins(0, 0, 8, 0)
        self._pkg_btns = []
        self._pkg_dish_checks = []
        all_pkgs = repo.get_all_packages() or []
        def _is_fs(p):
            n = (p.get("name") or "").lower()
            return bool(p.get("is_food_service") or p.get("pkg_is_food_service") or "food and service" in n or "food & service" in n)

        if order_type == "food_service":
            self._db_packages = [p for p in all_pkgs if _is_fs(p)]
        else:
            self._db_packages = [p for p in all_pkgs if not p.get("is_set") and not _is_fs(p)]

        if not self._db_packages:
            empty_msg = ("No Food and Services packages defined yet.\nAsk the owner to add them in Menu Management."
                         if order_type == "food_service" else
                         "No packages defined yet.\nAsk the owner to add packages in the Menu section.")
            empty_lbl = QLabel(empty_msg)
            empty_lbl.setStyleSheet("color: #98A2B3; font-size: 13px; font-style: italic; padding: 20px;")
            empty_lbl.setAlignment(Qt.AlignCenter)
            pkg_lay.addWidget(empty_lbl)
        else:
            pkg_cards_lbl = QLabel("1. Choose Food & Services Package:" if order_type == "food_service" else "1. Choose Package Tier:")
            pkg_cards_lbl.setStyleSheet("font-weight: 700; font-size: 13px; color: #E11D48; margin-top: 4px;")
            pkg_lay.addWidget(pkg_cards_lbl)

            self._pkg_cards = []
            for i, pkg in enumerate(self._db_packages):
                name = pkg["name"]
                desc = str(pkg.get("description") or "").strip()
                pkg_id = pkg.get("id")
                card = QFrame()
                card.setObjectName("packageCard")
                card.setStyleSheet(_package_card_style(selected=(i == 0)))
                card.setCursor(Qt.PointingHandCursor)
                card_lay = QHBoxLayout(card)
                card_lay.setContentsMargins(16, 12, 16, 12)
                card_lay.setSpacing(12)

                info = QVBoxLayout()
                info.setSpacing(3)
                n_lbl = QLabel(name)
                n_lbl.setStyleSheet(_package_name_style())

                display_desc = desc if desc else "Min: 1 Set"
                if len(display_desc) > 85:
                    display_desc = display_desc[:82].rstrip() + "..."

                d_lbl = QLabel(display_desc)
                d_lbl.setStyleSheet(_package_desc_style())
                d_lbl.setWordWrap(True)
                if desc:
                    d_lbl.setToolTip(desc)

                dish_badge = QLabel("🍽️ Click to customize menu")
                dish_badge.setStyleSheet("font-size: 11px; font-weight: 600; color: #94A3B8; background: rgba(255, 255, 255, 0.05); border-radius: 4px; padding: 2px 6px;")
                card._dish_badge = dish_badge

                info.addWidget(n_lbl)
                info.addWidget(d_lbl)
                info.addWidget(dish_badge)
                card_lay.addLayout(info, 1)

                price_val = float(pkg.get("price_per_pax", 0))
                # "Food set" packages are priced per set; everything else per head (pax).
                p_unit = "set" if self._is_food_set(pkg.get("name", "")) else "pax"
                p_lbl = QLabel(f"₱{price_val:,.2f}/{p_unit}")
                p_lbl.setStyleSheet("font-size: 13.5px; font-weight: 700; color: #E11D48; margin-right: 6px;")
                card_lay.addWidget(p_lbl)

                actions_layout = QHBoxLayout()
                actions_layout.setSpacing(6)

                sel_btn = QPushButton("Selected" if i == 0 else "Select")
                sel_btn.setObjectName("primaryButton" if i == 0 else "secondaryButton")
                sel_btn.setMinimumWidth(88)
                sel_btn.setCursor(Qt.PointingHandCursor)
                sel_btn.clicked.connect(lambda _, idx=i, c=card: self._select_package(idx, c, open_popup=False))
                actions_layout.addWidget(sel_btn)

                menu_btn = QPushButton("🍽️ Dishes")
                menu_btn.setToolTip("Customize dishes for this package")
                menu_btn.setCursor(Qt.PointingHandCursor)
                menu_btn.setStyleSheet("""
                    QPushButton {
                        background: rgba(225, 29, 72, 0.12);
                        color: #E11D48;
                        border: 1px solid rgba(225, 29, 72, 0.3);
                        border-radius: 6px;
                        font-size: 11.5px;
                        font-weight: 700;
                        padding: 5px 10px;
                    }
                    QPushButton:hover {
                        background: rgba(225, 29, 72, 0.22);
                    }
                """)
                # idx=i / c=card bound as defaults to capture per-iteration values in the lambda.
                menu_btn.clicked.connect(lambda _, idx=i, c=card: (self._select_package(idx, c, open_popup=False), self._open_package_menu_popup(idx)))
                actions_layout.addWidget(menu_btn)

                card_lay.addLayout(actions_layout)

                # Clicking anywhere on the card selects it (without forcing open the popup dialog).
                card.mousePressEvent = lambda e, idx=i, c=card: self._select_package(idx, c, open_popup=False)

                self._pkg_btns.append((card, sel_btn))
                self._pkg_cards.append(card)
                pkg_lay.addWidget(card)

            # ── Package Dishes & Customizer Box ───────────────────────────────
            self._pkg_dishes_box = QFrame()
            self._pkg_dishes_box.setObjectName("cardElevated")
            self._pkg_dishes_box.setStyleSheet(
                "QFrame#cardElevated { background: rgba(255, 255, 255, 0.04); border: 1.5px solid rgba(225, 29, 72, 0.35); border-radius: 12px; padding: 14px; }"
                if not _is_light() else
                "QFrame#cardElevated { background: #F8FAFC; border: 1.5px solid #F4A6B8; border-radius: 12px; padding: 14px; }"
            )
            dishes_box_lay = QVBoxLayout(self._pkg_dishes_box)
            dishes_box_lay.setContentsMargins(14, 12, 14, 12)
            dishes_box_lay.setSpacing(10)

            dh_top = QHBoxLayout()
            dh_top.setSpacing(8)
            self._pkg_dishes_title = QLabel("🍽️ Package Dishes & Menu Customizer")
            self._pkg_dishes_title.setStyleSheet("font-weight: 700; font-size: 13px;")
            dh_top.addWidget(self._pkg_dishes_title, 1)

            btn_popup = QPushButton("🍽️ Open Selection Popup")
            btn_popup.setCursor(Qt.PointingHandCursor)
            btn_popup.setStyleSheet("background: #E11D48; color: white; font-weight: 700; font-size: 11px; padding: 4px 10px; border-radius: 6px; border: none;")
            btn_popup.clicked.connect(lambda: self._open_package_menu_popup(self._selected_pkg))
            dh_top.addWidget(btn_popup)
            dishes_box_lay.addLayout(dh_top)

            dh_actions = QHBoxLayout()
            dh_actions.setSpacing(6)
            self._pkg_dishes_count_lbl = QLabel("")
            self._pkg_dishes_count_lbl.setStyleSheet("font-size: 12px; color: #10B981; font-weight: 600;")
            dh_actions.addWidget(self._pkg_dishes_count_lbl)
            dh_actions.addStretch()

            btn_reset_defaults = QPushButton("✓ Defaults")
            btn_reset_defaults.setCursor(Qt.PointingHandCursor)
            btn_reset_defaults.setStyleSheet("font-size: 11px; padding: 3px 8px; border-radius: 6px;")
            btn_reset_defaults.clicked.connect(self._reset_pkg_dishes_to_default)
            dh_actions.addWidget(btn_reset_defaults)

            btn_sel_all = QPushButton("Select All")
            btn_sel_all.setCursor(Qt.PointingHandCursor)
            btn_sel_all.setStyleSheet("font-size: 11px; padding: 3px 8px; border-radius: 6px;")
            btn_sel_all.clicked.connect(self._select_all_pkg_dishes)
            dh_actions.addWidget(btn_sel_all)

            btn_clr_all = QPushButton("Clear")
            btn_clr_all.setCursor(Qt.PointingHandCursor)
            btn_clr_all.setStyleSheet("font-size: 11px; padding: 3px 8px; border-radius: 6px;")
            btn_clr_all.clicked.connect(self._clear_all_pkg_dishes)
            dh_actions.addWidget(btn_clr_all)
            dishes_box_lay.addLayout(dh_actions)

            self._pkg_dishes_list_w = QWidget()
            self._pkg_dishes_list_w.setStyleSheet("background: transparent;")
            self._pkg_dishes_list_lay = QVBoxLayout(self._pkg_dishes_list_w)
            self._pkg_dishes_list_lay.setContentsMargins(0, 0, 0, 0)
            self._pkg_dishes_list_lay.setSpacing(6)
            dishes_box_lay.addWidget(self._pkg_dishes_list_w)

            pkg_lay.addWidget(self._pkg_dishes_box)

        pkg_lay.addStretch()
        self.menu_stack.addWidget(pkg_w)

        custom_w = QWidget()
        custom_w.setStyleSheet("background: transparent;")
        cus_lay = QVBoxLayout(custom_w)
        cus_lay.setSpacing(10)
        cus_lay.setContentsMargins(0, 0, 0, 0)
        self._custom_checks = []

        try:
            # Prefer DB-backed items; fall back to the local menu_store if empty/errored.
            custom_items = repo.get_available_menu_items()
            if not custom_items:
                custom_items = menu_store.get_available_items()
        except Exception as exc:
            print(f"[BookingModal] Error fetching custom menu items: {exc}")
            custom_items = menu_store.get_available_items()

        if not custom_items:
            empty_lbl = QLabel("No custom menu items found.\nAdd items in the Menu section.")
            empty_lbl.setObjectName("subtitle")
            empty_lbl.setAlignment(Qt.AlignCenter)
            empty_lbl.setContentsMargins(0, 20, 0, 20)
            cus_lay.addWidget(empty_lbl)
        else:
            # Each row is wrapped in its own QWidget (not a bare layout) so it can
            # be hidden/shown later by _apply_custom_menu_filter without touching
            # the checkbox/item data that other code (cost calc, save) reads from
            # self._custom_checks.
            self._custom_rows = []
            for item in custom_items:
                row_w = QWidget()
                row = QHBoxLayout(row_w)
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(12)
                item_name = item.get("item") or item.get("name", "")
                chk = QCheckBox(item_name)
                chk.setStyleSheet(_checkbox_item_style())
                chk.toggled.connect(lambda: self._update_cost())
                cat = QLabel(item.get("category", ""))
                cat.setStyleSheet(_muted_style(11))
                price_val = float(item.get("price", 0))
                p = QLabel(f"₱{price_val:,.0f}")
                p.setStyleSheet(_price_style(12))
                row.addWidget(chk)
                row.addWidget(cat)
                row.addStretch()
                row.addWidget(p)
                self._custom_checks.append((chk, item))
                self._custom_rows.append((row_w, item))
                cus_lay.addWidget(row_w)
        cus_lay.addStretch()
        self.menu_stack.addWidget(custom_w)
        # No package selected yet at initial build -> show every category (a
        # genuinely package-less custom order is unrestricted, same as before).
        self._apply_custom_menu_filter(None)

        self.btn_pkg.clicked.connect(lambda: self._set_menu_mode(0))
        self.btn_custom.clicked.connect(lambda: self._set_menu_mode(1))

        lay.addWidget(self.menu_stack, 1)
        # Default to the first package when packages exist; None means custom mode.
        self._selected_pkg = 0 if self._db_packages else None
        self._last_selected_pkg = self._selected_pkg
        if self._selected_pkg is not None:
            self._update_package_dishes(self._selected_pkg)

        if order_type == "food_tray":
            # Food Tray: skip the Packages pane entirely, force Custom Menu.
            self._type_row_widget.setVisible(False)
            self.btn_pkg.setChecked(False)
            self.btn_custom.setChecked(True)
            self.btn_pkg.setStyleSheet(_segment_button_style(selected=False, left=True))
            self.btn_custom.setStyleSheet(_segment_button_style(selected=True, left=False))
            self.menu_stack.setCurrentIndex(1)
            self._selected_pkg = None
            self._apply_custom_menu_filter(None)
        return w

    # ---- Food Set pane ("Choose Sets" over pkg_is_set=1 packages) ----
    def _get_food_set_packages(self) -> list:
        """Fetch predefined Food Set packages (``packages.pkg_is_set = 1``, Set A-E).

        ``repo.get_all_packages()`` does not expose the ``pkg_is_set`` flag, and
        ``utils/repository.py`` must not be modified, so this reads it directly
        via ``repo.db`` (the same DB helper module repository.py itself uses).
        """
        try:
            rows = repo.db.fetchall(
                "SELECT pkg_id AS id, pkg_name AS name, pkg_price_per_pax AS price_per_pax, "
                "pkg_min_pax AS min_pax, COALESCE(pkg_description, '') AS description "
                "FROM packages WHERE COALESCE(pkg_is_set, 0) = 1 ORDER BY pkg_name ASC"
            ) or []
        except Exception as exc:
            print(f"[BookingModal] Error fetching food set packages: {exc}")
            rows = []
        out = []
        for r in rows:
            r = dict(r)
            out.append({
                "id":            r["id"],
                "name":          r["name"],
                "price_per_pax": float(r.get("price_per_pax") or 0),
                "min_pax":       int(r.get("min_pax") or 1),
                "description":   r.get("description") or "",
            })
        return out

    def _update_badge_style(self, badge_lbl, is_selected):
        """Style the Food Set card checkmark badge."""
        if is_selected:
            badge_lbl.setText("✓ Selected")
            badge_lbl.setStyleSheet(
                "background: #E11D48; color: #FFFFFF; font-size: 11px; font-weight: 700; "
                "border-radius: 12px; padding: 4px 10px; border: 1px solid #E11D48;"
            )
        else:
            badge_lbl.setText("+ Select")
            badge_lbl.setStyleSheet(
                "background: transparent; color: #94A3B8; font-size: 11px; font-weight: 600; "
                "border-radius: 12px; padding: 4px 10px; border: 1px dashed #475569;"
            )

    def _on_fs_card_clicked(self, _event, pkg_id):
        """Clicking the card or badge toggles selection between 0 and 1 (or max allowed)."""
        sp = getattr(self, "_fs_qty_spins", {}).get(pkg_id)
        if not sp:
            return
        if sp.value() > 0:
            sp.setValue(0)
        else:
            target = self.f_num_sets.value() if hasattr(self, "f_num_sets") else 0
            cur_tot = sum(s.value() for s in getattr(self, "_fs_qty_spins", {}).values())
            if target > 0 and cur_tot >= target:
                self._update_fs_summary(f"⚠️ Target limit of {target} set(s) reached. Increase No. of Sets in Event Details or unselect another set first.")
                return
            sp.setValue(1)
        self._on_fs_qty_changed(pkg_id)

    def _on_fs_stepper(self, pkg_id, delta):
        """Increment or decrement food set quantity via [-] and [+] buttons."""
        sp = getattr(self, "_fs_qty_spins", {}).get(pkg_id)
        if not sp:
            return
        if delta < 0:
            sp.setValue(max(0, sp.value() + delta))
        else:
            target = self.f_num_sets.value() if hasattr(self, "f_num_sets") else 0
            cur_tot = sum(s.value() for s in getattr(self, "_fs_qty_spins", {}).values())
            if target > 0 and cur_tot >= target:
                self._update_fs_summary(f"⚠️ Target limit of {target} set(s) reached. Increase No. of Sets in Event Details or unselect another set first.")
                return
            sp.setValue(sp.value() + delta)
        self._on_fs_qty_changed(pkg_id)

    def _on_fs_unselect(self, pkg_id):
        """Unselect a food set by resetting its quantity to 0."""
        sp = getattr(self, "_fs_qty_spins", {}).get(pkg_id)
        if sp:
            sp.setValue(0)
            self._on_fs_qty_changed(pkg_id)

    def _populate_food_set_step(self, lay):
        """Build the "Choose Sets" pane: one card per predefined Food Set
        (Set A-E, ``pkg_is_set=1``) with click-to-select, checkmark badge,
        stepper buttons ([-] / [+]), direct entry, inclusions list, and target cap enforcement.
        """
        note = QLabel(
            "Choose one or more predefined Food Sets below. Click a card to select/unselect it, "
            "or use [-] and [+] to adjust quantities. You can select the same set multiple times or mix sets."
        )
        note.setWordWrap(True)
        note.setStyleSheet(_muted_style(12))
        lay.addWidget(note)

        self._fs_set_packages = self._get_food_set_packages()
        self._fs_qty_spins = {}
        self._fs_cards = {}
        self._fs_badges = {}
        self._fs_inclusions_lbls = {}
        self._fs_unselect_btns = {}
        if not hasattr(self, "_fs_dish_selected"):
            self._fs_dish_selected = {}

        # Build a dish-name -> category lookup so set dishes carry a real
        # category (used both for bucket-free pricing and for order-print).
        try:
            all_items = repo.get_available_menu_items() or []
        except Exception:
            all_items = []
        self._fs_cat_lookup = {
            (it.get("item") or it.get("name") or "").strip().lower(): it.get("category", "Main Dish")
            for it in all_items if (it.get("item") or it.get("name"))
        }

        # Pre-seed quantities from an edit-mode booking's existing `sets`.
        existing_sets_by_id = {}
        if getattr(self, "_edit_mode", False) and self._booking_data and self._booking_data.get("sets"):
            for s in self._booking_data["sets"]:
                sid = s.get("set_id")
                if sid is not None:
                    existing_sets_by_id[sid] = s

        if not self._fs_set_packages:
            empty_lbl = QLabel(
                "No predefined Food Sets found.\n"
                "Ask the owner to mark packages as \"Food Set\" in the Menu section."
            )
            empty_lbl.setStyleSheet("color: #98A2B3; font-size: 13px; font-style: italic; padding: 20px;")
            empty_lbl.setAlignment(Qt.AlignCenter)
            lay.addWidget(empty_lbl)
            return

        for pkg in self._fs_set_packages:
            pkg_id = pkg["id"]
            init_qty = int(existing_sets_by_id.get(pkg_id, {}).get("quantity") or 0)
            is_selected = (init_qty > 0)

            # Pre-seed dish-selection cache from edited booking if present
            if pkg_id in existing_sets_by_id and pkg_id not in self._fs_dish_selected:
                dish_names = [d.get("name") for d in existing_sets_by_id[pkg_id].get("dishes", []) if d.get("name")]
                if dish_names:
                    self._fs_dish_selected[pkg_id] = dish_names

            # Fetch inclusions list
            cached_dishes = self._fs_dish_selected.get(pkg_id)
            if cached_dishes is None:
                try:
                    default_items = repo.get_package_items(pkg_id)
                    cached_dishes = [p.get("item_name") for p in default_items if p.get("item_name")]
                except Exception:
                    cached_dishes = []

            card = QFrame()
            card.setObjectName("packageCard")
            card.setCursor(Qt.PointingHandCursor)
            card.setStyleSheet(_package_card_style(selected=is_selected))
            self._fs_cards[pkg_id] = card

            card_lay = QVBoxLayout(card)
            card_lay.setContentsMargins(16, 12, 16, 12)
            card_lay.setSpacing(8)

            # Top Row: Info (Left) + Badge (Right)
            top_row = QHBoxLayout()
            top_row.setSpacing(12)

            info = QVBoxLayout()
            info.setSpacing(3)
            n_lbl = QLabel(pkg["name"])
            n_lbl.setStyleSheet(_package_name_style())
            # Perks checklist ("Unlimited Rice", "Free Use of Tables & Chairs",
            # ...) takes over as the package's "what's included" blurb - falls
            # back to the old free-text description for packages that haven't
            # had their inclusions filled in yet.
            try:
                pkg_inclusions = repo.get_package_inclusions(pkg_id) if pkg_id else []
            except Exception:
                pkg_inclusions = []
            if pkg_inclusions:
                d_lbl = QLabel("  •  ".join(f"✓ {i['label']}" for i in pkg_inclusions))
            else:
                d_lbl = QLabel(pkg.get("description") or f"Min: {pkg.get('min_pax', 1)} set")
            d_lbl.setStyleSheet(_package_desc_style())
            d_lbl.setWordWrap(True)
            info.addWidget(n_lbl)
            info.addWidget(d_lbl)

            inclusions_text = "Inclusions: " + (", ".join(cached_dishes) if cached_dishes else "Standard set dishes")
            inc_lbl = QLabel(inclusions_text)
            inc_lbl.setStyleSheet("font-size: 11.5px; color: #94A3B8; line-height: 1.4;")
            inc_lbl.setWordWrap(True)
            self._fs_inclusions_lbls[pkg_id] = inc_lbl
            info.addWidget(inc_lbl)
            top_row.addLayout(info, 1)

            # Badge Indicator (clickable)
            badge_lbl = QLabel()
            badge_lbl.setCursor(Qt.PointingHandCursor)
            self._update_badge_style(badge_lbl, is_selected)
            self._fs_badges[pkg_id] = badge_lbl
            top_row.addWidget(badge_lbl, 0, Qt.AlignTop | Qt.AlignRight)
            card_lay.addLayout(top_row)

            # Bottom Row: Price (Left) + Controls (Right)
            bottom_row = QHBoxLayout()
            bottom_row.setSpacing(8)

            p_lbl = QLabel(f"₱{float(pkg['price_per_pax']):,.2f} / set")
            p_lbl.setStyleSheet("font-size: 13.5px; font-weight: 700; color: #E11D48;")
            bottom_row.addWidget(p_lbl)
            bottom_row.addStretch(1)

            # Stepper Minus Button
            btn_minus = QPushButton("−")
            btn_minus.setFixedSize(30, 30)
            btn_minus.setCursor(Qt.PointingHandCursor)
            btn_minus.setStyleSheet(
                "QPushButton { background: rgba(255,255,255,0.08); border: 1px solid #374151; "
                "border-radius: 6px; font-size: 15px; font-weight: 700; color: #F3F4F6; } "
                "QPushButton:hover { background: rgba(225,29,72,0.2); border-color: #E11D48; }"
            )

            # Quantity SpinBox
            qty_spin = QSpinBox()
            qty_spin.setRange(0, 200)
            qty_spin.setValue(init_qty)
            qty_spin.setFixedWidth(56)
            qty_spin.setFixedHeight(30)
            qty_spin.setAlignment(Qt.AlignCenter)
            qty_spin.setStyleSheet(
                "QSpinBox { background: rgba(0,0,0,0.25); border: 1px solid #374151; "
                "border-radius: 6px; color: #F9FAFB; font-weight: 700; font-size: 13px; }"
            )
            self._fs_qty_spins[pkg_id] = qty_spin

            # Stepper Plus Button
            btn_plus = QPushButton("+")
            btn_plus.setFixedSize(30, 30)
            btn_plus.setCursor(Qt.PointingHandCursor)
            btn_plus.setStyleSheet(
                "QPushButton { background: rgba(255,255,255,0.08); border: 1px solid #374151; "
                "border-radius: 6px; font-size: 15px; font-weight: 700; color: #F3F4F6; } "
                "QPushButton:hover { background: rgba(225,29,72,0.2); border-color: #E11D48; }"
            )

            customize_btn = QPushButton("🍽️ Customize Dishes")
            customize_btn.setCursor(Qt.PointingHandCursor)
            customize_btn.setStyleSheet(
                "background: rgba(225, 29, 72, 0.12); color: #E11D48; border: 1px solid rgba(225, 29, 72, 0.3);"
                " border-radius: 6px; font-size: 11.5px; font-weight: 700; padding: 6px 10px;"
            )
            customize_btn.clicked.connect(lambda _, pid=pkg_id, p=pkg: self._open_fs_customize_dialog(pid, p))

            unselect_btn = QPushButton("✕ Unselect")
            unselect_btn.setCursor(Qt.PointingHandCursor)
            unselect_btn.setStyleSheet(
                "QPushButton { background: transparent; color: #EF4444; border: 1px solid rgba(239,68,68,0.4); "
                "border-radius: 6px; font-size: 11.5px; font-weight: 700; padding: 6px 10px; } "
                "QPushButton:hover { background: rgba(239,68,68,0.15); border-color: #EF4444; }"
            )
            unselect_btn.setVisible(is_selected)
            self._fs_unselect_btns[pkg_id] = unselect_btn

            # Wire buttons and spinbox
            btn_minus.clicked.connect(lambda _, pid=pkg_id: self._on_fs_stepper(pid, -1))
            btn_plus.clicked.connect(lambda _, pid=pkg_id: self._on_fs_stepper(pid, 1))
            unselect_btn.clicked.connect(lambda _, pid=pkg_id: self._on_fs_unselect(pid))
            qty_spin.valueChanged.connect(lambda _v, pid=pkg_id: self._on_fs_qty_changed(pid))

            bottom_row.addWidget(btn_minus)
            bottom_row.addWidget(qty_spin)
            bottom_row.addWidget(btn_plus)
            bottom_row.addWidget(customize_btn)
            bottom_row.addWidget(unselect_btn)
            card_lay.addLayout(bottom_row)

            # Make card and label elements clickable to toggle selection
            card.mousePressEvent = lambda e, pid=pkg_id: self._on_fs_card_clicked(e, pid)
            n_lbl.mousePressEvent = lambda e, pid=pkg_id: self._on_fs_card_clicked(e, pid)
            d_lbl.mousePressEvent = lambda e, pid=pkg_id: self._on_fs_card_clicked(e, pid)
            inc_lbl.mousePressEvent = lambda e, pid=pkg_id: self._on_fs_card_clicked(e, pid)
            badge_lbl.mousePressEvent = lambda e, pid=pkg_id: self._on_fs_card_clicked(e, pid)

            lay.addWidget(card)

        self._fs_summary_lbl = QLabel("")
        self._fs_summary_lbl.setWordWrap(True)
        self._fs_summary_lbl.setStyleSheet("font-size: 12.5px; font-weight: 700; color: #10B981; padding-top: 6px;")
        lay.addWidget(self._fs_summary_lbl)
        lay.addStretch()
        self._update_fs_summary()

    def _on_fs_qty_changed(self, pkg_id):
        """React to a Food Set card's quantity changing (via click, stepper, or typing)."""
        sp = getattr(self, "_fs_qty_spins", {}).get(pkg_id)
        if not sp:
            return
        target = self.f_num_sets.value() if hasattr(self, "f_num_sets") else 0
        if target > 0:
            other_tot = sum(s.value() for pid, s in self._fs_qty_spins.items() if pid != pkg_id)
            if (other_tot + sp.value()) > target:
                allowed = max(0, target - other_tot)
                sp.blockSignals(True)
                sp.setValue(allowed)
                sp.blockSignals(False)
                self._update_fs_summary(f"⚠️ Target limit of {target} set(s) reached. Capped to {allowed} for this set.")

        qty = sp.value()
        is_sel = (qty > 0)
        card = getattr(self, "_fs_cards", {}).get(pkg_id)
        if card:
            card.setStyleSheet(_package_card_style(selected=is_sel))
        badge = getattr(self, "_fs_badges", {}).get(pkg_id)
        if badge:
            self._update_badge_style(badge, is_sel)
        unselect_btn = getattr(self, "_fs_unselect_btns", {}).get(pkg_id)
        if unselect_btn:
            unselect_btn.setVisible(is_sel)

        if target <= 0:
            new_tot = sum(s.value() for s in self._fs_qty_spins.values())
            if hasattr(self, "f_num_sets"):
                self.f_num_sets.blockSignals(True)
                self.f_num_sets.setValue(new_tot)
                self.f_num_sets.blockSignals(False)

        self._update_fs_summary()
        self._update_cost()

    def _update_fs_summary(self, warning_msg=None):
        """Refresh the Food Sets summary label with progress against target."""
        if not hasattr(self, "_fs_summary_lbl"):
            return
        total_sets = sum(sp.value() for sp in getattr(self, "_fs_qty_spins", {}).values())
        target_sets = self.f_num_sets.value() if hasattr(self, "f_num_sets") else 0
        total_cost = 0.0
        for pkg in getattr(self, "_fs_set_packages", []):
            sp = getattr(self, "_fs_qty_spins", {}).get(pkg["id"])
            if sp:
                total_cost += sp.value() * float(pkg["price_per_pax"])

        if warning_msg:
            self._fs_summary_lbl.setText(f"{warning_msg} — Base Total: ₱{total_cost:,.2f}")
            self._fs_summary_lbl.setStyleSheet("font-size: 12.5px; font-weight: 700; color: #F59E0B; padding-top: 6px;")
            return

        if target_sets > 0:
            if total_sets == target_sets:
                msg = f"✓ Target met: {total_sets} / {target_sets} sets selected — Base Total: ₱{total_cost:,.2f}"
                color = "#10B981"
            elif total_sets < target_sets:
                rem = target_sets - total_sets
                msg = f"⚠️ Selected {total_sets} / {target_sets} sets ({rem} more needed) — Base Total: ₱{total_cost:,.2f}"
                color = "#F59E0B"
            else:
                over = total_sets - target_sets
                msg = f"⚠️ Selected {total_sets} / {target_sets} sets ({over} over target limit) — Base Total: ₱{total_cost:,.2f}"
                color = "#EF4444"
        elif total_sets > 0:
            msg = f"✓ {total_sets} set(s) selected — Base Total: ₱{total_cost:,.2f}"
            color = "#10B981"
        else:
            msg = "Please click a Food Set above to select."
            color = "#94A3B8"

        self._fs_summary_lbl.setText(msg)
        self._fs_summary_lbl.setStyleSheet(f"font-size: 12.5px; font-weight: 700; color: {color}; padding-top: 6px;")

    def _open_fs_customize_dialog(self, pkg_id, pkg):
        """Open ``PackageMenuSelectionDialog`` to customize one Food Set's dishes."""
        from components.package_menu_dialog import PackageMenuSelectionDialog
        sp = getattr(self, "_fs_qty_spins", {}).get(pkg_id)
        if sp and sp.value() == 0:
            target = self.f_num_sets.value() if hasattr(self, "f_num_sets") else 0
            cur_tot = sum(s.value() for s in getattr(self, "_fs_qty_spins", {}).values())
            if target > 0 and cur_tot >= target:
                self._update_fs_summary(f"⚠️ Target limit of {target} set(s) reached. Increase No. of Sets to add more.")
                return
            sp.setValue(1)

        current_selected = self._fs_dish_selected.get(pkg_id)
        if current_selected is None:
            default_items = repo.get_package_items(pkg_id)
            current_selected = [p.get("item_name") for p in default_items if p.get("item_name")]
        dlg = PackageMenuSelectionDialog(pkg, selected_names=current_selected, parent=self)
        if dlg.exec() == QDialog.Accepted:
            chosen = dlg.get_selected_dishes()
            self._fs_dish_selected[pkg_id] = chosen
            if hasattr(self, "_fs_inclusions_lbls") and pkg_id in self._fs_inclusions_lbls:
                txt = "Inclusions: " + (", ".join(chosen) if chosen else "No dishes selected")
                self._fs_inclusions_lbls[pkg_id].setText(txt)

    def _rebuild_step2(self):
        """Tear down and rebuild step 2 (Menu) in place, e.g. after Order Type changes.

        Mirrors ``_ensure_step_built``'s placeholder-swap logic but works on an
        already-built step instead of a never-built placeholder.
        """
        idx = 2
        w = self._build_step2()
        self._step_widgets[idx] = w
        sa = _make_step_scroll(w)
        self._step_scrolls[idx] = sa
        old = self._stack.widget(idx)
        self._stack.removeWidget(old)
        self._stack.insertWidget(idx, sa)
        if old:
            old.deleteLater()
        self._step2_dirty = False

    def _set_menu_mode(self, index):
        """Switch between the Packages (0) and Custom Menu (1) panes.

        Updates segment-button checked state and styling, keeps ``_selected_pkg``
        consistent (a package stays selected in mode 0, is cleared in mode 1 so
        cost uses custom items), recomputes cost, and animates the transition.
        No-op when already on ``index``.
        """
        if self.menu_stack.currentIndex() == index:
            return
        # Update segment button checked state and styles
        if index == 0:
            self.btn_pkg.setChecked(True)
            self.btn_custom.setChecked(False)
            self.btn_pkg.setStyleSheet(_segment_button_style(selected=True, left=True))
            self.btn_custom.setStyleSheet(_segment_button_style(selected=False, left=False))
            # restore package selection when switching back to packages
            if getattr(self, "_selected_pkg", None) is None and getattr(self, "_db_packages", None):
                target_idx = getattr(self, "_last_selected_pkg", 0)
                if target_idx is None or target_idx >= len(self._db_packages):
                    target_idx = 0
                self._selected_pkg = target_idx
                # update visual selection
                if getattr(self, "_pkg_btns", None):
                    for i, (card, btn) in enumerate(self._pkg_btns):
                        if i == target_idx:
                            card.setStyleSheet(_package_card_style(selected=True))
                            btn.setObjectName("primaryButton")
                            btn.setText("Selected")
                        else:
                            card.setStyleSheet(_package_card_style(selected=False))
                            btn.setObjectName("secondaryButton")
                            btn.setText("Select")
                        btn.style().unpolish(btn)
                        btn.style().polish(btn)
        else:
            self.btn_pkg.setChecked(False)
            self.btn_custom.setChecked(True)
            self.btn_pkg.setStyleSheet(_segment_button_style(selected=False, left=True))
            self.btn_custom.setStyleSheet(_segment_button_style(selected=True, left=False))
            # Capture which package (if any) was active BEFORE clearing it
            ref_pkg_id = None
            sel_idx = getattr(self, "_selected_pkg", None)
            if sel_idx is None:
                sel_idx = getattr(self, "_last_selected_pkg", None)
            else:
                self._last_selected_pkg = sel_idx
            db_pkgs = getattr(self, "_db_packages", None)
            if sel_idx is not None and db_pkgs and sel_idx < len(db_pkgs):
                ref_pkg_id = db_pkgs[sel_idx].get("id")
            # when switching to custom menu, clear any selected package so cost uses custom items
            self._selected_pkg = None
            self._apply_custom_menu_filter(ref_pkg_id)
            if ref_pkg_id is not None:
                self._sync_custom_checks_from_package(ref_pkg_id)

        # Slide the incoming pane in from the side matching the travel direction.
        direction = 1 if index > self.menu_stack.currentIndex() else -1
        self.menu_stack.setCurrentIndex(index)
        self._update_cost()
        animate_slide_fade_in(
            self.menu_stack.currentWidget(),
            offset_x=8 * direction,
            duration=180,
        )

    def _is_food_set(self, pkg_name: str) -> bool:
        """Heuristic: True if the package name implies "food set" (per-set) pricing.

        Matches common keywords/substrings ("food set", "set of dish", " set", etc.)
        so pax labels and units switch from "pax" to "sets" for these packages.
        """
        if not pkg_name:
            return False
        name = str(pkg_name).strip().lower()
        return any(k in name for k in ["food set", "food pack", "foodset", "foodpack", "set of dish"]) or name.startswith("set ") or " set" in name

    def _update_pax_set_labels(self):
        """Relabel the pax quantity fields as "Sets" or "Pax" per the selected package.

        Reads the currently selected package (or the booking data in edit mode),
        checks ``_is_food_set``, and updates the step-1 field caption and the
        step-3 quantity title if those labels have been created.
        """
        pkg_name = ""
        if hasattr(self, "_db_packages") and getattr(self, "_selected_pkg", None) is not None:
            if self._selected_pkg < len(self._db_packages):
                pkg = self._db_packages[self._selected_pkg]
                pkg_name = pkg.get("name") or pkg.get("pkg_name") or ""
        elif getattr(self, "_booking_data", None):
            pkg_name = self._booking_data.get("package_name") or self._booking_data.get("pkg_name") or ""

        occ_name = ""
        if hasattr(self, "cmb_occasion") and self.cmb_occasion.currentText():
            occ_name = self.cmb_occasion.currentText()
        elif getattr(self, "_booking_data", None):
            occ_name = self._booking_data.get("occasion") or self._booking_data.get("bk_occasion") or ""

        is_set = self._is_food_set(pkg_name) or self._is_food_set(occ_name)
        if hasattr(self, "lbl_pax_field"):
            self.lbl_pax_field.setText("No. of Sets *" if is_set else "No. of Pax *")
        if hasattr(self, "lbl_pax_title"):
            self.lbl_pax_title.setText("📦 Quantity (Sets):" if is_set else "👥 Quantity (Pax):")

    def _select_package(self, idx, clicked_card=None, open_popup=False):
        """Select package ``idx``, update visuals/pricing, and optionally open the popup.

        Switches to Packages mode, adjusts the pax spin box down to the package's
        minimum when switching to a per-set package (a large per-head pax count
        would be nonsensical), recomputes the base total, refreshes card
        selection styling, dish list, cost, badges and pax labels. When
        ``open_popup`` is True the dish-selection dialog is shown.
        """
        # select a package and switch menu mode to Packages
        self._selected_pkg = idx
        self._last_selected_pkg = idx
        # ensure we're in Packages mode
        try:
            self._set_menu_mode(0)
        except Exception:
            pass
        if hasattr(self, "_db_packages") and idx < len(self._db_packages):
            pkg = self._db_packages[idx]
            pkg_name = pkg.get("name") or pkg.get("pkg_name") or ""
            if self._is_food_set(pkg_name):
                # Switching to a per-set package: a leftover per-head count (>50)
                # is meaningless as "sets", so reset it to the package minimum.
                cur_val = self.f_pax.value() if hasattr(self, "f_pax") else 100
                if cur_val > 50:
                    min_p = int(pkg.get("min_pax") or 1)
                    if hasattr(self, "f_pax"):
                        self.f_pax.setValue(min_p)
            rate = float(pkg.get("price_per_pax", 0))
            pax_val = self.f_pay_pax.value() if hasattr(self, "f_pay_pax") else (self.f_pax.value() if hasattr(self, "f_pax") else 100)
            if hasattr(self, "f_pay_package_total") and self.f_pay_package_total.value() <= 0:
                self.f_pay_package_total.setValue(pax_val * rate)

        for i, (card, btn) in enumerate(getattr(self, "_pkg_btns", [])):
            if i == idx:
                card.setStyleSheet(_package_card_style(selected=True))
                btn.setObjectName("primaryButton")
                btn.setText("Selected")
            else:
                card.setStyleSheet(_package_card_style(selected=False))
                btn.setObjectName("secondaryButton")
                btn.setText("Select")
            # objectName changed above -> force Qt to re-apply the matching stylesheet.
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        self._update_package_dishes(idx)
        self._update_cost()
        self._update_pkg_card_badges()
        self._update_pax_set_labels()

        if open_popup:
            self._open_package_menu_popup(idx)

    def _open_package_menu_popup(self, pkg_idx: int):
        """Open the modal dish-selection dialog for package ``pkg_idx``.

        Determines the currently selected dish names (cache -> edit-mode booking
        dishes -> package defaults), shows ``PackageMenuSelectionDialog``, and on
        acceptance stores the chosen dishes, syncs the inline and Custom Menu
        checkboxes, and refreshes the card badges. No-op for an invalid index.
        """
        db_pkgs = getattr(self, "_db_packages", [])
        if not db_pkgs or pkg_idx is None or pkg_idx >= len(db_pkgs):
            return
        pkg = db_pkgs[pkg_idx]
        pkg_id = pkg.get("id")

        if not hasattr(self, "_pkg_selected_dishes"):
            self._pkg_selected_dishes = {}

        # Resolve the pre-selected dishes: cached choice, else edit-mode booking, else empty (dishes are choices).
        current_selected = self._pkg_selected_dishes.get(pkg_id)
        if current_selected is None:
            if getattr(self, "_edit_mode", False) and self._booking_data and self._booking_data.get("dishes"):
                current_selected = [d.get("name") for d in self._booking_data["dishes"] if d.get("name")]
            else:
                current_selected = []

        from components.package_menu_dialog import PackageMenuSelectionDialog
        dlg = PackageMenuSelectionDialog(pkg, selected_names=current_selected, parent=self)
        if dlg.exec() == QDialog.Accepted:
            chosen = dlg.get_selected_dishes()
            self._pkg_selected_dishes[pkg_id] = chosen

            # Sync inline checkboxes to match the popup's result (signals blocked
            # so this programmatic sync doesn't re-trigger toggle handlers).
            if hasattr(self, "_pkg_dish_checks"):
                sel_lowers = {s.strip().lower() for s in chosen}
                for chk, itm in self._pkg_dish_checks:
                    name = (itm.get("item") or itm.get("name") or itm.get("item_name", "")).strip().lower()
                    chk.blockSignals(True)
                    chk.setChecked(name in sel_lowers)
                    chk.blockSignals(False)
                cnt = sum(1 for chk, _ in self._pkg_dish_checks if chk.isChecked())
                if hasattr(self, "_pkg_dishes_count_lbl"):
                    self._pkg_dishes_count_lbl.setText(f"✓ {cnt} dishes selected for this package order")

            # Also pre-check the same items on the Custom Menu tab, so a
            # package's predefined selection is visible/editable there too.
            self._sync_custom_checks_from_package(pkg_id)

            self._update_pkg_card_badges()

    def _sync_custom_checks_from_package(self, pkg_id):
        """Check the Custom Menu tab's checkboxes to match the given package's
        currently selected dishes (from self._pkg_selected_dishes or repo.get_package_items).

        Signals are blocked during the update so it does not recurse into cost
        recalculation. No-op if the Custom Menu checkboxes have not been built.
        """
        if not hasattr(self, "_custom_checks"):
            return
        chosen = getattr(self, "_pkg_selected_dishes", {}).get(pkg_id) or []
        sel_lowers = {s.strip().lower() for s in (chosen or [])}
        for chk, itm in self._custom_checks:
            name = (itm.get("item") or itm.get("name") or itm.get("item_name", "")).strip().lower()
            chk.blockSignals(True)
            chk.setChecked(name in sel_lowers)
            chk.blockSignals(False)

    def _apply_custom_menu_filter(self, pkg_id):
        """Restrict the Custom Menu tab based on the active package's defined menu items.

        - If order type is 'food_tray' or pkg_id is None: all custom menu items are visible.
        - If the package has defined menu items (repo.get_package_items), only those defined
          items will be visible in the Custom Menu tab, and all other items are hidden.
        - If the package has NO defined menu items: all custom menu items are visible.
        - Any row that becomes hidden is automatically unchecked.
        """
        rows = getattr(self, "_custom_rows", None)
        if not rows:
            return

        order_type = getattr(self, "_order_type", "package")
        if order_type == "food_tray" or pkg_id is None:
            for row_w, _ in rows:
                row_w.setVisible(True)
            return

        pkg_items = []
        try:
            pkg_items = repo.get_package_items(pkg_id) or []
        except Exception as exc:
            print(f"[BookingModal] Error fetching package items for filter: {exc}")
            pkg_items = []

        if pkg_items:
            allowed_ids = {pi["menu_item_id"] for pi in pkg_items if pi.get("menu_item_id")}
            allowed_names = {pi["item_name"].strip().lower() for pi in pkg_items if pi.get("item_name")}

            changed_any = False
            for row_w, item in rows:
                item_id = item.get("id")
                item_name = (item.get("item") or item.get("name") or item.get("item_name", "")).strip().lower()
                visible = (item_id in allowed_ids) or (item_name in allowed_names)
                row_w.setVisible(visible)
                if not visible:
                    chk = row_w.findChild(QCheckBox)
                    if chk is not None and chk.isChecked():
                        chk.blockSignals(True)
                        chk.setChecked(False)
                        chk.blockSignals(False)
                        changed_any = True
            if changed_any:
                self._update_cost()
        else:
            # Package has no defined menu items -> show all items
            for row_w, _ in rows:
                row_w.setVisible(True)

    def _update_pkg_card_badges(self):
        """Refresh each package card's dish badge to show its selected-dish count.

        Cards with a stored selection show "N dishes selected" in green; cards
        with none revert to the neutral "Click to customize menu" prompt.
        """
        db_pkgs = getattr(self, "_db_packages", [])
        cards = getattr(self, "_pkg_cards", [])
        for i, card in enumerate(cards):
            if i < len(db_pkgs):
                pkg = db_pkgs[i]
                pkg_id = pkg.get("id")
                chosen = getattr(self, "_pkg_selected_dishes", {}).get(pkg_id)
                if hasattr(card, "_dish_badge"):
                    if chosen is not None and len(chosen) > 0:
                        card._dish_badge.setText(f"✓ {len(chosen)} dishes selected (Click to customize)")
                        card._dish_badge.setStyleSheet("font-size: 11px; font-weight: 700; color: #10B981; background: rgba(16, 185, 129, 0.12); border-radius: 4px; padding: 2px 6px;")
                    else:
                        card._dish_badge.setText("🍽️ Click to customize menu")
                        card._dish_badge.setStyleSheet("font-size: 11px; font-weight: 600; color: #94A3B8; background: rgba(255, 255, 255, 0.05); border-radius: 4px; padding: 2px 6px;")

    def _update_package_dishes(self, pkg_idx: int):
        """Rebuild the inline dish customiser list for package ``pkg_idx``.

        Clears the previous rows, then renders every available menu item grouped
        by category with a checkbox. Handles selection "buckets" (per-category
        quotas): when a package defines buckets, only bucketed categories are
        shown and a live "used/limit" counter summary is added. Pre-checks dishes
        from the cache / edit-mode booking / package defaults, and seeds the cache
        if unset. Hides the box entirely for an invalid package index.
        """
        if not hasattr(self, "_pkg_dishes_box") or not hasattr(self, "_pkg_dishes_list_lay"):
            return
        # Clear existing dish items
        while self._pkg_dishes_list_lay.count():
            item = self._pkg_dishes_list_lay.takeAt(0)
            if item:
                w = item.widget()
                if w:
                    w.deleteLater()
                elif item.layout():
                    while item.layout().count():
                        sub = item.layout().takeAt(0)
                        if sub.widget():
                            sub.widget().deleteLater()

        self._pkg_dish_checks = []
        db_pkgs = getattr(self, "_db_packages", [])
        if not db_pkgs or pkg_idx >= len(db_pkgs):
            self._pkg_dishes_box.setVisible(False)
            return

        pkg = db_pkgs[pkg_idx]
        pkg_id = pkg["id"]
        if hasattr(self, "_pkg_dishes_title"):
            self._pkg_dishes_title.setText(f"🍽️ Dishes & Menu for: {pkg['name']}")

        default_items = repo.get_package_items(pkg_id)
        default_names = {p["item_name"].strip().lower() for p in default_items if p.get("item_name")}

        # Decide which dishes start checked, in priority order:
        # cached user selection -> dishes from the booking being edited.
        # For new bookings, dishes are NEVER auto-checked: they are menu choices for the user to select.
        if hasattr(self, "_pkg_selected_dishes") and pkg_id in self._pkg_selected_dishes:
            prechecked_original = [s for s in self._pkg_selected_dishes[pkg_id] if s]
            prechecked = {s.strip().lower() for s in prechecked_original}
        elif getattr(self, "_edit_mode", False) and self._booking_data and self._booking_data.get("dishes"):
            prechecked_original = [d.get("name", "") for d in self._booking_data["dishes"] if d.get("name")]
            prechecked = {s.strip().lower() for s in prechecked_original}
        else:
            prechecked_original = []
            prechecked = set()

        # Seed cache if not yet set
        if not hasattr(self, "_pkg_selected_dishes"):
            self._pkg_selected_dishes = {}
        if pkg_id not in self._pkg_selected_dishes:
            self._pkg_selected_dishes[pkg_id] = list(prechecked_original)

        # Load this package's selection buckets (dish/dessert quotas). With no
        # buckets the picker stays unlimited (legacy behavior).
        self._pkg_buckets = repo.get_package_buckets(pkg_id) or []
        # Build lookup maps: category name -> bucket id, and bucket id -> limit/name.
        self._cat_to_bucket = {}
        self._bucket_limit_by_id = {}
        self._bucket_name_by_id = {}
        for b in self._pkg_buckets:
            self._bucket_limit_by_id[b["id"]] = int(b.get("limit") or 0)
            self._bucket_name_by_id[b["id"]] = b.get("name", "")
            for c in b.get("categories", []):
                self._cat_to_bucket[str(c).strip().lower()] = b["id"]
        buckets_active = len(self._pkg_buckets) > 0

        # When a package has defined menu items, only show those package items so the user
        # chooses strictly from the package's menu (rather than seeing the whole restaurant catalog).
        if default_items:
            assigned_names = { (p.get("item_name") or p.get("name") or "").strip().lower() for p in default_items if (p.get("item_name") or p.get("name")) }
            items_source = list(default_items)
            if prechecked_original:
                avail_lookup = { (it.get("item") or it.get("name") or "").strip().lower(): it for it in (repo.get_available_menu_items() or []) }
                for sel in prechecked_original:
                    sel_key = str(sel).strip().lower()
                    if sel_key and sel_key not in assigned_names and sel_key in avail_lookup:
                        items_source.append(avail_lookup[sel_key])
                        assigned_names.add(sel_key)
            all_items = items_source
        else:
            all_items = repo.get_available_menu_items() or []

        # Group items by category. When buckets are active, only show categories
        # that belong to some bucket (others are not selectable for this package).
        by_cat = {}
        for itm in all_items:
            cat = itm.get("category") or "Main Course"
            if buckets_active and str(cat).strip().lower() not in self._cat_to_bucket:
                continue
            by_cat.setdefault(cat, []).append(itm)

        # Live per-bucket counter summary (e.g. "Dishes 3/4  •  Dessert 1/1").
        if buckets_active:
            self._pkg_bucket_summary = QLabel("")
            self._pkg_bucket_summary.setWordWrap(True)
            self._pkg_bucket_summary.setStyleSheet("font-size: 11px; font-weight: 700; color: #38BDF8; padding: 2px 4px;")
            self._pkg_dishes_list_lay.addWidget(self._pkg_bucket_summary)
        else:
            self._pkg_bucket_summary = None

        # Category display order follows the admin-defined order (Settings >
        # Menu Categories, drag-and-drop); a category not in that list (e.g.
        # renamed/deleted since) sinks to the end instead of erroring.
        _cat_sort = repo.get_category_sort_map()
        sorted_cats = sorted(by_cat.keys(), key=lambda c: _cat_sort.get(str(c).strip().lower(), 999))

        shown_names = set()
        for cat in sorted_cats:
            b_id = self._cat_to_bucket.get(str(cat).strip().lower()) if buckets_active else None
            hdr_txt = f"● {cat.upper()}"
            if b_id is not None:
                hdr_txt += f"  —  {self._bucket_name_by_id.get(b_id, '')} (max {self._bucket_limit_by_id.get(b_id, 0)})"
            cat_hdr = QLabel(hdr_txt)
            cat_hdr.setStyleSheet("font-size: 11px; font-weight: 700; color: #E11D48; margin-top: 8px; margin-bottom: 2px; letter-spacing: 0.5px;")
            self._pkg_dishes_list_lay.addWidget(cat_hdr)

            for item in by_cat[cat]:
                i_name = item.get("item") or item.get("name") or item.get("item_name", "")
                if not i_name:
                    continue
                row = QHBoxLayout()
                row.setContentsMargins(6, 2, 6, 2)
                row.setSpacing(10)

                shown_names.add(i_name.strip().lower())
                chk = QCheckBox(i_name)
                chk.setStyleSheet(_checkbox_item_style())
                if i_name.strip().lower() in prechecked:
                    chk.setChecked(True)

                # With buckets, use a quota-enforcing handler; otherwise a plain toggle.
                if buckets_active:
                    chk.toggled.connect(self._make_dish_toggle_handler(chk, item))
                else:
                    chk.toggled.connect(self._on_pkg_dish_toggled)

                is_default_badge = QLabel("Package Choice" if i_name.strip().lower() in default_names else "")
                is_default_badge.setStyleSheet("font-size: 10px; font-weight: 600; color: #10B981; background: rgba(16, 185, 129, 0.1); border-radius: 4px; padding: 1px 6px;")
                if not is_default_badge.text():
                    is_default_badge.hide()

                row.addWidget(chk)
                row.addWidget(is_default_badge)
                row.addStretch()

                self._pkg_dish_checks.append((chk, item))
                self._pkg_dishes_list_lay.addLayout(row)

        # Carry-over: any previously-selected dish that has no checkbox in the
        # current package view (its category is outside this package's buckets,
        # or the menu item was since removed) would otherwise be silently
        # dropped on save - _on_pkg_dish_toggled rebuilds the selection from the
        # visible checkboxes only. Render such dishes as pre-checked rows so they
        # stay selected, visible, and editable instead of being lost.
        missing = [n for n in prechecked_original if n.strip().lower() not in shown_names]
        seen_missing = set()
        added_carryover = False
        for m_name in missing:
            key = m_name.strip().lower()
            if not key or key in seen_missing:
                continue
            seen_missing.add(key)
            if not added_carryover:
                carry_hdr = QLabel("● PREVIOUSLY SELECTED")
                carry_hdr.setStyleSheet("font-size: 11px; font-weight: 700; color: #E11D48; margin-top: 8px; margin-bottom: 2px; letter-spacing: 0.5px;")
                self._pkg_dishes_list_lay.addWidget(carry_hdr)
                added_carryover = True
            row = QHBoxLayout()
            row.setContentsMargins(6, 2, 6, 2)
            row.setSpacing(10)
            chk = QCheckBox(m_name.strip())
            chk.setStyleSheet(_checkbox_item_style())
            chk.setChecked(True)
            chk.toggled.connect(self._on_pkg_dish_toggled)
            row.addWidget(chk)
            row.addStretch()
            self._pkg_dish_checks.append((chk, {"item": m_name.strip()}))
            self._pkg_dishes_list_lay.addLayout(row)

        self._pkg_dishes_box.setVisible(True)
        self._on_pkg_dish_toggled()
        self._update_pkg_card_badges()

    def _on_pkg_dish_toggled(self):
        """React to any inline dish checkbox change for the current package.

        Updates the "N dishes selected" label, writes the current selection back
        into the ``_pkg_selected_dishes`` cache, mirrors it onto the Custom Menu
        checkboxes and card badges, and refreshes the bucket counters.
        """
        cnt = sum(1 for chk, _ in getattr(self, "_pkg_dish_checks", []) if chk.isChecked())
        if hasattr(self, "_pkg_dishes_count_lbl"):
            if cnt > 0:
                self._pkg_dishes_count_lbl.setText(f"✓ {cnt} dishes selected for this package order")
            else:
                self._pkg_dishes_count_lbl.setText("0 dishes selected — select choices below")
        pkg_idx = getattr(self, "_selected_pkg", 0)
        db_pkgs = getattr(self, "_db_packages", [])
        if db_pkgs and pkg_idx is not None and pkg_idx < len(db_pkgs):
            pkg_id = db_pkgs[pkg_idx]["id"]
            if not hasattr(self, "_pkg_selected_dishes"):
                self._pkg_selected_dishes = {}
            self._pkg_selected_dishes[pkg_id] = [
                itm.get("item") or itm.get("name") or itm.get("item_name", "")
                for chk, itm in getattr(self, "_pkg_dish_checks", []) if chk.isChecked()
            ]
            self._sync_custom_checks_from_package(pkg_id)
            self._update_pkg_card_badges()
        self._update_bucket_counters()

    # ---- Selection bucket enforcement (dish/dessert quotas) ----
    def _bucket_for_item(self, item):
        """Return the bucket id an ``item`` belongs to (via its category), or None."""
        cat = (item.get("category") or "").strip().lower()
        return getattr(self, "_cat_to_bucket", {}).get(cat)

    def _count_checked_in_bucket(self, bid):
        """Count how many currently checked dishes fall into bucket ``bid``."""
        n = 0
        for chk, itm in getattr(self, "_pkg_dish_checks", []):
            if chk.isChecked() and self._bucket_for_item(itm) == bid:
                n += 1
        return n

    def _update_bucket_counters(self):
        """Refresh the "Dishes 3/4 - Dessert 1/1" per-bucket usage summary label."""
        lbl = getattr(self, "_pkg_bucket_summary", None)
        if not lbl:
            return
        parts = []
        for b in getattr(self, "_pkg_buckets", []) or []:
            used = self._count_checked_in_bucket(b["id"])
            parts.append(f"{b.get('name', '')} {used}/{b.get('limit', 0)}")
        lbl.setText("   •   ".join(parts))
        lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #38BDF8; padding: 2px 4px;")

    def _flash_bucket_limit(self, bid, limit):
        """Briefly show an amber "max ``limit``" warning on the bucket summary label.

        Reverts to the normal counter display after 1.8s via a one-shot timer.
        """
        name = getattr(self, "_bucket_name_by_id", {}).get(bid, "This group")
        lbl = getattr(self, "_pkg_bucket_summary", None)
        if lbl:
            lbl.setText(f"⚠️ {name}: max {limit} — remove one to pick another.")
            lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #F59E0B; padding: 2px 4px;")
            from PySide6.QtCore import QTimer
            QTimer.singleShot(1800, self._update_bucket_counters)

    def _make_dish_toggle_handler(self, chk, item):
        """Build a toggle handler for ``chk`` that enforces its bucket's quota.

        Returns a closure: on check, if accepting the item would exceed the
        bucket limit it reverts the checkbox (signals blocked) and flashes a
        warning; otherwise it delegates to the normal ``_on_pkg_dish_toggled``.
        """
        def _handler(checked=False):
            if checked:
                bid = self._bucket_for_item(item)
                if bid is not None:
                    limit = getattr(self, "_bucket_limit_by_id", {}).get(bid, 0)
                    # This check runs after the box is already checked, so ">" means over quota.
                    if self._count_checked_in_bucket(bid) > limit:
                        chk.blockSignals(True)
                        chk.setChecked(False)  # undo the over-limit selection
                        chk.blockSignals(False)
                        self._flash_bucket_limit(bid, limit)
                        return
            self._on_pkg_dish_toggled()
        return _handler

    def _reset_pkg_dishes_to_default(self):
        """Reset the current package's dish selection to its package defaults.

        Re-checks only the default dishes, updates the cache and Custom Menu
        mirror, and refreshes counts. No-op for an invalid package index.
        """
        pkg_idx = getattr(self, "_selected_pkg", 0)
        db_pkgs = getattr(self, "_db_packages", [])
        if not db_pkgs or pkg_idx >= len(db_pkgs):
            return
        pkg_id = db_pkgs[pkg_idx]["id"]
        default_items = repo.get_package_items(pkg_id)
        default_names = {p["item_name"].strip().lower() for p in default_items if p.get("item_name")}
        for chk, itm in getattr(self, "_pkg_dish_checks", []):
            name = (itm.get("item") or itm.get("name") or itm.get("item_name", "")).strip().lower()
            chk.blockSignals(True)
            chk.setChecked(name in default_names)
            chk.blockSignals(False)
        if not hasattr(self, "_pkg_selected_dishes"):
            self._pkg_selected_dishes = {}
        self._pkg_selected_dishes[pkg_id] = [p["item_name"] for p in default_items if p.get("item_name")]
        self._sync_custom_checks_from_package(pkg_id)
        self._on_pkg_dish_toggled()

    def _select_all_pkg_dishes(self):
        """Check every dish, respecting per-bucket quotas when buckets are active.

        With buckets: fills each bucket only up to its limit (dishes with no
        bucket are left unchecked). Without buckets: checks everything.
        """
        # Respect bucket caps: never select more than each bucket's limit.
        if getattr(self, "_pkg_buckets", None):
            counts = {}  # bucket id -> number already checked in this pass
            for chk, itm in getattr(self, "_pkg_dish_checks", []):
                bid = self._bucket_for_item(itm)
                chk.blockSignals(True)
                if bid is None:
                    chk.setChecked(False)
                else:
                    limit = getattr(self, "_bucket_limit_by_id", {}).get(bid, 0)
                    used = counts.get(bid, 0)
                    if used < limit:
                        chk.setChecked(True)
                        counts[bid] = used + 1
                    else:
                        chk.setChecked(False)
                chk.blockSignals(False)
            self._on_pkg_dish_toggled()
            return
        for chk, _ in getattr(self, "_pkg_dish_checks", []):
            chk.setChecked(True)
        self._on_pkg_dish_toggled()

    def _clear_all_pkg_dishes(self):
        """Uncheck every inline package dish and refresh counts."""
        for chk, _ in getattr(self, "_pkg_dish_checks", []):
            chk.setChecked(False)
        self._on_pkg_dish_toggled()

    def _build_step3(self):
        """Build step 3 (Payment): quantity/base-total controls, add-ons and cost box.

        Provides a pax + editable base-total row, a dynamic list of custom
        add-on/adjustment rows, and a live cost-breakdown card. In edit mode it
        re-parses any "[Add-ons: ...]" block from the stored notes back into rows.
        Returns the step's content QWidget.
        """
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(w)
        lay.setSpacing(12)
        lay.setContentsMargins(0, 0, 8, 0)

        lay.addWidget(_section_label("Payment Summary & Pricing Adjustments"))

        # Pax & Overall Package Total Adjustment Control Box
        pax_box = QFrame()
        pax_box.setObjectName("cardElevated")
        pax_lay = QHBoxLayout(pax_box)
        pax_lay.setContentsMargins(14, 10, 14, 10)
        pax_lay.setSpacing(10)

        self.lbl_pax_title = QLabel("📦 Quantity (Sets):")
        self.lbl_pax_title.setStyleSheet("font-weight: 600; font-size: 13px;")
        
        self.f_pay_pax = QSpinBox()
        self.f_pay_pax.setRange(1, 2000)
        self.f_pay_pax.setValue(self.f_pax.value())
        self.f_pay_pax.setFixedHeight(34)
        self.f_pay_pax.setFixedWidth(80)
        self.f_pay_pax.valueChanged.connect(self._on_pay_pax_changed)

        lbl_total_title = QLabel("📦 Base Total (₱):")
        lbl_total_title.setStyleSheet("font-weight: 600; font-size: 13px;")

        self.f_pay_package_total = QDoubleSpinBox()
        self.f_pay_package_total.setRange(0.0, 10000000.0)
        self.f_pay_package_total.setDecimals(2)
        self.f_pay_package_total.setPrefix("₱ ")
        self.f_pay_package_total.setFixedHeight(34)
        self.f_pay_package_total.setMinimumWidth(130)

        # Tracks whether the user has deliberately retyped the base total THIS
        # session. Only set once the field's valueChanged is connected below,
        # so the programmatic seed on the next line never counts as an
        # "override" — see _save()'s use of this flag for why that matters.
        self._base_total_overridden = False

        # Seed the editable base total from stored base total (on edit) or pax x selected package rate.
        pax_val = self.f_pax.value()
        initial_base_total = 0.0
        if getattr(self, "_edit_mode", False) and getattr(self, "_booking_data", None):
            stored_base = self._booking_data.get("base_total") or self._booking_data.get("bk_base_total")
            if stored_base:
                try:
                    initial_base_total = float(stored_base)
                except (ValueError, TypeError):
                    initial_base_total = 0.0
        if initial_base_total <= 0.0 and getattr(self, "_db_packages", None) and getattr(self, "_selected_pkg", 0) is not None:
            if self._selected_pkg < len(self._db_packages):
                rate = float(self._db_packages[self._selected_pkg].get("price_per_pax", 0))
                initial_base_total = pax_val * rate
        self.f_pay_package_total.setValue(initial_base_total)
        self.f_pay_package_total.valueChanged.connect(lambda: self._update_cost())
        self.f_pay_package_total.valueChanged.connect(self._mark_base_total_overridden)

        pax_lay.addWidget(self.lbl_pax_title)
        pax_lay.addWidget(self.f_pay_pax)
        pax_lay.addSpacing(10)
        pax_lay.addWidget(lbl_total_title)
        pax_lay.addWidget(self.f_pay_package_total)
        pax_lay.addStretch()
        lay.addWidget(pax_box)
        self._update_pax_set_labels()

        # Custom Add-ons & Adjustments Card
        addon_card = QFrame()
        addon_card.setObjectName("cardElevated")
        addon_lay = QVBoxLayout(addon_card)
        addon_lay.setContentsMargins(14, 12, 14, 12)
        addon_lay.setSpacing(10)

        addon_head = QHBoxLayout()
        addon_title = QLabel("Custom Add-ons & Price Adjustments")
        addon_title.setStyleSheet("font-weight: 700; font-size: 13px;")
        addon_head.addWidget(addon_title)
        addon_head.addStretch()

        btn_add_addon = QPushButton("  Add Custom Add-on")
        btn_add_addon.setIcon(get_icon("plus", color="#FFFFFF", size=QSize(14, 14)))
        btn_add_addon.setIconSize(QSize(14, 14))
        btn_add_addon.setCursor(Qt.PointingHandCursor)
        btn_add_addon.setFixedHeight(34)
        btn_add_addon.setStyleSheet("""
            QPushButton {
                font-size: 12px;
                font-weight: 700;
                background-color: #2563EB;
                color: #FFFFFF;
                border: 1px solid #3B82F6;
                border-radius: 6px;
                padding: 0 12px;
            }
            QPushButton:hover {
                background-color: #1D4ED8;
                border-color: #60A5FA;
            }
            QPushButton:pressed {
                background-color: #1E40AF;
            }
        """)
        btn_add_addon.clicked.connect(lambda: self._add_addon_row())
        addon_head.addWidget(btn_add_addon)
        addon_lay.addLayout(addon_head)

        self._addon_container = QVBoxLayout()
        self._addon_container.setSpacing(8)
        addon_lay.addLayout(self._addon_container)

        lay.addWidget(addon_card)

        # Cost Breakdown Card
        self._cost_box = QFrame()
        self._cost_box.setObjectName("costBox")
        cb_lay = QVBoxLayout(self._cost_box)
        cb_lay.setSpacing(8)
        cb_lay.setContentsMargins(16, 14, 16, 14)

        cb_title = QLabel("COST BREAKDOWN")
        cb_title.setStyleSheet(_cost_breakdown_style())
        cb_lay.addWidget(cb_title)

        self._lbl_base      = QLabel()
        self._lbl_base.setStyleSheet(_cost_base_style())
        cb_lay.addWidget(self._lbl_base)

        # Itemized Add-ons breakdown card
        self._addon_breakdown_box = QFrame()
        self._addon_breakdown_box.setStyleSheet("""
            QFrame {
                background: rgba(255, 255, 255, 0.05);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 6px;
                padding: 6px 10px;
            }
        """)
        self._addon_breakdown_lay = QVBoxLayout(self._addon_breakdown_box)
        self._addon_breakdown_lay.setContentsMargins(6, 6, 6, 6)
        self._addon_breakdown_lay.setSpacing(5)
        cb_lay.addWidget(self._addon_breakdown_box)
        self._addon_breakdown_box.setVisible(False)

        self._lbl_addons    = QLabel()
        self._lbl_addons.setStyleSheet("font-size: 13px; font-weight: 700; color: #F59E0B;")
        cb_lay.addWidget(self._lbl_addons)

        self._lbl_total     = QLabel()
        self._lbl_total.setStyleSheet("font-size: 16px; font-weight: 800; color: #38BDF8; padding-top: 4px;")
        cb_lay.addWidget(self._lbl_total)

        self._lbl_deposit   = QLabel()
        self._lbl_deposit.setStyleSheet(_price_style(13))
        cb_lay.addWidget(self._lbl_deposit)

        note = QLabel("Payments are recorded in the Billing module after booking is created.")
        note.setWordWrap(True)
        note.setStyleSheet(_muted_style(12) + " padding-top: 4px;")
        cb_lay.addWidget(note)

        lay.addWidget(self._cost_box)

        # Pre-populate existing add-ons if in edit mode
        if self._edit_mode and self._booking_data:
            # Restore add-ons from additional_charges or parsed out of notes
            notes_str = str(self._booking_data.get("notes") or "")
            raw_charges = self._booking_data.get("additional_charges") or []
            addon_charges, _ = repo.extract_and_clean_addons(notes_str, raw_charges)
            for chg in addon_charges:
                desc = str(chg.get("description") or chg.get("ac_description") or "").strip().rstrip(":")
                amt = float(chg.get("amount") or chg.get("ac_amount") or 0.0)
                if desc:
                    self._add_addon_row(desc, amt)

        self.f_pax.valueChanged.connect(self._sync_pay_pax)
        self._update_cost()

        lay.addStretch()
        return w


    def _on_pay_pax_changed(self, val: int):
        """Mirror the step-3 pax spin box back to the step-1 pax field and recost.

        Signals on the target are blocked to avoid a feedback loop between the
        two synchronized pax controls.
        """
        if hasattr(self, "f_pax") and self.f_pax.value() != val:
            self.f_pax.blockSignals(True)
            self.f_pax.setValue(val)
            self.f_pax.blockSignals(False)
            self._update_cost()

    def _sync_pay_pax(self, val: int):
        """Mirror the step-1 pax field into the step-3 pax spin box (loop-safe)."""
        if hasattr(self, "f_pay_pax") and self.f_pay_pax.value() != val:
            self.f_pay_pax.blockSignals(True)
            self.f_pay_pax.setValue(val)
            self.f_pay_pax.blockSignals(False)

    def _add_addon_row(self, name: str = "", amount: float = 0.0):
        """Append an editable custom add-on/adjustment row (description + amount + delete).

        Optionally pre-filled with ``name``/``amount`` (negative = discount). Each
        edit triggers a cost recalculation; the row is tracked in ``_addon_items``.
        """
        row_w = QWidget()
        row_lay = QHBoxLayout(row_w)
        row_lay.setContentsMargins(0, 0, 0, 0)
        row_lay.setSpacing(10)

        name_edit = QLineEdit()
        name_edit.setPlaceholderText("Description (e.g. Lechon Belly, Sound System, Discount)...")
        name_edit.setFixedHeight(34)
        if name:
            name_edit.setText(name)
        name_edit.textChanged.connect(lambda: self._update_cost())

        amt_edit = QLineEdit()
        amt_edit.setPlaceholderText("Amount (₱) e.g. 5000 or -1000")
        amt_edit.setFixedHeight(34)
        amt_edit.setFixedWidth(130)
        if amount != 0.0:
            amt_edit.setText(str(amount))
        amt_edit.textChanged.connect(lambda: self._update_cost())

        del_btn = QPushButton()
        del_btn.setIcon(get_icon("trash", color="#EF4444", size=QSize(14, 14)))
        del_btn.setFixedSize(34, 34)
        del_btn.setCursor(Qt.PointingHandCursor)
        del_btn.clicked.connect(lambda: self._remove_addon_row(row_w))

        row_lay.addWidget(name_edit, 1)
        row_lay.addWidget(amt_edit)
        row_lay.addWidget(del_btn)

        self._addon_container.addWidget(row_w)
        self._addon_items.append((row_w, name_edit, amt_edit))
        self._update_cost()

    def _remove_addon_row(self, row_w: QWidget):
        """Remove add-on row ``row_w`` from the list and layout, then recost."""
        self._addon_items = [(w, n, a) for w, n, a in self._addon_items if w != row_w]
        row_w.hide()
        row_w.deleteLater()
        self._update_cost()

    def _mark_base_total_overridden(self, *_args):
        """Flag that the Base Total field was changed after its initial seed.

        _save() uses this to decide whether to trust the field's current
        value as a deliberate manual override, or to ignore it and recompute
        the package-only base fresh from the current selection — which is
        what prevents a stale/already-addons-inclusive stored base total from
        being compounded with the add-ons total again on save.
        """
        self._base_total_overridden = True

    def _update_cost(self):
        """Recompute the live cost breakdown (base + add-ons + deposit) and update labels.

        Derives the base total from the editable base-total field when present,
        otherwise from pax x rate (custom items sum or selected package rate).
        Sums add-on rows (negatives allowed), rebuilds the itemized add-on
        breakdown, computes the grand total (floored at 0) and the required
        deposit from business policy. Safe to call before step 3 is built: it
        returns early if the payment labels do not yet exist.
        """
        pax = self.f_pay_pax.value() if hasattr(self, "f_pay_pax") else (self.f_pax.value() if hasattr(self, "f_pax") else 100)

        if hasattr(self, "f_pay_package_total"):
            base_total = self.f_pay_package_total.value()
        else:
            # Fallback path (step-3 field not built yet): derive base from pax x rate.
            pkg_idx = getattr(self, "_selected_pkg", None)
            db_pkgs = getattr(self, "_db_packages", [])
            if getattr(self, "btn_custom", None) and self.btn_custom.isChecked():
                # Custom mode: rate is the sum of the checked custom items' prices.
                rate = 0.0
                for chk, item in getattr(self, "_custom_checks", []):
                    if chk.isChecked():
                        rate += float(item.get("price", 0))
                base_total = pax * rate
            else:
                if pkg_idx is not None and db_pkgs and pkg_idx < len(db_pkgs):
                    rate = float(db_pkgs[pkg_idx]["price_per_pax"])
                    base_total = pax * rate
                else:
                    base_total = 0.0

        # Sum custom add-ons & collect items for itemized breakdown
        addons_total = 0.0
        addon_rows_data = []
        for _, n_edit, a_edit in getattr(self, "_addon_items", []):
            name_txt = n_edit.text().strip()
            amt_txt = a_edit.text().strip().replace(",", "")
            try:
                amt_val = float(amt_txt) if amt_txt else 0.0
            except ValueError:
                amt_val = 0.0
            if name_txt or amt_val != 0.0:
                addons_total += amt_val
                addon_rows_data.append((name_txt or "Custom Add-on", amt_val))

        # Clear existing breakdown item widgets
        if hasattr(self, "_addon_breakdown_lay"):
            while self._addon_breakdown_lay.count():
                child = self._addon_breakdown_lay.takeAt(0)
                if child:
                    if child.widget():
                        child.widget().deleteLater()
                    elif child.layout():
                        while child.layout().count():
                            sub = child.layout().takeAt(0)
                            if sub.widget():
                                sub.widget().deleteLater()

            if addon_rows_data:
                lbl_hdr = QLabel("<b>➕ Itemized Add-ons & Adjustments:</b>")
                lbl_hdr.setStyleSheet("font-size: 12px; color: #F59E0B; margin-bottom: 2px;")
                self._addon_breakdown_lay.addWidget(lbl_hdr)

                for desc, amt in addon_rows_data:
                    row_h = QHBoxLayout()
                    row_h.setContentsMargins(4, 2, 4, 2)
                    sign = "+" if amt >= 0 else "-"
                    lbl_desc = QLabel(f"• {desc}")
                    lbl_desc.setStyleSheet("font-size: 12.5px; color: #FFFFFF; font-weight: 600;")
                    lbl_val = QLabel(f"{sign}₱{abs(amt):,.2f}")
                    lbl_val.setStyleSheet("font-size: 13px; font-weight: 800; color: #F59E0B;" if amt >= 0 else "font-size: 13px; font-weight: 800; color: #10B981;")
                    row_h.addWidget(lbl_desc, 1)
                    row_h.addWidget(lbl_val)
                    self._addon_breakdown_lay.addLayout(row_h)

                self._addon_breakdown_box.setVisible(True)
            else:
                self._addon_breakdown_box.setVisible(False)

        # Grand total can never be negative even if discounts exceed the base.
        grand_total = max(0.0, base_total + addons_total)
        self._last_grand_total = grand_total

        # Required deposit % comes from business policy; default 30% if unavailable.
        try:
            policy = repo.get_business_policy()
            pct = float(policy.get("min_downpayment_pct", 30))
            allow_zero = policy.get("allow_zero_downpayment", False)
        except Exception:
            pct = 30
            allow_zero = False
        deposit = round(grand_total * pct / 100, 2)

        # Step 3 (Payment) labels only exist after that step is first built (lazy).
        # Guard all references so _update_cost is safe to call from earlier steps.
        if not hasattr(self, "_lbl_base"):
            return

        rate_per_pax = (base_total / pax) if pax > 0 else 0.0
        self._lbl_base.setText(f"Base Package Total: ₱{base_total:,.2f}  (₱{rate_per_pax:,.2f}/set for {pax} set(s))")
        if addons_total != 0:
            sign = "+" if addons_total > 0 else "-"
            self._lbl_addons.setText(f"Custom Add-ons Total: {sign} ₱{abs(addons_total):,.2f}")
            self._lbl_addons.setVisible(True)
        else:
            self._lbl_addons.setVisible(False)

        self._lbl_total.setText(f"Grand Total: ₱{grand_total:,.2f}")
        if allow_zero:
            self._lbl_deposit.setText("No downpayment required.")
        else:
            self._lbl_deposit.setText(f"Required {pct:.0f}% Downpayment: ₱{deposit:,.2f}")

    def _refresh_step(self, direction=0):
        """Show the current step and sync all step-dependent chrome.

        Builds the step if needed, switches the stack, optionally slide-animates
        in the given ``direction`` (1 forward, -1 back), updates the progress
        indicator, subtitle, "x / N" hint, Back-button visibility and the
        Next/Save button label & icon (Save on the last step).
        """
        self._ensure_step_built(self._step)
        self._stack.setCurrentIndex(self._step)
        if direction:
            animate_slide_fade_in(
                self._stack.currentWidget(),
                offset_x=10 * direction,
                duration=200,
            )
        self._step_indicator.set_step(self._step)
        self._subtitle_lbl.setText(f"Step {self._step + 1} of {len(_STEPS)} — {_STEPS[self._step]}")
        self._step_hint.setText(f"{self._step + 1} / {len(_STEPS)}")
        self._btn_back.setVisible(self._step > 0)
        is_last = self._step == len(_STEPS) - 1
        if is_last:
            self._btn_next.setText("Save Booking")
            self._btn_next.setIcon(get_icon("check", color="#F9FAFB", size=QSize(14, 14)))
        else:
            self._btn_next.setText("Next  ")
            self._btn_next.setIcon(get_icon("chevron-right", color="#F9FAFB", size=QSize(14, 14)))

        if self._step == 2 and getattr(self, "_order_type", "package") == "food_set":
            self._update_fs_summary()

    def _validate_current(self):
        """Validate (and lightly normalize) the currently visible step.

        Step 0 requires a selected customer (otherwise flags an error and returns
        False) and copies the entered contact/email/address onto the selection.
        Step 1 requires an occasion and defaults a blank venue to "To be followed".
        Returns True when the step may be advanced, False to block navigation.
        """
        if self._step == 0:
            sel = self.f_customer_search.get_selection()
            if not sel or not sel.get("name", "").strip():
                self.f_customer_search.set_error()
                return False
            self.f_customer_search.clear_error()
            if hasattr(self, "f_contact") and self.f_contact.text().strip():
                sel["contact"] = self.f_contact.text().strip()
            if hasattr(self, "f_email") and self.f_email.text().strip():
                sel["email"] = self.f_email.text().strip()
            if hasattr(self, "f_address") and self.f_address.text().strip():
                sel["address"] = self.f_address.text().strip()
                # Do NOT auto-copy customer home address into venue — venue is event location!
        if self._step == 1:
            if not self.f_occasion.currentText().strip():
                self.f_occasion.setFocus()
                self.f_occasion.setStyleSheet("border: 1px solid #EF4444; border-radius: 8px;")  # red error border
                return False
            self.f_occasion.setStyleSheet(_combo_style())
            # Venue is optional / TBA: if left blank, automatically set to 'To be followed'
            if hasattr(self, "f_venue") and not self.f_venue.text().strip():
                self.f_venue.setText("To be followed")
            if hasattr(self, "f_venue"):
                self.f_venue.setStyleSheet("")
        if self._step == 2 and getattr(self, "_order_type", "package") == "food_set":
            total_sets = sum(sp.value() for sp in getattr(self, "_fs_qty_spins", {}).values())
            target_sets = self.f_num_sets.value() if hasattr(self, "f_num_sets") else 0
            if total_sets <= 0:
                if hasattr(self, "_fs_summary_lbl"):
                    self._fs_summary_lbl.setText("⚠️ Please select at least 1 Food Set (qty > 0) to continue.")
                    self._fs_summary_lbl.setStyleSheet("font-size: 12.5px; font-weight: 700; color: #F59E0B; padding-top: 6px;")
                return False
            if target_sets > 0 and total_sets < target_sets:
                if hasattr(self, "_fs_summary_lbl"):
                    rem = target_sets - total_sets
                    self._fs_summary_lbl.setText(f"⚠️ Target requirement: {target_sets} sets required ({total_sets} selected, {rem} more needed). Please select {rem} more set(s) or adjust No. of Sets in Event Details.")
                    self._fs_summary_lbl.setStyleSheet("font-size: 12.5px; font-weight: 700; color: #F59E0B; padding-top: 6px;")
                return False
            if target_sets > 0 and total_sets > target_sets:
                if hasattr(self, "_fs_summary_lbl"):
                    over = total_sets - target_sets
                    self._fs_summary_lbl.setText(f"⚠️ Target exceeded: {total_sets} / {target_sets} sets selected ({over} over limit). Please adjust before proceeding.")
                    self._fs_summary_lbl.setStyleSheet("font-size: 12.5px; font-weight: 700; color: #EF4444; padding-top: 6px;")
                return False
            if target_sets <= 0 and hasattr(self, "f_num_sets"):
                self.f_num_sets.blockSignals(True)
                self.f_num_sets.setValue(total_sets)
                self.f_num_sets.blockSignals(False)
        return True

    def _go_next(self):
        """Advance to the next step (or save on the last step) after validation.

        Blocks if the current step fails validation. When entering step 2 it
        rebuilds that step's pane if the Order Type changed since it was last
        built. When entering step 3 it recomputes the base total from the
        current menu/sets selection, then animates the transition. On the
        final step it delegates to ``_save``.
        """
        if not self._validate_current():
            return
        if self._step < len(_STEPS) - 1:
            self._step += 1
            if self._step == 2 and getattr(self, "_step2_dirty", False) and self._step_widgets[2] is not None:
                self._rebuild_step2()
            if self._step == 3:
                # Recalculate package total based on current step 3 selection if not manually overridden
                order_type = getattr(self, "_order_type", "package")
                pax = self.f_pax.value()
                if order_type == "food_set":
                    rate = 0.0
                    fs_total = 0.0
                    for pkg in getattr(self, "_fs_set_packages", []):
                        sp = getattr(self, "_fs_qty_spins", {}).get(pkg["id"])
                        if sp:
                            fs_total += sp.value() * float(pkg["price_per_pax"])
                    if hasattr(self, "f_pay_package_total") and self.f_pay_package_total.value() <= 0:
                        self.f_pay_package_total.setValue(fs_total)
                elif getattr(self, "btn_custom", None) and self.btn_custom.isChecked():
                    rate = sum(float(item.get("price", 0)) for chk, item in getattr(self, "_custom_checks", []) if chk.isChecked())
                    if hasattr(self, "f_pay_package_total") and self.f_pay_package_total.value() <= 0:
                        self.f_pay_package_total.setValue(pax * rate)
                else:
                    pkg_idx = getattr(self, "_selected_pkg", None)
                    db_pkgs = getattr(self, "_db_packages", [])
                    rate = float(db_pkgs[pkg_idx]["price_per_pax"]) if (pkg_idx is not None and db_pkgs and pkg_idx < len(db_pkgs)) else 0.0
                    if hasattr(self, "f_pay_package_total") and self.f_pay_package_total.value() <= 0:
                        self.f_pay_package_total.setValue(pax * rate)
                self._update_cost()
            self._refresh_step(direction=1)
        else:
            self._save()

    def _go_back(self):
        """Return to the previous step (no-op on the first step)."""
        if self._step > 0:
            self._step -= 1
            self._refresh_step(direction=-1)

    def _save(self):
        """Assemble the final booking dict, emit ``booking_saved`` and accept the dialog.

        Normalizes the venue, shows the saving overlay and disables the nav
        buttons, resolves the menu (package vs custom) with its selected dishes
        and rate, folds custom add-ons into both the total and a "[Add-ons: ...]"
        notes suffix, computes the base/grand total and recorded downpayment, and
        preserves the original status/paid amount in edit mode. Emits a flat dict
        consumed by the caller and closes via ``accept()``.
        """
        venue_val = self.f_venue.text().strip() if hasattr(self, "f_venue") else ""
        # Treat blank / placeholder venues as the canonical "To be followed".
        if not venue_val or venue_val.lower() in ("tbd", "tba", "client venue"):
            venue_val = "To be followed"

        self._overlay.show_overlay("Saving reservation & updating schedule...")
        self._btn_next.setText("  Saving...")
        self._btn_next.setEnabled(False)
        self._btn_back.setEnabled(False)
        QApplication.processEvents()

        menu_type = "package"
        db_pkgs = getattr(self, "_db_packages", [])
        pkg_idx = getattr(self, "_selected_pkg", None)
        selected_dishes = []
        package_id = None
        sets_payload = []
        order_type = getattr(self, "_order_type", "package")

        if order_type == "food_set":
            # Food Set: build the `sets` list (set_id/name/quantity/unit_price/dishes)
            # from each set card's quantity stepper + its customized dish list.
            menu_type = "food_set"
            for pkg in getattr(self, "_fs_set_packages", []):
                pid = pkg["id"]
                qty_spin = getattr(self, "_fs_qty_spins", {}).get(pid)
                qty = qty_spin.value() if qty_spin else 0
                if qty <= 0:
                    continue
                chosen_names = getattr(self, "_fs_dish_selected", {}).get(pid)
                if chosen_names is None:
                    default_items = repo.get_package_items(pid)
                    chosen_names = [p.get("item_name") for p in default_items if p.get("item_name")]
                cat_lookup = getattr(self, "_fs_cat_lookup", {})
                dishes = [
                    {
                        "name": name,
                        "category": cat_lookup.get(name.strip().lower(), "Main Dish"),
                        "price": 0.0,
                        "quantity": 1,
                    }
                    for name in chosen_names if name
                ]
                sets_payload.append({
                    "set_id":     pid,
                    "name":       pkg["name"],
                    "quantity":   qty,
                    "unit_price": float(pkg["price_per_pax"]),
                    "dishes":     dishes,
                })
            menu_value = ", ".join(f"{s['name']} x{s['quantity']}" for s in sets_payload) or "Food Set Order"
            rate = 0.0  # base total for sets is computed directly from sets_payload below
            selected_dishes = [d["name"] for s in sets_payload for d in s["dishes"]]
        elif order_type == "food_tray":
            # Food Tray: same as a Custom Menu order, but tagged menu_type="food_tray".
            menu_type = "food_tray"
            selected_items = [
                item.get("item") or item.get("name", "")
                for chk, item in getattr(self, "_custom_checks", [])
                if chk.isChecked()
            ]
            menu_value = ", ".join(selected_items) if selected_items else "Food Tray Order"
            rate = sum(
                float(item.get("price", 0))
                for chk, item in getattr(self, "_custom_checks", [])
                if chk.isChecked()
            )
            selected_dishes = [it for it in selected_items if it]
        elif getattr(self, "btn_custom", None) and self.btn_custom.isChecked():
            # Custom menu: menu_value is a comma-joined list of the checked items.
            menu_type = "custom"
            selected_items = [
                item.get("item") or item.get("name", "")
                for chk, item in getattr(self, "_custom_checks", [])
                if chk.isChecked()
            ]
            menu_value = ", ".join(selected_items) if selected_items else "Custom Menu"
            rate = sum(
                float(item.get("price", 0))
                for chk, item in getattr(self, "_custom_checks", [])
                if chk.isChecked()
            )
            selected_dishes = [it for it in selected_items if it]
        else:
            menu_type = "food_service" if order_type == "food_service" else "package"
            if db_pkgs and pkg_idx is not None and pkg_idx < len(db_pkgs):
                pkg_obj = db_pkgs[pkg_idx]
                menu_value = pkg_obj["name"]
                rate = float(pkg_obj["price_per_pax"])
                package_id = pkg_obj.get("id")
            else:
                menu_value = "Food & Services Package" if order_type == "food_service" else "Standard Package"
                rate = 0.0

            # Prefer the cached per-package selection; else read the live checkboxes.
            if package_id and package_id in getattr(self, "_pkg_selected_dishes", {}):
                selected_dishes = self._pkg_selected_dishes[package_id]
            else:
                selected_dishes = [
                    dish.get("item") or dish.get("name") or dish.get("item_name", "")
                    for chk, dish in getattr(self, "_pkg_dish_checks", [])
                    if chk.isChecked() and (dish.get("item") or dish.get("name") or dish.get("item_name"))
                ]

        pax = self.f_pay_pax.value() if hasattr(self, "f_pay_pax") else self.f_pax.value()
        
        # Collect custom add-ons and calculate total add-on amount.
        # Reads the editable add-on rows tracked in _addon_items (row_widget,
        # name_edit, amount_edit) - the same list _update_cost() sums for the
        # live breakdown, so the saved total matches what the user sees.
        addon_summary_list = []
        addons_total = 0.0
        for _row_w, n_edit, a_edit in getattr(self, "_addon_items", []):
            name = n_edit.text().strip()
            amt_txt = a_edit.text().strip().replace(",", "")
            try:
                amt = float(amt_txt) if amt_txt else 0.0
            except ValueError:
                amt = 0.0
            if not name and amt == 0.0:
                continue
            addons_total += amt
            label = name or "Custom Add-on"
            # Serialize with an explicit sign so the parse-back in _build_step3
            # restores discounts (negative amounts) correctly on edit.
            if amt < 0:
                addon_summary_list.append(f"{label} (-₱{abs(amt):,.0f})")
            else:
                addon_summary_list.append(f"{label} (₱{amt:,.0f})")

        # Package base total: recomputed fresh from the current package/pax (or
        # food-set/custom) selection by default. We deliberately do NOT trust a
        # value merely inherited from a previous save (e.g. the stored
        # bk_base_total loaded when this booking was opened for editing) —
        # if that figure had ever drifted to include add-ons (from a past bug,
        # or a stray manual edit), reusing it here would double-count the
        # add-ons on every subsequent save. Only a value the user deliberately
        # retyped THIS session (tracked by _base_total_overridden) is honored
        # as an intentional manual override.
        if order_type == "food_set":
            fresh_base_total = sum(s["unit_price"] * s["quantity"] for s in sets_payload)
        else:
            fresh_base_total = float(pax * rate)

        if getattr(self, "_base_total_overridden", False) and hasattr(self, "f_pay_package_total") and self.f_pay_package_total.value() > 0:
            base_total = self.f_pay_package_total.value()
        elif fresh_base_total > 0:
            base_total = fresh_base_total
        elif hasattr(self, "f_pay_package_total"):
            base_total = self.f_pay_package_total.value()
        else:
            base_total = 0.0

        grand_total = max(0.0, base_total + addons_total)  # never negative
        total = grand_total

        # Serialize add-ons into the notes as a "[Add-ons: ...]" suffix so they
        # can be parsed back out when this booking is later edited (see _build_step3).
        notes_text = self.f_notes.toPlainText().strip()
        structured_addons = []
        for _row_w, n_edit, a_edit in getattr(self, "_addon_items", []):
            name = n_edit.text().strip()
            amt_txt = a_edit.text().strip().replace(",", "")
            try:
                amt = float(amt_txt) if amt_txt else 0.0
            except ValueError:
                amt = 0.0
            if not name and amt == 0.0:
                continue
            structured_addons.append({"description": name or "Custom Add-on", "amount": amt})

        if addon_summary_list:
            addons_str = "Add-ons: " + ", ".join(addon_summary_list)
            notes_text = f"{notes_text}\n[{addons_str}]".strip() if notes_text else f"[{addons_str}]"

        selected_customer = self.f_customer_search.get_selection() or {}
        # Preserve the original status/paid amount when editing; new bookings start PENDING.
        orig_status = self._booking_data.get("status") if self._booking_data else "PENDING"
        orig_paid = float(self._booking_data.get("amount_paid") or 0.0) if self._booking_data else 0.0
        recorded_down = orig_paid if orig_paid > 0 else (getattr(self, "_last_deposit", 0.0) if hasattr(self, "_last_deposit") else 0.0)

        # End time is only recorded when the user opted in via the checkbox.
        end_time_val = self.f_end_time.time().toString("hh:mm AP") if (hasattr(self, "chk_end_time") and self.chk_end_time.isChecked()) else ""
        motif_val = self.f_motif.text().strip() if hasattr(self, "f_motif") else ""
        if not motif_val:
            motif_val = "Standard"  # default theme/motif when left blank

        # Pickup / Drop-off time are opt-in (like end time); None when not set.
        pickup_val = (
            self.f_pickup_time.time().toString("hh:mm AP")
            if (hasattr(self, "chk_pickup_time") and self.chk_pickup_time.isChecked()) else None
        )
        dropoff_val = (
            self.f_dropoff_time.time().toString("hh:mm AP")
            if (hasattr(self, "chk_dropoff_time") and self.chk_dropoff_time.isChecked()) else None
        )
        # No. of sets: for Food Set orders this is the sum of each set's quantity;
        # otherwise it's whatever the user entered on the Event step (0 = n/a).
        if order_type == "food_set":
            num_sets_val = sum(s["quantity"] for s in sets_payload)
        else:
            num_sets_val = self.f_num_sets.value() if hasattr(self, "f_num_sets") else 0

        # Flat booking payload emitted to the caller (several keys are duplicated
        # under alternate names, e.g. time/event_time and color/motif, for
        # compatibility with different consumers of this signal).
        data = {
            "db_id":           self._booking_data.get("db_id") if self._booking_data else None,
            "name":            selected_customer.get("name", ""),
            "contact":         self.f_contact.text().strip(),
            "email":           self.f_email.text().strip(),
            "address":         self.f_address.text().strip(),
            "occasion":        self.f_occasion.currentText().strip(),
            "venue":           venue_val,
            "date":            self.f_date.date().toString("MMM dd, yyyy"),
            "time":            self.f_time.time().toString("hh:mm AP"),
            "event_time":      self.f_time.time().toString("hh:mm AP"),
            "end_time":        end_time_val,
            "event_end_time":  end_time_val,
            "pickup_time":     pickup_val,
            "dropoff_time":    dropoff_val,
            "num_sets":        num_sets_val,
            "pax":             pax,
            "notes":           notes_text,
            "additional_charges": structured_addons,
            "menu_type":       menu_type,
            "menu_value":      menu_value,
            "package_id":      package_id,
            "selected_dishes": selected_dishes,
            "sets":            sets_payload,
            "base_total":      base_total,
            "bk_base_total":   base_total,
            "total":           total,
            "amount_paid":     recorded_down,
            "down_payment":    recorded_down,
            "color_theme":     clean_motif_name(motif_val),
            "color":           clean_motif_name(motif_val),
            "motif":           clean_motif_name(motif_val),
            "status":          orig_status or "PENDING",
        }
        self.booking_saved.emit(data)
        self.accept()
