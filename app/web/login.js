(function () {
  'use strict';
  var form = document.getElementById('signin'), problem = document.getElementById('problem'), go = document.getElementById('go');
  form.addEventListener('input', function () { problem.textContent = ''; });
  form.addEventListener('submit', async function (event) {
    event.preventDefault();
    var email = form.email.value.trim(), password = form.password.value;
    if (!email || !password) { problem.textContent = 'Enter your email and password.'; return; }
    go.disabled = true;
    try {
      var reply = await fetch('/api/login', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: email, password: password }) });
      var data = await reply.json().catch(function () { return null; });
      if (!reply.ok) { problem.textContent = (data && data.error && data.error.message) || 'Sign in failed.'; return; }
      try { localStorage.setItem('chassis-me', data.account.person_id || ''); sessionStorage.removeItem('chassis-me-fixed'); } catch (error) { /* convenience only */ }
      location.assign('/');
    } catch (error) { problem.textContent = 'Chassis could not be reached.'; }
    finally { go.disabled = false; }
  });
})();
