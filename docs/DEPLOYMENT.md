# Deployment — running Invincible remotely (multi-user)

How to put Invincible on a host so many users reach it over HTTPS. This is
the remote path; a laptop with `invincible start` is the local dev path and
is covered by [CONFIGURATION.md](CONFIGURATION.md).

Deployment shape: **one app process + one PostgreSQL database**.

```
        users / clients (HTTPS)
                 │
        ┌────────▼─────────┐        ┌──────────────────────┐
        │  Invincible app  │───────►│  Managed PostgreSQL  │
        │  uvicorn :$PORT  │        │  runtime + migrate   │
        └──────────────────┘        └──────────────────────┘
```

There is **no server-side provider pool**: every request routes through the
caller's own BYOK credentials, so a deployment needs **no provider API
keys**. Users connect their own keys on the dashboard's Providers page.

---

## 1. Prerequisites

| Need | Notes |
|---|---|
| A host that runs a container (or a Python process) | Railway, Azure Container Apps/App Service, Fly, Render, a VPS — anything that can run the shipped `Dockerfile` and expose a port |
| A **persistent, managed** PostgreSQL | Neon, RDS, Azure Database for PostgreSQL, or your own cluster. Never a temp-directory or otherwise ephemeral cluster — all state lives here. It must provide the `pg_trgm` extension (standard contrib; a managed provider may require an admin to enable it) |
| A domain + TLS | The platform's default domain is fine; a custom domain is a DNS record away (`invincible-ai.me` is a Cloudflare CNAME in DNS-only mode pointing at the app host) |
| A secret store for env vars | The platform's environment-variable UI/CLI. Never commit them |

---

## 2. Required environment variables

Generate every secret **per environment** — never reuse a dev value.

| Variable | Required | Purpose |
|---|---|---|
| `INVINCIBLE_DB_URL` | **yes** | Runtime DSN. Connect as the CRUD-only role (§4). The server refuses to start without it |
| `INVINCIBLE_MIGRATE_DB_URL` | **yes for the two-role model** | Schema-owner DSN used **only** by the one `db upgrade` the image runs at startup. Without it that migration runs as the runtime role (fine for single-role/self-host deploys, wrong for the two-role model) |
| `INVINCIBLE_OWNER_SECRET` | **yes** | Signs account browser sessions (dashboard login, OAuth consent). Unset ⇒ every browser surface fails closed: no login, no consent |
| `INVINCIBLE_CREDENTIAL_KEY` | **yes** | Fernet key that encrypts stored BYOK provider credentials. Generate with `invincible secret credential-key`, **back it up**: losing it makes every saved provider key undecryptable, and startup warns loudly when it is missing |
| `INVINCIBLE_AGENT_ROUTING` | **yes on any public deployment** | `1` routes confirmed tool execution to each user's own paired agent. Unset, tools execute on the **server host** under the server's privileges — correct only for a one-person self-host, indefensible when strangers can register ([SECURITY.md](SECURITY.md) §10) |
| `INVINCIBLE_BACKGROUND_AUTO` | optional (**leave off for public multi-tenant**) | `1` enables unattended `auto` background tasks on `/dashboard/workflows`; each start/retry also needs `acknowledge_auto: true`. Mutations still require the paired agent, never the server host, and denylists still run. Auto removes the human approval gate, so enable it only when all accounts are trusted ([SECURITY.md](SECURITY.md) §2.0e) |
| `INVINCIBLE_PERSIST_PENDING_ACTIONS` | optional | Set it so staged `execute_bash`/`write_file` approvals survive a restart instead of being orphaned (memory-only by default) |
| `INVINCIBLE_GITHUB_CLIENT_ID` / `_SECRET` | optional | Enables GitHub login. Register `<public base URL>/auth/github/callback` as the app's callback URL; both must be set |
| `PORT` | platform-defined | Render, Railway, and Heroku-style platforms inject it; the container command binds it, defaulting to 8000 when unset |

