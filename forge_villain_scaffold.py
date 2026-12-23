#!/usr/bin/env python
"""Hold the offender's account to the two beats that decide whether it reads as his.

RANT_SHAPE_SPEC 4.2 asks for two things the prose brief kept losing: the COLLAPSE is his
opening, and the LAST LINE is what it cost him. Both are POSITIONS in the text, so both
can be counted without a model - and a position can be enforced, where a sentence of
advice can only be hoped for.

    python forge_villain_scaffold.py <folder>            # measure, spend nothing
    python forge_villain_scaffold.py <folder> --apply    # rewrite once, vet, write
    python forge_villain_scaffold.py --selfcheck         # offline proof, no key, no calls

WHY THIS EXISTS
---------------
The brief has said "THE COLLAPSE IS HIS OPENING, NOT HIS CLIMAX" since the shape was
written, and the first two live families both spent three or four sentences admitting
before the room arrived ("I spilled the secret at dinner. I revealed my legal name change
across the table. It was wrong.") and both closed on a second admission ("It was my
mistake.") - the exact "admits and retracts in one breath" the brief itself forbids.

A brief is advice. A position is a measurement. This measures where the room actually
turns and what the last sentence actually does, asks for a rewrite that moves nothing but
those two places, and measures the answer again. A round is kept only when a missing beat
landed and none that had landed was lost, so the account can only move towards the shape;
the family is called in shape only when both beats are measured in place, and a round
that lands one of them is written back and reported as partial rather than thrown away.

WHAT IT CAN AND CANNOT SEE
--------------------------
The collapse is located by the family's own powerlessness_beat, never by a house
template: the sentence with the most of that beat's words, plus the reaction vocabulary
(sound, laughter, staring, the room turning) and the named relative who spoke. A
sentence that merely mentions the dinner table scores nothing, which is what separates
"across the table" from "the room erupted".

The last line is read by forge_villain_brief_audit's own rule 4.2.6 - one counter, one
verdict - so this file cannot drift from the audit that reports on the same rule.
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

# A Windows console is cp1252 by default and these accounts are full of quotes and
# dashes; one unencodable glyph must not end a run with UnicodeEncodeError.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass

import forge_villain_brief_audit as brief   # noqa: E402  (path set up above)

# The reaction itself, which is what makes a sentence the collapse rather than the
# setting. brief.SOUND already holds laughter, silence, applause and the clatter of a
# room; these are the verbs a room turns with.
REACTION = brief.SOUND | brief._stems("""
shout shouts shouted shouting yell yells yelled yelling scream screamed stare stares
stared staring glare glared turn turned turning erupt erupted erupts quiet whisper
whispered whispers mutter muttered gasp gasped hush hushed froze frozen gasp applause
snap snapped bark barked roar roared""")

# What counts as a named person SPEAKING. "Laughed" is deliberately absent: the villain
# laughing at his own line is not the room turning, and it put the live fixture's own
# admission ("I laughed at Ethan's toast") at sentence one as if it were the collapse.
# A room laughing is caught by REACTION + ROOMISH, which needs the room in the sentence.
SPEECH = re.compile(
    r"\b(said|says|saying|told|tells|shouted|yelled|snapped|asked|whispered|"
    r"announced|repeated|muttered|screamed|roared|read out|called)\b", re.I)

# The room itself. A reaction with nothing around it is not the collapse: "I thought she
# was laughing with us" is an excuse, and the live family's "across the table" is scenery.
ROOMISH = brief.ROOM | brief._stems("""
everyone everybody crowd guests relatives family hall party gathering people group
whole all room table
""")

QUOTE = re.compile(r"[\u201c\u201d\"]")

# THE SHAPES THAT DECLARE THE SCAFFOLD. story_forge holds a family to these two beats
# only where its archetype says `villain_scaffold`, and this file reads the same
# declaration off the family. Measuring every family would be a different claim about a
# different shape: on 2026-11-02 `--all` reported "1 of 47 in shape", counting 43
# families whose offender's account was never supposed to open on a collapse at all.
SCAFFOLD_KEY = "villain_scaffold"
SCAFFOLD_SHAPES = ("rant_confession_revenge",)
BEATS = 3                # collapse, last line, the name

COLLAPSE_BY = 2          # the shape's own number: the room turns by his second sentence
RATIO = (0.85, 1.20)     # how far a rewrite may move the account's own length
ROUNDS = 2               # one to move the collapse, one for the last line


# ---------------------------------------------------------------------------
# measuring
# ---------------------------------------------------------------------------

def _names(f):
    return [c.split()[0].lower() for c in f["cast"] if c.split()]


def is_collapse(sent, f):
    """Is this sentence the room turning on him?

    Two shapes count, and both are things the auditor can point at:
      * a named member of the family speaking - the beat the spec names outright; or
      * a reaction (laughter, silence, staring, the room going up) WITH the room in it,
        so that an excuse mentioning laughter at the wrong moment is not mistaken for
        the event.
    What does NOT count is scenery: "across the table" is where he was sitting, not
    what happened to him. That distinction is the whole reason this is measured rather
    than briefed - the live family's sentence two passed a beat check and said nothing.
    """
    c = brief.content(sent)
    low = sent.lower()
    names = _names(f)
    if any(n in low for n in names) and (QUOTE.search(sent) or SPEECH.search(sent)):
        return True
    return bool(c & REACTION) and bool(c & ROOMISH)


def collapse_position(sents, f):
    """The FIRST sentence that turns the room, or None."""
    for i, s in enumerate(sents):
        if is_collapse(s, f):
            return i
    return None


ROLE = {"mom", "mum", "mummy", "mommy", "dad", "daddy", "father", "mother", "sister",
        "brother", "aunt", "auntie", "uncle", "son", "daughter", "gran", "nan",
        "grandma", "grandpa", "cousin", "wife", "husband", "boss", "manager"}


def _flat(value):
    """The text of a bible field, without the quotes its container adds.

    `str(["the cake read 'Happy Birthday, Nad'"])` wraps every element in quotes of its
    own, and splitting THAT on quotes reads the list's punctuation as quotation: on the
    live family it returned "Jan", "Legal" and "Cake" - words between the list's own
    quote marks. The container is walked instead.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return " ".join(_flat(v) for v in value)
    if isinstance(value, dict):
        return " ".join(_flat(v) for v in value.values())
    return "" if value is None else str(value)


