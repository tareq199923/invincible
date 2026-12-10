# PROGRESS.md — session diary (committed, kept short)

> Read at clock-in, update at clock-out. This is the cross-session memory.
> Active feature lives in `feature_list.json` (WIP=1: only one `active`).

## Current State

- 0.6.4 released 2026-12-10: version bump `00dc20f`, tag `v0.6.4`,
  Release workflow run `48548274939` (build + PyPI publish green).
  PyPI carries 0.6.4; scratch-venv verification passed (`--version`,
  `status --help`, `connect --help`, `import invincible.main`). Hosted
  production `/health` verification is pending the platform redeploy.
  This release carries F41 (shared execution core) and F42 (opt-in
  background auto), plus the F30 drop and docs.
- F42 (background tasks: opt-in unattended auto mode) is committed as
  `ca7ddef`, pushed to `origin/main` as `4e85f59` (with the PROGRESS
  docs commit), and the `Tests` workflow is green on `4e85f59`. Auto is
  off unless `INVINCIBLE_BACKGROUND_AUTO=1`, and
  every start/retry must send the literal `acknowledge_auto: true`.
  Production: `settings.background_auto_enabled()`; the endpoint carries
  `auto` through `_BACKGROUND_MODES`, validates switch + ack on both
  start and Retry, and preserves auto in the new task record.
  `core/background_tasks.py` accepts plan/manual/auto and passes
  `unattended=(mode == "auto")` into `run_agent_turn`; `webchat_agent`
  adds a direct auto branch that runs `prepare_staged_action` (denylist
  first) then `execute_staged(record, executor, require_executor=True)` —
  no pending row, no token, no approval event, and no server-host
  fallback. The webchat auto path is untouched. UI: the Workflows form
  hides auto unless the switch is on and shows a warning + ack checkbox;
  Retry of an auto task re-asks; the detail/list pages show the mode.
  Audit: `background_task.tool.executed` is metadata only (`workflow_id`,
  `action`, `call_id`, `mode`, `ok`). Tests: 8 new (3 runner auto, 2
  endpoint gates/success, 2 UI, 1 Retry auto); full suite 2351 passed /
  11 skipped / 1 deselected (398.73s); `ruff check .` clean; clean-state
  5/5 (build, tests, feature-list state, no artifacts, PROGRESS.md
  updated).
- F41 (shared per-call execution core) is committed as `b5276f8` +
  `367538d`, fast-forwarded into local `main` (`367538d`, ahead of
  `origin/main`, unpushed; branched from `684900a`; clean-state
  5/5: build, tests, feature-list state, no artifacts, PROGRESS.md
  updated). Behavior-
  preserving extraction in `core/webchat_agent.py` only (+65/−48): a
  turn-local `_run_parsed_call(item, outcome)` now holds the single
  `_execute_call` wiring (same 12 context arguments) used by both the
  parallel-read batch and the sequential branch, and a pure
  `_invalid_call_outcome(item)` owns the invalid-JSON and unknown-tool
  outcome shapes verbatim. Announcement order stays per-branch (parallel:
  all calls before execution; sequential: after validation, before
  execution); invalid/unknown calls still emit no `tool_call`; sequential
  events still yield live so manual approvals precede the waiter block;
  `_execute_call`, rule gates, logs, persistence and tool sets untouched.
  Verification: goldens 15/15 with fixtures byte-identical (`git status
  tests/golden` empty), rules 27/27, combined 42 passed (10.80s), `ruff
  check .` clean, full suite 2343 passed / 11 skipped / 1 deselected
  (673.15s) — exactly the F40 baseline. No eval/ablation changes.
- F40 (F39 follow-ups, tests and docs only) is committed on branch
  `harness-rule-switches` as `f731cf8` (docs + feature entry) and
  `f567e30` (tests + fixture 08), not pushed or merged (clean-state
  5/5: build, tests, feature-list state, no artifacts, PROGRESS.md
  updated). Three review fixes, zero production changes
  (`git diff a11fb59 -- invincible/` is empty):
  (1) docs — the "### Harness rule switches" section now sits after the
  pre-existing "The secrets are **independent**" and "`/v1/*` requests
  authenticate ..." paragraphs, so nothing existing sits under the new
  heading; `git diff main -- docs/CONFIGURATION.md` is 29 insertions /
  0 deletions (five env rows + the section), and no existing line moved
  or changed.
  (2) all-rules-off backstop — `test_identical_calls_with_guards_on_close_early`
  (control) scripts the SAME `execute_bash` command every round with all
  rules ON: the request after the third identical call is offered no
  tools and total tool calls equal `REPEAT_LIMIT` (3).
  `test_identical_calls_with_all_rules_off_stop_at_iteration_cap` runs
  the same script with all five rules OFF: every request but the last
  offers tools, tool calls equal `MAX_TOOL_ITERATIONS + 1` (current
  behaviour; the off-by-one was not touched), the last request is the
  closing no-tools call, and no `harness_rule_fired` lines appear. The
  older differing-command cap test is unchanged.
  (3) golden 08 — `_normalize` now replaces only a `tool_result`
  preview's `Valid tools: ...` list with `<valid-tools>` (narrow regex;
  no other field touched), and `test_unknown_tool_is_an_error_result`
  first asserts the raw error list equals the request's offered tool
  names as a set AND in order, then compares the normalized trace.
  Fixture 08 was regenerated alone with `UPDATE_GOLDEN=1`; fixtures
  01-07 and 09-15 are byte-identical (`git diff --stat a11fb59 --
  tests/golden/sse/` shows only 08, 1 insertion / 1 deletion).
  Mutations: dropping `git_status` from the plan-mode valid list made
  the dynamic set assertion fail (`tests/test_sse_golden.py:437`);
  forcing the repeat guard always-OFF made the control test fail
  (`tests/test_harness_rules.py:536`, tools still offered on request
  four). Both reverted with `git checkout -- invincible/`; status clean.
  Verification: `tests/test_harness_rules.py` (27) + golden (15) = 42
  passed three consecutive runs (10.32s / 12.75s / 10.62s); golden
  15/15 without `UPDATE_GOLDEN`; `ruff check .` clean; full suite 2343
  passed / 11 skipped / 1 deselected (416.13s) — the 2341 baseline plus
  the two new tests.
- F39 (ablation switches for the five optional live-loop heuristics) is
  committed on branch `harness-rule-switches` as `47aa508` (not pushed,
  not merged; branched from local `main` at `b5d1cad`, which includes
  F38; clean-state 5/5: build, tests, feature-list state, no artifacts,
  PROGRESS.md updated). New pure registry
  `core/harness_rules.py` (`RULES`, `rule_ids()`, `get_rule()`; unknown
  ids raise `KeyError`) names five default-on switches:
  `repeat_guard`/`INVINCIBLE_RULE_REPEAT_GUARD`,
  `look_guard`/`INVINCIBLE_RULE_LOOK_GUARD`,
  `explore`/`INVINCIBLE_RULE_EXPLORE`,
  `fanout`/`INVINCIBLE_RULE_FANOUT`, and
  `parallel_reads`/`INVINCIBLE_RULE_PARALLEL_READS`.
  `Settings.harness_rule_enabled(rule_id)` reads each variable live via
  `_env_flag` (unset/garbage = ON; `0`/`false`/`off` case-insensitive =
  OFF). `run_agent_turn` reads all five once per turn into `rule_on` and
  gates only the trigger/effect of each rule; OFF skips that rule alone
  and the loop's iteration cap, approvals, policy gate, denylists,
  ownership checks, argument validation, and per-mode tool sets stay
  unswitchable. Each firing emits exactly one metadata-only INFO line,
  `harness_rule_fired rule=<id> mode=<plan|manual|auto> iteration=<n>
  <counter>` (counters: `repeat_count`, `identical_look_count`,
  `explore_reads`, `fanout_reads` + `fanout_planes`, `read_batch`); no
  tool names, args, paths, commands, or results. With no env vars set,
  the 15 golden SSE traces pass unchanged; with all five set to `1`
  they also pass. New `tests/test_harness_rules.py` (25): parsing
  (unset/garbage/off variants), unknown id, per-rule OFF, all-off
  iteration-cap termination, a 20-turn isolation matrix (each rule OFF
  leaves the other four firing), exact firing logs, and a docs-drift
  check against `docs/CONFIGURATION.md`. Mutation checks (each reverted
  with `git checkout -- invincible/`, tree clean after every one):
  repeat gate always-ON → `test_repeat_guard_off_keeps_tools_after_three_identical_calls`
  failed; look gate always-ON → `test_look_guard_off_keeps_loop_open`
  failed; explore gate always-ON → `test_explore_off_never_calls_run_explore`
  failed; fan-out gate always-ON → `test_fanout_off_never_calls_run_fanout`
  failed; parallel gate always-ON → `test_parallel_reads_off_runs_sequentially`
  failed. Verification: new suite 25 passed three consecutive runs
  (~4.7s each); `ruff check .` clean; `python -m json.tool
  feature_list.json` valid; full suite 2341 passed / 11 skipped / 1
  deselected (412.45s) — the 2316 baseline plus the 25 new tests.
- F38 (golden SSE characterization traces) is committed on branch
  `golden-sse-traces` as `627ce20` (not pushed, not merged; clean-state
  5/5: build, tests, feature-list state, no artifacts, PROGRESS.md
  updated). New `tests/test_sse_golden.py` + 15 fixtures under
  `tests/golden/sse/` pin the browser-facing
  `POST /dashboard/chat/stream` contract before the planned agent-loop
  refactor: 15 scenarios compare the full normalized event list (names,
  order, payload keys and stable values), offered tool lists, and
  loop-injected closing notes. Fixtures were captured ONCE from
  unmodified code with `UPDATE_GOLDEN=1` (off by default, refuses when
  `CI` is set); normal runs only compare and print a unified diff.
  Six one-line production mutations were each caught by the matching
  scenario: `REPEAT_LIMIT` 3->4, `MAX_TOOL_ITERATIONS` 25->26,
  `done.execution` key rename, parallel-read branch disabled (event
  order alone stayed the same, so an event-based concurrency assertion
  was added, then it failed with `TimeoutError`),
  `EXPLORE_TRIGGER_CONSECUTIVE_READS` 4->5, and a repeat-guard closing
  note wording change. Every mutation was reverted with
  `git checkout -- invincible/`; `git status` showed no production
  changes. Verification: new suite 15 passed three consecutive runs
  (~5s each); `ruff check .` clean; full suite 2316 passed / 11
  skipped / 1 deselected (402.23s), i.e. the prior 2301 baseline plus
  the 15 new tests.
- F37 (Step 5 restart-safe background task records) is committed/pushed to
  `main` as `bb170ae` (clean-state 5/5: build, tests, feature-list state,
  no artifacts, PROGRESS.md updated).
  New migration `0019` + `core/task_records.py`: `background_tasks`
  stores workflow id, owner, nullable session link (`ON DELETE SET
  NULL`), mode, status, and timestamps — metadata only, never task text,
  commands, paths, args, answers, or free-form errors. Start inserts
  `running` before scheduling (insert failure → 503 and nothing starts;
  scheduling failure closes the row `failed`; the per-user cap is
  re-checked after the insert). Every terminal runner path closes the row
  once: `completed`/`failed`, user Stop `cancelled`, graceful shutdown
  `interrupted`; record-write failures are logged and never mask the
  result. The lifespan sweep marks stale `running` rows `interrupted`
  before serving (a stale schema warns, never crashes). The Workflows
  list merges durable rows with event workflows (deduped, owner-scoped,
  event counts preserved); the detail page shows the interrupted badge,
  a restart note, and Retry only when the session text is readable;
  terminal rows suppress approval cards, and `/dashboard/approvals`
  defensively skips them. Retry (`POST
  /dashboard/background-tasks/{workflow_id}/retry`, JSON content type,
  body optional) is a NEW task with the same text and mode — the old
  row, timeline, approvals, checkpoints, and tokens are untouched.
  404 is identical for unknown/foreign; 409 for non-interrupted; 409 for
  missing/oversized text with nothing started; 400 without a provider.
  Docs updated (BACKGROUND_TASKS, ARCHITECTURE, ROADMAP, HARNESS_PLAN,
  TESTING, AGENTS, CHANGELOG) and F37 is `passing`. Verification:
  focused suite 101 passed (background runner/UI, dashboard workflows,
  migration 0019, task records, lifespan); migration 0019 5 passed;
  `ruff check .` clean; `python -m json.tool feature_list.json` valid;
  `tests/test_docs.py` + `tests/test_db_dialect.py` 22 passed; full suite
  2301 passed / 11 skipped / 1 deselected (388.28s); slow
  `tests/test_wheel_contents.py` 1 passed (46.97s).
