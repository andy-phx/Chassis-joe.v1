# After v1: thoughts and updates to address

Started Thursday, December 31, 2026, 11:51 AM Phoenix time, the day v1 went onto a server.
This is Andy's running list. Nothing here is built unless it says so. Add to the bottom with a date.

## What Andy wants in the end

In his words: an "Everything" chat like the one in Claude Duet, tied to the board, running on
his own server so he is not locked into Claude.

That means one main Homer chat that:
- knows things generally and can research outside the board
- knows everything on the board, the way the Everything chat knows every channel thread
- looks things up on the board when it needs them, and does not re-read the whole board on
  every question
- is not tied to one AI provider

## Where v1 stands against that (December 31, 2026)

| Piece | State |
|---|---|
| His own server, his own data, logins, backups | Done, deployed |
| The board as the memory | Done |
| A Homer chat per venture and for all ventures, with a running summary | Done (carried over from the Claude canvas) |
| Homer answers at all on the server | **Failing on day one.** Fix first. See item 1. |
| General knowledge | Not yet. Homer is told to answer only from the board. |
| Outside research (web search) | Not built |
| Looks things up on demand | Not built. Today the whole board in view is sent with every question. |
| Not locked into one provider | Partly. Step runs go through lanes, which can use other providers. The Homer chat itself calls Claude only. |
| Homer can change cards | Not built ("Can't change cards yet") |
| Connectors to outside tools | Not built |
| Voice | Not built |
| Works in the background and tracks what needs attention | Not built |

## The list

Sizes are rough: tiny (wording or a setting), small, medium, large.

### Homer

1. **Homer could not answer on the deployed server** (seen December 31). The app reached for the
   AI service and the call failed. Check the reply to `/api/ai/sample`: 401 is a bad key, 404 a
   model name the key cannot use (`CHASSIS_AI_MODEL`, default `claude-sonnet-5-6`), 400 usually
   billing, 429 too many requests. *Fix first.*
2. **Let Homer answer general questions.** Change its instructions from "answer only from the
   board" to "use the board when it helps, otherwise answer normally". Tiny. A good first
   change to make through the builder.
3. **Web search for Homer.** Small server change, with a cost per search. Check the provider's
   current documentation first. Watch the shielding rule: Homer could put board details into a
   search.
4. **Choose Homer's model and reply length.** Settings on the server (`CHASSIS_AI_MODEL`,
   `CHASSIS_AI_MAX_TOKENS`). Replies are capped fairly short today. Tiny.
5. **Look up on demand instead of sending the whole board.** Homer carries a short index (titles
   and status) and opens or searches cards when a question needs them. The three look-up tools
   already exist for Hermes (list, search, read a card). Medium: server and canvas code. Not
   urgent at 41 cards; matters at a few hundred.
6. **Put the Homer chat on lanes,** so it can use any provider and follow the same rules as step
   runs. This is the "not locked in" piece for the chat. Small to medium.
7. **Let Homer change cards,** with the change shown before it is saved. Medium.
8. **Voice,** like talking to Claude or ChatGPT (Andy asked Homer for this on day one). Size
   unknown. Needs a look at what the providers offer.
9. **File and image uploads to Homer.** Not sized.

### Agents and connectors

10. **Connectors (MCP), starting with Quo / OpenPhone.** A Connectors screen in Manage: paste the
    address, sign in, choose which steps may use it. Draft-only to start. First confirm what
    Quo's connector offers. Medium to large.
11. **Agent playbooks.** One page per agent (ops, marketing): the framework Andy runs on, his
    rules, two or three examples of good output. Outside skill repositories are a starting
    draft to edit, not something to install as-is. Assigning playbooks to named agents is not
    built. Medium.
12. **A "CTO agent" that drives the builder.** Not built. Needs item 13 first, because it removes
    the human check.

### The builder

13. **A second model reads every change before Keep** and says in plain words what it does and
    what looks wrong. Small. Agreed December 30 as worth adding.
14. **Run the full test suite on Promote,** not only the quick start-up check. Small. Agreed
    December 30.
15. **Rebuild the page from reviewed source at promote time,** so built files are never ticked
    by name without being read. Medium. See docs/STATUS.md.
16. The builder is still unproven after six review rounds. A clean re-check is still owed.

### Server and operations

17. The two parked decisions in docs/STATUS.md: the half-second restart gap, and limiting where
    the coding agent can connect.
18. Anything the deploy showed was wrong in docs/DEPLOY.md or `deploy/`. The developer's notes
    go here.
19. Keep the Claude canvas untouched as a fallback until a week after cutover.

## Later notes

(Add below, newest last, with the date.)
