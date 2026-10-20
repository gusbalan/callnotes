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
- Única chamada de rede permitida: download dos modelos na 1ª execução (evitável
  com o instalador offline).

## Arquitetura (`callnotes/`)
| Módulo | Responsabilidade |
|---|---|
| `agent.py` | Orquestrador: bandeja (pystray), detecção em thread, popup/janelas Tk na thread principal (via `Agent.ui` queue), fila de processamento (`pipeline_lock`), status por etapa |
| `detector.py` | `HKCU\...\CapabilityAccessManager\ConsentStore\microphone` (`LastUsedTimeStop == 0` = em uso). Desktop por exe; navegadores pelo título da janela. `diagnose_report()` |
| `popup.py` | Popup sem borda, topmost, com timeout |
| `recorder.py` | PyAudioWPatch: WASAPI loopback (`system.wav`) + mic (`mic.wav`), silêncio preenchido p/ alinhar |
| `transcriber.py` | faster-whisper (modelo local via `models.whisper_dir`), VAD, mescla canais, remoção de eco, filtro de alucinação |
| `models.py` | Registro dos modelos, busca (pasta do app → %LOCALAPPDATA%), download com retomada |
| `setup_window.py` | Janela da 1ª execução que baixa os modelos com progresso |
| `llm.py` | `LocalLLM` sobre llama-cpp-python; JSON forçado por gramática (`response_format` com schema) |
| `summarizer.py` + `prompts.py` | Map-reduce p/ modelo pequeno: trechos de ~2.500 tokens → tópicos (códigos ASCII de categoria) → merge → itens derivados por código → visão geral → e-mail em texto livre |
| `output.py` | `ata.md`, `ata.json`, `transcricao.txt`, `email.txt`; `update_email()` |
| `email_window.py` | Editor do rascunho (Para/Assunto/Mensagem, copiar, salvar) |
| `pipeline.py` | áudio → transcrição → LLM → arquivos; libera o LLM ao fim (salvo `keep_loaded`) |
| `cli.py` | `agent | detect | process | draft | models download/status` (o .exe aceita os mesmos argumentos) |
| `config.py` | Defaults + `%LOCALAPPDATA%\CallNotes\config.yaml`; `FROZEN`, `PROJECT_DIR`, `RESOURCE_DIR` |

Empacotamento: `packaging/callnotes.spec` (PyInstaller onedir), `packaging/installer.iss`
(Inno Setup, por usuário, sem admin; `/DWithModels` embute os modelos),
`packaging/build.ps1`, `.github/workflows/build-windows.yml`.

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
