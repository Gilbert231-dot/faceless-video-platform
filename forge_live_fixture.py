"""Build the broken fixture from a base that audits CLEAN, then plant the thefts.

The first version of this script copied a shipped family and swapped four sentences.
On 2026-10-25 a live run showed why that fixture could never measure a repair:
a fresh audit of the ORIGINAL, never-broken family named THREE of its own sentences
as thefts, while the verdict file next to it said `ok: true` from a single lucky
pass. So the fixture's ceiling was 3, not 0, and every round of the repair was
chasing text the forge itself shipped. "Reaches zero" could not be answered on it.

This version derives the base first:

  1. copy the shipped family to `forge_samples/_live_clean_family`,
  2. run the repair rounds on THAT copy until a CONFIRMED audit (two agreeing
     passes) says clean, and keep the account it produced,
  3. only then plant the faults, and plant them symmetrically:
       * a TARGET is a first-person sentence of the villain's account that does
         not appear in the narrator's - the villain's own fact,
       * a REPLACEMENT is a sentence of the narrator's account that does not
         appear in the villain's - a fact the villain cannot own,
       * picked to match on topic and length, so the account stays in its word
         band and no gate refuses the fixture for a reason the fixture never had.

Nothing else changes. Any contradiction the audit reports on the result is one
this script put there, or sampling noise on a base two audits had just agreed was
clean - which the run now has to be read as, instead of as a broken baseline.

Usage
    python forge_live_fixture.py                # build the fixture (cache the clean base)
    python forge_live_fixture.py --clean-only   # just derive the clean base
    python forge_live_fixture.py --force-clean  # re-derive it, ignore the cache
    python forge_live_fixture.py --dest DIR
    python forge_live_fixture.py --selfcheck    # offline: the planting logic, no key, no calls

Exit codes: 0 built, 1 the base could not be made clean (so no fixture was written),
2 bad arguments. A fixture is never written from a base that still contradicts: a
fixture with a broken denominator measures nothing.
"""
import argparse
import itertools
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import story_forge as sf
from forge_continuity_repair import bible_for, texts_for

SRC = Path("forge_samples/20261020-211751-rant_confession_revenge-a-wedding-"
           "the-family-has-argued-about-for-a-year")
CLEAN = Path("forge_samples/_live_clean_family")
DST = Path("forge_samples/_live_broken_fixture")
ACCOUNT_FILES = {"origin": "origin.md", "villain_pov": "villain_pov.md",
                 "bystander_pov": "bystander_pov.md"}
NORM = lambda t: " ".join((t or "").split())


def words(s: str) -> int:
    return len(NORM(s).split())


