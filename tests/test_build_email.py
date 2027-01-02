"""Testes do corpo do e-mail diario.

O e-mail e a unica peca que chega ao leitor todo dia, e era a unica sem
cobertura. Os testes leem o snapshot congelado, nao o arquivo vivo: ver
tests/fixtures/LEIA-ME.md.
"""
import json
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

import build_dashboard as bd  # noqa: E402
import build_email as be  # noqa: E402

SNAPSHOT = Path(__file__).resolve().parent / "fixtures" / "indicadores_snapshot.json"


@pytest.fixture()
def dados():
    return bd.enriquecer(json.loads(SNAPSHOT.read_text(encoding="utf-8")))


@pytest.fixture()
def relatorio():
    return {
        "gerado_em": "2026-08-21T22:30:00+00:00",
        "mudancas": [
            {"ticker": "XOM", "campo": "preco_acao", "antes": 159.75, "depois": 161.20, "var_pct": 0.91},
            {"ticker": "PBR", "campo": "preco_acao", "antes": 17.76, "depois": 17.31, "var_pct": -2.53},
        ],
        "rejeicoes": [{"ticker": "BP", "campo": "pe", "valor": 12.68,
                       "motivo": "variacao acima do limite", "mantido": 4.90}],
        "falhas": [],
        "variacao_dia": {"XOM": 0.91, "PBR": -2.53},
    }


# ---------------------------------------------------------------------------
# Formatacao
# ---------------------------------------------------------------------------
def test_numero_sai_no_padrao_brasileiro():
    assert be.num(1234.56) == "1.234,56"
    assert be.num(656878, 0) == "656.878"
    assert be.num(None) == "—"


def test_ausente_nao_vira_zero():
    """Buraco de dado tem de aparecer como buraco, nunca como 0."""
    assert be.num(None, 0) == "—"
    assert be.num(0, 0) == "0"


# ---------------------------------------------------------------------------
# O e-mail e de ESTADO, nao de diff
# ---------------------------------------------------------------------------
def test_nao_lista_campo_a_campo_o_que_mudou(dados, relatorio):
    """Regressao: a lista campo-a-campo repetia a tabela e crescia ate ~35 linhas."""
    h = be.montar(relatorio, dados)
    assert "O que mudou" not in h
    assert "159,75 →" not in h and "17,76 →" not in h


def test_variacao_do_dia_continua_como_coluna(dados, relatorio):
    """Tirar o diff nao pode tirar o movimento do dia."""
    h = be.montar(relatorio, dados)
    assert "Var. dia" in h
    assert "+0,91%" in h and "-2,53%" in h


def test_var_dia_nao_e_a_diferenca_entre_duas_execucoes(dados, relatorio):
    """Reexecucao de 12/12/2026: preco igual ao da execucao anterior, nenhuma
    mudanca de preco no relatorio -- e a coluna tem de mostrar o pregao."""
    rel = dict(relatorio, mudancas=[], variacao_dia={"SHEL": -5.44})
    h = be.montar(rel, dados)
    assert "-5,44%" in h


def test_relatorio_sem_variacao_dia_nao_cai_para_o_diff_de_execucoes(dados, relatorio):
    rel = {k: v for k, v in relatorio.items() if k != "variacao_dia"}
    h = be.montar(rel, dados)
    assert "+0,91%" not in h and "-2,53%" not in h


# ---------------------------------------------------------------------------
# Referencia de periodo -- o defeito que saia todo dia
# ---------------------------------------------------------------------------
def test_referencia_usa_o_trimestre_e_nao_a_data_de_consulta(dados, relatorio):
    """data_consulta e a coleta ORIGINAL dos fundamentos e nao acompanha as
    atualizacoes; o e-mail vinha afirmando uma referencia ja falsa."""
    h = be.montar(relatorio, dados)
    assert dados["empresas"][0]["q_recente"]["trimestre"] in h
    assert dados["referencia"]["data_consulta"] not in h


