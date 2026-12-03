# Painel de Operações Zendesk · Accesstage

Painel local que lê a API da Zendesk e mostra a operação de suporte em cinco telas. Uma delas gera as imagens de "Cenário de Tickets" para colar no Teams. Roda no seu computador e abre no navegador em `http://localhost:8787`.

## Telas (menu lateral)

| Menu | Tela | O que mostra |
|---|---|---|
| Acompanhamento | **Visão do squad** (tela inicial) | Comparativo dos squads (Corporate Premium, Expansão, Customer Connect) ou o detalhe do squad escolhido: fila, fora do SLA agora, SLA a vencer, criados × resolvidos, **% de SLA de 1ª resposta e geral cumprido** conforme as metas cadastradas na Zendesk, resultado por analista e por grupo, satisfação |
| Acompanhamento | **Visão por analista** | Um analista (com o total do squad ao lado) ou o comparativo de todos: criados, resolvidos, sem resolução, reabertos, tempos de 1ª resposta, espera e resolução, CSAT, respostas, notas 5 e 1, FCR, SLA dentro/fora (qtd e %) no geral e por prioridade (Normal, Alta, Urgente), e os comentários de CSAT positivos e negativos com organização, ticket e solicitante. Exporta CSV e copia a tabela para Excel/Teams |
| Acompanhamento | **Evolução mensal** | Comparativo mês a mês (3, 6 ou 12 meses) dos mesmos indicadores da Visão por analista, para o squad, um analista (com o squad tracejado no gráfico) ou todos os analistas lado a lado. Gráfico de linha por indicador (escolha nos botões ou clicando na linha da tabela), variação entre os dois últimos meses completos (verde melhorou, magenta piorou) e exportação em CSV. Atualiza a cada 30 minutos |
| Acompanhamento | **Operação** | Tickets em aberto, fora do SLA, SLA vencendo nas próximas horas, parados há X dias, não atribuídos. Fila por status e por grupo, matriz analista × status, listas de SLA e de parados com link para a Zendesk |
| Produtividade | **Criados × resolvidos** | Criados × resolvidos por dia, saldo da fila, reabertos, resolvidos por analista e por grupo |
| Produtividade | **Atividade nos tickets** | Atualizações feitas por analista (respostas públicas, notas internas, mudanças de status, tickets trabalhados), primeira e última atualização do dia, janela de atividade e mapa de horários |
| Produtividade | **Disponibilidade** | Status de cada analista agora (online, ausente, pausas personalizadas, carga por canal), **alteração do status** de um ou vários analistas e tempo em cada status no período |
| Qualidade | **Tempos** | 1ª resposta e resolução (média), % em até 24h, por analista e grupo |
| Qualidade | **Satisfação** | CSAT, avaliações por semana, por analista e comentários |
| Comunicação | **Relatórios (imagem)** | Imagens "Cenário de Tickets" para colar no Teams. No tipo **Por grupo**, cada quadro pode ter nome próprio (ex.: "Em Relacionamento", "Configuração") e os próprios status, na ordem desejada e inclusive com zero, como no modelo do Squad Expansão. Dá para **unificar os grupos** num só quadro ou **dividir os quadros por um campo** do ticket (ex.: **Activation - Etapa** → um quadro "Relacionamento" e outro "Configuração", somando todos os grupos do squad). Salve como modelo para reutilizar |

**Período:** a **Visão do squad** é sempre de **hoje, em tempo real** (atualiza a cada minuto). Nas demais telas com período (Visão por analista, Criados × resolvidos, Atividade, Disponibilidade, Tempos e Satisfação), cada tela tem a sua barra de **Período**: Hoje, 7, 14, 30, 60, 90 dias ou **Personalizado**, com data inicial e final (até 400 dias). Cada tela lembra o período escolhido. A Evolução mensal usa 3, 6 ou 12 meses.

No topo ficam o **seletor de squad** (Todos os squads, cada squad ou grupos personalizados; vale para todas as telas), o ajuste fino de **grupos** (vale para todas as telas; sem nenhum marcado, conta todos; em Atividade e Disponibilidade, filtra pelos membros dos grupos), o **período** e o botão **Atualizar**.

**Período e tempo real:** o padrão é **Hoje (tempo real)**, que atualiza a cada **1 minuto**. Também dá para escolher os últimos 7, 14, 30, 60 ou 90 dias, que atualizam a cada 5 minutos. As telas Operação, Disponibilidade e Relatórios estão sempre em tempo real.

## Requisitos

