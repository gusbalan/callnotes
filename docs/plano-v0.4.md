# Plano do ManageEngine CallNotes v0.4 — Fase 2

> 29/11/2026 · Base: código em `D:\CallNotes` (commit `80848cc`), estudo em `docs/estudo-notion.md`.
> Objetivo: um único app Windows, 100% local e sem custo. Junta o motor da v0.3 (`callnotes/`) com a
> interface e a análise da v0.1 no Catalyst (`manageengine-callnotes/`) e os padrões de UX do estudo
> do Notion.

## 1. Decisões principais (para aprovar)

| # | Decisão | Por quê |
|---|---|---|
| D1 | **Interface em HTML/CSS/JS dentro de uma janela nativa** (pywebview + WebView2), reaproveitando `client/index.html`, `styles.css` e `app.js` da versão Catalyst. As chamadas `fetch('/server/callnotes_api/...')` passam a ser chamadas a uma API Python local (`window.pywebview.api`), sem servidor HTTP. | A identidade visual ManageEngine e as abas já existem no front-end do Catalyst. O Tk da v0.3 não consegue reproduzir esse visual. O WebView2 já vem no Windows 10/11 (aqui: 158.0). |
| D2 | **LLM via `llama-server.exe` oficial do llama.cpp** (build Vulkan + fallback CPU AVX2), rodando como processo filho em `127.0.0.1` numa porta aleatória, no lugar do `llama-cpp-python`. | Tem GPU AMD/Intel/NVIDIA pelo Vulkan sem compilar nada (o build da v0.3 exige Visual Studio Build Tools). Força JSON por schema (`json_schema`). Isola falhas: se o modelo travar, mata-se o processo, não o app. |
| D3 | **Transcrição ao vivo em blocos de ~30 s** durante a call, com corte no silêncio mais próximo (janela de 25–35 s) e sobreposição de 1 s com deduplicação. | Ao parar a call só falta o último bloco e a análise. A transcrição aparece ao vivo na aba. |
| D4 | **Modelos escolhidos pelo hardware**, com um benchmark rápido na 1ª execução (ver §4). Padrão para este PC: Whisper `large-v3-turbo` (int8) + **Qwen3-30B-A3B-Instruct-2507** Q4_K_M (GPU parcial + CPU). Em notebooks de 16 GB: Whisper `small` + Qwen3-4B-Instruct-2507. | O 30B-A3B só ativa ~3B de parâmetros por token, então roda rápido mesmo na CPU e escreve atas bem melhores que o 4B. Com 32 GB de RAM cabe com folga. |
| D5 | **Manter o mesmo `AppId` do Inno Setup e o mesmo nome do ativo** (`CallNotes-Setup-X.Y.Z.exe`) no mesmo repositório. | Assim quem tem a v0.3 instalada recebe a v0.4 pela atualização automática. |
| D6 | **Dados do usuário migram para `%LOCALAPPDATA%\ManageEngine CallNotes\`** (config, logs, modelos). As atas continuam em `Documentos\CallNotes\`. Na 1ª execução a v0.4 importa o `config.yaml` e os modelos de `%LOCALAPPDATA%\CallNotes\`. | Cumpre o caminho de logs pedido e não perde nada da v0.3. |
| D7 | **Aba extra "Notas"** (anotações livres durante a call, usadas como ênfase na análise), além das 4 abas pedidas. | Um dos padrões mais úteis do estudo. É opcional: se preferir, fica só nas 4 abas. |

## 2. Arquitetura unificada

```
                     ┌──────────────── processo CallNotes.exe ────────────────┐
 bandeja (pystray) ──┤ agent (orquestrador, estados, fila, logs)               │
                     │   ├─ detector ── registro do mic + sessões de áudio     │
                     │   │              + UDP do processo (sinais combinados)  │
                     │   ├─ recorder ── WASAPI mic + loopback, blocos de 30 s  │
                     │   ├─ live_transcriber (thread) ── faster-whisper        │
                     │   ├─ analysis (pós-call) ──────── llm_server ──────────────▶ llama-server.exe
                     │   ├─ library / output / convlog                         │    (127.0.0.1, Vulkan/CPU)
                     │   └─ updater (GitHub Releases)                          │
                     │ ui: janela principal + popup + pílula (pywebview/WebView2)
                     └────────────────────────────────────────────────────────┘
