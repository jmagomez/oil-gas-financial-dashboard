#!/usr/bin/env python3
"""
Gera dashboard_oleo_gas.html a partir de:
  - dashboard_template.html   (esqueleto estático + placeholder __DATA_JSON__)
  - indicadores_oleo_gas.json (dados primários — fonte única de verdade)

Uso:
    python3 build_dashboard.py

O script:
  1. carrega o JSON primário;
  2. calcula uma camada de INDICADORES DERIVADOS (margem EBITDA, ND/EBITDA,
     conversão de FCF, capex/FCO, receita e EBITDA por boe, EV, EV por boe/d,
     FCF yield, cobertura de dividendos pelo FCF, run-rate trimestral e scores
     normalizados de perfil) — cálculo feito UMA única vez, aqui, para que
     dashboard e CSV nunca divirjam;
  3. valida sanidade dos números;
  4. injeta o payload enriquecido no template e grava o HTML;
  5. regenera o CSV, agora incluindo as colunas derivadas.

Nenhum indicador derivado é escrito de volta no JSON primário: ele continua
contendo apenas dados de fonte.
"""
import calendar
import csv
import json
import re
import sys
from pathlib import Path

import brent

BASE = Path(__file__).resolve().parent
JSON_PATH = BASE / "indicadores_oleo_gas.json"
TEMPLATE_PATH = BASE / "dashboard_template.html"
HTML_OUT_PATH = BASE / "dashboard_oleo_gas.html"
CSV_OUT_PATH = BASE / "indicadores_oleo_gas.csv"
DADOS_OUT_PATH = BASE / "dashboard_data.json"

# Dias por período, usados nos indicadores "por boe".
# O trimestre é derivado do rótulo (ver `dias_do_trimestre`): Q1 tem 90 dias
# (91 em ano bissexto), Q2 91, Q3 e Q4 92. Um valor fixo de 90 distorceria
# receita/EBITDA por boe em ~2% assim que o período virasse Q2 ou Q3.
DIAS_PERIODO = {"anual": 365, "q_recente": 90}
# Fator de anualização das métricas de fluxo.
FATOR_ANUAL = {"anual": 1, "q_recente": 4}


def dias_do_trimestre(rotulo: str) -> int:
    """Dias corridos do trimestre a partir do rótulo.

    Aceita as duas formas que o arquivo usa: "Q1 2026" em q_recente.trimestre
    e "2026-Q1" em historico.periodo. Sem isso os indicadores por boe do
    histórico cairiam no padrão de 90 dias e sairiam até 2% errados.
    """
    texto = str(rotulo or "")
    m = re.search(r"Q([1-4])\s*(\d{4})", texto) or re.search(r"(?<!\d)(\d{4})-Q([1-4])", texto)
    if not m:
        return DIAS_PERIODO["q_recente"]
    a, b = m.group(1), m.group(2)
    tri, ano = (int(a), int(b)) if len(a) == 1 else (int(b), int(a))
    meses = range(3 * tri - 2, 3 * tri + 1)
    return sum(calendar.monthrange(ano, mes)[1] for mes in meses)


def ordem_trimestre(rotulo: str) -> tuple[int, int]:
    """Chave cronologica de "Q3 2026". Ordenar o TEXTO poe "Q1 2027" antes de "Q3 2026"."""
    m = re.fullmatch(r"Q([1-4]) (\d{4})", str(rotulo or "").strip())
    if not m:
        raise ValueError(f"rotulo de trimestre inesperado: {rotulo!r}")
    return int(m.group(2)), int(m.group(1))


def trimestres_recentes(empresas) -> dict:
    """O "trimestre mais recente" do payload, derivado das empresas -- nunca armazenado.

    POR QUE ISTO EXISTE. O trimestre e um atributo de CADA empresa
    (`q_recente.trimestre`), nao do conjunto: as sete divulgam em datas
    diferentes, e a Petrobras ainda entra dias depois, quando o portal da CVM e
    regenerado. Ate aqui o dashboard tinha duas fontes erradas para esse rotulo:

    * o template usava `empresas[0].q_recente.trimestre` -- o trimestre da XOM,
      so por ela ser a primeira da lista -- no cabecalho, no botao de periodo,
      nos titulos dos graficos e na coluna `periodo` de TODA linha do CSV;
    * o rodape e o e-mail liam `referencia.periodo_trimestral`, que
      `update_fundamentals` sobrescrevia com o trimestre de quem acabara de ser
      promovido: XOM no 4T26 e o arquivo passava a dizer Q4 2026 para as sete.

    Os dois acertavam enquanto as sete estavam no mesmo trimestre, que e
    justamente quando o rotulo menos importa. Errariam na temporada de
    balancos, e no sentido que mais engana: o rotulo do lider aplicado aos
    atrasados.

    `uniforme` e o que os consumidores devem consultar antes de escrever um
    trimestre unico. `distintos` sai em ordem CRONOLOGICA.
    """
    por_empresa = {e["ticker"]: e["q_recente"]["trimestre"] for e in empresas}
    distintos = sorted(set(por_empresa.values()), key=ordem_trimestre)
    contagem = {t: sorted(k for k, v in por_empresa.items() if v == t) for t in distintos}
    return {
        "por_empresa": por_empresa,
        "distintos": distintos,
        "empresas_por_trimestre": contagem,
        "uniforme": len(distintos) == 1,
        "mais_recente": distintos[-1] if distintos else None,
        "mais_antigo": distintos[0] if distintos else None,
    }


def descreve_trimestres(tr: dict) -> str:
    """Frase para texto corrido (e-mail, rodape). Nunca afirma um trimestre unico que nao existe."""
    if tr["uniforme"]:
        return tr["distintos"][0]
    partes = [f"{t} ({', '.join(tr['empresas_por_trimestre'][t])})" for t in reversed(tr["distintos"])]
    return "trimestre mais recente de cada empresa: " + "; ".join(partes)


def rotulo_ano(empresa) -> str:
    """Rotulo FY2025 a partir de `anual.ano` -- o ano e da empresa, como o trimestre."""
    return f"FY{empresa['anual']['ano']}"


