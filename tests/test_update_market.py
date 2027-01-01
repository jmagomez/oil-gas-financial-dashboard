"""Testes da rotina de atualizacao de dados de mercado.

Nenhum teste toca a rede: a camada de rede vive so em `busca_cotacoes`, e
aqui alimentamos o resto do modulo com respostas fabricadas.
"""

from __future__ import annotations

import copy
import difflib
import json
import re
import sys
import types
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]

import mercado_comum  # noqa: E402
import update_market_data as umd  # noqa: E402

SNAPSHOT = RAIZ / "tests" / "fixtures" / "indicadores_snapshot.json"


@pytest.fixture(autouse=True)
def _mercado_fechado(monkeypatch):
    """Fixa o relogio de `main` depois do fechamento de terca, 15/12/2026 (17h ET).

    Sem isto, o CI que rodasse entre 9h30 e 16h15 em Nova York veria `main`
    adiar a carga e os testes de ponta a ponta falhariam conforme a hora. E o
    pregao de 15/12 e posterior ao gravado no arquivo vivo (11/12): a carga
    nao e barrada como "sem pregao novo".
    """
    monkeypatch.setattr(umd, "_agora", lambda: datetime(2026, 12, 15, 22, 0, tzinfo=timezone.utc))


@pytest.fixture()
def dados():
    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))


@pytest.fixture()
def bruto():
    return SNAPSHOT.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Normalizacao do dividend yield -- o erro de 100x mais comum nessa API
# ---------------------------------------------------------------------------
def test_yield_calculado_a_partir_do_dividendo_anual():
    info = {"trailingAnnualDividendRate": 4.12, "regularMarketPrice": 148.36}
    assert umd.normaliza_yield(info, 148.36) == pytest.approx(2.777, abs=1e-3)


def test_yield_em_fracao_vira_percentual():
    assert umd.normaliza_yield({"dividendYield": 0.0278}, None) == pytest.approx(2.78)


def test_yield_ja_em_percentual_e_preservado():
    assert umd.normaliza_yield({"dividendYield": 2.78}, None) == pytest.approx(2.78)


def test_yield_prefere_trailing_annual_a_campo_ambiguo():
    info = {"dividendYield": 999, "trailingAnnualDividendYield": 0.0375}
    assert umd.normaliza_yield(info, None) == pytest.approx(3.75)


def test_yield_ausente_devolve_none():
    assert umd.normaliza_yield({}, 100.0) is None


# ---------------------------------------------------------------------------
# Armadilha de ADR no dividend yield
#
# Caso REAL, da BP, em producao. O yfinance devolveu
# trailingAnnualDividendRate = 0.34 -- o dividendo anual por acao ORDINARIA --
# enquanto o preco e por ADS, e 1 ADS da BP vale 6 acoes ordinarias (Form
# 20-F: 2025 pagou 8,000 + 8,000 + 8,320 + 8,320 centavos por ordinaria, ou
# 195,84 centavos por ADS). A divisao direta dava 0,76% em vez de ~4,7%.
#
# Na epoca isso foi barrado pelo limite de VARIACAO, e so porque existia valor
# anterior bom. A faixa absoluta comeca em zero, entao num ticker novo o 0,76%
# passaria.
#
# ATENCAO -- CORRECAO POSTERIOR (08/12/2026). O primeiro conserto, "preferir o
# yield pronto do Yahoo", NAO resolveu a razao de ADS: BP, Shell e Petrobras
# continuaram chegando errados mesmo pelo trailingAnnualDividendYield (0,77%,
# ~1,6% e ~23%), porque o numerador do Yahoo segue na base da acao ordinaria
# e da moeda local. Os testes desta secao cobrem so a NORMALIZACAO DE ESCALA e a
# ordem das fontes; o cruzamento que de fato trata o NIVEL esta no fim deste
# arquivo (secao "Dividend yield: cruzamento com o caixa pago").
# ---------------------------------------------------------------------------
def test_yield_do_yahoo_vence_a_taxa_caso_bp():
    """Ordem das fontes: o yield pronto precede o calculo taxa/preco.

    Fixa so a PRECEDENCIA, com um yield de 0.0471 fabricado. Na producao o
    proprio `trailingAnnualDividendYield` da BP veio ~0.0077, igualmente errado
    -- ver o aviso acima e a secao de cruzamento ao fim do arquivo. Nao leia este teste como
    prova de que o yield do Yahoo e imune a razao de ADS: nao e.
    """
    info = {"trailingAnnualDividendRate": 0.34, "trailingAnnualDividendYield": 0.0471}
    assert umd.normaliza_yield(info, 44.53) == pytest.approx(4.71)


def test_descasamento_de_adr_SEM_cruzamento_ainda_passa():
    """Limite conhecido, afirmado de proposito.

    `normaliza_yield` sozinha nao enxerga o descasamento: 0,76% esta dentro de
    qualquer faixa de plausibilidade razoavel -- nao existe piso absoluto que
    separe "dividendo pequeno" de "unidade errada". Quem enxerga e o cruzamento
    com o caixa pago (`arbitra_yield`), que so atua quando ha dividendos pagos
    em 12 meses no arquivo; sem eles, resta o limite de VARIACAO contra o valor
    anterior -- que barrou a BP, mas deixou a Shell passar (erro de nivel).

    Este teste existe para que a lacuna seja explicita: se alguem "consertar"
    isto com um piso maior, vai rejeitar yields baixos legitimos.
    """
    info = {"trailingAnnualDividendRate": 0.34}
    assert umd.normaliza_yield(info, 44.53) == pytest.approx(0.7635, abs=1e-3)


def test_taxa_absurda_e_recusada_e_cai_para_o_proximo():
    """Erro grosseiro a faixa pega: 12.0 sobre 18.53 daria 65%."""
    info = {"trailingAnnualDividendRate": 12.0, "dividendYield": 0.0534}
    assert umd.normaliza_yield(info, 18.53) == pytest.approx(5.34)


def test_taxa_zero_e_yield_zero_legitimo_nao_implausivel():
    """Quem nao paga dividendo tem yield zero, e isso e informacao -- nao erro.

    Por isso o piso de plausibilidade NAO pode ser aplicado as cegas: ele
    julga o resultado de uma divisao suspeita, nao a ausencia de dividendo.
    """
    assert umd.normaliza_yield({"trailingAnnualDividendRate": 0.0}, 50.0) == 0.0


