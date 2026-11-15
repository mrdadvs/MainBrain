"""Video -> project assignment, against the real database.

Each test runs inside a transaction that is rolled back at the end, so no
test rows persist. API route handlers are called directly, like test_api_search.py.
"""
import uuid
from contextlib import contextmanager

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

import api


@pytest.fixture
def conn(monkeypatch):
    connection = api.engine.connect()
    outer = connection.begin()

    @contextmanager
    def _get_db():
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()

    monkeypatch.setattr(api, "get_db", _get_db)
    yield connection
    outer.rollback()
    connection.close()


def _make_video(conn) -> int:
    return conn.execute(text("""
        INSERT INTO videos (path, sha256, size_bytes, duration_s, width, height, fps,
                            has_transcript, has_scenes, has_thumbs, thumbnail_path, proxy_ready,
                            transcript_reason, review_status, ingested_at, created_time)
        VALUES (:path, :sha, 1000, 10.0, 1920, 1080, 30.0, true, false, true, '/tmp/thumb.jpg', false,
                'transcribed', 'unassigned', now(), now())
        RETURNING id
    """), {
        "path": f"/tmp/{uuid.uuid4().hex}.mp4",
        "sha": uuid.uuid4().hex + uuid.uuid4().hex,
    }).scalar_one()


def _make_project(conn, title: str) -> int:
    return conn.execute(text("""
        INSERT INTO projects (title, created_at, updated_at)
        VALUES (:title, now(), now())
        RETURNING id
    """), {"title": title}).scalar_one()


def _search(**overrides):
    kwargs = dict(
        query=None, recorded_from=None, recorded_to=None,
        uploaded_from=None, uploaded_to=None, page=1, page_size=96, project_id=None,
    )
    kwargs.update(overrides)
    return api.search_vrbe(**kwargs)


def test_assign_and_unassign_video_project(conn):
    video_id = _make_video(conn)
    project_id = _make_project(conn, "Assignment Test Project")

    assigned = api.assign_video_project(video_id, api.VideoProjectAssign(project_id=project_id))
    assert assigned["project_id"] == project_id
    assert assigned["assigned_project_title"] == "Assignment Test Project"
    assert api.get_video(video_id)["project_id"] == project_id

    unassigned = api.assign_video_project(video_id, api.VideoProjectAssign(project_id=None))
    assert unassigned["project_id"] is None
    assert unassigned["assigned_project_title"] is None


def test_assign_returns_404_for_missing_video_or_project(conn):
    video_id = _make_video(conn)

    with pytest.raises(HTTPException) as missing_project:
        api.assign_video_project(video_id, api.VideoProjectAssign(project_id=999_999_999))
    assert missing_project.value.status_code == 404

    with pytest.raises(HTTPException) as missing_video:
        api.assign_video_project(999_999_999, api.VideoProjectAssign(project_id=None))
    assert missing_video.value.status_code == 404

    with pytest.raises(HTTPException) as missing_detail:
        api.get_video(999_999_999)
    assert missing_detail.value.status_code == 404


def test_search_filters_by_project_id_and_returns_project_fields(conn):
    project_a = _make_project(conn, "Filter Project A")
    project_b = _make_project(conn, "Filter Project B")
    video_a = _make_video(conn)
    video_b = _make_video(conn)
    api.assign_video_project(video_a, api.VideoProjectAssign(project_id=project_a))
    api.assign_video_project(video_b, api.VideoProjectAssign(project_id=project_b))

    page = _search(project_id=project_a)

    assert [item.video_id for item in page.items] == [video_a]
    assert page.items[0].project_id == project_a
    assert page.items[0].assigned_project_title == "Filter Project A"


def test_deleting_project_unassigns_videos_without_deleting_them(conn):
    video_id = _make_video(conn)
    project_id = _make_project(conn, "Doomed Project")
    api.assign_video_project(video_id, api.VideoProjectAssign(project_id=project_id))

    conn.execute(text("DELETE FROM projects WHERE id = :id"), {"id": project_id})

    video = api.get_video(video_id)
    assert video["project_id"] is None
    assert video["assigned_project_title"] is None
