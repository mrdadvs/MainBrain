"""Tests for the DaVinci Resolve importer: plan building, manifest state, copy verification and Resolve flow.

Resolve itself is replaced by a small fake that records what would be added to the Media Pool.
"""

import hashlib
import itertools
import subprocess
import sys
import time
from dataclasses import replace

import pytest

from resolve_import.__main__ import wants_gui
from resolve_import.config import get_or_prompt, load_config, remembered_settings, save_config, update_config
from resolve_import.install_resolve_menu import LAUNCHER_TEMPLATE, InstallError, install, uninstall
from resolve_import.manifest import is_downloaded, load_manifest
from resolve_import.plan import build_plan, build_preflight, nas_windows_path, resolve_project_name
from resolve_import.resolve_build import ResolveImportError, import_plan_into_resolve
from resolve_import.transfer import TransferError, copy_verified
from resolve_import.workflow import Status, copy_missing, preview_still_valid, prepare_from_payload, run_import

PREFIX = "/mnt/nas"
WINDOWS_ROOT = r"\\192.168.1.3\media"


def _raw_payload():
    """Two scenes; scene 1 and scene 2 both use video 1, and scene 2 also has an image."""
    return {
        "project": {"id": 3, "title": "Demo", "description": ""},
        "sources": [
            {"video_id": 1, "media_type": "video", "filename": "GX010001.MP4", "size_bytes": 100,
             "sha256": "a" * 64, "fps": 25.0, "nas_path": "/mnt/nas/media/a/GX010001.MP4"},
            {"video_id": 2, "media_type": "image", "filename": "still.jpg", "size_bytes": 10,
             "sha256": "b" * 64, "fps": None, "nas_path": "/mnt/nas/media/still.jpg"},
        ],
        "scenes": [
            {"id": 1, "title": "Opening", "clips": [
                {"id": 10, "video_id": 1, "start_seconds": 1.03, "end_seconds": 2.52},
            ]},
            {"id": 2, "title": "Ending", "clips": [
                {"id": 11, "video_id": 1, "start_seconds": 4.0, "end_seconds": 6.0},
                {"id": 12, "video_id": 2, "start_seconds": None, "end_seconds": None},
            ]},
        ],
    }


def _plan(raw=None):
    return build_plan(raw or _raw_payload(), server_prefix=PREFIX, windows_root=WINDOWS_ROOT)


def test_build_plan_dedupes_sources_and_converts_frames():
    raw = _raw_payload()
    raw["sources"].append({"video_id": 3, "media_type": "video", "filename": "notes.gif", "size_bytes": 5,
                           "sha256": "c" * 64, "fps": 25.0, "nas_path": "/mnt/nas/media/notes.gif"})
    raw["scenes"][1]["clips"].append({"id": 13, "video_id": 3, "start_seconds": 0.0, "end_seconds": 1.0})

    plan = _plan(raw)

    assert [len(scene.clips) for scene in plan.scenes] == [1, 2]
    assert sorted(plan.sources) == [1, 2]  # video 1 is referenced twice but listed once
    first, second, image = plan.scenes[0].clips[0], plan.scenes[1].clips[0], plan.scenes[1].clips[1]
    assert (first.start_frame, first.end_frame) == (26, 63)  # 1.03 s and 2.52 s at 25 fps, rounded
    assert (second.start_frame, second.end_frame) == (100, 150)
    assert image.start_frame is None and image.end_frame is None
    assert plan.sources[1].nas_windows_path == r"\\192.168.1.3\media\media\a\GX010001.MP4"
    assert any("notes.gif" in warning for warning in plan.warnings)


def test_nas_path_outside_mount_is_rejected():
    with pytest.raises(ValueError):
        nas_windows_path("/mnt/other/clip.mp4", PREFIX, WINDOWS_ROOT)


def test_preflight_counts_only_files_recorded_in_manifest(tmp_path):
    plan = _plan()
    media = tmp_path / "media"
    media.mkdir()
    name = plan.sources[1].local_name
    (media / name).write_bytes(b"x" * 100)
    manifest = {"sources": {}, "clips": {}}
    assert not is_downloaded(media, plan.sources[1], manifest)  # present on disk but never recorded

    manifest["sources"][name] = {}
    already = {src.local_name for src in plan.sources.values() if is_downloaded(media, src, manifest)}
    preflight = build_preflight(plan, media, already, free_bytes=10**9)

    assert (preflight.unique_source_count, preflight.clip_count) == (2, 3)
    assert (preflight.total_bytes, preflight.already_local_bytes, preflight.transfer_bytes) == (110, 100, 10)


