param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$CliArgs
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$VersionPy  = "Catering_Present/jayraldines_catering/version.py"
$IssFile    = "Catering_Present/jayraldines_catering/installer.iss"
$GradleFile = "Tablet_Android_APK/app/build.gradle"
$PwaApiJs   = "Tablet_PWA/frontend/js/api.js"
$ApkApiJs   = "Tablet_Android_APK/app/src/main/assets/js/api.js"

function Show-Usage {
    @"
Usage: release.bat [options]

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
"@
}

function Find-Python {
    $venvPy = Join-Path $Root "Catering_Present\jayraldines_catering\venv\Scripts\python.exe"
    if (Test-Path $venvPy) { return $venvPy }

    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike "*WindowsApps*") { return $cmd.Source }

    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) { return "py" }

    throw "Python was not found. Install Python or add it to PATH."
}

function Get-DesktopVersion {
    $content = Get-Content $VersionPy -Raw -Encoding UTF8
    if ($content -match '__version__\s*=\s*["'']([^"'']+)["'']') {
        return $Matches[1]
    }
    throw "Could not parse __version__ from $VersionPy"
}

$DryRun = $false
$NoBump = $false
$ForceTag = $false
$ExplicitVersion = ""
$BumpFlag = ""

for ($i = 0; $i -lt $CliArgs.Count; $i++) {
    switch ($CliArgs[$i]) {
        "--dry-run"  { $DryRun = $true }
        "--no-bump"  { $NoBump = $true }
        "--force"    { $ForceTag = $true }
        "--version"  {
            if ($i + 1 -ge $CliArgs.Count) {
                Write-Error "Error: --version requires a value (e.g. 4.8.1)"
                exit 1
            }
            $i++
            $ExplicitVersion = $CliArgs[$i]
        }
        { $_ -in @("--fix", "--odd", "--db", "--even", "--module", "--feat", "--major", "--same") } {
            $BumpFlag = $_
        }
        { $_ -in @("-h", "--help") } {
            Show-Usage
            exit 0
        }
        default {
            Write-Host "Unknown option: $($CliArgs[$i])" -ForegroundColor Red
            Show-Usage
            exit 1
        }
    }
}

$Python = Find-Python

if ($DryRun) {
    Write-Host "[DRY-RUN] Previewing release steps:"
    if ($NoBump) {
        Write-Host "  - Skip version bump (--no-bump)"
    } elseif ($ExplicitVersion) {
        Write-Host "  - Set Desktop version -> $ExplicitVersion"
        & $Python bump_version.py --tablet --same --dry-run
    } else {
        if ($BumpFlag) {
            & $Python bump_version.py --all $BumpFlag --dry-run
        } else {
            & $Python bump_version.py --all --dry-run
        }
    }
    $CurrVer = Get-DesktopVersion
    Write-Host "  - Current Desktop version in version.py: v$CurrVer"
    exit 0
}

# 1. Bump version
if (-not $NoBump) {
    if ($ExplicitVersion) {
        & $Python -c "import sys; sys.path.insert(0, '.'); import bump_version; bump_version.apply_desktop_version(sys.argv[1])" $ExplicitVersion
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $Python bump_version.py --tablet --same
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } else {
        if ($BumpFlag) {
            & $Python bump_version.py --all $BumpFlag
        } else {
            & $Python bump_version.py --all
        }
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
}

$NewVer = Get-DesktopVersion
$Tag = "v$NewVer"
$Branch = (git branch --show-current).Trim()

# 2. Commit version files if changed
$VersionFiles = @($VersionPy, $IssFile, $GradleFile, $PwaApiJs, $ApkApiJs) | Where-Object { Test-Path $_ }
if ($VersionFiles.Count -gt 0) {
    git add @VersionFiles
}
git diff --cached --quiet
if ($LASTEXITCODE -ne 0) {
    git commit -m "chore(release): bump version to $Tag"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} else {
    Write-Host "No version file changes to commit."
}

# 3. Create tag
$ExistingTag = git tag -l $Tag
if ($ExistingTag) {
    if ($ForceTag) {
        git tag -f $Tag
    } else {
        Write-Host "Error: Tag $Tag already exists. Use --force to overwrite it, or bump to a new version." -ForegroundColor Red
        exit 1
    }
} else {
    git tag $Tag
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# 4. Push branch and tag
Write-Host "Pushing $Branch and tag $Tag to origin..."
git push origin $Branch
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if ($ForceTag) {
    git push -f origin $Tag
} else {
    git push origin $Tag
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host ""
Write-Host "Release $Tag triggered!" -ForegroundColor Green
Write-Host "  Actions : https://github.com/villariasa/jayraldinescateringsystem/actions"
Write-Host "  Releases: https://github.com/villariasa/jayraldinescateringsystem/releases/tag/$Tag"