def test_email_nao_afirma_trimestre_unico_quando_as_empresas_divergem(dados, relatorio):
    """Temporada de balancos: XOM ja no trimestre seguinte, as outras seis nao.

    O e-mail lia `periodo_trimestral`, que o pipeline sobrescrevia com o
    trimestre de quem acabara de ser promovido -- e o resumo diario passava a
    afirmar o periodo do lider para as sete.
    """
    import copy

    misto = copy.deepcopy(dados)
    base = misto["empresas"][1]["q_recente"]["trimestre"]
    misto["empresas"][0]["q_recente"]["trimestre"] = "Q4 2026"
    h = be.montar(relatorio, misto)
    assert "trimestre mais recente de cada empresa" in h
    assert "Q4 2026 (XOM)" in h
    assert base in h
    # e nao reaproveita o campo legado, se ele ainda existir no arquivo
    legado = misto["referencia"].get("periodo_trimestral")
    if legado:
        assert legado not in h


# ---------------------------------------------------------------------------
# Quadro de mercado
# ---------------------------------------------------------------------------
def test_empresas_saem_ordenadas_por_market_cap(dados, relatorio):
    import re
    h = be.montar(relatorio, dados)
    esperado = [e["ticker"] for e in sorted(
        dados["empresas"], key=lambda e: e["mercado"]["market_cap"], reverse=True)]
    assert re.findall(r"<b>([A-Z]{2,4})</b> <span", h) == esperado


def test_mediana_bate_com_o_calculo_direto(dados, relatorio):
    import statistics
    h = be.montar(relatorio, dados)
    esperada = statistics.median([e["anual"]["derivados"]["fcf_yield_pct"] for e in dados["empresas"]])
    assert be.num(esperada, 2) in h


def test_mediana_ignora_ausentes_em_vez_de_trata_los_como_zero():
    """Um None no meio nao pode puxar a mediana para baixo."""
    import statistics
    vals = [10.0, None, 20.0, 30.0]
    limpos = [v for v in vals if isinstance(v, (int, float))]
    assert statistics.median(limpos) == 20.0


def test_mediana_nao_e_calculada_para_escala(dados, relatorio):
    """Mediana de preco ou de market cap nao informa nada -- fica como travessao."""
    assert "preco_acao" not in be.COM_MEDIANA
    assert "market_cap" not in be.COM_MEDIANA


def test_fcf_yield_derivado_chega_ao_email(dados, relatorio):
    """A camada derivada existia e nunca aparecia no e-mail."""
    h = be.montar(relatorio, dados)
    assert "FCF yield" in h
    xom = next(e for e in dados["empresas"] if e["ticker"] == "XOM")
    assert be.num(xom["anual"]["derivados"]["fcf_yield_pct"], 2) in h


def test_tabela_tem_estrutura_semantica(dados, relatorio):
    h = be.montar(relatorio, dados)
    assert "<thead>" in h and "<tfoot>" in h and "<caption" in h
    assert "scope='col'" in h and "scope='row'" in h


# ---------------------------------------------------------------------------
# Alertas x ressalvas permanentes
# ---------------------------------------------------------------------------
def test_rejeicao_aparece_em_destaque_no_topo(dados, relatorio):
    h = be.montar(relatorio, dados)
    assert "Exige atenção" in h
    assert h.index("Exige atenção") < h.index("<table"), "alerta tem de vir antes da tabela"


def test_execucao_limpa_nao_gera_bloco_de_alerta(dados):
    h = be.montar({"mudancas": [], "rejeicoes": [], "falhas": []}, dados)
    assert "Exige atenção" not in h


def test_ressalvas_permanentes_nao_se_disfarcam_de_incidente(dados, relatorio):
    """Sao caracteristicas estaveis da base. Chamar de 'aviso' todo dia treina
    o leitor a ignorar o bloco -- e o aviso novo some junto."""
    h = be.montar(relatorio, dados)
    if bd.validate(dados):
        assert "Ressalvas conhecidas da base" in h
        assert "não ocorrências desta execução" in h


# ---------------------------------------------------------------------------
# Seguranca
# ---------------------------------------------------------------------------
def test_conteudo_do_relatorio_e_escapado(dados):
    """O relatorio vem de fonte externa; nada dele pode virar HTML ativo."""
    rel = {"mudancas": [], "falhas": [],
           "rejeicoes": [{"ticker": "<script>alert(1)</script>", "campo": "pe",
                          "valor": 1, "motivo": "x", "mantido": 2}]}
    h = be.montar(rel, dados)
    assert "<script>alert(1)</script>" not in h
    assert "&lt;script&gt;" in h


