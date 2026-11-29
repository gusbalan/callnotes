# ManageEngine CallNotes

Aplicativo para Windows que percebe quando uma call começa (Teams, Zoom, Google Meet, Zoho Meeting,
Webex), pergunta se deve transcrever, **transcreve ao vivo** e, ao encerrar, monta **no próprio
computador, sem internet e sem serviço de IA externo**:

- **Tópicos de relevância** — visão geral, itens de ação (com responsável e prazo), dores mencionadas,
  insights, próximos passos, decisões, riscos/objeções e perguntas em aberto, além dos assuntos da
  conversa com cada ponto classificado
- **Transcrição full** — toda a fala com horário; você (microfone) separado dos participantes
- **Partes envolvidas** — quem participou, empresa, papel, lado (ManageEngine, Parceiro, Cliente),
  o que buscou na call e o que se comprometeu a fazer
- **E-mail de follow-up** informal-corporativo, num editor dentro do CallNotes, para você revisar e
  copiar (nada é enviado e o Outlook nunca é aberto)
- **Notas** — suas anotações durante a call, que a IA usa como ênfase

Conversas paralelas (futebol, clima, vida pessoal, problemas de áudio…) ficam de fora. Nenhum bot entra
na reunião: o CallNotes grava o seu microfone e o áudio do computador.

---

## Para quem vai usar

### Requisitos
- Windows 10/11 64 bits (com o WebView2, que já vem no Windows 11)
- 16 GB de RAM recomendados (8 GB funciona com os modelos menores) e ~6 GB livres em disco
- GPU com 6 GB ou mais (AMD, NVIDIA ou Intel) acelera muito a análise, mas não é obrigatória
- Não precisa de Python, conta de IA nem chave de API

### Instalar
1. Rode **`CallNotes-Setup-<versão>.exe`**. Não pede administrador.
   (Se o Windows mostrar "O Windows protegeu o computador", clique em *Mais informações → Executar
   assim mesmo*: o instalador ainda não é assinado.)
2. Na primeira abertura, uma faixa amarela oferece **Baixar agora** os modelos de IA (download único,
   de 3 a 5 GB conforme o seu PC). Com o instalador **Offline** os modelos já vêm junto.
3. Pronto: o ícone do CallNotes fica na bandeja, perto do relógio. Quem tinha a v0.3 instalada mantém
   as atas, as configurações e os modelos já baixados.

### Usar
- **Reunião começou** → aparece no canto superior direito o aviso **Reunião iniciada**, com
  **Iniciar transcrição** e **Ignorar** (some sozinho em 30 s). Dá para gravar também pelo botão
  **Gravar agora**.
- **Durante a call** → a transcrição aparece ao vivo na aba **Transcrição full**. Fora da janela do
  CallNotes, uma pílula flutuante mostra o tempo, a onda do áudio e os botões **Pausar** e **Encerrar**.
  Se o app da reunião fechar, a pílula pergunta **A reunião acabou?**; se ninguém falar por alguns
  minutos, pergunta **Ainda está aí?**
- **Ao encerrar** → o CallNotes mostra as etapas (finalizando a transcrição, analisando, partes
  envolvidas, e-mail) e abre a conversa na aba **E-mail** quando termina.
- **Janela principal** → à esquerda, todas as conversas agrupadas por data, com busca (título, pessoa,
  empresa, data); à direita, as abas. Clique no título para renomear. **Reprocessar** refaz a análise.
  Fechar a janela só a esconde: o CallNotes continua na bandeja.
- Cada conversa fica numa pasta própria em `Documentos\CallNotes\` (`ata.md`, `ata.json`,
  `transcricao.txt`, `email.txt`, `notas.md`). **Excluir** manda para a Lixeira.
- **Configurações** → seu nome e assinatura, vocabulário (produtos, clientes, siglas que a transcrição
  deve reconhecer), modelos de IA, gravar sem perguntar, guardar o áudio.
- **Logs** → cada conversa tem um log em `%LOCALAPPDATA%\ManageEngine CallNotes\logs\<conversa>\`
  (botão **Log** na conversa). O texto da call não vai para o log.
- **Atualizações** → o CallNotes verifica o GitHub a cada 6 horas; quando há versão nova, aparece a
  faixa azul **Atualizar agora**.

### Quanto tempo leva
A transcrição acontece durante a call, então ao encerrar só falta a análise:

| Computador | Modelos (automático) | Espera depois de uma call de 1 h |
|---|---|---|
| Com GPU de 6 GB+ (ex.: Radeon RX 6600M) | Whisper large-v3-turbo + Qwen3-4B na GPU | ~4–5 min |
| Sem GPU, 32 GB de RAM | Whisper large-v3-turbo + Qwen3-30B-A3B | ~15 min |
| Notebook 16 GB sem GPU | Whisper small + Qwen3-4B | ~12–15 min |

### Observações
- **Consentimento:** avise os participantes de que a call será transcrita (LGPD e políticas internas).
  O aviso de início lembra disso.
- Use fone de ouvido quando possível: a separação "você x participantes" fica melhor (sem fone há um
  filtro de eco).
- Proxy corporativo bloqueando o download dos modelos? Use o instalador Offline.
- `CallNotes.exe detect` (ou **Diagnóstico de detecção**) mostra por que uma call foi ou não reconhecida.

---

## Para gerar o instalador (build)

**GitHub Actions (recomendado)**: aba **Actions → Build Windows installer → Run workflow**. Marque
*Embutir os modelos* para o instalador Offline e *Publicar Release* para liberar a atualização automática.

**Numa máquina Windows** (Python 3.12 + Inno Setup 6; não precisa de compilador C++):

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1              # instalador normal
powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -WithModels  # instalador offline
```

Saída em `packaging\Output\`. O usuário final continua sem precisar de Python.

### O que vai dentro do instalador
| Componente | Para quê |
|---|---|
| Python + app (PyInstaller) | `CallNotes.exe` |
| Interface HTML/CSS/JS + pywebview | janelas com o WebView2 do Windows |
| faster-whisper / CTranslate2 | transcrição local |
| `llama-server.exe` oficial do llama.cpp (Vulkan e CPU) | modelo de texto local, só em 127.0.0.1 |
| Modelos (baixados na 1ª execução ou embutidos no Offline) | Whisper e Qwen3 (GGUF) |

## Desenvolvimento

```powershell
py -3.12 -m venv .venv; .venv\Scripts\pip install -r requirements.txt pytest pyinstaller
.venv\Scripts\python -m pytest -q tests
.venv\Scripts\pythonw run.pyw
```

Detalhes de arquitetura em `CLAUDE.md`; estudo de UX em `docs/estudo-notion.md`; plano e medições em
`docs/plano-v0.4.md`. A pasta `manageengine-callnotes/` guarda a v0.1 (Zoho Catalyst), congelada.
