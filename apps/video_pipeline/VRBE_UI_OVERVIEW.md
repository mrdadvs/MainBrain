# VRBE UI Overview (Current Phase)

This document is a quick handoff for agents working on the current VRBE UI.

## Goal of current phase

Deliver a fast search-and-preview UI for characterized footage, while preserving the existing VideoDB backend/pipeline.

Implemented scope:
- VRBE tab with search filters and result grid
- Inline clip playback (no modal/popout)
- Pagination for large catalogs
- Project Design tab: select a project, edit scenes (autosave to PostgreSQL), show per-scene clip counts
- Project Design scene tabs: one horizontal tab per scene in sort order. The active scene's title, script, notes, and clips appear below the tabs. The `+` tab at the end creates a scene and selects it. Scenes are deleted after confirmation, and the neighboring scene is selected.
- Project Design clip list per scene: thumbnail, filename, timecodes, duration, A/B-roll, note; click to preview from `start_s` (stops at `end_s`); remove a scene clip (association only)
- Drag-and-drop reordering of scene tabs and of clips within a scene

Out of scope for this phase:
- Clip editing, clip trimming, multi-select, or per-card +/- buttons in VRBE
- Clip reordering across scenes
- Keyboard reordering
- Proxy generation logic

## Runtime entry points

- UI URL: `http://<host>:8502/vrbe/`
- API base: `http://<host>:8502/api`
- Main backend file: `apps/video_pipeline/api.py`
- Frontend files: `apps/video_pipeline/vrbe_web/`
- Service unit: `apps/video_pipeline/systemd/mainbrain-videodb-api.service`

## Architecture (current)

- FastAPI serves:
  - JSON APIs (`/api/...`)
  - Static VRBE UI (`/vrbe/...`)
  - Thumbnail/proxy media routes
- Frontend is a lightweight React app (no build pipeline required at runtime).
- Data source is PostgreSQL (`videos`, `transcript_words`, `transcript_segments`, etc.).

## Search behavior

Frontend sends filters to `GET /api/vrbe/search`:
- `query` (spoken/transcript terms)
- `recorded_preset`: `last_week` | `last_month` | `six_months` | `last_year`. Omitted means Forever. Matches `videos.created_time` (recording date), not `ingested_at`. Videos with null `created_time` are excluded by any preset other than Forever.
- `camera`: `drone` | `gopro` | `sony` | `other`. Omitted means All. See the camera rule below.
- `uploaded_preset`: same values as `recorded_preset`. Omitted means Forever. Matches `videos.ingested_at` (import date). `uploaded_from` and `uploaded_to` are still accepted for compatibility but the UI no longer sends them.
- `project_id` (only videos assigned to this project)
- `unassigned=true` (only videos with `project_id` null). Combining it with `project_id` returns 400.
- `page`, `page_size`

All filters run server-side against the whole library. Each result includes `project_id`, `assigned_project_title` (null when unassigned), and `camera_type` (`drone`, `gopro`, `sony`, `other`).

Camera rule (computed in SQL at query time, no media reads, no NAS checks, no stored column). The first matching rule wins:
- `drone`: basename starts with `DJI`. No DJI footage has been verified yet.
- `gopro`: basename matches `G[XHP]<digit>…`, or the path contains `/100GOPRO/`.
- `sony`: path contains `/M4ROOT/`, or basename matches `C<4 digits>.MP4`. Brand confirmed as XAVC on a sample file.
- `other`: everything else.
Limitations: this is filename and folder based, so it is a heuristic. Drone is unverified. Non-matching files under `/processed/` that use GoPro names are classified as GoPro.

The VRBE tab shows a stationary top panel split into two columns (about 25% filters, 75% Manual Characterization). Only the results area scrolls.
- Left column: transcript search, Recorded, Uploaded, Camera, Project, and Reset.
- Right column: the selected video's filename, its assigned project selector (persisted immediately through `PUT /api/videos/{video_id}/project`), the usage list (height-constrained), and the destination project and scene selectors with an Add button.

Clicking a video card selects it and highlights it. Assignment is separate from usage: a video can be assigned to one project and used in other projects' scenes. Changing the assigned project does not change any scene usage. If the change makes the video stop matching the active Project filter, the results refresh. If that empties the current page, the search falls back to the last available page.

Add to scene: the destination project selector and scene selector are kept when another video is selected. Changing the destination project clears the scene selection. Add without both selected shows "Must select project/scene first." Add calls `POST /api/scenes/{id}/clips` with the full video (`start_s: 0`, `end_s` = `duration_s`, `clip_type: "B-roll"`, empty note). The server appends the clip at the end of the scene. Adding a video does not change its assigned project, and the same video may be added to any number of scenes. A video with a missing or invalid `duration_s` is not added, and the UI shows a warning. After a successful add, the usage list refreshes and a success message appears.

Each result includes `project_id` and `assigned_project_title` (null when unassigned).

