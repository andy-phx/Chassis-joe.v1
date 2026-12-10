import { useEffect, useRef, useState } from './shim/react.js';
import { KIND_LABEL, ParentSelect, parentChoices } from './create.jsx';

const STATUSES = ['planned', 'in_progress', 'blocked', 'done'];

// Asana-style outline under the form: a venture lists its projects, and each project folds open
// to its sub-projects and tasks, as deep as they go.
const SWATCHES = ['#1F3A68', '#BB2532', '#0F7C86', '#2E7D4F', '#B7791F', '#6B46C1', '#5A6472'];

function OutlineRows({ items, open, flip, onOpen, depth }) {
  const status = value => <span className={`pill s-${value}`}>{String(value || '').replaceAll('_', ' ')}</span>;
  return <ul className={depth ? 'outline-sub' : undefined}>{items.map(item => {
    const kids = item.children || [];
    const shown = open.has(item.id);
    return <li key={item.id}>
      <div className="outline-row">
        {item.type === 'task' && !kids.length ? <i className={`dot s-${item.status}`} aria-hidden="true" />
          : <button type="button" className="outline-flip" aria-expanded={shown} disabled={!kids.length}
            aria-label={`${shown ? 'Hide' : 'Show'} ${kids.length} cards under ${item.title}`}
            onClick={() => flip(item.id)}>{kids.length ? (shown ? '▾' : '▸') : '·'}</button>}
        {item.type === 'initiative' && item.color ? <i className="swatch-dot" style={{ background: item.color }} aria-hidden="true" /> : null}
        <button type="button" className="outline-open" onClick={() => onOpen(item.id)}>{item.title}</button>
        {item.type === 'initiative' || kids.length ? <span className="mono outline-count">{item.done}/{item.total}</span> : null}
        {status(item.status)}
      </div>
      {kids.length && shown ? <OutlineRows items={kids} open={open} flip={flip} onOpen={onOpen} depth={depth + 1} /> : null}
    </li>;
  })}</ul>;
}

function Outline({ kind, items, onOpen }) {
  const [open, setOpen] = useState(() => new Set());
  if (!items) return null;
  const label = kind === 'venture' ? 'Projects' : kind === 'task' ? 'Sub-tasks' : 'Inside this project';
  function flip(id) { setOpen(current => { const next = new Set(current); if (next.has(id)) next.delete(id); else next.add(id); return next; }); }
  return (
    <section className="outline" aria-label={label}>
      <h3 className="mono">{label} <span>{items.length}</span></h3>
      {!items.length ? <p className="outline-empty">None yet. Use the + on the card to add one.</p>
        : <OutlineRows items={items} open={open} flip={flip} onOpen={onOpen} depth={0} />}
    </section>
  );
}

