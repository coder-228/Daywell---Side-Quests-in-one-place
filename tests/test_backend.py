import base64, json, os, sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DB = ROOT / "tests" / "test.db"
if DB.exists():
    DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite:///{DB}"
os.environ["OLLAMA_URL"] = "http://127.0.0.1:9"  # nothing listens here -> forces rule-based fallbacks
os.environ["SECRET_KEY"] = "test-secret"
os.environ["ALLOWED_EMAILS"] = "alice@gmail.com,bob@gmail.com"

import itsdangerous  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from backend.app.main import app  # noqa: E402
from backend.app import models  # noqa: E402
from backend.app.database import SessionLocal  # noqa: E402
from backend.app.services import auth, email_rules, dedupe  # noqa: E402

iso = lambda d: d.isoformat()
today = date.today()


def make_user(email):
    with SessionLocal() as db:
        user = db.query(models.User).filter_by(email=email).first()
        if not user:
            user = models.User(email=email, name=email.split("@")[0])
            db.add(user); db.commit(); db.refresh(user)
        return user.id


def client_for(email):
    """A TestClient carrying a real signed session cookie for this user."""
    uid = make_user(email)
    data = base64.b64encode(json.dumps({"user_id": uid}).encode("utf-8"))
    cookie = itsdangerous.TimestampSigner("test-secret").sign(data).decode()
    c = TestClient(app)
    c.cookies.set("daywell_session", cookie)
    return c


def wipe():
    with SessionLocal() as db:
        for m in (models.InboxItem, models.EmailAccount, models.Task):
            db.query(m).delete()
        db.commit()


def test_requires_login():
    with TestClient(app) as c:
        for path in ("/api/tasks", "/api/ai/recommendation", "/api/analytics/summary", "/api/inbox",
                     "/api/gmail/accounts", "/api/auth/me"):
            assert c.get(path).status_code == 401, path
        assert c.post("/api/tasks", json={"title": "x"}).status_code == 401
        assert c.get("/api/health").status_code == 200


def test_sign_in_rules_and_legacy_claim():
    with TestClient(app):
        wipe()
        db = SessionLocal()
        db.query(models.User).delete(); db.commit()
        legacy = models.Task(title="Old task", user_id=None)  # created before multi-user support
        db.add(legacy); db.commit()
        import pytest
        with pytest.raises(auth.LoginDenied):
            auth.sign_in(db, {"email": "mallory@gmail.com"})
        alice = auth.sign_in(db, {"email": "Alice@gmail.com", "name": "Alice"})
        assert alice.email == "alice@gmail.com" and db.get(models.Task, legacy.id).user_id == alice.id
        bob = auth.sign_in(db, {"email": "bob@gmail.com"})  # not first: gets no legacy data
        assert bob.id != alice.id
        db.add(models.Task(title="Orphan", user_id=None)); db.commit()
        auth.sign_in(db, {"email": "bob@gmail.com"})
        assert db.query(models.Task).filter_by(title="Orphan").one().user_id is None
        db.close()
        wipe()


def test_empty_allowlist_denies_everyone(monkeypatch):
    from backend.app import config
    monkeypatch.setattr(config, "ALLOWED_EMAILS", [])
    import pytest
    with SessionLocal() as db, pytest.raises(auth.LoginDenied):
        auth.sign_in(db, {"email": "alice@gmail.com"})
    monkeypatch.setattr(config, "ALLOWED_EMAILS", ["*"])
    with SessionLocal() as db:
        assert auth.sign_in(db, {"email": "anyone@example.com"}).email == "anyone@example.com"
        db.query(models.User).filter_by(email="anyone@example.com").delete(); db.commit()


