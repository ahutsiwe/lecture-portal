@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Portal: http://localhost:8080  (Ctrl+C to stop)
py server.py
pause
