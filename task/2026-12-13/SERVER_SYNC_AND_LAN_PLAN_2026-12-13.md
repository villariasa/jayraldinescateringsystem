# Server PC Always-On Sync & Resilient LAN Connection Plan

> **Date:** 2026-12-13  
> **Status:** Draft for Review (No code changes implemented yet)  
> **Target:** `Catering_Present/jayraldines_catering/` + `installer.iss` + `Tablet_PWA/`

---

## 1. Problems Being Solved

1. **Closing the Server PC App Kills Client/Tablet Sync**
   - PostgreSQL (`5432`) runs as a Windows Service, so it stays alive when the app closes.
   - However, the LAN Sync Hub (`utils/db_sync_server.py` on port `8000`) currently runs as a thread inside `main.py`. Closing the Jayraldine's desktop window on the Server PC shuts down port `8000`.

2. **Server IP / Credentials Become Stale After Wi-Fi Reconnect or Reboot**
   - Routers assign dynamic local IPs (DHCP) when the Server PC shuts down, reboots, or reconnects to Wi-Fi.
   - Client PCs and tablets holding the old IP (e.g., `192.168.1.45`) fail to connect and require manual re-entry.

---

## 2. Part A — Always-On Sync Service (Auto-Included in Installer for Server PCs)

### Architecture
Instead of tying port `8000` to the GUI window lifecycle, separate it into a **headless background service mode**:

1. **Headless Mode Flag (`--sync-only`) in `main.py` (or `sync_service.py`)**
   - Launches **only** `db_sync_server` (port `8000`) + the UDP LAN Discovery responder (port `54329`) + optional Ngrok tunnel—with **no PySide6 GUI**.
   - Lightweight (~30–40 MB RAM), logs to `%LOCALAPPDATA%\JayraldinesCatering\logs\sync_service.log`.
   - When the full desktop app (`JayraldinesCatering.exe`) opens on the Server PC, it checks if port `8000` is already listening:
     - **If already listening:** skips starting a duplicate sync server (zero port conflict).
     - **If not listening:** starts `db_sync_server` normally as fallback.

2. **Auto-Install via `installer.iss` (`[Tasks]` & `[Code]`)**
   - Add an installer task / Server PC option during setup:
     - `[ ] Configure this PC as the Central Server (Always-On Sync Service)`
   - When checked, `CurStepChanged(ssPostInstall)` automatically:
     1. **Registers a Windows Startup Task** (`schtasks /Create /F /TN "JayraldinesSyncHub" /TR "\"{app}\JayraldinesCatering.exe\" --sync-only" /SC ONSTART /RU SYSTEM`) so the Sync Hub starts on Windows boot—even before anyone logs in or opens the app.
     2. **Starts the task immediately** (`schtasks /Run /TN "JayraldinesSyncHub"`).
     3. **Opens Windows Firewall ports** cleanly (`netsh advfirewall firewall add rule`) for:
        - TCP `8000` (LAN Sync Hub)
        - TCP `5432` (PostgreSQL)
        - UDP `54329` (LAN Auto-Discovery)
   - On uninstall (`[UninstallRun]`), cleanly removes the `JayraldinesSyncHub` scheduled task.

3. **Optional In-App Safeguard (System Tray)**
   - In `Settings → Central Database Server`, show live status of `JayraldinesSyncHub` (Running / Stopped) with a one-click **"Install / Repair Background Sync Service"** button for existing Server PCs that upgrade without re-running the full installer.

---

## 3. Part B — Resilient LAN Connection (Survives Wi-Fi & IP Changes)

### Design Principle: Separate **Identity/Auth** from **IP Address**
Credentials (`db_user`, `db_password`, `db_name`, `sync_token`) should stay **static** on the Server PC. Only the **IP address** changes—and clients should resolve the new IP automatically.

### 3-Tier Connection Resolution Order (Client PCs & Tablets)

1. **Tier 1: Saved IP (Fast Path)**
   - Try the last known IP (`192.168.x.x`) with a fast `1.5s` connect timeout.
   - If it responds, connect immediately.

2. **Tier 2: Server Hostname (`<SERVER-PC>.local` via mDNS)**
   - Store `server_hostname` (e.g., `JAYRALDINES-PC.local`) in the client's `db_config.json` and QR/backup export alongside the IP.
   - Windows 10/11 and Android both resolve `.local` hostnames on local Wi-Fi even when the router assigns a new IP.
   - If `.local` resolves to a new IP, update the saved `host` silently and connect.

3. **Tier 3: Automatic UDP LAN Discovery (`UDP 54329`)**
   - **Server PC** (inside `sync_service` / `db_sync_server`): listens on UDP `54329` and replies to `"JAYRALDINES_DISCOVER"` with JSON:
     ```json
     {
       "server_id": "<unique-server-uuid>",
       "hostname": "JAYRALDINES-PC",
       "ip": "192.168.1.105",
       "pg_port": 5432,
       "sync_port": 8000
     }
     ```
     *(No database passwords are ever broadcast.)*
   - **Client PCs:** If Tier 1 and Tier 2 both fail, broadcast `"JAYRALDINES_DISCOVER"` on the local subnet (`255.255.255.255:54329`), match `server_id`, auto-update `db_config.json` with the new IP, and reconnect automatically.
   - **Tablet PWA / APK:** Use the saved `server_hostname.local:8000` first, or query a small native/LAN discovery endpoint, falling back to manual IP/QR only if the Server PC is actually powered off.

4. **Router Best Practice (Zero-Code Bonus)**
   - In the client's Wi-Fi router, set a **DHCP IP Reservation** for the Server PC's MAC address (e.g. `192.168.1.100`). Combined with Tiers 2 & 3 above, the system works even if the router is replaced or reset.

---

## 4. Files That Will Be Touched (Once Approved)

| Component | File(s) | Change |
|---|---|---|
| Headless Sync Entry | `Catering_Present/jayraldines_catering/main.py` | Add `--sync-only` CLI flag; skip duplicate port `8000` bind if already running |
| LAN Discovery | `Catering_Present/jayraldines_catering/utils/db_sync_server.py`, `utils/db_config.py` | Add UDP `54329` responder + client `discover_server_ip()` + store `server_hostname` & `server_id` |
| Client Auto-Reconnect | `Catering_Present/jayraldines_catering/utils/db.py`, `utils/client_sync.py` | Fallback chain: Saved IP → `hostname.local` → UDP Discovery |
| Windows Installer | `Catering_Present/jayraldines_catering/installer.iss`, `Catering_Present/jayraldines_catering/build_installer.bat` (if applicable) | Add "Central Server (Always-On Sync)" task, `schtasks` registration, firewall rules, uninstall cleanup |
| Settings UI | `Catering_Present/jayraldines_catering/ui/settings_page.py` | Include `server_hostname` & `server_id` in server export/QR + show background Sync Service status |

---

## 5. Review Checklist
- [ ] Approve adding the **"Central Server (Always-On Sync Service)"** checkbox to `installer.iss`
- [ ] Approve `--sync-only` Windows Task Scheduler startup service on port `8000`
- [ ] Approve `hostname.local` + UDP `54329` auto-discovery for Client PCs & Tablets
