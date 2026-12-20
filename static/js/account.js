/* Profile page: view and update name, email, and password. Every change asks for the current password. */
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
  let saved = user;
  const fill = current => {
    saved = current;
    $('#name').value = current.name;
    $('#email').value = current.email;
    $('#account-meta').textContent = `${current.role === 'admin' ? 'Administrator' : 'Customer'} account · Member since ${formatDate(current.created_at)}`;
  };
  fill(user);

  $('#profile-form').addEventListener('submit', async event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.target));
    data.name = data.name.trim();
    data.email = data.email.trim();
    if (!data.name || !data.email.includes('@')) { show('#profile-status', 'Enter your name and a valid email address.'); return; }
    if (data.name === saved.name && data.email.toLowerCase() === saved.email.toLowerCase()) { show('#profile-status', 'Nothing to save: your name and email are unchanged.', true); return; }
    // Ask for the password again before saving, so an unattended session cannot change the login email.
    const updated = await formDialog({
      title: 'Confirm it\u2019s you',
      submit: 'Confirm and save',
      fields: [{ name: 'current_password', label: 'Current password', type: 'password', autocomplete: 'current-password', required: true,
        hint: data.email.toLowerCase() !== saved.email.toLowerCase() ? `Your login email will change to ${data.email}.` : '' }],
      onSubmit: async ({ current_password }) => (await api.patch('/api/me', { ...data, current_password })).user,
    });
    if (!updated) return;
    fill(updated);
    renderHeader(updated);
    show('#profile-status', 'Profile saved.', true);
  });

  $('#password-form').addEventListener('submit', async event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.target));
    if (!data.current_password) { show('#password-status', 'Enter your current password.'); return; }
    if (data.new_password.length < 8) { show('#password-status', 'Use a new password with at least 8 characters.'); return; }
    if (data.new_password !== data.confirm_password) { show('#password-status', 'The two new passwords do not match.'); return; }
    if (data.new_password === data.current_password) { show('#password-status', 'Choose a new password that is different from the current one.'); return; }
    try {
      await api.post('/api/me/password', { current_password: data.current_password, new_password: data.new_password });
      event.target.reset();
      $('#show-passwords').checked = false;
      $$('#password-form input[type=text]').forEach(input => { input.type = 'password'; });
      show('#password-status', 'Password changed.', true);
    } catch (err) { show('#password-status', err.message); }
  });

  $('#show-passwords').addEventListener('change', event => {
    $$('#password-form [name$="password"]').forEach(input => { input.type = event.target.checked ? 'text' : 'password'; });
  });
})();
