from psycopg.types.json import Jsonb

from app.config import NO_ANSWER_TEXT, ROLES_WITHOUT_RATING_TEXT
from app.db import get_connection
from app.documents import get_allowed_document_ids

MAX_TITLE_LENGTH = 60
HIDDEN_ANSWER_TEXT = (
    "This answer is no longer available because it was based on a document that has been removed "
    "or that you no longer have access to."
)


def make_title(question: str) -> str:
    """Build a conversation title from its first question.

    Parameters
    ----------
    question : str
        The first question asked in the conversation.

    Returns
    -------
    str
        The question on one line, cut to MAX_TITLE_LENGTH characters.
    """
    single_line_question = " ".join(question.split())
    if len(single_line_question) <= MAX_TITLE_LENGTH:
        return single_line_question
    return single_line_question[: MAX_TITLE_LENGTH - 1].rstrip() + "…"


def is_answer_visible(
    answer: str, cited_document_ids: list[int], context_document_ids: list[int], allowed_document_ids: set[int]
) -> bool:
    """Decide if a saved answer may still be shown to (and reused for) the user, given their current access.

    An answer that cites documents is visible only while the user can still see every cited document.
    An answer without citations (other than "No answer found.") could contain text from any document that
    was in its prompt, so it is visible only while the user can still see all of those documents.

    Parameters
    ----------
    answer : str
        The saved answer text.
    cited_document_ids : list of int
        Ids of the documents the answer cited.
    context_document_ids : list of int
        Ids of every document that was in the prompt when the answer was generated.
    allowed_document_ids : set of int
        Ids of the documents the user may see now.

    Returns
    -------
    bool
        True if the answer can be shown.
    """
    if cited_document_ids:
        return set(cited_document_ids) <= allowed_document_ids
    if answer == NO_ANSWER_TEXT:
        return True
    return set(context_document_ids) <= allowed_document_ids


def list_conversations(user: dict) -> list[dict]:
    """List the user's conversations, most recently active first.

    Parameters
    ----------
    user : dict
        The logged-in user.

    Returns
    -------
    list of dict
        [{"id", "title", "updated_at"}].
    """
    with get_connection() as connection:
        conversation_rows = connection.execute(
            "SELECT id, title, updated_at FROM knowledge.conversations WHERE user_id = %s "
            "ORDER BY updated_at DESC, id DESC",
            (user["id"],),
        ).fetchall()
    return [dict(conversation_row) for conversation_row in conversation_rows]


def user_owns_conversation(user: dict, conversation_id: int) -> bool:
    """Check that a conversation exists and belongs to the user.

    Parameters
    ----------
    user : dict
        The logged-in user.
    conversation_id : int
        Conversation to check.

    Returns
    -------
    bool
        True if the user owns the conversation.
    """
    with get_connection() as connection:
        return connection.execute(
            "SELECT 1 FROM knowledge.conversations WHERE id = %s AND user_id = %s", (conversation_id, user["id"])
        ).fetchone() is not None


