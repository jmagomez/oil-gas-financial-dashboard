# Dashboard Óleo & Gás — briefing do projeto

## Objetivo

Manter um dashboard comparativo de **30 indicadores** (16 primários, 14 derivados) de 7 petroleiras — ExxonMobil, Chevron, Shell, BP, Equinor, TotalEnergies, Petrobras — publicado no GitHub Pages, com dados de mercado atualizados **todo dia útil** e fundamentos revisados **a cada balanço**.

**Divisão por público, sem sobreposição.** O `README.md` é para quem _lê_ o dashboard: o que cada indicador significa, o que cada seção mostra, metodologia e fontes por empresa. Este arquivo é para quem _edita_: convenções, regras de negócio e a mecânica das rotinas. A mecânica de implementação (quais faixas, quais limites, a ambiguidade de unidade do dividend yield, o porquê da escrita cirúrgica) existe **só aqui** — o README aponta para cá em vez de repetir. Antes os dois contavam a mesma história, e manter duas versões em sincronia é como elas divergem.

## Fontes

- **Mercado** — `yfinance` (Yahoo Finance), coletado por `update_market_data.py`. Automático, sem revisão humana.
- **Fundamentos** — `yfinance` também devolve os números, mas `update_fundamentals.py` só promove um trimestre novo depois de passar por checagens de coerência contábil (ver abaixo); a divulgação em si ainda é conferida à mão antes de rodar sem `--dry-run` em produção. É por isso que mercado roda diário sem supervisão e fundamentos não.
- **Petrobras — CVM + PTAX, não Yahoo.** É a única que publica em reais. `coleta_cvm.py` lê o ITR/DFP consolidado do Portal de Dados Abertos da CVM (a demonstração que a própria companhia entrega ao regulador) e `ptax.py` converte: **fluxo pela PTAX média do trimestre, saldo pela PTAX de fechamento**. A regra não é escolha nossa — é a que reproduz o que a Petrobras divulga em dólar: a dívida líquida convertida pelo fechamento bate com a do release em seis trimestres seguidos (tolerância de 0,5%), e lucro, EBITDA e FCO do 2T26 pela média batem com os US$ 10,4 / 18,6 / 12,3 bi divulgados. `ptax/raw.txt` fica versionado de propósito: número convertido cuja taxa não está no repositório não pode ser refeito por quem audita. O portal da CVM é regenerado **semanalmente**, então um balanço divulgado no meio da semana só aparece na coleta no fim de semana seguinte.
- **`indicadores_oleo_gas.json`** é a fonte única de verdade. `dashboard_oleo_gas.html` e `indicadores_oleo_gas.csv` são **gerados** por `build_dashboard.py` — nunca editados à mão, e nenhum indicador derivado é gravado no JSON.

## Convenções

