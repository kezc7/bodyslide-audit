@echo off
cd /d "%~dp0"
python run_bodyslide_audit.py serve %*
if errorlevel 1 pause
