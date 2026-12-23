#!/usr/bin/env python
"""Repair the borrowed life out of a forged family, one account at a time.

`continuity_repair_rounds()` does the work: it audits the follow-up account against
the narrator's, rewrites the sentences that claim somebody else's life, audits the
rewrite, and goes again while the count is still falling. This is the entry point for
a family already on disk, so a broken story can be repaired without re-forging the
whole thing - and without anyone editing the account by hand.

What it will not do:
  * rewrite `origin.md`. The narrator's account is what the others are measured against.
  * keep a rewrite that leaves MOST of the flagged sentences in place, leaves its word
    window, pads (filler or commentary), or that a second audit still contradicts. The
    window is the account's band when the draft meets it, and the draft's OWN length
    (85%-120%) when it does not - an account forged at 396 words cannot be repaired
    into a 690-word band without inventing the sentences the repair forbids, and on
    2026-10-25 that gate refused every rewrite of two shipped families before the copy
    was ever counted. Most of
    them given back is kept as a partial repair: demanding all of them at once threw
    away six fixes out of seven on 2026-10-24 and moved the family nowhere.
  * keep a rewrite that invents sentences. A repair SUBSTITUTES: it has to come back
    with no more sentences than it went out with (`continuity_in_place()`), so a
    replacement stands where a flagged sentence stood and nothing is added. That is the
    failure of 2026-10-25 - four counted copies given back, three sentences written that
    the draft never had, and the whole rewrite refused by the audit that read them as
    the theft in new words. The refusal now happens before the second audit is paid for.
  * keep a rewrite that MOVED the theft, unless it moved it and gave nothing back. A
    contradiction the draft never contained was written by the rewrite, so it is
    weighed: kept when a number that cannot move fell - a copied sentence given back,
    or a claim of the narrator's no longer asserted in the account's own words - and
    refused when the rewrite both moved the theft and left MORE of it behind, which is
    the 4 -> 1 -> 3 churn of 2026-10-23. It is also refused when the only thing it
    changed was the wording: a paraphrase is the same claim, counted from the text by
    `continuity_claims()`, and on 2026-10-30 that count let one onto disk while the
    audit read "no worse", which is what this gate now stops.
  * weigh a reply that refutes itself. A quote whose own reason names the account's own
    speaker is that speaker's life, not a theft; the audit discards it and counts the
    discard (`self_dropped`). On 2026-10-29 the offender was flagged seven times for her
    own acts, with her own name written as the owner in every entry.
  * call a family clean on one audit. One clean reading is a sample - the same untouched
    draft was flagged 5, then 3, then 7 times on 2026-10-24 - so a clean verdict costs a
    second audit that has to agree. A dirty reading is acted on at once and never
    confirmed.
  * count a sample as the answer. A narrator-only sentence still sitting in another
    account word for word is counted from the TEXT (`continuity_ownership()`), and so is
    a fact of the narrator's still asserted in an account's own words
    (`continuity_claims()`). The same family always reports the same two numbers, and
    "zero" is something a repair can actually reach - see `--ownership` and `--claims`,
    which measure them with no key and no calls.

Usage
    python forge_continuity_repair.py <folder>            # plan only, spends nothing
    python forge_continuity_repair.py <folder> --apply    # audit, repair, re-audit, repair
    python forge_continuity_repair.py <folder> --apply --rounds 1   # one round only
    python forge_continuity_repair.py --all --apply       # every family on disk
    python forge_continuity_repair.py --ownership --all   # the deterministic count only
    python forge_continuity_repair.py --claims --all      # the paraphrase count only
    python forge_continuity_repair.py --selfcheck         # offline proof, no key, no calls

Exit codes
    0  every family ended clean or fully repaired
    1  a family still contradicts - including one that was only partly repaired - or a
       call failed, so a wrapper can notice
    2  bad arguments, no families, or no API key

The report is `dashboard/continuity_repair_report.json`, appended per family, and the
accepted verdict is written next to the family as `continuity.json`.
"""

import argparse
import glob
import io
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import story_forge as sf

HERE = Path(__file__).resolve().parent
FAMILIES = HERE / "forge_samples"
REPORT = HERE / "dashboard" / "continuity_repair_report.json"
ACCOUNT_FILES = {"origin": "origin.md", "villain_pov": "villain_pov.md",
                 "bystander_pov": "bystander_pov.md"}
# `repaired` is in the verdict file as well as the dashboard report: it is where a
# refusal records why it refused (the attempts, the sentence still kept, the theft that
# MOVED), and a verdict that says only "not ok" sends the reader to the console.
FIXED = ("ok", "before", "after", "passes", "disagreed", "repaired", "accounts",
         "missed", "calls", "history", "error", "ownership_before",
         "ownership_after", "claims_before", "claims_after")


