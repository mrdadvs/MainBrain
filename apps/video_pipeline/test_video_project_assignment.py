"""Video -> project assignment and scene/clip ordering, against the real database.

Each test runs inside a transaction that is rolled back at the end, so no
test rows persist. API route handlers are called directly, like test_api_search.py.
"""
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath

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
        unassigned=False, recorded_preset="forever", uploaded_preset="forever", camera="all", media="all",
        sort="recorded_desc", today_start=None,
    )
    kwargs.update(overrides)
    return api.search_vrbe(**kwargs)


def _all_search_items(**overrides) -> list:
    items: list = []
    page = 1
    while True:
        result = _search(page=page, **overrides)
        items.extend(result.items)
        if page >= result.total_pages:
            return items
        page += 1


def _all_search_ids(**overrides) -> set[int]:
    return {item.video_id for item in _all_search_items(**overrides)}


def _configure_video(conn, video_id, *, path=None, days_ago=0):
    """Set the source path and recording date; days_ago=None leaves created_time NULL."""
    created = None if days_ago is None else datetime.now(timezone.utc) - timedelta(days=days_ago)
    conn.execute(text("""
        UPDATE videos
        SET path = COALESCE(:path, path), created_time = :created
        WHERE id = :id
    """), {"id": video_id, "path": path, "created": created})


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


def test_bulk_assign_and_unassign_videos_without_touching_scene_clips(conn):
    project_id = _make_project(conn, "Bulk Assignment Project")
    scene_id = conn.execute(text("""
        INSERT INTO project_scenes (project_id, sort_order, title, script_text, notes, created_at, updated_at)
        VALUES (:pid, 1, 'Bulk Scene', '', '', now(), now())
        RETURNING id
    """), {"pid": project_id}).scalar_one()
    video_a = _make_video(conn)
    video_b = _make_video(conn)
    conn.execute(text("""
        INSERT INTO scene_clips (scene_id, video_id, start_s, end_s, clip_type, sort_order, created_at)
        VALUES (:sid, :vid, 0, 5, 'B-roll', 1, now())
    """), {"sid": scene_id, "vid": video_a})

    result = api.bulk_assign_video_projects(
        api.VideoProjectBulkAssign(video_ids=[video_a, video_b, video_a], project_id=project_id)
    )
    assert result == {
        "updated_count": 2,
        "project_id": project_id,
        "assigned_project_title": "Bulk Assignment Project",
    }
    assert api.get_video(video_a)["project_id"] == project_id
    assert api.get_video(video_b)["project_id"] == project_id
    usage = api.get_video_usage(video_a)["usages"]
    assert [row["scene_id"] for row in usage] == [scene_id]

    api.bulk_assign_video_projects(api.VideoProjectBulkAssign(video_ids=[video_a, video_b], project_id=None))
    assert api.get_video(video_a)["project_id"] is None
    assert api.get_video(video_b)["project_id"] is None
    assert len(api.get_video_usage(video_a)["usages"]) == 1


def test_bulk_assign_is_all_or_nothing_and_validates_project(conn):
    project_id = _make_project(conn, "Bulk Atomic Project")
    video_id = _make_video(conn)

    with pytest.raises(HTTPException) as missing_video:
        api.bulk_assign_video_projects(
            api.VideoProjectBulkAssign(video_ids=[video_id, 999_999_999], project_id=project_id)
        )
    assert missing_video.value.status_code == 404
    assert api.get_video(video_id)["project_id"] is None

    with pytest.raises(HTTPException) as missing_project:
        api.bulk_assign_video_projects(
            api.VideoProjectBulkAssign(video_ids=[video_id], project_id=999_999_999)
        )
    assert missing_project.value.status_code == 404

    with pytest.raises(HTTPException) as empty:
        api.bulk_assign_video_projects(api.VideoProjectBulkAssign(video_ids=[], project_id=project_id))
    assert empty.value.status_code == 400


def test_lookup_returns_assigned_project_for_each_requested_video(conn):
    project_id = _make_project(conn, "Lookup Project")
    assigned = _make_video(conn)
    unassigned = _make_video(conn)
    api.assign_video_project(assigned, api.VideoProjectAssign(project_id=project_id))

    items = api.lookup_video_project_assignments(
        api.VideoIdsBody(video_ids=[assigned, unassigned])
    )["items"]

    by_id = {item["video_id"]: item for item in items}
    assert by_id[assigned]["project_id"] == project_id
    assert by_id[assigned]["assigned_project_title"] == "Lookup Project"
    assert by_id[unassigned]["project_id"] is None
    assert by_id[unassigned]["assigned_project_title"] is None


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


