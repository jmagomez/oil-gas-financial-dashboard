"""O registro METRICAS do template tem que casar com o payload do build.

Esta lacuna deixou passar um defeito real: um campo derivado foi removido de
`build_dashboard.py` e a entrada correspondente ficou no template, apontando
para `p.derivados.<campo>` inexistente. A suite inteira passou -- 193 testes --
e o dashboard publicado exibiu uma coluna de travessoes para as sete empresas.

Nenhum teste olhava para os dois lados ao mesmo tempo: os de build conferem o
payload, os de a11y conferem a injecao, e o contrato entre o template e o
payload nao era de ninguem.
"""
import json
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

import build_dashboard as bd  # noqa: E402


@pytest.fixture(scope="module")
def payload():
    raw = json.loads((ROOT / "indicadores_oleo_gas.json").read_text(encoding="utf-8"))
    return bd.enriquecer(raw)


@pytest.fixture(scope="module")
def metricas():
    """Extrai de METRICAS o nome de cada indicador e o caminho que ele le."""
    texto = (ROOT / "dashboard_template.html").read_text(encoding="utf-8")
    ini = texto.index("const METRICAS = {")
    bloco = texto[ini:texto.index("\n};", ini)]
    # get:(e,p)=>p.derivados.X  |  get:(e)=>e.mercado.X  |  get:(e,p)=>p.X
    achados = {}
    for linha in bloco.splitlines():
        m = re.match(r"\s{2}(\w+):\s*\{", linha)
        if not m:
            continue
        g = re.search(r"get:\([^)]*\)=>([\w.]+)", linha)
        achados[m.group(1)] = g.group(1) if g else None
    return achados


def test_todo_indicador_do_template_resolve_no_payload(metricas, payload):
    """Guard: cada getter de METRICAS tem que achar o campo no payload real."""
    assert metricas, "nao consegui ler METRICAS do template"
    empresa = payload["empresas"][0]
    faltando = []
    for nome, caminho in metricas.items():
        assert caminho, f"{nome}: sem getter reconhecivel"
        partes = caminho.split(".")
        # 'e' = empresa; 'p' = o periodo selecionado (usamos q_recente).
        no = empresa if partes[0] == "e" else empresa["q_recente"]
        for campo in partes[1:]:
            if not isinstance(no, dict) or campo not in no:
                faltando.append(f"{nome} -> {caminho}")
                break
            no = no[campo]
    assert not faltando, "METRICAS aponta para campo inexistente: " + "; ".join(faltando)


def test_contagem_de_indicadores_do_readme_bate_com_o_template():
    """Guard: o numero de indicadores era afirmado em tres lugares.

    README, CLAUDE.md e o badge do dashboard. O badge computa de METRICAS e
    nunca erra; os dois documentos eram escritos a mao e ja ficaram em 28
    depois que um indicador saiu. Em vez de fixar 27 aqui -- um quarto lugar
    para divergir --, este teste le o numero do README e confere contra o
    template, que e a fonte real.
    """
    tpl = (ROOT / "dashboard_template.html").read_text(encoding="utf-8")
    linhas = [ln for ln in tpl.splitlines() if re.match(r"\s{2}\w+:\s*\{", ln)
              and "label:" in ln]
    total = len(linhas)
    derivados = sum(1 for ln in linhas if "derivado:true" in ln)

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    m = re.search(r"\*\*(\d+) indicadores\*\*.*?(\d+) primários e (\d+) derivados",
                  readme, re.S)
    assert m, "nao achei a contagem no README"
    r_total, r_prim, r_der = (int(x) for x in m.groups())

    assert r_total == total, f"README diz {r_total} indicadores, METRICAS tem {total}"
    assert r_der == derivados, f"README diz {r_der} derivados, METRICAS tem {derivados}"
    assert r_prim + r_der == r_total, f"README: {r_prim} + {r_der} != {r_total}"


def test_seletor_do_historico_so_oferece_derivado_que_o_build_publica(payload):
    """HIST_METRICAS filtra por METRICAS; o build publica a lista disponivel."""
    publicados = set(payload["meta_build"]["derivados_historico"])
    for e in payload["empresas"]:
        for h in e.get("historico") or []:
            assert set(h.get("derivados") or {}) <= publicados


def test_arquivo_vivo_nao_traz_multiplo_pronto():
    """Roda contra indicadores_oleo_gas.json de VERDADE, nao contra fixture.

    O campo nao foi aposentado por estar errado em todos os casos -- na carga
    de 08/11/2026, XOM e CVX batiam com o nosso calculo dentro de 6%. Foi
    aposentado porque conviver com o derivado sob o MESMO rotulo "EV / EBITDA"
    tornava impossivel dizer qual dos dois numeros a tela mostrava. A
    divergencia ia de -52% (EQNR) a +100% (PBR, cujo 1,78x do Yahoo e
    incompativel com EV de US$ 180 bi sobre EBITDA de US$ 50 bi).

    Este teste existe porque uma atualizacao de fonte poderia reintroduzir o
    campo em silencio: o `reescreve_json` preserva chaves desconhecidas de
    proposito, entao ninguem notaria.
    """
    raw = json.loads((ROOT / "indicadores_oleo_gas.json").read_text(encoding="utf-8"))
    com_campo = [e["ticker"] for e in raw["empresas"] if {"ev_ebitda", "pe"} & set(e["mercado"])]
    assert not com_campo, f"multiplo da fonte voltou em: {com_campo}"


def test_cabecalho_do_csv_so_tem_o_multiplo_derivado():
    assert "ev_ebitda" not in bd.CSV_HEADER
    assert "ev_ebitda_x" in bd.CSV_HEADER


def test_ev_ebitda_nao_e_mais_chamado_de_snapshot():
    """Sobra da migracao: o multiplo virou derivado e os rotulos continuaram dizendo "snapshot".

    Snapshot e o que vale igual para as duas colunas de periodo. O EV/EBITDA
    deixou de ser isso quando passou a sair de `ev / ebitda` de cada periodo --
    e o titulo do grafico e a nota do rodape seguiram afirmando o contrario.
    """
    template = (ROOT / "dashboard_template.html").read_text(encoding="utf-8")
    assert "EV/EBITDA (x) · snapshot" not in template
    raw = json.loads((ROOT / "indicadores_oleo_gas.json").read_text(encoding="utf-8"))
    nota = next(n for n in raw["referencia"]["notas"] if "'snapshot' de mercado em" in n)
    antes_do_ponto = nota.split(".")[0]
    assert "EV/EBITDA" not in antes_do_ponto, "EV/EBITDA listado entre os campos de snapshot"
    assert "NÃO é snapshot" in nota


def test_nota_de_snapshot_continua_reescrevivel_pela_rotina_diaria():
    """A rotina de mercado acha a nota por regex para trocar a data; o texto novo nao pode quebra-la."""
    from datetime import date

    import update_market_data as umd

    bruto = (ROOT / "indicadores_oleo_gas.json").read_text(encoding="utf-8")
    novo = umd.atualiza_datas(bruto, date(2031, 2, 3))
    assert "snapshot' de mercado em 03/02/2031" in novo
    assert novo.count("03/02/2031") == 1, "a data do snapshot deve aparecer numa nota so"