def test_yield_do_yahoo_implausivel_tambem_cai_para_o_proximo():
    info = {"trailingAnnualDividendYield": 0.0001, "dividendYield": 0.0278}
    assert umd.normaliza_yield(info, None) == pytest.approx(2.78)


def test_faixa_plausivel_do_yield_nao_se_confunde_com_a_faixa_absoluta():
    """A faixa absoluta aceita zero; a de plausibilidade do CALCULO, nao.

    Confundir as duas foi o que deixou o buraco: FAIXAS comeca em 0.0 porque
    yield zero existe, e esse piso nao serve para julgar uma divisao.
    """
    assert mercado_comum.FAIXAS["dividend_yield_pct"][0] == 0.0
    assert umd.YIELD_PLAUSIVEL_PCT[0] > 0.0


# ---------------------------------------------------------------------------
# Extracao e unidades
# ---------------------------------------------------------------------------
def test_market_cap_convertido_de_unidades_para_milhoes():
    campos = umd.extrai_campos({"marketCap": 614_870_000_000, "regularMarketPrice": 148.36})
    assert campos["market_cap"] == pytest.approx(614_870)


def test_preco_cai_para_previous_close_quando_mercado_fechado():
    assert umd.extrai_campos({"previousClose": 42.0})["preco_acao"] == 42.0


def test_variacao_do_pregao_vem_do_par_preco_e_fechamento_anterior():
    # SHEL na carga de 12/12/2026: 97,87 -> 92,55.
    info = {"regularMarketPrice": 92.55, "regularMarketPreviousClose": 97.87}
    assert umd.variacao_ultimo_pregao(info) == pytest.approx(-5.44, abs=0.01)
    assert umd.extrai_campos(info)["var_dia_pct"] == pytest.approx(-5.44, abs=0.01)


def test_variacao_do_pregao_ignora_o_campo_percentual_ambiguo_da_fonte():
    info = {"regularMarketPrice": 101.0, "regularMarketPreviousClose": 100.0,
            "regularMarketChangePercent": 0.01}  # fracao ou %? nao importa
    assert umd.variacao_ultimo_pregao(info) == pytest.approx(1.0)


@pytest.mark.parametrize("info", [
    {"previousClose": 42.0},                                   # preco caiu para o anterior: 0% falso
    {"regularMarketPrice": 42.0},                              # sem fechamento anterior
    {"regularMarketPrice": 42.0, "regularMarketPreviousClose": 0},
    {"regularMarketPrice": 60.0, "regularMarketPreviousClose": 40.0},  # +50%: dado, nao mercado
])
def test_variacao_do_pregao_sem_base_confiavel_fica_vazia(info):
    assert umd.variacao_ultimo_pregao(info) is None


def test_variacao_do_pregao_vai_para_o_relatorio_e_nao_para_o_json(dados):
    t = dados["empresas"][0]["ticker"]
    cot = dict(dados["empresas"][0]["mercado"], var_dia_pct=-1.23)
    finais, rel = umd.aplica_cotacoes(dados, {t: cot})
    assert rel.para_json()["variacao_dia"] == {t: -1.23}
    assert "var_dia_pct" not in finais[t]


def test_booleano_nao_e_confundido_com_numero():
    assert umd._primeiro({"trailingPE": True}, "trailingPE") is None


# ---------------------------------------------------------------------------
# Validacao: faixas e variacao maxima
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "campo,valor,anterior",
    [
        ("preco_acao", 0.0, 148.36),  # zero disfarcado de preco
        ("market_cap", 12.0, 614_870),  # unidade errada (nao convertida)
        ("pe", 5_000.0, 24.98),  # fora de faixa
        ("dividend_yield_pct", 40.0, 2.78),  # fracao/percentual trocados
        ("market_cap", -3.0, 614_870),  # negativo
    ],
)
def test_valores_absurdos_sao_rejeitados(campo, valor, anterior):
    ok, motivo = umd.valida(campo, valor, anterior)
    assert not ok and motivo


def test_variacao_grande_demais_e_rejeitada_como_possivel_split():
    ok, motivo = umd.valida("preco_acao", 74.18, 148.36)  # split 2:1
    assert not ok
    assert "split" in motivo


def test_variacao_normal_de_mercado_e_aceita():
    ok, _ = umd.valida("preco_acao", 152.90, 148.36)
    assert ok


def test_forcar_destrava_movimento_real():
    """--forcar existe para o dia em que o salto e' real (split ja refletido)."""
    ok, _ = umd.valida("preco_acao", 200.0, 100.0, forcar=True)
    assert ok


def test_forcar_nao_desliga_a_faixa_de_plausibilidade():
    """--forcar libera o limite de variacao, nao aceita numero absurdo."""
    ok, motivo = umd.valida("preco_acao", 99_999_999.0, 100.0, forcar=True)
    assert not ok and "faixa" in motivo


def test_none_e_rejeitado_sem_motivo_de_alarme():
    ok, motivo = umd.valida("pe", None, 24.98)
    assert not ok and "ausente" in motivo


def test_nan_e_rejeitado():
    ok, _ = umd.valida("pe", float("nan"), 24.98)
    assert not ok


# ---------------------------------------------------------------------------
# Aplicacao: fail-safe
# ---------------------------------------------------------------------------
def _cotacao(**kwargs):
    base = {c: None for c in umd.ORDEM_MERCADO}
    base.update(kwargs)
    return base


def test_campo_invalido_mantem_valor_anterior(dados):
    antes = dados["empresas"][0]["mercado"]
    pe_novo = round(antes["pe"] * 1.02, 2)
    cot = {"XOM": _cotacao(preco_acao=0.0, pe=pe_novo)}
    finais, rel = umd.aplica_cotacoes(dados, cot)
    assert finais["XOM"]["preco_acao"] == antes["preco_acao"]  # preservado
    assert finais["XOM"]["pe"] == pe_novo  # atualizado
    assert any(r["campo"] == "preco_acao" for r in rel.rejeicoes)


def test_campo_que_a_fonte_deixa_de_publicar_vai_para_o_alerta(dados):
    """Prejuizo em 12 meses: o Yahoo omite o P/E. O anterior fica, mas nao calado."""
    antes = dados["empresas"][0]["mercado"]
    finais, rel = umd.aplica_cotacoes(dados, {"XOM": dict(antes, pe=None)})
    assert finais["XOM"]["pe"] == antes["pe"]
    assert [(a["ticker"], a["campo"], a["mantido"]) for a in rel.ausencias] == [("XOM", "pe", antes["pe"])]
    assert rel.para_json()["ausencias"] == rel.ausencias and "XOM   pe" in rel.resumo()


