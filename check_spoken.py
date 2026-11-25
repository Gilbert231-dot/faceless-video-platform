"""Does a story survive being READ ALOUD?

The fidelity scorer asks whether the story carries its bible. This asks a
different question, the one a listener answers in the first ten seconds: does
it contain anything a voice has to say that nobody wants to hear - digits, ID
numbers, "the low point", a line spoken by someone who is not in the room - and
is the offence on the table before the room is?

    python check_spoken.py [folder]        # audits, exit 1 if anything fires

Rules are surface rules on purpose: each one is a thing the narrator would have
to pronounce. They are cheap, exact, and none of them can be argued with.
"""

import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(ROOT))

import forge_bible_fidelity as fb                                    # noqa: E402
import story_forge as sf                                             # noqa: E402

FAMILIES = os.path.join(ROOT, "forge_samples_wheels")
MONTHS = ("January February March April May June July August September October "
          "November December").split()

# The drafts use U+2011 NON-BREAKING HYPHEN inside codes ("HOA-2024-R-019"), so
# every pattern that touches a hyphen has to accept the whole dash family.
DASH = "\u2010\u2011\u2012\u2013\u2014-"
# A NARROW NO-BREAK SPACE (U+202F) sits between a month and its day in the drafts,
# so a plain-space pattern misses every date. Catch the whole separator family.
SP = "[ \u00a0\u2007\u2009\u202f]"

I = re.I
RULES = (
    ("digit-date", "a date with a digit in it",
     r"\b(?:%s)%s+\d" % ("|".join(MONTHS), SP), I),
    # 03/03/2025, 3.3.25, 2025-04-11: a date the ear cannot parse. The month-name
    # rule above catches "March 3"; this is the other half, and it was the gap left
    # after the 20 November run wrote "03/03/2025 - Socks" into two accounts and
    # the auditor said nothing, because no rule looked for it.
    ("numeric-date", "a date written as numbers",
     r"\b\d{1,4}[./%s]\d{1,2}[./%s]\d{1,4}\b" % (DASH, DASH), 0),
    # A digit day converted to words can come out as "May zero second".
    ("zero-day", "a day of the month spoken as zero",
     r"\b(?:%s)%s+zero\b" % ("|".join(MONTHS), SP), I),
    # One pattern for every spoken-time shape: "9:15 am", "2 p.m.", "9 am", "14:32".
    ("digit-time", "a clock time with digits",
     r"\b\d{1,2}(?::\d{2})?\s*[ap]\.?m\b|\b\d{1,2}:\d{2}\b", I),
    ("hashed-number", "a number the listener cannot write down",
     r"#\s?[A-Za-z0-9%s]+" % DASH, I),
    # Case-sensitive and must contain a digit: "well-executed" is prose, "HOA-2024-R-019"
    # is a code the narrator has to spell out.
    ("long-code", "a reference, serial or ID string that must be spelled out",
     r"\b(?=[A-Z0-9]*\d)[A-Z0-9]+(?:[%s][A-Z0-9]+)+\b" % DASH, 0),
    ("vin", "a vehicle identification number",
     r"\b[A-HJ-NPR-Z0-9]{17}\b", 0),
    ("meta-label", "the story naming its own structure",
     r"\b(?:the|its|that)\s+(?:low point|lowest point|climax|breaking point|"
     r"turning point|moment everything changed)\b", I),
    ("outside-voice", "a line spoken by nobody in the story",
     r"['\u2019]s\s+(?:excuse|story|account|version|side)\s+(?:didn['\u2019]?t|"
     r"did not|wasn['\u2019]?t|was not)\b|"
     r"\b(?:didn['\u2019]?t|did not)\s+end\s+there\b", I),
)

# Money and plain counts read aloud fine, so digits on their own are not a fault.
# This is reported as information, never as a violation.
DIGITS = re.compile(r"\d")
WHY = {rule: why for rule, why, _pattern, _flags in RULES}


def offence_opening(row, text):
    """(score, opening) - does this account name the wrong in its first two sentences?"""
    opening = " ".join(fb.sentences(text)[:2])
    return fb.scene_kept(row["injustice_trait"], opening)["score"], opening[:150]


def audit(folder=FAMILIES):
    """Returns (families, hits, hooks, watchers, numeral count) for one folder."""
    hits, hooks, watchers, numerals = [], [], [], 0
    families = fb.collect(folder)
    for row in families:
        path = os.path.join(folder, row["family"])
        by_rule, origin = {}, ""
        for name in ("origin.md", "villain_pov.md", "bystander_pov.md"):
            text = fb.read_text(path, name)
            origin = origin or text
            numerals += len(DIGITS.findall(text))
            for rule, _why, pattern, flags in RULES:
                for m in re.finditer(pattern, text, flags):
                    lo, hi = max(0, m.start() - 55), min(len(text), m.end() + 45)
                    by_rule.setdefault(rule, []).append(
                        (name, m.group(0).strip(), text[lo:hi].replace("\n", " ")))
        hits.extend((row["family"], rule, found) for rule, found in by_rule.items())
        hooks.append((row["family"],) + offence_opening(row, origin))
        bystander = fb.read_text(path, "bystander_pov.md")
        if bystander.strip():
            watchers.append((row["family"],) + offence_opening(row, bystander))
    return families, hits, hooks, watchers, numerals


