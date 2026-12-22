/* Home page: the How it works tour. */
'use strict';

(() => {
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
