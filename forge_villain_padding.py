#!/usr/bin/env python
"""Clear the filler out of the offender's account: the sentences that say nothing.

    python forge_villain_padding.py <folder>            # measure, change nothing
    python forge_villain_padding.py <folder> --apply    # delete the padding, write it back
    python forge_villain_padding.py --all               # every family filing this account
    python forge_villain_padding.py --selfcheck         # offline proof, no key, no calls

WHY THIS EXISTS
---------------
The three beats can be measured and enforced, and the live family on 2026-11-02 passed
all three while still reading badly, because between its admission and its excuse sat a
paragraph of nothing:

    I shifted in my seat, feeling uneasy as always. My eyes scanned the candlelit room,
    searching reassurance still. The silverware glimmered, reflecting my nervous
    expression in silence. ... I sensed the room's temperature drop noticeably as
    winter. Mira's stare hardened, reflecting years of hidden resentment deeply.

Eighteen sentences, eighteen still photographs. Nobody does anything in any of them, and
every one of them trails off into an adverb - "still", "always", "deeply", "briefly",
"today". That is the fingerprint of text generated to a length target, and it is why the
account could satisfy the shape and still be unreadable.

`story_forge.filler_sentence()` cannot see any of it. That rule is deliberately narrow:
a sentence is filler only when NOBODY is in it, so that it never tells a writer to delete
a real beat. Every sentence above has "I" or "Mira" in it, so the counter returns zero and
the ceiling it enforces (6%) is met. Padding that puts a person on the page - which is
what a model does when it is told to hit a word count - walks straight past it.

WHAT MAKES A SENTENCE PADDING HERE
----------------------------------
Three tests, all of them counted, none of them a matter of taste:

  1. NOBODY DOES ANYTHING. Every content word in it is scenery, feeling or a vague
     adverb - seat, glass, hallway, uneasy, nervous, deeply, still. A sentence with one
     word outside that vocabulary ("I apologised to the caterer") is left alone, because
     the vocabulary is a closed list and the cost of a false positive is a deleted beat.
  2. IT CARRIES NOTHING THE ACCOUNT DOES NOT ALREADY SAY. No number, no quoted line, no
     name, no version of her name, in its only appearance in the account. A padding
     sentence that happens to hold the only mention of "the $820 receipt" is not padding:
     it is the receipt.
  3. IT IS NOT THE STRUCTURE. The opening admission, the collapse, the last line and the
     sentence that names her are never touched, whatever they are made of.

WHY DELETE RATHER THAN REWRITE
------------------------------
Every other repair in this folder asks a model to rewrite, because the fault is a matter
of shape the counter cannot produce. This fault is the opposite one: the sentences are
already carrying nothing, so the model has nothing to carry over, and a model asked to
"compress this paragraph" writes new prose - which is how the name sentence ended up
inside the filler in the first place. Deletion cannot add a fact, cannot invent a beat and
cannot drift; the whole risk it carries is removing something that mattered, and test 2
is what rules that out. So the only call this pass can make is to the filesystem.

WHAT IS VERIFIED BEFORE ANYTHING IS WRITTEN
-------------------------------------------
The cleaned account is measured again with forge_villain_scaffold's own `measure()`, and
the account is only written back when all three beats still stand and not one protected
token (number, price, quoted line, name) has gone missing. Refusing is reported, never
silent: a family that cannot be cleaned keeps its draft and says why.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass

import forge_villain_brief_audit as brief   # noqa: E402  (path set up above)
import forge_villain_scaffold as scaffold   # noqa: E402


def _forge():
    import story_forge as sf
    return sf


def _root(word):
    """One stem for a word and every form of it the vocabulary is likely to list.

    brief.stem() alone is not enough here, and the self-test found both gaps on the live
    paragraph: it turns "exhaled" into "exhal" but leaves "exhale" whole, and it turns
    "uneasily" into "uneasi" while "uneasy" stays "uneasy". Comparing the two forms
    directly is the bug - a vocabulary entry and the text it is meant to recognise have
    to reduce to the same thing. So a trailing "e" is clipped on both sides, and an
    adverb's "i" is read back as the "y" of the adjective it came from.
    """
    w = brief.stem(word)
    if len(w) > 3 and w.endswith("i"):
        w = w[:-1] + "y"
    if len(w) > 3 and w.endswith("e"):
        w = w[:-1]
    return w


def _roots(text):
    return {_root(w) for w in text.split()}


# ---------------------------------------------------------------------------
# the vocabulary of nothing: what a sentence can be made of and still say nothing
# ---------------------------------------------------------------------------
# A closed list on purpose, and read as a whole sentence: one content word outside it
# and the sentence is left alone. The lists are written as stems, because brief.stem()
# is the function used on both sides of every comparison.

# The room and the body. Everything here is setting or a thing the narrator looked at;
# none of it is a fact about what happened.
PROP = _roots("""
seat seats chair chairs glass glasses cup cups fork forks plate plates spoon spoons
knife knives cutlery silverware napkin napkins table tables room rooms hallway hall halls
wall walls window windows floor floors door doors ceiling air light lights lamp lamps
candle candles candlelight candlelit clock clocks page pages notebook sheet sheets pen pens
thumb thumbs finger fingers hand hands eye eyes mouth voice breath heartbeat heart shoulder
shoulders jaw chest face faces expression shoulder silence pause pauses moment moments
conversation chatter noise hum music temperature mood atmosphere rain snow wind evening
night morning afternoon tablecloth cutlery corner side breath edge distance ceiling
mind minds thought thoughts consequence consequences outside winter summer spring
the night the room the air the window
""")

# The interior, in the tense that reports a state rather than an act. "I thought it was
# a joke" is deliberately absent: that is his excuse, not padding.
STATE = _roots("""
shift shifted shifting shift uneasy nervous anxious tension tensions tense calm
reassurance reassuring scan scanned scanning search searched searching survey surveyed
glimmer glimmered glimmering tremble trembled trembling shake shaking shook shudder
shuddered exhale exhaled exhaling breath breathe breathed breathing sigh sighed sighing
swallow swallowed swallow blink blinked blink stare stared staring harden hardened race
raced racing catalogue cataloguing catalogue reach reached reaching hover hovered hover
stall stalled stalling flutter fluttered flutter linger lingered dim dimmed fade faded
settle settled reflect reflecting reflected mirror mirrored echo echoed echoing tap tapped
tapping drop dropped drop cool cooled warm warmed pause paused pause tremble unsteady
fidget fidgeted squirm squirmed wince winced brace braced swallow steady steadied
gather gathered gathered wrestle wrestled questionable possible impossible
feel feeling felt sense sensed sensing sit sat sitting hold held holding accept accepting
acceptance eternity inevitable match matching matched fallout dread shame guilt
""")

# Words that join a sentence together and say nothing on their own. brief.STOP covers
# most of them; these are the ones the live paragraph uses and it does not. Reading them
# as scenery is not a loosening - a sentence still has to have every other content word
# in the lists above before it is touched.
FUNCTION = _roots("""
every each like against upon onto until toward towards along around behind beside
between beyond within without through across whatever whoever however
""")

# The adverbs that are the signature itself: they add emphasis and no information, and
# the padding paragraph ends a sentence on one twelve times out of eighteen.
VAGUE = _roots("""
still always never today tonight now later again finally briefly slightly slowly
quickly suddenly deeply noticeably softly quietly barely almost nearly somehow vaguely
utterly entirely instantly eventually momentarily uncomfortably noticeably visibly
plainly simply merely really actually truly completely totally slightly faintly
""")

# The verbs a room does instead of people, borrowed from the same idea as the forge's
# own ambience list so the two rules agree about what scenery is.
AMBIENCE = _roots("""
echo echoed echoing tap tapped tapping hum hummed buzz buzzed tick ticked creak creaked
groan groaned rattle rattled hiss hissed drip dripped rustle rustled flicker flickered
glow glowed shimmer shimmered murmur murmured murmur mingle mingled linger lingered
settle settled dim dimmed fade faded waft wafted smell smelled drift drifted hang hung
glimmer glimmered flutter fluttered pause still quiet
""")

SCENERY = PROP | STATE | VAGUE | AMBIENCE | FUNCTION

QUOTED = re.compile(r"[\"\u201c]([^\"\u201d]{2,120})[\"\u201d]")


def _content(sent):
    """The words in a sentence that are supposed to carry it, in stem form.

    A capitalised word that is not the first one is a proper noun, and it is left out
    on purpose: a name is a fact, and facts are test 2's job. Counting it here made the
    fact guard unreachable - "The candle beside Nadia flickered slowly" was never
    padding-shaped at all, because "Nadia" is not in a vocabulary of scenery - so a
    sentence could smuggle a name in and still be read as saying something.
    """
    out = []
    for i, w in enumerate(re.findall(r"[A-Za-z][A-Za-z'\u2019\-]*", sent or "")):
        if w.lower() in brief.STOP:
            continue
        if i and w[:1].isupper():
            continue
        out.append(w)
    return out


def says_nothing(sent):
    """Why this sentence is made of scenery - or "" when it isn't.

    Read as a whole: one content word the vocabulary does not hold and the sentence is
    treated as saying something. That asymmetry is the point - a false positive deletes
    a beat, a false negative leaves a dull sentence on the page.
    """
    if not sent or sent.strip().endswith("?"):
        return ""
    words = _content(sent)
    if len(words) < 3:
        return ""
    outside = [w for w in words if _root(w) not in SCENERY]
    if outside:
        return ""
    return "every content word in it is scenery, feeling or a vague adverb"


def facts_in(sent, f):
    """The facts a deletion of this sentence could take with it.

    Numbers, prices and times; quoted lines; any name on the family's cast;    the version
    of her name this family uses; and any capitalised word inside the sentence that
    is not its first word. Lowercase, so "Victor" and "victor" are the same fact.
    """
    sf = _forge()
    out = {m.group(0).strip().lower() for m in sf._NUMBER_RE.finditer(sent or "")}
    out |= {" ".join(m.group(1).lower().split()) for m in QUOTED.finditer(sent or "")}
    toks = (sent or "").split()
    for i, tok in enumerate(toks):
        if i == 0:
            continue
        m = re.match(r"[A-Z][a-z]{2,}", tok.strip("\u201c\u201d\"'(),.!?;:"))
        if m:
            out.add(m.group(0).lower())
    low = (sent or "").lower()
    for name in (f.get("cast") or []):
        first = (name or "").split()[0].lower()
        if first and re.search(r"\b%s\b" % re.escape(first), low):
            out.add(first)
    for version in (f.get("name_versions") or []):
        # Whole words only. "nad" is inside "Nadia", and a substring match makes this
        # sentence look as if it carries a fact the account already has twice over.
        if version and re.search(r"\b%s\b" % re.escape(version.lower()), low):
            out.add(version.lower())
    return out


def fact_counts(text, f):
    """How many sentences each fact appears in, over the whole account."""
    counts = {}
    for s in brief.sentences(text):
        for fact in facts_in(s, f):
            counts[fact] = counts.get(fact, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# scanning
# ---------------------------------------------------------------------------

def _paragraphs(text):
    """The account as paragraphs of sentences, with each sentence's global position."""
    out, n = [], 0
    for block in re.split(r"\n\s*\n", (text or "").strip()):
        sents = [s.strip() for s in brief.sentences(block) if s.strip()]
        if not sents:
            continue
        out.append(sents)
        n += len(sents)
    return out, n