def test_ticker_sem_resposta_mantem_bloco_inteiro(dados):
    finais, rel = umd.aplica_cotacoes(dados, {})
    for empresa in dados["empresas"]:
        assert finais[empresa["ticker"]] == empresa["mercado"]
    assert len(rel.falhas) == len(dados["empresas"])
    assert rel.tickers_ok == []


def test_atualizacao_valida_e_registrada_com_variacao(dados):
    antes = dados["empresas"][1]["mercado"]["preco_acao"]
    depois = round(antes * 1.05, 2)
    _, rel = umd.aplica_cotacoes(dados, {"CVX": _cotacao(preco_acao=depois)})
    mudanca = next(m for m in rel.mudancas if m["ticker"] == "CVX")
    assert mudanca["antes"] == antes and mudanca["depois"] == depois
    assert mudanca["var_pct"] == pytest.approx(5.0, abs=0.05)


def test_valor_igual_ao_anterior_nao_conta_como_mudanca(dados):
    cot = {"XOM": _cotacao(preco_acao=dados["empresas"][0]["mercado"]["preco_acao"])}
    _, rel = umd.aplica_cotacoes(dados, cot)
    assert rel.mudancas == []
    assert "XOM" in rel.tickers_ok


def test_market_cap_e_arredondado_para_inteiro(dados):
    cot = {"XOM": _cotacao(market_cap=614_871.6)}
    finais, _ = umd.aplica_cotacoes(dados, cot)
    assert finais["XOM"]["market_cap"] == 614_872
    assert isinstance(finais["XOM"]["market_cap"], int)


# ---------------------------------------------------------------------------
# Reescrita cirurgica: o diff diario tem de ser pequeno e nao pode corromper nada
# ---------------------------------------------------------------------------
def test_reescrita_muda_so_a_linha_de_mercado(dados, bruto):
    finais, _ = umd.aplica_cotacoes(dados, {"XOM": _cotacao(preco_acao=150.0)})
    novo = umd.reescreve_json(bruto, finais)
    difs = [(a, b) for a, b in zip(bruto.splitlines(), novo.splitlines(), strict=True) if a != b]
    assert len(difs) == 1
    assert '"mercado"' in difs[0][0]
    assert len(bruto.splitlines()) == len(novo.splitlines())


def test_reescrita_preserva_todos_os_dados_fundamentais(dados, bruto):
    cot = {
        e["ticker"]: _cotacao(preco_acao=e["mercado"]["preco_acao"] * 1.1)
        for e in dados["empresas"]
    }
    finais, _ = umd.aplica_cotacoes(dados, cot)
    novo = json.loads(umd.reescreve_json(bruto, finais))
    for antes, depois in zip(dados["empresas"], novo["empresas"], strict=True):
        assert antes["anual"] == depois["anual"]
        assert antes["q_recente"] == depois["q_recente"]
        assert antes["fontes"] == depois["fontes"]
        assert depois["mercado"]["preco_acao"] == round(antes["mercado"]["preco_acao"] * 1.1, 2)


def test_reescrita_continua_json_valido_e_com_as_7_empresas(dados, bruto):
    finais, _ = umd.aplica_cotacoes(dados, {"PBR": _cotacao(pe=6.10)})
    novo = json.loads(umd.reescreve_json(bruto, finais))
    assert len(novo["empresas"]) == 7
    assert novo["empresas"][-1]["mercado"]["pe"] == 6.10


def test_serializacao_reproduz_a_linha_original_byte_a_byte(dados, bruto):
    """Serializar um bloco sem alteracao tem de devolver o texto identico.

    E o que garante que uma atualizacao diaria mexa so nas empresas que
    mudaram de preco, e nao no arquivo inteiro.
    """
    originais = re.findall(r'"mercado": (\{[^{}]*\})', bruto)
    assert len(originais) == len(dados["empresas"])
    for empresa, texto in zip(dados["empresas"], originais, strict=True):
        assert umd.serializa_mercado(empresa["mercado"]) == texto


def test_serializacao_nao_perde_chave_desconhecida():
    bloco = {
        "market_cap": 1000,
        "pe": 10.0,
        "dividend_yield_pct": 1.0,
        "preco_acao": 20.0,
        "campo_novo": "x",
    }
    assert '"campo_novo": "x"' in umd.serializa_mercado(bloco)


def test_datas_sao_sincronizadas(bruto):
    novo = umd.atualiza_datas(bruto, date(2026, 8, 3))
    assert '"atualizado_em": "2026-08-03"' in novo
    assert "snapshot' de mercado em 03/08/2026" in novo
    assert '"data_consulta": "2026-07-20"' in novo  # fundamentos nao se movem


def test_ordem_dos_tickers_e_respeitada_na_reescrita(dados, bruto):
    """Cada bloco tem de ir para a sua empresa -- nao pode haver deslocamento."""
    esperado = {
        e["ticker"]: round(e["mercado"]["pe"] + (i + 1) * 0.01, 2)
        for i, e in enumerate(dados["empresas"])
    }
    cot = {tk: _cotacao(pe=v) for tk, v in esperado.items()}
    finais, _ = umd.aplica_cotacoes(dados, cot)
    novo = json.loads(umd.reescreve_json(bruto, finais))
    for empresa in novo["empresas"]:
        assert empresa["mercado"]["pe"] == esperado[empresa["ticker"]]


def test_json_atualizado_continua_passando_no_build(dados, bruto, tmp_path):
    """A saida da rotina tem de ser digerivel por build_dashboard.py."""
    import build_dashboard as bd

    finais, _ = umd.aplica_cotacoes(dados, {"XOM": _cotacao(preco_acao=155.0, market_cap=642_000)})
    novo = json.loads(umd.reescreve_json(bruto, finais))
    enriquecido = bd.enriquecer(novo)
    xom = enriquecido["empresas"][0]
    # FCF yield usa o market cap novo: tem de ter acompanhado.
    esperado = xom["anual"]["fcf"] / 642_000 * 100
    assert xom["anual"]["derivados"]["fcf_yield_pct"] == pytest.approx(esperado, abs=0.01)


