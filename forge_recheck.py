#!/usr/bin/env python
"""Re-measure a forged family from disk, without a model call.

`run_report.json` and `family.json` are the record of a RUN. When the prose is edited
afterwards - by hand, by a repair script, or by a rebuild - that record stops describing
the files, and the next reader has no way to tell which of the two is true. That is how
the first family shipped a report saying "474 words, blocked for length" about a file of
724, and how two wheels families still say `publishable: false` about accounts that are
now inside their bands.

This is the current verdict, measured on the files as they are:

    python forge_recheck.py <folder>            # print it
    python forge_recheck.py <folder> --write    # also write it down

`--write` writes `recheck.json` AND puts the same measured keys back into the run's own
records (`run_report.json`, and `manifest` inside `family.json`), recomputing
`publishable` from them - so the flag a reader trusts cannot disagree with the prose.
Everything the run recorded that this cannot measure (generation counts, the audits, the
model) is left exactly as the run wrote it.

What it can measure locally: the length contract, filler and commentary on every
account that ships (the onlooker included), the onlooker's roster cues against the
bible's casting, rule 4.5.7 (wording shared between siblings) and the title audit.
What it cannot: continuity, which
needs a model to compare what the accounts CLAIM - it is reported as not measured rather
than assumed clean, and a continuity failure the run did measure is carried, never
cleared.

Exit code: 0 every check passes, 1 something is blocked, 2 the folder is not a family.
"""

import argparse
import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import story_forge as sf

ACCOUNT_FILES = (("origin", "origin.md"), ("villain_pov", "villain_pov.md"),
                 ("bystander_pov", "bystander_pov.md"))

# The keys this script is allowed to overwrite in the run's records. Everything else in
# those files describes the run itself and is not this script's to touch.
VERDICT_KEYS = ("length_contract", "filler", "commentary", "onlooker_shape",
                "family_overlap")


def read_texts(folder: Path) -> dict:
    out = {}
    for acct, name in ACCOUNT_FILES:
        p = folder / name
        if not p.exists():
            continue
        body = p.read_text(encoding="utf-8").strip()
        if body:
            out[acct] = body
    return out


def read_titles(folder: Path) -> dict:
    p = folder / "titles.json"
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    titles = data.get("titles") if isinstance(data, dict) else None
    return titles if isinstance(titles, dict) else {}


def read_record(folder: Path) -> dict:
    """The run's own record, preferring run_report.json over family.json."""
    for name in ("run_report.json", "family.json"):
        p = folder / name
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        nested = data.get("manifest")
        return nested if isinstance(nested, dict) else data
    return {}


