"""
ui/menu_page.py — Menu & Packages management screen for the Jayraldine's
Catering desktop app (PySide6/Qt).

This module provides the "Menu" page and all the modal dialogs used to
maintain the catering menu. It has two top-level responsibilities:

1. Dialogs (QDialog subclasses) for creating/editing data:
   - MenuItemDialog        : add/edit a single dish (with photo upload).
   - AddMenuItemDialog     : a slimmer add-only dish dialog (no image).
   - QuickAddDishDialog    : create a dish on the fly and persist it immediately.
   - PackageDialog         : add/edit a catering package (photo, price/pax,
                             min pax, included menu items, and "selection
                             buckets" that cap how many items a customer can
                             pick per category).
   - PackageItemsPickerDialog : modal dish picker used inside PackageDialog.
   - AddMultipleMenuItemsDialog / AddMultiplePackagesDialog : spreadsheet-style
                             bulk entry grids.

2. MenuPage (QWidget) — the page itself, with a "Menu Items" tab and a
   "Packages" tab. Key concerns handled here:
   - Lazy, paginated, batched card rendering (to keep the UI responsive with
     large lists), mirroring the approach in billing_page.py.
   - Coalescing of overlapping reloads and deferral of reloads while the user
     is actively searching.
   - Role/permission-aware UI (create/edit/delete gated via SessionManager).
   - Multi-select + batch delete for both items and packages.
   - CSV export / import and Excel template download.

Image handling: uploaded images are copied under assets/images/<subfolder>/
and stored as relative paths in the shared DB. Because the DB is shared across
LAN clients, an image saved on one machine may not exist locally on another;
helpers here transparently fetch such images from the LAN sync server and
cache them to disk (see _fetch_and_cache_remote_image / load_item_pixmap).
"""

import os
import shutil
import time
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QFrame, QTableWidget, QTableWidgetItem, QHeaderView,
    QDialog, QFormLayout, QComboBox, QLineEdit, QDoubleSpinBox,
    QTabWidget, QTextEdit, QMessageBox, QScrollArea, QSpinBox,
    QCheckBox, QSizePolicy, QGridLayout, QFileDialog
)
from PySide6.QtCore import Qt, QSize, QTimer
from PySide6.QtGui import QColor, QFont, QPixmap

from utils.icons import btn_icon_primary, btn_icon_secondary, btn_icon_red, get_icon
from components.dialogs import confirm, success, prompt_file_saved
from utils.animations import animate_dialog_open
from utils.theme import ThemeManager
from utils.text_highlight import highlight_html
from components.loading_overlay import LoadingOverlay
import utils.menu_store as menu_store
import utils.repository as repo
from utils.data_loader import run_async

# Fixed choice lists used to populate combo boxes across the dialogs. Unlike
# menu categories (which are user-editable via Settings, see _get_categories),
# these package tiers and availability statuses are hardcoded.
_PACKAGES   = ["Budget", "Standard", "Premium", "Custom"]
_STATUSES   = ["Available", "Unavailable", "Out of Stock", "Seasonal"]


def _get_categories() -> list[str]:
    """Menu item categories, editable in Settings > Menu Categories instead
    of being a fixed hardcoded list - user can now add/rename/delete them."""
    try:
        cats = repo.get_all_menu_categories()
        if cats:
            return cats
    except Exception:
        pass
    return ["Main Course", "Noodles", "Soup", "Vegetables", "Dessert", "Drinks", "Bread", "Other"]


def save_uploaded_image(file_path: str, subfolder: str = "menu") -> str:
    """Copies an image into assets/images/<subfolder>/ and returns the relative path.

    Params:
        file_path: absolute (or already-relative) path to the source image the
            user picked. An empty string or a non-existent path is returned
            unchanged (nothing to copy).
        subfolder: bucket under assets/images/ to copy into (e.g. "menu",
            "packages"); also used as the copied file's name prefix.

    Returns the project-relative, forward-slash path to store in the DB, or the
    original path on failure. Relative (forward-slash) paths keep the DB
    portable across machines/OSes.
    """
    if not file_path:
        return ""
    if not os.path.exists(file_path):
        return file_path

    # Resolve the project root (this file lives in ui/, so go up two levels).
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    target_dir = os.path.join(base_dir, "assets", "images", subfolder)
    os.makedirs(target_dir, exist_ok=True)

    # If the file already lives inside the project tree, don't re-copy it —
    # just store its existing relative path. (rel starting with ".." means the
    # file is outside the project and does need to be copied in.)
    try:
        rel = os.path.relpath(file_path, base_dir)
        if not rel.startswith(".."):
            return rel.replace("\\", "/")
    except Exception:
        pass

    # Generate a collision-proof filename using a millisecond timestamp so two
    # uploads in the same second don't overwrite each other.
    ext = os.path.splitext(file_path)[1].lower() or ".png"
    clean_name = f"{subfolder}_{int(time.time() * 1000)}{ext}"
    target_path = os.path.join(target_dir, clean_name)
    try:
        shutil.copy2(file_path, target_path)
        return os.path.join("assets", "images", subfolder, clean_name).replace("\\", "/")
    except Exception as exc:
        print(f"[menu_page] Failed to copy uploaded image: {exc}")
        return file_path


def _fetch_and_cache_remote_image(rel_path: str, local_target: str) -> bytes | None:
    """Fetches image bytes from the LAN sync server for an image that was
    uploaded/saved on a different machine (e.g. tablet or another desktop
    client) and therefore doesn't exist on this machine's disk yet, even
    though the shared DB already has its relative path. Caches the bytes
    locally so future loads don't need the network.

    Params:
        rel_path: project-relative image path stored in the DB.
        local_target: absolute path where the fetched bytes should be cached.

    Returns the raw image bytes, or None if there's no sync server configured
    or the download failed. Caching failures are swallowed (best-effort).
    """
    try:
        from utils.client_sync import get_server_url
        server_url = get_server_url()
    except Exception:
        server_url = None
    if not server_url:
        return None

    try:
        import urllib.request
        import urllib.parse
        url = f"{server_url}/api/images/download?path={urllib.parse.quote(rel_path)}"
        with urllib.request.urlopen(url, timeout=4) as resp:
            data = resp.read()
    except Exception as exc:
        print(f"[menu_page] Failed to fetch remote image {rel_path}: {exc}")
        return None

    if data:
        try:
            os.makedirs(os.path.dirname(local_target), exist_ok=True)
            with open(local_target, "wb") as f:
                f.write(data)
        except Exception:
            pass
    return data


def load_item_pixmap(image_path: str, size: int = 48) -> QPixmap:
    """Loads a QPixmap from a relative or absolute image path, scaled to `size`.

    Resolves relative paths against the project root, and if the file isn't on
    this machine's disk falls back to fetching it from the LAN sync server
    (see _fetch_and_cache_remote_image). Returns an empty QPixmap if the image
    can't be found or decoded. Scaling uses KeepAspectRatioByExpanding so the
    thumbnail fully fills the target square.
    """
    if not image_path:
        return QPixmap()
    full_path = image_path
    if not os.path.isabs(full_path):
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        full_path = os.path.join(base_dir, image_path)
    if os.path.exists(full_path):
        pm = QPixmap(full_path)
        if not pm.isNull():
            return pm.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        return QPixmap()

    # File not present locally — try the LAN server (another client may have
    # uploaded it) and decode the returned bytes in memory.
    data = _fetch_and_cache_remote_image(image_path, full_path)
    if data:
        pm = QPixmap()
        if pm.loadFromData(data):
            return pm.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    return QPixmap()


