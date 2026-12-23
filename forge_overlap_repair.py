#!/usr/bin/env python
"""Repair the archive: run rule 4.5.7 over the families already on disk.

`family_overlap_pass()` proved the fault in 39 of the 43 two-account families that
were written before the rule existed. This is the batch entry point that repairs
them, one borrowing account at a time, because an archive that breaks the prototype's
own rule is worse than no archive: every claim the page makes about the shape is
measured on text the forge would now refuse to ship.

What it will not do:
  * touch `origin.md`. The narrator's account is the one the follow-up derives from,
    so moving it would move the approved text and the repair would be inventing a new
    story rather than removing a borrowed one.
  * touch `bystander_pov.md`. The room is held, not shipped; the forge does not
    police it and neither does this.
  * accept a rewrite that shrinks the account past SHRINK_TOLERANCE. Deleting the
    copied paragraph would lower the overlap count and destroy the beat, which is the
    cheapest wrong answer and the one a model reaches for first.

Usage
    python forge_overlap_repair.py                # plan only: counts, spends nothing
    python forge_overlap_repair.py --apply        # repair, writing a report as it goes
    python forge_overlap_repair.py --apply --limit 10
    python forge_overlap_repair.py --apply --rounds 2   # second pass at the leftovers

The report is `dashboard/overlap_repair_report.json`, and it is the resume state: a
family already recorded as repaired at the current count is skipped on the next run.
"""

import argparse
import glob
import io
import json
import os
import sys
import tarfile
import time
from datetime import datetime, timezone
from pathlib import Path

import story_forge as sf

HERE = Path(__file__).resolve().parent
FAMILIES = HERE / "forge_samples"
REPORT = HERE / "dashboard" / "overlap_repair_report.json"
BACKUP = HERE / "_overlap_repair_backup.tar.gz"
SHRINK_TOLERANCE = 0.85     # a rewrite this much shorter deleted something
GROW_TOLERANCE = 1.20       # a rewrite this much longer padded something


def families() -> list:
    return sorted(p for p in FAMILIES.glob("*") if p.is_dir())


def texts_for(folder: Path) -> dict:
    """The two accounts that ship, as text. The room is not this rule's business."""
    out = {}
    for key in ("origin", "villain_pov"):
        p = folder / ("%s.md" % key)
        if p.exists():
            body = p.read_text(encoding="utf-8").strip()
            if body:
                out[key] = body
    return out


def load_report() -> dict:
    try:
        return json.load(io.open(REPORT, encoding="utf-8"))
    except (OSError, ValueError):
        return {"schema": 1, "runs": []}


def save_report(rep: dict) -> None:
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    io.open(REPORT, "w", encoding="utf-8").write(
        json.dumps(rep, indent=2, ensure_ascii=False))


def snapshot(folders: list) -> str:
    """One archive of the files about to change, instead of 39 scattered backups."""
    if BACKUP.exists():
        return BACKUP.name
    with tarfile.open(BACKUP, "w:gz") as tar:
        for f in folders:
            p = f / "villain_pov.md"
            if p.exists():
                tar.add(str(p), arcname=str(p.relative_to(HERE)))
    return BACKUP.name


