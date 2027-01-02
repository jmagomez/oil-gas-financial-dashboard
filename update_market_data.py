#!/usr/bin/env python3
"""Atualiza os dados de MERCADO do indicadores_oleo_gas.json.

Campos atualizados (bloco "mercado" de cada empresa):
    preco_acao, market_cap, dividend_yield_pct

P/E e EV/EBITDA nao vem da fonte: build_dashboard.py os calcula com o balanco.

Os dados FUNDAMENTAIS (receita, EBITDA, capex, divida liquida, producao...)
NAO sao tocados: continuam curados a mao a cada balanco. Esta rotina cuida
apenas do que muda todo dia por causa do preco da acao. A unica leitura que
ela faz deles -- nunca escrita -- sao os dividendos pagos, para cruzar o
dividend yield da fonte (ver o principio 4).

Principios de projeto
---------------------
1. Fail-safe. Se um campo nao passa na validacao, o valor ANTERIOR e mantido
   e a rejeicao e reportada. Nunca se escreve um numero suspeito por cima de
   um numero bom.
2. Diff minimo. O JSON e curado a mao, com objetos compactos de uma linha.
   Reserializar com json.dump() inflaria o arquivo de 11 KB para 13 KB e
   trocaria todas as linhas. Por isso a escrita e uma substituicao cirurgica
   de texto: um commit diario mexe em ~9 linhas, e o historico continua legivel.
3. Rede isolada. Toda a rede vive em `cotacoes_yahoo`. O resto do modulo e
   funcao pura, testavel sem internet (ver tests/test_update_market.py).
4. Nenhuma fonte de mercado se valida sozinha. O dividend yield do Yahoo e
   CRUZADO com uma estimativa independente que ja vive no JSON: dividendos
   pagos em 12 meses (DFC) / market cap. Quando os dois divergem alem da
   regua, o da fonte e DESCARTADO e o campo fica vazio (null) -- o caixa nao
   e copiado para la, porque o campo deixaria de ter uma definicao so. O
   descarte e reportado em `descartes`, nao em `rejeicoes`. Ver `arbitra_yield`.

Uso:
    python3 update_market_data.py                 # atualiza o JSON
    python3 update_market_data.py --dry-run       # so mostra o que mudaria
    python3 update_market_data.py --forcar        # ignora o limite de variacao
    python3 update_market_data.py --relatorio r.json
    python3 update_market_data.py --mesmo-pregao  # carrega mesmo sem pregao novo
    python3 update_market_data.py --intradiario   # aceita o pregao aberto (preco do momento)

Antes de consultar, `calendario_nyse` decide se ha o que carregar: pregao
aberto ou fechamento ja gravado -> nada consultado, nada gravado, relatorio com
`adiado`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import build_dashboard as bd
import cotacoes_yahoo
import escrita_cirurgica as ec
import ptax
from calendario_nyse import BRASILIA, NOVA_YORK, pregao_aberto, ultimo_pregao_encerrado
from mercado_comum import SEGUNDA_CLASSE, arredonda, soma_classes, valida
from mercado_comum import formata_numero as _formata_numero

RAIZ = Path(__file__).resolve().parent
JSON_DADOS = RAIZ / "indicadores_oleo_gas.json"

# Ordem das chaves dentro do bloco "mercado", preservada na reescrita.
ORDEM_MERCADO = ["market_cap", "dividend_yield_pct", "preco_acao"]


# ---------------------------------------------------------------------------
# Relatorio
# ---------------------------------------------------------------------------
@dataclass
class Relatorio:
    """Acumula o que mudou, o que foi rejeitado e o que falhou."""

    mudancas: list[dict[str, Any]] = field(default_factory=list)
    rejeicoes: list[dict[str, Any]] = field(default_factory=list)
    falhas: list[dict[str, Any]] = field(default_factory=list)
    descartes: list[dict[str, Any]] = field(default_factory=list)
    # Campo que veio vazio da fonte e tinha valor: o anterior fica, mas o e-mail avisa.
    ausencias: list[dict[str, Any]] = field(default_factory=list)
    tickers_ok: list[str] = field(default_factory=list)
    # {ticker: variacao % do ultimo pregao, como a fonte informa}. Nao vai para
    # o JSON: e retrato do dia, so o e-mail usa. Ver `variacao_ultimo_pregao`.
    variacao_dia: dict[str, float] = field(default_factory=dict)
    # Data (ISO) do pregao a que os precos se referem -- `ultimo_pregao_encerrado`
    # na hora da consulta. Nao e a data em que a rotina rodou.
    pregao: str | None = None

    def mudou(self, ticker: str, campo: str, antes: float | None, depois: float | None) -> None:
        var = ((depois - antes) / abs(antes) * 100) if (antes and depois is not None) else None
        self.mudancas.append(
            {"ticker": ticker, "campo": campo, "antes": antes, "depois": depois, "var_pct": var}
        )

    def rejeitou(self, ticker: str, campo: str, valor: Any, motivo: str, mantido: Any) -> None:
        self.rejeicoes.append(
            {"ticker": ticker, "campo": campo, "valor": valor, "motivo": motivo, "mantido": mantido}
        )

    def falhou(self, ticker: str, motivo: str) -> None:
        self.falhas.append({"ticker": ticker, "motivo": motivo})

    def descartou(
        self, ticker: str, campo: str, decisao: DecisaoYield, caixa: float | None, novo: bool
    ) -> None:
        """Valor da fonte que nao passou no cruzamento; o campo fica vazio.

        `novo` separa os dois casos que o e-mail trata diferente, sem tabela de
        razao de ADS por ticker -- o criterio e o proprio dado:

        * novo=True: ontem o campo tinha numero e hoje a fonte deixou de ser
          critica (ou nao ha como cruzar e nao ha anterior). A fonte MUDOU, ou a
          janela de caixa quebrou: vai para "Exige atencao".
        * novo=False: o campo ja estava vazio por descarte anterior. E a
          caracteristica estavel (data ex longe do caixa na Petrobras, pagamento
          que falta no historico da TotalEnergies): vai para as ressalvas, numa linha so e sem os numeros
          do dia -- numero que muda todo dia num bloco de "caracteristicas
          estaveis" e contradicao, e o leitor aprende a nao ler.
        """
        self.descartes.append(
            {
                "ticker": ticker,
                "campo": campo,
                "valor_fonte": decisao.valor_fonte,
                "valor_caixa": None if caixa is None else round(caixa, 2),
                "razao": None if decisao.razao is None else round(decisao.razao, 2),
                "novo": novo,
                "motivo": decisao.motivo,
            }
        )

    def resumo(self) -> str:
        linhas: list[str] = []
        if self.mudancas:
            linhas.append(f"{len(self.mudancas)} valor(es) atualizado(s):")
            for m in sorted(self.mudancas, key=lambda x: (x["ticker"], x["campo"])):
                var = f" ({m['var_pct']:+.2f}%)" if m["var_pct"] is not None else ""
                linhas.append(f"  {m['ticker']:<5} {m['campo']:<20} {m['antes']} -> {m['depois']}{var}")
        else:
            linhas.append("Nenhum valor mudou.")
        if self.rejeicoes:
            linhas.append(f"{len(self.rejeicoes)} valor(es) rejeitado(s) (mantido o anterior):")
            for r in self.rejeicoes:
                linhas.append(f"  {r['ticker']:<5} {r['campo']:<20} {r['valor']!r}: {r['motivo']}")
        if self.descartes:
            linhas.append(f"{len(self.descartes)} valor(es) da fonte descartado(s) (campo vazio):")
            for d_ in self.descartes:
                linhas.append(
                    f"  {d_['ticker']:<5} {d_['campo']:<20} fonte {d_['valor_fonte']!r}, caixa "
                    f"{d_['valor_caixa']!r} ({'NOVO' if d_['novo'] else 'ja conhecido'}): {d_['motivo']}"
                )
        if self.ausencias:
            linhas.append(f"{len(self.ausencias)} campo(s) que a fonte nao trouxe (mantido o anterior):")
            for a_ in self.ausencias:
                linhas.append(f"  {a_['ticker']:<5} {a_['campo']:<20} mantido {a_['mantido']!r}")
        if self.falhas:
            linhas.append(f"{len(self.falhas)} ticker(s) sem dado:")
            for f_ in self.falhas:
                linhas.append(f"  {f_['ticker']:<5} {f_['motivo']}")
        return "\n".join(linhas)

    def para_json(self) -> dict[str, Any]:
        return {
            "gerado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "tickers_ok": self.tickers_ok,
            "mudancas": self.mudancas,
            "rejeicoes": self.rejeicoes,
            "falhas": self.falhas,
            "descartes": self.descartes,
            "ausencias": self.ausencias,
            "variacao_dia": self.variacao_dia,
            "pregao": self.pregao,
        }


# ---------------------------------------------------------------------------
# Consulta
# ---------------------------------------------------------------------------
# Tentativas extras para os tickers que nao responderam na primeira consulta (ver
# docstring de `busca_cotacoes`). Cada posicao e a espera, em segundos, antes
# da proxima tentativa -- duas tentativas extras, nao mais: o workflow nao tem
# timeout proprio, mas esperar minutos a mais por um bloqueio que pode nao ser
# transitorio tambem tem custo.
ESPERA_ENTRE_TENTATIVAS_S: tuple[float, ...] = (20.0, 60.0)


def busca_cotacoes(tickers: list[str]) -> dict[str, dict[str, Any]]:
    """Consulta cada papel no Yahoo (ver `cotacoes_yahoo`). Devolve {ticker: campos}.

    Ticker ausente do dicionario = falha total naquele simbolo. Nao levanta por ticker: uma
    indisponibilidade pontual nao pode derrubar a rotina inteira.

    Repete so quem faltou. Antes a repeticao exigia que TODOS falhassem: com um ticker fora, a
    carga gravava `pregao_mercado` de hoje, a proxima execucao via "ja esta no arquivo" e o
    preco velho dele ficava ate o pregao seguinte.
    """
    saida: dict[str, dict[str, Any]] = {}
    for tentativa, espera in enumerate((0.0, *ESPERA_ENTRE_TENTATIVAS_S)):
        pendentes = [t for t in tickers if t not in saida]
        if not pendentes:
            break
        if tentativa:
            print(f"  ! sem resposta: {', '.join(pendentes)}; nova tentativa em {espera:.0f}s "
                  f"({tentativa}/{len(ESPERA_ENTRE_TENTATIVAS_S)})")
            time.sleep(espera)
        for ticker in pendentes:
            if cotacao := cotacoes_yahoo.busca(ticker, ptax.AGENTE, tentativa):
                saida[ticker] = cotacao
    return saida


# Regua do cruzamento: razao maxima entre o yield de caixa e o de proventos por data
# ex para os dois contarem como o mesmo fenomeno. Vem de dados reais (31/12/2026):
#   - quem esta certo diverge no maximo 4% (XOM, CVX, SHEL, BP, EQNR);
#   - erro de ADS ou de moeda e sempre >= 2x;
#   - a Petrobras declara num trimestre e paga em outro: 0,68x, sem que haja erro.
# 1,35x e a mesma regua de `build_dashboard.validate` (que acusa a divergencia
# na tela); a igualdade entre as duas e travada em tests/test_update_market.py.
RAZAO_MAX_CRUZAMENTO = 1.35

ORIGEM_FONTE = "fonte"
# Valor da fonte que nao passou no cruzamento: o campo fica VAZIO (null).
#
# Ate 12/12/2026 a rotina gravava ali o proprio yield de caixa ("ORIGEM_CAIXA").
# Tres problemas com isso: (1) a coluna "Dividend yield (mercado)" passava a
# misturar duas definicoes -- declarado para XOM/CVX/EQNR/TTE, caixa pago para
# BP/SHEL/PBR -- sob o mesmo rotulo; (2) um numero DERIVADO ficava gravado no
# JSON curado, copia exata de `derivados.dividend_yield_caixa_pct`, que o build
# ja calcula; (3) o detector de ADR do `build_dashboard.validate` ficou cego,
# porque passou a comparar o caixa com ele mesmo. Vazio diz a verdade: a fonte
# de mercado nao tem um yield critico para essas empresas. Quem precisa de um
# yield (cartao, e-mail, grafico, radar) ja le o de caixa primeiro.
ORIGEM_DESCARTADO = "descartado"


@dataclass(frozen=True)
class DecisaoYield:
    """O que fazer com o dividend yield calculado dos proventos do Yahoo."""

    valor: float | None
    origem: str  # ORIGEM_FONTE | ORIGEM_DESCARTADO
    cruzado: bool  # houve estimativa independente para comparar?
    razao: float | None = None  # caixa / fonte, quando ambos existem
    valor_fonte: float | None = None
    motivo: str = ""


def yield_de_caixa_pct(empresa: dict[str, Any], market_cap: float | None) -> float | None:
    """Dividendos pagos em 12 meses / market cap, em %. None se nao ha base.

    Reusa `build_dashboard.calcular_ttm` -- a MESMA janela e a mesma regra de
    ausencia (janela incompleta => None) que alimentam o yield de caixa do
    dashboard e do e-mail. Duas definicoes do mesmo numero e como se acumula
    divergencia.

    Zero ou negativo devolve None, nao 0: para uma major de petroleo, zero
    dividendo em 12 meses e muito mais provavelmente linha ausente na fonte do
    que suspensao real -- e uma referencia zerada so serviria para substituir um
    numero bom por outro ruim.
    """
    if not market_cap or market_cap <= 0:
        return None
    if not empresa.get("q_recente"):
        return None
    ttm = bd.calcular_ttm(empresa)
    if ttm is None:
        return None
    pago = ttm.get("dividendos_pagos")
    if pago is None or pago <= 0:
        return None
    return pago / market_cap * 100.0


def arbitra_yield(bruto: float | None, caixa: float | None, motivo: str = "") -> DecisaoYield:
    """Decide se o yield dos proventos (data ex) vale, contra o de caixa. Funcao pura.

    - Sem caixa: nao ha com o que cruzar. Devolve o da fonte, `cruzado=False`
      -- e quem chama mantem as defesas antigas (faixa + limite de variacao).
    - Fonte ausente com `motivo` (falta pagamento no historico): campo vazio.
    - Fonte ausente sem motivo: nada a gravar; o valor anterior fica.
    - Dentro da regua: o da fonte vale. Ele mede o provento por data ex (o que
      o investidor ve), o de caixa mede o PAGO ate o ultimo balanco.
    - Fora da regua: o da fonte e DESCARTADO e o campo fica vazio; a razao fica
      registrada. Razao perto de 2 ou de 6 e a razao do ADS; perto de 0,7, na
      Petrobras, provento declarado e ainda nao pago. O yield de caixa NAO e gravado no lugar --
      ver ORIGEM_DESCARTADO.
    """
    if bruto is None and motivo:
        return DecisaoYield(None, ORIGEM_DESCARTADO, cruzado=caixa is not None, motivo=motivo)
    if caixa is None:
        return DecisaoYield(bruto, ORIGEM_FONTE, cruzado=False)
    if bruto is None:
        return DecisaoYield(None, ORIGEM_FONTE, cruzado=True, motivo="fonte sem dividend yield")
    if bruto > 0:
        razao = caixa / bruto
        if 1 / RAZAO_MAX_CRUZAMENTO <= razao <= RAZAO_MAX_CRUZAMENTO:
            return DecisaoYield(bruto, ORIGEM_FONTE, cruzado=True, razao=razao)
        return DecisaoYield(
            None, ORIGEM_DESCARTADO, cruzado=True, razao=razao, valor_fonte=bruto,
            motivo=(
                f"yield da fonte {bruto:.2f}% diverge do de caixa em 12 meses {caixa:.2f}% "
                f"(razao {razao:.2f}x, limite {RAZAO_MAX_CRUZAMENTO}x) -- provento declarado e "
                "nao pago, ou razao de ADS"
            ),
        )
    # Fonte diz zero e o caixa diz que houve pagamento: o zero nao e critico.
    return DecisaoYield(
        None, ORIGEM_DESCARTADO, cruzado=True, valor_fonte=bruto,
        motivo=f"fonte informa yield {bruto:.2f}% mas houve dividendo pago nos ultimos 12 meses",
    )


# Acima disto, a "variacao do dia" de uma major integrada e mais provavelmente
# erro de dado (fechamento anterior de outra classe, split nao ajustado) do que
# mercado. So afeta a coluna do e-mail: o valor vira "—", nada e gravado.
VAR_DIA_MAX_PCT = 25.0


def variacao_ultimo_pregao(preco: float | None, anterior: float | None) -> float | None:
    """Variacao % do ultimo pregao: fechamento / fechamento anterior, da MESMA resposta.

    Nao e a diferenca entre duas execucoes da rotina (o que o e-mail usava ate 12/12/2026):
    uma reexecucao no mesmo dia dava "—" para as sete, e um dia de falha somava dois pregoes.
    """
    if not preco or not anterior or anterior <= 0 or preco <= 0:
        return None
    var = (preco / anterior - 1) * 100
    return round(var, 2) if abs(var) <= VAR_DIA_MAX_PCT else None


def aplica_cotacoes(
    dados: dict[str, Any],
    cotacoes: dict[str, dict[str, float | None]],
    forcar: bool = False,
) -> tuple[dict[str, dict[str, float | int]], Relatorio]:
    """Calcula o novo bloco "mercado" de cada empresa. Nao escreve nada em disco.

    Devolve ({ticker: bloco_mercado_final}, relatorio).
    """
    rel = Relatorio()
    finais: dict[str, dict[str, float | int]] = {}

    for empresa in dados["empresas"]:
        ticker = empresa["ticker"]
        atual = dict(empresa["mercado"])
        finais[ticker] = atual

        recebido = cotacoes.get(ticker)
        if not recebido:
            rel.falhou(ticker, "sem resposta da fonte; bloco mantido integralmente")
            continue

        variacao = variacao_ultimo_pregao(
            recebido.get("preco_acao"), recebido.get("fechamento_anterior")
        )
        if variacao is not None:
            rel.variacao_dia[ticker] = variacao

        houve_campo_valido = False
        ausentes: list[tuple[str, str, Any]] = []
        for campo in ORDEM_MERCADO:
            bruto = recebido.get(campo)
            anterior = atual.get(campo)
            decisao = None
            if campo == "dividend_yield_pct":
                # market_cap vem antes do yield em ORDEM_MERCADO: o cruzamento
                # usa o valor de hoje, ja validado.
                caixa = yield_de_caixa_pct(empresa, atual.get("market_cap"))
                decisao = arbitra_yield(bruto, caixa, recebido.get("motivo_sem_yield", ""))
                if decisao.origem == ORIGEM_DESCARTADO:
                    rel.descartou(ticker, campo, decisao, caixa, novo=anterior is not None)
                    if anterior is not None:
                        rel.mudou(ticker, campo, anterior, None)
                        atual[campo] = None
                    houve_campo_valido = True
                    continue
                if not decisao.cruzado and anterior is None and bruto is not None:
                    # Sem caixa para cruzar E sem anterior: o limite de variacao
                    # nao tem com o que comparar. E exatamente o estado de BP,
                    # Shell e Petrobras (campo vazio por descarte) se a janela de
                    # caixa quebrar -- gravar aqui seria aceitar 0,77% na BP sem
                    # nenhuma conferencia. Fica vazio, e o e-mail pede acao.
                    rel.descartou(
                        ticker, campo,
                        DecisaoYield(
                            None, ORIGEM_DESCARTADO, cruzado=False, valor_fonte=bruto,
                            motivo=("sem dividendos pagos em 12 meses para cruzar e sem valor "
                                    "anterior: nao ha como conferir o da fonte"),
                        ),
                        None, novo=True,
                    )
                    houve_campo_valido = True
                    continue
                bruto = decisao.valor
            ok, motivo = valida(
                campo, bruto, anterior, forcar=forcar, cruzado=bool(decisao and decisao.cruzado)
            )
            if not ok:
                if bruto is not None:
                    rel.rejeitou(ticker, campo, bruto, motivo, anterior)
                elif anterior is not None:
                    ausentes.append((campo, motivo, anterior))
                continue
            houve_campo_valido = True
            novo = arredonda(campo, float(bruto))
            if novo != anterior:
                rel.mudou(ticker, campo, anterior, novo)
                atual[campo] = novo

        if houve_campo_valido:
            rel.tickers_ok.append(ticker)
            # Manter o anterior calado deixaria um numero velho ao lado do preco de hoje.
            for campo, motivo, anterior in ausentes:
                rel.ausencias.append(
                    {"ticker": ticker, "campo": campo, "motivo": motivo, "mantido": anterior}
                )
        else:
            rel.falhou(ticker, "nenhum campo passou na validacao; bloco mantido")

    return finais, rel


# ---------------------------------------------------------------------------
# Escrita cirurgica no JSON (preserva a formatacao curada a mao)
# ---------------------------------------------------------------------------
def serializa_mercado(bloco: dict[str, float | int]) -> str:
    return ec.serializa_bloco_canonico(bloco, ORDEM_MERCADO, formata=_formata_numero)


_RE_MERCADO = re.compile(r'("mercado":\s*)\{[^{}]*\}')


def reescreve_json(bruto: str, finais: dict[str, dict[str, float | int]]) -> str:
    """Substitui apenas as linhas "mercado" de cada empresa, na ordem do arquivo."""
    posicoes = ec.posicoes_dos_tickers(bruto)

    saida = bruto
    # De tras para frente: assim os offsets ja calculados nao se deslocam.
    for ticker, fim_ticker in reversed(posicoes):
        if ticker not in finais:
            continue
        alvo = _RE_MERCADO.search(saida, fim_ticker)
        if alvo is None:
            raise ValueError(f'bloco "mercado" nao encontrado para {ticker}')
        saida = saida[: alvo.start()] + alvo.group(1) + serializa_mercado(finais[ticker]) + saida[alvo.end():]
    return saida


def atualiza_datas(bruto: str, hoje: date, pregao: date | None = None) -> str:
    """Sincroniza as datas da `referencia`.

    `atualizado_em` e a data em que o arquivo mudou (hoje). O snapshot de
    mercado e `pregao_mercado` sao a data do PREGAO a que os precos se referem:
    a carga de sabado de manha traz o fechamento de sexta, e ate 12/12/2026 a
    nota dizia "snapshot de mercado em 12/12" para o fechamento de 11/12.
    Sem `pregao` (chamada antiga), cai para hoje, como antes.
    """
    pregao = pregao or hoje
    bruto = ec.atualiza_campo_data(bruto, hoje)
    bruto = ec.atualiza_pregao_mercado(bruto, pregao)
    br = pregao.strftime("%d/%m/%Y")
    return re.sub(r"(snapshot' de mercado em )\d{2}/\d{2}/\d{4}", rf"\g<1>{br}", bruto)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _agora() -> datetime:
    """Relogio de `main`, isolado para os testes fixarem a hora."""
    return datetime.now(timezone.utc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="mostra o que mudaria, sem escrever")
    parser.add_argument("--forcar", action="store_true",
                        help="ignora o limite de variacao (destrava campo congelado apos movimento real)")
    parser.add_argument("--relatorio", type=Path, help="grava o relatorio em JSON no caminho indicado")
    parser.add_argument("--json", type=Path, default=JSON_DADOS, help="caminho do arquivo de dados")
    parser.add_argument("--intradiario", action="store_true",
                        help="roda mesmo com o pregao de Nova York aberto (grava preco intradiario)")
    parser.add_argument("--mesmo-pregao", action="store_true",
                        help="consulta mesmo que o fechamento do ultimo pregao ja esteja no arquivo")
    args = parser.parse_args(argv)

    agora = _agora()
    bruto = args.json.read_text(encoding="utf-8")
    dados = json.loads(bruto)

    def _nao_carrega(motivo: str, pregao: date | None = None) -> int:
        """Carga que nao acontece: nada consultado, nada gravado, sem e-mail.

        `adiado` e a marca que o workflow le para pular o e-mail; o resto do
        relatorio mantem as chaves que o resumo do commit le.
        """
        prefixo = "::notice::" if os.environ.get("GITHUB_ACTIONS") else ""
        print(f"{prefixo}Carga nao realizada -- {motivo}")
        if args.relatorio:
            corpo = dict(Relatorio(pregao=pregao and pregao.isoformat()).para_json(), adiado=motivo)
            args.relatorio.write_text(json.dumps(corpo, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
        return 0

    if pregao_aberto(agora) and not args.intradiario:
        hora_ny = agora.astimezone(NOVA_YORK).strftime("%H:%M")
        return _nao_carrega(
            f"pregao de Nova York aberto ({hora_ny} ET): o preco seria intradiario, nao o "
            "fechamento. A proxima carga pega o fechamento."
        )

    pregao = ultimo_pregao_encerrado(agora)
    ja_no_arquivo = dados.get("referencia", {}).get("pregao_mercado")
    if ja_no_arquivo == pregao.isoformat() and not args.mesmo_pregao and not args.intradiario:
        # Feriado, fim de semana ou cron que disparou duas vezes depois do mesmo
        # sino: o Yahoo devolveria o fechamento que ja esta gravado.
        return _nao_carrega(
            f"sem pregao novo: o fechamento de {pregao.strftime('%d/%m/%Y')} ja esta no arquivo.",
            pregao,
        )

    tickers = [e["ticker"] for e in dados["empresas"]]

    print(f"Consultando {len(tickers)} tickers: {', '.join(tickers)}")
    extras = [c.simbolo for t, c in SEGUNDA_CLASSE.items() if t in tickers]
    cotacoes = soma_classes(busca_cotacoes(tickers + extras))

    if args.dry_run:  # ENSAIO TEMPORARIO
        print("ENSAIO", json.dumps(cotacoes, default=str))
        tipos = "quarterlyTotalRevenue,quarterlyOperatingRevenue,quarterlyNetIncome,quarterlyEBITDA,quarterlyTotalAssets,quarterlyOperatingCashFlow,annualTotalRevenue,trailingTotalRevenue"
        for t in ("PBR", "EQNR", "XOM", "BP"):
            url = cotacoes_yahoo.SERIE.format(host=cotacoes_yahoo.SERVIDORES[0], simbolo=t, tipo=tipos, de=1483142400, ate=int(agora.timestamp()))
            try:
                for b in cotacoes_yahoo._le_json(url, ptax.AGENTE)["timeseries"]["result"]:
                    k = b["meta"]["type"][0]
                    print("ENSAIO serie", t, k, json.dumps([i for i in b.get(k) or [] if i][-1:]))
            except Exception as exc:
                print("ENSAIO serie", t, repr(exc))
    finais, rel = aplica_cotacoes(dados, cotacoes, forcar=args.forcar)
    # Com --intradiario o preco e do pregao em curso, nao de um fechamento.
    rel.pregao = None if pregao_aberto(agora) else pregao.isoformat()
    print(rel.resumo())

    if args.relatorio:
        args.relatorio.write_text(
            json.dumps(rel.para_json(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    # Falha so quando NENHUM ticker respondeu: nesse caso a fonte caiu ou mudou
    # de formato, e e melhor o workflow ficar vermelho do que passar batido.
    if not rel.tickers_ok:
        print("\nERRO: nenhum ticker retornou dado valido. Arquivo nao foi alterado.", file=sys.stderr)
        return 1

    if not rel.mudancas:
        print("\nNada a escrever.")
        return 0

    novo = atualiza_datas(
        reescreve_json(bruto, finais),
        # Data de Brasilia, e nao a do runner (UTC): a carga de 29/12/2026, as
        # 23h57, saiu como "atualizados em 30/12/2026".
        agora.astimezone(BRASILIA).date(),
        None if pregao_aberto(agora) else pregao,
    )

    # Rede de seguranca: o texto reescrito tem de continuar sendo JSON valido e
    # so pode diferir do original nos campos de mercado e nas datas.
    conferido = json.loads(novo)
    # zip() truncaria em silencio se a reescrita comesse uma empresa.
    if len(dados["empresas"]) != len(conferido["empresas"]):
        raise AssertionError(
            f"reescrita mudou o numero de empresas: {len(dados['empresas'])} -> {len(conferido['empresas'])}"
        )
    # "producao_kboed" nao existe no nivel da empresa (vive dentro de anual /
    # q_recente), entao a checagem antiga comparava None com None e nao valia nada.
    # strict=True e seguro: o AssertionError acima ja garante o mesmo tamanho.
    for antes, depois in zip(dados["empresas"], conferido["empresas"], strict=True):
        if antes.get("ticker") != depois.get("ticker"):
            raise AssertionError(
                f"reescrita trocou a ordem dos tickers: {antes.get('ticker')} -> {depois.get('ticker')}"
            )
        for chave in ("anual", "q_recente", "historico", "fontes", "nome", "pais", "ticker"):
            if antes.get(chave) != depois.get(chave):
                raise AssertionError(f"reescrita alterou campo nao-mercado em {antes['ticker']}: {chave}")
        # A conferencia que faltava, e a unica que pega bloco TROCADO de empresa.
        # As de cima garantem que nada fora de "mercado" mudou; nenhuma garantia
        # que o "mercado" gravado em cada empresa e o calculado para ELA. Numa
        # troca entre companhias todos os campos nao-mercado batem, o arquivo
        # continua JSON valido, e o erro so aparece quando um analista estranha
        # o multiplo de alguem.
        if depois.get("mercado") != finais.get(depois.get("ticker")):
            raise AssertionError(
                f"bloco de mercado gravado em {depois.get('ticker')} nao e o calculado para "
                f"essa empresa: {depois.get('mercado')} != {finais.get(depois.get('ticker'))}"
            )

    if args.dry_run:
        print("\n--dry-run: arquivo NAO foi escrito.")
        return 0

    args.json.write_text(novo, encoding="utf-8")
    print(f"\n{args.json.name} atualizado.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
