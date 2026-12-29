# Chassis canvas (Claude page)

Live page: https://claude.ai/artifact/SEP5j1xLqZpuRm6tmqQe9Y (private, owner only)
Live version: 1798136794-9780 (Dec 24, 2026). `chassis-canvas.html` in this folder is that page, byte for byte
(the Claude host adds its own `<html><head>` shell around it when serving).

Joe's React Flow canvas (handoff branch a8dd564, frontend/src) ported to a Claude Artifact page. The page keeps its data
in the artifact's own database and asks Claude through the page's `sample` capability.
Declared capabilities: `{db:{}, user:{}, sample:{}}`, runtime contract 0.2.100.

- src/: Joe's canvas.jsx, nodes.jsx, editor.jsx, command-bar.jsx, commands.js, records.js, place.js (imports pointed at
  shims/, then extended); main.jsx (db store instead of Joe's HTTP portal); data.js (health rules ported from
  portal/health.py); create.jsx, tree.js, people.jsx, comments.jsx, homer.js, homer.jsx, items.jsx (new).

## Added since the Dec 10 push (commit 5bf3a8c)
- Floating Homer chat (src/homer.js, src/homer.jsx): one chat box on every view, aware of the open venture. Inside a
  venture it reads that venture's cards in full (notes, last 5 comments per card); on the main board it reads every
  venture as an outline. Chat is saved per venture; at 20 unsummarized messages the older ones are condensed into a
  running summary (decisions, open questions). Read only: it never writes cards.
- Venture card layout: full-width title band on top (centered, 27px), counts and progress in the middle, Edit, plus
  and expand at the bottom. Light mode: ventures silver, project cards solid dark navy with light text, tasks red.
  A color picked on a card still wins. Dark mode keeps the earlier look.
- Group select: left-drag on empty space draws a selection box (partial overlap), Shift/Cmd-click toggles a card,
  dragging a selected card moves the group. Pan with the middle mouse button, Ctrl + drag, Space + drag or two-finger
  scroll. Modifier clicks don't open the edit panel. Tree cards follow their venture and can't be selected alone.
- Sticky notes, free arrows and card-to-card connectors (src/items.jsx), per board or venture. Buttons stacked on the
  left above the zoom buttons. Notes: double-click to write, drag corners to resize, text auto-fits the note, five
  colors. Arrows: drag either end. Connectors: drag from the dots on a card's sides. Delete/Backspace removes the
  selected notes, arrows and connectors only (never cards). Deleting a card removes its connectors.
- Layout saving fix: card moves are saved as changes on top of the latest saved layout, one save at a time, with a
  `saved_at` stamp so an older copy can't move cards back. Panning and zooming are no longer saved.

## Data collections (artifact db)
- `records/<id>`: id, type (venture | initiative | task; initiative shows as "Project"), title, status
  (planned | in_progress | blocked | done), parent, venture, next_step, owner, due_at (YYYY-MM-DD), blocker_reason,
  depends_on [task ids], sensitivity (restricted = hidden), body, notes, color, version, created_at, updated_at,
  updated_by. A project sits under a venture or project; a task under a project or task. When editing from chat, bump
  `version` and set `updated_at` so an open editor sees the change.
- `layout/main`: positions {id: {x, y}}, hidden [ids], collapsed [], saved_at; `viewport` is a leftover, no longer written.
- `users/<id>`: id, name, email, role, version, created_at, updated_at.
- `comments/<id>`: id, card_id, author (user id), text, mentions [user ids], version, created_at, updated_at.
- `homer_messages/<id>`: id, scope (venture id or "board"), role (user | homer), text, author, version, created_at, updated_at.
- `homer_summaries/<scope>`: id, scope, text, through (created_at of the last condensed message), version, created_at, updated_at.
- `board_items/<id>`: id, kind (note | arrow | link), scope (venture id or "board"), version, created_at, updated_at, plus
  note: x, y, w, h, text, color; arrow: x1, y1, x2, y2; link: source, target, sourceHandle, targetHandle (node ids;
  a note's node id is `note:<id>`).

## Build
1. Lay out a scratch folder `<S>` with:
   - `<S>/joe/frontend/src/` from Joe's handoff branch (a8dd564): `git archive origin/handoff/andy-transition-2026-11-18 frontend/src | tar -x -C <S>/joe`
   - `<S>/dl/x/package/dist/style.css` from `@xyflow/react@12.12.1` (`node_modules/@xyflow/react/dist/style.css`)
2. Bundle the source (bun 1.x), from this folder:
   `bun build src/main.jsx --format=iife --minify --jsx-runtime=classic --jsx-factory=React.createElement --jsx-fragment=React.Fragment --outfile <S>/build/out/app.js`
3. `python3 assemble.py <S>` writes `<S>/build/chassis-canvas.html` (inlines Joe's CSS, React Flow CSS, the page CSS in
   assemble.py and app.js). Libraries load at runtime from cdn.jsdelivr.net: react 18.3.1, react-dom 18.3.1,
   @xyflow/react 12.12.1, @dagrejs/dagre 3.1.3.

Checked Dec 29, 2026: this procedure reproduces the live page byte for byte.

`seed.py` turns Joe's markdown records into db write ops (used once, Dec 2).

## Known gaps
- Homer is read only and has no daily debrief yet.
- Who is commenting is a per-browser pick (localStorage `chassis-me`), not a sign-in. No notifications for @ tags.
- Undo doesn't cover kind changes, deletes, notes, arrows or connectors.
- An opened venture doesn't show the venture itself as a parent card at the top.
- Group select, notes, arrows, connectors and the layout fix were tested in a headless copy, not a real browser.
- The hover strip can keep a deleted card's details until another card is hovered.
