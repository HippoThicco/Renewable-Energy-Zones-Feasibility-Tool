@echo off
setlocal
call "%~dp0tools\run_python.bat" -B "%~dp0tools\screening\provincial.py"
exit /b %errorlevel%
