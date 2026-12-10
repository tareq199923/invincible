# AGENTS.md — Working on Invincible

Guide for contributors and coding agents working in this repository.

- Package name: `invincible` (repository directory: `ai-gateway`).
- Console scripts: `invincible` and `inv` (identical entry points).
- Python **3.10+** (`requires-python = ">=3.10"`; CI tests 3.10–3.14).

Invincible today is a **remote-first, multi-user self-service AI gateway**:
an OpenAI-, Anthropic-, and Responses-compatible BYOK failover proxy (every
user authenticates with their own `inv_` API key and routes through their
own connected provider credentials) with PostgreSQL-backed conversation
memory, a continuity engine (versioned task state + checkpoints), and an
MCP tool server that executes confirmed tools on each user's own paired
machine. It is deployed as a hosted multi-user service and also runs as a
single-user self-host on a laptop. See
[docs/ROADMAP.md](docs/ROADMAP.md) for the direction and phase status,
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for what a remote deployment must
set.

**Documentation follows implementation.** Never document a feature as
existing before its code and tests land.

---

## Setup and commands

```bash
pip install -e ".[dev]"     # runtime + dev tools (pytest, pytest-asyncio, ruff, ...)
ruff check .                # lint gate — must be clean before commit
pytest                      # full test suite
```

### PostgreSQL is required for most tests

The suite runs against a real PostgreSQL database (there is no SQLite
fallback):

| What | Value |
|---|---|
| Local convention | `postgresql+asyncpg://invincible@127.0.0.1:5433/invincible_test` |
| Provision locally | `invincible dev-db` (Docker fallback included), or `docker compose up db` |
| Override | `INVINCIBLE_TEST_DATABASE_URL` env var |
| CI | postgres:17 container started in-step (pull retries) on port 5432 |

Fixture semantics (`tests/conftest.py`):

- `pg_engine` **hard-fails** when Postgres is unreachable — it never skips.
- `pg_live` / `admin_pg` auto-skip live-tier tests (doctor/CLI-db checks)
  when unreachable.
- Fully hermetic suites (run without Postgres): router, provider
  schema/selection policy, health tracker, timeouts, compression,
  context trimming.

---

## Session protocol

- Clock-in: read `PROGRESS.md` + `feature_list.json` before touching code.
- One active feature: exactly one entry `active`, rest `planned`/`passing`.
- Clock-out: update `PROGRESS.md` (Current State + Next Steps), run
  `ruff check .`, walk all 5 boxes in
  `templates/clean-state-checklist.md` (tick as you verify, restore
  `[ ]` for the commit, record 5/5 in `PROGRESS.md`), commit clean.
- If low on context: do NOT rush — update `PROGRESS.md`, commit checkpoint.

---

## Architecture map

