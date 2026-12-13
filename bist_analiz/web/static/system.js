// ★ BIST sistemleri: günlük (G), teyitli AlphaTrend (1s), dip dönüşü (1s). Hesap sunucuda (bist_analiz/core/system.py, live.py);
// grafik yalnızca çizer. Sadece likit 200 hissede ve sistemin periyodunda sinyal gösterir.
/* global CH, $, esc, fmtNum, fmtPct, fmtTime, LightweightCharts, renderChart, chartOpen, api */

// Sistemler ve çalıştıkları periyot. 1 saatlikte iki sistem var: hangisinin çizileceği yan panelden seçilir.
const SYS_TF = {daily: 'D', at1h: '1h', dip1h: '1h'};
const SYS_LABEL = {daily: '★ Günlük sistem (MACD + ADX + CMF)', at1h: '◆ Teyitli AlphaTrend (1s)', dip1h: '◇ Dip Dönüşü + AlphaTrend (1s)'};
const SYS_NOTE = {daily: 'son testi geçti', at1h: 'son testi geçti', dip1h: 'doğrulanmadı · izlemede'};
const SYS_ORDER = ['at1h'];  // yalnız ◆ Teyitli AlphaTrend (1s) kullanılıyor
const sysFor = iv => iv === '1h' ? 'at1h' : null;
const SYS_BY_TF = new Proxy({}, {get: (_, iv) => sysFor(iv)});

