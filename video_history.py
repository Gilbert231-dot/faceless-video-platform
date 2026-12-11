"""
video_history.py — record every generated/uploaded video for the dashboard.

The workflow's upload step calls record_video() after each YouTube (and
eventually TikTok) upload, appending to video_history.json (most recent
first). dashboard/build_data.py folds it into data.json, and the dashboard
renders the 'Latest videos' panel from it. The state push ships the file
back to the repo on every run.
"""

import json
import os
import time

HISTORY_FILE = "video_history.json"
MAX_ENTRIES = 100


def _safe(text):
    """ASCII-safe for consoles that can't print emoji (Windows cp1252)."""
    return str(text).encode("ascii", "replace").decode("ascii")


def _upload_target(entries, video_file, video_id):
    """Index of the entry this upload belongs to, or None for a new one.

    The video id is authoritative: re-running the same upload must not add a second
    entry. Otherwise the render entry for the same file (it has no video_id yet, and it
    is where forge_render.py recorded the family) is the target. A file can have more
    than one id-less entry - a failed upload logs its own - so the family-carrying entry
    wins, and a failed entry is never the record a later upload belongs to.
    """
    for i, e in enumerate(entries):
        if e.get("video_id") == video_id:
            return i
    if not video_file:
        return None
    fallback = None
    for i, e in enumerate(entries):
        if e.get("video_id") or e.get("video_file") != video_file:
            continue
        if e.get("family"):
            return i
        if fallback is None and e.get("status") != "failed":
            fallback = i
    return fallback


def record_video(video_file, metadata=None, video_id=None, status="posted",
                 platform="youtube", url=None, error=None, publish_at=None,
                 family=None):
    """Append one video record. Never raises — a history hiccup must not
    fail the pipeline. Dedupes on video_id so re-runs don't duplicate.
    publish_at (ISO 8601 UTC) records a scheduled public time, if any.

    family is the forged family's folder name when the video was rendered from one
    (forge_render.py) rather than from the Reddit bank. It is the join key back to the
    accounts: performance_tracker.py updates entries in place and writes the same list
    back, so every later views/watch-time number stays attached to the family that made
    the video. It is written only when given, so an entry either names its family or
    carries no key at all.

    An upload (video_id set) that matches an existing entry is folded into it instead of
    appended: by video id when re-run, otherwise into the render entry for the same file,
    which is what carries `family` across the upload.
    """
    try:
        entries = []
        if os.path.exists(HISTORY_FILE):
            with open(HISTORY_FILE, encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    entries = data

        meta = metadata or {}
        entry = {
            "video_file": os.path.basename(video_file) if video_file else "",
            "title": meta.get("title") or (os.path.basename(video_file) if video_file else ""),
            "subreddit": meta.get("subreddit", ""),
            "platform": platform,
            "status": status,
            "video_id": video_id or "",
            "url": url or (f"https://youtu.be/{video_id}" if video_id else ""),
            "posted_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        if family:
            entry["family"] = family
        # Hook-strength score from the pipeline's hook_checker (0-100) -
        # carried into the dashboard so weak openers are visible at a glance.
        if meta.get("hook_score") is not None:
            entry["hook_score"] = meta["hook_score"]
        if error:
            entry["error"] = str(error)[:200]
        if publish_at:
            entry["publish_at"] = publish_at

        if video_id:
            # An upload arrives with a video id and no family; the render that produced
            # the file recorded the family and has no id yet. Attaching the id to that
            # entry - rather than inserting a second one - is what keeps later views and
            # watch time tied to the family that made the video.
            target = _upload_target(entries, entry["video_file"], video_id)
            if target is not None:
                merged = entries.pop(target)
                merged.update({"video_id": video_id, "platform": platform,
                               "status": status, "url": entry["url"],
                               "posted_at": entry["posted_at"]})
                if meta.get("title"):
                    merged["title"] = entry["title"]
                if meta.get("subreddit"):
                    merged["subreddit"] = entry["subreddit"]
                if entry.get("hook_score") is not None:
                    merged["hook_score"] = entry["hook_score"]
                if publish_at:
                    merged["publish_at"] = publish_at
                merged.pop("error", None)
                entry = merged
        entries.insert(0, entry)

        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(entries[:MAX_ENTRIES], f, indent=2, ensure_ascii=False)
        print(_safe(f"[video-history] recorded {status}: {entry['title'][:50]}"))
    except Exception as e:
        print(_safe(f"[video-history] WARNING: could not update {HISTORY_FILE}: {e}"))
