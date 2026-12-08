"""Structured audit log writes. Details never contain prompt text or PII values."""
import logging
from datetime import datetime, timezone
from typing import Optional

from database import AuditLog, get_session

logger = logging.getLogger("ai_gateway")


def log_audit(
    action: str,
    username: Optional[str] = None,
    user_id: Optional[int] = None,
    details: Optional[str] = None,
    masked_prompt: Optional[str] = None,
    tokens_used: Optional[int] = None,
    cost_usd: Optional[float] = None,
):
    logger.info(f"[AUDIT] user={username} action={action} tokens={tokens_used} cost={cost_usd}")
    session = get_session()
    try:
        session.add(AuditLog(
            user_id=user_id,
            action=action,
            timestamp=datetime.now(timezone.utc).isoformat(),
            details=details,
            masked_prompt=masked_prompt,
            username=username,
            tokens_used=tokens_used,
            cost_usd=cost_usd,
        ))
        session.commit()
    finally:
        session.close()