def _structure(text, bible):
    """The sentences a cleaner may not touch, and where the beats currently stand."""
    m = scaffold.measure(text, bible)
    total = len(brief.sentences(text))
    keep = {}
    if total:
        keep[0] = "the opening admission"
        keep[total - 1] = "the last line"
    if m.get("collapse_at"):
        keep[m["collapse_at"] - 1] = "the collapse"
    versions = [v.lower() for v in (m.get("names") or [])]
    sents = brief.sentences(text)
    # Only the sentence that DELIVERS the name beat is protected: the one with his own
    # attribution and the version in it, which is the shape brief.rule_5_name_version
    # accepts. Protecting every sentence that mentions her was too wide - it claimed
    # "The candle beside Nad flickered slowly", which is padding that happens to hold a
    # word the account already says elsewhere, and it left the fact guard unasked.
    # The fallback stays wide on purpose: an account whose name beat does not land has
    # nothing safe to delete around it.
    named_at = None
    for i, s in enumerate(sents):
        low = s.lower()
        if not any(v and re.search(r"\b%s\b" % re.escape(v), low) for v in versions):
            continue
        owned = brief.ATTRIBUTION.search(s) and (brief.LABEL.search(s)
                                                or re.search(r"[\"\u201c']", s))
        if owned and named_at is None:
            named_at = i
    if named_at is None:
        for i, s in enumerate(sents):
            if any(v and re.search(r"\b%s\b" % re.escape(v), s.lower())
                   for v in versions):
                keep[i] = "the sentence that names her"
    else:
        keep[named_at] = "the sentence that names her"
    return keep, m