def anos_fiscais(empresas) -> dict:
    """O ano fiscal do payload, derivado das empresas -- nunca armazenado.

    Mesmo desenho de `trimestres_recentes` e pelo mesmo motivo. O ano estava
    escrito em ~40 lugares (a chave `fy2025` no JSON, no schema do app, no
    template, no e-mail e no CSV, e o texto de periodo anual em `referencia`). Em
    fevereiro de 2027 a primeira empresa a fechar o FY2026 teria de ir para uma
    chave nova que nenhum consumidor conhece, ou ficar parada no FY2025 com o
    rotulo certo e o dado velho. Agora a chave e `anual`, o ano vai dentro
    (`anual.ano`) e cada consumidor rotula pela empresa.
    """
    por_empresa = {e["ticker"]: e["anual"]["ano"] for e in empresas}
    distintos = sorted(set(por_empresa.values()))
    return {
        "por_empresa": por_empresa,
        "distintos": distintos,
        "empresas_por_ano": {a: sorted(k for k, v in por_empresa.items() if v == a) for a in distintos},
        "uniforme": len(distintos) == 1,
        "mais_recente": distintos[-1] if distintos else None,
    }


def ano_fiscal_defasado(empresa) -> bool:
    """O ano fiscal ja deveria ter virado: ha o 4T do ano seguinte e o bloco anual nao o tem.

    `update_fundamentals.promove_ano_fiscal` vira o ano sozinho quando o 4T
    chega e os quatro trimestres estao no arquivo. Se mesmo assim o bloco ficou
    para tras (trimestre faltando no historico, por exemplo), o build avisa em
    vez de comparar o trimestre de 2027 com o ano de 2025 calado.
    """
    ano_q, tri = ordem_trimestre(empresa["q_recente"]["trimestre"])
    ultimo_fechado = ano_q if tri == 4 else ano_q - 1
    return ultimo_fechado > empresa["anual"]["ano"]


def dias_do_ano(rotulo: str) -> int:
    m = re.search(r"(\d{4})", str(rotulo or ""))
    return 366 if (m and calendar.isleap(int(m.group(1)))) else 365


CSV_HEADER = [
    "ticker", "nome", "pais", "periodo",
    "receita_musd", "lucro_liquido_musd", "ebitda_musd", "margem_liquida_pct",
    "margem_liquida_fonte_pct",
    "fco_musd", "fcf_musd", "capex_musd", "divida_liquida_musd",
    "divida_patrimonio_pct", "roe_pct", "roa_pct", "producao_kboed",
    "market_cap_musd", "pe", "dividend_yield_pct", "preco_acao_usd",
    # --- derivados ---
    "margem_ebitda_pct", "nd_ebitda_x", "conversao_fcf_pct", "capex_fco_pct",
    "receita_por_boe_usd", "ebitda_por_boe_usd", "ev_musd", "ev_ebitda_x", "ev_por_boed_usd",
    "fcf_yield_pct", "cobertura_dividendo_x",
    "dividend_yield_caixa_pct", "shareholder_yield_pct", "distribuicao_fco_pct",
    "concentracao_recompras_pct", "brent_medio_usd", "preco_realizado_liquidos_usd", "captura_brent_pct",
    # Sinaliza que a produção da linha é proxy do trimestre, e não do período.
    "producao_proxy",
    # Produção de OUTRO trimestre: existe, mas não é a do período da linha.
    "producao_defasada",
]


# --------------------------------------------------------------------------- #
# Helpers numéricos tolerantes a None / zero
# --------------------------------------------------------------------------- #
def div(a, b):
    """Divisão segura: None se algum operando faltar ou o denominador for zero."""
    if a is None or b is None or b == 0:
        return None
    return a / b


def pct(a, b):
    r = div(a, b)
    return None if r is None else r * 100.0


def arred(v, casas=2):
    return None if v is None else round(v, casas)


# --------------------------------------------------------------------------- #
# Camada de indicadores derivados
# --------------------------------------------------------------------------- #
# Campos de FLUXO: somam ao longo dos trimestres. Estoque (divida, patrimonio)
# nao entra -- somar saldo de balanco nao significa nada.
CAMPOS_FLUXO_TTM = [
    "receita", "lucro_liquido", "ebitda",
    "fluxo_caixa_operacional", "fcf", "capex",
    # Remuneracao ao acionista em caixa (DFC). Ver update_fundamentals.CAMPOS_DISTRIBUICAO.
    "dividendos_pagos", "recompras",
]


def _indice_trimestre(rotulo):
    """"Q3 2026" ou "2026-Q3" -> numero de ordem do trimestre; None se nao for rotulo de trimestre."""
    texto = str(rotulo or "").strip()
    m = re.fullmatch(r"(\d{4})-Q([1-4])", texto)
    if m:
        return int(m.group(1)) * 4 + int(m.group(2))
    m = re.fullmatch(r"Q([1-4]) (\d{4})", texto)
    return int(m.group(2)) * 4 + int(m.group(1)) if m else None


def _sao_consecutivos(rotulos):
    """Quatro trimestres so somam 12 meses se um vier logo depois do outro."""
    indices = [_indice_trimestre(r) for r in rotulos]
    return None not in indices and all(b - a == 1 for a, b in zip(indices, indices[1:], strict=False))


def calcular_ttm(empresa):
    """Soma dos ultimos 4 trimestres. None se a janela nao estiver completa.

    Substitui a anualizacao x4 nos indicadores que dividem um fluxo por um
    estoque ou por market cap. Multiplicar UM trimestre por 4 extrapola o
    trimestre para o ano inteiro; num setor onde o resultado acompanha o preco
    da commodity, isso distorce muito. Medido nos dados do 2T26 (trimestre de
    pico): FCF yield x4 superestimava entre 54% e 176%, e ND/EBITDA x4
    subestimava a alavancagem entre 8% e 40%.

    Nao inventa: se faltar um trimestre da janela, devolve None e quem consome
    volta para o fallback explicito.
    """
    hist = empresa.get("historico") or []
    janela = hist[-3:] + [empresa["q_recente"]]
    rotulos = [h.get("periodo") for h in hist[-3:]] + [empresa["q_recente"].get("trimestre")]
    # Contar quatro linhas nao basta: sem o 2T26 na serie, a soma ia do 3T25 ao 3T26
    # pulando um trimestre e saia com o rotulo de 12 meses.
    if len(janela) < 4 or not _sao_consecutivos(rotulos):
        return None
    out = {}
    for campo in CAMPOS_FLUXO_TTM:
        vals = [x.get(campo) for x in janela]
        out[campo] = None if any(v is None for v in vals) else sum(vals)
    # Producao e uma taxa (por dia), nao um fluxo acumulavel: media, nao soma.
    prods = [x.get("producao_kboed") for x in janela]
    out["producao_kboed"] = None if any(p is None for p in prods) else sum(prods) / 4
    out["janela"] = rotulos
    # Maior trimestre de recompra da janela: e o que diz se o shareholder yield
    # de 12 meses se repete ou e um pico (ver `concentracao_recompras_pct`).
    recs = [x.get("recompras") for x in janela]
    out["recompras_maior_trimestre"] = None if any(r is None for r in recs) else max(recs)
    return out


