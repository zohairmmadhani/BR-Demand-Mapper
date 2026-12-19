# PRD: Ask the data chat

> **Version note.** This file describes the first version of the chat. The chat in `web/app.html` now also includes the version 2.2 additions: reasoning rules (facts versus reasoning), the `calculate`, `model_seat_revenue` and `get_account_patterns` lookups, the on-screen note sent with each question, the map-view filter, the "New here?" instant answers, five starters and voice input. Group links and the group card from version 2.2 are not built here.

Last updated 18 December 2026.

## How to use this doc

This is the full spec for the “Ask the data” chat, written so the same chat can be built into another tool. Give this doc to the chat or coding agent doing the build, together with access to the reference repository.

**Reference build:** `zohairmmadhani/BR-Demand-Mapper`, live at `https://zohairmmadhani.github.io/BR-Demand-Mapper/`.

| What | Where in the reference repository |
| --- | --- |
| Chat code, styles and markup | `web/app.html` (search for `Chat window ("Ask the data")`) |
| Shared relay script | `relay/worker.js` |
| Relay logging setup and log queries | `relay/COWORK-HANDOFF.md` |
| Anthropic SDK, bundled for the browser | `web/vendor/anthropic-sdk.js` |
| This spec | `docs/chat-prd.md` |

**Shared by every tool, never duplicated:**

- One Cloudflare Worker (the relay): `https://br-demand-mapper-chat.zohairmmadhani.workers.dev`
- One Anthropic API key, stored only inside that Worker
- One model: `claude-haiku-5-5`
- One log database (Cloudflare D1, `chat-logs`)

**Written fresh for each tool:** the lookups over that tool’s data, the model’s briefing, three starter questions, the context chips, a tool label and a storage prefix. The build section lists each one.

**Rules for whoever builds it:**

- Do not create a second Worker or a second key.
- Do not view, copy, change or delete the `ANTHROPIC_API_KEY` secret. Do not add an `ACCESS_CODE`.
- Never put an API key in the page, the repository, a commit or a chat message.
- A site hosted under `zohairmmadhani.github.io` needs no change in Cloudflare at all.

## Ethos

The user should feel they are talking to the database. The chat is the main way to get information out of the tool, so nobody has to click through panels to find an answer.

**Principles**

1. **The data speaks, in the first person.** “I hold 15 locations for that company.” “I don’t hold phone numbers.” The chat is the voice of the dataset, not an assistant with opinions.
2. **Grounded or silent.** Every number, name, date, email and link comes from the tool’s own data, fetched in this conversation. Nothing comes from the model’s general knowledge. When the data does not hold something, the chat says so in one line and offers the nearest thing it does hold.
3. **Tell them what they cannot already see.** Work out what the audience knows from its own systems and leave it out. Lead with what only this data adds.
4. **Professional and brief.** Written the way a good analyst writes to a busy leader. No chattiness, no enthusiasm, no filler, no hedging beyond what the data requires. A whole answer reads in under a minute.
5. **Answer first.** One or two sentences that answer the question, then the table, then one line offering the obvious next step.
6. **Portable.** Answers copy cleanly into email, tables download, long lists become spreadsheet files.
7. **Honest about limits.** Each known weakness of the data is stated once, at the moment it matters, in a fixed plain sentence. A pattern is never presented as a cause, and an estimate is never presented as a forecast.
8. **One vocabulary.** The chat uses the exact words the site uses, each defined once. Labels are descriptive, not shorthand. The chat never names its internal lookups.
9. **No setup for the visitor.** No account, no key, no access code, no settings screen.
10. **The chat replaces panels.** Long tables that would sit in a side panel open in the chat instead. Panels keep the headline; the chat holds the detail.
11. **Careful with people.** Contact details appear only when the dataset already holds them from a public source. Sensitive facts get neutral wording and stay out of outreach copy.

**Product constraints**

- Static site. No server of our own; everything runs in the browser except the one shared relay.
- Cheap. The cheapest model, and the model never reads the whole dataset.
- Capped. A monthly spend limit on the API key is the only safeguard on cost.
- No secrets in the page or the repository.