```

### Módulos e origem

| Módulo v0.4 | Origem | O que muda |
|---|---|---|
| `config.py` | v0.3 | Pasta `ManageEngine CallNotes`, migração da v0.3, novos campos (`live`, `hardware_profile`, `ui.notes_tab`, `retention`). |
| `detector.py` | v0.3 + Notion | Sinal 1: registro do mic (como hoje). **Novos:** sinal 2, sessão de áudio de saída ativa do mesmo processo (`pycaw`, IAudioSessionManager2); sinal 3, sockets UDP do processo fora do loopback (`psutil`). Regra do Notion: só é call se nenhum sinal disponível disser "inativo". Fim da call: mic liberado por `end_grace_s` → pergunta "A reunião acabou?" na pílula. `diagnose_report()` mostra os 3 sinais. |
| `recorder.py` | v0.3 | Além dos WAVs completos, emite **blocos alinhados de mic + sistema** numa fila. Mede o nível (dBFS) para a onda da pílula e para o alerta de silêncio. Liga `SetThreadExecutionState` (não dormir) durante a gravação. |
| `live_transcriber.py` | novo (base: `transcriber.py` v0.3 + `transcribe.py` Catalyst) | Consome os blocos, transcreve mic e sistema e remove o eco. Filtro de alucinação completo do Catalyst (frases típicas, `[música]`, RMS do trecho, repetições). Grava `segments.jsonl` incrementalmente e avisa a UI. |
| `transcriber.py` | v0.3 | Fica para o modo "processar arquivo" (CLI) e para retranscrever. Compartilha os filtros com o `live_transcriber`. |
| `llm_server.py` | novo | Sobe/derruba o `llama-server.exe`, escolhe Vulkan ou CPU, faz health check, aplica timeout por chamada e reinicia em caso de travamento. Mesma interface `chat()` / `chat_json()` / `count_tokens()` para os testes com `FakeLLM`. |
| `analysis.py` | **Catalyst** (`worker/analysis.py`) | Tipos de ponto (ação, dor, insight, próximo passo, decisão, risco, pergunta, contexto), "Tópicos de relevância", "Partes envolvidas" e atribuição de falantes. Adaptações: trechos de ~2.500 tokens (sem o limite de 60 s), JSON forçado por schema, uso das Notas do usuário como ênfase, e o e-mail de follow-up da v0.3 (`prompts.email_*`, `parse_email`). Descarte de conversa paralela mantido (`assuntos_descartados`). |
| `prompts.py` | v0.3 + Catalyst | Unifica os prompts e acrescenta um vocabulário ManageEngine (nomes de produtos) para o `initial_prompt`/hotwords do Whisper e para o LLM. |
| `pipeline.py` | v0.3 | Etapas nomeadas com progresso (finalizando transcrição → analisando trechos x/y → partes envolvidas → quem falou → e-mail), cada uma registrada no log da conversa. |
| `library.py`, `output.py` | v0.3 | `ata.json` passa a ter o formato da análise do Catalyst (`relevancia`, `partes`, `falantes`, `estatisticas`) + `email` + `notas`. Leitor compatível com atas da v0.3. |
| `convlog.py` | novo (ideia do `joblog.py`) | Log por conversa (ver §6). |
| `ui/` (`index.html`, `styles.css`, `app.js`, `popup.html`, `pill.html`) | **Catalyst** `client/` | Sem login nem "agente"; `api.js` troca `fetch` pela ponte pywebview; ganha a aba E-mail, os estados ao vivo e a pílula. Fonte Instrument Sans embutida localmente (hoje vem do Google Fonts → seria rede). |
| `bridge.py` | novo | API exposta ao JS: listar/buscar conversas, abrir, renomear, excluir (Lixeira), salvar e-mail/notas, iniciar/pausar/parar gravação, reprocessar, diagnóstico, status/eventos ao vivo. |
| `agent.py` | v0.3 | Máquina de estados explícita (§3). Loop de UI do pywebview na thread principal, bandeja em thread própria, instância única mantida. |
| `updater.py`, `models.py`, `setup_window` | v0.3 | `models.py` ganha os novos modelos e o perfil de hardware; a janela de 1ª execução vira página HTML (download + benchmark + permissões). |
| `selftest.py`, `cli.py` | v0.3 | Selftest passa a checar WebView2, `llama-server` (sobe, responde, encerra) e Vulkan. |
| `manageengine-callnotes/` | Catalyst | Fica no repositório **congelado** como referência (sem deploy), com um README avisando. Os assets de logo são copiados para `callnotes/ui/assets/`. |

## 3. Estados e fluxo da conversa

```
ociosa ─(call detectada)─▶ popup "Reunião iniciada" (some em 30 s; Ignorar/Iniciar)
   ▲                           │ Iniciar
   │                           ▼
   │        gravando ◀──retomar── pausada ◀──pausar/erro/suspensão─┐
   │          │  ├─ transcrição ao vivo a cada ~30 s                │
   │          │  ├─ silêncio > 3 min ▶ pílula: "Ainda está aí?"      │
   │          │  └─ app da call liberou o mic ▶ pílula: "A reunião acabou?" (Encerrar / Ainda não)
   │          └────────────── encerrar ─────────────────────────────┘
   │                           ▼
   │          processando (etapas nomeadas, tempo estimado)
   │                           ▼
   └─────────────── pronta (abre na aba E-mail)   │  erro (mensagem + "Tentar de novo" + abrir log)
