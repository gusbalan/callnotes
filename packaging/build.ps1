# Gera o instalador do ManageEngine CallNotes (CallNotes-Setup-<versão>.exe).
#
# Roda no GitHub Actions (.github/workflows/build-windows.yml) ou numa máquina Windows com
# Python 3.12 e Inno Setup 6. Não precisa mais de compilador C++: o modelo de texto roda no
# llama-server.exe oficial do llama.cpp (Release pinada abaixo, conferida por SHA-256).
#
#   powershell -ExecutionPolicy Bypass -File packaging\build.ps1 [-WithModels] [-Version 0.4.0] [-SkipTests]
#
# -WithModels  embute os modelos do perfil "notebook" (Whisper small + Qwen3-4B, ~3 GB) -> instalador offline.
param(
    [switch]$WithModels,
    [switch]$SkipTests,
    [string]$Version = ""
)
$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $root

# llama.cpp oficial (github.com/ggml-org/llama.cpp/releases)
$LlamaTag = "b12847"
$LlamaAssets = @{
    "vulkan" = @{ file = "llama-$LlamaTag-bin-win-vulkan-x64.zip"; sha256 = "f6eb269849e7417fb29236fa54a2ead43f34868ea0a11ed4882cf86086ebd896" }
    "cpu"    = @{ file = "llama-$LlamaTag-bin-win-cpu-x64.zip";    sha256 = "46021d98ce4912079b9aadae88ab24b4980dda3df40d07797e0dc7c9818462c2" }
}

# A versão vem de callnotes/__init__.py; se -Version for passado, ele prevalece e é gravado lá.
$init = "callnotes\__init__.py"
if ($Version) {
    $text = (Get-Content $init -Raw -Encoding utf8) -replace '__version__ = "[^"]*"', "__version__ = `"$Version`""
    [IO.File]::WriteAllText((Resolve-Path $init), $text, [Text.UTF8Encoding]::new($false))
} else {
    $Version = [regex]::Match((Get-Content $init -Raw), '__version__ = "([^"]+)"').Groups[1].Value
}
Write-Host "==> ManageEngine CallNotes $Version"

function Run($exe, [string[]]$argList) {
    & $exe @argList
    if ($LASTEXITCODE -ne 0) { throw "Falhou: $exe $($argList -join ' ')" }
}

Write-Host "==> llama.cpp $LlamaTag (Vulkan + CPU)"
foreach ($backend in $LlamaAssets.Keys) {
    $dest = Join-Path $root "vendor\llama\$backend"
    if (Test-Path (Join-Path $dest "llama-server.exe")) { continue }
    $a = $LlamaAssets[$backend]
    $zip = Join-Path $env:TEMP $a.file
    Invoke-WebRequest "https://github.com/ggml-org/llama.cpp/releases/download/$LlamaTag/$($a.file)" -OutFile $zip -UseBasicParsing
    $h = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
    if ($h -ne $a.sha256) { throw "SHA-256 diferente em $($a.file): $h" }
    New-Item -ItemType Directory -Force $dest | Out-Null
    Expand-Archive $zip -DestinationPath $dest -Force
    Remove-Item $zip
}

Write-Host "==> Ambiente de build"
if (-not (Test-Path ".build-venv")) {
    $local = @("$env:LOCALAPPDATA\Programs\Python\Python312\python.exe", "$env:ProgramFiles\Python312\python.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
    if (Get-Command py -ErrorAction SilentlyContinue) { Run "py" @("-3.12", "-m", "venv", ".build-venv") }
    elseif ($local) { Run $local @("-m", "venv", ".build-venv") }   # instalado agora, ainda fora do PATH
    else { Run "python" @("-m", "venv", ".build-venv") }
}
$py = Join-Path $root ".build-venv\Scripts\python.exe"
Run $py @("-m", "pip", "install", "--upgrade", "pip", "wheel", "-q")
Run $py @("-m", "pip", "install", "-r", "requirements.txt", "pyinstaller>=6.10", "pytest", "-q")
if (-not $SkipTests) { Run $py @("-m", "pytest", "-q", "tests") }

if ($WithModels) {
    Write-Host "==> Baixando os modelos do perfil notebook para embutir"
    $env:CALLNOTES_CONFIG = Join-Path $env:TEMP "callnotes-offline.yaml"
    "transcription: {model: small}`nllm: {model: qwen3-4b}" | Set-Content $env:CALLNOTES_CONFIG -Encoding utf8
    Run $py @("-m", "callnotes", "models", "download", "--dest", "packaging\models")
    Remove-Item Env:CALLNOTES_CONFIG
}

Write-Host "==> Empacotando o executável"
Run $py @("-m", "PyInstaller", "packaging\callnotes.spec", "--noconfirm", "--clean",
          "--distpath", "dist", "--workpath", "build")

Write-Host "==> Autoteste do executável"
$st = Start-Process "dist\CallNotes\CallNotes.exe" -ArgumentList "selftest", "--out", "selftest.txt" -Wait -PassThru
Get-Content "selftest.txt" -Encoding utf8
if ($st.ExitCode -ne 0) { throw "Autoteste do executável falhou" }

Write-Host "==> Gerando o instalador"
$iscc = @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
    Run "choco" @("install", "innosetup", "-y", "--no-progress")
    $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
}
$defs = @("/DAppVersion=$Version")
if ($WithModels) { $defs += "/DWithModels" }
Run $iscc ($defs + @("packaging\installer.iss"))

Write-Host "Pronto: packaging\Output\"
Get-ChildItem "packaging\Output" | Format-Table Name, @{n = "MB"; e = { [int]($_.Length / 1MB) } }
