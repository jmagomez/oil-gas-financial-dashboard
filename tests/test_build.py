"""Testes da camada de indicadores derivados e da geração dos artefatos."""
import csv
import json
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

import build_dashboard as bd  # noqa: E402


@pytest.fixture(scope="module")
def dados():
    raw = json.loads((ROOT / "tests" / "fixtures" / "indicadores_snapshot.json").read_text(encoding="utf-8"))
    return bd.enriquecer(raw)


def empresa_sintetica(receita, lucro, margem):
    """Uma empresa minima e completa, para os casos que o snapshot nao cobre."""
    periodo = {
        "receita": receita, "lucro_liquido": lucro, "ebitda": receita * 0.2,
        "margem_liquida_pct": margem, "fluxo_caixa_operacional": 10.0, "fcf": 5.0,
        "capex": -5.0, "divida_liquida": 10.0, "divida_patrimonio_pct": 10.0,
        "roe_pct": 1.0, "roa_pct": 1.0, "producao_kboed": 100.0,
        "trimestre": "Q1 2026", "periodo": "FY2025",
    }
    return {
        "ticker": "TST", "nome": "Teste", "pais": "X",
        "anual": dict(periodo, ano=2025), "q_recente": dict(periodo),
        "mercado": {"market_cap": 1000.0, "pe": 10.0,
                    "dividend_yield_pct": 2.0, "preco_acao": 50.0},
        "fontes": ["teste"],
    }


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def test_div_protege_denominador_zero_e_none():
    assert bd.div(10, 0) is None
    assert bd.div(None, 5) is None
    assert bd.div(10, None) is None
    assert bd.div(10, 4) == 2.5


def test_dias_do_ano_conta_o_bissexto():
    assert bd.dias_do_ano("FY2024") == 366
    assert bd.dias_do_ano("FY2025") == 365


def test_pct_converte_para_percentual():
    assert bd.pct(1, 4) == 25.0
    assert bd.pct(None, 4) is None


# --------------------------------------------------------------------------- #
# Estrutura do payload enriquecido
# --------------------------------------------------------------------------- #
def test_todas_empresas_ganham_derivados(dados):
    for e in dados["empresas"]:
        assert "derivados" in e
        assert "perfil" in e
        for periodo in ("anual", "q_recente"):
            assert "derivados" in e[periodo], f"{e['ticker']} {periodo}"


def test_json_primario_nao_e_alterado_no_disco():
    """A camada derivada vive só em memória — o arquivo de dados continua limpo.

    Confere as duas coisas: que nenhum derivado está gravado no arquivo, e que
    rodar `enriquecer` não escreve nada nele (a troca da margem exibida por
    `consolidar_margem` acontece no payload, não na fonte).
    """
    bruto = (ROOT / "indicadores_oleo_gas.json").read_text(encoding="utf-8")
    raw = json.loads(bruto)
    assert "derivados" not in raw["empresas"][0]["anual"]
    assert "meta_build" not in raw
    bd.enriquecer(json.loads(bruto))
    assert (ROOT / "indicadores_oleo_gas.json").read_text(encoding="utf-8") == bruto


# --------------------------------------------------------------------------- #
# Correção dos cálculos
# --------------------------------------------------------------------------- #
def test_margem_ebitda_bate_com_calculo_manual(dados):
    xom = next(e for e in dados["empresas"] if e["ticker"] == "XOM")
    p = xom["anual"]
    esperado = round(p["ebitda"] / p["receita"] * 100, 2)
    assert p["derivados"]["margem_ebitda_pct"] == esperado


def test_nd_ebitda_usa_ebitda_anualizado_no_trimestre(dados):
    pbr = next(e for e in dados["empresas"] if e["ticker"] == "PBR")
    q = pbr["q_recente"]
    esperado = round(q["divida_liquida"] / (q["ebitda"] * 4), 2)
    assert q["derivados"]["nd_ebitda_x"] == esperado