- **Escrita cirúrgica.** O JSON é curado à mão, com objetos compactos de uma linha e zeros à direita preservados (`"pe": 10.70`, não `10.7`). Reserializar com `json.dump()` trocaria centenas de linhas de formatação a cada execução automática, e o histórico do arquivo deixaria de ser legível — foi exatamente esse bug que motivou o desenho atual (ver docstring de `update_fundamentals.reescreve_json`). As primitivas desse padrão (achar cada ticker no texto, serializar um bloco na ordem canônica, sincronizar `atualizado_em`) vivem em `escrita_cirurgica.py`, compartilhado por `update_market_data.py` e `update_fundamentals.py`. Ao tocar nessas rotinas, use as primitivas do módulo em vez de reimplementar regex local — foi assim que as duas rotinas acumularam a mesma lógica duplicada (e o mesmo formato de bug possível) antes da extração.
- **Dois regimes, duas cadências.** Mercado muda todo pregão; fundamentos mudam a cada balanço. Nunca misture as duas rotinas — `update_market_data.py` não **escreve** em receita/EBITDA/capex/dívida/produção, e `update_fundamentals.py` não toca em cotação/P-E/dividend yield. Uma exceção de **leitura**, deliberada: a rotina de mercado lê `dividendos_pagos` (`q_recente` + `historico`) para cruzar o dividend yield da fonte com o caixa pago (ver "Validação de mercado"). Ela nunca grava neles, e `test_reescrita_preserva_todos_os_dados_fundamentais` cobra isso.
- **Fail-safe por campo, nunca por arquivo.** Um campo fora da faixa de plausibilidade ou com variação implausível é descartado e o valor antigo é mantido; a rotina só falha (workflow vermelho) se _nenhum_ ticker responder. Dado curado não é sobrescrito em silêncio. **O fail-safe tem dois pontos cegos, e os dois já custaram caro:** o limite de variação só enxerga _salto_, nunca _nível_ (a Shell entrou com o yield pela metade e ficou, porque a queda coube nos 60%); e, como o valor anterior não avança numa rejeição, um erro **estável** da fonte congela o campo (BP e PBR presos em valores de julho por 14 dias, com "Exige atenção" no e-mail todo dia). Onde existe estimativa independente, cruze com ela em vez de confiar só no histórico — ver `arbitra_yield`.
- **TTM, não trimestre × 4.** Margens e múltiplos usam base de 12 meses (soma dos 4 últimos trimestres), não o trimestre mais recente anualizado — setor cíclico com capex e produção sazonais distorce qualquer anualização simples. Ver `calcular_ttm`/`consolidar_margem` em `build_dashboard.py` e a seção "Base de 12 meses" do README.
- **Um derivado precisa de um consumidor.** Sete campos derivados eram calculados a cada build e lidos por ninguém — `ebitda_anualizado` e `fcf_anualizado` (sobras da migração para TTM), três `run_rate_*` além do de EBITDA e dois `delta_*`. Campo derivado novo nasce junto com o lugar onde é exibido (template, CSV ou e-mail); se não há lugar, não há campo. Exceção explícita: os campos de **procedência** (`producao_proxy`, `producao_periodo_do_dado`, `producao_defasada`, `producao_usada_kboed`, `dias_periodo`, `janela_ttm`, `base_12m_*`) existem para dizer _com que número a conta foi feita_ e são trilha de auditoria, não indicador.
- **Retorno ao acionista se mede pelo caixa pago, não pelo yield de mercado.** O yield do Yahoo herda a razão de ADR: a Shell aparecia com 1,64% (US$ 0,3906 por ação **ordinária** sobre o preço do **ADS**, que vale duas — o certo era ~3,3%), a BP já havia aparecido 6× menor, e o limite de variação não pega o valor errado porque ele é estável. (Hoje a rotina de mercado cruza o yield com esse mesmo caixa pago e grava o de caixa quando o do Yahoo diverge — ver "Validação de mercado".) E, mesmo certo, dividend yield não é retorno nas majors: a maior parte sai em recompra, e a Shell tirava **zero** no eixo de retorno do radar. Hoje `dividendos_pagos` e `recompras` vêm da DFC (US$ mi, **positivos**: o distribuído, não o sinal contábil) e o build deriva, em 12 meses, `dividend_yield_caixa_pct`, `shareholder_yield_pct` e `distribuicao_fco_pct`. Regras que não podem afrouxar: ausente no Yahoo é `null`, **nunca zero** (linha renomeada zeraria a recompra em silêncio); na CVM, DFC sem linha de recompra é zero (a DFC é completa); `preenche_lacunas` só **completa** campo ausente em trimestre já curado, nunca sobrescreve; o radar usa uma base só para o grupo inteiro (`meta_build.base_retorno_acionista`); `validate()` acusa yield de mercado divergindo do caixa por mais de 35%.
- **Dívida líquida tem UMA definição, e o ano fiscal usa o saldo do 4T.** Dívida bruta com arrendamentos − caixa e aplicações de curto prazo (`update_fundamentals._divida_liquida`; na CVM, financiamentos + arrendamentos). O arquivo misturava três: Yahoo na série, a metodologia de cada empresa no FY de BP e Shell (BP 22.200 contra 35.815 no 4T25) e a convenção "Net Cash (Debt)" de agregador, com **sinal trocado**, no FY e no 1T26 de Equinor e TotalEnergies (−34.142 entre +32.907 e +30.991). `valida_divida_liquida` acusa troca de sinal acima de 5.000 entre trimestres e FY divergindo do 4T. Valor de curadoria suspeito se **anula** (`null`) e `preenche_lacunas` repreenche pela fonte, na definição única — nunca se corrige um número à mão trocando o sinal.
- **EV inclui não controladores.** O EBITDA é consolidado a 100%; sem a fatia dos minoritários no numerador, o EV/EBITDA subestima quem tem subsidiária com sócio (BP: US$ 17,4 bi, ~16% do market cap). Saldo ausente → EV sem ele e `ev_inclui_nao_controladores = false`, que a seção de valuation lista.
- **Market cap da Petrobras soma as duas classes** (`SEGUNDA_CLASSE` em `mercado_comum.py`): PBR × ON + PBR-A × PN. O Yahoo multiplica todas as ações pelo preço da ordinária, o que superestima o valor. Sem o preço da preferencial, o market cap anterior fica; se a fonte mudar de critério, ela é usada como veio e a execução avisa. Mudou o capital (cancelamento, emissão)? Atualizar as quantidades pelo Estatuto Social.
- **O ano fiscal é atributo da empresa e vira sozinho.** A chave era `fy2025` e o rótulo estava escrito em ~40 lugares — quebraria no primeiro FY2026. Agora a chave é `anual`, o ano vai em `anual.ano`, todo rótulo sai dele (`build_dashboard.rotulo_ano`, `meta_build.ano_fiscal`), e `update_fundamentals.promove_ano_fiscal` vira o bloco quando o 4T chega com os quatro trimestres no arquivo (fluxo = soma; saldo = 4T; produção = média; qualquer fluxo faltando deixa o do ano `null`, não parcial). `tests/test_ano_fiscal.py` proíbe a chave e o rótulo fixos de voltarem.
- **Brent é contexto, não indicador ranqueado.** `derivados.brent_medio_usd` (trimestre da empresa ou ano) separa preço de desempenho; preço realizado por empresa não entra porque as sete o definem de jeitos diferentes. Mês faltando → `null`, nunca média de pedaço.
- **Preço realizado é curado por trimestre e NÃO é carregado.** `q_recente.preco_realizado_liquidos_usd` vem do release, com a definição em `proveniencia.preco_realizado` (obrigatória: `tests/test_brent.py`). Ao contrário da produção, ao promover um trimestre ele volta a `null` e a procedência sai junto (`CAMPOS_CURADOS_NAO_CARREGADOS`): produção velha é denominador aproximado, preço velho é outro número. Petrobras não divulga — fica nulo, nunca estimado pelo Brent.
- **O e-mail usa o yield de caixa.** O de mercado só como fallback sem a janela de 12 meses; foi o e-mail que continuou mandando a Shell com 1,64% depois que o dashboard já estava certo.
- **No e-mail, só o que exige ação abre o e-mail.** "Exige atenção" é para valor **recusado**, ticker **sem dado** e descarte **novo** — a fonte mudou, caiu ou passou a divergir. Descarte **já conhecido** (o campo já estava vazio ontem) é característica estável: vira **uma** linha em "Ressalvas conhecidas", sem os números do dia, com as empresas agrupadas. Foram duas semanas de "Exige atenção" diário por BP e PBR sem nada a fazer; alerta permanente treina o leitor a ignorar o dia em que ele for real. `Relatorio.descartou` e `Relatorio.rejeitou` são canais separados de propósito — não reuse um pelo outro.
- **Ressalva é texto estável; número do dia é alerta.** Até 12/12/2026 o rodapé trazia uma linha por empresa com o valor do Yahoo daquele dia ("BP 0,77→4,83 (6,29×)") e a mesma explicação três vezes. O leitor não tem como distinguir "mesma ressalva de sempre" de "ressalva nova" quando o texto muda todo dia. Hoje a linha só muda se mudar o **conjunto** de empresas — `test_texto_da_ressalva_e_o_mesmo_qualquer_que_seja_o_numero_do_dia` trava isso. Mensagens do `validate()` que vão ao e-mail seguem o formato brasileiro (`num_br`) e dizem o período (`rotulo_periodo`), nunca "0.68%" nem "1,287".
- **O trimestre é atributo da empresa, nunca do conjunto — e nunca armazenado.** Havia duas fontes erradas para "o trimestre do dashboard": o template usava o `q_recente.trimestre` da **primeira empresa do array** (a XOM, por acaso) no cabeçalho, no botão de período, nos títulos dos gráficos e na coluna `periodo` de cada linha do CSV; e o rodapé e o e-mail liam `referencia.periodo_trimestral`, que `update_fundamentals.atualiza_referencia` sobrescrevia com o trimestre de quem acabara de ser promovido — XOM no 4T26 e o arquivo passava a afirmar Q4 2026 para as sete. As duas acertavam quando as sete estavam alinhadas, que é quando o rótulo menos importa. Hoje: o campo saiu do JSON; `build_dashboard.trimestres_recentes` deriva `meta_build.trimestre_recente` (`uniforme`, `distintos` em ordem **cronológica**, `empresas_por_trimestre`) e todo consumidor lê dali. Ordenar trimestres como texto é armadilha: `"Q1 2027" < "Q4 2026"` — use `ordem_trimestre` (Python) ou `ordenaTrimestres` (app). `tests/test_trimestre_recente.py` proíbe as duas fontes antigas de voltar.
- **Procedência sem leitor é procedência que não existe.** `proveniencia.producao_kboed.trimestre_do_dado` era escrito pelo `update_fundamentals.py` desde sempre e **nenhum** lugar do dashboard o lia. Em 13/11/2026 as sete empresas carregavam produção do 2T26 — quatro delas já com fundamentos do 3T26 — e a tela exibia US$/boe com cara de preciso. A produção não sai de demonstração financeira (`CAMPOS_DERIVAVEIS` não a inclui), então o pipeline carrega a do trimestre anterior ao promover um balanço: isso é correto, desde que apareça. `derivados.producao_defasada` é quem faz aparecer. Corrigir os quatro denominadores mudou o EBITDA por barril da Shell de 109,90 para 104,82 (−4,6%) e o da TotalEnergies de 84,44 para 81,75 (−3,2%).
- **Nenhum indicador é função algébrica de outro.** `payout_fcf_pct` era exatamente `100 ÷ cobertura_dividendo_x`: duas colunas da tabela, duas do CSV e dois lugares na contagem do badge para uma informação só. Ficou a cobertura, que é a leitura padrão de crédito. Indicador novo que seja transformação monotônica de um existente não acrescenta leitura — acrescenta ruído a um público que faz a conta de cabeça.
- **O gate de publicação mora nos composite actions.** `build → pytest → commit` estava escrito três vezes e já havia divergido: um workflow rodava Python 3.11 e os outros dois 3.12 para o mesmo código, e só um fazia `git pull --rebase` antes do push. Agora versão, ordem dos passos e tratamento de corrida vivem em `.github/actions/{prepara-ambiente,publica-artefatos}`. Workflow novo que escreva nos artefatos gerados usa os dois; não copie os steps.
- **Commits automáticos** seguem o padrão `dados: atualiza mercado (DD/MM/AAAA)` / `dados: atualiza fundamentos`, autor `github-actions[bot]`. Esses commits usam o `GITHUB_TOKEN` padrão, então **não** disparam outros workflows `on: push` (proteção anti-recursão do GitHub) — `build-dashboard.yml` só dispara por edição humana direta no JSON/template/build script, ou por `workflow_dispatch`. Pelo mesmo motivo, `deploy.yml` escuta `workflow_run` das duas coletas: sem isso, o dado novo ficava no repositório e fora do ar até o próximo push humano.

