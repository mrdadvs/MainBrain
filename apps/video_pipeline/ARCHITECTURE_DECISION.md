# Architecture Decision: PostgreSQL Is the Source of Truth for Projects

## Decision

PostgreSQL is the single source of truth for videos, projects, scenes, scene scripts, and scene clip assignments. The VRBE UI and the Project Design tab read and write these records through the FastAPI endpoints in `api.py`.

- No project skeleton JSON is stored on the NAS.
- There are no manual Save or Load buttons. Edits persist directly to PostgreSQL.
- A future DaVinci export may generate a portable editing plan from PostgreSQL when needed. It is not a storage layer.

## Data Model

| Table | Purpose | Key rules |
|---|---|---|
| `videos` | Imported media and metadata | `project_id` is nullable and references `projects.id` with `ON DELETE SET NULL`. It is indexed. |
| `projects` | Project records | `id`, `title`, `description`, timestamps |
| `project_scenes` | Ordered scenes in a project | `project_id` cascades on delete. Ordered by `sort_order`. |
| `scene_clips` | Ordered clip references within a scene | `scene_id` cascades on delete. `video_id` references `videos.id` with `ON DELETE RESTRICT`. Stores `start_s`, `end_s`, `clip_type` (`A-roll` or `B-roll`), `sort_order`, and `note`. |

Assignment rules:

- `videos.project_id` is the authoritative project assignment for a video. A video has zero or one assigned project.
- A video can appear in any number of projects and scenes through `scene_clips`. Scene clips do not depend on `videos.project_id`.
- `videos.project_title` is a legacy string column kept for backward compatibility. No code reads it as an assignment source. Writes to it are not part of the assignment path.
- Import leaves `videos.project_id` NULL. Videos are assigned explicitly through the API or VRBE.
- Deleting a scene or a scene clip never deletes its video or media. Deleting a video is blocked while `scene_clips` reference it.

## API Surface

- Video assignment: `PUT /api/videos/{id}/project` assigns or unassigns a project. `GET /api/videos/{id}` returns `project_id` and `assigned_project_title`.
- Search: `GET /api/vrbe/search` accepts a `project_id` filter. Each item includes `project_id` and `assigned_project_title`.
- Projects: `GET/POST /api/projects`, `GET/PATCH/DELETE /api/projects/{id}`.
- Resolve export: `GET /api/projects/{id}/import-plan` is read-only. It returns ordered scenes, their clip selections (`start_seconds`/`end_seconds` as stored), and each source file once with NAS path, size, sha256, and fps. Used by the Windows importer in `resolve_import/`.
- Scenes: `POST /api/projects/{id}/scenes`, `PATCH/DELETE /api/scenes/{id}`.
- Scene clips: `POST /api/scenes/{id}/clips` attaches a clip. `DELETE /api/scene-clips/{id}` removes only the association.

## Media Handling

- Playback uses the local-first proxy: `GET /api/vrbe/videos/{id}/proxy`. It returns 404 until `proxy_ready` is true.
- Thumbnails are served by the API: `GET /api/vrbe/videos/{id}/thumbnail`.
- The UI reads media URLs from the API responses and does not access the NAS directly.

## Imports

The import pipeline is unchanged by this decision. It writes videos and metadata to PostgreSQL and does not write project assignments or project JSON.

## Superseded Proposals

These options were considered for the project-video association. They are not adopted.

- **Option A (string `project_title` plus a NAS JSON import manifest):** rejected. It has no referential integrity, and it splits project state between PostgreSQL and NAS files.
- **Option B (`project_id` foreign key):** adopted as the authoritative assignment. It was added in migration `5d8e2a7f41c0`.
- **Option C (separate `import_manifests` table):** not adopted. It adds audit tracking that is not needed at the current pilot stage.

## Future Work (Not Implemented)

- Clip adding and reordering from the VRBE UI.
- Drag-and-drop scene and clip ordering.
- A DaVinci export that generates an editing plan from PostgreSQL.