def test_enterprise_value_soma_divida_liquida(dados):
    for e in dados["empresas"]:
        p = e["anual"]
        assert p["derivados"]["ev"] == round(e["mercado"]["market_cap"] + p["divida_liquida"])


def test_producao_defasada_marca_quando_o_denominador_e_de_outro_trimestre(dados):
    """O descasamento que o `producao_proxy` nao via.

    `producao_proxy` responde "faltou producao?". Quando o pipeline promove um
    trimestre novo ele CARREGA a producao do anterior -- ela existe, so nao e
    daquele trimestre --, entao `producao_proxy` fica False e, ate este campo,
    nada na tela dizia que receita e EBITDA por barril estavam dividindo o
    resultado de um trimestre pela producao de outro.
    """
    for e in dados["empresas"]:
        q = e["q_recente"]
        d = q["derivados"]
        origem = ((e.get("proveniencia") or {}).get("producao_kboed") or {}).get(
            "trimestre_do_dado"
        )
        assert d["producao_periodo_do_dado"] == origem, e["ticker"]
        assert d["producao_defasada"] == (bool(origem) and origem != q["trimestre"]), e["ticker"]


def test_producao_defasada_e_marcada_quando_a_origem_diverge_do_trimestre():
    """Constroi o descasamento, em vez de esperar encontra-lo numa fixture.

    A primeira versao deste teste afirmava a regra contra `dados`, e passava com
    a derivacao SEMPRE devolvendo False: a fixture nao tinha nenhuma empresa com
    producao de outro trimestre, entao o caso nunca era exercitado. Um teste que
    so confirma a ausencia do fenomeno nao testa a deteccao dele.
    """
    e = empresa_sintetica(100.0, 10.0, 10.0)
    e["q_recente"]["trimestre"] = "Q3 2026"
    e["proveniencia"] = {"producao_kboed": {"trimestre_do_dado": "Q2 2026"}}
    d = bd.derivar_periodo(e, "q_recente")
    assert d["producao_periodo_do_dado"] == "Q2 2026"
    assert d["producao_defasada"] is True


def test_producao_em_dia_nao_e_marcada():
    e = empresa_sintetica(100.0, 10.0, 10.0)
    e["q_recente"]["trimestre"] = "Q3 2026"
    e["proveniencia"] = {"producao_kboed": {"trimestre_do_dado": "Q3 2026"}}
    d = bd.derivar_periodo(e, "q_recente")
    assert d["producao_defasada"] is False


def test_sem_proveniencia_nao_se_afirma_defasagem():
    """Ausencia de registro nao e prova de descasamento -- nem do contrario."""
    e = empresa_sintetica(100.0, 10.0, 10.0)
    e["q_recente"]["trimestre"] = "Q3 2026"
    d = bd.derivar_periodo(e, "q_recente")
    assert d["producao_periodo_do_dado"] is None
    assert d["producao_defasada"] is False


def test_producao_defasada_nao_se_confunde_com_producao_proxy(dados):
    """Sao perguntas diferentes, e o payload tem de poder responder as duas.

    Proxy = nao havia producao no periodo e usou-se a de outro.
    Defasada = havia, mas e de outro trimestre.
    """
    for e in dados["empresas"]:
        d = e["q_recente"]["derivados"]
        if d["producao_proxy"]:
            # Com proxy nao faz sentido afirmar o trimestre de origem.
            assert d["producao_periodo_do_dado"] is None, e["ticker"]
            assert d["producao_defasada"] is False, e["ticker"]


def test_bloco_anual_nunca_e_marcado_como_defasado(dados):
    """No ano a producao e anual por definicao; o conceito nao se aplica."""
    for e in dados["empresas"]:
        d = e["anual"]["derivados"]
        assert d["producao_defasada"] is False, e["ticker"]
        assert d["producao_periodo_do_dado"] is None, e["ticker"]