def name_versions(bible, f):
    """The versions of the narrator's name this family actually uses.

    Read from the quoted spans of the bible, because that is where this corpus keeps
    them: the cake's inscription ("Happy Birthday, Maya"), the legal name in the
    anchors. The LAST capitalised word inside the quote is the version - the rest of
    "Happy Birthday, Maya" is the occasion, not the name - and anything that is part
    of the narrator's or the villain's own name is dropped.

    No list and no model: a family about a cake is asked for the name on its own cake.
    """
    own = {w.lower() for n in (f["narrator_name"], f["villain_name"]) for w in n.split()}
    text = " ".join(_flat(bible.get(k)) for k in
                    ("anchors", "the_injustice", "powerlessness_beat", "premise_summary",
                     "campaign_traces", "series_hooks", "backstory"))
    # Split on every quote character and take the odd segments - the inside of each
    # quoted span. A close-quote regex has to choose a delimiter, and mixed quoting
    # ("the cake read 'Happy Birthday, Nad'") makes it close on the wrong one; splitting
    # walks the nestings in order and needs no guess.
    out = []
    for span in re.split(r"[\"'\u2018\u2019\u201c\u201d]", text)[1::2]:
        caps = re.findall(r"[A-Z][a-z'\-]{2,}", span)
        if not caps:
            continue
        word = caps[-1]
        if word.lower() in own or word.lower() in brief.STOP or word.lower() in ROLE:
            continue
        if word not in out:
            out.append(word)
    # A version of her name starts with the same letter as her name. "Maya" for Mira
    # Patel is one; "Oak" from a quote about something else is not, and "Mom" is a
    # role. Where nothing shares the initial the candidates are still offered, because
    # a family may use a name with no resemblance at all - but only where nothing does.
    first = (f["narrator_name"] or " ").split()[0][:1].lower()
    same = [w for w in out if w[:1].lower() == first]
    best = same or out
    return best[:2]


