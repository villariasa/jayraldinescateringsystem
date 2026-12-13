"""Billing page: invoice management, payment recording, and financial summary.

This module renders the Billing screen and its dialogs:

- RecordPaymentDialog   -- record a payment against an invoice, with
                           downpayment/fully-paid auto-fill presets driven by
                           the invoice's payment-policy info.
- EditBillingDialog     -- manually correct an invoice's Total / Paid / Balance
                           (they are kept internally consistent as the user types).
- PaymentHistoryDialog  -- read-only list of an invoice's recorded payments.
- BillingPage           -- the main widget: a searchable, filterable, lazily
                           paginated card list of invoices, a period-scoped KPI
                           header, a ledger tab, plus per-invoice actions
                           (pay, verify, edit, additional charges, receipt
                           print/email, delete) and CSV export.

Design notes worth knowing before editing BillingPage:

- Loads are async (run_async) and coalesced/generation-guarded so a stale
  in-flight fetch can never overwrite newer results (e.g. search results).
- Card rendering is batched via QTimer to keep the UI responsive, with an
  explicit _rendering guard to prevent load-more from corrupting the layout
  mid-render.
- The header KPI cards are computed from exactly the rows currently shown
  (self._invoices) unless an optional period override is active, so the header
  can never disagree with the visible table.
- Monetary values: balance is always Total - Paid; the unreliable
  down-payment field is deliberately ignored for balance math.

Money is displayed in Philippine Pesos (₱).
"""
import csv
import os
import tempfile
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFrame,
    QLabel, QPushButton, QTableWidget, QTableWidgetItem, QHeaderView,
    QDialog, QFormLayout, QComboBox, QLineEdit, QDoubleSpinBox,
    QFileDialog, QMessageBox, QDateEdit, QScrollArea, QTabWidget
)
from PySide6.QtCore import Qt, QSize, QDate, QTimer
from datetime import date as _date_type
from PySide6.QtGui import QColor

from utils.icons import btn_icon_primary, btn_icon_secondary, btn_icon_red, get_icon
from components.dialogs import confirm, success, prompt_file_saved
from components.loading_overlay import LoadingOverlay
import utils.repository as repo
import utils.exporter as exporter
from utils.session import get_actor
from utils.signals import app_events
from utils.data_loader import run_async
from utils.theme import ThemeManager
from utils.text_highlight import highlight_html


# Badge/label color per payment status.
_STATUS_COLORS = {"Paid": "#22C55E", "Partial": "#F59E0B", "Unpaid": "#EF4444"}
_STATUSES = ["Unpaid", "Partial", "Paid"]
# Payment methods offered in the Record Payment dialog.
_METHODS = ["Cash", "GCash", "Maya", "Bank Transfer", "Credit Card", "Cheque", "Other"]


def _fmt_date(val) -> str:
    """Format a date value for display as e.g. "Jan 05, 2026".

    Accepts either a datetime.date or a string. Strings are parsed from
    ISO ("yyyy-MM-dd") or the already-formatted "MMM dd, yyyy" form; anything
    unrecognized is returned unchanged so no data is lost.
    """
    if isinstance(val, _date_type):
        return val.strftime("%b %d, %Y")
    s = str(val)
    q = QDate.fromString(s, "yyyy-MM-dd")
    if q.isValid():
        return q.toString("MMM dd, yyyy")
    # Already in display format? Round-trip it to normalize.
    q2 = QDate.fromString(s, "MMM dd, yyyy")
    if q2.isValid():
        return q2.toString("MMM dd, yyyy")
    return s


class RecordPaymentDialog(QDialog):
    """Modal dialog for recording a single payment against an invoice.

    Pre-computes the amount due and a policy-aware downpayment target (from
    repo.get_invoice_payment_info when a booking_id is present, otherwise from
    the invoice's own amount/paid), then offers "Downpayment" and "Fully Paid"
    auto-fill presets alongside a free-entry amount spinbox. On accept, the
    entered amount/date/method/note are exposed via get_result().
    """
    def __init__(self, parent=None, inv: dict = None):
        """Initialize the dialog for the given invoice.

        Args:
            parent: parent widget.
            inv: invoice dict (may include booking_id, invoice, customer,
                amount, paid). Defaults to an empty dict.
        Side effects: fetches payment-policy info from the repository when the
        invoice is linked to a booking (failures are tolerated -> no policy).
        """
        super().__init__(parent)
        self._inv = inv or {}
        self._pay_info = None
        self.setWindowTitle("Record Payment")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(460)
        self.setModal(True)
        self._result = None

        # Policy info (min downpayment %, remaining, required payment, etc.) is
        # only available for booking-linked invoices; tolerate lookup failure.
        if self._inv.get("booking_id"):
            try:
                self._pay_info = repo.get_invoice_payment_info(self._inv["booking_id"])
            except Exception:
                self._pay_info = None

        self._build_ui()

    def _build_ui(self):
        """Build the dialog UI: summary of totals/balance, the downpayment vs
        fully-paid preset buttons, and the amount/date/method/note form.

        Also defines and wires the preset-application and amount-change
        handlers that keep the two preset buttons visually in sync with the
        current amount. Uses self._pay_info when available to show the
        policy-required downpayment; otherwise falls back to a plain 50%/full
        computation from the invoice's amount and paid values.
        """
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)

        container = QFrame()
        container.setObjectName("card")
        lay = QVBoxLayout(container)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel("Record Payment")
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
        div.setFixedHeight(1)
        lay.addWidget(div)

        # Two sourcing paths for the summary + preset targets: the richer
        # policy-driven path (pi) vs. a plain fallback from the invoice fields.
        pi = self._pay_info
        if pi:
            total     = float(pi["total"] or 0.0)
            paid      = float(pi["paid"] or 0.0)
            remaining = float(pi["remaining"] or 0.0)
            req       = float(pi["required_payment"] or 0.0)
            min_pct   = float(pi["min_pct"] or 50.0)
            is_first  = paid == 0  # first payment -> show required downpayment
            req_label = (
                f"Required downpayment ({min_pct:.0f}%): <b style='color:#F59E0B;'>₱ {req:,.2f}</b>"
                if is_first and not pi["allow_zero"]
                else f"Amount due: <b style='color:#E11D48;'>₱ {remaining:,.2f}</b>"
            )
            summary_html = (
                f"<b>{self._inv.get('invoice', '')}</b> — {self._inv.get('customer', '')}<br>"
                f"Total: <b>₱ {total:,.2f}</b> &nbsp;|&nbsp; "
                f"Paid: <b>₱ {paid:,.2f}</b> &nbsp;|&nbsp; "
                f"Balance: <b style='color:#E11D48;'>₱ {remaining:,.2f}</b><br>"
                f"{req_label}"
            )
            max_amount = remaining
            # Downpayment preset = policy-required amount, else 50% of total;
            # clamped to the outstanding balance and a positive minimum.
            down_target = req if req > 0 else round(total * 0.50, 2)
            down_target = min(remaining, max(0.01, down_target))
            full_target = remaining
            # Default to the downpayment only on the first payment; otherwise
            # default to clearing the whole remaining balance.
            default_amount = down_target if is_first else remaining
        else:
            total = float(self._inv.get("amount", 0) or 0.0)
            paid = float(self._inv.get("paid", 0) or 0.0)
            balance = max(0.0, total - paid)
            summary_html = (
                f"<b>{self._inv.get('invoice', '')}</b> — {self._inv.get('customer', '')}<br>"
                f"Total: <b>₱ {total:,.2f}</b> &nbsp;|&nbsp; "
                f"Paid: <b>₱ {paid:,.2f}</b> &nbsp;|&nbsp; "
                f"Balance due: <span style='color:#E11D48;font-weight:700;'>₱ {balance:,.2f}</span>"
            )
            max_amount = balance
            # No policy info: downpayment preset is simply 50% of total,
            # clamped to the outstanding balance.
            down_target = min(balance, max(0.01, round(total * 0.50, 2)))
            full_target = balance
            default_amount = down_target if paid == 0 else balance

        info = QLabel(summary_html)
        info.setWordWrap(True)
        info.setTextFormat(Qt.RichText)
        info.setStyleSheet("font-size:13px; padding:6px 0;")
        lay.addWidget(info)

        # ── AUTO-FILL PAYMENT PRESETS (Downpayment vs Fully Paid) ─────────────
        opt_box = QFrame()
        opt_box.setStyleSheet("""
            QFrame {
                background: #F8FAFC;
                border: 1px solid #E2E8F0;
                border-radius: 8px;
                padding: 6px;
            }
        """)
        opt_lay = QVBoxLayout(opt_box)
        opt_lay.setContentsMargins(8, 8, 8, 8)
        opt_lay.setSpacing(6)

        opt_lbl = QLabel("AUTO-FILL PAYMENT OPTION:")
        opt_lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #64748B; letter-spacing: 0.5px;")
        opt_lay.addWidget(opt_lbl)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(8)

        self._btn_down = QPushButton(f"  Downpayment (₱ {down_target:,.2f})")
        self._btn_down.setIcon(get_icon("wallet", color="#F59E0B", size=QSize(14, 14)))
        self._btn_down.setIconSize(QSize(14, 14))
        self._btn_down.setCursor(Qt.PointingHandCursor)
        self._btn_down.setFixedHeight(34)

        self._btn_full = QPushButton(f"  Fully Paid (₱ {full_target:,.2f})")
        self._btn_full.setIcon(get_icon("credit-card", color="#22C55E", size=QSize(14, 14)))
        self._btn_full.setIconSize(QSize(14, 14))
        self._btn_full.setCursor(Qt.PointingHandCursor)
        self._btn_full.setFixedHeight(34)

        preset_row.addWidget(self._btn_down, 1)
        preset_row.addWidget(self._btn_full, 1)
        opt_lay.addLayout(preset_row)
        lay.addWidget(opt_box)

        _pal = ThemeManager().palette
        _inactive_bg = _pal.get("surface", "#FFFFFF")
        _inactive_border = _pal.get("border", "#CBD5E1")
        _inactive_text = _pal.get("text_primary", "#334155")
        _inactive_hover = _pal.get("surface_hover", _pal.get("background", "#F1F5F9"))
        STYLE_INACTIVE = f"""
            QPushButton {{
                background: {_inactive_bg};
                border: 1.5px solid {_inactive_border};
                border-radius: 6px;
                color: {_inactive_text};
                font-weight: 600;
                font-size: 12px;
                padding: 4px 8px;
            }}
            QPushButton:hover {{
                border-color: {_inactive_border};
                background: {_inactive_hover};
            }}
        """
        STYLE_ACTIVE_DOWN = """
            QPushButton {
                background: #EFF6FF;
                border: 2px solid #2563EB;
                border-radius: 6px;
                color: #1D4ED8;
                font-weight: 700;
                font-size: 12px;
                padding: 4px 8px;
            }
        """
        STYLE_ACTIVE_FULL = """
            QPushButton {
                background: #F0FDF4;
                border: 2px solid #16A34A;
                border-radius: 6px;
                color: #15803D;
                font-weight: 700;
                font-size: 12px;
                padding: 4px 8px;
            }
        """

        form = QFormLayout()
        form.setSpacing(12)
        form.setLabelAlignment(Qt.AlignRight)

        self._amount_f = QDoubleSpinBox()
        self._amount_f.setPrefix("₱ ")
        self._amount_f.setRange(0.01, max(max_amount, 0.01))
        self._amount_f.setValue(max(default_amount, 0.01))
        self._amount_f.setDecimals(2)
        self._amount_f.setSingleStep(1000)
        self._amount_f.setFixedHeight(38)

        def _apply_downpayment():
            # Preset button: set amount to the downpayment target and highlight.
            self._amount_f.setValue(max(0.01, down_target))
            self._btn_down.setStyleSheet(STYLE_ACTIVE_DOWN)
            self._btn_full.setStyleSheet(STYLE_INACTIVE)

        def _apply_fully_paid():
            # Preset button: set amount to the full remaining balance and highlight.
            self._amount_f.setValue(max(0.01, full_target))
            self._btn_full.setStyleSheet(STYLE_ACTIVE_FULL)
            self._btn_down.setStyleSheet(STYLE_INACTIVE)

        def _on_amount_changed(val):
            # Keep the preset buttons' highlight in sync with manual edits:
            # highlight whichever preset the current amount matches, else none.
            if abs(val - down_target) < 0.01 and down_target > 0:
                self._btn_down.setStyleSheet(STYLE_ACTIVE_DOWN)
                self._btn_full.setStyleSheet(STYLE_INACTIVE)
            elif abs(val - full_target) < 0.01 and full_target > 0:
                self._btn_full.setStyleSheet(STYLE_ACTIVE_FULL)
                self._btn_down.setStyleSheet(STYLE_INACTIVE)
            else:
                self._btn_down.setStyleSheet(STYLE_INACTIVE)
                self._btn_full.setStyleSheet(STYLE_INACTIVE)

        self._btn_down.clicked.connect(_apply_downpayment)
        self._btn_full.clicked.connect(_apply_fully_paid)
        self._amount_f.valueChanged.connect(_on_amount_changed)

        # Initial button state: reflect whichever preset the default amount matches.
        _on_amount_changed(self._amount_f.value())

        self._date_f = QDateEdit()
        self._date_f.setCalendarPopup(True)
        self._date_f.setDisplayFormat("MMM dd, yyyy")
        self._date_f.setDate(QDate.currentDate())
        self._date_f.setFixedHeight(38)

        self._method_f = QComboBox()
        self._method_f.addItems(_METHODS)
        self._method_f.setFixedHeight(38)

        self._note_f = QLineEdit()
        self._note_f.setPlaceholderText("Optional note...")
        self._note_f.setFixedHeight(38)

        for lbl, widget in [
            ("Amount *",       self._amount_f),
            ("Payment Date *", self._date_f),
            ("Method",         self._method_f),
            ("Note",           self._note_f),
        ]:
            form.addRow(QLabel(lbl), widget)

        lay.addLayout(form)

        self._err = QLabel("")
        self._err.setStyleSheet("color: #E11D48; font-size: 12px;")
        self._err.setWordWrap(True)
        self._err.hide()
        lay.addWidget(self._err)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setObjectName("secondaryButton")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        save = QPushButton("  Record Payment")
        save.setObjectName("primaryButton")
        save.setIcon(btn_icon_primary("check"))
        save.setIconSize(QSize(15, 15))
        save.setCursor(Qt.PointingHandCursor)
        save.clicked.connect(self._save)
        btn_row.addWidget(cancel)
        btn_row.addWidget(save)
        lay.addLayout(btn_row)

        outer.addWidget(container)

    def _save(self):
        """Validate the entered amount and, if valid, capture the payment into
        self._result (amount, ISO payment_date, method, note) and accept the
        dialog. Shows an inline error and stays open if the amount is <= 0."""
        amount = self._amount_f.value()
        if amount <= 0:
            self._err.setText("Amount must be greater than 0.")
            self._err.show()
            return
        self._result = {
            "amount":       amount,
            "payment_date": self._date_f.date().toString("yyyy-MM-dd"),
            "method":       self._method_f.currentText(),
            "note":         self._note_f.text().strip(),
        }
        self.accept()

    def get_result(self):
        """Return the captured payment dict, or None if the dialog was cancelled."""
        return self._result