def read_scene(folder: Path) -> dict:
    """The bible's casting: how many people watched, and who leads them.

    The run records this as `bystander_scene`, and the onlooker's voice is right or
    wrong only against it — a group account needs its plurals, a solo account must
    have none. When the record is missing the bible on disk still answers the question,
    so an older folder is gated on its own roster instead of waved through.
    """
    scene = read_record(folder).get("bystander_scene")
    if isinstance(scene, dict) and int(scene.get("onlookers") or 0) > 0:
        return scene
    bible_p = folder / "bible.json"
    if bible_p.exists():
        try:
            return sf.bystander_scene(json.loads(bible_p.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError, TypeError, ValueError):
            pass
    return scene if isinstance(scene, dict) else {}


def measure(folder: Path, account: str | None = None) -> dict:
    """Re-measure the folder. `account` scopes the spoken-hook blocker to the account
    a render speaks ("origin", "villain_pov", "bystander_pov"); without it the family's
    verdict holds both hook accounts, the narrator and the one who did it.
    """
    texts = read_texts(folder)
    if "origin" not in texts:
        return {}
    # The run holds the onlooker to the same band, filler and commentary ceilings as the
    # other two accounts (see the `_shipped` list in story_forge), so a recheck that
    # skipped it would call a family clean while the run that produced it blocked it.
    shipped = [a for a in ("origin", "villain_pov", "bystander_pov") if a in texts]
    titles = read_titles(folder)
    manifest: dict = {
        "length_contract": sf.measure_length_contract(texts, shipped),
        "filler": sf.measure_filler(texts, shipped),
        "commentary": sf.measure_commentary(texts, shipped),
        "family_overlap": sf.family_overlap(texts) if len(texts) > 1 else {"ok": True},
    }
    if titles:
        # Scored on the title plus the account's first words, the way tasks.py scores
        # what it is about to speak - a title alone is only part of the opener.
        manifest["titles"] = {"audit": sf.title_audit(titles, texts)}
    # The onlooker's rules are the only ones that depend on the casting, so the scene
    # is read rather than assumed: a group account with one plural is the wrong voice
    # however neatly it sits inside the word band.
    manifest["onlooker_shape"] = sf.measure_onlooker_shape(texts, read_scene(folder))
    _old_ct = read_record(folder).get("continuity") or {}
    if isinstance(_old_ct, dict) and _old_ct.get("accounts") and _old_ct.get("ok") is False:
        # A continuity failure the run measured is still true. This cannot re-measure
        # it, so it is carried into the verdict rather than quietly dropped.
        manifest["continuity"] = _old_ct
    else:
        manifest["continuity"] = {
            "not_measured": "needs a model call - run the family or continuity_audit()"}
    manifest["publishable_blocked_by"] = sf.publish_blockers(manifest, account=account)
    # Which render this verdict judged. A scoped verdict is not the family's verdict:
    # the same folder can be publishable as the narrator and blocked as the villain.
    manifest["hook_scope"] = account or "family"
    manifest["accounts"] = {
        a: {"words": len(texts[a].split()),
            "filler_pct": manifest["filler"]["accounts"].get(a, {}).get("pct"),
            "commentary_pct": manifest["commentary"]["accounts"].get(a, {}).get("pct")}
        for a in shipped}
    manifest["measured_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return manifest


def merge_verdict(path: Path, verdict: dict) -> bool:
    """Write this verdict over the run's copy of it, in place, and nothing else."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return False
    if not isinstance(data, dict):
        return False
    node = data.get("manifest") if isinstance(data.get("manifest"), dict) else data
    for key in VERDICT_KEYS:
        if key in verdict:
            node[key] = verdict[key]
    _audit = (verdict.get("titles") or {}).get("audit")
    if _audit:
        # Keep the titles themselves: the run wrote {"final", "audit", "pass"} and only
        # the audit half is re-derived here.
        node["titles"] = dict(node.get("titles") or {}, audit=_audit)
    if (verdict.get("continuity") or {}).get("accounts"):
        node["continuity"] = verdict["continuity"]
    blockers = verdict["publishable_blocked_by"]
    node["publishable_blocked_by"] = blockers
    node["publishable"] = not blockers
    node["hook_scope"] = verdict.get("hook_scope") or "family"
    node["verdict_source"] = "forge_recheck"
    node["rechecked_at"] = verdict["measured_at"]
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", help="the family folder, e.g. forge_samples/<stamp>-<slug>")
    ap.add_argument("--write", action="store_true",
                    help="write recheck.json and update the run's own verdict")
    ap.add_argument("--account", default=None,
                    choices=["origin", "villain_pov", "bystander_pov"],
                    help="scope the spoken-hook blocker to this account's render")
    args = ap.parse_args()
    folder = Path(args.folder)
    if not folder.is_dir():
        print("not a folder: %s" % folder)
        return 2
    manifest = measure(folder, account=args.account)
    if not manifest:
        print("no origin.md in %s - not a family" % folder)
        return 2

    print(folder.name)
    for acct, v in manifest["accounts"].items():
        print("  %-12s %4d words | filler %.1f%% | commentary %.1f%%"
              % (acct, v["words"], v["filler_pct"] or 0.0, v["commentary_pct"] or 0.0))
    _lc = manifest["length_contract"]
    print("  contract     %s" % ("in band" if _lc.get("ok") else
                                 "out: %s" % ", ".join(_lc.get("missed") or [])))
    _ov = manifest["family_overlap"]
    print("  rule 4.5.7   %s" % ("0 shared runs" if _ov.get("ok") else
                                 "%d shared run(s)" % (_ov.get("total") or 0)))
    for _acct, _v in (manifest.get("onlooker_shape") or {}).get("accounts", {}).items():
        print("  onlooker     %s voice, %d group cue(s)%s"
              % (_v["mode"] or "no roster", _v["group_cues"],
                 "" if _v["ok"] else
                 "  \u26a0 needs %d" % _v["needs"] if _v["mode"] == "group"
                 else "  \u26a0 solo account"))
    _ta = (manifest.get("titles") or {}).get("audit") or {}
    if _ta:
        _bad = [_a for _a, _v in _ta.items()
                if isinstance(_v, dict) and _v.get("ok") is False]
        print("  titles       %s" % ("pass" if _ta.get("ok") else
                                     "FAIL: %s" % ", ".join(_bad)))
        _hk = _ta.get("hook") or {}
        _gated = _hk.get("gated") or []
        print("  spoken hook  %s (bar %s, gated: %s)"
              % ("pass" if _hk.get("ok") else "weak: %s" % ", ".join(_hk.get("weak") or []),
                 _hk.get("bar"), ", ".join(_gated) or "none"))
        # Scored for every account, but only the narrator's score can refuse a render.
        # Shown anyway, so a low opener is never hidden by the fact that it passes.
        _below = [a for a in (_hk.get("below_bar") or []) if a not in _gated]
        if _below:
            print("  ...below bar  %s - recorded, not gated" % ", ".join(_below))
    _ct = manifest.get("continuity") or {}
    print("  continuity   %s" % ("run's failure kept: %d claim(s)"
                                 % (len(_ct.get("accounts") or {}))
                                 if _ct.get("accounts") else
                                 "not measured here (model check)"))
    blockers = manifest["publishable_blocked_by"]
    print("  blockers     %s" % (", ".join(blockers) if blockers else "none"))
    print("  publishable  %s" % ("false" if blockers else "true"))
    if args.write:
        out = folder / "recheck.json"
        io.open(out, "w", encoding="utf-8").write(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
        print("  written      %s" % out.name)
        for name in ("run_report.json", "family.json"):
            p = folder / name
            if p.exists() and merge_verdict(p, manifest):
                print("  updated      %s (publishable=%s)"
                      % (name, "false" if blockers else "true"))
    return 0 if not blockers else 1


if __name__ == "__main__":
    sys.exit(main())
