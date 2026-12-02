@echo off
REM ============================================================
REM  WinApk - enable Microsoft Hyper-V
REM  Must run elevated. This script re-launches itself as admin.
REM  ASCII only.
REM ============================================================
setlocal EnableExtensions

net session >nul 2>&1
if not "%errorlevel%"=="0" (
    echo Requesting administrator privileges...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b 0
)

echo.
echo [1/2] Enabling Microsoft Hyper-V (all features)...
dism /online /enable-feature /featurename:Microsoft-Hyper-V-All /all /norestart
echo     exit code = %errorlevel%

echo.
echo [2/2] Setting hypervisorlaunchtype = auto ...
bcdedit /set hypervisorlaunchtype auto

echo.
echo ============================================================
echo  DONE. A REBOOT is required.
echo  After reboot, right-click WinApk.exe and choose
echo  "Run as administrator", then pick Hyper-V as the engine.
echo ============================================================
echo.
pause
