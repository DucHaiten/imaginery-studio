@echo off
setlocal
set "IMAGINERY_PROJECT=%~1"
if not defined IMAGINERY_PROJECT set "IMAGINERY_PROJECT=%~dp0projects\01_hallway"
call "%~dp0run-studio.cmd" --cli --project "%IMAGINERY_PROJECT%" serve-mcp
exit /b %errorlevel%