def test_copy_verified_publishes_only_matching_hash(tmp_path):
    source = tmp_path / "src.mp4"
    source.write_bytes(b"abc")
    target = tmp_path / "dest" / "file.mp4"

    with pytest.raises(TransferError):
        copy_verified(source, target, size_bytes=3, sha256="0" * 64)
    assert not target.exists()
    assert not target.with_name("file.mp4.partial").exists()

    copy_verified(source, target, size_bytes=3, sha256=hashlib.sha256(b"abc").hexdigest())
    assert target.read_bytes() == b"abc"


def test_get_or_prompt_asks_once_and_remembers(tmp_path):
    path = tmp_path / "config.json"
    answers = iter(["http://192.168.1.10:8502"])

    first = get_or_prompt({}, "api_url", "URL: ", ask=lambda _: next(answers), path=path)
    second = get_or_prompt(load_config(path), "api_url", "URL: ", ask=lambda _: pytest.fail("asked again"), path=path)

    assert first == second == "http://192.168.1.10:8502"


class FakeItem:
    _ids = itertools.count(1)

    def __init__(self, media, **frames):
        self.media = media
        self.frames = frames
        self.name = None
        self.uid = f"item-{next(self._ids)}"

    def GetUniqueId(self):
        return self.uid

    def SetClipProperty(self, key, value):
        if key != "Clip Name":
            return False
        self.name = value
        return True

    def GetClipProperty(self, key):
        return self.name if key == "Clip Name" else None


class FakeFolder:
    def __init__(self, name):
        self.name = name
        self.subfolders = []
        self.clips = []

    def GetName(self):
        return self.name

    def GetSubFolderList(self):
        return list(self.subfolders)

    def GetClipList(self):
        return list(self.clips)


class FakeMediaPool:
    """MediaPool owns bins, the current folder and ImportMedia (stills), as in Resolve."""

    def __init__(self):
        self.root = FakeFolder("Master")
        self.current = self.root

    def GetRootFolder(self):
        return self.root

    def AddSubFolder(self, parent, name):
        folder = FakeFolder(name)
        parent.subfolders.append(folder)
        return folder

    def SetCurrentFolder(self, folder):
        self.current = folder
        return True

    def ImportMedia(self, paths):
        items = [FakeItem(path) for path in paths]
        self.current.clips.extend(items)
        return items


class FakeMediaStorage:
    """MediaStorage owns AddItemListToMediaPool (ranged clips). It places items into the open project's current bin."""

    def __init__(self, manager):
        self.manager = manager

    def AddItemListToMediaPool(self, infos):
        pool = self.manager.GetCurrentProject().GetMediaPool()
        items = [FakeItem(i["media"], start=i["startFrame"], end=i["endFrame"]) for i in infos]
        pool.current.clips.extend(items)
        return items


class FakeProject:
    def __init__(self):
        self.pool = FakeMediaPool()

    def GetMediaPool(self):
        return self.pool


class FakeProjectManager:
    def __init__(self):
        self.projects = {}
        self.opened = None

    def GetProjectListInCurrentFolder(self):
        return list(self.projects)

    def LoadProject(self, name):
        self.opened = self.projects.get(name)
        return self.opened

    def CreateProject(self, name):
        self.projects[name] = FakeProject()
        self.opened = self.projects[name]
        return self.opened

    def GetCurrentProject(self):
        return self.opened


class FakeResolve:
    def __init__(self):
        self.manager = FakeProjectManager()

    def GetProjectManager(self):
        return self.manager

    def GetMediaStorage(self):
        return FakeMediaStorage(self.manager)


def _new_manifest():
    return {"version": 1, "project_id": 3, "resolve_project": None, "sources": {}, "clips": {}}


def _write_media(plan, media_dir):
    media_dir.mkdir(parents=True, exist_ok=True)
    for src in plan.sources.values():
        (media_dir / src.local_name).write_bytes(b"x")


def test_repeat_import_adds_each_clip_selection_once(tmp_path):
    plan = _plan()
    media = tmp_path / "media"
    _write_media(plan, media)
    manifest = _new_manifest()
    resolve = FakeResolve()

    first = import_plan_into_resolve(resolve, plan, media, manifest, save=lambda: None)

    assert (first.bins_created, first.clips_added) == (2, 3)
    project = resolve.manager.projects[resolve_project_name(plan)]
    bins = {folder.name: folder for folder in project.pool.root.subfolders}
    assert [clip.name for clip in bins["01 Opening"].clips] == ["S01-C01 GX010001"]
    assert [(clip.frames["start"], clip.frames["end"]) for clip in bins["02 Ending"].clips[:1]] == [(100, 150)]

    second = import_plan_into_resolve(resolve, plan, media, manifest, save=lambda: None)

    assert (second.bins_created, second.clips_added) == (0, 0)
    assert len(resolve.manager.projects) == 1
    assert sum(len(folder.clips) for folder in project.pool.root.subfolders) == 3


