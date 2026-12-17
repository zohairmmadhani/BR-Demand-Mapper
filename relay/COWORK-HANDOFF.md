# Handoff: turn on usage and transcript logging for the chat relay

This file is a task for an assistant that can control a browser (for example
Claude Cowork). Give it this file together with `worker.js` from the same
folder. Everything happens in the Cloudflare dashboard, in a browser where the
owner is already signed in.

## What this achieves

The Cloudflare Worker `br-demand-mapper-chat` passes chat questions from the
owner's tools to Anthropic. After this task it will also:

1. Write one usage line per question to the Worker's logs: which tool, when,
   how many tokens, estimated cost.
2. Save every question and answer to a database table named `chat_log`.

## Rules

- Do not view, copy, change, or delete the secret named `ANTHROPIC_API_KEY`.
- Do not add a secret or variable named `ACCESS_CODE`.
- Do not change anything in the Cloudflare account other than what the steps name.
- `worker.js` must go in exactly as given, in full. Paste the file's contents.
  Do not retype it from memory, shorten it, or "tidy" it.
- Cloudflare renames menu items from time to time. If a label is slightly
  different, use the closest match. If a step cannot be done as described,
  stop and say which step and what the screen shows.

## Steps

### 1. Create the database

1. Go to https://dash.cloudflare.com and open **Storage & Databases**, then
   **D1 SQL Database**.
2. Click **Create Database**. Name it `chat-logs`. Leave the location on
   automatic. Create it.

Do not create any tables. The Worker creates its own table the first time it
is used.

### 2. Connect the database to the Worker

1. Open **Workers & Pages** and open the Worker named `br-demand-mapper-chat`.
2. Go to **Settings**, then **Bindings**, and click **Add binding**.
3. Choose **D1 database**.
4. Set the variable name to exactly `CHAT_DB` (capital letters, underscore).
5. Choose the database `chat-logs`, then save or deploy the change.

### 3. Replace the Worker's code

1. On the same Worker, click **Edit code**.
2. Select everything in the editor and delete it.
3. Paste the full contents of the attached `worker.js`.
4. Check that the first line is `/**` and the last line is `};`, and that the
   file contains the line `const VERSION = "3";`.
5. Click **Deploy**.

### 4. Turn on the Worker's logs

1. On the same Worker, go to **Settings**, then **Observability**.
2. Turn on **Workers Logs** if it is off, and save or deploy.

### 5. Check the setup

Open this address in a new tab:

    https://br-demand-mapper-chat.zohairmmadhani.workers.dev/health

It should show all of the following. If any value differs, report which one.

- `"version": "3"`
- `"api_key_set": true`
- `"access_code_set": false`
- `"transcript_database_bound": true`

### 6. Check that a real question is recorded

1. Open https://zohairmmadhani.github.io/BR-Demand-Mapper/ in a new tab.
2. Click **Ask the data** in the top bar.
3. If the chat shows a settings screen with something already typed in the
   box, click **Remove from this device**, then **Save**, so the question goes
   through the relay.
4. Ask: `Which countries have the most Hot accounts?` and wait for the answer.
5. Back in Cloudflare, open the `chat-logs` database, open its **Console**,
   and run:

       SELECT ts, tool, step, question, substr(answer, 1, 80) AS answer, cost_usd
       FROM chat_log ORDER BY id DESC LIMIT 5;

6. There should be at least two rows with `tool` = `br-demand-mapper`: one
   with `step` = `lookup` and one with `step` = `answer`.

### 7. Report back

Say which steps succeeded, what `/health` showed, and how many rows the query
in step 6 returned. Do not include any secret values.

---

## For the owner: reading the logs afterwards

Open the `chat-logs` database in Cloudflare and use its **Console**.

Every question, newest first:

    SELECT ts, tool, question, answer, cost_usd
    FROM chat_log WHERE step = 'answer' ORDER BY id DESC LIMIT 50;

Usage and estimated cost per tool, per day:

    SELECT substr(ts, 1, 10) AS day, tool,
           SUM(step = 'answer') AS questions,
           ROUND(SUM(cost_usd), 4) AS est_cost_usd
    FROM chat_log GROUP BY day, tool ORDER BY day DESC, tool;

One whole conversation, in order (take the `conversation` value from any row):

    SELECT ts, step, question, lookups, answer
    FROM chat_log WHERE conversation = 'PASTE-ID-HERE' ORDER BY id;

Questions that failed:

    SELECT ts, tool, question, answer FROM chat_log WHERE step = 'error' ORDER BY id DESC;

What the columns mean:

- `tool`: the label the chat sent, for example `br-demand-mapper`. `unknown`
  means the request came without a label.
- `step`: `lookup` is a round where Claude asked the page for data, `answer`
  is the reply the visitor saw, `error` is a failed request. One question
  usually produces one or two `lookup` rows and then one `answer` row.
- `question`: what the visitor typed. It repeats on each row of that question.
- `lookups`: which lookups Claude asked for, and with what filters.
- `cost_usd`: an estimate worked out from token counts and the price list at
  the top of `worker.js`. The Claude Console has the real bill.

The Worker's own logs (Worker > **Logs**) hold the usage lines without any
question text. Cloudflare keeps those for a limited time. The database keeps
its rows until you delete them.

## For the owner: adding the chat to another tool

- Hosted under `zohairmmadhani.github.io`: nothing changes in Cloudflare.
  In that tool's chat code, set `CHAT_TOOL_NAME` to a short label of its own
  (lowercase letters, digits, hyphens) and `CHAT_RELAY_URL` to the same
  Worker address.
- Hosted anywhere else: also add its address to the Worker's
  `ALLOWED_ORIGINS` text variable, separated from the others by a comma.