def test_search_recorded_presets_use_recording_date_not_import_date(conn):
    # ingested_at defaults to now() for every test video, so only created_time can
    # place a video inside or outside a preset window.
    ages = {"recent": 3, "month": 20, "half_year": 120, "year": 300, "old": 500, "undated": None}
    ids = {}
    for name, days_ago in ages.items():
        video_id = _make_video(conn)
        _configure_video(conn, video_id, days_ago=days_ago)
        ids[name] = video_id

    expected = {
        "last_week": {"recent"},
        "last_month": {"recent", "month"},
        "six_months": {"recent", "month", "half_year"},
        "last_year": {"recent", "month", "half_year", "year"},
        "forever": {"recent", "month", "half_year", "year", "old", "undated"},
    }
    for preset, names in expected.items():
        found = _all_search_ids(recorded_preset=preset) & set(ids.values())
        assert found == {ids[n] for n in names}, preset


def test_search_uploaded_preset_uses_import_date_not_recording_date(conn):
    # Each video is recent on one axis and old on the other, so only the
    # preset's date column can decide whether it matches.
    recent_import_old_recording = _make_video(conn)
    _configure_video(conn, recent_import_old_recording, days_ago=500)
    old_import_recent_recording = _make_video(conn)
    _configure_video(conn, old_import_recent_recording, days_ago=3)
    conn.execute(text("UPDATE videos SET ingested_at = now() - interval '500 days' WHERE id = :id"),
                 {"id": old_import_recent_recording})

    week_ids = _all_search_ids(uploaded_preset="last_week") & {
        recent_import_old_recording, old_import_recent_recording}
    assert week_ids == {recent_import_old_recording}

    # Recorded and Uploaded presets combine with AND.
    combined = _all_search_ids(recorded_preset="last_week", uploaded_preset="last_week") & {
        recent_import_old_recording, old_import_recent_recording}
    assert combined == set()

    forever_ids = _all_search_ids(uploaded_preset="forever") & {
        recent_import_old_recording, old_import_recent_recording}
    assert forever_ids == {recent_import_old_recording, old_import_recent_recording}


def test_video_usage_lists_scene_clips_and_is_empty_when_unused(conn):
    project_id = _make_project(conn, "Usage Test Project")
    scene_id = conn.execute(text("""
        INSERT INTO project_scenes (project_id, sort_order, title, script_text, notes, created_at, updated_at)
        VALUES (:pid, 1, 'Usage Scene', '', '', now(), now())
        RETURNING id
    """), {"pid": project_id}).scalar_one()
    used_video = _make_video(conn)
    unused_video = _make_video(conn)
    api.assign_video_project(used_video, api.VideoProjectAssign(project_id=project_id))
    conn.execute(text("""
        INSERT INTO scene_clips (scene_id, video_id, start_s, end_s, clip_type, sort_order, created_at)
        VALUES (:sid, :vid, 2.5, 4.0, 'B-roll', 1, now())
    """), {"sid": scene_id, "vid": used_video})

    usage = api.get_video_usage(used_video)
    assert usage["assigned_project_id"] == project_id
    assert usage["assigned_project_title"] == "Usage Test Project"
    assert len(usage["usages"]) == 1
    row = usage["usages"][0]
    assert row["project_id"] == project_id
    assert row["project_title"] == "Usage Test Project"
    assert row["scene_id"] == scene_id
    assert row["scene_title"] == "Usage Scene"
    assert isinstance(row["scene_clip_id"], int)
    assert (row["start_s"], row["end_s"]) == (2.5, 4.0)

    unused = api.get_video_usage(unused_video)
    assert unused["assigned_project_id"] is None
    assert unused["usages"] == []

    with pytest.raises(HTTPException) as missing:
        api.get_video_usage(999_999_999)
    assert missing.value.status_code == 404


def test_search_camera_filter_uses_filename_and_folder(conn):
    tag = uuid.uuid4().hex
    samples = {
        "gopro": f"/tmp/{tag}/DCIM/100GOPRO/GX010001.MP4",
        "sony": f"/tmp/{tag}/PRIVATE/M4ROOT/CLIP/C0001.MP4",
        "drone": f"/tmp/{tag}/DJI_0001.MP4",
        "other": f"/tmp/{tag}/misc/clip.mp4",
    }
    ids = {}
    for camera, path in samples.items():
        video_id = _make_video(conn)
        _configure_video(conn, video_id, path=path)
        ids[camera] = video_id

    for camera, video_id in ids.items():
        matches = [item for item in _all_search_items(camera=camera) if item.video_id == video_id]
        assert len(matches) == 1, camera
        assert matches[0].camera_type == camera


