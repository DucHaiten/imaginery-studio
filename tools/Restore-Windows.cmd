@echo off
setlocal
if not exist "%~dp0Restore-Windows.ps1" (
  echo Restore-Windows.ps1 must be in the same folder as this file.
  pause
  exit /b 1
)
rem Execution policy applies only to this child process; no machine setting changes.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Restore-Windows.ps1" %*
set "IMAGINERY_RESTORE_STATUS=%errorlevel%"
if not "%IMAGINERY_RESTORE_STATUS%"=="0" echo Restoration did not complete. Read the message above.
pause
exit /b %IMAGINERY_RESTORE_STATUS%
