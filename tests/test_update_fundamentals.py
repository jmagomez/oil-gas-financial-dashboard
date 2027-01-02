"""Testes da coleta de fundamentos trimestrais.

Nenhum teste toca a rede. O caso central usa os numeros REAIS do 2T26 da
ExxonMobil, conferidos a mao na fonte padronizada (stockanalysis.com, dados
Fiscal.ai, atualizados em 31/07/2026) antes de virarem fixture:

    receita 114.529 | lucro 14.525 | EBIT 18.163 | FCO 23.555
    capex -6.527    | FCF 17.028   | divida total 42.368 | caixa 10.588

Se a traducao das demonstracoes quebrar, este teste falha com numeros que
alguem ja verificou -- e nao contra a propria saida do codigo.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

# Os testes de coleta montam DataFrames iguais aos que o yfinance devolve.
# Sem este guarda, a ausencia de pandas viraria erro de COLETA e deixaria a
# suite inteira vermelha. Com ele, vira skip -- mas ATENCAO: o skip e do
# MODULO todo (~41 testes), nao de 3. Por isso pandas esta em
# requirements-dev.txt: senao o CI ficaria verde sem testar nada disto.
pd = pytest.importorskip("pandas")

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

import update_fundamentals as uf  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
XOM_Q2_2026 = {
    "receita": 114_529,
    "lucro_liquido": 14_525,
    "ebit": 18_163,
    "depreciacao": 6_100,
    "fco": 23_555,
    "capex": -6_527,
    "fcf": 17_028,
    "divida_total": 42_368,
    "caixa": 10_588,
    "investimentos_curto": 0,
    "patrimonio": 259_957,
    "ativos": 476_000,
}


def _bruto(linhas: dict | None = None, fim: date = date(2026, 6, 30), ttm: dict | None = None):
    base = dict(XOM_Q2_2026)
    base.update(linhas or {})
    return {"fim": fim, "linhas": base, "ttm": ttm if ttm is not None else {"lucro_liquido": 32_781}}


# Snapshot congelado: ver tests/fixtures/LEIA-ME.md. Assertar sobre o arquivo
# vivo faria a atualizacao dos dados quebrar a suite.
SNAPSHOT = Path(__file__).resolve().parent / "fixtures" / "indicadores_snapshot.json"


@pytest.fixture()
def dados():
    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def _coletado(ticker="XOM", **kwargs):
    return {ticker: _bruto(**kwargs)}


# ---------------------------------------------------------------------------
# Rotulos de periodo
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "fim,esperado",
    [
        (date(2026, 3, 31), "Q1 2026"),
        (date(2026, 6, 30), "Q2 2026"),
        (date(2026, 9, 30), "Q3 2026"),
        (date(2025, 12, 31), "Q4 2025"),
    ],
)
def test_rotulo_do_trimestre(fim, esperado):
    assert uf.rotulo_trimestre(fim) == esperado


def test_historico_usa_rotulo_que_ordena_cronologicamente():
    """O grafico ordena periodos como texto -- "Q1 2026" quebraria a linha."""
    rotulos = [uf.rotulo_historico(t) for t in ["Q1 2026", "Q2 2025", "Q4 2025", "Q2 2026"]]
    assert sorted(rotulos) == ["2025-Q2", "2025-Q4", "2026-Q1", "2026-Q2"]
    # E o formato ingenuo, para contraste, ordenaria errado:
    assert sorted(["Q1 2026", "Q2 2025"]) == ["Q1 2026", "Q2 2025"]


def test_comparacao_de_trimestres():
    assert uf.e_mais_novo("Q2 2026", "Q1 2026")
    assert uf.e_mais_novo("Q1 2026", "Q4 2025")
    assert not uf.e_mais_novo("Q1 2026", "Q1 2026")
    assert not uf.e_mais_novo("Q4 2025", "Q1 2026")


# ---------------------------------------------------------------------------
# Traducao das demonstracoes: numeros conferidos a mao
# ---------------------------------------------------------------------------
def test_traduz_o_2t26_da_exxon_com_os_numeros_verificados():
    bloco = uf.monta_trimestre(_bruto())
    assert bloco["trimestre"] == "Q2 2026"
    assert bloco["receita"] == 114_529
    assert bloco["lucro_liquido"] == 14_525
    assert bloco["fluxo_caixa_operacional"] == 23_555
    assert bloco["capex"] == -6_527
    assert bloco["fcf"] == 17_028
    # Divida liquida publicada: 42.368 - 10.588 = 31.780
    assert bloco["divida_liquida"] == 31_780


def test_margem_e_recalculada_e_nao_copiada_da_fonte():
    """A margem publicada pela fonte nao fecha com os proprios numeros dela.

    A fonte publica "Profit Margin" de 12,99% para o 2T26 da Exxon, mas divide
    o lucro por uma receita menor que a linha "Revenue" que ela mesma exibe
    (114.529). Com os dois numeros que guardamos, a conta da 12,68%.

    Guardar 12,99% ao lado de receita 114.529 e lucro 14.525 deixaria o JSON
    internamente contraditorio, e a checagem de coerencia acusaria a cada build.
    Por isso a margem e sempre recalculada dos campos que ficam gravados.
    """
    bloco = uf.monta_trimestre(_bruto())
    assert bloco["margem_liquida_pct"] == pytest.approx(14_525 / 114_529 * 100, abs=0.01)
    assert uf.valida_coerencia(bloco) == []


def test_ebitda_cai_para_ebit_mais_depreciacao_quando_a_linha_falta():
    bloco = uf.monta_trimestre(_bruto())
    assert bloco["ebitda"] == XOM_Q2_2026["ebit"] + XOM_Q2_2026["depreciacao"]


def test_ebitda_direto_tem_precedencia_sobre_o_calculo():
    bloco = uf.monta_trimestre(_bruto({"ebitda": 25_000}))
    assert bloco["ebitda"] == 25_000


def test_capex_e_sempre_negativo():
    assert uf.monta_trimestre(_bruto({"capex": 6_527}))["capex"] == -6_527


def test_fcf_e_derivado_quando_a_fonte_nao_publica():
    bloco = uf.monta_trimestre(_bruto({"fcf": None}))
    assert bloco["fcf"] == 23_555 - 6_527


def test_divida_liquida_desconta_caixa_e_aplicacoes():
    bloco = uf.monta_trimestre(_bruto({"caixa": 8_000, "investimentos_curto": 2_588}))
    assert bloco["divida_liquida"] == 42_368 - 10_588


def test_roe_e_roa_usam_lucro_de_doze_meses():
    """Trimestre isolado daria um retorno ~4x menor e incomparavel com o ano."""
    bloco = uf.monta_trimestre(_bruto(), ttm={"lucro_liquido": 32_781})
    assert bloco["roe_pct"] == pytest.approx(32_781 / 259_957 * 100, abs=0.01)
    assert bloco["roa_pct"] == pytest.approx(32_781 / 476_000 * 100, abs=0.01)


def test_sem_ttm_o_retorno_fica_nulo_em_vez_de_errado():
    bloco = uf.monta_trimestre(_bruto(), ttm={})
    assert bloco["roe_pct"] is None and bloco["roa_pct"] is None


def test_divida_patrimonio_em_percentual():
    bloco = uf.monta_trimestre(_bruto())
    assert bloco["divida_patrimonio_pct"] == pytest.approx(42_368 / 259_957 * 100, abs=0.1)


# ---------------------------------------------------------------------------
# Leitura dos DataFrames do yfinance
# ---------------------------------------------------------------------------
def _df(linhas: dict, colunas):
    return pd.DataFrame(linhas, index=colunas).T


def test_le_dataframes_e_converte_para_milhoes():
    colunas = [pd.Timestamp("2026-06-30"), pd.Timestamp("2026-03-31")]
    income = _df({"Total Revenue": [114_529e6, 83_161e6], "Net Income": [14_525e6, 4_183e6]}, colunas)
    cash = _df({"Operating Cash Flow": [23_555e6, 8_705e6], "Capital Expenditure": [-6_527e6, -6_470e6]}, colunas)
    balance = _df({"Total Debt": [42_368e6, 47_661e6], "Cash And Cash Equivalents": [10_588e6, 8_435e6]}, colunas)

    bruto = uf.coleta_bruto(income, cash, balance)
    assert bruto["fim"] == date(2026, 6, 30)
    assert bruto["linhas"]["receita"] == pytest.approx(114_529)
    assert bruto["linhas"]["fco"] == pytest.approx(23_555)
    assert bruto["linhas"]["divida_total"] == pytest.approx(42_368)


def test_ttm_so_e_calculado_com_quatro_trimestres_completos():
    colunas = [pd.Timestamp("2026-06-30"), pd.Timestamp("2026-03-31")]
    income = _df({"Total Revenue": [1e6, 1e6], "Net Income": [1e6, 1e6]}, colunas)
    bruto = uf.coleta_bruto(income, None, None)
    assert bruto["ttm"] == {}  # so 2 trimestres: nao inventa um TTM parcial


def test_demonstracao_vazia_devolve_none():
    assert uf.coleta_bruto(pd.DataFrame(), None, None) is None


# ---------------------------------------------------------------------------
# Validacao de coerencia -- o numero plausivel no campo errado
# ---------------------------------------------------------------------------
def test_ebitda_maior_que_receita_e_incoerente():
    avisos = uf.valida_coerencia({"receita": 100, "ebitda": 150})
    assert any("EBITDA" in a for a in avisos)


def test_fcf_que_nao_fecha_com_fco_menos_capex_e_incoerente():
    avisos = uf.valida_coerencia({"fluxo_caixa_operacional": 100, "capex": -30, "fcf": 90})
    assert any("FCF" in a for a in avisos)


def test_fcf_dentro_da_tolerancia_passa():
    assert uf.valida_coerencia({"fluxo_caixa_operacional": 100, "capex": -30, "fcf": 70.5}) == []


def test_margem_que_nao_bate_com_lucro_sobre_receita_e_incoerente():
    avisos = uf.valida_coerencia({"receita": 1000, "lucro_liquido": 100, "margem_liquida_pct": 25})
    assert any("margem" in a for a in avisos)


def test_bloco_da_exxon_e_coerente():
    assert uf.valida_coerencia(uf.monta_trimestre(_bruto())) == []


def test_faixa_pega_valor_absurdo():
    problemas = dict(uf.valida_campos({"receita": 999_999_999}))
    assert "receita" in problemas


# ---------------------------------------------------------------------------
# Rotacao de trimestre
# ---------------------------------------------------------------------------
def test_trimestre_novo_rotaciona_para_o_historico(dados):
    anterior = dados["empresas"][0]["q_recente"]["trimestre"]
    saida, rel = uf.aplica_fundamentos(dados, _coletado())
    xom = saida["empresas"][0]

    assert xom["q_recente"]["trimestre"] == "Q2 2026"
    assert xom["q_recente"]["receita"] == 114_529
    assert [h["periodo"] for h in xom["historico"]] == [uf.rotulo_historico(anterior)]
    assert xom["historico"][0]["receita"] == 83_160  # o 1T26 que estava em q_recente
    assert len(rel.novos) == 1 and rel.novos[0]["para"] == "Q2 2026"


def test_mesmo_trimestre_nao_sobrescreve_dado_curado(dados):
    coletado = _coletado(fim=date(2026, 3, 31))
    saida, rel = uf.aplica_fundamentos(dados, coletado)
    assert saida["empresas"][0]["q_recente"] == dados["empresas"][0]["q_recente"]
    assert saida["empresas"][0]["historico"] == []
    assert rel.novos == []
    assert any(d["ticker"] == "XOM" for d in rel.divergencias)


def test_divergencia_grande_no_mesmo_trimestre_vira_aviso(dados):
    saida, rel = uf.aplica_fundamentos(dados, _coletado(fim=date(2026, 3, 31)))
    campos = {d["campo"] for d in rel.divergencias}
    assert "receita" in campos  # 114.529 da fonte vs 83.160 curado


def test_empresa_sem_resposta_fica_intacta(dados):
    saida, rel = uf.aplica_fundamentos(dados, {})
    assert saida["empresas"] == dados["empresas"]
    assert len(rel.falhas) == len(dados["empresas"])


def test_producao_e_preservada_e_marcada_como_carregada(dados):
    producao_antes = dados["empresas"][0]["q_recente"]["producao_kboed"]
    saida, _ = uf.aplica_fundamentos(dados, _coletado())
    xom = saida["empresas"][0]
    assert xom["q_recente"]["producao_kboed"] == producao_antes
    prov = xom["proveniencia"]["producao_kboed"]
    assert prov["trimestre_do_dado"] == "Q1 2026"
    assert "carregado" in prov["observacao"]


def test_incoerencia_descarta_a_empresa_inteira(dados):
    """Meio balanco errado e pior que nenhum."""
    saida, rel = uf.aplica_fundamentos(dados, _coletado(linhas={"fcf": 1_000}))
    assert saida["empresas"][0]["q_recente"]["trimestre"] == "Q1 2026"  # nao rotacionou
    assert rel.novos == []
    assert any("incoerentes" in f["detalhe"] for f in rel.falhas)


def test_campo_fora_de_faixa_vira_nulo_e_o_resto_entra(dados):
    saida, rel = uf.aplica_fundamentos(dados, _coletado(linhas={"divida_patrimonio_pct": None, "patrimonio": 1}))
    # patrimonio ridiculo estoura divida/patrimonio, mas o trimestre entra
    assert saida["empresas"][0]["q_recente"]["trimestre"] == "Q2 2026"
    assert saida["empresas"][0]["q_recente"]["divida_patrimonio_pct"] is None
    assert any(r["campo"] == "divida_patrimonio_pct" for r in rel.rejeicoes)


def test_entrada_nao_e_modificada(dados):
    copia = json.loads(json.dumps(dados))
    uf.aplica_fundamentos(dados, _coletado())
    assert dados == copia


def test_ordem_dos_campos_do_trimestre_e_preservada(dados):
    saida, _ = uf.aplica_fundamentos(dados, _coletado())
    assert list(saida["empresas"][0]["q_recente"].keys()) == uf.CAMPOS_TRIMESTRE


def test_historico_acumulado_fica_em_ordem(dados):
    """Dois trimestres seguidos empilham na ordem certa."""
    passo1, _ = uf.aplica_fundamentos(dados, _coletado())
    passo2, _ = uf.aplica_fundamentos(passo1, _coletado(fim=date(2026, 9, 30)))
    xom = passo2["empresas"][0]
    assert [h["periodo"] for h in xom["historico"]] == ["2026-Q1", "2026-Q2"]
    assert xom["q_recente"]["trimestre"] == "Q3 2026"


# ---------------------------------------------------------------------------
# Integracao com o build
# ---------------------------------------------------------------------------
def test_saida_continua_digerivel_pelo_build(dados):
    import build_dashboard as bd

    saida, _ = uf.aplica_fundamentos(dados, _coletado())
    enriquecido = bd.enriquecer(saida)
    xom = enriquecido["empresas"][0]
    assert xom["q_recente"]["derivados"]["margem_ebitda_pct"] == pytest.approx(
        24_263 / 114_529 * 100, abs=0.1
    )


def test_historico_preenchido_liga_a_secao_de_series(dados):
    import build_dashboard as bd

    assert bd.enriquecer(dados)["meta_build"]["tem_historico"] is False
    saida, _ = uf.aplica_fundamentos(dados, _coletado())
    assert bd.enriquecer(saida)["meta_build"]["tem_historico"] is True


# ---------------------------------------------------------------------------
# Backfill do historico
# ---------------------------------------------------------------------------
def _com_anteriores(fins):
    b = _bruto()
    b["anteriores"] = [
        {"fim": f, "linhas": dict(XOM_Q2_2026, receita=100_000 + i), "ttm": {}}
        for i, f in enumerate(fins)
    ]
    return {"XOM": b}


def test_backfill_preenche_varios_trimestres_de_uma_vez(dados):
    """Sem isso a serie historica levaria um ano para ficar util."""
    coletado = _com_anteriores([date(2026, 3, 31), date(2025, 12, 31), date(2025, 9, 30)])
    saida, _ = uf.aplica_fundamentos(dados, coletado)
    periodos = [h["periodo"] for h in saida["empresas"][0]["historico"]]
    assert periodos == ["2025-Q3", "2025-Q4", "2026-Q1"]


def test_backfill_nao_sobrescreve_o_trimestre_curado(dados):
    """O 1T26 que sai de q_recente vale mais que a versao da fonte."""
    curado = dados["empresas"][0]["q_recente"]["receita"]
    saida, _ = uf.aplica_fundamentos(dados, _com_anteriores([date(2026, 3, 31)]))
    q1 = next(h for h in saida["empresas"][0]["historico"] if h["periodo"] == "2026-Q1")
    assert q1["receita"] == curado


def test_backfill_ignora_trimestre_igual_ou_mais_novo_que_o_atual(dados):
    saida, _ = uf.aplica_fundamentos(dados, _com_anteriores([date(2026, 6, 30), date(2026, 9, 30)]))
    periodos = [h["periodo"] for h in saida["empresas"][0]["historico"]]
    assert periodos == ["2026-Q1"]  # so o que saiu de q_recente


def test_backfill_descarta_trimestre_incoerente(dados):
    coletado = _com_anteriores([date(2025, 12, 31)])
    coletado["XOM"]["anteriores"][0]["linhas"]["fcf"] = 999_999
    saida, _ = uf.aplica_fundamentos(dados, coletado)
    assert [h["periodo"] for h in saida["empresas"][0]["historico"]] == ["2026-Q1"]


# ---------------------------------------------------------------------------
# Moeda: a guarda que as outras checagens nao davam
# ---------------------------------------------------------------------------
#
# Cenario CONSTRUIDO, nao um trimestre real: sao os numeros curados do 2T26 da
# Petrobras (em US$ milhoes) multiplicados por 5,3 e carimbados com fim em
# 30/09/2026. Isola exatamente a variavel sob teste -- a moeda -- sem inventar
# demonstracao nenhuma.
#
# A ancora de realidade existe e e publica: a Petrobras divulgou lucro liquido
# de R$ 39,8 bilhoes no 3T26. A fonte devolve a moeda FUNCIONAL da empresa, e a
# da Petrobras e o real.
TAXA_BRL = 5.3

PBR_Q2_2026_USD = {
    "receita": 33_607,
    "lucro_liquido": 10_428,
    "ebit": 14_717,
    "depreciacao": 4_566,
    "fco": 12_300,
    "capex": -4_566,
    "fcf": 7_734,
    "divida_total": 71_008,
    "caixa": 10_588,
}


def _pbr_em_brl():
    return {k: round(v * TAXA_BRL) for k, v in PBR_Q2_2026_USD.items()}


def _bruto_pbr_brl(moeda="BRL"):
    return {"PBR": {"fim": date(2026, 9, 30), "linhas": _pbr_em_brl(), "ttm": None, "moeda": moeda}}


def test_as_checagens_de_coerencia_sao_CEGAS_a_moeda():
    """A demonstracao do porque a guarda precisou existir.

    As cinco identidades de `valida_coerencia` comparam campos ENTRE SI. Nenhuma
    compara com o mundo externo, entao todas sobrevivem a multiplicar o balanco
    inteiro por uma constante. Este teste afirma essa cegueira de proposito: se
    alguem um dia achar que a coerencia ja protege contra moeda, o nome do teste
    responde.
    """
    bloco = uf.monta_trimestre({"fim": date(2026, 9, 30), "linhas": _pbr_em_brl(), "ttm": None})
    assert uf.valida_coerencia(bloco) == []


def test_a_faixa_sozinha_deixaria_passar_quase_tudo_em_BRL():
    """E o segundo motivo: campo fora de faixa e ANULADO, nao descarta a empresa.

    Em BRL, receita (~R$ 178 bi), lucro (~R$ 55 bi) e EBITDA passam nas faixas.
    So a divida liquida estoura. Sem a guarda de moeda, o trimestre entraria
    como USD com a divida nula -- e a Petrobras apareceria ~5,3x mais eficiente
    por barril e ~5,3x mais barata no EV/EBITDA.
    """
    bloco = uf.monta_trimestre({"fim": date(2026, 9, 30), "linhas": _pbr_em_brl(), "ttm": None})
    reprovados = {campo for campo, _ in uf.valida_campos(bloco)}
    assert "receita" not in reprovados
    assert "ebitda" not in reprovados
    assert "divida_liquida" in reprovados


def test_moeda_diferente_de_usd_descarta_a_empresa_inteira(dados):
    _, rel = uf.aplica_fundamentos(dados, _bruto_pbr_brl(), hoje=date(2026, 11, 13))
    assert not rel.novos, "trimestre em BRL nao pode ser promovido"
    assert any(r["campo"] == "moeda" for r in rel.rejeicoes)
    assert any("BRL" in f["detalhe"] for f in rel.falhas)


def test_trimestre_em_brl_nao_altera_o_json(dados):
    """Rejeitar nao basta: o bloco curado tem de ficar intacto."""
    antes = json.loads(json.dumps(dados))
    saida, _ = uf.aplica_fundamentos(dados, _bruto_pbr_brl(), hoje=date(2026, 11, 13))
    pbr_antes = next(e for e in antes["empresas"] if e["ticker"] == "PBR")
    pbr_depois = next(e for e in saida["empresas"] if e["ticker"] == "PBR")
    assert pbr_antes["q_recente"] == pbr_depois["q_recente"]
    assert pbr_antes["historico"] == pbr_depois["historico"]


def test_usd_passa_pela_guarda_de_moeda():
    assert uf.valida_moeda("USD") is None
    assert uf.valida_moeda("usd") is None


def test_sem_metadado_de_moeda_a_guarda_nao_opina():
    """None nao e 'moeda errada': e 'nao sei'. Quem cobre esse caso e a escala."""
    assert uf.valida_moeda(None) is None


# ---------------------------------------------------------------------------
# Escala: a defesa para quando o metadado de moeda some
# ---------------------------------------------------------------------------
def test_escala_pega_o_salto_de_moeda_mesmo_sem_metadado(dados):
    """O modo de falha mais perigoso e a guarda que para de guardar em silencio.

    Aqui a fonte nao informa a moeda (`moeda=None`), entao `valida_moeda` se
    cala -- e o trimestre em BRL tem de morrer na escala.
    """
    _, rel = uf.aplica_fundamentos(dados, _bruto_pbr_brl(moeda=None), hoje=date(2026, 11, 13))
    assert not rel.novos
    assert any(r["campo"] == "escala" for r in rel.rejeicoes)


def test_escala_nao_barra_a_maior_variacao_real_da_serie():
    """Calibragem contra o dado de verdade, nao contra um numero escolhido a dedo.

    O maior salto trimestral de receita das sete e o da propria Petrobras,
    1T26 -> 2T26: 23.540 -> 33.607, ou +42,8%. Se o limite reprovasse isso, ele
    estaria reprovando desempenho.
    """
    assert uf.valida_escala(33_607, 23_540) is None


def test_escala_nao_opina_sem_base_de_comparacao():
    assert uf.valida_escala(100_000, None) is None
    assert uf.valida_escala(100_000, 0) is None
    assert uf.valida_escala(None, 23_540) is None


def test_escala_tambem_pega_queda_absurda():
    """Simetrica: milhoes virando bilhoes erra para o outro lado."""
    assert uf.valida_escala(33, 33_607) is not None


# ---------------------------------------------------------------------------
# O caso que a escala NAO pega -- e que por isso e o mais perigoso
# ---------------------------------------------------------------------------
#
# O BRL se denuncia pelo tamanho: 5,3x nao passa despercebido. O EUR nao. Uma
# demonstracao devolvida em euros em vez de dolares erra por ~8% -- pequeno
# demais para qualquer checagem de magnitude, grande demais para nao corromper
# toda comparacao entre as sete.
#
# O cenario e plausivel: a TotalEnergies e uma companhia francesa que REPORTA em
# dolares. Basta a fonte passar a devolver a moeda local para o payload inteiro
# ficar 8% errado so para ela -- e nada na tela avisaria.
TAXA_EUR = 0.92

TTE_Q1_2026_USD = {
    "receita": 49_516,
    "lucro_liquido": 5_810,
    "ebit": 9_683,
    "depreciacao": 4_621,
    "fco": 3_361,
    "capex": -4_621,
    "fcf": -1_260,
    "divida_total": 40_000,
    "caixa": 74_142,
}


def _bruto_tte_em_eur():
    linhas = {k: round(v * TAXA_EUR) for k, v in TTE_Q1_2026_USD.items()}
    return {"TTE": {"fim": date(2026, 9, 30), "linhas": linhas, "ttm": None, "moeda": "EUR"}}


def test_moeda_errada_por_margem_PEQUENA_ainda_assim_descarta(dados):
    """Isola a guarda de moeda da guarda de escala.

    Em euros a receita fica em 0,92x -- dentro de qualquer limite de variacao
    razoavel, e portanto INVISIVEL para `valida_escala`. Se a rejeicao por moeda
    nao interromper o processamento da empresa, este trimestre e promovido com
    todos os valores 8% menores, e nenhuma outra checagem reclama.

    Este teste existe porque a versao anterior dele nao existia: removendo o
    `continue` da guarda de moeda, a suite inteira continuava verde -- a
    rejeicao por ESCALA do caso BRL mascarava a falta. Um teste que so sabe
    reprovar quando duas defesas caem juntas nao testa nenhuma das duas.
    """
    # Primeiro a premissa: a escala realmente nao ve nada de errado aqui.
    assert uf.valida_escala(round(49_516 * TAXA_EUR), 49_516) is None

    saida, rel = uf.aplica_fundamentos(dados, _bruto_tte_em_eur(), hoje=date(2026, 11, 13))
    assert not rel.novos, "trimestre em EUR nao pode ser promovido"
    assert any(r["campo"] == "moeda" and "EUR" in r["motivo"] for r in rel.rejeicoes)
    assert not any(r["campo"] == "escala" for r in rel.rejeicoes), (
        "a escala nao deve ser quem barra aqui -- se for, o teste parou de isolar a moeda"
    )
    tte = next(e for e in saida["empresas"] if e["ticker"] == "TTE")
    assert tte["q_recente"]["trimestre"] == "Q1 2026"



# ---------------------------------------------------------------------------
# Fonte primaria: a Petrobras sai da CVM, nao do Yahoo
# ---------------------------------------------------------------------------
import ptax  # noqa: E402

_REL = json.loads((Path(__file__).parent / "fixtures" / "cvm_pbr_release.json").read_text(encoding="utf-8"))
_PBR_2T26 = _REL["trimestres"]["2026-Q2"]


def _bruto_cvm(convertido=True):
    """2T26 da Petrobras com os reais do release e a PTAX do arquivo de verdade."""
    t = ptax.taxas("2026-Q2")
    m, f = (t["media"], t["fechamento"]) if convertido else (1.0, 1.0)
    v = _PBR_2T26
    return {
        "fim": date(2026, 6, 30),
        "linhas": {
            "receita": v["receita_brl"] / m,
            "lucro_liquido": v["lucro_liquido_brl"] / m,
            "ebitda": v["ebitda_brl"] / m,
            "fco": v["fco_brl"] / m,
            "capex": v["capex_brl"] / m,
            "divida_total": (v["divida_liquida_brl"] + 50_000) / f,
            "caixa": 50_000 / f,
            "patrimonio": 481_000 / f,
            "ativos": 1_280_000 / f,
        },
        "ttm": {"lucro_liquido": 25_000},
        "anteriores": [],
        "moeda": "USD",
        "fonte": "CVM Dados Abertos (ITR/DFP consolidado), convertido pela PTAX do Banco Central",
        "conversao": {"moeda_origem": "BRL", "ptax_media": t["media"], "ptax_fechamento": t["fechamento"]},
    }


def test_petrobras_convertida_e_promovida_com_a_divida_que_a_empresa_divulga(dados):
    saida, rel = uf.aplica_fundamentos(dados, {"PBR": _bruto_cvm()}, hoje=date(2026, 11, 14))
    assert [n["ticker"] for n in rel.novos] == ["PBR"]
    q = next(e for e in saida["empresas"] if e["ticker"] == "PBR")["q_recente"]
    assert q["trimestre"] == "Q2 2026"
    # US$ 60.388 milhoes e o numero do release da companhia.
    assert q["divida_liquida"] == pytest.approx(_PBR_2T26["divida_liquida_usd"], abs=1)
    assert q["fcf"] == q["fluxo_caixa_operacional"] + q["capex"]


def test_proveniencia_registra_a_fonte_real_e_as_taxas_usadas(dados):
    """Valor convertido sem a taxa ao lado e valor que ninguem consegue refazer."""
    saida, _ = uf.aplica_fundamentos(dados, {"PBR": _bruto_cvm()}, hoje=date(2026, 11, 14))
    prov = next(e for e in saida["empresas"] if e["ticker"] == "PBR")["proveniencia"]["fundamentos"]
    assert "CVM" in prov["fonte"] and "Yahoo" not in prov["fonte"]
    assert prov["conversao"]["ptax_media"] == 5.0494
    assert prov["conversao"]["ptax_fechamento"] == 5.1766


def test_as_outras_empresas_continuam_declarando_o_yahoo(dados):
    saida, _ = uf.aplica_fundamentos(dados, _coletado(), hoje=date(2026, 11, 14))
    prov = next(e for e in saida["empresas"] if e["ticker"] == "XOM")["proveniencia"]["fundamentos"]
    assert prov["fonte"].startswith("Yahoo Finance")
    assert "conversao" not in prov


def test_conversao_ESQUECIDA_morre_na_escala(dados):
    """Fonte primaria nao e salvo-conduto.

    Aqui a coleta entrega reais carimbados como "USD" -- o erro que uma mudanca
    descuidada em `coleta_cvm` produziria. A guarda de moeda acredita no carimbo;
    quem barra e a escala: R$ 169.530 mi sobre os US$ 23.540 mi do trimestre
    curado e um salto de 7x.
    """
    _, rel = uf.aplica_fundamentos(dados, {"PBR": _bruto_cvm(convertido=False)}, hoje=date(2026, 11, 14))
    assert not rel.novos
    assert any(r["campo"] == "escala" for r in rel.rejeicoes)


def test_pbr_vai_para_a_fonte_primaria_e_nunca_para_o_yahoo(monkeypatch):
    consultados = []

    class _Papel:
        quarterly_income_stmt = quarterly_cashflow = quarterly_balance_sheet = None
        info = {}

    class _Yf:
        @staticmethod
        def Ticker(t, session):
            assert session.headers["User-Agent"] == ptax.AGENTE
            consultados.append(t)
            return _Papel()

    # O CI nao instala as dependencias de rede: as duas bibliotecas entram falsas.
    requests = SimpleNamespace(Session=lambda: SimpleNamespace(headers={}))
    monkeypatch.setitem(sys.modules, "requests", requests)
    monkeypatch.setitem(sys.modules, "yfinance", _Yf)
    monkeypatch.setitem(uf.FONTES_PRIMARIAS, "PBR", lambda: _bruto_cvm())
    coletado = uf.busca_fundamentos(["XOM", "PBR"])
    assert consultados == ["XOM"]
    assert coletado["PBR"]["moeda"] == "USD"


def test_ptax_incompleta_vira_ausencia_e_nao_excecao(monkeypatch, capsys):
    """Balanco ja na CVM mas trimestre sem PTAX completa: nada e promovido, e o motivo aparece."""

    def _sem_ptax():
        raise ptax.PtaxIncompleta("PTAX de 2026-Q3 com 12 dias uteis (minimo 55)")

    monkeypatch.setitem(uf.FONTES_PRIMARIAS, "PBR", _sem_ptax)
    assert uf.busca_primaria("PBR") is None
    assert "12 dias uteis" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Remuneracao ao acionista em caixa: dividendos pagos e recompras
# ---------------------------------------------------------------------------
def test_le_dividendos_e_recompras_da_dfc_como_valores_distribuidos_positivos():
    """A fonte traz saidas de financiamento NEGATIVAS; o JSON guarda o distribuido."""
    colunas = [pd.Timestamp("2026-09-30"), pd.Timestamp("2026-06-30")]
    income = _df({"Total Revenue": [110_503e6, 114_529e6], "Net Income": [15_413e6, 14_525e6]}, colunas)
    cash = _df({
        "Operating Cash Flow": [25_700e6, 23_555e6], "Capital Expenditure": [-6_600e6, -6_527e6],
        "Cash Dividends Paid": [-4_300e6, -4_290e6], "Repurchase Of Capital Stock": [-5_000e6, -5_100e6],
    }, colunas)
    balance = _df({"Total Debt": [42_000e6, 42_368e6], "Cash And Cash Equivalents": [10_000e6, 10_588e6]}, colunas)
    bruto = uf.coleta_bruto(income, cash, balance)
    bloco = uf.monta_trimestre(bruto)
    assert bloco["dividendos_pagos"] == 4_300
    assert bloco["recompras"] == 5_000
    assert bruto["anteriores"][0]["linhas"]["recompras"] == pytest.approx(-5_100)


def test_recompra_ausente_fica_ausente_e_nao_vira_zero():
    """"Nao houve recompra" e "nao sei" sao afirmacoes diferentes."""
    bloco = uf.monta_trimestre(_bruto({"dividendos": -4_300}))
    assert bloco["dividendos_pagos"] == 4_300
    assert bloco["recompras"] is None


def _bruto_com_anteriores(moeda="USD"):
    """XOM: coluna atual 2026-Q2 e duas anteriores, com dividendos e recompras."""
    base = _bruto({"dividendos": -4_290, "recompras": -5_100})
    base["moeda"] = moeda
    base["anteriores"] = [
        {"fim": date(2026, 3, 31), "linhas": {"dividendos": -4_270, "recompras": -4_800}, "ttm": {}},
        {"fim": date(2025, 12, 31), "linhas": {"dividendos": -4_250, "recompras": None}, "ttm": {}},
    ]
    return {"XOM": base}


def _com_historico(dados):
    xom = next(e for e in dados["empresas"] if e["ticker"] == "XOM")
    xom["q_recente"]["trimestre"] = "Q2 2026"
    xom["historico"] = [
        {"periodo": "2025-Q4", "receita": 80_039},
        {"periodo": "2026-Q1", "receita": 83_160, "dividendos_pagos": 9_999},
    ]
    return xom


def test_preenche_distribuicoes_em_trimestres_ja_curados(dados):
    xom = _com_historico(dados)
    rel = uf.Relatorio()
    tocados = uf.preenche_lacunas(dados, _bruto_com_anteriores(), rel)
    assert tocados == {"XOM"}
    assert xom["q_recente"]["dividendos_pagos"] == 4_290
    assert xom["q_recente"]["recompras"] == 5_100
    assert xom["historico"][0]["dividendos_pagos"] == 4_250
    assert "recompras" not in xom["historico"][0]  # a fonte nao trouxe: nao inventa zero
    assert xom["historico"][1]["recompras"] == 4_800
    assert {(p["periodo"], p["campo"]) for p in rel.preenchidos} >= {("2026-Q2", "dividendos_pagos")}


def test_preenchimento_nunca_sobrescreve_valor_existente(dados):
    """O 9.999 do 1T26 e curado: a fonte dizer 4.270 nao o troca -- vira so silencio."""
    xom = _com_historico(dados)
    uf.preenche_lacunas(dados, _bruto_com_anteriores(), uf.Relatorio())
    assert xom["historico"][1]["dividendos_pagos"] == 9_999


def test_preenchimento_ignora_fonte_fora_de_usd(dados):
    xom = _com_historico(dados)
    rel = uf.Relatorio()
    assert uf.preenche_lacunas(dados, _bruto_com_anteriores(moeda="BRL"), rel) == set()
    assert "dividendos_pagos" not in xom["q_recente"] or xom["q_recente"]["dividendos_pagos"] is None


def test_preenchimento_rejeita_valor_fora_de_faixa(dados):
    _com_historico(dados)
    coletado = _bruto_com_anteriores()
    coletado["XOM"]["linhas"]["dividendos"] = -400_000  # unidade errada
    rel = uf.Relatorio()
    uf.preenche_lacunas(dados, coletado, rel)
    assert any(r["campo"] == "dividendos_pagos" and "fora da faixa" in r["motivo"] for r in rel.rejeicoes)


def test_preenchimento_reescreve_so_as_linhas_da_empresa_tocada(dados):
    """Escrita cirurgica: o resto do arquivo fica byte a byte igual."""
    import difflib

    bruto = SNAPSHOT.read_text(encoding="utf-8")
    rel = uf.Relatorio()
    trimestre = next(e for e in dados["empresas"] if e["ticker"] == "XOM")["q_recente"]["trimestre"]
    fim = uf.fim_do_trimestre(trimestre)
    coletado = {"XOM": {"fim": fim, "linhas": {"dividendos": -4_000, "recompras": -3_000}, "moeda": "USD"}}
    tocados = uf.preenche_lacunas(dados, coletado, rel)
    assert tocados == {"XOM"}
    novo = uf.reescreve_json(bruto, dados, tocados, date(2026, 11, 21))
    xom = next(e for e in json.loads(novo)["empresas"] if e["ticker"] == "XOM")
    assert (xom["q_recente"]["dividendos_pagos"], xom["q_recente"]["recompras"]) == (4_000, 3_000)
    difs = [ln for ln in difflib.unified_diff(bruto.splitlines(), novo.splitlines(), lineterm="", n=0)
            if ln.startswith(("-", "+")) and not ln.startswith(("---", "+++"))]
    assert all("CVX" not in ln and "PBR" not in ln for ln in difs)


# ---------------------------------------------------------------------------
# Divida liquida e nao controladores: mesma definicao, completados por periodo
# ---------------------------------------------------------------------------
def test_nao_controladores_saem_do_balanco():
    bloco = uf.monta_trimestre(_bruto({"nao_controladores": 17_420}))
    assert bloco["nao_controladores"] == 17_420


def test_divida_liquida_e_bruta_menos_caixa_e_aplicacoes_de_curto_prazo():
    L = {"divida_total": 70_000.0, "caixa": 30_000.0, "investimentos_curto": 1_000.0}
    assert uf._divida_liquida(L) == 39_000.0
    assert uf._divida_liquida({"caixa": 30_000.0}) is None  # sem divida, nao ha conta


def test_lacuna_de_divida_liquida_e_preenchida_pelo_periodo_exato(dados):
    """O 1T26 anulado por curadoria (definicao/sinal errados) volta pela fonte, na definicao unica."""
    xom = _com_historico(dados)
    coletado = _bruto_com_anteriores()
    coletado["XOM"]["anteriores"][0]["linhas"].update(
        {"divida_total": 42_000.0, "caixa": 3_000.0, "investimentos_curto": None, "nao_controladores": 7_100.0}
    )
    rel = uf.Relatorio()
    uf.preenche_lacunas(dados, coletado, rel)
    q1 = xom["historico"][1]
    assert (q1["divida_liquida"], q1["nao_controladores"]) == (39_000, 7_100)
    assert "divida_liquida" not in xom["historico"][0]  # 4T25 sem balanco na fonte: fica vazio


def test_lacuna_de_divida_nao_sobrescreve_o_curado(dados):
    xom = _com_historico(dados)
    xom["historico"][1]["divida_liquida"] = 1
    coletado = _bruto_com_anteriores()
    coletado["XOM"]["anteriores"][0]["linhas"].update({"divida_total": 42_000.0, "caixa": 3_000.0})
    uf.preenche_lacunas(dados, coletado, uf.Relatorio())
    assert xom["historico"][1]["divida_liquida"] == 1


def test_promover_trimestre_preserva_a_proveniencia_curada(dados):
    """A origem das recompras curadas a mao nao pode sumir quando o trimestre vira."""
    pbr = next(e for e in dados["empresas"] if e["ticker"] == "PBR")
    pbr.setdefault("proveniencia", {})["recompras"] = {"fonte": "curadoria"}
    saida, rel = uf.aplica_fundamentos(dados, {"PBR": _bruto_cvm()}, hoje=date(2026, 11, 14))
    assert [n["ticker"] for n in rel.novos] == ["PBR"]
    prov = next(e for e in saida["empresas"] if e["ticker"] == "PBR")["proveniencia"]
    assert prov["recompras"] == {"fonte": "curadoria"}
    assert "CVM" in prov["fundamentos"]["fonte"]


def test_balanco_atrasado_nao_entra_com_o_rotulo_do_trimestre_novo():
    """DRE do 3T publicada e balanco ainda no 2T: o saldo do 2T nao pode virar o do 3T."""
    income = _df({"Total Revenue": [110_000e6, 100_000e6], "Net Income": [15_000e6, 14_000e6]},
                 [pd.Timestamp("2026-09-30"), pd.Timestamp("2026-06-30")])
    cash = _df({"Operating Cash Flow": [25_000e6, 23_000e6], "Capital Expenditure": [-6_000e6, -6_500e6]},
               [pd.Timestamp("2026-09-30"), pd.Timestamp("2026-06-30")])
    balance = _df({"Total Debt": [42_368e6], "Cash And Cash Equivalents": [10_588e6], "Minority Interest": [6_731e6]},
                  [pd.Timestamp("2026-06-30")])
    bruto = uf.coleta_bruto(income, cash, balance)
    assert bruto["linhas"]["divida_total"] is None
    assert bruto["linhas"]["nao_controladores"] is None
    assert bruto["linhas"]["fco"] == pytest.approx(25_000)
    # O 2T continua com o saldo certo, na coluna certa.
    assert bruto["anteriores"][0]["linhas"]["divida_total"] == pytest.approx(42_368)


def test_preco_realizado_nao_e_carregado_para_o_trimestre_novo(dados):
    """Producao velha e denominador aproximado; preco velho e outro numero."""
    pbr = next(e for e in dados["empresas"] if e["ticker"] == "PBR")
    pbr["q_recente"]["preco_realizado_liquidos_usd"] = 80.0
    pbr.setdefault("proveniencia", {})["preco_realizado"] = {"fonte": "release"}
    saida, rel = uf.aplica_fundamentos(dados, {"PBR": _bruto_cvm()}, hoje=date(2026, 11, 14))
    assert [n["ticker"] for n in rel.novos] == ["PBR"]
    nova = next(e for e in saida["empresas"] if e["ticker"] == "PBR")
    assert nova["q_recente"]["preco_realizado_liquidos_usd"] is None
    assert "preco_realizado" not in nova["proveniencia"]