def test_missing_media_stops_before_creating_resolve_project(tmp_path):
    plan = _plan()
    media = tmp_path / "media"
    media.mkdir()
    (media / plan.sources[1].local_name).write_bytes(b"x")  # the still image is not copied
    resolve = FakeResolve()

    with pytest.raises(ResolveImportError, match="Local media is missing"):
        import_plan_into_resolve(resolve, plan, media, _new_manifest(), save=lambda: None)

    assert resolve.manager.projects == {}


def test_renamed_tagged_project_is_reused_not_duplicated(tmp_path):
    plan = _plan()
    media = tmp_path / "media"
    _write_media(plan, media)
    resolve = FakeResolve()
    resolve.manager.projects["Renamed in Resolve [VRBE 3]"] = FakeProject()
    manifest = _new_manifest()

    import_plan_into_resolve(resolve, plan, media, manifest, save=lambda: None)

    assert list(resolve.manager.projects) == ["Renamed in Resolve [VRBE 3]"]
    assert manifest["resolve_project"] == "Renamed in Resolve [VRBE 3]"
    assert [folder.name for folder in resolve.manager.projects["Renamed in Resolve [VRBE 3]"].pool.root.subfolders] == [
        "01 Opening", "02 Ending",
    ]


def test_untagged_or_similar_id_projects_are_left_alone(tmp_path):
    plan = _plan()
    media = tmp_path / "media"
    _write_media(plan, media)
    resolve = FakeResolve()
    resolve.manager.projects["Demo"] = FakeProject()
    resolve.manager.projects["Demo [VRBE 30]"] = FakeProject()

    import_plan_into_resolve(resolve, plan, media, _new_manifest(), save=lambda: None)

    assert resolve.manager.projects["Demo"].pool.root.subfolders == []
    assert resolve.manager.projects["Demo [VRBE 30]"].pool.root.subfolders == []
    assert "Demo [VRBE 3]" in resolve.manager.projects


def test_two_projects_with_the_same_tag_stop_before_import(tmp_path):
    plan = _plan()
    media = tmp_path / "media"
    _write_media(plan, media)
    resolve = FakeResolve()
    resolve.manager.projects["Demo [VRBE 3]"] = FakeProject()
    resolve.manager.projects["Demo copy [VRBE 3]"] = FakeProject()

    with pytest.raises(ResolveImportError, match="More than one Resolve project is tagged"):
        import_plan_into_resolve(resolve, plan, media, _new_manifest(), save=lambda: None)

    assert resolve.manager.projects["Demo [VRBE 3]"].pool.root.subfolders == []


def test_still_image_is_imported_whole_into_its_scene_bin(tmp_path):
    plan = _plan()
    media = tmp_path / "media"
    _write_media(plan, media)
    resolve = FakeResolve()

    result = import_plan_into_resolve(resolve, plan, media, _new_manifest(), save=lambda: None)

    project = resolve.manager.projects[resolve_project_name(plan)]
    ending = next(folder for folder in project.pool.root.subfolders if folder.name == "02 Ending")
    still = next(clip for clip in ending.clips if clip.media == str(media / plan.sources[2].local_name))
    assert still.frames == {}  # ImportMedia path: no start/end range
    assert still.name == plan.scenes[1].clips[1].name
    assert result.warnings == []


def test_rename_is_verified_by_readback_not_by_return_value(tmp_path, monkeypatch):
    plan = _plan()
    media = tmp_path / "media"
    _write_media(plan, media)

    def applies_name_but_returns_none(self, key, value):
        self.name = value

    monkeypatch.setattr(FakeItem, "SetClipProperty", applies_name_but_returns_none)
    result = import_plan_into_resolve(FakeResolve(), plan, media, _new_manifest(), save=lambda: None)
    assert result.warnings == []

    monkeypatch.setattr(FakeItem, "SetClipProperty", lambda self, key, value: True)
    result = import_plan_into_resolve(FakeResolve(), plan, media, _new_manifest(), save=lambda: None)
    assert len([w for w in result.warnings if "Could not rename" in w]) == result.clips_added == 3