def saldo_nao_controladores(empresa, period_key):
    """Saldo de nao controladores do periodo; no ano fiscal, o do 4T daquele ano."""
    if period_key == "q_recente":
        return empresa["q_recente"].get("nao_controladores")
    v = empresa["anual"].get("nao_controladores")
    if v is not None:
        return v
    alvo = f"{empresa['anual']['ano']}-Q4"
    return next(
        (h.get("nao_controladores") for h in (empresa.get("historico") or []) if h.get("periodo") == alvo),
        None,
    )


def _producao_usada(empresa, period_key):
    """Producao que entra nos indicadores por boe, e de onde ela veio."""
    p = empresa[period_key]
    # Produção: se o período não tiver produção informada, usa a do trimestre
    # mais recente como proxy (caso Equinor FY2025) e sinaliza.
    prod = p.get("producao_kboed")
    prod_proxy = False
    if prod is None:
        prod = empresa["q_recente"].get("producao_kboed")
        prod_proxy = prod is not None

    # De QUE trimestre e a producao que entrou no denominador.
    #
    # `producao_proxy` acima responde outra pergunta -- "faltou produção neste
    # periodo?" -- e por isso nao cobre o caso que motivou este campo: a
    # producao EXISTE, so nao e do trimestre.
    #
    # Como isso acontece: `producao_kboed` nao sai de demonstracao financeira,
    # entao `update_fundamentals.py` nao a deriva. Ao promover um trimestre
    # novo ele CARREGA a producao do anterior e registra a origem em
    # `proveniencia.producao_kboed.trimestre_do_dado`. Ate aqui, correto e
    # honesto. O problema era que esse registro nao tinha nenhum leitor: em
    # 13/11/2026 as SETE empresas carregavam producao do 2T26, quatro delas ja
    # com fundamentos do 3T26, e o dashboard exibia US$/boe com cara de preciso.
    #
    # Fica so no trimestre: no bloco anual a producao e anual por definicao.
    prod_periodo = None
    prod_defasada = False
    if period_key == "q_recente" and prod is not None and not prod_proxy:
        prod_periodo = (
            (empresa.get("proveniencia") or {}).get("producao_kboed") or {}
        ).get("trimestre_do_dado")
        prod_defasada = bool(prod_periodo) and prod_periodo != p.get("trimestre")
    return {"valor": prod, "proxy": prod_proxy, "periodo": prod_periodo, "defasada": prod_defasada}


def _base_12_meses(p, period_key, ttm):
    """(ebitda, base, fcf, base) em 12 meses.

    TTM quando disponivel; x4 so como fallback explicito, e o campo `base_12m`
    registra qual foi usada para o leitor saber.
    """
    fator = FATOR_ANUAL[period_key]
    sem_ttm = "x4" if period_key == "q_recente" else "fy"
    ebitda, fcf = p.get("ebitda"), p.get("fcf")
    if ttm and ttm.get("ebitda") is not None:
        ebitda_anual, base_ebitda = ttm["ebitda"], "ttm"
    else:
        ebitda_anual = None if ebitda is None else ebitda * fator
        base_ebitda = sem_ttm
    if ttm and ttm.get("fcf") is not None:
        fcf_anual, base_fcf = ttm["fcf"], "ttm"
    else:
        fcf_anual = None if fcf is None else fcf * fator
        base_fcf = sem_ttm
    return ebitda_anual, base_ebitda, fcf_anual, base_fcf


def _distribuicao_12_meses(ttm):
    """Dividendos e recompras pagos na janela TTM; tudo None sem ela."""
    # Remuneracao ao acionista EM CAIXA, nos 12 meses (so no trimestre, e so
    # com a janela TTM completa). Totais da companhia sobre o market cap da
    # companhia: nao ha razao de ADR na conta -- ao contrario do dividend yield
    # de mercado, que na Shell vinha 2x menor (dividendo por ordinaria sobre o
    # preco do ADS, que vale duas). Ver update_fundamentals.CAMPOS_DISTRIBUICAO.
    div_12m = rec_12m = dist_12m = None
    if ttm:
        div_12m = ttm.get("dividendos_pagos")
        rec_12m = ttm.get("recompras")
        if div_12m is not None and rec_12m is not None:
            dist_12m = div_12m + rec_12m
    fco_12m = ttm.get("fluxo_caixa_operacional") if ttm else None
    # Quanto das recompras de 12 meses saiu num trimestre so. Na Equinor, a
    # recompra da fatia do Estado noruegues (aprovada na assembleia de maio)
    # sai de uma vez: na serie do Yahoo, 4.712 no 3T25 e 3.137 no 3T26, contra
    # 83 a 389 nos outros trimestres. O TTM e a medida certa -- tem exatamente um
    # resgate do Estado por janela --, mas o leitor precisa saber que o yield de
    # 12 meses NAO se repete trimestre a trimestre.
    concentracao = None
    if ttm and rec_12m and ttm.get("recompras_maior_trimestre") is not None:
        concentracao = ttm["recompras_maior_trimestre"] / rec_12m * 100.0
    return {
        "dividendos": div_12m,
        "recompras": rec_12m,
        "total": dist_12m,
        "fco": fco_12m,
        "concentracao_recompras": concentracao,
    }


def _dividendo_de_referencia(div_12m, market_cap, dividend_yield_pct):
    """(dividendo anual, base) para a cobertura."""
    # Base do dividendo para a cobertura: o PAGO quando existe; senao a
    # estimativa market cap x yield de mercado -- e o payload diz qual foi.
    if div_12m is not None:
        dividendos, base_dividendo = div_12m, "caixa_12m"
    else:
        # Yield vazio (descartado por `arbitra_yield`) nao e yield zero: o payload
        # publicava dividendo estimado de US$ 0 no ano fiscal de Shell, BP e Petrobras.
        sem_base = market_cap is None or dividend_yield_pct is None
        dividendos = None if sem_base else market_cap * dividend_yield_pct / 100.0
        base_dividendo = "estimado_yield_mercado"
    return dividendos, base_dividendo


