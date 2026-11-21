"""
Job 5C: Single-worker video characterization service.

Processes pending jobs atomically, with crash recovery via worker ownership
and heartbeat/lease mechanism. Reuses existing pipeline.process_one() for
transcription, scene detection, and thumbnail generation.

No Celery, Redis, or external job queues. SQLAlchemy transactions with
FOR UPDATE SKIP LOCKED for atomic job claiming.
"""

import os
import sys
import time
import uuid
import json
import logging
import argparse
from pathlib import Path
from datetime import datetime, timedelta
from typing import Optional
import signal
import traceback

from sqlalchemy import select, text

# Add current directory to path
sys.path.insert(0, os.path.dirname(__file__))

from db import SessionLocal
from models import ProcessingJob, ProcessingJobItem, Video
from job_tracking import verify_nas_mount
from pipeline import process_one, generate_proxy_only
from media_types import MEDIA_TYPE_IMAGE
from pipeline_errors import failure_stage, format_failure

# Configuration
WORKER_ID = os.getenv('WORKER_ID', str(uuid.uuid4()))
LEASE_DURATION_SECONDS = 300  # 5 minutes: must heartbeat within this
HEARTBEAT_INTERVAL_SECONDS = 30  # Update every 30 seconds
def _resolve_writable_work_dir(preferred: str | None, fallback: str = "/tmp/mainbrain_work") -> Path:
    candidates: list[Path] = []
    if preferred:
        candidates.append(Path(preferred))
    candidates.append(Path(fallback))

    last_error: OSError | None = None
    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".write_probe"
            with probe.open("w", encoding="utf-8") as handle:
                handle.write("ok")
            probe.unlink(missing_ok=True)
            return candidate
        except OSError as exc:
            last_error = exc
            continue

    raise RuntimeError(
        f"No writable work directory available from {[str(c) for c in candidates]}: {last_error}"
    )


TEMP_WORK_DIR = _resolve_writable_work_dir(os.getenv('MB_WORK'))
MAX_RETRIES = 3
NAS_MOUNT_POINT = Path('/mnt/nas')
NAS_MOUNT_SOURCE = '//192.168.1.3/media'


def _parse_iso8601(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None

logger = logging.getLogger(__name__)


class WorkerShutdown(Exception):
    """Signal for orderly worker shutdown."""
    pass


class WorkerLease:
    """Track worker ownership of a job via heartbeat/lease."""
    
    def __init__(self, job_id: int, worker_id: str, duration_seconds: int = LEASE_DURATION_SECONDS):
        self.job_id = job_id
        self.worker_id = worker_id
        self.duration = duration_seconds
        self.acquired_at = None
        self.last_heartbeat = None
    
    def acquire(self, session) -> bool:
        """Acquire lease if not held by another worker."""
        job = session.get(ProcessingJob, self.job_id)
        if not job:
            return False
        
        now = datetime.utcnow()
        metadata = dict(job.options or {})

        # Pending jobs without an active lease are immediately claimable.
        if job.status == 'pending' and not metadata.get('worker_id'):
            metadata['worker_id'] = self.worker_id
            metadata['worker_acquired_at'] = now.isoformat()
            metadata['last_heartbeat'] = now.isoformat()
            job.options = metadata
            self.acquired_at = now
            self.last_heartbeat = now
            return True
        
        # Check if lease is held by another worker
        if metadata.get('worker_id') and metadata.get('worker_id') != self.worker_id:
            # Another worker has it - check if lease expired
            if metadata.get('last_heartbeat'):
                try:
                    hb_time = datetime.fromisoformat(metadata['last_heartbeat'])
                    if (now - hb_time).total_seconds() < self.duration:
                        logger.debug(f"Job {self.job_id} held by {metadata['worker_id']}")
                        return False
                except Exception:
                    pass
        
        # Acquire lease
        metadata['worker_id'] = self.worker_id
        metadata['worker_acquired_at'] = now.isoformat()
        metadata['last_heartbeat'] = now.isoformat()
        job.options = metadata
        
        self.acquired_at = now
        self.last_heartbeat = now
        return True
    
    def heartbeat(self, session) -> bool:
        """Update lease heartbeat."""
        job = session.get(ProcessingJob, self.job_id)
        if not job:
            return False
        
        metadata = job.options or {}
        if metadata.get('worker_id') != self.worker_id:
            logger.warning(f"Heartbeat failed: lease not held by {self.worker_id}")
            return False
        
        now = datetime.utcnow()
        metadata = dict(metadata)
        metadata['last_heartbeat'] = now.isoformat()
        self.last_heartbeat = now
        job.options = metadata
        return True
    
    def release(self, session) -> bool:
        """Release lease."""
        job = session.get(ProcessingJob, self.job_id)
        if not job:
            return False
        
        metadata = dict(job.options or {})
        if metadata.get('worker_id') != self.worker_id:
            return False
        
        # Clear worker metadata
        metadata = {k: v for k, v in metadata.items() if k not in ['worker_id', 'worker_acquired_at', 'last_heartbeat']}
        job.options = metadata if metadata else None
        return True


def setup_logging(level=logging.INFO):
    """Configure logging."""
    TEMP_WORK_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=level,
        format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
        handlers=[
            logging.FileHandler(TEMP_WORK_DIR / 'worker.log'),
            logging.StreamHandler()
        ]
    )
    return logging.getLogger(__name__)


