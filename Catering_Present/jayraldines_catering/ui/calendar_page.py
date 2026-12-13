"""Booking calendar page for the Jayraldine's Catering desktop app.

Renders a month grid (:class:`DayCell`) with per-day catering bookings, a
right-hand side panel that lists the selected day's schedule
(:class:`ScheduleCard`), and a dialog for manually editing a day's events
(:class:`ManageScheduleDialog`). :class:`CalendarPage` is the top-level page
widget that wires the grid, side panel, header actions (import/export/template
download/new booking) and asynchronous month-data loading together.

Data is fetched from ``utils.repository`` (keyed by ``(year, month, day)``) and
loaded off the UI thread via ``utils.data_loader.run_async`` so month
navigation never blocks the interface. Daily capacity is capped at 600 pax,
which drives the colour-coded fullness indicators throughout the page.
"""

import calendar
from datetime import datetime, date as date_type
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFrame,
                               QLabel, QPushButton, QGridLayout, QScrollArea,
                               QSizePolicy, QDialog, QLineEdit, QFormLayout, QTimeEdit,
                               QFileDialog, QMessageBox)
from PySide6.QtCore import Qt, Signal, QSize, QTime

from utils.icons import btn_icon_primary, btn_icon_secondary, btn_icon_muted, get_icon
from utils.data_loader import run_async
from components.booking_modal import BookingModal
from components.dialogs import confirm, success, prompt_file_saved
import utils.repository as repo
import utils.exporter as _exporter
import utils.importer as _importer
def _clean_css_color(c: str, default: str = "#3B82F6") -> str:
    """Ensure c is a valid CSS hex color string to avoid Qt CSS parse warnings."""
    if not c or not isinstance(c, str):
        return default
    c = c.strip()
    if not c:
        return default
    if c.startswith("#") and len(c) in (4, 7, 9) and all(ch in "0123456789abcdefABCDEF" for ch in c[1:]):
        return c
    from PySide6.QtGui import QColor
    qc = QColor(c)
    if qc.isValid():
        return qc.name()
    named_map = {
        "white": "#FFFFFF",
        "standard": "#3B82F6",
        "red": "#EF4444",
        "blue": "#3B82F6",
        "green": "#10B981",
        "gold": "#F59E0B",
        "orange": "#F97316",
        "purple": "#8B5CF6",
        "pink": "#EC4899",
        "custom color": "#3B82F6",
    }
    return named_map.get(c.lower(), default)


