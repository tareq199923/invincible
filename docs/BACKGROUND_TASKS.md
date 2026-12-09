# Background tasks — design and status

Background tasks let a logged-in user start an **agent turn that runs on
the server with no browser attached**. This document is the status and
design record for the feature: what ships, what the next steps are, and
the decisions each step makes.

Status legend: **Shipped** (code + tests + docs landed) ·
**Implemented** (in the working tree; commit pending) · **Planned**
(designed here, not started).

| Step | Scope | State |
|---|---|---|
| 1 | Plan-mode task runner (server-side, no browser) | **Shipped** (F32) |
| 2 | Dashboard UI: start, status, result page, Stop | **Shipped** (F33) |
| 3 | Durable per-tool-call checkpoints (progress tracking) | **Shipped** (F34) |
| 4 | Mutating tools + durable approvals | **Shipped** (F35) |
| 5 | Restart-safe task records + owner Retry | **Shipped** (F37) |
| 6 | Opt-in unattended auto mode | **Implemented** (F42) |

Steps 1-3 are packaged together in the 0.6.2 release (migration
`0018`). Step 5 adds migration `0019` (`background_tasks`).

Step 4 is shipped in slices. Slice A (the durable groundwork) shipped as
`d9852ec`; Slice B (the runner's suspend/approve/deny/timeout path)
shipped as `4a77a39`. Slice C (the dashboard surfaces: start with a mode,
owner detail cards, the cross-workflow approvals page, and the decision
route) and Slice D (the approval-requested audit row, webchat preview
escaping, and final docs pass) shipped as part of `2680979`. The whole
step rode the 0.6.3 release.

---

## How it works today (Steps 1-3)

```text
POST /dashboard/background-tasks   (cookie realm)
  -> validate task/model/mode, resolve BYOK, enforce the per-user cap
  -> registry.start(user_id, run_background_task(...))   # in-process
       -> chat_service.prepare_chat(...)                # one chat session
       -> webchat_agent.run_agent_turn(mode=request mode) # SAME loop as webchat
            -> core/router.py::_iter_attempts           # THE failover loop
       -> harness_bus: workflow.started / completed / failed
       -> the answer lands in the chat session whose id IS the workflow id
```

Rules that must not drift:

- **One failover loop.** Background tasks call `prepare_chat` +
  `run_agent_turn`; they never re-implement attempt sequencing.
- **Plan mode is read-only by construction.** The model is offered read
  tools only. A mutating call is denied immediately
  (`"approval not supported yet"`) and the staged token is popped.
- **Manual pauses; auto is opt-in and still paired-machine-only.** Manual
  stages every mutating call for an owner decision. Auto skips the pause
  only when the operator enables it and the start/retry carries an
  acknowledgement; execution still validates first and still runs
  through `execute_staged(..., require_executor=True)`.
- **Metadata only.** Events carry previews (200 chars) and tool names.
  Audit rows carry the workflow id and mode — never task text, commands,
  paths, or results.
- **Owner-scoped.** A foreign workflow id is indistinguishable from an
  unknown one (identical 404 body).
- **Single instance.** The registry, the running cap, and the in-process
  task handles live in the worker (see `docs/DEPLOYMENT.md`).

### Step 3 — durable checkpoints

`background_task_checkpoints` (migration `0018`) records one row per
**successful** tool call: tool name, call id, SHA-256 of the args, result
size. Never args, paths, commands, or result content.

This is **progress tracking, not resume**. Nothing replays a tool call,
and a lost checkpoint never fails a task (the checkpointer is
best-effort). Step 5 is where "what happens after a restart" is decided.

---

## Step 4 — mutating tools + durable approvals (Slices A-D)

### Goal

A background task may call a **mutating** tool (`execute_bash`,
`write_file`, `edit_file`, and the agent-routed computer-use tools). The
action is **staged, not executed**: the task suspends until the owner
approves or denies it from the dashboard.

### Why the slow approval path exists

Two approval paths already exist in the codebase and are deliberately
separate:

| Path | Store | Lifetime | User |
|---|---|---|---|
| Fast | `PendingActionStore` (in-memory unless `INVINCIBLE_PERSIST_PENDING_ACTIONS=1`) | 10 minutes | A browser holds the request open (webchat manual mode, `/mcp`) |
| Slow | `pending_actions` row with `suspended_workflow_id` + `deadline` | row TTL up to 24h (Step 4 passes 1h); effective window 29 min | A human answers later, possibly after a restart |

`core/harness_approvals.py` (H5) implements the slow path — until Step 4
it had no production caller. Slice B wired the first one: a `manual`
background task suspends on that path instead of the browser fast path.
It is not a new approval system: it reuses `harness_approvals`,
`pending_actions`, and `tool_executor` as they are. Slice C adds the
owner-facing dashboard surfaces; the only writer of a decision is still
the runner, which atomically claims the row and executes it exactly once.

### Flow

```text
run_agent_turn(mode="manual", durable=DurableApprovalAdapter)
  -> model calls a mutating tool
  -> tool_executor.staged_call_args(name, args)          # schema scrub
  -> tool_executor.prepare_staged_action(name, args)     # denylist FIRST
  -> no paired executor?                                  # D3, before staging
       -> {"status": "unavailable"} back to the model; no row, no event
  -> durable.window_open()?                               # D6, before staging
       -> inside the safety margin: no row; internal approval_timeout;
          the workflow fails "approval timed out"
  -> ApprovalStore.suspend(workflow_id, action_type, args,
                           owner_subject, ttl_seconds=3600)
       -> one pending_actions row + approval.requested event
       -> ApprovalWaiter.register(token, durable=True) BEFORE the runner yields
  -> the runner WAITS on the in-process rendezvous, bounded by the task clock
  -> owner opens the workflow detail page and approves (Slice C)
       -> POST .../approvals/{token} resolves the waiter; it never claims
          or executes the action itself
       -> the runner's ApprovalStore.resolve(token, approve=True)
          atomically claims the row (DELETE ... RETURNING) -> staged record
       -> tool_executor.execute_staged(record, executor,
                                       require_executor=True)
       -> approval.resolved event; the turn continues
  -> every exit (approve, deny, timeout, cancel, error) purges any
     remaining row for this workflow
```

### Decisions

**D1 — Modes.** `plan` is the default and stays read-only. Step 4 added
`manual` (mutating tools, approval-gated). Step 6 adds **opt-in `auto`**
(F42): it skips the approval pause and executes validated mutating tools
through the unattended direct path, but only when the operator sets
`INVINCIBLE_BACKGROUND_AUTO=1` and the start/retry request carries
`acknowledge_auto: true`. Auto never stages a `pending_actions` row and
never emits an approval event. Core accepts `plan`, `manual`, and `auto`;
any other mode raises `BackgroundTaskError` before preparation runs (the
endpoint also rejects it).

**D2 — One execution path.** `execute_staged(record, executor, *,
require_executor=False)` is the single execution half (extracted from
`confirm_action` in `b883560`; Slice A added `require_executor`). Slice B
extracted the validation half into `prepare_staged_action(name, args)`
(validate + deny, no store) and the wire response into
`staged_response(record, token)`. Both fast-path writers (webchat's
`tool_dispatch.stage_mutating` and the `/mcp` staging helpers) and the
slow path call them; the slow path passes `require_executor=True`.
`stage_mutating` and the slow path also scrub model args through
`staged_call_args(name, args)` before validating: `execute_bash` keeps
only `command`, because its 30s command timeout is a server default,
never a model-supplied value (the `/mcp` handler never passes one). The
agent loop sees a narrow `DurableApprovalSource` seam (`stage` / `wait` /
`resolve`) and never talks to `pending_actions` directly.

**D3 — Agent routing is required for mutating background tasks.** On a
hosted deployment, a confirmed background action executes on the **server
host** unless `INVINCIBLE_AGENT_ROUTING=1` routes it to the owner's
paired machine. The slow path therefore refuses machine-mutating actions
when no executor exists **before staging**: `executor_required_reason`
answers `{"status": "unavailable", "reason": ...}` to the model, with no
pending row, no approval event, and no browser wait. The workflow
completes normally so the model can explain the limitation. Execution is
still defense-in-depth: `execute_staged(..., require_executor=True)` also
answers `unavailable` instead of falling back to local execution
(`build_agent_executor` returns `None` when routing is off). A background
task must never be a way to run commands on the shared host.

**D4 — Ownership of the pending row.** `pending_actions` carries the
owner inside the JSONB `args` (`_OWNER_SUBJECT_KEY`), stripped on
resolve. That stayed as-is: Step 4 itself needed no schema change.
(Step 5 adds migration `0019` for task records, not for approvals.)
Owner-scoped listing and purge filter on the same key. A dedicated
indexed `owner_user_id` column is not part of Step 4.

**D5 — Deny is a tool result, not a task failure.** A denial feeds
`{"status": "declined"}` back to the model exactly like the fast path,
so the model can adapt or explain. Only a timeout or a cancellation
fails the workflow.

**D6 — Bounded, task-aware wait.** A background approval has its own
TTL, `BACKGROUND_APPROVAL_TTL_SECONDS = 3600`, passed explicitly to
`ApprovalStore.suspend` (the store's default stays 24h because a
suspended task holds a slot). The row TTL is only an upper bound: the
real window is `effective_approval_deadline(...)` = the earlier of the
row deadline and `task_started_at + BACKGROUND_TASK_TIMEOUT_SECONDS -
APPROVAL_SAFETY_MARGIN_SECONDS` (30 min − 60 s = 29 min). No approval may
*start* an execution inside that final minute, so a short command still
fits before the task's wall-clock timeout. The bound is enforced in three
places, all returning the same outcome:

- **Before staging:** `window_open()` refuses to create a row at all and
  records the internal `approval_timeout` event; the workflow fails with
  `"approval timed out"` and no `approval` event or row exists.
- **While waiting:** `ApprovalWaiter.wait_decision` is capped by the
  remaining task time, so the runner wakes and fails even if the row TTL
  is longer.
- **At the route:** a decision past the effective deadline gets the same
  404 as an unknown token, and the runner's clock remains authoritative.

On expiry the waiter answers `None`, the runner deletes the row, and the
workflow fails with the distinct `"approval timed out"` message. The
dashboard hides cards past the same cutoff; that page calculation is
advisory only, never the enforcement point.

**D7 — Cancelling cleans up.** Cancelling a suspended task deletes its
pending rows before the workflow fails, so no approval can later be
approved against a dead task. The same `finally` purge runs on every
other exit: approve, deny, timeout, error, and normal completion.

**D8 — The cap.** `MAX_RUNNING_PER_USER = 2` counts every live task, **including a
suspended task waiting for approval**. A suspended task keeps its slot
until it is approved, rejected, cancelled, or its approval expires, so
there is no separate suspended allowance and no new registry state.
Answering or cancelling a waiting task frees its slot, so a user cannot
deadlock their own queue. Decision (project owner, 2026-11-18): a
separate allowance (`MAX_SUSPENDED_PER_USER`) was considered and
deliberately not adopted; revisit it only if waiting on approval proves
too blocking in practice.

**D9 — Events and audit.** `approval.requested` and
`approval.resolved` ride the existing workflow bus, metadata only (tool
name and decision — never the command, path, args, or content). A
timeout emits `workflow.failed`. Staging writes
`background_task.approval_requested` (`workflow_id`, `action`;
`resource_type=background_task`, `resource_id=workflow_id`), and the
owner's decision writes `background_task.approval_decided` with
`workflow_id`, `action`, and `approved`. The decision row records the
owner's **choice, not execution** — the row can expire or be purged
before the runner claims it, so a 202 response is not proof that anything
ran; the `approval.resolved` event and the tool result are. The
blocked-tool path audits `background_task.tool.blocked` with the tool
name and call id only. There is no `_resolved` audit row, and no audit
row ever carries a token, command, path, or content.

**D10 — Single instance.** The wait is an in-process future in
`ApprovalWaiter` (the same rendezvous webchat uses), resolved by the
dashboard endpoint; the server is single instance by design. The
**persisted row** is the durable record; a restart does not resume the
task (that is Step 5's decision) and startup purges orphaned suspended
rows.

### Dashboard surfaces (session realm only — Slice C, implemented)

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/dashboard/workflows` | This account's workflows. Task rows show the derived status and an "N awaiting approval" count; no commands, paths, tokens, or file contents. |
| `GET` | `/dashboard/workflows/{workflow_id}` | Owner-only task detail. Full `execute_bash` command; full `edit_file` old/new; `write_file` path + byte count + 500-character preview. Renders the Approve/Deny cards when a visible approval exists and polls every 3 s while running or awaiting approval. Identical 404 for foreign and unknown ids. |
| `GET` | `/dashboard/approvals` | Cross-workflow "waiting for you" page. Metadata only (workflow id, tool type, requested/effective deadline) and deliberately **no decision buttons** — decisions happen on the owner detail page. |
| `POST` | `/dashboard/background-tasks/{workflow_id}/approvals/{token}` | `{"approve": true\|false}` → 202 `{"ok": true, "approved": ...}`. Owner-scoped; unknown, foreign, already-resolved, wrong-door, expired, and past-the-effective-deadline tokens share one 404 body. It only wakes the runner's waiter; the runner claims and executes. |

The detail page and its HTMX fragment are sent with
`Cache-Control: no-store`; the list and approvals pages are too. Cards
are only rendered for rows inside the effective deadline, and
`awaiting approval` is derived from those visible rows only. `write_file`
keeps its 500-character preview and total byte count; every other detail
is untruncated.

**Display safety.** The whole detail string — on the owner detail page
and in the bounded webchat default preview — is passed through
`visible_controls`: newline and plain space survive, tab becomes `\t`,
and every Cc/Cf/Co/Cs/Cn/Zl/Zp character plus every non-ASCII space
becomes `<U+XXXX>`. This covers bidi overrides/isolates, zero-width
characters, BOM, soft hyphen, line/paragraph separators,
NBSP/em/ideographic spaces, private use, surrogates, and unassigned code
points. An `execute_bash` card whose raw command contains any character
above U+007F adds "Contains non-ASCII characters; check the command for
lookalikes." That warning is dashboard-only; the webchat preview does not
add it, so homoglyphs (for example Cyrillic `а` for ASCII `a`) remain a
residual webchat risk — the preview escapes invisible and control
characters, not visually confusable letters.

There is **no per-workflow JSON approvals list route**; the pages above
are the surfaces. The fast webchat and `/mcp` approval paths keep their
existing semantics; only the webchat preview's display escaping changed.

The `inv_` API key realm never reaches these routes. Decisions require
the live in-process waiter registered with `durable=True`; a fast-path
door or a token with no runner is an identical 404 and leaves the row
untouched.

### Slices

| Slice | Work | Gate |
|---|---|---|
| A | Durable groundwork: atomic single-use `ApprovalStore.resolve`, owner-scoped listing/purge, startup purge, `execute_staged(require_executor=True)` | **Shipped** (`d9852ec`); unit pins |
| B | Shared validation extraction (`staged_call_args` / `prepare_staged_action` / `staged_response`) + runner `manual` lifecycle: suspend, wait, approve, deny, timeout, cancel, purge; metadata-only events | **Shipped** (`4a77a39`); `tests/test_background_tasks.py` |
| C | Endpoints + dashboard list/approve/deny; owner scoping; identical 404s; effective-deadline display; `background_task.approval_decided` audit | **Implemented** (uncommitted); `tests/test_background_tasks_ui.py` |
| D | `background_task.approval_requested` audit (workflow-scoped resource id) + webchat preview `visible_controls` escaping + final `docs/SECURITY.md` / roadmap pass | **Implemented** (uncommitted); `tests/test_background_tasks.py`, `tests/test_webchat_agent.py` |

---

## Step 5 — restart-safe task records (shipped)

Step 3 records what a task *did*; Step 5 records that a task *exists*.
Option A shipped: durable metadata-only records and an explicit owner
Retry, with no replay.

- Table `background_tasks` (migration `0019`): `workflow_id` (PK),
  `user_id`, nullable `session_pk` (`ON DELETE SET NULL`), `mode`,
  `status`, `created_at`, `started_at`, `finished_at`. The task text
  stays in the chat session; the row never stores text, commands, paths,
  args, answers, or free-form error text.
- Statuses: `running`, `completed`, `failed`, `cancelled`,
  `interrupted`. `awaiting approval` is derived UI state, never stored.
- Start inserts `running` before `registry.start`; a failed insert fails
  closed (503) and a failed schedule closes the row `failed` (503). The
  row is linked to the chat session best-effort after `prepare_chat`.
- Every terminal runner path closes the row exactly once
  (`UPDATE ... WHERE status = 'running'`). A user Stop writes
  `cancelled`; a graceful lifespan shutdown writes `interrupted`.
  Record-write failures are logged and never mask the task result.
- Startup sweep marks every stale `running` row `interrupted` with a
  `finished_at` before serving, and logs the count. Terminal rows are
  untouched. There is a tiny crash window between the runner writing its
  terminal event and its row write; the sweep deliberately does not
  reconcile events.
- The Workflows list merges durable rows with event workflows (deduped
  by workflow id, owner-scoped) and the detail page shows the
  `interrupted` badge plus a **Retry** button only for an interrupted
  task whose original text is still readable from the session.
- Retry is not a resume. `POST
  /dashboard/background-tasks/{workflow_id}/retry` starts a NEW task with
  the original text and mode, a new workflow id, a new durable row, and a
  fresh approval window. The old row and timeline are untouched; no
  checkpoint, approval, or token is reused. Unknown and foreign ids share
  the same 404; a non-interrupted task is 409; missing text is 409 and
  starts nothing. Start and retry audit rows are metadata-only. Retrying
  an `auto` task also requires a fresh `acknowledge_auto: true`.
- Event timeline divergence: a shutdown-interrupted task keeps the
  existing `workflow.failed` / `error="cancelled"` event (no new event
  string); the durable row is the authoritative `interrupted` state.

Option B (real resume) remains out of scope: it must decide what to do
with a tool call that was *started* but not recorded (checkpoints are
written on success only), and it must survive the 30-minute wall clock
and the provider failover semantics.

---

## Step 6 — opt-in unattended auto mode (implemented, F42)

### Goal

A user can choose `auto` on the Workflows start form (or Retry an
interrupted auto task). The same agent loop and tool set as `manual` run
without the per-action approval pause.

### Gates

Auto is deliberately hard to turn on:

1. **Operator switch.** `INVINCIBLE_BACKGROUND_AUTO=1` must be set on the
   server. Unset means the Workflows page hides the option and the
   endpoint rejects `mode: "auto"` with a clear 400.
2. **Per-run acknowledgement.** Every start **and every Retry** must send
   the literal JSON boolean `"acknowledge_auto": true`; the UI renders a
   warning and a checkbox. A truthy string does not count. Retry starts a
   new unattended run, so the old consent does not carry over.
3. **Paired machine for mutations.** Auto never falls back to the server
   host. `execute_staged(..., require_executor=True)` answers
   `{"status": "unavailable", "reason": ...}` when no paired agent
   exists, exactly like manual's execution half. Computer-use tools are
   agent-only and answer unavailable without a paired machine.
4. **Denylists still run first.** `prepare_staged_action` is the same
   validation gate manual uses; a blocked command never reaches the
   execution half.

### Flow

```text
run_agent_turn(mode="auto", unattended=True)
  -> model calls a mutating tool
  -> tool_executor.staged_call_args(name, args)          # schema scrub
  -> tool_executor.prepare_staged_action(name, args)     # denylist FIRST
       -> ToolBlocked: {"status": "blocked"} to the model; nothing runs
  -> no durable row, no approval event, no browser wait
  -> tool_executor.execute_staged(record, executor, require_executor=True)
       -> executor present: runs on the owner's paired machine
       -> no executor: {"status": "unavailable"}; never local
  -> background_task.tool.executed audit row (metadata only)
```

The webchat auto path is untouched: it still stages in
`PendingActionStore` and calls `confirm_action`, where a self-host may
execute locally. Background tasks pass `unattended=True`, which selects
the direct branch instead.

### Residual risk

Auto is the highest-risk background mode: prompt injection or a
misleading task can turn a read into shell commands, file writes, or
computer input with no human check. Denylists are speed bumps, not a
sandbox. Enable it only where every account is trusted, or on a
single-user self-host, and keep `INVINCIBLE_AGENT_ROUTING=1` plus a
paired agent so mutations stay on the user's own machine. The 30-minute
wall clock, per-user cap, Stop, checkpoints, and 25-iteration cap are
unchanged; a restart still does not resume the task.

---

## Out of scope

- `auto` **enabled by default** or enabled without per-run
  acknowledgement (see Step 6).
- Multi-instance / distributed task execution (the platform is
  single-instance by design).
- Email or webhook notifications for a pending approval (no mail
  infrastructure exists; the dashboard is the surface).
- Replaying tool calls from checkpoints.
