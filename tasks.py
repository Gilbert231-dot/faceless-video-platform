import os
import re
import glob
import json
import time
import datetime
import tempfile
import subprocess
from celery import Celery
from voiceover import generate_voiceover
from gender_detector import GenderDetector
from drive_clip_manager import get_next_segment, plan_footage
from broll_fetcher import fetch_gameplay_footage
from caption_utils import add_subtitles_to_video, build_caption_track
from generate_reddit_frame import generate_frame
from tts_clean import clean_for_tts
from reddit_story_loader import RedditStoryLoader
from video_compile import (compile_video, get_duration, EXTRACT_FACTOR,
                           FOOTAGE_MODE)
from reddit_fetcher import get_reddit_story_with_fallback
from script_gen import generate_story_script, adapt_reddit_story
from config import (FAST_MODE, DEBUG_MODE, USE_CAPTIONS, VOICE_SPEED, platform_tags,
                    AUTOMATION_PAUSED, automation_pause_reason,
                    require_automation_active)

# ElevenLabs Voice IDs
MALE_VOICE_ID = "loZFKb410q0XFUiYDx8U"  # Custom Gen Z voice
FEMALE_VOICE_ID = "CT97FgDtAHKczJP3Yl78"  # "Female yappy voice" (was Sarah: EXAVITQu4vr4xnSDxMaL)
DEFAULT_VOICE_ID = MALE_VOICE_ID

# Channel name shown on the animated reddit frame (the account name).
FRAME_USERNAME = "StoryLab"

# --- WHICH CARD OPENS THE VIDEO ---
# true  -> the animated hook card (generate_hook_frame.py): the channel
#          wordmark, the title, and an accent bar the renderer fills. No
#          reddit chrome and no engagement counters, because TikTok's
#          content check reads a screenshot of another platform's post as
#          unoriginal content, and an unchanging image as low quality.
# false -> the old reddit post mock-up as the intro (kept for instant
#          rollback; the thumbnail below uses that frame either way).
HOOK_INTRO = os.getenv("HOOK_INTRO", "True").lower() in ("true", "1", "yes")

# When unused stories fall to this many, the run warns loudly so the user
# refills the bank (fetch_stories.py on the laptop, or its weekly schedule).
STORY_REFILL_THRESHOLD = 100  # must match MIN_UNUSED in fetch_stories.py

# FIXED (3.6s video bug): a near-empty Reddit post ("Being gay is very
# frustrating. I am a gay man and And that's how it all went down.") adapted
# into an 18-word narration and rendered a 3.6-second video. Stories whose
# ADAPTED narration is shorter than MIN_NARRATION_CHARS are skipped and
# another story is picked instead. Measured rate is ~22 chars/sec of speech,
# so 600 chars ~= 27s of video - keeps short-but-watchable stories in
# (user: "reduce that to 600 chars not 1200") while still killing the
# near-empty 3.6s disasters.
MIN_NARRATION_CHARS = 600
MAX_STORY_ATTEMPTS = 5

# Initialize gender detector
gender_detector = GenderDetector(default_voice="male")

# Celery setup
app = Celery('tasks', broker='redis://localhost:6379/0', backend='redis://localhost:6379/0')

# Initialize the story loader
STORY_DATA_PATH = "reddit_stories"
# Use the environment variable if set, otherwise fallback to config
_debug_mode = os.environ.get('DEBUG_MODE', 'False').lower() == 'true'
story_loader = RedditStoryLoader(STORY_DATA_PATH, debug_mode=_debug_mode)


