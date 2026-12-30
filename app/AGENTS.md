# Instructions for AI tools working in app/

This folder is the standalone Chassis web app (milestone 1A), built at Andy Patterson's
direction in December 2026. The repository root AGENTS.md describes Joe's earlier
Increment 0 and its rules (fictional data only, no deployment, files in Git as the source
of truth). Those rules do not govern this folder. Where the two disagree, Andy's current
instructions and docs/STATUS.md in this folder win.

Rules that do apply here:

- Andy owns the code and the data.
- Never commit card data, people's details, keys, tokens or passwords. Tests use made-up data.
- Work on the dev copy. Prod changes only through `chassisctl promote`.
- Changes to the database tables must be additive, so the back button keeps working.
  A change to the shape of the data gets a developer review before it is promoted.
- Do not edit the canvas source to make it fit the server. web/chassis-client.js adapts
  the server to the canvas.
- Keep every test passing: `python -m pytest` and the three checks in tests/e2e/.
- Never turn a check that was not run into a pass. docs/STATUS.md separates what was
  proven from what was only written.
- Never force-push. Write plainly.
