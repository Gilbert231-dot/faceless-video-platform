#!/usr/bin/env python
"""Forge new story families without a person at the keyboard.

Runs in CI (.github/workflows/forge_families.yml) and by hand:

    python forge_autopilot.py --plan          # what would happen; spends nothing
    python forge_autopilot.py                 # forge 1 family (default), repair, gate
    python forge_autopilot.py --families 2
    python forge_autopilot.py --selftest      # offline checks, no key needed

WHAT ONE RUN DOES
-----------------
1. Reads the switch `FORGE_AUTOPILOT` (env wins, then the file; missing = off) and
   FORGE_MODE (through forge_mode.switch()). If either is off, it stops.
2. Counts the usable families in forge_samples_wheels/ that forge_days.json does not
   name - the same rule forge_mode.families() and resolve() use. If that count is at
   or above --target (default 14) it stops: the bank is full enough.
3. Runs `story_forge.py --auto --povs villain,bystander` for the missing families.
4. For each new folder: writes titles if they are missing, then measures the family
   with forge_recheck. If it has blockers, it runs the repair passes the forge
   already ships (--repair-family, and forge_continuity_repair for a continuity
   blocker), then measures again. Up to --rounds repair rounds.
5. Keeps ONLY publishable folders (all four required files plus forge_recheck exit
   0). A folder that still fails is deleted, so a blocked family never reaches the
   repo. The kept folder paths are printed one per line and, when asked, written to
   --kept-file for the workflow to commit.

The forge's anti-repetition ledger (FORGE_STATE.json) is updated by story_forge on
every run, including for a family that is later deleted: the premise stays spent so
the next run cannot pick it again.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FAMILIES = HERE / "forge_samples_wheels"
LEDGER = HERE / "forge_days.json"
STATE = HERE / "FORGE_STATE.json"
STYLE = HERE / "style_card.json"
SWITCH_FILE = HERE / "FORGE_AUTOPILOT"
REQUIRED = ("origin.md", "bystander_pov.md", "villain_pov.md", "titles.json")
TARGET_DEFAULT = 14
TRUTHY = ("on", "true", "1", "yes")


def _flag(raw) -> str:
    return "on" if str(raw or "").strip().lower() in TRUTHY else "off"


def autopilot_switch() -> str:
    """FORGE_AUTOPILOT env wins, then the file. Missing file = off."""
    raw = os.environ.get("FORGE_AUTOPILOT")
    if raw is None:
        try:
            raw = SWITCH_FILE.read_text(encoding="utf-8")
        except OSError:
            raw = ""
    return _flag(raw)


def usable_families(root: Path) -> list:
    """Families the pipeline could render: timestamped folders with all four files."""
    root = Path(root)
    if not root.is_dir():
        return []
    return sorted(
        (p for p in root.iterdir()
         if p.is_dir() and p.name[:8].isdigit()
         and all((p / f).exists() for f in REQUIRED)),
        key=lambda p: p.name)


def used_names(ledger_path: Path) -> set:
    try:
        data = json.loads(Path(ledger_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    days = data.get("days") if isinstance(data, dict) else None
    return {Path(d["folder"]).name for d in days or []
            if isinstance(d, dict) and d.get("folder")}


def unused_families(root: Path, ledger_path: Path) -> list:
    used = used_names(ledger_path)
    return [p for p in usable_families(root) if p.name not in used]


def _run(cmd: list, log=None) -> int:
    print("$ " + " ".join(str(c) for c in cmd), flush=True)
    proc = subprocess.run(cmd, cwd=str(HERE))
    if log:
        log.append((cmd, proc.returncode))
    return proc.returncode


def _forge(families_dir: Path, state: Path, style, model: str, batch: int) -> int:
    cmd = [sys.executable, "-u", "story_forge.py", "--auto",
           "--batch", str(batch), "--povs", "villain,bystander",
           "--out", str(families_dir), "--state", str(state),
           "--model", model]
    if style.exists():
        cmd += ["--style-card", str(style)]
    return _run(cmd)


def _retitle(folder: Path, state: Path, style, model: str) -> None:
    cmd = [sys.executable, "-u", "story_forge.py", "--retitle", str(folder),
           "--state", str(state), "--model", model]
    if style.exists():
        cmd += ["--style-card", str(style)]
    _run(cmd)


def _repair_family(folder: Path, state: Path, style, model: str) -> int:
    cmd = [sys.executable, "-u", "story_forge.py", "--repair-family", str(folder),
           "--no-critic", "--state", str(state), "--model", model]
    if style.exists():
        cmd += ["--style-card", str(style)]
    return _run(cmd)


def _repair_continuity(folder: Path, model: str) -> int:
    return _run([sys.executable, "-u", "forge_continuity_repair.py", str(folder),
                 "--apply", "--rounds", "2", "--model", model])


def _recheck(folder: Path) -> tuple:
    """(exit code, blockers) measured by forge_recheck, written to recheck.json."""
    rc = _run([sys.executable, "-u", "forge_recheck.py", str(folder), "--write"])
    blockers = []
    try:
        data = json.loads((folder / "recheck.json").read_text(encoding="utf-8"))
        blockers = list(data.get("publishable_blocked_by") or [])
    except (OSError, ValueError):
        blockers = ["recheck_failed"]
    return rc, blockers


def _sync_continuity(folder: Path) -> bool:
    """Fold an accepted continuity verdict into the run records.

    forge_continuity_repair writes its verdict to continuity.json; forge_recheck
    reads continuity from run_report.json / family.json and carries a failure it
    finds there forever. This copies an accepted (ok: true) verdict across so the
    render gate sees the repaired text's verdict, and leaves a failure alone.
    Returns True when the record was updated.
    """
    cpath = folder / "continuity.json"
    if not cpath.exists():
        return False
    try:
        verdict = json.loads(cpath.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if verdict.get("ok") is not True:
        return False
    changed = False
    for name in ("run_report.json", "family.json"):
        p = folder / name
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        node = data.get("manifest") if isinstance(data.get("manifest"), dict) else data
        old = node.get("continuity") if isinstance(node.get("continuity"), dict) else {}
        node["continuity"] = {**old, "ok": True,
                              "rechecked_from": "continuity.json",
                              "measured_at": verdict.get("measured_at")}
        p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                     encoding="utf-8")
        changed = True
    return changed


def finish_family(folder: Path, state: Path, style, model: str, rounds: int) -> bool:
    """Make one new family publishable or discard it. Returns True when kept."""
    for need in ("origin.md", "villain_pov.md", "bystander_pov.md"):
        if not (folder / need).exists():
            print("   incomplete family (no %s) - discarding %s" % (need, folder.name))
            shutil.rmtree(folder, ignore_errors=True)
            return False

    if not (folder / "titles.json").exists():
        for attempt in range(1, 3):
            print("   titles missing - retitle attempt %d/2" % attempt)
            _retitle(folder, state, style, model)
            if (folder / "titles.json").exists():
                break

    for rnd in range(0, rounds + 1):
        rc, blockers = _recheck(folder)
        missing = [f for f in REQUIRED if not (folder / f).exists()]
        if rc == 0 and not missing:
            print("   PUBLISHABLE: %s" % folder.name)
            return True
        print("   not publishable yet (round %d/%d): blockers=%s missing=%s"
              % (rnd, rounds, ", ".join(blockers) or "none", ", ".join(missing) or "none"))
        if rnd == rounds:
            break
        if "continuity" in blockers:
            _repair_continuity(folder, model)
            if _sync_continuity(folder):
                print("   continuity verdict updated from continuity.json")
        # --repair-family never rewrites titles (its plan says so). --retitle is the
        # pass that does, so a titles blocker gets one retitle per round.
        if any(b in ("titles", "title_hook") for b in blockers):
            print("   titles failed the gate - retitling")
            _retitle(folder, state, style, model)
        rest = [b for b in blockers if b not in ("continuity", "titles", "title_hook")]
        if rest or missing:
            _repair_family(folder, state, style, model)
        elif "continuity" in blockers:
            continue

    print("   still blocked (blockers=%s) - discarding %s"
          % (", ".join(blockers) or "none", folder.name))
    shutil.rmtree(folder, ignore_errors=True)
    return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--families", type=int, default=1,
                    help="how many new families to try in this run")
    ap.add_argument("--target", type=int,
                    default=int(os.environ.get("FORGE_BANK_TARGET") or TARGET_DEFAULT),
                    help="stop when this many unused families are in the bank")
    ap.add_argument("--rounds", type=int, default=2,
                    help="repair rounds per family before it is discarded")
    ap.add_argument("--model", default="openai/gpt-oss-120b")
    ap.add_argument("--families-dir", default=str(FAMILIES))
    ap.add_argument("--ledger", default=str(LEDGER))
    ap.add_argument("--state", default=str(STATE))
    ap.add_argument("--style-card", default=str(STYLE))
    ap.add_argument("--kept-file", default=None,
                    help="write the kept folder paths here, one per line")
    ap.add_argument("--plan", action="store_true",
                    help="print what would happen and exit; spends nothing")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()

    families_dir, ledger, state, style = (Path(args.families_dir), Path(args.ledger),
                                          Path(args.state), Path(args.style_card))
    unused = unused_families(families_dir, ledger)

    auto = autopilot_switch()
    import forge_mode
    forge_on = forge_mode.switch()

    print("FORGE_AUTOPILOT=%s  FORGE_MODE=%s" % (auto, forge_on))
    print("unused families in the bank: %d (target %d)" % (len(unused), args.target))

    if args.plan:
        if auto != "on":
            print("plan: switch is off - nothing would run")
        elif forge_on != "on":
            print("plan: FORGE_MODE is off - nothing would run")
        elif len(unused) >= args.target:
            print("plan: bank is full - nothing would run")
        else:
            n = min(max(1, args.families), args.target - len(unused))
            print("plan: would forge up to %d family(ies), repair, and keep only "
                  "publishable ones" % n)
        return 0

    if auto != "on":
        print("autopilot switch is off - nothing forged.")
        return 0
    if forge_on != "on":
        print("FORGE_MODE is off - nothing forged.")
        return 0
    if len(unused) >= args.target:
        print("bank is full (%d >= %d) - nothing forged." % (len(unused), args.target))
        return 0

    want = min(max(1, args.families), args.target - len(unused))
    before = {p.name for p in families_dir.iterdir() if p.is_dir()} if families_dir.is_dir() else set()
    rc = _forge(families_dir, state, style, args.model, want)
    after = {p.name for p in families_dir.iterdir() if p.is_dir()} if families_dir.is_dir() else set()
    new_names = sorted(after - before)
    print("\nnew folders from this run: %s" % (", ".join(new_names) or "none"))

    kept = []
    for name in new_names:
        folder = families_dir / name
        print("\n== %s ==" % name)
        if finish_family(folder, state, style, args.model, args.rounds):
            kept.append(folder)

    rel = []
    for folder in kept:
        try:
            rel.append(folder.resolve().relative_to(HERE).as_posix())
        except ValueError:
            rel.append(str(folder))
    for p in rel:
        print("KEPT %s" % p)
    if args.kept_file:
        Path(args.kept_file).write_text("\n".join(rel) + ("\n" if rel else ""),
                                        encoding="utf-8")
    print("\nforged this run: %d new folder(s), %d kept" % (len(new_names), len(kept)))
    if not new_names and rc != 0:
        return 1
    return 0


def selftest() -> int:
    """Offline: no key, no network, no model, no render."""
    failures = []

    def check(name, ok, detail=""):
        print(("  PASS  " if ok else "  FAIL  ") + name + ("" if ok else " - " + str(detail)))
        if not ok:
            failures.append(name)

    for raw, want in (("on", "on"), (" ON\n", "on"), ("true", "on"), ("off", "off"),
                      ("", "off"), (None, "off"), ("banana", "off")):
        check("flag %r -> %s" % (raw, want), _flag(raw) == want, _flag(raw))

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "families"
        root.mkdir()
        for stamp, slug in (("20260101-000000", "alpha"), ("20260102-000000", "beta")):
            d = root / ("%s-%s" % (stamp, slug))
            d.mkdir()
            for f in REQUIRED:
                (d / f).write_text("x", encoding="utf-8")
        broken = root / "20260103-000000-broken"
        broken.mkdir()
        (broken / "origin.md").write_text("x", encoding="utf-8")
        ledger = Path(tmp) / "days.json"
        ledger.write_text(json.dumps({"days": [
            {"date": "2026-01-04", "folder": "families/20260101-000000-alpha"}]}),
            encoding="utf-8")

        check("usable needs all four files",
              [p.name for p in usable_families(root)]
              == ["20260101-000000-alpha", "20260102-000000-beta"],
              [p.name for p in usable_families(root)])
        check("ledger names are excluded",
              [p.name for p in unused_families(root, ledger)]
              == ["20260102-000000-beta"],
              [p.name for p in unused_families(root, ledger)])
        check("missing ledger = nothing used",
              len(unused_families(root, Path(tmp) / "none.json")) == 2)

        (root / "20260102-000000-beta" / "titles.json").unlink()
        check("a family without titles is not counted",
              [p.name for p in unused_families(root, ledger)] == [],
              [p.name for p in unused_families(root, ledger)])

        # _sync_continuity: an accepted verdict updates both records; a failure
        # leaves the record untouched.
        fam = root / "20260101-000000-alpha"
        data = {"continuity": {"ok": False, "accounts": {"villain_pov": {}}},
                "publishable": False}
        for name in ("run_report.json", "family.json"):
            (fam / name).write_text(json.dumps(data), encoding="utf-8")
        (fam / "continuity.json").write_text(json.dumps({"ok": False}), encoding="utf-8")
        check("a failed continuity verdict is not folded in",
              _sync_continuity(fam) is False)
        (fam / "continuity.json").write_text(
            json.dumps({"ok": True, "measured_at": "2026-01-01T00:00:00+00:00"}),
            encoding="utf-8")
        check("an accepted continuity verdict is folded in", _sync_continuity(fam) is True)
        node = json.loads((fam / "run_report.json").read_text(encoding="utf-8"))
        check("...and says ok", node.get("continuity", {}).get("ok") is True, node)

    print("\n%s" % ("all forge_autopilot checks passed" if not failures
                    else "%d check(s) failed: %s" % (len(failures), failures)))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
