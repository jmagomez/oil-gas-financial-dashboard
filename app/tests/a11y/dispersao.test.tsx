import { cloneElement, type ReactElement } from 'react';
import { render, screen } from '@testing-library/react';
import axe from 'axe-core';
import { expect, it, vi } from 'vitest';
import { ChartContainer } from '@/components/charts/chart-container';
import { GraficoDispersao } from '@/components/charts/grafico-dispersao';

/**
 * No jsdom o ResponsiveContainer mede 0x0 e o grafico nao desenha nada: a suite
 * de acessibilidade passava enquanto o site tinha 14 pontos role="img" sem nome.
 * Com tamanho fixo os pontos existem, e o defeito aparece.
 */
vi.mock('recharts', async (original) => ({
  ...(await original<typeof import('recharts')>()),
  ResponsiveContainer: ({ children }: { children: ReactElement }) =>
    cloneElement(children, { width: 600, height: 300 }),
}));

it('os pontos da dispersao nao viram imagens sem nome', async () => {
  const { container } = render(
    <ChartContainer titulo="T" unidade="u" descricao="Descrição do gráfico">
      <GraficoDispersao
        dados={[
          { rotulo: 'AAA', x: 1, y: 2 },
          { rotulo: 'BBB', x: 3, y: 4 },
        ]}
        rotuloX="x"
        rotuloY="y"
        formataX={String}
        formataY={String}
      />
    </ChartContainer>,
  );
  expect(container.querySelectorAll('.recharts-scatter-symbol')).toHaveLength(2);
  expect(screen.getAllByRole('img')).toHaveLength(1);
  const r = await axe.run(container, { rules: { 'color-contrast': { enabled: false } } });
  expect(r.violations.map((v) => v.id)).toEqual([]);
});
