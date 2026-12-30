/* ================= Camada de acessibilidade e usabilidade =================
   Os graficos sao <canvas>: sem isto, leitor de tela nao enxerga nada. Cada
   grafico ganha rotulo, e uma tabela equivalente e mantida em sincronia com
   os dados reais do Chart.js. Cabecalhos de tabela viram operaveis por teclado. */
(function(){
  'use strict';

  /* -- 1. Movimento reduzido: respeita a preferencia do sistema -- */
  var mqReduzir = window.matchMedia('(prefers-reduced-motion: reduce)');
  function aplicarMovimento(){
    if(!window.Chart) return;
    Chart.defaults.animation = mqReduzir.matches
      ? false
      : {duration:550, easing:'easeOutQuart'};
  }
  aplicarMovimento();
  if(mqReduzir.addEventListener) mqReduzir.addEventListener('change', aplicarMovimento);

  /* -- 2. Regiao de status para anunciar mudancas de filtro/periodo -- */
  var status = document.createElement('div');
  status.className = 'sr-only';
  status.id = 'a11yStatus';
  status.setAttribute('role','status');
  status.setAttribute('aria-live','polite');
  status.setAttribute('aria-atomic','true');
  document.body.appendChild(status);
  var tAnuncio = null;
  window.anunciar = function(msg){
    clearTimeout(tAnuncio);
    status.textContent = '';
    tAnuncio = setTimeout(function(){ status.textContent = msg; }, 80);
  };

  /* -- 3. Descricao textual dos graficos -- */
  function rotuloDoCanvas(canvas){
    var card = canvas.closest ? canvas.closest('.card') : null;
    if(!card) return '';
    var h = card.querySelector('h3');
    var n = card.querySelector('.note');
    return [h && h.textContent.trim(), n && n.textContent.trim()]
      .filter(Boolean).join(' — ');
  }

  function numero(v){
    return typeof v === 'number' ? v.toLocaleString('pt-BR', {maximumFractionDigits:2}) : String(v);
  }

  function valorLegivel(v){
    if(v === null || v === undefined || v === '') return 'sem dado';
    // Barra flutuante [inicio, fim] da ponte de caixa: o que se le e a variacao
    // (na barra de saldo o inicio e zero, e a variacao e o proprio saldo).
    if(Array.isArray(v)) return numero(v[1] - v[0]);
    return numero(v);
  }

  function esc(t){
    return String(t).replace(/[&<>"]/g, function(c){
      return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];
    });
  }

  // Dispersao e bolhas: uma linha por empresa e uma coluna por eixo.
  function tabelaDePontos(chart){
    var escalas = (chart.options && chart.options.scales) || {};
    function eixo(k){
      var t = escalas[k] && escalas[k].title && escalas[k].title.text;
      return String(t || k).split(' — ')[0];
    }
    var h = '<table><caption>Equivalente em tabela dos dados do gráfico</caption>'
          + '<thead><tr><th scope="col">Empresa</th><th scope="col">' + esc(eixo('x'))
          + '</th><th scope="col">' + esc(eixo('y')) + '</th></tr></thead><tbody>';
    chart.data.datasets.forEach(function(s){
      if(s.hidden || s.type === 'line') return;   // a diagonal e so uma guia visual
      (s.data || []).forEach(function(p){
        h += '<tr><th scope="row">' + esc(p.nome || s.label || '') + '</th><td>'
           + esc(valorLegivel(p.x)) + '</td><td>' + esc(valorLegivel(p.y)) + '</td></tr>';
      });
    });
    return h + '</tbody></table>';
  }

  function tabelaEquivalente(chart){
    var tipo = chart.config && chart.config.type;
    if(tipo === 'scatter' || tipo === 'bubble') return tabelaDePontos(chart);
    var d = chart.data || {};
    var labels = d.labels || [];
    var sets = (d.datasets || []).filter(function(s){ return !s.hidden; });
    if(!sets.length) return '';
    var h = '<table><caption>Equivalente em tabela dos dados do gráfico</caption>'
          + '<thead><tr><th scope="col">Categoria</th>';
    sets.forEach(function(s){ h += '<th scope="col">' + esc(s.label || 'Valor') + '</th>'; });
    h += '</tr></thead><tbody>';
    labels.forEach(function(l, i){
      h += '<tr><th scope="row">' + esc(l) + '</th>';
      sets.forEach(function(s){
        h += '<td>' + esc(valorLegivel((s.data || [])[i])) + '</td>';
      });
      h += '</tr>';
    });
    return h + '</tbody></table>';
  }

  function descrever(chart){
    var c = chart.canvas;
    if(!c || !c.parentElement) return;
    c.setAttribute('role','img');
    var rot = rotuloDoCanvas(c);
    if(rot) c.setAttribute('aria-label', rot + '. Equivalente em tabela logo após o gráfico.');
    var alvo = c.parentElement.querySelector('[data-chart-table]');
    if(!alvo){
      alvo = document.createElement('div');
      alvo.className = 'sr-only';
      alvo.setAttribute('data-chart-table','');
      c.parentElement.appendChild(alvo);
    }
    var novo = tabelaEquivalente(chart);
    if(alvo.innerHTML !== novo) alvo.innerHTML = novo;
  }

  if(window.Chart && Chart.register){
    Chart.register({
      id: 'acessibilidade',
      // afterUpdate, nao afterRender: afterRender dispara a cada FRAME da
      // animacao (~33x por grafico a 550ms), e reconstruir a tabela
      // equivalente a cada frame trava a thread principal. afterUpdate
      // dispara uma vez por mudanca de dados, que e quando a tabela muda.
      afterUpdate: function(chart){
        try { descrever(chart); } catch(e){ /* nunca derrubar o grafico */ }
      }
    });
    // Os graficos da primeira carga nasceram antes deste registro (o template roda
    // antes): sem isto, ficavam sem rotulo e sem tabela ate o primeiro filtro.
    Object.keys(Chart.instances || {}).forEach(function(id){
      try { descrever(Chart.instances[id]); } catch(e){ /* idem */ }
    });
  }

  /* -- 4. Cabecalhos de tabela operaveis por teclado -- */
  function upgradeCabecalhos(){
    document.querySelectorAll('table thead th').forEach(function(th){
      if(!th.getAttribute('scope')) th.setAttribute('scope','col');
      var clicavel = typeof th.onclick === 'function';
      if(!clicavel) return;
      if(!th.hasAttribute('tabindex')) th.setAttribute('tabindex','0');
      var txt = th.textContent || '';
      th.setAttribute('aria-sort',
        th.classList.contains('sorted')
          ? (txt.indexOf('▲') >= 0 ? 'ascending' : 'descending')
          : 'none');
      if(!th.dataset.kbLigado){
        th.dataset.kbLigado = '1';
        th.addEventListener('keydown', function(ev){
          if(ev.key === 'Enter' || ev.key === ' ' || ev.key === 'Spacebar'){
            ev.preventDefault();
            th.click();
            var rotulo = (th.textContent || '').replace(/[▲▼↕]/g,'').trim();
            window.anunciar('Ordenado por ' + rotulo + '.');
          }
        });
      }
    });
  }

  /* -- 5. Tabelas de dados: legenda e contagem anunciada -- */
  function upgradeTabelas(){
    var t = document.getElementById('dataTable');
    if(t && !t.querySelector('caption')){
      var cap = document.createElement('caption');
      cap.className = 'sr-only';
      cap.textContent = 'Indicadores primários e derivados por empresa no período selecionado. '
                      + 'Use Tab para percorrer os cabeçalhos e Enter para ordenar.';
      t.insertBefore(cap, t.firstChild);
    }
    var h = document.getElementById('tblHeat');
    if(h && !h.querySelector('caption')){
      var cap2 = document.createElement('caption');
      cap2.className = 'sr-only';
      cap2.textContent = 'Mapa de calor comparativo entre empresas. A intensidade da cor '
                       + 'acompanha o valor; os números estão em cada célula.';
      h.insertBefore(cap2, h.firstChild);
    }
  }

  /* Seletor sem nome e lido so como "caixa de combinacao". E tabela que rola
     precisa receber foco, senao o teclado nao alcanca as colunas da direita. */
  var NOMES_DOS_SELETORES = {
    selMetrica: 'Indicador do gráfico',
    selPonte: 'Empresa da ponte de caixa',
    selHist: 'Indicador da série histórica'
  };
  function nomeiaControles(){
    Object.keys(NOMES_DOS_SELETORES).forEach(function(id){
      var sel = document.getElementById(id);
      if(sel) sel.setAttribute('aria-label', NOMES_DOS_SELETORES[id]);
    });
    document.querySelectorAll('.table-wrap').forEach(function(caixa){
      if(!caixa.hasAttribute('tabindex')) caixa.setAttribute('tabindex','0');
    });
  }

  /* -- 6. Link para pular direto ao conteudo -- */
  function skipLink(){
    if(document.querySelector('.skip-link')) return;
    var main = document.querySelector('main') || document.querySelector('.wrap');
    if(!main) return;
    if(!main.id) main.id = 'conteudo';
    var a = document.createElement('a');
    a.className = 'skip-link';
    a.href = '#' + main.id;
    a.textContent = 'Pular para o conteúdo';
    document.body.insertBefore(a, document.body.firstChild);
  }

  /* -- 7. Metricas do historico com dados esparsos ficam marcadas --------
     O backfill preenche trimestres anteriores a partir das demonstracoes
     financeiras, e producao nao esta la -- sai em release. O resultado eram
     7 pontos soltos em 28 possiveis, oferecidos como se fossem serie
     completa: visualmente identico a um grafico quebrado.

     A cobertura e medida dos DADOS, nao de uma lista fixa. Quando o
     historico de producao for preenchido, a marcacao some sozinha.        */
  var LIMIAR_PARCIAL = 0.6;

  function coberturaHistorico(campo){
    // `const DATA` do template nao vira propriedade de window: com window.DATA esta
    // funcao devolvia sempre null e a marcacao nunca aparecia.
    var dados = typeof DATA === 'undefined' ? null : DATA;
    if(!dados || !dados.empresas) return null;
    var tem = 0, total = 0;
    dados.empresas.forEach(function(e){
      (e.historico || []).forEach(function(h){
        // Indicador derivado e calculado no template e nao e campo do historico.
        if(!(campo in h)) return;
        total++;
        var v = h[campo];
        if(v !== null && v !== undefined) tem++;
      });
    });
    return total ? {tem: tem, total: total} : null;
  }

  function avisoDoHistorico(){
    var canvas = document.getElementById('chHist');
    if(!canvas) return null;
    var card = canvas.closest ? canvas.closest('.card') : null;
    if(!card) return null;
    var aviso = card.querySelector('[data-aviso-cobertura]');
    if(!aviso){
      aviso = document.createElement('p');
      aviso.className = 'note';
      aviso.setAttribute('data-aviso-cobertura','');
      aviso.style.marginTop = '10px';
      card.appendChild(aviso);
    }
    return aviso;
  }

  function atualizaAvisoCobertura(){
    var sel = document.getElementById('selHist');
    var aviso = avisoDoHistorico();
    if(!sel || !aviso) return;
    var c = coberturaHistorico(sel.value);
    if(c && c.tem > 0 && c.tem / c.total < LIMIAR_PARCIAL){
      aviso.textContent = 'Série parcial: ' + c.tem + ' de ' + c.total
        + ' pontos. Produção não vem das demonstrações financeiras, e sim dos '
        + 'releases; os trimestres preenchidos automaticamente ficam sem esse dado.';
      aviso.hidden = false;
    } else {
      aviso.textContent = '';
      aviso.hidden = true;
    }
  }

  function marcarMetricasEsparsas(){
    var sel = document.getElementById('selHist');
    if(!sel) return;
    Array.prototype.forEach.call(sel.options, function(opt){
      var c = coberturaHistorico(opt.value);
      if(!c) return;
      // Guarda o rotulo original: a marcacao e recalculada, nunca acumulada.
      if(opt.dataset.rotuloBase === undefined) opt.dataset.rotuloBase = opt.textContent;
      var base = opt.dataset.rotuloBase;
      if(c.tem === 0){
        opt.textContent = base + ' — sem histórico';
        opt.disabled = true;
      } else if(c.tem / c.total < LIMIAR_PARCIAL){
        opt.textContent = base + ' — parcial: ' + c.tem + ' de ' + c.total;
        opt.disabled = false;
      } else {
        opt.textContent = base;
        opt.disabled = false;
      }
    });
    if(!sel.dataset.coberturaLigada){
      sel.dataset.coberturaLigada = '1';
      sel.addEventListener('change', function(){
        atualizaAvisoCobertura();
        var c = coberturaHistorico(sel.value);
        if(c && c.tem > 0 && c.tem / c.total < LIMIAR_PARCIAL){
          window.anunciar('Série parcial: ' + c.tem + ' de ' + c.total + ' pontos.');
        }
      });
    }
    atualizaAvisoCobertura();
  }

  /* -- 8. Reaplica quando a interface se redesenha -- */
  var agendado = null;
  function reaplicar(){
    clearTimeout(agendado);
    agendado = setTimeout(function(){
      try { upgradeCabecalhos(); upgradeTabelas(); marcarMetricasEsparsas(); } catch(e){}
    }, 40);
  }

  function iniciar(){
    skipLink();
    nomeiaControles();
    reaplicar();
    var alvo = document.getElementById('dataTable') || document.body;
    new MutationObserver(reaplicar).observe(alvo, {childList:true, subtree:true});
  }

  if(document.readyState === 'loading'){
    document.addEventListener('DOMContentLoaded', iniciar);
  } else {
    iniciar();
  }
})();
