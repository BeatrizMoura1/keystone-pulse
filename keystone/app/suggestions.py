import logging

from app.context import EmployeeContext, HrContext, ManagerContext

logger = logging.getLogger("knowledge_finder")

MAX_SUGGESTIONS = 3
MAX_TITLE_LENGTH = 180
MAX_DESCRIPTION_LENGTH = 2000
ACTION_AREAS = ("wellbeing", "workloadBalance", "teamIntegration", "psychologicalSafety")
ACTIVITY_AREAS = ("wellbeing", "workloadBalance", "stress", "teamIntegration", "psychologicalSafety")
ACTIVITY_TYPES = ("workshop", "group_activity", "webinar", "other")
ACTIVITY_FORMATS = ("online", "in_person")
MAX_ACTIVITY_MINUTES = 1440


def _text(value: object, max_length: int) -> str | None:
    """Clean a free-text field proposed by the model.

    Parameters
    ----------
    value : object
        The raw value.
    max_length : int
        Longest accepted length after trimming.

    Returns
    -------
    str or None
        The trimmed text, or None if it is not a non-empty string within the limit.
    """
    if not isinstance(value, str):
        return None
    cleaned_text = " ".join(value.split())
    return cleaned_text if 0 < len(cleaned_text) <= max_length else None


def _identifier(value: object) -> str:
    """Read an id the model may have written as a number or a string.

    Parameters
    ----------
    value : object
        The raw value.

    Returns
    -------
    str
        The id as a string ("" if missing).
    """
    return str(value).strip() if isinstance(value, (str, int)) and not isinstance(value, bool) else ""


def _employee_suggestion(raw_suggestion: dict, context: EmployeeContext) -> dict | None:
    """Validate one Employee suggestion: an upcoming activity from the context, or the psychologist sessions.

    Parameters
    ----------
    raw_suggestion : dict
        The model's suggestion.
    context : EmployeeContext
        The Employee's upcoming activities.

    Returns
    -------
    dict or None
        The normalised suggestion, or None if it is not allowed.
    """
    if raw_suggestion.get("kind") == "support_sessions":
        return {"kind": "support_sessions"}
    if raw_suggestion.get("kind") != "activity":
        return None
    activity_id = _identifier(raw_suggestion.get("activity_id"))
    activity = next((item for item in context.activities if item.id == activity_id), None)
    return None if activity is None else {"kind": "activity", "activity_id": activity.id, "title": activity.title}


def _manager_suggestion(raw_suggestion: dict, context: ManagerContext) -> dict | None:
    """Validate one Manager suggestion: one of their own action plans, or a new action for one of their teams.

    A new action is linked to the team's latest released week only when that area's monthly change is adverse,
    the same rule TeamPulse applies when the action is saved.

    Parameters
    ----------
    raw_suggestion : dict
        The model's suggestion.
    context : ManagerContext
        The Manager's teams and action plans.

    Returns
    -------
    dict or None
        The normalised suggestion, or None if it is not allowed.
    """
    if raw_suggestion.get("kind") == "existing_action":
        action_id = _identifier(raw_suggestion.get("action_id"))
        action = next((item for item in context.actions if item.id == action_id), None)
        return None if action is None else {"kind": "existing_action", "action_id": action.id, "title": action.title}
    if raw_suggestion.get("kind") != "new_action":
        return None
    team_id = _identifier(raw_suggestion.get("team_id"))
    team = next((item for item in context.teams if item.team_id == team_id), None)
    if team is None and len(context.teams) == 1 and not team_id:
        team = context.teams[0]
    area = raw_suggestion.get("area")
    title = _text(raw_suggestion.get("title"), MAX_TITLE_LENGTH)
    description = _text(raw_suggestion.get("description"), MAX_DESCRIPTION_LENGTH)
    if team is None or area not in ACTION_AREAS or title is None or description is None:
        return None
    score, change = team.scores.get(area), team.monthly_change.get(area)
    is_released_decline = team.available and team.week_start and score is not None and change is not None and change < 0
    return {
        "kind": "new_action", "team_id": team.team_id, "team_name": team.name, "area": area,
        "title": title, "description": description,
        "source_week": team.week_start if is_released_decline else None,
    }


