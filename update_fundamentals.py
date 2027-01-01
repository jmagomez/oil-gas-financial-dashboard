#!/usr/bin/env python3
"""Atualiza os FUNDAMENTOS trimestrais do indicadores_oleo_gas.json.

Irmao de update_market_data.py, para o outro regime de dado:

    update_market_data.py  -> preco, market cap, P/E, yield   (muda todo pregao)
    update_fundamentals.py -> receita, EBITDA, caixa, divida  (muda a cada balanco)

O que faz quando uma empresa divulga um trimestre novo:

    1. move o q_recente atual para o fim de `historico` (rotulo "2026-Q1");
    2. preenche q_recente com o trimestre novo;
    3. registra em `proveniencia` de onde veio cada campo e quando.

Principios
----------
1. So age em trimestre NOVO. Se a fonte devolve o mesmo trimestre que ja esta
   no arquivo, nada e tocado -- nem para "corrigir". Dado curado nao e
   sobrescrito em silencio; divergencia vira aviso no relatorio.
2. Coerencia antes de gravar. Nao basta cada campo ser plausivel sozinho: as
   demonstracoes tem de fechar entre si (FCF = FCO + capex, EBITDA <= receita,
   margem batendo com lucro/receita). Um numero certo no lugar errado passa em
   qualquer validacao de faixa, mas nao passa numa de coerencia.
3. Producao nao vem de demonstracao financeira. E metrica operacional, sai em
   release. O script preserva o valor anterior e MARCA como carregado, para o
   dashboard nao fingir que e dado do trimestre novo.
4. Rede isolada em `busca_fundamentos`. Todo o resto e funcao pura, testada
   offline contra numeros conferidos a mao (ver tests/test_update_fundamentals.py).
5. Escrita cirurgica. O arquivo e curado a mao e sua formatacao e significativa;
   ver a secao "Escrita cirurgica no JSON" mais abaixo.

Uso:
    python3 update_fundamentals.py --dry-run
    python3 update_fundamentals.py --relatorio r.json
"""

from __future__ import annotations

import argparse
import calendar
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import coleta_cvm
import escrita_cirurgica as ec
import ptax

RAIZ = Path(__file__).resolve().parent
JSON_DADOS = RAIZ / "indicadores_oleo_gas.json"

# Campos do bloco trimestral, na ordem em que aparecem no JSON.
CAMPOS_TRIMESTRE = [
    "trimestre",
    "receita",
    "lucro_liquido",
    "ebitda",
    "margem_liquida_pct",
    "fluxo_caixa_operacional",
    "fcf",
    "capex",
    "dividendos_pagos",
    "recompras",
    "divida_liquida",
    "nao_controladores",
    "divida_patrimonio_pct",
    "roe_pct",
    "roa_pct",
    "producao_kboed",
    "preco_realizado_liquidos_usd",
]

# Preco realizado de liquidos (US$/bbl), do release de cada empresa. Curado a
# mao, como a producao -- mas, ao contrario dela, NAO e carregado para o
# trimestre seguinte: producao do trimestre anterior e um denominador
# aproximado; preco do trimestre anterior, num ano em que o Brent oscilou de 80
# para 104 e 97, e outro numero. Ao promover um trimestre, o campo zera (None)
# e a procedencia dele sai junto.
CAMPOS_CURADOS_NAO_CARREGADOS = ("preco_realizado_liquidos_usd",)

# Remuneracao ao acionista em CAIXA, da DFC, em US$ milhoes e sempre POSITIVA
# (e o valor distribuido, nao o sinal contabil da saida).
#
# POR QUE ISTO EXISTE. O dashboard media o retorno ao acionista so pelo
# dividend yield de mercado -- e isso falhava de dois jeitos:
#
# 1. O yield do Yahoo herda a armadilha de ADR. Em 21/11/2026 a Shell aparecia
#    com 1,64%: o dividendo por acao ORDINARIA (US$ 0,3906/trimestre) sobre o
#    preco do ADS, que vale DUAS ordinarias. O certo era ~3,3%. Erro de 2x,
#    igual ao da BP (6x), e o fail-safe nao pega: o valor errado e estavel.
# 2. Mesmo certo, dividend yield nao e retorno ao acionista nas majors: Shell,
#    XOM e CVX devolvem a maior parte via RECOMPRAS. A Shell, que distribui
#    40-50% do FCO, ficava com nota zero no eixo de retorno do radar.
#
# Total pago / market cap usa dois TOTAIS da companhia: nao existe razao de
# ADR na conta. E entra recompra, que e metade (ou mais) da historia.
CAMPOS_DISTRIBUICAO = ("dividendos_pagos", "recompras")
FAIXA_DISTRIBUICAO = (0.0, 40_000.0)  # US$ mi por TRIMESTRE

# Campos que o script sabe derivar das demonstracoes. Os de fora desta lista
# (hoje so producao_kboed) sao preservados do trimestre anterior e marcados.
CAMPOS_DERIVAVEIS = [
    "receita",
    "lucro_liquido",
    "ebitda",
    "margem_liquida_pct",
    "fluxo_caixa_operacional",
    "fcf",
    "capex",
    "dividendos_pagos",
    "recompras",
    "divida_liquida",
    "nao_controladores",
    "divida_patrimonio_pct",
    "roe_pct",
    "roa_pct",
]

# Rotulos alternativos do yfinance. A biblioteca renomeia linhas entre versoes
# e nem toda empresa publica todas; por isso lista de sinonimos, nao chave fixa.
LINHAS = {
    "receita": ["Total Revenue", "Operating Revenue"],
    "lucro_liquido": [
        "Net Income",
        "Net Income Common Stockholders",
        "Net Income Continuous Operations",
    ],
    "ebitda": ["EBITDA", "Normalized EBITDA"],
    "ebit": ["EBIT", "Operating Income"],
    "depreciacao": ["Reconciled Depreciation", "Depreciation And Amortization"],
    "fco": ["Operating Cash Flow", "Total Cash From Operating Activities"],
    "capex": ["Capital Expenditure", "Capital Expenditures"],
    # So para conferir a DEFINICAO do EBITDA da fonte. Ver `ebitda_contabil`.
    "lair": ["Pretax Income"],
    "juros": ["Interest Expense", "Interest Expense Non Operating"],
    # Atividades de financiamento. Saem negativas da fonte; o JSON guarda o
    # valor distribuido (positivo). Ver CAMPOS_DISTRIBUICAO.
    "dividendos": ["Cash Dividends Paid", "Common Stock Dividend Paid"],
    "recompras": ["Repurchase Of Capital Stock", "Common Stock Payments"],
    "fcf": ["Free Cash Flow"],
    "divida_total": ["Total Debt"],
    "caixa": ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"],
    "investimentos_curto": ["Other Short Term Investments"],
    "patrimonio": ["Stockholders Equity", "Total Equity Gross Minority Interest"],
    "ativos": ["Total Assets"],
    # Participacao de nao controladores no PL consolidado. Entra no EV: o
    # EBITDA e consolidado a 100%, entao o numerador tambem precisa ser -- na
    # BP sao US$ 17,4 bi (30/09/2026), 16% do market cap.
    "nao_controladores": ["Minority Interest"],
}