## Estrutura

```
build_dashboard.py       deriva indicadores, valida, gera HTML + CSV (único ponto que calcula derivados)
update_market_data.py    rotina diária: mercado (cotação, market cap, P/E, dividend yield cruzado com o caixa pago)
update_fundamentals.py   rotina mensal: fundamentos, promove trimestre novo, checa coerência contábil
coleta_cvm.py            Petrobras: ITR/DFP da CVM -> trimestre em US$, no formato de update_fundamentals
ptax.py                  PTAX média e de fechamento por trimestre; recusa converter com série incompleta
brent.py                 Brent médio por trimestre/ano (EIA, mensal); recusa média com mês faltando
brent/raw.txt            série mensal da EIA (versionada, como a PTAX)
ptax/raw.txt             cotações diárias do Banco Central (versionado: é o que torna a conversão auditável)
escrita_cirurgica.py     primitivas de escrita compartilhadas pelas duas rotinas acima
mercado_comum.py         faixas, validação e soma das classes; o benchmarking-petrobras-pares-poc tem cópia idêntica
                         (o teste de lá falha se divergir): mudou aqui, copie o arquivo inteiro para lá
calendario_nyse.py       pregões da NYSE (feriados, fechamento antecipado, horário); sem dependência
build_email.py           corpo do e-mail diário (alertas e descartes novos no topo, ressalvas estáveis no rodapé);
                         reaproveita build_dashboard.enriquecer()/validate()
dashboard_template.html  esqueleto HTML/CSS/JS com o placeholder __DATA_JSON__
assets_a11y.{css,js}     camada de acessibilidade, embutida no HTML pelo build
indicadores_oleo_gas.json   fonte única de verdade — único arquivo de dados editado à mão
dashboard_oleo_gas.html  )
indicadores_oleo_gas.csv )  GERADOS — nunca editar à mão, só via build_dashboard.py
dashboard_data.json      )  (o último é o payload enriquecido que o app consome)
tests/                   pytest — fórmulas derivadas, as duas rotinas de escrita, e-mail, a11y,
                         e o contrato entre o template e o payload
.github/actions/
  prepara-ambiente/        Python 3.12 + dependências (uma versão só, para os quatro workflows)
  publica-artefatos/       gate: build -> pytest -> commit dos gerados, com rebase antes do push
app/                     camada de apresentação em React + Vite (ver app/README.md)
.github/workflows/
  atualiza-mercado.yml      seg-sex 22:37 UTC — mercado, publica pelo gate, e-mail
  atualiza-fundamentos.yml  dia 5 do mês — atualiza a PTAX, fundamentos (Yahoo + CVM), publica pelo gate
  build-dashboard.yml       on push (json/template/build/assets) — rede de segurança para edição manual
  ci.yml                    ruff check bloqueante + pytest, em PR e nos pushes que build-dashboard não cobre
  deploy.yml                on push main e ao fim das coletas (workflow_run) — gate do app + publica Pages
```

Os `paths` de `build-dashboard.yml` e os `paths-ignore` de `ci.yml` são complementares de
propósito: tudo que regenera artefato passa pelo primeiro (que é quem comita, logo é quem
precisa ser o gate), e o `ci.yml` cobre o resto. Antes os dois disparavam no mesmo push e a
suíte inteira rodava duas vezes em paralelo. Ao mexer em um, mexa no outro.

## Regras de negócio

### Validação de mercado

- Faixas de plausibilidade por campo (ex.: P/E entre 0,5 e 200).
- Limite de variação por atualização (40% preço/market cap, 70% múltiplos) — um desdobramento de ações ou troca de símbolo gera um valor válido isoladamente mas que pula de patamar; fica registrado como rejeição, não aplicado.
- **"Var. dia" é o último pregão, não a diferença entre duas execuções.** Até 12/12/2026 o e-mail derivava a coluna de `mudancas` (preço desta execução ÷ preço da anterior). Execução não é pregão: a reexecução de 12/12 mostrou "—" para as sete (preço igual ao da carga da manhã), e um dia de falha somaria dois pregões sob o rótulo "dia". Hoje `variacao_ultimo_pregao` calcula `regularMarketPrice ÷ regularMarketPreviousClose − 1` da **mesma** resposta da fonte, e o valor vai para `Relatorio.variacao_dia` — **não** para o JSON (é retrato do dia; só o e-mail usa). Calculado, e não lido de `regularMarketChangePercent`, que tem a mesma ambiguidade fração/percentual do dividend yield. Fica `None` ("—") sem fechamento anterior, quando o preço caiu para o próprio `previousClose` (0% falso) e acima de ±25% (`VAR_DIA_MAX_PCT`: para uma major integrada, mais provável erro de dado que mercado). Relatório antigo sem a chave dá "—", nunca a diferença entre execuções.
- **Dividend yield tem dois problemas diferentes, e só um é de escala.**
  1. _Escala_: `yfinance` já devolveu o campo tanto como fração (`0.0278`) quanto como percentual (`2.78`) — ambiguidade silenciosa de 100×. `normaliza_yield` **prefere o `trailingAnnualDividendYield`** (sempre fração), depois o cálculo `dividendo ÷ preço`, e só então o campo ambíguo, desambiguado por magnitude. Isso resolve escala e **só** escala.
  2. _Nível_ (razão de ADS e moeda): o Yahoo divide o dividendo da ação **ordinária**, na moeda **local**, pelo preço do **ADS**, em dólar. BP: ADS = 6 ordinárias → ~0,77% em vez de ~4,5%. Shell: ADS = 2 → ~1,6% em vez de ~3,1%. Petrobras: ADS = 2 e dividendo em BRL → ~23% em vez de ~6%. **Esse valor não é rejeitado por faixa nenhuma** (0,77% cabe em qualquer piso razoável: quem não paga dividendo tem yield zero de verdade) e é **estável** dia após dia.
