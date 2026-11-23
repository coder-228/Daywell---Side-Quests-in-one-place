"""Rule-based email analysis (the fallback when no local model is available) and shared
normalisation of model output."""
import re
from datetime import date, timedelta
from typing import Optional

CATEGORIES = {"Job", "Project", "Personal", "Learning"}
PRIORITIES = {"High", "Medium", "Low"}
KINDS = {"task", "reminder", "request", "deadline", "info"}

_ACTION = re.compile(
    r"\b(please|kindly|could you|can you|would you|need you to|need to|action required|"
    r"action needed|deadline|due|reminder|submit|reply|respond|review|sign|approve|rsvp|"
    r"confirm|schedule|follow[- ]up|pending|complete|finish|send us|let us know|asap|urgent)\b",
    re.I,
)
_NOISE_SENDER = re.compile(r"(no[-_.]?reply|do[-_.]?not[-_.]?reply|newsletter|notifications?@|mailer-daemon)", re.I)
_NOISE_BODY = re.compile(r"\b(unsubscribe|view in browser|your receipt|order confirmation|"
                         r"verification code|one-time password|otp)\b", re.I)
_URGENT = re.compile(r"\b(urgent|asap|immediately|action required|final notice|today|eod|tonight)\b", re.I)

_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}

_CATEGORY_HINTS = [
    ("Learning", r"\b(assignment|exam|course|lecture|class|quiz|syllabus|tutorial|certification|capstone)\b"),
    ("Job", r"\b(interview|offer letter|recruit|hiring|client|invoice|meeting|manager|payroll|candidate)\b"),
    ("Project", r"\b(project|repo|repository|pull request|\bPR\b|release|sprint|deploy|milestone|issue)\b"),
]


def extract_due_date(text: str, base: date) -> Optional[date]:
    low = text.lower()
    m = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", low)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?(?:,?\s+(20\d{2}))?", low)
    if m:
        year = int(m[3]) if m[3] else base.year
        try:
            found = date(year, _MONTHS[m[2]], int(m[1]))
            if not m[3] and found < base - timedelta(days=30):
                found = date(year + 1, found.month, found.day)
            return found
        except ValueError:
            pass
    if re.search(r"\b(by|before|due)\s+(eod|end of day|today|tonight)\b|\btoday\b", low):
        return base
    if re.search(r"\b(by|before|due|on)?\s*tomorrow\b", low):
        return base + timedelta(days=1)
    m = re.search(r"\b(?:by|before|due|on|this|next)\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", low)
    if m:
        ahead = (_WEEKDAYS.index(m[1]) - base.weekday()) % 7 or 7
        return base + timedelta(days=ahead)
    return None


def _clean_subject(subject: str) -> str:
    s = re.sub(r"^\s*((re|fwd?|fw)\s*:\s*)+", "", subject or "", flags=re.I).strip()
    return (s or "Follow up on email")[:80]


def heuristic_analysis(subject: str, sender: str, body: str, base: date) -> dict:
    text = f"{subject}\n{body or ''}"
    has_action = bool(_ACTION.search(text))
    noisy = bool(_NOISE_SENDER.search(sender or "")) or bool(_NOISE_BODY.search(text))
    due = extract_due_date(text, base)

    actionable = has_action and not (noisy and not due)
    if not actionable:
        return {"actionable": False, "kind": "info", "title": _clean_subject(subject),
                "category": "Personal", "priority": "Low", "due_date": None, "confidence": 0.5,
                "reason": "Looks informational (no request or deadline found)."}

    category = "Personal"
    for name, pattern in _CATEGORY_HINTS:
        if re.search(pattern, text, re.I):
            category = name
            break
    if _URGENT.search(text) or (due and (due - base).days <= 1):
        priority = "High"
    elif due and (due - base).days <= 7:
        priority = "Medium"
    else:
        priority = "Medium" if due else "Low"
    kind = "deadline" if due else ("reminder" if re.search(r"\breminder\b", text, re.I) else "request")
    return {"actionable": True, "kind": kind, "title": _clean_subject(subject), "category": category,
            "priority": priority, "due_date": due, "confidence": 0.4,
            "reason": "Keyword match" + (" with a date found in the email." if due else ".")}


def normalise_analysis(raw: dict, subject: str) -> dict:
    """Validate/coerce model output so bad JSON can never reach the database."""
    actionable = bool(raw.get("actionable"))
    kind = str(raw.get("kind", "info")).lower()
    if kind not in KINDS:
        kind = "task" if actionable else "info"
    if not actionable:
        kind = "info"
    category = raw.get("category") if raw.get("category") in CATEGORIES else "Personal"
    priority = raw.get("priority") if raw.get("priority") in PRIORITIES else "Medium"
    due = None
    if raw.get("due_date"):
        try:
            due = date.fromisoformat(str(raw["due_date"])[:10])
        except ValueError:
            due = None
    try:
        confidence = max(0.0, min(1.0, float(raw.get("confidence", 0.5))))
    except (TypeError, ValueError):
        confidence = 0.5
    title = str(raw.get("title") or "").strip()[:200] or _clean_subject(subject)
    return {"actionable": actionable, "kind": kind, "title": title, "category": category,
            "priority": priority, "due_date": due, "confidence": confidence,
            "reason": str(raw.get("reason") or "")[:300]}
