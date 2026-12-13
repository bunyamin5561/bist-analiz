// Grafik çalışma alanı: mum grafik, indikatörler, alt paneller, çizim, izleme listesi.
// lightweight-charts v4 (TradingView, Apache 2.0) kullanır. index.html'deki yardımcılara dayanır.
/* global LightweightCharts, Draw, BT, $, api, css, esc, fmtNum, fmtPct, fmtTL, companies */

const CH = {
  ticker: null, raw: [], intra: [], intraTicker: null, interval: 'D', type: 'candle', unit: 'close', range: '1Y',
  ind: JSON.parse(localStorage.getItem('ch-ind') || '{"vol":true,"sma50":true,"sma200":true}'),
  charts: [], main: null, priceSeries: null, bars: [], syncing: false,
};
// İndikatör tanımları: varsayılan ayarlar ve ayar formu alanları
const IND_DEF = {
  vol:    {name: 'Hacim', p: {}},
  sma20:  {name: 'SMA', p: {period: 20, color: '#e87ba4'}},
  sma50:  {name: 'SMA', p: {period: 50, color: '#eb6834'}},
  sma200: {name: 'SMA', p: {period: 200, color: '#1baf7a'}},
  ema20:  {name: 'EMA', p: {period: 20, color: '#6250d6'}},
  rsi:    {name: 'RSI', p: {period: 14, ob: 70, os: 30, color: '#6250d6'}},
  macd:   {name: 'MACD', p: {fast: 12, slow: 26, signal: 9}},
  wt:     {name: 'WaveTrend [LazyBear]', p: {n1: 10, n2: 21, ob1: 60, ob2: 53, os1: -60, os2: -53}},
  at:     {name: 'AlphaTrend [KivancOzbilgic]', p: {coeff: 1, period: 14, noVolume: false, signals: true}},
  sys:    {name: '◆ Teyitli AlphaTrend sistemi (1s)', p: {}},
};
if (CH.ind.sys === undefined) CH.ind.sys = true;  // sistem katmanı varsayılan açık
const FIELD = {
  period: ['Periyot', 1, 1], mult: ['Standart sapma çarpanı', 0.1, 0.1], ob: ['Aşırı alım seviyesi', 1], os: ['Aşırı satım seviyesi', 1],
  fast: ['Hızlı EMA', 1, 1], slow: ['Yavaş EMA', 1, 1], signal: ['Sinyal', 1, 1],
  n1: ['Kanal uzunluğu (Channel Length)', 1, 1], n2: ['Ortalama uzunluğu (Average Length)', 1, 1],
  ob1: ['Aşırı alım 1', 1], ob2: ['Aşırı alım 2', 1], os1: ['Aşırı satım 1', 1], os2: ['Aşırı satım 2', 1],
  coeff: ['Multiplier', 0.1, 0.1], noVolume: ['Change calculation (no volume data)?'], signals: ['Show Signals?'],
  color: ['Renk'], labelSize: ['AL / SAT yazı boyutu (px)', 1, 9],
};
CH.params = JSON.parse(localStorage.getItem('ch-params') || '{}');

const P = k => ({...IND_DEF[k].p, ...(CH.params[k] || {})});
function indLabel(k) {
  const p = P(k), d = IND_DEF[k];
  switch (k) {
    case 'sma20': case 'sma50': case 'sma200': case 'ema20': return `${d.name} ${p.period}`;
    case 'rsi': return `RSI (${p.period})`;
    case 'macd': return `MACD (${p.fast}, ${p.slow}, ${p.signal})`;
    case 'wt': return `WaveTrend (${p.n1}, ${p.n2})`;
    case 'at': return `AlphaTrend (${p.coeff}, ${p.period})`;
    default: return d.name;
  }
}

// ---------- hesaplar ----------
function sma(v, n) { const o = Array(v.length).fill(null); let s = 0;
  for (let i = 0; i < v.length; i++) { s += v[i]; if (i >= n) s -= v[i - n]; if (i >= n - 1) o[i] = s / n; } return o; }
function ema(v, n) { const o = Array(v.length).fill(null), k = 2 / (n + 1); let e = null;
  for (let i = 0; i < v.length; i++) { if (i === n - 1) e = v.slice(0, n).reduce((a, b) => a + b) / n; else if (i >= n) e = v[i] * k + e * (1 - k); if (i >= n - 1) o[i] = e; } return o; }
function rsi(v, n = 14) { const o = Array(v.length).fill(null); let g = 0, l = 0;
  for (let i = 1; i < v.length; i++) { const d = v[i] - v[i - 1], up = Math.max(d, 0), dn = Math.max(-d, 0);
    if (i <= n) { g += up; l += dn; if (i === n) { g /= n; l /= n; o[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l); } }
    else { g = (g * (n - 1) + up) / n; l = (l * (n - 1) + dn) / n; o[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l); } } return o; }
function macd(v, f = 12, sl = 26, sg = 9) { const a = ema(v, f), b = ema(v, sl), line = v.map((_, i) => a[i] != null && b[i] != null ? a[i] - b[i] : null);
  const start = line.findIndex(x => x != null), sig = Array(v.length).fill(null);
  if (start >= 0) ema(line.slice(start), sg).forEach((x, i) => sig[start + i] = x);
  return {line, sig, hist: line.map((x, i) => x != null && sig[i] != null ? x - sig[i] : null)}; }

// null değerleri atlayan EMA: ilk n geçerli değerin SMA'sıyla başlar (Pine ta.ema ile aynı)
function emaNull(v, n) {
  const o = Array(v.length).fill(null), k = 2 / (n + 1);
  let e = null, cnt = 0, sum = 0;
  for (let i = 0; i < v.length; i++) {
    if (v[i] == null) continue;
    if (e == null) { sum += v[i]; cnt++; if (cnt === n) { e = sum / n; o[i] = e; } }
    else { e = v[i] * k + e * (1 - k); o[i] = e; }
  }
  return o;
}
function smaNull(v, n) {
  return v.map((_, i) => { if (i < n - 1) return null; let s = 0;
    for (let j = i - n + 1; j <= i; j++) { if (v[j] == null) return null; s += v[j]; } return s / n; });
}

// WaveTrend [LazyBear] — kullanıcının Pine kodunun birebir karşılığı
const WT = {n1: 10, n2: 21, ob1: 60, ob2: 53, os1: -60, os2: -53};
function waveTrend(bars, p = WT) {
  const ap = bars.map(b => (b.high + b.low + b.close) / 3);            // hlc3
  const esa = emaNull(ap, p.n1);
  const d = emaNull(ap.map((x, i) => esa[i] == null ? null : Math.abs(x - esa[i])), p.n1);
  const ci = ap.map((x, i) => esa[i] == null || d[i] == null || d[i] === 0 ? null : (x - esa[i]) / (0.015 * d[i]));
  const wt1 = emaNull(ci, p.n2);
  const wt2 = smaNull(wt1, 4);
  // cross(wt1, wt2): farkın işareti önceki mumdan farklıysa
  const cross = wt1.map((_, i) => {
    if (!i || [wt1[i], wt2[i], wt1[i - 1], wt2[i - 1]].includes(null)) return false;
    const a = wt1[i] - wt2[i], b = wt1[i - 1] - wt2[i - 1];
    return (a > 0 && b <= 0) || (a < 0 && b >= 0);
  });
  return {wt1, wt2, cross};
}