def signal_handler(signum, frame):
    """Handle shutdown signals."""
    logger.info(f"Received signal {signum}, initiating shutdown...")
    raise WorkerShutdown()


def recover_stalled_processing_jobs() -> int:
    """
    Recover processing jobs with stale leases or stale running items.

    Returns number of jobs transitioned out of stale state.
    """
    session = SessionLocal()
    recovered = 0
    try:
        running_jobs = session.execute(
            select(ProcessingJob)
            .where(ProcessingJob.status == 'running')
            .with_for_update(skip_locked=True)
        ).scalars().all()

        for job in running_jobs:
            items = session.query(ProcessingJobItem).filter_by(job_id=job.id).all()
            completed = sum(1 for item in items if item.status == 'completed')
            failed = sum(1 for item in items if item.status == 'failed')
            skipped = sum(1 for item in items if item.status == 'skipped')
            pending = sum(1 for item in items if item.status == 'pending')
            in_progress = sum(1 for item in items if item.status == 'running')

            job.completed_items = completed
            job.failed_items = failed
            job.skipped_items = skipped

            metadata = dict(job.options or {})
            worker_id = metadata.get('worker_id')
            heartbeat_ts = _parse_iso8601(metadata.get('last_heartbeat'))
            lease_stale = (
                not worker_id
                or not heartbeat_ts
                or (datetime.utcnow() - heartbeat_ts).total_seconds() >= LEASE_DURATION_SECONDS
            )

            if not lease_stale:
                continue

            if in_progress > 0:
                for item in items:
                    if item.status != 'running':
                        continue
                    item.status = 'pending'
                    item.current_stage = None
                    item.error_message = "Recovered stale running item"
                    item.started_at = None
                    item.finished_at = None
                pending = sum(1 for item in items if item.status == 'pending')
                logger.warning(
                    "Recovered stale running items for job %s (%s item(s))",
                    job.id,
                    in_progress,
                )
                recovered += 1

            if pending > 0:
                job.status = 'pending'
                job.finished_at = None
                recovered += 1
                logger.warning(
                    "Recovered stalled processing job %s: %s pending item(s)",
                    job.id,
                    pending,
                )
            else:
                # No pending/running items: normalize terminal status.
                if failed == 0:
                    job.status = 'completed'
                elif completed == 0:
                    job.status = 'failed'
                else:
                    job.status = 'completed_with_errors'
                job.finished_at = datetime.utcnow()
                recovered += 1

            metadata = {
                k: v for k, v in metadata.items()
                if k not in ['worker_id', 'worker_acquired_at', 'last_heartbeat']
            }
            job.options = metadata or None

        session.commit()
        return recovered
    except Exception:
        session.rollback()
        logger.exception("Error recovering stalled processing jobs")
        return 0
    finally:
        session.close()