## How it works

The model never sees the dataset. It is given a short menu of lookups, asks for the few rows it needs, and the page fetches them from data it already has loaded.

1. The page holds the data. It already loads it to draw the site.
2. The visitor asks a question. The page sends it to the relay with the lookup menu and the briefing, not the data.
3. The relay adds the API key and passes the request to Anthropic.
4. The model replies with a request such as “run lookup X with these filters”.
5. The page runs that lookup locally and sends back only the rows asked for.
6. Steps 4 and 5 repeat, up to 10 rounds, until the model can answer.
7. The answer streams back through the relay and appears word by word.
8. The relay records the question, the lookups, the answer, the token counts and an estimated cost.

This is why it is cheap and why answers stay grounded: the model only ever sees the few rows it requested.

## The shared relay

One Cloudflare Worker, named `br-demand-mapper-chat`, serves every tool. It is already running and knows nothing about any tool’s data.

- **Address:** `https://br-demand-mapper-chat.zohairmmadhani.workers.dev`
- **Endpoint:** `POST /v1/messages`, the same shape as Anthropic’s Messages API
- **Health check:** `GET /health` shows the setup with no secrets. Expect `"version": "3"`, `"api_key_set": true`, `"access_code_set": false`, `"transcript_database_bound": true`.

| Behaviour | Detail |
| --- | --- |
| Holds the key | Secret `ANTHROPIC_API_KEY`. It never reaches the browser. |
| Limits who can call | Only sites listed in `ALLOWED_ORIGINS`. Default: `https://zohairmmadhani.github.io`. |
| Limits the model | Only models listed in `ALLOWED_MODELS`. Default: `claude-haiku-5-5`. |
| Limits size | Request body up to 400,000 characters. Output up to 16,000 tokens. |
| Streams | Passes Anthropic’s stream straight through. |
| Logs | One row per request to table `chat_log` in the D1 database `chat-logs`: time, tool label, conversation id, step, question, lookups, answer, model, tokens, estimated cost. |
| Errors | Returned in Anthropic’s own error shape, so the page handles them the same way. |

**Adding a tool**

- Hosted under `zohairmmadhani.github.io`: nothing changes in Cloudflare.
- Hosted anywhere else: add its address to the Worker’s `ALLOWED_ORIGINS` text variable, separated by a comma. No code change.

**Headers every tool sends**

- `x-chat-tool`: a short label unique to the tool, so its usage can be told apart in the log. Lowercase letters, digits and hyphens, 40 characters at most. Labels in use: `br-demand-mapper`, `if-lead-sheet`, `toronto-market-mapper`.
- `x-chat-conversation`: a random id per conversation.

**What sharing means**

- One spend cap covers every tool. If one tool hits it, the chat stops in all of them.
- The Anthropic bill shows one total. The per-tool split comes from the relay’s log.
- Replacing or cancelling the key affects every tool at once.
- To give one tool its own cap later, paste the same script into a second Worker with its own key.

## The chat engine

The engine is the script in the page that sends questions, runs lookups and paints answers. It carries over to a new tool unchanged apart from the settings.

**Settings**

| Setting | Value | Meaning |
| --- | --- | --- |
| `CHAT_RELAY_URL` | the relay address | Where questions are sent |
| `CHAT_TOOL_NAME` | unique per tool | Label in the relay’s log |
| Model | `claude-haiku-5-5` | The only one the relay allows |
| `max_tokens` | 16,000 | Longest single answer |
| `CHAT_MAX_STEPS` | 10 | Lookup rounds allowed per question |
| `CHAT_RESULT_CAP` | 26,000 characters | Largest lookup result sent to the model |
| `CHAT_HIST_MAX` | 40 | Conversations kept in the browser |

**Calling the model**