// AlphaTrend [KivancOzbilgic] — Pine v5 kodunun karşılığı (MPL-2.0)
const AT = {coeff: 1, period: 14, noVolume: false};
function alphaTrend(bars, p = AT) {
  const n = bars.length, h = bars.map(b => b.high), l = bars.map(b => b.low), c = bars.map(b => b.close);
  // ta.tr: ilk mumda na
  const tr = bars.map((b, i) => i ? Math.max(h[i] - l[i], Math.abs(h[i] - c[i - 1]), Math.abs(l[i] - c[i - 1])) : null);
  const atr = smaNull(tr, p.period);
  let up;  // koşul: MFI(hlc3) >= 50 (veya hacim yoksa RSI >= 50)
  if (p.noVolume) { const r = rsi(c, p.period); up = r.map(x => x != null && x >= 50); }
  else {
    const tp = bars.map(b => (b.high + b.low + b.close) / 3);
    up = tp.map((_, i) => {
      if (i < p.period) return false;
      let pos = 0, neg = 0;
      for (let j = i - p.period + 1; j <= i; j++) {
        const ch = tp[j] - tp[j - 1], mf = tp[j] * (bars[j].volume || 0);
        if (ch > 0) pos += mf; else if (ch < 0) neg += mf;
      }
      const mfi = neg === 0 ? 100 : 100 - 100 / (1 + pos / neg);
      return mfi >= 50;
    });
  }
  const at = Array(n).fill(null);
  for (let i = 0; i < n; i++) {
    if (atr[i] == null) continue;
    const prev = at[i - 1] ?? 0;  // nz(AlphaTrend[1])
    const upT = l[i] - atr[i] * p.coeff, downT = h[i] + atr[i] * p.coeff;
    at[i] = up[i] ? (upT < prev ? prev : upT) : (downT > prev ? prev : downT);
  }
  const at2 = at.map((_, i) => i >= 2 ? at[i - 2] : null);
  const ok = i => i > 0 && at[i] != null && at2[i] != null && at[i - 1] != null && at2[i - 1] != null;
  const buy = at.map((_, i) => ok(i) && at[i] > at2[i] && at[i - 1] <= at2[i - 1]);
  const sell = at.map((_, i) => ok(i) && at[i] < at2[i] && at[i - 1] >= at2[i - 1]);
  // ta.barssince: son gerçekleşmeden bu yana mum sayısı (hiç olmadıysa null)
  const since = arr => { let last = null; return arr.map((x, i) => { if (x) last = i; return last == null ? null : i - last; }); };
  const K1 = since(buy), K2 = since(sell);
  const O1 = since(buy.map((_, i) => i > 0 && buy[i - 1])), O2 = since(sell.map((_, i) => i > 0 && sell[i - 1]));
  // Sinyal filtresi: önceki AL'dan sonra SAT gelmişse yeni AL gösterilir (ve tersi)
  const gt = (a, b) => a != null && b != null && a > b;
  return {at, at2, buy: buy.map((x, i) => x && gt(O1[i], K2[i])), sell: sell.map((x, i) => x && gt(O2[i], K1[i]))};
}

function heikinAshi(bars) {
  const out = [];
  bars.forEach((b, i) => {
    const c = (b.open + b.high + b.low + b.close) / 4;
    const o = i ? (out[i - 1].open + out[i - 1].close) / 2 : (b.open + b.close) / 2;
    out.push({time: b.time, open: o, high: Math.max(b.high, o, c), low: Math.min(b.low, o, c), close: c});
  });
  return out;
}

// ---------- veri hazırlama ----------
const isIntra = () => /h$/.test(CH.interval);
const INTERVAL_NAME = {'1h': '1 saat', '2h': '2 saat', '3h': '3 saat', '4h': '4 saat', D: 'Günlük', W: 'Haftalık', M: 'Aylık'};

// Saatlik mumlar her işlem gününün başından n'erli gruplanır (2s, 3s, 4s)
function buildIntraBars() {
  const n = parseInt(CH.interval), out = [];
  let day = null, k = 0, cur = null;
  for (const r of CH.intra) {
    const d = Math.floor(r.t / 86400);
    if (d !== day) { day = d; k = 0; }
    if (k % n === 0) { cur = {time: r.t, open: r.o, high: r.h, low: r.l, close: r.c, volume: r.v}; out.push(cur); }
    else { cur.high = Math.max(cur.high, r.h); cur.low = Math.min(cur.low, r.l); cur.close = r.c; cur.volume += r.v; }
    k++;
  }
  return out;
}

// ---------- oran grafiği (ör. FROTO/TOASO): iki hissenin fiyat oranı, tarih/saat bazında eşleştirilir ----------
const isPair = t => (t || '').includes('/');
const priceDp = () => isPair(CH.ticker) || CH.unit !== 'close' ? 4 : 2;
// Oran mumu: açılış ve kapanış oranı; yüksek/düşük iki hissenin aynı mumdaki yüksek/düşük oranlarıyla yaklaşık (gerçek tepe/dip değil)
function ratioHL(o, c, ah, bh, al, bl) {
  const xs = [o, c, ah / bh, al / bl].filter(v => isFinite(v) && v > 0);
  return {high: Math.max(...xs), low: Math.min(...xs)};
}
async function fetchPrices(t) {
  if (!isPair(t)) return api('/api/prices/' + t);
  const [a, b] = t.split('/');
  const [A, B] = await Promise.all([api('/api/prices/' + a), api('/api/prices/' + b)]);
  const m = new Map(B.bars.map(r => [r.date, r]));
  const bars = [];
  for (const x of A.bars) {
    const y = m.get(x.date); if (!y || !x.close || !y.close) continue;
    const c = x.close / y.close, o = bars.length ? bars.at(-1).close : c;
    bars.push({date: x.date, close: c, ...ratioHL(o, c, x.high, y.high, x.low, y.low), volume: 0,
               usd_close: c, index_rel: c});  // oran birimsizdir: $ ve BIST 100 biriminde de aynı
  }
  return {ticker: t, bars, error: [A.error, B.error].filter(Boolean).join(' · ')};
}
async function fetchIntraday(t) {
  if (!isPair(t)) return api('/api/intraday/' + t);
  const [a, b] = t.split('/');
  const [A, B] = await Promise.all([api('/api/intraday/' + a), api('/api/intraday/' + b)]);
  const m = new Map(B.bars.map(r => [r.t, r]));
  const bars = [];
  for (const x of A.bars) {
    const y = m.get(x.t); if (!y || !x.c || !y.c || !x.o || !y.o) continue;
    const o = x.o / y.o, c = x.c / y.c;
    bars.push({t: x.t, o, c, v: 0, ...(({high, low}) => ({h: high, l: low}))(ratioHL(o, c, x.h, y.h, x.l, y.l))});
  }
  return {ticker: t, bars};
}