def preco_lucro(market_cap, ttm):
    """P/E: market cap / lucro dos controladores em 12 meses. None sem janela ou com prejuizo.

    Derivado, como o EV/EBITDA. Ate 01/2027 vinha pronto do Yahoo, por um caminho que so
    atende quem imita navegador, e usava um lucro por acao diluido que nao esta no arquivo.
    Medido com os precos de 31/12/2026, o daqui sai de 2% a 5% menor.
    """
    lucro = ttm.get("lucro_liquido") if ttm else None
    return arred(div(market_cap, lucro)) if lucro and lucro > 0 else None


def derivar_periodo(empresa, period_key, ttm=None):
    """Indicadores derivados de um período (anual ou q_recente).

    No trimestre, os indicadores que dividem fluxo por estoque ou por market cap
    (ND/EBITDA, FCF yield, cobertura de dividendo) usam o TTM quando ele existe
    -- ver `calcular_ttm`. O ano fiscal ja e um periodo de 12 meses e nao
    precisa de ajuste.
    """
    p = empresa[period_key]
    m = empresa["mercado"]
    if period_key == "q_recente":
        dias = dias_do_trimestre(p.get("trimestre"))
    else:
        dias = dias_do_ano(str(p["ano"]))

    receita = p.get("receita")
    ebitda = p.get("ebitda")
    fcf = p.get("fcf")
    fco = p.get("fluxo_caixa_operacional")
    capex = p.get("capex")
    nd = p.get("divida_liquida")
    market_cap = m.get("market_cap")

    prod = _producao_usada(empresa, period_key)

    # So o trimestre usa a janela movel; o ano fiscal ja tem 12 meses.
    ttm = ttm if period_key == "q_recente" else None
    ebitda_anual, base_ebitda, fcf_anual, base_fcf = _base_12_meses(p, period_key, ttm)

    # Barris de óleo equivalente no período (mil boe/d -> boe totais).
    boe_periodo = None if prod["valor"] is None else prod["valor"] * 1000.0 * dias
    # Barris/dia (para EV por boe/d).
    boed = None if prod["valor"] is None else prod["valor"] * 1000.0

    # EV = market cap + divida liquida + nao controladores. O EBITDA e
    # consolidado a 100%: sem a fatia dos minoritarios no numerador, o multiplo
    # subestima quem tem subsidiaria relevante com socio -- na BP, US$ 17,4 bi
    # (16% do market cap) em 30/09/2026. No ano fiscal o saldo e o do 4T.
    nci = saldo_nao_controladores(empresa, period_key)
    ev = None if (market_cap is None or nd is None) else market_cap + nd + (nci or 0)
    dist = _distribuicao_12_meses(ttm)
    # Brent medio do MESMO periodo do dado: o trimestre da empresa, ou o ano.
    preco_brent = (
        brent.media_trimestre(p.get("trimestre")) if period_key == "q_recente" else brent.media_ano(p["ano"])
    )

    dividendos, base_dividendo = _dividendo_de_referencia(
        dist["dividendos"], market_cap, m.get("dividend_yield_pct")
    )

    return {
        # Margem líquida recalculada a partir dos campos primários. Ver
        # `consolidar_margem` para o porquê de ela substituir a da fonte.
        "margem_liquida_calc_pct": arred(pct(p.get("lucro_liquido"), receita)),
        "margem_ebitda_pct": arred(pct(ebitda, receita)),
        # Qual base de 12 meses alimentou os ratios: "ttm", "x4" ou "fy".
        "base_12m_ebitda": base_ebitda,
        "base_12m_fcf": base_fcf,
        "janela_ttm": ttm.get("janela") if ttm else None,
        # Alavancagem: dívida líquida sobre EBITDA anualizado.
        "nd_ebitda_x": arred(div(nd, ebitda_anual)),
        # Quanto do EBITDA vira caixa livre.
        "conversao_fcf_pct": arred(pct(fcf, ebitda)),
        # Intensidade de reinvestimento.
        "capex_fco_pct": arred(pct(None if capex is None else abs(capex), fco)),
        # Valores em US$ milhões -> US$ por barril equivalente.
        "receita_por_boe_usd": arred(div(None if receita is None else receita * 1e6, boe_periodo)),
        "ebitda_por_boe_usd": arred(div(None if ebitda is None else ebitda * 1e6, boe_periodo)),
        "producao_proxy": prod["proxy"],
        # Trimestre a que pertence a producao usada, e se ele difere do periodo.
        "producao_periodo_do_dado": prod["periodo"],
        "producao_defasada": prod["defasada"],
        # Produção efetivamente usada nos indicadores por boe. Sem isso o CSV
        # mostrava a coluna de produção VAZIA ao lado de um US$/boe calculado
        # com o proxy do trimestre — quem lesse a planilha não teria como saber.
        "producao_usada_kboed": prod["valor"],
        "dias_periodo": dias,
        "ev": arred(ev, 0),
        # Se o EV acima inclui nao controladores. Falso = saldo ausente na fonte,
        # e o EV daquela empresa esta subestimado na mesma medida.
        "ev_inclui_nao_controladores": nci is not None,
        # EV / EBITDA calculado aqui, e nao lido do Yahoo. O Yahoo publica um
        # `enterpriseToEbitda` cujo denominador nao e o nosso EBITDA e cujo
        # numerador nao e o nosso EV -- e as duas definicoes conviviam sob o
        # MESMO rotulo "EV / EBITDA" na tela. Na carga de 08/11/2026 elas
        # divergiam de +6% (XOM, CVX) a -52% (EQNR) e +100% (PBR, onde o 1,78x
        # do Yahoo e incompativel com EV de US$ 180 bi sobre EBITDA de US$ 50
        # bi). Derivando, o numero passa a ser auditavel: sai de `ev` e de
        # `ebitda_anual`, que estao os dois no payload, na MESMA base de 12
        # meses registrada em `base_12m_ebitda` -- a mesma do `nd_ebitda_x`.
        "ev_ebitda_x": arred(div(ev, ebitda_anual)),
        # US$ de EV por barril/dia de produção — "quanto o mercado paga pela capacidade".
        "ev_por_boed_usd": arred(div(None if ev is None else ev * 1e6, boed), 0),
        # Retorno de caixa implícito sobre o valor de mercado.
        "fcf_yield_pct": arred(pct(fcf_anual, market_cap)),
        "dividendos_estimados": arred(dividendos, 0),
        # % das recompras de 12 meses concentrada no maior trimestre da janela.
        "concentracao_recompras_pct": arred(dist["concentracao_recompras"], 0),
        # Brent medio do periodo (EIA). Contexto de preco: sem ele, margem de
        # 2026 contra 2025 parece desempenho e e, em boa parte, petroleo.
        "brent_medio_usd": preco_brent,
        # Preco realizado de liquidos / Brent do mesmo trimestre. So no
        # trimestre (o realizado e curado por trimestre) e so com o realizado do
        # PROPRIO trimestre -- ver update_fundamentals.CAMPOS_CURADOS_NAO_CARREGADOS.
        # As definicoes diferem entre empresas (proveniencia.preco_realizado):
        # e uma leitura ao longo do tempo, nao um ranking.
        "captura_brent_pct": (
            arred(pct(p.get("preco_realizado_liquidos_usd"), preco_brent), 0)
            if period_key == "q_recente" else None
        ),
        "base_dividendo": base_dividendo,
        # Dividendos PAGOS em 12 meses / market cap. Imune a razao de ADR.
        "dividend_yield_caixa_pct": arred(pct(dist["dividendos"], market_cap)),
        # (Dividendos + recompras) em 12 meses / market cap: o retorno em caixa
        # que as majors efetivamente entregam. Shell, XOM e CVX devolvem a maior
        # parte por recompra; medir so dividendo as subestima.
        "shareholder_yield_pct": arred(pct(dist["total"], market_cap)),
        # Fracao do FCO devolvida ao acionista -- a metrica que as proprias
        # companhias guiam (Shell: 40-50% do FCO; BP: 30-40%).
        "distribuicao_fco_pct": arred(pct(dist["total"], dist["fco"])),
        "recompras_12m": arred(dist["recompras"], 0),
        # Quantas vezes o FCF cobre o dividendo estimado (>1 = dividendo pago com
        # caixa próprio). Não existe um "payout sobre FCF" ao lado porque ele seria
        # 100 ÷ cobertura: a mesma informação ocupando uma segunda coluna da tabela,
        # uma segunda coluna do CSV e um segundo lugar na contagem de indicadores.
        "cobertura_dividendo_x": arred(div(fcf_anual, dividendos)),
    }


