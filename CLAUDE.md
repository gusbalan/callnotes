# CLAUDE.md — contexto para o Claude Code

## O que é
ManageEngine CallNotes (v0.4): app **Windows auto-executável** (instalador Inno Setup + PyInstaller)
que detecta calls (Teams, Zoom, Google Meet, Zoho Meeting, Webex), mostra um popup, grava microfone +
áudio do sistema, **transcreve ao vivo** e, ao encerrar, gera **localmente** (sem nuvem, sem API de IA)
os Tópicos de relevância, as Partes envolvidas, a transcrição com falantes e o e-mail de follow-up,
exibidos numa janela com a identidade ManageEngine. Referência de UX: estudo do Notion AI Meeting Notes
em `docs/estudo-notion.md`; plano e medições em `docs/plano-v0.4.md`.

Usuário: Gustavo, pré-vendas da ManageEngine do Brasil. Interface, atas, e-mails e comentários em PT-BR.

## Requisitos não negociáveis
- Usuário final **não instala Python** nem nada além do setup (por usuário, sem admin).
- **Nenhum serviço de IA externo**. Toda IA roda na máquina: faster-whisper (transcrição) e
  `llama-server.exe` oficial do llama.cpp com GGUF (texto), ouvindo só em 127.0.0.1.
- E-mail: **nunca** abrir Outlook/cliente de e-mail nem enviar; só o editor da aba E-mail (copiar).
- Rede: só o download dos modelos na 1ª execução (evitável com o instalador offline) e a consulta de
  atualizações no GitHub Releases (`updates.repo`). A interface não carrega nada da internet.
- Conversa paralela (futebol, clima, vida pessoal, áudio...) não entra na análise: o modelo marca o
  tópico como `fora_do_tema` / `assuntos_descartados` e o código descarta.
- Identidade ManageEngine: grafite #231F20, amarelo #FFCD22, azul #0078B6, verde #009A50, vermelho #CA2031;
  logos em `callnotes/ui/assets/`.
- Notion: só conclusões próprias no `docs/estudo-notion.md`; nada de código, textos ou assets do Notion.

