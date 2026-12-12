"""Calendario da NYSE: regras conferidas contra a tabela oficial.

Fonte da tabela: https://www.nyse.com/trade/hours-calendars, consultada em
12/12/2026 (feriados de 2026, 2027 e 2028 e as notas de fechamento antecipado).
Se a NYSE publicar um ano novo, acrescente-o aqui ANTES de confiar na regra.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

import calendario_nyse as cal

OFICIAL = {
    2026: {date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3),
           date(2026, 5, 25), date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7),
           date(2026, 11, 26), date(2026, 12, 25)},
    2027: {date(2027, 1, 1), date(2027, 1, 18), date(2027, 2, 15), date(2027, 3, 26),
           date(2027, 5, 31), date(2027, 6, 18), date(2027, 7, 5), date(2027, 9, 6),
           date(2027, 11, 25), date(2027, 12, 24)},
    # 01/01/2028 cai num sabado: nao ha Ano-Novo observado (nota 2 da tabela).
    2028: {date(2028, 1, 17), date(2028, 2, 21), date(2028, 4, 14), date(2028, 5, 29),
           date(2028, 6, 19), date(2028, 7, 4), date(2028, 9, 4), date(2028, 11, 23),
           date(2028, 12, 25)},
}
ANTECIPADOS_OFICIAIS = {date(2026, 11, 27), date(2026, 12, 24), date(2027, 11, 26),
                        date(2028, 7, 3), date(2028, 11, 24)}


def _utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


@pytest.mark.parametrize("ano", sorted(OFICIAL))
def test_feriados_batem_com_a_tabela_oficial(ano):
    assert set(cal.feriados(ano)) == OFICIAL[ano]


def test_fechamentos_antecipados_batem_com_a_tabela_oficial():
    dias = (date(2026, 1, 1) + timedelta(days=i) for i in range(3 * 366))
    achados = {d for d in dias if d.year <= 2028 and cal.fecha_mais_cedo(d)}
    assert achados == ANTECIPADOS_OFICIAIS


def test_ano_novo_no_sabado_nao_tira_o_pregao_de_31_12():
    assert cal.eh_pregao(date(2027, 12, 31))


@pytest.mark.parametrize("ano, pascoa", [(2024, date(2024, 3, 31)), (2025, date(2025, 4, 20)),
                                         (2026, date(2026, 4, 5)), (2027, date(2027, 3, 28)),
                                         (2028, date(2028, 4, 16))])
def test_pascoa(ano, pascoa):
    assert cal._pascoa(ano) == pascoa


@pytest.mark.parametrize("ano", range(2022, 2041))
def test_regras_produzem_dez_ou_nove_feriados_em_dia_util(ano):
    dias = [d for d in cal.feriados(ano) if d not in cal.FECHAMENTOS_EXTRAORDINARIOS]
    assert len(dias) in (9, 10) and all(d.weekday() < 5 for d in dias)


def test_fechamento_extraordinario_nao_e_pregao():
    assert not cal.eh_pregao(date(2025, 1, 9))


@pytest.mark.parametrize("utc, aberto", [
    (_utc(2026, 11, 26, 15, 0), False),   # Thanksgiving, 10h ET
    (_utc(2026, 12, 24, 18, 14), True),   # 24/12: fecha 13h; 13h14 ainda assentando
    (_utc(2026, 12, 24, 18, 15), False),  # 13h15 ET
    (_utc(2026, 12, 23, 18, 15), True),   # vespera comum: aberto
    (_utc(2026, 7, 3, 15, 0), False),     # Independence Day observado
    (_utc(2025, 1, 9, 16, 0), False),     # luto nacional
])
def test_pregao_aberto_respeita_feriado_e_fechamento_antecipado(utc, aberto):
    assert cal.pregao_aberto(utc) is aberto


@pytest.mark.parametrize("utc, pregao", [
    (_utc(2026, 12, 12, 11, 43), date(2026, 12, 11)),   # sabado: carga real de 12/12
    (_utc(2026, 12, 14, 8, 0), date(2026, 12, 11)),     # segunda antes da abertura
    (_utc(2026, 12, 15, 21, 14), date(2026, 12, 14)),   # terca, 16h14 ET: ainda nao assentou
    (_utc(2026, 12, 15, 21, 15), date(2026, 12, 15)),   # 16h15 ET
    (_utc(2026, 11, 26, 23, 0), date(2026, 11, 25)),    # noite de Thanksgiving
    (_utc(2026, 11, 27, 18, 15), date(2026, 11, 27)),   # dia seguinte, depois das 13h15
    (_utc(2026, 4, 3, 23, 0), date(2026, 4, 2)),        # Sexta-feira Santa
    (_utc(2027, 1, 4, 10, 0), date(2026, 12, 31)),      # virada de ano
])
def test_ultimo_pregao_encerrado(utc, pregao):
    assert cal.ultimo_pregao_encerrado(utc) == pregao


def test_hora_sem_fuso_e_recusada():
    with pytest.raises(ValueError):
        cal.pregao_aberto(datetime(2026, 12, 15, 12, 0))
    with pytest.raises(ValueError):
        cal.ultimo_pregao_encerrado(datetime(2026, 12, 15, 12, 0))