- F36 docs-accuracy pass done and committed/pushed to `main` as `fd9f621`
  (clean-state 5/5). Every changed number was re-derived from
  code: registry **35**, MCP **34**, webchat **31**, loop cap **25**,
  migration head **0018**. `docs/ARCHITECTURE.md` now states 17 plan
  tools / 31 manual+auto webchat registry tools, cap 25, and migration
  0018; `docs/MCP_PROTOCOL.md` and `docs/TESTING.md` state 34 MCP tools;
  `docs/HARNESS_PLAN.md` is re-stamped 2026-11-27 with a verification
  command and head 0018; `docs/BACKGROUND_TASKS.md` marks Step 4 shipped.
  Verification: `python -m json.tool feature_list.json`, `ruff check .`,
  `tests/test_docs.py` (13 passed), and the slow
  `tests/test_wheel_contents.py` (1 passed). Clean-state checklist 5/5 —
  build, tests, feature-list state, no artifacts, and commit all pass.
- 0.6.3 shipped 2026-11-24 (tag `v0.6.3`, release commit `08e14d4`):
  F35 Step 4 is on PyPI. The Release workflow build/smoke gate passed,
  the scratch-venv install reports 0.6.3, and hosted production
  `/health` reports 0.6.3.
- F35 Slice C+D committed and pushed to `main` as `2680979` (with
  CI-only test fixes `d57f720` and `0a45f2a`; latest CI run
  `45392514319` is green): a `manual` background task now has a full
  dashboard approval loop. Start accepts `mode=plan|manual` (plan
  default; `auto`/non-strings 400) and requires `approval_store` for
  manual. `POST /dashboard/background-tasks/{workflow_id}/approvals/{token}`
  is owner-scoped, JSON-only, checks the effective deadline, resolves the
  `durable=True` waiter door, and audits
  `background_task.approval_decided` (`workflow_id`, `action`, `approved`
  only); unknown/foreign/already-resolved/wrong-door/expired tokens share
  one 404 body and the runner still performs the single atomic claim.
  `/dashboard/approvals` lists the owner's waiting actions metadata-only
  (no tokens/args/buttons); `/dashboard/workflows` counts only visible
  rows; the owner detail page shows full `execute_bash`, full `edit_file`
  old/new, and `write_file` path + bytes + 500-char preview, escaped by
  `visible_controls` with the non-ASCII lookalike warning, and sends
  `no-store`. Staging now writes
  `background_task.approval_requested` (`workflow_id`, `action`;
  `resource_type=background_task`, `resource_id=workflow_id`) through
  `_audit_tool`; there is still no `_resolved` audit row. The webchat
  default `approval_detail` preview also passes through
  `visible_controls` (display only; fast-path semantics unchanged). The
  real window is `min(row deadline, task_started + 1800s - 60s)`,
  enforced before staging, in the bounded wait, and at the route (page
  is advisory). No schema/migration change; webchat/`/mcp` fast paths
  keep their behavior (webchat now passes `durable=False` explicitly).
  Tests: new `tests/test_background_tasks_ui.py` (17), rewritten
  no-executor runner test, requested-audit/resource-scope pins, webchat
  preview escaping, window/deadline/waiter-door coverage. `ruff check .`
  clean; FULL suite 2262 passed / 11 skipped / 1 deselected (416.22s, 40
  warnings, Windows, PostgreSQL on 127.0.0.1:5433). Clean-state checklist
  5/5 — build, tests, no artifacts, feature-list state, and clean commit
  all pass.
- Docs-accuracy baseline verified at `b883560` (2026-11-17) from code and
  tests, not from older prose: **35** registry tools, **34** exposed over
  MCP, **31** in webchat; agent-loop cap **25**
  (`webchat_agent.MAX_TOOL_ITERATIONS`); explore **8 iterations / 300
  words**; fan-out width **4**, **4 iterations/step**, **150 words/step**;
  background tasks **30 min / 2 per user**; injection budget **3000**
  tokens; **17** harness event types; migration head **0018**. Design facts
  to keep straight: memory is **four stores** (conversation / facts /
  continuity / context builder) and they are never merged; there are
  **two loops** (provider failover in `router._iter_attempts`, agent
  tool-use in `webchat_agent`); `/mcp` is the **control plane** and the
  paired agent is the execution plane; the continuity interruption note is
  failure awareness, not self-critique; background checkpoints are
  **progress tracking, not resume**. F36 cleared the stale docs that were
  tracked here (`ARCHITECTURE.md`, `MCP_PROTOCOL.md`, `TESTING.md`).
  Local working notes: `.zcode/pattern-map/` (git-ignored).
- Background tasks Step 3 done (`passing` as F34): durable per-tool-call
  checkpoints. New table `background_task_checkpoints` (migration
  `0018`, mirrored in `core/db.py`): one row per SUCCESSFUL tool call,
  metadata only (tool name, call id, SHA-256 of the args, result size;
  never args, paths, commands, or result content), dense per-session
  `seq`, `UNIQUE(session_pk, seq)` + `UNIQUE(session_pk, call_id)`, and
  an `(user_id, workflow_id, seq)` index. New
  `core/task_checkpoints.py` (`TaskCheckpointStore.record/latest/
  history`): `record` refuses a session the user does not own, assigns
  `seq` under a per-session advisory lock, and is idempotent on
  `call_id`. It returns `created` and `conflict`: a repeat of the same
  call id with the same tool + args hash is a silent retry; a reused id
  with a different tool or args logs a metadata-only warning and the
  new call is NOT stored. `_digest` now also catches `RecursionError`
  (deeply nested data falls back to a fixed `<undigestable TYPE>`
  placeholder instead of crashing). Wiring: `background_tasks.
  _make_checkpointer` builds the callback (None without an engine or
  session, so fake-`prepare_chat` unit tests run as before) and
  `run_agent_turn` gained an optional `checkpointer=` argument, called
  only for `ok` results and best-effort (a failure logs the tool name +
  exception class only; plan-mode tools are read-only so losing one
  checkpoint never kills a task). This is progress TRACKING, not
  resume: nothing replays a tool call. Tests: new
  `test_task_checkpoints.py`, `test_background_checkpoint_wiring.py`,
  `test_migration_background_task_checkpoints.py`; `test_db_dialect.py`
  lists the new table; `test_cli_update.py` gained an autouse fixture
  that keeps the fake 99.0.0 release out of the real
  `~/.invincible/update-check.json` (unrelated hygiene, commit it
  separately if you want a clean Step 3 diff). Verification: `ruff
  check .` clean (run as `venv\Scripts\python.exe -m ruff`, ruff is not
  on PATH); `git diff --check` clean apart from two LF/CRLF warnings;
  focused checkpoint run 67 passed; FULL suite 2,217 passed / 11
  skipped / 1 deselected (429.59s, 40 warnings, Windows, PostgreSQL on
  127.0.0.1:5433). Known and left alone (outside Step 3): when a
  provider omits tool-call ids, `webchat_agent.py` falls back to
  `call_{len(turn)}`, so id-less parallel calls share one id; the
  collision warning now makes that visible but the fallback is not
  changed. Committed as `45520ac` (feature), `15fc215` (tests),
  `0414677` (docs), `3f49512` (test credential-key fix) on
  `background-tasks-ui` (PR #26, CI green on 3.10-3.14). F34 is now
  `passing` in `feature_list.json`; F35 (Step 4: background tasks with
  mutating tools + durable approvals) is `planned` and not started.
- F33 done (`passing`): background tasks dashboard UI (Step 2 of 5). The
  Workflows page accepts tasks up to 8,000 characters, shows task status,
  and links to a result page with the first user message and safely rendered
  final answer. The result fragment polls every 3 seconds while active and
  stops at a terminal state; owners can cancel running tasks, with one
  metadata-only cancellation audit entry. Task lookups are user-scoped and
  unauthorized IDs return the same 404 response as unknown IDs. Added
  dashboard/UI regression tests for result rendering, fragment isolation,
  and cancellation polling. Verification: `ruff check .` clean; focused
  run 204 passed / 1,999 deselected; full suite 2,191 passed / 11 skipped /
  1 deselected
  (421.59s, 40 warnings). Commits `cca7d2d` (result page) and
  `bea7d69` (tests); F33 state set to `passing` in `feature_list.json`.
- F32 done (`passing`): background plan-mode agent tasks (Step 1 of 5).
  New `core/background_tasks.py` (BackgroundTaskRegistry keyed by
  `user_id`, `MAX_RUNNING_PER_USER = 2`, 30-minute wall-clock cap) runs
  `prepare_chat` + `run_agent_turn(mode="plan")` through the single router
  failover loop, emits metadata-only `workflow.started`/`completed`/
  `failed` events (input/output previews bounded to 200 chars), maps
  timeout / cancellation / `ChatError` to distinct failure text, and
  persists the answer in the chat session whose id IS the workflow id.
  New `endpoints/tasks.py` (`POST /dashboard/tasks`, cookie realm only)
  rejects non-plan modes, empty/oversized tasks and missing providers
  before starting, enforces the per-user cap with 429, writes one
  metadata-only audit row (`background_task.started`; workflow id + mode,
  never task text), and returns `202 {"workflow_id": ...}`.
  `endpoints/byok.py` gained `byok_attempt_source_for(engine, ...)` (the
  request-bound function now delegates to it). An unexpected approval
  event denies and pops the staged token, then fails the workflow. Tests:
  new `tests/test_background_tasks.py` (14). `ruff check .` clean; FULL
  suite 2178 passed / 11 skipped / 1 deselected (Windows; re-run on the
  final tree: 6m59s). Commits `5e373ba` (core), `2e08f42` (byok),
  `777984f` (endpoint + tests), `64dcb76` (docs), `c6f2dc1` (exactly-one
  audit-row assertion). Clean-state checklist 5/5 ticked.
- Release 0.6.1 prep (release task, no feature flip): `invincible/__init__.py`
  bumped from 0.6.0; the release carries F31 (CLI update awareness + upgrade
  UX) plus the docs/landing switch to `pip install -U invincible-ai` and the
  real `harness service restart`. `tests/test_wheel_contents.py` now probes
  `connect --help` and `status --help` (the 0.5.x README promise), and
  `docs/RELEASING.md` describes the same gate. Gates: `ruff check .` clean;
  FULL suite 2164 passed / 11 skipped / 1 deselected (Windows, embedded
  PostgreSQL on 127.0.0.1:5433, 7m48s); packaging smoke test
  `pytest -q -m slow tests/test_wheel_contents.py` passed in 110 s with the
  wheel reporting 0.6.1. Published from tag `v0.6.1` (commit `3fd5f28`)
  via the trusted-publisher dispatch: build 38 s + publish 28 s green;
  PyPI JSON reports 0.6.1 with wheel + sdist. Verified from a scratch venv
  outside the repo: `invincible --version` → 0.6.1, `connect --help`,
  `update --check` → "Up to date (0.6.1)", and `--help` shows "Keep it
  current". Hosted production `/health` already reports 0.6.1 (Railway
  auto-deployed the main push, including migrations `0016`/`0017`).