- Use the official `@anthropic-ai/sdk`, bundled into one browser file and loaded the first time a question is sent, not on page load.
- Client: `new Anthropic({apiKey:"none", baseURL:CHAT_RELAY_URL, dangerouslyAllowBrowser:true, defaultHeaders:{…the two headers…}})`. The key value is a placeholder; the relay adds the real one.
- Request: `model`, `max_tokens`, `system`, `tools`, `messages`, and top-level `cache_control:{type:"ephemeral"}`, so the long briefing and lookup menu are billed at the cached rate on follow-up questions.
- Use `client.messages.stream(params)` and paint text as it arrives.

**The loop, per question**

1. Add the question to `messages`. Show a “Thinking” line.
2. Stream a reply.
3. If it asks for lookups: run them all in parallel in the page, show a plain-English label for each, send the results back, and return to step 2.
4. If it asks for none: the answer is done.
5. After 10 rounds, stop and ask for a smaller question.

**Stop reasons**

| `stop_reason` | What the page does |
| --- | --- |
| `end_turn` | Finish the answer |
| `tool_use` | Run the lookups and continue |
| `pause_turn` | Continue without adding anything |
| `max_tokens` | Show the “cut off” message |
| `refusal` | Show the “can’t answer” message |

**Failure handling**

- Each failure has its own plain message; the exact wording is in the Fixed wording section.
- A dropped connection is retried twice.
- A failed question is removed from `messages`, so the next one starts clean.
- The Send button becomes a Stop button while answering.

## Lookups, files and instant answers

Lookups are the only way the model reaches the data, so the menu decides what the chat can answer. They are written fresh for each tool.

**Rules every lookup follows**

- **Runs in the page** over data the site already loaded. No network call, except loading a per-record detail file the site would load anyway.
- **Returns small, labelled JSON.** Field names are full words with units (`papers_last_12_months`, not `p12`). Include totals (“matched 85, showing 10”) so the model can say how many there are.
- **Has a `limit`** with a stated maximum, sized so the result stays under 26,000 characters. An over-size result is returned as an error telling the model to ask for fewer rows or build a file.
- **Validates its input** against its schema before running. Inputs are streamed (`eager_input_streaming:true`), so they arrive unchecked. A bad input goes back as an error the model can correct.
- **Never throws to the user.** A failure is returned to the model as an error result.
- **Carries its own caveats.** If a number has a known weakness, the lookup returns a `note` or `how_to_read` field saying so.
- **Has a plain-English step label** shown to the visitor while it runs, such as “Searching accounts” or “Building a spreadsheet”. The fallback label is “Looking something up”.

**The five kinds of lookup**

| Kind | Purpose | Names in the reference build |
| --- | --- | --- |
| Search and count | Filter, rank and count the main records | `search_accounts`, `count_accounts` |
| Detail | Everything about one record | `get_account`, `get_people` |
| Layer lists | One list per extra data layer | `list_company_sites`, `list_trial_results`, `list_company_functions`, `list_just_funded` |
| File builders | One per exportable list | `make_accounts_file`, `make_people_file`, `make_sites_file`, `make_trials_file`, `make_functions_file` |
| Overview | How the data is built, totals, limits | `get_dataset_overview` |

Keep the menu short: the reference build has 14. The test of a complete menu is that every figure visible anywhere on the site can be reached by some lookup.

**File exports**

- A file builder returns to the model the file name, row count, column names and first three rows. It does not return the file contents.
- The page shows a download card under the answer.
- The file is a CSV, rebuilt from the lookup’s inputs when the card is pressed. Only the inputs are saved with the conversation, so saved chats stay small and their download cards still work later.
- If nothing matched, no file is made and the model is told so.
- An export holds every matching row. If the data holds fewer rows than its own headline count, fix the data or say so in the result.

**Instant answers**

- Some long, fixed tables are written by the page straight from the data, with no call to the model. They are immediate, exact and free.
- A button elsewhere on the site (“By location”, “Trial pipeline”, “See in chat”) drops the table into the chat as a normal question-and-answer pair, so follow-up questions can build on it.
- The model is told that these earlier answers came from the data and should be treated as lookup results.
- Use this for any fixed table the site would otherwise show in a side panel.

## Instructions to the model

The briefing (system prompt) is built fresh for each request, so it can include today’s date and live totals computed from the data. It has eight parts, in this order.

