# Status: milestone 1A

Built by Claude (Fable) on December 30, 2026, on branch `fable-1a`. Storage is option B:
one database with history, undo, overwrite protection and a plain-file export.

This page keeps three things apart: what was proven by a test that ran, what was written
but never run, and what was not built. Nothing here has run on a real server or over the
internet. The Claude canvas stays the live board until the server version passes every
1A check on the server.

## Test results (run on the build machine, December 30, 2026)

| Check | Result |
|---|---|
| Automated tests, `python -m pytest` | 44 passed, 0 failed |
| Browser check, two people signed in, real Chrome | passed |
| Release drill: change, promote, refuse a broken change, back | passed |
| Agent connector check | passed |
| Import of the live canvas data | 41 cards, 8 board items, 1 layout. Counts match. No card with a missing parent. |
| Backup, wipe, restore on that same data | counts match before and after |
| Plain-file export | 41 files written |

The automated tests use made-up data. The import, restore and browser check were also
run against a copy of the live canvas data on the build machine. That data is not in
this repository.

## The 1A checks

| Check | Proven here? | How |
|---|---|---|
| (a) Cards and comments moved over, counts match | Yes, on the build machine | Imported the live data: 41 cards, 8 board items, 1 layout. The live canvas had no comments to move. |
| (b) Hanna logs in as herself, comments, cannot see the builder | Yes, with a test account | A second browser signed in as an editor posted a comment through the canvas. History names her. Admin features answered "forbidden". There is no builder yet. |
| (c) A change is made in dev, promoted, then undone with the back button, and prod never breaks | Yes, with one caveat | The drill promoted a change, went back, and prod kept its cards. Prod was unreachable for about 0.5 seconds at each restart. A broken change was refused with no restart at all. |
| (d) Dev is wiped and restored from a backup | Yes | The store file was deleted and restored. Counts matched. |
| (e) Hermes adds a note and history shows it under Hermes's name | Partly | Proven with a standard agent client using the connector. Not tried with Hermes itself. |

All five still have to be repeated on the server.

## Built and proven by a test

- **Flexible cards.** A card needs a kind and a title. Owner, next step, status, tags,
  custom fields and custom kinds are optional. A task can sit under a task.
- **History.** Every change is recorded with who made it, when, and the content before
  and after.
- **Undo.** Any change can be put back if nothing newer has changed that item. Undoing a
  delete brings the card back.
- **Overwrite protection.** A save that started from an old version is refused.
- **Many writers at once.** Eight writers at the same time lost nothing.
- **Archive.** Hides a card and everything under it. Unarchive brings the same set back.
- **Delete.** Removes a card from the board. Its content stays in the history.
- **Logins.** One account per person, admin and editor roles, passwords and keys stored
  only as hashes, lockout after 8 wrong tries, sign out, admin password reset, switching
  an account off.
- **Agent access.** A key per agent. An agent can read cards and add notes. Every other
  request is refused.
- **The canvas, unchanged, on the new server.** Cards, sticky notes and the saved layout
  draw. One person's change shows on the other's screen within about two seconds.
- **Import, backup, restore, plain-file export.**
- **Dev and prod, promote, back.** Promote refuses a version that fails its checks.
- **Security headers.** Scripts run only from the Chassis server itself. No library is
  loaded from another site.

## Written, never run

- `deploy/Dockerfile`. The build machine had no Docker service.
- `deploy/chassis@.service`, the backup timer and `deploy/Caddyfile`.
- HTTPS and the secure cookie over the internet.
- Homer chat against the real Claude API. It was tested against a stand-in. No key was
  available. Answers arrive all at once, not word by word. A monthly call limit is built.
- The connector with Hermes itself.
- Phone browsers.

## Not built

- **Two-step login.**
- **An archive button in the canvas.** Archive works through the server only. The canvas's
  Delete button works.
- **An admin screen for accounts.** Accounts are managed from the command line or the API.
- **Changing your own password.** An admin resets it.
- **The canvas Undo button wired to server undo.** The button still uses the canvas's own
  undo (the last edits in one visit). Server undo is there, with no button yet.
- **Permanent erase from the history.**
- **Limits on who sees which venture.** Everyone signed in sees everything, as decided
  for version one.
- **Request rate limits**, beyond the login lockout.
- **Everything in 1B:** prompting changes from inside Chassis, lanes and routing rules.
- **The work order flow** and email intake.

## Known limits

- The database is one SQLite file. That suits a handful of people. A larger team would
  move the same tables to a database server.
- Promote and back restart prod, which takes about half a second.
- Any editor can edit the People list, including someone else's display name.
- Every layout save is kept in the history, so the history grows with use. It needs a
  trim rule at some point.
- This code has had no independent review. Have a developer read `chassis_app/auth.py`
  and `chassis_app/api.py` before real people log in.
- The repository root AGENTS.md still carries Joe's Increment 0 rules. `app/AGENTS.md`
  says which rules apply to this folder.

## Next

1. A developer reviews this branch.
2. Deploy to a server following docs/DEPLOY.md and repeat the five 1A checks there.
3. Try the connector with Hermes.
4. Decide which "not built" items are needed before the team moves in. Two-step login
   and the archive button are the likeliest.