def save_metadata(video_path, title, subreddit_name, score=0, author="unknown",
                  thumbnail=None):
    """Save story metadata alongside the video for YouTube upload."""
    # NOTE: the Kevin MacLeod CC BY attribution is intentionally NOT added
    # to the description anymore (user request). CC BY technically asks for
    # credit, so keep this in mind if you ever re-enable it.
    # Hook-strength check: the title IS the first thing viewers hear (~2
    # seconds), so score it against proven viral patterns (never fails).
    # Score the CLEAN title (labels stripped) — that's what the narrator
    # actually speaks; "[TEST]" / "[FULL STORY]" are upload labels, not part
    # of the hook.
    hook_score = None
    try:
        from hook_checker import score_opening
        hook_title = title
        for _label in ("[TEST] ", "[FULL STORY] "):
            if hook_title.startswith(_label):
                hook_title = hook_title[len(_label):]
                break
        hook_result = score_opening(hook_title, verbose=False)
        hook_score = hook_result["score"]
    except Exception:
        hook_score = None
    metadata = {
        "title": title,
        "subreddit": subreddit_name,
        "score": score,
        "author": author,
        "hook_score": hook_score,
        "title": title,
        "subreddit": subreddit_name,
        "score": score,
        "author": author,
        "description": f"Story from r/{subreddit_name}\n\n{title}\n\nSubscribe for more Reddit stories! 🔔",
        # YouTube tags: plain words (no '#') — the exact list the API needs.
        "tags": platform_tags("youtube", subreddit_name),
        # Facebook hashtags for the description (build_description reads this).
        "facebook_tags": platform_tags("facebook", subreddit_name),
        # TikTok hashtags for the caption — keyed tiktok_tags so the manual
        # uploader knows which list to paste on tiktok.com.
        "tiktok_tags": platform_tags("tiktok", subreddit_name),
        "video_path": video_path,
        # Custom thumbnail (1280x720 JPEG) matching the reddit-card intro;
        # the YouTube uploader calls thumbnails().set with it when present.
        "thumbnail": thumbnail,
    }
    metadata_path = video_path.replace(".mp4", "_metadata.json")
    with open(metadata_path, "w") as f:
        json.dump(metadata, f, indent=2)
    print(f"   📝 Metadata saved: {metadata_path}")

    # TikTok manual-upload companion file (ships in the artifact zip): when
    # the user uploads the video by hand on tiktok.com, this JSON gives the
    # exact caption + settings to use — same caption the API would post
    # (kept in sync with tiktok_uploader.build_caption).
    hashtags = platform_tags("tiktok", subreddit_name)
    suggested_slot = _next_tiktok_slot()
    # The TikTok companion file is for MANUAL uploads the user might post
    # publicly — never carry the [TEST] marker there (same rule as the reddit
    # card). The YouTube metadata.json above keeps it, since test uploads are
    # private and labeled. [FULL STORY] stays — real videos carry that label
    # on every platform.
    tiktok_title = title
    if tiktok_title.startswith("[TEST] "):
        tiktok_title = tiktok_title[len("[TEST] "):]
    tiktok_meta = {
        "video_file": os.path.basename(video_path),
        "title": tiktok_title,
        "subreddit": subreddit_name,
        "score": score,
        "author": author,
        # Copy this whole caption into TikTok's "Caption" box.
        "caption": f"{tiktok_title}\n\n{' '.join(hashtags)}",
        "hashtags": hashtags,
        # Same list under the key you asked for, so it's easy to spot in the
        # artifact zip (tiktok_tags) alongside the YouTube-style metadata.
        "tiktok_tags": hashtags,
        "upload_settings": {
            "visibility": "Only me (private) — switch to Public after you review",
            "ai_generated_content_label": "ON — required (AI voiceover)",
            "allow_comments": True,
            "allow_duet": False,
            "allow_stitch": False,
        },
        "schedule": {
            "cadence": "4 posts per day",
            "suggested_post_time_utc": suggested_slot.strftime("%Y-%m-%d %H:%M UTC"),
            "slots_utc": _tiktok_slot_times(),
            "max_ahead_days": 10,
            "note": ("Times are UTC — TikTok Studio shows your LOCAL time, so convert "
                     "before scheduling. Max 10 days ahead. If two files suggest "
                     "the same slot, push the second to the next slot."),
        },
    }
    tiktok_path = video_path.replace(".mp4", "_tiktok.json")
    with open(tiktok_path, "w", encoding="utf-8") as f:
        json.dump(tiktok_meta, f, indent=2, ensure_ascii=False)
    print(f"   📝 TikTok metadata saved: {tiktok_path} (suggested slot: {tiktok_meta['schedule']['suggested_post_time_utc']})")
    return metadata_path


# ============================================================
# TIKTOK SCHEDULE SUGGESTIONS (2 posts/day, tracked across runs)
# ============================================================

# State file (committed like used_story_ids.json) so every new video gets the
# NEXT free slot of a twice-a-day cadence instead of colliding with earlier
# videos. The runner is on UTC, so slots are UTC — TikTok Studio shows local
# time, and the JSON says to convert.
TIKTOK_SCHEDULE_STATE = "tiktok_schedule_state.json"


def _tiktok_slot_times():
    """The four post slots per day (UTC). Override with TIKTOK_SCHEDULE_TIMES,
    e.g. "14:00,18:00,22:00,02:00" in the workflow env."""
    raw = os.environ.get("TIKTOK_SCHEDULE_TIMES", "14:00,18:00,22:00,02:00")
    slots = [t.strip() for t in raw.split(",") if t.strip()]
    return slots or ["14:00", "18:00", "22:00", "02:00"]


