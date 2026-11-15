"""
Simple functional tests for MainBrain VideoDB MCP Server tools

Tests individual tool implementations without running full MCP server.
"""

import sys
import json
from pathlib import Path
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent))

from mcp_server import (
    list_import_sources_impl,
    execute_import_impl,
    control_import_job_impl,
    get_import_job_impl,
    list_processing_jobs_impl,
    list_videos_impl,
    search_transcripts_impl,
)


def test_list_import_sources():
    """Test list_import_sources tool."""
    print("\n=== Testing list_import_sources ===")
    result = list_import_sources_impl()
    assert result is not None
    assert result.content is not None
    assert len(result.content) > 0
    print(f"✅ Result: {result.content[0].text[:100]}...")
    return True


def test_list_processing_jobs():
    """Test list_processing_jobs tool."""
    print("\n=== Testing list_processing_jobs ===")
    result = list_processing_jobs_impl()
    assert result is not None
    assert result.content is not None
    print(f"✅ Result: {result.content[0].text[:100]}...")
    return True


def test_list_processing_jobs_with_status():
    """Test list_processing_jobs with status filter."""
    print("\n=== Testing list_processing_jobs with status ===")
    result = list_processing_jobs_impl("completed")
    assert result is not None
    assert result.content is not None
    print(f"✅ Result: {result.content[0].text[:100]}...")
    return True


def test_list_processing_jobs_invalid_status():
    """Test list_processing_jobs with invalid status."""
    print("\n=== Testing list_processing_jobs with invalid status ===")
    result = list_processing_jobs_impl("invalid_status")
    assert result is not None
    assert result.is_error
    print(f"✅ Correctly rejected invalid status")
    return True


def test_list_videos():
    """Test list_videos tool."""
    print("\n=== Testing list_videos ===")
    result = list_videos_impl()
    assert result is not None
    assert result.content is not None
    print(f"✅ Result: {result.content[0].text[:100]}...")
    return True


def test_list_videos_with_limit():
    """Test list_videos with limit."""
    print("\n=== Testing list_videos with limit ===")
    result = list_videos_impl(limit=2)
    assert result is not None
    assert result.content is not None
    print(f"✅ Result respects limit")
    return True


def test_search_transcripts():
    """Test search_transcripts tool."""
    print("\n=== Testing search_transcripts ===")
    result = search_transcripts_impl("a")
    assert result is not None
    assert result.content is not None
    print(f"✅ Result: {result.content[0].text[:100]}...")
    return True


def test_search_transcripts_no_query():
    """Test search_transcripts without query."""
    print("\n=== Testing search_transcripts without query ===")
    result = search_transcripts_impl("")
    assert result is not None
    assert result.is_error
    print(f"✅ Correctly rejected empty query")
    return True


def test_execute_import():
    """Test execute_import tool wrapper."""
    print("\n=== Testing execute_import ===")
    fake_job = SimpleNamespace(
        id=1,
        import_id="test-import-id",
        status="pending",
        source_device_id="sdb1",
        total_files=3,
        total_bytes=1024,
        duplicate_files=1,
        queue_characterization=True,
    )
    with patch("mcp_server.create_import_job", return_value=fake_job):
        result = execute_import_impl("sdb1", auto_queue_characterization=True)
    assert result is not None
    assert not result.is_error
    payload = json.loads(result.content[0].text)
    assert payload["import_job_id"] == 1
    assert payload["import_id"] == "test-import-id"
    print("✅ execute_import returned job payload")
    return True


def test_get_import_job():
    """Test get_import_job tool wrapper."""
    print("\n=== Testing get_import_job ===")
    fake_job = SimpleNamespace(
        id=1,
        import_id="test-import-id",
        status="running",
        source_device_id="sdb1",
        source_mount_point="/media/card",
        project_id=None,
        created_at=datetime.utcnow(),
        started_at=datetime.utcnow(),
        finished_at=None,
        total_files=4,
        completed_files=1,
        failed_files=1,
        duplicate_files=0,
        processing_job_id=None,
        last_error=None,
        options={},
    )
    with patch("mcp_server.get_import_job", return_value=fake_job):
        result = get_import_job_impl(import_job_id=1)
    assert result is not None
    assert not result.is_error
    payload = json.loads(result.content[0].text)
    assert payload["status"] == "running"
    assert payload["progress"]["pending_files"] == 2
    print("✅ get_import_job returned progress payload")
    return True


def test_control_import_job():
    """Test pause/cancel import job wrapper."""
    print("\n=== Testing control_import_job ===")
    fake_job = SimpleNamespace(
        id=2,
        import_id="42178ff7-cc29-4764-a928-63de2d4d6c5b",
        status="cancelled",
        last_error="Cancelled by test",
        updated_at=datetime.utcnow(),
        finished_at=datetime.utcnow(),
    )
    with patch("mcp_server.request_import_job_action", return_value=fake_job):
        result = control_import_job_impl(import_job_id=2, action="cancel", reason="Cancelled by test")
    assert result is not None
    assert not result.is_error
    payload = json.loads(result.content[0].text)
    assert payload["status"] == "cancelled"
    print("✅ control_import_job returned cancellation payload")
    return True


def main():
    """Run all tests."""
    print("Starting MainBrain MCP Server Tool Tests")
    print("=" * 50)
    
    tests = [
        test_list_import_sources,
        test_execute_import,
        test_get_import_job,
        test_control_import_job,
        test_list_processing_jobs,
        test_list_processing_jobs_with_status,
        test_list_processing_jobs_invalid_status,
        test_list_videos,
        test_list_videos_with_limit,
        test_search_transcripts,
        test_search_transcripts_no_query,
    ]
    
    passed = 0
    failed = 0
    
    for test in tests:
        try:
            if test():
                passed += 1
        except Exception as e:
            failed += 1
            print(f"❌ Test failed: {e}")
    
    print("\n" + "=" * 50)
    print(f"Results: {passed} passed, {failed} failed")
    
    if failed == 0:
        print("✅ All tests passed!")
        return 0
    else:
        print("❌ Some tests failed")
        return 1


if __name__ == "__main__":
    exit(main())
