# Build on a Windows x64 machine with Python 3.12 and Tesseract 5 installed.
# The resulting archive runs on the hotel PC without installing either program.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$py = (Get-Command py -ErrorAction SilentlyContinue)
if (-not $py) { throw 'Python 3.12 launcher is required on the build machine.' }
& py -3.12 -c 'import sys; assert sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32'
if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 is required on the build machine.' }

$tesseract = Join-Path $env:ProgramFiles 'Tesseract-OCR\tesseract.exe'
if (-not (Test-Path $tesseract)) { throw 'Install Tesseract 5 on the build machine first.' }
$tessDir = Split-Path $tesseract
$stage = Join-Path $PSScriptRoot '.build-tesseract'
New-Item -ItemType Directory -Force $stage | Out-Null
Copy-Item $tesseract $stage -Force
Copy-Item (Join-Path $tessDir '*.dll') $stage -Force
Get-ChildItem $tessDir -File | Where-Object { $_.Name -match '^(LICENSE|COPYING|README)' } |
    Copy-Item -Destination $stage -Force

$venv = Join-Path $PSScriptRoot '.build-venv'
if (-not (Test-Path (Join-Path $venv 'Scripts\python.exe'))) {
    & py -3.12 -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the build environment.' }
}
$buildPython = Join-Path $venv 'Scripts\python.exe'
& $buildPython -m pip install --disable-pip-version-check -r requirements.txt 'pyinstaller>=6.10,<7'
if ($LASTEXITCODE -ne 0) { throw 'Could not install build libraries.' }

& $buildPython -m PyInstaller --noconfirm --clean --onedir --console `
    --name LocalPassportOCR.Server --collect-all rapidocr --collect-all onnxruntime `
    --add-data 'app/ocr-data;work' --add-data "$stage;tesseract" app/app.py
if ($LASTEXITCODE -ne 0) { throw 'Windows build failed.' }

$serverBuild = Join-Path $PSScriptRoot 'dist\LocalPassportOCR.Server'
$release = Join-Path $PSScriptRoot 'dist\portable-release'
if (Test-Path $release) { Remove-Item $release -Recurse -Force }
New-Item -ItemType Directory -Force $release | Out-Null
$appRelease = Join-Path $release 'app'
New-Item -ItemType Directory -Force $appRelease | Out-Null
Copy-Item (Join-Path $serverBuild '*') $appRelease -Recurse -Force
foreach ($name in @('start_ocr.vbs','start_ocr_debug.bat','ocr_tray.ps1','ocr_icon.ico','update_ocr.vbs','update_ocr.ps1','check_updates.vbs','check_updates.ps1')) {
    Copy-Item (Join-Path $PSScriptRoot "app/windows/$name") $appRelease -Force
}
Copy-Item (Join-Path $PSScriptRoot 'VERSION.txt') $appRelease -Force
Copy-Item (Join-Path $PSScriptRoot 'app/yandex-extension') $appRelease -Recurse -Force
Copy-Item (Join-Path $PSScriptRoot 'README.md') $release -Force
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { throw '.NET Framework C# compiler is not available on the build machine.' }
$launcherOut = Join-Path $appRelease 'LocalPassportOCR.exe'
$launcherIcon = Join-Path $appRelease 'ocr_icon.ico'
& $csc /nologo /target:winexe "/out:$launcherOut" "/win32icon:$launcherIcon" /reference:System.Windows.Forms.dll /reference:System.Drawing.dll (Join-Path $PSScriptRoot 'app/windows/LocalPassportOCRLauncher.cs')
if ($LASTEXITCODE -ne 0) { throw 'Could not compile the GUI launcher.' }
$startOut = Join-Path $release 'StartOCR.exe'
& $csc /nologo /target:winexe "/out:$startOut" "/win32icon:$launcherIcon" /reference:System.Windows.Forms.dll /reference:System.Drawing.dll (Join-Path $PSScriptRoot 'app/windows/StartOCRLauncher.cs')
if ($LASTEXITCODE -ne 0) { throw 'Could not compile the start launcher.' }
$version = (Get-Content (Join-Path $PSScriptRoot 'VERSION.txt') -TotalCount 1).Split(' ')[0]
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'VERSION.txt must begin with a semantic version.' }
$archive = Join-Path $PSScriptRoot 'hotel-ocr-windows-portable.zip'
if (Test-Path $archive) { Remove-Item $archive -Force }
Compress-Archive -Path (Join-Path $release '*') -DestinationPath $archive -CompressionLevel Optimal
Write-Host "Portable Windows archive created: $archive"