def test_formato_do_arquivo_vivo_suporta_escrita_cirurgica():
    """O arquivo VIVO precisa manter o bloco "mercado" em uma linha por empresa.

    Este e o unico teste que olha para indicadores_oleo_gas.json de verdade, e
    de proposito: ele nao afirma nada sobre os VALORES (que mudam a cada
    balanco), so sobre o FORMATO de que a escrita cirurgica depende. Foi esta
    garantia que pegou uma versao de update_fundamentals.py que reserializava o
    arquivo com indent=2 e trocava ~500 linhas de formatacao.
    """
    vivo = (RAIZ / "indicadores_oleo_gas.json").read_text(encoding="utf-8")
    finais = {
        "XOM": {
            "market_cap": 1,
            "pe": 1.0,
            "dividend_yield_pct": 1.0,
            "preco_acao": 1.0,
        }
    }
    saida = umd.reescreve_json(vivo, finais)
    difs = [
        ln
        for ln in difflib.unified_diff(vivo.splitlines(), saida.splitlines(), lineterm="", n=0)
        if ln.startswith(("-", "+")) and not ln.startswith(("---", "+++"))
    ]
    # Uma linha removida e uma adicionada: so o bloco "mercado" do XOM.
    assert len(difs) == 2, f"formato do arquivo vivo mudou: {len(difs)} linhas afetadas"


# ---------------------------------------------------------------------------
# Rede de seguranca pos-escrita: bloco TROCADO entre empresas
# ---------------------------------------------------------------------------
def test_rede_de_seguranca_pega_bloco_de_mercado_trocado(tmp_path, monkeypatch):
    """Troca de blocos entre empresas passa por todas as outras conferencias.

    As checagens de campo nao-mercado comparam anual, q_recente, historico,
    nome, pais e ticker -- todas batem numa troca. O arquivo continua JSON
    valido e nenhum campo some. So a conferencia do proprio bloco "mercado"
    contra o calculado para AQUELA empresa pega o caso.
    """
    alvo = tmp_path / "d.json"
    alvo.write_text(
        (RAIZ / "indicadores_oleo_gas.json").read_text(encoding="utf-8"), encoding="utf-8"
    )
    base = {
        e["ticker"]: dict(e["mercado"])
        for e in json.loads(alvo.read_text(encoding="utf-8"))["empresas"]
    }

    cotacoes = {t: {**v, "preco_acao": round(v["preco_acao"] * 1.01, 2)} for t, v in base.items()}
    monkeypatch.setattr(umd, "busca_cotacoes", lambda _tickers: cotacoes)

    # A reescrita grava o bloco do vizinho em cada empresa -- exatamente o
    # efeito de um pareamento ticker->bloco deslocado.
    tickers = list(base)
    original = umd.reescreve_json

    def reescreve_trocando(bruto, finais):
        rodado = {t: finais[tickers[(i + 1) % len(tickers)]] for i, t in enumerate(tickers)}
        return original(bruto, rodado)

    monkeypatch.setattr(umd, "reescreve_json", reescreve_trocando)

    with pytest.raises(AssertionError, match="bloco de mercado gravado"):
        umd.main(["--json", str(alvo)])


# ---------------------------------------------------------------------------
# Dividend yield: cruzamento com o caixa pago em 12 meses
#
# Nasceu de um incidente real, visivel no historico de commits `dados: atualiza
# mercado`: de 24/11/2026 a 08/12/2026, TODO dia, o yield da BP (~0,77%) e o da
# Petrobras (~23-25%) eram recusados pelo limite de variacao e o e-mail abria
# com "Exige atencao". O alarme estava certo em recusar e errado em ser
# permanente:
#
#   - os dois valores do Yahoo estavam ERRADOS (razao de ADS 6:1 na BP;
#     dividendo em BRL sobre preco em USD, ADS = 2 acoes, na Petrobras);
#   - por isso o valor anterior nunca avancava e os dois campos ficaram presos
#     nos numeros de 20/07/2026 -- meses de defasagem num campo que a tela
#     rotula como "snapshot de mercado de hoje";
#   - a Shell fez o caminho inverso: o erro de ADS (2:1) derrubou o yield de
#     3,43% para ~1,6%, abaixo dos 60% do limite, foi ACEITO e ficou no arquivo
#     como se fosse certo.
#
# Limite de variacao enxerga salto, nunca nivel. Estes testes fixam o cruzamento
# que passou a cobrir o nivel. Leem o snapshot congelado (tests/fixtures/
# LEIA-ME.md): os dividendos pagos sao injetados no teste.
# ---------------------------------------------------------------------------
def _empresa_minima(trimestres):
    """Ultimo item de `trimestres` e o q_recente; o resto, o historico."""
    *antes, ultimo = trimestres
    return {
        "q_recente": {"trimestre": "Q3 2026", "dividendos_pagos": ultimo},
        "historico": [
            {"periodo": p, "dividendos_pagos": v}
            for p, v in zip(["2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2"][-len(antes):], antes, strict=True)
        ],
    }


def test_yield_de_caixa_da_bp_com_os_dividendos_pagos_do_arquivo():
    # BP: 1.276 + 1.278 + 1.302 + 1.345 = 5.201 sobre market cap 114.516.
    emp = _empresa_minima([1276, 1278, 1302, 1345])
    assert umd.yield_de_caixa_pct(emp, 114_516) == pytest.approx(4.5416, abs=1e-3)


def test_yield_de_caixa_usa_so_os_ultimos_quatro_trimestres():
    emp = _empresa_minima([9999, 1276, 1278, 1302, 1345])
    assert umd.yield_de_caixa_pct(emp, 114_516) == pytest.approx(4.5416, abs=1e-3)


@pytest.mark.parametrize(
    "trimestres",
    [
        [1278, 1302, 1345],  # janela de 3: incompleta
        [None, 1278, 1302, 1345],  # um trimestre ausente
        [0, 0, 0, 0],  # zero: linha ausente, nao suspensao
    ],
)
def test_yield_de_caixa_sem_base_devolve_none(trimestres):
    assert umd.yield_de_caixa_pct(_empresa_minima(trimestres), 114_516) is None


def test_yield_de_caixa_sem_market_cap_devolve_none():
    emp = _empresa_minima([1276, 1278, 1302, 1345])
    assert umd.yield_de_caixa_pct(emp, None) is None
    assert umd.yield_de_caixa_pct(emp, 0) is None


