# POC PAM360 para Distribuidora Horizonte

**Data:** 30/11/2026 00:01 · **Plataforma:** Microsoft Teams · **Duração:** 4 min · **Participantes:** Gustavo, Ricardo, Distribuidora Horizonte

## Visão geral

Objetivo: alinhar casos de uso e ambiente para POC do PAM360 na Distribuidora Horizonte. Foco em 3 casos de uso: descoberta de contas privilegiadas, rotação de senha em Windows e gravação de sessões RDP/SSH. Decisão por auditoria e gravação como prioridades devido ao incidente com ex-funcionário. Próximo passo: kick-off marcado para segunda-feira, dia 3, às 14h. Risco identificado: acesso indevido por ex-funcionário com acesso não revogado.

## Itens de ação

- [ ] Gustavo manda guia de instalação e pré-requisitos até sexta-feira — **Gustavo** · prazo: sexta-feira
- [ ] Ricardo pede VM Windows Server 2022 com 8GB RAM, 4 vCPUs e 100GB disco até quarta-feira — **Ricardo** · prazo: quarta-feira
- [ ] Gustavo prepara comparativo técnico até dia 28 — **Gustavo** · prazo: dia 28
- [ ] Gustavo envia convite para demo do ADAudit Plus — **Gustavo** · prazo: quinta-feira que vem

## Dores mencionadas

- Senhas de administração ficam em planilha e há risco de acesso indevido por ex-funcionário

## Insights

- Auditoria e gravação de sessões são prioridades devido ao incidente com ex-funcionário
- Cliente já recebeu proposta do CyberArk e está comparando soluções
- ADAudit Plus complementa a auditoria de alterações no AD e servidores de arquivos

## Próximos passos

- Kick-off da POC marcado para segunda-feira, dia 3, às 14h com time de infraestrutura — **Gustavo** · prazo: segunda-feira, dia 3
- Demo do ADAudit Plus marcada para quinta-feira que vem às 10h — **Gustavo** · prazo: quinta-feira que vem

## Decisões

- Decidido focar em 3 casos de uso: descoberta de contas privilegiadas, rotação de senha em Windows e gravação de sessões RDP/SSH

## Riscos e objeções

- Risco de acesso indevido por ex-funcionário com acesso não revogado

## Partes envolvidas

- **Gustavo** (ManageEngine) — Consultor Técnico Sênior de Pré-Vendas, ManageEngine
- **Ricardo** (Parceiro) — Gerente de Contas, Acme
- **Distribuidora Horizonte** (Cliente) — Cliente, Distribuidora Horizonte

## Assuntos da conversa

### 1. POC do PAM360 `00:00:45`

Alinham-se os casos de uso e ambiente para a demonstração prática do PAM360 na Distribuidora Horizonte.

- **[Item de ação]** Gustavo manda guia de instalação e pré-requisitos até sexta-feira — **Gustavo** · prazo: sexta-feira
- **[Decisão]** Decidido focar em 3 casos de uso: descoberta de contas privilegiadas, rotação de senha em Windows e gravação de sessões RDP/SSH
- **[Item de ação]** Ricardo pede VM Windows Server 2022 com 8GB RAM, 4 vCPUs e 100GB disco até quarta-feira — **Ricardo** · prazo: quarta-feira
- **[Contexto]** A Horizonte tem 300 contas privilegiadas em Windows, Linux e firewalls Fortinet
- **[Dor mencionada]** Senhas de administração ficam em planilha e há risco de acesso indevido por ex-funcionário
- **[Insight]** Auditoria e gravação de sessões são prioridades devido ao incidente com ex-funcionário
- **[Próximo passo]** Kick-off da POC marcado para segunda-feira, dia 3, às 14h com time de infraestrutura — **Gustavo** · prazo: segunda-feira, dia 3
- **[Risco / objeção]** Risco de acesso indevido por ex-funcionário com acesso não revogado

### 2. Comparativo técnico PAM360 vs CyberArk `00:02:47`

Gustavo prepara um comparativo técnico focado em custo total e tempo de implantação para ajudar na decisão do cliente.