def get_conversation(user: dict, conversation_id: int) -> dict | None:
    """Fetch one of the user's conversations with its messages, hiding answers the user may no longer see.

    Hidden answers are replaced on the server, so their text never reaches the browser.

    Parameters
    ----------
    user : dict
        The logged-in user.
    conversation_id : int
        Conversation to fetch.

    Returns
    -------
    dict or None
        {"id", "title", "messages": [{"id", "role", "content", "sources", "data_sources", "suggestions", "rating",
        "is_hidden"}]}, or None if the conversation does not exist or belongs to someone else.
        "rating" is True (thumbs up), False (thumbs down) or None (not rated).
    """
    with get_connection() as connection:
        conversation_row = connection.execute(
            "SELECT id, title FROM knowledge.conversations WHERE id = %s AND user_id = %s",
            (conversation_id, user["id"]),
        ).fetchone()
        if conversation_row is None:
            return None
        message_rows = connection.execute(
            "SELECT m.id, m.role, m.content, m.data_sources, m.suggestions, r.is_positive "
            "FROM knowledge.messages m LEFT JOIN knowledge.ratings r ON r.message_id = m.id "
            "WHERE m.conversation_id = %s ORDER BY m.id",
            (conversation_id,),
        ).fetchall()
        message_ids = [message_row["id"] for message_row in message_rows]
        source_rows = connection.execute(
            "SELECT ms.message_id, d.id, d.name FROM knowledge.message_sources ms "
            "JOIN knowledge.documents d ON d.id = ms.document_id "
            "WHERE ms.message_id = ANY(%s) ORDER BY d.name",
            (message_ids,),
        ).fetchall()
        context_rows = connection.execute(
            "SELECT message_id, document_id FROM knowledge.message_context_documents WHERE message_id = ANY(%s)",
            (message_ids,),
        ).fetchall()
    sources_by_message_id = {}
    for source_row in source_rows:
        sources_by_message_id.setdefault(source_row["message_id"], []).append(
            {"id": source_row["id"], "name": source_row["name"]}
        )
    context_document_ids_by_message_id = {}
    for context_row in context_rows:
        context_document_ids_by_message_id.setdefault(context_row["message_id"], []).append(context_row["document_id"])
    allowed_document_ids = get_allowed_document_ids(user)
    conversation_messages = []
    for message_row in message_rows:
        message_sources = sources_by_message_id.get(message_row["id"], [])
        is_hidden = message_row["role"] == "assistant" and not is_answer_visible(
            message_row["content"],
            [source["id"] for source in message_sources],
            context_document_ids_by_message_id.get(message_row["id"], []),
            allowed_document_ids,
        )
        conversation_messages.append(
            {
                "id": message_row["id"],
                "role": message_row["role"],
                "content": HIDDEN_ANSWER_TEXT if is_hidden else message_row["content"],
                "sources": [] if is_hidden else message_sources,
                "data_sources": [] if is_hidden else list(message_row["data_sources"]),
                "suggestions": [] if is_hidden else message_row["suggestions"],
                "rating": None if message_row["is_positive"] is None else bool(message_row["is_positive"]),
                "is_hidden": is_hidden,
            }
        )
    return {"id": conversation_row["id"], "title": conversation_row["title"], "messages": conversation_messages}


def get_recent_history(user: dict, conversation_id: int, max_messages: int) -> list[dict]:
    """Return the last messages of a conversation to give the model context for a follow-up question.

    Answers the user may no longer see are left out, so revoked or deleted documents never reach the prompt
    through the chat history.

    Parameters
    ----------
    user : dict
        The logged-in user.
    conversation_id : int
        Conversation the new question belongs to.
    max_messages : int
        Maximum number of messages to return (0 returns none).

    Returns
    -------
    list of dict
        [{"role": "user" | "assistant", "content": str}], oldest first.
    """
    conversation = get_conversation(user, conversation_id)
    if conversation is None or max_messages <= 0:
        return []
    usable_messages = [
        {"role": message["role"], "content": message["content"]}
        for message in conversation["messages"]
        if not message["is_hidden"]
    ]
    return usable_messages[-max_messages:]


