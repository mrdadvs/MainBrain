"""
Processing job tracking for MainBrain VideoDB.

Provides persistent job storage and state management without requiring
external services like Celery or Redis.

All operations are transactional and read from verified import manifests.
"""

import json
from pathlib import Path
from datetime import datetime
from typing import Optional, List

from sqlalchemy import select, and_
from sqlalchemy.exc import IntegrityError

from db import SessionLocal
from models import ProcessingJob, ProcessingJobItem, Video
from safe_media_import import SafeMediaImporter


NAS_BASE = Path("/mnt/nas/media/raw_media")
NAS_MOUNT_SOURCE = "//192.168.1.3/media"  # Expected NAS source
MAX_PROCESSING_RETRIES = 3


def verify_nas_mount() -> bool:
    """Verify NAS is mounted at expected location with expected source."""
    importer = SafeMediaImporter()
    try:
        importer._verify_nas_mount(Path("/mnt/nas"))
        
        # Verify it's the SPECIFIC NAS share, not just any network mount
        with open("/proc/mounts") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2 and parts[1] == "/mnt/nas":
                    device = parts[0]
                    if device != NAS_MOUNT_SOURCE:
                        raise ValueError(
                            f"Wrong NAS mounted. Expected {NAS_MOUNT_SOURCE}, got {device}"
                        )
                    return True
        
        raise ValueError("NAS mount point not found in /proc/mounts")
    except ValueError:
        return False


def load_import_manifest(import_id: str) -> dict:
    """
    Load and parse an import manifest.
    
    Raises ValueError if manifest not found or invalid.
    """
    manifest_path = NAS_BASE / import_id / "import-manifest.json"
    
    if not manifest_path.exists():
        raise ValueError(f"Import manifest not found: {import_id}")
    
    try:
        with open(manifest_path) as f:
            manifest = json.load(f)
    except (json.JSONDecodeError, IOError) as e:
        raise ValueError(f"Failed to read manifest {import_id}: {e}")
    
    # Validate required fields
    required_fields = ["import_id", "source_device_id", "files"]
    for field in required_fields:
        if field not in manifest:
            raise ValueError(f"Invalid manifest {import_id}: missing '{field}'")
    
    return manifest


def validate_manifest_files(manifest: dict) -> List[dict]:
    """
    Validate that all files in manifest are present and verified.
    
    Returns list of valid file records.
    Raises ValueError if any files are invalid or missing.
    """
    valid_files = []
    
    for file_record in manifest.get("files", []):
        status = file_record.get("status")
        verified = file_record.get("verified")

        # Only queue verified, completed files. Failed files remain in manifest for audit.
        if status and status != "completed":
            continue
        if verified is False:
            continue

        sha256 = (
            file_record.get("sha256")
            or file_record.get("sha256_source")
            or file_record.get("sha256_dest")
        )
        if "dest_path" not in file_record or not sha256:
            raise ValueError(f"Invalid file record in manifest: {file_record}")
        
        dest_path = Path(file_record["dest_path"])

        # Verify file is under NAS
        if not str(dest_path).startswith(str(NAS_BASE)):
            raise ValueError(f"File not under NAS: {dest_path}")
        
        # Verify file exists
        if not dest_path.exists():
            raise ValueError(f"File not found: {dest_path}")
        
        normalized = dict(file_record)
        normalized["sha256"] = sha256
        valid_files.append(normalized)
    
    return valid_files


