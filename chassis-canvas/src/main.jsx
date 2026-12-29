// Joe's App (frontend/src/main.jsx) with the HTTP portal swapped for the page's own db store.
import { useEffect, useMemo, useRef, useState } from './shim/react.js';
import { createRoot } from './shim/react-dom.js';
import { Canvas } from './canvas.jsx';
import { CommandBar } from './command-bar.jsx';
import { applyCommandView } from './commands.js';
import { HoverCard } from './nodes.jsx';
import { Editor } from './editor.jsx';
import { cardFrom, editChanges, linkChange, nextUndoStack, overviewNodes, presentGraph, priorValues, readVenture, ventureModel } from './records.js';
import { roundPoint } from './place.js';
import { buildModel } from './data.js';
import { CreateDrawer, slug } from './create.jsx';
import { PeopleDrawer } from './people.jsx';
import { Comments } from './comments.jsx';
import { Homer } from './homer.jsx';

const EMPTY_LAYOUT = { positions: {}, collapsed: [], hidden: [], viewport: { x: 0, y: 0, zoom: 1 } };
const CONFLICT = 'This card changed before your save landed. Your edit was not saved.';

function systemTheme() { return matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark'; }
window.chassisTheme = () => document.documentElement.dataset.theme || systemTheme();

function applyPending(nodes, pending) {
  if (!pending) return nodes;
  return nodes.map(node => node.id === pending.id ? { ...node, data: { ...node.data, ...pending.changes,
    health: pending.changes.status === 'blocked' ? 'red' : pending.changes.status === 'done' ? 'green' : node.data.health } } : node);
}
function clone(value) { return JSON.parse(JSON.stringify(value)); }
const OPEN_KEY = 'chassis-open-trees';
function loadOpen() { try { return new Set(JSON.parse(localStorage.getItem(OPEN_KEY) || '[]')); } catch { return new Set(); } }
function saveOpen(set) { try { localStorage.setItem(OPEN_KEY, JSON.stringify([...set])); } catch { /* per-viewer convenience only */ } }
const byTitle = (a, b) => String(a.title || '').localeCompare(String(b.title || ''));
const ME_KEY = 'chassis-me';
function loadMe() { try { return localStorage.getItem(ME_KEY) || ''; } catch { return ''; } }
function saveMe(id) { try { localStorage.setItem(ME_KEY, id); } catch { /* per-viewer convenience only */ } }
const newId = prefix => `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7).replace(/[^a-z0-9]/g, 'x')}`;

function App() {
  const [docs, setDocs] = useState(null);
  const [layout, setLayout] = useState(EMPTY_LAYOUT);
  const [link, setLink] = useState('connecting');
  const [writes, setWrites] = useState(false);
  const [theme, setTheme] = useState(window.chassisTheme());
  const [ventureId, setVentureId] = useState(readVenture(location.hash));
  const [editor, setEditor] = useState(null), [fieldMessage, setFieldMessage] = useState('');
  const [conflict, setConflict] = useState(null), [generation, setGeneration] = useState(0);
  const [notice, setNotice] = useState('');
  const [undo, setUndo] = useState([]), [pending, setPending] = useState(null), [focusId, setFocusId] = useState(null);
  const [query, setQuery] = useState(''), [hits, setHits] = useState([]), [hover, setHover] = useState(null);
  const [creating, setCreating] = useState(null);
  const [expanded, setExpanded] = useState(loadOpen);
  const [items, setItems] = useState([]);
  const [users, setUsers] = useState([]), [comments, setComments] = useState([]), [me, setMe] = useState(loadMe), [peopleOpen, setPeopleOpen] = useState(false);
  const [commandOpen, setCommandOpen] = useState(false), [viewMode, setViewMode] = useState('show-all'), [fitSignal, setFitSignal] = useState(0);
  const dbRef = useRef(null), layoutRef = useRef(EMPTY_LAYOUT), timer = useRef(0), layoutBusy = useRef(false), closeRef = useRef(() => {});
  const serverLayout = useRef(null), pendingLayout = useRef({ positions: {}, hidden: null }), lastSaved = useRef('');
  const docsRef = useRef([]);
  const canEdit = writes && link === 'live';

  useEffect(() => {
    document.body.tabIndex = -1;
    const onHash = () => { setHover(null); setVentureId(readVenture(location.hash)); };
    const media = matchMedia('(prefers-color-scheme: light)');
    const onMedia = () => setTheme(window.chassisTheme());
    window.addEventListener('hashchange', onHash);
    media.addEventListener('change', onMedia);
    let stops = [], slow = setTimeout(() => setLink(current => current === 'connecting' ? 'slow' : current), 10000);
    let cancelled = false;
    (async () => {
      const [db, user] = await Promise.all([window.claude?.use?.('db') ?? null, window.claude?.use?.('user') ?? null]);
      if (cancelled) return;
      if (!db) { clearTimeout(slow); setLink('none'); setDocs([]); return; }
      dbRef.current = db;
      let may = null;
      try { may = await user?.can?.('data.write'); } catch { may = null; }
      setWrites(may !== false);
      stops.push(db.collection('records').onSnapshot(snap => {
        const list = snap.docs.filter(d => d.exists).map(d => ({ ...d.data(), id: d.data().id || d.id }));
        docsRef.current = list; setDocs(list);
        if (!snap.metadata.fromCache) { clearTimeout(slow); setLink('live'); }
      }, () => { clearTimeout(slow); setLink('offline'); setDocs(current => current || []); }));
      stops.push(db.collection('users').onSnapshot(snap => {
        setUsers(snap.docs.filter(d => d.exists).map(d => ({ ...d.data(), id: d.data().id || d.id }))
          .sort((a, b) => String(a.name || '').localeCompare(String(b.name || ''))));
      }, () => {}));
      stops.push(db.collection('comments').onSnapshot(snap => {
        setComments(snap.docs.filter(d => d.exists).map(d => ({ ...d.data(), id: d.data().id || d.id })));
      }, () => {}));
      stops.push(db.collection('board_items').onSnapshot(snap => {
        setItems(snap.docs.filter(d => d.exists).map(d => ({ ...d.data(), id: d.data().id || d.id })));
      }, () => {}));
      stops.push(db.doc('layout/main').onSnapshot(snap => {
        const data = snap.exists ? snap.data() : {};
        serverLayout.current = data;
        if (layoutBusy.current || timer.current) return;
        // an older copy of the layout arriving after our own save must not move cards back
        if (lastSaved.current && data.saved_at && data.saved_at < lastSaved.current) return;
        const next = { ...EMPTY_LAYOUT, ...data };
        layoutRef.current = next; setLayout(next);
      }, () => {}));
    })();
    return () => { cancelled = true; clearTimeout(slow); stops.forEach(stop => stop()); window.removeEventListener('hashchange', onHash); media.removeEventListener('change', onMedia); };
  }, []);

  const store = useMemo(() => buildModel(docs || []), [docs]);
  const detail = ventureId ? store.detail(ventureId) : null;

  useEffect(() => {
    function onKey(event) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); setCommandOpen(true); return; }
      const inHomer = event.target?.closest?.('.homer-panel');
      if (event.key === 'Escape') {
        if (inHomer || event.target?.closest?.('[data-mention-open="true"]')) return;
        if (commandOpen) { event.preventDefault(); setCommandOpen(false); return; }
        if (peopleOpen) { event.preventDefault(); setPeopleOpen(false); return; }
        if (creating) { event.preventDefault(); setCreating(null); return; }
        if (editor) { event.preventDefault(); closeRef.current(); return; }
        if (hits.length) { event.preventDefault(); setHits([]); return; }
        if (readVenture(location.hash)) location.hash = '#/';
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z' && !inHomer && !editor && !commandOpen && !peopleOpen && canEdit) { event.preventDefault(); undoLast(); }
    }
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  });
  function toggle() {
    const next = theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next; setTheme(next);
  }
  function showNotice(text) { setNotice(text); }
  // Card positions are saved as changes on top of the latest saved layout, one save at a time,
  // so a slow save, a late copy or another open window can't put moved cards back where they were.
  // Panning and zooming are not saved (the board fits itself on open).
  function persistLayout(next, change) {
    if (!canEdit || !dbRef.current) return;
    layoutRef.current = next; setLayout(next);
    if (change?.positions) Object.assign(pendingLayout.current.positions, change.positions);
    if (change?.hidden) pendingLayout.current.hidden = change.hidden;
    clearTimeout(timer.current);
    timer.current = setTimeout(flushLayout, 400);
  }
  async function flushLayout() {
    timer.current = 0;
    // wait for the saved layout to load first, so a save never starts from an empty one
    if (layoutBusy.current || !serverLayout.current) { timer.current = setTimeout(flushLayout, 250); return; }
    const { positions, hidden } = pendingLayout.current;
    if (!Object.keys(positions).length && !hidden) return;
    pendingLayout.current = { positions: {}, hidden: null };
    const base = serverLayout.current || {};
    const savedAt = new Date().toISOString();
    const doc = { ...EMPTY_LAYOUT, ...base, positions: { ...(base.positions || {}), ...positions }, hidden: hidden || base.hidden || [], saved_at: savedAt };
    lastSaved.current = savedAt; layoutBusy.current = true;
    try { await dbRef.current.doc('layout/main').set(clone(doc)); serverLayout.current = doc; }
    catch (failure) {
      pendingLayout.current = { positions: { ...positions, ...pendingLayout.current.positions }, hidden: pendingLayout.current.hidden || hidden };
      showNotice('Card positions could not be saved. Try moving the card again.');
    } finally { layoutBusy.current = false; }
  }
  function onLayout(moved) {
    if (!moved.length) return;
    const positions = { ...(layoutRef.current.positions || {}) }, change = {};
    for (const node of moved) positions[node.id] = change[node.id] = roundPoint(node.position);
    persistLayout({ ...layoutRef.current, positions }, { positions: change });
  }
  function hideCard(id) {
    const hidden = [...new Set([...(layoutRef.current.hidden || []), id])].sort();
    persistLayout({ ...layoutRef.current, hidden }, { hidden });
  }
  async function writeRecord(id, changes, expected) {
    const current = docsRef.current.find(doc => doc.id === id);
    if (!current) throw Object.assign(new Error('That card no longer exists.'), { code: 'missing' });
    if (Number.isInteger(expected) && (current.version || 0) !== expected) throw Object.assign(new Error(CONFLICT), { code: 'conflict', latest: current });
    const version = (current.version || 0) + 1;
    const body = { ...changes, version, updated_at: new Date().toISOString(), updated_by: 'canvas' };
    for (const key of Object.keys(body)) if (body[key] === undefined) body[key] = null;
    await dbRef.current.doc(`records/${id}`).update(body);
    return { ...current, ...body };
  }
  function createOptions() {
    const visible = store.ventures;
    const venture = visible.map(v => ({ id: v.id, label: v.title }));
    const initiative = [], task = [];
    const walk = (node, v, trail) => node.children.forEach(c => {
      (c.type === 'initiative' ? initiative : task).push({ id: c.id, label: `${[...trail, c.title].join(' › ')} (${v.title})`, venture: v.id });
      walk(c, v, [...trail, c.title]);
    });
    visible.forEach(v => walk(v, v, []));
    return { venture, initiative, task };
  }
  function openCreate() {
    if (!canEdit) return;
    const opts = createOptions();
    const here = ventureId && detail ? detail : null;
    const defaults = here ? { type: here.initiatives.length ? 'task' : 'initiative',
      parent: here.initiatives.length ? here.initiatives[0].id : here.venture.id } : { type: 'venture', parent: '' };
    setEditor(null); setCreating({ options: opts, defaults });
  }
  async function createCard(fields) {
    if (!canEdit || !dbRef.current) throw new Error('Editing is paused until the store reconnects.');
    const parent = fields.type === 'venture' ? null : docsRef.current.find(doc => doc.id === fields.parent);
    if (fields.type !== 'venture' && !parent) throw new Error('That parent card no longer exists.');
    const ids = new Set(docsRef.current.map(doc => doc.id));
    let id = `${fields.type}-${slug(fields.title)}`;
    while (ids.has(id)) id = `${fields.type}-${slug(fields.title)}-${Math.random().toString(36).slice(2, 6).replace(/[^a-z0-9]/g, 'x')}`;
    const now = new Date().toISOString();
    const record = { id, type: fields.type, title: fields.title.trim(), status: fields.status, next_step: fields.next_step.trim(),
      parent: parent ? parent.id : null, venture: parent ? (parent.venture || parent.id) : id, owner: '', sensitivity: 'normal',
      depends_on: [], body: '', version: 1, created_at: now, updated_at: now, updated_by: 'canvas' };
    if (fields.type === 'task') { record.due_at = fields.due_at || null; record.blocker_reason = fields.status === 'blocked' ? fields.blocker_reason.trim() : null; }
    await dbRef.current.doc(`records/${id}`).set(record);
    setCreating(null); showNotice(`Added "${record.title}".`);
    if (fields.type === 'venture') { if (ventureId) location.hash = '#/'; }
    else if (ventureId && record.venture !== ventureId) location.hash = `#/v/${record.venture}`;
    else if (!ventureId) {
      // stay on the overview and open the branches down to the new card
      const chain = [parent.id, ...ancestors(parent.id)];
      setExpanded(current => { const next = new Set([...current, ...chain]); saveOpen(next); return next; });
    }
    setFocusId(id);
  }
  function toggleTree(id) {
    setExpanded(current => { const next = new Set(current); if (next.has(id)) next.delete(id); else next.add(id); saveOpen(next); return next; });
  }
  function cardFor(id) {
    const rich = store.rich[id];
    return rich ? cardFrom(rich, rich.type) : null;
  }
  function childrenOf(record) {
    const rich = record && store.rich[record.id];
    if (!rich) return null;
    const tasksIn = node => node.children.flatMap(c => c.type === 'task' ? [c, ...tasksIn(c)] : tasksIn(c));
    const row = item => {
      const all = tasksIn(item);
      return { id: item.id, title: item.title || '', status: item.status || 'planned', type: item.type,
        color: /^#[0-9a-f]{6}$/i.test(item.color || '') ? item.color : '',
        done: all.filter(t => t.status === 'done').length, total: all.length, children: item.children.map(row) };
    };
    return rich.children.map(row);
  }
  function descendants(id) {
    const out = [], queue = [id];
    while (queue.length) {
      const at = queue.shift();
      for (const doc of docsRef.current) if (doc.parent === at && doc.id !== id && !out.includes(doc.id)) { out.push(doc.id); queue.push(doc.id); }
    }
    return out;
  }
  async function deleteCard(record) {
    if (!canEdit || !dbRef.current) throw new Error('Editing is paused until the store reconnects.');
    const ids = [...descendants(record.id).reverse(), record.id];
    for (const id of ids) await dbRef.current.doc(`records/${id}`).delete();
    for (const comment of comments.filter(c => ids.includes(c.card_id))) await dbRef.current.doc(`comments/${comment.id}`).delete();
    for (const item of items.filter(i => ids.includes(i.scope) || (i.kind === 'link' && (ids.includes(i.source) || ids.includes(i.target)))))
      await dbRef.current.doc(`board_items/${item.id}`).delete();
    setUndo(stack => stack.filter(entry => !ids.includes(entry.id)));
    setEditor(null); setFieldMessage(''); setConflict(null); setHover(null);
    showNotice(`Deleted "${record.title}"${ids.length > 1 ? ` and ${ids.length - 1} ${ids.length === 2 ? 'card' : 'cards'} under it` : ''}.`);
    if (ventureId && ids.includes(ventureId)) location.hash = '#/';
  }
  function editorContext(record) {
    const rich = store.rich[record.id];
    const below = descendants(record.id).map(id => docsRef.current.find(doc => doc.id === id)).filter(Boolean);
    return { options: createOptions(), excluded: [record.id, ...below.map(doc => doc.id)], onDelete: deleteCard,
      belowCount: { projects: below.filter(doc => doc.type === 'initiative').length, tasks: below.filter(doc => doc.type === 'task').length },
      childTypes: [...new Set((rich?.children || []).map(c => c.type))] };
  }
  function ancestors(id) {
    const out = [];
    let at = docsRef.current.find(doc => doc.id === id);
    while (at && at.parent && !out.includes(at.parent)) { out.push(at.parent); at = docsRef.current.find(doc => doc.id === at.parent); }
    return out;
  }
  function openAddUnder(record) {
    if (!canEdit) return;
    const lock = { id: record.id, title: record.title, kind: record.kind };
    const defaults = record.kind === 'venture' ? { type: 'initiative', parent: record.id, lock, kinds: ['initiative'] }
      : record.kind === 'task' ? { type: 'task', parent: record.id, lock, kinds: ['task'] }
      : { type: 'task', parent: record.id, lock, kinds: ['task', 'initiative'] };
    setEditor(null); setCreating({ options: createOptions(), defaults });
  }
  function pickMe(id) { setMe(id); saveMe(id); }
  function requireStore() { if (!canEdit || !dbRef.current) throw new Error('Editing is paused until the store reconnects.'); }
  async function addUser(fields) {
    requireStore();
    const taken = new Set(users.map(u => u.id));
    let id = `user-${slug(fields.name)}`;
    while (taken.has(id)) id = newId('user');
    const now = new Date().toISOString();
    await dbRef.current.doc(`users/${id}`).set({ id, name: fields.name, email: fields.email || null, role: fields.role || 'Member',
      version: 1, created_at: now, updated_at: now });
    if (!users.length && !me) pickMe(id);
  }
  async function updateUser(user, fields) {
    requireStore();
    await dbRef.current.doc(`users/${user.id}`).update({ name: fields.name, email: fields.email || null, role: fields.role || 'Member',
      version: (user.version || 0) + 1, updated_at: new Date().toISOString() });
  }
  async function removeUser(user) {
    requireStore();
    await dbRef.current.doc(`users/${user.id}`).delete();
    if (me === user.id) pickMe('');
  }
  async function postComment(cardId, fields) {
    requireStore();
    const id = newId('comment');
    const now = new Date().toISOString();
    await dbRef.current.doc(`comments/${id}`).set({ id, card_id: cardId, author: fields.author, text: fields.text,
      mentions: fields.mentions, version: 1, created_at: now, updated_at: now });
  }
  // Sticky notes, free arrows and connectors (board_items), each kept with the view it was drawn in.
  async function addItem(fields) {
    try {
      requireStore();
      const id = newId(fields.kind), now = new Date().toISOString();
      await dbRef.current.doc(`board_items/${id}`).set({ ...fields, id, scope: ventureId && detail ? ventureId : 'board', version: 1, created_at: now, updated_at: now });
    } catch (failure) { showNotice(failure?.message || 'That was not saved. Try again.'); }
  }
  async function updateItem(item, changes) {
    try {
      requireStore();
      await dbRef.current.doc(`board_items/${item.id}`).update({ ...changes, version: (item.version || 0) + 1, updated_at: new Date().toISOString() });
    } catch (failure) { showNotice(failure?.message || 'That change was not saved. Try again.'); }
  }
  async function removeItem(item) {
    try {
      requireStore();
      await dbRef.current.doc(`board_items/${item.id}`).delete();
      // a note's connectors go with it
      if (item.kind === 'note') for (const link of items.filter(i => i.kind === 'link' && (i.source === `note:${item.id}` || i.target === `note:${item.id}`)))
        await dbRef.current.doc(`board_items/${link.id}`).delete();
    } catch (failure) { showNotice(failure?.message || 'That was not deleted. Try again.'); }
  }
  async function deleteComment(comment) {
    requireStore();
    await dbRef.current.doc(`comments/${comment.id}`).delete();
  }
  function commentsFor(record) {
    const list = comments.filter(c => c.card_id === record.id).sort((a, b) => String(a.created_at || '').localeCompare(String(b.created_at || '')));
    return <Comments key={record.id} comments={list} users={users} me={me} canEdit={canEdit} onPickMe={pickMe}
      onPost={fields => postComment(record.id, fields)} onDelete={deleteComment} onOpenPeople={() => setPeopleOpen(true)} />;
  }
  function closeEditor() {
    const id = editor?.id;
    setEditor(null); setFieldMessage(''); setConflict(null);
    if (id) setFocusId(id);
  }
  function openEdit(record) {
    if (!canEdit) return;
    const source = docsRef.current.find(doc => doc.id === record.id) || record;
    setFieldMessage(''); setFocusId(null); setConflict(null);
    setEditor({ ...record, title: source.title || '', status: source.status || 'planned', next_step: source.next_step || '',
      blocker_reason: source.blocker_reason || '', due_at: source.due_at || '', version: source.version || 0,
      parent: source.parent || '', notes: source.notes || '', color: source.color || '' });
  }
  function useLatest() {
    const latest = conflict?.latest;
    if (!latest) { closeEditor(); return; }
    setEditor(current => current && { ...current, title: latest.title || '', status: latest.status || '', next_step: latest.next_step || '',
      blocker_reason: latest.blocker_reason || '', due_at: latest.due_at || '', version: latest.version });
    setConflict(null); setGeneration(value => value + 1);
  }
  async function save(fields) {
    if (!canEdit) return;
    const editing = editor;
    const kind = fields.type || editing.kind;
    const kindChanged = kind !== editing.kind;
    let newVenture = null;
    if (kindChanged) {
      if (kind === 'venture') newVenture = editing.id;
      else {
        const parent = docsRef.current.find(doc => doc.id === fields.parent);
        if (!parent) { setFieldMessage(`Pick where this ${kind === 'task' ? 'task' : 'project'} goes.`); return; }
        newVenture = parent.type === 'venture' ? parent.id : (parent.venture || parent.id);
      }
    }
    if (kind === 'task' && fields.status === 'blocked' && !fields.blocker_reason.trim()) {
      setFieldMessage('Add a blocker reason when a task is blocked.'); return;
    }
    if (kind === 'task' && fields.due_at && !/^\d{4}-\d{2}-\d{2}$/.test(fields.due_at)) {
      setFieldMessage('Write the due date as YYYY-MM-DD.'); return;
    }
    const changes = editChanges(kind, editing, fields);
    if (kindChanged) {
      Object.assign(changes, { type: kind, parent: kind === 'venture' ? null : fields.parent, venture: newVenture });
      if (kind !== 'initiative') changes.color = null;
    }
    if (!Object.keys(changes).length) { closeEditor(); return; }
    setPending({ id: editing.id, changes });
    try {
      const saved = await writeRecord(editing.id, changes, editing.version);
      if (kindChanged) {
        // keep every card below pointing at the venture it now lives in
        for (const id of descendants(editing.id)) {
          const doc = docsRef.current.find(item => item.id === id);
          if (doc && doc.venture !== newVenture) await writeRecord(id, { venture: newVenture });
        }
        if (ventureId && newVenture !== ventureId && !(kind === 'venture' && editing.id === ventureId)) location.hash = `#/v/${newVenture}`;
      } else setUndo(stack => [...stack, { id: editing.id, changes: priorValues(changes, editing), version: saved.version }].slice(-10));
      showNotice(''); setEditor(null); setFieldMessage(''); setFocusId(editing.id); setConflict(null);
    } catch (failure) {
      if (failure.code === 'conflict') {
        const latest = failure.latest;
        const rows = ['title', 'status', 'next_step', 'notes', 'blocker_reason', 'due_at']
          .filter(key => String(fields[key] ?? '') !== String(latest[key] ?? ''))
          .map(key => ({ key, yours: String(fields[key] ?? ''), latest: String(latest[key] ?? '') }));
        setEditor(current => current && { ...current, version: latest.version });
        setConflict({ latest, rows });
      } else setFieldMessage(failure.message || 'The save did not land. Try again.');
    } finally { setPending(null); }
  }
  async function undoLast() {
    if (!canEdit) return;
    const entry = undo.at(-1);
    if (!entry) return;
    try {
      const saved = await writeRecord(entry.id, entry.changes, entry.version);
      setUndo(stack => nextUndoStack(stack, entry.id, saved.version)); showNotice('');
    } catch (failure) {
      setUndo(stack => stack.slice(0, -1));
      showNotice(failure.code === 'conflict' ? 'Nothing to undo. That card changed since.' : failure.message);
    }
  }
  function search(event) {
    event.preventDefault();
    const found = store.search(query);
    setHits(found);
    if (!found.length) showNotice(query.trim() ? `No cards match "${query.trim()}".` : '');
    else showNotice('');
  }
  const source = useMemo(() => {
    if (!docs) return null;
    if (!ventureId) return { view: 'overview', nodes: applyPending(overviewNodes(store.ventures), pending), edges: [], tree: { ventures: store.ventures, expanded } };
    if (!detail) return null;
    const graph = ventureModel(detail);
    return { view: ventureId, title: detail.venture.title, nodes: applyPending(graph.nodes, pending), edges: graph.edges };
  }, [docs, store, detail, ventureId, pending, expanded]);
  const hiddenIds = layout.hidden || [];
  const hiddenHere = (source?.nodes || []).filter(node => hiddenIds.includes(node.id));
  const model = useMemo(() => {
    if (!source) return null;
    const visible = presentGraph(source.nodes, source.edges, hiddenIds);
    return { ...source, ...visible, ...applyCommandView(visible.nodes, visible.edges, viewMode) };
  }, [source, hiddenIds, viewMode]);
  function runIntent(intent) {
    if (intent.command === 'fit') setFitSignal(value => value + 1);
    if (intent.command === 'back') location.hash = '#/';
    if (intent.command === 'zoom') location.hash = `#/v/${intent.id}`;
    if (['show-all', 'only-blocked', 'only-active'].includes(intent.command)) { setViewMode(intent.command); setFitSignal(value => value + 1); }
  }
  async function linkCards(connection) {
    if (!canEdit) return;
    const nodes = source?.nodes || [];
    const proposal = linkChange(nodes.find(node => node.id === connection.source)?.data,
      nodes.find(node => node.id === connection.target)?.data, nodes.map(node => node.id));
    if (!proposal.ok) { showNotice(proposal.message); return; }
    try {
      const target = nodes.find(node => node.id === proposal.id);
      const saved = await writeRecord(proposal.id, proposal.changes, proposal.version);
      setUndo(stack => [...stack, { id: proposal.id, changes: { depends_on: [...(target?.data.depends_on || [])] }, version: saved.version }].slice(-10));
      showNotice('');
    } catch (failure) { showNotice(failure.message); }
  }
  function showHidden() {
    const back = new Set(hiddenHere.map(node => node.id));
    const hidden = (layoutRef.current.hidden || []).filter(id => !back.has(id));
    persistLayout({ ...layoutRef.current, hidden }, { hidden });
  }
  useEffect(() => {
    if (editor || !focusId) return undefined;
    let handle = 0, tries = 0;
    const attempt = () => {
      const card = document.querySelector(`[data-record-id="${CSS.escape(focusId)}"]`);
      if (card) card.focus();
      if (document.activeElement?.getAttribute?.('data-record-id') === focusId || tries > 10) return;
      tries += 1; handle = window.setTimeout(attempt, 40);
    };
    handle = window.setTimeout(attempt, 0);
    return () => clearTimeout(handle);
  }, [editor, focusId, docs]);

  const linkText = { connecting: 'Connecting', slow: 'Still connecting', live: 'Live store', offline: 'Offline', none: 'No store here' }[link];
  const linkClass = link === 'live' ? 'live' : link === 'offline' || link === 'none' ? 'offline' : 'reconnecting';
  const ventureMissing = ventureId && docs && !detail;
  return <><header className="top"><a className="brand" href="#/"><span className="brand-mark">✦</span>
    <span><b>CHASSIS</b><small className="mono">Chief of staff console</small></span></a>
    <span className={`live mono link-${linkClass}`} role="status" aria-live="polite"><i className="dot" aria-hidden="true"/>{linkText}</span>
    <button className="theme-btn" onClick={toggle} aria-label={`Theme: ${theme}. Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`}>{theme === 'dark' ? '☾' : '☀'} {theme}</button></header>
    <main id="canvas" tabIndex={-1}><div className="intro"><div><p className="mono">Command canvas</p>
      <h1>Every venture. One clear view.</h1><p className="lede">Open a venture to see the work, the links, and what needs you next.</p></div>
      <span className="intro-actions">{writes && docs && link !== 'none' ? <button className="btn" type="button" onClick={openCreate}
          aria-disabled={!canEdit || undefined} disabled={!canEdit}>+ Add card</button> : null}{docs && link !== 'none' ? <button className="btn ghost" type="button"
          onClick={() => setPeopleOpen(true)}>People</button> : null}{writes ? <button className="btn ghost" type="button" onClick={undoLast}
          disabled={!undo.length} aria-disabled={!canEdit || undefined}>Undo</button> : null}
        {docs && <span className="mode mono">{!writes ? 'Read only' : canEdit ? 'Editing on' : 'Editing paused'}</span>}</span></div>
      {ventureId && <p className="crumbs"><button type="button" className="back" onClick={() => { location.hash = '#/'; }}>Back to all</button>
        <span className="mono">{detail?.venture.title || ventureId}</span></p>}
      <form className="search" role="search" onSubmit={search}>
        <label className="sr" htmlFor="record-search">Search records</label>
        <input id="record-search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Search cards" />
        <button className="btn" type="submit">Search</button>
      </form>
      <HoverCard record={hover && store.byId[hover.id] ? hover : null} />
      <div className="canvas-stack">
      <div className="canvas-overlays">
      {notice ? <p className="attn" role="status">{notice}</p> : null}
      {hits.length ? <button type="button" className="btn hits-close" onClick={() => setHits([])}>Close hits</button> : null}
      {hits.length ? <ul className="hits" onWheel={event => { event.stopPropagation(); event.currentTarget.scrollTop += event.deltaY; }}>{hits.map(hit => <li key={hit.id}>{hit.type === 'venture'
        ? <button type="button" onClick={() => { location.hash = `#/v/${hit.id}`; }}>{hit.title}</button>
        : <span className="hit-note">{hit.title}</span>}</li>)}</ul> : null}
      {hiddenHere.length ? <button type="button" className="btn ghost show-hidden" onClick={showHidden}>Show hidden ({hiddenHere.length})</button> : null}
      </div>
      {link === 'none' ? <section className="panel empty" role="alert"><h2>The card store isn't available here</h2><p>Open this page signed in to Claude to see your ventures.</p></section>
        : !docs ? <section className="panel empty" role="status">{link === 'slow' ? 'The card store has not answered yet. Your cards will appear as soon as it does.' : 'Loading your canvas…'}</section>
        : ventureMissing ? <section className="panel empty"><h2>That venture isn't here</h2><p>It may have been renamed or removed.</p><button className="btn" onClick={() => { location.hash = '#/'; }}>Back to all</button></section>
        : !store.ventures.length ? <section className="panel empty"><h2>No ventures yet</h2><p>Add your first venture with the Add card button, or ask Claude in chat to add one.</p>{canEdit ? <button className="btn" type="button" onClick={openCreate}>+ Add card</button> : null}</section>
        : model ? <Canvas onPausedMove={() => showNotice('Moving cards is paused until the store reconnects.')}
            model={model} layout={layout} writes={writes} canEdit={canEdit} fitSignal={fitSignal} onLayout={onLayout} onOpen={id => { location.hash = `#/v/${id}`; }} onEdit={openEdit} onHover={setHover} onClear={() => setHover(null)} onHide={hideCard} onLink={linkCards} onToggle={toggleTree} onAdd={openAddUnder}
            items={items} scope={ventureId && detail ? ventureId : 'board'} onItemAdd={addItem} onItemUpdate={updateItem} onItemRemove={removeItem} /> : null}
      </div>
    </main>
    {editor ? <Editor key={`${generation}-${editor.id}`} record={editor} comments={commentsFor(editor)} outline={childrenOf(editor)} {...editorContext(editor)}
      onOpenChild={id => { const card = cardFor(id); if (card) openEdit(card); }} message={fieldMessage} canEdit={canEdit} conflict={conflict} bindClose={fn => { closeRef.current = fn; }} onClose={closeEditor} onUseLatest={useLatest} onSave={save} /> : null}
    {peopleOpen ? <PeopleDrawer users={users} me={me} canEdit={canEdit} onClose={() => setPeopleOpen(false)} onAdd={addUser}
      onUpdate={updateUser} onRemove={removeUser} onPickMe={pickMe} /> : null}
    {creating ? <CreateDrawer options={creating.options} defaults={creating.defaults} onClose={() => setCreating(null)} onCreate={createCard} /> : null}
    {docs && link !== 'none' ? <Homer db={link === 'live' ? dbRef.current : null} store={store} scope={ventureId && detail ? ventureId : 'board'}
      ventureTitle={detail?.venture.title} comments={comments} users={users} me={me} canEdit={canEdit} /> : null}
    <CommandBar open={commandOpen} ventures={store.ventures} onClose={() => setCommandOpen(false)} onRun={runIntent} /></>;
}
createRoot(document.getElementById('root')).render(<App/>);
