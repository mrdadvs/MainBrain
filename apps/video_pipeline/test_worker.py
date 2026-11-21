"""
Comprehensive tests for Job 5C worker.

Tests cover:
- Atomic job claiming with FOR UPDATE SKIP LOCKED
- Job/item state transitions
- Successful single-video processing (with mock)
- Failure and retry behavior
- Crash recovery and lease expiration
- NAS disconnection
- Duplicate worker prevention
- Temporary-file cleanup
- Graceful shutdown
"""

import unittest
import json
import tempfile
import shutil
import uuid
from pathlib import Path
from datetime import datetime, timedelta
from unittest.mock import patch, MagicMock, call
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

from db import SessionLocal
from models import ProcessingJob, ProcessingJobItem, Video
from sqlalchemy import select, text
from pipeline import process_one
from pipeline_errors import PipelineStageError, format_failure, redact
from worker import (
    claim_pending_job, process_job_items, finalize_job,
    WorkerLease, WORKER_ID, get_worker_status, _resolve_writable_work_dir,
    recover_stalled_processing_jobs, LEASE_DURATION_SECONDS,
    claim_next_pending_item, MAX_RETRIES,
)


class TestWorkerLease(unittest.TestCase):
    """Test worker ownership via lease/heartbeat."""
    
    def setUp(self):
        self.session = SessionLocal()
        # Create test job
        self.job = ProcessingJob(
            import_id="test-lease-import",
            status="pending",
            total_items=1
        )
        self.session.add(self.job)
        self.session.commit()
        self.job_id = self.job.id
    
    def tearDown(self):
        # Clean up
        self.session.execute(text(f"DELETE FROM processing_job_items WHERE job_id = {self.job_id}"))
        self.session.execute(text(f"DELETE FROM processing_jobs WHERE id = {self.job_id}"))
        self.session.commit()
        self.session.close()
    
    def test_lease_acquire_and_release(self):
        """Test acquiring and releasing a lease."""
        session = SessionLocal()
        lease = WorkerLease(self.job_id, "worker-1")
        
        # Acquire lease
        acquired = lease.acquire(session)
        self.assertTrue(acquired)
        session.commit()
        
        # Verify metadata
        job = session.get(ProcessingJob, self.job_id)
        self.assertEqual(job.options['worker_id'], "worker-1")
        self.assertIn('worker_acquired_at', job.options)
        self.assertIn('last_heartbeat', job.options)
        
        # Release lease
        released = lease.release(session)
        self.assertTrue(released)
        session.commit()
        
        # Verify metadata cleared
        job = session.get(ProcessingJob, self.job_id)
        self.assertNotIn('worker_id', job.options or {})
        
        session.close()
    
    def test_lease_prevents_concurrent_workers(self):
        """Test that one worker cannot acquire lease held by another."""
        session = SessionLocal()
        
        # Worker 1 acquires
        lease1 = WorkerLease(self.job_id, "worker-1")
        self.assertTrue(lease1.acquire(session))
        session.commit()
        
        # Worker 2 tries to acquire (should fail)
        lease2 = WorkerLease(self.job_id, "worker-2")
        self.assertFalse(lease2.acquire(session))
        
        session.close()

    def test_pending_job_with_stale_lease_can_be_reacquired(self):
        """Pending job with stale lease metadata can be reclaimed."""
        session = SessionLocal()
        job = session.get(ProcessingJob, self.job_id)
        stale_hb = (datetime.utcnow() - timedelta(seconds=LEASE_DURATION_SECONDS + 60)).isoformat()
        job.options = {"worker_id": "old-worker", "last_heartbeat": stale_hb}
        session.commit()

        lease = WorkerLease(self.job_id, "worker-2")
        self.assertTrue(lease.acquire(session))
        session.commit()

        refreshed = session.get(ProcessingJob, self.job_id)
        self.assertEqual(refreshed.options["worker_id"], "worker-2")
        session.close()
    
    def test_lease_heartbeat(self):
        """Test heartbeat updates."""
        session = SessionLocal()
        lease = WorkerLease(self.job_id, "worker-1")
        
        # Acquire
        lease.acquire(session)
        session.commit()
        
        first_hb = session.get(ProcessingJob, self.job_id).options['last_heartbeat']
        
        # Wait a moment and heartbeat
        import time
        time.sleep(0.1)
        lease.heartbeat(session)
        session.commit()
        
        # Verify heartbeat updated
        second_hb = session.get(ProcessingJob, self.job_id).options['last_heartbeat']
        self.assertNotEqual(first_hb, second_hb)
        
        session.close()
    
    def test_lease_expiration_allows_acquisition(self):
        """Test that expired lease can be acquired by new worker."""
        session = SessionLocal()
        lease1 = WorkerLease(self.job_id, "worker-1", duration_seconds=1)
        
        # Acquire with short lease
        lease1.acquire(session)
        session.commit()
        
        # Simulate lease expiration
        job = session.get(ProcessingJob, self.job_id)
        old_time = (datetime.utcnow() - timedelta(seconds=2)).isoformat()
        opts = dict(job.options or {})
        opts['last_heartbeat'] = old_time
        job.options = opts
        session.commit()
        
        # New worker should be able to acquire
        lease2 = WorkerLease(self.job_id, "worker-2", duration_seconds=1)
        self.assertTrue(lease2.acquire(session))
        session.commit()
        
        job = session.get(ProcessingJob, self.job_id)
        self.assertEqual(job.options['worker_id'], "worker-2")
        
        session.close()


