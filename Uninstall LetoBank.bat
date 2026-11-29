@echo off
setlocal EnableExtensions
title Uninstall LetoBank

set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"

echo.
echo LetoBank is installed in:
echo   %APP_DIR%
echo.
choice /C YN /M "Uninstall LetoBank from this folder"
if errorlevel 2 goto cancel

set "PURGE=0"
choice /C YN /M "Also delete your database, settings, activity log and backups"
if errorlevel 2 (set "PURGE=0") else (set "PURGE=1")

taskkill /IM LetoBank.exe /F >nul 2>&1

set "CLEANUP=%TEMP%\LetoBank-uninstall-%RANDOM%-%RANDOM%.bat"
> "%CLEANUP%" echo @echo off
>> "%CLEANUP%" echo timeout /t 2 /nobreak ^>nul
if "%PURGE%"=="1" (
    >> "%CLEANUP%" echo rmdir /s /q "%APPDATA%\contapy"
    >> "%CLEANUP%" echo rmdir /s /q "%LOCALAPPDATA%\contapy"
)
>> "%CLEANUP%" echo rmdir /s /q "%APP_DIR%"
start "" "%CLEANUP%"

echo.
echo LetoBank will be removed. This window can be closed.
timeout /t 2 /nobreak >nul
exit /b 0

:cancel
echo.
echo Uninstall cancelled.
timeout /t 2 /nobreak >nul
exit /b 1
