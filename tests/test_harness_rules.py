# tests/test_harness_rules.py
"""Ablation switches for the five optional live-loop heuristics.

Each rule is default-on and read once per turn. These tests prove the
switch parsing, that OFF removes only that rule's trigger/effect, that the
iteration cap still terminates when every rule is off, and that each
firing emits one metadata-only INFO line. Provider upstreams are faked via
``httpx.MockTransport``; the OS boundary is faked by monkeypatching
``tool_executor.read_file`` / ``_run_command`` and the look tool.
"""
import asyncio
import json
import logging
import re
from pathlib import Path

import httpx
import pytest

from invincible.core import harness_rules
from invincible.core.credential_store import ByokCredentialStore
from invincible.core.settings import settings
from invincible.core.webchat_agent import MAX_TOOL_ITERATIONS, REPEAT_LIMIT
from invincible.main import app
from tests.conftest import provider_body, register_account

RULE_ENV_VARS = tuple(rule.env_var for rule in harness_rules.RULES)


@pytest.fixture(autouse=True)
def _clean_rule_env(monkeypatch):
    """No ambient INVINCIBLE_RULE_* value may leak between tests."""
    for env_var in RULE_ENV_VARS:
        monkeypatch.delenv(env_var, raising=False)


def set_rule(monkeypatch, rule_id, enabled):
    env_var = harness_rules.get_rule(rule_id).env_var
    monkeypatch.setenv(env_var, "1" if enabled else "0")


def set_all_rules(monkeypatch, enabled):
    for rule in harness_rules.RULES:
        set_rule(monkeypatch, rule.id, enabled)


# --- upstream + request helpers (same style as the golden suite) ---------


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
    offered = []
    for body in bodies:
        tools = body.get("tools")
        offered.append(
            None if tools is None
            else [tool["function"]["name"] for tool in tools])
    return offered


def observed_injections(bodies, prefixes):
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


async def post_turn(client, session_id, message="go", mode="plan"):
    resp = await client.post("/dashboard/chat/stream", json={
        "session_id": session_id, "message": message, "mode": mode})
    assert resp.status_code == 200, resp.text
    return parse_web_events(resp.text)


def tool_call_count(events):
    return len([event for event in events if event[0] == "tool_call"])


def done_payload(events):
    return [data for name, data in events if name == "done"][-1]


def look_result():
    return {
        "status": "look",
        "app": "Brave",
        "controls": [],
        "mouse": {"x": 1, "y": 1},
        "waited_ms": 10,
    }


def rule_log_messages(caplog):
    return [
        record.getMessage() for record in caplog.records
        if record.getMessage().startswith("harness_rule_fired ")
    ]


# --- scenario drivers for the isolation matrix --------------------------


async def _drive_repeat(client, router_setter, session_id):
    same = fn_call("c1", "execute_bash", {"command": "echo loop"})
    bodies, handler = scripted([
        tool_body("w1", [same]),
        tool_body("w1", [same]),
        tool_body("w1", [same]),
        provider_body("w1", content="stopped"),
    ])
    router_setter({"w1.example.com": handler})
    events = await post_turn(client, session_id, "run it", mode="auto")
    offered = offered_tool_names(bodies)
    return offered[3] is None and tool_call_count(events) == 3


async def _drive_look(client, router_setter, session_id, read_state):
    read_state["barrier"] = None
    bodies, handler = scripted([
        tool_body("w1", [fn_call("c1", "look_at_screen", {})]),
        tool_body("w1", [fn_call("c2", "read_file", {"path": "a.txt"})]),
        tool_body("w1", [fn_call("c3", "look_at_screen", {})]),
        tool_body("w1", [fn_call("c4", "read_file", {"path": "b.txt"})]),
        tool_body("w1", [fn_call("c5", "look_at_screen", {})]),
        provider_body("w1", content="stopped"),
    ])
    router_setter({"w1.example.com": handler})
    events = await post_turn(client, session_id, "look at it")
    offered = offered_tool_names(bodies)
    return offered[5] is None and tool_call_count(events) == 5