Project assignment (PostgreSQL `videos.project_id` is authoritative; `videos.project_title` is legacy):
- `GET /api/videos/{video_id}` returns one video's detail, including project fields.
- `PUT /api/videos/{video_id}/project` with body `{"project_id": <int or null>}` assigns or unassigns the video.
- `GET /api/videos/{video_id}/usage` returns the assigned project plus `usages`: each scene clip that uses the video, with `project_id`, `project_title`, `scene_id`, `scene_title`, `scene_clip_id`, `start_s`, and `end_s`. Returns 404 for a missing video.

## Project Design

Uses the existing project endpoints. PostgreSQL is the only store (no NAS JSON, no Save/Load buttons):
- `GET /api/projects` populates the project selector.
- `POST /api/projects` (New Project) creates a project, which is then selected.
- `GET /api/projects/{id}` loads scenes in `sort_order`, with each scene's clips in `sort_order`.
- `POST /api/projects/{id}/scenes` adds a scene.
- `PATCH /api/scenes/{id}` autosaves title, script, and notes (700 ms debounce, plus flush on blur).
- `DELETE /api/scenes/{id}` deletes a scene after confirmation. Its scene clips are removed. Videos are not.
- `PUT /api/projects/{id}/scenes/order` with `{"ids": [...]}` reorders a project's scenes. The IDs must be exactly the project's scenes (409 otherwise). Duplicates return 400.
- `PUT /api/scenes/{id}/clips/order` with `{"ids": [...]}` reorders a scene's clips using the same rules.

Scene clips:
- Each clip row shows the thumbnail (`thumbnail_url`, falling back to the video thumbnail, then a placeholder), filename (basename of `video_path`), `start_seconds` → `end_seconds`, duration, A-roll/B-roll, and note.
- Video availability comes from `GET /api/videos/{video_id}` (`proxy_ready`, `proxy_url`). Clips without a ready proxy show "Proxy pending" and their thumbnail is disabled.
- Clicking the thumbnail previews the clip in an inline `<video>` that uses the existing `proxy_url`. It seeks to `start_seconds`, pauses near `end_seconds`, and scrubbing past the end keeps playing.
- The `-` button asks for inline confirmation, then calls `DELETE /api/scene-clips/{id}`. It removes only the association. The video and its media are never deleted.

Drag-and-drop ordering (HTML5 drag events, no extra library):
- Scene tabs are reordered by dragging a tab left or right within the project. Clips are reordered by dragging their `⋮⋮` handle within their own scene. Cross-scene clip drags are rejected.
- The UI updates immediately. On a failed save, the previous order is restored and an error is shown. Overlapping reorders are blocked while one is saving.
- Keyboard reordering is not implemented.

Backend result filtering currently includes only ready items:
- `has_transcript = true`
- `has_thumbs = true`
- `thumbnail_path IS NOT NULL`
- `duration_s IS NOT NULL`

If `query` is provided:
- Search matches `transcript_words.word`
- Clip window is derived from min/max matched word timestamps
- Transcript snippet is nearest matching segment (with fallback)

If `query` is empty:
- Uses the first transcript segment as card snippet
- Clip defaults to start of video with capped preview window

## Playback behavior

- Card click swaps thumbnail to inline `<video>` in-place.
- Only one card can be active at a time.
- Playback seeks to `clip_start_s` after metadata load, then autoplay is attempted.
- Playback URL is `proxy_url` from `/api/vrbe/videos/{video_id}/proxy`.

## Media routes

- `GET /api/vrbe/videos/{video_id}/thumbnail`
  - Resolves local thumbnail first, then NAS path.
- `GET /api/vrbe/videos/{video_id}/proxy`
  - Requires `proxy_ready = true` and valid proxy path.
  - Returns MP4 with range support headers.
- Legacy/static thumbnail routes are also exposed (`/thumbnails/...`, `/thumbs/...`).

## “Proxy pending / unavailable” meaning

A result can appear in search while playback is disabled if:
- `proxy_ready` is false, or
- proxy path exists in DB but file is not currently reachable on disk/NAS.

UI shows this as **Proxy pending** and disables play for that card.

## Frontend notes

- Main file: `vrbe_web/main.js`
- Styling: `vrbe_web/styles.css` (dark, compact desktop layout)
- Page size default: `24`
- Tabs shown:
  - VRBE (two-column stationary top panel: filters on the left, Manual Characterization on the right; a scrolling results area below)
  - Project Design (project selector, scenes editor, per-scene clip list with preview and remove)
- The Project filter list is reloaded from `GET /api/projects` each time the VRBE tab is shown.

## Safe extension points for next phase

1. Add richer sort/filter options to `/api/vrbe/search`.
2. Improve card metadata and transcript context display.
3. Add virtualized/lazy grid rendering for very large pages.
4. Implement project editor area under current reserved panel.
