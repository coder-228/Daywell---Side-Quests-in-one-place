"""Gmail OAuth + scanning. Read-only access (gmail.readonly)."""
import base64
import json
import logging
import re
from datetime import datetime
from typing import Optional

import httpx

from backend.app import config, models
from backend.app.database import SessionLocal
from backend.app.services import ai, auth, crypto, dedupe

log = logging.getLogger("daywell.gmail")


def _read_credentials(account: models.EmailAccount) -> dict:
    return json.loads(crypto.decrypt(account.credentials_json))


def _write_credentials(account: models.EmailAccount, creds_json: str) -> None:
    account.credentials_json = crypto.encrypt(creds_json)


def authorization_url(request) -> str:
    return auth.begin(request, "gmail", config.GMAIL_SCOPES, config.GOOGLE_REDIRECT_URI,
                      access_type="offline", prompt="consent")


def finish_authorization(request, db, user, state: str, code: str) -> models.EmailAccount:
    """Exchange the code, look up the address, and store/refresh the account for this user."""
    from googleapiclient.discovery import build

    creds = auth.complete(request, "gmail", config.GMAIL_SCOPES, config.GOOGLE_REDIRECT_URI, state, code)
    service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    address = service.users().getProfile(userId="me").execute()["emailAddress"].lower()

    account = db.query(models.EmailAccount).filter_by(user_id=user.id, email=address).first()
    if account is None:
        account = models.EmailAccount(user_id=user.id, email=address, credentials_json="")
        _write_credentials(account, creds.to_json())
        db.add(account)
    else:
        try:
            previous = _read_credentials(account)
        except crypto.DecryptionError:
            previous = {}
        new = json.loads(creds.to_json())
        # Google only returns a refresh token on first consent; keep the old one otherwise.
        new["refresh_token"] = new.get("refresh_token") or previous.get("refresh_token")
        _write_credentials(account, json.dumps(new))
    account.last_error = None
    db.commit()
    db.refresh(account)
    return account