async function ensureIntraday(t) {
  if (CH.intraTicker === t && CH.intra.length) return true;
  $('#ch-legend').innerHTML = `<b>${esc(t)}</b> <span class="muted">saatlik veri yükleniyor…</span>`;
  try { const d = await fetchIntraday(t); if (CH.ticker !== t) return false; CH.intra = d.bars; CH.intraTicker = t; return true; }
  catch (e) { $('#ch-panes').innerHTML = `<div class="empty">Saatlik veri alınamadı: ${esc(e.message)}</div>`; return false; }
}

function buildBars() {
  if (isIntra()) return buildIntraBars();
  // Kaynakta açılış fiyatı yok: açılış = önceki kapanış (gap'ler görünmez)
  const u = CH.unit;
  let bars = []; let prev = null;
  for (const r of CH.raw) {
    const c = r[u]; if (c == null) continue;
    const f = c / r.close;  // TL dışı birimde yüksek/düşük aynı oranla ölçeklenir
    const o = prev ?? c;
    bars.push({time: r.date, open: o, high: Math.max(r.high * f, o, c), low: Math.min(r.low * f, o, c), close: c, volume: r.volume || 0});
    prev = c;
  }
  if (CH.interval !== 'D') {
    const key = t => { const d = new Date(t + 'T00:00:00Z');
      if (CH.interval === 'M') return t.slice(0, 7) + '-01';
      d.setUTCDate(d.getUTCDate() - ((d.getUTCDay() + 6) % 7)); return d.toISOString().slice(0, 10); };
    const agg = new Map();
    for (const b of bars) { const k = key(b.time), a = agg.get(k);
      if (!a) agg.set(k, {...b, time: k});
      else { a.high = Math.max(a.high, b.high); a.low = Math.min(a.low, b.low); a.close = b.close; a.volume += b.volume; } }
    bars = [...agg.values()];
  }
  return bars;
}

// ---------- grafik oluşturma ----------
function chartOptions(height) {
  return {
    autoSize: true, height,
    // Logo yerine sayfanın altında TradingView bağlantısı var (lisansın istediği atıf)
    layout: {attributionLogo: false, background: {type: 'solid', color: css('--surface-1')}, textColor: css('--text-secondary'),
             fontFamily: 'Segoe UI, system-ui, sans-serif', fontSize: 11},
    grid: {vertLines: {color: css('--grid')}, horzLines: {color: css('--grid')}},
    rightPriceScale: {borderColor: css('--border'), minimumWidth: 72},
    timeScale: {borderColor: css('--border'), rightOffset: 6, barSpacing: 7, minBarSpacing: 0.02,  // 20 yıllık veri ekrana sığsın
                timeVisible: isIntra(), secondsVisible: false},
    crosshair: {mode: LightweightCharts.CrosshairMode.Normal},
    localization: {locale: 'tr-TR', priceFormatter: p => fmtNum(p, priceDp())},
  };
}
const line = (chart, color, w = 1.5, extra = {}) => chart.addLineSeries({color, lineWidth: w, priceLineVisible: false,
  lastValueVisible: false, crosshairMarkerVisible: false, ...extra});
const toLine = (bars, vals) => bars.map((b, i) => vals[i] == null ? {time: b.time} : {time: b.time, value: vals[i]});

function destroyCharts() { Draw.detach(); CH.charts.forEach(c => c.chart.remove()); CH.charts = []; CH.main = null; $('#ch-panes').innerHTML = ''; }

