// Keystone merger: TeamPulse side of the integration between the two services.
// Covers configuration, the HTTP client (auth headers, timeouts, outages), the
// privacy gate that builds the LLM context, the contract shared with Keystone,
// and the browser-facing routes (roles, validation, error mapping).
const test = require("node:test");
const assert = require("node:assert/strict");
const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");
const request = require("supertest");
const { readKeystoneConfig } = require("../server/config");
const { createKeystoneClient, KeystoneUnavailable } = require("../server/keystone-client");
const { employeeContext, managerContext, hrContext, buildAssistantContext, MEASURES } = require("../server/assistant-context");
const { createApp } = require("../server/app");
const { MESSAGES } = require("../server/assistant-routes");

const contract = JSON.parse(fs.readFileSync(path.join(__dirname, "../contracts/keystone-api-v1.json"), "utf8"));
const KEY = "k".repeat(40);
const MEASURE_FIELDS = new Set(["scores", "monthly_change"]);

// Same key structure as the contract example: every object has exactly the
// example's keys; measure dictionaries only use the five measure names.
function assertSameShape(actual, example, where = "context") {
    if (Array.isArray(example)) {
        assert(Array.isArray(actual), `${where} must be an array`);
        if (example.length) for (const [index, item] of actual.entries()) assertSameShape(item, example[0], `${where}[${index}]`);
        return;
    }
    if (example && typeof example === "object") {
        assert(actual && typeof actual === "object" && !Array.isArray(actual), `${where} must be an object`);
        assert.deepEqual(Object.keys(actual).sort(), Object.keys(example).sort(), `${where} keys`);
        for (const key of Object.keys(example)) {
            if (MEASURE_FIELDS.has(key)) {
                for (const [measure, value] of Object.entries(actual[key])) {
                    assert(MEASURES.includes(measure), `${where}.${key}.${measure} is not a measure`);
                    assert(value === null || Number.isFinite(value), `${where}.${key}.${measure} must be a number or null`);
                }
            } else if (actual[key] !== null && example[key] !== null) assertSameShape(actual[key], example[key], `${where}.${key}`);
        }
    }
}

const team = (extra = {}) => ({ teamId: "1", name: "Platform", departmentName: "Engineering", available: true, weekStart: "2026-11-30",
    responseCount: 7, participation: 88, scores: { wellbeing: 6.4, workloadBalance: 4.1, stress: null, teamIntegration: 7.1, psychologicalSafety: 7.4, workload: 5.9 },
    monthlyChange: { wellbeing: -0.3, workloadBalance: -1.2, stress: null, teamIntegration: 0.2, psychologicalSafety: null },
    metricAvailability: {}, challenges: [{ code: "workload", percentage: 57 }], weeks: [{ weekStart: "2026-11-30", scores: {} }],
    events: [{ title: "Release", weekStart: "2026-11-30" }],
    sharedThemes: { available: true, factors: [{ code: "workload", label: "Workload", percentage: 57, reason: null },
        { code: "deadlines", label: "Deadlines", percentage: null, reason: "insufficient_responses" }] }, ...extra });

test("Keystone configuration is optional, validated and https-only in production", () => {
    assert.deepEqual(readKeystoneConfig({}), { url: null, serviceKey: null, timeoutMs: 10000, askTimeoutMs: 90000 });
    assert.equal(readKeystoneConfig({ KEYSTONE_URL: "http://127.0.0.1:8000/", KEYSTONE_SERVICE_KEY: KEY }).url, "http://127.0.0.1:8000");
    for (const env of [{ KEYSTONE_URL: "ftp://x" }, { KEYSTONE_URL: "not a url" }, { KEYSTONE_URL: "https://user:pw@x" },
        { KEYSTONE_SERVICE_KEY: "short" }, { NODE_ENV: "production", KEYSTONE_URL: "http://keystone.example" },
        { KEYSTONE_ASK_TIMEOUT_MS: "0" }])
        assert.throws(() => readKeystoneConfig(env), { code: "CONFIGURATION_INVALID" });
    assert.equal(readKeystoneConfig({ NODE_ENV: "production", KEYSTONE_URL: "https://keystone.example" }).url, "https://keystone.example");
    assert.equal(readKeystoneConfig({ NODE_ENV: "production", KEYSTONE_URL: "http://127.0.0.1:8000" }).url, "http://127.0.0.1:8000");
});

