"""Allow/deny policy rules read from the PolicyRule table. Deny rules take precedence."""
from sqlmodel import select

from database import PolicyRule, get_session


def _matches(rule: PolicyRule, resource: str, action: str, role, department) -> bool:
    if rule.resource and rule.resource != resource:
        return False
    if rule.action and rule.action != action:
        return False
    if rule.target_role and rule.target_role != role:
        return False
    if rule.target_department and rule.target_department != department:
        return False
    return True


def is_allowed(user, resource: str, action: str) -> bool:
    session = get_session()
    try:
        rules = session.exec(select(PolicyRule)).all()
    finally:
        session.close()
    role = getattr(user, "role", None)
    department = getattr(user, "department", None)
    for rule in rules:
        if rule.is_active is False:
            continue
        if rule.effect.lower() == "deny" and _matches(rule, resource, action, role, department):
            return False
    return True
