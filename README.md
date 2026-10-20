# CallNotes

Aplicativo para Windows que detecta o início de uma call (Teams, Zoom, Google
Meet, Zoho Meeting), pergunta por popup se deve transcrever e, ao fim da call,
gera **no próprio computador, sem internet e sem serviço de IA externo**:

- **Visão geral** da reunião
- **Itens de ação** (com responsável e prazo quando mencionados)
- **Próximos passos**
- **Discussão por tópico**, cada ponto classificado como *Visão geral*,
  *Item de ação* ou *Próximo passo*
- **E-mail de follow-up** informal-corporativo, aberto numa janela do CallNotes
  para você editar e copiar (nada é enviado automaticamente)
- Transcrição completa com marcação de quem falou

Não entra nenhum bot na reunião: o CallNotes grava seu microfone e o áudio do
computador. A IA (transcrição + modelo de linguagem) vem embutida e roda na CPU.

---

## Para quem vai usar

### Requisitos
- Windows 10/11 64 bits
- 8 GB de RAM (16 GB recomendados) e ~5 GB livres em disco
- Não precisa de Python, conta de IA nem chave de API

### Instalar
1. Rode **`CallNotes-Setup-<versão>.exe`**. Não pede administrador.
   (Se o Windows mostrar "O Windows protegeu o computador", clique em
   *Mais informações → Executar assim mesmo*: o instalador não é assinado.)
2. Na primeira abertura, o CallNotes baixa os modelos de IA (~3 GB, uma única
   vez). Com o instalador **Offline** os modelos já vêm junto e esse passo some.
3. Pronto: o ícone azul de microfone fica na bandeja, perto do relógio.

### Usar
- **Janela principal** (abre ao clicar no CallNotes no menu Iniciar ou no ícone
  da bandeja): à esquerda, todas as reuniões já feitas, agrupadas por data e com
  busca; à direita, a reunião selecionada em abas — **Resumo** (visão geral,
  itens de ação, próximos passos), **Tópicos**, **E-mail** (editor do follow-up,
  salva sozinho) e **Transcrição**. Fechar a janela só a esconde: o CallNotes
  continua na bandeja vigiando as reuniões.
- **Reunião começou** → popup no canto superior direito: **Reunião iniciada**,
  com **Iniciar transcrição** e **Encerrar** (vermelho, dispensa). Ao iniciar, o
  popup vira um indicador com cronômetro e **Encerrar** para a gravação. Também
  dá para gravar pela janela (**Gravar agora**).
- **Reunião terminou** → o CallNotes processa (o andamento aparece na lista) e
  abre a reunião na aba **E-mail**. Conversas paralelas (futebol, clima, vida
  pessoal, problemas de áudio…) são descartadas pela IA e só citadas no rodapé
  do resumo.
- Cada reunião fica numa pasta própria em `Documentos\CallNotes\` (`ata.json`,
  `ata.md`, `transcricao.txt`, `email.txt`). **Excluir** manda para a Lixeira.
- **Atualizações**: o CallNotes verifica o GitHub a cada 6 horas; quando há
  versão nova, aparece uma faixa azul **Atualizar agora** na janela.

### Quanto tempo leva
Tudo roda na sua CPU. Num notebook corporativo típico, uma call de 1 hora leva
cerca de **15 a 25 minutos** para virar ata (transcrição + análise). Para
acelerar, em *Configurações* use `transcription.model: base`. Para texto melhor
em máquinas com 16 GB, use `llm.model: qwen2.5-7b` (mais lento).

### Observações
- **Consentimento:** avise os participantes de que a call será transcrita
  (LGPD e políticas internas). O popup lembra disso.
- Use fone de ouvido quando possível: a separação "você x participantes" fica
  melhor (sem fone há um filtro de eco).
- Proxy corporativo bloqueando o download dos modelos? Use o instalador Offline.

---

## Para gerar o instalador (build)

O build precisa de Windows. O jeito mais simples não exige instalar nada:

**GitHub Actions (recomendado)**
1. Crie um repositório (pode ser privado) no GitHub e envie esta pasta.
2. Aba **Actions → Build Windows installer → Run workflow**. Marque
   *Embutir os modelos* se quiser o instalador Offline.
3. Ao final (~20–30 min), baixe **CallNotes-Setup** em *Artifacts*.

**Numa máquina Windows de build** (Python 3.12 + Visual Studio Build Tools com
"Desktop development with C++"):

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1            # instalador normal
powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -WithModels # instalador offline
```

Saída em `packaging\Output\`. O usuário final continua sem precisar de Python.

### O que vai dentro do instalador
| Componente | Para quê |
|---|---|
| Python + app (PyInstaller) | executável `CallNotes.exe` |
| faster-whisper / CTranslate2 | transcrição local |
| llama.cpp (llama-cpp-python, compilado para CPU AVX2) | modelo de linguagem local |
| Qwen3-4B-Instruct (GGUF, ~2,5 GB) | ata e e-mail (baixado na 1ª execução ou embutido no Offline) |
| Whisper small (~0,5 GB) | modelo de transcrição (idem) |
