"""
Persistent asynchronous import jobs.

Implements small in-process background import execution with PostgreSQL-backed
state so MCP requests can return quickly while copy/verify runs in background.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from threading import Event
from typing import Optional

from sqlalchemy import and_, select

from db import SessionLocal
from models import ImportJob
from removable_media_discovery import RemovableDevice, RemovableMediaDiscovery
from safe_media_import import DuplicateRecord, ImportManifest, SafeMediaImporter
from job_tracking import create_processing_job


logger = logging.getLogger(__name__)

ACTIVE_IMPORT_STATUSES = {"pending", "running", "paused"}


def _detach_import_job(db, job: ImportJob) -> ImportJob:
    db.expunge(job)
    return job


def _find_source_device(source_id: str) -> RemovableDevice:
    discovery = RemovableMediaDiscovery()
    devices = discovery.discover()
    device = next((d for d in devices if d.device_id == source_id), None)
    if not device:
        raise ValueError(f"Source device '{source_id}' is not currently available")
    return device


def _sync_job_counts(job: ImportJob, manifest: ImportManifest) -> None:
    job.total_files = manifest.total_files
    job.total_bytes = manifest.total_bytes
    job.completed_files = manifest.files_completed
    job.failed_files = manifest.files_failed
    job.duplicate_files = sum(1 for d in manifest.duplicates if d.reason != "metadata_match")


def create_import_job(
    source_id: str,
    project_id: Optional[str] = None,
    queue_characterization: bool = True,
    processing_options: Optional[dict] = None,
    selected_relative_paths: Optional[list[str]] = None,
) -> ImportJob:
    """Create an asynchronous import job and persist its initial manifest."""
    importer = SafeMediaImporter()
    manifest = importer.preview_import(
        source_id=source_id,
        project_id=project_id,
        check_duplicates=False,
        selected_relative_paths=selected_relative_paths,
    )
    importer._save_manifest(manifest)

    with SessionLocal() as db:
        existing = db.scalar(
            select(ImportJob).where(
                and_(
                    ImportJob.source_device_id == source_id,
                    ImportJob.status.in_(ACTIVE_IMPORT_STATUSES),
                )
            )
        )
        if existing:
            raise ValueError(
                f"An active import job already exists for source '{source_id}' (job #{existing.id})"
            )

        options: dict = {}
        options["preview"] = {
            "source_total_files": manifest.source_total_files,
            "source_total_bytes": manifest.source_total_bytes,
            "metadata_duplicates_skipped": manifest.metadata_duplicates_skipped,
            "candidate_new": manifest.candidate_new,
            "candidate_ambiguous": manifest.candidate_ambiguous,
        }
        if processing_options:
            options["processing_options"] = processing_options
        if selected_relative_paths:
            options["selected_relative_paths"] = list(selected_relative_paths)

        job = ImportJob(
            import_id=manifest.import_id,
            source_device_id=manifest.source_device_id,
            source_mount_point=manifest.source_mount_point,
            project_id=manifest.project_id,
            status="pending",
            queue_characterization=queue_characterization,
            options=options or None,
        )
        _sync_job_counts(job, manifest)
        db.add(job)
        db.commit()
        db.refresh(job)
        return _detach_import_job(db, job)


def request_import_job_action(
    *,
    job_id: int,
    action: str,
    reason: Optional[str] = None,
) -> ImportJob:
    """
    Request pause/cancel for an import job.

    Supported actions:
      - "pause": pending/running -> paused
      - "cancel": pending/running/paused -> cancelled
    """
    if action not in {"pause", "cancel"}:
        raise ValueError(f"Unsupported action: {action}")

    with SessionLocal() as db:
        job = db.get(ImportJob, job_id)
        if not job:
            raise ValueError(f"Import job not found: {job_id}")

        now = datetime.utcnow()
        message = reason or f"Operator requested {action}"
        if action == "pause":
            if job.status not in {"pending", "running"}:
                raise ValueError(f"Cannot pause job #{job_id} in status '{job.status}'")
            job.status = "paused"
            job.last_error = message
        else:
            if job.status in {"completed", "completed_with_errors", "failed", "cancelled"}:
                raise ValueError(f"Cannot cancel job #{job_id} in status '{job.status}'")
            job.status = "cancelled"
            job.last_error = message
            job.finished_at = now

        job.updated_at = now
        db.commit()
        db.refresh(job)
        return _detach_import_job(db, job)


def get_import_job(
    job_id: Optional[int] = None,
    import_id: Optional[str] = None,
) -> Optional[ImportJob]:
    """Get an import job by numeric ID or import UUID."""
    if job_id is None and not import_id:
        raise ValueError("Either job_id or import_id is required")

    with SessionLocal() as db:
        query = select(ImportJob)
        if job_id is not None:
            query = query.where(ImportJob.id == job_id)
        else:
            query = query.where(ImportJob.import_id == import_id)
        job = db.scalar(query)
        if not job:
            return None
        return _detach_import_job(db, job)


def get_import_manifest(import_id: str) -> ImportManifest:
    """Load a persisted import manifest."""
    manifest = SafeMediaImporter.load_manifest(import_id)
    if not manifest:
        raise ValueError(f"Import manifest not found: {import_id}")
    return manifest


def recover_interrupted_import_jobs() -> int:
    """Requeue jobs left in running state after restart."""
    with SessionLocal() as db:
        running_jobs = db.scalars(
            select(ImportJob).where(ImportJob.status == "running")
        ).all()
        for job in running_jobs:
            job.status = "pending"
            job.last_error = "Recovered after service restart"
        db.commit()
        return len(running_jobs)


def _claim_next_pending_job() -> Optional[int]:
    with SessionLocal() as db:
        job = db.execute(
            select(ImportJob)
            .where(ImportJob.status == "pending")
            .order_by(ImportJob.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).scalar_one_or_none()

        if not job:
            return None

        job.status = "running"
        if not job.started_at:
            job.started_at = datetime.utcnow()
        db.commit()
        return job.id


def _persist_manifest_progress(
    *,
    import_job_id: int,
    manifest: ImportManifest,
    status: Optional[str] = None,
    last_error: Optional[str] = None,
    processing_job_id: Optional[int] = None,
) -> None:
    with SessionLocal() as db:
        job = db.get(ImportJob, import_job_id)
        if not job:
            raise ValueError(f"Import job not found: {import_job_id}")

        _sync_job_counts(job, manifest)
        if status:
            job.status = status
            if status in {"completed", "completed_with_errors", "failed", "cancelled"}:
                job.finished_at = datetime.utcnow()
        if last_error is not None:
            job.last_error = last_error
        if processing_job_id is not None:
            job.processing_job_id = processing_job_id
        db.commit()


def _mark_import_job_failed(import_job_id: int, error_message: str) -> None:
    with SessionLocal() as db:
        job = db.get(ImportJob, import_job_id)
        if not job:
            raise ValueError(f"Import job not found: {import_job_id}")
        job.status = "failed"
        job.last_error = error_message
        job.finished_at = datetime.utcnow()
        db.commit()


def process_import_job(import_job_id: int) -> None:
    """Run one import job to completion (or terminal failure)."""
    with SessionLocal() as db:
        job = db.get(ImportJob, import_job_id)
        if not job:
            raise ValueError(f"Import job not found: {import_job_id}")
        import_id = job.import_id
        source_device_id = job.source_device_id
        queue_characterization = bool(job.queue_characterization)
        processing_options = (job.options or {}).get("processing_options") or {}

    manifest = SafeMediaImporter.load_manifest(import_id)
    if not manifest:
        raise ValueError(f"Import manifest not found for job #{import_job_id}: {import_id}")

    importer = SafeMediaImporter()
    source_device = _find_source_device(source_device_id)
    existing_hashes = importer._build_existing_hash_index(exclude_import_id=manifest.import_id)

    requested_stop: Optional[str] = None
    requested_reason: Optional[str] = None
    for record in manifest.files:
        with SessionLocal() as db:
            runtime_job = db.get(ImportJob, import_job_id)
            if runtime_job and runtime_job.status in {"paused", "cancelled"}:
                requested_stop = runtime_job.status
                requested_reason = runtime_job.last_error
                break

        dest_path = Path(record.dest_path)
        if record.status == "completed" and record.verified and dest_path.exists():
            continue
        if record.status == "skipped":
            continue

        record.original_path = str(Path(source_device.mount_point) / record.relative_path)
        source_sha256 = importer._calculate_sha256(Path(record.original_path))
        duplicate_location = existing_hashes.get(source_sha256)
        if duplicate_location:
            record.dest_path = duplicate_location
            record.sha256_source = source_sha256
            record.sha256 = source_sha256
            record.status = "skipped"
            record.verified = True
            if not any(
                dup.original_path == record.original_path and dup.sha256 == source_sha256
                for dup in manifest.duplicates
            ):
                manifest.duplicates.append(
                    DuplicateRecord(
                        original_path=record.original_path,
                        sha256=source_sha256,
                        existing_location=duplicate_location,
                        reason="exact_duplicate_hash",
                    )
                )
            importer._save_manifest(manifest)
            _persist_manifest_progress(import_job_id=import_job_id, manifest=manifest, status="running")
            continue

        record.status = "pending"
        record.error = None
        importer._copy_file_safe(record, source_device.mount_point, source_sha256=source_sha256)
        if record.status == "completed" and record.sha256:
            existing_hashes[record.sha256] = record.dest_path
        importer._save_manifest(manifest)
        _persist_manifest_progress(import_job_id=import_job_id, manifest=manifest, status="running")

    if requested_stop:
        importer._save_manifest(manifest)
        _persist_manifest_progress(
            import_job_id=import_job_id,
            manifest=manifest,
            status=requested_stop,
            last_error=requested_reason,
        )
        return

    final_status = "completed"
    if manifest.files_failed:
        final_status = "failed" if manifest.files_completed == 0 else "completed_with_errors"

    processing_job_id: Optional[int] = None
    final_error: Optional[str] = None
    if queue_characterization and manifest.files_completed > 0:
        try:
            processing_job = create_processing_job(
                manifest.import_id,
                options=processing_options or None,
            )
            processing_job_id = processing_job.id
        except ValueError as exc:
            final_error = str(exc)
            if final_status == "completed":
                final_status = "completed_with_errors"

    importer._save_manifest(manifest)
    _persist_manifest_progress(
        import_job_id=import_job_id,
        manifest=manifest,
        status=final_status,
        last_error=final_error,
        processing_job_id=processing_job_id,
    )


def run_import_worker_once() -> Optional[int]:
    """Claim and process one import job if available."""
    job_id = _claim_next_pending_job()
    if job_id is None:
        return None

    try:
        process_import_job(job_id)
    except Exception as exc:
        logger.exception("Import job %s failed", job_id)
        try:
            job = get_import_job(job_id=job_id)
            if not job:
                return job_id
            manifest = SafeMediaImporter.load_manifest(job.import_id)
            if manifest:
                _persist_manifest_progress(
                    import_job_id=job_id,
                    manifest=manifest,
                    status="failed",
                    last_error=str(exc),
                )
            else:
                _mark_import_job_failed(job_id, str(exc))
        except Exception:
            logger.exception("Failed to persist terminal failure for import job %s", job_id)
    return job_id


def run_import_worker_loop(stop_event: Event, poll_interval_seconds: float = 2.0) -> None:
    """Run import worker loop until stop_event is set."""
    while not stop_event.is_set():
        try:
            processed = run_import_worker_once()
            if processed is None:
                stop_event.wait(poll_interval_seconds)
        except Exception:
            logger.exception("Import worker loop error")
            stop_event.wait(poll_interval_seconds)
