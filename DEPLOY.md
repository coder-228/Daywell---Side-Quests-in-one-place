# Deploying Daywell (Render + Neon, free tiers)

Free-tier terms change often; check each provider's current pricing page before you start.
Daywell's startup refuses to run in production (`SESSION_HTTPS_ONLY=true`) unless `SECRET_KEY`,
`TOKEN_ENCRYPTION_KEY` and `ALLOWED_EMAILS` are set, so you can't deploy it half-secured by accident.

## 1. Database (Neon)
1. Create a project at neon.tech. Copy the **connection string** (`postgresql://...?sslmode=require`).
2. That is your `DATABASE_URL`. Daywell creates its tables on first start.

## 2. Code on GitHub
```bash
git init && git add . && git commit -m "Daywell"
# create an empty PRIVATE repo on GitHub, then:
git remote add origin https://github.com/<you>/daywell.git && git push -u origin main
```
`.gitignore` already excludes `.env`, `client_secret.json` and `venv`. Check `git status` shows none of them.

## 3. Web service (Render)
1. New + -> **Blueprint** -> pick the repo (it reads `render.yaml`).
2. Fill the prompted values: `DATABASE_URL`, `ALLOWED_EMAILS`, `LLM_API_KEY` (your Groq key) and
   `GOOGLE_CLIENT_SECRETS_JSON` (open `client_secret.json`, paste the whole content).
   Leave the three URL values empty for now; you need the service's address first.
3. Deploy. When it's live, note the address, e.g. `https://daywell-abcd.onrender.com`.
4. In the service's **Environment** tab set:
   - `FRONTEND_URL` = `https://daywell-abcd.onrender.com/app/`
   - `GOOGLE_LOGIN_REDIRECT_URI` = `https://daywell-abcd.onrender.com/api/auth/callback`
   - `GOOGLE_REDIRECT_URI` = `https://daywell-abcd.onrender.com/api/gmail/callback`
   Saving restarts the service.
5. **Copy `TOKEN_ENCRYPTION_KEY`** (shown in the Environment tab) into a password manager.

## 4. Google Cloud
Credentials -> your OAuth client -> Authorised redirect URIs: add the two `https://` URIs from step 3.4
(keep the local ones if you still develop locally). Test users stay on the consent screen while the app is
in Testing mode.

## 5. Check it
Open `https://daywell-abcd.onrender.com/`, sign in, connect Gmail, press Scan now.

## Things to know
- Free web services sleep after a period without traffic, and the first request afterwards is slow. A scan
  interrupted by sleep is resumed automatically when the service wakes up.
- Stored Gmail tokens are encrypted. To rotate the key, set `TOKEN_ENCRYPTION_KEY="new-key,old-key"`,
  restart once (data is re-encrypted), then remove the old key.
- Adding a person: put their email in `ALLOWED_EMAILS` (and as a Google test user), then restart.
- Everything you analyse with Groq is sent to Groq. Review their data policy.
