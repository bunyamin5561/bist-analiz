// Grafik üzerinde çizim araçları: trend, ışın, paralel kanal, yatay/dikey çizgi, dikdörtgen, Fibonacci.
// Çizimler (zaman, fiyat) noktaları olarak hisse+birim bazında localStorage'da saklanır.
/* global CH, $, css, fmtNum */

const Draw = (() => {
  const NS = 'http://www.w3.org/2000/svg';
  const TWO = new Set(['trend', 'ray', 'rect', 'fib', 'measure']);
  const THREE = new Set(['channel']);  // paralel kanal: 2 nokta taban çizgisi + 3. nokta genişlik
  const ALERTABLE = new Set(['trend', 'ray', 'hline', 'channel']);  // 🔔 Telegram alarmı kurulabilen çizimler
  const canAlert = () => CH.unit === 'close' && !(CH.ticker || '').includes('/');
  const FIB = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
  const COLORS = ['--series-1', '--series-2', '--series-3', '--div-neg', '--series-7', '--text-primary'];
  // bir mumun ortalama takvim süresi (ms): gelecekteki noktaları yerleştirmek için
  const MS_PER_BAR = {D: 365 / 252 * 864e5, W: 7 * 864e5, M: 30.44 * 864e5};
  const msPerBar = () => MS_PER_BAR[CH.interval] ?? parseInt(CH.interval) * 3600e3 * 3 * 365 / 252;  // ~8 saatlik seans
  const tms = t => typeof t === 'number' ? t * 1000 : Date.parse(t);
  const intra = () => typeof CH.bars[0]?.time === 'number';

  let el = null, svg = null, items = [], tool = 'cursor', magnet = false;
  let pending = null, hover = null, sel = null, drag = null, raf = 0, ro = null, quick = null;

  // Günlük/haftalık/aylık ve saatlik grafikler aynı kaydı paylaşır: noktalar çizildiği grafiğin zaman biçiminde
  // (tarih ya da saniye) tutulur, timeToLogical diğer biçime çevirir. Eski ayrı saatlik kayıtlar ("-intra") taşınır.
  const key = () => `draw-${CH.ticker}-${CH.unit}`;
  const client = localStorage.getItem('draw-client') || (() => { const c = Math.random().toString(36).slice(2, 12).padEnd(6, '0');
    localStorage.setItem('draw-client', c); return c; })();
  const push = body => fetch('/api/drawings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({client, ...body})})
    .then(r => r.json()).then(d => { window.onDipsSynced?.(d); return d; }).catch(() => null);
  function pushAll() { const all = {...cleared, ...migrate()}; cleared = {}; for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i);
    if (/^draw-[A-Z0-9.]+-[a-z]+(-intra)?$/.test(k)) try { all[k] = JSON.parse(localStorage.getItem(k)); } catch { /* bozuk kayıt */ } }
    return push({all}); }
  // eski ayrı saatlik kayıtları (draw-X-close-intra) ortak kayda katar; sunucudaki eski yedekler boşaltılsın diye {eski: []} döner
  function migrate() {
    const cleared = {}, old = [];
    for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); if (/^draw-.+-intra$/.test(k)) old.push(k); }
    for (const k of old) {
      const nk = k.slice(0, -'-intra'.length);
      let a = [], b = [];
      try { a = JSON.parse(localStorage.getItem(nk) || '[]'); } catch { /* bozuk */ }
      try { b = JSON.parse(localStorage.getItem(k) || '[]'); } catch { /* bozuk */ }
      const ids = new Set(a.map(i => i.id));
      localStorage.setItem(nk, JSON.stringify(a.concat(b.filter(i => !ids.has(i.id)))));
      localStorage.removeItem(k); cleared[k] = [];
    }
    return cleared;
  }
  let cleared = migrate();  // açılışta taşı; ilk pushAll sunucudaki eski kayıtları da boşaltır
  const save = () => { localStorage.setItem(key(), JSON.stringify(items)); push({key: key(), items}); pollSynced(1500); };
  // GitHub'a (aynen) ulaşmış alarm kimlikleri: zilin yeşil halkası. Bekleyen alarm varken sık, yoksa seyrek sorulur.
  let synced = new Set(), syncTimer = 0;
  function pollSynced(ms) {
    clearTimeout(syncTimer);
    syncTimer = setTimeout(async () => {
      try {
        const d = await (await fetch('/api/draw-alerts?client=' + client)).json();
        if (Array.isArray(d.synced)) { synced = new Set(d.synced); schedule(); }
      } catch { /* sunucu yok: sonra yeniden */ }
      pollSynced(items.some(i => i.alert && !synced.has(i.id)) ? 4000 : 60000);
    }, ms);
  }
  // açılışta tüm kayıtlı çizimleri sunucuya da yedekle (data/drawings)
  setTimeout(pushAll, 1500);
  pollSynced(2500);
  const load = () => { try { items = JSON.parse(localStorage.getItem(key()) || '[]'); } catch { items = []; } };
  const uid = () => Math.random().toString(36).slice(2, 9);

  // ---------- koordinat dönüşümleri ----------
  // Zaman -> mantıksal indeks (son mumun ötesi gün farkıyla tahmin edilir; gelecek noktalar desteklenir)
  // Başka grafikte çizilmiş nokta: saatlik nokta günlükte o günün mumuna, günlük nokta saatlikte o günün son mumuna düşer.
  function timeToLogical(t) {
    const b = CH.bars; if (!b.length) return null;
    const last = b.length - 1, lt = b[last].time;
    if (typeof t === 'number' && typeof lt === 'string') t = new Date(t * 1000).toISOString().slice(0, 10);
    else if (typeof t === 'string' && typeof lt === 'number') {
      const day = Date.parse(t + 'T00:00:00Z') / 1000; if (isNaN(day)) return null;
      if (day > lt) return last + (day + 18 * 3600 - lt) * 1000 / msPerBar();  // gelecek gün: kapanış saatiyle tahmin
      const end = day + 86399; let lo = 0, hi = last;  // o günün (ya da öncesinin) son mumu
      while (lo < hi) { const m = (lo + hi + 1) >> 1; if (b[m].time <= end) lo = m; else hi = m - 1; }
      return lo;
    }
    if (typeof t !== typeof lt) return null;
    if (t > lt) return last + (tms(t) - tms(lt)) / msPerBar();
    let lo = 0, hi = last;
    while (lo < hi) { const m = (lo + hi) >> 1; if (b[m].time < t) lo = m + 1; else hi = m; }
    return lo;
  }
  function logicalToTime(L) {
    const b = CH.bars, last = b.length - 1;
    if (L <= last) return b[Math.max(0, Math.round(L))].time;
    const ms = tms(b[last].time) + (L - last) * msPerBar();
    return intra() ? Math.round(ms / 1000) : new Date(ms).toISOString().slice(0, 10);
  }
  // Lightweight Charts 4.2, son mumun ötesindeki küsuratlı mantıksal indekste 0 döndürüyor (gelecek nokta sola kaçıyordu):
  // tam sayı komşulardan doğrusal ara değer al
  function logicalToX(L) {
    const ts = CH.main.timeScale(), a = Math.floor(L), f = L - a;
    const xa = ts.logicalToCoordinate(a);
    if (f < 1e-9 || xa == null) return xa;
    const xb = ts.logicalToCoordinate(a + 1);
    return xb == null ? xa : xa + (xb - xa) * f;
  }
  const X = t => { const L = timeToLogical(t); return L == null ? null : logicalToX(L); };
  const Y = p => CH.priceSeries.priceToCoordinate(p);
  function toPoint(x, y) {
    let L = CH.main.timeScale().coordinateToLogical(x), p = CH.priceSeries.coordinateToPrice(y);
    if (L == null || p == null) return null;
    if (magnet) {  // en yakın mumun OHLC değerine yapış
      const i = Math.round(L), b = CH.bars[i];
      if (b) { L = i; p = [b.open, b.high, b.low, b.close].reduce((a, v) => Math.abs(Y(v) - y) < Math.abs(Y(a) - y) ? v : a); }
    }
    return {t: logicalToTime(L), p};
  }
  const plot = () => ({w: el.clientWidth - CH.main.priceScale('right').width(),
                       h: el.clientHeight - (CH.charts.length > 1 ? 0 : CH.main.timeScale().height())});

  // ---------- çizim ----------
  const node = (tag, attrs, parent) => { const n = document.createElementNS(NS, tag);
    for (const k in attrs) n.setAttribute(k, attrs[k]); parent.appendChild(n); return n; };

  // ---------- % ölçüm (fiyat/tarih aralığı) ----------
  function measureText(a, b) {
    const dp = b.p / a.p - 1, diff = b.p - a.p;
    const La = timeToLogical(a.t), Lb = timeToLogical(b.t);
    const bars = La == null || Lb == null ? null : Math.round(Lb - La);
    const ms = tms(b.t) - tms(a.t);
    const span = typeof a.t === 'number'
      ? (Math.abs(ms) >= 864e5 ? `${(ms / 864e5).toFixed(1).replace('.', ',')} gün` : `${Math.round(ms / 36e5)} saat`)
      : `${Math.round(ms / 864e5)} gün`;
    const sign = v => (v >= 0 ? '+' : '−');
    return {up: dp >= 0, line1: `${sign(dp)}%${fmtNum(Math.abs(dp) * 100, 2)}  (${sign(diff)}${fmtNum(Math.abs(diff))})`,
            line2: `${bars == null ? '' : bars + ' mum · '}${span}`};
  }
  function drawMeasure(it, g, preview) {
    const [a, b] = it.pts, xa = X(a.t), xb = X(b.t), ya = Y(a.p), yb = Y(b.p);
    if ([xa, xb, ya, yb].some(v => v == null)) return;
    const m = measureText(a, b), col = m.up ? '#0a8f3c' : '#c62828';
    const x0 = Math.min(xa, xb), x1 = Math.max(xa, xb), y0 = Math.min(ya, yb), y1 = Math.max(ya, yb);
    node('rect', {x: x0, y: y0, width: Math.max(1, x1 - x0), height: Math.max(1, y1 - y0), fill: col, 'fill-opacity': 0.14, stroke: col, 'stroke-width': 1}, g);
    // dikey ve yatay ok
    const xm = (x0 + x1) / 2, ym = (y0 + y1) / 2;
    node('path', {d: `M${xm},${ya}L${xm},${yb}M${xa},${ym}L${xb},${ym}`, stroke: col, 'stroke-width': 1.5, 'stroke-dasharray': '4 3', fill: 'none'}, g);
    const ah = yb < ya ? 6 : -6;
    node('path', {d: `M${xm - 5},${yb + ah}L${xm},${yb}L${xm + 5},${yb + ah}`, stroke: col, 'stroke-width': 1.5, fill: 'none'}, g);
    // etiket kutusu: hedef noktanın tarafında
    const tw = Math.max(m.line1.length, m.line2.length) * 6.6 + 16, th = 36;
    const H = (+svg.getAttribute('height') || 1e4) - ((CH.main && CH.main.timeScale().height()) || 0);
    let ly = m.up ? y0 - th - 6 : y1 + 6;
    if (ly < 4 || ly + th > H - 4) ly = m.up ? Math.max(4, y0 + 6) : Math.min(H - th - 4, y1 - th - 6);
    node('rect', {x: xm - tw / 2, y: ly, width: tw, height: th, rx: 5, fill: col}, g);
    const t1 = node('text', {x: xm, y: ly + 14, fill: '#fff', 'font-size': 12, 'font-weight': 700, 'text-anchor': 'middle'}, g); t1.textContent = m.line1;
    const t2 = node('text', {x: xm, y: ly + 29, fill: '#fff', 'font-size': 11, 'text-anchor': 'middle'}, g); t2.textContent = m.line2;
    if (!preview) {
      const hit = node('rect', {x: x0, y: y0, width: Math.max(1, x1 - x0), height: Math.max(1, y1 - y0), fill: 'transparent',
        stroke: 'transparent', 'stroke-width': 10, class: 'hit', 'data-id': it.id}, g);
      hit.style.pointerEvents = tool === 'cursor' ? 'all' : 'none'; hit.style.cursor = 'move';
    }
    if (sel === it.id || preview) [[xa, ya], [xb, yb]].forEach(([x, y], i) => {
      const h = node('circle', {cx: x, cy: y, r: 5, fill: css('--surface-1'), stroke: col, 'stroke-width': 2, class: 'handle', 'data-id': it.id, 'data-i': i}, g);
      h.style.pointerEvents = preview ? 'none' : 'all'; h.style.cursor = 'grab';
    });
  }

  // ---------- DİP işareti (kullanıcının dip noktaları; araştırma için sunucuya kaydedilir) ----------
  function drawDip(it, g) {
    const x = X(it.pts[0].t), y = Y(it.pts[0].p); if (x == null || y == null) return;
    const col = '#0a8f3c', selected = sel === it.id;
    node('path', {d: `M${x} ${y + 4} l-7 11 h14 z`, fill: col, stroke: '#fff', 'stroke-width': 1.2}, g);
    node('rect', {x: x - 15, y: y + 17, width: 30, height: 16, rx: 4, fill: col, stroke: selected ? '#fff' : 'none', 'stroke-width': 1.5}, g);
    const t = node('text', {x, y: y + 29, fill: '#fff', 'font-size': 10.5, 'font-weight': 800, 'text-anchor': 'middle'}, g); t.textContent = 'DİP';
    const hit = node('rect', {x: x - 16, y: y, width: 32, height: 34, fill: 'transparent', class: 'hit', 'data-id': it.id}, g);
    hit.style.cursor = 'move'; hit.style.pointerEvents = 'all';
  }
  function snapLow(pt) {  // DİP işareti: en yakın mumun en düşüğüne yapışır
    const L = timeToLogical(pt.t), b = L == null ? null : CH.bars[Math.max(0, Math.min(CH.bars.length - 1, Math.round(L)))];
    return b ? {t: b.time, p: b.low} : pt;
  }

  function shape(it, g, preview = false) {
    if (it.type === 'measure') { if (it.pts.length === 2) drawMeasure(it, g, preview); return; }
    if (it.type === 'dip') { drawDip(it, g); return; }
    const color = css(it.color || '--series-1'), {w} = plot();
    const P = it.pts.map(q => [X(q.t), Y(q.p)]);
    if (P.some(([x, y]) => x == null || y == null)) return;
    const segs = [];  // [x1,y1,x2,y2]
    const extras = [];
    switch (it.type) {
      case 'trend': segs.push([...P[0], ...P[1]]); break;
      case 'ray': {
        const [[x1, y1], [x2, y2]] = P, dx = x2 - x1, dy = y2 - y1;
        const k = dx === 0 ? 0 : (dx > 0 ? (w - x1) / dx : -x1 / dx);
        segs.push([x1, y1, dx === 0 ? x2 : x1 + dx * k, dx === 0 ? y2 : y1 + dy * k]); break;
      }
      case 'hline': segs.push([0, P[0][1], w, P[0][1]]);
        extras.push(['label', w - 4, P[0][1] - 4, fmtNum(it.pts[0].p), 'end']); break;
      case 'vline': segs.push([P[0][0], 0, P[0][0], plot().h]); break;
      case 'rect': {
        const [[x1, y1], [x2, y2]] = P;
        extras.push(['rect', Math.min(x1, x2), Math.min(y1, y2), Math.abs(x2 - x1), Math.abs(y2 - y1)]);
        segs.push([x1, y1, x2, y1], [x2, y1, x2, y2], [x2, y2, x1, y2], [x1, y2, x1, y1]); break;
      }
      case 'fib': {
        const [[x1], [x2]] = P, [p1, p2] = [it.pts[0].p, it.pts[1].p];
        const xa = Math.min(x1, x2), xb = Math.max(x1, x2);
        FIB.forEach(f => { const pr = p2 + (p1 - p2) * f, y = Y(pr);
          segs.push([xa, y, xb, y]);
          extras.push(['label', xa + 4, y - 3, `${f} (${fmtNum(pr)})`, 'start']); });
        extras.push(['rect', xa, Math.min(Y(p1), Y(p2)), xb - xa, Math.abs(Y(p1) - Y(p2))]);
        segs.push([x1, Y(p1), x2, Y(p2)]);  // köşegen
        break;
      }
      case 'channel': {
        segs.push([...P[0], ...P[1]]);
        if (P.length < 3) break;  // 2. tıklamadan sonra: genişlik önizlemesi bekleniyor
        // 3. nokta, taban çizgisine paralel çizginin geçtiği yer: fark fiyat cinsinden tutulur (ölçek değişse de paralel kalır)
        const [A, B, C] = it.pts, La = timeToLogical(A.t), Lb = timeToLogical(B.t), Lc = timeToLogical(C.t);
        const base = La == null || Lb == null || Lc == null || Lb === La ? A.p : A.p + (B.p - A.p) * (Lc - La) / (Lb - La);
        const dp = C.p - base, ya = Y(A.p + dp), yb = Y(B.p + dp), ym1 = Y(A.p + dp / 2), ym2 = Y(B.p + dp / 2);
        if ([ya, yb, ym1, ym2].some(v => v == null)) break;
        const [[x1, y1], [x2, y2]] = P;
        segs.push([x1, ya, x2, yb]);
        extras.push(['poly', `${x1},${y1} ${x2},${y2} ${x2},${yb} ${x1},${ya}`], ['dash', x1, ym1, x2, ym2]);
        break;
      }
    }
    const selected = sel === it.id;
    extras.forEach(e => {
      if (e[0] === 'rect') node('rect', {x: e[1], y: e[2], width: e[3], height: e[4], fill: color, 'fill-opacity': it.type === 'fib' ? 0.06 : 0.12}, g);
      else if (e[0] === 'poly') node('polygon', {points: e[1], fill: color, 'fill-opacity': 0.1}, g);
      else if (e[0] === 'dash') node('path', {d: `M${e[1]},${e[2]}L${e[3]},${e[4]}`, stroke: color, 'stroke-width': 1, 'stroke-dasharray': '5 4', 'stroke-opacity': 0.7, fill: 'none'}, g);
      else { const tx = node('text', {x: e[1], y: e[2], 'text-anchor': e[4], fill: color, 'font-size': 11}, g); tx.textContent = e[3]; }
    });
    const d = segs.map(s => `M${s[0]},${s[1]}L${s[2]},${s[3]}`).join('');
    node('path', {d, stroke: color, 'stroke-width': selected ? 2.5 : 1.5, fill: 'none',
      'stroke-dasharray': it.type === 'fib' ? '' : '', 'stroke-linecap': 'round'}, g);
    if (it.alert && !preview) {  // alarm işareti: çizginin sağ ucunda; GitHub'a ulaştıysa yeşil halka, beklerken gri kesikli
      let [bx, by] = it.type === 'hline' ? [w - 60, P[0][1]] : P[0][0] > P[1][0] ? P[0] : P[1];
      const lim = w - 40;  // sağ uç görünen alanın dışındaysa zil çizgi üzerinde içeri çekilir
      if (it.type !== 'hline' && bx > lim) {
        const [ox, oy] = P[0][0] > P[1][0] ? P[1] : P[0];
        if (bx !== ox) { by = oy + (by - oy) * (lim - ox) / (bx - ox); bx = lim; }
      }
      const ok = synced.has(it.id), cx = bx + 14, cy = by - 13;
      node('circle', {cx, cy, r: 10.5, fill: ok ? 'rgba(10,143,60,.15)' : 'none', stroke: ok ? '#0a8f3c' : '#9aa0a6',
        'stroke-width': ok ? 2 : 1.5, 'stroke-dasharray': ok ? '' : '3 2'}, g);
      const b = node('text', {x: cx, y: cy + 1, 'font-size': 12, 'text-anchor': 'middle', 'dominant-baseline': 'middle'}, g);
      b.textContent = '🔔';
      const tip = node('title', {}, b); tip.textContent = ok ? 'Alarm GitHub\'da: bilgisayar kapalıyken de Telegram\'a gelir' : 'Alarm henüz GitHub\'a ulaşmadı';
    }
    if (!preview) {
      const hit = node('path', {d, stroke: 'transparent', 'stroke-width': 12, fill: 'none', class: 'hit', 'data-id': it.id}, g);
      hit.style.pointerEvents = tool === 'cursor' ? 'stroke' : 'none';
      hit.style.cursor = 'move';
    }
    if (selected || preview) P.forEach(([x, y], i) => {
      const h = node('circle', {cx: x, cy: y, r: 5, fill: css('--surface-1'), stroke: color, 'stroke-width': 2, class: 'handle',
        'data-id': it.id, 'data-i': i}, g);
      h.style.pointerEvents = preview ? 'none' : 'all'; h.style.cursor = 'grab';
    });
  }

  function render() {
    raf = 0;
    if (!svg || !CH.main) return;
    const {w, h} = plot();
    svg.setAttribute('width', el.clientWidth); svg.setAttribute('height', el.clientHeight);
    svg.innerHTML = `<defs><clipPath id="dclip"><rect x="0" y="0" width="${Math.max(0, w)}" height="${Math.max(0, h)}"/></clipPath></defs>`;
    const g = node('g', {'clip-path': 'url(#dclip)'}, svg);
    items.forEach(it => shape(it, g));
    if (pending && hover) shape({...pending, pts: [...pending.pts, hover]}, g, true);
    if (quick && quick.pts.length === 2) drawMeasure(quick, g, true);  // Shift + sürükle: anlık ölçüm
    svg.style.pointerEvents = tool !== 'cursor' || drag ? 'all' : 'none';
    svg.style.cursor = tool !== 'cursor' ? 'crosshair' : drag ? 'grabbing' : '';
    renderBar();
  }
  const schedule = () => { if (!raf) raf = requestAnimationFrame(render); };

  // ---------- seçili çizim araç çubuğu ----------
  function renderBar() {
    const bar = $('#draw-bar'); if (!bar) return;
    const it = items.find(i => i.id === sel);
    bar.classList.toggle('hidden', !it);
    if (!it) return;
    const bell = !ALERTABLE.has(it.type) ? ''
      : canAlert() ? `<button class="bell ${it.alert ? 'on' : ''}" data-bell title="Fiyat bu çizgiyle kesişince Telegram bildirimi (GitHub Actions, seansta 15 dk'da bir; trend çizgisi sağa uzatılmış sayılır; bir kez gelir, çizgiyi taşıyınca yeniden kurulur)">🔔 ${it.alert ? 'Alarm açık' : 'Alarm'}</button>`
      : '<button class="bell" disabled title="Alarm yalnız tek hissenin TL fiyat grafiğinde kurulabilir">🔔 Alarm</button>';
    bar.innerHTML = COLORS.map(c => `<button class="sw-btn ${it.color === c ? 'on' : ''}" data-c="${c}" style="background:var(${c})" title="Renk"></button>`).join('')
      + bell + '<button class="del" data-del title="Sil (Delete)">🗑</button>';
  }

  // ---------- etkileşim ----------
  function local(e) { const r = svg.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }

  function onDown(e) {
    const [x, y] = local(e);
    const handle = e.target.closest('.handle'), hit = e.target.closest('.hit');
    if (tool === 'cursor' && (handle || hit)) {
      const id = (handle || hit).dataset.id, it = items.find(i => i.id === id);
      sel = id;
      drag = {it, i: handle ? +handle.dataset.i : -1, start: toPoint(x, y), orig: it.pts.map(p => ({...p})), sx: x, sy: y};
      svg.setPointerCapture(e.pointerId); e.preventDefault(); e.stopPropagation(); schedule(); return;
    }
    if (tool === 'cursor') return;
    const pt = toPoint(x, y); if (!pt) return;
    e.preventDefault(); e.stopPropagation();
    if (!pending) {
      const it = {id: uid(), type: tool, pts: [pt], color: '--series-1'};
      if (TWO.has(tool) || THREE.has(tool)) { pending = it; hover = pt; }
      else if (tool === 'dip') { it.pts = [snapLow(pt)]; it.tf = CH.interval; items.push(it); save(); }  // araç açık kalır: art arda işaretlenebilir
      else { items.push(it); sel = it.id; save(); setTool('cursor'); }
    } else if (THREE.has(pending.type) && pending.pts.length < 2) {
      pending.pts.push(pt); hover = pt;  // kanal: taban çizgisi tamam, genişlik için 3. tıklama bekleniyor
    } else {
      pending.pts.push(pt); items.push(pending); sel = pending.id; pending = null; hover = null; save(); setTool('cursor');
    }
    schedule();
  }
  function onMove(e) {
    const [x, y] = local(e);
    if (drag) {
      const now = toPoint(x, y); if (!now || !drag.start) return;
      if (drag.i >= 0) drag.it.pts[drag.i] = now;  // uç noktayı taşı
      else {  // tümünü taşı: mantıksal ve fiyat farkı kadar
        const dL = CH.main.timeScale().coordinateToLogical(x) - CH.main.timeScale().coordinateToLogical(drag.sx);
        const dP = CH.priceSeries.coordinateToPrice(y) - CH.priceSeries.coordinateToPrice(drag.sy);
        drag.it.pts = drag.orig.map(p => ({t: logicalToTime(timeToLogical(p.t) + dL), p: p.p + dP}));
      }
      schedule(); return;
    }
    if (pending) { hover = toPoint(x, y) || hover; schedule(); }
  }
  function onUp() {
    if (!drag) return;
    if (drag.it.type === 'dip') drag.it.pts = [snapLow(drag.it.pts[0])];
    // alarmlı çizgi taşındı: alarm yeniden kurulur (önceki mumlar tetiklemesin)
    if (drag.it.alert && JSON.stringify(drag.it.pts) !== JSON.stringify(drag.orig)) { drag.it.alertTf = CH.interval; drag.it.created = Math.floor(Date.now() / 1000); }
    drag = null; save(); schedule();
  }

  function onKey(e) {
    if (e.target.matches('input, select, textarea')) return;
    if (e.key === 'Escape') { pending = null; hover = null; sel = null; setTool('cursor'); schedule(); }
    if ((e.key === 'Delete' || e.key === 'Backspace') && sel) { remove(sel); e.preventDefault(); }
  }
  function remove(id) { items = items.filter(i => i.id !== id); if (sel === id) sel = null; save(); schedule(); }

  function setTool(t) {
    tool = t; if (t !== 'cursor') sel = null;
    if (t === 'cursor') { pending = null; hover = null; }
    document.querySelectorAll('#ch-tools [data-tool]').forEach(b => b.classList.toggle('on', b.dataset.tool === t));
    schedule();
  }

  // ---------- bağlama ----------
  function attach(mainEl) {
    detach();
    el = mainEl; load(); sel = null; pending = null;
    svg = document.createElementNS(NS, 'svg'); svg.classList.add('draw-layer'); el.appendChild(svg);
    svg.addEventListener('pointerdown', onDown);
    svg.addEventListener('pointermove', onMove);
    svg.addEventListener('pointerup', onUp);
    // imleç modunda katman tıklamayı geçirir; boş alana tıklama seçimi kaldırır
    el.addEventListener('pointerdown', e => { if (tool === 'cursor' && !e.target.closest('.hit, .handle') && sel) { sel = null; schedule(); } }, true);
    // Shift + sürükle: araç seçmeden anlık % ölçüm (bırakınca kaybolur)
    el.addEventListener('pointerdown', e => {
      if (!e.shiftKey || tool !== 'cursor' || !svg) return;
      const [x, y] = local(e), p = toPoint(x, y); if (!p) return;
      quick = {type: 'measure', pts: [p, p]};
      e.preventDefault(); e.stopPropagation(); schedule();
    }, true);
    CH.main.timeScale().subscribeVisibleLogicalRangeChange(schedule);
    CH.main.subscribeCrosshairMove(schedule);  // dikey otomatik ölçek değişimini de yakalar
    ro = new ResizeObserver(schedule); ro.observe(el);
    schedule();
  }
  function detach() { if (ro) ro.disconnect(); ro = null; if (svg) svg.remove(); svg = null; el = null; }

  window.addEventListener('pointermove', e => {
    if (!quick || !svg) return;
    const [x, y] = local(e), p = toPoint(x, y); if (p) { quick.pts[1] = p; schedule(); }
  });
  window.addEventListener('pointerup', () => { if (quick) { quick = null; schedule(); } });

  // ---------- kontroller ----------
  document.addEventListener('keydown', onKey);
  document.querySelectorAll('#ch-tools [data-tool]').forEach(b => b.addEventListener('click', () => setTool(b.dataset.tool)));
  $('#ch-magnet').addEventListener('click', e => { magnet = !magnet; e.currentTarget.classList.toggle('on', magnet); });
  $('#ch-clear').addEventListener('click', () => {
    if (!items.length) return;
    if (confirm(`${CH.ticker} üzerindeki ${items.length} çizim silinsin mi?`)) { items = []; sel = null; save(); schedule(); }
  });
  $('#draw-bar').addEventListener('click', e => {
    const it = items.find(i => i.id === sel); if (!it) return;
    if (e.target.dataset.c) { it.color = e.target.dataset.c; save(); schedule(); }
    if (e.target.closest('[data-bell]') && canAlert()) {  // alarm: kuruluş zamanı ve periyodu ile (sunucu → alerts/draw_alerts.json → GitHub)
      it.alert = !it.alert;
      if (it.alert) { it.alertTf = CH.interval; it.created = Math.floor(Date.now() / 1000); }
      save(); schedule();
    }
    if (e.target.closest('[data-del]')) remove(it.id);
  });

  return {attach, detach, setTool, render: schedule, pushAll};
})();