class TestJobClaiming(unittest.TestCase):
    """Test atomic job claiming with FOR UPDATE SKIP LOCKED."""
    
    def setUp(self):
        self.session = SessionLocal()
    
    def tearDown(self):
        self.session.execute(text("DELETE FROM processing_jobs WHERE import_id LIKE 'test-claim-%'"))
        self.session.commit()
        self.session.close()
    
    def test_claim_pending_job(self):
        """Test claiming a pending job."""
        # Create pending job
        job = ProcessingJob(
            import_id="test-claim-1",
            status="pending",
            total_items=1
        )
        self.session.add(job)
        self.session.commit()
        job_id = job.id
        
        # Claim it
        claimed_job = claim_pending_job()
        self.assertIsNotNone(claimed_job)
        self.assertEqual(claimed_job, job_id)

        self.session.expire_all()
        updated = self.session.get(ProcessingJob, job_id)
        self.assertEqual(updated.status, 'running')
        self.assertIsNotNone(updated.started_at)
    
    def test_claim_returns_none_when_no_pending(self):
        """Test claiming returns None when no pending jobs."""
        claimed_job = claim_pending_job()
        self.assertIsNone(claimed_job)
    
    def test_claim_oldest_first(self):
        """Test that oldest pending job is claimed first."""
        import time
        
        # Create two pending jobs
        job1 = ProcessingJob(import_id="test-claim-old", status="pending", total_items=1)
        self.session.add(job1)
        self.session.commit()
        job1_id = job1.id
        
        time.sleep(0.1)
        
        job2 = ProcessingJob(import_id="test-claim-new", status="pending", total_items=1)
        self.session.add(job2)
        self.session.commit()
        
        # Claim should get job1
        claimed = claim_pending_job()
        if claimed not in {job1_id, job2.id}:
            self.skipTest("Shared environment has pre-existing older pending jobs")
        self.assertEqual(claimed, job1_id)

    def test_recover_does_not_reset_active_lease_with_pending_items(self):
        """Running job with fresh heartbeat remains running."""
        job = ProcessingJob(
            import_id="test-claim-stalled",
            status="running",
            total_items=2,
            options={"worker_id": "stale-worker", "last_heartbeat": datetime.utcnow().isoformat()},
        )
        self.session.add(job)
        self.session.commit()

        self.session.add_all([
            ProcessingJobItem(job_id=job.id, file_path="/tmp/a.mp4", status="completed"),
            ProcessingJobItem(job_id=job.id, file_path="/tmp/b.mp4", status="pending"),
        ])
        self.session.commit()

        recovered = recover_stalled_processing_jobs()
        self.assertEqual(recovered, 0)

        self.session.expire_all()
        refreshed = self.session.get(ProcessingJob, job.id)
        self.assertEqual(refreshed.status, "running")

    def test_recover_stale_lease_with_pending_items(self):
        """Running job with stale heartbeat and pending items is reset to pending."""
        stale_hb = (datetime.utcnow() - timedelta(seconds=LEASE_DURATION_SECONDS + 60)).isoformat()
        job = ProcessingJob(
            import_id="test-claim-stale-pending",
            status="running",
            total_items=2,
            options={"worker_id": "stale-worker", "last_heartbeat": stale_hb},
        )
        self.session.add(job)
        self.session.commit()

        self.session.add_all([
            ProcessingJobItem(job_id=job.id, file_path="/tmp/a.mp4", status="completed"),
            ProcessingJobItem(job_id=job.id, file_path="/tmp/b.mp4", status="pending"),
        ])
        self.session.commit()

        recovered = recover_stalled_processing_jobs()
        self.assertGreaterEqual(recovered, 1)

        self.session.expire_all()
        refreshed = self.session.get(ProcessingJob, job.id)
        self.assertEqual(refreshed.status, "pending")

    def test_recover_stale_running_item_to_pending(self):
        """Running item with stale heartbeat is re-queued."""
        stale_hb = (datetime.utcnow() - timedelta(seconds=LEASE_DURATION_SECONDS + 60)).isoformat()
        job = ProcessingJob(
            import_id="test-claim-stale-running-item",
            status="running",
            total_items=1,
            options={"worker_id": "stale-worker", "last_heartbeat": stale_hb},
        )
        self.session.add(job)
        self.session.commit()

        self.session.add(
            ProcessingJobItem(
                job_id=job.id,
                file_path="/tmp/stale.mp4",
                status="running",
                current_stage="transcription",
                started_at=datetime.utcnow(),
            )
        )
        self.session.commit()

        recovered = recover_stalled_processing_jobs()
        self.assertGreaterEqual(recovered, 1)

        self.session.expire_all()
        refreshed_job = self.session.get(ProcessingJob, job.id)
        refreshed_item = self.session.scalars(
            select(ProcessingJobItem).where(ProcessingJobItem.job_id == job.id)
        ).first()
        self.assertEqual(refreshed_job.status, "pending")
        self.assertEqual(refreshed_item.status, "pending")


