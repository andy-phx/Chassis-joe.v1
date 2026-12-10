// Comments on a card, under Notes in the edit panel. Each comment stores its author's user id, its
// text, its time and the ids of anyone tagged with @. Typing @ lists Chassis users from the People list.
import { useRef, useState } from './shim/react.js';
import { activityLabel } from './records.js';

// Finds an @ being typed just before the caret: returns where it starts and what follows it.
export function mentionAt(text, caret) {
  const before = text.slice(0, caret);
  const match = /(^|\s)@([^@\n]{0,40})$/.exec(before);
  if (!match) return null;
  return { start: caret - match[2].length - 1, query: match[2] };
}

export function matchUsers(users, query) {
  const q = query.toLowerCase();
  const starts = users.filter(u => (u.name || '').toLowerCase().startsWith(q));
  const inside = users.filter(u => !starts.includes(u) && (u.name || '').toLowerCase().includes(q));
  return [...starts, ...inside].slice(0, 6);
}

// Keeps only the tagged ids whose @Name is still in the text.
export function keptMentions(text, picked, users) {
  const byId = Object.fromEntries(users.map(u => [u.id, u]));
  return [...new Set(picked)].filter(id => byId[id] && text.includes(`@${byId[id].name}`));
}

function Body({ text, mentions, byId }) {
  const names = (mentions || []).map(id => byId[id]?.name).filter(Boolean).sort((a, b) => b.length - a.length);
  if (!names.length) return <p className="comment-text">{text}</p>;
  const escape = value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const parts = String(text).split(new RegExp(`(@(?:${names.map(escape).join('|')}))`, 'g'));
  return <p className="comment-text">{parts.map((part, index) => part.startsWith('@') && names.includes(part.slice(1))
    ? <span key={index} className="mention">{part}</span> : part)}</p>;
}

export function Comments({ comments, users, me, canEdit, onPickMe, onPost, onDelete, onOpenPeople }) {
  const [text, setText] = useState(''), [picked, setPicked] = useState([]);
  const [picker, setPicker] = useState(null), [busy, setBusy] = useState(false), [message, setMessage] = useState('');
  const [sure, setSure] = useState(null);
  const box = useRef(null);
  const byId = Object.fromEntries(users.map(u => [u.id, u]));
  const author = byId[me] ? me : '';
  const options = picker ? matchUsers(users, picker.query) : [];
  const open = Boolean(picker && options.length);

  function look(value, caret) {
    const found = mentionAt(value, caret);
    setPicker(found ? { ...found, index: 0 } : null);
  }
  function choose(user) {
    const el = box.current;
    const caret = el ? el.selectionStart : text.length;
    const start = picker ? picker.start : caret;
    const insert = `@${user.name} `;
    const next = text.slice(0, start) + insert + text.slice(caret);
    setText(next); setPicked(current => [...current, user.id]); setPicker(null);
    requestAnimationFrame(() => { if (el) { el.focus(); el.setSelectionRange(start + insert.length, start + insert.length); } });
  }
  async function post() {
    if (busy || !canEdit) return;
    if (!author) { setMessage('Pick who is commenting first.'); return; }
    if (!text.trim()) { setMessage('Write something first.'); return; }
    setBusy(true); setMessage('');
    try {
      await onPost({ author, text: text.trim(), mentions: keptMentions(text, picked, users) });
      setText(''); setPicked([]); setPicker(null);
    } catch (failure) { setMessage(failure?.message || 'The comment was not saved. Try again.'); }
    finally { setBusy(false); }
  }
  function onKeyDown(event) {
    if (open) {
      if (event.key === 'ArrowDown') { event.preventDefault(); setPicker(p => ({ ...p, index: (p.index + 1) % options.length })); return; }
      if (event.key === 'ArrowUp') { event.preventDefault(); setPicker(p => ({ ...p, index: (p.index - 1 + options.length) % options.length })); return; }
      if (event.key === 'Enter' || event.key === 'Tab') { event.preventDefault(); choose(options[picker.index] || options[0]); return; }
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); setPicker(null); return; }
    }
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) { event.preventDefault(); post(); }
  }

  return (
    <section className="comments" aria-label="Comments">
      <h3 className="mono">Comments <span>{comments.length}</span></h3>
      {comments.length ? <ul className="comment-list">{comments.map(comment => {
        const who = byId[comment.author];
        return <li key={comment.id} className="comment">
          <div className="comment-head"><span className="avatar" aria-hidden="true">{(who?.name || '?').charAt(0).toUpperCase()}</span>
            <b>{who ? who.name : 'Removed person'}</b><small>{activityLabel(comment.created_at)}</small>
            {canEdit ? sure === comment.id
              ? <span className="comment-confirm"><button type="button" className="link danger" onClick={async () => { setSure(null); try { await onDelete(comment); } catch (failure) { setMessage(failure?.message || 'The comment was not deleted.'); } }}>Delete it</button>
                <button type="button" className="link" onClick={() => setSure(null)}>Keep</button></span>
              : <button type="button" className="link" aria-label="Delete comment" onClick={() => setSure(comment.id)}>Delete</button> : null}</div>
          <Body text={comment.text} mentions={comment.mentions} byId={byId} />
        </li>;
      })}</ul> : null}
      {!users.length ? <div className="comment-empty"><p className="field-note">Add people first. Comments are signed by a person, and @ lists them.</p>
        {canEdit ? <button type="button" className="btn ghost small" onClick={onOpenPeople}>Add people</button> : null}</div>
        : canEdit ? <div className="composer">
          <label className="comment-as">Commenting as<select value={author} onChange={event => onPickMe(event.target.value)}>
            {!author ? <option value="">Pick who you are</option> : null}
            {users.map(u => <option key={u.id} value={u.id}>{u.name}</option>)}</select></label>
          <div className="composer-box">
            <textarea ref={box} rows={3} value={text} placeholder="Add a comment. Type @ to tag someone." aria-label="New comment"
              data-mention-open={open ? 'true' : undefined} readOnly={busy}
              role="combobox" aria-autocomplete="list" aria-expanded={open} aria-controls="mention-list"
              aria-activedescendant={open ? `mention-${options[picker.index]?.id}` : undefined}
              onChange={event => { setText(event.target.value); look(event.target.value, event.target.selectionStart); }}
              onClick={event => look(event.currentTarget.value, event.currentTarget.selectionStart)}
              onKeyDown={onKeyDown} onBlur={() => setTimeout(() => setPicker(null), 150)} />
            {open ? <ul className="mention-list" id="mention-list" role="listbox" aria-label="People to tag">{options.map((user, index) => (
              <li key={user.id} id={`mention-${user.id}`} role="option" aria-selected={index === picker.index}
                className={index === picker.index ? 'on' : undefined}
                onMouseDown={event => { event.preventDefault(); choose(user); }}>
                <span className="avatar" aria-hidden="true">{(user.name || '?').charAt(0).toUpperCase()}</span>
                <span><b>{user.name}</b>{user.role ? <small>{user.role}</small> : null}</span></li>))}</ul> : null}
          </div>
          {message ? <p role="alert">{message}</p> : null}
          <button type="button" className="btn small" disabled={busy || undefined} onClick={post}>{busy ? 'Posting...' : 'Post comment'}</button>
        </div> : null}
    </section>
  );
}