# Indicadores derivaveis de um trimestre isolado -- razoes entre campos do
# proprio periodo. Nao entram aqui os que exigem estoque de balanco ou janela
# de 12 meses (ND/EBITDA, FCF yield): com 4 trimestres de historico, o TTM movel
# so existiria para o ultimo deles, e uma serie com 1 de 4 pontos nao e serie.
def derivar_historico(empresa):
    """Camada derivada para cada trimestre do histórico.

    O histórico guardava apenas campos primários, então margem, conversão de
    caixa e intensidade de capex existiam só para o período corrente: o leitor
    via o NÍVEL de hoje e nunca a TENDÊNCIA. Para um setor cíclico essa é a
    leitura que separa oscilação de preço de erosão estrutural -- nos dados do
    2T26, a margem EBITDA da ExxonMobil cai de 21,3% para 14,5% em quatro
    trimestres enquanto o capex/FCO sobe de 54% para 74%.

    Tudo sai dos campos que já estão no arquivo; nada é estimado.
    """
    for h in empresa.get("historico") or []:
        receita = h.get("receita")
        ebitda = h.get("ebitda")
        fcf = h.get("fcf")
        fco = h.get("fluxo_caixa_operacional")
        capex = h.get("capex")
        prod = h.get("producao_kboed")
        dias = dias_do_trimestre(h.get("periodo"))
        boe = None if prod is None else prod * 1000.0 * dias
        h["derivados"] = {
            "margem_ebitda_pct": arred(pct(ebitda, receita)),
            "margem_liquida_pct": arred(pct(h.get("lucro_liquido"), receita)),
            "conversao_fcf_pct": arred(pct(fcf, ebitda)),
            "capex_fco_pct": arred(pct(None if capex is None else abs(capex), fco)),
            "receita_por_boe_usd": arred(div(None if receita is None else receita * 1e6, boe)),
            "ebitda_por_boe_usd": arred(div(None if ebitda is None else ebitda * 1e6, boe)),
        }


def derivar_empresa(empresa):
    """Run-rate do trimestre contra o ano fiscal, em %.

    O ×4 aqui é proposital, e é a única sobrevivência dele no arquivo: a leitura
    que se quer é "o ritmo deste trimestre isolado, mantido, dá quanto contra o
    ano fechado?". Para margens e múltiplos, que dividem fluxo por estoque ou
    por valor de mercado, a base é TTM — ver `calcular_ttm`.

    Só o EBITDA tem run-rate porque só ele é exibido (cartão de KPI). Receita,
    lucro e FCF tinham o cálculo idêntico e nenhum consumidor, e os dois deltas
    contra o ano fiscal também não chegavam nem à tela nem ao CSV.
    """
    anual = empresa["anual"].get("ebitda")
    trimestral = empresa["q_recente"].get("ebitda")
    if anual in (None, 0) or trimestral is None:
        return {"run_rate_ebitda_pct": None}
    return {"run_rate_ebitda_pct": arred((trimestral * 4 / anual - 1) * 100.0)}


def consolidar_margem(p):
    """Faz a margem exibida ser `lucro_liquido / receita`, e não a da fonte.

    As duas divergiam porque usam numeradores diferentes: a fonte calcula sobre o
    lucro CONSOLIDADO (incluindo não-controladores) e o campo lucro_liquido traz a
    parcela ATRIBUÍVEL AOS ACIONISTAS. Reconciliação confirmada no 6-K da própria
    BP para FY2025 (US$ milhões):

        Sales and other operating revenues .......  189.335
        Profit for the period ....................    1.295   -> 1.295/189.335 = 0,68%
        Less: Non-controlling interests ..........    1.240
        Profit attributable to bp shareholders ...       55   ->    55/189.335 = 0,03%

    O 0,68% que vinha da fonte é o lucro consolidado; os 0,03% são o que de fato
    sobra para o acionista. Como o dashboard mostra lucro_liquido e margem lado a
    lado, exibir os dois com numeradores diferentes era inconsistente. O valor
    original da fonte fica preservado em `margem_liquida_fonte_pct`.

    O JSON primário não é alterado: a troca acontece só no payload em memória.
    """
    p["margem_liquida_fonte_pct"] = p.get("margem_liquida_pct")
    calc = p["derivados"]["margem_liquida_calc_pct"]
    if calc is not None:
        p["margem_liquida_pct"] = calc