function renderChart() {
  destroyCharts();
  const bars = CH.bars = buildBars();
  if (!bars.length) { $('#ch-panes').innerHTML = '<div class="empty">Fiyat verisi yok</div>'; return; }
  const closes = bars.map(b => b.close);
  const up = css('--series-3'), down = css('--div-neg');
  const panes = $('#ch-panes');
  const subCount = (CH.ind.rsi ? 1 : 0) + (CH.ind.macd ? 1 : 0) + (CH.ind.wt ? 1 : 0);
  const wt = CH.ind.wt ? waveTrend(bars, P('wt')) : null;

  // ana panel
  const mainEl = document.createElement('div'); mainEl.className = 'pane main'; panes.appendChild(mainEl);
  mainEl.style.flex = subCount ? '3 1 0' : '1 1 0';
  const chart = LightweightCharts.createChart(mainEl, chartOptions());
  let ps;
  let ohlc = bars.map(({volume, ...b}) => b);
  // WaveTrend barcolor: kesişim mumunu boya (aşağı kesişim aqua, yukarı kesişim sarı)
  const paint = data => !wt ? data : data.map((b, i) => {
    if (!wt.cross[i]) return b;
    const c = wt.wt2[i] - wt.wt1[i] > 0 ? '#00bcd4' : '#ffeb3b';
    return {...b, color: c, wickColor: c, borderColor: c};
  });
  if (CH.type !== 'ha') ohlc = paint(ohlc);
  const candle = extra => chart.addCandlestickSeries({upColor: up, downColor: down, borderVisible: false, wickUpColor: up, wickDownColor: down, ...extra});
  switch (CH.type) {
    case 'hollow':  // yükselen mum içi boş, düşen dolu
      ps = candle({upColor: 'rgba(0,0,0,0)', borderVisible: true, borderUpColor: up, borderDownColor: down});
      ps.setData(ohlc); break;
    case 'ha':
      ps = candle(); ps.setData(paint(heikinAshi(ohlc))); break;
    case 'bar':
      ps = chart.addBarSeries({upColor: up, downColor: down, thinBars: false});
      ps.setData(ohlc); break;
    case 'line':
      ps = chart.addLineSeries({color: css('--series-1'), lineWidth: 2});
      ps.setData(bars.map(b => ({time: b.time, value: b.close}))); break;
    case 'area':
      ps = chart.addAreaSeries({lineColor: css('--series-1'), lineWidth: 2, topColor: css('--series-1') + '55', bottomColor: css('--series-1') + '05'});
      ps.setData(bars.map(b => ({time: b.time, value: b.close}))); break;
    default:
      ps = candle(); ps.setData(ohlc);
  }
  ps.applyOptions({priceFormat: {type: 'price', precision: priceDp(), minMove: 10 ** -priceDp()}});
  CH.main = chart; CH.priceSeries = ps; CH.markers = []; CH.signals = []; CH.atFill = null;
  CH.charts.push({chart, series: ps});

  if (CH.ind.vol && !isPair(CH.ticker)) {
    const vs = chart.addHistogramSeries({priceFormat: {type: 'volume'}, priceScaleId: 'vol', lastValueVisible: false, priceLineVisible: false});
    vs.priceScale().applyOptions({scaleMargins: {top: 0.82, bottom: 0}});
    vs.setData(bars.map((b, i) => ({time: b.time, value: b.volume, color: (i && b.close < bars[i - 1].close ? down : up) + '66'})));
  }
  for (const k of ['sma20', 'sma50', 'sma200']) if (CH.ind[k]) line(chart, P(k).color).setData(toLine(bars, sma(closes, P(k).period)));
  if (CH.ind.ema20) line(chart, P('ema20').color).setData(toLine(bars, ema(closes, P('ema20').period)));
  if (CH.ind.at) {
    const ap = P('at'), a = alphaTrend(bars, {coeff: ap.coeff, period: ap.period, noVolume: ap.noVolume});
    // Orijinal Pine: k1 = AlphaTrend (#0022FC, 3), k2 = AlphaTrend[2] (#FC0400, 3), arası color1 dolgu, BUY/SELL etiketleri
    line(chart, '#0022FC', 3, {lastValueVisible: true, title: 'AT'}).setData(toLine(bars, a.at));
    line(chart, '#FC0400', 3).setData(toLine(bars, a.at2));
    const col = a.at.map((v, i) => {  // color1
      if (v == null || a.at2[i] == null) return null;
      if (v > a.at2[i]) return '#00E60F';
      if (v < a.at2[i]) return '#80000B';
      return i >= 3 && a.at[i - 1] != null && a.at[i - 3] != null && a.at[i - 1] > a.at[i - 3] ? '#00E60F' : '#80000B';
    });
    CH.atFill = {times: bars.map(b => b.time), at: a.at, at2: a.at2, col};
    if (ap.signals) CH.signals = bars.flatMap((b, i) => a.buy[i] ? [{time: b.time, price: a.at2[i] * 0.9999, buy: true, text: 'BUY', fill: '#0022FC', size: 11}]
      : a.sell[i] ? [{time: b.time, price: a.at2[i] * 1.0001, buy: false, text: 'SELL', fill: '#800000', size: 11}] : []);
  }
  // ◆ sistem işlemleri (system.js): GİR/ÇIK etiketleri, stop çizgileri, sağ panel
  if (window.Sys && CH.ind.sys && !isPair(CH.ticker) && CH.unit === 'close') Sys.draw(chart, ps);
  else if (window.Sys) { $('#sys-side').classList.add('hidden'); $('#sys-banner').classList.add('hidden'); }
  if (CH.markers.length) ps.setMarkers(CH.markers.sort((x, y) => x.time < y.time ? -1 : x.time > y.time ? 1 : 0));

  // alt paneller
  const sub = (label) => {
    const el = document.createElement('div'); el.className = 'pane'; el.style.flex = '1 1 0';
    el.innerHTML = `<div class="pane-label">${label}</div>`; panes.appendChild(el);
    const c = LightweightCharts.createChart(el, chartOptions());
    c.applyOptions({timeScale: {visible: false}});
    return c;
  };
  if (CH.ind.rsi) {
    const rp = P('rsi'), c = sub(indLabel('rsi')), s = line(c, rp.color, 1.5, {lastValueVisible: true});
    s.setData(toLine(bars, rsi(closes, rp.period)));
    [rp.ob, rp.os].forEach(p => s.createPriceLine({price: p, color: css('--text-muted'), lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: false}));
    CH.charts.push({chart: c, series: s});
  }
  if (CH.ind.macd) {
    const mp = P('macd'), c = sub(indLabel('macd')), md = macd(closes, mp.fast, mp.slow, mp.signal);
    const h = c.addHistogramSeries({priceLineVisible: false, lastValueVisible: false});
    h.setData(bars.map((b, i) => md.hist[i] == null ? {time: b.time} : {time: b.time, value: md.hist[i], color: (md.hist[i] >= 0 ? up : down) + '99'}));
    const l = line(c, css('--series-1'), 1.5); l.setData(toLine(bars, md.line));
    line(c, css('--series-2'), 1.5).setData(toLine(bars, md.sig));
    CH.charts.push({chart: c, series: l});
  }
  if (wt) {
    const wp = P('wt'), c = sub(indLabel('wt'));
    const red = css('--div-neg'), grn = '#00E676';
    const lvl = (v, color, ref) => ref.createPriceLine({price: v, color, lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Solid, axisLabelVisible: false});
    // wt1 - wt2 alanı (sıfır tabanlı)
    const diff = c.addBaselineSeries({baseValue: {type: 'price', price: 0}, lineWidth: 1, priceLineVisible: false, lastValueVisible: false,
      topLineColor: css('--text-muted'), bottomLineColor: css('--text-muted'),
      topFillColor1: css('--text-muted') + '55', topFillColor2: css('--text-muted') + '55',
      bottomFillColor1: css('--text-muted') + '55', bottomFillColor2: css('--text-muted') + '55'});
    diff.setData(toLine(bars, wt.wt1.map((x, i) => x == null || wt.wt2[i] == null ? null : x - wt.wt2[i])));
    const s1 = line(c, css('--series-3'), 1.5, {lastValueVisible: true});
    s1.setData(toLine(bars, wt.wt1));
    const s2 = line(c, red, 1.5, {lastValueVisible: true});
    s2.setData(toLine(bars, wt.wt2));
    lvl(0, css('--text-muted'), s1);
    [[wp.ob1, red], [wp.ob2, red], [wp.os1, grn], [wp.os2, grn]].forEach(([v, col]) => lvl(v, col, s1));
    // kesişim noktaları wt2 üzerinde: aşağı kesişim kırmızı, yukarı kesişim yeşil
    s2.setMarkers(bars.flatMap((b, i) => !wt.cross[i] ? [] :
      [{time: b.time, position: 'inBar', shape: 'circle', size: 0.6, color: wt.wt2[i] - wt.wt1[i] > 0 ? red : grn}]));
    CH.charts.push({chart: c, series: s1});
  }
  // alt panellerin zaman ekseni ana grafikle eşleşir; en alttaki ekseni gösterir
  if (CH.charts.length > 1) {
    chart.applyOptions({timeScale: {visible: false}});
    CH.charts.at(-1).chart.applyOptions({timeScale: {visible: true}});
  }
  syncCharts();
  chart.subscribeCrosshairMove(p => updateLegend(p.time));
  if (CH.keepView) chart.timeScale().setVisibleLogicalRange(CH.keepView);  // ayar önizlemesi: görünümü koru
  else if (CH.range) applyRange(); else showLastBars();
  updateLegend(null);
  Draw.attach(mainEl);
  attachSignals(mainEl);
}

