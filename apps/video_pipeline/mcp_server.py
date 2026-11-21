#!/usr/bin/env python3
"""
MainBrain VideoDB MCP Server.

Exposes operations for:
- Removable media discovery and import preview/execution
- Import/processing job status and control
- VideoDB queries (videos, transcripts, clips, thumbnails)
"""

import logging
import re
import sys
import json
from typing import Optional
from pathlib import Path

from mcp.server import Server
from mcp.types import (
    Tool, TextContent, CallToolResult,
    ListToolsRequest, CallToolRequest, ListToolsResult
)

from db import SessionLocal
from models import (
    Video, Project, ProcessingJob, ProcessingJobItem,
    TranscriptSegment, TranscriptWord, Clip
)
from removable_media_discovery import RemovableMediaDiscovery
from safe_media_import import SafeMediaImporter
from job_tracking import (
    verify_nas_mount,
    create_processing_job,
    retry_processing_items,
)
from import_jobs import (
    create_import_job,
    get_import_job,
    get_import_manifest,
    request_import_job_action,
)

# Configure logging to stderr so stdout is reserved for MCP protocol
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    stream=sys.stderr
)
logger = logging.getLogger(__name__)

# Configuration
MAX_QUERY_LIMIT = 1000
DEFAULT_QUERY_LIMIT = 50
MAX_TRANSCRIPT_RESULTS = 100


def create_text_result(text: str, is_error: bool = False) -> CallToolResult:
    """Helper to create a tool result."""
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        is_error=is_error
    )


def list_import_sources_impl() -> CallToolResult:
    """List removable media devices with video counts."""
    try:
        discovery = RemovableMediaDiscovery()
        devices = discovery.discover()
        
        if not devices:
            return create_text_result("No removable media devices found")
        
        result_lines = ["Found {} device(s):".format(len(devices))]
        for device in devices:
            label = device.volume_label or device.device_id
            size_gb = device.total_video_bytes / (1024 ** 3)
            result_lines.append(
                f"  {device.device_id}: {label} "
                f"({device.total_video_files} videos, {size_gb:.1f} GB)"
            )
        
        return create_text_result("\n".join(result_lines))
    except Exception as e:
        logger.error(f"list_import_sources error: {e}", exc_info=True)
        return create_text_result(f"Error discovering devices: {str(e)}", is_error=True)


def preview_import_impl(
    source_id: str,
    selected_relative_paths: Optional[list[str]] = None,
) -> CallToolResult:
    """Preview import operation (read-only)."""
    if not source_id:
        return create_text_result("Error: source_id required", is_error=True)
    
    try:
        importer = SafeMediaImporter()
        manifest = importer.preview_import(
            source_id=source_id,
            selected_relative_paths=selected_relative_paths,
            check_duplicates=False,
        )
        nas_mounted = verify_nas_mount()

        candidates = [
            {
                "relative_path": f.relative_path,
                "filename": f.source_filename or Path(f.relative_path).name,
                "size_bytes": f.size_bytes,
                "recorded_at": f.source_mtime_iso,
                "candidate_reason": f.candidate_reason,
            }
            for f in manifest.files
        ]
        payload = {
            "source_id": source_id,
            "source_mount_point": manifest.source_mount_point,
            "nas_available": nas_mounted,
            "total_videos_on_card": manifest.source_total_files,
            "total_bytes_on_card": manifest.source_total_bytes,
            "metadata_duplicates_identified": manifest.metadata_duplicates_skipped,
            "new_or_ambiguous_candidates": manifest.total_files,
            "candidate_bytes_to_import": manifest.total_bytes,
            "candidate_new": manifest.candidate_new,
            "candidate_ambiguous": manifest.candidate_ambiguous,
            "selected_relative_paths": selected_relative_paths or [],
            "candidates": candidates,
            "status": "Read-only preview (no files copied)",
        }
        return create_text_result(json.dumps(payload, indent=2))
    except Exception as e:
        logger.error(f"preview_import error: {e}", exc_info=True)
        return create_text_result(f"Error previewing import: {str(e)}", is_error=True)