def _service_for(db, account: models.EmailAccount):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = Credentials.from_authorized_user_info(_read_credentials(account), config.GMAIL_SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        _write_credentials(account, creds.to_json())
        db.commit()
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def revoke(account: models.EmailAccount) -> None:
    """Best effort: ask Google to revoke the token when an account is disconnected."""
    try:
        data = _read_credentials(account)
        token = data.get("refresh_token") or data.get("token")
        if token:
            httpx.post("https://oauth2.googleapis.com/revoke", params={"token": token}, timeout=5.0)
    except Exception:  # noqa: BLE001 - never block disconnecting
        log.info("Token revoke failed for %s", account.email, exc_info=True)


# --------------------------------------------------------------------------- parsing

def _header(headers: list, name: str) -> str:
    for h in headers:
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def _strip_html(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def _body_text(payload: dict) -> str:
    plain, html = [], []

    def walk(part):
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if data and mime == "text/plain":
            plain.append(_decode(data))
        elif data and mime == "text/html":
            html.append(_decode(data))
        for child in part.get("parts", []) or []:
            walk(child)

    walk(payload)
    text = "\n".join(plain) or _strip_html("\n".join(html))
    return re.sub(r"\s+", " ", text).strip()[:2500]


def parse_message(msg: dict) -> dict:
    headers = msg.get("payload", {}).get("headers", [])
    received = None
    if msg.get("internalDate"):
        received = datetime.fromtimestamp(int(msg["internalDate"]) / 1000)
    return {
        "id": msg["id"], "sender": _header(headers, "From")[:255],
        "subject": _header(headers, "Subject")[:500], "snippet": msg.get("snippet", ""),
        "body": _body_text(msg.get("payload", {})), "received": received,
    }


# --------------------------------------------------------------------------- scanning

SCAN_QUERY = "newer_than:{days}d in:inbox -category:promotions -category:social -category:forums"
ACTIVE = ("queued", "running")


def enqueue_scan(db, user_id: int, account_id: Optional[int], days: int, max_results: int) -> Optional[models.ScanJob]:
    """Queue a scan. Returns None if this user already has one queued or running."""
    if db.query(models.ScanJob).filter(models.ScanJob.user_id == user_id,
                                       models.ScanJob.status.in_(ACTIVE)).first():
        return None
    job = models.ScanJob(user_id=user_id, account_id=account_id, days=days, max_results=max_results,
                         errors=[])
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def job_view(job: Optional[models.ScanJob]) -> dict:
    """The shape the frontend polls."""
    if job is None:
        return {"running": False, "scanned": 0, "total": 0, "new_items": 0, "actionable": 0,
                "errors": [], "finished_at": None, "status": "idle"}
    return {"running": job.status in ACTIVE, "status": job.status, "scanned": job.scanned or 0,
            "total": job.total or 0, "new_items": job.new_items or 0, "actionable": job.actionable or 0,
            "errors": job.errors or [],
            "finished_at": job.finished_at.isoformat(timespec="seconds") if job.finished_at else None}


def latest_job(db, user_id: int) -> Optional[models.ScanJob]:
    return (db.query(models.ScanJob).filter_by(user_id=user_id)
            .order_by(models.ScanJob.id.desc()).first())


def _beat(db, job: models.ScanJob) -> None:
    job.heartbeat_at = datetime.now()
    db.commit()


def _scan_account(db, account, job: models.ScanJob) -> None:
    uid = account.user_id
    service = _service_for(db, account)
    refs, page = [], None
    while len(refs) < job.max_results:
        resp = service.users().messages().list(
            userId="me", q=SCAN_QUERY.format(days=job.days), maxResults=min(50, job.max_results - len(refs)),
            pageToken=page).execute()
        refs += resp.get("messages", [])
        page = resp.get("nextPageToken")
        if not page:
            break

    # Already-analysed messages are skipped, which is what makes resuming an interrupted scan safe.
    seen = {row[0] for row in db.query(models.InboxItem.gmail_message_id)
            .filter_by(account_id=account.id).all()}
    refs = [r for r in refs if r["id"] not in seen]
    job.total = (job.total or 0) + len(refs)
    _beat(db, job)

    for ref in refs:
        _beat(db, job)
        try:
            full = service.users().messages().get(userId="me", id=ref["id"], format="full").execute()
            mail = parse_message(full)
            analysis = ai.classify_email(mail["subject"], mail["sender"], mail["body"], mail["received"])

            item = models.InboxItem(
                user_id=uid, account_id=account.id, gmail_message_id=mail["id"], sender=mail["sender"],
                subject=mail["subject"], snippet=mail["snippet"][:500], received_at=mail["received"],
                is_actionable=analysis["actionable"], kind=analysis["kind"], title=analysis["title"],
                category=analysis["category"], priority=analysis["priority"],
                due_date=analysis["due_date"], confidence=analysis["confidence"],
                reason=analysis["reason"], analysed_by=analysis["analysed_by"],
                status="pending" if analysis["actionable"] else "dismissed",
            )
            if analysis["actionable"]:
                open_tasks = db.query(models.Task.id, models.Task.title).filter_by(
                    user_id=uid, completed=False).all()
                item.duplicate_of_task_id = dedupe.find_duplicate(item.title, open_tasks)
                if item.duplicate_of_task_id is None:
                    others = db.query(models.InboxItem.id, models.InboxItem.title).filter(
                        models.InboxItem.user_id == uid, models.InboxItem.status == "pending",
                        models.InboxItem.is_actionable.is_(True)).all()
                    item.duplicate_of_item_id = dedupe.find_duplicate(item.title, others)
                job.actionable = (job.actionable or 0) + 1
            db.add(item)
            job.new_items = (job.new_items or 0) + 1
            job.scanned = (job.scanned or 0) + 1
            job.heartbeat_at = datetime.now()
            db.commit()  # the item and the job's progress are saved together
        except Exception:  # noqa: BLE001 - one bad email must not stop the scan
            db.rollback()
            log.exception("Could not process message %s", ref.get("id"))
            job = db.get(models.ScanJob, job.id)
            job.scanned = (job.scanned or 0) + 1
            _beat(db, job)

    account.last_scanned_at = datetime.now()
    account.last_error = None
    db.commit()


def process_job(db, job: models.ScanJob) -> None:
    """Run a claimed job to completion. Safe to call again for a job that was interrupted."""
    if (job.attempts or 0) > 1:  # resumed: recount; finished messages are skipped via `seen`
        job.scanned, job.total = 0, 0
    query = db.query(models.EmailAccount).filter(models.EmailAccount.user_id == job.user_id)
    if job.account_id:
        query = query.filter(models.EmailAccount.id == job.account_id)
    try:
        for account in query.all():
            try:
                _scan_account(db, account, job)
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                job = db.get(models.ScanJob, job.id)
                log.exception("Scan failed for %s", account.email)
                if isinstance(exc, crypto.DecryptionError):
                    message = str(exc)
                elif "invalid_grant" in str(exc):
                    message = "Sign-in expired. Reconnect this account."
                else:
                    message = str(exc)[:300]
                account = db.get(models.EmailAccount, account.id)
                account.last_error = message
                job.errors = [*(job.errors or []), f"{account.email}: {message}"]
                db.commit()
        job.status = "done"
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        job = db.get(models.ScanJob, job.id)
        job.status = "failed"
        job.errors = [*(job.errors or []), str(exc)[:300]]
    job.finished_at = datetime.now()
    db.commit()
