$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Resolve-Path (Join-Path $ScriptDir "..\..")

Set-Location $ProjectRoot

Write-Host "==================================================" -ForegroundColor Cyan
Write-Host " Building SportCamComparator with Nuitka " -ForegroundColor Cyan
Write-Host "==================================================" -ForegroundColor Cyan

# Ensure Nuitka is available
if (-not (Get-Command "python" -ErrorAction SilentlyContinue)) {
    throw "Python not found in PATH"
}

$FileVersion = (& python -c "import sys; sys.path.insert(0, 'src'); from app_version import APP_FILE_VERSION; print(APP_FILE_VERSION)").Trim()
if ($LASTEXITCODE -ne 0 -or -not $FileVersion) {
    throw "Failed to read APP_FILE_VERSION from src/app_version.py"
}
Write-Host "Target version: $FileVersion" -ForegroundColor Yellow

Write-Host "Executing Nuitka build..."
# Prevent MSVC C1002 heap exhaustion on large generated scipy tables (e.g. _lebedev.c)
$prevCl = $env:_CL_
$env:_CL_ = "/Od"
try {
python -m nuitka `
    --standalone `
    --low-memory `
    --jobs=4 `
    --windows-console-mode=disable `
    --enable-plugin=pyside6 `
    --include-qt-plugins=qml,multimedia `
    --include-package=scipy.signal `
    --include-data-dir="src=src" `
    --include-data-dir="assets=assets" `
    --include-data-dir="bin=bin" `
    --windows-icon-from-ico="assets/app.ico" `
    --company-name="Malcerz" `
    --product-name="SportCamComparator" `
    --file-version="$FileVersion" `
    --product-version="$FileVersion" `
    --output-dir="dist" `
    src/main.py
} finally {
    $env:_CL_ = $prevCl
}

if ($LASTEXITCODE -ne 0) {
    throw "Nuitka build failed."
}

# Rename the executable for clarity if necessary
$ExePath = Join-Path "dist" "main.dist\main.exe"
$NewExePath = Join-Path "dist" "main.dist\SportCamComparator.exe"
if (Test-Path $ExePath) {
    Rename-Item $ExePath "SportCamComparator.exe"
}

# Rename dist folder
$OldDist = Join-Path "dist" "main.dist"
$NewDist = Join-Path "dist" "SportCamComparator"
if (Test-Path $OldDist) {
    if (Test-Path $NewDist) {
        Remove-Item -Recurse -Force $NewDist
    }
    Rename-Item $OldDist "SportCamComparator"
}

# Clean up unwanted test files from bin if they exist in dist
$DistBin = Join-Path $NewDist "bin"
if (Test-Path $DistBin) {
    Remove-Item -Path (Join-Path $DistBin "*.json") -ErrorAction SilentlyContinue
    Remove-Item -Path (Join-Path $DistBin "*.png") -ErrorAction SilentlyContinue
    # ffplay.exe might be quite large, could remove to save space
    Remove-Item -Path (Join-Path $DistBin "ffplay.exe") -ErrorAction SilentlyContinue
}

# Copy bin, QML, and license files for standalone portable distribution
if (-not (Test-Path $DistBin)) { New-Item -ItemType Directory -Path $DistBin | Out-Null }
Copy-Item -Path "bin\*" -Destination $DistBin -Recurse -Force
Remove-Item -Path (Join-Path $DistBin "*.json") -ErrorAction SilentlyContinue
Remove-Item -Path (Join-Path $DistBin "*.png") -ErrorAction SilentlyContinue
Remove-Item -Path (Join-Path $DistBin "ffplay.exe") -ErrorAction SilentlyContinue
Remove-Item -Path (Join-Path $DistBin "diag_rot.exe") -ErrorAction SilentlyContinue
Copy-Item -Path "src\preview_video.qml" -Destination $NewDist -Force
if (Test-Path "LICENSE.txt") { Copy-Item -Path "LICENSE.txt" -Destination $NewDist -Force }
if (Test-Path "PRIVACY.md") { Copy-Item -Path "PRIVACY.md" -Destination $NewDist -Force }
if (Test-Path "third_party\ffmpeg\LICENSE") {
    New-Item -ItemType Directory -Path (Join-Path $NewDist "licenses") -Force | Out-Null
    Copy-Item -Path "third_party\ffmpeg\LICENSE" -Destination (Join-Path $NewDist "licenses\FFMPEG_LICENSE.txt") -Force
}

$mt = (Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\bin" -Filter mt.exe -Recurse -ErrorAction SilentlyContinue | Where-Object {$_.FullName -like "*\x64\mt.exe"} | Select-Object -First 1).FullName
if ($mt -and (Test-Path "dpi_manifest.xml")) {
    & $mt -manifest dpi_manifest.xml -updateresource:"$NewDist\SportCamComparator.exe;#1" | Out-Null
}

Write-Host "==================================================" -ForegroundColor Green
Write-Host " SUCCESS! Built: $NewDist\SportCamComparator.exe" -ForegroundColor Green
Write-Host "==================================================" -ForegroundColor Green