def test_ev_ebitda_sai_do_ev_e_do_ebitda_do_proprio_payload(dados):
    """O multiplo tem de ser reconstituivel a partir de campos publicados.

    Era isso que o numero do Yahoo nao permitia: nao havia como mostrar de onde
    ele vinha, e ele divergia do nosso `ev` sobre o nosso `ebitda`.
    """
    for e in dados["empresas"]:
        p = e["anual"]
        esperado = round(p["derivados"]["ev"] / p["ebitda"], 2)
        assert p["derivados"]["ev_ebitda_x"] == esperado, e["ticker"]


def test_ev_ebitda_e_nd_ebitda_usam_a_MESMA_base_de_12_meses(dados):
    """Dois multiplos com o mesmo denominador nao podem divergir de base.

    Se um usasse TTM e o outro trimestre x4, a tela mostraria uma alavancagem
    e um valuation calculados sobre EBITDAs diferentes -- e nada na interface
    avisaria.

    O teste afirma a base DIRETAMENTE, reconstruindo o `ebitda_anual` a partir
    de `base_12m_ebitda`. A versao obvia (dividir `ev` pelo multiplo e comparar
    com `divida_liquida` dividida pelo outro) nao serve: os multiplos vem
    arredondados em 2 casas e, num ND/EBITDA de 0,43x, meio centesimo e 1,2% --
    o resultado media o arredondamento, nao a base.
    """
    for e in dados["empresas"]:
        q = e["q_recente"]
        d = q["derivados"]
        base = d["base_12m_ebitda"]
        if base == "ttm":
            ebitda_anual = e["ttm"]["ebitda"]
        elif base == "x4":
            ebitda_anual = q["ebitda"] * 4
        else:
            raise AssertionError(f"{e['ticker']}: base inesperada {base!r}")
        assert d["ev_ebitda_x"] == round(d["ev"] / ebitda_anual, 2), e["ticker"]
        assert d["nd_ebitda_x"] == round(q["divida_liquida"] / ebitda_anual, 2), e["ticker"]


def test_caixa_liquido_gera_ev_menor_que_market_cap(dados):
    """Equinor e TotalEnergies têm dívida líquida negativa."""
    for tk in ("EQNR", "TTE"):
        e = next(x for x in dados["empresas"] if x["ticker"] == tk)
        assert e["anual"]["derivados"]["ev"] < e["mercado"]["market_cap"]


def test_receita_por_boe_em_ordem_de_grandeza_plausivel(dados):
    """Receita por barril equivalente deve ficar numa faixa realista (US$ 10–500)."""
    for e in dados["empresas"]:
        v = e["anual"]["derivados"]["receita_por_boe_usd"]
        assert v is not None, e["ticker"]
        assert 10 < v < 500, f"{e['ticker']}: {v} US$/boe fora da faixa esperada"


def test_producao_ausente_usa_proxy_do_trimestre(dados):
    """Sem producao no ano fiscal, o CSV mostrava a coluna VAZIA ao lado de um
    US$/boe calculado com o proxy do trimestre — quem lesse nao tinha como saber.
    """
    eqnr = next(e for e in dados["empresas"] if e["ticker"] == "EQNR")
    d = eqnr["anual"]["derivados"]
    assert eqnr["anual"]["producao_kboed"] is None
    assert d["producao_proxy"] is True
    assert d["producao_usada_kboed"] == eqnr["q_recente"]["producao_kboed"]
    assert d["receita_por_boe_usd"] is not None


def test_sem_producao_em_lugar_nenhum_nao_inventa_por_boe():
    e = empresa_sintetica(1000.0, 100.0, 10.0)
    e["anual"]["producao_kboed"] = None
    e["q_recente"]["producao_kboed"] = None
    d = bd.enriquecer({"empresas": [e]})["empresas"][0]["anual"]["derivados"]
    assert d["producao_proxy"] is False
    assert d["producao_usada_kboed"] is None
    assert d["receita_por_boe_usd"] is None