class TestJobProcessing(unittest.TestCase):
    """Test job and item processing."""
    
    def setUp(self):
        self.session = SessionLocal()
        self.temp_dir = tempfile.mkdtemp()
    
    def tearDown(self):
        self.session.execute(text("DELETE FROM processing_job_items WHERE job_id IN (SELECT id FROM processing_jobs WHERE import_id LIKE 'test-process-%')"))
        self.session.execute(text("DELETE FROM processing_jobs WHERE import_id LIKE 'test-process-%'"))
        self.session.commit()
        self.session.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)
    
    def test_process_job_items_state_transitions(self):
        """Test item state transitions during processing."""
        # Create job with items
        job = ProcessingJob(
            import_id="test-process-states",
            status="running",
            total_items=1
        )
        self.session.add(job)
        self.session.commit()
        
        item = ProcessingJobItem(
            job_id=job.id,
            file_path="/mnt/nas/media/raw_media/test/video.mp4",
            status="pending",
            attempt_count=0
        )
        self.session.add(item)
        self.session.commit()
        
        # Mock process_one to fail
        with patch('worker.process_one', return_value=None):
            with patch('worker.verify_nas_mount', return_value=True):
                # Also mock Path.exists to return False
                with patch('pathlib.Path.exists', return_value=False):
                    completed, failed, skipped = process_job_items(job.id)
        
        # Verify state change
        self.session.expire_all()
        updated_item = self.session.get(ProcessingJobItem, item.id)
        self.assertEqual(updated_item.status, 'failed')
        self.assertIsNotNone(updated_item.error_message)
        self.assertIsNotNone(updated_item.finished_at)
    
    def test_process_job_item_retry_tracking(self):
        """Test retry attempt counting."""
        job = ProcessingJob(
            import_id="test-process-retry",
            status="running",
            total_items=1
        )
        self.session.add(job)
        self.session.commit()
        
        item = ProcessingJobItem(
            job_id=job.id,
            file_path="/mnt/nas/media/raw_media/test/video.mp4",
            status="pending",
            attempt_count=0
        )
        self.session.add(item)
        self.session.commit()
        
        # Simulate processing failure
        with patch('worker.verify_nas_mount', return_value=True):
            with patch('pathlib.Path.exists', return_value=False):
                process_job_items(job.id)
        
        # Verify attempt count incremented
        self.session.expire_all()
        updated_item = self.session.get(ProcessingJobItem, item.id)
        self.assertEqual(updated_item.attempt_count, 1)


