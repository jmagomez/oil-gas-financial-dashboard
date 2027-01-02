"""Leitura das respostas do Yahoo, com os numeros medidos no runner em 02/01/2027. Sem rede."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

import cotacoes_yahoo as cy

NY = ZoneInfo("America/New_York")
PREGAO = date(2026, 12, 31)


def _ts(d: date, hora=9, minuto=30) -> int:
    return int(datetime(d.year, d.month, d.day, hora, minuto, tzinfo=NY).timestamp())


def _resposta(preco=163.73, barras=(("2026-12-30", 161.81), ("2026-12-31", 163.73)), proventos=(),
              moeda="USD"):
    dias = [date.fromisoformat(d) for d, _ in barras]
    return {"chart": {"result": [{
        "meta": {"regularMarketPrice": preco, "regularMarketTime": _ts(PREGAO, 16, 1),
                 "exchangeTimezoneName": "America/New_York", "currency": moeda},
        "timestamp": [_ts(d) for d in dias],
        "indicators": {"quote": [{"close": [f for _, f in barras]}]},
        "events": {"dividends": {str(i): {"date": _ts(date.fromisoformat(d)), "amount": v}
                                 for i, (d, v) in enumerate(proventos)}},
    }]}}


def _datas(*pares):
    return tuple((date.fromisoformat(d), v) for d, v in pares)


XOM = (("2026-02-12", 1.03), ("2026-05-15", 1.03), ("2026-08-17", 1.03), ("2026-11-16", 1.07))
TTE = (("2025-12-31", 0.995), ("2026-03-31", 0.974), ("2026-09-30", 1.021), ("2026-12-31", 0.954))


def test_grafico_da_preco_fechamento_anterior_e_pregao():
    g = cy.le_grafico(_resposta(proventos=XOM))
    assert (g.preco, g.anterior, g.pregao) == (163.73, 161.81, PREGAO)
    assert g.proventos[0] == (date(2026, 2, 12), 1.03)


def test_barra_nula_nao_vira_fechamento_anterior():
    g = cy.le_grafico(_resposta(barras=(("2026-12-29", 162.84), ("2026-12-30", None), ("2026-12-31", 163.73))))
    assert g.anterior == 162.84


@pytest.mark.parametrize("resposta", [
    {}, {"chart": {"result": None, "error": {"code": "Not Found"}}}, _resposta(moeda="BRL"), _resposta(preco=0),
])
def test_resposta_sem_cotacao_em_dolar_e_recusada(resposta):
    with pytest.raises(cy.RespostaInvalida):
        cy.le_grafico(resposta)


def test_serie_usa_o_periodo_mais_recente_e_ignora_bloco_vazio():
    item = lambda d, v: {"asOfDate": d, "reportedValue": {"raw": v}, "currencyCode": "USD"}  # noqa: E731
    resposta = {"timeseries": {"result": [
        {"meta": {}}, {cy.ACOES: [item("2026-06-30", 4_111_911_960), None, item("2026-09-30", 4_079_222_444)]},
    ]}}
    assert cy.le_serie(resposta, cy.ACOES) == (date(2026, 9, 30), 4_079_222_444, "USD")
    assert cy.le_serie({"timeseries": {"result": [{"meta": {}}]}}, cy.ACOES) is None
    with pytest.raises(cy.RespostaInvalida):
        cy.le_serie({"finance": {"error": "Unauthorized"}}, cy.ACOES)


@pytest.mark.parametrize("simbolo, preco, acoes, esperado", [
    ("XOM", 163.73, 4_079_222_444, 667_891),   # igual ao que o Yahoo publicava
    ("CVX", 215.87, 1_951_253_686, 421_217),   # idem
    ("BP", 44.43, 15_453_548_807, 114_434),    # um ADS = 6 ordinarias
    ("SHEL", 99.26, 5_699_084_708, 282_846),   # um ADS = 2
])
def test_market_cap_e_preco_vezes_acoes_por_papel(simbolo, preco, acoes, esperado):
    c = cy.monta_cotacao(simbolo, cy.Grafico(preco, None, PREGAO, ()), (date(2026, 9, 30), acoes, "USD"))
    assert c["market_cap"] == pytest.approx(esperado, abs=1)


def test_papel_desconhecido_ou_sem_acoes_fica_sem_market_cap():
    g = cy.Grafico(30.0, None, PREGAO, ())
    assert cy.monta_cotacao("E", g, (date(2026, 9, 30), 3e9, "EUR"))["market_cap"] is None
    assert cy.monta_cotacao("XOM", g, None)["market_cap"] is None


def test_yield_de_proventos_na_base_do_ads():
    bp = _datas(("2026-02-20", 0.499), ("2026-05-15", 0.499), ("2026-08-14", 0.52), ("2026-11-13", 0.52))
    c = cy.monta_cotacao("BP", cy.Grafico(44.43, None, PREGAO, bp), None)
    assert c["dividend_yield_pct"] == pytest.approx(4.59, abs=0.01)  # o Yahoo dava 0,77
    assert c["motivo_sem_yield"] == ""


def test_pagamento_faltando_nao_vira_yield_menor():
    """Sem o de junho, a soma daria 3,47% na TotalEnergies; o caixa pago diz 4,55%."""
    soma, motivo = cy.proventos_de_12_meses(_datas(*TTE), PREGAO)
    assert soma is None and "31/03/2026 e 30/09/2026" in motivo


@pytest.mark.parametrize("pregao, esperado", [
    (date(2026, 12, 31), 4.16),
    (date(2027, 2, 11), 4.16),   # vespera da nova data ex: a de 12/02/2026 ainda conta
    (date(2027, 2, 16), 4.16),   # 369 dias depois e sem a nova: continua
])
def test_soma_nao_oscila_perto_da_data_ex(pregao, esperado):
    assert cy.proventos_de_12_meses(_datas(*XOM), pregao)[0] == pytest.approx(esperado)


def test_quinto_pagamento_tira_o_mais_antigo():
    soma, _ = cy.proventos_de_12_meses(_datas(*XOM, ("2027-02-11", 1.07)), date(2027, 2, 11))
    assert soma == pytest.approx(1.03 + 1.03 + 1.07 + 1.07)


def test_empresa_sem_provento_tem_yield_zero():
    assert cy.proventos_de_12_meses((), PREGAO) == (0.0, "")


def test_provento_futuro_nao_conta():
    assert cy.proventos_de_12_meses(_datas(*XOM, ("2027-01-15", 9.0)), PREGAO)[0] == pytest.approx(4.16)


def test_busca_se_identifica_alterna_servidor_e_sobrevive_sem_as_acoes(monkeypatch, capsys):
    urls = []

    def falso(url, agente):
        assert agente == "projeto/1.0"
        urls.append(url)
        if "timeseries" in url:
            raise OSError("HTTP 500")
        return _resposta(proventos=XOM)

    monkeypatch.setattr(cy, "_le_json", falso)
    c = cy.busca("XOM", "projeto/1.0", tentativa=1)
    assert c["preco_acao"] == 163.73 and c["market_cap"] is None
    assert all(cy.SERVIDORES[1] in u for u in urls)
    assert "numero de acoes indisponivel" in capsys.readouterr().out


def test_grafico_fora_do_ar_devolve_none(monkeypatch, capsys):
    monkeypatch.setattr(cy, "_le_json", lambda *_: {"chart": {"result": None}})
    assert cy.busca("XOM", "projeto/1.0") is None
    assert "falha ao consultar" in capsys.readouterr().out


def test_moeda_do_balanco_vem_do_ativo_total(monkeypatch):
    """`quarterlyTotalRevenue` chega vazia: lida dela, a moeda seria None para as sete."""
    pedidos = []

    def le(url, agente):
        pedidos.append(url)
        item = {"asOfDate": "2026-09-30", "reportedValue": {"raw": 147_216_000_000.0}, "currencyCode": "USD"}
        return {"timeseries": {"result": [{"meta": {}, "quarterlyTotalAssets": [item]}]}}

    monkeypatch.setattr(cy, "_le_json", le)
    assert cy.moeda_das_demonstracoes("EQNR", "robo") == "USD"
    assert "type=quarterlyTotalAssets" in pedidos[0]
