"""O diagnostico nao pode aprovar o que nao mediu, nem deixar de rodar calado."""
from __future__ import annotations

import copy

import pytest

import diagnostico_yfinance as dy
import update_market_data as umd

_INFO = dict({c: 10.0 for c in dy.CHAVES}, total_de_chaves=100, dividendYield=0.03)


def _sonda(versao):
    return {"versao": versao, "erros": [],
            "info": {t: copy.deepcopy(_INFO) for t in dy.TICKERS}}


def _rodar(monkeypatch, tmp_path, inst, cand):
    resumo = tmp_path / "resumo.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(resumo))
    monkeypatch.setattr(dy, "sondar", lambda: inst)
    monkeypatch.setattr(dy, "sondar_candidata", lambda versao: cand)
    return dy.main(), resumo.read_text(encoding="utf-8")


def test_iguais_aprova(monkeypatch, tmp_path):
    codigo, texto = _rodar(monkeypatch, tmp_path, _sonda("1.7.0"), _sonda("1.9.0"))
    assert codigo == 0 and "APROVADO" in texto


def test_rede_fora_nas_duas_e_inconclusivo(monkeypatch, tmp_path):
    a, b = _sonda("1.7.0"), _sonda("1.9.0")
    for lado in (a, b):
        lado["info"] = {t: {"erro": "HTTP 429"} for t in dy.TICKERS}
    codigo, texto = _rodar(monkeypatch, tmp_path, a, b)
    assert codigo == 1 and "INCONCLUSIVO" in texto and "APROVADO" not in texto


def test_info_vazio_nao_e_medicao(monkeypatch, tmp_path):
    a, b = _sonda("1.7.0"), _sonda("1.9.0")
    for lado in (a, b):
        lado["info"]["PBR"] = {"total_de_chaves": 0}
    assert "INCONCLUSIVO" in _rodar(monkeypatch, tmp_path, a, b)[1]


def test_mesma_versao_nao_e_aprovacao(monkeypatch, tmp_path):
    texto = _rodar(monkeypatch, tmp_path, _sonda("1.9.0"), _sonda("1.9.0"))[1]
    assert "NADA A COMPARAR" in texto and "APROVADO" not in texto


@pytest.mark.parametrize("valor,sinal", [(3.0, "troca de escala"), (None, "chave ausente")])
def test_escala_e_chave_reprovam(monkeypatch, tmp_path, valor, sinal):
    b = _sonda("1.9.0")
    b["info"]["XOM"]["dividendYield"] = valor
    codigo, texto = _rodar(monkeypatch, tmp_path, _sonda("1.7.0"), b)
    assert codigo == 1 and sinal in texto


@pytest.mark.parametrize("argv,vezes", [(["--dry-run"], 1), ([], 0)])
def test_roda_mesmo_com_o_pregao_aberto(monkeypatch, argv, vezes):
    """O diagnostico ficava depois dos retornos antecipados e nunca rodava."""
    chamadas = []
    monkeypatch.setattr(umd, "_diagnostico_do_yfinance", lambda: chamadas.append(1))
    monkeypatch.setattr(umd, "pregao_aberto", lambda agora: True)
    assert umd.main(argv) == 0
    assert len(chamadas) == vezes
