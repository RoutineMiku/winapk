@echo off
REM ============================================================
REM  WinApk - enable Windows Hypervisor Platform (WHPX)
REM  Must run elevated. This script re-launches itself as admin.
REM  ASCII only: keep this file ASCII to avoid codepage damage.
REM ============================================================
setlocal EnableExtensions

net session >nul 2>&1
if not "%errorlevel%"=="0" (
    echo Requesting administrator privileges...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b 0
)

echo.
echo [1/3] Enabling HypervisorPlatform (Windows Hypervisor Platform)...
dism /online /enable-feature /featurename:HypervisorPlatform /all /norestart
echo     exit code = %errorlevel%

echo.
echo [2/3] Enabling VirtualMachinePlatform...
dism /online /enable-feature /featurename:VirtualMachinePlatform /all /norestart
echo     exit code = %errorlevel%

echo.
echo [3/3] Setting hypervisorlaunchtype = auto ...
bcdedit /set hypervisorlaunchtype auto

echo.
echo ============================================================
echo  DONE. A REBOOT is required before WHPX can be used.
echo  After rebooting, open WinApk and click "Engine Self-Check".
echo ============================================================
echo.
pause
