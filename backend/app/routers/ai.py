from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app import models
from backend.app.database import get_db
from backend.app.services import ai, auth

router = APIRouter(prefix="/api/ai", tags=["ai"])


@router.get("/status")
def status(user: models.User = Depends(auth.current_user)):
    return ai.llm_status()


@router.get("/recommendation")
def recommendation(use_llm: bool = True, fresh: bool = False, db: Session = Depends(get_db),
                   user: models.User = Depends(auth.current_user)):
    """What to work on next, plus overdue / neglected tasks and workload."""
    tasks = db.query(models.Task).filter(models.Task.user_id == user.id).all()
    return ai.recommend(tasks, use_llm=use_llm, fresh=fresh)
