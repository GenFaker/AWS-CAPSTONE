/* Profile page: view and update name, email, and password. */
'use strict';

(async () => {
  const user = await initHeader();
  if (!user) { location.href = '/login?next=/account'; return; }

  const show = (id, message, ok) => {
    const el = $(id);
    el.textContent = message;
    el.className = 'alert ' + (ok ? 'alert-ok' : 'alert-error');
    el.hidden = false;
  };
  const fill = current => {
    $('#name').value = current.name;
    $('#email').value = current.email;
    $('#account-meta').textContent = `${current.role === 'admin' ? 'Administrator' : 'Customer'} account · Member since ${formatDate(current.created_at)}`;
  };
  fill(user);

  $('#profile-form').addEventListener('submit', async event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.target));
    if (!data.name.trim() || !data.email.includes('@')) { show('#profile-status', 'Enter your name and a valid email address.'); return; }
    try {
      const { user: updated } = await api.patch('/api/me', data);
      fill(updated);
      renderHeader(updated);
      show('#profile-status', 'Profile saved.', true);
    } catch (err) { show('#profile-status', err.message); }
  });

  $('#password-form').addEventListener('submit', async event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.target));
    if (data.new_password.length < 8) { show('#password-status', 'Use a new password with at least 8 characters.'); return; }
    try {
      await api.post('/api/me/password', data);
      event.target.reset();
      show('#password-status', 'Password changed.', true);
    } catch (err) { show('#password-status', err.message); }
  });
})();
