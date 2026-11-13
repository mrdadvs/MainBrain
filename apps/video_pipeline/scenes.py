import re, subprocess

TIME_RE = re.compile(r"pts_time:([0-9]+\.[0-9]+)")

def detect_scene_cuts(video_path: str, threshold: float = 0.35) -> list[float]:
    cmd = [
        "ffmpeg", "-hide_banner", "-i", video_path,
        "-filter_complex", f"select='gt(scene,{threshold})',showinfo",
        "-f", "null", "-"
    ]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr)

    cuts = []
    for line in p.stderr.splitlines():
        m = TIME_RE.search(line)
        if m:
            cuts.append(float(m.group(1)))
    return sorted(set(cuts))

def build_scenes(duration_s: float, cuts: list[float], min_len: float = 1.5) -> list[tuple[float,float]]:
    pts = [0.0] + [c for c in cuts if 0.0 < c < duration_s] + [duration_s]
    scenes: list[tuple[float,float]] = []
    for a,b in zip(pts, pts[1:]):
        if (b-a) >= min_len:
            scenes.append((a,b))
    return scenes
