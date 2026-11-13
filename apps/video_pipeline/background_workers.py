"""Background workers hosted inside the VideoDB MCP container."""

from __future__ import annotations

import logging
import threading
from threading import Event

from import_jobs import recover_interrupted_import_jobs, run_import_worker_loop
from worker import claim_pending_job, finalize_job, process_job_items


logger = logging.getLogger(__name__)


class BackgroundWorkers:
    """Runs import and characterization workers in background threads."""

    def __init__(self, poll_interval_seconds: float = 2.0):
        self._poll_interval_seconds = poll_interval_seconds
        self._stop_event = Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        recovered = recover_interrupted_import_jobs()
        if recovered:
            logger.warning("Recovered %s interrupted import job(s)", recovered)

        import_thread = threading.Thread(
            target=run_import_worker_loop,
            kwargs={
                "stop_event": self._stop_event,
                "poll_interval_seconds": self._poll_interval_seconds,
            },
            name="videodb-import-worker",
            daemon=True,
        )
        processing_thread = threading.Thread(
            target=self._run_processing_worker,
            name="videodb-processing-worker",
            daemon=True,
        )
        import_thread.start()
        processing_thread.start()
        self._threads = [import_thread, processing_thread]
        logger.info("Background workers started")

    def stop(self, timeout_seconds: float = 5.0) -> None:
        self._stop_event.set()
        for thread in self._threads:
            thread.join(timeout=timeout_seconds)
        self._threads = []
        logger.info("Background workers stopped")

    def _run_processing_worker(self) -> None:
        while not self._stop_event.is_set():
            try:
                job_id = claim_pending_job()
                if not job_id:
                    self._stop_event.wait(self._poll_interval_seconds)
                    continue

                completed, failed, skipped = process_job_items(job_id)
                finalize_job(job_id, completed, failed, skipped)
            except Exception:
                logger.exception("Processing worker loop error")
                self._stop_event.wait(self._poll_interval_seconds)
