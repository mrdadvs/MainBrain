from contextlib import contextmanager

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

    def execute(self, stmt, _params):
        self._captured.append(str(stmt))
        return _FakeResult(self._rows)


def _run_search(monkeypatch, rows, query=None, media="all"):
    captured: list[str] = []

    @contextmanager
    def _fake_get_db():
        yield _FakeSession(rows, captured)

    monkeypatch.setattr(api, "get_db", _fake_get_db)
    result = api.search_vrbe(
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
    )
    return result, captured[0]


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

    result, _sql = _run_search(monkeypatch, rows)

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

    result, sql = _run_search(monkeypatch, rows)

    assert "duration_s IS NOT NULL" in sql
    assert "thumbnail_path IS NOT NULL" not in sql
    assert "has_transcript" not in sql
    assert result.total_results == 1
    item = result.items[0]
    assert item.thumbnail_url is None
    assert item.proxy_url is None
    assert item.processing_status == "partial"


def test_transcript_query_still_requires_transcript(monkeypatch):
    _result, sql = _run_search(monkeypatch, [], query="cat")

    assert "v.has_transcript = true" in sql


def test_processing_status_distinguishes_failed_partial_and_ready():
    assert api._processing_status("extraction_failed", None, False) == "failed"
    assert api._processing_status("transcribed", "/x/poster.jpg", False) == "partial"
    assert api._processing_status("transcribed", None, True) == "partial"
    assert api._processing_status("no_audio_stream", "/x/poster.jpg", True) == "ready"


def test_photos_are_admitted_without_duration_and_filtered_by_media_type(monkeypatch):
    _result, sql = _run_search(monkeypatch, [], media="image")

    assert "(v.duration_s IS NOT NULL OR v.media_type = 'image')" in sql
    assert "v.media_type = :media_type" in sql


def test_all_media_adds_no_media_type_restriction(monkeypatch):
    _result, sql = _run_search(monkeypatch, [], media="all")

    assert "v.media_type = :media_type" not in sql


def test_transcript_query_excludes_photos(monkeypatch):
    _result, sql = _run_search(monkeypatch, [], query="cat")

    assert "v.media_type = 'video'" in sql


def test_processing_status_for_photos_depends_only_on_thumbnail():
    assert api._processing_status("not_applicable", "/x/poster.jpg", False, "image") == "ready"
    assert api._processing_status("not_applicable", None, False, "image") == "partial"
