; Instalador do ManageEngine CallNotes (Inno Setup 6).
; Gerado pelo build.ps1:  ISCC /DAppVersion=0.4.0 [/DWithModels] installer.iss
; Instala para o usuário atual, sem precisar de administrador.
; O AppId e o nome do arquivo (CallNotes-Setup-X.Y.Z.exe) são os mesmos da v0.3: quem tem a
; v0.3 instalada recebe esta versão pela atualização automática, na mesma pasta.

#ifndef AppVersion
  #define AppVersion "0.4.0"
#endif

[Setup]
AppId={{8C1F2B7A-3E4D-4A8B-9C2E-5F6A7B8C9D0E}
AppName=ManageEngine CallNotes
AppVersion={#AppVersion}
AppVerName=ManageEngine CallNotes {#AppVersion}
AppPublisher=Gustavo Balan Lima — ManageEngine do Brasil
DefaultDirName={localappdata}\Programs\CallNotes
DefaultGroupName=CallNotes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=Output
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\CallNotes.exe
UninstallDisplayName=ManageEngine CallNotes
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
CloseApplications=force
#ifdef WithModels
  ; Modelos de IA embutidos (perfil "notebook": Whisper small + Qwen3-4B, ~3 GB): setup .exe + .bin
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

[InstallDelete]
; atalhos e arquivos da v0.3 (o nome mudou para "ManageEngine CallNotes"; a interface Tk saiu)
Type: files; Name: "{group}\CallNotes.lnk"
Type: files; Name: "{userstartup}\CallNotes.lnk"
Type: files; Name: "{userdesktop}\CallNotes.lnk"
Type: filesandordirs; Name: "{app}\_internal\llama_cpp"
Type: filesandordirs; Name: "{app}\_internal\tcl"
Type: filesandordirs; Name: "{app}\_internal\tk"

[Files]
Source: "..\dist\CallNotes\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#ifdef WithModels
Source: "models\*"; DestDir: "{app}\models"; Flags: ignoreversion recursesubdirs createallsubdirs nocompression
#endif

[Icons]
Name: "{group}\ManageEngine CallNotes"; Filename: "{app}\CallNotes.exe"
Name: "{group}\Desinstalar ManageEngine CallNotes"; Filename: "{uninstallexe}"
Name: "{userstartup}\ManageEngine CallNotes"; Filename: "{app}\CallNotes.exe"; Parameters: "--background"; Tasks: startup
Name: "{userdesktop}\ManageEngine CallNotes"; Filename: "{app}\CallNotes.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\CallNotes.exe"; Description: "Abrir o CallNotes agora"; Flags: nowait postinstall skipifsilent
; Atualização automática (instalação silenciosa): reabre o app sozinho
Filename: "{app}\CallNotes.exe"; Parameters: "--background"; Flags: nowait; Check: WizardSilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM CallNotes.exe"; Flags: runhidden; RunOnceId: "KillCallNotes"
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM llama-server.exe"; Flags: runhidden; RunOnceId: "KillLlamaServer"

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  { o llama-server roda a partir da pasta do app: encerra antes de copiar os arquivos }
  if CurStep = ssInstall then
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM llama-server.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;