async def _drive_explore(client, router_setter, session_id, read_state,
                         explored):
    read_state["barrier"] = None
    before = explored["n"]
    bodies, handler = scripted([
        *[
            tool_body("w1", [fn_call(
                f"c{i}", "read_file", {"path": f"f{i}.txt"})])
            for i in range(1, 5)
        ],
        provider_body("w1", content="found it"),
    ])
    router_setter({"w1.example.com": handler})
    await post_turn(client, session_id, "search it")
    injections = observed_injections(
        bodies, ("Explorer findings (read-only search):",))
    return explored["n"] == before + 1 and injections[4] is not None


async def _drive_fanout(client, router_setter, session_id, read_state,
                        fanned):
    read_state["barrier"] = None
    before = fanned["n"]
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
    await post_turn(client, session_id, "investigate")
    injections = observed_injections(
        bodies, ("Supervisor findings (read-only fan-out):",))
    return fanned["n"] == before + 1 and injections[6] is not None


async def _drive_parallel(client, router_setter, session_id, read_state):
    read_state["barrier"] = asyncio.Event()
    read_state["arrived"].clear()
    read_state["timed_out"] = False
    bodies, handler = scripted([
        tool_body("w1", [
            fn_call("c1", "read_file", {"path": "one.txt"}),
            fn_call("c2", "read_file", {"path": "two.txt"}),
        ]),
        provider_body("w1", content="read both"),
    ])
    router_setter({"w1.example.com": handler})
    events = await post_turn(client, session_id, "read both")
    return (
        read_state["barrier"].is_set()
        and not read_state["timed_out"]
        and tool_call_count(events) == 2
    )


# --- settings + registry -------------------------------------------------


def test_all_rules_default_on():
    assert harness_rules.rule_ids() == (
        "repeat_guard", "look_guard", "explore", "fanout",
        "parallel_reads",
    )
    for rule in harness_rules.RULES:
        assert rule.purpose
        assert settings.harness_rule_enabled(rule.id) is True


@pytest.mark.parametrize("value", ["0", "false", "off", "FALSE", "Off",
                                   " oFf "])
def test_off_values_disable_every_rule(monkeypatch, value):
    for rule in harness_rules.RULES:
        monkeypatch.setenv(rule.env_var, value)
    assert [
        settings.harness_rule_enabled(rule.id)
        for rule in harness_rules.RULES
    ] == [False] * len(harness_rules.RULES)


@pytest.mark.parametrize("value", ["", "1", "true", "on", "yes",
                                   "garbage", "  "])
def test_garbage_values_keep_every_rule_enabled(monkeypatch, value):
    for rule in harness_rules.RULES:
        monkeypatch.setenv(rule.env_var, value)
    assert [
        settings.harness_rule_enabled(rule.id)
        for rule in harness_rules.RULES
    ] == [True] * len(harness_rules.RULES)


def test_unknown_rule_id_raises():
    with pytest.raises(KeyError):
        harness_rules.get_rule("repeat_gaurd")
    with pytest.raises(KeyError):
        settings.harness_rule_enabled("repeat_gaurd")


def test_registry_matches_configuration_docs():
    docs = (
        Path(__file__).resolve().parents[1]
        / "docs" / "CONFIGURATION.md"
    ).read_text(encoding="utf-8")
    registered = {rule.env_var for rule in harness_rules.RULES}
    documented = set(re.findall(
        r"\| `(INVINCIBLE_RULE_[A-Z_]+)` \|", docs))
    assert documented == registered
    for rule in harness_rules.RULES:
        assert f"`{rule.env_var}`" in docs


# --- per-rule OFF behaviour ---------------------------------------------


