// Explicit, additive maintenance for the existing fictional demo, never startup.
// Reuses the approved questionnaire generator and manifest-scoped historical
// import. No reporting rule, threshold, existing answer or booking is changed.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { randomUUID } = require('node:crypto');
const { ISSUER, GROUPS, buildDataset, captureSnapshot, importDefinition } = require('./expand-demo.cjs');
const { createReporting } = require('../server/reporting');
const { createEmployeeAppointments } = require('../server/employee-appointments');
const fail = (message) => Object.assign(new Error(message), { code: 'DEMO_PRECONDITION' });

function validateTarget(database, env = process.env) {
    if (!database || database !== env.DB_NAME || env.DEMO_AUTH_ENABLED !== 'true' || env.MIN_RESPONSES !== '5')
        throw fail('Select the exact DB_NAME with --demo-database, DEMO_AUTH_ENABLED=true and the unchanged MIN_RESPONSES=5.');
}

function verifyPreserved(before, after) {
    const additive = new Set(['identity.users', 'wellbeing.team_weeks', 'wellbeing.wellbeing_responses',
        'wellbeing.response_challenges', 'private.employee_weekly_checkins',
        'operations.psychologist_slots', 'private.psychologist_bookings']);
    for (const [table, original] of Object.entries(before.tables)) {
        const current = new Map(after.tables[table].map((row) => [JSON.stringify(row), row]));
        for (const row of original) {
            // The only allowed update is closing an elapsed open cohort.
            if (table === 'wellbeing.team_weeks' && row.finalized_at === null) {
                const saved = after.tables[table].find((r) => r.team_id === row.team_id && r.week_start === row.week_start);
                assert(saved && JSON.stringify({ ...saved, finalized_at: null }) === JSON.stringify(row));
            } else assert(current.has(JSON.stringify(row)), `Existing record changed: ${table}`);
        }
        if (!additive.has(table)) assert.equal(current.size, original.length, `Unrelated table changed: ${table}`);
    }
    assert.deepEqual(after.definitions, before.definitions, 'Every database function must be restored before commit');
}

async function verifyInsights(db) {
    const reporting = createReporting(() => db); // Read actual deployment policy.
    const organization = await reporting.overview('hr', await reporting.prototypeAccount('hr'));
    const teams = [];
    for (const manager of (await db.query("SELECT user_id FROM identity.users WHERE role='manager' AND is_active ORDER BY user_id")).rows)
        teams.push(...(await reporting.overview('manager', manager.user_id)).teams);
    const { renderOverview } = await import('../public/js/reporting.mjs');
    const summary = (scope) => {
        assert(scope.available, `Insights unavailable: ${scope.name ?? 'Organization'}`);
        assert.equal(scope.weeks.length, 8);
        for (const week of scope.weeks) {
            assert(week.available && week.responseCount >= 5, `Unsafe/missing week: ${scope.name}/${week.weekStart}`);
            for (const metric of ['wellbeing', 'workloadBalance', 'stress', 'teamIntegration', 'psychologicalSafety'])
                assert(Number.isFinite(week.scores?.[metric]), `Unavailable ${metric}: ${scope.name}/${week.weekStart}`);
        }
        const themes = scope.sharedThemes.factors.filter((f) => f.reason === null);
        assert(scope.sharedThemes.available && themes.length >= 2, `Shared themes unavailable: ${scope.name}`);
        const attention = ['wellbeing', 'workloadBalance', 'stress', 'teamIntegration', 'psychologicalSafety']
            .filter((key) => key === 'stress' ? scope.monthlyChange?.[key] > 0 : scope.monthlyChange?.[key] < 0);
        return { name: scope.name ?? 'Organization', available: scope.available,
            weeks: scope.weeks.map((w) => ({ week: w.weekStart, responses: w.responseCount })),
            sharedThemes: themes.map((f) => f.code), attention };
    };
    const result = { organization: summary(organization), departments: organization.departments.map(summary), teams: teams.map(summary) };
    assert(renderOverview('hr', organization).includes('<polyline'), 'Organization chart must render');
    assert(result.organization.attention.length, 'The demo needs a measured adverse organization trend');
    return result;
}