def test_users_cannot_see_each_others_data():
    wipe()
    a, b = client_for("alice@gmail.com"), client_for("bob@gmail.com")
    assert a.get("/api/auth/me").json()["email"] == "alice@gmail.com"
    t = a.post("/api/tasks", json={"title": "Alice secret"}).json()
    assert b.get("/api/tasks").json() == []
    assert b.get(f"/api/tasks/{t['id']}").status_code == 404
    assert b.put(f"/api/tasks/{t['id']}", json={"title": "hacked"}).status_code == 404
    assert b.delete(f"/api/tasks/{t['id']}").status_code == 404
    assert b.post(f"/api/tasks/{t['id']}/breakdown").status_code == 404
    assert a.get(f"/api/tasks/{t['id']}").json()["title"] == "Alice secret"
    assert b.get("/api/analytics/summary").json()["total"] == 0
    assert "Alice secret" not in json.dumps(b.get("/api/ai/recommendation").json())

    with SessionLocal() as db:  # inbox + accounts are private too
        alice_id = db.query(models.User).filter_by(email="alice@gmail.com").one().id
        acct = models.EmailAccount(user_id=alice_id, email="a@gmail.com", credentials_json="{}")
        db.add(acct); db.flush()
        item = models.InboxItem(user_id=alice_id, account_id=acct.id, gmail_message_id="1", sender="s", subject="s",
                                is_actionable=True, kind="task", title="Alice mail", confidence=0.9)
        db.add(item); db.commit()
        item_id, acct_id = item.id, acct.id
    assert len(a.get("/api/inbox").json()) == 1
    assert b.get("/api/inbox").json() == [] and b.get("/api/gmail/accounts").json() == []
    assert b.post(f"/api/inbox/{item_id}/accept").status_code == 404
    assert b.post(f"/api/inbox/{item_id}/dismiss").status_code == 404
    assert b.post("/api/inbox/accept-confident").json() == {"added": 0}
    assert b.delete(f"/api/gmail/accounts/{acct_id}").status_code == 404
    assert b.post(f"/api/gmail/scan?account_id={acct_id}").status_code == 404
    assert b.post("/api/gmail/scan").status_code == 400  # Bob has no accounts of his own
    task = a.post(f"/api/inbox/{item_id}/accept").json()
    assert task["source_account"] == "a@gmail.com"
    assert b.get("/api/gmail/scan/status").json()["running"] is False
    wipe()


def test_logout_and_allowlist_revocation(monkeypatch):
    from backend.app import config
    c = client_for("alice@gmail.com")
    assert c.get("/api/tasks").status_code == 200
    monkeypatch.setattr(config, "ALLOWED_EMAILS", ["bob@gmail.com"])  # alice removed
    assert c.get("/api/tasks").status_code == 401
    monkeypatch.setattr(config, "ALLOWED_EMAILS", ["alice@gmail.com"])
    c2 = client_for("alice@gmail.com")
    r = c2.post("/api/auth/logout")
    assert r.status_code == 200 and "expires=Thu, 01 Jan 1970" in r.headers["set-cookie"]  # browser drops the cookie
    c2.cookies.clear()  # (the test client keeps the hand-made cookie; a browser would not)
    assert c2.get("/api/tasks").status_code == 401


def test_oauth_state_checks():
    c = client_for("alice@gmail.com")
    # callbacks without a matching state stored in the session are rejected, not crashed on
    r = TestClient(app).get("/api/auth/callback?state=x&code=y", follow_redirects=False)
    assert r.status_code in (302, 307) and "login=error" in r.headers["location"]
    r = c.get("/api/gmail/callback?state=x&code=y", follow_redirects=False)
    assert "gmail=error" in r.headers["location"]
    assert TestClient(app).get("/api/auth/login").status_code == 503  # no client_secret.json here
    assert c.get("/api/gmail/connect").status_code == 503


def test_task_crud_and_status():
    wipe()
    c = client_for("alice@gmail.com")
    r = c.post("/api/tasks", json={"title": "  Pay rent  ", "priority": "High", "category": "Personal",
                                   "due_date": iso(today - timedelta(days=2))})
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["title"] == "Pay rent" and t["status"] == "overdue" and t["steps"] == []
    assert c.post("/api/tasks", json={"title": "   "}).status_code == 422
    assert c.post("/api/tasks", json={"title": "x", "priority": "Urgent"}).status_code == 422
    r = c.put(f"/api/tasks/{t['id']}", json={"completed": True})
    assert r.json()["status"] == "completed" and r.json()["completed_at"]
    r = c.put(f"/api/tasks/{t['id']}", json={"completed": False, "title": "Pay rent now"})
    assert r.json()["completed_at"] is None and r.json()["title"] == "Pay rent now"
    assert c.put("/api/tasks/9999", json={}).status_code == 404
    assert len(c.get("/api/tasks?status=overdue").json()) == 1
    assert c.delete(f"/api/tasks/{t['id']}").status_code == 200
    assert c.get("/api/tasks").json() == []


