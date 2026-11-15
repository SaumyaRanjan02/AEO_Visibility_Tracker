"""Background worker: claims queued runs and enqueues scheduled ones.
Run in-process (AEO_RUN_WORKER=true) or standalone: python -m app.worker"""
from __future__ import annotations

import datetime as dt
import logging
import threading
import time
from typing import Optional

from sqlalchemy import select, update

from app.db import SessionFactory, init_db
from app.models import Run, Tenant, utcnow
from app.services.runner import execute_run, run_label_now

log = logging.getLogger("aeo.worker")
STALE_RUNNING = dt.timedelta(hours=3)


def claim_next_run() -> Optional[int]:
    """Atomically claim one queued run (safe with multiple workers on Postgres)."""
    db = SessionFactory()
    try:
        for rid in db.scalars(select(Run.id).where(Run.status == "queued").order_by(Run.id).limit(5)):
            res = db.execute(update(Run).where(Run.id == rid, Run.status == "queued")
                             .values(status="running", started_at=utcnow()))
            db.commit()
            if res.rowcount == 1:
                return rid
        return None
    finally:
        db.close()


def recover_stale() -> None:
    db = SessionFactory()
    try:
        db.execute(update(Run).where(Run.status == "running", Run.started_at < utcnow() - STALE_RUNNING)
                   .values(status="queued"))  # resumable: finished answers are skipped
        db.commit()
    finally:
        db.close()


def enqueue_scheduled(now: Optional[dt.datetime] = None) -> int:
    now = now or dt.datetime.utcnow()
    n = 0
    db = SessionFactory()
    try:
        for t in db.scalars(select(Tenant).where(Tenant.schedule_enabled.is_(True))):
            if now.weekday() != t.schedule_weekday or now.hour < t.schedule_hour_utc:
                continue
            label = run_label_now(now)
            exists = db.scalar(select(Run.id).where(Run.tenant_id == t.id, Run.run_label == label,
                                                    Run.triggered_by == "schedule"))
            if not exists:
                db.add(Run(tenant_id=t.id, run_label=label, triggered_by="schedule"))
                n += 1
        db.commit()
        return n
    finally:
        db.close()


def tick() -> bool:
    enqueue_scheduled()
    recover_stale()
    rid = claim_next_run()
    if rid:
        execute_run(rid)
        return True
    return False


def loop(stop: threading.Event, interval: float = 5.0) -> None:
    while not stop.is_set():
        try:
            if not tick():
                stop.wait(interval)
        except Exception:
            log.exception("worker tick failed")
            stop.wait(interval)


if __name__ == "__main__":  # pragma: no cover
    logging.basicConfig(level=logging.INFO)
    init_db()
    loop(threading.Event())
