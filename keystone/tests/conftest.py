import copy
import json
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from app import chat
from app.config import settings
from app.db import get_connection
from app.main import app
from db.reset import reset_knowledge

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
TEAMPULSE_SCHEMA_PATH = REPOSITORY_ROOT / "db" / "schema.sql"
TEAMPULSE_SEED_PATH = REPOSITORY_ROOT / "db" / "seed.sql"
CONTRACT_PATH = REPOSITORY_ROOT / "contracts" / "keystone-api-v1.json"
CONTRACT = json.loads(CONTRACT_PATH.read_text())

TEST_SERVICE_KEY = "test-service-key"
EMPLOYEE_PLATFORM = "00000000-0000-4000-8000-000000000005"
EMPLOYEE_PRODUCT = "00000000-0000-4000-8000-000000000009"
EMPLOYEE_SUPPORT = "00000000-0000-4000-8000-000000000015"
MANAGER_PLATFORM = "00000000-0000-4000-8000-000000000101"
HR_USER = "00000000-0000-4000-8000-000000000201"
KNOWLEDGE_ADMIN = "00000000-0000-4000-8000-000000000301"
ROLE_BY_USER = {
    EMPLOYEE_PLATFORM: "employee", EMPLOYEE_PRODUCT: "employee", EMPLOYEE_SUPPORT: "employee",
    MANAGER_PLATFORM: "manager", HR_USER: "hr", KNOWLEDGE_ADMIN: "knowledge_admin",
}
CITED_DOCUMENT_NAME = "Wellbeing Support Guide"


def create_test_database(database_url: str) -> None:
    """Recreate the test database with the TeamPulse schema and base demo seed.

    Parameters
    ----------
    database_url : str
        Connection string of the local test database; it is dropped and created again.
    """
    database_name = psycopg.conninfo.conninfo_to_dict(database_url)["dbname"]
    maintenance_url = psycopg.conninfo.make_conninfo(database_url, dbname="postgres")
    with psycopg.connect(maintenance_url, autocommit=True) as connection:
        connection.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(database_name)))
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name)))
    with psycopg.connect(database_url, autocommit=True) as connection:
        connection.execute(TEAMPULSE_SCHEMA_PATH.read_text())
        connection.execute(TEAMPULSE_SEED_PATH.read_text())


@pytest.fixture(scope="session")
def teampulse_database() -> str:
    """Build the TeamPulse part of the test database once per test session.

    Returns
    -------
    str
        TEST_DATABASE_URL.
    """
    create_test_database(settings.test_database_url)
    return settings.test_database_url


@pytest.fixture
def client(monkeypatch, teampulse_database) -> TestClient:
    """A test client backed by the test database, with the knowledge schema reset before each test.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Used to point the service at the test database and set the service key.
    teampulse_database : str
        The test database, with the TeamPulse schema and seed.

    Returns
    -------
    TestClient
        Client for the service; send `headers_for(user_id)` with each request.
    """
    monkeypatch.setattr(settings, "database_url", teampulse_database)
    monkeypatch.setattr(settings, "service_key", TEST_SERVICE_KEY)
    reset_knowledge(teampulse_database)
    with TestClient(app) as test_client:
        yield test_client


def headers_for(user_id: str) -> dict:
    """Headers TeamPulse sends for a user: the service key and the account id.

    Parameters
    ----------
    user_id : str
        The TeamPulse account's UUID.

    Returns
    -------
    dict
        Authorization and X-Keystone-User headers.
    """
    return {"Authorization": f"Bearer {TEST_SERVICE_KEY}", "X-Keystone-User": user_id}


def context_for(role: str) -> dict:
    """A copy of the contract's example context for a role.

    Parameters
    ----------
    role : str
        One of employee, manager, hr, knowledge_admin.

    Returns
    -------
    dict
        The context, safe to modify.
    """
    return copy.deepcopy(CONTRACT["ask_requests"][role]["context"])


def ask(client: TestClient, user_id: str, question: str, conversation_id: int | None = None,
        context: dict | None = None):
    """Ask a question as a user, with their role's example context unless one is given.

    Parameters
    ----------
    client : TestClient
        The test client.
    user_id : str
        The asking account.
    question : str
        The question.
    conversation_id : int, optional
        Conversation to continue.
    context : dict, optional
        Context to send instead of the contract example for the user's role.

    Returns
    -------
    httpx.Response
        The /api/v1/ask response.
    """
    return client.post(
        "/api/v1/ask",
        headers=headers_for(user_id),
        json={"question": question, "conversation_id": conversation_id,
              "context": context if context is not None else context_for(ROLE_BY_USER[user_id])},
    )


