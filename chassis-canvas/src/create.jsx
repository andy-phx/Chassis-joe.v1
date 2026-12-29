// "Add card" drawer: creates a venture, initiative or task with its parent link.
import { useEffect, useRef, useState } from './shim/react.js';

const STATUSES = ['planned', 'in_progress', 'blocked', 'done'];
export const KIND_LABEL = { venture: 'Venture', initiative: 'Project', task: 'Task' };
// Which cards each kind can sit under: a project under a venture or another project, a task under a project or another task.
export function parentChoices(type, options) {
  if (type === 'initiative') return [...options.venture.map(v => ({ ...v, group: 'Ventures' })), ...options.initiative.map(i => ({ ...i, group: 'Projects' }))];
  if (type === 'task') return [...options.initiative.map(i => ({ ...i, group: 'Projects' })), ...(options.task || []).map(t => ({ ...t, group: 'Tasks (as a sub-task)' }))];
  return [];
}
export function ParentSelect({ id, value, choices, disabled, onChange }) {
  const groups = [...new Set(choices.map(c => c.group))];
  return <select id={id} name="parent" value={value} disabled={disabled} onChange={event => onChange(event.target.value)}>
    {groups.map(group => <optgroup key={group} label={group}>{choices.filter(c => c.group === group).map(c => <option key={c.id} value={c.id}>{c.label}</option>)}</optgroup>)}
  </select>;
}

export function slug(text) {
  return String(text || '').toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40).replace(/-+$/, '') || 'card';
}

export function CreateDrawer({ options, defaults, onClose, onCreate }) {
  const titleRef = useRef(null);
  const [fields, setFields] = useState({ type: defaults.type, parent: defaults.parent || '', title: '', status: 'planned',
    next_step: '', blocker_reason: '', due_at: '' });
  const [busy, setBusy] = useState(false), [message, setMessage] = useState('');
  useEffect(() => { titleRef.current?.focus(); }, []);
  const lock = defaults.lock || null;
  const kinds = defaults.kinds || ['venture', 'initiative', 'task'];
  const parents = parentChoices(fields.type, options);
  function update(name, value) {
    setFields(current => {
      const next = { ...current, [name]: value };
      if (name === 'type') {
        const list = parentChoices(value, options);
        next.parent = lock ? lock.id : list.some(item => item.id === current.parent) ? current.parent
          : (value === defaults.type && defaults.parent) || list[0]?.id || '';
      }
      return next;
    });
  }
  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    if (!fields.title.trim()) { setMessage('Give the card a title.'); return; }
    if (fields.type !== 'venture' && !fields.parent) { setMessage(`Pick where this ${KIND_LABEL[fields.type].toLowerCase()} goes.`); return; }
    if (fields.type === 'task' && fields.status === 'blocked' && !fields.blocker_reason.trim()) { setMessage('Add a blocker reason when a task is blocked.'); return; }
    if (fields.type === 'task' && fields.due_at && !/^\d{4}-\d{2}-\d{2}$/.test(fields.due_at)) { setMessage('Write the due date as YYYY-MM-DD.'); return; }
    setBusy(true); setMessage('');
    try { await onCreate(fields); }
    catch (failure) { setMessage(failure?.message || 'The card was not saved. Try again.'); setBusy(false); }
  }
  const task = fields.type === 'task';
  return (
    <>
      <div className="scrim on" onClick={() => { if (!busy) onClose(); }} />
      <form className="drawer on editor-form" role="dialog" aria-label="Add a card" onSubmit={submit}>
        <header><h2>{lock ? `Add under ${lock.title}` : 'Add a card'}</h2><button type="button" className="x" aria-label="Close" onClick={() => { if (!busy) onClose(); }}>×</button></header>
        <div className="body">
          {kinds.length > 1 ? <label>Kind<select id="new-type" name="type" value={fields.type} disabled={busy} onChange={event => update('type', event.target.value)}>
            {kinds.map(kind => <option key={kind} value={kind} disabled={kind !== 'venture' && !parentChoices(kind, options).length}>
              {lock && kind === 'initiative' && lock.kind === 'initiative' ? 'Sub-project' : KIND_LABEL[kind]}</option>)}
          </select></label> : <p className="drawer-kind mono">New {lock?.kind === 'task' ? 'sub-task' : KIND_LABEL[fields.type].toLowerCase()}</p>}
          {fields.type === 'venture' ? null : lock ? <p className="drawer-under">Under <b>{lock.title}</b></p>
            : <label>Goes under<ParentSelect id="new-parent" value={fields.parent} choices={parents} disabled={busy} onChange={value => update('parent', value)} /></label>}
          <label>Title<input id="new-title" name="title" ref={titleRef} value={fields.title} readOnly={busy} onChange={event => update('title', event.target.value)} required autoComplete="off" /></label>
          <label>Status<select id="new-status" name="status" value={fields.status} disabled={busy} onChange={event => update('status', event.target.value)}>
            {STATUSES.map(status => <option key={status} value={status}>{status.replaceAll('_', ' ')}</option>)}
          </select></label>
          <label>Next step<input id="new-next" name="next_step" value={fields.next_step} readOnly={busy} onChange={event => update('next_step', event.target.value)} autoComplete="off" /></label>
          {task ? <label>Blocker reason<input id="new-blocker" name="blocker_reason" value={fields.blocker_reason} readOnly={busy} onChange={event => update('blocker_reason', event.target.value)} autoComplete="off" /></label> : null}
          {task ? <label>Due date<input id="new-due" name="due_at" value={fields.due_at} readOnly={busy} placeholder="YYYY-MM-DD" onChange={event => update('due_at', event.target.value)} autoComplete="off" /></label> : null}
          {message ? <p role="alert">{message}</p> : null}
          <button className="btn" type="submit" disabled={busy || undefined}>{busy ? 'Adding...' : 'Add card'}</button>
        </div>
      </form>
    </>
  );
}
