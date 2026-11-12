// Gera "ManageEngine CallNotes v0.1 - Passo a passo e localização no Catalyst.docx"
// Uso: node build_doc.js <saida.docx> [resultado-e2e.json]
const fs = require('fs');
const path = require('path');
const {
  Document, Packer, Paragraph, TextRun, ImageRun, Table, TableRow, TableCell, WidthType,
  ShadingType, BorderStyle, AlignmentType, HeadingLevel, LevelFormat, Footer, Header,
  PageNumber, TableOfContents, PageBreak,
} = require('docx');

const OUT = process.argv[2] || 'CallNotes.docx';
const E2E = process.argv[3] && fs.existsSync(process.argv[3]) ? JSON.parse(fs.readFileSync(process.argv[3], 'utf8')) : null;

const GRAPHITE = '231F20', YELLOW = 'FFCD22', BLUE = '0078B6', GREEN = '009A50', RED = 'CA2031', CARD = 'F3F4F6';
const FONT = 'Arial';
const PAGE_W = 11906, MARGIN = 1134, CONTENT = PAGE_W - 2 * MARGIN; // A4, margens 2 cm

const LOGO = fs.readFileSync(path.join(__dirname, '..', 'client', 'assets', 'me-logo-dark.png'));
const DOMAIN = 'https://project-rainfall-60095414362.development.catalystserverless.in';

// ---------------------------------------------------------------- helpers
const t = (text, o = {}) => new TextRun({ text, font: FONT, ...o });
const code = (text) => new TextRun({ text, font: 'Consolas', size: 19, color: GRAPHITE });

function rich(parts) {
  // parts: string | ['code', txt] | ['b', txt]
  return parts.map((p) => {
    if (typeof p === 'string') return t(p);
    if (p[0] === 'code') return code(p[1]);
    if (p[0] === 'b') return t(p[1], { bold: true });
    return t(String(p[1]));
  });
}
const P = (...parts) => new Paragraph({ children: rich(parts), spacing: { after: 120, line: 300 } });
const H1 = (text) => new Paragraph({ heading: HeadingLevel.HEADING_1, children: [t(text)] });
const H2 = (text) => new Paragraph({ heading: HeadingLevel.HEADING_2, children: [t(text)] });
const bullet = (...parts) => new Paragraph({ numbering: { reference: 'bullets', level: 0 }, children: rich(parts), spacing: { after: 60, line: 290 } });
let stepRef = 0;
const steps = () => `steps${stepRef++}`;
const step = (ref, ...parts) => new Paragraph({ numbering: { reference: ref, level: 0 }, children: rich(parts), spacing: { after: 80, line: 290 } });
const mono = (lines) => lines.map((l) => new Paragraph({
  children: [code(l)], shading: { type: ShadingType.CLEAR, fill: CARD, color: 'auto' },
  spacing: { after: 0, line: 260 }, indent: { left: 200 },
}));

const border = { style: BorderStyle.SINGLE, size: 4, color: 'D1D5DB' };
const borders = { top: border, bottom: border, left: border, right: border };

function table(widths, header, rows) {
  const total = widths.reduce((a, b) => a + b, 0);
  const cell = (content, w, isHead) => new TableCell({
    width: { size: w, type: WidthType.DXA }, borders,
    shading: isHead ? { type: ShadingType.CLEAR, fill: GRAPHITE, color: 'auto' } : undefined,
    margins: { top: 70, bottom: 70, left: 110, right: 110 },
    children: (Array.isArray(content) ? content : [content]).map((c) => new Paragraph({
      children: isHead ? [t(c, { bold: true, color: 'FFFFFF', size: 19 })]
        : (Array.isArray(c) ? rich(c) : rich([c])).map((r) => r),
      spacing: { after: 30 },
    })),
  });
  return new Table({
    width: { size: total, type: WidthType.DXA }, columnWidths: widths,
    rows: [
      new TableRow({ tableHeader: true, children: header.map((h, i) => cell(h, widths[i], true)) }),
      ...rows.map((r) => new TableRow({ children: r.map((c, i) => cell(c, widths[i], false)) })),
    ],
  });
}
const gap = () => new Paragraph({ children: [], spacing: { after: 120 } });

