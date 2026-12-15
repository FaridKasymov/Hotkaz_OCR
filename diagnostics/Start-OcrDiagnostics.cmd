@echo off
setlocal
title Hotkaz OCR - diagnostics
set "OCR_DIAG_SCRIPT=%~dp0Collect-OcrPerformance.ps1"
if exist "%OCR_DIAG_SCRIPT%" goto run
set "OCR_DIAG_SCRIPT=%TEMP%\Hotkaz-Collect-OcrPerformance.ps1"

echo Downloading the local OCR diagnostics script...
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing -Uri 'https://raw.githubusercontent.com/FaridKasymov/Hotkaz_OCR/main/diagnostics/Collect-OcrPerformance.ps1' -OutFile '%OCR_DIAG_SCRIPT%'"
if errorlevel 1 (
    echo Could not download the script. Check internet access and try again.
    pause
    exit /b 1
)

:run
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%OCR_DIAG_SCRIPT%"
if errorlevel 1 echo Diagnostics stopped with an error. The collected CSV files remain in Documents.
pause