function syncCharts() {
  CH.charts.forEach(({chart}) => {
    chart.timeScale().subscribeVisibleLogicalRangeChange(r => {
      if (CH.syncing || !r) return; CH.syncing = true;
      // uzaklaştırınca sağda (gelecekte) boşluk büyümesin: son mum sağda kalır, açılan yer geçmişe gider
      const edge = CH.bars.length - 1 + Math.max(10, (r.to - r.from) * 0.15);
      if (r.to > edge) { r = {from: r.from - (r.to - edge), to: edge}; chart.timeScale().setVisibleLogicalRange(r); }
      CH.charts.forEach(o => o.chart !== chart && o.chart.timeScale().setVisibleLogicalRange(r));
      CH.syncing = false;
    });
    chart.subscribeCrosshairMove(p => {
      if (CH.syncing) return; CH.syncing = true;
      CH.charts.forEach(o => { if (o.chart === chart) return;
        if (p.time && o.chart.setCrosshairPosition) o.chart.setCrosshairPosition(NaN, p.time, o.series);
        else if (o.chart.clearCrosshairPosition) o.chart.clearCrosshairPosition(); });
      if (chart !== CH.main) updateLegend(p.time);
      CH.syncing = false;
    });
  });
}

// Periyot değişince zaman aralığı korunmaz: son N mum sabit genişlikte gösterilir
const LAST_BARS = {'1h': 120, '2h': 120, '3h': 120, '4h': 120, D: 250, W: 150, M: 120};
function showLastBars() {
  const n = CH.bars.length, k = LAST_BARS[CH.interval] || 150;
  CH.main.timeScale().setVisibleLogicalRange({from: Math.max(0, n - k), to: n + 5});
}

function applyRange() {
  const ts = CH.main.timeScale(), bars = CH.bars;
  if (CH.range === 'ALL' || !bars.length) { ts.fitContent(); return; }
  const lastT = bars.at(-1).time, intra = typeof lastT === 'number';
  const d = new Date(intra ? lastT * 1000 : Date.parse(lastT + 'T00:00:00Z'));
  if (CH.range === 'YTD') { d.setUTCMonth(0); d.setUTCDate(1); d.setUTCHours(0); }
  else { const [n, u] = [parseInt(CH.range), CH.range.slice(-1)]; u === 'Y' ? d.setUTCFullYear(d.getUTCFullYear() - n) : d.setUTCMonth(d.getUTCMonth() - n); }
  ts.setVisibleRange({from: intra ? Math.floor(d.getTime() / 1000) : d.toISOString().slice(0, 10), to: lastT});
}

// ---------- AL / SAT etiket katmanı ----------
let sigLayer = null, sigRaf = 0, sigRo = null;
function attachSignals(el) {
  if (sigRo) sigRo.disconnect();
  sigLayer = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  sigLayer.classList.add('sig-layer'); el.appendChild(sigLayer);
  const sched = () => { if (!sigRaf) sigRaf = requestAnimationFrame(renderSignals); };
  CH.main.timeScale().subscribeVisibleLogicalRangeChange(sched);
  CH.main.subscribeCrosshairMove(sched);
  sigRo = new ResizeObserver(sched); sigRo.observe(el);
  sched();
}
function renderSignals() {
  sigRaf = 0;
  if (!sigLayer || !CH.main || !sigLayer.isConnected) return;
  const el = sigLayer.parentElement, w = el.clientWidth - CH.main.priceScale('right').width();
  sigLayer.setAttribute('width', el.clientWidth); sigLayer.setAttribute('height', el.clientHeight);
  const fs = CH.signalSize || 14, padX = fs * 0.55, h = fs + 8, tip = fs * 0.45;
  let out = `<defs><filter id="sshadow" x="-20%" y="-20%" width="140%" height="160%"><feDropShadow dx="0" dy="1" stdDeviation="1.2" flood-opacity=".35"/></filter><clipPath id="sclip"><rect width="${Math.max(0, w)}" height="${el.clientHeight}"/></clipPath></defs><g clip-path="url(#sclip)">`;
  // AlphaTrend dolgusu (Pine fill(k1, k2, color1)): her mum aralığı için iki çizgi arası dörtgen
  const F = CH.atFill;
  if (F) {
    const ts = CH.main.timeScale(), ps = CH.priceSeries;
    let px = null;
    for (let i = 0; i < F.times.length; i++) {
      const x = ts.timeToCoordinate(F.times[i]);
      const ok = x != null && F.at[i] != null && F.at2[i] != null;
      const cur = ok ? [x, ps.priceToCoordinate(F.at[i]), ps.priceToCoordinate(F.at2[i])] : null;
      if (cur && px && x > -20 && px[0] < w + 20 && cur[1] != null && px[1] != null) {
        out += `<path d="M${px[0]},${px[1]}L${cur[0]},${cur[1]}L${cur[0]},${cur[2]}L${px[0]},${px[2]}Z" fill="${F.col[i]}" fill-opacity=".45"/>`;
      }
      px = cur;
    }
  }
  for (const sg of CH.signals) {
    const x = CH.main.timeScale().timeToCoordinate(sg.time), y = CH.priceSeries.priceToCoordinate(sg.price);
    if (x == null || y == null || x < -50 || x > w + 50) continue;
    const sfs = sg.size || fs;  // etiket başına yazı boyutu
    const lh = sfs + 8, tp = sfs * 0.45, off = sg.offset || 0;  // off: noktadan ek uzaklık (çakışmayı önler)
    const text = sg.text || (sg.buy ? 'AL' : 'SAT'), bw = text.length * sfs * 0.62 + padX * 2;
    const fill = sg.fill || (sg.buy ? '#0022FC' : '#800000');
    // AL: ok yukarıyı gösterir, kutu noktanın altında (labelup); SAT: tersi (labeldown)
    const yy = sg.buy ? y + off : y - off;
    const by = sg.buy ? yy + tp : yy - tp - lh;
    const arrow = sg.buy ? `M${x - tp},${yy + tp + 0.5}L${x},${yy}L${x + tp},${yy + tp + 0.5}Z`
                         : `M${x - tp},${yy - tp - 0.5}L${x},${yy}L${x + tp},${yy - tp - 0.5}Z`;
    if (sg.outline) {
      // standart indikatör sinyali: içi boş, çerçeveli
      out += `<path d="${arrow}" fill="${fill}"/><rect x="${x - bw / 2}" y="${by}" width="${bw}" height="${lh}" rx="4" fill="${css('--surface-1')}" stroke="${fill}" stroke-width="1.5"/>
        <text x="${x}" y="${by + lh / 2}" fill="${fill}" font-size="${sfs}" font-weight="600" text-anchor="middle" dominant-baseline="central">${esc(text)}</text>`;
    } else {
      // sistem işlemi: dolu, beyaz halkalı, gölgeli
      if (off) out += `<line x1="${x}" y1="${y}" x2="${x}" y2="${yy}" stroke="${fill}" stroke-width="1.5" stroke-dasharray="2 2"/>`;
      out += `<path d="${arrow}" fill="${fill}"/><rect x="${x - bw / 2}" y="${by}" width="${bw}" height="${lh}" rx="5" fill="${fill}" stroke="#fff" stroke-width="2" filter="url(#sshadow)"/>
        <text x="${x}" y="${by + lh / 2}" fill="#fff" font-size="${sfs}" font-weight="800" text-anchor="middle" dominant-baseline="central">${esc(text)}</text>`;
    }
  }
  sigLayer.innerHTML = out + '</g>';
}