- **Python 3.8 ou mais novo.** Não precisa instalar nenhum pacote.
- Google Chrome ou Microsoft Edge.
- **Token de API da Zendesk** de um usuário agente ou administrador que enxergue os grupos. Para a tela de Satisfação, o usuário precisa ter acesso às avaliações.

## Instalação

### 1. Cliente OAuth na Zendesk (recomendado)

A Zendesk vai desligar os tokens de API em **30/04/2027**, então o painel entra pela Zendesk com **OAuth**.

1. Em **Central de administração → Aplicativos e integrações → APIs → Clientes OAuth**, abra o seu cliente (ou clique em **Adicionar cliente OAuth**) e preencha:
   - **Tipo de cliente:** Confidencial
   - **URLs de redirecionamento:** `http://localhost:8787/oauth/callback`
2. Salve. Copie o **Identificador** e o **Segredo**. O segredo aparece uma vez só; se não tiver guardado, clique em **Gerar novamente**.
3. Copie `config.example.json` para `config.json` e preencha `subdomain`, `oauth_client_id` (o Identificador) e `oauth_client_secret` (o Segredo).
4. Abra o painel e clique em **Conectar à Zendesk**. Entre com o seu usuário e clique em **Permitir** (acesso somente leitura). O status do cliente na Zendesk passa a **Ativo** quando o primeiro acesso é gerado.

O acesso fica salvo em `token.json`, na pasta do painel. **Não compartilhe esse arquivo nem o `config.json`.** Para desconectar, use o link **desconectar** no topo do painel, ou revogue o token na página do cliente OAuth na Zendesk.

### Alternativa: token de API (até 30/04/2027)

Deixe `oauth_client_id` e `oauth_client_secret` vazios e preencha `email` e `api_token`. O token é gerado em **APIs → Tokens de API**. O acesso por token precisa estar ligado em **APIs → Configuração da API**.

### 2. Abrir o painel

- **Windows:** dê dois cliques em `iniciar.bat`. Se já houver um painel aberto (de qualquer versão), ele fecha o antigo antes de abrir. Para só fechar o painel, use `parar.bat`.
- **Mac/Linux:** `python3 app.py`

Use **Python 3.13 ou 3.14** (python.org), sem pacotes extras. Sem `config.json`, o painel abre em **modo demonstração**, com dados fictícios. Para forçar esse modo: `python app.py --demo`. Se mudar a `port`, a URL de redirecionamento no cliente OAuth tem de mudar junto.

## Clientes em destaque

Organizações acompanhadas de perto (padrão: **VALE S.A.** no squad Corporate Premium). Aparecem como um cartão logo abaixo do squad na Visão do squad (dados de hoje) e têm tela própria no menu, **Clientes em destaque**, com escolha de período: em aberto, fora do SLA, criados, resolvidos, reabertos, SLA de 1ª resposta e geral, tempos médios, satisfação, fila por status, por analista, lista dos tickets em aberto (CSV) e comentários de CSAT.

Para incluir ou trocar clientes: **Configurar squads** → campo "Clientes em destaque" (vários separados por ponto e vírgula). O nome precisa ser o da organização na Zendesk; maiúsculas, acentos e pontuação não importam ("VALE S.A." = "Vale SA").

## Squads

Os squads vêm cadastrados assim:

| Squad | Grupos da Zendesk |
|---|---|
| Corporate Premium | Corporate Premium |
| Expansão | Agente Activation · Customer Activation - Expansão |
| Customer Connect | Customer Connect · Customer Connect - Cancelamento · Agente Connect |

Os nomes dos grupos são comparados sem diferenciar maiúsculas, acentos e traços. Se algum grupo não for encontrado, a Visão do squad avisa. Para ajustar ou criar squads, use **Configurar squads** no rodapé do menu: o cadastro fica em `squads.json`.

**Metas:** o painel usa as **políticas de SLA cadastradas na Zendesk** (Central de administração → Objetos e regras → Políticas de nível de serviço). O **% cumprido** vem dos eventos de SLA dos tickets: cada meta aplicada que foi cumprida no prazo ou estourada dentro do período conta uma vez. **SLA 1ª resposta** considera só a meta de primeira resposta; **SLA geral** considera todas as metas (1ª resposta, próximas respostas, espera do solicitante etc.). Exige usuário administrador. Na primeira vez, períodos longos podem levar alguns minutos (a Zendesk limita essa consulta a cerca de 10 chamadas por minuto). Os eventos ficam guardados em `cache_sla.json`.

## Indicadores da Visão por analista

