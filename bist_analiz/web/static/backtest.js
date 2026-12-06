// AlphaTrend backtest ve parametre optimizasyonu.
// Strateji: AL sinyalinde al, SAT sinyalinde sat (isteğe bağlı açığa satış). İşlem sinyal mumunun kapanışında.
/* global CH, $, esc, css, fmtNum, fmtPct, isIntra, ensureIntraday, buildBars, renderChart, renderIndMenu, P, INTERVAL_NAME */

const BT = (() => {
  // ---------- hızlı çekirdek: periyoda bağlı kısımlar bir kez hesaplanır ----------
  function prepare(bars, period, noVolume) {
    const n = bars.length, h = bars.map(b => b.high), l = bars.map(b => b.low), c = bars.map(b => b.close);
    const atr = new Array(n).fill(null);
    let trSum = 0;
    for (let i = 1; i < n; i++) {  // ta.tr ilk mumda na; ATR = SMA(TR, period)
      trSum += Math.max(h[i] - l[i], Math.abs(h[i] - c[i - 1]), Math.abs(l[i] - c[i - 1]));
      if (i > period) { const j = i - period; trSum -= Math.max(h[j] - l[j], Math.abs(h[j] - c[j - 1]), Math.abs(l[j] - c[j - 1])); }
      if (i >= period) atr[i] = trSum / period;
    }
    const up = new Array(n).fill(false);
    if (noVolume) {
      const r = rsiArr(c, period); for (let i = 0; i < n; i++) up[i] = r[i] != null && r[i] >= 50;
    } else {  // MFI(hlc3) kayan toplamlarla
      const tp = bars.map(b => (b.high + b.low + b.close) / 3);
      const pos = new Array(n).fill(0), neg = new Array(n).fill(0);
      for (let i = 1; i < n; i++) { const ch = tp[i] - tp[i - 1], mf = tp[i] * (bars[i].volume || 0); if (ch > 0) pos[i] = mf; else if (ch < 0) neg[i] = mf; }
      let sp = 0, sn = 0;
      for (let i = 1; i < n; i++) {
        sp += pos[i]; sn += neg[i];
        if (i > period) { sp -= pos[i - period]; sn -= neg[i - period]; }
        if (i >= period) up[i] = (sn === 0 ? 100 : 100 - 100 / (1 + sp / sn)) >= 50;
      }
    }
    return {h, l, c, atr, up};
  }
  function rsiArr(v, n) {
    const o = new Array(v.length).fill(null); let g = 0, l = 0;
    for (let i = 1; i < v.length; i++) { const d = v[i] - v[i - 1], u = Math.max(d, 0), w = Math.max(-d, 0);
      if (i <= n) { g += u; l += w; if (i === n) { g /= n; l /= n; o[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l); } }
      else { g = (g * (n - 1) + u) / n; l = (l * (n - 1) + w) / n; o[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l); } }
    return o;
  }
  // AlphaTrend + filtrelenmiş sinyaller (göstergedeki AL/SAT ile aynı kural)
  function signals(pre, coeff) {
    const {h, l, atr, up} = pre, n = h.length, at = new Array(n).fill(null);
    for (let i = 0; i < n; i++) {
      if (atr[i] == null) continue;
      const prev = at[i - 1] ?? 0, upT = l[i] - atr[i] * coeff, dnT = h[i] + atr[i] * coeff;
      at[i] = up[i] ? (upT < prev ? prev : upT) : (dnT > prev ? prev : dnT);
    }
    const sig = new Int8Array(n);  // 1 = AL, -1 = SAT
    // ham kesişimler: crossover/crossunder(AlphaTrend, AlphaTrend[2])
    let lastBuy = null, lastSell = null;  // i'den ÖNCEKİ son ham sinyal indeksi
    for (let i = 3; i < n; i++) {
      const a = at[i], b = at[i - 2], pa = at[i - 1], pb = at[i - 3];
      const ok = a != null && b != null && pa != null && pb != null;
      const buy = ok && a > b && pa <= pb, sell = ok && a < b && pa >= pb;
      // O1 = barssince(buy[1]): son ham AL k ise i - (k + 1); K1 = barssince(buy): bu mum dahil
      const O1 = lastBuy == null ? null : i - lastBuy - 1, O2 = lastSell == null ? null : i - lastSell - 1;
      const K1 = buy ? 0 : lastBuy == null ? null : i - lastBuy, K2 = sell ? 0 : lastSell == null ? null : i - lastSell;
      if (buy && O1 != null && K2 != null && O1 > K2) sig[i] = 1;
      if (sell && O2 != null && K1 != null && O2 > K1) sig[i] = -1;
      if (buy) lastBuy = i; if (sell) lastSell = i;
    }
    return {at, sig};
  }

  // ---------- backtest ----------
  // from..to aralığında çalışır; equity 1'den başlar. fee: tek yön komisyon oranı.
  function run(c, sig, {fee = 0.001, short = false, from = 0, to = c.length - 1, curve = false, years = null} = {}) {
    let eq = 1, pos = 0, entry = 0, entryI = 0, peak = 1, maxDD = 0, wins = 0, grossW = 0, grossL = 0;
    const trades = [], eqc = curve ? [] : null;
    const close = (i, reason) => {
      const r = pos > 0 ? c[i] / entry - 1 : (entry - c[i]) / entry;
      eq *= (1 + r) * (1 - fee);
      trades.push({side: pos, in: entryI, out: i, ret: (1 + r) * (1 - fee) ** 2 - 1, open: reason === 'open'});
      const tr = trades.at(-1).ret; if (tr > 0) { wins++; grossW += tr; } else grossL -= tr;
      pos = 0;
    };
    for (let i = from; i <= to; i++) {
      const s = sig[i];
      if (s === 1 && pos <= 0) { if (pos < 0) close(i); pos = 1; entry = c[i]; entryI = i; eq *= 1 - fee; }
      else if (s === -1 && pos >= 0) { if (pos > 0) close(i); if (short) { pos = -1; entry = c[i]; entryI = i; eq *= 1 - fee; } }
      const mtm = pos > 0 ? eq * c[i] / entry : pos < 0 ? eq * (1 + (entry - c[i]) / entry) : eq;
      if (mtm > peak) peak = mtm; maxDD = Math.max(maxDD, 1 - mtm / peak);
      if (curve) eqc.push(mtm);
    }
    if (pos !== 0) close(to, 'open');  // açık pozisyon son kapanıştan değerlenir
    const nT = trades.length;
    const cagr = years > 0 && eq > 0 ? eq ** (1 / years) - 1 : null;
    // alpha: al-tut'a göre yıllık fazla getiri ((1+strateji)/(1+al-tut))^(1/yıl) - 1
    const bhEq = c[to] / c[from], rel = eq / bhEq;
    const alpha = years > 0 && rel > 0 ? rel ** (1 / years) - 1 : rel - 1;
    // işlem başına getiri (geometrik): 10 işlemde %20 > 20 işlemde %30
    const perTrade = nT && eq > 0 ? eq ** (1 / nT) - 1 : 0;
    return {ret: eq - 1, cagr, alpha, perTrade, beat: eq > bhEq, trades: nT, winRate: nT ? wins / nT : 0, maxDD, pf: grossL ? grossW / grossL : (grossW ? Infinity : 0),
            bh: c[to] / c[from] - 1, list: trades, curve: eqc};
  }

  // Zaman dilimleri farklı uzunlukta veri kullandığı için yıllık getiri (CAGR) ile karşılaştırılır
  const score = (r, metric) => metric === 'eff' ? r.perTrade : metric === 'alpha' ? r.alpha : metric === 'pf' ? (isFinite(r.pf) ? r.pf : 99)
    : metric === 'calmar' ? (r.cagr ?? r.ret) / Math.max(r.maxDD, 0.01) : (r.cagr ?? r.ret);
  const BEAT_REQ = new Set(['eff', 'alpha']);  // bu ölçütlerde al-tut'u geçmek şart
  const tsec = t => typeof t === 'number' ? t : Date.parse(t) / 1000;
  const yearsOf = (bars, a, b) => Math.max(1 / 365, (tsec(bars[b].time) - tsec(bars[a].time)) / (365.25 * 86400));

  // ---------- optimizasyon ----------
  function optimize(bars, o) {
    const n = bars.length, split = o.oos ? Math.floor(n * 0.7) : n - 1;
    const rows = [];
    for (let per = o.pMin; per <= o.pMax; per += o.pStep) {
      const pre = prepare(bars, per, o.noVolume);
      for (let k = Math.round(o.cMin * 100); k <= Math.round(o.cMax * 100) + 1e-9; k += Math.round(o.cStep * 100)) {
        const coeff = k / 100, {sig} = signals(pre, coeff);
        const ins = run(pre.c, sig, {fee: o.fee, short: o.short, from: 0, to: split, years: yearsOf(bars, 0, split)});
        if (ins.trades < o.minTrades) continue;
        const oos = o.oos ? run(pre.c, sig, {fee: o.fee, short: o.short, from: split, to: n - 1, years: yearsOf(bars, split, n - 1)}) : null;
        rows.push({coeff, period: per, ins, oos, s: score(ins, o.metric)});
      }
    }
    rows.sort((a, b) => b.s - a.s);
    // "al-tut'u geç" ölçütünde sadece al-tut'tan fazla kazandıran ayarlar aday olur
    if (BEAT_REQ.has(o.metric)) { const win = rows.filter(r => r.ins.beat); return {rows: win.length ? win : rows, split, none: !win.length}; }
    return {rows, split};
  }

  // ---------- arayüz ----------
  const TF_ALL = ['1h', '2h', '3h', '4h', 'D', 'W'];
  let last = null;

  function barsFor(interval) {
    const keep = CH.interval; CH.interval = interval;
    const b = buildBars(); CH.interval = keep; return b;
  }

  function open() {
    const p = P('at'), dlg = $('#bt-dlg');
    $('#bt-title').textContent = `AlphaTrend backtest · ${CH.ticker}`;
    $('#bt-cur').textContent = `Mevcut ayar: çarpan ${p.coeff}, periyot ${p.period} · ${INTERVAL_NAME[CH.interval]}`;
    dlg.querySelectorAll('[name=tf]').forEach(x => x.checked = x.value === CH.interval);
    $('#bt-out').innerHTML = '<div class="muted">"Mevcut ayarı test et" ya da "En iyi ayarı bul" düğmesine basın.</div>';
    dlg.showModal();
  }

  function opts() {
    const f = $('#bt-form'), num = (k, d) => { const v = parseFloat(f[k].value); return Number.isFinite(v) ? v : d; };
    return {
      fee: num('fee', 0.1) / 100, short: f.short.checked, oos: f.oos.checked, metric: f.metric.value,
      cMin: num('cMin', 0.5), cMax: num('cMax', 3), cStep: Math.max(0.05, num('cStep', 0.1)),
      pMin: Math.max(2, Math.round(num('pMin', 5))), pMax: Math.round(num('pMax', 40)), pStep: Math.max(1, Math.round(num('pStep', 1))),
      minTrades: Math.max(1, Math.round(num('minTrades', 3))), noVolume: P('at').noVolume,
      tfs: [...f.querySelectorAll('[name=tf]:checked')].map(x => x.value),
    };
  }

  const pct = v => v == null ? '—' : `<span class="${v >= 0 ? 'up' : 'down'}">${v >= 0 ? '+' : ''}${fmtPct(v, 1).replace('-%', '−%')}</span>`;

  function testCurrent() {
    const o = opts(), p = P('at'), bars = CH.bars;
    const pre = prepare(bars, p.period, p.noVolume), {sig} = signals(pre, p.coeff);
    const r = run(pre.c, sig, {fee: o.fee, short: o.short, curve: true});
    last = {tf: CH.interval, bars, coeff: p.coeff, period: p.period, r};
    $('#bt-out').innerHTML = summary(r, `${INTERVAL_NAME[CH.interval]} · çarpan ${p.coeff} · periyot ${p.period} · tüm veri`)
      + '<div id="bt-curve"></div>' + tradeTable(r, bars, 'Tüm işlemler');
    curveChart(r.curve, bars, pre.c);
  }

  async function findBest() {
    const o = opts();
    if (!o.tfs.length) { $('#bt-out').innerHTML = '<div class="warn">En az bir zaman dilimi seçin.</div>'; return; }
    const combos = (Math.floor((o.pMax - o.pMin) / o.pStep) + 1) * (Math.floor((o.cMax - o.cMin) / o.cStep + 1e-9) + 1);
    $('#bt-out').innerHTML = `<div class="muted">Hesaplanıyor… ${o.tfs.length} zaman dilimi × ${combos} kombinasyon</div>`;
    await new Promise(r => setTimeout(r, 30));
    const all = [];
    for (const tf of o.tfs) {
      if (/h$/.test(tf) && !(await ensureIntraday(CH.ticker))) continue;
      const bars = barsFor(tf);
      if (bars.length < 100) continue;
      const {rows, split} = optimize(bars, o);
      rows.slice(0, 15).forEach(r => all.push({...r, tf, bars, split}));
      await new Promise(r => setTimeout(r, 0));
    }
    all.sort((a, b) => b.s - a.s);
    const noneBeat = BEAT_REQ.has(o.metric) && all.length && !all.some(r => r.ins.beat);
    if (BEAT_REQ.has(o.metric) && !noneBeat) for (let k = all.length - 1; k >= 0; k--) if (!all[k].ins.beat) all.splice(k, 1);
    if (!all.length) { $('#bt-out').innerHTML = '<div class="warn">Yeterli işlem üreten kombinasyon bulunamadı. Aralığı genişletin veya en az işlem sayısını düşürün.</div>'; return; }
    const top = all.slice(0, 12);
    const best = top[0];
    const metricName = {eff: "al-tut'u geçenler içinde işlem başına en verimli", alpha: "al-tut'u en çok geçen", ret: 'yıllık getiri', pf: 'kâr faktörü', calmar: 'yıllık getiri / maks. düşüş'}[o.metric];
    let h = `<div class="bt-best">En iyi (${o.oos ? 'ilk %70 veride ' : ''}${metricName}): <b>${INTERVAL_NAME[best.tf]} · çarpan ${best.coeff} · periyot ${best.period}</b>
      <button class="btn primary" data-apply="0">Bu ayarı uygula</button></div>`;
    if (noneBeat) h = `<div class="warn">⚠ Taranan ${o.tfs.length > 1 ? 'zaman dilimlerinin ve ' : ''}ayarların hiçbiri ${o.oos ? 'ilk %70 veride ' : ''}al-tut'u geçemedi. Aşağıda al-tut'a en çok yaklaşanlar listelendi; bu hissede AlphaTrend al-tut'tan iyi sonuç vermemiş.</div>` + h;
    else if (!best.ins.beat) h += `<div class="warn">ℹ Bu ayar aynı dönemde al-tut'un gerisinde kaldı (${pct(best.ins.ret)} / ${pct(best.ins.bh)}). Sıralama ölçütünü "Al-tut'u en çok geçen" yapabilirsiniz.</div>`;
    else h += `<div class="warn">✓ ${all.length}${all.length >= 12 ? '+' : ''} ayar al-tut'u geçti. En iyisi ${best.ins.trades} işlemde ${pct(best.ins.ret)} getirdi (işlem başına ${pct(best.ins.perTrade)}; al-tut ${pct(best.ins.bh)}, al-tut'a göre yılda ${pct(best.ins.alpha)}).</div>`;
    if (o.oos) {
      const good = best.oos && best.oos.beat;
      h += `<div class="warn">${good ? '✓' : '⚠'} Ezber kontrolü: en iyi ayar, hiç görmediği son %30 veride ${pct(best.oos?.ret)} getiri yaptı
        (al-tut ${pct(best.oos?.bh)}). ${good ? 'Sonuç tutarlı görünüyor.' : 'Geçmişe aşırı uyum (ezber) olabilir; bu ayara dikkatle yaklaşın.'}</div>`;
    }
    h += `<table class="bt-table"><thead><tr><th>#</th><th class="l">Zaman</th><th>Çarpan</th><th>Periyot</th>
      <th>İşlem başı</th><th>Al-tut'a göre (yıllık)</th><th>Yıllık getiri</th><th>Toplam getiri${o.oos ? ' (ilk %70)' : ''}</th><th>Al-tut${o.oos ? ' (ilk %70)' : ''}</th>${o.oos ? '<th>Doğrulama (son %30)</th><th>Al-tut (son %30)</th>' : ''}<th>İşlem</th><th>Kazanma</th><th>Maks. düşüş</th><th>Kâr faktörü</th><th></th></tr></thead><tbody>`;
    top.forEach((r, i) => {
      h += `<tr data-row="${i}"><td>${i + 1}</td><td class="l">${INTERVAL_NAME[r.tf]}</td><td>${r.coeff}</td><td>${r.period}</td>
        <td>${o.metric === 'eff' ? '<b>' : ''}${pct(r.ins.perTrade)}${o.metric === 'eff' ? '</b>' : ''}</td><td>${o.metric === 'alpha' ? '<b>' : ''}${pct(r.ins.alpha)}${o.metric === 'alpha' ? '</b>' : ''}</td><td>${pct(r.ins.cagr)}</td><td>${pct(r.ins.ret)}</td><td>${pct(r.ins.bh)}</td>${o.oos ? `<td>${pct(r.oos?.ret)} ${r.oos?.beat ? '<span class="up" title="Doğrulamada da al-tut’u geçti">✓</span>' : '<span class="down" title="Doğrulamada al-tut’un gerisinde">✗</span>'}</td><td>${pct(r.oos?.bh)}</td>` : ''}<td>${r.ins.trades}</td>
        <td>${fmtPct(r.ins.winRate, 0)}</td><td class="down">−${fmtPct(r.ins.maxDD, 0).replace('%', '%')}</td><td>${isFinite(r.ins.pf) ? fmtNum(r.ins.pf, 2) : '∞'}</td>
        <td><button class="btn" data-apply="${i}">Uygula</button></td></tr>`;
    });
    h += '</tbody></table><div class="muted" style="margin-top:6px">Satıra tıklayınca o ayarın sermaye eğrisi ve tüm işlemleri aşağıda listelenir. İşleme tıklayınca grafikte o tarihlere gidilir.</div><div id="bt-curve"></div>';
    $('#bt-out').innerHTML = h;
    last = {top};
    showRow(0);
  }

  function showRow(i) {
    const r = last.top[i]; if (!r) return;
    document.querySelectorAll('.bt-table tr').forEach(tr => tr.classList.toggle('sel', tr.dataset.row === String(i)));
    const o = opts(), bars = r.bars, n = bars.length, pre = prepare(bars, r.period, o.noVolume), {sig} = signals(pre, r.coeff);
    const full = run(pre.c, sig, {fee: o.fee, short: o.short, curve: true});
    // Tablodaki rakamlarla birebir tutması için iki dönem ayrı çalıştırılır (bölünmede pozisyon kapatılır)
    const split = o.oos ? r.split : n - 1;
    const ins = run(pre.c, sig, {fee: o.fee, short: o.short, from: 0, to: split});
    const oos = o.oos ? run(pre.c, sig, {fee: o.fee, short: o.short, from: split, to: n - 1}) : null;
    let h = `<div class="sub" style="margin-top:14px"><b>${INTERVAL_NAME[r.tf]} · çarpan ${r.coeff} · periyot ${r.period}</b> — tüm veri:
      getiri ${pct(full.ret)}, al-tut ${pct(full.bh)}, ${full.trades} işlem, maks. düşüş −${fmtPct(full.maxDD, 0)}</div><div id="bt-svg"></div>`;
    h += tradeTable(ins, bars, o.oos ? `Optimizasyon dönemi (ilk %70): ${fmtT(bars[0].time)} – ${fmtT(bars[split].time)}` : `Tüm işlemler: ${fmtT(bars[0].time)} – ${fmtT(bars[n - 1].time)}`, r.tf);
    if (oos) h += tradeTable(oos, bars, `Doğrulama dönemi (son %30): ${fmtT(bars[split].time)} – ${fmtT(bars[n - 1].time)}`, r.tf);
    $('#bt-curve').innerHTML = h;
    curveChart(full.curve, bars, pre.c, o.oos ? r.split : null, '#bt-svg');
  }

  function apply(i) {
    const r = last.top[i]; if (!r) return;
    CH.params.at = {...P('at'), coeff: r.coeff, period: r.period};
    localStorage.setItem('ch-params', JSON.stringify(CH.params));
    CH.ind.at = true; localStorage.setItem('ch-ind', JSON.stringify(CH.ind));
    $('#bt-dlg').close();
    renderIndMenu();
    if (r.tf !== CH.interval) document.querySelector(`#ch-interval button[data-v="${r.tf}"]`).click();
    else renderChart();
  }

  function summary(r, title) {
    const t = (k, v) => `<div class="bt-tile"><div class="k">${k}</div><div class="v">${v}</div></div>`;
    return `<div class="sub" style="margin-bottom:8px">${title}</div><div class="bt-tiles">
      ${t('Strateji getirisi', pct(r.ret))}${t('Al-tut getirisi', pct(r.bh))}${t('İşlem sayısı', r.trades)}
      ${t('Kazanan işlem', fmtPct(r.winRate, 0))}${t('Maks. düşüş', `<span class="down">−${fmtPct(r.maxDD, 0)}</span>`)}
      ${t('Kâr faktörü', isFinite(r.pf) ? fmtNum(r.pf, 2) : '∞')}</div>`;
  }

  function fmtT(t) { return typeof t === 'number' ? new Date(t * 1000).toISOString().slice(0, 16).replace('T', ' ') : t; }
  // Tüm işlemler kronolojik: 100.000 ₺ başlangıç sermayesiyle birikimli sonuç
  const START_CAP = 100000;
  function tradeTable(r, bars, title, tf = CH.interval) {
    let cap = START_CAP;
    const days = (a, b) => Math.round((tsec(bars[b].time) - tsec(bars[a].time)) / 86400);
    const rows = r.list.map((t, k) => {
      const pl = cap * t.ret; cap += pl;
      return `<tr class="trade" data-tf="${tf}" data-in="${bars[t.in].time}" data-out="${bars[t.out].time}" title="Grafikte göster">
        <td>${k + 1}</td><td class="l">${t.side > 0 ? '<span class="up">Alım</span>' : '<span class="down">Açığa satış</span>'}</td>
        <td class="l">${fmtT(bars[t.in].time)}</td><td>${fmtNum(bars[t.in].close)}</td>
        <td class="l">${fmtT(bars[t.out].time)}${t.open ? ' <span class="muted">(açık)</span>' : ''}</td><td>${fmtNum(bars[t.out].close)}</td>
        <td>${t.out - t.in} mum · ${days(t.in, t.out)} gün</td><td>${pct(t.ret)}</td>
        <td class="${pl >= 0 ? 'up' : 'down'}">${pl >= 0 ? '+' : '−'}${fmtNum(Math.abs(pl), 0)} ₺</td><td>${fmtNum(cap, 0)} ₺</td></tr>`;
    }).join('');
    const totalPct = cap / START_CAP - 1;
    return `<div class="sub" style="margin-top:14px"><b>${title}</b> · ${r.trades} işlem · kazanan ${fmtPct(r.winRate, 0)} · toplam ${pct(totalPct)} · al-tut ${pct(r.bh)}</div>
      <table class="bt-table"><thead><tr><th>#</th><th class="l">Yön</th><th class="l">Giriş tarihi</th><th>Giriş ₺</th><th class="l">Çıkış tarihi</th><th>Çıkış ₺</th>
      <th>Süre</th><th>Getiri</th><th>Kâr / zarar</th><th>Sermaye</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="10" class="l muted">Bu dönemde işlem yok</td></tr>'}</tbody>
      ${rows ? `<tfoot><tr><td colspan="8" class="l"><b>Sonuç</b> (başlangıç ${fmtNum(START_CAP, 0)} ₺, komisyon dahil)</td>
        <td class="${cap >= START_CAP ? 'up' : 'down'}"><b>${cap >= START_CAP ? '+' : '−'}${fmtNum(Math.abs(cap - START_CAP), 0)} ₺</b></td><td><b>${fmtNum(cap, 0)} ₺</b></td></tr></tfoot>` : ''}</table>`;
  }

  // İşlem satırına tıklayınca dialog kapanır, grafik o işlemin tarihlerine gider
  async function showTrade(tr) {
    const tf = tr.dataset.tf, num = /h$/.test(tf);
    const tIn = num ? +tr.dataset.in : tr.dataset.in, tOut = num ? +tr.dataset.out : tr.dataset.out;
    $('#bt-dlg').close();
    if (tf !== CH.interval) { document.querySelector(`#ch-interval button[data-v="${tf}"]`).click(); await new Promise(r => setTimeout(r, 1200)); }
    const b = CH.bars, i0 = b.findIndex(x => x.time >= tIn), i1 = b.findIndex(x => x.time >= tOut);
    if (i0 < 0) return;
    const pad = Math.max(10, Math.round(((i1 < 0 ? b.length - 1 : i1) - i0) * 0.3));
    CH.main.timeScale().setVisibleLogicalRange({from: i0 - pad, to: (i1 < 0 ? b.length - 1 : i1) + pad});
  }

  // Sermaye eğrisi: strateji ve al-tut, aynı eksende (ikisi de 1'den başlar)
  function curveChart(eq, bars, c, split = null, sel = '#bt-curve') {
    const el = $(sel); if (!el) return;
    const W = el.clientWidth || 680, H = 200, m = {l: 48, r: 10, t: 10, b: 22};
    const bh = c.map(x => x / c[0]);
    const all = eq.concat(bh), lo = Math.min(...all), hi = Math.max(...all);
    const x = i => m.l + (W - m.l - m.r) * i / Math.max(1, eq.length - 1);
    const y = v => m.t + (H - m.t - m.b) * (1 - (v - lo) / (hi - lo || 1));
    const path = arr => arr.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join('');
    const s1 = css('--series-1'), s2 = css('--text-muted');
    let svg = `<svg width="${W}" height="${H}">`;
    [lo, 1, hi].forEach(v => svg += `<line x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}" stroke="${css('--grid')}"/>
      <text x="${m.l - 6}" y="${y(v) + 4}" text-anchor="end" font-size="11" fill="${s2}">${v >= 1 ? '+' : ''}${fmtPct(v - 1, 0).replace('-%', '−%')}</text>`);
    if (split != null) svg += `<line x1="${x(split)}" x2="${x(split)}" y1="${m.t}" y2="${H - m.b}" stroke="${s2}" stroke-dasharray="4 3"/>
      <text x="${x(split) + 4}" y="${m.t + 10}" font-size="11" fill="${s2}">doğrulama →</text>`;
    svg += `<path d="${path(bh)}" fill="none" stroke="${s2}" stroke-width="1.5"/><path d="${path(eq)}" fill="none" stroke="${s1}" stroke-width="2"/>`;
    svg += `<text x="${m.l}" y="${H - 6}" font-size="11" fill="${s2}">${fmtT(bars[0].time)}</text>
      <text x="${W - m.r}" y="${H - 6}" font-size="11" fill="${s2}" text-anchor="end">${fmtT(bars.at(-1).time)}</text></svg>`;
    el.innerHTML = `<div class="legend-row"><span><i style="background:${s1}"></i>Strateji</span><span><i style="background:${s2}"></i>Al-tut</span></div>` + svg;
  }

  // ---------- olaylar ----------
  $('#bt-run').addEventListener('click', testCurrent);
  $('#bt-opt').addEventListener('click', findBest);
  $('#bt-out').addEventListener('click', e => {
    const a = e.target.closest('[data-apply]'); if (a) { apply(+a.dataset.apply); return; }
    const tt = e.target.closest('tr.trade'); if (tt) { showTrade(tt); return; }
    const tr = e.target.closest('tr[data-row]'); if (tr && last?.top) showRow(+tr.dataset.row);
  });
  $('#bt-close').addEventListener('click', () => $('#bt-dlg').close());
  $('#bt-alltf').addEventListener('click', () => $('#bt-dlg').querySelectorAll('[name=tf]').forEach(x => x.checked = true));

  return {open, prepare, signals, run, optimize};
})();
