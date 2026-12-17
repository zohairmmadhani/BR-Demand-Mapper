/**
 * Chat relay for the Demand Signal Mapper ("Ask the data").
 *
 * A Cloudflare Worker that holds ONE Anthropic API key and passes chat
 * questions from the site to Anthropic, so visitors do not need a key of
 * their own. The key never reaches the browser.
 *
 * Anyone who can open the site can use the chat, so cap what the key can
 * spend in the Claude Console. The relay itself does not count spending.
 *
 * Settings (Cloudflare dashboard > your Worker > Settings > Variables and Secrets):
 *   ANTHROPIC_API_KEY  (Secret, required)  the Anthropic key that pays for the chat
 *   ACCESS_CODE        (Secret, optional)  if set, visitors must type this code into the chat
 *   ALLOWED_ORIGINS    (Text, optional)    comma-separated sites allowed to use the relay
 *   ALLOWED_MODELS     (Text, optional)    comma-separated model ids the relay will run
 */

const DEFAULT_ORIGINS = "https://zohairmmadhani.github.io";
const DEFAULT_MODELS = "claude-haiku-5-5";
const MAX_BODY_CHARS = 400000;    // per question, including the conversation so far
const MAX_OUTPUT_TOKENS = 16000;

const list = (value, fallback) =>
  (value || fallback).split(",").map((s) => s.trim()).filter(Boolean);

// Errors use Anthropic's own shape, so the chat shows them the same way.
function fail(status, type, message, cors) {
  return new Response(JSON.stringify({ type: "error", error: { type, message } }), {
    status,
    headers: { ...cors, "content-type": "application/json" },
  });
}

export default {
  async fetch(request, env) {
    const origins = list(env.ALLOWED_ORIGINS, DEFAULT_ORIGINS);
    const origin = request.headers.get("Origin") || "";
    const originOk = origins.includes(origin);
    const cors = {
      "Access-Control-Allow-Origin": originOk ? origin : origins[0],
      "Access-Control-Allow-Methods": "POST, OPTIONS",
      "Access-Control-Allow-Headers":
        request.headers.get("Access-Control-Request-Headers") ||
        "authorization, content-type, anthropic-version, anthropic-beta",
      "Access-Control-Max-Age": "86400",
      Vary: "Origin",
    };

    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });

    const url = new URL(request.url);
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

    // Pass the answer straight through, so it streams word by word.
    const out = { ...cors, "content-type": upstream.headers.get("content-type") || "application/json" };
    const requestId = upstream.headers.get("request-id");
    if (requestId) out["request-id"] = requestId;
    return new Response(upstream.body, { status: upstream.status, headers: out });
  },
};
