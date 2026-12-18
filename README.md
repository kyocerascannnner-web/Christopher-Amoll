# Billing Meter Reading App
*Designed by Christopher Amoll with the Help of Ann Nyambu*

Offline desktop program that reads scanned **Kyocera Status Page** PDFs/images and exports
one row per machine to Excel: Model, Serial Number, Date, Total Counter, Total Color Counter,
Total Mono Counter.

## Install (once, internet needed only for this step)
1. Install **Python 3.10 - 3.12** from python.org (tick "Add python.exe to PATH").
2. Double-click `install_requirements.bat`.
3. Start the app with `run_app.bat` (or `python app.py`).
   The .bat files automatically pick Python 3.12, 3.11 or 3.10 (via the `py` launcher) and stop with a clear message if none is installed. Python 3.13/3.14 are not supported.
After step 2 the app works with **no internet**: the OCR models are installed with the package.

## Installer for PCs without Python
Run **`Make_Installer.bat`** once on one Windows PC (needs Python 3.10-3.12 and internet). It produces
`Output\BillingMeterReading_Setup.exe`. Copy that single file to any other Windows PC and double-click it:
no Python, no admin rights needed; it adds Start-menu and Desktop icons and an uninstaller.
(No Windows PC to build on? Push this folder to GitHub and run the "Build Windows installer" workflow.)

## One-click desktop program (this PC only)
Double-click **`Make_Desktop_App.bat`**. It installs everything, builds `BillingMeterReading.exe` and puts a
"Billing Meter Reading" icon on your Desktop. Takes several minutes, needs internet once. Keep the
`dist\BillingMeterReading` folder where it is - the icon points to it.

## Use
1. **Upload**: drag & drop files onto the window, or *Add files...* / *Add folder...*
   (PDF, PNG, JPG, TIFF; a PDF may hold many status pages - each page = one machine).
2. **Start reading**. The progress line shows pages completed / remaining, pages per minute and
   time left. Blank and non-status pages are listed under *Skipped pages*.
3. **Check**: yellow = REVIEW (something did not add up), orange = DUPLICATE serial.
   Double-click a cell to correct it; *Preview page* shows the scan.
4. **Export to Excel...** (sheet "Meter Readings" + sheet "Skipped Pages").
5. *Performance* tab: total time, pages/min, average seconds per page, confidence, pages re-read.

## Machines base (client register)
Open the **Machines base** tab. It holds Client Name, Model and Serial Number for every machine you bill.
* **Import Excel / CSV...** - columns can be in any order if the first row has headings
  (Client / Customer, Model / Printer, Serial / S/N). *Blank template...* saves a ready-made sheet.
* **Add machine... / Edit / Delete / Export base...** - maintain it by hand.
* After reading, **every reading is matched to the base by serial number** and the **Client name is filled in**
  before the report is made (*Re-match* repeats this after you change the base).
* The report is sorted by client and has extra sheets: **By Client** (totals per client),
  **Not In Machines Base**, **Base Machines Not Read** (registered machines with no scan in this batch).
* From the results, select NOT IN BASE rows and press **Add to machines base...** to register them.
* The base is stored on this computer in `%LOCALAPPDATA%\BillingMeterReading`.

| Status (row colour) | Meaning |
|---|---|
| OK (white / green when corrected by you) | Read, checks passed, matched to a client |
| REVIEW (yellow) | Counters do not add up, low confidence, or something unreadable |
| NOT IN BASE (red) | Serial is not in the machines base - no client name. A one-character-different serial is suggested in Notes |
| CHECK SERIAL (blue) | Matches a base serial except look-alike characters (O/0, I/1, S/5 ...). The scanned serial is kept - confirm whether the scan or the base has the slip |
| MODEL DIFFERS (purple) | Serial matched, but the model on the page differs from the base |
| DUPLICATE (orange) | The same serial appears more than once in this batch |