def print_hooks(title, noun, rows):
    """One section of openings; returns how many made the listener wait."""
    print("\nOFFENCE ON THE TABLE - %s (first two sentences vs the story's "
          "injustice):" % title)
    late = 0
    for family, score, opening in rows:
        verdict = "named" if score is not None and score >= fb.KEPT_AT else "BURIED"
        late += verdict == "BURIED"
        print("  %-5s %-46s %s" % (verdict, family[-46:],
                                   "n/a" if score is None else "%d%%" % round(score * 100)))
        print("        \"%s\"" % opening)
    print("\n%d of %d %s make the listener wait for the offence." % (late, len(rows), noun))
    return late


def print_truth(folder, families):
    """Do the titles name this family's own money, people and story?"""
    bibles, per_family = {}, {}
    for row in families:
        path = os.path.join(folder, row["family"])
        tpath = os.path.join(path, "titles.json")
        if not os.path.exists(tpath):
            continue
        bpath = os.path.join(path, "bible.json")
        if os.path.exists(bpath):
            with open(bpath, encoding="utf-8") as fh:
                bibles[row["family"]] = json.load(fh) or {}
        with open(tpath, encoding="utf-8") as fh:
            per_family[row["family"]] = (json.load(fh) or {}).get("titles") or {}
    rows, bad = [], 0
    for family, titles in per_family.items():
        path = os.path.join(folder, family)
        texts = {"origin": fb.read_text(path, "origin.md"),
                 "villain": fb.read_text(path, "villain_pov.md"),
                 "bystander": fb.read_text(path, "bystander_pov.md")}
        others = []
        for name in per_family:
            if name == family:
                continue
            others.append((name, bibles.get(name) or {}))
        for account, issues in sf.title_truth_issues(
                titles, texts, bibles.get(family), others).items():
            bad += len(issues)
            rows.append((family, account, issues))
    print("\nTITLES AGAINST THEIR OWN FAMILY:")
    if not rows:
        print("  every title names only its own money, people and story.")
    for family, account, issues in rows:
        print("  %-44s %s" % (family[-44:], account))
        for issue in issues:
            print("      %s" % issue)
    return bad


def print_frames(folder, families):
    """Repeated formulas across the whole set, which no single title can see."""
    titles = {}
    for row in families:
        path = os.path.join(folder, row["family"], "titles.json")
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as fh:
            titles[row["family"]] = (json.load(fh) or {}).get("titles") or {}
    if not titles:
        print("\nCLOSING FORMULAS ACROSS THE SET: no titles.json here to check.")
        return 0
    report = sf.title_frames(titles)
    print("\nREPEATED FORMULAS ACROSS THE SET (at most %d of %d may share one):"
          % (report["limit"], len(titles)))
    for account in ("origin", "villain", "bystander"):
        seen = sorted(report["frames"][account].items(), key=lambda kv: (-len(kv[1]), kv[0]))
        if seen:
            print("  %-8s %s" % (account, "; ".join("%s x%d" % (frame, len(fams))
                                                    for frame, fams in seen)))
    for account, frames in report["repeated"].items():
        for frame, fams in frames.items():
            print("  REPEATED %-8s \"%s\" on %d: %s"
                  % (account, frame, len(fams), ", ".join(sorted(fams))[:110]))
    over = sum(len(frames) for frames in report["repeated"].values())
    if not over:
        print("  nothing repeats more than %d times." % report["limit"])
    return over


def main(argv):
    folder = argv[1] if len(argv) > 1 else FAMILIES
    families, hits, hooks, watchers, numerals = audit(folder)
    if not families:
        print("nothing to audit in", folder)
        return 1

    print("%d stories read aloud\n" % len(families))
    for family, rule, found in hits:
        print("%-46s %-12s %s" % (family[-46:], rule, WHY[rule]))
        for where, match, context in found[:4]:
            print("    %-13s %-22r ...%s..." % (where, match, context[:96]))
    counts = {}
    for _family, rule, found in hits:
        counts[rule] = counts.get(rule, 0) + len(found)
    print("\nnumerals left in the text (money, counts - fine aloud): %d" % numerals)
    print()
    if counts:
        print("counts: " + ", ".join("%s %d" % (k, v) for k, v in sorted(counts.items())))
    else:
        print("counts: nothing fired")

    late = print_hooks("the narrator's account", "stories", hooks)
    if watchers:
        late += print_hooks("the onlooker's account", "onlooker accounts", watchers)
    else:
        print("\nOFFENCE ON THE TABLE - the onlooker's account: none in this folder.")
    over = print_frames(folder, families)
    stray = print_truth(folder, families)
    return 1 if hits or late or over or stray else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