function callout(color, title, parts) {
  return new Paragraph({
    children: [t(title + ' ', { bold: true, color }), ...rich(parts)],
    border: { left: { style: BorderStyle.SINGLE, size: 24, color, space: 8 } },
    shading: { type: ShadingType.CLEAR, fill: CARD, color: 'auto' },
    spacing: { before: 120, after: 160, line: 290 }, indent: { left: 160 },
  });
}

// ---------------------------------------------------------------- conteúdo
const children = [];

// Capa
children.push(
  new Paragraph({ children: [new ImageRun({ type: 'png', data: LOGO, transformation: { width: 260, height: 46 } })], spacing: { before: 1800, after: 600 } }),
  new Paragraph({ children: [t('ManageEngine CallNotes', { bold: true, size: 56, color: GRAPHITE })], spacing: { after: 120 } }),
  new Paragraph({ children: [t('Versão 0.1 — passo a passo da construção e onde fica cada arquivo no Zoho Catalyst', { size: 28, color: '4B5563' })], spacing: { after: 480 } }),
  new Paragraph({ border: { bottom: { style: BorderStyle.SINGLE, size: 18, color: YELLOW, space: 1 } }, children: [], spacing: { after: 360 } }),
  new Paragraph({ children: [t('Responsável: ', { bold: true }), t('Gustavo Balan')], spacing: { after: 80 } }),
  new Paragraph({ children: [t('Projeto Catalyst: ', { bold: true }), t('Project-Rainfall (ambiente Development, data center IN)')], spacing: { after: 80 } }),
  new Paragraph({ children: [t('Data: ', { bold: true }), t('12 de novembro de 2026')], spacing: { after: 80 } }),
  new Paragraph({ children: [new PageBreak()] }),
);

// Sumário
children.push(
);

// 1. Visão geral
children.push(
  H1('1. O que é o ManageEngine CallNotes'),
  P('O ManageEngine CallNotes é um app web publicado no Zoho Catalyst que transcreve e organiza calls de qualquer ferramenta de reunião — Microsoft Teams, Zoom, Google Meet, Zoho Meeting, Webex e outras. Cada call vira uma conversa na barra lateral esquerda, e cada conversa tem três abas:'),
  bullet(['b', 'Tópicos de relevância'], ' — visão geral, itens de ação, dores mencionadas, insights, próximos passos, decisões, riscos e objeções, perguntas em aberto e os assuntos da conversa. Conversa paralela (futebol, clima, vida pessoal, problemas de áudio) é descartada pela IA.'),
  bullet(['b', 'Transcrição full'], ' — toda a fala, com horário e quem falou. A sua voz vem do microfone; os demais participantes são identificados pela IA quando o contexto permite.'),
  bullet(['b', 'Partes envolvidas'], ' — participantes identificados automaticamente, com empresa, papel, lado (ManageEngine, Parceiro, Cliente ou Outro), interesses e compromissos assumidos.'),
  P('Todo o processamento de IA (transcrição e análise) acontece dentro do Catalyst. O computador do usuário só grava o áudio e envia em blocos de 30 segundos.'),
  H2('Requisitos atendidos na versão 0.1'),
  table([3300, 6338], ['Requisito', 'Como foi atendido'], [
    ['Identidade visual ManageEngine', 'Paleta oficial (grafite #231F20, amarelo #FFCD22, azul #0078B6, verde #009A50, vermelho #CA2031) e logos oficiais extraídos da skill de apresentações ME.'],
    ['Interface intuitiva, transcrição estilo Notion', 'Barra lateral com conversas agrupadas por data e busca; abas; transcrição por falante com horário; análise em blocos categorizados.'],
    ['Cada call como uma conversa', 'Uma linha na tabela Conversations e uma pasta no Stratus por conversa.'],
    ['Compatível com todas as ferramentas', 'Captura do áudio do sistema (WASAPI loopback) + microfone, independente do app de reunião. Alternativa sem instalar: gravar pelo navegador (compartilhar aba/tela + microfone).'],
    ['Processamento no Catalyst', 'Whisper (whisper.cpp) no AppSail e LLM do QuickML (LLM Serving). Nada roda na máquina do usuário além da captura.'],
    ['Pasta "logs" na raiz do Catalyst', 'Bucket Stratus logs-callnotes, separado por usuário e por conversa (seção 5).'],
    ['Versão 0.1', 'APP_VERSION 0.1.0 na API, no worker, no agente e na interface.'],
  ]),
  gap(),
);

