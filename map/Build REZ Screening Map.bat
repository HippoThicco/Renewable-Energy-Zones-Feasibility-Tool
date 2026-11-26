@echo off
setlocal
call "%~dp0tools\run_python.bat" "%~dp0build_map.py" %*
exit /b %errorlevel%
