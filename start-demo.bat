@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Portal with demo data: http://localhost:8080  (Ctrl+C to stop)
py server.py --demo
pause
