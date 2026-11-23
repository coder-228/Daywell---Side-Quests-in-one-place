from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from backend.app import config, models
from backend.app.database import get_db
from backend.app.services import auth, google_oauth

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _back(**params) -> RedirectResponse:
    return RedirectResponse(f"{config.FRONTEND_URL}?{urlencode(params)}" if params else config.FRONTEND_URL)


@router.get("/login")
def login(request: Request):
    """Starts Google sign-in (the browser is redirected to Google)."""
    try:
        url = auth.begin(request, "login", config.LOGIN_SCOPES, config.GOOGLE_LOGIN_REDIRECT_URI,
                         prompt="select_account")
    except google_oauth.OAuthNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return RedirectResponse(url)


@router.get("/callback")
def callback(request: Request, state: str = "", code: str = "", error: str = "", db: Session = Depends(get_db)):
    if error or not code:
        return _back(login="error", message=error or "cancelled")
    try:
        creds = auth.complete(request, "login", config.LOGIN_SCOPES, config.GOOGLE_LOGIN_REDIRECT_URI, state, code)
        user = auth.sign_in(db, auth.verify_google_identity(creds))
    except auth.LoginDenied as exc:
        return _back(login="denied", message=str(exc))
    except Exception as exc:  # noqa: BLE001
        return _back(login="error", message=str(exc)[:200])
    request.session.clear()  # fresh session after login
    request.session["user_id"] = user.id
    return _back()


@router.get("/me")
def me(user: models.User = Depends(auth.current_user)):
    return {"id": user.id, "email": user.email, "name": user.name, "picture": user.picture}


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return {"message": "Signed out"}
