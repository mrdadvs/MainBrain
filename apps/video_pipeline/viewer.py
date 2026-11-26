import os
import subprocess
import requests
import pandas as pd
import streamlit as st
from sqlalchemy import text
from dotenv import load_dotenv

from db import engine

API_BASE = os.getenv("MB_API_BASE", "http://localhost:8502")

load_dotenv()

PREVIEW_DIR = "/mnt/nas/media/derived/previews"
os.makedirs(PREVIEW_DIR, exist_ok=True)

def make_preview(video_path: str, start_s: float, end_s: float, out_path: str):
    if os.path.exists(out_path) and os.path.getsize(out_path) > 200_000:
        return False  # used cache

    dur = max(0.25, float(end_s) - float(start_s))

    cmd = [
        "ffmpeg", "-y",
        "-ss", str(start_s),
        "-t", str(dur),
        "-i", video_path,
        "-vf", "scale=-2:480",
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-crf", "32",
        "-c:a", "aac",
        "-b:a", "96k",
        "-movflags", "+faststart",
        out_path
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True  # generated new file

THUMB_DIR = "/mnt/nas/media/derived/hit_thumbs"
os.makedirs(THUMB_DIR, exist_ok=True)

def make_hit_thumb(video_path: str, t_s: float, out_path: str):
    if os.path.exists(out_path) and os.path.getsize(out_path) > 10_000:
        return False  # cached

    cmd = [
        "ffmpeg", "-y",
        "-ss", str(t_s),
        "-i", video_path,
        "-frames:v", "1",
        "-vf", "scale=160:-2",
        out_path
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True  # generated

st.set_page_config(page_title="MainBrain Video DB", layout="wide")

st.title("MainBrain Video DB")

st.markdown("""
<style>
div[data-testid="stHorizontalBlock"] {
    align-items: flex-start;
}

div[data-testid="stVerticalBlock"]:has(div.st-key-topdock) {
    position: sticky;
    top: 0;
    z-index: 100;
    background: #0e1117;
    padding-top: 0.5rem;
    padding-bottom: 0.5rem;
    border-bottom: 1px solid rgba(255,255,255,0.08);
}
</style>
""", unsafe_allow_html=True)

@st.cache_data(ttl=2)
def qdf(sql: str, params=None) -> pd.DataFrame:
    with engine.connect() as c:
        return pd.read_sql(text(sql), c, params=params or {})


# ---------------------------------------------------------------------------
# API fetch helpers
# ---------------------------------------------------------------------------

@st.cache_data(ttl=30)
def fetch_projects() -> list:
    try:
        r = requests.get(f"{API_BASE}/api/projects", timeout=3)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        st.warning(f"Could not reach project API: {e}")
        return []


def fetch_project(project_id: int) -> dict | None:
    # intentionally uncached — always fresh after mutations
    try:
        r = requests.get(f"{API_BASE}/api/projects/{project_id}", timeout=3)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()
    except Exception as e:
        st.warning(f"Could not load project: {e}")
        return None


# ---------------------------------------------------------------------------
# API mutation helpers
# ---------------------------------------------------------------------------

def _refresh():
    """Clear project list cache and rerun so the outline re-fetches fresh data."""
    fetch_projects.clear()
    st.rerun()


def api_create_scene(project_id: int, title: str) -> bool:
    try:
        r = requests.post(
            f"{API_BASE}/api/projects/{project_id}/scenes",
            json={"title": title},
            timeout=5,
        )
        r.raise_for_status()
        return True
    except Exception as e:
        st.error(f"Failed to create scene: {e}")
        return False


def api_update_scene(scene_id: int, **fields) -> bool:
    try:
        r = requests.patch(
            f"{API_BASE}/api/scenes/{scene_id}",
            json=fields,
            timeout=5,
        )
        r.raise_for_status()
        return True
    except Exception as e:
        st.error(f"Failed to save scene: {e}")
        return False


def api_delete_scene(scene_id: int) -> bool:
    try:
        r = requests.delete(f"{API_BASE}/api/scenes/{scene_id}", timeout=5)
        r.raise_for_status()
        return True
    except Exception as e:
        st.error(f"Failed to delete scene: {e}")
        return False


# ---------------------------------------------------------------------------
# Additional mutation helpers
# ---------------------------------------------------------------------------

def api_create_project(title: str, description: str = "") -> int | None:
    try:
        r = requests.post(
            f"{API_BASE}/api/projects",
            json={"title": title, "description": description or None},
            timeout=5,
        )
        r.raise_for_status()
        return r.json()["id"]
    except Exception as e:
        st.error(f"Failed to create project: {e}")
        return None


def api_add_full_video(scene_id: int, video_id: int) -> bool:
    """Add the whole source video to a scene, the same as manual B-roll assignment."""
    try:
        r = requests.post(
            f"{API_BASE}/api/scenes/{scene_id}/clips/bulk",
            json={"video_ids": [video_id]},
            timeout=5,
        )
        r.raise_for_status()
        body = r.json()
        if body["failed"]:
            st.error(f"Could not add video: {body['failed'][0]['reason']}")
            return False
        if body["already_present"]:
            st.info("This video is already in the scene as a full-length clip.")
            return False
        return True
    except Exception as e:
        st.error(f"Failed to add video: {e}")
        return False


def api_detach_clip(clip_id: int) -> bool:
    try:
        r = requests.delete(f"{API_BASE}/api/scene-clips/{clip_id}", timeout=5)
        r.raise_for_status()
        return True
    except Exception as e:
        st.error(f"Failed to remove clip: {e}")
        return False


# ---------------------------------------------------------------------------
# Page layout
# ---------------------------------------------------------------------------

ss = st.session_state
ss.setdefault("project_id", None)
ss.setdefault("scene_id", None)
ss.setdefault("_last_editor_sid", None)

# ── load project list (cached 5s) ───────────────────────────────────────────
projects = fetch_projects()
proj_map  = {p["id"]: p for p in projects}

# Only reset if the API actually returned data and our project isn't in it.
# If projects is empty, that's likely an API failure — leave state alone.
if projects and ss["project_id"] not in proj_map:
    ss["project_id"] = projects[0]["id"]
    ss["scene_id"]   = None
elif not projects and ss["project_id"] is None:
    pass  # no projects exist yet, nothing to select

# ── load full selected project (uncached) ───────────────────────────────────
project   = fetch_project(ss["project_id"]) if ss["project_id"] else None
scenes    = project["scenes"] if project else []
scene_map = {s["id"]: s for s in scenes}

if ss["scene_id"] not in scene_map:
    ss["scene_id"] = None

# reset editor inputs when user switches to a different scene
if ss["scene_id"] != ss["_last_editor_sid"]:
    for k in ("editor_title", "editor_script", "editor_notes"):
        ss.pop(k, None)
    ss["_last_editor_sid"] = ss["scene_id"]

# ── TOP ROW: project selector | search ─────────────────────────────────────
proj_col, search_col = st.columns([1, 2])

with proj_col:
    st.subheader("Project")

    if not projects:
        st.info("No projects yet — create one below.")
    else:
        proj_ids    = [p["id"] for p in projects]
        proj_labels = [p["title"] for p in projects]
        cur_idx     = proj_ids.index(ss["project_id"]) if ss["project_id"] in proj_ids else 0

        chosen_idx = st.selectbox(
            "project",
            range(len(proj_labels)),
            format_func=lambda i: proj_labels[i],
            index=cur_idx,
            key="proj_selector",
            label_visibility="collapsed",
        )
        new_pid = proj_ids[chosen_idx]
        if new_pid != ss["project_id"]:
            ss["project_id"] = new_pid
            ss["scene_id"]   = None
            st.rerun()

        if project:
            if project.get("description"):
                st.caption(project["description"])
            n = len(scenes)
            st.caption(f"{n} scene{'s' if n != 1 else ''}")

    with st.expander("+ New Project"):
        np_title = st.text_input("Title", key="new_proj_title")
        np_desc  = st.text_input("Description (optional)", key="new_proj_desc")
        if st.button("Create Project", type="primary", key="btn_create_proj"):
            if not np_title.strip():
                st.warning("Enter a title.")
            else:
                new_pid = api_create_project(np_title.strip(), np_desc.strip())
                if new_pid:
                    ss["project_id"] = new_pid
                    ss["scene_id"]   = None
                    _refresh()

with search_col:
    st.subheader("Search Transcripts")
    w = st.text_input(
        "search_word", key="search_word",
        label_visibility="collapsed",
        placeholder="Type a word to search all transcripts...",
    ).strip().lower()

    if w:
        hits = qdf("""
            select tw.video_id, tw.start_s, tw.end_s, tw.word,
                   v.path, v.duration_s, v.sha256
            from transcript_words tw
            join videos v on v.id = tw.video_id
            where tw.word = :w
            order by tw.video_id desc, tw.start_s asc
            limit 100;
        """, {"w": w})

        if hits.empty:
            st.caption("No results.")
        else:
            scene_active = ss["scene_id"] is not None
            st.caption(
                f"{len(hits)} hit{'s' if len(hits) != 1 else ''}"
                + ("" if scene_active else "  —  select a scene to enable 'Add to scene'")
            )
            for i, hit in enumerate(hits.itertuples()):
                thumb_path = os.path.join(
                    THUMB_DIR, f"{hit.sha256}_hit_{int(float(hit.start_s)*100)}.jpg"
                )
                make_hit_thumb(hit.path, float(hit.start_s), thumb_path)

                ctx = qdf("""
                    select text from transcript_segments
                    where video_id = :vid
                      and start_s <= :t + 6 and end_s >= :t - 6
                    order by start_s asc limit 5;
                """, {"vid": int(hit.video_id), "t": float(hit.start_s)})
                ctx_text = " ".join(ctx["text"].tolist()) if not ctx.empty else "—"

                h_thumb, h_info, h_btns = st.columns([1, 4, 2])
                with h_thumb:
                    if os.path.exists(thumb_path):
                        st.image(thumb_path, width=80)
                with h_info:
                    st.caption(
                        f"**{os.path.basename(hit.path)}**  "
                        f"{hit.start_s:.1f}s → {hit.end_s:.1f}s"
                    )
                    st.caption(ctx_text)
                with h_btns:
                    if st.button("Preview",
                                 key=f"prev_{hit.video_id}_{i}_{int(hit.start_s*100)}"):
                        ps = max(0.0, float(hit.start_s) - 4.0)
                        pe = min(float(hit.duration_s), float(hit.end_s) + 4.0)
                        pp = os.path.join(
                            PREVIEW_DIR,
                            f"{hit.sha256}_word_{int(ps*100)}_{int(pe*100)}.mp4"
                        )
                        make_preview(hit.path, ps, pe, pp)
                        ss["preview_path"] = pp
                        st.rerun()

                    add_label = "Add to scene" if scene_active else "Select a scene first"
                    if st.button(add_label,
                                 key=f"add_{hit.video_id}_{i}_{int(hit.start_s*100)}",
                                 disabled=not scene_active):
                        if api_add_full_video(ss["scene_id"], int(hit.video_id)):
                            _refresh()

                st.divider()
    else:
        st.caption("Type a word above to search all transcripts.")

# inline video preview (shown between top and bottom rows when active)
if "preview_path" in ss and os.path.exists(ss["preview_path"]):
    with st.expander("Video Preview", expanded=True):
        pv_col, pv_close = st.columns([5, 1])
        with pv_col:
            st.video(ss["preview_path"])
        with pv_close:
            if st.button("Close"):
                ss.pop("preview_path", None)
                st.rerun()

st.divider()

# ── BOTTOM ROW: scene list | scene editor | assigned clips ─────────────────
if not project:
    st.info("Select or create a project above.")
    st.stop()

scenes_col, editor_col, clips_col = st.columns([1, 2, 1])

# ── Column 1: scene list ────────────────────────────────────────────────────
with scenes_col:
    st.subheader("Scenes")
    if not scenes:
        st.caption("No scenes yet.")
    else:
        for scene in scenes:
            sid        = scene["id"]
            clip_count = len(scene.get("clips", []))
            label      = f"{scene['scene_order'] + 1}. {scene['title']}"
            if clip_count:
                label += f"  [{clip_count}]"
            is_selected = ss["scene_id"] == sid
            if st.button(
                label,
                key=f"sel_{sid}",
                type="primary" if is_selected else "secondary",
                use_container_width=True,
            ):
                ss["scene_id"] = sid
                st.rerun()

    st.divider()
    with st.expander("+ Add Scene"):
        ns_title = st.text_input("Title", key=f"new_scene_title_{ss['project_id']}")
        if st.button("Create Scene", type="primary",
                     key=f"create_scene_{ss['project_id']}"):
            if not ns_title.strip():
                st.warning("Enter a title.")
            elif api_create_scene(ss["project_id"], ns_title.strip()):
                _refresh()

# ── Column 2: scene editor ──────────────────────────────────────────────────
with editor_col:
    st.subheader("Scene Editor")
    if not ss["scene_id"]:
        st.caption("Select a scene on the left.")
    else:
        scene = scene_map[ss["scene_id"]]
        sid   = scene["id"]
        idx   = scenes.index(scene)

        up_col, dn_col, _, del_col = st.columns([1, 1, 5, 1])
        with up_col:
            if st.button("up", disabled=(idx == 0), key=f"ed_up_{sid}",
                         help="Move up"):
                prev = scenes[idx - 1]
                api_update_scene(sid, sort_order=prev["scene_order"])
                api_update_scene(prev["id"], sort_order=scene["scene_order"])
                _refresh()
        with dn_col:
            if st.button("dn", disabled=(idx == len(scenes) - 1),
                         key=f"ed_dn_{sid}", help="Move down"):
                nxt = scenes[idx + 1]
                api_update_scene(sid, sort_order=nxt["scene_order"])
                api_update_scene(nxt["id"], sort_order=scene["scene_order"])
                _refresh()
        with del_col:
            if st.button("Del", key=f"ed_del_{sid}", help="Delete scene"):
                ss[f"confirm_del_{sid}"] = True

        if ss.get(f"confirm_del_{sid}"):
            st.warning(f'Delete "{scene["title"]}"? Cannot be undone.')
            yes_c, no_c, _ = st.columns([1, 1, 3])
            with yes_c:
                if st.button("Yes", type="primary", key=f"del_yes_{sid}"):
                    if api_delete_scene(sid):
                        ss.pop(f"confirm_del_{sid}", None)
                        ss["scene_id"] = None
                        _refresh()
            with no_c:
                if st.button("Cancel", key=f"del_no_{sid}"):
                    ss.pop(f"confirm_del_{sid}", None)
                    st.rerun()

        new_title  = st.text_input("Title",  value=scene["title"],
                                   key="editor_title")
        new_script = st.text_area("Script", value=scene.get("script_text") or "",
                                  key="editor_script", height=180)
        new_notes  = st.text_input("Notes", value=scene.get("notes") or "",
                                   key="editor_notes")

        if st.button("Save Scene", type="primary", key=f"ed_save_{sid}"):
            if api_update_scene(sid, title=new_title,
                                script_text=new_script, notes=new_notes):
                st.success("Saved.")
                _refresh()

# ── Column 3: assigned clips ────────────────────────────────────────────────
with clips_col:
    st.subheader("Assigned Clips")
    if not ss["scene_id"]:
        st.caption("Select a scene to see its clips.")
    else:
        scene = scene_map[ss["scene_id"]]
        clips = scene.get("clips", [])
        if not clips:
            st.caption("No clips yet. Search above and click 'Add to scene'.")
        else:
            for clip in clips:
                cid   = clip["id"]
                thumb = clip.get("thumbnail_url")
                if thumb:
                    local_path = thumb.replace("/thumbnails/", THUMB_DIR + "/")
                    if os.path.exists(local_path):
                        st.image(local_path, width=160)
                st.caption(
                    f"**{clip['clip_type']}**  "
                    f"{clip['start_seconds']:.1f}s → {clip['end_seconds']:.1f}s"
                )
                if clip.get("note"):
                    st.caption(clip["note"])
                if st.button("Remove", key=f"rm_{cid}"):
                    if api_detach_clip(cid):
                        _refresh()
                st.divider()
