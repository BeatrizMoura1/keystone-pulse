from tests.conftest import (
    CITED_DOCUMENT_NAME,
    EMPLOYEE_PLATFORM,
    EMPLOYEE_SUPPORT,
    HR_USER,
    KNOWLEDGE_ADMIN,
    MANAGER_PLATFORM,
    ask,
    headers_for,
)


def unanswered(client) -> list[dict]:
    """Read the unanswered questions as the Knowledge admin.

    Parameters
    ----------
    client : TestClient
        The test client.

    Returns
    -------
    list of dict
        The unanswered questions, newest first.
    """
    return client.get("/api/v1/admin/unanswered", headers=headers_for(KNOWLEDGE_ADMIN)).json()


def test_admin_sees_unanswered_questions_newest_first(client, queued_llm):
    """The admin sees every "No answer found." question, newest first, with role not name; answered ones are not listed (S4)."""
    queued_llm.reply_with("No answer found.", [])
    queued_llm.reply_with("Open the activity and select Register.", [CITED_DOCUMENT_NAME])
    queued_llm.reply_with("No answer found.", [])
    ask(client, EMPLOYEE_PLATFORM, "Is there a yoga class at the office?")
    ask(client, EMPLOYEE_PLATFORM, "How do I register for an activity?")
    ask(client, EMPLOYEE_SUPPORT, "Can I bring my dog to the office?")

    unanswered_questions = unanswered(client)

    assert [(row["asker_role"], row["question"]) for row in unanswered_questions] == [
        ("employee", "Can I bring my dog to the office?"),
        ("employee", "Is there a yoga class at the office?"),
    ]
    assert all(row["created_at"] for row in unanswered_questions)
    assert all(set(row) == {"question", "asker_role", "created_at"} for row in unanswered_questions)


def test_manager_and_hr_questions_are_listed_without_text(client, queued_llm):
    """Unanswered Manager and HR questions are counted for the admin, but their text stays private."""
    queued_llm.reply_with("No answer found.", [])
    queued_llm.reply_with("No answer found.", [])
    ask(client, MANAGER_PLATFORM, "Why did Platform stress go up (MANAGER-QUESTION)?")
    ask(client, HR_USER, "Is Customer Experience struggling (HR-QUESTION)?")

    response = client.get("/api/v1/admin/unanswered", headers=headers_for(KNOWLEDGE_ADMIN))

    assert [(row["asker_role"], row["question"]) for row in response.json()] == [("hr", None), ("manager", None)]
    assert "MANAGER-QUESTION" not in response.text and "HR-QUESTION" not in response.text


def test_uncited_reply_is_listed_as_unanswered(client, queued_llm):
    """A reply that cites no permitted source is saved as "No answer found." and so is listed."""
    queued_llm.reply_with("Invented answer.", [])
    ask(client, EMPLOYEE_PLATFORM, "Is there a yoga class at the office?")

    assert [row["question"] for row in unanswered(client)] == ["Is there a yoga class at the office?"]


def test_follow_up_lists_its_own_question(client, queued_llm):
    """In a chat with several questions, the listed question is the one right before the "No answer found."."""
    queued_llm.reply_with("Open the activity and select Register.", [CITED_DOCUMENT_NAME])
    queued_llm.reply_with("No answer found.", [])
    first_answer = ask(client, EMPLOYEE_PLATFORM, "How do I register for an activity?").json()
    ask(client, EMPLOYEE_PLATFORM, "And a yoga class?", first_answer["conversation_id"])

    assert [row["question"] for row in unanswered(client)] == ["And a yoga class?"]


def test_deleted_chat_is_not_listed(client, queued_llm):
    """A question from a chat the user deleted is no longer listed."""
    queued_llm.reply_with("No answer found.", [])
    answer = ask(client, EMPLOYEE_PLATFORM, "Is there a yoga class at the office?").json()
    client.delete(f"/api/v1/conversations/{answer['conversation_id']}", headers=headers_for(EMPLOYEE_PLATFORM))

    assert unanswered(client) == []


def test_non_admins_cannot_read_unanswered_questions(client):
    """Employees, Managers and HR get 403 on the unanswered questions list."""
    for user_id in (EMPLOYEE_PLATFORM, MANAGER_PLATFORM, HR_USER):
        assert client.get("/api/v1/admin/unanswered", headers=headers_for(user_id)).status_code == 403