async function refreshDemo(pool, { apply = false, database } = {}) {
    validateTarget(database);
    const client = await pool.connect(); let begun = false;
    try {
        await client.query('BEGIN'); begun = true;
        await client.query("SET LOCAL lock_timeout='5s'");
        await client.query("SET LOCAL statement_timeout='30s'");
        await client.query("SELECT pg_advisory_xact_lock(hashtext('teampulse-demo-refresh'))");
        await client.query(`LOCK TABLE identity.users,wellbeing.team_weeks,private.employee_weekly_checkins,
            wellbeing.wellbeing_responses,wellbeing.response_challenges,operations.psychologist_slots,
            private.psychologist_bookings IN SHARE ROW EXCLUSIVE MODE`);
        const actual = (await client.query(`SELECT current_database() AS database,
            to_char(date_trunc('week',CURRENT_TIMESTAMP AT TIME ZONE 'Europe/Lisbon')::date,'YYYY-MM-DD') AS week`)).rows[0];
        if (actual.database !== database) throw fail('The connected database does not match the explicit demo target.');
        const before = await captureSnapshot(client);
        if (!before.tables['identity.users'].length || before.tables['identity.users'].some((u) =>
            !['https://sso.example.invalid', ISSUER].includes(u.sso_issuer)))
            throw fail('Only the existing fictional TeamPulse seed identities are permitted.');
        const backup = path.join(os.tmpdir(), `teampulse-demo-refresh-${randomUUID()}.json`);
        fs.writeFileSync(backup, JSON.stringify(before), { flag: 'wx', mode: 0o600 });
        const plan = await buildDataset(actual.week), subjects = new Map(), teams = new Map();
        for (const group of GROUPS) {
            const department = before.tables['identity.departments'].find((d) => d.name === group.department);
            const matches = before.tables['identity.teams'].filter((t) => t.name === group.team && t.department_id === department?.department_id);
            assert.equal(matches.length, 1, `Missing expected demo team: ${group.team}`);
            teams.set(group.team, matches[0]);
        }
        if (before.tables['identity.teams'].length !== teams.size) throw fail('Unexpected team scope; inspect before demo maintenance.');
        let newEmployees = 0, newResponses = 0, newCohorts = 0;
        for (const person of plan.people) {
            const existing = before.tables['identity.users'].find((u) => u.sso_issuer === ISSUER && u.sso_subject === person.subject);
            if (existing) {
                assert(existing.role === 'employee' && existing.is_active && existing.team_id === teams.get(person.team).team_id
                    && existing.display_name === person.name, 'Synthetic identity has changed; inspect before importing history');
                subjects.set(person.subject, existing.user_id);
            } else {
                const { rows: [saved] } = await client.query(`INSERT INTO identity.users(sso_issuer,sso_subject,display_name,role,team_id,created_at)
                    VALUES($1,$2,$3,'employee',$4,($5::date-56)::timestamp AT TIME ZONE 'Europe/Lisbon') RETURNING user_id`,
                [ISSUER, person.subject, person.name, teams.get(person.team).team_id, actual.week]);
                subjects.set(person.subject, saved.user_id); newEmployees++;
            }
        }
        for (const week of [...new Set(plan.entries.map((e) => e.week))]) for (const team of teams.values()) {
            const existing = before.tables['wellbeing.team_weeks'].find((tw) => tw.team_id === team.team_id && tw.week_start === week);
            if (existing) assert.equal(existing.department_id, team.department_id, 'Historical department differs from the fictional scenario');
            else {
                await client.query(`INSERT INTO wellbeing.team_weeks(team_id,week_start,department_id,created_at)
                    VALUES($1,$2,$3,$2::date::timestamp AT TIME ZONE 'Europe/Lisbon')`, [team.team_id, week, team.department_id]);
                newCohorts++;
            }
        }
        const missing = plan.entries.filter((entry) => !before.tables['private.employee_weekly_checkins']
            .some((c) => c.user_id === subjects.get(entry.subject) && c.week_start === entry.week));
        const factors = new Map(before.tables['wellbeing.challenge_factors'].map((f) => [f.code, f.challenge_factor_id]));
        if (missing.length) {
            await client.query(`CREATE TEMP TABLE teampulse_demo_manifest(user_id uuid NOT NULL,team_id bigint NOT NULL,
                week_start date NOT NULL,response_id uuid,PRIMARY KEY(user_id,week_start),UNIQUE(response_id)) ON COMMIT DROP`);
            for (const entry of missing) {
                entry.responseId = entry.submitted ? randomUUID() : null;
                await client.query('INSERT INTO pg_temp.teampulse_demo_manifest VALUES($1,$2,$3,$4)',
                    [subjects.get(entry.subject), teams.get(entry.team).team_id, entry.week, entry.responseId]);
            }
            // Reuse the existing transaction-only historical import exception.
            // It allows INSERTs from this exact temporary synthetic manifest;
            // UPDATE/DELETE, membership checks and reciprocal FKs stay active.
            await client.query(importDefinition(before.functions['wellbeing.protect_response'],
                'm.response_id=NEW.response_id AND m.team_id=NEW.team_id AND m.week_start=NEW.week_start'));
            await client.query(importDefinition(before.functions['private.protect_weekly_checkin'],
                'm.user_id=NEW.user_id AND m.team_id=NEW.team_id AND m.week_start=NEW.week_start AND m.response_id IS NOT DISTINCT FROM NEW.response_id'));
            for (const entry of missing) {
                const team = teams.get(entry.team).team_id;
                if (entry.submitted) {
                    const s = entry.scores;
                    await client.query(`INSERT INTO wellbeing.wellbeing_responses(response_id,team_id,week_start,wellbeing_score,
                        workload_score,stress_score,team_integration_score,psychological_safety_score,comment)
                        VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)`,
                    [entry.responseId, team, entry.week, s.wellbeing, s.workload, s.stress, s.teamIntegration, s.psychologicalSafety, s.comment || null]);
                    for (const code of s.challenges) {
                        assert(factors.has(code), `Missing approved factor ${code}`);
                        await client.query('INSERT INTO wellbeing.response_challenges VALUES($1,$2)', [entry.responseId, factors.get(code)]);
                    }
                    newResponses++;
                }
                await client.query('INSERT INTO private.employee_weekly_checkins(user_id,team_id,week_start,response_id) VALUES($1,$2,$3,$4)',
                    [subjects.get(entry.subject), team, entry.week, entry.responseId]);
            }
            for (const definition of Object.values(before.functions)) await client.query(definition);
        }
        const finalized = await client.query(`UPDATE wellbeing.team_weeks SET finalized_at=CURRENT_TIMESTAMP
            WHERE finalized_at IS NULL AND week_start >= $1::date-56 AND week_start < $1::date`, [actual.week]);
        await client.query('SET CONSTRAINTS ALL IMMEDIATE');
        const insights = await verifyInsights(client);
        const sessions = await refreshSessions(client, before, actual.week);
        verifyPreserved(before, await captureSnapshot(client));
        await client.query(apply ? 'COMMIT' : 'ROLLBACK'); begun = false;
        return { applied: apply, backup, anchor: actual.week, newEmployees, newResponses, newCohorts,
            finalizedCohorts: finalized.rowCount, ...insights, ...sessions, originalsPreserved: true, functionsUnchanged: true };
    } catch (error) { if (begun) await client.query('ROLLBACK'); throw error; }
    finally { client.release(); }
}