def clean_verdict(folder: Path) -> dict | None:
    """The recorded verdict, only when it was CONFIRMED and holds no copies."""
    try:
        v = json.loads((folder / "continuity.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    # A verdict written before the deterministic count existed is not trusted: "clean"
    # here has to mean zero copied sentences as well as two agreeing audits.
    if v.get("ok") and int(v.get("passes") or 0) >= 2 \
            and int(v.get("ownership_after") or 0) == 0:
        return v
    return None


def derive_clean(force: bool, rounds: int, model: str = None) -> Path:
    """Copy, repair, confirm. Returns the folder, or raises SystemExit with the reason."""
    model = model or sf.DEFAULT_MODEL
    seen = None if force else clean_verdict(CLEAN)
    if seen:
        print("clean base: cached, %d agreeing audit(s) at %s"
              % (int(seen.get("passes") or 0), seen.get("measured_at") or "?"))
        return CLEAN

    print("clean base: deriving from %s (no confirmed verdict cached)" % SRC.name)
    if CLEAN.exists():
        shutil.rmtree(CLEAN)
    shutil.copytree(SRC, CLEAN)
    (CLEAN / "continuity.json").unlink(missing_ok=True)   # the old lucky sample

    key = sf.resolve_api_key(None)
    if not key:
        raise SystemExit("no GROQ_API_KEY (env or .env), so the base cannot be cleaned. "
                         "Nothing written.")
    gen = sf.RateLimitedGroq(key, model=model, min_interval=8.0)
    texts, bible = texts_for(CLEAN), bible_for(CLEAN)
    before = sf.continuity_audit(gen, texts, verbose=True, canon="origin", bible=bible)
    print("  base as it ships: %d contradiction(s), %d pass(es)"
          % (sum(len(v.get("contradictions") or [])
                 for v in (before.get("accounts") or {}).values()),
             int(before.get("passes") or 0)))

    cur, info = sf.continuity_repair_rounds(gen, texts, verbose=True,
                                            canon="origin", bible=bible,
                                            rounds=rounds)
    for acct, body in cur.items():
        if body != texts.get(acct):
            (CLEAN / ACCOUNT_FILES[acct]).write_text(body.strip() + "\n",
                                                     encoding="utf-8")
    # The count that cannot move, checked on the account that is about to be planted
    # into. `ok` already requires it, but saying it separately names the fault when the
    # base fails: "three sentences of its own text" is a different problem from
    # "a model sampled three contradictions".
    own = sf.continuity_ownership(cur)
    if not info.get("ok") or own["total"]:
        raise SystemExit(
            "the base still contradicts after %d round(s): %d left, %d copied "
            "sentence(s), %d call(s). Refusing to build a fixture on it - a fixture "
            "whose clean floor is not zero measures nothing.\n  %s"
            % (len(info.get("history") or []), int(info.get("after") or 0),
               int(own.get("total") or 0), int(info.get("calls") or 0),
               "; ".join(sf.ownership_brief(own)[:3]
                         or sf.continuity_brief(info)[:3]) or "no detail"))
    verdict = {"ok": True, "passes": int(info.get("passes") or 2),
               "after": 0, "ownership_after": 0,
               "calls": int(info.get("calls") or 0),
               "model": model,
               "measured_at": datetime.now(timezone.utc)
                                      .isoformat(timespec="seconds"),
               "history": info.get("history")}
    (CLEAN / "continuity.json").write_text(
        json.dumps(verdict, indent=2, ensure_ascii=False), encoding="utf-8")
    print("clean base: %d agreeing audit(s), %d call(s), written to %s"
          % (verdict["passes"], verdict["calls"], CLEAN))
    return CLEAN


def _content(s: str) -> set:
    return {w for w in re.findall(r"[a-z']{4,}", s.lower())}


def holds_copy(sentence: str, origin: str) -> bool:
    """Does this sentence already hold one of the narrator's own sentences?"""
    return sf.continuity_ownership({"origin": origin,
                                    "villain_pov": sentence})["total"] > 0


def pick_targets(villain: str, origin: str, n: int) -> list:
    """The villain's own facts: first person, and nowhere in the narrator's account."""
    canon = NORM(origin)
    out = []
    for s in sf.split_sentences(villain):
        body = NORM(s)
        if body and body in canon:
            continue
        if not re.search(r"\b[Ii]\b", s):
            continue
        if holds_copy(s, origin):
            # Already a copy - the fixture would be measuring its own base, not what
            # this script planted.
            continue
        if not (8 <= words(s) <= 30):
            continue
        if '"' in s or "\u201c" in s or "\u201d" in s:
            continue
        out.append(s)
    # Spread the thefts through the account instead of stacking them at the front:
    # consecutive sentences read as one broken paragraph, and the audit samples
    # paragraphs.
    if len(out) <= n:
        return out
    step = len(out) / float(n)
    return [out[int(i * step)] for i in range(n)]


def candidates_for(target: str, origin: str, villain: str, keep: int = 4) -> list:
    """Narrator-only facts for one target, ordered topic first, then length."""
    body = NORM(villain)
    want = _content(target)
    # The floor the ownership count uses, not a guess: a replacement shorter than that
    # would be planted and then not counted, so the fixture's own measure would
    # disagree with its own plan.
    floor = max(6, sf.CONTINUITY_OWN_MIN_WORDS)
    scored = []
    for s in sf.split_sentences(origin):
        b = NORM(s)
        if not b or b in body:
            continue
        if '"' in s or "\u201c" in s or "\u201d" in s:
            continue
        if not (floor <= words(s) <= 32):
            continue
        if not sf.continuity_narrator_sentences(s):
            # A line with no first person in it belongs to nobody, so a model reading
            # the family would not call it a theft and the deterministic count cannot
            # either. Planting one would build a fixture whose own measure disagrees
            # with its own plan.
            continue
        shared = len(want & _content(s))
        scored.append((0 if shared else 1, abs(words(s) - words(target)), s))
    scored.sort()
    return [s for _topic, _drift, s in scored[:keep]]


def plant(villain: str, origin: str, n: int = 4) -> tuple:
    """Swap n of the villain's own facts for n of the narrator's. Returns (text, pairs).

    The substitution is chosen to keep the account inside its word band: the repair
    refuses a rewrite that leaves the band, so a fixture that starts outside it would
    be refused for a reason the fixture never had. Candidate sets are small (four per
    target), so the whole product is searched rather than guessed.
    """
    targets = pick_targets(villain, origin, n)
    if len(targets) < n:
        raise SystemExit("only %d sentence(s) in the account qualify as a target, "
                         "needed %d" % (len(targets), n))
    per_target = [candidates_for(t, origin, villain) for t in targets]
    if any(not c for c in per_target):
        raise SystemExit("a target has no narrator-only sentence left to swap in")
    lo, hi = sf.word_band("villain_pov")
    base = words(villain)

    best = None
    for combo in itertools.product(*[c[:4] for c in per_target]):
        if len({NORM(s) for s in combo}) != len(combo):
            continue
        total = base + sum(words(new) - words(old)
                           for old, new in zip(targets, combo))
        penalty = 0 if lo <= total <= hi else min(abs(total - lo), abs(total - hi)) + 1
        # Band first (a refused fixture measures nothing), then topic (the planted
        # sentence has to read like it belongs where it lands), then length.
        misses = sum(0 if (_content(old) & _content(new)) else 1
                     for old, new in zip(targets, combo))
        drift = sum(abs(words(new) - words(old))
                    for old, new in zip(targets, combo))
        key = (penalty, misses, drift, total)
        if best is None or key < best[0]:
            best = (key, combo)
    subs = list(best[1])

    text = villain
    pairs = []
    for old, new in zip(targets, subs):
        assert text.count(old) == 1, "target not unique: %r (%d)" % (old, text.count(old))
        text = text.replace(old, new)
        pairs.append((old, new))
    return text, pairs


def build(dest: Path, clean: Path, n: int = 4) -> int:
    texts = texts_for(clean)
    origin, villain = texts.get("origin"), texts.get("villain_pov")
    if not origin or not villain:
        print("clean base is missing origin.md or villain_pov.md")
        return 1
    lo, hi = sf.word_band("villain_pov")
    base_own = sf.continuity_ownership(texts)
    if base_own["total"]:
        print("the clean base already holds %d narrator-only sentence(s) word for word, "
              "so a fixture built on it would start dirty and could never reach zero:"
              % base_own["total"])
        for line in sf.ownership_brief(base_own):
            print("  " + line)
        return 1
    text, pairs = plant(villain, origin, n)
    drift = words(text) - words(villain)
    if not (lo <= words(text) <= hi):
        print("the planted account is %d words, outside the %d-%d band; refusing to "
              "write a fixture the repair would reject for the wrong reason"
              % (words(text), lo, hi))
        return 1

    # The fixture has to prove it planted what it says it planted, without asking a
    # model. This is that proof, and it is the number the repair is then held to.
    own = sf.continuity_ownership(dict(texts, villain_pov=text))
    if own["total"] != n:
        print("the planted account holds %d counted theft(s), not the %d this script "
              "planted (%s); refusing to write a fixture whose own measure disagrees "
              "with its own plan" % (own["total"], n, own["accounts"]))
        return 1

    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(clean, dest)
    (dest / "villain_pov.md").write_text(text.strip() + "\n", encoding="utf-8")
    # The base's clean verdict must not travel with the broken copy: a stale `ok: true`
    # next to a broken fixture is the exact fault this script exists to stop.
    (dest / "continuity.json").unlink(missing_ok=True)

    print("fixture: %s" % dest)
    print("villain_pov words: %d (band %d-%d, drift %+d)" % (words(text), lo, hi, drift))
    print("thefts held word for word, counted from the text: %d of %d planted"
          % (own["total"], n))
    for old, new in pairs:
        assert old not in text and new in text
        print("  own fact removed : %s" % old[:88])
        print("  narrator's fact  : %s" % new[:88])
    print("origin untouched: %s" %
          ((dest / "origin.md").read_bytes() == (SRC / "origin.md").read_bytes()))
    return 0


def selfcheck() -> int:
    """The planting rule, offline: symmetric, unique, in band, nothing lost."""
    ok = 0

    def check(name, cond):
        nonlocal ok
        if not cond:
            raise SystemExit("FAIL: " + name)
        ok += 1

    origin = ("I lost the deposit on the flat in March. My sister borrowed the car "
              "for a week and drove it to his mother's house. The bank rang about "
              "the overdraft twice that month.")
    villain = ("I kept the mood light at his mother's 60th. I paid for every dinner "
               "that year and nobody offered to split it. I drove the van to the venue "
               "myself. I still think the bill was fair.")

    text, pairs = plant(villain, origin, 2)
    check("two swaps made", len(pairs) == 2)
    check("every target left the account", all(o not in text for o, _ in pairs))
    check("every replacement arrived", all(n in text for _, n in pairs))
    check("no narrator sentence already in the account was chosen",
          all(NORM(n) not in NORM(villain) for _, n in pairs))
    check("no villain sentence already in the narrator's was chosen",
          all(NORM(o) not in NORM(origin) for o, _ in pairs))
    check("all four sentences are distinct",
          len({NORM(x) for p in pairs for x in p}) == 4)
    check("the rest of the account is untouched",
          all(s in text for s in sf.split_sentences(villain)
              if all(NORM(s) != NORM(o) for o, _ in pairs)))
    # Topic is a preference inside the band, so it is tested where it is decided:
    # the candidate list for a target that has a topical match must open with it.
    hot = "I kept the mood light at his mother's 60th."
    best = candidates_for(hot, origin, villain)
    check("the topical match is offered first",
          bool(best) and bool(_content(best[0]) & _content(hot)))

    # The fixture proves its own measure, with no model in the loop: what it plants is
    # exactly what the deterministic count finds. That is what a repair can be held to.
    own = sf.continuity_ownership({"origin": origin, "villain_pov": text})
    check("the planted fixture counts exactly the thefts it planted (%s)" % str(own)[:180],
          own["total"] == 2)
    check("the same pair before planting counts nothing",
          sf.continuity_ownership({"origin": origin, "villain_pov": villain})
          ["total"] == 0)
    check("every replacement is a line only the narrator can own",
          all(sf.continuity_narrator_sentences(s) for _, s in pairs))

    # A base with too few owned facts must refuse rather than write a weaker fixture.
    try:
        plant("I nodded. I left.", origin, 2)
    except SystemExit:
        ok += 1
    else:
        raise SystemExit("FAIL: a base with two tiny sentences was accepted")

    print("selfcheck: %d pass, 0 fail (no key, no calls, no files written)" % ok)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dest", default=str(DST))
    ap.add_argument("--clean-only", action="store_true",
                    help="derive the clean base only")
    ap.add_argument("--force-clean", action="store_true",
                    help="ignore a cached clean base and derive it again")
    ap.add_argument("--rounds", type=int, default=4,
                    help="repair rounds allowed while cleaning the base")
    ap.add_argument("--model", default=sf.DEFAULT_MODEL,
                    help="model used to clean the base")
    ap.add_argument("--selfcheck", action="store_true")
    args = ap.parse_args()

    if args.selfcheck:
        return selfcheck()

    import verify_prototype
    if not verify_prototype.health_gate("the live fixture"):
        return 3

    clean = derive_clean(args.force_clean, args.rounds, args.model)
    if args.clean_only:
        print("clean base ready: %s" % clean)
        return 0
    return build(Path(args.dest), clean)


if __name__ == "__main__":
    sys.exit(main())