async function fakeKeystone(handler) {
    const calls = [];
    const server = http.createServer((req, res) => {
        let body = ""; req.on("data", (chunk) => { body += chunk; });
        req.on("end", () => { calls.push({ method: req.method, url: req.url, headers: req.headers, body: body ? JSON.parse(body) : undefined }); handler(req, res); });
    });
    await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
    return { calls, server, url: `http://127.0.0.1:${server.address().port}`, close: () => new Promise((resolve) => server.close(resolve)) };
}

test("the client sends the service key and the session's account, and returns every HTTP status", async () => {
    const keystone = await fakeKeystone((req, res) => { res.writeHead(req.url.endsWith("/ask") ? 429 : 200, { "Content-Type": "application/json" }); res.end(JSON.stringify({ ok: true })); });
    try {
        const client = createKeystoneClient({ config: { url: keystone.url, serviceKey: KEY, timeoutMs: 2000, askTimeoutMs: 2000 } });
        assert.deepEqual(await client.conversations("user-1"), { status: 200, body: { ok: true } });
        assert.equal((await client.ask("user-1", { question: "q" })).status, 429);
        assert.equal(keystone.calls[0].url, "/api/v1/conversations");
        assert.equal(keystone.calls[0].headers.authorization, `Bearer ${KEY}`);
        assert.equal(keystone.calls[0].headers["x-keystone-user"], "user-1");
        assert.deepEqual(keystone.calls[1].body, { question: "q" });
    } finally { await keystone.close(); }
});

test("a slow, unreachable or unconfigured Keystone becomes KeystoneUnavailable without details", async () => {
    const slow = await fakeKeystone(() => {});
    try {
        const client = createKeystoneClient({ config: { url: slow.url, serviceKey: KEY, timeoutMs: 100, askTimeoutMs: 100 } });
        await assert.rejects(client.conversations("u"), (error) => error instanceof KeystoneUnavailable && error.reason === "timeout");
    } finally { slow.server.closeAllConnections(); await slow.close(); }
    const unreachable = createKeystoneClient({ config: { url: "http://127.0.0.1:1", serviceKey: KEY, timeoutMs: 1000, askTimeoutMs: 1000 } });
    await assert.rejects(unreachable.conversations("u"), (error) => error.reason === "unreachable" && !error.message.includes("ECONNREFUSED"));
    const unconfigured = createKeystoneClient({ config: { url: null, serviceKey: null, timeoutMs: 1, askTimeoutMs: 1 } });
    assert.equal(unconfigured.configured, false);
    await assert.rejects(unconfigured.conversations("u"), (error) => error.reason === "not_configured");
});

test("the Manager context keeps only released values of the Manager's own teams and plans", () => {
    const context = managerContext({ teams: [team(), team({ teamId: "9", name: "Hidden", available: false, weekStart: "2026-11-30", responseCount: 3,
        sharedThemes: { factors: [{ code: "workload", label: "Workload", percentage: null, reason: "insufficient_responses" }] } }),
        team({ teamId: "8", name: "Themes only", available: false, weekStart: null })] },
        { actions: [{ id: "1", teamId: "1", teamName: "Platform", title: "Plan", description: "secret description", area: "workloadBalance",
            areaLabel: "Workload Balance", owner: "Team Manager", targetDate: "2026-12-20", status: "planned" }] });
    assertSameShape(context, contract.ask_requests.manager.context);
    assert.deepEqual(context.teams[0].themes, [{ label: "Workload", percentage: 57 }]);
    assert.equal(context.teams[0].scores.stress, null);
    assert.equal(context.teams[0].scores.workload, undefined);
    assert.deepEqual(context.teams[1], { team_id: "9", name: "Hidden", week_start: null, available: false, response_count: null, scores: {}, monthly_change: {}, themes: [] });
    assert.deepEqual(context.teams[2].themes, [{ label: "Workload", percentage: 57 }], "Shared Themes have their own release, as on the dashboard");
    assert.deepEqual(context.teams[2].scores, {});
    const text = JSON.stringify(context);
    for (const forbidden of ["events", "Release", "weeks", "secret description", "participation", "challenges"]) assert(!text.includes(forbidden), forbidden);
});

