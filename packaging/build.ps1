# Gera o instalador do CallNotes (CallNotes-Setup-<versão>.exe).
#
# Roda sozinho no GitHub Actions (.github/workflows/build-windows.yml) — é o
# caminho recomendado, não exige nada instalado no seu PC.
# Para rodar numa máquina Windows de build: Python 3.12 + "Desktop development
# with C++" do Visual Studio Build Tools (para compilar o llama.cpp).
#
#   powershell -ExecutionPolicy Bypass -File packaging\build.ps1 [-WithModels] [-Version 0.2.0]
#
# -WithModels  embute os modelos de IA (~3 GB) -> instalador 100% offline.
param(
    [switch]$WithModels,
    [string]$Version = ""
)
$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $root

# A versão vem de callnotes/__init__.py; se -Version for passado, ele prevalece e é gravado lá.
$init = "callnotes\__init__.py"
if ($Version) {
    (Get-Content $init -Raw) -replace '__version__ = "[^"]*"', "__version__ = `"$Version`"" |
        Set-Content $init -NoNewline -Encoding utf8
} else {
    $Version = [regex]::Match((Get-Content $init -Raw), '__version__ = "([^"]+)"').Groups[1].Value
}
Write-Host "==> CallNotes $Version"

function Run($exe, [string[]]$argList) {
    & $exe @argList
    if ($LASTEXITCODE -ne 0) { throw "Falhou: $exe $($argList -join ' ')" }
}

Write-Host "==> Ambiente de build"
if (-not (Test-Path ".build-venv")) {
    if (Get-Command py -ErrorAction SilentlyContinue) { Run "py" @("-3.12", "-m", "venv", ".build-venv") }
    else { Run "python" @("-m", "venv", ".build-venv") }
}
$py = Join-Path $root ".build-venv\Scripts\python.exe"
Run $py @("-m", "pip", "install", "--upgrade", "pip", "wheel")

Write-Host "==> Compilando llama.cpp para CPU (AVX2 genérico, roda em qualquer PC x64 moderno)"
$env:CMAKE_ARGS = "-DGGML_NATIVE=OFF -DGGML_AVX=ON -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON"
$env:FORCE_CMAKE = "1"
Run $py @("-m", "pip", "install", "--no-binary", "llama-cpp-python", "llama-cpp-python>=0.3.8")

Write-Host "==> Dependências do app"
Run $py @("-m", "pip", "install", "-r", "requirements.txt", "pyinstaller>=6.10", "pytest")
Run $py @("-m", "pytest", "-q")

if ($WithModels) {
    Write-Host "==> Baixando modelos de IA para embutir"
    Run $py @("-m", "callnotes", "models", "download", "--dest", "packaging\models")
}

Write-Host "==> Empacotando o executável"
Run $py @("-m", "PyInstaller", "packaging\callnotes.spec", "--noconfirm", "--clean",
          "--distpath", "dist", "--workpath", "build")

Write-Host "==> Autoteste do executável"
$st = Start-Process "dist\CallNotes\CallNotes.exe" -ArgumentList "selftest", "--out", "selftest.txt" -Wait -PassThru
Get-Content "selftest.txt"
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
