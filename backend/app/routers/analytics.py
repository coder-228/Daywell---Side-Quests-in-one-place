from collections import Counter
from datetime import date, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app import models
from backend.app.database import get_db
from backend.app.services import auth

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/summary")
def summary(db: Session = Depends(get_db), user: models.User = Depends(auth.current_user)):
    tasks = db.query(models.Task).filter(models.Task.user_id == user.id).all()
    today = date.today()
    total = len(tasks)
    completed = [t for t in tasks if t.completed]
    open_tasks = [t for t in tasks if not t.completed]

    by_category = {}
    for t in tasks:
        row = by_category.setdefault(t.category or "Personal", {"category": t.category or "Personal",
                                                                "total": 0, "completed": 0})
        row["total"] += 1
        row["completed"] += 1 if t.completed else 0

    done_per_day = Counter(t.completed_at.date() for t in completed if t.completed_at)
    last_7 = [{"date": (today - timedelta(days=i)).isoformat(),
               "completed": done_per_day.get(today - timedelta(days=i), 0)} for i in range(6, -1, -1)]

    inbox_pending = db.query(models.InboxItem).filter(
        models.InboxItem.user_id == user.id, models.InboxItem.status == "pending", models.InboxItem.is_actionable.is_(True)).count()

    return {
        "total": total,
        "completed": len(completed),
        "pending": len(open_tasks),
        "overdue": sum(1 for t in open_tasks if t.due_date and t.due_date < today),
        "due_today": sum(1 for t in open_tasks if t.due_date == today),
        "due_this_week": sum(1 for t in open_tasks if t.due_date and 0 <= (t.due_date - today).days <= 7),
        "completion_rate": round(len(completed) / total * 100) if total else 0,
        "by_category": sorted(by_category.values(), key=lambda r: r["category"]),
        "completed_last_7_days": last_7,
        "inbox_pending": inbox_pending,
        "upcoming": [{"id": t.id, "title": t.title, "due_date": t.due_date.isoformat(), "priority": t.priority}
                     for t in sorted((t for t in open_tasks if t.due_date), key=lambda t: t.due_date)[:5]],
    }
