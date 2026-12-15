@echo off
setlocal DisableDelayedExpansion
set "HARBOR_ROOT=%~dp0"
cd /d "%SystemRoot%\System32" || exit /b 1
set "HARBOR_PYTHON=python.exe"
where.exe py.exe >nul 2>nul && set "HARBOR_PYTHON=py.exe -3"
if /i "%~1"=="--check" goto check
if not "%~1"=="" exit /b 2
echo Agent Harbor - Keep this window open until the workspace has stopped.
%HARBOR_PYTHON% -I -B -S -X utf8 "%HARBOR_ROOT%tools\windows_launcher.py"
if not errorlevel 1 exit /b 0
echo Cannot start. Check 64-bit Python 3.10+ with Tk and the complete source ZIP. See docs\WINDOWS.md.
pause
exit /b 1
:check
%HARBOR_PYTHON% -I -B -S -X utf8 "%HARBOR_ROOT%tools\windows_launcher.py" --check
exit /b %errorlevel%
