@echo off
setlocal
if not exist "%~dp0outputs\Ontario REZ Screening Map.html" (
  call "%~dp0Build REZ Screening Map.bat"
  if errorlevel 1 exit /b 1
)
call "%~dp0tools\run_python.bat" "%~dp0tools\map_viewer.py" %*
exit /b %errorlevel%
