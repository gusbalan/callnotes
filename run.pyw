# Ponto de entrada do CallNotes.exe (sem console).
# Sem argumentos: inicia o agente. Com argumentos: comandos do CLI (ex.: "draft").
import sys

if len(sys.argv) > 1:
    from callnotes.cli import main
else:
    from callnotes.agent import main

main()