```

- **Popup** (sempre visível, canto superior direito): nome da plataforma, lembrete de consentimento,
  [Iniciar transcrição] [Ignorar]. Some em 30 s. O controlador registra no log se ele foi realmente exibido.
- **Pílula** durante a gravação (aparece quando a janela principal não está visível): logo, onda de
  áudio dos dois canais, cronômetro, pausar/retomar, encerrar; arrastável e presa a um canto.
- **Gravar agora** manual na janela continua existindo.

## 4. Hardware deste PC e modelos recomendados

| Item | Medido |
|---|---|
| CPU | Intel Xeon E5-2666 v3 — 10 núcleos / 20 threads, 2,9 GHz, AVX2 + FMA (sem AVX-512) |
| RAM | 32 GB DDR4-2400 (4 × 8 GB, quad-channel ≈ 75 GB/s); ~19 GB livres em uso normal |
| GPU | AMD Radeon RX 6600M, 8 GB VRAM, driver 32.0.21045, Vulkan disponível (CUDA não) |
| Disco | C: 121 GB livres · D: 481 GB livres |
| Sistema | Windows 11 Pro · WebView2 158 · sem Python / Inno Setup / Git instalados |

### Transcrição (faster-whisper roda só na CPU com GPU AMD)

| Modelo | Tamanho | Qualidade PT-BR | Velocidade estimada nesta CPU (int8, 10 threads) |
|---|---|---|---|
| `small` | 0,5 GB | razoável | ~10–15× tempo real |
| **`large-v3-turbo`** (padrão aqui) | 1,6 GB | muito boa | ~3–5× tempo real |
| `medium` | 1,5 GB | boa | ~2–3× tempo real |
| `large-v3` | 3 GB | melhor | ~1× (inviável ao vivo) |

Ao vivo, cada bloco de 30 s tem dois canais, mas o VAD pula o silêncio (cada pessoa fala parte do tempo).
Com `large-v3-turbo` a estimativa é de 8–15 s de CPU por bloco, ou seja, acompanha a call com folga. Se o benchmark
da 1ª execução mostrar fator < 1,5× tempo real, o app cai para `small` automaticamente.

### LLM (llama-server com Vulkan)

| Modelo | Arquivo | Onde roda aqui | Geração estimada |
|---|---|---|---|
| Qwen3-4B-Instruct-2507 Q4_K_M | 2,5 GB | 100% na GPU | ~50–70 tok/s (prompt ~800+ tok/s) |
| **Qwen3-30B-A3B-Instruct-2507 Q4_K_M** (padrão aqui) | 18,6 GB | camadas na GPU (8 GB) + resto na RAM | ~15–25 tok/s (prompt ~150–300 tok/s) |
| Qwen3-4B só CPU (notebook sem GPU) | 2,5 GB | CPU | ~12–18 tok/s (prompt ~60–100 tok/s) |

### Estimativa para uma call de 1 hora

Premissas: ~9–10 mil palavras ≈ 15 mil tokens de transcrição; 6 trechos de 2.500 tokens, ~800 tokens
de saída cada; mais partes envolvidas, falantes e e-mail (~3 mil tokens de saída).

| Cenário | Transcrição após encerrar | Análise | **Espera total após encerrar** |
|---|---|---|---|
| Este PC, padrão (turbo ao vivo + 30B-A3B GPU/CPU) | ~15 s (último bloco) | ~6–9 min | **~7–10 min** |
| Este PC, rápido (turbo ao vivo + 4B na GPU) | ~15 s | ~2–3 min | **~3 min** |
| Notebook 16 GB sem GPU (small ao vivo + 4B CPU) | ~10 s | ~12–16 min | **~13–17 min** |
| v0.3 atual (tudo no fim, CPU) | ~8–12 min | ~12–16 min | ~20–28 min |

São estimativas a partir de números típicos desses modelos neste tipo de hardware. A Fase 3 inclui um
benchmark real (`CallNotes.exe bench`) e a tabela será atualizada com os tempos medidos.
**Atualização da Fase 3:** os números medidos estão na §11 e mudaram a decisão D4 (o padrão deste PC
passou a ser o Qwen3-4B na GPU).

Opcional (quando houver GPU): **análise incremental durante a call**, extraindo os tópicos de cada ~5 min
já transcritos. Ao encerrar sobraria só o último trecho + partes + e-mail (~2 min com o 30B). Fica
desligado por padrão e vem depois de medir o impacto no áudio e na CPU durante a call.

## 5. Interface

- **Barra lateral**: logo ManageEngine, botão "Gravar agora", busca (título, plataforma, participantes,
  texto da ata), conversas **agrupadas por data** (Hoje, Ontem, Esta semana, mês) e itens ao vivo
  ("● Gravando 12:31", "Processando 3/6").
- **Cabeçalho da conversa**: título editável, plataforma, data/duração, participantes, status/etapas,
  [Reprocessar] [Abrir pasta] [Excluir].
- **Abas**:
  1. **Tópicos de relevância** — visão geral; grupos: itens de ação (responsável/prazo), dores,
     insights, próximos passos, decisões, riscos/objeções, perguntas em aberto; depois os tópicos com
     pontos classificados e horário (clicar leva ao trecho na transcrição); rodapé com assuntos descartados.
  2. **Transcrição full** — ao vivo durante a call; por falante (você / nomes inferidos / "Participantes"),
     horário, busca dentro da transcrição, copiar.
  3. **Partes envolvidas** — cartões por pessoa: nome, empresa, papel, lado (ManageEngine/Parceiro/
     Cliente/Outro), interesses, compromissos, como foi identificada.
  4. **E-mail** — editor do follow-up (Para, Assunto, Corpo), salvamento automático, [Copiar e-mail],
     [Regenerar]. Nunca abre o Outlook nem envia.
  5. *(opcional, D7)* **Notas** — anotações livres durante a call.
- **Configurações** (página): usuário/assinatura, modelos e perfil de hardware, vocabulário,
  detecção, retenção de áudio, atualizações, diagnóstico (detecção + teste de dispositivos de áudio).
- Cores: grafite #231F20 (fundo da barra lateral), amarelo #FFCD22 (destaque/ação principal), azul
  #0078B6 (links, gravação ativa), verde #009A50 (pronta), vermelho #CA2031 (encerrar/erro).

## 6. Logs locais por conversa

```
%LOCALAPPDATA%\ManageEngine CallNotes\logs\
  _app\2026-11-29.log                       # app geral (rotação diária, 14 dias)
  <AAAA-MM-DD_HHMM>_<slug>\                 # uma pasta por conversa (mesmo nome da pasta da ata)
     events.jsonl                           # 1 linha JSON por evento
     summary.json                           # resumo final: versões, tempos, contagens, erro