@pytest.mark.parametrize(
    "fonte,caixa",
    [(2.54, 2.61), (3.32, 3.36), (3.93, 4.01), (4.65, 4.41)],  # XOM, CVX, EQNR, TTE em 08/12/2026
)
def test_yield_corroborado_pelo_caixa_e_mantido(fonte, caixa):
    d = umd.arbitra_yield(fonte, caixa)
    assert d.origem == umd.ORIGEM_FONTE and d.valor == fonte and d.cruzado


@pytest.mark.parametrize(
    "nome,fonte,caixa,razao_aprox",
    [
        ("BP", 0.7656, 4.54, 5.9),  # ADS = 6 ordinarias
        ("SHEL", 1.58, 3.05, 1.93),  # ADS = 2 ordinarias
        ("PBR", 23.19, 6.34, 0.27),  # dividendo em BRL sobre preco em USD
    ],
)
def test_yield_descasado_e_descartado_e_nao_trocado_pelo_caixa(nome, fonte, caixa, razao_aprox):
    """Ate 12/12/2026 o caixa era gravado no lugar -- e a coluna "mercado" passava
    a misturar declarado (4 empresas) e pago (3) sob o mesmo rotulo."""
    d = umd.arbitra_yield(fonte, caixa)
    assert d.origem == umd.ORIGEM_DESCARTADO and d.valor is None
    assert d.valor_fonte == fonte
    assert d.razao == pytest.approx(razao_aprox, rel=0.05)
    assert "diverge" in d.motivo


def test_sem_referencia_de_caixa_o_yield_da_fonte_segue_para_as_defesas_antigas():
    d = umd.arbitra_yield(0.77, None)
    assert d.valor == 0.77 and not d.cruzado and d.origem == umd.ORIGEM_FONTE


def test_fonte_sem_yield_nao_vira_o_caixa():
    d = umd.arbitra_yield(None, 4.54)
    assert d.valor is None and d.origem == umd.ORIGEM_FONTE and d.cruzado


def test_fonte_diz_zero_mas_houve_pagamento_o_zero_e_descartado():
    d = umd.arbitra_yield(0.0, 4.54)
    assert d.origem == umd.ORIGEM_DESCARTADO and d.valor is None and d.valor_fonte == 0.0


def test_regua_do_cruzamento_e_simetrica_nas_duas_direcoes():
    r = umd.RAZAO_MAX_CRUZAMENTO
    assert umd.arbitra_yield(4.0, 4.0 * r * 0.99).origem == umd.ORIGEM_FONTE  # caixa maior
    assert umd.arbitra_yield(4.0, 4.0 / r * 1.01).origem == umd.ORIGEM_FONTE  # caixa menor
    assert umd.arbitra_yield(4.0, 4.0 * r * 1.01).origem == umd.ORIGEM_DESCARTADO
    assert umd.arbitra_yield(4.0, 4.0 / r * 0.99).origem == umd.ORIGEM_DESCARTADO


def _dados_com_caixa(dados, ticker, anterior, market_cap, pagos):
    emp = next(e for e in dados["empresas"] if e["ticker"] == ticker)
    *antes, ultimo = pagos
    emp["q_recente"]["dividendos_pagos"] = ultimo
    # Rotulos no formato real do arquivo ("2025-Q2"): `enriquecer` os parseia.
    emp["historico"] = [
        {"periodo": f"2025-Q{2 + i}", "dividendos_pagos": v} for i, v in enumerate(antes)
    ]
    emp["mercado"].update({"dividend_yield_pct": anterior, "market_cap": market_cap})
    return emp


def test_regua_do_cruzamento_e_a_mesma_do_validate_do_dashboard(dados):
    """O que o dashboard ACUSA e o que a rotina SUBSTITUI nao podem divergir.

    A constante 1,35 existe em dois arquivos (build_dashboard.validate nao foi
    tocado para nao reemitir 43 KB por um literal). Este teste compara o
    COMPORTAMENTO dos dois lados da fronteira.
    """
    import build_dashboard as bd

    _dados_com_caixa(dados, "BP", 4.70, 110_559, [1276, 1278, 1302, 1345])
    enriquecido = bd.enriquecer(dados)
    bp = next(e for e in enriquecido["empresas"] if e["ticker"] == "BP")
    caixa = bp["q_recente"]["derivados"]["dividend_yield_caixa_pct"]
    assert caixa, "pre-condicao: o build derivou o yield de caixa"

    def acusado(yield_mercado):
        bp["mercado"]["dividend_yield_pct"] = yield_mercado
        return any(p.startswith("BP: dividend yield de mercado") for p in bd.validate(enriquecido))

    dentro, fora = caixa / 1.30, caixa / 1.40
    assert not acusado(dentro) and acusado(fora)
    assert umd.arbitra_yield(dentro, caixa).origem == umd.ORIGEM_FONTE
    assert umd.arbitra_yield(fora, caixa).origem == umd.ORIGEM_DESCARTADO
    assert bd.RAZAO_MAX_YIELD_MERCADO_CAIXA == umd.RAZAO_MAX_CRUZAMENTO


def _cot(**kw):
    base = {c: None for c in umd.ORDEM_MERCADO}
    base.update(kw)
    return base


def test_incidente_bp_valor_do_dia_anterior_e_esvaziado_e_o_descarte_e_novo(dados):
    # Estado de 12/12/2026: 4,83 gravado (era o proprio caixa); Yahoo manda 0,77.
    _dados_com_caixa(dados, "BP", 4.83, 114_516, [1276, 1278, 1302, 1345])
    finais, rel = umd.aplica_cotacoes(
        dados, {"BP": _cot(market_cap=114_516, dividend_yield_pct=0.76559335)}
    )
    assert finais["BP"]["dividend_yield_pct"] is None
    assert rel.rejeicoes == []
    [d] = rel.descartes
    assert d["ticker"] == "BP" and d["valor_fonte"] == 0.76559335 and d["novo"] is True
    assert d["valor_caixa"] == pytest.approx(4.54, abs=0.01)
    assert any(m["campo"] == "dividend_yield_pct" and m["depois"] is None for m in rel.mudancas)


def test_descarte_ja_conhecido_nao_e_novo_e_nao_gera_mudanca(dados):
    """Campo ja vazio por descarte anterior: e a caracteristica estavel."""
    _dados_com_caixa(dados, "BP", None, 114_516, [1276, 1278, 1302, 1345])
    finais, rel = umd.aplica_cotacoes(
        dados, {"BP": _cot(market_cap=114_516, dividend_yield_pct=0.77)}
    )
    assert finais["BP"]["dividend_yield_pct"] is None
    assert [d["novo"] for d in rel.descartes] == [False]
    assert not [m for m in rel.mudancas if m["campo"] == "dividend_yield_pct"]


