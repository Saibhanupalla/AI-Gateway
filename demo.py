"""Demo mode (DEMO_MODE=true): seeded accounts and data for the public live demo."""
import secrets

from auth import create_user_in_db, get_user

DEMO_USERS = {
    "admin": {"username": "demo-admin", "full_name": "Ada Admin", "department": "platform"},
    "user": {"username": "demo-user", "full_name": "Uma User", "department": "support"},
}


def seed_demo():
    """Create the demo accounts. Their passwords are random: visitors sign in with one click."""
    for role, info in DEMO_USERS.items():
        if get_user(info["username"]) is None:
            create_user_in_db(info["username"], secrets.token_urlsafe(24), info["full_name"],
                              None, role, info["department"])
