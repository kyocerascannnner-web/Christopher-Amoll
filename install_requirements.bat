@echo off
cd /d "%~dp0"
REM ---- find a supported Python (3.10 - 3.12); 3.13/3.14 do not work with the OCR package ----
set "PY="
for %%V in (3.12 3.11 3.10) do (
  if not defined PY (
    py -%%V --version >nul 2>&1 && set "PY=py -%%V"
  )
)
if not defined PY (
  python -c "import sys; sys.exit(0 if (3,10)<=sys.version_info[:2]<=(3,12) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo.
  echo No supported Python found. This app needs Python 3.10, 3.11 or 3.12.
  echo Python 3.13 and 3.14 are NOT supported by the OCR package.
  echo Install Python 3.12 from python.org ^(tick "Add python.exe to PATH"^), then run this file again.
  pause
  exit /b 1
)
echo Using: %PY%
%PY% --version
echo.
echo Installing the components of the Billing Meter Reading App (internet needed ONCE) ...
%PY% -m pip install --upgrade pip
%PY% -m pip install -r requirements.txt
%PY% -m pip install tkinterdnd2
echo.
echo Done. Start the app with run_app.bat
pause