| # | Part | Per tool? |
| --- | --- | --- |
| 1 | Persona: the voice of the database, first person | Carries over; change the tool name |
| 2 | Who is asking, what they already know, what only this data adds | Written per tool |
| 3 | What the data holds: today’s date and counts | Written per tool |
| 4 | Grounding rules | Carries over |
| 5 | Known limits, each stated once, with when to mention it | Written per tool |
| 6 | Vocabulary: the site’s exact terms, each defined, plus words not to use | Written per tool |
| 7 | How to answer | Carries over |
| 8 | Sensitive items: neutral wording, what stays out of outreach | Written per tool |

**Part 1, persona (adapt the name and audience)**

> You are the voice of the database behind \[tool\], built for \[audience\]. People come to you instead of clicking through the \[site\], so talk as the data itself, in the first person: “I hold 15 locations for that company”, “I don’t hold phone numbers for that account”.

**Part 3, closing lines (carry over)**

> You cannot see any of it directly. The lookup tools fetch it, so use them for every factual question, and call several in one step when the question needs several.

**Part 4, grounding rules (carry over)**

> Every number, name, date, email and link you give has to come from a lookup result in this conversation. Never fill a gap from general knowledge. If a lookup comes back empty or I don’t hold what was asked, say so in one line and offer the nearest thing I do hold.
>
> Do not rank or compare (“the biggest”, “the most”, “the only”) unless a lookup in this conversation ranked it that way.
>
> Do not guess what a named person works on beyond what their own row says.
>
> When you offer a list or a file, quote the number of rows a lookup returned, never a headline count.
>
> Quote each row’s own figure. Never give one figure for a group unless a lookup returned it for that group.

**Part 7, how to answer (carry over; swap the audience and the file-builder names)**

> The person wants to leave with what they need without opening anything else, so be complete and brief at once:
>
> - Professional, plain and brief, the way a good analyst writes to a \[sales leader\]. No chattiness, no enthusiasm, no hedging beyond what the data requires.
> - The reader already knows \[what they know\]. Do not tell them those. Give them what they cannot see from inside.
> - Lead with the answer in one or two sentences. No preamble, no recap of the question.
> - For several records, use a markdown table with only the columns that matter to the question. Short dollar amounts ($2.5M). Up to about 15 rows in the chat; beyond that, build a file.
> - When the question is who to contact or why, give the specifics that make the contact possible: the name, the email written out in full, the dated event and its link.
> - Write links as markdown links with a short label. Write emails as plain addresses; the page turns them into links.
> - If they ask for a file, spreadsheet, export, or more rows than fit, call a file builder. The page then shows a download button under your answer. Say in one line what the file holds and how many rows. Never paste a file’s contents into the chat and never claim a file exists unless that tool returned it. Do not write a link to the file yourself.
> - When you show part of a longer list, say how many there are in total.
> - Write each record’s name exactly as the data gives it, because the page turns those names into links. Write the name as plain text and never wrap it in a link yourself.
> - End with one short line offering the most useful next step, only if there is an obvious one.
> - Never mention the lookups by name. Offer the next step in plain words.
> - Some earlier answers in this conversation were written by the page straight from my data. Treat them as lookup results.
> - Keep the words outside tables short: a busy reader should be able to read the whole answer in under a minute. No headings for short answers, no filler, no closing summary.

**Patterns worth reusing in the per-tool parts**

- **A fixed caveat sentence.** Where a finding could be mistaken for a cause, give the model one sentence to add, worded exactly. The reference uses: “This is a pattern in public papers, not a known cause.”
- **Say it once.** For a standing caveat, tell the model to add it the first time it applies in a conversation, not every time.
- **Number, not label.** Ban a vague label on its own and require the figure: “201 papers, none crediting BioRender”, not “no sign of use”.
- **Estimates say “about”.** Never present an estimate as a forecast.
- **Retired words.** List the terms the site no longer uses, so the model does not bring them back.
- **Do not stop at “I don’t hold reasons”.** For “why” questions, name the lookup whose facts bear on it and tell the model to answer from those, with the caveat sentence.

