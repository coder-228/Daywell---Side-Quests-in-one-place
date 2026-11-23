from datetime import date, datetime

from sqlalchemy import (
    Boolean, Column, Date, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from backend.app.database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, nullable=False)
    name = Column(String(255), nullable=True)
    picture = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    last_login_at = Column(DateTime, nullable=True)


class Task(Base):
    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)
    title = Column(String(200), nullable=False)
    category = Column(String(50), default="Personal")
    priority = Column(String(20), default="Medium")
    description = Column(Text, nullable=True)
    completed = Column(Boolean, default=False)
    due_date = Column(Date, nullable=True)

    # Added in the AI / Gmail milestone
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)
    completed_at = Column(DateTime, nullable=True)
    steps = Column(JSON, nullable=True)  # [{"text": "...", "done": false}]
    source_account = Column(String(255), nullable=True)  # Gmail address the task came from
    source_message_id = Column(String(255), nullable=True)  # Gmail message id

    @property
    def status(self) -> str:
        if self.completed:
            return "completed"
        if self.due_date and self.due_date < date.today():
            return "overdue"
        return "pending"


class EmailAccount(Base):
    __tablename__ = "email_accounts"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)
    email = Column(String(255), nullable=False)
    credentials_json = Column(Text, nullable=False)  # OAuth token JSON - keep this DB private
    connected_at = Column(DateTime, default=datetime.now)
    last_scanned_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)

    items = relationship("InboxItem", back_populates="account", cascade="all, delete-orphan")

    __table_args__ = (Index("uq_email_accounts_user_email", "user_id", "email", unique=True),)


class InboxItem(Base):
    """One scanned email plus what Daywell thinks it means."""

    __tablename__ = "inbox_items"
    __table_args__ = (UniqueConstraint("account_id", "gmail_message_id", name="uq_account_message"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)
    account_id = Column(Integer, ForeignKey("email_accounts.id", ondelete="CASCADE"), nullable=False)
    gmail_message_id = Column(String(255), nullable=False)
    sender = Column(String(255), nullable=True)
    subject = Column(String(500), nullable=True)
    snippet = Column(Text, nullable=True)
    received_at = Column(DateTime, nullable=True)

    is_actionable = Column(Boolean, default=False)
    kind = Column(String(20), default="info")  # task | reminder | request | deadline | info
    title = Column(String(200), nullable=True)
    category = Column(String(50), default="Personal")
    priority = Column(String(20), default="Medium")
    due_date = Column(Date, nullable=True)
    confidence = Column(Float, default=0.0)
    reason = Column(Text, nullable=True)
    analysed_by = Column(String(20), default="rules")  # ollama | rules

    status = Column(String(20), default="pending")  # pending | accepted | dismissed
    duplicate_of_task_id = Column(Integer, nullable=True)
    duplicate_of_item_id = Column(Integer, nullable=True)
    task_id = Column(Integer, nullable=True)  # task created from this item
    created_at = Column(DateTime, default=datetime.now)

    account = relationship("EmailAccount", back_populates="items")

    @property
    def account_email(self):
        return self.account.email if self.account else None

    @property
    def is_duplicate(self) -> bool:
        return self.duplicate_of_task_id is not None or self.duplicate_of_item_id is not None