| Path | Role |
|---|---|
| `invincible/main.py` | FastAPI app; lifespan wires engine + all stores; auth dependencies; `/health`, `HEAD /` |
| `endpoints/auth.py` | Principal resolution for `/v1/*` (per-user `inv_` API keys only; fails closed) |
| `core/principal.py` | Authenticated Principal model (`api_key` / `session`) |
| `core/identity.py` | argon2id primitives, API-key lifecycle (sha256 at rest, shown once), audit log, scoped login lockouts |
| `core/accounts.py` | Phase 3 services: UserService, SessionManager (signed cookies), ProjectService, DeviceCodeStore, IdentityStore, GitHubOAuth |
| `endpoints/openai_compat.py` | `POST /v1/chat/completions` (+ SSE streaming), `GET /v1/models` |
| `endpoints/anthropic_compat.py` | `POST /v1/messages` (Anthropic protocol + canonical SSE) |
| `endpoints/responses_compat.py` | `POST /v1/responses` (OpenAI Responses protocol for Codex CLI) |
| `endpoints/mcp.py` | `POST /mcp` JSON-RPC 2.0 tool server (OAuth-bearer protected) |
| `endpoints/oauth.py` | Built-in OAuth 2.1 + PKCE authorization server (logged-in-account consent; self-service since Phase 2) |
| `endpoints/accounts.py` | `/auth/*`, `/projects`, `/api-keys`, `/sessions`, device pairing, GitHub login (session realm) |
| `endpoints/byok.py` | Per-user provider-credential management (connect, test, order, routing config, per-user overrides) |
| `endpoints/graph.py` | `GET /api/v1/sessions/{id}/graph` continuity projection (owner-scoped) |
| `endpoints/dashboard.py` | Phase 5 Jinja2 + HTMX dashboard (overview, sessions, tasks, memory, usage, settings) — session-cookie realm only |
| `endpoints/docs.py` | Public docs site (`GET /docs`, `/docs/{slug}`): allowlisted curated guides, live MCP tool tables split by plane, request-derived host snippets, server-injected heading anchors + the `⌘K` search-index payload |
| `endpoints/chat.py` | Dashboard webchat: page, models, SSE stream (plan/manual/auto agent modes), approvals (session realm) |
| `endpoints/tasks.py` | `POST /dashboard/background-tasks`: start a plan/manual/opt-in-auto background agent task; `POST /dashboard/background-tasks/{workflow_id}/cancel`: owner-scoped Stop; `POST /dashboard/background-tasks/{workflow_id}/retry`: owner-scoped Retry of an interrupted task as a NEW task (session realm; per-user running cap, no-provider 400, auto needs `acknowledge_auto`) |
| `endpoints/agents.py` | Phase 10 agent transport: `POST /agent/poll` + `/agent/result` (inv_ key realm), `GET /agent/machines` + `GET /agent/whoami` (inv_ key realm, read-only), `GET /agent/status` (session realm) |
| `agent/runner.py`, `agent/sandbox.py` | The local agent that runs on the **user's** machine: pairing config + long-poll loop + home-confined sandbox |
| `core/router.py` | THE single tiered-failover loop (`_iter_attempts`); run recording |
| `core/provider_health.py` | Failure counts + exponential cooldowns (in-memory) |
| `core/selection.py` | Pure auto/pinned/chain routing decisions |
| `core/config.py` | `providers.yaml` schema validation/loading (static test fixture path); timeout resolution |
| `core/settings.py` | Typed live-read accessors for every `INVINCIBLE_*` env var |
| `core/db.py` | Engine factory + schema metadata (**single source of schema truth**) + system local-owner bootstrap |
| `core/session_store.py` | Normalized `sessions`/`turns`/`messages` persistence (surrogate identity + ownership triple since Phase 1) |
| `core/memory.py` | Scoped memory writes (`memories` table): deterministic extractor + explicit "remember this"/"save this" triggers |
| `core/retrieval.py` | Lexical memory retrieval: FTS × recency × kind × confidence, AND→OR fallback, floor + top-N |
| `core/context_builder.py` | One unified token budget for memory + continuity injections |
| `core/continuity.py` | ContinuityEngine: versioned task states, checkpoints, continuation briefs, reactive failover checkpoints |
| `core/run_store.py` | One `runs` row per upstream provider attempt |
| `core/oauth_store.py` | OAuth clients/codes/hashed tokens on PostgreSQL |
| `core/tool_executor.py` | MCP tool execution, denylists, staged token approvals |
| `core/trimming.py` | Token estimation, turn grouping, per-provider context trimming |
| `core/compression.py` | Send-time-only request compression (stored history stays verbatim) |
| `core/tool_compression.py` | Send-time tool-schema compression (description caps + noise-key stripping, LRU-cached) |
| `core/relay.py` | Context relay: digests all but the newest N turns into one bounded system digest; system messages pass through untouched |
| `core/agent_registry.py` | Per-user agent queues/futures (in-memory; long-poll transport, single instance by design) |
| `core/background_tasks.py` | Server-side background tasks (plan, manual, opt-in auto): per-user registry (`MAX_RUNNING_PER_USER`), workflow events, wall-clock timeout, cancellation cleanup — same `prepare_chat` + `run_agent_turn` pipeline, no second failover loop; auto passes `unattended=True` so mutations run only through the paired executor |
| `core/task_checkpoints.py` | Durable per-tool-call checkpoints for background tasks (metadata only: tool, call id, args digest, result size) — progress tracking, never a replay |
| `core/task_records.py` | Durable metadata-only background-task records: start insert, terminal close, owner-scoped reads, startup sweep (`running` → `interrupted`) |
| `core/harness_events.py` | Harness event contract: stable type names + metadata-only payloads |
| `core/harness_bus.py` | In-memory event bus + durable `workflow_events` persistence for workflow-scoped events |
| `core/harness_policy.py` | Unified pre-execution policy gate (denylists enforced before staging/execution) |
| `core/harness_runtime.py` | Durable agent-loop spine + context hydration/compaction |
| `core/harness_router.py` | Agent definitions + lateral handoff interception |
| `core/harness_approvals.py` | Durable suspend/resume approvals over `pending_actions` |
| `core/harness_explore.py` | Read-only explore sub-agent (bounded search loop with its own context) |
| `core/harness_fanout.py` | Read-only parallel fan-out sub-agent |
| `core/harness_tools.py` | Single tool registry: metadata source of truth for every surface |
| `core/harness_tunnel.py` | Per-user localhost port tunneling (registry, caps, framing) |
| `core/workflow_store.py` | Read-only per-account workflow timelines for the dashboard |
| `core/credential_store.py`, `core/credential_crypto.py` | BYOK credential persistence + Fernet crypto (`INVINCIBLE_CREDENTIAL_KEY`) |
| `core/user_settings_store.py` | Per-user settings (routing mode/order, provider overrides) |
| `core/projection.py`, `core/memory_projection.py` | Continuity-graph and memory-graph projections (graph endpoint + dashboard views) |
| `core/url_safety.py` | SSRF guards for user-supplied provider URLs |
| `core/provider_catalog.py` | Operator-supplied provider constants (never user input) |
| `Dockerfile`, `Procfile`, `railway.json`, `render.yaml` | Remote deployment: container/platform start commands (`0.0.0.0:$PORT`, proxy headers) + `/health` healthcheck |
| `cli.py` | Click CLI: setup/start(+tunnel)/login(device flow)/agent/doctor/dev-db/db/secret/oauth/api-key/users |
| `compat/common.py`, `compat/anthropic.py`, `compat/responses.py` | Protocol-neutral internal message model; Anthropic and Responses translators/SSE |
| `models/anthropic.py`, `models/responses.py` | Lenient request models (unknown fields ignored) |
| `migrations/` | Packaged Alembic environment (baseline `0001` … current `0019`) |

