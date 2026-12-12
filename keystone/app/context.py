from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

MEASURE_LABELS = {
    "wellbeing": "Wellbeing",
    "workloadBalance": "Workload Balance",
    "stress": "Stress",
    "teamIntegration": "Team connection",
    "psychologicalSafety": "Psychological safety",
}
MAX_ITEMS = 200
MAX_TEXT_LENGTH = 2000
UPCOMING_ACTIVITIES_SOURCE = "Upcoming activities"
TEAM_ACTION_PLANS_SOURCE = "Team action plans"
ORGANIZATION_SOURCE = "Organization wellbeing"
DEPARTMENTS_SOURCE = "Department wellbeing"
ACTIVITY_CATALOGUE_SOURCE = "Activity catalogue"
TEAM_SOURCE_PREFIX = "Team wellbeing: "

ShortText = Annotated[str, Field(max_length=200)]
LongText = Annotated[str, Field(max_length=MAX_TEXT_LENGTH)]
Identifier = Annotated[str, Field(pattern=r"^[1-9]\d{0,18}$")]
WeekStart = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
Measures = dict[Literal["wellbeing", "workloadBalance", "stress", "teamIntegration", "psychologicalSafety"],
                float | None]


class StrictModel(BaseModel):
    """Base for context models: unknown fields are rejected, so nothing unexpected reaches a prompt."""

    model_config = ConfigDict(extra="forbid")


class Theme(StrictModel):
    """A released Shared Themes percentage: share of check-ins selecting a challenge."""

    label: ShortText
    percentage: int = Field(ge=0, le=100)


class EmployeeActivity(StrictModel):
    """An upcoming activity the Employee may register for."""

    id: Identifier
    title: ShortText
    description: LongText
    type: ShortText
    starts_at: ShortText
    duration_minutes: int = Field(ge=1, le=1440)
    format: ShortText
    registered: bool


class EmployeeContext(StrictModel):
    """Context for an Employee: upcoming activities only, never check-in answers or history."""

    role: Literal["employee"]
    activities: list[EmployeeActivity] = Field(default_factory=list, max_length=MAX_ITEMS)


class TeamRelease(StrictModel):
    """A team's released aggregate results for its latest completed week."""

    team_id: Identifier
    name: ShortText
    week_start: WeekStart | None
    available: bool
    response_count: int | None = Field(default=None, ge=0)
    scores: Measures = Field(default_factory=dict)
    monthly_change: Measures = Field(default_factory=dict)
    themes: list[Theme] = Field(default_factory=list, max_length=20)


class TeamAction(StrictModel):
    """One of the Manager's own team action plans."""

    id: Identifier
    team_id: Identifier
    title: ShortText
    area: ShortText
    area_label: ShortText
    status: Literal["planned", "in_progress", "completed"]
    target_date: ShortText


class ManagerContext(StrictModel):
    """Context for a Manager: their own teams' released results and action plans."""

    role: Literal["manager"]
    teams: list[TeamRelease] = Field(default_factory=list, max_length=MAX_ITEMS)
    actions: list[TeamAction] = Field(default_factory=list, max_length=MAX_ITEMS)


class OrganizationRelease(StrictModel):
    """The organization's released aggregate results for the latest completed week."""

    week_start: WeekStart | None
    available: bool
    response_count: int | None = Field(default=None, ge=0)
    participation: int | None = Field(default=None, ge=0, le=100)
    scores: Measures = Field(default_factory=dict)
    monthly_change: Measures = Field(default_factory=dict)
    themes: list[Theme] = Field(default_factory=list, max_length=20)


class DepartmentRelease(StrictModel):
    """A department's released aggregate results for the latest completed week."""

    department_id: Identifier
    name: ShortText
    week_start: WeekStart | None
    available: bool
    scores: Measures = Field(default_factory=dict)
    monthly_change: Measures = Field(default_factory=dict)


class Insight(StrictModel):
    """A released adverse monthly change in a department, which an activity can respond to."""

    department_id: Identifier
    department_name: ShortText
    area: Literal["wellbeing", "workloadBalance", "stress", "teamIntegration", "psychologicalSafety"]
    area_label: ShortText
    source_week: WeekStart
    value: float
    change: float


class CatalogueActivity(StrictModel):
    """An activity in HR's catalogue, with its registration count but no attendees."""

    id: Identifier
    title: ShortText
    type: ShortText
    area: ShortText | None
    department_id: Identifier | None
    department_name: ShortText | None
    status: Literal["draft", "upcoming", "in_progress", "completed"]
    publication: Literal["draft", "published"]
    starts_at: ShortText
    registration_count: int = Field(ge=0)


class HrContext(StrictModel):
    """Context for HR: organization and department releases, safe insights and the activity catalogue."""

    role: Literal["hr"]
    organization: OrganizationRelease | None = None
    departments: list[DepartmentRelease] = Field(default_factory=list, max_length=MAX_ITEMS)
    insights: list[Insight] = Field(default_factory=list, max_length=MAX_ITEMS)
    activities: list[CatalogueActivity] = Field(default_factory=list, max_length=MAX_ITEMS)


class KnowledgeAdminContext(StrictModel):
    """Context for a Knowledge admin: none, the documents are enough."""

    role: Literal["knowledge_admin"]


AssistantContext = Annotated[
    EmployeeContext | ManagerContext | HrContext | KnowledgeAdminContext, Field(discriminator="role")
]


def _number(value: float | None) -> str:
    """Format a released score, or say it is unavailable.

    Parameters
    ----------
    value : float or None
        Score out of 10, or None when it was not released.

    Returns
    -------
    str
        e.g. "6.4" or "unavailable".
    """
    return "unavailable" if value is None else f"{value:.1f}"


