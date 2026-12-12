from app.config import ROLES_WITHOUT_RATING_TEXT
from app.db import get_connection


def rate_message(user: dict, message_id: int, is_positive: bool) -> bool:
    """Store (or change) the user's thumbs up / down for one of their assistant answers.

    For Employees and Knowledge admins the question and answer are copied, so the rating stays readable after the
    chat is deleted. Manager and HR answers contain team or department wellbeing results, which the Knowledge
    admin may not see: for those only the thumbs, the role and the cited document names are kept.

    Parameters
    ----------
    user : dict
        The account.
    message_id : int
        The assistant message being rated.
    is_positive : bool
        True for thumbs up.

    Returns
    -------
    bool
        False if the message does not exist, is not an answer, or belongs to another user's conversation.
    """
    with get_connection() as connection:
        answer_row = connection.execute(
            "SELECT m.content AS answer, "
            "(SELECT q.content FROM knowledge.messages q WHERE q.conversation_id = m.conversation_id AND q.id < m.id "
            " AND q.role = 'user' ORDER BY q.id DESC LIMIT 1) AS question, "
            "ARRAY(SELECT d.name FROM knowledge.message_sources ms JOIN knowledge.documents d ON d.id = ms.document_id "
            " WHERE ms.message_id = m.id ORDER BY d.name) AS cited_documents "
            "FROM knowledge.messages m JOIN knowledge.conversations c ON c.id = m.conversation_id "
            "WHERE m.id = %s AND m.role = 'assistant' AND c.user_id = %s",
            (message_id, user["id"]),
        ).fetchone()
        if answer_row is None:
            return False
        keeps_text = user["role"] not in ROLES_WITHOUT_RATING_TEXT
        connection.execute(
            "INSERT INTO knowledge.ratings "
            "(user_id, asker_role, question, answer, cited_documents, is_positive, message_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (message_id) DO UPDATE SET is_positive = excluded.is_positive, created_at = now()",
            (
                user["id"], user["role"],
                (answer_row["question"] or "") if keeps_text else None,
                answer_row["answer"] if keeps_text else None,
                answer_row["cited_documents"], is_positive, message_id,
            ),
        )
    return True


def list_ratings() -> list[dict]:
    """List every rating for the Knowledge admin, newest first, including ratings whose chat was deleted.

    Following TeamPulse's privacy rules the asker's name is never listed; "question" and "answer" are None for
    Manager and HR ratings.

    Returns
    -------
    list of dict
        [{"id", "is_positive", "question", "answer", "asker_role", "cited_documents", "created_at",
        "is_chat_deleted"}].
    """
    with get_connection() as connection:
        return connection.execute(
            "SELECT id, is_positive, question, answer, asker_role, cited_documents, created_at, "
            "message_id IS NULL AS is_chat_deleted "
            "FROM knowledge.ratings ORDER BY created_at DESC, id DESC"
        ).fetchall()