def measure(text, bible):
    """The three beats, in words, from the account alone. No model, no guesses, no calls."""
    f = brief.facts_of({"bible": bible or {}})
    sents = brief.sentences(text)
    i = collapse_position(sents, f)
    found = i is not None
    at = (i + 1) if found else None
    collapse_ok = bool(found) and at <= COLLAPSE_BY

    last = brief.rule_6_last_line(sents, f)
    last_ok = last["verdict"] == "pass"
    # The audit's own rule 4.2.5, imported for the same reason as 4.2.6: one counter,
    # one verdict, so this tool and the report on the same account cannot disagree.
    naming = brief.rule_5_name_version(sents, f)
    versions = name_versions(bible or {}, f)
    # ...and then the thing the rule is for. 4.2.5 accepts an owned LABEL ("she was
    # being dramatic") because a label is what a checker can find; the spec asks for the
    # version of her NAME. Where the family's own version can be read out of its bible,
    # the account has to contain that word, in his first person. Where it cannot, the
    # rule's verdict stands alone rather than being invented.
    low_text = (text or "").lower()
    used = [n for n in versions if n.lower() in low_text]
    name_ok = naming["verdict"] == "pass" and (bool(used) if versions else True)
    if name_ok:
        name_note = naming["note"]
    elif naming["verdict"] != "pass":
        name_note = naming["note"]
    else:
        name_note = ("his first person never gives the version of her name this family "
                     "uses (%s)" % ", ".join(versions))

    problems = []
    if not sents:
        problems.append("the account is empty")
    elif not found:
        problems.append("the room never turns anywhere in the account")
    elif not collapse_ok:
        problems.append("the collapse starts at sentence %d, not by sentence %d"
                        % (at, COLLAPSE_BY))
    if sents and not last_ok:
        problems.append("the last line is not the cost: %s" % last["note"])
    if sents and not name_ok:
        problems.append("the name he used for her is never given in his own first person")

    return {
        "sentences": len(sents),
        "words": len(brief.words(text)),
        "collapse_sentence": (sents[i] if found else ""),
        "collapse_at": at,
        "collapse_ok": collapse_ok,
        "last": (sents[-1] if sents else ""),
        "last_note": last["note"],
        "last_ok": last_ok,
        "name_sentence": naming["evidence"],
        "name_note": name_note,
        "name_ok": name_ok,
        "names": versions,
        "names_used": used,
        "ok": bool(sents) and collapse_ok and last_ok and name_ok,
        "problems": problems,
    }


def beats(m):
    return sum(1 for ok in (m["collapse_ok"], m["last_ok"], m["name_ok"]) if ok)


# ---------------------------------------------------------------------------
# the one rewrite
# ---------------------------------------------------------------------------

SYSTEM = """You rewrite one first-person account so that three things are in place, and \
you change nothing else. It is a person talking to a listener who already knows the \
other side of the story. Everything in the first person is HIS: the relation he is to \
her is not something he can call his own (he is her father; he has no father in this \
story unless the bible gives him one), and her name, her secret and her name change \
stay hers.

You NEVER add an event, a person, a number or a quote the draft does not already \
contain, you never explain why what he did caused what happened to him, and you never \
write a sentence of commentary about the account. You move what is already there, you \
name the version of her name he used, you replace the last line, and you stop."""


