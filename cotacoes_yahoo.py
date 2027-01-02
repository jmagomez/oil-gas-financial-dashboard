"""Preco, acoes e proventos do Yahoo Finance, sem `.info`. Usado por dois repositorios.

O original mora em jmagomez/oil-gas-financial-dashboard; o
benchmarking-petrobras-pares-poc tem uma copia identica. Mude aqui e copie o arquivo inteiro.

Por que nao `yfinance.Ticker(t).info`
-------------------------------------
Esse caminho exige um `crumb`, e o Yahoo nega o crumb a quem se identifica. Medido em
02/01/2027, na mesma maquina e no mesmo minuto: HTTP 429 para o robo identificado, 200 para a
biblioteca imitando o Chrome. Os dois enderecos daqui respondem 200 ao robo que diz quem e.

O que sai de cada um
--------------------
  grafico diario   preco do ultimo pregao, fechamento anterior e proventos por data ex. Tudo por
                   ADS e em dolar: some o descasamento que deixava o yield da BP seis vezes menor.
  serie contabil   acoes ordinarias no fim do ultimo trimestre publicado.

  valor de mercado = preco x acoes do ultimo balanco / ordinarias por ADS

As acoes sao as da data do balanco, a mesma da divida liquida que entra no EV. A recompra feita
depois so aparece no balanco seguinte.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

SERVIDORES = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
GRAFICO = "https://{host}/v8/finance/chart/{simbolo}?range=13mo&interval=1d&events=div"
SERIE = (
    "https://{host}/ws/fundamentals-timeseries/v1/finance/timeseries/{simbolo}"
    "?symbol={simbolo}&type={tipo}&period1={de}&period2={ate}"
)
ACOES = "quarterlyOrdinarySharesNumber"
# So serve para ler a moeda do balanco. A receita nao serviria: `quarterlyTotalRevenue` vem vazia
# para as sete (medido em 02/01/2027), e lucro pode ser negativo.
ATIVO = "quarterlyTotalAssets"

# Quantas acoes ordinarias vale o papel negociado em Nova York (Form 20-F de cada empresa).
# Simbolo fora da lista fica sem valor de mercado: supor 1 erraria por um multiplo inteiro.
ORDINARIAS_POR_PAPEL: dict[str, int] = {
    "XOM": 1, "CVX": 1, "SHEL": 2, "BP": 6, "EQNR": 1, "TTE": 1, "PBR": 2, "PBR-A": 2,
}

# Contagem de acoes mais velha que isto merece aviso: ja saiu outro balanco.
DIAS_ACOES_VELHAS = 200

# Proventos: a janela passa um pouco de 12 meses porque a data ex anda alguns dias de um ano
# para o outro. Cinco pagamentos trimestrais cobrem 364 dias; quatro, 273.
JANELA_PROVENTOS = timedelta(days=380)
AMPLITUDE_MAXIMA = timedelta(days=330)
# As empresas do painel pagam por trimestre. Vao maior que este e pagamento faltando no historico
# do Yahoo, como o de junho/2026 da TotalEnergies: o yield sairia 25% menor.
VAO_MAXIMO = timedelta(days=135)


class RespostaInvalida(ValueError):
    """O Yahoo respondeu, mas sem o que se pediu."""


@dataclass(frozen=True)
class Grafico:
    preco: float
    anterior: float | None
    pregao: date
    proventos: tuple[tuple[date, float], ...]


def _positivo(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < float("inf")


# ---------------------------------------------------------------------------
# Leitura das respostas (funcoes puras)
# ---------------------------------------------------------------------------
def le_grafico(resposta: dict[str, Any]) -> Grafico:
    try:
        r = resposta["chart"]["result"][0]
        meta = r["meta"]
        fuso = ZoneInfo(meta["exchangeTimezoneName"])
        pregao = datetime.fromtimestamp(meta["regularMarketTime"], fuso).date()
        preco, moeda = meta["regularMarketPrice"], meta["currency"]
        fechamentos = r["indicators"]["quote"][0]["close"]
        dias = [datetime.fromtimestamp(t, fuso).date() for t in r["timestamp"]]
    except (KeyError, IndexError, TypeError) as exc:
        raise RespostaInvalida(f"grafico incompleto ({type(exc).__name__}: {exc})") from exc
    if moeda != "USD":
        raise RespostaInvalida(f"cotacao em {moeda}, e o painel e em dolar")
    if not _positivo(preco):
        raise RespostaInvalida(f"preco {preco!r}")
    anteriores = [f for d, f in zip(dias, fechamentos, strict=True) if d < pregao and _positivo(f)]
    eventos = ((r.get("events") or {}).get("dividends") or {}).values()
    proventos = sorted(
        (datetime.fromtimestamp(e["date"], fuso).date(), float(e["amount"]))
        for e in eventos if _positivo(e.get("amount"))
    )
    return Grafico(float(preco), anteriores[-1] if anteriores else None, pregao, tuple(proventos))


def le_serie(resposta: dict[str, Any], tipo: str) -> tuple[date, float, str | None] | None:
    """(data-base, valor, moeda) do periodo mais recente, ou None se a serie veio vazia."""
    try:
        blocos = resposta["timeseries"]["result"]
        itens = [i for b in blocos for i in b.get(tipo) or [] if i]
        lidos = [(date.fromisoformat(i["asOfDate"]), i["reportedValue"]["raw"], i.get("currencyCode"))
                 for i in itens]
    except (KeyError, TypeError, ValueError) as exc:
        raise RespostaInvalida(f"{tipo}: {exc}") from exc
    validos = [i for i in lidos if _positivo(i[1])]
    return max(validos, key=lambda i: i[0]) if validos else None


def proventos_de_12_meses(
    proventos: tuple[tuple[date, float], ...], pregao: date
) -> tuple[float | None, str]:
    """(soma por papel, "") ou (None, motivo) quando falta pagamento no historico."""
    janela = [(d, v) for d, v in proventos if pregao - JANELA_PROVENTOS < d <= pregao]
    while len(janela) > 1 and janela[-1][0] - janela[0][0] >= AMPLITUDE_MAXIMA:
        janela.pop(0)
    if not janela:
        return 0.0, ""
    datas = [d for d, _ in janela] + [pregao]
    inicio, fim = max(zip(datas, datas[1:], strict=False), key=lambda par: par[1] - par[0])
    if fim - inicio > VAO_MAXIMO:
        return None, (
            f"falta pagamento no histórico do Yahoo entre {inicio:%d/%m/%Y} e {fim:%d/%m/%Y}"
        )
    return sum(v for _, v in janela), ""


def monta_cotacao(
    simbolo: str, grafico: Grafico, acoes: tuple[date, float, str | None] | None
) -> dict[str, Any]:
    """O que as rotinas de mercado consomem. Campo sem base sai None, nunca estimado."""
    por_papel = ORDINARIAS_POR_PAPEL.get(simbolo)
    cap = None
    if acoes and por_papel:
        cap = grafico.preco * acoes[1] / por_papel / 1e6
    soma, motivo = proventos_de_12_meses(grafico.proventos, grafico.pregao)
    return {
        "preco_acao": grafico.preco,
        "fechamento_anterior": grafico.anterior,
        "market_cap": cap,
        "dividend_yield_pct": None if soma is None else soma / grafico.preco * 100,
        "motivo_sem_yield": motivo,
        "pregao": grafico.pregao,
        "acoes_em": acoes[0] if acoes else None,
    }


# ---------------------------------------------------------------------------
# Rede
# ---------------------------------------------------------------------------
def _le_json(url: str, agente: str) -> dict[str, Any]:  # pragma: no cover - rede
    pedido = urllib.request.Request(url, headers={"User-Agent": agente})
    with urllib.request.urlopen(pedido, timeout=60) as resposta:
        return json.load(resposta)


def _serie(simbolo: str, tipo: str, host: str, agente: str):
    agora = datetime.now(timezone.utc)
    url = SERIE.format(
        host=host, simbolo=quote(simbolo), tipo=tipo,
        de=int((agora - timedelta(days=500)).timestamp()), ate=int(agora.timestamp()),
    )
    return le_serie(_le_json(url, agente), tipo)


def moeda_das_demonstracoes(simbolo: str, agente: str) -> str | None:
    """Moeda do ultimo balanco trimestral, ou None se a serie nao informar."""
    lida = _serie(simbolo, ATIVO, SERVIDORES[1], agente)
    return lida[2] if lida else None


def busca(simbolo: str, agente: str, tentativa: int = 0) -> dict[str, Any] | None:
    """Cotacao de um papel, ou None (com o motivo impresso). Alterna o servidor a cada tentativa."""
    host = SERVIDORES[tentativa % len(SERVIDORES)]
    try:
        grafico = le_grafico(_le_json(GRAFICO.format(host=host, simbolo=quote(simbolo)), agente))
    except (OSError, ValueError) as exc:  # HTTPError e URLError sao OSError; JSON ruim, ValueError
        print(f"  ! {simbolo}: falha ao consultar ({type(exc).__name__}: {exc})")
        return None
    try:
        acoes = _serie(simbolo, ACOES, host, agente)
    except (OSError, ValueError) as exc:
        print(f"  ! {simbolo}: numero de acoes indisponivel ({type(exc).__name__}: {exc})")
        acoes = None
    if acoes and (grafico.pregao - acoes[0]).days > DIAS_ACOES_VELHAS:
        print(f"::warning::{simbolo}: acoes de {acoes[0]:%d/%m/%Y}; ja deve haver balanco mais novo.")
    return monta_cotacao(simbolo, grafico, acoes)
