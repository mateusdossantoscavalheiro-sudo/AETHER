"""Unit tests for AETHER hardened authentication, sessions, RBAC, and rate limiting."""

from pathlib import Path
import pytest

from dashboard import auth


@pytest.fixture()
def auth_db(tmp_path: Path) -> str:
    return str(tmp_path / "auth.db")


def test_initial_setup_is_atomic_and_single_use(auth_db: str):
    assert auth.needs_initial_setup(auth_db) is True
    assert auth.setup_initial_admin("admin", "Sup3rSecret!", "127.0.0.1", auth_db) is True
    assert auth.needs_initial_setup(auth_db) is False
    assert auth.setup_initial_admin("admin2", "Sup3rSecret!", "127.0.0.1", auth_db) is False


def test_auth_and_session_lifecycle(auth_db: str):
    auth.setup_initial_admin("admin", "Sup3rSecret!", "127.0.0.1", auth_db)
    user = auth.authenticate_user("admin", "Sup3rSecret!", auth_db)
    assert user is not None
    assert user["role"] == "admin"
    assert auth.authenticate_user("admin", "wrong", auth_db) is None

    token, _ = auth.create_session(user["username"], user["role"], db_path=auth_db)
    sess = auth.get_session(token, auth_db)
    assert sess is not None
    assert sess["username"] == "admin"

    assert auth.revoke_session(token, auth_db) is True
    assert auth.get_session(token, auth_db) is None


def test_roles_and_rbac_helpers(auth_db: str):
    auth.setup_initial_admin("admin", "Sup3rSecret!", "127.0.0.1", auth_db)
    auth.create_user("tech1", "TechPass1!", "technician", actor="admin", db_path=auth_db)
    auth.create_user("viewer1", "ViewPass1!", "viewer", actor="admin", db_path=auth_db)

    assert auth.has_role("technician", ("admin", "engineer", "technician")) is True
    assert auth.has_role("technician", ("admin", "engineer")) is False
    assert auth.has_role("viewer", ("admin", "engineer", "technician")) is False


def test_login_rate_limiter():
    limiter = auth.LoginRateLimiter(max_attempts=3, window_seconds=60)
    assert limiter.is_allowed("10.0.0.1", "admin") is True
    assert limiter.is_allowed("10.0.0.1", "admin") is True
    assert limiter.is_allowed("10.0.0.1", "admin") is True
    assert limiter.is_allowed("10.0.0.1", "admin") is False
    assert limiter.is_allowed("10.0.0.2", "admin") is True
    limiter.reset("10.0.0.1", "admin")
    assert limiter.is_allowed("10.0.0.1", "admin") is True
