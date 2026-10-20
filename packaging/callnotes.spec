# PyInstaller: gera dist\CallNotes\CallNotes.exe com Python e todas as
# bibliotecas de IA embutidas (faster-whisper/CTranslate2, onnxruntime, llama.cpp).
# Uso: pyinstaller packaging\callnotes.spec --noconfirm --distpath dist --workpath build
import os

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # noqa: F821 (definido pelo PyInstaller)
ICON = os.path.join(ROOT, "packaging", "icon.ico")

datas = [
    (os.path.join(ROOT, "config.example.yaml"), "."),
    (ICON, "."),
]
datas += collect_data_files("faster_whisper")   # VAD (silero .onnx)
datas += collect_data_files("llama_cpp")        # llama_cpp/lib/*.dll é carregado desta pasta

binaries = []
for pkg in ("ctranslate2", "onnxruntime", "llama_cpp"):
    binaries += collect_dynamic_libs(pkg)

hiddenimports = (
    collect_submodules("pystray")
    + collect_submodules("llama_cpp")
    + ["pyaudiowpatch", "win32timezone", "winotify", "win32com.shell", "win32com.shell.shellcon"]
)

a = Analysis(  # noqa: F821
    [os.path.join(ROOT, "run.pyw")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["torch", "tensorflow", "matplotlib", "IPython", "pytest"],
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
