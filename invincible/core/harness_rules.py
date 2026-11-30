# invincible/core/harness_rules.py
"""Registry of the optional live-loop heuristics and their ablation env
vars.

Each rule is an independent, default-on switch read once per agent turn.
This module is pure metadata: it must never import ``webchat_agent`` (or
anything that does), so both the settings surface and tests can resolve a
rule id without loading the loop. Unknown ids raise ``KeyError`` so a typo
in an eval label fails loudly instead of silently measuring the default.
"""
from typing import NamedTuple


class HarnessRule(NamedTuple):
    """One switchable live-loop heuristic."""

    id: str
    env_var: str
    purpose: str


RULES: tuple[HarnessRule, ...] = (
    HarnessRule(
        "repeat_guard",
        "INVINCIBLE_RULE_REPEAT_GUARD",
        "End the tool loop after three identical dispatched calls.",
    ),
    HarnessRule(
        "look_guard",
        "INVINCIBLE_RULE_LOOK_GUARD",
        "End the tool loop after three identical look_at_screen results.",
    ),
    HarnessRule(
        "explore",
        "INVINCIBLE_RULE_EXPLORE",
        "Delegate a read spiral to the explore sub-agent after the "
        "consecutive-read threshold.",
    ),
    HarnessRule(
        "fanout",
        "INVINCIBLE_RULE_FANOUT",
        "Delegate multi-plane read breadth to the fan-out sub-agents.",
    ),
    HarnessRule(
        "parallel_reads",
        "INVINCIBLE_RULE_PARALLEL_READS",
        "Run all-read-only multi-call turns concurrently up to the batch "
        "cap.",
    ),
)

_BY_ID: dict[str, HarnessRule] = {rule.id: rule for rule in RULES}


def rule_ids() -> tuple[str, ...]:
    """Every registered rule id, in stable order."""
    return tuple(rule.id for rule in RULES)


def get_rule(rule_id: str) -> HarnessRule:
    """Resolve one rule by id; unknown ids raise ``KeyError``."""
    try:
        return _BY_ID[rule_id]
    except KeyError:
        raise KeyError(f"unknown harness rule: {rule_id!r}") from None
