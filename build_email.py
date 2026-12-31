#!/usr/bin/env python3
"""Gera o corpo HTML do e-mail diario da rotina de dados de mercado.

Le o relatorio produzido por update_market_data.py (--relatorio) e o JSON
primario, e monta um retrato do fechamento. Reaproveita build_dashboard para a
camada derivada e para a validacao, de modo que e-mail, dashboard e CSV nunca
divirjam.

Principios do formato
---------------------
1. E um e-mail de ESTADO, nao de diff. A lista campo-a-campo do que mudou saiu:
   ela repetia em texto o que a tabela ja mostra, e crescia ate ~35 linhas de
   numeros que ninguem le. A variacao do dia continua, como coluna.
2. Numero sozinho nao informa. P/E 20,56 so significa algo contra o grupo, por
   isso a linha de mediana no rodape da tabela.
3. Alerta que se repete todo dia deixa de ser alerta. O que exige acao (valor
   recusado, ticker sem resposta) fica no topo, destacado; o que e caracteristica
   permanente da base vai para o rodape, com nome que nao promete incidente.

Uso:
    python3 build_email.py --relatorio caminho/relatorio-mercado.json
"""
import argparse
import datetime as dt
import html
import json
import statistics
from pathlib import Path

import build_dashboard as bd
from calendario_nyse import BRASILIA

BASE = Path(__file__).resolve().parent
OUT = BASE / "email_body.html"

# Colunas do quadro de mercado: (chave, rotulo, casas, onde_buscar)
# "mercado"  -> bloco de mercado da empresa
# "derivado" -> camada derivada do ano fiscal (calculada por build_dashboard)
CAMPOS = [
    ("preco_acao", "Preço<br><span style='font-weight:400;color:#888'>US$</span>", 2, "mercado"),
    ("market_cap", "Market cap<br><span style='font-weight:400;color:#888'>US$ mi</span>", 0, "mercado"),
    ("pe", "P/E", 2, "mercado"),
    # Yield de CAIXA (dividendos pagos em 12 meses / market cap), nao o de
    # mercado do Yahoo: aquele herda a razao de ADR e mandava a Shell com 1,64%
    # para a caixa de entrada todo dia, quando o certo e ~3,2%.
    ("dividend_yield_caixa_pct", "Div. yield<br><span style='font-weight:400;color:#888'>% · caixa 12m</span>", 2, "yield_caixa"),
    ("shareholder_yield_pct", "Shareholder yield<br><span style='font-weight:400;color:#888'>% · 12m</span>", 2, "trimestre"),
    ("fcf_yield_pct", "FCF yield<br><span style='font-weight:400;color:#888'>% · último ano fiscal</span>", 2, "derivado"),
]

# Colunas em que a mediana do grupo ajuda a julgar o valor individual.
# Preco e market cap nao entram: mediana de escala nao diz nada.
COM_MEDIANA = {"pe", "dividend_yield_caixa_pct", "shareholder_yield_pct", "fcf_yield_pct"}

BORDA = "border-bottom:1px solid #eee"


def num(v, casas=2):
    """Formata no padrao brasileiro: 1.234,56. Nunca aplicar sobre HTML."""
    if v is None:
        return "—"
    s = f"{v:,.{casas}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def valor_do_campo(empresa, chave, origem):
    if origem == "mercado":
        return empresa["mercado"].get(chave)
    if origem == "trimestre":
        return empresa["q_recente"]["derivados"].get(chave)
    if origem == "yield_caixa":
        # Sem a janela de 12 meses de dividendos pagos, cai para o de mercado:
        # numero com ressalva e melhor que buraco, e o cabecalho diz a regra.
        caixa = empresa["q_recente"]["derivados"].get(chave)
        return caixa if caixa is not None else empresa["mercado"].get("dividend_yield_pct")
    return empresa["anual"]["derivados"].get(chave)


def var_por_ticker(relatorio):
    """{ticker: variacao % do ultimo pregao}, como a fonte informa.

    NAO e derivada de `mudancas` (preco desta execucao contra o da anterior),
    como foi ate 12/12/2026: reexecucao no mesmo dia dava "—" para as sete, e
    um dia de falha somava dois pregoes sob o rotulo "Var. dia". Relatorio sem
    a chave (anterior a mudanca) da "—", nunca a diferenca entre execucoes.
    """
    return dict(relatorio.get("variacao_dia") or {})


