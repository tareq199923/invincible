# invincible/endpoints/dashboard.py
"""Phase 5 dashboard surface: server-rendered pages plus a small
cookie-realm management API under the browser-session realm
(require_user_session - session cookies only; this realm never
authorizes /v1/* chat or /mcp).

PR-5A shipped the overview; PR-5B added session/task views over the
shared projection; PR-5C adds memory management: browse/search/add
(explicit-layer) and audited ownership-predicated deletes. The
INVINCIBLE_MEMORY kill-switch gates only CREATION - existing rows stay
browsable/deletable so the toggle never traps data.
"""
import logging
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from invincible.core.accounts import (
    MIN_PASSWORD_LEN,
    ProjectService,
    SessionManager,
    UserService,
)
from invincible.core.background_tasks import effective_approval_deadline
from invincible.core.identity import ApiKeyStore
from invincible.core.markdown import render_chat_markdown
from invincible.core.memory import MAX_CONTENT_CHARS, MEMORY_KINDS
from invincible.core.memory_projection import classify_source
from invincible.core.principal import Principal
from invincible.core.projection import (
    build_session_projection,
    fetch_session_view,
)
from invincible.core.settings import settings
from invincible.core.task_records import INTERRUPTED, RUNNING
from invincible.core.user_settings_store import (
    UnknownOverrideKeyError,
    UserSettingsStore,
    clean_overrides,
)
from invincible.core.webchat_agent import (
    approval_detail,
    summarize_call,
    visible_controls,
)
from invincible.core.workflow_store import (
    list_workflow_events,
    list_workflows,
    task_started_at,
    task_status,
)
from invincible.endpoints.accounts import (
    _audit,
    _page,
    _payload,
    _wants_html,
    require_user_session,
)
from invincible.endpoints.template_filters import (
    compactnum,
    register_template_filters,
)

logger = logging.getLogger("invincible.dashboard")

router = APIRouter()

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
register_template_filters(templates)

_MEMORY_PAGE_SIZE = 20
# Ceiling on the JSON /memories page size. The HTML table renders a fixed
# _MEMORY_PAGE_SIZE, but GET /memories takes limit/offset straight from the
# query string - unbounded, one request could ask the store for every row
# the user owns (deep code review 2026-09-24, finding 8). Deliberately looser
# than the MCP memory caps (10/20): those land in an AI's context window,
# this is a browse API whose own default is 50.
_MEMORY_API_MAX_LIMIT = 200
# Shared with the MCP memory_save path (core/memory.py) so both write
# paths enforce the same cap and kind vocabulary.
_MEMORY_MAX_CHARS = MAX_CONTENT_CHARS
_MEMORY_KINDS = MEMORY_KINDS
_MEMORY_LAYERS = ("explicit", "auto")


def _engine(request: Request):
    return request.app.state.engine


def _missing_page(request: Request, title: str, message: str,
                  status_code: int = 404):
    """Generic result page; the SAME body renders for unknown AND foreign
    resources so existence never leaks across users."""
    return templates.TemplateResponse(
        request, "device_result.html",
        {"title": title, "message": message},
        status_code=status_code,
    )


def _state(request: Request, attr: str):
    value = getattr(request.app.state, attr, None)
    if value is None:
        raise HTTPException(
            status_code=503,
            detail={"error": {"message": f"{attr} not initialized on "
                                          f"this server",
                              "type": "config_error"}},
        )
    return value


def _checked_layer(layer: str | None) -> str | None:
    # "" is the form's "any layer" option, not an invalid value - treat
    # it as no-filter and collapse to None so the store never sees it.
    if layer and layer not in _MEMORY_LAYERS:
        raise HTTPException(
            status_code=400,
            detail={"error": {"message": "layer must be 'explicit' or "
                                         "'auto'.",
                              "type": "invalid_request_error"}},
        )
    return layer or None


async def _email(engine, principal: Principal) -> str:
    user = await UserService(engine).get(principal.user_id)
    return user["email"] if user else "unknown"


async def _project_names(engine, user_id: int) -> dict[int, str]:
    """id -> name for the user's projects (archived included - old
    sessions may reference them, and the name map is display-only)."""
    projects = await ProjectService(engine).list(
        user_id, include_archived=True)
    return {p["id"]: p["name"] for p in projects}


@router.get("/dashboard")
async def dashboard_home(
    request: Request,
    session: str | None = None,
    principal: Principal = Depends(require_user_session),
):
    """Chat-first home: the harness opens on the chat dashboard.

    The old overview cards live on at GET /dashboard/overview so
    bookmarks and the setup signpost keep working.
    """
    target = "/dashboard/chat"
    if session:
        from urllib.parse import urlencode

        target = f"{target}?{urlencode({'session': session})}"
    return RedirectResponse(target, status_code=303)


