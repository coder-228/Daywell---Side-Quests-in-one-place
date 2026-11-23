from typing import List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.app import models
from backend.app.database import get_db
from backend.app.schemas import InboxAccept, InboxItemOut, TaskOut
from backend.app.services import auth

router = APIRouter(prefix="/api/inbox", tags=["inbox"])


def _item_or_404(db: Session, user: models.User, item_id: int) -> models.InboxItem:
    item = db.query(models.InboxItem).filter_by(id=item_id, user_id=user.id).first()
    if item is None:
        raise HTTPException(status_code=404, detail="Inbox item not found")
    return item


def _accept(db: Session, item: models.InboxItem, edits: Optional[InboxAccept] = None) -> models.Task:
    if item.status == "accepted":
        raise HTTPException(status_code=409, detail="Already added to your tasks")
    edits = edits or InboxAccept()
    task = models.Task(
        user_id=item.user_id, title=(edits.title or item.title or item.subject or "Follow up on email").strip()[:200],
        category=edits.category or item.category or "Personal",
        priority=edits.priority or item.priority or "Medium",
        description=edits.description if edits.description is not None else
        f"From {item.sender or 'unknown sender'}: {item.subject or ''}".strip(),
        due_date=edits.due_date if edits.due_date is not None else item.due_date,
        steps=[], source_account=item.account_email, source_message_id=item.gmail_message_id,
    )
    db.add(task)
    db.flush()
    item.status, item.task_id = "accepted", task.id
    return task


@router.get("", response_model=List[InboxItemOut])
def list_items(status: str = "pending", include_info: bool = False, db: Session = Depends(get_db),
               user: models.User = Depends(auth.current_user)):
    """status: pending | accepted | dismissed | all.  Informational emails are hidden unless include_info."""
    query = db.query(models.InboxItem).filter(models.InboxItem.user_id == user.id)
    if status != "all":
        query = query.filter(models.InboxItem.status == status)
    if not include_info:
        query = query.filter(models.InboxItem.is_actionable.is_(True))
    return query.order_by(models.InboxItem.received_at.desc(), models.InboxItem.id.desc()).limit(200).all()


@router.post("/{item_id}/accept", response_model=TaskOut)
def accept_item(item_id: int, edits: Optional[InboxAccept] = Body(default=None), db: Session = Depends(get_db),
                user: models.User = Depends(auth.current_user)):
    task = _accept(db, _item_or_404(db, user, item_id), edits)
    db.commit()
    db.refresh(task)
    return task


@router.post("/{item_id}/dismiss")
def dismiss_item(item_id: int, db: Session = Depends(get_db), user: models.User = Depends(auth.current_user)):
    item = _item_or_404(db, user, item_id)
    if item.status == "accepted":
        raise HTTPException(status_code=409, detail="Already added to your tasks")
    item.status = "dismissed"
    db.commit()
    return {"message": "Dismissed"}


@router.post("/accept-confident")
def accept_confident(min_confidence: float = 0.8, db: Session = Depends(get_db),
                     user: models.User = Depends(auth.current_user)):
    """Add every pending, non-duplicate item the AI is confident about. Uncertain ones stay for review."""
    items = db.query(models.InboxItem).filter(
        models.InboxItem.user_id == user.id, models.InboxItem.status == "pending", models.InboxItem.is_actionable.is_(True),
        models.InboxItem.confidence >= min_confidence,
        models.InboxItem.duplicate_of_task_id.is_(None),
        models.InboxItem.duplicate_of_item_id.is_(None)).all()
    for item in items:
        _accept(db, item)
    db.commit()
    return {"added": len(items)}