def claim_pending_job() -> Optional[int]:
    """
    Atomically claim a pending job using FOR UPDATE SKIP LOCKED.
    
    Returns job_id if claimed, None if no pending jobs available.
    """
    session = SessionLocal()
    try:
        recovered = recover_stalled_processing_jobs()
        if recovered:
            logger.warning("Recovered %s stalled processing job(s)", recovered)

        job = session.execute(
            select(ProcessingJob)
            .where(ProcessingJob.status == 'pending')
            .order_by(ProcessingJob.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).scalar()
        
        if job:
            job_id = job.id  # Capture ID before closing session
            lease = WorkerLease(job_id, WORKER_ID)
            if lease.acquire(session):
                job.status = 'running'
                job.started_at = datetime.utcnow()
                session.commit()
                session.close()
                logger.info(f"Claimed job {job_id}")
                return job_id
            else:
                session.close()
                logger.debug("Failed to acquire lease for pending job")
                return None
        
        session.close()
        return None
    except Exception as e:
        session.rollback()
        session.close()
        logger.error(f"Error claiming job: {e}")
        raise


def claim_next_pending_item(session, job_id: int) -> Optional[ProcessingJobItem]:
    """
    Atomically claim one pending item for a running job.

    Returned item is either:
      - status='running': claimed for active processing in this worker
      - status='failed': item hit max retries and was terminally failed
    """
    item = session.execute(
        select(ProcessingJobItem)
        .where(ProcessingJobItem.job_id == job_id)
        .where(ProcessingJobItem.status == 'pending')
        .order_by(ProcessingJobItem.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).scalar_one_or_none()

    if not item:
        return None

    existing_video = None
    if item.file_sha256:
        existing_video = session.scalar(select(Video).where(Video.sha256 == item.file_sha256))
    if not existing_video:
        existing_video = session.scalar(select(Video).where(Video.path == item.file_path))

    if (
        existing_video
        and existing_video.has_transcript
        and existing_video.has_scenes
        and existing_video.has_thumbs
        and (
            existing_video.media_type == MEDIA_TYPE_IMAGE
            or (existing_video.proxy_ready and existing_video.proxy_path)
        )
    ):
        item.video_id = existing_video.id
        item.status = 'completed'
        item.current_stage = None
        item.error_message = "Already fully characterized"
        item.finished_at = datetime.utcnow()
        session.commit()
        session.refresh(item)
        return item

    if item.attempt_count >= MAX_RETRIES:
        item.status = 'failed'
        item.error_message = (
            item.error_message
            or f'Max retries reached ({item.attempt_count}/{MAX_RETRIES})'
        )
        item.finished_at = datetime.utcnow()
        session.commit()
        session.refresh(item)
        return item

    item.status = 'running'
    item.current_stage = 'metadata'
    item.attempt_count += 1
    item.started_at = datetime.utcnow()
    item.finished_at = None
    item.error_message = None
    session.commit()
    session.refresh(item)
    return item


def process_job_items(job_id: int, max_items: Optional[int] = None) -> tuple[int, int, int]:
    """
    Process pending items in a job.
    
    Args:
        job_id: ID of ProcessingJob to process
        max_items: Maximum items to process (None = all pending items)
    
    Returns: (completed, failed, skipped)
    """
    session = SessionLocal()
    lease = WorkerLease(job_id, WORKER_ID)
    
    completed = 0
    failed = 0
    skipped = 0
    items_processed = 0
    
    def refresh_job_counts() -> None:
        all_items = session.query(ProcessingJobItem).filter_by(job_id=job_id).all()
        db_completed = sum(1 for row in all_items if row.status == 'completed')
        db_failed = sum(1 for row in all_items if row.status == 'failed')
        db_skipped = sum(1 for row in all_items if row.status == 'skipped')
        job = session.get(ProcessingJob, job_id)
        if not job:
            return
        job.completed_items = db_completed
        job.failed_items = db_failed
        job.skipped_items = db_skipped
        session.commit()

    try:
        pending_count = session.execute(
            select(ProcessingJobItem)
            .where(ProcessingJobItem.job_id == job_id)
            .where(ProcessingJobItem.status == 'pending')
        ).scalars().all()

        logger.info(f"Processing {len(pending_count)} items in job {job_id}")
        if max_items:
            logger.info(f"Max items limit: {max_items}")

        while True:
            if max_items and items_processed >= max_items:
                logger.info(f"Reached max items limit ({max_items}), stopping")
                break

            # Update heartbeat every HEARTBEAT_INTERVAL_SECONDS
            if lease.last_heartbeat and \
               (datetime.utcnow() - lease.last_heartbeat).total_seconds() > HEARTBEAT_INTERVAL_SECONDS:
                if not lease.heartbeat(session):
                    logger.warning("Lost lease while processing job %s; stopping", job_id)
                    break
                session.commit()

            item = claim_next_pending_item(session, job_id)
            if item is None:
                break

            if item.status == 'failed':
                failed += 1
                refresh_job_counts()
                continue

            items_processed += 1

            try:
                # Verify NAS is still mounted
                if not verify_nas_mount():
                    logger.error("NAS disconnected during processing")
                    item.status = 'failed'
                    item.error_message = 'NAS disconnected'
                    item.finished_at = datetime.utcnow()
                    failed += 1
                    session.commit()
                    refresh_job_counts()
                    continue
                
                # Verify video file exists and is in import
                video_path = Path(item.file_path)
                if not video_path.exists():
                    logger.error(f"Video not found: {item.file_path}")
                    item.status = 'failed'
                    item.error_message = f'File not found: {video_path}'
                    item.finished_at = datetime.utcnow()
                    failed += 1
                    session.commit()
                    refresh_job_counts()
                    continue

                existing_video = None
                if item.file_sha256:
                    existing_video = session.scalar(
                        select(Video).where(Video.sha256 == item.file_sha256)
                    )
                if not existing_video:
                    existing_video = session.scalar(
                        select(Video).where(Video.path == str(video_path))
                    )

                if existing_video and existing_video.has_transcript and existing_video.has_scenes and existing_video.has_thumbs:
                    try:
                        if existing_video.media_type != MEDIA_TYPE_IMAGE and (not existing_video.proxy_ready or not existing_video.proxy_path):
                            generate_proxy_only(existing_video)
                        item.video_id = existing_video.id
                        item.status = 'completed'
                        item.current_stage = None
                        item.finished_at = datetime.utcnow()
                        item.error_message = "Already fully characterized"
                        completed += 1
                        session.commit()
                        refresh_job_counts()
                        continue
                    except Exception as proxy_err:
                        item.status = 'failed'
                        item.error_message = f'Proxy generation failed: {str(proxy_err)[:400]}'
                        item.finished_at = datetime.utcnow()
                        failed += 1
                        session.commit()
                        refresh_job_counts()
                        continue
                
                # Verify video is in verified import directory
                if not str(video_path).startswith(str(NAS_MOUNT_POINT / 'media' / 'raw_media')):
                    logger.error(f"Video outside verified import: {video_path}")
                    item.status = 'failed'
                    item.error_message = 'Video outside verified import directory'
                    item.finished_at = datetime.utcnow()
                    failed += 1
                    session.commit()
                    continue
                
                # Process the video
                try:
                    logger.info(f"Processing item {item.id}: {video_path.name}")

                    # Process using existing pipeline
                    video_record = process_one(str(video_path))
                    
                    if video_record:
                        item.video_id = video_record.id
                        item.status = 'completed'
                        item.current_stage = None
                        item.finished_at = datetime.utcnow()
                        item.error_message = None
                        completed += 1
                        logger.info(f"Completed item {item.id}: {video_path.name} -> Video ID {video_record.id}")
                    else:
                        item.status = 'failed'
                        item.error_message = 'process_one() returned None'
                        item.finished_at = datetime.utcnow()
                        failed += 1
                        logger.error(f"Failed item {item.id}: process_one returned None")
                    
                    session.commit()
                    
                except Exception as process_error:
                    failure = format_failure(process_error)
                    logger.error(f"Error processing item {item.id}: {failure}")
                    item.status = 'failed'
                    item.current_stage = failure_stage(process_error)
                    item.error_message = failure
                    item.finished_at = datetime.utcnow()
                    failed += 1
                    session.commit()
                    refresh_job_counts()
                    continue

                refresh_job_counts()
            
            except Exception as item_error:
                logger.error(f"Unexpected error processing item {item.id}: {item_error}\n{traceback.format_exc()}")
                item.status = 'failed'
                item.error_message = f"Unexpected error: {str(item_error)[:500]}"
                item.finished_at = datetime.utcnow()
                failed += 1
                session.commit()
                refresh_job_counts()
        
        return completed, failed, skipped
    
    except Exception as e:
        logger.error(f"Error in process_job_items: {e}\n{traceback.format_exc()}")
        return completed, failed, skipped
    finally:
        session.close()


def finalize_job(job_id: int, completed: int, failed: int, skipped: int):
    """
    Update job status and counts after processing a batch of items.
    
    Determines overall job status by querying actual item states:
    - If items remain pending: job status = 'pending' (resumable)
    - If all items terminal and no failures: job status = 'completed'
    - If all items terminal with failures: job status = 'completed_with_errors'
    - If all items failed: job status = 'failed'
    """
    session = SessionLocal()
    try:
        job = session.get(ProcessingJob, job_id)
        if not job:
            return
        
        # Recalculate aggregate counts from database (don't trust passed-in counters)
        from sqlalchemy import select, func
        all_items = session.query(ProcessingJobItem).filter_by(job_id=job_id).all()
        
        db_completed = sum(1 for item in all_items if item.status == 'completed')
        db_failed = sum(1 for item in all_items if item.status == 'failed')
        db_skipped = sum(1 for item in all_items if item.status == 'skipped')
        db_pending = sum(1 for item in all_items if item.status == 'pending')
        db_running = sum(1 for item in all_items if item.status == 'running')
        
        total_items = len(all_items)
        
        logger.info(
            f"Job {job_id} finalization: completed={db_completed}, failed={db_failed}, "
            f"skipped={db_skipped}, pending={db_pending}, running={db_running}, total={total_items}"
        )
        
        # Update job with actual database counts
        job.completed_items = db_completed
        job.failed_items = db_failed
        job.skipped_items = db_skipped
        
        # Determine job status based on item states
        if db_pending > 0 or db_running > 0:
            # Items still pending - job is resumable
            job.status = 'pending'
            logger.info(
                f"Job {job_id} marked 'pending': "
                f"{db_pending} pending, {db_running} running items remain unprocessed"
            )
        elif db_failed == 0:
            # All items terminal, no failures
            job.status = 'completed'
            job.finished_at = datetime.utcnow()
            logger.info(f"Job {job_id} marked 'completed': all items done successfully")
        elif db_completed == 0:
            # All items failed
            job.status = 'failed'
            job.finished_at = datetime.utcnow()
            logger.info(f"Job {job_id} marked 'failed': all {db_failed} items failed")
        else:
            # All items terminal with mixed results
            job.status = 'completed_with_errors'
            job.finished_at = datetime.utcnow()
            logger.info(f"Job {job_id} marked 'completed_with_errors': {db_completed} succeeded, {db_failed} failed")
        
        # Release lease
        lease = WorkerLease(job.id, WORKER_ID)
        lease.release(session)
        
        session.commit()
        logger.info(f"Finalized job {job_id}: status={job.status}")
    except Exception as e:
        logger.error(f"Error finalizing job {job_id}: {e}\n{traceback.format_exc()}")
        session.rollback()
    finally:
        session.close()


def cleanup_worker_temp_files():
    """Clean up temporary files owned by this worker."""
    try:
        work_dir = TEMP_WORK_DIR / f'worker_{WORKER_ID}'
        if work_dir.exists():
            import shutil
            shutil.rmtree(work_dir)
            logger.info(f"Cleaned up worker temp directory: {work_dir}")
    except Exception as e:
        logger.warning(f"Error cleaning up temp files: {e}")


def get_worker_status() -> dict:
    """Get current worker and job status."""
    session = SessionLocal()
    try:
        # Current job info
        current_job = session.execute(
            select(ProcessingJob)
            .where(ProcessingJob.status == 'running')
            .where(text(f"(options->>'worker_id')::text = '{WORKER_ID}'"))
        ).scalar()
        
        # Pending jobs
        pending_count = session.execute(
            select(ProcessingJob).where(ProcessingJob.status == 'pending')
        ).scalars().all()
        
        # All job counts
        all_jobs = session.execute(
            select(ProcessingJob)
        ).scalars().all()
        
        status = {
            'worker_id': WORKER_ID,
            'timestamp': datetime.utcnow().isoformat(),
            'current_job': {
                'id': current_job.id,
                'import_id': current_job.import_id,
                'status': current_job.status,
                'items_total': current_job.total_items,
                'items_completed': current_job.completed_items,
                'items_failed': current_job.failed_items,
            } if current_job else None,
            'pending_jobs_count': len(pending_count),
            'all_jobs': {
                'pending': len([j for j in all_jobs if j.status == 'pending']),
                'running': len([j for j in all_jobs if j.status == 'running']),
                'completed': len([j for j in all_jobs if j.status == 'completed']),
                'completed_with_errors': len([j for j in all_jobs if j.status == 'completed_with_errors']),
                'failed': len([j for j in all_jobs if j.status == 'failed']),
            }
        }
        
        return status
    finally:
        session.close()


def run_once(max_items: Optional[int] = None):
    """
    Process one pending job and exit.
    
    Args:
        max_items: Maximum items to process (None = process all items in claimed job)
    """
    logger.info(f"Worker {WORKER_ID} starting run-once mode")
    if max_items:
        logger.info(f"Max items limit: {max_items}")
    
    try:
        job_id = claim_pending_job()
        if not job_id:
            logger.info("No pending jobs available")
            return
        
        completed, failed, skipped = process_job_items(job_id, max_items=max_items)
        finalize_job(job_id, completed, failed, skipped)
        
        logger.info(f"Completed job {job_id}")
    except WorkerShutdown:
        logger.info("Worker shutdown requested")
    except Exception as e:
        logger.error(f"Error in run_once: {e}\n{traceback.format_exc()}")


def run_worker():
    """Poll for pending jobs continuously."""
    logger.info(f"Worker {WORKER_ID} starting continuous mode")
    
    # Register signal handlers
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    try:
        while True:
            try:
                job_id = claim_pending_job()
                if job_id:
                    completed, failed, skipped = process_job_items(job_id)
                    finalize_job(job_id, completed, failed, skipped)
                else:
                    # No jobs available, sleep and retry
                    logger.debug("No pending jobs, sleeping...")
                    time.sleep(5)
            
            except WorkerShutdown:
                raise
            except Exception as e:
                logger.error(f"Error in run_worker loop: {e}\n{traceback.format_exc()}")
                time.sleep(5)
    
    except WorkerShutdown:
        logger.info("Worker shutdown initiated")
    finally:
        cleanup_worker_temp_files()
        logger.info(f"Worker {WORKER_ID} stopped")


def status_command():
    """Display worker and job status."""
    status = get_worker_status()
    
    print("\n" + "="*80)
    print("WORKER STATUS")
    print("="*80)
    print(f"Worker ID: {status['worker_id']}")
    print(f"Timestamp: {status['timestamp']}")
    
    if status['current_job']:
        print(f"\nCurrent Job: {status['current_job']['id']}")
        print(f"  Import ID: {status['current_job']['import_id']}")
        print(f"  Status: {status['current_job']['status']}")
        print(f"  Items: {status['current_job']['items_completed']}/{status['current_job']['items_total']} completed")
        print(f"  Failed: {status['current_job']['items_failed']}")
    else:
        print("\nNo current job")
    
    print(f"\nPending Jobs: {status['pending_jobs_count']}")
    print(f"\nAll Jobs:")
    for status_key, count in status['all_jobs'].items():
        print(f"  {status_key}: {count}")
    print("="*80 + "\n")


def main():
    parser = argparse.ArgumentParser(description='Job 5C: Video characterization worker')
    subparsers = parser.add_subparsers(dest='command', help='Command')
    
    subparsers.add_parser('run-once', help='Process one pending job and exit')
    subparsers.add_parser('run-worker', help='Poll for pending jobs continuously')
    subparsers.add_parser('status', help='Display worker and job status')
    
    parser.add_argument('--log-level', default='INFO', help='Logging level')
    parser.add_argument('--worker-id', default=WORKER_ID, help='Worker ID (default: generated UUID)')
    
    args = parser.parse_args()
    
    # Setup logging
    setup_logging(getattr(logging, args.log_level.upper()))
    
    if args.command == 'run-once':
        run_once()
    elif args.command == 'run-worker':
        run_worker()
    elif args.command == 'status':
        status_command()
    else:
        parser.print_help()


if __name__ == '__main__':
    main()