def folders(all_families: bool, one: str | None) -> list:
    if one:
        p = Path(one)
        return [p] if p.is_dir() else []
    if not all_families:
        return []
    return sorted(Path(d) for d in glob.glob(str(FAMILIES / "*")) if os.path.isdir(d))


def texts_for(folder: Path) -> dict:
    out = {}
    for acct, name in ACCOUNT_FILES.items():
        p = folder / name
        if not p.exists():
            continue
        body = p.read_text(encoding="utf-8").strip()
        if body:
            out[acct] = body
    return out


def bible_for(folder: Path) -> dict:
    p = folder / "bible.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load_report() -> dict:
    try:
        return json.load(io.open(REPORT, encoding="utf-8"))
    except (OSError, ValueError):
        return {"schema": 1, "runs": []}


def save_report(rep: dict) -> None:
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    io.open(REPORT, "w", encoding="utf-8").write(
        json.dumps(rep, indent=2, ensure_ascii=False))


def exit_code(counts: dict) -> int:
    """0 when every family ended clean or fully repaired, 1 when one did not.

    A refused, errored or only PARTLY repaired family still contradicts on disk, so
    returning 0 would tell a wrapper the job was done when the drafts are still broken.
    """
    return 0 if not (counts.get("refused") or counts.get("error")
                     or counts.get("partial")) else 1


