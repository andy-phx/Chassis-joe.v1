# Status: milestones 1A and 1B

Built by Claude (Fable) on December 30, 2026, on branch `fable-1a`. Storage is option B:
one database with history, undo, overwrite protection and a plain-file export.

This page keeps three things apart: what was proven by a test that ran, what was written
but never run, and what was not built. Nothing here has run on a real server or over the
internet. The Claude canvas stays the live board until the server version passes every
check on the server.

## Test results (run on the build machine, December 30, 2026)

| Check | Result |
|---|---|
| Automated tests, `python -m pytest` | 92 passed, 0 failed |
| Canvas in a real browser, two people signed in | passed |
| Manage page and canvas additions in a real browser | passed |
| Builder chat in a real browser, with a stand-in coding agent | passed |
| Release drill: change, promote, refuse a broken change, back | passed |
| Agent connector check | passed |
| Import of the live canvas data | 41 cards, 8 board items, 1 layout. Counts match. No card with a missing parent. |
| Backup, wipe, restore on that same data | counts match before and after |
| Plain-file export | 41 files written |

The automated tests and the Manage and builder checks use made-up data. The import,
restore and canvas check were also run against a copy of the live canvas data on the build
machine. That data is not in this repository.

## The 1A checks

| Check | Proven here? | How |
|---|---|---|
| (a) Cards and comments moved over, counts match | Yes, on the build machine | Imported the live data: 41 cards, 8 board items, 1 layout. The live canvas had no comments to move. |
| (b) Hanna logs in as herself, comments, cannot see the builder | Yes, with a test account | An editor posted a comment through the canvas. History names her. Admin features and the builder answered "forbidden". |
| (c) A change is made in dev, promoted, then undone with the back button, and prod never breaks | Yes, with one caveat | Promote and back both worked and prod kept its cards. Prod was unreachable for about 0.5 seconds at each restart. A broken change was refused with no restart at all. |
| (d) Dev is wiped and restored from a backup | Yes | The store file was deleted and restored. Counts matched. |
| (e) Hermes adds a note and history shows it under Hermes's name | Partly | Proven with a standard agent client using the connector. Not tried with Hermes itself. |

## The 1B checks

| Check | Proven here? | How |
|---|---|---|
| (f) A change is made by prompting inside Chassis and shows in dev | Partly | The builder chat ran a stand-in agent that edited a file. The change was saved as a version, promoted to a running prod from the Promote button, and taken back with Back. The real coding agent was never run. |
| (g) A rule sends a test step to a different lane and the card shows which lane ran | Yes, with stand-in engines | With the short-input rule on, "Summarize a card's notes" went to the cheaper lane over a real network call to a stand-in service, and the card got a comment naming that lane. No real AI service was called. |

All seven still have to be repeated on the server.

## Built and proven by a test

**Cards and data**
- Flexible cards: only a kind and a title are required. Tags, custom fields and custom
  kinds are kept. A task can sit under a task.
- History of every change with who, when, before and after.
- Undo of any change that nothing newer has touched, including a delete.
- Overwrite protection, and eight writers at once losing nothing.
- Archive and restore of a card with everything under it. Delete from the board.
- Import, backup, restore, plain-file export.

**Logins**
- One account per person, admin and editor roles, hashed passwords and keys, lockout
  after 8 wrong tries, sign out.
- Two-step login with any authenticator app, 8 one-time recovery codes, and a setting
  that requires it for everyone.
- Changing your own password, which signs you out everywhere. Admin reset of a password
  or of two-step.
- Setting up two-step needs your password, not just an open session.
- A sign-in code and a sign-in ticket each work once. A half-finished sign-in dies when
  the password is reset or two-step is switched off.
- Sign-in attempts are throttled per account and per address, and failures are logged.
- A comment is always signed by the signed-in person, whatever the canvas's
  "commenting as" picker says.

**Screens**
- The canvas, unchanged, on the new server, with live updates between people.
- An Archive button in the canvas's edit panel.
- Manage page: Security, Archive, History with undo, Lanes, and People for admins
  (add a person, add an agent, roles, switch off, resets).
- Security headers: scripts run only from the Chassis server.

**Agents**
- A key per agent. An agent reads cards and adds notes. Everything else is refused.

**Lanes and routing (1B)**
- Lanes of three kinds: Claude API, another model API, and manual handoff.
- A default lane per step, and three rules: short input to a cheaper lane, a failed or
  unsure answer up to a stronger lane, downshift past a share of the monthly cap.
- A manual handoff waits for a person, sends an alert to an address such as an n8n
  webhook, and lands on the card when the result is pasted back.
- Use is counted per lane per month. Keys are never stored in settings.
- Only an admin changes lanes, and every change is in the history.

