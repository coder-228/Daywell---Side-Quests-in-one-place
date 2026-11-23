from datetime import date, datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

Priority = Literal["High", "Medium", "Low"]
Category = Literal["Job", "Project", "Personal", "Learning"]


class Step(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    done: bool = False


def _clean_title(value: str) -> str:
    value = (value or "").strip()
    if not value:
        raise ValueError("Title cannot be empty")
    return value


class TaskCreate(BaseModel):
    title: str = Field(max_length=200)
    category: Category = "Personal"
    priority: Priority = "Medium"
    description: Optional[str] = None
    due_date: Optional[date] = None
    steps: List[Step] = Field(default_factory=list)

    _strip = field_validator("title")(_clean_title)


class TaskUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    category: Optional[Category] = None
    priority: Optional[Priority] = None
    description: Optional[str] = None
    completed: Optional[bool] = None
    due_date: Optional[date] = None
    steps: Optional[List[Step]] = None

    @field_validator("title")
    @classmethod
    def _title(cls, value):
        return None if value is None else _clean_title(value)


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    category: Optional[str] = None
    priority: Optional[str] = None
    description: Optional[str] = None
    completed: bool = False
    due_date: Optional[date] = None
    status: str = "pending"  # pending | completed | overdue
    created_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    steps: List[Step] = Field(default_factory=list)
    source_account: Optional[str] = None
    source_message_id: Optional[str] = None

    @field_validator("steps", mode="before")
    @classmethod
    def _steps_none(cls, value):
        return value or []


class BreakdownOut(BaseModel):
    task: TaskOut
    source: str  # "ollama" | "rules"


class InboxItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    account_id: int
    account_email: Optional[str] = None
    sender: Optional[str] = None
    subject: Optional[str] = None
    snippet: Optional[str] = None
    received_at: Optional[datetime] = None
    is_actionable: bool
    kind: str
    title: Optional[str] = None
    category: Optional[str] = None
    priority: Optional[str] = None
    due_date: Optional[date] = None
    confidence: float = 0.0
    reason: Optional[str] = None
    analysed_by: Optional[str] = None
    status: str
    is_duplicate: bool = False
    duplicate_of_task_id: Optional[int] = None
    duplicate_of_item_id: Optional[int] = None
    task_id: Optional[int] = None


class InboxAccept(BaseModel):
    """Optional edits the user made while reviewing an item."""

    title: Optional[str] = Field(default=None, max_length=200)
    category: Optional[Category] = None
    priority: Optional[Priority] = None
    description: Optional[str] = None
    due_date: Optional[date] = None


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    connected_at: Optional[datetime] = None
    last_scanned_at: Optional[datetime] = None
    last_error: Optional[str] = None