class FakeLLM:
    """Stand-in for the LLM: replies with queued raw strings and records every prompt it receives."""

    def __init__(self) -> None:
        """Start with no queued replies and no recorded prompts."""
        self.queued_replies: list[str] = []
        self.received_prompts: list[str] = []
        self.received_system_prompts: list[str] = []

    def reply_with(self, answer: str, sources: list[str], suggestions: list | None = None) -> None:
        """Queue a well-formed JSON reply.

        Parameters
        ----------
        answer : str
            Answer text.
        sources : list of str
            Cited document or data section names.
        suggestions : list, optional
            Suggestions as the model would write them.
        """
        self.queued_replies.append(json.dumps({"answer": answer, "sources": sources, "suggestions": suggestions or []}))

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        """Record the prompts and return the next queued reply (or a default one).

        Parameters
        ----------
        system_prompt : str
            The system prompt.
        user_prompt : str
            The prompt sent to the model.

        Returns
        -------
        str
            Raw reply text.
        """
        self.received_system_prompts.append(system_prompt)
        self.received_prompts.append(user_prompt)
        if self.queued_replies:
            return self.queued_replies.pop(0)
        return json.dumps({"answer": f"Default answer {len(self.received_prompts)}", "sources": []})


def names_of_documents_in_prompt(user_prompt: str) -> list[str]:
    """List the documents whose text was put in the prompt, as a model that cites everything would.

    Parameters
    ----------
    user_prompt : str
        The prompt sent to the model.

    Returns
    -------
    list of str
        Names of the documents in the prompt.
    """
    with get_connection() as connection:
        every_document_name = [row["name"] for row in connection.execute("SELECT name FROM knowledge.documents")]
    return [name for name in every_document_name if f'name="{name}"' in user_prompt]


@pytest.fixture
def numbered_llm(monkeypatch) -> list[str]:
    """Replace the LLM with a fake that numbers its answers and always cites CITED_DOCUMENT_NAME.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Used to replace `chat.generate`.

    Returns
    -------
    list of str
        Every prompt the fake LLM received.
    """
    received_prompts = []

    def fake_generate(system_prompt: str, user_prompt: str) -> str:
        received_prompts.append(user_prompt)
        return json.dumps({"answer": f"Answer number {len(received_prompts)}", "sources": [CITED_DOCUMENT_NAME]})

    monkeypatch.setattr(chat, "generate", fake_generate)
    return received_prompts


@pytest.fixture
def echo_llm(monkeypatch) -> list[str]:
    """Replace the LLM with a fake that echoes the full prompt and cites every document it was given.

    If any restricted text reached the prompt, it would therefore appear in the API response.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Used to replace `chat.generate`.

    Returns
    -------
    list of str
        Every prompt the fake LLM received.
    """
    received_prompts = []

    def fake_generate(system_prompt: str, user_prompt: str) -> str:
        received_prompts.append(user_prompt)
        return json.dumps({"answer": user_prompt, "sources": names_of_documents_in_prompt(user_prompt)})

    monkeypatch.setattr(chat, "generate", fake_generate)
    return received_prompts


@pytest.fixture
def citing_llm(monkeypatch) -> list[str]:
    """Replace the LLM with a fake that gives a fixed answer citing every document it was given.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Used to replace `chat.generate`.

    Returns
    -------
    list of str
        Every prompt the fake LLM received.
    """
    received_prompts = []

    def fake_generate(system_prompt: str, user_prompt: str) -> str:
        received_prompts.append(user_prompt)
        cited_names = names_of_documents_in_prompt(user_prompt)
        return json.dumps({"answer": "Answer from the documents.", "sources": cited_names})

    monkeypatch.setattr(chat, "generate", fake_generate)
    return received_prompts


@pytest.fixture
def queued_llm(monkeypatch) -> FakeLLM:
    """Replace the LLM with a FakeLLM whose replies each test queues.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Used to replace `chat.generate`.

    Returns
    -------
    FakeLLM
        The fake, to queue replies and inspect prompts.
    """
    llm_stand_in = FakeLLM()
    monkeypatch.setattr(chat, "generate", llm_stand_in.generate)
    return llm_stand_in