def rewrite_prompt(text, m, bible, words_now):
    lo, hi = int(round(words_now * RATIO[0])), int(round(words_now * RATIO[1]))
    wrong = []
    if not m["collapse_ok"]:
        if m["collapse_at"]:
            wrong.append(
                "1. THE COLLAPSE IS IN THE WRONG PLACE. The room turning on him starts "
                "at sentence %d (\"%s\"). It has to be his SECOND sentence - the flat "
                "admission of the tiny thing, then the room, then everything else. "
                "Everything he currently says between the admission and the room is "
                "already covered later in the account; do not delete the facts, move "
                "them behind the collapse." % (m["collapse_at"],
                                               m["collapse_sentence"][:200]))
        else:
            wrong.append(
                "1. THE ROOM NEVER TURNS. Nothing in the account shows the room "
                "reacting, which is the whole event. His SECOND sentence must carry "
                "it, built from what the account already contains.")
    if not m["last_ok"]:
        wrong.append(
            "2. THE LAST LINE IS NOT THE COST. It is \"%s\". The account must close on "
            "the permanent consequence he is living with now, stated flatly in his own "
            "words, still true on that line. The consequence is this: %s That final "
            "sentence has to name a piece of it - the note, the flag, the lost seat, "
            "the office, the record - in the fewest words that carry it. Do NOT close on "
            "\"It was my mistake\", on another admission of the tiny thing, on an "
            "apology, on a question, or on anything that survives it (no \"but\", "
            "\"still\", \"though\", \"at least\"). The admission already happened in "
            "sentence one; this line is what it cost him."
            % (m["last"][:200], json.dumps(str(bible.get("vindication") or ""),
                                           ensure_ascii=False)))
    if not m["name_ok"]:
        used = m.get("names") or []
        which = ("the version this family uses, %s" % ", ".join('\"%s\"' % n for n in used)
                 if used else "the version this family uses for her, taken from the bible")
        wrong.append(
            "3. THE NAME IS NEVER SAID. He used a version of her name - %s - and one "
            "sentence of his own has to say so in the first person, with the name in "
            "quotes: he called her that, or wrote it, or said it out loud, and he admits "
            "he did. One sentence, in his voice, anywhere in the account; not a label "
            "for her character (\"petty\", \"dramatic\") and not a description of other "
            "people using it." % which)

    keep = [
        "Every fact already in the account stays: the same people by name, the same "
        "numbers, the same quotes, the same excuse in the middle.",
        "The tiny thing is still admitted in his first sentence, and the account is "
        "still his - he reports the other person's campaign, he never performs it. "
        "He is the one who did it, so he never says \"my dad\" or \"my father\" of "
        "himself and never calls her name change or her secret his own: those are "
        "hers, and say \"her\" or her name.",
        "Length: %d to %d words. The draft is %d. Do not pad it and do not cut it down."
        % (lo, hi, words_now),
        "No new sentence may be added beyond what moving the collapse needs, and no "
        "fact may be dropped.",
    ]
    return ("THE ACCOUNT:\n%s\n\nWHAT IS WRONG - fix exactly these, and only these:\n%s\n\n"
            "WHAT MUST NOT CHANGE:\n- %s\n\nReturn the whole rewritten account, plain "
            "prose, no headings, no notes."
            % (text.strip(), "\n".join(wrong), "\n- ".join(keep)))


def _vet(text, candidate, bible, words_now):
    """Why this rewrite may not be considered at all - or "" when it may.

    These are the ways a scaffold rewrite cheats: it comes back empty, it quietly drops
    a name or a number while moving a sentence, or it answers the length window with
    padding. A rewrite that trips one of these is not weighed against the draft at all.
    """
    if not candidate:
        return "empty rewrite"
    lost = sorted(_forge().protected_tokens(text) - _forge().protected_tokens(candidate))
    if lost:
        return "rewrite dropped %s" % (lost[:4],)
    ratio = len(candidate.split()) / max(1, words_now)
    if not RATIO[0] <= ratio <= RATIO[1]:
        return "rewrite changed length by %+.0f%%" % ((ratio - 1) * 100)
    return ""


def _improved(before, after):
    """More beats landed, and none that had landed were lost.

    The count alone is not enough: a rewrite can fix the last line by breaking the
    collapse and tie on the total. Every beat that was ok before has to still be ok.
    """
    if beats(after) <= beats(before):
        return False
    return all(after[k] for k in ("collapse_ok", "last_ok", "name_ok") if before[k])