# --------------------------------------------------------------------------- #
# Margem exibida: lucro ATRIBUIVEL / receita, nao a margem da fonte
# --------------------------------------------------------------------------- #
def test_margem_exibida_e_a_recalculada():
    """Caso BP FY2025, conferido no 6-K da propria BP (US$ milhoes):

        receita 189.335 | profit for the period 1.295 | nao-controladores 1.240
        | atribuivel aos acionistas 55

    1.295/189.335 = 0,68% (o que a fonte trazia);  55/189.335 = 0,03%.
    """
    p = bd.enriquecer({"empresas": [empresa_sintetica(189335.0, 55.0, 0.68)]})
    p = p["empresas"][0]["anual"]
    assert p["margem_liquida_pct"] == pytest.approx(0.03, abs=0.005)
    assert p["margem_liquida_fonte_pct"] == 0.68


def test_divergencia_de_margem_e_reportada_sem_descartar_a_fonte():
    data = bd.enriquecer({"empresas": [empresa_sintetica(189335.0, 55.0, 0.68)]})
    problemas = bd.validate(data)
    msg = next(p for p in problemas if "margem líquida exibida" in p)
    # pt-BR e legivel para quem le o e-mail: virgula decimal, ponto de milhar,
    # qual margem a tela mostra e de onde vem a diferenca. Ate 12/2026 a linha
    # dizia "margem da fonte (0.68%) implica lucro de 1,287" -- milhar
    # americano num e-mail em portugues.
    assert "(0,03%)" in msg and "(0,68%)" in msg and "US$ 55 mi" in msg
    assert "não controladores" in msg
    assert "0.68" not in msg and "1,287" not in msg


def test_margem_ja_coerente_fica_intacta_e_sem_aviso():
    data = bd.enriquecer({"empresas": [empresa_sintetica(1000.0, 100.0, 10.0)]})
    assert data["empresas"][0]["anual"]["margem_liquida_pct"] == pytest.approx(10.0)
    assert not any("margem da fonte" in x for x in bd.validate(data))


def test_fcf_yield_usa_fcf_anualizado(dados):
    shel = next(e for e in dados["empresas"] if e["ticker"] == "SHEL")
    q = shel["q_recente"]
    esperado = round(q["fcf"] * 4 / shel["mercado"]["market_cap"] * 100, 2)
    assert q["derivados"]["fcf_yield_pct"] == esperado


def test_payout_sobre_fcf_nao_volta_como_indicador_proprio(dados):
    """Guard: payout_fcf_pct era 100 / cobertura_dividendo_x, exatamente.

    Os dois eram publicados lado a lado — duas colunas da tabela, duas do CSV e
    dois lugares na contagem de indicadores do badge para uma informacao so.
    Ficou a cobertura, que e a leitura padrao de credito (quantas vezes o caixa
    cobre o compromisso). Se o payout voltar, que volte por uma razao nova, nao
    por recalculo acidental da mesma razao.
    """
    for e in dados["empresas"]:
        for per in ("anual", "q_recente"):
            assert "payout_fcf_pct" not in e[per]["derivados"], e["ticker"]
    assert "payout_fcf_pct" not in bd.CSV_HEADER


def test_run_rate_zero_quando_trimestre_e_um_quarto_do_ano():
    d = bd.derivar_empresa({"anual": {"ebitda": 100}, "q_recente": {"ebitda": 25}})
    assert d["run_rate_ebitda_pct"] == 0


def test_run_rate_e_o_unico_derivado_de_empresa():
    """Guard: receita, lucro e FCF tinham run-rate calculado e nunca exibido.

    So o EBITDA chega a tela (cartao de KPI). Se outro run-rate voltar, deve
    voltar junto com o lugar onde e lido.
    """
    d = bd.derivar_empresa({"anual": {"ebitda": 100}, "q_recente": {"ebitda": 40}})
    assert set(d) == {"run_rate_ebitda_pct"}
    assert d["run_rate_ebitda_pct"] == 60.0


