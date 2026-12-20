(() => {
  const slug = location.pathname.split('/').filter(Boolean)[1] || '';
  const sec = { code: $('#s-code'), selfie: $('#s-selfie'), res: $('#s-results') };
  const show = k => { $('#load').hidden = true; for (const [n, el] of Object.entries(sec)) el.hidden = n !== k; };
  let info = null, code = '', selfies = [], stream = null, photos = [], lbIndex = -1;

  async function boot() {
    try { info = await api(`/api/e/${encodeURIComponent(slug)}`); }
    catch (e) { $('#load').replaceChildren(h('span', { class: 'err' }, e.message)); return; }
    $('#ev-name').textContent = $('#ev-name2').textContent = info.name;
    $('#ev-date').textContent = fmtDate(info.date);
    document.title = info.name;
    $('#retention').textContent = `Les photos de cet événement seront supprimées le ${fmtDate(info.expires)}. Aucune galerie publique : vous ne voyez que les photos où vous avez été reconnu.`;
    // Une recherche récente est encore valable (cookie de session): on évite de redemander les selfies.
    try {
      const d = await api('/v/list');
      if (d.slug === slug) return results(d);
    } catch { /* pas de recherche en cours */ }
    show('code'); $('#code').focus();
  }

  // ------------------------------------------------------------ étape 1: code
  async function checkCode() {
    const c = $('#code').value.trim();
    if (!c) return;
    $('#code-err').textContent = '';
    $('#code-go').disabled = true;
    try { await api(`/api/e/${encodeURIComponent(slug)}/check`, { json: { code: c } }); code = c; show('selfie'); }
    catch (e) { $('#code-err').textContent = e.message; }
    $('#code-go').disabled = false;
  }
  $('#code-go').onclick = checkCode;
  $('#code').addEventListener('keydown', e => { if (e.key === 'Enter') checkCode(); });

  // ------------------------------------------------------------ étape 2: selfies (jamais écrits sur disque)
  function toDataUrl(src, w, hgt) {
    const max = 800, k = Math.min(1, max / Math.max(w, hgt));
    const c = document.createElement('canvas');
    c.width = Math.round(w * k); c.height = Math.round(hgt * k);
    c.getContext('2d').drawImage(src, 0, 0, c.width, c.height);
    return c.toDataURL('image/jpeg', 0.88);
  }

  function renderSelfies() {
    $('#selfies').replaceChildren(...selfies.map((s, i) => h('div', { class: 's' },
      h('img', { src: s, alt: `Selfie ${i + 1}` }),
      h('button', { 'aria-label': 'Retirer', onclick: () => { selfies.splice(i, 1); renderSelfies(); } }, '×'))));
    $('#search').disabled = !($('#consent').checked && selfies.length >= 1);
    $('#cam-open').disabled = selfies.length >= 3;
  }
  $('#consent').onchange = renderSelfies;

  function addSelfie(url) {
    if (selfies.length >= 3) return toast('3 selfies maximum.');
    selfies.push(url); renderSelfies();
  }

  async function openCam() {
    $('#sf-err').textContent = '';
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user', width: { ideal: 1280 }, height: { ideal: 960 } }, audio: false });
    } catch {
      $('#sf-err').textContent = "Caméra inaccessible. Autorisez-la dans votre navigateur, ou importez une photo.";
      return;
    }
    const v = $('#video'); v.srcObject = stream; await v.play();
    $('#cam').hidden = $('#cam-snap').hidden = $('#cam-close').hidden = false; $('#cam-open').hidden = true;
  }
  function closeCam() {
    if (stream) stream.getTracks().forEach(t => t.stop());
    stream = null; $('#video').srcObject = null;
    $('#cam').hidden = $('#cam-snap').hidden = $('#cam-close').hidden = true; $('#cam-open').hidden = false;
  }
  $('#cam-open').onclick = openCam;
  $('#cam-close').onclick = closeCam;
  $('#cam-snap').onclick = () => {
    const v = $('#video');
    if (!v.videoWidth) return;
    addSelfie(toDataUrl(v, v.videoWidth, v.videoHeight));
    if (selfies.length >= 3) closeCam();
  };

  $('#file').onchange = async e => {
    for (const f of [...e.target.files].slice(0, 3 - selfies.length)) {
      try {
        let bmp;
        try { bmp = await createImageBitmap(f, { imageOrientation: 'from-image' }); }
        catch {
          bmp = await new Promise((ok, ko) => { const i = new Image(); i.onload = () => ok(i); i.onerror = ko; i.src = URL.createObjectURL(f); });
        }
        addSelfie(toDataUrl(bmp, bmp.width, bmp.height));
        if (bmp.close) bmp.close();
      } catch { $('#sf-err').textContent = 'Image illisible.'; }
    }
    e.target.value = '';
  };

  $('#search').onclick = async () => {
    const btn = $('#search'), err = $('#sf-err');
    err.textContent = ''; btn.disabled = true; btn.textContent = 'Recherche en cours…';
    closeCam();
    try {
      const d = await api(`/api/e/${encodeURIComponent(slug)}/search`, { json: { code, consent: $('#consent').checked, selfies } });
      selfies = []; renderSelfies();            // les selfies sont effacés de la mémoire du navigateur
      results(d);
    } catch (e) {
      err.textContent = e.message;
      if (e.status === 403) { show('code'); $('#code-err').textContent = e.message; }
    }
    btn.textContent = 'Retrouver mes photos'; renderSelfies();
  };

  // ------------------------------------------------------------ étape 3: résultats
  function results(d) {
    photos = d.photos;
    show('res');
    drawGrid();
    if (d.warnings && d.warnings.length) toast(d.warnings[0]);
  }

  function drawGrid() {
    const n = photos.length;
    $('#res-title').textContent = n ? `${n} photo${n > 1 ? 's' : ''} retrouvée${n > 1 ? 's' : ''}` : 'Aucune photo trouvée';
    $('#zip').hidden = !n;
    $('#res-note').textContent = n
      ? "Les téléchargements sont en pleine résolution. Une photo qui ne devrait pas être là ? Touchez ⚑ pour la signaler : elle est retirée aussitôt."
      : "Les photos sont analysées au fil de leur envoi par le photographe : réessayez plus tard, ou avec un autre selfie (de face, bien éclairé).";
    $('#grid').replaceChildren(...photos.map((p, i) => h('div', { class: 'tile' },
      h('img', { src: `/v/thumb/${p.id}`, loading: 'lazy', alt: `Photo ${i + 1}`, onclick: () => lightbox(i) }),
      h('div', { class: 'acts' },
        h('a', { class: 'btn sm grow', href: `/v/full/${p.id}`, download: p.name }, 'Télécharger'),
        h('button', { class: 'btn danger sm', title: 'Signaler cette photo', 'aria-label': 'Signaler cette photo', onclick: () => report(p.id) }, '⚑')))));
  }

  async function report(id) {
    if (!confirm("Signaler cette photo ? Elle sera retirée immédiatement des recherches et examinée par le photographe.")) return;
    try {
      await api(`/v/report/${id}`, { method: 'POST' });
      photos = photos.filter(p => p.id !== id); closeLb(); drawGrid(); toast('Photo signalée et retirée');
    } catch (e) { toast(e.message); }
  }

  $('#zip').onclick = () => { location.href = '/v/zip'; };
  $('#again').onclick = async () => {
    try { await api('/v/clear', { method: 'POST' }); } catch { /* ignore */ }
    photos = []; show('selfie');
  };

  // ------------------------------------------------------------ visionneuse
  let lb = null;
  function lightbox(i) {
    lbIndex = i;
    closeLb(true);
    const img = h('img', { alt: '' });
    const dl = h('a', { class: 'btn acc', download: '' }, 'Télécharger');
    lb = h('div', { class: 'lb', role: 'dialog', 'aria-modal': 'true' },
      h('div', { class: 'img', onclick: e => { if (e.target === e.currentTarget) closeLb(); } }, img),
      h('div', { class: 'bar2' },
        h('button', { class: 'btn ghost', onclick: () => step(-1) }, '←'),
        dl,
        h('button', { class: 'btn ghost', onclick: () => report(photos[lbIndex].id) }, 'Signaler'),
        h('button', { class: 'btn ghost', onclick: () => closeLb() }, 'Fermer'),
        h('button', { class: 'btn ghost', onclick: () => step(1) }, '→')));
    lb._img = img; lb._dl = dl;
    document.body.append(lb); paintLb();
  }
  function paintLb() {
    const p = photos[lbIndex];
    lb._img.src = `/v/thumb/${p.id}`; lb._dl.href = `/v/full/${p.id}`; lb._dl.setAttribute('download', p.name);
  }
  function step(d) { lbIndex = (lbIndex + d + photos.length) % photos.length; paintLb(); }
  function closeLb(keep) { if (lb) { lb.remove(); lb = null; } if (!keep) lbIndex = -1; }
  document.addEventListener('keydown', e => {
    if (!lb) return;
    if (e.key === 'Escape') closeLb(); else if (e.key === 'ArrowLeft') step(-1); else if (e.key === 'ArrowRight') step(1);
  });
  window.addEventListener('pagehide', closeCam);

  boot();
})();