def test_ai_fallbacks_and_analytics():
    wipe()
    c = client_for("alice@gmail.com")
    a = c.post("/api/tasks", json={"title": "Write report", "priority": "Medium",
                                   "due_date": iso(today + timedelta(days=5))}).json()
    b = c.post("/api/tasks", json={"title": "Submit form", "priority": "High",
                                   "due_date": iso(today - timedelta(days=1))}).json()
    rec = c.get("/api/ai/recommendation").json()
    assert rec["source"] == "rules" and rec["task"]["id"] == b["id"]
    assert rec["workload"]["overdue"] == 1 and "overdue" in rec["reason"]
    st = c.get("/api/ai/status").json()
    assert st["available"] is False and st["provider"] == "ollama"

    r = c.post(f"/api/tasks/{a['id']}/breakdown").json()
    assert r["source"] == "rules" and len(r["task"]["steps"]) >= 3
    steps = r["task"]["steps"]; steps[0]["done"] = True
    assert c.put(f"/api/tasks/{a['id']}", json={"steps": steps}).json()["steps"][0]["done"] is True

    c.put(f"/api/tasks/{a['id']}", json={"completed": True})
    s = c.get("/api/analytics/summary").json()
    assert s["total"] == 2 and s["completed"] == 1 and s["overdue"] == 1
    assert s["completion_rate"] == 50 and s["completed_last_7_days"][-1]["completed"] == 1
    wipe()


def test_inbox_flow():
    wipe()
    c = client_for("alice@gmail.com")
    uid = c.get("/api/auth/me").json()["id"]
    db = SessionLocal()
    acct = models.EmailAccount(user_id=uid, email="me@gmail.com", credentials_json="{}")
    db.add(acct); db.flush()
    mk = lambda mid, **kw: models.InboxItem(user_id=uid, account_id=acct.id, gmail_message_id=mid, sender="boss@x.com",
                                            subject="s", is_actionable=True, kind="task", **kw)
    db.add_all([
        mk("1", title="Send Q3 report", confidence=0.9, priority="High", due_date=today + timedelta(days=1)),
        mk("2", title="Maybe reply to Sam", confidence=0.4),
        mk("3", title="Send Q3 report", confidence=0.95, duplicate_of_item_id=1),
        models.InboxItem(user_id=uid, account_id=acct.id, gmail_message_id="4", is_actionable=False, kind="info",
                         status="dismissed", title="Newsletter"),
    ])
    db.commit(); db.close()

    items = c.get("/api/inbox").json()
    assert len(items) == 3 and all(i["account_email"] == "me@gmail.com" for i in items)
    assert any(i["is_duplicate"] for i in items)
    assert c.post("/api/inbox/accept-confident").json() == {"added": 1}  # dup + low-confidence stay
    task = c.get("/api/tasks").json()[0]
    assert task["source_account"] == "me@gmail.com" and task["title"] == "Send Q3 report"
    first = [i for i in c.get("/api/inbox?status=accepted").json()][0]["id"]
    assert c.post(f"/api/inbox/{first}/accept").status_code == 409

    r = c.post("/api/inbox/2/accept", json={"title": "Reply to Sam", "priority": "Low"})
    assert r.json()["title"] == "Reply to Sam" and r.json()["priority"] == "Low"
    assert c.post("/api/inbox/3/dismiss").status_code == 200
    assert c.get("/api/inbox").json() == []
    assert c.get("/api/analytics/summary").json()["inbox_pending"] == 0
    accts = c.get("/api/gmail/accounts").json()
    assert accts[0]["email"] == "me@gmail.com" and "credentials_json" not in accts[0]
    c.delete(f"/api/gmail/accounts/{accts[0]['id']}")
    assert c.get("/api/gmail/accounts").json() == [] and c.get("/api/tasks").json()
    assert c.post("/api/gmail/scan").status_code == 400
    wipe()


