# Estudo do Notion AI Meeting Notes — Fase 1 do CallNotes v0.4

> Data: 29/11/2026 · Versão analisada: Notion Desktop 7.44.1 (build de 19/11/2026), Windows 11 Pro.
> Escopo: entender a interface e o funcionamento para orientar o CallNotes. Nenhum código, texto,
> ícone, CSS ou asset do Notion foi copiado para o projeto; abaixo estão apenas conclusões com
> palavras próprias. Os arquivos extraídos ficaram em `C:\Temp\notion-re\` (fora do repositório).

## 1. Como a análise foi feita

| Fonte | O que contém | Observação |
|---|---|---|
| `%LOCALAPPDATA%\Programs\Notion\resources\app.asar` | Processo principal do Electron (`.webpack\main\index.js`, ~5,4 MB) e janelas auxiliares (`renderer\meeting_notification_pill`, `renderer\speaker_and_microphone_status`) | Extraído para `C:\Temp\notion-re\app\`. O Node não está instalado neste PC, então `npx @electron/asar` não rodou; usei um extrator próprio em PowerShell (o formato asar é um cabeçalho JSON + blob concatenado). 114 arquivos. |
| `resources\app.asar.unpacked` | Módulos nativos: `win_utils.node` (inspeção de sockets/áudio), `better_sqlite3.node`, `winregistry.node` | Não descompilados; só observei como o JS os chama. |
| `resources\notion-meeting-notes-host.exe` | Host de *native messaging* da extensão de navegador de Meeting Notes | Ponte entre a extensão do Chrome/Edge e o app desktop (token em arquivo `.bridge-token`). |
| `%APPDATA%\Notion\Partitions\notion\Service Worker\CacheStorage` | Pedaços em cache do web app (a tela da nota de reunião em si) | 743 arquivos copiados para `C:\Temp\notion-re\cache\` para consulta. |

Conclusão estrutural importante: **o app desktop é uma casca Electron**. A tela da nota de reunião
(bloco de transcrição, abas, resumo) é o próprio web app de `app.notion.com`, carregado e mantido
em cache pelo service worker. O desktop acrescenta o que o navegador não consegue: detectar a call,
capturar o áudio do sistema, impedir que a tela durma, mostrar janelas flutuantes sempre visíveis e
diagnosticar dispositivos de áudio.

## 2. Detecção de reunião no Windows

O Notion combina **três sinais independentes** e só considera "call provável" quando eles concordam.
Cada sinal tem validade curta (≈3 s) e é recalculado periodicamente.

1. **Processo usando microfone/saída de áudio** — o módulo nativo lista quais processos têm sessão
   de áudio ativa de captura (mic) e de reprodução. Há uma tabela de "famílias" de apps de reunião
   com os nomes de executável: Zoom (`Zoom.exe`), Teams (`ms-teams.exe`, `teams.exe`,
   `ms-teams_modulehost.exe`), Slack, Webex, e navegadores (Chrome, Edge, Firefox, Brave, Arc etc.,
   para Meet/Teams web). Complementa com o registro de privacidade do Windows
   (`HKCU\...\CapabilityAccessManager\ConsentStore\microphone`) para diagnóstico de permissão.
2. **Sockets UDP de mídia** — o módulo nativo enumera conexões do usuário e marca como candidatas as
   portas típicas de mídia em tempo real: Meet (19302–19309), Zoom (8801–8810), STUN/TURN
   (3478–3481). Loopback, DNS, descoberta e tráfego web comum são descartados explicitamente.
3. **Nível de áudio** — durante a gravação, mede o nível em dBFS; acima de ≈ −50 dBFS é "ativo",
   piso em −120 dBFS, validade de 5 s. Também observa se áudio está de fato sendo enviado (inatividade
   > 5 s = "inativo").

Os sinais são combinados em estratégias testadas por experimento A/B (só mic; mic + socket;
mic + nível; mic + nível + socket). A lógica é conservadora: **qualquer sinal "inativo" derruba o
resultado**, e só é "ativo" se todos os disponíveis concordarem; sinal indisponível vira
"desconhecido" em vez de falso. O resultado final é classificado como *possível call*, *só áudio*,
*só sockets* ou *sem evidência*.

Extras observados:
- **Zoom**: usa a árvore de acessibilidade (UI Automation) da janela do Zoom para saber se a pessoa
  já entrou na reunião (estado "aguardando entrar"), quem está falando (marcador explícito, rótulo
  localizado, ordem dos *tiles*) e o roster de participantes. Com isso atribui nomes aos falantes.
- **Agenda**: integra com o calendário (Notion Calendar/Google/Outlook) para saber da reunião antes
  dela começar e para saber o horário previsto de término.
- **Extensão de navegador**: para Meet no navegador, a extensão informa atividade do falante e estado
  do mute do microfone ao app desktop via native messaging.
- Há override local por variável de ambiente para forçar/desligar a detecção (útil para teste).

## 3. Captura de áudio (mic + sistema)

- **Microfone**: o web app pede o mic com a API padrão do navegador (`getUserMedia`). O Windows exige
  a permissão de privacidade de microfone; quando negada, o app abre `ms-settings:privacy-microphone`.
- **Áudio do sistema (os outros participantes)**: o web app pede uma captura de tela/áudio
  (`getDisplayMedia`); o processo principal intercepta o pedido, só aceita se a origem for do próprio
  Notion, e responde com a primeira tela + **áudio "loopback"** — no Windows isso é o loopback WASAPI
  de toda a saída de som do PC. Por isso funciona mesmo com fone de ouvido.
- Os dois fluxos são misturados/enviados como áudio (configuração de 24 kHz para análise de nível).
- **Diagnóstico de áudio** (janela própria): testa cada dispositivo de captura e de loopback,
  identifica "capturou só silêncio", "dispositivo em uso por outro app", "dispositivo inválido",
  "mic padrão quebrado mas outro funciona", e grava um pacote de diagnóstico na pasta de logs.
- Durante a gravação liga um **bloqueio de suspensão de tela** (`prevent-display-sleep`) e monitora
  eventos de energia (suspender/retomar) para registrar pausas que o usuário não iniciou.
- Existe opção de **gravações de áudio locais** (cópia do áudio guardada no PC, que a pessoa pode
  baixar ou apagar nas configurações do bloco).
- Fluxo de configuração inicial em passos: atualizar o app → permitir microfone → permitir áudio do
  sistema → reiniciar o app.

## 4. Estados da Meeting Note e transições

```
           (agenda ou detecção)
 [Sem call] ──────────────▶ [Aviso de reunião] ──(ignorar / expira)──▶ [Sem call]
                                   │ clicar "começar"
                                   ▼
 [Aguardando] ──consentimento──▶ [Gravando + transcrição ao vivo] ◀──retomar── [Pausado]
   (nota aberta,                 │   │                     └──pausar / erro / suspensão──▶
    botão iniciar)               │   └─ silêncio prolongado ▶ pergunta "ainda está aí?"
                                 │   └─ app de call fechou antes do fim previsto ▶ "a reunião acabou?"
                                 ▼ parar
                        [Processando]  → finalizando transcrição → lendo transcrição →
                                         encontrando ações → conferindo detalhes → finalizando
                                 ▼
                           [Pronta]  (resumo + notas + transcrição; pode regenerar resumo)
                                 └─ falha ▶ [Erro] com mensagem específica (transcrever x resumir)