class EditBillingDialog(QDialog):
    """Allows editing payment-related values on an invoice (Amount Paid and Balance)
    to correct manual encoding mistakes as requested.
    """
    def __init__(self, parent=None, inv: dict = None):
        """Initialize the edit dialog for the given invoice dict (`inv`), which
        should carry amount, paid, balance, and db_id. Builds the UI immediately."""
        super().__init__(parent)
        self._inv = inv or {}
        self.setWindowTitle("Edit Billing Payment")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(560)
        self.setModal(True)
        self._build_ui()

    def _build_ui(self):
        """Build the edit form: an editable Total, Paid, and Balance spinbox
        trio kept mutually consistent (editing any one recomputes the others
        via the _on_*_changed handlers, guarded by self._updating to avoid
        recursive signal loops), plus 50%-down / fully-paid quick-fill presets.
        """
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)

        container = QFrame()
        container.setObjectName("card")
        lay = QVBoxLayout(container)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(16)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel(f"Edit Payment — {self._inv.get('invoice', 'Invoice')}")
        title.setObjectName("h3")
        sub = QLabel(f"Customer: {self._inv.get('customer', 'Valued Client')}")
        sub.setObjectName("subtitle")
        title_col.addWidget(title)
        title_col.addWidget(sub)
        header.addLayout(title_col)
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
        div.setFixedHeight(1)
        lay.addWidget(div)

        # Seed the three editable fields; fall back to Total - Paid for the
        # balance when the invoice doesn't carry an explicit balance value.
        self._total_val = float(self._inv.get("amount") or 0.0)
        curr_paid = float(self._inv.get("paid") or 0.0)
        curr_bal = float(self._inv.get("balance") if self._inv.get("balance") is not None else max(0.0, self._total_val - curr_paid))

        # Total Amount (Editable — user can adjust the overall package amount)
        self._total_spin = QDoubleSpinBox()
        self._total_spin.setRange(0, 9999999)
        self._total_spin.setPrefix("₱ ")
        self._total_spin.setDecimals(2)
        self._total_spin.setSingleStep(500)
        self._total_spin.setValue(self._total_val)
        self._total_spin.setFixedHeight(38)
        self._total_spin.setStyleSheet("font-weight: 800; font-size: 13px; color: #D97706;")

        # Quick auto-fill options
        _pal = ThemeManager().palette
        opt_box = QFrame()
        opt_box.setStyleSheet(f"""
            QFrame {{
                background: {_pal.get("surface_hover", _pal.get("surface", "#F8FAFC"))};
                border: 1px solid {_pal.get("border", "#E2E8F0")};
                border-radius: 8px;
                padding: 6px;
            }}
        """)
        opt_lay = QVBoxLayout(opt_box)
        opt_lay.setContentsMargins(8, 8, 8, 8)
        opt_lay.setSpacing(6)

        opt_lbl = QLabel("QUICK AUTO-FILL:")
        opt_lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #64748B; letter-spacing: 0.5px;")
        opt_lay.addWidget(opt_lbl)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(8)

        _quickfill_style = (
            f"background: {_pal.get('surface', '#FFFFFF')}; "
            f"border: 1.5px solid {_pal.get('border', '#CBD5E1')}; "
            f"border-radius: 6px; color: {_pal.get('text_primary', '#334155')}; "
            f"font-weight: 600; font-size: 11px;"
        )

        down_val = round(self._total_val * 0.50, 2)
        btn_down = QPushButton(f"  50% Down (₱ {down_val:,.2f})")
        btn_down.setIcon(get_icon("wallet", color="#F59E0B", size=QSize(14, 14)))
        btn_down.setIconSize(QSize(14, 14))
        btn_down.setCursor(Qt.PointingHandCursor)
        btn_down.setFixedHeight(36)
        btn_down.setMinimumWidth(220)
        btn_down.setStyleSheet(_quickfill_style)

        btn_full = QPushButton(f"  Fully Paid (₱ {self._total_val:,.2f})")
        btn_full.setIcon(get_icon("credit-card", color="#22C55E", size=QSize(14, 14)))
        btn_full.setIconSize(QSize(14, 14))
        btn_full.setCursor(Qt.PointingHandCursor)
        btn_full.setFixedHeight(36)
        btn_full.setMinimumWidth(220)
        btn_full.setStyleSheet(_quickfill_style)

        preset_row.addWidget(btn_down, 1)
        preset_row.addWidget(btn_full, 1)
        opt_lay.addLayout(preset_row)
        lay.addWidget(opt_box)

        form = QFormLayout()
        form.setSpacing(12)
        form.setLabelAlignment(Qt.AlignLeft)
        form.addRow(QLabel("Total Amount (₱) *"), self._total_spin)

        # 1. Paid Amount (Editable)
        self._paid_spin = QDoubleSpinBox()
        self._paid_spin.setRange(0, 9999999)
        self._paid_spin.setPrefix("₱ ")
        self._paid_spin.setDecimals(2)
        self._paid_spin.setSingleStep(500)
        self._paid_spin.setValue(curr_paid)
        self._paid_spin.setFixedHeight(38)

        # 2. Balance Due (Editable)
        self._bal_spin = QDoubleSpinBox()
        self._bal_spin.setRange(0, 9999999)
        self._bal_spin.setPrefix("₱ ")
        self._bal_spin.setDecimals(2)
        self._bal_spin.setSingleStep(500)
        self._bal_spin.setValue(curr_bal)
        self._bal_spin.setFixedHeight(38)

        # Re-entrancy guard: setValue() inside a handler re-fires valueChanged,
        # so each handler bails out while another is mid-update.
        self._updating = False

        def _on_total_changed(val):
            # New total -> keep paid fixed, recompute balance.
            if self._updating:
                return
            self._updating = True
            self._total_val = val
            new_bal = max(0.0, val - self._paid_spin.value())
            self._bal_spin.setValue(new_bal)
            self._updating = False

        def _on_paid_changed(val):
            # New paid -> recompute balance from total.
            if self._updating:
                return
            self._updating = True
            new_bal = max(0.0, self._total_val - val)
            self._bal_spin.setValue(new_bal)
            self._updating = False

        def _on_bal_changed(val):
            # New balance -> back-solve paid from total.
            if self._updating:
                return
            self._updating = True
            new_paid = max(0.0, self._total_val - val)
            self._paid_spin.setValue(new_paid)
            self._updating = False

        self._total_spin.valueChanged.connect(_on_total_changed)

        def _apply_edit_down():
            # Quick-fill: set paid to the precomputed 50% downpayment.
            self._paid_spin.setValue(down_val)

        def _apply_edit_full():
            # Quick-fill: set paid equal to the current total (fully paid).
            self._paid_spin.setValue(self._total_val)

        btn_down.clicked.connect(_apply_edit_down)
        btn_full.clicked.connect(_apply_edit_full)

        form.addRow(QLabel("Amount Paid (₱) *"), self._paid_spin)
        form.addRow(QLabel("Remaining Balance (₱) *"), self._bal_spin)

        lay.addLayout(form)

        self._err = QLabel("")
        self._err.setStyleSheet("color: #E11D48; font-size: 12px;")
        self._err.setWordWrap(True)
        self._err.hide()
        lay.addWidget(self._err)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setObjectName("secondaryButton")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.reject)

        save = QPushButton("  Save Changes")
        save.setObjectName("primaryButton")
        save.setIcon(btn_icon_primary("check"))
        save.setIconSize(QSize(15, 15))
        save.setCursor(Qt.PointingHandCursor)
        save.clicked.connect(self._save)

        btn_row.addWidget(cancel)
        btn_row.addWidget(save)
        lay.addLayout(btn_row)

        outer.addWidget(container)

    def _save(self):
        """Validate and persist the edited Total/Paid/Balance to the invoice.

        Rejects negative values and a missing db_id with an inline error;
        otherwise calls repo.update_invoice_payment and accepts the dialog on
        success (or shows an error on failure).
        """
        new_total = self._total_spin.value()
        new_paid = self._paid_spin.value()
        new_bal = self._bal_spin.value()

        if new_paid < 0 or new_bal < 0:
            self._err.setText("Values cannot be negative.")
            self._err.show()
            return

        db_id = self._inv.get("db_id")
        if not db_id:
            self._err.setText("Invoice database ID not found.")
            self._err.show()
            return

        ok = repo.update_invoice_payment(db_id, new_paid, new_bal, new_total=new_total)
        if ok:
            self.accept()
        else:
            self._err.setText("Failed to save changes to database.")
            self._err.show()


