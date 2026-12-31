@echo off
cd /d "%~dp0"
where py >nul 2>nul && (py painel.py) || (python painel.py)
pause
