@echo off
if not exist "%~dp0..\..\dist\portable-release\StartOCR.exe" (
  echo Run build_windows_portable.ps1 first.
  exit /b 1
)
start "" "%~dp0..\..\dist\portable-release\StartOCR.exe"