- **[Item de ação]** Gustavo prepara comparativo técnico até dia 28 — **Gustavo** · prazo: dia 28
- **[Insight]** Cliente já recebeu proposta do CyberArk e está comparando soluções

### 3. Demo do ADAudit Plus `00:03:02`

Será realizada uma demonstração separada do ADAudit Plus para auditoria do Active Directory.

- **[Próximo passo]** Demo do ADAudit Plus marcada para quinta-feira que vem às 10h — **Gustavo** · prazo: quinta-feira que vem
- **[Insight]** ADAudit Plus complementa a auditoria de alterações no AD e servidores de arquivos
- **[Item de ação]** Gustavo envia convite para demo do ADAudit Plus — **Gustavo** · prazo: quinta-feira que vem

### 4. Licenciamento do PAM360 `00:02:31`

Definido o modelo de licenciamento para POC (30 dias gratuito) e proposta final (por administradores e dispositivos).

- **[Contexto]** POC tem licença gratuita de 30 dias sem limite de contas
- **[Contexto]** Licenciamento final será por administradores e dispositivos

_Conversas paralelas ignoradas: Outro; Clima e jogo do Palmeiras; Férias de Gustavo; Comida (fondue); Evento de parceiros em dezembro._

## E-mail de follow-up

**Assunto:** Follow-up POC PAM360 – Distribuidora Horizonte

```text
Oi, Ricardo,  

Obrigado pelo alinhamento da POC do PAM360 com a Distribuidora Horizonte. Ficamos com os 3 casos de uso priorizados: descoberta de contas privilegiadas, rotação de senha em Windows e gravação de sessões RDP/SSH — especialmente por conta do incidente com o ex-funcionário.  

Aqui o que já está definido:  
- Eu te envio o guia de instalação e pré-requisitos até sexta-feira.  
- Você pede a VM Windows Server 2022 (8GB RAM, 4 vCPUs, 100GB disco) até quarta-feira.  
- Vou preparar o comparativo técnico PAM360 vs CyberArk até dia 28.  
- Envio o convite para a demo do ADAudit Plus na quinta-feira que vem.  

O kick-off da POC está marcado para segunda-feira, dia 3, às 14h, com o time de infraestrutura. A demo do ADAudit Plus será na quinta-feira que vem, às 10h.  

Ficou claro o foco em auditoria e gravação como prioridades, e o modelo de licenciamento para POC (30 dias gratuito) e proposta final (por administradores e dispositivos).  

Se surgir algo que precise de ajuste, é só avisar!  

Abraço,  
Gustavo
```

## Transcrição completa

<details><summary>Expandir</summary>