const Sys = (() => {
  const cache = new Map(), loading = new Map();
  let data = null;
  const pct = v => v == null ? '—' : `<span class="${v >= 0 ? 'up' : 'down'}">${v >= 0 ? '+' : ''}${fmtPct(v, 1).replace('-%', '−%')}</span>`;
  const WHY = {stop: 'Zarar-kes / iz süren stop', hedef: 'Kâr-al hedefi', sinyal: 'Çıkış sinyali', 'süre': 'Süre doldu', 'açık': 'Açık'};
  const days = t => typeof t.entry_date === 'number' ? ((t.exit_date - t.entry_date) / 86400).toFixed(1) + ' gün'
                                                      : `${t.j - t.i} gün`;

  function load(t, id) {
    const k = t + '|' + id;
    if (cache.has(k)) return Promise.resolve(cache.get(k));
    if (loading.has(k)) return loading.get(k);
    const p = api(`/api/system/${t}?id=${id}`).then(j => { cache.set(k, j); loading.delete(k); return j; })
      .catch(e => { loading.delete(k); throw e; });
    loading.set(k, p);
    return p;
  }

  function banner(html, kind = 'warn') {
    const b = $('#sys-banner');
    b.className = 'sys-banner ' + kind; b.innerHTML = html; b.classList.toggle('hidden', !html);
  }

  function draw(chart, ps) {
    $('#sys-side').classList.remove('hidden');
    const id = SYS_BY_TF[CH.interval];
    if (!id) {
      banner('◆ Teyitli AlphaTrend sistemi <b>1 saatlik (1s)</b> grafikte çalışır.');
      data = null; renderSide(null, '1s grafiğe geçin.');
      return;
    }
    const k = CH.ticker + '|' + id;
    if (!cache.has(k)) {
      banner(`${SYS_LABEL[id]} hesaplanıyor…`, 'info');
      load(CH.ticker, id).then(() => SYS_BY_TF[CH.interval] === id && renderChart())
        .catch(e => banner('⚠ Sistem hesaplanamadı: ' + esc(e.message)));
      return;
    }
    data = cache.get(k);
    if (!data.liquid) {
      banner(`⚠ <b>${esc(CH.ticker)}</b> likit 200 hisse listesinde değil (liste: ${esc(data.liquid_date || '?')}). ` +
        'Sistemler yalnızca likit hisseler için test edildi; bu hissede sinyal gösterilmez.', 'danger');
      renderSide(data, 'Bu hisse sistemin kapsamı dışında.');
      return;
    }
    if (data.error) { banner('⚠ ' + esc(data.error)); renderSide(data); return; }
    banner(data.data_warning ? '⚠ ' + esc(data.data_warning) : '');
    const byTime = new Map(CH.bars.map((b, i) => [b.time, i]));
    const seg = (pts, color, style, w) => chart.addLineSeries({color, lineWidth: w, lineStyle: style, priceLineVisible: false,
      lastValueVisible: false, crosshairMarkerVisible: false}).setData(pts);
    const icon = '◆';
    for (const t of data.trades) {
      const win = t.ret > 0;
      // sistem işlemi: dolu etiket + simge, mumdan biraz uzakta (standart AL/SAT ile çakışmasın)
      CH.signals.push({time: t.entry_date, price: CH.bars[byTime.get(t.entry_date)]?.low ?? t.entry, buy: true,
                       text: `${icon} GİR`, fill: '#0a8f3c', size: 15, offset: 30});
      if (!t.open) {
        const label = `${icon} ÇIK ${t.ret >= 0 ? '+' : '−'}%${Math.abs(t.ret * 100).toFixed(1)}`;
        CH.signals.push({time: t.exit_date, price: CH.bars[byTime.get(t.exit_date)]?.high ?? t.exit, buy: false, text: label,
                         fill: win ? '#0a8f3c' : '#c62828', size: 14, offset: 30});
      }
      // her işlemin stop ve hedef çizgisi ayrı seri (işlemler birbirine bağlanmasın)
      const stopPts = t.stop_dates.map((dt, i) => ({time: dt, value: t.stop_path[i]})).filter(p => p.value != null && byTime.has(p.time));
      if (stopPts.length) seg(stopPts, '#e65100', LightweightCharts.LineStyle.Dashed, 1.5);
      if (t.target != null) seg(t.stop_dates.filter(dt => byTime.has(dt)).map(dt => ({time: dt, value: t.target})), '#0a8f3c', LightweightCharts.LineStyle.Dotted, 1);
    }
    const op = data.today.open;
    if (op) {
      if (op.stop_now != null) ps.createPriceLine({price: op.stop_now, color: '#e65100', lineWidth: 2, lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: true, title: 'STOP'});
      if (op.target != null) ps.createPriceLine({price: op.target, color: '#0a8f3c', lineWidth: 2, lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: true, title: 'HEDEF'});
      ps.createPriceLine({price: op.entry, color: '#1565c0', lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dotted, axisLabelVisible: true, title: 'GİRİŞ'});
    }
    renderSide(data);
  }

  function renderSide(d, note = '') {
    const box = $('#sys-box');
    $('#sys-title').textContent = d ? d.system.name : '◆ Teyitli AlphaTrend (1s)';
    // 1 saatlikte iki sistem: seçici
    const sel = CH.interval === '1h' && SYS_ORDER.length > 1 ? `<select id="sys-pick" style="width:100%;margin-bottom:8px">${SYS_ORDER.filter(k => SYS_TF[k] === '1h')
      .map(k => `<option value="${k}" ${sysFor('1h') === k ? 'selected' : ''}>${esc(SYS_LABEL[k])} — ${SYS_NOTE[k]}</option>`).join('')}</select>` : '';
    if (!d) { box.innerHTML = sel + `<div class="muted">${note}</div>`; bindPick(); return; }
    const s = d.system, st = d.stats, op = d.today?.open, r = s.research || {};
    let h = sel;
    if (note) h += `<div class="sys-status bad">${note}</div>`;
    else if (op) {
      const cur = d.last_close / op.entry - 1;
      h += `<div class="sys-status open"><b>AÇIK İŞLEM</b> · giriş ${esc(fmtTime(op.entry_date))} @ ${fmtNum(op.entry)}<br>
        Şu an ${pct(cur)} · ${op.stop_now != null ? `Stop <b>${fmtNum(op.stop_now)}</b>` : 'Çıkış: <b>AlphaTrend SAT</b>'}${op.target != null ? ` · Hedef <b>${fmtNum(op.target)}</b>` : ''}</div>`;
    } else if (d.today?.entry_signal) {
      h += `<div class="sys-status go"><b>GİR SİNYALİ</b> (${esc(fmtTime(d.last_date))} kapanışı) · fiyat ${fmtNum(d.last_close)}</div>`;
    } else if (d.today) h += `<div class="sys-status idle">Son mumda giriş şartları oluşmadı</div>`;
    if (d.today?.checks) h += '<div class="sys-checks">' + d.today.checks.map(c => `<div>${c.ok ? '<span class="up">✓</span>' : '<span class="down">✗</span>'} ${esc(c.rule)}</div>`).join('') + '</div>';
    if (st) h += `<div class="si-row"><span>Bu hissede</span><b>${st.n} işlem · kazanan ${fmtPct(st.win, 0)}</b></div>
      <div class="si-row"><span>İşlem başı ort. / medyan</span><b>${pct(st.avg)} / ${pct(st.med)}</b></div>`;
    const ft = r['SON TEST'];
    if (ft) h += `<div class="si-row"><span>Araştırma son testi</span><b>yıllık ${pct(ft.p10.cagr)} · DD −${fmtPct(Math.abs(ft.p10.maxdd), 0)}</b></div>`;
    h += `<div class="sys-legend"><span class="lg-solid">◆ GİR</span> sistem işlemi · <span class="lg-outline">BUY</span> standart AlphaTrend sinyali</div>
      <button class="btn" id="sys-bt" style="width:100%;margin-top:8px">Sistem backtest · tüm işlemler</button>
      <details class="sys-rules"><summary>Kurallar</summary><b>Giriş (hepsi):</b><ul>${s.entry_rules.map(x => `<li>${esc(x)}</li>`).join('')}</ul>
      <b>Çıkış:</b> ${esc(s.exit_rules)}<br><span class="muted">${esc(s.description || '')}</span></details>`;
    box.innerHTML = h;
    $('#sys-bt')?.addEventListener('click', openBacktest);
    bindPick();
  }
  function bindPick() {
    $('#sys-pick')?.addEventListener('change', e => { localStorage.setItem('sys-1h', e.target.value); renderChart(); });
  }

  const PERIOD_LABEL = {
    daily: {'Keşif': 'Keşif 2022–2024/6', 'Doğrulama': 'Doğrulama 2024/7–2025/6', 'SON TEST': '<b>Son test 2025/7–2026/12</b>'},
    short: {'Keşif': 'Keşif 2025/1–2025/8', 'Doğrulama': 'Doğrulama 2025/9–2026/2', 'SON TEST': '<b>Son test 2026/3–2026/12</b>'},
    at1h: {'Keşif': 'Keşif 2025/1–2025/8', 'Doğrulama': 'Doğrulama 2025/9–2026/2', 'SON TEST': '<b>Son test 2026/3–2026/12</b>'},
    dip1h: {'Keşif': 'Keşif 2025/1–2025/8', 'Doğrulama': 'Doğrulama 2025/9–2026/2', 'SON TEST': '<b>Son test 2026/3–2026/12</b>'},
  };

  function openBacktest() {
    if (!data) return;
    const START = 100000, sid = data.system.id;
    let cap = START;
    const rows = data.trades.map((t, k) => {
      const pl = t.open ? 0 : cap * t.ret; if (!t.open) cap += pl;
      return `<tr class="trade" data-in="${t.entry_date}" data-out="${t.exit_date}"><td>${k + 1}</td><td class="l">${fmtTime(t.entry_date)}</td><td>${fmtNum(t.entry)}</td>
        <td class="l">${t.open ? '<b>açık</b>' : fmtTime(t.exit_date)}</td><td>${t.open ? fmtNum(data.last_close) : fmtNum(t.exit)}</td>
        <td>${days(t)}</td><td class="l">${WHY[t.why] || t.why}</td><td>${t.open ? pct(data.last_close / t.entry - 1) : pct(t.ret)}</td>
        <td class="${pl >= 0 ? 'up' : 'down'}">${t.open ? '—' : (pl >= 0 ? '+' : '−') + fmtNum(Math.abs(pl), 0) + ' ₺'}</td><td>${fmtNum(cap, 0)} ₺</td></tr>`;
    }).join('');
    const st = data.stats, r = data.system.research || {};
    const tile = (k, v) => `<div class="bt-tile"><div class="k">${k}</div><div class="v">${v}</div></div>`;
    $('#sys-dlg-body').innerHTML = `
      <div class="bt-tiles">${tile('Kapanan işlem', st.n)}${tile('Kazanan', fmtPct(st.win, 0))}${tile('İşlem başı ort.', pct(st.avg))}
        ${tile('Medyan', pct(st.med))}${tile('Kâr faktörü', st.pf >= 9.9 ? '∞' : fmtNum(st.pf, 2))}${tile('100.000 ₺ →', fmtNum(cap, 0) + ' ₺')}</div>
      ${Object.keys(r).length ? `<div class="sub" style="margin:12px 0 4px"><b>Araştırma sonuçları</b> — zaman içinde likit 200 hisse, aynı anda en çok 10 pozisyon, eşit ağırlık</div>
        <table class="bt-table"><thead><tr><th class="l">Dönem</th><th>İşlem</th><th>Kazanan</th><th>İşlem başı ort.</th><th>Medyan</th><th>Portföy yıllık</th><th>Maks. düşüş</th><th>BIST 100</th></tr></thead><tbody>
        ${Object.entries(r).map(([k, v]) => `<tr><td class="l">${PERIOD_LABEL[sid][k] || k}</td>
          <td>${v.trades.n}</td><td>${fmtPct(v.trades.win, 0)}</td><td>${pct(v.trades.avg)}</td><td>${pct(v.trades.med)}</td>
          <td>${pct(v.p10.cagr)}</td><td class="down">−${fmtPct(Math.abs(v.p10.maxdd), 0)}</td><td>${pct(v.bist100)}</td></tr>`).join('')}</tbody></table>
        <div class="muted" style="font-size:11px">Tek hissede işlem sayısı az olduğundan sonuçlar hisseden hisseye çok değişir; sistem 200 hisse birlikte izlenerek test edildi.</div>` : ''}
      <div class="sub" style="margin:12px 0 4px"><b>${esc(data.ticker)} işlemleri</b></div>
      <table class="bt-table"><thead><tr><th>#</th><th class="l">Giriş</th><th>Giriş ₺</th><th class="l">Çıkış</th><th>Çıkış ₺</th><th>Süre</th>
        <th class="l">Neden</th><th>Getiri</th><th>Kâr/zarar</th><th>Sermaye</th></tr></thead><tbody>${rows || '<tr><td colspan="10" class="l muted">Bu hissede işlem yok</td></tr>'}</tbody></table>
      <div class="muted" style="font-size:11px;margin-top:8px">İşlem mum kapanış fiyatından, %0,3 maliyet dahil. İşleme tıklayınca grafikte gösterilir. Yatırım tavsiyesi değildir.</div>`;
    $('#sys-dlg-title').textContent = `${data.system.name} · ${data.ticker}`;
    $('#sys-dlg').showModal();
  }

  $('#sys-dlg-body').addEventListener('click', e => {
    const tr = e.target.closest('tr.trade'); if (!tr) return;
    $('#sys-dlg').close();
    const num = typeof CH.bars[0]?.time === 'number', conv = v => num ? +v : v;
    const b = CH.bars, i0 = b.findIndex(x => x.time >= conv(tr.dataset.in)), i1 = b.findIndex(x => x.time >= conv(tr.dataset.out));
    const end = i1 < 0 ? b.length - 1 : i1, pad = Math.max(15, Math.round((end - i0) * 0.4));
    CH.main.timeScale().setVisibleLogicalRange({from: i0 - pad, to: end + pad});
  });
  $('#sys-dlg-close').addEventListener('click', () => $('#sys-dlg').close());

  // ---- sistemin çalıştığı hisseler (likit 200) ----
  let listSid = null;
  async function openList(sid) {
    const dlg = $('#sys-dlg');
    listSid = SYS_ORDER.includes(sid) ? sid : 'at1h';
    $('#sys-dlg-title').textContent = 'Sistemlerin çalıştığı hisseler (likit 200)';
    $('#sys-dlg-body').innerHTML = '<div class="muted">Yükleniyor…</div>';
    dlg.showModal();
    let u, st;
    try { [u, st] = await Promise.all([api('/api/liquid'), api('/api/scan').catch(() => null)]); }
    catch (e) { $('#sys-dlg-body').innerHTML = `<div class="muted">Liste alınamadı. Program eski sürümle çalışıyor olabilir: programı kapatıp yeniden açın. (${esc(e.message)})</div>`; return; }
    const r = st?.result?.[listSid], sig = new Map((r?.signals || []).map(x => [x.ticker, x])), open = new Map((r?.open || []).map(x => [x.ticker, x]));
    const rank = t => sig.has(t.ticker) ? 0 : open.has(t.ticker) ? 1 : 2;
    const rows = [...u.tickers].sort((a, b) => rank(a) - rank(b) || a.ticker.localeCompare(b.ticker, 'tr'));
    const pc = v => `<span class="${v >= 0 ? 'up' : 'down'}">${v >= 0 ? '+' : '−'}%${Math.abs(v * 100).toFixed(1).replace('.', ',')}</span>`;
    const tag = t => sig.has(t) ? '<span class="ls-tag go">GİR</span>' : open.has(t) ? `<span class="ls-tag op">Açık ${pc(open.get(t).ret)}</span>` : '';
    $('#sys-dlg-body').innerHTML = `
      <div class="ls-top">${SYS_ORDER.length > 1 ? `<select id="ls-sys">${SYS_ORDER.map(k => `<option value="${k}" ${k === listSid ? 'selected' : ''}>${esc(SYS_LABEL[k])}</option>`).join('')}</select>` : `<b>${esc(SYS_LABEL[listSid])}</b>`}
        <input id="ls-q" placeholder="Ara… (kod ya da ad)" autocomplete="off">
        <span class="muted">${u.tickers.length} hisse · likitlik ${esc(u.date || '?')}${r ? ` · tarama ${esc((r.time || '').replace('T', ' '))}` : ' · tarama yok'}</span></div>
      <div class="ls-grid">${rows.map(t => `<div class="ls-row${t.ticker === CH.ticker ? ' cur' : ''}" data-t="${t.ticker}" data-q="${esc((t.ticker + ' ' + t.name).toLocaleLowerCase('tr'))}">
        <b>${t.ticker}</b><span class="muted">${esc(t.name)}</span>${tag(t.ticker)}</div>`).join('')}</div>
      <div class="muted" style="font-size:12px;margin-top:8px">GİR / Açık etiketleri seçili sistemin son taramasından. Tıklayınca hisse sistemin periyodunda (${SYS_TF[listSid] === 'D' ? 'Günlük' : '1 saat'}) açılır. Yatırım tavsiyesi değildir.</div>`;
    $('#ls-sys')?.addEventListener('change', e => openList(e.target.value));
    const q = $('#ls-q'); q.focus();
    q.addEventListener('input', () => { const v = q.value.trim().toLocaleLowerCase('tr');
      document.querySelectorAll('.ls-row').forEach(x => x.style.display = !v || x.dataset.q.includes(v) ? '' : 'none'); });
    q.addEventListener('keydown', e => { if (e.key === 'Enter') { const f = [...document.querySelectorAll('.ls-row')].find(x => x.style.display !== 'none'); f?.click(); } });
  }
  $('#sys-dlg-body').addEventListener('click', e => {
    const row = e.target.closest('.ls-row'); if (!row) return;
    $('#sys-dlg').close();
    const tf = SYS_TF[listSid];
    if (SYS_TF[listSid] === '1h') localStorage.setItem('sys-1h', listSid);
    if (CH.interval !== tf) { CH.interval = tf; document.querySelectorAll('#ch-interval button').forEach(x => x.classList.toggle('on', x.dataset.v === tf)); }
    chartOpen(row.dataset.t);
  });

  function hide() { banner('★ Sistem işlemleri gizli — üstteki <b>★ Sistem</b> düğmesiyle açın.', 'info'); $('#sys-side').classList.add('hidden'); }
  return {draw, load, hide, openBacktest, openList};
})();
window.Sys = Sys;
$('#sys-list')?.addEventListener('click', () => Sys.openList('at1h'));
$('#sys-toggle')?.addEventListener('click', () => {
  CH.ind.sys = !CH.ind.sys; localStorage.setItem('ch-ind', JSON.stringify(CH.ind));
  if (typeof renderIndMenu === 'function') renderIndMenu();
  CH.raw.length && renderChart();
});

