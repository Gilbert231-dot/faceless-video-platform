#!/usr/bin/env python
"""Stop the offender's account from talking about itself as if it were the narrator.

    python forge_villain_selfref.py <folder>            # measure, change nothing
    python forge_villain_selfref.py <folder> --apply    # repair what can be proved
    python forge_villain_selfref.py --all               # every family filing this account
    python forge_villain_selfref.py --selfcheck         # offline proof, no key, no calls

WHY THIS EXISTS
---------------
The account is written by the man who did it, and on 2026-11-02 the live family's account
opened like this:

    I spilled the secret at dinner. Victor Patel, my dad, shouted my new name; the room
    erupted. ... I revealed my legal name change across the table. It was wrong.

Victor Patel is the man speaking. In his own account he is his own father, and the name
change he is confessing to reading out is his own. Both sentences were written from the
narrator's side of the table and left in the wrong mouth, which is the hardest kind of
defect to catch by reading: every word is grammatical, and the story still says something
untrue about who is who.

None of the existing checks can see it. The three beats ask whether the room turned and
what it cost him; the seven rules of section 4.2 ask what he admitted and what he never
claims. Who "my" belongs to is a different question, and it has an objective answer:
the bible says which man this is and which things are hers.

WHAT IS A SLIP, AND WHAT IS ONLY A WORD
---------------------------------------
Two shapes, both counted, neither a matter of taste:

  1. HIMSELF AS HIS OWN KIN. The sentence names the speaker ("Victor Patel", "Victor")
     AND calls him a relation in the first person ("my dad", "my father"). He cannot be
     his own father. The kin word has to be the one the bible gives as HIS relationship
     to the narrator, so "Priya, my aunt" - where Priya is the aunt, not him - is left
     alone.

  2. HER NAME CHANGE, OWNED IN HIS VOICE. "my new name", "my legal name change": a
     first-person possessive on an identity noun that the bible attributes to the
     narrator. The qualifier is what makes it hers - "new", "legal", "real", "other",
     "birth", "old". Plain "my name" is NOT a slip: "The probate office flagged my name"
     is the one place in this family where he is talking about himself, and a rule that
     cannot tell those apart would rewrite the account's only true self-reference.

  3. HIMSELF IN THE THIRD PERSON. The account is his own first person, so his own name
     in its narration - "Victor's voice boomed louder" - is him standing outside
     himself. The name is only read OUTSIDE quotation marks: `Priya hissed, "Victor,
     why?"` is a person addressing him, and it is the beat that proves the room turned.

WHAT IS REPAIRED, AND WHAT IS REFUSED
-------------------------------------
Shape 2 is always repairable, because the fix is only whose name goes in front of the
possessive: "my legal name change" -> "Mira's legal name change".

Shape 1 is repairable only when it can be re-attributed without inventing anything:
the sentence has to be "<his name>, my <kin>, <past-tense clause>", and the clause has
to say something about HIM once the apposition is gone. Dropping the apposition and
putting the speaker back as the subject does that - "Victor Patel, my dad, shouted my
new name" -> "I shouted Mira's new name" - but only if the clause is already in the past
tense and holds no "me", because "shouted at me" would become "shouted at me" in his own
mouth, which is the same fault pointing the other way. Anything else is refused and
reported by name, the same discipline as the padding pass: a sentence that needs a
writer is handed back, not guessed at.

Everything the pass writes is measured first. The account is only written back when the
three beats still stand, section 4.2 still passes every rule it passed before, and not
one protected token (a number, a price, a name) has gone missing.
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


# The words the narrator would use for the man who is speaking. Read off the bible's own
# relationship ("father"), never guessed: this pass fires on himself only.
KIN = {
    "father": ("dad", "father", "daddy", "papa", "pop", "old man"),
    "mother": ("mom", "mother", "mum", "mummy", "mama"),
    "sister": ("sister", "sis"),
    "brother": ("brother", "bro"),
    "aunt": ("aunt", "auntie"),
    "uncle": ("uncle",),
    "cousin": ("cousin",),
    "grandmother": ("grandma", "grandmother", "nan", "gran"),
    "grandfather": ("grandpa", "grandfather"),
    "wife": ("wife",),
    "husband": ("husband",),
    "boyfriend": ("boyfriend",),
    "girlfriend": ("girlfriend",),
    "partner": ("partner",),
    "son": ("son",),
    "daughter": ("daughter",),
}

# An identity noun is hers when it is qualified: "my NEW name", not "my name".
IDENTITY = ("name", "identity", "nickname", "secret")
QUALIFIERS = ("new", "legal", "real", "other", "birth", "given", "old", "former",
              "full", "true", "maiden")

# A clause re-attributed to the speaker has to already be about the past in his mouth.
IRREGULAR_PAST = {
    "said", "spoke", "told", "read", "put", "set", "let", "made", "took", "gave", "ran",
    "shook", "threw", "stood", "held", "sang", "rose", "fell", "began", "brought",
    "caught", "kept", "left", "wrote", "drove", "broke", "wore", "chose", "drew",
    "slid", "spat", "stuck", "swept", "hung", "met", "bit",
}


def _past_verb(word):
    w = (word or "").strip("“”\"'(),.;:!?").lower()
    if not w:
        return False
    return w in IRREGULAR_PAST or (len(w) > 3 and w.endswith("ed"))


def _kins(f):
    """The kin words that mean HIM, from the bible's own relationship field.

    The field arrives as a string ("father") from a plain bible and as a set of stems
    from a bible that has been through the auditor, so both are walked. Sorting the
    string directly spells it out letter by letter - a bug that silently disabled this
    whole pass on the fixture, which is why the self-test asks for the words.
    """
    rel = f.get("relationship") or ""
    if not isinstance(rel, str):
        rel = " ".join(sorted(rel))
    for key, words in KIN.items():
        if re.search(r"\b%s\b" % key, rel):
            return words
    return ()


def _identity_owns(f, bible):
    """The identity nouns this family attributes to the narrator.

    "secret" comes from the bible's own account of what he did to her; "name" comes from
    the family material talking about a name at all. Nothing is asked about a noun the
    bible never mentions.
    """
    text = " ".join(scaffold._flat(bible.get(k)) for k in
                    ("anchors", "the_injustice", "backstory", "premise_summary",
                     "campaign_traces", "vindication"))
    stems = brief._stems(text) | set(f.get("trigger") or ())
    return {n for n in IDENTITY if brief.stem(n) in stems}


def _name_pattern(name):
    """His name, whole. "Aunt Ruth" is matched whole; "Victor" matches on its own."""
    name = (name or "").strip()
    if not name:
        return None
    parts = [re.escape(p) for p in name.split()]
    return re.compile(r"\b%s\b" % r"\s+".join(parts))


IDENTITY_OWNED = re.compile(
    r"\bmy\s+((?:[A-Za-z'\u2019-]+\s+){0,2}?)(%s)\b" % "|".join(IDENTITY), re.I)

APPOSITION = re.compile(
    r"^(?P<lead>.*?)(?P<name>[A-Z][\w'\u2019-]+(?:\s+[A-Z][\w\u2019-]+)?),\s*"
    r"my\s+(?P<kin>[a-z ]+?),\s*(?P<clause>.*)$")


def _outside_quotes(sent):
    """The sentence with anything inside quotation marks blanked out.

    Somebody saying his name is not the fault - `Priya hissed, "Victor, why?"` is a
    person addressing him, and it is the beat that proves the room turned. What is
    blanked here is only what is in quotes; the narration around it still counts.
    """
    return re.sub(r"[\u201c\"][^\u201d\"]*[\u201d\"]",
                  lambda m: " " * len(m.group(0)), sent or "")


def _self_name(sent, f):
    """His own name, in his own narration, in the third person - or None.

    Two shapes, because only one of them can be repaired without a writer:
      * `Victor's voice boomed` - the name owns something, so it is certainly him,
        and "my voice boomed" is the same sentence in the right mouth;
      * `Victor laughed` - the verb would have to be re-conjugated for "I", and the
        sentence is as likely to be what somebody said about him, so it is refused.
    """
    name = (f.get("villain_name") or "").strip()
    if not name or not name.split():
        return None
    bare = _outside_quotes(sent)
    for form in (name, name.split()[0]):
        if not re.search(r"\b%s\b" % re.escape(form), bare, re.I):
            continue
        owned = re.search(r"\b%s(?:[\u2019']s)\s+([A-Za-z][A-Za-z\u2019'-]*)"
                          % re.escape(form), bare, re.I)
        if owned:
            return {"kind": "possessive", "match": owned, "noun": owned.group(1),
                    "form": form}
        # A name on its own is only a fault when the sentence is otherwise in his
        # voice: "I watched Victor laugh" is him standing outside himself, while
        # "Aunt Ruth said, 'Say it again'" is ordinary narration of somebody else and
        # would be a false positive on any account that shares its villain's name.
        if not re.search(r"\b(I|my|me|myself)\b", bare, re.I):
            return None
        plain = re.search(r"\b%s\b" % re.escape(form), bare, re.I)
        return {"kind": "plain", "match": plain, "noun": "", "form": form}
    return None


def _say_it_as_himself(sent, hit):
    """`Victor's voice boomed` -> `my voice boomed`. Only the owner changes.

    The capital is part of the owner: a name carries its own capital, a pronoun does
    not, so a sentence that OPENED on his name has to open on "My" - the first version
    of this wrote "... briefly. my voice boomed louder", which is a new fault in place
    of the old one.
    """
    m = hit["match"]
    at_start = not (sent[:m.start()] or "").strip()
    return (sent[:m.start()] + ("My " if at_start else "my ")
            + m.group(1) + sent[m.end():])


def _victim_possessive(sent, f, owns):
    """The span of a first-person possessive that is really hers, or None."""
    for m in IDENTITY_OWNED.finditer(sent):
        qual = (m.group(1) or "").strip().lower()
        noun = m.group(2).lower()
        if noun not in owns:
            continue
        if qual and qual.split()[-1] in QUALIFIERS:
            return m
        if noun in ("identity", "nickname", "secret"):
            # These nouns are hers by definition here; no qualifier is needed.
            return m
    return None


def scan(text, bible):
    """Every sentence of the account, with what (if anything) is wrong with it."""
    f = brief.facts_of({"bible": bible or {}})
    owns = _identity_owns(f, bible or {})
    kins = _kins(f)
    him = _name_pattern(f.get("villain_name"))
    narrator = (f.get("narrator_name") or "").split()
    narrator_first = narrator[0] if narrator else ""
    rows = []
    for at, sent in enumerate(brief.sentences(text), 1):
        finding = {"at": at, "sentence": sent, "slip": "", "why": "",
                   "repair": "", "refused": ""}
        if him and him.search(sent) and kins:
            for kin in kins:
                if re.search(r"\bmy\s+%s\b" % re.escape(kin), sent, re.I):
                    finding["slip"] = "self-kin"
                    finding["why"] = ("the sentence names him and calls him 'my %s', "
                                      "and he is the one speaking" % kin)
                    fixed, why = _reattribute(sent, f, owns, narrator_first, kin)
                    finding["repair"] = fixed
                    finding["refused"] = why
                    break
        if not finding["slip"]:
            hit = _self_name(sent, f)
            if hit:
                finding["slip"] = "third-person-self"
                if hit["kind"] == "possessive":
                    finding["why"] = ("the account says '%s' about itself; he is %s"
                                      % (" ".join(hit["match"].group(0).split()),
                                         hit["form"]))
                    finding["repair"] = _say_it_as_himself(sent, hit)
                else:
                    finding["why"] = ("the account names itself in the third person "
                                      "('%s')" % hit["form"])
                    finding["refused"] = (
                        "his name without a possessive: the verb has to agree with 'I' "
                        "and the sentence is as likely to be what somebody said about "
                        "him - a writer's call, not this rule's")
                rows.append(finding)
                continue
        if not finding["slip"]:
            m = _victim_possessive(sent, f, owns)
            if m:
                finding["slip"] = "her-identity"
                finding["why"] = ("'%s' is the narrator's, said in his own first person"
                                  % " ".join(m.group(0).split()))
                finding["repair"] = _swap_possessive(sent, narrator_first, owns)
                if not narrator_first:
                    finding["repair"] = ""
                    finding["refused"] = "the bible gives no name to swap in"
            else:
                finding["why"] = ""
        rows.append(finding)
    return {"rows": rows,
            "slips": [r for r in rows if r["slip"]],
            "repairs": [r for r in rows if r["slip"] and r["repair"]],
            "refused": [r for r in rows if r["slip"] and not r["repair"]],
            "kins": list(kins), "owns": sorted(owns)}


def _swap_possessive(sent, narrator_first, owns):
    """'my legal name change' -> 'Mira's legal name change'. Nothing else moves."""
    if not narrator_first:
        return ""

    def one(m):
        qual, noun = (m.group(1) or "").strip(), m.group(2)
        if noun.lower() not in owns:
            return m.group(0)
        if qual and qual.split()[-1].lower() not in QUALIFIERS:
            return m.group(0)
        return "%s's %s%s" % (narrator_first, (qual + " ") if qual else "", noun)

    return IDENTITY_OWNED.sub(one, sent)