| Indicador | Como é calculado |
|---|---|
| Tickets criados / resolvidos / reabertos | Criados e resolvidos no período, pelo analista atribuído hoje ao ticket. Reabertos = resolvidos no período que já foram reabertos alguma vez (`reopens` das métricas) |
| Tickets sem resolução | Tickets do analista ainda não resolvidos agora |
| Tempo 1ª resposta / espera / resolução | Média dos tickets resolvidos no período: `reply_time`, `requester_wait_time` e `full_resolution_time` das métricas, em horas corridas ou comerciais conforme a tela Tempos |
| CSAT · Respostas | Boas ÷ respostas recebidas no período (uma avaliação por ticket, a mais recente) |
| Notas 5 · Notas 1 | Contagem das notas 5 e 1 da pesquisa de CSAT em escala de 1 a 5 (API de respostas da pesquisa). Com a pesquisa antiga (bom/ruim), aparecem como "—" |
| FCR | Resolvidos com **uma única resposta** do analista e sem reabertura ÷ resolvidos que tiveram resposta |
| SLA dentro / fora | Tickets com alguma meta de SLA concluída no período: "fora" se qualquer meta do ticket estourou, "dentro" se todas foram cumpridas. Por prioridade, conforme a prioridade do ticket |
| Participação no time | Nas quantidades (criados, resolvidos, respostas, SLA dentro/fora etc.): quanto o analista representa do total do squad. Nos percentuais e tempos: a diferença em relação ao time (▲▼ verde = melhor que o time, magenta = pior). No comparativo de todos, cada quantidade mostra também o "% do time" |
| Comentários de CSAT | Avaliações positivas e negativas (neutras entram nas negativas) com data, nota, organização, ticket, solicitante, analista e comentário |

## Evolução mensal

- O mês de cada número é o da **criação** (criados), da **resolução** (resolvidos, reabertos, tempos e FCR), da **avaliação** (CSAT) ou da **conclusão da meta** (SLA). O mês atual aparece com `*` porque ainda está em andamento.
- A primeira abertura com 12 meses pode levar vários minutos: são muitos tickets, e a consulta de SLA da Zendesk aceita só cerca de 10 chamadas por minuto. Os eventos ficam guardados em `cache_sla.json` e `cache_eventos.json` (até 400 dias), e as próximas aberturas buscam só o que mudou.
- "Tickets sem resolução" não aparece aqui, porque a Zendesk não guarda a foto da fila de cada mês.

## Alterar o status (disponibilizar) analistas

Na tela **Disponibilidade**, a coluna **Alterar status** muda o status de um analista na Zendesk (por exemplo, colocar como Online). Para mudar vários de uma vez, marque os analistas e use **colocar em … Aplicar**. O painel sempre pede confirmação.

Para habilitar:
1. No `config.json`, inclua `"permitir_alterar_status": true`.
2. Feche e abra o painel. Clique em **desconectar** (no topo) e em **Conectar à Zendesk** de novo. A Zendesk vai pedir autorização de **leitura e escrita**, porque o acesso antigo era só de leitura.

Requisitos da Zendesk: usuário **administrador** e **roteamento omnicanal** ativo na conta. Os status disponíveis são os da conta (Online, Ausente, Offline, Somente transferência e as pausas personalizadas). Pausas restritas a certos grupos só podem ser aplicadas a analistas desses grupos. Cada alteração fica registrada em `acoes_status.jsonl` (data, analista, status, resultado).

## Como os números são calculados

- **Em aberto:** tickets com status anterior a resolvido (`status<solved`), via API de exportação de pesquisa (sem limite de 1.000).
- **Status:** os *status personalizados* da conta. Sem eles, aparecem Novo, Aberto, Pendente e Em espera.
- **Fora do SLA:** alguma meta de SLA ainda não cumprida já passou do prazo (`breach_at` no passado). Por padrão, só contam os tickets no status **Em atendimento**. Para mudar, use "Fora do SLA considera… · alterar" na Visão do squad, na Operação ou nos Relatórios. A escolha vale para todas as telas. **A vencer:** o próximo prazo cai dentro do intervalo escolhido (padrão: 2 horas).
- **Parados:** a última atualização do ticket foi há N dias ou mais (padrão: 3).
- **Criados / resolvidos:** pesquisas `created>=` e `solved>=` a partir do início do período. A data de resolução vem das métricas do ticket.
- **Tempos:** das métricas de cada ticket resolvido no período. A 1ª resposta é `reply_time_in_minutes` e a resolução é `full_resolution_time_in_minutes`, em horas corridas ou em horário comercial (conforme a programação da Zendesk).
- **Satisfação:** avaliações recebidas no período (`good`/`bad`). Satisfação = boas ÷ total.
- **Atividade nos tickets:** exportação incremental de eventos de tickets (`incremental/ticket_events`). Cada evento salvo por um analista conta como **uma atualização**. Respostas públicas e notas internas vêm dos comentários do evento, e mudanças de status das alterações do campo status. **Janela de atividade** = tempo entre a primeira e a última atualização do dia (não desconta pausas). Exige usuário **administrador**. A Zendesk limita essa consulta a cerca de 10 chamadas por minuto, então a primeira busca de um período longo pode levar alguns minutos. Os eventos ficam guardados em `cache_eventos.json` (até 120 dias), e as buscas seguintes trazem só o que mudou.
- **Disponibilidade:** a API da Zendesk (Agent Availability) informa só o **status atual** de cada analista. Com o roteamento omnicanal, mostra o status unificado e as pausas personalizadas; sem ele, mostra o status por canal. Exige usuário administrador. Para formar o histórico, o painel consulta o status **a cada minuto enquanto está aberto** (a janela do `iniciar.bat`) e grava as mudanças em `historico_status.jsonl`. Períodos com o painel fechado ficam de fora. Para o histórico completo, use **Importar histórico da Zendesk Explore (CSV)** na própria tela, exportando da Explore o conjunto *Omnichannel – Agent state daily* com *Agent name*, *Agent status*, data e *Agent daily time in state*.