def facts_of_family(text, bible):
    """The family's own facts: its cast, and the version of her name it uses."""
    f = brief.facts_of({"bible": bible or {}})
    # name_versions() reads the first letter of the narrator's name to break a tie, and
    # a folder with no bible has no name to read: give it a placeholder rather than
    # crash on a family whose bible is missing.
    if not (f.get("narrator_name") or "").strip():
        f["narrator_name"] = "x"
    if not (f.get("villain_name") or "").strip():
        f["villain_name"] = "x"
    f["name_versions"] = list(scaffold.name_versions(bible or {}, f))
    return f


def scan(text, bible):
    """Every sentence, with why it is padding and why it may or may not go."""
    f = facts_of_family(text, bible)
    counts = fact_counts(text, f)
    keep, beats = _structure(text, bible)
    paras, _ = _paragraphs(text)
    rows, n = [], 0
    for p, sents in enumerate(paras):
        for i, s in enumerate(sents):
            reason = says_nothing(s)
            row = {"at": n + 1, "paragraph": p, "sentence": s, "padding": bool(reason),
                   "why": reason, "keep_because": "", "facts": sorted(facts_in(s, f))}
            if reason:
                if n in keep:
                    row["padding"], row["keep_because"] = False, keep[n]
                else:
                    only = sorted(t for t in facts_in(s, f) if counts.get(t, 0) <= 1)
                    if only:
                        row["padding"] = False
                        row["keep_because"] = ("the only mention of %s"
                                               % ", ".join(only[:3]))
            rows.append(row)
            n += 1
    return {"rows": rows, "beats": beats, "facts": counts, "sentences": n}


