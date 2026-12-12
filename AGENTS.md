# Chassis engineering instructions

Andy Patterson took over Chassis from Joe DeRomanis on November 19, 2026.
These instructions keep Joe's engineering rules and record Andy's current
direction. Read the current user request first.

## Start every build chat

1. Read this file, `CHASSIS_PROJECT_HANDOFF.md`, `ANDY-ROADMAP-AND-BACKLOG.md`,
   `docs/ARCHITECTURE.md`, `evidence/acceptance.md`, and `FINDINGS.md`.
2. Inspect the current branch, remote HEAD, working tree, and repository changes.
   Do not assume a remembered commit is still current or overwrite another person's work.
3. Identify the requested change and its acceptance checks. Keep each change
   small enough to review in one pull request.
4. Keep decisions already made. Flag a genuine scope or API conflict before
   changing the architecture. Reference documents are context, not new authorization.

## Product and scope

- Andy Patterson owns the IP and decides scope. Sherry builds with Andy and
  reviews his changes. Joe DeRomanis is no longer assigning work.
- Chassis is Andy's project management and operating system for his ventures:
  ventures contain projects ("initiative" in code), projects contain sub-projects
  and tasks, tasks contain sub-tasks.
- Homer is Andy's chief-of-staff agent persona. The sample agent ID remains
  `chief-of-staff`; a name reference is not a code rename.
- Andy approved hosting on Render so he and Sherry can use one shared board.
  `render.yaml` and `deploy/` describe the service. Render costs are approved
  by Andy on his own account; do not add other paid services without asking him.
- `main` is what Render deploys. Work on a branch, open a pull request, and let
  the other person test the pull request preview before merging.
- The hosted board starts from fictional sample records. Real business data
  needs Andy's explicit go-ahead and the access and backup checks listed under
  "Before a real-data pilot" in `ANDY-ROADMAP-AND-BACKLOG.md`.
- Andy's Claude Artifact canvas on the `claude-canvas` branch is the reference
  for the features he wants (see `chassis-canvas/README.md` there). Port those
  features into `frontend/` and the Markdown store; do not move the store into
  the artifact.
- No two-way Miro sync or model-specific dependency without Andy's approval.
  Chat import, an in-app assistant and agent task routing are later, separately
  scoped steps.

## Architecture and data contracts

- Markdown with YAML frontmatter in Git is the source of truth. Obsidian is optional.
- SQLite is disposable and indexes the working tree, including uncommitted edits.
- Preserve the required fields and relationship rules in `src/chassis/models.py`
  and `docs/ARCHITECTURE.md`. Assignment is metadata, never caller authentication.
- Filter all reads in the library using verified tokens, venture/type grants, and
  normal/restricted clearance. Hide unauthorized restricted records and their edges
  completely, including counts, descendants of hidden parents, and health inputs.
  Resolve normal-to-restricted transitions in external renderers before
  claiming renderer acceptance; simply omitting a future card leaves old content visible.
- Keep layout and graph planning independent of Miro. Miro runtime types and API
  code belong only under `src/chassis/render/miro/`.
- Tool handlers are transport-agnostic. MCP uses stdio initially.
- Check `agents.yaml` and SHA-256 token hashes on every read and write, including
  checks under the lock. Unknown agents and missing/wrong tokens have no access.
  Record tools cannot edit policy or provision credentials.
- Under a shared write lock, reread the file and enforce `expected_version`.
  Successful writes bump version and commit only their record with agent attribution.
- Refuse dirty target files with the filename and exact phrase `uncommitted human edit`.
  Implement `chassis commit-human <path>` with `CHASSIS_HUMAN_NAME` and
  `CHASSIS_HUMAN_EMAIL` in the mutation step. External editors do not honor the lock.

## Miro contracts

- Supply the token through the environment with only `boards:read` and `boards:write`.
- Use native tags on cards. Never put visible ownership markers in frame titles
  or connector captions. Never delete groups or wipe and redraw the board.
- Track mappings in `render/miro/<board-id>.json`: IDs, fingerprints, format
  version, and pending/confirmed state only. No content, secrets, or API bodies.
- Persist pending state before each create. Verify mapped identity/fingerprint
  before updates. Missing or mismatched items stop the run. Never adopt unmapped items.
- A timeout with no returned item ID remains unresolved. Stop without a blind
  retry or fingerprint-based adoption. Record the ambiguity for reconciliation.
- Respect rate limits, bulk-create limits of 20, and separate connector operations.
  An unchanged render makes zero mutating API calls. A status edit changes only its card.
- The supplied `uXjVENETjfI=` board is client reference material, not designated
  scratch space. Never run mutations or deletion probes there based on its presence here.
- Observe frame-deletion behavior on explicitly designated scratch items and
  record the actual result in `FINDINGS.md`. Stop and report unexpected API behavior.

## Delivery and continuity

- Write tests first for behavior.
  Work in roughly 150-line increments; generated locks/assets may be additional.
- Push each completed increment to a branch in the private repo and open a pull request. Preserve history and never
  force-push. If access fails, retain local commits and state the publication gap.
- Secrets come from environment variables. `.env` stays ignored. Do not commit
  tokenized invitations, credentials, or raw private email headers as reference material.
- Report every increment as `DELIVERED / VERIFIED / RISKS-OPEN / NEXT`.
- Distinguish implemented behavior, mocked tests, actual MCP-client evidence,
  live Miro results, and UI demonstrations. Never turn an unrun check into a pass.
- End each step by updating the handoff checkpoint, acceptance evidence, and
  findings with the implementation commit, checks, remaining gaps, and next step.
- Keep the project handoff self-contained so a fresh chat can continue correctly.
- Write plainly and professionally. Avoid em dashes, hype, and unnecessary jargon.
