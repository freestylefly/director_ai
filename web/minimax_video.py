"""Generate a storyboard video from text with MiniMax H3."""

import os
import tempfile
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx


MINIMAX_VIDEO_MODE = "MiniMax H3 (text to video)"
API_ORIGINS = {
    "global": "https://api.minimax.io",
    "cn": "https://api.minimaxi.com",
}


def generate_minimax_video(prompt, duration, ratio, output_dir, shot_number):
    key = os.getenv("MINIMAX_API_KEY", "").strip()
    origin = API_ORIGINS.get(os.getenv("MINIMAX_VIDEO_REGION", "global").lower())
    if not key or not origin:
        raise ValueError("Set MINIMAX_API_KEY and select global or cn for MINIMAX_VIDEO_REGION.")
    if not prompt.strip() or len(prompt) > 7000:
        raise ValueError("The MiniMax video prompt must contain 1 to 7000 characters.")
    if duration not in range(4, 16):
        raise ValueError("MiniMax H3 supports durations from 4 to 15 seconds.")
    if ratio not in ("21:9", "16:9", "4:3", "1:1", "3:4", "9:16"):
        raise ValueError("Select a supported aspect ratio for MiniMax H3.")

    payload = {
        "model": "MiniMax-H3",
        "content": [{"type": "text", "text": prompt}],
        "resolution": "2K",
        "duration": duration,
        "ratio": ratio,
    }
    with httpx.Client(base_url=origin, headers={"Authorization": f"Bearer {key}"}, timeout=60) as api:
        created = api.post("/v2/video_generation", json=payload)
        created.raise_for_status()
        task_id = created.json().get("task_id")
        if not isinstance(task_id, str) or not task_id:
            raise ValueError("MiniMax returned no video task ID.")
        deadline = time.monotonic() + 900
        while time.monotonic() < deadline:
            try:
                query = api.get(f"/v2/query/video_generation/{quote(task_id, safe='')}")
                query.raise_for_status()
            except httpx.HTTPError as exc:
                raise ValueError(f"Could not check MiniMax task {task_id}. Check its status before submitting again.") from exc
            task = query.json().get("task") or {}
            status = task.get("status")
            if status == "succeeded":
                url = (task.get("content") or {}).get("url")
                if not isinstance(url, str) or urlsplit(url).scheme != "https" or not urlsplit(url).hostname:
                    raise ValueError(f"MiniMax task {task_id} returned no HTTPS video URL.")
                break
            if status not in ("queued", "running"):
                raise ValueError(f"MiniMax task {task_id} ended with status {status!r}.")
            time.sleep(5)
        else:
            raise ValueError(f"MiniMax task {task_id} is still pending. Check its status before submitting again.")

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output_dir, prefix=f"shot_{shot_number:03d}_", suffix=".part", delete=False) as file:
        partial = Path(file.name)
    try:
        # Output URLs are signed. Keep the API credential on its own origin.
        with httpx.stream("GET", url, timeout=120) as response:
            response.raise_for_status()
            with partial.open("wb") as file:
                for chunk in response.iter_bytes():
                    file.write(chunk)
        if not partial.stat().st_size:
            raise ValueError(f"MiniMax task {task_id} returned an empty video.")
        destination = partial.with_suffix(".mp4")
        partial.replace(destination)
        return str(destination)
    except httpx.HTTPError as exc:
        raise ValueError(f"Could not download MiniMax task {task_id}. Its output can be retrieved again.") from exc
    finally:
        partial.unlink(missing_ok=True)
