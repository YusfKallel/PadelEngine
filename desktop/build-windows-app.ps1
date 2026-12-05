<#
.SYNOPSIS
    Builds the PadelEngine Microsoft Store (.appx) and Windows Installer (.exe) packages.
#>
$ErrorActionPreference = "Stop"
$DesktopDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RootDir = Split-Path -Parent $DesktopDir
$FrontendDir = Join-Path $RootDir "frontend"

Write-Host "[1/3] Building React frontend with padelengine.png logo..." -ForegroundColor Cyan
Push-Location $FrontendDir
if (-not (Test-Path "node_modules\.bin\tsc.cmd")) {
    if (Test-Path "node_modules") {
        Remove-Item -Recurse -Force "node_modules"
    }
    npm install
}
npm run build
Pop-Location

Write-Host "[2/3] Installing Electron desktop dependencies..." -ForegroundColor Cyan
Push-Location $DesktopDir
if (-not (Test-Path "node_modules\.bin\electron-builder.cmd")) {
    npm install
}

Write-Host "[3/3] Packaging Microsoft Store (.appx) & Windows Installer (.exe)..." -ForegroundColor Cyan
npm run dist
Pop-Location

Write-Host ""
Write-Host "Build complete! Output packages are in:" -ForegroundColor Green
Write-Host "  $DesktopDir\dist" -ForegroundColor White
