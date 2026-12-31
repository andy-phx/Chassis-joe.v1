# Putting Chassis on a server

For the developer. None of this has been run on a real server yet. The app itself, the
import, backup, restore, promote and back were all run and tested on a build machine.
Treat the unit files, the Caddyfile and the Dockerfile as a starting point to check.
One part of the set-up did run: `deploy/setup-users.sh` and the permissions it sets, in
`tests/e2e/users_check.py`, with real users on the build machine.

## Go-live safety checklist

Agreed with Andy on December 30, 2026. Andy is the user, with two teammates. He has chosen to
ship now and work through kinks, with these protections in place. Tick every line before the
Claude canvas stops being the live board.

**Before anyone signs in**

- [ ] HTTPS on a real name. The session cookie is only sent over HTTPS.
- [ ] Only ports 22, 80 and 443 open. SSH by key only. Automatic security updates on.
- [ ] The three server users are set up with `deploy/setup-users.sh`, and
      `sudo python tests/e2e/users_check.py` passes on the server. Run it before go-live:
      it ends any process the agent user has running.
- [ ] Two-step login is on for every person (`CHASSIS_REQUIRE_TWO_STEP=1` once each has an
      authenticator app).
- [ ] **The builder and the dev copy are reachable only from Andy's own internet address.**
      Both names in `deploy/Caddyfile` carry this limit; put his real address in. Everyone else
      gets "not found" before a sign-in page. His home address can change, and he will want
      the builder from his laptop and phone away from home, so a small private network (a VPN
      such as Tailscale or WireGuard) with the limit set to that network is the better option.
      The main app stays open to the internet behind sign-in.
- [ ] The nightly backup timer is on, **a copy leaves the server every night**, and one restore
      has been tried on the server (back up, restore into dev, compare counts).
- [ ] Every AI key has a spending cap set at the provider. The coding agent has its own key in
      `/etc/chassis/agent.env`, with its own cap.
- [ ] An uptime check on `/healthz` from outside, and an alert if the newest backup is more than
      a day old.
- [ ] No resident names, addresses, phone numbers or job prices are imported or sent to an AI
      service. Andy's rule.

**The builder**

- [ ] Only Andy has an admin login for now.
- [ ] `CHASSIS_BUILDER_STOP` and `CHASSIS_BUILDER_UNLOCK` are set (see `deploy/env.example`),
      and the four scripts in `/srv/chassis/bin` are owned by root.
- [ ] One small change has gone end to end with the real coding agent: prompt, review, Keep,
      Promote, Back.
- [ ] The builder service is stopped when Andy is not using it
      (`systemctl stop chassis-builder`). It only needs to run while he is building.

**Cutover**

- [ ] The seven checks in docs/STATUS.md (a to g) have been repeated on the server.
- [ ] A fresh export from the Claude canvas is imported, and the counts match.
- [ ] Only then does the team switch. Keep the Claude canvas untouched for a week as a fallback.

**After go-live (not blocking)**

- Limit where the coding agent can connect (parked decision in docs/STATUS.md).
- Decide on the half-second restart gap (parked decision in docs/STATUS.md).
- Two checks Andy and Claude agreed are worth adding, not built yet: a second model that reads
  every change before Keep and says in plain words what it does, and the full test suite run
  on Promote.
- Connectors (for example Quo) as the first project made with the builder.

## Layout on the server

    /srv/chassis/venv/                 one Python environment for both copies
    /srv/chassis/dev/code/             the dev copy's code (a plain copy of this repo's app/ folder, with no .git folder in it)
    /srv/chassis/dev/current -> code   so the same service unit works for dev
    /srv/chassis/dev/data/chassis.db   dev's own data
    /srv/chassis/prod/releases/<id>/   every version prod has run
    /srv/chassis/prod/current -> releases/<id>
    /srv/chassis/prod/data/chassis.db  prod's data
    /srv/chassis/prod/backups/         a backup before every promote, plus nightly backups
    /srv/chassis/builder/              the builder's own files: chat, audit log, version history of dev
    /srv/chassis/bin/                  run-agent and rebuild-page, owned by root
    /etc/chassis/prod.env, dev.env, builder.env, agent.env   settings and secrets, one per role

## Three users

    chassis        runs prod and the builder. Owns /srv/chassis/prod and /srv/chassis/builder (mode 700).
    chassis-dev    runs the dev copy, which runs code nobody has reviewed yet. Cannot open prod's
                   data, the backups or the builder's files. Reads dev's code, cannot change it.
    chassis-agent  the coding agent. Can write /srv/chassis/dev/code and nothing else of Chassis.

