; Instalador do agente do ManageEngine CallNotes (Inno Setup 6). Por usuário, sem administrador.
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{4E7B5C2A-9D3F-4C61-8A0E-2B7D6F1C9E34}
AppName=ManageEngine CallNotes Agent
AppVersion={#AppVersion}
AppPublisher=ManageEngine do Brasil
DefaultDirName={localappdata}\Programs\ManageEngine CallNotes Agent
DefaultGroupName=ManageEngine CallNotes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=Output
OutputBaseFilename=ManageEngine-CallNotes-Agent-Setup-{#AppVersion}
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\CallNotesAgent.exe
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
CloseApplications=force

[Languages]
Name: "ptbr"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "startup"; Description: "Iniciar o agente junto com o Windows (recomendado)"; GroupDescription: "Opções:"

[Files]
Source: "..\dist\CallNotesAgent\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\ManageEngine CallNotes Agent"; Filename: "{app}\CallNotesAgent.exe"
Name: "{group}\Desinstalar o agente"; Filename: "{uninstallexe}"
Name: "{userstartup}\ManageEngine CallNotes Agent"; Filename: "{app}\CallNotesAgent.exe"; Tasks: startup

[Run]
Filename: "{app}\CallNotesAgent.exe"; Description: "Abrir o agente agora"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM CallNotesAgent.exe"; Flags: runhidden; RunOnceId: "KillAgent"