**Builder chat (1B)**
- A separate server that edits the dev copy and keeps working when dev is broken.
- Only admins with two-step login can use it. A password alone is refused.
- A change waits for review. Keep saves it as a version; Discard puts dev back. Nothing
  else can run, and nothing can be promoted, while a change waits.
- A crashed agent leaves dev as it was. Take back the last kept change in dev.
- Promote, which refuses a version that fails its checks. Back.
- An append-only log of every prompt, the exact command that ran, and every Keep,
  Discard, Promote and Back, with who did it.
- Restart commands run as fixed programs. No shell reads them.
- The version history lives outside the folder the agent writes to, and Git runs with
  hooks and repository-supplied programs switched off. A test plants hooks and a
  program-running setting, and nothing it planted runs.
- A file the agent hides with an ignore rule still shows up for review.
- The agent sees only a short, clean set of environment variables. Prod's settings and
  the lane keys are not passed to it.
- An agent that runs too long is stopped along with everything it started.

**Limits on use**
- Per person: 20 AI or lane calls a minute, 6 builder prompts a minute, 600 saves a
  minute. Per agent: 60 notes a minute.
- An editor can change only their own entry in the People list. An admin changes the others.

**Dev and prod**
- Promote and back, with a data backup before every promote.

## Written, never run

- The real coding agent in the builder. The example command in `deploy/env.example` is a
  guess to be checked against the agent's documentation.
- Lanes against real AI services. The Claude-format call was tested with an in-process
  stand-in; the other-model format with a stand-in service over the network.
- The handoff alert against a real n8n.
- Two-step login with a real phone app. The codes match the published standard's test values.
- `deploy/Dockerfile` (the build machine had no Docker service), the service files, the
  backup timer and `deploy/Caddyfile`.
- HTTPS and the secure cookie over the internet.
- Homer chat against the real Claude API.
- The connector with Hermes itself.
- Phone browsers.

## Not built

- **The canvas's own Undo button wired to server undo.** The button still undoes the last
  edits in one visit. Server undo is in Manage, History, one click from the canvas.
- **Permanent erase from the history.**
- **Limits on who sees which venture.**
- **Limits on reading.** Saves, AI calls and builder prompts are limited. Plain reads are not.
- **A screen to add a new step.** Steps can be edited in Manage, Lanes. A new step is
  added through the settings API or by the builder.
- **The work order flow** and email intake.
- **Word-by-word answers** from Homer and from lanes. Answers arrive whole.

## Known limits

- The Archive button finds the open card by its title. If two cards share a title it
  sends you to Manage, Archive.
- The database is one SQLite file. That suits a handful of people.
- Promote and back restart prod, which takes about half a second.
- The canvas's People panel still offers "add" and "edit" to editors. The server refuses
  those for anyone but an admin, and the canvas shows the refusal.
- The limits on use are counted in the server's memory, so they reset when it restarts.
- Eight wrong passwords still lock an account for 15 minutes, so someone who knows an
  email address can lock that person out for a while. The throttles make that slower, not
  impossible.
- Every layout save is kept in the history, so the history grows with use.
- The builder lets an admin run a coding agent on the server. That is its purpose and
  its risk. The agent still runs as whatever user the builder service runs as. Running it
  as a separate low-privilege user, with no network beyond what it needs, is server set-up
  described in docs/DEPLOY.md and not yet done or tested.
- This code has had no independent review. Have a developer read `chassis_app/auth.py`,
  `chassis_app/api.py` and `chassis_app/builder.py` before real people log in.
- The repository root AGENTS.md still carries Joe's Increment 0 rules. `app/AGENTS.md`
  says which rules apply to this folder.

## Review so far

Two AI read-throughs on December 30, 2026. Neither ran the code. No person has reviewed it yet.

- **Grok.** Its points on the builder (two-step required, review before saving, audit log,
  no shell), the People list and rate limits were fixed.
- **ChatGPT.** It found that the agent could plant Git hooks that the builder would later
  run, that sign-in had no throttle, that sign-in tickets outlived a password reset and
  could be used twice, and that two-step set-up did not ask for the password. All fixed,
  each with a test. It also asked for a clean environment for the agent and for stopping
  the whole process tree on a timeout. Both done.

Still open from both reviews, because they are server set-up and not code:
- Run the agent as a separate low-privilege user with limited network access.
- CPU and memory limits on the agent (settings are in `deploy/chassis-builder.service`, untested).
- Limit the builder's address to known networks.
- Uptime monitoring and a check that the nightly backup really ran.

## Next

1. A developer reviews this branch.
2. Deploy to a server following docs/DEPLOY.md and repeat the seven checks there.
3. Set up the real coding agent in the builder and try one small change end to end.
4. Try the connector with Hermes, and one lane with a real AI service.
