const { useCallback, useEffect, useMemo, useRef, useState } = React;
const createRoot = ReactDOM.createRoot;

const PAGE_SIZE = 24;

function fmtIsoShort(value) {
  if (!value) return "—";
  try {
    return new Date(value).toLocaleDateString();
  } catch {
    return "—";
  }
}

function fmtSeconds(seconds) {
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) {
    return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }
  return `${m}:${String(s).padStart(2, "0")}`;
}

// Centisecond precision so that clip boundaries are readable (e.g. 0:24.39).
function fmtTimecode(seconds) {
  const cs = Math.round(Math.max(0, Number(seconds) || 0) * 100);
  const h = Math.floor(cs / 360000);
  const m = Math.floor((cs % 360000) / 6000);
  const ss = `${String(Math.floor((cs % 6000) / 100)).padStart(2, "0")}.${String(cs % 100).padStart(2, "0")}`;
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}

function VideoCard({ item, isActive, isSelected, onSelect, onActivate, onDeactivate }) {
  const videoRef = useRef(null);

  useEffect(() => {
    const video = videoRef.current;
    if (!video || !isActive) return;
    const seekTarget = item.clip_start_s || 0;
    const handleLoaded = () => {
      video.currentTime = Math.max(0, seekTarget);
      video.play().catch(() => {});
    };
    video.addEventListener("loadedmetadata", handleLoaded);
    return () => video.removeEventListener("loadedmetadata", handleLoaded);
  }, [isActive, item.clip_start_s]);

  const clipLabel = `${fmtSeconds(item.clip_start_s)} → ${fmtSeconds(item.clip_end_s)}`;

  return (
    React.createElement("article", {
        className: `card ${isSelected ? "selected" : ""}`,
        onClick: () => onSelect(item.video_id),
      },
      isActive && item.proxy_ready
        ? React.createElement("video", {
            className: "inline-player",
            ref: videoRef,
            controls: true,
            preload: "metadata",
            src: item.proxy_url,
            onPause: () => {},
          })
        : React.createElement(
            "button",
            {
              className: "thumb-btn",
              type: "button",
              onClick: () => (isActive ? onDeactivate() : onActivate(item.video_id)),
              disabled: !item.proxy_ready,
              title: item.proxy_ready ? "Play clip inline" : "Proxy pending",
            },
            item.thumbnail_url
              ? React.createElement("img", { className: "thumb-img", src: item.thumbnail_url, alt: item.filename, loading: "lazy" })
              : React.createElement("div", { className: "thumb-placeholder" }, "No thumbnail")
          ),
      React.createElement("div", { className: "card-body" },
        React.createElement("div", { className: "filename", title: item.filename }, item.filename),
        React.createElement("div", { className: "meta" }, `Clip ${clipLabel} • Recorded ${fmtIsoShort(item.recorded_at)} • Uploaded ${fmtIsoShort(item.uploaded_at)}`),
        !item.proxy_ready && React.createElement("div", { className: "meta warn" }, "Proxy pending"),
        React.createElement("div", { className: "snippet" }, item.transcript_match || "No transcript available.")
      )
    )
  );
}

const PROJECT_STORAGE_KEY = "vrbe.projectDesign.selectedProjectId";
const SCENE_SAVE_DEBOUNCE_MS = 700;
const SCENE_TEXT_FIELDS = ["title", "script_text", "notes"];

async function apiJson(url, options = {}) {
  const init = { ...options };
  if (options.body !== undefined) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(options.body);
  }
  const resp = await fetch(url, init);
  if (resp.status === 204) return null;
  const payload = await resp.json().catch(() => null);
  if (!resp.ok) {
    const detail = payload && payload.detail;
    throw new Error(typeof detail === "string" ? detail : `Request failed (${resp.status})`);
  }
  return payload;
}

function readStoredProjectId() {
  try {
    const value = Number(window.localStorage.getItem(PROJECT_STORAGE_KEY));
    return Number.isInteger(value) && value > 0 ? value : null;
  } catch {
    return null;
  }
}

function storeProjectId(id) {
  try {
    window.localStorage.setItem(PROJECT_STORAGE_KEY, String(id));
  } catch {
    // Storage may be unavailable (private mode); selection still works in-session.
  }
}

function saveStatusView(state) {
  if (state.pending > 0) return { text: "Saving…", cls: "save-status saving" };
  if (state.error) return { text: `Save failed: ${state.error}`, cls: "save-status error" };
  if (state.savedAt) return { text: "Saved", cls: "save-status saved" };
  return { text: "", cls: "save-status" };
}

function ClipThumb({ candidates, alt }) {
  const [failed, setFailed] = useState(() => new Set());
  const src = candidates.find((url) => url && !failed.has(url));
  if (!src) {
    return React.createElement("div", { className: "thumb-placeholder" }, "No thumbnail");
  }
  return React.createElement("img", {
    className: "thumb-img",
    src,
    alt,
    loading: "lazy",
    onError: () => setFailed((prev) => new Set(prev).add(src)),
  });
}

// Plays the proxy from start_s and pauses at end_s. Scrubbing past end_s turns the stop off;
// scrubbing back inside the clip turns it on again.
function ClipPlayer({ src, startS, endS, onClose }) {
  const videoRef = useRef(null);
  const stopAtEndRef = useRef(true);
  const [error, setError] = useState("");

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return undefined;
    const handleLoaded = () => {
      video.currentTime = Math.max(0, startS);
      video.play().catch(() => {});
    };
    const handleSeeked = () => {
      stopAtEndRef.current = video.currentTime < endS;
    };
    const handleTimeUpdate = () => {
      if (stopAtEndRef.current && video.currentTime >= endS) video.pause();
    };
    const handlePlay = () => {
      if (video.currentTime >= endS) stopAtEndRef.current = false;
    };
    video.addEventListener("loadedmetadata", handleLoaded);
    video.addEventListener("seeked", handleSeeked);
    video.addEventListener("timeupdate", handleTimeUpdate);
    video.addEventListener("play", handlePlay);
    return () => {
      video.removeEventListener("loadedmetadata", handleLoaded);
      video.removeEventListener("seeked", handleSeeked);
      video.removeEventListener("timeupdate", handleTimeUpdate);
      video.removeEventListener("play", handlePlay);
    };
  }, [startS, endS]);

  return React.createElement(
    "div",
    { className: "clip-preview" },
    error
      ? React.createElement("div", { className: "pd-message error" }, error)
      : React.createElement("video", {
          className: "clip-player",
          ref: videoRef,
          controls: true,
          preload: "metadata",
          src,
          onError: () => setError("Preview unavailable: the proxy could not be loaded."),
        }),
    React.createElement(
      "div",
      { className: "clip-preview-footer" },
      React.createElement("span", { className: "meta" }, `Preview ${fmtTimecode(startS)} → ${fmtTimecode(endS)}`),
      React.createElement("button", { className: "secondary", type: "button", onClick: onClose }, "Close preview")
    )
  );
}

