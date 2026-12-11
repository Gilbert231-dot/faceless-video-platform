#!/usr/bin/env python
"""The FORGE_MODE switch: one forged family supplies the day's three videos.

OFF is the default and the shipped state. Nothing in this file runs, and the daily
workflow shows a Reddit story through exactly the steps it has always used - one
video per batch, four batches a day.

ON changes three things and only three:

  where stories come from   a family already on disk (forge_samples_wheels/<slug>/)
                            instead of a story from reddit_stories/
  how many videos a day     three, one per batch, all from that one family:
                            batch 1 the narrator, 2 the onlooker, 3 the villain
  when the day ends         after batch 3 - batch 4 has no account to render

Everything downstream is the pipeline's own: the same TTS, captions, render,
metadata, upload, schedule and history steps. A family is refused before a frame is
rendered if `forge_recheck` measures a blocker, so the switch cannot ship a family
the forge itself would not publish.

The family is chosen once per day. Batch 1 picks the newest unused family and records
it in `forge_days.json`, which the workflow commits back with its other state files.
Batches 2 and 3 do not depend on that commit landing first: batch 1 hands the family
name to the next batch as the `family` workflow input (read here as `FORGE_FAMILY`), so a
slow or failed state push cannot make one day render two families. The ledger is what
stops a family being picked again on a later day, and a re-run of any batch that day
reuses the recorded family instead of spending a second one.

    python forge_mode.py --check                 # is the switch on? exit 0 = on
    python forge_mode.py --choose --batch 1      # print FORGE_FAMILY=<name> for the chain
    python forge_mode.py --plan --batch 2        # what would this batch render?
    python forge_mode.py --render --batch 2      # batch 2's video (called by CI)
    python forge_mode.py --selftest              # offline checks, spends nothing
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
FAMILIES = HERE / "forge_samples_wheels"
SWITCH_FILE = HERE / "FORGE_MODE"
LEDGER = HERE / "forge_days.json"

# The three videos, in the order the batches run. The values are forge_render's own
# --account choices, and each names the file it renders: <account>.md.
ACCOUNT_OF_BATCH = {1: "origin", 2: "bystander_pov", 3: "villain_pov"}

# A family is only usable for all three videos if all three accounts and the audited
# titles are there. Checked here so an incomplete folder is reported by name, not as
# a render that dies halfway.
REQUIRED = ("origin.md", "bystander_pov.md", "villain_pov.md", "titles.json")

TRUTHY = ("on", "true", "1", "yes")

def _switch_value(raw) -> str:
    """'on' for any of the usual truthy spellings, 'off' for everything else."""
    return "on" if str(raw or "").strip().lower() in TRUTHY else "off"


def switch() -> str:
    """The switch as the workflow sees it: FORGE_MODE env, then the FORGE_MODE file.

    The env wins so a local test can force a mode without editing a committed file;
    CI has no env set and reads the file, the same single-source-of-truth pattern as
    AUTOMATION_PAUSED / TIKTOK_ENABLED / YOUTUBE_PRIVACY. Missing file = off.
    """
    raw = os.environ.get("FORGE_MODE")
    if raw is None:
        try:
            raw = SWITCH_FILE.read_text(encoding="utf-8")
        except OSError:
            raw = ""
    return _switch_value(raw)


def families(families_dir=None) -> list:
    """The usable families on disk, oldest first (names are timestamped)."""
    root = Path(families_dir or FAMILIES)
    if not root.is_dir():
        return []
    return sorted((p for p in root.iterdir()
                   if p.is_dir() and p.name[:8].isdigit()
                   and all((p / f).exists() for f in REQUIRED)),
                  key=lambda p: p.name)


def _load_ledger(path) -> list:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    days = data.get("days") if isinstance(data, dict) else None
    return [d for d in days or []
            if isinstance(d, dict) and d.get("folder") and d.get("date")]


def _save_ledger(path, days) -> None:
    path = Path(path)
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps({"days": days}, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)  # atomic: a killed run leaves the old ledger, not half a file


def _folder_of(root: Path, name: str) -> Path:
    """The family folder a bare name or a ledger-style path points at.

    The chain input carries only the folder name (that is all a dispatch needs); the
    ledger stores `<families-dir>/<name>`, which still resolves on a runner, where the
    checkout path differs every run. Both are accepted here.
    """
    raw = Path(str(name).strip().rstrip("/"))
    if raw.is_absolute():
        return raw
    if (root / raw.name).is_dir():
        return root / raw.name
    return root.parent / raw


def resolve(batch, today=None, families_dir=None, ledger_path=None,
            write=False, family=None) -> tuple:
    """Which family and account this batch renders. Returns (plan, error).

    One family per day. `family` is the name batch 1 passed down the chain; when it is
    given it wins over the ledger, because it is the family that day is already
    rendering anything for. Without it the first batch of the day picks the newest
    unused family and records it, and the later batches read that record. Nothing is
    written unless `write` is set, so --plan is free.
    """
    account = ACCOUNT_OF_BATCH.get(int(batch))
    if account is None:
        return None, ("batch %s has no account in forge mode - a day is three videos "
                      "(1 narrator, 2 onlooker, 3 villain)" % batch)

    today = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    root = Path(families_dir or FAMILIES)
    days = _load_ledger(ledger_path or LEDGER)
    named = str(family or "").strip()

    if named:
        folder = _folder_of(root, named)
        missing = [f for f in REQUIRED if not (folder / f).exists()]
        if not folder.is_dir() or missing:
            return None, ("FORGE_FAMILY=%s is not a usable family under %s (%s)"
                          % (named, root, "not a folder" if not folder.is_dir()
                             else "missing " + ", ".join(missing)))
        chosen = {"date": today, "folder": "%s/%s" % (root.name, folder.name)}
        if write:
            # One record per day: a batch handed a family replaces that day's pick
            # rather than adding a second, so the day can only ever name one family.
            kept = [d for d in days if d.get("date") != today]
            _save_ledger(ledger_path or LEDGER,
                         kept + [{"date": today, "folder": chosen["folder"]}])
    else:
        chosen = next((d for d in reversed(days) if d.get("date") == today), None)

    if chosen is None:
        used = {Path(d["folder"]).name for d in days}
        available = [p for p in families(root) if p.name not in used]
        if not available:
            return None, ("forge mode is on but there is no unused family to render. "
                          "Forge one, commit its folder under forge_samples_wheels/, or "
                          "set FORGE_MODE back to 'off'.")
        # Written relative to the folder's parent, POSIX-style, so the committed
        # ledger means the same thing on a runner (where $GITHUB_WORKSPACE differs
        # every run) and on this machine.
        chosen = {"date": today, "folder": "%s/%s" % (root.name, available[-1].name)}
        if write:
            _save_ledger(ledger_path or LEDGER, days + [{"date": today,
                                                         "folder": chosen["folder"]}])

    folder = Path(chosen["folder"])
    if not folder.is_absolute():
        folder = root.parent / folder
    if not (folder / (account + ".md")).exists():
        return None, "%s has no %s.md" % (folder, account)
    return {"date": chosen["date"], "batch": int(batch), "account": account,
            "family": folder.name, "folder": str(folder)}, None


def render(batch) -> int:
    """Render this batch's video. Prints the workflow's own last-line JSON contract.

    Always on the runner's own footage and configured voice: a CI checkout has no
    broll_library/ to plan over, and the desktop planner is what `forge_render.py`
    already defaults to when run by hand.
    """
    # Batch 1 passed the family down the chain; on batch 1 itself this is empty and
    # resolve() picks the day's family and records it.
    plan, error = resolve(batch, write=True, family=os.environ.get("FORGE_FAMILY"))
    if error:
        print("\u274c %s" % error)
        print(json.dumps({"status": "error", "error": error}))
        return 2

    print("\U0001f9ec forge mode: batch %d -> %s of %s" % (plan["batch"],
                                                       plan["account"], plan["family"]))
    print("   family  %s" % plan["folder"])
    cmd = [sys.executable, "forge_render.py", plan["folder"],
           "--account", plan["account"], "--footage", "pipeline",
           "--engine", "pipeline"]
    rc = subprocess.call(cmd, cwd=str(HERE))
    status = "success" if rc == 0 else "error"
    if rc != 0:
        print("\u274c forge_render exited %d for %s of %s"
              % (rc, plan["account"], plan["family"]))
    # The workflow reads the LAST line as JSON (same contract as
    # generate_video_from_reddit), so this must be printed last, always.
    print(json.dumps({"status": status, "family": plan["family"],
                      "account": plan["account"], "batch": plan["batch"]}))
    return 0 if rc == 0 else 1


def choose(batch) -> int:
    """Name the day's family for the chain, as a line the workflow can keep.

    Only `FORGE_FAMILY=<name>` goes to stdout, so the step appends it straight to
    $GITHUB_ENV; everything a person reads goes to stderr. A day that cannot name its
    family stops here, before three renders are paid for.
    """
    plan, error = resolve(batch, write=True, family=os.environ.get("FORGE_FAMILY"))
    if error:
        sys.stderr.write("\u274c %s\n" % error)
        return 1
    sys.stderr.write("\U0001f9ec forge mode: batch %d -> %s of %s\n"
                     % (plan["batch"], plan["account"], plan["family"]))
    print("FORGE_FAMILY=%s" % plan["family"])
    return 0


def selftest() -> int:
    """Offline: no network, no model, no render, no API spend."""
    import tempfile

    failures = []

    def check(name, ok, detail=""):
        print(("  PASS  " if ok else "  FAIL  ") + name + ("" if ok else " - " + str(detail)))
        if not ok:
            failures.append(name)

    for raw, want in ((("on"), "on"), (" ON\n", "on"), ("true", "on"), ("off", "off"),
                      ("", "off"), (None, "off"), ("banana", "off")):
        check("switch %r -> %s" % (raw, want), _switch_value(raw) == want, _switch_value(raw))

    check("batches 1-3 map to the three accounts",
          ACCOUNT_OF_BATCH == {1: "origin", 2: "bystander_pov", 3: "villain_pov"},
          ACCOUNT_OF_BATCH)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "families"
        ledger = Path(tmp) / "days.json"
        for stamp, slug in (("20260101-000000", "alpha"), ("20260102-000000", "beta"),
                            ("20260103-000000", "gamma")):
            d = root / ("%s-%s" % (stamp, slug))
            d.mkdir(parents=True)
            for f in REQUIRED:
                (d / f).write_text("x", encoding="utf-8")
        # an incomplete family must be ignored, and must not win by being newest
        (root / "20260104-000000-broken").mkdir()
        (root / "20260104-000000-broken" / "origin.md").write_text("x", encoding="utf-8")

        check("an incomplete family is not offered",
              [p.name for p in families(root)]
              == ["20260101-000000-alpha", "20260102-000000-beta",
                  "20260103-000000-gamma"], [p.name for p in families(root)])

        plan, err = resolve(1, today="2026-01-05", families_dir=root,
                            ledger_path=ledger, write=False)
        check("--plan picks the newest usable family", err is None
              and plan["family"] == "20260103-000000-gamma", (plan, err))
        check("--plan writes nothing", _load_ledger(ledger) == [])

        plan, err = resolve(1, today="2026-01-05", families_dir=root,
                            ledger_path=ledger, write=True)
        check("batch 1 records the day's family", err is None and len(_load_ledger(ledger)) == 1,
              _load_ledger(ledger))
        first = (plan or {}).get("family")
        check("batch 1 renders the narrator",
              (plan or {}).get("account") == "origin", plan)

        plan, err = resolve(2, today="2026-01-05", families_dir=root,
                            ledger_path=ledger, write=True)
        check("batch 2 reuses the same family as the onlooker",
              err is None and plan["family"] == first and plan["account"] == "bystander_pov",
              (plan, err))
        plan, err = resolve(3, today="2026-01-05", families_dir=root,
                            ledger_path=ledger, write=True)
        check("batch 3 reuses it as the villain",
              err is None and plan["family"] == first and plan["account"] == "villain_pov",
              (plan, err))
        check("three batches left one ledger entry", len(_load_ledger(ledger)) == 1,
              _load_ledger(ledger))

        plan, err = resolve(4, today="2026-01-05", families_dir=root, ledger_path=ledger)
        check("batch 4 has no account, and says so", plan is None and "no account" in err, err)

        plan, err = resolve(1, today="2026-01-06", families_dir=root,
                            ledger_path=ledger, write=True)
        check("the next day takes the next newest unused family",
              err is None and plan["family"] == "20260102-000000-beta", (plan, err))

        plan, err = resolve(1, today="2026-01-07", families_dir=root,
                            ledger_path=ledger, write=True)
        plan, err = resolve(1, today="2026-01-08", families_dir=root,
                            ledger_path=ledger, write=True)
        check("a day with no unused family is refused, not repeated",
              plan is None and "no unused family" in err, err)

        empty = Path(tmp) / "empty"
        plan, err = resolve(1, today="2026-01-05", families_dir=empty,
                            ledger_path=Path(tmp) / "none.json")
        check("a missing folder is refused with a usable message",
              plan is None and "no unused family" in err, err)

        # The chain input is the authority for batches 2 and 3: batch 1 hands its
        # family down, and the later batch must render THAT family whether or not the
        # state push that records it has landed yet.
        plan, err = resolve(2, today="2026-01-09", families_dir=root, ledger_path=ledger,
                            write=True, family="20260101-000000-alpha")
        check("a family handed down the chain is the one that renders",
              err is None and plan["family"] == "20260101-000000-alpha"
              and plan["account"] == "bystander_pov", (plan, err))
        check("...and it becomes that day's single ledger record",
              [d["folder"] for d in _load_ledger(ledger) if d["date"] == "2026-01-09"]
              == ["families/20260101-000000-alpha"], _load_ledger(ledger))
        plan, err = resolve(3, today="2026-01-09", families_dir=root, ledger_path=ledger,
                            write=True, family="20260101-000000-alpha")
        check("...so the villain renders the same family, not a second one",
              err is None and plan["account"] == "villain_pov"
              and len([d for d in _load_ledger(ledger)
                       if d["date"] == "2026-01-09"]) == 1, _load_ledger(ledger))

        plan, err = resolve(2, today="2026-01-09", families_dir=root, ledger_path=ledger,
                            write=True, family="20260104-000000-broken")
        check("a family handed down the chain is still checked, not trusted",
              plan is None and "missing" in err, err)
        plan, err = resolve(2, today="2026-01-09", families_dir=root, ledger_path=ledger,
                            write=True, family="no-such-family")
        check("a family name that is not on disk is refused",
              plan is None and "not a usable family" in err, err)

        # A stale or mistyped input must not silently fall back to another family.
        plan, err = resolve(2, today="2026-01-09", families_dir=root, ledger_path=ledger,
                            write=False, family="  ")
        check("an empty chain input falls back to the day's record",
              err is None and plan["family"] == "20260101-000000-alpha", (plan, err))

    print("\n%s" % ("\u2705 all forge_mode checks passed" if not failures
                    else "\u274c %d check(s) failed: %s" % (len(failures), failures)))
    return 0 if not failures else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="exit 0 when the switch is on")
    ap.add_argument("--choose", action="store_true",
                    help="print FORGE_FAMILY=<name> for this batch (CI, before the render)")
    ap.add_argument("--plan", action="store_true",
                    help="print what this batch would render, spend nothing")
    ap.add_argument("--render", action="store_true", help="render this batch's video")
    ap.add_argument("--batch", type=int, default=None, help="the batch number (1-4)")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if args.check:
        mode = switch()
        print("FORGE_MODE=%s" % mode)
        return 0 if mode == "on" else 1
    if not (args.choose or args.plan or args.render):
        ap.error("one of --check, --choose, --plan, --render or --selftest is required")
    if args.batch is None:
        ap.error("--choose, --plan and --render need --batch")

    if switch() != "on":
        print("forge mode is off - the Reddit story path runs unchanged.")
        return 0

    if args.choose:
        return choose(args.batch)

    if args.plan:
        plan, error = resolve(args.batch, family=os.environ.get("FORGE_FAMILY"))
        if error:
            print("\u274c %s" % error)
            return 1
        print("forge mode   on")
        print("batch        %d" % plan["batch"])
        print("account      %s (%s.md)" % (plan["account"], plan["account"]))
        print("family       %s" % plan["family"])
        print("chain input  %s" % (os.environ.get("FORGE_FAMILY") or "none (this batch "
                                                                  "picks and records it)"))
        print("folder       %s" % plan["folder"])
        print("(nothing rendered, nothing spent; forge_render re-runs the gate)")
        return 0

    return render(args.batch)


if __name__ == "__main__":
    sys.exit(main())