## Arquitetura (`callnotes/`)
| Módulo | Responsabilidade |
|---|---|
| `agent.py` | Orquestrador e máquina de estados (gravando → pausada → processando → pronta/erro/sem_fala): detecção em thread, popup, pílula, avisos "A reunião acabou?"/"Ainda está aí?", fila (`pipeline_lock`), bandeja, atualização, instância única, recuperação de conversas interrompidas |
| `ui.py` + `ui/` | pywebview + WebView2: janela principal (`index.html`, `app.js`, `styles.css`, adaptados do front-end da v0.1/Catalyst), popup (`popup.html`) e pílula (`pill.html`). Classe `Api` = métodos chamados pelo JS; `Ui.push()` avisa o JS (`window.cn.onEvent`) |
| `detector.py` | 3 sinais: microfone em uso (registro ConsentStore, obrigatório) + saída de áudio do app (pycaw) + UDP do app (psutil); "inativo" veta, "desconhecido" não. Navegadores pelo título da janela. `diagnose_report()` |
| `recorder.py` | PyAudioWPatch: WASAPI loopback (`system.wav`) + mic (`mic.wav`), silêncio preenchido p/ alinhar, `AudioBuffer` 16 kHz para o ao vivo, nível dBFS, pausa, não deixa o PC suspender |
| `live.py` | Transcrição ao vivo em blocos de ~30 s cortados no silêncio, 1 s de sobreposição, eco removido |
| `transcriber.py` | faster-whisper + filtros (alucinação, RMS, repetição, eco), `Segment(start, end, channel, text)` |
| `llm_server.py` | Sobe/derruba o `llama-server.exe` (Vulkan se houver GPU, senão CPU), job object, JSON por schema, reinício se travar, estatísticas por chamada |
| `analysis.py` | Análise (portada do worker Catalyst): tópicos por trecho (~2.500 tokens, schema), relevância derivada por código, partes envolvidas, falantes (só com auto-identificação), e-mail, notas do usuário como ênfase |
| `pipeline.py` | transcrição (ao vivo ou do WAV) → análise → arquivos; `reprocess()` |
| `output.py` / `library.py` | Pasta por conversa em Documentos\CallNotes (`ata.json`, `segments.json`, `transcricao.txt`, `ata.md`, `email.txt`, `notas.md`), criada já no início da gravação; leitura das atas da v0.3 |
| `convlog.py` | Log por conversa em `%LOCALAPPDATA%\ManageEngine CallNotes\logs\<conversa>\` (`events.jsonl`, `summary.json`), sem o texto da call |
| `hardware.py` / `models.py` | Perfil (gpu / workstation / notebook) e modelos `auto`; registro, busca e download com retomada; localiza `bin\llama\<backend>\llama-server.exe` |
| `config.py` | Defaults + `%LOCALAPPDATA%\ManageEngine CallNotes\config.yaml`; migra config e modelos da v0.3 (`%LOCALAPPDATA%\CallNotes`) |
| `updater.py` | GitHub Releases: verifica, baixa `CallNotes-Setup-X.exe` (confere SHA-256), instala em modo silencioso |
| `cli.py` | `agent | detect | hardware | process | summarize-text | bench | models | selftest` |
| `selftest.py` | `CallNotes.exe selftest`: libs, llama-server (JSON por schema), detector e interface WebView2 |

`manageengine-callnotes/` = v0.1 no Zoho Catalyst, **congelada** (referência; não é mais publicada).

Modelos padrão medidos neste PC (Xeon E5-2666 v3 + RX 6600M 8 GB): Whisper `large-v3-turbo` +
Qwen3-4B-Instruct-2507 na GPU; call de 6 min → ata 106 s após encerrar (ver `docs/plano-v0.4.md` §11).

Empacotamento: `packaging/callnotes.spec` (PyInstaller onedir, inclui `callnotes/ui` e `vendor/llama` →
`_internal/bin/llama`), `packaging/installer.iss` (mesmo AppId da v0.3; `/DWithModels` embute Whisper
small + Qwen3-4B), `packaging/build.ps1` (baixa o llama.cpp pinado por SHA-256, testes, PyInstaller,
selftest, ISCC), `packaging/make_icon.py`, `.github/workflows/build-windows.yml`.

## Release (atualização automática)
1. Atualize `__version__` em `callnotes/__init__.py`.
2. Commit + push no `main`.
3. Dispare o workflow com `publish_release=true` (Actions > Run workflow, ou
   `gh api -X POST repos/gusbalan/callnotes/actions/workflows/build-windows.yml/dispatches
   -f ref=main -f "inputs[publish_release]=true"`). Push de tag `vX.Y.Z` também funciona.
4. O workflow gera o instalador, roda testes, autoteste e avaliação da IA, publica o relatório no
   branch `ci-report` e cria a Release com `CallNotes-Setup-X.Y.Z.exe`.
   **O repositório precisa ser público** (ou os instaladores precisam ir para um repositório público
   apontado em `updates.repo`) para o app consultar a Release sem token.

## Desenvolvimento neste PC
```
.venv\Scripts\python.exe -m pytest -q tests          # testes (LLM simulado)
.venv\Scripts\pythonw.exe run.pyw                     # abre o app
.venv\Scripts\python.exe -m callnotes bench --audio call.wav --llm qwen3-4b
.venv\Scripts\python.exe tests\e2e\run_e2e.py         # call simulada (Zoom.exe falso) ponta a ponta
.venv\Scripts\python.exe tests\e2e\make_preview.py <atas> <saída>   # prévia estática da interface
powershell -ExecutionPolicy Bypass -File packaging\build.ps1        # instalador em packaging\Output
```
`vendor/`, `bench/`, `.venv/`, `.build-venv/`, `dist/`, `build/` ficam fora do Git.

## Convenções
- Python 3.12, type hints, `from __future__ import annotations`.
- Imports exclusivos de Windows / pesados (`winreg`, `win32*`, `pyaudiowpatch`, `pycaw`, `webview`,
  `faster_whisper`) dentro de funções, para os testes rodarem sem hardware.
- O loop do pywebview roda na thread principal; as outras threads falam com a interface por `Ui.push()`.
- Testes nunca tocam a pasta real do usuário (`tests/conftest.py` define `CALLNOTES_HOME`).

## Pontos a validar / próximos passos sugeridos
1. **Call real** em Teams, Zoom, Meet e Zoho Meeting: sinais do detector (`CallNotes.exe detect`),
   separação da voz do usuário (microfone) e qualidade da ata.
2. **Nomes de executável do Zoho Meeting desktop** e pacote MSIX do Zoom.
3. **Repositório público ou repositório só de Releases** para a atualização automática funcionar.
4. **Análise incremental durante a call** (tópicos a cada ~5 min na GPU) para reduzir ainda mais a espera.
5. **Diarização por pessoa** no canal "Participantes" (hoje: só auto-identificação).
6. **Assinatura de código** do instalador (evita o aviso do SmartScreen).
