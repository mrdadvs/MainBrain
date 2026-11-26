from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

import api


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _FakeSession:
    def __init__(self, rows, captured):
        self._rows = rows
        self._captured = captured

    def execute(self, stmt, params):
        self._captured.append((str(stmt), dict(params)))
        return _FakeResult(self._rows)


def _run_search(monkeypatch, rows, query=None, media="all", **overrides):
    captured: list[tuple[str, dict]] = []
    # Search-only columns default to "no match" so fixtures only spell out what they test.
    rows = [{"file_size_bytes": None, "transcript_hit": False, "filename_hit": False, **r} for r in rows]

    @contextmanager
    def _fake_get_db():
        yield _FakeSession(rows, captured)

    monkeypatch.setattr(api, "get_db", _fake_get_db)
    kwargs = dict(
        query=query,
        recorded_from=None,
        recorded_to=None,
        uploaded_from=None,
        uploaded_to=None,
        page=1,
        page_size=24,
        project_id=None,
        unassigned=False,
        recorded_preset="forever",
        uploaded_preset="forever",
        camera="all",
        media=media,
        sort="recorded_desc",
        today_start=None,
    )
    kwargs.update(overrides)
    result = api.search_vrbe(**kwargs)
    sql, params = captured[0]
    return result, sql, params


def test_search_vrbe_uses_db_metadata_without_filesystem_checks(monkeypatch):
    rows = [
        {
            "video_id": 11,
            "video_path": "/mnt/nas/media/raw_media/a/GX011241.MP4",
            "sha256": "abc123",
            "media_type": "video",
            "duration_s": 12.5,
            "created_time": None,
            "ingested_at": None,
            "thumbnail_path": "/mnt/nas/media/derived/thumbs/abc123/poster.jpg",
            "proxy_ready": True,
            "transcript_reason": "transcribed",
            "clip_start_s": None,
            "clip_end_s": None,
            "transcript_match": None,
            "total_count": 1,
            "project_id": None,
            "assigned_project_title": None,
            "camera_type": "gopro",
        }
    ]

    result, _sql, _params = _run_search(monkeypatch, rows)

    assert result.total_results == 1
    assert len(result.items) == 1
    item = result.items[0]
    assert item.thumbnail_url == "/api/vrbe/videos/11/thumbnail"
    assert item.proxy_ready is True
    assert item.proxy_url == "/api/vrbe/videos/11/proxy"
    assert item.processing_status == "ready"


def test_browse_search_does_not_require_transcript_thumbnail_or_proxy(monkeypatch):
    rows = [
        {
            "video_id": 304,
            "video_path": "/mnt/nas/media/raw_media/a/GX011382.MP4",
            "sha256": "def456",
            "media_type": "video",
            "duration_s": 121.5,
            "created_time": None,
            "ingested_at": None,
            "thumbnail_path": None,
            "proxy_ready": False,
            "transcript_reason": "no_audio_stream",
            "clip_start_s": None,
            "clip_end_s": None,
            "transcript_match": None,
            "total_count": 1,
            "project_id": None,
            "assigned_project_title": None,
            "camera_type": "gopro",
        }
    ]

    result, sql, _params = _run_search(monkeypatch, rows)

    assert "duration_s IS NOT NULL" in sql
    assert "thumbnail_path IS NOT NULL" not in sql
    assert "has_transcript" not in sql
    assert result.total_results == 1
    item = result.items[0]
    assert item.thumbnail_url is None
    assert item.proxy_url is None
    assert item.processing_status == "partial"


def test_query_matches_transcript_words_partially_and_case_insensitively(monkeypatch):
    _result, sql, params = _run_search(monkeypatch, [], query="Cat")

    assert "tw.word ILIKE :term_0 ESCAPE '!'" in sql
    assert "= ANY" not in sql
    assert "v.has_transcript" not in sql
    assert params["term_0"] == "%cat%"


def test_query_matches_title_filename_and_original_filename(monkeypatch):
    _result, sql, _params = _run_search(monkeypatch, [], query="beach")

    assert "regexp_replace(v.path, '^.*/', '') ILIKE :term_0 ESCAPE '!'" in sql
    assert "COALESCE(v.original_filename, '') ILIKE :term_0 ESCAPE '!'" in sql
    assert "LEFT JOIN word_hits wh" in sql


def test_like_pattern_escapes_wildcards_in_user_input():
    assert api._like_pattern("50%_a!") == "%50!%!_a!!%"


