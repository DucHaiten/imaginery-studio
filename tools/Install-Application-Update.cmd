@echo off
setlocal
set "IMAGINERY_UPDATE_STUDIO=%~1"
if not defined IMAGINERY_UPDATE_STUDIO (
  echo Enter the folder containing your existing Imaginery Studio run-studio.cmd.
  set /p "IMAGINERY_UPDATE_STUDIO=Studio folder: "
)
if not exist "%IMAGINERY_UPDATE_STUDIO%\runtime\cpython\python.exe" (
  echo Existing Windows Studio runtime was not found.
  exit /b 1
)
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONUTF8=1"
"%IMAGINERY_UPDATE_STUDIO%\runtime\cpython\python.exe" -I -X utf8 "%~dp0install_application_update.py" "%IMAGINERY_UPDATE_STUDIO%" --package "%~dp0." %2 %3 %4 %5 %6 %7 %8 %9
set "IMAGINERY_UPDATE_STATUS=%errorlevel%"
if "%~1"=="" pause
exit /b %IMAGINERY_UPDATE_STATUS%