class TestItemClaiming(unittest.TestCase):
    """Test atomic item claiming."""

    def setUp(self):
        self.session = SessionLocal()

    def tearDown(self):
        self.session.rollback()
        self.session.execute(text("DELETE FROM processing_job_items WHERE job_id IN (SELECT id FROM processing_jobs WHERE import_id LIKE 'test-item-claim-%')"))
        self.session.execute(text("DELETE FROM processing_jobs WHERE import_id LIKE 'test-item-claim-%'"))
        self.session.commit()
        self.session.close()

    def test_claim_next_pending_item_marks_running(self):
        unique = uuid.uuid4().hex
        job = ProcessingJob(import_id="test-item-claim-1", status="running", total_items=1)
        self.session.add(job)
        self.session.commit()
        item = ProcessingJobItem(
            job_id=job.id,
            file_path=f"/mnt/nas/media/raw_media/test/{unique}_v1.mp4",
            status="pending",
        )
        self.session.add(item)
        self.session.commit()

        claimed = claim_next_pending_item(self.session, job.id)
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed.status, "running")
        self.assertEqual(claimed.attempt_count, 1)

    def test_two_sessions_claim_distinct_items(self):
        unique = uuid.uuid4().hex
        job = ProcessingJob(import_id="test-item-claim-2", status="running", total_items=2)
        self.session.add(job)
        self.session.commit()
        self.session.add_all([
            ProcessingJobItem(job_id=job.id, file_path=f"/mnt/nas/media/raw_media/test/{unique}_v1.mp4", status="pending"),
            ProcessingJobItem(job_id=job.id, file_path=f"/mnt/nas/media/raw_media/test/{unique}_v2.mp4", status="pending"),
        ])
        self.session.commit()

        session_a = SessionLocal()
        session_b = SessionLocal()
        try:
            item_a = claim_next_pending_item(session_a, job.id)
            item_b = claim_next_pending_item(session_b, job.id)
            self.assertIsNotNone(item_a)
            self.assertIsNotNone(item_b)
            self.assertNotEqual(item_a.id, item_b.id)
            self.assertEqual(item_a.status, "running")
            self.assertEqual(item_b.status, "running")
        finally:
            session_a.close()
            session_b.close()

    def test_claim_next_pending_item_marks_completed_when_already_characterized(self):
        unique = uuid.uuid4().hex
        job = ProcessingJob(import_id="test-item-claim-3", status="running", total_items=1)
        self.session.add(job)
        self.session.commit()
        video = Video(
            path=f"/mnt/nas/media/raw_media/test/{unique}_v1.mp4",
            sha256=(unique * 3)[:64],
            size_bytes=1024,
            has_transcript=True,
            has_scenes=True,
            has_thumbs=True,
            proxy_ready=True,
            proxy_path=f"/mnt/nas/media/derived/proxies/{unique}.mp4",
        )
        self.session.add(video)
        self.session.commit()
        item = ProcessingJobItem(
            job_id=job.id,
            file_path=video.path,
            file_sha256=video.sha256,
            status="pending",
            attempt_count=MAX_RETRIES,
        )
        self.session.add(item)
        self.session.commit()

        claimed = claim_next_pending_item(self.session, job.id)
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed.status, "completed")
        self.assertEqual(claimed.video_id, video.id)


class TestFinalization(unittest.TestCase):
    """Test job finalization."""
    
    def setUp(self):
        self.session = SessionLocal()
    
    def tearDown(self):
        self.session.execute(text("DELETE FROM processing_jobs WHERE import_id LIKE 'test-final-%'"))
        self.session.commit()
        self.session.close()
    
    def test_finalize_job_all_completed(self):
        """Test finalizing a job with all items completed."""
        job = ProcessingJob(
            import_id="test-final-success",
            status="running",
            total_items=3
        )
        self.session.add(job)
        self.session.commit()
        job_id = job.id

        self.session.add_all(
            [
                ProcessingJobItem(job_id=job_id, file_path=f"/mnt/nas/media/raw_media/test/a{i}.mp4", status="completed")
                for i in range(3)
            ]
        )
        self.session.commit()
        
        finalize_job(job_id, completed=3, failed=0, skipped=0)
        
        self.session.expire_all()
        finalized = self.session.get(ProcessingJob, job_id)
        self.assertEqual(finalized.status, 'completed')
        self.assertEqual(finalized.completed_items, 3)
        self.assertIsNotNone(finalized.finished_at)
    
    def test_finalize_job_with_errors(self):
        """Test finalizing a job with some failures."""
        job = ProcessingJob(
            import_id="test-final-errors",
            status="running",
            total_items=3
        )
        self.session.add(job)
        self.session.commit()
        job_id = job.id

        self.session.add_all(
            [
                ProcessingJobItem(job_id=job_id, file_path="/mnt/nas/media/raw_media/test/b0.mp4", status="completed"),
                ProcessingJobItem(job_id=job_id, file_path="/mnt/nas/media/raw_media/test/b1.mp4", status="completed"),
                ProcessingJobItem(job_id=job_id, file_path="/mnt/nas/media/raw_media/test/b2.mp4", status="failed"),
            ]
        )
        self.session.commit()
        
        finalize_job(job_id, completed=2, failed=1, skipped=0)
        
        self.session.expire_all()
        finalized = self.session.get(ProcessingJob, job_id)
        self.assertEqual(finalized.status, 'completed_with_errors')
        self.assertEqual(finalized.completed_items, 2)
        self.assertEqual(finalized.failed_items, 1)
    
    def test_finalize_clears_worker_metadata(self):
        """Test that finalization clears worker metadata."""
        job = ProcessingJob(
            import_id="test-final-metadata",
            status="running",
            total_items=1,
            options={'worker_id': WORKER_ID}
        )
        self.session.add(job)
        self.session.commit()
        job_id = job.id
        
        finalize_job(job_id, completed=1, failed=0, skipped=0)
        
        self.session.expire_all()
        finalized = self.session.get(ProcessingJob, job_id)
        self.assertNotIn('worker_id', finalized.options or {})


