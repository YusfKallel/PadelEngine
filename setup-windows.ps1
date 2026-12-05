$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$frontend = Join-Path $root 'frontend'
$runtime = Join-Path $frontend 'desktop\runtime'
$pythonDir = Join-Path $runtime 'python'
$postgresDir = Join-Path $runtime 'postgresql'
$pythonZip = Join-Path $env:TEMP 'padelengine-python-3.12.10.zip'
$postgresZip = Join-Path $env:TEMP 'padelengine-postgresql-15.15.zip'
$getPip = Join-Path $env:TEMP 'padelengine-get-pip.py'

if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw 'Install Node.js 20 or newer to build the Windows app.' }
if (-not (Get-Command py -ErrorAction SilentlyContinue)) { throw 'Python Launcher is required on this build machine to prepare the offline Python runtime.' }
if (-not (Test-Path (Join-Path $pythonDir 'python.exe'))) {
    New-Item -ItemType Directory -Force -Path $pythonDir | Out-Null
    Invoke-WebRequest 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip' -OutFile $pythonZip
    Expand-Archive -LiteralPath $pythonZip -DestinationPath $pythonDir -Force
}

$pth = Join-Path $pythonDir 'python312._pth'
$pthLines = Get-Content $pth
if ($pthLines -notcontains 'Lib\site-packages') { Add-Content -LiteralPath $pth -Value "`nLib\site-packages" }
(Get-Content $pth) -replace '^#import site$', 'import site' | Set-Content -LiteralPath $pth
New-Item -ItemType Directory -Force -Path (Join-Path $pythonDir 'Lib\site-packages') | Out-Null
Invoke-WebRequest 'https://bootstrap.pypa.io/get-pip.py' -OutFile $getPip
& (Join-Path $pythonDir 'python.exe') $getPip
if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the bundled Python package installer.' }
& (Join-Path $pythonDir 'python.exe') -m pip install --disable-pip-version-check -r (Join-Path $root 'backend\requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Could not install the backend packages into the bundled Python runtime.' }
$env:PATH = (Join-Path $pythonDir 'Scripts') + ';' + $env:PATH
& (Join-Path $pythonDir 'python.exe') -m prisma generate --schema (Join-Path $root 'backend\prisma\schema.prisma')
if ($LASTEXITCODE -ne 0) { throw 'Could not generate the database client for the bundled backend.' }

if (-not (Test-Path (Join-Path $postgresDir 'pgsql\bin\postgres.exe'))) {
    New-Item -ItemType Directory -Force -Path $postgresDir | Out-Null
    Invoke-WebRequest 'https://get.enterprisedb.com/postgresql/postgresql-15.15-1-windows-x64-binaries.zip' -OutFile $postgresZip
    Expand-Archive -LiteralPath $postgresZip -DestinationPath $postgresDir -Force
}

Push-Location $frontend
try {
    npm install
    if ($LASTEXITCODE -ne 0) { throw 'npm install failed.' }
    npm run desktop:build
    if ($LASTEXITCODE -ne 0) { throw 'The Electron Windows installer build failed.' }
} finally { Pop-Location }

Write-Host 'Self-contained offline installer:'
Write-Host (Join-Path $frontend 'release\PadelEngine Setup 0.0.0.exe')