export function Editor({ record, comments, outline, onOpenChild, onDelete, belowCount = { projects: 0, tasks: 0 }, options, excluded = [], childTypes = [], message, canEdit = true, conflict, bindClose, onClose, onUseLatest, onSave }) {
  const titleRef = useRef(null);
  const saving = useRef(false);
  const alertRef = useRef(null);
  const keepRef = useRef(null);
  const restoreRef = useRef(null);
  const [fields, setFields] = useState({
    title: record.title, status: record.status, next_step: record.next_step,
    blocker_reason: record.blocker_reason, due_at: record.due_at,
    type: record.kind, parent: record.parent || '', notes: record.notes || '', color: record.color || '',
  });
  const [busy, setBusy] = useState(false);
  const [ask, setAsk] = useState(false);
  const [sure, setSure] = useState(false), [deleting, setDeleting] = useState(false), [deleteError, setDeleteError] = useState('');
  const task = fields.type === 'task';
  const kindChanged = fields.type !== record.kind;
  const skip = new Set(excluded);
  const choices = options ? parentChoices(fields.type, options).filter(c => !skip.has(c.id)) : [];
  const kindBlocked = {
    venture: childTypes.includes('task') ? 'move its tasks first' : '',
    initiative: '',
    task: childTypes.includes('initiative') ? 'move its projects first' : '',
  };
  useEffect(() => { titleRef.current?.focus(); }, []);
  useEffect(() => { if (conflict) alertRef.current?.focus(); }, [conflict]);
  useEffect(() => { if (ask) keepRef.current?.focus(); }, [ask]);
  const dirty = ['title', 'status', 'next_step', 'blocker_reason', 'due_at', 'notes', 'color'].some(key => (
    (fields[key] || '') !== (record[key] || '')
  ));
  function requestClose() {
    if (saving.current) return;
    if (ask) {
      setAsk(false);
      restoreRef.current?.focus();
      return;
    }
    if (!(conflict && dirty)) return onClose();
    restoreRef.current = document.activeElement;
    setAsk(true);
  }
  useEffect(() => { bindClose?.(requestClose); });
  function update(name, value) {
    setFields(current => {
      const next = { ...current, [name]: value };
      if (name === 'type') {
        const list = options ? parentChoices(value, options).filter(c => !skip.has(c.id)) : [];
        next.parent = value === record.kind ? (record.parent || '') : list.some(c => c.id === current.parent) ? current.parent : '';
      }
      return next;
    });
  }
  function whenIdle(action) {
    if (saving.current) return;
    action();
  }
  async function run(next) {
    if (saving.current || !canEdit) return;
    saving.current = true;
    setBusy(true);
    try {
      await onSave(next);
    } finally {
      saving.current = false;
      setBusy(false);
    }
  }
  function submit(event) {
    event.preventDefault();
    if (ask || conflict) return;
    const data = new FormData(event.currentTarget);
    const next = {
      title: String(data.get('title') ?? ''),
      status: String(data.get('status') ?? ''),
      next_step: String(data.get('next_step') ?? ''),
      blocker_reason: String(data.get('blocker_reason') ?? ''),
      due_at: String(data.get('due_at') ?? ''),
      notes: String(data.get('notes') ?? ''),
      type: fields.type, parent: fields.parent, color: fields.color,
    };
    run(next);
  }
  const locked = canEdit ? undefined : true;
  const description = canEdit ? undefined : 'editing-paused';
  const reconnect = canEdit ? undefined : 'Reconnect to edit';
  return (
    <>
      <div className="scrim on" onClick={requestClose} />
      <form className="drawer on editor-form" role="dialog" aria-label={`Edit ${record.title}`} onSubmit={submit}>
        <header><h2 title={record.title}>Edit {record.title}</h2><button type="button" className="x" aria-label="Close editor" onClick={requestClose}>×</button></header>
        <div className="body">
          {conflict ? <section className="conflict" role="alert">
            <h3 ref={alertRef} tabIndex={-1}>Your edit was not saved</h3>
            <p>This card changed while you were editing.</p>
            {conflict.latest ? conflict.rows.map(row => (
              <p key={row.key}>Latest: {row.latest} Yours: {row.yours}</p>
            )) : (
              <p>Couldn't load the latest version</p>
            )}
            {conflict.latest ? <button
              type="button"
              className="btn"
              aria-describedby={description}
              aria-disabled={locked}
              title={reconnect}
              onClick={() => run(fields)}
            >Keep mine and save again</button> : null}
            <button type="button" className="btn ghost" onClick={() => whenIdle(onUseLatest)}>Use latest</button>
          </section> : null}
          {ask ? <div role="alertdialog" aria-label="Discard your changes?">
            <p>Discard your changes?</p>
            <button type="button" className="btn" onClick={() => whenIdle(onClose)}>Discard</button>
            <button type="button" className="btn ghost" ref={keepRef} onClick={requestClose}>Keep editing</button>
          </div> : null}
          <label>Kind<select id="edit-kind" name="type" value={fields.type} disabled={busy} onChange={event => update('type', event.target.value)}>
            {['venture', 'initiative', 'task'].map(kind => <option key={kind} value={kind} disabled={kind !== record.kind && Boolean(kindBlocked[kind])}>
              {KIND_LABEL[kind]}{kind !== record.kind && kindBlocked[kind] ? ` (${kindBlocked[kind]})` : ''}</option>)}
          </select></label>
          {kindChanged && fields.type !== 'venture' ? <label>Goes under
            {choices.length ? <ParentSelect id="edit-parent" value={fields.parent} disabled={busy}
              choices={fields.parent ? choices : [{ id: '', label: 'Pick one', group: 'Choose' }, ...choices]} onChange={value => update('parent', value)} />
              : <span className="field-note">There is nowhere for a {KIND_LABEL[fields.type].toLowerCase()} to go yet.</span>}</label> : null}
          <label>Title<input id="edit-title" name="title" ref={titleRef} value={fields.title} readOnly={busy} onChange={event => update('title', event.target.value)} required autoComplete="off" /></label>
          <label>Status<select name="status" value={fields.status} disabled={busy} onChange={event => update('status', event.target.value)}>
            {STATUSES.map(status => <option key={status} value={status}>{status.replaceAll('_', ' ')}</option>)}
          </select></label>
          <label>Next step<input name="next_step" value={fields.next_step} readOnly={busy} onChange={event => update('next_step', event.target.value)} autoComplete="off" onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); if (canEdit && !busy && !conflict) event.currentTarget.form?.requestSubmit(); } }} /></label>
          {task ? <label>Blocker reason<input name="blocker_reason" value={fields.blocker_reason} readOnly={busy} onChange={event => update('blocker_reason', event.target.value)} autoComplete="off" /></label> : null}
          {task ? <label>Due date<input name="due_at" value={fields.due_at} readOnly={busy} placeholder="YYYY-MM-DD" onChange={event => update('due_at', event.target.value)} autoComplete="off" /></label> : null}
          <label>Notes<textarea id="edit-notes" name="notes" rows={4} value={fields.notes} readOnly={busy} onChange={event => update('notes', event.target.value)} /></label>
          {fields.type === 'initiative' ? <fieldset className="colors"><legend>Card color</legend>
            <div className="swatches">
              <button type="button" className={`swatch none${!fields.color ? ' on' : ''}`} aria-pressed={!fields.color} onClick={() => update('color', '')}>Default</button>
              {SWATCHES.map(color => <button key={color} type="button" className={`swatch${fields.color.toLowerCase() === color.toLowerCase() ? ' on' : ''}`}
                aria-pressed={fields.color.toLowerCase() === color.toLowerCase()} aria-label={`Color ${color}`} style={{ background: color }} onClick={() => update('color', color)} />)}
              <label className="swatch custom" title="Pick any color"><span className="sr">Custom color</span>
                <input type="color" value={fields.color || '#1f3a68'} disabled={busy} onChange={event => update('color', event.target.value)} /></label>
            </div></fieldset> : null}
          {message ? <p role="alert">{message}</p> : null}
          <button className="btn" type="submit" disabled={busy || undefined}
            aria-describedby={description} aria-disabled={locked} title={reconnect}>{busy ? 'Saving...' : 'Save'}</button>
          {comments || null}
          {onDelete ? <div className="danger-zone">
            {!sure ? <button type="button" className="btn ghost danger" disabled={busy || deleting || undefined} onClick={() => { setDeleteError(''); setSure(true); }}>Delete card</button>
              : <div role="alertdialog" aria-label={`Delete ${record.title}?`} className="confirm-delete">
                <p>Delete <b>{record.title}</b>{belowCount.projects || belowCount.tasks ? <> and everything under it: {[
                  belowCount.projects ? `${belowCount.projects} ${belowCount.projects === 1 ? 'project' : 'projects'}` : '',
                  belowCount.tasks ? `${belowCount.tasks} ${belowCount.tasks === 1 ? 'task' : 'tasks'}` : ''].filter(Boolean).join(' and ')}</> : null}? This can't be undone.</p>
                <button type="button" className="btn danger-solid" disabled={deleting || undefined} onClick={async () => {
                  setDeleting(true); setDeleteError('');
                  try { await onDelete(record); } catch (failure) { setDeleteError(failure?.message || 'The card was not deleted. Try again.'); setDeleting(false); }
                }}>{deleting ? 'Deleting...' : 'Delete'}</button>
                <button type="button" className="btn ghost" disabled={deleting || undefined} onClick={() => setSure(false)}>Keep it</button>
              </div>}
            {deleteError ? <p role="alert">{deleteError}</p> : null}
          </div> : null}
          <Outline kind={record.kind} items={outline} onOpen={id => whenIdle(() => onOpenChild?.(id))} />
        </div>
      </form>
    </>
  );
}
