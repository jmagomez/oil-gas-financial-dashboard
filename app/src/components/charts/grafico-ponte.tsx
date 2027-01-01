import { useMemo } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { faixa, type Ponte } from '@/lib/ponte';
import { milhoes } from '@/lib/formatters';

/**
 * Waterfall com barras de intervalo [início, fim], que o Recharts desenha
 * nativamente. Antes era uma barra invisível empilhada sob a visível: quando o
 * acumulado cruzava o zero, as duas iam para lados opostos e o passo saía errado.
 *
 * `isAnimationActive={false}`: a animacao faz o teste de integracao ler
 * barras de altura 0 no primeiro frame, e o ganho visual aqui e nulo.
 */
export function GraficoPonte({ ponte }: { ponte: Ponte }) {
  const dados = useMemo(
    () =>
      ponte.passos.map((p) => ({ nome: p.rotulo, faixa: faixa(p), tipo: p.tipo, delta: p.delta })),
    [ponte],
  );

  return (
    <ResponsiveContainer width="100%" height={300}>
      <BarChart data={dados} margin={{ top: 8, right: 8, left: 8, bottom: 56 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
        <XAxis
          dataKey="nome"
          tick={{ fontSize: 10, fill: 'hsl(var(--muted))' }}
          interval={0}
          angle={-30}
          textAnchor="end"
          height={56}
        />
        <YAxis
          tick={{ fontSize: 10, fill: 'hsl(var(--muted))' }}
          tickFormatter={(v: number) => milhoes(v)}
          width={64}
        />
        <Tooltip
          contentStyle={{
            background: 'hsl(var(--surface))',
            border: '1px solid hsl(var(--border))',
            borderRadius: 8,
            fontSize: 12,
          }}
          formatter={(_v, _n, item) => {
            const d = item.payload as { delta: number };
            return [`US$ ${milhoes(d.delta)} mi`, 'valor'];
          }}
        />
        <ReferenceLine y={0} stroke="hsl(var(--muted))" />
        <Bar dataKey="faixa" isAnimationActive={false}>
          {dados.map((d) => (
            <Cell
              key={d.nome}
              fill={`hsl(var(--${d.tipo === 'total' ? 'accent' : d.delta >= 0 ? 'up' : 'down'}))`}
            />
          ))}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}
