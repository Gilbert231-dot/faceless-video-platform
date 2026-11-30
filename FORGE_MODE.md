# FORGE_MODE — the switch that puts the forged-family line in the daily pipeline

The file `FORGE_MODE` (this repo's root) is the switch. It ships as `off`, and while it
is `off` the daily pipeline runs exactly as it did before this feature existed: a Reddit
story, four batches, one video each.

Editing that file to `on`, committing it and pushing is the whole flip. No workflow
input is involved on purpose — dispatch inputs reset every run, a committed file does
not (same pattern as `AUTOMATION_PAUSED`, `TIKTOK_ENABLED`, `YOUTUBE_PRIVACY`).

## What changes when it is ON

| | OFF | ON |
|---|---|---|
| where stories come from | `reddit_stories/` bank | one forged family in `forge_samples_wheels/<slug>/` |
| videos per day | 4 (batches 1–4) | 3 — batch 1 narrator, 2 onlooker, 3 villain |
| end of the day | batch 4 | batch 3; the chain stops there |
| Reddit story consumed | yes | no |
| everything else | unchanged | unchanged — same TTS, captions, render, `_metadata.json`, upload, schedule, history |

One family per day, chosen once and recorded in `forge_days.json` (committed with the
other state files), so batches 2 and 3 render the family batch 1 picked and a re-run of
any batch that day reuses it instead of spending a second family. A family is only
offered when all three accounts and the audited titles are present, and `forge_render`
re-runs the offline gate before a frame is rendered — a blocked family is refused, never
shipped around.

## Flipping it on — checklist

1. **The render tools must be in the repo.** `forge_render.py` and `forge_recheck.py`
   are untracked today, and CI can only run what is committed.
   `forge_mode.py`, `FORGE_MODE` and this file are already un-ignored.
2. **A family must be in the repo** — `forge_samples_wheels/<slug>/` with `origin.md`,
   `bystander_pov.md`, `villain_pov.md` and `titles.json`. Those folders are committed
   by the forge; `story_forge.py` itself is gitignored on purpose (this repo is public),
   so new families are still written on the desktop and pushed.
3. **The gate must let the family through.** The spoken-hook blocker is per render:
   batch 1 judges the narrator's opener, batch 3 the villain's, and the onlooker is not
   gated (its title rules ban the outrage the hook scorer rewards). Run
   `python forge_recheck.py forge_samples_wheels/<slug> --account origin` before a flip
   and see what the day's first video would be judged on.
4. **Footage**: the CI path calls `forge_render --footage pipeline`, i.e. the same
   `drive_clip_manager.plan_footage` the daily run already uses. `broll_library/` is not
   committed, so the local planner cannot run on a runner.
5. **Voice**: `--engine pipeline` uses whatever `TTS_ENGINE` the repo is configured
   with. The desktop default stays offline/free (`--engine offline`).

Then: set `FORGE_MODE` to `on`, commit, push. The next scheduled batch 1 (or a manual
`batch=1, chained=true`) starts a forged day.

## Rolling back

Set `FORGE_MODE` back to `off`, commit, push. The next batch renders a Reddit story
again and the chain goes back to four videos; nothing else needs undoing. `forge_days.json`
can stay — it is a record of which families were used, and it is what stops a family from
being rendered twice.

## Trying it without spending a render

    python forge_mode.py --check            # exit 0 = on
    python forge_mode.py --plan --batch 2   # which family/account batch 2 would render
    python forge_mode.py --selftest         # switch, batch map, day ledger, family pick

`--plan` writes nothing and renders nothing. `--render` is what CI calls (one video per
batch); it prints the same last-line JSON (`{"status": ...}`) as
`generate_video_from_reddit`, which is why no other workflow step needed changing.

## Known gaps before a real flip

- The gate is scoped, but the villain's title still sits below the hook bar on most
  committed families (12-word titles spend the whole 12-word opener window before the
  prose starts). Batch 1 can render such a family; batch 3 refuses until it is
  re-titled (`--retitle`).
- `forge_render.py` and `forge_recheck.py` need committing.
- The workflow branch has not been exercised on a runner: no CI run has rendered a
  forged family end to end (there is no forged mp4 anywhere yet).
- Batch 0 (the manual test trigger) has no account in forge mode; dispatch 1–3.
