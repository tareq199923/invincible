# tests/test_sse_golden.py
"""Golden characterization of the browser-facing SSE turn stream.

``POST /dashboard/chat/stream`` is the contract the dashboard's
chat.html consumes: event names, their order, and each payload's keys
and stable values. This suite freezes that contract BEFORE the planned
agent-loop refactor (shared execution core, context masking, argument
repair, merged loop guard), so an accidental wire change fails here
with a readable diff instead of surfacing in the browser.

Capture/refresh is deliberate and local-only:

    UPDATE_GOLDEN=1 pytest tests/test_sse_golden.py

UPDATE_GOLDEN is off by default, refuses to run in CI, and every
fixture is reviewed by eye before commit. Normal runs only compare.
Volatile values (approval tokens, request ids) are placeholders.

Provider upstreams are faked with ``httpx.MockTransport`` (the
``scripted`` helper); the OS boundary is faked by monkeypatching
``tool_executor._run_command`` / ``_write_file`` / ``read_file``. No
real subprocess, filesystem, network, or model is touched.
"""
import asyncio
import copy
import difflib
import json
import os
import re

import httpx
import pytest

from invincible.core.credential_store import ByokCredentialStore
from invincible.core.webchat_agent import ApprovalWaiter
from invincible.main import app
from tests.conftest import provider_body, register_account

GOLDEN_DIR = os.path.join(os.path.dirname(__file__), "golden", "sse")
UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"

# Only the unknown-tool error's "Valid tools: ..." list is normalized: the
# registry already has its own pins, and the scenario pins the error shape.
# The test asserts the raw list against the request's offered tools first.
VALID_TOOLS_RE = re.compile(r"(?<=Valid tools: )[^.]+(?=\.)")


# --- upstream + request helpers (same style as test_webchat_agent.py) ---


async def agent_user(client, email, credential_count=1):
    registered, _ = await register_account(client, email)
    assert registered.status_code == 201, registered.text
    body = registered.json()
    store = ByokCredentialStore(app.state.engine)
    for i in range(credential_count):
        await store.create(
            user_id=body["id"],
            provider_name=f"Web{i + 1}",
            model_id=f"w{i + 1}-model",
            base_url=f"https://w{i + 1}.example.com/v1",
            api_key=f"web-key-{i + 1}",
        )
    return body["id"], body["project_id"]


def fn_call(call_id, name, args):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def tool_body(provider, calls):
    return {
        "id": "cmpl-tools",
        "model": f"{provider}-model",
        "choices": [{
            "message": {"role": "assistant", "content": None,
                        "tool_calls": calls},
        }],
    }


def scripted(responses):
    """Stateful MockTransport handler: serves each response in order
    (last repeats), recording parsed request bodies."""
    bodies = []
    state = {"i": 0}

    def handler(request):
        bodies.append(json.loads(request.content))
        resp = responses[min(state["i"], len(responses) - 1)]
        state["i"] += 1
        return resp if isinstance(resp, httpx.Response) else \
            httpx.Response(200, json=resp)

    return bodies, handler


def parse_web_events(text):
    events = []
    for part in text.split("\n\n"):
        part = part.strip()
        if not part:
            continue
        name, data = None, None
        for line in part.split("\n"):
            if line.startswith("event:"):
                name = line[len("event:"):].strip()
            elif line.startswith("data:"):
                data = json.loads(line[len("data:"):].strip())
        events.append([name, data])
    return events


def offered_tool_names(bodies):
    """Per request: the offered tool names, or None when tools are
    withheld (the closing call)."""
    offered = []
    for body in bodies:
        tools = body.get("tools")
        offered.append(
            None if tools is None
            else [tool["function"]["name"] for tool in tools])
    return offered


def observed_injections(bodies, prefixes):
    """Per request: loop-injected system messages we care about.

    Only the harness-owned fragments are recorded, never the mode
    prompt or the environment note (those carry dates and machine
    facts)."""
    observed = []
    for body in bodies:
        found = []
        for message in body.get("messages") or []:
            if message.get("role") != "system":
                continue
            content = message.get("content")
            if not isinstance(content, str):
                continue
            for prefix in prefixes:
                if content.startswith(prefix):
                    found.append(content)
        observed.append(found or None)
    return observed