---

## Conventions (non-negotiable)

1. **Schema truth lives in `core/db.py` metadata.** Alembic migrations are
   packaged under `invincible/migrations/` and run ONLY via
   `invincible db upgrade` — never auto-run at startup (startup warns;
   `doctor` fails loudly on stale/unmanaged schemas). Any table change
   updates the metadata AND adds a packaged Alembic revision verified
   against `create_all`.
2. **All in-app env reads go through `core/settings.py`.** `cli.py` is the
   documented exemption (launcher/checker, not service code).
3. **Exactly one failover loop exists** (`router._iter_attempts`);
   `route_request`/`stream_open` are thin wrappers. Never write a parallel
   attempt loop or duplicate the failover classification.
4. **Layering:** the compat layer never imports the Router; route handlers
   stay thin; stores are thin repositories over SQLAlchemy async Core;
   business logic lives in `core/` modules.
5. **Data types:** timestamps are epoch floats (TIMESTAMPTZ deliberately
   deferred); JSON-shaped columns are PostgreSQL JSONB and bind objects
   natively — never pre-dump with `json.dumps` before insert.
6. **Auth realms are separate by design:**
   - `/v1/*` authenticates with per-user `inv_` API keys only (hashed at
     rest); every request routes through that user's own BYOK credentials.
     Fails closed — there is no shared gateway key and no anonymous path.
   - Account surfaces (dashboard, `/auth/*`, OAuth consent) use the
     account-session realm (signed cookies; fails CLOSED without
     `INVINCIBLE_OWNER_SECRET`).
   - `/mcp` uses OAuth bearer tokens (hashed at rest, revocable via CLI).
   Do not merge realms or flip fail-open/fail-closed semantics casually.
