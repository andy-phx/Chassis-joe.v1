// Homer: one floating chat box that stays on screen across views. Inside a venture it answers about that venture;
// on the main board it answers across all ventures. Read only: it never writes cards.
import { useEffect, useMemo, useRef, useState } from './shim/react.js';
import { BOARD, RECENT, boardContext, buildPrompt, scopeMessages, summaryPrompt, toCondense, unsummarized } from './homer.js';
import { phoenixToday } from './data.js';

const OPEN_KEY = 'chassis-homer-open';
const newId = () => `homer-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7).replace(/[^a-z0-9]/g, 'x')}`;
function loadOpen() { try { return localStorage.getItem(OPEN_KEY) === '1'; } catch { return false; } }
function saveOpen(on) { try { localStorage.setItem(OPEN_KEY, on ? '1' : '0'); } catch { /* per-viewer convenience only */ } }
function failureText(failure) {
  if (failure?.code === 'not_granted') return 'Homer needs your OK to ask Claude. Allow it when Claude asks, then send again.';
  if (failure?.code === 'rate_limited') return 'Homer is getting too many questions right now. Try again in a minute.';
  return 'Homer could not answer just now. Your question is saved; send it again to retry.';
}

export function Homer({ db, store, scope, ventureTitle, comments, users, me, canEdit }) {
  const [open, setOpen] = useState(loadOpen);
  const [messages, setMessages] = useState([]), [summaries, setSummaries] = useState({});
  const [sample, setSample] = useState(undefined);
  const [text, setText] = useState(''), [busy, setBusy] = useState(false), [live, setLive] = useState(''), [error, setError] = useState('');
  const listRef = useRef(null), boxRef = useRef(null), abortRef = useRef(null), condensing = useRef(new Set());

  useEffect(() => {
    let cancelled = false;
    (async () => { const s = await (window.claude?.use?.('sample') ?? null); if (!cancelled) setSample(() => s); })();
    return () => { cancelled = true; };
  }, []);
  useEffect(() => {
    if (!db) return undefined;
    const stops = [
      db.collection('homer_messages').onSnapshot(snap => setMessages(snap.docs.filter(d => d.exists).map(d => ({ ...d.data(), id: d.data().id || d.id }))), () => {}),
      db.collection('homer_summaries').onSnapshot(snap => setSummaries(Object.fromEntries(snap.docs.filter(d => d.exists).map(d => [d.id, d.data()]))), () => {}),
    ];
    return () => stops.forEach(stop => stop());
  }, [db]);

  const list = useMemo(() => scopeMessages(messages, scope), [messages, scope]);
  const summary = summaries[scope] || null;
  const where = scope === BOARD ? 'All ventures' : (ventureTitle || 'This venture');
  const names = useMemo(() => Object.fromEntries((users || []).map(u => [u.id, u.name])), [users]);

  useEffect(() => { const el = listRef.current; if (el) el.scrollTop = el.scrollHeight; }, [list.length, live, open, scope]);
  useEffect(() => { setError(''); }, [scope]);
  useEffect(() => () => abortRef.current?.abort(), []);

  function toggle() { setOpen(on => { saveOpen(!on); return !on; }); }

  async function condense(all, at, title) {
    const batch = toCondense(all, summaries[at]);
    if (!batch.length || condensing.current.has(at) || !sample?.json) return;
    condensing.current.add(at);
    try {
      const previous = summaries[at];
      const value = await sample.json(summaryPrompt({ scope: at, ventureTitle: title, previous: previous?.text, messages: batch }), { cache: false });
      const next = String(value?.summary || '').trim();
      if (!next) return;
      const now = new Date().toISOString();
      await db.doc(`homer_summaries/${at}`).set({ id: at, scope: at, text: next, through: batch.at(-1).created_at,
        version: (previous?.version || 0) + 1, created_at: previous?.created_at || now, updated_at: now });
    } catch { /* the summary catches up on the next question */ } finally { condensing.current.delete(at); }
  }

  async function send() {
    const question = text.trim();
    if (!question || busy || !db || !canEdit || !sample) return;
    const at = scope, title = ventureTitle;
    setBusy(true); setError('');
    const asked = new Date().toISOString();
    const mine = { id: newId(), scope: at, role: 'user', text: question, author: me || '', version: 1, created_at: asked, updated_at: asked };
    try { await db.doc(`homer_messages/${mine.id}`).set(mine); }
    catch { setError('Your question was not saved. Check the store connection and try again.'); setBusy(false); return; }
    setText('');
    const history = unsummarized(list, summary).slice(-RECENT);
    const prompt = buildPrompt({ scope: at, ventureTitle: title, context: boardContext(store, at, comments, users), summary, history,
      question, names, askerName: names[me], today: phoenixToday() });
    const controller = new AbortController(); abortRef.current = controller;
    let answer = '';
    try {
      const result = await sample(prompt, { cache: false, signal: controller.signal, onText: ({ text: whole }) => setLive(whole) });
      answer = String(result?.text || '').trim();
    } catch (failure) {
      if (!controller.signal.aborted) setError(failureText(failure));
      setLive(''); setBusy(false); return;
    }
    setLive('');
    const done = new Date().toISOString();
    const reply = { id: newId(), scope: at, role: 'homer', text: answer || 'I have no answer for that.', author: '', version: 1, created_at: done, updated_at: done };
    try { await db.doc(`homer_messages/${reply.id}`).set(reply); }
    catch { setError('Homer answered, but the answer was not saved.'); }
    setBusy(false);
    requestAnimationFrame(() => boxRef.current?.focus());
    condense([...list, mine, reply], at, title);
  }
  function onKeyDown(event) {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); send(); }
    if (event.key === 'Escape') { event.stopPropagation(); toggle(); }
  }

  if (sample === null) return null;
  const ready = Boolean(db && sample && canEdit);
  return <>
    <button type="button" className={`homer-fab${open ? ' on' : ''}`} onClick={toggle} aria-expanded={open} aria-controls="homer-panel">
      <span aria-hidden="true">✦</span> Homer</button>
    {open ? <section id="homer-panel" className="homer-panel" role="dialog" aria-label={`Homer chat: ${where}`}>
      <header className="homer-head"><div><b>Homer</b><small className="mono">{where}</small></div>
        <button type="button" className="link" onClick={toggle} aria-label="Close Homer">Close</button></header>
      {summary?.text ? <details className="homer-summary"><summary>Summary so far</summary><p>{summary.text}</p></details> : null}
      <div className="homer-list" ref={listRef} aria-live="polite">
        {!list.length && !live ? <p className="homer-empty">{scope === BOARD
          ? 'Ask about any venture on the board, like "What\'s blocked across everything?"'
          : `Ask about ${where}, like "What's stuck here?" or "What should I do next?"`}</p> : null}
        {list.map(m => <div key={m.id} className={`homer-msg ${m.role === 'homer' ? 'from-homer' : 'from-me'}`}>
          <small>{m.role === 'homer' ? 'Homer' : (names[m.author] || 'You')}</small><p>{m.text}</p></div>)}
        {busy ? <div className="homer-msg from-homer"><small>Homer</small><p>{live || 'Thinking…'}</p></div> : null}
      </div>
      {error ? <p className="homer-error" role="alert">{error}</p> : null}
      <div className="homer-compose">
        <textarea ref={boxRef} rows={2} value={text} onChange={event => setText(event.target.value)} onKeyDown={onKeyDown}
          readOnly={busy || !ready} aria-label={`Ask Homer about ${where}`}
          placeholder={!db || !canEdit ? 'Homer is paused until the store reconnects.' : sample === undefined ? 'Connecting…' : 'Ask Homer…'} />
        <button type="button" className="btn small" onClick={send} disabled={busy || !ready || !text.trim() || undefined}>{busy ? '…' : 'Send'}</button>
      </div>
      <p className="homer-foot">Reads this board. Can't change cards yet.</p>
    </section> : null}
  </>;
}
