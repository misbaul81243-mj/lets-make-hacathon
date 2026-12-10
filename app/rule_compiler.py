"""Rule compiler turning English ruleset payloads into CompiledRuleset objects."""

from __future__ import annotations

from typing import Any

from app.facts import collect_condition_facts
from app.models import CompilationError, CompiledRule, CompiledRuleset, RuleOutcome
from app.rule_parser import parse_english_rule


def compile_ruleset(ruleset_dict: dict[str, Any]) -> CompiledRuleset:
    """
    Compile an incoming ruleset dict (`version`, `default`, `rules`) into a CompiledRuleset.
    Raises CompilationError if any rule cannot be parsed safely (Rule Language §1.8).
    """
    try:
        version = str(ruleset_dict["version"])
        default = ruleset_dict["default"]
        default_decision = str(default["decision"])
        default_reason = str(default["reason"])
        raw_rules = ruleset_dict["rules"]
    except (KeyError, TypeError) as exc:
        raise CompilationError(f"Malformed ruleset structure: {exc}") from exc

    compiled_rules: list[CompiledRule] = []
    for raw in raw_rules:
        if not isinstance(raw, dict):
            raise CompilationError("Rule entry must be an object")
        rule_id = str(raw["id"])
        priority = int(raw["priority"])
        enabled = bool(raw["enabled"])
        text = raw["text"]

        # Rule Language §1.2: enabled=false means the rule is skipped completely.
        if not enabled:
            try:
                when_ast, outcome, stop_flag = parse_english_rule(text)
            except CompilationError:
                when_ast = {"any": []}
                outcome = RuleOutcome(decision="APPROVE", reason="NONE", freeze=False)
                stop_flag = False
        else:
            when_ast, outcome, stop_flag = parse_english_rule(text)
        referenced: list[str] = []
        collect_condition_facts(when_ast, referenced)

        compiled_rules.append(
            CompiledRule(
                id=rule_id,
                priority=priority,
                enabled=enabled,
                when=when_ast,
                then=outcome,
                stop=stop_flag,
                referenced_facts=referenced,
            )
        )

    return CompiledRuleset(
        version=version,
        default_decision=default_decision,
        default_reason=default_reason,
        rules=compiled_rules,
    )


def make_empty_fallback_ruleset(ruleset_dict: dict[str, Any]) -> CompiledRuleset:
    """
    Build the empty fallback ruleset used after a failed SESSION_START compilation
    (Rule Language §1.8): keeps the ruleset's default decision & reason, with no rules.
    """
    version = str(ruleset_dict.get("version", ""))
    default = ruleset_dict.get("default", {})
    default_decision = str(default.get("decision", "APPROVE"))
    default_reason = str(default.get("reason", "NONE"))
    return CompiledRuleset(
        version=version,
        default_decision=default_decision,
        default_reason=default_reason,
        rules=[],
    )