// ---------- 📡 Sistem tarayıcı: likit 200'de güncel GİR sinyalleri ve açık işlemler (üç sistem) ----------
const Scan = (() => {
  let poll = null;
  const pc = v => v == null ? '—' : `<span class="${v >= 0 ? 'up' : 'down'}">${v >= 0 ? '+' : '−'}%${Math.abs(v * 100).toFixed(1)}</span>`;

  function section(sid, o) {
    if (!o) return `<div class="scan-sys">${SYS_LABEL[sid]}</div><div class="muted" style="font-size:12px">Henüz taranmadı</div>`;
    let h = `<div class="scan-sys">${SYS_LABEL[sid]} <span class="muted">· ${esc((o.time || '').replace('T', ' '))}</span></div>`;
    h += `<div class="scan-h">GİR sinyali (${o.signals.length})</div>`;
    h += o.signals.length ? o.signals.map(x => `<div class="scan-row go" data-t="${x.ticker}" data-s="${sid}"><b>${x.ticker}</b><span>${fmtNum(x.close)}</span><span>${esc(fmtTime(x.date))}</span></div>`).join('')
      : '<div class="muted" style="font-size:12px">Son mumda sinyal yok</div>';
    h += `<div class="scan-h">Açık işlemler (${o.open.length})</div>`;
    h += o.open.map(x => `<div class="scan-row" data-t="${x.ticker}" data-s="${sid}" title="Giriş ${esc(fmtTime(x.entry_date))} @ ${fmtNum(x.entry)} · stop ${fmtNum(x.stop)}">
      <b>${x.ticker}</b><span>${pc(x.ret)}</span><span class="muted">${x.to_stop == null ? "SAT bekle" : "stop " + pc(-x.to_stop)}</span></div>`).join('') || '<div class="muted" style="font-size:12px">Yok</div>';
    if (!o.signals.length && !o.open.length && o.recent?.length) {
      h += `<div class="scan-h">Son kapanan işlemler</div>` + o.recent.slice(0, 5).map(x => `<div class="scan-row" data-t="${x.ticker}" data-s="${sid}">
        <b>${x.ticker}</b><span class="muted">${esc(fmtTime(x.entry_date))}</span><span>${pc(x.ret)}</span></div>`).join('');
    }
    return h;
  }

  function render(st) {
    const box = $('#scan-box'), r = st.result;
    let h = '';
    if (st.running) h += `<div class="muted">Taranıyor ${st.done}/${st.total} · ${esc(st.last)}</div><div class="progress"><i style="width:${st.total ? st.done / st.total * 100 : 3}%"></i></div>`;
    if (!r) { box.innerHTML = h + (st.running ? '' : '<div class="muted">Henüz tarama yapılmadı.</div>'); return; }
    for (const sid of SYS_ORDER) h += section(sid, r[sid]);
    box.innerHTML = h;
  }

  // ---- bildirim: yeni GİR sinyali gelince Windows bildirimi + ses ----
  const SEEN = 'scan-seen';
  const notifyOn = () => localStorage.getItem('scan-notify') === '1' && 'Notification' in window && Notification.permission === 'granted';
  function beep() {
    try { const a = new AudioContext(), o = a.createOscillator(), g = a.createGain(); o.connect(g); g.connect(a.destination);
      o.frequency.value = 880; g.gain.value = 0.15; o.start(); o.stop(a.currentTime + 0.35); } catch (e) { /* ses yok */ }
  }
  function checkNew(r) {
    if (!r) return;
    const seen = new Set(JSON.parse(localStorage.getItem(SEEN) || '[]'));
    const fresh = [];
    for (const sid of SYS_ORDER) for (const x of r[sid]?.signals || []) {
      const k = `${sid}:${x.ticker}@${x.date}`;
      if (!seen.has(k)) { fresh.push({...x, sid}); seen.add(k); }
    }
    if (!fresh.length) return;
    localStorage.setItem(SEEN, JSON.stringify([...seen].slice(-1000)));
    if (notifyOn()) {
      const n = new Notification('BIST Sistem: GİR sinyali', {body: fresh.map(x => `${SYS_LABEL[x.sid].split(' ')[0]} ${x.ticker} · ${fmtNum(x.close)}`).join(', '), tag: 'bist-scan'});
      n.onclick = () => { window.focus(); openRow(fresh[0].ticker, fresh[0].sid); };
      beep();
    }
    document.title = `(${fresh.length}) GİR · ` + document.title.replace(/^[(][0-9]+[)] GİR · /, '');
  }
  function renderNotify() {
    const b = $('#notify-btn'); if (!b) return;
    const on = notifyOn();
    b.textContent = on ? '🔔 Bildirim açık' : '🔕 Bildirim kapalı';
    b.classList.toggle('on', on);
  }
  $('#notify-btn')?.addEventListener('click', async () => {
    if (!('Notification' in window)) { alert('Tarayıcı bildirim desteklemiyor.'); return; }
    if (localStorage.getItem('scan-notify') === '1' && Notification.permission === 'granted') localStorage.setItem('scan-notify', '0');
    else if ((await Notification.requestPermission()) === 'granted') localStorage.setItem('scan-notify', '1');
    renderNotify();
  });

  function openRow(t, sid) {
    const tf = SYS_TF[sid];
    if (tf === '1h') localStorage.setItem('sys-1h', sid);
    if (tf && CH.interval !== tf) {
      CH.interval = tf;
      document.querySelectorAll('#ch-interval button').forEach(x => x.classList.toggle('on', x.dataset.v === tf));
    }
    chartOpen(t);
  }

  async function refresh() {
    let st;
    try { st = await api('/api/scan'); } catch (e) { poll = setTimeout(refresh, 60000); return; }
    render(st);
    $('#scan-btn').textContent = st.running ? 'Taranıyor…' : 'Tara';
    if (!st.running) checkNew(st.result);
    clearTimeout(poll); poll = setTimeout(refresh, st.running ? 2000 : 60000);  // açık sayfada dakikada bir yoklar
  }
  $('#scan-btn').addEventListener('click', async () => {
    await fetch('/api/scan', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'}); refresh();
  });
  $('#scan-box').addEventListener('click', e => { const r = e.target.closest('[data-t]'); if (r) openRow(r.dataset.t, r.dataset.s); });
  renderNotify();
  refresh();
  return {refresh};
})();