- F31 done (`passing`): CLI update awareness + upgrade UX.
  `invincible/core/updates.py` holds the pure PyPI-payload → newest-release
  resolver plus a 24h cache at `~/.invincible/update-check.json` (atomic,
  best-effort writes; corrupt/expired/future entries ignored). `cli.py`
  adds `_install_kind` (pip/pipx/uv/editable/container), a 2 s silent
  `_maybe_notify_update` notice on `login`/`connect`/`doctor` (stderr only;
  opt-out `INVINCIBLE_NO_UPDATE_CHECK`; skipped for CI, non-TTY, editable
  checkouts, containers), a `status` client block (CLI version, install
  channel, the executable that actually ran, cached update line), a
  channel-aware `update` that prints post-upgrade steps and delegates to
  pipx/uv instead of mutating managed envs, `update` surfaced under
  "Keep it current" in `--help`, and a real
  `harness service restart` (systemd/launchctl/schtasks). README,
  CONFIGURATION, RELEASING, SECURITY §15, the landing page, `/docs`
  install guide, and the machines empty state now use the idempotent
  `pip install -U invincible-ai` command and document one upgrade command
  per channel. Tests: new `tests/test_updates.py` plus additions to
  `test_cli_update.py`, `test_cli_harness.py`, `test_cli.py`, `test_docs.py`
  (the wheel smoke probe now exercises `connect --help` and
  `status --help`). `ruff check .` clean; FULL suite 2164 passed / 11
  skipped / 1 deselected (Windows, default 5433 test DB). Pre-existing
  untracked `.vscode/settings.json` left untouched. Clean-state checklist
  5/5 ticked. Committed as `a47f458`.
- Release 0.6.0 prep (release task, no feature flip): `invincible/__init__.py`
  bumped from 0.5.1 (never tagged or uploaded); the wheel template gate now
  pins `phone.html`, `workflows.html`, `workflow_detail.html` and every
  static asset; `AGENTS.md` migration head corrected to 0017. Gates:
  `ruff check .` clean; FULL suite 2125 passed / 11 skipped / 1 deselected
  against the embedded PostgreSQL 18 cluster on 127.0.0.1:6755 after
  rebuilding the stale `invincible_test` schema (it predated migration
  0017); packaging smoke test `pytest -q -m slow
  tests/test_wheel_contents.py` passed in 66 s. Tagged `v0.6.0` (commit
  `5ea75e2`), pushed, and published through the Release workflow (run
  `39761731546`: build 45 s + publish 27 s, both green). PyPI now serves
  0.6.0; verified by installing it into a scratch venv outside the repo
  (`invincible --version` → 0.6.0, `harness connect --help` works).
  `docs/RELEASING.md` and `docs/ROADMAP.md` record the release.
  Hosted production is still on 0.5.1: Railway's newest production
  deployment is `055e322` (2026-10-20), so the pushes did not trigger a
  deploy (production deploys are manual). Clean-state checklist 5/5
  ticked. Committed as `e7f0c4d`.
- F28 done (`passing`): `docs/HARNESS_PLAN.md`
  is now a verified status document. It separates live phases from dormant
  modules (`run_workflow`, hydration, `harness_router.handle_tool_call`,
  `ApprovalStore` have no production caller), corrects the stale facts
  (34 MCP tools, 17 event types, 3000-token injection budget, `websockets`
  is a core dependency, `workflow_events` has no `seq` column, agent paths
  are `invincible/agent/*`), and recorded the then-missing Workflows page
  (now built by F29). A staged machine action now emits
  `approval.requested` (metadata only: tool name,
  subject, action; never token/command/path/content); `confirm_action`
  still emits `approval.resolved`. `docs/MCP_PROTOCOL.md` section 8 now
  documents the WS-first relay (4401 auth close, 20 s heartbeat, WS result
  frame, poll fallback) and the read-only `/harness/events` inspector.
  `ruff check .` clean; focused 54 passed; FULL suite green (2118
  passed / 11 skipped / 1 deselected on the F28-only tree; an earlier run
  hit 20 transient pg_trgm failures, the clean rerun passed). Committed on
  `main` after the F05 merge (`011ec2c`); F05 stage 2 is `b28b775`.
- Bookkeeping done (`passing`): F29 flipped `active` → `passing` (it was
  already pushed as `f2021d9`; `origin/main` == `f2021d9`) and F05 flipped
  `planned` → `passing` after rescoping it to the lexical seam hardening
  that actually shipped (`60dfa8f` + `b28b775`, merged `011ec2c`); the
  vector/embedding half is now tracked as F30 (`planned`). F05's
  verification command was corrected to the tests that actually cover its
  stages (`test_retrieval.py` + `test_phase4_schema.py` + `test_memory.py`
  — the old `test_memory.py` alone missed both stages).
  `docs/HARNESS_PLAN.md` no longer claims nothing reads `workflow_events`
  (F29 reads it back); `docs/ROADMAP.md` states the F05 lexical stages
  landed while the vector/embedding backend stays deferred. `ruff check .`
  clean; F05 slice 54 passed, F29 slice 41 passed, FULL suite 2125 passed
  / 11 skipped / 1 deselected (Windows, default 5433 test DB). An earlier
  run's 7 failures were DB-concurrency artifacts from an overlapping
  focused run against the same `invincible_test` database; all 81 passed
  in isolation. Clean-state checklist 5/5 ticked. Committed as
  `ef13140`.
- F29 done (`passing`): `workflow_events` now has a nullable `user_id`
  (migration 0017, backfilled from `sessions.client_session_id`), the bus
  persists the event's owner, and live fan-out events carry `user_id`.
  New `core/workflow_store.py` reads owner-scoped timelines;
  `GET /dashboard/workflows` + the detail page render metadata-only
  summaries (never task text/tool output/paths), and a foreign or unknown
  workflow id returns the same 404. Nav link + templates added.
  `ruff check .` clean; targeted 63 passed (7 dashboard, 16 CLI/migration,
  40 bus/MCP); FULL suite 2116 passed / 11 skipped / 1 deselected.
  Committed as `f2021d9` and pushed (`origin/main` == `f2021d9`); local
  `invincible_test` got the additive
  `user_id` column/index because `create_all` does not ALTER old tables.
- F05 done (`passing`): the `RetrievalService` seam is hardened while
  lexical stays the default. Stage 1 (`60dfa8f`) tokenizes query text
  Unicode-aware into quoted prefix terms (so `postgres` still finds a
  stored `PostgreSQL`) and ranks by per-kind recency half-lives (task
  14d, fact 45d, decision 60d, preference 90d). Stage 2 (`b28b775`) adds
  a typo-tolerant `pg_trgm` fallback: only when strict AND finds no rows,
  up to six tokens of length >= 5 each get one `<%` candidate branch
  (migration `0016` installs the extension + the content trigram index);
  `INVINCIBLE_MEMORY_FUZZY=0` restores the Stage 1 formula exactly.
  Merged as `011ec2c` (PR #25). The feature entry was rescoped to the
  shipped lexical scope — no semantic/vector backend landed, and that
  half is now tracked as F30 (`planned`). `ruff check .` clean; the F05
  slice (retrieval + phase-4 schema + memory) is green.
- F22 done (`passing`): the desktop companion face now mirrors voice
  listening/speaking. The webchat orb's existing `onState` posts
  `listening`/`speaking`/`idle` to a new session-cookie
  `POST /dashboard/voice/state` (display-only; voice-off 503; no
  job/result/DB write). `AgentRegistry` keeps one latest-wins `_voice`
  slot per user with a 30s TTL, wakes a held poll, and the endpoint
  pushes WS-first (`{"type":"voice_state",...}`) then drops only the
  relayed `voice_id` so a newer signal survives; WS-less agents get the
  additive `voice_state` field from `/agent/poll`.
  `runner.handle_voice_state` forwards to `overlay.set_speaking(...)` +
  `face(...)`; the overlay adds `listening` (wide attentive eyes) and
  `speaking` (narrowed eyes + pulsing mouth) to
  `FACE_STATES`/`FACE_WIRE_STATES`, with a 300s child-side watchdog
  that also releases the homing pause. `chat.html` serializes signals
  before the `turnActive` guard and sends an idle beacon on pagehide.
  Text remains canonical; typed turns and voice-off servers signal
  nothing, and a missing/dead overlay never breaks the agent. Tests:
  225 focused passed; FULL suite 2088 passed / 11 skipped / 1 deselected
  (Windows, default 5433 test DB). `ruff check .` clean; clean-state
  checklist 5/5 ticked. Committed as `c03a501`.
- F27 done (`passing`): mode-aware reply shape + clean speech text. The
  old one-size-fits-all "reply in a few lines" tail is gone:
  `webchat_agent.py` now composes `TOOL_GUIDE` (verify + file:line) with
  `PLAN_REPLY_GUIDE` (detailed ordered steps, files/commands, risks,
  verification, `End with the plan`), `MANUAL_REPLY_GUIDE` (outcome
  first, no routine tool narration), or `AUTO_REPLY_GUIDE` (1-3 short
  sentences, no play-by-play/restatement/optional background), plus a
  shared `REPLY_SAFETY` rule that never trims warnings, errors, denials,
  or failed verification. `voice-orb.js` adds `speechText()` before both
  TTS paths: fenced code becomes "Code is in the chat.", while inline
  code, links/URLs, headings, bullets, blockquotes, and emphasis markers
  are cleaned; `chat.html` still speaks the verbatim bubble text through
  the cleaned helper. No tool, approval, protocol, auth, or persistence
  change. Tests: 105 focused passed; FULL suite 2076 passed / 11 skipped
  / 1 deselected (Windows, default 5433 test DB). `ruff check .` clean;
  clean-state checklist 5/5 ticked. Committed as `9404f99`.
- F26 done (`passing`): overlay work-area docking + opt-in DPI. The
  companion face and parked pointer now dock on the PRIMARY monitor's
  work area (screen minus the real taskbar) instead of the virtual-
  desktop bounding-box corner, which can be empty space when monitor
  heights differ. New pure helpers: `work_area()` (`SPI_GETWORKAREA`,
  `None` off Windows/on failure), `dock_area()` (validates the work
  area is positive and inside the virtual screen, returns it with
  `OVERLAY_WORKAREA_LIFT`; junk/missing/out-of-desktop falls back to
  the old `vrect` + `OVERLAY_DOCK_LIFT`), and `shift_rect()` (absolute
  rect -> child canvas space). `dock_corner`/`face_box`/`pointer_home`/
  `pointer_at_home` take an optional lift; `_run_window` uses
  `drect`/`dock_lift` for the face, home, dock, and hover checks. The
  runner's pre-action dwell now seeds from the same `dock_area` +
  `pointer_home(..., lift)` so the glide estimate matches the child.
  DPI is strictly opt-in: `settings.overlay_dpi_aware()` owns
  `INVINCIBLE_OVERLAY_DPI_AWARE` (`1`/`true`/`on`/`yes`; default off),
  and `overlay_main` calls the best-effort per-monitor-v2 ->
  per-monitor -> system-aware setup before Tk starts only when set.
  No tool, registry, approval, or model-visible surface changes; a
  missing work area is a strict no-op. Docs: CONFIGURATION overlay row
  (work-area dock + fallback) and new DPI row, TESTING F26 pins.
  Tests: seven overlay helper/settings pins (lift override, multi-
  monitor empty corner, one-screen 24px rise, fallbacks, negative
  origin canvas shift, live shape, DPI opt-in) plus the runner's
  work-area dwell seed. `ruff` clean; audit 11/11; targeted 166 passed;
  FULL suite 2075 passed / 11 skipped / 1 deselected (Windows; CI-shaped
  passwordless test DSN + `PGPASSWORD`). Live click-through and the
  multi-monitor glide-vs-click check were not run (no paired desktop
  session). Clean-state checklist 5/5 ticked. Committed as `262746b`.
- F25 done (`passing`): `open_app` launch wait (Tier 2a follow-up of the
  repeat-app efficiency plan). New optional
  `window`/`wait_kind`/`wait_label`/`timeout_ms` on `open_app` using
  `look_at_screen`'s selector/wait vocabulary (launch default 8000 ms,
  cap 10000; `timeout_ms` alone is ignored). `look_call_args` gained
  `default_ms`/`wait_window`; `normalize_computer_args` validates and
  stages the wait spec (raw selector + resolved kind/label/timeout/flag)
  and is idempotent under the agent's Wall 2 re-normalization;
  `_look_walk` polls for the selected window itself when `wait_window`
  (a bare selector is ready as soon as the window exists; controls may
  still be rendering); `_computer_act` merges the first look payload
  flat into the `ok` launch result (look `status` dropped, launch fields
  win, `verified: false` kept) and degrades to `ready: false` + `note`
  when the readiness read fails (the app did open). Plain
  `open_app(name, args)` is unchanged in behavior, result shape, and
  staged shape; look's 3000 ms default and wire shape are untouched.
  Guidance: `COMPUTER_EFFICIENCY` prefers one-call
  `open_app(window=..., wait_kind/wait_label=...)` with
  `look_at_screen`'s wait as the already-open fallback; plan stays
  read-only; F13/F14/F17 preserved. Docs: MCP_PROTOCOL open_app section,
  ROADMAP MCP + Dashboard rows, ARCHITECTURE environment_note sentence,
  SECURITY §12 readiness-snapshot note. Tests: wait-arg
  normalization/idempotency, merge shape + drift pins, plain launch
  never reads, timeout/reader-failure honesty, stage→confirm forwarding,
  look helper/schema pins, webchat guidance pin; MCP/webchat goldens
  updated additively. `ruff` clean; targeted 141 passed; FULL suite 2074
  passed / 11 skipped / 1 deselected (Windows); live Windows checks:
  launch+filter matched Notepad's text field (C12) and the bare-selector
  mode returned `ready` with 20 controls. Clean-state checklist 5/5
  ticked (build, tests, feature list, no artifacts, PROGRESS).
  Committed as `4574e36`.