# De qual demonstracao sai cada linha (o resto sai da DRE).
LINHAS_FLUXO_CAIXA = frozenset({"fco", "capex", "fcf", "dividendos", "recompras"})
LINHAS_BALANCO = frozenset(
    {"divida_total", "caixa", "investimentos_curto", "patrimonio", "ativos", "nao_controladores"}
)

# Faixas de plausibilidade por campo (US$ milhoes, ou % / x conforme o caso).
FAIXAS: dict[str, tuple[float, float]] = {
    "receita": (1_000.0, 500_000.0),
    "lucro_liquido": (-50_000.0, 60_000.0),
    "ebitda": (-20_000.0, 120_000.0),
    "margem_liquida_pct": (-100.0, 60.0),
    "fluxo_caixa_operacional": (-20_000.0, 120_000.0),
    "fcf": (-40_000.0, 90_000.0),
    "capex": (-60_000.0, 0.0),
    "divida_liquida": (-150_000.0, 300_000.0),
    "nao_controladores": (-20_000.0, 100_000.0),
    "divida_patrimonio_pct": (0.0, 400.0),
    "roe_pct": (-100.0, 100.0),
    "roa_pct": (-60.0, 60.0),
}

TOLERANCIA_COERENCIA = 0.02  # 2% de folga nas identidades contabeis

# Moeda em que o JSON declara estar: "USD (milhoes)" em `referencia.moeda`.
MOEDA_DEMONSTRACOES = "USD"

# Fator alem do qual a receita de um trimestre vira suspeita de troca de UNIDADE
# ou de MOEDA, e nao de desempenho.
#
# Calibragem, medida na propria serie do repositorio. A maior variacao trimestral
# de receita observada nas sete e +43% (PBR, 1T26 -> 2T26: 23.540 -> 33.607);
# depois vem +38% (XOM) e +36% (SHEL). Nenhuma chega perto de 2,5x. Do outro
# lado, a conversao BRL->USD da Petrobras e um fator de ~5,3x. A folga entre 1,43
# e 5,3 e grande o bastante para o limite nao ser arbitrario.
VARIACAO_RECEITA_MAX = 2.5


def valida_moeda(moeda: str | None) -> str | None:
    """Devolve o motivo da rejeicao, ou None se a moeda estiver certa.

    POR QUE ISTO EXISTE, e por que as outras checagens nao bastavam.

    O arquivo declara "USD (milhoes)". A Petrobras publica em BRL -- o lucro do
    3T26, por exemplo, saiu como R$ 39,8 bilhoes -- e a fonte devolve as
    demonstracoes na moeda funcional da empresa, nao na moeda do ADR.

    O perigo e que NENHUMA das cinco checagens de `valida_coerencia` pega isso:
    EBITDA <= receita, lucro <= receita, FCF = FCO + capex, margem = lucro/receita
    e capex < 0 sao todas INVARIANTES A ESCALA. Um balanco inteiro em BRL passa
    nas cinco.

    Sobrava so `valida_campos`, e ela nao resolve por dois motivos. Primeiro,
    porque a maior parte dos campos da PBR em BRL cabe nas faixas: receita
    (~R$ 178 bi), lucro (R$ 39,8 bi) e EBITDA (~R$ 102 bi) passam todos. Segundo,
    e pior, porque um campo fora de faixa e ANULADO e o trimestre segue: so a
    divida liquida (~R$ 318 bi) estouraria o teto, e o resultado seria um
    trimestre em BRL promovido como se fosse USD, com a divida nula. A Petrobras
    apareceria com EBITDA por barril e FCF yield ~5,3x inflados e EV/EBITDA ~5,3x
    menor -- numeros errados com cara de precisos.

    Por isso a rejeicao aqui e da EMPRESA INTEIRA, como na incoerencia: meio
    balanco na moeda errada e pior que nenhum.
    """
    if moeda is None:
        return None  # sem metadado nao da para afirmar nada; ver `valida_escala`
    if moeda.upper() != MOEDA_DEMONSTRACOES:
        return f"demonstracoes em {moeda.upper()}, e o arquivo declara {MOEDA_DEMONSTRACOES}"
    return None


def valida_escala(receita_nova: float | None, receita_atual: float | None) -> str | None:
    """Segunda linha de defesa, para quando a moeda vem sem metadado.

    `valida_moeda` depende de a fonte informar a moeda. Se ela parar de informar
    -- ou mudar o nome do campo numa atualizacao de biblioteca --, a guarda
    silenciosamente deixa de guardar, que e o modo de falha mais perigoso que
    existe: o que nao aparece.

    Esta checagem nao depende de metadado nenhum. Compara a receita do trimestre
    novo com a do trimestre que ja esta curado: trocar a moeda multiplica a
    receita por um fator que desempenho operacional nao produz.

    Ela tambem pega o que a guarda de moeda NAO pega: mudanca de unidade
    (milhoes para milhares), troca de significado de um rotulo da fonte, ou
    consolidacao de uma aquisicao grande. Nos dois ultimos casos a rejeicao
    tambem e o certo -- o numero precisa de curadoria, nao de promocao
    automatica.
    """
    if receita_nova is None or not receita_atual:
        return None
    razao = receita_nova / receita_atual
    if razao > VARIACAO_RECEITA_MAX or razao < 1 / VARIACAO_RECEITA_MAX:
        return (
            f"receita saltou {razao:.2f}x em um trimestre "
            f"({receita_atual:,.0f} -> {receita_nova:,.0f}); "
            "suspeita de moeda ou unidade, nao de desempenho"
        ).replace(",", ".")
    return None


# Ordem dos campos de um item de `historico`, para a escrita cirurgica.
ORDEM_HISTORICO = [
    "periodo",
    "receita",
    "lucro_liquido",
    "ebitda",
    "fluxo_caixa_operacional",
    "fcf",
    "capex",
    "dividendos_pagos",
    "recompras",
    "divida_liquida",
    "nao_controladores",
    "producao_kboed",
]


# ---------------------------------------------------------------------------
# Rotulo de periodo
# ---------------------------------------------------------------------------
def rotulo_trimestre(fim: date) -> str:
    """"Q2 2026" -- o formato que o JSON ja usa em q_recente.trimestre."""
    return f"Q{(fim.month - 1) // 3 + 1} {fim.year}"


def rotulo_historico(trimestre: str) -> str:
    """"Q2 2026" -> "2026-Q2".

    O grafico de series historicas ordena os periodos como texto. "Q1 2026"
    ordenaria antes de "Q2 2025", embaralhando a linha do tempo; "2026-Q1"
    ordena certo sem precisar de logica extra no dashboard.
    """
    m = re.fullmatch(r"Q([1-4])\s+(\d{4})", trimestre.strip())
    if not m:
        return trimestre
    return f"{m.group(2)}-Q{m.group(1)}"


