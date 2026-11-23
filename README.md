# Daywell

Frontend: `frontend/` (plain HTML/CSS/JS). Backend: `backend/` (FastAPI + SQLAlchemy + PostgreSQL).

## Run it
```bash
pip install -r requirements.txt
cp .env.example .env              # set DB_PASSWORD
uvicorn backend.app.main:app --reload --port 8000
```
Open http://127.0.0.1:8000/app/ (Live Server on :5500 also works). Tables and the new
columns are created/added automatically on startup; your existing tasks are kept.

## Sign-in (Google, passwordless)
Only emails in `ALLOWED_EMAILS` can sign in; with it empty, nobody can. Each person has their own
tasks, linked inboxes and inbox items. The first person to sign in also inherits any tasks that
existed before multi-user support. Set `SECRET_KEY` (see `.env.example`).

In Google Cloud -> Credentials -> your OAuth client, add **both** redirect URIs:
`http://127.0.0.1:8000/api/auth/callback` (sign-in) and `http://127.0.0.1:8000/api/gmail/callback`
(linking Gmail). While the app is in Testing mode, add each person under *Test users*.
Sign-in uses only `openid email profile`; linking inboxes asks for read-only Gmail.

## AI model
Set `LLM_PROVIDER` in `.env`:
- `ollama` (default): runs locally and nothing leaves your machine. `ollama pull llama3.2`.
- `openai`: any OpenAI-compatible API, so you can try free tiers (Groq, OpenRouter, Gemini...) by
  changing three variables. Email text goes to that provider. Switch providers any time.
If the model is unreachable or rate-limited, Daywell falls back to simple rules and says so.

## Gmail
1. Google Cloud Console -> enable the **Gmail API**.
2. OAuth consent screen: External; add test users.
3. Credentials -> OAuth client ID -> **Web application** with the two redirect URIs above.
4. Download the JSON to `backend/client_secret.json`.
5. In Daywell: Accounts -> Connect Gmail (repeat per inbox) -> Scan now.

OAuth tokens are encrypted in the `email_accounts` table when `TOKEN_ENCRYPTION_KEY` is set (existing
tokens are encrypted on the next start). Scans run as queued jobs in the database, so a restart resumes
them instead of losing them. Never commit `.env` or `client_secret.json`.

## Deploying
See `DEPLOY.md` (Render + Neon free tiers).

## API
`/docs` lists everything: tasks CRUD, `POST /api/tasks/{id}/breakdown`, `GET /api/ai/recommendation`,
`GET /api/analytics/summary`, `/api/gmail/*`, `/api/inbox/*`.

## Tests
`python -m pytest tests -q` (uses SQLite, no Postgres or Ollama needed).