## Speed features
| Feature | What it does |
|---|---|
| Text layer first | If a PDF already contains text, it is read directly - no OCR (about 0 s/page). |
| Fast read of known layouts | The app learns where each model prints its Counters. For later pages of that model it finds all text lines (cheap) but only recognises the header and the Counters block - roughly 2x faster. If that read does not check out, it falls back to a full read automatically. |
| Smart resolution | Pages are rendered at about 1700 px (Standard) or 2000 px (High) on the long side and never enlarged beyond what the scan really contains. |
| Parallel workers | Several pages are read at once (0 = automatic from your CPU cores; set 1-8 yourself). |
| Skip pages already read | Pages seen before (same file content) come from memory instantly. *Clear memory* forgets them. |
| Verify only when needed | A doubtful page (counters do not add up, low confidence) is re-read once at higher resolution, with a contrast fix only if the scan background is grey. Clean pages are never re-processed. |
| NVIDIA GPU (optional) | Tick *Use NVIDIA GPU* after: `pip uninstall onnxruntime` then `pip install onnxruntime-gpu` (needs CUDA + cuDNN). The tick box is disabled when no GPU is usable. |

Rotated / upside-down pages are corrected automatically (these are the slowest pages).
Learned layouts and read pages are stored in `%LOCALAPPDATA%\BillingMeterReading`.

## Rules the app applies
* Serial / date: upper-right block (date is DD/MM/YYYY). Other dates (stamps, Data Sanitization) are ignored.
* Counters: anchored on the word "Counters". Three page types are recognised automatically:
  1. Multifunction mono (Copy / Printer / FAX / Total) - the FIRST "Total" row is used (not the Total under "Scanned Pages").
  2. Multifunction colour (Color / SingleColor / B & W / Total columns).
  3. Printer-only models (P3145dn, P2040dn, PA4500x, P3060dn ...) - no Total row: **Printed Pages** is the machine counter.
     These pages are also cross-checked: the Paper Size rows (A4, B5 ... Other2) must add up to Printed Pages.
* Colour models: Color and B & W columns of the Total row. SingleColor is skipped (not exported).
* Mono models: Total Mono = Total, Total Color = 0 (change `MONO_COLOR_VALUE` in extractor.py).
* Scans may be slightly tilted and carry stamps, signatures or handwriting: page tilt is compensated, and numbers
  that are not lined up with the real counter columns (stamp dates, handwritten numbers) are ignored.
* Checks: Total = Color + B&W; Copy + Printer + FAX = Total row; serial = 10 letters/digits;
  valid date; OCR confidence; model in known list; duplicate serials.

## Measure accuracy and speed
```
python benchmark.py ground_truth.csv  folder_with_scans  [--quality high] [--workers 4]
```
`ground_truth_example.csv` shows the format (your verified answers). It reports exact-match per field,
CER for model + serial, a WER-style field error rate, pages/minute and seconds/page.
Use it before and after any change to prove the change really helps.

## Troubleshooting
* **"Page could not be processed (... RapidOCR ...)"** or any OCR error: the OCR package version on the PC is
  probably not the tested one. Run `python app.py --diagnose` and check the list. The app was tested with
  Python 3.12 and rapidocr-onnxruntime 1.4.4. To reinstall that version:
  `python -m pip install --force-reinstall "rapidocr-onnxruntime==1.4.4"`
  (Python 3.13 is not supported by that package - use Python 3.10, 3.11 or 3.12).
* If the fast-read steps are not available in the installed version, the app automatically uses the normal
  full-page read (slower, same results).

## Other
* New models: add them to `known_models.txt`. The model name is only auto-corrected for look-alike characters
  (l/1, O/0 ...). Anything else is kept as read and marked REVIEW - the app never swaps one model for a similar one
  (e.g. PA4500x is never turned into MA4500ix).
* `python app.py --selftest file.pdf` prints what was read, without opening the window.
* `python extractor.py file.pdf` does the same from the engine directly.
* `build_exe.bat` (optional stand-alone .exe) - not tested with the parallel workers on Windows.
  Keep the whole `dist\BillingMeterReading` folder together. A "cannot load python314.dll" error means the .exe was built with an unsupported Python: rebuild with `build_exe.bat` after installing Python 3.12.
