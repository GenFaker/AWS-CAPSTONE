/* Login and sign-up forms. */
'use strict';

(() => {
  const form = $('#login-form') || $('#signup-form');
  const error = $('#form-error');
  const signup = form.id === 'signup-form';
  const next = safeNext(new URLSearchParams(location.search).get('next'));

  form.addEventListener('submit', async event => {
    event.preventDefault();
    error.hidden = true;
    const data = Object.fromEntries(new FormData(form));
    const problem = !data.email.includes('@') ? 'Enter a valid email address.'
      : signup && !data.name.trim() ? 'Enter your name.'
      : signup && data.password.length < 8 ? 'Use a password with at least 8 characters.'
      : !data.password ? 'Enter your password.' : '';
    if (problem) { error.textContent = problem; error.hidden = false; return; }
    const button = $('button[type=submit]', form);
    button.disabled = true;
    try {
      await api.post(signup ? '/api/auth/signup' : '/api/auth/login', data);
      location.href = next;
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
      button.disabled = false;
    }
  });
})();
