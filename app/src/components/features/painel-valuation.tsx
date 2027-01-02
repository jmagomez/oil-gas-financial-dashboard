import { useMemo } from 'react';
import { useDados } from '@/hooks/use-dados';
import { Card, CardNote, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { ChartContainer } from '@/components/charts/chart-container';
import { GraficoDispersao } from '@/components/charts/grafico-dispersao';
import { decimal, multiplo, percentual, milhoes, AUSENTE } from '@/lib/formatters';
import { dataDosPrecos } from '@/lib/referencia';

export function PainelValuation() {
  const { data, isPending, error } = useDados();

  /** EV/EBITDA x ROE, bolha = market cap. Precisa dos tres campos. */
  const multiploRetorno = useMemo(
    () =>
      (data?.empresas ?? [])
        .map((e) => ({
          rotulo: e.ticker,
          x: e.anual.derivados.ev_ebitda_x,
          y: e.anual.roe_pct,
          z: e.mercado.market_cap,
        }))
        .filter(
          (p): p is { rotulo: string; x: number; y: number; z: number } =>
            p.x !== null && p.y !== null && p.z !== null,
        ),
    [data],
  );

  /**
   * Dividend yield x FCF yield. Acima da diagonal, o caixa cobre o dividendo.
   *
   * Os DOIS eixos em 12 meses ate o trimestre mais recente, sobre o mesmo
   * market cap. Antes o X era o yield de mercado (com a razao de ADR da Shell
   * embutida, 2x menor) e o Y era o FCF do ano fiscal: periodos diferentes no
   * mesmo grafico de cobertura. O yield de mercado so entra se faltar o de caixa.
   */
  const yields = useMemo(
    () =>
      (data?.empresas ?? [])
        .map((e) => ({
          rotulo: e.ticker,
          x: e.q_recente.derivados.dividend_yield_caixa_pct ?? e.mercado.dividend_yield_pct,
          y: e.q_recente.derivados.fcf_yield_pct,
        }))
        .filter((p): p is { rotulo: string; x: number; y: number } => p.x !== null && p.y !== null),
    [data],
  );

  if (isPending) return <Skeleton className="h-96 w-full" />;
  if (error || !data) {
    return (
      <Card>
        <CardTitle>Valuation e retorno ao acionista</CardTitle>
        <CardNote className="mt-1">
          {error instanceof Error ? error.message : 'dados indisponíveis'}
        </CardNote>
      </Card>
    );
  }

  const naoCobrem = yields.filter((p) => p.y < p.x).map((p) => p.rotulo);

  return (
    <div className="grid gap-4">
      <Card>
        <CardTitle>Valuation e retorno ao acionista</CardTitle>
        <CardNote className="mt-1">
          Preço, market cap e dividend yield são <i>snapshot</i> de {dataDosPrecos(data.referencia)}{' '}
          e valem igualmente para as duas colunas de período — não são do fechamento do ano fiscal.
          O EV/EBITDA não é snapshot: é derivado, e combina o market cap dessa data com a dívida
          líquida e o EBITDA do período exibido.
        </CardNote>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <ChartContainer
          titulo="Múltiplo contra retorno"
          unidade="EV/EBITDA (×) no eixo X, ROE (%) no eixo Y · área da bolha = market cap"
          descricao={`Dispersão de EV sobre EBITDA contra ROE: ${multiploRetorno
            .map((p) => `${p.rotulo} ${decimal(p.x)}x e ${percentual(p.y)}`)
            .join('; ')}`}
          tabela={{
            colunas: [
              { chave: 'empresa', rotulo: 'Empresa' },
              { chave: 'ev', rotulo: 'EV/EBITDA' },
              { chave: 'roe', rotulo: 'ROE' },
              { chave: 'cap', rotulo: 'Market cap (US$ mi)' },
            ],
            linhas: multiploRetorno.map((p) => ({
              empresa: p.rotulo,
              ev: multiplo(p.x),
              roe: percentual(p.y),
              cap: milhoes(p.z),
            })),
          }}
          nota={
            <>
              Canto superior esquerdo é o lugar desejável: retorno alto pagando múltiplo baixo. Mas
              múltiplo baixo não é desconto gratuito — costuma ser o preço de um risco que o mercado
              está cobrando.
            </>
          }
        >
          <GraficoDispersao
            dados={multiploRetorno}
            rotuloX="EV/EBITDA (×)"
            rotuloY="ROE (%)"
            formataX={(v) => decimal(v)}
            formataY={(v) => percentual(v)}
            rotuloZ="Market cap"
            formataZ={(v) => `US$ ${milhoes(v)} mi`}
          />
        </ChartContainer>

        <ChartContainer
          titulo="Dividend yield contra FCF yield"
          unidade="% · 12 meses · acima da diagonal, o caixa livre cobre o dividendo pago"
          descricao={`Dispersão de dividend yield contra FCF yield: ${yields
            .map((p) => `${p.rotulo} paga ${percentual(p.x)} e gera ${percentual(p.y)}`)
            .join('; ')}`}
          tabela={{
            colunas: [
              { chave: 'empresa', rotulo: 'Empresa' },
              { chave: 'dy', rotulo: 'Dividend yield' },
              { chave: 'fcfy', rotulo: 'FCF yield' },
              { chave: 'cob', rotulo: 'Cobertura' },
            ],
            linhas: yields.map((p) => ({
              empresa: p.rotulo,
              dy: percentual(p.x),
              fcfy: percentual(p.y),
              cob: p.x === 0 ? AUSENTE : multiplo(p.y / p.x),
            })),
          }}
          nota={
            <>
              {naoCobrem.length > 0 && (
                <>
                  <b>{naoCobrem.join(', ')} abaixo da diagonal:</b> o caixa livre do período não
                  cobre o dividendo pago. Num setor cíclico isso é comum no vale e não significa
                  corte iminente — mas sustentado por vários períodos, significa.{' '}
                </>
              )}
              <b>O yield da Petrobras muda muito com o critério.</b> Aqui ele é o dividendo pago nos
              12 meses até o último balanço, como nas demais. Pela data ex, contam também proventos
              pagos depois dele ou ainda a pagar: só em dezembro de 2026 a ação ficou ex de R$ 2,40,
              fora desta conta. Antes de comparar com outra fonte, confira o critério dela.
            </>
          }
        >
          <GraficoDispersao
            dados={yields}
            rotuloX="Dividend yield (%)"
            rotuloY="FCF yield (%)"
            formataX={(v) => percentual(v)}
            formataY={(v) => percentual(v)}
            diagonal
          />
        </ChartContainer>
      </div>
    </div>
  );
}