def test_incidente_pbr_yield_em_moeda_errada(dados):
    _dados_com_caixa(dados, "PBR", None, 107_234, [1498, 2213, 1512, 1573])
    finais, rel = umd.aplica_cotacoes(
        dados, {"PBR": _cot(market_cap=107_234, dividend_yield_pct=23.189092)}
    )
    assert finais["PBR"]["dividend_yield_pct"] is None
    assert rel.rejeicoes == [] and rel.descartes[0]["razao"] == pytest.approx(0.27, abs=0.01)


def test_yield_volta_a_ser_critico_e_o_campo_volta_a_ter_valor(dados):
    """Se o Yahoo corrigir a conta, o valor da fonte volta sem --forcar."""
    _dados_com_caixa(dados, "SHEL", None, 278_215, [2069, 2100, 2164, 2152])
    finais, rel = umd.aplica_cotacoes(
        dados, {"SHEL": _cot(market_cap=278_215, dividend_yield_pct=3.10)}
    )
    assert finais["SHEL"]["dividend_yield_pct"] == 3.10
    assert rel.descartes == [] and rel.rejeicoes == []


def test_yield_correto_da_fonte_continua_sendo_o_da_fonte_e_nao_gera_descarte(dados):
    _dados_com_caixa(dados, "XOM", 2.55, 661_446, [4366, 4334, 4299, 4264])
    finais, rel = umd.aplica_cotacoes(
        dados, {"XOM": _cot(market_cap=661_446, dividend_yield_pct=2.54)}
    )
    assert finais["XOM"]["dividend_yield_pct"] == 2.54
    assert rel.descartes == [] and rel.rejeicoes == []


def test_sem_caixa_e_sem_anterior_o_valor_da_fonte_nao_entra(dados):
    """O buraco que o campo vazio abriria: BP com a janela de caixa quebrada.

    Sem caixa nao ha cruzamento; sem anterior, o limite de variacao nao tem com
    o que comparar. Gravar aqui seria aceitar 0,77% sem conferencia nenhuma.
    """
    bp = next(e for e in dados["empresas"] if e["ticker"] == "BP")
    bp["mercado"]["dividend_yield_pct"] = None
    bp["historico"], bp["q_recente"]["dividendos_pagos"] = [], None
    finais, rel = umd.aplica_cotacoes(dados, {"BP": _cot(dividend_yield_pct=0.77)})
    assert finais["BP"]["dividend_yield_pct"] is None
    [d] = rel.descartes
    assert d["novo"] is True and d["valor_caixa"] is None


def test_sem_caixa_o_limite_de_variacao_continua_valendo(dados):
    """Rede de seguranca antiga preservada onde nao ha com o que cruzar."""
    pbr = dados["empresas"][-1]
    anterior = pbr["mercado"]["dividend_yield_pct"]
    finais, rel = umd.aplica_cotacoes(
        dados, {pbr["ticker"]: _cot(dividend_yield_pct=anterior * 4.4)}
    )
    assert finais[pbr["ticker"]]["dividend_yield_pct"] == anterior
    assert any(r["campo"] == "dividend_yield_pct" for r in rel.rejeicoes)


def test_caixa_absurdo_nao_vira_yield_e_o_descarte_vai_para_o_alerta(dados):
    """Dividendo pago absurdo no arquivo (yield de 36.000%): a fonte e descartada,
    nada de caixa e gravado, e o descarte e NOVO -- alguem precisa olhar o arquivo."""
    _dados_com_caixa(dados, "XOM", 2.55, 1_000, [90_000, 90_000, 90_000, 90_000])
    finais, rel = umd.aplica_cotacoes(
        dados, {"XOM": _cot(market_cap=1_000, dividend_yield_pct=2.54)}
    )
    assert finais["XOM"]["dividend_yield_pct"] is None
    assert [d["novo"] for d in rel.descartes] == [True]


def test_main_reproduz_o_e_mail_de_12_12_2026(dados, tmp_path, monkeypatch):
    """De ponta a ponta, com os valores que o Yahoo devolveu e o estado do arquivo
    (BP, Shell e Petrobras com o campo ja esvaziado)."""
    import build_dashboard as bd

    _dados_com_caixa(dados, "BP", None, 107_613, [1276, 1278, 1302, 1345])
    _dados_com_caixa(dados, "PBR", None, 100_274, [1498, 2213, 1512, 1573])
    _dados_com_caixa(dados, "SHEL", None, 259_848, [2069, 2100, 2164, 2152])
    alvo = tmp_path / "d.json"
    alvo.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")

    cotacoes = {e["ticker"]: dict(e["mercado"]) for e in dados["empresas"]}
    cotacoes["BP"]["dividend_yield_pct"] = 0.77
    cotacoes["PBR"]["dividend_yield_pct"] = 24.09
    cotacoes["SHEL"]["dividend_yield_pct"] = 1.58
    monkeypatch.setattr(umd, "busca_cotacoes", lambda _t: copy.deepcopy(cotacoes))

    relatorio = tmp_path / "rel.json"
    assert umd.main(["--json", str(alvo), "--relatorio", str(relatorio)]) == 0

    rel = json.loads(relatorio.read_text(encoding="utf-8"))
    assert rel["rejeicoes"] == []
    assert {d["ticker"] for d in rel["descartes"]} == {"BP", "PBR", "SHEL"}
    assert not any(d["novo"] for d in rel["descartes"]), "estavel: nada abre o alerta"

    texto = alvo.read_text(encoding="utf-8")
    gravado = json.loads(texto)
    assert all(e["mercado"]["dividend_yield_pct"] is None
               for e in gravado["empresas"] if e["ticker"] in ("BP", "PBR", "SHEL"))
    assert '"dividend_yield_pct": null' in texto  # escrita cirurgica serializa o vazio
    problemas = bd.validate(bd.enriquecer(gravado))
    assert not [p for p in problemas if "razão de ADR" in p]


def test_relatorio_serializa_os_descartes_e_o_resumo_os_lista(dados):
    _dados_com_caixa(dados, "BP", 4.71, 114_516, [1276, 1278, 1302, 1345])
    _, rel = umd.aplica_cotacoes(
        dados, {"BP": _cot(market_cap=114_516, dividend_yield_pct=0.7656)}
    )
    assert rel.para_json()["descartes"][0]["novo"] is True
    assert "descartado" in rel.resumo() and "NOVO" in rel.resumo()


