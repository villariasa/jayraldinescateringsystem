> **Note:** Reviewed & updated 2026-09-29 — Jayraldine's Catering System.

# Android APK Build Guide

## Gradle Build Process
- Native WebView wrapper in `Tablet_Android_APK`.
- Bundles web app assets in `assets/` directory.
- Supports offline SQLite synchronization.


## CI Release Automation
- Automated GitHub Releases build the Android APK via `.github/workflows/release.yml` alongside the Windows desktop installer (`release.bat` / `release.sh`).