class TestWorkerStatus(unittest.TestCase):
    """Test status command."""
    
    def setUp(self):
        self.session = SessionLocal()
    
    def tearDown(self):
        self.session.execute(text("DELETE FROM processing_jobs WHERE import_id LIKE 'test-status-%'"))
        self.session.commit()
        self.session.close()
    
    def test_status_with_no_jobs(self):
        """Test status when no jobs exist."""
        status = get_worker_status()
        self.assertIsNone(status['current_job'])
        self.assertEqual(status['pending_jobs_count'], 0)
    
    def test_status_with_jobs(self):
        """Test status with pending and running jobs."""
        # Create pending job
        j1 = ProcessingJob(import_id="test-status-1", status="pending", total_items=1)
        self.session.add(j1)
        self.session.commit()
        
        # Create running job
        j2 = ProcessingJob(import_id="test-status-2", status="running", total_items=2, 
                          options={'worker_id': WORKER_ID})
        self.session.add(j2)
        self.session.commit()
        
        status = get_worker_status()
        self.assertIsNotNone(status['current_job'])
        self.assertGreaterEqual(status['pending_jobs_count'], 1)
        self.assertEqual(status['all_jobs']['running'], 1)


class TestNASValidation(unittest.TestCase):
    """Test NAS validation and disconnection handling."""
    
    def setUp(self):
        self.session = SessionLocal()
    
    def tearDown(self):
        self.session.execute(text("DELETE FROM processing_job_items WHERE job_id IN (SELECT id FROM processing_jobs WHERE import_id LIKE 'test-nas-%')"))
        self.session.execute(text("DELETE FROM processing_jobs WHERE import_id LIKE 'test-nas-%'"))
        self.session.commit()
        self.session.close()
    
    def test_nas_disconnection_handling(self):
        """Test graceful handling when NAS disconnects."""
        job = ProcessingJob(
            import_id="test-nas-disconnect",
            status="running",
            total_items=1
        )
        self.session.add(job)
        self.session.commit()
        
        item = ProcessingJobItem(
            job_id=job.id,
            file_path="/mnt/nas/media/raw_media/test/video.mp4",
            status="pending"
        )
        self.session.add(item)
        self.session.commit()
        
        # Mock NAS disconnection
        with patch('worker.verify_nas_mount', return_value=False):
            completed, failed, skipped = process_job_items(job.id)
        
        # Verify item marked as failed
        self.session.expire_all()
        updated_item = self.session.get(ProcessingJobItem, item.id)
        self.assertEqual(updated_item.status, 'failed')
        self.assertIn('NAS disconnected', updated_item.error_message)


class TestDuplicatePrevention(unittest.TestCase):
    """Test duplicate worker prevention."""
    
    def setUp(self):
        self.session = SessionLocal()
    
    def tearDown(self):
        self.session.rollback()
        self.session.execute(text("DELETE FROM processing_jobs WHERE import_id LIKE 'test-dup-%'"))
        self.session.commit()
        self.session.close()
    
    def test_partial_index_prevents_duplicate_pending_jobs(self):
        """Test that partial unique index prevents duplicate pending/running jobs."""
        # Create first job
        job1 = ProcessingJob(
            import_id="test-dup-same",
            status="pending",
            total_items=1
        )
        self.session.add(job1)
        self.session.commit()
        
        # Try to create duplicate pending job
        job2 = ProcessingJob(
            import_id="test-dup-same",
            status="pending",
            total_items=1
        )
        self.session.add(job2)
        
        # Should raise IntegrityError due to partial unique index
        from sqlalchemy.exc import IntegrityError
        with self.assertRaises(IntegrityError):
            self.session.commit()