```

Cada evento: `ts`, `t` (s desde o início), `nivel`, `etapa`, `mensagem`, `detalhes`, e em erro
`exception.type/message/traceback`. Conteúdo registrado:

- **Ambiente**: versão do app, Windows, CPU/RAM/GPU, perfil de hardware, modelos e caminhos,
  backend do LLM (Vulkan/CPU), config efetiva (sem dados pessoais).
- **Detecção**: sinais (mic/saída/UDP) no momento do disparo, processo e plataforma, popup
  exibido/clicado/expirado.
- **Áudio**: dispositivos usados (nome, taxa, canais), nível médio por canal a cada minuto,
  lacunas preenchidas, pausas e suspensões.
- **Transcrição**: por bloco: duração, segmentos, descartes por filtro (alucinação, eco, repetição) e
  tempo de processamento (fator de tempo real).
- **Análise**: por chamada ao LLM: etapa, tokens de entrada/saída, tempo, novas tentativas, divisão de
  trechos, JSON inválido. Os prompts completos ficam desligados por padrão (`logs.debug_prompts`).
- **Saída**: arquivos gravados, tempos totais.

O texto da conversa **não** vai para o log por padrão, só contagens (o log pode ser enviado para
suporte). Botão "Abrir log desta conversa" na tela de erro e no menu da conversa.

## 7. Testes (pytest) — Fase 3

- `test_detector.py`: combinação dos sinais (tabela de casos), fim de call, títulos de navegador.
- `test_live.py`: corte de blocos no silêncio, sobreposição/deduplicação, eco, filtros de alucinação.
- `test_analysis.py`: porta os testes do Catalyst (`test_worker_analysis.py`) com `FakeLLM`; divisão
  resiliente de trechos; descarte de conversa paralela; partes e falantes; e-mail.
- `test_llm_server.py`: cliente contra um servidor HTTP falso (timeout, reinício, JSON inválido).
- `test_library_output.py`: formato novo + leitura de atas da v0.3; migração de config.
- `test_bridge.py`: API exposta ao JS (sem abrir janela).
- `test_convlog.py`: estrutura dos logs e captura de traceback.
- Mantidos: `test_core.py`, `test_library_updater.py`, `test_local_ai.py` (ajustados).
- E2E: `tests/e2e/simular_call.py` toca a `sample_call` por TTS/arquivo no alto-falante enquanto o
  app grava, e valida detecção → popup → gravação → transcrição → abas → e-mail.

## 8. Empacotamento — Fase 4

- PyInstaller onedir + `llama-server` (Vulkan e CPU) em `bin\` + WebView2 (já do sistema; o
  instalador avisa se faltar).
- Inno Setup por usuário, sem admin, mesmo `AppId`; `/DWithModels` para o instalador offline
  (atenção: com o 30B o offline passa de 20 GB, então o offline embute só o perfil "16 GB").
- `selftest` no build; `.github/workflows/build-windows.yml` atualizado.

## 9. Pré-requisitos e riscos

1. **Ambiente de desenvolvimento neste PC** (precisa da sua aprovação na Fase 3): Python 3.12, Inno Setup 6
   e Git via `winget` (escopo de usuário). Baixar os binários do llama.cpp (GitHub ggml-org) e os
   modelos (Hugging Face): ~1,6 GB do Whisper + ~18,6 GB do 30B (+2,5 GB do 4B).
2. **Repositório privado × atualização automática**: o `updater.py` consulta as Releases sem token,
   e o próprio CLAUDE.md diz que o repositório precisa ser público. Hoje ele é privado (a API devolve
   404 sem login). Opções: tornar o repositório público, ou publicar só os instaladores num
   repositório público separado (ex.: `gusbalan/callnotes-releases`) e apontar `updates.repo` para ele.
3. **Sem controle de versão local**: o código veio como ZIP (não há `.git`). Para fazer push na Fase 4
   vou precisar clonar com Git + `gh auth login` (login feito por você).
4. **UDP como sinal de call**: sem módulo nativo, o `psutil` vê só o lado local dos sockets UDP; o sinal
   fica como reforço e nunca como requisito.
5. **pywebview + PyInstaller**: combinação conhecida, mas o selftest precisa abrir uma janela oculta
   para validar o WebView2 no build.
6. **SmartScreen**: instalador continua sem assinatura (já é assim na v0.3).

## 10. Ordem de implementação proposta (Fase 3)

1. Ambiente (Python, deps, llama-server, modelos) + `bench` para medir este PC.
2. `config` (migração), `convlog`, `llm_server`, `analysis` portado + testes.
3. `recorder` com blocos + `live_transcriber` + testes.
4. `detector` com sinais combinados + testes.
5. UI pywebview (janela, popup, pílula) + `bridge` + `agent` com a máquina de estados.
6. Teste ponta a ponta com call simulada e com uma call real sua; ajuste de prompts.

## 11. Resultados medidos na Fase 3 (29/11/2026, neste PC)

Comandos: `python -m callnotes bench` (transcrição e análise isoladas), `llama-bench` oficial e
`tests\e2e\run_e2e.py` (call simulada completa). Relatórios em `bench\` (fora do Git).

### Transcrição (6 min de call sintética, um canal, CPU)

| Modelo | Tempo | Fator de tempo real | Observação |
|---|---|---|---|
| `large-v3-turbo` | 121 s (+13 s para carregar) | 3,1× | frases inteiras, fronteiras corretas |
| `small` | 62 s (+2 s) | 6,0× | corta frases no meio com frequência |

Ao vivo (e2e): 13 blocos de ~30 s, fator médio 2,4× — a transcrição acompanha a call usando ~40% da CPU.

### Análise (transcrição de exemplo, ~2.400 tokens)

| Modelo / arranjo | Tempo total | Leitura | Geração | Qualidade |
|---|---|---|---|---|
| **Qwen3-4B, 100% na GPU (Vulkan)** | **89–123 s** | ~260 tok/s | 45–55 tok/s | boa; e-mail correto em 1ª pessoa |
| Qwen3-30B-A3B, especialistas na RAM (`--cpu-moe`) | 339 s | 55–110 tok/s | 14–15 tok/s | equivalente; errou o e-mail (3ª pessoa) |
| Qwen3-30B-A3B, parte dos especialistas na GPU | — | 21–23 tok/s | 15–19 tok/s | descartado: a leitura despenca |

**Decisão D4 revista:** com GPU de ≥ 6 GB o padrão é Whisper `large-v3-turbo` + Qwen3-4B na GPU. O 30B-A3B
fica para PCs sem GPU com ≥ 28 GB de RAM (perfil "workstation"), onde a velocidade dele é parecida com a
do 4B na CPU e o texto é melhor.

Achado de configuração: no `llama-bench` a *flash attention* parecia piorar a leitura nesta GPU, mas no
`llama-server` real ela é mais rápida (263 × 175 tok/s de leitura, 55 × 39 tok/s de geração); o padrão ficou `auto`.

### Estimativa revista para uma call de 1 hora (este PC)

6 trechos × ~40 s + partes (~30 s) + falantes (~10 s por lote) + e-mail (~10 s) ≈ **4–5 min** de espera após
encerrar (a transcrição já terminou ao vivo). Com o 30B seriam ~15 min.

### Teste ponta a ponta (call simulada: `Zoom.exe` falso com microfone aberto, áudio tocando e UDP)

| Etapa | Resultado |
|---|---|
| Detecção → popup | 4,3 s após a call começar (3 sinais ativos) |
| Popup → gravação | "Iniciar transcrição" → gravação + transcrição ao vivo |
| Fim da call | app soltou o microfone → pílula "A reunião acabou?" → "Encerrar" |
| Espera até a ata | **106 s** (call de 6,4 min) |
| Abas | Tópicos de relevância (4 tópicos, 4 itens de ação), Transcrição full (42 trechos), Partes envolvidas (3), E-mail |
| Conversa paralela | futebol, clima, férias, fondue e evento descartados |
| Log da conversa | `logs\<conversa>\events.jsonl` + `summary.json` com todas as etapas e tempos |

Problemas encontrados e corrigidos: popup "Reunião iniciada" exibido duas vezes (corrida entre o detector e
o clique — corrigida e coberta por `tests/test_agent.py`); "CyberArk" transcrito errado (concorrentes
adicionados ao vocabulário); falantes chutados pelo modelo pequeno (agora só com auto-identificação na fala);
datas com mês inventado (regra reforçada nos prompts).

Limitações conhecidas: na call simulada as duas vozes saem pelo alto-falante, então tudo cai no canal
"Participantes" — numa call real a sua voz vem do microfone e fica separada. A detecção ainda precisa ser
validada numa call real de Teams/Zoom/Meet/Zoho.
