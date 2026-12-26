; ---------------------------------------------------------------------------
; Magic 0.5.0 - per-user Windows x64 installer (Inno Setup 6)
;
; Compile with packaging\windows\build_installer.ps1, which stages the bundled
; Python runtime, Magic package, llvmlite and MinGW-w64 toolchain under
; packaging\windows\stage and passes /DMyAppVersion=<version>.
;
; The installer is per-user (PrivilegesRequired=lowest): no UAC elevation is
; requested, files default to %LOCALAPPDATA%\Programs\Magic, and only the
; current user's PATH is updated.  A native uninstaller and Start Menu entries
; are created by Inno Setup.
;
; PATH handling is done by the bundled native helper bin\magic-env.exe, not by
; Pascal Script: it uses the Win32 Unicode registry APIs, preserves every other
; PATH entry verbatim (and the REG_SZ/REG_EXPAND_SZ type), and broadcasts
; WM_SETTINGCHANGE.  (Inno 6.0.5's Pascal registry round-trip corrupted a
; character after non-ASCII PATH entries on the build machine, e.g. a path
; containing Chinese characters.)
; ---------------------------------------------------------------------------

#ifndef MyAppVersion
  #define MyAppVersion "0.5.0"
#endif

#define MyAppName "Magic"
#define MyAppPublisher "Magic contributors"
#define MyAppExeName "magic.exe"

[Setup]
; A stable AppId lets future versions upgrade the same per-user installation.
AppId={{D3A8F2C1-7B64-4E95-9A0D-2C5E8F1B7A34}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion={#MyAppVersion}.0
VersionInfoTextVersion={#MyAppVersion}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription=Magic compiler, mago package manager, and bundled Python + MinGW toolchain
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
DefaultDirName={localappdata}\Programs\Magic
DefaultGroupName=Magic
DisableProgramGroupPage=yes
DisableDirPage=no
UsePreviousAppDir=yes
AllowNoIcons=yes
; --- per-user installation: never request elevation -------------------------
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=
; --- platform ---------------------------------------------------------------
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
MinVersion=10.0
; --- output -----------------------------------------------------------------
OutputDir=..\..\dist\installer
OutputBaseFilename=Magic-{#MyAppVersion}-windows-x64-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupLogging=yes
ChangesEnvironment=yes
CloseApplications=no
RestartApplications=no
LicenseFile=..\..\LICENSE
UninstallDisplayIcon={app}\bin\magic.exe
UninstallDisplayName={#MyAppName} {#MyAppVersion}
SetupIconFile=..\..\assets\magic-logo.ico
AppComments=Self-contained Magic {#MyAppVersion}: magic, mago, magic-lsp, magic-dap with bundled Python and MinGW-w64 GCC. Installs for the current user only.
DisableWelcomePage=no

[Files]
; Everything staged by build_installer.ps1: bin\, python\, mingw64\, runner.py,
; README_ZH.md, THIRD_PARTY_NOTICES.md, LICENSE, VERSION, magic.ico.
Source: "stage\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; NOTE: DisableProgramGroupPage=yes means /GROUP= is ignored on the command
; line; the Start Menu folder is always "Magic" (DefaultGroupName).
Name: "{group}\Magic Command Prompt"; Filename: "{cmd}"; Parameters: "/K ""set ""PATH={app}\bin;%PATH%"" && title Magic {#MyAppVersion} Command Prompt"""; WorkingDir: "{userdocs}"; IconFilename: "{app}\magic.ico"; Comment: "Open a command prompt with magic and mago on PATH"
Name: "{group}\Magic README (Chinese)"; Filename: "{app}\README_ZH.md"; IconFilename: "{app}\magic.ico"; Comment: "Installation, usage and uninstall notes"
Name: "{group}\Uninstall Magic {#MyAppVersion}"; Filename: "{uninstallexe}"; IconFilename: "{app}\magic.ico"

[Run]
; 1) Add <app>\bin to the current user's PATH (native helper; exact-preserving).
;    Runs at the end of installation, before the Finish dialog, and also in
;    silent mode.  Inno's ChangesEnvironment=yes broadcasts the change.
Filename: "{app}\bin\magic-env.exe"; Parameters: "add ""{app}\bin"""; Flags: runhidden waituntilterminated; StatusMsg: "Adding magic and mago to the current user's PATH..."
; 2) Optional: open the bundled Chinese README on the Finish page (interactive only).
Filename: "{app}\README_ZH.md"; Description: "View the bundled README (Chinese)"; Flags: postinstall shellexec skipifsilent nowait

[UninstallRun]
; First step of uninstallation: remove exactly <app>\bin from the user PATH.
; skipifdoesntexist keeps uninstall working even if the helper was removed by hand.
Filename: "{app}\bin\magic-env.exe"; Parameters: "remove ""{app}\bin"""; Flags: runhidden waituntilterminated skipifdoesntexist; RunOnceId: "MagicRemovePath"

[UninstallDelete]
; The launchers and bundled Python are configured not to write bytecode/cache
; files, but anything generated at runtime inside the private install tree
; (e.g. a user running python.exe directly, or future caches) must not prevent
; a clean uninstall.  The whole app directory belongs to Magic, so remove it.
Type: filesandordirs; Name: "{app}"
