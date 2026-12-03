#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

VERSION_PY="Catering_Present/jayraldines_catering/version.py"
ISS_FILE="Catering_Present/jayraldines_catering/installer.iss"
GRADLE_FILE="Tablet_Android_APK/app/build.gradle"
PWA_API_JS="Tablet_PWA/frontend/js/api.js"
APK_API_JS="Tablet_Android_APK/app/src/main/assets/js/api.js"

DRY_RUN=false
NO_BUMP=false
FORCE_TAG=false
EXPLICIT_VERSION=""
BUMP_FLAG=""

usage() {
  cat <<'EOF'
Usage: ./release.sh [options]

Automates version bumping, committing version files, tagging, and pushing to
GitHub to trigger the "Release APK & Windows Installer" workflow.

Options:
  (no args)           Auto-detect bump type via bump_version.py --all
  --fix, --odd        Bump 3rd digit to next ODD (code-only bug fix)
  --db, --even        Bump 3rd digit to next EVEN (bug fix + SQL/DB change)
  --module, --feat    Bump 2nd digit (new feature / module)
  --major             Bump 1st digit (major overhaul / breaking change)
  --same              Keep version numbers; only increment Android versionCode
  --version X.Y.Z     Set explicit Desktop version (and increment Android versionCode)
  --no-bump           Do not modify version files; tag & push current version
  --force             Overwrite existing tag if it already exists
  --dry-run           Preview version bump and git actions without changing anything
  -h, --help          Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=true; shift ;;
    --no-bump) NO_BUMP=true; shift ;;
    --force) FORCE_TAG=true; shift ;;
    --version)
      [[ $# -lt 2 ]] && { echo "Error: --version requires a value (e.g. 4.7.7)"; exit 1; }
      EXPLICIT_VERSION="$2"
      shift 2
      ;;
    --fix|--odd|--db|--even|--module|--feat|--major|--same)
      BUMP_FLAG="$1"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1"
      usage
      exit 1
      ;;
  esac
done

get_desktop_version() {
  python3 -c "import re; s=open('$VERSION_PY', encoding='utf-8').read(); print(re.search(r'__version__\s*=\s*[\"\']([^\"\']+)[\"\']', s).group(1))"
}

if [[ "$DRY_RUN" == true ]]; then
  echo "[DRY-RUN] Previewing release steps:"
  if [[ "$NO_BUMP" == true ]]; then
    echo "  - Skip version bump (--no-bump)"
  elif [[ -n "$EXPLICIT_VERSION" ]]; then
    echo "  - Set Desktop version -> $EXPLICIT_VERSION"
    python3 bump_version.py --tablet --same --dry-run
  else
    python3 bump_version.py --all ${BUMP_FLAG:+"$BUMP_FLAG"} --dry-run
  fi
  CURR_VER="$(get_desktop_version)"
  echo "  - Current Desktop version in version.py: v$CURR_VER"
  exit 0
fi

# 1. Bump version
if [[ "$NO_BUMP" == false ]]; then
  if [[ -n "$EXPLICIT_VERSION" ]]; then
    python3 - "$EXPLICIT_VERSION" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, ".")
import bump_version
bump_version.apply_desktop_version(sys.argv[1])
PY
    python3 bump_version.py --tablet --same
  else
    python3 bump_version.py --all ${BUMP_FLAG:+"$BUMP_FLAG"}
  fi
fi

NEW_VER="$(get_desktop_version)"
TAG="v${NEW_VER}"
BRANCH="$(git branch --show-current)"

# 2. Commit version files if changed
VERSION_FILES=()
for f in "$VERSION_PY" "$ISS_FILE" "$GRADLE_FILE" "$PWA_API_JS" "$APK_API_JS"; do
  [[ -f "$f" ]] && VERSION_FILES+=("$f")
done

git add "${VERSION_FILES[@]}"
if ! git diff --cached --quiet; then
  git commit -m "chore(release): bump version to $TAG"
else
  echo "No version file changes to commit."
fi

# 3. Create tag
if git rev-parse "$TAG" >/dev/null 2>&1; then
  if [[ "$FORCE_TAG" == true ]]; then
    git tag -f "$TAG"
  else
    echo "Error: Tag $TAG already exists. Use --force to overwrite it, or bump to a new version."
    exit 1
  fi
else
  git tag "$TAG"
fi

# 4. Push branch and tag
echo "Pushing $BRANCH and tag $TAG to origin..."
git push origin "$BRANCH"
if [[ "$FORCE_TAG" == true ]]; then
  git push -f origin "$TAG"
else
  git push origin "$TAG"
fi

echo ""
echo "Release $TAG triggered!"
echo "  Actions : https://github.com/villariasa/jayraldinescateringsystem/actions"
echo "  Releases: https://github.com/villariasa/jayraldinescateringsystem/releases/tag/$TAG"