function ClipItem({ clip, sceneId, detail, ui, bindDrag }) {
  const filename = clip.video_path ? clip.video_path.split(/[\\/]/).pop() : `Video ${clip.video_id}`;
  const drag = bindDrag("clip", clip.id, sceneId);
  const data = detail && detail.data;
  const proxyReady = Boolean(data && data.proxy_ready && data.proxy_url);
  const previewing = ui.preview !== null && ui.preview.clipId === clip.id;
  const confirming = ui.pendingRemoveClipId === clip.id;
  const duration = Math.max(0, clip.end_seconds - clip.start_seconds);
  const isARoll = clip.clip_type === "A-roll";

  let availability = null;
  if (!proxyReady) {
    if (!detail) availability = { text: "Loading video…", cls: "meta" };
    else if (detail.error) availability = { text: "Video details unavailable", cls: "meta error" };
    else availability = { text: "Proxy pending", cls: "meta warn" };
  }

  let previewTitle = "Preview clip";
  if (!proxyReady) previewTitle = availability.text;

  return React.createElement(
    "div",
    { className: `clip-item ${drag.markClass}`, ...drag.item },
    React.createElement(
      "div",
      { className: "clip-row" },
      React.createElement("span", { className: "drag-handle", ...drag.handle }, "⋮⋮"),
      React.createElement(
        "button",
        {
          className: "thumb-btn clip-thumb-btn",
          type: "button",
          disabled: !proxyReady,
          title: previewTitle,
          onClick: () => ui.onPreview(clip),
        },
        React.createElement(ClipThumb, {
          candidates: [clip.thumbnail_url, data && data.thumbnail_url],
          alt: filename,
        })
      ),
      React.createElement(
        "div",
        { className: "clip-info" },
        React.createElement("div", { className: "filename", title: filename }, filename),
        React.createElement(
          "div",
          { className: "meta" },
          `${fmtTimecode(clip.start_seconds)} → ${fmtTimecode(clip.end_seconds)} • ${duration.toFixed(2)} s`
        ),
        React.createElement(
          "span",
          { className: `clip-type ${isARoll ? "a-roll" : "b-roll"}` },
          isARoll ? "A-roll" : "B-roll"
        ),
        clip.note ? React.createElement("div", { className: "clip-note" }, clip.note) : null,
        availability ? React.createElement("div", { className: availability.cls }, availability.text) : null
      ),
      React.createElement("button", {
        className: "clip-remove",
        type: "button",
        title: "Remove clip from scene",
        "aria-label": `Remove clip ${filename} from scene`,
        disabled: ui.busy,
        onClick: () => ui.onRequestRemove(clip),
      }, "-")
    ),
    confirming
      ? React.createElement(
          "div",
          { className: "pd-inline-form clip-confirm" },
          React.createElement("span", { className: "pd-message" }, "Remove this clip from the scene? The video and its media are not deleted."),
          React.createElement("button", { className: "danger", type: "button", onClick: () => ui.onConfirmRemove(clip), disabled: ui.busy }, "Remove clip"),
          React.createElement("button", { className: "secondary", type: "button", onClick: ui.onCancelRemove, disabled: ui.busy }, "Cancel")
        )
      : null,
    previewing && proxyReady
      ? React.createElement(ClipPlayer, {
          key: `${clip.id}-${ui.preview.nonce}`,
          src: data.proxy_url,
          startS: clip.start_seconds,
          endS: clip.end_seconds,
          onClose: ui.onClosePreview,
        })
      : null
  );
}

function SceneTab({ scene, index, active, bindDrag, onSelect }) {
  const ref = useRef(null);
  const label = (scene.title || "").trim() || `Scene ${index + 1}`;
  const drag = bindDrag("scene", scene.id, null, "x");

  useEffect(() => {
    if (active && ref.current) ref.current.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [active]);

  return React.createElement(
    "div",
    {
      ref,
      role: "tab",
      "aria-selected": active,
      tabIndex: active ? 0 : -1,
      title: label,
      className: `scene-tab${active ? " active" : ""}${drag.markClass ? ` ${drag.markClass}` : ""}`,
      draggable: true,
      onClick: () => onSelect(scene.id),
      onKeyDown: (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect(scene.id);
        }
      },
      onDragStart: drag.handle.onDragStart,
      onDragEnd: drag.handle.onDragEnd,
      ...drag.item,
    },
    React.createElement("span", { className: "scene-tab-number" }, index + 1),
    React.createElement("span", { className: "scene-tab-title" }, label)
  );
}