// 2. Arquitetura
children.push(
  H1('2. Arquitetura'),
  ...mono([
    ' Agente Windows (só captura)         Navegador (sem instalar)',
    '   mic + áudio do PC, blocos 30 s      aba/tela + mic, blocos 30 s',
    '        |  X-CallNotes-Agent-Key             |  sessão do Catalyst',
    '        +-----------------+------------------+',
    '                          v',
    '   Função callnotes_api (Node.js 20, Advanced I/O)',
    '        |-- Datastore: Conversations, AgentKeys',
    '        |-- Stratus: callnotes-data (áudio, segmentos, análise)',
    '        |-- Stratus: logs-callnotes (por usuário e conversa)',
    '        v  aciona o worker',
    '   AppSail callnotes-worker (Python 3.11)',
    '        Whisper small (whisper.cpp) -> transcrição bloco a bloco',
    '        QuickML LLM Serving (GLM-4.7-Flash) -> tópicos, partes, falantes',
  ]),
  gap(),
  P('Fluxo de uma call: o agente detecta a reunião e mostra o popup "Reunião iniciada". Ao clicar em Iniciar transcrição, ele cria a conversa na API e envia um bloco de 30 s por canal (microfone e sistema). A cada bloco recebido, a API grava o áudio no Stratus e aciona o worker, que transcreve na hora — a transcrição aparece ao vivo na aba Transcrição full. Ao clicar em Encerrar, a API aciona a finalização: o worker transcreve o que faltar, chama o LLM e grava a análise. A conversa passa para "pronta".'),
);

// 3. Passo a passo
const s1 = steps(), s2 = steps(), s3 = steps(), s4 = steps(), s5 = steps(), s6 = steps();
children.push(
  H1('3. Passo a passo realizado'),
  H2('3.1 Estrutura de dados no Catalyst'),
  step(s1, 'Criação da tabela ', ['code', 'Conversations'], ' no Datastore (id, dono, título, plataforma, status, etapa, duração, blocos, resumo, número de participantes, erro, datas).'),
  step(s1, 'Criação da tabela ', ['code', 'AgentKeys'], ' (chaves do agente Windows; guarda só o hash SHA-256 da chave, nunca a chave em si).'),
  step(s1, 'Criação dos buckets Stratus ', ['code', 'callnotes-data'], ' e ', ['code', 'logs-callnotes'], '. Como o Stratus exige uma sessão do usuário no primeiro acesso, os buckets foram criados por você no console; o bucket de logs ficou com o nome ', ['code', 'logs-callnotes'], ' e todo o código foi ajustado para ele.'),
  step(s1, 'Ativação da autenticação hospedada (Hosted Authentication) para o login dos usuários do projeto.'),
  H2('3.2 IA no Catalyst'),
  step(s2, 'Criação do endpoint de LLM Serving no QuickML (', ['code', 'glm-flash-47'], ', modelo GLM-4.7-Flash). A chave do endpoint ficou no secret ', ['code', 'QUICKML_LLM_KEY'], ' do repositório e é injetada no worker durante o deploy.'),
  step(s2, 'Desenvolvimento do worker em Python (AppSail ', ['code', 'callnotes-worker'], '): Flask + waitress, fila de jobs, Whisper ', ['code', 'small-q5_1'], ' via whisper.cpp (baixado no primeiro uso para ', ['code', '/tmp/callnotes-models'], '), mescla dos canais com remoção de eco, filtro de alucinação, e análise em português feita em trechos curtos da transcrição.'),
  step(s2, 'Prompts da análise: tipos de ponto (ação, dor, insight, próximo passo, decisão, risco, pergunta, informação), grupos de relevância derivados por código, partes envolvidas com lado (ManageEngine, Parceiro, Cliente, Outro) e atribuição de falantes.'),
  H2('3.3 API'),
  step(s3, 'Função Advanced I/O ', ['code', 'callnotes_api'], ' (Node.js 20, Express) com as rotas de conversas, blocos de áudio, finalização, reprocessamento, chaves do agente e logs.'),
  step(s3, 'Autenticação dupla: sessão do Catalyst (interface web) ou cabeçalho ', ['code', 'X-CallNotes-Agent-Key'], ' (agente Windows).'),
  step(s3, 'Registro de logs estruturados por requisição, gravados no bucket de logs sempre que há erro, status HTTP 400 ou maior, ou evento importante (criação, finalização, reprocessamento).'),
  H2('3.4 Interface web'),
  step(s4, 'Web Client Hosting ', ['code', 'app'], ' (', ['code', '/app/index.html'], '): barra lateral grafite com as conversas agrupadas por data, busca e botão "Gravar no navegador".'),
  step(s4, 'Abas Tópicos de relevância, Transcrição full e Partes envolvidas; atualização ao vivo enquanto a call está em andamento.'),
  step(s4, 'Tela de chaves do agente (gerar, copiar, revogar) e link para baixar o agente Windows.'),
  H2('3.5 Agente Windows'),
  step(s5, 'Agente leve em Python empacotado com PyInstaller e Inno Setup (instalação por usuário, sem administrador, sem Python).'),
  step(s5, 'Detecção de reunião (Teams, Zoom, Google Meet, Zoho Meeting, Webex e outros), popup no canto superior direito, ícone na bandeja.'),
  step(s5, 'Captura do microfone e do áudio do sistema, blocos de 30 s em WAV 16 kHz mono, fila de envio persistente (se a internet cair, envia depois).'),
  H2('3.6 Publicação e testes'),
  step(s6, 'Workflow de deploy no GitHub Actions (', ['code', '.github/workflows/me-callnotes.yml'], '), porque o ambiente onde eu trabalho não alcança o Catalyst diretamente. Ele roda os testes, publica worker, função e interface com a CLI do Catalyst (token no secret ', ['code', 'CATALYST_TOKEN'], ') e confere a saúde de cada parte.'),
  step(s6, 'Testes automatizados: API (Node, 5 testes) e worker/agente (Python, 14 testes).'),
  step(s6, 'Rota de diagnóstico (', ['code', '/diag/llm'], ') para medir a latência do LLM com prompts reais, e cron ', ['code', 'callnotes_keepalive'], ' (a cada 15 min) para retomar processamentos perdidos.'),
  step(s6, 'Teste ponta a ponta: fala sintetizada em português simulando uma call, enviada como o agente faria, até a conversa ficar pronta com a análise.'),
);