def _reattribute(sent, f, owns, narrator_first, kin):
    """'<his name>, my <kin>, <past clause>' -> the same clause in his own mouth.

    Returns (new sentence, "") or ("", reason it was refused).
    """
    m = APPOSITION.match(sent.strip())
    if not m:
        return "", "the apposition is not at the start of the sentence"
    if m.group("kin").strip().lower() != kin:
        return "", "the kin phrase is not the one this rule matched"
    clause = m.group("clause").strip()
    if not clause:
        return "", "nothing is left once the apposition goes"
    first_word = clause.split()[0]
    if not _past_verb(first_word):
        return "", ("'%s' is not a past-tense verb, so 'I %s' would not be his voice"
                    % (first_word, first_word))
    if re.search(r"\bme\b", clause, re.I):
        return "", "the clause says 'me', which would still be him talking about himself"
    if not narrator_first:
        return "", "the bible gives no name for the narrator"
    if _victim_possessive(clause, f, owns) is None:
        return "", ("the clause owns nothing of hers, so it is not the narrator's voice "
                    "leaking - a writer's problem, not this rule's")
    rest = _swap_possessive(clause, narrator_first, owns)
    return "%s%s %s" % (m.group("lead"), "I", rest), ""


def repair(text, bible):
    """Apply every provable repair, then prove the account still measures the same."""
    found = scan(text, bible)
    out = text
    changed = []
    for row in found["rows"]:
        if row["repair"] and row["repair"] != row["sentence"]:
            out = out.replace(row["sentence"], row["repair"], 1)
            changed.append({"at": row["at"], "slip": row["slip"],
                            "before": row["sentence"], "after": row["repair"]})
    info = {
        "before": _score(text, bible),
        "after": _score(out, bible),
        "slips": len(found["slips"]),
        "changed": changed,
        "refused": [{"at": r["at"], "slip": r["slip"], "why": r["refused"],
                     "sentence": r["sentence"]} for r in found["refused"]],
        "applied": False,
        "reason": "",
    }
    if not changed:
        leftover = [r for r in found["slips"]]
        info["reason"] = ("no sentence can be repaired by this rule" if leftover
                          else "no sentence calls him his own kin or owns hers")
        return text, info
    b, a = info["before"], info["after"]
    if a["beats"] < b["beats"]:
        info["reason"] = ("refused: the rewrite costs a beat (%d -> %d)"
                          % (b["beats"], a["beats"]))
        return text, info
    if a["rules"] < b["rules"]:
        info["reason"] = ("refused: the rewrite fails a rule of section 4.2 that the "
                          "draft passed (%d -> %d)" % (b["rules"], a["rules"]))
        return text, info
    lost = _forge().protected_tokens(text) - _forge().protected_tokens(out)
    # His OWN name is not a fact the account carries: the account is him, and the
    # apposition is the only place it appeared. Taking his name out of his own mouth is
    # the repair, so it cannot also be the reason to refuse one.
    own_name = {w.lower() for w in
                (brief.facts_of({"bible": bible or {}}).get("villain_name") or "").split()}
    lost -= own_name
    if lost:
        info["reason"] = "refused: it drops %s" % ", ".join(sorted(lost))
        return text, info
    info["applied"] = True
    info["reason"] = "%d sentence(s) re-attributed" % len(changed)
    return out, info