async def collect_with_approval(client, body, user_id, approve):
    """Drive a manual-mode turn end to end with a concurrent approve."""
    waiter: ApprovalWaiter = app.state.webchat_approvals
    outcome: dict = {}

    async def approver():
        for _ in range(400):
            await asyncio.sleep(0.05)
            live = waiter.pending_tokens(user_id)
            if live:
                outcome["resp"] = await client.post(
                    "/dashboard/chat/approve",
                    json={"token": live[0], "approve": approve},
                )
                outcome["token"] = live[0]
                return

    async def _run():
        task = asyncio.create_task(approver())
        resp = await client.post("/dashboard/chat/stream", json=body)
        await task
        return resp

    resp = await asyncio.wait_for(_run(), timeout=60)
    assert resp.status_code == 200, resp.text
    return parse_web_events(resp.text), outcome


# --- golden compare / capture -------------------------------------------


def _normalize(events):
    """Replace volatile wire values with placeholders.

    Approval tokens are minted per request. The unknown-tool error also
    embeds the current offered tool list; that list is asserted live in
    its scenario and placeholder-ed here so adding a tool does not
    rewrite this trace. Everything else in these scenarios is
    deterministic (fake clock/fake model/fake OS)."""
    normalized = []
    for name, data in events:
        data = copy.deepcopy(data)
        if name == "approval" and isinstance(data, dict):
            data["token"] = "<approval-token>"
        if name == "tool_result" and isinstance(data, dict):
            preview = data.get("preview")
            if isinstance(preview, str):
                data["preview"] = VALID_TOOLS_RE.sub(
                    "<valid-tools>", preview)
        normalized.append([name, data])
    return normalized