def _next_tiktok_slot():
    """Return the next suggested publish datetime (UTC) for a new video."""
    slots = _tiktok_slot_times()
    idx = 0
    try:
        if os.path.exists(TIKTOK_SCHEDULE_STATE):
            with open(TIKTOK_SCHEDULE_STATE, encoding="utf-8") as f:
                idx = int(json.load(f).get("next_index", 0))
    except Exception:
        pass
    now = datetime.datetime.now(datetime.timezone.utc)
    idx0 = idx
    candidate = None
    while idx < idx0 + 60:
        slot = slots[idx % len(slots)]
        try:
            hh, mm = slot.split(":")
            day = now.date() + datetime.timedelta(days=idx // len(slots))
            candidate = datetime.datetime(day.year, day.month, day.day,
                                          int(hh), int(mm), tzinfo=datetime.timezone.utc)
        except ValueError:
            candidate = now + datetime.timedelta(days=1)
        if candidate > now + datetime.timedelta(hours=1):
            break
        idx += 1
    try:
        with open(TIKTOK_SCHEDULE_STATE, "w", encoding="utf-8") as f:
            json.dump({"next_index": idx + 1}, f)
    except Exception:
        pass
    return candidate or (now + datetime.timedelta(days=1))

def clean_script_for_tts(text):
    """Clean the script before sending to ElevenLabs.

    Delegates to tts_clean.clean_for_tts (the single source of truth):
      * "ale" -> "" (narrator says nothing wherever it appears)
      * casual speech normalized to natural phrases ("gonna" -> "going to")
      * Reddit acronyms spoken out ("AITAH" -> "Am I the jerk")
      * markdown/"[TEST]"-style artifacts stripped (no "asterisk asterisk")
      * "I'm" -> "I am" (deterministic glottal-stop "ale" fix)
    Also applied inside generate_voiceover as the last line before synthesis.
    """
    return clean_for_tts(text)

# ============================================================
# HELPER: CLEANUP INTERMEDIATE FILES
# ============================================================

def cleanup_intermediate_files(base_path):
    """Delete intermediate files created during captioning."""
    print(f"   🗑️ Cleaning up intermediate files for: {os.path.basename(base_path)}")
    
    patterns = [
        f"{base_path}.mp4",                    # Original video (no captions)
        f"{base_path}_extracted.mp3",          # Extracted audio
        f"{base_path}_extracted.srt",          # SRT file
        f"{base_path}_captioned_*.mp4.tmp",    # Temp files
    ]
    
    deleted_count = 0
    for pattern in patterns:
        for f in glob.glob(pattern):
            if os.path.exists(f) and os.path.isfile(f):
                try:
                    os.remove(f)
                    print(f"      🗑️ Deleted: {os.path.basename(f)}")
                    deleted_count += 1
                except Exception as e:
                    print(f"      ⚠️ Could not delete: {os.path.basename(f)} - {e}")
    
    if deleted_count == 0:
        print("      ℹ️ No intermediate files found to clean up")


def final_cleanup(video_path):
    """Delete all extracted and temporary files associated with the final video."""
    base = video_path.replace(".mp4", "")
    patterns = [
        f"{base}_extracted.mp3",
        f"{base}_extracted.srt",
        f"{base}_captioned_*.mp4.tmp",
    ]
    for pattern in patterns:
        for f in glob.glob(pattern):
            if os.path.exists(f) and os.path.isfile(f):
                try:
                    os.remove(f)
                except:
                    pass


# ============================================================
# HELPER: CONCATENATE CLIPS
# ============================================================

def concat_clips(clip_paths, output_path):
    """Concatenate multiple MP4 clips using FFmpeg's concat demuxer."""
    if len(clip_paths) == 1:
        subprocess.run(['ffmpeg', '-y', '-i', clip_paths[0], '-c', 'copy', output_path], check=True)
        return output_path

    list_file = tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False)
    for clip in clip_paths:
        list_file.write(f"file '{os.path.abspath(clip)}'\n")
    list_file.close()

    cmd = [
        'ffmpeg', '-y',
        '-f', 'concat',
        '-safe', '0',
        '-i', list_file.name,
        '-c', 'copy',
        output_path
    ]
    subprocess.run(cmd, check=True)
    os.unlink(list_file.name)
    return output_path


# ============================================================
# TASK: generate_single_video
# ============================================================