def bloco_alertas(relatorio):
    """Rejeicoes e falhas sao o sinal de que a fonte mudou ou caiu.

    E o unico conteudo do e-mail que exige acao, entao vai no topo e destacado.
    """
    linhas = []
    for r in relatorio.get("rejeicoes", []):
        linhas.append(
            f"<b>{html.escape(r['ticker'])} · {html.escape(r['campo'])}</b>: valor "
            f"{html.escape(str(r['valor']))} recusado — {html.escape(r['motivo'])} "
            f"(mantido {html.escape(str(r['mantido']))})"
        )
    for a in relatorio.get("ausencias", []):
        linhas.append(
            f"<b>{html.escape(a['ticker'])} · {html.escape(a['campo'])}</b>: a fonte não trouxe o campo; "
            f"o número exibido ({html.escape(str(a['mantido']))}) é o de um pregão anterior"
        )
    for f in relatorio.get("falhas", []):
        linhas.append(f"<b>{html.escape(f['ticker'])}</b>: {html.escape(f['motivo'])}")
    linhas += [texto_descarte_novo(d) for d in relatorio.get("descartes", []) if d.get("novo")]
    if not linhas:
        return ""
    return (
        "<div style='background:#fdecea;border:1px solid #f5c6cb;color:#8a1c1c;"
        "padding:10px 12px;border-radius:6px;margin:0 0 16px;font-size:13px;line-height:1.6'>"
        f"<b>Exige atenção: {len(linhas)} ocorrência(s) nesta execução.</b><br>"
        "Nada suspeito é gravado por cima de um número bom: valor recusado mantém o anterior, "
        "valor descartado deixa o campo vazio.<br><br>"
        + "<br>".join(linhas)
        + "</div>"
    )


def bloco_tabela(data, variacoes):
    """Quadro principal: retrato do fechamento, com mediana do grupo no rodape."""
    # Ordena por market cap: a leitura comeca pelas maiores, nao pela ordem do arquivo.
    empresas = sorted(
        data["empresas"],
        key=lambda e: (e["mercado"].get("market_cap") or 0),
        reverse=True,
    )

    cab = "".join(
        f"<th scope='col' style='padding:7px 10px;text-align:right;{BORDA}'>{rot}</th>"
        for _, rot, _, _ in CAMPOS
    )

    linhas = []
    for i, e in enumerate(empresas):
        v = variacoes.get(e["ticker"])
        cor = "#666" if v is None else ("#0a7a2f" if v >= 0 else "#c0392b")
        vtxt = "—" if v is None else f"{v:+.2f}%".replace(".", ",")
        fundo = "background:#fafafa;" if i % 2 else ""
        celulas = "".join(
            f"<td style='padding:7px 10px;{BORDA};text-align:right;{fundo}'>"
            f"{num(valor_do_campo(e, c, origem), casas)}</td>"
            for c, _, casas, origem in CAMPOS
        )
        linhas.append(
            f"<tr><th scope='row' style='padding:7px 10px;{BORDA};text-align:left;"
            f"font-weight:400;{fundo}'>"
            f"<b>{html.escape(e['ticker'])}</b> "
            f"<span style='color:#999;font-size:12px'>{html.escape(e['nome'])}</span></th>"
            f"{celulas}"
            f"<td style='padding:7px 10px;{BORDA};text-align:right;color:{cor};{fundo}'>"
            f"{vtxt}</td></tr>"
        )

    # Mediana: da escala ao numero individual. Calculada dos dados presentes,
    # ignorando ausentes -- nunca preenche buraco com estimativa.
    medianas = []
    for c, _, casas, origem in CAMPOS:
        if c not in COM_MEDIANA:
            medianas.append(
                "<td style='padding:7px 10px;text-align:right;color:#999'>—</td>"
            )
            continue
        vals = [valor_do_campo(e, c, origem) for e in empresas]
        vals = [x for x in vals if isinstance(x, (int, float))]
        medianas.append(
            f"<td style='padding:7px 10px;text-align:right;color:#555'>"
            f"{num(statistics.median(vals), casas) if vals else '—'}</td>"
        )

    return (
        "<table style='border-collapse:collapse;width:100%;font-size:13px' role='table'>"
        "<caption style='caption-side:top;text-align:left;font-size:12px;color:#888;"
        "padding-bottom:6px'>Fechamento das 7 majors, ordenado por market cap. "
        "Mediana do grupo no rodapé, para dar escala aos múltiplos. "
        "Var. dia: último pregão contra o fechamento anterior, do papel negociado "
        "em Nova York.</caption>"
        "<thead><tr style='background:#f5f5f5'>"
        f"<th scope='col' style='padding:7px 10px;text-align:left;{BORDA}'>Empresa</th>"
        f"{cab}"
        f"<th scope='col' style='padding:7px 10px;text-align:right;{BORDA}'>"
        "Var. dia</th></tr></thead>"
        f"<tbody>{''.join(linhas)}</tbody>"
        "<tfoot><tr style='background:#f5f5f5;font-size:12px'>"
        "<th scope='row' style='padding:7px 10px;text-align:left;color:#555'>Mediana</th>"
        f"{''.join(medianas)}"
        "<td style='padding:7px 10px'></td></tr></tfoot>"
        "</table>"
    )


