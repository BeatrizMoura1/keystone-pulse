import json
import logging
import re

from app.config import NO_ANSWER_TEXT
from app.context import build_data_blocks
from app.documents import get_allowed_documents
from app.llm import generate
from app.suggestions import validate_suggestions

logger = logging.getLogger("knowledge_finder")

BASE_RULES = f"""You are Keystone, the assistant inside TeamPulse, a privacy-first employee wellbeing platform of an
engineering consultancy.
Rules:
1. Answer ONLY using the DOCUMENTS and DATA sections provided below. Do not use outside knowledge.
2. Cite every document and data section you used, e.g. "(Source: <name>)".
3. If they do not contain the answer, reply exactly "{NO_ANSWER_TEXT}" with empty "sources" and "suggestions".
4. Return ONLY a JSON object of the form {{"answer": "...", "sources": ["<name>", ...], "suggestions": [...]}}.
   "sources" must list the exact names of the documents and data sections you used.
5. The CONVERSATION SO FAR section (if present) is only there to understand follow-up questions. It is NOT a
   source: every fact in your answer must come from the documents or data and be cited.
6. Never diagnose or name a health condition, never guess about an individual person, and never estimate a
   value marked "unavailable". Data sections contain team-level aggregates only."""

ROLE_GUIDANCE = {
    "employee": """You are talking to an Employee.
- When the question is about support, activities, stress, workload or anything an activity could help with,
  describe the matching activities from the "Upcoming activities" data in plain language (what it is, when,
  how long, online or in person) and add {"kind": "activity", "activity_id": "<id>"} for each one you
  recommend (at most 3). Recommend only listed activities.
- If the person describes distress or asks for personal support, mention the confidential psychologist sessions
  (cite the document that describes them) and add {"kind": "support_sessions"}.
- Otherwise "suggestions" is an empty list.""",
    "manager": """You are talking to a Manager about the teams they manage.
- Suggest team-level actions based on the team data and the documents. Never suggest actions about individuals.
- If one of the "Team action plans" already addresses the issue, add {"kind": "existing_action",
  "action_id": "<id>"}.
- For a new action add {"kind": "new_action", "team_id": "<id>", "area": "wellbeing" | "workloadBalance" |
  "teamIntegration" | "psychologicalSafety", "title": "<short title>", "description": "<what the team will do>"}.
- At most 3 suggestions. Use an empty list if the question does not call for actions.""",
    "hr": """You are talking to HR (People & Culture) about departments and the whole organization.
- Suggest wellbeing activities based on the organization and department data, the areas needing attention and
  the documents. Prefer an activity from the "Activity catalogue" that is still upcoming or draft when it fits:
  add {"kind": "existing_activity", "activity_id": "<id>"}.
- For a new activity add {"kind": "new_activity", "department_id": "<id>" or null for all employees,
  "area": "wellbeing" | "workloadBalance" | "stress" | "teamIntegration" | "psychologicalSafety",
  "type": "workshop" | "group_activity" | "webinar" | "other", "format": "online" | "in_person",
  "duration_minutes": <minutes>, "title": "<short title>", "description": "<what happens, no personal data>"}.
- At most 3 suggestions. Use an empty list if the question does not call for activities.""",
    "knowledge_admin": """You are talking to the Knowledge admin. "suggestions" is always an empty list.""",
}

MAX_HISTORY_MESSAGE_CHARS = 1500


def build_system_prompt(role: str) -> str:
    """Combine the shared answering rules with the guidance for the user's role.

    Parameters
    ----------
    role : str
        One of ROLES.

    Returns
    -------
    str
        The system prompt.
    """
    return f"{BASE_RULES}\n\n{ROLE_GUIDANCE[role]}"


def build_user_prompt(
    documents: list[dict], data_blocks: dict[str, str], question: str, conversation_history: list[dict]
) -> str:
    """Put the allowed documents, the role's data, the recent conversation and the question into one prompt.

    Parameters
    ----------
    documents : list of dict
        Documents the user is allowed to see.
    data_blocks : dict of str to str
        Data source name -> text, from the user's own TeamPulse context.
    question : str
        The user's question.
    conversation_history : list of dict
        Earlier messages of this chat as [{"role", "content"}], oldest first (may be empty).

    Returns
    -------
    str
        The user-turn prompt.
    """
    document_blocks = [
        f'<document name="{document["name"]}">\n{document["content"]}\n</document>' for document in documents
    ]
    prompt_text = "DOCUMENTS:\n\n" + ("\n\n".join(document_blocks) or "(none)")
    if data_blocks:
        prompt_text += "\n\nDATA:\n\n" + "\n\n".join(
            f'<data name="{data_name}">\n{data_text}\n</data>' for data_name, data_text in data_blocks.items()
        )
    if conversation_history:
        history_lines = [
            f'{"User" if message["role"] == "user" else "Assistant"}: {message["content"][:MAX_HISTORY_MESSAGE_CHARS]}'
            for message in conversation_history
        ]
        prompt_text += "\n\nCONVERSATION SO FAR (context only, not a source):\n" + "\n".join(history_lines)
    return prompt_text + f"\n\nQUESTION: {question}"