def test_scripting_error_is_reported_and_rerun_resumes_without_duplicates(tmp_path, monkeypatch):
    plan = _plan()
    media = tmp_path / "media"
    _write_media(plan, media)
    resolve = FakeResolve()
    manifest = _new_manifest()
    original = FakeMediaStorage.AddItemListToMediaPool
    calls = []

    def flaky(self, infos):
        calls.append(infos)
        if len(calls) == 2:
            raise RuntimeError("Resolve busy")
        return original(self, infos)

    monkeypatch.setattr(FakeMediaStorage, "AddItemListToMediaPool", flaky)
    with pytest.raises(ResolveImportError, match="Resolve scripting error: Resolve busy"):
        import_plan_into_resolve(resolve, plan, media, manifest, save=lambda: None)
    assert len(manifest["clips"]) == 1  # the first selection was recorded before the failure

    monkeypatch.setattr(FakeMediaStorage, "AddItemListToMediaPool", original)
    second = import_plan_into_resolve(resolve, plan, media, manifest, save=lambda: None)

    assert (second.bins_created, second.clips_added) == (0, 2)
    assert len(resolve.manager.projects) == 1
    project = resolve.manager.projects[resolve_project_name(plan)]
    assert sum(len(folder.clips) for folder in project.pool.root.subfolders) == 3


def test_update_config_merges_and_empty_window_settings_are_not_saved(tmp_path):
    path = tmp_path / "config.json"
    save_config({"nas_server_prefix": "/mnt/nas"}, path)

    update_config({"api_url": "http://192.168.1.50:8502"}, path)
    settings = remembered_settings("http://192.168.1.50:8502", "", None, "/mnt/nas", r"\\mdv_data\media")

    assert load_config(path) == {"nas_server_prefix": "/mnt/nas", "api_url": "http://192.168.1.50:8502"}
    assert settings == {
        "api_url": "http://192.168.1.50:8502",
        "nas_server_prefix": "/mnt/nas",
        "nas_windows_root": r"\\mdv_data\media",
    }


def test_no_arguments_opens_the_window_and_options_keep_the_cli():
    assert wants_gui([])
    assert not wants_gui(["3", "--preflight-only"])


def _local_payload(nas_dir):
    """Raw payload whose original files exist on disk, so copying and hash checks really run."""
    raw = _raw_payload()
    nas_dir.mkdir()
    for src in raw["sources"]:
        data = src["filename"].encode() * 40
        (nas_dir / src["filename"]).write_bytes(data)
        src["size_bytes"] = len(data)
        src["sha256"] = hashlib.sha256(data).hexdigest()
    return raw


def _prepare_local(raw, nas_dir, local_root):
    """Prepare from the payload, pointing each NAS path at its local stand-in file."""
    prepared = prepare_from_payload(raw, local_root, nas_server_prefix=PREFIX, nas_windows_root=WINDOWS_ROOT)
    prepared.missing = [replace(src, nas_windows_path=str(nas_dir / src.filename)) for src in prepared.missing]
    return prepared


def test_copy_reports_verify_then_copied_and_rerun_transfers_nothing(tmp_path):
    nas, local = tmp_path / "nas", tmp_path / "local"
    raw = _local_payload(nas)
    prepared = _prepare_local(raw, nas, local)
    assert (prepared.preflight.transfer_count, prepared.preflight.already_local_count) == (2, 0)
    assert len(prepared.pending) == 3 and not prepared.resolve_project_recorded

    events = []
    assert copy_missing(prepared, progress=events.append)

    assert [e.phase for e in events if e.phase != "copying"] == ["verifying", "copied", "verifying", "copied"]
    assert events[-1].bytes_done == events[-1].bytes_total == prepared.preflight.transfer_bytes

    rerun = _prepare_local(raw, nas, local)
    assert (rerun.preflight.transfer_count, rerun.preflight.transfer_bytes) == (0, 0)
    assert rerun.preflight.already_local_count == 2 and rerun.missing == []


def test_cancel_between_files_keeps_verified_file_and_resumes(tmp_path):
    nas, local = tmp_path / "nas", tmp_path / "local"
    raw = _local_payload(nas)
    prepared = _prepare_local(raw, nas, local)
    copied = []

    def on_progress(event):
        if event.phase == "copied":
            copied.append(event.filename)

    outcome = run_import(prepared, progress=on_progress, cancelled=lambda: bool(copied), copy_only=True)

    assert outcome.status is Status.CANCELLED
    assert len(copied) == 1
    assert len(load_manifest(prepared.project_dir, 3)["sources"]) == 1
    rerun = _prepare_local(raw, nas, local)
    assert (rerun.preflight.transfer_count, rerun.preflight.already_local_count) == (1, 1)


