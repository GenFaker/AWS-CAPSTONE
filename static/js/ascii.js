/* ASCII landscape behind every page: a dusk sky over dark hills. The source is a procedurally
   generated light field (no video or image), sampled per character cell and drawn as glyphs.
   The log in and sign-up pages animate the whole scene. Pages with content keep the hills and
   sun still, drawn softer, and only a few faint dots drift across the sky. */
'use strict';

(() => {
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const soft = !document.body.classList.contains('auth-page');
  const canvas = document.createElement('canvas');
  canvas.className = 'ascii-bg';
  canvas.setAttribute('aria-hidden', 'true');
  document.body.prepend(canvas);
  const screen = canvas.getContext('2d');
  const still = document.createElement('canvas');   // the hills and sun, drawn once per size
  let ctx = screen;
  if (!screen) { canvas.remove(); return; }

  let cols = 0, rows = 0, cw = 8, ch = 11, scale = 1;
  const measure = () => {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    [cw, ch] = w < 640 ? [7, 10] : [8, 11];
    cols = Math.ceil(w / cw); rows = Math.ceil(h / ch);
    scale = Math.min(devicePixelRatio || 1, 1.5);
    canvas.width = Math.round(w * scale); canvas.height = Math.round(h * scale);
    still.width = canvas.width; still.height = canvas.height;
  };

  const fract = n => n - Math.floor(n);
  const smooth = (a, b, x) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); };

  // The light field: a horizon glow, drifting cloud bands and a warm sun (t picks the moment).
  const sample = (u, v, t) => {
    const cloud = .5 + .5 * Math.sin(u * 6.2 + t * .35 + Math.sin(v * 3.1 - t * .2) * 1.6) * Math.sin(v * 9.5 - t * .25 + u * 2.3);
    const band = smooth(.25, .95, cloud) * smooth(.05, .55, 1 - v);
    const sunD = Math.hypot(u - (.72 + .06 * Math.sin(t * .05)), (v - .62) * 1.6);
    const sun = Math.max(0, 1 - sunD * 2.4);
    const horizon = smooth(.35, 1, v);
    let L = .22 + .45 * band + .5 * sun * sun + .12 * (1 - horizon);
    const lit = L;
    L = L * .95 - .18 * horizon * (1 - sun);
    const warm = 60 * sun + 22 * band * (1 - v) - 10 * horizon;
    return [Math.min(1, Math.max(0, L)), warm, lit];
  };

  let sky = [];   // cells of open sky, where the dots may drift
  const prepare = () => {
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    ctx.clearRect(0, 0, cols * cw, rows * ch);
    ctx.font = `500 ${ch - 1}px "Geist Mono", ui-monospace, Consolas, monospace`;
    ctx.textBaseline = 'top'; ctx.textAlign = 'center';
  };

  const draw = t => {
    prepare(); sky = [];
    for (let y = 0; y < rows; y++) {
      for (let x = 0; x < cols; x++) {
        const [L, warm] = sample(x / cols, y / rows, t);
        const k = fract(Math.sin(x * 127.1 + y * 311.7) * 43758.545);
        const cx = x * cw + cw / 2, cy = y * ch;
        ctx.globalAlpha = soft ? .6 : 1;
        if (L < .27) {
          ctx.fillStyle = soft ? 'rgba(8,16,30,.86)' : 'rgba(8,16,30,.52)'; ctx.fillRect(x * cw, cy, cw, ch);
          ctx.fillStyle = 'rgba(205,224,236,.5)'; ctx.fillText(':;1s5$:.'[Math.floor(k * 8 + L * 20) & 7], cx, cy);
        } else if (warm > 20 && L < .7) {
          ctx.fillStyle = `rgba(255,255,255,${.24 + (.7 - L) * .55})`; ctx.fillText('@0G8@6C0'[Math.floor(k * 3 + L * 14) & 7], cx, cy);
        } else if (soft && !reduce) {
          sky.push([x, y, k]);
        } else if (L > .6) {
          if (k < .18) continue;
          ctx.fillStyle = 'rgba(255,255,255,.46)'; ctx.fillText('.', cx, cy - 2);
        } else if (k > .45) {
          ctx.fillStyle = 'rgba(255,255,255,.26)'; ctx.fillText(L < .4 ? ':' : '.', cx, cy - 1);
        }
      }
    }
  };

  const drift = t => {
    prepare(); ctx.globalAlpha = 1;
    ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.drawImage(still, 0, 0); ctx.restore();
    for (const [x, y, k] of sky) {   // empty when reduced motion is on
      const [, warm, lit] = sample(x / cols, y / rows, t);
      if (lit < .5 || (warm < 14 && lit < .56)) continue;
      ctx.fillStyle = lit > .8 ? 'rgba(255,255,255,.34)' : 'rgba(190,206,220,.3)';
      ctx.fillText(k > .7 ? '+' : k > .35 ? ':' : '.', x * cw + cw / 2, y * ch);
    }
  };

  const frame = now => {
    if (!cols) return;
    if (soft) drift(now / 1000); else draw(now / 1000);
  };
  const setup = () => {
    measure();
    if (!cols) return;
    if (soft) { ctx = still.getContext('2d'); draw(0); ctx = screen; }
    frame(reduce ? 0 : performance.now());
  };
  new ResizeObserver(setup).observe(canvas);
  setup();
  document.fonts?.ready.then(setup);

  let last = -1e9;
  const loop = now => {
    if (now - last >= 110) { last = now; frame(now); }
    requestAnimationFrame(loop);
  };
  if (!reduce) requestAnimationFrame(loop);
})();
