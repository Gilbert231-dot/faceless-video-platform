import os
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    # dotenv is optional — lets scripts run on machines where it isn't
    # installed (values then come from real environment variables, e.g.
    # GitHub Actions secrets). Same pattern as youtube_setup.py.
    pass

# --- CONFIG ---
FAST_MODE = False  # Set to False for production quality

# ===========================
# MODE SELECTION
# ===========================

# DEBUG_MODE is now controlled by the DEBUG_MODE environment variable
# (the generate_video.yml workflow sets it from the `test_mode` input).
# Defaults to False (production) when run locally.
DEBUG_MODE = os.getenv("DEBUG_MODE", "False").lower() in ("true", "1", "yes")

# Voice speed (used in video_compile and tasks). 1.06 was the calm baseline;
# 1.08 at the first "tiny bit" request; 1.12 now at the user's "a bit" bump.
# Captions are timed to this exact value (whisper timestamps are divided by
# it) so they stay in sync no matter the value.
VOICE_SPEED = 1.15

# ===========================
# NARRATOR PAUSE COMPRESSION
# ===========================
# The narrator pauses between sentences; these knobs SHORTEN those gaps
# slightly (user request: "speed up the narrator's pauses just a little").
# Applied to the RAW voiceover right after TTS, so footage duration, the
# atempo speed-up, and whisper caption timing all see the SAME compressed
# timeline and stay in sync. Pauses shorter than PAUSE_MIN_SEC are left
# untouched; longer ones keep PAUSE_KEEP_RATIO of their length (never less
# than PAUSE_MIN_KEPT_SEC, so it still reads as a pause). Leading/trailing
# silence is trimmed fully. Set PAUSE_COMPRESS=False to disable.
PAUSE_COMPRESS = True
PAUSE_MIN_SEC = 0.28        # only pauses longer than this are shortened
PAUSE_KEEP_RATIO = 0.30     # a 0.8s pause -> ~0.24s kept
PAUSE_MIN_KEPT_SEC = 0.10   # never keep less than this
PAUSE_THRESHOLD = 0.01      # |sample| below this (of full scale) counts as silence

# ===========================
# NARRATOR LOUDNESS
# ===========================
# Every narration is brought to ONE integrated loudness, whatever voice spoke
# it, so the male and female narrators match instead of drifting apart.
#
# A plain gain CANNOT do this for a cloned voice with a wide crest factor:
# the true-peak ceiling caps how far a quiet voice can be lifted. Measured on
# the female clone of Sep 2026 ("Female yappy voice"): -29.7 LUFS with a
# -3.1 dBFS peak, i.e. a 26 dB crest factor. Lifting her to the -20 target
# needed +9.7 dB but the ceiling allowed only +1.6 dB, so she landed ~13 dB
# under the male and was heard as "very low compared to the male's voice".
# So the voiceover is LIMIT-normalized (ffmpeg loudnorm: it lifts the average
# and limits the peaks together), then measured and corrected to the target.
# Set VOICE_LEVEL_NORMALIZE=False to fall back to gain-only behaviour.
VOICE_LEVEL_NORMALIZE = os.getenv("VOICE_LEVEL_NORMALIZE", "True").lower() in ("true", "1", "yes")
VOICE_LUFS_TARGET = float(os.getenv("VOICE_LUFS_TARGET", "-20.0"))  # integrated loudness
VOICE_TP_MAX = float(os.getenv("VOICE_TP_MAX", "-1.5"))            # max true peak (dBFS)
VOICE_LRA_TARGET = float(os.getenv("VOICE_LRA_TARGET", "11"))      # loudness range
# Extra offset for the female narrator, ON TOP of the target. 0.0 = identical
# level to the male (user request: "on the same level or close"). Was 6.5, which
# was set for the previous voice (Sarah) and never survived the peak clamp.
FEMALE_VOICE_BOOST_DB = float(os.getenv("FEMALE_VOICE_BOOST_DB", "0.0"))

# ===========================
# PER-PLATFORM TAGS
# ===========================

# Each platform has its own tagging conventions for the SAME content, so the
# tags are curated per platform (user request):
#   - YouTube takes PLAIN WORDS (no '#') in its tags field.
#   - Facebook hashtags live in the video description.
#   - TikTok hashtags live in the caption and are the most hashtag-heavy.
# The story's subreddit name is appended to the chosen platform's list at
# save time (see platform_tags()).
PLATFORM_TAGS = {
    "youtube": [
        "RedditStories",
        "Storytime",
        "Reddit",
        "TrueStory",
        "StoryNarration",
        "AudioStory",
        "AskReddit",
        "RedditReads",
        "StoryChannel",
        "FacelessChannel",
    ],
    "facebook": [
        "#RedditStories",
        "#StoryTime",
        "#Reddit",
        "#Storytelling",
        "#TrueStory",
        "#AudioStory",
        "#StoryNarration",
    ],
    "tiktok": [
        "#redditstories",
        "#storytime",
        "#fyp",
        "#foryou",
        "#reddit",
        "#storytimeviral",
        "#drama",
        "#redditread",
        "#viralstory",
    ],
}