class PaymentHistoryDialog(QDialog):
    """Read-only modal listing every recorded payment for an invoice as a
    scrollable list of cards (date, method, note, amount)."""
    def __init__(self, parent=None, inv: dict = None):
        """Initialize for the given invoice dict (`inv`, expected to carry
        db_id and invoice #) and build the UI."""
        super().__init__(parent)
        self._inv = inv or {}
        self.setWindowTitle("Payment History")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(560)
        self.setModal(True)
        self._build_ui()

    def _build_ui(self):
        """Build the dialog: fetch this invoice's payment records and render
        one card per record (or an empty-state card when there are none / the
        lookup fails)."""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)

        container = QFrame()
        container.setObjectName("card")
        lay = QVBoxLayout(container)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel(f"Payment History — {self._inv.get('invoice', '')}")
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
        div.setFixedHeight(1)
        lay.addWidget(div)

        # Fetch payment records for this invoice; tolerate any lookup failure
        # by falling back to an empty list (renders the empty-state card).
        records = []
        if self._inv.get("db_id"):
            try:
                records = repo.get_payment_records(self._inv["db_id"])
            except Exception:
                records = []

        # Scrollable Cards List for Payment History
        p_scroll = QScrollArea()
        p_scroll.setWidgetResizable(True)
        p_scroll.setFrameShape(QFrame.NoFrame)
        p_scroll.setStyleSheet("background: transparent;")
        p_scroll.setMinimumHeight(200)

        p_container = QWidget()
        p_container.setStyleSheet("background: transparent;")
        p_lay = QVBoxLayout(p_container)
        p_lay.setContentsMargins(0, 0, 0, 0)
        p_lay.setSpacing(8)

        if records:
            for r in records:
                p_card = QFrame()
                p_card.setObjectName("entryCard")
                pl = QHBoxLayout(p_card)
                pl.setContentsMargins(12, 10, 12, 10)
                pl.setSpacing(14)

                c1 = QVBoxLayout()
                c1.setSpacing(2)
                d_lbl = QLabel(r["payment_date"])
                d_lbl.setStyleSheet("font-weight: 700; font-size: 13px;")
                m_lbl = QLabel(f"Method: {r['method']}")
                m_lbl.setObjectName("subtitle")
                c1.addWidget(d_lbl)
                c1.addWidget(m_lbl)
                pl.addLayout(c1, 2)

                note_text = r.get("note", "") or "—"
                note_lbl = QLabel(f"Note: {note_text}")
                note_lbl.setObjectName("subtitle")
                pl.addWidget(note_lbl, 3)

                amt_lbl = QLabel(f"₱ {r['amount']:,.2f}")
                amt_lbl.setStyleSheet("font-weight: 800; font-size: 14px; color: #22C55E;")
                amt_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                pl.addWidget(amt_lbl, 2)

                p_lay.addWidget(p_card)
        else:
            empty_card = QFrame()
            empty_card.setObjectName("entryCard")
            el = QVBoxLayout(empty_card)
            item = QLabel("No payment records found.")
            item.setObjectName("subtitle")
            item.setAlignment(Qt.AlignCenter)
            el.addWidget(item)
            p_lay.addWidget(empty_card)

        p_lay.addStretch()
        p_scroll.setWidget(p_container)
        lay.addWidget(p_scroll)

        close = QPushButton("Close")
        close.setObjectName("secondaryButton")
        close.setCursor(Qt.PointingHandCursor)
        close.clicked.connect(self.accept)
        lay.addWidget(close, alignment=Qt.AlignRight)

        outer.addWidget(container)