async def test_repeat_guard_off_keeps_tools_after_three_identical_calls(
        client, byok_env, router_setter, monkeypatch):
    set_rule(monkeypatch, "repeat_guard", False)
    same = fn_call("c1", "execute_bash", {"command": "echo loop"})
    bodies, handler = scripted([
        tool_body("w1", [same]),
        tool_body("w1", [same]),
        tool_body("w1", [same]),
        tool_body("w1", [same]),
        provider_body("w1", content="kept going"),
    ])
    router_setter({"w1.example.com": handler})

    async def fake_run(command, timeout=30.0):
        return {"status": "ok", "output": command.split()[-1]}

    import invincible.core.tool_executor as te

    monkeypatch.setattr(te, "_run_command", fake_run)
    await agent_user(client, "rules-repeat-off@example.com")

    events = await post_turn(
        client, "rules-repeat-off", "run it", mode="auto")
    offered = offered_tool_names(bodies)
    assert len(offered) == 5
    assert all(names for names in offered)
    assert tool_call_count(events) == 4


async def test_look_guard_off_keeps_loop_open(
        client, byok_env, router_setter, monkeypatch):
    set_rule(monkeypatch, "look_guard", False)
    bodies, handler = scripted([
        tool_body("w1", [fn_call("c1", "look_at_screen", {})]),
        tool_body("w1", [fn_call("c2", "read_file", {"path": "a.txt"})]),
        tool_body("w1", [fn_call("c3", "look_at_screen", {})]),
        tool_body("w1", [fn_call("c4", "read_file", {"path": "b.txt"})]),
        tool_body("w1", [fn_call("c5", "look_at_screen", {})]),
        tool_body("w1", [fn_call("c6", "look_at_screen", {})]),
        provider_body("w1", content="kept looking"),
    ])
    router_setter({"w1.example.com": handler})

    async def fake_read(path, *args):
        return {"status": "read", "path": path, "content": "same"}

    async def fake_look(executor, args=None):
        return look_result()

    import invincible.core.tool_executor as te
    import invincible.core.webchat_agent as wa

    monkeypatch.setattr(te, "read_file", fake_read)
    monkeypatch.setattr(wa, "_run_look_at_screen", fake_look)
    await agent_user(client, "rules-look-off@example.com")

    events = await post_turn(client, "rules-look-off", "look at it")
    offered = offered_tool_names(bodies)
    assert len(offered) == 7
    assert all(names for names in offered)
    assert tool_call_count(events) == 6
    assert len([
        event for event in events
        if event[0] == "tool_call" and event[1]["name"] == "look_at_screen"
    ]) == 4


async def test_explore_off_never_calls_run_explore(
        client, byok_env, router_setter, monkeypatch):
    set_rule(monkeypatch, "explore", False)
    calls = [
        fn_call(f"c{i}", "read_file", {"path": f"f{i}.txt"})
        for i in range(1, 5)
    ]
    bodies, handler = scripted([
        *[tool_body("w1", [call]) for call in calls],
        provider_body("w1", content="did it myself"),
    ])
    router_setter({"w1.example.com": handler})

    async def fake_read(path, *args):
        return {"status": "read", "path": path, "content": path}

    explored = {"n": 0}

    async def fake_explore(task, **kwargs):
        explored["n"] += 1
        return {"summary": "should not appear", "calls": 1}

    import invincible.core.harness_explore as explorer
    import invincible.core.tool_executor as te

    monkeypatch.setattr(te, "read_file", fake_read)
    monkeypatch.setattr(explorer, "run_explore", fake_explore)
    await agent_user(client, "rules-explore-off@example.com")

    events = await post_turn(client, "rules-explore-off", "search it")
    injections = observed_injections(
        bodies, ("Explorer findings (read-only search):",))
    assert explored["n"] == 0
    assert all(item is None for item in injections)
    assert done_payload(events)["explorer_calls"] == 0
    assert tool_call_count(events) == 4


