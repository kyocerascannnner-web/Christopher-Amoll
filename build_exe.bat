@echo off
REM OPTIONAL - builds a stand-alone BillingMeterReading.exe (no Python needed on other PCs).
REM Run install_requirements.bat FIRST. This file uses the same supported Python (3.10 - 3.12).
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
echo Checking that all components are installed in this Python ...
%PY% -c "import numpy, cv2, onnxruntime, fitz, openpyxl, PIL, rapidocr_onnxruntime"
if errorlevel 1 (
  echo.
  echo Some components are missing. Run install_requirements.bat first, then run this file again.
  pause
  exit /b 1
)

echo Removing any old build ^(avoids a stale python314.dll build^) ...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist BillingMeterReading.spec del /q BillingMeterReading.spec

%PY% -m pip install pyinstaller tkinterdnd2
%PY% -m PyInstaller --noconfirm --windowed --name BillingMeterReading ^
  --collect-all rapidocr_onnxruntime --collect-all tkinterdnd2 ^
  --hidden-import numpy --hidden-import cv2 --hidden-import onnxruntime --hidden-import PIL.ImageTk app.py
if errorlevel 1 (
  echo Build failed.
  pause
  exit /b 1
)

echo.
echo The program is in dist\BillingMeterReading\BillingMeterReading.exe
echo Always keep the whole dist\BillingMeterReading folder together - do not copy only the .exe.
echo Copy known_models.txt next to that .exe if you want to extend the model list.
pause
