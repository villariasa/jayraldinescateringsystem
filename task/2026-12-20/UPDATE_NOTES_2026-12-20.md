# Update Notes — 2026-12-20

> **Current Release:** `v4.8.9`  
> **Repository:** `villariasa/jayraldinescateringsystem`

---

## Summary of Recent Enhancements & Fixes

### 1. Desktop App (`Catering_Present`)
- **Menu Selection UI:** Upgraded `PackageMenuSelectionDialog` with dynamic database-driven category tabs, live per-tab selection badges, cross-category search, and pinned quota bar.
- **Inline Booking & Bulk Order Pages:** Converted New/Edit Booking and Quick Multi-Order from popup modals into inline pages inside `BookingPage` (`QStackedWidget`) with a back button, plus double-click save protection and `LoadingOverlay` progress.
- **Hover Sidebar:** Defaulted the left navigation sidebar to minimized icon-only mode with smooth hover expand/collapse (`enterEvent`/`leaveEvent`) and removed the manual collapse button.
- **Settings Tabs:** Organized the Settings screen into 5 clean tabs (`Account & Users`, `Business & Sales`, `Booking & Menu`, `Email & Devices`, `System & Backups`).
- **Warm Light Mode:** Updated `light_mode` in `utils/palette.py` to warm cream/linen/stone tones (`#F3EFEA` / `#FAF7F2` / `#292524`).
- **Tailwind SVG Icons:** Replaced Unicode keyboard emojis across pages/tabs/buttons with `utils/icons.py` SVG icons.
- **Input & Scroll UX:** Fixed input text clipping (`padding: 6px 12px` in `main.qss`/`light.qss`) and blocked accidental mouse-wheel value changes across all spinboxes, date/time fields, and dropdowns (`utils/input_activation_guard.py`).
- **Calendar & Billing Layout:** Made Calendar `DayCell` responsive for smaller monitors (`EVENTS_CAP = 1` when compact), wrapped payment badges on Daily Schedule cards, and aligned Billing toolbar, KPI labels, `ON PROCESS` aggregation, and invoice card columns.
- **Performance & Client DB Stability (`v4.8.9`):** Removed heavy offscreen `QGraphicsOpacityEffect` / dialog geometry animations, fast-pathed `InputActivationGuard`, lowered `_POOL_MIN_CONNS` to `1`, enabled PostgreSQL TCP keepalives, and added a 10s reconnect cooldown.

### 2. Tablet PWA & Android APK (`Tablet_PWA` / `Tablet_Android_APK`)
- **File Picker Fix:** Updated `MainActivity.java` `onShowFileChooser()` to respect `acceptTypes` so `.xlsx` and `.db` master files are selectable instead of image-only.
- **Persistent Auto-Backup:** Added rolling SQLite auto-backup/auto-restore via `Downloads/JayraldinesBackup/jayraldines_tablet_autobackup.db` so offline bookings survive APK reinstalls.
- **Monotonic `versionCode` & Release Signing:** Updated `app/build.gradle` to derive `versionCode` from `git rev-list --count HEAD` and configured release keystore signing.

---

## Daily Sync & Maintenance Log (2026-12-20)
- [2/20] Desktop: verified PackageMenuSelectionDialog category tabs and search
- [3/20] Desktop: verified inline BookingModal and AddMultipleBookingsDialog navigation
- [4/20] Desktop: verified hover-expand Sidebar collapsed default state
- [5/20] Desktop: verified 5-tab SettingsPage layout and permission rebuild
- [6/20] Desktop: verified warm cream light_mode palette tokens
- [7/20] Desktop: verified Tailwind SVG icon replacements across modules
- [8/20] Desktop: verified input padding and scroll-wheel guard across forms
- [9/20] Desktop: verified Calendar DayCell responsive height cap for small monitors
- [10/20] Desktop: verified Billing toolbar alignment and ON PROCESS KPI total
- [11/20] Desktop: verified UI performance optimizations (no offscreen opacity stalls)
- [12/20] Desktop: verified PostgreSQL pool minconn=1, keepalives, and 10s cooldown
- [13/20] Client: documented Realtek RTL8822CE Wi-Fi stability tuning steps
- [14/20] Tablet APK: verified MainActivity onShowFileChooser for .xlsx and .db files
- [15/20] Tablet APK: verified persistent Downloads/JayraldinesBackup auto-backup
- [16/20] Tablet APK: verified monotonic versionCode via git rev-list
- [17/20] Release: verified v4.8.9 installer and APK release alignment
- [18/20] Planning: reviewed SERVER_SYNC_AND_LAN_PLAN_2026-12-13.md scope
- [19/20] Maintenance: confirmed runtime tablet webp assets remain untracked
- [20/20] Summary: finalized 2026-12-20 update notes and sync log
