// Builds the context Keystone receives with a question. This is the privacy
// gate of the merger: it starts from the DTOs the existing TeamPulse modules
// already release to this role (reporting suppression, Manager team scope,
// Employee eligibility) and copies whitelisted fields one by one. No response,
// comment, ownership link, attendee or booking can reach the LLM through it.
const MEASURES = ["wellbeing", "workloadBalance", "stress", "teamIntegration", "psychologicalSafety"];
const MAX_ITEMS = 200;

const released = (value) => Number.isFinite(value) ? value : null;
function measures(values, available) {
    if (!available || !values) return {};
    return Object.fromEntries(MEASURES.map((key) => [key, released(values[key])]));
}
function themes(sharedThemes) {
    return (sharedThemes?.factors ?? []).filter((factor) => Number.isFinite(factor.percentage))
        .map((factor) => ({ label: String(factor.label), percentage: factor.percentage }));
}
const count = (value, available) => available && Number.isSafeInteger(value) ? value : null;

function employeeContext(activities) {
    return { role: "employee", activities: activities
        .filter((activity) => activity.registrationOpen !== false && activity.status === "upcoming")
        .slice(0, MAX_ITEMS)
        .map((activity) => ({ id: activity.id, title: activity.title, description: activity.description, type: activity.type,
            starts_at: activity.startsAt, duration_minutes: activity.duration, format: activity.format,
            registered: Boolean(activity.registered) })) };
}
function managerContext(overview, actionPlans) {
    return { role: "manager",
        teams: (overview.teams ?? []).slice(0, MAX_ITEMS).map((team) => {
            const available = Boolean(team.available && team.weekStart);
            return { team_id: team.teamId, name: team.name, week_start: available ? team.weekStart : null, available,
                response_count: count(team.responseCount, available),
                scores: measures(team.scores, available), monthly_change: measures(team.monthlyChange, available),
                themes: themes(team.sharedThemes) };
        }),
        actions: (actionPlans.actions ?? []).slice(0, MAX_ITEMS).map((action) => ({ id: action.id, team_id: action.teamId,
            title: action.title, area: action.area, area_label: action.areaLabel, status: action.status,
            target_date: action.targetDate })) };
}
function hrContext(overview, catalogue) {
    const organizationAvailable = Boolean(overview.available && overview.weekStart);
    return { role: "hr",
        organization: { week_start: organizationAvailable ? overview.weekStart : null, available: organizationAvailable,
            response_count: count(overview.responseCount, organizationAvailable),
            participation: count(overview.participation, organizationAvailable),
            scores: measures(overview.scores, organizationAvailable),
            monthly_change: measures(overview.monthlyChange, organizationAvailable),
            themes: themes(overview.sharedThemes) },
        departments: (overview.departments ?? []).slice(0, MAX_ITEMS).map((department) => {
            const available = Boolean(department.available && department.weekStart);
            return { department_id: department.departmentId, name: department.name,
                week_start: available ? department.weekStart : null, available,
                scores: measures(department.scores, available), monthly_change: measures(department.monthlyChange, available) };
        }),
        insights: (catalogue.insights ?? []).slice(0, MAX_ITEMS).map((insight) => ({ department_id: insight.departmentId,
            department_name: insight.departmentName, area: insight.area, area_label: insight.areaLabel,
            source_week: insight.sourceWeek, value: insight.value, change: insight.change })),
        activities: (catalogue.activities ?? []).slice(0, MAX_ITEMS).map((activity) => ({ id: activity.id, title: activity.title,
            type: activity.type, area: activity.area ?? null, department_id: activity.departmentId ?? null,
            department_name: activity.departmentName ?? null, status: activity.status, publication: activity.publication,
            starts_at: activity.startsAt, registration_count: activity.registrationCount })) };
}

// services: { activitySupport, reporting, actions, hrActivities } from the
// existing TeamPulse modules. Each read is authorized by that module.
async function buildAssistantContext(account, services) {
    if (account.role === "employee") return employeeContext(await services.activitySupport.list(account.user_id));
    if (account.role === "manager") {
        const [overview, actionPlans] = await Promise.all([services.reporting.overview("manager", account.user_id),
            services.actions.list(account.user_id)]);
        return managerContext(overview, actionPlans);
    }
    if (account.role === "hr") {
        const [overview, catalogue] = await Promise.all([services.reporting.overview("hr", account.user_id),
            services.hrActivities.list(account.user_id)]);
        return hrContext(overview, catalogue);
    }
    if (account.role === "knowledge_admin") return { role: "knowledge_admin" };
    throw Object.assign(new Error("The assistant is not available to this account."), { status: 403 });
}
module.exports = { buildAssistantContext, employeeContext, managerContext, hrContext, MEASURES };
