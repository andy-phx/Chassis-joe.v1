// Homer: the floating chat on the canvas. These helpers are plain functions (no React, no store) so they can be
// tested and reused on Render. Chat lives in two collections:
//   homer_messages/<id>   {id, scope, role: 'user'|'homer', text, author (user id or ''), version, created_at, updated_at}
//   homer_summaries/<scope> {id: scope, scope, text, through (created_at of the last condensed message), version, updated_at}
// scope is a venture id when a venture is open, or 'board' on the main view.

export const BOARD = 'board';
export const RECENT = 12;          // messages sent to Claude with each question
export const CONDENSE_AT = 20;     // unsummarized messages before older ones are condensed
export const KEEP_AFTER = 8;       // messages left out of the summary when condensing

const LABEL = { venture: 'Venture', initiative: 'Project', task: 'Task' };
const clip = (value, max) => { const s = String(value || '').replace(/\s+/g, ' ').trim(); return s.length > max ? `${s.slice(0, max - 1)}…` : s; };

function cardLine(record, depth, extras) {
  const bits = [`${'  '.repeat(depth)}- ${LABEL[record.type] || record.type}: ${clip(record.title, 120)} (${String(record.status || 'planned').replace('_', ' ')})`];
  if (record.owner) bits.push(`owner ${clip(record.owner, 40)}`);
  if (record.due_at) bits.push(`due ${record.due_at}`);
  if (record.next_step) bits.push(`next step: ${clip(record.next_step, 200)}`);
  if (record.status === 'blocked' && record.blocker_reason) bits.push(`blocked because: ${clip(record.blocker_reason, 200)}`);
  let line = bits.join('; ');
  if (extras) {
    const pad = '  '.repeat(depth + 1);
    if (record.body) line += `\n${pad}notes: ${clip(record.body, 700)}`;
    for (const c of extras(record)) line += `\n${pad}comment by ${c}`;
  }
  return line;
}

function walk(node, depth, extras, out) {
  for (const child of node.children || []) { out.push(cardLine(child, depth, extras)); walk(child, depth + 1, extras, out); }
}

// Comment lines for a card: "Name (date): text", newest five.
export function commentReader(comments, users) {
  const names = Object.fromEntries((users || []).map(u => [u.id, u.name]));
  const byCard = {};
  for (const c of comments || []) (byCard[c.card_id] ||= []).push(c);
  return record => (byCard[record.id] || []).sort((a, b) => String(a.created_at || '').localeCompare(String(b.created_at || '')))
    .slice(-5).map(c => `${names[c.author] || 'someone'} (${String(c.created_at || '').slice(0, 10)}): ${clip(c.text, 300)}`);
}

// What Homer sees: one venture in full (notes and comments included), or every venture as an outline.
export function boardContext(store, scope, comments, users, limit = 40000) {
  if (scope !== BOARD) {
    const venture = store.ventures.find(v => v.id === scope);
    if (!venture) return 'This venture is not on the board any more.';
    const extras = commentReader(comments, users);
    const out = [cardLine(venture, 0, extras)];
    walk(venture, 1, extras, out);
    return clip2(out.join('\n'), limit);
  }
  if (!store.ventures.length) return 'The board has no ventures yet.';
  const full = [], brief = [];
  for (const v of store.ventures) {
    const c = v.counts || {};
    const head = `${cardLine(v, 0)}; ${c.initiatives || 0} projects, ${c.tasks || 0} tasks (${c.done || 0} done, ${c.blocked || 0} blocked)`;
    full.push(head); walk(v, 1, null, full);
    brief.push(head); for (const p of v.children || []) if (p.type === 'initiative') brief.push(cardLine(p, 1));
  }
  const text = full.join('\n');
  return clip2(text.length <= limit ? text : brief.join('\n'), limit);
}
function clip2(text, limit) { return text.length > limit ? `${text.slice(0, limit)}\n(The rest of the board was cut for length.)` : text; }

export function scopeMessages(messages, scope) {
  return (messages || []).filter(m => m.scope === scope).sort((a, b) => String(a.created_at || '').localeCompare(String(b.created_at || '')));
}

// Messages not yet folded into the summary.
export function unsummarized(list, summary) {
  const through = summary?.through || '';
  return through ? list.filter(m => String(m.created_at || '') > through) : list;
}

const speaker = (m, names) => m.role === 'homer' ? 'Homer' : (names[m.author] || 'User');

export function buildPrompt({ scope, ventureTitle, context, summary, history, question, names = {}, askerName, today }) {
  const where = scope === BOARD ? 'the main board, which shows every venture' : `the venture "${ventureTitle}"`;
  const past = history.map(m => `${speaker(m, names)}: ${m.text}`).join('\n\n');
  return [
    `You are Homer, the chief of staff inside the Chassis canvas, a board of ventures, their projects and their tasks. ${askerName || 'The user'} is looking at ${where}. Today is ${today}.`,
    'Answer only from the board below, the chat summary and the recent chat. If the answer is not there, say so plainly and say what card or note would hold it. You cannot change cards yet: if asked to, say what you would change and that they can do it from the card\'s edit panel.',
    'Write like a sharp colleague texting back: lead with the answer, short, plain sentences, no headings. Use a short list with "- " only for several items. Name cards by their titles. Plain text only, no markdown bold or tables.',
    '<board>', context, '</board>',
    summary?.text ? `<chat_summary>\n${summary.text}\n</chat_summary>` : '',
    past ? `<recent_chat>\n${past}\n</recent_chat>` : '',
    `<question>\n${question}\n</question>`,
  ].filter(Boolean).join('\n\n');
}

export function summaryPrompt({ scope, ventureTitle, previous, messages }) {
  const where = scope === BOARD ? 'the main board (all ventures)' : `the venture "${ventureTitle}"`;
  const chat = messages.map(m => `${m.role === 'homer' ? 'Homer' : 'User'}: ${m.text}`).join('\n\n');
  return [
    `Condense this chat about ${where} into a running summary that a chief of staff would keep. Merge it with the previous summary, drop anything settled or superseded, and keep it under 150 words.`,
    'Use two short sections, each line starting with "- ": "Decisions:" and "Open questions:". Write "- none" under a section with nothing in it. Plain text only.',
    previous ? `<previous_summary>\n${previous}\n</previous_summary>` : '',
    `<chat>\n${chat}\n</chat>`,
    'Reply with JSON only: {"summary": "<the summary text>"}',
  ].filter(Boolean).join('\n\n');
}

// Which messages to fold in now: all unsummarized ones but the newest KEEP_AFTER, once there are CONDENSE_AT or more.
export function toCondense(list, summary) {
  const open = unsummarized(list, summary);
  return open.length >= CONDENSE_AT ? open.slice(0, open.length - KEEP_AFTER) : [];
}
