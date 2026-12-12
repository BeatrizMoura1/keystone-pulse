import pytest
from pydantic import TypeAdapter

from app.context import AssistantContext
from app.routes.chat import AI_FAILED_MESSAGE, BUSY_MESSAGE
from tests.conftest import CONTRACT, EMPLOYEE_PLATFORM, HR_USER, KNOWLEDGE_ADMIN, MANAGER_PLATFORM, ask, headers_for

USER_BY_ROLE = {"employee": EMPLOYEE_PLATFORM, "manager": MANAGER_PLATFORM, "hr": HR_USER,
                "knowledge_admin": KNOWLEDGE_ADMIN}


@pytest.mark.parametrize("role", ["employee", "manager", "hr", "knowledge_admin"])
def test_contract_example_contexts_are_accepted(role):
    """Every example context in the shared contract validates against Keystone's models."""
    context = TypeAdapter(AssistantContext).validate_python(CONTRACT["ask_requests"][role]["context"])

    assert context.role == role


@pytest.mark.parametrize("role", ["employee", "manager", "hr", "knowledge_admin"])
def test_ask_response_has_the_contract_keys(client, numbered_llm, role):
    """The answer to each example request has exactly the keys of the contract's response."""
    example_request = CONTRACT["ask_requests"][role]

    response = client.post("/api/v1/ask", headers=headers_for(USER_BY_ROLE[role]), json=example_request)

    assert response.status_code == 200
    assert set(response.json()) == set(CONTRACT["ask_response"])


def test_contract_suggestion_kinds_match_the_validated_suggestions(client, queued_llm):
    """Each suggestion kind Keystone returns has exactly the keys the contract lists for it."""
    queued_llm.reply_with("a", ["Upcoming activities"], [{"kind": "activity", "activity_id": "1"},
                                                          {"kind": "support_sessions"}])
    queued_llm.reply_with("b", ["Team wellbeing: Platform"], [
        {"kind": "existing_action", "action_id": "1"},
        {"kind": "new_action", "team_id": "1", "area": "wellbeing", "title": "t", "description": "d"}])
    queued_llm.reply_with("c", ["Department wellbeing"], [
        {"kind": "existing_activity", "activity_id": "1"},
        {"kind": "new_activity", "department_id": None, "area": "stress", "type": "webinar", "format": "online",
         "duration_minutes": 30, "title": "t", "description": "d"}])

    returned_suggestions = {
        role: ask(client, USER_BY_ROLE[role], "Suggest").json()["suggestions"] for role in ("employee", "manager", "hr")
    }

    for role, suggestions in returned_suggestions.items():
        expected_kinds = CONTRACT["suggestion_kinds"][role]
        assert {suggestion["kind"] for suggestion in suggestions} == set(expected_kinds)
        for suggestion in suggestions:
            assert list(suggestion) == expected_kinds[suggestion["kind"]]


def test_contract_error_messages_match_the_service():
    """The 429 and 502 messages TeamPulse shows are the ones Keystone sends."""
    assert CONTRACT["errors"]["429"] == {"error": BUSY_MESSAGE}
    assert CONTRACT["errors"]["502"] == {"error": AI_FAILED_MESSAGE}


def test_contract_lists_every_route_of_the_service():
    """The contract's endpoint list is exactly the service's routes, so neither side has an undocumented endpoint."""
    from app.main import app

    service_routes = {
        (method, route.path) for route in app.routes if route.path.startswith("/api/v1")
        for method in route.methods - {"HEAD", "OPTIONS"}
    }
    contract_routes = {(endpoint["method"], endpoint["path"].replace("{id}", "{x}")) for endpoint in CONTRACT["endpoints"]}

    normalised_service_routes = {
        (method, path.replace("{conversation_id}", "{x}").replace("{document_id}", "{x}"))
        for method, path in service_routes
    }
    assert normalised_service_routes == contract_routes
