// ◆ AlphaTrend ayarı paneli (grafik sağ paneli): 🔍 En iyi ayarı bul (448 ayar, sunucuda), 📌 Sabitle, 🔔 Telegram bildirimi.
// Hisse açılınca 📌 sabit ayar varsa AlphaTrend ayarı ve periyodu ona göre uygulanır; tarama sayfasından gelen
// ?iv=4h&at=0.5,28,1 parametreleri de uygulanır. Sabit ayar yoksa ve AlphaTrend göstergesi açıksa hisse en iyi
// ayarıyla ve o ayarın periyodunda açılır (saklı en iyi ayar yoksa sunucuda hesaplanıp gelince uygulanır). Hesap ve kayıt sunucuda: bist_analiz/core/at_best.py, data/at_store.py.
/* global CH, P, chartOpen, renderChart, renderIndMenu */

const ATP = (() => {
  const IV2CH = {'1h': '1h', '2h': '2h', '4h': '4h', d: 'D'};
  const CH2IV = {'1h': '1h', '2h': '2h', '4h': '4h', D: 'd'};
  const IVL = {'1h': '1S', '2h': '2S', '4h': '4S', d: 'G'};
  const get = u => fetch(u).then(async r => { const j = await r.json(); if (!r.ok) throw new Error(j.error || r.status); return j; });
  const post = (u, b) => fetch(u, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(b)})
    .then(async r => { const j = await r.json(); if (!r.ok) throw new Error(j.error || r.status); return j; });
  const pctS = v => v == null ? '—' : (v >= 0 ? '+' : '') + v.toFixed(1) + '%';
  const setS = e => `${e.m} / ${e.n} · ${e.nv ? 'RSI' : 'MFI'}`;
  let PINS = {}, SYNC = null, OPT = null, BEST = null, applied = null, autoBest = null;
  // kullanıcının kendi AlphaTrend göstergesi açık mı (pinli hisse göstergeyi yalnız o hisse için açar, kayda yazmaz)
  const userAt = () => !!(JSON.parse(localStorage.getItem('ch-ind') || '{}').at);

  // tarama sayfasından gelen tek seferlik ayar
  const q = new URLSearchParams(location.search);
  let urlSet = null;
  let urlTf = q.get('tf');  // ?tf=1h açıkça istenen periyot: ilk açılışta pin periyodu ezmez
  if (q.get('iv') && q.get('at')) {
    const [m, n, nv] = q.get('at').split(',');
    urlSet = {sym: (q.get('s') || '').toUpperCase(), iv: q.get('iv'), m: +m, n: +n, nv: nv === '1' || nv === 'true'};
  }

  const baseAt = () => (JSON.parse(localStorage.getItem('ch-params') || '{}').at) || null;

  function setInterval_(iv) {
    CH.interval = iv;
    document.querySelectorAll('#ch-interval button').forEach(b => b.classList.toggle('on', b.dataset.v === iv));
  }

  // Grafik açılmadan önce: pin / URL ayarını, AlphaTrend açıksa saklı en iyi ayarı, yoksa genel AlphaTrend ayarını yükle
  async function prepare(t) {
    let s = urlSet && urlSet.sym === t ? urlSet : PINS[t] ? {...PINS[t]} : null;
    urlSet = null;
    const keepTf = !!urlTf; urlTf = null;
    autoBest = null;
    if (!s && userAt()) {
      try {
        const r = await get('/api/at-best?cached=1&s=' + encodeURIComponent(t));
        if (r.best && IV2CH[r.best.iv]) { s = r.best; BEST = r; }
        else autoBest = {sym: t, iv: CH.interval};  // saklı yok: açıldıktan sonra hesaplanıp uygulanır
      } catch (e) { /* sunucu hatası: genel ayarla aç */ }
    }
    if (s) {
      CH.params.at = {...(baseAt() || {}), coeff: s.m, period: s.n, noVolume: !!s.nv};
      CH.ind.at = true;
      if (!keepTf) setInterval_(IV2CH[s.iv] || 'D');
      applied = {sym: t, iv: s.iv, m: s.m, n: s.n, nv: !!s.nv};
    } else {
      const b = baseAt();
      if (b) CH.params.at = b; else delete CH.params.at;
      CH.ind.at = userAt();  // önceki pinli hissenin açtığı gösterge bu hisseye taşınmasın
      applied = null;
    }
    if (typeof renderIndMenu === 'function') renderIndMenu();
  }

  // Ekrandaki ayarı değiştir (geçici; 📌 ile kalıcı olur)
  function apply(iv, m, n, nv) {
    CH.params.at = {...(baseAt() || {}), coeff: m, period: n, noVolume: !!nv};
    CH.ind.at = true;
    applied = {sym: CH.ticker, iv, m, n, nv};
    if (typeof renderIndMenu === 'function') renderIndMenu();
    const want = IV2CH[iv];
    if (CH.interval !== want) document.querySelector(`#ch-interval button[data-v="${want}"]`).click();
    else if (CH.raw.length) renderChart();
    render();
  }

  // Ekranda şu an görünen AlphaTrend ayarı
  function current() {
    const iv = CH2IV[CH.interval];
    const p = P('at');
    return iv ? {iv, m: +p.coeff, n: +p.period, nv: !!p.noVolume} : null;
  }

  function render() {
    const box = document.getElementById('atp-body');
    if (!box || !CH.ticker) return;
    const t = CH.ticker, pin = PINS[t], cur = current();
    let h = '';
    if (pin) {
      h += `<div>📌 <b>Sabit:</b> ${IVL[pin.iv]} · ${setS(pin)}</div>
        <label class="atp-row"><input type="checkbox" id="atp-notify" ${pin.notify ? 'checked' : ''}> 🔔 Telegram bildirimi (AL ve SAT)</label>`;
    } else if (BEST && BEST.symbol === t && BEST.best) {
      const b = BEST.best;
      h += `<div class="muted">Sabit ayar yok. ★ En iyi: <a href="#" id="atp-apply-best"><b>${IVL[b.iv]} · ${setS(b)}</b></a>
        (${pctS(b.ret)}, ${b.tr} işlem, cezalı ${pctS(b.adj)})</div>`;
    } else {
      h += `<div class="muted">Sabit ayar yok.</div>`;
    }
    if (cur) {
      const same = pin && pin.iv === cur.iv && pin.m === cur.m && pin.n === cur.n && pin.nv === cur.nv;
      h += `<div class="atp-row">Ekrandaki: <b>${IVL[cur.iv]} · ${setS(cur)}</b></div>
        <div class="atp-row"><button class="btn atp-b" id="atp-pin" ${same ? 'disabled' : ''}>📌 ${pin ? 'Bu ayarla değiştir' : 'Sabitle'}</button>
        ${pin ? '<button class="btn atp-b" id="atp-unpin">Sabiti kaldır</button>' : ''}</div>`;
    } else {
      h += `<div class="atp-row muted">Sabitlemek için 1s, 2s, 4s ya da G periyodunu seçin.</div>`;
    }
    h += `<div class="atp-row"><label>Ceza % <input id="atp-pen" type="number" step="0.1" min="0" max="10" value="${OPT ? OPT.pen : 0.5}"></label>
        <select id="atp-mode"><option value="adj">Cezalı getiri</option><option value="risk" ${OPT && OPT.mode === 'risk' ? 'selected' : ''}>Risk (cezalı / düşüş)</option></select></div>
      <button class="btn atp-b" id="atp-opt" style="width:100%">🔍 En iyi ayarı bul</button>`;
    if (OPT && OPT.symbol === t) {
      if (!OPT.best) h += `<div class="atp-row muted">İşlem yapan ayar bulunamadı (veri az).</div>`;
      else {
        h += `<div class="atp-row">🏆 <b>${IVL[OPT.best.iv]} · ${setS(OPT.best)}</b> → <b class="${OPT.best.ret >= 0 ? 'up' : 'down'}">${pctS(OPT.best.ret)}</b>, ${OPT.best.tr} işlem</div>
          <table class="atp-t"><tr><th>Ayar</th><th>Getiri</th><th title="İşlem cezası düşülmüş getiri">Cezalı</th><th>Düşüş</th><th>İşl.</th></tr>`;
        for (const iv of ['1h', '2h', '4h', 'd']) {
          const L = OPT.by_iv[iv] || [];
          h += `<tr><td colspan="5" class="atp-iv">${IVL[iv]}${L.length ? '' : ' <span class="muted">sonuç yok</span>'}</td></tr>`;
          L.forEach((e, i) => {
            const on = applied && applied.iv === iv && applied.m === e.m && applied.n === e.n && applied.nv === e.nv;
            h += `<tr class="atp-r${on ? ' on' : ''}" data-a="${iv},${e.m},${e.n},${e.nv ? 1 : 0}"><td>${['🥇', '🥈', '🥉'][i]} ${setS(e)}</td>
              <td class="${e.ret >= 0 ? 'up' : 'down'}">${pctS(e.ret)}</td><td>${pctS(e.adj)}</td><td class="down">${e.mdd.toFixed(0)}%</td><td>${e.tr}</td></tr>`;
          });
        }
        h += `</table><div class="muted atp-note">${OPT.count} sonuç · saatlik verinin başladığı ${new Date(OPT.from * 1000).toLocaleDateString('tr-TR')} tarihinden bugüne ·
          satıra tıkla: ayarı uygula. Aynı geçmişte en iyi çıkan ayar şansa uymuş olabilir; komşu ayarlar da iyiyse daha güvenilirdir.</div>`;
      }
    }
    h += `<div class="muted atp-note">Bildirim ve skor Yahoo verisiyle hesaplanır (telefondaki gibi). Günlük grafik İş Yatırım'ın düzeltilmiş
      fiyatını gösterdiği için işaretler az farklı olabilir.</div>
      <div class="atp-note">Telegram (GitHub): <span id="atp-sync"></span></div>`;
    box.innerHTML = h;
    renderSync();
  }

  function renderSync() {
    const el = document.getElementById('atp-sync');
    if (!el || !SYNC) return;
    el.textContent = {idle: 'değişiklik yok', pending: 'gönderilecek…', running: 'gönderiliyor…', ok: 'güncel ✓', error: SYNC.msg}[SYNC.state] || '';
    el.style.color = SYNC.state === 'error' ? 'var(--div-neg)' : SYNC.state === 'ok' ? 'var(--series-3)' : '';
    if (SYNC.state === 'pending' || SYNC.state === 'running') setTimeout(async () => { const d = await get('/api/at-pins'); PINS = d.pins; SYNC = d.sync; renderSync(); }, 2000);
  }

  async function savePin(pin) {
    const d = await post('/api/at-pins', {symbol: CH.ticker, pin});
    PINS = d.pins; SYNC = d.sync;
    if (!pin) applied = null;
    render();
  }

  async function findBest() {
    const btn = document.getElementById('atp-opt'), t = CH.ticker;
    const pen = parseFloat(String(document.getElementById('atp-pen').value).replace(',', '.'));
    const mode = document.getElementById('atp-mode').value;
    btn.disabled = true; btn.textContent = '⏳ 448 ayar deneniyor…';
    try {
      const r = await get(`/api/at-best?s=${encodeURIComponent(t)}&pen=${pen >= 0 && pen <= 10 ? pen : 0.5}&mode=${mode}`);
      if (CH.ticker !== t) return;
      OPT = r;
      if (mode === 'adj' && r.best) BEST = {symbol: t, best: r.best};
    } catch (e) { alert('Hesaplanamadı: ' + e.message); }
    render();
  }

  function mount() {
    const side = document.querySelector('aside.side');
    if (!side || document.getElementById('atp')) return;
    const sec = document.createElement('div');
    sec.className = 'side-sec'; sec.id = 'atp';
    sec.innerHTML = `<div class="side-head"><b>◆ AlphaTrend ayarı</b><a href="/at" target="_blank" class="btn" style="font-size:12px;padding:3px 8px;text-decoration:none">📡 Tarama</a></div><div id="atp-body"></div>`;
    side.insertBefore(sec, side.children[1] || null);
    const st = document.createElement('style');
    st.textContent = `#atp-body{font-size:12px} .atp-row{display:flex;gap:6px;align-items:center;margin-top:6px;flex-wrap:wrap}
      .atp-b{font-size:12px;padding:3px 8px} #atp-pen{width:52px;font:inherit} #atp-mode{font:inherit}
      .atp-t{width:100%;border-collapse:collapse;margin-top:6px} .atp-t th{text-align:left;font-weight:600;color:var(--text-muted);padding:2px 3px}
      .atp-t td{padding:2px 3px;white-space:nowrap} .atp-iv{font-weight:700;padding-top:6px!important;border-bottom:1px solid var(--border)}
      .atp-r{cursor:pointer} .atp-r:hover td{background:var(--surface-2)} .atp-r.on td{background:var(--accent-soft)}
      .atp-note{margin-top:8px;font-size:11px;line-height:1.35}`;
    document.head.appendChild(st);
    sec.addEventListener('click', async e => {
      const id = e.target.id;
      if (id === 'atp-opt') return findBest();
      if (id === 'atp-pin') { const c = current(); if (c) return savePin({...c, notify: !!(PINS[CH.ticker] && PINS[CH.ticker].notify)}); }
      if (id === 'atp-unpin') { if (confirm(`${CH.ticker} sabit ayarı kaldırılsın mı? (bildirimi de kapanır)`)) return savePin(null); return; }
      if (id === 'atp-apply-best') { e.preventDefault(); const b = BEST.best; return apply(b.iv, b.m, b.n, b.nv); }
      const r = e.target.closest('.atp-r');
      if (r) { const [iv, m, n, nv] = r.dataset.a.split(','); apply(iv, +m, +n, nv === '1'); }
    });
    sec.addEventListener('change', e => {
      if (e.target.id === 'atp-notify') savePin({...PINS[CH.ticker], notify: e.target.checked});
    });
    // periyot ya da AlphaTrend ayarı elle değişince "Ekrandaki" satırı güncellensin
    document.getElementById('ch-interval').addEventListener('click', () => setTimeout(render, 0));
    document.getElementById('ind-dlg')?.addEventListener('close', () => setTimeout(render, 0));
  }

  async function opened(t) {
    if (!OPT || OPT.symbol !== t) OPT = null;
    if (!BEST || BEST.symbol !== t) BEST = null;
    render();
    if (CH.ticker !== t) return;
    if (autoBest && autoBest.sym === t) {  // AlphaTrend açık, saklı en iyi ayar yok: hesapla, gelince uygula
      const want = autoBest;
      const box = document.getElementById('atp-body');
      box?.insertAdjacentHTML('afterbegin', '<div class="atp-row muted" id="atp-auto">⏳ En iyi ayar hesaplanıyor (448 ayar)…</div>');
      try {
        const r = await get('/api/at-best?ensure=1&s=' + encodeURIComponent(t));
        // bu arada başka hisse açıldı ya da periyot/ayar elle değiştirildiyse dokunma
        if (CH.ticker !== t || autoBest !== want || CH.interval !== want.iv || applied) return;
        autoBest = null; BEST = r;
        if (r.best && IV2CH[r.best.iv]) apply(r.best.iv, r.best.m, r.best.n, r.best.nv);
        else render();
      } catch (e) { if (CH.ticker === t) { autoBest = null; render(); } }
      return;
    }
    if (!PINS[t] && !(BEST && BEST.symbol === t)) {  // sabit yoksa saklı en iyi ayarı göster (hesaplamaz; hesap için 🔍)
      try { const r = await get('/api/at-best?cached=1&s=' + encodeURIComponent(t)); if (CH.ticker === t) { BEST = r; render(); } } catch (e) { /* yok */ }
    }
  }

  const ready = get('/api/at-pins').then(d => { PINS = d.pins; SYNC = d.sync; }).catch(() => {});
  return {prepare, opened, mount, ready};
})();

// chartOpen'ı sar: açmadan önce pin ayarını uygula, açtıktan sonra paneli güncelle
const _chartOpenOrig = chartOpen;
chartOpen = async function (t) {
  ATP.mount();
  await ATP.ready;
  await ATP.prepare(t);
  await _chartOpenOrig(t);
  ATP.opened(t);
};
