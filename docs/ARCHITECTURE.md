# Architecture

How Invincible is put together, how a request flows through it, and the
non-obvious algorithms (context trimming, cooldowns, config resolution).

---

## 1. Module map

```
invincible/
├── main.py                     FastAPI app, lifespan, auth wiring, /health, HEAD /
├── cli.py                      Click CLI (setup / start / login / doctor / dev-db / db / oauth / secret / api-key / users)
├── providers.yaml              Static provider config (packaged test fixture)
├── templates/                  Jinja2 UI (public landing + docs site, login/register/account/device pages + dashboard)
├── migrations/                 Packaged Alembic environment (0001 baseline … 0019 background_tasks)
├── endpoints/
│   ├── auth.py                 require_auth: per-user inv_ API-key Principal resolution for /v1/* (fail closed)
│   ├── accounts.py             Phase 3: /auth/*, /projects, /api-keys, /sessions,
│   │                           device pairing, GitHub login, password set/change
│   │                           via /auth/password (session-cookie realm)
│   ├── dashboard.py            Phase 5: /dashboard* views (overview, sessions,
│   │                           detail, tasks, memory, usage, settings, workflows) plus the
│   │                           /memories and /usage JSON siblings — all behind
│   │                           require_user_session (cookies only; inv_* keys,
│   │                           MCP bearers excluded by construction)
│   ├── openai_compat.py        POST /v1/chat/completions, GET /v1/models
│   │                           (thin wrapper over core/chat_service.py)
│   ├── anthropic_compat.py     POST /v1/messages (Anthropic protocol)
│   ├── responses_compat.py     POST /v1/responses (OpenAI Responses protocol for Codex CLI)
│   ├── byok.py                 Per-user provider-credential management
│   │                           (/providers/mine connect/test/order/routing)
│   ├── chat.py                 Dashboard webchat (/dashboard/chat*, cookie
│   │                           realm only): page + new-chat + models JSON +
│   │                           SSE stream (plan/manual/auto agent modes) +
│   │                           approval endpoint for manual mode
│   ├── tasks.py                POST /dashboard/background-tasks: start a plan /
│   │                           manual / opt-in-auto background agent task
│   │                           (cookie realm only; per-user running cap,
│   │                           no-provider 400, auto needs the env switch
│   │                           and acknowledge_auto)
│   ├── mcp.py                  POST /mcp (JSON-RPC 2.0 dispatch, Bearer resource server)
│   ├── oauth.py                Built-in OAuth 2.1 + PKCE authorization server
│   │                           (/.well-known/oauth-*, /oauth/register|authorize|token|revoke;
│   │                           self-service consent since Phase 2)
│   ├── agents.py               Phase 10 agent surface: POST /agent/poll + /agent/result
│   │                           + POST /agent/handoff (B2 phone→PC, fire-and-forget)
│   │                           (inv_ key realm), GET /agent/machines + /agent/whoami
│   │                           (inv_ key realm, read-only), GET /agent/status (session realm)
│   ├── graph.py                GET /api/v1/sessions/{id}/graph (continuity projection, owner-scoped)
│   └── docs.py                 Public docs site: GET /docs + /docs/{slug}
│                               (allowlisted curated guides, live MCP tool
│                               tables, request-derived host snippets,
│                               server-injected heading anchors + the
│                               search-index payload behind ⌘K)
├── models/
│   ├── anthropic.py            Pydantic request model (ignores unknown fields)
│   └── responses.py            OpenAI Responses request model
├── agent/                      Harness agent — runs on the USER's machine (`invincible harness connect`)
│   ├── runner.py               pairing config + WS-first loop (poll fallback) + local denylist re-check
│   └── sandbox.py              home-confined path scoping + credential-file denylist
├── compat/
│   ├── common.py               Protocol-neutral internal-message helpers
│   └── anthropic.py            Pure Anthropic translators + SSE streaming
└── core/
    ├── router.py               Provider loading, failover, trimming, timeouts
    ├── provider_health.py      Per-provider failure counts + cooldowns
    ├── settings.py             Typed live-read accessors for every INVINCIBLE_* variable
    ├── principal.py            Authenticated Principal model (api_key | session)
    ├── identity.py             Phase 1: argon2id primitives, API-key lifecycle, audit log
    ├── accounts.py             Phase 3: UserService/SessionManager/ProjectService/
    │                           DeviceCodeStore/IdentityStore/GitHubOAuth;
    │                           password set/change carries the session_version bump
    ├── db.py                   Engine factory + schema metadata + local-owner bootstrap
    ├── session_store.py        Conversation memory on PostgreSQL (sessions/turns/messages)
    ├── oauth_store.py          OAuth store on PostgreSQL (clients, codes, hashed tokens)
    ├── memory.py               Scoped memory writes (memories table; explicit
    │                           "remember this" triggers + deterministic extractor)
    ├── retrieval.py            Lexical memory retrieval (FTS x recency x kind
    │                           x confidence; AND→OR query fallback)
    ├── context_builder.py      One unified token budget for memory + continuity
    │                           injections (Phase 4)
    ├── chat_service.py         Shared chat pipeline behind POST
    │                           /v1/chat/completions AND the dashboard webchat:
    │                           prepare (history + injections + pairing repair),
    │                           non-streaming route + streaming open, persistence
    ├── webchat_agent.py        Agentic loop over the chat pipeline (plan /
    │                           manual / auto modes): mode tool schemas, the
    │                           tool-call iteration, staged approvals via
    │                           ApprovalWaiter, agent-or-local execution
    ├── background_tasks.py     Server-side background tasks (plan / manual /
    │                           opt-in auto): per-user registry
    │                           (MAX_RUNNING_PER_USER), workflow events,
    │                           wall-clock timeout, cancellation cleanup —
    │                           uses the same prepare_chat + run_agent_turn
    │                           pipeline and the single router failover loop;
    │                           auto passes unattended=True so mutations run
    │                           only through execute_staged(require_executor=True);
    │                           closes the durable task record on every
    │                           terminal path
    ├── task_checkpoints.py     Durable per-tool-call checkpoints for background
    │                           tasks (tool, call id, args digest, result
    │                           size; metadata only) — progress tracking,
    │                           never a replay
    ├── task_records.py         Durable metadata-only background-task records
    │                           (owner, mode, nullable session link, status,
    │                           timestamps): start insert, terminal close,
    │                           owner-scoped reads, startup sweep
    ├── compression.py          Send-time message compression (tool-result
    │                           truncation + blank-run collapse)
    ├── tool_compression.py     Send-time tool-schema compression (description
    │                           caps + JSON-Schema noise stripping, LRU-cached)
    ├── relay.py                Context relay: digest old turns into one system
    │                           message above the kept tail
    ├── run_store.py            Provider-run records incl. token accounting (runs table)
    ├── projection.py           Shared session/run/task-state projection builder —
    │                           one engine under the graph endpoint AND the
    │                           dashboard session-detail view (Phase 5B extraction)
    ├── memory_projection.py    Memory-graph projection (Level 1: derived
    │                           relationships only) + deterministic radial
    │                           layout — the payload under /memories/graph
    │                           and the dashboard memory-graph page
    ├── continuity.py           Task-state/checkpoint engine + continuation brief
    │                           + reactive failover checkpoints (Phase 4)
    ├── tool_executor.py        MCP tool execution + denylists + approval
    ├── agent_registry.py       Per-user agent queues/futures (in-memory; long-poll
    │                           + WS relay transports since harness H1;
    │                           B2 adds a per-user handoff queue, F22 a
    │                           latest-wins voice-state slot, same keying)
    ├── harness_events.py       Harness event contract (H0)
    ├── harness_bus.py          In-memory harness event bus: emit/subscribe/history (H0)
    ├── harness_policy.py       Unified pre-execution policy gate (H2; no new patterns)
    ├── harness_runtime.py      Durable agent-loop spine: policy → emit → execute (H2)
    │                           + context hydration/compaction (H3)
    ├── harness_router.py       Agent defs (name + registry-derived tool subset)
    │                           + lateral handoff interception (H4; not on /mcp).
    │                           Prompts live in webchat_agent.MODE_SYSTEM_PROMPTS
    │                           (Step 5 merged the duplicate harness overlays away)
    ├── harness_supervisor.py   REMOVED in Step 5 (was plan → parallel
    │                           sub-agents → fan-in → synthesize; never wired
    │                           into a live caller) — revisit Step 8
    ├── harness_approvals.py    Durable suspend/resume approvals over pending_actions (H5)
    ├── workflow_store.py       Read-only per-account workflow timelines for
    │                           the dashboard (H6c)
    ├── tool_dispatch.py      Shared tool-execution primitives (machine/agent
    │                           reads, staged mutating calls, MCP-parity data
    │                           tools) for the main agent loop and the explore
    │                           sub-agent (Step 8; moved verbatim out of
    │                           webchat_agent to break the import cycle)
    ├── harness_explore.py    Read-only explore sub-agent (Step 8): bounded
    │                           search loop with its own context (own cap,
    │                           300-word summary) driven through the single
    │                           router loop; main loop delegates after 4
    │                           consecutive reads, falls back on failure
    ├── credential_store.py     BYOK credential persistence (ciphertext at rest)
    ├── credential_crypto.py    Fernet primitives + the INVINCIBLE_CREDENTIAL_KEY gate
    ├── user_settings_store.py  Per-user settings (routing mode/order, overrides)
    ├── provider_catalog.py     Operator-supplied provider constants (never user input)
    ├── selection.py            Pure auto/pinned/chain attempt ordering
    ├── trimming.py             Token estimation, turn grouping, and per-provider trim
    ├── config.py               providers.yaml schema validation/loading
    └── url_safety.py           SSRF guards for user-supplied provider URLs
```