`sh deploy/setup-users.sh /srv/chassis` creates them and sets the folder permissions. Run it
again after copying code into `dev/code`. `sudo python tests/e2e/users_check.py` proves the
separation on a test machine (31 checks: what each user can and cannot open, Keep and Discard
across users, a link and a nested repository planted by the agent user, a leftover agent process,
a folder the agent locked, and the dev data copy watched by the dev user while it is made).

## Steps

1. A small Ubuntu LTS server. Open only ports 22, 80 and 443. Create the users with
   `deploy/setup-users.sh` (after step 4).
   Turn on unattended security updates. SSH by key only.
2. Point two names at the server: one for prod, one for dev.
3. Install Python 3.11 or newer, Node 18 or newer, Git and Caddy.
4. Check out this repo. Copy `app/` to `/srv/chassis/dev/code`, and link
   `/srv/chassis/dev/current` to it.
5. `python -m venv /srv/chassis/venv && /srv/chassis/venv/bin/pip install /srv/chassis/dev/code[agent]`
6. Build the page: `cd /srv/chassis/dev/code/web && npm ci && python build.py`.
   build.py reads `../../chassis-canvas/chassis-canvas.html`, so keep that file beside `app/`
   or pass its path.
7. Write `/etc/chassis/prod.env` and `dev.env` from `deploy/env.example`. Dev uses port 8801
   and its own CHASSIS_DB and CHASSIS_WEB_DIR. `prod.env` and `builder.env`: owner root,
   mode 600. `dev.env`: readable by chassis-dev only, and no real keys in it.
8. Install `deploy/chassis@.service`, `chassis-dev.service`, `chassis-backup.service`,
   `chassis-backup.timer` and `deploy/sudoers-chassis` (as `/etc/sudoers.d/chassis`, mode 440).
9. First release, as the chassis user:
   `chassisctl promote --root /srv/chassis --restart "sudo -n systemctl restart chassis@prod"`.
10. Create the store and the first admin, with prod's settings loaded. Only `chassisctl init`
    creates a store; every other command, and the server itself, stops with an error if
    CHASSIS_DB points at nothing:
    `chassisctl init`, then `chassisctl add-person --name ... --email ... --role admin`.
11. Import the cards: `chassisctl import chassis-export.json`, then `chassisctl counts`
    and compare with the counts from the Claude canvas. The import works after the first
    admin exists. It refuses to run on top of an existing board.
12. Put `deploy/Caddyfile` in place with the two real names and start Caddy.
13. Start `chassis@prod`, `chassis-dev`, the backup timer and, when the agent is set up, `chassis-builder`.
    Give dev its cards with `chassisctl refresh-dev` (as the chassis user). The copy carries no
    logins, so create dev's own with `chassisctl add-person` under dev's settings.
14. Run the 1A checks in docs/STATUS.md on the server. Keep the Claude canvas as the live
    board until every one passes.

## Day to day

    chassisctl status  --root /srv/chassis
    chassisctl promote --root /srv/chassis --restart "systemctl restart chassis@prod"
    chassisctl back    --root /srv/chassis --restart "systemctl restart chassis@prod"
    chassisctl refresh-dev --root /srv/chassis        # copy prod's data into dev (stop dev first)
    chassisctl backup /srv/chassis/prod/backups/manual
    chassisctl restore <backup file>                  # stop the copy first
    chassisctl add-agent --name Hermes                # prints the agent key once

Promote copies dev's code into a new release, starts it against a copy of prod's data,
checks that the app answers, the cards load and a login works, backs up prod's data, and
only then switches prod over. A change that fails those checks is refused and prod is not
restarted. Back switches prod to the release before. Neither touches prod's data.

Measured on the build machine: prod was unreachable for about half a second during a
restart. The canvas reconnects by itself.

## Hermes

Run Hermes on this server. Give it the connector as a local program:

    command: /srv/chassis/venv/bin/python -m chassis_app.mcp_server
    working directory: /srv/chassis/prod/current
    environment: CHASSIS_URL=http://127.0.0.1:8800  CHASSIS_AGENT_KEY=<the key from add-agent>

It gets four tools: list_cards, read_card, search_cards and add_note. The connector was
proven with a standard MCP client. It has not been tried with Hermes itself.

## Two-step login

Each person turns it on under Manage, Security, with any authenticator app. Set
`CHASSIS_REQUIRE_TWO_STEP=1` in prod.env once everyone has an app: after that, nothing
opens for a person until they have set it up. An admin can reset a person's two-step under
Manage, People.

## Lanes and routing

Manage, Lanes holds the lanes, each step's default lane, the three rules, the monthly cap
and the alert address for manual handoffs. Only an admin can save. A lane never holds a
key. It names the setting in prod.env that does, for example `XAI_API_KEY`.