def create_processing_job(import_id: str, options: Optional[dict] = None) -> ProcessingJob:
    """
    Create a persistent processing job from a verified import manifest.
    
    Args:
        import_id: UUID of the import operation
        options: Optional dict for processing configuration (transcription model, etc.)
    
    Returns:
        ProcessingJob object
    
    Raises:
        ValueError: If manifest missing, invalid, files missing, or NAS not mounted
        IntegrityError: If active job already exists for this import
    """
    # Verify NAS is mounted
    if not verify_nas_mount():
        raise ValueError("NAS not mounted or not accessible")
    
    # Load and validate manifest
    manifest = load_import_manifest(import_id)
    valid_files = validate_manifest_files(manifest)
    
    if not valid_files:
        raise ValueError(f"No valid files in manifest {import_id}")
    
    with SessionLocal() as db:
        # Check for existing active job
        existing = db.scalar(
            select(ProcessingJob).where(
                and_(
                    ProcessingJob.import_id == import_id,
                    ProcessingJob.status.in_(["pending", "running"])
                )
            )
        )
        if existing:
            raise ValueError(
                f"Active processing job already exists for import {import_id}"
            )
        
        # Create job
        job = ProcessingJob(
            import_id=import_id,
            status="pending",
            total_items=len(valid_files),
            options=options or {}
        )
        db.add(job)
        db.flush()  # Get job.id for items
        
        # Create job items
        skipped_count = 0
        completed_count = 0
        for file_record in valid_files:
            existing_video = None
            sha256 = file_record.get("sha256")
            if sha256:
                existing_video = db.scalar(select(Video).where(Video.sha256 == sha256))

            item_status = "pending"
            item_video_id = None
            item_stage = None
            item_error = None
            item_finished_at = None
            if (
                existing_video
                and existing_video.has_transcript
                and existing_video.has_scenes
                and existing_video.has_thumbs
            ):
                item_status = "skipped"
                item_video_id = existing_video.id
                item_stage = "thumbnails"
                item_error = "Already fully characterized"
                item_finished_at = datetime.utcnow()
                skipped_count += 1

            item = ProcessingJobItem(
                job_id=job.id,
                file_path=file_record["dest_path"],
                original_path=file_record.get("original_path"),
                file_sha256=file_record.get("sha256"),
                status=item_status,
                video_id=item_video_id,
                current_stage=item_stage,
                error_message=item_error,
                finished_at=item_finished_at,
            )
            db.add(item)

        job.skipped_items = skipped_count
        job.completed_items = completed_count
        job.failed_items = 0
        if skipped_count == len(valid_files):
            job.status = "completed"
            job.finished_at = datetime.utcnow()
        
        try:
            db.commit()
            db.refresh(job)
            return job
        except IntegrityError as e:
            db.rollback()
            raise ValueError(f"Failed to create job (duplicate?): {e}")
        except Exception as e:
            db.rollback()
            raise ValueError(f"Failed to create job: {e}")


def get_processing_job(job_id: int) -> Optional[ProcessingJob]:
    """Get a processing job by ID."""
    with SessionLocal() as db:
        job = db.get(ProcessingJob, job_id)
        if job:
            # Detach from session to allow access outside context
            db.expunge(job)
        return job


def list_processing_jobs(
    status: Optional[str] = None,
    import_id: Optional[str] = None
) -> List[ProcessingJob]:
    """
    List processing jobs with optional filtering.
    
    Args:
        status: Filter by status (pending, running, completed, etc.)
        import_id: Filter by import ID
    
    Returns:
        List of ProcessingJob objects
    """
    with SessionLocal() as db:
        query = select(ProcessingJob)
        
        if status:
            query = query.where(ProcessingJob.status == status)
        if import_id:
            query = query.where(ProcessingJob.import_id == import_id)
        
        jobs = db.scalars(query).all()
        # Detach from session
        for job in jobs:
            db.expunge(job)
        return jobs


def get_processing_job_items(job_id: int) -> List[ProcessingJobItem]:
    """Get all items for a processing job."""
    with SessionLocal() as db:
        items = db.scalars(
            select(ProcessingJobItem).where(ProcessingJobItem.job_id == job_id)
        ).all()
        # Detach from session
        for item in items:
            db.expunge(item)
        return items


def update_job_status(
    job_id: int,
    status: str,
    error: Optional[str] = None
) -> ProcessingJob:
    """
    Update job status with optional error message.
    
    Args:
        job_id: Job ID
        status: New status
        error: Optional error message
    """
    with SessionLocal() as db:
        job = db.get(ProcessingJob, job_id)
        if not job:
            raise ValueError(f"Job not found: {job_id}")
        
        job.status = status
        if error:
            job.last_error = error
        
        if status == "running" and not job.started_at:
            job.started_at = datetime.utcnow()
        elif status in ["completed", "completed_with_errors", "failed", "cancelled"]:
            job.finished_at = datetime.utcnow()
        
        db.commit()
        db.refresh(job)
        return job


def update_job_item_status(
    item_id: int,
    status: str,
    stage: Optional[str] = None,
    video_id: Optional[int] = None,
    error: Optional[str] = None
) -> ProcessingJobItem:
    """
    Update job item status and progress.
    
    Args:
        item_id: Item ID
        status: New status (pending|running|completed|failed|skipped)
        stage: Current processing stage (metadata|transcription|scenes|thumbnails)
        video_id: VideoDB video ID (set after ingest)
        error: Optional error message
    """
    with SessionLocal() as db:
        item = db.get(ProcessingJobItem, item_id)
        if not item:
            raise ValueError(f"Item not found: {item_id}")
        
        item.status = status
        if stage:
            item.current_stage = stage
        if video_id:
            item.video_id = video_id
        if error:
            item.error_message = error
        
        if status == "running" and not item.started_at:
            item.started_at = datetime.utcnow()
            item.attempt_count += 1
        elif status in ["completed", "failed", "skipped"]:
            item.finished_at = datetime.utcnow()
        
        db.commit()
        db.refresh(item)
        return item


