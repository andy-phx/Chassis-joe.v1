# Chassis: deploy brief for the developer

December 30, 2026. From Andy Patterson. Read this first, then `docs/DEPLOY.md` and `docs/STATUS.md`.

## What this is

Chassis is Andy's working board: ventures, initiatives and tasks as cards, shared by three
people. He has been running it as a canvas inside Claude. This repository holds a standalone
web app version, built so it can run on his own server.

- Repository: `andy-phx/Chassis-joe.v1` (private)
- Branch: `fable-1a`. Folder: `app/`. Nothing outside `app/` belongs to this build.
- Python (FastAPI), one SQLite file, a small Node step that builds the page.

## Where it stands

- **Built and tested on a build machine.** 159 automated tests pass. Six end-to-end checks pass,
  including the board, the Manage page and the builder in a real browser, and a check that runs
  the three server users for real.
- **Never run on a server.** The service files, the web server config, the `sudo` rules, HTTPS,
  the real coding agent and real AI services have not been tried. Expect to fix things there.
- **Reviewed six times in one day** (two AI read-throughs, two developers, two Claude Code runs
  that executed the code). Every finding and what was done is in `docs/STATUS.md`. The last
  round of fixes has not been re-checked.

## What Andy has decided

- **Ship now.** He is the user, with two teammates. He would rather work through kinks on a
  live server than wait for another review. A further code review is optional and should not
  hold up the deploy.
- **The builder is on, for Andy only.** The builder lets an admin change the app by prompting a
  coding agent. It took the most findings in review, so it is reachable only from Andy's own
  address or private network, and is stopped when he is not using it.
- **The Claude canvas stays the live board** until the server passes every check.
- One SQLite file is fine for three people. No Postgres, no Docker required.

## What I need from you

1. Stand up a small server and deploy the app, following `docs/DEPLOY.md`.
2. Work through the **Go-live safety checklist** at the top of `docs/DEPLOY.md`. Every line.
3. Repeat the seven checks (a to g) in `docs/STATUS.md` on the server.
4. Import the cards and confirm the counts. Andy will send the export file directly. It must
   never be committed.
5. Tell me what you changed and what did not work as written.

## What you need from Andy

- A hosting account, or your recommendation for one.
- Three names for the web server: the app, the dev copy, the builder.
- His internet address, or a private network (VPN) set up on his laptop and phone.
- AI keys with spending caps: one for Homer and lanes, a separate one for the coding agent.
- The export of the board from the Claude canvas.

## Known open items

All are written up in `docs/STATUS.md`. None blocks the deploy.

- Promote and Back restart the app, which takes about half a second. The web server config
  asks it to hold and retry; that setting has not run.
- Nothing yet limits where the coding agent can connect on the network.
- A large change to the built page files is confirmed by name in review, not read line by line.
- One low finding from the last review (V) is not fixed.

## Rules for this repository

- Work on a branch from `fable-1a`. Do not merge to `main` without Andy's say.
- Never commit card data, people's details, keys, tokens or passwords.
- Never force-push.
- Database table changes are additive only, so the Back button keeps working.
- Keep `python -m pytest` and the checks in `tests/e2e/` passing, and say plainly which checks
  you ran and which you did not.

## What to send back

- The result of each line of the go-live checklist.
- The result of the seven checks on the server.
- The counts after import.
- A list of anything in `docs/DEPLOY.md` or `deploy/` that was wrong, so it can be corrected.