// Correções durante a publicação
children.push(
  H2('3.7 Problemas encontrados e correções'),
  table([3800, 5838], ['Problema', 'Correção'], [
    ['Stratus exige sessão do usuário no 1º acesso', 'Buckets criados por você no console; nome do bucket de logs ajustado para logs-callnotes.'],
    ['Colunas recusadas pelo Datastore', 'Descrições com acentos removidas das colunas.'],
    ['Build do agente travava no Windows (numpy 2.5 incompatível com PyInstaller)', 'numpy fixado abaixo de 2.3; erros de inicialização vão para um arquivo em vez de uma caixa de diálogo.'],
    ['CLI do Catalyst em modo CI pedia org e projeto', 'Variáveis CATALYST_ORG e CATALYST_PROJECT_ID no workflow.'],
    ['Variáveis de ambiente com prefixo reservado', 'Variáveis do worker renomeadas para LLM_*.'],
    ['Formato da API do LLM Serving não documentado', 'Ajustado ao formato mostrado no console: corpo {"prompt"} e resposta em data[0].data.'],
    ['Worker recebia os blocos mas não processava ("Admin credential type is unknown")', 'O gateway do AppSail reescreve os cabeçalhos x-zc-* vindos de fora. A API passou a repassar as credenciais com prefixo próprio (x-cn-fwd-*) e o worker restaura os nomes.'],
    ['LLM Serving encerra chamadas longas em cerca de 60 s (HTTP 500)', 'Medição feita no próprio Catalyst (rota de diagnóstico): o modelo GLM gasta a maior parte do tempo raciocinando. A análise passou a usar a instrução /nothink e trechos de ~600 tokens (cerca de 35 s cada). Trecho que estoura o tempo é dividido ao meio; se ainda falhar, fica de fora e é registrado no log, sem derrubar a análise.'],
    ['AppSail congela a instância minutos depois da última requisição, mesmo com trabalho em andamento', 'O worker chama a própria URL enquanto tem trabalho na fila, e um cron no Catalyst (a cada 15 minutos) chama /keepalive, que acorda o worker e retoma conversas cujo processamento se perdeu.'],
    ['O teste ponta a ponta rodava junto com o deploy e reiniciava o worker no meio', 'O workflow passou a rodar o teste só depois do deploy.'],
  ]),
  gap(),
);

