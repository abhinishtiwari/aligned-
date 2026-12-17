import { h, s, clamp, reducedMotion } from './dom.js';

let uid = 0;
const toneOf = v => (v >= 78 ? 'is-hi' : v >= 58 ? 'is-mid' : 'is-low');
const stateWord = v => (v >= 78 ? 'High' : v >= 58 ? 'Mid' : 'Low');

// Smooth Catmull-Rom -> Cubic Bezier path builder (produces organic, flowing waves like Image 4)
function smoothPath(pts) {
  if (!pts.length) return '';
  if (pts.length === 1) return `M ${pts[0][0]} ${pts[0][1]}`;
  let d = `M ${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] || pts[i];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[i + 2] || p2;
    const cp1x = p1[0] + (p2[0] - p0[0]) / 6;
    const cp1y = p1[1] + (p2[1] - p0[1]) / 6;
    const cp2x = p2[0] - (p3[0] - p1[0]) / 6;
    const cp2y = p2[1] - (p3[1] - p1[1]) / 6;
    d += ` C ${cp1x.toFixed(1)} ${cp1y.toFixed(1)}, ${cp2x.toFixed(1)} ${cp2y.toFixed(1)}, ${p2[0].toFixed(1)} ${p2[1].toFixed(1)}`;
  }
  return d;
}

// Warm studio score dial: soft cream face, terracotta-coral score arc, and pastel sage-teal projected arc.
export function ring(score, projected = null, label = 'MATCH') {
  const cx = 80, R = 64, C = 2 * Math.PI * R;
  const svg = s('svg', { class: 'ring', viewBox: '0 0 160 160', role: 'img', 'aria-label': `Match score ${score} out of 100` });
  svg.append(
    s('circle', { class: 'bezel', cx, cy: cx, r: 77 }),
    s('circle', { class: 'groove-lip', cx, cy: cx, r: R + 8.5, fill: 'none', 'stroke-width': 1 }),
    s('circle', { class: 'face', cx, cy: cx, r: R - 8 }));
  const g = s('g', { transform: `rotate(-90 ${cx} ${cx})` });
  g.append(s('circle', { class: 'track', cx, cy: cx, r: R, fill: 'none', 'stroke-width': 11 }));
  const proj = s('circle', { class: 'proj', cx, cy: cx, r: R, fill: 'none', 'stroke-width': 11, 'stroke-dasharray': `0 ${C}` });
  const val = s('circle', { class: 'val', cx, cy: cx, r: R, fill: 'none', 'stroke-width': 11, 'stroke-dasharray': `0 ${C}` });
  g.append(proj, val);
  svg.append(g);
  const num = s('text', { class: 'num', x: cx, y: 88, 'text-anchor': 'middle' }, String(score));
  svg.append(num, s('text', { class: 'lab', x: cx, y: 106, 'text-anchor': 'middle' }, label));

  let curVal = score, animRaf = 0;
  const paint = (v, p) => {
    val.setAttribute('stroke-dasharray', `${(clamp(v) / 100) * C} ${C}`);
    proj.setAttribute('stroke-dasharray', p != null && p > v ? `${(clamp(p) / 100) * C} ${C}` : `0 ${C}`);
  };
  svg.setScore = (v, p = projected) => {
    cancelAnimationFrame(animRaf);
    svg.setAttribute('aria-label', `Match score ${v} out of 100`);
    paint(v, p);
    if (reducedMotion() || curVal === v) {
      curVal = v;
      num.textContent = String(v);
      return;
    }
    const start = curVal, t0 = performance.now(), dur = 400;
    const step = now => {
      const k = Math.min(1, (now - t0) / dur);
      const eased = 1 - Math.pow(1 - k, 3);
      curVal = Math.round(start + (v - start) * eased);
      num.textContent = String(curVal);
      if (k < 1) animRaf = requestAnimationFrame(step);
    };
    animRaf = requestAnimationFrame(step);
  };
  requestAnimationFrame(() => requestAnimationFrame(() => paint(score, projected)));
  return svg;
}

// Smooth spline trajectory pill with colored milestone dots (rose -> amber -> sage-teal) & soft pastel area fill
export function scoreTrend(fromScore, toScore, { compact = false, text = '' } = {}) {
  const a = clamp(fromScore), b = clamp(toScore), diff = b - a;
  const W = compact ? 132 : 104, H = compact ? 22 : 30;
  const pts = diff > 0
    ? [[7, H - 6], [Math.round(W * 0.36), H - 8], [Math.round(W * 0.66), Math.round(H * 0.42)], [W - 7, 6]]
    : [[7, Math.round(H * 0.55)], [Math.round(W * 0.5), Math.round(H * 0.45)], [W - 7, Math.round(H * 0.5)]];
  const d = smoothPath(pts);
  const gid = `tr-fill-${++uid}`;
  const runner = !reducedMotion() && diff > 0
    ? s('circle', { class: 'tr-runner', r: compact ? 2.2 : 2.5 },
        s('animateMotion', { dur: '2.4s', repeatCount: 'indefinite', path: d }))
    : null;
  const svg = s('svg', { class: compact ? `live-trend ${diff < 0 ? 'down' : ''}`.trim() : null, viewBox: `0 0 ${W} ${H}`, 'aria-hidden': 'true' },
    s('defs', {},
      s('linearGradient', { id: gid, x1: '0', y1: '0', x2: '0', y2: '1' },
        s('stop', { offset: '0%', 'stop-color': '#252722', 'stop-opacity': '0.24' }),
        s('stop', { offset: '100%', 'stop-color': '#252722', 'stop-opacity': '0.01' }))),
    !compact ? s('path', { d: `${d} L ${W - 7} ${H - 2} L 7 ${H - 2} Z`, fill: `url(#${gid})` }) : null,
    s('path', { class: 'tr-path', d }),
    runner,
    s('circle', { cx: pts[0][0], cy: pts[0][1], r: 2.6, fill: a < 65 ? '#B94C43' : '#E0911B' }),
    pts.length > 3 ? s('circle', { cx: pts[2][0], cy: pts[2][1], r: 2.5, fill: '#E0911B' }) : null,
    s('circle', { cx: pts[pts.length - 1][0], cy: pts[pts.length - 1][1], r: 3.1, fill: '#252722' }));
  if (compact) return svg;
  const label = text || (diff > 0 ? `${a} → ${b} (+${diff})` : `${a} / 100`);
  return h('span', { class: `score-trend tnum ${diff <= 0 ? 'is-flat' : ''}`.trim(), title: 'Projected score gain after applying edits' }, svg, h('span', { text: label }));
}

