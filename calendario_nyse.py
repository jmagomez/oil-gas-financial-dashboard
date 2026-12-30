"""Calendario de pregoes da NYSE: feriados, fechamentos antecipados e horario.

Para que serve aqui
-------------------
A rotina de mercado precisa responder duas perguntas sobre "agora":

1. O pregao esta aberto? Se estiver, o `regularMarketPrice` e intradiario e
   nao pode ser gravado como fechamento (`pregao_aberto`).
2. Qual foi o ultimo pregao ENCERRADO? E a data a que o preco gravado se
   refere -- nao a data em que a rotina rodou (`ultimo_pregao_encerrado`). O
   cron atrasa horas: a carga do pregao de sexta grava no sabado.

Sem calendario, feriado contava como dia de pregao: a rotina adiava a carga
num feriado de manha sem motivo, e a carga da noite do feriado reenviava o
fechamento da vespera com a data do feriado no titulo.

Regras, e nao tabela
--------------------
Regras de observancia da NYSE, em vez de uma lista de datas que venceria em
silencio no primeiro ano nao listado:

- sabado -> sexta anterior; domingo -> segunda seguinte;
- EXCECAO: Ano-Novo num sabado nao e observado -- a sexta, 31/12, tem
  pregao normal (nota 2 da tabela oficial, para 01/01/2028);
- Sexta-feira Santa: Pascoa (computus gregoriano) menos 2 dias;
- Juneteenth so a partir de 2022.

Fechamento antecipado (13h ET): 3/7, dia seguinte ao Thanksgiving e 24/12,
quando caem em dia de pregao. As regras reproduzem, data por data, a tabela
oficial de 2026-2028 (https://www.nyse.com/trade/hours-calendars, consultada
em 12/12/2026); `tests/test_calendario_nyse.py` guarda essa tabela.

Limite conhecido, dito de frente: fechamento extraordinario (luto nacional,
evento climatico) nao sai de regra. Entra em FECHAMENTOS_EXTRAORDINARIOS
quando a NYSE anuncia. Se faltar, o custo e o de antes do calendario: a
rotina trata o dia como pregao e grava o fechamento da vespera de novo.

Sem dependencia nova: `exchange_calendars`/`pandas_market_calendars` fariam o
mesmo com pandas como requisito e a mesma limitacao para o extraordinario.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from functools import cache
from zoneinfo import ZoneInfo

NOVA_YORK = ZoneInfo("America/New_York")
# Fuso de quem le o painel e o e-mail. O runner do GitHub roda em UTC.
BRASILIA = ZoneInfo("America/Sao_Paulo")
ABERTURA = time(9, 30)
FECHAMENTO = time(16, 0)
FECHAMENTO_ANTECIPADO = time(13, 0)
# Depois do sino, o leilao de fechamento e os ultimos prints ainda mudam o
# `regularMarketPrice` por alguns minutos.
MARGEM_POS_FECHAMENTO = timedelta(minutes=15)

# Fechamentos que nenhuma regra preve. Data -> motivo, com a fonte no comentario.
FECHAMENTOS_EXTRAORDINARIOS: dict[date, str] = {
    # NYSE fechada no Dia Nacional de Luto pelo ex-presidente Jimmy Carter.
    date(2025, 1, 9): "Dia Nacional de Luto (Jimmy Carter)",
}

PRIMEIRO_ANO_JUNETEENTH = 2022


def _pascoa(ano: int) -> date:
    """Domingo de Pascoa no calendario gregoriano (algoritmo anonimo/Meeus)."""
    a = ano % 19
    b, c = divmod(ano, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    mes, dia = divmod(h + l_ - 7 * m + 114, 31)
    return date(ano, mes, dia + 1)


def _n_esima(ano: int, mes: int, dia_semana: int, n: int) -> date:
    """n-esimo `dia_semana` (0 = segunda) do mes; n = -1 e o ultimo."""
    if n > 0:
        primeiro = date(ano, mes, 1)
        return primeiro + timedelta(days=(dia_semana - primeiro.weekday()) % 7 + 7 * (n - 1))
    ultimo = (date(ano, mes + 1, 1) if mes < 12 else date(ano + 1, 1, 1)) - timedelta(days=1)
    return ultimo - timedelta(days=(ultimo.weekday() - dia_semana) % 7)


def _observado(d: date) -> date:
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


@cache
def feriados(ano: int) -> dict[date, str]:
    """Dias sem pregao em `ano` (fora fins de semana), com o nome do feriado."""
    seg, qui, sex = 0, 3, 4
    out: dict[date, str] = {}

    ano_novo = date(ano, 1, 1)
    if ano_novo.weekday() != 5:  # sabado: nao observado (ver docstring do modulo)
        out[_observado(ano_novo)] = "Ano-Novo"
    out[_n_esima(ano, 1, seg, 3)] = "Martin Luther King Jr. Day"
    out[_n_esima(ano, 2, seg, 3)] = "Washington's Birthday"
    out[_pascoa(ano) - timedelta(days=2)] = "Sexta-feira Santa"
    out[_n_esima(ano, 5, seg, -1)] = "Memorial Day"
    if ano >= PRIMEIRO_ANO_JUNETEENTH:
        out[_observado(date(ano, 6, 19))] = "Juneteenth"
    out[_observado(date(ano, 7, 4))] = "Independence Day"
    out[_n_esima(ano, 9, seg, 1)] = "Labor Day"
    out[_n_esima(ano, 11, qui, 4)] = "Thanksgiving"
    out[_observado(date(ano, 12, 25))] = "Natal"
    assert all(d.weekday() <= sex for d in out), "feriado observado caiu em fim de semana"

    out.update({d: m for d, m in FECHAMENTOS_EXTRAORDINARIOS.items() if d.year == ano})
    return out


def eh_pregao(d: date) -> bool:
    return d.weekday() < 5 and d not in feriados(d.year)


def fecha_mais_cedo(d: date) -> bool:
    """3/7, dia seguinte ao Thanksgiving e 24/12, se forem dia de pregao."""
    if not eh_pregao(d):
        return False
    pos_thanksgiving = _n_esima(d.year, 11, 3, 4) + timedelta(days=1)
    return d == pos_thanksgiving or (d.month, d.day) in ((7, 3), (12, 24))


def horario(d: date) -> tuple[time, time] | None:
    """(abertura, fechamento) do pregao de `d`, em hora de Nova York; None se nao houver."""
    if not eh_pregao(d):
        return None
    return ABERTURA, (FECHAMENTO_ANTECIPADO if fecha_mais_cedo(d) else FECHAMENTO)


def _limites(d: date) -> tuple[datetime, datetime] | None:
    h = horario(d)
    if h is None:
        return None
    abre = datetime.combine(d, h[0], tzinfo=NOVA_YORK)
    assentado = datetime.combine(d, h[1], tzinfo=NOVA_YORK) + MARGEM_POS_FECHAMENTO
    return abre, assentado


def pregao_aberto(agora: datetime) -> bool:
    """True entre a abertura e o fechamento (+15 min) de um dia de pregao.

    `agora` precisa ter fuso: hora ingenua daria a resposta do fuso da maquina.
    """
    if agora.tzinfo is None:
        raise ValueError("pregao_aberto exige datetime com fuso horario")
    local = agora.astimezone(NOVA_YORK)
    limites = _limites(local.date())
    return limites is not None and limites[0] <= local < limites[1]


def ultimo_pregao_encerrado(agora: datetime) -> date:
    """Data do pregao mais recente cujo fechamento ja assentou em `agora`.

    E a data a que o preco do Yahoo se refere fora do pregao: sabado de manha
    -> sexta; segunda antes da abertura -> sexta; dia seguinte a um feriado,
    antes da abertura -> vespera do feriado.
    """
    if agora.tzinfo is None:
        raise ValueError("ultimo_pregao_encerrado exige datetime com fuso horario")
    local = agora.astimezone(NOVA_YORK)
    d = local.date()
    limites = _limites(d)
    if limites is not None and local >= limites[1]:
        return d
    d -= timedelta(days=1)
    while not eh_pregao(d):
        d -= timedelta(days=1)
    return d
