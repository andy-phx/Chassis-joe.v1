// People drawer: the Chassis users list (users/<id> documents). Comments and @ tags point at these ids,
// so on Render they can map to real logins without rewriting the data.
import { useEffect, useRef, useState } from './shim/react.js';

const ROLES = ['Owner', 'Admin', 'Member'];
const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const blank = { name: '', email: '', role: 'Member' };

function check(fields) {
  if (!fields.name.trim()) return 'Give the person a name.';
  if (fields.email.trim() && !EMAIL.test(fields.email.trim())) return 'That email does not look right.';
  return '';
}

function PersonForm({ start, label, busy, onSubmit, onCancel }) {
  const [fields, setFields] = useState(start);
  const [message, setMessage] = useState('');
  const nameRef = useRef(null);
  useEffect(() => { nameRef.current?.focus(); }, []);
  const set = (key, value) => setFields(current => ({ ...current, [key]: value }));
  async function submit(event) {
    event.preventDefault();
    const problem = check(fields);
    if (problem) { setMessage(problem); return; }
    setMessage('');
    try { await onSubmit({ name: fields.name.trim(), email: fields.email.trim(), role: fields.role.trim() || 'Member' }); if (!start.name) setFields(blank); }
    catch (failure) { setMessage(failure?.message || 'That did not save. Try again.'); }
  }
  return (
    <form className="person-form" onSubmit={submit}>
      <label>Name<input ref={nameRef} value={fields.name} readOnly={busy} onChange={event => set('name', event.target.value)} autoComplete="off" required /></label>
      <label>Email<input type="email" value={fields.email} readOnly={busy} onChange={event => set('email', event.target.value)} autoComplete="off" /></label>
      <label>Role<input list="chassis-roles" value={fields.role} readOnly={busy} onChange={event => set('role', event.target.value)} autoComplete="off" /></label>
      {message ? <p role="alert">{message}</p> : null}
      <div className="person-actions">
        <button className="btn" type="submit" disabled={busy || undefined}>{busy ? 'Saving...' : label}</button>
        {onCancel ? <button className="btn ghost" type="button" onClick={onCancel}>Cancel</button> : null}
      </div>
    </form>
  );
}

export function PeopleDrawer({ users, me, canEdit, onClose, onAdd, onUpdate, onRemove, onPickMe }) {
  const [editing, setEditing] = useState(null), [removing, setRemoving] = useState(null), [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function run(action) {
    setBusy(true); setError('');
    try { await action(); } finally { setBusy(false); }
  }
  return (
    <>
      <div className="scrim on people-scrim" onClick={() => { if (!busy) onClose(); }} />
      <section className="drawer on editor-form people-drawer" role="dialog" aria-label="People">
        <header><h2>People</h2><button type="button" className="x" aria-label="Close people" onClick={() => { if (!busy) onClose(); }}>×</button></header>
        <div className="body">
          <p className="field-note">The people who use Chassis. Comments are signed by one of them, and typing @ in a comment lists them.</p>
          <datalist id="chassis-roles">{ROLES.map(role => <option key={role} value={role} />)}</datalist>
          {users.length ? <ul className="people-list">{users.map(user => <li key={user.id}>
            {editing === user.id ? <PersonForm start={{ name: user.name || '', email: user.email || '', role: user.role || '' }} label="Save" busy={busy}
              onCancel={() => setEditing(null)} onSubmit={fields => run(async () => { await onUpdate(user, fields); setEditing(null); })} />
              : <div className="person-row">
                <span className="avatar" aria-hidden="true">{(user.name || '?').trim().charAt(0).toUpperCase()}</span>
                <span className="person-who"><b>{user.name}</b>{me === user.id ? <span className="pill s-done">you</span> : null}
                  <small>{[user.role, user.email].filter(Boolean).join(' · ') || 'No email yet'}</small></span>
                {canEdit ? <span className="person-tools">
                  {me !== user.id ? <button type="button" className="btn ghost small" onClick={() => onPickMe(user.id)}>This is me</button> : null}
                  <button type="button" className="btn ghost small" onClick={() => { setRemoving(null); setEditing(user.id); }}>Edit</button>
                  <button type="button" className="btn ghost small danger" onClick={() => { setEditing(null); setRemoving(user.id); }}>Remove</button>
                </span> : null}
              </div>}
            {removing === user.id ? <div role="alertdialog" aria-label={`Remove ${user.name}?`} className="confirm-delete">
              <p>Remove <b>{user.name}</b>? Their comments stay, signed as a removed person.</p>
              <button type="button" className="btn danger-solid" disabled={busy || undefined}
                onClick={() => run(async () => { try { await onRemove(user); setRemoving(null); } catch (failure) { setError(failure?.message || 'That did not save. Try again.'); } })}>Remove</button>
              <button type="button" className="btn ghost" onClick={() => setRemoving(null)}>Keep</button>
            </div> : null}
          </li>)}</ul> : <p className="outline-empty">No one yet. Add yourself first, then the people you work with.</p>}
          {error ? <p role="alert">{error}</p> : null}
          {canEdit ? <section className="people-add" aria-label="Add a person"><h3 className="mono">Add a person</h3>
            <PersonForm start={blank} label="Add person" busy={busy} onSubmit={fields => run(() => onAdd(fields))} /></section> : null}
        </div>
      </section>
    </>
  );
}