def _change(value: float | None) -> str:
    """Format a released monthly change, or say it is unavailable.

    Parameters
    ----------
    value : float or None
        Change in points versus last month, or None when it was not released.

    Returns
    -------
    str
        e.g. "+0.4", "-1.0" or "unavailable".
    """
    return "unavailable" if value is None else f"{value:+.1f}"


def _measures_line(scores: dict, monthly_change: dict) -> str:
    """Describe the five measures in one line, keeping unavailable values explicit.

    Parameters
    ----------
    scores : dict
        Released scores by measure key.
    monthly_change : dict
        Released monthly changes by measure key.

    Returns
    -------
    str
        e.g. "Wellbeing 6.4 (change vs last month -0.3); Stress unavailable (change unavailable); ...".
    """
    return "; ".join(
        f"{label} {_number(scores.get(key))} (change vs last month {_change(monthly_change.get(key))})"
        for key, label in MEASURE_LABELS.items()
    )


def _themes_line(themes: list[Theme]) -> str:
    """Describe the released Shared Themes.

    Parameters
    ----------
    themes : list of Theme
        Released percentages.

    Returns
    -------
    str
        One line, or a note that none were released.
    """
    if not themes:
        return "Shared themes: none released."
    return "Shared themes over the last 8 completed weeks (share of check-ins selecting each): " + "; ".join(
        f"{theme.label} {theme.percentage}%" for theme in themes
    )


SCALE_NOTE = (
    "Scores are out of 10. Higher is better for every measure except Stress, where higher is worse. "
    "'unavailable' means not enough responses to protect anonymity: never estimate it."
)


def build_data_blocks(context: EmployeeContext | ManagerContext | HrContext | KnowledgeAdminContext) -> dict:
    """Render the TeamPulse context as named data sections the model may cite like documents.

    Parameters
    ----------
    context : AssistantContext
        The validated context for the user's role.

    Returns
    -------
    dict of str to str
        Data source name -> text. Empty for a Knowledge admin.
    """
    if isinstance(context, EmployeeContext):
        if not context.activities:
            return {UPCOMING_ACTIVITIES_SOURCE: "There are no upcoming activities right now."}
        return {UPCOMING_ACTIVITIES_SOURCE: "\n".join(
            f"- activity_id {activity.id}: {activity.title} | {activity.type} | {activity.starts_at} | "
            f"{activity.duration_minutes} min | {activity.format} | "
            f"{'already registered' if activity.registered else 'not registered'}\n  {activity.description}"
            for activity in context.activities
        )}
    if isinstance(context, ManagerContext):
        data_blocks = {}
        for team in context.teams:
            if not team.available or team.week_start is None:
                team_text = "No released results for the latest completed week (not enough responses)."
            else:
                team_text = (
                    f"team_id {team.team_id}. Latest completed week starting {team.week_start}, "
                    f"{team.response_count} responses.\n{_measures_line(team.scores, team.monthly_change)}\n"
                    f"{_themes_line(team.themes)}"
                )
            data_blocks[f"{TEAM_SOURCE_PREFIX}{team.name}"] = f"{team_text}\n{SCALE_NOTE}"
        data_blocks[TEAM_ACTION_PLANS_SOURCE] = "\n".join(
            f"- action_id {action.id} (team_id {action.team_id}): {action.title} | area {action.area_label} | "
            f"status {action.status} | target {action.target_date}"
            for action in context.actions
        ) or "No action plans yet."
        return data_blocks
    if isinstance(context, HrContext):
        organization = context.organization
        if organization is None or not organization.available or organization.week_start is None:
            organization_text = "No released organization results for the latest completed week."
        else:
            organization_text = (
                f"Latest completed week starting {organization.week_start}, "
                f"{_number_or_unavailable(organization.response_count)} responses, participation "
                f"{_number_or_unavailable(organization.participation, '%')}.\n"
                f"{_measures_line(organization.scores, organization.monthly_change)}\n"
                f"{_themes_line(organization.themes)}"
            )
        department_lines = [
            f"- department_id {department.department_id} {department.name}: "
            + (_measures_line(department.scores, department.monthly_change)
               if department.available and department.week_start else "no released results")
            for department in context.departments
        ]
        insight_lines = [
            f"- department_id {insight.department_id} {insight.department_name}: {insight.area_label} "
            f"{insight.value:.1f} ({insight.change:+.1f} vs last month), week starting {insight.source_week}"
            for insight in context.insights
        ]
        catalogue_lines = [
            f"- activity_id {activity.id}: {activity.title} | {activity.type} | area {activity.area or 'none'} | "
            f"{activity.department_name or 'All departments'} | {activity.status} ({activity.publication}) | "
            f"{activity.starts_at} | {activity.registration_count} registrations"
            for activity in context.activities
        ]
        return {
            ORGANIZATION_SOURCE: f"{organization_text}\n{SCALE_NOTE}",
            DEPARTMENTS_SOURCE: "\n".join(department_lines or ["No departments."])
            + "\nAreas needing attention (released adverse monthly changes):\n"
            + "\n".join(insight_lines or ["None released."]) + f"\n{SCALE_NOTE}",
            ACTIVITY_CATALOGUE_SOURCE: "\n".join(catalogue_lines) or "No activities yet.",
        }
    return {}


def _number_or_unavailable(value: int | None, suffix: str = "") -> str:
    """Format a released count or percentage, or say it is unavailable.

    Parameters
    ----------
    value : int or None
        The released value.
    suffix : str, optional
        Appended to the number, e.g. "%".

    Returns
    -------
    str
        e.g. "41", "78%" or "unavailable".
    """
    return "unavailable" if value is None else f"{value}{suffix}"