def plan(rows: list) -> str:
    lines = ["%-46s %5s %5s %5s" % ("family", "words", "runs", "long")]
    for folder, ov, words in rows:
        lines.append("%-46s %5d %5d %5d"
                     % (folder.name[:46], words, ov["total"], ov["longest"]["words"]))
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true",
                    help="actually call the model and write the repaired accounts")
    ap.add_argument("--limit", type=int, default=0, help="repair at most N families")
    ap.add_argument("--rounds", type=int, default=1,
                    help="how many repair rounds over still-dirty families")
    ap.add_argument("--min-interval", type=float, default=8.0,
                    help="floor between model calls (the client paces tokens too)")
    ap.add_argument("--model", default=sf.DEFAULT_MODEL)
    ap.add_argument("--max-calls", type=int, default=60,
                    help="hard stop, so a bad plan cannot spend the day's budget")
    args = ap.parse_args()

    rows = []
    for folder in families():
        texts = texts_for(folder)
        if len(texts) < 2:
            continue
        ov = sf.family_overlap(texts)
        if ov["ok"]:
            continue
        rows.append((folder, ov, len(texts["villain_pov"].split())))

    planned = len(rows)
    total_runs = sum(r[1]["total"] for r in rows)
    print("%d families carry borrowed wording between their two shipped accounts"
          % len(rows))
    print("%d six-word runs in total; one rewrite call each, plus retries.\n"
          % total_runs)
    print(plan(rows))

    if not args.apply:
        print("\nplan only - nothing spent, nothing written. Re-run with --apply.")
        return 0

    key = sf.resolve_api_key(None)
    if not key:
        print("\nNo GROQ_API_KEY (env or .env), so there is nothing to run.")
        return 2

    import verify_prototype
    if not verify_prototype.health_gate("the overlap repair"):
        return 3

    gen = sf.RateLimitedGroq(key, model=args.model, min_interval=args.min_interval)
    rep = load_report()
    started = time.time()
    repaired = skipped = rejected = failed = 0
    calls_at_start = gen.calls

    snapshot([r[0] for r in rows])

    for rnd in range(1, max(0, args.rounds) + 1):
        again = []
        for folder, ov, words in rows:
            if args.limit and (repaired + rejected + failed) >= args.limit:
                break
            if gen.calls - calls_at_start >= args.max_calls:
                print("\nhit --max-calls (%d); stopping cleanly." % args.max_calls)
                break
            # The report is a RECORD, not a lock. An earlier version skipped any
            # family whose current count matched its last recorded count, which is
            # every family a finished round had just improved - so a second pass over
            # the leftovers silently did nothing. A family is repaired when it is
            # still dirty, and re-running is how a second round happens.
            texts = texts_for(folder)
            cur = sf.family_overlap(texts)
            if cur["ok"]:
                continue
            before_runs = cur["total"]
            before_words = len(texts["villain_pov"].split())
            print("\n%s  (%d runs, longest %d words, %d words of prose)"
                  % (folder.name, before_runs, cur["longest"]["words"], before_words))
            rec = {"family": folder.name, "before": before_runs,
                   "before_words": before_words, "round": rnd,
                   "longest_before": cur["longest"]["words"],
                   "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            try:
                after_texts, info = sf.family_overlap_pass(gen, texts, verbose=False)
            except Exception as exc:                      # network, 429, bad reply
                print("   \u274c call failed: %s: %s" % (type(exc).__name__, exc))
                rec.update(status="error", error="%s: %s"
                           % (type(exc).__name__, str(exc)[:200]))
                rep.setdefault("runs", []).append(rec)
                save_report(rep)
                failed += 1
                continue

            new = after_texts.get("villain_pov", "")
            after_words = len(new.split())
            ratio = after_words / max(1, before_words)
            after_ov = sf.family_overlap(after_texts)
            rec.update(after=after_ov["total"], after_words=after_words,
                       longest_after=after_ov["longest"]["words"],
                       repaired=info.get("repaired"))
            if new == texts["villain_pov"] or after_ov["total"] >= before_runs:
                print("   \u21bb rewrite did not reduce the overlap - kept the draft")
                rec["status"] = "no-change"
                skipped += 1
            elif ratio < SHRINK_TOLERANCE or ratio > GROW_TOLERANCE:
                # The cheapest wrong answer: delete the copied paragraph.
                print("   \u21bb rewrite changed the length %d -> %d words (%.0f%%) - "
                      "rejected, kept the draft"
                      % (before_words, after_words, ratio * 100))
                rec["status"] = "length-rejected"
                rejected += 1
            else:
                sf._write_text_retry(folder / "villain_pov.md", new + "\n")
                print("   \u2705 %d -> %d six-word runs, %d -> %d words"
                      % (before_runs, after_ov["total"], before_words, after_words))
                rec["status"] = "repaired"
                repaired += 1
                if not after_ov["ok"]:
                    again.append(folder)
            rep.setdefault("runs", []).append(rec)
            save_report(rep)

        rows = [(f, sf.family_overlap(texts_for(f)), 0) for f in again]
        if not rows or rnd == args.rounds:
            break
        print("\nround %d: %d families still share wording - going again"
              % (rnd + 1, len(again)))

    rep["summary"] = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "families_seen": planned,
        "repaired": repaired, "no_change": skipped, "length_rejected": rejected,
        "errors": failed, "calls": gen.calls - calls_at_start,
        "tokens": gen.tokens_used, "seconds": round(time.time() - started, 1),
    }
    # A repair is several rounds, so the cost of the ARCHIVE is the sum of them, not
    # the last one. Without this the page would report a five-call job over a
    # forty-call archive.
    rep.setdefault("history", []).append(rep["summary"])
    rep["totals"] = {
        "rounds": len(rep["history"]),
        "calls": sum(int(h.get("calls") or 0) for h in rep["history"]),
        "tokens": sum(int(h.get("tokens") or 0) for h in rep["history"]),
        "seconds": round(sum(float(h.get("seconds") or 0) for h in rep["history"]), 1),
    }
    save_report(rep)

    left = 0
    for folder in families():
        texts = texts_for(folder)
        if len(texts) == 2 and not sf.family_overlap(texts)["ok"]:
            left += 1
    _t = rep["totals"]
    print("\nthis round: %d repaired, %d unchanged, %d rejected for length, %d errors, "
          "%d calls, %d tokens, %.0fs" % (repaired, skipped, rejected, failed,
                                          gen.calls - calls_at_start, gen.tokens_used,
                                          time.time() - started))
    print("all rounds: %d calls, %d tokens, %.0f min"
          % (_t["calls"], _t["tokens"], _t["seconds"] / 60.0))
    print("archive still dirty: %d families" % left)
    print("report: %s" % REPORT.relative_to(HERE))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