Packaging (`pyproject.toml`):

- `providers.yaml` ships as **package data** and is loaded via
  `importlib.resources` (`invincible/core/router.py::load_providers_config`),
  so config resolution is identical from a checkout, editable install, or
  wheel. There is no repository-root fallback copy.
- Two console scripts, `invincible` and `inv`, both point at
  `invincible.cli:cli`.
- `python-dotenv` loads `.env` at import time in `main.py`.

---

## 2. Process lifecycle (`main.py`)

```
import main  →  load_dotenv()  →  build FastAPI app (title "Invincible")
                     │
        startup (lifespan)     │
        url = INVINCIBLE_DB_URL (required; missing → error pointing at
                                 `invincible dev-db`)
        engine = make_engine(url)
        create_all_from_metadata(engine)   (dev bootstrap from core.db metadata)
        warn_if_schema_stale(engine)       (LOUD warning if alembic_version is
                                            absent or ≠ head — never auto-migrates;
                                            `invincible db upgrade` is explicit)
        Router()  (bare constructor — BYOK-only; every real request
                  arrives with per-user credentials) + runs recorder +
                  failover_hook (both bound after construction; the hook
                  points at ContinuityEngine.reactive_checkpoint)
        OAuthStore(engine)  MemoryStore(engine)  RetrievalService(engine)
        RunStore(engine)    SessionStore(engine)
        ContinuityEngine(engine, runs=RunStore)
        PendingActionStore(); attach_engine(engine) only when
                INVINCIBLE_PERSIST_PENDING_ACTIONS is set (opt-in persistence)
        ApprovalStore(engine); purge_all_suspended()
                (orphaned background approvals from the previous process)
        TaskRecordStore(engine); mark_running_interrupted()
                (stale `running` task rows become `interrupted` BEFORE
                 serving; terminal rows are untouched)
                     │
        serving               app.include_router(openai_router, deps=[require_auth])
                              app.include_router(anthropic_router, deps=[require_auth])
                              app.include_router(responses_router, deps=[require_auth])
                              app.include_router(byok_router)  (cookie realm)
                              app.include_router(mcp_router, deps=[require_mcp_auth])
                              app.include_router(accounts_router)   (cookie realm)
                              app.include_router(dashboard_router)  (cookie realm, Phase 5)
                              app.include_router(chat_router)       (cookie realm)
                              app.include_router(tasks_router)      (cookie realm)
                              app.include_router(oauth_router)      (no dep — own auth)
                              app.include_router(graph_router)      (inv_ key, owner-scoped)
                     │
         shutdown (lifespan)   await app.state.background_tasks.shutdown()
                                                              (cancel tasks;
                                                               runners close records `interrupted`; last workflow events)
                               await router.close()  (httpx client)
                               await continuity.close() / runs.close()
                               await retrieval.close() / memory.close()
                               await oauth_store.close()
                              await pending.flush_persisted()  (drain staged-action writes)
                              await harness_bus.flush_persisted()  (drain workflow events)
                              await engine.dispose()           (lifespan owns the engine)
```