- **Correção de uma afirmação anterior deste arquivo, desmentida pela produção.** Esta seção dizia que a razão de ADR se resolvia pela _ordem das fontes_ — que o `trailingAnnualDividendYield` seria imune porque o Yahoo o calcularia sobre o preço que ele próprio publica. Não é: depois da troca de ordem, BP (0,77%), Shell (~1,6%) e Petrobras (~23–25%) continuaram chegando errados, **pelo próprio `trailingAnnualDividendYield`**, porque todas as fontes do Yahoo partem do mesmo par taxa/preço descasado. O que se viu em produção: BP e PBR **rejeitados todo dia** de 24/11 a 08/12/2026 (variação de +84% e +334% contra valores de julho que nunca avançaram, já que a rejeição não move o valor anterior), enquanto a Shell **passou** — 3,43% → ~1,6% é −53%, abaixo dos 60% — e ficou no arquivo errada, sinalizada só como "ressalva conhecida" do `validate()`.
- **Cruzamento com o caixa pago (`arbitra_yield`).** O dividend yield da fonte é comparado com `yield_de_caixa_pct` = dividendos pagos em 12 meses (DFC, `build_dashboard.calcular_ttm` — a mesma janela do dashboard) ÷ market cap **de hoje**. As duas medidas são independentes e imunes a razão de ADS/moeda no caso do caixa (totais da companhia sobre o market cap da companhia). Régua: `RAZAO_MAX_CRUZAMENTO = 1,35`, a mesma de `build_dashboard.validate` (o teste `test_regua_do_cruzamento_e_a_mesma_do_validate_do_dashboard` trava a igualdade pelo comportamento). Calibrada em dados reais: quem está certo diverge 1,0–1,2× (pago × declarado; a Petrobras chega a ~1,4× porque paga num ano o que declara noutro); descasamento de ADS é sempre ≥ 2×.
  - dentro da régua → vale o yield do Yahoo (é o declarado, o que o investidor vê);
  - fora → o da fonte é **descartado** (`ORIGEM_DESCARTADO`): o campo fica `null` e o descarte vai para `Relatorio.descartes` (ticker, valor da fonte, caixa, razão, `novo`), **não** para `rejeicoes`. `novo = True` quando havia valor no campo (é ele que se esvazia hoje); com o campo já vazio, é o mesmo fenômeno de ontem;
  - fonte dizendo zero com dividendo pago → descartado; fonte sem valor → nada a gravar (o anterior fica);
  - **sem janela de caixa** (algum dos 4 trimestres sem `dividendos_pagos`, zero, ou market cap ausente) → não há com o que cruzar: com valor anterior, segue o caminho antigo (faixa + limite de variação); **sem** valor anterior, o da fonte **não entra** e o descarte é `novo` — o campo vazio não pode virar porta para um 0,77% sem conferência nenhuma (`test_sem_caixa_e_sem_anterior_o_valor_da_fonte_nao_entra`).
- **Por que vazio, e não o caixa (decisão de 12/12/2026).** De 08 a 12/12 a rotina gravava o yield de caixa no lugar do da fonte. Três problemas: (1) a coluna "mercado" passou a misturar duas definições sob o mesmo rótulo — declarado para quatro empresas, pago para três —, exatamente o erro que já tinha tirado o EV/EBITDA do bloco `mercado`; (2) um derivado ficava persistido no arquivo curado, em desacordo com a regra de que derivado nasce no build; (3) o detector de razão de ADR do `validate()` ficou cego: comparava o caixa com ele mesmo. Com o campo vazio, o dashboard mostra "—", o quadro do e-mail e o painel de valuation já usavam o caixa para todas (o radar usa shareholder yield), e o `validate()` volta a pegar qualquer valor descasado que chegue por outro caminho. `test_arquivo_vivo_nao_guarda_yield_de_caixa_no_campo_de_mercado` impede a volta.
- **Valor cruzado não passa pelo limite de variação** (`valida(..., cruzado=True)`). O teste de variação compara com o valor **anterior**, que é justamente o que pode estar errado: a Shell em 1,58% (errado, preso) contra 3,05% (certo) seria +93% e o valor correto seria rejeitado — o congelamento por outro caminho. A **faixa de plausibilidade continua valendo** para o valor da fonte. Dividendo pago absurdo no arquivo (yield de caixa de milhares de %) descarta a fonte como descarte **novo**, que abre o alerta — alguém precisa olhar o `dividendos_pagos` (`test_caixa_absurdo_nao_vira_yield_e_o_descarte_vai_para_o_alerta`).
- **Consequência para a leitura do campo:** `mercado.dividend_yield_pct` é "o yield trailing da fonte, **confirmado** pelo caixa pago (até 35% de diferença); vazio quando a fonte discorda". Hoje é vazio para BP, Shell e Petrobras. Se o Yahoo corrigir a conta, o valor volta sozinho no dia seguinte (dentro da régua, sem `--forcar`; `test_yield_volta_a_ser_critico_e_o_campo_volta_a_ter_valor`). Consumidores leem `caixa ?? mercado` — o vazio só aparece na coluna própria do campo. Não crie a razão de ADS por ticker (`{"BP": 6, ...}`) para "corrigir" a conta do Yahoo: seria inferir a semântica de um payload que não controlamos, e a Petrobras ainda exigiria PTAX.
- **Limites conhecidos, ditos de frente.**
  1. _Corte de dividendo:_ o caixa pago defasa até 3 trimestres, e o yield do Yahoo cai primeiro. Se a razão sair da régua, o campo de mercado fica vazio até a janela girar — e o yield de caixa, que é o que o quadro mostra, fica mais alto que o real nesse intervalo. O descarte chega como **novo** (havia valor antes), então abre o alerta: é a hora de olhar se houve corte.
  2. _Janela incompleta_ (um trimestre promovido sem `dividendos_pagos`): o cruzamento some, o caminho antigo volta, e **BP/PBR voltam a ser rejeitados todo dia**. Se "Exige atenção" reaparecer para `dividend_yield_pct` de um ADR, olhe **primeiro** a janela de caixa (`calcular_ttm(empresa)` devolve `None`?) e complete o `dividendos_pagos` — não rode `--forcar`.
  3. _Ticker novo_ sem 4 trimestres de caixa: o buraco original existe, afirmado em `test_sem_caixa_o_limite_de_variacao_continua_valendo`.
