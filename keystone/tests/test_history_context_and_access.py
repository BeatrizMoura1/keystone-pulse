import pytest

from app.config import NO_ANSWER_TEXT, settings
from app.conversations import HIDDEN_ANSWER_TEXT, is_answer_visible
from app.db import get_connection
from tests.conftest import EMPLOYEE_PLATFORM, FakeLLM, ask, headers_for

PLATFORM_DOCUMENT_NAME = "Platform Team Working Agreement"
SECRET_ANSWER_TEXT = "Quiet hours start at 19:00 (PLATFORM-ONLY-PHRASE)."
PLATFORM_TEAM_ID = 1
PRODUCT_TEAM_ID = 2


def move_platform_agreement_to_team(team_id: int) -> None:
    """Give the Platform working agreement to another team, revoking or restoring the Platform employee's access.

    Parameters
    ----------
    team_id : int
        The team that may see the document.
    """
    with get_connection() as connection:
        connection.execute(
            "UPDATE knowledge.documents SET team_id = %s WHERE name = %s", (team_id, PLATFORM_DOCUMENT_NAME)
        )


def conversation_of_employee(client, conversation_id: int):
    """Open one of the Platform employee's conversations.

    Parameters
    ----------
    client : TestClient
        The test client.
    conversation_id : int
        The conversation.

    Returns
    -------
    httpx.Response
        The API response.
    """
    return client.get(f"/api/v1/conversations/{conversation_id}", headers=headers_for(EMPLOYEE_PLATFORM))


def ask_platform_question(client, queued_llm: FakeLLM) -> dict:
    """Get a saved answer for the Platform employee that cites a Platform team document.

    Parameters
    ----------
    client : TestClient
        The test client.
    queued_llm : FakeLLM
        The fake LLM.

    Returns
    -------
    dict
        The /api/v1/ask response body.
    """
    queued_llm.reply_with(SECRET_ANSWER_TEXT, [PLATFORM_DOCUMENT_NAME])
    return ask(client, EMPLOYEE_PLATFORM, "When do quiet hours start?").json()


def test_follow_up_question_gets_the_earlier_messages(client, queued_llm):
    """A follow-up prompt includes the earlier question and answer; the first prompt has no history."""
    queued_llm.reply_with("Choose a session under Support.", ["Wellbeing Support Guide"])
    conversation_id = ask(client, EMPLOYEE_PLATFORM, "How do I book a psychologist session?").json()["conversation_id"]

    ask(client, EMPLOYEE_PLATFORM, "Is it private?", conversation_id)

    assert "CONVERSATION SO FAR" not in queued_llm.received_prompts[0]
    follow_up_prompt = queued_llm.received_prompts[1]
    assert "User: How do I book a psychologist session?" in follow_up_prompt
    assert "Assistant: Choose a session under Support." in follow_up_prompt
    assert follow_up_prompt.endswith("QUESTION: Is it private?")


def test_history_is_limited_to_the_configured_number_of_messages(client, queued_llm, monkeypatch):
    """Only the last CHAT_HISTORY_MESSAGES messages are sent with a follow-up."""
    monkeypatch.setattr(settings, "chat_history_messages", 2)
    for answer_number in (1, 2, 3):
        queued_llm.reply_with(f"Cited answer {answer_number}", ["Wellbeing Support Guide"])
    conversation_id = ask(client, EMPLOYEE_PLATFORM, "Question one").json()["conversation_id"]
    for question in ["Question two", "Question three"]:
        ask(client, EMPLOYEE_PLATFORM, question, conversation_id)

    last_prompt = queued_llm.received_prompts[-1]

    assert "Question one" not in last_prompt
    assert "User: Question two" in last_prompt
    assert "Assistant: Cited answer 2" in last_prompt


def test_history_can_be_switched_off(client, queued_llm, monkeypatch):
    """With CHAT_HISTORY_MESSAGES set to 0 no history is sent."""
    monkeypatch.setattr(settings, "chat_history_messages", 0)
    conversation_id = ask(client, EMPLOYEE_PLATFORM, "First").json()["conversation_id"]

    ask(client, EMPLOYEE_PLATFORM, "Second", conversation_id)

    assert "CONVERSATION SO FAR" not in queued_llm.received_prompts[1]


