@echo off
setlocal
if not exist "%~dp0outputs\optimizer\REZ Zone Optimizer.html" (
  call "%~dp0tools\run_python.bat" "%~dp0tools\optimizer\build_optimizer.py"
  if errorlevel 1 exit /b 1
)
start "" "%~dp0outputs\optimizer\REZ Zone Optimizer.html"
exit /b %errorlevel%