**Desempenho:** o painel guarda as respostas em memória e, quando elas vencem, mostra a última versão na hora enquanto busca a nova em segundo plano. Por isso as telas abrem rápido e os números se atualizam no ciclo seguinte. As buscas por grupo e os lotes de tickets rodam em paralelo, e as métricas de tickets resolvidos e os dados de solicitante e organização ficam guardados por 6 horas. O botão **Atualizar** força uma busca completa na hora. Períodos fechados (personalizados no passado) ficam 30 minutos em cache. **Atualizar** força uma nova busca. Períodos longos com muitos tickets podem levar alguns segundos, porque a Zendesk limita o número de chamadas por minuto e o painel espera e tenta de novo automaticamente.

## Receber atualizações automaticamente (GitHub + Claude Code na web)

Sem baixar zip: o código fica num repositório **privado** no GitHub, o Claude Code na web (claude.ai/code) faz as alterações direto nele, e no seu PC você só roda `atualizar.bat`.

**Uma vez só** (no Prompt de Comando, dentro da pasta do painel):
1. Instale o Git para Windows (https://git-scm.com/download/win) e crie um repositório **privado** vazio no GitHub.
2. Ligue a pasta ao repositório e envie os arquivos. O `.gitignore` deixa de fora `config.json`, `token.json`, `squads.json`, caches e históricos:
   ```
   git init
   git add .
   git status
   git commit -m "Painel de Operações"
   git branch -M main
   git remote add origin https://github.com/SEU_USUARIO/SEU_REPOSITORIO.git
   git push -u origin main
   ```
   Antes do commit, confira no `git status` que `config.json` e `token.json` **não** aparecem na lista. Na primeira vez, o Git pede login no GitHub pelo navegador.
3. Em claude.ai, conecte o GitHub (Configurações → Conectores) e, em claude.ai/code, escolha o repositório. Peça as mudanças por lá; o Claude grava no repositório.

**Depois, a cada mudança:** dê dois cliques em `atualizar.bat`. Ele baixa a versão nova (`git pull`) e reinicia o painel. Seu `config.json` e seu login continuam valendo.

## Problemas comuns

| Mensagem | O que fazer |
|---|---|
| "Login não concluído" / "redirect_uri" | A URL de redirecionamento cadastrada no cliente OAuth precisa ser exatamente `http://localhost:8787/oauth/callback` |
| "Credenciais recusadas pela Zendesk" | Confira subdomínio, e-mail e token no `config.json` e se o acesso por token está ativado |
| "Sem permissão…" | O usuário do token precisa ser agente com acesso aos grupos, ou administrador |
| Satisfação "não disponível" | A conta não usa a pesquisa de satisfação ou o usuário não tem acesso a ela |
| Cards de SLA não aparecem | A conta não tem políticas de SLA aplicadas a esses tickets |
| "Não foi possível copiar" | Use **Baixar PNG**. A cópia funciona no Chrome e no Edge |
| Porta 8787 ocupada | Mude `port` no `config.json` |

## Arquivos

- `atualizar.bat` — baixa a versão mais nova do GitHub e reinicia o painel.

```
app.py              servidor local + cliente da API Zendesk (somente biblioteca padrão)
static/index.html   painel (todas as telas e a geração das imagens)
config.example.json modelo de configuração
iniciar.bat         atalho para Windows
```