def test_arquivo_vivo_nao_guarda_yield_de_caixa_no_campo_de_mercado():
    """O campo de mercado nunca e copia do derivado: ou e o da fonte (dentro da
    regua) ou e vazio. Trava a volta silenciosa do comportamento de 08-12/12."""
    import build_dashboard as bd

    dados = bd.enriquecer(json.loads((Path(__file__).resolve().parents[1]
                                      / "indicadores_oleo_gas.json").read_text(encoding="utf-8")))
    for e in dados["empresas"]:
        mercado = e["mercado"]["dividend_yield_pct"]
        caixa = e["q_recente"]["derivados"].get("dividend_yield_caixa_pct")
        if mercado is not None and caixa:
            razao = caixa / mercado
            assert 1 / umd.RAZAO_MAX_CRUZAMENTO <= razao <= umd.RAZAO_MAX_CRUZAMENTO, e["ticker"]


def test_esvaziar_um_campo_e_escrita_cirurgica_de_null(dados, tmp_path, monkeypatch):
    """O unico caminho que grava vazio: valor anterior + descarte. Tem de sair
    `null` no texto (nao 0, nao "None"): a escrita e de texto, nao json.dump."""
    _dados_com_caixa(dados, "BP", 4.83, 114_516, [1276, 1278, 1302, 1345])
    alvo = tmp_path / "d.json"
    alvo.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    antes = alvo.read_text(encoding="utf-8")

    cotacoes = {e["ticker"]: dict(e["mercado"]) for e in dados["empresas"]}
    cotacoes["BP"].update(market_cap=114_516, dividend_yield_pct=0.77)
    monkeypatch.setattr(umd, "busca_cotacoes", lambda _t: copy.deepcopy(cotacoes))
    assert umd.main(["--json", str(alvo), "--relatorio", str(tmp_path / "r.json")]) == 0

    depois = alvo.read_text(encoding="utf-8")
    bp = next(e for e in json.loads(depois)["empresas"] if e["ticker"] == "BP")
    assert bp["mercado"]["dividend_yield_pct"] is None
    assert '"dividend_yield_pct": null' not in antes
    assert '"dividend_yield_pct": null' in depois


# ---------------------------------------------------------------------------
# Pregao aberto: preco intradiario nao e gravado como fechamento
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("utc, aberto", [
    (datetime(2026, 12, 2, 17, 15, tzinfo=timezone.utc), True),   # 02/12: 12h15 ET, a carga real
    (datetime(2026, 12, 2, 14, 29, tzinfo=timezone.utc), False),  # 9h29 ET (inverno, UTC-5)
    (datetime(2026, 12, 2, 14, 30, tzinfo=timezone.utc), True),   # 9h30 ET
    (datetime(2026, 12, 2, 21, 14, tzinfo=timezone.utc), True),   # 16h14 ET: fechamento ainda assenta
    (datetime(2026, 12, 2, 21, 15, tzinfo=timezone.utc), False),  # 16h15 ET
    (datetime(2026, 12, 12, 11, 43, tzinfo=timezone.utc), False), # sabado
    (datetime(2026, 7, 1, 13, 30, tzinfo=timezone.utc), True),    # verao (UTC-4): 9h30 ET
    (datetime(2026, 7, 1, 20, 15, tzinfo=timezone.utc), False),   # verao: 16h15 ET
])
def test_pregao_aberto_segue_o_relogio_de_nova_york_com_horario_de_verao(utc, aberto):
    assert umd.pregao_aberto(utc) is aberto


def test_main_com_pregao_aberto_nao_consulta_nem_grava(dados, tmp_path, monkeypatch):
    alvo = tmp_path / "d.json"
    alvo.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    antes = alvo.read_text(encoding="utf-8")
    monkeypatch.setattr(umd, "_agora", lambda: datetime(2026, 12, 2, 17, 15, tzinfo=timezone.utc))

    def _nao_chame(_t):
        raise AssertionError("consultou a fonte com o pregao aberto")

    monkeypatch.setattr(umd, "busca_cotacoes", _nao_chame)
    relatorio = tmp_path / "r.json"
    assert umd.main(["--json", str(alvo), "--relatorio", str(relatorio)]) == 0

    assert alvo.read_text(encoding="utf-8") == antes
    rel = json.loads(relatorio.read_text(encoding="utf-8"))
    assert "12:15 ET" in rel["adiado"]
    # as chaves que o resumo do workflow e o e-mail leem continuam la
    assert rel["mudancas"] == [] and rel["rejeicoes"] == [] and rel["falhas"] == []


def test_main_com_pregao_aberto_roda_se_pedido_explicitamente(dados, tmp_path, monkeypatch):
    alvo = tmp_path / "d.json"
    alvo.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(umd, "_agora", lambda: datetime(2026, 12, 2, 17, 15, tzinfo=timezone.utc))
    chamado = []
    monkeypatch.setattr(umd, "busca_cotacoes", lambda t: chamado.append(t) or {})
    umd.main(["--json", str(alvo), "--intradiario"])
    assert chamado


# ---------------------------------------------------------------------------
# Pregao a que o preco se refere (calendario da NYSE)
# ---------------------------------------------------------------------------
def _arquivo(dados, tmp_path, pregao_gravado=None):
    if pregao_gravado:
        dados["referencia"]["pregao_mercado"] = pregao_gravado
    alvo = tmp_path / "d.json"
    alvo.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    return alvo