def test_run_rate_sem_ano_fiscal_fica_nulo_em_vez_de_estourar():
    assert bd.derivar_empresa({"anual": {"ebitda": 0}, "q_recente": {"ebitda": 9}})[
        "run_rate_ebitda_pct"] is None
    assert bd.derivar_empresa({"anual": {}, "q_recente": {}})["run_rate_ebitda_pct"] is None


def test_scores_do_radar_ficam_entre_0_e_100_com_extremos(dados):
    eixos = dados["meta_build"]["eixos_perfil"]
    for eixo in eixos:
        valores = [e["perfil"][eixo] for e in dados["empresas"] if e["perfil"][eixo] is not None]
        assert valores, eixo
        assert min(valores) == 0 and max(valores) == 100, f"{eixo} não foi normalizado"
        assert all(0 <= v <= 100 for v in valores)


def test_score_de_valuation_premia_multiplo_menor(dados):
    """Menor EV/EBITDA do grupo deve receber score 100 no eixo Valuation."""
    barata = min(dados["empresas"], key=lambda e: e["q_recente"]["derivados"]["ev_ebitda_x"])
    assert barata["perfil"]["Valuation"] == 100


# --------------------------------------------------------------------------- #
# Validação e artefatos
# --------------------------------------------------------------------------- #
def test_validacao_roda_e_retorna_lista(dados):
    problemas = bd.validate(dados)
    assert isinstance(problemas, list)
    assert all(isinstance(p, str) for p in problemas)


def test_template_tem_placeholder():
    assert "__DATA_JSON__" in (ROOT / "dashboard_template.html").read_text(encoding="utf-8")


def test_build_html_injeta_o_payload_no_template(dados, tmp_path, monkeypatch):
    """Gera o HTML num diretório temporário e confere o resultado da injeção."""
    saida = tmp_path / "dashboard.html"
    monkeypatch.setattr(bd, "HTML_OUT_PATH", saida)
    bd.build_html(dados)
    html = saida.read_text(encoding="utf-8")
    assert "__DATA_JSON__" not in html
    assert "const DATA = {" in html
    # os derivados precisam chegar ao HTML, não só ao CSV
    assert "nd_ebitda_x" in html and "eixos_perfil" in html
    for tk in ("XOM", "PBR", "EQNR"):
        assert tk in html


def test_html_publicado_nao_tem_placeholder():
    html = (ROOT / "dashboard_oleo_gas.html").read_text(encoding="utf-8")
    assert "__DATA_JSON__" not in html, "rode build_dashboard.py para regenerar o HTML"
    assert "const DATA = {" in html


def test_csv_gerado_tem_cabecalho_e_derivados():
    with (ROOT / "indicadores_oleo_gas.csv").open(encoding="utf-8") as f:
        linhas = list(csv.reader(f))
    assert linhas[0] == bd.CSV_HEADER
    # 7 empresas x 2 períodos + cabeçalho
    assert len(linhas) == 15
    idx = bd.CSV_HEADER.index("nd_ebitda_x")
    assert any(ln[idx] not in ("", None) for ln in linhas[1:])


def test_historico_e_opcional_e_normalizado(dados):
    # A versao anterior assertava `tem_historico is False`, ou seja, afirmava
    # que NENHUMA empresa tem historico -- e quebrava no instante em que a
    # funcionalidade passasse a funcionar. O contrato real e que a flag
    # ESPELHE os dados, com historico ou sem.
    for e in dados["empresas"]:
        assert isinstance(e["historico"], list)
    esperado = any(e["historico"] for e in dados["empresas"])
    assert dados["meta_build"]["tem_historico"] is esperado


