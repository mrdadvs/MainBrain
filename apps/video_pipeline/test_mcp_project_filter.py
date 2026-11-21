"""MCP video project filter and display, against the real database.

Each test runs inside a transaction that is rolled back at the end, so no
test rows persist. Assignments go through the API so MCP and API share the same data.
"""
import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

import api
import mcp_server
from test_video_project_assignment import _make_project, _make_video


@pytest.fixture
def conn(monkeypatch):
    connection = api.engine.connect()
    outer = connection.begin()
    session_factory = sessionmaker(
        bind=connection, join_transaction_mode="create_savepoint", future=True
    )

    @contextmanager
    def _get_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    monkeypatch.setattr(mcp_server, "SessionLocal", session_factory)
    monkeypatch.setattr(api, "get_db", _get_db)
    yield connection
    outer.rollback()
    connection.close()


def _text(result) -> str:
    return result.content[0].text


def _tag() -> str:
    return uuid.uuid4().hex[:12]


def test_list_videos_filters_on_project_id_not_legacy_title(conn):
    tag = _tag()
    project_id = _make_project(conn, f"MCP Filter {tag}")
    assigned = _make_video(conn)
    api.assign_video_project(assigned, api.VideoProjectAssign(project_id=project_id))

    legacy_only = _make_video(conn)
    conn.execute(
        text("UPDATE videos SET project_title = :t WHERE id = :id"),
        {"t": f"MCP Filter {tag}", "id": legacy_only},
    )
    legacy_conflict = _make_video(conn)
    conn.execute(
        text("UPDATE videos SET project_title = 'Some Other Legacy' WHERE id = :id"),
        {"id": legacy_conflict},
    )
    api.assign_video_project(legacy_conflict, api.VideoProjectAssign(project_id=project_id))

    output = _text(mcp_server.list_videos_impl(project_id=str(project_id)))

    assert f"Video #{assigned}:" in output
    assert f"Video #{legacy_conflict}:" in output
    assert f"Video #{legacy_only}:" not in output
    assert f"Project: MCP Filter {tag}" in output


def test_list_videos_resolves_legacy_tag_and_numeric_id_through_projects(conn):
    tag = _tag()
    project_id = _make_project(conn, f"MCP Legacy Tag {tag}")
    video_id = _make_video(conn)
    api.assign_video_project(video_id, api.VideoProjectAssign(project_id=project_id))

    by_legacy_tag = _text(mcp_server.list_videos_impl(project_id=f"mcp_legacy_tag_{tag}"))
    by_numeric_id = _text(mcp_server.list_videos_impl(project_id=str(project_id)))

    assert f"Video #{video_id}:" in by_legacy_tag
    assert f"Video #{video_id}:" in by_numeric_id


def test_list_videos_unknown_and_ambiguous_project(conn):
    tag = _tag()
    _make_project(conn, f"Dup {tag}")
    _make_project(conn, f"dup-{tag}")

    unknown = mcp_server.list_videos_impl(project_id=f"no-such-project-{tag}")
    ambiguous = mcp_server.list_videos_impl(project_id=f"dup_{tag}")

    assert _text(unknown) == "No videos found"
    assert ambiguous.is_error


def test_list_videos_handles_null_media_metadata(conn):
    tag = _tag()
    project_id = _make_project(conn, f"MCP Null Meta {tag}")
    video_id = _make_video(conn)
    api.assign_video_project(video_id, api.VideoProjectAssign(project_id=project_id))
    conn.execute(
        text("UPDATE videos SET duration_s = NULL, fps = NULL, width = NULL, height = NULL WHERE id = :id"),
        {"id": video_id},
    )

    result = mcp_server.list_videos_impl(project_id=str(project_id))

    assert not result.is_error
    assert f"Video #{video_id}:" in _text(result)
    assert "Duration: unknown (unknown @ unknown fps)" in _text(result)


def test_video_details_show_project_from_projects_table(conn):
    tag = _tag()
    project_id = _make_project(conn, f"MCP Details {tag}")
    assigned = _make_video(conn)
    conn.execute(
        text("UPDATE videos SET project_title = 'stale legacy' WHERE id = :id"),
        {"id": assigned},
    )
    api.assign_video_project(assigned, api.VideoProjectAssign(project_id=project_id))
    unassigned = _make_video(conn)

    assigned_output = _text(mcp_server.get_video_details_impl(assigned))
    unassigned_output = _text(mcp_server.get_video_details_impl(unassigned))

    assert f"  Project: MCP Details {tag}" in assigned_output
    assert "stale legacy" not in assigned_output
    assert "  Project: Unassigned" in unassigned_output
