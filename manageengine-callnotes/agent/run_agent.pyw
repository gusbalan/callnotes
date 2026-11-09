# Ponto de entrada do CallNotesAgent.exe (sem console).
# Erros de inicialização vão para startup-error.txt (em %LOCALAPPDATA%\ManageEngine CallNotes
# e na pasta atual), em vez de uma caixa de diálogo que travaria execuções automáticas.
import os
import sys
import traceback

try:
    from me_agent.agent import main
except BaseException:  # noqa: BLE001
    text = traceback.format_exc()
    for folder in (os.path.join(os.environ.get("LOCALAPPDATA", "."), "ManageEngine CallNotes"), os.getcwd()):
        try:
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "startup-error.txt"), "w", encoding="utf-8") as f:
                f.write(text)
        except OSError:
            pass
    sys.exit(3)

main()
