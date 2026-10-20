; Instalador do CallNotes (Inno Setup 6).
; Gerado pelo build.ps1:  ISCC /DAppVersion=0.2.0 [/DWithModels] installer.iss
; Instala para o usuário atual, sem precisar de administrador.

#ifndef AppVersion
  #define AppVersion "0.3.0"
#endif

[Setup]
AppId={{8C1F2B7A-3E4D-4A8B-9C2E-5F6A7B8C9D0E}
AppName=CallNotes
AppVersion={#AppVersion}
AppPublisher=Gustavo Balan Lima
DefaultDirName={localappdata}\Programs\CallNotes
DefaultGroupName=CallNotes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=Output
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\CallNotes.exe
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
CloseApplications=force
#ifdef WithModels
  ; Modelos de IA embutidos (~3 GB): o setup é dividido em .exe + .bin
  OutputBaseFilename=CallNotes-Setup-Offline-{#AppVersion}
  DiskSpanning=yes
  DiskSliceSize=max
#else
  OutputBaseFilename=CallNotes-Setup-{#AppVersion}
#endif

[Languages]
Name: "ptbr"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "startup"; Description: "Iniciar o CallNotes junto com o Windows (recomendado)"; GroupDescription: "Opções:"
Name: "desktopicon"; Description: "Criar atalho na área de trabalho"; GroupDescription: "Opções:"; Flags: unchecked

[Files]
Source: "..\dist\CallNotes\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#ifdef WithModels
Source: "models\*"; DestDir: "{app}\models"; Flags: ignoreversion recursesubdirs createallsubdirs nocompression
#endif

[Icons]
Name: "{group}\CallNotes"; Filename: "{app}\CallNotes.exe"
Name: "{group}\Desinstalar CallNotes"; Filename: "{uninstallexe}"
Name: "{userstartup}\CallNotes"; Filename: "{app}\CallNotes.exe"; Parameters: "--background"; Tasks: startup
Name: "{userdesktop}\CallNotes"; Filename: "{app}\CallNotes.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\CallNotes.exe"; Description: "Abrir o CallNotes agora"; Flags: nowait postinstall skipifsilent
; Atualização automática (instalação silenciosa): reabre o app sozinho
Filename: "{app}\CallNotes.exe"; Parameters: "--background"; Flags: nowait; Check: WizardSilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM CallNotes.exe"; Flags: runhidden; RunOnceId: "KillCallNotes"