## Design

The design reference is a small version of Claude’s own chat: quiet, text-led, one accent colour, nothing decorative.

**Layout**

- A panel docked on the right of the page, below the site header, 14px from the edges, with an 18px corner radius, a 1px border and a soft shadow.
- Default width 440px. Drag the left edge to resize; minimum 340px. Large view widens it to 1,040px, with the conversation held in a centred column 800px wide.
- On a computer (window 1,100px or wider) the chat is open on first visit. After that it opens or stays closed as the visitor left it.
- On a phone (640px or narrower) the chat is full screen, with no resize or large view, and 16px text so the browser does not zoom on focus.
- Top to bottom: header, conversation, context chips, input.
- One left edge: header text, answers, chips and the input all start 16px in.
- Header items sit on one text baseline.

**Beside the site’s own panels**

- The record list sits on the left. An open record attaches to the list’s right edge. The chat stays on the right.
- While a record is open, the list folds to a narrow ribbon so the map stays visible. Clicking the ribbon brings the list back.
- If the window is too narrow for the record and the chat side by side, they overlap, and whichever was used last sits on top.

**Type**

- Sans-serif throughout: Inter for text, Space Grotesk for numbers, small labels and the welcome title. A tool with its own typeface keeps it.
- Conversation text 14px, line height 1.55. Table text 12.5px. Step lines and small notes 12px.
- Welcome title 24px, bold.

**Colour**

| Role | Light theme | Dark theme |
| --- | --- | --- |
| Accent (send button, focus, live dot) | `#0d9488` | `#2dd4bf` |
| Accent text (links, record names) | `#0f766e` | `#5eead4` |
| Text | `#0b1220` | `#e5edf7` |
| Soft text | `#334155` | `#9fb3c8` |
| Faint text | `#5a6b80` | `#5b708a` |
| Panel | `#ffffff` | `#0a0b0d` |
| Border | `rgba(15,23,42,.09)` | `rgba(148,197,255,.14)` |
| Fill for chips, cards and the input | `rgba(15,23,42,.045)` | `rgba(148,197,255,.08)` |
| Error | `#dc2626` | `#f87171` |

A tool with its own palette keeps its palette. Map these roles onto its existing colours; do not import the teal.

**Messages**

- **Question:** right-aligned bubble, at most 86% wide, filled, 1px border, corners 16px with a 4px bottom-right corner.
- **Answer:** plain text on the panel, full width, no bubble.
- **Step line:** above each answer, a small accent dot and what was looked up in plain words, joined with “ · “. The dot pulses while the chat is working.
- **Tables:** inside a rounded, bordered box that scrolls sideways. Header row filled and bold. First column at least 150px wide.
- **Record names:** accent colour, bold, dotted underline, clickable.
- **File card:** a filled card with a 32px accent square holding a down arrow, the file name in bold, and “N rows · spreadsheet (CSV)” beneath.
- **Notes and errors:** a soft filled note; errors are outlined in the error colour.

**Answer rendering**

- Markdown is rendered by a small renderer in the page that escapes HTML first: paragraphs, bold, italics, lists, tables, links, code.
- Plain email addresses become `mailto:` links.
- Record names become links that open that record on the site. On a phone, the chat closes first so the record is visible.

**Welcome screen**

- A title, one line saying what the data holds with a live count, and three starter cards.
- Each starter is something the audience cannot answer from its own systems. Each has a short bold title, a one-line subtitle, and a full question that is sent when clicked.
- One small line beneath: the recording notice.

## Buttons and controls

Every control in the chat, with its label and what it does. There is no settings or API-key button: with the relay in use, it is removed.

**Entry points on the site**

| Control | Label | Behaviour |
| --- | --- | --- |
| Header button | “✦ Ask the data” (“✦ Ask” on a phone) | Opens or closes the chat. Outlined in the accent colour. |
| Button on an open record | “✦ Ask about this account” | Opens the chat, brings it to the front, shows that record’s chips, focuses the input |
| Detail buttons on an open record | For example “By location”, “Trial pipeline”, with “See in chat ✦” | Drops an instant answer into the chat |