def update_job_counts(job_id: int) -> ProcessingJob:
    """
    Recalculate job counts from item statuses.
    
    Useful after bulk status updates.
    """
    with SessionLocal() as db:
        job = db.get(ProcessingJob, job_id)
        if not job:
            raise ValueError(f"Job not found: {job_id}")
        
        items = db.scalars(
            select(ProcessingJobItem).where(ProcessingJobItem.job_id == job_id)
        ).all()
        
        completed = sum(1 for i in items if i.status == "completed")
        failed = sum(1 for i in items if i.status == "failed")
        skipped = sum(1 for i in items if i.status == "skipped")
        
        job.completed_items = completed
        job.failed_items = failed
        job.skipped_items = skipped
        
        # Auto-update job status based on items
        pending = sum(1 for i in items if i.status == "pending")
        running = sum(1 for i in items if i.status == "running")
        
        if pending == 0 and running == 0:
            if failed == 0:
                job.status = "completed"
            elif completed == 0:
                job.status = "failed"
            else:
                job.status = "completed_with_errors"
        elif job.status == "pending" and (running > 0):
            job.status = "running"
        
        db.commit()
        db.refresh(job)
        return job


def cancel_processing_job(job_id: int, reason: Optional[str] = None) -> ProcessingJob:
    """
    Cancel a processing job.
    
    Only affects pending items. Running items are unaffected.
    """
    with SessionLocal() as db:
        job = db.get(ProcessingJob, job_id)
        if not job:
            raise ValueError(f"Job not found: {job_id}")
        
        # Cancel pending items
        items = db.scalars(
            select(ProcessingJobItem).where(
                and_(
                    ProcessingJobItem.job_id == job_id,
                    ProcessingJobItem.status == "pending"
                )
            )
        ).all()
        
        for item in items:
            item.status = "skipped"
            item.error_message = reason or "Job cancelled"
        
        job.status = "cancelled"
        if reason:
            job.last_error = reason
        
        db.commit()
        db.refresh(job)
        return job


def retry_processing_items(
    job_id: int,
    item_ids: Optional[List[int]] = None,
    max_retries: int = MAX_PROCESSING_RETRIES,
) -> dict:
    """
    Requeue failed items back to pending when below max retry count.

    Returns summary with retried and skipped item IDs.
    """
    with SessionLocal() as db:
        job = db.get(ProcessingJob, job_id)
        if not job:
            raise ValueError(f"Job not found: {job_id}")

        query = select(ProcessingJobItem).where(
            and_(
                ProcessingJobItem.job_id == job_id,
                ProcessingJobItem.status == "failed",
            )
        )
        if item_ids:
            query = query.where(ProcessingJobItem.id.in_(item_ids))

        failed_items = db.scalars(query).all()
        if not failed_items:
            return {
                "job_id": job_id,
                "retried_count": 0,
                "retried_item_ids": [],
                "skipped": [],
            }

        retried_item_ids: List[int] = []
        skipped: List[dict] = []
        for item in failed_items:
            if item.attempt_count >= max_retries:
                skipped.append(
                    {
                        "item_id": item.id,
                        "reason": f"max retries reached ({item.attempt_count}/{max_retries})",
                    }
                )
                continue

            item.status = "pending"
            item.current_stage = None
            item.error_message = None
            item.started_at = None
            item.finished_at = None
            retried_item_ids.append(item.id)

        if retried_item_ids:
            all_items = db.scalars(
                select(ProcessingJobItem).where(ProcessingJobItem.job_id == job_id)
            ).all()
            job.completed_items = sum(1 for i in all_items if i.status == "completed")
            job.failed_items = sum(1 for i in all_items if i.status == "failed")
            job.skipped_items = sum(1 for i in all_items if i.status == "skipped")
            job.status = "pending"
            job.finished_at = None
            job.last_error = None

        db.commit()
        return {
            "job_id": job_id,
            "retried_count": len(retried_item_ids),
            "retried_item_ids": retried_item_ids,
            "skipped": skipped,
        }