```text
[00:00:03] Gustavo: Oi, Marina! Tudo bem? Tá me ouvindo?
[00:00:06] Participantes: Oi, Gustavo! Tô te ouvindo sim. Tudo ótimo, e você?
[00:00:10] Gustavo: Tudo certo. Rapaz, que calor que tá fazendo aqui em São Paulo hoje, hein.
[00:00:15] Participantes: Nem fala, aqui em Campinas tá trinta e quatro graus. E você viu o jogo do Palmeiras ontem?
[00:00:21] Gustavo: Vi sim, aquele gol no finalzinho foi sofrido. Meu sogro quase teve um troço.
[00:00:27] Participantes: Hahaha, aqui em casa foi a mesma coisa. Bom, vamos lá. Hoje tá comigo também o Ricardo, que é o nosso gerente de contas da Acme.
[00:00:34] Ricardo: Oi, Gustavo, Ricardo aqui. Prazer.
[00:00:37] Gustavo: Prazer, Ricardo. Então, a ideia hoje é alinhar a POC do PAM360 no cliente de vocês, a Distribuidora Horizonte, certo?
[00:00:45] Participantes: Isso. A Horizonte tem hoje umas trezentas contas privilegiadas espalhadas entre Windows, Linux e alguns firewalls Fortinet, e eles não têm cofre de senhas nenhum. As senhas de administrador ficam numa planilha.
[00:00:58] Gustavo: Entendi. Isso é bem comum. O PAM360 resolve exatamente isso: cofre de senhas, rotação automática e gravação das sessões privilegiadas.
[00:01:08] Participantes: Eles tiveram um incidente no ano passado com um ex-funcionário que ainda tinha acesso ao servidor de ERP. Então auditoria e gravação de sessão são prioridade.
[00:01:18] Gustavo: Perfeito. Para a POC eu sugiro a gente focar em três casos de uso: descoberta das contas privilegiadas, rotação de senha dos servidores Windows e gravação de sessão RDP e SSH.
[00:01:31] Participantes: Faz sentido. E os firewalls Fortinet, entram?
[00:01:35] Gustavo: Podem entrar como quarto caso de uso, se der tempo. O PAM360 tem integração nativa para rotação de senha em FortiGate.
[00:01:43] Participantes: Ótimo. Qual seria o ambiente necessário?
[00:01:46] Gustavo: Uma VM Windows Server 2022, com oito gigas de RAM, quatro vCPUs e cem gigas de disco. Pode ser com o PostgreSQL embutido mesmo para a POC.
[00:01:57] Participantes: Beleza. O Ricardo consegue pedir essa VM para o time de infraestrutura deles.
[00:02:02] Participantes: Consigo sim. Eu peço até quarta-feira.
[00:02:05] Gustavo: Ótimo. Eu te mando o guia de instalação e a lista de pré-requisitos de rede até sexta-feira.
[00:02:11] Participantes: Ah, só um minuto, deixa eu fechar a janela que tá entrando um barulho aqui.
[00:02:16] Participantes: Pronto, voltei. Você vai de férias agora em novembro, né, Gustavo?
[00:02:20] Gustavo: Vou sim, vou levar as crianças para Gramado. Dizem que nessa época é lindo.
[00:02:25] Participantes: É maravilhoso, come um fondue por mim. Bom, voltando: e a parte de licenciamento?
[00:02:31] Gustavo: Para a POC a licença é de trinta dias, gratuita, sem limite de contas. Na proposta final a gente trabalha com o licenciamento por administradores e por dispositivos.
[00:02:42] Participantes: O cliente quer comparar com o CyberArk. Eles já receberam uma proposta deles.
[00:02:47] Gustavo: Sem problema. Eu preparo um comparativo técnico PAM360 versus CyberArk, focado em custo total e tempo de implantação.
[00:02:55] Participantes: Isso ajudaria muito. Você consegue até o dia vinte e oito?
[00:02:59] Gustavo: Consigo sim, dia vinte e oito eu te envio.
[00:03:02] Participantes: Outra coisa: eles também perguntaram do ADAudit Plus, para auditoria do Active Directory. Dá pra mostrar junto?
[00:03:09] Gustavo: Dá sim. O ADAudit Plus complementa bem, porque audita as alterações no AD e em servidores de arquivos. Mas eu sugiro uma demo separada para não misturar com a POC.
[00:03:20] Participantes: Fechado. Então marcamos a demo do ADAudit para a semana que vem?
[00:03:24] Gustavo: Pode ser. Eu te mando um convite para quinta-feira que vem às dez horas.
[00:03:29] Participantes: Perfeito. E o kick-off da POC?
[00:03:32] Gustavo: Assim que a VM estiver pronta a gente faz o kick-off. Eu diria segunda-feira, dia três, às catorze horas, com o time de infraestrutura da Horizonte.
[00:03:42] Participantes: Ok, eu confirmo com eles e te aviso.
[00:03:45] Participantes: Ah, e manda um abraço pro pessoal da ManageEngine, a gente se vê no evento de parceiros em dezembro, né?
[00:03:50] Gustavo: Com certeza. Vai ser lá no hotel de sempre. Bom, acho que é isso. Obrigado, Marina, obrigado, Ricardo.
[00:03:56] Participantes: Obrigada você, Gustavo. Até mais!
[00:03:58] Gustavo: Tchau, tchau.
```

</details>
