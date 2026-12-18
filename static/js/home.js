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
})();