test("the HR context keeps released organization and department values, insights and counts only", () => {
    const context = hrContext({ available: true, weekStart: "2026-11-30", responseCount: 41, participation: 78,
        scores: { wellbeing: 6.6, workloadBalance: 5 }, monthlyChange: { wellbeing: -0.2 }, sharedThemes: { factors: [] },
        departments: [{ departmentId: "1", name: "Engineering", available: true, weekStart: "2026-11-30", scores: { wellbeing: 6.2 }, monthlyChange: {}, sharedThemes: {} },
            { departmentId: "3", name: "People and Operations", available: false, weekStart: "2026-11-30", scores: { wellbeing: 1 }, monthlyChange: {} }] },
    { insights: [{ departmentId: "1", departmentName: "Engineering", area: "workloadBalance", areaLabel: "Workload Balance", sourceWeek: "2026-11-30", value: 4.4, change: -0.9 }],
        activities: [{ id: "1", title: "Workshop", description: "d", type: "workshop", area: "workloadBalance", departmentId: "1", departmentName: "Engineering",
            status: "upcoming", publication: "published", startsAt: "2026-12-22T14:00:00.000Z", registrationCount: 4, targetAudience: "Engineering", source: { week: "x" } }] });
    assertSameShape(context, contract.ask_requests.hr.context);
    assert.deepEqual(context.departments[1].scores, {});
    assert(!JSON.stringify(context).includes("targetAudience"));
});

test("the Employee context lists only open upcoming activities, never registrations of others or check-ins", () => {
    const activity = (extra) => ({ id: "1", title: "Webinar", description: "d", type: "Webinar", startsAt: "2026-12-17T14:00:00.000Z", duration: 45,
        format: "Online", audience: "All employees", featured: true, registered: false, status: "upcoming", registrationOpen: true, recommended: false, demo: false, ...extra });
    const context = employeeContext([activity(), activity({ id: "2", status: "completed", registrationOpen: false })]);
    assertSameShape(context, contract.ask_requests.employee.context);
    assert.deepEqual(context.activities.map((item) => item.id), ["1"]);
});

test("context is built from the role's own authorized services and refuses unknown roles", async () => {
    const calls = [];
    const services = {
        activitySupport: { list: async (id) => { calls.push(["activities", id]); return []; } },
        reporting: { overview: async (role, id) => { calls.push([role, id]); return { teams: [], departments: [] }; } },
        actions: { list: async (id) => { calls.push(["actions", id]); return { actions: [] }; } },
        hrActivities: { list: async (id) => { calls.push(["catalogue", id]); return { insights: [], activities: [] }; } }
    };
    assert.deepEqual(await buildAssistantContext({ role: "knowledge_admin", user_id: "a" }, services), { role: "knowledge_admin" });
    await buildAssistantContext({ role: "manager", user_id: "m" }, services);
    await buildAssistantContext({ role: "hr", user_id: "h" }, services);
    await buildAssistantContext({ role: "employee", user_id: "e" }, services);
    assert.deepEqual(calls, [["manager", "m"], ["actions", "m"], ["hr", "h"], ["catalogue", "h"], ["activities", "e"]]);
    await assert.rejects(buildAssistantContext({ role: "psychologist", user_id: "p" }, services), { status: 403 });
});

