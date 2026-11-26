@echo off
setlocal
set PYTHONDONTWRITEBYTECODE=1
set PYTHONUTF8=1
if defined MAP_PYTHON (
  "%MAP_PYTHON%" %*
  exit /b
)
if exist "%~dp0..\.venv\Scripts\python.exe" (
  "%~dp0..\.venv\Scripts\python.exe" %*
  exit /b
)
where python >nul 2>nul
if not errorlevel 1 (
  python %*
  exit /b
)
where py >nul 2>nul
if not errorlevel 1 (
  py -3 %*
  exit /b
)
echo Python 3.9 or newer is required. Select an interpreter with MAP_PYTHON.
exit /b 1
