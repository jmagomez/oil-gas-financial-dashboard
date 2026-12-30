import { useMemo } from 'react';
import { useDados } from '@/hooks/use-dados';
import { Card, CardNote, CardTitle } from '@/components/ui/card';
import { RegiaoRolavel } from '@/components/ui/regiao-rolavel';
import { Skeleton } from '@/components/ui/skeleton';
import { CelulaAlavancagem } from './celula-alavancagem';
import { alavancagem, faixaHistorica, serieDoHistorico } from '@/lib/derivacoes';
import {
  milhoes,
  percentual,
  multiplo,
  trimestreCurto,
  AUSENTE,
  ordenaTrimestres,
} from '@/lib/formatters';
import { rotuloDosPrecos } from '@/lib/referencia';

export function PainelComparativo() {
  // Payload ENRIQUECIDO, nao o curado. A coluna EV/EBITDA precisa de
  // `derivados.ev_ebitda_x`, que so o build_dashboard.py calcula; derivar a
  // formula aqui em TS criaria a segunda implementacao que o derivacoes.ts
  // proibe de proposito. Os outros quatro paineis ja usam este hook.
  const { data: payload, isPending, error } = useDados();

  const linhas = useMemo(
    () =>
      (payload?.empresas ?? []).map((e) => {
        const serieEbitda = serieDoHistorico(e.historico, 'ebitda');
        return {
          empresa: e,
          alav: alavancagem(e.anual),
          faixaEbitda: faixaHistorica(serieEbitda, e.q_recente.ebitda),
        };
      }),
    [payload],
  );

  /** Ano fiscal lido do DADO: "2025", ou "de cada empresa" na virada. */
  const anoFiscal = useMemo(() => {
    const anos = [...new Set((payload?.empresas ?? []).map((e) => e.anual.ano))].sort();
    return anos.length === 1 ? String(anos[0]) : `de cada empresa (${anos.join(' e ')})`;
  }, [payload]);

  /**
   * Trimestres e tamanhos de janela lidos do DADO, nao escritos na nota.
   *
   * As duas notas abaixo afirmavam "ha companhias em Q2 2026 e outras em Q3
   * 2026" e "janelas irregulares (4 ou 5 trimestres)" como texto fixo. As duas
   * frases ficaram falsas no dia em que as sete convergiram para o 3T26 com
   * cinco trimestres de historico -- e a tela continuou afirmando. Mesmo
   * defeito, e mesma correcao, do painel de eficiencia.
   */
  const trimestres = useMemo(
    () => ordenaTrimestres(linhas.map((l) => l.empresa.q_recente.trimestre)),
    [linhas],
  );
  const janelas = useMemo(
    () =>
      [...new Set(linhas.flatMap((l) => (l.faixaEbitda ? [l.faixaEbitda.n] : [])))].sort(
        (a, b) => a - b,
      ),
    [linhas],
  );

  if (isPending) {
    return (
      <div role="status" aria-live="polite" aria-busy="true" className="grid gap-4">
        <span className="sr-only">Carregando indicadores…</span>
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (error || !payload) {
    return (
      <Card>
        <CardTitle>Indicadores</CardTitle>
        <CardNote className="mt-1">
          Não foi possível carregar: {error instanceof Error ? error.message : 'erro desconhecido'}
        </CardNote>
      </Card>
    );
  }

  return (
    <div className="grid gap-4">
      <Card>
        <CardTitle>Comparativo — ano fiscal {anoFiscal}</CardTitle>
        <CardNote className="mt-1">
          Versão {payload.referencia.versao_dados} · {rotuloDosPrecos(payload.referencia)}. Valores
          em US$ milhões.
        </CardNote>

        <RegiaoRolavel rotulo="Tabela comparativa das empresas" className="mt-3">
          <table className="w-full min-w-[52rem] text-sm">
            <caption className="sr-only">
              Receita, EBITDA, free cash flow, alavancagem e múltiplos por empresa no ano fiscal{' '}
              {anoFiscal}, com a posição do EBITDA do último trimestre dentro da faixa histórica de
              cada empresa
            </caption>
            <thead className="bg-bg text-xs text-muted">
              <tr>
                <th scope="col" className="px-3 py-2 text-left font-medium">
                  Empresa
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  Receita
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  EBITDA
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  FCF
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  Margem líq.
                </th>
                <th scope="col" className="px-3 py-2 text-left font-medium">
                  Alavancagem
                  <span className="block font-normal">dív. líq. ÷ capital empregado</span>
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  EV/EBITDA
                </th>
                <th scope="col" className="px-3 py-2 text-left font-medium">
                  EBITDA do trimestre
                  <span className="block font-normal">onde cai na faixa da própria empresa</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {linhas.map(({ empresa: e, alav, faixaEbitda }) => (
                <tr key={e.ticker} className="border-t border-border">
                  <th scope="row" className="px-3 py-2 text-left font-medium">
                    {e.ticker}
                    <span className="ml-1.5 text-xs text-muted">{e.pais}</span>
                  </th>
                  <td className="px-3 py-2 text-right tabular-nums">{milhoes(e.anual.receita)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{milhoes(e.anual.ebitda)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{milhoes(e.anual.fcf)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">
                    {percentual(e.anual.margem_liquida_pct, 2)}
                  </td>
                  <td className="px-3 py-2 text-left">
                    <CelulaAlavancagem a={alav} />
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums">
                    {multiplo(e.anual.derivados.ev_ebitda_x)}
                  </td>
                  <td className="px-3 py-2 text-left">
                    {/* O rotulo do trimestre e DE CADA EMPRESA: no payload elas
                        estao em trimestres diferentes (Q2 e Q3), entao uma
                        coluna rotulada com um trimestre unico mentiria. */}
                    <span className="text-xs text-muted">
                      {trimestreCurto(e.q_recente.trimestre)}
                    </span>{' '}
                    {faixaEbitda === null || faixaEbitda.posicaoPct === null ? (
                      <span className="text-muted">
                        {AUSENTE} <span className="text-xs">(histórico curto)</span>
                      </span>
                    ) : (
                      <span className="tabular-nums">
                        {percentual(faixaEbitda.posicaoPct, 0)} da faixa
                        <span className="ml-1 text-xs text-muted">(n={faixaEbitda.n})</span>
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </RegiaoRolavel>

        <CardNote className="mt-3">
          <b>Alavancagem.</b> Dívida líquida ÷ (dívida líquida + patrimônio). O patrimônio é
          estimado por lucro ÷ ROE, porque <code>divida_patrimonio_pct</code> do payload usa dívida{' '}
          <b>total</b> e não líquida. Onde o ROE é próximo de zero — a BP em 2025 teve lucro de US$
          55 milhões por itens não recorrentes — a estimativa fica instável e a célula aparece
          vazia, com o motivo, em vez de mostrar um número frágil que parece preciso.
        </CardNote>
        <CardNote className="mt-2">
          <b>Faixa histórica.</b> Posição do EBITDA do último trimestre entre o mínimo e o máximo
          dos trimestres disponíveis <i>da própria empresa</i> — é o que separa nível de momento do
          ciclo.{' '}
          {janelas.length > 1
            ? `As janelas são irregulares (${janelas.join(' ou ')} trimestres)`
            : `Hoje todas as janelas têm ${janelas[0] ?? 0} trimestres, mas nem sempre é assim`}
          , então o <code>n</code> vem junto; comparar a posição entre empresas sem olhar o{' '}
          <code>n</code> compara janelas diferentes. Acima de 100%, o trimestre superou o máximo da
          janela.
        </CardNote>
        <CardNote className="mt-2">
          <b>Trimestre de cada empresa.</b> As empresas divulgam em datas distintas
          {trimestres.length > 1
            ? `: neste payload há companhias em ${trimestres.join(' e em ')}`
            : `; hoje todas estão em ${trimestres[0] ?? '—'}, mas isso muda a cada temporada de balanços`}
          . Cada linha mostra o trimestre dela — a coluna não é rotulada com um trimestre único.
        </CardNote>
      </Card>
    </div>
  );
}
