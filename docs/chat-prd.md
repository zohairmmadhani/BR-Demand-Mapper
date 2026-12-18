# PRD: "Ask the data" chat for a static data site

A product spec for the chat built into the Demand Signal Mapper, written so the
same thing can be built in another repository. Give this file to whoever (or
whichever coding agent) is doing the build.

**Reference build:** `zohairmmadhani/BR-Demand-Mapper`

| What | Where |
|---|---|
| Chat code, styles and markup | `web/app.html` (search for `Chat window ("Ask the data")`) |
| Shared relay | `relay/worker.js` |
| Relay logging setup and log queries | `relay/COWORK-HANDOFF.md` |
| Anthropic SDK, bundled for the browser | `web/vendor/anthropic-sdk.js` |

Section 10 lists what to copy unchanged and what to write fresh per tool.

---

## 1. Goal

The user should feel they are **talking to the database**. The chat is the main
way to get information out of the tool, so nobody has to click through panels
to find an answer.

An answer is good when it is:

- **Grounded.** Every number, name, date, email and link comes from the tool's
  own data. Nothing from the model's general knowledge.
- **Complete and short.** The reader leaves with what they need, and can read
  it in under a minute.
- **Portable.** Answers can be copied, tables downloaded, long lists exported
  as spreadsheet files.

## 2. Constraints

- **Static site.** No server of our own. Everything runs in the browser except
  one small shared relay.
- **No setup for visitors.** No account, no API key, no access code.
- **Cheap.** Cheapest model, and the model never reads the whole dataset.
- **Capped spend.** A monthly spend limit on the API key is the safeguard.
- **No secrets in the repo or the page.** The API key lives only in the relay.

## 3. How it works

```
Browser (the site)                         Cloudflare Worker (relay)        Anthropic
------------------                         -------------------------        ---------
question  ───────────────────────────────►  adds the API key  ───────────►  model
                                                                              │
runs the lookup over data already  ◄──────  passes the stream through  ◄────  "run lookup X"
loaded in the page, sends rows back ─────►  ─────────────────────────────►  model
                                                                              │
shows the answer as it streams      ◄──────  logs usage and transcript  ◄───  answer
```

1. The page holds the data (it already loads it to draw the site).
2. The model is given a **short menu of lookups** ("tools"), not the data.
3. The model asks for a lookup. The page runs it locally and sends back only
   the rows asked for.
4. This repeats until the model can answer. The answer streams in word by word.

This is why it is cheap and why answers stay grounded: the model only ever sees
the few rows it requested.

## 4. The relay (shared, already running)

One Cloudflare Worker serves every tool. **Do not create a second one.**

- **Address:** `https://br-demand-mapper-chat.zohairmmadhani.workers.dev`
- **Endpoint:** `POST /v1/messages`, same shape as Anthropic's Messages API.
- **Health check:** `GET /health` shows the setup with no secrets.

What it does:

| Behaviour | Detail |
|---|---|
| Holds the key | Secret `ANTHROPIC_API_KEY`. Never reaches the browser. |
| Limits who can call | Only origins in `ALLOWED_ORIGINS` (default `https://zohairmmadhani.github.io`). |
| Limits the model | Only models in `ALLOWED_MODELS` (default `claude-haiku-5-5`). |
| Limits size | Request body up to 400,000 characters; output up to 16,000 tokens. |
| Streams | Passes Anthropic's stream straight through. |
| Logs | One row per request to a D1 database table `chat_log`: time, tool label, conversation id, question, lookups, answer, model, tokens, estimated cost. |
| Errors | Returned in Anthropic's own error shape, so the page handles them the same way. |

**To add a new tool to the relay:**

- Site hosted under `zohairmmadhani.github.io`: nothing to change in Cloudflare.
- Site hosted elsewhere: add its address to the Worker's `ALLOWED_ORIGINS`
  variable, comma-separated.
- Do not view, copy, change or delete the `ANTHROPIC_API_KEY` secret. Do not
  add an `ACCESS_CODE`.

Each tool sends two headers so its usage can be told apart in the logs:

- `x-chat-tool`: a short label unique to the tool (lowercase letters, digits,
  hyphens, 40 characters at most), for example `br-demand-mapper`.