// 4. Onde fica cada coisa
children.push(
  new Paragraph({ children: [new PageBreak()] }),
  H1('4. Onde fica cada coisa no Catalyst'),
  P('Console: ', ['code', 'console.catalyst.zoho.in'], ' > projeto ', ['b', 'Project-Rainfall'], ' > ambiente ', ['b', 'Development'], '.'),
  table([2200, 2500, 4938], ['Serviço (menu)', 'Nome', 'Conteúdo'], [
    ['Cloud Scale > Web Client Hosting', 'app', ['Interface web.', ['URL: ', ['code', DOMAIN + '/app/index.html']]]],
    ['Serverless > Functions', 'callnotes_api', ['API (Node.js 20, Advanced I/O).', ['URL: ', ['code', '/server/callnotes_api/...']]]],
    ['Serverless > AppSail', 'callnotes-worker', ['Transcrição e análise (Python 3.11, 2 GB).', ['URL: ', ['code', 'callnotes-worker-50047535084.development.catalystappsail.in']]]],
    ['Cloud Scale > Data Store', 'Conversations', 'Uma linha por call: dono, título, plataforma, status, etapa, duração, resumo.'],
    ['Cloud Scale > Data Store', 'AgentKeys', 'Chaves do agente Windows (só o hash), rótulo, último uso, revogada.'],
    ['Cloud Scale > Stratus', 'callnotes-data', 'Áudio temporário, segmentos transcritos e análise de cada conversa.'],
    ['Cloud Scale > Stratus', 'logs-callnotes', 'Logs por usuário e por conversa (seção 5).'],
    ['QuickML > LLM Serving', 'callnotes-endpoint', 'Modelo de texto (GLM-4.7-Flash) usado na análise.'],
    ['Cloud Scale > Job Scheduling', 'callnotes_keepalive', [['Cron a cada 15 minutos (pool callnotes_keepalive_pool) que chama ', ['code', '/server/callnotes_api/keepalive'], '.']]],
    ['Cloud Scale > Authentication', 'Hosted', 'Login dos usuários do projeto.'],
  ]),
  gap(),
  H2('Estrutura do bucket callnotes-data'),
  ...mono([
    'callnotes-data/',
    '  <id do usuário>/',
    '    <id da conversa>/',
    '      audio/00000_mic.wav       (apagado depois de transcrito)',
    '      audio/00000_system.wav',
    '      segments/00000.json        (transcrição de cada bloco de 30 s)',
    '      analysis.json              (tópicos, relevância, partes, falantes)',
  ]),
  gap(),
  H2('Código-fonte'),
  P('O código fica no repositório privado ', ['code', 'gusbalan/callnotes'], ', pasta ', ['code', 'manageengine-callnotes/'], ':'),
  table([3400, 6238], ['Pasta / arquivo', 'O que é'], [
    [[[['code', 'catalyst.json']]], 'Mapa do projeto Catalyst (função, interface, AppSail).'],
    [[[['code', 'functions/callnotes_api/']]], 'API: index.js (rotas), lib/logger.js (logs), lib/store.js (Datastore e Stratus), lib/worker.js (aciona o worker).'],
    [[[['code', 'appsail/callnotes-worker/']]], 'Worker: app.py, worker/jobs.py (fila), transcribe.py (Whisper), llm.py (QuickML), analysis.py (prompts).'],
    [[[['code', 'client/']]], 'Interface web: index.html, styles.css, app.js, recorder.js (gravação pelo navegador), assets (logos).'],
    [[[['code', 'agent/']]], 'Agente Windows e o empacotamento (PyInstaller e Inno Setup).'],
    [[[['code', 'tests/']]], 'Testes automatizados e o teste ponta a ponta (tests/e2e).'],
    [[[['code', '.github/workflows/me-callnotes.yml']]], 'Deploy no Catalyst, teste ponta a ponta e build do agente.'],
  ]),
  gap(),
);

