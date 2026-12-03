# Painel de Operações Zendesk · Accesstage

Squads acompanhados: Corporate Premium (grupo Corporate Premium); Expansão (Agente Activation, Customer Activation - Expansão); Customer Connect (Customer Connect, Customer Connect - Cancelamento, Agente Connect). As metas são sempre as políticas de SLA cadastradas na Zendesk.

Painel local para a coordenação de operações (CS) da Accesstage. Lê a API da Zendesk (conta `accesstagehelp`) e mostra a operação de suporte em telas no navegador, incluindo as imagens de "Cenário de Tickets" que são coladas no Teams.

Idioma: tudo em **português do Brasil**, tanto a interface quanto as mensagens de erro e os comentários.

## Arquitetura

- `app.py`: servidor local feito **só com a biblioteca padrão do Python** (sem pip, sem Flask). Escuta em `127.0.0.1:8787`, faz as chamadas à Zendesk e expõe JSON para a página:
  - `/api/meta`: grupos, status personalizados, campos de ticket
  - `/api/open?groups=&sla=1`: tickets em aberto (`status<solved`) com status, campos, SLA (`sla_breached`, `sla_next`)
  - `/api/period?groups=&days=&business=`: criados e resolvidos no período, com tempos de `metric_sets`
  - `/api/csat?groups=&days=`: avaliações de satisfação
  - `/api/activity?groups=&days=`: atualizações por analista/dia/hora, a partir de `incremental/ticket_events` (classe `EventStore`, cache em `cache_eventos.json`)
  - `/api/availability?groups=&days=`: status atual (`agent_availabilities`) + histórico gravado pela thread `StatusRecorder` em `historico_status.jsonl`
  - `/api/status_options` e `POST /api/agent_status`: lista de status unificados e alteração de status (registro em `acoes_status.jsonl`)
  - `/api/squads` (GET/POST): cadastro de squads em `squads.json` (padrão em `DEFAULT_SQUADS`; nomes de grupo comparados com `norm()`)
  - `/api/sla?groups=&days=`: políticas de SLA (`/api/v2/slas/policies`) + cumprimento a partir de `incremental/ticket_metric_events` (classe `SlaStore`, cache `cache_sla.json`); tickets dos grupos via pesquisa `updated>=`
  - Tela inicial `renderSquad` (aba `squad`): "Todos os squads" compara; um squad mostra o detalhe. O estado do squad selecionado fica em `S.squad`, e os grupos em `S.groups`
  - Tela `renderAgent` (aba `agent`): indicadores por analista montados por `agentInd()` a partir de `/api/open`, `/api/period` (inclui `wait_min`, `replies`, `reopens`), `/api/sla` (`by_agent_tickets` com prioridade) e `/api/csat` (`scale` "1-5" via `/api/v2/guide/survey_responses`, ou "good_bad" via `satisfaction_ratings`; enriquecido com solicitante e organização por `show_many?include=users,organizations`)
  - Tela `renderMonthly` (aba `monthly`): `monthVals(quem, mês)` agrupa `/api/period`, `/api/csat` e `/api/sla` (`by_month`) por mês; gráfico `lineChart()`; definições em `MIND`. Períodos de até 400 dias (`ttl_for` dá 30 min de cache acima de 92 dias)
  - Períodos: os endpoints aceitam `days=N` ou `start=AAAA-MM-DD&end=AAAA-MM-DD` (classe `Per`, `per_from_args`). Na página, cada tela tem o seu período em `S.per[tab]` (barra `perBar`/`attachPerBar`, colocada no cabeçalho da tela `#phTools`; títulos das telas em `PAGES`/`renderHead`; seções das tabelas `.ind` recolhíveis via `applyCollapse`, estado em `S.closed`); a Visão do squad usa sempre `days=1`
  - Cache: `cached()` devolve o valor vencido na hora e renova em segundo plano (stale-while-revalidate); a atualização automática da página chama `load(false, true)` sem `force`. `METRIC_CACHE` e `PEOPLE_CACHE` guardam métricas e pessoas por 6 h; `ZD.search` e `sideloads` rodam em paralelo
  - `days=1` = hoje desde a meia-noite local (tempo real, cache curto); `period_start()` define o início dos períodos
  - `/oauth/start`, `/oauth/callback`, `/oauth/logout`: login OAuth (fluxo de código de autorização, escopo `read`)
  - Classes principais: `Zendesk` (cliente HTTP, paginação por cursor, retry em 429, refresh OAuth em 401), `OAuth`, `Demo` (dados fictícios).
  - As respostas ficam em cache (`cached()`); `force=1` ignora o cache.
