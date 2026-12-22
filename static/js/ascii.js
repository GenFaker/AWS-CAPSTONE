/* Live ASCII texture behind the page. The source is a slow, procedurally generated light
   field (no video or image), sampled per character cell and drawn as glyphs:
   "dusk" on the log in and sign-up pages, a faint "sky" texture everywhere else. */
'use strict';

(() => {
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const mode = document.body.classList.contains('auth-page') ? 'dusk' : 'sky';
  const canvas = document.createElement('canvas');
  canvas.className = `ascii-bg ascii-${mode}`;
  canvas.setAttribute('aria-hidden', 'true');
  document.body.prepend(canvas);
  const ctx = canvas.getContext('2d');
  if (!ctx) { canvas.remove(); return; }

  let cols = 0, rows = 0, cw = 8, ch = 11, scale = 1;
  const measure = () => {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    [cw, ch] = w < 640 ? [7, 10] : [8, 11];
    cols = Math.ceil(w / cw); rows = Math.ceil(h / ch);
    scale = Math.min(devicePixelRatio || 1, 1.5);
    canvas.width = Math.round(w * scale); canvas.height = Math.round(h * scale);
  };
  new ResizeObserver(measure).observe(canvas);
  measure();

  const fract = n => n - Math.floor(n);
  const smooth = (a, b, x) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); };

  // The light field: a horizon glow, drifting cloud bands and a warm sun, all moving slowly.
  const sample = (u, v, t) => {
    const cloud = .5 + .5 * Math.sin(u * 6.2 + t * .35 + Math.sin(v * 3.1 - t * .2) * 1.6) * Math.sin(v * 9.5 - t * .25 + u * 2.3);
    const band = smooth(.25, .95, cloud) * smooth(.05, .55, 1 - v);
    const sunD = Math.hypot(u - (.72 + .06 * Math.sin(t * .05)), (v - .62) * 1.6);
    const sun = Math.max(0, 1 - sunD * 2.4);
    const horizon = smooth(.35, 1, v);
    let L = .22 + .45 * band + .5 * sun * sun + .12 * (1 - horizon);
    if (mode === 'dusk') L = L * .95 - .18 * horizon * (1 - sun);
    const warm = 60 * sun + 22 * band * (1 - v) - 10 * horizon;
    return [Math.min(1, Math.max(0, L)), warm];
  };

  const draw = time => {
    if (!cols) return;
    const t = time / 1000;
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    ctx.clearRect(0, 0, cols * cw, rows * ch);
    ctx.font = `500 ${ch - 1}px "Geist Mono", ui-monospace, Consolas, monospace`;
    ctx.textBaseline = 'top'; ctx.textAlign = 'center';
    for (let y = 0; y < rows; y++) {
      for (let x = 0; x < cols; x++) {
        const [L, warm] = sample(x / cols, y / rows, t);
        const k = fract(Math.sin(x * 127.1 + y * 311.7) * 43758.545);
        const cx = x * cw + cw / 2, cy = y * ch;
        if (mode === 'sky') {
          if (warm < 14 && L < .56) continue;
          if (L < .5) continue;
          ctx.fillStyle = L > .8 ? 'rgba(255,255,255,.34)' : 'rgba(130,150,170,.30)';
          ctx.fillText(k > .7 ? '+' : k > .35 ? ':' : '.', cx, cy);
        } else if (L < .27) {
          ctx.fillStyle = 'rgba(8,16,30,.52)'; ctx.fillRect(x * cw, cy, cw, ch);
          ctx.fillStyle = 'rgba(205,224,236,.5)'; ctx.fillText(':;1s5$:.'[Math.floor(k * 8 + L * 20) & 7], cx, cy);
        } else if (warm > 20 && L < .7) {
          ctx.fillStyle = `rgba(255,255,255,${.24 + (.7 - L) * .55})`; ctx.fillText('@0G8@6C0'[Math.floor(k * 3 + L * 14) & 7], cx, cy);
        } else if (L > .6) {
          if (k < .18) continue;
          ctx.fillStyle = 'rgba(255,255,255,.46)'; ctx.fillText('.', cx, cy - 2);
        } else if (k > .45) {
          ctx.fillStyle = 'rgba(255,255,255,.26)'; ctx.fillText(L < .4 ? ':' : '.', cx, cy - 1);
        }
      }
    }
  };

  let last = -1e9;
  const loop = now => {
    if (now - last >= 110) { last = now; draw(now); }
    requestAnimationFrame(loop);
  };
  if (reduce) { draw(0); new ResizeObserver(() => draw(0)).observe(canvas); }
  else requestAnimationFrame(loop);
})();
