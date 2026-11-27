# VRBE → DaVinci Resolve importer

Windows-side tool that copies a VRBE project's original source media from the NAS to the laptop, then builds the matching DaVinci Resolve Studio project (numbered scene bins and named clip selections). Resolve then works fully offline.

Out of scope by design: MainBrain proxies, bidirectional sync, a second database, and deleting or overwriting anything in Resolve.

## Setup (Windows laptop, PowerShell)

### 1. Get the code

Clone once:

```powershell
cd C:\Dev
git clone https://github.com/mrdadvs/MainBrain.git
cd C:\Dev\MainBrain
```

Update later:

```powershell
cd C:\Dev\MainBrain
git pull --ff-only origin master
```

The importer lives in `C:\Dev\MainBrain\apps\video_pipeline\resolve_import`. Its commands run from `C:\Dev\MainBrain\apps\video_pipeline`.

### 2. Install Python

Install 64-bit Python 3.14.5. This version is verified against DaVinci Resolve Studio 21.2.0.6 on the laptop. Tick "Add python.exe to PATH". The importer uses only the standard library.

No pip packages are needed. The importer uses only the standard library.

```powershell
py -3 --version
cd C:\Dev\MainBrain\apps\video_pipeline
```

### 3. Enable Resolve external scripting

In DaVinci Resolve Studio: *Preferences → System → General → External scripting using* → `Local`. Save, then restart Resolve. The default scripting folder is `%PROGRAMDATA%\Blackmagic Design\DaVinci Resolve\Support\Developer\Scripting`. Set `RESOLVE_SCRIPT_API` only if Resolve is installed elsewhere.

### 4. Test the Resolve scripting API

With Resolve open on a project and the setting above enabled, run this from PowerShell:

```powershell
python -c "import sys; sys.path.append(r'C:\ProgramData\Blackmagic Design\DaVinci Resolve\Support\Developer\Scripting\Modules'); import DaVinciResolveScript as d; r = d.scriptapp('Resolve'); print(r.GetProductName(), r.GetVersionString(), r.GetProjectManager().GetCurrentProject().GetName())"
```

Expected: the product name, version, and the open project's name. A `None` result or an `AttributeError` means Resolve is closed, external scripting is not set to `Local`, no project is open, or the Python version is not accepted. Fix that before the import.

### 5. Verify NAS connectivity and path mapping

The API returns NAS paths like `/mnt/nas/media/gopro/GX011145.MP4`. The NAS is reachable on the laptop as `\\mdv_data\media` (verified), so the importer maps those to `\\mdv_data\media\media\gopro\GX011145.MP4`. Check the mapping by hand first:

```powershell
Test-Path "\\mdv_data\media\media"
Test-Path "\\mdv_data\media\media\gopro\GX011145.MP4"
Get-Item "\\mdv_data\media\media\gopro\GX011145.MP4" | Select-Object Name, Length
net use
```

`GX011145.MP4` is a project 3 source of 224,888,592 bytes. Both `Test-Path` calls must return `True`, and the `Length` must match. If the share needs credentials, run `net use \\mdv_data\media /user:<NAS user>` first. The importer stores no credentials.

If the share mounts at a different path, create `C:\Dev\MainBrain\apps\video_pipeline\resolve_import\resolve_import.local.json` with the matching keys (it is Git-ignored):

```json
{
  "nas_server_prefix": "/mnt/nas",
  "nas_windows_root": "\\\\mdv_data\\media"
}
```

### 6. Check API reachability

The laptop must reach the VRBE API. It is served on the MainBrain host, not the laptop:

```powershell
Invoke-RestMethod http://192.168.1.50:8502/api/projects/3/import-plan | Select-Object -ExpandProperty project
```

It should print the project 3 title. If it returns 404, the API has not been restarted with this code yet. If the call times out, check the Windows firewall and the LAN path to `192.168.1.50:8502`.

### 7. Run the importer for project 3

Run from `C:\Dev\MainBrain\apps\video_pipeline`. Project 3 is "Digital Skylight". Run the preflight first. It writes nothing:

```powershell
python -m resolve_import 3 --api-url http://192.168.1.50:8502 --dest C:\VRBE --preflight-only
```

Then run the import. It prints the same report and asks for confirmation before copying:

```powershell
python -m resolve_import 3 --api-url http://192.168.1.50:8502 --dest C:\VRBE
```

Media lands in `C:\VRBE\VRBE-3\media\` and the Resolve project is `Digital Skylight [VRBE 3]`. Add `--yes` only after the preflight has been reviewed.


## Windows GUI

Run with no arguments to open the window (Tkinter, part of the standard Python install):

```powershell
cd C:\Dev\MainBrain\apps\video_pipeline
python -m resolve_import
```

- **Project** is a dropdown of VRBE projects from the API. **Refresh** reloads the list and the preview.
- **Destination** is the local root folder. **Browse** opens a native folder picker.
- The preview updates automatically after a project or destination change. It shows scenes, assigned clips, unique source videos, videos already downloaded and to download, total and required transfer size, free disk space, clip assignments to add to Resolve, and the Resolve project name.
- **Import** asks for confirmation, copies the missing originals with a byte progress bar, verifies each file (SHA-256), then adds bins and clips to Resolve. The status line shows the current file and operation (copying, verifying, importing) and the final result. Errors and warnings are written to the log.
- **Cancel** is available before the Resolve step. It stops between files. Verified files and `import_manifest.json` are kept, so the next run resumes without copying them again.
- The last project, destination, API URL, and NAS mapping are saved to `resolve_import.local.json` (Git-ignored). Empty fields are not saved.

The GUI uses the same preflight, copy, manifest, and Resolve code as the command line. Resolve calls run on a worker thread so the window stays responsive. The CLI (`python -m resolve_import <project_id> ...`) is unchanged.

## Resolve menu entry (Workspace → Scripts → MainBrain)

Adds **Workspace → Scripts → MainBrain → Import VRBE Project** in DaVinci Resolve. It opens the same GUI as `python -m resolve_import`, in a separate process with no console window.

Requirements: the MainBrain checkout at `C:\Dev\MainBrain`, with a virtual environment created in its root (`py -3.14 -m venv .venv`). The importer itself needs no pip packages, but the launcher uses `.venv\Scripts\pythonw.exe`.

Install (from `C:\Dev\MainBrain\apps\video_pipeline`). It writes one generated script to `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility\MainBrain\Import VRBE Project.py`:

```powershell
py -3 -m resolve_import.install_resolve_menu install
```

Restart DaVinci Resolve afterwards, because Resolve scans the Scripts menu at startup. Re-run the install after moving the MainBrain folder or recreating `.venv`. Installing again is safe; it replaces the generated script.

Uninstall. It removes only the generated script, and the `MainBrain` folder if that is left empty:

```powershell
py -3 -m resolve_import.install_resolve_menu uninstall
```

If the venv or repo is missing, the installer prints what to create and writes nothing. If the launcher runs and the venv or repo is missing, it shows a message box instead. A file already at that path that the installer did not create is never overwritten or removed.

Keyboard shortcut: not verified for this Resolve version. Try Keyboard Customization (`Ctrl+Alt+K` on Windows), search for "Import VRBE Project", and assign a key if it appears. If it does not, use the menu entry.

The launcher does not replace the Resolve scripting setup in step 3. The importer still needs external scripting set to `Local` and a project open for the Resolve step.

## Usage

```
python -m resolve_import <project_id> [--api-url URL] [--dest FOLDER]
                         [--preflight-only] [--copy-only] [--yes]