```

Detalhes relevantes:
- **Aguardando**: a nota já existe (título/horário vindos da agenda); botão principal "iniciar
  transcrição", com variantes "entrar na reunião" (abre o link da call) e "abrir no app desktop".
  Antes de começar há um lembrete de pedir consentimento aos participantes, e o app pode postar uma
  mensagem de aviso no chat da reunião (Zoom).
- **Gravando**: controles compactos (pausar, parar) no topo da nota; a transcrição aparece ao vivo.
  Se a pessoa sai da nota, aparece a *pílula flutuante* (ver §6).
- **Pausado**: após 5 min pausado, lembrete para retomar. Pausa não iniciada pelo usuário (erro,
  suspensão do PC) recebe aviso próprio.
- **Assumido por outro**: se outra pessoa começa a transcrever a mesma nota, a gravação local encerra.
- **Processando**: o progresso é mostrado como **etapas nomeadas** em vez de um spinner genérico.
- **Pronta**: avaliação do resumo (gostei/não gostei), copiar, regenerar com confirmação, trocar as
  "instruções de resumo" (modelos/templates) e excluir transcrição.

## 5. Organização da nota

- Um **bloco de reunião** dentro da página, com **três abas: Resumo, Notas e Transcrição**.
  - *Resumo*: gerado por IA ao parar — pontos-chave e **itens de ação** (to-dos atribuíveis).
  - *Notas*: anotações livres da pessoa durante a call; a IA usa essas anotações para dar ênfase no
    resumo.
  - *Transcrição*: blocos por falante com horário; dá para tocar o áudio a partir de um trecho, recolher/expandir
    e apagar (inclusive por política automática de retenção).
- Cabeçalho com dados da agenda (título, data, participantes) e configurações de compartilhamento
  (só eu / participantes internos / todos os participantes).
- **Instruções personalizáveis**: páginas que funcionam como modelo do resumo, do e-mail de resumo e
  do recap para Slack.
- **Dicas de transcrição** (vocabulário: nomes próprios, termos técnicos) para melhorar o
  reconhecimento.
- **Home de reuniões**: próximas reuniões (em X min, duração), reuniões passadas, e um painel de
  itens de ação pendentes vindos de todas as notas; reuniões recorrentes podem ir para um banco de
  dados próprio.
- Sugestões de próxima ação após a nota pronta (ex.: "detalhar mais o resumo", "atribuir ações").

## 6. Notificações e popups

| Janela | Quando aparece | Comportamento |
|---|---|---|
| **Aviso de reunião próxima** (`upcoming_meeting`) | Pouco antes do início de um evento da agenda | Janela própria sempre visível; some sozinha após ~2 min. Ações: começar notas / dispensar. |
| **Aviso de reunião detectada** (`detected_meeting`) | Quando a detecção (§2) indica call sem evento na agenda | Some após ~30 s se ignorado. |
| **Pílula flutuante** | Durante a gravação, quando o bloco de transcrição não está visível na tela | Pequena, arrastável e ancorada em um canto (horizontal ou vertical), com logo + **forma de onda animada** do áudio + pausar/retomar + parar. Clicar nela traz a nota de volta. Fica transparente a cliques fora da área útil. |
| **Avisos expandidos da pílula** | Pausa > 5 min; pausa não iniciada; erro; silêncio prolongado; app de call fechou antes do fim da agenda; outra pessoa assumiu | Cada um com título curto, subtítulo e no máximo duas ações (ex.: "terminei" / "ainda não"; "parar" / "estou aqui"; "retomar"). |
| **Toast** de gravação interrompida | Falha no gravador | Mensagem de erro com saída clara. |
| **Toast** "é para esta reunião?" | Ao criar página com palavra-chave de reunião | Oferece transformar em nota de reunião. |

O controlador mede se cada aviso realmente renderizou (com timeout) e registra o resultado — útil
para depurar avisos que "não aparecem".

## 7. O que roda local e o que vai para o servidor

| Local (no PC) | Servidor (nuvem do Notion) |
|---|---|
| Detecção de call (processos, sockets, nível de áudio, UI do Zoom) | Transcrição (fala → texto), incluindo modelo de transcrição em teste "sombra" |
| Captura de mic + loopback do sistema | Geração do resumo e dos itens de ação (LLM), em streaming |
| Pílula, avisos, janela de diagnóstico | Armazenamento da nota, transcrição e áudio enviado |
| Bloqueio de suspensão, eventos de energia | Agenda, compartilhamento, políticas de retenção |
| Gravação local opcional do áudio | Flags de experimento (Statsig) e configurações remotas |
| Logs de arquivo e diagnóstico | Telemetria (Splunk/Sentry) e avaliação de qualidade do resumo |

Ou seja, **toda a inteligência é na nuvem**; o local se limita a capturar e orquestrar. O CallNotes
inverte isso: tudo local, inclusive transcrição e LLM.

## 8. Padrões de UX recomendados para o CallNotes v0.4

| # | Padrão | Motivo |
|---|---|---|
| 1 | **Detecção por múltiplos sinais** (processo com mic ativo + saída de áudio do mesmo app + UDP de mídia), com validade curta e regra "qualquer inativo derruba" | Evita o popup falso quando o Teams está só aberto, ou quando o navegador toca um vídeo. No Windows dá para fazer em Python com `pycaw` (sessões de áudio) e `psutil.net_connections(kind="udp")`. |
| 2 | **Dois tipos de popup**: "reunião detectada" (expira em ~30 s) e, opcionalmente, "reunião da agenda" (expira em ~2 min) | Popup que some sozinho não incomoda; o tempo maior para a agenda dá margem para a pessoa entrar na call. |
| 3 | **Captura mic + loopback WASAPI separados** e mixados (ou mantidos em dois canais) | O loopback pega o cliente mesmo com fone; manter os canais separados permite saber "Gustavo" vs "outros" sem diarização pesada. |
| 4 | **Assistente de permissões em passos** (mic → áudio do sistema → teste) com botão que abre `ms-settings:privacy-microphone` | Reduz o suporte: o erro mais comum é permissão negada ou dispositivo errado. |
| 5 | **Teste de dispositivos** que detecta "só silêncio", "dispositivo em uso" e "mic padrão quebrado, outro funciona" | Problemas de áudio são a principal causa de ata vazia; detectar cedo evita perder a call. |
| 6 | **Pílula flutuante** durante a gravação: forma de onda, tempo decorrido, pausar/parar; aparece só quando a janela principal não está visível | Dá certeza visual de que está gravando sem tomar espaço; a onda prova que o áudio está chegando. |
| 7 | **Alertas de exceção na pílula**: silêncio prolongado ("ainda está aí?"), app de call fechou ("a reunião acabou? gerar ata?"), pausa longa, erro | Evita gravar 40 min de silêncio e evita esquecer de parar; a pergunta de "acabou?" vira o gatilho natural da análise. |
| 8 | **Estados explícitos** na tela: aguardando → gravando (ao vivo) → pausado → processando → pronta / erro, cada um com uma ação principal | A pessoa sempre sabe o que o app está fazendo e o que fazer em seguida. |
| 9 | **Progresso do processamento em etapas nomeadas** (finalizando transcrição → lendo → tópicos → partes envolvidas → e-mail) com tempo estimado | Processamento local num notebook leva minutos; etapas visíveis tornam a espera aceitável e ajudam a localizar onde falhou. |
| 10 | **Transcrição ao vivo em blocos** (30 s) durante a call | Feedback imediato de que está funcionando e adianta o trabalho: ao parar, só falta o último bloco + a análise. |
| 11 | **Aba de anotações livres** durante a call, usadas como ênfase pela análise | O pré-vendas anota o que é importante (preço, prazo, concorrente); o LLM local deve priorizar isso. |
| 12 | **Abas fixas da nota**: Tópicos de relevância, Transcrição full, Partes envolvidas, E-mail (+ Notas) | Mantém a estrutura da versão Catalyst, alinhada ao padrão Resumo/Notas/Transcrição que se mostrou claro. |
| 13 | **Transcrição por falante com horário** e clique para ouvir o trecho | Permite conferir uma frase duvidosa sem reescutar a call inteira. |
| 14 | **Modelos de ata/e-mail editáveis** (instruções de resumo) e **vocabulário personalizado** (nomes de produtos ManageEngine, clientes) | Melhora muito o Whisper (`initial_prompt`/hotwords) e permite ajustar o tom do e-mail sem mexer em código. |
| 15 | **Regenerar análise** com confirmação, e avaliação rápida (útil/não útil) gravada localmente | Modelos pequenos erram; regenerar é barato localmente e a avaliação ajuda a calibrar prompts. |
| 16 | **Lembrete de consentimento** ao iniciar a gravação | Boa prática legal (LGPD) ao gravar clientes; texto curto, sem bloquear. |
| 17 | **Bloquear suspensão** enquanto grava e registrar suspensão/retomada no log | Notebook que dorme no meio da call corta a gravação sem aviso. |
| 18 | **Home com próximas/últimas conversas e ações pendentes** agregadas | O pré-vendas precisa ver os follow-ups em aberto de todas as calls, não só da última. |
| 19 | **Logs por conversa + pacote de diagnóstico** e registro de se cada popup realmente apareceu | Facilita rastrear "o popup não abriu" ou "a ata saiu vazia" sem acesso remoto. |
| 20 | **Retenção configurável** (apagar áudio após N dias, manter texto) | Áudio ocupa disco e é dado sensível de cliente; apagar automaticamente reduz risco. |

### Padrões que **não** recomendo trazer

- Leitura da interface do Zoom por acessibilidade para nomes de falantes: frágil (quebra a cada versão
  do Zoom) e o uso da ManageEngine é majoritariamente Teams/Zoho Meeting. Preferir mic vs. loopback
  + o LLM inferindo nomes pelo contexto (como na versão Catalyst).
- Mensagem automática no chat da reunião: exige integração com cada app e foge da regra de não
  enviar nada em nome do usuário.
- Extensão de navegador: aumenta a superfície de instalação; os sinais de processo + UDP já cobrem
  Teams/Meet/Zoom no navegador.
