/* The builder chat. Admins only. */
(function () {
  'use strict';
  var csrf = '', shown = 0;
  var $ = function (id) { return document.getElementById(id); };
  function say(text, good) { $('notice').textContent = text || ''; $('notice').className = good ? 'ok' : 'problem'; }
  async function api(method, path, body) {
    var options = { method: method, credentials: 'same-origin', headers: {} };
    if (method !== 'GET') options.headers['X-Chassis-CSRF'] = csrf;
    if (body !== undefined) { options.headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(body); }
    var reply = await fetch(path, options);
    if (reply.status === 401) { location.assign('/login'); throw new Error('Sign in to continue.'); }
    var data = await reply.json().catch(function () { return null; });
    if (!reply.ok) throw new Error((data && data.error && data.error.message) || 'That did not work.');
    return data;
  }
  function draw(data) {
    $('dev-version').textContent = data.dev_version || 'none yet';
    $('prod-release').textContent = data.prod.current || 'none yet';
    $('working').hidden = !data.running;
    var waiting = data.waiting && data.waiting.length > 0;
    $('review').hidden = !waiting;
    if (waiting) { $('review-files').textContent = data.waiting.join('\n'); loadChange(data.waiting.join('|')); }
    $('send').disabled = data.running || !data.agent_ready || waiting;
    $('promote').disabled = waiting; $('undo-dev').disabled = waiting;
    $('agent-state').textContent = data.agent_ready ? '' : 'No coding agent is set up on this server yet.';
    if (data.messages.length === shown) return;
    shown = data.messages.length;
    var thread = $('thread'); thread.replaceChildren();
    data.messages.forEach(function (m) {
      var box = document.createElement('div'); box.className = 'msg ' + (m.role === 'user' ? 'user' : 'builder'); box.setAttribute('data-status', m.status || '');
      var meta = document.createElement('div'); meta.className = 'meta';
      meta.textContent = (m.role === 'user' ? m.updated_by : 'Builder') + ' · ' + new Date(m.created_at).toLocaleString() +
        (m.change_version ? ' · version ' + m.change_version : '') + (m.status === 'failed' ? ' · failed' : '') + (m.status === 'review' ? ' · waiting for review' : '');
      var text = document.createElement('div'); text.textContent = m.text;
      box.appendChild(meta); box.appendChild(text);
      if (m.files && m.files.length) { var files = document.createElement('div'); files.className = 'meta'; files.textContent = 'Changed: ' + m.files.join(', '); box.appendChild(files); }
      if (m.summary) { var sum = document.createElement('pre'); sum.className = 'mono'; sum.textContent = m.summary; box.appendChild(sum); }
      if (m.note) { var note = document.createElement('div'); note.className = 'meta'; note.textContent = m.note; box.appendChild(note); }
      thread.appendChild(box);
    });
    window.scrollTo(0, document.body.scrollHeight);
  }
  var changeShown = '';
  async function loadChange(key) {
    if (key === changeShown) return;
    changeShown = key;
    try { var change = await api('GET', '/api/builder/change'); var head = '';
      if (change.problems && change.problems.length) head += 'NOT ALLOWED. Keep is blocked. Discard this change.\n' + change.problems.map(function (p) { return '  ' + p; }).join('\n') + '\n\n';
      if (change.unshown && change.unshown.length) head += 'CHANGED, BUT CANNOT BE SHOWN LINE BY LINE (too large, or not text). Keep only if you expected these:\n' + change.unshown.map(function (p) { return '  ' + p; }).join('\n') + '\n\n';
      $('review-diff').textContent = head + change.diff + (change.cut ? '\n(the rest is too long to show here)' : ''); }
    catch (error) { $('review-diff').textContent = 'The change could not be loaded: ' + error.message; }
  }
  async function refresh() { try { draw(await api('GET', '/api/builder/thread')); } catch (error) { say(error.message); } }
  function button(id, path, done) {
    $(id).addEventListener('click', async function () {
      say(''); $(id).disabled = true;
      try { var result = await api('POST', path); say(done(result), true); } catch (error) { say(error.message); }
      finally { $(id).disabled = false; shown = -1; refresh(); }
    });
  }
  button('undo-dev', '/api/builder/undo-dev', function (r) { return 'Took back the last change. Dev is at version ' + r.version + '.'; });
  button('promote', '/api/builder/promote', function (r) { return 'Promoted. Prod now runs ' + r.release + '.'; });
  button('keep', '/api/builder/keep', function (r) { return 'Kept. Dev is at version ' + r.version + '.'; });
  button('discard', '/api/builder/discard', function () { return 'Discarded. Dev is back to how it was.'; });
  button('back', '/api/builder/back', function (r) { return 'Prod went back to ' + r.release + '.'; });
  $('send').addEventListener('click', async function () {
    var text = $('prompt-text').value.trim();
    if (!text) { say('Write what should change first.'); return; }
    say('');
    try { await api('POST', '/api/builder/prompt', { text: text }); $('prompt-text').value = ''; refresh(); } catch (error) { say(error.message); }
  });
  (async function () {
    try {
      var session = await api('GET', '/api/session');
      csrf = session.csrf; $('who').textContent = session.account.name + ' (' + session.account.role + ')';
      if (session.account.role !== 'admin') { say('The builder is for admins only.'); $('send').disabled = true; return; }
      await refresh(); setInterval(refresh, 2000);
    } catch (error) { say(error.message); }
  })();
})();