```

| Flag | Meaning |
| --- | --- |
| `project_id` | VRBE project id. |
| `--api-url` | VRBE API base URL for this run only. |
| `--dest` | Local root folder for this run only. |
| `--preflight-only` | Print the report and stop. Nothing is written. |
| `--copy-only` | Copy media and record it in the manifest, but do not touch Resolve. |
| `--yes` | Skip the confirmation prompt. |

On the first run the importer asks for the API URL and local root and saves them to `resolve_import.local.json` next to the package. That file is Git-ignored. Delete it to be asked again.

The preflight report shows scenes, clip selections, unique source files, total original size, already-downloaded size, required transfer, destination, free space, and how many clips will be added to Resolve. The importer asks for confirmation before copying.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success (or preflight-only). |
| 1 | Cancelled at the confirmation prompt. |
| 2 | Setup or API error. |
| 3 | Not enough free space. Nothing was copied. |
| 4 | Copy or verification failed. Verified files are recorded; rerun to resume. |
| 5 | Resolve step failed. Copied media is kept; fix the problem and rerun. |

## Layout and idempotency

Each VRBE project gets a stable folder: `<local root>/VRBE-<project_id>/`.

- `media/` holds the copied originals. Files are named `<sha256[:16]>_<original filename>`, so duplicate basenames from different cameras cannot collide.
- `import_manifest.json` records the Resolve project name, each copied source (video id, sha256, size, NAS path), and each clip selection already added to Resolve.

Rules:

- A source counts as downloaded only if the manifest lists it **and** the local file size matches. A file with no manifest entry is copied again.
- Each copy goes to `.partial`, is size-checked, then read back and hashed against the database sha256 before it is renamed into place. A failed copy leaves no partial file.
- Clip selections recorded in the manifest are never added again. Repeat runs add only missing bins and clips.
- Resolve project name is `"<title> [VRBE <id>]"`. The importer finds an existing Resolve project by the `[VRBE <id>]` tag, not by exact name. Renaming the project in Resolve (keeping the tag) does not create a second one. Two projects with the same tag stop the import with exit 5. Projects without the tag are never touched.
- Keep `import_manifest.json` with the project folder. Without it, repeated runs can add duplicate subclips.

Clips removed from VRBE are reported as notes and left untouched in Resolve. The importer never deletes clips, bins, timelines, or folders. It never calls `DeleteClips`, `DeleteTimelines`, `DeleteFolders`, `ImportProject`, or `RestoreProject`.

If the tagged project is not open, the importer calls `LoadProject`, which switches the open Resolve project. Check the project name in Resolve before editing.

Clips the user deletes inside Resolve are not re-added, because the manifest records them as imported. This is accepted for V1.

## Timestamps

Clip ranges are used exactly as VRBE stores them. Attached search-hit clips use the user-chosen `start_seconds`/`end_seconds`. Full-video B-roll clips use 0 to the video's duration. Still images have no range and are imported whole. The importer does not change the ranges.

## NAS paths

The API returns server paths such as `/mnt/nas/media/<rest>`. The importer maps them to Windows UNC paths: `\\mdv_data\media\media\<rest>` by default (the NAS hostname verified on the laptop). If the share is mounted differently, set these keys in `resolve_import.local.json`:

```json
{
  "nas_server_prefix": "/mnt/nas",
  "nas_windows_root": "\\\\mdv_data\\media"
}
```

The NAS share must be readable from the laptop with the user's Windows credentials. No credentials are stored by the importer.

## Resolve behaviour

Object ownership follows the Resolve scripting reference:

- `resolve.GetMediaStorage()` returns MediaStorage. `MediaStorage.AddItemListToMediaPool` adds video clip selections with `startFrame` / `endFrame`.
- `project.GetMediaPool()` returns MediaPool. It creates scene bins, sets the current bin, and runs `ImportMedia` for still images.

These still need checking on the laptop:

- Whether `endFrame` is inclusive, and whether the full master is also placed in the current bin.
- `MediaPoolItem.SetClipProperty("Clip Name", ...)` on subclips.
- Image clips: whether the returned item lands in the scene bin (a warning is printed if it does not). VRBE's image duration is not carried over; Resolve uses its own still duration.

Resolve scripting errors stop the run with exit code 5. Copied media and `import_manifest.json` are kept, and each clip selection is saved as soon as Resolve returns it. Fix the problem and rerun the same command. The rerun reuses the tagged project and existing bins, and skips clip selections already in the manifest.

## Tests

From `apps/video_pipeline`:

```
python -m pytest test_resolve_import.py -q
```

The tests use a fake Resolve object and temporary folders. They do not need a NAS or a running Resolve. They do not open the GUI, so they run on machines without Tkinter.