- F24 done (`passing`): Tier 1 lean-turn computer-use guidance (repeat-app
  efficiency plan). New `COMPUTER_EFFICIENCY` constant in
  `core/webchat_agent.py`, appended to the manual/auto `environment_note`
  guidance in both executions (local + agent): capability ladder
  (open_url/open_app or CLI launch/deep link > press_keys > look_at_screen
  + C-id click > pixel/vision guessing), 3+ deterministic-step batching
  into one `execute_bash` script with in-script waits (hard-to-undo steps
  stay out), cold-app window waits via
  `look_at_screen(window=process:..., wait_kind/wait_label=...)`, the
  launch/focus -> process:/title: -> stable anchor -> keyboard-first ->
  one verify playbook, and one final look instead of a look after every
  action. Reconciliation stays explicit: a C-id click still needs its
  grounding look (ids go stale on a re-read) and a fresh look follows a
  screen change. Static `MODE_SYSTEM_PROMPTS`, plan-mode read-only
  guidance, F13/F14/F17 wording, tool schemas/goldens, approvals, and
  agent/runner code are untouched; the user's overlay WIP stayed
  unstaged. Tests: three new pins in `tests/test_webchat_agent.py`
  (manual/auto x local/agent ladder + batching + cold-app + playbook +
  final-look; plan read-only; F13/F17 preservation). Docs: ARCHITECTURE
  webchat agent-modes sentence + ROADMAP webchat row clause. `ruff`
  clean; audit 11/11; targeted 83 passed; FULL suite 2065 passed /
  11 skipped / 1 deselected (Windows). Clean-state checklist 5/5 ticked.
  Committed as `f3bf22f`.
- CI fix (`98cba4e`, follow-up to F23): the F23 commit accidentally
  swept in one uncommitted `runner._overlay_delay_fn` hunk from the
  work-area docking branch (`overlay.dock_area`/`work_area`) without
  the matching `overlay.py` helpers, so CI run #320 fell back to the
  0.35s base dwell and failed
  `test_overlay_delay_fn_covers_planned_flight` on all five Pythons.
  Reproduced on Linux (WSL Ubuntu 26, Python 3.14, PostgreSQL 18):
  `dwell 0.35 < flight 0.8956`; reverted the hunk to
  `overlay.pointer_home(vrect)`. The user's work-area overlay WIP
  (`overlay.py`, `test_overlay.py`, uncommitted) stays untouched —
  re-apply the dock-aware dwell when that feature lands. CI-exact
  Linux run (coverage): 2061 passed / 5 skipped / 1 deselected.
  Committed as `98cba4e`; pushed; CI run #321 pending.
- F23 done (`passing`): `look_at_screen` window targeting + readiness
  wait (Tier 2a of the repeat-app efficiency plan). New pure helpers:
  `look_window_target` (`process:spotify`, `title:<substring>`,
  `pid:<n>`, or a bare process/title; foreground by default),
  `look_window_match` (process basename, so a player's changing track
  title no longer breaks the target), `look_wait_match` (kind + a
  case-insensitive collapsed-label substring), `look_call_args`
  (wait defaults 3000ms, caps 10000, ignored without a filter), and
  `look_window_label` for honest timeout notes. The isolated child
  walk now resolves the window and re-walks in place every 0.15s
  until a control matches; the payload adds `window`
  `{title,process,pid}`, `ready`, `matched`, `waited_ms`, and a
  `note` on an empty/timeout read. A timeout is a `status: "look"`
  result (last walk + `ready:false`), not an error. Named targets
  prefer the foreground match, then the largest visible window;
  process names come from `QueryFullProcessImageNameW` (no new dep).
  Runner forwards only the supplied args; dispatch/webchat/MCP pass
  the job args through. Regression guard: F14 `_look_result_key`
  drops `waited_ms` (timing noise) so unchanged-screen detection
  still fires; `harness_tools` keeps the wait-kind enum literal and a
  pin test ties it to `LOOK_KIND_NAMES`. Docs: MCP_PROTOCOL (args,
  result, truncated/wait caveat), SECURITY (readiness is not a
  lock), ROADMAP. Live-verified: process-targeted read (brave.exe,
  117 controls), wait hit `C1` in 264ms, 300ms miss → `ready:false`
  + note, malformed pid refused. `ruff` clean; targeted 187 passed;
  FULL suite 2055 passed / 11 skipped / 1 deselected. (Two later
  reruns lost random DB-backed tests to another session truncating
  `invincible_test` — 8 then 7 unrelated failures, each green in
  isolation.) Clean-state checklist 5/5 ticked. Committed as
  `2c6a570`.
- F21 done (`passing`): overlay pointer + companion face — the single
  gliding head split in two. `agent/overlay.py`: the moving piece is a
  cursor-like pointer (classic up-left arrow, tip = hotspot, so an
  announce lands the TIP on the action pixel) carrying the pink robot
  face (two eyes, a wink slash, a zigzag mouth), and every F16 effect
  moves with it (Bluey flights, landing tap via `press_scale` + land
  ring, coordinate bubble, 18pt typing glyphs, fading trail drawn
  under it). The stationary piece is a web-style squircle face,
  `OVERLAY_FACE_PX` 110, shifted `OVERLAY_FACE_SHIFT_LEFT` 52 left of
  the dock corner (toast lane clear); glow + ring are squircle
  polygons (a circular glow crossed the corners); face eyes draw at
  `OVERLAY_FACE_EYE_SCALE` 1.5 so the Bmax proportions hold; the shine
  nudged up-left out of the enlarged eye; the face owns every Item-7
  state (working squint / searching sweep / happy bounce in place /
  error X / sleeping / 60s doze). Eyes follow the travelling pointer,
  then the real mouse once it rests (`face_gaze_target`). The parked
  pointer waits `OVERLAY_PARK_GAP` 14 beside the face (`pointer_home`);
  the runner dwell estimator seeds from the same helper
  (`_OVERLAY_HEAD_PX` → `_OVERLAY_POINTER_PX`, `_overlay_note_head` →
  `_overlay_note_pointer`). Retired with the head: `OVERLAY_HEAD_PX`,
  `head_radii` + squish/hover-grow constants, `tip_alpha`,
  `teardrop_points`. Choreo/IPC verbs, the `Overlay` API, the face
  `face` verb semantics and headless latency untouched. Recorded, not
  changed: a direct target still never restamps the dock quiet clock
  (a settled pointer re-docks a frame after landing). Pins:
  squish/teardrop/tip-alpha tests retired; new squircle-sampler,
  tip-anchored arrow + pointer-face-parts (linear under press), face
  box + park geometry, happy bounce, gaze-target tests; the dock test
  now proves the face shift + park non-overlap; dwell pins updated in
  `test_computer_use.py`. Docs: CONFIGURATION + TESTING rows
  retargeted. Live-verified on this machine with a temp stdin harness +
  screenshots (parked pair / face working/happy/error / mid-flight
  trail + bubble / landing ring / typing glyphs / re-park), child
  stderr clean. `ruff` clean, 85 passed `tests/test_overlay.py`, full
  2044 passed / 11 skipped / 1 deselected. Clean-state checklist 5/5
  ticked. Committed as `3ea34d9`.
- F20 done (`passing`): overlay Bmax restyle — the desktop Tk face now
  wears the web skin's character. `agent/overlay.py`: the berry-blue
  palette is gone; `OVERLAY_SHELL_MID #0d142a` / `OVERLAY_HEAD_OUTLINE
  #4d5b83` / `OVERLAY_EYE_FILL #ff5fa6` are copied verbatim from the
  web `robot-head.js` DEFAULTS and pinned against it; derived shades
  renamed (`shell_shades()`; `OVERLAY_BERRY_*`/`OVERLAY_HEAD_FILL`
  deleted, `OVERLAY_GLOW_FILL` rides the LED pink, ring left = pink /
  right = slate trim, bubble = navy + pink label). Eye art: the eyes
  are LED blocks now (`create_rectangle`, not ovals) with a stippled
  bloom behind each block (web-style pink bloom), and the happy/
  sleeping arcs, error X, blink, sweep, and glance behaviour are
  untouched; the fat stippled halo became a two-layer neon rim (faint
  dithered band at 1.20× + crisp 2px pink edge ring at 1.06×); the
  type glyphs ride the LED pink (slate-on-grey was near-invisible).
  Two live-harness finds fixed in the same spirit: (1) the trail had no
  aging, so a settled head's trail collapsed onto its own face — a
  stray dot between the new pink eyes; the trail items now draw UNDER
  the head (behind it while gliding, hidden when settled); (2) the
  `OVERLAY_GLOW` kill switch was dead (the tick re-showed the glow
  after creation parked it) — the tick now respects it. Recorded, not
  changed: a direct target never restamps the dock quiet clock, so a
  settled (>5s-old) head re-docks a frame after landing (matches the
  documented "settles back to a screen-corner dock"); the clock counts
  from the child's start / last tour launch. Face semantics
  (`face_kind`/`face_geometry`, the `face` verb) and the runner driving
  loop are untouched. Pins: `test_shell_look_helpers` (renamed) + new
  `test_overlay_wears_the_web_bmax_skin` (overlay constants == the web
  DEFAULTS hexes read from `robot-head.js`, frozen trio, ring/glow
  derivations, no berry stragglers). Docs: TESTING §3 row for
  `test_overlay.py`, CONFIGURATION row names the skin. Live-verified on
  this machine with a temp stdin harness + screenshots (idle / working
  squint / searching sweep / happy / error X / sleeping arcs / click
  bubble + ring / type glyphs / mid-glide trail), child stderr clean.
  `ruff` clean, 82 passed `tests/test_overlay.py`, full 2041 passed /
  11 skipped / 1 deselected. Clean-state checklist 5/5 ticked.
  Committed as `55cc955` (pushed).