async def test_fanout_off_never_calls_run_fanout(
        client, byok_env, router_setter, monkeypatch):
    set_rule(monkeypatch, "fanout", False)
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
        provider_body("w1", content="did it myself"),
    ])
    router_setter({"w1.example.com": handler})

    async def fake_read(path, *args):
        return {"status": "read", "path": path, "content": path}

    fanned = {"n": 0}

    async def fake_fanout(task, **kwargs):
        fanned["n"] += 1
        return {"findings": "should not appear", "calls": 1, "steps": []}

    import invincible.core.harness_fanout as fanout
    import invincible.core.tool_executor as te

    monkeypatch.setattr(te, "read_file", fake_read)
    monkeypatch.setattr(fanout, "run_fanout", fake_fanout)
    await agent_user(client, "rules-fanout-off@example.com")

    events = await post_turn(client, "rules-fanout-off", "investigate")
    injections = observed_injections(
        bodies, ("Supervisor findings (read-only fan-out):",))
    assert fanned["n"] == 0
    assert all(item is None for item in injections)
    assert done_payload(events)["fanout_calls"] == 0
    assert tool_call_count(events) == 6


async def test_parallel_reads_off_runs_sequentially(
        client, byok_env, router_setter, monkeypatch):
    set_rule(monkeypatch, "parallel_reads", False)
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
    sequential = {"timed_out": False}

    async def fake_read(path, *args):
        arrived.add(path)
        if len(arrived) == 2:
            both_started.set()
        try:
            await asyncio.wait_for(both_started.wait(), timeout=0.2)
        except asyncio.TimeoutError:
            sequential["timed_out"] = True
        return {"status": "read", "path": path, "content": path}

    import invincible.core.tool_executor as te

    monkeypatch.setattr(te, "read_file", fake_read)
    await agent_user(client, "rules-parallel-off@example.com")

    events = await post_turn(client, "rules-parallel-off", "read both")
    assert sequential["timed_out"] is True
    assert tool_call_count(events) == 2
    assert done_payload(events)["tools_used"] == 2


async def test_identical_calls_with_guards_on_close_early(
        client, byok_env, router_setter, monkeypatch):
    set_all_rules(monkeypatch, True)
    same = fn_call("c1", "execute_bash", {"command": "echo same"})
    bodies, handler = scripted([
        *[tool_body("w1", [same]) for _ in range(REPEAT_LIMIT)],
        provider_body("w1", content="closed early"),
    ])
    router_setter({"w1.example.com": handler})

    async def fake_run(command, timeout=30.0):
        return {"status": "ok", "output": command.split()[-1]}

    import invincible.core.tool_executor as te

    monkeypatch.setattr(te, "_run_command", fake_run)
    await agent_user(client, "rules-identical-on@example.com")

    events = await post_turn(
        client, "rules-identical-on", "keep going", mode="auto")
    offered = offered_tool_names(bodies)
    assert len(offered) == REPEAT_LIMIT + 1
    assert all(names for names in offered[:REPEAT_LIMIT])
    assert offered[REPEAT_LIMIT] is None
    assert tool_call_count(events) == REPEAT_LIMIT


async def test_identical_calls_with_all_rules_off_stop_at_iteration_cap(
        client, byok_env, router_setter, monkeypatch, caplog):
    set_all_rules(monkeypatch, False)
    caplog.set_level(logging.INFO, logger="invincible.webchat.agent")
    same = fn_call("c1", "execute_bash", {"command": "echo same"})
    bodies, handler = scripted([
        *[tool_body("w1", [same])
          for _ in range(MAX_TOOL_ITERATIONS + 1)],
        provider_body("w1", content="out of budget"),
    ])
    router_setter({"w1.example.com": handler})

    async def fake_run(command, timeout=30.0):
        return {"status": "ok", "output": command.split()[-1]}

    import invincible.core.tool_executor as te

    monkeypatch.setattr(te, "_run_command", fake_run)
    await agent_user(client, "rules-identical-off-cap@example.com")

    events = await post_turn(
        client, "rules-identical-off-cap", "keep going", mode="auto")
    offered = offered_tool_names(bodies)
    assert len(offered) == MAX_TOOL_ITERATIONS + 2
    assert all(names for names in offered[:-1])
    assert offered[-1] is None
    assert tool_call_count(events) == MAX_TOOL_ITERATIONS + 1
    assert rule_log_messages(caplog) == []


