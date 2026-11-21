from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy import BigInteger, CheckConstraint, String, Integer, Float, Boolean, ForeignKey, UniqueConstraint, Text, JSON
from sqlalchemy.dialects.postgresql import TIMESTAMP
from datetime import datetime
from typing import Optional

class Base(DeclarativeBase):
    pass

class Video(Base):
    __tablename__ = "videos"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    path: Mapped[str] = mapped_column(String, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)

    duration_s: Mapped[float | None] = mapped_column(Float)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    fps: Mapped[float | None] = mapped_column(Float)
    created_time: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=lambda: datetime.utcnow())

    has_transcript: Mapped[bool] = mapped_column(Boolean, default=lambda: False)
    has_scenes: Mapped[bool] = mapped_column(Boolean, default=lambda: False)
    has_thumbs: Mapped[bool] = mapped_column(Boolean, default=lambda: False)
    thumbnail_path: Mapped[str | None] = mapped_column(String, nullable=True)
    local_thumbnail_path: Mapped[str | None] = mapped_column(String, nullable=True)
    proxy_ready: Mapped[bool] = mapped_column(Boolean, default=lambda: False)
    proxy_path: Mapped[str | None] = mapped_column(String, nullable=True)
    local_proxy_path: Mapped[str | None] = mapped_column(String, nullable=True)
    project_title: Mapped[str | None] = mapped_column(String, nullable=True)  # legacy free-text tag; project_id is authoritative
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # Still images share this table: media_type 'video' (default) or 'image'.
    media_type: Mapped[str] = mapped_column(String, nullable=False, default="video", server_default="video")
    original_filename: Mapped[str | None] = mapped_column(String, nullable=True)
    source_label: Mapped[str | None] = mapped_column(String, nullable=True)
    capture_date: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    orientation: Mapped[int | None] = mapped_column(Integer, nullable=True)
    
    # Audio detection and transcription status
    has_audio_stream: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # None = not checked, True/False = result
    transcript_reason: Mapped[str] = mapped_column(String, default=lambda: "pending")  # pending | transcribed | no_audio_stream | extraction_failed
    
    # Review and classification status
    review_status: Mapped[str] = mapped_column(String, default=lambda: "unassigned")  # unassigned | assigned | reviewed | archived

    project = relationship("Project")
    clips = relationship("Clip", back_populates="video", cascade="all, delete-orphan")
    segments = relationship("TranscriptSegment", back_populates="video", cascade="all, delete-orphan")
    words = relationship("TranscriptWord", back_populates="video", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("sha256", name="uq_videos_sha256"),
        CheckConstraint("media_type IN ('video', 'image')", name="ck_videos_media_type"),
    )
    
    def __init__(self, **kwargs):
        """Initialize Video with defaults for string fields."""
        if 'has_transcript' not in kwargs:
            kwargs['has_transcript'] = False
        if 'has_scenes' not in kwargs:
            kwargs['has_scenes'] = False
        if 'has_thumbs' not in kwargs:
            kwargs['has_thumbs'] = False
        if 'proxy_ready' not in kwargs:
            kwargs['proxy_ready'] = False
        if 'transcript_reason' not in kwargs:
            kwargs['transcript_reason'] = "pending"
        if 'review_status' not in kwargs:
            kwargs['review_status'] = "unassigned"
        super().__init__(**kwargs)

class Clip(Base):
    __tablename__ = "clips"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"))

    start_s: Mapped[float] = mapped_column(Float, nullable=False)
    end_s: Mapped[float] = mapped_column(Float, nullable=False)
    kind: Mapped[str] = mapped_column(String, default="scene")  # future: highlight
    score: Mapped[float] = mapped_column(Float, default=0.0)
    thumb_path: Mapped[str | None] = mapped_column(String)

    video = relationship("Video", back_populates="clips")

class TranscriptSegment(Base):
    __tablename__ = "transcript_segments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"))

    start_s: Mapped[float] = mapped_column(Float, nullable=False)
    end_s: Mapped[float] = mapped_column(Float, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)

    video = relationship("Video", back_populates="segments")

