@echo off
rem One-click launcher for ??AI??? (ASCII only: cmd mis-parses UTF-8/CJK lines)
rem %ROOT% = directory containing this bat, so double-click works from anywhere.
set "ROOT=%~dp0"

rem Embedded Python interpreter (no system Python required).
set "PYW=%ROOT%.python\cpython-3.13.18-windows-x86_64-none\pythonw.exe"

if not exist "%PYW%" (
    echo [ERROR] Embedded Python interpreter not found:
    echo   %PYW%
    pause
    exit /b 1
)

rem pythonw.exe has no console window: the service runs hidden in background,
rem launcher.py opens the native WebView2 frontend window (plus the assist window).
rem If an instance is already running, it just brings the window back - no dup service.
start "HH-SignKing" "%PYW%" "%ROOT%launcher.py"

exit /b 0
