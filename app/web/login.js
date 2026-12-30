(function () {
  'use strict';
  var form = document.getElementById('signin'), problem = document.getElementById('problem'), go = document.getElementById('go');
  var ticket = null;
  var next = new URLSearchParams(location.search).get('next');
  if (!next || next.charAt(0) !== '/' || next.charAt(1) === '/') next = '/';

  async function post(path, body) {
    var reply = await fetch(path, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    var data = await reply.json().catch(function () { return null; });
    if (!reply.ok) throw new Error((data && data.error && data.error.message) || 'Sign in failed.');
    return data;
  }
  function done(data) {
    try { localStorage.setItem('chassis-me', data.account.person_id || ''); sessionStorage.removeItem('chassis-me-fixed'); } catch (error) { /* convenience only */ }
    location.assign(next);
  }
  form.addEventListener('input', function () { problem.textContent = ''; });
  form.addEventListener('submit', async function (event) {
    event.preventDefault();
    go.disabled = true;
    try {
      if (ticket) {
        var code = form.code.value.trim();
        if (!code) { problem.textContent = 'Enter the code.'; return; }
        done(await post('/api/login/verify', { ticket: ticket, code: code }));
        return;
      }
      var email = form.email.value.trim(), password = form.password.value;
      if (!email || !password) { problem.textContent = 'Enter your email and password.'; return; }
      var data = await post('/api/login', { email: email, password: password });
      if (data.two_step) {
        ticket = data.ticket;
        document.getElementById('step-password').hidden = true;
        document.getElementById('step-code').hidden = false;
        go.textContent = 'Verify';
        form.code.focus();
        return;
      }
      done(data);
    } catch (error) { problem.textContent = error.message === 'Failed to fetch' ? 'Chassis could not be reached.' : error.message; }
    finally { go.disabled = false; }
  });
})();