def _rebuild(paras, drop):
    """The account with the sentences at the given global positions removed.

    Paragraphs that lose every sentence are dropped rather than left as gaps: an empty
    paragraph is the padding announcing itself twice.
    """
    out, n = [], 0
    for sents in paras:
        kept = []
        for s in sents:
            if n not in drop:
                kept.append(s)
            n += 1
        if kept:
            out.append(" ".join(kept))
    return "\n\n".join(out) + "\n"


def clean(text, bible):
    """Delete the padding, or explain why the account must stay as it is."""
    found = scan(text, bible)
    drop = {r["at"] - 1 for r in found["rows"] if r["padding"]}
    info = {"at": _now(), "before": _summary(text, bible, found=found), "dropped": [],
            "applied": False, "reason": "", "after": None}
    if not drop:
        info["reason"] = "no sentence is padding"
        info["after"] = info["before"]
        return text, info

    info["dropped"] = [r["sentence"] for r in found["rows"] if r["padding"]]
    paras, _ = _paragraphs(text)
    new = _rebuild(paras, drop)

    # The gate. Deleting a sentence can only lose a fact, so one comparison is enough -
    # but it is made against the same function that guards every model rewrite in this
    # folder, not against a second opinion written here.
    sf = _forge()
    lost = sorted(sf.protected_tokens(text) - sf.protected_tokens(new))
    if lost:
        info["reason"] = "the cleanup dropped %s" % (lost[:4],)
        return text, info

    after = scaffold.measure(new, bible)
    if found["beats"]["ok"] and not after["ok"]:
        info["reason"] = ("the cleanup broke a beat: %s"
                          % "; ".join(after["problems"] or ["?"]))
        return text, info
    if after["collapse_ok"] and not found["beats"]["collapse_ok"]:
        info["reason"] = "the cleanup landed the collapse the draft did not have"
        return text, info

    info["applied"] = True
    info["after"] = _summary(new, bible, beats=after)
    return new, info