def _score(text, bible):
    m = scaffold.measure(text, bible)
    sents = brief.sentences(text)
    f = brief.facts_of({"bible": bible or {}})
    passed = [fn(sents, f)["verdict"] == "pass" for _rid, _t, fn in brief.RULES]
    return {"sentences": len(sents), "words": len(brief.words(text)),
            "beats": scaffold.beats(m), "beats_ok": m["ok"],
            "collapse_at": m["collapse_at"], "last_ok": m["last_ok"],
            "name_ok": m["name_ok"],
            "rules": sum(1 for p in passed if p), "rules_total": len(passed)}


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
    new, info = repair(text, bible)
    if info["applied"]:
        with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(new.strip() + "\n")
    with io.open(os.path.join(folder, "villain_selfref.json"), "w",
                 encoding="utf-8") as fh:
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
        if os.path.isfile(os.path.join(d, "villain_pov.md")):
            out.append(d)
    return out


def render(folder, found):
    out = ["", "  %s" % os.path.basename(os.path.normpath(folder)),
           "  %d sentences, %d slip(s)" % (len(found["rows"]), len(found["slips"]))]
    if found["kins"]:
        out.append("  he is her: %s (a 'my ...' on any of these is him as his own kin)"
                   % "/".join(found["kins"]))
    for r in found["slips"]:
        out.append("    #%-3d %-13s %s" % (r["at"], r["slip"],
                                           brief._quote(r["sentence"], 80)))
        out.append("         why: %s" % r["why"])
        out.append("         fix: %s" % (brief._quote(r["repair"], 80) if r["repair"]
                                         else "REFUSED - " + r["refused"]))
    return "\n".join(out)


