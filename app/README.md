# Chassis web app (milestones 1A and 1B)

The canvas Andy built in Claude, running as its own web app with a login per person.
Everything here is new. Nothing outside this folder was changed.

Read docs/STATUS.md first. It lists what was built, what was proven by a test, and what
is only written or left out.

## What is in here

| Folder | What it is |
|---|---|
| chassis_app/ | The server: database, cards with history and undo, logins with two-step, agent access, lanes and routing, the builder chat, import, backup, promote and back |
| web/ | The sign-in, Manage and builder pages, the adapter that connects the canvas to the server, and the page build |
| tests/ | The automated tests (made-up data). docs/STATUS.md has the current count and results. |
| tests/e2e/ | Six checks that run the real thing: canvas in a browser, Manage page in a browser, builder chat in a browser, a release drill, an agent connector check, and (as root) the three server users |
| deploy/ | Files for running it on a server (written, not yet run on a server) |
| docs/ | DEVELOPER-BRIEF.md (start here if you are deploying), STATUS.md, and DEPLOY.md with the go-live safety checklist |

## Run it on your own computer

Needs Python 3.11 or newer and Node 18 or newer.

    cd app
    python -m venv .venv && . .venv/bin/activate
    pip install -e ".[dev]"
    (cd web && npm install && python build.py)

    export CHASSIS_DB=data/chassis.db CHASSIS_INSECURE_COOKIE=1
    chassisctl init
    chassisctl add-person --name "Your Name" --email you@example.com --role admin
    chassisctl serve --port 8800

Open http://127.0.0.1:8800 and sign in. CHASSIS_INSECURE_COOKIE=1 is for a computer
without HTTPS only. Never set it on the server.

## Load the cards from the Claude canvas

Ask the Chassis chat in Claude to export every collection of the canvas as one JSON file
shaped `{"records": [{"id": ..., "data": {...}}], "board_items": [...], "layout": [...]}`.
Keep that file out of Git. Then:

    chassisctl import chassis-export.json
    chassisctl counts

## Run the tests

    python -m pytest
    python tests/e2e/release_drill.py
    python tests/e2e/agent_connector_check.py
    python tests/e2e/manage_check.py
    python tests/e2e/builder_check.py
    sudo python tests/e2e/users_check.py      # creates three system users; run on a test machine
    # with the server running and two accounts created:
    python tests/e2e/browser_check.py http://127.0.0.1:8800 ADMIN_EMAIL ADMIN_PASSWORD EDITOR_EMAIL EDITOR_PASSWORD

The browser check needs Google Chrome and `pip install playwright`.

## How the pieces fit

- One SQLite file holds everything. Every change is written to a history table with who
  made it and the content before and after. Undo restores the "before".
- A save names the version it started from. If someone else saved first, the save is
  refused and nothing is overwritten.
- Cards need only a kind and a title. Owner, next step, tags and any custom field are optional.
- People sign in with an email and password. Roles are admin and editor.
- Two-step login uses a code from any authenticator app.
- Agents (Hermes) use a key. They can read cards and add notes, and nothing else.
- The canvas page is the live page from Claude, unchanged. web/chassis-client.js answers
  the three things the page asks its host for: a data store, the signed-in user, and an AI.
- Manage (linked from the canvas) holds your own security settings, archived cards, the
  history with undo, lanes and rules, and, for admins, people and agents.
- A lane is the engine that runs a step. Rules can send short inputs to a cheaper lane,
  send a failed or unsure answer up to a stronger lane, and downshift past a share of the
  monthly cap. Each result lands on its card as a comment that names the lane.
- The builder is a separate small server for admins with two-step login. It runs a coding
  agent on the dev copy. The change waits until you press Keep or Discard, and Promote and
  Back control prod. Everything is written to an audit log.
