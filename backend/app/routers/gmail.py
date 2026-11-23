from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from backend.app import config, models
from backend.app.database import get_db
from backend.app.schemas import AccountOut
from backend.app.services import auth, gmail, google_oauth

router = APIRouter(prefix="/api/gmail", tags=["gmail"])


def _back(**params) -> RedirectResponse:
    return RedirectResponse(f"{config.FRONTEND_URL}?{urlencode(params)}")


@router.get("/connect")
def connect(request: Request, user: models.User = Depends(auth.current_user)):
    """Returns the Google consent URL; the frontend sends the browser there."""
    try:
        return {"auth_url": gmail.authorization_url(request)}
    except google_oauth.OAuthNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.get("/callback")
def callback(request: Request, state: str = "", code: str = "", error: str = "",
             db: Session = Depends(get_db), user: models.User = Depends(auth.current_user)):
    """Google redirects here after consent, then we send the browser back to the dashboard."""
    if error or not code:
        request.session.pop("oauth", None)
        return _back(gmail="error", message=error or "cancelled")
    try:
        account = gmail.finish_authorization(request, db, user, state, code)
    except Exception as exc:  # noqa: BLE001
        return _back(gmail="error", message=str(exc)[:200])
    return _back(gmail="connected", email=account.email)


def _own_account(db: Session, user: models.User, account_id: int) -> models.EmailAccount:
    account = db.query(models.EmailAccount).filter_by(id=account_id, user_id=user.id).first()
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return account


@router.get("/accounts", response_model=list[AccountOut])
def list_accounts(db: Session = Depends(get_db), user: models.User = Depends(auth.current_user)):
    return db.query(models.EmailAccount).filter_by(user_id=user.id).order_by(models.EmailAccount.id).all()


@router.delete("/accounts/{account_id}")
def disconnect(account_id: int, db: Session = Depends(get_db), user: models.User = Depends(auth.current_user)):
    account = _own_account(db, user, account_id)
    gmail.revoke(account)
    db.delete(account)  # also removes its inbox items; tasks already created are kept
    db.commit()
    return {"message": "Account disconnected"}


@router.post("/scan")
def scan(account_id: int | None = None, days: int = Query(7, ge=1, le=60),
         max_results: int = Query(25, ge=1, le=100), db: Session = Depends(get_db),
         user: models.User = Depends(auth.current_user)):
    if account_id is not None:
        _own_account(db, user, account_id)
    if db.query(models.EmailAccount).filter_by(user_id=user.id).count() == 0:
        raise HTTPException(status_code=400, detail="Connect a Gmail account first.")
    if gmail.enqueue_scan(db, user.id, account_id, days, max_results) is None:
        raise HTTPException(status_code=409, detail="A scan is already running.")
    return {"status": "queued"}


@router.get("/scan/status")
def scan_status(db: Session = Depends(get_db), user: models.User = Depends(auth.current_user)):
    return gmail.job_view(gmail.latest_job(db, user.id))
