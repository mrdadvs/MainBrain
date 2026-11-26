const { useCallback, useEffect, useMemo, useReducer, useRef, useState } = React;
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

function fmtBytes(bytes) {
  if (bytes == null) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = Number(bytes);
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const shown = unit === 0 || value >= 10 ? Math.round(value) : value.toFixed(1);
  return `${shown} ${units[unit]}`;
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

function unionIds(ids, extra) {
  return [...ids, ...extra.filter((id) => !ids.includes(id))];
}

// Explorer-style selection. `displayedIds` is every loaded video in display order.
// Shift selects the range from the anchor (replacing the selection; Ctrl+Shift adds it).
// Ctrl toggles one video. A plain click selects only that video.
function applyCardSelection(state, videoId, { ctrl, shift }, displayedIds) {
  const anchorIndex = state.anchor == null ? -1 : displayedIds.indexOf(state.anchor);
  const clickIndex = displayedIds.indexOf(videoId);
  if (shift && anchorIndex !== -1 && clickIndex !== -1) {
    const lo = Math.min(anchorIndex, clickIndex);
    const hi = Math.max(anchorIndex, clickIndex);
    const range = displayedIds.slice(lo, hi + 1);
    return { ids: ctrl ? unionIds(state.ids, range) : range, anchor: state.anchor };
  }
  if (ctrl) {
    const ids = state.ids.includes(videoId)
      ? state.ids.filter((id) => id !== videoId)
      : [...state.ids, videoId];
    return { ids, anchor: videoId };
  }
  return { ids: [videoId], anchor: videoId };
}

// Returns the shared assigned project as a string ("" = Unassigned), "mixed", or null while unknown.
function commonAssignment(ids, byId) {
  if (!ids.length) return null;
  let common;
  for (const id of ids) {
    const entry = byId[id];
    if (!entry) return null;
    const value = entry.project_id == null ? "" : String(entry.project_id);
    if (common === undefined) common = value;
    else if (common !== value) return "mixed";
  }
  return common;
}

const NO_MEMBERSHIPS = [];

function VideoCard({
  item, isActive, isSelected, onSelect, onActivate, onDeactivate,
  memberships, destSceneId, destSceneTitle, actionsBusy, onQuickAdd, onQuickRemove,
}) {
  const videoRef = useRef(null);
  // null | { choosing: true } (pick one of several uses) | { clipId } (awaiting inline confirmation)
  const [removeStep, setRemoveStep] = useState(null);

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

  useEffect(() => { setRemoveStep(null); }, [destSceneId]);

  const isImage = item.media_type === "image";
  useEffect(() => {
    if (!isActive || !isImage) return undefined;
    const handleKey = (e) => { if (e.key === "Escape") onDeactivate(); };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [isActive, isImage, onDeactivate]);

  const clipLabel = `${fmtSeconds(item.clip_start_s)} → ${fmtSeconds(item.clip_end_s)}`;

  // Clicks on the card select it (Ctrl/Shift modify the selection); only a plain thumbnail click starts playback.
  const handleCardClick = (e) => onSelect(item.video_id, { ctrl: e.ctrlKey || e.metaKey, shift: e.shiftKey });
  const handleCardMouseDown = (e) => { if (e.shiftKey) e.preventDefault(); };
  const canPreview = isImage ? Boolean(item.original_url) : Boolean(item.proxy_ready);
  const handleThumbClick = (e) => {
    if (!canPreview || e.ctrlKey || e.metaKey || e.shiftKey) return;
    if (isActive) onDeactivate();
    else onActivate(item.video_id);
  };

  // Quick actions and their inline prompts must not select the card or start playback.
  const stopEvent = (e) => e.stopPropagation();
  const inScene = memberships.length > 0;
  const removeClip = removeStep && removeStep.clipId != null
    ? memberships.find((m) => m.id === removeStep.clipId) || null
    : null;
  const handleAdd = (e) => {
    e.stopPropagation();
    if (!actionsBusy) onQuickAdd(item.video_id);
  };
  const handleRemoveClick = (e) => {
    e.stopPropagation();
    if (!inScene || actionsBusy) return;
    setRemoveStep(memberships.length === 1 ? { clipId: memberships[0].id } : { choosing: true });
  };
  const cancelRemove = (e) => { e.stopPropagation(); setRemoveStep(null); };
  const confirmRemove = (e) => {
    e.stopPropagation();
    if (!removeClip || actionsBusy) return;
    setRemoveStep(null);
    onQuickRemove(removeClip.id, item.video_id);
  };
  const useLabel = (m) => `${fmtTimecode(m.start_seconds)} → ${fmtTimecode(m.end_seconds)}`;

  // The enlarged photo is portaled to <body> so it is not clipped by the card and covers the whole viewport.
  const photoViewer = isActive && isImage && item.original_url
    ? ReactDOM.createPortal(
        React.createElement("div", {
            className: "photo-lightbox",
            role: "dialog",
            "aria-label": item.filename,
            title: "Click to close",
            onClick: (e) => { e.stopPropagation(); onDeactivate(); },
            onMouseDown: stopEvent,
          },
          React.createElement("img", {
            className: "photo-lightbox-img",
            src: item.original_url,
            alt: item.filename,
          })
        ),
        document.body
      )
    : null;

  const actionBar = React.createElement("div", {
      className: "card-actions",
      onClick: stopEvent,
      onMouseDown: stopEvent,
    },
    React.createElement("button", {
      className: `card-action${actionsBusy ? " is-disabled" : ""}`,
      type: "button",
      title: destSceneTitle ? `Add full video to “${destSceneTitle}”` : "Select a destination scene first",
      "aria-label": `Add ${item.filename} to destination scene`,
      "aria-disabled": actionsBusy,
      onClick: handleAdd,
    }, "+"),
    React.createElement("button", {
      className: `card-action${!inScene || actionsBusy ? " is-disabled" : ""}`,
      type: "button",
      title: inScene ? `Remove from “${destSceneTitle}”` : "Not used in the destination scene",
      "aria-label": `Remove ${item.filename} from destination scene`,
      "aria-disabled": !inScene || actionsBusy,
      onClick: handleRemoveClick,
    }, "−"),
    inScene && React.createElement("span", {
      className: "card-badge",
      title: `Used in “${destSceneTitle}”`,
    }, memberships.length > 1 ? `In scene ×${memberships.length}` : "In scene"),
    removeStep && removeStep.choosing && React.createElement("div", { className: "card-remove-bar" },
      React.createElement("span", { className: "card-remove-text" }, `Remove which use from “${destSceneTitle}”?`),
      memberships.map((m) => React.createElement("button", {
        key: m.id,
        className: "secondary compact",
        type: "button",
        onClick: (e) => { e.stopPropagation(); setRemoveStep({ clipId: m.id }); },
      }, useLabel(m))),
      React.createElement("button", { className: "secondary compact", type: "button", onClick: cancelRemove }, "Cancel")
    ),
    removeClip && React.createElement("div", { className: "card-remove-bar confirm" },
      React.createElement("span", { className: "card-remove-text" },
        `Remove ${useLabel(removeClip)} from “${destSceneTitle}”? The video is kept.`),
      React.createElement("button", {
        className: "danger compact",
        type: "button",
        disabled: actionsBusy,
        onClick: confirmRemove,
      }, "Remove"),
      React.createElement("button", { className: "secondary compact", type: "button", onClick: cancelRemove }, "Cancel")
    )
  );

  return (
    React.createElement("article", {
        className: `card ${isSelected ? "selected" : ""}`,
        onClick: handleCardClick,
        onMouseDown: handleCardMouseDown,
      },
      React.createElement("span", {
          className: "card-check",
          title: isSelected ? "Deselect video" : "Select video",
          onClick: (e) => { e.stopPropagation(); onSelect(item.video_id, { ctrl: true, shift: false }); },
        },
        React.createElement("input", {
          type: "checkbox",
          checked: isSelected,
          readOnly: true,
          "aria-label": `Select ${item.filename}`,
        })
      ),
      isActive && !isImage && item.proxy_ready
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
              onClick: handleThumbClick,
              "aria-disabled": !canPreview,
              title: canPreview ? (isImage ? "Show full photo" : "Play clip inline") : (isImage ? "Thumbnail pending" : "Proxy pending"),
            },
            item.thumbnail_url
              ? React.createElement("img", { className: isImage ? "thumb-img thumb-photo" : "thumb-img", src: item.thumbnail_url, alt: item.filename, loading: "lazy" })
              : React.createElement("div", { className: "thumb-placeholder" }, "No thumbnail")
          ),
      photoViewer,
      React.createElement("div", { className: "card-body" },
        actionBar,
        isImage && React.createElement("span", { className: "media-badge", title: "Still photo" }, "Photo"),
        item.match_fields && item.match_fields.length > 0 && React.createElement("span", {
          className: "match-badge",
          title: "Which field matched the search",
        }, `Matched ${item.match_fields.join(" + ")}`),
        React.createElement("div", { className: "filename", title: item.filename }, item.filename),
        !isImage && React.createElement("div", { className: "meta" }, `Duration ${item.duration_s == null ? "—" : fmtSeconds(item.duration_s)} • ${fmtBytes(item.file_size_bytes)}`),
        React.createElement("div", { className: "meta" }, `${isImage ? "Photo" : `Clip ${clipLabel}`} • Recorded ${fmtIsoShort(item.recorded_at)} • Uploaded ${fmtIsoShort(item.uploaded_at)}`),
        item.processing_status === "failed" && React.createElement("div", { className: "meta warn" }, "Processing failed"),
        item.processing_status === "partial" && React.createElement("div", { className: "meta warn" },
          isImage ? "Thumbnail pending" : item.proxy_ready ? "Partially processed" : "Proxy pending"),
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

// URLs that failed to load. Shared across remounts so a missing clip thumbnail is requested once per page session.
const failedThumbUrls = new Set();

function ClipThumb({ candidates, alt }) {
  const [, bumpFailures] = useReducer((n) => n + 1, 0);
  const src = candidates.find((url) => url && !failedThumbUrls.has(url));
  if (!src) {
    return React.createElement("div", { className: "thumb-placeholder" }, "No thumbnail");
  }
  return React.createElement("img", {
    className: "thumb-img",
    src,
    alt,
    loading: "lazy",
    decoding: "async",
    onError: () => {
      failedThumbUrls.add(src);
      bumpFailures();
    },
  });
}

// Plays the proxy inside its clip card from start_s and pauses at end_s. Scrubbing past end_s turns the stop off;
// scrubbing back inside the clip turns it on again.
function ClipInlinePlayer({ src, startS, endS }) {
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

  if (error) {
    return React.createElement("div", { className: "thumb-placeholder pd-message error" }, error);
  }
  return React.createElement("video", {
    className: "inline-player",
    ref: videoRef,
    controls: true,
    preload: "metadata",
    src,
    onError: () => setError("Preview unavailable: the proxy could not be loaded."),
  });
}

// One clip in the scene grid. It matches the VRBE card layout: the thumbnail (or the inline player once
// playing) sits above the metadata, and the drag handle and remove button sit in the header row.
// Editable display length for a still photo on the timeline. Saves on blur or Enter; invalid input is reverted.
function PhotoDurationField({ clip, busy, onSave }) {
  const current = Math.max(0, clip.end_seconds - clip.start_seconds);
  const [value, setValue] = useState(current.toFixed(2));
  useEffect(() => setValue(current.toFixed(2)), [current]);

  const commit = () => {
    const parsed = Number(value);
    if (!Number.isFinite(parsed) || parsed < 0.5 || parsed > 3600) {
      setValue(current.toFixed(2));
      return;
    }
    if (Math.abs(parsed - current) >= 0.005) onSave(clip.id, parsed);
  };

  return React.createElement(
    "label",
    { className: "photo-duration", title: "Display length on the timeline" },
    React.createElement("span", null, "Show for"),
    React.createElement("input", {
      type: "number",
      min: 0.5,
      max: 3600,
      step: 0.5,
      value,
      disabled: busy,
      onChange: (e) => setValue(e.target.value),
      onBlur: commit,
      onKeyDown: (e) => { if (e.key === "Enter") e.currentTarget.blur(); },
    }),
    React.createElement("span", null, "s")
  );
}

function ClipItem({ clip, sceneId, detail, ui, bindDrag }) {
  const filename = clip.video_path ? clip.video_path.split(/[\\/]/).pop() : `Video ${clip.video_id}`;
  const drag = bindDrag("clip", clip.id, sceneId, "x");
  const data = detail && detail.data;
  const isImage = clip.media_type === "image";
  const photoUrl = isImage ? `/api/vrbe/videos/${clip.video_id}/original` : null;
  const proxyReady = !isImage && Boolean(data && data.proxy_ready && data.proxy_url);
  const canPreview = isImage || proxyReady;
  const playing = canPreview && ui.playingClipId === clip.id;
  const confirming = ui.pendingRemoveClipId === clip.id;
  const duration = Math.max(0, clip.end_seconds - clip.start_seconds);
  const isARoll = clip.clip_type === "A-roll";

  let availability = null;
  if (!canPreview) {
    if (!detail) availability = { text: "Loading video…", cls: "meta" };
    else if (detail.error) availability = { text: "Video details unavailable", cls: "meta error" };
    else availability = { text: "Proxy pending", cls: "meta warn" };
  }

  const media = playing && isImage
    ? React.createElement("img", {
        key: `${clip.id}-photo`,
        className: "inline-image",
        src: photoUrl,
        alt: filename,
        title: "Click to close photo",
        onClick: () => ui.onPlay(null),
      })
    : playing
    ? React.createElement(ClipInlinePlayer, {
        key: `${clip.id}-player`,
        src: data.proxy_url,
        startS: clip.start_seconds,
        endS: clip.end_seconds,
      })
    : React.createElement(
        "button",
        {
          className: "thumb-btn",
          type: "button",
          disabled: !canPreview,
          title: canPreview ? (isImage ? "Show full photo" : "Play clip inline") : availability.text,
          onClick: () => ui.onPlay(clip.id),
        },
        React.createElement(ClipThumb, {
          candidates: [clip.thumbnail_url, data && data.thumbnail_url],
          alt: filename,
        })
      );

  return React.createElement(
    "div",
    { className: `card clip-item ${drag.markClass}`, ...drag.item },
    media,
    React.createElement(
      "div",
      { className: "card-body" },
      React.createElement(
        "div",
        { className: "clip-head" },
        React.createElement("span", { className: "drag-handle", ...drag.handle }, "⋮⋮"),
        React.createElement("div", { className: "filename clip-filename", title: filename }, filename),
        React.createElement("button", {
          className: "clip-remove",
          type: "button",
          title: "Remove clip from scene",
          "aria-label": `Remove clip ${filename} from scene`,
          disabled: ui.busy,
          onClick: () => ui.onRequestRemove(clip),
        }, "-")
      ),
      isImage
        ? React.createElement(PhotoDurationField, { clip, busy: ui.busy, onSave: ui.onSetDuration })
        : React.createElement(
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
    confirming
      ? React.createElement(
          "div",
          { className: "pd-inline-form clip-confirm" },
          React.createElement("span", { className: "pd-message" }, "Remove this clip from the scene? The video and its media are not deleted."),
          React.createElement("button", { className: "danger", type: "button", onClick: () => ui.onConfirmRemove(clip), disabled: ui.busy }, "Remove clip"),
          React.createElement("button", { className: "secondary", type: "button", onClick: ui.onCancelRemove, disabled: ui.busy }, "Cancel")
        )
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

// Replaces the timing fields of one clip with the server's saved values.
function withClipDuration(project, clipId, saved) {
  return {
    ...project,
    scenes: project.scenes.map((scene) => ({
      ...scene,
      clips: (scene.clips || []).map((clip) => (
        clip.id === clipId
          ? { ...clip, start_seconds: saved.start_seconds, end_seconds: saved.end_seconds }
          : clip
      )),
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
  const [playingClipId, setPlayingClipId] = useState(null);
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
    setPlayingClipId(null);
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
    setPlayingClipId(null);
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
      setPlayingClipId((current) => (current === clip.id ? null : current));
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

  // Saves a new display length for a photo clip. The server returns the stored timing, which replaces the local copy.
  const saveClipDuration = async (clipId, durationS) => {
    if (!project) return;
    const projectId = project.id;
    setActionBusy(true);
    setActionError("");
    try {
      const saved = await apiJson(`/api/scene-clips/${clipId}`, {
        method: "PATCH",
        body: { duration_s: durationS },
      });
      setProject((p) => (p && p.id === projectId ? withClipDuration(p, clipId, saved) : p));
    } catch (err) {
      setActionError(err.message || "Could not update photo duration");
    } finally {
      setActionBusy(false);
    }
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
    playingClipId,
    pendingRemoveClipId,
    busy: actionBusy,
    // Only one clip plays at a time. Starting another clip replaces the first inline player.
    onPlay: (clipId) => setPlayingClipId(clipId),
    onRequestRemove: (clip) => {
      setActionError("");
      setPendingRemoveClipId(clip.id);
    },
    onCancelRemove: () => setPendingRemoveClipId(null),
    onConfirmRemove: confirmRemoveClip,
    onSetDuration: saveClipDuration,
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
  { value: "today", label: "Today" },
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

const SORT_OPTIONS = [
  { value: "recorded_desc", label: "Recorded — newest first" },
  { value: "recorded_asc", label: "Recorded — oldest first" },
  { value: "size_desc", label: "File size — largest first" },
  { value: "size_asc", label: "File size — smallest first" },
  { value: "duration_desc", label: "Duration — longest first" },
  { value: "duration_asc", label: "Duration — shortest first" },
];

const MEDIA_OPTIONS = [
  { value: "all", label: "All media" },
  { value: "video", label: "Videos" },
  { value: "image", label: "Photos" },
];

const EMPTY_SELECTION = { loading: false, detail: null, usages: [], error: "" };
const EMPTY_ASSIGNMENTS = { loading: false, error: "", byId: {} };
// `page` counts the 24-item batches loaded so far (0 = nothing loaded).
const EMPTY_RESULTS = { items: [], total_results: 0, total_pages: 0, page: 0 };

const itemKey = (item) => `${item.video_id}-${item.clip_start_s}`;

function dedupeItems(items) {
  const seen = new Set();
  return items.filter((item) => {
    const key = itemKey(item);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

// One batch of the server-side paginated search. `qs` holds the filters without paging.
async function fetchSearchPage(qs, pageNumber) {
  const sep = qs ? "&" : "";
  const resp = await fetch(`/api/vrbe/search?${qs}${sep}page=${pageNumber}&page_size=${PAGE_SIZE}`);
  if (!resp.ok) throw new Error(`Search failed: ${resp.status}`);
  return resp.json();
}

const NEW_PROJECT_OPTION = "__new_project__";
const NEW_SCENE_OPTION = "__new_scene__";

// Compact name prompt shared by the New Project and New Scene options.
function InlineNameForm({ inputId, label, placeholder, busy, error, onSubmit, onCancel }) {
  const [name, setName] = useState("");
  const [validation, setValidation] = useState("");
  const submit = () => {
    if (busy) return;
    const trimmed = name.trim();
    if (!trimmed) {
      setValidation("Enter a name.");
      return;
    }
    if (trimmed.length > 200) {
      setValidation("Name must be 200 characters or fewer.");
      return;
    }
    setValidation("");
    onSubmit(trimmed);
  };
  const handleKeyDown = (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      submit();
    } else if (e.key === "Escape") {
      e.preventDefault();
      onCancel();
    }
  };
  return React.createElement("div", { className: "mc-create" },
    React.createElement("label", { htmlFor: inputId }, label),
    React.createElement("input", {
      id: inputId,
      type: "text",
      value: name,
      placeholder,
      autoFocus: true,
      disabled: busy,
      onChange: (e) => setName(e.target.value),
      onKeyDown: handleKeyDown,
    }),
    React.createElement("div", { className: "mc-create-actions" },
      React.createElement("button", { className: "primary", type: "button", onClick: submit, disabled: busy }, busy ? "Creating…" : "Create"),
      React.createElement("button", { className: "secondary", type: "button", onClick: onCancel, disabled: busy }, "Cancel")
    ),
    (validation || error) && React.createElement("span", { className: "mc-message warn" }, validation || error)
  );
}

function ManualCharacterization({
  selectedIds, selection, assignLookup, assignCommon, assignPending, assignMessage, projects, onAssign,
  destProjectId, destSceneId, destScenes, destLoading, destError, onChooseDestProject, onChooseDestScene,
  sceneSaving, sceneMessage, onAddToScene, onCreateProject, onCreateScene,
}) {
  const single = selectedIds.length === 1;
  const detail = single && selection.detail && selection.detail.video_id === selectedIds[0] ? selection.detail : null;
  const { usages } = selection;
  const selectedKey = selectedIds.join(",");
  // Which inline creation form is open: "assign" | "dest-project" | "dest-scene" | null.
  const [createTarget, setCreateTarget] = useState(null);
  const [createBusy, setCreateBusy] = useState(false);
  const [createError, setCreateError] = useState("");
  const createBusyRef = useRef(false);

  // A scene-creation prompt belongs to one destination project.
  useEffect(() => {
    if (createTarget === "dest-scene") setCreateTarget(null);
  }, [destProjectId]);

  const openCreate = (target) => {
    setCreateTarget(target);
    setCreateError("");
  };
  const closeCreate = () => {
    setCreateTarget(null);
    setCreateError("");
  };

  // Creates a project or scene and selects it. Assignments and footage are not changed here.
  const submitCreate = async (name) => {
    if (createBusyRef.current) return;
    createBusyRef.current = true;
    setCreateBusy(true);
    setCreateError("");
    try {
      if (createTarget === "dest-scene") {
        await onCreateScene(name);
      } else {
        const id = await onCreateProject(name);
        // A project created from the assignment dropdown is assigned right away, like any other dropdown choice.
        if (createTarget === "assign") await onAssign(String(id));
        else onChooseDestProject(String(id));
      }
      setCreateTarget(null);
    } catch (err) {
      setCreateError(err.message || "Could not create");
    } finally {
      createBusyRef.current = false;
      setCreateBusy(false);
    }
  };

  const createForm = (inputId, label, placeholder) => React.createElement(InlineNameForm, {
    inputId,
    label,
    placeholder,
    busy: createBusy,
    error: createError,
    onSubmit: submitCreate,
    onCancel: closeCreate,
  });

  const sceneSelectPlaceholder = !destProjectId
    ? "Select project first"
    : destLoading ? "Loading…" : destScenes.length ? "Select scene…" : "No scenes in project";

  const noSelection = selectedIds.length === 0;
  const commonLabel = assignCommon === null ? "Loading…"
    : assignCommon === "mixed" ? "Mixed"
      : assignCommon === "" ? "Unassigned"
        : (projects.find((p) => String(p.id) === assignCommon) || {}).title || `Project ${assignCommon}`;
  // Placeholder option used while there is no selection or no assignment is known yet.
  const assignPlaceholder = noSelection ? { value: "__none__", label: "Select videos first" }
    : assignLookup.loading || assignCommon === null ? { value: "__pending__", label: assignLookup.error ? "Unavailable" : "Loading…" }
      : null;
  // While a save is pending the dropdown shows the requested value; a failed save reverts to the loaded assignment.
  const assignValue = assignPending !== null ? assignPending
    : assignPlaceholder ? assignPlaceholder.value
      : assignCommon;
  const assignDisabled = noSelection || assignPending !== null || assignLookup.loading || assignCommon === null;
  const assignStatus = assignPending !== null
    ? { kind: "saving", text: "Saving…" }
    : assignMessage || (assignLookup.error ? { kind: "warn", text: assignLookup.error } : null);

  // Changing the dropdown is the only assignment action: it applies the choice to every selected video.
  const assignPane = React.createElement("div", { className: "mc-assign" },
    React.createElement("div", { className: "field" },
      React.createElement("label", { htmlFor: "vrbe-mc-project" }, "Project Assignment"),
      React.createElement("select", {
        id: "vrbe-mc-project",
        value: assignValue,
        disabled: assignDisabled,
        onChange: (e) => {
          // "+ New Project" opens a form; the new project is assigned once it is created.
          if (e.target.value === NEW_PROJECT_OPTION) openCreate("assign");
          else onAssign(e.target.value);
        },
      },
        assignPlaceholder && React.createElement("option", { value: assignPlaceholder.value, disabled: true }, assignPlaceholder.label),
        assignCommon === "mixed" && assignPending === null && React.createElement("option", { value: "mixed", disabled: true }, "Mixed"),
        React.createElement("option", { value: "" }, "Unassigned"),
        projects.map((p) => React.createElement("option", { key: p.id, value: String(p.id) }, p.title)),
        React.createElement("option", { value: NEW_PROJECT_OPTION }, "+ New Project")
      )
    ),
    createTarget === "assign" && createForm("vrbe-mc-new-assign-project", "New project name", "Project title"),
    assignStatus && React.createElement("div", { className: `mc-message ${assignStatus.kind}` }, assignStatus.text)
  );

  const usagePane = React.createElement("div", { className: "mc-usage" },
    React.createElement("label", { title: "Scenes that use this video; separate from its assigned project" }, "Used in scenes"),
    usages.length === 0
      ? React.createElement("div", { className: "mc-empty" }, "Not used in any project scene.")
      : React.createElement("ul", { className: "mc-usage-list" },
          usages.map((u) => React.createElement("li", { key: u.scene_clip_id },
            `${u.project_title} › ${u.scene_title} • ${fmtTimecode(u.start_s)} → ${fmtTimecode(u.end_s)}`
          ))
        )
  );

  const addPane = React.createElement("div", { className: "mc-add" },
    React.createElement("div", { className: "field" },
      React.createElement("label", { htmlFor: "vrbe-mc-dest-project" }, "Add to project"),
      React.createElement("select", {
        id: "vrbe-mc-dest-project",
        value: destProjectId,
        onChange: (e) => {
          if (e.target.value === NEW_PROJECT_OPTION) openCreate("dest-project");
          else onChooseDestProject(e.target.value);
        },
      },
        React.createElement("option", { value: "" }, "Select project…"),
        projects.map((p) => React.createElement("option", { key: p.id, value: String(p.id) }, p.title)),
        React.createElement("option", { value: NEW_PROJECT_OPTION }, "+ New Project")
      )
    ),
    createTarget === "dest-project" && createForm("vrbe-mc-new-dest-project", "New project name", "Project title"),
    React.createElement("div", { className: "field" },
      React.createElement("label", { htmlFor: "vrbe-mc-dest-scene" }, "Scene"),
      React.createElement("select", {
        id: "vrbe-mc-dest-scene",
        value: destSceneId,
        disabled: !destProjectId || destLoading,
        onChange: (e) => {
          if (e.target.value === NEW_SCENE_OPTION) openCreate("dest-scene");
          else onChooseDestScene(e.target.value);
        },
      },
        React.createElement("option", { value: "" }, sceneSelectPlaceholder),
        destScenes.map((s, i) => React.createElement("option", { key: s.id, value: String(s.id) }, `${i + 1}. ${s.title || "Untitled scene"}`)),
        destProjectId && !destLoading && React.createElement("option", { value: NEW_SCENE_OPTION }, "+ New Scene")
      )
    ),
    createTarget === "dest-scene" && createForm("vrbe-mc-new-scene", "New scene name", "Scene title"),
    React.createElement("div", { className: "mc-add-actions" },
      React.createElement("button", {
        className: "primary",
        type: "button",
        onClick: () => onAddToScene(selectedIds),
        disabled: sceneSaving || noSelection,
      }, selectedIds.length > 1 ? `Add ${selectedIds.length} to Scene` : "Add to Scene"),
      sceneMessage && React.createElement("span", { className: `mc-message ${sceneMessage.kind}` }, sceneMessage.text)
    ),
    destError && React.createElement("div", { className: "meta warn" }, destError)
  );


  // The middle column holds the filename and usages for one video, or a summary for several.
  let infoPane;
  if (noSelection) {
    infoPane = React.createElement("div", { className: "mc-info mc-empty" }, "Select videos in the results to assign a project or add them to a scene.");
  } else if (!single) {
    infoPane = React.createElement("div", { className: "mc-info" },
      React.createElement("div", { className: "mc-summary" }, `${selectedIds.length} videos selected`),
      React.createElement("div", { className: "mc-empty" }, `Assigned project: ${commonLabel}`),
      React.createElement("div", { className: "mc-empty" }, "Scene usage is shown when one video is selected.")
    );
  } else if (selection.error) {
    infoPane = React.createElement("div", { className: "mc-info meta warn" }, selection.error);
  } else if (!detail) {
    infoPane = React.createElement("div", { className: "mc-info mc-empty" }, "Loading…");
  } else {
    infoPane = React.createElement("div", { className: "mc-info" },
      React.createElement("div", { className: "mc-filename", title: detail.filename }, detail.filename),
      usagePane
    );
  }

  // The three columns keep the same positions and widths for zero, one, or many selected videos.
  return React.createElement("section", { className: "mc-panel" },
    React.createElement("div", { className: "mc-head" },
      React.createElement("span", { className: "mc-title" }, "Manual characterization"),
      selectedIds.length > 0 && React.createElement("span", { className: "mc-count" }, `${selectedIds.length} selected`)
    ),
    React.createElement("div", { className: "mc-body" }, assignPane, infoPane, addPane)
  );
}

function App() {
  const [activeTab, setActiveTab] = useState("vrbe");
  const [query, setQuery] = useState("");
  const [recordedPreset, setRecordedPreset] = useState("forever");
  const [camera, setCamera] = useState("all");
  const [media, setMedia] = useState("all");
  const [sort, setSort] = useState("recorded_desc");
  const [projectFilter, setProjectFilter] = useState("all");
  const [projects, setProjects] = useState([]);
  const [projectsError, setProjectsError] = useState("");
  const [uploadedPreset, setUploadedPreset] = useState("forever");
  // Loaded results grow one batch at a time as the user scrolls.
  const [data, setData] = useState(EMPTY_RESULTS);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadMoreError, setLoadMoreError] = useState("");
  // Playback (activeVideoId) is kept separate from selection (selState).
  const [activeVideoId, setActiveVideoId] = useState(null);
  const [selState, setSelState] = useState({ ids: [], anchor: null });
  const [selection, setSelection] = useState(EMPTY_SELECTION);
  const [assignLookup, setAssignLookup] = useState(EMPTY_ASSIGNMENTS);
  // Value of the Project Assignment request in flight (null when idle, "" for Unassigned).
  const [assignPending, setAssignPending] = useState(null);
  const [assignMessage, setAssignMessage] = useState(null);
  // Add to Scene destination. It persists across selection changes and is only reset by explicit choices or defaults.
  const [destProjectId, setDestProjectId] = useState("");
  const [destScenes, setDestScenes] = useState([]);
  const [destSceneId, setDestSceneId] = useState("");
  const [destLoading, setDestLoading] = useState(false);
  const [destError, setDestError] = useState("");
  const [sceneSaving, setSceneSaving] = useState(false);
  const [sceneMessage, setSceneMessage] = useState(null);
  const destProjectRef = useRef("");
  // True once the user picks a destination project for the current selection; blocks automatic defaults.
  const destManualRef = useRef(false);
  // Token counter so a slow scene load for a previous project cannot overwrite the current one.
  const destRequestRef = useRef(0);
  const sceneBusyRef = useRef(false);
  const assignBusyRef = useRef(false);
  // Infinite-scroll bookkeeping. Refs let async batch loads read the latest state.
  const resultsRef = useRef(EMPTY_RESULTS);
  const searchQsRef = useRef("");
  // Incremented by every fresh search or refresh; stale responses compare against it and are dropped.
  const searchGenRef = useRef(0);
  const searchBusyRef = useRef(false);
  const scrollRef = useRef(null);

  const selectedIds = selState.ids;
  const selectedKey = selectedIds.join(",");
  const singleId = selectedIds.length === 1 ? selectedIds[0] : null;
  const displayedIds = useMemo(() => data.items.map((it) => it.video_id), [data.items]);
  const assignCommon = useMemo(() => commonAssignment(selectedIds, assignLookup.byId), [selectedKey, assignLookup]);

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

  // Detail and usage load only for a single selected video; multi-selections use the lookup below.
  useEffect(() => {
    if (singleId == null) {
      setSelection(EMPTY_SELECTION);
      return;
    }
    let cancelled = false;
    setSelection({ ...EMPTY_SELECTION, loading: true });
    Promise.all([
      apiJson(`/api/videos/${singleId}`),
      apiJson(`/api/videos/${singleId}/usage`),
    ])
      .then(([detail, usage]) => {
        if (!cancelled) setSelection({ loading: false, detail, usages: usage.usages, error: "" });
      })
      .catch((err) => {
        if (!cancelled) setSelection({ ...EMPTY_SELECTION, error: err.message || "Could not load video" });
      });
    return () => { cancelled = true; };
  }, [singleId]);

  // Looks up the assigned project for every selected video (used for "Mixed" and the dropdown value).
  useEffect(() => {
    setAssignMessage(null);
    if (!selectedIds.length) {
      setAssignLookup(EMPTY_ASSIGNMENTS);
      return undefined;
    }
    let cancelled = false;
    setAssignLookup({ ...EMPTY_ASSIGNMENTS, loading: true });
    apiJson("/api/videos/project-assignments/lookup", { method: "POST", body: { video_ids: selectedIds } })
      .then((res) => {
        if (cancelled) return;
        const byId = {};
        (res.items || []).forEach((it) => { byId[it.video_id] = it; });
        setAssignLookup({ loading: false, error: "", byId });
      })
      .catch((err) => {
        if (!cancelled) setAssignLookup({ loading: false, error: err.message || "Could not load assignments", byId: {} });
      });
    return () => { cancelled = true; };
  }, [selectedKey]);


  // Re-reads usage after scene membership changes; errors propagate so callers can report them.
  const refreshUsage = useCallback(async (videoId) => {
    const usage = await apiJson(`/api/videos/${videoId}/usage`);
    setSelection((prev) => (prev.detail && prev.detail.video_id === videoId ? { ...prev, usages: usage.usages } : prev));
  }, []);

  // Loads the scenes of a destination project. Stale responses are dropped via the request token.
  const loadDestScenes = useCallback(async (projectId) => {
    const token = ++destRequestRef.current;
    setDestLoading(true);
    setDestError("");
    try {
      const project = await apiJson(`/api/projects/${projectId}`);
      if (token !== destRequestRef.current) return null;
      const scenes = project.scenes || [];
      setDestScenes(scenes);
      return scenes;
    } catch (err) {
      if (token === destRequestRef.current) setDestError(err.message || "Could not load scenes");
      return null;
    } finally {
      if (token === destRequestRef.current) setDestLoading(false);
    }
  }, []);

  // Changing the project clears the scene; choosing the same project keeps it.
  const chooseDestProject = useCallback((value) => {
    if (value === destProjectRef.current) return;
    destProjectRef.current = value;
    setDestProjectId(value);
    setDestSceneId("");
    setDestScenes([]);
    setDestError("");
    if (!value) {
      destRequestRef.current += 1;
      setDestLoading(false);
      return;
    }
    loadDestScenes(value);
  }, [loadDestScenes]);

  // Default destination: a shared assigned project. Mixed or unassigned selections do not change it.
  // Selection changes clear a manual choice first (the effects run in this order), then the default applies.
  useEffect(() => {
    destManualRef.current = false;
  }, [selectedKey]);

  useEffect(() => {
    if (destManualRef.current) return;
    if (assignCommon && assignCommon !== "mixed") chooseDestProject(assignCommon);
  }, [selectedKey, assignCommon, chooseDestProject]);

  // The destination dropdown is the only manual override; it is kept until the selection changes.
  const chooseDestProjectByUser = useCallback((value) => {
    destManualRef.current = true;
    chooseDestProject(value);
  }, [chooseDestProject]);

  const destScene = useMemo(
    () => destScenes.find((s) => String(s.id) === destSceneId) || null,
    [destScenes, destSceneId]
  );
  // Membership of the destination scene by video, built from the project detail the scene list already loaded.
  const destMembership = useMemo(() => {
    const byVideo = {};
    if (destScene) {
      (destScene.clips || []).forEach((clip) => {
        (byVideo[clip.video_id] = byVideo[clip.video_id] || []).push(clip);
      });
    }
    return byVideo;
  }, [destScene]);

  const refreshAfterSceneChange = async (projectId, videoIds) => {
    if (destProjectRef.current === projectId) await loadDestScenes(projectId);
    if (singleId != null && videoIds.includes(singleId)) await refreshUsage(singleId);
  };

  // Appends full-video B-roll clips in the given order. Duplicates and failures are reported, not silent.
  const addVideosToScene = async (videoIds) => {
    const projectId = destProjectRef.current;
    const sceneId = destSceneId;
    if (!projectId || !sceneId) {
      setSceneMessage({ kind: "warn", text: "Must select project/scene first." });
      return;
    }
    if (sceneBusyRef.current || !videoIds.length) return;
    sceneBusyRef.current = true;
    setSceneSaving(true);
    setSceneMessage(null);
    try {
      const res = await apiJson(`/api/scenes/${sceneId}/clips/bulk`, {
        method: "POST",
        body: { video_ids: videoIds },
      });
      const parts = [`${res.added.length} added`];
      if (res.already_present.length) parts.push(`${res.already_present.length} already in scene`);
      if (res.failed.length) {
        parts.push(`${res.failed.length} failed (${res.failed.map((f) => `video ${f.video_id}: ${f.reason}`).join("; ")})`);
      }
      let text = `${parts.join(", ")}.`;
      try {
        await refreshAfterSceneChange(projectId, videoIds);
      } catch (refreshErr) {
        text += " Usage list could not be refreshed.";
      }
      setSceneMessage({ kind: res.failed.length ? "warn" : "ok", text });
    } catch (err) {
      setSceneMessage({ kind: "warn", text: `Add failed: ${err.message || "unknown error"}` });
    } finally {
      sceneBusyRef.current = false;
      setSceneSaving(false);
    }
  };

  // Removes one association from the destination scene only. The underlying video is never touched.
  const removeFromScene = async (clipId, videoId) => {
    const projectId = destProjectRef.current;
    if (!projectId || !destSceneId || sceneBusyRef.current) return;
    sceneBusyRef.current = true;
    setSceneSaving(true);
    setSceneMessage(null);
    try {
      await apiJson(`/api/scene-clips/${clipId}`, { method: "DELETE" });
      let text = "Removed from scene.";
      try {
        await refreshAfterSceneChange(projectId, [videoId]);
      } catch (refreshErr) {
        text += " Usage list could not be refreshed.";
      }
      setSceneMessage({ kind: "ok", text });
    } catch (err) {
      setSceneMessage({ kind: "warn", text: `Remove failed: ${err.message || "unknown error"}` });
    } finally {
      sceneBusyRef.current = false;
      setSceneSaving(false);
    }
  };

  // Inline creation. Neither path changes assignments or footage; the caller selects the result.
  const createProject = async (name) => {
    const created = await apiJson("/api/projects", { method: "POST", body: { title: name } });
    setProjects((prev) => (prev.some((p) => p.id === created.id) ? prev : [...prev, created]));
    loadProjects();
    return created.id;
  };

  const createScene = async (name) => {
    const projectId = destProjectRef.current;
    if (!projectId) throw new Error("Select a project first.");
    const created = await apiJson(`/api/projects/${projectId}/scenes`, { method: "POST", body: { title: name } });
    const scenes = await loadDestScenes(projectId);
    if (destProjectRef.current !== projectId) return;
    if (!scenes) {
      setDestScenes((prev) => (prev.some((s) => s.id === created.id) ? prev : [...prev, { id: created.id, title: name, clips: [] }]));
    }
    setDestSceneId(String(created.id));
  };

  // Filter query without paging; fetchSearchPage adds page and page_size.
  const buildSearchQs = useCallback(() => {
    const params = new URLSearchParams();
    if (query.trim()) params.set("query", query.trim());
    if (recordedPreset !== "forever") params.set("recorded_preset", recordedPreset);
    if (uploadedPreset !== "forever") params.set("uploaded_preset", uploadedPreset);
    if (recordedPreset === "today" || uploadedPreset === "today") {
      // "Today" starts at the browser's local midnight; the server clock is UTC.
      const midnight = new Date();
      midnight.setHours(0, 0, 0, 0);
      params.set("today_start", midnight.toISOString());
    }
    if (camera !== "all") params.set("camera", camera);
    if (media !== "all") params.set("media", media);
    if (sort !== "recorded_desc") params.set("sort", sort);
    if (projectFilter === "unassigned") params.set("unassigned", "true");
    else if (projectFilter !== "all") params.set("project_id", projectFilter);
    return params.toString();
  }, [query, recordedPreset, uploadedPreset, camera, media, sort, projectFilter]);

  // Writes the ref and state together so async handlers always read the latest loaded results.
  const updateResults = useCallback((next) => {
    resultsRef.current = next;
    setData(next);
  }, []);

  // Replaces the loaded results with the first `batchCount` batches. Stale responses are dropped by generation.
  const loadBatches = useCallback(async (qs, batchCount) => {
    const gen = ++searchGenRef.current;
    searchQsRef.current = qs;
    searchBusyRef.current = true;
    setLoading(true);
    setError("");
    try {
      const pages = await Promise.all(
        Array.from({ length: batchCount }, (_, i) => fetchSearchPage(qs, i + 1))
      );
      if (gen !== searchGenRef.current) return;
      const first = pages[0];
      updateResults({
        items: dedupeItems(pages.flatMap((p) => p.items)),
        total_results: first.total_results,
        total_pages: first.total_pages,
        // Clamp to the batches that still exist (e.g. after results shrink).
        page: Math.min(batchCount, first.total_pages),
      });
    } catch (err) {
      if (gen !== searchGenRef.current) return;
      setError(err.message || "Search failed");
    } finally {
      if (gen === searchGenRef.current) {
        searchBusyRef.current = false;
        setLoading(false);
      }
    }
  }, [updateResults]);

  // Starts a new search from the first batch. Any in-flight batch load becomes stale.
  const runSearch = useCallback(() => {
    setActiveVideoId(null);
    setLoadMoreError("");
    setLoadingMore(false);
    if (scrollRef.current) scrollRef.current.scrollTop = 0;
    loadBatches(buildSearchQs(), 1);
  }, [buildSearchQs, loadBatches]);

  // Appends the next batch. Only one batch request runs at a time.
  const loadMore = useCallback(async () => {
    const current = resultsRef.current;
    if (searchBusyRef.current) return;
    if (!(current.page >= 1 && current.page < current.total_pages)) return;
    const gen = searchGenRef.current;
    const nextPage = current.page + 1;
    searchBusyRef.current = true;
    setLoadingMore(true);
    setLoadMoreError("");
    try {
      const json = await fetchSearchPage(searchQsRef.current, nextPage);
      if (gen !== searchGenRef.current) return;
      updateResults({
        items: dedupeItems([...resultsRef.current.items, ...json.items]),
        total_results: json.total_results,
        total_pages: json.total_pages,
        page: nextPage,
      });
    } catch (err) {
      if (gen !== searchGenRef.current) return;
      setLoadMoreError(err.message || "Could not load more results");
    } finally {
      if (gen === searchGenRef.current) {
        searchBusyRef.current = false;
        setLoadingMore(false);
      }
    }
  }, [updateResults]);

  const selectCard = useCallback((videoId, mods) => {
    setSelState((prev) => applyCardSelection(prev, videoId, mods, displayedIds));
  }, [displayedIds]);

  const selectLoaded = () => {
    setSelState((prev) => ({
      ids: unionIds(prev.ids, displayedIds),
      anchor: prev.anchor != null && displayedIds.includes(prev.anchor) ? prev.anchor : (displayedIds[0] ?? null),
    }));
  };

  const clearSelection = () => setSelState({ ids: [], anchor: null });

  // Runs when the Project Assignment dropdown changes. It is the only assignment action (scene clips are never touched).
  // The dropdown shows the requested value while the request is pending, and reverts when the request fails
  // because assignLookup is only updated on success.
  const assignProject = async (value) => {
    if (assignBusyRef.current) return;
    const ids = selectedIds;
    if (!ids.length) return;
    const projectId = value === "" ? null : Number(value);
    assignBusyRef.current = true;
    setAssignPending(value);
    setAssignMessage(null);
    try {
      const res = await apiJson("/api/videos/project-assignments", {
        method: "PUT",
        body: { video_ids: ids, project_id: projectId },
      });
      const title = res.assigned_project_title || null;
      const idSet = new Set(ids);
      setAssignLookup((prev) => {
        const byId = { ...prev.byId };
        ids.forEach((id) => {
          byId[id] = { video_id: id, project_id: projectId, assigned_project_title: title };
        });
        return { ...prev, byId };
      });
      setSelection((prev) => (prev.detail && idSet.has(prev.detail.video_id)
        ? { ...prev, detail: { ...prev.detail, project_id: projectId, assigned_project_title: title } }
        : prev));
      const current = resultsRef.current;
      updateResults({
        ...current,
        items: current.items.map((it) => (idSet.has(it.video_id)
          ? { ...it, project_id: projectId, assigned_project_title: title }
          : it)),
      });
      setAssignMessage({
        kind: "ok",
        text: projectId == null
          ? `Unassigned ${ids.length} video${ids.length === 1 ? "" : "s"}.`
          : `Assigned ${ids.length} video${ids.length === 1 ? "" : "s"} to ${title || "project"}.`,
      });
      // With a project filter active, assigned videos may have entered or left the results.
      // Refresh the loaded batches so the counts and list are correct.
      if (projectFilter !== "all") {
        await loadBatches(searchQsRef.current, Math.max(1, resultsRef.current.page));
      }
    } catch (err) {
      setAssignMessage({ kind: "warn", text: `Assignment failed: ${err.message || "unknown error"}` });
    } finally {
      assignBusyRef.current = false;
      setAssignPending(null);
    }
  };


  useEffect(() => {
    runSearch();
  }, [runSearch]);

  const hasMore = data.page >= 1 && data.page < (data.total_pages || 0);
  const outsideLoaded = useMemo(() => {
    const loaded = new Set(displayedIds);
    return selectedIds.filter((id) => !loaded.has(id)).length;
  }, [selectedKey, displayedIds]);

  // Loads the next batch when the results area is within 240px of its bottom.
  // The check also runs once on each new batch so short result sets fill the viewport.
  // An error stops auto-loading until the user presses Retry.
  useEffect(() => {
    const root = scrollRef.current;
    if (!root || !hasMore || loadMoreError) return undefined;
    const check = () => {
      if (root.scrollTop + root.clientHeight >= root.scrollHeight - 240) loadMore();
    };
    root.addEventListener("scroll", check, { passive: true });
    check();
    return () => root.removeEventListener("scroll", check);
  }, [hasMore, data.page, loadMore, loadMoreError]);

  const resultLabel = useMemo(() => {
    if (error) return error;
    if (loading && !data.items.length) return "Searching…";
    if (!data.total_results) return loading ? "Searching…" : "No matching clips.";
    const base = `${data.total_results} matching • ${data.items.length} loaded`;
    return loading ? `${base} • Refreshing…` : base;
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
              React.createElement("label", null, "Transcript or filename"),
              React.createElement("input", {
                type: "text",
                placeholder: "Spoken words or file name…",
                value: query,
                onChange: (e) => setQuery(e.target.value),
                onKeyDown: (e) => { if (e.key === "Enter") runSearch(); },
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
                React.createElement("label", { htmlFor: "vrbe-media" }, "Media"),
                React.createElement("select", {
                  id: "vrbe-media",
                  value: media,
                  onChange: (e) => setMedia(e.target.value),
                }, MEDIA_OPTIONS.map((o) => React.createElement("option", { key: o.value, value: o.value }, o.label)))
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
              ),
              React.createElement("div", { className: "field" },
                React.createElement("label", { htmlFor: "vrbe-sort" }, "Sort"),
                React.createElement("select", {
                  id: "vrbe-sort",
                  value: sort,
                  onChange: (e) => setSort(e.target.value),
                }, SORT_OPTIONS.map((o) => React.createElement("option", { key: o.value, value: o.value }, o.label)))
              )
            ),
            React.createElement("div", { className: "filter-actions" },
              React.createElement("button", { className: "primary", type: "button", onClick: () => runSearch(), disabled: loading }, "Search"),
              React.createElement("button", {
                className: "secondary",
                type: "button",
                disabled: loading,
                onClick: () => {
                  setQuery("");
                  setRecordedPreset("forever");
                  setCamera("all");
                  setMedia("all");
                  setSort("recorded_desc");
                  setProjectFilter("all");
                  setUploadedPreset("forever");
                },
              }, "Reset")
            )
          ),

          React.createElement(ManualCharacterization, {
            selectedIds,
            selection,
            assignLookup,
            assignCommon,
            assignPending,
            assignMessage,
            projects,
            onAssign: assignProject,
            destProjectId,
            destSceneId,
            destScenes,
            destLoading,
            destError,
            onChooseDestProject: chooseDestProjectByUser,
            onChooseDestScene: setDestSceneId,
            sceneSaving,
            sceneMessage,
            onAddToScene: addVideosToScene,
            onCreateProject: createProject,
            onCreateScene: createScene,
          })
        ),

        React.createElement("div", { className: "panel-footer" },
          React.createElement("div", { className: "status-row" },
            React.createElement("span", null, resultLabel),
            outsideLoaded > 0 && React.createElement("span", { className: "meta warn" }, `${outsideLoaded} selected outside the loaded results`)
          ),
          React.createElement("div", { className: "selection-actions" },
            React.createElement("button", {
              className: "secondary",
              type: "button",
              onClick: selectLoaded,
              disabled: loading || !data.items.length,
            }, "Select Loaded"),
            React.createElement("button", {
              className: "secondary",
              type: "button",
              onClick: clearSelection,
              disabled: !selectedIds.length,
            }, "Clear Selection")
          )
        )
      ),

      React.createElement("div", { className: "results-scroll", ref: scrollRef },
        React.createElement("div", { className: "results-grid" },
          data.items.map((item) => React.createElement(VideoCard, {
            key: `${item.video_id}-${item.clip_start_s}`,
            item,
            isActive: activeVideoId === item.video_id,
            isSelected: selectedIds.includes(item.video_id),
            onSelect: selectCard,
            onActivate: setActiveVideoId,
            onDeactivate: () => setActiveVideoId(null),
            memberships: destMembership[item.video_id] || NO_MEMBERSHIPS,
            destSceneId,
            destSceneTitle: destScene ? destScene.title : "",
            actionsBusy: sceneSaving,
            onQuickAdd: () => addVideosToScene([item.video_id]),
            onQuickRemove: (clipId) => removeFromScene(clipId, item.video_id),
          }))
        ),
        React.createElement("div", { className: "results-footer" },
          loadingMore && React.createElement("span", { className: "meta" }, "Loading more…"),
          loadMoreError && React.createElement("span", { className: "meta warn" }, loadMoreError),
          loadMoreError && React.createElement("button", { className: "secondary", type: "button", onClick: loadMore }, "Retry"),
          !loadingMore && !loadMoreError && !hasMore && data.items.length > 0 && React.createElement("span", { className: "meta" }, "End of results")
        )
      )
    ),

    activeTab === "project" && React.createElement(ProjectDesign)
  );
}

createRoot(document.getElementById("root")).render(React.createElement(App));
