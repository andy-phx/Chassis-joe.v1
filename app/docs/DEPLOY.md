# Putting Chassis on a server

For the developer. None of this has been run on a real server yet. The app itself, the
import, backup, restore, promote and back were all run and tested on a build machine.
Treat the unit files, the Caddyfile and the Dockerfile as a starting point to check.

## Layout on the server

    /srv/chassis/venv/                 one Python environment for both copies
    /srv/chassis/dev/code/             the dev copy's code (a Git checkout of this repo's app/ folder)
    /srv/chassis/dev/current -> code   so the same service unit works for dev
    /srv/chassis/dev/data/chassis.db   dev's own data
    /srv/chassis/prod/releases/<id>/   every version prod has run
    /srv/chassis/prod/current -> releases/<id>
    /srv/chassis/prod/data/chassis.db  prod's data
    /srv/chassis/prod/backups/         a backup before every promote, plus nightly backups
    /etc/chassis/prod.env, dev.env     settings and secrets, mode 600

## Steps

1. A small Ubuntu LTS server. Create a `chassis` user. Open only ports 22, 80 and 443.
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
   and its own CHASSIS_DB and CHASSIS_WEB_DIR.
8. Install `deploy/chassis@.service`, `chassis-backup.service` and `chassis-backup.timer`.
9. First release: `chassisctl promote --root /srv/chassis --restart "systemctl restart chassis@prod"`.
   Allow the chassis user to run exactly that restart through sudoers.
10. Create the store and the first admin, with prod's settings loaded:
    `chassisctl init`, then `chassisctl add-person --name ... --email ... --role admin`.
11. Import the cards: `chassisctl import chassis-export.json`, then `chassisctl counts`
    and compare with the counts from the Claude canvas.
12. Put `deploy/Caddyfile` in place with the two real names and start Caddy.
13. Start `chassis@prod`, `chassis@dev`, the backup timer and, when the agent is set up, `chassis-builder`.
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

## The builder chat (1B)

A third service, `deploy/chassis-builder.service`, on its own name and port. It runs from
`/srv/chassis/prod/current` and edits `/srv/chassis/dev/code`, so a change that breaks dev
cannot break the builder. Only admins can sign in to it.

- It needs `/etc/chassis/builder.env` (see `deploy/env.example`).
- `CHASSIS_BUILDER_COMMAND` is the coding agent. It has only been run with a stand-in
  script. Check the real agent's flags before relying on the example.
- The chassis user needs permission to run the two restart commands, and write access to
  `/srv/chassis/dev/code` and `/srv/chassis/prod`.
- The dev folder's version history is kept in `/srv/chassis/dev/versions.git`, outside the
  folder the agent writes to. The first prompt records the starting point.
- Only admins with two-step login get in. Every prompt and button press goes to
  `/srv/chassis/builder-audit.log`. Make that file append-only (`chattr +a`) and include it
  in the off-server backup.
- The restart settings are plain commands, for example `sudo systemctl restart chassis@dev`.
  They are run as a program with arguments, not through a shell, so they cannot hold
  pipes or `&&`. Give the chassis user a sudoers rule for exactly those two commands.

### Running the agent with as little power as possible (not yet done or tested)

This is the most important hardening step. As written, the agent runs as the same user as
the builder service, which can write to all of `/srv/chassis`. Before real use:

1. Create a second user, `chassis-agent`, that can write to `/srv/chassis/dev/code` and
   nothing else under `/srv/chassis`. It must not be able to read `/etc/chassis`, prod's
   data or the backups, and it must not be able to write to `/srv/chassis/dev/versions.git`.
   The builder already runs Git with hooks off and ignores any `.git` the agent creates,
   but the history folder should still be out of its reach.
2. Set `CHASSIS_BUILDER_COMMAND` to start the agent as that user, for example through a
   sudoers rule that lets the chassis user run only that one command as `chassis-agent`.
   The agent's own key goes in that user's environment, not in builder.env.
3. Limit what that user can reach on the network to the AI service it needs.
   The builder passes the agent only PATH, a home folder, the language, and the variables
   named in `CHASSIS_BUILDER_PASS_ENV` (default `ANTHROPIC_API_KEY`).
4. In Caddy, limit the builder's name to your own addresses.
5. Then repeat `tests/e2e/builder_check.py`'s steps by hand on the server.

## Rules that keep the back button working

- Table changes are additive: new tables and new columns only. An older release must be
  able to run against the newer database.
- Python packages are shared by all releases. Adding one is safe. Upgrading or removing
  one needs a check that the previous release still runs.

## Monitoring

- An uptime check from outside the server on `/healthz` for prod and the builder.
- An alert if the newest file in the nightly backup folder is more than a day old.
- Failed sign-ins are written to the service log as `chassis.auth` warnings. Review them monthly.

## Before real people log in

- HTTPS on a real name. The session cookie is only sent over HTTPS.
- A restore test on the server: back up, restore into dev, compare counts.
- An off-server copy of the nightly backups.
- A second pair of eyes on chassis_app/auth.py and api.py.