def test_query_match_reports_fields_and_file_size(monkeypatch):
    rows = [
        {
            "video_id": 7,
            "video_path": "/mnt/nas/media/raw_media/a/GX011241.MP4",
            "media_type": "video",
            "duration_s": 30.0,
            "created_time": None,
            "ingested_at": None,
            "thumbnail_path": "/x/poster.jpg",
            "proxy_ready": True,
            "transcript_reason": "transcribed",
            "clip_start_s": 4.0,
            "clip_end_s": 6.0,
            "transcript_match": "a cat appears",
            "total_count": 1,
            "project_id": None,
            "assigned_project_title": None,
            "camera_type": "gopro",
            "file_size_bytes": 2_000_000,
            "transcript_hit": True,
            "filename_hit": True,
        }
    ]

    result, _sql, _params = _run_search(monkeypatch, rows, query="cat")

    item = result.items[0]
    assert item.match_fields == ["transcript", "filename"]
    assert item.file_size_bytes == 2_000_000
    assert item.clip_start_s == 4.0


def test_filename_only_match_opens_without_timestamp(monkeypatch):
    rows = [
        {
            "video_id": 8,
            "video_path": "/mnt/nas/media/raw_media/a/DJI_0001.MP4",
            "media_type": "video",
            "duration_s": 60.0,
            "created_time": None,
            "ingested_at": None,
            "thumbnail_path": None,
            "proxy_ready": False,
            "transcript_reason": "transcribed",
            "clip_start_s": None,
            "clip_end_s": None,
            "transcript_match": None,
            "total_count": 1,
            "project_id": None,
            "assigned_project_title": None,
            "camera_type": "drone",
            "filename_hit": True,
        }
    ]

    result, _sql, _params = _run_search(monkeypatch, rows, query="dji")

    item = result.items[0]
    assert item.match_fields == ["filename"]
    assert item.clip_start_s == 0.0


@pytest.mark.parametrize("sort", list(api.SORT_ORDER_SQL))
def test_sort_option_sets_order_by(monkeypatch, sort):
    _result, sql, _params = _run_search(monkeypatch, [], sort=sort)

    assert f"ORDER BY {api.SORT_ORDER_SQL[sort]}" in sql


def test_today_preset_uses_browser_local_midnight(monkeypatch):
    local_midnight = datetime(2024, 5, 3, 0, 0, tzinfo=timezone(timedelta(hours=-7)))

    _result, sql, params = _run_search(
        monkeypatch, [], recorded_preset="today", uploaded_preset="today", today_start=local_midnight
    )

    assert "v.created_time >= :day_start AND v.created_time <= now()" in sql
    assert "v.ingested_at >= :day_start AND v.ingested_at <= now()" in sql
    assert params["day_start"] == local_midnight


def test_today_preset_rejects_naive_midnight(monkeypatch):
    with pytest.raises(HTTPException) as excinfo:
        _run_search(monkeypatch, [], recorded_preset="today", today_start=datetime(2024, 5, 3))

    assert excinfo.value.status_code == 400


def test_processing_status_distinguishes_failed_partial_and_ready():
    assert api._processing_status("extraction_failed", None, False) == "failed"
    assert api._processing_status("transcribed", "/x/poster.jpg", False) == "partial"
    assert api._processing_status("transcribed", None, True) == "partial"
    assert api._processing_status("no_audio_stream", "/x/poster.jpg", True) == "ready"


def test_photos_are_admitted_without_duration_and_filtered_by_media_type(monkeypatch):
    _result, sql, _params = _run_search(monkeypatch, [], media="image")

    assert "(v.duration_s IS NOT NULL OR v.media_type = 'image')" in sql
    assert "v.media_type = :media_type" in sql


def test_all_media_adds_no_media_type_restriction(monkeypatch):
    _result, sql, _params = _run_search(monkeypatch, [], media="all")

    assert "v.media_type = :media_type" not in sql


def test_query_does_not_restrict_to_videos(monkeypatch):
    _result, sql, _params = _run_search(monkeypatch, [], query="cat")

    assert "v.media_type = 'video'" not in sql


def test_processing_status_for_photos_depends_only_on_thumbnail():
    assert api._processing_status("not_applicable", "/x/poster.jpg", False, "image") == "ready"
    assert api._processing_status("not_applicable", None, False, "image") == "partial"
