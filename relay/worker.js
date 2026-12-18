/**
 * Chat relay for the "Ask the data" chat windows.
 *
 * A Cloudflare Worker that holds ONE Anthropic API key and passes chat
 * questions from your sites to Anthropic, so visitors do not need a key of
 * their own. The key never reaches the browser. Several tools can share it:
 * each one sends a short label so its usage can be told apart.
 *
 * Anyone who can open one of the sites can use the chat, so cap what the key
 * can spend in the Claude Console. The relay records usage but does not stop
 * spending.
 *
 * Settings (Cloudflare dashboard > your Worker > Settings):
 *   ANTHROPIC_API_KEY  (Secret, required)  the Anthropic key that pays for the chat
 *   ACCESS_CODE        (Secret, optional)  if set, visitors must type this code into the chat
 *   ALLOWED_ORIGINS    (Text, optional)    comma-separated sites allowed to use the relay
 *   ALLOWED_MODELS     (Text, optional)    comma-separated model ids the relay will run
 *   CHAT_DB            (D1 database binding, optional)  if bound, every question and
 *                      answer is saved to a table named chat_log in that database
 *
 * What gets recorded:
 *   - Always: one line per request in the Worker's logs (tool, time, tokens,
 *     estimated cost). No question or answer text.
 *   - Only when CHAT_DB is bound: the question, the lookups Claude asked for,
 *     and the answer text, one row per request, in chat_log.
 *
 * Open <worker address>/health in a browser to check how the relay is set up.
 */

const VERSION = "3";
const DEFAULT_ORIGINS = "https://zohairmmadhani.github.io";
const DEFAULT_MODELS = "claude-haiku-5-5";
const MAX_BODY_CHARS = 400000;    // per question, including the conversation so far
const MAX_OUTPUT_TOKENS = 16000;

// US dollars per million tokens: [input, output]. Used only for the cost
// estimate in the logs. Update it if prices change or you allow more models.
const PRICES = { "claude-haiku-5-5": [0.1, 0.5] };

const TABLE_SQL =
  "CREATE TABLE IF NOT EXISTS chat_log (" +
  "id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, tool TEXT NOT NULL, conversation TEXT, " +
  "step TEXT, question TEXT, lookups TEXT, answer TEXT, model TEXT, status INTEGER, stop_reason TEXT, " +
  "input_tokens INTEGER, output_tokens INTEGER, cost_usd REAL)";
let tableReady = false;

const list = (value, fallback) =>
  (value || fallback).split(",").map((s) => s.trim()).filter(Boolean);
const clip = (text, max) => (text && text.length > max ? text.slice(0, max) + " …[cut]" : text || "");
// Labels come from the browser, so keep only a short, plain form of them.
const label = (value, fallback) =>
  (value || "").toLowerCase().replace(/[^a-z0-9_-]/g, "").slice(0, 40) || fallback;

// Errors use Anthropic's own shape, so the chat shows them the same way.
function fail(status, type, message, cors) {
  return new Response(JSON.stringify({ type: "error", error: { type, message } }), {
    status,
    headers: { ...cors, "content-type": "application/json" },
  });
}

// The text of the latest question the visitor typed (not lookup results).
function latestQuestion(messages) {
  for (let n = (messages || []).length - 1; n >= 0; n--) {
    const m = messages[n];
    if (!m || m.role !== "user") continue;
    if (typeof m.content === "string") return m.content;
    if (Array.isArray(m.content)) {
      const text = m.content.filter((b) => b && b.type === "text").map((b) => b.text).join("\n");
      if (text) return text;
    }
  }
  return "";
}

