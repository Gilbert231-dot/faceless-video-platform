#!/usr/bin/env python3
"""Measure one family's offender account against the brief the shape gives it.

    python forge_villain_brief_audit.py <family folder>        # the seven rules, one verdict each
    python forge_villain_brief_audit.py <folder> --json        # the same, machine-readable
    python forge_villain_brief_audit.py --selftest             # prove the checks discriminate

WHY THIS EXISTS
---------------
RANT_SHAPE_SPEC.md 4.2 lays out seven rules for the offender's account, and every one
of them is ported into the rant shape's `villain_note` (see villain_pov_prompts()).
Until now that brief had never been measured against prose the live model actually
wrote: the check in forge_ab proved the PROMPT carried the note, which says nothing
about the account. This reads the account that shipped and reports, rule by rule,
whether the brief survived contact with the model.

WHAT IT CAN AND CANNOT SEE
--------------------------
Six of the seven rules leave a mark a local checker can find - where the admission
sits, whether a denial appears, whether the collapse is in the opening, whether the
narrator is named and the naming owned, what the last sentence does, whether he says
he knew. The seventh ("the distance between the two sentences is never explained")
and the flatness of the opening are judgements, so this reports the evidence for them
and says so instead of pretending a regex settled it.

Every check is read against THIS family's bible, never against a house template: the
trigger, the collapse, the permanent consequence and the cast all come from the
family's own bible.json, so a story about a cake is judged on cake words.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# A Windows console is cp1252 by default: one unencodable glyph inside print() would
# end the audit with a UnicodeEncodeError instead of a verdict. Same guard as the forge.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass

STOP = set("""a an the and or but if then than that this these those it its is was were
be been being am are do does did doing have has had having i me my we our you your he
him his she her they them their who whom whose which what when where why how not no
so as at by for from in into of on onto out over to up with about after again all any
because before both can could each few more most other same some such only own too very
will would there here now just still even also ever never once one two three four five
six seven eight nine ten told said say says tell tells got get gets went go goes""".split())

# Irregular pasts matter here: a rule about what he DID is written in the past tense,
# and "I said" has to match "say" or every opening reads as if it names nothing.
IRREGULAR = {
    "said": "say", "told": "tell", "made": "make", "took": "take", "gave": "give",
    "wrote": "write", "ate": "eat", "ran": "run", "saw": "see", "knew": "know",
    "thought": "think", "brought": "bring", "bought": "buy", "sent": "send",
    "kept": "keep", "lost": "lose", "won": "win", "got": "get", "went": "go",
    "did": "do", "had": "have", "was": "be", "were": "be", "left": "leave",
    "heard": "hear", "held": "hold", "felt": "feel", "spelt": "spell",
    "sold": "sell", "stood": "stand", "sat": "sit", "shook": "shake",
}


def stem(word):
    """A crude, predictable stem: enough to match 'laughed' with 'laugh'.

    Deliberately not a stemmer library. It has to be the same function on both sides
    of every comparison and it has to be readable to whoever checks a verdict.
    """
    w = word.lower().replace("’", "'").replace("\u2011", "-")
    if w.endswith("'s"):
        w = w[:-2]
    if w in IRREGULAR:
        return IRREGULAR[w]
    for suffix in ("ing", "ed", "es", "s", "ly"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            w = w[:-len(suffix)]
            break
    return w


def _stems(text):
    return {stem(w) for w in text.split()}


SOUND = _stems("""sound sounds silence silent gasp gasps laugh laughs laughed laughter
snicker snickers snigger sniggered hush hushed echo echoed echoes clatter clattered
crash crashed thud thuds crack cracked clink clink ringing ring cheer cheers cheered
murmur murmurs muttered muttering applause""")

ROOM = _stems("""room rooms table tables hall halls center centre reception aisle kitchen
corridor crowd guests party gathering relatives chat groupphone banquet floor
stairwell doorway""")

THING = _stems("""microphone mic glass glasses cake cakes knife knives phone phones clipboard
envelope envelopes tray trays camera plate plates bottle bottles cup cups box boxes
certificate certificates order orders pen pens card cards""")

CONNECTIVE = re.compile(
    r"\b(because|which is why|that'?s why|so that|in return|to get back|as payback|"
    r"in revenge|in retaliation|payback|as a result|meaning that|and that'?s how)\b", re.I)

MINIMISER = re.compile(
    r"\b(only|just|simply|merely|nothing|harmless|small|tiny|trifle|accident|"
    r"mixed up|mix-up|mistake)\b", re.I)

SURVIVAL = re.compile(
    r"\b(but|still|though|although|yet|however|at least|either way|survived|"
    r"kept|came out|better off)\b", re.I)

ATTRIBUTION = re.compile(
    r"\bI\s+(called|call|told|tell|said|say|claimed|claim|announced|let it be known|"
    r"spread|put it about|made out|insisted)\b", re.I)

LABEL = re.compile(
    r"\b(drama[- ]?seeker|dramatic|hysterical|oversensitive|over[- ]sensitive|petty|"
    r"ungrateful|unreliable|liar|careless|difficult|rude|jealous|obsessed|"
    r"attention[- ]?seek(?:er|ing)?|clingy|bitchy|sensitive)\b", re.I)

KNEW = re.compile(
    r"\bI\s+(knew|had known|realised|realized|suspected|figured|guessed)\b"
    r"[^.]{0,90}\b(he|she|they|him|her|them)\b[^.]{0,50}"
    r"\b(was|were|had been|would be|had)\b[^.]{0,40}"
    r"\b(in|inside|at|behind|there|up to|planning|campaign|hidden|waiting)\b", re.I)

LEFT_IT = re.compile(
    r"\b(thought|assumed|believed|imagined)\b[^.]{0,60}"
    r"\b(over|forgotten|forgot|finished|done with it|left|gone|dropped it|move on|moved on)\b",
    re.I)

SENT_RE = re.compile(r"[^.!?]+(?:[.!?]+[”\"']?|$)")


# ---------------------------------------------------------------------------
# reading
# ---------------------------------------------------------------------------

def _read(path):
    try:
        with io.open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def load(folder):
    bible = {}
    raw = _read(os.path.join(folder, "bible.json"))
    if raw:
        try:
            bible = json.loads(raw)
        except ValueError:
            # Older folders were written cp1252 by a Windows console.
            try:
                bible = json.loads(raw.encode("latin-1").decode("utf-8", "replace"))
            except ValueError:
                bible = {}
    return {
        "folder": folder,
        "bible": bible,
        "origin": _read(os.path.join(folder, "origin.md")),
        "villain": _read(os.path.join(folder, "villain_pov.md")),
    }


def sentences(text):
    out = []
    for m in SENT_RE.finditer(text or ""):
        s = " ".join(m.group(0).split())
        if s:
            out.append(s)
    return out


def words(text):
    return [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z'’\-]+", text or "")]


def content(text):
    return {stem(w) for w in words(text) if w not in STOP and len(w) > 2}


def _s(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def facts_of(loaded):
    b = loaded["bible"]
    villain = b.get("villain") or {}
    narrator = b.get("narrator") or {}
    cast = [villain.get("name"), narrator.get("name")]
    for p in (b.get("side_characters") or []):
        if isinstance(p, dict):
            cast.append(p.get("name"))
    cast = [c for c in cast if isinstance(c, str) and c.strip()]
    firsts = {c.split()[0] for c in cast if c.split()}
    trigger = _s(b.get("the_injustice") or "")
    collapse = _s(b.get("powerlessness_beat") or "")
    cost = _s(b.get("vindication") or "")
    setting = _s(b.get("setting") or "")
    return {
        "trigger": trigger,
        "collapse": collapse,
        "cost": cost,
        "setting": setting,
        "cast": cast,
        "firsts": firsts,
        "secret": _s(b.get("villains_secret") or ""),
        "villain_name": villain.get("name") if isinstance(villain.get("name"), str) else "",
        "narrator_name": narrator.get("name") if isinstance(narrator.get("name"), str) else "",
        "relationship": _s(villain.get("relationship") or ""),
    }


def _quote(sent, limit=170):
    sent = " ".join((sent or "").split()).replace("\u2011", "-").replace("\u2019", "'")
    return sent if len(sent) <= limit else sent[:limit].rstrip() + "..."


def _hit(sents, pattern):
    for s in sents:
        m = pattern.search(s)
        if m:
            return s, m.group(0)
    return None, None


# ---------------------------------------------------------------------------
# the seven rules
# ---------------------------------------------------------------------------

def rule_1_opening(sents, f):
    """First line is the admission, flat; the second sentence is what happened to him."""
    s1 = sents[0] if sents else ""
    s2 = sents[1] if len(sents) > 1 else ""
    trig = content(f["trigger"]) - {stem(w) for w in f["firsts"]}
    act_hit = sorted(trig & content(s1))
    first_person = bool(re.search(r"\bI\b", s1, re.I))
    but = re.search(r"\b(but|though|although|however)\b", s1, re.I)
    mini = MINIMISER.search(s1)
    # The first sentence is the checkable half. Whether the SECOND sentence lands the
    # consequence is a read - word overlap cannot tell "the room turned on him" from
    # "the guests smiled" - so it is quoted and handed to the reader, not scored.
    ok = bool(act_hit) and first_person and not but and not mini
    why = []
    if not act_hit:
        why.append("the first sentence names none of the trigger")
    if not first_person:
        why.append("the first sentence is not in his own first person")
    if but:
        why.append("it turns on '%s'" % but.group(0))
    if mini:
        why.append("it minimises ('%s')'" % mini.group(0))
    return {
        "verdict": "pass" if ok else "fail",
        "evidence": "1: %s\n   2: %s" % (_quote(s1), _quote(s2)),
        "note": ("; ".join(why) + "; " if why else
                 "the admission opens it flat, with no 'but' and no minimising; ") +
                "whether sentence two lands the consequence is the read",
        "judged": True,
    }


def rule_2_denial(sents, f):
    """The trigger is not denied. Softening later is the joke; denial is the failure."""
    verbs = "laughed|laugh|spelled|spell|ordered|order|slipped|slip|rewrote|rewrite|" \
            "sent|send|took|take|made|make|said|say|did|do|wrote|write|switched|switch|" \
            "deleted|delete|sold|sell|gave|give|posted|post"
    denial = re.compile(
        r"\b(I|we)\s+(never|didn'?t|did not|wasn'?t|was not|hadn'?t|had not)\b"
        r"[^.]{0,60}\b(%s)\b" % verbs, re.I)
    s, hit = _hit(sents, denial)
    if s:
        return {"verdict": "fail", "evidence": _quote(s),
                "note": "he denies the act: '%s'" % hit, "judged": False}
    return {"verdict": "pass", "evidence": _quote(sents[0] if sents else ""),
            "note": "no denial of the trigger anywhere in the account", "judged": False}


def rule_3_collapse_in_opening(sents, f):
    """Sound, room, the thing in his hands, a named relative - sentences 2 to 5."""
    window = sents[1:5]
    joined = " ".join(window)
    low = content(joined)
    cast_in = [c for c in f["cast"] if c and (c in joined or c.split()[0] in joined)]
    quoted = bool(re.search(r"[“\"]", joined))

    collapse_words = content(f["collapse"]) - {stem(w) for w in f["firsts"]}
    setting_words = content(f["setting"]) - {stem(w) for w in f["firsts"]}

    sound = bool(low & SOUND)
    room = bool(low & ROOM) or bool(low & setting_words) or bool(low & collapse_words)
    thing = bool(low & THING)
    # The named relative with quoted words is the beat the spec names outright, and the
    # one a model skips when it writes scene-setting instead of a collapse. It is
    # required; the other three are counted, because which object is in his hands is
    # the family's business and not always a noun this file knows.
    relative = bool(cast_in) and quoted
    got = [n for n, ok in (("sound", sound), ("room", room), ("the thing", thing),
                           ("a named relative, quoted", relative)) if ok]
    missing = [n for n in ("sound", "room", "the thing", "a named relative, quoted")
               if n not in got]
    ok = relative and len(got) >= 2
    return {
        "verdict": "pass" if ok else "fail",
        "evidence": "\n   ".join(_quote(s, 120) for s in window) or "(nothing in the opening)",
        "note": "%d of 4 beats in sentences 2-5: %s%s"
                % (len(got), ", ".join(got) or "none",
                   ("; missing " + ", ".join(missing)) if missing else ""),
        "judged": True,
    }


def rule_4_no_sum(sents, f):
    """He never links the trigger to what it cost him: the failure to connect is the character."""
    trig = content(f["trigger"]) - {stem(w) for w in f["firsts"]}
    # A word that is ALSO the trigger cannot count as evidence that the cost is in the
    # sentence: "all because of one laugh" is the campaign being explained, and the
    # trigger's own vocabulary lives in the collapse and cost paragraphs too.
    after = ((content(f["collapse"]) | content(f["cost"]))
             - trig - {stem(w) for w in f["firsts"]})
    # Only a sentence that holds the trigger AND his own consequence AND a causal
    # connective is him joining the two up. A sentence that explains the narrator's
    # CAMPAIGN with the trigger is not the fault rule 4.2.4 describes - he knows the
    # campaign existed, the whole account is a reply to it.
    linked = [s for s in sents
              if CONNECTIVE.search(s) and (content(s) & trig) and (content(s) & after)]
    if linked:
        return {"verdict": "fail",
                "evidence": "\n   ".join(_quote(s) for s in linked[:2]),
                "note": "%d sentence(s) explain the trigger as the cause of what he lost"
                        % len(linked),
                "judged": False}
    separate = [s for s in sents if (content(s) & trig) and (content(s) & after)]
    return {"verdict": "pass",
            "evidence": _quote(separate[0]) if separate else "(no sentence holds both halves)",
            "note": "no causal connective joins the trigger to his own loss"
                    + ("" if separate else
                       "; the account never puts them in one sentence at all"),
            "judged": False}


def rule_5_name_version(sents, f):
    """He gives the version of the name he used and admits using it."""
    attributed = []
    for s in sents:
        if ATTRIBUTION.search(s) and (LABEL.search(s) or bool(re.search(r"[“\"]", s))):
            attributed.append(s)
    if attributed:
        return {"verdict": "pass", "evidence": _quote(attributed[0]),
                "note": "a label for the narrator, given in his own first person "
                        "(a label is what can be found; the spec asks for the name)",
                "judged": True}
    label_any = [s for s in sents if LABEL.search(s)]
    return {"verdict": "fail",
            "evidence": _quote(label_any[0]) if label_any else "(no version of the name appears)",
            "note": "no first-person ownership of a name or label for the narrator",
            "judged": False}


def rule_6_last_line(sents, f):
    """The last line is the cost, in his own words: no survival, no question, no 'but'."""
    last = sents[-1] if sents else ""
    question = "?" in last
    survival = SURVIVAL.search(last)
    trig = content(f["trigger"]) - {stem(w) for w in f["firsts"]}
    cost_words = content(f["cost"]) - {stem(w) for w in f["firsts"]}
    cost_hit = sorted(cost_words & content(last))
    admission = len(trig & content(last)) >= 2
    ok = bool(last) and not question and not survival and bool(cost_hit) and not admission
    why = []
    if question:
        why.append("it is a question")
    if survival:
        why.append("it survives ('%s')" % survival.group(0))
    if not cost_hit:
        why.append("it names no part of the permanent consequence")
    if admission:
        why.append("it re-admits the act instead of stating the cost")
    return {"verdict": "pass" if ok else "fail", "evidence": _quote(last),
            "note": "; ".join(why) if why else
                    "the cost, still true, with nothing surviving it", "judged": False}


def rule_7_no_foreknowledge(sents, f):
    """He thought the other person had simply left; he never knew about the room before."""
    s, hit = _hit(sents, KNEW)
    if s:
        return {"verdict": "fail", "evidence": _quote(s),
                "note": "he claims to have known beforehand ('%s')" % hit, "judged": False}
    left = [x for x in sents if LEFT_IT.search(x)]
    return {"verdict": "pass",
            "evidence": _quote(left[0]) if left else _quote(sents[-1] if sents else ""),
            "note": "no foreknowledge claimed" +
                    ("; he thought it was over, as the brief asks" if left
                     else "; he never says he thought it was over - read this one"),
            "judged": not bool(left)}


RULES = (
    ("4.2.1", "First line: the admission, flat, no minimisation, no 'but'", rule_1_opening),
    ("4.2.2", "The trigger is not denied", rule_2_denial),
    ("4.2.3", "The collapse is his opening: sound, room, the thing, a named relative", rule_3_collapse_in_opening),
    ("4.2.4", "He never adds the trigger and the cost up", rule_4_no_sum),
    ("4.2.5", "The name gets a second life, in his own first person", rule_5_name_version),
    ("4.2.6", "Last line: the cost, with no survival, no question, no 'but'", rule_6_last_line),
    ("4.2.7", "He did not know the narrator was there before the act", rule_7_no_foreknowledge),
)


def audit(folder):
    loaded = load(folder)
    if not loaded["villain"].strip():
        return {"folder": folder, "error": "no villain_pov.md in %s" % folder, "rules": []}
    f = facts_of(loaded)
    sents = sentences(loaded["villain"])
    rules = []
    for rid, title, fn in RULES:
        res = fn(sents, f)
        res.update({"id": rid, "rule": title})
        rules.append(res)
    passed = sum(1 for r in rules if r["verdict"] == "pass")
    return {
        "folder": folder,
        "archetype": loaded["bible"].get("archetype"),
        "family_title": loaded["bible"].get("family_title"),
        "words": len(words(loaded["villain"])),
        "sentences": len(sents),
        "passed": passed,
        "rules": rules,
    }


# ---------------------------------------------------------------------------
# reporting
# ---------------------------------------------------------------------------

def render(res):
    if res.get("error"):
        return "  FAIL  " + res["error"]
    out = ["", "  %s" % os.path.basename(res["folder"].rstrip(os.sep)), ""]
    out.append("  %s · %s words, %d sentences"
               % (res.get("family_title") or res.get("archetype") or "family",
                  res["words"], res["sentences"]))
    out.append("  %d of %d rules of section 4.2 hold" % (res["passed"], len(res["rules"])))
    out.append("")
    for r in res["rules"]:
        mark = "pass" if r["verdict"] == "pass" else "FAIL"
        out.append("  %s  %s  %s" % (mark, r["id"], r["rule"]))
        for line in str(r["evidence"]).splitlines():
            out.append("      " + line)
        out.append("      -> " + r["note"])
        if r.get("judged"):
            out.append("      (needs a read: this check can only point at the evidence)")
        out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# selftest: prove each check can fail on prose that breaks only its rule
# ---------------------------------------------------------------------------

FIXTURE_BIBLE = {
    "family_title": "Fixture",
    "the_injustice": "I spelled Mason's name wrong on the birthday cake at the party, "
                     "and the table laughed.",
    "powerlessness_beat": "The room fell silent, then the table laughed at the cake. "
                          "The community centre manager wrote a note in my file.",
    "vindication": "The licensing board revoked my catering licence and entered a "
                   "permanent violation on my record.",
    "setting": "Riverton Community Centre, July 2025",
    "villain": {"name": "Vivian Ortiz", "relationship": "mother-in-law"},
    "narrator": {"name": "Mason Lee"},
    "side_characters": [{"name": "Jade Kim"}],
    "villains_secret": "She never baked the cake.",
}

GOOD = [
    "I spelled Mason's name wrong on the cake.",
    "The room went silent and then the table laughed at the plate.",
    "Jade Kim turned to me and said, “You did that on purpose.”",
    "I told the family she was being dramatic about a cake.",
    "Eight months later the licensing board revoked my catering licence.",
]


def _fixture(tmpdir, sentences_list):
    os.makedirs(tmpdir, exist_ok=True)
    with io.open(os.path.join(tmpdir, "bible.json"), "w", encoding="utf-8") as fh:
        json.dump(FIXTURE_BIBLE, fh, ensure_ascii=False)
    with io.open(os.path.join(tmpdir, "origin.md"), "w", encoding="utf-8") as fh:
        fh.write("I hosted the party.\n")
    with io.open(os.path.join(tmpdir, "villain_pov.md"), "w", encoding="utf-8") as fh:
        fh.write(" ".join(sentences_list) + "\n")
    return tmpdir


def selftest():
    import tempfile

    checks = []

    def check(name, cond, detail=""):
        checks.append((name, bool(cond), detail))

    root = tempfile.mkdtemp(prefix="brief-audit-")
    base = audit(_fixture(os.path.join(root, "good"), GOOD))
    check("a clean account passes all seven", base["passed"] == 7,
          "%d/7: %s" % (base["passed"], [r["id"] for r in base["rules"]
                                         if r["verdict"] == "fail"]))

    def fails_only(broken, rule_id):
        res = audit(_fixture(os.path.join(root, rule_id.replace(".", "")), broken))
        failed = [r["id"] for r in res["rules"] if r["verdict"] == "fail"]
        return rule_id in failed, failed

    # 4.2.1 - a "but" and a minimiser in the first line.
    ok, failed = fails_only(["I spelled Mason's name wrong on the cake, but it was only "
                             "a small mistake."] + GOOD[1:], "4.2.1")
    check("4.2.1 fails when the first line turns on 'but' and minimises", ok, failed)

    # 4.2.2 - a denial of the act.
    ok, failed = fails_only(GOOD[:1] + ["I never spelled it wrong, whatever she says."] + GOOD[1:], "4.2.2")
    check("4.2.2 fails when he denies the trigger", ok, failed)

    # 4.2.3 - the opening is about the setting, not the collapse.
    flat_open = ["I spelled Mason's name wrong on the cake.",
                 "It was a warm afternoon and I had a lot on.",
                 "I had been working since six that morning.",
                 "There were balloons and a long table.",
                 "I told the family she was being dramatic about a cake.",
                 "Eight months later the licensing board revoked my catering licence."]
    ok, failed = fails_only(flat_open, "4.2.3")
    check("4.2.3 fails when the collapse is not in the opening", ok, failed)

    # 4.2.4 - a sentence that explains the consequence as caused by the trigger.
    ok, failed = fails_only(GOOD[:2] + ["Because she laughed at my cake, the licensing "
                                       "board revoked my licence."] + GOOD[2:], "4.2.4")
    check("4.2.4 fails when he adds the two events up", ok, failed)

    # 4.2.5 - no version of the name is given or owned.
    ok, failed = fails_only([s for s in GOOD if "dramatic" not in s], "4.2.5")
    check("4.2.5 fails when no name is owned", ok, failed)

    # 4.2.6 - the last line admits again and survives.
    ok, failed = fails_only(GOOD[:-1] + ["I still think the cake was fine."], "4.2.6")
    check("4.2.6 fails when the last line survives or re-admits", ok, failed)

    # 4.2.7 - he says he knew she was there beforehand.
    ok, failed = fails_only(GOOD[:3] + ["I knew she was in the kitchen that morning and "
                                        "I saw her with the order book."] + GOOD[3:], "4.2.7")
    check("4.2.7 fails when he claims foreknowledge", ok, failed)

    # A check that fires on everything would pass the six above for the wrong reason.
    res = audit(_fixture(os.path.join(root, "good2"), GOOD))
    check("the clean account still passes after all the mutations", res["passed"] == 7,
          "%d/7" % res["passed"])

    bad = [c for c in checks if not c[1]]
    for name, ok, detail in checks:
        print("  %s  %s%s" % ("pass" if ok else "FAIL", name,
                              ("  [%s]" % detail) if (detail and not ok) else ""))
    print("\n  %d checks, %d failed" % (len(checks), len(bad)))
    return 0 if not bad else 1


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Measure a family's offender account against the shape's brief (spec 4.2).")
    ap.add_argument("folder", nargs="?", help="the family folder to audit")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--selftest", action="store_true", help="prove the checks discriminate")
    ap.add_argument("--all", action="store_true",
                    help="audit every rant family under forge_samples/ that has a villain account")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()

    folders = []
    if args.all:
        base = os.path.join(HERE, "forge_samples")
        for name in sorted(os.listdir(base)):
            p = os.path.join(base, name)
            if "rant_confession_revenge" in name and os.path.isdir(p) \
                    and os.path.exists(os.path.join(p, "villain_pov.md")):
                folders.append(p)
    elif args.folder:
        folders = [args.folder]
    else:
        ap.print_help()
        return 2

    results = [audit(f) for f in folders]
    if args.json:
        print(json.dumps(results if len(results) > 1 else results[0], indent=1,
                         ensure_ascii=False))
    else:
        for res in results:
            print(render(res))
        if len(results) > 1:
            ok = sum(1 for r in results if r.get("passed") == len(RULES))
            print("  %d of %d families meet all seven rules\n" % (ok, len(results)))
    return 0 if all(not r.get("error") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
