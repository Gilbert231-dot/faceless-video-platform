#!/usr/bin/env python
"""Render ONE forged family through the pipeline's own orchestrator, to an mp4.

THE SEAM
--------
A forged family is a folder of finished prose, and the pipeline consumes exactly two
strings:

    title  <- titles.json["titles"]["origin"]     the audited narrator title
    script <- origin.md                           the narrator account

The bible, the run report and the sibling accounts never cross it - they are provenance,
not input. `tasks.generate_single_video()` prepends the title to the script exactly as it
does for a Reddit story, so the forged title is the spoken hook and the forged closing
question is the last line the viewer hears.

The family is re-measured with `forge_recheck` before a frame is rendered: a family with
a blocker is refused, because rendering around a gate is how an out-of-band account gets
shipped. `--force` overrides, and says so in the sidecar.

THE ONE SUBSTITUTED STAGE
-------------------------
Footage. `tasks.plan_footage()` reads a Google Drive folder this machine has no
credentials for, and `gameplay_library/` is empty, so `plan_footage()` below hands out
spans over the accepted b-roll clips in the same shape the direct renderer wants
(`{"path","start","duration","file_id","codec","width","height"}`) and `compile_video`
cannot tell the difference. Every other stage is the pipeline's: the TTS cleaner, the
hook check, the voiceover, the whisper caption track, `compile_video`.

By default the engine is forced to chatterbox and the pause switch is held open because
nothing here can reach ElevenLabs - a paid engine is refused outright rather than
paused. `--engine pipeline` (the daily run) leaves this installation's own engine alone.

    python forge_render.py forge_samples_wheels/<slug>/
    python forge_render.py forge_samples_wheels/<slug>/ --prepare-only
    python forge_render.py forge_samples_wheels/<slug>/ --narration-only

NARRATION IS RESUMABLE
----------------------
Speaking is the long, fragile stage: the local model takes ~28 minutes to load on this
machine and then runs slower than real time, so a narration is an hour of CPU and one
disconnect used to throw all of it away. Every sentence chunk is therefore written to
`output/forge_tts_<key>/chunk_NNN.wav` the moment it is spoken; a re-run reloads the
model only for the chunks that are missing, and if `narration.mp3` is already there it
is returned without loading the model at all. `<key>` hashes the cleaned script and the
voice id, so another family or another voice never reuses this audio.

The finished video is recorded in `video_history.json` with `family` set to the folder
name, plus a `<video>_forge.json` sidecar, so a later view count traces back to the
accounts that produced it.

It also carries the upload's own `<video>_metadata.json` (and the TikTok companion),
written by `tasks.save_metadata()` exactly as a pipeline render writes them - the upload
steps read that file, not the sidecar. The sidecar keeps what the pipeline has no field
for: which family and account this mp4 was made from.

CI / THE DAILY PIPELINE
-----------------------
`forge_mode.py` calls this with `--footage pipeline --engine pipeline`: on a runner the
local planner has no clips to plan over (`broll_library/` is not committed) and the
voice is whatever the installation is configured with, so both substitutions are
switched off and the render uses the pipeline's own footage and TTS. The defaults stay
local and offline, because that is what this machine can do for free.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# --- the settings that make this an OFFLINE render ---------------------------
# Set before config/video_compile are imported, because both read them at import time.


def _pre_arg(name, default):
    """Read `--name value` before argparse exists: these guards run at import time."""
    argv = sys.argv[1:]
    for i, arg in enumerate(argv):
        if arg == name and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith(name + "="):
            return arg.split("=", 1)[1]
    return default


# `--engine pipeline` (used by the daily pipeline) honours this installation's own
# TTS_ENGINE, paid or not; the default forces the free local engine.
_ENGINE_MODE = _pre_arg("--engine", "offline").strip().lower()
# `--footage pipeline` leaves `tasks.plan_footage` alone, so the pipeline's Drive
# planner runs. The default plans spans over the clips in broll_library/ instead.
_FOOTAGE_CHOICE = _pre_arg("--footage", "local").strip().lower()

_engine = os.environ.get("TTS_ENGINE", "chatterbox").strip().lower()
if _ENGINE_MODE != "pipeline":
    if _engine == "elevenlabs":
        raise SystemExit(
            "forge_render is offline-only: no forged family is worth ElevenLabs "
            "credits. Unset TTS_ENGINE (or set it to chatterbox) to render with the "
            "local engine, or pass --engine pipeline to use the configured one.")
    os.environ["TTS_ENGINE"] = "chatterbox"
os.environ["AUTOMATION_PAUSED"] = "0"
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

# The planner below replaces the Drive planner with local spans, which is the direct
# footage path. Under FOOTAGE_MODE=staged the pipeline would call get_next_segment()
# instead - the Drive downloader - so refuse that mode rather than fake a segment.
_mode = os.environ.get("FOOTAGE_MODE", "direct").strip().lower()
if _FOOTAGE_CHOICE != "pipeline":
    if _mode != "direct":
        raise SystemExit(
            "forge_render plans local footage spans, which is the direct render path. "
            "Unset FOOTAGE_MODE (or set it to direct) to use it.")
    os.environ["FOOTAGE_MODE"] = "direct"

# The pipeline's TTS/whisper/render stack (torch, chatterbox, whisper, moviepy) lives in
# .venv_tts; the system interpreter does not have it. Say so here rather than failing
# 200 lines into an import.
try:
    import torch  # noqa: F401
except ImportError:
    raise SystemExit(
        "this needs the pipeline's venv: run it with\n"
        "  ./.venv_tts/Scripts/python.exe forge_render.py %s"
        % " ".join(sys.argv[1:2] or ["<family folder>"]))

# The b-roll clips that survived review, best first. H.264 only: direct mode decodes the
# source inside the final encode, and a VP9/AV1 source would be staged first.
BROLL = [os.path.join(HERE, "broll_library", "sources", name) for name in (
    "Youtube-9CF9U_XPfJo.mp4",
    "Youtube-Hyu6qt9FmbQ.mp4",
)]

# titles.json keys are the account's POV name; the account files are "<pov>_pov.md"
# (the narrator's is origin.md). The narrator's key is its own name, hence the fallback.
TITLE_KEY = {"villain_pov": "villain", "bystander_pov": "bystander"}


# ---------------------------------------------------------------------------
# the seam
# ---------------------------------------------------------------------------

def family_brief(folder, account="origin"):
    """The two strings the pipeline takes, plus the provenance the sidecar keeps.

    Stops rather than guesses: no account, no titles.json, or no title for this account
    ends the render, because the title is the first two seconds and nothing downstream
    checks it.
    """
    folder = Path(folder)
    body_path = folder / (account + ".md")
    if not body_path.exists():
        raise SystemExit("no %s in %s - not a forged family, or the wrong account"
                         % (body_path.name, folder))

    title_path = folder / "titles.json"
    if not title_path.exists():
        raise SystemExit("no titles.json in %s - the spoken hook would have to be "
                         "invented, so this stops here" % folder)
    try:
        titles = json.loads(title_path.read_text(encoding="utf-8")).get("titles") or {}
    except (OSError, ValueError) as e:
        raise SystemExit("titles.json in %s is unreadable: %s" % (folder, e))
    title = (titles.get(TITLE_KEY.get(account, account)) or "").strip()
    if not title:
        raise SystemExit("titles.json in %s has no title for %r (has: %s)"
                         % (folder, account, ", ".join(sorted(titles)) or "nothing"))

    script = body_path.read_text(encoding="utf-8").strip()
    if not script:
        raise SystemExit("%s is empty" % body_path)

    archetype = ""
    try:
        fam = json.loads((folder / "family.json").read_text(encoding="utf-8"))
        archetype = str(fam.get("archetype") or "").strip()
    except (OSError, ValueError):
        pass

    return {"family": folder.name, "folder": str(folder), "account": account,
            "title": title, "script": script, "words": len(script.split()),
            "archetype": archetype}


def spoken_script(title, script):
    """The exact text generate_single_video() hands the narrator: title, then script."""
    return "%s. %s" % (title, script)


def rechecked_verdict(folder, force=False, account=None):
    """The family's offline verdict, and a refusal when it has any blocker.

    `account` scopes the spoken-hook blocker to the account this render speaks, so a
    flat villain title cannot refuse the narrator's video (or the reverse).
    """
    import forge_recheck

    verdict = forge_recheck.measure(Path(folder), account=account)
    if not verdict:
        raise SystemExit("forge_recheck found no origin.md in %s" % folder)
    blockers = verdict.get("publishable_blocked_by") or []
    print("verdict       %s" % ("publishable" if not blockers else
                                "BLOCKED: " + ", ".join(blockers)))
    if blockers and not force:
        raise SystemExit(
            "refusing to render a blocked family (%s). Fix it, or pass --force and the "
            "sidecar will record that it was forced." % ", ".join(blockers))
    return verdict


# ---------------------------------------------------------------------------
# narration: the slow stage, made resumable
# ---------------------------------------------------------------------------

def _narration_key(cleaned_script, voice_id):
    """Which narration this text and voice is. Same inputs, same folder, forever."""
    return hashlib.sha256(("%s\n%s" % (cleaned_script, voice_id))
                          .encode("utf-8")).hexdigest()[:12]


def _chunk_path(cache, index):
    return Path(cache) / ("chunk_%03d.wav" % index)


def _chunk_done(cache, index):
    """A chunk counts as spoken only if its file finished: it is written via a rename."""
    path = _chunk_path(cache, index)
    return path.exists() and path.stat().st_size > 1024


def build_narration(full_script, voice_id, reuse=True):
    """Speak `full_script` once, chunk by chunk, keeping every chunk on disk.

    Returns (mp3 path, stats). A re-run either returns the finished track without
    touching the model, or speaks just the chunks that are still missing - so a
    disconnect costs at most the chunk that was in flight.

    The audio is the pipeline's: the same cleaner and text splitter, the same chatterbox
    engine and voice reference `tts_local` uses, then `voiceover`'s own pause compressor
    and loudness normaliser, in the order `voiceover.generate_voiceover()` applies them.
    """
    import numpy as np
    import soundfile as sf
    import tts_local
    import voiceover
    from tts_clean import clean_for_tts

    cleaned = clean_for_tts(full_script)
    chunks = tts_local.chunk_text(cleaned)
    if not chunks:
        raise SystemExit("nothing to speak - the script is empty after cleaning")

    key = _narration_key(cleaned, voice_id)
    cache = Path(HERE) / "output" / ("forge_tts_%s" % key)
    final = cache / "narration.mp3"
    stats = {"key": key, "chunks": len(chunks), "cache": str(cache)}
    if reuse and final.exists() and final.stat().st_size > 10_000:
        print("narration     cached %s (%d chunk(s), model not loaded)"
              % (cache.name, len(chunks)))
        return str(final), dict(stats, cached=True)

    cache.mkdir(parents=True, exist_ok=True)
    (cache / "source.txt").write_text(cleaned, encoding="utf-8")
    (cache / "manifest.json").write_text(json.dumps({
        "engine": "chatterbox", "voice_id": voice_id, "chunks": len(chunks),
        "chars": len(cleaned), "key": key,
        "spoken_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }, indent=2), encoding="utf-8")

    todo = [i for i in range(1, len(chunks) + 1) if not _chunk_done(cache, i)]
    print("narration     %s | %d chunk(s), %d to speak, %d already spoken"
          % (cache.name, len(chunks), len(todo), len(chunks) - len(todo)))
    if todo:
        model = tts_local._load()
        tts_local._prepare(model, tts_local.reference_for(voice_id))
        gap = np.zeros(int(model.sr * 0.18), dtype=np.float32)
        started = time.time()
        for done, i in enumerate(todo, 1):
            audio = (model.generate(chunks[i - 1]).squeeze(0)
                     .detach().cpu().numpy().astype(np.float32))
            tmp = cache / ("chunk_%03d.wav.tmp" % i)
            sf.write(str(tmp), np.concatenate([audio, gap]), model.sr, subtype="PCM_16")
            os.replace(tmp, _chunk_path(cache, i))  # atomic: no half chunk survives
            print("   chunk %d/%d spoken (%d/%d this run) | %.0fs elapsed"
                  % (i, len(chunks), done, len(todo), time.time() - started))

    missing = [i for i in range(1, len(chunks) + 1) if not _chunk_done(cache, i)]
    if missing:
        raise SystemExit("narration is incomplete (missing chunks %s) - run it again "
                         "and the spoken ones will be reused" % missing[:10])

    rate = sf.info(str(_chunk_path(cache, 1))).samplerate
    raw_wav = cache / "narration_raw.wav"
    with sf.SoundFile(str(raw_wav), "w", samplerate=rate, channels=1,
                      subtype="PCM_16") as out:
        for i in range(1, len(chunks) + 1):
            out.write(sf.read(str(_chunk_path(cache, i)), dtype="float32")[0])

    raw_mp3 = cache / "narration_raw.mp3"
    subprocess.run(["ffmpeg", "-y", "-nostats", "-loglevel", "error", "-i",
                    str(raw_wav), "-ac", "1", "-acodec", "mp3", "-b:a", "192k",
                    str(raw_mp3)], check=True)
    try:
        os.remove(raw_wav)
    except OSError:
        pass

    # The pipeline's own finishing, in the pipeline's own order.
    levelled = voiceover.normalize_voice_loudness(
        voiceover.compress_narrator_pauses(str(raw_mp3)), voice_id)
    tmp_final = cache / "narration.mp3.tmp"
    shutil.copyfile(levelled, tmp_final)
    os.replace(tmp_final, final)

    duration = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(final)],
        capture_output=True, text=True).stdout.strip() or 0.0)
    print("narration     %s | %.1fs" % (final, duration))
    return str(final), dict(stats, cached=False, duration_sec=round(duration, 1))


# ---------------------------------------------------------------------------
# footage: the one substituted stage
# ---------------------------------------------------------------------------

def _probe(path):
    """(codec, width, height, duration) of a source, via ffprobe."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=codec_name,width,height:format=duration",
         "-of", "json", path], capture_output=True, text=True)
    data = json.loads(out.stdout or "{}")
    st = (data.get("streams") or [{}])[0]
    dur = float((data.get("format") or {}).get("duration") or 0.0)
    return st.get("codec_name", ""), int(st.get("width") or 0), int(st.get("height") or 0), dur