# Eixos do radar de perfil. maior_melhor=False inverte a normalização.
EIXOS_PERFIL = [
    ("Rentabilidade", lambda e: e["q_recente"]["derivados"]["margem_ebitda_pct"], True),
    ("Geração de caixa", lambda e: e["anual"]["derivados"]["conversao_fcf_pct"], True),
    ("Solidez", lambda e: e["anual"]["derivados"]["nd_ebitda_x"], False),
    ("Valuation", lambda e: e["q_recente"]["derivados"]["ev_ebitda_x"], False),
    ("Retorno ao acionista", lambda e: e["mercado"]["dividend_yield_pct"], True),
    ("Escala", lambda e: e["q_recente"]["producao_kboed"], True),
]


BASES_RETORNO_ACIONISTA = [
    ("shareholder_yield", "dividendos + recompras pagos em 12 meses / market cap",
     lambda e: e["q_recente"]["derivados"].get("shareholder_yield_pct")),
    ("dividend_yield_caixa", "dividendos pagos em 12 meses / market cap",
     lambda e: e["q_recente"]["derivados"].get("dividend_yield_caixa_pct")),
    ("dividend_yield_mercado", "dividend yield de mercado (proventos por data ex / preco)",
     lambda e: e["mercado"].get("dividend_yield_pct")),
]


def base_retorno_acionista(empresas):
    """A melhor base que TODAS as empresas tem.

    Min-max entre bases diferentes nao compara nada: uma empresa medida por
    dividendos + recompras e outra so por dividendo nao estao na mesma regua.
    Entao a base e escolhida para o conjunto inteiro, a mais completa possivel.
    """
    for chave, descricao, getter in BASES_RETORNO_ACIONISTA:
        if all(getter(e) is not None for e in empresas):
            return chave, descricao, getter
    return BASES_RETORNO_ACIONISTA[-1]


def calcular_perfil(empresas):
    """Normaliza cada eixo em 0–100 (min-max) para o radar comparativo."""
    _, _, getter_retorno = base_retorno_acionista(empresas)
    eixos = [
        (nome, getter_retorno if nome == "Retorno ao acionista" else getter, maior)
        for nome, getter, maior in EIXOS_PERFIL
    ]
    for nome, getter, maior_melhor in eixos:
        valores = [(e, getter(e)) for e in empresas]
        validos = [v for _, v in valores if v is not None]
        if not validos:
            for e, _ in valores:
                e.setdefault("perfil", {})[nome] = None
            continue
        lo, hi = min(validos), max(validos)
        span = hi - lo
        for e, v in valores:
            if v is None:
                score = None
            elif span == 0:
                score = 50.0
            else:
                score = (v - lo) / span * 100.0
                if not maior_melhor:
                    score = 100.0 - score
            e.setdefault("perfil", {})[nome] = arred(score, 1)


def enriquecer(data):
    """Adiciona a camada derivada ao payload em memória."""
    for e in data["empresas"]:
        ttm = calcular_ttm(e)
        e["ttm"] = ttm
        e["mercado"]["pe"] = preco_lucro(e["mercado"].get("market_cap"), ttm)
        for period_key in ("anual", "q_recente"):
            e[period_key]["derivados"] = derivar_periodo(e, period_key, ttm)
            consolidar_margem(e[period_key])
        e["derivados"] = derivar_empresa(e)
        e.setdefault("historico", [])
        derivar_historico(e)
    calcular_perfil(data["empresas"])
    data["meta_build"] = {
        "trimestre_recente": trimestres_recentes(data["empresas"]),
        "ano_fiscal": anos_fiscais(data["empresas"]),
        "brent": {
            "fonte": brent.FONTE,
            "por_trimestre": {
                t: brent.media_trimestre(t)
                for t in sorted({e["q_recente"]["trimestre"] for e in data["empresas"]}
                                | {"Q{1} {0}".format(*h["periodo"].split("-Q"))
                                   for e in data["empresas"] for h in (e.get("historico") or [])},
                                key=ordem_trimestre)
            },
        },
        "base_retorno_acionista": dict(
            zip(("chave", "descricao"), base_retorno_acionista(data["empresas"])[:2], strict=True)
        ),
        "eixos_perfil": [nome for nome, _, _ in EIXOS_PERFIL],
        "dias_periodo": DIAS_PERIODO,
        "fator_anualizacao": FATOR_ANUAL,
        "tem_historico": any(e.get("historico") for e in data["empresas"]),
        "empresas_com_ttm": sum(1 for e in data["empresas"] if e.get("ttm")),
        "derivados_historico": sorted(
            {k for e in data["empresas"] for h in (e.get("historico") or [])
             for k in (h.get("derivados") or {})}
        ),
    }
    return data


# --------------------------------------------------------------------------- #
# Validação
# --------------------------------------------------------------------------- #
# Salto de sinal da divida liquida entre trimestres consecutivos so e
# plausivel perto de zero. Acima disto, e definicao ou sinal trocado -- o caso
# real: TotalEnergies com +32.907 no 4T25, -34.142 no 1T26 e +30.991 no 2T26.
LIMIAR_SALTO_SINAL_DIVIDA = 5_000  # US$ mi, nos dois lados


def valida_divida_liquida(empresas) -> list[str]:
    """Avisos de divida liquida incoerente na serie e no ano fiscal.

    Duas checagens, as duas sobre erro de CURADORIA que nenhuma faixa pega:

    * troca de sinal grande entre trimestres consecutivos (net cash x net debt
      com sinal invertido -- convencao de agregador que publica "Net Cash (Debt)");
    * ano fiscal divergindo do saldo do 4T do mesmo ano: o saldo de fim de ano
      E o do 4T. Diferenca so existe se as duas vieram de definicoes diferentes
      (a BP tinha 22.200 no FY2025, o numero dela, sem arrendamentos; o 4T25 da
      serie, 35.815, com).
    """
    avisos: list[str] = []
    for e in empresas:
        serie = [(h.get("periodo"), h.get("divida_liquida")) for h in (e.get("historico") or [])]
        serie.append((e["q_recente"].get("trimestre"), e["q_recente"].get("divida_liquida")))
        serie = [(p, v) for p, v in serie if v is not None]
        for (p0, v0), (p1, v1) in zip(serie, serie[1:], strict=False):
            if v0 * v1 < 0 and min(abs(v0), abs(v1)) > LIMIAR_SALTO_SINAL_DIVIDA:
                avisos.append(
                    f"{e['ticker']}: divida liquida troca de sinal de {p0} ({v0:,.0f}) para {p1} ({v1:,.0f})"
                    " -- convencao de sinal ou definicao trocada".replace(",", ".")
                )
        q4 = next(
            (h.get("divida_liquida") for h in (e.get("historico") or [])
             if h.get("periodo") == f"{e['anual']['ano']}-Q4"),
            None,
        )
        fy = e["anual"].get("divida_liquida")
        if q4 is not None and fy is not None and abs(fy - q4) > max(1.0, 0.02 * abs(q4)):
            avisos.append(
                f"{e['ticker']}: divida liquida do FY{e['anual']['ano']} ({fy:,.0f}) difere do 4T "
                f"({q4:,.0f}) -- duas definicoes no mesmo saldo de fim de ano".replace(",", ".")
            )
    return avisos