One `httpx.AsyncClient` lives inside the `Router` and is shared by all chat
requests. All stores share **one async engine** built in the lifespan from
`INVINCIBLE_DB_URL` — there is no per-store connection and no shared SQLite
handle. Every store write is its own transaction: concurrent session
appends serialize on `SELECT … FOR UPDATE` of the session row, and JSONB
columns are bound as native objects (never pre-encoded). Schema truth is
`core/db.py`'s `metadata`; the packaged Alembic environment tracks it via
`alembic_version` (`invincible db upgrade`, verified by `doctor`). The
continuity engine renders a continuation brief (canonical task state +
checkpoints + interruption notice from runs) into every outgoing chat
prompt, and exposes the same state to MCP tools (`task_state_set/get`,
`checkpoint_create`) — one canonical store for LLMs and tools alike.

The browser realm (`/auth/*`, `/projects`, `/api-keys`, the full Phase 5
dashboard) resolves its own Principal kind (`session`): an HMAC-signed
cookie payload `v2.<uid>.<session_version>.<expiry>` whose signature and
expiry the engine-free `SessionManager` checks, then reconciled against
the live `users` row — including the per-user `session_version` column
added by migration `0006`. Every password write (`set_password` /
`change_password`) bumps that version inside its own UPDATE statement,
so any cookie minted earlier fails resolution exactly like a forged or
expired token: credential rotation retires other browsers immediately,
while the acting client is re-issued a fresh cookie by the endpoint.
No window exists where a new hash coexists with old-version sessions.

---

## 3. Chat request flow

```
client
  │  POST /v1/chat/completions  (Authorization: Bearer …)
  ▼
main.py::require_auth           401 if key set and header wrong/missing
  ▼
openai_compat::chat_completions
   │  1. stream:true → 400
   │  2. session_id = X-Session-Id or "default"
   │  3. history = session_store.load(session_id)
   │  4. injections = context_builder.build_context_messages(...)
   │     (retrieved memories + continuity brief under one budget — §4a)
   │  5. full = history + injections + body.messages
  ▼
router.route_request(full, model=body.model)   # model = soft alias hint (Phase 6)
  │  for provider in providers (sorted by tier, ascending):
  │     skip if health_tracker.is_available(provider) is False   (cooldown/disabled)
  │     skip if os.getenv(api_key_env) is missing
  │     trimmed = trim_messages(full, provider.max_context)
  │     POST {base_url}{chat_path or /chat/completions}  (timeout=resolve_timeout(provider))
  │       429/5xx        → record_failure → continue
  │       401/403        → disable        → continue
  │       other 4xx      → raise UpstreamClientError(status, body)  [abort]
  │       httpx.RequestError → record_failure → continue
  │       2xx            → record_success → return body
  │  exhausted          → raise Exception("All providers failed or are in cooldown.")
  ▼
openai_compat
  │  choices[0].message exists → session_store.save(session_id, full + [message])
  │  UpstreamClientError → forward (status, body)
  │  any other Exception → 503 gateway_error
  ▼
client
```

### Dashboard webchat reuses the same pipeline

`POST /v1/chat/completions` is a thin wrapper over `core/chat_service.py`
(`prepare_chat` + `run_nonstreaming` / `open_stream`); the dashboard
webchat (`endpoints/chat.py`, cookie realm only) calls the same functions,
so both surfaces persist identical history and read each other's threads:

```
browser
  │  GET /dashboard/chat[?session=]      page: sidebar (≤30 dashboard-created
  │                                      web-* sessions only - API-client
  │                                      threads stay out; titles derived
  │                                      from each first user message)
  │                                      + BYOK model picker + history
  │  POST /dashboard/chat/new            fresh web-<hex> id, 303 back to ?session=
  │  GET /dashboard/chat/models         candidate model ids (empty = link
  │                                      /dashboard/providers empty state)
  │  POST /dashboard/chat/stream        {session_id, message, model?} →
  │                                      text/event-stream (fetch + reader;
  │                                      EventSource cannot POST)
  ▼
chat_service.prepare_chat([user turn])   same injections (never persisted),
                                         same pairing repair, same 400s
  ▼
router.stream_open_detailed              THE single failover loop (§3)
  ▼
webchat events: token* → done | error    token deltas as text; done carries
                                         the server-escaped final bubble +
                                         provider/model/attempts; error carries
                                         the API-semantics message only
                                         (never tracebacks)
```

Agent modes (v2): the stream request carries `mode` (default `manual`).
`plan` offers 17 tools - the read-only machine and data tools plus the
`todo` step list, so the model cannot mutate the machine; `manual` offers
all 31 webchat registry tools, with every mutating tool pausing for a browser
approval (`approval` event with a single-use token, resolved via
`POST /dashboard/chat/approve`, awaited up to 300s); `auto` runs all
tools immediately. Execution mirrors `/mcp`: agent-routed with
`INVINCIBLE_AGENT_ROUTING=1` (offline agent is a plain tool error), else
local on the server host. The loop reuses the single router loop per
iteration (cap 25, then a no-tools closing call)
and persists the whole turn (user + tool_calls + tool results + final
text) in one append, so follow-up turns replay paired. Turns created
over `/v1/*` that carry tool payloads are skipped by the template
(their text still routes).

`environment_note()` appends OS/shell facts plus per-mode guidance after
the static prompt, with manual/auto adding the lean-turn computer-use
ladder, 3+ deterministic-step batching through one `execute_bash` script,
cold-app waits through `open_app`'s launch wait or `look_at_screen`'s
readiness wait, and a single final verification look, while plan
mode stays read-only.

Reply shape is mode-aware (F27): plan returns a detailed step-by-step
plan, while manual/auto return an outcome-first brief reply that skips
play-by-play and restatement. Every mode keeps `file:line` evidence and
must never trim warnings, errors, denials, or failed verification for
brevity. The browser speech path cleans markdown, fenced code, and URLs
before TTS; the text bubble remains the verbatim source of truth.

---

## 3a. Anthropic request flow (`/v1/messages`)

A pure compatibility layer over the same Router. The Router never knows the
client was Anthropic — it only ever receives the internal message model.

```
Claude Code
  │  HEAD /  → 200                       (base-URL probe)
  │  POST /v1/messages?beta=true
  │  anthropic-version / anthropic-beta headers (accepted, ignored)
  ▼
endpoints/auth::require_auth              inv_* API key only (fail closed):
                                          resolves to that key's user + project
  ▼
anthropic_compat::anthropic_messages
  │  1. anthropic_to_internal(messages, system) → internal model
  │       system            → flattened to text, leading {role: system}
  │       text blocks       → text concatenated
  │       tool_use          → OpenAI tool_calls entry (id preserved)
  │       tool_result       → {role: "tool"} message (tool_use_id preserved)
  │       image / unknown   → skipped
  │  2. session_id = X-Session-Id or "default"
  │  3. full = session_store.load(session_id) + internal_messages
  │  4. input_tokens = estimate_token_sum(full)
  │  5. stream?  router.stream_open(full) : router.route_request(full)
  ▼
router (identical to section 3 — failover, cooldowns, trimming all apply)
  ▼
anthropic_compat
  │  non-stream: internal_to_anthropic(result, served_model, input_tokens)
  │              → message payload (id msg_*, stop_reason, estimated usage)
  │  stream: build_stream_events() → message_start → content_block_start
  │          → content_block_delta* → content_block_stop → message_delta
  │          → message_stop; mid-stream failure → well-formed error event
  │  session save: same internal {role, content} format as OpenAI
  │  errors: mapped to Anthropic types, sanitized (never forwards upstream)
  ▼
Claude Code
```

The translation functions in `compat/anthropic.py` are pure: no FastAPI,
no Router imports. They only convert data, so a future protocol
(e.g. a raw Cursor/Open WebUI dialect) adds a compat module without
touching the core.

---

## 3b. Streaming tool-call assembly & the pairing invariant

### Tool-call ids are allocated exactly once

A streamed assistant tool call crosses three surfaces: the SSE frame the
client sees live, the assembled `response.completed` / `message_stop`
output, and the persisted history the next turn replays. If the id is
generated independently on each surface, an upstream that omits the id in
its deltas (see the NIM/vLLM note in [PROVIDERS.md](PROVIDERS.md)) yields
a client-visible id that differs from the persisted one — the exact shape
DeepSeek rejects with "insufficient tool messages following tool_calls".

Both streaming state machines therefore allocate the id ONCE, at tool
state creation, and reuse that single string everywhere:

- `compat/responses.py` — `feed()` keys per-index states; the id is set
  when the state is created and reused by the initial
  `response.output_item.added`, the close loop, and
  `_stream_assistant_message` (persistence).
- `compat/anthropic.py` — same discipline for `content_block_start` and
  `_stream_assistant_message`; the request-side translators never mint
  throwaway `call_…` ids either (a missing `tool_use_id` becomes an
  empty string that `repair_tool_pairing` handles, see below).

Feed hardening: an upstream index that reappears carrying a DIFFERENT
non-empty id is treated as a NEW call (its own state/block), never a
merge of the first; a missing id/name on a later delta only fills a gap
and never rewrites what the client was already told.

### The pairing invariant (`repair_tool_pairing`)

`compat/common.py::repair_tool_pairing(messages)` is a pure
validate-and-repair pass run on every fully assembled outgoing message
list, before routing:

