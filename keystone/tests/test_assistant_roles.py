from app.config import NO_ANSWER_TEXT
from tests.conftest import (
    EMPLOYEE_PLATFORM,
    HR_USER,
    KNOWLEDGE_ADMIN,
    MANAGER_PLATFORM,
    ask,
    context_for,
    headers_for,
)

SUPPORT_GUIDE = "Wellbeing Support Guide"
PLAYBOOK = "Manager Team Wellbeing Playbook"
PROGRAMME_GUIDE = "HR Wellbeing Programme Guide"


def test_employee_prompt_has_activities_but_never_wellbeing_results(client, queued_llm):
    """An Employee's prompt describes their upcoming activities and contains no team or organization data."""
    ask(client, EMPLOYEE_PLATFORM, "Is there anything for a stressful week?")

    prompt = queued_llm.received_prompts[0]
    assert '<data name="Upcoming activities">' in prompt
    assert "activity_id 1: Managing pressure and recovery" in prompt
    assert "Team wellbeing" not in prompt and "Organization wellbeing" not in prompt
    assert "Employee" in queued_llm.received_system_prompts[0]


def test_employee_gets_validated_activity_suggestions(client, queued_llm):
    """Listed activities and the psychologist sessions are kept; an invented activity is dropped."""
    queued_llm.reply_with(
        "The webinar Managing pressure and recovery on 17 December could help (Source: Upcoming activities).",
        ["Upcoming activities", SUPPORT_GUIDE],
        [{"kind": "activity", "activity_id": "1"}, {"kind": "activity", "activity_id": "999"},
         {"kind": "support_sessions"}, {"kind": "new_action", "title": "x"}],
    )

    answer = ask(client, EMPLOYEE_PLATFORM, "Is there anything for a stressful week?").json()

    assert answer["suggestions"] == [
        {"kind": "activity", "activity_id": "1", "title": "Managing pressure and recovery"},
        {"kind": "support_sessions"},
    ]
    assert answer["data_sources"] == ["Upcoming activities"]
    assert [source["name"] for source in answer["sources"]] == [SUPPORT_GUIDE]


def test_suggestions_are_saved_and_shown_when_the_chat_is_reopened(client, queued_llm):
    """Validated suggestions and data sources are stored with the answer."""
    queued_llm.reply_with("Try the webinar.", ["Upcoming activities"], [{"kind": "activity", "activity_id": 1}])
    answer = ask(client, EMPLOYEE_PLATFORM, "Any webinar?").json()

    conversation = client.get(
        f"/api/v1/conversations/{answer['conversation_id']}", headers=headers_for(EMPLOYEE_PLATFORM)
    ).json()

    assert conversation["messages"][1]["suggestions"] == [
        {"kind": "activity", "activity_id": "1", "title": "Managing pressure and recovery"}
    ]
    assert conversation["messages"][1]["data_sources"] == ["Upcoming activities"]


def test_no_answer_drops_suggestions(client, queued_llm):
    """A "No answer found." reply never carries suggestions."""
    queued_llm.reply_with(NO_ANSWER_TEXT, [], [{"kind": "support_sessions"}])

    answer = ask(client, EMPLOYEE_PLATFORM, "What is the meaning of life?").json()

    assert answer["answer"] == NO_ANSWER_TEXT
    assert answer["suggestions"] == []


def test_manager_prompt_has_only_released_team_results(client, queued_llm):
    """A Manager's prompt has their team's released results, with unavailable values marked, and their plans."""
    ask(client, MANAGER_PLATFORM, "What should my team do about workload?")

    prompt = queued_llm.received_prompts[0]
    assert '<data name="Team wellbeing: Platform">' in prompt
    assert "Workload Balance 4.1 (change vs last month -1.2)" in prompt
    assert "Psychological safety 7.4 (change vs last month unavailable)" in prompt
    assert "Workload 57%" in prompt
    assert "action_id 1 (team_id 1): Agree next-cycle Platform capacity" in prompt
    assert "never estimate" in prompt


def test_manager_without_released_results_gets_no_numbers(client, queued_llm):
    """When the team's latest week was not released, no score reaches the prompt."""
    context = context_for("manager")
    context["teams"][0].update(available=False, week_start=None, response_count=None, scores={}, monthly_change={},
                               themes=[])

    ask(client, MANAGER_PLATFORM, "How is my team?", context=context)

    prompt = queued_llm.received_prompts[0]
    assert "No released results for the latest completed week" in prompt
    assert "4.1" not in prompt and "responses." not in prompt


