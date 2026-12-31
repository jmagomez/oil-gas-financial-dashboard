#!/usr/bin/env python3
"""Atualiza os dados de MERCADO do indicadores_oleo_gas.json.

Campos atualizados (bloco "mercado" de cada empresa):
    preco_acao, market_cap, pe, dividend_yield_pct

Os dados FUNDAMENTAIS (receita, EBITDA, capex, divida liquida, producao...)
NAO sao tocados: continuam curados a mao a cada balanco. Esta rotina cuida
apenas do que muda todo dia por causa do preco da acao. A unica leitura que
ela faz deles -- nunca escrita -- sao os dividendos pagos, para cruzar o
dividend yield da fonte (ver o principio 4).

Principios de projeto
---------------------
1. Fail-safe. Se um campo nao passa na validacao, o valor ANTERIOR e mantido
   e a rejeicao e reportada. Nunca se escreve um numero suspeito por cima de
   um numero bom.
2. Diff minimo. O JSON e curado a mao, com objetos compactos de uma linha.
   Reserializar com json.dump() inflaria o arquivo de 11 KB para 13 KB e
   trocaria todas as linhas. Por isso a escrita e uma substituicao cirurgica
   de texto: um commit diario mexe em ~9 linhas, e o historico continua legivel.
3. Rede isolada. Toda a rede vive em `busca_cotacoes`. O resto do modulo e
   funcao pura, testavel sem internet (ver tests/test_update_market.py).
4. Nenhuma fonte de mercado se valida sozinha. O dividend yield do Yahoo e
   CRUZADO com uma estimativa independente que ja vive no JSON: dividendos
   pagos em 12 meses (DFC) / market cap. Quando os dois divergem alem da
   regua, o da fonte e DESCARTADO e o campo fica vazio (null) -- o caixa nao
   e copiado para la, porque o campo deixaria de ter uma definicao so. O
   descarte e reportado em `descartes`, nao em `rejeicoes`. Ver `arbitra_yield`.

Uso:
    python3 update_market_data.py                 # atualiza o JSON
    python3 update_market_data.py --dry-run       # so mostra o que mudaria
    python3 update_market_data.py --forcar        # ignora o limite de variacao
    python3 update_market_data.py --relatorio r.json
    python3 update_market_data.py --mesmo-pregao  # carrega mesmo sem pregao novo
    python3 update_market_data.py --intradiario   # aceita o pregao aberto (preco do momento)

Antes de consultar, `calendario_nyse` decide se ha o que carregar: pregao
aberto ou fechamento ja gravado -> nada consultado, nada gravado, relatorio com
`adiado`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import build_dashboard as bd
import escrita_cirurgica as ec
from calendario_nyse import BRASILIA, NOVA_YORK, pregao_aberto, ultimo_pregao_encerrado

RAIZ = Path(__file__).resolve().parent
JSON_DADOS = RAIZ / "indicadores_oleo_gas.json"

# Ordem das chaves dentro do bloco "mercado", preservada na reescrita.
ORDEM_MERCADO = ["market_cap", "pe", "dividend_yield_pct", "preco_acao"]

# Faixas de plausibilidade. Valor fora da faixa e tratado como dado corrompido
# da fonte (simbolo errado, campo ausente virando zero, etc).
FAIXAS: dict[str, tuple[float, float]] = {
    "preco_acao": (1.0, 10_000.0),
    "market_cap": (1_000.0, 5_000_000.0),   # US$ milhoes
    "pe": (0.5, 200.0),
    "dividend_yield_pct": (0.0, 25.0),
}

# Variacao maxima aceita em relacao ao valor anterior, por atualizacao.
# Protege contra desdobramento de acoes, troca de simbolo e erro de unidade:
# nesses casos o numero "novo" e valido isoladamente, mas pula de patamar.
#
# ATENCAO ao efeito colateral: como o valor anterior nunca avanca quando a
# rejeicao acontece, um movimento REAL acima do limite (split, crash, mudanca
# de politica de dividendos) congela o campo para sempre -- toda execucao
# seguinte compara com a mesma base velha e rejeita de novo. Por isso existe
# o --forcar, e por isso o relatorio traz as rejeicoes explicitamente.
#
# O efeito colateral aconteceu de verdade com o dividend yield (BP e PBR
# rejeitados todo dia desde 24/11/2026, presos nos valores de julho), e o
# limite tem um ponto cego simetrico: ele so enxerga SALTO, nunca NIVEL. A
# Shell entrou com yield pela metade (1,58% contra ~3,05% real) porque a queda
# de 3,43% para ~1,6% ficou abaixo dos 60% e foi aceita -- erro de nivel,
# estavel, que nenhum limite de variacao pega. Para o yield, a defesa passou a
# ser o cruzamento com o caixa pago (`arbitra_yield`); o limite de variacao so
# vale onde nao ha com o que cruzar.
VARIACAO_MAX: dict[str, float] = {
    "preco_acao": 0.40,
    "market_cap": 0.40,
    "pe": 0.70,
    "dividend_yield_pct": 0.60,
}

# Campos que sao decimais com 2 casas; market_cap fica inteiro (US$ milhoes).
DECIMAIS = {"pe": 2, "dividend_yield_pct": 2, "preco_acao": 2}


# ---------------------------------------------------------------------------
# Relatorio
# ---------------------------------------------------------------------------
@dataclass
class Relatorio:
    """Acumula o que mudou, o que foi rejeitado e o que falhou."""

    mudancas: list[dict[str, Any]] = field(default_factory=list)
    rejeicoes: list[dict[str, Any]] = field(default_factory=list)
    falhas: list[dict[str, Any]] = field(default_factory=list)
    descartes: list[dict[str, Any]] = field(default_factory=list)
    # Campo que veio vazio da fonte e tinha valor: o anterior fica, mas o e-mail avisa.
    ausencias: list[dict[str, Any]] = field(default_factory=list)
    tickers_ok: list[str] = field(default_factory=list)
    # {ticker: variacao % do ultimo pregao, como a fonte informa}. Nao vai para
    # o JSON: e retrato do dia, so o e-mail usa. Ver `variacao_ultimo_pregao`.
    variacao_dia: dict[str, float] = field(default_factory=dict)
    # Data (ISO) do pregao a que os precos se referem -- `ultimo_pregao_encerrado`
    # na hora da consulta. Nao e a data em que a rotina rodou.
    pregao: str | None = None

    def mudou(self, ticker: str, campo: str, antes: float | None, depois: float | None) -> None:
        var = ((depois - antes) / abs(antes) * 100) if (antes and depois is not None) else None
        self.mudancas.append(
            {"ticker": ticker, "campo": campo, "antes": antes, "depois": depois, "var_pct": var}
        )

    def rejeitou(self, ticker: str, campo: str, valor: Any, motivo: str, mantido: Any) -> None:
        self.rejeicoes.append(
            {"ticker": ticker, "campo": campo, "valor": valor, "motivo": motivo, "mantido": mantido}
        )

    def falhou(self, ticker: str, motivo: str) -> None:
        self.falhas.append({"ticker": ticker, "motivo": motivo})

    def descartou(
        self, ticker: str, campo: str, decisao: DecisaoYield, caixa: float | None, novo: bool
    ) -> None:
        """Valor da fonte que nao passou no cruzamento; o campo fica vazio.

        `novo` separa os dois casos que o e-mail trata diferente, sem tabela de
        razao de ADS por ticker -- o criterio e o proprio dado:

        * novo=True: ontem o campo tinha numero e hoje a fonte deixou de ser
          critica (ou nao ha como cruzar e nao ha anterior). A fonte MUDOU, ou a
          janela de caixa quebrou: vai para "Exige atencao".
        * novo=False: o campo ja estava vazio por descarte anterior. E a
          caracteristica estavel (o descasamento de ADS do Yahoo para BP, Shell
          e Petrobras): vai para as ressalvas, numa linha so e sem os numeros
          do dia -- numero que muda todo dia num bloco de "caracteristicas
          estaveis" e contradicao, e o leitor aprende a nao ler.
        """
        self.descartes.append(
            {
                "ticker": ticker,
                "campo": campo,
                "valor_fonte": decisao.valor_fonte,
                "valor_caixa": None if caixa is None else round(caixa, 2),
                "razao": None if decisao.razao is None else round(decisao.razao, 2),
                "novo": novo,
                "motivo": decisao.motivo,
            }
        )

    def resumo(self) -> str:
        linhas: list[str] = []
        if self.mudancas:
            linhas.append(f"{len(self.mudancas)} valor(es) atualizado(s):")
            for m in sorted(self.mudancas, key=lambda x: (x["ticker"], x["campo"])):
                var = f" ({m['var_pct']:+.2f}%)" if m["var_pct"] is not None else ""
                linhas.append(f"  {m['ticker']:<5} {m['campo']:<20} {m['antes']} -> {m['depois']}{var}")
        else:
            linhas.append("Nenhum valor mudou.")
        if self.rejeicoes:
            linhas.append(f"{len(self.rejeicoes)} valor(es) rejeitado(s) (mantido o anterior):")
            for r in self.rejeicoes:
                linhas.append(f"  {r['ticker']:<5} {r['campo']:<20} {r['valor']!r}: {r['motivo']}")
        if self.descartes:
            linhas.append(f"{len(self.descartes)} valor(es) da fonte descartado(s) (campo vazio):")
            for d_ in self.descartes:
                linhas.append(
                    f"  {d_['ticker']:<5} {d_['campo']:<20} fonte {d_['valor_fonte']!r}, caixa "
                    f"{d_['valor_caixa']!r} ({'NOVO' if d_['novo'] else 'ja conhecido'}): {d_['motivo']}"
                )
        if self.ausencias:
            linhas.append(f"{len(self.ausencias)} campo(s) que a fonte nao trouxe (mantido o anterior):")
            for a_ in self.ausencias:
                linhas.append(f"  {a_['ticker']:<5} {a_['campo']:<20} mantido {a_['mantido']!r}")
        if self.falhas:
            linhas.append(f"{len(self.falhas)} ticker(s) sem dado:")
            for f_ in self.falhas:
                linhas.append(f"  {f_['ticker']:<5} {f_['motivo']}")
        return "\n".join(linhas)

    def para_json(self) -> dict[str, Any]:
        return {
            "gerado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "tickers_ok": self.tickers_ok,
            "mudancas": self.mudancas,
            "rejeicoes": self.rejeicoes,
            "falhas": self.falhas,
            "descartes": self.descartes,
            "ausencias": self.ausencias,
            "variacao_dia": self.variacao_dia,
            "pregao": self.pregao,
        }


# ---------------------------------------------------------------------------
# Camada de rede (unico ponto que fala com a internet)
# ---------------------------------------------------------------------------
# Tentativas extras quando NENHUM ticker responde na primeira consulta (ver
# docstring de `busca_cotacoes`). Cada posicao e a espera, em segundos, antes
# da proxima tentativa -- duas tentativas extras, nao mais: o workflow nao tem
# timeout proprio, mas esperar minutos a mais por um bloqueio que pode nao ser
# transitorio tambem tem custo.
ESPERA_ENTRE_TENTATIVAS_S: tuple[float, ...] = (20.0, 60.0)


def busca_cotacoes(tickers: list[str]) -> dict[str, dict[str, float | None]]:
    """Busca dados de mercado no Yahoo Finance via yfinance.

    Devolve {ticker: {campo: valor|None}}. Ticker ausente do dicionario =
    falha total naquele simbolo. Nao levanta excecao por ticker individual:
    uma indisponibilidade pontual nao pode derrubar a rotina inteira.

    RATE LIMIT DO CRUMB DO YAHOO, medido em producao (dezembro/2026). O
    yfinance negocia um "crumb" antes de responder qualquer ticker; quando o
    Yahoo limita essa negociacao (HTTP 429, "Crumb fetch rate-limited"), TODOS
    os tickers da execucao falham em seguida com 401 "Invalid Crumb" -- nao e
    falha pontual de simbolo, e falha do passo que precede toda consulta. Os
    runs #105-#109, #117, #120 e #121 do workflow `atualiza-mercado.yml`
    cairam assim, intercalados com runs OK minutos ou horas depois -- padrao
    mais compativel com bloqueio por IP do pool de runners do GitHub Actions
    (variavel por runner) do que com a taxa de pedido deste script (sao so 7
    tickers).

    Por isso esta funcao tenta a CONSULTA INTEIRA de novo, com espera, antes
    de devolver vazio -- mas SEM ilusao sobre o que isso resolve: se o
    bloqueio for por IP, tentar de novo no MESMO runner (mesmo IP, mesmo
    processo) nao muda o IP nem o crumb negociado, so gasta
    `sum(ESPERA_ENTRE_TENTATIVAS_S)` segundos a mais. A segunda tentativa so
    ajuda na fatia dos casos em que o 429 e transitorio o bastante para passar
    minutos depois -- e e exatamente por isso que a maioria dos runs vermelhos
    listados acima tinha um run OK do lado. Quando nao passa, quem recupera o
    dado e a proxima execucao agendada ou uma reexecucao manual, que ja era a
    pratica usada (ver runs "Manually run" na mesma janela dos runs
    vermelhos) -- esta funcao nao substitui isso, so reduz quantas vezes e
    preciso recorrer a ela.
    """
    try:
        import yfinance  # type: ignore
    except ImportError:  # pragma: no cover - ambiente sem a dependencia
        raise SystemExit(
            "yfinance nao instalado. Rode: pip install -r requirements-market.txt"
        ) from None

    def _consulta_uma_vez() -> dict[str, dict[str, float | None]]:
        saida: dict[str, dict[str, float | None]] = {}
        for ticker in tickers:
            try:
                info = yfinance.Ticker(ticker).info or {}
            except Exception as exc:  # pragma: no cover - depende da rede
                print(f"  ! {ticker}: falha ao consultar ({exc.__class__.__name__}: {exc})")
                continue
            if not info:  # pragma: no cover - depende da rede
                print(f"  ! {ticker}: resposta vazia")
                continue
            saida[ticker] = extrai_campos(info)
        return saida

    saida = _consulta_uma_vez()  # pragma: no cover - depende da rede
    for tentativa, espera in enumerate(ESPERA_ENTRE_TENTATIVAS_S, start=1):  # pragma: no cover - depende da rede
        if saida:
            break
        print(
            f"  ! nenhum ticker respondeu (possivel rate limit do crumb do Yahoo); "
            f"nova tentativa em {espera:.0f}s ({tentativa}/{len(ESPERA_ENTRE_TENTATIVAS_S)})"
        )
        time.sleep(espera)
        saida = _consulta_uma_vez()
    return saida


def _primeiro(info: dict[str, Any], *chaves: str) -> float | None:
    """Primeiro valor numerico presente entre varias chaves alternativas."""
    for chave in chaves:
        valor = info.get(chave)
        if isinstance(valor, (int, float)) and not isinstance(valor, bool):
            return float(valor)
    return None


# Faixa de plausibilidade do dividend yield CALCULADO, em pontos percentuais.
#
# NAO e a mesma coisa que FAIXAS["dividend_yield_pct"], que vai de 0 a 25: la o
# piso e zero de proposito, porque empresa que nao paga dividendo tem yield
# zero DE VERDADE. Esta faixa julga o resultado de uma divisao, e serve para
# erro grosseiro de unidade -- nao para descasamento fino (ver a armadilha de
# ADR no docstring abaixo, que passa por esta faixa sem ser notada).
YIELD_PLAUSIVEL_PCT = (0.5, 50.0)


def _yield_plausivel(valor: float) -> bool:
    minimo, maximo = YIELD_PLAUSIVEL_PCT
    return minimo <= valor <= maximo


def normaliza_yield(info: dict[str, Any], preco: float | None) -> float | None:
    """Devolve o dividend yield em pontos percentuais.

    ORDEM DE PREFERENCIA, e por que ela mudou.

    A versao anterior comecava pelo calculo explicito `taxa / preco`, com o
    argumento de que taxa e preco nao tem ambiguidade de unidade -- ao
    contrario de `dividendYield`, que o yfinance ja devolveu como fracao
    (0.0278) e como percentual (2.78) em versoes diferentes. O argumento
    estava certo sobre a ambiguidade de escala e errado sobre o resto: o
    calculo explicito troca uma ambiguidade por outra.

    ARMADILHA DE ADR, encontrada em producao com a BP. O
    `trailingAnnualDividendRate` veio 0.34, que e o dividendo anual por acao
    ORDINARIA, enquanto `preco` e por ADS -- e 1 ADS da BP equivale a 6 acoes
    ordinarias (Form 20-F; 2025 pagou 8,000 + 8,000 + 8,320 + 8,320 centavos
    por ordinaria, ou 195,84 centavos por ADS). A divisao dava 0,76% em vez de
    ~4,7%: erro de 6x, do tamanho exato da razao do ADS.

    O detalhe que importa: 0,76% esta DENTRO de qualquer faixa de
    plausibilidade razoavel. Nao ha teto nem piso absoluto que pegue isso, e
    por isso a correcao nao e uma faixa -- e a ordem das fontes.

    `trailingAnnualDividendYield` resolve a ambiguidade de ESCALA (e sempre
    fracao), e por isso vem primeiro. Esta funcao so trata escala.

    CORRECAO DE UMA AFIRMACAO ANTERIOR, desmentida pela producao. A versao
    anterior deste texto dizia que esse campo "nao tem risco de razao de ADR"
    porque o Yahoo o calcula "sobre a mesma base do preco que ele publica".
    Nao calcula: BP (ADS = 6 ordinarias), Shell (ADS = 2) e Petrobras (ADS = 2,
    dividendo em BRL) continuaram chegando errados DEPOIS da troca de ordem --
    0,77%, ~1,6% e ~23% -- porque o numerador segue na base da acao ordinaria
    (e da moeda local) e o denominador na do ADS. Trocar a ordem das fontes
    nunca podia consertar isso: todas as fontes do Yahoo partem do mesmo par
    taxa/preco descasado.

    Quem trata o NIVEL e `arbitra_yield`, que cruza este numero com os
    dividendos pagos em 12 meses. Esta funcao continua devolvendo o que o
    Yahoo diz, so que em pontos percentuais.
    """
    # 1) Yield pronto, em fracao, coerente com o preco do proprio Yahoo.
    fracao = _primeiro(info, "trailingAnnualDividendYield")
    if fracao is not None:
        convertido = fracao * 100
        if fracao == 0 or _yield_plausivel(convertido):
            return convertido

    # 2) Calculo explicito. Vulneravel a razao de ADR; pega erro grosseiro.
    taxa = _primeiro(info, "trailingAnnualDividendRate", "dividendRate")
    if taxa is not None and preco:
        calculado = taxa / preco * 100
        if taxa == 0 or _yield_plausivel(calculado):
            return calculado

    # 3) Campo ambiguo, desambiguado por magnitude: nenhuma major de oleo e gas
    #    paga menos de 0,5% nem mais de 50%, entao <= 0.5 so pode ser fracao.
    bruto = _primeiro(info, "dividendYield")
    if bruto is None:
        return None
    return bruto * 100 if bruto <= 0.5 else bruto


# Regua do cruzamento: razao maxima entre o yield de caixa e o do Yahoo para os
# dois contarem como o mesmo fenomeno. Vem de dados reais (08/12/2026):
#   - quem esta certo diverge de 1,0x a 1,03x (XOM, CVX, EQNR, TTE) -- pago e
#     declarado andam juntos na maior parte do tempo;
#   - o descasamento de ADS e sempre >= 2x (Shell 1,93x, BP ~6x);
#   - a Petrobras paga num ano e declara em outro: declarado e pago chegam a
#     ~1,4x sem que haja erro.
# 1,35x e a mesma regua de `build_dashboard.validate` (que acusa a divergencia
# na tela); a igualdade entre as duas e travada em tests/test_update_market.py.
RAZAO_MAX_CRUZAMENTO = 1.35

ORIGEM_FONTE = "fonte"
# Valor da fonte que nao passou no cruzamento: o campo fica VAZIO (null).
#
# Ate 12/12/2026 a rotina gravava ali o proprio yield de caixa ("ORIGEM_CAIXA").
# Tres problemas com isso: (1) a coluna "Dividend yield (mercado)" passava a
# misturar duas definicoes -- declarado para XOM/CVX/EQNR/TTE, caixa pago para
# BP/SHEL/PBR -- sob o mesmo rotulo; (2) um numero DERIVADO ficava gravado no
# JSON curado, copia exata de `derivados.dividend_yield_caixa_pct`, que o build
# ja calcula; (3) o detector de ADR do `build_dashboard.validate` ficou cego,
# porque passou a comparar o caixa com ele mesmo. Vazio diz a verdade: a fonte
# de mercado nao tem um yield critico para essas empresas. Quem precisa de um
# yield (cartao, e-mail, grafico, radar) ja le o de caixa primeiro.
ORIGEM_DESCARTADO = "descartado"


@dataclass(frozen=True)
class DecisaoYield:
    """O que fazer com o dividend yield que o Yahoo devolveu."""

    valor: float | None
    origem: str  # ORIGEM_FONTE | ORIGEM_DESCARTADO
    cruzado: bool  # houve estimativa independente para comparar?
    razao: float | None = None  # caixa / fonte, quando ambos existem
    valor_fonte: float | None = None
    motivo: str = ""


def yield_de_caixa_pct(empresa: dict[str, Any], market_cap: float | None) -> float | None:
    """Dividendos pagos em 12 meses / market cap, em %. None se nao ha base.

    Reusa `build_dashboard.calcular_ttm` -- a MESMA janela e a mesma regra de
    ausencia (janela incompleta => None) que alimentam o yield de caixa do
    dashboard e do e-mail. Duas definicoes do mesmo numero e como se acumula
    divergencia.

    Zero ou negativo devolve None, nao 0: para uma major de petroleo, zero
    dividendo em 12 meses e muito mais provavelmente linha ausente na fonte do
    que suspensao real -- e uma referencia zerada so serviria para substituir um
    numero bom por outro ruim.
    """
    if not market_cap or market_cap <= 0:
        return None
    if not empresa.get("q_recente"):
        return None
    ttm = bd.calcular_ttm(empresa)
    if ttm is None:
        return None
    pago = ttm.get("dividendos_pagos")
    if pago is None or pago <= 0:
        return None
    return pago / market_cap * 100.0


def arbitra_yield(bruto: float | None, caixa: float | None) -> DecisaoYield:
    """Decide entre o yield do Yahoo e o de caixa. Funcao pura.

    - Sem caixa: nao ha com o que cruzar. Devolve o da fonte, `cruzado=False`
      -- e quem chama mantem as defesas antigas (faixa + limite de variacao).
    - Fonte ausente: nada a gravar; o valor anterior fica (caminho antigo).
    - Dentro da regua: o do Yahoo vale. Ele mede o dividendo DECLARADO (e o
      mais proximo do que o investidor ve), o de caixa mede o PAGO.
    - Fora da regua: o da fonte e DESCARTADO e o campo fica vazio; a razao fica
      registrada. Razao perto de 2 ou de 6 e a razao do ADS; fora disso,
      suspeite de moeda (Petrobras). O yield de caixa NAO e gravado no lugar --
      ver ORIGEM_DESCARTADO.
    """
    if caixa is None:
        return DecisaoYield(bruto, ORIGEM_FONTE, cruzado=False)
    if bruto is None:
        return DecisaoYield(None, ORIGEM_FONTE, cruzado=True, motivo="fonte sem dividend yield")
    if bruto > 0:
        razao = caixa / bruto
        if 1 / RAZAO_MAX_CRUZAMENTO <= razao <= RAZAO_MAX_CRUZAMENTO:
            return DecisaoYield(bruto, ORIGEM_FONTE, cruzado=True, razao=razao)
        return DecisaoYield(
            None, ORIGEM_DESCARTADO, cruzado=True, razao=razao, valor_fonte=bruto,
            motivo=(
                f"yield da fonte {bruto:.2f}% diverge do de caixa em 12 meses {caixa:.2f}% "
                f"(razao {razao:.2f}x, limite {RAZAO_MAX_CRUZAMENTO}x) -- tipico de razao de ADS "
                "ou de moeda diferente entre dividendo e preco"
            ),
        )
    # Fonte diz zero e o caixa diz que houve pagamento: o zero nao e critico.
    return DecisaoYield(
        None, ORIGEM_DESCARTADO, cruzado=True, valor_fonte=bruto,
        motivo=f"fonte informa yield {bruto:.2f}% mas houve dividendo pago nos ultimos 12 meses",
    )


# Acima disto, a "variacao do dia" de uma major integrada e mais provavelmente
# erro de dado (fechamento anterior de outra classe, split nao ajustado) do que
# mercado. So afeta a coluna do e-mail: o valor vira "—", nada e gravado.
VAR_DIA_MAX_PCT = 25.0


def variacao_ultimo_pregao(info: dict[str, Any]) -> float | None:
    """Variacao % do ultimo pregao: fechamento (ou ultimo preco) / fechamento anterior.

    Por que nao a diferenca entre duas execucoes da rotina (o que o e-mail usava
    ate 12/12/2026): execucao nao e pregao. Uma reexecucao no mesmo dia dava
    "—" para as sete; um dia de falha fazia a coluna "Var. dia" mostrar dois
    pregoes somados. O par preco/fechamento anterior vem da MESMA resposta da
    fonte, entao mede exatamente um pregao, rode a rotina quando rodar.

    Calculado, e nao lido de `regularMarketChangePercent`: esse campo ja veio
    como fracao e como percentual em versoes diferentes do yfinance -- a mesma
    armadilha de escala do dividend yield (ver `normaliza_yield`).

    So com `regularMarketPrice`/`currentPrice`: quando o preco cai para o
    proprio `previousClose` (ver `extrai_campos`), a conta daria 0% falso.
    """
    preco = _primeiro(info, "regularMarketPrice", "currentPrice")
    anterior = _primeiro(info, "regularMarketPreviousClose", "previousClose")
    if preco is None or not anterior or anterior <= 0 or preco <= 0:
        return None
    var = (preco / anterior - 1) * 100
    return round(var, 2) if abs(var) <= VAR_DIA_MAX_PCT else None


def extrai_campos(info: dict[str, Any]) -> dict[str, float | None]:
    """Traduz o dicionario cru do Yahoo para o formato do nosso JSON.

    `var_dia_pct` nao e campo do JSON (nao esta em ORDEM_MERCADO): segue so
    para o relatorio da execucao.
    """
    preco = _primeiro(info, "regularMarketPrice", "currentPrice", "previousClose")
    market_cap = _primeiro(info, "marketCap")
    return {
        "preco_acao": preco,
        # Yahoo devolve market cap em unidades; nosso JSON guarda US$ milhoes.
        "market_cap": market_cap / 1e6 if market_cap is not None else None,
        "pe": _primeiro(info, "trailingPE"),
        "dividend_yield_pct": normaliza_yield(info, preco),
        "var_dia_pct": variacao_ultimo_pregao(info),
    }


# ---------------------------------------------------------------------------
# Companhia com duas classes de acao negociadas (funcao pura)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SegundaClasse:
    """Classe que o `marketCap` do Yahoo avalia pelo preco da outra."""

    simbolo: str
    ads_principal: float  # ADS equivalentes da classe do nosso ticker
    ads_segunda: float


# Petrobras: o Yahoo multiplica TODAS as acoes pelo preco do ADR ordinario (PBR),
# e a preferencial (PBR-A) vale menos. Em 24/12/2026: 105.559 / 16,38 = 6.444 mi
# de ADS, que e o total ON + PN. Quantidades do art. 4 do Estatuto Social
# (7.442.231.382 ON e 5.446.501.379 PN); cada ADS vale duas acoes.
SEGUNDA_CLASSE: dict[str, SegundaClasse] = {
    "PBR": SegundaClasse("PBR-A", 7_442_231_382 / 2, 5_446_501_379 / 2),
}

# Folga entre o total de ADS implicito no `marketCap` e o do Estatuto. Fora dela
# a fonte mudou de criterio (ou o capital mudou): corrigir seria corrigir em dobro.
FOLGA_TOTAL_ADS = 0.02
# Uma classe valer menos da metade ou mais de uma vez e meia a outra e dado errado.
RAZAO_ENTRE_CLASSES = (0.5, 1.5)


def soma_classes(
    cotacoes: dict[str, dict[str, float | None]],
) -> dict[str, dict[str, float | None]]:
    """Troca o market cap das companhias de SEGUNDA_CLASSE pela soma das classes.

    Devolve so os tickers do painel (a segunda classe sai do dicionario). Sem o
    preco da segunda classe, o market cap vira None e `aplica_cotacoes` mantem o
    anterior: gravar o valor da fonte faria o numero saltar ~5% e voltar no dia
    seguinte, por mudanca de definicao e nao de preco.
    """
    saida = {t: dict(c) for t, c in cotacoes.items()}
    for ticker, classe in SEGUNDA_CLASSE.items():
        segunda = saida.pop(classe.simbolo, None) or {}
        principal = saida.get(ticker)
        if not principal:
            continue
        preco, cap = principal.get("preco_acao"), principal.get("market_cap")
        if not preco or not cap:
            continue
        total = classe.ads_principal + classe.ads_segunda
        if abs(cap * 1e6 / preco / total - 1) > FOLGA_TOTAL_ADS:
            print(f"::warning::{ticker}: o market cap da fonte nao e mais preco x total de acoes; "
                  "usado como veio. Conferir SEGUNDA_CLASSE.")
            continue
        preco_2 = segunda.get("preco_acao")
        minimo, maximo = RAZAO_ENTRE_CLASSES
        if not preco_2 or not minimo <= preco_2 / preco <= maximo:
            print(f"::warning::{ticker}: sem preco utilizavel de {classe.simbolo} ({preco_2!r}); "
                  "market cap anterior mantido.")
            principal["market_cap"] = None
            continue
        principal["market_cap"] = (classe.ads_principal * preco + classe.ads_segunda * preco_2) / 1e6
    return saida


# ---------------------------------------------------------------------------
# Validacao e arredondamento (funcoes puras)
# ---------------------------------------------------------------------------
def arredonda(campo: str, valor: float) -> float | int:
    if campo == "market_cap":
        return int(round(valor))
    return round(valor, DECIMAIS.get(campo, 2))


def valida(
    campo: str, novo: Any, anterior: Any, forcar: bool = False, cruzado: bool = False
) -> tuple[bool, str]:
    """Decide se `novo` pode substituir `anterior`. Devolve (aceito, motivo).

    Com `forcar`, a faixa de plausibilidade continua valendo mas o limite de
    variacao e ignorado -- e a saida para destravar um campo congelado depois
    de um movimento real grande (split, crash, corte de dividendo).

    `cruzado` tem o mesmo efeito sobre o limite de variacao, por outro motivo:
    o valor ja foi conferido contra uma estimativa independente (ver
    `arbitra_yield`), que e um teste mais forte que "nao mudou muito desde
    ontem". Pior: o valor ANTERIOR e justamente o que pode estar errado --
    comparar um yield correto com um errado preso no arquivo rejeitaria o
    correto. A faixa de plausibilidade continua valendo nos dois casos.
    """
    if novo is None:
        return False, "campo ausente na resposta da fonte"
    if not isinstance(novo, (int, float)) or isinstance(novo, bool):
        return False, f"tipo inesperado ({type(novo).__name__})"
    if novo != novo or novo in (float("inf"), float("-inf")):  # NaN / infinito
        return False, "valor nao finito"

    minimo, maximo = FAIXAS[campo]
    if not (minimo <= novo <= maximo):
        return False, f"fora da faixa plausivel [{minimo:g}, {maximo:g}]"

    if not (forcar or cruzado) and isinstance(anterior, (int, float)) and anterior:
        variacao = abs(novo - anterior) / abs(anterior)
        limite = VARIACAO_MAX[campo]
        if variacao > limite:
            return False, (
                f"variacao de {variacao * 100:.1f}% acima do limite de "
                f"{limite * 100:.0f}% (possivel split, troca de simbolo ou erro de unidade). "
                "Se o movimento for real, rode com --forcar"
            )
    return True, ""


def aplica_cotacoes(
    dados: dict[str, Any],
    cotacoes: dict[str, dict[str, float | None]],
    forcar: bool = False,
) -> tuple[dict[str, dict[str, float | int]], Relatorio]:
    """Calcula o novo bloco "mercado" de cada empresa. Nao escreve nada em disco.

    Devolve ({ticker: bloco_mercado_final}, relatorio).
    """
    rel = Relatorio()
    finais: dict[str, dict[str, float | int]] = {}

    for empresa in dados["empresas"]:
        ticker = empresa["ticker"]
        atual = dict(empresa["mercado"])
        finais[ticker] = atual

        recebido = cotacoes.get(ticker)
        if not recebido:
            rel.falhou(ticker, "sem resposta da fonte; bloco mantido integralmente")
            continue

        if recebido.get("var_dia_pct") is not None:
            rel.variacao_dia[ticker] = recebido["var_dia_pct"]

        houve_campo_valido = False
        ausentes: list[tuple[str, str, Any]] = []
        for campo in ORDEM_MERCADO:
            bruto = recebido.get(campo)
            anterior = atual.get(campo)
            decisao = None
            if campo == "dividend_yield_pct":
                # market_cap vem antes do yield em ORDEM_MERCADO: o cruzamento
                # usa o valor de hoje, ja validado.
                caixa = yield_de_caixa_pct(empresa, atual.get("market_cap"))
                decisao = arbitra_yield(bruto, caixa)
                if decisao.origem == ORIGEM_DESCARTADO:
                    rel.descartou(ticker, campo, decisao, caixa, novo=anterior is not None)
                    if anterior is not None:
                        rel.mudou(ticker, campo, anterior, None)
                        atual[campo] = None
                    houve_campo_valido = True
                    continue
                if not decisao.cruzado and anterior is None and bruto is not None:
                    # Sem caixa para cruzar E sem anterior: o limite de variacao
                    # nao tem com o que comparar. E exatamente o estado de BP,
                    # Shell e Petrobras (campo vazio por descarte) se a janela de
                    # caixa quebrar -- gravar aqui seria aceitar 0,77% na BP sem
                    # nenhuma conferencia. Fica vazio, e o e-mail pede acao.
                    rel.descartou(
                        ticker, campo,
                        DecisaoYield(
                            None, ORIGEM_DESCARTADO, cruzado=False, valor_fonte=bruto,
                            motivo=("sem dividendos pagos em 12 meses para cruzar e sem valor "
                                    "anterior: nao ha como conferir o da fonte"),
                        ),
                        None, novo=True,
                    )
                    houve_campo_valido = True
                    continue
                bruto = decisao.valor
            ok, motivo = valida(
                campo, bruto, anterior, forcar=forcar, cruzado=bool(decisao and decisao.cruzado)
            )
            if not ok:
                if bruto is not None:
                    rel.rejeitou(ticker, campo, bruto, motivo, anterior)
                elif anterior is not None:
                    ausentes.append((campo, motivo, anterior))
                continue
            houve_campo_valido = True
            novo = arredonda(campo, float(bruto))
            if novo != anterior:
                rel.mudou(ticker, campo, anterior, novo)
                atual[campo] = novo

        if houve_campo_valido:
            rel.tickers_ok.append(ticker)
            # O Yahoo omite o P/E de quem deu prejuizo em 12 meses. Manter o anterior
            # calado deixaria um multiplo velho ao lado do preco de hoje, para sempre.
            for campo, motivo, anterior in ausentes:
                rel.ausencias.append(
                    {"ticker": ticker, "campo": campo, "motivo": motivo, "mantido": anterior}
                )
        else:
            rel.falhou(ticker, "nenhum campo passou na validacao; bloco mantido")

    return finais, rel


# ---------------------------------------------------------------------------
# Escrita cirurgica no JSON (preserva a formatacao curada a mao)
# ---------------------------------------------------------------------------
def _formata_numero(campo: str, valor: float | int | None) -> str:
    """Reproduz o estilo do arquivo: market cap inteiro, o resto com 2 casas fixas.

    O JSON curado escreve "ev_ebitda": 6.00 e "preco_acao": 42.00 -- com o zero
    a direita. repr() devolveria 6.0 e 42.0 e sujaria o diff de linhas que nao
    mudaram de valor.
    """
    if valor is None:
        return "null"  # yield descartado: ver ORIGEM_DESCARTADO
    if campo == "market_cap":
        return str(int(round(float(valor))))
    return f"{float(valor):.{DECIMAIS.get(campo, 2)}f}"


def serializa_mercado(bloco: dict[str, float | int]) -> str:
    return ec.serializa_bloco_canonico(bloco, ORDEM_MERCADO, formata=_formata_numero)


_RE_MERCADO = re.compile(r'("mercado":\s*)\{[^{}]*\}')


def reescreve_json(bruto: str, finais: dict[str, dict[str, float | int]]) -> str:
    """Substitui apenas as linhas "mercado" de cada empresa, na ordem do arquivo."""
    posicoes = ec.posicoes_dos_tickers(bruto)

    saida = bruto
    # De tras para frente: assim os offsets ja calculados nao se deslocam.
    for ticker, fim_ticker in reversed(posicoes):
        if ticker not in finais:
            continue
        alvo = _RE_MERCADO.search(saida, fim_ticker)
        if alvo is None:
            raise ValueError(f'bloco "mercado" nao encontrado para {ticker}')
        saida = saida[: alvo.start()] + alvo.group(1) + serializa_mercado(finais[ticker]) + saida[alvo.end():]
    return saida


def atualiza_datas(bruto: str, hoje: date, pregao: date | None = None) -> str:
    """Sincroniza as datas da `referencia`.

    `atualizado_em` e a data em que o arquivo mudou (hoje). O snapshot de
    mercado e `pregao_mercado` sao a data do PREGAO a que os precos se referem:
    a carga de sabado de manha traz o fechamento de sexta, e ate 12/12/2026 a
    nota dizia "snapshot de mercado em 12/12" para o fechamento de 11/12.
    Sem `pregao` (chamada antiga), cai para hoje, como antes.
    """
    pregao = pregao or hoje
    bruto = ec.atualiza_campo_data(bruto, hoje)
    bruto = ec.atualiza_pregao_mercado(bruto, pregao)
    br = pregao.strftime("%d/%m/%Y")
    return re.sub(r"(snapshot' de mercado em )\d{2}/\d{2}/\d{4}", rf"\g<1>{br}", bruto)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _agora() -> datetime:
    """Relogio de `main`, isolado para os testes fixarem a hora."""
    return datetime.now(timezone.utc)


def _diagnostico_do_yfinance() -> None:
    """Compara a versao instalada do yfinance com a candidata, em --dry-run.

    Por que pendurado aqui, e nao num passo novo de workflow: o GitHub App que
    escreve neste repositorio nao tem a permissao `workflows` e nao pode cria-lo
    (403, "refusing to allow a GitHub App to create or update workflow"). A
    entrada `dry_run` de atualiza-mercado.yml ja existe e ja chega aqui como
    `--dry-run`, entao o diagnostico fica a um disparo manual de distancia sem
    que nenhum arquivo de workflow mude.

    Por que em --dry-run e nao sempre: `--dry-run` quer dizer "mostre o que
    mudaria sem gravar", e uma troca de versao da biblioteca de cotacao e
    exatamente isso. Alem de ser acao humana deliberada -- na rotina agendada o
    padrao e `dry_run: false` --, o que torna aceitavel o custo de instalar a
    candidata, alguns minutos.

    Nao roda sob pytest (a suite nao pode depender de rede nem de pip) e pode
    ser desligado com SEM_DIAGNOSTICO_YFINANCE=1.
    """
    if "pytest" in sys.modules or os.environ.get("SEM_DIAGNOSTICO_YFINANCE"):
        return
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import diagnostico_yfinance
    except Exception as exc:  # noqa: BLE001
        print(f"\n[diagnostico do yfinance] indisponivel: {type(exc).__name__}: {exc}")
        return
    print()
    try:
        diagnostico_yfinance.main()
    except Exception as exc:  # noqa: BLE001
        # Diagnostico que derruba a rotina que ele deveria apenas informar seria
        # pior do que diagnostico nenhum.
        print(f"[diagnostico do yfinance] falhou: {type(exc).__name__}: "
              f"{str(exc)[:200]}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="mostra o que mudaria, sem escrever")
    parser.add_argument("--forcar", action="store_true",
                        help="ignora o limite de variacao (destrava campo congelado apos movimento real)")
    parser.add_argument("--relatorio", type=Path, help="grava o relatorio em JSON no caminho indicado")
    parser.add_argument("--json", type=Path, default=JSON_DADOS, help="caminho do arquivo de dados")
    parser.add_argument("--intradiario", action="store_true",
                        help="roda mesmo com o pregao de Nova York aberto (grava preco intradiario)")
    parser.add_argument("--mesmo-pregao", action="store_true",
                        help="consulta mesmo que o fechamento do ultimo pregao ja esteja no arquivo")
    args = parser.parse_args(argv)

    if args.dry_run:
        # Antes de tudo, e nao no fim: com o pregao aberto, ou sem mudanca desde a
        # ultima carga, a rotina retorna cedo e o diagnostico nunca rodava.
        _diagnostico_do_yfinance()

    agora = _agora()
    bruto = args.json.read_text(encoding="utf-8")
    dados = json.loads(bruto)

    def _nao_carrega(motivo: str, pregao: date | None = None) -> int:
        """Carga que nao acontece: nada consultado, nada gravado, sem e-mail.

        `adiado` e a marca que o workflow le para pular o e-mail; o resto do
        relatorio mantem as chaves que o resumo do commit le.
        """
        prefixo = "::notice::" if os.environ.get("GITHUB_ACTIONS") else ""
        print(f"{prefixo}Carga nao realizada -- {motivo}")
        if args.relatorio:
            corpo = dict(Relatorio(pregao=pregao and pregao.isoformat()).para_json(), adiado=motivo)
            args.relatorio.write_text(json.dumps(corpo, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
        return 0

    if pregao_aberto(agora) and not args.intradiario:
        hora_ny = agora.astimezone(NOVA_YORK).strftime("%H:%M")
        return _nao_carrega(
            f"pregao de Nova York aberto ({hora_ny} ET): o preco seria intradiario, nao o "
            "fechamento. A proxima carga pega o fechamento."
        )

    pregao = ultimo_pregao_encerrado(agora)
    ja_no_arquivo = dados.get("referencia", {}).get("pregao_mercado")
    if ja_no_arquivo == pregao.isoformat() and not args.mesmo_pregao and not args.intradiario:
        # Feriado, fim de semana ou cron que disparou duas vezes depois do mesmo
        # sino: o Yahoo devolveria o fechamento que ja esta gravado.
        return _nao_carrega(
            f"sem pregao novo: o fechamento de {pregao.strftime('%d/%m/%Y')} ja esta no arquivo.",
            pregao,
        )

    tickers = [e["ticker"] for e in dados["empresas"]]

    print(f"Consultando {len(tickers)} tickers: {', '.join(tickers)}")
    extras = [c.simbolo for t, c in SEGUNDA_CLASSE.items() if t in tickers]
    cotacoes = soma_classes(busca_cotacoes(tickers + extras))

    finais, rel = aplica_cotacoes(dados, cotacoes, forcar=args.forcar)
    # Com --intradiario o preco e do pregao em curso, nao de um fechamento.
    rel.pregao = None if pregao_aberto(agora) else pregao.isoformat()
    print(rel.resumo())

    if args.relatorio:
        args.relatorio.write_text(
            json.dumps(rel.para_json(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    # Falha so quando NENHUM ticker respondeu: nesse caso a fonte caiu ou mudou
    # de formato, e e melhor o workflow ficar vermelho do que passar batido.
    if not rel.tickers_ok:
        print("\nERRO: nenhum ticker retornou dado valido. Arquivo nao foi alterado.", file=sys.stderr)
        return 1

    if not rel.mudancas:
        print("\nNada a escrever.")
        return 0

    novo = atualiza_datas(
        reescreve_json(bruto, finais),
        # Data de Brasilia, e nao a do runner (UTC): a carga de 29/12/2026, as
        # 23h57, saiu como "atualizados em 30/12/2026".
        agora.astimezone(BRASILIA).date(),
        None if pregao_aberto(agora) else pregao,
    )

    # Rede de seguranca: o texto reescrito tem de continuar sendo JSON valido e
    # so pode diferir do original nos campos de mercado e nas datas.
    conferido = json.loads(novo)
    # zip() truncaria em silencio se a reescrita comesse uma empresa.
    if len(dados["empresas"]) != len(conferido["empresas"]):
        raise AssertionError(
            f"reescrita mudou o numero de empresas: {len(dados['empresas'])} -> {len(conferido['empresas'])}"
        )
    # "producao_kboed" nao existe no nivel da empresa (vive dentro de anual /
    # q_recente), entao a checagem antiga comparava None com None e nao valia nada.
    # strict=True e seguro: o AssertionError acima ja garante o mesmo tamanho.
    for antes, depois in zip(dados["empresas"], conferido["empresas"], strict=True):
        if antes.get("ticker") != depois.get("ticker"):
            raise AssertionError(
                f"reescrita trocou a ordem dos tickers: {antes.get('ticker')} -> {depois.get('ticker')}"
            )
        for chave in ("anual", "q_recente", "historico", "fontes", "nome", "pais", "ticker"):
            if antes.get(chave) != depois.get(chave):
                raise AssertionError(f"reescrita alterou campo nao-mercado em {antes['ticker']}: {chave}")
        # A conferencia que faltava, e a unica que pega bloco TROCADO de empresa.
        # As de cima garantem que nada fora de "mercado" mudou; nenhuma garantia
        # que o "mercado" gravado em cada empresa e o calculado para ELA. Numa
        # troca entre companhias todos os campos nao-mercado batem, o arquivo
        # continua JSON valido, e o erro so aparece quando um analista estranha
        # o multiplo de alguem.
        if depois.get("mercado") != finais.get(depois.get("ticker")):
            raise AssertionError(
                f"bloco de mercado gravado em {depois.get('ticker')} nao e o calculado para "
                f"essa empresa: {depois.get('mercado')} != {finais.get(depois.get('ticker'))}"
            )

    if args.dry_run:
        print("\n--dry-run: arquivo NAO foi escrito.")
        return 0

    args.json.write_text(novo, encoding="utf-8")
    print(f"\n{args.json.name} atualizado.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
