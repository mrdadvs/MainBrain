# VRBE UI Overview (Current Phase)

This document is a quick handoff for agents working on the current VRBE UI.

## Goal of current phase

Deliver a fast search-and-preview UI for characterized footage, while preserving the existing VideoDB backend/pipeline.

Implemented scope:
- VRBE tab with search filters and result grid
- Inline clip playback (no modal/popout)
- Infinite scrolling through search results in batches of 24 (no visible page controls)
- Project Design tab: select a project, edit scenes (autosave to PostgreSQL), show per-scene clip counts
- Project Design scene tabs: one horizontal tab per scene in sort order. The active scene's title, script, notes, and clips appear below the tabs. The `+` tab at the end creates a scene and selects it. Scenes are deleted after confirmation, and the neighboring scene is selected.
- Project Design clip grid per scene: VRBE-sized thumbnails with metadata below (filename, timecodes, duration, A/B-roll, note); click to play the proxy inline from `start_s` (stops at `end_s`); remove a scene clip (association only)
- Drag-and-drop reordering of scene tabs and of clips within a scene (including moving clips between grid rows)
- VRBE multi-selection (Ctrl/Shift/checkbox), bulk project assignment by changing Manual Characterization's Project Assignment dropdown
- Bulk Add to Scene for the current selection, and per-card `+`/`-` quick actions for the destination scene
- Inline "+ New Project" (Project Assignment and destination dropdowns) and "+ New Scene" (destination scene dropdown) creation from VRBE

Out of scope for this phase:
- Clip editing or clip trimming
- Moving clips between scenes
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
- `query`: unified search across transcript words and file names. Case-insensitive partial matching. Each space-separated term matches if it is found in any of those fields. The server returns one row per video, with `match_fields` (`transcript`, `filename`, or both) and, for transcript matches, a `clip_start_s`/`clip_end_s` at the matched words. Filename-only matches have no timestamp and open at 0. Photos match by file name only. Title matching is not implemented, because videos have no title column.
- `recorded_preset`: `today` | `last_week` | `last_month` | `six_months` | `last_year`. Omitted means Forever. Matches `videos.created_time` (recording date), not `ingested_at`. Videos with null `created_time` are excluded by any preset other than Forever.
- `today_start`: required when a preset is `today`. It must be an ISO datetime with a UTC offset. The UI sends the browser's local midnight, so "Today" means local midnight through now. The server falls back to its own local midnight if the value is omitted. Naive datetimes return 400.
- `camera`: `drone` | `gopro` | `sony` | `other`. Omitted means All. See the camera rule below.
- `uploaded_preset`: same values as `recorded_preset`, including `today`. Omitted means Forever. Matches `videos.ingested_at` (import date). `uploaded_from` and `uploaded_to` are still accepted for compatibility but the UI no longer sends them.
- `media`: `all` | `video` | `image`. Omitted means All.
- `sort`: `recorded_desc` (default) | `recorded_asc` | `size_desc` | `size_asc` | `duration_desc` | `duration_asc`. Applied in SQL across the whole filtered set, with the video id as a tie-breaker, so offset paging stays stable. Duration sorts photos last. File size uses `videos.size_bytes`.
- `project_id` (only videos assigned to this project)
- `unassigned=true` (only videos with `project_id` null). Combining it with `project_id` returns 400.
- `page`, `page_size`. The UI requests 24 per batch and increments `page` as the user scrolls. The server caps `page_size` at 96.

All filters run server-side against the whole library. Each result includes `project_id`, `assigned_project_title` (null when unassigned), `camera_type` (`drone`, `gopro`, `sony`, `other`), `file_size_bytes`, and `match_fields`. Video cards show the duration and the human-readable file size, and a "Matched …" badge when a search term matched.

Camera rule (computed in SQL at query time, no media reads, no NAS checks, no stored column). The first matching rule wins:
- `drone`: basename starts with `DJI`. No DJI footage has been verified yet.
- `gopro`: basename matches `G[XHP]<digit>…`, or the path contains `/100GOPRO/`.
- `sony`: path contains `/M4ROOT/`, or basename matches `C<4 digits>.MP4`. Brand confirmed as XAVC on a sample file.
- `other`: everything else.
Limitations: this is filename and folder based, so it is a heuristic. Drone is unverified. Non-matching files under `/processed/` that use GoPro names are classified as GoPro.

The VRBE tab shows a stationary top panel split into two columns (about 25% filters, 75% Manual Characterization). Only the results area scrolls.
- Left column: unified search (transcript or file name), Recorded, Uploaded, Camera, Media, Project, Sort, and Reset.
- Right column: Manual Characterization, with three fixed columns: Project Assignment, the selection information, and Add to Scene (destination project and scene selectors plus the button). The columns keep their positions and approximate size whether zero, one, or many videos are selected. One selected video shows its filename and scene usages. Several show "N videos selected" and an assigned-project summary in the same place. The usage list is height-constrained and scrolls internally. On narrow screens the 25/75 split stacks, but the three Manual Characterization columns do not.
- Each result card has a `+` button (add to the destination scene) and a `-` button (remove from the destination scene), plus an "In scene" indicator when the video is used there.