def parse_llm_reply(
    raw_reply: str, allowed_document_names: set[str], allowed_data_source_names: set[str] | None = None
) -> dict:
    """Parse the model's JSON reply safely; any reply without a permitted source becomes "No answer found.".

    Sources are kept only if they name a document or data section that was in the prompt. A malformed reply, or
    an answer that cites none of them, cannot be traced to a source, so it is replaced by NO_ANSWER_TEXT and its
    suggestions are dropped.

    Parameters
    ----------
    raw_reply : str
        Raw model output.
    allowed_document_names : set of str
        Names of the documents that were in the prompt.
    allowed_data_source_names : set of str, optional
        Names of the data sections that were in the prompt.

    Returns
    -------
    dict
        {"answer": str, "sources": list of str, "data_sources": list of str, "suggestions": object}.
        "suggestions" is the model's raw value; it still has to be validated against the context.
    """
    allowed_data_source_names = allowed_data_source_names or set()
    no_answer = {"answer": NO_ANSWER_TEXT, "sources": [], "data_sources": [], "suggestions": []}
    parsed_reply = None
    for candidate_text in (raw_reply, *re.findall(r"\{.*\}", raw_reply, re.DOTALL)):
        try:
            parsed_reply = json.loads(candidate_text)
            break
        except json.JSONDecodeError:
            continue
    if not isinstance(parsed_reply, dict) or "answer" not in parsed_reply:
        logger.warning("LLM reply was not valid JSON, answering '%s' instead.", NO_ANSWER_TEXT)
        return no_answer

    answer_text = str(parsed_reply.get("answer", "")).strip() or NO_ANSWER_TEXT
    raw_sources = parsed_reply.get("sources") or []
    if not isinstance(raw_sources, list):
        raw_sources = [raw_sources]
    cited_names = [str(source) for source in raw_sources]
    cited_documents = [name for name in cited_names if name in allowed_document_names]
    cited_data_sources = [name for name in cited_names if name in allowed_data_source_names]
    if answer_text.rstrip(".").lower() == NO_ANSWER_TEXT.rstrip(".").lower():
        return no_answer
    if not cited_documents and not cited_data_sources:
        logger.warning("LLM answer cited no permitted source, answering '%s' instead.", NO_ANSWER_TEXT)
        return no_answer
    return {
        "answer": answer_text,
        "sources": list(dict.fromkeys(cited_documents)),
        "data_sources": list(dict.fromkeys(cited_data_sources)),
        "suggestions": parsed_reply.get("suggestions", []),
    }


def answer_question(user: dict, question: str, context: object, conversation_history: list[dict] | None = None) -> dict:
    """Answer a question from the documents this user may access and the TeamPulse data for their role.

    Parameters
    ----------
    user : dict
        The account, with its role read from the database.
    question : str
        The user's question.
    context : AssistantContext
        TeamPulse data for this user's role, already validated; it must match the user's role.
    conversation_history : list of dict, optional
        Earlier messages of this chat as [{"role", "content"}], already filtered to what the user may see.

    Returns
    -------
    dict
        {"answer", "sources": list of {"id", "name"}, "data_sources": list of str, "suggestions": list of dict,
        "context_document_ids": list of int}. "context_document_ids" lists every document that was in the prompt.

    Raises
    ------
    RateLimitError, LLMError
        Propagated from the LLM call.
    """
    allowed_documents = get_allowed_documents(user)
    data_blocks = build_data_blocks(context)
    if not allowed_documents and not data_blocks:
        return {"answer": NO_ANSWER_TEXT, "sources": [], "data_sources": [], "suggestions": [],
                "context_document_ids": []}
    conversation_history = conversation_history or []
    logger.info(
        "User %s (%s) asked a question over %d documents and %d data sections with %d history messages.",
        user["id"], user["role"], len(allowed_documents), len(data_blocks), len(conversation_history),
    )
    raw_reply = generate(
        build_system_prompt(user["role"]),
        build_user_prompt(allowed_documents, data_blocks, question, conversation_history),
    )
    document_ids_by_name = {document["name"]: document["id"] for document in allowed_documents}
    parsed_reply = parse_llm_reply(raw_reply, set(document_ids_by_name), set(data_blocks))
    parsed_reply["sources"] = [
        {"id": document_ids_by_name[source_name], "name": source_name} for source_name in parsed_reply["sources"]
    ]
    parsed_reply["suggestions"] = (
        validate_suggestions(context, parsed_reply["suggestions"]) if parsed_reply["answer"] != NO_ANSWER_TEXT else []
    )
    parsed_reply["context_document_ids"] = list(document_ids_by_name.values())
    return parsed_reply
