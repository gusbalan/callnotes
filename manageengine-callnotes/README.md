> **CONGELADA.** Esta é a v0.1 no Zoho Catalyst, mantida só como referência. Ela parou por causa das cotas do
> Catalyst e do limite de 60 s do LLM na nuvem. A interface e a análise foram levadas para o app local
> (v0.4, pasta `callnotes/` na raiz). O workflow `me-callnotes.yml` não deve mais ser disparado.

# ManageEngine CallNotes — v0.1

App web no Zoho Catalyst que transcreve e organiza calls de qualquer ferramenta
(Microsoft Teams, Zoom, Google Meet, Zoho Meeting, Webex...). Cada call vira uma
conversa na lista à esquerda, com três abas:

- **Tópicos de relevância** — visão geral, itens de ação, dores mencionadas,
  insights, próximos passos, decisões, riscos/objeções, perguntas em aberto e os
  assuntos da conversa, com cada ponto classificado. Conversa paralela (futebol,
  clima, vida pessoal, áudio) é descartada pela IA.
- **Transcrição full** — toda a fala, com horário e quem falou (você pelo
  microfone; os demais identificados pela IA quando dá para inferir).
- **Partes envolvidas** — participantes identificados automaticamente, com
  empresa, papel, lado (ManageEngine, Parceiro, Cliente), interesses e compromissos.

## Arquitetura

```
 Agente Windows (só captura)          Navegador (alternativa sem instalar)
   mic + áudio do PC, blocos 30 s       compartilhar tela/aba + mic, blocos 30 s
            │  X-CallNotes-Agent-Key               │  sessão do Catalyst
            └──────────────┬───────────────────────┘
                           ▼
        Função callnotes_api (Node.js, Advanced I/O) ── Datastore: Conversations, AgentKeys
                           │  grava áudio no Stratus  ── Stratus: callnotes-data
                           │  aciona o worker          ── Stratus: logs-callnotes (usuário/conversa)
                           ▼
        AppSail callnotes-worker (Python)
           Whisper (whisper.cpp) → transcrição ao vivo, bloco a bloco
           LLM do QuickML (LLM Serving) → tópicos, relevância, partes, falantes
```

Todo o processamento de IA acontece no Catalyst; o computador do usuário só grava e envia.

## Onde fica cada coisa no Catalyst (projeto Project-Rainfall, Development)

| Recurso | Nome | Conteúdo |
|---|---|---|
| Web Client Hosting | `app` | Interface (`/app/index.html`) |
| Function (Advanced I/O) | `callnotes_api` | API `/server/callnotes_api/...` |
| AppSail | `callnotes-worker` | Transcrição e análise |
| Datastore | `Conversations`, `AgentKeys` | Metadados e chaves do agente (só o hash) |
| Stratus | `callnotes-data` | `<usuário>/<conversa>/audio`, `segments`, `analysis.json` |
| Stratus | `logs-callnotes` | `<e-mail>/<conversa ou _app>/<data>/<hora>_<componente>_<evento>_<id>.json` |
| QuickML | endpoint de LLM Serving | Modelo de texto usado na análise |
| Authentication | Hosted | Login dos usuários do projeto |

## Deploy

Workflow `.github/workflows/me-callnotes.yml` (Actions > ManageEngine CallNotes > Run workflow).
Segredos do repositório: `CATALYST_TOKEN` e `QUICKML_LLM_KEY` (a URL do endpoint já está no `app-config.json` do worker).
O relatório de cada execução vai para o branch `me-ci-report`.

## Testes

```
cd functions/callnotes_api && npm install && cd ../..
node --test tests/api.test.js
pip install pytest numpy requests flask zcatalyst-sdk==1.5.0 psutil
python -m pytest -q tests
```