def rewrite(gen, text, bible, verbose=True, rounds=ROUNDS):
    """Ask for the beats, keep every strict improvement, stop when all are in place.

    ONE CALL WAS NOT ENOUGH, measured live on 2026-11-02: the first rewrite moved the
    collapse to sentence two and still closed on "It was my mistake." - the harder of
    the two habits, and the one the model reaches for by default. Asking a second time
    with only the remaining fault named is what a person editing would do.

    A round is kept only when a beat that was missing has landed and no beat that had
    landed was lost (`_improved`), so the account can only move towards the shape and
    can never be churned back by a cleverer rewrite. Every beat lands or the draft's
    improvement stands on disk and is reported as partial - never silently as done.
    """
    m0 = measure(text, bible)
    info = {"before": m0, "rounds": [], "applied": False, "ok": m0["ok"]}
    if m0["ok"]:
        info["reason"] = "every beat already in place"
        info["after"] = m0
        return text, info

    words_now = len(text.split())
    best_text, best = text, m0
    info["candidate"] = ""
    for n in range(1, max(1, rounds) + 1):
        usr = rewrite_prompt(best_text, best, bible, words_now)
        candidate = gen.chat(SYSTEM, usr, max_tokens=1700, tag="villain_pov:scaffold") or ""
        candidate = candidate.strip()
        m = measure(candidate, bible)
        why = _vet(text, candidate, bible, words_now)
        rec = {"round": n, "beats": beats(m), "collapse_at": m["collapse_at"],
               "last_ok": m["last_ok"], "kept": False, "refused": why}
        if not why and _improved(best, m):
            best_text, best = candidate, m
            rec["kept"] = True
        info["rounds"].append(rec)
        info["candidate"] = candidate
        if verbose:
            print("      scaffold round %d: %d of %d beats%s%s"
                  % (n, beats(m), BEATS,
                     "" if not why else " (refused: %s)" % why,
                     "" if rec["kept"] else ("" if why else " (no improvement)")))
        if best["ok"]:
            break

    info["after"] = best
    info["ok"] = best["ok"]
    info["applied"] = best_text is not text
    if info["applied"]:
        info["reason"] = ("every beat in place" if best["ok"]
                          else "partial: %s" % "; ".join(best["problems"]))
        if verbose:
            print("      scaffold: collapse %s -> %s, last line %s, name %s "
                  "(%d of %d beats)"
                  % (m0["collapse_at"] or "not found",
                     best["collapse_at"] or "not found",
                     "now the cost" if best["last_ok"] else "still not the cost",
                     "now said" if best["name_ok"] else "still unsaid",
                     beats(best), BEATS))
    else:
        info["reason"] = "no rewrite improved on the draft"
        if verbose:
            print("      scaffold: draft stands, %d of %d beats" % (beats(m0), BEATS))
    return best_text, info


# ---------------------------------------------------------------------------
# reading and writing a family
# ---------------------------------------------------------------------------

def _forge():
    import story_forge as sf
    return sf


def read_bible(folder):
    path = os.path.join(folder, "bible.json")
    try:
        with io.open(path, encoding="utf-8") as fh:
            return json.loads(fh.read())
    except OSError:
        return {}


def read_text(path):
    try:
        with io.open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def shape_of(folder):
    """The archetype this family was forged under, from its own family.json."""
    try:
        with io.open(os.path.join(folder, "family.json"), encoding="utf-8") as fh:
            return str(json.loads(fh.read()).get("archetype") or "")
    except (OSError, ValueError):
        return ""


def declares_scaffold(folder):
    shape = shape_of(folder)
    if shape:
        return shape in SCAFFOLD_SHAPES
    # No family.json to read: the folder name carries the shape, one of the two
    # conventions the corpus uses.
    name = os.path.basename(os.path.normpath(folder))
    return any(s in name for s in SCAFFOLD_SHAPES)


def families(one=None, every=False):
    if one:
        return [os.path.abspath(one)]
    if not every:
        return []
    top = os.path.join(HERE, "forge_samples")
    out = []
    for name in sorted(os.listdir(top)):
        d = os.path.join(top, name)
        if os.path.isfile(os.path.join(d, "villain_pov.md")) and declares_scaffold(d):
            out.append(d)
    return out