// ---------- gösterge satırı ----------
function fmtTime(t) {
  if (typeof t !== 'number') return t.split('-').reverse().join('.');
  const d = new Date(t * 1000), p = n => String(n).padStart(2, '0');  // İstanbul saatine kaydırılmış UTC
  return `${p(d.getUTCDate())}.${p(d.getUTCMonth() + 1)}.${d.getUTCFullYear()} ${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`;
}
function updateLegend(time) {
  const bars = CH.bars; if (!bars.length) return;
  let i = time ? bars.findIndex(b => b.time === time) : bars.length - 1; if (i < 0) i = bars.length - 1;
  const b = bars[i], p = i ? bars[i - 1].close : b.open, ch = b.close / p - 1;
  const f = v => fmtNum(v, priceDp()), cls = ch >= 0 ? 'up' : 'down';
  const info = isPair(CH.ticker) ? {name: 'oran: ' + CH.ticker.split('/').join(' ÷ ')} : companies.find(c => c.ticker === CH.ticker);
  $('#ch-legend').innerHTML = `<b>${esc(CH.ticker)}</b> <span class="muted">${esc(info?.name || '')} · ${INTERVAL_NAME[CH.interval]}</span>
    <span class="ohlc">${fmtTime(b.time)}
    A <b class="${cls}">${f(b.open)}</b> Y <b class="${cls}">${f(b.high)}</b> D <b class="${cls}">${f(b.low)}</b> K <b class="${cls}">${f(b.close)}</b>
    <b class="${cls}">${ch >= 0 ? '+' : ''}${fmtPct(ch, 2).replace('-%', '−%')}</b> ${isPair(CH.ticker) ? '' : `<span class="muted">Hacim</span> <b>${fmtTL(b.volume)}</b>`}</span>`;
}

// ---------- izleme listesi ----------
const WL_KEY = 'watchlist';
const wl = () => JSON.parse(localStorage.getItem(WL_KEY) || '["THYAO","ASELS","BIMAS","ARCLK"]');
async function renderWatchlist() {
  const list = wl();
  renderFavSide();  // üstteki ☆ ve sağdaki favori listesi aynı listeyi gösterir
  $('#wl-add').textContent = list.includes(CH.ticker) ? '− Çıkar' : '+ Ekle';
  const box = $('#wl-items');
  box.innerHTML = list.map(t => `<div class="wl-row ${t === CH.ticker ? 'sel' : ''}" data-t="${t}"><b>${t}</b><span class="num" data-p>…</span><span class="num" data-c></span></div>`).join('')
    || '<div class="muted" style="padding:10px">Liste boş</div>';
  if (!list.length) return;
  try {
    const q = await api('/api/quotes?t=' + list.join(','));
    q.forEach(r => { const row = box.querySelector(`[data-t="${r.ticker}"]`); if (!row) return;
      row.querySelector('[data-p]').textContent = fmtNum(r.close);
      const c = row.querySelector('[data-c]'); c.textContent = r.change == null ? '—' : (r.change >= 0 ? '+' : '') + fmtPct(r.change, 2).replace('-%', '−%');
      c.className = 'num ' + (r.change >= 0 ? 'up' : 'down'); });
  } catch (e) { /* fiyatlar sonra gelir */ }
}
function renderSymbolInfo() {
  const c = companies.find(x => x.ticker === CH.ticker);
  $('#sym-info').innerHTML = c ? `<div class="si-name">${esc(c.name)}</div><div class="muted">${esc(c.sector)}</div>
    <div class="si-row"><span>Piyasa değeri</span><b class="num">${c.market_cap_mn ? fmtTL(c.market_cap_mn * 1e6) + ' ₺' : '—'}</b></div>
    ${c.has_data ? `<button class="btn" id="si-open" style="width:100%;margin-top:10px">Temel analizi aç</button>` : '<div class="muted" style="margin-top:8px">Mali tablo verisi yok</div>'}` : '';
  $('#si-open')?.addEventListener('click', () => window.open('/#' + CH.ticker, '_blank'));
}

