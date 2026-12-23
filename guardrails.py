"""
Guardrails — pre-request and post-response validation.

Each active rule runs a built-in check. Its action decides what a violation does:
- block:  stop the request (pre) or withhold the response (post)
- redact: replace the offending text with [REDACTED] (prohibited_topics, regex_filter) and continue
- warn:   record the violation and continue
"""
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Callable, Optional

from sqlmodel import select

from database import Guardrail, get_session

logger = logging.getLogger("ai_gateway.guardrails")

REDACTION = "[REDACTED]"


# ─── Built-in checks: return a violation message or None ────────────────────

def _check_max_length(text: str, config: dict) -> Optional[str]:
    max_chars = int(config.get("max_characters", 10000))
    if len(text) > max_chars:
        return f"Input exceeds maximum length ({len(text)}/{max_chars} characters)"
    return None


def _topic_patterns(config: dict) -> list[str]:
    return [re.escape(t) for t in config.get("topics", []) if t]


def _check_prohibited_topics(text: str, config: dict) -> Optional[str]:
    lower = text.lower()
    for topic in config.get("topics", []):
        if topic and topic.lower() in lower:
            return f"Prohibited topic detected: '{topic}'"
    return None


def _check_regex_patterns(text: str, config: dict) -> Optional[str]:
    for pattern in config.get("patterns", []):
        if re.search(pattern, text, re.IGNORECASE):
            return f"Text matches prohibited pattern: '{pattern}'"
    return None


def _check_json_output(text: str, config: dict) -> Optional[str]:
    if config.get("require_json", True):
        try:
            json.loads(text)
        except json.JSONDecodeError:
            return "Output is not valid JSON as required"
    return None


def _check_min_length(text: str, config: dict) -> Optional[str]:
    min_chars = int(config.get("min_characters", 1))
    if len(text.strip()) < min_chars:
        return f"Output too short ({len(text.strip())}/{min_chars} characters)"
    return None


BUILTIN_CHECKS: dict[str, Callable[[str, dict], Optional[str]]] = {
    "max_length": _check_max_length,
    "prohibited_topics": _check_prohibited_topics,
    "regex_filter": _check_regex_patterns,
    "json_output": _check_json_output,
    "min_length": _check_min_length,
}

# Checks whose matches can be redacted, and how to find the matches.
REDACTABLE: dict[str, Callable[[dict], list[str]]] = {
    "prohibited_topics": _topic_patterns,
    "regex_filter": lambda config: list(config.get("patterns", [])),
}


def _redact(text: str, check_type: str, config: dict) -> str:
    if check_type == "prohibited_topics":
        # One pass: later topics must not repeatedly expand the replacement label.
        patterns = _topic_patterns(config)
        return re.sub("|".join(patterns), REDACTION, text, flags=re.IGNORECASE) if patterns else text
    for pattern in REDACTABLE[check_type](config):
        text = re.sub(pattern, REDACTION, text, flags=re.IGNORECASE)
    return text


def validate_rule(check_type: str, config_json: Optional[str], action: str, stage: str) -> dict:
    """Validate a rule definition; returns the parsed config or raises ValueError."""
    if check_type not in BUILTIN_CHECKS:
        raise ValueError(f"Unknown check type '{check_type}'. Use one of: {', '.join(BUILTIN_CHECKS)}")
    if action not in ("block", "redact", "warn"):
        raise ValueError("action must be 'block', 'redact' or 'warn'")
    if stage not in ("pre", "post"):
        raise ValueError("stage must be 'pre' or 'post'")
    if action == "redact" and check_type not in REDACTABLE:
        raise ValueError(f"'{check_type}' cannot redact; use block or warn")
    try:
        config = json.loads(config_json) if config_json else {}
    except json.JSONDecodeError as e:
        raise ValueError(f"config_json is not valid JSON: {e.msg}") from None
    if not isinstance(config, dict):
        raise ValueError("config_json must be a JSON object")
    for pattern in config.get("patterns", []) if check_type == "regex_filter" else []:
        try:
            re.compile(pattern)
        except re.error as e:
            raise ValueError(f"Invalid regex '{pattern}': {e}") from None
    return config


def test_rule(check_type: str, config: dict, action: str, text: str) -> dict:
    """Run one rule definition against sample text (for the dashboard's 'test this rule')."""
    message = BUILTIN_CHECKS[check_type](text, config)
    if not message:
        return {"outcome": "passed", "message": None, "text": text}
    if action == "redact":
        return {"outcome": "redacted", "message": message, "text": _redact(text, check_type, config)}
    return {"outcome": "blocked" if action == "block" else "warned", "message": message, "text": text}


@dataclass
class GuardrailOutcome:
    text: str
    blocked: list[str] = field(default_factory=list)
    redacted: list[str] = field(default_factory=list)
    warned: list[str] = field(default_factory=list)
    checked: int = 0

    @property
    def is_blocked(self) -> bool:
        return bool(self.blocked)

    def as_trace(self) -> dict:
        return {"checked": self.checked, "blocked": self.blocked,
                "redacted": self.redacted, "warned": self.warned}


def has_rules(stage: str, model: Optional[str] = None, department: Optional[str] = None) -> bool:
    return bool(_matching_rules(stage, model, department))


def _matching_rules(stage: str, model: Optional[str], department: Optional[str]) -> list[Guardrail]:
    session = get_session()
    try:
        rules = session.exec(
            select(Guardrail).where(Guardrail.stage == stage, Guardrail.is_active == True)  # noqa: E712
        ).all()
    finally:
        session.close()
    return [
        r for r in rules
        if not (r.target_model and r.target_model != model)
        and not (r.target_department and r.target_department != department)
    ]


def run_guardrails(text: str, stage: str, model: Optional[str] = None,
                   department: Optional[str] = None, extra_rules=()) -> GuardrailOutcome:
    """Run every matching active rule for `stage`. Stops at the first blocking violation."""
    outcome = GuardrailOutcome(text=text)
    for rule in (*_matching_rules(stage, model, department), *extra_rules):
        try:
            config = json.loads(rule.config_json) if rule.config_json else {}
        except json.JSONDecodeError:
            logger.warning(f"Invalid config JSON for guardrail {rule.id}")
            continue
        check = BUILTIN_CHECKS.get(rule.check_type)
        if check is None:
            logger.warning(f"Unknown check type '{rule.check_type}' for guardrail {rule.id}")
            continue
        outcome.checked += 1
        message = check(outcome.text, config)
        if not message:
            continue
        label = f"[{rule.name}] {message}"
        if rule.action == "redact" and rule.check_type in REDACTABLE:
            outcome.text = _redact(outcome.text, rule.check_type, config)
            outcome.redacted.append(label)
        elif rule.action == "warn":
            outcome.warned.append(label)
        else:
            outcome.blocked.append(label)
            break
    return outcome