Everything else (`INVINCIBLE_MEMORY*`, `INVINCIBLE_RELAY*`,
`INVINCIBLE_COMPRESSION*`, `INVINCIBLE_CONTINUITY`, …) is an optional
behavior toggle with sane defaults — see [CONFIGURATION.md](CONFIGURATION.md).

---

## 3. Start command (ports, proxy headers, health)

The shipped commands are the reference; use them verbatim unless the
platform requires otherwise.

- **`Dockerfile`** (generic container / Azure Container Apps):
  `invincible db upgrade` (against `INVINCIBLE_MIGRATE_DB_URL` when set),
  then
  `uvicorn invincible.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips '*'`
  (Render injects `PORT=10000`; 8000 is the local `docker run` fallback).
- **`railway.json`**: `preDeployCommand` runs `invincible db upgrade`
  (against `INVINCIBLE_MIGRATE_DB_URL` when set) before each deploy goes
  live, because Railway's `startCommand` replaces the Dockerfile `CMD` and
  would otherwise skip migrations. `startCommand` uses `--port $PORT` plus
  the same proxy flags, with `healthcheckPath: /health` and a 120s
  healthcheck timeout.
- **`Procfile`**: the same uvicorn line for Heroku-style platforms.

Why those flags matter:

- `--host 0.0.0.0` — the container must accept traffic from the platform's
  proxy, not just its own loopback.
