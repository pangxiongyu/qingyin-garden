@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto usepython
py -3 launch.py
goto finish
:usepython
python launch.py
:finish
if errorlevel 1 pause
