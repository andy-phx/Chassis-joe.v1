/* The Manage page: your own security settings, archived cards, history and undo, lanes, and (for admins) people. */
(function () {
  'use strict';
  var state = { csrf: '', account: null, session: null };
  var view = document.getElementById('view'), notice = document.getElementById('notice');

  function h(tag, attrs) {
    var node = document.createElement(tag), kids = Array.prototype.slice.call(arguments, 2);
    Object.keys(attrs || {}).forEach(function (key) {
      if (key === 'on') Object.keys(attrs.on).forEach(function (name) { node.addEventListener(name, attrs.on[name]); });
      else if (key === 'text') node.textContent = attrs.text;
      else if (attrs[key] === true) node.setAttribute(key, '');
      else if (attrs[key] !== false && attrs[key] != null) node.setAttribute(key, attrs[key]);
    });
    kids.forEach(function (kid) { if (kid != null) node.appendChild(typeof kid === 'string' ? document.createTextNode(kid) : kid); });
    return node;
  }
  async function api(method, path, body) {
    var options = { method: method, credentials: 'same-origin', headers: {} };
    if (method !== 'GET') options.headers['X-Chassis-CSRF'] = state.csrf;
    if (body !== undefined) { options.headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(body); }
    var reply = await fetch(path, options);
    if (reply.status === 401) { location.assign('/login?next=/manage'); throw new Error('Sign in to continue.'); }
    var data = await reply.json().catch(function () { return null; });
    if (!reply.ok) throw new Error((data && data.error && data.error.message) || 'That did not work.');
    return data;
  }
  function say(text, good) { notice.textContent = text || ''; notice.className = good ? 'ok' : 'problem'; }
  async function guard(work) { say(''); try { await work(); } catch (error) { say(error.message); } }
  function field(label, input) { return h('label', {}, label, input); }
  function when(text) { return text ? new Date(text).toLocaleString() : ''; }

  // ---- Security: your password and two-step login ----
  async function security() {
    view.replaceChildren();
    var me = state.account;
    view.appendChild(h('h2', { text: 'Two-step login' }));
    var box = h('div', { class: 'box', id: 'two-step' });
    view.appendChild(box);
    if (me.two_step) {
      box.appendChild(h('p', { class: 'ok', text: 'Two-step login is on for your account.' }));
      if (!state.session.two_step_required) {
        var pw = h('input', { type: 'password', id: 'off-password', autocomplete: 'current-password' });
        box.appendChild(h('div', { class: 'row' }, field('Your password', pw),
          h('button', { class: 'ghost', id: 'two-step-off', on: { click: function () { guard(async function () {
            await api('POST', '/api/me/two-step/off', { password: pw.value }); await boot('security'); say('Two-step login is off.', true); }); } } }, 'Switch off')));
      }
    } else {
      box.appendChild(h('p', { text: state.session.must_set_up_two_step ? 'Two-step login is required here. Set it up to open the canvas.' : 'Add a second step: a 6-digit code from an authenticator app on your phone.' }));
      var setupPw = h('input', { type: 'password', id: 'two-step-password', autocomplete: 'current-password' });
      box.appendChild(field('Your password', setupPw));
      box.appendChild(h('button', { id: 'two-step-start', on: { click: function () { guard(async function () {
        var start = await api('POST', '/api/me/two-step/start', { password: setupPw.value });
        var qr = h('div', { class: 'qr' }); qr.innerHTML = start.qr_svg;
        var code = h('input', { id: 'two-step-code', inputmode: 'numeric', autocomplete: 'one-time-code' });
        box.replaceChildren(h('p', { text: 'Scan this with your authenticator app, or type the key in by hand.' }), qr,
          h('p', {}, 'Key: ', h('code', { id: 'two-step-secret', text: start.secret })),
          h('div', { class: 'row' }, field('Code from the app', code),
            h('button', { id: 'two-step-confirm', on: { click: function () { guard(async function () {
              var result = await api('POST', '/api/me/two-step/confirm', { code: code.value });
              state.account.two_step = true;
              box.replaceChildren(h('p', { class: 'ok', text: 'Two-step login is on.' }),
                h('p', { text: 'Recovery codes. Each works once if you lose your phone. Save them now; they are not shown again.' }),
                h('pre', { class: 'mono', id: 'recovery-codes', text: result.recovery_codes.join('\n') }),
                h('p', { class: 'muted', text: 'Turning this on signed you out everywhere, including here. Save the codes above first, then sign in again with your password and a code from the app.' }),
                h('p', {}, h('a', { href: '/login?next=/manage', text: 'Sign in again' })));
            }); } } }, 'Turn on')));
      }); } } }, 'Set up two-step login'));
    }
    view.appendChild(h('h2', { text: 'Change your password' }));
    var current = h('input', { type: 'password', id: 'pw-current', autocomplete: 'current-password' }), fresh = h('input', { type: 'password', id: 'pw-new', autocomplete: 'new-password' });
    view.appendChild(h('div', { class: 'row' }, field('Current password', current), field('New password (12 or more characters)', fresh),
      h('button', { id: 'pw-save', on: { click: function () { guard(async function () {
        await api('POST', '/api/me/password', { current: current.value, new: fresh.value }); location.assign('/login?next=/manage'); }); } } }, 'Change')));
    view.appendChild(h('p', { class: 'muted', text: 'Changing your password signs you out everywhere, including here.' }));
  }

  // ---- Archive ----
  async function archive() {
    view.replaceChildren(h('h2', { text: 'Archived cards' }), h('p', { class: 'muted', text: 'Archiving hides a card and everything under it. Restore brings the same set back.' }));
    var all = (await api('GET', '/api/docs/records?include_archived=true')).docs;
    var roots = all.filter(function (doc) { return doc.archived && doc.data.archived_with === doc.id; });
    var table = h('table', { id: 'archived-table' }, h('tr', {}, h('th', { text: 'Card' }), h('th', { text: 'Kind' }), h('th', { text: 'Archived' }), h('th', { text: 'Also hidden' }), h('th', {})));
    roots.forEach(function (doc) {
      var under = all.filter(function (other) { return other.archived && other.data.archived_with === doc.id && other.id !== doc.id; }).length;
      table.appendChild(h('tr', {}, h('td', { text: doc.data.title }), h('td', { text: doc.data.type }),
        h('td', { text: when(doc.data.archived_at) + ' by ' + (doc.data.archived_by || '') }), h('td', { text: under ? under + ' under it' : '' }),
        h('td', {}, h('button', { class: 'small', 'data-restore': doc.id, on: { click: function () { guard(async function () {
          await api('POST', '/api/cards/' + encodeURIComponent(doc.id) + '/unarchive'); await archive(); say('Restored "' + doc.data.title + '".', true); }); } } }, 'Restore'))));
    });
    view.appendChild(roots.length ? table : h('p', { text: 'Nothing is archived.' }));
    view.appendChild(h('h3', { text: 'Archive a card' }));
    var pick = h('select', { id: 'archive-pick' }, h('option', { value: '', text: 'Choose a card' }));
    all.filter(function (doc) { return !doc.archived; }).sort(function (a, b) { return a.data.title.localeCompare(b.data.title); })
      .forEach(function (doc) { pick.appendChild(h('option', { value: doc.id, text: doc.data.title + ' (' + doc.data.type + ')' })); });
    view.appendChild(h('div', { class: 'row' }, pick, h('button', { class: 'ghost', id: 'archive-go', on: { click: function () { guard(async function () {
      if (!pick.value) { say('Choose a card first.'); return; }
      var result = await api('POST', '/api/cards/' + encodeURIComponent(pick.value) + '/archive'); await archive(); say('Archived ' + result.changed.length + ' card(s).', true); }); } } }, 'Archive')));
  }

  // ---- History and undo ----
  var OPS = { create: 'added', update: 'changed', delete: 'deleted', undo: 'undid a change to', archive: 'archived', unarchive: 'restored' };
  var NAMES = { records: 'card', comments: 'comment', board_items: 'note or arrow', layout: 'layout', users: 'person', settings: 'settings', runs: 'step run', homer_messages: 'Homer message', homer_summaries: 'Homer summary', builder_messages: 'builder message' };
  async function history() {
    view.replaceChildren(h('h2', { text: 'History' }), h('p', { class: 'muted', text: 'Every change, newest first. Undo puts an item back to how it was before that change, if nothing newer has changed it.' }));
    var showLayout = h('input', { type: 'checkbox', id: 'history-layout' });
    view.appendChild(h('label', { class: 'inline' }, showLayout, 'Include card moves and chat'));
    var holder = h('div', {}); view.appendChild(holder);
    async function draw() {
      var entries = (await api('GET', '/api/history?limit=300')).entries;
      if (!showLayout.checked) entries = entries.filter(function (e) { return ['layout', 'homer_messages', 'homer_summaries', 'runs', 'builder_messages'].indexOf(e.collection) < 0; });
      var table = h('table', { id: 'history-table' }, h('tr', {}, h('th', { text: 'When' }), h('th', { text: 'Who' }), h('th', { text: 'What' }), h('th', {})));
      entries.slice(0, 100).forEach(function (e) {
        var subject = (e.after || e.before || {}); var label = subject.title || subject.text || subject.name || e.id;
        table.appendChild(h('tr', {}, h('td', { text: when(e.at) }), h('td', { text: e.actor.name }),
          h('td', { text: (OPS[e.op] || e.op) + ' ' + (NAMES[e.collection] || e.collection) + ': ' + String(label).slice(0, 80) }),
          h('td', {}, h('button', { class: 'small ghost', 'data-undo': e.seq, on: { click: function () { guard(async function () {
            await api('POST', '/api/undo', { seq: e.seq }); await draw(); say('Undone.', true); }); } } }, 'Undo'))));
      });
      holder.replaceChildren(table);
    }
    showLayout.addEventListener('change', function () { guard(draw); });
    await draw();
  }

  // ---- Lanes and routing ----
  async function lanes() {
    var data = await api('GET', '/api/lanes'), s = data.settings, isAdmin = state.account.role === 'admin';
    view.replaceChildren(h('h2', { text: 'Lanes' }), h('p', { class: 'muted', text: 'A lane is the engine that runs a step. Keys are never typed here: each API lane names the server setting that holds its key.' }));
    var laneRows = h('div', { id: 'lane-rows' });
    function laneRow(lane) {
      var type = h('select', { 'data-f': 'type' }, h('option', { value: 'anthropic', text: 'Claude API' }), h('option', { value: 'openai', text: 'Other model API' }), h('option', { value: 'manual', text: 'Manual handoff' }));
      type.value = lane.type || 'anthropic';
      var row = h('div', { class: 'box lane' }, h('div', { class: 'row' },
        field('Id', h('input', { 'data-f': 'id', value: lane.id || '', size: 10 })), field('Name', h('input', { 'data-f': 'name', value: lane.name || '', size: 14 })), field('Kind', type),
        field('Model', h('input', { 'data-f': 'model', value: lane.model || '', size: 18 })), field('Key setting', h('input', { 'data-f': 'key_env', value: lane.key_env || '', size: 18 })),
        field('Service address', h('input', { 'data-f': 'base_url', value: lane.base_url || '', size: 22 })),
        field('Handoff instructions', h('input', { 'data-f': 'instructions', value: lane.instructions || '', size: 26 })),
        isAdmin ? h('button', { class: 'small ghost', on: { click: function () { row.remove(); } } }, 'Remove') : null),
        lane.id && lane.type !== 'manual' ? h('p', { class: 'muted', text: data.keys_present[lane.id] ? 'Key found on the server.' : 'No key found on the server for this lane.' }) : null);
      return row;
    }
    s.lanes.forEach(function (lane) { laneRows.appendChild(laneRow(lane)); });
    view.appendChild(laneRows);
    if (isAdmin) view.appendChild(h('button', { class: 'small ghost', id: 'lane-add', on: { click: function () { laneRows.appendChild(laneRow({})); } } }, 'Add a lane'));

    view.appendChild(h('h2', { text: 'Steps' }));
    var stepRows = h('div', { id: 'step-rows' });
    Object.keys(s.steps).forEach(function (id) {
      var step = s.steps[id];
      stepRows.appendChild(h('div', { class: 'box step', 'data-id': id }, h('div', { class: 'row' }, h('strong', { text: step.name }), h('span', { class: 'pill', text: id }),
        field('Default lane', h('input', { 'data-f': 'default_lane', value: step.default_lane, size: 12 }))),
        field('Prompt ({card} is replaced by the card\'s content)', h('textarea', { 'data-f': 'prompt' }, step.prompt))));
    });
    view.appendChild(stepRows);

    view.appendChild(h('h2', { text: 'Rules' }));
    var r = s.rules;
    function rule(id, title, extraLabel, extraKey) {
      return h('div', { class: 'box rule', 'data-id': id }, h('div', { class: 'row' },
        h('label', { class: 'inline' }, h('input', Object.assign({ type: 'checkbox', 'data-f': 'on' }, r[id].on ? { checked: true } : {})), title),
        extraKey ? field(extraLabel, h('input', { 'data-f': extraKey, type: 'number', value: r[id][extraKey], size: 6 })) : null,
        field('Lane', h('input', { 'data-f': 'lane', value: r[id].lane, size: 12 }))));
    }
    var rules = h('div', { id: 'rule-rows' }, rule('short_input', 'Short inputs go to a cheaper lane', 'Up to this many characters', 'max_chars'),
      rule('escalate', 'A failed or unsure result goes up to a stronger lane'), rule('downshift', 'Past a share of the monthly cap, everything goes to a cheaper lane', 'Percent of cap', 'percent'));
    view.appendChild(rules);
    var cap = h('input', { id: 'lane-cap', type: 'number', value: s.monthly_token_cap, size: 10 }), hook = h('input', { id: 'lane-hook', value: s.handoff_webhook, size: 40 });
    view.appendChild(h('div', { class: 'row' }, field('Monthly cap (tokens, 0 for none)', cap), field('Alert address for manual handoffs (for example an n8n webhook)', hook)));
    view.appendChild(h('p', { class: 'muted', id: 'lane-usage', text: 'Used this month: ' + data.usage.tokens.toLocaleString() + ' tokens.' }));
    if (isAdmin) view.appendChild(h('button', { id: 'lane-save', on: { click: function () { guard(async function () {
      var out = { lanes: [], steps: {}, rules: {}, monthly_token_cap: Number(cap.value || 0), handoff_webhook: hook.value.trim() };
      laneRows.querySelectorAll('.lane').forEach(function (row) { var lane = {}; row.querySelectorAll('[data-f]').forEach(function (i) { if (i.value.trim()) lane[i.getAttribute('data-f')] = i.value.trim(); }); out.lanes.push(lane); });
      stepRows.querySelectorAll('.step').forEach(function (row) { var id = row.getAttribute('data-id'); out.steps[id] = { name: s.steps[id].name, default_lane: row.querySelector('[data-f=default_lane]').value.trim(), prompt: row.querySelector('[data-f=prompt]').value }; });
      rules.querySelectorAll('.rule').forEach(function (row) { var one = {}; row.querySelectorAll('[data-f]').forEach(function (i) { var k = i.getAttribute('data-f'); one[k] = i.type === 'checkbox' ? i.checked : (i.type === 'number' ? Number(i.value) : i.value.trim()); }); out.rules[row.getAttribute('data-id')] = one; });
      await api('PUT', '/api/lanes', { settings: out, expected_version: s.version }); await lanes(); say('Lanes saved.', true); }); } } }, 'Save lanes and rules'));
    else view.appendChild(h('p', { class: 'muted', text: 'Only an admin can change lanes and rules.' }));

    view.appendChild(h('h2', { text: 'Run a step' }));
    var cards = (await api('GET', '/api/docs/records')).docs.sort(function (a, b) { return a.data.title.localeCompare(b.data.title); });
    var cardPick = h('select', { id: 'run-card' }), stepPick = h('select', { id: 'run-step' });
    cards.forEach(function (doc) { cardPick.appendChild(h('option', { value: doc.id, text: doc.data.title })); });
    Object.keys(s.steps).forEach(function (id) { stepPick.appendChild(h('option', { value: id, text: s.steps[id].name })); });
    var out = h('div', { id: 'run-result' });
    view.appendChild(h('div', { class: 'row' }, field('Step', stepPick), field('Card', cardPick), h('button', { id: 'run-go', on: { click: function () { guard(async function () {
      out.replaceChildren(h('p', { class: 'muted', text: 'Running...' }));
      var run = (await api('POST', '/api/steps/' + stepPick.value + '/run', { card_id: cardPick.value })).run; showRun(out, run); await runs(holder); }); } } }, 'Run')));
    view.appendChild(out);
    view.appendChild(h('h2', { text: 'Recent runs' }));
    var holder = h('div', {}); view.appendChild(holder); await runs(holder);
  }
  function showRun(out, run) {
    out.replaceChildren(h('div', { class: 'box', 'data-run': run.id, 'data-status': run.status, 'data-lane': run.lane },
      h('p', {}, h('strong', { text: run.step_name }), ' on ', h('strong', { text: run.card_title }), ' ran on lane ', h('span', { class: 'pill', text: run.lane_name }), ' ', h('span', { class: 'pill', text: run.status })),
      h('p', { class: 'muted', text: run.reason }),
      run.status === 'waiting' ? handoff(run) : h('div', { class: 'msg', text: run.output || '(no answer)' })));
  }
  function handoff(run) {
    var paste = h('textarea', { id: 'handoff-result', placeholder: 'Paste the result here' });
    return h('div', {}, h('p', { text: 'Manual step. ' + (run.instructions || 'Run this prompt in the tool, then paste the result back.') }), h('div', { class: 'msg mono', id: 'handoff-prompt', text: run.prompt }), paste,
      h('button', { id: 'handoff-done', on: { click: function () { guard(async function () {
        var done = (await api('POST', '/api/runs/' + run.id + '/complete', { output: paste.value })).run; showRun(document.getElementById('run-result'), done); say('Result saved to the card.', true); }); } } }, 'Save result'));
  }
  async function runs(holder) {
    var list = (await api('GET', '/api/docs/runs')).docs.map(function (d) { return d.data; }).sort(function (a, b) { return (b.created_at || '').localeCompare(a.created_at || ''); }).slice(0, 30);
    var table = h('table', { id: 'runs-table' }, h('tr', {}, h('th', { text: 'When' }), h('th', { text: 'Step' }), h('th', { text: 'Card' }), h('th', { text: 'Lane' }), h('th', { text: 'Status' }), h('th', { text: 'Why this lane' })));
    list.forEach(function (run) { table.appendChild(h('tr', {}, h('td', { text: when(run.created_at) }), h('td', { text: run.step_name }), h('td', { text: run.card_title }), h('td', { text: run.lane_name }), h('td', { text: run.status }), h('td', { text: run.reason }))); });
    holder.replaceChildren(list.length ? table : h('p', { text: 'No steps have run yet.' }));
  }

  // ---- People (admin) ----
  async function people() {
    var list = (await api('GET', '/api/admin/accounts')).accounts;
    view.replaceChildren(h('h2', { text: 'People and agents' }));
    var keyBox = h('div', { id: 'key-box' });
    var table = h('table', { id: 'accounts-table' }, h('tr', {}, h('th', { text: 'Name' }), h('th', { text: 'Email' }), h('th', { text: 'Role' }), h('th', { text: 'Two-step' }), h('th', { text: 'Status' }), h('th', {})));
    list.forEach(function (a) {
      var mine = a.id === state.account.id, actions = h('td', {});
      function act(label, work, cls) { actions.appendChild(h('button', { class: 'small ' + (cls || 'ghost'), on: { click: function () { guard(work); } } }, label)); actions.appendChild(document.createTextNode(' ')); }
      if (a.kind === 'person') {
        if (!mine) act(a.role === 'admin' ? 'Make editor' : 'Make admin', async function () { await api('POST', '/api/admin/accounts/' + a.id + '/role', { role: a.role === 'admin' ? 'editor' : 'admin' }); await people(); });
        act('Reset password', async function () {
          var pw = h('input', { type: 'password', id: 'reset-password', autocomplete: 'new-password' });
          keyBox.replaceChildren(h('div', { class: 'box' }, h('div', { class: 'row' }, field('New password for ' + a.name + ' (12 or more characters)', pw),
            h('button', { id: 'reset-save', on: { click: function () { guard(async function () {
              await api('POST', '/api/admin/accounts/' + a.id + '/password', { password: pw.value }); keyBox.replaceChildren(); say('Password reset. ' + a.name + ' is signed out everywhere.', true); }); } } }, 'Save'))));
          pw.focus();
        });
        if (a.two_step) act('Reset two-step', async function () { await api('POST', '/api/admin/accounts/' + a.id + '/two-step-reset'); await people(); });
      } else {
        act('New key', async function () { var k = await api('POST', '/api/admin/agents/' + a.id + '/rotate'); await people(); showKey(a.name, k.key); });
      }
      if (!mine) act(a.active ? 'Switch off' : 'Switch on', async function () { await api('POST', '/api/admin/accounts/' + a.id + '/active', { active: !a.active }); await people(); }, a.active ? 'ghost' : '');
      table.appendChild(h('tr', { 'data-account': a.email || a.id }, h('td', { text: a.name + (mine ? ' (you)' : '') }), h('td', { text: a.email || '' }), h('td', { text: a.kind === 'agent' ? 'agent' : a.role }),
        h('td', { text: a.kind === 'agent' ? '' : (a.two_step ? 'on' : 'off') }), h('td', { text: a.active ? 'active' : 'off' }), actions));
    });
    view.appendChild(table);
    view.appendChild(keyBox);
    function showKey(name, key) { document.getElementById('key-box').replaceChildren(h('div', { class: 'box' }, h('p', { text: 'Key for ' + name + '. It is shown once. Put it in the agent\'s settings now.' }), h('code', { id: 'agent-key', text: key }))); }
    view.appendChild(h('h3', { text: 'Add a person' }));
    var name = h('input', { id: 'new-name' }), email = h('input', { id: 'new-email', type: 'email' }), role = h('select', { id: 'new-role' }, h('option', { value: 'editor', text: 'Editor' }), h('option', { value: 'admin', text: 'Admin' })), pw = h('input', { id: 'new-password', type: 'password', autocomplete: 'new-password' });
    view.appendChild(h('div', { class: 'row' }, field('Name', name), field('Email', email), field('Role', role), field('Starting password', pw),
      h('button', { id: 'new-add', on: { click: function () { guard(async function () { await api('POST', '/api/admin/accounts', { name: name.value, email: email.value, role: role.value, password: pw.value }); await people(); say('Added ' + name.value + '.', true); }); } } }, 'Add')));
    view.appendChild(h('h3', { text: 'Add an agent' }));
    var agent = h('input', { id: 'new-agent', placeholder: 'Hermes' });
    view.appendChild(h('div', { class: 'row' }, field('Name', agent), h('button', { id: 'agent-add', on: { click: function () { guard(async function () { var made = await api('POST', '/api/admin/agents', { name: agent.value }); await people(); showKey(agent.value, made.key); }); } } }, 'Add agent')));
    view.appendChild(h('p', { class: 'muted', text: 'Agents can read cards and add notes. They cannot edit, delete or sign in.' }));
  }

  var TABS = [['security', 'Security', security], ['archive', 'Archive', archive], ['history', 'History', history], ['lanes', 'Lanes', lanes], ['people', 'People', people]];
  async function boot(wanted) {
    state.session = await api('GET', '/api/session'); state.csrf = state.session.csrf; state.account = state.session.account;
    document.getElementById('who').textContent = state.account.name + ' (' + state.account.role + ')';
    var locked = state.session.must_set_up_two_step;
    var tabs = TABS.filter(function (t) { return (t[0] !== 'people' || state.account.role === 'admin') && (!locked || t[0] === 'security'); });
    var current = (tabs.find(function (t) { return t[0] === (wanted || location.hash.slice(1)); }) || tabs[0]);
    var nav = document.getElementById('tabs'); nav.replaceChildren();
    tabs.forEach(function (t) { nav.appendChild(h('button', { role: 'tab', id: 'tab-' + t[0], 'aria-selected': t === current ? 'true' : 'false', on: { click: function () { location.hash = t[0]; guard(function () { return boot(t[0]); }); } } }, t[1])); });
    await current[2]();
  }
  guard(function () { return boot(); });
})();