function identities() {
    const users = [
        { user_id: "00000000-0000-4000-8000-000000000005", sso_subject: "employee-05", display_name: "Beatriz Sousa", role: "employee", team_id: "1", is_active: true },
        { user_id: "00000000-0000-4000-8000-000000000301", sso_subject: "admin-knowledge", display_name: "Rui Carvalho", role: "knowledge_admin", team_id: null, is_active: true }
    ];
    return { async query(sql, args) {
        if (sql.includes("sso_issuer")) return { rows: users.filter((u) => u.sso_subject === args[1] && u.role === (args[2] ?? "employee")) };
        if (sql.includes("WHERE user_id = $1")) return { rows: users.filter((u) => u.user_id === args[0]) };
        throw Error("Unexpected query");
    } };
}
function appWith(keystone) {
    return createApp({ getPool: () => identities(), demoAuthEnabled: true, sessionSecret: "assistant-route-test-secret-only", keystone });
}
async function signIn(app, path) {
    const response = await request(app).post(`/api/prototype/${path}-session`).send({}).expect(204);
    return response.headers["set-cookie"][0].split(";")[0];
}
const configuredKeystone = (answers) => {
    const calls = [];
    const reply = (name) => async (...args) => { calls.push([name, ...args]); const answer = answers[name]; if (answer instanceof Error) throw answer; return answer ?? { status: 200, body: { ok: true } }; };
    return { calls, configured: true, ask: reply("ask"), conversations: reply("conversations"), conversation: reply("conversation"),
        deleteConversation: reply("deleteConversation"), document: reply("document"), rate: reply("rate"), adminDocuments: reply("adminDocuments"),
        uploadDocument: reply("uploadDocument"), deleteDocument: reply("deleteDocument"), adminRatings: reply("adminRatings"), adminUnanswered: reply("adminUnanswered") };
};

test("assistant routes need a session; Knowledge admin routes need the Knowledge admin role", async () => {
    const keystone = configuredKeystone({}), app = appWith(keystone);
    await request(app).get("/api/assistant/conversations").expect(401);
    const employee = await signIn(app, "employee");
    await request(app).get("/api/knowledge-admin/documents").set("Cookie", employee).expect(403);
    await request(app).get("/api/assistant/conversations").set("Cookie", employee).expect(200);
    const admin = await signIn(app, "knowledge-admin");
    await request(app).get("/api/knowledge-admin/documents").set("Cookie", admin).expect(200);
    assert.deepEqual(keystone.calls.map(([name, userId]) => [name, userId]), [
        ["conversations", "00000000-0000-4000-8000-000000000005"], ["adminDocuments", "00000000-0000-4000-8000-000000000301"]]);
});

test("questions are validated before any Keystone call, and the context role comes from the database", async () => {
    const keystone = configuredKeystone({ ask: { status: 200, body: { answer: "a" } } }), app = appWith(keystone);
    const admin = await signIn(app, "knowledge-admin");
    for (const body of [{}, { question: "" }, { question: "   " }, { question: "x".repeat(2001) }, { question: "q", conversationId: "1" },
        { question: "q", conversationId: -1 }, { question: "q", role: "hr" }])
        await request(app).post("/api/assistant/ask").set("Cookie", admin).send(body).expect(400);
    assert.equal(keystone.calls.length, 0);
    await request(app).post("/api/assistant/ask").set("Cookie", admin).send({ question: "Leave days?", conversationId: 3 }).expect(200);
    assert.deepEqual(keystone.calls[0][2], { question: "Leave days?", conversation_id: 3, context: { role: "knowledge_admin" } });
});

test("Keystone errors become the plain messages of the specification", async () => {
    const cases = [
        [{ status: 429, body: { error: "x" } }, 429, MESSAGES.busy], [{ status: 502, body: {} }, 502, MESSAGES.aiFailed],
        [{ status: 404, body: { detail: "Conversation not found" } }, 404, MESSAGES.notFound],
        [{ status: 401, body: { detail: "Service authentication failed" } }, 503, MESSAGES.unavailable],
        [{ status: 500, body: { detail: "trace" } }, 503, MESSAGES.unavailable],
        [new KeystoneUnavailable("unreachable"), 503, MESSAGES.unavailable],
        [new KeystoneUnavailable("timeout"), 504, MESSAGES.timeout]
    ];
    for (const [answer, status, message] of cases) {
        const app = appWith(configuredKeystone({ ask: answer }));
        const response = await request(app).post("/api/assistant/ask").set("Cookie", await signIn(app, "knowledge-admin")).send({ question: "q" }).expect(status);
        assert.deepEqual(response.body, { error: message });
    }
    const unconfigured = appWith({ ...configuredKeystone({}), configured: false });
    const response = await request(unconfigured).post("/api/assistant/ask").set("Cookie", await signIn(unconfigured, "knowledge-admin")).send({ question: "q" }).expect(503);
    assert.deepEqual(response.body, { error: MESSAGES.notConfigured });
});

