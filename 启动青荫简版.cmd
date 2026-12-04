@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto usepython
py -3 launch.py --simple-data
goto finish
:usepython
python launch.py --simple-data
:finish
if errorlevel 1 pause
