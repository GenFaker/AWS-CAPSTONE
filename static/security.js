/* Theme settings and snapshot-derived security charts. */
function initSecurityUI() {
  let theme = 'light';
  try { theme = localStorage.getItem('aegis-theme') || 'light'; } catch (_) { /* Optional preference storage. */ }
  function applyTheme(value) {
    document.documentElement.dataset.theme = value;
    $('theme-toggle').textContent = value === 'dark' ? 'Light mode' : 'Dark mode';
    $('theme-toggle').setAttribute('aria-pressed', String(value === 'light'));
  }
  applyTheme(theme);
  $('theme-toggle').onclick = () => {
    const value = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    applyTheme(value);
    try { localStorage.setItem('aegis-theme', value); } catch (_) { /* Session still works. */ }
  };
}

function renderReportCharts(report) {
  $('security-source-note').textContent = `${report.title} · saved ${dateLabel(report.created_at)}. These charts use this exact advisory snapshot, including when viewing older versions.`;
  const services = report.recommendations;
  const risks = services.flatMap(service => service.risks);
  const count = status => risks.filter(risk => risk.status === status).length;
  const stats = [['shield', count('gap'), 'Control gaps', 'Potential misconfiguration risks'], ['search', count('unresolved'), 'Unresolved controls', 'Require clarification before deployment'], ['cpu', services.length, 'Assessed services', 'Rule-selected in this snapshot'], ['lock', count('planned'), 'Planned safeguards', 'Self-reported · not verified']];
  $('dashboard-stats').innerHTML = stats.map(([symbol, value, label, detail]) => `<article class="stat-card"><span class="stat-icon">${icon(symbol)}</span><strong>${value}</strong><div>${label}</div><small>${detail}</small></article>`).join('');
  const parts = [['gap', 'Control gaps'], ['unresolved', 'Unresolved'], ['planned', 'Planned · unverified'], ['not_applicable', 'Not applicable']].map(([status, label]) => ({ label, value: count(status), color: COLORS[status] || COLORS.remaining, unit: 'entries' }));
  $('dashboard-donut').innerHTML = donutChart(parts, risks.length, 'control entries', `${risks.length} assessed service-control entries. Not a security score.`);
  $('dashboard-bars').innerHTML = state.kb.dimensions.map(dimension => {
    const entries = risks.filter(risk => risk.dimension === dimension);
    const gap = entries.filter(risk => risk.status === 'gap').length;
    const unresolved = entries.filter(risk => risk.status === 'unresolved').length;
    return `<div class="bar-row"><div class="bar-label"><strong>${esc(dimension)}</strong></div><div class="stacked-track" role="img" aria-label="${esc(dimension)}: ${gap} gaps and ${unresolved} unresolved out of ${entries.length} entries"><span style="width:${entries.length ? gap / entries.length * 100 : 0}%;background:${COLORS.gap}"></span><span style="width:${entries.length ? unresolved / entries.length * 100 : 0}%;background:${COLORS.unresolved}"></span></div><div class="bar-detail">${gap} gaps · ${unresolved} unresolved / ${entries.length} entries</div></div>`;
  }).join('');
}