- `--proxy-headers --forwarded-allow-ips '*'` — the platform terminates
  TLS, so the app has to trust `X-Forwarded-Proto` to know the request
  arrived over HTTPS. That is what makes the account session cookie
  `Secure` (and GitHub's state cookie too): without it, the scheme reads
  `http` behind the proxy.
- **No tunnel, no browser auto-open** on a deployed host — those
  `invincible start` flags are laptop conveniences; `INVINCIBLE_TUNNEL_NAME`
  is irrelevant remotely.

Health endpoints (unauthenticated, cheap): `GET /health` →
`{"service": "Invincible", "status": "ok", "version": …}`, plus `HEAD /`
(the base-URL probe some clients send first).

---

## 3a. Render + Neon (free tier)

A zero-cost reference deployment: Render runs the shipped `Dockerfile` as a
Free web service and Neon hosts PostgreSQL. It is fine for one user or an
evaluation; neither free tier is production-grade, and Render says so
explicitly. The checked-in `render.yaml` is the source of truth for the
service and prompts for the required secrets.

### Neon

1. Create a Neon project and copy **both** connection strings: the
   **pooled** host (contains `-pooler`) and the **direct** host.
2. Rewrite them for SQLAlchemy + asyncpg. Neon prints
   `?sslmode=require&channel_binding=require`; asyncpg accepts neither as a
   connect keyword. Use `ssl=require` and drop `channel_binding`:

   | Use | URL shape |
   |---|---|
   | Runtime (`INVINCIBLE_DB_URL`) | `postgresql+asyncpg://USER:PASSWORD@ep-xxx-pooler.REGION.aws.neon.tech/neondb?ssl=require` |
   | Migrations (`INVINCIBLE_MIGRATE_DB_URL`) | the same with the **direct** host (no `-pooler`) |

   Keep `+asyncpg` in both; the server does not normalize a bare
   `postgresql://` URL. URL-encode the password.
3. Create `invincible_migrate` (schema owner) and `invincible_app` (CRUD
   only) **in SQL as the project owner** (`neondb_owner`), adapting
   `docker/db-init/01-roles.sh`. Roles created through the Neon Console or
   API are members of `neon_superuser` and are not least-privilege. Create
   the roles **before the first migration** so the script's
   `ALTER DEFAULT PRIVILEGES` covers every table the migration creates.
   If the migration role cannot `CREATE EXTENSION`, pre-create `pg_trgm`
   once as the owner. If Neon refuses the ownership transfer, keep
   `neondb_owner` as the migration role — it is only used by the one
   `db upgrade` — and create only `invincible_app` in SQL; in that case
   the default-privilege lines must say `FOR ROLE neondb_owner`, and if
   the schema already exists, grant the same privileges on existing
   tables and sequences too.
4. Point both DSNs at the **same database**. Startup calls
   `create_all_from_metadata`; if the runtime DSN is unmigrated, that
   attempt runs as the CRUD-only role and fails with a permission error.

### Render

1. Create a Blueprint from this repository; `render.yaml` supplies the
   Docker runtime, `plan: free`, `/health`, one instance, and the env
   names. Choose a Render region near the Neon project before the first
   deploy (it cannot be changed later). Set the required `sync: false`
   values in the dashboard and add the optional GitHub pair there too if
   you want GitHub login.
2. `INVINCIBLE_AGENT_ROUTING=1` and
   `INVINCIBLE_PERSIST_PENDING_ACTIONS=1` are already set by the
   blueprint. Add the custom domain and, if GitHub login is enabled, the
   `https://<domain>/auth/github/callback` callback.
3. No Pre-Deploy Command is available on the free plan, so the container
   runs `invincible db upgrade` before **every** start — every wake from
   spin-down, not just every deploy. That is deliberate; it adds a little
   cold-start time and Neon compute.

### Free-tier limits

| | Render Free web service | Neon Free plan |
|---|---|---|
| Compute | 0.1 CPU / 512 MB | 0.25 CU minimum (autoscaling to 2 CU) |
| Idle | spins down after 15 min without inbound HTTP/WS; ~1 min to wake | scale-to-zero after 5 min; cannot disable |
| Monthly | 750 instance hours per workspace | 100 CU-hours per project (~400 h at 0.25 CU) |
| Data | ephemeral filesystem; outbound bandwidth counted | 1 GB storage (20 GB/account), 5 GB egress/project |
| Recovery | may restart at any time; two rollbacks | 6 h restore window, 1 manual snapshot |

- **A paired agent keeps Render awake.** The agent's `WS /agent/ws`
  heartbeat (20 s) or long-poll loop is inbound traffic, so the service
  never spins down and burns the full 750 hours. That fits a 730-hour
  month, but leaves no headroom for a second free service.
- **Neon exhausts first if the database never idles.** An always-awake
  database at 0.25 CU uses the 100 CU-hours in ~400 hours (about 17 days),
  and the project's compute is suspended until the next billing period.
  Egress exhaustion suspends it too. Both take the app down until the
  quota resets or you upgrade.
- **0.1 CPU is slow.** Argon2id logins and SSE streaming share one tenth
  of a core. Fine for one user, not a team.
- **Restarts lose process state.** Provider cooldowns, the agent registry,
  tunnels, and running background tasks are in memory (§5);
  `INVINCIBLE_PERSIST_PENDING_ACTIONS=1` only preserves staged approvals.
  Interrupted background tasks can be retried from the dashboard.
- **Render may suspend the service** for an uncommonly high volume of
  service-initiated outbound traffic (external APIs, external databases).
  An AI gateway is exactly that shape; treat this as a real risk.

### Moving off the free tier

Keep `numInstances: 1` and no autoscaling when you upgrade — the
single-instance invariants in §5 still apply. On Render, move to a paid
instance type for CPU/RAM and an always-on service; on Neon, move to a
paid plan for compute, storage, and a longer restore window. Keep the
runtime DSN on the pooled host and migrations on the direct host.

### Cutover from Railway (or another host)

1. **Stop the old instance first** — two gateways against one database
   break the single-instance invariants (cooldowns, agent registry,
   approvals).
2. Move data with `pg_dump`/`pg_restore` over Neon's **direct** host.
3. Keep `INVINCIBLE_CREDENTIAL_KEY` byte-identical; a new key makes every
   stored BYOK credential undecryptable. Changing
   `INVINCIBLE_OWNER_SECRET` invalidates every browser session.
4. Repoint the custom domain (Cloudflare CNAME, DNS-only) and the GitHub
   OAuth callback, then verify `GET /health`, `HEAD /`, and one login.

---

## 4. Database (the two-role model)

Required for anything beyond an isolated dev loopback; the full statement of
the model is [SECURITY.md](SECURITY.md) §8.

1. **Two non-superuser roles.** `invincible_migrate` owns the database and
   schema and is the only role that may run `invincible db upgrade`;
   `invincible_app` is the runtime role with SELECT/INSERT/UPDATE/DELETE +
   sequence `USAGE` only — DDL is denied. The bootstrap superuser is used
   once, at provisioning, and never again. Reference grants ship in
   `docker/db-init/01-roles.sh`.
2. **Password auth enforced** (`scram-sha-256`). `trust` auth is acceptable
   only on an isolated dev loopback; on a shared host it makes the DSN
   password decorative.
3. **Persistent storage with backups.** Use the platform's automated
   backups and confirm they restore. Conversation history is stored in
   **plaintext**, so database access control *is* the protection — see
   [SECURITY.md](SECURITY.md).
4. **Migrations are explicit.** `invincible db upgrade` is the only path
   (the image runs exactly one at startup). The app never auto-migrates;
   startup logs a loud warning when `alembic_version` is missing or behind
   head, and `invincible doctor` fails on a stale or unmanaged schema.
5. **`pg_trgm` for typo-tolerant memory retrieval.** Revision `0016`
   installs the trusted `pg_trgm` extension and a GIN trigram index on
   `memories.content`. The non-superuser `invincible_migrate` role (database
   owner) can create it on PostgreSQL 13+; if the provider blocks
   `CREATE EXTENSION`, pre-create it once as an admin before the first
   upgrade. The runtime role never runs DDL — it only executes
   `word_similarity` / `<%`. `CREATE INDEX` is not concurrent, so schedule
   the upgrade for a quiet window on a large `memories` table; the
   migration refreshes planner statistics with `ANALYZE memories` after
   the build.

`invincible dev-db` is not a provisioning path here — it is loopback-only
with dev-credential roles, meant for laptops and the test suite.

---

## 5. Run it as a single instance

These live in **process memory**, by design:

- provider failure counters and cooldowns,
- staged MCP approvals — unless `INVINCIBLE_PERSIST_PENDING_ACTIONS` is set,
- the agent registry (which machine belongs to which user),
- the tunnel registry (live `expose_port` tunnels + their byte caps).

So: **no horizontal autoscaling, no multiple replicas.** Run one instance
(min replicas 1) and let clients retry across restarts — the agent's
long-poll loop *is* its retry. Also check the platform's request timeout:
the longest held request is a dispatched agent job (the action's own
timeout plus a 10s grace, ~40s for the default 30s command), so a proxy
that cuts requests sooner surfaces as a failed tool call, not a crash.

**WebSocket relay.** The harness agent holds `WS /agent/ws` open for
hours (outbound-only from the agent; the 20s `INVINCIBLE_HARNESS_WS`
heartbeat keeps proxies from idling it out). If the platform or a
middlebox kills quiet WS connections sooner than the heartbeat, lower the
interval — and know the failure mode is graceful anyway: the agent falls
back to long-polling, and dispatched jobs route over whichever transport
is live (WS-first, never both — a confirmed job executes exactly once).

**Tunnel egress (`/t/{token}/...`).** Tunneled streams are long-lived
streaming responses (idle kill is 60s per stream; tunnels live up to the
2 h TTL). The reverse proxy in front of the gateway MUST NOT buffer
`/t/` responses or cap them below the tunnel byte caps, and SHOULD
minimize access-log retention for `/t/` paths (capability tokens live in
the URL). A restart hard-closes every live tunnel (in-memory registry —
same trade-off as the agent registry above): public clients see their
streams end and retry end-to-end, agents re-hello clean. `expose_port`
confirm refuses with `tunnel_unavailable` unless `INVINCIBLE_AGENT_ROUTING=1`
*and* the caller's agent holds a live WS — poll-only agents cannot carry
streams, so a deployment that breaks WS (see above) also breaks tunnels,
loudly rather than silently.

---

## 6. Users, access, and operations

- **Registration is open.** Any visitor to `/auth/register` becomes a plain
  user; there is no invite gate and no operator/admin role — the operator's
  powers are the environment variables and the CLI. Treat every public
  deployment as multi-tenant by strangers and keep
  `INVINCIBLE_AGENT_ROUTING=1`.
- Each user manages their own projects, `inv_` API keys, provider
  credentials, sessions, memory, and MCP clients on the dashboard.
- **Password reset is operator-side only** (`invincible users
  reset-password <email>` against the deployment's `INVINCIBLE_DB_URL`) —
  there is no mail infrastructure by design.
- Host recovery/debug tools that need database access: `invincible users
  list`, `invincible api-key create|list|revoke --user …`, `invincible oauth
  list|revoke <client_id>`, `invincible doctor` (always prints the DSN
  masked). GitHub-only accounts set a first password from the account
  settings page, and any password change invalidates that user's other
  browser sessions.

---

## 7. Go-live checklist

Deployment acceptance criteria live in [ROADMAP.md](ROADMAP.md) §Phase 7;
this is the operational version.

**Before cutover**

- [ ] Managed, persistent PostgreSQL provisioned; backups enabled and a
      restore tested once.
- [ ] Two roles created (`invincible_migrate`, `invincible_app`) with the
      grants from `docker/db-init/01-roles.sh`; password auth enforced.
      On Neon, create them in SQL — Console/API roles inherit
      `neon_superuser` (§3a).
- [ ] PostgreSQL has `pg_trgm` available; it is enabled (or an admin is
      ready to pre-create it) before `invincible db upgrade` reaches 0016.
- [ ] All secrets generated for this environment and stored in the
      platform's env settings (never reused from dev).
- [ ] `INVINCIBLE_AGENT_ROUTING=1` set.
- [ ] `invincible db upgrade` run once against the new database as the
      migrate role (the image does this at startup when
      `INVINCIBLE_MIGRATE_DB_URL` is set).

**After cutover**

- [ ] `GET /health` → `{"service":"Invincible","status":"ok",…}`.
- [ ] `https://<domain>/` serves a valid certificate; `HEAD /` → `200`.
- [ ] Register a throwaway account, log in, confirm the session cookie is
      marked `Secure` in the browser.
- [ ] Connect a BYOK provider for that account and complete a real
      `/v1/chat/completions` round-trip; confirm `x-invincible-*` headers
      name the serving credential.
- [ ] Garbage `Authorization: Bearer` on `/v1/models` → `401` (auth gate
      armed; there is no anonymous path).
- [ ] `/mcp` without a token → `401` with the RFC 9728 challenge pointed at
      your domain.
- [ ] Pair `invincible harness connect` from a laptop against the
      deployment, approve a staged command, and confirm the dashboard
      shows **Agent: online** and the Machines page lists the laptop
      (name, platform, capabilities). If it stays offline, check the
      proxy's WebSocket/idle-timeout behavior (§5) before anything else.
- [ ] `code_search` + `process_list` round-trip through `/mcp` against
      the paired machine; `screenshot` answers `unavailable` until an
      agent with Chrome is connected (agent-only by design).
- [ ] `expose_port` round-trip: stage + confirm a dev-server port, fetch
      the public `/t/{token}/` URL from outside, then `tunnel_close` it
      and confirm the URL 404s. Verifies the routing flag, WS streaming,
      and the proxy's `/t/` no-buffer behavior (§5) in one pass.
- [ ] `invincible doctor` against the production DSN: secrets present,
      schema at head, DSN masked.
- [ ] Delete the throwaway account's data if you do not want to keep it.

**Ongoing**

- [ ] Keep one instance running (no autoscaling), and re-run
      `invincible db upgrade` on every release that ships a migration.
- [ ] Back up `INVINCIBLE_CREDENTIAL_KEY` and `INVINCIBLE_OWNER_SECRET`
      somewhere you can restore them from.
- [ ] Revoke stale MCP clients with `invincible oauth list` /
      `oauth revoke <client_id>`.

---

## 8. Related docs

- [SECURITY.md](SECURITY.md) — threat model, auth realms, the two-role
  database model (§8), the agent-routing mandate (§10), known limits.
- [CONFIGURATION.md](CONFIGURATION.md) — every environment variable and the
  CLI reference.
- [MCP_PROTOCOL.md](MCP_PROTOCOL.md) — connecting MCP clients to the
  deployed URL.

