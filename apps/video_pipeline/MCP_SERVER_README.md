# MainBrain VideoDB MCP Server

VideoDB MCP (Model Context Protocol) server for MainBrain. Exposes search/query
tools plus bounded import/characterization workflow tools.

## Quick Start

### 1. Install Dependencies

```bash
cd /home/mdv/mainbrain/apps/video_pipeline
pip install -r requirements.txt
```

The MCP SDK (`mcp>=0.1.0`) has been added to requirements.txt.

### 2. Start the Server

**Locally (stdio mode, for manual testing):**

```bash
python3 mcp_server.py
```

The server uses stdio transport and will listen on stdin/stdout. Output will include MCP protocol messages.

**HTTP mode background worker safety**

`mcp_server_http.py` now gates background workers behind explicit role flags so
API/test instances do not accidentally process characterization jobs.

Set these environment variables only on the designated production worker
instance:

```bash
MB_ENABLE_BACKGROUND_WORKERS=1
MB_WORKER_ROLE=primary
MB_PRIMARY_WORKER_ROLE=primary
```

Leave `MB_ENABLE_BACKGROUND_WORKERS=0` (default) on all non-worker instances.

**For Claude Desktop (Mac/Windows):**

Edit `~/.config/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "mainbrain-videodb": {
      "command": "python3",
      "args": [
        "/home/mdv/mainbrain/apps/video_pipeline/mcp_server.py"
      ]
    }
  }
}
```

Then restart Claude Desktop.

### 3. Verify Server is Running

Run tests to verify tools work:

```bash
pytest test_mcp_server.py -v
```

## Available Tools

Search/query tools:
- `search_transcripts`
- `list_videos`
- `get_video_details`
- `list_video_clips`

Import/processing tools:
- `list_import_sources`
- `preview_import`
- `execute_import`
- `control_import_job`
- `get_import_job`
- `get_import_manifest`
- `list_processing_jobs`
- `get_processing_job`
- `create_processing_job`
- `retry_processing_items`

### 1. `list_import_sources()`

List removable media devices (SD cards, USB drives) with video counts.

**Response includes:**
- Device ID
- Mount point
- Description
- Number of videos
- Total size

**Example:**
```
list_import_sources()
→ "Found 1 device:
    device-123: /mnt/gopro (12 videos, 3400.5 MB)"
```

### 2. `preview_import(source_id, selected_relative_paths=None)`

Preview incremental import candidates from removable media WITHOUT copying files.

**Parameters:**
- `source_id`: Device ID from `list_import_sources()`
- `selected_relative_paths` (optional): explicit relative paths to preview

**Response includes:**
- Total videos on card
- Metadata-identified previously imported files
- New/ambiguous candidate files (name, timestamp when available)
- Total bytes requiring import
- NAS availability status

**Important:** This is read-only - no files are copied.

**Example:**
```
preview_import("device-123")
→ {
    "total_videos_on_card": 233,
    "metadata_duplicates_identified": 232,
    "new_or_ambiguous_candidates": 1,
    "candidate_bytes_to_import": 178257920,
    "candidates": [{ "relative_path": "DCIM/100GOPRO/GX020999.MP4", ... }]
  }
```

### 3. `execute_import(source_id, project_id=None, auto_queue_characterization=True, selected_relative_paths=None)`

Starts asynchronous verified import. By default it imports only preview candidates (new/ambiguous files), not metadata-known files.

### 4. `control_import_job(import_job_id, action, reason=None)`

Safely stops an import job without corrupting already copied files.

**Parameters:**
- `import_job_id`: ID returned by `execute_import`
- `action`: `pause` or `cancel`
- `reason` (optional)

### 5. `get_import_job(import_job_id=None, import_id=None)`

Returns import job status/progress plus preview summary data used when the job was created.

### 6. `list_processing_jobs(status=None)`

List processing jobs with progress.

**Parameters:**
- `status` (optional): Filter by status
  - `pending` - waiting to process
  - `running` - currently processing
  - `completed` - finished successfully
  - `completed_with_errors` - finished with some failures
  - `failed` - all items failed