def ordem_trimestre(trimestre: str) -> tuple[int, int]:
    """Chave de ordenacao cronologica. Aceita "Q2 2026" e "2026-Q2"."""
    m = re.fullmatch(r"Q([1-4])\s+(\d{4})", trimestre.strip())
    if m:
        return int(m.group(2)), int(m.group(1))
    m = re.fullmatch(r"(\d{4})-Q([1-4])", trimestre.strip())
    if m:
        return int(m.group(1)), int(m.group(2))
    return (0, 0)


def e_mais_novo(candidato: str, atual: str) -> bool:
    return ordem_trimestre(candidato) > ordem_trimestre(atual)


# ---------------------------------------------------------------------------
# Relatorio
# ---------------------------------------------------------------------------
@dataclass
class Relatorio:
    novos: list[dict[str, Any]] = field(default_factory=list)
    sem_novidade: list[dict[str, Any]] = field(default_factory=list)
    divergencias: list[dict[str, Any]] = field(default_factory=list)
    rejeicoes: list[dict[str, Any]] = field(default_factory=list)
    falhas: list[dict[str, Any]] = field(default_factory=list)
    preenchidos: list[dict[str, Any]] = field(default_factory=list)
    # Linhas de financiamento da DFC por ticker de fonte primaria (CVM).
    auditoria: dict[str, list[str]] = field(default_factory=dict)

    def resumo(self) -> str:
        linhas: list[str] = []
        if self.novos:
            linhas.append(f"{len(self.novos)} empresa(s) com trimestre novo:")
            for n in self.novos:
                linhas.append(
                    f"  {n['ticker']:<5} {n['de']} -> {n['para']}"
                    f"  (receita {n['receita']:,.0f} | lucro {n['lucro_liquido']:,.0f})".replace(",", ".")
                )
        else:
            linhas.append("Nenhum trimestre novo divulgado.")
        if self.preenchidos:
            linhas.append(f"{len(self.preenchidos)} campo(s) preenchido(s) em trimestres ja curados:")
            for p in self.preenchidos:
                linhas.append(
                    f"  {p['ticker']:<5} {p['periodo']:<8} {p['campo']:<17} {p['valor']:,.0f}".replace(",", ".")
                )
        for ticker, contas in self.auditoria.items():
            linhas.append(f"{ticker}: linhas de financiamento na DFC (6.03, acumulado do ano):")
            linhas.extend(f"  {c}" for c in contas)
        for rotulo, itens, titulo in (
            ("rejeicoes", self.rejeicoes, "campo(s) rejeitado(s)"),
            ("divergencias", self.divergencias, "divergencia(s) com o dado curado"),
            ("falhas", self.falhas, "empresa(s) sem dado"),
        ):
            if itens:
                linhas.append(f"{len(itens)} {titulo}:")
                for i in itens:
                    detalhe = i.get("motivo") or i.get("detalhe", "")
                    linhas.append(f"  {i['ticker']:<5} {i.get('campo', '')} {detalhe}")
        return "\n".join(linhas)

    def para_json(self) -> dict[str, Any]:
        return {
            "gerado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "novos": self.novos,
            "sem_novidade": self.sem_novidade,
            "divergencias": self.divergencias,
            "rejeicoes": self.rejeicoes,
            "falhas": self.falhas,
            "preenchidos": self.preenchidos,
            "auditoria": self.auditoria,
        }


# ---------------------------------------------------------------------------
# Camada de rede (unico ponto que fala com a internet)
# ---------------------------------------------------------------------------
# Tickers que NAO saem do Yahoo, e de onde saem.
#
# A Petrobras publica em reais. O Yahoo devolve a demonstracao dela na moeda
# funcional, `valida_moeda` a descarta (corretamente) e a empresa ficaria parada
# para sempre no ultimo trimestre curado a mao. O caminho dela e a propria
# demonstracao entregue a CVM, convertida pela PTAX com regra declarada -- ver
# `coleta_cvm.py` e `ptax.py`.
#
# O que sai daqui passa pelas MESMAS guardas que o resto: moeda, escala, faixa e
# coerencia. Fonte primaria nao e salvo-conduto. Em particular, `valida_escala`
# e o que pegaria uma conversao esquecida: reais tratados como dolares saltam
# ~5x de um trimestre para o outro.
FONTES_PRIMARIAS = {"PBR": coleta_cvm.coleta}


def busca_primaria(ticker: str) -> dict[str, Any] | None:
    """Coleta de fonte primaria. Nunca levanta: falha vira ausencia, com motivo."""
    try:
        return FONTES_PRIMARIAS[ticker]()
    except ptax.PtaxIncompleta as exc:
        # Sem a PTAX do trimestre inteiro nao ha taxa media nem fechamento, e
        # converter com um pedaco da serie produziria numero plausivel e errado.
        print(f"  ! {ticker}: {exc}; trimestre nao convertido")
    except Exception as exc:  # pragma: no cover - depende da rede
        print(f"  ! {ticker}: falha na fonte primaria ({exc.__class__.__name__}: {exc})")
    return None


def busca_fundamentos(tickers: list[str]) -> dict[str, dict[str, Any]]:
    """Le as demonstracoes trimestrais de cada ticker.

    Yahoo (yfinance) para todos, exceto os de `FONTES_PRIMARIAS`.

    Devolve {ticker: {"fim": date, "linhas": {chave: valor}}} com os valores ja
    em US$ milhoes. Ticker ausente = falha; nunca levanta por ticker isolado.
    """
    try:
        import yfinance  # type: ignore
    except ImportError:  # pragma: no cover - ambiente sem a dependencia
        raise SystemExit("yfinance nao instalado. Rode: pip install -r requirements-market.txt")

    saida: dict[str, dict[str, Any]] = {}
    for ticker in tickers:
        if ticker in FONTES_PRIMARIAS:
            bruto = busca_primaria(ticker)
            if bruto:
                saida[ticker] = bruto
            continue
        try:
            papel = yfinance.Ticker(ticker)
            bruto = coleta_bruto(
                papel.quarterly_income_stmt,
                papel.quarterly_cashflow,
                papel.quarterly_balance_sheet,
            )
            if bruto is not None:
                # `financialCurrency` e a moeda das DEMONSTRACOES, diferente de
                # `currency`, que e a moeda da COTACAO. Para a Petrobras as duas
                # divergem: demonstracoes em BRL, ADR cotado em USD -- e e
                # justamente essa diferenca que `valida_moeda` precisa ver.
                #
                # Em chamada propria porque `.info` e uma requisicao separada e
                # falha com mais frequencia que as demonstracoes. Se ela cair, a
                # moeda fica None e a defesa passa a ser `valida_escala`.
                try:
                    bruto["moeda"] = papel.info.get("financialCurrency")
                except Exception as exc:  # pragma: no cover - depende da rede
                    print(f"  ! {ticker}: moeda indisponivel ({exc.__class__.__name__})")
                    bruto["moeda"] = None
        except Exception as exc:  # pragma: no cover - depende da rede
            print(f"  ! {ticker}: falha ao consultar ({exc.__class__.__name__}: {exc})")
            continue
        if bruto:
            saida[ticker] = bruto
    return saida


