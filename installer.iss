; Inno Setup script - builds BillingMeterReading_Setup.exe
; Installs per-user (no admin rights needed), so the app folder stays writable
; (known_models.txt can be edited later).
#define MyAppName "Billing Meter Reading"
#define MyAppVersion "1.0"
#define MyAppExe "BillingMeterReading.exe"

[Setup]
AppId={{B7C2D5A0-3F1E-4B7A-9C55-5A6E1D0B2F41}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=Output
OutputBaseFilename=BillingMeterReading_Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#MyAppExe}
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a Desktop icon"; Flags: checkedonce

[Files]
Source: "dist\BillingMeterReading\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "known_models.txt"; DestDir: "{app}"; Flags: onlyifdoesntexist

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExe}"; Description: "Start {#MyAppName}"; Flags: nowait postinstall skipifsilent