def local_plan_footage(duration_needed, span_seconds=24.0):
    """drive_clip_manager.plan_footage(), over local b-roll instead of Drive.

    Whole consecutive slices per file, then the next file, and a spent file starts
    again at its top - so the background reads as one continuous clip rather than a
    montage, which is what the Drive planner does with its own folder.
    """
    files = [p for p in BROLL if os.path.isfile(p)]
    if not files:
        raise SystemExit("no b-roll clips under broll_library/sources - nothing to "
                         "render the story over")
    meta = {p: _probe(p) for p in files}
    if not any(meta[p][3] > 1.0 for p in files):
        raise SystemExit("no usable b-roll: every clip is unreadable or shorter than a "
                         "second")

    cursor = dict.fromkeys(files, 0.0)
    spans, taken = [], 0.0
    while taken < duration_needed:
        for path in files:
            if taken >= duration_needed:
                break
            codec, width, height, dur = meta[path]
            if dur <= 1.0:
                continue
            if cursor[path] >= dur - 0.5:
                cursor[path] = 0.0                      # spent: loop back to the top
            length = min(span_seconds, dur - cursor[path], duration_needed - taken)
            spans.append({"path": path, "start": round(cursor[path], 3),
                          "duration": round(length, 3),
                          "file_id": os.path.basename(path),
                          "codec": codec, "width": width, "height": height})
            cursor[path] += length
            taken += length
    # tasks.plan_footage's caller reads "spans" and nothing else, so this returns the
    # same one key the direct render path uses.
    return {"spans": spans}