function SceneCard({ scene, index, clipUi, bindDrag, onSceneChange, onSaveBegin, onSaveEnd, onDelete }) {
  const [draft, setDraft] = useState(() => ({
    title: scene.title || "",
    script_text: scene.script_text || "",
    notes: scene.notes || "",
  }));
  const draftRef = useRef(draft);
  const savedRef = useRef(draft);
  const timerRef = useRef(null);
  const chainRef = useRef(Promise.resolve());

  // Saves run one at a time per scene and always send the latest draft.
  const persist = () => {
    chainRef.current = chainRef.current.then(async () => {
      const current = draftRef.current;
      const saved = savedRef.current;
      if (SCENE_TEXT_FIELDS.every((field) => current[field] === saved[field])) return;
      onSaveBegin();
      let errorMessage = null;
      try {
        if (!current.title.trim()) throw new Error("Scene title cannot be empty");
        await apiJson(`/api/scenes/${scene.id}`, { method: "PATCH", body: current });
        savedRef.current = current;
      } catch (err) {
        errorMessage = err.message || "Save failed";
      } finally {
        onSaveEnd(errorMessage);
      }
    });
  };

  const scheduleSave = () => {
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      persist();
    }, SCENE_SAVE_DEBOUNCE_MS);
  };

  // Called on blur and on unmount. Also retries a failed save, since persist is a no-op when clean.
  const flush = () => {
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    persist();
  };

  useEffect(() => () => flush(), []);

  // The card can unmount when another tab is selected, so the project state must already hold the latest text.
  const updateField = (field, value) => {
    const next = { ...draftRef.current, [field]: value };
    draftRef.current = next;
    setDraft(next);
    onSceneChange(scene.id, { [field]: value });
    scheduleSave();
  };

  const handleDelete = async () => {
    flush();
    await chainRef.current;
    onDelete({
      id: scene.id,
      label: draftRef.current.title.trim() || `Scene ${index + 1}`,
      clipCount: scene.clips ? scene.clips.length : 0,
    });
  };

  const clipCount = scene.clips ? scene.clips.length : 0;

  return React.createElement(
    "article",
    { className: "scene-card" },
    React.createElement(
      "header",
      { className: "scene-card-header" },
      React.createElement("span", { className: "scene-number" }, `Scene ${index + 1}`),
      React.createElement("span", { className: "scene-clip-count" }, `${clipCount} clip${clipCount === 1 ? "" : "s"}`),
      React.createElement("button", { className: "danger", type: "button", onClick: handleDelete }, "Delete")
    ),
    React.createElement(
      "div",
      { className: "field" },
      React.createElement("label", null, "Title"),
      React.createElement("input", {
        type: "text",
        value: draft.title,
        onChange: (e) => updateField("title", e.target.value),
        onBlur: flush,
      })
    ),
    React.createElement(
      "div",
      { className: "field" },
      React.createElement("label", null, "Script"),
      React.createElement("textarea", {
        rows: 5,
        value: draft.script_text,
        onChange: (e) => updateField("script_text", e.target.value),
        onBlur: flush,
      })
    ),
    React.createElement(
      "div",
      { className: "field" },
      React.createElement("label", null, "Notes"),
      React.createElement("textarea", {
        rows: 3,
        value: draft.notes,
        onChange: (e) => updateField("notes", e.target.value),
        onBlur: flush,
      })
    ),
    React.createElement(
      "div",
      { className: "scene-clips" },
      React.createElement("div", { className: "scene-clips-title" }, "Clips"),
      clipCount === 0
        ? React.createElement("div", { className: "pd-message" }, "No clips assigned to this scene.")
        : React.createElement(
            "div",
            { className: "clip-list" },
            scene.clips.map((clip) => React.createElement(ClipItem, {
              key: clip.id,
              clip,
              sceneId: scene.id,
              detail: clipUi.details[clip.video_id],
              ui: clipUi,
              bindDrag,
            }))
          )
    )
  );
}

// Returns ids reordered so that fromId sits before or after targetId. Unknown ids are left unchanged.
function moveId(ids, fromId, targetId, before) {
  if (fromId === targetId || !ids.includes(fromId) || !ids.includes(targetId)) return ids;
  const rest = ids.filter((id) => id !== fromId);
  const insertAt = rest.indexOf(targetId) + (before ? 0 : 1);
  return [...rest.slice(0, insertAt), fromId, ...rest.slice(insertAt)];
}

function sameIds(a, b) {
  return a.length === b.length && a.every((id, i) => id === b[i]);
}

// Orders items by the position of their id in ids. Items not listed in ids go last.
function sortByIds(items, ids) {
  const rank = new Map(ids.map((id, i) => [id, i]));
  const rankOf = (item) => (rank.has(item.id) ? rank.get(item.id) : ids.length);
  return [...items].sort((a, b) => rankOf(a) - rankOf(b));
}

function withClipOrder(project, sceneId, ids) {
  return {
    ...project,
    scenes: project.scenes.map((scene) => (
      scene.id === sceneId ? { ...scene, clips: sortByIds(scene.clips || [], ids) } : scene
    )),
  };
}

function withoutClip(project, clipId) {
  return {
    ...project,
    scenes: project.scenes.map((scene) => ({
      ...scene,
      clips: (scene.clips || []).filter((clip) => clip.id !== clipId),
    })),
  };
}

// Keeps scene text typed this session. A fresh response may not include a save that is still in flight.
function withSceneEdits(project, edits) {
  return {
    ...project,
    scenes: project.scenes.map((scene) => (edits[scene.id] ? { ...scene, ...edits[scene.id] } : scene)),
  };
}

