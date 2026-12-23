/* Catalogo audiolibri gratuiti: ricerca e filtri nell'indice (stato, lingua),
   ritorno dalla scheda al punto dell'elenco e frecce degli scaffali. Senza JS
   l'indice resta una lista completa e gli scaffali scorrono con la loro barra. */
(function () {
  'use strict';

  function norm(s) {
    return (s || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');
  }

  // --- Scaffali: frecce al posto della barra, nascoste agli estremi ----------
  var shelfUpdates = [];
  function refreshShelves() {
    shelfUpdates.forEach(function (f) { f(); });
  }
  Array.prototype.slice.call(document.querySelectorAll('.fc-shelf')).forEach(function (box) {
    var row = box.querySelector('.fc-shelf-row');
    var prev = box.querySelector('.fc-shelf-prev');
    var next = box.querySelector('.fc-shelf-next');
    if (!row || !prev || !next) return;
    box.classList.add('fc-js');
    var update = function () {
      prev.hidden = row.scrollLeft <= 2;
      next.hidden = row.scrollLeft >= row.scrollWidth - row.clientWidth - 2;
    };
    [prev, next].forEach(function (b) {
      b.addEventListener('click', function () {
        var step = Math.max(row.clientWidth * 0.8, 160) * Number(b.getAttribute('data-dir'));
        row.scrollBy({ left: step, behavior: 'smooth' });
      });
    });
    row.addEventListener('scroll', update, { passive: true });
    shelfUpdates.push(update);
    update();
  });
  window.addEventListener('resize', refreshShelves);

  // --- Indice: ricerca per titolo/autore + filtri per stato e lingua --------
  var list = document.getElementById('fc-list');
  if (list) {
    var q = document.getElementById('fc-q');
    var langSel = document.getElementById('fc-lang');
    var empty = document.getElementById('fc-empty');
    var cards = Array.prototype.slice.call(list.querySelectorAll('.fc-card'));
    var shelf = Array.prototype.slice.call(document.querySelectorAll('.fc-shelf-item[data-lang]'));
    var shelfBox = shelf.length ? shelf[0].closest('.fc-shelf') : null;
    var buttons = Array.prototype.slice.call(document.querySelectorAll('.fc-filters button'));
    var filter = 'all';
    var allLangs = document.getElementById('fc-all-langs');
    var KEY = 'fc-find';
    var apply = function () {
      var term = norm(q ? q.value.trim() : '');
      var lang = langSel ? langSel.value : '';
      var shown = 0;
      var elsewhere = 0;
      cards.forEach(function (c) {
        var found = (filter === 'all' || c.getAttribute('data-status') === filter) &&
                    (!term || norm(c.getAttribute('data-search')).indexOf(term) !== -1);
        var ok = found && (!lang || c.getAttribute('data-lang') === lang);
        c.hidden = !ok;
        if (ok) shown++;
        else if (found) elsewhere++;
      });
      if (empty) empty.hidden = shown !== 0;
      // Nessun libro in questa lingua, ma in altre si': un tocco li mostra.
      if (allLangs) {
        allLangs.hidden = !elsewhere;
        allLangs.querySelector('span').textContent = '(' + elsewhere + ')';
      }
      // Lo scaffale dei disponibili segue la lingua scelta.
      var onShelf = 0;
      shelf.forEach(function (s) {
        var ok = !lang || s.getAttribute('data-lang') === lang;
        s.hidden = !ok;
        if (ok) onShelf++;
      });
      if (shelfBox) shelfBox.hidden = onShelf === 0;
      refreshShelves();
    };
    // Una scelta dell'utente: l'elenco si accorcia ma non si sposta. Cercando a
    // pagina scorsa i risultati finivano sopra lo schermo e restava in vista il
    // fondo della pagina: ora il primo sta subito sotto la ricerca.
    var refine = function () {
      var before = list.getBoundingClientRect().top;
      apply();
      var edge = parseFloat(getComputedStyle(list).scrollMarginTop) || 0;
      window.scrollBy(0, list.getBoundingClientRect().top - Math.max(before, edge));
      try {
        window.sessionStorage.setItem(KEY, JSON.stringify([q ? q.value : '', filter]));
      } catch (e) { /* storage negato: la ricerca non si ritrova tornando indietro */ }
    };
    var setFilter = function (f) {
      filter = f;
      buttons.forEach(function (o) {
        var on = o.getAttribute('data-f') === f;
        o.classList.toggle('on', on);
        o.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
    };
    buttons.forEach(function (b) {
      b.addEventListener('click', function () {
        setFilter(b.getAttribute('data-f'));
        refine();
      });
    });
    if (q) {
      q.addEventListener('input', refine);
      // «Cerca» sulla tastiera del telefono: la chiude e lascia vedere i libri.
      q.addEventListener('keydown', function (e) { if (e.key === 'Enter') q.blur(); });
    }
    // Tornando indietro da un libro si ritrova la ricerca; entrando di nuovo no.
    try {
      var nav = performance.getEntriesByType('navigation')[0];
      if (nav && nav.type === 'navigate') {
        window.sessionStorage.removeItem(KEY);
      } else {
        var find = JSON.parse(window.sessionStorage.getItem(KEY) || '["","all"]');
        if (q) q.value = find[0];
        setFilter(find[1]);
      }
    } catch (e) { /* storage negato o valore illeggibile: elenco intero */ }
    // La lingua scelta resta per la scheda: tornando indietro dalla pagina di
    // un libro il server rimette la lingua predefinita e il filtro si
    // perdeva. "" (tutte) e' una scelta anche lei.
    var LANG_KEY = 'fc-lang';
    if (langSel) {
      try {
        var saved = window.sessionStorage.getItem(LANG_KEY);
        if (saved !== null && Array.prototype.some.call(langSel.options,
            function (o) { return o.value === saved; })) {
          langSel.value = saved;
        }
      } catch (e) { /* storage negato: resta la lingua predefinita */ }
      langSel.addEventListener('change', function () {
        try { window.sessionStorage.setItem(LANG_KEY, langSel.value); } catch (e) { /* idem */ }
        refine();
      });
      if (allLangs) {
        allLangs.addEventListener('click', function () {
          langSel.value = '';
          langSel.dispatchEvent(new Event('change'));
        });
      }
    }
    apply();

    // --- Lingua: su schermi stretti la sigla (IT) al posto del nome, per
    // lasciare spazio alla ricerca; aprendo la lista tornano i nomi interi.
    if (langSel && window.matchMedia) {
      var narrow = window.matchMedia('(max-width: 639px)');
      var opts = Array.prototype.slice.call(langSel.options);
      opts.forEach(function (o) { o.setAttribute('data-long', o.textContent); });
      var label = function (full) {
        opts.forEach(function (o) {
          var s = o.getAttribute('data-short');
          o.textContent = !full && narrow.matches && s ? s : o.getAttribute('data-long');
        });
      };
      var short = function () { label(false); };
      langSel.addEventListener('focus', function () { label(true); });
      langSel.addEventListener('blur', short);
      langSel.addEventListener('change', function () { langSel.blur(); short(); });
      if (narrow.addEventListener) narrow.addEventListener('change', short);
      else if (narrow.addListener) narrow.addListener(short);
      short();
    }
  }

  // --- Scheda del libro: «Torna al catalogo» riporta al punto dell'elenco -----
  // Chi arriva dall'indice torna indietro nella cronologia (posizione, ricerca e
  // filtri compresi) invece di ricominciare dalla cima. Nell'app iOS, che non ha
  // un tasto indietro, e' l'unico ritorno.
  var from = null;
  try { from = new URL(document.referrer); } catch (e) { /* aperta da fuori */ }
  if (!list && from && from.origin === location.origin && history.length > 1 &&
      /^\/free-audiobooks\/([a-z]{2}\/)?$/.test(from.pathname)) {
    Array.prototype.forEach.call(document.querySelectorAll('.fc-back a,.fc-head-back'), function (a) {
      a.addEventListener('click', function (e) {
        if (e.ctrlKey || e.metaKey || e.shiftKey || e.button) return;
        e.preventDefault();
        history.back();
      });
    });
    // Le ancore della pagina non aggiungono passi, o «indietro» tornerebbe li'.
    Array.prototype.forEach.call(document.querySelectorAll('a[href^="#"]'), function (a) {
      a.addEventListener('click', function (e) {
        e.preventDefault();
        location.replace(a.getAttribute('href'));
      });
    });
  }
})();