def save_exchange(
    user: dict,
    conversation_id: int | None,
    question: str,
    answer: str,
    sources: list[dict],
    context_document_ids: list[int],
    data_sources: list[str] | None = None,
    suggestions: list[dict] | None = None,
) -> dict:
    """Store a question and its answer, creating the conversation first if needed.

    Parameters
    ----------
    user : dict
        The logged-in user.
    conversation_id : int or None
        Existing conversation (must belong to the user), or None to start a new one titled after the question.
    question : str
        The user's question.
    answer : str
        The assistant's answer.
    sources : list of dict
        Cited documents as [{"id", "name"}].
    context_document_ids : list of int
        Ids of every document that was in the prompt, used later to decide if the answer may still be shown.
    data_sources : list of str, optional
        Names of the TeamPulse data sections the answer cites.
    suggestions : list of dict, optional
        Validated suggestions offered with the answer.

    Returns
    -------
    dict
        {"conversation_id", "title", "message_id"} where message_id is the stored answer's id.

    Raises
    ------
    ValueError
        If conversation_id is given but does not belong to the user.
    """
    data_sources = data_sources or []
    suggestions = suggestions or []
    with get_connection() as connection:
        if conversation_id is None:
            conversation_title = make_title(question)
            conversation_id = connection.execute(
                "INSERT INTO knowledge.conversations (user_id, title) VALUES (%s, %s) RETURNING id",
                (user["id"], conversation_title),
            ).fetchone()["id"]
        else:
            conversation_row = connection.execute(
                "SELECT title FROM knowledge.conversations WHERE id = %s AND user_id = %s",
                (conversation_id, user["id"]),
            ).fetchone()
            if conversation_row is None:
                raise ValueError(f"Conversation {conversation_id} not found for user {user['id']}")
            conversation_title = conversation_row["title"]
            connection.execute(
                "UPDATE knowledge.conversations SET updated_at = now() WHERE id = %s", (conversation_id,)
            )
        connection.execute(
            "INSERT INTO knowledge.messages (conversation_id, role, content) VALUES (%s, 'user', %s)",
            (conversation_id, question),
        )
        answer_message_id = connection.execute(
            "INSERT INTO knowledge.messages (conversation_id, role, content, data_sources, suggestions) "
            "VALUES (%s, 'assistant', %s, %s, %s) RETURNING id",
            (conversation_id, answer, data_sources, Jsonb(suggestions)),
        ).fetchone()["id"]
        with connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO knowledge.message_sources (message_id, document_id) VALUES (%s, %s)",
                [(answer_message_id, source["id"]) for source in sources],
            )
            cursor.executemany(
                "INSERT INTO knowledge.message_context_documents (message_id, document_id) VALUES (%s, %s)",
                [(answer_message_id, document_id) for document_id in context_document_ids],
            )
    return {"conversation_id": conversation_id, "title": conversation_title, "message_id": answer_message_id}


def delete_conversation(user: dict, conversation_id: int) -> bool:
    """Delete one of the user's conversations and its messages (ratings are kept, unlinked).

    Parameters
    ----------
    user : dict
        The logged-in user.
    conversation_id : int
        Conversation to delete.

    Returns
    -------
    bool
        True if a conversation was deleted.
    """
    with get_connection() as connection:
        return connection.execute(
            "DELETE FROM knowledge.conversations WHERE id = %s AND user_id = %s", (conversation_id, user["id"])
        ).rowcount > 0


def list_unanswered_questions() -> list[dict]:
    """List every question answered with NO_ANSWER_TEXT, newest first, for the Knowledge admin (S4).

    Each row is the question that came right before a "No answer found." reply, with the asker's role and the
    date. The list points the Knowledge admin to documents that are missing. Following TeamPulse's privacy rules,
    the asker's name is never listed, and questions from Managers and HR are listed without their text, because
    they are about team or department wellbeing results. Questions from deleted chats are not listed, because
    deleting a chat deletes its messages.

    Returns
    -------
    list of dict
        [{"question", "asker_role", "created_at"}]; "question" is None for Managers and HR.
    """
    with get_connection() as connection:
        return connection.execute(
            "SELECT CASE WHEN u.role = ANY(%s) THEN NULL ELSE question_message.content END AS question, "
            "u.role AS asker_role, answer_message.created_at "
            "FROM knowledge.messages answer_message "
            "JOIN knowledge.conversations c ON c.id = answer_message.conversation_id "
            "JOIN identity.users u ON u.user_id = c.user_id "
            "JOIN LATERAL (SELECT q.content FROM knowledge.messages q "
            "  WHERE q.conversation_id = answer_message.conversation_id "
            "  AND q.role = 'user' AND q.id < answer_message.id ORDER BY q.id DESC LIMIT 1) question_message ON true "
            "WHERE answer_message.role = 'assistant' AND answer_message.content = %s "
            "ORDER BY answer_message.created_at DESC, answer_message.id DESC",
            (list(ROLES_WITHOUT_RATING_TEXT), NO_ANSWER_TEXT),
        ).fetchall()
