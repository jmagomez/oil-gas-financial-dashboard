import { act, render, renderHook, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DicaPonto } from '@/components/charts/grafico-dispersao';
import { GraficoRadar } from '@/components/charts/grafico-radar';
import { useTheme } from '@/hooks/use-theme';
import { faixa, montaPonte } from '@/lib/ponte';
import { dadosSchema } from '@/services/schemas/dashboard-data.schema';
import dadosReais from '../fixtures/dashboard-data.json';

const copia = () =>
  structuredClone(dadosReais) as unknown as { empresas: Record<string, unknown>[] };

describe('contrato do payload', () => {
  it('aceita ttm null e eixo sem dado: é o que o pipeline grava quando falta trimestre', () => {
    const d = copia();
    const e = d.empresas[0]!;
    e['ttm'] = null;
    e['perfil'] = { ...(e['perfil'] as object), Valuation: null };
    expect(dadosSchema.safeParse(d).success).toBe(true);
  });

  it('continua recusando nota fora de 0-100', () => {
    const d = copia();
    const e = d.empresas[0]!;
    e['perfil'] = { ...(e['perfil'] as object), Valuation: 140 };
    expect(dadosSchema.safeParse(d).success).toBe(false);
  });
});

describe('ponte de caixa', () => {
  const base = dadosSchema.parse(dadosReais).empresas[0]!.anual;

  it('passo positivo sobe do acumulado anterior (BP no 3T26: FCO acima do EBITDA)', () => {
    const p = montaPonte({ ...base, ebitda: 14086, fluxo_caixa_operacional: 14829 })!;
    expect(faixa(p.passos[3]!)).toEqual([14086, 14829]);
  });

  it('capex maior que o FCO cruza o zero sem quebrar a barra', () => {
    const p = montaPonte({ ...base, fluxo_caixa_operacional: 100, capex: -150, fcf: -50 })!;
    expect(faixa(p.passos[5]!)).toEqual([-50, 100]);
    expect(faixa(p.passos[6]!)).toEqual([-50, 0]);
  });
});

describe('gráficos', () => {
  it('a dica mostra a empresa e cada valor no formato do seu eixo', () => {
    render(
      <DicaPonto
        ponto={{ rotulo: 'PBR', x: 4.12, y: 25, z: 90000 }}
        rotuloX="EV/EBITDA"
        rotuloY="ROE"
        rotuloZ="Market cap"
        formataX={(v) => `${v}x`}
        formataY={(v) => `${v}%`}
        formataZ={(v) => `US$ ${v} mi`}
      />,
    );
    for (const t of ['PBR', 'EV/EBITDA: 4.12x', 'ROE: 25%', 'Market cap: US$ 90000 mi']) {
      expect(screen.getByText(t)).toBeInTheDocument();
    }
  });

  it('a legenda do radar distingue as séries também pelo traço', () => {
    const series = ['A', 'B', 'C', 'D'].map((rotulo) => ({ rotulo, cor: 'red' }));
    render(<GraficoRadar dados={[{ eixo: 'X', A: 1, B: null, C: 3, D: 4 }]} series={series} />);
    const linhas = screen.getByLabelText('Legenda do radar').querySelectorAll('line');
    expect(new Set([...linhas].map((l) => l.getAttribute('stroke-dasharray'))).size).toBe(4);
  });
});

describe('tema', () => {
  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it('segue o sistema até o usuário escolher, e só grava a escolha', () => {
    let muda: (e: { matches: boolean }) => void = () => undefined;
    vi.spyOn(window, 'matchMedia').mockReturnValue({
      addEventListener: (_: string, f: typeof muda) => (muda = f),
      removeEventListener: () => undefined,
    } as unknown as MediaQueryList);
    const { result } = renderHook(() => useTheme());
    expect(localStorage.getItem('oleo-gas-tema')).toBeNull();
    act(() => muda({ matches: true }));
    expect(result.current.tema).toBe('escuro');
    act(() => result.current.alterna());
    expect(localStorage.getItem('oleo-gas-tema')).toBe('claro');
    act(() => muda({ matches: true }));
    expect(result.current.tema).toBe('claro');
  });
});
