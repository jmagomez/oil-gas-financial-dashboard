import type { ReactNode } from 'react';
import { cn } from '@/lib/cn';

interface Props {
  /** Nome lido pelo leitor de tela ao entrar na regiao. */
  rotulo: string;
  id?: string;
  className?: string;
  children: ReactNode;
}

/**
 * Caixa com rolagem alcancavel pelo teclado.
 *
 * Sem `tabIndex`, quem navega sem mouse nao chega as colunas que ficam fora da
 * tela: no Safari a caixa com rolagem nao recebe foco sozinha (WCAG 2.1.1).
 * O nome existe porque um ponto de foco sem nome e anunciado como "grupo".
 */
export function RegiaoRolavel({ rotulo, id, className, children }: Props) {
  return (
    <div
      id={id}
      role="region"
      aria-label={rotulo}
      // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- a rolagem e a interacao
      tabIndex={0}
      className={cn('overflow-auto rounded-lg border border-border', className)}
    >
      {children}
    </div>
  );
}
