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
| Automated tests, `python -m pytest` | 159 passed, 0 failed |
| Canvas in a real browser, two people signed in | passed |
| Manage page and canvas additions in a real browser | passed |
| Builder chat in a real browser, with a stand-in coding agent | passed |
| Release drill: change, promote, refuse a broken change, back | passed |
| Agent connector check | passed |
| Three server users kept apart (`tests/e2e/users_check.py`, run as root with real users) | passed, 31 of 31, including a link to prod's data, a nested repository, a leftover process and a locked folder, all planted by the agent user |
| Import of the live canvas data, with the first admin created before the import | 41 cards, 8 board items, 1 layout. Counts match. No card with a missing parent. |
| Backup, wipe, restore on that same data | counts match before and after |
| Restore from a file name that does not exist, on that same data | refused, nothing changed |
| Plain-file export | 41 files written |

The automated tests and the Manage and builder checks use made-up data. The import,
restore and canvas check were also run against a copy of the live canvas data on the build
machine. That data is not in this repository.

## The 1A checks

| Check | Proven here? | How |
|---|---|---|
| (a) Cards and comments moved over, counts match | Yes, on the build machine | Imported the live data: 41 cards, 8 board items, 1 layout. The live canvas had no comments to move. |
| (b) Hanna logs in as herself, comments, cannot see the builder | Yes, with a test account | An editor posted a comment through the canvas. History names her. Admin features and the builder answered "forbidden". |
| (c) A change is made in dev, promoted, then undone with the back button, and prod never breaks | Yes, with one caveat | Promote and back both worked and prod kept its cards. Prod was unreachable for about 0.5 seconds at each restart (8 of 24 health calls failed across three restarts). `deploy/Caddyfile` now tells the web server to hold and retry during that gap; that setting has not been run. A broken change was refused with no restart at all. |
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
- The builder keeps its own byte-for-byte record of dev outside the folder the agent writes to,
  and runs no program on that folder. Review, Keep and Promote all use that record.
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
  backup timer, `deploy/Caddyfile`, `deploy/sudoers-chassis`, `deploy/run-agent` and
  `deploy/rebuild-page`. (`deploy/setup-users.sh` did run, in the three-user check.)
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
  its risk. The set-up now runs the agent as its own user, and a test with real users
  proved that user cannot open prod's data, dev's data or the builder's files. Still not
  done: limiting the agent's network access, and trying the `sudo` rules and service
  files on a server.
- A card marked `sensitivity: restricted` is shown to admins only, together with its
  comments, its step runs and its whole history. This is a simple switch, not per-venture
  permissions. An editor who could see a card before it was restricted may still have it
  on an open screen until the next sync, and may remember it.
- A card save from outside the canvas (a script, a future tool) must name the version it
  started from. The canvas does this by itself.
- Turning on two-step login signs that person out everywhere, including the page they
  did it on.
- Password checking is now deliberately slow (about 0.2 seconds on the build machine)
  and uses about 64 MB for that moment. Fine for a handful of people.
- The repository root AGENTS.md still carries Joe's Increment 0 rules. `app/AGENTS.md`
  says which rules apply to this folder.

## Review so far

Two AI read-throughs, two reviews by people, and two reviews by Claude Code that ran the code, all on December 30, 2026.
Every round so far has found real problems, most of them in the builder. Read the last section of this part before trusting it.

- **Grok.** Its points on the builder (two-step required, review before saving, audit log,
  no shell), the People list and rate limits were fixed.
- **ChatGPT.** It found that the agent could plant Git hooks that the builder would later
  run, that sign-in had no throttle, that sign-in tickets outlived a password reset and
  could be used twice, and that two-step set-up did not ask for the password. All fixed,
  each with a test. It also asked for a clean environment for the agent and for stopping
  the whole process tree on a timeout. Both done.

- **Mohammad** (ran the tests on an earlier commit) and **Sherry** (ran all the tests and
  checks on the previous commit, and proved four of her findings by trying them). Both
  found real problems the AI read-throughs missed. What they found and what was done:

| Finding | Who | Done | Proof |
|---|---|---|---|
| Any editor could read the builder chat through sync, the document list and history | both | The chat moved out of prod's store into the builder's own file. The main app refuses that collection. | test |
| Undo had no permission check, so an editor could reverse an admin's settings | both | Undo follows the same rules as any other change | test |
| Editors could edit or delete anyone's comment, including Hermes's | Sherry | Author or admin only | test |
| The builder checked two-step per account, not per session; a password-only session gained admin powers when two-step was switched on later | both | Sessions record whether they passed a code. Switching two-step on ends every session. The builder needs a session that passed a code within 8 hours. | test |
| A lane could name any server setting as its key and send it to any address | Mohammad | Keys must be listed on the server with the one host each may go to; https only | test |
| A save with no version skipped overwrite protection | Mohammad | Card edits and deletes must name a version; the canvas sends the one it last saw | test, browser check |
| The canvas could miss someone else's change made just before its own save | Mohammad | The reply to your own save no longer moves your place in the feed | browser check |
| Restore from a missing backup left an empty database | Mohammad | Checked before anything is touched; the old store is kept beside the new one | test, and on the real data |
| Import failed if an admin had been created first | Mohammad | Existing People entries no longer count as "not empty" | test, and on the real data |
| The builder ran the agent-editable page build script as itself, before review | Sherry | It never runs it. A separate command may, as the agent's user. | test |
| Review showed only file names and line counts | Sherry | The full change is shown before Keep | test, browser check |
| The agent ran as the same user as prod; dev ran unreviewed code and could read prod's data | both | Three users: `chassis`, `chassis-dev`, `chassis-agent`, set by `deploy/setup-users.sh`. Dev's copy of the data carries no logins. | run as root with real users |
| An editor could set an email on their own People entry and a new account would link to it | Sherry | Only an admin changes an email; a new account never takes an entry that already has an owner | test |
| "Restricted" cards were visible to everyone, including Hermes | Sherry | Admins only; hidden from sync, search, history and the agent | test |
| Parallel wrong passwords could slip past the lockout count | Sherry | Counted in one step | test |
| Recovery codes were short | Sherry | 80 random bits each | test |
| Password hashing was light | Sherry | Work factor raised four times; old passwords still work | test |
| The public health check showed the card count | Sherry | It shows only that the app is up and which version | test |
| Sign-out had no forgery check | Sherry | It has one | test |
| `sudo` must allow only the restart commands | Sherry | `deploy/sudoers-chassis` lists four fixed commands; it parses, it has not been used | not run |
| 8 of 25 health requests failed during promote and back | Mohammad | Not fixed in the app. The web server is told to hold and retry. | not run |
| Dev's copy of prod's data held logins | both | Accounts, sessions and People history are stripped | test |

Still open:
- Limit the agent user's network access (firewall rule by user; not written).
- The `sudo` rules, the service files, the Caddy settings and the address limit on the builder have never run.
- The half-second restart gap itself. Removing it needs a second copy of prod to switch to.
- Recovery codes are stored hashed without a per-code salt. With 80 random bits each this is not a practical weakness.
- Uptime monitoring and a check that the nightly backup really ran.
- Claude Code re-checked these fixes (below). No person has re-reviewed them yet.

### Claude Code review (ran the code; 18 findings, all proven by running)

It confirmed most of the earlier fixes, found that the "restricted cards" fix did not hold, and
found four critical ways the coding agent could get changes past the builder's review. The
builder's review step was redesigned in response; the rest were fixed one by one.

**The builder redesign.** The builder no longer uses Git on the dev folder. It copies the dev
folder's bytes into its own store without following links (`chassis_app/snapshots.py`), draws
the review from those bytes, and promotes the kept version out of that store. It runs no
program on the dev folder and reads no settings from it. Keep reads dev again and refuses if
anything changed after the review was shown.