def render(folder, m):
    out = ["", "  %s" % os.path.basename(os.path.normpath(folder)),
           "  %d words, %d sentences" % (m["words"], m["sentences"])]
    if m["collapse_at"]:
        out.append("  collapse   sentence %d%s - \"%s\""
                   % (m["collapse_at"],
                      "" if m["collapse_ok"] else " (must be by sentence %d)" % COLLAPSE_BY,
                      brief._quote(m["collapse_sentence"], 120)))
    else:
        out.append("  collapse   not found - the room never turns")
    out.append("  last line  \"%s\"%s"
               % (brief._quote(m["last"], 120), "" if m["last_ok"] else "  <- " + m["last_note"]))
    out.append("  the name   %s%s"
               % (brief._quote(m["name_sentence"], 120) if m["name_ok"]
                  else "not given in his first person",
                  "" if m["name_ok"] else "  <- " + m["name_note"]))
    if m.get("names"):
        out.append("             this family's version: %s"
                   % ", ".join('\"%s\"' % n for n in m["names"]))
    out.append("  %d of %d beats in place -> %s"
               % (beats(m), BEATS, "in shape" if m["ok"] else "not in shape"))
    return "\n".join(out)


def apply_to(folder, gen, verbose=True):
    path = os.path.join(folder, "villain_pov.md")
    text = read_text(path)
    bible = read_bible(folder)
    new, info = rewrite(gen, text, bible, verbose=verbose)
    if info.get("applied"):
        with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(new.strip() + "\n")
    # The last rewrite is always left on disk for a human to read, accepted or not -
    # the same courtesy the continuity repair pays with its *_candidate files.
    if info.get("candidate"):
        with io.open(os.path.join(folder, "villain_scaffold_candidate.md"), "w",
                     encoding="utf-8", newline="\n") as fh:
            fh.write(info["candidate"].strip() + "\n")
    side = {"at": _now(), "before": info["before"], "after": info.get("after"),
            "applied": bool(info.get("applied")), "in_shape": bool(info.get("ok")),
            "rounds": info.get("rounds", []), "reason": info.get("reason", "")}
    side["after"] = side.get("after") or measure(new, bible)
    with io.open(os.path.join(folder, "villain_scaffold.json"), "w", encoding="utf-8") as fh:
        json.dump(side, fh, indent=2, ensure_ascii=False)
    return side


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# self-test
# ---------------------------------------------------------------------------