# Regua do cruzamento yield de mercado x yield de caixa. A MESMA de
# update_market_data.RAZAO_MAX_CRUZAMENTO (o teste
# test_regua_do_cruzamento_e_a_mesma_do_validate_do_dashboard trava a igualdade).
RAZAO_MAX_YIELD_MERCADO_CAIXA = 1.35


def num_br(v, casas=2):
    """1234.5 -> '1.234,50'. As mensagens de validate() vao para o e-mail em pt-BR;
    '0.68%' e '1,287' (milhar americano) num texto em portugues leem como outro numero."""
    s = f"{v:,.{casas}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def rotulo_periodo(e, period_key):
    return rotulo_ano(e) if period_key == "anual" else e["q_recente"].get("trimestre", period_key)


def validate(data):
    """Checagens básicas de sanidade antes de publicar."""
    problems = []
    # Informativo: no dashboard isso vira aviso visivel e rotulo por barra, mas
    # quem roda o build deve saber que a coluna do trimestre mistura periodos.
    # Detector da armadilha de ADR: yield de mercado contra o yield do caixa
    # pago. Os dois medem a mesma coisa por caminhos independentes; uma razao
    # perto de 2 ou de 6 e a razao do ADS (Shell = 2, BP = 6), nao mercado.
    for e in data["empresas"]:
        caixa = e["q_recente"].get("derivados", {}).get("dividend_yield_caixa_pct")
        mercado = e["mercado"].get("dividend_yield_pct")
        if caixa and mercado:
            razao = caixa / mercado
            if razao > RAZAO_MAX_YIELD_MERCADO_CAIXA or razao < 1 / RAZAO_MAX_YIELD_MERCADO_CAIXA:
                # Desde 12/2026 a rotina de mercado ESVAZIA o campo quando a
                # fonte nao passa no cruzamento; este aviso so aparece se um
                # yield descasado entrar por outro caminho (edicao manual,
                # janela de caixa que surgiu depois da gravacao).
                problems.append(
                    f"{e['ticker']}: dividend yield de mercado de {num_br(mercado)}% contra "
                    f"{num_br(caixa)}% do caixa pago em 12 meses (razão {num_br(razao)}×) — "
                    "confira os proventos e a razão de ADS"
                )
    af = anos_fiscais(data["empresas"])
    if not af["uniforme"]:
        problems.append(
            "anos fiscais diferentes na coluna do ano: "
            + "; ".join(f"FY{a} = {', '.join(ts)}" for a, ts in af["empresas_por_ano"].items())
        )
    for e in data["empresas"]:
        if ano_fiscal_defasado(e):
            problems.append(
                f"{e['ticker']}: ano fiscal FY{e['anual']['ano']} defasado -- ja ha {e['q_recente']['trimestre']}"
                " e o ano seguinte nao foi promovido (falta trimestre no histórico?)"
            )
        serie = [h.get("periodo") for h in (e.get("historico") or [])][-3:] + [e["q_recente"].get("trimestre")]
        if len(serie) == 4 and not _sao_consecutivos(serie):
            problems.append(
                f"{e['ticker']}: falta trimestre na série ({', '.join(map(str, serie))}) — sem soma de 12 meses, "
                "os indicadores do trimestre usam o trimestre × 4"
            )
    problems.extend(valida_divida_liquida(data["empresas"]))
    tr = trimestres_recentes(data["empresas"])
    if not tr["uniforme"]:
        problems.append(
            "trimestres diferentes na coluna do trimestre: "
            + "; ".join(f"{t} = {', '.join(ts)}" for t, ts in tr["empresas_por_trimestre"].items())
        )
    for e in data["empresas"]:
        for period_key in ("anual", "q_recente"):
            p = e[period_key]
            if p["receita"] and p["lucro_liquido"] is not None:
                if abs(p["lucro_liquido"]) > p["receita"]:
                    problems.append(f"{e['ticker']} {period_key}: lucro líquido maior que receita")
            # Divergência entre a margem da fonte (lucro consolidado) e a
            # recalculada (lucro atribuível aos acionistas). Ver `consolidar_margem`.
            fonte = p.get("margem_liquida_fonte_pct")
            calc = p.get("margem_liquida_pct")
            if p["receita"] and fonte is not None and calc is not None and abs(fonte - calc) > 0.15:
                implicito = fonte / 100.0 * p["receita"]
                # Texto para o LEITOR do e-mail, nao para quem depura: diz qual
                # margem a tela mostra, por que, e quanto a outra base difere.
                # A diferenca e aproximada (sai da margem da fonte arredondada).
                problems.append(
                    f"{e['ticker']}, {rotulo_periodo(e, period_key)}: a margem líquida exibida "
                    f"({num_br(calc)}%) é a do lucro atribuível ao acionista "
                    f"(US$ {num_br(p['lucro_liquido'], 0)} mi). A da fonte ({num_br(fonte)}%) usa o "
                    f"lucro consolidado; a diferença, de cerca de US$ "
                    f"{num_br(implicito - p['lucro_liquido'], 0)} mi, é compatível com a parcela "
                    "dos não controladores."
                )
            if p["ebitda"] and p["receita"] and p["ebitda"] > p["receita"] * 1.5:
                problems.append(f"{e['ticker']} {period_key}: EBITDA muito acima da receita (checar unidade/escala)")
            d = p.get("derivados", {})
            if d.get("margem_ebitda_pct") is not None and d["margem_ebitda_pct"] > 100:
                problems.append(f"{e['ticker']} {period_key}: margem EBITDA acima de 100%")
            if d.get("nd_ebitda_x") is not None and d["nd_ebitda_x"] > 4:
                problems.append(
                    f"{e['ticker']} {period_key}: ND/EBITDA de {d['nd_ebitda_x']}x — alavancagem alta para o setor"
                )
            if d.get("cobertura_dividendo_x") is not None and d["cobertura_dividendo_x"] < 1:
                problems.append(
                    f"{e['ticker']} {period_key}: FCF não cobre o dividendo estimado "
                    f"({d['cobertura_dividendo_x']}x)"
                )
            if d.get("producao_proxy"):
                problems.append(
                    f"{e['ticker']} {period_key}: produção ausente — indicadores por boe usam proxy do trimestre"
                )
        if e["mercado"]["pe"] is None:
            problems.append(f"{e['ticker']}: sem P/E — prejuízo em 12 meses ou janela de 4 trimestres incompleta")
        if not e.get("fontes"):
            problems.append(f"{e['ticker']}: sem fontes listadas")
        for h in e.get("historico", []):
            if "periodo" not in h:
                problems.append(f"{e['ticker']}: item de histórico sem campo 'periodo'")
    return problems