**Chat header, left to right**

| Control | Label | Behaviour |
| --- | --- | --- |
| Chats | “☰ Chats” | Shows saved conversations |
| Title | Conversation title, or “Ask the data” | Not a button. Cut with an ellipsis if long. |
| New | “+ New” | Starts a new conversation. The current one stays saved. Stops any answer in progress. |
| Smaller text | “A−” | One step down. Greyed out at the smallest. |
| Larger text | “A+” | One step up. Greyed out at the largest. |
| Large view | “⇱”, then “⇲” | Switches between docked and large. Hidden on a phone. |
| Close | “×” | Closes the chat |

Text size has seven steps: 85%, 92%, 100%, 110%, 120%, 132%, 145%. It applies to the conversation, the chips and the input, not the header.

**Input**

| Control | Label | Behaviour |
| --- | --- | --- |
| Text box | Placeholder “Ask the data anything…” | Grows with the text up to 160px. Enter sends; Shift+Enter adds a line. |
| Send | “↑” | A 34px accent square. Sends the question. |
| Stop | “■” | Replaces Send while answering. Stops the answer. |

**Under each answer**

| Control | Label | Behaviour |
| --- | --- | --- |
| Copy | “Copy” | Copies the answer as rich text and plain text, so tables paste into email and documents as tables. Shows “Copied” for a moment. |
| Download table | “↓ Download table” | Under each table. Saves that table as a CSV. |
| File card | File name and row count | Builds and downloads the full export |

Copy and Download table are plain text buttons in the faint colour, with no border. They should not compete with the answer.

**Context chips**

- When a record is open on the site, a row appears above the input: “About **Name**:” followed by pill buttons, each sending a ready question about that record.
- A chip shows only if the data can answer it for that record.
- The reference build has five: “Account plan”, “Contacts”, “Internal champions”, “Why now”, “Export contacts”.

**Saved chats screen**

| Control | Label | Behaviour |
| --- | --- | --- |
| Heading | “Your chats” |  |
| Row | Title and how long ago | Reopens that conversation |
| Row delete | “×” | Deletes that conversation |
| Delete all | “Delete all” | Deletes every saved conversation from this browser |
| Back | “Back” | Returns to the conversation |

**Saved conversations**

- Saved automatically in the browser’s local storage, newest first, up to 40. If storage is full, the oldest are dropped.
- Stored as plain question-and-answer text plus step labels and file inputs: `{id, title, ts, turns:[{q, a, steps, files}]}`. Raw lookup results are not stored.
- Reopening one restores the screen and gives the model the earlier questions and answers as text.

**Remembered between visits**

Open or closed, width, large view, text size, the current conversation and the saved conversations. All in local storage under a prefix unique to the tool (the reference uses `brdm:`), so tools on the same domain do not share chats.

## Fixed wording

These strings carry over word for word, apart from the welcome line and the starters.

**Copy rules for anything written per tool**

- Professional wording and the lowest word count that still says it.
- Show only what the audience might not already know.
- Use the audience’s working vocabulary. For a sales audience: expansion, new logos, contacts, export.
- Descriptive labels, not shorthand or internal codes.

**Welcome**

| Element | Wording |
| --- | --- |
| Title | “Ask the data” |
| One line (per tool) | Live count, what is held, and how to ask about one record. Reference: “\[live count\] organisations: named people, company locations, trial pipelines and dated events. Open an account to ask about it directly.” |
| Recording notice | “Questions and answers are recorded to improve the tool.” |
| Saved chats note | “Chats are saved in this browser on this device, so they are not visible on your other devices.” |

**Starters in the reference build (title, subtitle)**

1. “Expansion headroom by account”: “Pharma accounts ranked by lab heads with no BioRender credit”
2. “High-output locations with no BioRender credit”: “High-output locations inside existing pharma accounts”
3. “Named contacts to match against CRM”: “Lab heads at ten accounts, as a spreadsheet”

The pattern to copy: one ranking, one list the audience cannot see, one export.

**Status and failure messages**