# ---------------------------------------------------------------------------
# dashboard_data.json -- o payload enriquecido como arquivo
# ---------------------------------------------------------------------------
def test_build_dados_publica_os_derivados_que_o_json_fonte_nao_tem(dados, tmp_path, monkeypatch):
    """O app React precisa dos derivados; a fonte curada nao os tem.

    Reimplementar as formulas no frontend criaria duas implementacoes da mesma
    conta -- exatamente a duplicacao que este repositorio removeu. Publicar o
    mesmo dicionario que o HTML recebe mantem build_dashboard.py como unico
    ponto que deriva.
    """
    saida = tmp_path / "dashboard_data.json"
    monkeypatch.setattr(bd, "DADOS_OUT_PATH", saida)
    bd.build_dados(dados)

    lido = json.loads(saida.read_text(encoding="utf-8"))
    empresa = lido["empresas"][0]

    for bloco in ("anual", "q_recente"):
        assert "derivados" in empresa[bloco]
        assert "ebitda_por_boe_usd" in empresa[bloco]["derivados"]
    # E os eixos do radar, que o app nao recalcula.
    assert lido["meta_build"]["eixos_perfil"]
    assert set(empresa["perfil"]) == set(lido["meta_build"]["eixos_perfil"])


def test_build_dados_e_o_mesmo_payload_que_vai_para_o_html(dados, tmp_path, monkeypatch):
    """Se os dois divergirem, o dashboard antigo e o app mostram numeros
    diferentes para o mesmo indicador -- o pior defeito possivel aqui."""
    json_saida = tmp_path / "dashboard_data.json"
    html_saida = tmp_path / "dash.html"
    monkeypatch.setattr(bd, "DADOS_OUT_PATH", json_saida)
    monkeypatch.setattr(bd, "HTML_OUT_PATH", html_saida)

    bd.build_dados(dados)
    bd.build_html(dados)

    do_arquivo = json.loads(json_saida.read_text(encoding="utf-8"))
    html = html_saida.read_text(encoding="utf-8")

    # Recupera o payload de DENTRO do HTML e compara os dois objetos. O HTML
    # serializa sem indentacao, entao comparar texto nao serve -- o que tem de
    # bater e a estrutura.
    marcador = "const DATA = "
    assert marcador in html, "o template mudou: o payload nao esta mais em `const DATA = `"
    trecho = html[html.index(marcador) + len(marcador) :]
    do_html, _ = json.JSONDecoder().raw_decode(trecho)
    assert do_html == do_arquivo


def test_build_dados_termina_com_quebra_de_linha(dados, tmp_path, monkeypatch):
    """Arquivo versionado sem newline final suja o diff de quem editar depois."""
    saida = tmp_path / "dashboard_data.json"
    monkeypatch.setattr(bd, "DADOS_OUT_PATH", saida)
    bd.build_dados(dados)
    assert saida.read_text(encoding="utf-8").endswith("\n")


def test_main_gera_os_TRES_artefatos(tmp_path, monkeypatch):
    """Guarda contra artefato orfao.

    Este teste existe por causa de um erro real: o dashboard_data.json foi
    publicado antes do gerador, e o repositorio ficou com um artefato que
    NENHUMA rotina regenerava -- ele envelheceria em silencio enquanto HTML e
    CSV seguiam frescos. Se alguem tirar build_dados() do main, isto cai.
    """
    html, csv_, dados_json = (tmp_path / n for n in ("d.html", "d.csv", "d.json"))
    monkeypatch.setattr(bd, "HTML_OUT_PATH", html)
    monkeypatch.setattr(bd, "CSV_OUT_PATH", csv_)
    monkeypatch.setattr(bd, "DADOS_OUT_PATH", dados_json)
    bd.main()
    for caminho in (html, csv_, dados_json):
        assert caminho.exists(), f"{caminho.name} nao foi gerado por main()"
        assert caminho.stat().st_size > 0