def generate_single_video(title, script, part_label=None, topic=None,
                          include_title_in_script=True, subreddit=None,
                          voice_id=None, intro_frame=None):
    """Generate a single video with proper Part 1/Part 2 voiceover handling."""

    # THE SPEND CHOKE POINT: this is the first thing every render path (the
    # Reddit task, the batch task, the fallback task) calls, and the voiceover
    # below is where ElevenLabs money is actually spent. Refuse here.
    require_automation_active()

    # Build the script with proper Part handling
    if part_label == "Part 2":
        full_script = f"{part_label}. {title}. {script}"
        print(f"   📝 Part 2 script: '{part_label}. {title}'")
    elif include_title_in_script:
        full_script = f"{title}. {script}"
        print(f"   📝 Prepended title to script: '{title}'")
    else:
        full_script = script
    
    # --- CLEAN THE SCRIPT FOR TTS (fix "I'm ale" and other glitches) ---
    # clean_script_for_tts expands "I'm" -> "I am" (deterministic "ale" fix)
    # and strips stray "ale" fillers; the caption step merges the whispered
    # "I am" cues back to "I'm" so on-screen captions look unchanged.
    full_script = clean_script_for_tts(full_script)

    # --- HOOK-STRENGTH CHECK (first ~2 seconds of narration) ---
    # The title is spoken FIRST, so it IS the spoken hook. Score it against
    # proven viral opening patterns; warn but NEVER fail the run.
    hook_score = None
    try:
        from hook_checker import _opening_of, score_opening
        opening = _opening_of(full_script)
        hook_result = score_opening(opening)
        hook_score = hook_result["score"]
        if hook_score < 25:
            print("   ⚠️ Weak hook - consider a stronger title next time.")
    except Exception as e:
        print(f"   ⚠️ Hook check skipped: {e}")

    audio_path, _ = generate_voiceover(full_script, voice_id=voice_id)
    print(f"🎙️ Voiceover saved to: {audio_path}")

    audio_duration = get_duration(audio_path)

    # --- CAPTION TRACK (built BEFORE the render) ---
    # The background render burns the captions inside its own single encode,
    # so the SRT has to exist first. Same whisper transcription the separate
    # caption pass used to run — just earlier, and the delivered file keeps
    # the render's CRF 15 veryslow quality instead of being re-encoded after.
    caption_srt = None
    if USE_CAPTIONS:
        print("\n📝 Building caption track...")
        caption_srt = build_caption_track(
            audio_path=audio_path,
            whisper_model="base",   # more accurate word-by-word captions
            speed_factor=VOICE_SPEED,
        )

    # FIXED: compile_video() uses EXTRACT_FACTOR x the audio length of footage.
    # Supplying only 1x meant the sped-up video ended BEFORE the narration and
    # -shortest cut the last ~30% of every story. Supply the exact amount the
    # compiler needs (same constant, always in sync).
    footage_spans = None
    if FOOTAGE_MODE == "staged":
        # Explicit rollback to the legacy 4K batched extraction.
        segment_path = get_next_segment(audio_duration * EXTRACT_FACTOR)
        print(f"🎬 Using staged segment: {segment_path}")
        video_paths = [segment_path]
    else:
        print("\n🎞️ Planning footage (no re-encode)...")
        footage = plan_footage(audio_duration * EXTRACT_FACTOR)
        footage_spans = footage["spans"]
        video_paths = [s["path"] for s in footage_spans]

    final_video_path, final_audio_path = compile_video(
        video_paths=video_paths,
        audio_path=audio_path,
        script=full_script,
        subtitle_path=caption_srt,
        intro_frame=intro_frame,
        title=title,
        part_label=part_label,
        voice_id=voice_id,
        footage_spans=footage_spans,
        burn_captions=USE_CAPTIONS,
        output_name_captioned=bool(caption_srt),
    )
    
    # Returns (video, raw_voiceover, final_audio_track). The final audio is
    # the sped-up + music track actually inside the video — the caption step
    # uses it so the burned-in captions stay in sync with the narrator.
    return final_video_path, audio_path, final_audio_path


# ============================================================
# TASK: generate_video_from_reddit
# ============================================================

