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
    def __init__(self, rows):
        self._rows = rows

    def execute(self, _stmt, _params):
        return _FakeResult(self._rows)


def test_search_vrbe_uses_db_metadata_without_filesystem_checks(monkeypatch):
    rows = [
        {
            "video_id": 11,
            "video_path": "/mnt/nas/media/raw_media/a/GX011241.MP4",
            "sha256": "abc123",
            "duration_s": 12.5,
            "created_time": None,
            "ingested_at": None,
            "thumbnail_path": "/mnt/nas/media/derived/thumbs/abc123/poster.jpg",
            "proxy_ready": True,
            "clip_start_s": None,
            "clip_end_s": None,
            "transcript_match": None,
            "total_count": 1,
            "project_id": None,
            "assigned_project_title": None,
            "camera_type": "gopro",
        }
    ]

    @contextmanager
    def _fake_get_db():
        yield _FakeSession(rows)

    monkeypatch.setattr(api, "get_db", _fake_get_db)

    result = api.search_vrbe(
        query=None,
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
    )

    assert result.total_results == 1
    assert len(result.items) == 1
    item = result.items[0]
    assert item.thumbnail_url == "/api/vrbe/videos/11/thumbnail"
    assert item.proxy_ready is True
    assert item.proxy_url == "/api/vrbe/videos/11/proxy"
