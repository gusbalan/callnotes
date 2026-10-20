# Ponto de entrada do CallNotes.exe (sem console).
#   CallNotes.exe                -> abre a janela principal (e fica na bandeja)
#   CallNotes.exe --background   -> só bandeja (usado na inicialização do Windows)
#   CallNotes.exe <comando> ...  -> comandos do CLI (draft, models, selftest...)
import sys

if len(sys.argv) > 1 and not sys.argv[1].startswith("--"):
    from callnotes.cli import main
else:
    from callnotes.agent import main

main()