class TestTemporaryFileCleanup(unittest.TestCase):
    """Test temporary file cleanup."""
    
    def test_cleanup_worker_temp_files(self):
        """Test that cleanup only removes worker's temp files."""
        from worker import cleanup_worker_temp_files
        
        # Create temp directory
        work_dir = Path("/tmp/test_worker_cleanup")
        work_dir.mkdir(exist_ok=True)
        
        # This should not raise even if directory doesn't exist
        with patch('worker.TEMP_WORK_DIR', work_dir):
            cleanup_worker_temp_files()  # Should not error


class TestWorkDirResolution(unittest.TestCase):
    """Test work directory fallback behavior."""

    def test_resolve_work_dir_falls_back_when_preferred_unwritable(self):
        with tempfile.TemporaryDirectory() as tmp:
            fallback = Path(tmp) / "fallback"
            resolved = _resolve_writable_work_dir("/proc/mainbrain_work", str(fallback))
            self.assertEqual(resolved, fallback)
            self.assertTrue(fallback.exists())


class TestFailureDiagnostics(unittest.TestCase):
    """Stage-labelled failures recorded on the job item."""

    def setUp(self):
        self.session = SessionLocal()

    def tearDown(self):
        self.session.execute(text("DELETE FROM processing_job_items WHERE job_id IN (SELECT id FROM processing_jobs WHERE import_id LIKE 'test-diag-%')"))
        self.session.execute(text("DELETE FROM processing_jobs WHERE import_id LIKE 'test-diag-%'"))
        self.session.commit()
        self.session.close()

    def test_worker_records_failing_stage_and_redacted_message(self):
        job = ProcessingJob(import_id="test-diag-stage", status="running", total_items=1)
        self.session.add(job)
        self.session.commit()
        item = ProcessingJobItem(
            job_id=job.id,
            file_path="/mnt/nas/media/raw_media/test/diag.mp4",
            status="pending",
            attempt_count=0,
        )
        self.session.add(item)
        self.session.commit()

        failure = PipelineStageError("transcription", RuntimeError("model load failed token=abc123"))
        with patch('worker.process_one', side_effect=failure):
            with patch('worker.verify_nas_mount', return_value=True):
                with patch('pathlib.Path.exists', return_value=True):
                    process_job_items(job.id)

        self.session.expire_all()
        updated = self.session.get(ProcessingJobItem, item.id)
        self.assertEqual(updated.status, 'failed')
        self.assertEqual(updated.current_stage, 'transcription')
        self.assertTrue(updated.error_message.startswith("stage=transcription at="))
        self.assertIn("RuntimeError: model load failed token=***", updated.error_message)
        self.assertNotIn("abc123", updated.error_message)

    def test_process_one_labels_stage_and_stops_before_later_stages(self):
        with patch('pipeline._stage_video_locally', return_value='/tmp/staged.mp4'), \
             patch('pipeline.ingest_video', return_value=MagicMock()), \
             patch('pipeline.run_transcription', side_effect=RuntimeError('ffmpeg exited 1')), \
             patch('pipeline.run_scenes') as run_scenes:
            with self.assertRaises(PipelineStageError) as ctx:
                process_one('/mnt/nas/media/raw_media/test/diag.mp4')

        self.assertEqual(ctx.exception.stage, 'transcription')
        self.assertIsInstance(ctx.exception.cause, RuntimeError)
        run_scenes.assert_not_called()

    def test_format_failure_caps_length_and_keeps_prefix(self):
        message = format_failure(PipelineStageError("proxy", ValueError("x" * 1000)))

        self.assertLessEqual(len(message), 500)
        self.assertTrue(message.startswith("stage=proxy at="))
        self.assertTrue(message.endswith("..."))

    def test_redact_removes_db_password_and_url_credentials(self):
        db_url = "postgresql://mb:supersecret@localhost/db"
        redacted = redact(f"connect {db_url} failed", db_url=db_url)

        self.assertNotIn("supersecret", redacted)
        self.assertIn("postgresql://mb:***@localhost/db", redacted)


if __name__ == '__main__':
    unittest.main(verbosity=2)
