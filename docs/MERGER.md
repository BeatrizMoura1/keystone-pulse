# TeamPulse + Keystone: the merger

TeamPulse (privacy-first employee wellbeing) and Keystone (secure, cited answers from company documents) become one
product. Scope and user stories: [SPEC.md section 11](../SPEC.md#11-assignment-3-merger-with-keystone).

## 1. Why these two products

- TeamPulse can tell a manager that the Platform team's Workload Balance fell, but not what to do about it, and it
  can tell an employee that activities exist, but not which one fits their week.
- Keystone can answer from company documents and knows which questions it could not answer, but it has no idea how
  people are doing, and its admin side does not know which missing documents matter.

Merged, one assistant answers every role from the documents that role may read **and** from the wellbeing data that
role may already see:

| Role | Before | After the merger |
| --- | --- | --- |
| Employee | Browses a list of activities | Asks in plain words; gets activities described for their question, with Register, and the confidential sessions when they need personal support |
| Manager | Sees a falling score | Asks "what should we do?"; gets actions grounded in the team's released results and the company playbook, existing or new, and saves one in the existing Action Plans |
| HR | Sees department results | Asks which activities to run; gets existing ones to reuse and new ones drafted from the programme guide, linked to the released insight |
| Knowledge admin | (Keystone admin) | Same documents, ratings and unanswered questions, now with department and team audiences and without names |

Both competitive advantages survive: TeamPulse's minimum-response privacy, and Keystone's "cite or say No answer
found" honesty with its admin feedback loop.

## 2. Architecture

```text
Browser ── same-origin JSON ──► TeamPulse (Node/Express, Render)
                                  │  session, Demo Access, role re-read from PostgreSQL
                                  │  builds the role's released context (privacy gate)
                                  └── REST /api/v1 + Bearer key ──► Keystone (Python/FastAPI, Render)
                                                                      │  documents filtered in SQL
                                                                      └──► Gemini
        both services ──► one Neon PostgreSQL database
                          identity, wellbeing, private, operations (TeamPulse) + knowledge (Keystone)
```

Gate before generate, at three points:

1. **TeamPulse** builds the context only from DTOs its existing modules already release to that role
   (`server/assistant-context.js`): reporting suppression, the Manager's own teams, the Employee's eligible
   activities. Fields are copied one by one; responses, comments, ownership links, attendees and bookings cannot
   pass.
2. **Keystone** re-reads the account and role from the shared `identity.users`, rejects a context for another role,
   rejects unknown context fields, and selects documents in SQL by audience (`keystone/app/documents.py`).
3. **After the LLM**, sources not in the prompt are dropped, an uncited reply becomes "No answer found.", and
   suggestions that name anything outside the user's own context are dropped (`keystone/app/suggestions.py`).

## 3. Data model

One database, five schemas. TeamPulse's 15 tables are unchanged except one constraint; Keystone's tables moved into
the new `knowledge` schema and now point to TeamPulse's identity instead of their own users.

| Change | Where | Why |
| --- | --- | --- |
| Role `knowledge_admin` added to `identity.users` (no team) | `db/schema.sql`, migration `db/migrations/20261212_knowledge_admin_role.sql` | Keystone's admin becomes a TeamPulse role, entered through Demo Access |
| Keystone `users`, `sessions`, `projects`, `user_projects` removed | — | One identity and one login: TeamPulse's |
| `knowledge.documents.department_id` / `team_id` (at most one; both empty = everyone) | `keystone/db/schema.sql` | Document access follows TeamPulse's departments and teams instead of Keystone's projects |
| `knowledge.conversations.user_id` → `identity.users` (UUID) | same | Chats belong to TeamPulse accounts |
| `knowledge.messages.data_sources` (text[]), `suggestions` (jsonb array) | same | An answer can cite TeamPulse data sections and carry validated suggestions |
| `knowledge.ratings.asker_role`, `cited_documents`; `question`/`answer` empty for Manager and HR (CHECK) | same | Manager/HR answers contain team or department results, which the Knowledge admin may not see |

The demo has six wellbeing documents only: the Wellbeing Support Guide, the Manager Team Wellbeing Playbook and the HR
Wellbeing Programme Guide (everyone); the Platform Team Working Agreement (Platform team); the Product Team Launch
Recovery Plan (Product team, confidential); and the Engineering On-call Rest and Recovery Guide (Engineering
department). Keystone's Assignment 2 documents (engineering projects, IT and quality policies) were removed. Who sees what:

| Account | Everyone | Engineering dept. | Platform team | Product team |
| --- | --- | --- | --- | --- |
| Beatriz Sousa (Employee, Platform) | ✓ | ✓ | ✓ | — |
| Employee in Product | ✓ | ✓ | — | ✓ |
| Employee in Customer Support | ✓ | — | — | — |
| Mara Duarte (Manager of Platform) | ✓ | ✓ | ✓ | — |
| Marta Pinto (HR) | ✓ | — | — | — |
| Rui Carvalho (Knowledge admin) | ✓ | ✓ | ✓ | ✓ |

## 4. REST API between the services (v1)

The full contract, with example requests and responses that both test suites read, is
[`contracts/keystone-api-v1.json`](../contracts/keystone-api-v1.json).

- **Base path** `/api/v1`, versioned in the path. A breaking change becomes `/api/v2`; `GET /api/v1/health` reports
  the version.
- **Authentication**: `Authorization: Bearer <KEYSTONE_SERVICE_KEY>` (shared secret, ≥ 32 random characters,
  compared in constant time) and `X-Keystone-User: <uuid>` from TeamPulse's server session. An empty key on
  Keystone refuses every call. Keystone re-reads the account and role from the database on every request.
- **Endpoints**: `POST /ask`; `GET /conversations`, `GET|DELETE /conversations/{id}`; `GET /documents/{id}`;
  `POST /ratings`; `GET|POST /admin/documents`, `DELETE /admin/documents/{id}`; `GET /admin/ratings`;
  `GET /admin/unanswered`.
- **Formats**: JSON in snake_case. `POST /ask` takes `{question, conversation_id, context}` where `context` is a
  discriminated union on `role`; unknown fields are rejected (422). Uploads are base64 in JSON (≤ 5 MB).

Errors and what the browser sees (TeamPulse maps them; Keystone's internal details never reach the browser):

| Keystone | Browser message |
| --- | --- |
| 429 (Gemini rate limit after retries) | "Keystone is busy, please try again in a minute." |
| 502 (Gemini failed) | "The AI service failed, please try again." |
| 404 | "Not found" |
| 400 on upload | Keystone's upload message, e.g. "Unsupported file type '.png'. Use .txt, .md or .pdf." |
| 401/403/5xx, unreachable | "Keystone is unavailable right now. The rest of TeamPulse keeps working." (503) |
| No answer within `KEYSTONE_ASK_TIMEOUT_MS` | "Keystone took too long to answer. Please try again." (504) |
| URL or key not set | "Keystone is not connected on this deployment." (503) |

## 5. Testing strategy and results

The brief names five risks of a merger. Each has its own tests; the LLM is always replaced by a fake that records
the prompt, so privacy is checked in what the model would actually receive.

| Risk | What is tested | Where |
| --- | --- | --- |
| Contracts between the two sides | Both suites read the same contract file: TeamPulse checks that the context it builds from real PostgreSQL data has exactly the contract's shape; Keystone checks it accepts every example, answers with exactly the contract's keys, returns each suggestion kind with the listed keys, and that its routes equal the contract's endpoint list | `tests/keystone-assistant.test.js`, `keystone/tests/test_contract.py` |
| Data on one side only | Unknown or inactive account → 401; a context for another role → 403; unknown context fields (e.g. a check-in comment) → 422 before any prompt; suggestions naming another team's action, an unknown activity or department are dropped; an audience pointing to a missing team is refused | `keystone/tests/test_service_auth.py`, `test_errors.py`, `test_assistant_roles.py`, `test_schema.py` |
| The other system slow or unavailable | Real HTTP server that never answers → timeout → 504 message; refused connection → 503; not configured → 503; Gemini 429/5xx/timeouts retried or not as specified; and live: Keystone stopped while TeamPulse runs | `tests/keystone-assistant.test.js`, `keystone/tests/test_errors.py`, manual run below |
| Authentication between systems | Missing, wrong, non-Bearer or empty key → 401 on every endpoint; empty configured key refuses everything; header sent by the client checked against a real server; role checks on both sides | `keystone/tests/test_service_auth.py`, `tests/keystone-assistant.test.js` |
| Regressions | TeamPulse's existing suite and Keystone's ported Assignment 2 suite, including the leak tests rewritten for teams and departments | both suites |
| Privacy of the merged data | Platform employee never gets the Product team's confidential plan; Customer Support gets no Engineering text; HR gets documents for everyone only; Manager prompt holds only their team's released values, with "unavailable" never turned into a number; no check-in comment or account id appears in any context built from the real database; Manager/HR ratings and unanswered questions keep no text (also a database CHECK) | `keystone/tests/test_permissions.py`, `test_assistant_roles.py`, `test_admin_*.py`, `tests/keystone-assistant.test.js` |

Results, 12 December 2026, local PostgreSQL 17:

| Suite | Result |
| --- | --- |
| Keystone (pytest) | 139 passed, 0 failed |
| TeamPulse (`TEAMPULSE_TEST_POSTGRES=1 npm test`) | 272 tests: 271 passed, 1 failed. The failure is pre-existing and unrelated: `hr-activities.test.js` uses an activity dated 11 December 2026, now in the past. It failed identically before any merger change (baseline 254: 253 passed, 1 failed). |
| Browser, all four roles at 1280 px and 360 px (Playwright, real Gemini) | 79 of 80 on the last clean run, after the wellbeing-only documents; the failed check was one Employee answer in which Gemini suggested no activity (five repeats of the same question through the API all suggested one). Later runs also hit the free-tier rate limit (shown to the user as "Keystone is busy") and one malformed Gemini reply (safely shown as "No answer found."). |

A browser run with a fake Keystone that always answers 429 found a bug: a failed **first** question of a chat showed the empty-chat introduction instead of the busy message and Retry. It is fixed and covered by `tests/assistant-ui.test.js`, which fails if the bug returns.

Verifying the tests themselves: with the department/team filter deliberately broken, 7 of the 10 permission
tests failed, and all passed again once it was restored. Every figure Gemini quoted in a live Manager and HR answer
(Platform Workload Balance 2.6, −2.6; Workload theme 58%; Engineering 3.1, −1.7; stress 6.6, +1.8) was checked
against TeamPulse's own dashboards and matched.

Live outage test: with Keystone stopped, Ask Keystone answered "Keystone is unavailable right now. The rest of
TeamPulse keeps working." while the Employee activities and the Manager overview still answered 200; after
restarting Keystone the assistant worked again without restarting TeamPulse.

## 6. Problems and decisions

| Problem | Decision |
| --- | --- |
| Two stacks (Node, Python) | Keep both as services over one database; no rewrite. The privacy logic stays in TeamPulse, the LLM logic in Keystone. |
| Keystone needed TeamPulse's aggregates without duplicating its complex suppression rules | TeamPulse sends the already-released DTOs as context; Keystone never reads wellbeing tables. |
| Keystone's admin saw who asked what | Names removed; role shown instead. Manager/HR question and answer text not kept at all. |
| An LLM proposing changes to real plans | The LLM only fills a form; the Manager or HR saves it. Suggestions are validated against the user's own context. |
| Wellbeing questions could invite diagnosis | Every role's prompt forbids diagnosis and estimating unavailable values; distress leads to the confidential sessions. |
| Shared Themes are released separately from weekly scores | The context follows TeamPulse's own rule: themes keep their separate release even when the latest week is withheld. |
| Upload through TeamPulse's 16 kB JSON limit | A 7 MB limit only on the upload route; files travel as base64 JSON, so no new upload library. |

## 7. Running it

See the README ("Keystone assistant") and DEPLOYMENT.md ("Keystone service on Render").