class AnimatedCard(QFrame):
    """Base card frame styled via the ``#card`` object name in the app QSS."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")

# --- HELPER: Clickable Day Cell ---
class DayCell(QFrame):
    """A single clickable day tile in the month grid.

    Displays the day number, a colour-coded total-pax tag, and a stack of
    per-event labels. Emits :attr:`clicked` (carrying the day-of-month int)
    when a populated in-month cell is pressed. Out-of-month / filler cells
    (``day_num == 0`` or ``is_current_month=False``) render as inert blanks.
    """

    # Emitted with the day-of-month number when the cell is clicked.
    clicked = Signal(int)
    # Emitted with the day-of-month number when "Show N more" is clicked.
    show_more_clicked = Signal(int)

    def __init__(self, day_num, is_current_month=True, is_today=False, parent=None):
        """Build the tile for ``day_num``.

        :param day_num: Day of month (0 marks an empty filler cell).
        :param is_current_month: False for leading/trailing days shown as blanks.
        :param is_today: True if this cell represents the real-world current date.
        :param parent: Optional Qt parent widget.
        """
        super().__init__(parent)
        self.day_num = day_num
        self.is_current_month = is_current_month
        self.is_today = is_today
        
        # Responsive sizing (fits comfortably on 1280x720 / 1366x768 monitors)
        self.setMinimumSize(80, 68)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # Inline event rows are capped dynamically based on cell height so a
        # busy day never clips its own text or hides "Show N more" on small screens.
        self._all_events = []
        self.EVENTS_CAP = 2
        
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(5, 5, 5, 5)
        self.layout.setSpacing(2)

        if not is_current_month or day_num == 0:
            # Empty filler cell (padding days from adjacent months) — no header,
            # no events box, and rendered invisible so the grid stays aligned.
            self.setStyleSheet("background: transparent; border: none;")
        else:
            self.setObjectName("dayCell")
            # "active" drives the selected-day highlight via QSS; toggled in
            # CalendarPage.on_day_clicked and re-polished to force a repaint.
            self.setProperty("active", False)
            self.setProperty("today", "true" if is_today else "false")
            
            # Top Header Row: Day Number (left) & Today Badge & Pax Tag (right)
            self.top_row = QHBoxLayout()
            self.top_row.setContentsMargins(0, 0, 0, 0)
            self.top_row.setSpacing(4)

            self.lbl_day = QLabel(str(day_num))
            self.lbl_day.setObjectName("dayNumber")
            if is_today:
                self.lbl_day.setStyleSheet("color: #10B981; font-weight: 800; font-size: 13.5px;")
            self.top_row.addWidget(self.lbl_day)

            if is_today:
                self.lbl_today = QLabel("TODAY")
                self.lbl_today.setObjectName("todayBadge")
                self.lbl_today.setStyleSheet(
                    "background-color: #10B981; color: #FFFFFF; "
                    "font-weight: 800; font-size: 7.5px; padding: 1px 4px; "
                    "border-radius: 3px; letter-spacing: 0.3px;"
                )
                self.top_row.addWidget(self.lbl_today)

            self.lbl_pax_tag = QLabel("")
            self.lbl_pax_tag.setAlignment(Qt.AlignCenter)
            self.lbl_pax_tag.hide()
            self.top_row.addWidget(self.lbl_pax_tag)

            self.top_row.addStretch()
            self.layout.addLayout(self.top_row)

            # Container for event item widgets
            self.events_box = QVBoxLayout()
            self.events_box.setContentsMargins(0, 0, 0, 0)
            self.events_box.setSpacing(2)
            self.layout.addLayout(self.events_box)

            self.layout.addStretch()

            if is_today:
                self.setStyleSheet(
                    "QFrame#dayCell { "
                    "  border: 2px solid #10B981; "
                    "  background-color: rgba(16, 185, 129, 0.08); "
                    "  border-radius: 8px; "
                    "} "
                    "QFrame#dayCell:hover { "
                    "  border: 2px solid #34D399; "
                    "  background-color: rgba(16, 185, 129, 0.14); "
                    "} "
                    "QFrame#dayCell[active='true'] { "
                    "  border: 2.5px solid #10B981; "
                    "  background-color: rgba(16, 185, 129, 0.20); "
                    "}"
                )

    def set_events(self, events):
        """Populate the cell with a day's bookings.

        Sums the pax across ``events`` to colour the header tag (green/gold/red
        by fullness against the 600-pax cap), then renders the (capped,
        toggleable) event rows via :meth:`_render_event_rows`. No-op for
        filler cells or empty ``events``.

        :param events: List of event dicts (keys like ``pax``, ``occasion``,
            ``time``, ``color_theme``) for this day.
        """
        if not self.is_current_month or self.day_num == 0 or not events:
            return

        total_pax = sum(int(e.get("pax", 0) or 0) for e in events)

        # 1. Update Header Pax Tag on the top right; colour by capacity band so
        #    near-full (400+) and fully-booked (600) days read at a glance.
        self.lbl_pax_tag.setText(f"{total_pax}p")
        self.lbl_pax_tag.show()
        if total_pax >= 600:
            self.lbl_pax_tag.setStyleSheet("background-color: rgba(248,113,113,0.22); color: #f87171; font-weight: 700; font-size: 9.5px; padding: 1px 4px; border-radius: 3px;")
        elif total_pax >= 400:
            self.lbl_pax_tag.setStyleSheet("background-color: rgba(197,164,109,0.22); color: #c5a46d; font-weight: 700; font-size: 9.5px; padding: 1px 4px; border-radius: 3px;")
        else:
            self.lbl_pax_tag.setStyleSheet("background-color: rgba(110,231,183,0.22); color: #6ee7b7; font-weight: 700; font-size: 9.5px; padding: 1px 4px; border-radius: 3px;")

        self._all_events = events
        self._render_event_rows()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.is_current_month or self.day_num == 0:
            return
        # Show 1 event pill + "Show N more" on compact monitors (< 108px cell height),
        # and 2 event pills on taller monitors.
        new_cap = 1 if self.height() < 108 else 2
        if new_cap != self.EVENTS_CAP:
            self.EVENTS_CAP = new_cap
            if self._all_events:
                self._render_event_rows()

    def _render_event_rows(self):
        """Render up to ``EVENTS_CAP`` event rows plus a "Show N more" link
        that opens the full-day events modal when the day has more events.
        """
        # Clear any existing event items (including a previous toggle label).
        while self.events_box.count():
            item = self.events_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        events = self._all_events
        N = len(events)
        show_n = min(N, self.EVENTS_CAP)
        visible = events[:show_n]

        # Display booking items (capped at EVENTS_CAP).
        # Fallback palette cycles per-event when a booking has no explicit colour.
        border_colors = ["#38BDF8", "#F59E0B", "#34D399", "#A855F7", "#F43F5E", "#06B6D4", "#EC4899"]

        for idx, ev in enumerate(visible):
            # Occasion/name is resolved from several possible keys; upper-cased for the tag.
            raw_occ = str(ev.get("occasion") or "").strip()
            raw_pkg = str(ev.get("package_name") or ev.get("menu") or "").strip()
            if repo._is_food_order(pkg_name=raw_pkg, occasion=raw_occ):
                if not raw_occ or raw_occ.upper() in ("EVENT", "SPECIAL EVENT", "GENERAL EVENT"):
                    occ = "FOOD SET" if "set" in raw_pkg.lower() else "FOOD PACKS"
                else:
                    occ = raw_occ.upper()
            else:
                occ = str(raw_occ or ev.get("name") or ev.get("customer_name") or "EVENT").strip().upper()
            t_raw = ev.get("time") or ev.get("event_time") or ""
            t_short = self._format_time_short(t_raw)
            pax = int(ev.get("pax", 0) or 0)

            # Prefer a booking's own colour; otherwise cycle the fallback palette.
            raw_col = ev.get("color_theme") or ev.get("color") or border_colors[idx % len(border_colors)]
            b_col = _clean_css_color(raw_col)
            title_txt = f"{occ} {t_short}".strip()

            html_text = (
                f"<div style='line-height:105%; margin:0; padding:0;'>"
                f"<span style='font-size:9.5px; font-weight:700; color:#F1F5F9;'>{title_txt}</span><br>"
                f"<span style='font-size:8.5px; font-weight:600; color:#94A3B8;'>{pax} PAX</span>"
                f"</div>"
            )
            pad = "1px 3px"

            item_lbl = QLabel(html_text)
            item_lbl.setTextFormat(Qt.RichText)
            item_lbl.setMinimumWidth(0)
            item_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Maximum)
            item_lbl.setStyleSheet(
                f"background-color: rgba(255, 255, 255, 0.05); "
                f"border-left: 2.5px solid {b_col}; "
                f"border-radius: 3px; "
                f"padding: {pad}; "
                f"margin: 0px;"
            )
            self.events_box.addWidget(item_lbl)

        if N > self.EVENTS_CAP:
            remaining = N - show_n
            more_lbl = QLabel(f"▾ Show {remaining} more")
            more_lbl.setCursor(Qt.PointingHandCursor)
            more_lbl.setAlignment(Qt.AlignCenter)
            more_lbl.setStyleSheet(
                "font-size: 8px; font-weight: 700; color: #38BDF8; "
                "padding: 2px 3px; margin-top: 1px;"
            )
            more_lbl.setToolTip("Click to view all events for this day")
            # Child-widget mousePressEvent doesn't bubble to DayCell's own
            # handler, so clicking "Show N more" opens the modal cleanly.
            more_lbl.mousePressEvent = lambda _e: self.show_more_clicked.emit(self.day_num)
            self.events_box.addWidget(more_lbl)

    def set_data(self, total_pax, booking_count, events=None):
        """Populate the cell from pre-aggregated totals or a full event list.

        When ``events`` is given it defers to :meth:`set_events` (full render);
        otherwise it only shows the summary pax tag from ``total_pax`` when
        ``booking_count`` is positive. No-op for filler cells.

        :param total_pax: Aggregate pax for the day (used in summary mode).
        :param booking_count: Number of bookings; <= 0 renders nothing.
        :param events: Optional full event list to render in detail.
        """
        if events is not None:
            self.set_events(events)
        else:
            if not self.is_current_month or self.day_num == 0 or booking_count <= 0:
                return
            self.lbl_pax_tag.setText(f"{total_pax}p")
            self.lbl_pax_tag.show()

    @staticmethod
    def _format_time_short(t_raw) -> str:
        """Normalise a time value to a compact tag string (e.g. ``6PM``).

        Accepts either a ``datetime``/``time`` object or a string in one of
        several common formats, parses it, then strips leading zeros, the
        ``:00`` minutes, and spaces to keep the calendar tile tag short.

        :param t_raw: Raw time (object or string); falsy returns ``""``.
        :returns: Upper-cased compact time label, or ``""`` if unparseable/empty.
        """
        if not t_raw:
            return ""
        if hasattr(t_raw, "strftime"):
            # Already a datetime/time object — format directly.
            s = t_raw.strftime("%I:%M %p").lstrip("0")
        else:
            # String input: try each known format until one parses.
            s = str(t_raw).strip()
            for fmt in ("%H:%M:%S", "%H:%M", "%I:%M %p", "%I:%M%p"):
                try:
                    parsed = datetime.strptime(s, fmt).time()
                    s = parsed.strftime("%I:%M %p").lstrip("0")
                    break
                except ValueError:
                    continue
        # Collapse ":00" and whitespace so "6:00 PM" -> "6PM" for tight tiles.
        return s.replace(":00 ", " ").replace(" ", "").upper()

    def mousePressEvent(self, event):
        """Emit :attr:`clicked` for real in-month days; ignore filler cells."""
        if self.is_current_month and self.day_num != 0:
            self.clicked.emit(self.day_num)
            super().mousePressEvent(event)

# --- HELPER: Schedule Item Card ---
class ScheduleCard(AnimatedCard):
    """Side-panel card summarising one event for the selected day.

    Shows the event name, pax badge, and (for repository-sourced bookings) a
    reference, status dot, and payment state; plus time, venue, and optional
    theme/notes. The left border colour distinguishes booking vs. manual
    entries (or uses an explicit ``color_theme``).
    """

    def __init__(self, event_name, pax, time, location, source="manual", ref=None, status=None,
                 theme_notes=None, balance=0.0, total_amount=0.0, amount_paid=0.0, color_theme=None,
                 occasion=None, parent=None):
        """Build the schedule card.

        :param event_name: Event/occasion title.
        :param pax: Guest count shown in the badge.
        :param time: Time string; reformatted to AM/PM if not already ranged/tagged.
        :param location: Venue text.
        :param source: ``"booking"`` (from repository) or ``"manual"`` — sets default border.
        :param ref: Booking reference, shown only for booking-sourced cards.
        :param status: Booking status (CONFIRMED/PENDING/COMPLETED) driving the status dot colour.
        :param theme_notes: Optional theme/notes line (hidden if empty or "Standard Setup").
        :param balance: Outstanding balance; drives the payment badge.
        :param total_amount: Total contract amount; payment badge only shown when > 0.
        :param amount_paid: Amount already paid; distinguishes partial vs. unpaid.
        :param color_theme: Explicit left-border colour override.
        :param occasion: Occasion/event type (e.g. "Christening", "Wedding Reception");
            shown as its own line since ``event_name`` here is the customer/booking
            name, not the occasion.
        :param parent: Optional Qt parent widget.
        """
        super().__init__(parent)
        # Explicit theme wins; else blue for bookings, brand red for manual entries.
        raw_b_col = color_theme if color_theme else ("#3B82F6" if source == "booking" else "#E11D48")
        border_color = _clean_css_color(raw_b_col)
        self.setStyleSheet(f"QFrame#card {{ border-left: 4px solid {border_color}; border-radius: 8px; }}")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(6)

        top_row = QHBoxLayout()
        title = QLabel(event_name)
        title.setObjectName("h3")
        title.setWordWrap(True)
        pax_lbl = QLabel(f"{pax} pax")
        pax_lbl.setObjectName("badgeInfo")
        top_row.addWidget(title, 1)
        top_row.addWidget(pax_lbl)
        layout.addLayout(top_row)

        if source == "booking" and ref:
            meta_row = QHBoxLayout()
            meta_row.setSpacing(8)
            ref_lbl = QLabel(f"Booking: {ref}")
            ref_lbl.setStyleSheet("font-size:11px;color:#3B82F6;font-weight:700;")
            meta_row.addWidget(ref_lbl)

            if status:
                st_colors = {"CONFIRMED": "#22C55E", "PENDING": "#F59E0B", "COMPLETED": "#10B981"}
                st_lbl = QLabel(f"● {status.capitalize()}")
                st_lbl.setStyleSheet(f"font-size:11px;font-weight:700;color:{st_colors.get(str(status).upper(),'#9CA3AF')};")
                meta_row.addWidget(st_lbl)
            meta_row.addStretch()
            layout.addLayout(meta_row)

            # Payment badge on its own row so long amounts never overflow the card width.
            if total_amount > 0:
                pay_row = QHBoxLayout()
                if balance <= 0:
                    pay_lbl = QLabel("Fully Paid")
                    pay_lbl.setStyleSheet("font-size:10px;font-weight:700;color:#22C55E;background:rgba(34,197,94,0.12);padding:2px 8px;border-radius:4px;")
                elif amount_paid > 0:
                    pay_lbl = QLabel(f"₱ {amount_paid:,.0f} Paid (Bal: ₱{balance:,.0f})")
                    pay_lbl.setStyleSheet("font-size:10px;font-weight:700;color:#38BDF8;background:rgba(56,189,248,0.12);padding:2px 8px;border-radius:4px;")
                else:
                    pay_lbl = QLabel("Unpaid (₱ 0 DP)")
                    pay_lbl.setStyleSheet("font-size:10px;font-weight:700;color:#F59E0B;background:rgba(245,158,11,0.12);padding:2px 8px;border-radius:4px;")
                pay_lbl.setWordWrap(True)
                pay_row.addWidget(pay_lbl)
                pay_row.addStretch()
                layout.addLayout(pay_row)

        # Only reformat when the value isn't already a range or AM/PM string,
        # so pre-formatted times pass through untouched.
        disp_time = str(time).strip()
        if " – " not in disp_time and not ("AM" in disp_time.upper() or "PM" in disp_time.upper()):
            disp_time = repo.format_time_ampm(disp_time, default="To be followed")
        time_lbl = QLabel(f"🕒 Time: {disp_time}")
        time_lbl.setObjectName("subtitle")
        loc_lbl = QLabel(f"📍 Venue: {location}")
        loc_lbl.setObjectName("subtitle")
        loc_lbl.setWordWrap(True)
        pax_detail_lbl = QLabel(f"👥 Pax: {pax}")
        pax_detail_lbl.setObjectName("subtitle")
        layout.addWidget(time_lbl)
        layout.addWidget(loc_lbl)
        layout.addWidget(pax_detail_lbl)

        occ_text = str(occasion or "").strip()
        if occ_text:
            occ_lbl = QLabel(f"🎉 Occasion: {occ_text}")
            occ_lbl.setObjectName("subtitle")
            occ_lbl.setWordWrap(True)
            layout.addWidget(occ_lbl)

        if theme_notes and theme_notes != "Standard Setup":
            theme_lbl = QLabel(f"🎨 Theme/Notes: {theme_notes}")
            theme_lbl.setStyleSheet("font-size:11px;color:#C084FC;font-style:italic;")
            theme_lbl.setWordWrap(True)
            layout.addWidget(theme_lbl)

# --- MANAGE DAY SCHEDULE DIALOG ---
class ManageScheduleDialog(QDialog):
    """Modal dialog for adding/removing the manual events of a single day.

    Presents the day's current events with delete buttons and a form to append
    new ones. On save it exposes the edited list via :meth:`get_result`; the
    caller persists only the manual entries. The events list is copied on init
    so edits are discarded if the dialog is cancelled.
    """

    def __init__(self, parent=None, date_str="", events=None):
        """Set up a frameless, translucent modal for ``date_str``.

        :param parent: Optional Qt parent widget.
        :param date_str: Human-readable date shown in the header.
        :param events: Existing events for the day (copied; ``None`` -> empty).
        """
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(480)
        self.setModal(True)
        self._events = list(events or [])  # working copy; committed only on save
        self._result = None                # populated by _save, read by get_result
        self._date_str = date_str
        self._build_ui()

    def _build_ui(self):
        """Construct the dialog's card, event list, add-event form, and buttons."""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)

        container = QFrame()
        container.setObjectName("card")
        lay = QVBoxLayout(container)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(16)

        header = QHBoxLayout()
        title = QLabel(f"Manage Schedule — {self._date_str}")
        title.setObjectName("h3")
        header.addWidget(title)
        header.addStretch()
        close_btn = QPushButton()
        close_btn.setIcon(get_icon("close", color="#6B7280", size=QSize(14, 14)))
        close_btn.setIconSize(QSize(14, 14))
        close_btn.setFixedSize(28, 28)
        close_btn.setStyleSheet("background: transparent; border: none;")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.reject)
        header.addWidget(close_btn)
        lay.addLayout(header)

        div = QFrame()
        div.setObjectName("divider")
        lay.addWidget(div)

        self._events_layout = QVBoxLayout()
        self._events_layout.setSpacing(8)
        lay.addLayout(self._events_layout)
        self._refresh_events()

        add_lbl = QLabel("Add New Event")
        add_lbl.setObjectName("h3")
        lay.addWidget(add_lbl)

        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignRight)
        self._name_f = QLineEdit()
        self._name_f.setPlaceholderText("Event name")
        self._pax_f = QLineEdit()
        self._pax_f.setPlaceholderText("Number of guests")
        self._time_f = QTimeEdit()
        self._time_f.setDisplayFormat("hh:mm AP")
        self._time_f.setTime(QTime(18, 0))
        self._loc_f = QLineEdit()
        self._loc_f.setPlaceholderText("Venue / location")
        for lbl, w in [("Event Name *", self._name_f), ("Pax *", self._pax_f),
                        ("Time", self._time_f), ("Venue", self._loc_f)]:
            form.addRow(QLabel(lbl), w)
        lay.addLayout(form)

        self._err = QLabel("")
        self._err.setStyleSheet("color: #E11D48; font-size: 12px;")
        self._err.hide()
        lay.addWidget(self._err)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setObjectName("secondaryButton")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        add_btn = QPushButton("  Add Event")
        add_btn.setObjectName("primaryButton")
        add_btn.setCursor(Qt.PointingHandCursor)
        add_btn.clicked.connect(self._add_event)
        save_btn = QPushButton("  Save Schedule")
        save_btn.setObjectName("goldButton")
        save_btn.setCursor(Qt.PointingHandCursor)
        save_btn.clicked.connect(self._save)
        btn_row.addWidget(cancel)
        btn_row.addWidget(add_btn)
        btn_row.addWidget(save_btn)
        lay.addLayout(btn_row)

        outer.addWidget(container)

    def _refresh_events(self):
        """Re-render the editable event rows from ``self._events``.

        Clears the layout (removing widgets so it shrinks), then rebuilds one
        row per event with a delete button, or a placeholder when empty.
        """
        while self._events_layout.count():
            item = self._events_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if not self._events:
            lbl = QLabel("No events yet. Add one below.")
            lbl.setObjectName("subtitle")
            self._events_layout.addWidget(lbl)
            return
        for i, ev in enumerate(self._events):
            row = QHBoxLayout()
            info = QLabel(f"{ev['name']}  ·  {ev['pax']} pax  ·  {ev['time']}  ·  {ev['loc']}")
            info.setObjectName("subtitle")
            info.setWordWrap(True)
            del_btn = QPushButton()
            del_btn.setIcon(get_icon("trash", color="#EF4444", size=QSize(13, 13)))
            del_btn.setIconSize(QSize(13, 13))
            del_btn.setFixedSize(26, 26)
            del_btn.setStyleSheet("background: transparent; border: none;")
            del_btn.setCursor(Qt.PointingHandCursor)
            # Bind the current index via default arg so each row deletes itself.
            del_btn.clicked.connect(lambda _, idx=i: self._remove_event(idx))
            row.addWidget(info)
            row.addWidget(del_btn)
            w = QWidget()
            w.setLayout(row)
            self._events_layout.addWidget(w)

    def _add_event(self):
        """Validate the form and append a new manual event, then reset inputs.

        Requires a name and a numeric pax; on failure it surfaces an inline
        error and leaves the form intact.
        """
        name = self._name_f.text().strip()
        pax_text = self._pax_f.text().strip()
        if not name or not pax_text:
            self._err.setText("Event name and pax are required.")
            self._err.show()
            return
        try:
            pax = int(pax_text)
        except ValueError:
            # Non-numeric pax — reject with an inline message.
            self._err.setText("Pax must be a number.")
            self._err.show()
            return
        self._err.hide()
        self._events.append({
            "name": name,
            "pax":  pax,
            "time": self._time_f.time().toString("hh:mm AP"),
            "loc":  self._loc_f.text().strip() or "TBD",
        })
        self._name_f.clear()
        self._pax_f.clear()
        self._loc_f.clear()
        self._refresh_events()

    def _remove_event(self, idx):
        """Delete the event at ``idx`` (bounds-checked) and re-render the list."""
        if 0 <= idx < len(self._events):
            self._events.pop(idx)
            self._refresh_events()

    def _save(self):
        """Commit the working copy to ``self._result`` and accept the dialog."""
        self._result = list(self._events)
        self.accept()

    def get_result(self):
        """Return the saved event list, or ``None`` if the dialog was cancelled."""
        return self._result