@router.get("/dashboard/overview")
async def overview_page(
    request: Request,
    principal: Principal = Depends(require_user_session),
):
    sessions_store = _state(request, "sessions")
    engine = _engine(request)
    email = await _email(engine, principal)
    projects = await ProjectService(engine).list(
        principal.user_id, include_archived=True)
    keys = await ApiKeyStore(engine).list(principal.user_id)
    recent_sessions = await sessions_store.list_for_user(
        principal.user_id, limit=10)
    task_heads = await _state(request, "continuity").list_for_user(
        principal.user_id)
    memories_total = await _state(request, "memory").count_for_user(
        principal.user_id)
    usage_rows = await _state(request, "runs").usage_summary(
        principal.user_id, days=7)
    usage = _usage_totals(usage_rows)
    # 7-day series for the overview sparkline (same rows as the totals).
    spark_days = {}
    for row in usage_rows:
        d = spark_days.setdefault(row["day"], {"day": row["day"],
                                               "tokens": 0})
        d["tokens"] += row["input_tokens"] + row["output_tokens"]
    spark_list = sorted(spark_days.values(), key=lambda d: d["day"])
    spark_peak = max((d["tokens"] for d in spark_list), default=0) or 1
    sparkline = {
        "points": _sparkline_points(spark_list, spark_peak),
        "peak": spark_peak,
    }
    active_keys = sum(1 for k in keys if k["revoked_at"] is None)
    # First-run signpost: chat can only succeed once BOTH a provider is
    # connected AND a key exists (BYOK-only - there is no shared pool
    # fallback), so the banner stays until the pair is complete.
    from invincible.core.credential_store import ByokCredentialStore

    has_provider = bool(
        await ByokCredentialStore(engine).list_for_user(principal.user_id))
    return _page(
        "dashboard.html", request,
        user_email=email,
        counts={
            "projects": sum(p["archived_at"] is None for p in projects),
            "sessions":
                await sessions_store.count_for_user(principal.user_id),
            "api_keys": active_keys,
            "tasks": len(task_heads),
            "memories": memories_total,
            "usage_7d": usage["input_tokens"] + usage["output_tokens"],
        },
        needs_setup=not (has_provider and active_keys > 0),
        recent_sessions=recent_sessions,
        project_names={p["id"]: p["name"] for p in projects},
        sparkline=sparkline,
    )


# ---------------------------------------------------------------------------
# Sessions


@router.get("/dashboard/sessions")
async def sessions_page(
    request: Request,
    principal: Principal = Depends(require_user_session),
):
    sessions_store = _state(request, "sessions")
    rows = await sessions_store.list_for_user(principal.user_id, limit=100)
    return _page(
        "sessions.html", request,
        user_email=await _email(_engine(request), principal),
        sessions_rows=rows,
        project_names=await _project_names(
            _engine(request), principal.user_id),
    )


@router.get("/dashboard/sessions/{session_pk}")
async def session_detail_page(
    session_pk: int,
    request: Request,
    principal: Principal = Depends(require_user_session),
):
    sessions_store = _state(request, "sessions")
    runs_store = _state(request, "runs")
    continuity = _state(request, "continuity")

    # Ownership predicate first: a surrogate id another user owns is
    # indistinguishable from one that does not exist.
    owned = await sessions_store.lookup_by_pk(
        session_pk, user_id=principal.user_id,
        project_id=principal.project_id)
    if owned is None:
        return _missing_page(request, "Unknown session",
                             "This session does not exist or is not yours.")
    client_session_id, owner = owned

    session_row, turns = await fetch_session_view(
        sessions_store, client_session_id,
        owner=(principal.user_id, principal.project_id))
    projection = await build_session_projection(
        sessions_store, runs_store, continuity,
        session_id=client_session_id,
        session_row=session_row,
        turns=turns,
        session_pk=session_pk,
        limit=200,
    )

    labels = {n["id"]: n["label"] for n in projection["nodes"]}
    failovers = [
        {"from": labels[e["source"]], "to": labels[e["target"]]}
        for e in projection["edges"] if e["kind"] == "failover_from"
    ]
    checkpoints = [n for n in projection["nodes"]
                   if n["kind"] == "checkpoint"]
    # Normalize for the template: turn nodes carry no ts key at all.
    activity = sorted(
        ({"label": n["label"], "ts": n.get("ts"), "kind": n["kind"]}
         for n in projection["nodes"] if n["id"] != "session"),
        key=lambda n: (n["ts"] is None, -(n["ts"] or 0)),
    )
    return _page(
        "session_detail.html", request,
        user_email=await _email(_engine(request), principal),
        session_pk=session_pk,
        client_session_id=client_session_id,
        created_at=session_row["created_at"],
        updated_at=session_row["updated_at"],
        summary=projection["summary"],
        tasks=projection["summary"]["tasks"],
        checkpoints=checkpoints,
        failovers=failovers,
        activity=activity,
    )


# ---------------------------------------------------------------------------
# Tasks (cross-session)


@router.get("/dashboard/tasks")
async def tasks_page(
    request: Request,
    principal: Principal = Depends(require_user_session),
):
    continuity = _state(request, "continuity")
    heads = await continuity.list_for_user(principal.user_id)
    return _page(
        "tasks.html", request,
        user_email=await _email(_engine(request), principal),
        task_heads=heads,
    )


# ---------------------------------------------------------------------------
# Memory management (Phase 5 PR-5C)