**Response includes:**
- Job ID
- Status
- Progress (completed/total items)
- Error count
- Timestamps

**Example:**
```
list_processing_jobs("completed")
→ "Processing Jobs (3):
    Job #28: COMPLETED
      Items: 1/1 completed, 0 failed
      Created: 2026-11-03T14:15:11..."
```

### 7. `get_processing_job(job_id)`

Get detailed information about a specific job.

**Parameters:**
- `job_id` (required): Job ID number

**Response includes:**
- Job status and timestamps
- Progress (items completed/failed/skipped/pending)
- Per-item status and associated video IDs
- Error messages if any

**Example:**
```
get_processing_job(28)
→ "Job #28 Details
    Status: COMPLETED
    Created: 2026-11-03T14:15:11
    Progress:
      Total: 1
      Completed: 1
      Failed: 0
    Items:
      Item #27: COMPLETED (Video #64)"
```

### 8. `list_videos(project_id=None, review_status=None, limit=50)`

Query VideoDB records.

**Parameters:**
- `project_id` (optional): Filter by project title
- `review_status` (optional): Filter by status
  - `unassigned` - not yet assigned to project
  - `assigned` - part of a project
  - `reviewed` - reviewed and classified
  - `archived` - archived
- `limit` (optional, default 50, max 1000): Maximum results

**Response includes:**
- Video ID and filename
- Duration, resolution, frame rate
- Processing flags (audio, transcript, scenes, thumbnails)
- Review status and project

**Example:**
```
list_videos(review_status="unassigned", limit=5)
→ "Videos (3):
    Video #64: GX011154.MP4
      Duration: 28.03s (3840x2160 @ 29.97fps)
      Audio: True | Transcript: True | Scenes: True | Thumbs: True
      Review: unassigned | Project: Unassigned"
```

### 6. `search_transcripts(query, limit=20)`

Full-text search over transcript segments.

**Parameters:**
- `query` (required): Search text (case-insensitive, substring matching)
- `limit` (optional, default 20, max 100): Maximum results

**Response includes:**
- Video ID and filename
- Timestamp range (start_s - end_s)
- Matching text excerpt

**Example:**
```
search_transcripts("computer")
→ "Transcript Search Results (2):
    Video #64: GX011154.MP4
      [2.29s - 6.53s]: Computers everywhere, funny IP address, C."
```

### 7. `list_video_clips(video_id)`

Get scene detection results (clips) for a specific video.

**Parameters:**
- `video_id` (required): Video ID number

**Response includes:**
- Video filename and duration
- Number of clips
- Per-clip timestamps, duration, and score

**Example:**
```
list_video_clips(64)
→ "Scene Clips for Video #64
    Video: GX011154.MP4
    Duration: 28.03s
    Clips: 1
    Clip #3: 0.00s - 28.03s (28.03s, score: 0.0)"
```

### 8. `get_video_details(video_id)`

Get comprehensive information about a video.

**Parameters:**
- `video_id` (required): Video ID number

**Response includes:**
- File path and SHA256 hash
- File size and ingestion timestamp
- Metadata (duration, resolution, FPS, creation time)
- Processing status (transcript, scenes, thumbnails with segment/clip/file counts)
- Classification (review status, project)
- Thumbnail file paths

**Example:**
```
get_video_details(64)
→ "Video #64 Details
    File: /mnt/nas/media/raw_media/.../GX011154.MP4
    SHA256: 71d76e34bff5c2c615c0ecc6bd2f375a51513c3e...
    Size: 151.0 MB
    
    Metadata:
      Duration: 28.03s
      Resolution: 3840x2160
      Frame Rate: 29.97 fps
    
    Processing Status:
      Audio Stream: True
      Transcript: True (reason: transcribed)
        - Segments: 1
        - Words: 6
      Scenes: True
        - Clips: 1
      Thumbnails: True
    
    Thumbnails:
      Poster: /mnt/nas/media/derived/thumbs/.../poster.jpg
      Clip Thumbs:
        Clip #3: /mnt/nas/media/derived/thumbs/.../clip_3.jpg"
```