def _make_schedule_card(event):
    """Build a :class:`ScheduleCard` from a calendar event dict."""
    return ScheduleCard(
        event["name"], event["pax"], event["time"], event["loc"],
        source=event.get("source", "manual"),
        ref=event.get("ref"),
        status=event.get("status"),
        theme_notes=event.get("description_theme") or event.get("theme") or event.get("notes"),
        balance=float(event.get("balance") or 0.0),
        total_amount=float(event.get("total_amount") or 0.0),
        amount_paid=float(event.get("amount_paid") or 0.0),
        color_theme=event.get("color_theme") or event.get("color"),
        occasion=event.get("occasion"),
    )


class DayEventsDialog(QDialog):
    """Modal dialog showing all scheduled events for a single day."""

    def __init__(self, parent=None, date_str="", events=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(540)
        self.setMaximumHeight(680)
        self.setModal(True)
        self._date_str = date_str
        self._events = list(events or [])
        self._build_ui()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)

        container = QFrame()
        container.setObjectName("card")
        lay = QVBoxLayout(container)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(14)

        total_pax = sum(int(e.get("pax", 0) or 0) for e in self._events)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel(self._date_str)
        title.setObjectName("h3")
        sub = QLabel(f"{len(self._events)} Events · {total_pax} / 600 Pax")
        sub.setStyleSheet("color: #94A3B8; font-size: 12px; font-weight: 600;")
        title_box.addWidget(title)
        title_box.addWidget(sub)
        header.addLayout(title_box)
        header.addStretch()

        close_btn = QPushButton()
        close_btn.setIcon(get_icon("close", color="#6B7280", size=QSize(14, 14)))
        close_btn.setIconSize(QSize(14, 14))
        close_btn.setFixedSize(28, 28)
        close_btn.setStyleSheet("background: transparent; border: none;")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        header.addWidget(close_btn, alignment=Qt.AlignTop)
        lay.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setMinimumHeight(260)
        scroll.setMaximumHeight(460)

        list_widget = QWidget()
        list_lay = QVBoxLayout(list_widget)
        list_lay.setContentsMargins(0, 0, 6, 0)
        list_lay.setSpacing(10)

        for ev in self._events:
            list_lay.addWidget(_make_schedule_card(ev))
        list_lay.addStretch()

        scroll.setWidget(list_widget)
        lay.addWidget(scroll)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_close = QPushButton("Close")
        btn_close.setObjectName("secondaryBtn")
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)

        outer.addWidget(container)