def _summary(text, bible, found=None, beats=None):
    if found is None:
        found = scan(text, bible)
    if beats is None:
        beats = found["beats"]
    return {"words": len((text or "").split()),
            "sentences": found["sentences"],
            "padding_sentences": sum(1 for r in found["rows"] if r["padding"]),
            "beats": {k: beats.get(k) for k in
                      ("collapse_ok", "last_ok", "name_ok", "ok")},
            "problems": beats.get("problems") or []}


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# files
# ---------------------------------------------------------------------------

def read_text(path):
    try:
        with io.open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def read_bible(folder):
    try:
        with io.open(os.path.join(folder, "bible.json"), encoding="utf-8") as fh:
            return json.loads(fh.read())
    except (OSError, ValueError):
        return {}


def apply_to(folder, verbose=True):
    path = os.path.join(folder, "villain_pov.md")
    text = read_text(path)
    bible = read_bible(folder)
    new, info = clean(text, bible)
    if info["applied"]:
        with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(new.strip() + "\n")
    with io.open(os.path.join(folder, "villain_padding.json"), "w", encoding="utf-8") as fh:
        json.dump(info, fh, indent=2, ensure_ascii=False)
    return info


def families(one=None, every=False):
    if one:
        return [os.path.abspath(one)]
    if not every:
        return []
    top = os.path.join(HERE, "forge_samples")
    out = []
    for name in sorted(os.listdir(top)):
        d = os.path.join(top, name)
        if (os.path.isfile(os.path.join(d, "villain_pov.md"))
                and scaffold.declares_scaffold(d)):
            out.append(d)
    return out


def render(folder, found):
    rows = found["rows"]
    pad = [r for r in rows if r["padding"]]
    out = ["", "  %s" % os.path.basename(os.path.normpath(folder)),
           "  %d sentences, %d padding" % (found["sentences"], len(pad))]
    for r in pad:
        out.append("    #%-3d %s" % (r["at"], brief._quote(r["sentence"], 92)))
    for r in [r for r in rows if r["why"] and not r["padding"]]:
        out.append("    #%-3d kept - %s: %s"
                   % (r["at"], r["keep_because"], brief._quote(r["sentence"], 78)))
    b = found["beats"]
    out.append("  beats: collapse %s, last line %s, the name %s -> %s"
               % (b["collapse_ok"], b["last_ok"], b["name_ok"],
                  "in shape" if b["ok"] else "not in shape"))
    return "\n".join(out)


# ---------------------------------------------------------------------------
# self-test
# ---------------------------------------------------------------------------

BASE = (
    "I read her new name out at the party. "
    "The room went quiet and then the whole table laughed, and Aunt Ruth said, \"Say it "
    "again, louder.\" "
    "I called her \"Nad\" all evening, the way I always have. "
    "I thought it was a joke everybody was in on. "
    "I told them she had been hiding it for a year. "
    "I never knew she would take it as far as she did. "
    "The licensing board flagged my bakery licence permanently and I do not trade any more."
)

BIBLE = {
    "the_injustice": "I read her new name out at the party, in front of the family.",
    "powerlessness_beat": ("The room went quiet and then the whole table laughed. Aunt Ruth "
                           "said the name again, louder, and everybody stared and whispered."),
    "vindication": "The licensing board flagged my bakery licence permanently.",
    "villain": {"name": "Aunt Ruth", "relationship": "her aunt"},
    "narrator": {"name": "Nadia Okafor"},
    "side_characters": [],
    "setting": "a rented hall",
    "anchors": ["the cake read 'Happy Birthday, Nad'"],
}

