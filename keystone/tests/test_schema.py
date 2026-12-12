import psycopg
import pytest

from tests.conftest import EMPLOYEE_PLATFORM, MANAGER_PLATFORM


@pytest.fixture
def connection(client, teampulse_database) -> psycopg.Connection:
    """An autocommit connection to the test database after the knowledge schema was reset.

    Parameters
    ----------
    client : TestClient
        Ensures the knowledge schema has just been reset.
    teampulse_database : str
        The test database URL.

    Returns
    -------
    psycopg.Connection
        The connection, closed after the test.
    """
    with psycopg.connect(teampulse_database, autocommit=True) as test_connection:
        yield test_connection


def test_a_document_cannot_be_for_a_department_and_a_team(connection):
    """A document has one audience: everyone, one department or one team."""
    with pytest.raises(psycopg.errors.CheckViolation):
        connection.execute(
            "INSERT INTO knowledge.documents (name, content, department_id, team_id) VALUES ('X', 'x', 1, 1)"
        )


def test_two_active_documents_cannot_share_a_name(connection):
    """Active document names are unique; a deleted one frees its name."""
    connection.execute("INSERT INTO knowledge.documents (name, content) VALUES ('Same', 'a')")
    with pytest.raises(psycopg.errors.UniqueViolation):
        connection.execute("INSERT INTO knowledge.documents (name, content) VALUES ('Same', 'b')")
    connection.execute("UPDATE knowledge.documents SET deleted_at = now() WHERE name = 'Same'")
    connection.execute("INSERT INTO knowledge.documents (name, content) VALUES ('Same', 'c')")


def test_a_document_audience_must_exist(connection):
    """A document cannot point to a team that does not exist."""
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        connection.execute("INSERT INTO knowledge.documents (name, content, team_id) VALUES ('X', 'x', 999)")


def test_manager_ratings_cannot_store_text(connection):
    """The database refuses a Manager rating with question or answer text."""
    conversation_id = connection.execute(
        "INSERT INTO knowledge.conversations (user_id, title) VALUES (%s, 't') RETURNING id", (MANAGER_PLATFORM,)
    ).fetchone()[0]
    message_id = connection.execute(
        "INSERT INTO knowledge.messages (conversation_id, role, content) VALUES (%s, 'assistant', 'a') RETURNING id",
        (conversation_id,),
    ).fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation):
        connection.execute(
            "INSERT INTO knowledge.ratings (message_id, user_id, asker_role, is_positive, question, answer) "
            "VALUES (%s, %s, 'manager', true, 'q', 'a')",
            (message_id, MANAGER_PLATFORM),
        )


def test_conversations_need_an_existing_account(connection):
    """A conversation belongs to a TeamPulse account."""
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        connection.execute(
            "INSERT INTO knowledge.conversations (user_id, title) VALUES ('00000000-0000-4000-8000-999999999999', 't')"
        )


def test_suggestions_must_be_a_json_array(connection):
    """Stored suggestions are always a JSON array."""
    conversation_id = connection.execute(
        "INSERT INTO knowledge.conversations (user_id, title) VALUES (%s, 't') RETURNING id", (EMPLOYEE_PLATFORM,)
    ).fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation):
        connection.execute(
            "INSERT INTO knowledge.messages (conversation_id, role, content, suggestions) "
            "VALUES (%s, 'assistant', 'a', '{}')",
            (conversation_id,),
        )