# --- MAIN PAGE ---
class CalendarPage(QWidget):
    """Top-level booking-calendar page (month grid + day schedule side panel).

    Owns the month navigation state (:attr:`current_year`/:attr:`current_month`),
    a ``(year, month, day) -> [events]`` cache (:attr:`_db_cache`), and the
    header actions (template download, import, PDF export, new booking). Month
    data is loaded asynchronously and re-fetched whenever app-wide booking
    signals fire (see :meth:`_mark_dirty`). A ``_dirty`` flag defers reloads
    until the page is actually shown.
    """

    def __init__(self, parent=None):
        """Build the header, calendar grid, and schedule side panel, then wire
        data-refresh signals and trigger the initial render.

        :param parent: Optional Qt parent widget.
        """
        super().__init__(parent)
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(40, 40, 40, 40)
        main_layout.setSpacing(32)

        # Determine current real-world date to seed the visible month.
        today = datetime.now()
        self.current_year = today.year
        self.current_month = today.month

        # --- Top Header ---
        header_row = QHBoxLayout()
        v_title = QVBoxLayout()
        v_title.setSpacing(4)
        title = QLabel("Booking Calendar")
        title.setObjectName("h1")
        sub = QLabel("Manage catering schedule and daily capacity limits (Max: 600 Pax).")
        sub.setObjectName("subtitle")
        v_title.addWidget(title)
        v_title.addWidget(sub)
        header_row.addLayout(v_title)
        
        header_row.addStretch()

        btn_template = QPushButton("  Download Template")
        btn_template.setObjectName("secondaryButton")
        btn_template.setIcon(btn_icon_secondary("download"))
        btn_template.setIconSize(QSize(15, 15))
        btn_template.setCursor(Qt.PointingHandCursor)
        btn_template.clicked.connect(self._download_template)
        header_row.addWidget(btn_template)

        btn_import = QPushButton("  Import")
        btn_import.setObjectName("secondaryButton")
        btn_import.setIcon(btn_icon_secondary("import"))
        btn_import.setIconSize(QSize(15, 15))
        btn_import.setCursor(Qt.PointingHandCursor)
        btn_import.clicked.connect(self._open_import_dialog)
        header_row.addWidget(btn_import)

        btn_export = QPushButton("  Export PDF")
        btn_export.setObjectName("secondaryButton")
        btn_export.setIcon(btn_icon_secondary("export"))
        btn_export.setIconSize(QSize(15, 15))
        btn_export.setCursor(Qt.PointingHandCursor)
        btn_export.clicked.connect(self._export_pdf)
        header_row.addWidget(btn_export)

        btn_add = QPushButton("  Add New Booking")
        btn_add.setObjectName("primaryButton")
        btn_add.setIcon(btn_icon_primary("plus"))
        btn_add.setIconSize(QSize(16, 16))
        btn_add.setCursor(Qt.PointingHandCursor)
        btn_add.clicked.connect(self._open_booking_modal)
        header_row.addWidget(btn_add)
        main_layout.addLayout(header_row)

        # --- Main Split Area ---
        split_layout = QHBoxLayout()
        split_layout.setSpacing(24)

        # ==========================================
        # LEFT: CALENDAR GRID
        # ==========================================
        cal_container = QFrame()
        cal_container.setObjectName("card")
        cal_layout = QVBoxLayout(cal_container)
        cal_layout.setContentsMargins(24, 24, 24, 24)

        # Calendar Header & Controls
        cal_head = QHBoxLayout()
        cal_head.setSpacing(14)
        self.month_lbl = QLabel()
        self.month_lbl.setObjectName("h2")
        cal_head.addWidget(self.month_lbl)

        self.month_stats_badge = QLabel("0 Total Bookings  •  0 Pax")
        self.month_stats_badge.setStyleSheet(
            "background: rgba(225, 29, 72, 0.1); color: #E11D48; font-weight: 700; "
            "font-size: 12px; padding: 5px 14px; border-radius: 8px; border: 1px solid rgba(225, 29, 72, 0.25);"
        )
        cal_head.addWidget(self.month_stats_badge)
        
        cal_head.addStretch()
        legend = QLabel("🟢 Today  |  Available  |  Near Full (400+)  |  Fully Booked (600)")
        legend.setStyleSheet("font-size: 12px; font-weight: 600; color: #9aa0a6; margin-right: 24px;")
        cal_head.addWidget(legend)

        # Dynamic Nav Buttons
        btn_prev = QPushButton()
        btn_today = QPushButton("Today")
        btn_next = QPushButton()
        
        btn_prev.setObjectName("secondaryButton")
        btn_prev.setIcon(btn_icon_secondary("chevron-left"))
        btn_prev.setIconSize(QSize(16, 16))
        btn_today.setObjectName("secondaryButton")
        btn_next.setObjectName("secondaryButton")
        btn_next.setIcon(btn_icon_secondary("chevron-right"))
        btn_next.setIconSize(QSize(16, 16))
        
        btn_prev.clicked.connect(self.go_prev_month)
        btn_today.clicked.connect(self.go_today)
        btn_next.clicked.connect(self.go_next_month)

        nav_layout = QHBoxLayout()
        nav_layout.setSpacing(8)
        nav_layout.addWidget(btn_prev)
        nav_layout.addWidget(btn_today)
        nav_layout.addWidget(btn_next)
        cal_head.addLayout(nav_layout)
        
        cal_layout.addLayout(cal_head)
        cal_layout.addSpacing(16)

        # Calendar Grid Layout
        self.grid = QGridLayout()
        self.grid.setSpacing(0)
        
        # Day Headers
        days = ["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"]
        for col, day in enumerate(days):
            lbl = QLabel(day)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet("font-weight: 800; color: #64748B; font-size: 12px; padding: 10px 0px;")
            self.grid.addWidget(lbl, 0, col)

        # Maps (year, month, day) -> list of event dicts for the loaded month.
        self._db_cache: dict = {}

        cal_layout.addLayout(self.grid)
        split_layout.addWidget(cal_container, 7) # Takes 70% space

        # ==========================================
        # RIGHT: SIDE PANEL (Schedule Details)
        # ==========================================
        self.side_panel = QFrame()
        self.side_panel.setObjectName("sidePanel")
        self.side_panel.setFixedWidth(340)
        self.side_panel.setMinimumHeight(300)
        self.side_panel.setMaximumHeight(620)
        self.side_panel.setVisible(False) 
        
        sp_layout = QVBoxLayout(self.side_panel)
        sp_layout.setContentsMargins(0, 0, 0, 0)
        sp_layout.setSpacing(0)

        # Red Header Box
        self.sp_header = QFrame()
        self.sp_header.setObjectName("panelHeader")
        sph_layout = QVBoxLayout(self.sp_header)
        sph_layout.setContentsMargins(24, 24, 24, 24)
        
        close_row = QHBoxLayout()
        self.lbl_panel_date = QLabel("Date")
        self.lbl_panel_date.setStyleSheet("color: white; font-size: 20px; font-weight: 800;")
        close_row.addWidget(self.lbl_panel_date)
        
        btn_close = QPushButton()
        btn_close.setIcon(btn_icon_muted("close"))
        btn_close.setIconSize(QSize(16, 16))
        btn_close.setStyleSheet("background: transparent; border: none;")
        btn_close.clicked.connect(self._close_side_panel)
        btn_close.setCursor(Qt.PointingHandCursor)
        close_row.addWidget(btn_close, alignment=Qt.AlignTop)
        sph_layout.addLayout(close_row)
        
        # Capacity Box
        cap_box = QFrame()
        cap_box.setStyleSheet("background-color: rgba(255, 255, 255, 0.06); border-radius: 8px; margin-top: 15px;")
        cap_layout = QHBoxLayout(cap_box)
        
        # --- THE FIX: Force RichText and use <br> ---
        self.lbl_capacity = QLabel()
        self.lbl_capacity.setTextFormat(Qt.RichText)
        self.lbl_capacity.setText("TOTAL CAPACITY<br><span style='font-size: 28px; font-weight: 800;'>0</span> / 600 Pax")
        self.lbl_capacity.setStyleSheet("color: white; font-size: 12px; font-weight: 600;")
        
        cap_layout.addWidget(self.lbl_capacity)
        sph_layout.addWidget(cap_box)
        
        sp_layout.addWidget(self.sp_header)

        # Schedule Scroll Area
        sp_body = QWidget()
        self.sp_body_layout = QVBoxLayout(sp_body)
        self.sp_body_layout.setContentsMargins(20, 24, 20, 24)
        self.sp_body_layout.setSpacing(16)
        
        lbl_ds = QLabel("DAILY SCHEDULE")
        lbl_ds.setStyleSheet("color: #9aa0a6; font-size: 12px; font-weight: 800; letter-spacing: 0.5px;")
        self.sp_body_layout.addWidget(lbl_ds)

        self.cards_container = QVBoxLayout()
        self.cards_container.setSpacing(12)
        self.sp_body_layout.addLayout(self.cards_container)
        self.sp_body_layout.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("background: transparent;")
        scroll.setWidget(sp_body)
        sp_layout.addWidget(scroll, 1)

        # Bottom Button
        self._btn_manage = QPushButton("  Manage Day Schedule")
        self._btn_manage.setObjectName("goldButton")
        self._btn_manage.setMinimumHeight(40)
        self._btn_manage.setCursor(Qt.PointingHandCursor)
        self._btn_manage.clicked.connect(self._open_manage_schedule)
        sp_layout.addWidget(self._btn_manage)

        split_layout.addWidget(self.side_panel, 3) 
        main_layout.addLayout(split_layout)

        self._selected_day = None  # day-of-month currently shown in side panel

        self.cells = []       # DayCell widgets for the current month grid
        self._dirty = True    # forces a data reload on first showEvent
        self.render_calendar()

        # Any booking/payment/sync change elsewhere marks the calendar stale
        # and triggers a reload so the grid stays in sync app-wide.
        try:
            from utils.signals import app_events
            app_events().booking_saved.connect(self._mark_dirty)
            app_events().booking_created.connect(self._mark_dirty)
            app_events().booking_updated.connect(self._mark_dirty)
            app_events().payment_recorded.connect(self._mark_dirty)
            app_events().sync_completed.connect(self._mark_dirty)
            app_events().data_changed.connect(self._mark_dirty)
        except Exception:
            pass

        from components.loading_overlay import LoadingOverlay
        self._loader = LoadingOverlay(self, "Loading calendar schedule & events...")

    def _mark_dirty(self):
        """Signal slot: flag stale data and reload the visible month."""
        self._dirty = True
        self.reload()

    def refresh_permissions(self):
        """Show/hide the 'Manage Day Schedule' button per the user's rights.

        Visible only when the current user may create or edit bookings.
        """
        from utils.auth import SessionManager
        can_manage = SessionManager.has_permission("bookings", "create") or SessionManager.has_permission("bookings", "edit")
        if hasattr(self, "_btn_manage"):
            self._btn_manage.setVisible(can_manage)

    def showEvent(self, event):
        """On show, re-check permissions and reload data if marked dirty."""
        super().showEvent(event)
        self.refresh_permissions()
        if getattr(self, "_dirty", True):
            self.reload()

    def reload(self, sync: bool = False):
        """Refresh the current month's events from the repository.

        :param sync: When True, fetch on the calling (UI) thread and render
            immediately; otherwise fetch off-thread via ``run_async`` so the UI
            stays responsive. Clears the dirty flag and shows the loading overlay.
        """
        self._dirty = False
        self.refresh_permissions()
        year = self.current_year
        month = self.current_month
        if hasattr(self, "_loader"):
            self._loader.show_overlay("Loading calendar schedule & events...")
        if sync:
            # Blocking path (used when caller needs the data settled at once).
            month_events = repo.get_calendar_events_for_month(year, month)
            self._on_month_data_loaded(month_events)
            return
        run_async(self, lambda: repo.get_calendar_events_for_month(year, month), self._on_month_data_loaded)

    def _on_month_data_loaded(self, month_events):
        """Completion callback: swap in fetched month data and re-render.

        Guards against the widget having been destroyed mid-fetch, repopulates
        :attr:`_db_cache`, redraws the grid, re-opens the previously selected
        day (if any), and always hides the loading overlay.

        :param month_events: ``{(y, m, d): [events]}`` mapping (or falsy).
        """
        try:
            from shiboken6 import isValid
            # Async result may arrive after the page is torn down — bail safely.
            if not isValid(self):
                return
            self._db_cache.clear()
            self._db_cache.update(month_events or {})
            self.render_calendar()
            if self._selected_day is not None:
                self.on_day_clicked(self._selected_day)
        finally:
            if hasattr(self, "_loader"):
                self._loader.hide_overlay()

    # ==========================================
    # CALENDAR LOGIC
    # ==========================================
    def go_prev_month(self):
        """Step back one month (wrapping year at January) and reload."""
        self._selected_day = None
        self.current_month -= 1
        if self.current_month < 1:
            self.current_month = 12
            self.current_year -= 1
        self.reload()

    def go_next_month(self):
        """Step forward one month (wrapping year at December) and reload."""
        self._selected_day = None
        self.current_month += 1
        if self.current_month > 12:
            self.current_month = 1
            self.current_year += 1
        self.reload()

    def go_today(self):
        """Jump the view back to the real-world current month and reload."""
        self._selected_day = None
        today = datetime.now()
        self.current_year = today.year
        self.current_month = today.month
        self.reload()

    def _close_side_panel(self):
        """Hide the schedule side panel and clear the active day selection."""
        self._selected_day = None
        self.side_panel.setVisible(False)

    def render_calendar(self):
        """Rebuild the month grid from :attr:`_db_cache`.

        Updates the month label and totals badge, clears old cells, then lays
        out a Sunday-first grid of :class:`DayCell` widgets — attaching events
        and the click handler for in-month days — and sets row/column stretch
        so the grid fills the container evenly.
        """
        # Update Header Label & Stats
        month_name = calendar.month_name[self.current_month]
        self.month_lbl.setText(f"{month_name} {self.current_year}")

        # Compute total bookings and pax for this month by summing cache entries
        # whose key matches the visible year/month.
        total_m_bookings = 0
        total_m_pax = 0
        for (y, m, d), ev_list in self._db_cache.items():
            if y == self.current_year and m == self.current_month:
                total_m_bookings += len(ev_list)
                total_m_pax += sum(int(e.get("pax", 0) or 0) for e in ev_list)

        self.month_stats_badge.setText(
            f"{total_m_bookings} Total Booking{'s' if total_m_bookings != 1 else ''}  •  {total_m_pax:,} Pax"
        )

        # Hide side panel on month change
        self.side_panel.setVisible(False)

        # Clear existing cells (row 0 holds the SUN..SAT headers, left intact).
        for cell in self.cells:
            self.grid.removeWidget(cell)
            cell.deleteLater()
        self.cells.clear()

        # Generate new month grid (Sunday-first to match the day headers).
        today_date = date_type.today()
        calendar.setfirstweekday(calendar.SUNDAY)
        month_days = calendar.monthcalendar(self.current_year, self.current_month)

        row = 1  # row 0 is the weekday header row
        for week in month_days:
            for col, day_num in enumerate(week):
                # day_num == 0 marks padding days -> inert filler cell.
                is_today = (
                    day_num != 0 and
                    self.current_year == today_date.year and
                    self.current_month == today_date.month and
                    day_num == today_date.day
                )
                cell = DayCell(day_num, is_current_month=(day_num != 0), is_today=is_today)

                db_key = (self.current_year, self.current_month, day_num)
                if db_key in self._db_cache:
                    events = self._db_cache[db_key]
                    cell.set_events(events)

                cell.clicked.connect(self.on_day_clicked)
                cell.show_more_clicked.connect(self._open_day_events_modal)
                self.grid.addWidget(cell, row, col)
                self.cells.append(cell)
            self.grid.setRowStretch(row, 1)
            row += 1

        # Equal column stretch keeps all seven weekday columns the same width.
        for c_idx in range(7):
            self.grid.setColumnStretch(c_idx, 1)

    def _open_booking_modal(self):
        """Open the full booking-creation modal dialog."""
        modal = BookingModal(self)
        modal.exec()

    def _open_manage_schedule(self):
        """Open :class:`ManageScheduleDialog` for the selected day and persist edits.

        Passes the day's current events, and on accept saves only the manual
        entries (repository-sourced bookings are managed elsewhere), then
        reloads the month. No-op if no day is selected.
        """
        if self._selected_day is None:
            return
        month_name = calendar.month_name[self.current_month]
        date_str = f"{month_name} {self._selected_day}, {self.current_year}"
        db_key = (self.current_year, self.current_month, self._selected_day)
        events = list(self._db_cache.get(db_key, []))
        dlg = ManageScheduleDialog(self, date_str=date_str, events=events)
        if dlg.exec() == QDialog.Accepted:
            updated = dlg.get_result()
            if updated is not None:
                event_date = date_type(self.current_year, self.current_month, self._selected_day)
                # Persist only manual events; booking-sourced rows come from the DB.
                manual_only = [e for e in updated if e.get("source", "manual") == "manual"]
                try:
                    repo.save_calendar_day(event_date, manual_only)
                except Exception:
                    pass
                self.reload()
                success(self, message=f"Schedule for {date_str} updated successfully.")

    def on_day_clicked(self, day_num):
        """Select ``day_num``: highlight its cell and fill the schedule side panel.

        Resets the active highlight across all cells, marks the clicked one
        active, updates the panel date/capacity readout, rebuilds the schedule
        cards (or an empty-state label), toggles the manage button by
        permission, and reveals the side panel.

        :param day_num: Day-of-month that was clicked.
        """
        # Reset visual states (clear the previous selection highlight).
        for cell in self.cells:
            if cell.day_num != 0:
                cell.setProperty("active", False)
                cell.style().unpolish(cell)
                cell.style().polish(cell)

        # Highlight clicked cell
        clicked_cell = next((c for c in self.cells if c.day_num == day_num), None)
        if clicked_cell:
            clicked_cell.setProperty("active", True)
            clicked_cell.style().unpolish(clicked_cell)
            clicked_cell.style().polish(clicked_cell)

        # Update Side Panel
        month_name = calendar.month_name[self.current_month]
        self.lbl_panel_date.setText(f"{month_name} {day_num}, {self.current_year}")
        
        # Clear existing cards - must actually remove each item from the
        # layout via takeAt() before deleteLater(), otherwise the layout
        # never shrinks and every date click just keeps appending new cards
        # on top of old ones still pending deletion. Switching dates quickly
        # then piles up multiple waves of not-yet-destroyed widgets in the
        # same container at once, which was crashing widget construction
        # elsewhere with native "returned NULL" errors.
        while self.cards_container.count():
            item = self.cards_container.takeAt(0)
            if item and item.widget():
                item.widget().deleteLater()

        self._selected_day = day_num

        # Load events for the clicked day from the month cache.
        db_key = (self.current_year, self.current_month, day_num)
        if db_key in self._db_cache:
            events = self._db_cache[db_key]
            total_pax = sum(e["pax"] for e in events)
            self.lbl_capacity.setText(f"TOTAL CAPACITY<br><span style='font-size: 28px; font-weight: 800;'>{total_pax}</span> / 600 Pax")
            for event in events:
                self.cards_container.addWidget(_make_schedule_card(event))
        else:
            # --- THE FIX: Empty State ---
            self.lbl_capacity.setText("TOTAL CAPACITY<br><span style='font-size: 28px; font-weight: 800;'>0</span> / 600 Pax")
            empty_lbl = QLabel("No events scheduled for this day.")
            empty_lbl.setStyleSheet("color: #94A3B8; font-style: italic; font-size: 13px;")
            self.cards_container.addWidget(empty_lbl)

        from utils.auth import SessionManager
        can_manage = SessionManager.has_permission("bookings", "create") or SessionManager.has_permission("bookings", "edit")
        self._btn_manage.setVisible(can_manage)
        self.side_panel.setVisible(True)

    def _open_day_events_modal(self, day_num):
        """Select ``day_num`` and open a modal listing all events for that day."""
        self.on_day_clicked(day_num)
        db_key = (self.current_year, self.current_month, day_num)
        events = self._db_cache.get(db_key, [])
        if not events:
            return
        month_name = calendar.month_name[self.current_month]
        date_str = f"{month_name} {day_num}, {self.current_year}"
        dlg = DayEventsDialog(self, date_str=date_str, events=events)
        dlg.exec()

    def _download_template(self):
        """Prompt for a path and write a blank bookings import template (xlsx/csv)."""
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Booking Template", "jayraldines_booking_template.xlsx", "Excel Spreadsheet (*.xlsx);;CSV Files (*.csv)"
        )
        if not path:
            return  # user cancelled the save dialog
        err = _importer.generate_sample_csv("bookings", path)
        if not err:
            prompt_file_saved(self, path, title="Template Saved", message="Booking template saved successfully. Fill in your bookings and import them anytime.")
        else:
            QMessageBox.warning(self, "Save Failed", f"Could not generate booking template: {err}")

    def _open_import_dialog(self):
        """Launch the bookings import wizard; reload the month if it completes."""
        from components.import_dialog import ImportWizardDialog
        dlg = ImportWizardDialog(parent=self, default_entity="bookings")
        if dlg.exec():
            self.reload()

    def _export_pdf(self):
        """Open the calendar PDF export dialog seeded with the current month/business."""
        from components.calendar_export_dialog import CalendarExportDialog
        biz = repo.get_business_info()
        biz_name = biz.get("name", "Jayraldine's Catering")
        dlg = CalendarExportDialog(
            parent        = self,
            default_year  = self.current_year,
            default_month = self.current_month,
            biz_name      = biz_name,
        )
        dlg.exec()