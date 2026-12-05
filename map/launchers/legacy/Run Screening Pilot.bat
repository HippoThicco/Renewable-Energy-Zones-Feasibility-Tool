@echo off
setlocal
call "%~dp0..\..\tools\run_python.bat" -B "%~dp0..\..\tools\screening\pilot.py"
exit /b %errorlevel%