- **`--forcar` nunca é a resposta para yield de ADR.** Ele ignora o limite de variação, não o erro: gravaria 0,77% (BP) e ~23% (Petrobras) no arquivo. Serve para o movimento **real** grande (split já refletido, crash, corte de dividendo).
- **Pontos a refinar com dado de produção** (não afirmados hoje, de propósito): a causa exata em cada ticker (razão de ADS, moeda, ou os dois) é **inferida da aritmética** — razão ≈ 5,9× na BP, ≈ 1,9× na Shell, ≈ 0,27× na Petrobras —, não lida do payload bruto do Yahoo. Se algum dia for preciso saber, grave `trailingAnnualDividendRate`, `trailingAnnualDividendYield` e `currency` no relatório antes de mexer na régua.
- **A Petrobras tem duas leituras legítimas de yield** (o pago nos 12 meses até o último balanço e o de data ex, que em 29/12/2026 davam 6,6% e 12,1%). Não escreva a faixa em texto de tela: "~5% a ~9%" já venceu. O dashboard usa o pago, em todas as empresas, e `proveniencia`/notas explicam. Não "reconcilie" os dois.
- **EV/EBITDA é derivado, não lido da fonte.** O `enterpriseToEbitda` do Yahoo usa outro numerador e outro denominador que os nossos, e as duas definições conviviam sob o **mesmo rótulo** "EV / EBITDA" na tela. Na carga de 08/11/2026 a divergência ia de +6% (XOM, CVX) a −52% (EQNR) e +100% (PBR, cujo 1,78× é incompatível com EV de US$ 180 bi sobre EBITDA de US$ 50 bi). O campo saiu do bloco `mercado` e virou `derivados.ev_ebitda_x`, na mesma base de 12 meses registrada em `base_12m_ebitda` — a mesma do `nd_ebitda_x`, para que alavancagem e valuation nunca usem EBITDAs diferentes sem avisar. `tests/test_contrato_template.py` guarda o arquivo vivo contra a volta silenciosa do campo, porque `reescreve_json` preserva chaves desconhecidas de propósito.

### Validação de fundamentos

- Um trimestre só é promovido se for **mais novo** que o que já está no arquivo — mesmo trimestre devolvido pela fonte não toca nada.
- Coerência entre demonstrações (FCF = FCO + capex, EBITDA ≤ receita, margem batendo com lucro/receita) é checada **além** da faixa por campo: um número plausível no campo errado passa na faixa mas não na identidade contábil. Coerência quebrada descarta a empresa inteira naquele run — meio balanço errado é pior que nenhum.
- **Moeda é checada antes de tudo, e rejeita a empresa inteira.** O arquivo declara "USD (milhões)" e a Petrobras publica em BRL — o lucro do 3T26 saiu como R$ 39,8 bilhões. O perigo é que **nenhuma** das cinco checagens de coerência pega isso: EBITDA ≤ receita, lucro ≤ receita, FCF = FCO + capex, margem = lucro/receita e capex < 0 são todas invariantes a escala, e um balanço inteiro em BRL passa nas cinco. As faixas também não resolviam, por dois motivos: em BRL a receita (~R$ 178 bi), o lucro e o EBITDA cabem nelas, e — pior — campo fora de faixa é **anulado**, não descarta a empresa, então só a dívida líquida estouraria e o trimestre entraria como USD com a dívida nula. `valida_moeda` lê o `financialCurrency` (a moeda das **demonstrações**, diferente de `currency`, que é a da **cotação**) e descarta a empresa inteira, como na incoerência.
- **`valida_escala` é a segunda linha, para quando o metadado some.** Uma guarda que depende de metadado para de guardar em silêncio se a fonte parar de informá-lo — o modo de falha mais perigoso, porque não aparece. A escala não depende de metadado nenhum: compara a receita do trimestre novo com a do curado e rejeita saltos acima de 2,5×. A calibragem saiu da própria série: a maior variação trimestral real é +43% (Petrobras, 1T26→2T26), e a conversão BRL→USD é ~5,3×. Ela também pega troca de unidade e consolidação de aquisição grande — casos em que a rejeição também é o certo, porque pedem curadoria, não promoção automática.
- **O caso que a escala não pega.** O BRL se denuncia pelo tamanho; o EUR não. Uma demonstração em euros erra por ~8%: pequeno demais para qualquer checagem de magnitude, grande o bastante para corromper toda comparação. É por isso que as duas guardas existem, e é esse o cenário de `test_moeda_errada_por_margem_PEQUENA_ainda_assim_descarta` — sem ele, remover o `continue` da guarda de moeda deixava a suíte verde, porque a rejeição por escala do caso BRL mascarava a falta.
- **Fonte primária não é salvo-conduto.** O que sai de `coleta_cvm` passa pelas mesmas guardas que o Yahoo. Em particular, uma conversão esquecida (reais carimbados como "USD") engana `valida_moeda`, que acredita no carimbo — quem barra é `valida_escala`, porque R$ 169 bi sobre US$ 23 bi é um salto de 7×. Está em `test_conversao_ESQUECIDA_morre_na_escala`.
- **Sem PTAX completa, não há conversão.** `ptax.taxas` recusa um trimestre com menos de 55 dias úteis ou cujo último dia esteja a mais de 4 dias do fim. Média de meio trimestre e "fechamento" de três semanas antes produzem números plausíveis e errados; recusar faz a Petrobras simplesmente não ser promovida naquele run.
- **O EBITDA da série deduz _impairment_; o do Yahoo pode não deduzir.** BP, 3T26: a fonte dava 14.086 em novembro e 18.431 em dezembro. O 6-K fecha os dois: LAIR 8.613 + juros 1.120 + D&A 4.353 = 14.086, e a diferença são os 4.345 de _impairment_ e perda na venda de ativos, da DFC. O 3T25 (8.975) segue a mesma conta. O número curado fica. `explica_ebitda` faz essa conferência a cada coleta e avisa quando um trimestre novo entra com a outra definição.
- **O EBITDA da Petrobras é o da Resolução CVM 156** (LAIR − resultado financeiro + D&A), que é o que a companhia divulga. O agregador que alimentava a série antiga soma de volta só a despesa de juros, e por trimestre as duas definições divergiam de −18% a +27%. A série trimestral curada (2T25–2T26) foi rebaseada para a definição da CVM — senão a base de 12 meses misturaria duas a partir do 3T26. O total FY2025 continua do agregador.
- Divergência acima de 5% entre o dado curado e o que a fonte devolve vira aviso no relatório, não bloqueio.

