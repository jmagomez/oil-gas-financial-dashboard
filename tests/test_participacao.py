"""Participação no grupo só existe quando todos os valores têm o mesmo sinal.

A rosca e o "% do grupo" do tooltip somavam módulos: num trimestre em que uma
empresa desse prejuízo, ele apareceria como fatia positiva do lucro das outras.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATE = (Path(__file__).resolve().parents[1] / "dashboard_template.html").read_text(encoding="utf-8")


@pytest.mark.skipif(not shutil.which("node"), reason="precisa de node")
def test_participacao_exige_o_mesmo_sinal():
    funcao = re.search(r"^const mesmoSinal = .*;$", TEMPLATE, re.MULTILINE)[0]
    js = funcao + "console.log(JSON.stringify([[3, 5], [-3, -5, null], [3, -1], [0, 4], []].map(mesmoSinal)))"
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True)
    assert json.loads(r.stdout) == [True, True, False, True, True]


def test_rosca_e_tooltip_usam_a_regra():
    explorador = TEMPLATE[TEMPLATE.index("function renderExplorador()"):]
    assert "const rosca = STATE.tipoExp === 'share' && m.tipo === 'money' && mesmoSinal(dados);" in explorador
    assert "if(rosca){" in explorador
    tooltip = TEMPLATE[TEMPLATE.index("function tipMetrica("):]
    assert "mesmoSinal(ctx.dataset.data)" in tooltip[:tooltip.index("return txt")]