@router.get("/dashboard/memory")
async def memory_page(
    request: Request,
    q: str = "",
    layer: str | None = None,
    kind: str | None = None,
    project_id: int | None = None,
    offset: int = 0,
    principal: Principal = Depends(require_user_session),
):
    """Merged Memory page: save form, interactive graph, and browse table.

    The table honors q/layer/kind/offset exactly as before; the graph
    honors kind/project_id (the JSON sibling /memories/graph accepts the
    same pair, which is what graph.js re-fetches on filter changes)."""
    store = _state(request, "memory")
    layer = _checked_layer(layer)
    kind = kind or None  # "" is the form's "any kind" option
    query = q.strip()
    if query:
        rows = await store.search_for_user(
            principal.user_id, query, layer=layer, kind=kind,
            limit=_MEMORY_PAGE_SIZE)
        total = len(rows)  # search results are a single ranked page
        offset = 0
    else:
        total = await store.count_for_user(
            principal.user_id, layer=layer, kind=kind)
        rows = await store.list_for_user(
            principal.user_id, layer=layer, kind=kind,
            limit=_MEMORY_PAGE_SIZE, offset=max(0, offset))
    for row in rows:  # display-only: collapse provenance for the table
        row["source"] = classify_source(row.get("provenance"))
    graph = await _memory_graph_payload(request, principal, kind=kind,
                                        project_id=project_id)
    projects = await ProjectService(_engine(request)).list(
        principal.user_id)
    return _page(
        "memory.html", request,
        user_email=await _email(_engine(request), principal),
        memories=rows,
        total=total,
        q=query,
        layer=layer or "",
        kind=kind or "",
        kinds=_MEMORY_KINDS,
        page_size=_MEMORY_PAGE_SIZE,
        offset=offset,
        graph=graph,
        project_id=project_id if project_id is not None else 0,
        projects=projects,
    )


# --------------------------------------------------------------------------
# Memory graph (Level 1: derived relationships only). The projection
# payload is the permanent contract - the JSON sibling exists so a future
# UI redesign consumes tested data instead of re-deriving it.


async def _memory_graph_payload(request: Request, principal: Principal,
                                *, kind: str | None,
                                project_id: int | None) -> dict:
    from invincible.core.memory_projection import (
        MEMORY_NODE_CAP,
        build_memory_projection,
    )

    if kind is not None and kind not in _MEMORY_KINDS:
        kind = None
    if project_id is not None and project_id <= 0:
        project_id = None  # the form's "all projects" sentinel
    return await build_memory_projection(
        _state(request, "memory"),
        ProjectService(_engine(request)),
        user_id=principal.user_id,
        user_label=await _email(_engine(request), principal),
        kind=kind,
        project_id=project_id,
        limit=MEMORY_NODE_CAP,
    )


@router.get("/memories/graph")
async def memory_graph_json(
    request: Request,
    kind: str | None = None,
    project_id: int | None = None,
    principal: Principal = Depends(require_user_session),
):
    return await _memory_graph_payload(request, principal, kind=kind,
                                       project_id=project_id)


@router.get("/dashboard/memory/graph")
async def memory_graph_redirect(
    request: Request,
    kind: str | None = None,
    project_id: int | None = None,
    principal: Principal = Depends(require_user_session),
):
    """The graph page merged into /dashboard/memory; this keeps old
    bookmarks working. Session-gated BEFORE the redirect so anonymous
    visitors hit the login flow, never an open redirect."""
    target = "/dashboard/memory"
    params = [
        (k, v) for k, v in (("kind", kind), ("project_id", project_id))
        if v is not None and v != ""
    ]
    if params:
        from urllib.parse import urlencode
        target = f"{target}?{urlencode(params)}"
    return RedirectResponse(target, status_code=303)


@router.get("/memories")
async def list_memories(
    request: Request,
    q: str = "",
    layer: str | None = None,
    kind: str | None = None,
    limit: int = 50,
    offset: int = 0,
    principal: Principal = Depends(require_user_session),
):
    store = _state(request, "memory")
    # Both come from the query string, so bound them here - the stores
    # forward limit/offset straight to SQL.
    limit = max(1, min(limit, _MEMORY_API_MAX_LIMIT))
    offset = max(0, offset)
    layer = _checked_layer(layer)
    kind = kind or None  # "" is the form's "any kind" option
    query = q.strip()
    if query:
        # Lexical search: single ranked page, no offset pagination.
        rows = await store.search_for_user(
            principal.user_id, query, layer=layer, kind=kind, limit=limit)
        total = len(rows)
    else:
        rows = await store.list_for_user(
            principal.user_id, layer=layer, kind=kind, limit=limit,
            offset=offset)
        total = await store.count_for_user(
            principal.user_id, layer=layer, kind=kind)
    return {"memories": rows, "total": total}


@router.post("/memories")
async def create_memory(
    request: Request,
    principal: Principal = Depends(require_user_session),
):
    # The kill-switch gates CREATION only (browse/delete stay available
    # so toggling off never traps already-saved data).
    if not settings.memory_enabled():
        return JSONResponse(
            {"error": {"code": "memory_disabled",
                       "message": "INVINCIBLE_MEMORY is off; saving new "
                                  "memories is disabled."}},
            status_code=503,
        )
    body = await _payload(request)
    content = str(body.get("content", "")).strip()
    kind = str(body.get("kind") or "note")
    if not content:
        raise HTTPException(
            status_code=400,
            detail={"error": {"message": "Memory content is required.",
                              "type": "invalid_request_error"}},
        )
    if len(content) > _MEMORY_MAX_CHARS:
        raise HTTPException(
            status_code=400,
            detail={"error": {"message": f"Memory content must be at most "
                                         f"{_MEMORY_MAX_CHARS} characters.",
                              "type": "invalid_request_error"}},
        )
    if kind not in _MEMORY_KINDS:
        kind = "note"
    made_id = await _state(request, "memory").save_memory(
        user_id=principal.user_id, content=content, layer="explicit",
        kind=kind, confidence=1.0)
    await _audit(request, "memory.created", actor_user_id=principal.user_id,
                 resource_type="memory", resource_id=str(made_id))
    if _wants_html(request):
        return RedirectResponse("/dashboard/memory", status_code=303)
    return JSONResponse({"id": made_id, "kind": kind}, status_code=201)


