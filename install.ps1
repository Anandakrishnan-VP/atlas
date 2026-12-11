# ATLAS — One-Command Windows Desktop Software Installer
# Run inside the cloned repository: .\install.ps1

$ErrorActionPreference = "Stop"

Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "  ATLAS Desktop Assistant Installer (Win)" -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host "[ERROR] Python 3.11+ is required. Download from https://www.python.org/" -ForegroundColor Red
    exit 1
}
if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    Write-Host "[ERROR] Node.js 18+ is required. Download from https://nodejs.org/" -ForegroundColor Red
    exit 1
}

$rootDir = (Get-Location).Path

Write-Host "[1/5] Creating Python virtual environment (.venv)..." -ForegroundColor Yellow
if (-not (Test-Path ".venv")) {
    python -m venv .venv
}
$venvPython = Join-Path $rootDir ".venv\Scripts\python.exe"
$venvPip = Join-Path $rootDir ".venv\Scripts\pip.exe"

Write-Host "[2/5] Installing Python dependencies..." -ForegroundColor Yellow
& $venvPython -m pip install --upgrade pip
& $venvPip install -r requirements.txt

Write-Host "[3/5] Installing Desktop (Electron) & Node dependencies..." -ForegroundColor Yellow
npm install
npx playwright install chromium

Write-Host "[4/5] Building Electron desktop bundle & downloading offline voice model..." -ForegroundColor Yellow
npm run build:electron
& $venvPython scripts/setup.py

Write-Host "[5/5] Creating Windows Desktop shortcut for ATLAS..." -ForegroundColor Yellow
try {
    $desktopPath = [Environment]::GetFolderPath("Desktop")
    $shortcutPath = Join-Path $desktopPath "ATLAS.lnk"
    $electronExe = Join-Path $rootDir "node_modules\electron\dist\electron.exe"
    if (Test-Path $electronExe) {
        $shell = New-Object -ComObject WScript.Shell
        $shortcut = $shell.CreateShortcut($shortcutPath)
        $shortcut.TargetPath = $electronExe
        $shortcut.Arguments = "`"$rootDir`""
        $shortcut.WorkingDirectory = $rootDir
        $iconPath = Join-Path $rootDir "assets\brand\ico\atlas-app.ico"
        if (Test-Path $iconPath) {
            $shortcut.IconLocation = $iconPath
        }
        $shortcut.Description = "ATLAS Desktop Assistant"
        $shortcut.Save()
        Write-Host "[OK] Created Desktop shortcut: $shortcutPath" -ForegroundColor Green
    }
} catch {
    Write-Host "[WARN] Could not create Desktop shortcut automatically. Run `npm start` from $rootDir." -ForegroundColor DarkYellow
}

Write-Host ""
Write-Host "ATLAS Desktop Software is installed!" -ForegroundColor Green
Write-Host "Launch from Desktop shortcut 'ATLAS' or run: npm start" -ForegroundColor Cyan
Write-Host "To package a distributable .exe installer: npm run dist" -ForegroundColor Gray