// Interactive Smooth Cubic-Spline Wave Chart (Image 4 Style: soft pastel area fill, colored milestone dots,
// vertical guide drop line, and interactive floating callout badge — replaces flat bar stacks & spider radars!)
export function splineChart(items, { showTarget = false, showList = true } = {}) {
  const data = (items || []).filter(d => d && (d.label || d.area)).map(d => ({
    label: d.label || d.area,
    shortLabel: shortAxis(d.label || d.area),
    value: clamp(d.score ?? d.you ?? 0),
    target: d.job != null ? clamp(d.job) : null,
    sub: d.sub || (Array.isArray(d.why) ? d.why[0] : '') || '',
  }));
  if (!data.length) return h('div');

  const W = 460, H = 196;
  const padL = 28, padR = 28, padT = 34, padB = 30;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const xAt = i => (data.length === 1 ? W / 2 : padL + (i / (data.length - 1)) * plotW);
  const yAt = v => padT + ((100 - clamp(v)) / 100) * plotH;

  const pts = data.map((d, i) => [xAt(i), yAt(d.value)]);
  const curveD = smoothPath(pts);
  const areaD = `${curveD} L ${pts[pts.length - 1][0].toFixed(1)} ${(padT + plotH).toFixed(1)} L ${pts[0][0].toFixed(1)} ${(padT + plotH).toFixed(1)} Z`;

  const areaGradId = `sp-area-${++uid}`;
  const strokeGradId = `sp-stroke-${uid}`;

  // Default highlight at the peak node (just like Image 4's peak callout)
  let activeIdx = 0;
  data.forEach((d, i) => { if (d.value >= data[activeIdx].value) activeIdx = i; });

  const guideLine = s('line', {
    class: 'spline-guide',
    x1: pts[activeIdx][0], y1: pts[activeIdx][1],
    x2: pts[activeIdx][0], y2: padT + plotH,
  });

  const callDot = h('i', { class: toneOf(data[activeIdx].value) });
  const callVal = h('b', { class: 'tnum' });
  const callMeta = h('span');
  const callout = h('div', { class: 'spline-callout' }, callDot, callVal, callMeta);

  const svg = s('svg', { class: 'spline-svg', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': 'Smooth score curve across factors' },
    s('defs', {},
      s('linearGradient', { id: areaGradId, x1: '0', y1: '0', x2: '0', y2: '1' },
        s('stop', { offset: '0%', 'stop-color': '#252722', 'stop-opacity': '0.24' }),
        s('stop', { offset: '55%', 'stop-color': '#9DB2FF', 'stop-opacity': '0.14' }),
        s('stop', { offset: '100%', 'stop-color': '#FAFAF8', 'stop-opacity': '0.0' })),
      s('linearGradient', { id: strokeGradId, x1: '0', y1: '0', x2: '1', y2: '0' },
        s('stop', { offset: '0%', 'stop-color': '#B94C43' }),
        s('stop', { offset: '50%', 'stop-color': '#A18B70' }),
        s('stop', { offset: '100%', 'stop-color': '#66836B' }))),
    ...[25, 55, 85].map(lv => s('line', { class: 'spline-grid-line', x1: padL, y1: yAt(lv), x2: W - padR, y2: yAt(lv) })));

  if (showTarget && data.some(d => d.target != null)) {
    const tPts = data.map((d, i) => [xAt(i), yAt(d.target ?? 75)]);
    svg.append(s('path', { class: 'spline-target-path', d: smoothPath(tPts) }));
  }

  const mainPath = s('path', { class: 'spline-main-path', d: curveD });
  mainPath.setAttribute('stroke', `url(#${strokeGradId})`);
  svg.append(s('path', { d: areaD, fill: `url(#${areaGradId})` }), guideLine, mainPath);

  const nodeCircles = data.map((d, i) => {
    const c = s('circle', {
      class: `spline-node ${toneOf(d.value)}`,
      cx: pts[i][0], cy: pts[i][1],
      r: i === activeIdx ? 5.4 : 4.2,
    }, s('title', {}, `${d.label}: ${d.value}%${d.target != null ? ` (Target ${d.target}%)` : ''}`));
    c.addEventListener('pointerenter', () => selectNode(i));
    c.addEventListener('click', () => selectNode(i));
    svg.append(
      c,
      s('text', { class: 'spline-xlab', x: pts[i][0], y: H - 8, 'text-anchor': 'middle' }, d.shortLabel));
    return c;
  });

  function selectNode(idx) {
    activeIdx = idx;
    const item = data[idx];
    guideLine.setAttribute('x1', String(pts[idx][0]));
    guideLine.setAttribute('x2', String(pts[idx][0]));
    guideLine.setAttribute('y1', String(pts[idx][1]));
    nodeCircles.forEach((c, j) => c.setAttribute('r', j === idx ? '5.6' : '4.2'));
    callDot.className = toneOf(item.value);
    callVal.textContent = `${item.value}%`;
    callMeta.textContent = `${item.shortLabel} · ${item.target != null ? `Target ${item.target}%` : stateWord(item.value)}`;
  }
  selectNode(activeIdx);

  const wrapEl = h('div', { class: 'spline-wrap' }, callout, svg);
  if (!showList) return wrapEl;

  const metaList = h('div', { class: 'spline-meta-list tnum' }, data.map((d, i) =>
    h('div', { class: 'spline-meta-item', onpointerenter: () => selectNode(i) },
      h('span', {}, h('i', { class: toneOf(d.value) }), d.label),
      h('b', { text: d.target != null ? `${d.value}% / ${d.target}%` : `${d.value}%` }))));

  return h('div', {}, wrapEl, metaList);
}

// Compact smooth spline wave (replaces thin flat progress bars across KPIs, Bullets, Roadmap & Distribution strips)
export function miniWave(pct = 0, { inline = false } = {}) {
  const v = clamp(pct);
  const W = inline ? 96 : 164, H = inline ? 22 : 28;
  const endY = Math.round(H - 5 - (v / 100) * (H - 10));
  const midY = Math.round(H - 5 - (Math.max(12, v * 0.58) / 100) * (H - 10));
  const startY = H - 5;
  const pts = [
    [5, startY],
    [Math.round(W * 0.34), Math.min(H - 4, startY - 2)],
    [Math.round(W * 0.66), midY],
    [W - 6, endY],
  ];
  const d = smoothPath(pts);
  const gid = `mw-${++uid}`;
  const endColor = v >= 78 ? '#252722' : v >= 58 ? '#E0911B' : '#B94C43';
  return s('svg', { class: inline ? 'mini-wave-inline' : 'mini-wave', viewBox: `0 0 ${W} ${H}`, 'aria-hidden': 'true' },
    s('defs', {},
      s('linearGradient', { id: gid, x1: '0', y1: '0', x2: '0', y2: '1' },
        s('stop', { offset: '0%', 'stop-color': endColor, 'stop-opacity': '0.22' }),
        s('stop', { offset: '100%', 'stop-color': endColor, 'stop-opacity': '0.0' }))),
    s('path', { d: `${d} L ${W - 6} ${H - 2} L 5 ${H - 2} Z`, fill: `url(#${gid})` }),
    s('path', { d, fill: 'none', stroke: endColor, 'stroke-width': 2.2, 'stroke-linecap': 'round' }),
    s('circle', { cx: pts[0][0], cy: pts[0][1], r: 2.3, fill: '#B94C43' }),
    s('circle', { cx: pts[2][0], cy: pts[2][1], r: 2.3, fill: '#E0911B' }),
    s('circle', { cx: pts[3][0], cy: pts[3][1], r: 3, fill: endColor, stroke: '#FFFFFF', 'stroke-width': 1.4 }));
}

// Keep radar() exported as an alias to splineChart(..., { showTarget: true }) so any caller gets the smooth spline wave!
export function radar(items) {
  return splineChart(items, { showTarget: true, showList: true });
}

// Smooth spline summary strip (replaces flat segmented matchBar with a smooth curve + clean counts)
// One bar split by the three labels (green / amber / red), with the counts. Every width is a real share of the total.
export function matchBar(met, part, miss, labels = ['Demonstrated', 'Mentioned only', 'Not found']) {
  const total = Math.max(1, met + part + miss);
  const seg = (n, cls) => (n ? h('i', { class: `mb-seg ${cls}`, style: { flex: `${n} 1 0` } }) : null);
  return h('div', { class: 'match-bar-wrap stacked' },
    h('div', { class: 'match-bar', role: 'img', 'aria-label': `${met} ${labels[0]}, ${part} ${labels[1]}, ${miss} ${labels[2]} out of ${total}` },
      seg(met, 'is-met'), seg(part, 'is-part'), seg(miss, 'is-miss')),
    h('div', { class: 'match-legend tnum' },
      h('span', { class: 'ml-met' }, h('i'), `${met} ${labels[0]}`),
      h('span', { class: 'ml-part' }, h('i'), `${part} ${labels[1]}`),
      h('span', { class: 'ml-miss' }, h('i'), `${miss} ${labels[2]}`)));
}

function shortAxis(label) {
  const s0 = String(label || '').trim();
  const map = {
    'Requirements met': 'Reqs',
    'Job keywords': 'Keywords',
    'Experience depth': 'Exp',
    'Bullet impact': 'Impact',
    'ATS readability': 'ATS',
    'Writing clarity': 'Clarity',
    'React & Next.js': 'React',
    'Web Performance': 'Perf',
    'Automated Testing': 'Testing',
    'APIs & Postgres': 'APIs',
    'Cloud & CI/CD': 'Cloud',
  };
  if (map[s0]) return map[s0];
  return s0.split(/\s+/)[0].slice(0, 8);
}

// ---------------------------------------------------------------- bar chart for gaps (numbers come from the labels, passed in)
// rows: [{ label, value 0-100, tone: 'met' | 'part' | 'miss', note }]
export function barChart(rows, { caption = '' } = {}) {
  return h('div', { class: 'bars', role: 'list', 'aria-label': caption || 'Skill gaps' },
    rows.map(r => h('div', { class: `bar-row tone-${r.tone}`, role: 'listitem' },
      h('span', { class: 'bar-name', text: r.label }),
      h('span', { class: 'bar-track', 'aria-hidden': 'true' }, h('i', { style: { width: `${Math.max(3, clamp(r.value))}%` } })),
      h('span', { class: 'bar-note tnum', text: r.note || `${clamp(r.value)}` }))));
}

// ---------------------------------------------------------------- readiness over time (points from the server's saved history)
// points: [{ at (unix seconds), score 0-100 }]
export function lineChart(points, { caption = 'Readiness over time' } = {}) {
  const W = 560, H = 210, L = 38, R = 18, T = 16, B = 34;
  const pts = [...points].sort((a, b) => a.at - b.at);
  const t0 = pts[0]?.at ?? 0, span = Math.max(1, (pts.at(-1)?.at ?? 0) - t0);
  const evenly = pts.length < 2 || span < 60;   // all on one day: spread the points out so they can be seen
  const x = (p, i) => L + (evenly ? (pts.length < 2 ? 0.5 : i / (pts.length - 1)) : (p.at - t0) / span) * (W - L - R);
  const y = v => T + (1 - clamp(v) / 100) * (H - T - B);
  const xy = pts.map((p, i) => [x(p, i), y(p.score)]);
  const grid = [0, 25, 50, 75, 100].map(v => s('g', {},
    s('line', { x1: L, x2: W - R, y1: y(v), y2: y(v), class: 'lc-grid' }),
    s('text', { x: L - 8, y: y(v) + 4, class: 'lc-tick', 'text-anchor': 'end' }, String(v))));
  const fmt = secs => new Date(secs * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
  const first = pts[0], last = pts.at(-1);
  return h('figure', { class: 'linechart' },
    s('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': `${caption}: ${pts.map(p => `${p.score} on ${fmt(p.at)}`).join(', ')}` },
      ...grid,
      xy.length > 1 ? s('path', { d: smoothPath(xy), class: 'lc-line', fill: 'none' }) : null,
      ...xy.map(([px, py], i) => s('circle', { cx: px, cy: py, r: i === xy.length - 1 ? 5 : 3.5, class: i === xy.length - 1 ? 'lc-dot now' : 'lc-dot' })),
      first ? s('text', { x: xy[0][0], y: H - 10, class: 'lc-tick', 'text-anchor': pts.length > 1 ? 'start' : 'middle' }, fmt(first.at)) : null,
      last && pts.length > 1 ? s('text', { x: xy.at(-1)[0], y: H - 10, class: 'lc-tick', 'text-anchor': 'end' }, fmt(last.at)) : null),
    h('figcaption', { class: 'src-note', text: `${caption}. Each point is the match score after a change you saved. Calculated by code.` }));
}