def _valor(df, chaves: list[str], coluna) -> float | None:
    """Primeiro rotulo presente no DataFrame, na coluna pedida."""
    if df is None or getattr(df, "empty", True):
        return None
    for chave in chaves:
        if chave in df.index:
            try:
                v = df.loc[chave, coluna]
            except (KeyError, IndexError):
                continue
            if v is None:
                continue
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            if f == f:  # descarta NaN
                return f
    return None


def _coluna_da_data(df, coluna):
    """A coluna de `df` com a mesma data de `coluna`, ou None."""
    if df is None or getattr(df, "empty", True):
        return None
    alvo = coluna.date() if hasattr(coluna, "date") else coluna
    for c in df.columns:
        if (c.date() if hasattr(c, "date") else c) == alvo:
            return c
    return None


def coleta_bruto(income, cashflow, balance) -> dict[str, Any] | None:
    """Extrai a coluna mais recente das tres demonstracoes, em US$ milhoes."""
    if income is None or getattr(income, "empty", True):
        return None
    coluna = income.columns[0]
    fim = coluna.date() if hasattr(coluna, "date") else coluna

    linhas: dict[str, float | None] = {}
    for chave, rotulos in LINHAS.items():
        fonte = income
        if chave in LINHAS_FLUXO_CAIXA:
            fonte = cashflow
        elif chave in LINHAS_BALANCO:
            fonte = balance
        # A coluna da MESMA data da DRE, nunca "a primeira" do balanco ou da DFC:
        # se o Yahoo ainda nao publicou o balanco do trimestre, a primeira
        # coluna e a do trimestre anterior -- e o saldo velho entraria com o
        # rotulo do novo. Sem a data, o campo fica ausente e `preenche_lacunas`
        # o completa quando a fonte alcancar.
        alvo = coluna if fonte is income else _coluna_da_data(fonte, coluna)
        linhas[chave] = None if alvo is None else _valor(fonte, rotulos, alvo)

    # Lucro dos ultimos 12 meses, somando ate 4 colunas trimestrais. E o que
    # permite ROE e ROA em base anual, comparaveis com o ano fiscal ao lado.
    ttm_lucro = 0.0
    trimestres_somados = 0
    indices = [c.year * 4 + (c.month - 1) // 3 for c in list(income.columns)[:4]]
    seguidos = all(a - b == 1 for a, b in zip(indices, indices[1:], strict=False))
    for col in list(income.columns)[:4]:
        v = _valor(income, LINHAS["lucro_liquido"], col)
        if v is None:
            break
        ttm_lucro += v
        trimestres_somados += 1

    # Trimestres anteriores, para preencher a serie historica de uma vez.
    # Sem isso a secao de series so ficaria util depois de um ano de coleta,
    # capturando um trimestre por execucao.
    anteriores = []
    for col in list(income.columns)[1:]:
        fim_ant = col.date() if hasattr(col, "date") else col
        linhas_ant = {}
        for chave, rotulos in LINHAS.items():
            fonte = income
            if chave in LINHAS_FLUXO_CAIXA:
                fonte = cashflow
            elif chave in LINHAS_BALANCO:
                fonte = balance
            v = _valor(fonte, rotulos, col) if fonte is not None else None
            linhas_ant[chave] = v / 1e6 if v is not None else None
        if linhas_ant.get("receita") is not None:
            anteriores.append({"fim": fim_ant, "linhas": linhas_ant, "ttm": {}})

    # Demonstracoes vem em unidades; o JSON guarda US$ milhoes.
    return {
        "fim": fim,
        "linhas": {k: (v / 1e6 if v is not None else None) for k, v in linhas.items()},
        "ttm": ({"lucro_liquido": ttm_lucro / 1e6} if trimestres_somados == 4 and seguidos else {}),
        "anteriores": anteriores,
    }


# ---------------------------------------------------------------------------
# Traducao para o formato do JSON (funcao pura)
# ---------------------------------------------------------------------------
def ebitda_contabil(linhas: dict[str, Any]) -> float | None:
    """LAIR + juros + depreciacao: a definicao da serie, com impairment deduzido."""
    partes = [linhas.get(c) for c in ("lair", "juros", "depreciacao")]
    if any(p is None for p in partes):
        return None
    return partes[0] + abs(partes[1]) + abs(partes[2])


def explica_ebitda(da_fonte: float | None, linhas: dict[str, Any]) -> str | None:
    """Motivo, se o EBITDA da fonte nao segue a definicao da serie.

    Caso real, BP no 3T26: a fonte dava 14.086 em novembro e 18.431 em dezembro. O
    6-K fecha os dois: LAIR 8.613 + juros 1.120 + D&A 4.353 = 14.086, e a diferenca
    sao os 4.345 de impairment, que a fonte passou a somar de volta.
    """
    contabil = ebitda_contabil(linhas)
    if da_fonte is None or not contabil or abs(da_fonte - contabil) / abs(contabil) <= 0.05:
        return None
    return (f"EBITDA da fonte {da_fonte:.0f} vs LAIR + juros + D&A {contabil:.0f}: "
            "provavel impairment somado de volta")


def monta_trimestre(bruto: dict[str, Any], ttm: dict[str, float] | None = None) -> dict[str, Any]:
    """Converte as linhas das demonstracoes nos campos do nosso JSON."""
    L = bruto["linhas"]
    receita = L.get("receita")
    lucro = L.get("lucro_liquido")

    ebitda = L.get("ebitda")
    if ebitda is None and L.get("ebit") is not None and L.get("depreciacao") is not None:
        # Caminho de reserva: nem toda empresa publica EBITDA como linha.
        ebitda = L["ebit"] + L["depreciacao"]

    capex = L.get("capex")
    if capex is not None:
        capex = -abs(capex)  # o JSON guarda capex negativo

    fco = L.get("fco")
    fcf = L.get("fcf")
    if fcf is None and fco is not None and capex is not None:
        fcf = fco + capex

    divida_liquida = _divida_liquida(L)

    divida_patrimonio = None
    if L.get("divida_total") is not None and L.get("patrimonio"):
        divida_patrimonio = L["divida_total"] / L["patrimonio"] * 100

    margem = None
    if receita and lucro is not None:
        margem = lucro / receita * 100

    # ROE e ROA em base anual (lucro dos ultimos 12 meses). Sem o TTM, o
    # trimestre isolado produziria um retorno ~4x menor e incomparavel com o
    # ano fiscal exibido ao lado.
    lucro_ttm = (ttm or {}).get("lucro_liquido")
    roe = roa = None
    if lucro_ttm is not None:
        if L.get("patrimonio"):
            roe = lucro_ttm / L["patrimonio"] * 100
        if L.get("ativos"):
            roa = lucro_ttm / L["ativos"] * 100

    return {
        "trimestre": rotulo_trimestre(bruto["fim"]),
        "receita": _arredonda(receita, 0),
        "lucro_liquido": _arredonda(lucro, 0),
        "ebitda": _arredonda(ebitda, 0),
        "margem_liquida_pct": _arredonda(margem, 2),
        "fluxo_caixa_operacional": _arredonda(fco, 0),
        "fcf": _arredonda(fcf, 0),
        "capex": _arredonda(capex, 0),
        "dividendos_pagos": _distribuido(L.get("dividendos")),
        "recompras": _distribuido(L.get("recompras")),
        "divida_liquida": _arredonda(divida_liquida, 0),
        "nao_controladores": _arredonda(L.get("nao_controladores"), 0),
        "divida_patrimonio_pct": _arredonda(divida_patrimonio, 1),
        "roe_pct": _arredonda(roe, 2),
        "roa_pct": _arredonda(roa, 2),
    }


def _divida_liquida(L: dict[str, float | None]) -> float | None:
    """Divida bruta (com arrendamentos) menos caixa e aplicacoes de curto prazo.

    UMA definicao para as sete e para todos os periodos. O `Total Debt` do Yahoo
    inclui arrendamentos; a Petrobras (coleta_cvm) soma financiamentos e
    arrendamentos. Nao e o numero que cada empresa destaca -- a BP divulga
    13.870 no 3T26, sem arrendamentos e sem hibridos; aqui sao 26.563 --, e e
    por isso que serve para comparar: as definicoes das empresas divergem
    entre si. Ver `build_dashboard.valida_divida_liquida`.
    """
    if L.get("divida_total") is None:
        return None
    return L["divida_total"] - ((L.get("caixa") or 0.0) + (L.get("investimentos_curto") or 0.0))


def _distribuido(v: float | None) -> int | None:
    """Saida de financiamento -> valor distribuido, positivo. Ausente fica ausente.

    Ausente NAO vira zero: uma linha que a fonte renomeou zeraria a recompra
    em silencio, e "nao houve recompra" e "nao sei" sao afirmacoes diferentes.
    """
    return None if v is None else _arredonda(abs(v), 0)


def _arredonda(v: float | None, casas: int) -> float | int | None:
    if v is None:
        return None
    return int(round(v)) if casas == 0 else round(v, casas)


# ---------------------------------------------------------------------------
# Validacao
# ---------------------------------------------------------------------------
def valida_campos(bloco: dict[str, Any]) -> list[tuple[str, str]]:
    """Faixa de plausibilidade campo a campo. Devolve [(campo, motivo)]."""
    problemas = []
    for campo, (minimo, maximo) in FAIXAS.items():
        v = bloco.get(campo)
        if v is None:
            continue
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v != v:
            problemas.append((campo, "valor nao numerico"))
        elif not (minimo <= v <= maximo):
            problemas.append((campo, f"fora da faixa [{minimo:g}, {maximo:g}]: {v}"))
    return problemas


def valida_coerencia(bloco: dict[str, Any]) -> list[str]:
    """Identidades que as demonstracoes tem de respeitar entre si.

    E a checagem que pega o erro perigoso: um numero plausivel no campo errado.
    """
    avisos: list[str] = []
    receita = bloco.get("receita")
    ebitda = bloco.get("ebitda")
    lucro = bloco.get("lucro_liquido")
    fco = bloco.get("fluxo_caixa_operacional")
    capex = bloco.get("capex")
    fcf = bloco.get("fcf")
    margem = bloco.get("margem_liquida_pct")

    if receita is not None and ebitda is not None and ebitda > receita:
        avisos.append(f"EBITDA ({ebitda}) maior que a receita ({receita})")
    if receita is not None and lucro is not None and lucro > receita:
        avisos.append(f"lucro ({lucro}) maior que a receita ({receita})")
    if None not in (fco, capex, fcf):
        esperado = fco + capex
        if abs(esperado) > 1 and abs(fcf - esperado) / max(abs(esperado), 1) > TOLERANCIA_COERENCIA:
            avisos.append(f"FCF ({fcf}) nao bate com FCO + capex ({esperado:.0f})")
    if None not in (receita, lucro, margem) and receita:
        esperado = lucro / receita * 100
        if abs(margem - esperado) > 0.5:
            avisos.append(f"margem ({margem}%) nao bate com lucro/receita ({esperado:.2f}%)")
    if capex is not None and capex > 0:
        avisos.append(f"capex positivo ({capex}); o JSON guarda capex negativo")
    return avisos


# ---------------------------------------------------------------------------
# Aplicacao
# ---------------------------------------------------------------------------
def _le_trimestre(
    ticker: str, atual: dict[str, Any], bruto: dict[str, Any] | None, rel: Relatorio
) -> dict[str, Any] | None:
    """Trimestre da fonte, ou None se nao ha resposta ou se a moeda ou a escala nao conferem."""
    if not bruto:
        rel.falhas.append({"ticker": ticker, "detalhe": "sem resposta da fonte; bloco mantido"})
        return None

    # Moeda antes de qualquer outra coisa: um bloco na moeda errada passa em
    # todas as demais checagens, porque elas sao invariantes a escala.
    motivo_moeda = valida_moeda(bruto.get("moeda"))
    if motivo_moeda:
        rel.rejeicoes.append({"ticker": ticker, "campo": "moeda", "motivo": motivo_moeda})
        rel.falhas.append({"ticker": ticker, "detalhe": f"{motivo_moeda}; trimestre descartado"})
        return None

    novo = monta_trimestre(bruto, ttm=bruto.get("ttm"))
    motivo_escala = valida_escala(novo.get("receita"), atual.get("receita"))
    if motivo_escala:
        rel.rejeicoes.append({"ticker": ticker, "campo": "escala", "motivo": motivo_escala})
        rel.falhas.append({"ticker": ticker, "detalhe": f"{motivo_escala}; trimestre descartado"})
        return None
    return novo


def _confere_curado(
    ticker: str, atual: dict[str, Any], novo: dict[str, Any], bruto: dict[str, Any], rel: Relatorio
) -> None:
    """Mesmo trimestre: nao sobrescreve, mas confere e reporta."""
    for campo in ("receita", "lucro_liquido", "ebitda"):
        antes, depois = atual.get(campo), novo.get(campo)
        if None in (antes, depois) or not antes:
            continue
        if abs(depois - antes) / abs(antes) > 0.05:
            motivo = f"curado {antes} vs fonte {depois} (>5%)"
            causa = explica_ebitda(depois, bruto["linhas"]) if campo == "ebitda" else None
            rel.divergencias.append({
                "ticker": ticker, "campo": campo, "curado": antes, "fonte": depois,
                "motivo": f"{motivo}; {causa}" if causa else motivo,
            })
    rel.sem_novidade.append({"ticker": ticker, "trimestre": atual["trimestre"]})


def _aprova_trimestre(ticker: str, novo: dict[str, Any], bruto: dict[str, Any], rel: Relatorio) -> bool:
    """Apaga de `novo` os campos fora da faixa e diz se o trimestre pode entrar."""
    problemas = valida_campos(novo)
    for campo, motivo in problemas:
        rel.rejeicoes.append({"ticker": ticker, "campo": campo, "motivo": motivo})
        novo[campo] = None

    incoerencias = valida_coerencia(novo)
    if incoerencias:
        for aviso in incoerencias:
            rel.rejeicoes.append({"ticker": ticker, "campo": "coerencia", "motivo": aviso})
        # Coerencia quebrada derruba a empresa inteira: e sinal de que a
        # fonte mudou de formato, e meio balanco errado e pior que nenhum.
        rel.falhas.append({"ticker": ticker, "detalhe": "demonstracoes incoerentes; trimestre descartado"})
        return False

    if novo.get("receita") is None or novo.get("lucro_liquido") is None:
        rel.falhas.append({"ticker": ticker, "detalhe": "receita ou lucro ausentes; trimestre descartado"})
        return False

    # O numero entra, mas o relatorio avisa: outra definicao de EBITDA na serie
    # distorce EV/EBITDA e a base de 12 meses sem quebrar nenhuma checagem.
    causa = explica_ebitda(novo.get("ebitda"), bruto["linhas"])
    if causa:
        rel.divergencias.append({
            "ticker": ticker, "campo": "ebitda", "fonte": novo["ebitda"],
            "curado": round(ebitda_contabil(bruto["linhas"])),
            "motivo": f"{causa}; conferir com o release antes de confiar no trimestre {novo['trimestre']}",
        })
    return True


def _historico_com_o_que_sai(
    empresa: dict[str, Any], atual: dict[str, Any], bruto: dict[str, Any], rotulo: str
) -> list[dict[str, Any]]:
    """Historico com o trimestre que sai de q_recente e os anteriores que a fonte trouxe."""
    historico = list(empresa.get("historico") or [])
    ja_tem = {h.get("periodo") for h in historico}

    # O trimestre que sai de q_recente e o dado CURADO: entra sempre e tem
    # precedencia sobre a versao da fonte, se as duas existirem.
    saindo = _para_historico(atual)
    historico = [h for h in historico if h.get("periodo") != saindo["periodo"]]
    historico.append(saindo)
    ja_tem.add(saindo["periodo"])

    # Backfill: trimestres anteriores que a fonte trouxe e ainda nao temos.
    for anterior in bruto.get("anteriores") or []:
        candidato = monta_trimestre(anterior)
        periodo = rotulo_historico(candidato["trimestre"])
        if periodo in ja_tem:
            continue
        if not e_mais_novo(rotulo, candidato["trimestre"]):
            continue  # nao guarda no historico algo igual ou mais novo que q_recente
        if valida_coerencia(candidato) or candidato.get("receita") is None:
            continue  # backfill e conveniencia: na duvida, nao entra
        historico.append(_para_historico(candidato))
        ja_tem.add(periodo)

    historico.sort(key=lambda h: ordem_trimestre(h.get("periodo", "")))
    return historico


def _proveniencia(
    empresa: dict[str, Any], atual: dict[str, Any], bruto: dict[str, Any], hoje: date
) -> dict[str, Any]:
    """De onde veio cada bloco do trimestre novo, sem apagar a curadoria anterior."""
    fundamentos = {
        "fonte": bruto.get("fonte") or "Yahoo Finance (demonstracoes trimestrais)",
        "coletado_em": hoje.isoformat(),
        "campos": CAMPOS_DERIVAVEIS,
    }
    # Quando houve conversao de moeda, as taxas usadas ficam gravadas ao
    # lado do numero. Um valor convertido sem a taxa e um valor que ninguem
    # consegue refazer.
    if bruto.get("conversao"):
        fundamentos["conversao"] = bruto["conversao"]
    # Atualiza SO as duas chaves que este passo produz. As outras (a curadoria
    # de recompras da BP, a promocao do ano fiscal) documentam numeros que
    # continuam no arquivo -- apaga-las deixaria o numero sem a origem.
    prov_anterior = dict(empresa.get("proveniencia") or {})
    prov_anterior.pop("preco_realizado", None)
    return {
        **prov_anterior,
        "fundamentos": fundamentos,
        "producao_kboed": {
            "fonte": "release da empresa",
            "trimestre_do_dado": atual["trimestre"],
            "observacao": "carregado do trimestre anterior; atualizar a mao com o release",
        },
    }


def aplica_fundamentos(
    dados: dict[str, Any],
    coletado: dict[str, dict[str, Any]],
    hoje: date | None = None,
) -> tuple[dict[str, Any], Relatorio]:
    """Monta o JSON novo. Nao escreve em disco.

    Devolve (dados_atualizados, relatorio). O dicionario de entrada nao e
    modificado.
    """
    hoje = hoje or date.today()
    rel = Relatorio()
    saida = json.loads(json.dumps(dados))  # copia profunda

    for empresa in saida["empresas"]:
        ticker = empresa["ticker"]
        atual = empresa["q_recente"]

        bruto = coletado.get(ticker)
        novo = _le_trimestre(ticker, atual, bruto, rel)
        if novo is None:
            continue
        rotulo = novo["trimestre"]

        if not e_mais_novo(rotulo, atual["trimestre"]):
            _confere_curado(ticker, atual, novo, bruto, rel)
            continue
        if not _aprova_trimestre(ticker, novo, bruto, rel):
            continue

        # Producao nao sai de demonstracao financeira: preserva e marca.
        novo["producao_kboed"] = atual.get("producao_kboed")

        empresa["historico"] = _historico_com_o_que_sai(empresa, atual, bruto, rotulo)
        empresa["q_recente"] = {c: novo.get(c, atual.get(c)) for c in CAMPOS_TRIMESTRE}
        for c in CAMPOS_CURADOS_NAO_CARREGADOS:
            empresa["q_recente"][c] = None
        empresa["proveniencia"] = _proveniencia(empresa, atual, bruto, hoje)

        rel.novos.append({
            "ticker": ticker, "de": atual["trimestre"], "para": rotulo,
            "receita": novo["receita"], "lucro_liquido": novo["lucro_liquido"],
        })

    return saida, rel


# Campos que `preenche_lacunas` completa em trimestres JA curados, e a faixa de
# cada um. Distribuicoes nasceram depois da serie; nao controladores tambem; e a
# divida liquida tinha buracos deixados de proposito (ver referencia.notas: o
# 1T26 de seis empresas tinha sido curado a mao com outra definicao -- na TTE e
# na EQNR, com o sinal trocado).
CAMPOS_LACUNA: dict[str, tuple[float, float]] = {
    "dividendos_pagos": FAIXA_DISTRIBUICAO,
    "recompras": FAIXA_DISTRIBUICAO,
    "divida_liquida": FAIXAS["divida_liquida"],
    "nao_controladores": FAIXAS["nao_controladores"],
}


def _valores_por_periodo(bruto: dict[str, Any]) -> dict[str, dict[str, float | int | None]]:
    """Os campos de CAMPOS_LACUNA em cada coluna que a fonte trouxe, por periodo "AAAA-QN"."""
    saida: dict[str, dict[str, float | int | None]] = {}
    for bloco in [bruto, *(bruto.get("anteriores") or [])]:
        if bloco.get("fim") is None:
            continue
        linhas = bloco.get("linhas") or {}
        periodo = rotulo_historico(rotulo_trimestre(bloco["fim"]))
        saida[periodo] = {
            "dividendos_pagos": _distribuido(linhas.get("dividendos")),
            "recompras": _distribuido(linhas.get("recompras")),
            "divida_liquida": _arredonda(_divida_liquida(linhas), 0),
            "nao_controladores": _arredonda(linhas.get("nao_controladores"), 0),
        }
    return saida


def preenche_lacunas(
    saida: dict[str, Any], coletado: dict[str, dict[str, Any]], rel: Relatorio
) -> set[str]:
    """Completa campos ausentes em trimestres JA CURADOS. Devolve os tickers tocados.

    Por que um passo separado da promocao: `aplica_fundamentos` so age em
    trimestre NOVO, e campos que nasceram depois (distribuicoes, nao
    controladores) ou que foram anulados por curadoria ficariam vazios por um
    ano -- e o TTM com eles.

    Regras, todas conservadoras:
      * so PREENCHE campo ausente -- nunca sobrescreve um valor existente;
      * casa pelo periodo exato (fim do trimestre da coluna da fonte);
      * so fonte em USD (a Petrobras chega aqui ja convertida pela CVM/PTAX);
      * valor fora da faixa do campo (CAMPOS_LACUNA) e rejeitado, nao gravado.
    """
    tocados: set[str] = set()
    for empresa in saida["empresas"]:
        ticker = empresa["ticker"]
        bruto = coletado.get(ticker)
        if not bruto or (bruto.get("moeda") or "USD").upper() != MOEDA_DEMONSTRACOES:
            continue
        fonte = _valores_por_periodo(bruto)
        alvos = [(rotulo_historico(empresa["q_recente"]["trimestre"]), empresa["q_recente"])]
        alvos += [(h.get("periodo"), h) for h in (empresa.get("historico") or [])]
        for periodo, bloco in alvos:
            valores = fonte.get(periodo)
            if not valores:
                continue
            for campo, (piso, teto) in CAMPOS_LACUNA.items():
                v = valores.get(campo)
                if v is None or bloco.get(campo) is not None:
                    continue
                if not piso <= v <= teto:
                    rel.rejeicoes.append({
                        "ticker": ticker, "campo": campo,
                        "motivo": f"{periodo}: {v} fora da faixa {(piso, teto)}",
                    })
                    continue
                bloco[campo] = v
                rel.preenchidos.append({"ticker": ticker, "periodo": periodo, "campo": campo, "valor": v})
                tocados.add(ticker)
    return tocados


# Bloco anual, na ordem em que aparece no JSON.
CAMPOS_ANUAL = [
    "ano",
    "receita",
    "lucro_liquido",
    "ebitda",
    "margem_liquida_pct",
    "fluxo_caixa_operacional",
    "fcf",
    "capex",
    "dividendos_pagos",
    "recompras",
    "divida_liquida",
    "nao_controladores",
    "divida_patrimonio_pct",
    "roe_pct",
    "roa_pct",
    "producao_kboed",
]
# Fluxos do ano = soma dos quatro trimestres. Saldos = os do 4T.
FLUXOS_ANUAIS = (
    "receita", "lucro_liquido", "ebitda", "fluxo_caixa_operacional",
    "fcf", "capex", "dividendos_pagos", "recompras",
)
SALDOS_DO_4T = ("divida_liquida", "nao_controladores", "divida_patrimonio_pct", "roe_pct", "roa_pct")


def promove_ano_fiscal(empresa: dict[str, Any]) -> int | None:
    """Vira o bloco `anual` quando o 4T de um ano novo chega. Devolve o ano promovido.

    POR QUE ISTO EXISTE. O ano fiscal era curado a mao uma vez e ficava: a chave
    chamava `fy2025` e o rotulo FY2025 estava escrito em ~40 lugares. Em
    fevereiro de 2027, com o 4T26 publicado, o dashboard compararia o trimestre
    de 2026 com o ano de 2025 sem dizer nada -- ou alguem teria de editar o
    ano em quarenta lugares no dia.

    Regra: so com os QUATRO trimestres do ano no arquivo. Fluxo e a soma dos
    quatro (um fluxo ausente em qualquer trimestre deixa o do ano ausente, nao
    parcial); saldo e o do 4T, que e o saldo de fim de ano; ROE e ROA do 4T ja
    estao em base de 12 meses, que no 4T e o proprio ano. A margem e recalculada
    sobre as somas. Producao e a media dos quatro, ou nada.

    Por que somar trimestres e nao ler o 20-F: o 20-F sai semanas depois do 4T
    e o Yahoo nao traz o ano fechado na mesma tabela. A diferenca entre a soma e
    o anual auditado existe (reapresentacoes) e e pequena; fica registrada em
    `proveniencia.anual` para quem audita.
    """
    q = empresa["q_recente"]
    ano, tri = ordem_trimestre(q.get("trimestre", ""))
    if tri != 4 or ano <= (empresa.get("anual") or {}).get("ano", 0):
        return None
    por_periodo = {h.get("periodo"): h for h in (empresa.get("historico") or [])}
    por_periodo[rotulo_historico(q["trimestre"])] = q
    trimestres = [por_periodo.get(f"{ano}-Q{i}") for i in (1, 2, 3, 4)]
    if any(t is None for t in trimestres):
        return None

    novo: dict[str, Any] = {"ano": ano}
    for campo in FLUXOS_ANUAIS:
        valores = [t.get(campo) for t in trimestres]
        novo[campo] = None if any(v is None for v in valores) else sum(valores)
    receita, lucro = novo.get("receita"), novo.get("lucro_liquido")
    novo["margem_liquida_pct"] = _arredonda(lucro / receita * 100, 2) if receita and lucro is not None else None
    for campo in SALDOS_DO_4T:
        novo[campo] = q.get(campo)
    producoes = [t.get("producao_kboed") for t in trimestres]
    novo["producao_kboed"] = None if any(v is None for v in producoes) else round(sum(producoes) / 4)

    empresa["anual"] = {c: novo.get(c) for c in CAMPOS_ANUAL}
    prov = dict(empresa.get("proveniencia") or {})
    prov["anual"] = {
        "fonte": "soma dos quatro trimestres do arquivo (fluxos) e saldo do 4T (balanco)",
        "trimestres": [f"{ano}-Q{i}" for i in (1, 2, 3, 4)],
        "promovido_em": date.today().isoformat(),
    }
    empresa["proveniencia"] = prov
    return ano


def _para_historico(bloco: dict[str, Any]) -> dict[str, Any]:
    """Converte um q_recente no formato de item de `historico`."""
    return {
        "periodo": rotulo_historico(bloco.get("trimestre", "")),
        "receita": bloco.get("receita"),
        "lucro_liquido": bloco.get("lucro_liquido"),
        "ebitda": bloco.get("ebitda"),
        "fluxo_caixa_operacional": bloco.get("fluxo_caixa_operacional"),
        "fcf": bloco.get("fcf"),
        "capex": bloco.get("capex"),
        "dividendos_pagos": bloco.get("dividendos_pagos"),
        "recompras": bloco.get("recompras"),
        "divida_liquida": bloco.get("divida_liquida"),
        "nao_controladores": bloco.get("nao_controladores"),
        "producao_kboed": bloco.get("producao_kboed"),
    }


# ---------------------------------------------------------------------------
# Escrita cirurgica no JSON (preserva a formatacao curada a mao)
#
# O arquivo mantem cada bloco ("anual", "q_recente", "mercado") em UMA linha,
# e numeros com o zero a direita ("preco_acao": 196.60). Isso nao e estetica:
# e o que faz o commit diario da rotina de mercado aparecer como uma linha por
# empresa. Reserializar com json.dump(indent=2) expandiria tudo e trocaria ~500
# linhas de formatacao num arquivo onde a atualizacao muda 7 blocos -- alem de
# transformar 196.60 em 196.6 em campos que ninguem tocou.
#
# Mesmo idioma de update_market_data.reescreve_json, pelo mesmo motivo.
# ---------------------------------------------------------------------------
def serializa_bloco(bloco: dict[str, Any], ordem: list[str]) -> str:
    """Um dict de escalares em uma linha, na ordem canonica do arquivo."""
    return ec.serializa_bloco_canonico(bloco, ordem)


def serializa_historico(itens: list[dict[str, Any]], recuo: str) -> str:
    """Lista de historico: um objeto por linha, para o diff ficar legivel."""
    if not itens:
        return "[]"
    linhas = [f"{recuo}  {serializa_bloco(i, ORDEM_HISTORICO)}" for i in itens]
    return "[\n" + ",\n".join(linhas) + f"\n{recuo}]"


_RE_Q_RECENTE = re.compile(r'("q_recente":\s*)\{[^{}]*\}')
_RE_ANUAL = re.compile(r'("anual":\s*)\{[^{}]*\}')
# O bloco opcional de proveniencia e escrito sempre em UMA linha, o que permite
# reconhece-lo (e substitui-lo em execucoes seguintes) sem regex recursiva.
_RE_HIST_PROV = re.compile(
    r'(\n(\s*)"historico":\s*)(\[[^\[\]]*\])(,\n\s*"proveniencia":\s*\{[^\n]*\})?'
)


def fim_do_trimestre(rotulo: str) -> date | None:
    """Ultimo dia do trimestre a partir de "Q2 2026"."""
    m = re.fullmatch(r"Q([1-4])\s+(\d{4})", str(rotulo).strip())
    if not m:
        return None
    tri, ano = int(m.group(1)), int(m.group(2))
    mes = tri * 3
    ultimo = calendar.monthrange(ano, mes)[1]
    return date(ano, mes, ultimo)


def atualiza_referencia(bruto: str, trimestre: str, hoje: date) -> str:
    """Sincroniza a data de revisao do arquivo.

    Ate 11/2026 isto tambem reescrevia `referencia.periodo_trimestral` com o
    trimestre de quem acabara de ser promovido -- e o arquivo passava a afirmar
    esse trimestre para as SETE empresas, inclusive as que ainda nao tinham
    divulgado. O campo foi removido: o trimestre e de cada empresa e e
    derivado no build (`build_dashboard.trimestres_recentes`). `trimestre` fica
    na assinatura so por compatibilidade com quem chama.
    """
    del trimestre
    return ec.atualiza_campo_data(bruto, hoje)


def reescreve_json(
    bruto: str, saida: dict[str, Any], tickers_novos: set[str], hoje: date,
    anos_promovidos: set[str] = frozenset(),
) -> str:
    """Aplica so os blocos que mudaram, preservando o resto byte a byte.

    O bloco `anual` so e reescrito para quem teve o ano fiscal promovido
    (`anos_promovidos`): reserializar um anual intocado trocaria `11.30` por
    `11.3` em linha que ninguem mudou.
    """
    por_ticker = {e["ticker"]: e for e in saida["empresas"]}
    posicoes = ec.posicoes_dos_tickers(bruto)

    texto = bruto
    # De tras para frente: assim os offsets ja calculados nao se deslocam.
    for ticker, fim_ticker in reversed(posicoes):
        if ticker not in tickers_novos:
            continue
        empresa = por_ticker[ticker]

        # `historico` vem DEPOIS de `q_recente` no arquivo, entao e substituido
        # primeiro -- do contrario o offset de q_recente se deslocaria.
        alvo = _RE_HIST_PROV.search(texto, fim_ticker)
        if alvo is None:
            raise ValueError(f'bloco "historico" nao encontrado para {ticker}')
        recuo = alvo.group(2)
        bloco_hist = serializa_historico(empresa.get("historico") or [], recuo)
        prov = empresa.get("proveniencia")
        bloco_prov = (
            f',\n{recuo}"proveniencia": {json.dumps(prov, ensure_ascii=False)}' if prov else ""
        )
        texto = texto[: alvo.start()] + alvo.group(1) + bloco_hist + bloco_prov + texto[alvo.end():]

        alvo = _RE_Q_RECENTE.search(texto, fim_ticker)
        if alvo is None:
            raise ValueError(f'bloco "q_recente" nao encontrado para {ticker}')
        bloco_q = serializa_bloco(empresa["q_recente"], CAMPOS_TRIMESTRE)
        texto = texto[: alvo.start()] + alvo.group(1) + bloco_q + texto[alvo.end():]

        if ticker in anos_promovidos:
            alvo = _RE_ANUAL.search(texto, fim_ticker)
            if alvo is None:
                raise ValueError(f'bloco "anual" nao encontrado para {ticker}')
            bloco_a = serializa_bloco(empresa["anual"], CAMPOS_ANUAL)
            texto = texto[: alvo.start()] + alvo.group(1) + bloco_a + texto[alvo.end():]

    if tickers_novos:
        texto = atualiza_referencia(texto, "", hoje)
    return texto


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="mostra o que mudaria, sem escrever")
    parser.add_argument("--relatorio", type=Path, help="grava o relatorio em JSON")
    parser.add_argument("--json", type=Path, default=JSON_DADOS, help="caminho do arquivo de dados")
    args = parser.parse_args(argv)

    dados = json.loads(args.json.read_text(encoding="utf-8"))
    tickers = [e["ticker"] for e in dados["empresas"]]

    print(f"Consultando demonstracoes de {len(tickers)} tickers: {', '.join(tickers)}")
    coletado = busca_fundamentos(tickers)

    saida, rel = aplica_fundamentos(dados, coletado)
    tocados = {n["ticker"] for n in rel.novos} | preenche_lacunas(saida, coletado, rel)
    rel.auditoria = {t: b["dfc_financiamento"] for t, b in coletado.items() if b and b.get("dfc_financiamento")}
    anos_promovidos: set[str] = set()
    for empresa in saida["empresas"]:
        if empresa["ticker"] in tocados and promove_ano_fiscal(empresa) is not None:
            anos_promovidos.add(empresa["ticker"])
            print(f"{empresa['ticker']}: ano fiscal promovido para FY{empresa['anual']['ano']}")
    print(rel.resumo())

    if args.relatorio:
        args.relatorio.write_text(
            json.dumps(rel.para_json(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    if not tocados:
        return 0

    if args.dry_run:
        print("\n--dry-run: arquivo NAO foi escrito.")
        return 0

    bruto = args.json.read_text(encoding="utf-8")
    args.json.write_text(
        reescreve_json(bruto, saida, tocados, date.today(), anos_promovidos), encoding="utf-8"
    )
    print(
        f"\n{args.json.name} atualizado: {len(rel.novos)} trimestre(s) novo(s), "
        f"{len(rel.preenchidos)} campo(s) preenchido(s) em trimestres ja curados."
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