def test_dividend_yield_do_email_e_o_de_caixa_e_nao_o_de_mercado(relatorio):
    """O de mercado herda a razao de ADR: a Shell aparecia com 1,64% em vez de ~3,2%.

    Le o arquivo VIVO so para os dividendos pagos (o snapshot congelado e
    anterior as distribuicoes) e FIXA o yield de mercado no valor errado que o
    Yahoo devolvia. Nao pode depender do valor gravado: desde 08/12/2026 a rotina
    corrige esse campo (`arbitra_yield`) e, uma vez corrigido, mercado == caixa
    e a assercao de que divergem passaria a reprovar o proprio conserto.
    """
    bruto = json.loads((SNAPSHOT.parent.parent.parent / "indicadores_oleo_gas.json").read_text(encoding="utf-8"))
    next(e for e in bruto["empresas"] if e["ticker"] == "SHEL")["mercado"]["dividend_yield_pct"] = 1.64
    dados = bd.enriquecer(bruto)
    shel = next(e for e in dados["empresas"] if e["ticker"] == "SHEL")
    caixa = shel["q_recente"]["derivados"]["dividend_yield_caixa_pct"]
    mercado = shel["mercado"]["dividend_yield_pct"]
    assert caixa is not None and abs(caixa - mercado) > 0.5  # o caso real que motivou
    assert be.valor_do_campo(shel, "dividend_yield_caixa_pct", "yield_caixa") == caixa
    h = be.montar(relatorio, dados)
    assert be.num(caixa, 2) in h


def test_sem_caixa_de_12_meses_o_email_cai_para_o_yield_de_mercado():
    e = {"q_recente": {"derivados": {"dividend_yield_caixa_pct": None}}, "mercado": {"dividend_yield_pct": 4.7}}
    assert be.valor_do_campo(e, "dividend_yield_caixa_pct", "yield_caixa") == 4.7


# ---------------------------------------------------------------------------
# Descarte do yield da fonte: conhecido (ressalva, 1 linha) x novo (alerta)
#
# Por duas semanas o e-mail abriu todo dia com "Exige atencao" por causa do
# yield de BP e PBR -- que a rotina ja sabia tratar. Depois, de 08 a 12/12, as
# ressalvas traziam TRES linhas com os numeros do dia num bloco que promete
# "caracteristicas estaveis". Agora: o descarte ja conhecido e uma linha so,
# sem numero; o descarte NOVO (ontem havia valor) e alerta, com os numeros.
# ---------------------------------------------------------------------------
def _descarte(ticker="BP", novo=False, fonte=0.7656, caixa=4.54, razao=5.93):
    return {
        "ticker": ticker, "campo": "dividend_yield_pct", "valor_fonte": fonte,
        "valor_caixa": caixa, "razao": razao, "novo": novo, "motivo": "x",
    }


def _rel(**kw):
    base = {"mudancas": [], "rejeicoes": [], "falhas": [], "descartes": []}
    base.update(kw)
    return base


def test_descartes_conhecidos_viram_uma_linha_sem_os_numeros_do_dia(dados):
    """O caso de 12/12/2026: SHEL 1,58/3,27, BP 0,77/4,83, PBR 24,09/6,78."""
    desc = [_descarte("SHEL", fonte=1.58, caixa=3.27, razao=2.07),
            _descarte("BP", fonte=0.77, caixa=4.83, razao=6.29),
            _descarte("PBR", fonte=24.09, caixa=6.78, razao=0.28)]
    h = be.montar(_rel(descartes=desc), dados)
    assert "Exige atenção" not in h
    rodape = h.split("Ressalvas conhecidas")[1]
    linhas = [li for li in rodape.split("<li") if "Dividend yield de mercado vazio" in li]
    assert len(linhas) == 1, "um fenomeno, uma linha"
    for numero in ("1,58", "0,77", "24,09", "6,29", "2,07"):
        assert numero not in rodape, f"numero do dia {numero} no bloco de caracteristicas estaveis"
    assert "BP, Petrobras e Shell" in rodape  # ordem estavel (por ticker), nomes do arquivo