- Invariant: every assistant message with `tool_calls` is immediately
  followed by tool messages covering ALL of its ids before any non-tool
  message; every tool message's `tool_call_id` exists in the
  immediately-preceding assistant turn.
- Repair: misplaced/buffered tool outputs are folded into the nearest
  under-covered assistant turn; a call whose result never arrives is
  dropped; a missing call id is synthesized and matched to its result.
- If still unsatisfiable it raises `ValueError` naming the offending
  message index; the endpoints map that to a protocol-correct 400
  (`invalid_request_error`). A half-paired list is never forwarded.

Wired at: the end of `responses_to_internal`, and on the assembled
`full_messages` in all three endpoints (`responses_compat.py`,
`anthropic_compat.py`, `openai_compat.py`).

### Stateless vs stateful asymmetry

- `/v1/responses` (Codex) is **stateless**: the client resends the full
  conversation, and the endpoint does NOT prepend stored history. The
  pairing risk lives in the request's own item order (out-of-order /
  interleaved `function_call` / `function_call_output`), which the fold
  in `responses_to_internal` plus `repair_tool_pairing` handles.
- `/v1/messages` (Claude Code) and `/v1/chat/completions` are
  **stateful**: the endpoint prepends persisted history. A streamed id
  mismatch (persisted Y vs client-resent X) used to surface here as
  `assistant{tool_calls:[Y]} tool{X}` — DeepSeek's exact 400. Id
  single-sourcing removes the divergence; `repair_tool_pairing` on the
  assembled `full_messages` is the backstop.

### `_iter_stream` split-JSON buffering

`router.py::_iter_stream` buffers a JSON object across `data:` lines
before `json.loads` (vLLM-backed deployments split chunks, and a chunked
tool-call block can arrive straddling lines), tolerates `[DONE]`
variants, and flushes at EOF. `JSONDecodeError` is raised only for a
genuinely malformed FIRST chunk (the failover signal); a malformed chunk
later in an otherwise healthy stream is logged and skipped instead of
tearing the stream down.

`INVINCIBLE_DEBUG_STREAM=1` (via `core/settings.py`) opt-in dumps a
per-request file (`debug_stream_<request_id>.json`: outgoing payload +
raw upstream SSE chunks + assembled tool states), gitignored (like the
`debug_400_*.json` dumps) and silent when unset. Every attempt log line
and `runs` row carries the same `request_id` (also returned as
`x-invincible-request-id`).

---

## 4. Context trimming (`router.py`)

Purpose: each provider has its own context window (`max_context`); the
router must send a conversation that fits without ever splitting a logical
unit.

### Token estimation

```python
def estimate_tokens(message):
    return max(1, len(json.dumps(message)) // 4)
```

A heuristic (~4 chars/token), explicitly not a tokenizer. Good enough to
decide what to drop; not for billing.

### Turn grouping

```python
def group_into_turns(messages):
    # a new turn begins at each "user" message
```

Non-system messages are chunked into *turns* starting at each `user`
message. This keeps an assistant `tool_calls` message glued to the `tool`
result(s) that answer it and the follow-up assistant message — the three
belong to one user turn and are never split apart.

### The trim algorithm

```python
budget = max(max_context - reserve_tokens - system_tokens, 0)   # reserve = 1000
kept = [most_recent_turn]
for turn in older turns, newest→oldest:
    if used + turn_tokens(turn) > budget: break
    keep turn
return system_messages + kept_turns flattened
```

Rules, in order of importance:

