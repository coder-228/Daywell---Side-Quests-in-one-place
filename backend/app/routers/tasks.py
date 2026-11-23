from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.app import models
from backend.app.database import get_db
from backend.app.schemas import BreakdownOut, Step, TaskCreate, TaskOut, TaskUpdate
from backend.app.services import ai, auth

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


def _get_or_404(db: Session, user: models.User, task_id: int) -> models.Task:
    task = db.query(models.Task).filter(models.Task.id == task_id, models.Task.user_id == user.id).first()
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@router.post("", response_model=TaskOut)
def create_task(task: TaskCreate, db: Session = Depends(get_db), user: models.User = Depends(auth.current_user)):
    new_task = models.Task(
        user_id=user.id, title=task.title, category=task.category, priority=task.priority,
        description=task.description, due_date=task.due_date,
        steps=[s.model_dump() for s in task.steps],
    )
    db.add(new_task)
    db.commit()
    db.refresh(new_task)
    return new_task


@router.get("", response_model=List[TaskOut])
def get_tasks(status: Optional[str] = None, category: Optional[str] = None,
              db: Session = Depends(get_db), user: models.User = Depends(auth.current_user)):
    tasks = db.query(models.Task).filter(models.Task.user_id == user.id).order_by(models.Task.id.desc()).all()
    if category:
        tasks = [t for t in tasks if t.category == category]
    if status:
        tasks = [t for t in tasks if t.status == status]
    return tasks


@router.get("/{task_id}", response_model=TaskOut)
def get_task(task_id: int, db: Session = Depends(get_db), user: models.User = Depends(auth.current_user)):
    return _get_or_404(db, user, task_id)


@router.put("/{task_id}", response_model=TaskOut)
def update_task(task_id: int, updated_data: TaskUpdate, db: Session = Depends(get_db),
                user: models.User = Depends(auth.current_user)):
    task = _get_or_404(db, user, task_id)
    fields = updated_data.model_dump(exclude_unset=True)

    if "completed" in fields and fields["completed"] is None:
        fields.pop("completed")
    if "steps" in fields:
        fields["steps"] = [s.model_dump() if isinstance(s, Step) else s for s in (updated_data.steps or [])]
    for required in ("title", "category", "priority"):
        if required in fields and fields[required] is None:
            fields.pop(required)

    if "completed" in fields and fields["completed"] != bool(task.completed):
        task.completed_at = datetime.now() if fields["completed"] else None

    for key, value in fields.items():
        setattr(task, key, value)
    db.commit()
    db.refresh(task)
    return task


@router.delete("/{task_id}")
def delete_task(task_id: int, db: Session = Depends(get_db), user: models.User = Depends(auth.current_user)):
    task = _get_or_404(db, user, task_id)
    db.delete(task)
    db.commit()
    return {"message": "Task deleted successfully"}


@router.post("/{task_id}/breakdown", response_model=BreakdownOut)
def break_down_task(task_id: int, db: Session = Depends(get_db), user: models.User = Depends(auth.current_user)):
    """Ask the AI to split a task into steps and save them on the task."""
    task = _get_or_404(db, user, task_id)
    steps, source = ai.breakdown(task)
    task.steps = [{"text": text, "done": False} for text in steps]
    db.commit()
    db.refresh(task)
    return {"task": task, "source": source}