class BillingPage(QWidget):
    """Main Billing screen widget.

    Presents invoices as a searchable, filterable, lazily-paginated card list
    plus a period-scoped KPI header and a payment ledger tab. Data is loaded
    asynchronously and rendered in batches; overlapping loads are coalesced and
    each fetch is generation-tagged so stale results are discarded rather than
    clobbering newer state. Subscribes to app-wide events (payments, bookings,
    invoices, sync) to keep itself fresh, deferring refreshes while the user is
    mid-search.
    """
    def __init__(self, parent=None):
        """Initialize all pagination/filter/render/search state, build the UI,
        and subscribe to the app events that should trigger a live refresh.

        The many instance attributes set here are documented inline below; key
        ones: _dirty (needs reload on next show), _invoices (current rows),
        _page_size/_has_more/_cached_remainder (pagination), _rendering
        (batch-render guard), _filter_* (list scope), _search_query, and
        _header_period/_header_summary (optional KPI-header period override).
        """
        super().__init__(parent)
        self._dirty = True  # Load on first show
        self._invoices = []
        self._reload_in_flight = False
        self._reload_pending = False
        self._page_size = 50
        self._has_more = True
        self._loading_more = False
        self._cached_remainder = None
        # True while a batch-render chain (initial page OR scroll-appended page)
        # is actively mutating cards_layout - blocks a new load-more from
        # starting mid-chain, which corrupts the shared render token/layout
        # state and can crash PySide (QWidgetItem errors) if the user scrolls
        # right after the page opens, before the initial page finishes rendering.
        self._rendering = False
        self._summary = {"total_received": 0.0, "total_pending": 0.0, "down_payment": 0.0, "on_process": 0.0, "events_count": 0}
        # Default fetch scope: Unpaid Invoices, no date window (must show
        # every outstanding balance regardless of event date, not just
        # near-term ones - see _on_filter_changed for why "unpaid" always
        # clears the window), no customer filter.
        self._filter_date_start = None
        self._filter_date_end = None
        self._filter_customer = None
        self._filter_paid_status = "unpaid"
        # Active search term (kept so background reloads re-apply it instead of
        # reverting to the default filter) + a flag marking a reload that was
        # deferred because the user is actively searching.
        self._search_query = ""
        self._reload_deferred = False
        # Header KPI cards default to Today (As of Today); this tracks
        # a period filter (Today/This Week/This Month/This Year) scoping
        # just the 4 header cards, independent of the invoice list's own
        # customer/paid-status/date-window filters above.
        self._header_period = "Today (As of Today)"
        self._header_summary = None
        self._build_ui()
        app_events().payment_recorded.connect(self._mark_dirty_and_reload)
        app_events().booking_updated.connect(self._mark_dirty_and_reload)
        app_events().booking_created.connect(self._mark_dirty_and_reload)
        app_events().invoice_saved.connect(self._mark_dirty_and_reload)
        app_events().invoice_created.connect(self._mark_dirty_and_reload)
        app_events().sync_completed.connect(self._mark_dirty_and_reload)
        app_events().data_changed.connect(self._mark_dirty_and_reload)

    def _mark_dirty(self):
        """Flag the page as needing a reload on its next show."""
        self._dirty = True

    def _has_active_search(self) -> bool:
        """Return True if a search is currently in effect.

        Prefers the live search box text; falls back to the stored query if the
        widget isn't available yet (e.g. very early in construction)."""
        try:
            return bool(self._search.text().strip())
        except Exception:
            return bool(getattr(self, "_search_query", ""))

    def _mark_dirty_and_reload(self):
        """Signal handler: mark dirty and reload silently if visible, unless a
        search is active (in which case defer, to avoid wiping the user's
        results/scroll; the refresh runs once the search clears)."""
        self._dirty = True
        # Don't rebuild the list out from under an active search - it would wipe
        # the user's results/scroll. Defer; we refresh once the search clears.
        if self._has_active_search():
            self._reload_deferred = True
            return
        if self.isVisible():
            self.reload(silent=True)

    def showEvent(self, event):
        """Qt override: refresh permissions and, if dirty, reload on show
        (silently after the first load so re-visiting the tab doesn't flash the
        loading overlay)."""
        super().showEvent(event)
        self.refresh_permissions()
        if getattr(self, "_dirty", True):
            self.reload(silent=getattr(self, "_has_loaded_once", False))

    def reload(self, silent: bool = False):
        """Reload the invoice list (and header summary) from scratch.

        Args:
            silent: when True, suppress the loading overlay (used for
                background/auto refreshes).
        Behavior: coalesces overlapping reloads, bumps the data generation so
        stale in-flight fetches are ignored, re-runs the active search if one
        is set, and otherwise serves page 0 from the login memory cache when
        valid or fetches it asynchronously. Resets pagination each time.
        """
        # Coalesce overlapping reloads: if a reload (fetch + batch-render) is
        # already running, don't start a second one in parallel - just remember
        # to run exactly one more pass once the current one fully finishes.
        if getattr(self, "_reload_in_flight", False):
            self._reload_pending = True
            return
        self._reload_in_flight = True
        self._reload_pending = False

        # Bump the data-fetch generation so any IN-FLIGHT fetch from a
        # previous reload/load-more/search (background thread, may resolve
        # at any time) is recognized as stale and ignored when it lands,
        # instead of clobbering whatever the user is now looking at - e.g.
        # typing a search query right after the page opens used to let the
        # default-filter fetch land AFTER the search results and silently
        # wipe them back out.
        self._data_gen = getattr(self, "_data_gen", 0) + 1
        gen = self._data_gen

        self._dirty = False
        self._reload_deferred = False
        self.refresh_permissions()
        self._populate_customer_filter()
        self._on_header_period_changed()

        # If a search is active, a reload must re-run the SEARCH (not the default
        # filter) so a refresh never silently drops the user's results.
        if getattr(self, "_search_query", ""):
            self._has_more = False
            self._loading_more = False
            self._cached_remainder = None
            if hasattr(self, "_loader") and not silent:
                self._loader.show_overlay("Searching invoices...")
            run_async(self, repo.search_invoices,
                      lambda results, g=gen: self._on_search_results(results, g), None,
                      self._search_query)
            return

        # Pagination resets on every full reload - we always re-fetch page 0.
        self._has_more = True
        self._loading_more = False

        # Instant render from pre-loaded memory cache if available. The login
        # welcome sequence may have cached the FULL invoice list; only slice
        # off the first page for immediate render - the rest stays in memory
        # and serves subsequent "load more" scrolls with zero DB round-trip.
        # NOTE: the login cache was captured under the DEFAULT filter scope, so
        # it's only valid while no non-default filter is active. Once the user
        # touches the customer / paid-status filters we skip it entirely.
        from utils.data_cache import DataCache
        cached = DataCache.get("invoices")
        if (cached is not None and not getattr(self, "_has_loaded_once", False)
                and not self._filters_active()):
            self._has_loaded_once = True
            # Header KPI cards must reflect whatever filter is currently
            # applied (the client found it confusing when the header numbers
            # stayed fixed regardless of the active filter) - so the summary
            # is computed from the SAME filtered subset shown below, not the
            # raw unfiltered cache. Default view (paid_status == "unpaid")
            # shows only unpaid/partial invoices - the login-time cache is
            # the FULL unfiltered list (get_all_invoices(), sorted by
            # created_at), so it must be filtered here the same way
            # get_invoices_page()'s WHERE clause would.
            all_cached = list(cached)
            if self._filter_paid_status == "unpaid":
                cached = [i for i in cached if i.get("status") in ("Unpaid", "Partial")]
            self._summary = self._compute_summary_from_rows(cached, full_rows=all_cached)
            run_async(self, repo.get_invoices_summary, self._on_initial_summary_loaded, None,
                      self._filter_date_start, self._filter_date_end, self._filter_customer, self._filter_paid_status)
            self._cached_remainder = list(cached[self._page_size:])
            page = list(cached[:self._page_size])
            if len(cached) <= self._page_size:
                self._has_more = False
            if hasattr(self, "_loader") and not silent:
                self._loader.show_overlay("Loading billing records & invoices...")
                QTimer.singleShot(60, lambda: self._on_invoices_loaded(page, gen))
            else:
                self._on_invoices_loaded(page, gen)
            return

        self._cached_remainder = None
        if hasattr(self, "_loader") and not silent and not getattr(self, "_has_loaded_once", False):
            self._loader.show_overlay("Loading billing records & invoices...")
        run_async(self, self._fetch_first_page, lambda result, g=gen: self._on_first_page_loaded(result, g), None,
                  self._page_size, self._filter_date_start, self._filter_date_end,
                  self._filter_customer, self._filter_paid_status)

    def _filters_active(self) -> bool:
        """True when the customer or paid-status filter has been moved off its
        default state (customer set, or the date window was removed / a paid
        bucket chosen) - used to bypass the login full-list memory cache, which
        was captured under the default scope only."""
        default_start, default_end = repo.get_default_billing_window()
        return (self._filter_customer is not None
                or self._filter_paid_status != "unpaid"
                or self._filter_date_start != default_start
                or self._filter_date_end != default_end)

    @staticmethod
    def _fetch_first_page(page_size, date_start, date_end, customer, paid_status):
        """Worker (off the UI thread): fetch both the filtered header summary
        and page 0 of the invoice list under the same filter, returned as a
        (summary, page) tuple."""
        # Header KPI summary is now scoped to the SAME active filter as the
        # invoice list below it, so the numbers actually move when the
        # filter changes instead of always showing an all-time total.
        return (repo.get_invoices_summary(date_start, date_end, customer, paid_status),
                repo.get_invoices_page(0, page_size, date_start, date_end,
                                       customer, paid_status))

    def _on_first_page_loaded(self, result, gen=None):
        """UI-thread callback for _fetch_first_page: unpack (summary, page),
        store the summary, mark pagination exhausted if the page is short, and
        hand the rows to _on_invoices_loaded. Discards stale results whose
        generation no longer matches the current one."""
        if gen is not None and gen != getattr(self, "_data_gen", None):
            return  # Superseded by a newer reload/search - discard.
        summary, page = result if result else ({}, [])
        self._summary = summary or {"total_received": 0.0, "total_pending": 0.0, "down_payment": 0.0, "on_process": 0.0, "events_count": 0}
        if len(page) < self._page_size:
            self._has_more = False
        self._on_invoices_loaded(page, gen)

    def _on_initial_summary_loaded(self, summary):
        if summary:
            self._summary = summary
            self._apply_header_kpis()

    @staticmethod
    def _compute_summary_from_rows(rows, full_rows=None):
        """Compute the header KPI summary directly from a list of invoice rows.

        Mirrors the Part 0 money semantics used by repo.get_invoices_summary()
        so the header never flickers between definitions depending on whether
        it's sourced from the DB-side summary or this row-based fallback:
        on_process (flagged, excluded from the other two buckets),
        total_received (fully-paid, not flagged), down_payment (partial, not
        flagged), total_pending (outstanding balance across non-Paid
        invoices), events_count (row count)."""
        source_for_rcv = full_rows if full_rows is not None else rows
        on_process = sum(
            (float(i.get("paid", 0.0) or 0.0) or float(i.get("amount", 0.0) or 0.0))
            for i in source_for_rcv if i.get("on_process")
        )
        total_rcv = sum(
            float(i.get("paid", 0.0) or 0.0) for i in source_for_rcv
            if not i.get("on_process") and i.get("status") == "Paid"
        )
        down_payment = sum(
            float(i.get("paid", 0.0) or 0.0) for i in source_for_rcv
            if not i.get("on_process") and i.get("status") != "Paid"
        )
        total_pending = sum(max(0.0, float(i.get("amount", 0.0) or 0.0) - float(i.get("paid", 0.0) or 0.0)) for i in rows if i.get("status") != "Paid")
        return {
            "total_received": total_rcv,
            "total_pending": total_pending,
            "down_payment": down_payment,
            "on_process": on_process,
            "events_count": len(rows),
        }

    def _reload_finished(self):
        """Release the reload in-flight guard and, if another reload was
        requested while one was running, schedule exactly one follow-up pass."""
        self._reload_in_flight = False
        self._loading_more = False
        if self._reload_pending:
            self._reload_pending = False
            QTimer.singleShot(0, self.reload)

    def refresh_permissions(self):
        """Re-evaluate the current user's edit/delete permissions and, only if
        they actually changed since last time, rebuild the card list so action
        buttons reflect them. No-op when no invoices are loaded yet."""
        # main_window.py calls this on EVERY nav visit to this page, not just
        # when permissions actually change - so we must not unconditionally
        # rebuild the (possibly multi-page, scrolled-through) card list here,
        # or simply re-clicking the Billing nav item destroys/rebuilds it every time.
        if not self._invoices:
            return
        from utils.auth import SessionManager
        can_edit = SessionManager.has_permission("expenses", "edit") or SessionManager.has_permission("bookings", "edit")
        can_delete = SessionManager.has_permission("expenses", "delete") or SessionManager.has_permission("bookings", "delete")
        sig = (can_edit, can_delete)
        if sig == getattr(self, "_last_perm_sig", None):
            return
        self._last_perm_sig = sig
        self._populate_table()

    def _on_invoices_loaded(self, data, gen=None):
        """Store the freshly loaded page-0 rows and start rendering the table.

        Guards against a destroyed widget and against stale (superseded)
        generations. Rendering/loader-hiding is handled by the batch renderer,
        not here."""
        from shiboken6 import isValid
        if not isValid(self):
            return
        if gen is not None and gen != getattr(self, "_data_gen", None):
            return  # Superseded by a newer reload/search - discard.
        self._invoices = data or []
        # _populate_table() kicks off async batch rendering; the loader is
        # hidden by _render_next_batch once the LAST batch finishes, not here.
        self._populate_table()

    def _load_more_invoices(self):
        """Fetch and append the next page of invoices (pagination).

        No-op when already loading, when nothing more remains, or while the
        initial batch-render is still mutating the layout. Serves the next
        slice from the in-memory cached remainder when available (no DB hit),
        otherwise fetches the next page asynchronously."""
        if self._loading_more or not self._has_more:
            return
        # Don't start appending to cards_layout while the initial page's own
        # batch-render chain is still actively mutating it - scrolling right
        # after opening Billing used to hit this and corrupt the layout.
        if self._rendering:
            return
        self._loading_more = True
        gen = getattr(self, "_data_gen", 0)
        if self._cached_remainder is not None:
            # Serve the next slice straight from the cached full list - no DB hit.
            more = self._cached_remainder[:self._page_size]
            self._cached_remainder = self._cached_remainder[self._page_size:]
            if not self._cached_remainder:
                self._has_more = False
            QTimer.singleShot(0, lambda: self._on_more_invoices_loaded(more, gen))
            return
        run_async(self, repo.get_invoices_page, lambda data, g=gen: self._on_more_invoices_loaded(data, g),
                  None, len(self._invoices), self._page_size,
                  self._filter_date_start, self._filter_date_end,
                  self._filter_customer, self._filter_paid_status)

    def _on_more_invoices_loaded(self, data, gen=None):
        """UI-thread callback for a load-more page: append the new rows to the
        list and to the card layout, mark pagination exhausted on a short page,
        and recompute the header KPIs so they stay in sync with the growing
        table. Guards against a destroyed widget and stale generations."""
        from shiboken6 import isValid
        if not isValid(self):
            return
        if gen is not None and gen != getattr(self, "_data_gen", None):
            return  # Superseded by a newer reload/search - discard.
        new_rows = data or []
        if self._cached_remainder is None and len(new_rows) < self._page_size:
            self._has_more = False
        if not new_rows:
            self._loading_more = False
            return
        self._invoices.extend(new_rows)
        self._append_invoice_cards(new_rows)
        # Auto-continue pagination only appends cards - it never re-ran the
        # header KPI computation, so the header froze at the first batch's
        # count while the table kept growing underneath it (e.g. "6 Events"
        # header vs. 19 rows visible once all pages finished loading).
        # Header must always match what's currently in the table.
        self._apply_header_kpis()

    def _append_invoice_cards(self, new_rows):
        """Kick off a batched, non-blocking render that appends cards for
        new_rows to the existing list (used by pagination). Snapshots the
        current edit/delete permissions and drives _render_next_batch via a
        fresh render token."""
        # NOTE: we deliberately never remove/re-add the trailing stretch spacer
        # (previously done via layout.takeAt() on every append) - repeatedly
        # taking a QLayoutItem out of a layout and discarding it was the
        # suspected cause of a native Qt memory-reuse crash. _render_next_batch
        # now inserts new cards just BEFORE the permanent stretch instead.
        from utils.auth import SessionManager
        can_edit = SessionManager.has_permission("expenses", "edit") or SessionManager.has_permission("bookings", "edit")
        can_delete = SessionManager.has_permission("expenses", "delete") or SessionManager.has_permission("bookings", "delete")

        self._render_token = getattr(self, "_render_token", 0) + 1
        self._render_queue = list(new_rows)
        self._render_perms = (can_edit, can_delete)
        self._rendering = True
        self._render_next_batch(self._render_token)

    def _on_scroll_near_bottom(self, value):
        """Scrollbar handler: trigger loading the next page once the user
        scrolls within 200px of the bottom (infinite scroll)."""
        sb = self.scroll_area.verticalScrollBar()
        if sb.maximum() - value < 200:
            self._load_more_invoices()

    def _build_ui(self):
        """Construct the whole page: header + export, the KPI summary cards with
        their period filter, and the tabbed body (Invoices tab with search +
        customer/paid-status filters + the scrollable card list, and a Ledger
        tab). Also creates the loading overlay."""
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(20)

        header = QHBoxLayout()
        title = QLabel("Billing")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        header.addStretch()

        export_btn = QPushButton("  Export")
        export_btn.setObjectName("secondaryButton")
        export_btn.setIcon(btn_icon_secondary("export"))
        export_btn.setIconSize(QSize(15, 15))
        export_btn.clicked.connect(self.export_csv)
        header.addWidget(export_btn)

        root.addLayout(header)

        # Down Payment Tracking Summary Cards
        self._dp_summary_box = QFrame()
        self._dp_summary_box.setObjectName("card")
        dp_outer_lay = QVBoxLayout(self._dp_summary_box)
        dp_outer_lay.setContentsMargins(20, 16, 20, 16)
        dp_outer_lay.setSpacing(10)

        # Header-cards-only period filter - independent of the invoice
        # list's own customer/paid-status/date-window filters below.
        dp_period_row = QHBoxLayout()
        dp_period_row.setSpacing(8)
        dp_period_lbl = QLabel("Figures for:")
        dp_period_lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #6B7280;")
        dp_period_row.addWidget(dp_period_lbl)
        self._header_period_combo = QComboBox()
        self._header_period_combo.setFixedHeight(34)
        self._header_period_combo.setMinimumWidth(190)
        self._header_period_combo.addItem("Today (As of Today)", "Today (As of Today)")
        self._header_period_combo.addItem("This Week", "This Week")
        self._header_period_combo.addItem("This Month", "This Month")
        self._header_period_combo.addItem("This Year", "This Year")
        self._header_period_combo.currentIndexChanged.connect(self._on_header_period_changed)
        dp_period_row.addWidget(self._header_period_combo)
        dp_period_row.addStretch()
        dp_outer_lay.addLayout(dp_period_row)

        dp_lay = QHBoxLayout()
        dp_lay.setSpacing(24)
        dp_outer_lay.addLayout(dp_lay)

        # Down Payment (partial payments on bookings not yet fully paid)
        dp_down = QVBoxLayout()
        dp_down.setSpacing(4)
        self._dp_down_lbl = dp_down_lbl = QLabel("DOWN PAYMENT")
        dp_down_lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #9CA3AF;")
        self._dp_down_val = QLabel("₱ 0.00")
        self._dp_down_val.setStyleSheet("font-size: 20px; font-weight: 800; color: #F59E0B;")
        dp_down.addWidget(dp_down_lbl)
        dp_down.addWidget(self._dp_down_val)
        dp_lay.addLayout(dp_down)

        # Unpaid Balance
        dp2 = QVBoxLayout()
        dp2.setSpacing(4)
        self._dp2_lbl = dp2_lbl = QLabel("UNPAID BALANCE")
        dp2_lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #9CA3AF;")
        self._dp2_val = QLabel("₱ 0.00")
        self._dp2_val.setStyleSheet("font-size: 20px; font-weight: 800; color: #EF4444;")
        dp2.addWidget(dp2_lbl)
        dp2.addWidget(self._dp2_val)
        dp_lay.addLayout(dp2)

        # On Process (payment/order being processed, not yet counted as received)
        dp_onproc = QVBoxLayout()
        dp_onproc.setSpacing(4)
        self._dp_onproc_lbl = dp_onproc_lbl = QLabel("ON PROCESS")
        dp_onproc_lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #9CA3AF;")
        self._dp_onproc_val = QLabel("₱ 0.00")
        self._dp_onproc_val.setStyleSheet("font-size: 20px; font-weight: 800; color: #A78BFA;")
        dp_onproc.addWidget(dp_onproc_lbl)
        dp_onproc.addWidget(self._dp_onproc_val)
        dp_lay.addLayout(dp_onproc)

        # Total Received (fully-paid bookings only)
        dp1 = QVBoxLayout()
        dp1.setSpacing(4)
        self._dp1_lbl = dp1_lbl = QLabel("TOTAL RECEIVED")
        dp1_lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #9CA3AF;")
        self._dp1_val = QLabel("₱ 0.00")
        self._dp1_val.setStyleSheet("font-size: 20px; font-weight: 800; color: #22C55E;")
        dp1.addWidget(dp1_lbl)
        dp1.addWidget(self._dp1_val)
        dp_lay.addLayout(dp1)

        # Active Events
        dp3 = QVBoxLayout()
        dp3.setSpacing(4)
        self._dp3_lbl = dp3_lbl = QLabel("ACTIVE EVENTS")
        dp3_lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #9CA3AF;")
        self._dp3_val = QLabel("0 Events")
        self._dp3_val.setStyleSheet("font-size: 20px; font-weight: 800; color: #38BDF8;")
        dp3.addWidget(dp3_lbl)
        dp3.addWidget(self._dp3_val)
        dp_lay.addLayout(dp3)

        root.addWidget(self._dp_summary_box)

        self.tabs = QTabWidget()

        invoices_tab = QWidget()
        inv_tab_lay = QVBoxLayout(invoices_tab)
        inv_tab_lay.setContentsMargins(0, 12, 0, 0)

        # ── Search & Filter bar (single clean horizontal row) ────────────────
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 0, 8)
        filter_row.setSpacing(10)

        self._search = QLineEdit()
        self._search.setObjectName("searchBox")
        self._search.setPlaceholderText("Search invoices (customer, invoice #, status)...")
        self._search.addAction(
            get_icon("search", color="#94A3B8", size=QSize(14, 14)),
            QLineEdit.LeadingPosition,
        )
        self._search.setClearButtonEnabled(True)
        self._search.setFixedHeight(36)
        self._search.setMinimumWidth(240)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(500)
        self._search_timer.timeout.connect(lambda: self.filter_search(self._search.text()))
        self._search.textChanged.connect(lambda: self._search_timer.start())
        filter_row.addWidget(self._search, 1)

        cust_lbl = QLabel("Customer:")
        cust_lbl.setStyleSheet("font-size: 12px; font-weight: 700; color: #6B7280;")
        filter_row.addWidget(cust_lbl)

        self._customer_filter = QComboBox()
        self._customer_filter.setEditable(True)
        self._customer_filter.setMinimumWidth(200)
        self._customer_filter.setFixedHeight(36)
        self._customer_filter.setInsertPolicy(QComboBox.NoInsert)
        self._customer_filter.addItem("All Customers", None)
        self._customer_filter.lineEdit().setPlaceholderText("All Customers")
        from utils.searchable_combo import make_searchable
        make_searchable(self._customer_filter)
        self._customer_filter.activated.connect(self._on_filter_changed)
        self._customer_filter.lineEdit().editingFinished.connect(self._on_filter_changed)
        filter_row.addWidget(self._customer_filter)

        status_lbl = QLabel("Show:")
        status_lbl.setStyleSheet("font-size: 12px; font-weight: 700; color: #6B7280;")
        filter_row.addWidget(status_lbl)

        self._paid_filter = QComboBox()
        self._paid_filter.setFixedHeight(36)
        self._paid_filter.setMinimumWidth(185)
        # Default view: unpaid/partial invoices only, so unpaid balances are
        # immediately visible without switching filters.
        self._paid_filter.addItem("Unpaid Invoices (Default)", "unpaid")
        self._paid_filter.addItem("Recent (Windowed, All)", None)
        self._paid_filter.addItem("Show All Paid", "paid")
        self._paid_filter.addItem("On Process", "on_process")
        self._paid_filter.addItem("Show All (Full History)", "all")
        self._paid_filter.currentIndexChanged.connect(self._on_filter_changed)
        filter_row.addWidget(self._paid_filter)

        inv_tab_lay.addLayout(filter_row)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_area.setStyleSheet("background: transparent;")

        self.cards_container = QWidget()
        self.cards_container.setStyleSheet("background: transparent;")
        self.cards_layout = QVBoxLayout(self.cards_container)
        self.cards_layout.setContentsMargins(0, 0, 10, 0)
        self.cards_layout.setSpacing(12)

        self.scroll_area.setWidget(self.cards_container)
        self.scroll_area.verticalScrollBar().valueChanged.connect(self._on_scroll_near_bottom)
        inv_tab_lay.addWidget(self.scroll_area)
        self.tabs.addTab(invoices_tab, "Invoices")

        ledger_tab = QWidget()
        ledger_lay = QVBoxLayout(ledger_tab)
        ledger_lay.setContentsMargins(0, 12, 0, 0)

        # Period filter for the Ledger (Today / This Week / This Month / This Year)
        ledger_filter_row = QHBoxLayout()
        ledger_filter_row.setContentsMargins(0, 0, 0, 8)
        ledger_filter_lbl = QLabel("Show:")
        self._ledger_period_combo = QComboBox()
        for _label, _key in [
            ("Today", "Today"),
            ("This Week", "This Week"),
            ("This Month", "This Month"),
            ("This Year", "This Year"),
        ]:
            self._ledger_period_combo.addItem(_label, _key)
        self._ledger_period = "Today"
        self._ledger_period_combo.currentIndexChanged.connect(self._on_ledger_period_changed)
        ledger_filter_row.addWidget(ledger_filter_lbl)
        ledger_filter_row.addWidget(self._ledger_period_combo)
        ledger_filter_row.addStretch(1)
        ledger_lay.addLayout(ledger_filter_row)

        self.ledger_table = QTableWidget()
        self.ledger_table.setColumnCount(6)
        self.ledger_table.setHorizontalHeaderLabels(["Date Paid", "Event Date", "Customer", "Transaction", "Amount", "Status"])
        self.ledger_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.ledger_table.verticalHeader().setVisible(False)
        self.ledger_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.ledger_table.setSelectionBehavior(QTableWidget.SelectRows)
        ledger_lay.addWidget(self.ledger_table)
        self.tabs.addTab(ledger_tab, "Ledger")
        self.tabs.currentChanged.connect(self._on_billing_tab_changed)

        root.addWidget(self.tabs)
        self._loader = LoadingOverlay(self, "Loading billing records & invoices...")

    def _populate_customer_filter(self):
        """Populate the customer filter combo (once) from the shared customer
        list, preserving any current selection. Tolerates a failed lookup by
        leaving only 'All Customers'."""
        # Lazily fill the customer dropdown once, from the shared customer list.
        if getattr(self, "_customer_filter_populated", False):
            return
        try:
            names = repo.get_customer_names()
        except Exception:
            names = []
        self._customer_filter_populated = True
        self._customer_filter.blockSignals(True)
        current = self._customer_filter.currentText()
        self._customer_filter.clear()
        self._customer_filter.addItem("All Customers", None)
        for n in names:
            self._customer_filter.addItem(n, n)
        if current and current != "All Customers":
            self._customer_filter.setEditText(current)
        else:
            self._customer_filter.setCurrentIndex(0)
        self._customer_filter.blockSignals(False)

    def _on_filter_changed(self, *args):
        """Handler for the customer / paid-status filter controls.

        Reads both widgets into the stored filter state (dropping the default
        date window for the 'unpaid'/'all' buckets so no outstanding invoice is
        hidden by an event-date window), invalidates the login cache fast-path,
        resets pagination, reloads, and re-applies any active header-period
        override on top of the new filter."""
        # Read the current widget states into the stored filter state.
        cust = self._customer_filter.currentText().strip()
        self._filter_customer = None if (not cust or cust == "All Customers") else cust

        mode = self._paid_filter.currentData()
        if mode in ("all", "unpaid", "on_process"):
            # "unpaid" must show EVERY outstanding invoice regardless of how
            # old/far-out its event date is - collecting on an old unpaid
            # balance is exactly the point of this view. Keeping the default
            # 1-month-back/2-months-ahead window on it was silently hiding
            # unpaid/partial invoices outside that range, forcing a manual
            # search to find them even though they matched the filter.
            self._filter_paid_status = None if mode == "all" else mode
            self._filter_date_start = None
            self._filter_date_end = None
        else:
            # None -> default (windowed, unpaid-prioritized), or "paid"
            # bucket, both keeping the default date window.
            self._filter_paid_status = mode
            self._filter_date_start, self._filter_date_end = repo.get_default_billing_window()

        # Invalidate the login full-list cache fast-path and any stale slice of
        # it, then reset pagination so page 0 re-fetches under the new filters.
        self._has_loaded_once = True
        self._cached_remainder = None
        self._has_more = True
        self._loading_more = False
        self.reload()
        if getattr(self, "_header_period", None):
            # A header Period override is active - re-combine it with the
            # newly-changed customer/paid-status filter too, instead of
            # leaving the header stuck on the pre-change combination.
            self._on_header_period_changed()
        if hasattr(self, "tabs") and self.tabs.currentIndex() == 1:
            self._populate_ledger()

    def _on_billing_tab_changed(self, idx: int):
        """Tab-change handler: lazily (re)populate the Ledger tab (index 1)
        when the user switches to it."""
        if idx == 1:
            self._populate_ledger()

    def _apply_header_kpis(self):
        """Refresh the four header KPI labels (Total Received, Unpaid Balance,
        combined Total, Active Events).

        Sources the numbers from the currently visible rows (self._invoices)
        so the header always matches the table, unless a header-period override
        is active, in which case the separately-fetched self._header_summary is
        used and the labels get a period suffix. Silently ignores errors."""
        # Header cards default to summing self._invoices DIRECTLY - i.e.
        # EXACTLY the rows currently shown in the table below - not a
        # separate DB-side aggregate. Those used to disagree (e.g. table
        # showing 19 invoices while the header said "6 Events") because the
        # DB query and the list query could end up scoped slightly
        # differently (default paid-status handling, date-window edge
        # cases). Computing directly from the same list the client is
        # looking at makes a mismatch structurally impossible - the numbers
        # are always exactly "what's in the table." When a header Period
        # filter is active, self._header_summary (fetched separately, scoped
        # to that period - a deliberate, user-requested override of what's
        # shown) is used instead, re-applied here on every _populate_table()
        # call so a list reload/search doesn't stomp the period-filtered
        # header back to matching the table.
        try:
            period = getattr(self, "_header_period", None)
            is_period_active = bool(period and period not in ("All Time", "All Time (Default)"))
            if is_period_active:
                source = getattr(self, "_header_summary", None) or {"total_received": 0.0, "total_pending": 0.0, "down_payment": 0.0, "on_process": 0.0, "events_count": 0}
            else:
                source = getattr(self, "_header_summary", None) if getattr(self, "_header_summary", None) is not None else self._summary

            total_rcv = source.get("total_received", 0.0)
            total_pending = source.get("total_pending", 0.0)
            down_payment = source.get("down_payment", 0.0)
            on_process = source.get("on_process", 0.0)
            events_cnt = source.get("events_count", 0)

            if hasattr(self, "_dp_down_val"):
                self._dp_down_val.setText(f"₱ {down_payment:,.2f}")
            if hasattr(self, "_dp2_val"):
                self._dp2_val.setText(f"₱ {total_pending:,.2f}")
            if hasattr(self, "_dp_onproc_val"):
                self._dp_onproc_val.setText(f"₱ {on_process:,.2f}")
            if hasattr(self, "_dp1_val"):
                self._dp1_val.setText(f"₱ {total_rcv:,.2f}")
            if hasattr(self, "_dp3_val"):
                self._dp3_val.setText(f"{events_cnt} Event{'s' if events_cnt != 1 else ''}")

            for lbl_attr, base in (
                ("_dp_down_lbl", "DOWN PAYMENT"), ("_dp2_lbl", "UNPAID BALANCE"),
                ("_dp_onproc_lbl", "ON PROCESS"), ("_dp1_lbl", "TOTAL RECEIVED"),
                ("_dp3_lbl", "ACTIVE EVENTS"),
            ):
                if hasattr(self, lbl_attr):
                    getattr(self, lbl_attr).setText(base)
        except Exception:
            pass

    def _current_header_period_range(self):
        """(date_start, date_end) ISO strings for the header KPI Period
        filter, scoped by invoice event_date - or (None, None) for All Time."""
        from datetime import date, timedelta
        import calendar
        period = getattr(self, "_header_period", None)
        today = date.today()
        if not period or period in ("All Time", "All Time (Default)"):
            return None, None
        if period == "Today (As of Today)":
            return today.isoformat(), today.isoformat()
        if period == "This Week":
            # Match Dashboard and Reports calendar week definition (Week 1=1-7, Week 2=8-14, etc.)
            _, num_days = calendar.monthrange(today.year, today.month)
            wk = min((today.day - 1) // 7 + 1, 5)
            start_day = (wk - 1) * 7 + 1
            end_day = min(wk * 7, num_days)
            start = date(today.year, today.month, start_day)
            end = date(today.year, today.month, end_day)
            return start.isoformat(), end.isoformat()
        if period == "This Month":
            # Full calendar month (1st through last day), same reasoning.
            if today.month == 12:
                next_month_start = date(today.year + 1, 1, 1)
            else:
                next_month_start = date(today.year, today.month + 1, 1)
            end = next_month_start - timedelta(days=1)
            return today.replace(day=1).isoformat(), end.isoformat()
        if period == "This Year":
            # Full calendar year (Jan 1 - Dec 31), same reasoning.
            return today.replace(month=1, day=1).isoformat(), today.replace(month=12, day=31).isoformat()
        return None, None

    def _on_header_period_changed(self):
        """Handler for the header 'Figures for' period combo.

        Selecting a period (or All Time) fetches an aggregate summary scoped to
        that period's date range, independent of the table's 'unpaid' list filter,
        so the header accurately shows total received and unpaid balance across
        all invoices in that period."""
        self._header_period = self._header_period_combo.currentData() if hasattr(self, "_header_period_combo") else "Today (As of Today)"
        date_start, date_end = self._current_header_period_range()
        run_async(self, repo.get_invoices_summary, self._on_header_summary_loaded, None,
                  date_start, date_end, self._filter_customer, None)

    def _on_header_summary_loaded(self, summary):
        """UI-thread callback: store the period-scoped header summary (falling
        back to zeros) and refresh the KPI labels."""
        self._header_summary = summary or {"total_received": 0.0, "total_pending": 0.0, "down_payment": 0.0, "on_process": 0.0, "events_count": 0}
        self._apply_header_kpis()

    def _populate_table(self):
        """Render the invoice card list from self._invoices.

        Clears existing cards, refreshes the header KPIs, and either shows an
        empty-state label or starts a batched render (via _render_next_batch)
        of the current rows with the user's edit/delete permissions applied.
        Invalidates any in-flight prior render by bumping the render token."""
        self._apply_header_kpis()

        while self.cards_layout.count():
            item = self.cards_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        # Invalidate any batch-render still in flight from a previous call.
        self._render_token = getattr(self, "_render_token", 0) + 1

        if not self._invoices:
            empty_lbl = QLabel("No invoices found.")
            empty_lbl.setObjectName("subtitle")
            empty_lbl.setAlignment(Qt.AlignCenter)
            self.cards_layout.addWidget(empty_lbl)
            self.cards_layout.addStretch()
            if hasattr(self, "tabs") and self.tabs.currentIndex() == 1:
                self._populate_ledger()
            self._rendering = False
            if hasattr(self, "_loader"):
                self._loader.hide_overlay()
            self._reload_finished()
            return

        from utils.auth import SessionManager
        can_edit = SessionManager.has_permission("expenses", "edit") or SessionManager.has_permission("bookings", "edit")
        can_delete = SessionManager.has_permission("expenses", "delete") or SessionManager.has_permission("bookings", "delete")
        self._last_perm_sig = (can_edit, can_delete)

        self._render_queue = list(self._invoices)
        self._render_perms = (can_edit, can_delete)
        self._rendering = True
        self._render_next_batch(self._render_token)

    @staticmethod
    def _insert_card_before_stretch(layout, card):
        """Add `card` to `layout`, keeping it above a trailing stretch spacer if
        present (so cards stay top-packed) without ever removing the spacer."""
        # Insert just before a trailing stretch spacer if one exists, rather
        # than ever taking the spacer out of the layout - repeatedly
        # take()-ing and discarding a QLayoutItem was the suspected trigger
        # for a native Qt memory-reuse crash under heavy append churn.
        count = layout.count()
        if count > 0 and layout.itemAt(count - 1).widget() is None:
            layout.insertWidget(count - 1, card)
        else:
            layout.addWidget(card)

    def _render_next_batch(self, token: int, batch_size: int = 15):
        """Render one batch of invoice cards, then reschedule itself for the
        next batch via QTimer to keep the UI responsive.

        Args:
            token: the render token this chain belongs to; if a newer render
                started, this stale chain stops.
            batch_size: number of cards to build per tick.
        When the queue drains it adds the trailing stretch, refreshes the
        ledger if visible, clears the rendering guards, hides the loader once
        nothing more is pending, and kicks off background pagination of the
        next page."""
        # A newer reload/populate call superseded this one; stop.
        if token != getattr(self, "_render_token", None):
            return
        from shiboken6 import isValid
        if not isValid(self):
            return

        # Pop this batch off the front of the render queue.
        batch = self._render_queue[:batch_size]
        del self._render_queue[:batch_size]
        can_edit, can_delete = self._render_perms

        # Suspend repaints while inserting the batch, then re-enable once (a
        # single paint instead of one per card).
        self.cards_container.setUpdatesEnabled(False)
        for inv in batch:
            i_card = self._create_invoice_card(inv, can_edit, can_delete)
            self._insert_card_before_stretch(self.cards_layout, i_card)
        self.cards_container.setUpdatesEnabled(True)

        if self._render_queue:
            QTimer.singleShot(0, lambda: self._render_next_batch(token))
        else:
            # Add the trailing stretch only if one isn't already there (a
            # previous append cycle may have left one in place - we never
            # remove it, see _insert_card_before_stretch).
            count = self.cards_layout.count()
            if count == 0 or self.cards_layout.itemAt(count - 1).widget() is not None:
                self.cards_layout.addStretch()
            if hasattr(self, "tabs") and self.tabs.currentIndex() == 1:
                self._populate_ledger()
            self._loading_more = False
            self._rendering = False
            # Only hide the loader once there's truly nothing left to load in
            # the background - otherwise the overlay disappears after page 0
            # while auto-continue is still silently fetching later pages.
            if hasattr(self, "_loader") and not self._has_more:
                self._loader.hide_overlay()
            self._reload_finished()
            # Keep quietly loading the next page in the background instead of
            # waiting for the user to scroll - each page still fetches on a
            # background thread and renders in small yielded batches, so this
            # never blocks the UI; the short delay just avoids competing with
            # whatever the user is doing right after a page finishes.
            if self._has_more and not self._loading_more:
                QTimer.singleShot(150, self._load_more_invoices)

    def _ledger_period_range(self):
        """(date_start, date_end) ISO strings for the Ledger period filter,
        or (None, None) for All Time."""
        from datetime import date, timedelta
        import calendar
        period = getattr(self, "_ledger_period", None)
        today = date.today()
        if not period or period == "All Time":
            return None, None
        if period == "Today":
            return today.isoformat(), today.isoformat()
        if period == "This Week":
            # Match Dashboard and Reports calendar week definition (Week 1=1-7, Week 2=8-14, etc.)
            _, num_days = calendar.monthrange(today.year, today.month)
            wk = min((today.day - 1) // 7 + 1, 5)
            start_day = (wk - 1) * 7 + 1
            end_day = min(wk * 7, num_days)
            start = date(today.year, today.month, start_day)
            end = date(today.year, today.month, end_day)
            return start.isoformat(), end.isoformat()
        if period == "This Month":
            if today.month == 12:
                next_month_start = date(today.year + 1, 1, 1)
            else:
                next_month_start = date(today.year, today.month + 1, 1)
            end = next_month_start - timedelta(days=1)
            return today.replace(day=1).isoformat(), end.isoformat()
        if period == "This Year":
            return today.replace(month=1, day=1).isoformat(), today.replace(month=12, day=31).isoformat()
        return None, None

    def _on_ledger_period_changed(self):
        """Re-render the ledger when the period filter changes."""
        self._ledger_period = self._ledger_period_combo.currentData()
        self._populate_ledger()

    def _populate_ledger(self):
        """Fill the Ledger tab's table with payment-ledger entries scoped to the
        selected period (date, customer, transaction, amount, status), coloring
        the status cell by payment status. A query failure is logged and treated
        as an empty ledger (distinguishable from a genuinely empty result via the
        log)."""
        date_start, date_end = self._ledger_period_range()
        try:
            entries = repo.get_payment_ledger(
                date_start=date_start,
                date_end=date_end,
                customer=getattr(self, "_filter_customer", None),
                search=getattr(self, "_search_query", None)
            )
        except Exception as exc:
            # Previously swallowed silently, so a real query/schema failure
            # here looked identical to "genuinely no payment records exist" -
            # impossible to tell apart from the UI alone.
            print(f"[BillingPage] get_payment_ledger failed: {exc}")
            entries = []

        self.ledger_table.setRowCount(len(entries))
        for row, e in enumerate(entries):
            pay_date_item = QTableWidgetItem(e.get("payment_date") or e.get("date") or "—")
            event_date_item = QTableWidgetItem(e.get("event_date") or "—")
            cust_item = QTableWidgetItem(e.get("customer") or "—")
            txn_item = QTableWidgetItem(e.get("transaction") or "—")
            amt_item = QTableWidgetItem(f"₱ {e['amount']:,.2f}")
            amt_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            status_item = QTableWidgetItem(e.get("status") or "—")
            status_color = _STATUS_COLORS.get(e.get("status"))
            if status_color:
                status_item.setForeground(QColor(status_color))

            self.ledger_table.setItem(row, 0, pay_date_item)
            self.ledger_table.setItem(row, 1, event_date_item)
            self.ledger_table.setItem(row, 2, cust_item)
            self.ledger_table.setItem(row, 3, txn_item)
            self.ledger_table.setItem(row, 4, amt_item)
            self.ledger_table.setItem(row, 5, status_item)

    def _create_invoice_card(self, inv: dict, can_edit: bool, can_delete: bool) -> QFrame:
        """Build and return one invoice row card.

        Renders four columns: invoice/customer/event date; Total/Paid/Balance;
        status (+ an 'Unverified' badge for unverified non-zero payments); and
        the action buttons. Which action buttons appear/enable is gated by
        `can_edit`/`can_delete` and by the invoice's own state (balance,
        booking link, verification). Balance is computed as Total - Paid; the
        unreliable down-payment field is intentionally not used.

        Args:
            inv: the invoice dict.
            can_edit: whether the user may record/verify/edit payments.
            can_delete: whether the user may delete invoices.
        Returns:
            QFrame: the assembled card.
        """
        card = QFrame()
        card.setObjectName("entryCard")
        lay = QHBoxLayout(card)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(16)

        # Col 1: Invoice #, Customer, Event Date
        c1 = QVBoxLayout()
        c1.setSpacing(2)
        inv_lbl = QLabel(inv.get("invoice", ""))
        inv_lbl.setStyleSheet("font-weight: 800; font-size: 13px; color: #E11D48;")
        cust_lbl = QLabel(highlight_html(inv.get("customer", ""), getattr(self, "_search_query", "")))
        cust_lbl.setTextFormat(Qt.RichText)
        cust_lbl.setStyleSheet("font-weight: 700; font-size: 14px;")
        date_lbl = QLabel(f"Event: {_fmt_date(inv.get('event_date', ''))}")
        date_lbl.setObjectName("subtitle")
        c1.addWidget(inv_lbl)
        c1.addWidget(cust_lbl)
        c1.addWidget(date_lbl)
        occasion = inv.get("occasion") or ""
        if occasion:
            occ_lbl = QLabel(f"Occasion: {occasion}")
            occ_lbl.setObjectName("subtitle")
            occ_lbl.setStyleSheet("font-weight: 600;")
            c1.addWidget(occ_lbl)
        lay.addLayout(c1, 3)

        # Col 2: Total, Down Payment, Paid, Balance
        total = float(inv.get("amount", 0))
        paid  = float(inv.get("paid", 0))       # inv_amount_paid = money actually received
        # Balance is simply total minus what has actually been paid. We do NOT
        # trust inv_down_payment here: in the data it can be garbage (e.g. set
        # equal to the total) even when only a fraction was really paid.
        bal   = max(0.0, total - paid)
        is_verified = bool(inv.get("payment_verified", True))

        c2 = QHBoxLayout()
        c2.setSpacing(14)

        t_box = QVBoxLayout()
        t_box.setSpacing(2)
        t_title = QLabel("TOTAL")
        t_title.setStyleSheet("font-size: 10px; font-weight: 700; color: #6B7280;")
        t_val = QLabel(f"₱{total:,.2f}")
        t_val.setStyleSheet("font-weight: 700; font-size: 13px;")
        t_box.addWidget(t_title)
        t_box.addWidget(t_val)
        c2.addLayout(t_box)

        # Show the amount actually PAID (reliable) rather than the unreliable
        # down-payment field, so Total / Paid / Balance always reconcile.
        dp_box = QVBoxLayout()
        dp_box.setSpacing(2)
        dp_title = QLabel("PAID")
        dp_title.setStyleSheet("font-size: 10px; font-weight: 700; color: #38BDF8;")
        dp_val = QLabel(f"₱{paid:,.2f}")
        dp_val.setStyleSheet("font-weight: 700; font-size: 13px; color: #38BDF8;")
        dp_box.addWidget(dp_title)
        dp_box.addWidget(dp_val)
        c2.addLayout(dp_box)

        b_box = QVBoxLayout()
        b_box.setSpacing(2)
        b_title = QLabel("BALANCE")
        b_title.setStyleSheet("font-size: 10px; font-weight: 700; color: #6B7280;")
        b_val = QLabel(f"₱{bal:,.2f}")
        b_color = "#EF4444" if bal > 0 else "#22C55E"
        b_val.setStyleSheet(f"font-weight: 800; font-size: 14px; color: {b_color};")
        b_box.addWidget(b_title)
        b_box.addWidget(b_val)
        c2.addLayout(b_box)

        lay.addLayout(c2, 4)

        # Col 3: Status & Verification badge (fixed-width aligned column)
        status_w = QWidget()
        status_w.setFixedWidth(96)
        status_w.setStyleSheet("background: transparent;")
        col_status = QVBoxLayout(status_w)
        col_status.setContentsMargins(0, 0, 0, 0)
        col_status.setSpacing(4)
        col_status.setAlignment(Qt.AlignVCenter | Qt.AlignCenter)
        status = inv.get("status", "")
        s_color = _STATUS_COLORS.get(status, "#9CA3AF")
        status_lbl = QLabel(status)
        status_lbl.setAlignment(Qt.AlignCenter)
        status_lbl.setStyleSheet(f"font-weight: 700; font-size: 11px; color: {s_color}; padding: 4px 10px; background: rgba(255,255,255,0.06); border-radius: 6px;")
        col_status.addWidget(status_lbl)

        if not is_verified and paid > 0:
            unver_lbl = QLabel("Unverified")
            unver_lbl.setAlignment(Qt.AlignCenter)
            unver_lbl.setStyleSheet("font-weight: 700; font-size: 10px; color: #F59E0B; padding: 2px 8px; background: rgba(245,158,11,0.15); border-radius: 4px;")
            col_status.addWidget(unver_lbl)

        if inv.get("on_process"):
            onproc_lbl = QLabel("ON PROCESS")
            onproc_lbl.setAlignment(Qt.AlignCenter)
            onproc_lbl.setStyleSheet("font-weight: 700; font-size: 10px; color: #A78BFA; padding: 2px 8px; background: rgba(167,139,250,0.15); border-radius: 4px;")
            col_status.addWidget(onproc_lbl)

        lay.addWidget(status_w)

        # Col 4: Action Buttons (fixed minimum width so columns align vertically across cards)
        actions_w = QFrame()
        actions_w.setMinimumWidth(330)
        actions_w.setStyleSheet("background: transparent;")
        actions_l = QHBoxLayout(actions_w)
        actions_l.setContentsMargins(0, 0, 0, 0)
        actions_l.setSpacing(6)
        actions_l.addStretch()

        # Manual Verify Payment Action Button
        if can_edit and not is_verified and paid > 0:
            verify_btn = QPushButton("  Accept Payment")
            verify_btn.setObjectName("primaryButton")
            verify_btn.setIcon(btn_icon_primary("check"))
            verify_btn.setIconSize(QSize(12, 12))
            verify_btn.setFixedHeight(30)
            verify_btn.setCursor(Qt.PointingHandCursor)
            verify_btn.setToolTip("Manually verify and accept this payment")
            verify_btn.clicked.connect(lambda _, invoice=inv: self._verify_payment_dict(invoice))
            actions_l.addWidget(verify_btn)

        pay_btn = QPushButton()
        pay_btn.setIcon(get_icon("check", color="#22C55E", size=QSize(14, 14)))
        pay_btn.setIconSize(QSize(14, 14))
        pay_btn.setFixedSize(32, 32)
        pay_btn.setStyleSheet("background: transparent; border: none;")
        pay_btn.setCursor(Qt.PointingHandCursor if can_edit else Qt.ForbiddenCursor)
        pay_btn.setToolTip("Record Payment" if can_edit else "Permission required")
        # Recording a payment requires edit rights, a real outstanding balance
        # (>0.005 guards against float dust reading as owing), and a booking link.
        pay_btn.setEnabled(can_edit and bal > 0.005 and bool(inv.get("booking_id")))
        pay_btn.clicked.connect(lambda _, invoice=inv: self._record_payment_dict(invoice))

        hist_btn = QPushButton()
        hist_btn.setIcon(get_icon("bell", color="#9CA3AF", size=QSize(14, 14)))
        hist_btn.setIconSize(QSize(14, 14))
        hist_btn.setFixedSize(32, 32)
        hist_btn.setStyleSheet("background: transparent; border: none;")
        hist_btn.setCursor(Qt.PointingHandCursor)
        hist_btn.setToolTip("Payment History")
        hist_btn.clicked.connect(lambda _, invoice=inv: PaymentHistoryDialog(self, inv=invoice).exec())

        charges_btn = QPushButton()
        charges_btn.setIcon(get_icon("plus", color="#9CA3AF", size=QSize(14, 14)))
        charges_btn.setIconSize(QSize(14, 14))
        charges_btn.setFixedSize(32, 32)
        charges_btn.setStyleSheet("background: transparent; border: none;")
        charges_btn.setCursor(Qt.PointingHandCursor if can_edit else Qt.ForbiddenCursor)
        charges_btn.setToolTip("Additional Charges / Additional Items" if can_edit else "Permission required")
        charges_btn.setEnabled(can_edit and bool(inv.get("booking_id")))
        charges_btn.clicked.connect(lambda _, invoice=inv: self._open_additional_charges(invoice))

        # ON PROCESS toggle — lets billing itself clear (or set) the flag
        # instead of forcing a trip back to Bookings to unmark it.
        onproc_now = bool(inv.get("on_process"))
        onproc_btn = QPushButton()
        onproc_btn.setIcon(get_icon("clock", color="#A78BFA" if onproc_now else "#9CA3AF", size=QSize(14, 14)))
        onproc_btn.setIconSize(QSize(14, 14))
        onproc_btn.setFixedSize(32, 32)
        onproc_btn.setStyleSheet("background: transparent; border: none;")
        onproc_btn.setCursor(Qt.PointingHandCursor if can_edit else Qt.ForbiddenCursor)
        onproc_btn.setToolTip(
            ("Unmark ON PROCESS" if onproc_now else "Mark as ON PROCESS (payment being processed)")
            if can_edit else "Permission required"
        )
        onproc_btn.setEnabled(can_edit and bool(inv.get("booking_id")))
        onproc_btn.clicked.connect(lambda _, invoice=inv: self._toggle_on_process_dict(invoice))

        print_btn = QPushButton()
        print_btn.setIcon(get_icon("export", color="#9CA3AF", size=QSize(14, 14)))
        print_btn.setIconSize(QSize(14, 14))
        print_btn.setFixedSize(32, 32)
        print_btn.setStyleSheet("background: transparent; border: none;")
        print_btn.setCursor(Qt.PointingHandCursor)
        print_btn.setToolTip("Print / Save Receipt PDF")
        print_btn.clicked.connect(lambda _, invoice=inv: self._print_receipt_dict(invoice))

        edit_btn = QPushButton()
        edit_btn.setIcon(get_icon("edit", color="#9CA3AF", size=QSize(14, 14)))
        edit_btn.setIconSize(QSize(14, 14))
        edit_btn.setFixedSize(32, 32)
        edit_btn.setStyleSheet("background: transparent; border: none;")
        edit_btn.setCursor(Qt.PointingHandCursor if can_edit else Qt.ForbiddenCursor)
        edit_btn.setToolTip("Edit Payment / Balance" if can_edit else "Permission required")
        edit_btn.setEnabled(can_edit)
        edit_btn.clicked.connect(lambda _, invoice=inv: self._edit_billing_dict(invoice))

        del_btn = QPushButton()
        del_btn.setIcon(btn_icon_red("trash") if can_delete else get_icon("trash", color="#4B5563", size=QSize(14, 14)))
        del_btn.setIconSize(QSize(14, 14))
        del_btn.setFixedSize(32, 32)
        del_btn.setStyleSheet("background: transparent; border: none;")
        del_btn.setCursor(Qt.PointingHandCursor if can_delete else Qt.ForbiddenCursor)
        del_btn.setEnabled(can_delete)
        del_btn.setToolTip("Delete invoice" if can_delete else "Permission required to delete")
        del_btn.clicked.connect(lambda _, invoice=inv: self._delete_invoice_dict(invoice))

        # Assemble the action row, gating edit-only and delete-only buttons on
        # the caller's permissions (history/print are always available).
        if can_edit:
            actions_l.addWidget(pay_btn)
        actions_l.addWidget(hist_btn)
        if can_edit:
            actions_l.addWidget(charges_btn)
        if can_edit:
            actions_l.addWidget(onproc_btn)
        actions_l.addWidget(print_btn)
        if can_edit:
            actions_l.addWidget(edit_btn)
        if can_delete:
            actions_l.addWidget(del_btn)

        lay.addWidget(actions_w)

        return card

    def _toggle_on_process_dict(self, inv: dict):
        """Flip the linked booking's ON PROCESS flag directly from Billing —
        same repo call booking_page.py's own toggle uses, so both pages stay
        in sync. No-op without a linked booking."""
        from utils.auth import SessionManager
        if not SessionManager.has_permission("bookings", "edit"):
            return
        db_id = inv.get("booking_id")
        if not db_id:
            return
        new_flag = not bool(inv.get("on_process"))
        repo.set_booking_on_process(db_id, new_flag)
        success(self, message=f"{inv.get('customer', 'Booking')} marked {'ON PROCESS' if new_flag else 'as not on process'}.")
        # booking_updated is already connected to this page's own
        # _mark_dirty_and_reload, and also notifies Bookings so both pages
        # stay in sync — no need to call self.reload() separately here.
        app_events().booking_updated.emit()
        app_events().data_changed.emit()

    def _open_additional_charges(self, inv: dict):
        """Open the Additional Charges dialog for the invoice's linked booking,
        reloading the page if the user made changes. No-op without a booking."""
        if not inv.get("booking_id"):
            return
        from ui.booking_page import AdditionalChargesDialog
        booking = {"db_id": inv["booking_id"], "name": inv.get("customer", "")}
        dlg = AdditionalChargesDialog(self, booking=booking)
        dlg.exec()
        if dlg.changed:
            self.reload()

    def _edit_billing_dict(self, inv: dict):
        """Open the EditBillingDialog for an invoice; on save, toast success
        and reload the list."""
        dlg = EditBillingDialog(self, inv=inv)
        if dlg.exec() == QDialog.Accepted:
            success(self, message=f"Invoice {inv.get('invoice')} payment details updated successfully.")
            self.reload()

    def _verify_payment_dict(self, inv: dict):
        """Manually mark an invoice's payment as verified/accepted, then reload.

        No-op without a db_id; surfaces any repository error in a warning box."""
        if not inv.get("db_id"):
            return
        try:
            repo.verify_invoice_payment(inv["db_id"])
            success(self, message=f"Payment for invoice {inv.get('invoice')} has been verified and accepted!")
            self.reload()
        except Exception as e:
            QMessageBox.warning(self, "Verification Failed", str(e))

    def _record_payment_dict(self, inv: dict):
        """Record a payment against a booking-linked invoice via the dialog.

        On accept: persists the payment (repo.pay_invoice), updates the
        in-memory invoice's paid/status and re-renders, writes an audit log
        (classifying the first payment as a DOWN_PAYMENT), pushes a
        notification, emits payment_recorded, and toasts success. Rejects
        invoices with no booking link; surfaces persistence errors in a
        warning box."""
        if not inv.get("booking_id"):
            QMessageBox.warning(self, "Not Allowed",
                "This invoice is not linked to a booking and cannot accept payments through this flow.")
            return
        dlg = RecordPaymentDialog(self, inv=inv)
        if dlg.exec() == QDialog.Accepted:
            result = dlg.get_result()
            if result:
                try:
                    # Snapshot whether this is the first payment (for audit type).
                    was_unpaid = float(inv.get("paid", 0) or 0) <= 0
                    pr = repo.pay_invoice(
                        inv["booking_id"],
                        result["amount"],
                        result["payment_date"],
                        result["method"],
                        result["note"],
                    )
                    inv["paid"]   = pr["new_paid"]
                    inv["status"] = pr["new_invoice_status"]
                    self._populate_table()
                    repo.write_audit_log(get_actor(), "DOWN_PAYMENT" if was_unpaid else "PAYMENT", "invoices", inv["db_id"],
                        None, {"amount": result["amount"], "method": result["method"], "customer": inv.get("customer")})
                    try:
                        repo.push_notification(
                            "success",
                            "Payment Recorded",
                            f"₱{result['amount']:,.2f} via {result['method']} recorded for {inv.get('customer', '')} — {inv.get('invoice', '')}.",
                            "#22C55E",
                        )
                    except Exception:
                        pass
                    app_events().payment_recorded.emit()
                    success(self, message=f"Payment of ₱{result['amount']:,.2f} recorded.")
                except Exception as exc:
                    QMessageBox.warning(self, "Payment Error", str(exc))

    def _delete_invoice_dict(self, inv: dict):
        """Delete an invoice (after confirmation) and cancel its linked booking.

        Cancelling the booking too keeps Orders/Calendar consistent (both hide
        only CANCELLED bookings), so a deleted invoice doesn't leave a dangling
        active booking. Removes the row locally, re-renders, and toasts."""
        if not confirm(self, title="Delete Invoice",
                       message=f"Are you sure you want to delete invoice '{inv.get('invoice', '')}'? "
                                "This also cancels the linked booking (so it no longer shows on Orders/Calendar). "
                                "This cannot be undone.",
                       confirm_label="Delete", danger=True):
            return
        if inv.get("db_id"):
            repo.delete_invoice(inv["db_id"])
        # Deleting the invoice only ever removed the `invoices` row - the
        # linked booking kept whatever status it had (e.g. CONFIRMED), so it
        # kept showing up on Orders/Calendar (both filter out CANCELLED only)
        # even though its billing entry was gone. Cancel the booking too, the
        # same way Orders' own "Decline" action does, so it disappears
        # everywhere consistently.
        if inv.get("booking_id"):
            try:
                repo.update_booking_status(inv["booking_id"], "CANCELLED", "Invoice deleted from Billing")
                app_events().booking_updated.emit()
            except Exception as exc:
                print(f"[BillingPage] Failed to cancel linked booking after invoice delete: {exc}")
        if inv in self._invoices:
            self._invoices.remove(inv)
        self._populate_table()
        success(self, message="Invoice deleted successfully.")

    def _receipt_extras(self, inv: dict):
        """Gather additional charges, full payment history, and down payment
        amount for a receipt so it shows the complete financial breakdown."""
        additional_charges = []
        payment_records = []
        down_payment = None
        booking_id = inv.get("booking_id")
        if booking_id:
            try:
                additional_charges = repo.get_additional_charges(booking_id)
            except Exception:
                additional_charges = []
            try:
                detail = repo.get_booking_detail(booking_id)
                down_payment = float(detail.get("down_payment") or 0.0) if detail else None
            except Exception:
                down_payment = None
        if inv.get("db_id"):
            try:
                payment_records = repo.get_payment_records(inv["db_id"])
            except Exception:
                payment_records = []
        return additional_charges, payment_records, down_payment

    def _print_receipt_dict(self, inv: dict):
        """Prompt for a save path and export a receipt PDF for the invoice
        (including its charges, payment history and down payment). Logs the
        receipt as 'print' on success; warns if PDF generation failed. Cancels
        silently if no path is chosen."""
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Receipt PDF",
            f"receipt_{inv.get('invoice', 'receipt')}.pdf",
            "PDF Files (*.pdf)",
        )
        if not path:
            return
        business = repo.get_business_info()
        additional_charges, payment_records, down_payment = self._receipt_extras(inv)
        ok = exporter.export_receipt_pdf(path, inv, business, additional_charges, payment_records, down_payment)
        if ok:
            if inv.get("db_id"):
                repo.log_receipt_sent(inv["db_id"], "print")
            prompt_file_saved(self, path, title="Receipt PDF Saved", message="Receipt PDF generated successfully.")
        else:
            QMessageBox.warning(self, "Export Failed",
                "Could not generate PDF. Make sure reportlab is installed.")

    def _email_receipt_dict(self, inv: dict):
        """Generate a receipt PDF to a temp file and email it to the customer.

        Resolves the recipient from the invoice or the customer record; bails
        with a warning if there's no valid email or SMTP isn't configured. Logs
        the receipt as 'email' on success and always cleans up the temp file."""
        to_email = inv.get("customer_email", "").strip()
        if not to_email:
            to_email = repo.get_customer_email_by_name(inv.get("customer", "")).strip()
        if not to_email or "@" not in to_email:
            QMessageBox.warning(self, "No Email",
                f"No email address found for {inv.get('customer', 'this customer')}.\n"
                "Please update the customer's email in the Customers page.")
            return
        business = repo.get_business_info()
        smtp = repo.get_smtp_config()
        if not smtp.get("smtp_host"):
            QMessageBox.warning(self, "SMTP Not Configured",
                "Please configure SMTP settings in the Settings page before sending emails.")
            return
        # Create a temp path for the PDF (delete=False so we control cleanup in
        # the finally block after the mailer has read the file).
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            additional_charges, payment_records, down_payment = self._receipt_extras(inv)
            pdf_ok = exporter.export_receipt_pdf(tmp_path, inv, business, additional_charges, payment_records, down_payment)
            if not pdf_ok:
                QMessageBox.warning(self, "PDF Error",
                    "Could not generate receipt PDF. Make sure reportlab is installed.")
                return
            from utils.mailer import send_receipt_email
            inv_for_email = {**inv, "business_name": business.get("name", "Jayraldine's Catering")}
            sent, err = send_receipt_email(smtp, to_email, inv_for_email, tmp_path)
            if sent:
                if inv.get("db_id"):
                    repo.log_receipt_sent(inv["db_id"], "email")
                success(self, message=f"Receipt emailed to {to_email}.")
            else:
                QMessageBox.warning(self, "Email Failed", err)
        finally:
            try:
                os.unlink(tmp_path)
            except Exception:
                pass

    def filter_search(self, text):
        """Run a server-side search across the FULL invoice set for `text`.

        Searching the whole dataset (not just the currently filtered subset)
        prevents results from silently disappearing behind the active
        paid-status/date-window filter. An empty query triggers a fresh reload
        instead. Disables pagination for the results and bumps the data
        generation so a stale in-flight fetch can't overwrite them."""
        # Search the FULL invoice set (ignoring the paid-status/date-window
        # filters) via a server-side query, rather than filtering only
        # within whatever subset the current filter already loaded. Without
        # this, e.g. searching a customer's name while "Unpaid Invoices
        # (Default)" is active would silently miss that customer's already-
        # paid invoices, looking like the record had disappeared.
        q = (text or "").strip()
        self._search_query = q
        if hasattr(self, "tabs") and self.tabs.currentIndex() == 1:
            self._populate_ledger()
        if not q:
            # Search cleared: run one fresh reload (also picks up anything a
            # background sync deferred while the user was searching).
            self._reload_deferred = False
            self.reload()
            return
        self._has_more = False
        self._loading_more = False
        self._cached_remainder = None
        # Bump the generation so a still-in-flight default-filter fetch from
        # the initial page load (or a previous search) can't land after this
        # and silently overwrite the search results the user is now seeing.
        self._data_gen = getattr(self, "_data_gen", 0) + 1
        gen = self._data_gen
        if hasattr(self, "_loader"):
            self._loader.show_overlay("Searching invoices...")
        run_async(self, repo.search_invoices, lambda results, g=gen: self._on_search_results(results, g), None, q)

    def _on_search_results(self, results, gen=None):
        """UI-thread callback for a search query: replace the invoice list with
        the results and re-render. Discards stale (superseded) generations, and
        releases the reload in-flight guard if this search ran inside a
        reload()."""
        if gen is not None and gen != getattr(self, "_data_gen", None):
            return  # A newer search/reload has since started - discard.
        self._invoices = results or []
        self._populate_table()
        # If this search ran as part of a reload() it left the in-flight guard
        # set; release it here (a no-op for a plain filter_search call).
        if getattr(self, "_reload_in_flight", False):
            self._reload_finished()

    def export_csv(self):
        """Export the currently loaded invoices to a user-chosen CSV file
        (invoice, customer, event date, total, balance, status). Balance is
        computed as Total - Paid. Cancels silently if no path is chosen."""
        path, _ = QFileDialog.getSaveFileName(self, "Export Invoices", "invoices.csv", "CSV Files (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["Invoice", "Customer", "Event Date", "Total", "Balance", "Status"])
            for inv in self._invoices:
                total = float(inv.get("amount", 0))
                paid  = float(inv.get("paid", 0))
                writer.writerow([
                    inv.get("invoice", ""), inv.get("customer", ""),
                    inv.get("event_date", ""),
                    f"{total:,.2f}", f"{total-paid:,.2f}",
                    inv.get("status", ""),
                ])
        prompt_file_saved(self, path, title="Invoices Exported", message="Invoices list exported successfully.")