@router.delete("/memories/{memory_id}")
async def delete_memory(
    memory_id: int,
    request: Request,
    principal: Principal = Depends(require_user_session),
):
    deleted = await _state(request, "memory").delete(
        memory_id, user_id=principal.user_id)
    if not deleted:
        # Foreign and unknown ids are indistinguishable (anti-enumeration).
        raise HTTPException(
            status_code=404,
            detail={"error": {"message": "No such memory.",
                              "type": "not_found_error"}},
        )
    await _audit(request, "memory.deleted", actor_user_id=principal.user_id,
                 resource_type="memory", resource_id=str(memory_id))
    if request.headers.get("HX-Request") == "true":
        # Empty 204: htmx never swaps 204s, so confirm.js removes the row
        # in place on success (modal + toast + empty-state included).
        return Response(status_code=204)
    return {"deleted": True}


# ---------------------------------------------------------------------------
# Usage (Phase 5 PR-5D, cookie realm per locked decision)


def _usage_totals(rows: list[dict]) -> dict:
    """Fold summary rows into whole-window totals (single source)."""
    return {
        "attempts": sum(r["attempts"] for r in rows),
        "failovers": sum(r["failovers"] for r in rows),
        "input_tokens": sum(r["input_tokens"] for r in rows),
        "output_tokens": sum(r["output_tokens"] for r in rows),
    }


# Tokens/day chart: viewBox is 720x200; bars live in the top 170 units,
# day labels sit below. Caps at ~10 labels so 30-day windows stay legible.
_CHART_W = 720
_CHART_BARS_H = 170