// 5. Logs
children.push(
  H1('5. Pasta de logs'),
  P('O bucket ', ['code', 'logs-callnotes'], ' é a pasta de logs na raiz do Stratus. Os arquivos são separados por usuário e por conversa:'),
  ...mono([
    'logs-callnotes/',
    '  <e-mail do usuário>/',
    '    <id da conversa>/          (ou _app para o que não é de uma conversa)',
    '      <AAAA-MM-DD>/',
    '        <hora>_<componente>_<evento>_<id da requisição>.json',
  ]),
  gap(),
  P('Componentes: ', ['code', 'api'], ' (função), ', ['code', 'worker'], ' (transcrição e análise), ', ['code', 'agent'], ' (agente Windows) e ', ['code', 'web'], ' (navegador). Cada arquivo traz o id da requisição, o usuário, a conversa, a rota, o status HTTP, a duração, as entradas com nível (INFO, WARN, ERROR) e, em caso de falha, a mensagem e a pilha do erro.'),
  P('Para rastrear um erro: abra o bucket, entre na pasta do usuário e da conversa, e procure o arquivo do dia com o evento correspondente. O id da requisição também aparece nos logs da função e do AppSail (Serverless > Logs), o que permite cruzar as duas fontes.'),
  callout(BLUE, 'Quando um log é gravado:', ['sempre que há erro ou status HTTP 400 ou maior, e nos eventos importantes (conversa criada, finalização, reprocessamento, análise concluída). Blocos de áudio bem-sucedidos não geram arquivo, para não encher o bucket.']),
);

// 6. Como usar
const u1 = steps(), u2 = steps();
children.push(
  H1('6. Como usar'),
  H2('Pela interface web'),
  step(u1, 'Acesse ', ['code', DOMAIN + '/app/index.html'], ' e entre com sua conta do projeto.'),
  step(u1, 'Para gravar sem instalar nada, clique em "Gravar no navegador", escolha a aba ou tela da reunião (marque "compartilhar áudio") e permita o microfone.'),
  step(u1, 'Acompanhe a transcrição ao vivo e, ao encerrar, veja os Tópicos de relevância e as Partes envolvidas.'),
  H2('Com o agente Windows'),
  step(u2, 'Na interface web, abra "Agente Windows", gere uma chave e copie.'),
  step(u2, 'Baixe e instale o agente (ManageEngine-CallNotes-Agent-Setup-0.1.0.exe, publicado como Release no repositório gusbalan/callnotes; o link está na própria interface). Na primeira execução, cole a chave.'),
  step(u2, 'Quando uma reunião começar, o popup "Reunião iniciada" aparece no canto superior direito: clique em Iniciar transcrição. Para terminar, clique em Encerrar.'),
);

// 7. Deploy
children.push(
  H1('7. Como publicar uma nova versão'),
  P('No GitHub, abra Actions > ManageEngine CallNotes > Run workflow e marque ', ['b', 'deploy'], '. O workflow testa, publica worker, função e interface no Catalyst e confere a saúde de cada um. O relatório de cada execução vai para o branch ', ['code', 'me-ci-report'], '.'),
  P('Secrets usados (Settings > Secrets and variables > Actions): ', ['code', 'CATALYST_TOKEN'], ' (token da CLI do Catalyst) e ', ['code', 'QUICKML_LLM_KEY'], ' (chave do endpoint de LLM). Nenhum dos dois fica no código.'),
);

// 8. Validação
const e2eConv = E2E && (E2E.result || {});
children.push(
  H1('8. Validação'),
  table([3600, 6038], ['Verificação', 'Resultado'], [
    ['Testes da API (Node)', '5 de 5 aprovados'],
    ['Testes do worker e do agente (Python)', '14 de 14 aprovados'],
    ['Saúde da API (/server/callnotes_api/health)', 'ok'],
    ['Interface web (/app/index.html)', 'HTTP 200'],
    ['Saúde do worker (/health)', 'ok, Whisper carregado, LLM configurado'],
    ['Autoteste do agente no Windows', 'aprovado'],
    ['Teste ponta a ponta', E2E
      ? `${e2eConv.status === 'ready' ? 'aprovado' : 'falhou'}: call simulada de ${Math.round((e2eConv.duration_sec || 0) / 60)} min transcrita e analisada; resultado pronto ${Math.round((E2E.elapsed_s || 0) / 60)} min após o fim da call${e2eConv.participants_count != null ? `, ${e2eConv.participants_count} participantes identificados` : ''}`
      : 'ver relatório no branch me-ci-report'],
  ]),
  gap(),
);

