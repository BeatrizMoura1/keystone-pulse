# Keystone knowledge service

Keystone answers questions from the company's documents, cites them, and says "No answer found." when they do not
contain the answer. Inside the merged product it is the **Ask Keystone** assistant of TeamPulse: TeamPulse calls
this service server-to-server; browsers never call it.

- Python 3.13, FastAPI, psycopg 3, Gemini. No ORM, no vector database.
- Uses the TeamPulse PostgreSQL database; owns only the `knowledge` schema (`db/schema.sql`).
- API v1 and its contract: [`../contracts/keystone-api-v1.json`](../contracts/keystone-api-v1.json); design and test
  results: [`../docs/MERGER.md`](../docs/MERGER.md).

```text
app/
  config.py        settings from environment variables (.env locally)
  db.py            PostgreSQL connection
  auth.py          service key and account lookup in identity.users
  documents.py     text extraction, audiences, permission-filtered queries, soft delete
  context.py       role context models (the contract) and the data sections put in the prompt
  suggestions.py   validation of suggested activities and actions against the user's own context
  llm.py           generate(): the single LLM entry point (Gemini), retries
  chat.py          role prompts, JSON parsing, answer_question()
  conversations.py chats, messages, unanswered questions
  ratings.py       ratings without names; no text for Manager and HR
  main.py          app, health, error handlers
  routes/chat.py   /api/v1 ask, conversations, documents, ratings
  routes/admin.py  /api/v1/admin documents, ratings, unanswered
db/schema.sql, db/reset.py   knowledge schema and sample documents
tests/                        pytest; fake LLM; disposable local database built from TeamPulse's schema and seed
sample_documents/             the 6 wellbeing sample documents (3 for everyone, 2 team-only, 1 department-only)
```

Run and test: see the repository README, section "Keystone assistant".