def _hr_suggestion(raw_suggestion: dict, context: HrContext) -> dict | None:
    """Validate one HR suggestion: an activity from the catalogue, or a new activity for a department or everyone.

    A new department activity is linked to a released insight only when one exists for that department and
    area, the same rule TeamPulse applies when the activity is saved.

    Parameters
    ----------
    raw_suggestion : dict
        The model's suggestion.
    context : HrContext
        HR's releases, insights and activity catalogue.

    Returns
    -------
    dict or None
        The normalised suggestion, or None if it is not allowed.
    """
    if raw_suggestion.get("kind") == "existing_activity":
        activity_id = _identifier(raw_suggestion.get("activity_id"))
        activity = next((item for item in context.activities if item.id == activity_id), None)
        if activity is None:
            return None
        return {"kind": "existing_activity", "activity_id": activity.id, "title": activity.title}
    if raw_suggestion.get("kind") != "new_activity":
        return None
    raw_department_id = raw_suggestion.get("department_id")
    department_id = None if raw_department_id in (None, "", "null") else _identifier(raw_department_id)
    department = next((item for item in context.departments if item.department_id == department_id), None)
    if department_id is not None and department is None:
        return None
    area, activity_type, activity_format = (
        raw_suggestion.get("area"), raw_suggestion.get("type"), raw_suggestion.get("format")
    )
    duration_minutes = raw_suggestion.get("duration_minutes")
    title = _text(raw_suggestion.get("title"), MAX_TITLE_LENGTH)
    description = _text(raw_suggestion.get("description"), MAX_DESCRIPTION_LENGTH)
    if (
        area not in ACTIVITY_AREAS or activity_type not in ACTIVITY_TYPES or activity_format not in ACTIVITY_FORMATS
        or not isinstance(duration_minutes, int) or isinstance(duration_minutes, bool)
        or not 1 <= duration_minutes <= MAX_ACTIVITY_MINUTES or title is None or description is None
    ):
        return None
    insight = next(
        (item for item in context.insights if item.department_id == department_id and item.area == area), None
    )
    return {
        "kind": "new_activity", "department_id": department_id,
        "department_name": department.name if department else None, "area": area, "type": activity_type,
        "format": activity_format, "duration_minutes": duration_minutes, "title": title, "description": description,
        "source_week": insight.source_week if insight else None,
    }


def validate_suggestions(context: object, raw_suggestions: object) -> list[dict]:
    """Keep only the suggestions the user's role allows and the context supports, at most MAX_SUGGESTIONS.

    Like a source the user may not see, a suggestion naming an activity or action that is not in the user's own
    context is dropped, so the model can never point to another team's plan or an invented activity.

    Parameters
    ----------
    context : AssistantContext
        The validated context for the user's role.
    raw_suggestions : object
        The "suggestions" value from the model's reply.

    Returns
    -------
    list of dict
        Normalised suggestions, without duplicates.
    """
    if not isinstance(raw_suggestions, list):
        return []
    validators = {EmployeeContext: _employee_suggestion, ManagerContext: _manager_suggestion, HrContext: _hr_suggestion}
    validator = validators.get(type(context))
    if validator is None:
        return []
    valid_suggestions = []
    for raw_suggestion in raw_suggestions:
        suggestion = validator(raw_suggestion, context) if isinstance(raw_suggestion, dict) else None
        if suggestion is None:
            logger.warning("Dropped a suggestion the user's context does not support.")
            continue
        if suggestion not in valid_suggestions:
            valid_suggestions.append(suggestion)
        if len(valid_suggestions) == MAX_SUGGESTIONS:
            break
    return valid_suggestions
