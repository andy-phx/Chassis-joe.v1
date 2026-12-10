# Chassis canvas (Claude-hosted)

This folder is a port of Joe's React Flow canvas (`frontend/src` on `handoff/andy-transition-2026-11-18`, commit a8dd564) to a private Claude Artifact page, plus everything Andy asked for since. The live page is https://claude.ai/artifact/SEP5j1xLqZpuRm6tmqQe9Y (private to Andy). Nothing outside this folder was changed.

`chassis-canvas.html` is the built page, byte-for-byte the live version `1796915095-e75c` (Dec 10, 2026), apart from the small wrapper the artifact host adds.

## What changed from Joe's build

Hosting
- The Python portal/API, MCP connector, git commit per write, Render config and intro audio are not used here. The page reads and writes a Claude Artifact data store (`db`) instead of the HTTP portal, and updates made from chat show on an open page within seconds.
- Health rules (green / yellow / red) were ported from `portal/health.py` into `src/data.js`. Restricted records stay hidden, as in Joe's portal.

Features added (Dec 2 to Dec 10, 2026)
- **Add card:** "+ Add card" button (kind, parent, title, status, next step, blocker, due date).
- **Mind-map overview:** each venture card folds open to its projects, each project to its tasks. Single click opens the edit panel; double-click opens the venture's own canvas. The venture edit panel lists projects, each foldable to tasks (Asana style).
- **Plus on every card:** adds the next card down. Venture → project; project → sub-project or task ("a project can live under another project"); task → sub-task. Counts include everything nested.
- **Editable kind** in the edit panel.
- **Notes** field on every card.
- **Color picker** on project cards (custom color wins over the default).
- **Default light-mode colors:** ventures silver, projects light navy (#4A6FA5), tasks red (#BB2532). Dark mode unchanged.
- **Delete card** with a confirm that names the card and counts what's under it. Deletes its children and their comments.
- **People:** a People list (name, email, role), with "This is me" per browser.
- **Comments:** per-card comments under Notes, with an @ picker of Chassis people. Mentions are stored as user ids. No notifications yet.

Known gaps
- Undo doesn't cover kind changes or deletes.
- The hover strip still says "INITIATIVE" for projects (cosmetic).
- Who is commenting is a per-browser pick (localStorage key `chassis-me`), not a login. On a real server, swap it for the signed-in user.

## Data shape (Artifact data store)

- `records` collection, doc id = record id. Fields: `id`, `type` (venture | initiative | task; "project" in the UI = initiative), `title`, `status` (planned | in_progress | blocked | done), `parent`, `venture`, `next_step`, `owner`, `due_at` (YYYY-MM-DD), `blocker_reason`, `depends_on` [task ids], `sensitivity` (restricted = hidden), `body`, `notes`, `color` (projects), `version`, `updated_at`, `updated_by`.
  - Nesting rule (`fitsUnder` in `src/data.js`): project under venture or project; task under project or task.
  - When editing from outside the page, bump the record's `version` and set `updated_at`, so an open edit panel notices the change.
- `users` collection: `id`, `name`, `email`, `role`, `version`, `created_at`, `updated_at`.
- `comments` collection: `id`, `card_id`, `author` (user id), `text`, `mentions` [user ids], `version`, `created_at`, `updated_at`.
- `layout/main` doc: card positions, hidden cards and viewport, written by the page. Branch positions in the mind-map are computed (`src/tree.js`) and never saved; which trees are open is kept per browser in localStorage.

## Files

- `src/`: Joe's `canvas.jsx`, `nodes.jsx`, `editor.jsx`, `command-bar.jsx`, `commands.js`, `records.js`, `place.js` (imports pointed at `src/shim/`), plus new `main.jsx` (data store wiring), `data.js` (model + health rules), `tree.js` (mind-map), `create.jsx` (add card), `people.jsx`, `comments.jsx`.
- `src/shim/`: maps `react`, `react-dom`, `@xyflow/react` and `@dagrejs/dagre` imports to the UMD globals.
- `assemble.py`: inlines Joe's CSS + React Flow CSS + the built JS into one HTML page.
- `seed.py`: turns Joe's `records/*.md` sample files into data-store writes.
- `chassis-canvas.html`: the built page.

## How to build

1. Libraries load as UMD from cdn.jsdelivr.net: react 18.3.1, react-dom 18.3.1, @xyflow/react 12.12.1, @dagrejs/dagre 3.1.3.
2. Bundle:
   ```
   bun build src/main.jsx --format=iife --minify --jsx-runtime=classic --jsx-factory=React.createElement --jsx-fragment=React.Fragment --outfile build/app.js
   ```
3. Assemble: `python3 assemble.py <scratch-dir>`. It expects a scratch folder holding Joe's repo as `joe/` (for `frontend/src/*.css`), the @xyflow/react package unpacked under `dl/x/package/`, and the bundle in `build/`. Read the top of `assemble.py` for exact paths.
4. The Dec 10 color change was made directly in `chassis-canvas.html` and mirrored in `assemble.py`; for CSS-only changes you can edit the HTML directly.
