import {
  CartesianGrid,
  LabelList,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
} from 'recharts';

export interface PontoDispersao {
  rotulo: string;
  x: number;
  y: number;
  /** Area da bolha. Opcional -- sem ela o grafico e dispersao simples. */
  z?: number | undefined;
}

interface Props {
  dados: readonly PontoDispersao[];
  rotuloX: string;
  rotuloY: string;
  formataX: (v: number) => string;
  formataY: (v: number) => string;
  /** Nome e formato do valor da bolha, para a dica. */
  rotuloZ?: string;
  formataZ?: (v: number) => string;
  /** Traça y = x, quando o gráfico compara duas grandezas na mesma unidade. */
  diagonal?: boolean;
}

/** Dica do ponto: a empresa e cada valor no formato do seu eixo. */
export function DicaPonto({
  ponto,
  ...p
}: Omit<Props, 'dados' | 'diagonal'> & { ponto: PontoDispersao | undefined }) {
  if (!ponto) return null;
  return (
    <div className="rounded-lg border border-border bg-surface px-3 py-2 text-xs">
      <b>{ponto.rotulo}</b>
      <div>{`${p.rotuloX}: ${p.formataX(ponto.x)}`}</div>
      <div>{`${p.rotuloY}: ${p.formataY(ponto.y)}`}</div>
      {p.rotuloZ && p.formataZ && ponto.z !== undefined && (
        <div>{`${p.rotuloZ}: ${p.formataZ(ponto.z)}`}</div>
      )}
    </div>
  );
}

/**
 * Dispersao com rotulo em cada ponto.
 *
 * O rotulo fica NO ponto, nao numa legenda: com sete empresas, legenda por cor
 * obriga o leitor a ir e voltar, e cor sozinha nao serve a quem nao distingue
 * matiz (WCAG 1.4.1). Aqui o ticker esta escrito ao lado do ponto.
 */
export function GraficoDispersao({ dados, diagonal = false, ...eixos }: Props) {
  const { rotuloX, rotuloY, formataX, formataY } = eixos;
  // Até onde os dois eixos alcançam: além disso a reta sairia da área.
  const fim = Math.min(Math.max(...dados.map((d) => d.x)), Math.max(...dados.map((d) => d.y)));
  const temZ = dados.some((d) => d.z !== undefined);

  return (
    <ResponsiveContainer width="100%" height={300}>
      <ScatterChart margin={{ top: 12, right: 24, left: 8, bottom: 32 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
        <XAxis
          type="number"
          dataKey="x"
          name={rotuloX}
          tick={{ fontSize: 10, fill: 'hsl(var(--muted))' }}
          tickFormatter={formataX}
          label={{
            value: rotuloX,
            position: 'insideBottom',
            offset: -20,
            style: { fontSize: 11, fill: 'hsl(var(--muted))' },
          }}
        />
        <YAxis
          type="number"
          dataKey="y"
          name={rotuloY}
          tick={{ fontSize: 10, fill: 'hsl(var(--muted))' }}
          tickFormatter={formataY}
          width={64}
          label={{
            value: rotuloY,
            angle: -90,
            position: 'insideLeft',
            style: { fontSize: 11, fill: 'hsl(var(--muted))' },
          }}
        />
        {temZ && <ZAxis type="number" dataKey="z" range={[60, 600]} />}
        <Tooltip
          content={({ payload }) => (
            <DicaPonto {...eixos} ponto={payload?.[0]?.payload as PontoDispersao | undefined} />
          )}
        />
        {diagonal && fim > 0 && (
          <ReferenceLine
            segment={[
              { x: 0, y: 0 },
              { x: fim, y: fim },
            ]}
            stroke="hsl(var(--muted))"
            strokeDasharray="5 4"
          />
        )}
        <Scatter data={[...dados]} fill="hsl(var(--accent))" isAnimationActive={false}>
          <LabelList
            dataKey="rotulo"
            position="top"
            style={{ fontSize: 10, fill: 'hsl(var(--fg))' }}
          />
        </Scatter>
      </ScatterChart>
    </ResponsiveContainer>
  );
}