A lane can only use a key the server has listed, and each key goes to one host only:

    CHASSIS_LANE_KEYS=XAI_API_KEY=api.x.ai,OPENAI_API_KEY=api.openai.com

`ANTHROPIC_API_KEY` is always allowed, to api.anthropic.com. Anything else is refused
when the lanes are saved and again at the moment a key would be sent. Keys go over https only.

## The builder chat (1B)

A third service, `deploy/chassis-builder.service`, on its own name and port. It runs from
`/srv/chassis/prod/current` and edits `/srv/chassis/dev/code`, so a change that breaks dev
cannot break the builder. Only admins can sign in to it.

- It needs `/etc/chassis/builder.env` (see `deploy/env.example`).
- It runs as the chassis user, from prod's reviewed code. It never runs anything from the
  dev folder itself.
- The coding agent and the page rebuild are started as `chassis-agent`, through
  `/srv/chassis/bin/run-agent` and `/srv/chassis/bin/rebuild-page` (copies of the files in
  `deploy/`, owned by root). `run-agent`'s agent line is an example that has not been run.
  Check the real agent's flags. The agent's key lives in `/etc/chassis/agent.env`, which
  only chassis-agent can read. The builder never sees it.
- `run-agent` sets the agent's time limit itself, because the builder cannot stop a
  process that belongs to another user.
- Two more fixed scripts, also run as `chassis-agent` through sudo: `stop-agent` ends every
  process the agent user still has, and runs before every read of dev (before a review is
  drawn, before Keep, before Discard). `unlock-dev` makes dev writable again before Discard,
  in case the agent marked its own folders read-only. Set them with `CHASSIS_BUILDER_STOP`
  and `CHASSIS_BUILDER_UNLOCK`. Both ran in the three-user check; neither has run through sudo.
- The builder's chat, audit log and its record of dev are in `/srv/chassis/builder/`,
  which neither the agent nor dev can open. The builder does not use Git on the dev folder.
  It copies dev's files into its own store, shows the review from that copy, and promotes
  the kept copy. A link, a nested Git repository or an unreadable folder in dev blocks Keep. Make
  `/srv/chassis/builder/audit.log` append-only (`chattr +a`) and include the folder in
  the off-server backup.
- Before Keep, the builder page shows every line that changed. Each review has an id, and
  Keep keeps only the review whose id is on the screen. A source file that is not readable
  text blocks Keep. A built page file or an image that cannot be shown line by line must be
  ticked by name. A change too large to show in full blocks Keep.
- The builder's first record of dev starts from what prod already runs, so anything else in
  dev shows up for review before it can be promoted.
- `chassisctl promote` from the command line does not go through review. It is for the
  operator, who answers for what is in dev at that moment. It reads dev without following
  links and refuses if it finds one.
- Only an admin whose current sign-in passed a two-step code in the last 8 hours gets in
  (`CHASSIS_BUILDER_SESSION_HOURS`).
- The restart settings are plain commands, for example `sudo -n systemctl restart chassis-dev`.
  They are run as a program with arguments, not through a shell, so they cannot hold
  pipes or `&&`. `deploy/sudoers-chassis` allows exactly four commands and nothing else.
- `deploy/Caddyfile` limits the builder's name to addresses you list.

### Still to do on the server (not written or not run)

1. Limit what `chassis-agent` can reach on the network to the AI service it needs, with a
   firewall rule matched on that user. Not written.
2. Try the `sudo` rules, the service files and their memory and CPU limits.
3. Then repeat `tests/e2e/builder_check.py`'s steps by hand on the server, with the real agent.

## Rules that keep the back button working

- Table changes are additive: new tables and new columns only. An older release must be
  able to run against the newer database.
- Python packages are shared by all releases. Adding one is safe. Upgrading or removing
  one needs a check that the previous release still runs.

## Monitoring

- An uptime check from outside the server on `/healthz` for prod and the builder. It says
  only that the app is up and which version; it says nothing about the data.
- An alert if the newest file in the nightly backup folder is more than a day old.
- Failed sign-ins are written to the service log as `chassis.auth` warnings. Review them monthly.

## Before real people log in

The go-live safety checklist at the top of this page is the full list. These are the points that were here before it was written:

- HTTPS on a real name. The session cookie is only sent over HTTPS.
- A restore test on the server: back up, restore into dev, compare counts. Restore checks
  the backup before touching anything and keeps the replaced store as `chassis.db.before-restore`.
  A backup with no cards will not replace a store that has cards unless `--allow-empty` is given.
- An off-server copy of the nightly backups.
- A second pair of eyes on chassis_app/auth.py and api.py.
