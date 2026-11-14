"""
Tests for job tracking module.

Tests focus on:
- Job creation from valid manifests
- Rejection of invalid/missing imports
- Duplicate active-job prevention
- State transitions
- Per-video progress tracking
- Transaction rollback on error
"""

import json
import os
import pytest
from pathlib import Path
from datetime import datetime
from unittest.mock import patch, MagicMock

from sqlalchemy import select
from db import SessionLocal
from models import ProcessingJob, ProcessingJobItem, Video
import job_tracking


# Test fixtures

TEST_IMPORT_ID = "3160054e-65d4-4d71-ac8f-cd098b954d8c"
TEST_NAS_BASE = Path("/mnt/nas/media/raw_media")


@pytest.fixture
def test_manifest(tmp_path):
    """Create a test import manifest."""
    import_dir = tmp_path / TEST_IMPORT_ID
    import_dir.mkdir(parents=True)
    
    manifest = {
        "import_id": TEST_IMPORT_ID,
        "source_device_id": "sdb1",
        "source_mount_point": "/mnt/gopro",
        "import_timestamp": "2026-11-02T10:00:00Z",
        "project_id": None,
        "files": [
            {
                "original_path": "/mnt/gopro/DCIM/100GOPRO/GX011241.MP4",
                "dest_path": str(import_dir / "DCIM/100GOPRO/GX011241.MP4"),
                "size_bytes": 4005895,
                "sha256": "e9c80bd9ad22adfb35b0186151533d0a9ba7ce1cb9b9e7a88e5a8b2c3d4e5f6",
                "verified": True,
            },
            {
                "original_path": "/mnt/gopro/DCIM/100GOPRO/GX011247.MP4",
                "dest_path": str(import_dir / "DCIM/100GOPRO/GX011247.MP4"),
                "size_bytes": 4150272,
                "sha256": "8f6b5fe95c29b256a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d8e9",
                "verified": True,
            },
        ],
        "duplicates": [],
    }
    
    # Create manifest file
    manifest_path = import_dir / "import-manifest.json"
    with open(manifest_path, "w") as f:
        json.dump(manifest, f)
    
    # Create the destination files
    for file_record in manifest["files"]:
        file_path = Path(file_record["dest_path"])
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(b"test video data")
    
    return manifest, import_dir


@pytest.fixture
def clean_db():
    """Clean up processing jobs and items from database."""
    with SessionLocal() as db:
        db.query(ProcessingJobItem).delete()
        db.query(ProcessingJob).delete()
        db.commit()
    yield
    with SessionLocal() as db:
        db.query(ProcessingJobItem).delete()
        db.query(ProcessingJob).delete()
        db.commit()


# Tests

class TestManifestValidation:
    """Test manifest loading and validation."""
    
    def test_load_valid_manifest(self, test_manifest):
        """Load a valid manifest."""
        manifest, _ = test_manifest
        
        # Mock NAS_BASE to point to test directory
        with patch.object(job_tracking, 'NAS_BASE', test_manifest[1].parent):
            loaded = job_tracking.load_import_manifest(TEST_IMPORT_ID)
            
            assert loaded["import_id"] == TEST_IMPORT_ID
            assert loaded["source_device_id"] == "sdb1"
            assert len(loaded["files"]) == 2
    
    def test_load_missing_manifest(self):
        """Reject missing manifest."""
        with patch.object(job_tracking, 'NAS_BASE', Path("/nonexistent")):
            with pytest.raises(ValueError, match="Import manifest not found"):
                job_tracking.load_import_manifest("nonexistent-id")
    
    def test_load_invalid_manifest_json(self, tmp_path):
        """Reject invalid JSON manifest."""
        import_dir = tmp_path / "bad-manifest"
        import_dir.mkdir()
        (import_dir / "import-manifest.json").write_text("not valid json{")
        
        with patch.object(job_tracking, 'NAS_BASE', tmp_path):
            with pytest.raises(ValueError, match="Failed to read manifest"):
                job_tracking.load_import_manifest("bad-manifest")
    
    def test_validate_manifest_files(self, test_manifest):
        """Validate that all files in manifest exist."""
        manifest, _ = test_manifest
        
        with patch.object(job_tracking, 'NAS_BASE', test_manifest[1].parent):
            files = job_tracking.validate_manifest_files(manifest)
            
            assert len(files) == 2
            assert files[0]["sha256"] == manifest["files"][0]["sha256"]
    
    def test_validate_rejects_missing_file(self, test_manifest):
        """Reject manifest if file is missing."""
        manifest, import_dir = test_manifest
        
        # Remove a file
        file_to_remove = Path(manifest["files"][0]["dest_path"])
        file_to_remove.unlink()
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with pytest.raises(ValueError, match="File not found"):
                job_tracking.validate_manifest_files(manifest)
    
    def test_validate_rejects_file_outside_nas(self, test_manifest):
        """Reject manifest with file outside NAS."""
        manifest, import_dir = test_manifest
        
        # Modify file path to be outside NAS
        manifest["files"][0]["dest_path"] = "/tmp/outside_nas.mp4"
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with pytest.raises(ValueError, match="File not under NAS"):
                job_tracking.validate_manifest_files(manifest)

    def test_validate_ignores_failed_manifest_items(self, test_manifest):
        """Failed import entries stay in manifest but are excluded from processing."""
        manifest, import_dir = test_manifest
        failed_entry = {
            "original_path": "/mnt/gopro/DCIM/100GOPRO/GX999999.MP4",
            "dest_path": str(import_dir / "DCIM/100GOPRO/GX999999.MP4"),
            "size_bytes": 123,
            "sha256_source": "abc",
            "verified": False,
            "status": "failed",
            "error": "copy failed",
        }
        manifest["files"].append(failed_entry)

        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            files = job_tracking.validate_manifest_files(manifest)
            assert len(files) == 2