- `x-chat-conversation`: a random id per conversation.

## 5. The chat engine (browser)

### 5.1 Settings

| Setting | Value | Meaning |
|---|---|---|
| `CHAT_RELAY_URL` | the relay address above | Where questions are sent |
| `CHAT_TOOL_NAME` | unique per tool | Label in the relay's logs |
| Model | `claude-haiku-5-5` | Cheapest; the only one the relay allows |
| `max_tokens` | 16000 | Longest single answer |
| `CHAT_MAX_STEPS` | 10 | Lookup rounds allowed per question |
| `CHAT_RESULT_CAP` | 26,000 characters | Largest lookup result sent to the model |
| `CHAT_HIST_MAX` | 40 | Conversations kept in the browser |

### 5.2 Calling the model

- Use the official `@anthropic-ai/sdk`, bundled into one browser file and
  loaded the first time a question is sent (not on page load).
- Client: `new Anthropic({apiKey:"none", baseURL:CHAT_RELAY_URL,
  dangerouslyAllowBrowser:true, defaultHeaders:{…the two headers…}})`.
  The key value is a placeholder; the relay adds the real one.
- Request: `model`, `max_tokens`, `system`, `tools`, `messages`, and top-level
  `cache_control:{type:"ephemeral"}` so the long instructions and tool menu are
  billed at the cached rate on follow-up questions.
- Use `client.messages.stream(params)` and paint text as it arrives.

### 5.3 The loop, per question

1. Add the question to `messages`. Show a "Thinking" line.
2. Stream a reply.
3. If it contains lookup requests: run them all in parallel in the page, show
   a plain-English step label for each ("Searching accounts"), send the results
   back, and go to step 2.
4. If it contains no lookup requests: the answer is done.
5. Stop after `CHAT_MAX_STEPS` rounds with a message asking for a smaller
   question.

Handle each stop reason:

| `stop_reason` | What the page does |
|---|---|
| `end_turn` | Finish the answer |
| `tool_use` | Run lookups, continue |
| `pause_turn` | Continue without adding anything |
| `max_tokens` | "The answer was cut off… ask for a shorter list, or ask for it as a file." |
| `refusal` | "I can't answer that one. Try asking it a different way." |

Errors, each with its own plain message: stopped by the user, relay rejects
the request, wrong origin, rate limited, no connection, spending limit likely
reached, anything else. A dropped connection is retried twice. A failed
question is removed from `messages` so the next one starts clean.

The Send button becomes a Stop button while answering.

### 5.4 Lookups ("tools")

Each lookup has a name, a description telling the model when to use it, and an
input schema. Rules that every lookup follows:

- **Runs in the page** over data the site already loaded. No network call,
  except loading a per-record detail file the site would load anyway.