def _day_chart_geometry(days_list: list[dict], peak: int) -> dict:
    """Compute SVG rect coordinates for the tokens-per-day chart."""
    n = len(days_list)
    if not n:
        return {"w": _CHART_W, "bars_h": _CHART_BARS_H, "bars": [],
                "label_every": 1, "peak": peak}
    gap = 6 if n <= 20 else 2
    bar_w = (_CHART_W - gap * (n - 1)) / n
    for i, d in enumerate(days_list):
        h = int(round(_CHART_BARS_H * d["tokens"] / peak))
        d["x"] = round(i * (bar_w + gap), 1)
        d["w"] = round(bar_w, 1)
        d["h"] = max(h, 1 if d["tokens"] else 0)
        d["y"] = _CHART_BARS_H - d["h"]
        d["tokens_fmt"] = compactnum(d["tokens"])
    return {
        "w": _CHART_W,
        "bars_h": _CHART_BARS_H,
        "bars": days_list,
        "label_every": max(1, (n + 9) // 10),
        "peak": peak,
    }


def _sparkline_points(days_list: list[dict], peak: int,
                      w: int = 160, h: int = 36) -> str:
    """Polyline points for the overview card's 7-day token sparkline."""
    n = len(days_list)
    if n < 2:
        return ""
    step = w / (n - 1)
    return " ".join(
        f"{round(i * step, 1)},{round(h - 2 - (h - 4) * d['tokens'] / peak, 1)}"
        for i, d in enumerate(days_list))


@router.get("/usage")
async def usage_json(
    request: Request,
    days: int = 7,
    principal: Principal = Depends(require_user_session),
):
    runs_store = _state(request, "runs")
    rows = await runs_store.usage_summary(principal.user_id, days=days)
    return {
        "days": max(1, min(days, 90)),
        "totals": _usage_totals(rows),
        "rows": rows,
    }


@router.get("/dashboard/usage")
async def usage_page(
    request: Request,
    days: int = 7,
    principal: Principal = Depends(require_user_session),
):
    runs_store = _state(request, "runs")
    window = max(1, min(days, 90))
    rows = await runs_store.usage_summary(principal.user_id, days=window)
    totals = _usage_totals(rows)

    by_day: dict[str, dict] = {}
    by_provider: dict[tuple[str, str], dict] = {}
    for row in rows:
        day = by_day.setdefault(
            row["day"], {"day": row["day"], "attempts": 0, "tokens": 0})
        day["attempts"] += row["attempts"]
        day["tokens"] += row["input_tokens"] + row["output_tokens"]
        key = (row["provider_name"], row["model_id"])
        provider = by_provider.setdefault(key, {
            "provider_name": row["provider_name"],
            "model_id": row["model_id"],
            "attempts": 0, "failovers": 0,
            "input_tokens": 0, "output_tokens": 0,
        })
        provider["attempts"] += row["attempts"]
        provider["failovers"] += row["failovers"]
        provider["input_tokens"] += row["input_tokens"]
        provider["output_tokens"] += row["output_tokens"]

    days_list = sorted(by_day.values(), key=lambda d: d["day"])
    peak = max((d["tokens"] for d in days_list), default=0) or 1
    for d in days_list:
        d["pct"] = int(round(100 * d["tokens"] / peak))

    # Chart geometry in viewBox units, computed server-side (same pattern
    # as the memory graph): the template only places rects and labels.
    chart = _day_chart_geometry(days_list, peak)

    provider_rows = sorted(
        by_provider.values(),
        key=lambda p: (-(p["input_tokens"] + p["output_tokens"]),
                       p["provider_name"], p["model_id"]))
    max_provider_tokens = max(
        (p["input_tokens"] + p["output_tokens"] for p in provider_rows),
        default=0)
    for p in provider_rows:
        tokens = p["input_tokens"] + p["output_tokens"]
        p["pct"] = int(round(100 * tokens / max_provider_tokens)) \
            if max_provider_tokens else 0

    return _page(
        "usage.html", request,
        user_email=await _email(_engine(request), principal),
        window=window,
        totals=totals,
        days_rows=days_list,
        chart=chart,
        provider_rows=provider_rows,
    )


# ---------------------------------------------------------------------------
# Settings (Phase 5 PR-5E)


def _pw_error_text(code: str | None) -> str | None:
    """Fixed messages for the bounded pw_error codes POST /auth/password
    redirects back with - query strings are never rendered verbatim."""
    if code == "weak_password":
        return f"Password must be at least {MIN_PASSWORD_LEN} characters."
    if code == "wrong_password":
        return "Current password is incorrect."
    if code == "password_exists":
        return "This account already has a password; use the change form."
    return None


@router.get("/dashboard/settings")
async def settings_page(
    request: Request,
    principal: Principal = Depends(require_user_session),
):
    engine = _engine(request)
    flags = [
        ("Browser sessions", SessionManager.available()),
        ("GitHub login", bool(settings.github_client_id())),
        ("Memory writes", settings.memory_enabled()),
        ("Continuity engine", settings.continuity_enabled()),
        ("Send-time compression", settings.compression_enabled()),
        ("In-app voice", settings.voice_enabled()),
    ]
    # Phase 1 self-service: the user's own request-shaping overrides plus
    # the server defaults they fall through to (shown as hints).
    user_overrides = await UserSettingsStore(engine).overrides_for(
        principal.user_id)
    return _page(
        "settings.html", request,
        user_email=await _email(engine, principal),
        has_password=await UserService(engine).has_password(
            principal.user_id),
        min_password_len=MIN_PASSWORD_LEN,
        pw_error=_pw_error_text(request.query_params.get("pw_error")),
        pw_saved=request.query_params.get("pw_saved") == "1",
        flags=flags,
        user_overrides=user_overrides,
        defaults={
            "memory": settings.memory_enabled(),
            "continuity": settings.continuity_enabled(),
            "compression": settings.compression_enabled(),
            "relay": settings.relay_enabled(),
            "history_max_turns": settings.history_max_turns(),
            "voice": settings.voice_enabled(),
        },
        settings_saved=request.query_params.get("saved") == "1",
    )


@router.post("/dashboard/settings")
async def save_request_settings(
    request: Request,
    principal: Principal = Depends(require_user_session),
):
    """Save the per-user request-shaping overrides (Phase 1 self-service).

    Each toggle posts ``on`` / ``off`` / anything-else (= follow the server
    default, key omitted from storage); ``history_max_turns`` empty means
    default and ``0`` means no cap. Validation is save-time only
    (:func:`clean_overrides`, 400-class) - the request path degrades
    defensively."""
    body = await _payload(request)
    overrides = {}
    for key in ("memory", "continuity", "compression", "relay", "voice"):
        value = str(body.get(key) or "").strip().lower()
        if value == "on":
            overrides[key] = True
        elif value == "off":
            overrides[key] = False
    raw_cap = str(body.get("history_max_turns") or "").strip()
    if raw_cap:
        try:
            overrides["history_max_turns"] = int(raw_cap)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail={"error": {
                    "message": "History turn cap must be a whole number "
                               "(0 = no cap).",
                    "type": "invalid_request_error"}},
            ) from None
    try:
        cleaned = clean_overrides(overrides)
    except (ValueError, UnknownOverrideKeyError) as e:
        raise HTTPException(
            status_code=400,
            detail={"error": {"message": str(e),
                              "type": "invalid_request_error"}},
        ) from None
    await UserSettingsStore(_engine(request)).save_overrides(
        principal.user_id, cleaned)
    await _audit(
        request, "settings.overrides.updated",
        actor_user_id=principal.user_id,
        resource_type="user_settings",
        resource_id=str(principal.user_id),
        meta={"keys": sorted(cleaned)},
    )
    if _wants_html(request):
        return RedirectResponse("/dashboard/settings?saved=1", status_code=303)
    return {"ok": True, "overrides": cleaned}


# ---------------------------------------------------------------------------
# Guided setup (Omniroute-style onboarding): connect a provider, mint a
# key, copy the client config. Two keys total - this page is the signpost
# connecting the machinery that already exists.