def assert_golden(scenario, events, extra=None):
    """Compare the full normalized trace against the stored fixture."""
    observed = {"events": _normalize(events)}
    if extra:
        observed.update(extra)
    path = os.path.join(GOLDEN_DIR, f"{scenario}.json")
    if UPDATE:
        if os.environ.get("CI"):
            pytest.fail("UPDATE_GOLDEN must never run in CI")
        os.makedirs(GOLDEN_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(observed, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        return
    assert os.path.exists(path), (
        f"missing golden fixture {path}; capture it locally with "
        "UPDATE_GOLDEN=1 pytest tests/test_sse_golden.py")
    with open(path, encoding="utf-8") as fh:
        expected = json.load(fh)
    if observed == expected:
        return
    diff = "\n".join(difflib.unified_diff(
        json.dumps(expected, indent=2, ensure_ascii=False).splitlines(),
        json.dumps(observed, indent=2, ensure_ascii=False).splitlines(),
        fromfile=f"golden/{scenario}.json",
        tofile="observed",
        lineterm="",
    ))
    pytest.fail(f"SSE golden mismatch for {scenario}:\n{diff}")


# --- scenarios ----------------------------------------------------------


async def test_plain_text_answer(client, byok_env, router_setter):
    bodies, handler = scripted([
        provider_body("w1", content="final answer"),
    ])
    router_setter({"w1.example.com": handler})
    await agent_user(client, "sse-plain@example.com")

    resp = await client.post("/dashboard/chat/stream", json={
        "session_id": "sse-plain", "message": "hello", "mode": "plan"})
    assert resp.status_code == 200, resp.text
    assert_golden("01_plain_text", parse_web_events(resp.text))


async def test_one_read_then_answer(client, byok_env, router_setter,
                                    monkeypatch):
    bodies, handler = scripted([
        tool_body("w1", [fn_call("c1", "read_file", {"path": "a.txt"})]),
        provider_body("w1", content="read it"),
    ])
    router_setter({"w1.example.com": handler})

    async def fake_read(path, *args):
        return {"status": "read", "path": path, "content": "hello"}

    import invincible.core.tool_executor as te

    monkeypatch.setattr(te, "read_file", fake_read)
    await agent_user(client, "sse-read@example.com")

    resp = await client.post("/dashboard/chat/stream", json={
        "session_id": "sse-read", "message": "read a", "mode": "plan"})
    assert resp.status_code == 200, resp.text
    assert_golden("02_one_read", parse_web_events(resp.text))


async def test_parallel_reads(client, byok_env, router_setter, monkeypatch):
    bodies, handler = scripted([
        tool_body("w1", [
            fn_call("c1", "read_file", {"path": "one.txt"}),
            fn_call("c2", "read_file", {"path": "two.txt"}),
        ]),
        provider_body("w1", content="read both"),
    ])
    router_setter({"w1.example.com": handler})
    arrived = set()
    both_started = asyncio.Event()

    async def fake_read(path, *args):
        arrived.add(path)
        if len(arrived) == 2:
            both_started.set()
        await asyncio.wait_for(both_started.wait(), timeout=1)
        return {"status": "read", "path": path, "content": path}

    import invincible.core.tool_executor as te

    monkeypatch.setattr(te, "read_file", fake_read)
    await agent_user(client, "sse-parallel@example.com")

    resp = await client.post("/dashboard/chat/stream", json={
        "session_id": "sse-parallel", "message": "read two",
        "mode": "plan"})
    assert resp.status_code == 200, resp.text
    assert_golden("03_parallel_reads", parse_web_events(resp.text))


async def test_manual_write_approved(client, byok_env, router_setter,
                                     monkeypatch):
    bodies, handler = scripted([
        tool_body("w1", [fn_call("c1", "write_file",
                                 {"path": "x.txt", "content": "hello"})]),
        provider_body("w1", content="wrote it"),
    ])
    router_setter({"w1.example.com": handler})

    async def fake_write(path, content):
        return {"status": "written", "path": path, "bytes": len(content)}

    import invincible.core.tool_executor as te

    monkeypatch.setattr(te, "_write_file", fake_write)
    user_id, _pid = await agent_user(client, "sse-approve@example.com")

    events, outcome = await collect_with_approval(
        client,
        {"session_id": "sse-approve", "message": "write it",
         "mode": "manual"},
        user_id, True,
    )
    assert outcome.get("resp") is not None
    assert outcome["resp"].status_code == 200, outcome["resp"].text
    assert_golden("04_manual_write_approved", events)


async def test_manual_bash_denied(client, byok_env, router_setter,
                                  monkeypatch):
    bodies, handler = scripted([
        tool_body("w1", [fn_call("c1", "execute_bash",
                                 {"command": "echo nope"})]),
        provider_body("w1", content="skipped it"),
    ])
    router_setter({"w1.example.com": handler})

    async def exploding_run(command, timeout=30.0):
        raise AssertionError("denied command must never execute")

    import invincible.core.tool_executor as te

    monkeypatch.setattr(te, "_run_command", exploding_run)
    user_id, _pid = await agent_user(client, "sse-deny@example.com")

    events, outcome = await collect_with_approval(
        client,
        {"session_id": "sse-deny", "message": "run it", "mode": "manual"},
        user_id, False,
    )
    assert outcome.get("resp") is not None
    assert_golden("05_manual_bash_denied", events)


async def test_manual_approval_timeout(client, byok_env, router_setter,
                                       monkeypatch):
    bodies, handler = scripted([
        tool_body("w1", [fn_call("c1", "execute_bash",
                                 {"command": "echo slow"})]),
        provider_body("w1", content="it timed out"),
    ])
    router_setter({"w1.example.com": handler})

    async def exploding_run(command, timeout=30.0):
        raise AssertionError("timed-out command must never execute")

    import invincible.core.tool_executor as te
    import invincible.core.webchat_agent as wa

    monkeypatch.setattr(te, "_run_command", exploding_run)
    monkeypatch.setattr(wa, "APPROVAL_WAIT_SECONDS", 0.05)
    await agent_user(client, "sse-timeout@example.com")

    resp = await client.post("/dashboard/chat/stream", json={
        "session_id": "sse-timeout", "message": "run it",
        "mode": "manual"})
    assert resp.status_code == 200, resp.text
    events = parse_web_events(resp.text)
    assert_golden("06_manual_approval_timeout", events)


async def test_plan_mode_offers_no_mutating_tools(client, byok_env,
                                                  router_setter):
    bodies, handler = scripted([
        provider_body("w1", content="plan: read then verify"),
    ])
    router_setter({"w1.example.com": handler})
    await agent_user(client, "sse-plan@example.com")

    resp = await client.post("/dashboard/chat/stream", json={
        "session_id": "sse-plan", "message": "make a plan",
        "mode": "plan"})
    assert resp.status_code == 200, resp.text
    offered = offered_tool_names(bodies)
    assert offered and all(names for names in offered)
    for names in offered:
        assert "execute_bash" not in names
        assert "write_file" not in names
        assert "edit_file" not in names
        assert "read_file" in names
    events = parse_web_events(resp.text)
    assert events[-1][0] == "done"
    assert events[-1][1]["mode"] == "plan"
    assert_golden(
        "07_plan_no_mutating_tools", events,
        extra={"request_tool_names": offered},
    )


async def test_unknown_tool_is_an_error_result(client, byok_env,
                                               router_setter):
    bad_call = fn_call("c1", "frobnicate_xyz", {})
    bodies, handler = scripted([
        tool_body("w1", [bad_call]),
        provider_body("w1", content="noted"),
    ])
    router_setter({"w1.example.com": handler})
    await agent_user(client, "sse-unknown@example.com")

    resp = await client.post("/dashboard/chat/stream", json={
        "session_id": "sse-unknown", "message": "do it", "mode": "plan"})
    assert resp.status_code == 200, resp.text
    events = parse_web_events(resp.text)

    # The shape is golden-pinned; the list itself is checked live so a
    # tool added to the registry cannot silently drift the error. Compare
    # as sets AND keep the offered order.
    offered = offered_tool_names(bodies)
    assert offered[0] is not None
    result = next(data for name, data in events if name == "tool_result")
    error_text = json.loads(result["preview"])["error"]
    listed = error_text.split("Valid tools: ", 1)[1].rstrip(".").split(", ")
    assert set(listed) == set(offered[0])
    assert listed == offered[0]

    assert_golden("08_unknown_tool", events)


async def test_invalid_json_arguments_is_an_error_result(client, byok_env,
                                                         router_setter):
    bad_call = {
        "id": "c1",
        "type": "function",
        "function": {"name": "read_file", "arguments": "{not valid json"},
    }
    bodies, handler = scripted([
        tool_body("w1", [bad_call]),
        provider_body("w1", content="noted"),
    ])
    router_setter({"w1.example.com": handler})
    await agent_user(client, "sse-badargs@example.com")

    resp = await client.post("/dashboard/chat/stream", json={
        "session_id": "sse-badargs", "message": "read it",
        "mode": "plan"})
    assert resp.status_code == 200, resp.text
    assert_golden("09_invalid_json_args", parse_web_events(resp.text))


async def test_repeat_guard_closes_with_no_tools(client, byok_env,
                                                 router_setter, monkeypatch):
    same = fn_call("c1", "read_file", {"path": "loop.txt"})
    bodies, handler = scripted([
        tool_body("w1", [same]),
        tool_body("w1", [same]),
        tool_body("w1", [same]),
        provider_body("w1", content="giving up with what I have"),
    ])
    router_setter({"w1.example.com": handler})

    async def fake_read(path, *args):
        return {"status": "read", "path": path, "content": "same"}

    import invincible.core.tool_executor as te

    monkeypatch.setattr(te, "read_file", fake_read)
    await agent_user(client, "sse-repeat@example.com")

    resp = await client.post("/dashboard/chat/stream", json={
        "session_id": "sse-repeat", "message": "read it",
        "mode": "plan"})
    assert resp.status_code == 200, resp.text
    events = parse_web_events(resp.text)
    offered = offered_tool_names(bodies)
    assert len(offered) == 4
    assert offered[0] and offered[1] and offered[2]
    assert offered[3] is None
    assert len([e for e in events if e[0] == "tool_call"]) == 3
    injections = observed_injections(
        bodies, ("Same tool call repeated",))
    assert injections[3] == [
        "Same tool call repeated (read_file) - answer the user now with "
        "what you have, no more tool calls."]
    assert_golden(
        "10_repeat_guard", events,
        extra={"request_tool_names": offered,
               "request_injections": injections},
    )


async def test_iteration_cap_closes_with_no_tools(client, byok_env,
                                                  router_setter, monkeypatch):
    from invincible.core.webchat_agent import MAX_TOOL_ITERATIONS

    bodies, handler = scripted([
        *[
            tool_body("w1", [fn_call(
                f"c{i}", "execute_bash", {"command": f"echo step-{i}"})])
            for i in range(MAX_TOOL_ITERATIONS + 1)
        ],
        provider_body("w1", content="out of budget"),
    ])
    router_setter({"w1.example.com": handler})

    async def fake_run(command, timeout=30.0):
        return {"status": "ok", "output": command.split()[-1]}

    import invincible.core.tool_executor as te

    monkeypatch.setattr(te, "_run_command", fake_run)
    await agent_user(client, "sse-cap@example.com")

    resp = await client.post("/dashboard/chat/stream", json={
        "session_id": "sse-cap", "message": "keep going", "mode": "auto"})
    assert resp.status_code == 200, resp.text
    events = parse_web_events(resp.text)
    offered = offered_tool_names(bodies)
    assert len(offered) == MAX_TOOL_ITERATIONS + 2
    assert all(names for names in offered[:MAX_TOOL_ITERATIONS + 1])
    assert offered[-1] is None
    assert len([e for e in events if e[0] == "tool_call"]) == \
        MAX_TOOL_ITERATIONS + 1
    injections = observed_injections(
        bodies, ("Tool budget exhausted",))
    assert injections[-1] == [
        "Tool budget exhausted - answer the user now with what you have, "
        "no more tool calls."]
    assert_golden(
        "11_iteration_cap", events,
        extra={"request_tool_names": offered,
               "request_injections": injections},
    )


async def test_identical_look_results_close_with_no_tools(
        client, byok_env, router_setter, monkeypatch):
    seq = [
        tool_body("w1", [fn_call("c1", "look_at_screen", {})]),
        tool_body("w1", [fn_call("c2", "read_file",
                                {"path": "a.txt"})]),
        tool_body("w1", [fn_call("c3", "look_at_screen", {})]),
        tool_body("w1", [fn_call("c4", "read_file",
                                {"path": "a.txt"})]),
        tool_body("w1", [fn_call("c5", "look_at_screen", {})]),
        provider_body("w1", content="screen is stuck, answering"),
    ]
    bodies, handler = scripted(seq)
    router_setter({"w1.example.com": handler})
    look_reads = {"n": 0}

    async def fake_look(executor, args=None):
        look_reads["n"] += 1
        return {"status": "look", "app": "Brave",
                "controls": [{"id": "C1", "kind": "button",
                              "label": "Play", "x": 500, "y": 500}],
                "mouse": {"x": 1, "y": 1},
                "size": {"w": 100, "h": 100},
                "waited_ms": 40 * look_reads["n"]}

    async def fake_read(path, *args):
        return {"status": "read", "path": path, "content": "same"}

    import invincible.core.tool_executor as te
    import invincible.core.webchat_agent as wa

    monkeypatch.setattr(wa, "_run_look_at_screen", fake_look)
    monkeypatch.setattr(te, "read_file", fake_read)
    await agent_user(client, "sse-look@example.com")

    resp = await client.post("/dashboard/chat/stream", json={
        "session_id": "sse-look", "message": "play it", "mode": "plan"})
    assert resp.status_code == 200, resp.text
    events = parse_web_events(resp.text)
    offered = offered_tool_names(bodies)
    assert offered[:5] == [offered[0]] * 5
    assert offered[5] is None
    assert len([e for e in events if e[0] == "tool_call"]) == 5
    injections = observed_injections(
        bodies, ("The screen is unchanged",))
    assert injections[5] == [
        "The screen is unchanged across looks - answer the user now with "
        "what you have, no more tool calls."]
    assert_golden(
        "12_identical_look_guard", events,
        extra={"request_tool_names": offered,
               "request_injections": injections},
    )


async def test_provider_failure_mid_turn(client, byok_env, router_setter,
                                         monkeypatch):
    bodies, handler = scripted([
        tool_body("w1", [fn_call("c1", "read_file", {"path": "a.txt"})]),
        httpx.Response(500, json={"error": {"message": "upstream boom"}}),
    ])
    router_setter({"w1.example.com": handler})

    async def fake_read(path, *args):
        return {"status": "read", "path": path, "content": "hello"}

    import invincible.core.tool_executor as te

    monkeypatch.setattr(te, "read_file", fake_read)
    user_id, project_id = await agent_user(
        client, "sse-provider-fail@example.com")

    resp = await client.post("/dashboard/chat/stream", json={
        "session_id": "sse-provider-fail", "message": "read it",
        "mode": "plan"})
    assert resp.status_code == 200, resp.text
    events = parse_web_events(resp.text)
    assert events[-1][0] == "error"
    history = await app.state.sessions.load(
        "sse-provider-fail", user_id=user_id, project_id=project_id)
    assert [m.get("role") for m in history] == [
        "user", "assistant", "tool"]
    assert_golden("13_provider_failure", events)


async def test_explore_trigger_after_consecutive_reads(
        client, byok_env, router_setter, monkeypatch):
    calls = [
        fn_call(f"c{i}", "read_file", {"path": f"f{i}.txt"})
        for i in range(1, 5)
    ]
    bodies, handler = scripted([
        *[tool_body("w1", [call]) for call in calls],
        provider_body("w1", content="found it"),
    ])
    router_setter({"w1.example.com": handler})

    async def fake_read(path, *args):
        return {"status": "read", "path": path, "content": path}

    async def fake_explore(task, **kwargs):
        return {"summary": "found the thing", "calls": 2}

    import invincible.core.harness_explore as explorer
    import invincible.core.tool_executor as te

    monkeypatch.setattr(te, "read_file", fake_read)
    monkeypatch.setattr(explorer, "run_explore", fake_explore)
    await agent_user(client, "sse-explore@example.com")

    resp = await client.post("/dashboard/chat/stream", json={
        "session_id": "sse-explore", "message": "search it",
        "mode": "plan"})
    assert resp.status_code == 200, resp.text
    events = parse_web_events(resp.text)
    injections = observed_injections(
        bodies, ("Explorer findings (read-only search):",))
    assert injections[4] == [
        "Explorer findings (read-only search):\nfound the thing"]
    assert events[-1][0] == "done"
    assert events[-1][1]["explorer_calls"] == 2
    assert_golden(
        "14_explore_trigger", events,
        extra={"request_injections": injections},
    )


async def test_fanout_trigger_across_two_planes(
        client, byok_env, router_setter, monkeypatch):
    reads = [
        fn_call("c1", "read_file", {"path": "a.txt"}),
        fn_call("c2", "memory_list", {}),
        fn_call("c3", "read_file", {"path": "b.txt"}),
        fn_call("c4", "memory_list", {}),
        fn_call("c5", "read_file", {"path": "c.txt"}),
        fn_call("c6", "memory_list", {}),
    ]
    bodies, handler = scripted([
        *[tool_body("w1", [call]) for call in reads],
        provider_body("w1", content="merged answer"),
    ])
    router_setter({"w1.example.com": handler})

    async def fake_read(path, *args):
        return {"status": "read", "path": path, "content": path}

    async def fake_fanout(task, **kwargs):
        return {"findings": "merged finding", "calls": 3, "steps": []}

    import invincible.core.harness_fanout as fanout
    import invincible.core.tool_executor as te

    monkeypatch.setattr(te, "read_file", fake_read)
    monkeypatch.setattr(fanout, "run_fanout", fake_fanout)
    await agent_user(client, "sse-fanout@example.com")

    resp = await client.post("/dashboard/chat/stream", json={
        "session_id": "sse-fanout", "message": "investigate it",
        "mode": "plan"})
    assert resp.status_code == 200, resp.text
    events = parse_web_events(resp.text)
    injections = observed_injections(
        bodies, ("Supervisor findings (read-only fan-out):",))
    assert injections[6] == [
        "Supervisor findings (read-only fan-out):\nmerged finding"]
    assert events[-1][0] == "done"
    assert events[-1][1]["fanout_calls"] == 3
    assert_golden(
        "15_fanout_trigger", events,
        extra={"request_injections": injections},
    )