| # | Finding | Severity | Done | Proof |
|---|---|---|---|---|
| 1 | Review was blind to the built page folder (`web/dist`); changes there survived Discard and reached prod | critical | The folder is recorded and shown like any other. Folders that are never recorded (node_modules, caches) never reach prod. | test |
| 2 | A link in a served folder exposed prod's database to a signed-out visitor | critical | Links are never followed, are named "not allowed", and block Keep and Promote. The command-line promote refuses them too. | test, and with real users |
| 3 | A nested Git repository hid code from review and broke Discard | critical | Its contents are shown, the repository is "not allowed", Keep is blocked, Discard removes it | test, and with real users |
| 4 | A Git filter ran code as the builder while the review was drawn | critical | No Git, and no other program, runs on the dev folder | test |
| 5 | A process the agent left behind could edit files after the review | high | Keep compares dev with what was reviewed and refuses on any difference. Promote uses the kept copy, not dev. `deploy/run-agent` stops leftover processes (not run). | test |
| 6 | An attributes file blanked out the review | high | The comparison is done by Chassis; nothing in dev can switch it off. A file that cannot be shown line by line is named, never skipped. | test |
| 7 | Any editor could break sync for everyone with one bad value | high | Values that cannot be sent back to a browser are refused on save | test |
| 8 | Restricted cards leaked four ways (archiving a parent, step runs, comments, history from before the restriction) | high | One rule now covers the card, its comments, its runs and all of its history. Archiving refuses to reach a card the person may not see. | test |
| 9 | Any editor could read a restricted card's prompt and post a forged result | high | The handoff endpoint follows the same rule | test |
| 10 | Back could land on a version already backed away from | medium | Back follows the path prod actually took | test |
| 11 | Archiving your own People entry let the next account share your identity | medium | Every id ever used counts; only an admin archives a People entry | test |
| 12 | An editor could bring back someone else's deleted comment | medium | The author is taken from the change being undone | test |
| 13 | A mistyped store path made a valid, empty backup | medium | Only `chassisctl init` creates a store. An empty backup never replaces a store with cards unless `--allow-empty`. | test |
| 14 | A bad row left half an import behind and blocked a retry | medium | The import is all or nothing | test |
| 15 | Dev's copy of the data held restricted content and step runs | medium | Restricted cards are blanked (they keep their place), their comments and history removed, runs removed | test |
| 16 | Odd sign-in input crashed, and differently for known and unknown emails | low | An ordinary refusal in every case | test |
| 17 | "Restricted" with a capital letter was not restricted | low | Case and spaces are ignored | test |
| 18 | A bad port in a lane address crashed | low | A plain refusal | test |

It also noted that two admins could overwrite each other's lane settings. Lane saves now need a
version, like cards.

Nineteen of the new tests were checked for teeth: the code each covers was broken on purpose and
the test failed.

### Claude Code re-check (ran the code; 23 findings)

Its verdict on the round above: of the 18 fixes, 6 held, 8 partly held and 4 did not. The
builder's central promise did not hold: a second change to the same file showed the first
review, and pressing Keep twice kept lines nobody was shown. Restricted cards still leaked.
All 23 findings were proven by running, except W.

| # | Finding | Severity | Done | Proof |
|---|---|---|---|---|
| A | The page showed an old review for a new change | critical | Every review has an id made from its exact content. The page clears and reloads whenever the id changes. | test, browser check |
| B | Keep did not say which review the person saw; a second press kept unseen lines | critical | Keep sends the id on screen. The server keeps that review or nothing. | test, browser check |
| C | A leftover process survived both agent scripts | critical with B | `stop-agent` ends everything the agent user runs, before every read of dev. It does not depend on the launcher. | run with real users |
| D | Reviews over 400,000 characters were cut and Keep still worked | high | Nothing is cut. A change too large to show in full blocks Keep. | test |
| E | Any source file could be made unreadable to the reviewer | high | Unreadable source blocks Keep. Only built page files and images may be opaque, and each must be ticked by name. | test, browser check |
| F | A removed restricted card could be reopened by reusing its id | high | Only an admin can bring that id back. Sync no longer hands out the ids of things a person never saw. | test |
| G | Search gave away restricted text through the result count | high | The limit is applied after hidden cards are removed, for people and for the agent | test |
| H | Homer chats, summaries and sticky notes on a restricted venture were readable | high | Everything linked to a hidden card is hidden | test |
| I | Deeply nested data broke sync for everyone | high | More than 32 levels is refused | test |
| J | Refreshing dev exposed prod's password hashes for a moment | high | The copy is made and cleaned in a private folder; only the cleaned file is moved | test; watched by the dev user over 25 refreshes |
| K | Keep could report failure but save anyway | high | File names that cannot be shown block Keep. Long file lists are shortened. The log line is written first. | test |
| L | The agent could make Discard fail for good | medium | `unlock-dev` puts permissions back before Discard. Very deep folders are removed without recursion. | run with real users; test |
| M | A broken byte in the agent's output skipped review and clean-up | medium | Odd bytes are shown as marks. Dev is read whatever happens. | test |
| N | Compiled Python files were never shown and survived Discard | medium | They are deleted from dev before every read | test |
| O | The agent could fill the disk or memory | medium | Only the end of the agent's output is held. A read of dev stops at 300 MB. Discard frees its space. | test |
| P | Sign-in still showed which emails exist | medium | Odd input is refused before any account is looked up | test |
| Q | The first Promote shipped dev with no review | medium | The builder's first record starts from what prod runs | test |
| R | Command-line promote could follow a link swapped in after its check | medium | It reads dev through folder handles and never follows a link. It still does not go through review: that is the operator's command. | test (the swap itself was not re-run) |
| S | Back moved prod even when the restart failed | medium | The link and the path are put back, and the failure is logged | test |
| T | Cards under a restricted card stayed visible | medium | A card under a restricted card, or in a restricted venture, is restricted too | test |
| U | Invisible, direction-changing characters were not flagged | low | Drawn as `<U+....>` and ticked by name | test |
| V | The builder could write into a folder the agent had just moved out of dev | low | Not fixed. Only kept content, only where the agent can already write. | |
| W | Dev runs unreviewed code on a public address | medium | `deploy/Caddyfile` limits dev to the addresses you list, like the builder | not run |

