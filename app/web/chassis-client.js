/* Connects the canvas to the Chassis server.

   The canvas was written for a Claude-hosted page, where it asks the page for a data store
   (window.claude.use('db')), the signed-in user ('user') and an AI ('sample'). This file
   answers those same three requests from the Chassis server, so the canvas code itself
   does not change. */
(function () {
  'use strict';
  var POLL_MS = 1500;
  var state = { csrf: '', account: null, canWrite: false, ai: false, seq: 0, loaded: false, online: true, paused: false };
  var collections = new Map();
  var versions = new Map();   // collection/id -> the version this browser last saw
  var listeners = [];
  var clone = function (value) { return value == null ? value : JSON.parse(JSON.stringify(value)); };

  function fail(message, code, extra) { return Object.assign(new Error(message), { code: code }, extra || {}); }

  async function api(method, path, body) {
    var options = { method: method, credentials: 'same-origin', headers: {} };
    if (method !== 'GET') options.headers['X-Chassis-CSRF'] = state.csrf;
    if (body !== undefined) { options.headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(body); }
    var reply;
    try { reply = await fetch(path, options); } catch (error) { throw fail('Chassis could not be reached.', 'offline'); }
    if (reply.status === 401) { location.assign('/login'); throw fail('Sign in to continue.', 'auth'); }
    var data = null;
    try { data = await reply.json(); } catch (error) { data = null; }
    if (!reply.ok) {
      var problem = (data && data.error) || {};
      if (problem.code === 'two_step_required') { location.assign('/manage#security'); throw fail(problem.message, 'auth'); }
      throw fail(problem.message || 'That did not save.', problem.code || 'error', { latest: problem.latest, status: reply.status });
    }
    return data;
  }

  function bucket(name) {
    if (!collections.has(name)) collections.set(name, new Map());
    return collections.get(name);
  }

  function docSnapshot(name, id) {
    var data = bucket(name).get(id);
    return { id: id, exists: data !== undefined, data: function () { return clone(data); }, metadata: { fromCache: false } };
  }

  function collectionSnapshot(name) {
    var docs = [];
    bucket(name).forEach(function (_data, id) { docs.push(docSnapshot(name, id)); });
    return { docs: docs, metadata: { fromCache: false } };
  }

  function notify(names) {
    listeners.slice().forEach(function (listener) {
      if (!names.has(listener.name)) return;
      try { listener.next(listener.id ? docSnapshot(listener.name, listener.id) : collectionSnapshot(listener.name)); } catch (error) { /* a broken listener must not stop the rest */ }
    });
  }

  /* fromServerFeed: only the sync feed may move this browser's place in the feed forward. The
     reply to our own save must not, or a change someone else made just before it would be
     skipped and never shown. */
  function apply(changes, fromServerFeed) {
    var touched = new Set();
    changes.forEach(function (change) {
      var gone = change.deleted || (change.collection === 'records' && change.archived);
      if (gone) bucket(change.collection).delete(change.id); else bucket(change.collection).set(change.id, change.data);
      if (change.deleted) versions.delete(change.collection + '/' + change.id); else versions.set(change.collection + '/' + change.id, change.version);
      touched.add(change.collection);
      if (fromServerFeed && change.seq > state.seq) state.seq = change.seq;
    });
    return touched;
  }

  async function pull() {
    if (state.paused) return;
    try {
      var result = await api('GET', '/api/sync?since=' + state.seq);
      var touched = apply(result.changes, true);
      if (result.seq > state.seq) state.seq = result.seq;
      var first = !state.loaded, back = !state.online;
      state.loaded = true; state.online = true;
      if (first || back) notify(new Set(listeners.map(function (l) { return l.name; })));
      else if (touched.size) notify(touched);
    } catch (error) {
      if (error.code === 'auth') return;
      if (state.online) listeners.slice().forEach(function (l) { try { l.error && l.error(error); } catch (ignored) { /* keep going */ } });
      state.online = false;
    }
  }

  function subscribe(name, id, next, error) {
    var listener = { name: name, id: id, next: next, error: error };
    listeners.push(listener);
    if (state.loaded) Promise.resolve().then(function () { next(id ? docSnapshot(name, id) : collectionSnapshot(name)); });
    return function () { var at = listeners.indexOf(listener); if (at >= 0) listeners.splice(at, 1); };
  }

  function saved(result) { notify(apply([result], false)); return result; }
  function seen(name, id) { var v = versions.get(name + '/' + id); return typeof v === 'number' ? v : undefined; }

  var db = {
    collection: function (name) {
      return {
        onSnapshot: function (next, error) { return subscribe(name, null, next, error); },
        get: async function () { return collectionSnapshot(name); }
      };
    },
    doc: function (path) {
      var parts = String(path).split('/'), name = parts[0], id = parts.slice(1).join('/');
      var url = '/api/docs/' + encodeURIComponent(name) + '/' + encodeURIComponent(id);
      return {
        onSnapshot: function (next, error) { return subscribe(name, id, next, error); },
        get: async function () { return docSnapshot(name, id); },
        /* Cards carry the version this browser last saw, so the server can refuse a change
           that would overwrite someone else's. The canvas's own version number, when it sends
           one, is checked by the server as well. */
        set: async function (data) {
          var body = { data: data };
          if (name === 'records' && seen(name, id) !== undefined && typeof (data || {}).version !== 'number') body.expected_version = seen(name, id);
          saved(await api('PUT', url, body));
        },
        update: async function (changes) {
          var body = { changes: changes };
          if (name === 'records' && seen(name, id) !== undefined && typeof (changes || {}).version !== 'number') body.expected_version = seen(name, id);
          saved(await api('PATCH', url, body));
        },
        delete: async function () {
          var query = name === 'records' && seen(name, id) !== undefined ? '?expected_version=' + seen(name, id) : '';
          try { saved(await api('DELETE', url + query)); }
          catch (error) { if (error.status !== 404) throw error; }
        }
      };
    }
  };

  var user = {
    can: async function (what) { return what === 'data.write' ? state.canWrite : false; },
    get id() { return state.account && state.account.person_id; },
    get name() { return state.account && state.account.name; },
    get role() { return state.account && state.account.role; }
  };

  async function sample(prompt, options) {
    options = options || {};
    var controller = new AbortController();
    if (options.signal) options.signal.addEventListener('abort', function () { controller.abort(); });
    var reply = await fetch('/api/ai/sample', { method: 'POST', credentials: 'same-origin', signal: controller.signal,
      headers: { 'Content-Type': 'application/json', 'X-Chassis-CSRF': state.csrf }, body: JSON.stringify({ prompt: String(prompt) }) });
    var data = await reply.json().catch(function () { return null; });
    if (!reply.ok) throw fail((data && data.error && data.error.message) || 'Homer could not answer.', 'ai');
    if (options.onText) options.onText({ text: data.text });
    return { text: data.text };
  }
  sample.json = async function (prompt, options) {
    var text = (await sample(prompt, options)).text.trim().replace(/^```(?:json)?\s*/i, '').replace(/\s*```$/, '');
    return JSON.parse(text);
  };

  function badge() {
    var box = document.createElement('div');
    box.setAttribute('style', 'position:fixed;left:12px;bottom:10px;z-index:50;font:12px system-ui,sans-serif;opacity:.75;' +
      'background:rgba(127,127,127,.15);padding:4px 8px;border-radius:6px');
    var label = document.createElement('span');
    label.textContent = state.account.name + ' (' + state.account.role + ') ';
    var out = document.createElement('button');
    out.type = 'button'; out.textContent = 'Sign out';
    out.setAttribute('style', 'font:inherit;background:none;border:0;text-decoration:underline;cursor:pointer;color:inherit;padding:0');
    out.addEventListener('click', async function () { try { await api('POST', '/api/logout'); } finally { location.assign('/login'); } });
    var manage = document.createElement('a');
    manage.href = '/manage'; manage.textContent = 'Manage'; manage.setAttribute('style', 'color:inherit;margin-right:10px');
    var past = document.createElement('a');
    past.href = '/manage#history'; past.textContent = 'History'; past.setAttribute('style', 'color:inherit;margin-right:10px');
    box.appendChild(label); box.appendChild(manage); box.appendChild(past); box.appendChild(out);
    (document.body || document.documentElement).appendChild(box);
  }

  /* An Archive button in the canvas's edit panel. It is added beside the panel's own Delete
     button, without changing the canvas code. The panel names the card by its title. */
  function findOpenCard(form) {
    var label = form.getAttribute('aria-label') || '';
    if (label.indexOf('Edit ') !== 0) return null;
    var title = label.slice(5), matches = [];
    bucket('records').forEach(function (data, id) { if (data.title === title) matches.push(id); });
    return matches.length === 1 ? matches[0] : null;
  }
  function addArchiveButton() {
    var form = document.querySelector('form.editor-form'), zone = form && form.querySelector('.danger-zone');
    if (!zone || form.querySelector('.chassis-archive') || !state.canWrite) return;
    var wrap = document.createElement('div');
    wrap.className = 'chassis-archive'; wrap.setAttribute('style', 'margin-top:8px');
    var button = document.createElement('button');
    button.type = 'button'; button.className = 'btn ghost'; button.textContent = 'Archive card';
    var note = document.createElement('span');
    note.setAttribute('style', 'margin-left:8px;font-size:12px'); note.setAttribute('role', 'status');
    var armed = false;
    button.addEventListener('click', async function () {
      var id = findOpenCard(form);
      if (!id) { note.textContent = 'Use Manage, Archive for this card (its title is shared or was just edited).'; return; }
      if (!armed) { armed = true; button.textContent = 'Archive it and everything under it'; note.textContent = 'Restore it any time from Manage, Archive.'; return; }
      button.disabled = true;
      try {
        await api('POST', '/api/cards/' + encodeURIComponent(id) + '/archive');
        await pull();
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      } catch (error) { note.textContent = error.message; button.disabled = false; }
    });
    wrap.appendChild(button); wrap.appendChild(note);
    zone.parentNode.insertBefore(wrap, zone.nextSibling);
  }
  function watchForEditor() {
    new MutationObserver(function () { try { addArchiveButton(); } catch (error) { /* the canvas keeps working without it */ } })
      .observe(document.body, { childList: true, subtree: true });
  }

  var ready = (async function () {
    var session = await api('GET', '/api/session');
    state.csrf = session.csrf; state.account = session.account; state.canWrite = session.can_write; state.ai = session.ai;
    // The canvas remembers "who am I" per browser. Here that is the signed-in person, not a pick.
    try {
      var me = session.account.person_id || '';
      if (localStorage.getItem('chassis-me') !== me) { localStorage.setItem('chassis-me', me); if (!sessionStorage.getItem('chassis-me-fixed')) { sessionStorage.setItem('chassis-me-fixed', '1'); location.reload(); return; } }
    } catch (error) { /* storage is a convenience only */ }
    var start = function () { badge(); watchForEditor(); };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
    await pull();
    setInterval(pull, POLL_MS);
  })();

  window.claude = {
    use: async function (name) {
      try { await ready; } catch (error) { return null; }
      if (name === 'db') return db;
      if (name === 'user') return user;
      if (name === 'sample') return state.ai ? sample : null;
      return null;
    }
  };
  window.chassisClient = { state: state, api: api, pull: pull };
})();