@app.task
def generate_video_from_reddit(subreddit=None, mark_used=True, force_real=False):
    """Generate a video using real Reddit stories from your local data."""
    if AUTOMATION_PAUSED:
        print("\u23f8\ufe0f " + automation_pause_reason())
        return {"status": "paused", "detail": automation_pause_reason()}
    try:
        if DEBUG_MODE:
            print("\n🔬 DEBUG MODE ACTIVE")
            print("   ⚠️ Stories will NOT be marked as used")
            print("   🏷️ Titles will have [TEST] prefix")
            print("   📂 Using debug data copy\n")
        else:
            print("\n🚀 PRODUCTION MODE ACTIVE")
            print("   ✅ Stories will be marked as used after generation\n")
        
        stats = story_loader.get_stats()
        print(f"📊 Available stories: {stats['unused_stories']} unused out of {stats['total_stories']} total")
        
        if stats['unused_stories'] <= STORY_REFILL_THRESHOLD:
            print("\n⚠️⚠️  STORY BANK LOW — only "
                  f"{stats['unused_stories']} unused stories left!")
            print("    Run 'python fetch_stories.py' on your laptop (or wait for its")
            print("    weekly schedule) to auto-refill before the bank runs dry.\n")
        
        if stats['unused_stories'] == 0:
            return {
                "status": "error",
                "detail": "No unused stories available! Run story_manager.py to add more stories."
            }
        
        # --- PICK A STORY LONG ENOUGH FOR A REAL VIDEO ---
        # FIXED (3.6s video bug): retry until the ADAPTED narration is long
        # enough to render a proper short. Skipped stories are NOT marked
        # used, so they stay in the bank for the refill/filtering later.
        story = None
        for attempt in range(MAX_STORY_ATTEMPTS):
            story = story_loader.get_random_story(subreddit, force_real=force_real)
            if not story:
                return {
                    "status": "error",
                    "detail": f"No unused stories available in {'r/' + subreddit if subreddit else 'any subreddit'}"
                }
            
            title = story.get('title', 'No Title')
            raw_text = story.get('story', '')
            subreddit_name = story.get('subreddit', 'unknown')
            story_id = story.get('story_id') or story.get('id', 'unknown')
            score = story.get('score', 0)
            author = story.get('author', 'unknown')
            
            # --- ADAPT REDDIT STORY (Generate Hook + Normalize Slang) ---
            print(f"\n🪝 Generating hook and normalizing slang...")
            adapted = adapt_reddit_story(title, raw_text, use_hook=True)
            
            hook = adapted.get('hook')
            normalized_title = adapted.get('normalized_title')
            story_text = adapted['script']
            
            if len(story_text) >= MIN_NARRATION_CHARS:
                print(f"   ✅ Story narration {len(story_text)} chars (≥ {MIN_NARRATION_CHARS})")
                break
            
            print(f"   ⏭️ Story too short to narrate ({len(story_text)} chars < "
                  f"{MIN_NARRATION_CHARS}) — picking another story "
                  f"(attempt {attempt + 2}/{MAX_STORY_ATTEMPTS})")
            story = None
        
        if story is None:
            return {
                "status": "error",
                "detail": (f"No story long enough to narrate (min {MIN_NARRATION_CHARS} "
                           f"chars) after {MAX_STORY_ATTEMPTS} attempts")
            }
        
        if hook:
            title = hook
            print(f"   🪝 Hook: {hook}")
        else:
            title = normalized_title or title
        
        # Title labels: test runs are marked [TEST], production runs are
        # marked [FULL STORY] (every video now contains the entire story in
        # one part). Guard against double-prefixing: strip any existing label
        # first (a "[TEST] [TEST] ..." title shipped once — the label must
        # apply exactly once, no matter what the hook/bank produced).
        _TITLE_LABELS = ("[TEST] ", "[FULL STORY] ")
        # Strip EVERY leading label (a "[TEST] [TEST] ..." title shipped
        # once) so the new label applies exactly once.
        while True:
            for _label in _TITLE_LABELS:
                if title.startswith(_label):
                    title = title[len(_label):]
                    break
            else:
                break
        if DEBUG_MODE:
            title = f"[TEST] {title}"
        else:
            title = f"[FULL STORY] {title}"
        
        print(f"   📝 Normalized title: {title}")
        
        # The reddit card (intro overlay + thumbnail) shows the CLEAN story
        # title — the [TEST] / [FULL STORY] labels belong on the upload title
        # ONLY, never inside the frame. (tts_clean.py already stops the
        # narrator from speaking them; this stops them from being drawn into
        # the card too.)
        frame_title = title
        while True:
            for _label in _TITLE_LABELS:
                if frame_title.startswith(_label):
                    frame_title = frame_title[len(_label):]
                    break
            else:
                break
        
        # --- GENDER DETECTION ---
        detected_gender = gender_detector.detect_gender(
            username=author,
            subreddit=subreddit_name,
            story_text=story_text
        )
        
        selected_voice = gender_detector.get_voice_by_gender(
            gender=detected_gender,
            female_voice_id=FEMALE_VOICE_ID,
            male_voice_id=MALE_VOICE_ID
        )
        
        voice_display = "Female yappy voice (Female)" if detected_gender == 'female' else "Brian (Male)"
        if detected_gender is None:
            voice_display = "Brian (Male - Default)"
        
        print(f"\n🎤 VOICE SELECTION:")
        print(f"   👤 Author: {author}")
        print(f"   📂 Subreddit: {subreddit_name}")
        print(f"   🎯 Detected gender: {detected_gender if detected_gender else 'Unknown (using default)'}")
        print(f"   🎙️ Selected voice: {voice_display}")
        
        # --- COMMENT EXTRACTION ---
        comment_script = story.get('comment_script', '')
        
        if not comment_script and 'top_comments' in story and story['top_comments']:
            from script_gen import build_comment_script
            comments = story['top_comments']
            if comments:
                comment_script, reason = build_comment_script(
                    comments=comments,
                    max_comment_length=500,
                    max_comments=2
                )
                print(f"   💬 {reason}")

        if not comment_script and 'comments' in story and story['comments']:
            comments = story['comments']
            if isinstance(comments, list) and comments:
                from script_gen import build_comment_script
                comment_script, reason = build_comment_script(
                    comments=comments,
                    max_comment_length=600,
                    max_comments=2
                )
                print(f"   💬 {reason} (from 'comments' field)")

        if not comment_script:
            print(f"   💬 No valid comments found - skipping comments for this video")
        
        #--- FULL STORY, ONE VIDEO ---
        # Every video consumes the ENTIRE story in a single part (user
        # request): no more Part 1/Part 2 splitting, even for long stories.
        # The adapter (script_gen.adapt_reddit_story) already returns the
        # complete story; here we just append the comment script.

        # Strip Part 1/Part 2 labels so viewers never hear them (safety net)
        from script_gen import strip_part_labels
        story_text = strip_part_labels(story_text)

        part1_script = f"{story_text} {comment_script}" if comment_script else story_text
        part2_script = None
        part_count = 1
        print(f"   📝 Full story in 1 video ({len(part1_script)} chars)")
        
        print(f"\n📖 Generating video from r/{subreddit_name}")
        print(f"   📝 Title: {title}")
        print(f"   📝 Story length: {len(story_text)} chars")
        print(f"   🆔 Story ID: {story_id}")
        print(f"   👤 Author: {author}")
        print(f"   ⭐ Score: {score}")
        print(f"   📊 Parts: {part_count}")
        print(f"   🎙️ Voice: {voice_display}")
        
        if DEBUG_MODE:
            print(f"   🔬 This is a TEST video - story will NOT be consumed")
        else:
            print(f"   🚀 This is a PRODUCTION video - story will be marked as used")
        
        # ----- ANIMATED REDDIT FRAME (the intro card) -----
        # The reddit post card is drawn with the REAL story data (subreddit,
        # title, score, comments) and overlaid on the start of every part
        # while the narrator says the title. It's generated once per story
        # and reused by both parts (the same title opens both voiceovers).
        frame_path = None
        try:
            # FIXED (frame never appeared): the story bank stores 'comments'
            # as an INT count (not a list of comment dicts), so
            # len(story['comments']) threw TypeError on EVERY story, the
            # exception was silently swallowed, and every video shipped with
            # no intro card and no thumbnail. Handle both shapes: a list ->
            # use its length, an int -> use it directly.
            def _count_comments(story):
                for key in ("top_comments", "comments"):
                    v = story.get(key)
                    if isinstance(v, list):
                        return len(v)
                    if isinstance(v, int):
                        return v
                return None

            comment_count = _count_comments(story)
            frame_dir = os.environ.get('OUTPUT_DIR', '.')
            if not os.path.exists(frame_dir):
                frame_dir = '.'
            frame_path = os.path.join(
                frame_dir, f"reddit_frame_{int(time.time())}.png")
            generate_frame(
                title=frame_title,
                subreddit=subreddit_name,
                username=FRAME_USERNAME,
                score=score,
                comments=comment_count,
                out_path=frame_path,
            )
        except Exception as e:
            # FIXED (silent-failure bug): this print used to go to STDOUT, which
            # the workflow pipes through `tail -1`, so a frame failure vanished
            # from the log — the run shipped videos with NO intro card and NO
            # thumbnail and nobody could tell why. Stderr is NOT piped, so the
            # failure is now visible in the Actions log. The video still
            # generates (frame is an enhancement, not the story), but we can
            # see exactly why it's missing.
            import sys
            import traceback
            print("   ❌ REDDIT FRAME GENERATION FAILED — videos will have NO intro card:", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            print(f"   ⚠️ Reddit frame generation failed (continuing without it): {e}")
            frame_path = None

        # ----- ANIMATED HOOK CARD (the intro the video actually opens on) -----
        # Written to a temp dir, NOT to output/: the artifact step collects
        # output/*.json, so a sidecar there would ship inside the download
        # zip beside the videos. The reddit frame above stays in output/ -
        # the thumbnail composite still uses it.
        intro_frame_path = frame_path
        if HOOK_INTRO:
            try:
                from generate_hook_frame import generate_hook_frame
                hook_dir = tempfile.mkdtemp(prefix="hook_card_")
                hook_path = os.path.join(hook_dir, "hook_card.png")
                hook_geo = generate_hook_frame(title=frame_title, out_path=hook_path)
                intro_frame_path = hook_path
                print(f"   \U0001f3ac Hook card ready: {hook_geo['title_lines']} "
                      f"title line(s), {hook_geo['canvas_w']}x{hook_geo['canvas_h']}, "
                      f"accent bar {hook_geo['bar']['w']}px")
            except Exception as e:
                # The card is the hook, not the story: fall back to the card
                # we already have rather than failing the run, but say so.
                import traceback
                print("   \u274c HOOK CARD GENERATION FAILED - falling back to the reddit frame")
                traceback.print_exc()
                intro_frame_path = frame_path

        # ----- GENERATE THE VIDEO -----
        print("\n🎬 GENERATING VIDEO...")
        video_path_1, audio_path_1, final_audio_1 = generate_single_video(
            title=title,
            script=part1_script,
            part_label=None,
            topic=title,
            include_title_in_script=True,
            subreddit=subreddit_name,
            voice_id=selected_voice,
            intro_frame=intro_frame_path
        )
        print(f"✅ Video ready: {video_path_1}")
        
        # ----- ADD CAPTIONS -----
        # Normally the captions are ALREADY burned inside the background render
        # (see compile_video): when it burns them it names the output
        # "*_captioned_*", and re-encoding the finished video again here would
        # undo the CRF 15 veryslow quality we just paid for. This separate pass
        # survives only as a fallback for when the in-render burn failed.
        if USE_CAPTIONS and "_captioned_" in os.path.basename(video_path_1):
            print("\n💬 Captions already burned inside the render "
                  "— skipping the separate caption pass")
        elif USE_CAPTIONS:
            print("\n🎬 ADDING CAPTIONS (fallback pass — the in-render burn did not run)...")
            try:
                captioned_path = add_subtitles_to_video(
                    video_path=video_path_1,
                    audio_path=audio_path_1,       # raw voiceover -> whisper transcribes this
                    mux_audio_path=final_audio_1,  # exact audio in the video (sped + music)
                    output_path=video_path_1.replace(".mp4", f"_captioned_{int(time.time())}.mp4"),
                    whisper_model="base",   # more accurate word-by-word captions
                    font_size=16,  # smaller captions (user request) — scaled per frame height
                    speed_factor=VOICE_SPEED,  # timestamps map exactly onto the sped-up audio
                    bold=True,
                    alignment=10,
                    margin_v=90
                )
                
                # Check if a NEW file was created
                if captioned_path and captioned_path != video_path_1 and os.path.exists(captioned_path) and os.path.getsize(captioned_path) > 1000000:
                    base_name = video_path_1.replace(".mp4", "")
                    cleanup_intermediate_files(base_name)
                    video_path_1 = captioned_path
                    print(f"✅ Captions added: {video_path_1}")
                else:
                    print(f"⚠️ Captioning didn't produce a new file, keeping original")
                    # Ensure we delete the extracted files anyway
                    base_name = video_path_1.replace(".mp4", "")
                    final_cleanup(base_name)
            except Exception as e:
                print(f"⚠️ Captioning failed: {e}")
                print("   Keeping original video without captions")
                # Clean up extracted files
                base_name = video_path_1.replace(".mp4", "")
                final_cleanup(base_name)
            finally:
                # The processed audio was already muxed into the video (or the
                # original kept) — free the temp file either way.
                if final_audio_1 and os.path.exists(final_audio_1) and final_audio_1 != audio_path_1:
                    os.remove(final_audio_1)
        
        # ----- PART 2 REMOVED (single full-story video per run) -----
        # Every video consumes the whole story in one part now (user
        # request) — no Part 2 generation or captions. video_path_2 stays
        # None so the return dict and the workflow's upload globs stay
        # unchanged.
        video_path_2 = None

        # ----- SAVE METADATA FOR THE YOUTUBE UPLOAD STEP -----
        print("\n📝 SAVING VIDEO METADATA...")
        # Custom thumbnail matching the reddit-card intro: a still from the
        # video (blurred background) + the sharp card. One per video, so the
        # YouTube custom thumbnail shows the exact intro frame.
        def _make_thumb(video_path):
            """Generate a YouTube thumbnail. Tries the fancy PIL composite first,
            falls back to a simple ffmpeg frame grab if that fails."""
            import traceback
            import subprocess as _sp

            thumb_path = video_path.replace(".mp4", "_thumb.jpg")

            # --- Attempt 1: full PIL composite (card + background) ---
            if frame_path and os.path.exists(frame_path):
                try:
                    from make_thumbnail import _make_thumbnail as _mt
                    _mt(video_path, frame_path, thumb_path)
                    if os.path.exists(thumb_path) and os.path.getsize(thumb_path) > 1000:
                        print(f"   🖼️ Thumbnail OK (PIL composite): {thumb_path} ({os.path.getsize(thumb_path)} bytes)")
                        return thumb_path
                    print("   ⚠️ PIL composite produced empty/thin file, trying fallback...")
                except Exception as e:
                    print(f"   ⚠️ PIL composite failed: {e}")
                    traceback.print_exc()
            else:
                print(f"   ⚠️ frame_path missing ({frame_path}), trying fallback...")

            # --- Attempt 2: simple ffmpeg frame grab ---
            try:
                # Grab a frame at 3 seconds (the intro card is visible there)
                r = _sp.run(
                    ["ffmpeg", "-y", "-ss", "3", "-i", video_path,
                     "-frames:v", "1",
                     "-vf", "scale=1080:-1",
                     "-q:v", "2", thumb_path],
                    capture_output=True, timeout=30,
                )
                if r.returncode == 0 and os.path.exists(thumb_path) and os.path.getsize(thumb_path) > 1000:
                    print(f"   🖼️ Thumbnail OK (ffmpeg fallback): {thumb_path} ({os.path.getsize(thumb_path)} bytes)")
                    return thumb_path
                print(f"   ⚠️ ffmpeg fallback failed (rc={r.returncode}): {r.stderr.decode()[:200]}")
            except Exception as e:
                print(f"   ⚠️ ffmpeg fallback exception: {e}")

            print("   ❌ Thumbnail generation failed completely")
            return None

        thumb_1 = _make_thumb(video_path_1)
        save_metadata(video_path_1, title, subreddit_name, score, author, thumb_1)

        # Mark the story as used (only in production mode)
        marked = False
        if mark_used and not DEBUG_MODE:
            marked = story_loader.mark_story_used(story_id)
        elif DEBUG_MODE:
            print(f"   🔬 DEBUG: Story {story_id} was NOT marked as used")
        
        return {
            "status": "success",
            "part_1_url": video_path_1,
            "part_2_url": video_path_2,
            "part_count": part_count,
            "story_id": story_id,
            "title": title,
            "subreddit": subreddit_name,
            "author": author,
            "score": score,
            "has_comments": bool(comment_script),
            # Same shape-tolerant count as the frame (comments may be a list
            # or an int in the bank).
            "comment_count": (lambda v: len(v) if isinstance(v, list) else (v if isinstance(v, int) else 0))(
                story.get('top_comments', story.get('comments'))
            ),
            "debug_mode": DEBUG_MODE,
            "marked_used": marked,
            "detected_gender": detected_gender,
            "voice_used": selected_voice,
            "captions_added": bool(USE_CAPTIONS)
        }
        
    except Exception as e:
        print(f"❌ ERROR: {e}")
        import traceback
        traceback.print_exc()
        return {"status": "error", "detail": str(e)}


# ============================================================
# TASK: generate_videos_batch
# ============================================================

@app.task
def generate_videos_batch(subreddit=None, count=5, force_real=False):
    """Generate multiple videos in one go."""
    if AUTOMATION_PAUSED:
        print("\u23f8\ufe0f " + automation_pause_reason())
        return {"status": "paused", "detail": automation_pause_reason(),
                "total_attempted": 0, "total_generated": 0, "results": []}
    print(f"\n📦 BATCH GENERATION: {count} videos")
    print(f"   Debug mode: {'ON (stories safe)' if DEBUG_MODE else 'OFF (stories consumed)'}")
    print(f"   Captions: {'ON' if USE_CAPTIONS else 'OFF'}")
    
    results = []
    successful = 0
    
    for i in range(count):
        print(f"\n{'='*50}")
        print(f"🎬 Generating video {i+1}/{count}")
        print('='*50)
        
        result = generate_video_from_reddit(subreddit, mark_used=True, force_real=force_real)
        results.append(result)
        
        if result.get('status') == 'success':
            successful += 1
        else:
            print(f"⚠️ Stopped early due to error: {result.get('detail')}")
            break
    
    return {
        "status": "success",
        "total_attempted": count,
        "total_generated": successful,
        "debug_mode": DEBUG_MODE,
        "captions_enabled": USE_CAPTIONS,
        "results": results
    }


# ============================================================
# TASK: generate_video (Original - Keep for fallback)
# ============================================================

@app.task
def generate_video(topic=None, subreddit=None, use_reddit=False):
    """Original task - kept for compatibility."""
    if AUTOMATION_PAUSED:
        print("\u23f8\ufe0f " + automation_pause_reason())
        return {"status": "paused", "detail": automation_pause_reason()}
    try:
        if use_reddit:
            used_subreddit, title, raw_story = get_reddit_story_with_fallback()
            print(f"📖 Fetched Reddit post from r/{used_subreddit}: {title}")
            adapted = adapt_reddit_story(title, raw_story)
            part_count = adapted['part_count']
            part1_script = adapted['script']
            part2_script = adapted.get('part2_script', None)
            print(f"📝 Part 1: {len(part1_script)} words")
            if part2_script:
                print(f"📝 Part 2: {len(part2_script)} words")
            subreddit_name = used_subreddit
        else:
            part1_script = generate_story_script(topic)
            title = topic
            part_count = 1
            part2_script = None
            subreddit_name = topic if topic else "AITAH"
        
        print("🎬 GENERATING PART 1...")
        # FIXED: unpack the (video, voiceover, final_audio) tuple
        video_path_1, audio_path_1, _final_audio_1 = generate_single_video(
            title=title,
            script=part1_script,
            part_label="Part 1" if part_count == 2 else None,
            topic=topic,
            include_title_in_script=True,
            subreddit=subreddit_name
        )
        print(f"✅ Part 1 ready: {video_path_1}")
        
        video_path_2 = None
        if part2_script:
            print("🎬 GENERATING PART 2...")
            video_path_2, audio_path_2, _final_audio_2 = generate_single_video(
                title=title,
                script=part2_script,
                part_label="Part 2",
                topic=topic,
                include_title_in_script=True,
                subreddit=subreddit_name
            )
            print(f"✅ Part 2 ready: {video_path_2}")
        
        return {
            "status": "success",
            "part_1_url": video_path_1,
            "part_2_url": video_path_2,
            "part_count": part_count
        }
    except Exception as e:
        print(f"❌ ERROR: {e}")
        return {"status": "error", "detail": str(e)}