@router.get("/dashboard/setup")
async def setup_page(
    request: Request,
    principal: Principal = Depends(require_user_session),
):
    engine = _engine(request)
    from invincible.core.credential_store import ByokCredentialStore

    provider_rows = await ByokCredentialStore(engine).list_for_user(
        principal.user_id)
    keys = await ApiKeyStore(engine).list(principal.user_id)
    active_keys = [k for k in keys if k["revoked_at"] is None]
    # The one-time raw key display rides the query string no-where; the
    # account page's create flow already shows it once. Here we only
    # answer "does a key exist".
    base_url = str(request.base_url).rstrip("/")
    return _page(
        "setup.html", request,
        user_email=await _email(engine, principal),
        has_provider=bool(provider_rows),
        has_key=bool(active_keys),
        api_key_prefix=(active_keys[0]["prefix"] if active_keys else None),
        base_url=base_url,
        # Pre-fills the Codex config snippet so it's copy-paste ready;
        # placeholder until the first provider exists.
        codex_model=(
            provider_rows[0]["model_id"] if provider_rows
            else "model-id-from-providers"),
        catalog_keys=[
            {"key": key, "label": entry["label"]}
            for key, entry in sorted(
                _provider_catalog_items(), key=lambda kv: kv[1]["label"])
        ],
    )


def _provider_catalog_items():
    from invincible.core.provider_catalog import CATALOG

    return CATALOG.items()


# ---------------------------------------------------------------------------
# MCP grants (Phase 3; Q1 decision 2026-08-30: /mcp stays OAuth-ONLY. This
# page manages the OAuth clients/tokens behind /mcp - it never accepts inv_
# keys itself and nothing here touches require_mcp_auth.)


@router.get("/dashboard/mcp")
async def mcp_page(
    request: Request,
    principal: Principal = Depends(require_user_session),
):
    store = _state(request, "oauth_store")
    # Every user manages only the clients they own (the ones they
    # consented to). Clients from the local-owner era - attached to the
    # dormant system row or unowned - are nobody-manageable on purpose:
    # harmless rows, rendered for no one.
    clients = await store.list_clients_manageable([principal.user_id])
    manageable = {c["client_id"] for c in clients}
    active = [
        t for t in await store.list_active_tokens()
        if not t["revoked"] and t["client_id"] in manageable
    ]
    by_client: dict[str, int] = {}
    for token in active:
        by_client[token["client_id"]] = by_client.get(token["client_id"], 0) + 1
    rows = [
        {**c, "active_tokens": by_client.get(c["client_id"], 0)}
        for c in clients
    ]
    return _page(
        "mcp.html", request,
        user_email=await _email(_engine(request), principal),
        clients=rows,
        base_url=str(request.base_url).rstrip("/"),
    )


@router.get("/dashboard/phone")
async def phone_page(
    request: Request,
    principal: Principal = Depends(require_user_session),
):
    """B2 phone shell (PWA-first, cookie realm for the page only).

    The page itself is session-gated like every dashboard page, but
    the API calls it makes use the phone owner's own inv_ key
    (localStorage, Bearer header) — realms never merge: page auth
    proves nothing for /v1/* or /agent/*, the key does.
    Meeting-notes reuse is a follow-up, not this page.
    """
    return _page(
        "phone.html", request,
        user_email=await _email(_engine(request), principal),
    )


@router.get("/dashboard/machines")
async def machines_page(
    request: Request,
    principal: Principal = Depends(require_user_session),
):
    """This account's paired machines (H6c, read-only). Structural
    isolation holds by construction: the registry tables are keyed by
    the resolved user, so a user only ever reads their own machines —
    foreign machines render exactly like absent ones (there is nothing
    to enumerate: no ids in the URL)."""
    registry = _state(request, "agent_registry")
    rows = [
        {
            **m,
            "capability_names": sorted(
                name for name, have in (m.get("capabilities") or {}).items()
                if have
            ),
        }
        for m in registry.machines_for(principal.user_id)
    ]
    return _page(
        "machines.html", request,
        user_email=await _email(_engine(request), principal),
        machines=rows,
    )


def _visible_approval_rows(
    rows: list[dict], started_at: float | None, *, now: float | None = None
) -> list[dict]:
    """Drop rows whose effective approval window has closed.

    The page deadline is advisory (the adapter's clock is authoritative),
    but showing an actionable card past it would invite an approval the
    runner is already about to reject.
    """
    ts = time.time() if now is None else float(now)
    visible: list[dict] = []
    for row in rows:
        cutoff = effective_approval_deadline(row.get("deadline"), started_at)
        if cutoff is not None and ts >= cutoff:
            continue
        item = dict(row)
        item["effective_deadline"] = cutoff
        visible.append(item)
    return visible


def _approval_cards(
    rows: list[dict], started_at: float | None, *, now: float | None = None
) -> list[dict]:
    """Owner detail cards: full args + the display-safe summary/detail."""
    cards = _visible_approval_rows(rows, started_at, now=now)
    for card in cards:
        args = card.get("args") if isinstance(card.get("args"), dict) else {}
        name = card["type"]
        card["summary"] = visible_controls(summarize_call(name, args))
        card["detail"] = approval_detail(name, args, full=True)
        command = (
            str(args.get("command", "")) if name == "execute_bash" else "")
        card["non_ascii"] = (
            name == "execute_bash"
            and any(ord(ch) > 127 for ch in command)
        )
    return cards


