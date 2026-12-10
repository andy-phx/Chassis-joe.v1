// Store-side model: turns the flat record documents into what Joe's canvas expects.
// Ports the health rules from src/chassis/portal/health.py (handoff branch).
const TASK_DUE_SOON_DAYS = 3, MILESTONE_SOON_DAYS = 7, STALE_DAYS = 14;
const KINDS = new Set(['venture', 'initiative', 'task']);

export function phoenixToday() {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Phoenix' }).format(new Date());
}
function dayNumber(value) {
  const text = String(value || '').slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) return null;
  return Date.UTC(+text.slice(0, 4), +text.slice(5, 7) - 1, +text.slice(8, 10)) / 86400000;
}
function phoenixDay(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return dayNumber(new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Phoenix' }).format(date));
}
const result = (color, ...reasons) => ({ color, reasons: [...new Set(reasons)] });

function taskHealth(record, today) {
  const due = dayNumber(record.due_at), activity = record.updated_at ? phoenixDay(record.updated_at) : null;
  if (record.status === 'done') return result('green', 'done');
  if (record.status === 'blocked') return result('red', 'blocked');
  if (due != null && due < today) return result('red', 'overdue');
  if (due != null && due - today <= TASK_DUE_SOON_DAYS) return result('yellow', 'due_soon');
  if (activity != null && today - activity > STALE_DAYS) return result('yellow', 'stale');
  if (due == null && activity == null) return result('unknown', 'no_signal');
  return result('green', 'on_track');
}

function health(record, children, today, byId) {
  if (record.type === 'task') {
    const value = taskHealth(record, today);
    if ((record.depends_on || []).some(dep => byId[dep] && byId[dep].status !== 'done')) value.reasons.push('waiting_on');
    return value;
  }
  const milestone = dayNumber(record.milestone_due_at);
  const days = milestone == null ? null : milestone - today;
  if (days != null && days < 0 && record.status !== 'done') return result('red', 'milestone_overdue');
  const active = children.filter(child => child.status !== 'done');
  const known = active.map(child => child.health).filter(value => value.color !== 'unknown');
  const rank = { green: 0, yellow: 1, red: 2 };
  let value;
  if (known.length) {
    const color = known.map(v => v.color).sort((a, b) => rank[b] - rank[a])[0];
    value = result(color, ...known.filter(v => v.color === color).flatMap(v => v.reasons));
  } else if (active.length) value = result('unknown', 'no_signal');
  else if (children.length) value = result('green', 'done');
  else if (milestone != null) value = result('green', record.status === 'done' ? 'done' : 'on_track');
  else value = result('unknown', 'no_signal');
  if (days != null && days >= 0 && days <= MILESTONE_SOON_DAYS) {
    const reasons = ['yellow', 'red'].includes(value.color) ? value.reasons : [];
    value = result(value.color === 'red' ? 'red' : 'yellow', 'milestone_soon', ...reasons);
  }
  return value;
}

// A project (initiative) can sit under a venture or under another project; a task sits under a project,
// and a sub-task is a task whose parent is a task.
const PARENTS = { initiative: new Set(['venture', 'initiative']), task: new Set(['initiative', 'task']) };
export function fitsUnder(type, parentType) { return Boolean(PARENTS[type]?.has(parentType)); }

// Restricted records stay out of every rendered view, as in Joe's portal.
export function visibleRecords(docs) {
  return (docs || []).filter(r => r && KINDS.has(r.type) && r.sensitivity !== 'restricted' && r.id);
}

export function buildModel(docs) {
  const records = visibleRecords(docs);
  const today = dayNumber(phoenixToday());
  const byId = Object.fromEntries(records.map(r => [r.id, r]));
  const kids = {};
  for (const r of records) if (r.parent && r.parent !== r.id && byId[r.parent] && fitsUnder(r.type, byId[r.parent].type)) (kids[r.parent] ||= []).push(r);
  const byTitle = (a, b) => String(a.title || '').localeCompare(String(b.title || ''));
  const computed = {};
  const visiting = new Set();
  function enrich(record) {
    if (computed[record.id]) return computed[record.id];
    if (visiting.has(record.id)) return { ...record, health: result('unknown', 'no_signal'), children: [] };
    visiting.add(record.id);
    const children = (kids[record.id] || []).map(enrich).sort((a, b) => (a.type === b.type ? 0 : a.type === 'initiative' ? -1 : 1) || byTitle(a, b));
    const value = { ...record, health: health(record, children, today, byId), children };
    const stamps = [record.updated_at, ...children.map(c => c.last_activity_at)].filter(Boolean).sort();
    value.last_activity_at = stamps.at(-1) || null;
    computed[record.id] = value;
    return value;
  }
  records.forEach(enrich);
  const projectsUnder = node => node.children.filter(c => c.type === 'initiative').flatMap(c => [c, ...projectsUnder(c)]);
  const tasksUnder = node => node.children.flatMap(c => c.type === 'task' ? [c, ...tasksUnder(c)] : tasksUnder(c));
  const ventures = records.filter(r => r.type === 'venture').map(r => computed[r.id]).sort(byTitle).map(v => {
    const initiatives = projectsUnder(v);
    const tasks = tasksUnder(v);
    return { ...v, counts: { initiatives: initiatives.length, tasks: tasks.length,
      done: tasks.filter(t => t.status === 'done').length, blocked: tasks.filter(t => t.status === 'blocked').length } };
  });
  function detail(ventureId) {
    const venture = ventures.find(v => v.id === ventureId);
    if (!venture) return null;
    const initiatives = projectsUnder(venture).map(i => { const all = tasksUnder(i);
      return { ...i, progress: { done: all.filter(t => t.status === 'done').length, total: all.length } }; });
    const tasks = Object.fromEntries(initiatives.map(i => [i.id, i.children.filter(c => c.type === 'task')]));
    const edges = [];
    for (const task of tasksUnder(venture)) for (const dep of task.depends_on || []) {
      if (byId[dep]) edges.push({ from: dep, to: task.id, blocking: byId[dep].status !== 'done' });
    }
    return { venture, initiatives, tasks, graph: { edges } };
  }
  function search(query) {
    const q = String(query || '').trim().toLowerCase();
    if (!q) return [];
    return records.filter(r => [r.title, r.next_step, r.body, r.owner].some(f => String(f || '').toLowerCase().includes(q)))
      .slice(0, 25).map(r => ({ id: r.id, type: r.type, title: r.title }));
  }
  return { ventures, detail, search, byId, rich: computed };
}