1. **All system messages are always kept.**
2. The **most recent turn is always sent** — even if it alone overflows
   budget (there's nothing better to send).
3. Older turns are kept newest-first only while they fit in
   `max_context - 1000` (reserve for the provider's response) after system
   tokens.
4. Turns are atomic: either a whole turn goes, or none of it.

Note the asymmetry: `budget` is computed once per provider, and older turns
are only skipped when they push `used` over `budget` — a single oversized
older turn can therefore "shadow" everything before it.

Because rule 1 keeps system messages unconditionally, anything injected as
a system message is invisible to trimming — which is exactly why Phase 4
routes all injections through one explicit budget (next section).

---

## 4a. Injected context & the unified budget (`context_builder.py`, Phase 4)

Two kinds of content are injected above the stored history, both rendered
as `system` messages and **never persisted**:

1. **Continuation brief** (`continuity.py::context_message`) — canonical
   task state; already self-bounded at 4096 chars.
2. **Retrieved memories** (`retrieval.py`) — lexical matches from the
   scoped `memories` table against the newest user message.

```
memories row written at persist time:
    auto:     regex triples -> "relation: target", confidence 0.6
              (user messages ONLY — assistant/tool text never mints rows)
    explicit: "remember this|that …" / "save this|that …"
              (user messages ONLY), verbatim-ish, confidence 1.0

retrieval on the next request:
    scope:   user_id + (project_id OR NULL)   — never another user/owner
    match:   generated tsvector @@ to_tsquery(query)
             query text is tokenized (Unicode-aware, 1000 chars / 12
             tokens) into quoted prefix terms. Strict AND first; when it
             finds no rows, OR of the same terms. With
             INVINCIBLE_MEMORY_FUZZY on (default), up to six tokens of
             length >= 5 also get one pg_trgm `<%` candidate branch each
             (per-token UNION; scoped; stopword-guarded). The trigram
             branch only adds near-miss spellings — it never runs while
             strict AND has a hit.
    rank:    (ts_rank + 0.03 * min(fuzzy_sum, 1.0)) x recency(per-kind
             half-lives) x kind weight x confidence
             (task 14d, fact 45d, decision 60d, preference 90d; note and
             unknown kinds keep the 14-day default). fuzzy_sum only counts
             tokens that did not already match full-text, so an exact term
             is never double-counted; `INVINCIBLE_MEMORY_FUZZY=0` restores
             the Stage 1 ts_rank-only formula exactly.
    cut:     top INVINCIBLE_MEMORY_TOP_N above INVINCIBLE_MEMORY_MIN_SCORE

budget (context_builder.assemble):
    continuity brief first (canonical beats fuzzy);
    memory block fills the remainder;
    either may be truncated to fit — total never exceeds budget.
```

Typo tolerance is still lexical: `pg_trgm` trigram similarity, not
embeddings or vector search. Migration `0016` installs the trusted
`pg_trgm` extension and a GIN `gin_trgm_ops` index on `memories.content`;
`core.db` declares the same index, and the `memories` table-level
`before_create` hook installs the extension before a fresh `create_all`
builds that index. The runtime role only calls the function/operator
(PUBLIC execute); it never creates the extension.

The budget exists because trimming keeps system messages unconditionally:
without a shared cap, oversized injections would blow small providers'
contexts in the one way `trim_messages` cannot prevent. Default budget:
1200 tokens (~4.8k chars), `INVINCIBLE_INJECTION_BUDGET_TOKENS`.

---

## 4b. The send-time pipeline (`router.py:: _iter_attempts`)

Every attempt funnels one payload-preparation pipeline, in order:

```
vision-extract    (vision.py)         FIRST: pluck allowlisted PNG
                                      screenshots out of tool-message
                                      content (matched by tool_call_id
                                      later, so drops/reorders are safe),
                                      replacing each multi-MB base64 blob
                                      with a compact text summary.
                                      Must precede compression, whose
                                      4000-char tool cap would otherwise
                                      slice blobs into corrupt garbage.
compress_messages   (compression.py)   shrink individual contents:
                                        truncate every "tool"-role result,
                                        collapse 3+ newline runs
relay_messages      (relay.py)          if non-system history exceeds
                                        INVINCIBLE_RELAY_THRESHOLD_TOKENS:
                                        replace all but the newest
                                        INVINCIBLE_RELAY_KEEP_TURNS turns
                                        with ONE system digest (user text,
                                        tools invoked, elided-result
                                        counts); system messages (the
                                        client's prompt + Phase 4
                                        injections) are extracted first and
                                        never digested
trim_messages       (trimming.py)       per-provider budget: drop oldest
                                        whole turns (section 4).
                                        Budgets on the vision summaries,
                                        never the blobs — screenshot turns
                                        no longer evict real history on
                                        hundreds of thousands of phantom
                                        tokens. `estimate_tokens` counts
                                        `image_url` parts from the image
                                        (dimension tile formula), not the
                                        base64 chars
vision-attach     (vision.py)         per provider, after trimming: held
                                      images re-attached as OpenAI
                                      `image_url` content parts inside
                                      their own tool messages iff the
                                      provider sets `vision: true`
                                      (fail-closed default off); otherwise
                                      the text summaries stand as-is.
                                      Pairing-neutral by construction
compress_tools      (tool_compression.py) cap tool/property descriptions,
                                        strip non-semantic JSON Schema keys
                                        (title/examples/$schema/$id/$comment)
```

Why this order: compression and relay run *before* trimming so the budget
check sees post-compression sizes (otherwise trimming over-drops), and
relay emits its digest as a system message — placed after the client's own
system messages — precisely so trim's "keep every system message" rule
preserves it. Vision extraction runs *before* compression because the
4000-char tool cap would otherwise corrupt image blobs before they are
held aside. `compress_messages` truncates tool results per-message while
relay removes whole old turns; the two attack different cost layers. All
five stages are send-time only (stored history stays verbatim), degrade
independently (a stage that raises is skipped with a warning, the rest
still apply), and are individually toggleable via env. Tool-schema
compression is memoized on the canonical serialization of the tools list —
clients resend an identical toolset every turn, so turns 2..N are a cache
hit. The per-attempt log line carries sizes only, including
`raw_bytes`, `saved_bytes`, `saved_tokens`, `tools_bytes`, `relay_applied`.

---

## 5. Failover & health state machine (`provider_health.py`)

Per provider, two pieces of state: `consecutive_failures` and
`cooldown_until` (monotonic clock), plus the global `disabled` set.

```
record_failure(n):  failures += 1
                    cooldown = min(30 * 2**(failures-1), 300)   # 30,60,120,240,300
                    cooldown_until = now + cooldown

record_success(n):  failures = 0
                    cooldown_until = None

disable(n):         add to disabled set   (401/403 → permanent)

is_available(n):    False if disabled
                    False if now <= cooldown_until
                    True  otherwise
```

All in-memory: process restart resets cooldowns and disables. There is no
shared state between processes and no persistence.

### Reactive failover checkpoints (Phase 4)

Inside the single failover loop (`router.py::_iter_attempts`), a provider
failure fires one injected `failover_hook` per request — before the next
provider is attempted. The lifespan wires it to
`ContinuityEngine.failover_hook()`; the Router never imports continuity.
The engine snapshots every tracked task's head version as an immutable
checkpoint (`note: "auto: pre-failover snapshot (alpha failed: 429)"`) and
**no-ops when the session tracks no task state** — a checkpoint row per
failed request would be noise, and there would be nothing meaningful to
pin. Hook failures are logged and swallowed; routing never breaks.

---

## 6. MCP request flow (`endpoints/mcp.py`)

```
POST /mcp  (Authorization: Bearer <access_token>)
  │  require_mcp_auth: token validation via /oauth server
  │    (issuer, expiry, not-rotated, not-revoked, SHA-256 lookup)
  │    fail → 401 + WWW-Authenticate: Bearer resource_metadata="…"
  ▼
mcp_endpoint
  │  JSON decode fail         → -32700 Parse error, id: null
  │  body not a dict          → -32600 Invalid Request, id: null
  │  params not a dict        → -32602 Invalid params (or 204 if notification)
  │  no "id"                  → notification: side effect runs, reply 204 no body
  ▼
_dispatch(method, rpc_id, params, request)
  │  initialize   → protocolVersion 2025-06-18, capabilities.tools
  │  tools/list   → the tool descriptors (registry order)
  │  tools/call   → read_file | execute_bash | write_file | edit_file | confirm_action
  │                 (+ read-only machine tools, continuity/memory/project tools)
  │                 execute_bash/write_file/edit_file: denylist, then stage a pending
  │                   action on app.state.pending_actions → token
  │                 confirm_action: approve → real action result
  │                                 deny     → {isError: true, text "Declined."}
  │                                 unknown/expired token → {isError: true,
  │                                   text "Unknown or expired confirmation token."}
  │                 ToolBlocked   → result {isError: true, text "Blocked: …"}
  │                 unknown tool  → -32601
  │  unknown method → -32601
```

Tool results are wrapped with `{"content": [{"type": "text", "text":
json.dumps(result)}], "isError": bool}` — MCP shape. The text field is
valid JSON; everything else is text.

---

## 6b. Phone→PC handoff routing (B2, agent control plane — not MCP)

Handoff is a **fire-and-forget routed user message**, not tool
execution: it never stages, never seeks approval, never posts a result,
and adds zero entries to the 34-tool registry (golden/drift suites stay
frozen — the carve-out is load-bearing, not convenience).

```
phone (PWA, inv_ key)
  │  POST /agent/handoff {task ≤4000ch, context ≤16000ch, from_device}
  │    inv_ realm (require_agent_auth) — the key resolves to exactly
  │    one user; there is NO target-user field to forge. Fail-closed
  │    503 when INVINCIBLE_HANDOFF is off; 400 on blank/overlong task.
  ▼
registry.post_handoff(user_id, …)   // per-user _handoffs queue (bounded 10,
  │                                  // oldest-first; wakes held polls via the
  │                                  // shared event; prune-aware like _queues)
  ├── WS-first: push_ws(user_id, {"type": "handoff", …}) to exactly one
  │             socket → on success drop the queued copy (never deliver twice)
  └── poll fallback: next POST /agent/poll returns {"job": …, "handoff": …}
                     ("handoff" key present ONLY when one waits — job-only
                     consumers keep their exact shape)
  ▼
paired PC runner: WS "handoff" branch (or poll "handoff" branch) →
  handle_handoff() → B1 overlay wake (best-effort settle) + log.
  No result posts back; a dead overlay never breaks jobs.
```

Presence reuses the existing hello/machines path (zero new tables):
the phone's WS `hello` advertises `platform: ios-pwa/android-pwa` +
`capabilities: {"phone": true}`, and `GET /agent/machines` /
`GET /agent/status` already report `{online, device}`. The phone's
"hopping to PC…" is local optimistic UI resolved by the POST response
(`relayed` vs queued), not by presence.

Single-instance, in-memory by design (same trade-off as jobs): a
restart orphans queued handoffs — documented, not fixed here; the
phone retries end-to-end. Threat model: [SECURITY.md](SECURITY.md) §13.

## 6c. In-app voice (B3, BYOK audio — no new tools)

Voice reuses the chat pipeline instead of branching it: mic audio
becomes a text turn, and speech renders an already-persisted reply.
Zero registry surface (golden/drift suites frozen).

```
PWA phone (inv_ key)                    dashboard webchat (session cookie)
  │  tap mic → MediaRecorder clip         │  tap mic → MediaRecorder clip
  │  POST /v1/audio/transcriptions        │  POST /dashboard/voice/transcribe
  │    (raw body; inv_ key OR stt token)  │  (raw body; cookie realm ONLY —
  │                                         │   voice bearers buy nothing here)
  ▼                                       ▼
core/voice.transcribe_audio(candidates, key_resolver, …)
  │  multipart POST {base_url}/audio/transcriptions on the caller's
  │  own credential (first usable wins; 4xx passthrough, 5xx next)
  ▼
{"text": "…"} → client POSTs it as a normal chat turn
  (/v1/chat/completions or /dashboard/chat/stream: history, memory,
  continuity, persistence all unchanged)
  ▼
assistant reply persists as text, then optionally:
  POST /v1/audio/speech {"input": persisted text}  (inv_ or tts token)
  POST /dashboard/voice/synthesize                 (cookie realm)
  → core/voice.synthesize_audio → {base_url}/audio/speech bytes
  → client plays them; 502 = keep the text bubble (fail-closed)
```

F27 cleans the spoken copy in `voice-orb.js` before either TTS path:
fenced code becomes "Code is in the chat.", while inline-code markers,
headings, bullets, emphasis, and URLs are removed. The text bubble is
untouched.

Ephemeral tokens: `mint_voice_token(user, device, scope)` /
`verify_voice_token` in `core/voice.py` — stateless HMAC
(`INVINCIBLE_OWNER_SECRET`, 5-minute TTL, `stt`/`tts` scope,
device-bound, zero tables). `settings.voice_enabled()`
(`INVINCIBLE_VOICE`) + the per-user `voice` override gate every
route (503 when off); client mute is localStorage rendering state.
Threat model: [SECURITY.md](SECURITY.md) §14.

### 6d. Voice face states (F22): display-only control

The desktop companion mirrors the browser orb, but the signal is
deliberately **not** a tool job: no future, no result, no approval, no
DB write, and no new entry in the tool registry.

```
chat.html onState ──POST /dashboard/voice/state──▶ voice endpoint
  (session cookie; listening/speaking/idle)          │ voice-off 503
                                                     ▼
registry._voice[user] = {state, at, voice_id}   // one latest-wins slot,
  │                                                // 30s TTL, wakes poll
  ├── WS-first: {"type":"voice_state", state} → one socket
  │             → drop only that voice_id (newer copy survives)
  └── poll fallback: /agent/poll returns {"job":…, "voice_state":…}
                                                     ▼
runner.handle_voice_state → overlay.set_speaking(state == "speaking")
                          → overlay.face("listening"|"speaking"|"idle")
```

The browser serializes signals so a fast listening→speaking→idle
transition cannot arrive out of order, and sends `idle` on
pagehide/stop/TTS failure. The overlay's voice poses are wide attentive
eyes for listening and narrowed eyes plus a pulsing mouth for speaking;
a 300s child-side watchdog expires a crashed tab's last pose. Typed
turns never signal, voice-off refuses at the endpoint, and the text
bubble remains the source of truth.

---

## 7. Tool execution layer (`core/tool_executor.py`)

The security architecture is explicit in the module docstring:

1. **Denylist, not allowlist**, for `execute_bash` — keeps arbitrary dev
   work usable while catching high-blast-radius commands without a prompt.
2. **Path denylist** for `write_file` (and a narrower one for `read_file`).
3. **Token-based remote approval** is the *real* safety boundary — denylists
   are a fast-path to refuse the obvious, not the actual gate. A surviving
   action is staged in a `PendingActionStore` (`app.state.pending_actions`)
   under an unpredictable `secrets.token_urlsafe(16)` token and runs only
   after `confirm_action(token, approve=true)` — a second `/mcp` call.
   Tokens expire after 10 minutes and are single-use.
4. **Auth lives one layer up** (OAuth 2.1 + PKCE bearer tokens, a realm
   entirely separate from the `inv_` chat keys); this module assumes an
   authenticated caller.
   Deliberate trust-boundary change: approval is now whoever holds a valid
   bearer token, not whoever happens to be at the machine's terminal.
   Revoking the client (`invincible oauth revoke <client_id>`) cuts it off.

Execution details:

- `execute_bash`: `asyncio.create_subprocess_shell` with a **30s** timeout;
  on timeout the process is killed and a `returncode: -1` result with a
  timeout message in `stderr` is returned. stdout/stderr are decoded with
  `errors="replace"`.
- `write_file`: creates parent directories (`os.makedirs exist_ok=True`),
  writes text, returns byte count.
- `read_file`: no approval; returns content or a structured `{"status":
  "error", ...}` for missing files/directories.

Full pattern inventory and threat model:
[docs/SECURITY.md](SECURITY.md).

---

## 8. Adding a tool (registry checklist)

Tool metadata lives in exactly one place: `core/harness_tools.py`
(`HarnessTool` entries in `TOOLS` + the derived views). Every surface
below derives from it, pinned by `tests/test_harness_tools_golden.py`
(byte-identical wire shapes) and `tests/test_harness_tools_registry.py`
(drift guards). To add a tool, do all of these — the drift tests fail
loudly if you skip one:

1. **Registry entry** (`core/harness_tools.py`): name, both
   descriptions (MCP + webchat wordings differ — keep both accurate),
   `properties` (MCP form; webchat strips `description` keys via the
   single named derivation), `required`, flags (`read_only`,
   `needs_approval` — defaults `True`, fail closed; `mcp`, `webchat`,
   `webchat_modes`, `agent_job`, `router_agents`, `data_plane`,
   `server_executable`). Add the name to `_WEBCHAT_ORDER` iff it is a
   webchat tool (order matters — it is the wire order).
2. **Execution branch** (still hand-written, per surface):
   - `endpoints/mcp.py::_dispatch` branch for `tools/call` (+ confirm
     gate choice: stage via `tool_executor` or run immediately).
    - `core/tool_dispatch.py` execution primitives (`run_read` /
      `stage_mutating` / `run_data_tool` / `run_screenshot`, called by
      `webchat_agent._execute_call` and the explore sub-agent).
   - `invincible/agent/runner.py::execute_job` case, iff the tool runs
     on the paired machine (machine-plane tools only; data-plane tools
     run server-side and have no runner case).
3. **Policy branch** (`core/harness_policy.py::before_tool_call`,
   hand-written): machine-plane reads get the sandbox gate, mutating
   tools the denylist gate; confirm/data/agent-only tools pass through
   explicitly. The drift test asserts the classification agrees with
   the registry — an unclassified tool fails it.
4. **Tests**: extend the golden literals (regenerate from the new code,
   then freeze), extend the drift expectations. Never weaken an
   existing assertion to make a change pass.
5. **Docs**: `docs/MCP_PROTOCOL.md` gains a per-tool section after the
   code lands (docs follow implementation).

What is still hand-maintained per tool after this refactor: the
`_dispatch` bodies, the webchat executors, the runner cases, the policy
branches, the audit action strings, and the two description wordings.
The registry owns names, schemas, ordering, and classification flags —
not behavior.