7. **Secrets discipline:** secrets are never logged or echoed; DSNs are
   always password-masked in output (`_mask_url`); provider credentials are
   referenced by env-var NAME in configuration and resolved at request time.
8. **Protocol compatibility is tested behavior.** Wire shapes of
   `/v1/chat/completions`, `/v1/messages`, and `/mcp` (SSE event order,
   tool-call round-trips, error mapping) are guarded by tests. Change them
   only deliberately, updating those tests — never by weakening them.
9. **Deployment posture is part of the product.** A public/multi-user
   deployment MUST set `INVINCIBLE_AGENT_ROUTING=1` (otherwise confirmed
   tool calls execute on the server host), run a single instance (provider
   cooldowns, staged approvals, and the agent registry are in-process), and
   connect to PostgreSQL as the CRUD-only role with a separate schema-owner
   role for migrations. Reminders live in
   [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md); changes to required env vars,
   bind/port behavior, or the database role split update that doc in the
   same PR.

---

## Testing conventions

- `pytest.ini`: `asyncio_mode = auto`, `pythonpath = .` — bare
  `async def test_*` functions work without decorators.
- Upstream providers are ALWAYS faked via `httpx.MockTransport`
  (`make_router` / `default_providers` helpers in `tests/conftest.py`).
  Real providers are never called from tests.
- The full-app `client` fixture builds `app.state.*` manually without the
  lifespan; `bearer_headers` walks the real OAuth register→consent→token
  flow.
- Migration changes must be exercised against scratch databases (patterns
  in `tests/test_cli_db.py` and `tests/test_doctor.py`).

---

## Documentation index

| Doc | Covers |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Module map, request flows, trimming/failover deep dives |
| [docs/API_REFERENCE.md](docs/API_REFERENCE.md) | Chat endpoints contract, sessions, failover semantics |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | Env vars, providers.yaml schema, CLI reference |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Running it remotely: required env vars, ports/TLS/proxy headers, two-role database, single-instance rules, go-live checklist |
| [docs/PROVIDERS.md](docs/PROVIDERS.md) | Adding providers; full provider schema |
| [docs/MCP_PROTOCOL.md](docs/MCP_PROTOCOL.md) | /mcp client-facing spec, tools, hosted URL vs. self-host tunnel |
| [docs/SECURITY.md](docs/SECURITY.md) | Threat model, auth realms, denylists, known limits |
| [docs/TESTING.md](docs/TESTING.md) | Test infrastructure and per-file coverage map |
| [docs/ROADMAP.md](docs/ROADMAP.md) | Platform direction, current state, phase plan |
| [docs/BACKGROUND_TASKS.md](docs/BACKGROUND_TASKS.md) | Background agent tasks: shipped steps, and the Step 4/5 design |

---

## Change discipline

- Every feature ships with tests; `ruff check .` clean; full suite green.
- Security-adjacent changes (`tool_executor.py`, `oauth_store.py`,
  `endpoints/oauth.py`, auth dependencies) update
  [docs/SECURITY.md](docs/SECURITY.md) in the same PR.
- Roadmap statuses flip `Planned → In progress` on first PR and
  `In progress → Implemented/Done` only when acceptance criteria pass.
- Docs follow implementation — update them as part of the change, never
  ahead of it.

