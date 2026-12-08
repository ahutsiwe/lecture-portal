@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "data" (
  echo No data folder found - nothing to back up.
  pause
  exit /b 1
)
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd-HHmm"') do set "STAMP=%%i"
set "DEST=backups\%STAMP%"
set /a N=1
:next_dest
if not exist "%DEST%" goto create_dest
set /a N+=1
set "DEST=backups\%STAMP%-%N%"
goto next_dest
:create_dest
mkdir "%DEST%"
if exist "data\portal.db" copy /y "data\portal.db" "%DEST%\portal.db" >nul
if exist "data\credentials.txt" copy /y "data\credentials.txt" "%DEST%\credentials.txt" >nul
if exist "data\uploads" xcopy /e /i /q /y "data\uploads" "%DEST%\uploads" >nul
echo Backup created: %DEST%
echo Note: for a fully consistent database copy, stop the server before backup.
pause