function ProjectDesign() {
  const [projects, setProjects] = useState([]);
  const [projectsLoading, setProjectsLoading] = useState(true);
  const [projectsError, setProjectsError] = useState("");
  const [selectedId, setSelectedId] = useState(null);
  const [project, setProject] = useState(null);
  const [projectLoading, setProjectLoading] = useState(false);
  const [projectError, setProjectError] = useState("");
  const [actionBusy, setActionBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const [newProjectOpen, setNewProjectOpen] = useState(false);
  const [newProjectTitle, setNewProjectTitle] = useState("");
  const [pendingDelete, setPendingDelete] = useState(null);
  const [saveState, setSaveState] = useState({ pending: 0, error: "", savedAt: null });
  const [videoDetails, setVideoDetails] = useState({});
  const [preview, setPreview] = useState(null);
  const [pendingRemoveClipId, setPendingRemoveClipId] = useState(null);
  const [activeSceneId, setActiveSceneId] = useState(null);
  const [dropMark, setDropMark] = useState(null);
  const dragRef = useRef(null);
  const reorderBusyRef = useRef(false);
  const sceneEditsRef = useRef({});
  const detailRequestsRef = useRef(new Set());
  const preferredIdRef = useRef(readStoredProjectId());
  const requestIdRef = useRef(0);

  const onSaveBegin = useCallback(() => {
    setSaveState((s) => ({ ...s, pending: s.pending + 1 }));
  }, []);

  const onSaveEnd = useCallback((message) => {
    setSaveState((s) => ({
      pending: Math.max(0, s.pending - 1),
      error: message || "",
      savedAt: message ? s.savedAt : Date.now(),
    }));
  }, []);

  const loadProjects = useCallback(async () => {
    setProjectsLoading(true);
    setProjectsError("");
    try {
      const list = await apiJson("/api/projects");
      setProjects(list);
      return list;
    } catch (err) {
      setProjectsError(err.message || "Could not load projects");
      return null;
    } finally {
      setProjectsLoading(false);
    }
  }, []);

  const loadProject = useCallback(async (id) => {
    const requestId = ++requestIdRef.current;
    setProjectLoading(true);
    setProjectError("");
    try {
      const detail = await apiJson(`/api/projects/${id}`);
      if (requestId === requestIdRef.current) setProject(withSceneEdits(detail, sceneEditsRef.current));
    } catch (err) {
      if (requestId === requestIdRef.current) {
        setProject(null);
        setProjectError(err.message || "Could not load project");
      }
    } finally {
      if (requestId === requestIdRef.current) setProjectLoading(false);
    }
  }, []);

  const onSceneChange = useCallback((sceneId, patch) => {
    sceneEditsRef.current[sceneId] = { ...(sceneEditsRef.current[sceneId] || {}), ...patch };
    setProject((p) => (p ? { ...p, scenes: p.scenes.map((s) => (s.id === sceneId ? { ...s, ...patch } : s)) } : p));
  }, []);

  const chooseProject = useCallback((id) => {
    preferredIdRef.current = id;
    setSelectedId(id);
    setProject(null);
    setActionError("");
    setPendingDelete(null);
    setPreview(null);
    setPendingRemoveClipId(null);
    setActiveSceneId(null);
    storeProjectId(id);
    loadProject(id);
  }, [loadProject]);

  // Each video's details are fetched once per page session. Failures are recorded and not retried.
  useEffect(() => {
    if (!project) return;
    project.scenes.forEach((scene) => (scene.clips || []).forEach((clip) => {
      const videoId = clip.video_id;
      if (detailRequestsRef.current.has(videoId)) return;
      detailRequestsRef.current.add(videoId);
      apiJson(`/api/videos/${videoId}`)
        .then((data) => setVideoDetails((m) => ({ ...m, [videoId]: { data } })))
        .catch((err) => setVideoDetails((m) => ({ ...m, [videoId]: { error: err.message || "Could not load video" } })));
    }));
  }, [project]);

  const initializeProjects = useCallback(() => {
    loadProjects().then((list) => {
      if (!list || list.length === 0) return;
      const preferred = list.find((p) => p.id === preferredIdRef.current);
      chooseProject((preferred || list[0]).id);
    });
  }, [loadProjects, chooseProject]);

  useEffect(() => {
    initializeProjects();
  }, [initializeProjects]);

  const openNewProject = () => {
    setActionError("");
    setNewProjectOpen(true);
  };

  const cancelNewProject = () => {
    setNewProjectOpen(false);
    setNewProjectTitle("");
    setActionError("");
  };

  const submitNewProject = async () => {
    const title = newProjectTitle.trim();
    if (!title) {
      setActionError("Project title is required");
      return;
    }
    setActionBusy(true);
    setActionError("");
    try {
      const created = await apiJson("/api/projects", { method: "POST", body: { title } });
      setNewProjectOpen(false);
      setNewProjectTitle("");
      await loadProjects();
      chooseProject(created.id);
    } catch (err) {
      setActionError(err.message || "Could not create project");
    } finally {
      setActionBusy(false);
    }
  };

  const handleAddScene = async () => {
    if (!project) return;
    const projectId = project.id;
    setActionBusy(true);
    setActionError("");
    try {
      const created = await apiJson(`/api/projects/${projectId}/scenes`, {
        method: "POST",
        body: { title: `Scene ${project.scenes.length + 1}`, script_text: "", notes: "" },
      });
      await loadProject(projectId);
      setActiveSceneId(created.id);
    } catch (err) {
      setActionError(err.message || "Could not add scene");
    } finally {
      setActionBusy(false);
    }
  };

  const selectScene = (sceneId) => {
    if (activeScene && activeScene.id === sceneId) return;
    setActiveSceneId(sceneId);
    setPreview(null);
    setPendingRemoveClipId(null);
    setPendingDelete(null);
  };

  const handleDeleteScene = ({ id, label, clipCount }) => {
    setActionError("");
    setPendingDelete({ id, label, clipCount });
  };

  const confirmDeleteScene = async () => {
    if (!project || !pendingDelete) return;
    const projectId = project.id;
    const { id } = pendingDelete;
    const index = project.scenes.findIndex((s) => s.id === id);
    const neighbor = project.scenes[index - 1] ?? project.scenes[index + 1] ?? null;
    setPendingDelete(null);
    setActionBusy(true);
    setActionError("");
    try {
      await apiJson(`/api/scenes/${id}`, { method: "DELETE" });
      await loadProject(projectId);
      if (activeSceneId === id) setActiveSceneId(neighbor ? neighbor.id : null);
    } catch (err) {
      setActionError(err.message || "Could not delete scene");
    } finally {
      setActionBusy(false);
    }
  };

  const pendingDeleteNote = pendingDelete
    ? pendingDelete.clipCount > 0
      ? ` Its ${pendingDelete.clipCount} clip assignment${pendingDelete.clipCount === 1 ? "" : "s"} will also be removed.`
      : ""
    : "";

  // Removes only the scene_clips association. The video and its media are untouched.
  const confirmRemoveClip = async (clip) => {
    if (!project) return;
    const projectId = project.id;
    setPendingRemoveClipId(null);
    setActionBusy(true);
    setActionError("");
    try {
      await apiJson(`/api/scene-clips/${clip.id}`, { method: "DELETE" });
      setProject((p) => (p && p.id === projectId ? withoutClip(p, clip.id) : p));
      setPreview((pv) => (pv && pv.clipId === clip.id ? null : pv));
    } catch (err) {
      setActionError(err.message || "Could not remove clip");
    } finally {
      setActionBusy(false);
    }
  };

  const clearDrag = () => {
    dragRef.current = null;
    setDropMark(null);
  };

  // Applies the new order at once, saves it, and restores previousIds if the save fails.
  const commitOrder = async (url, nextIds, previousIds, apply, failureMessage) => {
    if (reorderBusyRef.current) {
      setActionError("Wait for the previous reorder to finish saving");
      return;
    }
    reorderBusyRef.current = true;
    setActionError("");
    apply(nextIds);
    try {
      await apiJson(url, { method: "PUT", body: { ids: nextIds } });
    } catch (err) {
      apply(previousIds);
      setActionError(`${failureMessage}: ${err.message || "request failed"}`);
    } finally {
      reorderBusyRef.current = false;
    }
  };

  const dropOn = (kind, targetId, sceneId, before) => {
    const drag = dragRef.current;
    clearDrag();
    if (!project || !drag) return;
    const projectId = project.id;

    if (kind === "scene") {
      const currentIds = project.scenes.map((scene) => scene.id);
      const nextIds = moveId(currentIds, drag.id, targetId, before);
      if (sameIds(currentIds, nextIds)) return;
      commitOrder(
        `/api/projects/${projectId}/scenes/order`,
        nextIds,
        currentIds,
        (ids) => setProject((p) => (p && p.id === projectId ? { ...p, scenes: sortByIds(p.scenes, ids) } : p)),
        "Could not save scene order"
      );
      return;
    }

    const scene = project.scenes.find((s) => s.id === sceneId);
    if (!scene) return;
    const currentIds = (scene.clips || []).map((clip) => clip.id);
    const nextIds = moveId(currentIds, drag.id, targetId, before);
    if (sameIds(currentIds, nextIds)) return;
    commitOrder(
      `/api/scenes/${sceneId}/clips/order`,
      nextIds,
      currentIds,
      (ids) => setProject((p) => (p && p.id === projectId ? withClipOrder(p, sceneId, ids) : p)),
      "Could not save clip order"
    );
  };

  // Returns props for a draggable handle and the drop target around one scene or clip.
  // Scenes accept only scenes. Clips accept only clips from the same scene.
  // axis "x" is used for horizontal scene tabs. Otherwise the vertical midpoint decides before/after.
  const bindDrag = (kind, id, sceneId, axis = "y") => {
    const isMarked = dropMark !== null && dropMark.kind === kind && dropMark.id === id;
    const accepts = (drag) => Boolean(drag)
      && drag.kind === kind
      && drag.id !== id
      && (kind === "scene" || drag.sceneId === sceneId);
    const insertBefore = (e) => {
      const rect = e.currentTarget.getBoundingClientRect();
      return axis === "x"
        ? e.clientX < rect.left + rect.width / 2
        : e.clientY < rect.top + rect.height / 2;
    };
    const label = kind === "scene" ? "Drag to reorder scene" : "Drag to reorder clip";

    return {
      markClass: isMarked ? (dropMark.before ? "drop-before" : "drop-after") : "",
      handle: {
        draggable: true,
        title: label,
        "aria-label": label,
        onDragStart: (e) => {
          dragRef.current = { kind, id, sceneId };
          e.dataTransfer.effectAllowed = "move";
          e.dataTransfer.setData("text/plain", String(id));
          const card = e.currentTarget.closest(kind === "scene" ? ".scene-tab" : ".clip-item");
          if (card) {
            const rect = card.getBoundingClientRect();
            e.dataTransfer.setDragImage(card, e.clientX - rect.left, e.clientY - rect.top);
          }
        },
        onDragEnd: clearDrag,
      },
      item: {
        onDragOver: (e) => {
          if (!accepts(dragRef.current)) return;
          e.preventDefault();
          e.stopPropagation();
          e.dataTransfer.dropEffect = "move";
          const before = insertBefore(e);
          setDropMark((m) => (m && m.kind === kind && m.id === id && m.before === before ? m : { kind, id, before }));
        },
        onDrop: (e) => {
          if (!accepts(dragRef.current)) return;
          e.preventDefault();
          e.stopPropagation();
          dropOn(kind, id, sceneId, insertBefore(e));
        },
      },
    };
  };

  const clipUi = {
    details: videoDetails,
    preview,
    pendingRemoveClipId,
    busy: actionBusy,
    onPreview: (clip) => setPreview((p) => ({ clipId: clip.id, nonce: (p ? p.nonce : 0) + 1 })),
    onClosePreview: () => setPreview(null),
    onRequestRemove: (clip) => {
      setActionError("");
      setPendingRemoveClipId(clip.id);
    },
    onCancelRemove: () => setPendingRemoveClipId(null),
    onConfirmRemove: confirmRemoveClip,
  };

  const status = saveStatusView(saveState);
  const scenes = project ? project.scenes : [];
  const activeScene = scenes.find((s) => s.id === activeSceneId) || scenes[0] || null;

  let content;
  if (projectsError && projects.length === 0) {
    content = React.createElement(
      "div",
      { className: "pd-message error" },
      `Could not load projects: ${projectsError} `,
      React.createElement("button", { className: "secondary", type: "button", onClick: initializeProjects }, "Retry")
    );
  } else if (projectsLoading && projects.length === 0) {
    content = React.createElement("div", { className: "pd-message" }, "Loading projects…");
  } else if (projects.length === 0) {
    content = React.createElement("div", { className: "pd-message" }, "No projects yet. Click New Project to create one.");
  } else if (projectError) {
    content = React.createElement("div", { className: "pd-message error" }, `Could not load project: ${projectError}`);
  } else if (!project) {
    content = React.createElement("div", { className: "pd-message" }, "Loading project…");
  } else {
    const tabBar = React.createElement(
      "div",
      { className: "scene-tab-bar" },
      React.createElement(
        "div",
        { className: "scene-tabs", role: "tablist", "aria-label": "Scenes" },
        scenes.map((scene, index) => React.createElement(SceneTab, {
          key: scene.id,
          scene,
          index,
          active: activeScene !== null && scene.id === activeScene.id,
          bindDrag,
          onSelect: selectScene,
        }))
      ),
      React.createElement(
        "button",
        {
          className: "scene-tab-add",
          type: "button",
          onClick: handleAddScene,
          disabled: actionBusy || projectLoading,
          "aria-label": "Add scene",
          title: "Add scene",
        },
        "+"
      )
    );
    content = React.createElement(
      "div",
      { className: "scene-workspace" },
      tabBar,
      activeScene
        ? React.createElement(SceneCard, {
            key: activeScene.id,
            scene: activeScene,
            index: scenes.indexOf(activeScene),
            clipUi,
            bindDrag,
            onSceneChange,
            onSaveBegin,
            onSaveEnd,
            onDelete: handleDeleteScene,
          })
        : React.createElement("div", { className: "pd-message" }, "No scenes yet. Click + to add one.")
    );
  }

  return React.createElement(
    "section",
    { className: "project-design" },
    React.createElement(
      "div",
      { className: "pd-toolbar" },
      React.createElement(
        "div",
        { className: "field pd-project-field" },
        React.createElement("label", { htmlFor: "pd-project-select" }, "Project"),
        React.createElement(
          "select",
          {
            id: "pd-project-select",
            value: selectedId ?? "",
            disabled: actionBusy || projects.length === 0,
            onChange: (e) => chooseProject(Number(e.target.value)),
          },
          projects.length === 0
            ? React.createElement("option", { value: "" }, "No projects")
            : projects.map((p) => React.createElement(
                "option",
                { key: p.id, value: p.id },
                `${p.title} (${p.scene_count} scene${p.scene_count === 1 ? "" : "s"})`
              ))
        )
      ),
      React.createElement("button", { className: "primary", type: "button", onClick: openNewProject, disabled: actionBusy || newProjectOpen }, "New Project"),
      React.createElement("span", { className: status.cls, role: "status" }, status.text)
    ),
    newProjectOpen
      ? React.createElement(
          "div",
          { className: "pd-inline-form" },
          React.createElement(
            "div",
            { className: "field pd-project-field" },
            React.createElement("label", { htmlFor: "pd-new-project-title" }, "New project title"),
            React.createElement("input", {
              id: "pd-new-project-title",
              type: "text",
              value: newProjectTitle,
              autoFocus: true,
              disabled: actionBusy,
              onChange: (e) => setNewProjectTitle(e.target.value),
              onKeyDown: (e) => {
                if (e.key === "Enter") submitNewProject();
                if (e.key === "Escape") cancelNewProject();
              },
            })
          ),
          React.createElement("button", { className: "primary", type: "button", onClick: submitNewProject, disabled: actionBusy }, "Create"),
          React.createElement("button", { className: "secondary", type: "button", onClick: cancelNewProject, disabled: actionBusy }, "Cancel")
        )
      : null,
    actionError ? React.createElement("div", { className: "pd-message error" }, actionError) : null,
    pendingDelete
      ? React.createElement(
          "div",
          { className: "pd-inline-form" },
          React.createElement("span", { className: "pd-message" }, `Delete scene "${pendingDelete.label}"?${pendingDeleteNote} The source videos are not deleted.`),
          React.createElement("button", { className: "danger", type: "button", onClick: confirmDeleteScene, disabled: actionBusy }, "Delete scene"),
          React.createElement("button", { className: "secondary", type: "button", onClick: () => setPendingDelete(null), disabled: actionBusy }, "Cancel")
        )
      : null,
    project
      ? React.createElement(
          "div",
          { className: "pd-subheader" },
          React.createElement("h2", { className: "pd-project-title" }, project.title)
        )
      : null,
    content
  );
}

const DATE_PRESET_OPTIONS = [
  { value: "last_week", label: "Last week" },
  { value: "last_month", label: "Last month" },
  { value: "six_months", label: "6 months" },
  { value: "last_year", label: "Last year" },
  { value: "forever", label: "Forever" },
];

const CAMERA_OPTIONS = [
  { value: "all", label: "All" },
  { value: "drone", label: "Drone" },
  { value: "gopro", label: "GoPro" },
  { value: "sony", label: "Sony" },
  { value: "other", label: "Other" },
];

const EMPTY_SELECTION = { loading: false, detail: null, usages: [], error: "" };

function ManualCharacterization({ videoId, selection, projects, saving, assignError, onAssign, onClipAdded }) {
  const { detail, usages } = selection;
  // The component stays mounted across video selections, so destination choices persist.
  const [destProjectId, setDestProjectId] = useState("");
  const [destScenes, setDestScenes] = useState([]);
  const [destSceneId, setDestSceneId] = useState("");
  const [destLoading, setDestLoading] = useState(false);
  const [destError, setDestError] = useState("");
  const [addSaving, setAddSaving] = useState(false);
  const [addMessage, setAddMessage] = useState(null);

  useEffect(() => {
    setDestScenes([]);
    setDestError("");
    if (!destProjectId) return undefined;
    let cancelled = false;
    setDestLoading(true);
    apiJson(`/api/projects/${destProjectId}`)
      .then((project) => { if (!cancelled) setDestScenes(project.scenes || []); })
      .catch((err) => { if (!cancelled) setDestError(err.message || "Could not load scenes"); })
      .finally(() => { if (!cancelled) setDestLoading(false); });
    return () => {
      cancelled = true;
      setDestLoading(false);
    };
  }, [destProjectId]);

  const chooseDestProject = (value) => {
    setDestProjectId(value);
    setDestSceneId("");
  };

  // Appends the whole video (0 → duration) as a B-roll clip. Assigned project is not changed.
  const addToScene = async () => {
    if (!detail) return;
    const targetVideoId = detail.video_id;
    const showMessage = (kind, text) => setAddMessage({ videoId: targetVideoId, kind, text });

    if (!destProjectId || !destSceneId) {
      showMessage("warn", "Must select project/scene first.");
      return;
    }
    const duration = detail.duration_s;
    if (!Number.isFinite(duration) || duration <= 0) {
      showMessage("warn", "This video has no valid duration, so the full clip cannot be added.");
      return;
    }

    const sceneTitle = (destScenes.find((s) => String(s.id) === destSceneId) || {}).title || "scene";
    setAddSaving(true);
    setAddMessage(null);
    try {
      await apiJson(`/api/scenes/${destSceneId}/clips`, {
        method: "POST",
        body: { video_id: targetVideoId, start_s: 0, end_s: duration, clip_type: "B-roll", note: "" },
      });
      showMessage("ok", `Added to ${sceneTitle}.`);
      try {
        await onClipAdded(targetVideoId);
      } catch (refreshErr) {
        showMessage("warn", `Added to ${sceneTitle}, but the usage list could not be refreshed.`);
      }
    } catch (err) {
      showMessage("warn", err.message || "Could not add clip");
    } finally {
      setAddSaving(false);
    }
  };

  const sceneSelectPlaceholder = !destProjectId
    ? "Select project first"
    : destLoading ? "Loading…" : destScenes.length ? "Select scene…" : "No scenes in project";
  const visibleMessage = addMessage && detail && addMessage.videoId === detail.video_id ? addMessage : null;

  let body;
  if (videoId == null) {
    body = React.createElement("div", { className: "mc-empty" }, "Select a video");
  } else if (selection.loading && !detail) {
    body = React.createElement("div", { className: "mc-empty" }, "Loading…");
  } else if (selection.error) {
    body = React.createElement("div", { className: "meta warn" }, selection.error);
  } else if (detail) {
    body = React.createElement("div", { className: "mc-body" },
      React.createElement("div", { className: "field" },
        React.createElement("label", { htmlFor: "vrbe-mc-project" }, "Assigned project"),
        React.createElement("select", {
          id: "vrbe-mc-project",
          value: String(detail.project_id ?? ""),
          disabled: saving,
          onChange: (e) => onAssign(e.target.value),
        },
          React.createElement("option", { value: "" }, "Unassigned"),
          projects.map((p) => React.createElement("option", { key: p.id, value: String(p.id) }, p.title))
        ),
        assignError && React.createElement("div", { className: "meta warn" }, assignError)
      ),
      React.createElement("div", { className: "mc-usage" },
        React.createElement("label", { title: "Scenes that use this video; separate from its assigned project" }, "Used in scenes"),
        usages.length === 0
          ? React.createElement("div", { className: "mc-empty" }, "Not used in any project scene.")
          : React.createElement("ul", { className: "mc-usage-list" },
              usages.map((u) => React.createElement("li", { key: u.scene_clip_id },
                `${u.project_title} › ${u.scene_title} • ${fmtTimecode(u.start_s)} → ${fmtTimecode(u.end_s)}`
              ))
            )
      ),
      React.createElement("div", { className: "mc-add" },
        React.createElement("div", { className: "field" },
          React.createElement("label", { htmlFor: "vrbe-mc-dest-project" }, "Add to project"),
          React.createElement("select", {
            id: "vrbe-mc-dest-project",
            value: destProjectId,
            onChange: (e) => chooseDestProject(e.target.value),
          },
            React.createElement("option", { value: "" }, "Select project…"),
            projects.map((p) => React.createElement("option", { key: p.id, value: String(p.id) }, p.title))
          )
        ),
        React.createElement("div", { className: "field" },
          React.createElement("label", { htmlFor: "vrbe-mc-dest-scene" }, "Scene"),
          React.createElement("select", {
            id: "vrbe-mc-dest-scene",
            value: destSceneId,
            disabled: !destProjectId || destLoading,
            onChange: (e) => setDestSceneId(e.target.value),
          },
            React.createElement("option", { value: "" }, sceneSelectPlaceholder),
            destScenes.map((s, i) => React.createElement("option", { key: s.id, value: String(s.id) }, `${i + 1}. ${s.title || "Untitled scene"}`))
          )
        ),
        React.createElement("div", { className: "mc-add-actions" },
          React.createElement("button", { className: "primary", type: "button", onClick: addToScene, disabled: addSaving }, "Add"),
          visibleMessage && React.createElement("span", { className: `mc-message ${visibleMessage.kind}` }, visibleMessage.text)
        ),
        destError && React.createElement("div", { className: "meta warn" }, destError)
      )
    );
  }

  return React.createElement("section", { className: "mc-panel" },
    React.createElement("div", { className: "mc-head" },
      React.createElement("span", { className: "mc-title" }, "Manual characterization"),
      detail && React.createElement("span", { className: "mc-filename", title: detail.filename }, detail.filename)
    ),
    body
  );
}

function App() {
  const [activeTab, setActiveTab] = useState("vrbe");
  const [query, setQuery] = useState("");
  const [recordedPreset, setRecordedPreset] = useState("forever");
  const [camera, setCamera] = useState("all");
  const [projectFilter, setProjectFilter] = useState("all");
  const [projects, setProjects] = useState([]);
  const [projectsError, setProjectsError] = useState("");
  const [uploadedPreset, setUploadedPreset] = useState("forever");
  const [page, setPage] = useState(1);
  const [data, setData] = useState({ items: [], total_results: 0, total_pages: 0, page: 1 });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [activeVideoId, setActiveVideoId] = useState(null);
  const [selectedVideoId, setSelectedVideoId] = useState(null);
  const [selection, setSelection] = useState(EMPTY_SELECTION);
  const [assignSaving, setAssignSaving] = useState(false);
  const [assignError, setAssignError] = useState("");

  const loadProjects = useCallback(async () => {
    try {
      const list = await apiJson("/api/projects");
      setProjects(Array.isArray(list) ? list : []);
      setProjectsError("");
    } catch (err) {
      setProjectsError(err.message || "Could not load projects");
    }
  }, []);

  // Reload when the VRBE tab is shown so projects created in Project Design appear here.
  useEffect(() => {
    if (activeTab === "vrbe") loadProjects();
  }, [activeTab, loadProjects]);

  // Selection persists across searches; only the detail and usage are reloaded here.
  useEffect(() => {
    setAssignError("");
    if (selectedVideoId == null) {
      setSelection(EMPTY_SELECTION);
      return;
    }
    let cancelled = false;
    setSelection({ ...EMPTY_SELECTION, loading: true });
    Promise.all([
      apiJson(`/api/videos/${selectedVideoId}`),
      apiJson(`/api/videos/${selectedVideoId}/usage`),
    ])
      .then(([detail, usage]) => {
        if (!cancelled) setSelection({ loading: false, detail, usages: usage.usages, error: "" });
      })
      .catch((err) => {
        if (!cancelled) setSelection({ ...EMPTY_SELECTION, error: err.message || "Could not load video" });
      });
    return () => { cancelled = true; };
  }, [selectedVideoId]);

  // Re-reads usage after a clip is added; errors propagate so the panel can report them.
  const refreshUsage = useCallback(async (videoId) => {
    const usage = await apiJson(`/api/videos/${videoId}/usage`);
    setSelection((prev) => (prev.detail && prev.detail.video_id === videoId ? { ...prev, usages: usage.usages } : prev));
  }, []);

  const runSearch = useCallback(async (nextPage = 1) => {
    setLoading(true);
    setError("");
    setActiveVideoId(null);

    const params = new URLSearchParams();
    if (query.trim()) params.set("query", query.trim());
    if (recordedPreset !== "forever") params.set("recorded_preset", recordedPreset);
    if (uploadedPreset !== "forever") params.set("uploaded_preset", uploadedPreset);
    if (camera !== "all") params.set("camera", camera);
    if (projectFilter === "unassigned") params.set("unassigned", "true");
    else if (projectFilter !== "all") params.set("project_id", projectFilter);
    params.set("page_size", String(PAGE_SIZE));

    const fetchPage = async (pageNumber) => {
      params.set("page", String(pageNumber));
      const resp = await fetch(`/api/vrbe/search?${params.toString()}`);
      if (!resp.ok) throw new Error(`Search failed: ${resp.status}`);
      return resp.json();
    };

    try {
      let targetPage = nextPage;
      let json = await fetchPage(targetPage);
      // If the page no longer exists (e.g. a reassignment removed its last result), use the last available page.
      const lastPage = Math.max(1, json.total_pages || 0);
      if (targetPage > lastPage) {
        targetPage = lastPage;
        json = await fetchPage(targetPage);
      }
      setData(json);
      setPage(targetPage);
    } catch (err) {
      setError(err.message || "Search failed");
    } finally {
      setLoading(false);
    }
  }, [query, recordedPreset, uploadedPreset, camera, projectFilter]);

  const assignProject = async (value) => {
    if (!selection.detail) return;
    const videoId = selection.detail.video_id;
    const projectId = value === "" ? null : Number(value);
    setAssignSaving(true);
    setAssignError("");
    try {
      const detail = await apiJson(`/api/videos/${videoId}/project`, {
        method: "PUT",
        body: { project_id: projectId },
      });
      setSelection((prev) => (prev.detail && prev.detail.video_id === videoId ? { ...prev, detail } : prev));
      setData((prev) => ({
        ...prev,
        items: prev.items.map((it) => (it.video_id === videoId
          ? { ...it, project_id: detail.project_id, assigned_project_title: detail.assigned_project_title }
          : it)),
      }));
      const matchesFilter = projectFilter === "all"
        || (projectFilter === "unassigned" ? detail.project_id == null : String(detail.project_id) === projectFilter);
      if (!matchesFilter) runSearch(page);
    } catch (err) {
      setAssignError(err.message || "Could not update project");
    } finally {
      setAssignSaving(false);
    }
  };

  useEffect(() => {
    runSearch(1);
  }, [runSearch]);

  const canPrev = page > 1 && !loading;
  const canNext = page < (data.total_pages || 0) && !loading;
  const resultLabel = useMemo(() => {
    if (loading) return "Searching…";
    if (error) return error;
    if (!data.total_results) return "No matching clips.";
    return `${data.total_results} results • page ${data.page} of ${data.total_pages}`;
  }, [loading, error, data]);

  const projectOptions = projects.map((p) => React.createElement("option", { key: p.id, value: String(p.id) }, p.title));

  return React.createElement(
    "div",
    { className: activeTab === "vrbe" ? "app-shell vrbe-layout" : "app-shell" },
    React.createElement("h1", { className: "app-title" }, "VRBE"),
    React.createElement("div", { className: "tabs" },
      React.createElement("button", {
        className: `tab ${activeTab === "vrbe" ? "active" : ""}`,
        type: "button",
        onClick: () => setActiveTab("vrbe"),
      }, "VRBE"),
      React.createElement("button", {
        className: `tab ${activeTab === "project" ? "active" : ""}`,
        type: "button",
        onClick: () => setActiveTab("project"),
      }, "Project Design")
    ),

    React.createElement("div", { className: "vrbe-tab", hidden: activeTab !== "vrbe" },
      React.createElement("section", { className: "search-panel" },
        React.createElement("div", { className: "search-columns" },
          React.createElement("div", { className: "search-filters" },
            React.createElement("div", { className: "field" },
              React.createElement("label", null, "Spoken audio / transcript"),
              React.createElement("input", {
                type: "text",
                placeholder: "Search spoken words…",
                value: query,
                onChange: (e) => setQuery(e.target.value),
                onKeyDown: (e) => { if (e.key === "Enter") runSearch(1); },
              })
            ),
            React.createElement("div", { className: "filter-grid" },
              React.createElement("div", { className: "field" },
                React.createElement("label", { htmlFor: "vrbe-recorded" }, "Recorded"),
                React.createElement("select", {
                  id: "vrbe-recorded",
                  value: recordedPreset,
                  onChange: (e) => setRecordedPreset(e.target.value),
                }, DATE_PRESET_OPTIONS.map((o) => React.createElement("option", { key: o.value, value: o.value }, o.label)))
              ),
              React.createElement("div", { className: "field" },
                React.createElement("label", { htmlFor: "vrbe-uploaded" }, "Uploaded"),
                React.createElement("select", {
                  id: "vrbe-uploaded",
                  value: uploadedPreset,
                  onChange: (e) => setUploadedPreset(e.target.value),
                }, DATE_PRESET_OPTIONS.map((o) => React.createElement("option", { key: o.value, value: o.value }, o.label)))
              ),
              React.createElement("div", { className: "field" },
                React.createElement("label", { htmlFor: "vrbe-camera" }, "Camera"),
                React.createElement("select", {
                  id: "vrbe-camera",
                  value: camera,
                  onChange: (e) => setCamera(e.target.value),
                }, CAMERA_OPTIONS.map((o) => React.createElement("option", { key: o.value, value: o.value }, o.label)))
              ),
              React.createElement("div", { className: "field" },
                React.createElement("label", { htmlFor: "vrbe-project" }, "Project"),
                React.createElement("select", {
                  id: "vrbe-project",
                  value: projectFilter,
                  title: projectsError || undefined,
                  onChange: (e) => setProjectFilter(e.target.value),
                },
                  React.createElement("option", { value: "all" }, "All"),
                  React.createElement("option", { value: "unassigned" }, "Unassigned"),
                  ...projectOptions
                )
              )
            ),
            React.createElement("div", { className: "filter-actions" },
              React.createElement("button", { className: "primary", type: "button", onClick: () => runSearch(1), disabled: loading }, "Search"),
              React.createElement("button", {
                className: "secondary",
                type: "button",
                disabled: loading,
                onClick: () => {
                  setQuery("");
                  setRecordedPreset("forever");
                  setCamera("all");
                  setProjectFilter("all");
                  setUploadedPreset("forever");
                },
              }, "Reset")
            )
          ),

          React.createElement(ManualCharacterization, {
            videoId: selectedVideoId,
            selection,
            projects,
            saving: assignSaving,
            assignError,
            onAssign: assignProject,
            onClipAdded: refreshUsage,
          })
        ),

        React.createElement("div", { className: "panel-footer" },
          React.createElement("div", { className: "status-row" }, resultLabel),
          React.createElement("div", { className: "pagination" },
            React.createElement("button", { className: "secondary", type: "button", onClick: () => runSearch(page - 1), disabled: !canPrev }, "Prev"),
            React.createElement("span", null, `${page} / ${Math.max(1, data.total_pages || 1)}`),
            React.createElement("button", { className: "secondary", type: "button", onClick: () => runSearch(page + 1), disabled: !canNext }, "Next")
          )
        )
      ),

      React.createElement("div", { className: "results-scroll" },
        React.createElement("div", { className: "results-grid" },
          data.items.map((item) => React.createElement(VideoCard, {
            key: `${item.video_id}-${item.clip_start_s}`,
            item,
            isActive: activeVideoId === item.video_id,
            isSelected: selectedVideoId === item.video_id,
            onSelect: setSelectedVideoId,
            onActivate: setActiveVideoId,
            onDeactivate: () => setActiveVideoId(null),
          }))
        )
      )
    ),

    activeTab === "project" && React.createElement(ProjectDesign)
  );
}

createRoot(document.getElementById("root")).render(React.createElement(App));