class TestJobCreation:
    """Test job creation and validation."""
    
    def test_create_job_from_valid_manifest(self, test_manifest, clean_db):
        """Create a processing job from valid manifest."""
        manifest, import_dir = test_manifest
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                job = job_tracking.create_processing_job(TEST_IMPORT_ID)
                
                assert job.import_id == TEST_IMPORT_ID
                assert job.status == "pending"
                assert job.total_items == 2
                assert job.completed_items == 0
                assert job.id is not None
    
    def test_create_job_creates_items(self, test_manifest, clean_db):
        """Job creation includes all items."""
        manifest, import_dir = test_manifest
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                job = job_tracking.create_processing_job(TEST_IMPORT_ID)
                items = job_tracking.get_processing_job_items(job.id)
                
                assert len(items) == 2
                assert all(i.status == "pending" for i in items)
                assert all(i.job_id == job.id for i in items)

    def test_create_job_skips_fully_characterized_sha_matches(self, test_manifest, clean_db):
        """Items with existing fully characterized videos are skipped."""
        manifest, import_dir = test_manifest
        seeded_sha = manifest["files"][0]["sha256"]

        try:
            with SessionLocal() as db:
                db.add(
                    Video(
                        path="/mnt/nas/media/raw_media/existing/GX011241.MP4",
                        sha256=seeded_sha,
                        size_bytes=manifest["files"][0]["size_bytes"],
                        duration_s=1.0,
                        has_transcript=True,
                        has_scenes=True,
                        has_thumbs=True,
                    )
                )
                db.commit()

            with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
                with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                    job = job_tracking.create_processing_job(TEST_IMPORT_ID)
                    items = job_tracking.get_processing_job_items(job.id)
                    by_sha = {i.file_sha256: i for i in items}

                    assert by_sha[manifest["files"][0]["sha256"]].status == "skipped"
                    assert by_sha[manifest["files"][1]["sha256"]].status == "pending"

                    refreshed = job_tracking.get_processing_job(job.id)
                    assert refreshed.skipped_items == 1
        finally:
            with SessionLocal() as db:
                db.execute(
                    Video.__table__.delete().where(Video.sha256 == seeded_sha)
                )
                db.commit()
    
    def test_create_job_rejects_nas_not_mounted(self, test_manifest, clean_db):
        """Reject job creation if NAS not mounted."""
        with patch.object(job_tracking, 'verify_nas_mount', return_value=False):
            with pytest.raises(ValueError, match="NAS not mounted"):
                job_tracking.create_processing_job(TEST_IMPORT_ID)
    
    def test_create_job_rejects_duplicate_active(self, test_manifest, clean_db):
        """Reject duplicate active jobs for same import."""
        manifest, import_dir = test_manifest
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                # Create first job
                job1 = job_tracking.create_processing_job(TEST_IMPORT_ID)
                
                # Try to create duplicate
                with pytest.raises(ValueError, match="Active processing job"):
                    job_tracking.create_processing_job(TEST_IMPORT_ID)
    
    def test_create_job_allows_new_after_completion(self, test_manifest, clean_db):
        """Allow new job for same import after completion."""
        manifest, import_dir = test_manifest
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                # Create and complete first job
                job1 = job_tracking.create_processing_job(TEST_IMPORT_ID)
                job_tracking.update_job_status(job1.id, "completed")
                
                # Create new job for same import
                job2 = job_tracking.create_processing_job(TEST_IMPORT_ID)
                assert job2.id != job1.id
                assert job2.status == "pending"
    
    def test_create_job_with_options(self, test_manifest, clean_db):
        """Job creation includes options."""
        manifest, import_dir = test_manifest
        
        options = {"transcription_model": "base", "scene_threshold": 0.35}
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                job = job_tracking.create_processing_job(TEST_IMPORT_ID, options=options)
                
                assert job.options == options
    
    def test_create_job_transactional_rollback(self, test_manifest, clean_db):
        """Failed job creation rolls back all changes."""
        manifest, import_dir = test_manifest
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                # Mock db.commit() to raise error
                with patch('job_tracking.SessionLocal') as mock_session:
                    mock_db = MagicMock()
                    mock_db.scalar.return_value = None  # No existing job
                    mock_db.commit.side_effect = Exception("Test error")
                    mock_session.return_value.__enter__.return_value = mock_db
                    
                    with pytest.raises(ValueError):
                        job_tracking.create_processing_job(TEST_IMPORT_ID)
                    
                    # Verify rollback was called
                    mock_db.rollback.assert_called()