- F19 done (`passing`): web Bmax face — robot-heads 0.3.0 ported into
  the web UI as one readable vanilla asset (`/static/robot-head.js`,
  ~2,090 lines; MIT header keeps the upstream commit `58ebf64` +
  © Fayaz Ahmed) exposing `RobotHead.{mount, mountAll, states, shapes,
  flashMs, defaults}` + the controller lifecycle
  (`setState`/`flash`/`poke`/`setPaused`/`destroy`). The default skin IS
  the Bmax look: a `bmax` squircle preset (squarer corners, deeper
  body), navy `#0d142a` shell / `#4d5b83` trim / `#ff5fa6` LEDs, a new
  energy-driven glow wash over the bezel and a flatter front plate
  (`plateDome`); burst timings 1200/1800ms mirror the Tk overlay's
  constants, bursts expire to idle the same way, and
  `prefers-reduced-motion` parks the loop on the still pose.
  `chat.html`: posed 112px hero still on the empty state + a 30px head
  beside the composer status line, driven by the existing turn
  lifecycle (thinking → speaking → searching/working by tool name →
  listening on approval; happy/error bursts; orb states mapped through
  a new fail-silent `onState` hook in `voice-orb.js`; `turnActive`
  keeps the orb off the face while a turn runs). `phone.html`: the
  64px face replaces the flat dot (send + hop reactions, orb yields
  while send is disabled); the assistant bubble dot is pink `#ff5fa6`
  and the dead `.baymax-dot-lg` rule is gone. Three finds while wiring:
  a partial `{yaw,pitch,roll}` hero pose NaN'd the floor-shadow
  gradient (pose overrides now normalise against the rest pose);
  file:// masked JS errors, so verification ran on HTTP-served stub
  renders (Jinja render + headless Edge: both heads mount,
  `canvases=2 heads=2`, zero console errors; the phone page's layout
  numbers identical to the pre-change page; all nine states checked
  against the reference); and the burst revert stranded the head on its
  pre-burst state, so bursts now expire to idle. New:
  `tests/test_web_face.py` (9 static pins: provenance/API/states, skin
  defaults, overlay-timing + idle-expiry parity, reduced-motion
  parking, chat + phone wiring, orb hook, dot colour, scope confined
  to chat+phone). Docs: TESTING §3 row. `ruff` clean, 106 passed
  verification command / 187 passed target slice, full 2040 passed /
  11 skipped / 1 deselected. Clean-state checklist 5/5 ticked.
  Committed as `0d75650` (pushed).
