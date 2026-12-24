@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "PYTHONUTF8=1"
py -3 -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 (
    set "reader_python=py -3"
    goto launch
)
python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 (
    set "reader_python=python"
    goto launch
)
echo WeiW Reader requires Python 3.9 or later. Install Python for Windows
echo from https://www.python.org/downloads/windows/ and reopen this file.
pause
exit /b 1

:launch
%reader_python% "%~dp0reader.py" %*
set "reader_status=%errorlevel%"
if not "%reader_status%"=="0" pause
exit /b %reader_status%