Selection (separate from playback state):
- Normal click selects one video and clears any other selection. Its card is highlighted.
- Ctrl+click (Cmd on macOS) toggles one video without clearing the others.
- Shift+click selects the consecutive range from the anchor to the clicked card, in displayed order. Ranges can cross loaded batch boundaries. Ctrl+Shift+click adds the range to the existing selection.
- Each card has a checkbox that toggles its selection. Selected cards are highlighted, and the count appears in Manual Characterization. "Select Loaded" (every video loaded so far) and "Clear Selection" sit in the status row above the scrolling results, next to the matching and loaded counts.
- Selected IDs persist while more batches load and when filters change. If selected videos are not in the current results, the status row shows how many are "outside the loaded results". Ctrl, Shift, checkbox, and card-action clicks never start playback. A normal click still opens the preview.

Infinite scrolling:
- The first batch is 24 videos, from the same `GET /api/vrbe/search` as before, ordered newest recording date first. When the results area is within 240px of its bottom, the next batch is appended. A subtle "Loading more…" note appears while it loads.
- The status row shows "N matching • M loaded". The footer shows "End of results" when nothing is left.
- Overlapping batch requests are blocked. A failed batch shows the error with a Retry button. Changing any filter or search resets to the first batch.
- The scroll position is read from the results area, not an IntersectionObserver.

Project Assignment (in Manual Characterization):
- One selected video shows its assigned project. Several selected videos show the shared project, or "Mixed" when they differ, until a project is chosen.
- Changing the dropdown is the only assignment action. The change applies immediately to every selected video through `PUT /api/videos/project-assignments`, which is transactional. "Unassigned" is an option.
- While the request is pending, the dropdown is disabled and shows a saving status. On failure, the dropdown reverts to the previous value and the error is shown.
- Success shows a confirmation such as "Assigned N videos to <project>." or "Unassigned N videos.", then refreshes the active search. Videos that enter or leave the Project filter are reflected. Selected IDs are kept, even when the videos leave the current results.
- Assignment never adds, removes, or changes scene usage. A destination project does not need scenes.
- "+ New Project" in this dropdown creates the project and assigns the selected videos to it right away, since the dropdown is the only assignment action.
- Single-video usage (the filename and scene list) is shown only when exactly one video is selected. Multi-selection shows a count summary in the same place.

