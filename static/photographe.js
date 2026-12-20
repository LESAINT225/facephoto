(() => {
  const app = $('#app');
  let me = null, cfg = {}, timer = null, upload = null;

  const stopPoll = () => { clearInterval(timer); timer = null; };
  const busy = () => upload && upload.active + upload.queue.length > 0;
  window.addEventListener('beforeunload', e => { if (busy()) { e.preventDefault(); e.returnValue = ''; } });

  async function boot() {
    try { cfg = await api('/api/config'); } catch { /* ignore */ }
    try { me = await api('/api/p/me'); } catch { me = null; }
    route();
  }
  window.addEventListener('hashchange', () => { if (!busy()) route(); });

  function route() {
    stopPoll();
    if (!me) return viewAuth();
    const m = location.hash.match(/^#\/e\/(\d+)$/);
    return m ? viewEvent(+m[1]) : viewDash();
  }

  function shell(...kids) {
    app.replaceChildren(
      h('div', { class: 'top' },
        h('a', { class: 'brand', href: '#' }, 'Face', h('b', {}, 'Photo')),
        me && h('div', { class: 'row' }, h('span', { class: 'mute' }, me.email),
          h('button', { class: 'btn ghost sm', onclick: logout }, 'Déconnexion'))),
      ...kids);
  }

  async function logout() {
    try { await api('/api/p/logout', { method: 'POST' }); } catch { /* ignore */ }
    me = null; location.hash = ''; route();
  }

  // ---------------------------------------------------------------- connexion
  function viewAuth(mode = 'login') {
    const err = h('div', { class: 'err' });
    const email = h('input', { type: 'email', autocomplete: 'email', required: true });
    const pw = h('input', { type: 'password', autocomplete: mode === 'login' ? 'current-password' : 'new-password', required: true });
    const key = h('input', { type: 'password', autocomplete: 'off' });
    const form = h('form', {
      onsubmit: async e => {
        e.preventDefault(); err.textContent = '';
        try {
          me = await api(`/api/p/${mode}`, { json: { email: email.value, password: pw.value, key: key.value } });
          route();
        } catch (ex) { err.textContent = ex.message; }
      }
    },
      h('label', { class: 'f' }, 'Adresse e-mail'), email,
      h('label', { class: 'f' }, mode === 'login' ? 'Mot de passe' : 'Mot de passe (8 caractères minimum)'), pw,
      mode === 'register' && cfg.signup_key_required && [h('label', { class: 'f' }, "Clé d'inscription"), key],
      err,
      h('p', {}, h('button', { class: 'btn acc', type: 'submit' }, mode === 'login' ? 'Se connecter' : 'Créer mon compte')));
    const tab = (m, label) => h('button', { role: 'tab', 'aria-selected': String(mode === m), onclick: () => viewAuth(m) }, label);
    app.replaceChildren(
      h('div', { class: 'top' }, h('a', { class: 'brand', href: '/' }, 'Face', h('b', {}, 'Photo'))),
      h('div', { class: 'card' },
        h('h1', {}, 'Espace photographe'),
        h('div', { class: 'tabs', role: 'tablist' }, tab('login', 'Connexion'), tab('register', 'Créer un compte')),
        form));
    email.focus();
  }

  // ---------------------------------------------------------------- tableau de bord
  async function viewDash() {
    shell(h('p', { class: 'mute' }, h('span', { class: 'spin' }), 'Chargement…'));
    let events;
    try { events = await api('/api/p/events'); } catch (e) { return authFail(e); }

    const name = h('input', { type: 'text', maxlength: 80, required: true, placeholder: 'Mariage de Léa et Tom' });
    const date = h('input', { type: 'date', required: true, value: new Date().toISOString().slice(0, 10) });
    const code = h('input', { type: 'text', maxlength: 32, placeholder: 'Laisser vide pour en générer un', autocomplete: 'off' });
    const ret = h('select', {}, ...[[7, '7 jours'], [14, '14 jours'], [30, '30 jours'], [60, '60 jours'], [90, '90 jours'], [180, '6 mois'], [365, '1 an']]
      .map(([v, l]) => h('option', { value: v, selected: v === 30 }, l)));
    const err = h('div', { class: 'err' });
    const form = h('form', {
      hidden: events.length > 0,
      onsubmit: async e => {
        e.preventDefault(); err.textContent = '';
        try {
          const ev = await api('/api/p/events', { json: { name: name.value, date: date.value, code: code.value, retention: +ret.value } });
          location.hash = `#/e/${ev.id}`;
        } catch (ex) { err.textContent = ex.message; }
      }
    },
      h('label', { class: 'f' }, "Nom de l'événement"), name,
      h('div', { class: 'row' },
        h('div', { class: 'grow' }, h('label', { class: 'f' }, 'Date'), date),
        h('div', { class: 'grow' }, h('label', { class: 'f' }, 'Conservation après la date'), ret)),
      h('label', { class: 'f' }, "Code d'accès"), code,
      h('p', { class: 'mute' }, "Photos et empreintes faciales sont supprimées automatiquement à l'expiration."),
      err, h('p', {}, h('button', { class: 'btn acc', type: 'submit' }, "Créer l'événement")));

    const card = h('div', { class: 'card' },
      h('div', { class: 'row' }, h('h2', { class: 'grow' }, 'Nouvel événement'),
        events.length > 0 && h('button', { class: 'btn ghost sm', onclick: () => { form.hidden = !form.hidden; } }, '+ Créer')),
      form);

    shell(h('h1', {}, 'Mes événements'), card,
      events.length === 0 ? h('p', { class: 'mute' }, "Vous n'avez pas encore d'événement.") :
        h('div', { class: 'evlist' }, events.map(ev => h('a', { class: 'ev', href: `#/e/${ev.id}` },
          h('span', {}, h('b', {}, ev.name), h('span', { class: 'mute' }, `${fmtDate(ev.date)} · expire le ${fmtDate(ev.expires)}`)),
          h('span', { class: 'pill' }, `${ev.stats.total} photo${ev.stats.total > 1 ? 's' : ''}`)))));
  }

  function authFail(e) {
    if (e.status === 401) { me = null; return viewAuth(); }
    app.replaceChildren(h('p', { class: 'err' }, e.message));
  }

  // ---------------------------------------------------------------- événement
  async function viewEvent(id) {
    let ev;
    try { ev = await api(`/api/p/events/${id}`); } catch (e) {
      if (e.status === 404) { location.hash = ''; return; }
      return authFail(e);
    }
    const link = `${location.origin}/e/${ev.slug}`;
    let view = 'all', shown = 100, total = 0, last = '';
    const statsEl = h('div', { class: 'stats' });
    const grid = h('div', { class: 'grid' });
    const more = h('button', { class: 'btn ghost', hidden: true, onclick: () => { shown += 100; loadGrid(); } }, 'Afficher plus');
    const tabAll = h('button', { role: 'tab', onclick: () => setView('all') }, 'Photos');
    const tabRep = h('button', { role: 'tab', onclick: () => setView('reported') }, 'Signalées');
    const fileIn = h('input', { type: 'file', multiple: true, accept: 'image/jpeg,image/png,image/webp', hidden: true });
    const prog = h('div', { hidden: true }, h('div', { class: 'bar' }, h('i')), h('div', { class: 'mute' }));
    const drop = h('div', { class: 'drop', tabindex: 0, role: 'button' },
      h('b', {}, 'Glissez vos photos ici'), h('div', { class: 'mute' }, 'ou cliquez pour choisir · JPEG, PNG, WebP · envoi par lots, doublons ignorés'));

    upload = { queue: [], active: 0, ok: 0, dup: 0, fail: 0, total: 0, errors: [] };
    const pump = () => {
      while (upload.active < 3 && upload.queue.length) {
        const f = upload.queue.shift(); upload.active++;
        send(f).finally(() => { upload.active--; progress(); pump(); });
      }
    };
    async function send(f) {
      for (let a = 0; a < 3; a++) {
        try {
          const r = await fetch(`/api/p/events/${id}/photos`, {
            method: 'POST', body: f, credentials: 'same-origin',
            headers: { 'X-Filename': encodeURIComponent(f.name), 'Content-Type': f.type || 'application/octet-stream' }
          });
          const d = await r.json().catch(() => ({}));
          if (r.ok) { d.status === 'duplicate' ? upload.dup++ : upload.ok++; return; }
          if (r.status < 500 && r.status !== 429) { upload.fail++; upload.errors.push(`${f.name}: ${d.error || r.status}`); return; }
        } catch { /* réseau: on réessaie */ }
        await new Promise(r => setTimeout(r, 1000 * (a + 1)));
      }
      upload.fail++; upload.errors.push(`${f.name}: échec réseau`);
    }
    function progress() {
      const done = upload.ok + upload.dup + upload.fail;
      prog.hidden = upload.total === 0;
      prog.querySelector('i').style.width = `${upload.total ? (100 * done / upload.total) : 0}%`;
      prog.lastChild.textContent = `${done}/${upload.total} envoyées · ${upload.dup} doublon(s) ignoré(s) · ${upload.fail} erreur(s)` +
        (upload.errors.length ? ` — ${upload.errors[0]}` : '') + (done === upload.total ? ' · terminé' : '');
      if (done === upload.total && upload.total) { refresh(true); startPoll(); }
    }
    function addFiles(list) {
      const ok = [...list].filter(f => /^image\/(jpeg|png|webp)$/.test(f.type) || /\.(jpe?g|png|webp)$/i.test(f.name));
      if (!ok.length) return toast('Aucune image JPEG, PNG ou WebP.');
      if (!upload.queue.length && !upload.active) Object.assign(upload, { ok: 0, dup: 0, fail: 0, total: 0, errors: [] });
      upload.total += ok.length; upload.queue.push(...ok); progress(); pump();
    }
    drop.onclick = () => fileIn.click();
    drop.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileIn.click(); } };
    fileIn.onchange = () => { addFiles(fileIn.files); fileIn.value = ''; };
    ['dragenter', 'dragover'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.add('over'); }));
    ['dragleave', 'drop'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.remove('over'); }));
    drop.addEventListener('drop', e => addFiles(e.dataTransfer.files));

    function setView(v) { view = v; shown = 100; loadGrid(); }

    function tile(p) {
      const kids = [];
      if (p.status === 'done') kids.push(h('img', { src: `/api/p/photos/${p.id}/thumb`, loading: 'lazy', alt: p.name, title: p.name }));
      else kids.push(h('div', { class: 'ph' }, p.status === 'error' ? `Erreur: ${p.err || 'illisible'}` : 'Analyse en cours…'));
      const badge = p.status === 'error' ? ['Erreur', 'bad'] : p.status === 'pending' ? ['En attente', ''] :
        p.nfaces === 0 ? ['Aucun visage', ''] : [`${p.nfaces} visage${p.nfaces > 1 ? 's' : ''}`, ''];
      kids.push(h('span', { class: 'badge ' + badge[1] }, badge[0]));
      const del = h('button', { class: 'btn danger sm', onclick: () => remove(p) }, 'Supprimer');
      if (view === 'reported') kids.push(h('div', { class: 'acts' }, h('button', { class: 'btn sm', onclick: () => restore(p) }, 'Rétablir'), del));
      else kids.push(h('div', { class: 'acts' }, del));
      return h('div', { class: 'tile' }, kids);
    }
    async function remove(p) {
      if (!confirm(`Supprimer définitivement « ${p.name} » ?`)) return;
      try { await api(`/api/p/photos/${p.id}`, { method: 'DELETE' }); refresh(true); } catch (e) { toast(e.message); }
    }
    async function restore(p) {
      try { await api(`/api/p/photos/${p.id}/restore`, { method: 'POST' }); toast('Photo rétablie'); refresh(true); } catch (e) { toast(e.message); }
    }

    async function loadGrid() {
      tabAll.setAttribute('aria-selected', String(view === 'all'));
      tabRep.setAttribute('aria-selected', String(view === 'reported'));
      try {
        const d = await api(`/api/p/events/${id}/photos?view=${view}&offset=0&limit=${shown}`);
        total = d.total;
        grid.replaceChildren(...d.photos.map(tile));
        more.hidden = d.photos.length >= total;
        if (!d.photos.length) grid.replaceChildren(h('p', { class: 'mute' }, view === 'reported' ? 'Aucune photo signalée.' : 'Aucune photo pour le moment.'));
      } catch (e) { if (e.status === 401) authFail(e); }
    }

    async function refresh(force) {
      try {
        const e2 = await api(`/api/p/events/${id}`);
        const s = e2.stats;
        statsEl.replaceChildren(...[
          h('span', {}, h('b', {}, s.total - s.hidden), ' photos'),
          h('span', {}, h('b', {}, s.done + s.error), ' analysées'),
          s.pending > 0 && h('span', {}, h('span', { class: 'spin' }), h('b', {}, s.pending), ' en cours'),
          h('span', {}, h('b', {}, s.faces), ' visages'),
          s.error > 0 && h('span', {}, h('b', {}, s.error), ' en erreur')].filter(Boolean));
        tabRep.textContent = `Signalées${s.hidden ? ` (${s.hidden})` : ''}`;
        const sig = `${s.total}/${s.pending}/${s.hidden}`;
        if (force || sig !== last) { last = sig; await loadGrid(); }
        if (s.pending === 0 && !busy()) stopPoll();
      } catch (e) { if (e.status === 401) authFail(e); }
    }
    const startPoll = () => { if (!timer) timer = setInterval(() => refresh(false), 3000); };

    const msg = `Retrouvez vos photos de « ${ev.name} » : ${link}\nCode d'accès : ${ev.code}`;
    const field = v => h('input', { type: 'text', readonly: true, value: v, onfocus: e => e.target.select() });
    shell(
      h('p', {}, h('a', { href: '#' }, '← Mes événements')),
      h('h1', {}, ev.name),
      h('p', { class: 'mute' }, `${fmtDate(ev.date)} · conservé jusqu'au ${fmtDate(ev.expires)}`),
      h('div', { class: 'card' }, h('h2', {}, 'Partager avec les participants'),
        h('div', { class: 'share' },
          h('div', {}, h('label', { class: 'f' }, 'Lien'), h('div', { class: 'copy' }, field(link), h('button', { class: 'btn ghost sm', onclick: () => copyText(link) }, 'Copier'))),
          h('div', {}, h('label', { class: 'f' }, "Code d'accès"), h('div', { class: 'copy' }, field(ev.code), h('button', { class: 'btn ghost sm', onclick: () => copyText(ev.code) }, 'Copier')))),
        h('p', {}, h('button', { class: 'btn ghost sm', onclick: () => copyText(msg) }, 'Copier le message complet'))),
      h('div', { class: 'card' }, h('h2', {}, 'Ajouter des photos'), drop, fileIn, prog),
      h('div', { class: 'card' },
        statsEl,
        h('div', { class: 'tabs', role: 'tablist' }, tabAll, tabRep),
        grid, h('p', {}, more)),
      h('p', {}, h('button', { class: 'btn danger sm', onclick: async () => {
        if (!confirm(`Supprimer l'événement « ${ev.name} », ses photos et les empreintes faciales ? Action irréversible.`)) return;
        try { await api(`/api/p/events/${id}`, { method: 'DELETE' }); location.hash = ''; } catch (e) { toast(e.message); }
      } }, "Supprimer l'événement")));
    await refresh(true);
    startPoll();
  }

  boot();
})();