# ---------------------------------------------------------------------------
# self-test
# ---------------------------------------------------------------------------

# The live family's two sentences, on the scaffold's own in-shape fixture so that the
# beats mean something when they are measured before and after. Ruth Okafor is the one
# speaking and the bible makes her Nadia's father, which is the live fault exactly.
KIN_SENTENCE = 'Ruth Okafor, my dad, shouted my new name; the room erupted. '
ORIGINAL_2 = ('The room went quiet and then the whole table laughed, and Aunt Ruth said, '
              '"Say it again, louder." ')
HERS = 'I revealed my legal name change across the table. '


def _live_fixture():
    """The scaffold's clean account with the live family's faults in it."""
    text = scaffold.CLEAN.replace(ORIGINAL_2, KIN_SENTENCE)
    return text.replace("I thought it was a joke everybody was in on. ",
                        "I thought it was a joke everybody was in on. " + HERS)


def _untouched(before, after, *ats):
    """Do the two accounts agree sentence for sentence, apart from the ones named?"""
    a, b = brief.sentences(before), brief.sentences(after)
    if len(a) != len(b):
        return False
    return all(x == y for i, (x, y) in enumerate(zip(a, b), 1) if i not in ats)


def selftest():
    """Prove the pass discriminates: each slip is held alone, and nothing else moves."""
    checks = []
    bible = dict(scaffold.BIBLE)
    bible["villain"] = {"name": "Ruth Okafor", "relationship": "father"}
    live = _live_fixture()

    found = scan(live, bible)
    kinds = [r["slip"] for r in found["slips"]]
    checks.append(("the live fault is found twice", len(kinds) == 2))
    checks.append(("...as him being his own kin", "self-kin" in kinds))
    checks.append(("...and as her name change in his mouth", "her-identity" in kinds))
    checks.append(("the kin word comes from the bible's relationship, not a list",
                   found["kins"] == list(KIN["father"])))
    checks.append(("the identity noun has to be hers in this bible",
                   "name" in found["owns"]))

    fixed, info = repair(live, bible)
    checks.append(("both sentences are repaired", info["applied"]))
    checks.append(("the apposition is gone and he is the subject",
                   "I shouted Nadia's new name; the room erupted." in fixed))
    checks.append(("...and he no longer calls himself her father",
                   "my dad" not in fixed))
    checks.append(("...and the name change is hers",
                   "I revealed Nadia's legal name change across the table." in fixed))
    checks.append(("the three beats still stand", info["after"]["beats"] == 3))
    checks.append(("...and the account is still in shape", info["after"]["beats_ok"]))
    checks.append(("...and every rule of 4.2 that passed still passes",
                   info["after"]["rules"] >= info["before"]["rules"]))
    checks.append(("no other sentence changes",
                   _untouched(live, fixed, 2, 5)))
    checks.append(("repairing twice changes nothing the second time",
                   repair(fixed, bible)[0] == fixed))

    # "The probate office flagged my name" is HIS name. A pass that cannot tell these
    # apart would rewrite the account's only true self-reference.
    own = live.replace(HERS, "The probate office flagged my name. ")
    checks.append(("an unqualified 'my name' is not hers",
                   not [r for r in scan(own, bible)["slips"]
                        if r["slip"] == "her-identity"]))

    # The kin phrase only convicts him when the sentence names him too.
    unnamed = live.replace(KIN_SENTENCE, "My dad would have laughed at the fork. ")
    checks.append(("a kin phrase in a sentence that never names him is left alone",
                   not [r for r in scan(unnamed, bible)["slips"]
                        if r["slip"] == "self-kin"]))

    # Somebody else's kin word is not his: he is her father, nobody is her uncle here.
    other = live.replace(KIN_SENTENCE, "Ruth Okafor said my uncle would hear about it. ")
    checks.append(("a kin phrase that is not his relationship is left alone",
                   not [r for r in scan(other, bible)["slips"]
                        if r["slip"] == "self-kin"]))

    # A clause in the wrong tense cannot be handed to "I" without breaking the sentence.
    tense = live.replace("shouted my new name;", "shouts my new name;")
    row = [r for r in scan(tense, bible)["slips"] if r["slip"] == "self-kin"][0]
    checks.append(("a present-tense clause is refused, not rewritten",
                   not row["repair"] and "past-tense" in row["refused"]))

    # "shouted at me" would still be him talking about himself once it is his sentence.
    me = live.replace("shouted my new name;", "shouted at me about my new name;")
    row = [r for r in scan(me, bible)["slips"] if r["slip"] == "self-kin"][0]
    checks.append(("a clause saying 'me' is refused", not row["repair"]
                   and "'me'" in row["refused"]))

    # A clause with nothing of hers in it is not this rule's business.
    nothing = live.replace("shouted my new name;", "laughed at the fork;")
    row = [r for r in scan(nothing, bible)["slips"] if r["slip"] == "self-kin"][0]
    checks.append(("a clause that owns nothing of hers is refused", not row["repair"]))

    # A number in the sentence is a fact, and the pass may never cost one.
    money = live.replace("shouted my new name;", "shouted my new name for $820;")
    paid, paid_info = repair(money, bible)
    checks.append(("a repaired sentence keeps its number",
                   paid_info["applied"] and "$820" in paid))

    # Shape 3: his own name in his own narration. The fixture is the scaffold's clean
    # account, which has no fork in it, so the sentence is inserted where the excuse is.
    def _plus(sentence):
        return live.replace("I thought it was a joke everybody was in on. ",
                            "I thought it was a joke everybody was in on. " + sentence)

    third = _plus("Ruth's voice boomed louder, echoing off the hallway walls. ")
    row = [r for r in scan(third, bible)["slips"] if r["slip"] == "third-person-self"][0]
    checks.append(("the account naming itself in the third person is found",
                   row["repair"] ==
                   "My voice boomed louder, echoing off the hallway walls."))
    checks.append(("...and the pronoun takes the name's capital at the sentence start",
                   row["repair"][:3] == "My "))

    # The same fault in the middle of a sentence must NOT get a capital.
    middle = _plus("I nodded and Victor's name caught in my throat. ").replace(
        "Victor's name caught in my throat", "Ruth's name caught in my throat")
    row = [r for r in scan(middle, bible)["slips"] if r["slip"] == "third-person-self"]
    checks.append(("...and stays lowercase mid-sentence",
                   bool(row) and row[0]["repair"].split(" and ")[-1][0] == "m"))

    quoted = _plus('Priya hissed, "Ruth, why?" and Sam\u2019s thumb hovered. ')
    checks.append(("a name inside somebody's quotation is not the fault",
                   not [r for r in scan(quoted, bible)["slips"]
                        if r["slip"] == "third-person-self"]))
    checks.append(("...and another person's possessive is not the fault either",
                   not [r for r in scan(quoted, bible)["slips"]
                        if r["slip"] == "third-person-self"]))

    plain = _plus("I watched Ruth laugh at the fork. ")
    row = [r for r in scan(plain, bible)["slips"] if r["slip"] == "third-person-self"][0]
    checks.append(("a third-person subject with no possessive is refused",
                   not row["repair"] and "verb" in row["refused"]))

    # A possessive belonging to somebody else, in his narration, is ordinary prose.
    other_owner = _plus("Sam\u2019s thumb hovered over the screen. ")
    checks.append(("another person owning something is left alone",
                   not [r for r in scan(other_owner, bible)["slips"]
                        if r["slip"] == "third-person-self"]))

    clean = scan(scaffold.CLEAN, bible)
    checks.append(("a clean account has no slips", not clean["slips"]))
    same, info = repair(scaffold.CLEAN, bible)
    checks.append(("repairing a clean account changes nothing", same == scaffold.CLEAN))
    checks.append(("...and says so", not info["applied"]
                   and info["reason"].startswith("no sentence")))

    for name, ok in checks:
        print("  %s  %s" % ("PASS" if ok else "FAIL", name))
    bad = [n for n, ok in checks if not ok]
    print("\n  %d checks, %d fail" % (len(checks), len(bad)))
    return 0 if not bad else 1


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", nargs="?", help="a family folder holding villain_pov.md")
    ap.add_argument("--apply", action="store_true", help="write the repairs back")
    ap.add_argument("--all", action="store_true", help="every family with an account")
    ap.add_argument("--selfcheck", action="store_true", help="offline proof, no calls")
    args = ap.parse_args(argv)

    if args.selfcheck:
        return selftest()
    targets = families(args.folder, args.all)
    if not targets:
        ap.error("give a family folder, or --all, or --selfcheck")

    worst = 0
    total_slips = 0
    for folder in targets:
        if not os.path.isfile(os.path.join(folder, "villain_pov.md")):
            print("  %s: no villain_pov.md" % folder)
            continue
        if args.apply:
            info = apply_to(folder)
            total_slips += info["slips"] - len(info["changed"])
            print("  %s" % os.path.basename(os.path.normpath(folder)))
            print("    slips %d, repaired %d, refused %d, applied %s - %s"
                  % (info["slips"], len(info["changed"]), len(info["refused"]),
                     info["applied"], info["reason"]))
            for c in info["changed"]:
                print("      #%-3d %s" % (c["at"], brief._quote(c["before"], 78)))
                print("           -> %s" % brief._quote(c["after"], 78))
            for r in info["refused"]:
                print("      #%-3d REFUSED (%s): %s"
                      % (r["at"], r["why"], brief._quote(r["sentence"], 66)))
            if info["refused"]:
                worst = 1
        else:
            found = scan(read_text(os.path.join(folder, "villain_pov.md")),
                         read_bible(folder))
            total_slips += len(found["slips"])
            print(render(folder, found))
            if found["slips"]:
                worst = 1
    if len(targets) > 1:
        print("\n  %d slip(s) across %d account(s)" % (total_slips, len(targets)))
    return worst


if __name__ == "__main__":
    sys.exit(main())
