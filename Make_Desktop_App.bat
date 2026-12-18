@echo off
REM ONE-CLICK: installs everything, builds BillingMeterReading.exe and puts a shortcut on the Desktop.
REM Needs internet once. Afterwards the program runs offline from the Desktop icon.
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
echo ===== Step 2 of 3: building the program (this takes several minutes) =====
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist BillingMeterReading.spec del /q BillingMeterReading.spec
%PY% -m PyInstaller --noconfirm --windowed --name BillingMeterReading ^
  --collect-all rapidocr_onnxruntime --collect-all tkinterdnd2 ^
  --hidden-import numpy --hidden-import cv2 --hidden-import onnxruntime --hidden-import PIL.ImageTk app.py
if errorlevel 1 goto :fail

set "DIST=%~dp0dist\BillingMeterReading"
set "EXE=%DIST%\BillingMeterReading.exe"
if not exist "%EXE%" goto :fail
copy /y known_models.txt "%DIST%\" >nul

echo.
echo ===== Step 3 of 3: creating Desktop shortcut =====
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Billing Meter Reading.lnk'); $s.TargetPath='%EXE%'; $s.WorkingDirectory='%DIST%'; $s.Save()"

echo.
echo DONE. Use the "Billing Meter Reading" icon on your Desktop.
echo The program lives in: %DIST%
echo Do not move or delete that folder (the shortcut points to it).
echo To add models later, edit known_models.txt inside that folder.
pause
exit /b 0

:fail
echo.
echo Something went wrong - see the messages above.
pause
exit /b 1