async def test_all_rules_off_still_stops_at_iteration_cap(
        client, byok_env, router_setter, monkeypatch, caplog):
    set_all_rules(monkeypatch, False)
    caplog.set_level(logging.INFO, logger="invincible.webchat.agent")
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
    await agent_user(client, "rules-all-off@example.com")

    events = await post_turn(
        client, "rules-all-off", "keep going", mode="auto")
    offered = offered_tool_names(bodies)
    assert len(offered) == MAX_TOOL_ITERATIONS + 2
    assert all(names for names in offered[:-1])
    assert offered[-1] is None
    assert tool_call_count(events) == MAX_TOOL_ITERATIONS + 1
    assert rule_log_messages(caplog) == []


# --- isolation -----------------------------------------------------------


async def test_repeat_guard_off_does_not_change_other_rules(
        client, byok_env, router_setter, monkeypatch):
    set_rule(monkeypatch, "repeat_guard", False)
    await agent_user(client, "rules-isolation@example.com")

    import invincible.core.harness_explore as explorer
    import invincible.core.harness_fanout as fanout
    import invincible.core.tool_executor as te
    import invincible.core.webchat_agent as wa

    async def fake_read(path, *args):
        return {"status": "read", "path": path, "content": path}

    async def fake_look(executor, args=None):
        return look_result()

    monkeypatch.setattr(wa, "_run_look_at_screen", fake_look)

    # parallel_reads still batches two reads.
    arrived = set()
    both_started = asyncio.Event()

    async def barrier_read(path, *args):
        arrived.add(path)
        if len(arrived) == 2:
            both_started.set()
        await asyncio.wait_for(both_started.wait(), timeout=1)
        return {"status": "read", "path": path, "content": path}

    monkeypatch.setattr(te, "read_file", barrier_read)
    bodies, handler = scripted([
        tool_body("w1", [
            fn_call("c1", "read_file", {"path": "one.txt"}),
            fn_call("c2", "read_file", {"path": "two.txt"}),
        ]),
        provider_body("w1", content="read both"),
    ])
    router_setter({"w1.example.com": handler})
    events = await post_turn(client, "iso-parallel", "read both")
    assert both_started.is_set()
    assert tool_call_count(events) == 2

    # look_guard still closes after three identical looks.
    monkeypatch.setattr(te, "read_file", fake_read)
    bodies, handler = scripted([
        tool_body("w1", [fn_call("c1", "look_at_screen", {})]),
        tool_body("w1", [fn_call("c2", "read_file", {"path": "a.txt"})]),
        tool_body("w1", [fn_call("c3", "look_at_screen", {})]),
        tool_body("w1", [fn_call("c4", "read_file", {"path": "b.txt"})]),
        tool_body("w1", [fn_call("c5", "look_at_screen", {})]),
        provider_body("w1", content="screen stuck"),
    ])
    router_setter({"w1.example.com": handler})
    events = await post_turn(client, "iso-look", "look at it")
    offered = offered_tool_names(bodies)
    assert offered[5] is None
    assert tool_call_count(events) == 5

    # explore still fires after four consecutive reads.
    explored = {"n": 0}

    async def fake_explore(task, **kwargs):
        explored["n"] += 1
        return {"summary": "found the thing", "calls": 2}

    monkeypatch.setattr(explorer, "run_explore", fake_explore)
    bodies, handler = scripted([
        *[
            tool_body("w1", [fn_call(
                f"c{i}", "read_file", {"path": f"f{i}.txt"})])
            for i in range(1, 5)
        ],
        provider_body("w1", content="found it"),
    ])
    router_setter({"w1.example.com": handler})
    events = await post_turn(client, "iso-explore", "search it")
    injections = observed_injections(
        bodies, ("Explorer findings (read-only search):",))
    assert explored["n"] == 1
    assert injections[4] == [
        "Explorer findings (read-only search):\nfound the thing"]
    assert done_payload(events)["explorer_calls"] == 2

    # fanout still fires after six multi-plane reads.
    fanned = {"n": 0}

    async def fake_fanout(task, **kwargs):
        fanned["n"] += 1
        return {"findings": "merged finding", "calls": 3, "steps": []}

    monkeypatch.setattr(fanout, "run_fanout", fake_fanout)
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
    events = await post_turn(client, "iso-fanout", "investigate")
    injections = observed_injections(
        bodies, ("Supervisor findings (read-only fan-out):",))
    assert fanned["n"] == 1
    assert injections[6] == [
        "Supervisor findings (read-only fan-out):\nmerged finding"]
    assert done_payload(events)["fanout_calls"] == 3