# --------------------------------------------------------------------------- #
# Saídas
# --------------------------------------------------------------------------- #
def build_html(data):
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False)
    if "__DATA_JSON__" not in template:
        sys.exit("ERRO: placeholder __DATA_JSON__ não encontrado no template.")
    html = template.replace("__DATA_JSON__", payload)
    html = _injeta_camada_acessibilidade(html)
    HTML_OUT_PATH.write_text(html, encoding="utf-8")
    print(f"OK: {HTML_OUT_PATH.name} gerado ({len(html):,} bytes)")


def build_dados(data):
    """Publica o payload ENRIQUECIDO como arquivo, para o app React consumir.

    Por que isto existe: `indicadores_oleo_gas.json` tem apenas campos
    primarios -- nenhum derivado e gravado nele, por decisao de projeto. Os 18
    indicadores derivados nascem aqui, em `enriquecer()`, e ate agora so
    existiam dentro do HTML (injetados no lugar de `__DATA_JSON__`) e no CSV.

    O app em `app/` precisa deles. As duas alternativas eram piores:
    reimplementar as formulas em TypeScript (duas implementacoes da mesma
    conta divergem -- e remover essa duplicacao foi o trabalho desta semana) ou
    fazer o app parsear o CSV. Publicar o mesmo dicionario que o HTML ja
    recebe mantem `build_dashboard.py` como UNICO ponto que deriva.

    E arquivo GERADO: nunca editar a mao, nunca usar como fonte. A fonte
    continua sendo indicadores_oleo_gas.json.
    """
    DADOS_OUT_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    print(f"OK: {DADOS_OUT_PATH.name} gerado ({DADOS_OUT_PATH.stat().st_size:,} bytes)")


def build_csv(data):
    rows = []
    for e in data["empresas"]:
        for period_key, label in (("anual", rotulo_ano(e)), ("q_recente", e["q_recente"]["trimestre"])):
            p = e[period_key]
            d = p["derivados"]
            rows.append([
                e["ticker"], e["nome"], e["pais"], label,
                p["receita"], p["lucro_liquido"], p["ebitda"], p["margem_liquida_pct"],
                p.get("margem_liquida_fonte_pct"),
                p["fluxo_caixa_operacional"], p["fcf"], p["capex"], p["divida_liquida"],
                p["divida_patrimonio_pct"], p["roe_pct"], p["roa_pct"],
                p["derivados"]["producao_usada_kboed"],
                e["mercado"]["market_cap"], e["mercado"]["pe"],
                e["mercado"]["dividend_yield_pct"], e["mercado"]["preco_acao"],
                d["margem_ebitda_pct"], d["nd_ebitda_x"], d["conversao_fcf_pct"], d["capex_fco_pct"],
                d["receita_por_boe_usd"], d["ebitda_por_boe_usd"], d["ev"], d["ev_ebitda_x"],
                d["ev_por_boed_usd"],
                d["fcf_yield_pct"], d["cobertura_dividendo_x"],
                d["dividend_yield_caixa_pct"], d["shareholder_yield_pct"], d["distribuicao_fco_pct"],
                d["concentracao_recompras_pct"], d["brent_medio_usd"],
                p.get("preco_realizado_liquidos_usd"), d["captura_brent_pct"],
                "sim" if d["producao_proxy"] else "nao",
                "sim" if d["producao_defasada"] else "nao",
            ])
    # lineterminator="\n": o padrão do módulo csv é \r\n, o que deixava o
    # arquivo com CRLF e o diff sensível à plataforma. Com LF explícito o build
    # é idempotente e a rotina diária só comita quando um número muda de fato.
    with CSV_OUT_PATH.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(CSV_HEADER)
        w.writerows(rows)
    print(f"OK: {CSV_OUT_PATH.name} gerado ({len(rows)} linhas, {len(CSV_HEADER)} colunas)")


A11Y_CSS_PATH = BASE / "assets_a11y.css"
A11Y_JS_PATH = BASE / "assets_a11y.js"


def _injeta_camada_acessibilidade(html: str) -> str:
    """Embute a camada de acessibilidade no HTML gerado.

    Os graficos sao <canvas>, invisiveis para leitor de tela. Esta camada da a
    cada grafico rotulo e uma tabela equivalente, torna os cabecalhos de tabela
    operaveis por teclado e respeita prefers-reduced-motion. Fica em arquivos
    proprios para o template continuar sendo so o esqueleto visual.
    """
    faltando = [p.name for p in (A11Y_CSS_PATH, A11Y_JS_PATH) if not p.exists()]
    if faltando:
        # Nao derruba o build: o dashboard mostrar os dados e a funcao primaria,
        # e build-dashboard.yml roda a cada push. A ausencia da camada e um
        # defeito, mas quem falha por isso e o teste (test_acessibilidade),
        # que e o lugar certo para barrar a regressao.
        print(f"AVISO: camada de acessibilidade ausente ({', '.join(faltando)}) - HTML gerado sem ela.")
        return html

    css = A11Y_CSS_PATH.read_text(encoding="utf-8")
    js = A11Y_JS_PATH.read_text(encoding="utf-8")

    if "</style>" not in html or "</body>" not in html:
        sys.exit("ERRO: nao achei </style> ou </body> para injetar a camada de acessibilidade.")

    i = html.rindex("</style>")
    html = html[:i] + "\n" + css + "\n" + html[i:]

    j = html.rindex("</body>")
    html = html[:j] + "<script>\n" + js + "\n</script>\n" + html[j:]
    return html


def main():
    data = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    data = enriquecer(data)

    problems = validate(data)
    if problems:
        print("AVISOS de validação (não bloqueantes):")
        for p in problems:
            print(f"  - {p}")

    build_html(data)
    build_csv(data)
    build_dados(data)


if __name__ == "__main__":
    main()
