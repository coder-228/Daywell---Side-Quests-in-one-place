"""Background worker that runs queued Gmail scans.

Jobs live in the `scan_jobs` table, so a restart (or a free host going to sleep) doesn't lose them:
a job that stops sending heartbeats is put back in the queue and resumed. Claiming a job is an atomic
UPDATE, so running several app instances is safe."""
import logging
import threading
from datetime import datetime, timedelta

from backend.app import config, models
from backend.app.database import SessionLocal
from backend.app.services import gmail

log = logging.getLogger("daywell.worker")


def requeue_stale(db) -> int:
    """Running jobs with no recent heartbeat were interrupted: retry them, or fail after too many attempts."""
    cutoff = datetime.now() - timedelta(seconds=config.JOB_STALE_SECONDS)
    stale = db.query(models.ScanJob).filter(
        models.ScanJob.status == "running",
        (models.ScanJob.heartbeat_at.is_(None)) | (models.ScanJob.heartbeat_at < cutoff)).all()
    for job in stale:
        if (job.attempts or 0) >= config.JOB_MAX_ATTEMPTS:
            job.status, job.finished_at = "failed", datetime.now()
            job.errors = [*(job.errors or []), "Scan was interrupted too many times."]
        else:
            job.status = "queued"
    db.commit()
    return len(stale)


def claim_next(db):
    """Atomically move the oldest queued job to running. Returns its id, or None."""
    candidate = db.query(models.ScanJob.id).filter_by(status="queued").order_by(models.ScanJob.id).first()
    if candidate is None:
        return None
    now = datetime.now()
    claimed = db.query(models.ScanJob).filter(
        models.ScanJob.id == candidate[0], models.ScanJob.status == "queued").update(
        {"status": "running", "started_at": now, "heartbeat_at": now,
         "attempts": models.ScanJob.attempts + 1}, synchronize_session=False)
    db.commit()
    return candidate[0] if claimed == 1 else None


def purge_old(db, days: int = 14) -> None:
    cutoff = datetime.now() - timedelta(days=days)
    db.query(models.ScanJob).filter(models.ScanJob.status.in_(("done", "failed")),
                                    models.ScanJob.finished_at < cutoff).delete(synchronize_session=False)
    db.commit()


def run_pending_once() -> bool:
    """Process at most one job. Returns True if a job ran."""
    db = SessionLocal()
    try:
        requeue_stale(db)
        job_id = claim_next(db)
        if job_id is None:
            return False
        job = db.get(models.ScanJob, job_id)
        log.info("Running scan job %s (attempt %s)", job.id, job.attempts)
        gmail.process_job(db, job)
        return True
    finally:
        db.close()


_stop = threading.Event()
_thread: threading.Thread | None = None


def _loop() -> None:
    while not _stop.is_set():
        try:
            ran = run_pending_once()
        except Exception:  # noqa: BLE001 - the worker must never die
            log.exception("Worker iteration failed")
            ran = False
        if not ran:
            _stop.wait(config.WORKER_POLL_SECONDS)


def start() -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    db = SessionLocal()
    try:
        purge_old(db)
    finally:
        db.close()
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="daywell-scan-worker", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
    if _thread:
        _thread.join(timeout=5)