def platform_tags(platform, subreddit=""):
    """Return the curated tag list for one platform, plus the subreddit tag.

    YouTube tags are plain words; Facebook/TikTok tags get '#'. The subreddit
    is appended the same way ('AITAH' on YouTube, '#AITAH' on FB/TikTok).
    
    For AITAH/AmITheJerk subreddits, both #aita and #amIthejerk are added
    (they always travel together as tags).
    """
    tags = list(PLATFORM_TAGS[platform])
    if subreddit:
        subreddit = subreddit.strip()
        subreddit_lower = subreddit.lower().replace(" ", "").replace("#", "")
        # Add AITAH-specific tags when the subreddit is AITAH or AmITheJerk
        if subreddit_lower in ("aitah", "amithejerk", "aita"):
            if platform == "youtube":
                tags.extend(["AITA", "AmITheJerk"])
            else:
                tags.extend(["#aita", "#amIthejerk"])
        if platform == "youtube":
            tags.append(subreddit)
        else:
            tags.append("#" + subreddit_lower)
    return tags
# ===========================
# CAPTIONS SETTINGS
# ===========================

# Set to True to add captions to videos (uses fal.ai API)
# Set to False to skip captions (saves money)
USE_CAPTIONS = True  # Change to False if you want to save credits

# --- API Keys ---
GROQ_API_KEY = os.getenv('GROQ_API_KEY')
PEXELS_API_KEY = os.getenv('PEXELS_API_KEY')
REDDIT_CLIENT_ID = os.getenv('REDDIT_CLIENT_ID')
REDDIT_CLIENT_SECRET = os.getenv('REDDIT_CLIENT_SECRET')
REDDIT_USER_AGENT = "python:faceless-video-generator:v1.0 (by u/Gilbert_Poet4518)"

# --- Dynamic Paths (Works in Codespace, GitHub Actions, and locally) ---
PROJECT_ROOT = os.getcwd()  # Current working directory
OUTPUT_DIR = os.path.join(PROJECT_ROOT, "output")
PROGRESS_FILE = os.path.join(PROJECT_ROOT, "broll_progress.json")
GAMEPLAY_LIBRARY = os.path.join(PROJECT_ROOT, "gameplay_library")

# --- Create directories if they don't exist ---
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(GAMEPLAY_LIBRARY, exist_ok=True)

# ===========================
# AUTOMATION PAUSE SWITCH
# ===========================
# ONE kill switch for the whole pipeline, honoured in BOTH places:
#   * CI     - generate_video.yml / performance.yml skip their jobs when the
#              file exists at the repo root (that part always worked).
#   * LOCAL  - tasks.py, main.py, voiceover.py and narrate_story.py refuse to
#              render (and so never spend ElevenLabs credits or consume a
#              story) when the same switch is on. This is the part that used
#              to be missing: a Celery/uvicorn run on the laptop sailed past
#              the workflow's check and billed ElevenLabs anyway.
#
# The switch is ON when either is true:
#   * a file named AUTOMATION_PAUSED exists at the repo root (what CI checks),
#   * or env AUTOMATION_PAUSED is truthy (1/true/yes/on).
# An explicit env AUTOMATION_PAUSED=0/false resumes even with the file present,
# so a deliberate one-off (e.g. auditioning one voice in narrate_story.py)
# does not require deleting the file.
REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
AUTOMATION_PAUSED_FILE = os.path.join(REPO_ROOT, "AUTOMATION_PAUSED")

_env_pause = os.getenv("AUTOMATION_PAUSED")
if _env_pause is not None:
    AUTOMATION_PAUSED = _env_pause.strip().lower() in ("1", "true", "yes", "on")
    AUTOMATION_PAUSE_SOURCE = "the AUTOMATION_PAUSED environment variable"
else:
    AUTOMATION_PAUSED = os.path.exists(AUTOMATION_PAUSED_FILE)
    AUTOMATION_PAUSE_SOURCE = f"the file {AUTOMATION_PAUSED_FILE}"


class AutomationPaused(RuntimeError):
    """Raised when video generation is attempted with the pause switch on."""


def automation_pause_reason() -> str:
    """A one-line, actionable explanation of why generation is paused."""
    if _env_pause is not None and AUTOMATION_PAUSED:
        resume = "Unset AUTOMATION_PAUSED (or set it to false) to resume."
    else:
        resume = ("Delete the AUTOMATION_PAUSED file (or set AUTOMATION_PAUSED=false) "
                  "to resume.")
    return (f"Automation is PAUSED ({AUTOMATION_PAUSE_SOURCE} is in place) - "
            "no video is generated, so no ElevenLabs credits are spent and no "
            f"story is consumed. {resume}")


def require_automation_active() -> None:
    """Raise AutomationPaused if the kill switch is on. Call before spending."""
    if AUTOMATION_PAUSED:
        raise AutomationPaused(automation_pause_reason())


if AUTOMATION_PAUSED:
    print("\u23f8\ufe0f " + automation_pause_reason())

# --- Optional: Fallback if API keys are missing ---
if not GROQ_API_KEY:
    print("⚠️ WARNING: GROQ_API_KEY not found in environment variables.")
if not PEXELS_API_KEY:
    print("⚠️ WARNING: PEXELS_API_KEY not found in environment variables.")
