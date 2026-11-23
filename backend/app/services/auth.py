"""Sign in with Google (OpenID Connect) and session helpers.

The OAuth `state` and PKCE verifier live in the signed session cookie, so nothing is kept in
server memory and it works with several app instances."""
import secrets
from datetime import datetime

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from backend.app import config, models
from backend.app.database import get_db
from backend.app.services import google_oauth


class LoginDenied(Exception):
    pass


# --------------------------------------------------------------------------- OAuth handshake

def begin(request: Request, purpose: str, scopes: list[str], redirect_uri: str, **extra) -> str:
    """Create the Google consent URL and remember state + PKCE verifier in the session."""
    flow = google_oauth.build_flow(scopes, redirect_uri)
    url, state = flow.authorization_url(**extra)
    request.session["oauth"] = {"purpose": purpose, "state": state, "verifier": flow.code_verifier}
    return url


def complete(request: Request, purpose: str, scopes: list[str], redirect_uri: str, state: str, code: str):
    """Validate state, exchange the code and return the credentials."""
    saved = request.session.pop("oauth", None)
    if not saved or saved.get("purpose") != purpose or not secrets.compare_digest(saved.get("state", ""), state or ""):
        raise ValueError("Unknown or expired sign-in attempt. Please try again.")
    flow = google_oauth.build_flow(scopes, redirect_uri, state=state)
    flow.code_verifier = saved["verifier"]
    flow.fetch_token(code=code)
    return flow.credentials


def verify_google_identity(credentials) -> dict:
    """Check the ID token Google issued to us and return the verified identity."""
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    info = id_token.verify_oauth2_token(credentials.id_token, google_requests.Request(), google_oauth.client_id())
    if not info.get("email_verified"):
        raise LoginDenied("Your Google email address is not verified.")
    return {"email": info["email"].lower(), "name": info.get("name"), "picture": info.get("picture")}


# --------------------------------------------------------------------------- users

def is_allowed(email: str) -> bool:
    return "*" in config.ALLOWED_EMAILS or email.lower() in config.ALLOWED_EMAILS


def _claim_legacy_data(db: Session, user: models.User) -> None:
    """Data created before multi-user support has no owner; the first person to sign in gets it."""
    db.query(models.Task).filter(models.Task.user_id.is_(None)).update({"user_id": user.id})
    db.query(models.EmailAccount).filter(models.EmailAccount.user_id.is_(None)).update({"user_id": user.id})
    db.query(models.InboxItem).filter(models.InboxItem.user_id.is_(None)).update({"user_id": user.id})


def sign_in(db: Session, identity: dict) -> models.User:
    email = identity["email"].lower()
    if not config.ALLOWED_EMAILS:
        raise LoginDenied("Nobody is allowed to sign in yet. Add your email to ALLOWED_EMAILS in .env.")
    if not is_allowed(email):
        raise LoginDenied(f"{email} is not on this Daywell's allow-list.")
    user = db.query(models.User).filter_by(email=email).first()
    first_ever = user is None and db.query(models.User).count() == 0
    if user is None:
        user = models.User(email=email)
        db.add(user)
        db.flush()
    user.name = identity.get("name") or user.name
    user.picture = identity.get("picture") or user.picture
    user.last_login_at = datetime.now()
    if first_ever:
        _claim_legacy_data(db, user)
    db.commit()
    db.refresh(user)
    return user


def current_user(request: Request, db: Session = Depends(get_db)) -> models.User:
    """FastAPI dependency: the signed-in user, or 401."""
    user_id = request.session.get("user_id")
    user = db.get(models.User, user_id) if user_id else None
    if user is None or not is_allowed(user.email):  # removing someone from the allow-list locks them out
        request.session.clear()
        raise HTTPException(status_code=401, detail="Not signed in")
    return user
