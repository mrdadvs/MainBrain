"""Video -> project assignment and scene/clip ordering, against the real database.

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


def _make_scene(project_id: int, title: str) -> int:
    return api.create_scene(project_id, api.SceneCreate(title=title))["id"]


def _attach_clip(scene_id: int, video_id: int, start_s: float) -> int:
    return api.attach_clip(scene_id, api.ClipAttach(
        video_id=video_id, start_s=start_s, end_s=start_s + 1.0))["id"]


def _order(conn, sql: str, parent_id: int):
    rows = conn.execute(text(sql), {"id": parent_id}).all()
    return [row[0] for row in rows], [row[1] for row in rows]


SCENES_SQL = "SELECT id, sort_order FROM project_scenes WHERE project_id = :id ORDER BY sort_order, id"
CLIPS_SQL = "SELECT id, sort_order FROM scene_clips WHERE scene_id = :id ORDER BY sort_order, id"


def test_reorder_scenes_persists_contiguous_sort_order(conn):
    project_id = _make_project(conn, "Reorder Scenes Project")
    s1, s2, s3 = (_make_scene(project_id, t) for t in ("One", "Two", "Three"))

    assert api.reorder_scenes(project_id, api.ReorderRequest(ids=[s3, s1, s2])) == {"ok": True}

    ids, orders = _order(conn, SCENES_SQL, project_id)
    assert ids == [s3, s1, s2]
    assert orders == [0, 1, 2]


def test_reorder_clips_within_scene_persists(conn):
    project_id = _make_project(conn, "Reorder Clips Project")
    scene_id = _make_scene(project_id, "Scene")
    video_id = _make_video(conn)
    c1, c2, c3 = (_attach_clip(scene_id, video_id, start) for start in (1.0, 5.0, 9.0))

    assert api.reorder_clips(scene_id, api.ReorderRequest(ids=[c2, c3, c1])) == {"ok": True}

    ids, orders = _order(conn, CLIPS_SQL, scene_id)
    assert ids == [c2, c3, c1]
    assert orders == [0, 1, 2]


def test_reorder_rejects_duplicate_ids_without_changing_order(conn):
    project_id = _make_project(conn, "Duplicate Reorder Project")
    s1, s2 = (_make_scene(project_id, t) for t in ("A", "B"))
    before = _order(conn, SCENES_SQL, project_id)

    with pytest.raises(HTTPException) as exc:
        api.reorder_scenes(project_id, api.ReorderRequest(ids=[s2, s2]))
    assert exc.value.status_code == 400

    assert _order(conn, SCENES_SQL, project_id) == before


def test_reorder_rejects_foreign_or_partial_ids_without_changing_order(conn):
    project_id = _make_project(conn, "Foreign Reorder Project")
    other_project = _make_project(conn, "Other Project")
    s1, s2 = (_make_scene(project_id, t) for t in ("A", "B"))
    foreign = _make_scene(other_project, "Elsewhere")
    before = _order(conn, SCENES_SQL, project_id)

    with pytest.raises(HTTPException) as foreign_exc:
        api.reorder_scenes(project_id, api.ReorderRequest(ids=[s2, foreign]))
    assert foreign_exc.value.status_code == 409

    with pytest.raises(HTTPException) as partial_exc:
        api.reorder_scenes(project_id, api.ReorderRequest(ids=[s2]))
    assert partial_exc.value.status_code == 409

    assert _order(conn, SCENES_SQL, project_id) == before


def test_reorder_clips_rejects_clip_from_other_scene(conn):
    project_id = _make_project(conn, "Cross Scene Project")
    scene_a = _make_scene(project_id, "A")
    scene_b = _make_scene(project_id, "B")
    video_id = _make_video(conn)
    a1, a2 = (_attach_clip(scene_a, video_id, s) for s in (1.0, 2.0))
    b1 = _attach_clip(scene_b, video_id, 3.0)
    before = _order(conn, CLIPS_SQL, scene_a)

    with pytest.raises(HTTPException) as exc:
        api.reorder_clips(scene_a, api.ReorderRequest(ids=[a2, b1, a1]))
    assert exc.value.status_code == 409

    assert _order(conn, CLIPS_SQL, scene_a) == before


def test_reorder_returns_404_for_missing_parent(conn):
    with pytest.raises(HTTPException) as scenes_exc:
        api.reorder_scenes(999_999_999, api.ReorderRequest(ids=[]))
    assert scenes_exc.value.status_code == 404

    with pytest.raises(HTTPException) as clips_exc:
        api.reorder_clips(999_999_999, api.ReorderRequest(ids=[]))
    assert clips_exc.value.status_code == 404
