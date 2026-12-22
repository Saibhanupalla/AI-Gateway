import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel, Field
from sqlmodel import select

from config import settings
from database import Role, get_session
from database import User as DBUser

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = settings.access_token_expire_minutes

pwd_context = CryptContext(schemes=["sha256_crypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token", auto_error=False)


class User(BaseModel):
    id: Optional[int] = None
    username: str
    email: Optional[str] = None
    full_name: Optional[str] = None
    disabled: Optional[bool] = None
    role: str
    department: Optional[str] = None
    visitor_id: Optional[str] = Field(default=None, exclude=True)
    quota_id: Optional[str] = Field(default=None, exclude=True)


class UserInDB(User):
    hashed_password: str


def verify_password(plain_password, hashed_password):
    try:
        return pwd_context.verify(plain_password, hashed_password)
    except (ValueError, TypeError):
        return False


def _role_name(session, role_id: Optional[int]) -> str:
    if role_id is None:
        return "user"
    role = session.get(Role, role_id)
    return role.name if role else "user"


def get_user(username: str) -> Optional[UserInDB]:
    session = get_session()
    try:
        db_user = session.exec(select(DBUser).where(DBUser.username == username)).first()
        if not db_user:
            return None
        return UserInDB(
            id=db_user.id,
            username=db_user.username,
            full_name=db_user.full_name,
            email=db_user.email,
            disabled=db_user.disabled,
            role=_role_name(session, db_user.role_id),
            department=db_user.department,
            hashed_password=db_user.hashed_password,
        )
    finally:
        session.close()


def ensure_role(session, name: str) -> Role:
    role = session.exec(select(Role).where(Role.name == name)).first()
    if not role:
        role = Role(name=name)
        session.add(role)
        session.commit()
        session.refresh(role)
    return role


def create_user_in_db(username: str, password: str, full_name: Optional[str] = None,
                      email: Optional[str] = None, role: str = "user",
                      department: Optional[str] = None) -> UserInDB:
    session = get_session()
    try:
        if session.exec(select(DBUser).where(DBUser.username == username)).first():
            raise ValueError("User already exists")
        role_row = ensure_role(session, role)
        db_user = DBUser(
            username=username, full_name=full_name, email=email,
            hashed_password=pwd_context.hash(password), disabled=False,
            role_id=role_row.id, department=department,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        session.add(db_user)
        session.commit()
        session.refresh(db_user)
        return UserInDB(
            id=db_user.id, username=db_user.username, full_name=db_user.full_name,
            email=db_user.email, disabled=db_user.disabled, role=role_row.name,
            department=db_user.department, hashed_password=db_user.hashed_password,
        )
    finally:
        session.close()


def admin_exists() -> bool:
    session = get_session()
    try:
        role = session.exec(select(Role).where(Role.name == "admin")).first()
        if not role:
            return False
        # Disabled admins count too, so disabling every admin can't reopen unauthenticated /setup.
        return session.exec(select(DBUser).where(DBUser.role_id == role.id)).first() is not None
    finally:
        session.close()


# ─── Login throttling ────────────────────────────────────────────────────────

class LoginThrottle:
    """Rejects a username+IP pair after `max_failures` failed logins within `window_seconds`."""

    def __init__(self, max_failures: int = 5, window_seconds: int = 300):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._failures: dict[tuple[str, str], deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key, now):
        q = self._failures.get(key)
        if q is None:
            return deque()
        while q and now - q[0] > self.window_seconds:
            q.popleft()
        if not q:
            del self._failures[key]
        return q

    def retry_after(self, username: str, ip: str) -> int:
        """Seconds until another attempt is allowed (0 = allowed)."""
        key = (username.lower(), ip)
        now = time.time()
        with self._lock:
            q = self._prune(key, now)
            if len(q) >= self.max_failures:
                return max(1, int(self.window_seconds - (now - q[0])))
            return 0

    def record_failure(self, username: str, ip: str):
        with self._lock:
            self._failures[(username.lower(), ip)].append(time.time())

    def reset(self, username: Optional[str] = None, ip: Optional[str] = None):
        with self._lock:
            if username is None:
                self._failures.clear()
            else:
                self._failures.pop((username.lower(), ip or ""), None)


login_throttle = LoginThrottle()


def authenticate_user(username: str, password: str) -> Optional[UserInDB]:
    user = get_user(username)
    if not user or not verify_password(password, user.hashed_password):
        return None
    return user


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, settings.jwt_secret_key, algorithm=ALGORITHM)


def _credentials_exception(detail: str = "Could not validate credentials") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def user_from_jwt(token: str) -> User:
    try:
        payload = jwt.decode(token, settings.jwt_secret_key, algorithms=[ALGORITHM])
    except JWTError:
        raise _credentials_exception()
    username = payload.get("sub")
    if not isinstance(username, str):
        raise _credentials_exception()
    user = get_user(username)
    if user is None:
        raise _credentials_exception()
    if user.disabled:
        raise _credentials_exception("This account is disabled")
    visitor = payload.get("jti") if settings.demo_mode else None
    if settings.demo_mode and not visitor:
        raise _credentials_exception()
    return User(**user.model_dump(exclude={"hashed_password"}), visitor_id=visitor,
                quota_id=payload.get("quota_id") if visitor else None)


async def get_current_user(token: Optional[str] = Depends(oauth2_scheme)) -> User:
    if not token:
        raise _credentials_exception("Not authenticated")
    return user_from_jwt(token)


def check_admin_role(user: User = Depends(get_current_user)):
    if user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not enough permissions")
    return user
