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

def ask_and_rate(client, user_id: str, question: str, is_positive: bool) -> dict:
    """Ask a question as a user and rate its answer.

    Parameters
    ----------
    client : TestClient
        The test client.
    user_id : str
        The asking account.
    question : str
        Question to ask.
    is_positive : bool
        True for thumbs up.

    Returns
    -------
    dict
        The /api/v1/ask response.
    """
    answer = ask(client, user_id, question).json()
    client.post(
        "/api/v1/ratings", headers=headers_for(user_id),
        json={"message_id": answer["message_id"], "is_positive": is_positive},
    )
    return answer


def admin_ratings(client) -> list[dict]:
    """Read the ratings list as the Knowledge admin.

    Parameters
    ----------
    client : TestClient
        The test client.

    Returns
    -------
    list of dict
        The ratings, newest first.
    """
    return client.get("/api/v1/admin/ratings", headers=headers_for(KNOWLEDGE_ADMIN)).json()


def test_admin_sees_employee_ratings_newest_first_without_names(client, numbered_llm):
    """The admin sees every Employee rating, newest first, with question and answer but never a name (S1)."""
    ask_and_rate(client, EMPLOYEE_PLATFORM, "How do I register for an activity?", True)
    ask_and_rate(client, EMPLOYEE_SUPPORT, "Remote work abroad?", False)

    ratings = admin_ratings(client)

    rating_rows = [
        (rating["asker_role"], rating["question"], rating["answer"], rating["is_positive"]) for rating in ratings
    ]
    assert rating_rows == [
        ("employee", "Remote work abroad?", "Answer number 2", False),
        ("employee", "How do I register for an activity?", "Answer number 1", True),
    ]
    assert all(rating["created_at"] and rating["is_chat_deleted"] is False for rating in ratings)
    assert all(rating["cited_documents"] == [CITED_DOCUMENT_NAME] for rating in ratings)
    assert "username" not in ratings[0] and "user_id" not in ratings[0]


def test_manager_and_hr_ratings_keep_no_text(client, queued_llm):
    """Manager and HR answers contain wellbeing results, so their ratings keep only thumbs, role and documents."""
    queued_llm.reply_with("Platform Workload Balance is 4.1 (PLATFORM-RESULT).", ["Team wellbeing: Platform"])
    queued_llm.reply_with("Engineering workload fell 0.9 points (ENGINEERING-RESULT).", ["Department wellbeing"])
    ask_and_rate(client, MANAGER_PLATFORM, "How is my team?", True)
    ask_and_rate(client, HR_USER, "How is Engineering?", False)

    response = client.get("/api/v1/admin/ratings", headers=headers_for(KNOWLEDGE_ADMIN))

    assert [(rating["asker_role"], rating["question"], rating["answer"]) for rating in response.json()] == [
        ("hr", None, None), ("manager", None, None),
    ]
    assert "PLATFORM-RESULT" not in response.text and "ENGINEERING-RESULT" not in response.text
    assert "How is my team?" not in response.text


def test_changed_rating_shows_its_latest_value_once(client, numbered_llm):
    """Changing a rating updates it in place instead of adding a second one."""
    answer = ask_and_rate(client, EMPLOYEE_PLATFORM, "How do I register for an activity?", True)
    client.post(
        "/api/v1/ratings", headers=headers_for(EMPLOYEE_PLATFORM),
        json={"message_id": answer["message_id"], "is_positive": False},
    )

    ratings = admin_ratings(client)

    assert len(ratings) == 1
    assert ratings[0]["is_positive"] is False


def test_rating_stays_visible_after_its_chat_is_deleted(client, numbered_llm):
    """A rating stays listed, marked as from a deleted chat, after the user deletes the chat."""
    answer = ask_and_rate(client, EMPLOYEE_PLATFORM, "How do I register for an activity?", False)
    client.delete(f"/api/v1/conversations/{answer['conversation_id']}", headers=headers_for(EMPLOYEE_PLATFORM))

    ratings = admin_ratings(client)

    assert [(rating["question"], rating["is_chat_deleted"]) for rating in ratings] == [("How do I register for an activity?", True)]


def test_no_ratings_gives_an_empty_list(client):
    """With no ratings the admin list is empty."""
    assert admin_ratings(client) == []


def test_non_admins_cannot_read_ratings(client, numbered_llm):
    """Employees, Managers and HR get 403 on the admin ratings list."""
    ask_and_rate(client, EMPLOYEE_PLATFORM, "How do I register for an activity?", True)

    for user_id in (EMPLOYEE_PLATFORM, MANAGER_PLATFORM, HR_USER):
        assert client.get("/api/v1/admin/ratings", headers=headers_for(user_id)).status_code == 403