test("uploads accept up to 5 MB of base64, pass Keystone's upload message through, and reject other bodies", async () => {
    const keystone = configuredKeystone({ uploadDocument: { status: 400, body: { detail: "Unsupported file type '.png'. Use .txt, .md or .pdf." } } });
    const app = appWith(keystone), admin = await signIn(app, "knowledge-admin");
    const response = await request(app).post("/api/knowledge-admin/documents").set("Cookie", admin)
        .send({ fileName: "a.png", contentBase64: "A".repeat(4 * 1024 * 1024), audience: "everyone" }).expect(400);
    assert.equal(response.body.error, "Unsupported file type '.png'. Use .txt, .md or .pdf.");
    assert.deepEqual(Object.keys(keystone.calls[0][2]), ["file_name", "content_base64", "audience"]);
    await request(app).post("/api/knowledge-admin/documents").set("Cookie", admin).send({ fileName: "a.txt", contentBase64: "aGk=" }).expect(400);
    await request(app).post("/api/knowledge-admin/documents").set("Cookie", admin).send({ fileName: "a.txt", contentBase64: "aGk=", audience: "everyone", extra: 1 }).expect(400);
    assert.equal(keystone.calls.length, 1);
    await request(app).post("/api/assistant/ratings").set("Cookie", admin).send({ question: "x".repeat(20000) }).expect(413);
});

const postgres = { skip: process.env.TEAMPULSE_TEST_POSTGRES !== "1" ? "Set TEAMPULSE_TEST_POSTGRES=1 with the local demo database." : false };
test("PostgreSQL: contexts built from real released data match the contract and the dashboards", postgres, async () => {
    const { isolatedDatabase } = require("./helpers/postgres-fixture.cjs");
    const { createReporting } = require("../server/reporting");
    const { createTeamActions } = require("../server/team-actions");
    const { createHrActivities } = require("../server/hr-activities");
    const { createActivitySupport } = require("../server/activity-support");
    const pool = await isolatedDatabase();
    try {
        const getPool = () => pool, minimumResponses = () => "5";
        const reporting = createReporting(getPool, { minimumResponses });
        const services = { reporting, actions: createTeamActions(getPool, { minimumResponses }),
            hrActivities: createHrActivities(getPool, { minimumResponses }), activitySupport: createActivitySupport(getPool) };
        const managerId = await reporting.prototypeAccount("manager"), hrId = await reporting.prototypeAccount("hr");
        const adminId = await reporting.prototypeAccount("knowledge_admin");
        assert.equal(adminId, "00000000-0000-4000-8000-000000000301");
        const { rows: [employee] } = await pool.query("SELECT user_id FROM identity.users WHERE sso_subject = 'employee-05'");

        const manager = await buildAssistantContext({ role: "manager", user_id: managerId }, services);
        assertSameShape(manager, contract.ask_requests.manager.context);
        const overview = await reporting.overview("manager", managerId);
        assert.deepEqual(manager.teams.map((t) => t.name), overview.teams.map((t) => t.name));
        for (const [index, released] of overview.teams.entries())
            for (const key of MEASURES) assert.equal(manager.teams[index].scores[key] ?? null, released.available ? released.scores?.[key] ?? null : null);

        const hr = await buildAssistantContext({ role: "hr", user_id: hrId }, services);
        assertSameShape(hr, contract.ask_requests.hr.context);
        const employeeContextFromDb = await buildAssistantContext({ role: "employee", user_id: employee.user_id }, services);
        assertSameShape(employeeContextFromDb, contract.ask_requests.employee.context);

        const { rows: comments } = await pool.query("SELECT comment FROM wellbeing.wellbeing_responses WHERE comment IS NOT NULL LIMIT 50");
        const { rows: ids } = await pool.query("SELECT user_id::text FROM identity.users");
        const everything = JSON.stringify([manager, hr, employeeContextFromDb]);
        for (const { comment } of comments) assert(!everything.includes(comment), "a check-in comment reached the context");
        for (const { user_id } of ids) assert(!everything.includes(user_id), "an account id reached the context");
    } finally { await pool.end(); }
});
