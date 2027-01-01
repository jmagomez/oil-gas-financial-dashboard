import {
  PolarAngleAxis,
  PolarGrid,
  PolarRadiusAxis,
  Radar,
  RadarChart,
  ResponsiveContainer,
  Tooltip,
} from 'recharts';

export interface SerieRadar {
  rotulo: string;
  cor: string;
}

/** Um objeto por eixo: { eixo: "Solidez", XOM: 42, PBR: null, ... }; null = sem dado. */
export type LinhaRadar = Record<string, string | number | null>;

/** Um traço por série, além da cor: quem não distingue matiz também lê o gráfico (WCAG 1.4.1). */
const TRACOS = ['none', '7 3', '2 3', '9 3 2 3'] as const;
const traco = (i: number) => TRACOS[i % TRACOS.length];

interface Props {
  dados: readonly LinhaRadar[];
  series: readonly SerieRadar[];
}

/**
 * Radar de perfil. Os valores vem JA normalizados 0-100 pelo pipeline -- o app
 * nao recalcula escala.
 *
 * `domain={[0, 100]}` fixo e essencial: com dominio automatico, o eixo se
 * ajustaria aos valores presentes e dois radares com selecoes diferentes de
 * empresas ficariam em escalas diferentes, parecendo comparaveis.
 */
export function GraficoRadar({ dados, series }: Props) {
  return (
    <>
      <ul className="flex flex-wrap justify-center gap-4 text-xs" aria-label="Legenda do radar">
        {series.map((s, i) => (
          <li key={s.rotulo} className="flex items-center gap-1.5">
            <svg width="28" height="8" aria-hidden="true">
              <line
                x1="0"
                y1="4"
                x2="28"
                y2="4"
                stroke={s.cor}
                strokeWidth="2"
                strokeDasharray={traco(i)}
              />
            </svg>
            {s.rotulo}
          </li>
        ))}
      </ul>
      <ResponsiveContainer width="100%" height={340}>
        <RadarChart data={[...dados]} outerRadius="72%">
          <PolarGrid stroke="hsl(var(--border))" />
          <PolarAngleAxis dataKey="eixo" tick={{ fontSize: 10, fill: 'hsl(var(--muted))' }} />
          <PolarRadiusAxis
            domain={[0, 100]}
            tickCount={5}
            tick={{ fontSize: 9, fill: 'hsl(var(--muted))' }}
          />
          {series.map((s, i) => (
            <Radar
              key={s.rotulo}
              name={s.rotulo}
              dataKey={s.rotulo}
              stroke={s.cor}
              strokeWidth={2}
              strokeDasharray={traco(i)}
              fill={s.cor}
              fillOpacity={0.12}
              isAnimationActive={false}
            />
          ))}
          <Tooltip
            contentStyle={{
              background: 'hsl(var(--surface))',
              border: '1px solid hsl(var(--border))',
              borderRadius: 8,
              fontSize: 12,
            }}
          />
        </RadarChart>
      </ResponsiveContainer>
    </>
  );
}
