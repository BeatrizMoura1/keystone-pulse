const test = require('node:test');
const assert = require('node:assert/strict');
const request = require('supertest');
const { refreshDemo, validateTarget } = require('../db/refresh-demo.cjs');
const { captureSnapshot } = require('../db/expand-demo.cjs');
const { createApp } = require('../server/app');
const { isolatedDatabase } = require('./helpers/postgres-fixture.cjs');

test('demo refresh requires an explicitly named fictional demo and preserves the approved threshold', () => {
    const env = { DB_NAME: 'fictional_demo', DEMO_AUTH_ENABLED: 'true', MIN_RESPONSES: '5' };
    validateTarget('fictional_demo', env);
    for (const [database, changes] of [['another_database', {}], [undefined, {}],
        ['fictional_demo', { DEMO_AUTH_ENABLED: 'false' }], ['fictional_demo', { MIN_RESPONSES: '4' }]])
        assert.throws(() => validateTarget(database, { ...env, ...changes }), { code: 'DEMO_PRECONDITION' });
});

test('PostgreSQL: stale demo refresh restores eight weeks and dated sessions, preserves privacy/history, and is idempotent', {
    skip: process.env.TEAMPULSE_TEST_POSTGRES !== '1' ? 'Set TEAMPULSE_TEST_POSTGRES=1 with a disposable local baseline.' : false
}, async () => {
    const originalDemoFlag = process.env.DEMO_AUTH_ENABLED, originalDatabase = process.env.DB_NAME;
    process.env.DEMO_AUTH_ENABLED = 'true';
    const pool = await isolatedDatabase();
    try {
        // Only this disposable fixture's read clock advances three weeks. The
        // production application has no test clock override.
        const laterSql = (sql) => sql.replace(/\bCURRENT_TIMESTAMP\b/gi, "TIMESTAMPTZ '2026-11-30T12:00:00Z'")
            .replace(/\bclock_timestamp\s*\(\s*\)/gi, "TIMESTAMPTZ '2026-11-30T12:00:00Z'");
        const db = { query: (sql, args) => pool.query(laterSql(sql), args), async connect() {
            const client = await pool.connect();
            return { query: (sql, args) => client.query(laterSql(sql), args), release: () => client.release() };
        } };
        const database = (await db.query('SELECT current_database() AS name')).rows[0].name;
        process.env.DB_NAME = database;
        const before = await captureSnapshot(db);
        const dry = await refreshDemo(db, { database });
        assert.equal(dry.applied, false); assert.equal(dry.newResponses, 72);
        assert.deepEqual((await captureSnapshot(db)).tables, before.tables);
        const saved = await refreshDemo(db, { database, apply: true });
        assert.equal(saved.newResponses, 72); assert.equal(saved.newEmployees, 0);
        assert.equal(saved.finalizedCohorts, 12); assert.equal(saved.newSlots, 8); assert.equal(saved.newBookings, 1);
        assert(saved.originalsPreserved && saved.functionsUnchanged && saved.reminderConsistent);
        assert.equal(saved.organization.weeks[0].week, '2026-10-05');
        assert.equal(saved.organization.weeks.at(-1).week, '2026-11-23');
        assert(saved.sessionDates.every((date) => date.startsWith('2026-12-')));
        for (const scope of [saved.organization, ...saved.departments, ...saved.teams]) {
            assert(scope.available); assert.equal(scope.weeks.length, 8);
            assert(scope.weeks.every((w) => w.responses >= 5)); assert(scope.sharedThemes.length >= 2);
        }
        assert(saved.organization.attention.length > 0);
        const after = await captureSnapshot(db);
        const again = await refreshDemo(db, { database, apply: true });
        for (const key of ['newResponses','newEmployees','newCohorts','finalizedCohorts','newSlots','newBookings']) assert.equal(again[key], 0);
        assert.deepEqual((await captureSnapshot(db)).tables, after.tables);
        assert.deepEqual(after.definitions, before.definitions);

        const app = createApp({ getPool: () => db, prototypeAccess: true, sessionSecret: 'demo-refresh-integration' });
        const login = async (role) => {
            const agent = request.agent(app); await agent.post(`/api/prototype/${role}-session`).send({}).expect(204); return agent;
        };
        const manager = await login('manager'), hr = await login('hr'), employee = await login('employee');
        const forbidden = new Set(['userId','user_id','employeeId','response_id','responseId','comment','comments',
            'display_name','sso_subject','psychologist','videoUrl','booking_id','participants','selecting_participants']);
        const assertAggregates = (value) => {
            for (const [key, child] of Object.entries(value ?? {})) {
                assert(!forbidden.has(key), `Individual/private data leaked: ${key}`);
                if (child && typeof child === 'object') assertAggregates(child);
            }
        };
        const organization = (await hr.get('/api/hr/overview').expect(200)).body;
        const team = (await manager.get('/api/manager/overview').expect(200)).body;
        assert(organization.available && team.available); assertAggregates(organization); assertAggregates(team);
        for (const agent of [manager, hr]) for (const endpoint of ['/history','/bookings','/psychologist-slots','/appointment-reminders'])
            await agent.get(`/api/employee${endpoint}`).expect(403);
        await manager.get('/api/hr/overview').expect(403); await hr.get('/api/manager/overview').expect(403);
        await employee.get('/api/hr/overview').expect(403); await employee.get('/api/manager/overview').expect(403);
        const slots = (await employee.get('/api/employee/psychologist-slots').expect(200)).body;
        assert(slots.every((s) => s.psychologist && Number.isFinite(Date.parse(s.startsAt)) && s.duration === 50));
        const bookings = (await employee.get('/api/employee/bookings').expect(200)).body;
        const reminders = (await employee.get('/api/employee/appointment-reminders').expect(200)).body;
        const { dateLabel, timeLabel, renderAppointmentNotices } = await import('../public/js/ui.mjs');
        for (const reminder of reminders) {
            const booking = bookings.find((b) => b.id === reminder.id);
            assert(booking); assert.equal(booking.startsAt, reminder.startsAt);
            assert.equal(timeLabel(booking.startsAt), timeLabel(reminder.startsAt));
            const html = renderAppointmentNotices([reminder], Date.parse('2026-11-30T12:00:00Z'));
            assert(html.includes(dateLabel(booking.startsAt, { year: 'numeric' })));
            assert(html.includes(timeLabel(booking.startsAt)) && html.includes('Lisbon time'));
        }
        // Verify the released results are still suppressed at a larger policy,
        // and ordinary writes cannot enter closed cohorts or edit old answers.
        const { createReporting } = require('../server/reporting');
        const reporting = createReporting(() => db, { minimumResponses: 1000 });
        assert.equal((await reporting.overview('hr', await reporting.prototypeAccount('hr'))).available, false);
        const response = before.tables['wellbeing.wellbeing_responses'][0];
        await assert.rejects(db.query('UPDATE wellbeing.wellbeing_responses SET wellbeing_score=0 WHERE response_id=$1', [response.response_id]), /cannot be edited or deleted/);
        await assert.rejects(db.query(`INSERT INTO wellbeing.wellbeing_responses(team_id,week_start,wellbeing_score,workload_score,
            stress_score,team_integration_score,psychological_safety_score) VALUES(1,'2026-11-23',5,5,5,5,5)`), /open reporting cohort/);
    } finally {
        process.env.DB_NAME = originalDatabase;
        if (originalDemoFlag === undefined) delete process.env.DEMO_AUTH_ENABLED; else process.env.DEMO_AUTH_ENABLED = originalDemoFlag;
        await pool.end();
    }
});