def test_noite_de_feriado_nao_reenvia_o_fechamento_da_vespera(dados, tmp_path, monkeypatch):
    """Thanksgiving: o cron dispara, o Yahoo devolveria o fechamento de quarta."""
    alvo = _arquivo(dados, tmp_path, "2026-11-25")
    antes = alvo.read_text(encoding="utf-8")
    monkeypatch.setattr(umd, "_agora", lambda: datetime(2026, 11, 26, 23, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(umd, "busca_cotacoes", lambda _t: pytest.fail("consultou sem pregao novo"))
    relatorio = tmp_path / "r.json"
    assert umd.main(["--json", str(alvo), "--relatorio", str(relatorio)]) == 0
    rel = json.loads(relatorio.read_text(encoding="utf-8"))
    assert "sem pregao novo" in rel["adiado"] and rel["pregao"] == "2026-11-25"
    assert alvo.read_text(encoding="utf-8") == antes


def test_mesmo_pregao_pedido_explicitamente_consulta(dados, tmp_path, monkeypatch):
    alvo = _arquivo(dados, tmp_path, "2026-12-15")
    chamado = []
    monkeypatch.setattr(umd, "busca_cotacoes", lambda t: chamado.append(t) or {})
    umd.main(["--json", str(alvo), "--mesmo-pregao"])
    assert chamado


def test_carga_grava_o_pregao_e_nao_a_data_da_execucao(dados, tmp_path, monkeypatch):
    """Sabado, 12/12/2026: o preco e o de sexta, e e isso que o arquivo tem de dizer."""
    alvo = _arquivo(dados, tmp_path, "2026-12-10")
    monkeypatch.setattr(umd, "_agora", lambda: datetime(2026, 12, 12, 11, 43, tzinfo=timezone.utc))
    xom = next(e for e in dados["empresas"] if e["ticker"] == "XOM")
    cot = {"XOM": dict(xom["mercado"], preco_acao=round(xom["mercado"]["preco_acao"] * 1.01, 2),
                       var_dia_pct=1.0)}
    monkeypatch.setattr(umd, "busca_cotacoes", lambda _t: copy.deepcopy(cot))
    relatorio = tmp_path / "r.json"
    assert umd.main(["--json", str(alvo), "--relatorio", str(relatorio)]) == 0

    gravado = json.loads(alvo.read_text(encoding="utf-8"))
    assert gravado["referencia"]["pregao_mercado"] == "2026-12-11"
    assert json.loads(relatorio.read_text(encoding="utf-8"))["pregao"] == "2026-12-11"
    assert any("snapshot' de mercado em 11/12/2026" in n for n in gravado["referencia"]["notas"])


# ---------------------------------------------------------------------------
# Petrobras: ON e PN somadas, cada uma ao seu preco
# ---------------------------------------------------------------------------
TOTAL_ADS_PBR = (7_442_231_382 + 5_446_501_379) / 2


def _petrobras(preco=16.00, cap=None):
    return {"preco_acao": preco, "market_cap": preco * TOTAL_ADS_PBR / 1e6 if cap is None else cap}


def test_market_cap_da_petrobras_soma_as_duas_classes():
    saida = umd.soma_classes({"PBR": _petrobras(), "PBR-A": {"preco_acao": 15.00}, "XOM": {"market_cap": 1.0}})
    assert saida["PBR"]["market_cap"] == pytest.approx(3721.115691 * 16 + 2723.2506895 * 15)
    assert saida["PBR"]["market_cap"] < _petrobras()["market_cap"]
    assert set(saida) == {"PBR", "XOM"}, "a segunda classe nao vira empresa do painel"
    assert saida["XOM"]["market_cap"] == 1.0


def test_total_de_acoes_confere_com_o_que_a_fonte_multiplica():
    """24/12/2026, no arquivo publicado: 105.559 com o ADR a 16,38."""
    assert 105_559e6 / 16.38 == pytest.approx(TOTAL_ADS_PBR, rel=1e-4)


@pytest.mark.parametrize("segunda", [None, {"preco_acao": None}, {"preco_acao": 1.5}])
def test_sem_preco_da_preferencial_o_market_cap_anterior_fica(dados, segunda):
    cot = {"PBR": _petrobras()} | ({"PBR-A": segunda} if segunda else {})
    ajustado = umd.soma_classes(cot)
    assert ajustado["PBR"]["market_cap"] is None
    antes = next(e for e in dados["empresas"] if e["ticker"] == "PBR")["mercado"]["market_cap"]
    finais, _ = umd.aplica_cotacoes(dados, ajustado)
    assert finais["PBR"]["market_cap"] == antes


def test_fonte_que_ja_soma_as_classes_nao_e_corrigida_em_dobro():
    ja_somado = 0.95 * TOTAL_ADS_PBR * 16 / 1e6
    saida = umd.soma_classes({"PBR": _petrobras(cap=ja_somado), "PBR-A": {"preco_acao": 15.0}})
    assert saida["PBR"]["market_cap"] == ja_somado


def test_main_consulta_a_segunda_classe(dados, tmp_path, monkeypatch):
    alvo = _arquivo(dados, tmp_path, "2026-12-14")
    pedidos = []
    monkeypatch.setattr(umd, "busca_cotacoes", lambda t: pedidos.extend(t) or {})
    umd.main(["--json", str(alvo)])
    assert "PBR-A" in pedidos


def test_atualizado_em_usa_a_data_de_brasilia(dados, tmp_path, monkeypatch):
    """A carga de 29/12/2026 rodou as 23h57 de Brasilia (02h57 UTC do dia 30) e o
    painel disse "atualizados em 30/12/2026"."""
    monkeypatch.setattr(umd, "_agora", lambda: datetime(2026, 12, 30, 2, 57, tzinfo=timezone.utc))
    alvo = _arquivo(dados, tmp_path, "2026-12-28")
    cotacoes = {e["ticker"]: dict(e["mercado"]) for e in dados["empresas"]}
    cotacoes["XOM"]["preco_acao"] = round(cotacoes["XOM"]["preco_acao"] * 1.01, 2)
    monkeypatch.setattr(umd, "busca_cotacoes", lambda _t: copy.deepcopy(cotacoes))
    assert umd.main(["--json", str(alvo)]) == 0
    referencia = json.loads(alvo.read_text(encoding="utf-8"))["referencia"]
    assert referencia["atualizado_em"] == "2026-12-29"


# ---------------------------------------------------------------------------
# Repeticao so de quem faltou
# ---------------------------------------------------------------------------
def test_ticker_sem_resposta_e_tentado_de_novo_sem_reconsultar_os_outros(monkeypatch):
    """Com um so ticker fora, nao havia segunda tentativa: o preco velho ficava no
    arquivo com a data do pregao novo."""
    pedidos: list[str] = []

    class Ticker:
        def __init__(self, simbolo):
            pedidos.append(simbolo)
            falha = simbolo == "BP" and pedidos.count("BP") == 1
            self.info = {} if falha else {"regularMarketPrice": 10.0, "marketCap": 5e10}

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=Ticker))
    esperas: list[float] = []
    monkeypatch.setattr(umd.time, "sleep", esperas.append)
    saida = umd.busca_cotacoes(["XOM", "BP"])
    assert set(saida) == {"XOM", "BP"}
    assert pedidos == ["XOM", "BP", "BP"]
    assert esperas == [umd.ESPERA_ENTRE_TENTATIVAS_S[0]]