### Escrita no JSON

- `update_market_data.reescreve_json` reescreve o bloco `mercado` de **todas** as empresas a cada execução (por isso precisa reproduzir byte a byte o que não mudou). `update_fundamentals.reescreve_json` só toca os tickers com trimestre novo — uma empresa sem novidade nunca passa por `serializa_bloco`. É por desenho que só o primeiro tem teste de round-trip byte a byte; o segundo não precisa dessa garantia porque simplesmente não lida com dado não tocado.
- Um commit de mercado mexe em ~8 linhas por empresa tocada; um commit de fundamentos (um trimestre, uma empresa) mexe em ~11 linhas. Se um diff desses ficar muito maior, é sinal de reserialização acidental do arquivo inteiro — é exatamente essa regressão que `test_formato_do_arquivo_vivo_suporta_escrita_cirurgica*` guarda, rodando contra o JSON real, não um fixture congelado.

## Frontend (`app/`)

O dashboard tem **duas camadas de apresentação ao mesmo tempo**, de propósito: o
`dashboard_oleo_gas.html` gerado pelo pipeline, que continua no ar, e o app
React em `app/`, que migra as análises uma a uma. Nada sai do ar antes de ter
substituto. Quando o app atingir paridade, a raiz do Pages passa a apontar para
ele e o template sai de cena.

A arquitetura, o stack e as decisões de interface estão em `app/README.md` — que
é o terceiro público desta divisão: quem edita o frontend. Aqui ficam só as
regras que **cruzam a fronteira** entre pipeline e app.

- **Dois arquivos, uma fonte.** `indicadores_oleo_gas.json` é a fonte curada e
  tem **só campos primários**. O app consome o `dashboard_data.json`, que é
  **gerado** por `build_dashboard.py` e carrega os 18 derivados, os eixos do
  radar (`perfil`) e o TTM. O fonte continua sendo o único arquivo editado à
  mão; o enriquecido é artefato, como o HTML e o CSV.

  A alternativa era reimplementar as fórmulas em TypeScript, e duas
  implementações da mesma conta divergem — remover essa duplicação foi o
  trabalho desta semana. `build_dados()` publica o **mesmo dicionário** que
  `build_html()` já injetava no lugar de `__DATA_JSON__`, e há teste
  comparando os dois: se divergirem, o dashboard antigo e o app mostram
  números diferentes para o mesmo indicador.

  **Artefato novo precisa dos três elos.** O gerador (`build_dados` chamado em
  `main`), o `git add` do composite action e a cópia no `deploy.yml`. Eu
  publiquei o `dashboard_data.json` com só um deles e o repositório ficou com
  um artefato que nenhuma rotina regenerava — envelheceria em silêncio
  enquanto HTML e CSV seguiam frescos. `test_main_gera_os_TRES_artefatos`
  existe por causa disso.

- **O app não tem cópia do dado versionada.** Em dev um middleware do Vite
  (`serveDadosDaRaiz`) serve os JSON da raiz em `/data/`, com lista de
  permissão por nome; no deploy o workflow copia os mesmos arquivos para
  `/app/data/`. Nunca versione um segundo JSON dentro de `app/`.

  Antes era `server.proxy` com `bypass`, e estava **quebrado**: proxy
  encaminha para outro servidor, e aqui não há outro — o arquivo está no
  disco. O resultado era `index.html` no lugar do JSON (1.402 bytes) e HTTP
  500 no segundo arquivo. Passou da primeira publicação porque nada testa o
  dev server; se mexer nisso, teste com `curl` de verdade.

- **O app não calcula indicador de negócio.** `build_dashboard.py` segue sendo o
  único ponto que deriva indicador — a regra "um derivado precisa de um
  consumidor" perde o sentido se o consumidor recalcular por conta própria, e
  duas implementações da mesma fórmula divergem. O que o app deriva é
  **leitura**: situar um valor na faixa histórica da própria empresa, escolher
  rótulo, decidir se há pontos suficientes para desenhar linha, e montar a
  ponte de caixa (que é subtração entre campos do mesmo período, não fórmula
  nova).

  A **ponte expõe o resíduo** em vez de fechar a conta na força: a Shell em
  FY2025 tem FCO 42.863 + capex −18.948 = 23.915 contra FCF publicado de
  23.916. Um dólar de arredondamento na fonte, e os outros 13 casos fecham
  exato. Ajustar as barras esconderia a diferença.

- **Cinco abas, e a ordem importa.** Comparativo → Ponte de caixa →
  Eficiência → Valuation → Perfil. O radar vem por último de propósito: é o
  painel mais sujeito a leitura errada, porque a normalização é min-max entre
  as sete e o eixo Valuation pontua múltiplo **baixo** como alto — a Petrobras
  sai com 100 em Rentabilidade, Valuation e Retorno ao acionista, e 0 em
  Solidez. Abrir o dashboard no radar convidaria à conclusão de que ela é a
  melhor empresa do grupo. Painel novo que ranqueia entra depois dos números
  absolutos, não antes.
- **Campo novo no payload = schema Zod antes de tela.** A fronteira de dados do
  app valida com Zod e falha nomeando o campo. Renomear campo no pipeline sem
  mexer no schema derruba o `validate:data` do deploy — isso é o desenho
  funcionando, não um estorvo. Os dois mudam no mesmo commit.
- **Ausência não é zero, do mesmo jeito que no pipeline.** A produção da Equinor
  pode faltar; onde falta, indicador por barril aparece ausente. O fail-safe por
  campo do lado Python não serve para nada se a tela preencher o buraco com 0.
- **Gráficos em SVG, não `<canvas>`.** O template atual desenha 65 `<canvas>`
  via Chart.js, e `<canvas>` é opaco para leitor de tela — foi o motivo
  principal da reescrita. Gráfico novo no app usa Recharts e vem com tabela
  equivalente; introduzir `<canvas>` reintroduz o defeito que motivou tudo isto.
- **Dois gates, não um.** `ci.yml` cobre o Python (ruff bloqueante + pytest);
  `deploy.yml` cobre o app (typecheck, lint, format:check, testes, build,
  validate:data) e só publica se tudo passar. Nenhum dos dois é informativo.
