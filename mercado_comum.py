"""Regras de dado de mercado usadas por dois repositorios, com UMA fonte.

O original mora em jmagomez/oil-gas-financial-dashboard; o
benchmarking-petrobras-pares-poc tem uma copia identica, conferida pelo teste
`test_mercado_comum.py` de la. Mude aqui e copie o arquivo inteiro.

So entra o que e igual nos dois: faixas, validacao, arredondamento e a soma das
classes da Petrobras. O dividend yield fica de fora de proposito -- aqui ele e
cruzado com o caixa pago; la, descartado nas tres com ADS.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Faixas de plausibilidade. Valor fora da faixa e tratado como dado corrompido
# da fonte (simbolo errado, campo ausente virando zero, etc).
FAIXAS: dict[str, tuple[float, float]] = {
    "preco_acao": (1.0, 10_000.0),
    "market_cap": (1_000.0, 5_000_000.0),   # US$ milhoes
    "pe": (0.5, 200.0),
    "dividend_yield_pct": (0.0, 25.0),
    "ev_ebitda": (0.5, 60.0),
}

# Variacao maxima aceita em relacao ao valor anterior, por atualizacao.
# Protege contra desdobramento de acoes, troca de simbolo e erro de unidade:
# nesses casos o numero "novo" e valido isoladamente, mas pula de patamar.
#
# ATENCAO ao efeito colateral: como o valor anterior nunca avanca quando a
# rejeicao acontece, um movimento REAL acima do limite (split, crash, mudanca
# de politica de dividendos) congela o campo para sempre -- toda execucao
# seguinte compara com a mesma base velha e rejeita de novo. Por isso existe
# o --forcar, e por isso o relatorio traz as rejeicoes explicitamente.
#
# O efeito colateral aconteceu de verdade com o dividend yield (BP e PBR
# rejeitados todo dia desde 24/11/2026, presos nos valores de julho), e o
# limite tem um ponto cego simetrico: ele so enxerga SALTO, nunca NIVEL. A
# Shell entrou com yield pela metade (1,58% contra ~3,05% real) porque a queda
# de 3,43% para ~1,6% ficou abaixo dos 60% e foi aceita -- erro de nivel,
# estavel, que nenhum limite de variacao pega. Para o yield, a defesa passou a
# ser o cruzamento com o caixa pago (`arbitra_yield`); o limite de variacao so
# vale onde nao ha com o que cruzar.
VARIACAO_MAX: dict[str, float] = {
    "preco_acao": 0.40,
    "market_cap": 0.40,
    "pe": 0.70,
    "dividend_yield_pct": 0.60,
    "ev_ebitda": 0.70,
}

# Campos que sao decimais com 2 casas; market_cap fica inteiro (US$ milhoes).
DECIMAIS = {"pe": 2, "ev_ebitda": 2, "dividend_yield_pct": 2, "preco_acao": 2}


def primeiro_numero(info: dict[str, Any], *chaves: str) -> float | None:
    """Primeiro valor numerico presente entre varias chaves alternativas."""
    for chave in chaves:
        valor = info.get(chave)
        if isinstance(valor, (int, float)) and not isinstance(valor, bool):
            return float(valor)
    return None


# ---------------------------------------------------------------------------
# Companhia com duas classes de acao negociadas (funcao pura)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SegundaClasse:
    """Classe que o `marketCap` do Yahoo avalia pelo preco da outra."""

    simbolo: str
    ads_principal: float  # ADS equivalentes da classe do nosso ticker
    ads_segunda: float


# Petrobras: o Yahoo multiplica TODAS as acoes pelo preco do ADR ordinario (PBR),
# e a preferencial (PBR-A) vale menos. Em 24/12/2026: 105.559 / 16,38 = 6.444 mi
# de ADS, que e o total ON + PN. Quantidades do art. 4 do Estatuto Social
# (7.442.231.382 ON e 5.446.501.379 PN); cada ADS vale duas acoes.
SEGUNDA_CLASSE: dict[str, SegundaClasse] = {
    "PBR": SegundaClasse("PBR-A", 7_442_231_382 / 2, 5_446_501_379 / 2),
}

# Folga entre o total de ADS implicito no `marketCap` e o do Estatuto. Fora dela
# a fonte mudou de criterio (ou o capital mudou): corrigir seria corrigir em dobro.
FOLGA_TOTAL_ADS = 0.02
# Uma classe valer menos da metade ou mais de uma vez e meia a outra e dado errado.
RAZAO_ENTRE_CLASSES = (0.5, 1.5)


def soma_classes(
    cotacoes: dict[str, dict[str, float | None]],
) -> dict[str, dict[str, float | None]]:
    """Troca o market cap das companhias de SEGUNDA_CLASSE pela soma das classes.

    Devolve so os tickers do painel (a segunda classe sai do dicionario). Sem o
    preco da segunda classe, o market cap vira None e `aplica_cotacoes` mantem o
    anterior: gravar o valor da fonte faria o numero saltar ~5% e voltar no dia
    seguinte, por mudanca de definicao e nao de preco.
    """
    saida = {t: dict(c) for t, c in cotacoes.items()}
    for ticker, classe in SEGUNDA_CLASSE.items():
        segunda = saida.pop(classe.simbolo, None) or {}
        principal = saida.get(ticker)
        if not principal:
            continue
        preco, cap = principal.get("preco_acao"), principal.get("market_cap")
        if not preco or not cap:
            continue
        total = classe.ads_principal + classe.ads_segunda
        if abs(cap * 1e6 / preco / total - 1) > FOLGA_TOTAL_ADS:
            print(f"::warning::{ticker}: o market cap da fonte nao e mais preco x total de acoes; "
                  "usado como veio. Conferir SEGUNDA_CLASSE.")
            continue
        preco_2 = segunda.get("preco_acao")
        minimo, maximo = RAZAO_ENTRE_CLASSES
        if not preco_2 or not minimo <= preco_2 / preco <= maximo:
            print(f"::warning::{ticker}: sem preco utilizavel de {classe.simbolo} ({preco_2!r}); "
                  "market cap anterior mantido.")
            principal["market_cap"] = None
            continue
        principal["market_cap"] = (classe.ads_principal * preco + classe.ads_segunda * preco_2) / 1e6
    return saida


# ---------------------------------------------------------------------------
# Validacao e arredondamento (funcoes puras)
# ---------------------------------------------------------------------------
def arredonda(campo: str, valor: float) -> float | int:
    if campo == "market_cap":
        return int(round(valor))
    return round(valor, DECIMAIS.get(campo, 2))


def valida(
    campo: str, novo: Any, anterior: Any, forcar: bool = False, cruzado: bool = False
) -> tuple[bool, str]:
    """Decide se `novo` pode substituir `anterior`. Devolve (aceito, motivo).

    Com `forcar`, a faixa de plausibilidade continua valendo mas o limite de
    variacao e ignorado -- e a saida para destravar um campo congelado depois
    de um movimento real grande (split, crash, corte de dividendo).

    `cruzado` tem o mesmo efeito sobre o limite de variacao, por outro motivo:
    o valor ja foi conferido contra uma estimativa independente (ver
    `arbitra_yield`), que e um teste mais forte que "nao mudou muito desde
    ontem". Pior: o valor ANTERIOR e justamente o que pode estar errado --
    comparar um yield correto com um errado preso no arquivo rejeitaria o
    correto. A faixa de plausibilidade continua valendo nos dois casos.
    """
    if novo is None:
        return False, "campo ausente na resposta da fonte"
    if not isinstance(novo, (int, float)) or isinstance(novo, bool):
        return False, f"tipo inesperado ({type(novo).__name__})"
    if novo != novo or novo in (float("inf"), float("-inf")):  # NaN / infinito
        return False, "valor nao finito"

    minimo, maximo = FAIXAS[campo]
    if not (minimo <= novo <= maximo):
        return False, f"fora da faixa plausivel [{minimo:g}, {maximo:g}]"

    if not (forcar or cruzado) and isinstance(anterior, (int, float)) and anterior:
        variacao = abs(novo - anterior) / abs(anterior)
        limite = VARIACAO_MAX[campo]
        if variacao > limite:
            return False, (
                f"variacao de {variacao * 100:.1f}% acima do limite de "
                f"{limite * 100:.0f}% (possivel split, troca de simbolo ou erro de unidade). "
                "Se o movimento for real, rode com --forcar"
            )
    return True, ""


def formata_numero(campo: str, valor: float | int | None) -> str:
    """Reproduz o estilo do arquivo: market cap inteiro, o resto com 2 casas fixas.

    O JSON curado escreve "ev_ebitda": 6.00 e "preco_acao": 42.00 -- com o zero
    a direita. repr() devolveria 6.0 e 42.0 e sujaria o diff de linhas que nao
    mudaram de valor.
    """
    if valor is None:
        return "null"  # yield descartado: ver ORIGEM_DESCARTADO
    if campo == "market_cap":
        return str(int(round(float(valor))))
    return f"{float(valor):.{DECIMAIS.get(campo, 2)}f}"
