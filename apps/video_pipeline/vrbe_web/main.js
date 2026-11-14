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

function VideoCard({ item, isActive, onActivate, onDeactivate }) {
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
    React.createElement("article", { className: "card" },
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
              title: item.proxy_ready ? "Play clip inline" : "Proxy unavailable",
            },
            item.thumbnail_url
              ? React.createElement("img", { className: "thumb-img", src: item.thumbnail_url, alt: item.filename, loading: "lazy" })
              : React.createElement("div", { className: "thumb-placeholder" }, "No thumbnail")
          ),
      React.createElement("div", { className: "card-body" },
        React.createElement("div", { className: "filename", title: item.filename }, item.filename),
        React.createElement("div", { className: "meta" }, `Clip ${clipLabel} • Recorded ${fmtIsoShort(item.recorded_at)} • Uploaded ${fmtIsoShort(item.uploaded_at)}`),
        !item.proxy_ready && React.createElement("div", { className: "meta warn" }, "Proxy unavailable for this item."),
        React.createElement("div", { className: "snippet" }, item.transcript_match || "No matching transcript segment.")
      )
    )
  );
}

function App() {
  const [query, setQuery] = useState("");
  const [recordedFrom, setRecordedFrom] = useState("");
  const [recordedTo, setRecordedTo] = useState("");
  const [uploadedFrom, setUploadedFrom] = useState("");
  const [uploadedTo, setUploadedTo] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState({ items: [], total_results: 0, total_pages: 0, page: 1 });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [activeVideoId, setActiveVideoId] = useState(null);

  const runSearch = useCallback(async (nextPage = 1) => {
    setLoading(true);
    setError("");
    setActiveVideoId(null);

    const params = new URLSearchParams();
    if (query.trim()) params.set("query", query.trim());
    if (recordedFrom) params.set("recorded_from", recordedFrom);
    if (recordedTo) params.set("recorded_to", recordedTo);
    if (uploadedFrom) params.set("uploaded_from", uploadedFrom);
    if (uploadedTo) params.set("uploaded_to", uploadedTo);
    params.set("page", String(nextPage));
    params.set("page_size", String(PAGE_SIZE));

    try {
      const resp = await fetch(`/api/vrbe/search?${params.toString()}`);
      if (!resp.ok) throw new Error(`Search failed: ${resp.status}`);
      const json = await resp.json();
      setData(json);
      setPage(nextPage);
    } catch (err) {
      setError(err.message || "Search failed");
    } finally {
      setLoading(false);
    }
  }, [query, recordedFrom, recordedTo, uploadedFrom, uploadedTo]);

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

  return React.createElement(
    "div",
    { className: "app-shell" },
    React.createElement("h1", { className: "app-title" }, "VRBE"),
    React.createElement("div", { className: "tabs" },
      React.createElement("button", { className: "tab active", type: "button" }, "VRBE"),
      React.createElement("button", { className: "tab disabled", type: "button", disabled: true }, "Manual Video Characterization")
    ),

    React.createElement("section", { className: "search-panel" },
      React.createElement("div", { className: "filters" },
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
        React.createElement("div", { className: "field" },
          React.createElement("label", null, "Recorded from"),
          React.createElement("input", { type: "date", value: recordedFrom, onChange: (e) => setRecordedFrom(e.target.value) })
        ),
        React.createElement("div", { className: "field" },
          React.createElement("label", null, "Recorded to"),
          React.createElement("input", { type: "date", value: recordedTo, onChange: (e) => setRecordedTo(e.target.value) })
        ),
        React.createElement("div", { className: "field" },
          React.createElement("label", null, "Uploaded from"),
          React.createElement("input", { type: "date", value: uploadedFrom, onChange: (e) => setUploadedFrom(e.target.value) })
        ),
        React.createElement("div", { className: "field" },
          React.createElement("label", null, "Uploaded to"),
          React.createElement("input", { type: "date", value: uploadedTo, onChange: (e) => setUploadedTo(e.target.value) })
        ),
        React.createElement("button", { className: "primary", type: "button", onClick: () => runSearch(1), disabled: loading }, "Search"),
        React.createElement("button", {
          className: "secondary",
          type: "button",
          disabled: loading,
          onClick: () => {
            setQuery("");
            setRecordedFrom("");
            setRecordedTo("");
            setUploadedFrom("");
            setUploadedTo("");
            setPage(1);
            setTimeout(() => runSearch(1), 0);
          },
        }, "Reset")
      ),

      React.createElement("div", { className: "status-row" }, resultLabel),

      React.createElement("div", { className: "results-grid" },
        data.items.map((item) => React.createElement(VideoCard, {
          key: `${item.video_id}-${item.clip_start_s}`,
          item,
          isActive: activeVideoId === item.video_id,
          onActivate: setActiveVideoId,
          onDeactivate: () => setActiveVideoId(null),
        }))
      ),

      React.createElement("div", { className: "pagination" },
        React.createElement("button", { className: "secondary", type: "button", onClick: () => runSearch(page - 1), disabled: !canPrev }, "Prev"),
        React.createElement("span", null, `${page} / ${Math.max(1, data.total_pages || 1)}`),
        React.createElement("button", { className: "secondary", type: "button", onClick: () => runSearch(page + 1), disabled: !canNext }, "Next")
      )
    ),

    React.createElement(
      "section",
      { className: "future-slot" },
      "Future project editor area (reserved): project/scenes, scene script, selected clips."
    )
  );
}

createRoot(document.getElementById("root")).render(React.createElement(App));