def _nome_campo(campo):
    return {"dividend_yield_pct": "dividend yield"}.get(campo, campo)


def texto_descarte_novo(d):
    """Um descarte NOVO (ver update_market_data.Relatorio.descartou), para o alerta.

    Novo = ontem havia numero e hoje a fonte deixou de ser critica, ou nao ha
    caixa para cruzar. Aqui os numeros do dia importam: sao a evidencia.
    """
    alvo = f"<b>{html.escape(d['ticker'])} · {_nome_campo(d['campo'])}</b>"
    fonte = "sem valor" if d.get("valor_fonte") is None else f"{num(d['valor_fonte'])}%"
    if d.get("valor_caixa") is None:
        return (
            f"{alvo}: a fonte informou {fonte}, mas não há dividendos pagos em 12 meses para "
            "conferir e o campo estava vazio. Não gravado. Complete <code>dividendos_pagos</code> "
            "da janela de 4 trimestres — não rode <code>--forcar</code>."
        )
    razao = f" (razão {num(d['razao'])}×)" if d.get("razao") is not None else ""
    return (
        f"{alvo}: a fonte passou a informar {fonte}, contra {num(d['valor_caixa'])}% do caixa "
        f"pago em 12 meses{razao}. Valor descartado e campo esvaziado; o quadro usa o yield de "
        "caixa. Razão perto de 2× ou 6× é razão de ADS; outra razão pede investigação."
    )


def texto_descartes_conhecidos(descartes, data):
    """UMA linha para o descarte estavel -- sem os numeros do dia.

    Ate 12/12/2026 eram tres linhas (BP, Shell, Petrobras), cada uma com o valor
    da fonte, o de caixa e a razao do dia, num bloco que promete
    "caracteristicas estaveis". Numero que muda todo dia ali e contradicao: o
    leitor ve tres linhas diferentes a cada manha e aprende a nao ler o bloco.
    Os numeros estao no relatorio do workflow e no dashboard.
    """
    tickers = sorted({d["ticker"] for d in descartes})
    if not tickers:
        return None
    nomes = {e["ticker"]: e.get("nome", e["ticker"]) for e in data.get("empresas", [])}
    lista = [nomes.get(t, t) for t in tickers]
    quem = lista[0] if len(lista) == 1 else ", ".join(lista[:-1]) + " e " + lista[-1]
    return (
        f"Dividend yield de mercado vazio para {quem}: o valor do Yahoo diverge do caixa pago "
        f"em 12 meses além de {num((bd.RAZAO_MAX_YIELD_MERCADO_CAIXA - 1) * 100, 0)}% (padrão compatível "
        "com o dividendo da ação local, na moeda local, dividido pelo preço do ADS em dólar). O quadro e o dashboard usam o "
        "yield de caixa (dividendos pagos em 12 meses ÷ market cap) para todas as empresas."
    )


def bloco_observacoes(problemas, descartes=(), data=None):
    """Caracteristicas permanentes da base -- nao sao incidentes do dia.

    Antes isto se chamava "Avisos de validacao" e repetia as mesmas duas linhas
    todo dia. Alerta que nunca muda deixa de ser lido, e no dia em que aparecer
    um terceiro item de verdade ele some no meio dos dois de sempre. O nome
    agora diz o que a lista e; o que exige acao esta em bloco_alertas, no topo.

    Os descartes JA CONHECIDOS do dividend yield moram aqui pelo mesmo
    criterio -- o descasamento de ADS do Yahoo e estrutural, a rotina o trata
    sozinha --, numa linha so. Os NOVOS vao para o alerta (bloco_alertas).
    """
    conhecidos = [d for d in descartes if not d.get("novo")]
    linha = texto_descartes_conhecidos(conhecidos, data or {})
    problemas = list(problemas) + ([linha] if linha else [])
    if not problemas:
        return ""
    itens = "".join(f"<li style='margin-bottom:3px'>{html.escape(p)}</li>" for p in problemas)
    return (
        "<div style='margin-top:18px;padding:10px 12px;background:#f7f7f7;"
        "border-left:3px solid #d0d0d0;border-radius:4px'>"
        "<div style='font-size:13px;color:#555;font-weight:bold;margin-bottom:6px'>"
        f"Ressalvas conhecidas da base ({len(problemas)})</div>"
        "<div style='font-size:12px;color:#888;margin-bottom:6px'>"
        "Características estáveis dos dados, não ocorrências desta execução.</div>"
        f"<ul style='margin:0;padding-left:18px;font-size:12px;color:#666;line-height:1.5'>{itens}</ul>"
        "</div>"
    )