class MenuItemDialog(QDialog):
    """Add/Edit dialog for a single menu item (dish), redesigned to mirror the
    modern two-column PackageDialog layout with prominent photo preview on the left
    and clean structured fields on the right.
    """
    def __init__(self, parent=None, item_data=None):
        super().__init__(parent)
        self._edit_mode = item_data is not None
        self._item_data = item_data or {}
        self._image_path = self._item_data.get("image", "") or ""
        self.setWindowTitle("Edit Menu Item" if self._edit_mode else "Add Menu Item")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)

        from PySide6.QtWidgets import QApplication
        screen = QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            target_w = min(860, max(750, int(avail.width() * 0.72)))
            target_h = min(620, max(500, int(avail.height() * 0.70)))
            self.resize(target_w, target_h)
            self.setMinimumSize(min(720, target_w), min(480, target_h))
            self.setMaximumSize(avail.width(), avail.height())
        else:
            self.resize(840, 560)
            self.setMinimumSize(720, 480)

        self._result = None
        self._build_ui()

    def showEvent(self, event):
        """Runs the open animation (fade/scale) and centers the dialog on first show."""
        super().showEvent(event)
        animate_dialog_open(self, duration=240, auto_center=True)

    def _build_ui(self):
        """Constructs the two-column layout: left = large photo preview + thumbnail
        action strip; right = organized form fields and Save/Cancel buttons."""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)

        container = QFrame()
        container.setObjectName("card")
        lay = QVBoxLayout(container)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)

        # Header
        header = QHBoxLayout()
        v_title = QVBoxLayout()
        v_title.setSpacing(2)
        title = QLabel("Edit Menu Item" if self._edit_mode else "Add Menu Item")
        title.setObjectName("h3")
        sub = QLabel("Configure dish details, category, pricing, and photo.")
        sub.setStyleSheet("color: #94A3B8; font-size: 11.5px;")
        v_title.addWidget(title)
        v_title.addWidget(sub)
        header.addLayout(v_title)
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

        _is_light = not ThemeManager().is_dark()
        _fld_lbl = "color: #374151; font-size: 12px; font-weight: 700;" if _is_light \
                   else "color: #E5E7EB; font-size: 12px; font-weight: 700;"

        # ================= Two-column content ==================
        content = QHBoxLayout()
        content.setSpacing(22)

        # ---------- LEFT: Dish Photo Preview + Thumbnail Action Strip ----------
        left_w = QWidget()
        left_w.setFixedWidth(360)
        left = QVBoxLayout(left_w)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(10)

        _ph_border = "#E2E8F0" if _is_light else "#334155"
        self._img_holder = QFrame()
        self._img_holder.setObjectName("card")
        self._img_holder.setStyleSheet(
            f"#card {{ border: 1px solid {_ph_border}; border-radius: 12px; "
            f"background: {'#F1F5F9' if _is_light else '#0B1220'}; }}"
        )
        self._img_holder.setMinimumHeight(300)
        self._img_holder.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        holder_lay = QVBoxLayout(self._img_holder)
        holder_lay.setContentsMargins(0, 0, 0, 0)

        self.img_preview = QLabel()
        self.img_preview.setAlignment(Qt.AlignCenter)
        self.img_preview.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.img_preview.setStyleSheet("border: none; background: transparent; color: #64748B; font-size: 13px;")
        holder_lay.addWidget(self.img_preview)

        # Floating chip overlaid on the image (top-left)
        self._img_chip = QLabel("🍽  Dish Photo", self._img_holder)
        self._img_chip.setStyleSheet(
            "background: rgba(15,23,42,0.78); color: #F8FAFC; font-size: 12px; "
            "font-weight: 600; padding: 6px 12px; border-radius: 8px;"
        )
        self._img_chip.move(14, 14)
        self._img_chip.adjustSize()
        self._img_chip.raise_()

        left.addWidget(self._img_holder, 1)

        # Thumbnail strip: current photo + Upload tile + Remove button
        thumb_row = QHBoxLayout()
        thumb_row.setSpacing(8)

        self._thumb_lbl = QLabel()
        self._thumb_lbl.setFixedSize(96, 72)
        self._thumb_lbl.setAlignment(Qt.AlignCenter)
        self._thumb_lbl.setStyleSheet(
            f"border: 2px solid #2563EB; border-radius: 8px; background: {'#F1F5F9' if _is_light else '#0B1220'};"
        )
        thumb_row.addWidget(self._thumb_lbl)

        upload_tile = QPushButton("＋\nUpload\nImage")
        upload_tile.setFixedSize(96, 72)
        upload_tile.setCursor(Qt.PointingHandCursor)
        upload_tile.setStyleSheet(
            f"QPushButton {{ border: 1.5px dashed {'#94A3B8' if _is_light else '#475569'}; "
            f"border-radius: 8px; color: {'#475569' if _is_light else '#94A3B8'}; font-size: 11px; "
            f"background: transparent; }} QPushButton:hover {{ border-color: #2563EB; color: #2563EB; }}"
        )
        upload_tile.clicked.connect(self._browse_image)
        thumb_row.addWidget(upload_tile)

        self.remove_img_btn = QPushButton("Remove")
        self.remove_img_btn.setCursor(Qt.PointingHandCursor)
        self.remove_img_btn.setStyleSheet("background: transparent; border: none; color: #EF4444; font-size: 11px; font-weight: 600;")
        self.remove_img_btn.clicked.connect(self._remove_image)
        thumb_row.addWidget(self.remove_img_btn)
        thumb_row.addStretch()
        left.addLayout(thumb_row)

        content.addWidget(left_w)

        # ---------- RIGHT: Structured Form Fields ----------
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(12)

        _nm_lbl = QLabel("Item / Dish Name *")
        _nm_lbl.setStyleSheet(_fld_lbl)
        right.addWidget(_nm_lbl)
        self.item_field = QLineEdit()
        self.item_field.setPlaceholderText("e.g. Special Pork Humba, Beef Caldereta...")
        self.item_field.setMinimumHeight(38)
        if self._edit_mode:
            self.item_field.setText(self._item_data.get("item", ""))
        right.addWidget(self.item_field)

        # Row: Category & Package tier
        cat_pkg_row = QHBoxLayout()
        cat_pkg_row.setSpacing(14)

        cat_col = QVBoxLayout()
        cat_col.setSpacing(4)
        _cat_lbl = QLabel("Category *")
        _cat_lbl.setStyleSheet(_fld_lbl)
        cat_col.addWidget(_cat_lbl)
        self.cat_field = QComboBox()
        self.cat_field.addItems(_get_categories())
        self.cat_field.setMinimumHeight(38)
        if self._edit_mode:
            idx = self.cat_field.findText(self._item_data.get("category", ""))
            if idx >= 0:
                self.cat_field.setCurrentIndex(idx)
        cat_col.addWidget(self.cat_field)
        cat_pkg_row.addLayout(cat_col, 1)

        pkg_col = QVBoxLayout()
        pkg_col.setSpacing(4)
        _pkg_lbl = QLabel("Package Tier")
        _pkg_lbl.setStyleSheet(_fld_lbl)
        pkg_col.addWidget(_pkg_lbl)
        self.pkg_field = QComboBox()
        self.pkg_field.addItems(_PACKAGES)
        self.pkg_field.setMinimumHeight(38)
        if self._edit_mode:
            idx = self.pkg_field.findText(self._item_data.get("package", ""))
            if idx >= 0:
                self.pkg_field.setCurrentIndex(idx)
        pkg_col.addWidget(self.pkg_field)
        cat_pkg_row.addLayout(pkg_col, 1)
        right.addLayout(cat_pkg_row)

        # Row: Price & Status
        pr_st_row = QHBoxLayout()
        pr_st_row.setSpacing(14)

        price_col = QVBoxLayout()
        price_col.setSpacing(4)
        _pr_lbl = QLabel("Price (₱) *")
        _pr_lbl.setStyleSheet(_fld_lbl)
        price_col.addWidget(_pr_lbl)
        self.price_field = QDoubleSpinBox()
        self.price_field.setPrefix("₱ ")
        self.price_field.setRange(0.00, 9999999.00)
        self.price_field.setDecimals(2)
        self.price_field.setSingleStep(50)
        self.price_field.setMinimumHeight(38)
        if self._edit_mode:
            self.price_field.setValue(float(self._item_data.get("price", 0)))
        price_col.addWidget(self.price_field)
        pr_st_row.addLayout(price_col, 1)

        status_col = QVBoxLayout()
        status_col.setSpacing(4)
        _st_lbl = QLabel("Availability Status")
        _st_lbl.setStyleSheet(_fld_lbl)
        status_col.addWidget(_st_lbl)
        self.status_field = QComboBox()
        self.status_field.addItems(_STATUSES)
        self.status_field.setMinimumHeight(38)
        if self._edit_mode:
            idx = self.status_field.findText(self._item_data.get("status", "Available"))
            if idx >= 0:
                self.status_field.setCurrentIndex(idx)
        status_col.addWidget(self.status_field)
        pr_st_row.addLayout(status_col, 1)
        right.addLayout(pr_st_row)

        # Description
        _ds_lbl = QLabel("Description / Inclusions")
        _ds_lbl.setStyleSheet(_fld_lbl)
        right.addWidget(_ds_lbl)
        self.desc_field = QTextEdit()
        self.desc_field.setPlaceholderText("Short description, taste profile, dietary notes, or preparation details...")
        self.desc_field.setMinimumHeight(100)
        if self._edit_mode:
            self.desc_field.setPlainText(self._item_data.get("description", ""))
        right.addWidget(self.desc_field, 1)

        self._err = QLabel("")
        self._err.setStyleSheet("color: #E11D48; font-size: 12px; font-weight: 600;")
        self._err.hide()
        right.addWidget(self._err)

        content.addLayout(right, 1)
        lay.addLayout(content, 1)

        # Footer Buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setObjectName("secondaryButton")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        label = "  Save Changes" if self._edit_mode else "  Save Menu Item"
        save = QPushButton(label)
        save.setObjectName("primaryButton")
        save.setIcon(btn_icon_primary("check"))
        save.setIconSize(QSize(15, 15))
        save.setCursor(Qt.PointingHandCursor)
        save.clicked.connect(self._save)
        btn_row.addWidget(cancel)
        btn_row.addWidget(save)
        lay.addLayout(btn_row)

        outer.addWidget(container)
        self._update_preview()

    def _raw_pixmap(self) -> QPixmap:
        p = (self._image_path or "").strip()
        if not p:
            return QPixmap()
        full = p
        if not os.path.isabs(full):
            base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            full = os.path.join(base, p)
        if os.path.exists(full):
            pm = QPixmap(full)
            if not pm.isNull():
                return pm
        data = _fetch_and_cache_remote_image(p, full)
        if data:
            pm = QPixmap()
            if pm.loadFromData(data):
                return pm
        return QPixmap()

    def _update_preview(self):
        """Rescales and shows the dish photo across the big holder and the
        small thumbnail, or shows an empty-state prompt; also toggles the Remove button."""
        pm = self._raw_pixmap()
        has_img = not pm.isNull()

        holder = getattr(self, "_img_holder", None)
        tw = holder.width() - 4 if holder and holder.width() > 20 else 350
        th = holder.height() - 4 if holder and holder.height() > 20 else 300
        if has_img:
            self.img_preview.setPixmap(pm.scaled(max(tw, 40), max(th, 40),
                                                 Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.img_preview.setText("")
        else:
            self.img_preview.setPixmap(QPixmap())
            self.img_preview.setText("No dish photo yet\nClick “Upload Image” below")

        if hasattr(self, "_thumb_lbl"):
            if has_img:
                self._thumb_lbl.setPixmap(pm.scaled(96, 72, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
                self._thumb_lbl.setText("")
                self._thumb_lbl.show()
            else:
                self._thumb_lbl.setPixmap(QPixmap())
                self._thumb_lbl.hide()
        if hasattr(self, "remove_img_btn"):
            self.remove_img_btn.setVisible(has_img)
        if hasattr(self, "_img_chip"):
            self._img_chip.raise_()

    def resizeEvent(self, event):
        """Re-fit the dish photo preview whenever the dialog is resized."""
        super().resizeEvent(event)
        try:
            self._update_preview()
        except Exception:
            pass

    def _browse_image(self):
        """Opens a file picker and stores the chosen image path."""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Dish Image",
            "",
            "Image Files (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        if file_path:
            self._image_path = file_path
            self._update_preview()

    def _remove_image(self):
        """Clears the selected image and refreshes the preview to placeholder."""
        self._image_path = ""
        self._update_preview()

    def _save(self):
        """Validates required name, copies image to assets/images/menu/, and stores result dict."""
        name = self.item_field.text().strip()
        if not name:
            self._err.setText("Item name is required.")
            self._err.show()
            self.item_field.setStyleSheet("border: 1px solid #E11D48;")
            return
        desc = self.desc_field.toPlainText().strip() if hasattr(self.desc_field, "toPlainText") else self.desc_field.text().strip()
        saved_img = save_uploaded_image(self._image_path, "menu") if self._image_path else ""
        self._result = {
            "item":        name,
            "description": desc,
            "category":    self.cat_field.currentText(),
            "package":     self.pkg_field.currentText(),
            "price":       self.price_field.value(),
            "status":      self.status_field.currentText(),
            "image":       saved_img,
        }
        self.accept()

    def get_result(self):
        """Returns the collected item dict after Accept, or None if cancelled."""
        return self._result


class AddMenuItemDialog(MenuItemDialog):
    """Add-only dialog for a menu item, sharing the modern 2-column layout of MenuItemDialog."""
    def __init__(self, parent=None):
        super().__init__(parent, item_data=None)


class QuickAddDishDialog(QDialog):
    """Compact dialog to create a brand-new dish and persist it immediately.

    Unlike the other dialogs, this one writes to the DB itself (repo.add_menu_item)
    inside _save so the newly created dish gets an id and can be selected right
    away — it's launched from PackageItemsPickerDialog's "+ New Dish" button.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add New Dish to Menu")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.resize(440, 340)
        self._result = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(22, 20, 22, 20)
        lay.setSpacing(14)

        h_row = QHBoxLayout()
        title = QLabel("Add New Dish")
        title.setObjectName("h3")
        h_row.addWidget(title)
        h_row.addStretch()
        c_btn = QPushButton()
        c_btn.setIcon(get_icon("close", color="#9CA3AF", size=QSize(14, 14)))
        c_btn.setFixedSize(26, 26)
        c_btn.setStyleSheet("background: transparent; border: none;")
        c_btn.clicked.connect(self.reject)
        h_row.addWidget(c_btn)
        lay.addLayout(h_row)

        div = QFrame()
        div.setObjectName("divider")
        div.setFixedHeight(1)
        lay.addWidget(div)

        form = QFormLayout()
        form.setSpacing(10)
        self.f_name = QLineEdit()
        self.f_name.setPlaceholderText("e.g. Garlic Butter Shrimp")
        form.addRow("Dish Name *", self.f_name)

        self.f_cat = QComboBox()
        self.f_cat.addItems(["Beef", "Pork", "Chicken", "Seafood", "Pasta / Noodles", "Vegetables", "Dessert", "Beverage", "Rice", "Appetizer", "Other"])
        form.addRow("Category", self.f_cat)

        self.f_price = QDoubleSpinBox()
        self.f_price.setPrefix("₱ ")
        self.f_price.setRange(0, 999999)
        self.f_price.setDecimals(2)
        self.f_price.setValue(350.0)
        form.addRow("Base Price", self.f_price)

        lay.addLayout(form)

        self.err_lbl = QLabel()
        self.err_lbl.setStyleSheet("color: #E11D48; font-size: 11px;")
        self.err_lbl.hide()
        lay.addWidget(self.err_lbl)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setObjectName("secondaryButton")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save & Include")
        save.setObjectName("primaryButton")
        save.clicked.connect(self._save)
        btn_row.addWidget(cancel)
        btn_row.addWidget(save)
        lay.addLayout(btn_row)

        outer.addWidget(card)

    def _save(self):
        """Validates, writes the dish to the DB immediately, and (on success)
        stores the persisted dish dict — including its new `id` — as the result."""
        name = self.f_name.text().strip()
        if not name:
            self.err_lbl.setText("Dish name is required.")
            self.err_lbl.show()
            return
        data = {
            "item": name,
            "category": self.f_cat.currentText(),
            "package": "Standard Package",
            "price": self.f_price.value(),
            "status": "Available",
            "description": "",
        }
        item_id = repo.add_menu_item(data)
        if item_id:
            # Attach the DB-assigned id so callers can pre-select this dish.
            data["id"] = item_id
            self._result = data
            self.accept()
        else:
            self.err_lbl.setText("Failed to save dish.")
            self.err_lbl.show()

    def get_result(self):
        """Returns the newly-created (and already-persisted) dish dict, or None."""
        return self._result


class PackageDialog(QDialog):
    """Add/Edit dialog for a catering package.

    Besides the basic fields (name, price/pax, min pax, description, photo) this
    dialog manages two richer structures:
      - Included menu items: a {menu_item_id: custom_price} map chosen via the
        PackageItemsPickerDialog modal (get_result returns them as a list).
      - Selection buckets: rows that group menu categories and cap how many
        items a customer may pick from that group. A hard invariant is enforced
        that no category belongs to more than one bucket (see
        _on_bucket_categories_changed).

    Passing `pkg_data` enables edit mode and seeds fields, selected items, and
    buckets from the repo. Like the other dialogs, it only builds a result dict;
    the caller persists items/buckets via repo.set_package_items/buckets.
    """
    def __init__(self, parent=None, pkg_data=None):
        super().__init__(parent)
        self._edit_mode = pkg_data is not None
        self._pkg_data = pkg_data or {}
        self._pkg_id = self._pkg_data.get("id") or self._pkg_data.get("pkg_id")
        self._image_path = self._pkg_data.get("image", "") or ""
        self.setWindowTitle("Edit Package" if self._edit_mode else "Add Package")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)

        # Size the dialog relative to the available screen, constrained so it
        # never overflows or overlaps the screen on small or scaled displays.
        from PySide6.QtWidgets import QApplication
        screen = QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            target_w = min(980, max(720, int(avail.width() * 0.85)))
            target_h = min(680, max(460, int(avail.height() * 0.85)))
            self.resize(target_w, target_h)
            self.setMinimumSize(min(680, target_w), min(440, target_h))
            self.setMaximumSize(max(target_w, avail.width() - 20), max(target_h, avail.height() - 20))
        else:
            self.resize(920, 640)
            self.setMinimumSize(680, 440)

        self._result = None
        self._selected_items = {}      # {menu_item_id: custom_price}
        self._bucket_rows = []         # list of per-bucket widget/state dicts
        self._cat_cache = None         # lazily-cached list of menu categories
        self._all_items = []           # full menu catalog (for counts/picker)
        self._category_counts = {}     # {category_lower: available item count}
        self._excl_lock = False        # reentrancy guard for category exclusivity
        self._load_catalog()           # populate catalog + seed selections (edit)
        self._build_ui()
        self._load_buckets()           # seed bucket rows (edit mode only)
        self._load_inclusions()        # seed inclusion rows (edit mode only)

    def showEvent(self, event):
        """Runs the open animation (fade/scale) and centers the dialog on first show."""
        super().showEvent(event)
        animate_dialog_open(self, duration=240, auto_center=True)

    def _build_ui(self):
        """Builds the two-column package editor: left = photo preview + upload
        strip; right = fields, the included-items picker launcher, and the
        selection-buckets editor; plus the Cancel/Save footer."""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)

        container = QFrame()
        container.setObjectName("card")
        lay = QVBoxLayout(container)
        lay.setContentsMargins(24, 20, 24, 18)
        lay.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("Edit Package" if self._edit_mode else "Add Package")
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

        _is_light = not ThemeManager().is_dark()
        _fld_lbl = "color: #374151; font-size: 12px; font-weight: 700;" if _is_light \
                   else "color: #E5E7EB; font-size: 12px; font-weight: 700;"

        # ================= Two-column content ==================
        content = QHBoxLayout()
        content.setSpacing(22)

        # ---------- LEFT: big package photo + thumbnail strip ----------
        left_w = QWidget()
        left_w.setFixedWidth(340)
        left = QVBoxLayout(left_w)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(10)

        _ph_border = "#E2E8F0" if _is_light else "#334155"
        self._img_holder = QFrame()
        self._img_holder.setObjectName("card")
        self._img_holder.setStyleSheet(
            f"#card {{ border: 1px solid {_ph_border}; border-radius: 12px; "
            f"background: {'#F1F5F9' if _is_light else '#0B1220'}; }}"
        )
        self._img_holder.setMinimumHeight(180)
        self._img_holder.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        holder_lay = QVBoxLayout(self._img_holder)
        holder_lay.setContentsMargins(0, 0, 0, 0)
        self.img_preview = QLabel()
        self.img_preview.setAlignment(Qt.AlignCenter)
        self.img_preview.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.img_preview.setStyleSheet("border: none; background: transparent; color: #64748B; font-size: 13px;")
        holder_lay.addWidget(self.img_preview)

        # Floating "Package Photo" chip overlaid on the image (top-left)
        self._img_chip = QLabel("🖼  Package Photo", self._img_holder)
        self._img_chip.setStyleSheet(
            "background: rgba(15,23,42,0.78); color: #F8FAFC; font-size: 12px; "
            "font-weight: 600; padding: 6px 12px; border-radius: 8px;"
        )
        self._img_chip.move(14, 14)
        self._img_chip.adjustSize()
        self._img_chip.raise_()

        left.addWidget(self._img_holder, 1)

        # Thumbnail strip: current photo + an Upload tile
        thumb_row = QHBoxLayout()
        thumb_row.setSpacing(8)
        self._thumb_lbl = QLabel()
        self._thumb_lbl.setFixedSize(84, 64)
        self._thumb_lbl.setAlignment(Qt.AlignCenter)
        self._thumb_lbl.setStyleSheet(
            f"border: 2px solid #2563EB; border-radius: 8px; background: {'#F1F5F9' if _is_light else '#0B1220'};"
        )
        thumb_row.addWidget(self._thumb_lbl)

        upload_tile = QPushButton("＋\nUpload\nImage")
        upload_tile.setFixedSize(84, 64)
        upload_tile.setCursor(Qt.PointingHandCursor)
        upload_tile.setStyleSheet(
            f"QPushButton {{ border: 1.5px dashed {'#94A3B8' if _is_light else '#475569'}; "
            f"border-radius: 8px; color: {'#475569' if _is_light else '#94A3B8'}; font-size: 11px; "
            f"background: transparent; }} QPushButton:hover {{ border-color: #2563EB; color: #2563EB; }}"
        )
        upload_tile.clicked.connect(self._browse_image)
        thumb_row.addWidget(upload_tile)

        self.remove_img_btn = QPushButton("Remove")
        self.remove_img_btn.setCursor(Qt.PointingHandCursor)
        self.remove_img_btn.setStyleSheet("background: transparent; border: none; color: #EF4444; font-size: 11px;")
        self.remove_img_btn.clicked.connect(self._remove_image)
        thumb_row.addWidget(self.remove_img_btn)
        thumb_row.addStretch()
        left.addLayout(thumb_row)

        content.addWidget(left_w)

        # ---------- RIGHT: scrollable fields ----------
        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.NoFrame)
        right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        right_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        right_scroll.setStyleSheet("""
            QScrollArea { background: transparent; border: none; }
            QScrollArea > QWidget > QWidget { background: transparent; }
        """)

        right_w = QWidget()
        right_w.setStyleSheet("background: transparent;")
        right = QVBoxLayout(right_w)
        right.setContentsMargins(0, 0, 8, 0)
        right.setSpacing(10)

        _nm_lbl = QLabel("Package Name *"); _nm_lbl.setStyleSheet(_fld_lbl)
        right.addWidget(_nm_lbl)
        self.name_field = QLineEdit()
        self.name_field.setPlaceholderText("e.g. Standard Package")
        self.name_field.setMinimumHeight(38)
        if self._edit_mode:
            self.name_field.setText(self._pkg_data.get("name", ""))
        right.addWidget(self.name_field)

        pm_row = QHBoxLayout()
        pm_row.setSpacing(14)
        price_col = QVBoxLayout(); price_col.setSpacing(4)
        _pr_lbl = QLabel("Price / Pax *"); _pr_lbl.setStyleSheet(_fld_lbl)
        price_col.addWidget(_pr_lbl)
        self.price_field = QDoubleSpinBox()
        self.price_field.setPrefix("₱ ")
        self.price_field.setRange(0.00, 9999999)
        self.price_field.setDecimals(2)
        self.price_field.setSingleStep(100)
        self.price_field.setMinimumHeight(38)
        if self._edit_mode:
            self.price_field.setValue(float(self._pkg_data.get("price_per_pax", 0)))
        price_col.addWidget(self.price_field)
        pm_row.addLayout(price_col, 1)

        min_col = QVBoxLayout(); min_col.setSpacing(4)
        _mp_lbl = QLabel("Min Pax:"); _mp_lbl.setStyleSheet(_fld_lbl)
        min_col.addWidget(_mp_lbl)
        self.min_pax_field = QSpinBox()
        self.min_pax_field.setRange(1, 9999)
        self.min_pax_field.setSuffix(" pax")
        self.min_pax_field.setMinimumHeight(38)
        self.min_pax_field.setMinimumWidth(140)
        self.min_pax_field.setValue(int(self._pkg_data.get("min_pax", 1)) if self._edit_mode else 1)
        min_col.addWidget(self.min_pax_field)
        pm_row.addLayout(min_col)
        right.addLayout(pm_row)

        # "Food Set" and "Food and Services" flags:
        self.chk_is_set = QCheckBox("Food Set package (shows in \"Food Set\" order type)")
        self.chk_is_set.setStyleSheet("font-size: 12px; font-weight: 600;")
        self.chk_is_food_service = QCheckBox("Food & Services package (shows in \"Food and Services\")")
        self.chk_is_food_service.setStyleSheet("font-size: 12px; font-weight: 600;")

        def _on_is_set_toggled(checked):
            if checked:
                self.chk_is_food_service.setChecked(False)

        def _on_is_fs_toggled(checked):
            if checked:
                self.chk_is_set.setChecked(False)

        self.chk_is_set.toggled.connect(_on_is_set_toggled)
        self.chk_is_food_service.toggled.connect(_on_is_fs_toggled)

        if self._edit_mode and self._pkg_id:
            try:
                row = repo.db.fetchone("SELECT COALESCE(pkg_is_set, 0) AS is_set, COALESCE(pkg_is_food_service, 0) AS is_food_service FROM packages WHERE pkg_id = %s", (self._pkg_id,))
                if row:
                    self.chk_is_set.setChecked(bool(row.get("is_set")))
                    self.chk_is_food_service.setChecked(bool(row.get("is_food_service")))
            except Exception:
                pass
        right.addWidget(self.chk_is_set)
        right.addWidget(self.chk_is_food_service)

        # ---- Inclusions checklist (what customers actually see) ----
        # Short perk line items ("Unlimited Rice", "Free Use of Tables &
        # Chairs", ...) shown as a ✓ check list instead of a paragraph -
        # much easier to scan than a wall of description text.
        inc_hdr_row = QHBoxLayout()
        inc_lbl = QLabel("Inclusions"); inc_lbl.setStyleSheet(_fld_lbl)
        inc_hdr_row.addWidget(inc_lbl)
        inc_hdr_row.addStretch()
        add_inc_btn = QPushButton("+ Add Inclusion")
        add_inc_btn.setCursor(Qt.PointingHandCursor)
        add_inc_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #E11D48; border: none; "
            "font-size: 12px; font-weight: 700; } QPushButton:hover { text-decoration: underline; }"
        )
        add_inc_btn.clicked.connect(lambda: self._add_inclusion_row(""))
        inc_hdr_row.addWidget(add_inc_btn)
        right.addLayout(inc_hdr_row)

        inc_hint = QLabel("One checklist item per line, e.g. \"Unlimited Rice\", \"Free Use of Tables & Chairs\".")
        inc_hint.setObjectName("subtitle")
        inc_hint.setWordWrap(True)
        right.addWidget(inc_hint)

        self._inclusion_rows = []  # list of (row_widget, QLineEdit)
        self._inclusions_container = QWidget()
        self._inclusions_list_layout = QVBoxLayout(self._inclusions_container)
        self._inclusions_list_layout.setContentsMargins(0, 4, 0, 4)
        self._inclusions_list_layout.setSpacing(6)
        right.addWidget(self._inclusions_container)

        _ds_lbl = QLabel("Description (internal notes, optional)"); _ds_lbl.setStyleSheet(_fld_lbl)
        right.addWidget(_ds_lbl)
        self.desc_field = QTextEdit()
        self.desc_field.setPlaceholderText("Optional internal notes — customers now see the Inclusions checklist above instead.")
        self.desc_field.setMinimumHeight(54)
        self.desc_field.setMaximumHeight(80)
        if self._edit_mode:
            self.desc_field.setPlainText(self._pkg_data.get("description", ""))
        right.addWidget(self.desc_field)

        self._update_preview()

        # ---- Included Menu Items (dish list lives in its own modal) ----
        items_hdr_row = QHBoxLayout()
        items_lbl = QLabel("Included Menu Items")
        items_lbl.setStyleSheet("font-weight: 700; font-size: 13px;")
        items_hdr_row.addWidget(items_lbl)

        self._count_badge = QLabel("0 selected")
        self._count_badge.setStyleSheet("color: #38BDF8; font-size: 11px; font-weight: 600;")
        items_hdr_row.addWidget(self._count_badge)
        items_hdr_row.addStretch()

        pick_items_btn = QPushButton("＋ Add Menu Items")
        pick_items_btn.setObjectName("secondaryButton")
        pick_items_btn.setCursor(Qt.PointingHandCursor)
        pick_items_btn.setToolTip("Choose which dishes are included in this package")
        pick_items_btn.clicked.connect(self._open_items_picker)
        items_hdr_row.addWidget(pick_items_btn)
        right.addLayout(items_hdr_row)

        # ---- Selection Buckets section ----
        buckets_hdr = QHBoxLayout()
        b_titlecol = QVBoxLayout(); b_titlecol.setSpacing(1)
        b_lbl = QLabel("Selection Buckets")
        b_lbl.setStyleSheet("font-weight: 700; font-size: 13px;")
        b_titlecol.addWidget(b_lbl)
        b_hint = QLabel("Limit how many items a customer may pick per group (none = unlimited)")
        b_hint.setStyleSheet("color: #9CA3AF; font-size: 10px;")
        b_hint.setWordWrap(True)
        b_titlecol.addWidget(b_hint)
        buckets_hdr.addLayout(b_titlecol)
        buckets_hdr.addStretch()
        add_bucket_btn = QPushButton("+ Add Bucket")
        add_bucket_btn.setObjectName("secondaryButton")
        add_bucket_btn.setCursor(Qt.PointingHandCursor)
        add_bucket_btn.clicked.connect(lambda: self._add_bucket_row())
        buckets_hdr.addWidget(add_bucket_btn)
        right.addLayout(buckets_hdr)

        self._buckets_container = QWidget()
        self._buckets_layout = QVBoxLayout(self._buckets_container)
        self._buckets_layout.setContentsMargins(0, 0, 0, 0)
        self._buckets_layout.setSpacing(6)
        self._buckets_layout.addStretch()
        right.addWidget(self._buckets_container)

        self._err = QLabel("")
        self._err.setStyleSheet("color: #E11D48; font-size: 12px;")
        self._err.hide()
        right.addWidget(self._err)

        right.addStretch()
        right_scroll.setWidget(right_w)
        content.addWidget(right_scroll, 1)
        lay.addLayout(content, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setObjectName("secondaryButton")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        label = "Save Changes" if self._edit_mode else "  Add Package"
        save = QPushButton(label)
        save.setObjectName("primaryButton")
        save.setIcon(btn_icon_primary("check"))
        save.setIconSize(QSize(15, 15))
        save.setCursor(Qt.PointingHandCursor)
        save.clicked.connect(self._save)
        btn_row.addWidget(cancel)
        btn_row.addWidget(save)
        lay.addLayout(btn_row)

        outer.addWidget(container)

    def _load_catalog(self):
        """Load the full menu once, compute per-category counts, and (edit mode)
        seed the selected-items map from the package's existing dishes."""
        try:
            self._all_items = repo.get_all_menu_items() or []
        except Exception:
            self._all_items = []
        counts: dict[str, int] = {}
        for it in self._all_items:
            cat = str(it.get("category", "Other") or "Other").strip().lower()
            counts[cat] = counts.get(cat, 0) + 1
        self._category_counts = counts
        if self._edit_mode and self._pkg_id and not self._selected_items:
            try:
                for row in repo.get_package_items(self._pkg_id):
                    mid = row.get("menu_item_id")
                    if mid:
                        self._selected_items[mid] = float(row.get("custom_price") or 0)
            except Exception:
                pass

    def _available_count_for(self, categories) -> int:
        """How many menu items exist across the given categories (case-insensitive)."""
        return sum(self._category_counts.get(str(c).strip().lower(), 0) for c in categories)

    def _update_count_badge(self):
        """Updates the 'N selected' badge next to the Included Menu Items header."""
        self._count_badge.setText(f"{len(self._selected_items)} selected")

    def _open_items_picker(self):
        """Opens the modal dish picker; on accept, adopts its selection and
        refreshes category counts/bucket caps (a new dish may have been created
        inside the picker)."""
        dlg = PackageItemsPickerDialog(self, self._all_items, dict(self._selected_items))
        if dlg.exec() == QDialog.Accepted:
            self._selected_items = dlg.get_selection()
            # A new dish may have been created inside the picker — refresh counts.
            self._load_catalog_counts_only()
            self._update_count_badge()
            self._refresh_bucket_limits()

    def _load_catalog_counts_only(self):
        """Re-fetches the full menu and recomputes per-category counts, WITHOUT
        touching the current selection (used after the picker may have added a
        dish)."""
        try:
            self._all_items = repo.get_all_menu_items() or []
        except Exception:
            pass
        counts: dict[str, int] = {}
        for it in self._all_items:
            cat = str(it.get("category", "Other") or "Other").strip().lower()
            counts[cat] = counts.get(cat, 0) + 1
        self._category_counts = counts

    def _refresh_bucket_limits(self):
        """Re-run bucket coordination so each bucket's max-qty cap reflects the
        latest category counts."""
        self._on_bucket_categories_changed()

    def _menu_categories(self):
        """Returns the list of menu categories, cached after the first DB read."""
        if self._cat_cache is None:
            try:
                self._cat_cache = repo.get_all_menu_categories() or []
            except Exception:
                self._cat_cache = []
        return self._cat_cache

    def _update_bucket_cat_label(self, btn, menu):
        """Refreshes a bucket's category-dropdown button text/tooltip to reflect
        which categories are currently checked (collapses to a count when the
        joined names would be too long)."""
        checked = [a.text() for a in menu.actions() if a.isChecked()]
        if checked:
            btn.setText(f"{', '.join(checked)}  ▾" if len(", ".join(checked)) <= 32 else f"Categories ({len(checked)}) ▾")
            btn.setToolTip(", ".join(checked))
        else:
            btn.setText("Select categories ▾")
            btn.setToolTip("Pick which menu categories this limit applies to")

    def _add_bucket_row(self, name="", limit=1, categories=None):
        """Adds one selection-bucket row to the buckets area.

        A row = a multi-select category dropdown + a max-qty spinner + an
        'of N available' label + a delete button. `name` is accepted for
        signature symmetry with stored buckets but is not shown (bucket names
        are auto-derived from their categories on save). `limit` seeds the max
        qty; `categories` pre-checks categories in edit mode. Category toggles
        are routed through the coordinator so exclusivity across buckets holds.
        """
        from PySide6.QtWidgets import QToolButton, QMenu
        categories = categories or []

        row = QFrame()
        row.setStyleSheet("QFrame { border: 1px solid #374151; border-radius: 6px; }")
        rl = QHBoxLayout(row)
        rl.setContentsMargins(8, 6, 8, 6)
        rl.setSpacing(8)

        cat_btn = QToolButton()
        cat_btn.setPopupMode(QToolButton.InstantPopup)
        cat_btn.setCursor(Qt.PointingHandCursor)
        cat_btn.setStyleSheet("QToolButton { padding: 4px 8px; border: 1px solid #374151; border-radius: 4px; }")
        menu = QMenu(cat_btn)
        sel_lower = {str(c).strip().lower() for c in categories}
        for c in self._menu_categories():
            act = menu.addAction(str(c))
            act.setCheckable(True)
            act.setChecked(str(c).strip().lower() in sel_lower)
        cat_btn.setMenu(menu)
        rl.addWidget(cat_btn, 1)

        lim_lbl = QLabel("Max qty:")
        lim_lbl.setStyleSheet("color: #9CA3AF; font-size: 12px;")
        rl.addWidget(lim_lbl)
        limit_spin = QSpinBox()
        limit_spin.setRange(0, 999)
        limit_spin.setValue(int(limit) if limit else 1)
        limit_spin.setFixedWidth(64)
        rl.addWidget(limit_spin)

        avail_lbl = QLabel("")
        avail_lbl.setStyleSheet("color: #6B7280; font-size: 10px;")
        avail_lbl.setMinimumWidth(84)
        rl.addWidget(avail_lbl)

        del_btn = QPushButton()
        del_btn.setIcon(get_icon("trash", color="#EF4444", size=QSize(18, 18)))
        del_btn.setIconSize(QSize(18, 18))
        del_btn.setFixedSize(30, 30)
        del_btn.setCursor(Qt.PointingHandCursor)
        del_btn.setToolTip("Remove this bucket")
        del_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; } "
            "QPushButton:hover { background: rgba(239,68,68,0.15); border-radius: 6px; }"
        )
        rl.addWidget(del_btn)

        # Bundle every widget/state this row needs so the coordinator can
        # inspect and update it later without walking the layout tree.
        entry = {"widget": row, "limit": limit_spin, "menu": menu, "cat_btn": cat_btn, "avail": avail_lbl}

        def _sync():
            # Cap the max qty by how many dishes actually exist in the chosen
            # categories, so an admin can't require more than are available.
            cats = [a.text() for a in menu.actions() if a.isChecked()]
            avail = self._available_count_for(cats)
            if cats and avail > 0:
                limit_spin.setMaximum(avail)
                if limit_spin.value() > avail:
                    limit_spin.setValue(avail)
                avail_lbl.setText(f"of {avail} available")
            elif cats:
                limit_spin.setMaximum(0)
                limit_spin.setValue(0)
                avail_lbl.setText("no items yet")
            else:
                limit_spin.setMaximum(999)
                avail_lbl.setText("")
            self._update_bucket_cat_label(cat_btn, menu)

        for act in menu.actions():
            # Route through the coordinator so a category picked here is disabled
            # in every other bucket (no category can belong to two buckets).
            act.toggled.connect(lambda _c: self._on_bucket_categories_changed())
        entry["sync"] = _sync

        def _remove():
            try:
                self._bucket_rows.remove(entry)
            except ValueError:
                pass
            row.hide()
            row.deleteLater()
            # Free that bucket's categories for the remaining buckets.
            self._on_bucket_categories_changed()

        del_btn.clicked.connect(_remove)

        # Insert before the trailing stretch item
        self._buckets_layout.insertWidget(self._buckets_layout.count() - 1, row)
        self._bucket_rows.append(entry)
        self._on_bucket_categories_changed()

    def _on_bucket_categories_changed(self):
        """Enforce that each menu category belongs to at most one bucket: the
        first bucket to claim a category owns it; the same category is unchecked
        if duplicated and disabled (greyed out) in every other bucket's menu."""
        if getattr(self, "_excl_lock", False):
            return
        self._excl_lock = True
        try:
            owner = {}  # category(lower) -> owning entry
            for e in self._bucket_rows:
                for a in e["menu"].actions():
                    if a.isChecked():
                        k = a.text().strip().lower()
                        if k in owner:
                            a.setChecked(False)   # duplicate — drop it here
                        else:
                            owner[k] = e
            for e in self._bucket_rows:
                for a in e["menu"].actions():
                    o = owner.get(a.text().strip().lower())
                    a.setEnabled(o is None or o is e)
        finally:
            self._excl_lock = False
        # Refresh each row's limit cap + labels now that selections are settled.
        for e in self._bucket_rows:
            sync = e.get("sync")
            if sync:
                sync()

    def _add_inclusion_row(self, label_text=""):
        """Appends one removable "✓ [line edit]" row to the Inclusions list."""
        row_w = QWidget()
        row_l = QHBoxLayout(row_w)
        row_l.setContentsMargins(0, 0, 0, 0)
        row_l.setSpacing(8)

        check_lbl = QLabel("✓")
        check_lbl.setStyleSheet("color: #22C55E; font-weight: 800; font-size: 14px;")
        row_l.addWidget(check_lbl)

        edit = QLineEdit()
        edit.setPlaceholderText("e.g. Unlimited Rice")
        edit.setText(label_text)
        edit.setMinimumHeight(34)
        row_l.addWidget(edit, 1)

        # Text glyphs ("✕") can render blank depending on the active font, so
        # use the same icon-button pattern already proven elsewhere in this
        # dialog (e.g. the dish-picker's delete button) instead.
        remove_btn = QPushButton()
        remove_btn.setIcon(get_icon("trash", color="#EF4444", size=QSize(14, 14)))
        remove_btn.setIconSize(QSize(14, 14))
        remove_btn.setCursor(Qt.PointingHandCursor)
        remove_btn.setFixedSize(28, 28)
        remove_btn.setStyleSheet("QPushButton { background: transparent; border: none; }")
        remove_btn.clicked.connect(lambda: self._remove_inclusion_row(row_w))
        row_l.addWidget(remove_btn)

        self._inclusions_list_layout.addWidget(row_w)
        self._inclusion_rows.append((row_w, edit))

    def _remove_inclusion_row(self, row_w):
        self._inclusion_rows = [(w, e) for (w, e) in self._inclusion_rows if w is not row_w]
        row_w.setParent(None)
        row_w.deleteLater()

    def _load_inclusions(self):
        """Edit mode: seed one row per stored inclusion. New packages start
        with a single blank row so the list isn't empty/confusing."""
        if self._edit_mode and self._pkg_id:
            try:
                rows = repo.get_package_inclusions(self._pkg_id)
            except Exception:
                rows = []
            if rows:
                for r in rows:
                    self._add_inclusion_row(r.get("label", ""))
                return
        self._add_inclusion_row("")

    def _collect_inclusions(self):
        """Serializes the Inclusions rows into an ordered list of non-blank
        label strings for saving."""
        out = []
        for _, edit in self._inclusion_rows:
            text = edit.text().strip()
            if text:
                out.append(text)
        return out

    def _load_buckets(self):
        """Edit mode: recreate a bucket row for each stored bucket, then run the
        coordinator once so exclusivity/caps are correct from the start."""
        if self._edit_mode and self._pkg_id:
            try:
                for b in repo.get_package_buckets(self._pkg_id):
                    self._add_bucket_row(b.get("name", ""), b.get("limit", 1), b.get("categories", []))
            except Exception:
                pass
            self._on_bucket_categories_changed()

    def _collect_buckets(self):
        """Serializes the current bucket rows into a list of
        {name, limit, categories} dicts for saving. Skips empty buckets, dedupes
        categories across buckets (first wins), and auto-derives each bucket's
        name from its category list (truncated if very long)."""
        out = []
        seen = set()   # categories already claimed by an earlier bucket
        for e in self._bucket_rows:
            cats = []
            for a in e["menu"].actions():
                if not a.isChecked():
                    continue
                key = a.text().strip().lower()
                if key in seen:     # never let a category appear in two buckets
                    continue
                seen.add(key)
                cats.append(a.text())
            if not cats:
                continue
            # Name is auto-derived from the categories (the UI no longer asks for one).
            name = ", ".join(cats)
            if len(name) > 90:
                name = name[:87] + "..."
            out.append({"name": name, "limit": int(e["limit"].value()), "categories": cats})
        return out

    def _raw_pixmap(self) -> QPixmap:
        """Loads the package image at full resolution (resolving local path or
        fetching from the LAN server if the file isn't on this machine)."""
        p = self._image_path
        if not p:
            return QPixmap()
        full = p
        if not os.path.isabs(full):
            base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            full = os.path.join(base, p)
        if os.path.exists(full):
            pm = QPixmap(full)
            if not pm.isNull():
                return pm
        data = _fetch_and_cache_remote_image(p, full)
        if data:
            pm = QPixmap()
            if pm.loadFromData(data):
                return pm
        return QPixmap()

    def _update_preview(self):
        """Rescales and shows the package photo across the big holder and the
        small thumbnail, or shows an empty-state prompt; also toggles the Remove
        button. The big preview is fitted to the holder's current size so it
        re-fits on resize (see resizeEvent)."""
        pm = self._raw_pixmap()
        has_img = not pm.isNull()

        # Big preview scaled to fully fit the holder (whole image visible).
        holder = getattr(self, "_img_holder", None)
        tw = holder.width() - 4 if holder and holder.width() > 20 else 320
        th = holder.height() - 4 if holder and holder.height() > 20 else 220
        if has_img:
            self.img_preview.setPixmap(pm.scaled(max(tw, 40), max(th, 40),
                                                 Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.img_preview.setText("")
        else:
            self.img_preview.setPixmap(QPixmap())
            self.img_preview.setText("No image yet\nClick “Upload Image” below")

        # Thumbnail + remove button state
        if hasattr(self, "_thumb_lbl"):
            if has_img:
                self._thumb_lbl.setPixmap(pm.scaled(84, 64, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
                self._thumb_lbl.setText("")
                self._thumb_lbl.show()
            else:
                self._thumb_lbl.setPixmap(QPixmap())
                self._thumb_lbl.hide()
        if hasattr(self, "remove_img_btn"):
            self.remove_img_btn.setVisible(has_img)
        if hasattr(self, "_img_chip"):
            self._img_chip.raise_()

    def resizeEvent(self, event):
        """Re-fit the package preview whenever the dialog (and thus the image
        holder) is resized."""
        super().resizeEvent(event)
        # Re-scale the big preview to the holder's new size.
        try:
            self._update_preview()
        except Exception:
            pass

    def _browse_image(self):
        """Opens a file picker for the package photo (copied into the project on
        save, not now)."""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Package Image",
            "",
            "Image Files (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        if file_path:
            self._image_path = file_path
            self._update_preview()

    def _remove_image(self):
        """Clears the package photo and refreshes the preview."""
        self._image_path = ""
        self._update_preview()

    def _save(self):
        """Validates the name, copies the photo, and builds the result dict —
        including the selected items (as a list) and the collected buckets.
        The caller persists items/buckets separately via repo.set_package_*."""
        name = self.name_field.text().strip()
        if not name:
            self._err.setText("Package name is required.")
            self._err.show()
            self.name_field.setStyleSheet("border: 1px solid #E11D48;")
            return
        # Flatten the {id: price} selection map into the list shape the repo expects.
        selected_items = [
            {"menu_item_id": mid, "custom_price": price}
            for mid, price in self._selected_items.items()
        ]
        saved_img = save_uploaded_image(self._image_path, "packages") if self._image_path else ""
        self._result = {
            "name":          name,
            "price_per_pax": self.price_field.value(),
            "min_pax":       self.min_pax_field.value(),
            "description":   self.desc_field.toPlainText().strip(),
            "image":         saved_img,
            "items":         selected_items,
            "buckets":       self._collect_buckets(),
            "inclusions":    self._collect_inclusions(),
            # Not a repository.py field; persisted directly via repo.db by the
            # caller (see _open_add_package_dialog / _edit_package_dict).
            "is_set":        self.chk_is_set.isChecked(),
            "is_food_service": self.chk_is_food_service.isChecked(),
        }
        self.accept()

    def get_result(self):
        """Returns the assembled package dict after Accept, or None if cancelled."""
        return self._result


class PackageItemsPickerDialog(QDialog):
    """Modal dish picker for a package. Shows the full menu grouped by category
    with checkboxes + per-package custom prices. Returns {menu_item_id: price}."""

    def __init__(self, parent=None, all_items=None, selected=None):
        """Params:
            all_items: pre-fetched menu list to avoid a redundant DB read; if
                None, the full menu is loaded here.
            selected: initial {item_id: custom_price} selection to pre-check.
        """
        super().__init__(parent)
        self._all_items = all_items if all_items is not None else (repo.get_all_menu_items() or [])
        self._selected = dict(selected or {})   # {item_id: custom_price}; copied so caller's map is untouched
        self._item_rows = []
        self.setWindowTitle("Add Menu Items")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        from PySide6.QtWidgets import QApplication
        screen = QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            self.resize(min(680, max(520, int(avail.width() * 0.6))),
                        min(720, max(480, int(avail.height() * 0.85))))
        else:
            self.resize(620, 620)
        self._build_ui()
        self._reload_list()

    def showEvent(self, event):
        """Runs the open animation and centers the picker on show."""
        super().showEvent(event)
        animate_dialog_open(self, duration=200, auto_center=True)

    def _build_ui(self):
        """Builds the picker: header + count, a search box and '+ New Dish'
        button, the scrollable grouped dish list, and Cancel/Done buttons."""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        container = QFrame()
        container.setObjectName("card")
        lay = QVBoxLayout(container)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("Add Menu Items")
        title.setObjectName("h3")
        header.addWidget(title)
        self._count_lbl = QLabel("")
        self._count_lbl.setStyleSheet("color: #38BDF8; font-size: 11px; font-weight: 600;")
        header.addWidget(self._count_lbl)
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

        tools = QHBoxLayout()
        self.search_dishes = QLineEdit()
        self.search_dishes.setPlaceholderText("Filter dishes...")
        self.search_dishes.textChanged.connect(self._filter_items)
        tools.addWidget(self.search_dishes, 1)
        add_dish_btn = QPushButton("+ New Dish")
        add_dish_btn.setObjectName("secondaryButton")
        add_dish_btn.setCursor(Qt.PointingHandCursor)
        add_dish_btn.setToolTip("Create a brand new dish and include it")
        add_dish_btn.clicked.connect(self._quick_add_dish)
        tools.addWidget(add_dish_btn)
        lay.addLayout(tools)

        _is_light = not ThemeManager().is_dark()
        _sf_border = "#E2E8F0" if _is_light else "#374151"
        self._row_hover = "#F1F5F9" if _is_light else "#1F2937"

        scroll_frame = QFrame()
        scroll_frame.setObjectName("card")
        scroll_frame.setStyleSheet(f"#card {{ border: 1px solid {_sf_border}; border-radius: 8px; }}")
        scroll_frame_lay = QVBoxLayout(scroll_frame)
        scroll_frame_lay.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._items_container = QWidget()
        self._items_layout = QVBoxLayout(self._items_container)
        self._items_layout.setContentsMargins(10, 6, 10, 6)
        self._items_layout.setSpacing(2)
        scroll.setWidget(self._items_container)
        scroll_frame_lay.addWidget(scroll)
        lay.addWidget(scroll_frame, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setObjectName("secondaryButton")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        done = QPushButton("  Done")
        done.setObjectName("primaryButton")
        done.setIcon(btn_icon_primary("check"))
        done.setIconSize(QSize(15, 15))
        done.setCursor(Qt.PointingHandCursor)
        done.clicked.connect(self.accept)
        btn_row.addWidget(cancel)
        btn_row.addWidget(done)
        lay.addLayout(btn_row)

        outer.addWidget(container)

    def _update_count(self):
        """Updates the header's 'N selected' label."""
        self._count_lbl.setText(f"{len(self._selected)} selected")

    def _filter_items(self, query: str):
        """Client-side filter: show only rows whose dish name or category
        contains the query (case-insensitive)."""
        q = (query or "").strip().lower()
        for r in self._item_rows:
            r["widget"].setVisible((q in r["name"].lower()) or (q in r["category"].lower()))

    def _quick_add_dish(self):
        """Launches QuickAddDishDialog; on success auto-selects the new dish
        (at its base price) and rebuilds the list so it appears immediately."""
        dlg = QuickAddDishDialog(self)
        if dlg.exec() == QDialog.Accepted:
            new_dish = dlg.get_result()
            if new_dish:
                self._selected[new_dish["id"]] = float(new_dish.get("price", 0))
                self._all_items = repo.get_all_menu_items() or []
                self._reload_list()

    def _reload_list(self):
        """Rebuilds the grouped-by-category dish list from _all_items, wiring a
        checkbox + per-package custom-price spinner per row and keeping
        _selected in sync as the user toggles/edits. Existing rows are disposed
        first to avoid leaks/duplicates."""
        while self._items_layout.count():
            it = self._items_layout.takeAt(0)
            if it.widget():
                it.widget().hide()
                it.widget().deleteLater()
        self._item_rows = []

        categories = {}
        for item in self._all_items:
            categories.setdefault(item.get("category", "Other"), []).append(item)

        # Admin-defined order (Settings > Menu Categories), not alphabetical.
        _cat_sort = repo.get_category_sort_map()
        ordered_cats = sorted(categories.items(), key=lambda kv: _cat_sort.get(str(kv[0]).strip().lower(), 999))
        for cat, items in ordered_cats:
            cat_lbl = QLabel(str(cat).upper())
            cat_lbl.setStyleSheet("color: #94A3B8; font-size: 10px; font-weight: 700; padding: 6px 4px 2px 4px; letter-spacing: 0.5px;")
            self._items_layout.addWidget(cat_lbl)

            for item in items:
                item_id = item.get("id")
                item_name = item.get("item", "")
                base_price = float(item.get("price", 0))
                is_checked = item_id in self._selected

                row_widget = QFrame()
                row_widget.setStyleSheet(f"QFrame {{ border-radius: 4px; background: transparent; }} QFrame:hover {{ background: {self._row_hover}; }}")
                row_lay = QHBoxLayout(row_widget)
                row_lay.setContentsMargins(6, 4, 6, 4)
                row_lay.setSpacing(10)

                chk = QCheckBox()
                chk.setChecked(is_checked)
                row_lay.addWidget(chk)

                name_lbl = QLabel(item_name)
                name_lbl.setStyleSheet("font-weight: 600; font-size: 13px;")
                name_lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
                row_lay.addWidget(name_lbl)

                orig_price_lbl = QLabel(f"(Base: ₱{base_price:,.2f})")
                orig_price_lbl.setStyleSheet("color: #6B7280; font-size: 11px;")
                row_lay.addWidget(orig_price_lbl)

                custom_price = QDoubleSpinBox()
                custom_price.setPrefix("₱ ")
                custom_price.setRange(0, 9999999)
                custom_price.setDecimals(2)
                custom_price.setSingleStep(50)
                custom_price.setFixedWidth(120)
                custom_price.setValue(self._selected.get(item_id, base_price))
                custom_price.setEnabled(is_checked)
                row_lay.addWidget(custom_price)

                # iid/spin/box are bound as default args to capture THIS row's
                # values (avoids the classic late-binding closure bug in a loop).
                def _on_toggle(checked, iid=item_id, spin=custom_price):
                    spin.setEnabled(checked)
                    if checked:
                        self._selected[iid] = spin.value()
                    else:
                        self._selected.pop(iid, None)
                    self._update_count()

                def _on_price(val, iid=item_id, box=chk):
                    if box.isChecked():
                        self._selected[iid] = val

                chk.toggled.connect(_on_toggle)
                custom_price.valueChanged.connect(_on_price)

                self._items_layout.addWidget(row_widget)
                self._item_rows.append({
                    "item_id": item_id, "name": item_name, "category": str(cat),
                    "chk": chk, "widget": row_widget,
                })

        self._items_layout.addStretch()
        self._update_count()

    def get_selection(self):
        """Returns the final {menu_item_id: custom_price} selection map."""
        return self._selected


class AddMultipleMenuItemsDialog(QDialog):
    """Spreadsheet-style grid for bulk-adding many menu items at once.

    Each grid row maps to one dish; _save_all persists every non-empty row via
    repo.add_menu_item and records how many succeeded in _added_count (read by
    the caller after exec()).
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add Multiple Menu Items")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMinimumSize(940, 540)
        self.setModal(True)
        self._added_count = 0   # number of rows successfully saved (read by caller)
        self._build_ui()

    def _build_ui(self):
        """Builds the editable table (6 columns) pre-seeded with 5 blank rows,
        the add/remove-row actions, and the Cancel/Save-all footer."""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        container = QFrame()
        container.setObjectName("card")
        lay = QVBoxLayout(container)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel("Add Multiple Menu Items")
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

        sub = QLabel("Quickly add multiple dishes and culinary offerings to the menu:")
        sub.setObjectName("subtitle")
        lay.addWidget(sub)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels([
            "Item Name *", "Category *", "Package Tier", "Price (₱) *", "Status", "Description"
        ])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(46)
        for _ in range(5):
            self._add_row()

        lay.addWidget(self.table)

        row_actions = QHBoxLayout()
        add_row_btn = QPushButton("  + Add Row")
        add_row_btn.setObjectName("secondaryButton")
        add_row_btn.clicked.connect(self._add_row)
        del_row_btn = QPushButton("  - Remove Selected Row")
        del_row_btn.setObjectName("secondaryButton")
        del_row_btn.clicked.connect(self._delete_selected_row)
        row_actions.addWidget(add_row_btn)
        row_actions.addWidget(del_row_btn)
        row_actions.addStretch()
        lay.addLayout(row_actions)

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
        save = QPushButton("  Save All Items")
        save.setObjectName("primaryButton")
        save.setIcon(btn_icon_primary("check"))
        save.setIconSize(QSize(15, 15))
        save.setCursor(Qt.PointingHandCursor)
        save.clicked.connect(self._save_all)
        btn_row.addWidget(cancel)
        btn_row.addWidget(save)
        lay.addLayout(btn_row)

        outer.addWidget(container)

    def _add_row(self):
        """Appends one blank editable row (name/category/package/price/status/
        description cell widgets) to the items grid."""
        r = self.table.rowCount()
        self.table.insertRow(r)

        name_edit = QLineEdit()
        name_edit.setPlaceholderText("e.g. Special Pork Humba")
        name_edit.setFixedHeight(34)
        self.table.setCellWidget(r, 0, name_edit)

        cat_combo = QComboBox()
        cat_combo.addItems(_get_categories())
        cat_combo.setFixedHeight(34)
        self.table.setCellWidget(r, 1, cat_combo)

        pkg_combo = QComboBox()
        pkg_combo.addItems(_PACKAGES)
        pkg_combo.setCurrentText("Standard")
        pkg_combo.setFixedHeight(34)
        self.table.setCellWidget(r, 2, pkg_combo)

        price_spin = QDoubleSpinBox()
        price_spin.setRange(0, 999999)
        price_spin.setPrefix("₱ ")
        price_spin.setDecimals(2)
        price_spin.setSingleStep(50)
        price_spin.setValue(350.0)
        price_spin.setFixedHeight(34)
        self.table.setCellWidget(r, 3, price_spin)

        status_combo = QComboBox()
        status_combo.addItems(_STATUSES)
        status_combo.setCurrentText("Available")
        status_combo.setFixedHeight(34)
        self.table.setCellWidget(r, 4, status_combo)

        desc_edit = QLineEdit()
        desc_edit.setPlaceholderText("Short description / serving size")
        desc_edit.setFixedHeight(34)
        self.table.setCellWidget(r, 5, desc_edit)

    def _delete_selected_row(self):
        """Removes the currently-selected grid row (no-op if nothing selected)."""
        curr = self.table.currentRow()
        if curr >= 0:
            self.table.removeRow(curr)

    def _save_all(self):
        """Reads every grid row, skips rows with a blank name, persists the rest
        via repo.add_menu_item, and records the success count. Shows an inline
        error and stays open if no valid row was entered."""
        rows_to_save = []
        for r in range(self.table.rowCount()):
            name_w = self.table.cellWidget(r, 0)
            cat_w = self.table.cellWidget(r, 1)
            pkg_w = self.table.cellWidget(r, 2)
            price_w = self.table.cellWidget(r, 3)
            status_w = self.table.cellWidget(r, 4)
            desc_w = self.table.cellWidget(r, 5)

            name = name_w.text().strip() if isinstance(name_w, QLineEdit) else ""
            cat = cat_w.currentText().strip() if isinstance(cat_w, QComboBox) else "Main Course"
            pkg = pkg_w.currentText().strip() if isinstance(pkg_w, QComboBox) else "Standard"
            price = price_w.value() if isinstance(price_w, QDoubleSpinBox) else 0.0
            status = status_w.currentText().strip() if isinstance(status_w, QComboBox) else "Available"
            desc = desc_w.text().strip() if isinstance(desc_w, QLineEdit) else ""

            if not name:
                continue

            rows_to_save.append({
                "item": name,
                "category": cat,
                "package": pkg,
                "price": price,
                "status": status,
                "description": desc,
            })

        if not rows_to_save:
            self._err.setText("Please enter at least one menu item.")
            self._err.show()
            return

        saved = 0
        for item_data in rows_to_save:
            res = repo.add_menu_item(item_data)
            if res:
                saved += 1

        self._added_count = saved
        self.accept()


class AddMultiplePackagesDialog(QDialog):
    """Spreadsheet-style grid for bulk-adding many catering packages at once.

    Each grid row maps to one package (name/price-per-pax/min-pax/description,
    no items); _save_all persists non-empty rows via repo.add_package and stores
    the success count in _added_count for the caller.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add Multiple Packages")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMinimumSize(880, 520)
        self.setModal(True)
        self._added_count = 0   # number of rows successfully saved (read by caller)
        self._build_ui()

    def _build_ui(self):
        """Builds the editable packages table (4 columns) pre-seeded with 5 blank
        rows, the add/remove-row actions, and the Cancel/Save-all footer."""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        container = QFrame()
        container.setObjectName("card")
        lay = QVBoxLayout(container)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel("Add Multiple Packages")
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

        sub = QLabel("Quickly add multiple catering packages:")
        sub.setObjectName("subtitle")
        lay.addWidget(sub)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([
            "Package Name *", "Price per Pax (₱) *", "Min Pax *", "Description"
        ])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(46)
        for _ in range(5):
            self._add_row()

        lay.addWidget(self.table)

        row_actions = QHBoxLayout()
        add_row_btn = QPushButton("  + Add Row")
        add_row_btn.setObjectName("secondaryButton")
        add_row_btn.clicked.connect(self._add_row)
        del_row_btn = QPushButton("  - Remove Selected Row")
        del_row_btn.setObjectName("secondaryButton")
        del_row_btn.clicked.connect(self._delete_selected_row)
        row_actions.addWidget(add_row_btn)
        row_actions.addWidget(del_row_btn)
        row_actions.addStretch()
        lay.addLayout(row_actions)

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
        save = QPushButton("  Save All Packages")
        save.setObjectName("primaryButton")
        save.setIcon(btn_icon_primary("check"))
        save.setIconSize(QSize(15, 15))
        save.setCursor(Qt.PointingHandCursor)
        save.clicked.connect(self._save_all)
        btn_row.addWidget(cancel)
        btn_row.addWidget(save)
        lay.addLayout(btn_row)

        outer.addWidget(container)

    def _add_row(self):
        """Appends one blank editable row (name/price-per-pax/min-pax/description
        cell widgets) to the packages grid."""
        r = self.table.rowCount()
        self.table.insertRow(r)

        name_edit = QLineEdit()
        name_edit.setPlaceholderText("e.g. Platinum Buffet Feast")
        name_edit.setFixedHeight(34)
        self.table.setCellWidget(r, 0, name_edit)

        price_spin = QDoubleSpinBox()
        price_spin.setRange(0, 999999)
        price_spin.setPrefix("₱ ")
        price_spin.setDecimals(2)
        price_spin.setSingleStep(50)
        price_spin.setValue(450.0)
        price_spin.setFixedHeight(34)
        self.table.setCellWidget(r, 1, price_spin)

        pax_spin = QSpinBox()
        pax_spin.setRange(1, 5000)
        pax_spin.setValue(50)
        pax_spin.setFixedHeight(34)
        self.table.setCellWidget(r, 2, pax_spin)

        desc_edit = QLineEdit()
        desc_edit.setPlaceholderText("Package inclusions and description")
        desc_edit.setFixedHeight(34)
        self.table.setCellWidget(r, 3, desc_edit)

    def _delete_selected_row(self):
        """Removes the currently-selected grid row (no-op if nothing selected)."""
        curr = self.table.currentRow()
        if curr >= 0:
            self.table.removeRow(curr)

    def _save_all(self):
        """Reads every grid row, skips rows with a blank name, persists the rest
        via repo.add_package, and records the success count. Shows an inline
        error and stays open if no valid row was entered."""
        rows_to_save = []
        for r in range(self.table.rowCount()):
            name_w = self.table.cellWidget(r, 0)
            price_w = self.table.cellWidget(r, 1)
            pax_w = self.table.cellWidget(r, 2)
            desc_w = self.table.cellWidget(r, 3)

            name = name_w.text().strip() if isinstance(name_w, QLineEdit) else ""
            price = price_w.value() if isinstance(price_w, QDoubleSpinBox) else 0.0
            min_pax = pax_w.value() if isinstance(pax_w, QSpinBox) else 50
            desc = desc_w.text().strip() if isinstance(desc_w, QLineEdit) else ""

            if not name:
                continue

            rows_to_save.append({
                "name": name,
                "price_per_pax": price,
                "min_pax": min_pax,
                "description": desc,
                "items": []
            })

        if not rows_to_save:
            self._err.setText("Please enter at least one package.")
            self._err.show()
            return

        saved = 0
        for pkg_data in rows_to_save:
            res = repo.add_package(pkg_data)
            if res:
                saved += 1

        self._added_count = saved
        self.accept()


class MenuPage(QWidget):
    """The Menu screen: a tabbed page for managing menu items and packages.

    Rendering is deliberately lazy and batched. Rather than building all cards
    up front (which froze the UI on large lists), each of the two pipelines
    (items, packages) fetches a page on a background thread and renders cards in
    small time-sliced batches, then quietly pre-fetches the next page. A number
    of instance flags coordinate this so overlapping reloads, scroll-triggered
    "load more", and permission-driven rebuilds never mutate a layout that a
    batch chain is still touching (which previously caused native Qt crashes).

    It also handles permission gating (create/edit/delete via SessionManager),
    multi-select batch delete, CSV import/export, and reacts to app-wide
    data-changed/sync signals by marking itself dirty and reloading when visible.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self._dirty = True   # needs a reload before/at next show
        self._reload_in_flight = False
        self._reload_pending = False
        # Lazy-loading pagination state - one independent set per pipeline
        # (menu items and packages), mirroring billing_page.py.
        self._items_page_size = 50
        self._items_has_more = True
        self._items_loading_more = False
        self._items_cached_remainder = None
        self._pkgs_page_size = 50
        self._pkgs_has_more = True
        self._pkgs_loading_more = False
        self._pkgs_cached_remainder = None
        # Busy-flag per pipeline: True while a batch-render chain is actively
        # mutating that list's layout. Blocks scroll-triggered load-more from
        # appending concurrently (which corrupted PySide's layout bookkeeping
        # into a QWidgetItem crash). Mirrors billing_page.py's _rendering.
        self._items_rendering = False
        self._pkgs_rendering = False
        self._selected_item_ids = set()
        self._selected_pkg_ids = set()
        self._item_checkboxes = {}
        self._pkg_checkboxes = {}
        self._build_ui()
        self._do_reload()

        # React to cross-page/cross-client data changes: refresh when another
        # part of the app saves menu data, a LAN sync completes, or any generic
        # data-changed event fires. Wrapped in try/except so a missing signals
        # module never breaks page construction.
        try:
            from utils.signals import app_events
            app_events().menu_saved.connect(self._mark_dirty_and_reload)
            app_events().sync_completed.connect(self._mark_dirty_and_reload)
            app_events().data_changed.connect(self._mark_dirty_and_reload)
        except Exception:
            pass

    def _mark_dirty(self):
        """Flag that the cached data is stale and should be reloaded on next show."""
        self._dirty = True
        self._cat_cache = None
        try:
            from utils.data_cache import DataCache
            DataCache.invalidate("menu_items")
            DataCache.invalidate("packages")
        except Exception:
            pass

    def _has_active_search(self) -> bool:
        """True while the user has a non-empty search filter applied."""
        item_q = self._item_search_input.text().strip() if hasattr(self, "_item_search_input") else ""
        pkg_q = self._pkg_search_input.text().strip() if hasattr(self, "_pkg_search_input") else ""
        return bool(item_q or pkg_q or getattr(self, "_filter_q", "").strip())

    def _mark_dirty_and_reload(self):
        """Signal handler: mark dirty and reload if visible — but defer the
        reload while a search is active so it doesn't yank results out from
        under the user (the deferred reload runs when the search clears)."""
        self._dirty = True
        self._cat_cache = None
        # Defer background rebuilds while the user is actively searching.
        if self._has_active_search():
            self._reload_deferred = True
            return
        if self.isVisible():
            self._do_reload()

    def showEvent(self, event):
        """On becoming visible, re-apply permissions and reload if data is stale."""
        super().showEvent(event)
        self.refresh_permissions()
        if self._dirty:
            self._do_reload()

    def reload(self):
        """Public entry point to force a refresh: mark dirty, re-apply
        permissions, and reload immediately if the page is currently visible."""
        self._mark_dirty()
        self.refresh_permissions()
        if self.isVisible():
            self._do_reload()

    def refresh_permissions(self):
        """Show/enable toolbars and per-card actions according to the current
        user's menu create/edit/delete permissions. If the effective permission
        set changed since last time, rebuild both card lists so already-rendered
        cards (whose Edit/Delete buttons are baked in at render time) reflect the
        new role."""
        from utils.auth import SessionManager
        can_create = SessionManager.has_permission("menu", "create")
        can_delete = SessionManager.has_permission("menu", "delete")
        can_edit = SessionManager.has_permission("menu", "edit")

        if hasattr(self, "add_btn"):
            self.add_btn.setEnabled(can_create)
            self.add_btn.setVisible(can_create)
        if hasattr(self, "multi_add_btn"):
            self.multi_add_btn.setEnabled(can_create)
            self.multi_add_btn.setVisible(can_create)
        if hasattr(self, "import_btn"):
            self.import_btn.setEnabled(can_create)
            self.import_btn.setVisible(can_create)

        if hasattr(self, "add_pkg_btn"):
            self.add_pkg_btn.setEnabled(can_create)
            self.add_pkg_btn.setVisible(can_create)
        if hasattr(self, "multi_pkg_btn"):
            self.multi_pkg_btn.setEnabled(can_create)
            self.multi_pkg_btn.setVisible(can_create)
        if hasattr(self, "import_pkg_btn"):
            self.import_pkg_btn.setEnabled(can_create)
            self.import_pkg_btn.setVisible(can_create)
        if hasattr(self, "template_pkg_btn"):
            self.template_pkg_btn.setEnabled(can_create)
            self.template_pkg_btn.setVisible(can_create)

        if hasattr(self, "_cb_select_all_items"):
            self._cb_select_all_items.setVisible(can_delete)
        if hasattr(self, "_lbl_items_selected_count"):
            self._lbl_items_selected_count.setVisible(can_delete)
        if hasattr(self, "_cb_select_all_pkgs"):
            self._cb_select_all_pkgs.setVisible(can_delete)
        if hasattr(self, "_lbl_pkgs_selected_count"):
            self._lbl_pkgs_selected_count.setVisible(can_delete)

        self._update_items_selection_ui()
        self._update_pkgs_selection_ui()

        # Per-card Edit/Delete buttons are baked in at render time, so a role
        # change (e.g. logging back in as Admin after a Staff session) would
        # otherwise leave already-rendered cards showing the PREVIOUS user's
        # permissions. Rebuild both card lists when the permission set changes.
        sig = (can_create, can_edit, can_delete)
        if sig != getattr(self, "_last_perm_sig", None):
            self._last_perm_sig = sig
            if getattr(self, "_menu_items_data", None) and not getattr(self, "_items_rendering", False):
                self._populate_table()
            if getattr(self, "_packages_data", None) and not getattr(self, "_pkgs_rendering", False):
                self._populate_packages_table()

    def _do_reload(self):
        """Kick off a full refresh of both pipelines (items + packages).

        Coalesces concurrent reloads (only one runs; one more is queued if asked
        mid-flight), resets pagination, and either renders instantly from the
        preloaded DataCache (slicing off just the first page and keeping the rest
        in memory for scroll) or fetches page 0 of each list on background
        threads. The loading overlay is hidden by _maybe_finish_reload once BOTH
        render pipelines drain."""
        self._reload_deferred = False
        # Coalesce overlapping reloads: if a reload (fetch + batch-render of
        # either the items or packages pipeline) is already running, don't start
        # a second pipeline in parallel - just remember to run exactly one more
        # pass once the current one fully finishes.
        if getattr(self, "_reload_in_flight", False):
            self._reload_pending = True
            return
        self._reload_in_flight = True
        self._reload_pending = False

        # Both render pipelines must fully drain before the loader is hidden.
        self._items_render_done = False
        self._pkgs_render_done = False

        # Pagination resets on every full reload - each pipeline re-fetches
        # its page 0 (or re-slices page 1 from the memory cache).
        self._items_has_more = True
        self._items_loading_more = False
        self._items_cached_remainder = None
        self._pkgs_has_more = True
        self._pkgs_loading_more = False
        self._pkgs_cached_remainder = None

        self._dirty = False

        # Instant render from pre-loaded memory cache if available. The login
        # welcome sequence may have cached the FULL lists; only slice off the
        # first page for immediate render - the rest stays in memory and serves
        # subsequent "load more" scrolls with zero DB round-trip, independently
        # for each pipeline.
        from utils.data_cache import DataCache
        cached_items = DataCache.get("menu_items")
        cached_pkgs = DataCache.get("packages")
        if cached_items is not None and cached_pkgs is not None and not getattr(self, "_has_loaded_once", False):
            self._has_loaded_once = True

            self._items_cached_remainder = list(cached_items[self._items_page_size:])
            items_page = list(cached_items[:self._items_page_size])
            if len(cached_items) <= self._items_page_size:
                self._items_has_more = False

            self._pkgs_cached_remainder = list(cached_pkgs[self._pkgs_page_size:])
            pkgs_page = list(cached_pkgs[:self._pkgs_page_size])
            if len(cached_pkgs) <= self._pkgs_page_size:
                self._pkgs_has_more = False

            if hasattr(self, "_loader"):
                self._loader.show_overlay("Loading menu items & packages...")
                QTimer.singleShot(60, lambda: (self._on_menu_items_loaded(items_page), self._on_packages_loaded(pkgs_page)))
            else:
                self._on_menu_items_loaded(items_page)
                self._on_packages_loaded(pkgs_page)
            return

        self._pending_loads = 2
        if hasattr(self, "_loader"):
            self._loader.show_overlay("Loading menu items & packages...")
        run_async(self, self._fetch_items_first_page, self._on_items_first_page_loaded, None, self._items_page_size)
        run_async(self, self._fetch_pkgs_first_page, self._on_pkgs_first_page_loaded, None, self._pkgs_page_size)

    @staticmethod
    def _fetch_items_first_page(page_size):
        """Background-thread worker: fetch page 0 of menu items."""
        return repo.get_menu_items_page(0, page_size)

    def _on_items_first_page_loaded(self, page):
        """UI callback for the first items page: if it's short, there's no more
        to page in; then render it."""
        page = page or []
        if len(page) < self._items_page_size:
            self._items_has_more = False
        self._on_menu_items_loaded(page)

    @staticmethod
    def _fetch_pkgs_first_page(page_size):
        """Background-thread worker: fetch page 0 of packages."""
        return repo.get_packages_page(0, page_size)

    def _on_pkgs_first_page_loaded(self, page):
        """UI callback for the first packages page: mark end-of-list if short,
        then render it."""
        page = page or []
        if len(page) < self._pkgs_page_size:
            self._pkgs_has_more = False
        self._on_packages_loaded(page)

    def _on_menu_items_loaded(self, data):
        """Store the first page of items (falling back to menu_store if empty)
        and start batch rendering. Guards against the widget having been
        destroyed while the async fetch was in flight (shiboken isValid), and
        decrements the pending-loads counter in finally."""
        try:
            from shiboken6 import isValid
            if not isValid(self):
                return
            self._menu_items_data = data if data else (menu_store.all_items() if hasattr(menu_store, "all_items") else [])
            self._populate_item_category_filter()
            # _populate_table() kicks off async batch rendering; the loader is
            # hidden by _maybe_finish_reload once the LAST batch finishes (of
            # both pipelines), not here right after the fetch.
            self._populate_table()
        finally:
            self._pending_loads = getattr(self, "_pending_loads", 1) - 1

    def _on_packages_loaded(self, data):
        """Store the first page of packages and start batch rendering. Same
        destroyed-widget guard and pending-loads bookkeeping as
        _on_menu_items_loaded."""
        try:
            from shiboken6 import isValid
            if not isValid(self):
                return
            self._packages_cache = data or []
            # _populate_packages_table() kicks off async batch rendering; the
            # loader is hidden by _maybe_finish_reload once the LAST batch
            # finishes (of both pipelines), not here right after the fetch.
            self._populate_packages_table()
        finally:
            self._pending_loads = getattr(self, "_pending_loads", 1) - 1

    def _reload_finished(self):
        """Clear the in-flight guard and, if a reload was requested while one was
        running, run exactly one more pass on the next event-loop tick."""
        self._reload_in_flight = False
        if self._reload_pending:
            self._reload_pending = False
            QTimer.singleShot(0, self._do_reload)

    def _maybe_finish_reload(self):
        # Called at the end of each render pipeline (items and packages). Only
        # once BOTH have truly drained do we hide the loader and let any
        # coalesced reload requested mid-render run.
        if getattr(self, "_items_render_done", False) and getattr(self, "_pkgs_render_done", False):
            if hasattr(self, "_loader"):
                self._loader.hide_overlay()
            self._reload_finished()

    # ------------------------------------------------------------------
    # Lazy pagination - MENU ITEMS pipeline
    # ------------------------------------------------------------------
    def _on_items_scroll_near_bottom(self, value):
        """Scrollbar handler: trigger loading the next items page when the user
        scrolls within 200px of the bottom."""
        if not hasattr(self, "menu_scroll"):
            return
        sb = self.menu_scroll.verticalScrollBar()
        if sb.maximum() - value < 200:
            self._load_more_items()

    def _load_more_items(self):
        """Append the next page of menu items. Serves from the in-memory cached
        remainder when available (no DB hit), otherwise fetches the next page on
        a background thread. Guarded against re-entrancy, end-of-list, active
        search (client filter only matches loaded rows), and rendering-in-progress
        to avoid corrupting the layout mid-batch."""
        if self._items_loading_more or not self._items_has_more:
            return
        # A client-side search filter only matches already-loaded rows, so we
        # don't paginate while one is active (see known limitation note).
        if getattr(self, "_filter_q", ""):
            return
        # Don't start appending to menu_cards_layout while the initial page's
        # own batch-render chain is still actively mutating it - scrolling right
        # after opening Menu used to hit this and corrupt the layout.
        if self._items_rendering:
            return
        self._items_loading_more = True
        if self._items_cached_remainder is not None:
            # Serve the next slice straight from the cached full list - no DB hit.
            more = self._items_cached_remainder[:self._items_page_size]
            self._items_cached_remainder = self._items_cached_remainder[self._items_page_size:]
            if not self._items_cached_remainder:
                self._items_has_more = False
            QTimer.singleShot(0, lambda: self._on_more_items_loaded(more))
            return
        run_async(self, repo.get_menu_items_page, self._on_more_items_loaded,
                  None, len(getattr(self, "_menu_items_data", []) or []), self._items_page_size)

    def _on_more_items_loaded(self, data):
        """Handle a fetched/cached next items page: mark end-of-list if a DB page
        came up short, extend the in-memory data list, and batch-render the new
        cards. No-op (releasing the load-more guard) when nothing came back."""
        from shiboken6 import isValid
        if not isValid(self):
            return
        new_rows = data or []
        if self._items_cached_remainder is None and len(new_rows) < self._items_page_size:
            self._items_has_more = False
        if not new_rows:
            self._items_loading_more = False
            return
        if not getattr(self, "_menu_items_data", None):
            self._menu_items_data = []
        self._menu_items_data.extend(new_rows)
        self._append_item_cards(new_rows)

    def _append_item_cards(self, new_rows):
        """Set up and start a batch-render chain that appends cards for `new_rows`
        (permissions hoisted once), bumping the render token so any stale chain
        cancels itself."""
        # The batch renderer inserts new cards before the trailing stretch
        # (see _insert_card_before_stretch); the stretch is never taken out of
        # the layout, so there's nothing to strip here.
        from utils.auth import SessionManager
        perms = (
            SessionManager.has_permission("menu", "edit"),
            SessionManager.has_permission("menu", "delete"),
        )
        self._items_render_token = getattr(self, "_items_render_token", 0) + 1
        self._items_render_queue = list(new_rows)
        self._items_render_perms = perms
        self._items_rendering = True
        self._render_next_items_batch(self._items_render_token)

    # ------------------------------------------------------------------
    # Lazy pagination - PACKAGES pipeline
    # ------------------------------------------------------------------
    def _on_pkgs_scroll_near_bottom(self, value):
        """Scrollbar handler: trigger loading the next packages page when the
        user scrolls within 200px of the bottom."""
        if not hasattr(self, "pkg_scroll"):
            return
        sb = self.pkg_scroll.verticalScrollBar()
        if sb.maximum() - value < 200:
            self._load_more_pkgs()

    def _load_more_pkgs(self):
        """Append the next page of packages — cached-remainder slice or
        background fetch — with the same re-entrancy/end-of-list/rendering
        guards as _load_more_items."""
        if self._pkgs_loading_more or not self._pkgs_has_more:
            return
        # Don't start appending to pkg_cards_layout while the initial page's own
        # batch-render chain is still actively mutating it - scrolling right
        # after opening Menu used to hit this and corrupt the layout.
        if self._pkgs_rendering:
            return
        self._pkgs_loading_more = True
        if self._pkgs_cached_remainder is not None:
            more = self._pkgs_cached_remainder[:self._pkgs_page_size]
            self._pkgs_cached_remainder = self._pkgs_cached_remainder[self._pkgs_page_size:]
            if not self._pkgs_cached_remainder:
                self._pkgs_has_more = False
            QTimer.singleShot(0, lambda: self._on_more_pkgs_loaded(more))
            return
        run_async(self, repo.get_packages_page, self._on_more_pkgs_loaded,
                  None, len(getattr(self, "_packages_data", []) or []), self._pkgs_page_size)

    def _on_more_pkgs_loaded(self, data):
        """Handle a fetched/cached next packages page: mark end-of-list if short,
        extend the data list, keep _packages_cache pointed at it (so len()-based
        offsets stay correct), and batch-render the new cards."""
        from shiboken6 import isValid
        if not isValid(self):
            return
        new_rows = data or []
        if self._pkgs_cached_remainder is None and len(new_rows) < self._pkgs_page_size:
            self._pkgs_has_more = False
        if not new_rows:
            self._pkgs_loading_more = False
            return
        if not getattr(self, "_packages_data", None):
            self._packages_data = []
        self._packages_data.extend(new_rows)
        # Keep the working cache in sync so len()-based offsets stay correct.
        self._packages_cache = self._packages_data
        self._append_pkg_cards(new_rows)

    def _append_pkg_cards(self, new_rows):
        """Set up and start a batch-render chain that appends package cards for
        `new_rows` (permissions hoisted once, render token bumped)."""
        # The batch renderer inserts new cards before the trailing stretch
        # (see _insert_card_before_stretch); the stretch is never taken out of
        # the layout, so there's nothing to strip here.
        from utils.auth import SessionManager
        perms = (
            SessionManager.has_permission("menu", "edit"),
            SessionManager.has_permission("menu", "delete"),
        )
        self._pkgs_render_token = getattr(self, "_pkgs_render_token", 0) + 1
        self._pkgs_render_queue = list(new_rows)
        self._pkgs_render_perms = perms
        self._pkgs_rendering = True
        self._render_next_pkgs_batch(self._pkgs_render_token)

    def _build_ui(self):
        """Build the page shell: title header, a QTabWidget holding the Menu
        Items and Packages tabs, and the shared loading overlay."""
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(20)

        header = QHBoxLayout()
        title = QLabel("Menu")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        header.addStretch()
        root.addLayout(header)

        self._tabs = QTabWidget()
        root.addWidget(self._tabs)

        self._build_menu_items_tab()
        self._build_packages_tab()
        self._loader = LoadingOverlay(self, "Loading menu items & packages...")

    def _build_menu_items_tab(self):
        """Build the Menu Items tab: toolbar (add/multi-add/import/export), the
        batch-select toolbar (select-all + delete-selected), and the scrollable
        card list wired to lazy pagination on scroll."""
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(0, 12, 0, 0)
        lay.setSpacing(12)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)

        # In-page search and category filter controls for Menu Items
        self._item_search_input = QLineEdit()
        self._item_search_input.setObjectName("searchBox")
        self._item_search_input.setPlaceholderText("Search dish by name...")
        self._item_search_input.addAction(
            get_icon("search", color="#94A3B8", size=QSize(14, 14)),
            QLineEdit.LeadingPosition,
        )
        self._item_search_input.setClearButtonEnabled(True)
        self._item_search_input.setFixedHeight(38)
        self._item_search_input.setMinimumWidth(220)
        self._item_search_input.textChanged.connect(self._on_item_search_changed)
        toolbar.addWidget(self._item_search_input)

        self._item_cat_filter = QComboBox()
        self._item_cat_filter.setFixedHeight(38)
        self._item_cat_filter.setMinimumWidth(160)
        self._item_cat_filter.addItem("All Categories")
        self._item_cat_filter.currentTextChanged.connect(self._on_item_cat_filter_changed)
        toolbar.addWidget(self._item_cat_filter)

        toolbar.addStretch()

        self.add_btn = QPushButton("  Add Item")
        self.add_btn.setObjectName("primaryButton")
        self.add_btn.setIcon(btn_icon_primary("plus"))
        self.add_btn.setIconSize(QSize(15, 15))
        self.add_btn.setCursor(Qt.PointingHandCursor)
        self.add_btn.clicked.connect(self._open_add_dialog)
        toolbar.addWidget(self.add_btn)

        self.multi_add_btn = QPushButton("  + Quick Multi-Add")
        self.multi_add_btn.setObjectName("secondaryButton")
        self.multi_add_btn.setCursor(Qt.PointingHandCursor)
        self.multi_add_btn.clicked.connect(self._open_multi_add_items_dialog)
        toolbar.addWidget(self.multi_add_btn)

        self.import_btn = QPushButton("  Import")
        self.import_btn.setObjectName("secondaryButton")
        self.import_btn.setIcon(btn_icon_secondary("export"))
        self.import_btn.setIconSize(QSize(15, 15))
        self.import_btn.setCursor(Qt.PointingHandCursor)
        self.import_btn.clicked.connect(self._open_import_items_dialog)
        toolbar.addWidget(self.import_btn)

        export_btn = QPushButton("  Export")
        export_btn.setObjectName("secondaryButton")
        export_btn.setIcon(btn_icon_secondary("export"))
        export_btn.setIconSize(QSize(15, 15))
        export_btn.setCursor(Qt.PointingHandCursor)
        export_btn.clicked.connect(self._export_menu_items)
        toolbar.addWidget(export_btn)

        lay.addLayout(toolbar)

        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(20, 20, 20, 20)
        card_layout.setSpacing(14)

        # Batch Selection Toolbar for Menu Items
        batch_toolbar = QHBoxLayout()
        batch_toolbar.setContentsMargins(4, 0, 4, 4)
        batch_toolbar.setSpacing(12)

        self._cb_select_all_items = QCheckBox("Select All")
        self._cb_select_all_items.setStyleSheet("QCheckBox { font-weight: 600; font-size: 13px; color: #9CA3AF; }")
        self._cb_select_all_items.stateChanged.connect(self._toggle_select_all_items)
        batch_toolbar.addWidget(self._cb_select_all_items)

        self._lbl_items_selected_count = QLabel("0 selected")
        self._lbl_items_selected_count.setStyleSheet("font-size: 12px; color: #6B7280; font-weight: 600;")
        batch_toolbar.addWidget(self._lbl_items_selected_count)

        batch_toolbar.addStretch()

        self._btn_delete_selected_items = QPushButton("  Delete Selected")
        self._btn_delete_selected_items.setIcon(btn_icon_red("trash"))
        self._btn_delete_selected_items.setIconSize(QSize(13, 13))
        self._btn_delete_selected_items.setCursor(Qt.PointingHandCursor)
        self._btn_delete_selected_items.setEnabled(False)
        self._btn_delete_selected_items.setStyleSheet(
            "QPushButton { background: rgba(225,29,72,0.15); border: 1px solid rgba(225,29,72,0.3); color: #E11D48; border-radius: 8px; padding: 6px 14px; font-weight: 600; font-size: 12px; }"
            "QPushButton:hover { background: rgba(225,29,72,0.25); border-color: #E11D48; }"
            "QPushButton:disabled { opacity: 0.35; background: rgba(255,255,255,0.04); border-color: transparent; color: #6B7280; }"
        )
        self._btn_delete_selected_items.clicked.connect(self._delete_selected_menu_items)
        batch_toolbar.addWidget(self._btn_delete_selected_items)

        card_layout.addLayout(batch_toolbar)

        div = QFrame()
        div.setObjectName("divider")
        div.setFixedHeight(1)
        card_layout.addWidget(div)

        self.menu_scroll = QScrollArea()
        self.menu_scroll.setWidgetResizable(True)
        self.menu_scroll.setFrameShape(QFrame.NoFrame)
        self.menu_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.menu_scroll.setStyleSheet("background: transparent;")

        self.menu_container = QWidget()
        self.menu_container.setStyleSheet("background: transparent;")
        self.menu_cards_layout = QVBoxLayout(self.menu_container)
        self.menu_cards_layout.setContentsMargins(0, 0, 10, 0)
        self.menu_cards_layout.setSpacing(12)

        self.menu_scroll.setWidget(self.menu_container)
        card_layout.addWidget(self.menu_scroll)
        lay.addWidget(card)

        # Load the next page of menu items when the user scrolls near the bottom.
        self.menu_scroll.verticalScrollBar().valueChanged.connect(self._on_items_scroll_near_bottom)

        self._tabs.addTab(tab, "Menu Items")

    def _build_packages_tab(self):
        """Build the Packages tab: toolbar (add/multi-add/import/template/export),
        the batch-select toolbar, and the scrollable card list wired to lazy
        pagination on scroll."""
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(0, 12, 0, 0)
        lay.setSpacing(12)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)

        # In-page search control for Packages
        self._pkg_search_input = QLineEdit()
        self._pkg_search_input.setObjectName("searchBox")
        self._pkg_search_input.setPlaceholderText("Search package by name...")
        self._pkg_search_input.addAction(
            get_icon("search", color="#94A3B8", size=QSize(14, 14)),
            QLineEdit.LeadingPosition,
        )
        self._pkg_search_input.setClearButtonEnabled(True)
        self._pkg_search_input.setFixedHeight(38)
        self._pkg_search_input.setMinimumWidth(240)
        self._pkg_search_input.textChanged.connect(self._on_pkg_search_changed)
        toolbar.addWidget(self._pkg_search_input)

        toolbar.addStretch()

        self.add_pkg_btn = QPushButton("  Add Package")
        self.add_pkg_btn.setObjectName("primaryButton")
        self.add_pkg_btn.setIcon(btn_icon_primary("plus"))
        self.add_pkg_btn.setIconSize(QSize(15, 15))
        self.add_pkg_btn.setCursor(Qt.PointingHandCursor)
        self.add_pkg_btn.clicked.connect(self._open_add_package_dialog)
        toolbar.addWidget(self.add_pkg_btn)

        self.multi_pkg_btn = QPushButton("  + Quick Multi-Add")
        self.multi_pkg_btn.setObjectName("secondaryButton")
        self.multi_pkg_btn.setCursor(Qt.PointingHandCursor)
        self.multi_pkg_btn.clicked.connect(self._open_multi_add_packages_dialog)
        toolbar.addWidget(self.multi_pkg_btn)

        self.import_pkg_btn = QPushButton("  Import")
        self.import_pkg_btn.setObjectName("secondaryButton")
        self.import_pkg_btn.setIcon(btn_icon_secondary("export"))
        self.import_pkg_btn.setIconSize(QSize(15, 15))
        self.import_pkg_btn.setCursor(Qt.PointingHandCursor)
        self.import_pkg_btn.clicked.connect(self._open_import_packages_dialog)
        toolbar.addWidget(self.import_pkg_btn)

        self.template_pkg_btn = QPushButton("  Template")
        self.template_pkg_btn.setObjectName("secondaryButton")
        self.template_pkg_btn.setIcon(btn_icon_secondary("export"))
        self.template_pkg_btn.setIconSize(QSize(15, 15))
        self.template_pkg_btn.setCursor(Qt.PointingHandCursor)
        self.template_pkg_btn.setToolTip("Download sample Excel template for importing packages")
        self.template_pkg_btn.clicked.connect(self._download_packages_template)
        toolbar.addWidget(self.template_pkg_btn)

        export_pkg_btn = QPushButton("  Export")
        export_pkg_btn.setObjectName("secondaryButton")
        export_pkg_btn.setIcon(btn_icon_secondary("export"))
        export_pkg_btn.setIconSize(QSize(15, 15))
        export_pkg_btn.setCursor(Qt.PointingHandCursor)
        export_pkg_btn.clicked.connect(self._export_packages)
        toolbar.addWidget(export_pkg_btn)

        lay.addLayout(toolbar)

        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(20, 20, 20, 20)
        card_layout.setSpacing(14)

        # Batch Selection Toolbar for Packages
        batch_toolbar = QHBoxLayout()
        batch_toolbar.setContentsMargins(4, 0, 4, 4)
        batch_toolbar.setSpacing(12)

        self._cb_select_all_pkgs = QCheckBox("Select All")
        self._cb_select_all_pkgs.setStyleSheet("QCheckBox { font-weight: 600; font-size: 13px; color: #9CA3AF; }")
        self._cb_select_all_pkgs.stateChanged.connect(self._toggle_select_all_packages)
        batch_toolbar.addWidget(self._cb_select_all_pkgs)

        self._lbl_pkgs_selected_count = QLabel("0 selected")
        self._lbl_pkgs_selected_count.setStyleSheet("font-size: 12px; color: #6B7280; font-weight: 600;")
        batch_toolbar.addWidget(self._lbl_pkgs_selected_count)

        batch_toolbar.addStretch()

        self._btn_delete_selected_pkgs = QPushButton("  Delete Selected")
        self._btn_delete_selected_pkgs.setIcon(btn_icon_red("trash"))
        self._btn_delete_selected_pkgs.setIconSize(QSize(13, 13))
        self._btn_delete_selected_pkgs.setCursor(Qt.PointingHandCursor)
        self._btn_delete_selected_pkgs.setEnabled(False)
        self._btn_delete_selected_pkgs.setStyleSheet(
            "QPushButton { background: rgba(225,29,72,0.15); border: 1px solid rgba(225,29,72,0.3); color: #E11D48; border-radius: 8px; padding: 6px 14px; font-weight: 600; font-size: 12px; }"
            "QPushButton:hover { background: rgba(225,29,72,0.25); border-color: #E11D48; }"
            "QPushButton:disabled { opacity: 0.35; background: rgba(255,255,255,0.04); border-color: transparent; color: #6B7280; }"
        )
        self._btn_delete_selected_pkgs.clicked.connect(self._delete_selected_packages)
        batch_toolbar.addWidget(self._btn_delete_selected_pkgs)

        card_layout.addLayout(batch_toolbar)

        div = QFrame()
        div.setObjectName("divider")
        div.setFixedHeight(1)
        card_layout.addWidget(div)

        self.pkg_scroll = QScrollArea()
        self.pkg_scroll.setWidgetResizable(True)
        self.pkg_scroll.setFrameShape(QFrame.NoFrame)
        self.pkg_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.pkg_scroll.setStyleSheet("background: transparent;")

        self.pkg_container = QWidget()
        self.pkg_container.setStyleSheet("background: transparent;")
        self.pkg_cards_layout = QVBoxLayout(self.pkg_container)
        self.pkg_cards_layout.setContentsMargins(0, 0, 10, 0)
        self.pkg_cards_layout.setSpacing(12)

        self.pkg_scroll.setWidget(self.pkg_container)
        card_layout.addWidget(self.pkg_scroll)
        lay.addWidget(card)

        # Load the next page of packages when the user scrolls near the bottom.
        self.pkg_scroll.verticalScrollBar().valueChanged.connect(self._on_pkgs_scroll_near_bottom)

        self._tabs.addTab(tab, "Packages")

    def _toggle_select_all_items(self, state):
        """Select-all checkbox handler for menu items: add every loaded item id
        to the selection (checked) or clear it, then sync all row checkboxes and
        the selection UI. Note: only currently-loaded rows are affected."""
        items = getattr(self, "_menu_items_data", []) or []
        if state == 2:  # Qt.Checked
            for item in items:
                if item.get("id"):
                    self._selected_item_ids.add(item["id"])
        else:
            self._selected_item_ids.clear()

        # Sync each row checkbox with signals blocked so this doesn't fire a
        # storm of per-row _on_item_checked callbacks.
        for cid, cb in self._item_checkboxes.items():
            cb.blockSignals(True)
            cb.setChecked(cid in self._selected_item_ids)
            cb.blockSignals(False)

        self._update_items_selection_ui()

    def _toggle_select_all_packages(self, state):
        """Select-all checkbox handler for packages (mirror of the items version)."""
        pkgs = getattr(self, "_packages_data", []) or []
        if state == 2:
            for p in pkgs:
                if p.get("id"):
                    self._selected_pkg_ids.add(p["id"])
        else:
            self._selected_pkg_ids.clear()

        for pid, cb in self._pkg_checkboxes.items():
            cb.blockSignals(True)
            cb.setChecked(pid in self._selected_pkg_ids)
            cb.blockSignals(False)

        self._update_pkgs_selection_ui()

    def _update_items_selection_ui(self):
        """Refresh the items 'N selected' label and enable/label/visibility of the
        Delete Selected button (respecting delete permission)."""
        from utils.auth import SessionManager
        can_delete = SessionManager.has_permission("menu", "delete")
        count = len(self._selected_item_ids)
        self._lbl_items_selected_count.setText(f"{count} selected")
        self._btn_delete_selected_items.setEnabled(can_delete and count > 0)
        self._btn_delete_selected_items.setVisible(can_delete)
        if count > 0:
            self._btn_delete_selected_items.setText(f"  Delete Selected ({count})")
        else:
            self._btn_delete_selected_items.setText("  Delete Selected")

    def _update_pkgs_selection_ui(self):
        """Refresh the packages 'N selected' label and Delete Selected button
        state (mirror of _update_items_selection_ui)."""
        from utils.auth import SessionManager
        can_delete = SessionManager.has_permission("menu", "delete")
        count = len(self._selected_pkg_ids)
        self._lbl_pkgs_selected_count.setText(f"{count} selected")
        self._btn_delete_selected_pkgs.setEnabled(can_delete and count > 0)
        self._btn_delete_selected_pkgs.setVisible(can_delete)
        if count > 0:
            self._btn_delete_selected_pkgs.setText(f"  Delete Selected ({count})")
        else:
            self._btn_delete_selected_pkgs.setText("  Delete Selected")

    def _on_item_search_changed(self, text):
        self._filter_q = text.strip().lower()
        self._populate_table()

    def _on_item_cat_filter_changed(self, text):
        self._populate_table()

    def _on_pkg_search_changed(self, text):
        self._filter_pkg_q = text.strip().lower()
        self._populate_packages_table()

    def _populate_item_category_filter(self):
        """Populate the category filter combobox with 'All Categories' + existing categories."""
        if not hasattr(self, "_item_cat_filter"):
            return
        current = self._item_cat_filter.currentText() or "All Categories"
        cats = set()
        items = getattr(self, "_menu_items_data", None)
        if items:
            for it in items:
                c = (it.get("category") or "").strip()
                if c:
                    cats.add(c)
        try:
            db_cats = repo.get_all_menu_categories()
            if db_cats:
                for c in db_cats:
                    if c:
                        cats.add(str(c).strip())
        except Exception:
            pass
        sorted_cats = ["All Categories"] + sorted(list(cats), key=lambda s: s.lower())
        self._item_cat_filter.blockSignals(True)
        self._item_cat_filter.clear()
        self._item_cat_filter.addItems(sorted_cats)
        idx = self._item_cat_filter.findText(current)
        if idx >= 0:
            self._item_cat_filter.setCurrentIndex(idx)
        else:
            self._item_cat_filter.setCurrentIndex(0)
        self._item_cat_filter.blockSignals(False)

    def _populate_table(self):
        """(Re)build the menu-items card list from _menu_items_data. Clears
        existing cards, applies the active search filter, bumps the render token
        (so a stale in-flight batch cancels itself), and either shows an empty
        state or kicks off the batched renderer. Updates are suspended during the
        teardown/setup to avoid flicker."""
        self.menu_container.setUpdatesEnabled(False)
        self._item_checkboxes.clear()
        try:
            while self.menu_cards_layout.count():
                item = self.menu_cards_layout.takeAt(0)
                if item.widget():
                    item.widget().hide()
                    item.widget().deleteLater()

            q = (self._item_search_input.text().strip().lower()
                 if hasattr(self, "_item_search_input")
                 else getattr(self, "_filter_q", "")).strip().lower()
            selected_cat = (self._item_cat_filter.currentText().strip()
                            if hasattr(self, "_item_cat_filter")
                            else "All Categories")
            self._filter_q = q

            items = getattr(self, "_menu_items_data", None)
            if items is None:
                items = repo.get_all_menu_items() or (menu_store.all_items() if hasattr(menu_store, "all_items") else [])

            filtered = []
            for i in items:
                cat = (i.get("category") or "").strip()
                if selected_cat and selected_cat != "All Categories" and cat.lower() != selected_cat.lower():
                    continue
                if q:
                    item_name = (i.get("item") or i.get("name") or "").lower()
                    pkg_name = (i.get("package") or "").lower()
                    cat_name = cat.lower()
                    if q not in item_name and q not in pkg_name and q not in cat_name:
                        continue
                filtered.append(i)
            items = filtered

            # Bump the render token; any in-flight batch from a previous call
            # will see the mismatch and cancel itself (prevents freeze/dupes on
            # rapid tab switches or repeated populates).
            self._items_render_token = getattr(self, "_items_render_token", 0) + 1

            if not items:
                empty_lbl = QLabel("No menu items found.")
                empty_lbl.setObjectName("subtitle")
                empty_lbl.setAlignment(Qt.AlignCenter)
                self.menu_cards_layout.addWidget(empty_lbl)
                self._update_items_selection_ui()
                # No batches will run - this pipeline is done immediately.
                self._items_rendering = False
                self._items_render_done = True
                self._maybe_finish_reload()
            else:
                # Hoist per-row-invariant permission checks out of the loop.
                from utils.auth import SessionManager
                perms = (
                    SessionManager.has_permission("menu", "edit"),
                    SessionManager.has_permission("menu", "delete"),
                )
                self._items_render_queue = list(items)
                self._items_render_perms = perms
                self._items_rendering = True
                self._render_next_items_batch(self._items_render_token)
        finally:
            self.menu_container.setUpdatesEnabled(True)

    @staticmethod
    def _insert_card_before_stretch(layout, card):
        """Append `card` to a vertical card layout, keeping any trailing stretch
        spacer at the very bottom (insert before it) instead of ever removing
        the spacer — repeatedly take()-ing/discarding the spacer was the
        suspected trigger for a native Qt memory-reuse crash."""
        # Insert just before a trailing stretch spacer if one exists, rather
        # than ever taking the spacer out of the layout - repeatedly
        # take()-ing and discarding a QLayoutItem/QSpacerItem was the suspected
        # trigger for a native Qt memory-reuse crash under heavy append churn.
        count = layout.count()
        if count > 0 and layout.itemAt(count - 1).widget() is None:
            layout.insertWidget(count - 1, card)
        else:
            layout.addWidget(card)

    def _render_next_items_batch(self, token, batch_size=15):
        """Render one batch of up to `batch_size` menu-item cards, then reschedule
        itself via a 0ms timer to yield to the event loop (keeps the UI
        responsive on large lists). `token` guards against stale chains: a batch
        whose token no longer matches the current render token aborts. When the
        queue drains it finalizes the stretch, marks the pipeline done, and
        pre-fetches the next page in the background."""
        # Cancel stale batches scheduled before a newer populate.
        if token != getattr(self, "_items_render_token", None):
            return
        queue = getattr(self, "_items_render_queue", [])
        if not queue:
            return
        perms = getattr(self, "_items_render_perms", None)
        self.menu_container.setUpdatesEnabled(False)
        try:
            batch = queue[:batch_size]
            del queue[:batch_size]
            for item in batch:
                m_card = self._create_menu_item_card(item, perms=perms)
                self._insert_card_before_stretch(self.menu_cards_layout, m_card)
        finally:
            self.menu_container.setUpdatesEnabled(True)
        if queue:
            # Yield to the event loop before the next batch so the UI stays
            # responsive instead of freezing for the whole build.
            QTimer.singleShot(0, lambda: self._render_next_items_batch(token, batch_size))
        else:
            # Add the trailing stretch only if one isn't already there (a
            # previous append cycle may have left one in place - we never
            # remove it, see _insert_card_before_stretch).
            count = self.menu_cards_layout.count()
            if count == 0 or self.menu_cards_layout.itemAt(count - 1).widget() is not None:
                self.menu_cards_layout.addStretch()
            self._update_items_selection_ui()
            # Items pipeline fully drained - mark done, clear the load-more
            # guard, and try to finish reload.
            self._items_loading_more = False
            self._items_rendering = False
            self._items_render_done = True
            self._maybe_finish_reload()
            # Keep quietly loading the next items page in the background
            # instead of waiting for the user to scroll - each page still
            # fetches on a background thread and renders in small yielded
            # batches, so this never blocks the UI; the short delay just
            # avoids competing with whatever the user is doing right after
            # a page finishes.
            if self._items_has_more and not self._items_loading_more:
                QTimer.singleShot(150, self._load_more_items)

    def _create_menu_item_card(self, item: dict, perms=None) -> QFrame:
        """Build one menu-item row card: select checkbox, thumbnail (or emoji
        fallback), name/category/package, price, colored status pill, and
        (permission-gated) Edit/Delete buttons. `perms` is an optional
        (can_edit, can_delete) tuple hoisted by the caller to avoid a permission
        lookup per card; if None it's resolved here. Double-click edits when
        allowed. Returns the assembled QFrame."""
        card = QFrame()
        card.setObjectName("entryCard")
        lay = QHBoxLayout(card)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(14)

        item_id = item.get("id")

        # Multi-select Checkbox
        chk = QCheckBox()
        chk.setChecked(item_id in self._selected_item_ids if item_id else False)
        chk.stateChanged.connect(lambda state, iid=item_id: self._on_item_checked(iid, state))
        if item_id:
            self._item_checkboxes[item_id] = chk
        lay.addWidget(chk)

        # Thumbnail preview
        img_val = item.get("image", "") or ""
        thumb_lbl = QLabel()
        thumb_lbl.setFixedSize(44, 44)
        thumb_lbl.setAlignment(Qt.AlignCenter)
        if img_val:
            pm = load_item_pixmap(img_val, size=44)
            if not pm.isNull():
                thumb_lbl.setPixmap(pm)
                thumb_lbl.setStyleSheet("border-radius: 8px; border: 1px solid rgba(255,255,255,0.12);")
            else:
                thumb_lbl.setText("🍽️")
                thumb_lbl.setStyleSheet("background: rgba(225, 29, 72, 0.08); border-radius: 8px; font-size: 16px;")
        else:
            thumb_lbl.setText("🍽️")
            thumb_lbl.setStyleSheet("background: rgba(255, 255, 255, 0.04); border-radius: 8px; font-size: 16px;")
        lay.addWidget(thumb_lbl)

        c1 = QVBoxLayout()
        c1.setSpacing(2)
        name_lbl = QLabel(highlight_html(item["item"], getattr(self, "_filter_q", "")))
        name_lbl.setTextFormat(Qt.RichText)
        name_lbl.setStyleSheet("font-weight: 700; font-size: 15px;")
        item_cat = item.get("category") or "General"
        item_pkg = item.get("package") or "Standard"
        cat_lbl = QLabel(f"Category: {item_cat}  |  Package: {item_pkg}")
        cat_lbl.setObjectName("subtitle")
        c1.addWidget(name_lbl)
        c1.addWidget(cat_lbl)
        lay.addLayout(c1, 3)

        item_price = float(item.get("price") or 0)
        price_lbl = QLabel(f"₱{item_price:,.2f}")
        price_lbl.setStyleSheet("font-weight: 800; font-size: 15px; color: #F59E0B;")
        lay.addWidget(price_lbl, alignment=Qt.AlignVCenter)

        status_colors = {"Available": "#22C55E", "Unavailable": "#EF4444", "Out of Stock": "#F97316", "Seasonal": "#F59E0B"}
        st = item.get("status") or "Available"
        s_color = status_colors.get(st, "#9CA3AF")
        status_lbl = QLabel(st)
        status_lbl.setStyleSheet(f"font-weight: 700; font-size: 11px; color: {s_color}; padding: 4px 10px; background: rgba(255,255,255,0.05); border-radius: 8px;")
        lay.addWidget(status_lbl, alignment=Qt.AlignVCenter)

        if perms is not None:
            can_edit, can_delete = perms
        else:
            from utils.auth import SessionManager
            can_edit = SessionManager.has_permission("menu", "edit")
            can_delete = SessionManager.has_permission("menu", "delete")

        actions_w = QFrame()
        actions_w.setStyleSheet("background: transparent;")
        actions_l = QHBoxLayout(actions_w)
        actions_l.setContentsMargins(0, 0, 0, 0)
        actions_l.setSpacing(6)

        edit_btn = QPushButton()
        edit_btn.setIcon(get_icon("edit", color="#38BDF8" if can_edit else "#4B5563", size=QSize(14, 14)))
        edit_btn.setIconSize(QSize(14, 14))
        edit_btn.setFixedSize(32, 32)
        edit_btn.setToolTip("Edit menu item" if can_edit else "Permission required to edit")
        edit_btn.setStyleSheet(
            "QPushButton { background: rgba(56, 189, 248, 0.12); border: 1px solid rgba(56, 189, 248, 0.3); border-radius: 6px; } "
            "QPushButton:hover { background: rgba(56, 189, 248, 0.25); border-color: #38BDF8; }"
        )
        edit_btn.setCursor(Qt.PointingHandCursor if can_edit else Qt.ForbiddenCursor)
        edit_btn.setEnabled(can_edit)
        edit_btn.clicked.connect(lambda _, it=item: self._edit_item_dict(it))

        del_btn = QPushButton()
        del_btn.setIcon(btn_icon_red("trash") if can_delete else get_icon("trash", color="#4B5563", size=QSize(14, 14)))
        del_btn.setIconSize(QSize(14, 14))
        del_btn.setFixedSize(32, 32)
        del_btn.setStyleSheet(
            "QPushButton { background: rgba(239, 68, 68, 0.12); border: 1px solid rgba(239, 68, 68, 0.3); border-radius: 6px; } "
            "QPushButton:hover { background: rgba(239, 68, 68, 0.25); border-color: #EF4444; }"
        )
        del_btn.setCursor(Qt.PointingHandCursor if can_delete else Qt.ForbiddenCursor)
        del_btn.setEnabled(can_delete)
        del_btn.setToolTip("Delete menu item" if can_delete else "Permission required to delete")
        del_btn.clicked.connect(lambda _, it=item: self._delete_item_dict(it))

        if can_edit:
            actions_l.addWidget(edit_btn)
        if can_delete:
            actions_l.addWidget(del_btn)

        if can_edit or can_delete:
            lay.addWidget(actions_w)

        if can_edit:
            card.mouseDoubleClickEvent = lambda _, it=item: self._edit_item_dict(it)

        return card

    def _on_item_checked(self, item_id: int, state: int):
        """Per-row checkbox handler: add/remove the id from the selection set and
        refresh the selection UI (state == 2 is Qt.Checked)."""
        if not item_id:
            return
        if state == 2:
            self._selected_item_ids.add(item_id)
        else:
            self._selected_item_ids.discard(item_id)
        self._update_items_selection_ui()

    def _edit_item_dict(self, item: dict):
        """Open MenuItemDialog to edit `item`; on accept, persist via repo, reload
        the list, and broadcast data_changed. Permission-gated (shows Access
        Denied otherwise)."""
        from utils.auth import SessionManager
        if not SessionManager.has_permission("menu", "edit"):
            QMessageBox.warning(self, "Access Denied", "Your account does not have permission to edit menu items.")
            return
        dlg = MenuItemDialog(self, item_data=item)
        if dlg.exec() == QDialog.Accepted:
            result = dlg.get_result()
            if result and item.get("id"):
                repo.update_menu_item(item["id"], result)
                self._menu_items_data = repo.get_all_menu_items() or menu_store.all_items()
                self._populate_table()
                try:
                    from utils.signals import app_events
                    app_events().data_changed.emit()
                except Exception:
                    pass
                success(self, message="Menu item updated successfully.")

    def _delete_item_dict(self, item: dict):
        """Delete a single menu item after a confirm prompt; reload and broadcast
        data_changed on success. Permission-gated."""
        from utils.auth import SessionManager
        if not SessionManager.has_permission("menu", "delete"):
            QMessageBox.warning(self, "Access Denied", "Your account does not have permission to delete menu items.")
            return
        item_name = item.get("item", "")
        item_id = item.get("id")
        if not confirm(self, title="Delete Menu Item",
                       message=f"Are you sure you want to delete '{item_name}'? This cannot be undone.",
                       confirm_label="Delete", danger=True):
            return
        repo.delete_menu_item(item_id)
        self._menu_items_data = repo.get_all_menu_items() or menu_store.all_items()
        self._populate_table()
        try:
            from utils.signals import app_events
            app_events().data_changed.emit()
        except Exception:
            pass
        success(self, message="Menu item deleted successfully.")

    def _delete_selected_menu_items(self):
        """Batch-delete all checked menu items after a confirm prompt, clear the
        selection, reload, and broadcast data_changed. Permission-gated."""
        from utils.auth import SessionManager
        if not SessionManager.has_permission("menu", "delete"):
            QMessageBox.warning(self, "Access Denied", "Your account does not have permission to delete menu items.")
            return
        if not self._selected_item_ids:
            return
        count = len(self._selected_item_ids)
        if not confirm(self, title="Delete Multiple Menu Items",
                       message=f"Are you sure you want to permanently delete {count} selected menu item(s)?\nThis cannot be undone.",
                       confirm_label=f"Delete {count} Items", danger=True):
            return

        deleted = repo.delete_multiple_menu_items(list(self._selected_item_ids))
        self._selected_item_ids.clear()
        self.reload()
        try:
            from utils.signals import app_events
            app_events().data_changed.emit()
        except Exception:
            pass
        success(self, message=f"Successfully deleted {deleted} menu item(s).")

    def _open_add_dialog(self):
        """Open MenuItemDialog to add a new item; persist, reload, and broadcast
        on accept. Permission-gated (create)."""
        from utils.auth import SessionManager
        if not SessionManager.has_permission("menu", "create"):
            QMessageBox.warning(self, "Access Denied", "Your account does not have permission to add menu items.")
            return
        dlg = MenuItemDialog(self)
        if dlg.exec() == QDialog.Accepted:
            result = dlg.get_result()
            if result:
                from utils.data_cache import DataCache
                DataCache.invalidate("menu_items")
                repo.add_menu_item(result)
                self._menu_items_data = repo.get_all_menu_items() or (menu_store.all_items() if hasattr(menu_store, "all_items") else [])
                self._populate_item_category_filter()
                self._populate_table()
                try:
                    from utils.signals import app_events
                    app_events().data_changed.emit()
                except Exception:
                    pass
                success(self, message="Menu item added successfully.")

    def _open_multi_add_items_dialog(self):
        """Open the bulk-add grid for menu items; reload and report the count on
        accept. Permission-gated (create)."""
        from utils.auth import SessionManager
        if not SessionManager.has_permission("menu", "create"):
            QMessageBox.warning(self, "Access Denied", "Your account does not have permission to add menu items.")
            return
        dlg = AddMultipleMenuItemsDialog(self)
        if dlg.exec():
            self.reload()
            try:
                from utils.signals import app_events
                app_events().data_changed.emit()
            except Exception:
                pass
            success(self, message=f"Added {dlg._added_count} menu item(s) successfully.")

    def _open_import_items_dialog(self):
        """Launch the import wizard scoped to menu items; reload on completion.
        Permission-gated (create)."""
        from utils.auth import SessionManager
        if not SessionManager.has_permission("menu", "create"):
            QMessageBox.warning(self, "Access Denied", "Your account does not have permission to import menu items.")
            return
        from components.import_dialog import ImportWizardDialog
        dlg = ImportWizardDialog(default_entity="menu_items", parent=self)
        if dlg.exec():
            self.reload()
            try:
                from utils.signals import app_events
                app_events().data_changed.emit()
            except Exception:
                pass

    def _export_menu_items(self):
        """Export the currently-loaded menu items to a user-chosen CSV file
        (UTF-8 with BOM so Excel reads accents/₱ correctly)."""
        import csv
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(self, "Export Menu Items", "menu_items.csv", "CSV Files (*.csv)")
        if not path:
            return
        items = getattr(self, "_menu_items_data", []) or []
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["Item Name", "Category", "Package", "Price", "Status", "Description"])
            for it in items:
                writer.writerow([it.get("item", ""), it.get("category", ""), it.get("package", ""), it.get("price", 0), it.get("status", ""), it.get("description", "")])
        prompt_file_saved(self, path, title="Menu Items Exported", message="Menu items list exported successfully.")

    def _populate_packages_table(self):
        """(Re)build the packages card list from _packages_cache — packages
        counterpart of _populate_table. Clears existing cards, bumps the render
        token, and either shows an empty state or starts the batched renderer."""
        if hasattr(self, "pkg_container"):
            self.pkg_container.setUpdatesEnabled(False)
        self._pkg_checkboxes.clear()
        try:
            while self.pkg_cards_layout.count():
                item = self.pkg_cards_layout.takeAt(0)
                if item.widget():
                    item.widget().hide()
                    item.widget().deleteLater()

            packages = getattr(self, "_packages_cache", None)
            if packages is None:
                packages = repo.get_all_packages()
            self._packages_data = packages

            pkg_q = (self._pkg_search_input.text().strip().lower()
                     if hasattr(self, "_pkg_search_input")
                     else getattr(self, "_filter_pkg_q", "")).strip().lower()
            self._filter_pkg_q = pkg_q

            if pkg_q:
                packages = [p for p in packages if pkg_q in (p.get("name") or "").lower() or pkg_q in (p.get("description") or "").lower()]

            # Bump the render token so any in-flight batch from a previous
            # call cancels itself (avoids freeze/dupes on rapid populates).
            self._pkgs_render_token = getattr(self, "_pkgs_render_token", 0) + 1

            if not packages:
                empty_lbl = QLabel("No packages found.")
                empty_lbl.setStyleSheet("color: #9CA3AF; font-size: 13px; padding: 24px;")
                empty_lbl.setAlignment(Qt.AlignCenter)
                self.pkg_cards_layout.addWidget(empty_lbl)
                self.pkg_cards_layout.addStretch()
                self._update_pkgs_selection_ui()
                # No batches will run - this pipeline is done immediately.
                self._pkgs_rendering = False
                self._pkgs_render_done = True
                self._maybe_finish_reload()
            else:
                # Hoist per-row-invariant permission checks out of the loop.
                from utils.auth import SessionManager
                perms = (
                    SessionManager.has_permission("menu", "edit"),
                    SessionManager.has_permission("menu", "delete"),
                )
                self._pkgs_render_queue = list(packages)
                self._pkgs_render_perms = perms
                self._pkgs_rendering = True
                self._render_next_pkgs_batch(self._pkgs_render_token)
        finally:
            if hasattr(self, "pkg_container"):
                self.pkg_container.setUpdatesEnabled(True)

    def _render_next_pkgs_batch(self, token, batch_size=15):
        """Render one batch of package cards then yield to the event loop, exactly
        like _render_next_items_batch but for the packages pipeline (same
        token-based stale-chain guard, stretch finalization, and background
        pre-fetch of the next page)."""
        # Cancel stale batches scheduled before a newer populate.
        if token != getattr(self, "_pkgs_render_token", None):
            return
        queue = getattr(self, "_pkgs_render_queue", [])
        if not queue:
            return
        perms = getattr(self, "_pkgs_render_perms", None)
        if hasattr(self, "pkg_container"):
            self.pkg_container.setUpdatesEnabled(False)
        try:
            batch = queue[:batch_size]
            del queue[:batch_size]
            for pkg in batch:
                p_card = self._create_package_card(pkg, perms=perms)
                self._insert_card_before_stretch(self.pkg_cards_layout, p_card)
        finally:
            if hasattr(self, "pkg_container"):
                self.pkg_container.setUpdatesEnabled(True)
        if queue:
            # Yield to the event loop between batches to keep the UI responsive.
            QTimer.singleShot(0, lambda: self._render_next_pkgs_batch(token, batch_size))
        else:
            # Add the trailing stretch only if one isn't already there (a
            # previous append cycle may have left one in place - we never
            # remove it, see _insert_card_before_stretch).
            count = self.pkg_cards_layout.count()
            if count == 0 or self.pkg_cards_layout.itemAt(count - 1).widget() is not None:
                self.pkg_cards_layout.addStretch()
            self._update_pkgs_selection_ui()
            # Packages pipeline fully drained - mark done, clear the load-more
            # guard, and try to finish reload.
            self._pkgs_loading_more = False
            self._pkgs_rendering = False
            self._pkgs_render_done = True
            self._maybe_finish_reload()
            # Keep quietly loading the next packages page in the background
            # instead of waiting for the user to scroll - each page still
            # fetches on a background thread and renders in small yielded
            # batches, so this never blocks the UI; the short delay just
            # avoids competing with whatever the user is doing right after
            # a page finishes.
            if self._pkgs_has_more and not self._pkgs_loading_more:
                QTimer.singleShot(150, self._load_more_pkgs)

    def _create_package_card(self, pkg: dict, perms=None) -> QFrame:
        """Build one package row card: select checkbox, image thumbnail (or 📦
        fallback), name/description, an items summary (first few dish names +
        overflow count), price/pax and min pax, and permission-gated Edit/Delete
        buttons. If the package's items weren't preloaded they're fetched lazily
        here. `perms` is an optional hoisted (can_edit, can_delete) tuple.
        Returns the assembled QFrame."""
        card = QFrame()
        card.setObjectName("entryCard")
        lay = QHBoxLayout(card)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(14)

        pkg_id = pkg.get("id")

        # Multi-select Checkbox
        chk = QCheckBox()
        chk.setChecked(pkg_id in self._selected_pkg_ids if pkg_id else False)
        chk.stateChanged.connect(lambda state, pid=pkg_id: self._on_pkg_checked(pid, state))
        if pkg_id:
            self._pkg_checkboxes[pkg_id] = chk
        lay.addWidget(chk)

        # Package image thumbnail
        pkg_img = pkg.get("image", "") or ""
        pkg_thumb = QLabel()
        pkg_thumb.setFixedSize(48, 48)
        pkg_thumb.setAlignment(Qt.AlignCenter)
        if pkg_img:
            pm = load_item_pixmap(pkg_img, size=48)
            if not pm.isNull():
                pkg_thumb.setPixmap(pm)
                pkg_thumb.setStyleSheet("border-radius: 8px; border: 1px solid rgba(255,255,255,0.12);")
            else:
                pkg_thumb.setText("📦")
                pkg_thumb.setStyleSheet("background: rgba(225, 29, 72, 0.08); border-radius: 8px; font-size: 18px;")
        else:
            pkg_thumb.setText("📦")
            pkg_thumb.setStyleSheet("background: rgba(255, 255, 255, 0.04); border-radius: 8px; font-size: 18px;")
        lay.addWidget(pkg_thumb)

        c1 = QVBoxLayout()
        c1.setSpacing(2)
        badge_html = ""
        if pkg.get("is_set"):
            badge_html = " <span style='background:rgba(245,158,11,0.2); color:#F59E0B; font-size:11px; padding:2px 6px; border-radius:4px; font-weight:700;'>Food Set</span>"
        elif pkg.get("is_food_service"):
            badge_html = " <span style='background:rgba(6,182,212,0.2); color:#06B6D4; font-size:11px; padding:2px 6px; border-radius:4px; font-weight:700;'>Food &amp; Services</span>"
        name_lbl = QLabel(highlight_html(pkg["name"], getattr(self, "_filter_pkg_q", getattr(self, "_filter_q", ""))) + badge_html)
        name_lbl.setTextFormat(Qt.RichText)
        name_lbl.setStyleSheet("font-weight: 700; font-size: 15px;")
        # Inclusions checklist takes over as the "what's included" display -
        # falls back to the old free-text description for packages that
        # haven't had their inclusions filled in yet.
        try:
            pkg_inclusions = repo.get_package_inclusions(pkg["id"]) if pkg.get("id") else []
        except Exception:
            pkg_inclusions = []
        if pkg_inclusions:
            desc_lbl = QLabel(
                "<br>".join(f"✓ {highlight_html(i['label'], getattr(self, '_filter_pkg_q', getattr(self, '_filter_q', '')))}" for i in pkg_inclusions)
            )
            desc_lbl.setTextFormat(Qt.RichText)
        else:
            desc_lbl = QLabel(pkg.get("description", "No description"))
        desc_lbl.setObjectName("subtitle")
        desc_lbl.setWordWrap(True)
        c1.addWidget(name_lbl)
        c1.addWidget(desc_lbl)
        lay.addLayout(c1, 3)

        pkg_items = pkg.get("items")
        if pkg_items is None and pkg.get("id"):
            pkg_items = repo.get_package_items(pkg["id"])
        pkg_items = pkg_items or []
        item_count = len(pkg_items)
        if item_count > 0:
            names = ", ".join(i.get("item_name", "") for i in pkg_items[:3] if i.get("item_name"))
            if item_count > 3:
                names += f" +{item_count - 3} more"
            items_str = f"📦 {item_count} items ({names})"
        else:
            items_str = "📦 No items"
        items_lbl = QLabel(items_str)
        items_lbl.setObjectName("subtitle")
        items_lbl.setWordWrap(True)
        lay.addWidget(items_lbl, 2)

        p_info = QVBoxLayout()
        p_info.setSpacing(2)
        p_val = QLabel(f"₱{float(pkg.get('price_per_pax') or 0):,.2f} / pax")
        p_val.setStyleSheet("font-weight: 800; font-size: 14px; color: #F59E0B;")
        min_p = QLabel(f"Min: {pkg.get('min_pax', 1)} pax")
        min_p.setStyleSheet("font-size: 11px; color: #6B7280;")
        p_info.addWidget(p_val)
        p_info.addWidget(min_p)
        lay.addLayout(p_info, 2)

        from utils.auth import SessionManager
        if perms is not None:
            can_edit, can_delete = perms
        else:
            can_edit = SessionManager.has_permission("menu", "edit")
            can_delete = SessionManager.has_permission("menu", "delete")

        actions_w = QFrame()
        actions_w.setStyleSheet("background: transparent;")
        actions_l = QHBoxLayout(actions_w)
        actions_l.setContentsMargins(0, 0, 0, 0)
        actions_l.setSpacing(6)

        edit_btn = QPushButton()
        edit_btn.setIcon(get_icon("edit", color="#38BDF8" if can_edit else "#4B5563", size=QSize(14, 14)))
        edit_btn.setIconSize(QSize(14, 14))
        edit_btn.setFixedSize(32, 32)
        edit_btn.setStyleSheet(
            "QPushButton { background: rgba(56, 189, 248, 0.12); border: 1px solid rgba(56, 189, 248, 0.3); border-radius: 6px; } "
            "QPushButton:hover { background: rgba(56, 189, 248, 0.25); border-color: #38BDF8; }"
        )
        edit_btn.setCursor(Qt.PointingHandCursor if can_edit else Qt.ForbiddenCursor)
        edit_btn.setEnabled(can_edit)
        edit_btn.setToolTip("Edit package" if can_edit else "Permission required to edit")
        edit_btn.clicked.connect(lambda _, p=pkg: self._edit_package_dict(p))

        del_btn = QPushButton()
        del_btn.setIcon(btn_icon_red("trash") if can_delete else get_icon("trash", color="#4B5563", size=QSize(14, 14)))
        del_btn.setIconSize(QSize(14, 14))
        del_btn.setFixedSize(32, 32)
        del_btn.setStyleSheet(
            "QPushButton { background: rgba(239, 68, 68, 0.12); border: 1px solid rgba(239, 68, 68, 0.3); border-radius: 6px; } "
            "QPushButton:hover { background: rgba(239, 68, 68, 0.25); border-color: #EF4444; }"
        )
        del_btn.setCursor(Qt.PointingHandCursor if can_delete else Qt.ForbiddenCursor)
        del_btn.setEnabled(can_delete)
        del_btn.setToolTip("Delete package" if can_delete else "Permission required to delete")
        del_btn.clicked.connect(lambda _, p=pkg: self._delete_package_dict(p))

        if can_edit:
            actions_l.addWidget(edit_btn)
        if can_delete:
            actions_l.addWidget(del_btn)

        if can_edit or can_delete:
            lay.addWidget(actions_w)

        if can_edit:
            card.mouseDoubleClickEvent = lambda _, p=pkg: self._edit_package_dict(p)

        return card

    def _on_pkg_checked(self, pkg_id: int, state: int):
        """Per-row checkbox handler for packages (mirror of _on_item_checked)."""
        if not pkg_id:
            return
        if state == 2:
            self._selected_pkg_ids.add(pkg_id)
        else:
            self._selected_pkg_ids.discard(pkg_id)
        self._update_pkgs_selection_ui()

    def _open_add_package_dialog(self):
        """Open PackageDialog to add a package; on accept persist the package and
        (separately) its items and buckets, then reload. Warns if the DB rejects
        the insert (e.g. duplicate name). Permission-gated (create)."""
        from utils.auth import SessionManager
        if not SessionManager.has_permission("menu", "create"):
            QMessageBox.warning(self, "Access Denied", "Your account does not have permission to add packages.")
            return
        dlg = PackageDialog(self)
        if dlg.exec() == QDialog.Accepted:
            result = dlg.get_result()
            if result:
                pkg_id = repo.add_package(result)
                if pkg_id:
                    # Items/buckets are stored in separate join tables keyed by
                    # the newly-created package id.
                    repo.set_package_items(pkg_id, result.get("items", []))
                    repo.set_package_buckets(pkg_id, result.get("buckets", []))
                    repo.set_package_inclusions(pkg_id, result.get("inclusions", []))
                    # Food Set flag: not a repository.py field, so persisted
                    # directly here via repo.db (utils/repository.py is not modified).
                    try:
                        repo.db.execute(
                            "UPDATE packages SET pkg_is_set = %s, pkg_is_food_service = %s WHERE pkg_id = %s",
                            (1 if result.get("is_set") else 0, 1 if result.get("is_food_service") else 0, pkg_id),
                        )
                    except Exception as exc:
                        print(f"[menu_page] failed to persist pkg_is_set/pkg_is_food_service: {exc}")
                    self._packages_cache = repo.get_all_packages()
                    self._populate_packages_table()
                    try:
                        from utils.signals import app_events
                        app_events().data_changed.emit()
                    except Exception:
                        pass
                    success(self, message="Package added successfully.")
                else:
                    QMessageBox.warning(self, "Error", "Failed to add package. Name may already exist.")

    def _open_multi_add_packages_dialog(self):
        """Open the bulk-add grid for packages; reload and report the count on
        accept. Permission-gated (create)."""
        from utils.auth import SessionManager
        if not SessionManager.has_permission("menu", "create"):
            QMessageBox.warning(self, "Access Denied", "Your account does not have permission to add packages.")
            return
        dlg = AddMultiplePackagesDialog(self)
        if dlg.exec():
            self.reload()
            try:
                from utils.signals import app_events
                app_events().data_changed.emit()
            except Exception:
                pass
            success(self, message=f"Added {dlg._added_count} package(s) successfully.")

    def _open_import_packages_dialog(self):
        """Launch the import wizard scoped to packages; reload on completion.
        Permission-gated (create)."""
        from utils.auth import SessionManager
        if not SessionManager.has_permission("menu", "create"):
            QMessageBox.warning(self, "Access Denied", "Your account does not have permission to import packages.")
            return
        from components.import_dialog import ImportWizardDialog
        dlg = ImportWizardDialog(default_entity="packages", parent=self)
        if dlg.exec():
            self.reload()
            try:
                from utils.signals import app_events
                app_events().data_changed.emit()
            except Exception:
                pass

    def _download_packages_template(self):
        """Save a sample Excel/CSV import template for packages to a user-chosen
        path (delegates generation to utils.importer)."""
        from PySide6.QtWidgets import QFileDialog
        from utils import importer
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Packages Import Template",
            "packages_import_template.xlsx",
            "Excel Spreadsheet (*.xlsx);;CSV Spreadsheet (*.csv)"
        )
        if not path:
            return
        err = importer.generate_sample_csv("packages", path)
        if not err:
            prompt_file_saved(
                self,
                path,
                title="Template Saved",
                message="Packages import template saved successfully. Fill in your package details and click Import anytime."
            )
        else:
            QMessageBox.warning(self, "Save Failed", f"Could not generate template: {err}")

    def _export_packages(self):
        """Export the currently-loaded packages to a user-chosen CSV file
        (UTF-8-with-BOM for Excel compatibility)."""
        import csv
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(self, "Export Packages", "packages.csv", "CSV Files (*.csv)")
        if not path:
            return
        pkgs = getattr(self, "_packages_data", []) or []
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["Package Name", "Price per Pax", "Min Pax", "Description"])
            for p in pkgs:
                writer.writerow([p.get("name", ""), p.get("price_per_pax", 0), p.get("min_pax", 1), p.get("description", "")])
        prompt_file_saved(self, path, title="Packages Exported", message="Packages list exported successfully.")

    def _edit_package_dict(self, pkg: dict):
        """Open PackageDialog to edit `pkg`; on accept update the package row and
        re-set its items and buckets, then reload. Permission-gated (edit)."""
        from utils.auth import SessionManager
        if not SessionManager.has_permission("menu", "edit"):
            QMessageBox.warning(self, "Access Denied", "Your account does not have permission to edit packages.")
            return
        dlg = PackageDialog(self, pkg_data=pkg)
        if dlg.exec() == QDialog.Accepted:
            result = dlg.get_result()
            if result and pkg.get("id"):
                ok = repo.update_package(pkg["id"], result)
                if ok:
                    repo.set_package_items(pkg["id"], result.get("items", []))
                    repo.set_package_buckets(pkg["id"], result.get("buckets", []))
                    repo.set_package_inclusions(pkg["id"], result.get("inclusions", []))
                    # Food Set flag: not a repository.py field, so persisted
                    # directly here via repo.db (utils/repository.py is not modified).
                    try:
                        repo.db.execute(
                            "UPDATE packages SET pkg_is_set = %s, pkg_is_food_service = %s WHERE pkg_id = %s",
                            (1 if result.get("is_set") else 0, 1 if result.get("is_food_service") else 0, pkg["id"]),
                        )
                    except Exception as exc:
                        print(f"[menu_page] failed to persist pkg_is_set/pkg_is_food_service: {exc}")
                    self._packages_cache = repo.get_all_packages()
                    self._populate_packages_table()
                    try:
                        from utils.signals import app_events
                        app_events().data_changed.emit()
                    except Exception:
                        pass
                    success(self, message="Package updated successfully.")
                else:
                    QMessageBox.warning(self, "Error", "Failed to update package.")

    def _delete_package_dict(self, pkg: dict):
        """Delete a single package after confirmation. The repo refuses to delete
        packages still linked to bookings; in that case a 'Cannot Delete' warning
        is shown instead. Reloads and broadcasts on success. Permission-gated."""
        from utils.auth import SessionManager
        if not SessionManager.has_permission("menu", "delete"):
            QMessageBox.warning(self, "Access Denied", "Your account does not have permission to delete packages.")
            return
        pkg_name = pkg.get("name", "")
        if not confirm(self, title="Delete Package",
                       message=f"Delete package '{pkg_name}'? Packages linked to existing bookings cannot be deleted.",
                       confirm_label="Delete", danger=True):
            return
        ok = repo.delete_package(pkg.get("id"))
        if ok:
            self._packages_cache = repo.get_all_packages()
            self._populate_packages_table()
            try:
                from utils.signals import app_events
                app_events().data_changed.emit()
            except Exception:
                pass
            success(self, message="Package deleted successfully.")
        else:
            QMessageBox.warning(self, "Cannot Delete",
                                "This package is linked to existing bookings and cannot be deleted.")

    def _delete_selected_packages(self):
        """Batch-delete all checked packages after confirmation (packages linked
        to bookings are skipped by the repo), clear the selection, reload, and
        broadcast. Permission-gated. `deleted` reflects how many actually went."""
        from utils.auth import SessionManager
        if not SessionManager.has_permission("menu", "delete"):
            QMessageBox.warning(self, "Access Denied", "Your account does not have permission to delete packages.")
            return
        if not self._selected_pkg_ids:
            return
        count = len(self._selected_pkg_ids)
        if not confirm(self, title="Delete Multiple Packages",
                       message=f"Are you sure you want to delete {count} selected package(s)?\nPackages linked to existing bookings cannot be deleted.",
                       confirm_label=f"Delete {count} Packages", danger=True):
            return

        deleted = repo.delete_multiple_packages(list(self._selected_pkg_ids))
        self._selected_pkg_ids.clear()
        self.reload()
        try:
            from utils.signals import app_events
            app_events().data_changed.emit()
        except Exception:
            pass
        success(self, message=f"Successfully deleted {deleted} package(s).")

    def filter_search(self, text):
        """Apply a client-side search filter (matches name/category/package on
        loaded rows). If the search just cleared and a background refresh was
        deferred while searching, do a full reload for fresh data; otherwise just
        re-render the current data through the filter. Note: filtering only
        matches already-loaded rows (pagination is paused while a filter is on)."""
        q = text.lower()
        self._filter_q = q
        # If the search just cleared and a background refresh was deferred while
        # searching, do a full reload so the data is fresh; otherwise re-render.
        if not q.strip() and getattr(self, "_reload_deferred", False):
            self._reload_deferred = False
            self._do_reload()
            return
        self._populate_table()

