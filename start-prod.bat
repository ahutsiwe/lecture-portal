@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Portal (real data, network access): http://localhost:8080  (Ctrl+C to stop)
py server.py --host 0.0.0.0
pause