def test_two_users_can_link_the_same_gmail():
    wipe()
    with SessionLocal() as db:
        for email in ("alice@gmail.com", "bob@gmail.com"):
            uid = make_user(email)
            db.add(models.EmailAccount(user_id=uid, email="shared@gmail.com", credentials_json="{}"))
        db.commit()
        import pytest, sqlalchemy
        db.add(models.EmailAccount(user_id=make_user("bob@gmail.com"), email="shared@gmail.com", credentials_json="{}"))
        with pytest.raises(sqlalchemy.exc.IntegrityError):  # but not twice for the same user
            db.commit()
        db.rollback()
    wipe()


def test_email_rules_and_dedupe():
    base = date(2026, 11, 17)  # a Tuesday
    r = email_rules.heuristic_analysis("Re: Please submit the assignment by Friday", "prof@uni.edu", "", base)
    assert r["actionable"] and r["due_date"] == date(2026, 11, 20) and r["category"] == "Learning"
    assert r["title"] == "Please submit the assignment by Friday"
    assert not email_rules.heuristic_analysis("Weekly digest", "newsletter@site.com", "Click unsubscribe", base)["actionable"]
    assert email_rules.extract_due_date("due 2026-12-01", base) == date(2026, 12, 1)
    assert email_rules.extract_due_date("by 5 Dec", base) == date(2026, 12, 5)
    assert email_rules.extract_due_date("see you tomorrow", base) == date(2026, 11, 18)
    bad = email_rules.normalise_analysis({"actionable": True, "kind": "zzz", "category": "X", "priority": "?",
                                          "due_date": "garbage", "confidence": "9"}, "Hello")
    assert bad["kind"] == "task" and bad["category"] == "Personal" and bad["due_date"] is None and bad["confidence"] == 1.0
    assert dedupe.similar("Submit tax form", "submit the tax form!")
    assert not dedupe.similar("Submit tax form", "Book dentist")
    assert dedupe.find_duplicate("Book dentist", [(1, "Pay rent"), (2, "Book the dentist")]) == 2


def test_migration_from_previous_versions():
    import sqlalchemy as sa
    old = ROOT / "tests" / "old.db"
    if old.exists():
        old.unlink()
    eng = sa.create_engine(f"sqlite:///{old}")
    with eng.begin() as conn:  # the schema as it was before AI/Gmail/multi-user
        conn.execute(sa.text("CREATE TABLE tasks (id INTEGER PRIMARY KEY, title VARCHAR(200) NOT NULL, category VARCHAR(50), "
                             "priority VARCHAR(20), description TEXT, completed BOOLEAN, due_date DATE)"))
        conn.execute(sa.text("INSERT INTO tasks (title, category, priority, completed) VALUES ('Legacy', 'Job', 'High', 0)"))
        # the milestone-2 tables, without user_id
        conn.execute(sa.text("CREATE TABLE email_accounts (id INTEGER PRIMARY KEY, email VARCHAR(255) UNIQUE NOT NULL, "
                             "credentials_json TEXT NOT NULL, connected_at DATETIME, last_scanned_at DATETIME, last_error TEXT)"))
        conn.execute(sa.text("CREATE TABLE inbox_items (id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL, gmail_message_id VARCHAR(255) NOT NULL)"))
    from backend.app import migrate
    migrate.engine = eng
    migrate.run_migrations()
    migrate.run_migrations()  # idempotent
    insp = sa.inspect(eng)
    assert {"created_at", "steps", "source_account", "completed_at", "user_id"} <= {c["name"] for c in insp.get_columns("tasks")}
    assert "user_id" in {c["name"] for c in insp.get_columns("email_accounts")}
    assert "user_id" in {c["name"] for c in insp.get_columns("inbox_items")}
    assert "users" in insp.get_table_names()
    with eng.connect() as conn:
        assert conn.execute(sa.text("SELECT created_at FROM tasks")).scalar() is not None