def test_manager_gets_own_actions_and_new_actions_only(client, queued_llm):
    """Existing actions must be the Manager's own; new actions must be for their team and a supported area."""
    queued_llm.reply_with(
        "Run a priority reset (Source: Manager Team Wellbeing Playbook).",
        ["Team wellbeing: Platform", PLAYBOOK, "Team wellbeing: Product"],
        [
            {"kind": "existing_action", "action_id": "1"},
            {"kind": "existing_action", "action_id": "42"},
            {"kind": "new_action", "team_id": "1", "area": "workloadBalance", "title": "Priority reset",
             "description": "List commitments and agree what to stop."},
            {"kind": "new_action", "team_id": "2", "area": "workloadBalance", "title": "Product reset",
             "description": "Another team's action."},
            {"kind": "new_action", "team_id": "1", "area": "stress", "title": "Stress", "description": "Not an action area."},
        ],
    )

    answer = ask(client, MANAGER_PLATFORM, "What should my team do about workload?").json()

    assert answer["suggestions"] == [
        {"kind": "existing_action", "action_id": "1", "title": "Agree next-cycle Platform capacity"},
        {"kind": "new_action", "team_id": "1", "team_name": "Platform", "area": "workloadBalance",
         "title": "Priority reset", "description": "List commitments and agree what to stop.",
         "source_week": "2026-11-30"},
    ]
    assert answer["data_sources"] == ["Team wellbeing: Platform"]


def test_new_action_is_linked_to_a_week_only_for_a_released_decline(client, queued_llm):
    """A new action is linked to the released week only when that area fell, as TeamPulse requires on save."""
    queued_llm.reply_with(
        "Keep the team ritual.", ["Team wellbeing: Platform"],
        [{"kind": "new_action", "team_id": "1", "area": "teamIntegration", "title": "Team ritual",
          "description": "A weekly 30-minute team call."}],
    )

    answer = ask(client, MANAGER_PLATFORM, "How do we keep connection high?").json()

    assert answer["suggestions"][0]["source_week"] is None


def test_hr_prompt_has_organization_departments_insights_and_catalogue(client, queued_llm):
    """HR's prompt has the released organization and department results, insights and the activity catalogue."""
    ask(client, HR_USER, "Which activities should we run next month?")

    prompt = queued_llm.received_prompts[0]
    assert "41 responses, participation 78%" in prompt
    assert "department_id 1 Engineering: Wellbeing 6.2" in prompt
    assert "department_id 3 People and Operations: no released results" in prompt
    assert "Workload Balance 4.4 (-0.9 vs last month)" in prompt
    assert "activity_id 1: Engineering shared priorities workshop" in prompt
    assert "Team wellbeing" not in prompt


def test_hr_gets_catalogue_and_valid_new_activities_only(client, queued_llm):
    """Existing activities must be in the catalogue; new ones need a known department, area, type and format."""
    new_activity = {"kind": "new_activity", "department_id": "1", "area": "workloadBalance", "type": "workshop",
                    "format": "online", "duration_minutes": 60, "title": "Shared priorities workshop",
                    "description": "Teams map commitments and agree what to stop."}
    queued_llm.reply_with(
        "Reuse the workshop and add a stress webinar (Source: HR Wellbeing Programme Guide).",
        ["Department wellbeing", PROGRAMME_GUIDE],
        [
            {"kind": "existing_activity", "activity_id": "1"},
            {"kind": "existing_activity", "activity_id": "77"},
            new_activity,
            {**new_activity, "department_id": "99"},
            {**new_activity, "format": "hybrid"},
            {"kind": "new_activity", "department_id": None, "area": "stress", "type": "webinar", "format": "online",
             "duration_minutes": 45, "title": "Managing pressure", "description": "Techniques for busy periods."},
        ],
    )

    answer = ask(client, HR_USER, "Which activities should we run next month?").json()

    assert answer["suggestions"] == [
        {"kind": "existing_activity", "activity_id": "1", "title": "Engineering shared priorities workshop"},
        {**new_activity, "department_name": "Engineering", "source_week": "2026-11-30"},
        {"kind": "new_activity", "department_id": None, "department_name": None, "area": "stress", "type": "webinar",
         "format": "online", "duration_minutes": 45, "title": "Managing pressure",
         "description": "Techniques for busy periods.", "source_week": None},
    ]


def test_at_most_three_suggestions_are_kept(client, queued_llm):
    """The model cannot flood the answer with suggestions."""
    queued_llm.reply_with(
        "Several options.", ["Upcoming activities"],
        [{"kind": "activity", "activity_id": "1"}, {"kind": "activity", "activity_id": "2"},
         {"kind": "support_sessions"}, {"kind": "activity", "activity_id": "1"}, {"kind": "support_sessions"}],
    )

    answer = ask(client, EMPLOYEE_PLATFORM, "Options?").json()

    assert len(answer["suggestions"]) == 3


def test_knowledge_admin_gets_documents_and_no_suggestions(client, queued_llm):
    """The Knowledge admin's prompt has no data sections, and suggestions are always dropped."""
    queued_llm.reply_with("Up to six sessions a year.", ["Wellbeing Support Guide"], [{"kind": "support_sessions"}])

    answer = ask(client, KNOWLEDGE_ADMIN, "How many psychologist sessions can I book?").json()

    assert "DATA:" not in queued_llm.received_prompts[0]
    assert answer["suggestions"] == []


def test_every_role_has_the_no_diagnosis_rule(client, queued_llm):
    """The system prompt of every role forbids diagnosis and estimating unavailable values."""
    for user_id in (EMPLOYEE_PLATFORM, MANAGER_PLATFORM, HR_USER, KNOWLEDGE_ADMIN):
        ask(client, user_id, "Hello")

    for system_prompt in queued_llm.received_system_prompts:
        assert "Never diagnose" in system_prompt
        assert 'never estimate a\n   value marked "unavailable"' in system_prompt
