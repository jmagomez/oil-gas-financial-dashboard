"""Diagnostico do yfinance: compara a versao instalada com a candidata.

Existe para destravar o PR #70 (`>=1.7.0,<1.8` -> `>=1.9.0,<1.10`), que estava
parado sem veredito. Aqui o teto e de verdade -- a faixa atual EXCLUI a 1.9.0,
ao contrario de um piso sem teto --, entao subir o teto muda o que se instala,
e muda numero publicado se a biblioteca mudar de comportamento.

Nao corrige nada e nao muda versao nenhuma. Mede, e imprime.

Por que a pergunta aqui e diferente da do ibov-spx-pe-dashboard
---------------------------------------------------------------
La o consumo e `Ticker(...).history(...)`, e a pergunta e sobre a assinatura do
metodo e a forma do DataFrame. Aqui o consumo e `Ticker(ticker).info`, um
dicionario -- entao nao ha assinatura que quebre com TypeError. O risco mora
inteiro nas CHAVES e, pior, na ESCALA dos valores.

E nao e risco teorico: este repositorio ja carrega duas cicatrizes disso, as
duas escritas no proprio codigo.

  - `normaliza_yield` existe porque `dividendYield` "ja veio como fracao e como
    percentual em versoes diferentes do yfinance".
  - `variacao_do_pregao` calcula a variacao em vez de ler
    `regularMarketChangePercent`, pela mesma razao, dita no docstring: "a mesma
    armadilha de escala do dividend yield".

Uma troca de escala nao levanta excecao: o painel publica dividend yield cem
vezes maior ou menor, e o unico sintoma e o numero.

As duas camadas
---------------
  CAMADA 1 - CHAVES. As dez chaves que `extrai_campos` consulta continuam
    vindo no `.info` da candidata? Chave que some vira None, e o campo sai do
    painel -- falha visivel, mas silenciosa quanto a causa.

  CAMADA 2 - VALOR E ESCALA. Para cada ticker, compara valor a valor entre as
    duas versoes e, no caso dos dois campos de yield, compara tambem a ORDEM DE
    GRANDEZA. Dois numeros que diferem por fator ~100 sao a assinatura exata da
    troca fracao/percentual.

Como a comparacao e feita
-------------------------
As duas versoes nao convivem no mesmo processo: a instalada e sondada em
processo, e a candidata e instalada com `pip install --target` num diretorio
temporario e sondada num SUBPROCESSO com PYTHONPATH apontando para la. As duas
sondas sao o mesmo codigo -- este arquivo com `--sonda` --, para que a diferenca
medida venha da biblioteca, e nao de duas medicoes diferentes.

Uso:
    python3 diagnostico_yfinance.py             # candidata padrao (1.9.0)
    YFINANCE_CANDIDATA=1.9.3 python3 diagnostico_yfinance.py
    python3 diagnostico_yfinance.py --sonda     # so a sonda, em JSON

Contrato: so le, imprime, e nao grava em arquivo nenhum do repositorio. O
diretorio temporario fica fora da arvore e e apagado no fim.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# As chaves que update_market_data.py:extrai_campos consulta, na ordem em que
# as tenta. Chave que sumir vira None e derruba o campo no painel.
CHAVES = (
    "regularMarketPrice", "currentPrice",
    "regularMarketPreviousClose", "previousClose",
    "marketCap", "trailingPE",
    "dividendYield", "dividendRate",
    "trailingAnnualDividendYield", "trailingAnnualDividendRate",
)

# Os dois campos onde a troca de escala ja aconteceu de verdade. Comparados
# tambem por ordem de grandeza, e nao so por igualdade.
CAMPOS_DE_ESCALA = ("dividendYield", "trailingAnnualDividendYield")

# Dois dos sete tickers do painel, escolhidos de proposito: XOM e o caso
# simples (acao americana), PBR e ADR de companhia brasileira -- e foi em ADR
# que a divergencia de campo apareceu antes. Dois bastam: a pergunta e sobre a
# biblioteca, nao sobre as empresas.
TICKERS = ("XOM", "PBR")

CANDIDATA_PADRAO = "1.9.0"


def _cabecalho(titulo: str) -> None:
    print("=" * 72 + f"\n{titulo}\n" + "=" * 72)


def sondar() -> dict:
    """Descreve a biblioteca importavel agora. Devolve dado, nao veredito."""
    out: dict = {"versao": None, "info": {}, "erros": []}
    try:
        import yfinance
    except Exception as exc:  # noqa: BLE001
        out["erros"].append(f"import yfinance: {type(exc).__name__}: {exc}")
        return out
    out["versao"] = getattr(yfinance, "__version__", "desconhecida")

    for ticker in TICKERS:
        try:
            info = yfinance.Ticker(ticker).info or {}
        except Exception as exc:  # noqa: BLE001
            out["info"][ticker] = {"erro": f"{type(exc).__name__}: {str(exc)[:200]}"}
            continue
        registro: dict = {"total_de_chaves": len(info)}
        for chave in CHAVES:
            v = info.get(chave)
            # Arredonda so para a comparacao caber na tela; a ordem de grandeza,
            # que e o que importa nos campos de escala, e preservada.
            registro[chave] = (round(float(v), 6) if isinstance(v, (int, float))
                               else (None if v is None else str(v)[:40]))
        out["info"][ticker] = registro
    return out


def sondar_candidata(versao: str) -> dict:
    """Instala a candidata num diretorio temporario e a sonda num subprocesso."""
    alvo = tempfile.mkdtemp(prefix="yf-candidata-")
    try:
        inst = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", "--target", alvo,
             f"yfinance=={versao}"],
            capture_output=True, text=True, timeout=900)
        if inst.returncode != 0:
            cauda = (inst.stderr or inst.stdout or "").strip().splitlines()[-3:]
            return {"erros": [f"pip install yfinance=={versao} falhou: "
                              + " | ".join(cauda)]}
        env = dict(os.environ)
        env["PYTHONPATH"] = alvo + os.pathsep + env.get("PYTHONPATH", "")
        exe = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--sonda"],
            capture_output=True, text=True, env=env, timeout=600)
        if exe.returncode != 0 or not exe.stdout.strip():
            cauda = (exe.stderr or "").strip().splitlines()[-3:]
            return {"erros": [f"sonda da candidata falhou (codigo {exe.returncode}): "
                              + " | ".join(cauda)]}
        return json.loads(exe.stdout)
    except Exception as exc:  # noqa: BLE001
        return {"erros": [f"{type(exc).__name__}: {str(exc)[:200]}"]}
    finally:
        shutil.rmtree(alvo, ignore_errors=True)


def _ordem_de_grandeza_difere(a, b) -> bool:
    """Dois numeros que diferem por fator >= 10 nao sao 'quase iguais'.

    O caso que isto persegue e o fator ~100 da troca fracao/percentual, mas o
    corte em 10 pega tambem variantes (por mil, por exemplo) sem acusar a
    diferenca normal entre duas leituras separadas por minutos.
    """
    if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        return False
    if a == 0 or b == 0:
        return a != b
    razao = abs(a) / abs(b)
    return razao >= 10 or razao <= 0.1


def _comparar(inst: dict, cand: dict) -> tuple[list[str], list[str]]:
    sumidas: list[str] = []
    escala: list[str] = []
    for ticker in TICKERS:
        a = inst.get("info", {}).get(ticker, {})
        b = cand.get("info", {}).get(ticker, {})
        _cabecalho(f"{ticker}")
        if "erro" in a or "erro" in b:
            print(f"  instalada: {a.get('erro', 'ok')}")
            print(f"  candidata: {b.get('erro', 'ok')}")
            continue
        print(f"  total de chaves no .info: instalada={a.get('total_de_chaves')} "
              f"candidata={b.get('total_de_chaves')}")
        print(f"  {'chave':32} {'instalada':>16} {'candidata':>16}")
        for chave in CHAVES:
            va, vb = a.get(chave), b.get(chave)
            marca = ""
            if va is not None and vb is None:
                marca = "  <<< SUMIU"
                sumidas.append(f"{ticker}.{chave}")
            elif chave in CAMPOS_DE_ESCALA and _ordem_de_grandeza_difere(va, vb):
                marca = "  <<< ESCALA"
                escala.append(f"{ticker}.{chave}: {va!r} -> {vb!r}")
            print(f"  {chave:32} {str(va):>16} {str(vb):>16}{marca}")
    return sumidas, escala


def lacunas_da_medicao(inst: dict, cand: dict) -> list[str]:
    """O que NAO foi medido. Qualquer item aqui impede aprovar.

    Sem isto, as duas versoes falhando na rede nao geravam chave sumida nem troca
    de escala, e a conclusao saia "as duas camadas batem" sem medicao nenhuma.
    """
    faltas = []
    for nome, lado in (("instalada", inst), ("candidata", cand)):
        for ticker in TICKERS:
            r = lado.get("info", {}).get(ticker) or {"erro": "sem medicao"}
            if "erro" in r:
                faltas.append(f"{nome} {ticker}: {r['erro']}")
            elif all(r.get(c) is None for c in CHAVES):
                faltas.append(f"{nome} {ticker}: .info veio sem nenhuma das chaves")
    return faltas


def _concluir(linhas: list[str]) -> None:
    """Imprime a conclusao e a copia para o Step Summary, a 1a tela da execucao."""
    _cabecalho("CONCLUSAO")
    texto = "\n".join(linhas)
    print(texto)
    destino = os.environ.get("GITHUB_STEP_SUMMARY")
    if destino:
        with open(destino, "a", encoding="utf-8") as fh:
            fh.write(f"\n## Diagnostico do yfinance - conclusao\n\n```\n{texto}\n```\n")


def main() -> int:
    versao = os.environ.get("YFINANCE_CANDIDATA", CANDIDATA_PADRAO)
    _cabecalho(f"yfinance: instalada vs candidata {versao}")
    print("  O teto atual (`>=1.7.0,<1.8`) EXCLUI a candidata: subir o teto muda")
    print("  o que se instala. Esta medicao existe para a decisao nao ser chute.")
    print()

    instalada = sondar()
    print(f"  instalada: {instalada.get('versao')}")
    for e in instalada.get("erros", []):
        print(f"    erro: {e}")
    candidata = sondar_candidata(versao)
    print(f"  candidata: {candidata.get('versao')}")
    for e in candidata.get("erros", []):
        print(f"    erro: {e}")
    print()

    de, para = instalada.get("versao"), candidata.get("versao")
    if not para:
        _concluir(["INCONCLUSIVO: a candidata nao foi sondada.",
                   *(f"  - {e}" for e in candidata.get("erros", []))])
        return 1
    if de == para:
        _concluir([f"NADA A COMPARAR: instalada e candidata sao a mesma {para}."])
        return 0

    sumidas, escala = _comparar(instalada, candidata)
    lacunas = lacunas_da_medicao(instalada, candidata)
    titulo = f"yfinance {de} -> {para}, tickers {', '.join(TICKERS)}"
    if lacunas:
        _concluir([titulo, "INCONCLUSIVO: medicao incompleta, nao serve para aprovar o bump.",
                   *(f"  - {item}" for item in lacunas)])
        return 1
    if escala or sumidas:
        _concluir([titulo, "NAO subir o teto sem tratar:",
                   *(f"  - troca de escala em {e} (conferir normaliza_yield)" for e in escala),
                   *(f"  - chave ausente na candidata: {c}" for c in sumidas)])
        return 1
    _concluir([titulo, f"APROVADO: nenhuma das {len(CHAVES)} chaves sumiu e nenhum campo de",
               "yield mudou de ordem de grandeza."])
    return 0


if __name__ == "__main__":
    if "--sonda" in sys.argv:
        print(json.dumps(sondar()))
        raise SystemExit(0)
    raise SystemExit(main())
