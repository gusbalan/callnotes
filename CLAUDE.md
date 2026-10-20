# CLAUDE.md — contexto para o Claude Code

## O que é
CallNotes: app **Windows auto-executável** (instalador Inno Setup + PyInstaller)
que detecta calls (Teams, Zoom, Google Meet, Zoho Meeting), mostra um popup,
grava microfone + áudio do sistema e, ao fim, gera **localmente** (sem nuvem,
sem API de IA) a ata — visão geral, itens de ação, próximos passos, tópicos com
pontos categorizados — e um e-mail de follow-up informal-corporativo, exibido
num editor dentro do app. Referência de UX: Granola / Notion AI Meeting Notes.

Usuário: Gustavo, pré-vendas da ManageEngine do Brasil. Atas e e-mails em PT-BR.

## Requisitos não negociáveis
- Usuário final **não instala Python** nem nada além do setup.
- **Nenhum serviço de IA externo** (nada de Claude/OpenAI API). Toda IA roda na
  máquina: faster-whisper (transcrição) e llama.cpp com GGUF (texto).
- E-mail: **nunca** abrir Outlook/cliente de e-mail nem enviar; só o editor
  próprio (`email_window.py`).
- Rede: só o download dos modelos na 1ª execução (evitável com o instalador
  offline) e a consulta de atualizações no GitHub Releases (`updates.repo`).
- Conversa paralela (futebol, clima, vida pessoal, áudio...) não entra na ata:
  o modelo marca tópicos como `fora_do_tema` e o código descarta.

## Arquitetura (`callnotes/`)
| Módulo | Responsabilidade |
|---|---|
| `agent.py` | Orquestrador: janela principal + bandeja, detecção em thread, popup, fila de processamento (`pipeline_lock`), status por etapa, atualização, instância única (2ª execução traz a janela via evento nomeado), log de erros fatais |
| `main_window.py` | Janela principal: sidebar com reuniões (agrupadas por data, busca, itens "gravando/processando") + abas Resumo, Tópicos, E-mail, Transcrição; fechar = esconder |
| `library.py` | Repositório de reuniões (uma pasta por reunião, `ata.json` com `meta`), busca, agrupamento, exclusão para a Lixeira |
| `theme.py` | Cores e botões do tema escuro |
| `updater.py` | GitHub Releases: verifica, baixa `CallNotes-Setup-X.exe` (confere SHA-256), instala em modo silencioso |
| `selftest.py` | `CallNotes.exe selftest`: carrega todas as libs/DLLs e monta a interface — roda no build |
| `detector.py` | `HKCU\...\CapabilityAccessManager\ConsentStore\microphone` (`LastUsedTimeStop == 0` = em uso). Desktop por exe; navegadores pelo título da janela. `diagnose_report()` |
| `popup.py` | Canto superior direito: "Reunião iniciada" [Iniciar transcrição][Encerrar] → indicador com cronômetro [Encerrar] |
| `recorder.py` | PyAudioWPatch: WASAPI loopback (`system.wav`) + mic (`mic.wav`), silêncio preenchido p/ alinhar |
| `transcriber.py` | faster-whisper (modelo local via `models.whisper_dir`), VAD, mescla canais, remoção de eco, filtro de alucinação |
| `models.py` | Registro dos modelos, busca (pasta do app → %LOCALAPPDATA%), download com retomada |
| `setup_window.py` | Janela da 1ª execução que baixa os modelos com progresso |
| `llm.py` | `LocalLLM` sobre llama-cpp-python; JSON forçado por gramática (`response_format` com schema) |
| `summarizer.py` + `prompts.py` | Map-reduce p/ modelo pequeno: trechos de ~2.500 tokens → tópicos (códigos ASCII de categoria) → merge → itens derivados por código → visão geral → e-mail em texto livre |
| `output.py` | `ata.md`, `ata.json`, `transcricao.txt`, `email.txt`; `update_email()` |
| `email_window.py` | `EmailEditor` (aba E-mail; autosave) e janela avulsa para o CLI |
| `pipeline.py` | áudio → transcrição → LLM → arquivos; libera o LLM ao fim (salvo `keep_loaded`) |
| `cli.py` | `agent | detect | process | draft | models download/status` (o .exe aceita os mesmos argumentos) |
| `config.py` | Defaults + `%LOCALAPPDATA%\CallNotes\config.yaml`; `FROZEN`, `PROJECT_DIR`, `RESOURCE_DIR` |

Empacotamento: `packaging/callnotes.spec` (PyInstaller onedir), `packaging/installer.iss`
(Inno Setup, por usuário, sem admin; `/DWithModels` embute os modelos),
`packaging/build.ps1`, `.github/workflows/build-windows.yml`.

## Release (atualização automática)
1. Atualize `__version__` em `callnotes/__init__.py`.
2. Commit + push no `main`.
3. Dispare o workflow com `publish_release=true` (Actions > Run workflow, ou
   `gh api -X POST repos/gusbalan/callnotes/actions/workflows/build-windows.yml/dispatches
   -f ref=main -f "inputs[publish_release]=true"`). Push de tag `vX.Y.Z` também funciona.
4. O workflow gera o instalador, roda o autoteste e a avaliação da IA, publica o
   relatório no branch `ci-report` e cria a Release com `CallNotes-Setup-X.Y.Z.exe`.
   Os apps instalados encontram a Release e oferecem a atualização.
   (O repositório precisa ser público para o app consultar a Release sem token.)

## Convenções
- Python 3.12, type hints, `from __future__ import annotations`.
- Imports exclusivos de Windows / pesados (`winreg`, `win32*`, `pyaudiowpatch`,
  `winotify`, `llama_cpp`, `faster_whisper`) dentro de funções, para os testes
  rodarem em qualquer SO.
- Tk só na thread principal.
- Textos de UI e comentários em português.

## Testes
```
pip install pytest pyyaml
pytest -q
```
`test_local_ai.py` usa um LLM simulado (`FakeLLM`) para testar o pipeline de
resumo, e um servidor HTTP local para o download com retomada. O teste de
schema→gramática roda de verdade no build (onde llama-cpp-python está instalado).

Teste manual no Windows (após o build): instalar, ver a janela de modelos,
`CallNotes.exe models status`, call de teste em cada plataforma, Diagnóstico de
detecção pela bandeja.

## Pontos a validar / próximos passos sugeridos
1. **Primeiro build no GitHub Actions**: conferir que o PyInstaller pegou as DLLs
   do llama.cpp (`_internal\llama_cpp\lib`) e do CTranslate2/onnxruntime.
2. **Qualidade do resumo** com calls reais; ajustar `prompts.py` e `chunk_tokens`.
3. **Nomes de executável do Zoho Meeting desktop** e pacote MSIX do Zoom.
4. **Transcrição ao vivo** em blocos de 30 s durante a call (reduz a espera final).
5. **GPU opcional**: build Vulkan do llama.cpp + `n_gpu_layers`.
6. **Diarização por pessoa** no canal "Participantes".
7. **Assinatura de código** do instalador (evita o aviso do SmartScreen).