class TestJobOperations:
    """Test job state management operations."""
    
    def test_get_job(self, test_manifest, clean_db):
        """Retrieve a job by ID."""
        manifest, import_dir = test_manifest
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                job1 = job_tracking.create_processing_job(TEST_IMPORT_ID)
                job2 = job_tracking.get_processing_job(job1.id)
                
                assert job2.id == job1.id
                assert job2.import_id == TEST_IMPORT_ID
    
    def test_list_jobs_by_status(self, test_manifest, clean_db):
        """List jobs filtered by status."""
        manifest, import_dir = test_manifest
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                job1 = job_tracking.create_processing_job(TEST_IMPORT_ID)
                job_tracking.update_job_status(job1.id, "running")
                
                pending = job_tracking.list_processing_jobs(status="pending")
                running = job_tracking.list_processing_jobs(status="running")
                
                assert len(pending) == 0
                assert len(running) == 1
    
    def test_update_job_status(self, test_manifest, clean_db):
        """Update job status."""
        manifest, import_dir = test_manifest
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                job = job_tracking.create_processing_job(TEST_IMPORT_ID)
                
                updated = job_tracking.update_job_status(job.id, "running")
                assert updated.status == "running"
                assert updated.started_at is not None
    
    def test_update_job_item_status(self, test_manifest, clean_db):
        """Update individual item status."""
        manifest, import_dir = test_manifest
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                job = job_tracking.create_processing_job(TEST_IMPORT_ID)
                items = job_tracking.get_processing_job_items(job.id)
                
                # Update first item
                updated = job_tracking.update_job_item_status(
                    items[0].id,
                    "running",
                    stage="metadata"
                )
                
                assert updated.status == "running"
                assert updated.current_stage == "metadata"
                assert updated.attempt_count == 1
                assert updated.started_at is not None
    
    def test_update_job_counts(self, test_manifest, clean_db):
        """Recalculate job counts from items."""
        manifest, import_dir = test_manifest
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                job = job_tracking.create_processing_job(TEST_IMPORT_ID)
                items = job_tracking.get_processing_job_items(job.id)
                
                # Mark first item completed, second failed
                job_tracking.update_job_item_status(items[0].id, "completed")
                job_tracking.update_job_item_status(items[1].id, "failed", error="Test error")
                
                # Update counts
                updated = job_tracking.update_job_counts(job.id)
                
                assert updated.completed_items == 1
                assert updated.failed_items == 1
                assert updated.status == "completed_with_errors"
    
    def test_cancel_job(self, test_manifest, clean_db):
        """Cancel a processing job."""
        manifest, import_dir = test_manifest
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                job = job_tracking.create_processing_job(TEST_IMPORT_ID)
                
                cancelled = job_tracking.cancel_processing_job(job.id, reason="User cancelled")
                
                assert cancelled.status == "cancelled"
                assert cancelled.last_error == "User cancelled"
                
                # Verify items are skipped
                items = job_tracking.get_processing_job_items(job.id)
                assert all(i.status == "skipped" for i in items)

    def test_retry_failed_items(self, test_manifest, clean_db):
        """Retry failed items without touching successful items."""
        manifest, import_dir = test_manifest

        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                job = job_tracking.create_processing_job(TEST_IMPORT_ID)
                items = job_tracking.get_processing_job_items(job.id)

                job_tracking.update_job_item_status(items[0].id, "completed")
                job_tracking.update_job_item_status(items[1].id, "failed", error="Test error")

                result = job_tracking.retry_processing_items(job.id)
                assert result["retried_count"] == 1
                assert result["retried_item_ids"] == [items[1].id]

                updated_items = job_tracking.get_processing_job_items(job.id)
                by_id = {item.id: item for item in updated_items}
                assert by_id[items[0].id].status == "completed"
                assert by_id[items[1].id].status == "pending"


class TestStateTransitions:
    """Test valid and invalid state transitions."""
    
    def test_pending_to_running(self, test_manifest, clean_db):
        """Transition from pending to running."""
        manifest, import_dir = test_manifest
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                job = job_tracking.create_processing_job(TEST_IMPORT_ID)
                assert job.status == "pending"
                
                updated = job_tracking.update_job_status(job.id, "running")
                assert updated.status == "running"
    
    def test_running_to_completed(self, test_manifest, clean_db):
        """Transition from running to completed."""
        manifest, import_dir = test_manifest
        
        with patch.object(job_tracking, 'NAS_BASE', import_dir.parent):
            with patch.object(job_tracking, 'verify_nas_mount', return_value=True):
                job = job_tracking.create_processing_job(TEST_IMPORT_ID)
                job_tracking.update_job_status(job.id, "running")
                
                updated = job_tracking.update_job_status(job.id, "completed")
                assert updated.status == "completed"
                assert updated.finished_at is not None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
