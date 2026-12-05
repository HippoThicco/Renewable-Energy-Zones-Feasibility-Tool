@echo off
setlocal
call "%~dp0..\..\tools\run_python.bat" -B "%~dp0..\..\tools\screening\provincial.py"
exit /b %errorlevel%