CLEAN = (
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


def selftest():
    """Prove the two checks discriminate: each breaks alone, and nothing else moves."""
    checks = []
    base = measure(CLEAN, BIBLE)
    checks.append(("clean account is in shape", base["ok"]))
    checks.append(("clean account puts the collapse at sentence 2", base["collapse_at"] == 2))
    checks.append(("clean account closes on the cost", base["last_ok"]))
    checks.append(("clean account says the version of her name he used", base["name_ok"]))
    checks.append(("the family's own name version is read from its bible",
                   base["names"] == ["Nad"]))

    unnamed = measure(CLEAN.replace('I called her "Nad" all evening, the way I always have. ',
                                    ""), BIBLE)
    checks.append(("an account that never says the name fails on the name alone",
                   not unnamed["ok"] and unnamed["collapse_ok"] and unnamed["last_ok"]
                   and not unnamed["name_ok"]))

    labelled = measure(CLEAN.replace('I called her "Nad" all evening, the way I always have.',
                                     "I told the whole family she was being dramatic."),
                       BIBLE)
    checks.append(("a label for her character is not the version of her name",
                   not labelled["name_ok"]))

    # The failure the live family actually made: admit, admit again, then the room.
    late = CLEAN.replace(
        "The room went quiet and then the whole table laughed, and Aunt Ruth said, "
        "\"Say it again, louder.\" ",
        "").replace(
        "I thought it was a joke everybody was in on. ",
        "It was wrong of me. I thought it was a joke everybody was in on. "
        "The room went quiet and then the whole table laughed, and Aunt Ruth said, "
        "\"Say it again, louder.\" ")
    m = measure(late, BIBLE)
    checks.append(("a collapse pushed down the account fails on the collapse alone",
                   not m["ok"] and not m["collapse_ok"] and m["last_ok"]))
    checks.append(("the failure names the sentence it starts at", m["collapse_at"] == 5))

    soft = CLEAN.replace(
        "The licensing board flagged my bakery licence permanently and I do not trade any "
        "more.",
        "It was my mistake.")
    m = measure(soft, BIBLE)
    checks.append(("a second admission for a last line fails on the last line alone",
                   not m["ok"] and m["collapse_ok"] and not m["last_ok"]))

    question = measure(CLEAN.replace("and I do not trade any more.",
                                     "and I do not trade any more. What was I meant to do?"),
                       BIBLE)
    checks.append(("a question after the cost fails", not question["last_ok"]))

    survival = measure(CLEAN.replace("and I do not trade any more.",
                                     "but I still have the shop."), BIBLE)
    checks.append(("a last line that survives it with 'but' fails", not survival["last_ok"]))

    nothing = measure("I read her new name out at the party. It was wrong.", BIBLE)
    checks.append(("an account with no collapse anywhere says so", nothing["collapse_at"] is None))
    checks.append(("an empty account is not in shape", not measure("", BIBLE)["ok"]))

    # The word that must NOT locate a collapse: the table is the setting of the
    # admission, not the room turning. This is the live family's sentence two.
    setting = measure(
        "I read her new name out. I said it across the table in front of everyone. "
        "It was wrong of me. I thought it was a joke everybody was in on. "
        "I never knew she would take it as far as she did. "
        "The licensing board flagged my bakery licence permanently and I do not trade any more.",
        BIBLE)
    checks.append(("'across the table' is not counted as the room turning",
                   setting["collapse_at"] is None))

    for name, ok in checks:
        print("  %s  %s" % ("PASS" if ok else "FAIL", name))
    bad = [n for n, ok in checks if not ok]
    print("\n  %d checks, %d fail" % (len(checks), len(bad)))
    return 0 if not bad else 1


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description="Hold the offender's account to its two beats.")
    ap.add_argument("folder", nargs="?", help="a family folder")
    ap.add_argument("--all", action="store_true",
                    help="every family whose shape declares the scaffold (%s)"
                         % ", ".join(SCAFFOLD_SHAPES))
    ap.add_argument("--apply", action="store_true", help="rewrite and write it back")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selfcheck", action="store_true")
    # The forge's own default, read from it rather than repeated: a second copy of a
    # model id is a second thing to go stale (this file first shipped with
    # llama-3.3-70b-versatile and Groq answered 404 model_not_found).
    ap.add_argument("--model", default=os.environ.get("GROQ_MODEL"))
    args = ap.parse_args(argv)

    if args.selfcheck:
        return selftest()

    targets = families(args.folder, args.all)
    if not targets:
        print("give a folder, or --all")
        return 2

    if not args.apply:
        for folder in targets:
            m = measure(read_text(os.path.join(folder, "villain_pov.md")), read_bible(folder))
            if args.json:
                print(json.dumps({"folder": folder, **m}, ensure_ascii=False))
            else:
                print(render(folder, m))
        print("\nplan only - nothing spent, nothing written. Re-run with --apply.")
        return 0

    sf = _forge()
    key = sf.resolve_api_key(None)
    if not key:
        print("No GROQ_API_KEY (env or .env), so there is nothing to run.")
        return 2
    import verify_prototype
    if not verify_prototype.health_gate("the villain scaffold"):
        return 3

    gen = sf.RateLimitedGroq(key, min_interval=8.0,
                             **(({"model": args.model}) if args.model else {}))
    applied = 0
    for folder in targets:
        m = measure(read_text(os.path.join(folder, "villain_pov.md")), read_bible(folder))
        print(render(folder, m))
        side = apply_to(folder, gen, verbose=True)
        applied += 1 if side["in_shape"] else 0
        print("  -> %s" % ("rewritten, every beat in place" if side["in_shape"]
                           else ("rewritten, still partial: %s" % side.get("reason", "?")
                                 if side["applied"]
                                 else "unchanged: %s" % side.get("reason", "?"))))
    print("\n%d of %d family account(s) now in shape; %d calls, %d tokens"
          % (applied, len(targets), gen.calls, gen.tokens_used))
    return 0


if __name__ == "__main__":
    sys.exit(main())
