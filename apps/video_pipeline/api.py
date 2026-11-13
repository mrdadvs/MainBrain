"""
VideoDB Project API
-------------------
Run with:
    uvicorn api:app --host 0.0.0.0 --port 8502 --reload

All routes are prefixed /api.
Uses plain SQL via SQLAlchemy core — no async, no heavy ORM magic.
"""
import os
from datetime import datetime
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, Session

load_dotenv()

DB_URL = os.getenv("MB_DB_URL")
if not DB_URL:
    raise RuntimeError("MB_DB_URL is not set (check .env)")

engine = create_engine(DB_URL, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

THUMB_DIR = "/mnt/nas/media/derived/hit_thumbs"

app = FastAPI(title="VideoDB API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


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


# ---------------------------------------------------------------------------
# DB helper
# ---------------------------------------------------------------------------

def get_db() -> Session:
    return SessionLocal()


def _thumb_url(sha256: str | None, start_s: float | None) -> str | None:
    """Return a thumbnail URL for a clip, or None if not available."""
    if not sha256 or start_s is None:
        return None
    fname = f"{sha256}_hit_{int(float(start_s) * 100)}.jpg"
    fpath = os.path.join(THUMB_DIR, fname)
    if os.path.exists(fpath):
        return f"/thumbnails/{fname}"
    return None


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
            v.sha256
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
            scenes[sid]["clips"].append({
                "id":            row["clip_id"],
                "video_id":      row["video_id"],
                "start_seconds": row["start_s"],
                "end_seconds":   row["end_s"],
                "clip_type":     row["clip_type"],
                "sort_order":    row["clip_order"],
                "note":          row["clip_note"] or "",
                "thumbnail_url": _thumb_url(row["sha256"], row["start_s"]),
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


# --- Projects ---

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


# --- Scenes ---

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
            "start_s":    body.start_s,
            "end_s":      body.end_s,
            "clip_type":  body.clip_type,
            "sort_order": max_order + 1,
            "note":       body.note,
        }).mappings().one()

        sha256 = db.execute(text("SELECT sha256 FROM videos WHERE id = :id"), {"id": body.video_id}).scalar()
        db.commit()

    return {
        "id":            row["id"],
        "video_id":      row["video_id"],
        "start_seconds": row["start_s"],
        "end_seconds":   row["end_s"],
        "clip_type":     row["clip_type"],
        "sort_order":    row["sort_order"],
        "note":          row["note"] or "",
        "thumbnail_url": _thumb_url(sha256, body.start_s),
    }


@app.delete("/api/scene-clips/{clip_id}", status_code=204)
def detach_clip(clip_id: int):
    with get_db() as db:
        result = db.execute(text("DELETE FROM scene_clips WHERE id = :id"), {"id": clip_id})
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Clip not found")
        db.commit()