- **Returns small, labelled JSON.** Field names are full words with units
  (`papers_last_12_months`, not `p12`). Include totals ("matched 85, showing
  10") so the model can say how many there are.
- **Has a `limit`** with a stated maximum, sized so the result stays under
  `CHAT_RESULT_CAP`. An over-size result is returned as an error telling the
  model to ask for fewer rows or build a file.
- **Validates its input** against the schema before running. Inputs are
  streamed (`eager_input_streaming:true`), so they arrive unchecked. A bad
  input goes back as an error the model can correct.
- **Never throws to the user.** A failure is returned to the model as an error
  result.
- **Carries its own caveats.** If a number has a known weakness, the lookup
  returns a `note` or `how_to_read` field saying so.

The menu has four kinds of lookup. Each tool should have all four:

| Kind | Purpose | Reference names |
|---|---|---|
| Search and count | Filter, rank, count the main records | `search_accounts`, `count_accounts` |
| Detail | Everything about one record | `get_account`, `get_people` |
| Layer lists | One list per extra data layer | `list_company_sites`, `list_trial_results`, `list_company_functions`, `list_just_funded` |
| File builders | One per exportable list | `make_accounts_file`, `make_people_file`, `make_sites_file`, `make_trials_file`, `make_functions_file` |
| Overview | How the data is built, totals, limits | `get_dataset_overview` |

Keep the menu short (the reference has 14). A good test: every figure visible
anywhere on the site should be reachable by some lookup.

### 5.5 File exports

- A file builder returns to the model: the file name, row count, column names
  and the first three rows. **Not the file contents.**
- The page shows a download button under the answer.
- The file is a CSV, **rebuilt from the lookup's inputs when the button is
  pressed**. Only the inputs are saved with the conversation, so saved chats
  stay small and their download buttons still work later.
- If nothing matched, no file is made and the model is told so.
- An export must hold **every** matching row. If the data holds fewer rows than
  its own headline count, fix the data or say so in the result.

### 5.6 Instructions to the model (system prompt)

Built fresh for each request so it can include today's date and live totals.
Structure, in order:

1. **Persona.** "You are the voice of the database behind X." First person:
   "I hold 15 locations for that company", "I don't hold phone numbers."
2. **Who is asking and what they want.** One paragraph. What they already know
   (do not repeat it) and what only this data adds (lead with it).
3. **What the data holds.** Today's date and counts, computed from the data.
4. **Grounding rules.** Every fact from a lookup in this conversation. Never
   fill gaps from general knowledge. If a lookup is empty, say so in one line
   and offer the nearest thing held. No rankings unless a lookup ranked it.
5. **Known limits.** Each stated once, with when to mention it.
6. **Vocabulary.** The exact terms the site uses, each defined. Words not to
   use.
7. **How to answer.** Lead with the answer. Tables for several records, about
   15 rows at most, then a file. Full emails and source links. Say totals when
   showing part of a list. Write record names exactly as the data gives them.
   One-line next step at the end. Never name the lookups.
8. **Sensitive items.** Anything that needs neutral wording or must not be used
   in outreach.

Parts 1, 4 and 7 carry over almost word for word. Parts 2, 3, 5, 6 and 8 are
written per tool.

### 5.7 Instant answers

Some long tables are written by the page straight from the data, with no call
to the model: immediate, exact and free. A button elsewhere on the site
("By location", "Trial pipeline") drops the table into the chat as a normal
question-and-answer pair, so follow-up questions can build on it. Use this for
any fixed table the site would otherwise show in a panel.

## 6. The chat window (UI)

Design reference: a small version of Claude's own chat.

**Layout**

- A panel docked on the right, open by default on desktop, full screen on
  phones.
- Drag its left edge to resize. A button switches to a large view.
- Header: Chats (saved conversations), conversation title, New, text smaller,
  text larger, large view, close. Header items sit on one text baseline.
- No settings or API-key button when the relay is in use.

**Welcome screen**

- A title, one line saying what the data holds (with a live count), and
  **three** starter questions.
- Each starter is something the audience cannot answer from their own systems.
  Each has a short title, a one-line subtitle, and a full question that is sent
  when clicked.
- When the relay is in use: one line, "Questions and answers are recorded to
  improve the tool."

**Context chips**

- When a record is open elsewhere on the site, a row of chips appears above
  the input: "About **Name**:" followed by ready questions about that record.
- A chip shows only if the data can answer it for that record.

**Answers**

- Rendered from markdown by a small renderer in the page that escapes HTML
  first: paragraphs, bold, italics, lists, tables, links, code.
- Tables scroll sideways inside the panel. Each has a "Download table" button
  (CSV).
- Record names in an answer become links that open that record on the site.
- Plain email addresses become `mailto:` links.
- A step line above each answer lists what was looked up, in plain words.
- A Copy button copies the answer as rich text (tables paste into email and
  documents as tables) and as plain text.
- File download cards sit under the answer.

**Saved conversations**

- Saved automatically in the browser's local storage, newest first, up to 40.
- Each is stored as plain question-and-answer text plus step labels and file
  inputs: `{id, title, ts, turns:[{q, a, steps, files}]}`. Raw lookup results
  are not stored.
- Reopening one restores the screen and gives the model the earlier questions
  and answers as text.
- Delete one, or delete all. If storage is full, the oldest are dropped.
- The window says chats are saved on this device only.

**Remembered between visits** (local storage, under a prefix unique to the
tool): open or closed, width, large view, text size, current conversation,
saved conversations.

**Text size:** seven steps from 85% to 145%, applied to the messages, chips
and input.

## 7. Privacy and safety

- Tell users their questions and answers are recorded (see Welcome screen).
- Transcripts live in the owner's Cloudflare D1 database. Nothing else is
  collected: no names, no logins.
- Never put an API key in the page, the repo, a commit or a chat message.
- The page must escape model output before rendering it as HTML.
- Only show contact details the dataset already holds from a public source.
  The model must not guess or construct an email address.

## 8. Cost and monitoring

- Model price used for estimates: $0.10 per million input tokens, $0.50 per
  million output tokens (`claude-haiku-5-5`). Update `PRICES` in the relay if
  this changes.
- A typical question with two or three lookups costs well under one cent.
- **Spend limit:** set in the Claude Console, on the workspace that owns the
  key. This is the only thing that stops spending; the relay only records it.
- **Reading the logs:** Cloudflare dashboard, D1, database `chat-logs`, table
  `chat_log`. Filter by the `tool` column to see one tool. Ready-made queries
  are in `relay/COWORK-HANDOFF.md`.

## 9. Acceptance tests

Run against the live site after publishing. All must pass.

| # | Test | Pass when |
|---|---|---|
| 1 | Open the site fresh | Chat panel shows the welcome screen and three starters; no errors in the browser console |
| 2 | Click each starter | A grounded answer streams in; every figure matches the site |
| 3 | Ask for something the data does not hold | One-line "I don't hold that", plus the nearest thing held |
| 4 | Ask for a long list as a file | A download card appears; the CSV row count equals the count stated in the answer and the count in the data |
| 5 | Ask a follow-up that depends on the previous answer | Answered correctly without re-asking |
| 6 | Reload the page | The conversation is still there; its file button still downloads |
| 7 | Chats, then New, then reopen the old chat | Both conversations intact |
| 8 | Copy an answer with a table, paste into an email | Pastes as a table |
| 9 | Download a table | CSV matches the table shown |
| 10 | Press Stop mid-answer, then ask again | "Stopped.", and the next question works |
| 11 | Resize, large view, text size, reload | All remembered |
| 12 | Phone width (390 px) | Chat is full screen and usable; nothing overlaps |
| 13 | Check the relay log | A row exists with this tool's label, the question, the answer and a cost |
| 14 | Open a record, use each context chip | Each chip answers about that record |
| 15 | Largest lookup at its maximum `limit` | Result is under 26,000 characters |

## 10. Building it in another repo

**Copy unchanged**

- `web/vendor/anthropic-sdk.js` (or rebuild: `npm i @anthropic-ai/sdk esbuild`,
  a one-line entry file that re-exports the SDK, then `npx esbuild e.js
  --bundle --minify --format=iife --global-name=__AnthropicSDK
  --platform=browser --outfile=vendor/anthropic-sdk.js`).
- From `web/app.html`: the chat panel markup, the chat styles, and these parts
  of the script: SDK loader, the question loop (`chatAsk`), input validation
  (`chatValidate`), lookup runner (`chatRunTool`), markdown renderer, copy,
  table download, CSV and file helpers, saved conversations, resize, large
  view, text size.
- Nothing from `relay/`. The relay is already running and shared.

**Change per tool**

- `CHAT_TOOL_NAME`: a new unique label.
- The local-storage prefix (the reference uses `brdm:`), so tools on the same
  domain do not share saved chats.
- The lookups (`CHAT_TOOLS`, their functions, step labels, file builders).
- The system prompt: parts 2, 3, 5, 6 and 8 of section 5.6.
- The three starter questions and the context chips.
- The function that turns record names in answers into links.
- Instant answers, if the tool has fixed tables worth moving into the chat.
- How the chat panel docks beside that site's own panels.

**Order of work**

1. Read the target site's data files and list every figure the site shows.
2. Design the lookup menu from that list (section 5.4). Agree it before
   building.
3. Copy the engine and UI. Get one lookup answering end to end through the
   relay.
4. Add the remaining lookups and file builders.
5. Write the system prompt, starters and chips.
6. Run the acceptance tests on the live site. Check a row lands in the relay
   log under the new label.

**Decisions to make per tool before starting**

- Who is asking, and what do they already know?
- Which three questions can only this data answer?
- What are the data's known limits, and when should the chat mention them?
- Which lists need a file export?
- Anything in the data that needs neutral wording or must stay out of outreach?
