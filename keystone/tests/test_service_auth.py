import pytest

from app.config import settings
from app.db import get_connection
from tests.conftest import EMPLOYEE_PLATFORM, HR_USER, TEST_SERVICE_KEY, ask, context_for, headers_for

PROTECTED_REQUESTS = [
    ("GET", "/api/v1/conversations"),
    ("GET", "/api/v1/documents/1"),
    ("GET", "/api/v1/admin/documents"),
    ("GET", "/api/v1/admin/ratings"),
    ("GET", "/api/v1/admin/unanswered"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED_REQUESTS)
@pytest.mark.parametrize(
    "authorization", [None, "Bearer wrong-key", f"Basic {TEST_SERVICE_KEY}", TEST_SERVICE_KEY, "Bearer "]
)
def test_missing_or_wrong_service_key_is_rejected(client, method, path, authorization):
    """Every endpoint except health refuses a call without the exact service key as a Bearer token."""
    headers = {"X-Keystone-User": EMPLOYEE_PLATFORM}
    if authorization is not None:
        headers["Authorization"] = authorization

    response = client.request(method, path, headers=headers)

    assert response.status_code == 401
    assert response.json() == {"detail": "Service authentication failed"}


def test_unconfigured_service_key_refuses_every_call(client, monkeypatch):
    """With KEYSTONE_SERVICE_KEY empty, even an empty Bearer token is refused."""
    monkeypatch.setattr(settings, "service_key", "")

    response = client.get("/api/v1/conversations", headers={"Authorization": "Bearer ", "X-Keystone-User": HR_USER})

    assert response.status_code == 401


@pytest.mark.parametrize("user_header", ["", "not-a-uuid", "00000000-0000-4000-8000-999999999999"])
def test_unknown_user_is_rejected(client, user_header):
    """A valid key with a missing, malformed or unknown account gets 401."""
    response = client.get(
        "/api/v1/conversations", headers={"Authorization": f"Bearer {TEST_SERVICE_KEY}", "X-Keystone-User": user_header}
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Unknown user"}


def test_inactive_user_is_rejected(client):
    """An account that TeamPulse deactivated can no longer use Keystone."""
    with get_connection() as connection:
        connection.execute("UPDATE identity.users SET is_active = false WHERE user_id = %s", (EMPLOYEE_PLATFORM,))
    try:
        response = client.get("/api/v1/conversations", headers=headers_for(EMPLOYEE_PLATFORM))
    finally:
        with get_connection() as connection:
            connection.execute("UPDATE identity.users SET is_active = true WHERE user_id = %s", (EMPLOYEE_PLATFORM,))

    assert response.status_code == 401


def test_context_for_another_role_is_rejected(client, echo_llm):
    """An Employee account sent with Manager context is refused, and nothing reaches the model."""
    response = ask(client, EMPLOYEE_PLATFORM, "How is my team?", context=context_for("manager"))

    assert response.status_code == 403
    assert echo_llm == []


def test_health_needs_no_key(client):
    """The health endpoint answers without a key and reveals only the version."""
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "v1"}
