/* Home page: the hosting explorer tabs (click or arrow keys) and its secure-step checklists. */
'use strict';

(() => {
  const tabs = $$('.explorer-tabs [role="tab"]');
  const select = tab => {
    tabs.forEach(t => {
      const on = t === tab;
      t.setAttribute('aria-selected', String(on));
      t.tabIndex = on ? 0 : -1;
      const panel = document.getElementById(t.getAttribute('aria-controls'));
      panel.hidden = !on;
      if (on) { panel.classList.remove('play'); void panel.offsetWidth; panel.classList.add('play'); }
    });
  };
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => { select(tab); tab.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'smooth' }); });
    tab.addEventListener('keydown', event => {
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
      if (!step) return;
      event.preventDefault();
      const next = tabs[(index + step + tabs.length) % tabs.length];
      select(next);
      next.focus();
    });
  });
  if (tabs.length) select(tabs[0]);

  // Harden it: ticking the first secure steps fills that panel's meter.
  $$('.harden').forEach(box => {
    const boxes = $$('input[type="checkbox"]', box);
    const update = () => {
      const done = boxes.filter(input => input.checked).length;
      $('[data-done]', box).textContent = done;
      $('.harden-meter i', box).style.setProperty('--p', done / boxes.length);
      box.classList.toggle('complete', done === boxes.length);
    };
    box.addEventListener('change', update);
    update();
  });

  // How it works: a tour that advances when the active stop's progress bar fills (a CSS animation),
  // pauses while the pointer or focus is on it, and lets visitors jump to any stop.
  const tour = $('[data-tour]');
  if (tour) {
    const stops = $$('[role="tab"]', tour);
    const show = (stop, focus = false) => {
      const at = stops.indexOf(stop);
      stops.forEach((other, i) => {
        const on = other === stop;
        other.setAttribute('aria-selected', String(on));
        other.tabIndex = on ? 0 : -1;
        other.classList.toggle('seen', i < at);
        document.getElementById(other.getAttribute('aria-controls')).hidden = !on;
      });
      $('[data-tour-path]', tour).textContent = stop.dataset.path;
      if (focus) stop.focus();
    };
    stops.forEach((stop, index) => {
      stop.addEventListener('click', () => show(stop));
      stop.addEventListener('keydown', event => {
        const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
        if (step) { event.preventDefault(); show(stops[(index + step + stops.length) % stops.length], true); }
      });
      $('.tour-seg i', stop).addEventListener('animationend', () => show(stops[(index + 1) % stops.length]));
    });
    const pause = on => tour.classList.toggle('paused', on);
    tour.addEventListener('pointerenter', () => pause(true));
    tour.addEventListener('pointerleave', () => pause(tour.contains(document.activeElement)));
    tour.addEventListener('focusin', () => pause(true));
    tour.addEventListener('focusout', event => pause(tour.contains(event.relatedTarget) || tour.matches(':hover')));
    show(stops[0]);
  }
})();