Also fixed from its notes: the builder no longer creates a store at a wrong path; a zero-byte
file is not a store; an empty backup cannot replace a store that holds anything at all; an
import with a missing parent keeps nothing; an export that names an item twice is refused;
"Restricted." with a full stop is restricted; lane settings of any wrong shape are a plain refusal.

Twenty of the new tests were broken on purpose and each failed. The browser check was run with
the page broken on purpose and failed.

### Where this leaves the builder

Six review rounds in one day each found serious problems, and the builder took the worst of them in
every round. The fixes above answer what was found. They do not show that nothing else is there.
Treat the builder as unproven until a re-check comes back clean, and do not put it on a public
address before then. The rest of the app (cards, logins, Manage, lanes, import, backup, promote
and back from the command line) can be reviewed and deployed without the builder switched on.

Still open after this round:
- **The reviewer has to actually read the review.** Everything above makes sure the review is
  complete and is the thing that gets kept. It cannot make a person notice a bad line.
- **Built page files.** A large change to `web/dist` is ticked by name, not read. The stronger
  design is to rebuild the page from reviewed source at promote time, where the agent cannot
  write. Not built.
- **Finding V** (low): not fixed.
- **An editor can tell that an id is taken** by a card they cannot see (a refusal instead of a
  save). They learn nothing else about it.
- When a card becomes restricted, the cards under it leave other people's open screens at their
  next reload, not at once.
- A layout entry may still carry a restricted card's id (not its content).
- Comments, sticky notes and People entries have no overwrite protection. Cards and lane settings do.
- Wrong two-step codes are throttled by address but do not lock the account.
- `node_modules` in dev is never recorded or shown. It cannot reach prod through the builder, but
  the page rebuild (run as the agent user) uses it.
- The server scripts ran with real users on the build machine, but never through `sudo`, never
  under the service files, and never with the real coding agent.
- No one has re-checked this round yet.

## Open decisions (parked December 30, 2026)

Two items are deliberately not fixed yet. Andy has not chosen a path for either. Both must
be settled before real people log in. Neither blocks a re-review of the code.

### 1. The restart gap on promote and back

- **Today:** prod is stopped, then started. It is unreachable for about half a second.
  In the release drill, about a third of the health calls made during three restarts failed
  (8 of 24 here; a reviewer measured 9 of 27, with gaps of 0.4 to 0.8 seconds).
- **In place, never run:** `deploy/Caddyfile` tells the web server to hold a request and
  retry during the gap. This hides the gap; it does not remove it.
- **Option A, keep the retry.** Nothing more to build. Needs one try on the server to
  confirm it works. Good enough for three people if it does.
- **Option B, no-gap switch.** Start the new version beside the old one, check it is
  healthy, then switch and stop the old one. More to build. It can be built and proven on
  a build machine with the release drill.
- **To decide:** A or B.

### 2. Limiting what the coding agent can reach on the network

- **Today:** the agent runs as its own user (`chassis-agent`) and cannot open prod's data,
  dev's data or the builder's files directly (proven). A reviewer showed it could still reach
  prod through the builder's review and promote path; those ways are now closed (see the Claude
  Code review above). Nothing limits where it can connect. The network limit is needed as well
  as those fixes, not instead of them.
- **Why it matters:** an agent that can reach any address could send dev's code, or
  anything else it can read, somewhere it should not.
- **Option A, firewall rule by address.** Simple. Breaks without warning when the AI
  service changes its addresses.
- **Option B, allow-list proxy.** The agent may only connect through a small proxy that
  permits named services. Sturdier. More to set up.
- **Either way:** this is server set-up, so it can only be proven on the real server.
- **To decide:** A or B, and who sets it up (the developer, once chosen).

## Next

1. Mohammad or Sherry re-checks this round of fixes.
2. Deploy to a server following docs/DEPLOY.md and repeat the seven checks there.
3. Set up the real coding agent in the builder and try one small change end to end.
4. Try the connector with Hermes, and one lane with a real AI service.
