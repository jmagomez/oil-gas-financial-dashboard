"""1T26 + 2T26 + 3T26 = 9M26 publicado pela empresa.

O trimestre curado errado passa em todas as checagens de coerencia (FCF = FCO + capex,
EBITDA <= receita, margem): so o acumulado do proprio documento o denuncia. Foi assim que
apareceram o lucro do 1T26 da ExxonMobil (4.470 em vez de 4.183) e o da Chevron (2.290 em
vez de 2.210), em 23/12/2026. Petrobras fica fora: aqui ela esta em dolar convertido.
"""

import json
from pathlib import Path

import pytest

DADOS = json.loads(
    (Path(__file__).resolve().parents[1] / "indicadores_oleo_gas.json").read_text(encoding="utf-8")
)
# US$ milhoes. ExxonMobil: 8-K de 30/10/2026; Chevron: 10-Q de 30/09/2026; Shell, BP e
# Equinor: 6-K do 3T26; TotalEnergies: demonstracoes do 3T26.
NOVE_MESES = {
    "XOM": {"receita": 308193, "lucro_liquido": 34121, "fluxo_caixa_operacional": 57910, "capex": -20175},
    "CVX": {"receita": 179992, "lucro_liquido": 24206, "fluxo_caixa_operacional": 41161, "capex": -12612},
    "SHEL": {"receita": 257203, "lucro_liquido": 28573, "fluxo_caixa_operacional": 48538, "capex": -15366},
    "BP": {"receita": 189759, "lucro_liquido": 12449, "fluxo_caixa_operacional": 28547, "capex": -9293},
    "EQNR": {"receita": 95275, "lucro_liquido": 10489, "fluxo_caixa_operacional": 22229, "capex": -8860},
    "TTE": {"receita": 168472, "lucro_liquido": 19511, "fluxo_caixa_operacional": 29609, "capex": -13302},
}


def _trimestre(empresa, periodo):
    q = empresa["q_recente"]
    tri, ano = q["trimestre"].split()
    if f"{ano}-{tri}" == periodo:
        return q
    return next(h for h in empresa["historico"] if h["periodo"] == periodo)


@pytest.mark.parametrize("ticker", sorted(NOVE_MESES))
def test_trimestres_de_2026_fecham_com_os_nove_meses(ticker):
    empresa = next(e for e in DADOS["empresas"] if e["ticker"] == ticker)
    for campo, total in NOVE_MESES[ticker].items():
        soma = sum(_trimestre(empresa, f"2026-Q{i}")[campo] for i in (1, 2, 3))
        # 2: arredondamento de tres parcelas publicadas em milhoes.
        assert abs(soma - total) <= 2, f"{campo}: {soma} x {total}"