- Item-8 done (`passing`): overlay lifecycle hygiene — test spawn guard +
  retry cooldown. **A1 (tests can never pop a head):** new autouse
  `overlay_spawn_guard` in `tests/conftest.py` forces
  `INVINCIBLE_OVERLAY=0` and replaces `Overlay.start` with a recorder
  that refuses to spawn (delegates to the real no-op off Windows); the
  recorded attempts are asserted empty at teardown, so a test that tries
  to spawn fails loudly. Measured before/after on this machine
  (image-aware count: one logical head = venv redirector + real
  interpreter): pre-guard `pytest tests/test_look_at_screen.py` spawned
  pair 14176→11836 and the 5-file slice spawned 17524→12908 +
  4940→11168 (all exited); post-guard the 6-file slice spawned ZERO over
  a 90s watch, and the full suite left the process table byte-identical
  (only the live agent's 12948→11120). A deliberately-spawning temp test
  failed at teardown with "test attempted to spawn a real overlay head"
  (self-check; file deleted). **A2 (lifecycle):** (1) cooldown defect
  fixed — `ensure_overlay` now stamps `_OVERLAY_RETRY_AT` BEFORE every
  spawn attempt (a child that dies right after a good spawn bypassed
  the 60s cooldown and respawned once per job) and `stop_overlay`
  clears the stamp so an intentional stop (WS→poll fallback) respawns
  immediately. (2) Orphan (head outliving a dead parent) NOT
  reproduced: a windowless probe with the exact Popen kwargs saw EOF at
  +1.9s and both processes exited; the real Tk pair spawned by pytest
  exited ~2s after the parent; a 5-minute watch after the 88-test slice
  saw nothing linger; a product-path `Overlay.start()` probe
  (`start: True`, no `stop()`) exited on EOF — the earlier "orphan ≥90s"
  reading was the live agent's own pair (next). No watchdog added. (3)
  "Two heads under one agent" = the venv `Scripts\python.exe`
  redirector: every spawn is shim + real interpreter (12948→11120;
  255,200 B shim vs 106,208 B base, distinct sha256) — not a bug, no
  fix. (4) In-process double-spawn race: impossible by construction
  (sync `ensure_overlay`, one event loop, sequential WS→poll fallback) —
  documented, no fix. (5) Two defensive hardenings for the
  parent-death path (pinned): a full inbox can no longer silently drop
  the EOF quit (makes room by dropping the oldest message) and
  `_destroy_window` suppresses destroy+quit so a teardown hiccup cannot
  kill the tick loop. New pins: 8 in `tests/test_overlay.py` (reader
  EOF quit, full-inbox quit, destroy-window never raises, job paths
  never attempt a spawn, guard refusal + cooldown stamp, live-handle
  reuse, cooldown survives fast child death, stop clears cooldown).
  Docs: TESTING §2 documents the guard; the CONFIGURATION row is
  unchanged (no env change). `ruff` clean, 169 passed 6-file slice,
  full 2031 passed / 11 skipped / 1 deselected. Clean-state checklist
  5/5 ticked. Committed as `41271df` (pushed).
- Item-7 done (`passing`): overlay face v1 — the head shows what the
  agent is doing. `agent/overlay.py`: pure single-slot `face_kind`
  (working/searching persist until replaced, happy 1.2s + error 1.8s
  bursts expire to idle, sleeping derived after 60s quiet, junk/unknown
  reads idle, never raises) + absolute-px `face_geometry` (idle IS the
  frozen eye constants incl. cursor tracking, working squint + lift,
  searching ±5px sine sweep, arc windows for happy, X strokes for
  error, flipped arcs for sleeping) + `face_blink` (0.16s sine, every
  4.4s, squashes ry only) + `face_apply` (wire → slot; bursts stamp
  their end on the child's own clock); the child draws it with 6 new Tk
  items (2 arcs + 4 X strokes, parked off-window when unused) stacked
  below trail/bubble/rings/glyphs; new `{"type":"face","state":...}`
  IPC verb with the stdin allowlist extracted to `_INBOUND_TYPES` (that
  was a silent-drop trap) + an `Overlay.face()` sender. `agent/runner.py`:
  `execute_job` is now a thin face wrapper over `_execute_job` (start →
  working, look_at_screen → searching, ok → happy, error/blocked/
  unavailable → error, raise/cancel → idle) + `handle_handoff` → happy;
  `_overlay_face` reads the live handle only (a face never spawns a
  head), `_result_face` claims happy only for a named non-failure
  status (junk results draw the error). No new env var, zero registry
  surface, headless latency unchanged, idle look byte-identical.
  New pins: 13 in `tests/test_overlay.py` (resolver matrix incl. junk /
  sleeping / burst expiry, idle-draw equality, shape bounds + head
  containment, blink period, wire slot, allowlist, sender, runner
  sequence/raise/cancel/headless/burst-replaces-working, handoff happy).
  Live-verified on this machine with a temp stdin harness + screenshots
  (idle, blink, working, sweeping, happy, error, sleeping; sweep
  measured 10px peak-to-peak vs 0–1px idle, still awake at 58s quiet,
  sleeping at 63s, child stderr clean). Docs: CONFIGURATION
  `INVINCIBLE_OVERLAY` row now names the face. `ruff` clean, 112 passed
  overlay/computer slice, full 2023 passed / 11 skipped / 1 deselected.
  Clean-state checklist 5/5 ticked. Uncommitted — commit on user's word.
- Item-4b done (`passing`): fly-click fixups (4 review findings + claim
  honesty). (1) Click effects anchor at the clicked point — pure
  `overlay.effect_anchor` (grid→pixel) + `state["bubble_xy"]`: `_draw`
  centers the ring on its spawn point and the bubble on the anchor
  while the head glides home (runner sends settle before effect, and
  the choreo idle-home had often launched the head home when a late
  click landed); land rings still spawn at the head and tour bubbles
  still follow it. (2) Bluey pointer warp — `_computer_pointer` /
  `_computer_warp` (GetCursorPos/SetCursorPos on the SendInput api,
  never-raise) wrapped around click, scroll, drag, and the
  type_text/press_keys focus click; bare type/press + open_app/url
  untouched; results unchanged. (3) `choreo_take_control` also clears
  `home_requested` so a real action never re-homes after landing.
  (4) Look tour points seed `_OVERLAY_HEAD_PX` via `_overlay_note_head`
  (suppressed) closing the Item-1c cross-path dwell gap; settle still
  resets to None. Decisions recorded: settle→effect order kept
  (cosmetic once anchored); Item-6 "muted" claim corrected (the
  `isMuted` gate is fail-silent but unwired; voice-off is
  server-gated) + SECURITY §14/PROVIDERS notes; dead
  cancelHold/data-hold-ms left (attribute pinned); stale last-commit
  line fixed. New pins: 1 in `tests/test_overlay.py` (effect_anchor
  pure) + 8 in `tests/test_computer_use.py` (save→act→warp order ×3,
  focus-click warp, bare-type no-touch, raising-warp ok, broken-api
  never-raise, byte round-trip), plus 2 extended (take_control flag,
  look head seed). `ruff` clean, 248 passed targeted slice, full
  2010 passed / 11 skipped / 1 deselected. Clean-state checklist 5/5
  ticked (template committed blank; record kept here).
- Item-1d done (`passing`): glide-cover follow-up — drag dwell now covers
  both legs (`core/tool_executor.py`: new pure `_resolve_drag_delay`
  estimates head→from then from→to, drag branch uses it so the single
  dwell is the two-leg sum; bare-xy drag alias fix in `_computer_resolve`
  accepting x1/y1/x2/y2 — the old code raised KeyError 'x' on real
  `{"x1"..}` jobs, now returns ok with x/y echo). Parent head tracking
  resets on settle/stop/handoff via `runner._overlay_note_settled()` so
  the next estimate dock-seeds instead of drifting. `tip_alpha`
  keeps its frozen signature with ignored to_target/settled documented.
  No registry/goldens/loop/realm/db change; headless zero latency
  unchanged. New pins: 3 in `tests/test_computer_use.py`
  (drag-delay both-legs, head reset, drag-act estimates both legs).
  `ruff` clean, 90 passed overlay/computer slice, 239 passed
  overlay/computer/look/voice/webchat-agent/webchat/handoff slice,
  full 2001 passed / 11 skipped / 1 deselected.
- Item-4 done (`passing`): fly-click feedback (draw only) — Bluey
  `CursorOverlay` softLand/clickEffect/typedEffect/bubble ported into
  `invincible/agent/overlay.py` as pure hermetic helpers (`ring_frame`
  expanding 1.0→1.25x + thinning 3→1 outline, `glyph_frame` 46px
  ease-out rise over 0.9s, `effect_glyph_chars` first-6 non-space) +
  child `_draw` ring oval + 6-text glyph pool; landings stamp press
  0.05 + 30px/0.7s ring, click effects press 0.14 + 38px/0.65s ring
  (right-click deep tint) + 1.4s `⌖ x,y` bubble, type effects press
  0.035 + staggered glyphs (replaces live set, cap 6). Parent
  `Overlay.effect()` sender; `runner` fires it on click/type ok only
  (results/approvals/F13/F14 untouched, errors skip, dead overlay
  swallows). No registry/goldens/docs change (bubble is
  overlay-internal, no protocol wording changed). New pins: 9 in
  `tests/test_overlay.py` (ring/glyph math, glyph cap, sender
  wire+tint+junk/dead, runner click/type/error/flaky) + 3 effect-input
  contracts in `tests/test_computer_use.py`. `ruff` clean, 124 passed
  overlay/computer/webchat-agent slice, full 1998 passed / 11 skipped /
  1 deselected.
- Item-2 done (`passing`): point queue (overlay choreography, visual
  only) — Bluey `RealtimeHost` choreograph ported into
  `invincible/agent/overlay.py` as pure hermetic helpers
  (`choreo_state/point/request_home/set_speaking/take_control/go_home/step`):
  queued tour points hold 1.0s flight + 2.2s minimum FIFO, head homes
  1.2s after a request once quiet else 5.0s quiet, speaking pauses
  homing (quiet stamps on stop), real-action `announce` takeControls
  the queue, `settle` docks + clears. Child `_run_window` drives the
  step every 1/30s tick (same flight/dock code factored into
  `_launch`/`_dock`; the old fixed 2s idle-settle is superseded,
  `OVERLAY_IDLE_SETTLE_SECONDS` removed). Parent `Overlay` gains
  best-effort `point/request_home/set_speaking` senders; `runner`
  queues a tour point at the look result's `near` control (suppressed,
  never blocks tools; computer path + headless `0.0` dwell
  byte-identical). No registry/goldens/loop/realm/db change; no docs
  (no user-visible text changed). New pins: 12 in
  `tests/test_overlay.py` (order/hold/home/request/speaking/clear/
  labels/junk/serializers/runner look×3) + 1 loop-verbatim pin in
  `tests/test_webchat_agent.py`. `ruff` clean, 112 passed
  webchat/overlay/computer slice, full 1986 passed / 11 skipped /
  1 deselected.
- Item-3 done (`passing`): better "this" — `look_at_screen` results now
  carry mouse grounding as additive-only keys (`core/tool_executor.py`:
  pure `look_near` pixel-space smallest-area-contain (Bluey −6px
  inset) else <60px nearest else null, `look_mouse_hint` single-line
  `@x,y[, on C# "label"]` + this/that/here sentence, `_look_assemble`
  wiring with `near{id,kind,label}` + `mouse_hint` + `truncated` bool;
  C order/ids/grid math byte-identical, missing cursor omits hint with
  near null, labels whitespace-collapsed, hint excerpt capped at 60).
  New pins in `tests/test_look_at_screen.py` (8 tests: near
  smallest/tie/inset/nearest/junk, hint sanitize, assemble + missing
  + 150%-style negative-origin parity cross-pinned to
  `overlay.pixel_to_grid`, shape-drift tripwire); goldens/registry
  untouched and green (results ≠ registry, no regen diff). Docs:
  `MCP_PROTOCOL.md` look payload + `SECURITY.md` §12 grounding-aids
  note. `ruff` clean, 15 passed look slice, 65 passed
  golden/registry/webchat-agent slice, full 1973 passed / 11 skipped /
  1 deselected.
- Item-6 done (`passing`): hold-to-ask + chirp — 300ms primary-pointer
  hold on `#voice-orb`/`#phone-orb` adds `is-asking` (border mirrors
  `is-listening`, no new color), sets `askedNext`, gesture-unlocks a
  shared AudioContext, re-arms tuck via `isRecording()`, and submits
  with `asked:true`; `suppressClick` swallows the synthetic tap so hold
  asks once. Taps keep B4/B8 behavior but now send `asked:false`.
  `playChirp(words)` pentatonic scoop/wobble (`min(max(words,3),5)`,
  0.07–0.09s notes, 0.13s last, 0.5x octave, 0.028s gaps, suspended
  skips, fail-silent, device-local); mic replies chirp with reply
  words; typed turns stay silent and voice-off is server-gated (the
  `isMuted` gate is kept fail-silent but unwired — no template passes
  it; claim corrected in Item-4b). Ids, realms, textContent-only, and
  the Item-5 tuck guard frozen. New pin
  `test_hold_to_ask_and_chirp_item6` + updated chirp/border pins.
  `ruff` clean, 97 passed voice/webchat/handoff slice, full
  1965 passed / 11 skipped / 1 deselected.
- Item-5 done (`passing`): quiet UI — PWA credential picks wrapped in
  `#phone-panel[data-autotuck="6"]` (real `.phone-wrap` + `phone-key` /
  `phone-model` nodes, order-pinned) collapsing after 6s idle via
  `clearTimeout`/`scheduleTuck` on `pointerdown`/`input`; mic-active
  guard (`recorder || recog`, `is-listening`/`is-speaking`) re-arms
  instead of tucking, orb tap untucks with `aria-expanded` + `pagehide`
  cleanup. `#mode-border` fixed screen-corner solid edge reusing the
  exact orb `.is-*` names (blue listening 10px, purple working 8px with
  opacity-only `mode-pulse`, pink speaking 8px; `pointer-events:none`,
  55px radius + `env(safe-area-inset-*)`, no glow, reduced-motion off).
  Shared `voice-orb.js` null-guards panel/border (`opts.panel/border`)
  so desktop `chat.html` is untouched; ids, realms, `asked` flag, and
  textContent-only inserts frozen; no registry/golden/wire change.
  New pins: 2 static tests in `tests/test_voice.py` (panel + border).
  `ruff` clean, 96 passed voice/webchat/handoff slice, full
  1964 passed / 11 skipped / 1 deselected.
- Item-1c done (`passing`): glide-cover dwell — the 0.35s fixed dwell was
  shorter than every Bluey flight (0.45s min, ~0.9s typical), so settle
  aborted each glide mid-flight and the head never landed. Fix:
  `tool_executor._computer_act` takes optional `delay_for(point)` and
  each point-bearing branch dwells `max(base, estimate)` via pure
  `_resolve_delay` (float-only callers unchanged); `runner` supplies
  `_overlay_delay_fn` estimating each leg with the same `plan_flight`
  (drag sums both legs, capped 1.3/2.0s + 0.1s buffer, dock-seeded head
  tracking, base fallback). Headless still passes `0.0`/`None`.
  New pins: `_resolve_delay` matrix + estimator cover/drag-sum/fallback
  (3 tests). `ruff` clean, 63 passed overlay/computer slice, full
  1962 passed / 11 skipped / 1 deselected.
- Item-1b done (`passing`): tip only when working + dock lift
  (`agent/overlay.py`: pure `tip_alpha` 1.0 while flight/drag/press-window
  else 0.0, `_draw` hides tip polygon when docked, head + eyes always on,
  `state["dragging"]` from existing IPC key, `OVERLAY_DOCK_LIFT=48` raises
  br/bl docks above the taskbar, top corners unchanged).
  New pins in `tests/test_overlay.py` (3 tests: tip dock/fly/press/drag,
  lift clears taskbar; dock corner pins updated for the lift).
  `ruff` clean, 60 passed overlay/computer slice, full
  1959 passed / 11 skipped / 1 deselected.
- Item-1 done (`passing`): smoother cursor — Bluey motion port
  (`agent/overlay.py`: cubic `timing_value/rate` launch/redirect/steady,
  `flight_position/tangent`, `plan_flight` alongside frozen
  `bowed_waypoints`, `press_scale`/`hover_offset` overlay-only affordance;
  `_run_window` target path uses child-stamped monotonic flights with
  velocity-carry redirect, dragging straight/steady via
  `announce(dragging)` IPC (missing key=False); `runner` passes
  dragging only for drag jobs so click call shape is unchanged).
  New pins in `tests/test_overlay.py` (8 tests: easing, bow direction,
  no-kink carry, drag/exact-land, press/hover boundaries, drag IPC +
  drag-job). `ruff` clean, 57 passed overlay/computer slice, full
  1956 passed / 11 skipped / 1 deselected.
- Overlay look pass done (`passing`, uncommitted): Bluey-like berry head —
  stacked light/mid/deep gradient, white rim, teardrop tip, shine dot,
  faint glow; eyes/tracking unchanged, original art. Pins for
  `berry_shades`/`teardrop_points` in `test_overlay.py`.
- F18 done (`passing`, uncommitted): chord fix from the live transcript —
  `press_keys` modifier chords dropped their modifier (ctrl+z typed bare
  `z`) because single-char mains rode KEYEVENTF_UNICODE, which ignores
  held modifiers. Chord mains now ride virtual-key codes
  (`_COMPUTER_VK_ALNUM`); modifier-free presses keep the Unicode path.
  New pins in `tests/test_computer_use.py` (VK-chord + Unicode-bare).
  `ruff` clean, 128 passed in computer/tool-executor slice.
- F17 done (`passing`, committed as `94a99ab`): loop-cost guidance — `environment_note`
  teaches lean turns in all modes (skip todo/memory overhead on 1–2 tool
  tasks) plus manual/auto computer-use discipline (default-browser
  `open_url`, dispatched-not-verified + fresh-look verification, media
  probes only on ask). Static prompts and tool goldens untouched. New
  pin `test_environment_note_lean_turn_discipline`. `ruff` clean,
  65 passed in webchat/golden/registry slice.
- Hygiene (`passing`, committed as `12b7313`): full suite 1944 passed, 11 skipped,
  1 deselected (`pytest -q`, ~7.5 min, PG reachable); `ruff check .`
  clean; only `?? .vscode/` untracked (pre-existing, not ours).
  Zero `active` items (F05 vector seam stays `planned`).
- F16 done (`passing`, committed as `53c884d`): overlay Bluey states — press squish
  on target arrival, hover grow while gliding, fading trail, `⌖ x,y`
  bubble (`agent/overlay.py`: `head_radii`/`trail_push`/`bubble_text_for`
  pure + `_run_window` wiring; runner/registry untouched, headless
  latency unchanged). New pins in `tests/test_overlay.py` (3 tests).
  `ruff` clean, 46 passed in overlay/computer slice.
- F15 done (`passing`, committed as `16513f5`): coordinate parity — SendInput moves
  carry VIRTUALDESK (`core/tool_executor.py`), `look_at_screen` maps UIA
  rects + mouse against virtual origin/size via `look_grid_virtual`
  (inverse of `overlay.grid_to_pixel`), overlay already virtual. New pins:
  virtual round-trip (`test_look_at_screen.py`), VIRTUALDESK flag
  (`test_computer_use.py`). Live multi-monitor glide-vs-click check still
  deferred to a visible Windows desktop. `ruff` clean, 50 passed in
  look/computer/overlay slice.
- F14 done (`passing`, committed as `cda787a`): loop-cost guard — `IDENTICAL_LOOK_LIMIT=3`
  consecutive identical `look_at_screen` results end the tool loop via the
  repeat-guard close-out (`core/webchat_agent.py`: `_look_result_key` +
  non-resetting counter, unchanged-screen close-out note). Interleaved
  actions don’t reset it; differing looks don’t trip it. New pins in
  `tests/test_webchat_agent.py` (key unit + trip/no-trip integration).
  `ruff` clean, 60 passed in webchat/look/computer slice.
- F13 done (`passing`, committed as `bd2ed83`): computer-use honesty — `result_ok`
  counts `unavailable` as not-ok (`core/tool_dispatch.py`), stale C ids
  return error results via `ValueError` catch (`core/tool_executor.py:
  _computer_act`), every `ok` carries `verified: False` (dispatched, not
  pixels verified) + SECURITY §12 known-limits note. New pins in
  `tests/test_computer_use.py` (3 tests). `ruff` clean, 157 passed in
  computer/tool/webchat slice.
- Phone markdown follow-up (`passing`, code committed as `fd5631e`): `POST
  /dashboard/chat/render` (cookie realm, presentation-only, same
  `render_chat_markdown`) lets the PWA match desktop chat without
  touching the `/v1/*` wire shape; `phone.html` renders assistant
  replies via it (textContent fallback, speech still plain `answer`)
  and now clears the `pending` faint class on success. Realm gates
  extended, new `test_render_markdown_xss_and_bounds`. `ruff` clean,
  29 webchat + 44 voice passed.
- Chat markdown done (`passing`, committed as `6c2e20a`): assistant bubbles now render
  markdown via new `core/markdown.py:render_chat_markdown()` (markdown-it
  CommonMark + tables, raw HTML disabled so `<script>`/`<img onerror>`
  escape as text). `endpoints/chat.py:_renderable_turns` pre-renders
  history `html`, `chat_stream:done` sends markdown `bubble_html`
  (streaming stays plain textContent, swaps on done); `templates/chat.html`
  renders `t.html | safe` in `.md`, user bubbles stay plain; `app.css`
  adds scoped `.md` styles (headings/lists/code/pre/table/quote).
  New `tests/test_chat_markdown.py` (6 hermetic); updated
  `test_stream_happy_path_and_history` bubble expectation. `ruff` clean,
  34 webchat+markdown passed.
- Embodied slice done (`passing`, uncommitted): chirp + anchored target tag +
  bowed flights — `voice-orb.js:playChirp()` two-tone blip on mic replies
  only (fail-silent); `run_agent_turn` tracks `last_target` into `done.target`
  and `chat.html` appends `⌖ <target>` to bubble meta (textContent-safe);
  `overlay.bowed_waypoints()` arcs target glides (8%/48px up, exact landing),
  settle stays straight, dwell/headless unchanged. Pins in `test_voice.py`,
  `test_webchat_agent.py`, `test_overlay.py`.
- Bluey steal pack 4 done (`passing`, committed as `836fd9e`, pushed): prompt split + asked flag —
  `PERSONALITY/SAFETY_GUIDE/TOOL_GUIDE/COMPUTER_GROUNDING` split in
  `core/webchat_agent.py` (manual uses shared grounding, byte-identical);
  `asked:true` mic flag persisted in message JSONB (no migration), stripped
  before upstream in `core/chat_service.py`, rendered as `You asked:` by
  `core/projection.py:format_agent_prompt()`; webchat `chat.html` sends
  `asked`, PWA `phone.html` pushes it into `/v1` history; dashboard
  `chat.py:_user_message()` accepts it. New: `tests/test_agent_prompt.py`
  (6 tests). Full gate: `ruff` clean, 1922 passed, 11 skipped, 1 deselected.
- B9 done (`passing`, committed as `3ae6c82`, pushed): Gemini-style composer bar — mic orb
  + send live inside one rounded row (`composer-actions`) on webchat +
  PWA; orb is a quiet `currentColor` mic glyph on theme vars with
  ring-pulse states only; mic moved right of the input like Gemini.
  Behavior/realms/ids unchanged. Static test pins the bar + skin.
- B8 done (`passing`, committed as `394edcc`, pushed): speak only on mic turns — orb sets
  a per-turn flag consumed at submit; typed turns stay text-only on
  webchat + PWA. Static test pins the gating; `ruff` clean; 91
  voice+webchat+handoff passed.
- B7 done (`passing`, committed as `49d4139`, pushed): free browser voice fallback — orb
  uses device-local Web Speech recognition + speechSynthesis when the
  server has no audio surface; no fetch, no keys, tap-to-stop covers
  both; server voice preferred when credentials exist, voice-off never
  falls back. Static test pins the fallback strings; docs: PROVIDERS
  matrix, SECURITY device-local note, phone hint.
- B6 done (`passing`, committed as `3603d47`, pushed): free mic-in on Groq —
  `whisper-large-v3-turbo` per-provider STT (OpenAI stays `whisper-1`
  first); Groq TTS still clean 502 text-only. 41 voice tests green;
  `ruff` clean; docs: PROVIDERS matrix, SECURITY §14.
- B5 done (`passing`, committed as `b663a68`, pushed): voice 402 now shows the provider's
  reason (e.g. `Transcription refused (HTTP 402: Insufficient
  credits.)`) via safe body excerpt in `core/voice.py`; no keys in
  messages. New test pins it. `ruff` clean; voice+webchat+handoff 89
  passed.
- B4 done (`passing`, committed as `bb3bee9`, pushed): voice reliability + orb — OpenAI-base
  credentials tried first, 404 skips to next (all-404 is a clear 502
  "no transcription/speech surface; connect OpenAI", never
  "Transcription refused HTTP 404"); audio models pinned to
  whisper-1/tts-1 (never the chat model_id); legacy `baymax` maps to
  `alloy`. New shared `templates/static/voice-orb.{css,js}` (pulse by
  mic RMS, listening/working/speaking states, tap-to-interrupt,
  textContent-only) replaces mic+mute on `chat.html` (`#voice-orb`)
  and `phone.html` (`#phone-orb`, drops Web Speech wake path, sends
  `alloy`); realms unchanged (cookie vs inv_ key), text stays source
  of truth. New: 6 tests in `tests/test_voice.py` (404-skip both
  directions, model pinning, alloy mapping, ordering, orb markup);
  docs: SECURITY §14, PROVIDERS voice matrix. FULL suite 1912 passed
  (1906 baseline + 6), 11 skipped, 1 deselected; `ruff check .` clean.
- B3 done (`passing`, committed as `ff46c9e`, pushed): in-app voice — mic PTT in + spoken
  Bmax out + ephemeral tokens. New `core/voice.py` (stateless HMAC
  `vv1.{user}.{scope}.{expiry}.{device}` tokens, 5-min TTL, `stt`/`tts`
  scope + device binding, fail closed without `INVINCIBLE_OWNER_SECRET`;
  BYOK-only `transcribe_audio`/`synthesize_audio` with caps + 502
  text-only fallback; `voice_allowed()` = kill-switch AND per-user
  `voice` override) + `endpoints/voice.py` (`/v1/voice/token`,
  `/v1/audio/transcriptions` raw-body upload, `/v1/audio/speech` in the
  inv_ realm with matching-scope token auth, `/dashboard/voice/*`
  triplets in the session-cookie realm — realms never mix, dashboard
  ignores voice bearers). `settings.voice_enabled()` (`INVINCIBLE_VOICE`,
  no raw env reads) + `voice` in `OVERRIDABLE_KEYS` + Settings page
  toggle. PWA `phone.html` (tap-record → upload → send, spoken replies
  + mute) + webchat `chat.html` (mic → transcribe → auto-submit, speak
  on done + mute) — text bubbles stay the source of truth, all inserts
  textContent-only, JS node-checked. Zero tools (goldens/drift frozen);
  no migration (no new tables); no python-multipart (raw-body upload).
  New: `tests/test_voice.py` (33 hermetic tests: mint/verify,
  tamper/expiry/scope theft refused, cross-user + cross-realm refused,
  key-material scans, kill-switch/mute fail-safe with text chat green).
  Docs same PR: SECURITY §14, ARCHITECTURE §6c, PROVIDERS voice matrix,
  CONFIGURATION row. F05 vector seam still deferred.
- B2 done (`passing`, committed as `2d1248b`, pushed): phone app + Hey Baymax hop phone → PC.
  Presence reuses hello/machines (zero new tables — phone hellos with
  `platform: *-pwa` + `capabilities: {phone}` read via
  `GET /agent/machines|status` as `{online, device}`). Handoff is a
  fire-and-forget control message (NOT a tool job — 34-tool
  goldens/drift frozen): `POST /agent/handoff` (inv_ realm, no
  target-user field, 400 on blank/overlong, 503 kill-switch) →
  per-user `_handoffs` queue (bounded 10, oldest-first, prune-aware) →
  WS-first `push_ws` (drop queued copy on relay) with poll fallback
  (`"handoff"` key additive-only so `{"job": null}` shape is intact).
  PC runner `handle_handoff()` wakes the B1 overlay best-effort, never
  breaks jobs. PWA-first `GET /dashboard/phone` (cookie page, inv_ key
  in localStorage only): big mic + in-app "Hey Baymax" (Web Speech,
  PTT fallback), Bmax face (`.baymax-dot` reuse), bubbles over
  `POST /v1/chat/completions`, Hop-to-PC with "hopping to PC…" →
  ack. Kill-switch `INVINCIBLE_HANDOFF` via
  `settings.handoff_enabled()` (no raw env reads). Restart orphans
  queued handoffs — documented in ARCHITECTURE §6b + SECURITY §13,
  not fixed. Docs same PR: SECURITY §13 (owner binding, no LAN trust
  vs Bluey Bonjour, fail-closed), MCP_PROTOCOL §8, ARCHITECTURE §6b,
  CONFIGURATION row. New: `tests/test_handoff.py` (21 tests).
  Meeting-notes reuse deferred to follow-up per lock.
- F10 done (`passing`, uncommitted): Pack 3 computer-use — click,
  type_text, press_keys, scroll, drag, open_app, open_url as
  agent-side tools on the paired PC (SendInput/ShellExecute via
  ctypes, no COM in-process; control resolution reuses the
  look_at_screen read, password probe isolated like F09 with
  GetFocusedElement idx 8 + IsPassword 30019 verified live).
  needs_approval=True (MUTATING 3→10, manual/auto only),
  agent-only (MCP 27→34, webchat order 24→31). Two routing traps
  closed: pre-AGENT_ONLY staged branch + batch-gate MUTATING
  exclusion (regression test fails without it, fast). Denylist:
  win+l/alt+f4/ctrl+alt+del/ctrl+shift+esc Wall 1+2; fail-fast
  staging (no dangling tokens); result-echo of resolved targets.
  New: `tests/test_computer_use.py` (16 tests); goldens regenerated
  from code then frozen; drift pins extended (never weakened); docs:
  MCP_PROTOCOL §7 tools, SECURITY §12, ROADMAP count 34. Vetted
  plan survived contact: one real find during vetting (the batch
  trap), confirmed in code before building.
- Last commit: `ef13140` (main) — F29/F05 bookkeeping close-out (both
  now `passing`, F30 opened); the hash-record chore sits on top.
- F12 done (`passing`, uncommitted): multimodal image parts — the model
  truly sees screenshots (new pure `invincible/core/vision.py`:
  extract/attach around trim, PNG-IHDR token estimates, 4-image +
  512KB caps with drop-with-note). Router pipeline is now
  vision-extract → compress → relay → trim → vision-attach, per
  attempt; attach matches by tool_call_id (pairing-neutral, same
  message). Gating: `vision` bool in providers.yaml schema +
  catalog (openai true, rest fail-closed false) + BYOK candidates.
  Two live finds during build: (1) compression's 4000-char tool cap
  would slice blobs into garbage — extraction runs FIRST; (2) the
  wiring itself needed the same care (send_messages clobber).
  `estimate_tokens` counts image parts from the image, not base64.
  New: `tests/test_vision.py` (16 tests incl. byte-exact large-blob
  wire test) + catalog pin; docs: ARCHITECTURE §4b, PROVIDERS schema
  + compat matrix. Zero registry surface; persisted shapes unchanged.
- F11 done (`passing`, uncommitted): B1 head-cursor overlay — Bmax-head
  cursor on the paired Windows machine (new stdlib-only
  `invincible/agent/overlay.py`: pure grid/ease/eye/dock helpers +
  Tk click-through window + child-process `Overlay` handle with
  stdin-pipe IPC; original soft-white head + two ink eyes, no Disney
  likeness). Runner announces every resolved Pack 3 point via
  `_computer_resolve(..., on_point=)` with a ~350ms pre-action dwell
  ONLY when an overlay is alive (headless jobs pay zero latency);
  settle-to-dock after each job; autostart on connect (Windows),
  `INVINCIBLE_OVERLAY=0` kill-switch via `settings.overlay_enabled()`,
  dead-overlay retry cooldown 60s. Isolation: hook exceptions
  swallowed in `_notify_point`, all sends best-effort, Tk closes
  whenever click-through fails to stick. Zero registry surface
  (goldens/drift untouched). New: `tests/test_overlay.py` (22 tests:
  hermetic geometry/easing/eye/dock/round-trip + handle/wiring +
  Windows-gated live metrics proving the SM_* constants). Docs:
  CONFIGURATION `INVINCIBLE_OVERLAY` row.
- Rename (uncommitted): Baymax → Bmax everywhere user-visible (webchat
  voice prefix, avatar label, overlay docs/ticket text). Internal
  identifiers kept (`BAYMAX_VOICE`, `.baymax-dot`, `ensureBaymaxMark`,
  test/file names) — zero churn; pins updated, suites green.
- F09 done (`passing`): look_at_screen controls grounding
- F07 done (`passing`): Bmax B0 browser-first (voice + avatar +
  screenshot preview).
- F08 done (`passing`): web_research tool (Bluey steal pack 1,
  Responses web_search via caller's BYOK credential).
- F09 done (`passing`, committed as `062ece5`): look_at_screen controls grounding
  (Bluey steal pack 2). `tool_executor._look_at_screen` + UIA walk
  (verified live: 112 controls, menus+buttons on 0-1000 grid); walk runs
  in a child process (raw COM can fail fatal - crash becomes an error
  result, agent survives); runner case, registry + order (agent-only,
  all modes incl plan), dispatch trio, summary previews, goldens, drift
  pins (27 tools), `MCP_PROTOCOL.md`. New:
  `tests/test_look_at_screen.py` (6 tests).
- Ruff/pytest status: `ruff check .` clean; FULL suite 1906 passed
  (1873 baseline + 33 voice), 11 skipped, 1 deselected.
  Clean-state checklist 5/5 ticked. Uncommitted — commit on user's word.
- F04 done (`passing`): read-only fan-out reframed + built as
  `core/harness_fanout.py` (planner + parallel scout/librarian steps,
  main loop synthesizes; trigger ≥6 reads/≥2 planes, once per turn
  shared with explore) + `tests/test_harness_fanout.py` (18 tests).
- F03 done (`passing`, uncommitted): H6b tunneling — `expose_port`
  staged + confirmed, WS-multiplexed bytes, `/t/{token}/` capability
  URLs, caps + audit. New: `core/harness_tunnel.py`,
  `endpoints/tunnel.py`, `tests/test_tunnel_registry.py` (25 tests) +
  `tests/test_tunnel_route.py` (18 tests); edited: settings, policy,
  tools registry (+2 goldens, additive), `mcp.py`, `agents.py`,
  `runner.py`, `sandbox.py`, `tool_executor.py` (`peek_type`), main +
  conftest wiring; docs: SECURITY §11, DEPLOYMENT posture, HARNESS_PLAN
  H6b, ROADMAP Phase 10, MCP_PROTOCOL entries.
- Ruff/pytest status: `ruff check .` clean; audit 5/5; tunnel suites
  43 passed; FULL suite 1768 passed, 11 skipped, 1 deselected.
  Clean-state checklist 5/5 ticked. Uncommitted — commit on user's word.

## In Progress

- No `active` entry. F38 (golden SSE characterization traces) is
  `passing` on branch `golden-sse-traces` (commit `627ce20`), not pushed
  or merged. F35 (background tasks, Step 4) is `passing` and
  committed/pushed to `main` (`2680979`, plus CI test fixes `d57f720`
  and `0a45f2a`); Steps 1-3 are shipped (`passing`); F36 is `passing`
  and committed/pushed to `main`; F30 stays `planned`.
- F36 docs-accuracy pass is done and committed/pushed (`fd9f621`): the
  drift recorded in the baseline above is fixed and re-verified against
  `core/harness_tools.py`, `core/webchat_agent.py`, and the migration
  directory — `ARCHITECTURE.md` (cap 10 → 25, 7/9 → 17 plan / 31
  webchat tools, 0017 → 0018), `MCP_PROTOCOL.md` (20 → 34 tools),
  `TESTING.md` (23 → 34 tools), `HARNESS_PLAN.md` re-stamped with a
  verification command and head 0018, and `BACKGROUND_TASKS.md` Step 4
  marked shipped. This is internal accuracy work, not new product
  surface. Working notes live in `.zcode/pattern-map/` (git-ignored).
- Background tasks Steps 1-3 shipped in 0.6.2 (PR #26 merged as
  `b508676`):
  - F32 (`passing`): background plan-mode agent tasks (Step 1).
  - F33 (`passing`): background tasks dashboard UI (Step 2).
  - F34 (`passing`): durable per-tool-call checkpoints (Step 3).
- F35 (`passing`): background tasks with mutating tools + durable
  approvals (Step 4). Slice A (durable groundwork) is committed as
  `d9852ec` on `background-tasks-approvals`: atomic single-use
  `ApprovalStore.resolve`, owner-scoped `pending_for_workflow`,
  `purge_workflow` / `purge_all_suspended` (startup purge; a purge
  failure warns and continues), `app.state.approval_store`, and
  `execute_staged(require_executor=True)` (D3). Slice B is committed as
  `4a77a39`:
  `staged_call_args` / `prepare_staged_action` / `staged_response`
  extraction in `tool_executor` (both approval paths scrub model args;
  `execute_bash` keeps only `command`, so its 30s command timeout is
  never model-supplied; webchat's `tool_dispatch.stage_mutating` is now
  validate-then-put, and the `/mcp` staging helpers keep their wire
  shapes), `ApprovalWaiter.register` / `wait_decision` (the rendezvous
  is registered at stage time, so the approval cannot race the yield
  that announces it), `_execute_call(durable=...)` staging, waiting,
  and resolving through `DurableApprovalAdapter` (3600s TTL,
  `require_executor=True`, deny -> `{"status": "declined"}` and the turn
  continues, timeout -> `"approval timed out"`), metadata-only
  `approval.requested` / `approval.resolved` bus events, and a `finally`
  purge on every exit. `_execute_task` accepts only `plan` / `manual`
  and raises `BackgroundTaskError` before preparation for any other
  mode (D1). Tests: 7 manual-mode runner tests (approve-once + replayed
  approval, out-of-schema timeout scrubbed to 30.0, deny-continues,
  blocked command never stages + metadata-only audit, no executor ->
  `unavailable`, timeout, cancel + D8 cap), an unsupported-mode guard
  test, and extraction pins. `ruff check .` clean; targeted runner/tool/
  agent files 182 passed / 6 skipped; FULL suite 2243 passed / 11
  skipped / 1 deselected (388.02s, 40 warnings, Windows, PostgreSQL on
  127.0.0.1:5433).
  Slice C is committed as part of `2680979`: the start
  route accepts `mode=plan|manual` (default plan; `auto` and non-strings
  are 400) and requires `approval_store` before provider checks for
  manual. `POST /dashboard/background-tasks/{workflow_id}/approvals/{token}`
  is JSON-only, owner-scoped, checks the effective deadline, resolves the
  `durable=True` waiter door, and writes `background_task.approval_decided`
  (`workflow_id`, `action`, `approved` only); unknown/foreign/already-
  resolved/wrong-door/expired tokens share one 404 body. Dashboard:
  `/dashboard/approvals` is the metadata-only cross-workflow page;
  `/dashboard/workflows` counts only VISIBLE rows (no args/tokens); the
  owner detail page renders full `execute_bash`, full `edit_file`
  old/new, and `write_file` path + bytes + 500-char preview through
  `visible_controls` (control/bidi/zero-width/non-ASCII spaces escaped as
  `<U+XXXX>`, tab as `\t`), adds the non-ASCII lookalike warning, hides
  cards past the effective deadline, and sends `no-store`. Runner:
  `APPROVAL_SAFETY_MARGIN_SECONDS = 60`, `effective_approval_deadline`,
  adapter `window_open` + bounded wait; no-executor actions are refused
  BEFORE staging (`unavailable`, no row/event) and the window check
  likewise stages nothing. `ApprovalWaiter` entries are `(user_id,
  future, durable)`; the background decision route and webchat route each
  pass their own door explicitly. `workflow_store` gained
  `task_started_at` and `task_status(awaiting_approval=)`. Templates/JS:
  mode select, approval cards, polling while awaiting, approvals nav
  page, `resolvedTokens` + `htmx:afterSwap` so answered buttons stay
  disabled. Tests: new `tests/test_background_tasks_ui.py` (rendering,
  deadline hiding, list/approvals scoping, route matrix + audit, real
  start→approve→finish), rewritten no-executor runner test, waiter-door
  and bounded-window tests. No schema or migration change; the webchat
  and `/mcp` fast paths keep their behavior. Slice D is part of `2680979`:
  staging emits `background_task.approval_requested`
  (`workflow_id`, `action`) and `_audit_tool` scopes it to
  `resource_type=background_task`, `resource_id=workflow_id`; the
  webchat default `approval_detail` preview applies `visible_controls`
  (display-only); docs/SECURITY.md, docs/ROADMAP.md, and this file now
  record it. D4: ownership stays in JSONB, so there is no
  migration `0019`; `docs/BACKGROUND_TASKS.md` says so. Clean-state
  checklist 5/5 — build, tests, artifacts, feature-list state, and clean
  commit all pass; CI is green on `0a45f2a`.
- F29 (`passing`): per-account Workflows dashboard timeline.

## Next Steps

0. 0.6.4 shipped 2026-12-10 (tag `v0.6.4`, release commit `00dc20f`,
   Release run `48548274939`): PyPI install verified in a scratch venv
   (`--version` → 0.6.4, `status --help`, `connect --help`, `import
   invincible.main`). It carries F41 and F42; hosted production
   `/health` verification waits on the platform redeploy.
   0.6.3 shipped 2026-11-24 (tag `v0.6.3`, release commit `08e14d4`),
   carrying F35 Step 4 (mutating tools + durable approvals). PyPI
   install and hosted production `/health` both report 0.6.3. F36 docs
   accuracy is committed/pushed. F37 Step 5 (restart-safe task records,
   Option A) is committed/pushed as `bb170ae` (2301 passed / 11 skipped;
   slow wheel test passed; ruff clean; clean-state 5/5).
   F38 golden SSE traces were fast-forwarded into local `main`
   (`b5d1cad`), and F39/F40 were fast-forwarded into local `main` as
   `684900a` (F41's base; 42 focused tests green on `main`, full suite
   2343 passed / 11 skipped). F41 is committed as `b5276f8` + `367538d`
   and fast-forwarded into local `main` (`367538d`; 42 focused tests
   green on `main`; goldens 15/15 with fixtures untouched; full suite
   2343 passed / 11 skipped / 1 deselected; ruff clean; clean-state 5/5).
   Local `main` is in sync with `origin/main` (0.6.4 released from
   `00dc20f`; tag `v0.6.4`; Release run green and PyPI published).
   The labelled eval ablation (`INVINCIBLE_RULE_*=0` vs unset, one rule
   at a time) is still blocked: no eval credentials in the environment
   and no server on `:8000`.
   **Next concrete action:** run the eval ablation once a throwaway eval
   account with a provider key and a live server exist. Only after that
   baseline should the behavior-changing slices (context masking,
   argument repair, one merged loop guard) start, running `pytest
   tests/test_sse_golden.py` before and after each so any browser-facing
   drift fails loudly.
   0.5.x holdouts are reached by the README/docs "No such command
   'connect'" callout until they upgrade once; from 0.6.1 on, the passive
   notice takes over.

1. Restart any paired `invincible connect` agent to pick up F22's voice
   poses plus the earlier F23/F25/F26 runner/overlay changes
   (`look_at_screen` window/wait args, `open_app` launch wait, work-area
   dock + opt-in DPI, and now `voice_state` forwarding). F24/F27 guidance
   is server-side: a new dashboard chat turn picks it up with no agent
   restart.
2. F22 still needs a live mic turn on a real paired Windows desktop to
   confirm the listening/speaking poses read well; the transport and
   pose logic are covered hermetically. F26's click-through and
   multi-monitor glide-vs-click checks are also still live-only.
3. F05 is closed as the lexical retrieval seam hardening, and F30
   (embedding/semantic retrieval) was dropped by decision on 2026-12-10:
   retrieval stays lexical only, with no pgvector or embeddings backend
   planned.
4. `open_url` has no wait: a launch wait there is the symmetric
   follow-up (reuse `_open_wait_result` + the look selector), if the
   repeat-app plan calls for it.
5. Tests must never spawn a real overlay head (autouse conftest
   guard); a test needing a spawn stubs `Overlay.start` and clears
   `overlay_spawn_guard`.
6. `.vscode/` is tracked on `main` now; keep local editor edits out of
   feature commits (revert or commit them separately). F04 fan-out
   (`harness_fanout.py` + 18 tests) stays green, untouched.
7. Background tasks: Steps 1-3 shipped in 0.6.2 (PR #26 merged);
   F32/F33/F34 are `passing`. Step 4 is shipped and F35 is `passing`:
   Slice A (`d9852ec`), Slice B (`4a77a39`), and Slices C+D (`2680979`;
   dashboard approval loop, `approval_requested`/`approval_decided`
   audit rows, webchat preview escaping, docs pass) are on `main`; CI
   test-only fixes are `d57f720` and `0a45f2a`. 0.6.3 shipped from
   `08e14d4` (tag `v0.6.3`).
   Step 4 = a background task may stage MUTATING tools and suspend on
   a durable approval; it reuses
   `harness_approvals`/`pending_actions`/`tool_executor`, never a
   second approval system. Step 5 = pick ONE and document it;
   restart-safe task records + resume is the natural completion of
   Step 3's tracking-only checkpoints.
8. Step 5 (restart-safe task records, Option A): add a durable
   `background_tasks` table (migration `0019`), mark startup `running`
   rows `interrupted`, and expose a Retry that starts a NEW task; never
   replay automatically. F36 is closed unless the commit review finds a
   stale number.

## Blockers

- None.