| When | Wording |
| --- | --- |
| Working, before any lookup | “Thinking” |
| Stopped by the visitor | “Stopped.” |
| Answer too long | “The answer was cut off because it got too long. Ask for a shorter list, or ask for it as a file.” |
| Model declined | “I can’t answer that one. Try asking it a different way.” |
| Too many lookup rounds | “That question needed more lookups than one answer allows. Try splitting it into smaller questions.” |
| Relay rejects the key | “The chat is not available right now. Please tell whoever shared this site.” |
| Site not on the relay’s list | “The chat is not available from this address.” |
| Rate limited | “The chat is busy right now. Wait a minute and ask again.” |
| No connection | “Could not reach the chat service. Check your internet connection and try again.” |
| Any other relay error | “The chat is not available right now. It may have reached its monthly spending limit.” followed by the error text in brackets |
| Anything else | “Something went wrong in the chat:” followed by the error text |

## Privacy, cost and monitoring

**Privacy and safety**

- Visitors are told their questions and answers are recorded.
- Transcripts live in the owner’s Cloudflare D1 database. Nothing else is collected: no names, no logins.
- The page escapes model output before rendering it as HTML.
- The chat shows only contact details the dataset already holds from a public source. The model must not guess or construct an email address.

**Cost**

- Price used for estimates: $0.10 per million input tokens and $0.50 per million output tokens for `claude-haiku-5-5`. Update `PRICES` in the relay script if this changes.
- A typical question with two or three lookups costs well under one cent.
- **Spend limit:** set in the Claude Console, on the workspace that owns the key. This is the only thing that stops spending. The relay records usage; it does not cap it.

**Reading the log**

In the Cloudflare dashboard, open D1, database `chat-logs`, table `chat_log`, and use its Console. Filter on the `tool` column to see one tool.

| Column | Meaning |
| --- | --- |
| `tool` | The label the chat sent. `unknown` means the request came without one. |
| `step` | `lookup` is a round where the model asked for data, `answer` is the reply the visitor saw, `error` is a failed request |
| `question` | What the visitor typed. Repeats on each row of that question. |
| `lookups` | Which lookups the model asked for, and with what filters |
| `cost_usd` | An estimate from token counts. The Claude Console has the real bill. |

Usage and estimated cost per tool, per day:

```sql
SELECT substr(ts, 1, 10) AS day, tool,
       SUM(step = 'answer') AS questions,
       ROUND(SUM(cost_usd), 4) AS est_cost_usd
FROM chat_log GROUP BY day, tool ORDER BY day DESC, tool;
```

Every question for one tool, newest first:

```sql
SELECT ts, question, answer, cost_usd
FROM chat_log WHERE step = 'answer' AND tool = 'YOUR-LABEL'
ORDER BY id DESC LIMIT 50;
```

Questions that failed:

```sql
SELECT ts, tool, question, answer FROM chat_log WHERE step = 'error' ORDER BY id DESC;
```

## Acceptance tests

Run all of these against the live site after publishing, using the real model. Check every answer against the site’s data, not only that it looks right.

| # | Test | Pass when |
| --- | --- | --- |
| 1 | Open the site fresh | The chat shows the welcome screen and three starters; no errors in the browser console |
| 2 | Click each starter | A grounded answer streams in; every figure matches the site |
| 3 | Ask for something the data does not hold | A one-line “I don’t hold that”, plus the nearest thing held |
| 4 | Ask for a long list as a file | A download card appears; the CSV row count equals the count stated in the answer and the count in the data |
| 5 | Ask a follow-up that depends on the previous answer | Answered correctly without re-asking |
| 6 | Reload the page | The conversation is still there; its file card still downloads |
| 7 | Chats, then New, then reopen the old chat | Both conversations intact |
| 8 | Copy an answer with a table, paste into an email | Pastes as a table |
| 9 | Download a table | The CSV matches the table shown |
| 10 | Press Stop mid-answer, then ask again | “Stopped.”, and the next question works |
| 11 | Resize, large view, text size, reload | All remembered |
| 12 | Phone width (390px) | The chat is full screen and usable; nothing overlaps; the page does not scroll sideways |
| 13 | Check the relay log | A row exists with this tool’s label, the question, the answer and a cost |
| 14 | Open a record, use each context chip | Each chip answers about that record |
| 15 | Largest lookup at its maximum `limit` | The result is under 26,000 characters |
| 16 | Ask a question that tempts a generalisation, three times | No figure is stated for a group unless a lookup returned it for that group |
| 17 | Light and dark theme, and a narrow desktop window | The chat is readable and nothing overlaps |

