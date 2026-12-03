"""Reports & Analytics page for the Jayraldine's Catering desktop app.

This module builds the "Reports & Analytics" screen: a scrollable dashboard of
KPI cards, seven QtCharts visualisations (income trend, payment mix, monthly
revenue, top menu items, top locations, customer frequency, occasion mix), a
monthly Sales-Evaluation (target vs actual) table, and two paginated record
lists (recent bookings and expenses) with CSV/Excel/PDF export.

Key design points worth knowing before editing:
  * QtCharts is optional. If ``PySide6.QtCharts`` fails to import we fall back to
    plain placeholder labels; every chart class guards on ``_CHARTS_AVAILABLE``.
  * Chart series/sets are pinned as instance attributes (``self._...``) on
    purpose — Qt does not take Python ownership of them, so a local variable
    would be garbage-collected out from under the C++ chart and blank it.
  * All heavy DB work runs off the GUI thread via ``DataLoader`` (a QThread
    worker); results are dispatched back to GUI-thread render methods.
  * The two record lists use in-memory "DOM pagination": the full period-scoped
    dataset is fetched once, but only a page of card widgets is built at a time,
    with more appended on scroll (see the ``_bk_*`` / ``_exp_*`` state).
"""
import sys
import csv
import os
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                               QHBoxLayout, QFrame, QLabel, QPushButton, QTableWidget,
                               QTableWidgetItem, QHeaderView, QScrollArea,
                               QMessageBox, QToolTip, QFileDialog, QMenu, QSizePolicy,
                               QComboBox, QDateEdit, QCheckBox)
from PySide6.QtCore import Qt, QMargins, QPointF, QSize, QTimer, QDate
from datetime import datetime, date
from PySide6.QtGui import QAction, QFont, QColor, QPainter, QLinearGradient, QPen, QCursor

from utils import exporter as _exporter

from utils.icons import btn_icon_primary, btn_icon_secondary, btn_icon_muted, btn_icon_red
from utils.theme import ThemeManager
from utils.accent import AccentManager
from components.dialogs import prompt_file_saved
import utils.repository as repo
from utils.data_loader import DataLoader

# QtCharts ships as a separate module and isn't guaranteed on every install
# (e.g. minimal PySide6 builds). Probe it once at import time; if unavailable,
# bind every chart symbol to None so the guarded chart classes degrade to a
# "chart unavailable" label instead of raising NameError.
try:
    from PySide6.QtCharts import (QChart, QChartView, QLineSeries, QAreaSeries,
                                  QPieSeries, QBarCategoryAxis, QBarSeries, QBarSet,
                                  QValueAxis, QLegend)
    _CHARTS_AVAILABLE = True
except Exception:
    _CHARTS_AVAILABLE = False
    QChart = QChartView = QLineSeries = QAreaSeries = QPieSeries = QBarCategoryAxis = QBarSeries = QBarSet = QValueAxis = QLegend = None

# Per-category bar colors for the "Breakdown by Category" chart (moved here from
# expenses_page.py so the same palette is used in both places).
_CATEGORY_COLORS = {
    "Food Cost": "#E11D48",
    "Labor":     "#F59E0B",
    "Salary":    "#8B5CF6",
    "Service":   "#3B82F6",
    "Transport": "#10B981",
    "Utilities": "#F97316",
    "Equipment": "#64748B",
    "Other":     "#94A3B8",
}


def _chart_view(chart) -> QWidget:
    """Wrap a QChart in a transparent, antialiased QChartView.

    When charts are unavailable (or no chart was built) return a small blank
    placeholder widget so callers can add it to a layout unconditionally.
    """
    if not _CHARTS_AVAILABLE or chart is None:
        w = QWidget()
        w.setFixedHeight(40)
        return w
    # Transparent background + zero margins let the chart blend into the card.
    chart.setBackgroundBrush(Qt.transparent)
    chart.setMargins(QMargins(0, 0, 0, 0))
    chart.legend().setLabelColor(QColor("#9CA3AF"))
    chart.legend().setAlignment(Qt.AlignBottom)
    v = QChartView(chart)
    v.setRenderHint(QPainter.Antialiasing)
    v.setStyleSheet("background: transparent;")
    return v


def _axis_style(axis, label_color=None):
    """Apply the shared axis look (muted labels, hidden axis line, subtle grid).

    Colors switch between light/dark palettes based on the active theme so the
    same helper works on every chart in this module.
    """
    if label_color is None:
        # Pick a readable-but-muted label color for the current theme.
        label_color = "#64748B" if not ThemeManager().is_dark() else "#9CA3AF"
    axis.setLabelsColor(QColor(label_color))
    axis.setLinePenColor(Qt.transparent)  # hide the hard axis line; keep only grid
    axis.setGridLineColor(QColor("#E2E8F0") if not ThemeManager().is_dark() else QColor("#243244"))