def test_insufficient_space_stops_before_any_copy(tmp_path):
    nas = tmp_path / "nas"
    prepared = _prepare_local(_local_payload(nas), nas, tmp_path / "local")
    prepared.preflight = replace(prepared.preflight, free_bytes=0)

    outcome = run_import(prepared, copy_only=True)

    assert outcome.status is Status.NO_SPACE
    assert not prepared.media_dir.exists()


def test_copy_only_records_media_and_skips_resolve(tmp_path):
    nas = tmp_path / "nas"
    prepared = _prepare_local(_local_payload(nas), nas, tmp_path / "local")

    outcome = run_import(prepared, copy_only=True)

    assert (outcome.status, outcome.result) == (Status.OK, None)
    assert set(load_manifest(prepared.project_dir, 3)["sources"]) == {src.local_name for src in prepared.plan.sources.values()}


def test_preview_is_stale_when_transfer_or_clip_selection_changes(tmp_path):
    nas = tmp_path / "nas"
    shown = _prepare_local(_local_payload(nas), nas, tmp_path / "local")

    assert preview_still_valid(shown, replace(shown))
    assert not preview_still_valid(shown, replace(shown, pending=shown.pending[:-1]))
    assert not preview_still_valid(shown, replace(shown, missing=shown.missing[:1]))


def _fake_repo(tmp_path, with_pythonw=True, record_to=None):
    """A MainBrain-shaped folder. The fake pythonw is a POSIX script that records its cwd and argv."""
    root = tmp_path / "MainBrain"
    (root / "apps" / "video_pipeline" / "resolve_import").mkdir(parents=True)
    if with_pythonw:
        pythonw = root / ".venv" / "Scripts" / "pythonw.exe"
        pythonw.parent.mkdir(parents=True)
        pythonw.write_text(f'#!/bin/sh\nprintf "%s\\n" "$(pwd -P)" "$@" > "{record_to}"\n', encoding="utf-8")
        pythonw.chmod(0o755)
    return root


def test_menu_install_writes_launcher_for_repo_and_uninstall_removes_only_it(tmp_path):
    root = _fake_repo(tmp_path)
    scripts = tmp_path / "Utility"

    target = install(root, scripts)
    assert target == scripts / "MainBrain" / "Import VRBE Project.py"
    assert f"REPO_ROOT = {str(root)!r}" in target.read_text(encoding="utf-8")
    install(root, scripts)

    assert uninstall(scripts).startswith("Removed")
    assert not target.parent.exists()
    assert uninstall(scripts).startswith("Nothing to remove")


def test_menu_install_refuses_to_touch_a_foreign_script(tmp_path):
    root = _fake_repo(tmp_path)
    scripts = tmp_path / "Utility"
    foreign = scripts / "MainBrain" / "Import VRBE Project.py"
    foreign.parent.mkdir(parents=True)
    foreign.write_text("print('mine')\n", encoding="utf-8")

    with pytest.raises(InstallError, match="not created by this installer"):
        install(root, scripts)
    with pytest.raises(InstallError, match="not removed"):
        uninstall(scripts)
    assert foreign.read_text(encoding="utf-8") == "print('mine')\n"


def test_menu_install_explains_missing_virtualenv(tmp_path):
    root = _fake_repo(tmp_path, with_pythonw=False)
    with pytest.raises(InstallError, match=r"py -3\.14 -m venv \.venv"):
        install(root, tmp_path / "Utility")


@pytest.mark.skipif(sys.platform == "win32", reason="the fake pythonw is a POSIX shell script")
def test_generated_launcher_starts_pythonw_from_video_pipeline(tmp_path):
    record = tmp_path / "launched.txt"
    root = _fake_repo(tmp_path, record_to=record)
    target = install(root, tmp_path / "Utility")

    result = subprocess.run([sys.executable, str(target)], capture_output=True, text=True, timeout=30)

    assert result.returncode == 0 and result.stderr == ""
    deadline = time.monotonic() + 10
    while not record.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert record.read_text(encoding="utf-8").splitlines() == [
        str((root / "apps" / "video_pipeline").resolve()),
        "-m",
        "resolve_import",
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="on Windows the launcher shows a message box instead")
def test_generated_launcher_reports_missing_virtualenv(tmp_path):
    root = _fake_repo(tmp_path, with_pythonw=False)
    target = tmp_path / "Utility" / "MainBrain" / "Import VRBE Project.py"
    target.parent.mkdir(parents=True)
    target.write_text(LAUNCHER_TEMPLATE.replace("__REPO_ROOT__", repr(str(root))), encoding="utf-8")

    result = subprocess.run([sys.executable, str(target)], capture_output=True, text=True, timeout=30)

    assert result.returncode == 0
    assert "MainBrain Python environment was not found" in result.stderr