// Reads Anthropic's reply (streamed or not) and pulls out what gets recorded.
async function readReply(stream, contentType) {
  const out = { answer: "", lookups: [], stop_reason: null, input_tokens: 0, output_tokens: 0, cache_write: 0, cache_read: 0, error: "" };
  const usage = (u) => {
    if (!u) return;
    if (u.input_tokens != null) out.input_tokens = u.input_tokens;
    if (u.output_tokens != null) out.output_tokens = u.output_tokens;
    if (u.cache_creation_input_tokens != null) out.cache_write = u.cache_creation_input_tokens;
    if (u.cache_read_input_tokens != null) out.cache_read = u.cache_read_input_tokens;
  };
  const text = await new Response(stream).text();
  if (!/event-stream/.test(contentType || "")) {
    try {
      const j = JSON.parse(text);
      if (j.type === "error") out.error = (j.error && j.error.message) || "error";
      usage(j.usage);
      out.stop_reason = j.stop_reason || null;
      for (const b of j.content || []) {
        if (b.type === "text") out.answer += b.text;
        if (b.type === "tool_use") out.lookups.push({ name: b.name, input: b.input });
      }
    } catch {
      out.error = clip(text, 300);
    }
    return out;
  }
  const open = {};   // lookups still being streamed, by block index
  for (const line of text.split("\n")) {
    if (!line.startsWith("data:")) continue;
    let e;
    try { e = JSON.parse(line.slice(5)); } catch { continue; }
    if (e.type === "message_start") usage(e.message && e.message.usage);
    else if (e.type === "content_block_start" && e.content_block && e.content_block.type === "tool_use") {
      open[e.index] = { name: e.content_block.name, json: "" };
    } else if (e.type === "content_block_delta" && e.delta) {
      if (e.delta.type === "text_delta") out.answer += e.delta.text;
      else if (e.delta.type === "input_json_delta" && open[e.index]) open[e.index].json += e.delta.partial_json;
    } else if (e.type === "content_block_stop" && open[e.index]) {
      let input = open[e.index].json;
      try { input = JSON.parse(input || "{}"); } catch { /* keep the raw text */ }
      out.lookups.push({ name: open[e.index].name, input });
      delete open[e.index];
    } else if (e.type === "message_delta") {
      if (e.delta && e.delta.stop_reason) out.stop_reason = e.delta.stop_reason;
      usage(e.usage);
    } else if (e.type === "error") out.error = (e.error && e.error.message) || "error";
  }
  return out;
}

// Writes the log line and, when a database is bound, the transcript row.
// Runs after the answer has been sent, and never lets a logging problem reach the visitor.
async function record(env, info, replyStream, contentType) {
  try {
    const r = await readReply(replyStream, contentType);
    const price = PRICES[info.model];
    const cost = price
      ? ((r.input_tokens + r.cache_write * 1.25 + r.cache_read * 0.1) * price[0] + r.output_tokens * price[1]) / 1e6
      : null;
    const row = {
      ts: new Date().toISOString(),
      tool: info.tool,
      conversation: info.conversation,
      step: r.error ? "error" : r.lookups.length ? "lookup" : "answer",
      model: info.model,
      status: info.status,
      stop_reason: r.stop_reason,
      input_tokens: r.input_tokens + r.cache_write + r.cache_read,
      output_tokens: r.output_tokens,
      cost_usd: cost == null ? null : Math.round(cost * 1e6) / 1e6,
    };
    console.log(JSON.stringify({ chat_usage: row }));
    if (!env.CHAT_DB) return;
    if (!tableReady) { await env.CHAT_DB.prepare(TABLE_SQL).run(); tableReady = true; }
    await env.CHAT_DB.prepare(
      "INSERT INTO chat_log (ts, tool, conversation, step, question, lookups, answer, model, status, stop_reason, input_tokens, output_tokens, cost_usd) " +
      "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
    ).bind(
      row.ts, row.tool, row.conversation, row.step, clip(info.question, 4000),
      r.lookups.length ? clip(JSON.stringify(r.lookups), 4000) : null,
      clip(r.error ? "ERROR: " + r.error : r.answer, 20000),
      row.model, row.status, row.stop_reason, row.input_tokens, row.output_tokens, row.cost_usd
    ).run();
  } catch (err) {
    console.log(JSON.stringify({ chat_log_failed: String((err && err.message) || err) }));
  }
}