class HoverCard(QFrame):
    """A plain card-styled QFrame (objectName ``card``) used as a panel container.

    Named "HoverCard" because the ``card`` QSS selector carries the hover
    styling shared across the app's panels.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")


def create_status_badge(text):
    """Return a small widget holding a colored booking-status pill.

    Green (``badgeSuccess``) for Completed/Confirmed states, amber
    (``badgeWarning``) for everything else.
    """
    widget = QWidget()
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    lbl = QLabel(f" {text} ")
    if "Completed" in text or "Confirmed" in text:
        lbl.setObjectName("badgeSuccess")
    else:
        lbl.setObjectName("badgeWarning")
    layout.addWidget(lbl)
    return widget


def create_pax_limit_badge(pax, limit_status):
    """Return a widget showing the guest count plus an optional capacity badge.

    ``limit_status`` is "LIMIT REACHED" (red) or "NEAR LIMIT" (amber) or empty;
    empty means no badge is appended.
    """
    widget = QWidget()
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    layout.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    lbl_pax = QLabel(str(pax))
    lbl_pax.setStyleSheet("font-weight: 700; font-size: 13px;")
    layout.addWidget(lbl_pax)
    if limit_status:
        badge = QLabel(limit_status)
        if limit_status == "LIMIT REACHED":
            badge.setObjectName("badgeDanger")
        else:
            badge.setObjectName("badgeWarning")
        layout.addWidget(badge)
    return widget


# ─────────────────────────────────────────────
# CHART 1: Income Trend (Area)
# ─────────────────────────────────────────────
class IncomeAreaChart(QVBoxLayout):
    """Year-to-date income shown as a filled area line chart.

    Subclasses QVBoxLayout so the whole widget stack (title + chart view +
    reset button) can be dropped straight into a card's ``setLayout``. All
    series and axes are kept as instance attributes so Qt's C++ side doesn't
    lose them to Python garbage collection.
    """
    def __init__(self):
        super().__init__()

        self._title_lbl = QLabel("Income Trend (Year-to-Date)")
        self._title_lbl.setObjectName("h3")
        self.addWidget(self._title_lbl)

        if not _CHARTS_AVAILABLE:
            no_c = QLabel("Income charts visualizer unavailable on this device.")
            no_c.setObjectName("subtitle")
            self.addWidget(no_c)
            return

        db_data = repo.get_monthly_income()
        if db_data:
            self._months = [r["month"] for r in db_data]
            values = [r["revenue"] / 1000 for r in db_data]  # scale to thousands (k) for axis
        else:
            # No data yet: draw an empty 6-month skeleton so the chart still frames.
            self._months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun"]
            values = [0] * 6

        # Pin all series as instance vars — GC will NOT collect them
        self._upper = QLineSeries()
        pen = QPen(QColor(AccentManager().current))
        pen.setWidth(3)
        self._upper.setPen(pen)
        for i, v in enumerate(values):
            self._upper.append(i, v)

        # Baseline series pinned at y=0 — the area fills between _upper and this.
        self._lower = QLineSeries()
        for i in range(len(values)):
            self._lower.append(i, 0)

        self._area = QAreaSeries(self._upper, self._lower)
        # Vertical gradient: accent-tinted at the top fading to transparent baseline.
        grad = QLinearGradient(0, 0, 0, 300)
        grad.setColorAt(0.0, QColor(225, 29, 72, 80))
        grad.setColorAt(1.0, QColor(225, 29, 72, 0))
        self._area.setBrush(grad)
        self._area.setPen(Qt.NoPen)

        self._chart = QChart()
        self._chart.addSeries(self._area)
        self._chart.addSeries(self._upper)
        self._chart.legend().hide()
        self._chart.setAnimationOptions(QChart.SeriesAnimations)

        self._ax = QBarCategoryAxis()
        self._ax.append(self._months)
        _axis_style(self._ax)
        self._chart.addAxis(self._ax, Qt.AlignBottom)
        self._area.attachAxis(self._ax)
        self._upper.attachAxis(self._ax)

        self._ay = QValueAxis()
        # Headroom of 20% above the peak so the top of the curve isn't clipped.
        self._ay.setRange(0, max(values) * 1.2 if values else 100)
        self._ay.setLabelFormat("%dk")  # values already scaled to thousands
        _axis_style(self._ay)
        self._chart.addAxis(self._ay, Qt.AlignLeft)
        self._area.attachAxis(self._ay)
        self._upper.attachAxis(self._ay)

        self._view = _chart_view(self._chart)
        self._view.setMinimumHeight(260)
        # Drag-rectangle zoom; paired with the "Reset Zoom" button below.
        self._view.setRubberBand(QChartView.RubberBand.RectangleRubberBand)

        self._upper.hovered.connect(
            lambda pt, state: self._on_hover(pt, state, self._months)
        )
        self.addWidget(self._view)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self._reset_btn = QPushButton("Reset Zoom")
        self._reset_btn.setObjectName("secondaryButton")
        self._reset_btn.clicked.connect(self._chart.zoomReset)
        btn_row.addWidget(self._reset_btn)
        self.addLayout(btn_row)

    def _on_hover(self, point, state, months):
        """Show a revenue tooltip for the hovered month; hide it on leave."""
        if state:
            # point.x() is the fractional category index; round to the month slot.
            idx = int(round(point.x()))
            if 0 <= idx < len(months):
                QToolTip.showText(
                    QCursor.pos(),
                    f"<b>{months[idx]}</b><br>Revenue: <b>PHP {point.y():.0f}k</b>"
                )
        else:
            QToolTip.hideText()


# ─────────────────────────────────────────────
# CHART 2: Payment Methods (Donut)
# ─────────────────────────────────────────────
class PaymentDonutChart(QVBoxLayout):
    """Donut (holed pie) chart of revenue split by payment method."""
    def __init__(self):
        super().__init__()

        self._title_lbl = QLabel("Payment Methods")
        self._title_lbl.setObjectName("h3")
        self.addWidget(self._title_lbl)

        if not _CHARTS_AVAILABLE:
            no_c = QLabel("Payment methods chart unavailable.")
            no_c.setObjectName("subtitle")
            self.addWidget(no_c)
            return

        # First slice uses the app accent; the rest cycle through fixed hues.
        _COLORS = [AccentManager().current, "#F59E0B", "#3B82F6", "#22C55E", "#8B5CF6", "#6B7280"]
        db_data = repo.get_payment_methods()
        if db_data:
            data = {r["method"]: (r["total"], _COLORS[i % len(_COLORS)]) for i, r in enumerate(db_data)}
        else:
            # Single grey placeholder slice so the donut still renders.
            data = {"No Data": (1, "#374151")}

        self._series = QPieSeries()
        self._series.setHoleSize(0.55)  # hole makes it a donut rather than a pie
        self._slices = []
        for label, (value, color) in data.items():
            sl = self._series.append(label, value)
            sl.setColor(QColor(color))
            _lbl_c = "#0F172A" if not ThemeManager().is_dark() else "#F9FAFB"
            sl.setLabelColor(QColor(_lbl_c))
            # Bind sl/color per-iteration (default args) so each callback keeps
            # its own slice — a bare closure would capture only the last one.
            sl.hovered.connect(
                lambda state, s=sl, c=color: self._on_hover(s, state, c)
            )
            self._slices.append(sl)

        self._chart = QChart()
        self._chart.addSeries(self._series)
        self._chart.setAnimationOptions(QChart.SeriesAnimations)
        self._chart.legend().setAlignment(Qt.AlignRight)
        _leg_c = "#64748B" if not ThemeManager().is_dark() else "#9CA3AF"
        self._chart.legend().setLabelColor(QColor(_leg_c))

        self._view = _chart_view(self._chart)
        self._view.setMinimumHeight(220)
        self.addWidget(self._view)

    def _on_hover(self, sl, state, color):
        """Pop the hovered slice out and label it; reset on leave."""
        sl.setExploded(state)      # nudge the slice outward while hovered
        sl.setLabelVisible(state)  # reveal its inline label only while hovered
        if state:
            QToolTip.showText(
                QCursor.pos(),
                f"<b>{sl.label()}</b>: {sl.value():.0f}%"
            )
        else:
            QToolTip.hideText()


# ─────────────────────────────────────────────
# CHART 3: Monthly Revenue Breakdown (Bar)
# ─────────────────────────────────────────────
class MonthlyRevenueChart(QVBoxLayout):
    """Grouped bar chart comparing monthly revenue against a fixed sales target."""
    def __init__(self):
        super().__init__()

        self._title_lbl = QLabel("Monthly Revenue Breakdown")
        self._title_lbl.setObjectName("h3")
        self.addWidget(self._title_lbl)

        if not _CHARTS_AVAILABLE:
            no_c = QLabel("Monthly breakdown chart unavailable.")
            no_c.setObjectName("subtitle")
            self.addWidget(no_c)
            return

        db_data = repo.get_monthly_income()
        if db_data:
            months  = [r["month"] for r in db_data]
            revenue = [r["revenue"] for r in db_data]
            target  = [400000] * len(months)  # flat ₱400k/month reference target
        else:
            months  = ["Jan", "Feb", "Mar", "Apr", "May", "Jun"]
            revenue = [0] * 6
            target  = [400000] * 6

        self._months  = months
        self._revenue = revenue
        self._target  = target

        self._bar_rev = QBarSet("Revenue")
        self._bar_rev.setColor(QColor(AccentManager().current))
        _lbl_c = "#0F172A" if not ThemeManager().is_dark() else "#F9FAFB"
        self._bar_rev.setLabelColor(QColor(_lbl_c))

        self._bar_tgt = QBarSet("Target")
        _tgt_c = "#CBD5E1" if not ThemeManager().is_dark() else "#374151"
        self._bar_tgt.setColor(QColor(_tgt_c))
        _muted_c = "#64748B" if not ThemeManager().is_dark() else "#9CA3AF"
        self._bar_tgt.setLabelColor(QColor(_muted_c))

        # Feed both bar sets in thousands so the axis reads e.g. "400k".
        for v, t in zip(revenue, target):
            self._bar_rev.append(v / 1000)
            self._bar_tgt.append(t / 1000)

        self._bar_rev.hovered.connect(self._on_hover_rev)
        self._bar_tgt.hovered.connect(self._on_hover_tgt)

        self._series = QBarSeries()
        self._series.append(self._bar_rev)
        self._series.append(self._bar_tgt)
        self._series.setLabelsVisible(False)

        self._chart = QChart()
        self._chart.addSeries(self._series)
        self._chart.setAnimationOptions(QChart.SeriesAnimations)

        self._ax = QBarCategoryAxis()
        self._ax.append(months)
        _axis_style(self._ax)
        self._chart.addAxis(self._ax, Qt.AlignBottom)
        self._series.attachAxis(self._ax)

        # Scale the axis to the larger of revenue/target so neither series clips.
        max_rev = max(revenue + target) if (revenue or target) else 700000
        self._ay = QValueAxis()
        self._ay.setRange(0, max_rev / 1000 * 1.2)  # thousands, +20% headroom
        self._ay.setLabelFormat("%dk")
        _axis_style(self._ay)
        self._chart.addAxis(self._ay, Qt.AlignLeft)
        self._series.attachAxis(self._ay)

        self._view = _chart_view(self._chart)
        self._view.setMinimumHeight(260)
        self._view.setRubberBand(QChartView.RubberBand.RectangleRubberBand)
        self.addWidget(self._view)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self._reset_btn = QPushButton("Reset Zoom")
        self._reset_btn.setObjectName("secondaryButton")
        self._reset_btn.clicked.connect(self._chart.zoomReset)
        btn_row.addWidget(self._reset_btn)
        self.addLayout(btn_row)

    def _on_hover_rev(self, state, index):
        """Tooltip for a revenue bar: actual vs target and hit/short status."""
        if state and 0 <= index < len(self._months):
            rev = self._revenue[index]
            tgt = self._target[index]
            pct = (rev / tgt * 100) if tgt else 0  # guard divide-by-zero target
            hit = "✅ Target hit!" if rev >= tgt else f"⚠ {pct:.0f}% of target"
            QToolTip.showText(
                QCursor.pos(),
                f"<b style='color:{AccentManager().current};'>{self._months[index]}</b><br>"
                f"Revenue: <b>₱ {rev:,.0f}</b><br>"
                f"Target: ₱ {tgt:,.0f}<br>{hit}"
            )
        else:
            QToolTip.hideText()

    def _on_hover_tgt(self, state, index):
        """Tooltip for a target bar: the target and any remaining gap to it."""
        if state and 0 <= index < len(self._months):
            tgt = self._target[index]
            rev = self._revenue[index]
            gap = tgt - rev  # positive => still short of target
            QToolTip.showText(
                QCursor.pos(),
                f"<b>{self._months[index]}</b> — Target<br>"
                f"Target: <b>₱ {tgt:,.0f}</b><br>"
                f"{'Gap: ₱ ' + f'{gap:,.0f}' if gap > 0 else '✅ Achieved'}"
            )
        else:
            QToolTip.hideText()

    def reload(self, db_data):
        """Rebuild bar sets from fresh data — called on every Refresh so chart is never stale."""
        if not _CHARTS_AVAILABLE or not hasattr(self, "_bar_rev"):
            return
        if db_data:
            months  = [r["month"] for r in db_data]
            revenue = [r["revenue"] for r in db_data]
        else:
            months  = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
            revenue = [0] * 12
        target = [400000] * len(months)
        self._months  = months
        self._revenue = revenue
        self._target  = target

        self._bar_rev.remove(0, self._bar_rev.count())
        self._bar_tgt.remove(0, self._bar_tgt.count())
        for v, t in zip(revenue, target):
            self._bar_rev.append(v / 1000)
            self._bar_tgt.append(t / 1000)

        self._ax.clear()
        self._ax.append(months)
        max_rev = max(revenue + target) if (revenue or target) else 700000
        self._ay.setRange(0, max_rev / 1000 * 1.2)


# ─────────────────────────────────────────────
# CHART 4: Monthly Category Breakdown (Grouped Bar)
# ─────────────────────────────────────────────
class MonthlyCategoryChart(QVBoxLayout):
    """Grouped bar chart showing Food Orders vs Events per month.

    Driven by ``get_monthly_category_counts`` which uses the same keyword
    rule as the tablet's isFoodSet() to classify each booking.
    """

    def __init__(self):
        super().__init__()

        self._title_lbl = QLabel("Orders by Category (per Month)")
        self._title_lbl.setObjectName("h3")
        self.addWidget(self._title_lbl)

        self._summary_lbl = QLabel("")
        self._summary_lbl.setObjectName("subtitle")
        self.addWidget(self._summary_lbl)

        if not _CHARTS_AVAILABLE:
            no_c = QLabel("Category chart unavailable.")
            no_c.setObjectName("subtitle")
            self.addWidget(no_c)
            return

        db_data = repo.get_monthly_category_counts()
        self._build(db_data)

    def _build(self, db_data):
        months       = [r["month"] for r in db_data]
        food_orders  = [r.get("food_orders", 0) for r in db_data]
        events       = [r.get("events", 0)      for r in db_data]
        food_service = [r.get("food_service", 0) for r in db_data]

        self._bar_food = QBarSet("Food Orders")
        self._bar_food.setColor(QColor("#F59E0B"))
        self._bar_evt  = QBarSet("Events")
        self._bar_evt.setColor(QColor(AccentManager().current))
        self._bar_fs   = QBarSet("Food and Services")
        self._bar_fs.setColor(QColor("#06B6D4"))

        _lbl_c = "#0F172A" if not ThemeManager().is_dark() else "#F9FAFB"
        self._bar_food.setLabelColor(QColor(_lbl_c))
        self._bar_evt.setLabelColor(QColor(_lbl_c))
        self._bar_fs.setLabelColor(QColor(_lbl_c))

        for f, e, fs in zip(food_orders, events, food_service):
            self._bar_food.append(f)
            self._bar_evt.append(e)
            self._bar_fs.append(fs)

        self._bar_food.hovered.connect(self._on_hover_food)
        self._bar_evt.hovered.connect(self._on_hover_evt)
        self._bar_fs.hovered.connect(self._on_hover_fs)

        self._series = QBarSeries()
        self._series.append(self._bar_food)
        self._series.append(self._bar_evt)
        self._series.append(self._bar_fs)

        self._chart = QChart()
        self._chart.addSeries(self._series)
        self._chart.setAnimationOptions(QChart.SeriesAnimations)

        self._ax = QBarCategoryAxis()
        self._ax.append(months)
        _axis_style(self._ax)
        self._chart.addAxis(self._ax, Qt.AlignBottom)
        self._series.attachAxis(self._ax)

        max_val = max(max(food_orders + events + food_service, default=0), 1)
        self._ay = QValueAxis()
        self._ay.setRange(0, max_val * 1.3)
        self._ay.setLabelFormat("%d")
        _axis_style(self._ay)
        self._chart.addAxis(self._ay, Qt.AlignLeft)
        self._series.attachAxis(self._ay)

        if hasattr(self, "_view"):
            self.removeWidget(self._view)
            self._view.deleteLater()

        self._view = _chart_view(self._chart)
        self._view.setMinimumHeight(240)
        self.addWidget(self._view)

        # Update summary label
        total_food = sum(food_orders)
        total_evt  = sum(events)
        total_fs   = sum(food_service)
        self._summary_lbl.setText(
            f"Events this year: {total_evt}  ·  Food Orders: {total_food}  ·  Food & Services: {total_fs}"
        )

    def reload(self, db_data):
        """Refresh with pre-fetched data — called from _on_reports_data_ready."""
        if not _CHARTS_AVAILABLE:
            return
        if not db_data:
            return
        if not hasattr(self, "_bar_food") or not hasattr(self, "_bar_fs"):
            self._build(db_data)
            return
        food_orders  = [r.get("food_orders", 0) for r in db_data]
        events       = [r.get("events", 0)      for r in db_data]
        food_service = [r.get("food_service", 0) for r in db_data]
        months       = [r["month"]       for r in db_data]

        self._bar_food.remove(0, self._bar_food.count())
        self._bar_evt.remove(0,  self._bar_evt.count())
        self._bar_fs.remove(0,   self._bar_fs.count())
        for f, e, fs in zip(food_orders, events, food_service):
            self._bar_food.append(f)
            self._bar_evt.append(e)
            self._bar_fs.append(fs)

        self._ax.clear()
        self._ax.append(months)
        max_val = max(max(food_orders + events + food_service, default=0), 1)
        self._ay.setRange(0, max_val * 1.3)

        total_food = sum(food_orders)
        total_evt  = sum(events)
        total_fs   = sum(food_service)
        self._summary_lbl.setText(
            f"Events this year: {total_evt}  ·  Food Orders: {total_food}  ·  Food & Services: {total_fs}"
        )

    def _on_hover_food(self, state, index):
        if state and 0 <= index < 12:
            QToolTip.showText(QCursor.pos(), f"<b style='color:#F59E0B;'>Food Orders</b><br>Month: {index+1}<br>Count: <b>{int(self._bar_food.at(index))}</b>")
        else:
            QToolTip.hideText()

    def _on_hover_evt(self, state, index):
        if state and 0 <= index < 12:
            QToolTip.showText(QCursor.pos(), f"<b style='color:{AccentManager().current};'>Events</b><br>Month: {index+1}<br>Count: <b>{int(self._bar_evt.at(index))}</b>")
        else:
            QToolTip.hideText()

    def _on_hover_fs(self, state, index):
        if state and 0 <= index < 12:
            QToolTip.showText(QCursor.pos(), f"<b style='color:#06B6D4;'>Food &amp; Services</b><br>Month: {index+1}<br>Count: <b>{int(self._bar_fs.at(index))}</b>")
        else:
            QToolTip.hideText()
class OccasionBreakdownChart(QVBoxLayout):
    """Bar chart of the most common booking occasion/event types.

    Each occasion is its own single-value bar set (so it gets its own color and
    legend entry), and a two-column legend table with counts/percentages is
    added beneath the chart.
    """
    # Class-level default palette; index 0 is overridden per-instance below.
    _COLORS = [
        "#E11D48", "#F59E0B", "#3B82F6", "#22C55E", "#8B5CF6",
        "#F97316", "#06B6D4", "#EC4899", "#84CC16", "#6366F1",
    ]

    def __init__(self):
        super().__init__()
        # Swap the first palette slot for the live app accent color.
        self._COLORS = [AccentManager().current] + self.__class__._COLORS[1:]

        self._title_lbl = QLabel("Most Popular Event Types")
        self._title_lbl.setObjectName("h3")
        self.addWidget(self._title_lbl)

        if not _CHARTS_AVAILABLE:
            no_c = QLabel("Occasion breakdown chart unavailable.")
            no_c.setObjectName("subtitle")
            self.addWidget(no_c)
            return

        db_data = repo.get_top_occasions(limit=10)
        if db_data:
            occasions = [r["occasion"] for r in db_data]
            counts    = [r["count"]    for r in db_data]
        else:
            occasions = ["No Data"]
            counts    = [0]

        self._occasions = occasions
        self._counts    = counts

        _lbl_c = "#0F172A" if not ThemeManager().is_dark() else "#F9FAFB"

        self._series = QBarSeries()
        # One bar set per occasion → distinct color + individual legend entry,
        # all sharing the single "Bookings" category on the x-axis.
        for i, (occ, cnt) in enumerate(zip(occasions, counts)):
            bar_set = QBarSet(occ)
            bar_set.setColor(QColor(self._COLORS[i % len(self._COLORS)]))
            bar_set.setLabelColor(QColor(_lbl_c))
            bar_set.append(cnt)
            # Bind occasion/count per-iteration so hover shows the right bar.
            bar_set.hovered.connect(
                lambda state, idx, o=occ, c=cnt: self._on_hover(state, o, c)
            )
            self._series.append(bar_set)

        self._chart = QChart()
        self._chart.addSeries(self._series)
        self._chart.setAnimationOptions(QChart.SeriesAnimations)
        self._chart.legend().setAlignment(Qt.AlignBottom)
        self._chart.legend().setLabelColor(QColor(_lbl_c))

        self._ax = QBarCategoryAxis()
        self._ax.append(["Bookings"])  # single shared category; sets sit side by side
        _axis_style(self._ax)
        self._chart.addAxis(self._ax, Qt.AlignBottom)
        self._series.attachAxis(self._ax)

        self._ay = QValueAxis()
        self._ay.setRange(0, max(counts) * 1.3 if counts and max(counts) > 0 else 10)
        self._ay.setLabelFormat("%d")
        _axis_style(self._ay)
        self._chart.addAxis(self._ay, Qt.AlignLeft)
        self._series.attachAxis(self._ay)

        self._view = _chart_view(self._chart)
        self._view.setMinimumHeight(260)
        self.addWidget(self._view)

        # Only worth a legend table when there's real data behind the bars.
        if db_data:
            self._add_legend_table(db_data)

    def _add_legend_table(self, db_data: list[dict]):
        """Render a two-column legend under the chart: color dot + name ×count (%)."""
        total = sum(r["count"] for r in db_data) or 1  # % denominator, guard zero
        grid = QHBoxLayout()
        grid.setSpacing(8)
        left_col  = QVBoxLayout()
        right_col = QVBoxLayout()
        for i, r in enumerate(db_data):
            pct = r["count"] / total * 100
            color = self._COLORS[i % len(self._COLORS)]
            row_w = QWidget()
            row_l = QHBoxLayout(row_w)
            row_l.setContentsMargins(0, 2, 0, 2)
            row_l.setSpacing(6)
            dot = QLabel("●")
            dot.setStyleSheet(f"color:{color}; font-size:14px;")
            dot.setFixedWidth(16)
            lbl = QLabel(f"{r['occasion']}  <span style='color:#6B7280;font-size:11px;'>×{r['count']} ({pct:.0f}%)</span>")
            lbl.setTextFormat(Qt.RichText)
            lbl.setStyleSheet("font-size:12px;")
            row_l.addWidget(dot)
            row_l.addWidget(lbl)
            row_l.addStretch()
            # Alternate rows between the two columns (even→left, odd→right).
            if i % 2 == 0:
                left_col.addWidget(row_w)
            else:
                right_col.addWidget(row_w)
        left_col.addStretch()
        right_col.addStretch()
        grid.addLayout(left_col)
        grid.addLayout(right_col)
        self.addLayout(grid)

    def _on_hover(self, state: bool, occasion: str, count: int):
        """Tooltip showing an occasion name and its booking count."""
        if state:
            QToolTip.showText(
                QCursor.pos(),
                f"<b>{occasion}</b><br>Bookings: <b>{count}</b>"
            )
        else:
            QToolTip.hideText()


class SurveySourceChart(QVBoxLayout):
    """Bar chart of "How did you hear about us?" survey answers.

    Cloned from ``OccasionBreakdownChart`` — each survey source is its own
    single-value bar set (so it gets its own color and legend entry), and a
    two-column legend table with counts/percentages is added beneath the
    chart. Since the survey is multi-select, a booking that picked two
    sources contributes to both of their counts.
    """
    # Class-level default palette; index 0 is overridden per-instance below.
    _COLORS = [
        "#E11D48", "#F59E0B", "#3B82F6", "#22C55E", "#8B5CF6",
        "#F97316", "#06B6D4", "#EC4899", "#84CC16", "#6366F1",
    ]

    def __init__(self):
        super().__init__()
        # Swap the first palette slot for the live app accent color.
        self._COLORS = [AccentManager().current] + self.__class__._COLORS[1:]

        self._title_lbl = QLabel("How Did You Hear About Us?")
        self._title_lbl.setObjectName("h3")
        self.addWidget(self._title_lbl)

        if not _CHARTS_AVAILABLE:
            no_c = QLabel("Survey source breakdown chart unavailable.")
            no_c.setObjectName("subtitle")
            self.addWidget(no_c)
            return

        db_data = repo.get_survey_source_breakdown()
        if db_data:
            sources = [r["source"] for r in db_data]
            counts  = [r["count"]  for r in db_data]
        else:
            sources = ["No Data"]
            counts  = [0]

        self._sources = sources
        self._counts  = counts

        _lbl_c = "#0F172A" if not ThemeManager().is_dark() else "#F9FAFB"

        self._series = QBarSeries()
        # One bar set per survey source → distinct color + individual legend
        # entry, all sharing the single "Bookings" category on the x-axis.
        for i, (src, cnt) in enumerate(zip(sources, counts)):
            bar_set = QBarSet(src)
            bar_set.setColor(QColor(self._COLORS[i % len(self._COLORS)]))
            bar_set.setLabelColor(QColor(_lbl_c))
            bar_set.append(cnt)
            # Bind source/count per-iteration so hover shows the right bar.
            bar_set.hovered.connect(
                lambda state, idx, s=src, c=cnt: self._on_hover(state, s, c)
            )
            self._series.append(bar_set)

        self._chart = QChart()
        self._chart.addSeries(self._series)
        self._chart.setAnimationOptions(QChart.SeriesAnimations)
        self._chart.legend().setAlignment(Qt.AlignBottom)
        self._chart.legend().setLabelColor(QColor(_lbl_c))

        self._ax = QBarCategoryAxis()
        self._ax.append(["Bookings"])  # single shared category; sets sit side by side
        _axis_style(self._ax)
        self._chart.addAxis(self._ax, Qt.AlignBottom)
        self._series.attachAxis(self._ax)

        self._ay = QValueAxis()
        self._ay.setRange(0, max(counts) * 1.3 if counts and max(counts) > 0 else 10)
        self._ay.setLabelFormat("%d")
        _axis_style(self._ay)
        self._chart.addAxis(self._ay, Qt.AlignLeft)
        self._series.attachAxis(self._ay)

        self._view = _chart_view(self._chart)
        self._view.setMinimumHeight(260)
        self.addWidget(self._view)

        # Only worth a legend table when there's real data behind the bars.
        if db_data:
            self._add_legend_table(db_data)

    def _add_legend_table(self, db_data: list[dict]):
        """Render a two-column legend under the chart: color dot + name ×count (%).

        Each row is clickable — it opens a dialog listing the actual bookings
        behind that source's count (ref, customer, event date), so the chart
        isn't just a bare number with no way to verify/trace it back.
        """
        total = sum(r["count"] for r in db_data) or 1  # % denominator, guard zero
        grid = QHBoxLayout()
        grid.setSpacing(8)
        left_col  = QVBoxLayout()
        right_col = QVBoxLayout()
        for i, r in enumerate(db_data):
            pct = r["count"] / total * 100
            color = self._COLORS[i % len(self._COLORS)]
            row_w = QWidget()
            row_w.setCursor(Qt.PointingHandCursor)
            row_w.setToolTip("Click to view the bookings behind this count")
            row_l = QHBoxLayout(row_w)
            row_l.setContentsMargins(0, 2, 0, 2)
            row_l.setSpacing(6)
            dot = QLabel("●")
            dot.setStyleSheet(f"color:{color}; font-size:14px;")
            dot.setFixedWidth(16)
            lbl = QLabel(f"<u>{r['source']}</u>  <span style='color:#6B7280;font-size:11px;'>×{r['count']} ({pct:.0f}%)</span>")
            lbl.setTextFormat(Qt.RichText)
            lbl.setStyleSheet("font-size:12px;")
            row_l.addWidget(dot)
            row_l.addWidget(lbl)
            row_l.addStretch()
            bookings = r.get("bookings", [])
            row_w.mousePressEvent = lambda _e, s=r["source"], bks=bookings: self._show_source_bookings(s, bks)
            # Alternate rows between the two columns (even→left, odd→right).
            if i % 2 == 0:
                left_col.addWidget(row_w)
            else:
                right_col.addWidget(row_w)
        left_col.addStretch()
        right_col.addStretch()
        grid.addLayout(left_col)
        grid.addLayout(right_col)
        self.addLayout(grid)

    def _show_source_bookings(self, source: str, bookings: list[dict]):
        """Dialog listing the bookings that reported ``source`` on the survey."""
        from PySide6.QtWidgets import QDialog, QScrollArea as _ScrollArea
        from html import escape as escape_html

        dlg = QDialog()
        dlg.setWindowTitle(f"Bookings — {source}")
        dlg.resize(460, 480)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(20, 20, 20, 16)
        lay.setSpacing(10)

        title = QLabel(f"<b>{source}</b>")
        title.setStyleSheet("font-size:15px;")
        lay.addWidget(title)
        sub = QLabel(f"{len(bookings)} booking{'s' if len(bookings) != 1 else ''} reported this source")
        sub.setObjectName("subtitle")
        lay.addWidget(sub)

        scroll = _ScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        inner_lay = QVBoxLayout(inner)
        inner_lay.setSpacing(8)

        if not bookings:
            empty = QLabel("No bookings found.")
            empty.setObjectName("subtitle")
            inner_lay.addWidget(empty)
        else:
            for b in sorted(bookings, key=lambda x: x.get("event_date") or "", reverse=True):
                card = QFrame()
                card.setObjectName("card")
                card_lay = QVBoxLayout(card)
                card_lay.setContentsMargins(12, 10, 12, 10)
                card_lay.setSpacing(2)
                ref = b.get("booking_ref") or f"#{b.get('booking_id')}"
                name = b.get("customer_name") or "—"
                ev_date = b.get("event_date") or "—"
                top = QLabel(f"<b>{escape_html(str(ref))}</b> — {escape_html(str(name))}")
                top.setStyleSheet("font-size:13px;")
                date_lbl = QLabel(f"Event date: {ev_date}")
                date_lbl.setObjectName("subtitle")
                card_lay.addWidget(top)
                card_lay.addWidget(date_lbl)
                inner_lay.addWidget(card)
        inner_lay.addStretch()
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)

        close_btn = QPushButton("Close")
        close_btn.setObjectName("secondaryButton")
        close_btn.clicked.connect(dlg.accept)
        lay.addWidget(close_btn)

        dlg.exec()

    def _on_hover(self, state: bool, source: str, count: int):
        """Tooltip showing a survey source and its booking count."""
        if state:
            QToolTip.showText(
                QCursor.pos(),
                f"<b>{source}</b><br>Bookings: <b>{count}</b>"
            )
        else:
            QToolTip.hideText()


# ─────────────────────────────────────────────
# MAIN REPORTS PAGE
# ─────────────────────────────────────────────
# Selectable period-filter chips, in display order. "All Time" is the default.
_PERIOD_LABELS = ["All Time", "Today", "Week", "Month", "Year"]


class ReportsPage(QWidget):
    """The full Reports & Analytics screen.

    Assembles the header/export menu, period-filter chips, KPI grid, the seven
    chart cards, the sales-evaluation table, and the two paginated record lists.
    Data is loaded asynchronously (see ``reload``): a background ``DataLoader``
    fetches everything in one batch, then GUI-thread ``_reload_*`` methods paint
    each section. A loading overlay stays up until both async render pipelines
    (bookings + expenses) finish.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("mainBackground")
        self._period = "All Time"     # active period filter
        self._dirty = False           # True when data changed and a reload is owed

        # ── DOM pagination state (per pipeline) ───────────────────────────────
        # Reports load the full period-scoped dataset once (KPIs & charts need it),
        # but the two record lists render only a page of cards at a time and append
        # the rest on scroll — so we never build a QFrame for a row nobody views.
        self._bk_page_size = 50
        self._bk_has_more = False
        self._bk_loading_more = False
        self._bk_remainder = []
        self._bk_rendering = False  # busy-flag: a batch chain is actively mutating table_cards_layout
        self._exp_page_size = 50
        self._exp_has_more = False
        self._exp_loading_more = False
        self._exp_remainder = []
        self._exp_rendering = False  # busy-flag: a batch chain is actively mutating exp_cards_layout

        self.root_layout = QVBoxLayout(self)
        self.root_layout.setContentsMargins(0, 0, 0, 0)

        self.scroll_area = QScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self.scroll_content = QWidget(self.scroll_area)
        self.scroll_content.setStyleSheet("background: transparent;")

        self.main_layout = QVBoxLayout(self.scroll_content)
        self.main_layout.setContentsMargins(32, 28, 32, 28)
        self.main_layout.setSpacing(24)

        # ── HEADER ──────────────────────────────────────────────────────────
        self._header_row = QHBoxLayout()
        self._v_title    = QVBoxLayout()

        self._title_lbl = QLabel("Reports & Analytics", self.scroll_content)
        self._title_lbl.setObjectName("pageTitle")

        self._sub_lbl = QLabel("Track performance, income, and booking trends.", self.scroll_content)
        self._sub_lbl.setObjectName("subtitle")

        self._v_title.addWidget(self._title_lbl)
        self._v_title.addWidget(self._sub_lbl)
        self._header_row.addLayout(self._v_title)
        self._header_row.addStretch()

        self._btn_export = QPushButton("  Export", self.scroll_content)
        self._btn_export.setObjectName("secondaryButton")
        self._btn_export.setIcon(btn_icon_secondary("export"))
        self._btn_export.setIconSize(QSize(16, 16))
        self._btn_export.setMenu(self._build_export_menu())
        self._header_row.addWidget(self._btn_export)
        self.main_layout.addLayout(self._header_row)

        # ── PERIOD FILTER CHIPS & DYNAMIC SUB-SELECTORS ───────────────────────
        # "Week"/"Month"/"Today" are each a single pill button that is ALSO its
        # own dropdown trigger (QToolButton + InstantPopup) — clicking the pill
        # activates that period AND pops its own list (Week N / month names /
        # days-this-week) right from the button, no separate combo row. "Year"
        # keeps its existing standalone combo (unrelated duplication complaint).
        self._period_row = QHBoxLayout()
        self._period_row.setSpacing(8)
        self._period_btns = []
        self._period_menu_buttons = {}  # label -> QToolButton, for Today/Week/Month
        from PySide6.QtWidgets import QButtonGroup, QGridLayout, QToolButton
        self._period_group = QButtonGroup(self)
        self._period_group.setExclusive(True)
        _is_dark = ThemeManager().is_dark()

        # Shared state behind the Week/Month/Today dropdowns (replaces the old
        # always-visible Month/Week combo boxes).
        _today0 = date.today()
        self._selected_month = _today0.month
        self._selected_week = min((_today0.day - 1) // 7 + 1, 5)
        self._period_today_date = _today0

        _menu_labels = ("Today", "Week", "Month")
        for lbl in _PERIOD_LABELS:
            if lbl in _menu_labels:
                btn = QToolButton()
                btn.setPopupMode(QToolButton.InstantPopup)
                menu = QMenu(btn)
                menu.aboutToShow.connect(
                    lambda b=btn, l=lbl, m=menu: self._on_period_menu_about_to_show(b, l, m)
                )
                btn.setMenu(menu)
                self._period_menu_buttons[lbl] = btn
            else:
                btn = QPushButton(lbl)
            btn.setCheckable(True)
            btn.setFixedHeight(28)
            btn.setChecked(lbl == "All Time")
            btn.setCursor(Qt.PointingHandCursor)
            _period_style = (
                "QToolButton, QPushButton{border-radius:14px;font-size:12px;font-weight:600;padding:0 14px;"
                "background:transparent;border:1px solid #CBD5E1;}"
                "QToolButton::menu-indicator{image:none;width:0px;}"
            ) if not _is_dark else (
                "QToolButton, QPushButton{border-radius:14px;font-size:12px;font-weight:600;padding:0 14px;"
                "background:transparent;color:#9CA3AF;border:1px solid #374151;}"
                "QToolButton::menu-indicator{image:none;width:0px;}"
            )
            btn.setStyleSheet(_period_style)
            self._set_period_button_label(btn, lbl)
            self._period_group.addButton(btn)
            self._period_btns.append(btn)
            btn.toggled.connect(lambda checked, b=btn, p=lbl: self._on_period(b, p, checked))
            self._period_row.addWidget(btn)

        # Style initial "All Time" checked button with accent tint
        if self._period_btns:
            _ar, _ag, _ab, _ = QColor(AccentManager().current).getRgb()
            self._period_btns[0].setStyleSheet(
                "border-radius:14px;font-size:12px;font-weight:700;padding:0 14px;"
                "background:rgba(%d,%d,%d,.15);color:%s;border:1px solid rgba(%d,%d,%d,.4);"
                % (_ar, _ag, _ab, AccentManager().current, _ar, _ag, _ab)
            )

        self._build_period_sub_controls()
        self._period_row.addWidget(self._period_sub_widget)
        self._period_row.addStretch()
        self.main_layout.addLayout(self._period_row)

        # ── KPI CARDS (3x2 Grid: fits smoothly on all screen widths) ─────────
        self._kpi_grid = QGridLayout()
        self._kpi_grid.setSpacing(16)

        # Placeholder values — async load fills these in after first show
        self._kpi_cards = [
            self._kpi("Total Bookings",   "—", "Loading..."),
            self._kpi("Total Revenue",    "—", "Loading...", "#22C55E"),
            self._kpi("Total Expenses",   "—", "Loading...", "#F97316"),
            self._kpi("Net Profit",       "—", "Loading..."),
            self._kpi("Total Pax Booked", "—", "Loading...", "#3B82F6"),
            self._kpi("Unpaid Invoices",  "—", "Loading...", "#EF4444"),
        ]
        for idx, card in enumerate(self._kpi_cards):
            r = idx // 3
            c = idx % 3
            self._kpi_grid.addWidget(card, r, c)
        self.main_layout.addLayout(self._kpi_grid)

        # ── ROW 1: Income Area + Monthly Revenue ──────────────────────────
        self._row1 = QHBoxLayout()
        self._row1.setSpacing(24)

        self._income_chart_layout = IncomeAreaChart()   # instance var → stays alive
        self.line_card = QFrame(self.scroll_content)
        self.line_card.setObjectName("card")
        self.line_card.setLayout(self._income_chart_layout)
        self.line_card.layout().setContentsMargins(28, 24, 28, 20)
        self._row1.addWidget(self.line_card, 3)

        self._monthly_chart_layout = MonthlyRevenueChart()   # instance var
        self.monthly_card = QFrame(self.scroll_content)
        self.monthly_card.setObjectName("card")
        self.monthly_card.setLayout(self._monthly_chart_layout)
        self.monthly_card.layout().setContentsMargins(28, 24, 28, 20)
        self._row1.addWidget(self.monthly_card, 2)

        self.main_layout.addLayout(self._row1)

        # ── ROW 2: Category Breakdown ─────────────────────────────────────
        self._row2 = QHBoxLayout()
        self._row2.setSpacing(24)

        self._category_chart_layout = MonthlyCategoryChart()   # instance var
        self.category_card = QFrame(self.scroll_content)
        self.category_card.setObjectName("card")
        self.category_card.setLayout(self._category_chart_layout)
        self.category_card.layout().setContentsMargins(28, 24, 28, 20)
        self._row2.addWidget(self.category_card)

        self.main_layout.addLayout(self._row2)

        # ── ROW 4: Occasion Breakdown ─────────────────────────────────────────
        self._occasion_chart_layout = OccasionBreakdownChart()
        self.occasion_card = QFrame(self.scroll_content)
        self.occasion_card.setObjectName("card")
        self.occasion_card.setLayout(self._occasion_chart_layout)
        self.occasion_card.layout().setContentsMargins(28, 24, 28, 20)
        self.main_layout.addWidget(self.occasion_card)

        # ── ROW 5: Survey Source Breakdown ─────────────────────────────────────
        self._survey_chart_layout = SurveySourceChart()
        self.survey_card = QFrame(self.scroll_content)
        self.survey_card.setObjectName("card")
        self.survey_card.setLayout(self._survey_chart_layout)
        self.survey_card.layout().setContentsMargins(28, 24, 28, 20)
        self.main_layout.addWidget(self.survey_card)

        # ── SALES TARGET EVALUATION (REF IMAGE 1) ─────────────────────────
        self._sales_eval_card = self._build_sales_evaluation_card()
        self.main_layout.addWidget(self._sales_eval_card)

        # ── RECENT BOOKINGS TABLE ────────────────────────────────────────────
        # ── RECENT BOOKINGS CARDS ────────────────────────────────────────────
        self.table_card = HoverCard(self.scroll_content)
        self._t_layout = QVBoxLayout(self.table_card)
        self._t_layout.setContentsMargins(24, 24, 24, 24)
        self._t_layout.setSpacing(16)

        self._t_head = QHBoxLayout()
        self._t_head_lbl = QLabel("Recent Booking Statistics", self.table_card)
        self._t_head_lbl.setObjectName("h2")
        self._t_head.addWidget(self._t_head_lbl)
        self._t_head.addStretch()
        self._t_layout.addLayout(self._t_head)

        self._bookings_scroll = QScrollArea(self.table_card)
        self._bookings_scroll.setWidgetResizable(True)
        self._bookings_scroll.setFrameShape(QFrame.NoFrame)
        self._bookings_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._bookings_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._bookings_scroll.setStyleSheet("""
            QScrollArea {
                background: transparent;
                border: none;
            }
            QScrollArea > QWidget > QWidget {
                background: transparent;
            }
            QScrollBar:vertical {
                border: none;
                background: rgba(255, 255, 255, 0.05);
                width: 7px;
                border-radius: 3px;
                margin: 0px;
            }
            QScrollBar::handle:vertical {
                background: rgba(255, 255, 255, 0.25);
                min-height: 25px;
                border-radius: 3px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(255, 255, 255, 0.45);
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
            }
        """)

        self.table_cards_container = QWidget()
        self.table_cards_container.setStyleSheet("background: transparent;")
        self.table_cards_layout = QVBoxLayout(self.table_cards_container)
        self.table_cards_layout.setContentsMargins(0, 0, 8, 0)
        self.table_cards_layout.setSpacing(10)
        self.table_cards_layout.setAlignment(Qt.AlignTop)
        self._bookings_scroll.setWidget(self.table_cards_container)
        self._bookings_scroll.setFixedHeight(455)
        self._t_layout.addWidget(self._bookings_scroll)
        self.main_layout.addWidget(self.table_card)

        # ── EXPENSES SECTION (LIMITED TO 7 ROWS WITH SCROLL) ──────────────────
        self._expense_card = HoverCard(self.scroll_content)
        exp_lay = QVBoxLayout(self._expense_card)
        exp_lay.setContentsMargins(24, 24, 24, 24)
        exp_lay.setSpacing(16)

        exp_head = QHBoxLayout()
        self._exp_title = QLabel("Expenses", self._expense_card)
        self._exp_title.setObjectName("h2")
        exp_head.addWidget(self._exp_title)
        exp_head.addStretch()
        btn_add_exp = QPushButton("  Add Expense")
        btn_add_exp.setObjectName("primaryButton")
        btn_add_exp.setIcon(btn_icon_secondary("plus"))
        btn_add_exp.setIconSize(QSize(15, 15))
        btn_add_exp.setFixedHeight(34)
        btn_add_exp.setCursor(Qt.PointingHandCursor)
        btn_add_exp.setStyleSheet(
            "QPushButton#primaryButton { background-color: %s; color: #FFFFFF; border: none; "
            "font-weight: 700; border-radius: 8px; padding: 6px 16px; } "
            "QPushButton#primaryButton:hover { background-color: %s; }"
            % (AccentManager().current, AccentManager().darker(factor=110)))
        btn_add_exp.clicked.connect(self._open_add_expense)
        exp_head.addWidget(btn_add_exp)
        exp_lay.addLayout(exp_head)

        # ── Breakdown by Category chart (scoped to the active period filter) ──
        self._exp_bd_title = QLabel("Breakdown by Category", self._expense_card)
        self._exp_bd_title.setObjectName("h3")
        exp_lay.addWidget(self._exp_bd_title)

        # ── Handler Toolbar: Month, Year, Date Filters ──
        self._exp_handler_widget = QWidget(self._expense_card)
        self._exp_handler_layout = QHBoxLayout(self._exp_handler_widget)
        self._exp_handler_layout.setContentsMargins(0, 0, 0, 6)
        self._exp_handler_layout.setSpacing(10)

        _is_l = not ThemeManager().is_dark()
        _accent = AccentManager().current
        combo_style = (
            f"QComboBox {{ padding: 4px 10px; border: 1px solid #D8DFEA; border-radius: 6px; background-color: #FFFFFF; color: #101828; font-size: 12px; font-weight: 600; }}"
            f"QComboBox:focus {{ border: 1px solid {_accent}; }}"
            f"QComboBox QAbstractItemView {{ background-color: #FFFFFF; color: #101828; border: 1px solid #E4E9F1; border-radius: 6px; selection-background-color: rgba(225,29,72,0.1); selection-color: #D31647; }}"
        ) if _is_l else (
            f"QComboBox {{ padding: 4px 10px; border: 1px solid #243244; border-radius: 6px; background-color: #1F2937; color: #F9FAFB; font-size: 12px; font-weight: 600; }}"
            f"QComboBox:focus {{ border: 1px solid {_accent}; }}"
            f"QComboBox QAbstractItemView {{ background-color: #1F2937; color: #F9FAFB; border: 1px solid #243244; border-radius: 6px; selection-background-color: rgba(225,29,72,0.2); selection-color: #E11D48; }}"
        )

        date_style = (
            "QDateEdit { padding: 4px 8px; border: 1px solid #D8DFEA; border-radius: 6px; background-color: #FFFFFF; color: #101828; font-size: 12px; }"
            "QDateEdit:disabled { background-color: #F1F5F9; color: #94A3B8; border-color: #E2E8F0; }"
        ) if _is_l else (
            "QDateEdit { padding: 4px 8px; border: 1px solid #243244; border-radius: 6px; background-color: #1F2937; color: #F9FAFB; font-size: 12px; }"
            "QDateEdit:disabled { background-color: #111827; color: #4B5563; border-color: #1F2937; }"
        )

        lbl_yr = QLabel("Year:", self._exp_handler_widget)
        lbl_yr.setStyleSheet("font-weight: 700; font-size: 12px; color: #94A3B8;")
        self._exp_handler_layout.addWidget(lbl_yr)

        self._exp_year_combo = QComboBox(self._exp_handler_widget)
        self._exp_year_combo.setFixedHeight(30)
        self._exp_year_combo.setMinimumWidth(100)
        self._exp_year_combo.setStyleSheet(combo_style)
        self._exp_year_combo.addItem("All Years", None)
        cur_year = datetime.now().year
        for y in [cur_year, cur_year - 1, cur_year - 2, cur_year - 3]:
            self._exp_year_combo.addItem(str(y), y)
        self._exp_year_combo.currentIndexChanged.connect(lambda _: self._on_exp_handler_changed())
        self._exp_handler_layout.addWidget(self._exp_year_combo)

        lbl_mo = QLabel("Month:", self._exp_handler_widget)
        lbl_mo.setStyleSheet("font-weight: 700; font-size: 12px; color: #94A3B8;")
        self._exp_handler_layout.addWidget(lbl_mo)

        self._exp_month_combo = QComboBox(self._exp_handler_widget)
        self._exp_month_combo.setFixedHeight(30)
        self._exp_month_combo.setMinimumWidth(120)
        self._exp_month_combo.setStyleSheet(combo_style)
        self._exp_month_combo.addItem("All Months", None)
        _months = [
            ("January", 1), ("February", 2), ("March", 3), ("April", 4),
            ("May", 5), ("June", 6), ("July", 7), ("August", 8),
            ("September", 9), ("October", 10), ("November", 11), ("December", 12)
        ]
        for m_name, m_val in _months:
            self._exp_month_combo.addItem(m_name, m_val)
        self._exp_month_combo.currentIndexChanged.connect(lambda _: self._on_exp_handler_changed())
        self._exp_handler_layout.addWidget(self._exp_month_combo)

        self._exp_date_check = QCheckBox("Specific Date:", self._exp_handler_widget)
        self._exp_date_check.setStyleSheet("font-weight: 600; font-size: 12px;")
        self._exp_handler_layout.addWidget(self._exp_date_check)

        self._exp_date_edit = QDateEdit(QDate.currentDate(), self._exp_handler_widget)
        self._exp_date_edit.setCalendarPopup(True)
        self._exp_date_edit.setFixedHeight(30)
        self._exp_date_edit.setStyleSheet(date_style)
        self._exp_date_edit.setEnabled(False)
        self._exp_date_check.toggled.connect(self._exp_date_edit.setEnabled)
        self._exp_date_check.toggled.connect(lambda _: self._on_exp_handler_changed())
        self._exp_date_edit.dateChanged.connect(lambda _: self._on_exp_handler_changed())
        self._exp_handler_layout.addWidget(self._exp_date_edit)

        self._exp_reset_btn = QPushButton("↺ Reset", self._exp_handler_widget)
        self._exp_reset_btn.setFixedHeight(30)
        self._exp_reset_btn.setCursor(Qt.PointingHandCursor)
        self._exp_reset_btn.setStyleSheet(
            "QPushButton { background: transparent; border: 1px solid #4B5563; color: #9CA3AF; "
            "font-weight: 600; font-size: 12px; border-radius: 6px; padding: 2px 12px; } "
            "QPushButton:hover { background: #374151; color: #F9FAFB; }"
        )
        self._exp_reset_btn.clicked.connect(self._on_exp_handler_reset)
        self._exp_handler_layout.addWidget(self._exp_reset_btn)

        self._exp_handler_layout.addStretch()
        exp_lay.addWidget(self._exp_handler_widget)

        self._exp_chart_holder = QVBoxLayout()
        exp_lay.addLayout(self._exp_chart_holder)
        self._exp_chart_view = None

        self._expenses_scroll = QScrollArea(self._expense_card)
        self._expenses_scroll.setWidgetResizable(True)
        self._expenses_scroll.setFrameShape(QFrame.NoFrame)
        self._expenses_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._expenses_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._expenses_scroll.setStyleSheet("""
            QScrollArea {
                background: transparent;
                border: none;
            }
            QScrollArea > QWidget > QWidget {
                background: transparent;
            }
            QScrollBar:vertical {
                border: none;
                background: rgba(255, 255, 255, 0.05);
                width: 7px;
                border-radius: 3px;
                margin: 0px;
            }
            QScrollBar::handle:vertical {
                background: rgba(255, 255, 255, 0.25);
                min-height: 25px;
                border-radius: 3px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(255, 255, 255, 0.45);
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
            }
        """)

        self.exp_cards_container = QWidget()
        self.exp_cards_container.setStyleSheet("background: transparent;")
        self.exp_cards_layout = QVBoxLayout(self.exp_cards_container)
        self.exp_cards_layout.setContentsMargins(0, 0, 8, 0)
        self.exp_cards_layout.setSpacing(10)
        self.exp_cards_layout.setAlignment(Qt.AlignTop)
        self._expenses_scroll.setWidget(self.exp_cards_container)
        self._expenses_scroll.setFixedHeight(455)
        exp_lay.addWidget(self._expenses_scroll)

        self._profit_lbl = QLabel("", self._expense_card)
        self._profit_lbl.setStyleSheet("font-size:14px;font-weight:700;color:#22C55E;")
        exp_lay.addWidget(self._profit_lbl)

        self.main_layout.addWidget(self._expense_card)
        # NOTE: _reload_table() and _load_expenses() are NOT called here.
        # They will be called asynchronously via reload() on first showEvent.
        self.main_layout.addStretch(1)

        # ── Data Change Listeners ─────────────────────────────────────────────
        try:
            from utils.signals import app_events
            ev = app_events()
            ev.expense_saved.connect(self._mark_dirty_and_reload)
            ev.booking_saved.connect(self._mark_dirty_and_reload)
            ev.booking_updated.connect(self._mark_dirty_and_reload)
            ev.payment_saved.connect(self._mark_dirty_and_reload)
            ev.sync_completed.connect(self._mark_dirty_and_reload)
            ev.data_changed.connect(self._mark_dirty_and_reload)
        except Exception:
            pass

        # ── Scroll-to-load-more wiring for the two record lists ───────────────
        self._bookings_scroll.verticalScrollBar().valueChanged.connect(self._on_bookings_scroll)
        self._expenses_scroll.verticalScrollBar().valueChanged.connect(self._on_expenses_scroll)

        # ── Final assembly ────────────────────────────────────────────────────
        self.scroll_area.setWidget(self.scroll_content)
        self.root_layout.addWidget(self.scroll_area)

        from components.loading_overlay import LoadingOverlay
        self._loader = LoadingOverlay(self, "Generating analytics & financial reports...")

    def _mark_dirty(self):
        """Flag that underlying data changed so the next show triggers a reload."""
        self._dirty = True

    def _mark_dirty_and_reload(self):
        """Data-change handler: mark dirty, and reload now if the page is visible.

        Hidden pages defer the refresh to their next ``showEvent`` (see below) to
        avoid rebuilding widgets nobody is looking at.
        """
        self._dirty = True
        if self.isVisible():
            self.reload()

    def showEvent(self, event):
        """Lazy-load on first show and refresh whenever data is stale.

        Reloads when dirty (default True for a never-loaded page) or when no
        cached dataset exists yet.
        """
        super().showEvent(event)
        if getattr(self, "_dirty", True) or getattr(self, "_cached_data", None) is None:
            self.reload()

    # ── Period filter & Dynamic Sub-Controls ───────────────────────────────────

    def _build_period_sub_controls(self):
        """Construct the Year sub-selector for period filtering.

        Month and Week no longer have their own always-visible combo boxes —
        picking a month/week now happens directly from the Month/Week pill's
        own dropdown (see _on_period_menu_about_to_show). Year is left as its
        own standalone combo, unrelated to that duplication complaint.
        """
        self._period_sub_widget = QWidget(self.scroll_content)
        self._period_sub_layout = QHBoxLayout(self._period_sub_widget)
        self._period_sub_layout.setContentsMargins(6, 0, 0, 0)
        self._period_sub_layout.setSpacing(6)

        _is_l = not ThemeManager().is_dark()
        _accent = AccentManager().current
        combo_style = (
            f"QComboBox {{ padding: 2px 10px; border: 1px solid #CBD5E1; border-radius: 14px; background-color: #FFFFFF; color: #101828; font-size: 12px; font-weight: 600; min-height: 24px; }}"
            f"QComboBox:focus {{ border: 1px solid {_accent}; }}"
            f"QComboBox QAbstractItemView {{ background-color: #FFFFFF; color: #101828; border: 1px solid #E4E9F1; border-radius: 6px; selection-background-color: rgba(225,29,72,0.1); selection-color: #D31647; }}"
        ) if _is_l else (
            f"QComboBox {{ padding: 2px 10px; border: 1px solid #374151; border-radius: 14px; background-color: #1F2937; color: #F9FAFB; font-size: 12px; font-weight: 600; min-height: 24px; }}"
            f"QComboBox:focus {{ border: 1px solid {_accent}; }}"
            f"QComboBox QAbstractItemView {{ background-color: #1F2937; color: #F9FAFB; border: 1px solid #243244; border-radius: 6px; selection-background-color: rgba(225,29,72,0.2); selection-color: #E11D48; }}"
        )

        # Year combo (unchanged)
        self._period_year_combo = QComboBox(self._period_sub_widget)
        self._period_year_combo.setFixedHeight(28)
        self._period_year_combo.setMinimumWidth(85)
        self._period_year_combo.setStyleSheet(combo_style)
        self._populate_period_years()
        self._period_year_combo.currentIndexChanged.connect(lambda _: self._on_period_year_changed())
        self._period_sub_layout.addWidget(self._period_year_combo)

        self._period_sub_widget.setVisible(False)

    def _populate_period_years(self):
        """Populate the period Year dropdown with transacted years from the DB."""
        try:
            years = repo.get_transacted_years()
        except Exception:
            years = [datetime.now().year]
        if not years:
            years = [datetime.now().year]

        cur_year = datetime.now().year
        self._suppress_period_sub = True
        try:
            if hasattr(self, "_period_year_combo"):
                cur_sel = self._period_year_combo.currentData() or cur_year
                self._period_year_combo.clear()
                for y in years:
                    self._period_year_combo.addItem(str(y), y)
                idx = self._period_year_combo.findData(cur_sel)
                if idx >= 0:
                    self._period_year_combo.setCurrentIndex(idx)
                else:
                    self._period_year_combo.setCurrentIndex(0)
        finally:
            self._suppress_period_sub = False

    def _current_period_year(self):
        today = date.today()
        if hasattr(self, "_period_year_combo") and self._period_year_combo.currentData():
            return self._period_year_combo.currentData()
        return today.year

    def _week_options_for(self, year, month):
        """Return [(week_num, start_day, end_day), ...] for a given year/month."""
        import calendar
        _, num_days = calendar.monthrange(year, month)
        opts = [(w, (w - 1) * 7 + 1, min(w * 7, num_days)) for w in range(1, 5)]
        if num_days > 28:
            opts.append((5, 29, num_days))
        return opts

    def _set_period_button_label(self, btn, lbl):
        """Set a period pill's text, including a dropdown chevron for the
        Today/Week/Month pills and reflecting the current selection once
        that pill is the active period."""
        if lbl == "Week":
            text = f"Week {self._selected_week}" if self._period == "Week" else "Week"
            btn.setText(f"{text} ▾")
        elif lbl == "Month":
            import calendar
            text = calendar.month_abbr[self._selected_month] if self._period == "Month" else "Month"
            btn.setText(f"{text} ▾")
        elif lbl == "Today":
            if self._period == "Today" and self._period_today_date != date.today():
                text = self._period_today_date.strftime("%a %d")
            else:
                text = "Today"
            btn.setText(f"{text} ▾")
        else:
            btn.setText(lbl)

    def _refresh_period_button_labels(self):
        for lbl, btn in self._period_menu_buttons.items():
            self._set_period_button_label(btn, lbl)

    def _on_period_menu_about_to_show(self, btn, lbl, menu):
        """Populate a Week/Month/Today pill's dropdown right before it opens,
        and activate that pill as the current period (merges "click to
        activate" and "click to open the list" into one action, per spec)."""
        menu.clear()
        if not btn.isChecked():
            btn.setChecked(True)  # fires _on_period via the button group

        if lbl == "Week":
            yr = self._current_period_year()
            for wk, sday, eday in self._week_options_for(yr, self._selected_month):
                mark = "✓ " if wk == self._selected_week else "      "
                act = QAction(f"{mark}Week {wk} (Days {sday}–{eday})", self)
                act.triggered.connect(lambda checked=False, w=wk: self._select_week(w))
                menu.addAction(act)
        elif lbl == "Month":
            import calendar
            for m in range(1, 13):
                mark = "✓ " if m == self._selected_month else "      "
                act = QAction(f"{mark}{calendar.month_name[m]}", self)
                act.triggered.connect(lambda checked=False, mo=m: self._select_month(mo))
                menu.addAction(act)
        elif lbl == "Today":
            today = date.today()
            wk_of_today = min((today.day - 1) // 7 + 1, 5)
            for wk, sday, eday in self._week_options_for(today.year, today.month):
                if wk != wk_of_today:
                    continue
                for d in range(sday, eday + 1):
                    dd = date(today.year, today.month, d)
                    mark = "✓ " if dd == self._period_today_date else "      "
                    act = QAction(f"{mark}{dd.strftime('%a %d')}", self)
                    act.triggered.connect(lambda checked=False, picked=dd: self._select_today_day(picked))
                    menu.addAction(act)

    def _select_week(self, wk):
        self._selected_week = wk
        self._refresh_period_button_labels()
        if self._period == "Week":
            self._apply_period_filter()
        else:
            self._period_menu_buttons["Week"].setChecked(True)

    def _select_month(self, mo):
        self._selected_month = mo
        yr = self._current_period_year()
        # Spec: if the selected week no longer exists in the new month,
        # fall back to the first available week.
        valid_weeks = {w for w, _, _ in self._week_options_for(yr, mo)}
        if self._selected_week not in valid_weeks:
            self._selected_week = 1
        self._refresh_period_button_labels()
        if self._period == "Month":
            self._apply_period_filter()
        else:
            self._period_menu_buttons["Month"].setChecked(True)

    def _select_today_day(self, picked_date):
        self._period_today_date = picked_date
        self._refresh_period_button_labels()
        if self._period == "Today":
            self._apply_period_filter()
        else:
            self._period_menu_buttons["Today"].setChecked(True)

    def _on_period_year_changed(self):
        if getattr(self, "_suppress_period_sub", False):
            return
        # Spec: if the selected week no longer exists for the new year's
        # selected month (leap-year Feb edge case etc.), fall back to week 1.
        yr = self._current_period_year()
        valid_weeks = {w for w, _, _ in self._week_options_for(yr, self._selected_month)}
        if self._selected_week not in valid_weeks:
            self._selected_week = 1
            self._refresh_period_button_labels()
        # Sync sales evaluation year combo if present
        if hasattr(self, "_eval_year_combo") and self._period == "Year":
            if yr:
                idx = self._eval_year_combo.findText(str(yr))
                if idx >= 0:
                    self._eval_year_combo.setCurrentIndex(idx)
        self._apply_period_filter()

    def _get_active_date_range(self):
        """Return (start_date, end_date, human_label) for the active period selection."""
        import calendar
        today = date.today()
        p = getattr(self, "_period", "All Time")

        if p == "Today":
            d = getattr(self, "_period_today_date", today)
            if d == today:
                return d, d, f"Today ({d.strftime('%b %d, %Y')})"
            return d, d, f"{d.strftime('%a, %b %d, %Y')} (this week)"

        if p == "Week":
            yr = self._current_period_year()
            mo = self._selected_month
            wk = self._selected_week
            _, num_days = calendar.monthrange(yr, mo)
            start_day = (wk - 1) * 7 + 1
            end_day = min(wk * 7, num_days)
            start_d = date(yr, mo, start_day)
            end_d = date(yr, mo, end_day)
            m_name = calendar.month_name[mo]
            return start_d, end_d, f"{m_name} {yr} · Week {wk} ({start_d.strftime('%b %d')} – {end_d.strftime('%b %d')})"

        if p == "Month":
            yr = self._current_period_year()
            mo = self._selected_month
            _, num_days = calendar.monthrange(yr, mo)
            start_d = date(yr, mo, 1)
            end_d = date(yr, mo, num_days)
            m_name = calendar.month_name[mo]
            return start_d, end_d, f"{m_name} {yr}"

        if p == "Year":
            yr = self._current_period_year()
            start_d = date(yr, 1, 1)
            end_d = date(yr, 12, 31)
            return start_d, end_d, f"Year {yr}"

        return None, None, "All Time"

    def _on_period(self, btn, period, checked):
        """Handle a period chip toggle: restyle chips, update sub-controls, and re-filter."""
        if not checked:
            return  # ignore unchecked
        self._period = period
        _is_dark = ThemeManager().is_dark()
        _ar, _ag, _ab, _ = QColor(AccentManager().current).getRgb()
        btn.setStyleSheet(
            "border-radius:14px;font-size:12px;font-weight:700;padding:0 14px;"
            "background:rgba(%d,%d,%d,.15);color:%s;border:1px solid rgba(%d,%d,%d,.4);"
            % (_ar, _ag, _ab, AccentManager().current, _ar, _ag, _ab)
        )
        inactive_style = (
            "border-radius:14px;font-size:12px;font-weight:600;padding:0 14px;"
            "background:transparent;color:#475569;border:1px solid #CBD5E1;"
        ) if not _is_dark else (
            "border-radius:14px;font-size:12px;font-weight:600;padding:0 14px;"
            "background:transparent;color:#9CA3AF;border:1px solid #374151;"
        )
        for b in self._period_btns:
            if b is not btn:
                b.setStyleSheet(inactive_style)

        self._refresh_period_button_labels()
        self._update_period_sub_controls_visibility()
        self._apply_period_filter()

    def _update_period_sub_controls_visibility(self):
        """Show/hide the standalone Year combo. Month/Week no longer have a
        separate always-visible combo — see Week/Month pill dropdowns."""
        if not hasattr(self, "_period_sub_widget"):
            return
        p = getattr(self, "_period", "All Time")
        self._period_sub_widget.setVisible(p in ("Week", "Month", "Year"))

    def _apply_period_filter(self):
        """Apply active period date range to cached KPIs, tables, and expenses."""
        if getattr(self, "_cached_data", None):
            d = dict(self._cached_data)
            d["period"] = self._period
            self._reload_kpis(d)
            self._reload_table(d.get("bookings", []))
            self._suppress_exp_filter = True
            try:
                if hasattr(self, "_exp_year_combo"):
                    self._exp_year_combo.setCurrentIndex(0)
                if hasattr(self, "_exp_month_combo"):
                    self._exp_month_combo.setCurrentIndex(0)
                if hasattr(self, "_exp_date_check"):
                    self._exp_date_check.setChecked(False)
            finally:
                self._suppress_exp_filter = False
            self._load_expenses(d.get("expenses", []), d.get("profit", []))
            if hasattr(self, "_locations_chart_layout") and hasattr(self._locations_chart_layout, "reload"):
                self._locations_chart_layout.reload()

            # Refresh category chart scoped to chosen year if appropriate
            if hasattr(self, "_category_chart_layout") and hasattr(self._category_chart_layout, "reload"):
                yr = self._period_year_combo.currentData() if hasattr(self, "_period_year_combo") and self._period_year_combo.currentData() else datetime.now().year
                try:
                    self._category_chart_layout.reload(repo.get_monthly_category_counts(yr))
                except Exception:
                    pass
        else:
            self.reload()

    def _period_sql_filter(self) -> str:
        """Return a SQLite/Postgres ``AND ...`` clause matching the active period."""
        start_d, end_d, _ = self._get_active_date_range()
        if not start_d or not end_d:
            return ""
        if start_d == end_d:
            return f"AND DATE(bk_event_date) = '{start_d.isoformat()}'"
        return f"AND DATE(bk_event_date) >= '{start_d.isoformat()}' AND DATE(bk_event_date) <= '{end_d.isoformat()}'"

    def reload(self):
        """Kick off a background fetch of ALL reports data — never blocks the GUI."""
        # Coalesce overlapping reloads: a reload spans the background fetch AND the
        # two async batch-render pipelines. If one is already in flight, don't start
        # a second in parallel — just remember to run exactly one more pass once the
        # current one fully finishes (see _reload_finished).
        if getattr(self, "_reload_in_flight", False):
            self._reload_pending = True
            return
        self._reload_in_flight = True
        self._reload_pending = False
        self._dirty = False

        if hasattr(self, "_loader"):
            self._loader.show_overlay("Generating analytics & financial reports...")

        loader = DataLoader(self._fetch_all_reports_data)
        loader.data_ready.connect(self._on_reports_data_ready)
        def _on_rep_err(msg):
            if hasattr(self, "_loader"):
                self._loader.hide_overlay()
            print(f"[Reports] Load error: {msg}")
            self._reload_finished()
        loader.load_error.connect(_on_rep_err)
        self._reports_loader = loader
        loader.start()

    def _reload_finished(self):
        """Clear the in-flight flag and run one queued reload if any was coalesced."""
        self._reload_in_flight = False
        if getattr(self, "_reload_pending", False):
            self._reload_pending = False
            # Defer via the event loop so this reload fully unwinds first.
            QTimer.singleShot(0, self.reload)

    def _report_render_step(self):
        """Called once by each async render pipeline (table & expenses) when it truly
        finishes. Only the LAST one to finish hides the loader and closes out the
        reload — so the overlay never disappears mid-render."""
        if getattr(self, "_render_pending", 0) <= 0:
            return  # not part of a coordinated reload (e.g. period filter click)
        self._render_pending -= 1
        if self._render_pending == 0:
            if hasattr(self, "_loader"):
                self._loader.hide_overlay()
            self._reload_finished()

    def _fetch_all_reports_data(self):
        """Runs entirely in a background thread — fetches all data in one batch."""
        # Resolve the sales-eval year from the combo if it exists, else this year.
        # (Reading a widget's text here is safe — it's just a value read.)
        try:
            yr = int(getattr(self, "_eval_year_combo", None) and self._eval_year_combo.currentText() or datetime.now().year)
        except Exception:
            yr = datetime.now().year
        return {
            "bookings":          repo.get_all_bookings() or [],
            "expenses":          repo.get_all_expenses() or [],
            "profit":            repo.get_profit_summary() or [],
            "kpis":              repo.get_report_kpis() or {},
            "sales_eval":        repo.get_monthly_sales_evaluation_report(yr) or {},
            "monthly_income":    repo.get_monthly_income() or [],
            "category_counts":   repo.get_monthly_category_counts(yr) or [],
            "period":            getattr(self, "_period", "All Time"),
            "eval_year":         yr,
        }

    def _on_reports_data_ready(self, data: dict):
        """Called on the GUI thread — dispatches pre-fetched data to each renderer."""
        try:
            # Guard against the C++ widget having been destroyed while the
            # background load was running (page closed mid-fetch).
            from shiboken6 import isValid
            if not isValid(self):
                return
            self._cached_data = data
            self._populate_period_years()
            # Synchronous sections first — they finish before any loader hide.
            self._reload_kpis(data)
            self._reload_sales_evaluation_from_data(data.get("sales_eval", {}), data.get("eval_year", datetime.now().year))
            # Fix #7: refresh monthly revenue chart with live data on every reload
            self._monthly_chart_layout.reload(data.get("monthly_income", []))
            # Fix #4/#5: refresh category breakdown chart
            self._category_chart_layout.reload(data.get("category_counts", []))
            # Two async batch-render pipelines. The loader is hidden (and the reload
            # closed out) only once BOTH complete — see _report_render_step, invoked
            # from each pipeline's final batch / empty-state path.
            self._render_pending = 2
            self._reload_table(data.get("bookings", []))
            self._load_expenses(data.get("expenses", []), data.get("profit", []))
        except Exception:
            if hasattr(self, "_loader"):
                self._loader.hide_overlay()
            self._reload_finished()

    def _build_sales_evaluation_card(self):
        """Build the Sales-Evaluation card: year picker, CSV export, 13-row table.

        The table holds 12 month rows plus a TOTAL ANNUAL summary row. Returns
        the assembled card; it is added to the page layout by the caller.
        """
        card = HoverCard(self.scroll_content)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(16)

        head = QHBoxLayout()
        v_title = QVBoxLayout()
        v_title.setSpacing(3)
        t_lbl = QLabel("Sales Evaluation Report (Monthly Target vs Actual)")
        t_lbl.setObjectName("h2")
        sub = QLabel("Compare real system actual sales against configured monthly targets (Formula: Target - Actual = Remaining).")
        sub.setObjectName("subtitle")
        v_title.addWidget(t_lbl)
        v_title.addWidget(sub)
        head.addLayout(v_title)
        head.addStretch()

        yr_lbl = QLabel("Select Year:")
        yr_lbl.setStyleSheet("font-weight: 700; font-size: 13px;")
        head.addWidget(yr_lbl)

        from PySide6.QtWidgets import QComboBox
        self._eval_year_combo = QComboBox()
        cur_year = datetime.now().year
        # Offer a ±2-year window around the current year.
        for yr in [cur_year - 2, cur_year - 1, cur_year, cur_year + 1, cur_year + 2]:
            self._eval_year_combo.addItem(str(yr), yr)
        self._eval_year_combo.setCurrentText(str(cur_year))
        self._eval_year_combo.setFixedHeight(34)
        self._eval_year_combo.setMinimumWidth(100)
        self._eval_year_combo.currentIndexChanged.connect(self._reload_sales_evaluation)
        head.addWidget(self._eval_year_combo)

        btn_export_eval = QPushButton("  Export CSV")
        btn_export_eval.setObjectName("secondaryButton")
        btn_export_eval.setIcon(btn_icon_secondary("export"))
        btn_export_eval.setIconSize(QSize(14, 14))
        btn_export_eval.setFixedHeight(34)
        btn_export_eval.clicked.connect(self._export_sales_eval_csv)
        head.addWidget(btn_export_eval)

        lay.addLayout(head)

        # 12-Month Table (12 month rows + 1 annual-total row = 13)
        self._eval_table = QTableWidget(13, 4)
        self._eval_table.setHorizontalHeaderLabels([
            "Month", "Target Sales (₱)", "Net Profit (₱)", "Evaluation / Remaining (₱)"
        ])
        self._eval_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self._eval_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self._eval_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self._eval_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self._eval_table.verticalHeader().setVisible(False)
        self._eval_table.setFixedHeight(480)
        lay.addWidget(self._eval_table)

        self._reload_sales_evaluation()
        return card

    def _reload_sales_evaluation(self):
        """Re-fetch sales eval data and update table (triggered by year combo change)."""
        if not hasattr(self, "_eval_table"):
            return
        try:
            yr = int(self._eval_year_combo.currentText())
        except Exception:
            yr = datetime.now().year
        # Run in background since it's a DB call
        def _fetch():
            return repo.get_monthly_sales_evaluation_report(yr)
        loader = DataLoader(_fetch)
        loader.data_ready.connect(lambda d: self._reload_sales_evaluation_from_data(d, yr))
        loader.load_error.connect(lambda msg: print(f"[Reports] Sales eval error: {msg}"))
        self._eval_yr_loader = loader
        loader.start()

    def _reload_sales_evaluation_from_data(self, data: dict, yr: int = None):
        """Populate the sales evaluation table from pre-fetched data (GUI thread safe)."""
        if not hasattr(self, "_eval_table"):
            return
        months = data.get("months", [])

        self._eval_table.setRowCount(len(months) + 1)  # +1 for the TOTAL row
        for r_idx, m_info in enumerate(months):
            m_name = m_info["month_name"]
            t_amt = m_info["target_sales"]
            # Prefer net_profit; fall back to actual_sales for older payload shapes.
            np_amt = m_info.get("net_profit", m_info.get("actual_sales", 0.0))
            rem = m_info["remaining"]

            item_m = QTableWidgetItem(m_name)
            item_m.setFont(QFont("Segoe UI", 10, QFont.Bold))
            item_m.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)

            item_t = QTableWidgetItem(f"₱ {t_amt:,.2f}")
            item_t.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

            item_a = QTableWidgetItem(f"₱ {np_amt:,.2f}")
            item_a.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            item_a.setForeground(QColor("#22C55E") if np_amt >= 0 else QColor("#EF4444"))

            # Ref Image 1: Shortfall displayed in red parenthesis e.g. (85,000.00)
            if np_amt < t_amt:
                # Below target → red "(remaining)" accounting-style negative.
                eval_str = f"(₱ {rem:,.2f})"
                item_e = QTableWidgetItem(eval_str)
                item_e.setForeground(QColor("#EF4444"))
                item_e.setToolTip(f"₱{rem:,.2f} remaining to hit the target")
            else:
                # At/above target → green "+surplus (Target Achieved)".
                surplus = np_amt - t_amt
                eval_str = f"+₱ {surplus:,.2f} (Target Achieved)"
                item_e = QTableWidgetItem(eval_str)
                item_e.setForeground(QColor("#22C55E"))

            item_e.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

            self._eval_table.setItem(r_idx, 0, item_m)
            self._eval_table.setItem(r_idx, 1, item_t)
            self._eval_table.setItem(r_idx, 2, item_a)
            self._eval_table.setItem(r_idx, 3, item_e)

        # Summary Row (13th row) — bold annual totals, same shortfall/surplus rule.
        tot_target = data.get("total_target", 0.0)
        tot_net_profit = data.get("total_net_profit", data.get("total_actual", 0.0))
        tot_rem = data.get("total_remaining", 0.0)

        tot_m = QTableWidgetItem("TOTAL ANNUAL:")
        tot_m.setFont(QFont("Segoe UI", 11, QFont.ExtraBold))
        tot_m.setForeground(QColor("#E11D48"))

        tot_t = QTableWidgetItem(f"₱ {tot_target:,.2f}")
        tot_t.setFont(QFont("Segoe UI", 11, QFont.Bold))
        tot_t.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

        tot_a = QTableWidgetItem(f"₱ {tot_net_profit:,.2f}")
        tot_a.setFont(QFont("Segoe UI", 11, QFont.Bold))
        tot_a.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        tot_a.setForeground(QColor("#22C55E") if tot_net_profit >= 0 else QColor("#EF4444"))

        if tot_net_profit < tot_target:
            tot_e_str = f"(₱ {tot_rem:,.2f})"
            tot_e = QTableWidgetItem(tot_e_str)
            tot_e.setForeground(QColor("#EF4444"))
        else:
            tot_e = QTableWidgetItem(f"+₱ {(tot_net_profit - tot_target):,.2f} (Target Exceeded)")
            tot_e.setForeground(QColor("#22C55E"))

        tot_e.setFont(QFont("Segoe UI", 11, QFont.Bold))
        tot_e.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

        last_r = len(months)
        self._eval_table.setItem(last_r, 0, tot_m)
        self._eval_table.setItem(last_r, 1, tot_t)
        self._eval_table.setItem(last_r, 2, tot_a)
        self._eval_table.setItem(last_r, 3, tot_e)

    def _export_sales_eval_csv(self):
        """Export the selected year's sales-evaluation table to a CSV file."""
        yr = int(self._eval_year_combo.currentText())
        path, _ = QFileDialog.getSaveFileName(self, f"Export Sales Evaluation {yr}", f"Jayraldines_Sales_Evaluation_{yr}.csv", "CSV Files (*.csv)")
        if not path:
            return  # user cancelled the save dialog
        data = repo.get_monthly_sales_evaluation_report(yr)
        try:
            with open(path, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow([f"Jayraldine's Catering - Sales Evaluation Report ({yr})"])
                writer.writerow(["Month", "Target Sales", "Net Profit", "Evaluation / Remaining"])
                for m in data.get("months", []):
                    np_amt = m.get("net_profit", m.get("actual_sales", 0.0))
                    # Shortfall → parenthesised remaining; else the surplus amount.
                    rem_str = f"({m['remaining']:,.2f})" if m['is_shortfall'] else f"{np_amt - m['target_sales']:,.2f}"
                    writer.writerow([m["month_name"], f"{m['target_sales']:,.2f}", f"{np_amt:,.2f}", rem_str])
                writer.writerow([])
                tot_np = data.get("total_net_profit", data.get("total_actual", 0.0))
                writer.writerow(["TOTAL ANNUAL", f"{data['total_target']:,.2f}", f"{tot_np:,.2f}", f"({data['total_remaining']:,.2f})" if data['overall_shortfall'] else "Achieved"])
            prompt_file_saved(self, path, title="Sales Evaluation Exported", message="Sales evaluation report exported successfully.")
        except Exception as e:
            QMessageBox.warning(self, "Export Error", str(e))

    def _reload_kpis(self, data: dict = None):
        """Update KPI cards from pre-fetched data dict (safe to call on GUI thread)."""
        if data is None:
            data = getattr(self, "_cached_data", None)
        if data is None:
            return  # No data yet; wait for async load
        p = data.get("period", getattr(self, "_period", "All Time"))
        all_bookings = data.get("bookings", [])
        all_expenses = data.get("expenses", [])

        from datetime import datetime, date, timedelta
        today = date.today()

        def _get_date(d_str):
            # Dates arrive in several human/ISO formats depending on source;
            # try each known layout and return the first that parses (else None).
            if not d_str:
                return None
            for fmt in ("%b %d, %Y", "%Y-%m-%d", "%m/%d/%Y", "%B %d, %Y", "%Y/%m/%d"):
                try:
                    return datetime.strptime(str(d_str).strip(), fmt).date()
                except ValueError:
                    continue
            return None

        start_d, end_d, period_label = self._get_active_date_range()

        # Filter bookings for period
        filtered_b = []
        for b in all_bookings:
            b_date = _get_date(b.get("date"))
            if not b_date:
                continue
            if start_d is None or (start_d <= b_date <= end_d):
                filtered_b.append(b)

        # Filter expenses for period
        filtered_e = []
        for e in all_expenses:
            e_date = _get_date(e.get("date"))
            if not e_date:
                continue
            if start_d is None or (start_d <= e_date <= end_d):
                filtered_e.append(e)

        # Compute KPI numbers.
        # Revenue/pax count only "real" (confirmed/completed) bookings; but if the
        # period has none confirmed yet, fall back to all filtered bookings so the
        # cards aren't misleadingly blank.
        confirmed_b = [b for b in filtered_b if b.get("status", "").upper() in ("CONFIRMED", "COMPLETED")]
        target_b = confirmed_b if confirmed_b else filtered_b
        total_bookings = len(target_b)
        total_pax = sum(int(b.get("pax", 0) or 0) for b in target_b)

        from components.confirm_booking_dialog import _parse_amount
        total_revenue = sum(_parse_amount(b.get("total", 0)) for b in target_b)
        total_expenses = sum(float(e.get("amount", 0) or 0) for e in filtered_e)
        profit = total_revenue - total_expenses

        # "Unpaid"/Outstanding balance must match Billing's figure exactly -
        # both now go through repo.get_invoices_summary() (the invoices
        # table, excluding CANCELLED, correct per-invoice balance logic).
        unpaid_start = start_d.isoformat() if start_d else None
        unpaid_end = end_d.isoformat() if end_d else None
        try:
            # Authoritative outstanding figure from the invoices table (matches Billing).
            total_unpaid = repo.get_invoices_summary(unpaid_start, unpaid_end).get("total_pending", 0.0)
        except Exception:
            # Fallback: sum per-booking balances if the invoices query fails.
            total_unpaid = sum(float(b.get("balance", 0) or 0) for b in target_b)

        # Calculate today, week, and month bookings from all bookings
        start_w = today - timedelta(days=today.weekday())
        end_w = start_w + timedelta(days=6)
        today_bk = sum(1 for b in all_bookings if _get_date(b.get("date")) == today)
        week_bk = sum(1 for b in all_bookings if _get_date(b.get("date")) and start_w <= _get_date(b.get("date")) <= end_w)
        month_bk = sum(1 for b in all_bookings if _get_date(b.get("date")) and _get_date(b.get("date")).month == today.month and _get_date(b.get("date")).year == today.year)

        vals = [
            str(total_bookings),
            f"PHP {total_revenue:,.0f}",
            f"PHP {total_expenses:,.0f}",
            f"PHP {profit:,.0f}",
            f"{total_pax:,}",
            f"PHP {total_unpaid:,.0f}",
        ]
        # Categorize bookings in the current period by category
        def _classify_booking(b):
            pkg_name = b.get("package_name") or b.get("pkg_name") or ""
            occ = b.get("occasion") or b.get("bk_occasion") or ""
            notes = b.get("notes") or b.get("bk_notes") or ""
            s_notes = b.get("special_notes") or b.get("bk_special_notes") or ""
            mt = (b.get("menu_type") or b.get("bk_menu_type") or "").strip().lower()
            is_pkg_fs = bool(b.get("pkg_is_food_service") or 0)

            # 1. Food Tray (from order type / tab)
            if mt in ("food_tray", "foodtray", "food tray") or any(
                "food tray" in (x or "").lower() or "foodtray" in (x or "").lower()
                for x in (occ, pkg_name, notes, s_notes)
            ):
                return "food_tray"

            # 2. Foods and Services
            if is_pkg_fs or mt in ("food_service", "food and services", "food & services") or any(
                "food and service" in (x or "").lower() or "food & service" in (x or "").lower()
                for x in (pkg_name, occ, notes, s_notes)
            ):
                return "fs"

            # 3. Food Orders (Food Sets / Packed Meals)
            if mt in ("food_set", "foodset", "food_order") or repo._is_food_order(
                pkg_name=pkg_name, occasion=occ, notes=notes, special_notes=s_notes, menu_type=mt
            ):
                return "food"

            # 4. Events
            return "events"

        evt_cnt = sum(1 for b in target_b if _classify_booking(b) == "events")
        fo_cnt = sum(1 for b in target_b if _classify_booking(b) == "food")
        fs_cnt = sum(1 for b in target_b if _classify_booking(b) == "fs")
        ft_cnt = sum(1 for b in target_b if _classify_booking(b) == "food_tray")

        evt_lbl = f"{evt_cnt} Event" if evt_cnt == 1 else f"{evt_cnt} Events"
        fo_lbl = f"{fo_cnt} Food Order" if fo_cnt == 1 else f"{fo_cnt} Food Orders"
        fs_lbl = f"{fs_cnt} Foods and Services"
        ft_lbl = f"{ft_cnt} Food Tray" if ft_cnt == 1 else f"{ft_cnt} Food Trays"

        if total_bookings > 0:
            booking_breakdown_sub = f"{evt_lbl} • {fo_lbl} • {fs_lbl} • {ft_lbl}"
        else:
            booking_breakdown_sub = f"No bookings ({period_label})"

        subs = [
            booking_breakdown_sub,
            f"{total_bookings} Confirmed booking(s) ({period_label})" if total_bookings > 0 else f"No income for {period_label}",
            "All operational costs",
            "Revenue − Expenses",
            f"{total_pax:,} Pax booked" if total_pax > 0 else f"No guests for {period_label}",
            "Outstanding balance",
        ]
        # Patch each pre-built KPI card in place: find its value/subtitle labels
        # by objectName and update the text (cards are built once, values swap).
        for card, val, sub in zip(self._kpi_cards, vals, subs):
            lay = card.layout()
            for i in range(lay.count()):
                w = lay.itemAt(i).widget()
                if w and w.objectName() == "kpiValue":
                    w.setText(val)
                if w and w.objectName() == "subtitle":
                    w.setText(sub)
                    w.setWordWrap(True)

    def _reload_table(self, all_bookings: list = None):
        """Rebuild booking table cards from pre-fetched list (safe to call on GUI thread)."""
        # Invalidate any in-flight batched render before clearing
        self._table_render_token = getattr(self, "_table_render_token", 0) + 1
        while self.table_cards_layout.count():
            item = self.table_cards_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        # Reset pagination for the new period/reload; the populated branch re-arms it.
        self._bk_has_more = False
        self._bk_loading_more = False
        self._bk_remainder = []

        if all_bookings is None:
            if getattr(self, "_cached_data", None):
                all_bookings = self._cached_data.get("bookings", [])
            else:
                self._report_render_step()  # nothing to render; release the loader slot
                return  # Async data not ready yet

        p = getattr(self, "_period", "All Time")
        from datetime import datetime, date, timedelta
        today = date.today()

        def _get_date(d_str):
            if not d_str:
                return None
            for fmt in ("%b %d, %Y", "%Y-%m-%d", "%m/%d/%Y", "%B %d, %Y", "%Y/%m/%d"):
                try:
                    return datetime.strptime(str(d_str).strip(), fmt).date()
                except ValueError:
                    continue
            return None

        start_d, end_d, period_label = self._get_active_date_range()
        filtered_bookings = []
        for b in all_bookings:
            b_date = _get_date(b.get("date"))
            if not b_date:
                continue
            if start_d is None or (start_d <= b_date <= end_d):
                filtered_bookings.append(b)

        if not filtered_bookings:
            empty_lbl = QLabel("No booking statistics for this period.")
            empty_lbl.setObjectName("subtitle")
            empty_lbl.setAlignment(Qt.AlignCenter)
            self.table_cards_layout.addWidget(empty_lbl)
            if hasattr(self, "_bookings_scroll"):
                self._bookings_scroll.setFixedHeight(60)
            self._t_head_lbl.setText("Recent Booking Statistics")
            self._bk_rendering = False  # empty state: no batch chain will run
            self._report_render_step()  # no batches run for empty state
        else:
            total_b = len(filtered_bookings)
            # Finalize scroll height / header text upfront (depend only on count)
            if hasattr(self, "_bookings_scroll"):
                if total_b > 7:
                    # Exactly 7 rows visible with smooth scroll for remaining
                    self._bookings_scroll.setFixedHeight(455)
                    self._t_head_lbl.setText(f"Recent Booking Statistics ({total_b} records · showing 7 rows, scroll for more)")
                else:
                    self._bookings_scroll.setFixedHeight(max(60, total_b * 56 + max(0, total_b - 1) * 10))
                    self._t_head_lbl.setText(f"Recent Booking Statistics ({total_b} record{'s' if total_b != 1 else ''})")

            # Hoist per-row-invariant computation out of the loop
            self._table_accent = AccentManager().current
            # DOM pagination: render only the first page of cards now; keep the
            # remaining filtered rows in memory and append them on scroll-near-bottom.
            # Header text/count above is derived from the FULL filtered list, so it
            # stays accurate no matter how many pages are currently rendered.
            self._bk_remainder = list(filtered_bookings[self._bk_page_size:])
            self._bk_has_more = len(filtered_bookings) > self._bk_page_size
            self._bk_loading_more = False
            self._bk_rendering = True  # a batch chain is about to start filling the layout
            self._table_queue = list(filtered_bookings[:self._bk_page_size])
            self._render_table_batch(self._table_render_token)

    @staticmethod
    def _insert_card_before_stretch(layout, card):
        """Append a card, keeping it above any trailing stretch spacer.

        See the note below: never removing the spacer avoids a native Qt crash
        seen under heavy append churn.
        """
        # Insert just before a trailing stretch spacer if one exists, rather
        # than ever taking the spacer out of the layout - repeatedly
        # take()-ing and discarding a QLayoutItem was the suspected trigger
        # for a native Qt memory-reuse crash under heavy append churn.
        count = layout.count()
        if count > 0 and layout.itemAt(count - 1).widget() is None:
            layout.insertWidget(count - 1, card)
        else:
            layout.addWidget(card)

    def _render_table_batch(self, token, batch_size=15):
        """Build a batch of booking cards, then yield to the event loop."""
        if token != getattr(self, "_table_render_token", None):
            return  # a newer render superseded this one
        queue = getattr(self, "_table_queue", [])
        if not queue:
            return
        batch = queue[:batch_size]
        del queue[:batch_size]
        accent = getattr(self, "_table_accent", None) or AccentManager().current

        self.table_cards_container.setUpdatesEnabled(False)
        for b in batch:
            pax_val = int(b.get("pax", 0))
            limit_status = "LIMIT REACHED" if pax_val >= 600 else ("NEAR LIMIT" if pax_val >= 400 else "")
            card = QFrame()
            card.setObjectName("entryCard")
            card.setFixedHeight(56)
            cl = QHBoxLayout(card)
            cl.setContentsMargins(16, 8, 16, 8)
            cl.setSpacing(16)

            # Col 1: Ref & Date
            c1 = QVBoxLayout()
            c1.setSpacing(2)
            id_lbl = QLabel(b.get("id", ""))
            id_lbl.setStyleSheet(f"font-weight: 800; font-size: 13px; color: {accent};")
            d_lbl = QLabel(b.get("date", ""))
            d_lbl.setObjectName("subtitle")
            c1.addWidget(id_lbl)
            c1.addWidget(d_lbl)
            cl.addLayout(c1, 2)

            # Col 2: Client Name & Package
            c2 = QVBoxLayout()
            c2.setSpacing(2)
            client_lbl = QLabel(b.get("name", ""))
            client_lbl.setStyleSheet("font-weight: 700; font-size: 14px;")
            pkg_lbl = QLabel(f"Package: {b.get('package', '—')}")
            pkg_lbl.setObjectName("subtitle")
            c2.addWidget(client_lbl)
            c2.addWidget(pkg_lbl)
            cl.addLayout(c2, 3)

            # Col 3: Pax Badge & Status Badge
            pax_badge = create_pax_limit_badge(pax_val, limit_status)
            status_badge = create_status_badge(b.get("status", "").capitalize())
            cl.addWidget(pax_badge, alignment=Qt.AlignVCenter)
            cl.addWidget(status_badge, alignment=Qt.AlignVCenter)

            self._insert_card_before_stretch(self.table_cards_layout, card)
        self.table_cards_container.setUpdatesEnabled(True)

        if queue:
            QTimer.singleShot(0, lambda: self._render_table_batch(token, batch_size))
        else:
            self._bk_loading_more = False  # this page finished appending
            self._bk_rendering = False  # chain drained — safe to append more on scroll
            self._report_render_step()  # last batch done — release the loader slot

    def _on_bookings_scroll(self, value):
        """Trigger the next booking page when scrolled within 200px of the bottom."""
        sb = self._bookings_scroll.verticalScrollBar()
        if sb.maximum() - value < 200:  # near-bottom threshold for infinite scroll
            self._load_more_bookings()

    def _load_more_bookings(self):
        """Append the next page of booking cards from the in-memory remainder — no
        DB round-trip, since the full period-scoped list is already loaded."""
        if getattr(self, "_bk_loading_more", False) or not getattr(self, "_bk_has_more", False):
            return
        # Don't append while the initial page's own batch chain is still mutating
        # table_cards_layout — interleaving the two chains corrupts layout bookkeeping.
        if getattr(self, "_bk_rendering", False):
            return
        self._bk_loading_more = True
        more = self._bk_remainder[:self._bk_page_size]
        self._bk_remainder = self._bk_remainder[self._bk_page_size:]
        if not self._bk_remainder:
            self._bk_has_more = False
        if not more:
            self._bk_loading_more = False
            return
        # Reuse the existing batch renderer (batch_size=15) to append the new cards.
        self._bk_rendering = True  # scroll-append chain starting
        self._table_render_token = getattr(self, "_table_render_token", 0) + 1
        self._table_accent = AccentManager().current
        self._table_queue = list(more)
        self._render_table_batch(self._table_render_token)

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _kpi(self, title, val, sub, sub_color=None):
        """Build one KPI card (uppercase title, big value, subtitle) and return it.

        Value/subtitle labels carry objectNames ``kpiValue``/``subtitle`` so
        ``_reload_kpis`` can find and update them later.
        """
        card = HoverCard(self.scroll_content)
        lay  = QVBoxLayout(card)
        lay.setContentsMargins(24, 24, 24, 24)

        top   = QHBoxLayout()
        lbl_t = QLabel(title.upper(), card)
        lbl_t.setObjectName("kpiLabel")
        top.addWidget(lbl_t)
        top.addStretch()
        lay.addLayout(top)

        lbl_v = QLabel(val, card)
        lbl_v.setObjectName("kpiValue")
        lay.addWidget(lbl_v)

        lbl_s = QLabel(sub, card)
        lbl_s.setObjectName("subtitle")
        lbl_s.setWordWrap(True)
        if sub_color:
            lbl_s.setStyleSheet(f"color: {sub_color}; font-weight: 600; font-size: 12px;")
        lay.addWidget(lbl_s)
        lay.addStretch()
        return card

    @staticmethod
    def _parse_exp_date(d_str):
        if not d_str:
            return None
        from datetime import datetime, date
        if isinstance(d_str, date):
            return d_str
        if isinstance(d_str, datetime):
            return d_str.date()
        for fmt in ("%b %d, %Y", "%Y-%m-%d", "%m/%d/%Y", "%B %d, %Y", "%Y/%m/%d", "%b-%d-%Y", "%d-%b-%Y"):
            try:
                return datetime.strptime(str(d_str).strip(), fmt).date()
            except ValueError:
                continue
        return None

    def _on_exp_handler_reset(self):
        if getattr(self, "_suppress_exp_filter", False):
            return
        self._suppress_exp_filter = True
        try:
            if hasattr(self, "_exp_year_combo"):
                self._exp_year_combo.setCurrentIndex(0)
            if hasattr(self, "_exp_month_combo"):
                self._exp_month_combo.setCurrentIndex(0)
            if hasattr(self, "_exp_date_check"):
                self._exp_date_check.setChecked(False)
            if hasattr(self, "_exp_date_edit"):
                self._exp_date_edit.setDate(QDate.currentDate())
        finally:
            self._suppress_exp_filter = False
        self._apply_expense_filters()

    def _on_exp_handler_changed(self):
        if getattr(self, "_suppress_exp_filter", False):
            return
        self._apply_expense_filters()

    def _apply_expense_filters(self):
        raw_expenses = getattr(self, "_all_raw_expenses", None)
        if raw_expenses is None:
            raw_expenses = getattr(self, "_expenses", [])
            self._all_raw_expenses = list(raw_expenses)

        from datetime import date, timedelta
        today = date.today()

        is_exact = hasattr(self, "_exp_date_check") and self._exp_date_check.isChecked()
        sel_year = self._exp_year_combo.currentData() if hasattr(self, "_exp_year_combo") else None
        sel_month = self._exp_month_combo.currentData() if hasattr(self, "_exp_month_combo") else None

        filtered = []
        label = "All Time"

        if is_exact and hasattr(self, "_exp_date_edit"):
            target_d = self._exp_date_edit.date().toPython()
            for exp in raw_expenses:
                d = self._parse_exp_date(exp.get("date", ""))
                if d == target_d:
                    filtered.append(exp)
            label = target_d.strftime("%b %d, %Y")
        elif sel_year is not None or sel_month is not None:
            for exp in raw_expenses:
                d = self._parse_exp_date(exp.get("date", ""))
                if not d:
                    continue
                if sel_year is not None and d.year != sel_year:
                    continue
                if sel_month is not None and d.month != sel_month:
                    continue
                filtered.append(exp)

            if sel_year is not None and sel_month is not None:
                m_txt = self._exp_month_combo.currentText()
                label = f"{m_txt} {sel_year}"
            elif sel_month is not None:
                m_txt = self._exp_month_combo.currentText()
                label = f"{m_txt}"
            else:
                label = f"Year {sel_year}"
        else:
            start_d, end_d, period_label = self._get_active_date_range()
            label = period_label
            if start_d is None and end_d is None:
                filtered = list(raw_expenses)
            else:
                for exp in raw_expenses:
                    d = self._parse_exp_date(exp.get("date", ""))
                    if not d:
                        continue
                    if start_d <= d <= end_d:
                        filtered.append(exp)

        self._expenses = filtered
        self._exp_active_label = label
        if hasattr(self, "_exp_bd_title"):
            self._exp_bd_title.setText(f"Breakdown by Category ({label})")

        self._load_expense_breakdown(filtered, label=label)
        self._render_filtered_expenses_list(filtered)

    def _render_filtered_expenses_list(self, expenses):
        """Render the scrollable list of expense items and update totals."""
        self._exp_render_token = getattr(self, "_exp_render_token", 0) + 1
        while self.exp_cards_layout.count():
            item = self.exp_cards_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        self._exp_has_more = False
        self._exp_loading_more = False
        self._exp_remainder = []

        total_exp = sum(exp.get("amount", 0.0) for exp in expenses)

        if not expenses:
            empty_lbl = QLabel("No expenses recorded for this period.")
            empty_lbl.setObjectName("subtitle")
            empty_lbl.setAlignment(Qt.AlignCenter)
            self.exp_cards_layout.addWidget(empty_lbl)
            if hasattr(self, "_expenses_scroll"):
                self._expenses_scroll.setFixedHeight(60)
            if hasattr(self, "_exp_title"):
                self._exp_title.setText("Expenses (0 records)")
            self._exp_rendering = False
            self._report_render_step()
        else:
            total_e = len(expenses)
            if hasattr(self, "_expenses_scroll"):
                if total_e > 7:
                    self._expenses_scroll.setFixedHeight(455)
                    if hasattr(self, "_exp_title"):
                        self._exp_title.setText(f"Expenses ({total_e} records · showing 7 rows, scroll for more)")
                else:
                    self._expenses_scroll.setFixedHeight(max(60, total_e * 56 + max(0, total_e - 1) * 10))
                    if hasattr(self, "_exp_title"):
                        self._exp_title.setText(f"Expenses ({total_e} record{'s' if total_e != 1 else ''})")

            self._exp_remainder = list(expenses[self._exp_page_size:])
            self._exp_has_more = len(expenses) > self._exp_page_size
            self._exp_loading_more = False
            self._exp_rendering = True
            self._exp_queue = list(expenses[:self._exp_page_size])
            self._render_expense_batch(self._exp_render_token)

        _profit_data = getattr(self, "_profit_data_cache", [])
        total_rev = sum(r.get("revenue", 0.0) for r in _profit_data)
        net = total_rev - total_exp
        color = "#22C55E" if net >= 0 else "#EF4444"
        if hasattr(self, "_profit_lbl"):
            self._profit_lbl.setStyleSheet(f"font-size:14px;font-weight:700;color:{color};")
            self._profit_lbl.setText(
                f"Total Expenses: ₱ {total_exp:,.2f}   |   "
                f"Total Revenue (YTD): ₱ {total_rev:,.2f}   |   "
                f"Net Profit: ₱ {net:,.2f}"
            )

    def _load_expenses(self, all_exp: list = None, profit_data: list = None):
        """Rebuild expense cards from pre-fetched data (safe to call on GUI thread)."""
        if all_exp is None:
            self._report_render_step()
            return

        self._all_raw_expenses = list(all_exp)
        if profit_data is not None:
            self._profit_data_cache = list(profit_data)

        # Dynamically populate years in Year combo from data
        if hasattr(self, "_exp_year_combo"):
            years = set()
            for exp in all_exp:
                d = self._parse_exp_date(exp.get("date", ""))
                if d:
                    years.add(d.year)
            cur_yr = datetime.now().year
            years.add(cur_yr)

            cur_sel = self._exp_year_combo.currentData()
            self._suppress_exp_filter = True
            try:
                self._exp_year_combo.clear()
                self._exp_year_combo.addItem("All Years", None)
                for y in sorted(years, reverse=True):
                    self._exp_year_combo.addItem(str(y), y)
                idx = self._exp_year_combo.findData(cur_sel)
                if idx >= 0:
                    self._exp_year_combo.setCurrentIndex(idx)
                else:
                    self._exp_year_combo.setCurrentIndex(0)
            finally:
                self._suppress_exp_filter = False

        self._apply_expense_filters()

    def _load_expense_breakdown(self, expenses: list = None, label: str = None):
        """Render the 'Breakdown by Category' bar chart for the given (already
        period-filtered) expense rows. Moved verbatim from expenses_page.py -
        same nice-round-tick, peso-formatted axis and per-category colors."""
        from shiboken6 import isValid
        if not isValid(self) or not hasattr(self, "_exp_chart_holder"):
            return

        # Tear down any previously rendered chart view.
        if getattr(self, "_exp_chart_view", None) is not None:
            self._exp_chart_holder.removeWidget(self._exp_chart_view)
            self._exp_chart_view.deleteLater()
            self._exp_chart_view = None

        expenses = expenses if expenses is not None else getattr(self, "_expenses", [])
        # Aggregate the filtered rows into per-category totals.
        totals = {}
        for exp in (expenses or []):
            try:
                amt = float(exp.get("amount", 0.0) or 0.0)
            except (TypeError, ValueError):
                amt = 0.0
            if amt <= 0:
                continue
            cat = exp.get("category", "Other") or "Other"
            totals[cat] = totals.get(cat, 0.0) + amt
        breakdown = [{"category": c, "total": t} for c, t in totals.items() if t > 0]
        breakdown.sort(key=lambda r: r["total"], reverse=True)

        if hasattr(self, "_exp_bd_title"):
            lbl = label or getattr(self, "_exp_active_label", None) or getattr(self, "_period", "All Time") or "All Time"
            self._exp_bd_title.setText(f"Breakdown by Category ({lbl})")

        if not breakdown or not _CHARTS_AVAILABLE:
            if not breakdown and hasattr(self, "_exp_chart_holder"):
                no_data_lbl = QLabel("No expenses recorded for this selected period.")
                no_data_lbl.setObjectName("subtitle")
                no_data_lbl.setAlignment(Qt.AlignCenter)
                no_data_lbl.setStyleSheet("color: #9CA3AF; padding: 24px; font-size: 13px; font-style: italic;")
                self._exp_chart_holder.addWidget(no_data_lbl)
                self._exp_chart_view = no_data_lbl
            return
        self._exp_bd_title.setVisible(True)

        import math
        from PySide6.QtCharts import QChart, QChartView, QBarSeries, QBarSet, QBarCategoryAxis, QCategoryAxis
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QToolTip

        _light = not ThemeManager().is_dark()
        series = QBarSeries()
        series.setLabelsVisible(True)
        total_exp = sum(row["total"] for row in breakdown) or 1.0
        label_color = QColor("#0F172A" if _light else "#F9FAFB")
        axis_label_color = QColor("#5B6B84" if _light else "#9CA3AF")
        max_val = 0.0

        for row in breakdown:
            cat = row["category"]
            tot = row["total"]
            color_hex = _CATEGORY_COLORS.get(cat, "#94A3B8")
            bset = QBarSet(f"{cat} (₱{tot:,.0f})")
            bset.append(tot)
            bset.setColor(QColor(color_hex))
            bset.setLabelColor(label_color)
            series.append(bset)
            max_val = max(max_val, tot)

            # Closure factory: freeze this bar's category/total/color into its own
            # hover handler so all bars don't share the last iteration's values.
            def _make_hover(s=bset, c=cat, t=tot, col=color_hex):
                def _on_hover(state, _index):
                    if state:
                        pct = (t / total_exp) * 100
                        QToolTip.showText(
                            QCursor.pos(),
                            f"<b style='color:{col};'>{c}</b><br>"
                            f"Amount: <b>₱ {t:,.2f}</b><br>"
                            f"Share: <b>{pct:.1f}%</b>"
                        )
                    else:
                        QToolTip.hideText()
                return _on_hover

            bset.hovered.connect(_make_hover())

        chart = QChart()
        chart.addSeries(series)
        chart.setAnimationOptions(QChart.SeriesAnimations)
        chart.setBackgroundBrush(Qt.transparent)
        chart.setMargins(QMargins(0, 0, 0, 0))
        chart.legend().setAlignment(Qt.AlignRight)
        chart.legend().setLabelColor(axis_label_color)

        axis_x = QBarCategoryAxis()
        axis_x.append(["Expenses"])
        axis_x.setLabelsColor(axis_label_color)
        chart.addAxis(axis_x, Qt.AlignBottom)
        series.attachAxis(axis_x)

        # Same "nice round number" tick algorithm as the dashboard chart, with
        # labels built as plain f-strings (not QValueAxis.setLabelFormat) so
        # the ₱ sign always renders correctly.
        upper = max(max_val * 1.15, 1.0)  # 15% headroom above the tallest bar
        target_ticks = 5
        raw_step = upper / (target_ticks - 1)
        # Round the raw step up to a "nice" 1/2.5/5/10 × power-of-ten value so the
        # axis labels land on human-friendly numbers instead of e.g. 3271.4.
        magnitude = 10 ** int(math.floor(math.log10(max(raw_step, 1))))
        residual = raw_step / magnitude
        if residual <= 1.5:
            clean_step = 1.0 * magnitude
        elif residual <= 3.0:
            clean_step = 2.5 * magnitude
        elif residual <= 7.0:
            clean_step = 5.0 * magnitude
        else:
            clean_step = 10.0 * magnitude

        num_steps = max(1, int(math.ceil(upper / clean_step)))
        final_max = num_steps * clean_step

        # QCategoryAxis (not QValueAxis) so each tick label is a literal f-string
        # — that keeps the ₱ glyph rendering, which setLabelFormat mangles.
        axis_y = QCategoryAxis()
        axis_y.setRange(0, final_max)
        for i in range(num_steps + 1):
            val = clean_step * i
            axis_y.append(f"₱{val:,.0f}", val)
        axis_y.setLabelsColor(axis_label_color)
        chart.addAxis(axis_y, Qt.AlignLeft)
        series.attachAxis(axis_y)

        self._exp_chart_view = QChartView(chart)
        self._exp_chart_view.setRenderHint(QPainter.Antialiasing)
        self._exp_chart_view.setStyleSheet("background: transparent;")
        self._exp_chart_view.setMinimumHeight(240)
        self._exp_chart_holder.addWidget(self._exp_chart_view)

    def _render_expense_batch(self, token, batch_size=15):
        """Build a batch of expense cards, then yield to the event loop."""
        if token != getattr(self, "_exp_render_token", None):
            return  # a newer render superseded this one
        queue = getattr(self, "_exp_queue", [])
        if not queue:
            return
        batch = queue[:batch_size]
        del queue[:batch_size]

        self.exp_cards_container.setUpdatesEnabled(False)
        for exp in batch:
            card = QFrame()
            card.setObjectName("entryCard")
            card.setFixedHeight(56)
            el = QHBoxLayout(card)
            el.setContentsMargins(16, 8, 16, 8)
            el.setSpacing(14)

            c1 = QVBoxLayout()
            c1.setSpacing(2)
            d_lbl = QLabel(exp["date"])
            d_lbl.setStyleSheet("font-weight: 700; font-size: 13px;")
            cat_lbl = QLabel(f"Category: {exp['category']}")
            cat_lbl.setObjectName("subtitle")
            c1.addWidget(d_lbl)
            c1.addWidget(cat_lbl)
            el.addLayout(c1, 2)

            desc_lbl = QLabel(exp["description"])
            desc_lbl.setStyleSheet("font-size: 12px;")
            el.addWidget(desc_lbl, 3)

            amt_lbl = QLabel(f"₱ {exp['amount']:,.2f}")
            amt_lbl.setStyleSheet("font-weight: 800; font-size: 14px; color: #EF4444;")
            el.addWidget(amt_lbl, 2)

            del_btn = QPushButton()
            del_btn.setIcon(btn_icon_red("trash"))
            del_btn.setIconSize(QSize(14, 14))
            del_btn.setFixedSize(32, 32)
            del_btn.setStyleSheet("background: transparent; border: none;")
            del_btn.setCursor(Qt.PointingHandCursor)
            del_btn.setToolTip("Delete expense")
            # Bind this row's expense id into the delete handler (per-iteration).
            del_btn.clicked.connect(lambda _, eid=exp["id"]: self._delete_expense(eid))
            el.addWidget(del_btn)

            self._insert_card_before_stretch(self.exp_cards_layout, card)
        self.exp_cards_container.setUpdatesEnabled(True)

        if queue:
            QTimer.singleShot(0, lambda: self._render_expense_batch(token, batch_size))
        else:
            self._exp_loading_more = False  # this page finished appending
            self._exp_rendering = False  # chain drained — safe to append more on scroll
            self._report_render_step()  # last batch done — release the loader slot

    def _on_expenses_scroll(self, value):
        """Trigger the next expense page when scrolled within 200px of the bottom."""
        sb = self._expenses_scroll.verticalScrollBar()
        if sb.maximum() - value < 200:  # near-bottom threshold for infinite scroll
            self._load_more_expenses()

    def _load_more_expenses(self):
        """Append the next page of expense cards from the in-memory remainder — no
        DB round-trip, since the full period-scoped list is already loaded."""
        if getattr(self, "_exp_loading_more", False) or not getattr(self, "_exp_has_more", False):
            return
        # Don't append while the initial page's own batch chain is still mutating
        # exp_cards_layout — interleaving the two chains corrupts layout bookkeeping.
        if getattr(self, "_exp_rendering", False):
            return
        self._exp_loading_more = True
        more = self._exp_remainder[:self._exp_page_size]
        self._exp_remainder = self._exp_remainder[self._exp_page_size:]
        if not self._exp_remainder:
            self._exp_has_more = False
        if not more:
            self._exp_loading_more = False
            return
        # Reuse the existing batch renderer (batch_size=15) to append the new cards.
        self._exp_rendering = True  # scroll-append chain starting
        self._exp_render_token = getattr(self, "_exp_render_token", 0) + 1
        self._exp_queue = list(more)
        self._render_expense_batch(self._exp_render_token)

    def _open_add_expense(self):
        """Open the Add-Expense dialog; on accept, persist it and refresh the list."""
        from PySide6.QtWidgets import QDialog, QFormLayout, QComboBox, QLineEdit, QDialogButtonBox, QDateEdit
        from PySide6.QtCore import QDate
        dlg = QDialog(self)
        dlg.setWindowTitle("Add Expense")
        dlg.setMinimumWidth(380)
        form = QFormLayout(dlg)
        form.setSpacing(12)

        date_edit = QDateEdit(QDate.currentDate())
        date_edit.setCalendarPopup(True)
        date_edit.setDisplayFormat("MMM dd, yyyy")
        form.addRow("Date:", date_edit)

        cat_cb = QComboBox()
        for c in ["Food Cost", "Labor", "Transport", "Utilities", "Equipment", "Other"]:
            cat_cb.addItem(c)
        form.addRow("Category:", cat_cb)

        desc_edit = QLineEdit()
        desc_edit.setPlaceholderText("Description")
        form.addRow("Description:", desc_edit)

        amt_edit = QLineEdit()
        amt_edit.setPlaceholderText("0.00")
        form.addRow("Amount (₱):", amt_edit)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        form.addRow(btns)

        if dlg.exec() != QDialog.Accepted:
            return  # cancelled
        try:
            # Strip thousands separators before parsing the amount.
            amt = float(amt_edit.text().replace(",", "").strip())
        except ValueError:
            QMessageBox.warning(self, "Invalid", "Enter a valid amount.")
            return
        date_str = date_edit.date().toString("MMM dd, yyyy")
        repo.add_expense({"category": cat_cb.currentText(), "description": desc_edit.text().strip() or "—",
                          "amount": amt, "date": date_str})
        self._load_expenses()  # re-render list with the new row

    def _delete_expense(self, expense_id):
        """Delete an expense by id and re-render the expenses list."""
        repo.delete_expense(expense_id)
        self._load_expenses()

    def _build_export_menu(self):
        """Build the Export dropdown menu (PDF/Excel/CSV + activity-log exports)."""
        menu = QMenu(self)
        if not ThemeManager().is_dark():
            menu.setStyleSheet(
                "QMenu{background:#FFFFFF;border:1px solid #E2E8F0;border-radius:8px;padding:4px;}"
                "QMenu::item{color:#0F172A;padding:8px 20px;font-size:13px;border-radius:6px;}"
                "QMenu::item:selected{background:#F1F5F9;}"
            )
        else:
            menu.setStyleSheet(
                "QMenu{background:#1F2937;border:1px solid #374151;border-radius:8px;padding:4px;}"
                "QMenu::item{color:#F9FAFB;padding:8px 20px;font-size:13px;border-radius:6px;}"
                "QMenu::item:selected{background:#374151;}"
            )
        pdf_act = QAction("Export as PDF", self)
        pdf_act.triggered.connect(self._export_pdf)
        xlsx_act = QAction("Export as Excel (.xlsx)", self)
        xlsx_act.triggered.connect(self._export_excel)
        csv_act = QAction("Export as CSV", self)
        csv_act.triggered.connect(self._export_csv)
        menu.addAction(pdf_act)
        menu.addAction(xlsx_act)
        menu.addSeparator()
        menu.addAction(csv_act)
        menu.addSeparator()
        audit_pdf_act = QAction("Export Activity / Audit Log (PDF)", self)
        audit_pdf_act.triggered.connect(self._export_activity_log_pdf)
        menu.addAction(audit_pdf_act)
        audit_csv_act = QAction("Export Activity / Audit Log (CSV)", self)
        audit_csv_act.triggered.connect(self._export_activity_log_csv)
        menu.addAction(audit_csv_act)
        return menu

    def _get_export_data(self):
        """Re-query KPIs and bookings scoped to the active period, for exporting.

        Returns ``(kpis, bookings, period_label)``. Unlike the on-screen data
        (filtered in Python from a cached full set), exports re-query the DB with
        the SQL period filter so they always reflect current data.
        """
        fltr = self._period_sql_filter()
        kpis = repo.get_report_kpis(period_filter=fltr)
        bookings = repo.get_all_bookings(period_filter=fltr) or []
        _, _, period_label = self._get_active_date_range()
        return kpis, bookings, period_label

    def _grab_chart_images(self) -> list:
        """High-resolution capture of each chart card into a temp PNG: [(title, png_path)]."""
        import tempfile
        from PySide6.QtGui import QPixmap
        cards = [
            ("Income Trend",              "line_card"),
            ("Monthly Revenue",           "monthly_card"),
            ("Orders by Category",        "category_card"),
            ("Year vs Year Comparison",   "year_cmp_card"),
            ("Bookings by Occasion",      "occasion_card"),
            ("How Did You Hear About Us?", "survey_card"),
        ]
        images = []
        tmp_dir = tempfile.mkdtemp(prefix="jc_report_")
        for title, attr in cards:
            card = getattr(self, attr, None)
            if card is None or card.width() < 10:
                continue  # skip cards that don't exist or were never laid out
            try:
                # Render at 2x device pixel ratio for a crisp print-quality image.
                sz = card.size()
                w = max(10, sz.width())
                h = max(10, sz.height())
                pixmap = QPixmap(w * 2, h * 2)
                pixmap.setDevicePixelRatio(2.0)
                card.render(pixmap)
                if pixmap.isNull():
                    pixmap = card.grab()  # fallback capture path

                png = os.path.join(tmp_dir, f"{attr}.png")
                if pixmap.save(png, "PNG"):
                    images.append((title, png))
            except Exception:
                try:
                    pixmap = card.grab()
                    if not pixmap.isNull():
                        png = os.path.join(tmp_dir, f"{attr}.png")
                        if pixmap.save(png, "PNG"):
                            images.append((title, png))
                except Exception:
                    continue
        return images

    def _export_pdf(self):
        """Export a full business-report PDF (KPIs, bookings, analytics, charts)."""
        path, _ = QFileDialog.getSaveFileName(
            self, "Export PDF", "jayraldines_report.pdf", "PDF Files (*.pdf)"
        )
        if not path:
            return
        kpis, bookings, period = self._get_export_data()
        sections = _exporter.build_analytics_sections()
        chart_images = self._grab_chart_images()
        ok = _exporter.export_pdf(path, kpis, bookings, "Business Report", period,
                                  sections=sections, chart_images=chart_images)
        if ok:
            prompt_file_saved(self, path, title="Report PDF Generated", message="Business report PDF generated successfully.")
        else:
            QMessageBox.warning(self, "Export Failed",
                "PDF export failed. Make sure reportlab is installed:\npip install reportlab")

    def _export_excel(self):
        """Export the business report as an .xlsx workbook (KPIs + bookings + sections)."""
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Excel", "jayraldines_report.xlsx", "Excel Files (*.xlsx)"
        )
        if not path:
            return
        kpis, bookings, period = self._get_export_data()
        sections = _exporter.build_analytics_sections()
        ok = _exporter.export_excel(path, kpis, bookings, "Business Report", period,
                                    sections=sections)
        if ok:
            prompt_file_saved(self, path, title="Report Excel Exported", message="Business report Excel spreadsheet exported successfully.")
        else:
            QMessageBox.warning(self, "Export Failed",
                "Excel export failed. Make sure openpyxl is installed:\npip install openpyxl")

    def _export_csv(self):
        """Export the period-scoped bookings list to a flat CSV file."""
        path, _ = QFileDialog.getSaveFileName(
            self, "Export CSV", "jayraldines_report.csv", "CSV Files (*.csv)"
        )
        if not path:
            return
        fltr = self._period_sql_filter()
        rows = repo.get_all_bookings(period_filter=fltr) or []
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["ID", "Date", "Client", "Pax", "Total", "Status"])
            for b in rows:
                writer.writerow([
                    b.get("id"), b.get("date"), b.get("name"),
                    b.get("pax"), b.get("total"), b.get("status"),
                ])
        prompt_file_saved(self, path, title="Report CSV Exported", message="Report bookings CSV exported successfully.")

    def _export_activity_log_pdf(self):
        """Export the recent activity / audit log (up to 500 entries) as a PDF."""
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Activity Log PDF", "activity_audit_report.pdf", "PDF Files (*.pdf)"
        )
        if not path:
            return
        entries = repo.get_audit_log(limit=500)
        business = repo.get_business_info()
        ok = _exporter.export_daily_activity_report_pdf(path, entries, business, period_label=self._get_active_date_range()[2])
        if ok:
            prompt_file_saved(self, path, title="Activity Report Exported", message="Activity / Audit log report PDF exported successfully.")
        else:
            QMessageBox.warning(self, "Export Failed", "PDF export failed. Make sure reportlab is installed:\npip install reportlab")

    def _export_activity_log_csv(self):
        """Export the recent activity / audit log to CSV (BOM-prefixed for Excel)."""
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Activity Log CSV", "activity_audit_report.csv", "CSV Files (*.csv)"
        )
        if not path:
            return
        entries = repo.get_audit_log(limit=500)
        # utf-8-sig writes a BOM so Excel opens the ₱/unicode columns correctly.
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["Date", "Time", "User", "Action", "Details"])
            for e in entries:
                writer.writerow([e.get("date", ""), e.get("time", ""), e.get("actor", ""), e.get("action", ""), e.get("description", "")])
        prompt_file_saved(self, path, title="Activity Report Exported", message="Activity / Audit log CSV exported successfully.")