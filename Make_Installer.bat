@echo off
REM Builds BillingMeterReading_Setup.exe - a normal Windows installer that works on PCs WITHOUT Python.
REM Run this ONCE on one PC (internet needed). Then copy Output\BillingMeterReading_Setup.exe to any PC.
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
echo ===== Step 1 of 3: installing components =====
%PY% -m pip install --upgrade pip
%PY% -m pip install -r requirements.txt
if errorlevel 1 goto :fail
%PY% -m pip install tkinterdnd2 pyinstaller
if errorlevel 1 goto :fail

echo.
echo ===== Step 2 of 3: building the program (several minutes) =====
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist BillingMeterReading.spec del /q BillingMeterReading.spec
%PY% -m PyInstaller --noconfirm --windowed --name BillingMeterReading ^
  --collect-all rapidocr_onnxruntime --collect-all tkinterdnd2 ^
  --hidden-import numpy --hidden-import cv2 --hidden-import onnxruntime --hidden-import PIL.ImageTk app.py
if errorlevel 1 goto :fail
if not exist "dist\BillingMeterReading\BillingMeterReading.exe" goto :fail

echo.
echo ===== Step 3 of 3: creating the installer =====
set "ISCC="
for %%P in ("%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe" "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe") do (
  if exist %%P set "ISCC=%%~P"
)
if not defined ISCC (
  echo Inno Setup not found - trying to install it with winget ...
  winget install --id JRSoftware.InnoSetup -e --silent --accept-package-agreements --accept-source-agreements
  for %%P in ("%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe" "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe") do (
    if exist %%P set "ISCC=%%~P"
  )
)
if not defined ISCC (
  echo.
  echo Could not install Inno Setup automatically.
  echo Download it free from https://jrsoftware.org/isdl.php , install it, then run this file again.
  pause
  exit /b 1
)
"%ISCC%" installer.iss
if errorlevel 1 goto :fail

echo.
echo DONE. Installer: %~dp0Output\BillingMeterReading_Setup.exe
echo Copy that ONE file to any Windows PC and double-click it. No Python needed there.
explorer "%~dp0Output"
pause
exit /b 0

:fail
echo.
echo Something went wrong - see the messages above.
pause
exit /b 1
