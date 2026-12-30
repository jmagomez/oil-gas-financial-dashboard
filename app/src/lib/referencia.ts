import { data } from './formatters';

/** O que as duas funcoes leem de `payload.referencia`. */
interface DatasDaReferencia {
  atualizado_em: string;
  pregao_mercado?: string | undefined;
}

/**
 * Data dos PRECOS. `atualizado_em` e quando a rotina gravou: ela roda depois da
 * meia-noite e, ate 30/12/2026, a tela chamava de "dados de 30/12" o fechamento
 * de 29/12. So vale como reserva, para payload anterior a `pregao_mercado`.
 */
export function dataDosPrecos(ref: DatasDaReferencia): string {
  return data(ref.pregao_mercado ?? ref.atualizado_em);
}

/** Rotulo do cabecalho; so fala em pregao quando o payload diz qual foi. */
export function rotuloDosPrecos(ref: DatasDaReferencia): string {
  return `${ref.pregao_mercado ? 'preços do pregão de' : 'dados de'} ${dataDosPrecos(ref)}`;
}
