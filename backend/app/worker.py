"""One worker process; provider requests are bounded and never replayed after unknown writes."""
from __future__ import annotations

import logging
import os
import threading
import time

from filelock import FileLock, Timeout

from app.adapters.database import Database
from app.adapters.storage import now
from app.config import Settings
from app.services.studies import Studies, StudyPipeline

logger = logging.getLogger(__name__)


def heartbeat(db: Database, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            with db.connection(write=True) as conn:
                conn.execute(
                    "INSERT INTO worker_health(id,pid,heartbeat_at) VALUES(1,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET pid=excluded.pid,heartbeat_at=excluded.heartbeat_at",
                    (os.getpid(), now()),
                )
        except Exception:
            logger.exception("Worker heartbeat could not be saved")
        stop.wait(5)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = Settings.from_env()
    db = Database(settings)
    db.initialize()
    stop = threading.Event()
    thread = None
    try:
        with FileLock(str(settings.data_dir / "worker.lock"), timeout=0):
            thread = threading.Thread(target=heartbeat, args=(db, stop), daemon=True)
            thread.start()
            pipeline = StudyPipeline(Studies(settings, db))
            pipeline.recover()
            logger.info("AI-required research worker started")
            while True:
                pipeline.tick()
                time.sleep(0.5)
    except Timeout:
        logger.error("A worker already uses this workspace. Stop the old launcher first.")
        return 2
    except KeyboardInterrupt:
        logger.info("Local worker stopped. Existing cloud compute may still be running.")
        return 0
    finally:
        stop.set()
        if thread:
            thread.join(timeout=6)


if __name__ == "__main__":
    raise SystemExit(main())