def test_search_unassigned_filter_and_conflict_with_project_id(conn):
    project_id = _make_project(conn, "Unassigned Filter Project")
    assigned_id = _make_video(conn)
    unassigned_id = _make_video(conn)
    api.assign_video_project(assigned_id, api.VideoProjectAssign(project_id=project_id))

    found = _all_search_ids(unassigned=True) & {assigned_id, unassigned_id}
    assert found == {unassigned_id}

    with pytest.raises(HTTPException) as conflict:
        _search(project_id=project_id, unassigned=True)
    assert conflict.value.status_code == 400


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


def test_attach_clip_returns_404_for_missing_video(conn):
    project_id = _make_project(conn, "Scene owner")
    scene_id = _make_scene(project_id, "Scene")

    with pytest.raises(HTTPException) as exc:
        api.attach_clip(scene_id, api.ClipAttach(video_id=999_999_999, start_s=0.0, end_s=1.0))
    assert exc.value.status_code == 404
    assert _order(conn, CLIPS_SQL, scene_id)[0] == []


def test_bulk_scene_add_appends_full_videos_in_order_and_skips_full_duplicates(conn):
    project_id = _make_project(conn, "Scene owner")
    scene_id = _make_scene(project_id, "Scene")
    other_project = _make_project(conn, "Assigned elsewhere")
    v1, v2, v3 = _make_video(conn), _make_video(conn), _make_video(conn)
    conn.execute(text("UPDATE videos SET project_id = :p WHERE id = :v"), {"p": other_project, "v": v1})

    _attach_clip(scene_id, v2, 1.0)  # trimmed segment of v2 must not block its full-video add
    api.attach_clip(scene_id, api.ClipAttach(video_id=v3, start_s=0.0, end_s=10.0))  # full v3 already present

    result = api.bulk_attach_full_videos(scene_id, api.VideoIdsBody(video_ids=[v1, v2, v3, v1]))

    assert [a["video_id"] for a in result["added"]] == [v1, v2]
    assert result["already_present"] == [v3]
    assert result["failed"] == []

    rows = conn.execute(text("""
        SELECT video_id, start_s, end_s, clip_type, note FROM scene_clips
        WHERE scene_id = :id ORDER BY sort_order, id
    """), {"id": scene_id}).all()
    assert [r[0] for r in rows] == [v2, v3, v1, v2]
    assert (rows[2][1], rows[2][2], rows[2][3], rows[2][4]) == (0, 10.0, "B-roll", "")

    # Adding to a scene never changes the video's assigned project.
    assert conn.execute(text("SELECT project_id FROM videos WHERE id = :v"), {"v": v1}).scalar() == other_project


def test_bulk_scene_add_reports_missing_and_invalid_videos_without_blocking_valid_ones(conn):
    project_id = _make_project(conn, "Scene owner")
    scene_id = _make_scene(project_id, "Scene")
    ok = _make_video(conn)
    no_duration = _make_video(conn)
    conn.execute(text("UPDATE videos SET duration_s = NULL WHERE id = :v"), {"v": no_duration})

    result = api.bulk_attach_full_videos(
        scene_id, api.VideoIdsBody(video_ids=[no_duration, 999_999_999, ok]))

    assert [a["video_id"] for a in result["added"]] == [ok]
    assert result["already_present"] == []
    assert {f["video_id"]: f["reason"] for f in result["failed"]} == {
        no_duration: "Video has no valid duration",
        999_999_999: "Video not found",
    }
    assert [r[0] for r in conn.execute(text(
        "SELECT video_id FROM scene_clips WHERE scene_id = :id ORDER BY sort_order"), {"id": scene_id})] == [ok]


def test_bulk_scene_add_validates_scene_and_selection(conn):
    video_id = _make_video(conn)
    project_id = _make_project(conn, "Scene owner")
    scene_id = _make_scene(project_id, "Scene")

    with pytest.raises(HTTPException) as empty:
        api.bulk_attach_full_videos(scene_id, api.VideoIdsBody(video_ids=[]))
    assert empty.value.status_code == 400

    with pytest.raises(HTTPException) as missing_scene:
        api.bulk_attach_full_videos(999_999_999, api.VideoIdsBody(video_ids=[video_id]))
    assert missing_scene.value.status_code == 404


def _make_image(conn) -> int:
    video_id = _make_video(conn)
    conn.execute(text("""
        UPDATE videos
        SET media_type = 'image', duration_s = NULL, has_audio_stream = false,
            transcript_reason = 'not_applicable', has_scenes = true, proxy_ready = false
        WHERE id = :id
    """), {"id": video_id})
    return video_id


def test_image_clip_is_whole_photo_with_default_five_second_duration(conn):
    photo = _make_image(conn)
    scene_id = _make_scene(_make_project(conn, "Photo scene"), "Scene")

    # Requested start/end are ignored for photos: the clip is the whole image.
    clip = api.attach_clip(scene_id, api.ClipAttach(video_id=photo, start_s=3.0, end_s=0.0))

    assert clip["media_type"] == "image"
    assert (clip["start_seconds"], clip["end_seconds"]) == (0.0, 5.0)
    row = conn.execute(text("SELECT start_s, end_s FROM scene_clips WHERE id = :id"), {"id": clip["id"]}).one()
    assert (row[0], row[1]) == (0, 5.0)