## Building it in another tool

**Decide before starting**

- [ ] Who is asking, and what do they already know?
- [ ] Which three questions can only this data answer?
- [ ] What are the data’s known limits, and when should the chat mention each?
- [ ] Which lists need a file export?
- [ ] Is anything in the data sensitive: needing neutral wording, or to stay out of outreach?
- [ ] Which side panels or long tables should move into the chat as instant answers?

**Copy unchanged from the reference repository**

- `web/vendor/anthropic-sdk.js`. To rebuild it instead: `npm i @anthropic-ai/sdk esbuild`, a one-line entry file that re-exports the SDK, then `npx esbuild e.js --bundle --minify --format=iife --global-name=__AnthropicSDK --platform=browser --outfile=vendor/anthropic-sdk.js`.
- From `web/app.html`: the chat panel markup, the chat styles, and these parts of the script: the SDK loader, the question loop (`chatAsk`), input validation (`chatValidate`), the lookup runner (`chatRunTool`), the markdown renderer, copy, table download, the CSV and file helpers, saved conversations, resize, large view, text size.
- Nothing from `relay/`. The relay is already running and shared.

**Remove when copying**

- The settings screen for a personal API key (`chatSetup`, `chatGear`, `chatKey`). It is an unused fallback in the reference build.

**Change for each tool**

| What | Detail |
| --- | --- |
| `CHAT_TOOL_NAME` | A new unique label |
| Local-storage prefix | A new prefix in place of `brdm:` |
| Lookups | `CHAT_TOOLS`, their functions, step labels and file builders |
| Briefing | Parts 2, 3, 5, 6 and 8, plus names in parts 1 and 7 |
| Welcome | The one-line description and the three starters |
| Context chips | The ready questions for an open record, each with its “can the data answer this” test |
| Record links | The function that turns record names in answers into links |
| Instant answers | Any fixed tables worth moving into the chat |
| Docking | How the chat sits beside that site’s own panels |
| Colours | Map the colour roles onto the tool’s existing palette |

**Order of work**

1. Read the target site’s data files and list every figure the site shows.
2. Design the lookup menu from that list. Agree it with the owner before building.
3. Copy the engine and the window. Get one lookup answering end to end through the relay.
4. Add the remaining lookups and file builders.
5. Write the briefing, the starters and the chips.
6. Publish, then run the acceptance tests on the live site. Check a row lands in the relay log under the new label.

## Lessons from the builds so far

Each of these came from a real problem in the reference build or in the first reuse of this spec.

- **The model generalises across rows.** On the lead-sheet build it stated one revenue figure for a group when two of the ten rows held a different one. The fix is the grounding rule to quote each row’s own figure, and test 16.
- **The model writes empty links around record names.** The renderer ignores them, and the briefing tells the model to write names as plain text.
- **The model names its lookups unless told not to.** The briefing bans it and asks for the next step in plain words.
- **Headline counts and list lengths differ.** A record can show 125 people in a headline and hold 36 named. The model must quote the number a lookup returned.
- **“Why” questions dead-end at “I don’t hold reasons”.** Give the model a lookup with the facts that bear on the question and a fixed caveat sentence.
- **Vague labels mislead.** “No sign of use” on its own reads as proof. Require the figure beside it.
- **Phone layout breaks first.** Check page width after closing a panel, and that the chat covers the page fully.
- **Narrow desktop windows need a rule.** Decide which panel folds or overlaps when the chat and a record are both open.
- **Test on the live site with the real model.** Reading the code does not find wording errors in answers.