Destination defaults (the Add to Scene project; it does not change any video's assignment):
- A single selected video, or several videos that share one assigned project, sets the destination project to that project. After a successful assignment, the destination becomes the newly assigned project, unless the user has manually chosen a different destination.
- Mixed or unassigned selections do not change the destination. A manual destination choice is kept until the selection changes. Ordinary re-renders never reset it.
- Changing the destination project clears the scene selection. If the project is unchanged, the selected scene is kept.

Add to Scene (bulk): adds every selected video to the destination scene. Without both a project and a scene it shows "Must select project/scene first." It calls `POST /api/scenes/{id}/clips/bulk` with `{"video_ids": [...]}`, in the selection order (for a Shift range, the displayed order). Each video is added as a full-video association: `start_s: 0`, `end_s` = `duration_s`, `clip_type: "B-roll"`, empty note, appended after the scene's last clip. Videos already fully present in the scene are skipped. Trimmed segments of the same video do not block the full-video add. Videos with a missing ID or an invalid `duration_s` are reported under `failed`. The result is a summary such as "8 added, 2 already in scene." The request is transactional, so the added rows commit together. Adding a video never changes its assigned project.

Transcript search "Add to scene" uses the same bulk endpoint with one video. It adds the whole source video, not the search-hit time range. Search-hit timestamps are display and preview context only and are never stored as clip boundaries. If the video is already in the scene as a full-length clip, the viewer shows "This video is already in the scene as a full-length clip."

Per-card `+`: adds that one video to the destination scene with the same defaults and duplicate prevention. It does not change the multi-selection and does not start playback.

Per-card `-`: is disabled when the video is not used in the destination scene. If the video has several associations in that scene, a chooser lists each one's start and end time. A removal requires an inline confirmation, then calls `DELETE /api/scene-clips/{id}`. It removes only that association. The video and its media are never deleted, and associations in other scenes or projects are untouched.

Inline creation (no need to open Project Design):
- Project Assignment dropdown and destination project dropdown: "+ New Project" opens a compact form. The new project is created with `POST /api/projects`, all project dropdowns refresh, and it is selected. Creating a project from the Project Assignment dropdown assigns the selected videos to it immediately, like any other dropdown choice. Creating one in the destination dropdown clears the scene and does not change any video's assignment.
- Destination scene dropdown: "+ New Scene" (requires a destination project) opens a compact form. The scene is created with `POST /api/projects/{id}/scenes`, appended to the end, and selected. No footage is added until "Add to Scene" is clicked.
- Names are trimmed and must be non-empty and at most 200 characters. Create and Cancel buttons are provided. Duplicate submissions are blocked while a create is in progress, and Cancel creates nothing.

Membership indicators come from the destination project's detail (`GET /api/projects/{id}`), not from per-card requests. They refresh after every add or remove.

Each result includes `project_id` and `assigned_project_title` (null when unassigned).

Project assignment (PostgreSQL `videos.project_id` is authoritative; `videos.project_title` is legacy):
- `GET /api/videos/{video_id}` returns one video's detail, including project fields.
- `PUT /api/videos/{video_id}/project` with body `{"project_id": <int or null>}` assigns or unassigns one video.
- `PUT /api/videos/project-assignments` with body `{"video_ids": [...], "project_id": <int or null>}` assigns or unassigns many videos in one transaction. If any ID is missing (404), nothing changes. Duplicate IDs are ignored.
- `POST /api/videos/project-assignments/lookup` with body `{"video_ids": [...]}` returns each video's current assigned project (used for the "Mixed" display).
- `GET /api/videos/{video_id}/usage` returns the assigned project plus `usages`: each scene clip that uses the video, with `project_id`, `project_title`, `scene_id`, `scene_title`, `scene_clip_id`, `start_s`, and `end_s`. Returns 404 for a missing video.

Scene membership (used by Add to Scene):
- `POST /api/scenes/{scene_id}/clips` adds one clip with caller-supplied `start_s`/`end_s`. It returns 404 for a missing scene or video and 400 for an invalid `clip_type`. A request for the whole video (or a still image) returns 409 if that video is already in the scene as a full-length clip. Trimmed clips are never blocked. The VRBE UI uses the bulk endpoint for full-video adds.
- `POST /api/scenes/{scene_id}/clips/bulk` with `{"video_ids": [...]}` returns `{scene_id, added, already_present, failed}`. A missing or invalid video appears under `failed` with a reason, and the other videos still succeed. It returns 404 for a missing scene and 400 for an empty list.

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

Scene clips (grid, same card styling as the VRBE results grid):
- Clips render as a responsive grid of cards. The thumbnail uses the VRBE 16:9 aspect ratio, and the metadata sits below it: filename (basename of `video_path`), `start_seconds` → `end_seconds`, duration, A-roll/B-roll, and note. The remove button and drag handle sit in the header row.
- Thumbnails prefer the clip's own `thumbnail_url` and fall back to the video thumbnail endpoint, then to a placeholder. Images load lazily. Failed URLs are not retried during the session. No NAS scans or thumbnail generation happen at display time.
- Video availability comes from `GET /api/videos/{video_id}` (`proxy_ready`, `proxy_url`). Clips without a ready proxy show "Proxy pending" and their thumbnail is disabled.
- Clicking the thumbnail replaces it inline with a `<video>` that uses the existing `proxy_url`, in the same card. The card size does not change. It seeks to `start_seconds`, pauses near `end_seconds`, and scrubbing past the end keeps playing. No modal or expanded player is used.
- The `-` button asks for inline confirmation, then calls `DELETE /api/scene-clips/{id}`. It removes only the association. The video and its media are never deleted.

Drag-and-drop ordering (HTML5 drag events, no extra library):
- Scene tabs are reordered by dragging a tab left or right within the project. Clips are reordered by dragging their `⋮⋮` handle within their own scene, including across grid rows. Cross-scene clip drags are rejected.
- The UI updates immediately. On a failed save, the previous order is restored and an error is shown. Overlapping reorders are blocked while one is saving.
- Keyboard reordering is not implemented.

Backend result filtering includes every ingested video with a known duration (all cameras):
- `duration_s IS NOT NULL` is the only base requirement. Thumbnails, transcripts, scenes, and proxies are not required for discovery.
- Each result carries `processing_status`: `ready` (thumbnail and proxy present), `partial` (missing a thumbnail or proxy), or `failed` (`transcript_reason = 'extraction_failed'`).

If `query` is provided:
- Only videos with `has_transcript = true` are searched (transcript-based matching is unchanged).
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

For a partial result, the card shows **Partially processed** when the proxy is ready but the thumbnail is missing, and **Proxy pending** when the proxy is not ready. Failed results show **Processing failed**. Playback is disabled in each case, and a missing thumbnail shows the "No thumbnail" placeholder.

## Frontend notes

- Main file: `vrbe_web/main.js`
- Styling: `vrbe_web/styles.css` (dark, compact desktop layout)
- Page size default: `24`
- Tabs shown:
  - VRBE (two-column stationary top panel: filters on the left, Manual Characterization on the right; a scrolling results area below)
  - Project Design (project selector, scene tabs, scenes editor, per-scene clip grid with inline preview, drag ordering, and remove)
- The Project filter list is reloaded from `GET /api/projects` each time the VRBE tab is shown.

## Safe extension points for next phase

1. Add richer sort/filter options to `/api/vrbe/search`.
2. Improve card metadata and transcript context display.
3. Add virtualized/lazy grid rendering for very large pages.
4. Implement project editor area under current reserved panel.
