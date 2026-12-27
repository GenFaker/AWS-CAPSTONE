/* The sky behind every page: faint dots drifting in slow cloud bands over the CSS gradient.
   The bands come from a procedurally generated light field (no video or image), sampled
   per character cell. */
'use strict';

(() => {
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const canvas = document.createElement('canvas');
  canvas.className = 'ascii-bg';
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

  const fract = n => n - Math.floor(n);
  const smooth = (a, b, x) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); };

  // How strongly a cloud band covers this point of the sky (0 to 1); bands fade out towards the bottom.
  const cloud = (u, v, t) => {
    const wave = .5 + .5 * Math.sin(u * 6.2 + t * .35 + Math.sin(v * 3.1 - t * .2) * 1.6) * Math.sin(v * 9.5 - t * .25 + u * 2.3);
    return smooth(.25, .95, wave) * smooth(.05, .55, 1 - v);
  };

  const draw = time => {
    if (!cols) return;
    const t = time / 1000;
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    ctx.clearRect(0, 0, cols * cw, rows * ch);
    ctx.font = `500 ${ch - 1}px "Geist Mono", ui-monospace, Consolas, monospace`;
    ctx.textBaseline = 'top'; ctx.textAlign = 'center';
    ctx.fillStyle = 'rgba(190,206,220,.3)';
    for (let y = 0; y < rows; y++) {
      const v = y / rows, glow = .22 + .12 * (1 - smooth(.35, 1, v));
      for (let x = 0; x < cols; x++) {
        if (glow + .45 * cloud(x / cols, v, t) < .56) continue;
        const k = fract(Math.sin(x * 127.1 + y * 311.7) * 43758.545);
        ctx.fillText(k > .7 ? '+' : k > .35 ? ':' : '.', x * cw + cw / 2, y * ch);
      }
    }
  };

  const setup = () => { measure(); draw(reduce ? 0 : performance.now()); };
  new ResizeObserver(setup).observe(canvas);
  setup();

  let last = -1e9;
  const loop = now => {
    if (now - last >= 110) { last = now; draw(now); }
    requestAnimationFrame(loop);
  };
  if (!reduce) requestAnimationFrame(loop);
})();