def test_llm_paths(monkeypatch):
    from backend.app.services import ai
    wipe()
    c = client_for("alice@gmail.com")
    a = c.post("/api/tasks", json={"title": "A", "priority": "Low"}).json()
    b = c.post("/api/tasks", json={"title": "B", "priority": "High"}).json()
    monkeypatch.setattr(ai, "_chat_json", lambda s, u: {"task_id": a["id"], "reason": "Quick win first."})
    rec = c.get("/api/ai/recommendation").json()
    assert rec["source"] == "llm" and rec["task"]["id"] == a["id"]
    ai._recommendation_cache.clear()
    monkeypatch.setattr(ai, "_chat_json", lambda s, u: {"task_id": 99999, "reason": "x"})  # invalid id
    assert c.get("/api/ai/recommendation").json()["source"] == "rules"
    monkeypatch.setattr(ai, "_chat_json", lambda s, u: {"steps": ["Draft outline", "Write", "Edit"]})
    assert c.post(f"/api/tasks/{b['id']}/breakdown").json()["source"] == "llm"
    monkeypatch.setattr(ai, "_chat_json", lambda s, u: {"actionable": True, "kind": "deadline", "title": "File taxes",
                                                       "category": "Personal", "priority": "High",
                                                       "due_date": "2026-12-01", "confidence": 0.9, "reason": "r"})
    out = ai.classify_email("Taxes", "irs@x.com", "file by dec 1", None)
    assert out["analysed_by"] == "llm" and out["due_date"] == date(2026, 12, 1)
    wipe()


class FakeResponse:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body or {}
    def raise_for_status(self):
        import httpx
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("err", request=None, response=None)
    def json(self):
        return self._body


def test_hosted_provider(monkeypatch):
    from backend.app import config
    from backend.app.services import ai
    monkeypatch.setattr(config, "LLM_PROVIDER", "openai")
    # not configured -> graceful fallback, no crash
    monkeypatch.setattr(config, "LLM_BASE_URL", ""); monkeypatch.setattr(config, "LLM_API_KEY", ""); monkeypatch.setattr(config, "LLM_MODEL", "")
    steps, source = ai.breakdown(type("T", (), {"title": "X", "description": "", "category": "Job", "due_date": None})())
    assert source == "rules" and ai.llm_status()["available"] is False

    monkeypatch.setattr(config, "LLM_BASE_URL", "https://api.example.com/openai/v1")
    monkeypatch.setattr(config, "LLM_API_KEY", "sk-test"); monkeypatch.setattr(config, "LLM_MODEL", "small-model")
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append((url, headers, json))
        if "response_format" in json and len(calls) == 1:
            return FakeResponse(400)  # model rejects JSON mode -> we retry without it
        return FakeResponse(200, {"choices": [{"message": {"content": 'Sure! ```json\n{"steps": ["One", "Two", "Three"]}\n```'}}]})
    monkeypatch.setattr(ai.httpx, "post", fake_post)
    steps, source = ai.breakdown(type("T", (), {"title": "X", "description": "", "category": "Job", "due_date": None})())
    assert source == "llm" and steps == ["One", "Two", "Three"]
    assert calls[0][0] == "https://api.example.com/openai/v1/chat/completions"
    assert calls[0][1]["Authorization"] == "Bearer sk-test" and "response_format" not in calls[1][2]
    st = ai.llm_status()
    assert st["available"] and st["private"] is False and "api.example.com" in st["detail"] and "sk-test" not in json.dumps(st)

    monkeypatch.setattr(ai.httpx, "post", lambda *a, **k: FakeResponse(429))  # rate limited
    assert ai.breakdown(type("T", (), {"title": "X", "description": "", "category": "Job", "due_date": None})())[1] == "rules"