def test_texto_da_ressalva_e_o_mesmo_qualquer_que_seja_o_numero_do_dia(dados):
    a = be.montar(_rel(descartes=[_descarte(fonte=0.77, caixa=4.83, razao=6.29)]), dados)
    b = be.montar(_rel(descartes=[_descarte(fonte=0.71, caixa=4.20, razao=5.91)]), dados)
    ressalva = lambda h: h.split("Ressalvas conhecidas")[1]  # noqa: E731
    assert ressalva(a) == ressalva(b)


def test_descarte_novo_abre_o_alerta_com_os_numeros(dados):
    h = be.montar(_rel(descartes=[_descarte("XOM", novo=True, fonte=0.42, caixa=2.77, razao=6.6)]), dados)
    alerta = h.split("Exige atenção")[1].split("Ressalvas conhecidas")[0]
    assert "XOM" in alerta and "0,42%" in alerta and "2,77%" in alerta and "6,60×" in alerta


def test_descarte_sem_caixa_para_cruzar_pede_a_janela_e_nao_o_forcar(dados):
    d = {**_descarte(novo=True), "valor_caixa": None, "razao": None}
    h = be.montar(_rel(descartes=[d]), dados)
    alerta = h.split("Exige atenção")[1]
    assert "dividendos_pagos" in alerta and "--forcar" in alerta and "não rode" in alerta


def test_rejeicao_continua_no_alerta_mesmo_havendo_descarte_conhecido(dados, relatorio):
    relatorio["descartes"] = [_descarte()]
    h = be.montar(relatorio, dados)
    assert "Exige atenção" in h and "Ressalvas conhecidas" in h


def test_relatorio_antigo_sem_a_chave_descartes_continua_funcionando(dados):
    assert be.montar({"mudancas": [], "rejeicoes": [], "falhas": []}, dados)


def test_titulo_diz_de_qual_pregao_e_o_fechamento(dados, relatorio):
    """A carga de sabado, 12/12/2026, traz o fechamento de sexta: e isso que o
    e-mail tem de dizer, nao a data em que a rotina rodou."""
    h = be.montar(dict(relatorio, pregao="2026-12-11"), dados)
    assert "no fechamento de <b>sexta-feira, 11/12/2026</b> em Nova York" in h


def test_relatorio_sem_pregao_mantem_o_titulo_generico(dados, relatorio):
    h = be.montar(relatorio, dados)
    assert "após o fechamento de Nova York" in h and "sexta-feira" not in h


def test_datas_do_rodape_sao_legiveis(relatorio, dados):
    """O rodape dizia "Gerado automaticamente em 2026-12-25T02:44:22+00:00"."""
    h = be.montar(relatorio, dados)
    assert "21/08/2026, 19h30 (Brasília)" in h
    assert "T22:30:00" not in h
    assert be.data_br("2026-12-25") == "25/12/2026"
    # vespera em Brasilia, ja dia seguinte em UTC
    assert be.data_br("2026-12-30T02:57:26+00:00") == "29/12/2026, 23h57 (Brasília)"
    assert be.data_br("—") == "—"


def test_data_da_carga_e_do_mercado_e_nao_dos_fundamentos(relatorio, dados):
    """O e-mail de 29/12/2026 dizia que os fundamentos "nao mudam nesta rotina"
    e, na mesma frase, "base atualizada em 29/12/2026": era a data dos precos."""
    dados["referencia"]["atualizado_em"] = "2026-12-29"
    h = be.montar(relatorio, dados)
    assert "Dados de mercado atualizados em 29/12/2026." in h
    assert "base atualizada" not in h


def test_campo_ausente_na_fonte_abre_o_alerta():
    aviso = be.bloco_alertas({"ausencias": [
        {"ticker": "BP", "campo": "pe", "motivo": "campo ausente na resposta da fonte", "mantido": 13.0}]})
    assert "Exige atenção: 1" in aviso and "BP · pe" in aviso and "pregão anterior" in aviso