def execute_import_impl(
    source_id: str,
    project_id: Optional[str] = None,
    auto_queue_characterization: bool = True,
    selected_relative_paths: Optional[list[str]] = None,
) -> CallToolResult:
    """Create an asynchronous import job and return immediately."""
    if not source_id:
        return create_text_result("Error: source_id required", is_error=True)

    try:
        job = create_import_job(
            source_id=source_id,
            project_id=project_id,
            queue_characterization=bool(auto_queue_characterization),
            selected_relative_paths=selected_relative_paths,
        )
        payload = {
            "import_job_id": job.id,
            "import_id": job.import_id,
            "status": job.status,
            "source_device_id": job.source_device_id,
            "total_files": job.total_files,
            "total_bytes": job.total_bytes,
            "duplicate_files": job.duplicate_files,
            "auto_queue_characterization": job.queue_characterization,
            "selected_relative_paths": selected_relative_paths or [],
        }
        return create_text_result(json.dumps(payload, indent=2))
    except Exception as e:
        logger.error(f"execute_import error: {e}", exc_info=True)
        return create_text_result(f"Error creating import job: {str(e)}", is_error=True)


def control_import_job_impl(import_job_id: int, action: str, reason: Optional[str] = None) -> CallToolResult:
    """Pause or cancel import jobs safely."""
    if not isinstance(import_job_id, int):
        return create_text_result("Error: import_job_id must be an integer", is_error=True)
    if action not in {"pause", "cancel"}:
        return create_text_result("Error: action must be 'pause' or 'cancel'", is_error=True)

    try:
        job = request_import_job_action(job_id=import_job_id, action=action, reason=reason)
        payload = {
            "import_job_id": job.id,
            "import_id": job.import_id,
            "status": job.status,
            "last_error": job.last_error,
            "updated_at": job.updated_at.isoformat() if job.updated_at else None,
            "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        }
        return create_text_result(json.dumps(payload, indent=2))
    except Exception as e:
        logger.error(f"control_import_job error: {e}", exc_info=True)
        return create_text_result(f"Error controlling import job: {str(e)}", is_error=True)


def get_import_job_impl(
    import_job_id: Optional[int] = None,
    import_id: Optional[str] = None,
) -> CallToolResult:
    """Get import job status and progress."""
    if import_job_id is None and not import_id:
        return create_text_result("Error: import_job_id or import_id required", is_error=True)

    try:
        job = get_import_job(job_id=import_job_id, import_id=import_id)
        if not job:
            return create_text_result("Import job not found", is_error=True)

        pending_files = max(
            job.total_files - job.completed_files - job.failed_files - job.duplicate_files,
            0,
        )
        progress_pct = 0.0
        if job.total_files > 0:
            progress_pct = (
                job.completed_files + job.failed_files + job.duplicate_files
            ) / job.total_files * 100

        payload = {
            "import_job_id": job.id,
            "import_id": job.import_id,
            "status": job.status,
            "source_device_id": job.source_device_id,
            "source_mount_point": job.source_mount_point,
            "project_id": job.project_id,
            "created_at": job.created_at.isoformat() if job.created_at else None,
            "started_at": job.started_at.isoformat() if job.started_at else None,
            "finished_at": job.finished_at.isoformat() if job.finished_at else None,
            "progress": {
                "total_files": job.total_files,
                "completed_files": job.completed_files,
                "failed_files": job.failed_files,
                "pending_files": pending_files,
                "duplicate_files": job.duplicate_files,
                "percent_complete": round(progress_pct, 2),
            },
            "processing_job_id": job.processing_job_id,
            "last_error": job.last_error,
            "preview": (job.options or {}).get("preview"),
        }
        return create_text_result(json.dumps(payload, indent=2))
    except Exception as e:
        logger.error(f"get_import_job error: {e}", exc_info=True)
        return create_text_result(f"Error getting import job: {str(e)}", is_error=True)


def get_import_manifest_impl(import_id: str) -> CallToolResult:
    """Get persisted import manifest JSON."""
    if not import_id:
        return create_text_result("Error: import_id required", is_error=True)

    try:
        manifest = get_import_manifest(import_id)
        return create_text_result(json.dumps(manifest.to_dict(), indent=2))
    except Exception as e:
        logger.error(f"get_import_manifest error: {e}", exc_info=True)
        return create_text_result(f"Error getting import manifest: {str(e)}", is_error=True)


def create_processing_job_impl(import_id: str, options: Optional[dict] = None) -> CallToolResult:
    """Create characterization job from import manifest."""
    if not import_id:
        return create_text_result("Error: import_id required", is_error=True)

    try:
        job = create_processing_job(import_id=import_id, options=options)
        payload = {
            "job_id": job.id,
            "import_id": job.import_id,
            "status": job.status,
            "total_items": job.total_items,
        }
        return create_text_result(json.dumps(payload, indent=2))
    except Exception as e:
        logger.error(f"create_processing_job error: {e}", exc_info=True)
        return create_text_result(f"Error creating processing job: {str(e)}", is_error=True)


def retry_processing_items_impl(job_id: int, item_ids: Optional[list[int]] = None) -> CallToolResult:
    """Retry failed processing items for a job."""
    if not isinstance(job_id, int):
        return create_text_result("Error: job_id must be an integer", is_error=True)

    try:
        result = retry_processing_items(job_id=job_id, item_ids=item_ids)
        return create_text_result(json.dumps(result, indent=2))
    except Exception as e:
        logger.error(f"retry_processing_items error: {e}", exc_info=True)
        return create_text_result(f"Error retrying items: {str(e)}", is_error=True)


def list_processing_jobs_impl(status: Optional[str] = None) -> CallToolResult:
    """List processing jobs with optional status filter."""
    try:
        session = SessionLocal()
        query = session.query(ProcessingJob)
        
        if status:
            if status not in ["pending", "running", "paused", "completed", "completed_with_errors", "failed", "cancelled"]:
                session.close()
                return create_text_result(f"Invalid status: {status}", is_error=True)
            query = query.filter_by(status=status)
        
        jobs = query.order_by(ProcessingJob.id.desc()).limit(MAX_QUERY_LIMIT).all()
        
        if not jobs:
            session.close()
            msg = f"No jobs found" + (f" with status '{status}'" if status else "")
            return create_text_result(msg)
        
        result_lines = [f"Processing Jobs ({len(jobs)}):", "-" * 60]
        for job in jobs:
            result_lines.append(f"Job #{job.id}: {job.status.upper()}")
            import_id = job.options.get('import_id', 'N/A') if job.options else 'N/A'
            result_lines.append(f"  Import: {import_id}")
            result_lines.append(f"  Items: {job.completed_items}/{job.total_items} completed, {job.failed_items} failed")
            created_time = job.created_at.isoformat() if job.created_at else 'N/A'
            result_lines.append(f"  Created: {created_time}")
        
        session.close()
        return create_text_result("\n".join(result_lines))
    except Exception as e:
        logger.error(f"list_processing_jobs error: {e}", exc_info=True)
        return create_text_result(f"Error listing jobs: {str(e)}", is_error=True)


def get_processing_job_impl(job_id: int) -> CallToolResult:
    """Get detailed job information."""
    if not isinstance(job_id, int):
        return create_text_result("Error: job_id must be an integer", is_error=True)
    
    try:
        session = SessionLocal()
        job = session.get(ProcessingJob, job_id)
        
        if not job:
            session.close()
            return create_text_result(f"Job not found: {job_id}", is_error=True)
        
        items = session.query(ProcessingJobItem).filter_by(job_id=job_id).all()
        
        result_lines = [
            f"Job #{job.id} Details",
            "-" * 60,
            f"Status: {job.status.upper()}",
            f"Created: {job.created_at.isoformat() if job.created_at else 'N/A'}",
            f"Started: {job.started_at.isoformat() if job.started_at else 'N/A'}",
            f"Finished: {job.finished_at.isoformat() if job.finished_at else 'N/A'}",
            "",
            "Progress:",
            f"  Total: {job.total_items}",
            f"  Completed: {job.completed_items}",
            f"  Failed: {job.failed_items}",
            f"  Skipped: {job.skipped_items}",
            f"  Pending: {job.total_items - job.completed_items - job.failed_items - job.skipped_items}",
            "",
            "Items:",
        ]
        
        for item in items:
            item_line = f"  Item #{item.id}: {item.status.upper()}"
            if item.video_id:
                item_line += f" (Video #{item.video_id})"
            if item.error_message:
                item_line += f" - Error: {item.error_message[:50]}"
            result_lines.append(item_line)
        
        session.close()
        return create_text_result("\n".join(result_lines))
    except Exception as e:
        logger.error(f"get_processing_job error: {e}", exc_info=True)
        return create_text_result(f"Error getting job: {str(e)}", is_error=True)


def _normalize_title(title: str) -> str:
    """Same normalization as the project_id backfill migration (lowercase, letters and digits only)."""
    return re.sub(r"[^a-z0-9]", "", title.lower())


def _resolve_project_id(session, project_ref: str) -> Optional[int]:
    """Resolve a project filter to projects.id.

    Accepts a numeric projects.id or a project title. Titles match on the
    normalized form, so legacy tags such as 'digital_sky_light' resolve to
    'Digital Skylight'. Returns None when nothing matches and raises
    ValueError when a title matches more than one project.
    """
    ref = project_ref.strip()
    if ref.isdigit() and session.query(Project.id).filter(Project.id == int(ref)).first():
        return int(ref)

    key = _normalize_title(ref)
    if not key:
        return None
    matches = [p.id for p in session.query(Project).all() if _normalize_title(p.title) == key]
    if len(matches) > 1:
        raise ValueError(f"Project '{project_ref}' is ambiguous (ids: {matches})")
    return matches[0] if matches else None


def list_videos_impl(
    project_id: Optional[str] = None,
    review_status: Optional[str] = None,
    limit: int = DEFAULT_QUERY_LIMIT
) -> CallToolResult:
    """List videos with optional filtering."""
    try:
        # Validate limit
        limit = min(max(limit or DEFAULT_QUERY_LIMIT, 1), MAX_QUERY_LIMIT)
        
        # Validate review_status
        if review_status and review_status not in ["unassigned", "assigned", "reviewed", "archived"]:
            return create_text_result(f"Invalid review_status: {review_status}", is_error=True)
        
        session = SessionLocal()
        query = session.query(Video)
        
        # Apply filters
        if project_id:
            project_pk = _resolve_project_id(session, project_id)
            if project_pk is None:
                session.close()
                return create_text_result("No videos found")
            query = query.filter(Video.project_id == project_pk)
        
        if review_status:
            query = query.filter_by(review_status=review_status)
        
        videos = query.order_by(Video.id.desc()).limit(limit).all()
        
        if not videos:
            session.close()
            return create_text_result("No videos found")
        
        result_lines = [f"Videos ({len(videos)}):", "-" * 80]
        for v in videos:
            result_lines.append(f"Video #{v.id}: {Path(v.path).name}")
            duration = f"{v.duration_s:.2f}s" if v.duration_s is not None else "unknown"
            resolution = f"{v.width}x{v.height}" if v.width and v.height else "unknown"
            fps = f"{v.fps:.1f}fps" if v.fps is not None else "unknown fps"
            result_lines.append(f"  Duration: {duration} ({resolution} @ {fps})")
            audio_status = v.has_audio_stream if v.has_audio_stream is not None else '?'
            result_lines.append(
                f"  Audio: {audio_status} | Transcript: {v.has_transcript} | "
                f"Scenes: {v.has_scenes} | Thumbs: {v.has_thumbs}"
            )
            project_name = v.project.title if v.project else 'Unassigned'
            result_lines.append(f"  Review: {v.review_status} | Project: {project_name}")
        
        session.close()
        return create_text_result("\n".join(result_lines))
    except Exception as e:
        logger.error(f"list_videos error: {e}", exc_info=True)
        return create_text_result(f"Error listing videos: {str(e)}", is_error=True)


def search_transcripts_impl(query: str, limit: int = 20) -> CallToolResult:
    """Search transcript segments."""
    if not query or not query.strip():
        return create_text_result("Error: query is required", is_error=True)
    
    try:
        limit = min(max(limit or 20, 1), MAX_TRANSCRIPT_RESULTS)
        
        session = SessionLocal()
        query_lower = query.lower()
        
        # Search segments with case-insensitive substring match
        segments = session.query(TranscriptSegment).filter(
            TranscriptSegment.text.ilike(f"%{query_lower}%")
        ).order_by(TranscriptSegment.video_id, TranscriptSegment.start_s).limit(limit).all()
        
        if not segments:
            session.close()
            return create_text_result(f"No transcripts match: '{query}'")
        
        result_lines = [f"Transcript Search Results ({len(segments)}):", "-" * 80]
        for seg in segments:
            video = session.get(Video, seg.video_id)
            video_name = Path(video.path).name if video else '?'
            result_lines.append(f"Video #{seg.video_id}: {video_name}")
            result_lines.append(f"  [{seg.start_s:.2f}s - {seg.end_s:.2f}s]: {seg.text[:100]}")
        
        session.close()
        return create_text_result("\n".join(result_lines))
    except Exception as e:
        logger.error(f"search_transcripts error: {e}", exc_info=True)
        return create_text_result(f"Error searching transcripts: {str(e)}", is_error=True)


def list_video_clips_impl(video_id: int) -> CallToolResult:
    """List scene clips for a video."""
    if not isinstance(video_id, int):
        return create_text_result("Error: video_id must be an integer", is_error=True)
    
    try:
        session = SessionLocal()
        video = session.get(Video, video_id)
        
        if not video:
            session.close()
            return create_text_result(f"Video not found: {video_id}", is_error=True)
        
        clips = session.query(Clip).filter_by(video_id=video_id).order_by(Clip.start_s).all()
        
        result_lines = [
            f"Scene Clips for Video #{video_id}",
            "-" * 60,
            f"Video: {Path(video.path).name}",
            f"Duration: {video.duration_s:.2f}s",
            f"Clips: {len(clips)}",
            "",
        ]
        
        if clips:
            for clip in clips:
                duration = clip.end_s - clip.start_s
                result_lines.append(f"Clip #{clip.id}: {clip.start_s:.2f}s - {clip.end_s:.2f}s ({duration:.2f}s, score: {clip.score})")
                if clip.thumb_path:
                    result_lines.append(f"  Thumbnail: {Path(clip.thumb_path).name}")
        else:
            result_lines.append("No clips found")
        
        session.close()
        return create_text_result("\n".join(result_lines))
    except Exception as e:
        logger.error(f"list_video_clips error: {e}", exc_info=True)
        return create_text_result(f"Error listing clips: {str(e)}", is_error=True)


def get_video_details_impl(video_id: int) -> CallToolResult:
    """Get comprehensive video details."""
    if not isinstance(video_id, int):
        return create_text_result("Error: video_id must be an integer", is_error=True)
    
    try:
        session = SessionLocal()
        video = session.get(Video, video_id)
        
        if not video:
            session.close()
            return create_text_result(f"Video not found: {video_id}", is_error=True)
        
        segments = session.query(TranscriptSegment).filter_by(video_id=video_id).all()
        words = session.query(TranscriptWord).filter_by(video_id=video_id).all()
        clips = session.query(Clip).filter_by(video_id=video_id).all()
        
        audio_status = video.has_audio_stream if video.has_audio_stream is not None else '?'
        
        result_lines = [
            f"Video #{video_id} Details",
            "-" * 80,
            f"File: {video.path}",
            f"SHA256: {video.sha256}",
            f"Size: {video.size_bytes / (1024**2):.1f} MB",
            f"Ingested: {video.ingested_at.isoformat() if video.ingested_at else 'N/A'}",
            "",
            "Metadata:",
            f"  Duration: {video.duration_s:.2f}s",
            f"  Resolution: {video.width}x{video.height}",
            f"  Frame Rate: {video.fps:.2f} fps",
            f"  Created: {video.created_time.isoformat() if video.created_time else 'N/A'}",
            "",
            "Processing Status:",
            f"  Audio Stream: {audio_status}",
            f"  Transcript: {video.has_transcript} (reason: {video.transcript_reason})",
            f"    - Segments: {len(segments)}",
            f"    - Words: {len(words)}",
            f"  Scenes: {video.has_scenes}",
            f"    - Clips: {len(clips)}",
            f"  Thumbnails: {video.has_thumbs}",
            "",
            "Classification:",
            f"  Review Status: {video.review_status}",
            f"  Project: {video.project.title if video.project else 'Unassigned'}",
            "",
            "Thumbnails:",
            f"  Poster: /mnt/nas/media/derived/thumbs/{video.sha256}/poster.jpg",
        ]
        
        if clips:
            result_lines.append("  Clip Thumbs:")
            for clip in clips[:5]:
                result_lines.append(f"    Clip #{clip.id}: /mnt/nas/media/derived/thumbs/{video.sha256}/clip_{clip.id}.jpg")
        
        session.close()
        return create_text_result("\n".join(result_lines))
    except Exception as e:
        logger.error(f"get_video_details error: {e}", exc_info=True)
        return create_text_result(f"Error getting video details: {str(e)}", is_error=True)


# Tool definitions
TOOLS = [
    Tool(
        name="list_import_sources",
        description="List validated removable media devices with video counts",
        inputSchema={
            "type": "object",
            "properties": {},
            "required": []
        }
    ),
    Tool(
        name="preview_import",
        description="Preview incremental import with metadata duplicate screening (read-only)",
        inputSchema={
            "type": "object",
            "properties": {
                "source_id": {
                    "type": "string",
                    "description": "Device ID from list_import_sources"
                },
                "selected_relative_paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional relative paths on source device to preview explicitly",
                },
            },
            "required": ["source_id"]
        }
    ),
    Tool(
        name="execute_import",
        description="Start asynchronous verified import from a removable media source to NAS",
        inputSchema={
            "type": "object",
            "properties": {
                "source_id": {
                    "type": "string",
                    "description": "Device ID from list_import_sources",
                },
                "project_id": {
                    "type": "string",
                    "description": "Optional project identifier",
                },
                "auto_queue_characterization": {
                    "type": "boolean",
                    "description": "Queue characterization automatically after import",
                    "default": True,
                },
                "selected_relative_paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional explicit relative paths to import. If omitted, imports new/ambiguous candidates from metadata screening only.",
                },
            },
            "required": ["source_id"]
        }
    ),
    Tool(
        name="control_import_job",
        description="Pause or cancel an asynchronous import job safely",
        inputSchema={
            "type": "object",
            "properties": {
                "import_job_id": {
                    "type": "integer",
                    "description": "Import job ID returned by execute_import",
                },
                "action": {
                    "type": "string",
                    "enum": ["pause", "cancel"],
                    "description": "Control action to apply",
                },
                "reason": {
                    "type": "string",
                    "description": "Optional operator reason",
                },
            },
            "required": ["import_job_id", "action"]
        }
    ),
    Tool(
        name="get_import_job",
        description="Get asynchronous import job status and progress",
        inputSchema={
            "type": "object",
            "properties": {
                "import_job_id": {
                    "type": "integer",
                    "description": "Import job ID returned by execute_import",
                },
                "import_id": {
                    "type": "string",
                    "description": "Import UUID",
                },
            },
            "required": []
        }
    ),
    Tool(
        name="get_import_manifest",
        description="Retrieve import manifest JSON by import ID",
        inputSchema={
            "type": "object",
            "properties": {
                "import_id": {
                    "type": "string",
                    "description": "Import UUID",
                },
            },
            "required": ["import_id"]
        }
    ),
    Tool(
        name="list_processing_jobs",
        description="List processing jobs with status and progress",
        inputSchema={
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "description": "Filter by status",
                    "enum": ["pending", "running", "paused", "completed", "completed_with_errors", "failed", "cancelled"]
                }
            },
            "required": []
        }
    ),
    Tool(
        name="get_processing_job",
        description="Get detailed information about a specific processing job",
        inputSchema={
            "type": "object",
            "properties": {
                "job_id": {
                    "type": "integer",
                    "description": "Job ID"
                }
            },
            "required": ["job_id"]
        }
    ),
    Tool(
        name="create_processing_job",
        description="Create a characterization job from a verified import manifest",
        inputSchema={
            "type": "object",
            "properties": {
                "import_id": {
                    "type": "string",
                    "description": "Import UUID",
                },
                "options": {
                    "type": "object",
                    "description": "Optional processing options",
                },
            },
            "required": ["import_id"]
        }
    ),
    Tool(
        name="retry_processing_items",
        description="Retry failed characterization items for an existing processing job",
        inputSchema={
            "type": "object",
            "properties": {
                "job_id": {
                    "type": "integer",
                    "description": "Processing job ID",
                },
                "item_ids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "Optional subset of failed item IDs to retry",
                },
            },
            "required": ["job_id"]
        }
    ),
    Tool(
        name="list_videos",
        description="Query VideoDB records with optional filtering",
        inputSchema={
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "description": "Filter by project ID (numeric projects.id) or project title"},
                "review_status": {
                    "type": "string",
                    "description": "Filter by review status",
                    "enum": ["unassigned", "assigned", "reviewed", "archived"]
                },
                "limit": {"type": "integer", "description": f"Maximum results (default {DEFAULT_QUERY_LIMIT}, max {MAX_QUERY_LIMIT})"}
            },
            "required": []
        }
    ),
    Tool(
        name="search_transcripts",
        description="Search transcript segments for text content",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search text (case-insensitive, substring match)"},
                "limit": {"type": "integer", "description": f"Maximum results (default 20, max {MAX_TRANSCRIPT_RESULTS})"}
            },
            "required": ["query"]
        }
    ),
    Tool(
        name="list_video_clips",
        description="Get scene clips for a specific video",
        inputSchema={
            "type": "object",
            "properties": {
                "video_id": {"type": "integer", "description": "Video ID"}
            },
            "required": ["video_id"]
        }
    ),
    Tool(
        name="get_video_details",
        description="Get comprehensive details about a specific video",
        inputSchema={
            "type": "object",
            "properties": {
                "video_id": {"type": "integer", "description": "Video ID"}
            },
            "required": ["video_id"]
        }
    ),
]