- `static/index.html`: a página inteira (HTML, CSS e JS num arquivo só, sem bibliotecas externas). Menu lateral (`<nav id="nav">`, botões com `data-tab`). Uma função de renderização por tela: `renderOps`, `renderProd`, `renderActivity`, `renderAvail`, `renderTimes`, `renderCsat`, `renderRep`. Atualização automática: 1 min no modo "Hoje" e nas telas em tempo real; 5 min nos demais. O estado fica em `S` (salvo em localStorage, chave `op_state`). A atualização automática roda a cada 5 min.
- `<style id="report-css">` contém **só** os estilos da imagem de relatório (classes `rp-*`). Esse CSS é embutido no PNG exportado via SVG `foreignObject` em `toBlob()`. A imagem não pode depender de outro CSS, nem de fontes ou imagens externas (o logo entra como data URL).

## Identidade visual

- Roxo `#442357` (principal: títulos, barras, abas), laranja `#F5854D` e magenta `#DD1769` (destaques).
- Faixa nas três cores abaixo do cabeçalho; logo/nome "accesstage" à esquerda.
- Magenta = fora do SLA / prioridade; laranja = atenção (ex.: "aguardando primeira resposta"); lilás `#B9A6C6` = "Não atribuído" / "Não preenchido".

## Como testar

- `python app.py --demo --no-browser` sobe o painel com **dados fictícios** (sem tocar na Zendesk). Abra http://localhost:8787.
- Ao mudar algo da API, mantenha o modo `Demo` coerente (mesmos campos que `api_open`, `api_period` e `api_csat` retornam).
- Não há testes automatizados. Valide abrindo cada tela no modo demonstração e verificando o console do navegador.

## Regras

- `cache_eventos.json` e `historico_status.jsonl` são dados locais gerados pelo painel. Não apagar o histórico sem pedido do usuário.
- **Não ler, exibir nem alterar `config.json` e `token.json`.** Eles têm o segredo OAuth e o token de acesso. Use `config.example.json` como referência do formato.
- Não adicionar dependências (pip/npm/CDN). O painel precisa rodar só com Python 3.8+ e um navegador.
- Valores vindos da Zendesk são texto: sempre passe por `esc()` antes de colocar em HTML.
- A API é usada só para **leitura**, com uma exceção: alterar o status unificado dos analistas (`POST /api/agent_status` → `PUT /api/v2/agent_availabilities/agent_statuses/agents/{id}`), habilitada por `"permitir_alterar_status": true`, que pede o escopo OAuth `read write`. Qualquer nova ação de escrita deve pedir confirmação ao usuário, ser registrada em arquivo e exigir o cabeçalho `X-Painel: 1` (proteção contra requisições de outros sites).
- Respeite o limite de chamadas da Zendesk: prefira `search/export` e `show_many` em lotes de 100 a chamadas por ticket.
- Mudanças no cálculo de indicadores devem ser refletidas na seção "Como os números são calculados" do `README.md`.
- Clientes em destaque: `orgs` em cada squad (squads.json; padrão em `DEFAULT_SQUADS`). Tickets de /api/open e /api/period trazem `organization` (nome via `org_names`, cache 6 h); /api/sla traz `by_org`. Na página: aba `org` (`renderOrg`, `orgStats`, `orgCard`), cartão compacto abaixo do squad na Visão do squad.