// ---------- açma ----------
async function chartOpen(t) {
  CH.ticker = t; localStorage.setItem('ch-last', t); $('#search').value = t;
  history.replaceState(null, '', '/chart?s=' + encodeURIComponent(t));
  document.title = t + ' · Grafik · BIST Analiz';
  $('#ch-legend').innerHTML = `<b>${esc(t)}</b> <span class="muted">yükleniyor…</span>`;
  destroyCharts(); renderSymbolInfo(); renderWatchlist();
  let d;
  try { d = await fetchPrices(t); } catch (e) { $('#ch-panes').innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  if (CH.ticker !== t) return;
  CH.raw = d.bars;
  CH.dailyError = d.error || '';
  if (isIntra() && !(await ensureIntraday(t))) return;
  updateIntervalUi();
  renderChart();
}
function chartRefreshTheme() { if (CH.ticker && CH.raw.length) renderChart(); }

// ---------- kontroller ----------
function seg(id, key, cb) {
  document.querySelectorAll(`#${id} button`).forEach(b => b.addEventListener('click', () => {
    CH[key] = b.dataset.v; document.querySelectorAll(`#${id} button`).forEach(x => x.classList.toggle('on', x === b)); cb(); }));
}
function updateIntervalUi() {
  const intra = isIntra();
  // saatlik veride $ / BIST 100 birimi yok
  if (intra && CH.unit !== 'close') { CH.unit = 'close'; document.querySelectorAll('#ch-unit button').forEach(x => x.classList.toggle('on', x.dataset.v === 'close')); }
  document.querySelectorAll('#ch-unit button').forEach(x => x.disabled = intra && x.dataset.v !== 'close');
  $('#ch-warn').textContent = intra ? 'Saatlik: Yahoo Finance, ~15 dk gecikmeli' : (CH.dailyError || '');
  $('#ch-note').textContent = intra
    ? 'Saatlik veri: gerçek açılış, temettü/bölünme düzeltmesiz (günlük grafikle farklı görünebilir) · Saat: İstanbul'
    : 'Düzeltilmiş fiyat · Açılış = önceki kapanış (kaynakta açılış yok)';
}
seg('ch-interval', 'interval', async () => {
  if (!CH.ticker) return;
  CH.range = null;  // aralık seçimini bırak; yeni periyotta son mumlar gösterilir
  document.querySelectorAll('#ch-range button').forEach(x => x.classList.remove('on'));
  if (isIntra() && !(await ensureIntraday(CH.ticker))) return;
  updateIntervalUi();
  CH.raw.length && renderChart();
});
$('#ch-type').addEventListener('change', e => { CH.type = e.target.value; localStorage.setItem('ch-type', CH.type); CH.raw.length && renderChart(); });
CH.type = localStorage.getItem('ch-type') || 'candle'; $('#ch-type').value = CH.type;
seg('ch-unit', 'unit', () => CH.raw.length && renderChart());
seg('ch-range', 'range', () => CH.main && applyRange());
$('#ch-ind-btn').addEventListener('click', e => { e.stopPropagation(); $('#ch-ind-menu').classList.toggle('hidden'); });
document.addEventListener('click', e => { if (!e.target.closest('#ch-ind-menu')) $('#ch-ind-menu').classList.add('hidden'); });
function renderIndMenu() {
  $('#ch-ind-menu').innerHTML = Object.keys(IND_DEF).map(k => {
    const col = P(k).color;
    return `<div class="ind-row"><label class="chk"><input type="checkbox" data-k="${k}" ${CH.ind[k] ? 'checked' : ''}>
      ${col ? `<i class="sw" style="background:${col}"></i>` : ''}${esc(indLabel(k))}</label>
      ${Object.keys(IND_DEF[k].p).length ? `<button class="gear" data-set="${k}" title="Ayarlar">⚙</button>` : ''}</div>`;
  }).join('');
}
renderIndMenu();
$('#ch-ind-menu').addEventListener('change', e => { CH.ind[e.target.dataset.k] = e.target.checked;
  localStorage.setItem('ch-ind', JSON.stringify(CH.ind)); CH.raw.length && renderChart(); });
$('#ch-ind-menu').addEventListener('click', e => { const b = e.target.closest('[data-set]'); if (b) { e.preventDefault(); openIndSettings(b.dataset.set); } });

// ---------- indikatör ayar penceresi ----------
function openIndSettings(k) {
  $('#ch-ind-menu').classList.add('hidden');
  const p = P(k), def = IND_DEF[k].p, dlg = $('#ind-dlg');
  dlg.querySelector('h3').textContent = `${IND_DEF[k].name} ayarları`;
  dlg.querySelector('.fields').innerHTML = Object.keys(def).map(f => {
    const [label, step = 1, min] = FIELD[f] || [f];
    if (typeof def[f] === 'boolean') return `<label class="chk fld"><input type="checkbox" name="${f}" ${p[f] ? 'checked' : ''}> ${label}</label>`;
    if (FIELD[f]?.[3]) return `<label class="fld"><span>${label}</span><select name="${f}">${Object.entries(FIELD[f][3]).map(([v, t]) =>
      `<option value="${v}" ${p[f] === v ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></label>`;
    if (f === 'color') return `<label class="fld"><span>${label}</span><input type="color" name="${f}" value="${p[f]}"></label>`;
    return `<label class="fld"><span>${label}</span><input type="number" name="${f}" value="${p[f]}" step="${step}" ${min != null ? `min="${min}"` : ''}></label>`;
  }).join('');
  dlg.dataset.k = k;
  placeIndDlg();
  dlg.returnValue = '';  // Esc önceki 'save' değerini taşımasın
  dlg._prev = {params: CH.params[k] ? {...CH.params[k]} : undefined, on: !!CH.ind[k]};
  dlg.showModal();
  if (dlg.classList.contains('moved')) clampIndDlg(false);  // ekran küçüldüyse içeri al
}
// ayar penceresindeki alanları oku (kaydet ve canlı önizleme ortak)
function readIndFields(k) {
  const def = IND_DEF[k].p, out = {};
  $('#ind-dlg').querySelectorAll('.fields input, .fields select').forEach(i => {
    const f = i.name;
    out[f] = typeof def[f] === 'boolean' ? i.checked : f === 'color' || i.tagName === 'SELECT' ? i.value : (Number.isFinite(+i.value) && i.value !== '' ? +i.value : def[f]);
    if (FIELD[f]?.[2] != null && typeof out[f] === 'number') out[f] = Math.max(FIELD[f][2], Number.isInteger(def[f]) && FIELD[f][1] === 1 ? Math.round(out[f]) : out[f]);
  });
  return out;
}
// görünür aralığı koruyarak yeniden çiz
function rerenderKeepView() {
  if (!CH.raw.length) return;
  CH.keepView = CH.main?.timeScale().getVisibleLogicalRange() || null;
  try { renderChart(); } finally { CH.keepView = null; }
}
// canlı önizleme: alan değişince grafik hemen güncellenir (İptal/Esc eski ayara döner)
let _prevT = 0;
$('#ind-dlg').addEventListener('input', () => {
  clearTimeout(_prevT);
  _prevT = setTimeout(() => { const k = $('#ind-dlg').dataset.k; CH.params[k] = readIndFields(k); CH.ind[k] = true; rerenderKeepView(); }, 120);
});
$('#ind-dlg').addEventListener('close', () => {
  const dlg = $('#ind-dlg'), k = dlg.dataset.k, act = dlg.returnValue;
  clearTimeout(_prevT);
  if (act === 'reset') delete CH.params[k];
  else if (act === 'save') CH.params[k] = readIndFields(k);
  else {  // İptal / Esc: önizlemeyi geri al
    const p = dlg._prev || {};
    if (p.params) CH.params[k] = p.params; else delete CH.params[k];
    CH.ind[k] = p.on;
    rerenderKeepView(); return;
  }
  localStorage.setItem('ch-params', JSON.stringify(CH.params));
  CH.ind[k] = true; localStorage.setItem('ch-ind', JSON.stringify(CH.ind));
  renderIndMenu();
  rerenderKeepView();
});
$('#ch-fit').addEventListener('click', () => CH.main && CH.main.timeScale().fitContent());
$('#wl-add').addEventListener('click', () => { const l = wl(), i = l.indexOf(CH.ticker);
  i >= 0 ? l.splice(i, 1) : l.push(CH.ticker); localStorage.setItem(WL_KEY, JSON.stringify(l)); renderWatchlist(); });
$('#wl-items').addEventListener('click', e => { const r = e.target.closest('[data-t]'); if (r) chartOpen(r.dataset.t); });

// ---------- sağ panel aç/kapat ve favoriler (favoriler = izleme listesi, ana sayfayla ortak 'watchlist') ----------
function setSide(on) {
  $('#side').classList.toggle('off', !on);
  $('#side-btn').classList.toggle('on', on);
  localStorage.setItem('ch-side', on ? '1' : '0');  // grafik autoSize ile boşalan alana genişler
}
$('#side-btn').addEventListener('click', () => setSide($('#side').classList.contains('off')));
$('#side-close').addEventListener('click', () => setSide(false));
setSide(localStorage.getItem('ch-side') !== '0');

let FAV_MKT = {}, favTimer = null;
const favPct = v => v == null ? '—' : (v >= 0 ? '+' : '−') + Math.abs(v * 100).toLocaleString('tr-TR', {minimumFractionDigits: 2, maximumFractionDigits: 2}) + '%';
const favPx = v => v == null ? '…' : v.toLocaleString('tr-TR', {minimumFractionDigits: 2, maximumFractionDigits: 2});
function favStar() {
  const on = wl().includes(CH.ticker);
  $('#fav-star').textContent = on ? '★' : '☆';
  $('#fav-star').classList.toggle('on', on);
  $('#fav-star').title = on ? 'Favorilerden çıkar' : 'Favorilere ekle';
}
function renderFavSide() {
  favStar();
  if ($('#fav-side').classList.contains('hidden')) return;
  const list = wl().filter(t => !t.includes('/'));
  $('#fav-rows').innerHTML = list.map(t => {
    const m = FAV_MKT[t];
    return `<div class="fav-r ${t === CH.ticker ? 'sel' : ''}" data-t="${t}"><span><b>${t}</b><small>${m ? esc(m.name || '') : ''}</small></span>
      <span class="num">${favPx(m && m.price)}</span>
      <span class="num ${m && m.change != null ? (m.change >= 0 ? 'up' : 'down') : ''}">${favPct(m && m.change)}</span>
      <button class="x" data-x="${t}" title="Favorilerden çıkar">✕</button></div>`;
  }).join('') || '<div class="muted fav-note">Favori yok. Üstteki ☆ ile ekleyin.</div>';
}
async function loadFavMarket() {
  try {
    const d = await api('/api/market');
    FAV_MKT = Object.fromEntries((d.stocks || []).map(s => [s.ticker, s]));
    $('#fav-note').textContent = `Günlük getiri: önceki kapanışa göre · ${d.time || ''} · ${d.live ? '~15 dk gecikmeli' : 'son kapanış'}`;
  } catch (e) { $('#fav-note').textContent = 'Fiyatlar alınamadı: ' + e.message; }
  renderFavSide();
}
function setFavSide(on) {
  $('#fav-side').classList.toggle('hidden', !on);
  $('#fav-btn').classList.toggle('on', on);
  localStorage.setItem('ch-fav', on ? '1' : '0');
  clearInterval(favTimer);
  if (on) { renderFavSide(); loadFavMarket(); favTimer = setInterval(loadFavMarket, 60000); }
}
$('#fav-btn').addEventListener('click', () => setFavSide($('#fav-side').classList.contains('hidden')));
$('#fav-close').addEventListener('click', () => setFavSide(false));
$('#fav-star').addEventListener('click', () => {
  const l = wl(), i = l.indexOf(CH.ticker);
  if (!CH.ticker) return;
  i >= 0 ? l.splice(i, 1) : l.push(CH.ticker);
  localStorage.setItem(WL_KEY, JSON.stringify(l));
  renderWatchlist();
});
$('#fav-rows').addEventListener('click', e => {
  const x = e.target.closest('[data-x]');
  if (x) { e.stopPropagation(); localStorage.setItem(WL_KEY, JSON.stringify(wl().filter(t => t !== x.dataset.x))); renderWatchlist(); return; }
  const r = e.target.closest('[data-t]'); if (r) chartOpen(r.dataset.t);
});
// esc/api chart.html'deki sonraki betikte tanımlı: açılışı sayfa yüklenince yap
document.addEventListener('DOMContentLoaded', () => setFavSide(localStorage.getItem('ch-fav') === '1'));

// ---------- DİP işaretleri (araştırma girdisi; sunucuda ~/.bist_analiz/drawings/dips.json) ----------
const TF_SHORT = {'1h': '1s', '2h': '2s', '3h': '3s', '4h': '4s', '1d': 'G', '1w': 'H', '1mo': 'A'};
window.onDipsSynced = d => {
  if (!d || d.count == null) return;
  const hh = (d.updated || '').slice(11, 16);
  $('#dip-info').innerHTML = d.count ? `<b>${d.count}</b> işaret · <b>${d.tickers}</b> hisse · kaydedildi ${hh}` : 'Henüz işaret yok. Soldaki yeşil üçgenle dip mumlarına tıklayın.';
  const by = {};
  for (const x of d.dips) (by[x.ticker] ||= []).push(x);
  $('#dip-list').innerHTML = Object.entries(by).map(([t, xs]) => {
    const tfs = [...new Set(xs.map(x => TF_SHORT[x.tf] || x.tf))].join(', ');
    return `<div class="dip-row" data-t="${t}"><b>${t}</b><span class="muted">${xs.length} dip · ${tfs}</span></div>`;
  }).join('');
};
$('#dip-list').addEventListener('click', e => { const r = e.target.closest('[data-t]'); if (r) chartOpen(r.dataset.t); });
$('#dip-send').addEventListener('click', async e => {
  const b = e.currentTarget; b.disabled = true; b.textContent = 'Gönderiliyor…';
  const d = await Draw.pushAll();
  b.textContent = d ? '✓ Gönderildi' : '✗ Hata'; setTimeout(() => { b.textContent = '📤 Gönder'; b.disabled = false; }, 2000);
});
api('/api/dips').then(window.onDipsSynced).catch(() => {});

// ---------- ayar penceresini sürükleme (başlıktan tut) · konum hatırlanır ----------
const DLG_POS = 'ind-dlg-pos';
function placeIndDlg() {
  const dlg = $('#ind-dlg'), pos = JSON.parse(localStorage.getItem(DLG_POS) || 'null');
  if (!pos) { dlg.classList.remove('moved'); dlg.style.left = dlg.style.top = ''; return; }
  dlg.classList.add('moved'); dlg.style.left = pos.x + 'px'; dlg.style.top = pos.y + 'px';
}
function clampIndDlg(save) {
  const dlg = $('#ind-dlg'), r = dlg.getBoundingClientRect();
  const x = Math.max(0, Math.min(r.left, innerWidth - r.width)), y = Math.max(0, Math.min(r.top, innerHeight - r.height));  // tamamı ekranda kalsın
  dlg.style.left = x + 'px'; dlg.style.top = y + 'px';
  if (save) localStorage.setItem(DLG_POS, JSON.stringify({x, y}));
}
$('#ind-dlg h3').addEventListener('pointerdown', e => {
  const dlg = $('#ind-dlg'), r = dlg.getBoundingClientRect(), dx = e.clientX - r.left, dy = e.clientY - r.top;
  dlg.classList.add('moved'); dlg.style.left = r.left + 'px'; dlg.style.top = r.top + 'px';
  const h3 = e.currentTarget; h3.setPointerCapture(e.pointerId); e.preventDefault();
  const move = ev => { dlg.style.left = ev.clientX - dx + 'px'; dlg.style.top = ev.clientY - dy + 'px'; };
  const up = () => { h3.removeEventListener('pointermove', move); h3.removeEventListener('pointerup', up); clampIndDlg(true); };
  h3.addEventListener('pointermove', move); h3.addEventListener('pointerup', up);
});
$('#ind-dlg h3').addEventListener('dblclick', () => { localStorage.removeItem(DLG_POS); placeIndDlg(); });  // çift tık: ortala
