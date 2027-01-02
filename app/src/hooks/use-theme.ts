import { useCallback, useEffect, useState } from 'react';

type Tema = 'claro' | 'escuro';

function temaInicial(): Tema {
  // Le a classe que o script bloqueante do index.html ja aplicou, em vez de
  // recalcular: recalcular aqui pode discordar do que esta na tela.
  return document.documentElement.classList.contains('dark') ? 'escuro' : 'claro';
}

/** A chave só existe se o usuário clicou no botão. */
function escolheu(): boolean {
  try {
    return localStorage.getItem('tema') !== null;
  } catch {
    return false;
  }
}

export function useTheme() {
  const [tema, setTema] = useState<Tema>(temaInicial);

  useEffect(() => {
    document.documentElement.classList.toggle('dark', tema === 'escuro');
  }, [tema]);

  // Segue a preferencia do sistema ENQUANTO o usuario nao escolheu: quem
  // escolheu explicitamente nao quer que o sistema mude por ele.
  useEffect(() => {
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const ouvinte = (e: MediaQueryListEvent) => {
      if (!escolheu()) setTema(e.matches ? 'escuro' : 'claro');
    };
    mq.addEventListener('change', ouvinte);
    return () => mq.removeEventListener('change', ouvinte);
  }, []);

  const alterna = useCallback(() => {
    const novo = tema === 'escuro' ? 'claro' : 'escuro';
    setTema(novo);
    try {
      localStorage.setItem('tema', novo);
    } catch {
      // Modo privado ou storage bloqueado: o tema vale para esta sessao.
    }
  }, [tema]);

  return { tema, alterna };
}
