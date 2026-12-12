from app import chat
from app.conversations import make_title
from app.db import get_connection
from app.llm import LLMError
from tests.conftest import (
    CITED_DOCUMENT_NAME,
    EMPLOYEE_PLATFORM,
    EMPLOYEE_SUPPORT,
    KNOWLEDGE_ADMIN,
    ask,
    headers_for,
)


def test_first_question_creates_a_titled_conversation(client, numbered_llm):
    """The first question creates a chat titled after it (S2)."""
    response = ask(client, EMPLOYEE_PLATFORM, "How do I book a psychologist session?")

    assert response.status_code == 200
    assert response.json()["title"] == "How do I book a psychologist session?"
    conversation_list = client.get("/api/v1/conversations", headers=headers_for(EMPLOYEE_PLATFORM)).json()
    assert [conversation["id"] for conversation in conversation_list] == [response.json()["conversation_id"]]


def test_follow_up_question_is_added_to_the_same_conversation(client, numbered_llm):
    """A follow-up is saved in the same chat, with its sources."""
    conversation_id = ask(client, EMPLOYEE_PLATFORM, "First?").json()["conversation_id"]

    ask(client, EMPLOYEE_PLATFORM, "Second?", conversation_id)

    conversation = client.get(
        f"/api/v1/conversations/{conversation_id}", headers=headers_for(EMPLOYEE_PLATFORM)
    ).json()
    assert [(message["role"], message["content"]) for message in conversation["messages"]] == [
        ("user", "First?"), ("assistant", "Answer number 1"), ("user", "Second?"), ("assistant", "Answer number 2"),
    ]
    assert conversation["messages"][1]["sources"][0]["name"] == CITED_DOCUMENT_NAME
    assert len(client.get("/api/v1/conversations", headers=headers_for(EMPLOYEE_PLATFORM)).json()) == 1


def test_users_cannot_see_or_change_each_others_conversations(client, numbered_llm):
    """A user cannot open, add to, rate or delete another user's chat."""
    admin_answer = ask(client, KNOWLEDGE_ADMIN, "Admin secret question").json()
    employee_headers = headers_for(EMPLOYEE_SUPPORT)

    assert client.get("/api/v1/conversations", headers=employee_headers).json() == []
    assert client.get(
        f"/api/v1/conversations/{admin_answer['conversation_id']}", headers=employee_headers
    ).status_code == 404
    assert client.delete(
        f"/api/v1/conversations/{admin_answer['conversation_id']}", headers=employee_headers
    ).status_code == 404
    rating_response = client.post(
        "/api/v1/ratings", headers=employee_headers, json={"message_id": admin_answer["message_id"], "is_positive": True}
    )
    assert rating_response.status_code == 404
    assert ask(client, EMPLOYEE_SUPPORT, "Add to admin chat", admin_answer["conversation_id"]).status_code == 404
    assert len(numbered_llm) == 1


def test_delete_conversation_removes_its_messages(client, numbered_llm):
    """Deleting a chat removes it and its messages (S2)."""
    conversation_id = ask(client, EMPLOYEE_PLATFORM, "Delete me").json()["conversation_id"]

    response = client.delete(f"/api/v1/conversations/{conversation_id}", headers=headers_for(EMPLOYEE_PLATFORM))

    assert response.status_code == 200
    assert client.get("/api/v1/conversations", headers=headers_for(EMPLOYEE_PLATFORM)).json() == []
    with get_connection() as connection:
        assert connection.execute("SELECT count(*) FROM knowledge.messages").fetchone()["count"] == 0


def test_rating_is_stored_and_shown_in_history(client, numbered_llm):
    """A rating is saved, can be changed, and shows when the chat is reopened (S1)."""
    answer = ask(client, EMPLOYEE_PLATFORM, "Rate this").json()

    for is_positive in (True, False):
        client.post(
            "/api/v1/ratings", headers=headers_for(EMPLOYEE_PLATFORM),
            json={"message_id": answer["message_id"], "is_positive": is_positive},
        )

    with get_connection() as connection:
        stored_ratings = connection.execute("SELECT question, answer, is_positive FROM knowledge.ratings").fetchall()
    assert [tuple(rating.values()) for rating in stored_ratings] == [("Rate this", "Answer number 1", False)]
    conversation = client.get(
        f"/api/v1/conversations/{answer['conversation_id']}", headers=headers_for(EMPLOYEE_PLATFORM)
    ).json()
    assert conversation["messages"][1]["rating"] is False


def test_failed_llm_call_saves_nothing(client, monkeypatch):
    """When the LLM fails nothing is saved and the caller gets 502."""
    def broken_generate(system_prompt: str, user_prompt: str) -> str:
        raise LLMError("service down")

    monkeypatch.setattr(chat, "generate", broken_generate)

    assert ask(client, EMPLOYEE_PLATFORM, "Will fail").status_code == 502
    assert client.get("/api/v1/conversations", headers=headers_for(EMPLOYEE_PLATFORM)).json() == []


def test_make_title_shortens_long_questions():
    """Chat titles are kept to one line and shortened with an ellipsis."""
    long_question = "What   is the\nprocedure " + "for checking calculations " * 5

    conversation_title = make_title(long_question)

    assert len(conversation_title) == 60
    assert conversation_title.startswith("What is the procedure for")
    assert conversation_title.endswith("…")
