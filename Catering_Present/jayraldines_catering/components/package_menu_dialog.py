"""
Popup dialog for selecting and customizing dishes for a catering package during booking.
"""

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QFrame, QScrollArea, QCheckBox, QWidget, QLineEdit, QButtonGroup
)
from PySide6.QtCore import Qt, QTimer, QSize
import utils.repository as repo
from utils.theme import ThemeManager
from utils.icons import get_icon


def _is_light():
    try:
        return ThemeManager().current_theme == "light"
    except Exception:
        return False


class PackageMenuSelectionDialog(QDialog):
    """Modal popup dialog to select/customize dishes for a specific package during booking."""

    def __init__(self, pkg: dict, selected_names: list = None, parent=None):
        super().__init__(parent)
        self.pkg = pkg or {}
        self._pkg_id = self.pkg.get("id")
        self._pkg_name = self.pkg.get("name", "Catering Package")
        self._price = float(self.pkg.get("price_per_pax", 0))
        self._initial_selected = [s.strip().lower() for s in (selected_names or []) if s]
        self._dish_checks = []
        self._cat_sections = []       # list of (cat_name, header_lbl, [(row_w, chk, name_lower)])
        self._tab_buttons = {}        # cat_key (None for All, or cat_name) -> QPushButton
        self._active_tab_cat = None   # None => "All"
        self.confirmed_dishes = []

        self.setWindowTitle(f"Select Dishes & Menu — {self._pkg_name}")
        self.resize(740, 660)
        self.setMinimumSize(580, 500)

        light = _is_light()
        bg_color = "#FFFFFF" if light else "#0B1220"
        text_color = "#0F172A" if light else "#F8FAFC"
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {bg_color};
                color: {text_color};
            }}
        """)

        self._build_ui()

    def _build_ui(self):
        light = _is_light()
        sub_color = "#64748B" if light else "#94A3B8"
        border_col = "#E2E8F0" if light else "rgba(255, 255, 255, 0.12)"
        card_bg = "#F8FAFC" if light else "rgba(255, 255, 255, 0.03)"
        btn_bg = "#F1F5F9" if light else "rgba(255, 255, 255, 0.07)"
        btn_hover = "#E2E8F0" if light else "rgba(255, 255, 255, 0.14)"
        btn_txt = "#334155" if light else "#CBD5E1"
        chk_txt = "#1E293B" if light else "#E2E8F0"
        chk_border = "#94A3B8" if light else "#475569"
        input_bg = "#FFFFFF" if light else "rgba(255, 255, 255, 0.05)"
        input_txt = "#0F172A" if light else "#F8FAFC"

        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(22, 20, 22, 20)
        root_lay.setSpacing(12)

        # ── Header ──────────────────────────────────────────────────────────
        header = QHBoxLayout()
        header.setSpacing(12)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        t_icon = QLabel()
        t_icon.setPixmap(get_icon("utensils", color="#E11D48", size=QSize(18, 18)).pixmap(QSize(18, 18)))
        t_icon.setFixedSize(20, 20)
        t_lbl = QLabel(f"Menu Selection: {self._pkg_name}")
        t_lbl.setStyleSheet("font-size: 17px; font-weight: 800; color: #E11D48;")
        title_row.addWidget(t_icon)
        title_row.addWidget(t_lbl)
        title_row.addStretch()
        p_sub = QLabel(f"Rate: ₱{self._price:,.2f} / set · Min: 1 Set")
        p_sub.setStyleSheet(f"font-size: 12px; color: {sub_color};")
        title_col.addLayout(title_row)
        title_col.addWidget(p_sub)
        header.addLayout(title_col)
        header.addStretch()

        close_btn = QPushButton()
        close_btn.setIcon(get_icon("close", color=sub_color, size=QSize(14, 14)))
        close_btn.setIconSize(QSize(14, 14))
        close_btn.setFixedSize(28, 28)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: {btn_bg};
                color: {sub_color};
                border: 1px solid {border_col};
                border-radius: 6px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background: rgba(239, 68, 68, 0.2);
                color: #EF4444;
            }}
        """)
        close_btn.clicked.connect(self.reject)
        header.addWidget(close_btn)
        root_lay.addLayout(header)

        # ── Search Bar + Quick Action Toolbar ───────────────────────────────
        self._search_input = QLineEdit()
        self._search_input.setPlaceholderText("Search dishes across all categories...")
        self._search_input.addAction(
            get_icon("search", color=sub_color, size=QSize(15, 15)),
            QLineEdit.LeadingPosition,
        )
        self._search_input.setClearButtonEnabled(True)
        self._search_input.setFixedHeight(36)
        self._search_input.setStyleSheet(f"""
            QLineEdit {{
                background: {input_bg};
                color: {input_txt};
                border: 1px solid {border_col};
                border-radius: 8px;
                padding: 0 12px;
                font-size: 12.5px;
            }}
            QLineEdit:focus {{
                border: 1.5px solid #E11D48;
            }}
        """)
        self._search_input.textChanged.connect(self._on_search_changed)
        root_lay.addWidget(self._search_input)

        bar = QHBoxLayout()
        bar.setSpacing(8)

        self._count_lbl = QLabel("0 dishes selected")
        self._count_lbl.setStyleSheet("font-size: 12.5px; font-weight: 700; color: #10B981;")
        bar.addWidget(self._count_lbl)
        bar.addStretch()

        btn_defaults = QPushButton("  Package Defaults")
        btn_defaults.setIcon(get_icon("check", color="#10B981", size=QSize(13, 13)))
        btn_defaults.setIconSize(QSize(13, 13))
        btn_defaults.setCursor(Qt.PointingHandCursor)
        btn_defaults.setStyleSheet("""
            QPushButton {
                background: rgba(16, 185, 129, 0.12);
                color: #10B981;
                border: 1px solid rgba(16, 185, 129, 0.3);
                border-radius: 6px;
                padding: 4px 10px;
                font-size: 11.5px;
                font-weight: 600;
            }
            QPushButton:hover {
                background: rgba(16, 185, 129, 0.22);
            }
        """)
        btn_defaults.clicked.connect(self._reset_to_defaults)
        bar.addWidget(btn_defaults)

        btn_all = QPushButton("Select All")
        btn_all.setCursor(Qt.PointingHandCursor)
        btn_all.setToolTip("Select all dishes in the current tab (respecting package limits)")
        btn_all.setStyleSheet(f"""
            QPushButton {{
                background: {btn_bg};
                color: {btn_txt};
                border: 1px solid {border_col};
                border-radius: 6px;
                padding: 4px 10px;
                font-size: 11.5px;
            }}
            QPushButton:hover {{
                background: {btn_hover};
            }}
        """)
        btn_all.clicked.connect(self._select_all)
        bar.addWidget(btn_all)

        btn_clear = QPushButton("Clear All")
        btn_clear.setCursor(Qt.PointingHandCursor)
        btn_clear.setStyleSheet(f"""
            QPushButton {{
                background: {btn_bg};
                color: {btn_txt};
                border: 1px solid {border_col};
                border-radius: 6px;
                padding: 4px 10px;
                font-size: 11.5px;
            }}
            QPushButton:hover {{
                background: rgba(239, 68, 68, 0.15);
                color: #EF4444;
            }}
        """)
        btn_clear.clicked.connect(self._clear_all)
        bar.addWidget(btn_clear)

        root_lay.addLayout(bar)

        # ── Load Package Items, Buckets & Categories from DB ────────────────
        default_items = repo.get_package_items(self._pkg_id) if self._pkg_id else []
        self._default_names = {p["item_name"].strip().lower() for p in default_items if p.get("item_name")}

        self._pkg_buckets = (repo.get_package_buckets(self._pkg_id) if self._pkg_id else []) or []
        self._cat_to_bucket = {}
        self._bucket_limit_by_id = {}
        self._bucket_name_by_id = {}
        for b in self._pkg_buckets:
            self._bucket_limit_by_id[b["id"]] = int(b.get("limit") or 0)
            self._bucket_name_by_id[b["id"]] = b.get("name", "")
            for c in b.get("categories", []):
                self._cat_to_bucket[str(c).strip().lower()] = b["id"]
        buckets_active = len(self._pkg_buckets) > 0

        if default_items:
            assigned_names = {
                (p.get("item_name") or p.get("name") or "").strip().lower()
                for p in default_items
                if (p.get("item_name") or p.get("name"))
            }
            items_source = list(default_items)
            if self._initial_selected:
                avail_lookup = {
                    (it.get("item") or it.get("name") or "").strip().lower(): it
                    for it in (repo.get_available_menu_items() or [])
                }
                for sel in self._initial_selected:
                    sel_key = str(sel).strip().lower()
                    if sel_key and sel_key not in assigned_names and sel_key in avail_lookup:
                        items_source.append(avail_lookup[sel_key])
                        assigned_names.add(sel_key)
            all_items = items_source
        else:
            all_items = repo.get_available_menu_items() or []

        prechecked = {str(s).strip().lower() for s in (self._initial_selected or []) if s}

        by_cat = {}
        for itm in all_items:
            cat = itm.get("category") or "Main Course"
            if buckets_active and str(cat).strip().lower() not in self._cat_to_bucket:
                continue
            by_cat.setdefault(cat, []).append(itm)

        _cat_sort = repo.get_category_sort_map()
        sorted_cats = sorted(by_cat.keys(), key=lambda c: _cat_sort.get(str(c).strip().lower(), 999))

        # ── Horizontal Scrollable Category Tabs ─────────────────────────────
        tab_scroll = QScrollArea()
        tab_scroll.setWidgetResizable(True)
        tab_scroll.setFrameShape(QFrame.NoFrame)
        tab_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        tab_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        tab_scroll.setFixedHeight(44)
        tab_scroll.setStyleSheet(f"""
            QScrollArea {{
                background: transparent;
                border: none;
            }}
            QScrollBar:horizontal {{
                border: none;
                background: transparent;
                height: 4px;
            }}
            QScrollBar::handle:horizontal {{
                background: {border_col};
                border-radius: 2px;
            }}
        """)

        tab_bar_widget = QWidget()
        tab_bar_widget.setStyleSheet("background: transparent;")
        tab_bar_lay = QHBoxLayout(tab_bar_widget)
        tab_bar_lay.setContentsMargins(0, 0, 0, 4)
        tab_bar_lay.setSpacing(6)

        self._tab_group = QButtonGroup(self)
        self._tab_group.setExclusive(True)

        tab_pill_qss = f"""
            QPushButton {{
                background: {btn_bg};
                color: {btn_txt};
                border: 1px solid {border_col};
                border-radius: 16px;
                padding: 5px 14px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                background: {btn_hover};
            }}
            QPushButton:checked {{
                background: #E11D48;
                color: #FFFFFF;
                border-color: #E11D48;
            }}
        """

        def _make_tab_btn(label_text, cat_key):
            btn = QPushButton(label_text)
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(tab_pill_qss)
            btn.clicked.connect(lambda _=False, ck=cat_key: self._select_tab(ck))
            self._tab_group.addButton(btn)
            tab_bar_lay.addWidget(btn)
            self._tab_buttons[cat_key] = btn
            return btn

        all_btn = _make_tab_btn("All", None)
        for cat in sorted_cats:
            _make_tab_btn(cat.title(), cat)

        tab_bar_lay.addStretch()
        tab_scroll.setWidget(tab_bar_widget)
        root_lay.addWidget(tab_scroll)

        # Default to first specific category tab when there are multiple categories,
        # or "All" if there's only 0-1 categories.
        if sorted_cats:
            self._active_tab_cat = sorted_cats[0]
            self._tab_buttons[sorted_cats[0]].setChecked(True)
        else:
            self._active_tab_cat = None
            all_btn.setChecked(True)

        # ── Pinned Quota / Bucket Summary ───────────────────────────────────
        if buckets_active:
            self._bucket_summary = QLabel("")
            self._bucket_summary.setWordWrap(True)
            self._bucket_summary.setStyleSheet(
                f"font-size: 11.5px; font-weight: 700; color: #38BDF8; "
                f"background: {card_bg}; border: 1px solid {border_col}; "
                f"border-radius: 6px; padding: 6px 10px;"
            )
            root_lay.addWidget(self._bucket_summary)
        else:
            self._bucket_summary = None

        # ── Scrollable Dishes List ──────────────────────────────────────────
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet(f"""
            QScrollArea {{
                background: {card_bg};
                border: 1px solid {border_col};
                border-radius: 8px;
            }}
            QScrollBar:vertical {{
                border: none;
                background: transparent;
                width: 7px;
                border-radius: 3px;
            }}
            QScrollBar::handle:vertical {{
                background: {chk_border};
                min-height: 25px;
                border-radius: 3px;
            }}
        """)

        list_container = QWidget()
        list_container.setStyleSheet("background: transparent;")
        list_lay = QVBoxLayout(list_container)
        list_lay.setContentsMargins(16, 12, 16, 16)
        list_lay.setSpacing(4)

        for cat in sorted_cats:
            b_id = self._cat_to_bucket.get(str(cat).strip().lower()) if buckets_active else None
            hdr_txt = f"● {cat.upper()}"
            if b_id is not None:
                hdr_txt += f"  —  {self._bucket_name_by_id.get(b_id, '')} (max {self._bucket_limit_by_id.get(b_id, 0)})"
            cat_hdr = QLabel(hdr_txt)
            cat_hdr.setStyleSheet(
                "font-size: 11px; font-weight: 800; color: #E11D48; "
                "margin-top: 8px; margin-bottom: 4px; letter-spacing: 0.5px;"
            )
            list_lay.addWidget(cat_hdr)

            cat_rows = []
            for item in by_cat[cat]:
                i_name = (item.get("item") or item.get("name") or item.get("item_name") or "").strip()
                if not i_name:
                    continue

                row_w = QWidget()
                row_w.setStyleSheet("background: transparent;")
                row = QHBoxLayout(row_w)
                row.setContentsMargins(6, 4, 6, 4)
                row.setSpacing(10)

                chk = QCheckBox(i_name)
                chk.setStyleSheet(f"""
                    QCheckBox {{
                        font-size: 13px;
                        font-weight: 600;
                        color: {chk_txt};
                        spacing: 8px;
                    }}
                    QCheckBox::indicator {{
                        width: 17px;
                        height: 17px;
                        border-radius: 4px;
                        border: 1.5px solid {chk_border};
                        background: {input_bg};
                    }}
                    QCheckBox::indicator:checked {{
                        background: #E11D48;
                        border-color: #E11D48;
                    }}
                """)
                if i_name.lower() in prechecked:
                    chk.setChecked(True)

                if buckets_active:
                    chk.toggled.connect(self._make_toggle_handler(chk, item))
                else:
                    chk.toggled.connect(self._on_toggled)

                is_default = i_name.lower() in self._default_names
                badge = QLabel("Package Choice" if is_default else "")
                badge.setStyleSheet(
                    "font-size: 10px; font-weight: 700; color: #10B981; "
                    "background: rgba(16, 185, 129, 0.12); border-radius: 4px; padding: 1px 7px;"
                )
                if not is_default:
                    badge.hide()

                row.addWidget(chk)
                row.addWidget(badge)
                row.addStretch()

                self._dish_checks.append((chk, item))
                cat_rows.append((row_w, chk, i_name.lower()))
                list_lay.addWidget(row_w)

            self._cat_sections.append((cat, cat_hdr, cat_rows))

        # Empty-search state widget
        self._empty_state = QWidget()
        empty_lay = QVBoxLayout(self._empty_state)
        empty_lay.setContentsMargins(20, 40, 20, 40)
        empty_lay.setSpacing(10)
        empty_lay.setAlignment(Qt.AlignCenter)

        self._empty_lbl = QLabel("No dishes match your search.")
        self._empty_lbl.setAlignment(Qt.AlignCenter)
        self._empty_lbl.setStyleSheet(f"font-size: 13px; color: {sub_color}; font-weight: 600;")
        empty_lay.addWidget(self._empty_lbl)

        clear_search_btn = QPushButton("Clear search")
        clear_search_btn.setCursor(Qt.PointingHandCursor)
        clear_search_btn.setFixedWidth(120)
        clear_search_btn.setStyleSheet(f"""
            QPushButton {{
                background: {btn_bg};
                color: {btn_txt};
                border: 1px solid {border_col};
                border-radius: 6px;
                padding: 5px 12px;
                font-size: 12px;
            }}
            QPushButton:hover {{
                background: {btn_hover};
            }}
        """)
        clear_search_btn.clicked.connect(lambda: self._search_input.clear())
        empty_lay.addWidget(clear_search_btn, alignment=Qt.AlignCenter)
        self._empty_state.hide()
        list_lay.addWidget(self._empty_state)

        list_lay.addStretch()
        scroll.setWidget(list_container)
        root_lay.addWidget(scroll, 1)

        # ── Bottom Action Buttons ───────────────────────────────────────────
        bottom_bar = QHBoxLayout()
        bottom_bar.setSpacing(10)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setFixedHeight(38)
        cancel_btn.setCursor(Qt.PointingHandCursor)
        cancel_btn.setStyleSheet(f"""
            QPushButton {{
                background: {btn_bg};
                color: {btn_txt};
                border: 1px solid {border_col};
                border-radius: 6px;
                padding: 0 16px;
                font-weight: 600;
                font-size: 12px;
            }}
            QPushButton:hover {{
                background: {btn_hover};
            }}
        """)
        cancel_btn.clicked.connect(self.reject)
        bottom_bar.addWidget(cancel_btn)

        bottom_bar.addStretch()

        apply_btn = QPushButton("  Confirm & Apply Dishes")
        apply_btn.setFixedHeight(38)
        apply_btn.setCursor(Qt.PointingHandCursor)
        apply_btn.setStyleSheet("""
            QPushButton {
                background: #E11D48;
                color: #FFFFFF;
                border: 1px solid #BE123C;
                border-radius: 6px;
                padding: 0 20px;
                font-weight: 700;
                font-size: 12.5px;
            }
            QPushButton:hover {
                background: #BE123C;
            }
        """)
        apply_btn.clicked.connect(self._apply_and_close)
        bottom_bar.addWidget(apply_btn)

        root_lay.addLayout(bottom_bar)

        self._apply_filter_and_tab()
        self._on_toggled()

    def _select_tab(self, cat_key):
        self._active_tab_cat = cat_key
        self._apply_filter_and_tab()

    def _on_search_changed(self, _text):
        self._apply_filter_and_tab()

    def _apply_filter_and_tab(self):
        query = self._search_input.text().strip().lower() if hasattr(self, "_search_input") else ""
        searching = bool(query)
        total_visible = 0

        for cat, cat_hdr, cat_rows in self._cat_sections:
            # When searching, look across ALL categories; otherwise restrict to active tab (unless "All" is active).
            in_tab = searching or (self._active_tab_cat is None) or (cat == self._active_tab_cat)
            if not in_tab:
                cat_hdr.hide()
                for row_w, _, _ in cat_rows:
                    row_w.hide()
                continue

            cat_visible = 0
            for row_w, _, name_lower in cat_rows:
                matches = (not searching) or (query in name_lower)
                row_w.setVisible(matches)
                if matches:
                    cat_visible += 1

            cat_hdr.setVisible(cat_visible > 0)
            total_visible += cat_visible

        if hasattr(self, "_empty_state"):
            if total_visible == 0 and searching:
                self._empty_lbl.setText(f'No dishes match "{self._search_input.text().strip()}".')
                self._empty_state.show()
            elif total_visible == 0:
                self._empty_lbl.setText("No dishes available in this category.")
                self._empty_state.show()
            else:
                self._empty_state.hide()

    def _update_tab_counts(self):
        total_checked = sum(1 for chk, _ in self._dish_checks if chk.isChecked())
        all_btn = self._tab_buttons.get(None)
        if all_btn:
            all_btn.setText(f"All ({total_checked})" if total_checked else "All")

        for cat, _, cat_rows in self._cat_sections:
            btn = self._tab_buttons.get(cat)
            if not btn:
                continue
            cnt = sum(1 for _, chk, _ in cat_rows if chk.isChecked())
            label = cat.title()
            btn.setText(f"{label} ({cnt})" if cnt else label)

    def _on_toggled(self):
        cnt = sum(1 for chk, _ in self._dish_checks if chk.isChecked())
        self._count_lbl.setText(f"{cnt} dish{'es' if cnt != 1 else ''} selected")
        self._update_bucket_counters()
        self._update_tab_counts()

    # ---- Selection bucket enforcement (dish/dessert quotas) ----
    def _bucket_for_item(self, item):
        cat = (item.get("category") or "").strip().lower()
        return getattr(self, "_cat_to_bucket", {}).get(cat)

    def _count_checked_in_bucket(self, bid):
        n = 0
        for chk, itm in self._dish_checks:
            if chk.isChecked() and self._bucket_for_item(itm) == bid:
                n += 1
        return n

    def _update_bucket_counters(self):
        lbl = getattr(self, "_bucket_summary", None)
        if not lbl:
            return
        parts = []
        for b in getattr(self, "_pkg_buckets", []) or []:
            used = self._count_checked_in_bucket(b["id"])
            parts.append(f"{b.get('name', '')} {used}/{b.get('limit', 0)}")
        lbl.setText("   •   ".join(parts))
        light = _is_light()
        card_bg = "#F8FAFC" if light else "rgba(255, 255, 255, 0.03)"
        border_col = "#E2E8F0" if light else "rgba(255, 255, 255, 0.12)"
        lbl.setStyleSheet(
            f"font-size: 11.5px; font-weight: 700; color: #38BDF8; "
            f"background: {card_bg}; border: 1px solid {border_col}; "
            f"border-radius: 6px; padding: 6px 10px;"
        )

    def _flash_bucket_limit(self, bid, limit):
        name = getattr(self, "_bucket_name_by_id", {}).get(bid, "This group")
        lbl = getattr(self, "_bucket_summary", None)
        if lbl:
            lbl.setText(f"{name}: max {limit} — remove one to pick another.")
            lbl.setStyleSheet(
                "font-size: 11.5px; font-weight: 700; color: #F59E0B; "
                "background: rgba(245, 158, 11, 0.10); border: 1px solid rgba(245, 158, 11, 0.35); "
                "border-radius: 6px; padding: 6px 10px;"
            )
            QTimer.singleShot(1800, self._update_bucket_counters)

    def _make_toggle_handler(self, chk, item):
        def _handler(checked=False):
            if checked:
                bid = self._bucket_for_item(item)
                if bid is not None:
                    limit = getattr(self, "_bucket_limit_by_id", {}).get(bid, 0)
                    if self._count_checked_in_bucket(bid) > limit:
                        chk.blockSignals(True)
                        chk.setChecked(False)
                        chk.blockSignals(False)
                        self._flash_bucket_limit(bid, limit)
                        return
            self._on_toggled()
        return _handler

    def _reset_to_defaults(self):
        for chk, itm in self._dish_checks:
            name = (itm.get("item") or itm.get("name") or itm.get("item_name") or "").strip().lower()
            chk.blockSignals(True)
            chk.setChecked(name in self._default_names)
            chk.blockSignals(False)
        self._on_toggled()

    def _select_all(self):
        # Apply to currently visible rows when a specific tab/search is active,
        # while still respecting bucket caps across all selected items.
        target_checks = []
        query = self._search_input.text().strip().lower() if hasattr(self, "_search_input") else ""
        if query or self._active_tab_cat is not None:
            for cat, _, cat_rows in self._cat_sections:
                if not query and cat != self._active_tab_cat:
                    continue
                for _, chk, name_lower in cat_rows:
                    if not query or query in name_lower:
                        target_checks.append(chk)
        else:
            target_checks = [chk for chk, _ in self._dish_checks]

        target_set = set(target_checks)

        if getattr(self, "_pkg_buckets", None):
            # Seed counts with already-checked items outside target_set
            counts = {}
            for chk, itm in self._dish_checks:
                if chk not in target_set and chk.isChecked():
                    bid = self._bucket_for_item(itm)
                    if bid is not None:
                        counts[bid] = counts.get(bid, 0) + 1

            for chk, itm in self._dish_checks:
                if chk not in target_set:
                    continue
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
            self._on_toggled()
            return

        for chk in target_checks:
            chk.blockSignals(True)
            chk.setChecked(True)
            chk.blockSignals(False)
        self._on_toggled()

    def _clear_all(self):
        for chk, _ in self._dish_checks:
            chk.blockSignals(True)
            chk.setChecked(False)
            chk.blockSignals(False)
        self._on_toggled()

    def _apply_and_close(self):
        self.confirmed_dishes = [
            (itm.get("item") or itm.get("name") or itm.get("item_name") or "").strip()
            for chk, itm in self._dish_checks
            if chk.isChecked() and (itm.get("item") or itm.get("name") or itm.get("item_name"))
        ]
        self.accept()

    def get_selected_dishes(self) -> list[str]:
        return self.confirmed_dishes
