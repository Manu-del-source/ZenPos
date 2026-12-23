@echo off
setlocal
cd /d "%~dp0"
echo ZenPOS operator console - start ZenPOS Desktop before using database commands.
:menu
echo.
echo [1] Create initial platform administrator
echo [2] Create database backup
echo [3] Verify latest backup by restoring to a temporary database
echo [4] Server status
echo [5] Open configuration folder (edit .env only while ZenPOS is stopped)
echo [6] Exit
echo [7] Verify installed program files
choice /C 1234567 /N /M "Choose: "
set "PICK=%errorlevel%"
if "%PICK%"=="6" exit /b
if "%PICK%"=="7" (
  resources\runtime\python.exe -I -B verify_bundle.py verify "%~dp0."
  goto menu
)
if "%PICK%"=="5" (
  start "" explorer.exe "%LOCALAPPDATA%\ZenPOS-Desktop"
  goto menu
)
if "%PICK%"=="4" set "ACTION=status"
if "%PICK%"=="3" set "ACTION=verify-restore"
if "%PICK%"=="2" set "ACTION=backup"
if "%PICK%"=="1" set "ACTION=bootstrap"
resources\runtime\python.exe -I -B -u resources\server\runtime.py %ACTION%
goto menu