async def test_each_rule_off_leaves_the_other_four_working(
        client, byok_env, router_setter, monkeypatch):
    await agent_user(client, "rules-matrix@example.com")

    import invincible.core.harness_explore as explorer
    import invincible.core.harness_fanout as fanout
    import invincible.core.tool_executor as te
    import invincible.core.webchat_agent as wa

    read_state = {"barrier": None, "arrived": set(), "timed_out": False}
    explored = {"n": 0}
    fanned = {"n": 0}

    async def fake_read(path, *args):
        barrier = read_state["barrier"]
        if barrier is not None:
            read_state["arrived"].add(path)
            if len(read_state["arrived"]) == 2:
                barrier.set()
            try:
                await asyncio.wait_for(barrier.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                read_state["timed_out"] = True
        return {"status": "read", "path": path, "content": path}

    async def fake_look(executor, args=None):
        return look_result()

    async def fake_explore(task, **kwargs):
        explored["n"] += 1
        return {"summary": "found the thing", "calls": 2}

    async def fake_fanout(task, **kwargs):
        fanned["n"] += 1
        return {"findings": "merged finding", "calls": 3, "steps": []}

    async def fake_run(command, timeout=30.0):
        return {"status": "ok", "output": command.split()[-1]}

    monkeypatch.setattr(te, "read_file", fake_read)
    monkeypatch.setattr(te, "_run_command", fake_run)
    monkeypatch.setattr(wa, "_run_look_at_screen", fake_look)
    monkeypatch.setattr(explorer, "run_explore", fake_explore)
    monkeypatch.setattr(fanout, "run_fanout", fake_fanout)

    for target in harness_rules.rule_ids():
        set_all_rules(monkeypatch, True)
        set_rule(monkeypatch, target, False)
        for other in harness_rules.rule_ids():
            if other == target:
                continue
            session_id = f"matrix-{target}-{other}"
            if other == "repeat_guard":
                ok = await _drive_repeat(
                    client, router_setter, session_id)
            elif other == "look_guard":
                ok = await _drive_look(
                    client, router_setter, session_id, read_state)
            elif other == "explore":
                ok = await _drive_explore(
                    client, router_setter, session_id, read_state,
                    explored)
            elif other == "fanout":
                ok = await _drive_fanout(
                    client, router_setter, session_id, read_state,
                    fanned)
            else:
                ok = await _drive_parallel(
                    client, router_setter, session_id, read_state)
            assert ok, (
                f"{other} stopped working while {target} was off")


# --- firing logs ---------------------------------------------------------

async def test_each_rule_logs_once_with_metadata_only(
        client, byok_env, router_setter, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="invincible.webchat.agent")
    await agent_user(client, "rules-logs@example.com")

    import invincible.core.harness_explore as explorer
    import invincible.core.harness_fanout as fanout
    import invincible.core.tool_executor as te
    import invincible.core.webchat_agent as wa

    async def fake_read(path, *args):
        return {"status": "read", "path": path, "content": path}

    async def fake_look(executor, args=None):
        return look_result()

    monkeypatch.setattr(te, "read_file", fake_read)
    monkeypatch.setattr(wa, "_run_look_at_screen", fake_look)

    # repeat_guard
    caplog.clear()
    same = fn_call("c1", "read_file", {"path": "secret-loop.txt"})
    bodies, handler = scripted([
        tool_body("w1", [same]),
        tool_body("w1", [same]),
        tool_body("w1", [same]),
        provider_body("w1", content="done"),
    ])
    router_setter({"w1.example.com": handler})
    await post_turn(client, "log-repeat", "read it")
    messages = rule_log_messages(caplog)
    assert len(messages) == 1
    assert messages[0] == (
        "harness_rule_fired rule=repeat_guard mode=plan iteration=2 "
        "repeat_count=3")
    assert "secret" not in messages[0] and ".txt" not in messages[0]

    # look_guard
    caplog.clear()
    bodies, handler = scripted([
        tool_body("w1", [fn_call("c1", "look_at_screen", {})]),
        tool_body("w1", [fn_call("c2", "read_file", {"path": "a.txt"})]),
        tool_body("w1", [fn_call("c3", "look_at_screen", {})]),
        tool_body("w1", [fn_call("c4", "read_file", {"path": "b.txt"})]),
        tool_body("w1", [fn_call("c5", "look_at_screen", {})]),
        provider_body("w1", content="done"),
    ])
    router_setter({"w1.example.com": handler})
    await post_turn(client, "log-look", "look at it")
    messages = rule_log_messages(caplog)
    assert len(messages) == 1
    assert messages[0] == (
        "harness_rule_fired rule=look_guard mode=plan iteration=4 "
        "identical_look_count=3")
    assert ".txt" not in messages[0]

    # explore
    caplog.clear()

    async def fake_explore(task, **kwargs):
        return {"summary": "found", "calls": 2}

    monkeypatch.setattr(explorer, "run_explore", fake_explore)
    bodies, handler = scripted([
        *[
            tool_body("w1", [fn_call(
                f"c{i}", "read_file", {"path": f"f{i}.txt"})])
            for i in range(1, 5)
        ],
        provider_body("w1", content="found it"),
    ])
    router_setter({"w1.example.com": handler})
    await post_turn(client, "log-explore", "search it")
    messages = rule_log_messages(caplog)
    assert len(messages) == 1
    assert messages[0] == (
        "harness_rule_fired rule=explore mode=plan iteration=3 "
        "explore_reads=4")
    assert ".txt" not in messages[0]

    # fanout
    caplog.clear()

    async def fake_fanout(task, **kwargs):
        return {"findings": "merged", "calls": 3, "steps": []}

    monkeypatch.setattr(fanout, "run_fanout", fake_fanout)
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
    await post_turn(client, "log-fanout", "investigate")
    messages = rule_log_messages(caplog)
    assert len(messages) == 1
    assert messages[0] == (
        "harness_rule_fired rule=fanout mode=plan iteration=5 "
        "fanout_reads=6 fanout_planes=2")
    assert ".txt" not in messages[0]

    # parallel_reads
    caplog.clear()
    bodies, handler = scripted([
        tool_body("w1", [
            fn_call("c1", "read_file", {"path": "one.txt"}),
            fn_call("c2", "read_file", {"path": "two.txt"}),
        ]),
        provider_body("w1", content="read both"),
    ])
    router_setter({"w1.example.com": handler})
    await post_turn(client, "log-parallel", "read both")
    messages = rule_log_messages(caplog)
    assert len(messages) == 1
    assert messages[0] == (
        "harness_rule_fired rule=parallel_reads mode=plan iteration=0 "
        "read_batch=2")
    assert ".txt" not in messages[0]