// 9. Pontos em aberto
children.push(
  H1('9. Pontos em aberto e próximos passos'),
  callout(RED, 'Ação necessária — cota gratuita do Catalyst:', ['durante os testes, a conta esgotou a cota gratuita mensal de atualizações do Data Store (1.000 por mês). Até cadastrar um meio de pagamento no Catalyst (Billing) ou a cota renovar no próximo ciclo, as conversas param na etapa de análise. O excedente custa US$ 0,00008 por atualização. A causa principal (gravar o "último uso" da chave a cada requisição) foi corrigida: uma call agora faz cerca de 7 atualizações. Os demais limites gratuitos mensais que afetam o app são: 1.000 uploads no Stratus (≈ 4 h de call), 900 GB-minuto de AppSail e 500 mil tokens de saída do LLM.']),
  bullet(['b', 'Disco do AppSail: '], 'o padrão é 256 MB; o modelo Whisper ocupa cerca de 190 MB. Para calls longas ou um modelo maior, aumentar o disco em AppSail > callnotes-worker > Configuration.'),
  bullet(['b', 'Velocidade da transcrição: '], 'cada bloco de 30 s leva cerca de 20 a 30 s no AppSail (CPU, 2 GB), praticamente em tempo real. Em calls longas com fala contínua nos dois canais, a transcrição pode ficar alguns minutos atrás da call.'),
  bullet(['b', 'Fila do worker em memória: '], 'se a instância reiniciar, o áudio fica guardado no Stratus e o cron de keepalive retoma o processamento sozinho; o botão Reprocessar também está disponível.'),
  bullet(['b', 'Modelo de IA: '], 'o GLM-4.7-Flash do LLM Serving é um modelo que "raciocina" antes de responder e, de forma irregular, estoura o limite de 60 s. Se o QuickML oferecer um modelo sem raciocínio (instruct), trocá-lo no endpoint deixaria a análise mais rápida e estável, sem mudar o código. Calls de 1 hora levam alguns minutos de análise após o término.'),
  bullet(['b', 'Ambiente de produção: '], 'a v0.1 está em Development. Para uso pela equipe, promover para Production no console.'),
  bullet(['b', 'Diarização por voz: '], 'hoje os participantes remotos são identificados pelo contexto da fala; separar por voz é o próximo passo de qualidade.'),
  bullet(['b', 'Assinatura de código do instalador: '], 'evita o aviso do SmartScreen no Windows.'),
);

// ---------------------------------------------------------------- documento
const doc = new Document({
  creator: 'Gustavo Balan', title: 'ManageEngine CallNotes v0.1', description: 'Passo a passo e localização no Catalyst',
  styles: {
    default: { document: { run: { font: FONT, size: 21, color: '1F2937' } } },
    paragraphStyles: [
      { id: 'Heading1', name: 'Heading 1', basedOn: 'Normal', next: 'Normal', quickFormat: true,
        run: { font: FONT, size: 32, bold: true, color: GRAPHITE },
        paragraph: { spacing: { before: 360, after: 160 }, keepNext: true, outlineLevel: 0,
          border: { bottom: { style: BorderStyle.SINGLE, size: 12, color: YELLOW, space: 4 } } } },
      { id: 'Heading2', name: 'Heading 2', basedOn: 'Normal', next: 'Normal', quickFormat: true,
        run: { font: FONT, size: 25, bold: true, color: BLUE },
        paragraph: { spacing: { before: 240, after: 100 }, keepNext: true, outlineLevel: 1 } },
    ],
  },
  numbering: {
    config: [
      { reference: 'bullets', levels: [{ level: 0, format: LevelFormat.BULLET, text: '•', alignment: AlignmentType.LEFT,
        style: { paragraph: { indent: { left: 500, hanging: 260 } } } }] },
      ...Array.from({ length: stepRef }, (_, i) => ({ reference: `steps${i}`, levels: [{ level: 0, format: LevelFormat.DECIMAL, text: '%1.',
        alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 500, hanging: 320 } } } }] })),
    ],
  },
  sections: [{
    properties: { page: { size: { width: PAGE_W, height: 16838 }, margin: { top: MARGIN, bottom: MARGIN, left: MARGIN, right: MARGIN } }, titlePage: true },
    headers: { default: new Header({ children: [new Paragraph({ alignment: AlignmentType.RIGHT,
      children: [t('ManageEngine CallNotes v0.1', { size: 16, color: '6B7280' })] })] }) },
    footers: { default: new Footer({ children: [new Paragraph({ alignment: AlignmentType.RIGHT,
      children: [t('Página ', { size: 16, color: '6B7280' }), new TextRun({ children: [PageNumber.CURRENT], font: FONT, size: 16, color: '6B7280' })] })] }) },
    children,
  }],
});

Packer.toBuffer(doc).then((buf) => { fs.writeFileSync(OUT, buf); console.log('ok', OUT); });