DIAS_SEMANA = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
               "sexta-feira", "sábado", "domingo")


def rotulo_pregao(iso):
    """'sexta-feira, 11/12/2026' a partir da data ISO do pregao; None sem data.

    O titulo dizia "após o fechamento" sem dizer de QUAL dia, e a data visivel
    no e-mail era a da execucao -- que o cron atrasa para o dia seguinte.
    """
    if not iso:
        return None
    d = dt.date.fromisoformat(iso)
    return f"{DIAS_SEMANA[d.weekday()]}, {d.strftime('%d/%m/%Y')}"


def data_br(iso):
    """"2026-12-25" vira "25/12/2026"; "2026-12-25T02:44:22+00:00" vira "24/12/2026, 23h44 (Brasília)".

    Texto que nao e data volta como veio.
    """
    try:
        quando = dt.datetime.fromisoformat(str(iso))
    except ValueError:
        return str(iso)
    if "T" not in str(iso):
        return quando.strftime("%d/%m/%Y")
    if quando.tzinfo is None:
        quando = quando.replace(tzinfo=dt.timezone.utc)
    return quando.astimezone(BRASILIA).strftime("%d/%m/%Y, %Hh%M (Brasília)")


def montar(relatorio, data, pages_url=""):
    variacoes = var_por_ticker(relatorio)
    problemas = bd.validate(data)
    ref = data.get("referencia", {})
    # Derivado das empresas, nao de um campo armazenado. Primeiro o e-mail lia
    # `data_consulta` (a coleta ORIGINAL, que nao acompanha as atualizacoes);
    # depois `periodo_trimestral`, que o pipeline sobrescrevia com o trimestre
    # de quem acabara de ser promovido. Os dois afirmavam um periodo unico que,
    # na temporada de balancos, nao existe.
    periodo = bd.descreve_trimestres(bd.trimestres_recentes(data["empresas"]))
    pregao = rotulo_pregao(relatorio.get("pregao"))
    quando = (
        f"no fechamento de <b>{html.escape(pregao)}</b> em Nova York"
        if pregao
        else "após o fechamento de Nova York"
    )
    # `atualizado_em` muda a cada carga de mercado: e a data dos precos, nao a dos
    # fundamentos (o e-mail de 29/12/2026 dizia "base atualizada em 29/12/2026").
    atualizado = ref.get("atualizado_em", "—")
    gerado = relatorio.get("gerado_em", dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))
    link = (
        f"<p style='margin-top:16px'><a href='{html.escape(pages_url)}' style='color:#1a56db'>"
        "Abrir dashboard completo</a></p>"
        if pages_url
        else ""
    )
    return f"""
<div style="font-family:Arial,Helvetica,sans-serif;max-width:760px">
  <h2 style="margin-bottom:4px">Óleo &amp; Gás — fechamento de mercado</h2>
  <p style="color:#666;margin-top:0;font-size:13px;line-height:1.6">
    Preço, market cap e múltiplos das 7 majors {quando}.
    O FCF yield vem dos fundamentos, que são curados a cada balanço e não mudam
    nesta rotina — trimestre de referência: <b>{html.escape(str(periodo))}</b>.
    Dados de mercado atualizados em {html.escape(data_br(atualizado))}.
  </p>
  {bloco_alertas(relatorio)}
  {bloco_tabela(data, variacoes)}
  {bloco_observacoes(problemas, relatorio.get("descartes", []), data)}
  {link}
  <p style="color:#999;font-size:12px;margin-top:14px">
    Gerado automaticamente em {html.escape(data_br(gerado))} · mercado: Yahoo Finance ·
    fundamentos: releases das empresas. Uso informativo, não é recomendação de investimento.
  </p>
</div>
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--relatorio", type=Path, required=True)
    ap.add_argument("--pages-url", default="")
    ap.add_argument("--saida", type=Path, default=OUT)
    args = ap.parse_args(argv)

    relatorio = json.loads(args.relatorio.read_text(encoding="utf-8")) if args.relatorio.exists() else {}
    data = bd.enriquecer(json.loads(bd.JSON_PATH.read_text(encoding="utf-8")))
    args.saida.write_text(montar(relatorio, data, args.pages_url), encoding="utf-8")
    print(
        f"OK: {args.saida.name} gerado "
        f"({len(relatorio.get('rejeicoes', []))} rejeicao(oes), "
        f"{len(relatorio.get('falhas', []))} falha(s))"
    )


if __name__ == "__main__":
    main()
