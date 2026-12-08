"""
Upstream provider keys stored in the database, encrypted at rest with Fernet.

The router uses a stored key only when the provider's environment variable is unset.
Encryption uses ENCRYPTION_KEY if set, otherwise a key derived from JWT_SECRET_KEY; keys are
never stored in plaintext. Generate a dedicated key with:
    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""
import base64
import hashlib
import logging
import os
from datetime import datetime, timezone
from typing import List, Optional

from cryptography.fernet import Fernet, InvalidToken
from sqlmodel import select

from config import settings
from database import VirtualKey, get_session

logger = logging.getLogger("ai_gateway.key_manager")


def _get_fernet() -> Fernet:
    explicit = os.getenv("ENCRYPTION_KEY", "").strip()
    if explicit:
        return Fernet(explicit.encode())
    derived = hashlib.sha256(("ai-gateway-provider-keys:" + settings.jwt_secret_key).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_key(plaintext: str) -> str:
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt_key(ciphertext: str) -> Optional[str]:
    try:
        return _get_fernet().decrypt(ciphertext.encode()).decode()
    except (InvalidToken, ValueError):
        logger.error("A stored provider key could not be decrypted (encryption key changed?)")
        return None


def store_virtual_key(provider: str, key_name: str, api_key: str, created_by: str) -> int:
    session = get_session()
    try:
        vk = VirtualKey(
            provider=provider, key_name=key_name, encrypted_key=encrypt_key(api_key),
            is_active=True, created_by=created_by, created_at=datetime.now(timezone.utc).isoformat(),
        )
        session.add(vk)
        session.commit()
        session.refresh(vk)
        return vk.id
    finally:
        session.close()


def get_active_key(provider: str) -> Optional[str]:
    """Most recent active, decryptable stored key for a provider."""
    session = get_session()
    try:
        rows = session.exec(
            select(VirtualKey).where(VirtualKey.provider == provider, VirtualKey.is_active == True)  # noqa: E712
            .order_by(VirtualKey.id.desc())
        ).all()
    finally:
        session.close()
    for vk in rows:
        key = decrypt_key(vk.encrypted_key)
        if key:
            return key
    return None


def list_virtual_keys(provider: Optional[str] = None) -> List[dict]:
    """List stored provider keys, exposing only the last 4 characters."""
    session = get_session()
    try:
        query = select(VirtualKey)
        if provider:
            query = query.where(VirtualKey.provider == provider)
        keys = session.exec(query).all()
    finally:
        session.close()
    out = []
    for k in keys:
        plain = decrypt_key(k.encrypted_key) if k.encrypted_key else None
        out.append({
            "id": k.id,
            "provider": k.provider,
            "key_name": k.key_name,
            "is_active": k.is_active,
            "created_by": k.created_by,
            "created_at": k.created_at,
            "key_preview": f"…{plain[-4:]}" if plain else None,
        })
    return out


def revoke_virtual_key(key_id: int) -> bool:
    session = get_session()
    try:
        vk = session.get(VirtualKey, key_id)
        if not vk:
            return False
        vk.is_active = False
        session.add(vk)
        session.commit()
        return True
    finally:
        session.close()