def setup_server(server: Server):
    """Register request handlers for the MCP server."""
    from mcp.server import ServerRequestContext
    from pydantic import BaseModel
    from mcp.types import CallToolRequestParams
    
    class EmptyParams(BaseModel):
        pass
    
    async def handle_list_tools(context: ServerRequestContext, params: EmptyParams) -> ListToolsResult:
        """Handle tools/list requests."""
        logger.info("Listing available tools")
        return ListToolsResult(tools=TOOLS)
    
    async def handle_call_tool(context: ServerRequestContext, params: CallToolRequestParams) -> CallToolResult:
        """Handle tools/call requests."""
        tool_name = params.name
        arguments = params.arguments or {}
        
        logger.info(f"Calling tool: {tool_name} with args: {arguments}")
        
        try:
            if tool_name == "list_import_sources":
                return list_import_sources_impl()
            elif tool_name == "preview_import":
                return preview_import_impl(
                    arguments.get("source_id", ""),
                    arguments.get("selected_relative_paths"),
                )
            elif tool_name == "execute_import":
                return execute_import_impl(
                    arguments.get("source_id", ""),
                    arguments.get("project_id"),
                    arguments.get("auto_queue_characterization", True),
                    arguments.get("selected_relative_paths"),
                )
            elif tool_name == "control_import_job":
                return control_import_job_impl(
                    arguments.get("import_job_id"),
                    arguments.get("action", ""),
                    arguments.get("reason"),
                )
            elif tool_name == "get_import_job":
                return get_import_job_impl(
                    arguments.get("import_job_id"),
                    arguments.get("import_id"),
                )
            elif tool_name == "get_import_manifest":
                return get_import_manifest_impl(arguments.get("import_id", ""))
            elif tool_name == "list_processing_jobs":
                return list_processing_jobs_impl(arguments.get("status"))
            elif tool_name == "get_processing_job":
                return get_processing_job_impl(arguments.get("job_id"))
            elif tool_name == "create_processing_job":
                return create_processing_job_impl(
                    arguments.get("import_id", ""),
                    arguments.get("options"),
                )
            elif tool_name == "retry_processing_items":
                return retry_processing_items_impl(
                    arguments.get("job_id"),
                    arguments.get("item_ids"),
                )
            elif tool_name == "list_videos":
                return list_videos_impl(
                    arguments.get("project_id"),
                    arguments.get("review_status"),
                    arguments.get("limit", DEFAULT_QUERY_LIMIT)
                )
            elif tool_name == "search_transcripts":
                return search_transcripts_impl(
                    arguments.get("query", ""),
                    arguments.get("limit", 20)
                )
            elif tool_name == "list_video_clips":
                return list_video_clips_impl(arguments.get("video_id"))
            elif tool_name == "get_video_details":
                return get_video_details_impl(arguments.get("video_id"))
            else:
                return create_text_result(f"Unknown tool: {tool_name}", is_error=True)
        except Exception as e:
            logger.error(f"Error calling tool {tool_name}: {e}", exc_info=True)
            return create_text_result(f"Internal error: {str(e)}", is_error=True)
    
    server.add_request_handler("tools/list", EmptyParams, handle_list_tools)
    server.add_request_handler("tools/call", CallToolRequestParams, handle_call_tool)


async def main():
    """Start the MCP server."""
    from mcp.server.stdio import stdio_server
    
    server = Server("mainbrain-videodb-ro")
    server.instructions = "VideoDB access for ingest, processing, and search tools"
    setup_server(server)
    
    logger.info("Starting MainBrain VideoDB MCP Server")
    
    async with stdio_server() as (read_stream, write_stream):
        logger.info("MCP server ready, listening on stdio")
        init_options = server.create_initialization_options()
        await server.run(read_stream, write_stream, init_options)


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