async function refreshSessions(db, before, week) {
    const providers = ['Dr. Maria Barros', 'Dr. Rui Matos'].map((name) => {
        const matches = before.tables['operations.psychologists'].filter((p) => p.display_name === name);
        assert.equal(matches.length, 1, `Missing fictional provider ${name}`); return matches[0].psychologist_id;
    });
    let newSlots = 0, newBookings = 0;
    for (const [provider, offset, time, format] of [[0,1,'10:00','online'],[0,1,'11:00','online'],
        [0,3,'14:00','in_person'],[1,4,'09:00','online'],[1,4,'10:00','online'],
        [1,7,'15:00','in_person'],[0,8,'09:00','online'],[1,10,'09:00','in_person']]) {
        const online = format === 'online';
        const result = await db.query(`INSERT INTO operations.psychologist_slots(psychologist_id,starts_at,ends_at,format,location,video_url)
            SELECT $1, instant, instant+interval '50 minutes',$4,$5,$6 FROM
                (SELECT (($2::date+$3::integer)+$7::time) AT TIME ZONE 'Europe/Lisbon' AS instant) s
            WHERE instant>clock_timestamp() ON CONFLICT(psychologist_id,starts_at) DO NOTHING RETURNING slot_id`,
        [providers[provider], week, offset, format, online ? null : `Private consultation room ${provider ? 'B' : 'A'}`,
            online ? `https://sessions.example.invalid/demo-refresh-${week}-${provider}-${offset}-${time.replace(':','')}` : null, time]);
        newSlots += result.rowCount;
    }
    const employee = before.tables['identity.users'].find((u) => u.sso_issuer === 'https://sso.example.invalid' && u.sso_subject === 'employee-05');
    assert(employee?.role === 'employee' && employee.is_active, 'Missing presentation Employee');
    const service = createEmployeeAppointments(() => db);
    // Preserve all past/cancelled records. Add a new fictional reminder only if
    // this presentation Employee has no future booking; never move an old one.
    if (!(await service.upcoming(employee.user_id)).length) {
        const slot = (await service.sessions()).find((s) => s.format === 'Online');
        assert(slot, 'No available future synthetic appointment');
        newBookings = (await db.query('INSERT INTO private.psychologist_bookings(user_id,slot_id) VALUES($1,$2)', [employee.user_id, slot.id])).rowCount;
    }
    const available = await service.sessions();
    assert(available.length >= 2 && new Set(available.map((s) => s.format)).size === 2, 'Demo needs online and in-person availability');
    const all = (await db.query(`SELECT s.starts_at,s.ends_at,s.format,p.display_name FROM operations.psychologist_slots s
        LEFT JOIN operations.psychologists p USING(psychologist_id)`)).rows;
    assert(all.every((s) => Number.isFinite(new Date(s.starts_at).getTime()) && new Date(s.ends_at)>new Date(s.starts_at)
        && ['online','in_person'].includes(s.format) && s.display_name?.trim()), 'Incomplete persisted session');
    const bookings = await service.bookings(employee.user_id), reminders = await service.upcoming(employee.user_id);
    assert(reminders.every((r) => bookings.some((b) => b.id === r.id && b.startsAt === r.startsAt && b.format === r.format)), 'Reminder and booking timestamps differ');
    return { newSlots, newBookings, validSessionRecords: all.length, availableSessions: available.length,
        sessionDates: [...new Set(available.map((s) => s.startsAt.slice(0,10)))], reminderConsistent: true };
}

module.exports = { refreshDemo, validateTarget, verifyPreserved, verifyInsights };
if (require.main === module) {
    let pool;
    (async () => {
        try {
            require('../server/config');
            const args = process.argv.slice(2);
            if (args.length !== 3 || !['--apply','--dry-run'].includes(args[0]) || args[1] !== '--demo-database')
                throw fail('Use --dry-run or --apply followed by --demo-database DB_NAME. No reset or startup seeding.');
            validateTarget(args[2]);
            pool = require('../server/db').pool;
            console.log(JSON.stringify(await refreshDemo(pool, { apply: args[0] === '--apply', database: args[2] }), null, 2));
        } catch (error) {
            console.error(error.code === 'DEMO_PRECONDITION' || error.code === 'ERR_ASSERTION'
                ? error.message : 'Demo refresh failed and was rolled back. Inspect configuration, schema and maintenance privileges.');
            process.exitCode = 1;
        } finally { if (pool) await pool.end(); }
    })();
}