def test_gmail_parse():
    from backend.app.services import gmail
    enc = lambda s: base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")
    msg = {"id": "m1", "snippet": "hi", "internalDate": "1763337600000", "payload": {
        "headers": [{"name": "Subject", "value": "Hello"}, {"name": "From", "value": "A <a@b.com>"}],
        "mimeType": "multipart/alternative", "parts": [
            {"mimeType": "text/html", "body": {"data": enc("<p>html only</p>")}},
            {"mimeType": "text/plain", "body": {"data": enc("Please  review\nthis")}}]}}
    p = gmail.parse_message(msg)
    assert p["subject"] == "Hello" and p["body"] == "Please review this" and p["received"]


def test_login_redirect_and_state(monkeypatch, tmp_path):
    from urllib.parse import urlparse, parse_qs
    from backend.app import config
    secret = tmp_path / "client_secret.json"
    secret.write_text(json.dumps({"web": {"client_id": "cid.apps.googleusercontent.com", "client_secret": "s",
                                          "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                                          "token_uri": "https://oauth2.googleapis.com/token"}}))
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRETS", secret)
    with TestClient(app) as c:
        r = c.get("/api/auth/login", follow_redirects=False)
        assert r.status_code in (302, 307)
        q = parse_qs(urlparse(r.headers["location"]).query)
        assert q["client_id"] == ["cid.apps.googleusercontent.com"] and q["code_challenge_method"] == ["S256"]
        assert set(q["scope"][0].split()) >= {"openid", "https://www.googleapis.com/auth/userinfo.email"}
        assert q["redirect_uri"] == ["http://127.0.0.1:8000/api/auth/callback"] and "gmail" not in q["scope"][0]
        # wrong state is rejected even though a login was started
        bad = c.get("/api/auth/callback?state=forged&code=abc", follow_redirects=False)
        assert "login=error" in bad.headers["location"]
        # Gmail linking asks for read-only Gmail and requires being signed in
        assert c.get("/api/gmail/connect").status_code == 401
    d = client_for("alice@gmail.com")
    url = d.get("/api/gmail/connect").json()["auth_url"]
    q = parse_qs(urlparse(url).query)
    assert q["scope"] == ["https://www.googleapis.com/auth/gmail.readonly"] and q["access_type"] == ["offline"]


# ----------------------------------------------------------------------- encryption, jobs, deployment

def _set_key(monkeypatch, value):
    from backend.app import config
    monkeypatch.setattr(config, "TOKEN_ENCRYPTION_KEY", value)


def test_token_encryption(monkeypatch):
    from backend.app.services import crypto
    import pytest
    secret = json.dumps({"refresh_token": "1//super-secret", "token": "ya29.x"})

    _set_key(monkeypatch, "")
    assert crypto.encrypt(secret) == secret and not crypto.enabled()  # dev: no key, stored as-is

    _set_key(monkeypatch, "key-one")
    stored = crypto.encrypt(secret)
    assert stored.startswith("enc:v1:") and "super-secret" not in stored and crypto.decrypt(stored) == secret
    assert crypto.decrypt(secret) == secret  # tokens saved before encryption still readable

    _set_key(monkeypatch, "some-other-key")
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(stored)
    _set_key(monkeypatch, "")
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(stored)

    # rotation: new key first, old key kept for reading, then data is re-encrypted under the new key
    _set_key(monkeypatch, "key-one")
    old_data = crypto.encrypt(secret)
    _set_key(monkeypatch, "key-two,key-one")
    assert crypto.decrypt(old_data) == secret
    with SessionLocal() as db:
        wipe()
        uid = make_user("alice@gmail.com")
        db.add(models.EmailAccount(user_id=uid, email="old@gmail.com", credentials_json=old_data))
        db.add(models.EmailAccount(user_id=uid, email="plain@gmail.com", credentials_json=secret))
        db.commit()
        assert crypto.encrypt_existing(db) == 2
        assert crypto.encrypt_existing(db) == 0  # idempotent
    _set_key(monkeypatch, "key-two")  # the old key can now be retired
    with SessionLocal() as db:
        for acct in db.query(models.EmailAccount).all():
            assert crypto.decrypt(acct.credentials_json) == secret and acct.credentials_json.startswith("enc:v1:")
    wipe()


def _mail(subject, body, sender="boss@work.com", day_ms="1763337600000"):
    enc = lambda s: base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")
    return {"id": subject, "snippet": body[:40], "internalDate": day_ms, "payload": {
        "headers": [{"name": "Subject", "value": subject}, {"name": "From", "value": sender}],
        "mimeType": "text/plain", "body": {"data": enc(body)}}}


class _Exec:
    def __init__(self, v): self.v = v
    def execute(self): return self.v


class FakeGmail:
    def __init__(self, mails): self.mails = {m["id"]: m for m in mails}
    def users(self): return self
    def messages(self): return self
    def list(self, **kw): return _Exec({"messages": [{"id": k} for k in self.mails]})
    def get(self, userId, id, format): return _Exec(self.mails[id])


def _setup_scan(monkeypatch, mails, key="scan-key"):
    from backend.app.services import gmail
    _set_key(monkeypatch, key)
    wipe()
    with SessionLocal() as db:
        db.query(models.ScanJob).delete(); db.commit()
    c = client_for("alice@gmail.com")
    uid = c.get("/api/auth/me").json()["id"]
    with SessionLocal() as db:
        acct = models.EmailAccount(user_id=uid, email="me@gmail.com", credentials_json="")
        gmail._write_credentials(acct, json.dumps({"token": "t"}))
        db.add(acct); db.commit()
    fake = FakeGmail(mails)
    monkeypatch.setattr(gmail, "_service_for", lambda db, account: fake)
    return c, uid


def test_scan_job_lifecycle(monkeypatch):
    from backend.app.services import scan_worker
    c, uid = _setup_scan(monkeypatch, [
        _mail("Please submit the report by Friday", "Hi, please submit the report by Friday. Thanks"),
        _mail("Weekly digest", "Top stories. Click unsubscribe to stop.", sender="newsletter@site.com")])
    assert c.get("/api/gmail/scan/status").json()["status"] == "idle"
    assert c.post("/api/gmail/scan").json() == {"status": "queued"}
    assert c.post("/api/gmail/scan").status_code == 409  # one active scan per user
    st = c.get("/api/gmail/scan/status").json()
    assert st["running"] is True and st["status"] == "queued"

    assert scan_worker.run_pending_once() is True and scan_worker.run_pending_once() is False
    st = c.get("/api/gmail/scan/status").json()
    assert st["running"] is False and st["status"] == "done" and st["finished_at"]
    assert (st["total"], st["scanned"], st["new_items"], st["actionable"]) == (2, 2, 2, 1) and st["errors"] == []
    items = c.get("/api/inbox").json()
    assert len(items) == 1 and "report" in items[0]["title"].lower()

    # scanning again analyses nothing twice
    c.post("/api/gmail/scan"); scan_worker.run_pending_once()
    st = c.get("/api/gmail/scan/status").json()
    assert (st["total"], st["new_items"]) == (0, 0) and len(c.get("/api/inbox?status=all&include_info=true").json()) == 2
    wipe()


def test_interrupted_scan_resumes(monkeypatch):
    from datetime import datetime
    from backend.app import config
    from backend.app.services import scan_worker
    c, uid = _setup_scan(monkeypatch, [
        _mail("Reply to Sam about the invoice", "Please reply to Sam about the invoice"),
        _mail("Book the venue", "Please book the venue by tomorrow")])
    with SessionLocal() as db:
        acct = db.query(models.EmailAccount).one()
        # The previous run died after saving the first email...
        db.add(models.InboxItem(user_id=uid, account_id=acct.id, gmail_message_id="Reply to Sam about the invoice",
                                is_actionable=True, kind="task", title="Reply to Sam", status="pending"))
        db.add(models.ScanJob(user_id=uid, status="running", attempts=1, days=7, max_results=25, errors=[],
                              new_items=1, heartbeat_at=datetime.now() - timedelta(seconds=config.JOB_STALE_SECONDS + 60)))
        # ...and a healthy running job (recent heartbeat) must be left alone
        db.commit()
    assert scan_worker.run_pending_once() is True
    st = c.get("/api/gmail/scan/status").json()
    assert st["status"] == "done" and st["total"] == 1 and st["new_items"] == 2  # only the missing email was analysed
    assert len(c.get("/api/inbox").json()) == 2
    with SessionLocal() as db:
        assert db.query(models.ScanJob).one().attempts == 2
        db.query(models.ScanJob).delete()
        # too many interruptions -> give up instead of looping forever
        db.add(models.ScanJob(user_id=uid, status="running", attempts=config.JOB_MAX_ATTEMPTS, errors=[],
                              heartbeat_at=datetime.now() - timedelta(hours=1)))
        db.commit()
    assert scan_worker.run_pending_once() is False
    st = c.get("/api/gmail/scan/status").json()
    assert st["status"] == "failed" and "interrupted" in st["errors"][0]
    wipe()


def test_fresh_job_is_not_stolen(monkeypatch):
    from datetime import datetime
    from backend.app.services import scan_worker
    c, uid = _setup_scan(monkeypatch, [])
    with SessionLocal() as db:
        db.add(models.ScanJob(user_id=uid, status="running", attempts=1, errors=[], heartbeat_at=datetime.now()))
        db.commit()
    assert scan_worker.run_pending_once() is False
    assert c.get("/api/gmail/scan/status").json()["status"] == "running"
    with SessionLocal() as db:
        db.query(models.ScanJob).delete(); db.commit()
    wipe()


def test_scan_with_undecryptable_token_reports_error(monkeypatch):
    from backend.app.services import scan_worker
    c, uid = _setup_scan(monkeypatch, [])
    monkeypatch.undo()  # drop the _service_for fake: use the real credential loading
    _set_key(monkeypatch, "a-different-key")
    c.post("/api/gmail/scan")
    scan_worker.run_pending_once()
    st = c.get("/api/gmail/scan/status").json()
    assert st["status"] == "done" and "decrypted" in st["errors"][0]
    assert "decrypted" in c.get("/api/gmail/accounts").json()[0]["last_error"]
    wipe()


def test_production_safety_checks(monkeypatch):
    from backend.app import config
    from backend.app.main import _production_checks
    import pytest
    monkeypatch.setattr(config, "SESSION_HTTPS_ONLY", True)
    monkeypatch.setattr(config, "SECRET_KEY", ""); _set_key(monkeypatch, "")
    monkeypatch.setattr(config, "ALLOWED_EMAILS", [])
    with pytest.raises(RuntimeError) as err:
        _production_checks()
    assert all(name in str(err.value) for name in ("SECRET_KEY", "TOKEN_ENCRYPTION_KEY", "ALLOWED_EMAILS"))
    monkeypatch.setattr(config, "SECRET_KEY", "s"); _set_key(monkeypatch, "k")
    monkeypatch.setattr(config, "ALLOWED_EMAILS", ["a@b.com"])
    _production_checks()  # all set: fine


def test_client_secrets_from_env_and_db_url(monkeypatch, tmp_path):
    from urllib.parse import urlparse, parse_qs
    from backend.app import config
    from backend.app.database import normalise_database_url
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRETS", tmp_path / "missing.json")
    assert TestClient(app).get("/api/auth/login").status_code == 503
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRETS_JSON", "not json")
    assert TestClient(app).get("/api/auth/login").status_code == 503
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRETS_JSON", json.dumps({"web": {
        "client_id": "env-cid", "client_secret": "s", "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token"}}))
    r = TestClient(app).get("/api/auth/login", follow_redirects=False)
    assert parse_qs(urlparse(r.headers["location"]).query)["client_id"] == ["env-cid"]

    assert normalise_database_url("postgres://u:p@h/db?sslmode=require") == "postgresql+psycopg://u:p@h/db?sslmode=require"
    assert normalise_database_url("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalise_database_url("postgresql+psycopg://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalise_database_url("sqlite:///x.db") == "sqlite:///x.db"
