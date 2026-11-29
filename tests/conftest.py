"""Os testes nunca tocam a pasta real do usuário (%LOCALAPPDATA%\\ManageEngine CallNotes)."""
import os
import sys
import tempfile
from pathlib import Path

os.environ["CALLNOTES_HOME"] = tempfile.mkdtemp(prefix="callnotes-test-")
sys.path.insert(0, str(Path(__file__).resolve().parent))
