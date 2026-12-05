@echo off
setlocal
call "%~dp0tools\run_python.bat" -B "%~dp0tools\screening\pilot.py"
exit /b %errorlevel%
