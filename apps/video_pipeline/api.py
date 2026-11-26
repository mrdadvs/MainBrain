"""
VideoDB Project API
-------------------
Run with:
    uvicorn api:app --host 0.0.0.0 --port 8502 --reload

All routes are prefixed /api.
Uses plain SQL via SQLAlchemy core — no async, no heavy ORM magic.
"""
import os
from datetime import date
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Literal, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, Session
from derived_media import NAS_THUMBS_ROOT, LOCAL_THUMBS_ROOT
from media_types import IMAGE_DEFAULT_DURATION_S, MAX_IMAGE_DURATION_S, MEDIA_TYPE_IMAGE, MEDIA_TYPE_VIDEO

load_dotenv()

DB_URL = os.getenv("MB_DB_URL")
if not DB_URL:
    raise RuntimeError("MB_DB_URL is not set (check .env)")

engine = create_engine(DB_URL, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

APP_DIR = Path(__file__).resolve().parent
THUMB_DIR = Path("/mnt/nas/media/derived/hit_thumbs")
POSTER_DIR = NAS_THUMBS_ROOT
VRBE_WEB_DIR = APP_DIR / "vrbe_web"
DERIVED_CACHE_HEADERS = {"Cache-Control": "public, max-age=31536000, immutable"}

app = FastAPI(title="VideoDB API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/vrbe", StaticFiles(directory=VRBE_WEB_DIR, html=True), name="vrbe")


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------

class ProjectCreate(BaseModel):
    title: str
    description: Optional[str] = None


class ProjectUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None


class SceneCreate(BaseModel):
    title: str
    script_text: Optional[str] = None
    notes: Optional[str] = None


class SceneUpdate(BaseModel):
    title: Optional[str] = None
    script_text: Optional[str] = None
    notes: Optional[str] = None
    sort_order: Optional[int] = None


class ClipAttach(BaseModel):
    video_id: int
    start_s: float
    end_s: float
    clip_type: str = "B-roll"   # "A-roll" | "B-roll"
    note: Optional[str] = None


class ReorderRequest(BaseModel):
    ids: list[int]


class SearchResultItem(BaseModel):
    video_id: int
    filename: str
    video_path: str
    duration_s: Optional[float]
    recorded_at: Optional[str]
    uploaded_at: Optional[str]
    clip_start_s: float
    clip_end_s: float
    transcript_match: Optional[str]
    thumbnail_url: Optional[str]
    proxy_url: Optional[str]
    proxy_ready: bool
    media_type: Literal["video", "image"] = "video"
    original_url: Optional[str] = None
    project_id: Optional[int] = None
    assigned_project_title: Optional[str] = None
    camera_type: Optional[str] = None
    processing_status: Literal["ready", "partial", "failed"] = "ready"
    file_size_bytes: Optional[int] = None
    # Which fields matched the search text. Empty when there is no query.
    match_fields: list[Literal["transcript", "filename"]] = []


class ClipDurationUpdate(BaseModel):
    duration_s: float


def _processing_status(
    transcript_reason: Optional[str],
    thumbnail_path: Optional[str],
    proxy_ready: bool,
    media_type: str = MEDIA_TYPE_VIDEO,
) -> str:
    if transcript_reason == "extraction_failed":
        return "failed"
    if media_type == MEDIA_TYPE_IMAGE:
        # Photos have no proxy or transcript; a thumbnail is their only derived output.
        return "ready" if thumbnail_path else "partial"
    if thumbnail_path and proxy_ready:
        return "ready"
    return "partial"


class VideoProjectAssign(BaseModel):
    project_id: Optional[int]  # null unassigns the video


class VideoProjectBulkAssign(BaseModel):
    video_ids: list[int]
    project_id: Optional[int]


class VideoIdsBody(BaseModel):
    video_ids: list[int]


class SearchResultsPage(BaseModel):
    page: int
    page_size: int
    total_results: int
    total_pages: int
    items: list[SearchResultItem]


# ---------------------------------------------------------------------------
# DB helper
# ---------------------------------------------------------------------------

def get_db() -> Session:
    return SessionLocal()


def _thumb_url(sha256: str | None, start_s: float | None) -> str | None:
    """Return deterministic hit-thumbnail URL for a clip."""
    if not sha256 or start_s is None:
        return None
    fname = f"{sha256}_hit_{int(float(start_s) * 100)}.jpg"
    return f"/thumbnails/{fname}"


FULL_CLIP_TOLERANCE_S = 0.01


def _is_full_clip(start_s, end_s, duration_s) -> bool:
    """True when a clip spans the whole video (0 → duration), within a small tolerance."""
    if duration_s is None:
        return False
    return abs(float(start_s)) < FULL_CLIP_TOLERANCE_S and abs(float(end_s) - float(duration_s)) < FULL_CLIP_TOLERANCE_S


def _image_clip_end(end_s: float | None) -> float:
    """Timeline duration for a still image clip. Non-positive means 'use the default'."""
    if end_s is None or end_s <= 0:
        return IMAGE_DEFAULT_DURATION_S
    if end_s > MAX_IMAGE_DURATION_S:
        raise HTTPException(status_code=400, detail=f"Image duration must be at most {MAX_IMAGE_DURATION_S:g} seconds")
    return float(end_s)


def _iso_date(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.isoformat()


def load_project(project_id: int, db: Session) -> dict | None:
    """
    Load one project with all its scenes and clips in a single query.
    Returns a nested dict ready for JSON serialisation, or None if not found.
    """
    rows = db.execute(text("""
        SELECT
            p.id            AS project_id,
            p.title         AS project_title,
            p.description   AS project_description,
            p.created_at    AS project_created_at,
            p.updated_at    AS project_updated_at,

            ps.id           AS scene_id,
            ps.sort_order   AS scene_order,
            ps.title        AS scene_title,
            ps.script_text,
            ps.notes,
            ps.updated_at   AS scene_updated_at,

            sc.id           AS clip_id,
            sc.video_id,
            sc.start_s,
            sc.end_s,
            sc.clip_type,
            sc.sort_order   AS clip_order,
            sc.note         AS clip_note,

            v.path          AS video_path,
            v.sha256,
            v.media_type,
            v.thumbnail_path
        FROM projects p
        LEFT JOIN project_scenes ps ON ps.project_id = p.id
        LEFT JOIN scene_clips sc    ON sc.scene_id = ps.id
        LEFT JOIN videos v          ON v.id = sc.video_id
        WHERE p.id = :id
        ORDER BY ps.sort_order ASC NULLS LAST,
                 sc.sort_order ASC NULLS LAST
    """), {"id": project_id}).mappings().all()

    if not rows:
        return None

    first = rows[0]
    project = {
        "id":          first["project_id"],
        "title":       first["project_title"],
        "description": first["project_description"],
        "created_at":  first["project_created_at"].isoformat() if first["project_created_at"] else None,
        "updated_at":  first["project_updated_at"].isoformat() if first["project_updated_at"] else None,
        "scenes":      [],
    }

    scenes: dict[int, dict] = {}
    for row in rows:
        if row["scene_id"] is None:
            continue

        sid = row["scene_id"]
        if sid not in scenes:
            scenes[sid] = {
                "id":           sid,
                "scene_order":  row["scene_order"],
                "title":        row["scene_title"],
                "script_text":  row["script_text"] or "",
                "notes":        row["notes"] or "",
                "updated_at":   row["scene_updated_at"].isoformat() if row["scene_updated_at"] else None,
                "clips":        [],
            }

        if row["clip_id"] is not None:
            is_image = row["media_type"] == MEDIA_TYPE_IMAGE
            if is_image:
                thumbnail_url = (
                    f"/api/vrbe/videos/{row['video_id']}/thumbnail" if row["thumbnail_path"] else None
                )
            else:
                thumbnail_url = _thumb_url(row["sha256"], row["start_s"])
            scenes[sid]["clips"].append({
                "id":            row["clip_id"],
                "video_id":      row["video_id"],
                "media_type":    row["media_type"],
                "start_seconds": row["start_s"],
                "end_seconds":   row["end_s"],
                "clip_type":     row["clip_type"],
                "sort_order":    row["clip_order"],
                "note":          row["clip_note"] or "",
                "thumbnail_url": thumbnail_url,
                "video_path":    row["video_path"],
            })

    project["scenes"] = list(scenes.values())
    return project


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/")
def root_redirect():
    return RedirectResponse(url="/vrbe/")


@app.get("/thumbnails/{filename}")
def get_thumbnail(filename: str):
    file_path = THUMB_DIR / filename
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return FileResponse(file_path, media_type="image/jpeg", headers=DERIVED_CACHE_HEADERS)


@app.get("/thumbs/{sha256}/{filename}")
def get_poster_thumbnail(sha256: str, filename: str):
    if filename != "poster.jpg":
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    local_path = LOCAL_THUMBS_ROOT / sha256 / filename
    file_path = local_path if local_path.exists() and local_path.is_file() else POSTER_DIR / sha256 / filename
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return FileResponse(file_path, media_type="image/jpeg", headers=DERIVED_CACHE_HEADERS)


@app.get("/api/vrbe/videos/{video_id}/thumbnail")
def get_video_thumbnail(video_id: int):
    with get_db() as db:
        row = db.execute(
            text(
                "SELECT thumbnail_path, local_thumbnail_path, has_thumbs "
                "FROM videos WHERE id = :id"
            ),
            {"id": video_id},
        ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Video not found")
    if not row["has_thumbs"] or not row["thumbnail_path"]:
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    file_path = None
    if row["local_thumbnail_path"]:
        local = Path(row["local_thumbnail_path"])
        if local.exists() and local.is_file():
            file_path = local
    if file_path is None:
        file_path = Path(row["thumbnail_path"])
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return FileResponse(file_path, media_type="image/jpeg", headers=DERIVED_CACHE_HEADERS)


@app.get("/api/vrbe/videos/{video_id}/proxy")
def get_video_proxy(video_id: int):
    with get_db() as db:
        row = db.execute(
            text(
                "SELECT id, proxy_ready, proxy_path, local_proxy_path "
                "FROM videos WHERE id = :id"
            ),
            {"id": video_id},
        ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Video not found")
    if not row["proxy_ready"] or not row["proxy_path"]:
        raise HTTPException(status_code=404, detail="Proxy unavailable")
    video_path = None
    if row["local_proxy_path"]:
        local = Path(row["local_proxy_path"])
        if local.exists() and local.is_file():
            video_path = local
    if video_path is None:
        video_path = Path(row["proxy_path"])
    if not video_path.exists() or not video_path.is_file():
        raise HTTPException(status_code=404, detail="Proxy unavailable")
    return FileResponse(
        video_path,
        media_type="video/mp4",
        headers={**DERIVED_CACHE_HEADERS, "Accept-Ranges": "bytes"},
    )


IMAGE_MIME_BY_SUFFIX = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}


@app.get("/api/vrbe/videos/{video_id}/original")
def get_image_original(video_id: int):
    """Serve the full-resolution photo from NAS. Only for media_type='image' rows."""
    with get_db() as db:
        row = db.execute(
            text("SELECT path, media_type FROM videos WHERE id = :id"),
            {"id": video_id},
        ).mappings().first()
    if row is None or row["media_type"] != MEDIA_TYPE_IMAGE:
        raise HTTPException(status_code=404, detail="Image not found")
    source = Path(row["path"])
    mime = IMAGE_MIME_BY_SUFFIX.get(source.suffix.lower())
    if mime is None or not source.is_file():
        raise HTTPException(status_code=404, detail="Image not found")
    return FileResponse(source, media_type=mime, headers=DERIVED_CACHE_HEADERS)


DatePreset = Literal["today", "last_week", "last_month", "six_months", "last_year", "forever"]
CameraFilter = Literal["all", "drone", "gopro", "sony", "other"]
MediaFilter = Literal["all", "video", "image"]
SortOption = Literal["recorded_desc", "recorded_asc", "size_desc", "size_asc", "duration_desc", "duration_asc"]

# Every ORDER BY ends with a unique id so offset paging stays stable across batches.
SORT_ORDER_SQL = {
    "recorded_desc": "COALESCE(v.created_time, v.ingested_at) DESC, v.id DESC",
    "recorded_asc": "COALESCE(v.created_time, v.ingested_at) ASC, v.id ASC",
    "size_desc": "v.size_bytes DESC, v.id DESC",
    "size_asc": "v.size_bytes ASC, v.id ASC",
    # Photos have no duration, so they sort last in both directions.
    "duration_desc": "v.duration_s DESC NULLS LAST, v.id DESC",
    "duration_asc": "v.duration_s ASC NULLS LAST, v.id ASC",
}

# Window per preset. Used for both recording date (videos.created_time) and
# upload/import date (videos.ingested_at).
DATE_PRESET_WINDOWS = {
    "last_week": "7 days",
    "last_month": "1 month",
    "six_months": "6 months",
    "last_year": "1 year",
}


def _like_pattern(term: str) -> str:
    """Case-insensitive contains-pattern for ILIKE ... ESCAPE '!'."""
    escaped = term.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    return f"%{escaped}%"

# Camera is derived from the filename and folder only (no media reads), so it
# is computed in SQL at query time. Order matters: first match wins.
_BASENAME_SQL = "regexp_replace(v.path, '^.*/', '')"
CAMERA_KIND_SQL = f"""CASE
    WHEN {_BASENAME_SQL} ~* '^DJI' THEN 'drone'
    WHEN {_BASENAME_SQL} ~* '^G[XHP][0-9]' OR v.path LIKE '%/100GOPRO/%' THEN 'gopro'
    WHEN v.path LIKE '%/M4ROOT/%' OR {_BASENAME_SQL} ~* '^C[0-9]{{4}}\\.MP4$' OR {_BASENAME_SQL} ~* '^DSC[0-9]' THEN 'sony'
    ELSE 'other'
END"""


@app.get("/api/vrbe/search", response_model=SearchResultsPage)
def search_vrbe(
    query: Optional[str] = Query(default=None),
    recorded_from: Optional[date] = Query(default=None),
    recorded_to: Optional[date] = Query(default=None),
    uploaded_from: Optional[date] = Query(default=None),
    uploaded_to: Optional[date] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=24, ge=1, le=96),
    project_id: Optional[int] = Query(default=None),
    unassigned: bool = Query(default=False),
    recorded_preset: DatePreset = Query(default="forever"),
    uploaded_preset: DatePreset = Query(default="forever"),
    camera: CameraFilter = Query(default="all"),
    media: MediaFilter = Query(default="all"),
    sort: SortOption = Query(default="recorded_desc"),
    # Browser's local midnight for the "today" preset, as an ISO datetime with a UTC offset.
    today_start: Optional[datetime] = Query(default=None),
):
    if unassigned and project_id is not None:
        raise HTTPException(status_code=400, detail="project_id and unassigned are mutually exclusive")
    if today_start is not None and today_start.tzinfo is None:
        raise HTTPException(status_code=400, detail="today_start must include a timezone offset")

    cleaned_query = (query or "").strip().lower()
    query_terms = [t for t in cleaned_query.split() if t]

    params: dict = {
        "limit": page_size,
        "offset": (page - 1) * page_size,
    }

    # Thumbnails, proxies and transcripts are not required for discovery;
    # partially processed videos show a status instead of disappearing.
    # Photos have no duration, so they are admitted by media_type instead.
    where_clauses = [
        "(v.duration_s IS NOT NULL OR v.media_type = 'image')",
    ]
    if media != "all":
        where_clauses.append("v.media_type = :media_type")
        params["media_type"] = media

    if recorded_from is not None:
        where_clauses.append("v.created_time::date >= :recorded_from")
        params["recorded_from"] = recorded_from
    if recorded_to is not None:
        where_clauses.append("v.created_time::date <= :recorded_to")
        params["recorded_to"] = recorded_to
    if recorded_preset == "today":
        # Local midnight through now. The server clock is UTC, so the browser supplies its midnight.
        params["day_start"] = today_start or datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        where_clauses.append("v.created_time >= :day_start AND v.created_time <= now()")
    elif recorded_preset in DATE_PRESET_WINDOWS:
        # Videos without a recording date are excluded by any preset other than Forever.
        where_clauses.append("v.created_time >= now() - CAST(:recorded_window AS interval)")
        params["recorded_window"] = DATE_PRESET_WINDOWS[recorded_preset]
    if uploaded_preset == "today":
        params["day_start"] = today_start or datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        where_clauses.append("v.ingested_at >= :day_start AND v.ingested_at <= now()")
    elif uploaded_preset in DATE_PRESET_WINDOWS:
        # Videos without an import date are excluded by any preset other than Forever.
        where_clauses.append("v.ingested_at >= now() - CAST(:uploaded_window AS interval)")
        params["uploaded_window"] = DATE_PRESET_WINDOWS[uploaded_preset]
    if uploaded_from is not None:
        where_clauses.append("v.ingested_at::date >= :uploaded_from")
        params["uploaded_from"] = uploaded_from
    if uploaded_to is not None:
        where_clauses.append("v.ingested_at::date <= :uploaded_to")
        params["uploaded_to"] = uploaded_to
    if project_id is not None:
        where_clauses.append("v.project_id = :project_id")
        params["project_id"] = project_id
    if unassigned:
        where_clauses.append("v.project_id IS NULL")
    if camera != "all":
        where_clauses.append(f"({CAMERA_KIND_SQL}) = :camera")
        params["camera"] = camera

    hits_cte = ""
    hits_join = ""
    hits_filter = ""
    transcript_hit_sql = "FALSE"
    filename_hit_sql = "FALSE"
    select_hit_cols = """
        NULL::double precision AS clip_start_s,
        NULL::double precision AS clip_end_s,
        (
            SELECT ts.text
            FROM transcript_segments ts
            WHERE ts.video_id = v.id
            ORDER BY ts.start_s ASC
            LIMIT 1
        ) AS transcript_match,
    """

    if query_terms:
        # Each term is a case-insensitive partial match against transcript words,
        # the stored file name, and the original file name (photos). A video
        # matching several fields still produces a single row.
        term_params = {f"term_{i}": _like_pattern(term) for i, term in enumerate(query_terms)}
        params.update(term_params)
        word_sql = " OR ".join(f"tw.word ILIKE :{name} ESCAPE '!'" for name in term_params)
        filename_sql = " OR ".join(
            f"{_BASENAME_SQL} ILIKE :{name} ESCAPE '!' OR COALESCE(v.original_filename, '') ILIKE :{name} ESCAPE '!'"
            for name in term_params
        )
        hits_cte = f"""
            WITH word_hits AS (
                SELECT
                    tw.video_id,
                    MIN(tw.start_s) AS clip_start_s,
                    MAX(tw.end_s) AS clip_end_s
                FROM transcript_words tw
                WHERE {word_sql}
                GROUP BY tw.video_id
            )
        """
        hits_join = "LEFT JOIN word_hits wh ON wh.video_id = v.id"
        transcript_hit_sql = "(wh.video_id IS NOT NULL)"
        filename_hit_sql = f"({filename_sql})"
        hits_filter = f"AND (wh.video_id IS NOT NULL OR {filename_hit_sql})"
        select_hit_cols = f"""
            wh.clip_start_s,
            wh.clip_end_s,
            COALESCE(
                (
                    SELECT ts.text
                    FROM transcript_segments ts
                    WHERE ts.video_id = v.id
                      AND ts.start_s <= wh.clip_start_s + 8
                      AND ts.end_s >= wh.clip_start_s - 8
                    ORDER BY ts.start_s ASC
                    LIMIT 1
                ),
                (
                    SELECT ts2.text
                    FROM transcript_segments ts2
                    WHERE ts2.video_id = v.id
                    ORDER BY ts2.start_s ASC
                    LIMIT 1
                )
            ) AS transcript_match,
        """
    where_sql = " AND ".join(where_clauses)

    search_sql = f"""
        {hits_cte}
        SELECT
            v.id AS video_id,
            v.path AS video_path,
            v.sha256,
            v.media_type,
            v.duration_s,
            v.created_time,
            v.ingested_at,
            v.thumbnail_path,
            v.proxy_ready,
            v.transcript_reason,
            v.project_id,
            p.title AS assigned_project_title,
            v.size_bytes AS file_size_bytes,
            {CAMERA_KIND_SQL} AS camera_type,
            {select_hit_cols}
            {transcript_hit_sql} AS transcript_hit,
            {filename_hit_sql} AS filename_hit,
            COUNT(*) OVER() AS total_count
        FROM videos v
        LEFT JOIN projects p ON p.id = v.project_id
        {hits_join}
        WHERE {where_sql}
        {hits_filter}
        ORDER BY {SORT_ORDER_SQL[sort]}
        LIMIT :limit OFFSET :offset
    """

    with get_db() as db:
        rows = db.execute(text(search_sql), params).mappings().all()

    total_results = int(rows[0]["total_count"]) if rows else 0
    total_pages = (total_results + page_size - 1) // page_size if total_results else 0

    items: list[SearchResultItem] = []
    for row in rows:
        is_image = row["media_type"] == MEDIA_TYPE_IMAGE
        clip_start = float(row["clip_start_s"] if row["clip_start_s"] is not None else 0.0)
        if row["clip_end_s"] is not None:
            clip_end = float(row["clip_end_s"])
        elif is_image:
            clip_end = clip_start + IMAGE_DEFAULT_DURATION_S
        else:
            clip_end = min(float(row["duration_s"]), clip_start + 12.0)
        thumb_url = (
            f"/api/vrbe/videos/{row['video_id']}/thumbnail"
            if row["thumbnail_path"]
            else None
        )
        source_path = Path(row["video_path"])
        proxy_ready = bool(row["proxy_ready"])
        proxy_url = f"/api/vrbe/videos/{row['video_id']}/proxy" if proxy_ready else None
        match_fields: list[str] = []
        if row["transcript_hit"]:
            match_fields.append("transcript")
        if row["filename_hit"]:
            match_fields.append("filename")
        items.append(
            SearchResultItem(
                video_id=int(row["video_id"]),
                filename=source_path.name,
                video_path=row["video_path"],
                duration_s=float(row["duration_s"]) if row["duration_s"] is not None else None,
                file_size_bytes=int(row["file_size_bytes"]) if row["file_size_bytes"] is not None else None,
                recorded_at=_iso_date(row["created_time"]),
                uploaded_at=_iso_date(row["ingested_at"]),
                clip_start_s=clip_start,
                clip_end_s=max(clip_start + 0.25, clip_end),
                transcript_match=row["transcript_match"],
                match_fields=match_fields,
                thumbnail_url=thumb_url,
                proxy_url=proxy_url,
                proxy_ready=proxy_ready,
                media_type=row["media_type"],
                original_url=f"/api/vrbe/videos/{row['video_id']}/original" if is_image else None,
                project_id=row["project_id"],
                assigned_project_title=row["assigned_project_title"],
                camera_type=row["camera_type"],
                processing_status=_processing_status(
                    row["transcript_reason"], row["thumbnail_path"], proxy_ready, row["media_type"]
                ),
            )
        )

    return SearchResultsPage(
        page=page,
        page_size=page_size,
        total_results=total_results,
        total_pages=total_pages,
        items=items,
    )


# --- Video project assignment ---

def _load_video_detail(video_id: int, db: Session) -> dict | None:
    row = db.execute(text("""
        SELECT v.id, v.path, v.media_type, v.duration_s, v.created_time, v.ingested_at,
               v.review_status, v.thumbnail_path, v.proxy_ready,
               v.project_id, p.title AS assigned_project_title
        FROM videos v
        LEFT JOIN projects p ON p.id = v.project_id
        WHERE v.id = :video_id
    """), {"video_id": video_id}).mappings().first()
    if row is None:
        return None

    proxy_ready = bool(row["proxy_ready"])
    is_image = row["media_type"] == MEDIA_TYPE_IMAGE
    return {
        "video_id":               row["id"],
        "filename":               Path(row["path"]).name,
        "video_path":             row["path"],
        "media_type":             row["media_type"],
        "duration_s":             float(row["duration_s"]) if row["duration_s"] is not None else None,
        "recorded_at":            _iso_date(row["created_time"]),
        "uploaded_at":            _iso_date(row["ingested_at"]),
        "review_status":          row["review_status"],
        "thumbnail_url":          f"/api/vrbe/videos/{row['id']}/thumbnail" if row["thumbnail_path"] else None,
        "proxy_url":              f"/api/vrbe/videos/{row['id']}/proxy" if proxy_ready else None,
        "original_url":           f"/api/vrbe/videos/{row['id']}/original" if is_image else None,
        "proxy_ready":            proxy_ready,
        "project_id":             row["project_id"],
        "assigned_project_title": row["assigned_project_title"],
    }


@app.get("/api/videos/{video_id}")
def get_video(video_id: int):
    with get_db() as db:
        video = _load_video_detail(video_id, db)
    if video is None:
        raise HTTPException(status_code=404, detail="Video not found")
    return video


@app.put("/api/videos/{video_id}/project")
def assign_video_project(video_id: int, body: VideoProjectAssign):
    with get_db() as db:
        if body.project_id is not None:
            project_exists = db.execute(
                text("SELECT 1 FROM projects WHERE id = :id"), {"id": body.project_id}
            ).scalar()
            if not project_exists:
                raise HTTPException(status_code=404, detail="Project not found")

        result = db.execute(
            text("UPDATE videos SET project_id = :project_id WHERE id = :video_id"),
            {"project_id": body.project_id, "video_id": video_id},
        )
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Video not found")
        db.commit()
        video = _load_video_detail(video_id, db)

    return video


@app.put("/api/videos/project-assignments")
def bulk_assign_video_projects(body: VideoProjectBulkAssign):
    """Assign many videos to one project (or unassign them) in a single transaction.

    Project assignment never touches scene_clips.
    """
    video_ids = list(dict.fromkeys(body.video_ids))
    if not video_ids:
        raise HTTPException(status_code=400, detail="No videos selected")
    with get_db() as db:
        title = None
        if body.project_id is not None:
            title = db.execute(
                text("SELECT title FROM projects WHERE id = :id"), {"id": body.project_id}
            ).scalar()
            if title is None:
                raise HTTPException(status_code=404, detail="Project not found")

        found = set(
            db.execute(
                text("SELECT id FROM videos WHERE id = ANY(:ids)"), {"ids": video_ids}
            ).scalars().all()
        )
        missing = [vid for vid in video_ids if vid not in found]
        if missing:
            raise HTTPException(
                status_code=404,
                detail=f"Video not found: {', '.join(str(v) for v in missing[:10])}",
            )

        db.execute(
            text("UPDATE videos SET project_id = :project_id WHERE id = ANY(:ids)"),
            {"project_id": body.project_id, "ids": video_ids},
        )
        db.commit()

    return {
        "updated_count": len(video_ids),
        "project_id": body.project_id,
        "assigned_project_title": title,
    }


@app.post("/api/videos/project-assignments/lookup")
def lookup_video_project_assignments(body: VideoIdsBody):
    """Assigned project for each requested video; used to summarise multi-selections."""
    video_ids = list(dict.fromkeys(body.video_ids))
    if not video_ids:
        return {"items": []}
    with get_db() as db:
        rows = db.execute(text("""
            SELECT v.id AS video_id, v.project_id, p.title AS assigned_project_title
            FROM videos v
            LEFT JOIN projects p ON p.id = v.project_id
            WHERE v.id = ANY(:ids)
            ORDER BY v.id
        """), {"ids": video_ids}).mappings().all()
    return {"items": [dict(row) for row in rows]}


@app.get("/api/videos/{video_id}/usage")
def get_video_usage(video_id: int):
    """Where a video is used in project scenes. Distinct from its assigned project."""
    with get_db() as db:
        video = _load_video_detail(video_id, db)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        rows = db.execute(text("""
            SELECT p.id AS project_id, p.title AS project_title,
                   ps.id AS scene_id, ps.title AS scene_title,
                   sc.id AS scene_clip_id, sc.start_s, sc.end_s
            FROM scene_clips sc
            JOIN project_scenes ps ON ps.id = sc.scene_id
            JOIN projects p ON p.id = ps.project_id
            WHERE sc.video_id = :video_id
            ORDER BY p.title, p.id, ps.sort_order, ps.id, sc.sort_order, sc.id
        """), {"video_id": video_id}).mappings().all()

    return {
        "video_id": video_id,
        "assigned_project_id": video["project_id"],
        "assigned_project_title": video["assigned_project_title"],
        "usages": [
            {
                "project_id": row["project_id"],
                "project_title": row["project_title"],
                "scene_id": row["scene_id"],
                "scene_title": row["scene_title"],
                "scene_clip_id": row["scene_clip_id"],
                "start_s": float(row["start_s"]),
                "end_s": float(row["end_s"]),
            }
            for row in rows
        ],
    }


@app.get("/api/projects")
def list_projects():
    with get_db() as db:
        rows = db.execute(text("""
            SELECT p.id, p.title, p.description, p.updated_at,
                   COUNT(ps.id) AS scene_count
            FROM projects p
            LEFT JOIN project_scenes ps ON ps.project_id = p.id
            GROUP BY p.id
            ORDER BY p.updated_at DESC
        """)).mappings().all()

    return [
        {
            "id":          r["id"],
            "title":       r["title"],
            "description": r["description"],
            "updated_at":  r["updated_at"].isoformat() if r["updated_at"] else None,
            "scene_count": r["scene_count"],
        }
        for r in rows
    ]


@app.post("/api/projects", status_code=201)
def create_project(body: ProjectCreate):
    with get_db() as db:
        row = db.execute(text("""
            INSERT INTO projects (title, description)
            VALUES (:title, :description)
            RETURNING id, title, description, created_at, updated_at
        """), {"title": body.title, "description": body.description}).mappings().one()
        db.commit()

    return {
        "id":          row["id"],
        "title":       row["title"],
        "description": row["description"],
        "created_at":  row["created_at"].isoformat(),
        "updated_at":  row["updated_at"].isoformat(),
        "scenes":      [],
    }


@app.get("/api/projects/{project_id}")
def get_project(project_id: int):
    with get_db() as db:
        project = load_project(project_id, db)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def load_import_plan(project_id: int, db: Session) -> dict | None:
    """
    Read-only export for the DaVinci Resolve importer: ordered scenes, their clip
    selections, and each referenced source file exactly once with the metadata
    needed to copy and verify it. Returns None if the project does not exist.
    """
    project = db.execute(text("""
        SELECT id, title, description FROM projects WHERE id = :id
    """), {"id": project_id}).mappings().first()
    if project is None:
        return None

    rows = db.execute(text("""
        SELECT
            ps.id           AS scene_id,
            ps.sort_order   AS scene_order,
            ps.title        AS scene_title,
            sc.id           AS clip_id,
            sc.sort_order   AS clip_order,
            sc.start_s,
            sc.end_s,
            sc.clip_type,
            v.id            AS video_id,
            v.path,
            v.original_filename,
            v.size_bytes,
            v.sha256,
            v.fps,
            v.duration_s,
            v.media_type
        FROM project_scenes ps
        LEFT JOIN scene_clips sc ON sc.scene_id = ps.id
        LEFT JOIN videos v       ON v.id = sc.video_id
        WHERE ps.project_id = :id
        ORDER BY ps.sort_order ASC NULLS LAST, ps.id,
                 sc.sort_order ASC NULLS LAST, sc.id
    """), {"id": project_id}).mappings().all()

    scenes: dict[int, dict] = {}
    sources: dict[int, dict] = {}
    for row in rows:
        scene = scenes.setdefault(row["scene_id"], {
            "id":          row["scene_id"],
            "scene_order": row["scene_order"],
            "title":       row["scene_title"],
            "clips":       [],
        })
        if row["clip_id"] is None:
            continue

        if row["video_id"] not in sources:
            sources[row["video_id"]] = {
                "video_id":   row["video_id"],
                "media_type": row["media_type"],
                "nas_path":   row["path"],
                "filename":   row["original_filename"] or PurePosixPath(row["path"]).name,
                "size_bytes": row["size_bytes"],
                "sha256":     row["sha256"],
                "fps":        row["fps"],
                "duration_s": row["duration_s"],
            }

        scene["clips"].append({
            "id":            row["clip_id"],
            "video_id":      row["video_id"],
            "media_type":    row["media_type"],
            "start_seconds": row["start_s"],
            "end_seconds":   row["end_s"],
            "clip_type":     row["clip_type"],
            "sort_order":    row["clip_order"],
        })

    return {
        "project": {
            "id":          project["id"],
            "title":       project["title"],
            "description": project["description"] or "",
        },
        "scenes":  list(scenes.values()),
        "sources": list(sources.values()),
    }


@app.get("/api/projects/{project_id}/import-plan")
def get_project_import_plan(project_id: int):
    with get_db() as db:
        plan = load_import_plan(project_id, db)
    if plan is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return plan


@app.patch("/api/projects/{project_id}")
def update_project(project_id: int, body: ProjectUpdate):
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(status_code=400, detail="Nothing to update")

    set_clause = ", ".join(f"{k} = :{k}" for k in fields)
    fields["project_id"] = project_id
    fields["updated_at"] = datetime.utcnow()

    with get_db() as db:
        result = db.execute(text(f"""
            UPDATE projects SET {set_clause}, updated_at = :updated_at
            WHERE id = :project_id
        """), fields)
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Project not found")
        db.commit()

    return {"ok": True}


@app.delete("/api/projects/{project_id}", status_code=204)
def delete_project(project_id: int):
    with get_db() as db:
        result = db.execute(text("DELETE FROM projects WHERE id = :id"), {"id": project_id})
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Project not found")
        db.commit()


def _apply_sort_order(db, parent_table: str, child_table: str, fk_column: str,
                      parent_id: int, ids: list[int], parent_label: str) -> None:
    """Rewrite child sort_order to 0..n-1 in the order given by ids.

    ids must be exactly the set of children belonging to parent_id. The caller
    owns the transaction and must commit. Table and column names are internal
    constants, never user input.
    """
    # Locking the parent serializes this reorder with child inserts (FK KEY SHARE).
    locked = db.execute(text(f"SELECT 1 FROM {parent_table} WHERE id = :id FOR UPDATE"),
                        {"id": parent_id}).scalar()
    if not locked:
        raise HTTPException(status_code=404, detail=f"{parent_label} not found")

    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=400, detail="Duplicate IDs in reorder request")

    current = {row[0] for row in db.execute(
        text(f"SELECT id FROM {child_table} WHERE {fk_column} = :pid"), {"pid": parent_id})}
    if current != set(ids):
        raise HTTPException(status_code=409,
                            detail="Reorder IDs must match the current items exactly")

    for position, child_id in enumerate(ids):
        db.execute(text(f"UPDATE {child_table} SET sort_order = :pos WHERE id = :id"),
                   {"pos": position, "id": child_id})


# --- Scenes ---

@app.put("/api/projects/{project_id}/scenes/order")
def reorder_scenes(project_id: int, body: ReorderRequest):
    with get_db() as db:
        _apply_sort_order(db, "projects", "project_scenes", "project_id",
                          project_id, body.ids, "Project")
        db.commit()
    return {"ok": True}


@app.post("/api/projects/{project_id}/scenes", status_code=201)
def create_scene(project_id: int, body: SceneCreate):
    with get_db() as db:
        # check project exists
        exists = db.execute(text("SELECT 1 FROM projects WHERE id = :id"), {"id": project_id}).scalar()
        if not exists:
            raise HTTPException(status_code=404, detail="Project not found")

        # append at end: next sort_order = max + 1
        max_order = db.execute(text("""
            SELECT COALESCE(MAX(sort_order), -1) FROM project_scenes WHERE project_id = :pid
        """), {"pid": project_id}).scalar()

        row = db.execute(text("""
            INSERT INTO project_scenes (project_id, sort_order, title, script_text, notes)
            VALUES (:project_id, :sort_order, :title, :script_text, :notes)
            RETURNING id, sort_order, title, script_text, notes, created_at, updated_at
        """), {
            "project_id":  project_id,
            "sort_order":  max_order + 1,
            "title":       body.title,
            "script_text": body.script_text,
            "notes":       body.notes,
        }).mappings().one()
        db.commit()

    return {
        "id":          row["id"],
        "scene_order": row["sort_order"],
        "title":       row["title"],
        "script_text": row["script_text"] or "",
        "notes":       row["notes"] or "",
        "updated_at":  row["updated_at"].isoformat(),
        "clips":       [],
    }


@app.patch("/api/scenes/{scene_id}")
def update_scene(scene_id: int, body: SceneUpdate):
    data = body.model_dump()
    # map sort_order alias
    fields: dict = {}
    if data.get("title")       is not None: fields["title"]       = data["title"]
    if data.get("script_text") is not None: fields["script_text"] = data["script_text"]
    if data.get("notes")       is not None: fields["notes"]       = data["notes"]
    if data.get("sort_order")  is not None: fields["sort_order"]  = data["sort_order"]

    if not fields:
        raise HTTPException(status_code=400, detail="Nothing to update")

    set_clause = ", ".join(f"{k} = :{k}" for k in fields)
    fields["scene_id"]   = scene_id
    fields["updated_at"] = datetime.utcnow()

    with get_db() as db:
        result = db.execute(text(f"""
            UPDATE project_scenes SET {set_clause}, updated_at = :updated_at
            WHERE id = :scene_id
        """), fields)
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Scene not found")
        db.commit()

    return {"ok": True}


@app.delete("/api/scenes/{scene_id}", status_code=204)
def delete_scene(scene_id: int):
    with get_db() as db:
        result = db.execute(text("DELETE FROM project_scenes WHERE id = :id"), {"id": scene_id})
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Scene not found")
        db.commit()


# --- Scene clips ---

@app.post("/api/scenes/{scene_id}/clips", status_code=201)
def attach_clip(scene_id: int, body: ClipAttach):
    if body.clip_type not in ("A-roll", "B-roll"):
        raise HTTPException(status_code=400, detail="clip_type must be 'A-roll' or 'B-roll'")

    with get_db() as db:
        exists = db.execute(text("SELECT 1 FROM project_scenes WHERE id = :id"), {"id": scene_id}).scalar()
        if not exists:
            raise HTTPException(status_code=404, detail="Scene not found")
        video = db.execute(text(
            "SELECT sha256, media_type, thumbnail_path, duration_s FROM videos WHERE id = :id"
        ), {"id": body.video_id}).mappings().first()
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")

        is_image = video["media_type"] == MEDIA_TYPE_IMAGE
        start_s = 0.0 if is_image else body.start_s
        end_s = _image_clip_end(body.end_s) if is_image else body.end_s

        if is_image or _is_full_clip(start_s, end_s, video["duration_s"]):
            existing = db.execute(text("""
                SELECT start_s, end_s FROM scene_clips WHERE scene_id = :sid AND video_id = :vid
            """), {"sid": scene_id, "vid": body.video_id}).mappings().all()
            if any(is_image or _is_full_clip(r["start_s"], r["end_s"], video["duration_s"]) for r in existing):
                raise HTTPException(status_code=409, detail="Video is already in this scene as a full-length clip")

        max_order = db.execute(text("""
            SELECT COALESCE(MAX(sort_order), -1) FROM scene_clips WHERE scene_id = :sid
        """), {"sid": scene_id}).scalar()

        row = db.execute(text("""
            INSERT INTO scene_clips (scene_id, video_id, start_s, end_s, clip_type, sort_order, note)
            VALUES (:scene_id, :video_id, :start_s, :end_s, :clip_type, :sort_order, :note)
            RETURNING id, video_id, start_s, end_s, clip_type, sort_order, note
        """), {
            "scene_id":   scene_id,
            "video_id":   body.video_id,
            "start_s":    start_s,
            "end_s":      end_s,
            "clip_type":  body.clip_type,
            "sort_order": max_order + 1,
            "note":       body.note,
        }).mappings().one()
        db.commit()

    if is_image:
        thumbnail_url = f"/api/vrbe/videos/{body.video_id}/thumbnail" if video["thumbnail_path"] else None
    else:
        thumbnail_url = _thumb_url(video["sha256"], start_s)
    return {
        "id":            row["id"],
        "video_id":      row["video_id"],
        "media_type":    video["media_type"],
        "start_seconds": row["start_s"],
        "end_seconds":   row["end_s"],
        "clip_type":     row["clip_type"],
        "sort_order":    row["sort_order"],
        "note":          row["note"] or "",
        "thumbnail_url": thumbnail_url,
    }


@app.patch("/api/scene-clips/{clip_id}")
def update_image_clip_duration(clip_id: int, body: ClipDurationUpdate):
    """Change the timeline duration of a still-image clip. Video clips are not editable here."""
    duration = _image_clip_end(body.duration_s)
    with get_db() as db:
        row = db.execute(text("""
            SELECT sc.id, sc.video_id, sc.clip_type, sc.sort_order, sc.note, v.media_type
            FROM scene_clips sc
            JOIN videos v ON v.id = sc.video_id
            WHERE sc.id = :id
        """), {"id": clip_id}).mappings().first()
        if row is None:
            raise HTTPException(status_code=404, detail="Clip not found")
        if row["media_type"] != MEDIA_TYPE_IMAGE:
            raise HTTPException(status_code=400, detail="Only still-image clips have an editable duration")
        db.execute(text(
            "UPDATE scene_clips SET start_s = 0, end_s = :end_s WHERE id = :id"
        ), {"end_s": duration, "id": clip_id})
        db.commit()

    return {
        "id":            row["id"],
        "video_id":      row["video_id"],
        "media_type":    MEDIA_TYPE_IMAGE,
        "start_seconds": 0.0,
        "end_seconds":   duration,
        "clip_type":     row["clip_type"],
        "sort_order":    row["sort_order"],
        "note":          row["note"] or "",
    }


@app.post("/api/scenes/{scene_id}/clips/bulk")
def bulk_attach_full_videos(scene_id: int, body: VideoIdsBody):
    """Append each video to a scene as a full-length B-roll clip, in one transaction.

    Videos already present as a full-length clip in the scene are skipped. Still images
    are added with the default image duration and are skipped if already in the scene.
    Videos that are missing or have no valid duration are reported under `failed` without
    blocking the rest. Project assignment is never changed.
    """
    video_ids = list(dict.fromkeys(body.video_ids))
    if not video_ids:
        raise HTTPException(status_code=400, detail="No videos selected")

    with get_db() as db:
        exists = db.execute(text("SELECT 1 FROM project_scenes WHERE id = :id"), {"id": scene_id}).scalar()
        if not exists:
            raise HTTPException(status_code=404, detail="Scene not found")

        videos = {
            row["id"]: row
            for row in db.execute(
                text("SELECT id, duration_s, media_type FROM videos WHERE id = ANY(:ids)"), {"ids": video_ids}
            ).mappings().all()
        }
        existing_full = {
            row["video_id"] for row in db.execute(text("""
                SELECT video_id, start_s, end_s FROM scene_clips
                WHERE scene_id = :sid AND video_id = ANY(:ids)
            """), {"sid": scene_id, "ids": video_ids}).mappings().all()
            if (
                videos.get(row["video_id"], {}).get("media_type") == MEDIA_TYPE_IMAGE
                or _is_full_clip(row["start_s"], row["end_s"], videos.get(row["video_id"], {}).get("duration_s"))
            )
        }

        already_present, failed, to_add = [], [], []
        for vid in video_ids:
            if vid not in videos:
                failed.append({"video_id": vid, "reason": "Video not found"})
                continue
            video = videos[vid]
            if video["media_type"] == MEDIA_TYPE_IMAGE:
                if vid in existing_full:
                    already_present.append(vid)
                    continue
                to_add.append((vid, IMAGE_DEFAULT_DURATION_S))
                continue
            duration = video["duration_s"]
            if duration is None or not (float(duration) > 0):
                failed.append({"video_id": vid, "reason": "Video has no valid duration"})
                continue
            if vid in existing_full:
                already_present.append(vid)
                continue
            to_add.append((vid, float(duration)))

        max_order = db.execute(text("""
            SELECT COALESCE(MAX(sort_order), -1) FROM scene_clips WHERE scene_id = :sid
        """), {"sid": scene_id}).scalar()

        added = []
        for offset, (vid, duration) in enumerate(to_add, start=1):
            clip_id = db.execute(text("""
                INSERT INTO scene_clips (scene_id, video_id, start_s, end_s, clip_type, sort_order, note)
                VALUES (:scene_id, :video_id, 0, :end_s, 'B-roll', :sort_order, '')
                RETURNING id
            """), {
                "scene_id":   scene_id,
                "video_id":   vid,
                "end_s":      duration,
                "sort_order": max_order + offset,
            }).scalar_one()
            added.append({"video_id": vid, "scene_clip_id": clip_id})
        db.commit()

    return {
        "scene_id": scene_id,
        "added": added,
        "already_present": already_present,
        "failed": failed,
    }


@app.put("/api/scenes/{scene_id}/clips/order")
def reorder_clips(scene_id: int, body: ReorderRequest):
    with get_db() as db:
        _apply_sort_order(db, "project_scenes", "scene_clips", "scene_id",
                          scene_id, body.ids, "Scene")
        db.commit()
    return {"ok": True}


@app.delete("/api/scene-clips/{clip_id}", status_code=204)
def detach_clip(clip_id: int):
    with get_db() as db:
        result = db.execute(text("DELETE FROM scene_clips WHERE id = :id"), {"id": clip_id})
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Clip not found")
        db.commit()
