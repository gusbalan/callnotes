# PyInstaller: dist\CallNotesAgent\CallNotesAgent.exe (sem console)
import os

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # noqa: F821

a = Analysis(  # noqa: F821
    [os.path.join(ROOT, "run_agent.pyw")],
    pathex=[ROOT],
    datas=[(os.path.join(SPECPATH, "icon.ico"), ".")],
    hiddenimports=collect_submodules("pystray") + collect_submodules("numpy._core") + ["pyaudiowpatch", "win32timezone", "winotify"],
    excludes=["matplotlib", "IPython", "pytest", "torch"],
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="CallNotesAgent", console=False,  # noqa: F821
          icon=os.path.join(SPECPATH, "icon.ico"), upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="CallNotesAgent", upx=False)  # noqa: F821