def test_bulk_add_reports_photo_already_in_scene_as_duplicate(conn):
    photo = _make_image(conn)
    scene_id = _make_scene(_make_project(conn, "Photo scene"), "Scene")

    first = api.bulk_attach_full_videos(scene_id, api.VideoIdsBody(video_ids=[photo]))
    second = api.bulk_attach_full_videos(scene_id, api.VideoIdsBody(video_ids=[photo]))

    assert [a["video_id"] for a in first["added"]] == [photo]
    assert second["added"] == []
    assert second["already_present"] == [photo]
    count = conn.execute(text("SELECT count(*) FROM scene_clips WHERE scene_id = :s"), {"s": scene_id}).scalar()
    assert count == 1


def test_attach_rejects_second_full_length_clip_of_same_video_but_allows_trimmed_segments(conn):
    scene_id = _make_scene(_make_project(conn, "Scene owner"), "Scene")
    video = _make_video(conn)

    api.attach_clip(scene_id, api.ClipAttach(video_id=video, start_s=2.0, end_s=3.0))  # trimmed segment
    api.attach_clip(scene_id, api.ClipAttach(video_id=video, start_s=0.0, end_s=10.0))  # full video, allowed

    with pytest.raises(HTTPException) as exc:
        api.attach_clip(scene_id, api.ClipAttach(video_id=video, start_s=0.0, end_s=10.0))
    assert exc.value.status_code == 409
    count = conn.execute(text("SELECT count(*) FROM scene_clips WHERE scene_id = :s"), {"s": scene_id}).scalar()
    assert count == 2


def test_attach_rejects_second_copy_of_photo_in_same_scene(conn):
    photo = _make_image(conn)
    scene_id = _make_scene(_make_project(conn, "Photo scene"), "Scene")
    api.attach_clip(scene_id, api.ClipAttach(video_id=photo, start_s=0.0, end_s=0.0))

    with pytest.raises(HTTPException) as exc:
        api.attach_clip(scene_id, api.ClipAttach(video_id=photo, start_s=0.0, end_s=0.0))
    assert exc.value.status_code == 409


def test_image_duration_edit_changes_only_photo_clips_and_rejects_bad_values(conn):
    photo = _make_image(conn)
    video_id = _make_video(conn)
    scene_id = _make_scene(_make_project(conn, "Photo scene"), "Scene")
    photo_clip = api.attach_clip(scene_id, api.ClipAttach(video_id=photo, start_s=0.0, end_s=0.0))["id"]
    video_clip = _attach_clip(scene_id, video_id, 1.0)

    updated = api.update_image_clip_duration(photo_clip, api.ClipDurationUpdate(duration_s=12.5))
    assert (updated["start_seconds"], updated["end_seconds"]) == (0.0, 12.5)

    with pytest.raises(HTTPException) as video_edit:
        api.update_image_clip_duration(video_clip, api.ClipDurationUpdate(duration_s=3.0))
    assert video_edit.value.status_code == 400

    with pytest.raises(HTTPException) as too_long:
        api.update_image_clip_duration(photo_clip, api.ClipDurationUpdate(duration_s=3601.0))
    assert too_long.value.status_code == 400

    stored = conn.execute(text("SELECT end_s FROM scene_clips WHERE id = :id"), {"id": photo_clip}).scalar()
    assert stored == 12.5


def test_import_plan_orders_scenes_and_lists_shared_source_once(conn):
    project = _make_project(conn, "Import plan")
    shared = _make_video(conn)
    other = _make_video(conn)
    opening = _make_scene(project, "Opening")
    closing = _make_scene(project, "Closing")
    _attach_clip(opening, shared, 0.0)
    closing_shared = _attach_clip(closing, shared, 10.0)
    closing_other = _attach_clip(closing, other, 2.0)

    with api.get_db() as db:
        plan = api.load_import_plan(project, db)
        assert api.load_import_plan(project + 1000000, db) is None

    assert [scene["title"] for scene in plan["scenes"]] == ["Opening", "Closing"]
    assert [clip["id"] for clip in plan["scenes"][1]["clips"]] == [closing_shared, closing_other]
    assert sorted(source["video_id"] for source in plan["sources"]) == sorted([shared, other])
    shared_source = next(source for source in plan["sources"] if source["video_id"] == shared)
    assert shared_source["filename"] == PurePosixPath(shared_source["nas_path"]).name
    assert shared_source["size_bytes"] == 1000