# The live family's paragraph, verbatim from 2026-11-02 - the text this file was
# written to clear.
PADDING = (
    " I shifted in my seat, feeling uneasy as always."
    " My eyes scanned the candlelit room, searching reassurance still."
    " The silverware glimmered, reflecting my nervous expression in silence."
    " I sensed the room's temperature drop noticeably as winter."
    " My mind raced, cataloguing every possible consequence quickly now."
    " I reached for the glass, fingers shaking slightly still."
    " The conversation stalled, each pause feeling like eternity still."
    " Outside, rain tapped against the window, matching my heartbeat."
    " Finally, I exhaled slowly, accepting the inevitable fallout today."
)


def _fit(text):
    """Put the padding after the collapse, where the live family keeps it."""
    head, rest = text.split("I called her", 1)
    return head + PADDING.strip() + " I called her" + rest


def selftest():
    """Prove the cleaner discriminates: each fact is held alone, and nothing else moves."""
    checks = []

    base = scan(BASE, BIBLE)
    checks.append(("a clean account has no padding in it", not any(
        r["padding"] for r in base["rows"])))
    same, info = clean(BASE, BIBLE)
    checks.append(("cleaning an account with no padding changes nothing", same == BASE))
    checks.append(("...and says so instead of reporting a repair",
                   not info["applied"] and info["reason"] == "no sentence is padding"))

    live = _fit(BASE)
    found = scan(live, BIBLE)
    checks.append(("the live family's filler paragraph is found",
                   len([r for r in found["rows"] if r["padding"]]) == 9))

    cleaned, info = clean(live, BIBLE)
    checks.append(("the filler paragraph is cleared", info["applied"]))
    checks.append(("...every padding sentence is gone",
                   info["after"]["padding_sentences"] == 0))
    checks.append(("...and no fact went with it",
                   _forge().protected_tokens(live) == _forge().protected_tokens(cleaned)))
    checks.append(("...and the account is shorter by the padding's own words",
                   info["after"]["words"] < info["before"]["words"]))
    checks.append(("...and the three beats still stand", info["after"]["beats"]["ok"]))
    checks.append(("...and the name sentence survived",
                   "I called her \"Nad\"" in cleaned))
    checks.append(("...and cleaning twice changes nothing the second time",
                   clean(cleaned, BIBLE)[0] == cleaned))

    # Each of the three guards, alone, on the same paragraph. The sentences that carry
    # them have to be padding-shaped to start with, or the check proves nothing: the
    # first version of these used "The invoice for $820 sat on the table", and "invoice"
    # alone kept it, so the fact guard was never reached.
    money = _fit(BASE).replace("I reached for the glass, fingers shaking slightly still.",
                               "The glass beside the candle sat still at $820.")
    row = [r for r in scan(money, BIBLE)["rows"] if "$820" in r["sentence"]][0]
    checks.append(("a padding-shaped sentence holding a number is kept",
                   row["why"] and not row["padding"]))
    checks.append(("...and the reason names the number it holds",
                   "$820" in row["keep_because"]))

    version = _fit(BASE).replace(
        "I sensed the room's temperature drop noticeably as winter.",
        "The candle beside Nadia flickered slowly still.")
    row = [r for r in scan(version, BIBLE)["rows"] if "beside Nadia" in r["sentence"]][0]
    checks.append(("a padding-shaped sentence holding a name is kept",
                   row["why"] and not row["padding"]))
    checks.append(("...and it is the only mention that stops it",
                   "the only mention of nadia" in row["keep_because"]))

    # The other half of that rule: a fact the account states elsewhere can go, because it
    # survives the deletion. "Nad" is said in the name sentence, so this is droppable.
    repeat = _fit(BASE).replace(
        "I sensed the room's temperature drop noticeably as winter.",
        "The candle beside Nad flickered slowly still.")
    row = [r for r in scan(repeat, BIBLE)["rows"] if "beside Nad" in r["sentence"]][0]
    checks.append(("a padding sentence repeating a fact said elsewhere is droppable",
                   row["why"] and row["padding"]))

    event = _fit(BASE).replace(
        "Outside, rain tapped against the window, matching my heartbeat.",
        "I deleted the footage before anyone thought to look for it.")
    row = [r for r in scan(event, BIBLE)["rows"] if "deleted the footage" in r["sentence"]][0]
    checks.append(("a sentence with one word outside the vocabulary is not touched",
                   not row["padding"] and row["why"] == ""))

    opener = scan(_fit("I shifted uneasily in my seat as always. " + BASE), BIBLE)
    checks.append(("the opening admission is never a deletion, even when it looks static",
                   not opener["rows"][0]["padding"]
                   and opener["rows"][0]["keep_because"] == "the opening admission"))

    closer = scan(BASE + " I exhaled slowly in the hallway still.", BIBLE)
    checks.append(("the last line is never a deletion",
                   not closer["rows"][-1]["padding"]
                   and closer["rows"][-1]["keep_because"] == "the last line"))

    # The forge's own filler rule cannot see any of this; that is the reason this exists.
    sf = _forge()
    checks.append(("the forge's filler counter sees none of the live paragraph",
                   sf.filler_stats(_fit(BASE))["filler_sentences"] == 0))
    checks.append(("...while this counter sees all nine",
                   len([r for r in scan(_fit(BASE), BIBLE)["rows"] if r["padding"]]) == 9))

    allpad = "I read her new name out at the party. " + PADDING.strip().replace(
        "I called her", "I said her")
    allpad += " The licensing board flagged my bakery licence permanently."
    f = scan(allpad, BIBLE)
    cleaned, info = clean(allpad, BIBLE)
    checks.append(("a paragraph that is entirely padding is removed, not emptied",
                   info["applied"] and "\n\n\n" not in cleaned
                   and not cleaned.startswith("I shifted")))

    # Wired in, and wired in the right place. The scaffold pass moves where the beats
    # land, so a cleanup that ran BEFORE it would be undone by the rewrite that follows;
    # and a pass nobody calls is a file, not a fix.
    src = read_text(os.path.join(HERE, "story_forge.py"))
    called = "_padding.clean(text, bible)" in src
    checks.append(("the forge runs this pass on every account it writes", called))
    checks.append(("...after the scaffold pass, which would otherwise undo it",
                   called and src.index("_scaffold.rewrite") < src.index("_padding.clean")))

    for name, ok in checks:
        print("  %s  %s" % ("PASS" if ok else "FAIL", name))
    bad = [n for n, ok in checks if not ok]
    print("\n  %d checks, %d fail" % (len(checks), len(bad)))
    return 0 if not bad else 1


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Clear the padding out of the offender's account.")
    ap.add_argument("folder", nargs="?", help="a family folder")
    ap.add_argument("--all", action="store_true",
                    help="every family whose shape files this account (%s)"
                         % ", ".join(scaffold.SCAFFOLD_SHAPES))
    ap.add_argument("--apply", action="store_true",
                    help="delete the padding and write the account back")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selfcheck", action="store_true")
    args = ap.parse_args(argv)

    if args.selfcheck:
        return selftest()

    targets = families(args.folder, args.all)
    if not targets:
        print("give a folder, or --all")
        return 2

    changed = 0
    for folder in targets:
        text = read_text(os.path.join(folder, "villain_pov.md"))
        bible = read_bible(folder)
        found = scan(text, bible)
        if args.json:
            print(json.dumps({"folder": folder, "rows": found["rows"]},
                             ensure_ascii=False))
        else:
            print(render(folder, found))
        if not args.apply:
            continue
        info = apply_to(folder)
        changed += 1 if info["applied"] else 0
        if info["applied"]:
            print("  -> %d padding sentences deleted, %d words -> %d%s"
                  % (len(info["dropped"]), info["before"]["words"],
                     info["after"]["words"],
                     "" if info["after"]["beats"]["ok"] else "  (beats broken!)"))
        else:
            print("  -> unchanged: %s" % info["reason"])

    if not args.apply:
        print("\nplan only - nothing written. Re-run with --apply.")
    else:
        print("\n%d of %d account(s) cleaned." % (changed, len(targets)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
