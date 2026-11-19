@echo off
setlocal
set "IMAGINERY_ROOT=%~dp0"
if not defined IMAGINERY_DEFAULT_PROJECT set "IMAGINERY_DEFAULT_PROJECT=%~dp0projects\00_welcome"
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if not exist "%~dp0runtime\cpython\python.exe" (
  echo Windows runtime is missing. Download the Windows x64 release ZIP, or run setup-windows.ps1 from PowerShell.
  exit /b 1
)
cd /d "%~dp0"
"%~dp0runtime\cpython\python.exe" -I -X utf8 "%~dp0launch.py" %*
exit /b %errorlevel%