export default {
  async fetch(request, env, ctx) {
    const origins = list(env.ALLOWED_ORIGINS, DEFAULT_ORIGINS);
    const origin = request.headers.get("Origin") || "";
    const originOk = origins.includes(origin);
    const cors = {
      "Access-Control-Allow-Origin": originOk ? origin : origins[0],
      "Access-Control-Allow-Methods": "POST, OPTIONS",
      "Access-Control-Allow-Headers":
        request.headers.get("Access-Control-Request-Headers") ||
        "authorization, content-type, anthropic-version, anthropic-beta, x-chat-tool, x-chat-conversation",
      "Access-Control-Max-Age": "86400",
      Vary: "Origin",
    };

    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });

    const url = new URL(request.url);
    // A setup check that shows no secrets: which settings are present, and whether logging is on.
    if (request.method === "GET" && url.pathname === "/health") {
      return new Response(JSON.stringify({
        ok: true, version: VERSION,
        api_key_set: !!env.ANTHROPIC_API_KEY, access_code_set: !!env.ACCESS_CODE,
        transcript_database_bound: !!env.CHAT_DB,
        allowed_origins: origins, allowed_models: list(env.ALLOWED_MODELS, DEFAULT_MODELS),
      }, null, 2), { headers: { "content-type": "application/json" } });
    }
    if (request.method !== "POST" || url.pathname !== "/v1/messages") {
      return fail(404, "not_found_error", "This relay only handles chat questions.", cors);
    }
    if (!originOk) {
      return fail(403, "permission_error", "This site is not allowed to use the relay.", cors);
    }
    if (!env.ANTHROPIC_API_KEY) {
      return fail(500, "api_error", "The relay is missing its ANTHROPIC_API_KEY setting.", cors);
    }

    // Only when an ACCESS_CODE is set: the chat sends the code where an API key would normally go.
    if (env.ACCESS_CODE) {
      const sent = (request.headers.get("Authorization") || "").replace(/^Bearer\s+/i, "");
      if (sent !== env.ACCESS_CODE) {
        return fail(401, "authentication_error", "This chat needs an access code.", cors);
      }
    }

    const text = await request.text();
    if (text.length > MAX_BODY_CHARS) {
      return fail(413, "request_too_large", "This conversation has grown too long for the relay. Start a new chat.", cors);
    }
    let body;
    try {
      body = JSON.parse(text);
    } catch {
      return fail(400, "invalid_request_error", "The request was not valid JSON.", cors);
    }
    if (!body || typeof body !== "object" || !list(env.ALLOWED_MODELS, DEFAULT_MODELS).includes(body.model)) {
      return fail(400, "invalid_request_error", "The relay does not allow that model.", cors);
    }
    if (typeof body.max_tokens !== "number" || body.max_tokens > MAX_OUTPUT_TOKENS) {
      body.max_tokens = MAX_OUTPUT_TOKENS;
    }

    const headers = {
      "content-type": "application/json",
      "x-api-key": env.ANTHROPIC_API_KEY,
      "anthropic-version": request.headers.get("anthropic-version") || "2023-06-01",
    };
    const beta = request.headers.get("anthropic-beta");
    if (beta) headers["anthropic-beta"] = beta;

    const upstream = await fetch("https://api.anthropic.com/v1/messages" + url.search, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
    });

    // Pass the answer straight through, so it streams word by word. A second
    // copy of the stream is read in the background for the logs.
    const contentType = upstream.headers.get("content-type") || "application/json";
    const out = { ...cors, "content-type": contentType };
    const requestId = upstream.headers.get("request-id");
    if (requestId) out["request-id"] = requestId;
    if (!upstream.body) return new Response(null, { status: upstream.status, headers: out });

    const [toVisitor, toLog] = upstream.body.tee();
    const info = {
      tool: label(request.headers.get("x-chat-tool"), "unknown"),
      conversation: label(request.headers.get("x-chat-conversation"), null),
      model: body.model,
      status: upstream.status,
      question: latestQuestion(body.messages),
    };
    const logging = record(env, info, toLog, contentType);
    if (ctx && ctx.waitUntil) ctx.waitUntil(logging);
    return new Response(toVisitor, { status: upstream.status, headers: out });
  },
};