- **Arquivo que depende de arquivo vai no MESMO commit.** Publiquei o Passo 3
  em oito commits e colhi **oito runs vermelhas seguidas** (#19 a #26): cada
  estado intermediário tinha `Cannot find module`, porque o importador entrou
  antes do importado. Nenhuma derrubou o site — `deploy-pages` só ativa em
  caso de sucesso, então o deploy anterior continuou servindo — mas eram oito
  vermelhos evitáveis.

  O `deploy.yml` passou a separar a concorrência **por job**: o `build` usa
  `cancel-in-progress: true`, porque numa sequência de pushes só o último
  commit importa para o que vai ao ar; o `deploy` nunca cancela, porque
  interromper a ativação do Pages deixa o site servindo meio deploy. Isso
  reduz o ruído, mas **não torna verde um commit quebrado**: se o último push
  estiver quebrado, ele reprova — e deve.

- **A publicação por branch está desligada.** O Pages serve da origem "GitHub
  Actions", então **nada vai ao ar sem passar pelo `deploy.yml`** — inclusive o
  HTML do pipeline, que o workflow copia para a raiz do artefato. Ao mexer no
  passo "Monta o site", lembre que remover essa cópia derruba o dashboard atual.

## Workflows

| arquivo | o que faz | quando roda | escreve no repo |
|---|---|---|---|
| `ci.yml` | lint e testes | push, pull request | não (`contents: read`) |
| `atualiza-mercado.yml` | preços e câmbio | `37 22 * * 1-5` (19h37 BRT, dia útil — na prática, horas depois: ver abaixo); manual | **sim** |
| `atualiza-fundamentos.yml` | fundamentos trimestrais | `0 7 5 * *` (dia 5 de cada mês, 04h BRT); manual | **sim** |
| `build-dashboard.yml` | regenera o HTML e o CSV | push em `indicadores_oleo_gas.json`, `dashboard_template.html` e afins | **sim** |
| `deploy.yml` | publica no GitHub Pages | push; `workflow_run`; manual | não (publica no Pages) |
| `sincronizar-convencoes.yml` | traz o `CONVENCOES-COMUNS.md` canônico | `17 8 * * 1`; manual | **sim** (via PR) |

Quatro dos seis commitam no repositório, e três deles disparam uns aos outros:
`atualiza-mercado` e `atualiza-fundamentos` escrevem o JSON, o push do JSON
aciona `build-dashboard`, e o `deploy` reage por `workflow_run`. Ao mexer em
gatilho, desenhe a cadeia inteira antes — é onde um laço nasce.

**O cron do mercado atrasa horas, não minutos.** De 21/11 a 12/12/2026 as cargas
agendadas para 22:00 UTC gravaram entre 02:58 e 13:23 UTC do dia seguinte — e
uma, em 02/12, às 17:15 UTC (12h15 em Nova York, com o pregão aberto): preço
intradiário gravado e enviado como "fechamento". Duas defesas, nenhuma
suficiente sozinha:
- o cron saiu da hora cheia (`37 22`), o pico de fila do GitHub — mitiga;
- `calendario_nyse.pregao_aberto` recusa a carga entre a abertura (9h30) e o
  fechamento + 15 min de Nova York **num dia de pregão** — 16h15, ou 13h15 nos
  dias de fechamento antecipado; horário de verão via `zoneinfo`. Nada é
  consultado nem gravado, o relatório sai com `adiado` e o workflow **não manda
  e-mail**. `--intradiario` existe para quem quiser o preço do momento de
  propósito; o workflow nunca o usa.

**Rate limit do crumb do Yahoo também derruba o cron, e não é só atraso de fila.** Entre runs recentes do `atualiza-mercado.yml`, #105 a #109, #117, #120 e #121 falharam com `HTTP Error 401: Invalid Crumb` nos sete tickers de uma vez, precedido por `Crumb fetch rate-limited (HTTP 429)` — o Yahoo limitou a negociação do crumb antes de qualquer ticker ser consultado. Runs OK intercalados com os vermelhos (ex.: #118/#119 entre #117 e #120) apontam para bloqueio por IP do pool de runners do GitHub Actions, variável por execução, não para taxa de pedido deste script (são só 7 tickers). `busca_cotacoes` tenta a consulta inteira mais duas vezes, com espera, antes de devolver vazio — mas isso só ajuda na fatia dos casos em que o 429 é transitório o bastante para passar minutos depois NO MESMO runner; quando o bloqueio é por IP, a espera não muda o IP e as tentativas extras só adiam a mesma falha. Reexecução manual (já era a prática: ver runs "Manually run" na mesma janela) continua sendo o jeito real de recuperar um dia perdido.

**O crumb não é só questão de IP (medido em 02/01/2027).** Na mesma máquina e no mesmo minuto, o Yahoo negou o crumb (HTTP 429, e `.info` com 401) ao robô identificado, antes e depois de o conceder ao `yfinance` padrão, que imita o Chrome. Preço, proventos e demonstrações trimestrais saem **sem** crumb para o robô identificado. Consequência: `update_market_data.py` é a única coleta deste repositório que ainda depende da imitação embutida na biblioteca, contra a regra "O coletor diz quem é" das convenções. A saída é deixar `.info`: preço do `chart`, ações do último balanço e lucro de 12 meses do próprio arquivo. Muda a definição do P/E (de 2% a 5% menor) e do market cap (Shell +1,9%, Total +1,3%), por isso espera a decisão do dono. Não use `.info` em código novo.

**Calendário da NYSE (`calendario_nyse.py`, 12/2026).** Por regras de
observância, não por lista de datas que venceria em silêncio: fim de semana
desloca (sábado → sexta, domingo → segunda), **exceto Ano-Novo no sábado, que
não é observado** (31/12 tem pregão); Sexta-feira Santa pela Páscoa gregoriana;
Juneteenth desde 2022; fechamento às 13h em 3/7, no dia seguinte ao Thanksgiving
e em 24/12, quando são dia de pregão. As regras reproduzem **data por data** a
tabela oficial de 2026–2028 (nyse.com/trade/hours-calendars, consultada em
12/12/2026), que `tests/test_calendario_nyse.py` guarda — quando a NYSE publicar
um ano novo, acrescente-o ao teste antes de confiar na regra. Fechamento
extraordinário (luto nacional, clima) não sai de regra: entra à mão em
`FECHAMENTOS_EXTRAORDINARIOS` (hoje, 09/01/2025). Faltando, o custo é uma carga
repetida, não um preço errado. Sem `exchange_calendars`/`pandas_market_calendars`
de propósito: mesma limitação para o extraordinário, com pandas de requisito.

O calendário responde também **de que pregão é o preço**
(`ultimo_pregao_encerrado`): sábado de manhã → sexta; segunda antes da abertura
→ sexta; noite de feriado → véspera. Três consumidores:
- `referencia.pregao_mercado` no JSON e a nota "snapshot de mercado em …" levam
  a data do **pregão**; `atualizado_em` continua sendo a data em que o arquivo
  mudou, no fuso de Brasília (`BRASILIA`; o runner roda em UTC). Até 12/12/2026 a nota dizia "snapshot de 12/12" para o fechamento de 11/12;
- o commit diz `dados: atualiza mercado (fechamento de DD/MM/AAAA)` e o título
  do e-mail, "no fechamento de sexta-feira, 11/12/2026";
- **sem pregão novo, sem carga**: se o último pregão encerrado já é o
  `pregao_mercado` gravado (feriado, cron repetido depois do mesmo sino), a
  rotina não consulta, não grava e não manda e-mail (`adiado`, motivo "sem
  pregão novo"). Disparo manual passa `--mesmo-pregao` e carrega assim mesmo.
  Carga sem nenhuma mudança ("Nada a escrever") não grava `pregao_mercado`, e a
  seguinte repete a consulta — inofensivo, e raro.
- Os testes de `main` fixam o relógio (`_agora`, fixture `_mercado_fechado`):
  sem isso a suíte passaria ou falharia conforme a hora do CI.

**Action de terceiro é fixada por SHA de commit** (`tests/test_workflows.py`
cobra). A de e-mail recebe a senha SMTP; uma tag é mutável. Em 12/12/2026 subiu
de v6 (Node 20, aviso em toda execução) para v24 (`node24`), e o `from` passou a
levar o endereço (`Nome <${{ secrets.MAIL_USERNAME }}>`): só o nome dependia de
o Gmail reescrever o remetente. Ao atualizar, leia as notas das versões no meio
— entre v6 e v24 houve troca de `HTTP_PROXY` por `SMTP_PROXY` (v20) e mudanças
em STARTTLS e porta padrão (v21, v23); usamos 465 com `secure: true`, explícito.

## Ao mexer no código

- `pytest` roda a suíte inteira (ver `pyproject.toml` — `testpaths = ["tests"]`, já com `-q`, e `pythonpath = ["."]`, que dispensa `sys.path.insert` em cada arquivo de teste). Cinco arquivos ainda carregam a linha por inércia; ela é inofensiva e sai quando o arquivo for tocado por outro motivo — reescrever um arquivo de teste inteiro só para apagá-la é risco de transcrição sem retorno, sobretudo em `test_update_fundamentals.py`, que guarda números conferidos balanço por balanço. Instale `requirements-dev.txt` (+ `requirements-market.txt` se for tocar nas rotinas de coleta). Testes de fundamentos usam `pytest.importorskip("pandas")` em alguns arquivos para não dar falso-verde quando a dependência falta — `tests/test_update_fundamentals_reescrita.py` é deliberadamente livre de pandas, para cobrir a reescrita mesmo sem essa dependência no ambiente.
- `ruff check .` é **bloqueante** no `ci.yml`, e está em zero. Um gate que vive vermelho é um gate que todo mundo aprende a ignorar — foi por isso que ele deixou de ser informativo. Os avisos que restavam nas rotinas de coleta estão em `[tool.ruff.lint.per-file-ignores]`, nomeados arquivo por arquivo e regra por regra: dívida **localizada e fechável**, não um `ignore` global que esconderia a mesma classe de problema em código novo. Ao mexer num desses arquivos, limpe a regra e apague a linha do `pyproject.toml` — foi o que se fez com `build_email.py` e `update_market_data.py` ao introduzir o cruzamento do yield (08/12/2026); resta `update_fundamentals.py` (mais a ordem de imports de um arquivo de teste). `ruff format --check .` segue informativo: adotar o formatter reescreveria 11 arquivos cuja formatação compacta é deliberada (ver a linha do CSV em `build_dashboard.py`), e isso é uma decisão em aberto, não dívida a pagar num PR de conteúdo. `UP017` está em `ignore` com motivo: `datetime.UTC` exige 3.11+ e travaria a suíte em ambientes 3.10 por uma troca cosmética. O **pino do ruff sobe quando alguém confere**, não quando o Dependabot pede: `0.17.8` entrou em 20/12/2026 depois de `ruff check .` devolver *All checks passed!* contra este repositório, e é essa a conferência que o PR do bump precisa mostrar — subir o pino às cegas é transformar o gate bloqueante em roleta.
- Todo defeito corrigido ganha um teste que nomeia o defeito (ver histórico de `tests/` — cada guard de regressão tem uma frase dizendo qual bug ele impede de voltar).
- **`cond && '' || X` em expressão do Actions devolve sempre X.** A string vazia é falsa, então `inputs.dry_run && '' || 'dados: ...'` nunca devolvia vazio e a simulação sempre passava mensagem de commit ao gate. Viveu escondido porque o dry-run não escrevia arquivo ("Nada mudou"); quando o passo de PTAX passou a escrever antes, uma simulação comitou 95 linhas na `main` (15/11/2026 — o conteúdo estava certo, o contrato não). A forma correta é `inputs.dry_run != true && '...' || ''`, e `tests/test_workflows.py` proíbe a antiga em qualquer workflow. Lição mais geral: um dry-run só é testado de verdade quando existe algo que ele poderia escrever.
- **O contrato template↔payload tem teste próprio.** `tests/test_contrato_template.py` resolve cada getter de `METRICAS` contra o payload real. Existe porque um campo foi removido de `build_dashboard.py` e a entrada ficou no template apontando para `p.derivados.<campo>` inexistente: a suíte passou com 193 testes verdes e o dashboard publicado exibiu uma coluna de travessões para as sete empresas. Os testes de build conferiam o payload, os de a11y conferiam a injeção, e o contrato entre os dois não era de ninguém. Indicador novo ou removido mexe em **dois** arquivos; este teste é quem cobra o segundo.
- **Um arquivo de teste por assunto, não por episódio.** `tests/test_ajustes_auditoria.py` era nomeado pelo evento que o criou e acabou cobrindo `build_dashboard`, `update_fundamentals` e `update_market` ao mesmo tempo, com seis testes que duplicavam cobertura existente (`dias_do_trimestre` em dois arquivos, o fallback de produção em três). Teste novo vai para o arquivo do módulo que ele testa.
- Antes de commitar uma edição manual em `indicadores_oleo_gas.json`: rode `build_dashboard.py` (confere os avisos de validação impressos), depois `pytest -q`. Nunca edite `dashboard_oleo_gas.html` ou `indicadores_oleo_gas.csv` diretamente — a próxima execução automática sobrescreve.
- Mudança nas duas rotinas de escrita (`update_market_data.py`, `update_fundamentals.py`) que repita lógica de "achar ticker" / "serializar bloco" / "sincronizar data" pertence a `escrita_cirurgica.py`, não a uma cópia local.

## Convenções comuns a todos os pipelines

@CONVENCOES-COMUNS.md

Esse arquivo é uma cópia sincronizada de
https://github.com/jmagomez/convencoes-claude. Não edite a cópia daqui: a
próxima sincronização a sobrescreve sem avisar. Mude a fonte, e o workflow
"Sincronizar convenções" traz a mudança de volta.
