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
| upload target | YouTube + Facebook + TikTok | the same three, the same accounts |
| everything else | unchanged | unchanged — same TTS, captions, render, `_metadata.json`, upload, schedule, history |

## How one day picks one family

1. **Batch 1 picks.** `python forge_mode.py --choose --batch 1` takes the newest family
   in `forge_samples_wheels/` that the ledger does not name as used, writes
   `{"date", "folder"}` for it into `forge_days.json`, and prints
   `FORGE_FAMILY=<folder>`. A family is only offered when all three accounts and the
   audited titles are present.
2. **The name travels down the chain.** Batch 1's chain step passes that name as the
   `family` workflow input, read as `FORGE_FAMILY`. Batches 2 and 3 render that exact
   family, so a state push that lands late — or not at all — cannot make one day render
   two families.
3. **The ledger stops repeats.** `forge_days.json` is committed back with the other
   state files, so tomorrow's batch 1 picks the next unused family instead of the same
   newest one. A re-run of any batch that day reuses the recorded family and spends no
   second one.
4. **Every render is re-gated.** `forge_render.py` re-measures the family with
   `forge_recheck.measure()` before a frame is rendered, and refuses a blocked one.

## Flipping it on — checklist

1. **The render tools are in the repo** — `forge_mode.py`, `forge_render.py`,
   `forge_recheck.py` and the `story_forge.py` they import are tracked, so a runner has
   them.
2. **A family is in the repo** — `forge_samples_wheels/<slug>/` with `origin.md`,
   `bystander_pov.md`, `villain_pov.md` and `titles.json`. Nine are committed today.
   New families are still written on the desktop and pushed; forging inside CI is not
   wired yet (see the last section).
3. **The gate must let the family through.** See the next section for who is gated.
4. **Footage**: the CI path calls `forge_render --footage pipeline`, i.e. the same
   `drive_clip_manager.plan_footage` the daily run already uses. `broll_library/` is not
   committed, so the local planner cannot run on a runner.
5. **Voice**: `forge_render --engine pipeline` uses whatever `TTS_ENGINE` the repo is
   configured with. The desktop default stays offline/free (`--engine offline`).

Then: set `FORGE_MODE` to `on`, commit, push. The next scheduled batch 1 (or a manual
`batch=1, chained=true`) starts a forged day.

### Running it as a TEST day

Testing is a **committed file**, `TEST_DAY` (repo root), exactly like `FORGE_MODE`:
while it says `true`, every run is a test run. Delete the file (or set it to `false`),
commit and push to publish for real again.

Why a file and not the `test` input: an input lives for one run, so on 2026-12-11 the
test day's three videos were uploaded private, and then the next **scheduled** run —
no input, `FORGE_MODE` still on — rendered the same family again and uploaded it
**public**. A file cannot be forgotten by the cron.

While `TEST_DAY` is true (or a dispatch passes `test=true`):

- every upload title carries the `[TEST]` label,
- YouTube uploads are forced **private**, with no publish slot, and Facebook posts go
  out as page-admin drafts,
- no story is consumed (irrelevant here — a forged day reads no story).

Three independent layers enforce it, so one broken layer cannot publish a test video:
`config.DEBUG_MODE` reads the file itself, the workflow's environment step reads it,
and the YouTube upload step forces private whenever `DEBUG_MODE` is on.

To start a test day by hand, dispatch batch 1 with `test=true` and `chained=true` (the
chain passes `test` on, and the file would do it anyway). Batch 0 cannot be used for
this: it has no account in forge mode.

## Who the title gate judges

The spoken-hook bar (`hook_checker.WEAK_BELOW`, 25/100) is measured on the first twelve
words the video speaks — the title, then the account's own prose — and it gates **the
narrator only** (batch 1).

The villain and the onlooker are **scored and recorded, never gated**:

- The hook scorer's strong signals are the victim's register — "someone did something to
  ME", "my landlord", "sent her church group after me". A confession cannot earn them
  without turning into a victim's line. On the nine committed families the villain's
  titles score 13/100 while doing exactly their job ("I put Baxter down because I was
  broke, and I lost my licence"), and 7 of 9 would have been refused.
- Both accounts are still held to their own title duty, which stays a blocker under
  `titles` for every render: the villain must name the deed as an act, then the excuse,
  then what it cost; the onlooker must witness rather than report, with no outrage.
- `forge_recheck` prints the low scores it recorded with `...below bar ... recorded, not
  gated`, so a weak opener is never hidden.

## Uploads: one channel (decided)

All three videos go to the same YouTube channel, Facebook page and TikTok account — the
same upload steps as a Reddit video; forge mode changes the story source, not the
destination.

Three channels — one per POV — was the alternative and is **not** being done. Reasons:

- Each YouTube channel needs its own OAuth refresh token; the pipeline holds one
  (`YOUTUBE_REFRESH_TOKEN`), and `youtube_setup.py` would have to run three times.
- Three new channels start at zero subscribers, so the same three videos would be split
  across three small audiences instead of one.
- The three POVs already read as one series ("same story, other side"), which is the
  reason to keep them together.

To change this later you need: a token + channel id per POV, a per-batch choice of which
credentials to use (batch 1 → the narrator's channel), and the same for Facebook/TikTok.
Nothing in `forge_mode.py` would change.

## Rolling back

Set `FORGE_MODE` back to `off`, commit, push. The next batch renders a Reddit story
again and the chain goes back to four videos; nothing else needs undoing. Also delete
`TEST_DAY` if it is still on, or every Reddit video will be a private `[TEST]` one.
`forge_days.json` can stay — it is the record of which families were used, and it is
what stops a family from being rendered twice.

## Trying it without spending a render

    python forge_mode.py --check              # exit 0 = on
    python forge_mode.py --plan --batch 2     # which family/account batch 2 would render
    python forge_mode.py --choose --batch 1   # FORGE_FAMILY=<name>, records the day
    python forge_mode.py --selftest           # switch, batch map, day ledger, chain input
    python forge_recheck.py forge_samples_wheels/<slug> --account villain_pov

`--plan` writes nothing and renders nothing. `--choose` writes the ledger and nothing
else. `--render` is what CI calls (one video per batch); it prints the same last-line
JSON (`{"status": ...}`) as `generate_video_from_reddit`, which is why no other workflow
step needed changing.

## Known gaps before a real flip

- No CI run has rendered a forged family end to end yet: the workflow branch has never
  been exercised on a runner, and there is no forged mp4 anywhere.
- Forging runs on its own now: `.github/workflows/forge_families.yml` calls
  `forge_autopilot.py`, which forges one family, repairs it (prose and titles), and
  commits only a family that `forge_recheck` calls publishable (plus the
  `FORGE_STATE.json` ledger). It runs
  twice a day and stops when `FORGE_BANK_TARGET` (14) unused families are in the bank.
  The switch is the committed file `FORGE_AUTOPILOT` (`on`/`off`); it also needs
  `FORGE_MODE` to be `on`, and it does NOT stop when `AUTOMATION_PAUSED` exists — that
  is how the bank is refilled while the video pipeline is paused.
  It needs `verify_prototype.py`, the villain passes, `forge_continuity_repair.py`,
  `forge_live_fixture.py`, `forge_overlap_repair.py`, `style_card.json` and
  `FORGE_STATE.json`, which are committed for that reason.
- Two of the nine committed families were re-titled on 2026-12-11 because their narrator
  titles scored under the bar when spoken. Run `forge_recheck.py <folder>` (no
  `--account`) after any hand edit to `titles.json`.
- Batch 0 (the manual test trigger) has no account in forge mode; dispatch 1–3.
