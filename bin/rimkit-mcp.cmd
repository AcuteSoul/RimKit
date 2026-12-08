@echo off
rem Windows launcher: runs bin\rimkit-mcp with RIMKIT_PYTHON, else py -3, else python.
setlocal
if not defined PYTHONUTF8 set "PYTHONUTF8=1"
set "RIMKIT_PY=%RIMKIT_PYTHON%"
if not defined RIMKIT_PY (
    where py >nul 2>nul && set "RIMKIT_PY=py"
)
if not defined RIMKIT_PY set "RIMKIT_PY=python"
if "%RIMKIT_PY%"=="py" (
    py -3 "%~dp0rimkit-mcp" %*
) else (
    "%RIMKIT_PY%" "%~dp0rimkit-mcp" %*
)
exit /b %ERRORLEVEL%