class TranscriptWord(Base):
    __tablename__ = "transcript_words"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"))

    start_s: Mapped[float] = mapped_column(Float, nullable=False)
    end_s: Mapped[float] = mapped_column(Float, nullable=False)
    word: Mapped[str] = mapped_column(String, nullable=False)

    video = relationship("Video", back_populates="words")


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=lambda: datetime.utcnow())
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=lambda: datetime.utcnow(), onupdate=lambda: datetime.utcnow())

    scenes = relationship("ProjectScene", back_populates="project", cascade="all, delete-orphan", order_by="ProjectScene.sort_order")


class ProjectScene(Base):
    __tablename__ = "project_scenes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    script_text: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=lambda: datetime.utcnow())
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=lambda: datetime.utcnow(), onupdate=lambda: datetime.utcnow())

    project = relationship("Project", back_populates="scenes")
    clips = relationship("SceneClip", back_populates="scene", cascade="all, delete-orphan", order_by="SceneClip.sort_order")


class SceneClip(Base):
    __tablename__ = "scene_clips"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scene_id: Mapped[int] = mapped_column(ForeignKey("project_scenes.id", ondelete="CASCADE"), nullable=False)
    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id", ondelete="RESTRICT"), nullable=False)
    start_s: Mapped[float] = mapped_column(Float, nullable=False)
    end_s: Mapped[float] = mapped_column(Float, nullable=False)
    clip_type: Mapped[str] = mapped_column(String(16), nullable=False, default="B-roll")  # 'A-roll' | 'B-roll'
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=lambda: datetime.utcnow())

    scene = relationship("ProjectScene", back_populates="clips")
    video = relationship("Video")


class ProcessingJob(Base):
    """Track persistent processing jobs for video characterization."""
    __tablename__ = "processing_jobs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    
    # Link to import manifest
    import_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)  # UUID
    
    # Status tracking
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    # pending|running|completed|completed_with_errors|failed|cancelled
    
    # Timestamps
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=lambda: datetime.utcnow())
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    
    # Counts
    total_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    
    # Error tracking
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    
    # Options (JSON for future model selection, output formats, etc.)
    options: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    
    # Relationships
    items = relationship("ProcessingJobItem", back_populates="job", cascade="all, delete-orphan")
    
class ProcessingJobItem(Base):
    """Individual video file in a processing job with per-item tracking."""
    __tablename__ = "processing_job_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    
    # Link to job
    job_id: Mapped[int] = mapped_column(ForeignKey("processing_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    
    # Link to video (nullable until processed)
    video_id: Mapped[int | None] = mapped_column(ForeignKey("videos.id", ondelete="SET NULL"), nullable=True)
    
    # File information (from import manifest)
    file_path: Mapped[str] = mapped_column(String, nullable=False)  # NAS path
    original_path: Mapped[str | None] = mapped_column(String, nullable=True)  # From source device
    file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)  # From manifest
    
    # Status tracking
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    # pending|running|completed|failed|skipped
    
    # Current stage in processing
    current_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # metadata|transcription|scenes|thumbnails
    
    # Retry tracking
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    
    # Error tracking
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    
    # Timestamps
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    
    # Relationships
    job = relationship("ProcessingJob", back_populates="items")
    video = relationship("Video")
    
    __table_args__ = (
        UniqueConstraint("job_id", "file_path", name="uq_job_item_file"),
    )


class ImportJob(Base):
    """Persistent asynchronous import job."""
    __tablename__ = "import_jobs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    import_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True, index=True)
    source_device_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    source_mount_point: Mapped[str] = mapped_column(String, nullable=False)
    project_id: Mapped[str | None] = mapped_column(String(255), nullable=True)

    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    # pending|running|completed|completed_with_errors|failed|cancelled

    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=lambda: datetime.utcnow())
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        default=lambda: datetime.utcnow(),
        onupdate=lambda: datetime.utcnow(),
    )
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)

    total_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    completed_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    queue_characterization: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    processing_job_id: Mapped[int | None] = mapped_column(
        ForeignKey("processing_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )

    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    options: Mapped[dict | None] = mapped_column(JSON, nullable=True)
