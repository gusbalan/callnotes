# PyInstaller: gera dist\CallNotes\CallNotes.exe com Python, a interface (callnotes\ui), o
# faster-whisper/CTranslate2/onnxruntime, o pywebview (WebView2) e os binários oficiais do
# llama.cpp (bin\llama\vulkan e bin\llama\cpu, baixados pelo build.ps1 em vendor\llama).
# Uso: pyinstaller packaging\callnotes.spec --noconfirm --distpath dist --workpath build
import glob
import os

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # noqa: F821 (definido pelo PyInstaller)
ICON = os.path.join(ROOT, "packaging", "icon.ico")

datas = [
    (os.path.join(ROOT, "config.example.yaml"), "."),
    (ICON, "."),
    (os.path.join(ROOT, "callnotes", "ui"), os.path.join("callnotes", "ui")),
    (os.path.join(ROOT, "tests", "sample_call.txt"), "tests"),     # usado por "CallNotes.exe bench"
]
datas += collect_data_files("faster_whisper")   # VAD (silero .onnx)
datas += collect_data_files("webview")          # ponte JS e DLLs do WebView2

# llama-server.exe + DLLs (só o necessário; as outras ferramentas do pacote ficam de fora)
for backend in ("vulkan", "cpu"):
    src = os.path.join(ROOT, "vendor", "llama", backend)
    files = [f for f in glob.glob(os.path.join(src, "*")) if f.endswith(".dll") or f.endswith("llama-server.exe")]
    if not any(f.endswith("llama-server.exe") for f in files):
        raise SystemExit(f"Faltam os binários do llama.cpp em {src} (rode packaging\\build.ps1)")
    datas += [(f, os.path.join("bin", "llama", backend)) for f in files]

binaries = []
for pkg in ("ctranslate2", "onnxruntime"):
    binaries += collect_dynamic_libs(pkg)

hiddenimports = (
    collect_submodules("pystray")
    + collect_submodules("webview")
    + collect_submodules("pycaw")
    + ["pyaudiowpatch", "win32timezone", "winotify", "win32com.shell", "win32com.shell.shellcon",
       "win32job", "win32clipboard", "comtypes.stream", "clr", "clr_loader"]
)

a = Analysis(  # noqa: F821
    [os.path.join(ROOT, "run.pyw")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["torch", "tensorflow", "matplotlib", "IPython", "pytest", "tkinter", "llama_cpp"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CallNotes",
    console=False,
    icon=ICON,
    upx=False,
    version=None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="CallNotes", upx=False)  # noqa: F821