def repair_folder(gen, folder: Path, rounds: int, rep: dict) -> dict:
    """Repair one family in place, append its record to `rep`, return the record.

    Split out of main() so the selfcheck can drive the real thing - the same audit,
    the same gates, the same file write, the same verdict - against a fake model.
    """
    texts = texts_for(folder)
    if len(texts) < 2:
        rec = {"family": folder.name, "status": "skipped",
               "why": "needs origin.md plus at least one other account",
               "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        rep.setdefault("runs", []).append(rec)
        return rec

    print("\n%s" % folder.name)
    before_calls = gen.calls
    try:
        after, info = sf.continuity_repair_rounds(gen, texts, verbose=True,
                                                  bible=bible_for(folder),
                                                  rounds=rounds)
    except Exception as exc:                       # network, 429, bad reply
        print("   call failed: %s: %s" % (type(exc).__name__, exc))
        rec = {"family": folder.name, "status": "error",
               "error": "%s: %s" % (type(exc).__name__, str(exc)[:200]),
               "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        rep.setdefault("runs", []).append(rec)
        return rec

    rec = {"family": folder.name, "applied": info.get("applied"),
           "before": info.get("before"), "after": info.get("after"),
           # The stable pair: copies counted from the text, before and after. `before`
           # and `after` are two samples of two texts and will not agree twice.
           "ownership_before": info.get("ownership_before"),
           "ownership_after": info.get("ownership_after"),
           # The same kind of number for the paraphrase: a fact of the narrator's still
           # asserted in an account's OWN words. Copies at zero and claims still
           # falling is a repair; copies at zero and claims unchanged is not.
           "claims_before": info.get("claims_before"),
           "claims_after": info.get("claims_after"),
           "ok": info.get("ok"), "passes": info.get("passes"),
           "disagreed": info.get("disagreed"), "repaired": info.get("repaired"),
           "rounds": info.get("history"),
           "calls": gen.calls - before_calls,
           "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    if info.get("applied"):
        for acct, body in after.items():
            if body == texts.get(acct):
                continue
            sf._write_text_retry(folder / ACCOUNT_FILES[acct], body + "\n")
        # A partial repair is a real result - the account on disk is better than the one
        # that was there - but the family still contradicts, so it is NOT "repaired" and
        # a wrapper must not read it as a finished job.
        rec["status"] = "repaired" if info.get("ok") else "partial"
    elif info.get("ok"):
        rec["status"] = "clean"
    elif info.get("error"):
        # The call never returned, so the draft was never measured against a rewrite.
        # Counting that as a refusal would blame the model for the network.
        rec["status"] = "error"
        rec["error"] = info["error"]
    else:
        rec["status"] = "refused"
        # A refusal is a rewrite that was measured and not kept. Writing it down is
        # the difference between "try again" and knowing what the model actually
        # wrote: this family was refused three times for reasons that could only be
        # guessed at from a token count.
        for _acct, _body in (info.get("candidates") or {}).items():
            _name = "continuity_candidate_%s.md" % _acct
            sf._write_text_retry(folder / _name, _body + "\n")
            rec.setdefault("candidate", _name)

    verdict = {k: info.get(k) for k in FIXED if info.get(k) is not None}
    verdict["model"] = getattr(gen, "model", "")
    verdict["measured_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    io.open(folder / "continuity.json", "w", encoding="utf-8").write(
        json.dumps(verdict, indent=2, ensure_ascii=False) + "\n")
    rep.setdefault("runs", []).append(rec)
    return rec


def ownership_table(rows: list, claims: bool = False) -> int:
    """The deterministic count per family: no key, no calls, nothing written.

    Every other number this tool prints is a model's sample of a model's sample. These
    are read out of the files: a first-person sentence of `origin.md` that appears word
    for word in another account is one theft, and a fact of `origin.md` that another
    account still asserts in its OWN words is one claim - today and tomorrow, the same
    number. That is what a fixture is planted against and what a repair is measured to
    zero on. `--claims` counts the second: the paraphrase a copy count cannot see.
    """
    if not rows:
        print("give a folder, or --all")
        return 2
    total = 0
    shared = 0
    clean = 0
    seen = 0
    possible = 0
    what = "claims" if claims else "thefts"
    print("%-58s %-6s %s" % ("family", what, "accounts"))
    for folder in rows:
        texts = texts_for(folder)
        if len(texts) < 2:
            continue
        seen += 1
        if claims:
            own = sf.continuity_claims(texts)
            brief = sf.claims_brief(own)
        else:
            own = sf.continuity_ownership(texts)
            brief = sf.ownership_brief(own)
        total += own["total"]
        possible += len(own.get("possible") or [])
        shared += int(own.get("exempt") or 0)
        clean += 1 if own["total"] == 0 else 0
        print("%-58s %-6d %s"
              % (folder.name[:58], own["total"],
                 ", ".join("%s %d" % (a, v["count"])
                           for a, v in own["accounts"].items())))
        for line in brief:
            print("    " + line)
        if own.get("exempt"):
            # Named, not hidden: the count skipped this line, so say which one and why.
            print("    (the family's own closing question is shared, not counted: "
                  "\"%s\")" % (own.get("shared_closer") or "")[:100])
        if claims and own.get("witnessed"):
            print("    (%d sentence(s) reporting what the speaker watched are not "
                  "claims)" % own["witnessed"])
    if claims:
        print("\n%d narrator claim(s) still asserted in another account's own words, "
              "counted from the text" % total)
    else:
        print("\n%d narrator-only sentence(s) held word for word, counted from the text"
              % total)
    print("%d of %d famil%s read zero"
          % (clean, seen, "y" if seen == 1 else "ies"))
    if claims and possible:
        # One loss, not one word shared, but no figure or name to prove the two are the
        # same fact. Read by hand, nine in ten of these are strangers, so they are
        # printed for a reader and never added to the count.
        print("%d pair(s) read as one loss with no shared word and no figure to hold "
              "them - printed above, not counted" % possible)
    if shared:
        print("%d shared closing question(s) passed over as the family's own line"
              % shared)
    return 0 if total == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", nargs="?", help="the family folder")
    ap.add_argument("--all", action="store_true", help="every folder in forge_samples/")
    ap.add_argument("--apply", action="store_true",
                    help="spend the calls and write the repaired account")
    ap.add_argument("--model", default=sf.DEFAULT_MODEL)
    ap.add_argument("--rounds", type=int, default=3,
                    help="repair rounds per family, each one audit+rewrite+audit")
    ap.add_argument("--max-families", type=int, default=0,
                    help="stop after N families (a budget guard)")
    ap.add_argument("--selfcheck", action="store_true",
                    help="prove the last mile offline: no key, no calls, no reports")
    ap.add_argument("--ownership", action="store_true",
                    help="count narrator-only sentences held word for word, offline")
    ap.add_argument("--claims", action="store_true",
                    help="count the narrator's facts still asserted in other words, "
                         "offline")
    args = ap.parse_args()

    if args.selfcheck:
        return selfcheck()
    if args.ownership or args.claims:
        return ownership_table(folders(args.all or not args.folder, args.folder),
                               claims=bool(args.claims))

    targets = folders(args.all, args.folder)
    if not targets:
        print("give a folder, or --all")
        return 2
    if not args.apply:
        print("%d family folder(s) would be audited: 1 audit call each (2 when the "
              "family looks clean, because a clean verdict is confirmed), plus a "
              "repair and a second audit per offending account." % len(targets))
        for f in targets[:40]:
            t = texts_for(f)
            if len(t) > 1:
                print("  %s" % f.name)
        print("\nplan only - nothing spent, nothing written. Re-run with --apply.")
        return 0

    key = sf.resolve_api_key(None)
    if not key:
        print("No GROQ_API_KEY (env or .env), so there is nothing to run.")
        return 2
    import verify_prototype
    if not verify_prototype.health_gate("the continuity repair"):
        return 3

    gen = sf.RateLimitedGroq(key, model=args.model, min_interval=8.0)
    rep = load_report()
    counts = {"repaired": 0, "partial": 0, "clean": 0, "refused": 0,
              "error": 0, "skipped": 0}

    done = 0
    for folder in targets:
        if args.max_families and done >= args.max_families:
            break
        rec = repair_folder(gen, folder, args.rounds, rep)
        counts[rec["status"]] = counts.get(rec["status"], 0) + 1
        done += 1
        save_report(rep)

    rep["summary"] = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      **counts, "calls": gen.calls, "tokens": gen.tokens_used}
    save_report(rep)
    print("\n%d repaired, %d partly repaired, %d already clean, %d refused, "
          "%d error(s), %d skipped; %d calls, %d tokens"
          % (counts["repaired"], counts["partial"], counts["clean"], counts["refused"],
             counts["error"], counts["skipped"], gen.calls, gen.tokens_used))
    print("report: %s" % REPORT.name)
    return exit_code(counts)


# ---------------------------------------------------------------------------
# the proof that needs no key
# ---------------------------------------------------------------------------
# The repair path costs several calls per account, so it cannot be checked on a whim -
# and on 2026-10-23 the daily token limit ran out before the fixed code could be run
# even once, leaving "it writes the repaired file" as an untested claim. This drives
# repair_folder() itself against a model that answers exactly what the checks need, so
# the last mile is testable for free: the file is really rewritten, the verdict is
# really recorded, and a refusal really leaves the draft alone.
# ---------------------------------------------------------------------------

class _FakeGen:
    """A model that says what the checks need, so the CLI can be proven for free."""

    def __init__(self, audits: list, rewrite):
        self.audits = list(audits)
        self.rewrite = rewrite
        self.calls = 0
        self.tokens_used = 0
        self.model = "selfcheck-fake"

    def chat_json(self, system, user, **kw) -> dict:
        self.calls += 1
        return self.audits.pop(0) if len(self.audits) > 1 else self.audits[0]

    def chat(self, system, user, **kw) -> str:
        self.calls += 1
        if isinstance(self.rewrite, Exception):
            raise self.rewrite
        return self.rewrite


def selfcheck() -> int:
    # The narrator's own sentence is not repeated inside the offender's account: two
    # people cannot both have paid the same $420, and `continuity_ownership()` counts
    # that copy as a contradiction. A fixture that shares it is not a clean family.
    canon = "I lost the deposit on the flat in March. Priya fired me on Monday."
    sibling = "I paid the $420 myself. I fired Priya on Monday."
    flag = {"contradictions": [{"quote": "I fired Priya on Monday.",
                                "why": "A says Priya did the firing"}]}
    clean = {"contradictions": []}
    lo, hi = sf.word_band("villain_pov")
    unit = "I paid the $420 myself. I moved the van at 6. "
    rewrite = unit * max(1, (lo + 10) // len(unit.split()))
    while len(rewrite.split()) < lo:
        rewrite += unit
    rewrite = rewrite.strip()

    fails = []

    def check(name, ok, detail=""):
        if ok:
            print("  PASS  " + name)
        else:
            print("  FAIL  " + name + ("  " + str(detail)[:200] if detail else ""))
            fails.append(name)

    check("selfcheck: the fixture rewrite is inside the villain_pov band",
          lo <= len(rewrite.split()) <= hi, "%d not in %d-%d"
          % (len(rewrite.split()), lo, hi))

    tmp = Path(tempfile.mkdtemp(prefix="continuity_selfcheck_"))
    try:
        def family(name, sib=sibling) -> Path:
            d = tmp / name
            d.mkdir()
            (d / "origin.md").write_text(canon + "\n", encoding="utf-8")
            (d / "villain_pov.md").write_text(sib + "\n", encoding="utf-8")
            return d

        # 1. a repairable family is repaired on disk, with no hand editing
        want = family("repairable")
        rep = {"schema": 1, "runs": []}
        gen = _FakeGen([flag, clean], rewrite)
        rec = repair_folder(gen, want, 1, rep)
        on_disk = (want / "villain_pov.md").read_text(encoding="utf-8").strip()
        check("selfcheck: a repairable account is rewritten on disk", on_disk == rewrite,
              on_disk[:120])
        check("selfcheck: the narrator's own account is untouched",
              (want / "origin.md").read_text(encoding="utf-8").strip() == canon)
        check("selfcheck: the record says repaired, not merely audited",
              rec["status"] == "repaired" and rec["ok"] is True, rec.get("status"))
        check("selfcheck: the verdict is written next to the family",
              (want / "continuity.json").exists()
              and json.loads((want / "continuity.json").read_text(encoding="utf-8")
                             )["ok"] is True)
        check("selfcheck: the run is appended to the report", len(rep["runs"]) == 1)
        check("selfcheck: the flagged sentence is gone from the kept text",
              "I fired Priya" not in on_disk)

        # 2. a rewrite that keeps the theft is refused and the draft survives
        keep = sibling + " " + unit * max(1, (lo + 10) // len(unit.split()))
        while len(keep.split()) < lo:
            keep += " " + unit
        keep = keep.strip()
        check("selfcheck: the stubborn fixture is in band and still steals",
              lo <= len(keep.split()) <= hi and "I fired Priya on Monday." in keep,
              str(len(keep.split())))
        bad = family("stubborn")
        bad_stub = _FakeGen([flag], keep)
        rec2 = repair_folder(bad_stub, bad, 1, rep)
        check("selfcheck: the refusal says which sentence it could not give back",
              "flagged sentence" in rec2["repaired"]["villain_pov"]["reason"],
              rec2["repaired"]["villain_pov"]["reason"])
        check("selfcheck: a refused rewrite leaves the draft in place",
              (bad / "villain_pov.md").read_text(encoding="utf-8").strip() == sibling)
        check("selfcheck: the record says refused", rec2["status"] == "refused",
              rec2.get("status"))
        check("selfcheck: the refused rewrite is saved for inspection",
              (bad / "continuity_candidate_villain_pov.md").exists())
        check("selfcheck: a refusal keeps the audit's contradictions on record",
              json.loads((bad / "continuity.json").read_text(encoding="utf-8"))["ok"]
              is False)
        check("selfcheck: the verdict file says why the rewrite was refused",
              "flagged sentence" in str(
                  json.loads((bad / "continuity.json").read_text(encoding="utf-8"))
                  ["repaired"]["villain_pov"]["reason"]),
              str(json.loads((bad / "continuity.json").read_text(encoding="utf-8"))
                  .get("repaired"))[:200])

        # 3. a dead call is an error, not a refusal
        dead = family("offline")
        dead_stub = _FakeGen([flag], ConnectionError("Connection error."))
        rec3 = repair_folder(dead_stub, dead, 1, rep)
        check("selfcheck: a dead call is recorded as an error",
              rec3["status"] == "error" and "ConnectionError" in str(rec3.get("error")),
              rec3.get("error"))
        check("selfcheck: a dead call leaves the draft alone",
              (dead / "villain_pov.md").read_text(encoding="utf-8").strip() == sibling)

        # 4. a folder with no second account is skipped, not failed
        solo = tmp / "solo"
        solo.mkdir()
        (solo / "origin.md").write_text(canon + "\n", encoding="utf-8")
        rec4 = repair_folder(_FakeGen([clean], rewrite), solo, 1, rep)
        check("selfcheck: a folder with one account is skipped, not spent on",
              rec4["status"] == "skipped")
        check("selfcheck: all four outcomes landed in the same report",
              [r["status"] for r in rep["runs"]]
              == ["repaired", "refused", "error", "skipped"],
              str([r["status"] for r in rep["runs"]]))

        # The exit code is the interface a wrapper reads, so it is checked, not
        # assumed: a refused or errored family still contradicts on disk.
        check("selfcheck: exit 0 when every family ended clean or repaired",
              exit_code({"repaired": 2, "clean": 1, "skipped": 3}) == 0)
        check("selfcheck: exit 1 when a family was refused",
              exit_code({"repaired": 2, "refused": 1}) == 1)
        check("selfcheck: exit 1 when a call failed",
              exit_code({"clean": 1, "error": 1}) == 1)

        # 5. one clean reading is a sample, so "clean" costs a second audit. The same
        # untouched draft was flagged 5, then 3, then 7 times on 2026-10-24.
        tidy = family("tidy")
        (tidy / "villain_pov.md").write_text(
            "The van was mine. I walked to it at 6.\n", encoding="utf-8")
        tidy_stub = _FakeGen([clean], "")
        rec5 = repair_folder(tidy_stub, tidy, 1, rep)
        check("selfcheck: a clean family is audited twice before it is called clean",
              rec5["status"] == "clean" and rec5["passes"] == 2
              and rec5["calls"] == 2,
              "%s passes=%s calls=%s" % (rec5["status"], rec5.get("passes"),
                                          rec5.get("calls")))
        check("selfcheck: a clean family writes no candidate and no rewrite",
              not (tidy / "continuity_candidate_villain_pov.md").exists()
              and (tidy / "villain_pov.md").read_text(encoding="utf-8").strip()
              == "The van was mine. I walked to it at 6.")

        # 6. A rewrite that gives a theft back and takes another has MOVED it - and
        # since 2026-10-30 that is kept while the account reads no worse, because a
        # paraphrase of somebody else's claim in B's own words is the only repair an
        # account holding no counted copy can be given. Before this rule the onlooker
        # of the repaired family was refused three times, each "fixed 4, moved 1".
        moved = tmp / "moved"
        moved.mkdir()
        (moved / "origin.md").write_text(
            "Priya fired me on Monday. The van was mine.\n", encoding="utf-8")
        # The draft is long enough to be a real account, so the rewrite that follows
        # can be an IN-PLACE edit of it: before 2026-10-25 these fixtures replaced the
        # whole draft, which is the shape the sentence budget now refuses.
        moved_draft = "I fired Priya on Monday. I took the van. " + rewrite
        (moved / "villain_pov.md").write_text(moved_draft + "\n", encoding="utf-8")
        two = {"contradictions": [
            {"quote": "I fired Priya on Monday.",
             "why": "A says Priya did the firing"},
            {"quote": "I took the van.", "why": "the van was the narrator's"}]}
        one_new = {"contradictions": [
            {"quote": "I kept his keys.", "why": "the keys were the narrator's"}]}
        moved_body = (moved_draft.replace("I fired Priya on Monday.",
                                          "I paid the $420 myself.")
                      .replace("I took the van.", "I kept his keys."))
        rec6 = repair_folder(_FakeGen([two, one_new], moved_body), moved, 1, rep)
        # The rewrite gave both thefts back and the audit named one replacement, so the
        # account reads 2 -> 1: a paraphrase kept, not a broken draft. The family is
        # still not clean (that one contradiction is real), so it is a partial repair.
        check("selfcheck: a paraphrase that moves the theft is kept when no worse",
              rec6["status"] == "partial" and rec6["before"] == 2
              and rec6["after"] == 1
              and (rec6["repaired"]["villain_pov"]["after"]) == 1,
              "%s %s -> %s" % (rec6["status"], rec6.get("before"),
                               rec6.get("after")))
        check("selfcheck: the softened rewrite really reaches the account file",
              (moved / "villain_pov.md").read_text(encoding="utf-8").strip()
              == moved_body)
        check("selfcheck: the verdict says the theft moved and was kept anyway",
              (((rec6.get("repaired") or {}).get("villain_pov") or {})
               .get("softened") is True
               and ((rec6.get("repaired") or {}).get("villain_pov") or {})
               .get("moved") == ["I kept his keys."]),
              str(((rec6.get("repaired") or {}).get("villain_pov") or {})
                  .get("moved")))
        check("selfcheck: the verdict file records the move, not just \"not ok\"",
              json.loads((moved / "continuity.json").read_text(encoding="utf-8"))
              ["repaired"]["villain_pov"]["moved"] == ["I kept his keys."],
              str(json.loads((moved / "continuity.json").read_text(encoding="utf-8"))
                  .get("repaired"))[:200])

        # 6a. The churn is still stopped: a rewrite that moves the theft into a text
        # that reads WORSE than the draft did is refused, however much of the draft it
        # replaced. This is what 4 -> 1 -> 3 looked like on 2026-10-23, and it is where
        # that guard lives now that a mere move is no longer enough to refuse a rewrite.
        churn = tmp / "churn"
        churn.mkdir()
        (churn / "origin.md").write_text(
            "Priya fired me on Monday. The van was mine. The boat was mine.\n",
            encoding="utf-8")
        churn_draft = "I fired Priya on Monday. I took the van. " + rewrite
        (churn / "villain_pov.md").write_text(churn_draft + "\n", encoding="utf-8")
        churn_body = "I kept his keys. I signed nothing on the 9th. " + rewrite
        one_theft = {"contradictions": [
            {"quote": "I fired Priya on Monday.",
             "why": "A says Priya did the firing"}]}
        worse = {"contradictions": [
            {"quote": "I kept his keys.", "why": "the keys were the narrator's"},
            {"quote": "I signed nothing on the 9th.",
             "why": "the signing was the narrator's"}]}
        check("selfcheck: the churn fixture is in band and in place",
              lo <= len(churn_body.split()) <= hi
              and sf.continuity_in_place(churn_body, churn_draft)["ok"],
              "%d words, %s" % (len(churn_body.split()),
                                sf.continuity_in_place(churn_body, churn_draft)))
        rec6a = repair_folder(_FakeGen([one_theft, worse], churn_body), churn, 1,
                              rep)
        check("selfcheck: a rewrite that moves the theft and reads worse is refused",
              rec6a["status"] == "refused"
              and "reading worse" in str(((rec6a.get("repaired") or {})
                                          .get("villain_pov") or {}).get("reason")),
              "%s: %s" % (rec6a.get("status"),
                          ((rec6a.get("repaired") or {}).get("villain_pov") or {})
                          .get("reason")))
        check("selfcheck: the worsening rewrite never reaches the account file",
              (churn / "villain_pov.md").read_text(encoding="utf-8").strip()
              == churn_draft)

        # 6b. The failure of 2026-10-25, at the entry point the user runs: a rewrite that
        # gives the counted copy back and invents sentences is refused, so the count does
        # NOT fall and the family is left exactly as broken as it was. The refusal names
        # the sentences it added, and it costs no second audit to find that out.
        budget = tmp / "budget"
        budget.mkdir()
        (budget / "origin.md").write_text(canon + "\n", encoding="utf-8")
        budget_draft = ("I lost the deposit on the flat in March. "
                        "I fired Priya on Monday. " + rewrite)
        (budget / "villain_pov.md").write_text(budget_draft + "\n", encoding="utf-8")
        budget_body = (budget_draft.replace("I lost the deposit on the flat in March.",
                                            "I paid the $420 myself.")
                       + " I signed nothing on the 9th. I kept his keys.")
        check("selfcheck: the sentence-budget fixture is in band and over budget",
              lo <= len(budget_body.split()) <= hi
              and not sf.continuity_in_place(budget_body, budget_draft)["ok"],
              str(len(budget_body.split())))
        rec6b = repair_folder(_FakeGen([clean], budget_body), budget, 1, rep)
        check("selfcheck: a rewrite that invents sentences is refused",
              rec6b["status"] == "refused", rec6b.get("status"))
        check("selfcheck: the refused rewrite leaves the counted copies where they were",
              rec6b["ownership_before"] == 1 and rec6b["ownership_after"] == 1,
              "%s -> %s" % (rec6b.get("ownership_before"),
                            rec6b.get("ownership_after")))
        check("selfcheck: the refusal says how many sentences it added",
              "longer than the draft" in str(
                  (rec6b.get("repaired") or {}).get("villain_pov", {}).get("reason")),
              str((rec6b.get("repaired") or {}).get("villain_pov", {})
                  .get("reason")))
        check("selfcheck: the over-budget rewrite never reaches the account file",
              (budget / "villain_pov.md").read_text(encoding="utf-8").strip()
              == budget_draft)

        # 7. Two audits of the same text that disagree are not a clean family, and the
        # verdict says so rather than reporting the luckier reading.
        disagree = family("disagree")
        rec7 = repair_folder(_FakeGen([clean, flag], keep), disagree, 1, rep)
        check("selfcheck: a clean reading the next audit contradicts is not clean",
              rec7["status"] == "refused" and rec7["ok"] is False
              and rec7["disagreed"] is True,
              "%s ok=%s disagreed=%s" % (rec7["status"], rec7.get("ok"),
                                         rec7.get("disagreed")))
        check("selfcheck: the disagreement is written into the verdict on disk",
              json.loads((disagree / "continuity.json").read_text(encoding="utf-8"))
              ["disagreed"] is True)

        # 8. Most of the thefts given back is a repair, not a refusal - and not a
        # finished job either. The live run of 2026-10-24 gave back six of seven and the
        # all-or-nothing rule threw it away, leaving the family exactly as broken as it
        # found it.
        part = family("partial")
        (part / "villain_pov.md").write_text(
            "I fired Priya on Monday. I took the van. I sold the boat.\n",
            encoding="utf-8")
        three = {"contradictions": [
            {"quote": "I fired Priya on Monday.", "why": "A says Priya fired"},
            {"quote": "I took the van.", "why": "the van was the narrator's"},
            {"quote": "I sold the boat.", "why": "the boat was the narrator's"}]}
        kept_one = {"contradictions": [
            {"quote": "I sold the boat.", "why": "the boat was the narrator's"}]}
        part_body = rewrite + " I sold the boat."
        check("selfcheck: the partial fixture is in band and keeps one theft",
              lo <= len(part_body.split()) <= hi and "I sold the boat." in part_body,
              str(len(part_body.split())))
        rec8 = repair_folder(_FakeGen([three, kept_one], part_body), part, 1, rep)
        check("selfcheck: a partial repair is written, not thrown away",
              (part / "villain_pov.md").read_text(encoding="utf-8").strip()
              == part_body,
              (part / "villain_pov.md").read_text(encoding="utf-8")[:120])
        check("selfcheck: the partial repair names the theft it left behind",
              rec8["repaired"]["villain_pov"]["kept"] == ["I sold the boat."]
              and rec8["repaired"]["villain_pov"]["fixed"] == 2,
              str(rec8["repaired"])[:200])
        check("selfcheck: a family that is only partly repaired is not called repaired",
              rec8["status"] == "partial" and rec8["ok"] is False, rec8.get("status"))
        check("selfcheck: exit 1 when a family still contradicts after a repair",
              exit_code({"repaired": 1, "partial": 1}) == 1)

        # 9. The point of an exhaustive audit: three thefts named in ONE pass, all three
        # given back by the one rewrite, is a family cleared in a single round. The live
        # run needed three rounds for four because the audit named one to three at a time.
        whole = family("whole")
        (whole / "villain_pov.md").write_text(
            "I fired Priya on Monday. I took the van. I sold the boat.\n",
            encoding="utf-8")
        rec9 = repair_folder(_FakeGen([three, clean, clean], rewrite), whole, 3, rep)
        check("selfcheck: a pass that names every theft clears the family in one round",
              rec9["status"] == "repaired" and rec9["before"] == 3
              and rec9["after"] == 0 and len(rec9["rounds"]) == 1,
              "%s %s -> %s, %d round(s)"
              % (rec9["status"], rec9.get("before"), rec9.get("after"),
                 len(rec9.get("rounds") or [])))
        check("selfcheck: the verdict records the count that cannot move",
              json.loads((want / "continuity.json").read_text(encoding="utf-8"))
              ["ownership_after"] == 0
              and rec["ownership_before"] == 0,
              str(rec.get("ownership_before")))

        # 10. The count that needs no model. A fixture is planted against it and a repair
        # is measured to zero on it, so it has to be exact, repeatable, and readable with
        # no key - the one number a broken family can be held to.
        copied = tmp / "copied"
        copied.mkdir()
        (copied / "origin.md").write_text(canon + "\n", encoding="utf-8")
        (copied / "villain_pov.md").write_text(
            "I lost the deposit on the flat in March. I kept the mood light.\n",
            encoding="utf-8")
        own = sf.continuity_ownership(texts_for(copied))
        check("selfcheck: the offline count finds the verbatim narrator line",
              own["total"] == 1 and own["ok"] is False, str(own)[:200])
        check("selfcheck: the same family always counts the same",
              sf.continuity_ownership(texts_for(copied)) == own)
        _quiet = io.StringIO()
        _saved, sys.stdout = sys.stdout, _quiet
        try:
            dirty_code = ownership_table([copied])
            clean_code = ownership_table([tidy])
        finally:
            sys.stdout = _saved
        check("selfcheck: the count exits 1 for a family holding a copied sentence",
              dirty_code == 1)
        check("selfcheck: the count exits 0 for a family holding none", clean_code == 0)

        # 11. The other offline count: the same FACT in other words. A paraphrase reads
        # zero on the copy count, which is what let one onto disk on 2026-10-30, so this
        # is the number a rewrite of that kind is held to - and it is read from the files
        # in exactly the same way.
        paraphrased = tmp / "paraphrased"
        paraphrased.mkdir()
        (paraphrased / "origin.md").write_text(
            "I didn't get a paycheck for that month.\n", encoding="utf-8")
        (paraphrased / "villain_pov.md").write_text(
            "My paycheck was missing that month.\n", encoding="utf-8")
        gave_back = tmp / "gave_back"
        gave_back.mkdir()
        (gave_back / "origin.md").write_text(
            "I didn't get a paycheck for that month.\n", encoding="utf-8")
        (gave_back / "villain_pov.md").write_text(
            "I watched payroll hand him the cheque.\n", encoding="utf-8")
        cla = sf.continuity_claims(texts_for(paraphrased))
        check("selfcheck: the offline claim count finds the paraphrase",
              cla["total"] == 1 and cla["ok"] is False, str(cla)[:200])
        check("selfcheck: a paraphrase is exactly what the copy count cannot see",
              sf.continuity_ownership(texts_for(paraphrased))["total"] == 0)
        check("selfcheck: the same family always gives the same claim count",
              sf.continuity_claims(texts_for(paraphrased)) == cla)
        check("selfcheck: the fact given back reads zero claims",
              sf.continuity_claims(texts_for(gave_back))["total"] == 0,
              str(sf.continuity_claims(texts_for(gave_back)))[:200])
        _saved, sys.stdout = sys.stdout, io.StringIO()
        try:
            para_code = ownership_table([paraphrased], claims=True)
            back_code = ownership_table([gave_back], claims=True)
        finally:
            sys.stdout = _saved
        check("selfcheck: the claim count exits 1 for a family holding a paraphrase",
              para_code == 1)
        check("selfcheck: the claim count exits 0 for a family that gave it back",
              back_code == 0)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%s" % ("all selfcheck checks passed" if not fails
                    else "%d selfcheck check(s) FAILED" % len(fails)))
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
