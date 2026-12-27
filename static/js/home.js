/* Home page: the How it works pop-up and its tour. */
'use strict';

(() => {
  // How it works: a tour that moves to the next stop every few seconds, always, with a timer bar
  // under the active stop, while its pop-up is open. Clicking (or arrow keys on) a stop jumps there
  // and the tour carries on from it. The timer runs in JavaScript, so hover, focus, scrolling and the device's
  // reduced-motion setting can't leave it stuck.
  const dialog = $('[data-how]');
  const tour = $('[data-tour]');
  if (dialog && tour) {
    const DWELL = 6000;
    const stops = $$('[role="tab"]', tour);
    let current = 0;
    let startedAt = performance.now();
    const show = (index, focus = false) => {
      current = (index + stops.length) % stops.length;
      startedAt = performance.now();
      stops.forEach((stop, i) => {
        const on = i === current;
        stop.setAttribute('aria-selected', String(on));
        stop.tabIndex = on ? 0 : -1;
        stop.classList.toggle('seen', i < current);
        $('.tour-seg i', stop).style.transform = 'scaleX(0)';
        document.getElementById(stop.getAttribute('aria-controls')).hidden = !on;
      });
      $('[data-tour-path]', tour).textContent = stops[current].dataset.path;
      if (focus) stops[current].focus();
    };
    stops.forEach((stop, index) => {
      stop.addEventListener('click', () => show(index));
      stop.addEventListener('keydown', event => {
        const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
        if (step) { event.preventDefault(); show(index + step, true); }
      });
    });
    const tick = now => {
      if (!dialog.open) return;
      const progress = Math.min(1, (now - startedAt) / DWELL);
      $('.tour-seg i', stops[current]).style.transform = `scaleX(${progress})`;
      if (progress >= 1) show(current + 1);
      requestAnimationFrame(tick);
    };
    const open = () => {
      if (dialog.open) return;
      dialog.showModal();
      $('.how-body', dialog).scrollTop = 0;
      show(0);
      requestAnimationFrame(tick);
    };
    $('[data-how-open]').addEventListener('click', open);
    dialog.addEventListener('click', event => {
      if (event.target === dialog || event.target.closest('[data-how-close]')) dialog.close();
    });
    // The "How it works" link in the navigation points at /#how, from this page or any other.
    const openFromLink = () => {
      if (location.hash !== '#how') return;
      history.replaceState(null, '', location.pathname + location.search);
      open();
    };
    window.addEventListener('hashchange', openFromLink);
    openFromLink();
  }
})();