def test_answer_is_hidden_after_access_is_revoked_and_shown_again_when_restored(client, queued_llm):
    """A saved answer is hidden when the user loses access to its source and shown again when access returns (M3)."""
    answer = ask_platform_question(client, queued_llm)

    move_platform_agreement_to_team(PRODUCT_TEAM_ID)
    conversation_response = conversation_of_employee(client, answer["conversation_id"])

    assert "PLATFORM-ONLY-PHRASE" not in conversation_response.text
    assert PLATFORM_DOCUMENT_NAME not in conversation_response.text
    hidden_message = conversation_response.json()["messages"][1]
    assert hidden_message["is_hidden"] is True
    assert hidden_message["content"] == HIDDEN_ANSWER_TEXT
    assert hidden_message["sources"] == []

    move_platform_agreement_to_team(PLATFORM_TEAM_ID)
    restored_message = conversation_of_employee(client, answer["conversation_id"]).json()["messages"][1]
    assert restored_message["content"] == SECRET_ANSWER_TEXT


def test_hidden_answer_is_not_sent_to_the_model_in_a_follow_up(client, queued_llm):
    """A hidden answer is left out of the history sent with a follow-up (M3)."""
    answer = ask_platform_question(client, queued_llm)
    move_platform_agreement_to_team(PRODUCT_TEAM_ID)

    ask(client, EMPLOYEE_PLATFORM, "And when are the focus afternoons?", answer["conversation_id"])

    follow_up_prompt = queued_llm.received_prompts[-1]
    assert "PLATFORM-ONLY-PHRASE" not in follow_up_prompt
    assert HIDDEN_ANSWER_TEXT not in follow_up_prompt
    assert "User: When do quiet hours start?" in follow_up_prompt


def test_answer_is_hidden_after_its_source_document_is_deleted(client, queued_llm):
    """A saved answer is hidden once its source document is deleted (M5)."""
    answer = ask_platform_question(client, queued_llm)
    with get_connection() as connection:
        connection.execute(
            "UPDATE knowledge.documents SET deleted_at = now() WHERE name = %s", (PLATFORM_DOCUMENT_NAME,)
        )

    hidden_message = conversation_of_employee(client, answer["conversation_id"]).json()["messages"][1]

    assert hidden_message["is_hidden"] is True


def test_uncited_reply_is_saved_as_no_answer_and_never_shown(client, queued_llm):
    """Uncited replies are saved as "No answer found.", so their text never reaches the user (M1, M3)."""
    queued_llm.queued_replies.append("Raw text that is not JSON and cites nothing (PLATFORM-ONLY-PHRASE)")
    queued_llm.reply_with("Valid JSON that cites nothing (PLATFORM-ONLY-PHRASE)", [])
    first_answer = ask(client, EMPLOYEE_PLATFORM, "Uncited").json()
    second_answer = ask(client, EMPLOYEE_PLATFORM, "Uncited again", first_answer["conversation_id"]).json()

    move_platform_agreement_to_team(PRODUCT_TEAM_ID)
    conversation_response = conversation_of_employee(client, first_answer["conversation_id"])

    assert first_answer["answer"] == second_answer["answer"] == NO_ANSWER_TEXT
    assert "PLATFORM-ONLY-PHRASE" not in conversation_response.text
    assert [message["content"] for message in conversation_response.json()["messages"][1::2]] == [NO_ANSWER_TEXT] * 2


@pytest.mark.parametrize(
    ("answer", "cited_document_ids", "context_document_ids", "allowed_document_ids", "expected_visible"),
    [
        ("Cited answer", [1], [1, 2, 3], {1}, True),
        ("Cited answer", [1, 2], [1, 2], {1}, False),
        (NO_ANSWER_TEXT, [], [1, 2], set(), True),
        ("Uncited answer", [], [1, 2], {1, 2, 3}, True),
        ("Uncited answer", [], [1, 2], {1}, False),
    ],
)
def test_is_answer_visible(answer, cited_document_ids, context_document_ids, allowed_document_ids, expected_visible):
    """The visibility rule for saved answers, for cited, uncited and "No answer found" answers."""
    assert is_answer_visible(answer, cited_document_ids, context_document_ids, allowed_document_ids) is expected_visible