# ---------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", help="the forged family, e.g. forge_samples_wheels/<slug>")
    ap.add_argument("--account", default="origin",
                    choices=["origin", "villain_pov", "bystander_pov"],
                    help="which account to render (default: the narrator's)")
    ap.add_argument("--voice", default="male", choices=["male", "female"])
    ap.add_argument("--speed", type=float, default=None,
                    help="VOICE_SPEED for this render (default: config's 1.10)")
    ap.add_argument("--no-captions", action="store_true")
    ap.add_argument("--force", action="store_true",
                    help="render even when the offline gate blocks the family")
    ap.add_argument("--footage", choices=["local", "pipeline"], default="local",
                    help="local: spans over broll_library/ (default). pipeline: the "
                         "planner the daily run uses, i.e. the Drive folder")
    ap.add_argument("--engine", choices=["offline", "pipeline"], default="offline",
                    help="offline: force the free local voice (default). pipeline: "
                         "use this installation's own TTS_ENGINE")
    ap.add_argument("--prepare-only", action="store_true",
                    help="print the seam and write the hook card, then stop")
    ap.add_argument("--narration-only", action="store_true",
                    help="speak (or resume) the cached narration, then stop")
    ap.add_argument("--revoice", action="store_true",
                    help="speak the narration again even if the cache is complete")
    args = ap.parse_args(argv)

    if args.speed:
        os.environ["VOICE_SPEED"] = str(args.speed)
    os.environ["USE_CAPTIONS"] = "0" if args.no_captions else "1"

    brief = family_brief(args.folder, args.account)
    verdict = rechecked_verdict(args.folder, force=args.force, account=args.account)
    blockers = verdict.get("publishable_blocked_by") or []

    import config
    import voiceover

    voice = (voiceover.MALE_VOICE_ID if args.voice == "male"
             else voiceover.FEMALE_VOICE_ID)
    print("family        %s" % brief["family"])
    print("account       %s (%d words)" % (brief["account"], brief["words"]))
    print("title         %s" % brief["title"])
    print("engine        %s (%s, %s)" % (config.TTS_ENGINE, config.TTS_MODEL,
                                        config.TTS_DEVICE))
    print("voice speed   %.2fx | captions %s"
          % (config.VOICE_SPEED, "on" if config.USE_CAPTIONS else "off"))

    if args.narration_only:
        if args.engine != "offline":
            raise SystemExit("--narration-only speaks with the local cached engine; "
                             "run it with --engine offline (the default).")
        path, stats = build_narration(spoken_script(brief["title"], brief["script"]),
                                      voice, reuse=not args.revoice)
        print("\nNARRATION   %s" % path)
        print("key         %s | %d chunk(s) | %s"
              % (stats["key"], stats["chunks"],
                 "already complete" if stats["cached"] else "finished now"))
        return 0

    import tasks
    from generate_hook_frame import generate_hook_frame

    # The opening card is the pipeline's own; the title on it is the forged one.
    card_dir = os.path.join(HERE, "output")
    os.makedirs(card_dir, exist_ok=True)
    hook_png = os.path.join(card_dir, "forge_hook_%s.png" % time.strftime("%Y%m%d-%H%M%S"))
    geo = generate_hook_frame(title=brief["title"], out_path=hook_png)
    print("hook card     %s (%d title line(s))" % (hook_png, geo["title_lines"]))
    if args.prepare_only:
        print("\n--prepare-only: stopping before the voiceover.")
        return 0

    # --- the substitutions, and nothing else --------------------------------
    # tasks.py does `from drive_clip_manager import plan_footage` and
    # `from voiceover import generate_voiceover`, so both patches land on `tasks`.
    if args.footage == "local":
        tasks.plan_footage = local_plan_footage
    else:
        print("footage       the pipeline's own planner (drive_clip_manager)")

    narration = {}

    def cached_voiceover(script, voice_id=None, engine=None):
        """tasks.generate_voiceover, but the narration is cached and resumable."""
        path, narration["stats"] = build_narration(script, voice_id or voice,
                                                   reuse=not args.revoice)
        return path, None

    if args.engine == "offline":
        tasks.generate_voiceover = cached_voiceover
    else:
        print("narration     the pipeline's own engine (no local cache)")

    started = time.time()
    video, _raw_audio, _final_audio = tasks.generate_single_video(
        title=brief["title"],
        script=brief["script"],
        voice_id=voice,
        intro_frame=hook_png,
    )
    elapsed = time.time() - started
    duration = tasks.get_duration(video)

    # --- the upload's metadata ---------------------------------------------
    # The upload steps read `<video>_metadata.json`, so a forged mp4 gets the real file
    # rather than a sidecar they never look at. A forged video is a full story like any
    # other, so it carries the pipeline's own title label (save_metadata strips it again
    # for the hook score) and the archetype where the subreddit normally goes - the same
    # value video_history records. No thumbnail: the intro card is a vertical frame, not
    # a 1280x720 upload thumbnail, and a wrong one is worse than none.
    upload_title = ("[TEST] " if tasks.DEBUG_MODE else "[FULL STORY] ") + brief["title"]
    metadata_path = tasks.save_metadata(video, upload_title, brief["archetype"])

    # --- provenance: what this video was made from --------------------------
    nstats = narration.get("stats") or {}
    sidecar = {
        "family": brief["family"],
        "folder": brief["folder"],
        "account": brief["account"],
        "title": brief["title"],
        "words": brief["words"],
        "archetype": brief["archetype"],
        "engine": config.TTS_ENGINE,
        "voice": args.voice,
        "voice_speed": config.VOICE_SPEED,
        "captions": bool(config.USE_CAPTIONS),
        "narration": {k: nstats.get(k) for k in ("key", "cache", "chunks")},
        "footage": [os.path.basename(p) for p in BROLL if os.path.isfile(p)],
        "video_file": os.path.basename(video),
        "duration_sec": round(duration, 2),
        "rendered_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "render_seconds": round(elapsed, 1),
        "verdict": {
            "publishable": not blockers,
            "blocked_by": blockers,
            "forced": bool(args.force and blockers),
        },
    }
    side_path = video.replace(".mp4", "_forge.json")
    with open(side_path, "w", encoding="utf-8") as fh:
        json.dump(sidecar, fh, indent=2, ensure_ascii=False)

    # The history is the join table for later performance numbers: a view count lands on
    # this entry, and `family` is what names the accounts that produced it.
    import video_history
    video_history.record_video(
        video,
        metadata={"title": brief["title"], "subreddit": brief["archetype"]},
        status="rendered",
        platform="local",
        family=brief["family"],
    )

    print("\n" + "=" * 78)
    print("VIDEO   %s" % video)
    print("metadata %s" % metadata_path)
    print("sidecar %s" % side_path)
    print("length  %.1fs | %d words -> %.0f wpm as heard"
          % (duration, brief["words"],
             brief["words"] / duration * 60.0 if duration else 0))
    print("took    %.1f min" % (elapsed / 60.0))
    print("=" * 78)
    return 0


if __name__ == "__main__":
    sys.exit(main())