@router.get("/dashboard/workflows")
async def workflows_page(
    request: Request,
    principal: Principal = Depends(require_user_session),
):
    """This account's durable workflow timelines (H6c, read-only).

    Ownership is structural: every store query filters on the resolved
    user id, and there is no workflow id in the list URL.
    """
    engine = _engine(request)
    rows = await list_workflows(engine, user_id=principal.user_id)
    registry = getattr(request.app.state, "background_tasks", None)
    records = getattr(request.app.state, "task_records", None)
    task_rows: list[dict] = []
    if records is not None:
        try:
            task_rows = await records.list_for_user(principal.user_id)
        except Exception:  # noqa: BLE001 - a read page must still render
            logger.warning(
                "Could not read durable background task records",
                exc_info=True)
    # Merge durable task rows with event-derived workflows, deduping by
    # workflow id. The row is authoritative for task existence, status,
    # and timestamps; event counts/summaries still come from the timeline.
    by_id = {row["workflow_id"]: row for row in rows}
    for task_row in task_rows:
        workflow_id = task_row["workflow_id"]
        row = by_id.get(workflow_id)
        if row is None:
            row = {
                "workflow_id": workflow_id,
                "event_count": 0,
                "started_at": task_row["created_at"],
                "last_at": task_row["finished_at"] or task_row["created_at"],
                "latest_type": "",
                "latest_summary": "",
            }
            rows.append(row)
            by_id[workflow_id] = row
        else:
            row["started_at"] = task_row["created_at"]
            row["last_at"] = (
                task_row["finished_at"] or row.get("last_at")
                or task_row["created_at"]
            )
        row["durable_status"] = task_row["status"]
        row["mode"] = task_row["mode"]
    rows.sort(
        key=lambda row: row.get("last_at") or row.get("started_at") or 0.0,
        reverse=True)
    del rows[50:]

    store = getattr(request.app.state, "approval_store", None)
    pending_rows: list[dict] = []
    if store is not None:
        try:
            pending_rows = await store.pending_for_owner(principal.user_id)
        except Exception:  # noqa: BLE001 - a read page must still render
            logger.warning(
                "Could not read pending approvals for the workflow list",
                exc_info=True)
    pending_by: dict[str, list[dict]] = {}
    for pending in pending_rows:
        pending_by.setdefault(pending["workflow_id"], []).append(pending)
    now = time.time()
    for row in rows:
        if not row["workflow_id"].startswith("task-"):
            continue
        events = await list_workflow_events(
            engine, user_id=principal.user_id,
            workflow_id=row["workflow_id"])
        running = bool(
            registry and registry.is_running(
                principal.user_id, row["workflow_id"]))
        durable = row.get("durable_status")
        # A durable terminal row is not waiting for a human; never show
        # a stale approval count for it. Legacy rows keep the old rule.
        if durable is None or running:
            visible = _visible_approval_rows(
                pending_by.get(row["workflow_id"], []),
                task_started_at(events), now=now)
        else:
            visible = []
        row["approval_count"] = len(visible)
        row["task_status"] = task_status(
            running, events, awaiting_approval=bool(visible),
            durable_status=durable)
    response = _page(
        "workflows.html", request,
        user_email=await _email(engine, principal),
        workflows=rows,
        background_auto_enabled=settings.background_auto_enabled(),
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/dashboard/approvals")
async def approvals_page(
    request: Request,
    principal: Principal = Depends(require_user_session),
):
    """Cross-workflow "waiting for you" page.

    Metadata only: workflow id, tool type, requested and effective
    deadline. No tokens, args, commands, or paths - the owner detail
    page is the only surface that shows those.
    """
    engine = _engine(request)
    store = getattr(request.app.state, "approval_store", None)
    rows: list[dict] = []
    if store is not None:
        try:
            rows = await store.pending_for_owner(principal.user_id)
        except Exception:  # noqa: BLE001 - a read page must still render
            logger.warning(
                "Could not read pending approvals for the approvals page",
                exc_info=True)
    now = time.time()
    records = getattr(request.app.state, "task_records", None)
    durable_status: dict[str, str | None] = {}
    groups: dict[str, dict] = {}
    for row in rows:
        workflow_id = row["workflow_id"]
        if records is not None and workflow_id.startswith("task-"):
            if workflow_id not in durable_status:
                try:
                    task_row = await records.get(
                        workflow_id, user_id=principal.user_id)
                except Exception:  # noqa: BLE001 - keep the page readable
                    task_row = None
                durable_status[workflow_id] = (
                    task_row["status"] if task_row is not None else None)
            if durable_status[workflow_id] not in (None, RUNNING):
                # Startup purge normally removes these; defensively never
                # show an approval for a terminal (e.g. interrupted) task.
                continue
        group = groups.get(workflow_id)
        if group is None:
            events = await list_workflow_events(
                engine, user_id=principal.user_id,
                workflow_id=workflow_id)
            group = {
                "workflow_id": workflow_id,
                "started_at": task_started_at(events),
                "approvals": [],
            }
            groups[workflow_id] = group
        cutoff = effective_approval_deadline(
            row.get("deadline"), group["started_at"])
        if cutoff is not None and now >= cutoff:
            continue
        group["approvals"].append({
            "type": row["type"],
            "created_at": row["created_at"],
            "deadline": cutoff,
        })
    visible = [group for group in groups.values() if group["approvals"]]
    response = _page(
        "approvals.html", request,
        user_email=await _email(engine, principal),
        approval_groups=visible,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/dashboard/workflows/{workflow_id:path}")
async def workflow_detail_page(
    request: Request,
    workflow_id: str,
    principal: Principal = Depends(require_user_session),
):
    """One workflow's event timeline.

    A foreign workflow id renders the SAME 404 body as an unknown one;
    the user_id predicate in the store is the isolation boundary.
    """
    engine = _engine(request)
    events = await list_workflow_events(
        engine, user_id=principal.user_id, workflow_id=workflow_id)
    registry = getattr(request.app.state, "background_tasks", None)
    is_task = workflow_id.startswith("task-")
    running = bool(
        is_task and registry
        and registry.is_running(principal.user_id, workflow_id)
    )
    task = None
    task_row = None
    if is_task:
        store = getattr(request.app.state, "sessions", None)
        if store is not None:
            task = await store.task_result(
                workflow_id, user_id=principal.user_id)
        records = getattr(request.app.state, "task_records", None)
        if records is not None:
            task_row = await records.get(
                workflow_id, user_id=principal.user_id)
    if not events and task is None and not running and task_row is None:
        return _missing_page(
            request, "Workflow not found",
            "This workflow has no events for this account.")

    durable_status = task_row["status"] if task_row is not None else None
    started_at = task_started_at(events) if is_task else None
    approval_rows: list[dict] = []
    if is_task and (task_row is None or durable_status == RUNNING):
        # A durable terminal row (including interrupted) can never be
        # approved; only fetch live/legacy pending rows.
        approval_store = getattr(
            request.app.state, "approval_store", None)
        if approval_store is not None:
            try:
                approval_rows = await approval_store.pending_for_workflow(
                    workflow_id, owner_subject=principal.user_id,
                    include_args=True)
            except Exception:  # noqa: BLE001 - never 503 a read page
                logger.warning(
                    "Could not read pending approvals for %s",
                    workflow_id, exc_info=True)
    approvals = (
        _approval_cards(approval_rows, started_at) if is_task else [])
    status = (
        task_status(
            running, events, awaiting_approval=bool(approvals),
            durable_status=durable_status)
        if is_task else ""
    )
    # Only VISIBLE rows may claim the task is waiting for a human. Rows
    # hidden by the effective deadline are about to expire; say so.
    approval_window_closed = (
        bool(approval_rows) and not approvals and running)
    answer_html = (
        render_chat_markdown(task["answer"])
        if task is not None and task.get("answer") else ""
    )
    task_text = task.get("task_text", "") if task is not None else ""
    can_retry = bool(
        task_row is not None
        and durable_status == INTERRUPTED
        and task_text.strip())
    retry_unavailable = bool(
        task_row is not None
        and durable_status == INTERRUPTED
        and not task_text.strip())
    context = {
        "user_email": await _email(engine, principal),
        "workflow_id": workflow_id,
        "events": events,
        "task_view": is_task and (
            task is not None or running or task_row is not None),
        "task_status": status,
        "task_mode": task_row["mode"] if task_row is not None else None,
        "task_text": task_text,
        "answer_html": answer_html,
        "task_session_pk": task.get("session_pk") if task is not None else None,
        "can_cancel": running,
        "can_retry": can_retry,
        "retry_unavailable": retry_unavailable,
        "approvals": approvals,
        "approval_window_closed": approval_window_closed,
    }
    polling = request.headers.get("HX-Request") == "true"
    if polling and context["task_view"]:
        # HTMX polls this same URL; render only the swap target so the
        # fragment can replace itself without nesting the whole shell.
        response = _page("_background_task.html", request, **context)
        response.headers["Cache-Control"] = "no-store"
        return response
    if polling and is_task:
        # The poll started while the task was live, but it now has no
        # owned session (e.g. stopped before one existed), so the page
        # falls back to the plain timeline. Ask htmx for a full reload
        # instead of swapping a whole page into the fragment.
        return Response(
            status_code=200,
            headers={"HX-Refresh": "true",
                     "Cache-Control": "no-store"},
        )
    response = _page("workflow_detail.html", request, **context)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.delete("/dashboard/mcp/clients/{client_id}/tokens")
async def revoke_mcp_client_tokens(
    client_id: str,
    request: Request,
    principal: Principal = Depends(require_user_session),
):
    store = _state(request, "oauth_store")
    # Ownership predicate: foreign, unknown, and local-owner-era (unowned
    # or dormant-system-row) clients are all indistinguishable 404s
    # (anti-enumeration). A user may revoke solely on clients they own.
    client_row = await store.get_client(client_id)
    if client_row is None or client_row["owner_user_id"] != principal.user_id:
        raise HTTPException(
            status_code=404,
            detail={"error": {"message": "No such MCP client.",
                              "type": "not_found_error"}},
        )
    count = await store.revoke_client_tokens(client_id)
    await _audit(request, "oauth.tokens_revoked",
                 actor_user_id=principal.user_id,
                 resource_type="oauth_client", resource_id=client_id,
                 meta={"count": count})
    if request.headers.get("HX-Request") == "true":
        # Empty 204: htmx never swaps 204s, so confirm.js flips the token
        # count to 0 in place on success (modal + toast included); the
        # client row stays because the client is still registered.
        return Response(status_code=204)
    return {"revoked": count}
