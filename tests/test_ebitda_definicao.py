"""O EBITDA da fonte mudou de definicao no meio da serie (BP, 3T26)."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import update_fundamentals as uf

SNAPSHOT = Path(__file__).resolve().parent / "fixtures" / "indicadores_snapshot.json"

# Forms 6-K da BP, 3T26, US$ milhoes.
BP_3T26 = {"lair": 8613.0, "juros": 1120.0, "depreciacao": 4353.0}
IMPAIRMENT = 4345.0


def test_a_conta_da_bp_fecha_nas_duas_definicoes():
    assert uf.ebitda_contabil(BP_3T26) == 14_086
    assert uf.ebitda_contabil(BP_3T26) + IMPAIRMENT == 18_431


def test_explica_so_quando_difere():
    assert uf.explica_ebitda(14_086, BP_3T26) is None
    assert "impairment" in uf.explica_ebitda(18_431, BP_3T26)


def test_sem_as_tres_linhas_nao_conclui_nada():
    assert uf.explica_ebitda(18_431, {**BP_3T26, "juros": None}) is None
    assert uf.explica_ebitda(None, BP_3T26) is None


def _dados_com(q):
    dados = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    dados["empresas"] = [e for e in dados["empresas"] if e["ticker"] == "XOM"]
    dados["empresas"][0]["q_recente"].update(q)
    return dados


def _linhas(ebitda):
    return dict(BP_3T26, receita=68_399.0, lucro_liquido=4_696.0, ebitda=ebitda,
                fco=14_829.0, capex=-2_964.0, fcf=11_865.0)


def _aplica(dados, ebitda):
    coleta = {"XOM": {"fim": date(2026, 9, 30), "linhas": _linhas(ebitda), "ttm": None}}
    return uf.aplica_fundamentos(dados, coleta)[1]


def test_no_mesmo_trimestre_a_divergencia_vem_explicada():
    dados = _dados_com({"trimestre": "Q3 2026", "receita": 68_399, "lucro_liquido": 4_696,
                        "ebitda": 14_086})
    (d,) = _aplica(dados, 18_431.0).divergencias
    assert "curado 14086" in d["motivo"] and "impairment" in d["motivo"]


def test_trimestre_novo_com_outra_definicao_avisa():
    rel = _aplica(_dados_com({"trimestre": "Q2 2026"}), 18_431.0)
    assert [d["campo"] for d in rel.divergencias] == ["ebitda"]
    assert "conferir com o release" in rel.divergencias[0]["motivo"]


def test_trimestre_novo_na_mesma_definicao_nao_avisa():
    assert _aplica(_dados_com({"trimestre": "Q2 2026"}), 14_086.0).divergencias == []