## Manual Testing

### Quick Test Script

```bash
python3 << 'EOF'
from mcp_server import MainBrainMCPServer

server = MainBrainMCPServer()

# List tools
tools = server._list_tools()
print(f"✅ {len(tools)} tools registered")

# Test list_import_sources
result = server._call_tool("list_import_sources", {})
print(f"✅ list_import_sources: {result.content[0].text[:60]}...")

# Test list_processing_jobs
result = server._call_tool("list_processing_jobs", {})
print(f"✅ list_processing_jobs: {result.content[0].text[:60]}...")

# Test list_videos
result = server._call_tool("list_videos", {"limit": 1})
print(f"✅ list_videos: {result.content[0].text[:60]}...")

# Test search_transcripts
result = server._call_tool("search_transcripts", {"query": "a"})
print(f"✅ search_transcripts: {result.content[0].text[:60]}...")

print("\n✅ All tools responding")
EOF
```

### Run Full Test Suite

```bash
pytest test_mcp_server.py -v

# Run specific test class
pytest test_mcp_server.py::TestListVideos -v

# Run with output
pytest test_mcp_server.py -v -s
```

## Input Validation

All tools validate their inputs:

| Parameter | Validation |
|-----------|-----------|
| `source_id` | Required, string, must exist in removable media discovery |
| `job_id` | Required, integer, must exist in database |
| `video_id` | Required, integer, must exist in database |
| `status` | Optional, must be in allowed enum |
| `review_status` | Optional, must be in allowed enum |
| `query` | Required, non-empty string |
| `limit` | Optional, clamped to [1, MAX_LIMIT] |

Errors are returned with `is_error=True` and descriptive messages.

## Read-Only Guarantee

✅ **This server is fully read-only:**

- No database modifications
- No filesystem writes
- No file copying (preview_import is safe)
- No job creation
- No processing initiation
- Database sessions use read-only query patterns

All operations are queries only. Write operations will be added in a separate phase with explicit authorization.

## Architecture Notes

### Database Access
- Each tool creates a fresh `SessionLocal()` session
- Sessions are closed after tool completion
- No transactions or commits
- Foreign key relationships followed via SQLAlchemy relationships

### Import Preview
- Calls `RemovableMediaDiscovery.discover()` (existing function)
- Verifies NAS mount but does not trigger import
- No temporary state created
- No confirmation tokens generated

### Error Handling
- Try/except wraps all tool implementations
- Errors return `is_error=True` with message
- Invalid inputs caught before database access
- Missing resources return friendly "not found" messages

### Performance
- Query limits prevent returning unbounded results
- Default limit is 50 items (configurable 1-1000)
- Transcript search limited to 100 results
- No full-table scans; queries filtered by input

## Compatibility

### With Existing Systems
- ✅ Reuses existing database models
- ✅ Reuses existing discovery/import functions
- ✅ Compatible with FastAPI app (separate processes)
- ✅ Compatible with Streamlit viewer (separate processes)
- ✅ Does not conflict with worker process

### Not Yet Implemented
- ❌ Buzz integration
- ❌ Authentication/authorization
- ❌ WebSocket transport

## Troubleshooting

### "ModuleNotFoundError: No module named 'mcp'"

```bash
pip install mcp>=0.1.0
```

### Server won't start

Check Python environment:
```bash
which python3
python3 --version  # Should be 3.10+
cd /home/mdv/mainbrain/apps/video_pipeline
source .venv/bin/activate  # If using venv
python3 mcp_server.py
```

### Database connection errors

Verify PostgreSQL is running:
```bash
psql -U mdv -d mainbrain -c "SELECT COUNT(*) FROM videos;"
```

### Tests fail

Check .env configuration:
```bash
cat /home/mdv/mainbrain/apps/video_pipeline/.env
```

## Support

- Server logs to `logging.INFO` level
- Each tool call is logged with parameters and result status
- Use `pytest -s` to see detailed output during tests
