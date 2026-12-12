from app import chat, llm
from app.chat import parse_llm_reply
from app.config import NO_ANSWER_TEXT
from app.documents import document_name_from_filename
from tests.conftest import EMPLOYEE_PLATFORM, ask

ALLOWED_NAMES = {"Wellbeing Support Guide"}
NO_ANSWER = {"answer": NO_ANSWER_TEXT, "sources": [], "data_sources": [], "suggestions": []}


def test_parse_valid_json():
    """A valid JSON reply gives its answer and its permitted sources."""
    raw_reply = '{"answer": "Up to six sessions per year.", "sources": ["Wellbeing Support Guide"]}'

    assert parse_llm_reply(raw_reply, ALLOWED_NAMES) == {
        "answer": "Up to six sessions per year.", "sources": ["Wellbeing Support Guide"], "data_sources": [],
        "suggestions": [],
    }


def test_parse_json_wrapped_in_markdown_fence():
    """A JSON reply wrapped in a Markdown code fence is still parsed."""
    raw_reply = '```json\n{"answer": "In TeamPulse Support.", "sources": ["Wellbeing Support Guide"]}\n```'

    assert parse_llm_reply(raw_reply, ALLOWED_NAMES)["answer"] == "In TeamPulse Support."


def test_parse_malformed_json_becomes_no_answer():
    """A reply that is not valid JSON becomes "No answer found." (M2)."""
    assert parse_llm_reply("The answer is 25 days {broken", ALLOWED_NAMES) == NO_ANSWER


def test_parse_answer_without_permitted_source_becomes_no_answer():
    """An answer that cites only sources the user cannot see becomes "No answer found." (M1)."""
    raw_reply = '{"answer": "Up to six sessions.", "sources": ["Product Team Launch Recovery Plan CONFIDENTIAL"]}'

    assert parse_llm_reply(raw_reply, ALLOWED_NAMES) == NO_ANSWER


def test_parse_answer_with_empty_sources_becomes_no_answer():
    """An answer that cites nothing becomes "No answer found.", and its suggestions are dropped (M1)."""
    raw_reply = '{"answer": "Up to six sessions.", "sources": [], "suggestions": [{"kind": "support_sessions"}]}'

    assert parse_llm_reply(raw_reply, ALLOWED_NAMES) == NO_ANSWER


def test_parse_drops_sources_the_user_cannot_see():
    """Cited names that are not among the user's documents or data sections are dropped (M3)."""
    raw_reply = '{"answer": "x", "sources": ["Wellbeing Support Guide", "03_Secret", "Team wellbeing: Product"]}'

    parsed_reply = parse_llm_reply(raw_reply, ALLOWED_NAMES, {"Team wellbeing: Platform"})

    assert parsed_reply["sources"] == ["Wellbeing Support Guide"]
    assert parsed_reply["data_sources"] == []


def test_parse_answer_citing_only_a_data_section_is_kept():
    """An answer grounded in the user's own TeamPulse data counts as cited."""
    raw_reply = '{"answer": "Workload Balance fell 1.2 points.", "sources": ["Team wellbeing: Platform"]}'

    parsed_reply = parse_llm_reply(raw_reply, ALLOWED_NAMES, {"Team wellbeing: Platform"})

    assert parsed_reply["answer"] == "Workload Balance fell 1.2 points."
    assert parsed_reply["data_sources"] == ["Team wellbeing: Platform"]


def test_parse_no_answer_clears_sources():
    """A "No answer found" reply never carries sources or suggestions (M2)."""
    raw_reply = '{"answer": "No answer found", "sources": ["Wellbeing Support Guide"]}'

    assert parse_llm_reply(raw_reply, ALLOWED_NAMES) == NO_ANSWER


def test_rate_limit_retries_then_returns_429(client, monkeypatch):
    """Gemini rate limits are retried, then the caller gets 429 and the busy message."""
    call_counter = {"num_calls": 0}

    def always_rate_limited(system_prompt: str, user_prompt: str) -> str:
        call_counter["num_calls"] += 1
        raise llm.RateLimitError("429")

    monkeypatch.setattr(llm, "_call_gemini", always_rate_limited)
    monkeypatch.setattr(llm.settings, "llm_retry_wait_seconds", 0)
    monkeypatch.setattr(chat, "generate", llm.generate)

    response = ask(client, EMPLOYEE_PLATFORM, "anything")

    assert response.status_code == 429
    assert response.json() == {"error": "Keystone is busy, please try again in a minute."}
    assert call_counter["num_calls"] == llm.settings.llm_max_retries + 1


def test_document_name_from_filename():
    """File names become document names with spaces instead of underscores."""
    assert document_name_from_filename("Platform_Team_Working_Agreement.md") == (
        "Platform Team Working Agreement"
    )
